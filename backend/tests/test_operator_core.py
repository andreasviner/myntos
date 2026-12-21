"""Standalone core tests for the operator's page (``/api/v1/drift/*``).

Verifies that a self-hosted Myntos deployment without optional plugins
(such as ``myntos-ki``) can read and resolve server errors, manage feedback
statuses, thank a sender who left an address, and read aggregate deployment
statistics behind ``OPERATOR_KEY_SHA256``.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from myntos.auth.operator import new_key
from myntos.core.config import Settings, get_settings
from tests.conftest import RecordingMailer, register, write

FEEDBACK = "/api/v1/drift/tilbakemeldinger"
ERRORS = "/api/v1/drift/feil"
STATS = "/api/v1/drift/statistikk"


@pytest.fixture
def operator_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key, digest = new_key()
    monkeypatch.setenv("OPERATOR_KEY_SHA256", digest)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _as(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def test_core_drift_routes_stay_off_without_operator_key(client: TestClient) -> None:
    for path in (FEEDBACK, ERRORS, STATS):
        resp = client.get(path)
        assert resp.status_code == 404
        assert resp.json()["code"] == "operator_page_off"


def test_core_drift_rejects_wrong_key_and_user_sessions(
    client: TestClient, operator_key: str
) -> None:
    assert client.get(STATS).status_code == 401
    assert client.get(STATS, headers=_as("myntos_op_" + "A" * 43)).status_code == 401

    register(client, "drift-core-user@example.no", full_name="Regular User")
    assert client.get(ERRORS).status_code == 401
    assert client.get(ERRORS).json()["code"] == "not_the_operator"


def test_core_drift_stats_work_standalone_without_plugins(
    client: TestClient, operator_key: str
) -> None:
    session = register(client, "drift-core-stats@example.no", full_name="Self Host")
    org_id: int = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": "910000004", "name": "Selvhost AS"},
    )
    assert created.status_code == 201, created.text

    resp = client.get(STATS, headers=_as(operator_key))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["companies"]["active"] == 1
    assert body["companies"]["users"] == 1
    assert body["tiers"] == [{"code": "free", "name": "Gratis", "companies": 1, "canceling": 0}]
    assert body["ki_analyse"]["tokens_total"] == 0
    assert body["ki_analyse"]["dyp_reports"] == 0
    assert body["resolution"] == {
        "bug_reports_resolved": 0,
        "bug_reports_avg_resolve_seconds": None,
        "errors_resolved": 0,
        "errors_avg_resolve_seconds": None,
    }
    assert "Selvhost AS" not in resp.text
    assert "910000004" not in resp.text


def test_core_drift_feedback_status_and_error_listing(
    client: TestClient, operator_key: str
) -> None:
    sent = write(
        client,
        "POST",
        "/api/v1/tilbakemeldinger",
        json={"kind": "bug", "text": "En testmelding fra selvhostet drift."},
    )
    assert sent.status_code == 201, sent.text

    items = client.get(FEEDBACK, headers=_as(operator_key))
    assert items.status_code == 200
    assert len(items.json()) == 1
    assert items.json()[0]["resolved_at"] is None
    number = items.json()[0]["number"]

    updated = client.put(
        f"{FEEDBACK}/{number}/status",
        json={"status": "done"},
        headers=_as(operator_key),
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "done"
    first_resolved_at = updated.json()["resolved_at"]
    assert first_resolved_at is not None

    # Duplicate done update preserves the original resolved_at; reopening clears it.
    dup_done = client.put(
        f"{FEEDBACK}/{number}/status",
        json={"status": "done"},
        headers=_as(operator_key),
    )
    assert dup_done.status_code == 200
    assert dup_done.json()["resolved_at"] == first_resolved_at

    reopened = client.put(
        f"{FEEDBACK}/{number}/status",
        json={"status": "planned"},
        headers=_as(operator_key),
    )
    assert reopened.status_code == 200
    assert reopened.json()["resolved_at"] is None

    errors = client.get(ERRORS, headers=_as(operator_key))
    assert errors.status_code == 200
    assert isinstance(errors.json(), list)

    assert Settings(operator_key_sha256="").operator_key_digest is None


# --- Thanking a sender from /drift/ ----------------------------------------------------

_SECRET_SUBMISSION = "Faktura 1042 til Fjell AS (orgnr 910000004) feiler på konto 3100."


def _feedback(client: TestClient, operator_key: str, contact_email: str | None) -> int:
    sent = write(
        client,
        "POST",
        "/api/v1/tilbakemeldinger",
        json={"kind": "bug", "text": _SECRET_SUBMISSION, "contact_email": contact_email},
    )
    assert sent.status_code == 201, sent.text
    number: int = client.get(FEEDBACK, headers=_as(operator_key)).json()[0]["number"]
    return number


def _status(client: TestClient, operator_key: str, number: int) -> str:
    items = client.get(FEEDBACK, headers=_as(operator_key)).json()
    status: str = next(item["status"] for item in items if item["number"] == number)
    return status


def test_the_operator_thanks_the_sender_and_closes_the_item(
    client: TestClient, operator_key: str, outbox: RecordingMailer
) -> None:
    number = _feedback(client, operator_key, "kari@example.no")

    resp = client.post(
        f"{FEEDBACK}/{number}/epost",
        json={"message": "Tusen takk, det er rettet nå.", "mark_done": True},
        headers=_as(operator_key),
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["email_sent"] is True
    assert body["error"] is None
    assert body["sender"] == "kontakt@myntos.no"
    assert body["feedback"]["status"] == "done"
    assert body["feedback"]["resolved_at"] is not None
    sent = outbox.only
    assert sent.to == "kari@example.no"
    assert sent.from_address == "kontakt@myntos.no"
    assert sent.subject == f"Takk for tilbakemeldingen din til Myntos (#{number})"
    assert "Tusen takk, det er rettet nå." in sent.text
    # The sender's own words stay home: mail leaves without an EEA promise.
    for part in (sent.text, sent.html or ""):
        assert "910000004" not in part
        assert "Fjell AS" not in part
    # Sent, not stored: the item has no reply afterwards.
    listed = client.get(FEEDBACK, headers=_as(operator_key)).json()
    assert listed[0]["reply"] is None
    assert listed[0]["status"] == "done"


def test_a_mail_without_closing_only_marks_an_unread_item_read(
    client: TestClient, operator_key: str, outbox: RecordingMailer
) -> None:
    number = _feedback(client, operator_key, "kari@example.no")

    resp = client.post(
        f"{FEEDBACK}/{number}/epost",
        json={"message": "Vi ser på det.", "mark_done": False},
        headers=_as(operator_key),
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["email_sent"] is True
    assert resp.json()["feedback"]["status"] == "read"
    assert resp.json()["feedback"]["resolved_at"] is None
    assert len(outbox.sent) == 1


def test_there_is_nobody_to_mail_without_a_contact_address(
    client: TestClient, operator_key: str, outbox: RecordingMailer
) -> None:
    number = _feedback(client, operator_key, None)

    resp = client.post(
        f"{FEEDBACK}/{number}/epost",
        json={"message": "Takk!", "mark_done": True},
        headers=_as(operator_key),
    )

    assert resp.status_code == 422
    assert resp.json()["code"] == "invalid_feedback"
    assert outbox.sent == []
    assert _status(client, operator_key, number) == "new"


@pytest.mark.parametrize("message", ["", "   \n\t  ", "x" * 5001])
def test_a_blank_or_overlong_message_is_refused(
    client: TestClient, operator_key: str, outbox: RecordingMailer, message: str
) -> None:
    number = _feedback(client, operator_key, "kari@example.no")

    resp = client.post(
        f"{FEEDBACK}/{number}/epost",
        json={"message": message, "mark_done": True},
        headers=_as(operator_key),
    )

    assert resp.status_code == 422
    assert resp.json()["code"] == "invalid_feedback"
    assert outbox.sent == []
    assert _status(client, operator_key, number) == "new"


def test_a_refused_mail_leaves_the_status_alone_and_says_why_in_bokmaal(
    client: TestClient, operator_key: str, outbox: RecordingMailer
) -> None:
    number = _feedback(client, operator_key, "kari@example.no")
    outbox.fails_with = "throttled: duplicate email to recipient within cooldown window"

    resp = client.post(
        f"{FEEDBACK}/{number}/epost",
        json={"message": "Takk!", "mark_done": True},
        headers=_as(operator_key),
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["email_sent"] is False
    assert body["error"] == (
        "En e-post til denne adressen ble nettopp sendt. Vent litt før du prøver igjen."
    )
    # The provider's words name the guard, never the address.
    assert "kari@example.no" not in body["error"]
    assert body["feedback"]["status"] == "new"
    assert _status(client, operator_key, number) == "new"


def test_a_deployment_without_mail_says_so_and_changes_nothing(
    client: TestClient, operator_key: str, outbox: RecordingMailer
) -> None:
    number = _feedback(client, operator_key, "kari@example.no")
    outbox.configured = False

    resp = client.post(
        f"{FEEDBACK}/{number}/epost",
        json={"message": "Takk!", "mark_done": True},
        headers=_as(operator_key),
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["email_sent"] is False
    assert resp.json()["error"] == "E-post er ikke satt opp på serveren."
    assert _status(client, operator_key, number) == "new"


def test_mailing_a_sender_needs_the_operator_key_and_a_real_item(
    client: TestClient, operator_key: str, outbox: RecordingMailer
) -> None:
    number = _feedback(client, operator_key, "kari@example.no")
    body = {"message": "Takk!", "mark_done": True}

    assert client.post(f"{FEEDBACK}/{number}/epost", json=body).status_code == 401
    register(client, "drift-mail-user@example.no", full_name="Regular User")
    as_session = write(client, "POST", f"{FEEDBACK}/{number}/epost", json=body)
    assert as_session.status_code == 401
    missing = client.post(f"{FEEDBACK}/9999/epost", json=body, headers=_as(operator_key))
    assert missing.status_code == 404
    assert missing.json()["code"] == "feedback_not_found"
    # Registering mailed its own address confirmation; nothing went to the sender.
    assert [mail for mail in outbox.sent if mail.to == "kari@example.no"] == []


def test_stats_compute_average_bug_report_and_error_resolution_times(
    client: TestClient, database_url: str, operator_key: str
) -> None:
    """Only bug reports with logged resolved_at count toward bug_reports_avg_resolve_seconds."""
    import asyncio
    from datetime import UTC, datetime

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from myntos.domain.feedback.models import (
        Feedback,
        FeedbackKind,
        FeedbackSource,
        FeedbackStatus,
    )
    from myntos.domain.server_errors.models import ServerError

    t0 = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)

    async def seed() -> None:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add_all(
                    [
                        # Bug solved in 2 hours (7200s)
                        Feedback(
                            reference_hash="a" * 64,
                            kind=FeedbackKind.BUG,
                            source=FeedbackSource.PERSON,
                            text="Feil 1 på faktura.",
                            status=FeedbackStatus.DONE,
                            created_at=t0,
                            changed_at=datetime(2026, 12, 10, 15, 0, tzinfo=UTC),
                            resolved_at=datetime(2026, 12, 10, 12, 0, tzinfo=UTC),
                        ),
                        # Bug solved in 4 hours (14400s)
                        Feedback(
                            reference_hash="b" * 64,
                            kind=FeedbackKind.BUG,
                            source=FeedbackSource.PERSON,
                            text="Feil 2 på bilag.",
                            status=FeedbackStatus.DONE,
                            created_at=t0,
                            changed_at=datetime(2026, 12, 10, 14, 0, tzinfo=UTC),
                            resolved_at=datetime(2026, 12, 10, 14, 0, tzinfo=UTC),
                        ),
                        # Pre-migration done bug without resolved_at: excluded, never guessed
                        Feedback(
                            reference_hash="c" * 64,
                            kind=FeedbackKind.BUG,
                            source=FeedbackSource.PERSON,
                            text="Gammel feil uten resolved_at.",
                            status=FeedbackStatus.DONE,
                            created_at=t0,
                            changed_at=datetime(2026, 12, 12, 10, 0, tzinfo=UTC),
                            resolved_at=None,
                        ),
                        # Feature request marked done: excluded from bug-report average
                        Feedback(
                            reference_hash="d" * 64,
                            kind=FeedbackKind.REQUEST,
                            source=FeedbackSource.PERSON,
                            text="Ønske om eksport.",
                            status=FeedbackStatus.DONE,
                            created_at=t0,
                            changed_at=datetime(2026, 12, 10, 10, 10, tzinfo=UTC),
                            resolved_at=datetime(2026, 12, 10, 10, 10, tzinfo=UTC),
                        ),
                        # Server error resolved in 30 minutes (1800s)
                        ServerError(
                            fingerprint="e" * 64,
                            logger="myntos.api",
                            template="boom",
                            route="GET /api/v1/test",
                            exception="RuntimeError",
                            causes=[],
                            frames=[],
                            count=1,
                            first_seen_at=t0,
                            last_seen_at=t0,
                            resolved_at=datetime(2026, 12, 10, 10, 30, tzinfo=UTC),
                        ),
                    ]
                )
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(seed())

    resp = client.get(STATS, headers=_as(operator_key))
    assert resp.status_code == 200, resp.text
    res = resp.json()["resolution"]
    assert res["bug_reports_resolved"] == 2
    assert res["bug_reports_avg_resolve_seconds"] == pytest.approx(10800.0)
    assert res["errors_resolved"] == 1
    assert res["errors_avg_resolve_seconds"] == pytest.approx(1800.0)


def test_operator_fetches_attached_feedback_screenshot(
    client: TestClient, operator_key: str
) -> None:
    from io import BytesIO

    from PIL import Image

    sent = write(
        client,
        "POST",
        "/api/v1/tilbakemeldinger",
        json={"kind": "bug", "text": "Knappen i mottaket ga feilmelding ved lagring."},
    )
    assert sent.status_code == 201, sent.text
    reference = sent.json()["reference"]
    number = sent.json()["number"]

    listed_before = client.get(FEEDBACK, headers=_as(operator_key)).json()
    assert listed_before[0]["has_screenshot"] is False
    assert (
        client.get(f"{FEEDBACK}/{number}/skjermbilde", headers=_as(operator_key)).status_code == 404
    )

    buf = BytesIO()
    Image.new("RGB", (40, 30), color=(40, 80, 120)).save(buf, format="PNG")
    uploaded = write(
        client,
        "PUT",
        f"/api/v1/tilbakemeldinger/{reference}/skjermbilde",
        files={"file": ("feil.png", buf.getvalue(), "image/png")},
    )
    assert uploaded.status_code == 200, uploaded.text

    listed_after = client.get(FEEDBACK, headers=_as(operator_key)).json()
    assert listed_after[0]["has_screenshot"] is True

    # Unauthorized without operator key.
    assert client.get(f"{FEEDBACK}/{number}/skjermbilde").status_code == 401

    resp = client.get(f"{FEEDBACK}/{number}/skjermbilde", headers=_as(operator_key))
    assert resp.status_code == 200
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["content-type"] in {"image/png", "image/jpeg"}
    assert len(resp.content) > 0
