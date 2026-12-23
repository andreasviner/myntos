"""Tests for the public status API (``GET /api/v1/status``) and operator incident controls."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.auth.operator import new_key
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.status import service as status_service
from myntos.domain.status.models import StatusCheck
from tests.conftest import register

STATUS_URL = "/api/v1/status"
INCIDENTS_URL = "/api/v1/drift/status/hendelser"


@pytest.fixture
def operator_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key, digest = new_key()
    monkeypatch.setenv("OPERATOR_KEY_SHA256", digest)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _as(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def test_public_status_returns_live_components_90d_history_and_encryption_posture(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Enable encryption keys to verify posture flags reflect real configuration.
    monkeypatch.setenv("STORAGE_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    try:
        resp = client.get(STATUS_URL)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "operational"
        assert len(body["daily_history"]) == 90
        assert all(day["status"] == "no_data" for day in body["daily_history"])
        assert body["uptime_90d_percent"] is None
        assert body["checks_90d_total"] == 0

        comp_ids = {c["id"] for c in body["components"]}
        assert {"api", "database", "storage", "auth"}.issubset(comp_ids)
        db_comp = next(c for c in body["components"] if c["id"] == "database")
        assert db_comp["status"] == "operational"
        assert isinstance(db_comp["latency_ms"], int)
        assert db_comp["latency_ms"] >= 1

        enc = body["encryption"]
        assert enc["transport_tls"] is True
        assert enc["documents_at_rest"] is True
        assert enc["working_files_at_rest"] is True
        assert enc["sensitive_fields_at_rest"] is True
        assert enc["payroll_pii"] is True
        assert enc["government_tokens"] is True
    finally:
        get_settings.cache_clear()


async def test_status_check_recording_and_90d_rollup_and_purge(
    client: TestClient, database_url: str
) -> None:
    engine = create_async_engine(database_url)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db_session:
            await status_service.record_status_check(db_session)
            # Add an old check past retention and verify purge removes only expired rows.
            old = StatusCheck(
                checked_at=utc_now() - timedelta(days=120),
                overall="outage",
                db_ok=False,
                db_latency_ms=None,
                storage_ok=True,
                components={"api": "operational", "database": "outage"},
            )
            db_session.add(old)
            await db_session.commit()

            purged = await status_service.purge_old_checks(db_session, retention_days=90)
            await db_session.commit()
            assert purged == 1
    finally:
        await engine.dispose()

    resp = client.get(STATUS_URL)
    assert resp.status_code == 200
    body = resp.json()
    assert body["checks_90d_total"] == 1
    assert body["uptime_90d_percent"] == 100.0
    today_point = body["daily_history"][-1]
    assert today_point["status"] == "operational"
    assert today_point["checks_total"] == 1
    assert today_point["checks_ok"] == 1
    # Earlier days without checks stay honestly marked as no_data.
    assert body["daily_history"][0]["status"] == "no_data"


def test_operator_incident_routes_stay_off_without_key_and_reject_users(
    client: TestClient,
) -> None:
    resp = client.get(INCIDENTS_URL)
    assert resp.status_code == 404
    assert resp.json()["code"] == "operator_page_off"


def test_operator_incident_lifecycle_updates_public_status(
    client: TestClient, operator_key: str
) -> None:
    # Regular authenticated users must never access operator status controls.
    register(client, "status-user@example.no", full_name="Normal User")
    assert client.get(INCIDENTS_URL).status_code == 401

    # Create a major incident affecting database -> overall public status becomes outage.
    created = client.post(
        INCIDENTS_URL,
        headers=_as(operator_key),
        json={
            "title": "Midlertidig treghet mot database",
            "body": "Vi undersøker økt svartid mot databasen i Frankfurt.",
            "status": "investigating",
            "impact": "major",
            "affected_components": ["database"],
        },
    )
    assert created.status_code == 201, created.text
    inc = created.json()
    inc_id = inc["id"]
    assert inc["resolved_at"] is None

    pub = client.get(STATUS_URL).json()
    assert pub["status"] == "outage"
    assert len(pub["active_incidents"]) == 1
    assert pub["active_incidents"][0]["id"] == inc_id
    db_comp = next(c for c in pub["components"] if c["id"] == "database")
    assert db_comp["status"] == "outage"

    # Mark incident resolved -> overall status recovers and incident moves to recent_incidents.
    resolved = client.patch(
        f"{INCIDENTS_URL}/{inc_id}",
        headers=_as(operator_key),
        json={"status": "resolved", "body": "Svartiden er tilbake til normalen."},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["resolved_at"] is not None

    pub_after = client.get(STATUS_URL).json()
    assert pub_after["status"] == "operational"
    assert pub_after["active_incidents"] == []
    assert len(pub_after["recent_incidents"]) == 1
    assert pub_after["recent_incidents"][0]["id"] == inc_id

    # Invalid component returns 422; missing incident returns localized 404.
    bad = client.post(
        INCIDENTS_URL,
        headers=_as(operator_key),
        json={
            "title": "Test",
            "body": "Test",
            "status": "investigating",
            "impact": "minor",
            "affected_components": ["unknown_service"],
        },
    )
    assert bad.status_code == 422

    missing_en = client.delete(
        f"{INCIDENTS_URL}/999999",
        headers={**_as(operator_key), "Accept-Language": "en"},
    )
    assert missing_en.status_code == 404
    assert missing_en.json()["detail"] == "Status incident not found."

    # Clean delete works.
    deleted = client.delete(f"{INCIDENTS_URL}/{inc_id}", headers=_as(operator_key))
    assert deleted.status_code == 204
    assert client.get(INCIDENTS_URL, headers=_as(operator_key)).json() == []


def test_public_status_ttl_cache_skips_db_and_invalidates_on_incident_mutation(
    client: TestClient,
    operator_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeated GET /api/v1/status hits cache (>= 6 min TTL) and invalidates on mutations."""
    from typing import Any

    from myntos.api.v1 import status as status_api

    assert status_api.PUBLIC_STATUS_CACHE_TTL_SECONDS >= 360
    status_api.clear_public_status_cache()

    calls = 0
    orig_build = status_service.build_public_status

    async def counting_build(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        return await orig_build(*args, **kwargs)

    monkeypatch.setattr(status_service, "build_public_status", counting_build)

    # First call hits DB; second & third calls must serve from cache without touching DB.
    r1 = client.get(STATUS_URL)
    r2 = client.get(STATUS_URL)
    r3 = client.get(STATUS_URL)
    assert r1.status_code == r2.status_code == r3.status_code == 200
    assert calls == 1
    assert r1.json()["checked_at"] == r2.json()["checked_at"] == r3.json()["checked_at"]

    # Creating an incident invalidates the cache immediately -> next GET re-queries DB.
    created = client.post(
        INCIDENTS_URL,
        headers=_as(operator_key),
        json={
            "title": "Planlagt vedlikehold",
            "body": "Kort vedlikeholdsvindu.",
            "status": "investigating",
            "impact": "minor",
            "affected_components": ["api"],
        },
    )
    assert created.status_code == 201, created.text
    inc_id = created.json()["id"]

    r4 = client.get(STATUS_URL)
    assert r4.status_code == 200
    assert calls == 2
    assert r4.json()["status"] == "degraded"
    assert len(r4.json()["active_incidents"]) == 1

    # Repeated GET hits the refreshed cache again.
    r5 = client.get(STATUS_URL)
    assert r5.status_code == 200
    assert calls == 2

    # Resolving invalidates immediately.
    resolved = client.patch(
        f"{INCIDENTS_URL}/{inc_id}",
        headers=_as(operator_key),
        json={"status": "resolved"},
    )
    assert resolved.status_code == 200
    r6 = client.get(STATUS_URL)
    assert calls == 3
    assert r6.json()["status"] == "operational"
    assert r6.json()["active_incidents"] == []

    # Deleting invalidates immediately.
    deleted = client.delete(f"{INCIDENTS_URL}/{inc_id}", headers=_as(operator_key))
    assert deleted.status_code == 204
    r7 = client.get(STATUS_URL)
    assert calls == 4
    assert r7.json()["recent_incidents"] == []

    # Explicit cache clear forces a fresh DB read.
    status_api.clear_public_status_cache()
    r8 = client.get(STATUS_URL)
    assert r8.status_code == 200
    assert calls == 5
