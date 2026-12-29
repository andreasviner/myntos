"""Regression tests for pass-2 audit of ``be-ops-audit-feedback``."""

from __future__ import annotations

import asyncio
import io
import logging
import zlib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from PIL import Image, ImageOps
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.api.v1 import feedback as feedback_api
from myntos.api.v1 import operator as operator_api
from myntos.api.v1 import status as status_api
from myntos.auth.operator import new_key
from myntos.core.config import get_settings
from myntos.domain.audit import list_events
from myntos.domain.data_sharing.models import DataSharingLevel
from myntos.domain.data_sharing.service import choose as choose_data_sharing
from myntos.domain.feedback import _screenshot_worker, attachments
from myntos.domain.feedback import service as feedback_service
from myntos.domain.feedback.errors import FeedbackBusyError
from myntos.domain.feedback.models import Feedback, FeedbackKind, FeedbackSource, FeedbackStatus
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.server_errors import recorder
from myntos.domain.server_errors import service as server_error_service
from myntos.domain.server_errors.models import ServerError
from myntos.domain.server_errors.service import ServerErrorStatus
from myntos.domain.status import service as status_service
from myntos.domain.status.models import IncidentImpact, IncidentStatus
from tests.conftest import register, write


@pytest.fixture
def operator_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key, digest = new_key()
    monkeypatch.setenv("OPERATOR_KEY_SHA256", digest)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _op_headers(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def _access_record(path: str) -> logging.LogRecord:
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("203.0.113.9:0", "GET", path, "1.1", 200),
        None,
    )


# --- 1. Feedback access-log percent-encoding suppression ----------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/%74ilbakemeldinger",
        "/api/v1/%74ilbakemeldinger/SECRET_REFERENCE_1234",
        "/api/v1/tilbakemeldinger%2FSECRET_REFERENCE_1234",
        "/api/v1/tilbakemeldinger%2fSECRET_REFERENCE_1234%2fskjermbilde?foo=bar",
        "//api/v1/%74ilbakemeldinger%2F%2FSECRET_REFERENCE_1234",
        "/api/v1/tilbakemeldinger%3Ffoo=bar",
    ],
)
def test_feedback_access_log_filter_suppresses_percent_encoded_paths(path: str) -> None:
    filt = feedback_api._NotTheFeedbackRoutes()
    assert filt.filter(_access_record(path)) is False


def test_feedback_access_log_filter_keeps_unrelated_percent_encoded_paths() -> None:
    filt = feedback_api._NotTheFeedbackRoutes()
    assert filt.filter(_access_record("/api/v1/%74ilbakemeldinger-annet")) is True
    assert filt.filter(_access_record("/api/v1/%68ealth")) is True


# --- 2. Feedback screenshot worker, OSError cleanup, rate limit & naive datetimes ---


@pytest.mark.parametrize(
    "exc",
    [
        EOFError("truncated stream"),
        OverflowError("huge exif rational"),
        AttributeError("bad exif tag"),
        zlib.error("corrupt deflate"),
    ],
)
def test_screenshot_worker_maps_malformed_media_exceptions_to_value_error(
    monkeypatch: pytest.MonkeyPatch, exc: Exception
) -> None:
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), color=(10, 20, 30)).save(buf, format="PNG")
    raw = buf.getvalue()

    def _boom(_img: Any) -> Any:
        raise exc

    monkeypatch.setattr(ImageOps, "exif_transpose", _boom)
    with pytest.raises(ValueError, match="malformed screenshot"):
        _screenshot_worker.normalize_screenshot_bytes(raw)


async def test_delete_screenshot_object_swallows_local_oserror() -> None:
    class _FailingLocalStorage:
        async def delete(self, key: str) -> None:
            del key
            raise PermissionError("simulated local unlink failure")

    # Best-effort cleanup must never raise OSError after a committed delete/swap.
    await attachments.delete_screenshot_object(_FailingLocalStorage(), "2026/abc.png")  # type: ignore[arg-type]


def test_feedback_rate_limits_fail_closed_on_zero_and_handle_naive_datetimes() -> None:
    feedback_service.forget_rate_limits()
    try:
        with pytest.raises(FeedbackBusyError):
            feedback_service.check_screenshot_upload_rate_limit(max_per_hour=0)
        with pytest.raises(FeedbackBusyError):
            feedback_service.check_screenshot_upload_rate_limit(max_per_hour=-5)

        naive_t1 = datetime(2026, 3, 15, 10, 0, 0)
        aware_t2 = datetime(2026, 3, 15, 10, 10, 0, tzinfo=UTC)
        feedback_service.check_screenshot_upload_rate_limit(max_per_hour=2, now=naive_t1)
        feedback_service.check_screenshot_upload_rate_limit(max_per_hour=2, now=aware_t2)
        with pytest.raises(FeedbackBusyError):
            feedback_service.check_screenshot_upload_rate_limit(max_per_hour=2, now=aware_t2)

        assert feedback_service.claim_notice_slot(now=naive_t1) is True
        assert feedback_service.claim_notice_slot(now=aware_t2) is False
        assert feedback_service.claim_notice_slot(now=aware_t2 + timedelta(hours=1)) is True
    finally:
        feedback_service.forget_rate_limits()


# --- 3. PostgreSQL int32 ID bounds across operator feedback, errors & status --------


@pytest.mark.parametrize("bad_id", [0, -1, 2_147_483_648, 99_999_999_999])
def test_operator_routes_return_404_for_out_of_int32_range_ids(
    client: TestClient, operator_key: str, bad_id: int
) -> None:
    headers = _op_headers(operator_key)

    fb_img = client.get(f"/api/v1/drift/tilbakemeldinger/{bad_id}/skjermbilde", headers=headers)
    assert fb_img.status_code == 404
    assert fb_img.json()["code"] == "feedback_not_found"

    fb_status = client.put(
        f"/api/v1/drift/tilbakemeldinger/{bad_id}/status",
        json={"status": "read"},
        headers=headers,
    )
    assert fb_status.status_code == 404
    assert fb_status.json()["code"] == "feedback_not_found"

    fb_mail = client.post(
        f"/api/v1/drift/tilbakemeldinger/{bad_id}/epost",
        json={"message": "Takk!", "mark_done": False},
        headers=headers,
    )
    assert fb_mail.status_code == 404
    assert fb_mail.json()["code"] == "feedback_not_found"

    err_status = client.put(
        f"/api/v1/drift/feil/{bad_id}/status",
        json={"status": "resolved"},
        headers=headers,
    )
    assert err_status.status_code == 404
    assert err_status.json()["code"] == "server_error_not_found"

    inc_patch = client.patch(
        f"/api/v1/drift/status/hendelser/{bad_id}",
        json={"status": "resolved"},
        headers=headers,
    )
    assert inc_patch.status_code == 404
    assert inc_patch.json()["code"] == "status_incident_not_found"

    inc_del = client.delete(
        f"/api/v1/drift/status/hendelser/{bad_id}",
        headers=headers,
    )
    assert inc_del.status_code == 404
    assert inc_del.json()["code"] == "status_incident_not_found"


# --- 4. Server errors cancellation safety, NUL/surrogate stripping & int32 clamp ----


async def test_store_pending_requeues_occurrences_on_cancellation_for_shutdown_flush(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder.RECORDER.take()
    log = logging.getLogger("myntos.tests.cancel_flush")
    log.error("shutdown flush must not drop this error")

    engine = create_async_engine(database_url)
    try:
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def _cancel_during_store(*_args: Any, **_kwargs: Any) -> list[ServerError]:
            raise asyncio.CancelledError

        monkeypatch.setattr(server_error_service, "store", _cancel_during_store)
        with pytest.raises(asyncio.CancelledError):
            await recorder.store_pending(sessions)

        # Cancelled flush must restore the taken item without burning retry caps.
        monkeypatch.undo()
        stored = await recorder.store_pending(sessions)
        assert stored == 1

        async with sessions() as db:
            rows = await server_error_service.listing(db)
            assert [row.template for row in rows] == ["shutdown flush must not drop this error"]
    finally:
        await engine.dispose()


def test_recorder_strips_nul_bytes_surrogates_handles_bad_exc_info_and_clamps_count(
    database_url: str,
) -> None:
    record = logging.LogRecord(
        "myntos.test\x00logger",
        logging.ERROR,
        "",
        0,
        "template\x00with\ud800surrogate",
        (),
        None,
        func=None,
    )
    record.exc_info = True  # type: ignore[assignment]
    setattr(record, recorder.ROUTE_ATTRIBUTE, "GET /api/v1/test\x00route")

    occ = recorder.boil_down(record)
    assert "\x00" not in occ.logger
    assert "\x00" not in occ.template
    assert "\x00" not in (occ.route or "")
    assert occ.exception is None
    assert occ.frames[0]["function"] == "<unknown>"
    occ.template.encode("utf-8")

    # Client error sanitization also strips NUL bytes.
    recorder.RECORDER.take()
    recorder.record_client_error(
        logger_name="myntos.frontend.web\x00",
        template="Client\x00error",
        route="/faktura\x00/",
        exception="Error\x00",
        frames=[{"file": "/_astro/app.js\x00", "line": 10, "function": "run\x00", "code": None}],
    )
    [client_occ] = recorder.RECORDER.take()
    assert "\x00" not in client_occ.logger
    assert "\x00" not in client_occ.template
    assert "\x00" not in (client_occ.route or "")
    assert "\x00" not in (client_occ.exception or "")
    assert "\x00" not in client_occ.frames[0]["file"]
    assert "\x00" not in client_occ.frames[0]["function"]

    # Mixed naive/aware absorb + int32 count clamping in store().
    naive_ts = datetime(2026, 3, 15, 10, 0, 0)
    aware_ts = datetime(2026, 3, 15, 10, 5, 0, tzinfo=UTC)
    occ_a = recorder.Occurrence(
        fingerprint="c" * 64,
        logger="myntos.test",
        template="storm",
        route=None,
        exception="RuntimeError",
        causes=[],
        frames=[],
        first_seen_at=naive_ts,
        last_seen_at=naive_ts,
        count=2_147_483_640,
    )
    occ_b = recorder.Occurrence(
        fingerprint="c" * 64,
        logger="myntos.test",
        template="storm",
        route=None,
        exception="RuntimeError",
        causes=[],
        frames=[],
        first_seen_at=aware_ts,
        last_seen_at=aware_ts,
        count=100,
    )
    occ_a.absorb(occ_b)
    assert occ_a.last_seen_at == aware_ts

    async def persist() -> int:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await server_error_service.store(db, [occ_a])
                await db.commit()
                [row] = await server_error_service.listing(db)
                return row.count
        finally:
            await engine.dispose()

    assert asyncio.run(persist()) == 2_147_483_647


# --- 5. Operator watcher hardening & component schema limit -------------------------


def test_operator_watcher_rejects_oversized_or_deeply_nested_state_and_blank_notes(
    client: TestClient,
    operator_key: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deep = tmp_path / "deep.json"
    deep.write_text("[" * 5000 + "]" * 5000, encoding="utf-8")
    monkeypatch.setenv("ERROR_WATCHER_STATE_FILE", str(deep))
    assert operator_api._load_watcher_state() is None

    big = tmp_path / "big.json"
    big.write_bytes(b" " * (operator_api._MAX_WATCHER_STATE_BYTES + 16))
    monkeypatch.setenv("ERROR_WATCHER_STATE_FILE", str(big))
    assert operator_api._load_watcher_state() is None

    now = datetime.now(UTC)
    agent = operator_api._resolve_agent_status(
        {"errors": {"myntos#1": {"state": "blocked", "note": "   \t  "}}},
        program="myntos",
        number=1,
        status=ServerErrorStatus.OPEN,
        now=now,
    )
    assert agent.state == "blocked"
    assert agent.note is None

    oversized_comp = client.post(
        "/api/v1/drift/status/hendelser",
        headers=_op_headers(operator_key),
        json={
            "title": "Test",
            "body": "Test",
            "affected_components": ["a" * 65],
        },
    )
    assert oversized_comp.status_code == 422


# --- 6. Status probe timeouts, mid-request degradation & savepoint cache hook -------


async def test_status_probe_timeout_and_followup_query_failure_degrade_to_outage(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_async_engine(database_url)
    try:
        sf = async_sessionmaker(engine, expire_on_commit=False)

        # 1. Hung SELECT 1 hits probe timeout cleanly and rolls back.
        monkeypatch.setattr(status_service, "_DB_PROBE_TIMEOUT_SECONDS", 0.05)
        async with sf() as db:

            async def _hang(_stmt: Any, *_a: Any, **_kw: Any) -> Any:
                await asyncio.sleep(5)

            monkeypatch.setattr(db, "execute", _hang)
            probe = await status_service.run_live_probe(db)
            assert probe.db_ok is False
            assert probe.overall == "outage"

        # 2. SELECT 1 succeeds, then StatusCheck query fails -> build_public_status
        #    returns a clean 200-ready outage snapshot instead of crashing with 500.
        monkeypatch.setattr(status_service, "_DB_PROBE_TIMEOUT_SECONDS", 5.0)
        async with sf() as db:
            orig_execute = db.execute
            calls = 0

            async def _fail_second(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                nonlocal calls
                calls += 1
                if calls >= 2:
                    raise RuntimeError("simulated mid-request DB drop")
                return await orig_execute(stmt, *args, **kwargs)

            monkeypatch.setattr(db, "execute", _fail_second)
            snap = await status_service.build_public_status(db)
            assert snap.status == "outage"
            by_id = {c.id: c.status for c in snap.components}
            assert by_id["database"] == "outage"
            assert by_id["auth"] == "outage"
    finally:
        await engine.dispose()


async def test_status_cache_invalidation_is_savepoint_aware_and_does_not_leak_listeners(
    database_url: str,
) -> None:
    engine = create_async_engine(database_url)
    try:
        sf = async_sessionmaker(engine, expire_on_commit=False)
        async with sf() as db:
            v0 = status_service.public_status_cache_version()
            # Savepoint commit followed by outer rollback must NEVER invalidate cache.
            async with db.begin_nested():
                await status_service.create_incident(
                    db,
                    title="Temp",
                    body="Temp",
                    status=IncidentStatus.INVESTIGATING,
                    impact=IncidentImpact.MINOR,
                    affected_components=["api"],
                )
            assert status_service.public_status_cache_version() == v0
            await db.rollback()
            assert status_service.public_status_cache_version() == v0

            # Savepoint rollback followed by outer commit must NOT invalidate cache.
            try:
                async with db.begin_nested():
                    await status_service.create_incident(
                        db,
                        title="Rolled back",
                        body="Rolled back",
                        status=IncidentStatus.INVESTIGATING,
                        impact=IncidentImpact.MINOR,
                        affected_components=["api"],
                    )
                    raise RuntimeError("abort savepoint")
            except RuntimeError:
                pass
            await db.commit()
            assert status_service.public_status_cache_version() == v0

            # Savepoint commit followed by outer commit invalidates exactly once.
            async with db.begin_nested():
                await status_service.create_incident(
                    db,
                    title="Committed",
                    body="Committed",
                    status=IncidentStatus.INVESTIGATING,
                    impact=IncidentImpact.MINOR,
                    affected_components=["api"],
                )
            assert status_service.public_status_cache_version() == v0
            await db.commit()
            assert status_service.public_status_cache_version() == v0 + 1

            # Repeated commits on the same session must keep O(1) listener count.
            before_listeners = len(db.sync_session.dispatch.after_rollback)
            for idx in range(5):
                await status_service.create_incident(
                    db,
                    title=f"Notice {idx}",
                    body="Body",
                    status=IncidentStatus.RESOLVED,
                    impact=IncidentImpact.NONE,
                    affected_components=[],
                )
                await db.commit()
            after_listeners = len(db.sync_session.dispatch.after_rollback)
            assert after_listeners == before_listeners
            assert status_service.public_status_cache_version() == v0 + 6
    finally:
        status_api.clear_public_status_cache()
        await engine.dispose()


# --- 7. Data sharing refuses non-NONE on closed companies ---------------------------


async def test_data_sharing_choose_refuses_enabling_on_closed_company(
    database_url: str,
) -> None:
    engine = create_async_engine(database_url)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            closed = Company(
                id=1,
                data_sharing="none",
                closed_at=datetime(2026, 3, 1, tzinfo=UTC),
            )
            with pytest.raises(CompanyNotFoundError):
                await choose_data_sharing(db, closed, DataSharingLevel.USAGE, user_id=None)
            # Resetting to NONE remains permitted (e.g. during company closure).
            same = await choose_data_sharing(db, closed, DataSharingLevel.NONE, user_id=None)
            assert same.data_sharing == "none"
    finally:
        await engine.dispose()


# --- 8. Audit trail clamps huge direct offset cleanly -------------------------------


def test_audit_list_events_clamps_huge_offset_without_overflow(
    client: TestClient, database_url: str
) -> None:
    session = register(client, email="audit-offset@example.no", full_name="Offset Test")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "Offset AS",
            "first_financial_year": 2026,
            "organisation_form": "AS",
            "vat_registered": True,
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    async def check() -> None:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                company = await db.scalar(sa.select(Company).where(Company.id == cid))
                assert company is not None
                page = await list_events(db, company=company, limit=50, offset=10**25)
                assert page.offset == 2_147_483_647
                assert page.entries == []
                assert page.total >= 1
        finally:
            await engine.dispose()

    asyncio.run(check())


# --- 9. Feedback item created with naive timestamp still works cleanly --------------


async def test_feedback_service_handles_naive_timestamps_in_submit_and_purge(
    database_url: str,
) -> None:
    feedback_service.forget_rate_limits()
    engine = create_async_engine(database_url)
    try:
        sf = async_sessionmaker(engine, expire_on_commit=False)
        naive_old = datetime(2024, 1, 1, 12, 0, 0)
        naive_now = datetime(2026, 3, 15, 12, 0, 0)
        async with sf() as db:
            item, _ref = await feedback_service.submit(
                db,
                feedback_service.Submission(
                    kind=FeedbackKind.BUG,
                    text="En testmelding med naivt tidsstempel.",
                    source=FeedbackSource.PERSON,
                ),
                max_per_hour=10,
                max_unread=10,
                now=naive_old,
            )
            feedback_service.set_status(item, FeedbackStatus.DONE, now=naive_old)
            await db.commit()

        async with sf() as db:
            purged = await feedback_service.purge_closed(db, retention_days=365, now=naive_now)
            await db.commit()
            assert purged == 1
            remaining = await db.scalar(sa.select(sa.func.count()).select_from(Feedback))
            assert remaining == 0
    finally:
        feedback_service.forget_rate_limits()
        await engine.dispose()
