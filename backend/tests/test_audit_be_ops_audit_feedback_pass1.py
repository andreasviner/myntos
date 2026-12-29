"""Regression tests for pass-1 audit of ``be-ops-audit-feedback``."""

from __future__ import annotations

import asyncio
import io
import logging
import struct
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from PIL import Image, ImageOps
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.api.v1 import feedback as feedback_api
from myntos.api.v1 import operator as operator_api
from myntos.auth.operator import new_key
from myntos.core.config import get_settings
from myntos.domain.analyse.charts import Chart, ChartAxis, ChartSeries, ChartSlice, ChartSource
from myntos.domain.audit import AuditCategory, AuditEntry, list_events, render_audit_csv
from myntos.domain.data_sharing.models import DataSharingLevel
from myntos.domain.data_sharing.service import allows, level_of
from myntos.domain.feedback import _screenshot_worker
from myntos.domain.identity.models import OrganizationInvitation, OrganizationRole
from myntos.domain.ledger.models import Company, PeriodLockEvent
from myntos.domain.server_errors import recorder
from myntos.domain.server_errors import service as server_error_service
from myntos.domain.server_errors.models import ServerError
from myntos.domain.status import service as status_service
from myntos.domain.status.models import IncidentImpact, IncidentStatus, StatusIncident
from tests.conftest import insert_aksjonaer_filing, register, write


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


def _create_company(client: TestClient, org_id: int, orgnr: str = "910000004") -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "Revisjon Test AS",
            "first_financial_year": 2026,
            "organisation_form": "AS",
            "vat_registered": True,
        },
    )
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


# --- 1. Feedback access-log filter slash normalization ------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/tilbakemeldinger",
        "//api/v1/tilbakemeldinger",
        "//api/v1/tilbakemeldinger/SECRET_REFERENCE_1234",
        "/api//v1///tilbakemeldinger/SECRET_REFERENCE_1234/skjermbilde",
        "/api/v1/tilbakemeldinger?foo=bar",
        "///api/v1/tilbakemeldinger?foo=bar",
    ],
)
def test_feedback_access_log_filter_suppresses_repeated_slash_paths(path: str) -> None:
    filt = feedback_api._NotTheFeedbackRoutes()
    assert filt.filter(_access_record(path)) is False


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/health",
        "/api/v1/tilbakemeldinger-annet",
        "//api/v1/tilbakemeldinger-annet/1",
    ],
)
def test_feedback_access_log_filter_keeps_unrelated_paths(path: str) -> None:
    filt = feedback_api._NotTheFeedbackRoutes()
    assert filt.filter(_access_record(path)) is True


# --- 2. Feedback screenshot worker EXIF failure hardening ---------------------------


def test_screenshot_worker_converts_malformed_exif_exceptions_to_value_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), color=(10, 20, 30)).save(buf, format="JPEG")
    raw = buf.getvalue()

    def _boom(_img: Any) -> Any:
        raise struct.error("corrupt exif rational")

    monkeypatch.setattr(ImageOps, "exif_transpose", _boom)
    with pytest.raises(ValueError, match="malformed screenshot EXIF metadata"):
        _screenshot_worker.normalize_screenshot_bytes(raw)


# --- 3. Audit trail exact Oslo bounds, pagination totals, invitations & RF-1086 -----


def test_audit_log_date_filter_and_limit_never_drop_in_range_events_or_miscount_total(
    client: TestClient, database_url: str
) -> None:
    """Exact Oslo-to-UTC bounds prevent +1/+2 day overshoot rows from starving `.limit()`."""
    session = register(client, email="audit-bounds@example.no", full_name="Kari Revisor")
    cid = _create_company(client, session["memberships"][0]["organization_id"])["id"]

    # Insert 3 period lock events on 2026-03-10 (Oslo) and 5 events on 2026-03-11 (Oslo).
    async def seed() -> None:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                day_10 = [
                    PeriodLockEvent(
                        company_id=cid,
                        year=2026,
                        month=m,
                        action="laast",
                        occurred_at=datetime(2026, 3, 10, 10 + m, 0, tzinfo=UTC),
                    )
                    for m in (1, 2, 3)
                ]
                day_11 = [
                    PeriodLockEvent(
                        company_id=cid,
                        year=2026,
                        month=m,
                        action="laast",
                        occurred_at=datetime(2026, 3, 11, 10 + m, 0, tzinfo=UTC),
                    )
                    for m in (4, 5, 6, 7, 8)
                ]
                db.add_all([*day_10, *day_11])
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(seed())

    # Previously, limit=2 fetched 2 rows from March 11 (+2 day overshoot), dropped both in
    # Python `_in_range`, and returned entries=[] with wrong total.
    resp = client.get(
        f"/api/v1/companies/{cid}/hendelseslogg",
        params={"type": "periodelas", "fra": "2026-03-10", "til": "2026-03-10", "limit": 2},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 3
    assert len(body["entries"]) == 2
    assert [e["reference"] for e in body["entries"]] == ["2026-03", "2026-02"]

    page2 = client.get(
        f"/api/v1/companies/{cid}/hendelseslogg",
        params={
            "type": "periodelas",
            "fra": "2026-03-10",
            "til": "2026-03-10",
            "limit": 2,
            "offset": 2,
        },
    )
    assert page2.status_code == 200, page2.text
    assert page2.json()["total"] == 3
    assert [e["reference"] for e in page2.json()["entries"]] == ["2026-01"]

    # Extreme calendar dates must not raise OverflowError.
    extreme = client.get(
        f"/api/v1/companies/{cid}/hendelseslogg",
        params={"fra": "0001-01-01", "til": "9999-12-31"},
    )
    assert extreme.status_code == 200, extreme.text


def test_audit_log_invitation_date_bounds_ordering_total_and_rf1086_bekreftet(
    client: TestClient, database_url: str
) -> None:
    session = register(client, email="audit-inv@example.no", full_name="Ola Eier")
    org_id = session["memberships"][0]["organization_id"]
    cid = _create_company(client, org_id)["id"]
    insert_aksjonaer_filing(client, cid, year=2026, status="bekreftet")

    async def seed_invitations() -> None:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                # Invitation 1: created in Jan, accepted in March (must NOT match Feb window;
                # must surface FIRST when unfiltered because acceptance in March is newest).
                inv_spanning = OrganizationInvitation(
                    organization_id=org_id,
                    company_id=cid,
                    email="gammel-akseptert@example.no",
                    full_name="Gammel Akseptert",
                    role=OrganizationRole.MEMBER,
                    token_hash="1" * 64,
                    created_at=datetime(2026, 1, 5, 12, 0, tzinfo=UTC),
                    expires_at=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
                    accepted_at=datetime(2026, 3, 20, 12, 0, tzinfo=UTC),
                )
                # Invitation 2: created in Feb, pending.
                inv_feb = OrganizationInvitation(
                    organization_id=org_id,
                    company_id=cid,
                    email="feb-invitert@example.no",
                    full_name="Feb Invitert",
                    role=OrganizationRole.VIEWER,
                    token_hash="2" * 64,
                    created_at=datetime(2026, 2, 10, 12, 0, tzinfo=UTC),
                    expires_at=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
                )
                # Invitation 3: created in Feb (newer than inv_feb), pending.
                inv_feb_2 = OrganizationInvitation(
                    organization_id=org_id,
                    company_id=cid,
                    email="feb-invitert-2@example.no",
                    full_name="Feb Invitert To",
                    role=OrganizationRole.VIEWER,
                    token_hash="3" * 64,
                    created_at=datetime(2026, 2, 15, 12, 0, tzinfo=UTC),
                    expires_at=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
                )
                db.add_all([inv_spanning, inv_feb, inv_feb_2])
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(seed_invitations())

    # 1. RF-1086 confirmed ("bekreftet") filing shows "Aksjonærregisteroppgave sendt".
    filings = client.get(
        f"/api/v1/companies/{cid}/hendelseslogg", params={"type": "innsending"}
    ).json()
    assert filings["entries"][0]["action"] == "Aksjonærregisteroppgave sendt"

    # 2. Feb window excludes inv_spanning (Jan created, Mar accepted) and reports exact total=2.
    feb = client.get(
        f"/api/v1/companies/{cid}/hendelseslogg",
        params={"type": "tilgang", "fra": "2026-02-01", "til": "2026-02-28", "limit": 1},
    ).json()
    assert feb["total"] == 2
    assert len(feb["entries"]) == 1
    assert "Feb Invitert To" in feb["entries"][0]["summary"]
    assert "Gammel Akseptert" not in str(feb)

    # 3. Unfiltered limit=1 still sees inv_spanning's March acceptance event & accurate total.
    async def check_inv_total() -> None:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                company = await db.scalar(sa.select(Company).where(Company.id == cid))
                assert company is not None
                page = await list_events(
                    db,
                    company=company,
                    category=AuditCategory.TILGANG,
                    include_members=False,
                    include_invitations=True,
                    limit=1,
                    offset=0,
                )
                # 3 created + 1 accepted = 4 total invitation events.
                assert page.total == 4
                assert len(page.entries) == 1
                assert page.entries[0].action == "Invitasjon akseptert"
                assert "Gammel Akseptert" in page.entries[0].summary
        finally:
            await engine.dispose()

    asyncio.run(check_inv_total())


def test_audit_csv_handles_naive_utc_timestamps_and_formula_orgnr() -> None:
    company = Company(name="=Evil AS", orgnr="+123456789")
    entry = AuditEntry(
        id="bilag:1",
        occurred_at=datetime(2026, 3, 10, 12, 0, 0),  # naive UTC
        category=AuditCategory.BILAG,
        action="Bilag ført",
        reference="KB 1",
        summary="Test",
        reason=None,
        actor_name="Kari",
        via_agent_key=None,
    )
    rendered = render_audit_csv(company, [entry]).decode("utf-8-sig")
    assert "'=Evil AS" in rendered
    assert "'+123456789" in rendered
    assert "10.03.2026 13:00:00" in rendered


# --- 4. Data sharing defense-in-depth for closed companies --------------------------


def test_data_sharing_closed_company_always_reads_as_none() -> None:
    closed = Company(data_sharing="everything", closed_at=datetime(2026, 3, 1, tzinfo=UTC))
    assert level_of(closed) is DataSharingLevel.NONE
    assert allows(closed, DataSharingLevel.USAGE) is False
    assert allows(closed, DataSharingLevel.EVERYTHING) is False


# --- 5. Analyse chart validation hardening ------------------------------------------


def test_analyse_chart_rejects_trailing_newline_month_and_non_finite_decimals() -> None:
    src = ChartSource(name="inntekt", params={"fra": "2026-01-01"})

    with pytest.raises(ValidationError):
        ChartAxis(kind="maned", labels=["2026-01\n"])

    for bad in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
        with pytest.raises(ValidationError):
            ChartSeries(key="s1", label="Inntekt", role="hoved", values=[bad])
        with pytest.raises(ValidationError):
            ChartSlice(key="k1", label="Kunde", value=bad, share=Decimal("1"))
        with pytest.raises(ValidationError):
            ChartSlice(key="k1", label="Kunde", value=Decimal("100"), share=bad)
        with pytest.raises(ValidationError):
            Chart(id="c1", view="tall", title="Sum", unit="kr", total=bad, dataset=src)


# --- 6. Server errors + operator resilience -----------------------------------------


def test_server_error_null_frame_lineno_and_corrupt_watcher_state_never_500_drift(
    client: TestClient,
    database_url: str,
    operator_key: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Seed a legacy ServerError row whose frame has line=None (Python 3.12 FrameSummary.lineno).
    now = datetime(2026, 3, 15, 12, 0, tzinfo=UTC)

    async def seed() -> None:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(
                    ServerError(
                        fingerprint="f" * 64,
                        logger="myntos.api",
                        template="frozen frame failure",
                        route="GET /api/v1/test",
                        exception="RuntimeError",
                        causes=[],
                        frames=[
                            {
                                "file": "<frozen importlib>",
                                "line": None,
                                "function": "_find_and_load",
                                "code": None,
                            }
                        ],
                        count=1,
                        first_seen_at=now,
                        last_seen_at=now,
                    )
                )
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(seed())

    # Corrupt non-UTF-8 watcher state file must not crash GET /api/v1/drift/feil.
    corrupt_state = tmp_path / "state.json"
    corrupt_state.write_bytes(b"\xff\xfe\x00invalid-utf8")
    monkeypatch.setenv("ERROR_WATCHER_STATE_FILE", str(corrupt_state))
    assert operator_api._load_watcher_state() is None

    resp = client.get("/api/v1/drift/feil", headers=_op_headers(operator_key))
    assert resp.status_code == 200, resp.text
    rows = resp.json()
    assert len(rows) == 1
    assert rows[0]["frames"] == [
        {
            "file": "<frozen importlib>",
            "line": 0,
            "function": "_find_and_load",
            "code": None,
        }
    ]


def test_recorder_causes_handles_self_referential_cycle_and_store_handles_naive_ts(
    database_url: str,
) -> None:
    err_a = RuntimeError("a")
    err_b = ValueError("b")
    err_a.__cause__ = err_b
    err_b.__cause__ = err_a
    assert recorder._causes(err_a) == ["ValueError"]

    naive_now = datetime(2026, 3, 15, 12, 0, 0)
    occ_b = recorder.Occurrence(
        fingerprint="b" * 64,
        logger="myntos.test",
        template="err b",
        route=None,
        exception="ValueError",
        causes=[],
        frames=[],
        first_seen_at=naive_now,
        last_seen_at=naive_now,
    )
    occ_a = recorder.Occurrence(
        fingerprint="a" * 64,
        logger="myntos.test",
        template="err a",
        route=None,
        exception="ValueError",
        causes=[],
        frames=[],
        first_seen_at=naive_now,
        last_seen_at=naive_now,
    )

    async def run_store() -> list[str]:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                created = await server_error_service.store(db, [occ_b, occ_a])
                await db.commit()
                # Re-store with later naive timestamp to exercise naive vs aware comparison.
                later = recorder.Occurrence(
                    fingerprint="a" * 64,
                    logger="myntos.test",
                    template="err a",
                    route=None,
                    exception="ValueError",
                    causes=[],
                    frames=[],
                    first_seen_at=naive_now,
                    last_seen_at=naive_now + timedelta(minutes=5),
                )
                await server_error_service.store(db, [later])
                await db.commit()
                return [row.fingerprint for row in created]
        finally:
            await engine.dispose()

    fps = asyncio.run(run_store())
    assert fps == ["a" * 64, "b" * 64]


# --- 7. Status probe rollback, active incident priority, sanitization & bounds ------


async def test_status_probe_rolls_back_failed_session_and_keeps_active_incident_over_100_resolved(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_async_engine(database_url)
    try:
        sf = async_sessionmaker(engine, expire_on_commit=False)
        # 1. Active incident older than 105 resolved incidents must still surface.
        base = datetime.now(UTC) - timedelta(days=5)
        async with sf() as db:
            db.add(
                StatusIncident(
                    title="Gammel aktiv driftsmelding",
                    body="Pågår fortsatt.",
                    status=IncidentStatus.INVESTIGATING.value,
                    impact=IncidentImpact.MAJOR.value,
                    affected_components=["api"],
                    started_at=base - timedelta(days=20),
                    resolved_at=None,
                    created_at=base - timedelta(days=20),
                    updated_at=base - timedelta(days=20),
                )
            )
            for idx in range(105):
                ts = base + timedelta(minutes=idx)
                db.add(
                    StatusIncident(
                        title=f"Løst hendelse {idx}",
                        body="Løst.",
                        status=IncidentStatus.RESOLVED.value,
                        impact=IncidentImpact.MINOR.value,
                        affected_components=["api"],
                        started_at=ts,
                        resolved_at=ts + timedelta(minutes=5),
                        created_at=ts,
                        updated_at=ts + timedelta(minutes=5),
                    )
                )
            await db.commit()

        async with sf() as db:
            snap = await status_service.build_public_status(db)
            assert snap.status == "outage"
            assert any(inc.title == "Gammel aktiv driftsmelding" for inc in snap.active_incidents)

        # 2. Failed SELECT 1 rolls back so session is not left in an aborted transaction.
        async with sf() as db:
            rolled_back = False
            orig_rollback = db.rollback

            async def track_rollback() -> None:
                nonlocal rolled_back
                rolled_back = True
                await orig_rollback()

            async def fail_execute(_stmt: Any, *_a: Any, **_kw: Any) -> Any:
                raise RuntimeError("simulated database outage")

            monkeypatch.setattr(db, "execute", fail_execute)
            monkeypatch.setattr(db, "rollback", track_rollback)
            probe = await status_service.run_live_probe(db)
            assert probe.db_ok is False
            assert probe.overall == "outage"
            assert rolled_back is True
    finally:
        await engine.dispose()


def test_status_incident_sanitizes_control_chars_caps_components_and_clamps_resolved_at(
    client: TestClient, operator_key: str
) -> None:
    future_start = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    created = client.post(
        "/api/v1/drift/status/hendelser",
        headers=_op_headers(operator_key),
        json={
            "title": "Planlagt\x00 vedlikehold\n\u202e i kveld",
            "body": "Linje 1\r\nLinje 2\x00\x1b[31m\u202e",
            "status": "resolved",
            "impact": "maintenance",
            "affected_components": ["api"],
            "started_at": future_start,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert "\x00" not in body["title"]
    assert "\n" not in body["title"]
    assert "\u202e" not in body["title"]
    assert body["title"] == "Planlagt vedlikehold i kveld"
    assert "\x00" not in body["body"]
    assert "\x1b" not in body["body"]
    assert "\u202e" not in body["body"]
    assert body["body"] == "Linje 1\nLinje 2[31m"
    assert datetime.fromisoformat(body["resolved_at"]) >= datetime.fromisoformat(body["started_at"])

    too_many = client.post(
        "/api/v1/drift/status/hendelser",
        headers=_op_headers(operator_key),
        json={
            "title": "Mange komponenter",
            "body": "Test",
            "affected_components": ["api"] * 21,
        },
    )
    assert too_many.status_code == 422


def test_audit_date_oslo_midnight_exact_boundary(client: TestClient, database_url: str) -> None:
    """An event at 23:00 UTC in winter (00:00 Oslo next day) belongs strictly to the next day."""
    session = register(client, email="audit-tz@example.no", full_name="Tid Sone")
    cid = _create_company(client, session["memberships"][0]["organization_id"])["id"]

    async def seed() -> None:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                # Raw SQL without microseconds (mimicking SQLite CURRENT_TIMESTAMP)
                await db.execute(
                    sa.text(
                        "INSERT INTO period_lock_event "
                        "(company_id, year, month, action, occurred_at) "
                        "VALUES (:cid, 2026, 1, 'laast', '2026-03-10 22:59:59'), "
                        "(:cid, 2026, 2, 'laast', '2026-03-10 23:00:00')"
                    ),
                    {"cid": cid},
                )
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(seed())

    day_10 = client.get(
        f"/api/v1/companies/{cid}/hendelseslogg",
        params={"type": "periodelas", "fra": date(2026, 3, 10).isoformat(), "til": "2026-03-10"},
    ).json()
    assert day_10["total"] == 1
    assert [e["reference"] for e in day_10["entries"]] == ["2026-01"]

    day_11 = client.get(
        f"/api/v1/companies/{cid}/hendelseslogg",
        params={"type": "periodelas", "fra": "2026-03-11", "til": "2026-03-11"},
    ).json()
    assert day_11["total"] == 1
    assert [e["reference"] for e in day_11["entries"]] == ["2026-02"]
