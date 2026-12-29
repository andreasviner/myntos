"""The server's failures, kept without anybody's data (docs/operator.md).

What these hold: a failure is kept as its code (types, frames, the log line's
template, the route's template) and never as its data (the message, the logged
values, the address asked for); the same failure is counted rather than
repeated; a resolved one opens again when it happens again; nothing is lost
when the database is down; old ones are purged; and the operator is mailed,
once an hour at most, the code of a failure that is news and never its values.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Iterator
from dataclasses import asdict
from datetime import timedelta
from typing import Any

import pytest
from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.server_errors import recorder, service
from myntos.domain.server_errors.models import ServerError
from myntos.domain.server_errors.recorder import RECORDER, Occurrence, boil_down
from myntos.domain.server_errors.service import ServerErrorStatus
from tests.conftest import TEST_ORIGIN, RecordingMailer

# What a failure's data looks like: a company's name, which must never be kept.
NAME = "Ola Nordmann AS"

log = logging.getLogger("myntos.tests.server_errors")


def _record(error: BaseException | None, msg: object, *args: object) -> logging.LogRecord:
    exc_info = (type(error), error, error.__traceback__) if error is not None else None
    return log.makeRecord(log.name, logging.ERROR, __file__, 1, msg, args, exc_info)


def _raised(error: BaseException) -> BaseException:
    try:
        raise error
    except BaseException as caught:
        return caught


def _kept(occurrence: Occurrence) -> str:
    return json.dumps(asdict(occurrence), default=str)


def _in_database(database_url: str, work: Any) -> Any:
    """Run ``work(db)`` against the test's database in a session of its own, and commit."""

    async def go() -> Any:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                result = await work(db)
                await db.commit()
                return result
        finally:
            await engine.dispose()

    return asyncio.run(go())


def _store_pending(database_url: str, mailer: RecordingMailer | None = None) -> int:
    async def go() -> int:
        engine = create_async_engine(database_url)
        try:
            return await recorder.store_pending(
                async_sessionmaker(engine, expire_on_commit=False), mailer
            )
        finally:
            await engine.dispose()

    return asyncio.run(go())


def _rows(database_url: str) -> list[ServerError]:
    async def work(db: AsyncSession) -> list[ServerError]:
        return await service.listing(db)

    rows: list[ServerError] = _in_database(database_url, work)
    return rows


# --- Code is kept, data is not ---------------------------------------------------


def test_the_table_has_no_column_that_could_name_anybody() -> None:
    columns = set(ServerError.__table__.columns.keys())

    assert columns == {
        "id",
        "fingerprint",
        "logger",
        "template",
        "route",
        "exception",
        "causes",
        "frames",
        "count",
        "first_seen_at",
        "last_seen_at",
        "resolved_at",
    }
    assert not ServerError.__table__.foreign_keys


def test_the_message_and_the_logged_values_are_left_out() -> None:
    name = NAME
    error = _raised(KeyError(name))

    kept = boil_down(_record(error, "SAF-T-innlesing %s feilet for %s", 12, name))

    assert kept.template == "SAF-T-innlesing %s feilet for %s"
    assert kept.exception == "KeyError"
    assert NAME not in _kept(kept)
    # The frame is where it was raised, read from the code: the variable's
    # name is there, its value never.
    assert kept.frames[-1]["function"] == "_raised"
    assert kept.frames[-1]["code"] == "raise error"


def test_an_object_logged_instead_of_a_template_is_kept_as_its_type() -> None:
    kept = boil_down(_record(None, {"company": NAME}))

    assert kept.template == "<dict>"
    assert NAME not in _kept(kept)


def test_what_it_was_raised_from_is_kept_as_types() -> None:
    name = NAME
    try:
        try:
            raise KeyError(name)
        except KeyError as inner:
            raise ValueError(name) from inner
    except ValueError as caught:
        kept = boil_down(_record(caught, "failed"))

    assert kept.exception == "ValueError"
    assert kept.causes == ["KeyError"]
    assert NAME not in _kept(kept)


def test_a_failed_request_is_kept_with_the_routes_template(client: TestClient) -> None:
    app: FastAPI = client.app  # type: ignore[assignment]

    @app.get("/api/v1/companies/{company_id}/_test_boom")
    async def boom(company_id: int) -> None:
        raise RuntimeError(f"{NAME} ({company_id})")

    response = client.get("/api/v1/companies/4711/_test_boom", headers={"Origin": TEST_ORIGIN})

    assert response.status_code == 500
    [kept] = RECORDER.take()
    assert kept.route == "GET /api/v1/companies/{company_id}/_test_boom"
    assert kept.exception == "RuntimeError"
    assert kept.template == "unhandled error on %s %s"
    assert "4711" not in _kept(kept)
    assert NAME not in _kept(kept)


def test_a_request_validation_error_is_recorded_without_input_values(client: TestClient) -> None:
    """FastAPI 422 contract mismatches (e.g. missing Content-Type) land on /drift/ minus data."""
    app: FastAPI = client.app  # type: ignore[assignment]
    from pydantic import BaseModel

    class Toggle(BaseModel):
        enabled: bool

    @app.put("/api/v1/companies/{company_id}/_test_toggle")
    async def toggle(company_id: int, payload: Toggle) -> dict[str, bool]:
        return {"enabled": payload.enabled}

    # Simulate sending a JSON string without Content-Type: application/json
    response = client.put(
        "/api/v1/companies/4711/_test_toggle",
        content=f'{{"enabled": "{NAME}"}}',
        headers={"Origin": TEST_ORIGIN, "Content-Type": "text/plain"},
    )

    assert response.status_code == 422
    [kept] = RECORDER.take()
    assert kept.route == "PUT /api/v1/companies/{company_id}/_test_toggle"
    assert kept.exception == "fastapi.exceptions.RequestValidationError"
    assert kept.template == "request validation failed on %s (%s)"
    assert "4711" not in _kept(kept)
    assert NAME not in _kept(kept)


def test_external_api_key_validation_errors_stay_warnings_while_first_party_and_replays_record(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """External agent/integration key 422 typos stay WARNING; sessions & replays stay ERROR."""
    from starlette.requests import Request as StarletteRequest

    from myntos.api.errors import _is_external_api_key_request
    from myntos.auth.approvals import REPLAY_SCOPE
    from tests.conftest import agent_header, write
    from tests.test_faktura_api import signed_in_company

    company = signed_in_company(client)
    cid = company["id"]
    key_headers = agent_header(client, cid, scopes=("read", "write", "post"))
    asking_headers = agent_header(client, cid, scopes=("read",), approval_scopes=("write", "post"))
    made_ik = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/integrasjonsnokler",
        json={"name": "Nettbutikk", "allowed_ips": ["127.0.0.1"], "purpose": "faktura"},
    )
    assert made_ik.status_code == 201, made_ik.text
    ik_client = TestClient(client.app, base_url=str(client.base_url), client=("127.0.0.1", 50000))
    ik_headers = {"Authorization": f"Bearer {made_ik.json()['secret']}"}
    RECORDER.take()
    caplog.clear()

    # 1. External agent key omitting required body.items on bokfor-forslag -> 422 WARNING only.
    with caplog.at_level(logging.WARNING, logger="myntos.api.errors"):
        agent_422 = client.post(
            f"/api/v1/companies/{cid}/bank/regler/bokfor-forslag",
            json={"unexpected": NAME},
            headers=key_headers,
        )
    assert agent_422.status_code == 422
    assert RECORDER.take() == []
    api_error_msgs = [rec.getMessage() for rec in caplog.records if rec.name == "myntos.api.errors"]
    assert len(api_error_msgs) == 1
    assert "API key request validation failed on" in api_error_msgs[0]
    assert "body.items:missing" in api_error_msgs[0]
    assert f"/companies/{cid}/" not in api_error_msgs[0]
    assert NAME not in api_error_msgs[0]

    # 2. Approval-gated agent key failing _refuse_what_would_be_refused -> 422 WARNING only.
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="myntos.api.errors"):
        asking_422 = client.post(
            f"/api/v1/companies/{cid}/bank/regler/bokfor-forslag",
            json={},
            headers=asking_headers,
        )
    assert asking_422.status_code == 422
    assert RECORDER.take() == []
    assert "API key request validation failed on" in caplog.text

    # 3. External agent key sending malformed JSON syntax -> 422 WARNING only.
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="myntos.api.errors"):
        agent_bad_json = client.post(
            f"/api/v1/companies/{cid}/bank/regler/bokfor-forslag",
            content='{"items": [',
            headers={**key_headers, "Content-Type": "application/json"},
        )
    assert agent_bad_json.status_code == 422
    assert RECORDER.take() == []
    assert "API key request validation failed on" in caplog.text

    # 4. External integration key (myntos_ik_) sending wrong field type -> 422 WARNING only.
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="myntos.api.errors"):
        ik_422 = ik_client.post(
            f"/api/v1/companies/{cid}/faktura",
            json={"lines": "not-a-list"},
            headers=ik_headers,
        )
    assert ik_422.status_code == 422
    assert RECORDER.take() == []
    assert "API key request validation failed on" in caplog.text

    # 5. External agent-only auth endpoints (/agent/token, /agent/revoke) -> 422 WARNING only.
    token_422 = client.post("/api/v1/agent/token", json={})
    assert token_422.status_code == 422
    revoke_422 = client.post("/api/v1/agent/revoke", json={})
    assert revoke_422.status_code == 422
    assert RECORDER.take() == []

    # 6. First-party browser session sending missing items MUST still record at ERROR to /drift/.
    session_422 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler/bokfor-forslag",
        json={},
    )
    assert session_422.status_code == 422
    [kept_session] = RECORDER.take()
    assert kept_session.exception == "fastapi.exceptions.RequestValidationError"
    assert kept_session.route == "POST /companies/{company_id}/bank/regler/bokfor-forslag"

    # 7. First-party mobile Bearer session token (unprefixed) MUST still record at ERROR.
    mobile_token = client.cookies.get("myntos_session")
    assert mobile_token is not None
    mobile_client = TestClient(client.app, base_url=str(client.base_url))
    mobile_422 = mobile_client.post(
        f"/api/v1/companies/{cid}/bank/regler/bokfor-forslag",
        json={},
        headers={"Authorization": f"Bearer {mobile_token}"},
    )
    assert mobile_422.status_code == 422
    [kept_mobile] = RECORDER.take()
    assert kept_mobile.exception == "fastapi.exceptions.RequestValidationError"

    # 8. Held-approval replay (REPLAY_SCOPE) MUST still record at ERROR even if Bearer were present.
    replay_req = StarletteRequest(
        {
            "type": "http",
            "method": "POST",
            "path": f"/api/v1/companies/{cid}/bank/regler/bokfor-forslag",
            "headers": [(b"authorization", key_headers["Authorization"].encode("ascii"))],
            REPLAY_SCOPE: object(),
        }
    )
    assert _is_external_api_key_request(replay_req) is False


def test_handled_5xx_errors_are_recorded_and_4xx_refusals_stay_warnings(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """502/503 integration failures land on /drift/; 4xx domain refusals log WARNING only."""
    app: FastAPI = client.app  # type: ignore[assignment]
    from myntos.domain.peppol.errors import AccessPointRefusedError, NotRegisteredError

    @app.post("/api/v1/companies/{company_id}/_test_502")
    async def upstream_fail(company_id: int) -> None:
        raise AccessPointRefusedError(f"upstream refused {NAME} ({company_id})", problems=["bad"])

    @app.post("/api/v1/companies/{company_id}/_test_409")
    async def domain_refusal(company_id: int) -> None:
        raise NotRegisteredError(f"{NAME} ({company_id}) not registered")

    with caplog.at_level(logging.WARNING, logger="myntos.api.errors"):
        refused = client.post("/api/v1/companies/4711/_test_409", headers={"Origin": TEST_ORIGIN})
    assert refused.status_code == 409
    assert RECORDER.take() == []
    assert "handled 409 refusal (not_registered)" in caplog.text
    assert "4711" not in caplog.text
    assert NAME not in caplog.text

    failed = client.post("/api/v1/companies/4711/_test_502", headers={"Origin": TEST_ORIGIN})
    assert failed.status_code == 502
    [kept] = RECORDER.take()
    assert kept.route == "POST /api/v1/companies/{company_id}/_test_502"
    assert kept.exception == "myntos.domain.peppol.errors.AccessPointRefusedError"
    assert kept.template == "handled %d error (%s) on %s"
    assert "4711" not in _kept(kept)
    assert NAME not in _kept(kept)


# --- Counted, not repeated ---------------------------------------------------------


def test_the_same_failure_is_counted_and_a_different_one_is_not() -> None:
    def fails(value: str) -> None:
        raise KeyError(value)

    for value in ("a", "b", "c"):
        try:
            fails(value)
        except KeyError:
            log.exception("could not read %s", value)
    try:
        fails("d")
    except KeyError as error:
        log.error("something else entirely", exc_info=error)

    pending = sorted(RECORDER.take(), key=lambda seen: seen.count)

    assert [seen.count for seen in pending] == [1, 3]
    assert pending[1].template == "could not read %s"


def test_only_errors_are_recorded_and_never_the_recorders_own_lines() -> None:
    log.warning("a warning is not a failure")
    logging.getLogger(recorder.__name__).error("a failure to store a failure")

    assert RECORDER.take() == []


def test_a_resolved_failure_that_happens_again_opens_again(database_url: str) -> None:
    def fails() -> None:
        raise KeyError(NAME)

    for _ in range(2):
        try:
            fails()
        except KeyError:
            log.exception("could not read")
    assert _store_pending(database_url) == 1

    async def resolve(db: AsyncSession) -> None:
        [row] = await service.listing(db)
        assert row.count == 2
        first_resolved = utc_now() - timedelta(minutes=1)
        service.set_status(row, ServerErrorStatus.RESOLVED, now=first_resolved)
        # Re-resolving an already-resolved error preserves the original resolved_at timestamp.
        service.set_status(row, ServerErrorStatus.RESOLVED, now=utc_now())
        assert row.resolved_at == first_resolved

    _in_database(database_url, resolve)
    assert [service.status_of(row) for row in _rows(database_url)] == [ServerErrorStatus.RESOLVED]

    try:
        fails()
    except KeyError:
        log.exception("could not read")
    _store_pending(database_url)

    [row] = _rows(database_url)
    assert row.count == 3
    assert service.status_of(row) is ServerErrorStatus.OPEN


def test_what_could_not_be_stored_is_kept_for_the_next_try(
    database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    log.error("the database is the failure")

    def unreachable() -> Any:
        raise ConnectionError("Neon is asleep")

    with caplog.at_level(logging.WARNING, logger=recorder.__name__):
        stored = asyncio.run(recorder.store_pending(unreachable))  # type: ignore[arg-type]

    assert stored == 0
    assert "Could not store 1 recorded failures" in caplog.text
    assert _store_pending(database_url) == 1
    assert [row.template for row in _rows(database_url)] == ["the database is the failure"]


# --- Purged when it stops happening --------------------------------------------------


def test_failures_not_seen_for_the_retention_are_deleted(database_url: str) -> None:
    now = utc_now()
    log.error("old")
    log.error("recent")
    old, recent = sorted(RECORDER.take(), key=lambda seen: seen.template)
    old.first_seen_at = old.last_seen_at = now - timedelta(days=91)

    async def store(db: AsyncSession) -> None:
        await service.store(db, [old, recent])

    _in_database(database_url, store)

    async def purge(db: AsyncSession) -> int:
        return await service.purge(db, retention_days=90, now=now)

    assert _in_database(database_url, purge) == 1
    assert [row.template for row in _rows(database_url)] == ["recent"]


# --- The operator is told -------------------------------------------------------------

OPERATOR = "drift@example.test"


@pytest.fixture
def notify(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A deployment that mails the operator; the settings cache is cleared both ways."""
    monkeypatch.setenv("SERVER_ERROR_NOTIFY_TO", OPERATOR)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.usefixtures("notify")
def test_a_new_failure_mails_the_operator_its_code_and_not_its_values(
    database_url: str,
) -> None:
    outbox = RecordingMailer()
    try:
        raise KeyError(NAME)
    except KeyError:
        log.exception("could not read the books of %s", NAME)

    _store_pending(database_url, outbox)

    mail = outbox.only
    [row] = _rows(database_url)
    assert mail.to == OPERATOR
    assert f"nr. {row.id}:" in mail.text
    assert "«could not read the books of %s»" in mail.text
    assert "KeyError" in mail.text
    assert "/drift/" in mail.text
    assert NAME not in mail.text + mail.subject


@pytest.mark.usefixtures("notify")
def test_a_failure_that_is_still_open_is_not_news(database_url: str) -> None:
    outbox = RecordingMailer()
    log.error("the same thing")
    _store_pending(database_url, outbox)
    recorder.RECORDER.notified_at = None

    log.error("the same thing")
    _store_pending(database_url, outbox)

    assert len(outbox.sent) == 1
    assert [row.count for row in _rows(database_url)] == [2]


@pytest.mark.usefixtures("notify")
def test_one_mail_an_hour_however_much_breaks(database_url: str) -> None:
    outbox = RecordingMailer()
    log.error("first")
    _store_pending(database_url, outbox)
    log.error("second, a minute later")
    _store_pending(database_url, outbox)

    assert len(outbox.sent) == 1

    recorder.RECORDER.notified_at = utc_now() - recorder.QUIET
    log.error("third, after a quiet hour")
    _store_pending(database_url, outbox)

    assert len(outbox.sent) == 2
    assert "«third, after a quiet hour»" in outbox.sent[1].text
    assert "3 er åpne nå." in outbox.sent[1].text


@pytest.mark.usefixtures("notify")
def test_a_failure_that_opens_again_mails_again(database_url: str) -> None:
    outbox = RecordingMailer()
    log.error("fixed, or so it seemed")
    _store_pending(database_url, outbox)

    async def resolve(db: AsyncSession) -> None:
        [row] = await service.listing(db)
        service.set_status(row, ServerErrorStatus.RESOLVED, now=utc_now() - timedelta(minutes=1))

    _in_database(database_url, resolve)
    recorder.RECORDER.notified_at = None
    log.error("fixed, or so it seemed")
    _store_pending(database_url, outbox)

    assert len(outbox.sent) == 2


def test_nobody_is_mailed_unless_somebody_is_named(database_url: str) -> None:
    outbox = RecordingMailer()
    log.error("nobody to tell")

    assert _store_pending(database_url, outbox) == 1
    assert outbox.sent == []


@pytest.mark.usefixtures("notify")
def test_a_burst_names_a_few_and_counts_the_rest(database_url: str) -> None:
    outbox = RecordingMailer()
    for number in range(8):
        log.error(f"route {number} broke")  # noqa: G004 - eight templates on purpose

    _store_pending(database_url, outbox)

    mail = outbox.only
    assert mail.subject == "8 nye feil på serveren i Myntos"
    assert mail.text.count("nr. ") == 5
    assert "… og 3 til" in mail.text


def test_developer_mail_receives_error_notices_when_server_error_notify_to_is_unset(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SERVER_ERROR_NOTIFY_TO", "")
    monkeypatch.setenv("DEVELOPER_MAIL", "dev@example.test")
    get_settings.cache_clear()
    try:
        outbox = RecordingMailer()
        try:
            raise KeyError(NAME)
        except KeyError:
            log.exception("developer alert for %s", NAME)

        _store_pending(database_url, outbox)

        mail = outbox.only
        assert mail.to == "dev@example.test"
        assert "«developer alert for %s»" in mail.text
        assert "KeyError" in mail.text
        assert NAME not in mail.text + mail.subject
    finally:
        get_settings.cache_clear()


def test_server_error_notify_to_takes_precedence_over_developer_mail(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SERVER_ERROR_NOTIFY_TO", OPERATOR)
    monkeypatch.setenv("DEVELOPER_MAIL", "dev@example.test")
    get_settings.cache_clear()
    try:
        outbox = RecordingMailer()
        log.error("both addresses configured")

        _store_pending(database_url, outbox)

        assert outbox.only.to == OPERATOR
    finally:
        get_settings.cache_clear()


def test_blank_developer_mail_sends_nothing(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SERVER_ERROR_NOTIFY_TO", "   ")
    monkeypatch.setenv("DEVELOPER_MAIL", "   ")
    get_settings.cache_clear()
    try:
        outbox = RecordingMailer()
        log.error("blank addresses")

        assert _store_pending(database_url, outbox) == 1
        assert outbox.sent == []
    finally:
        get_settings.cache_clear()


# --- Every failure is logged (Løynd, HTTPException 5xx, integrations) -----------------


def test_explicit_http_exception_5xx_is_recorded_and_4xx_stays_warning(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Explicit 502/503 HTTPExceptions land on /drift/; 4xx stay warnings without leaking detail."""
    from fastapi import HTTPException

    app: FastAPI = client.app  # type: ignore[assignment]

    @app.get("/api/v1/companies/{company_id}/_test_http_502")
    async def http_502(company_id: int) -> None:
        raise HTTPException(status_code=502, detail=f"{NAME} ({company_id})")

    @app.get("/api/v1/companies/{company_id}/_test_http_404")
    async def http_404(company_id: int) -> None:
        raise HTTPException(status_code=404, detail=f"{NAME} ({company_id})")

    with caplog.at_level(logging.WARNING, logger="myntos.api.errors"):
        missing = client.get(
            "/api/v1/companies/4711/_test_http_404", headers={"Origin": TEST_ORIGIN}
        )
    assert missing.status_code == 404
    assert RECORDER.take() == []
    assert "HTTP 404 refusal on GET /api/v1/companies/{company_id}/_test_http_404" in caplog.text
    assert "4711" not in caplog.text
    assert NAME not in caplog.text

    failed = client.get("/api/v1/companies/4711/_test_http_502", headers={"Origin": TEST_ORIGIN})
    assert failed.status_code == 502
    [kept] = RECORDER.take()
    assert kept.route == "GET /api/v1/companies/{company_id}/_test_http_502"
    assert kept.template == "HTTP %d error on %s"
    assert "4711" not in _kept(kept)
    assert NAME not in _kept(kept)


def test_unconfigured_oidc_provider_503_stays_warning_while_broken_key_records(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Bot probes on unconfigured OIDC routes log WARNING only; broken keys still record ERROR."""
    from myntos.auth.oidc import reset_clients

    # Ensure BankID and Apple web OIDC are unconfigured (optional deployment features).
    for env_key in (
        "BANKID_ISSUER",
        "BANKID_CLIENT_ID",
        "BANKID_REDIRECT_URI",
        "BANKID_CLIENT_SECRET",
        "BANKID_JWK",
        "BANKID_JWK_PATH",
        "APPLE_CLIENT_ID",
        "APPLE_TEAM_ID",
        "APPLE_KEY_ID",
        "APPLE_REDIRECT_URI",
        "APPLE_PRIVATE_KEY",
        "APPLE_PRIVATE_KEY_PATH",
    ):
        monkeypatch.delenv(env_key, raising=False)
    get_settings.cache_clear()
    reset_clients()

    try:
        # 1. Intentionally unconfigured BankID/Apple callback & start routes -> 503 WARNING only.
        with caplog.at_level(logging.WARNING, logger="myntos.api.errors"):
            cb_nb = client.get("/api/v1/auth/bankid/callback", follow_redirects=False)
            cb_en = client.get(
                "/api/v1/auth/bankid/callback",
                headers={"Accept-Language": "en"},
                follow_redirects=False,
            )
            start_nb = client.get("/api/v1/auth/bankid/start", follow_redirects=False)
            apple_cb = client.post("/api/v1/auth/apple/callback", follow_redirects=False)

        assert cb_nb.status_code == 503
        assert "BankID" in cb_nb.json()["detail"]
        assert cb_en.status_code == 503
        assert cb_en.json()["detail"] == "Sign-in with BankID is not configured in this deployment."
        assert start_nb.status_code == 503
        assert apple_cb.status_code == 503
        assert RECORDER.take() == []
        assert "HTTP 503 unavailable (provider_not_configured) on GET /{provider}/callback" in (
            caplog.text
        )
        assert "HTTP 503 unavailable (provider_not_configured) on GET /{provider}/start" in (
            caplog.text
        )
        assert "HTTP 503 unavailable (provider_not_configured) on POST /apple/callback" in (
            caplog.text
        )

        # 2. Configured BankID with an unreadable signing key MUST still log ERROR to /drift/
        #    and hide internal key-parse details from the HTTP 503 response.
        monkeypatch.setenv("BANKID_ISSUER", "myntos.test.idura.broker")
        monkeypatch.setenv("BANKID_CLIENT_ID", "test-client")
        monkeypatch.setenv("BANKID_REDIRECT_URI", "https://api.example/api/v1/auth/bankid/callback")
        monkeypatch.setenv("BANKID_JWK", "not-a-valid-key-secret-value")
        get_settings.cache_clear()
        reset_clients()

        broken = client.get("/api/v1/auth/bankid/callback", follow_redirects=False)
        assert broken.status_code == 503
        assert "not-a-valid-key-secret-value" not in broken.text
        assert broken.json()["detail"] == (
            "innlogging med BankID er ikke satt opp i denne installasjonen"
        )
        [kept] = RECORDER.take()
        assert kept.route == "GET /{provider}/callback"
        assert kept.exception == "fastapi.exceptions.HTTPException"
        assert kept.causes[0] == "myntos.auth.oidc.client.ProviderMisconfiguredError"
        assert "myntos.auth.signing_keys.SigningKeyError" in kept.causes
        assert kept.template == "HTTP %d error on %s"
        assert "not-a-valid-key-secret-value" not in _kept(kept)
    finally:
        get_settings.cache_clear()
        reset_clients()


# --- Pure-ASGI capture, route propagation, loop & recursion hardening -------------


def test_post_header_streaming_and_background_task_crashes_are_captured(
    client: TestClient,
) -> None:
    """Pure-ASGI UnhandledErrorMiddleware captures failures after http.response.start."""
    app: FastAPI = client.app  # type: ignore[assignment]

    @app.get("/api/v1/test-stream-crash/{company_id}")
    async def stream_crash(company_id: int) -> StreamingResponse:
        del company_id

        async def chunks() -> AsyncIterator[bytes]:
            yield b"first-chunk\n"
            raise RuntimeError(f"mid-stream boom for {NAME}")

        return StreamingResponse(chunks(), media_type="text/plain")

    @app.get("/api/v1/test-bg-crash/{company_id}")
    async def bg_crash(company_id: int, tasks: BackgroundTasks) -> dict[str, bool]:
        del company_id

        def fail_bg() -> None:
            raise ValueError(f"background crash for {NAME}")

        tasks.add_task(fail_bg)
        return {"ok": True}

    RECORDER.take()
    with pytest.raises(RuntimeError):
        client.get("/api/v1/test-stream-crash/42", headers={"Origin": TEST_ORIGIN})
    stream_recorded = RECORDER.take()
    assert len(stream_recorded) == 1
    assert stream_recorded[0].route == "GET /api/v1/test-stream-crash/{company_id}"
    assert stream_recorded[0].exception == "RuntimeError"
    assert NAME not in _kept(stream_recorded[0])
    assert "42" not in (stream_recorded[0].route or "")

    with pytest.raises(ValueError, match="background crash"):
        client.get("/api/v1/test-bg-crash/99", headers={"Origin": TEST_ORIGIN})
    bg_recorded = RECORDER.take()
    assert len(bg_recorded) == 1
    assert bg_recorded[0].route == "GET /api/v1/test-bg-crash/{company_id}"
    assert bg_recorded[0].exception == "ValueError"
    assert NAME not in _kept(bg_recorded[0])


def test_inner_logger_error_automatically_inherits_route_template(client: TestClient) -> None:
    """Any logger.error inside a request inherits the route template without extra."""
    app: FastAPI = client.app  # type: ignore[assignment]
    inner_logger = logging.getLogger("myntos.tests.inner_service")

    @app.get("/api/v1/test-inner-log/{company_id}")
    async def inner_log(company_id: int) -> dict[str, bool]:
        inner_logger.error("Inner service failed for %s", company_id)
        return {"ok": True}

    RECORDER.take()
    resp = client.get("/api/v1/test-inner-log/777", headers={"Origin": TEST_ORIGIN})
    assert resp.status_code == 200
    [kept] = RECORDER.take()
    assert kept.logger == "myntos.tests.inner_service"
    assert kept.route == "GET /api/v1/test-inner-log/{company_id}"
    assert "777" not in _kept(kept)


def test_notify_failure_suppresses_recursion_and_preserves_quiet_hour(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mail failures inside _notify do not recurse into RECORDER or start the quiet hour."""
    from myntos.core.mail import Delivery, Mail

    monkeypatch.setenv("SERVER_ERROR_NOTIFY_TO", "drift@myntos.no")
    get_settings.cache_clear()
    RECORDER.notified_at = None

    class FailingLoggingMailer:
        configured = True

        async def send(self, mail: Mail) -> Delivery:
            del mail
            logging.getLogger("myntos.core.mail").error("Simulated mail failure")
            return Delivery(sent=False, error="SMTPException")

    log.error("Trigger error notice once")
    assert _store_pending(database_url, mailer=FailingLoggingMailer()) == 1  # type: ignore[arg-type]
    # Because _notify suppresses recording, the mail ERROR did NOT enter RECORDER.
    assert RECORDER.take() == []
    # Because delivery failed, quiet hour was NOT armed.
    assert RECORDER.notified_at is None

    # A subsequent successful delivery DOES arm notified_at.
    ok_mailer = RecordingMailer()
    log.error("Trigger second error notice")
    assert _store_pending(database_url, mailer=ok_mailer) == 1
    assert len(ok_mailer.sent) == 1
    assert RECORDER.notified_at is not None


def test_log_level_critical_still_records_errors_in_recorder() -> None:
    """Setting LOG_LEVEL=CRITICAL must not drop ERROR records before RECORDER sees them."""
    from myntos.main import _log_our_own

    try:
        _log_our_own("CRITICAL")
        RECORDER.take()
        logging.getLogger("myntos.tests.critical_check").error("Still recorded under CRITICAL")
        recorded = RECORDER.take()
        assert len(recorded) == 1
        assert recorded[0].template == "Still recorded under CRITICAL"
    finally:
        _log_our_own("INFO")


# --- Client-side browser errors (POST /api/v1/klientfeil) -------------------------


def test_client_error_route_records_sanitized_browser_errors_and_deduplicates_across_deploys(
    client: TestClient, database_url: str
) -> None:
    """Browser reports strip PII, normalize routes, and merge across Vite asset hashes."""
    from myntos.api.v1 import client_errors

    client_errors.reset_rate_limit()
    RECORDER.take()

    headers = {"Origin": TEST_ORIGIN}
    first = client.post(
        "/api/v1/klientfeil",
        headers=headers,
        json={
            "app": "web",
            "kind": "unhandled_error",
            "exception": "TypeError",
            "page": "/companies/42/faktura/550e8400-e29b-41d4-a716-446655440000?secret=abc#top",
            "frames": [
                {
                    "file": "https://evil.example/ext.js",
                    "line": 1,
                    "function": "ignored",
                    "code": "should never be kept",
                },
                {
                    "file": "/_astro/faktura.CPaoaM5R.js",
                    "line": 118,
                    "function": "renderInvoice",
                    "code": NAME,
                },
            ],
        },
    )
    assert first.status_code == 204

    # Same bug after a new frontend deploy with a different 8-char Vite hash -> same fingerprint.
    second = client.post(
        "/api/v1/klientfeil",
        headers=headers,
        json={
            "app": "web",
            "kind": "unhandled_error",
            "exception": "TypeError",
            "page": "/companies/99/faktura/12345678-1234-1234-1234-1234567890ab",
            "frames": [
                {
                    "file": "/_astro/faktura.ZZ99YY88.js",
                    "line": 124,
                    "function": "renderInvoice",
                }
            ],
        },
    )
    assert second.status_code == 204

    assert _store_pending(database_url) == 1
    [row] = _rows(database_url)
    assert row.logger == "myntos.frontend.web"
    assert row.template == "Unhandled error in browser"
    assert row.route == "/companies/{id}/faktura/{id}"
    assert row.exception == "TypeError"
    assert row.count == 2
    assert row.frames == [
        {
            "file": "/_astro/faktura.ZZ99YY88.js",
            "line": 124,
            "function": "renderInvoice",
            "code": None,
        }
    ]
    assert NAME not in json.dumps(row.frames)
    assert "secret" not in (row.route or "")
    assert "42" not in (row.route or "")


def test_client_error_route_rejects_bad_origin_and_malformed_body_without_spamming_recorder(
    client: TestClient,
) -> None:
    """Hostile or malformed client-error requests must never log ERROR into RECORDER."""
    from myntos.api.v1 import client_errors

    client_errors.reset_rate_limit()
    RECORDER.take()

    # Untrusted / missing Origin -> 403, nothing recorded.
    r_no_origin = client.post("/api/v1/klientfeil", json={"app": "web"})
    assert r_no_origin.status_code == 403
    r_bad_origin = client.post(
        "/api/v1/klientfeil",
        headers={"Origin": "https://attacker.example"},
        json={"app": "web", "kind": "unhandled_error", "page": "/"},
    )
    assert r_bad_origin.status_code == 403

    # Malformed JSON, unknown app, unknown kind, and oversized payload -> 400, zero RECORDER rows.
    headers = {"Origin": TEST_ORIGIN}
    bad_json = client.post("/api/v1/klientfeil", headers=headers, content=b"{not-json")
    assert bad_json.status_code == 400
    assert (
        client.post(
            "/api/v1/klientfeil",
            headers=headers,
            json={"app": "unknown", "kind": "unhandled_error", "page": "/"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/klientfeil",
            headers=headers,
            json={"app": "web", "kind": "custom_pii_template", "page": "/"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/klientfeil",
            headers=headers,
            content=b"{" + b"a" * (client_errors.MAX_BODY_BYTES + 10) + b"}",
        ).status_code
        == 400
    )
    assert RECORDER.take() == []


def test_client_error_route_is_suppressed_from_uvicorn_access_log() -> None:
    """Access-log filter drops /api/v1/klientfeil lines so no IP is tied to reports."""
    from myntos.api.v1 import client_errors

    filt = client_errors._NotClientErrorRoute()
    access = logging.getLogger("uvicorn.access")
    rec_client = access.makeRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("203.0.113.10", "POST", "/api/v1/klientfeil", "1.1", 204),
        None,
    )
    rec_other = access.makeRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("203.0.113.10", "GET", "/api/v1/health", "1.1", 200),
        None,
    )
    assert filt.filter(rec_client) is False
    assert filt.filter(rec_other) is True


def test_client_error_route_preserves_root_page_inline_frame(
    client: TestClient, database_url: str
) -> None:
    """An inline script frame on '/' matches page='/' instead of being stripped by _FILE_RE."""
    from myntos.api.v1 import client_errors

    client_errors.reset_rate_limit()
    RECORDER.take()

    resp = client.post(
        "/api/v1/klientfeil",
        headers={"Origin": TEST_ORIGIN},
        json={
            "app": "web",
            "kind": "unhandled_error",
            "exception": "TypeError",
            "page": "/",
            "frames": [{"file": "/", "line": 225, "function": "initDashboard"}],
        },
    )
    assert resp.status_code == 204
    assert _store_pending(database_url) == 1
    [row] = _rows(database_url)
    assert row.route == "/"
    assert row.frames == [{"file": "/", "line": 225, "function": "initDashboard", "code": None}]


def test_client_error_route_drops_frameless_and_anonymous_line_one_injections(
    client: TestClient, database_url: str
) -> None:
    """Frameless or single-frame <page>:1 <anonymous>/<global> web unhandled_error reports drop."""
    from myntos.api.v1 import client_errors

    client_errors.reset_rate_limit()
    RECORDER.take()

    headers = {"Origin": TEST_ORIGIN}
    # Frameless WKWebView / WKUserScript / extension unhandled_error reports (and line-1
    # document injections, including from cached pre-deploy tabs) return 204 and record zero rows.
    for page, frames in (
        ("/", []),
        ("/funksjoner/", []),
        ("/", [{"file": "/", "line": 1, "function": "<anonymous>"}]),
        ("/", [{"file": "/", "line": 1, "function": "<global>"}]),
        ("/priser/", [{"file": "/priser/", "line": 1, "function": "<anonymous>"}]),
    ):
        res = client.post(
            "/api/v1/klientfeil",
            headers=headers,
            json={
                "app": "web",
                "kind": "unhandled_error",
                "exception": "Error",
                "page": page,
                "frames": frames,
            },
        )
        assert res.status_code == 204
    assert _store_pending(database_url) == 0
    assert _rows(database_url) == []

    # Explicit first-party caught_error with empty frames is still recorded.
    caught_res = client.post(
        "/api/v1/klientfeil",
        headers=headers,
        json={
            "app": "web",
            "kind": "caught_error",
            "exception": "Error",
            "page": "/",
            "frames": [],
        },
    )
    assert caught_res.status_code == 204

    # Legitimate /_astro/ line-1 bundle error is still recorded.
    bundle_res = client.post(
        "/api/v1/klientfeil",
        headers=headers,
        json={
            "app": "web",
            "kind": "unhandled_error",
            "exception": "ReferenceError",
            "page": "/",
            "frames": [
                {
                    "file": "/_astro/BaseLayout.12345678.js",
                    "line": 1,
                    "function": "<anonymous>",
                }
            ],
        },
    )
    assert bundle_res.status_code == 204
    assert _store_pending(database_url) == 2
    rows = _rows(database_url)
    bundle_row = next(r for r in rows if r.exception == "ReferenceError")
    assert bundle_row.frames == [
        {
            "file": "/_astro/BaseLayout.12345678.js",
            "line": 1,
            "function": "<anonymous>",
            "code": None,
        }
    ]


def test_client_error_route_accepts_mobile_app_reports_without_browser_origin(
    client: TestClient, database_url: str
) -> None:
    """Native mobile reports require X-Myntos-Client: mobile_app and no browser Origin."""
    from myntos.api.v1 import client_errors

    client_errors.reset_rate_limit()
    RECORDER.take()

    # Browser origin cannot spoof mobile bucket; mobile header cannot spoof web bucket.
    assert (
        client.post(
            "/api/v1/klientfeil",
            headers={"Origin": TEST_ORIGIN, "X-Myntos-Client": "mobile_app"},
            json={"app": "mobile", "kind": "upload_error", "page": "/bilag"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/klientfeil",
            headers={"X-Myntos-Client": "mobile_app"},
            json={"app": "web", "kind": "unhandled_error", "page": "/"},
        ).status_code
        == 403
    )

    resp = client.post(
        "/api/v1/klientfeil",
        headers={"X-Myntos-Client": "mobile_app"},
        json={
            "app": "mobile",
            "kind": "upload_error",
            "exception": "Error",
            "page": "/companies/42/mottak/last-opp?foo=bar",
            "frames": [
                {
                    "file": "mobile/src/lib/api/core.ts",
                    "line": 144,
                    "function": "apiRequest",
                    "code": NAME,
                }
            ],
        },
    )
    assert resp.status_code == 204
    assert _store_pending(database_url) == 1
    [row] = _rows(database_url)
    assert row.logger == "myntos.frontend.mobile"
    assert row.template == "File upload failed in mobile app"
    assert row.route == "/companies/{id}/mottak/last-opp"
    assert row.exception == "Error"
    assert row.frames == [
        {
            "file": "mobile/src/lib/api/core.ts",
            "line": 144,
            "function": "apiRequest",
            "code": None,
        }
    ]
    assert NAME not in json.dumps(row.frames)


def test_unexpected_write_domain_error_on_get_route_is_recorded_at_error(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Write/posting 4xx domain errors escaping GET routes reach /drift/; POST stays WARNING."""
    app: FastAPI = client.app  # type: ignore[assignment]
    from myntos.domain.ledger.posting import TaxRateNotFoundError

    @app.get("/api/v1/companies/{company_id}/_test_read_tax_rate_bug")
    async def read_tax_bug(company_id: int) -> None:
        raise TaxRateNotFoundError(f"missing rate for {NAME} ({company_id})")

    @app.post("/api/v1/companies/{company_id}/_test_post_tax_rate_refusal")
    async def post_tax_refusal(company_id: int) -> None:
        raise TaxRateNotFoundError(f"missing rate for {NAME} ({company_id})")

    RECORDER.take()
    with caplog.at_level(logging.WARNING, logger="myntos.api.errors"):
        refused = client.post(
            "/api/v1/companies/4711/_test_post_tax_rate_refusal",
            headers={"Origin": TEST_ORIGIN},
        )
    assert refused.status_code == 422
    assert RECORDER.take() == []
    assert "handled 422 refusal (tax_rate_not_found)" in caplog.text

    broken_read = client.get("/api/v1/companies/4711/_test_read_tax_rate_bug")
    assert broken_read.status_code == 422
    [kept] = RECORDER.take()
    assert kept.route == "GET /api/v1/companies/{company_id}/_test_read_tax_rate_bug"
    assert kept.exception == "myntos.domain.ledger.posting.TaxRateNotFoundError"
    assert kept.template == "unexpected %d error (%s) on read route %s"
    assert "4711" not in _kept(kept)
    assert NAME not in _kept(kept)


async def test_client_disconnect_through_full_asgi_stack_logs_no_error(
    client: TestClient,
) -> None:
    """Client disconnect mid-request must not trigger BaseHTTPMiddleware's No response error.

    With pure-ASGI ``RequestLanguageMiddleware``, ``IdempotencyMiddleware``, and
    ``SecurityHeadersMiddleware``, ``UnhandledErrorMiddleware`` returning cleanly
    on ``ClientDisconnect`` unwinds the entire ASGI stack silently (including
    ``POST /api/v1/mcp`` where ``request.json()`` reads the body).
    """
    from starlette.types import Message

    app: FastAPI = client.app  # type: ignore[assignment]
    sent: list[Message] = []

    async def disconnected_receive() -> Message:
        return {"type": "http.disconnect"}

    async def capture_send(message: Message) -> None:
        sent.append(message)

    @app.post("/api/v1/_test_disconnect_body")
    async def read_body_route(request: Request) -> dict[str, bool]:
        await request.json()
        return {"ok": True}

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": "/api/v1/_test_disconnect_body",
        "raw_path": b"/api/v1/_test_disconnect_body",
        "query_string": b"",
        "headers": [
            (b"host", b"api.myntos.no"),
            (b"content-type", b"application/json"),
            (b"accept-language", b"en"),
        ],
        "client": ("127.0.0.1", 12345),
        "server": ("api.myntos.no", 443),
    }

    RECORDER.take()
    await app(scope, disconnected_receive, capture_send)
    assert sent == []
    assert RECORDER.take() == []


async def test_client_disconnect_releases_claimed_idempotency_key(
    client: TestClient,
) -> None:
    """A disconnect after claiming an Idempotency-Key deletes the in-progress lock cleanly."""
    from starlette.requests import ClientDisconnect
    from starlette.types import Message

    from myntos.api.errors import UnhandledErrorMiddleware
    from myntos.api.v1.saft_innlesing import get_import_sessions
    from myntos.auth.idempotency import IdempotencyMiddleware, PendingIdempotency
    from myntos.domain.identity.models import IdempotencyRecord

    app: FastAPI = client.app  # type: ignore[assignment]
    sessions = app.dependency_overrides[get_import_sessions]()

    now = utc_now()
    async with sessions() as db:
        row = IdempotencyRecord(
            actor_key="user:1",
            company_scope=1,
            method="POST",
            path="/api/v1/_test_idem_disconnect",
            idempotency_key="disconnect-cleanup-1",
            request_hash="a" * 64,
            state="in_progress",
            created_at=now,
            expires_at=now + timedelta(hours=1),
        )
        db.add(row)
        await db.commit()
        record_id = row.id

    async def inner_app(scope: dict[str, object], receive: object, send: object) -> None:
        del receive, send
        state = scope.setdefault("state", {})
        assert isinstance(state, dict)
        state["idempotency_pending"] = PendingIdempotency(record_id=record_id, sessions=sessions)
        raise ClientDisconnect

    stack = IdempotencyMiddleware(UnhandledErrorMiddleware(inner_app))  # type: ignore[arg-type]
    sent: list[Message] = []

    async def recv() -> Message:
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    RECORDER.take()
    await stack(
        {"type": "http", "method": "POST", "path": "/api/v1/_test_idem_disconnect", "headers": []},
        recv,
        send,
    )
    assert sent == []
    assert RECORDER.take() == []
    async with sessions() as db:
        assert await db.get(IdempotencyRecord, record_id) is None
