"""Tests for scheduled AS skattemelding pre-fetch and validation via systembruker.

Exercises the full pipeline against real SQLite books (opening balance, posted
sales/expenses, closed financial year, Enhetsregisteret snapshot, approved
Altinn 3 systembruker) with a stubbed Maskinporten token provider and
Skatteetaten HTTP transport:

- Season window guard (Feb 1 - May 31 Oslo time) and unconfigured fast-exit
  with zero database connections opened.
- Eligible AS pre-fetch + sync validation -> persists ``SkattemeldingFiling``
  (``validert`` or ``avvist``) with ``created_by_user_id=None`` and NEVER calls
  Altinn submission (human ID-porten checkpoint preserved).
- Hash deduplication: unchanged books skip validation with zero HTTP calls.
- Stored ``ytelser_til_aksjonaerer`` answer preservation across re-validations.
- Strict exclusions: ENK, missing/pending/wrong-resource systembruker, deleted
  companies, test companies, open financial years, blocking pre-checks, and
  already-filed years (``sendt`` / ``hos_revisor`` / ``mottatt``).
- Async validation (>10 MB threshold): completion during polling and resume of
  in-flight ``SkattemeldingValidationJob`` on a subsequent sweep.
- Per-company error isolation (one company failing never breaks others) and
  graceful 403/404 handling when Skatteetaten has not published a draft yet.
"""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.core.config import Settings
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company
from myntos.integrations.altinn import instances as instances_module
from myntos.integrations.altinn import systemregister
from myntos.integrations.altinn.instances import AppInstanceClient
from myntos.integrations.skatteetaten import client as client_module
from myntos.integrations.skatteetaten.client import SkattemeldingClient
from myntos.skattemelding import scheduled, service
from myntos.skattemelding.models import (
    SkattemeldingFiling,
    SkattemeldingStatus,
    SkattemeldingValidationJob,
)
from tests.conftest import insert_system_user, register, write
from tests.test_arsoppgjor_api import _company, _line, _post_opening
from tests.test_cashflow_api import THIS_YEAR, record
from tests.test_skattemelding_api import (
    ACCEPTED,
    API_URL,
    APP_URL,
    LAST_YEAR,
    _refused,
    _register_snapshot,
    _utkast,
    books,
)

pytestmark = pytest.mark.skipif(
    LAST_YEAR not in service.supported_years(),
    reason="Myntos has Skatteetaten's schemas for some years only, and the tests check last year",
)

IN_SEASON = date(THIS_YEAR, 3, 15)


def _sessions(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]


def _run_on_portal(client: TestClient, coro_factory: Any) -> Any:
    portal = client.portal
    assert portal is not None
    return portal.call(coro_factory)


@dataclass
class _StubTokenProvider:
    calls: list[tuple[tuple[str, ...], str | None, str | None]] = field(default_factory=list)

    async def get_access_token(
        self,
        scopes: tuple[str, ...],
        *,
        organization: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> str:
        del organization
        self.calls.append((scopes, systemuser_org, external_ref))
        assert systemuser_org is not None
        assert external_ref is not None
        return f"mp-token-{systemuser_org}-{external_ref}"


@dataclass
class _StubSkatteetaten:
    validation_answer: bytes = ACCEPTED
    fetch_status_by_org: dict[str, int] = field(default_factory=dict)
    validate_status_by_org: dict[str, int] = field(default_factory=dict)
    async_mode: bool = False
    async_complete_after_polls: int = 1
    async_poll_count: int = 0
    fetched: list[str] = field(default_factory=list)
    validated: list[tuple[str, bytes]] = field(default_factory=list)
    async_started: list[str] = field(default_factory=list)
    altinn_calls: int = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "apps.tt02.altinn.no" in request.url.host:
            self.altinn_calls += 1
            raise AssertionError("Scheduled pre-fetch must NEVER call Altinn submission APIs")

        if "/valider/asynkron/" in path:
            if request.method == "POST":
                orgnr = path.rstrip("/").split("/")[-1]
                self.async_started.append(orgnr)
                return httpx.Response(202, json={"jobbId": f"job-{orgnr}"})
            if request.method == "GET":
                self.async_poll_count += 1
                if self.async_poll_count >= self.async_complete_after_polls:
                    return httpx.Response(
                        200,
                        content=self.validation_answer,
                        headers={"content-type": "application/xml"},
                    )
                return httpx.Response(202, json={"status": "running"})

        if "/valider/" in path:
            orgnr = path.rstrip("/").split("/")[-1]
            self.validated.append((orgnr, request.content))
            err_status = self.validate_status_by_org.get(orgnr)
            if err_status is not None:
                return httpx.Response(err_status, text="upstream error")
            return httpx.Response(200, content=self.validation_answer)

        if path.startswith("/api/skattemelding/v2/"):
            parts = path.rstrip("/").split("/")
            year = int(parts[-2])
            orgnr = parts[-1]
            self.fetched.append(f"{request.url.host}{path}")
            # Must use Maskinporten host + Bearer token, never ID-porten host.
            assert request.url.host == "api-test.sits.no"
            assert request.headers["authorization"].startswith(f"Bearer mp-token-{orgnr}-")
            err_status = self.fetch_status_by_org.get(orgnr)
            if err_status is not None:
                return httpx.Response(err_status, text="ikke tilgjengelig")
            return httpx.Response(200, content=_utkast(year))

        raise AssertionError(f"unexpected {request.method} {request.url}")


def _wire_stub(
    monkeypatch: pytest.MonkeyPatch, stub: _StubSkatteetaten
) -> tuple[SkattemeldingClient, _StubTokenProvider]:
    tokens = _StubTokenProvider()

    def make_http() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(stub))

    monkeypatch.setattr(client_module, "_client", make_http)
    monkeypatch.setattr(instances_module, "_client", make_http)
    skatt_client = SkattemeldingClient(
        token_provider=tokens,  # type: ignore[arg-type]
        base_url=API_URL,
        idporten_base_url=None,
        app=AppInstanceClient(APP_URL),
    )
    return skatt_client, tokens


def _create_extra_as(
    client: TestClient,
    database_url: str,
    *,
    email: str,
    orgnr: str,
    close: bool = True,
    register_snapshot: bool = True,
    with_systemuser: bool = True,
    resources: tuple[str, ...] | None = None,
    systemuser_status: str = "accepted",
) -> dict[str, Any]:
    reg = register(client, email, full_name=f"Eier {orgnr}")
    company = _company(client, reg["memberships"][0]["organization_id"], orgnr=orgnr, form="AS")
    _post_opening(
        client,
        company["id"],
        [_line("1920", debit="30000.00"), _line("2000", credit="30000.00")],
    )
    for type_code, gross in (("salg_hoy_sats", "12500.00"), ("kontorrekvisita", "1250.00")):
        res = record(
            client,
            company["id"],
            type_code=type_code,
            gross_amount=gross,
            occurred_on=f"{LAST_YEAR}-03-14",
        )
        assert res.status_code == 201, res.text
    if close:
        closed = write(
            client,
            "POST",
            f"/api/v1/companies/{company['id']}/arsavslutning",
            json={"aar": LAST_YEAR, "bekreftet": True, "skattekostnad": "1980.00"},
        )
        assert closed.status_code == 201, closed.text
    if register_snapshot:
        _register_snapshot(database_url, company["id"], auditor=None, orgnr=orgnr)
    if with_systemuser:
        insert_system_user(
            client,
            company["id"],
            status=systemuser_status,
            resources=resources or (systemregister.SKATTEMELDING_RESOURCE,),
            external_ref=f"ext-{orgnr}",
        )
    return company


# --- Season & config guards (zero Neon wakeups) -----------------------------


def test_season_and_config_guards_avoid_db_wakeups() -> None:
    assert scheduled.is_tax_season(date(THIS_YEAR, 1, 31)) is False
    assert scheduled.is_tax_season(date(THIS_YEAR, 2, 1)) is True
    assert scheduled.is_tax_season(date(THIS_YEAR, 5, 31)) is True
    assert scheduled.is_tax_season(date(THIS_YEAR, 6, 1)) is False

    def boom_sessions() -> Any:
        raise AssertionError("DB session must not be opened when skipped")

    async def exercise() -> None:
        # Outside tax season -> returns immediately without opening DB.
        outside = await scheduled.prefetch_and_validate_due(
            boom_sessions, today=date(THIS_YEAR, 1, 15)
        )
        assert outside.skipped_outside_season is True
        assert outside.evaluated == 0

        # Inside season but unconfigured -> returns immediately without opening DB.
        unconfigured_cfg = Settings(
            environment="test",
            maskinporten_client_id=None,
            skatteetaten_api_base_url=None,
            altinn_skattemelding_app_url=None,
        )
        unconfigured = await scheduled.prefetch_and_validate_due(
            boom_sessions, today=IN_SEASON, settings=unconfigured_cfg
        )
        assert unconfigured.skipped_unconfigured is True
        assert unconfigured.evaluated == 0

    import asyncio

    asyncio.run(exercise())


# --- Happy path, dedup, rejection, and stored answers -----------------------


async def _seed_human_benefits_answer(
    sessions: Any,
    company_id: int,
    *,
    answer: bool = False,
) -> None:
    """Seed a prior human-initiated filing carrying an explicit ytelser answer."""
    async with sessions() as db:
        user_id = await db.scalar(select(User.id).order_by(User.id).limit(1))
        assert user_id is not None
        db.add(
            SkattemeldingFiling(
                company_id=company_id,
                year=LAST_YEAR,
                status=SkattemeldingStatus.AVVIST.value,
                melding_id="SKI:HUMAN-PRIOR",
                partsnummer=3001570199,
                request_xml="<old/>",
                content_hash="0" * 64,
                answers={"ytelser_til_aksjonaerer": answer, "skjema_aar": LAST_YEAR},
                has_auditor=False,
                aarsresultat=0,
                skattemessig_resultat=0,
                beregnet_skatt=None,
                findings=[],
                validation_status="validertMedFeil",
                validation_xml="<old/>",
                validated_at=utc_now() - timedelta(days=1),
                created_by_user_id=int(user_id),
            )
        )
        await db.commit()


def test_scheduled_prefetch_validates_eligible_as_and_deduplicates_by_hash(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = books(client, database_url, form="AS")
    company_id = int(company["id"])
    insert_system_user(
        client,
        company_id,
        status="accepted",
        resources=(systemregister.SKATTEMELDING_RESOURCE,),
        external_ref="ext-as-valid",
    )

    stub = _StubSkatteetaten(validation_answer=ACCEPTED)
    skatt_client, tokens = _wire_stub(monkeypatch, stub)
    sessions = _sessions(client)

    async def run_flow() -> tuple[
        scheduled.ScheduledPrefetchSummary,
        scheduled.ScheduledPrefetchSummary,
        scheduled.ScheduledPrefetchSummary,
        list[SkattemeldingFiling],
    ]:
        # Without an explicit human answer to ytelser_til_aksjonaerer, scheduled
        # pre-fetch MUST skip instead of fabricating False on a submittable filing.
        unanswered = await scheduled.prefetch_and_validate_due(
            sessions, today=IN_SEASON, client=skatt_client
        )
        await _seed_human_benefits_answer(sessions, company_id, answer=False)
        first = await scheduled.prefetch_and_validate_due(
            sessions, today=IN_SEASON, client=skatt_client
        )
        second = await scheduled.prefetch_and_validate_due(
            sessions, today=IN_SEASON, client=skatt_client
        )
        async with sessions() as db:
            rows = list(
                await db.scalars(
                    select(SkattemeldingFiling)
                    .where(SkattemeldingFiling.company_id == company_id)
                    .order_by(SkattemeldingFiling.id)
                )
            )
        return unanswered, first, second, rows

    unanswered, first, second, filings = _run_on_portal(client, run_flow)

    assert unanswered.evaluated == 1
    assert unanswered.skipped_blocked == 1
    assert unanswered.validated == 0

    assert first.year == LAST_YEAR
    assert first.evaluated == 1
    assert first.validated == 1
    assert first.rejected == 0
    assert first.failed == 0
    assert stub.altinn_calls == 0  # submission is strictly human-only
    assert len(stub.fetched) == 1
    assert len(stub.validated) == 1
    assert all(org == company["orgnr"] and ref == "ext-as-valid" for _, org, ref in tokens.calls)

    # Persisted filing has created_by_user_id=None, status=validert, never submitted.
    assert len(filings) == 2
    filing = filings[-1]
    assert filing.status == SkattemeldingStatus.VALIDERT.value
    assert filing.validation_status == "validertOK"
    assert filing.created_by_user_id is None
    assert filing.submitted_at is None
    assert filing.altinn_instance_id is None
    assert filing.answers["ytelser_til_aksjonaerer"] is False

    # Second run skips unchanged books with ZERO additional Skatteetaten HTTP calls!
    assert second.evaluated == 1
    assert second.validated == 0
    assert second.skipped_unchanged == 1
    assert len(stub.fetched) == 1
    assert len(stub.validated) == 1


def test_scheduled_prefetch_persists_rejected_and_preserves_stored_benefits_answer(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    company = books(client, database_url, form="AS")
    company_id = int(company["id"])
    insert_system_user(
        client,
        company_id,
        status="accepted",
        resources=(systemregister.SKATTEMELDING_RESOURCE,),
        external_ref="ext-as-rej",
    )

    stub = _StubSkatteetaten(validation_answer=_refused())
    skatt_client, _ = _wire_stub(monkeypatch, stub)
    sessions = _sessions(client)
    caplog.set_level(logging.ERROR, logger="myntos.skattemelding.scheduled")

    async def exercise() -> tuple[
        scheduled.ScheduledPrefetchSummary,
        scheduled.ScheduledPrefetchSummary,
        list[SkattemeldingFiling],
    ]:
        # Seed a prior human-answered AVVIST filing with stale hash and ytelser=True.
        await _seed_human_benefits_answer(sessions, company_id, answer=True)

        first = await scheduled.prefetch_and_validate_due(
            sessions, today=IN_SEASON, client=skatt_client
        )
        second = await scheduled.prefetch_and_validate_due(
            sessions, today=IN_SEASON, client=skatt_client
        )
        async with sessions() as db:
            rows = list(
                await db.scalars(
                    select(SkattemeldingFiling)
                    .where(SkattemeldingFiling.company_id == company_id)
                    .order_by(SkattemeldingFiling.id)
                )
            )
        return first, second, rows

    first, second, filings = _run_on_portal(client, exercise)

    assert first.rejected == 1
    assert second.skipped_unchanged == 1
    assert len(filings) == 2
    newest = filings[-1]
    assert newest.status == SkattemeldingStatus.AVVIST.value
    assert newest.created_by_user_id is None
    assert newest.answers["ytelser_til_aksjonaerer"] is True
    # Confirm the XML envelope sent to Skatteetaten carried harYtelseMellomAksjonaer...=true.
    sent_envelope = stub.validated[-1][1].decode("utf-8")
    assert "harYtelseMellomAksjonaer" in base64.b64decode(
        sent_envelope.split("<content>")[1].split("</content>")[0]
    ).decode("utf-8")
    assert any("Scheduled AS skattemelding validation rejected" in r.msg for r in caplog.records)


# --- Eligibility exclusions (ENK, open year, blocked, filed, closed, test) --


def test_scheduled_prefetch_strictly_skips_ineligible_companies(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. ENK with closed year AND approved systembruker -> MUST NEVER be touched.
    enk = books(client, database_url, form="ENK")
    insert_system_user(
        client,
        int(enk["id"]),
        status="accepted",
        resources=(systemregister.SKATTEMELDING_RESOURCE,),
        external_ref="ext-enk",
    )

    # 2. AS with pending (not accepted) systembruker -> skipped.
    _create_extra_as(
        client,
        database_url,
        email="pending-sys@example.no",
        orgnr="910000012",
        systemuser_status="new",
    )

    # 3. AS with accepted systembruker missing SKATTEMELDING_RESOURCE -> skipped.
    _create_extra_as(
        client,
        database_url,
        email="rf1086-only@example.no",
        orgnr="910000020",
        resources=(systemregister.AKSJONAERREGISTER_RESOURCE,),
    )

    # 4. AS with open (not closed) prior financial year -> skipped.
    _create_extra_as(
        client,
        database_url,
        email="open-year@example.no",
        orgnr="910000039",
        close=False,
    )

    # 5. AS with blocking pre-check (no register snapshot -> revisor_ukjent FEIL).
    blocked_as = _create_extra_as(
        client,
        database_url,
        email="blocked-as@example.no",
        orgnr="910000047",
        register_snapshot=False,
    )

    # 6. AS already filed (SENDT) -> skipped_already_filed.
    filed_as = _create_extra_as(
        client,
        database_url,
        email="filed-as@example.no",
        orgnr="910000055",
    )

    # 7. Closed/deleted AS -> skipped.
    closed_as = _create_extra_as(
        client,
        database_url,
        email="closed-as@example.no",
        orgnr="910000063",
    )

    # 8. Test company (is_test=True) -> skipped.
    test_as = _create_extra_as(
        client,
        database_url,
        email="test-as@example.no",
        orgnr="910000071",
    )

    sessions = _sessions(client)

    async def mark_states() -> None:
        async with sessions() as db:
            db.add(
                SkattemeldingFiling(
                    company_id=int(filed_as["id"]),
                    year=LAST_YEAR,
                    status=SkattemeldingStatus.SENDT.value,
                    melding_id="SKI:FILED",
                    partsnummer=3001570199,
                    request_xml="<sent/>",
                    content_hash="1" * 64,
                    answers={"ytelser_til_aksjonaerer": False},
                    has_auditor=False,
                    aarsresultat=0,
                    skattemessig_resultat=0,
                    beregnet_skatt=None,
                    findings=[],
                    validation_status="validertOK",
                    validation_xml="<ok/>",
                    validated_at=utc_now(),
                    submitted_at=utc_now(),
                    created_by_user_id=None,
                )
            )
            await db.execute(
                sa.update(Company)
                .where(Company.id == int(closed_as["id"]))
                .values(closed_at=utc_now())
            )
            await db.execute(
                sa.update(Company).where(Company.id == int(test_as["id"])).values(is_test=True)
            )
            await db.commit()

    _run_on_portal(client, mark_states)

    stub = _StubSkatteetaten(validation_answer=ACCEPTED)
    skatt_client, _ = _wire_stub(monkeypatch, stub)

    async def run_sweep() -> scheduled.ScheduledPrefetchSummary:
        return await scheduled.prefetch_and_validate_due(
            sessions, today=IN_SEASON, client=skatt_client
        )

    summary = _run_on_portal(client, run_sweep)

    # Only blocked_as and filed_as passed candidate SQL discovery, and both skipped cleanly.
    assert summary.evaluated == 2
    assert summary.skipped_blocked == 1
    assert summary.skipped_already_filed == 1
    assert summary.validated == 0
    assert summary.rejected == 0
    assert summary.failed == 0
    assert {o.company_id: o.status for o in summary.outcomes} == {
        int(blocked_as["id"]): "skipped_blocked",
        int(filed_as["id"]): "skipped_already_filed",
    }
    assert stub.fetched == []
    assert stub.validated == []


# --- Async validation (>10 MB) + resume polling -----------------------------


def test_scheduled_prefetch_handles_async_validation_and_resumes_pending_job(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = books(client, database_url, form="AS")
    company_id = int(company["id"])
    insert_system_user(
        client,
        company_id,
        status="accepted",
        resources=(systemregister.SKATTEMELDING_RESOURCE,),
        external_ref="ext-as-async",
    )

    # Complete on the 2nd poll so run 1 (1 poll) stores a running job, and run 2 finishes it.
    stub = _StubSkatteetaten(
        validation_answer=ACCEPTED,
        async_mode=True,
        async_complete_after_polls=2,
    )
    skatt_client, _ = _wire_stub(monkeypatch, stub)
    sessions = _sessions(client)
    low_threshold_settings = Settings(environment="test", skattemelding_async_threshold_bytes=1)

    async def run_async_flow() -> tuple[
        scheduled.ScheduledPrefetchSummary,
        scheduled.ScheduledPrefetchSummary,
        list[SkattemeldingValidationJob],
        list[SkattemeldingFiling],
    ]:
        await _seed_human_benefits_answer(sessions, company_id, answer=False)
        first = await scheduled.prefetch_and_validate_due(
            sessions,
            today=IN_SEASON,
            client=skatt_client,
            settings=low_threshold_settings,
            async_max_polls=1,
            async_poll_interval=0.0,
        )
        second = await scheduled.prefetch_and_validate_due(
            sessions,
            today=IN_SEASON,
            client=skatt_client,
            settings=low_threshold_settings,
            async_max_polls=1,
            async_poll_interval=0.0,
        )
        async with sessions() as db:
            jobs = list(
                await db.scalars(
                    select(SkattemeldingValidationJob).where(
                        SkattemeldingValidationJob.company_id == company_id
                    )
                )
            )
            filings = list(
                await db.scalars(
                    select(SkattemeldingFiling).where(SkattemeldingFiling.company_id == company_id)
                )
            )
        return first, second, jobs, filings

    first, second, jobs, filings = _run_on_portal(client, run_async_flow)

    assert first.async_started == 1
    assert first.validated == 0
    assert second.validated == 1
    assert len(stub.async_started) == 1  # resumed existing job instead of starting a duplicate
    assert len(jobs) == 1
    assert jobs[0].status == "completed"
    assert jobs[0].created_by_user_id is None
    validated_filings = [f for f in filings if f.status == SkattemeldingStatus.VALIDERT.value]
    assert len(validated_filings) == 1
    assert validated_filings[0].id == jobs[0].filing_id
    assert validated_filings[0].created_by_user_id is None


# --- Per-company error containment & 403 draft-not-ready --------------------


def test_scheduled_prefetch_isolates_failures_and_handles_not_available(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    failing_as = _create_extra_as(
        client, database_url, email="fail-as@example.no", orgnr="910000101"
    )
    not_ready_as = _create_extra_as(
        client, database_url, email="notready-as@example.no", orgnr="910000128"
    )
    healthy_as = _create_extra_as(
        client, database_url, email="healthy-as@example.no", orgnr="910000136"
    )

    stub = _StubSkatteetaten(
        validation_answer=ACCEPTED,
        validate_status_by_org={"910000101": 500},
        fetch_status_by_org={"910000128": 403},
    )
    skatt_client, _ = _wire_stub(monkeypatch, stub)
    sessions = _sessions(client)
    caplog.clear()
    caplog.set_level(logging.WARNING, logger="myntos.skattemelding.scheduled")

    async def exercise() -> tuple[scheduled.ScheduledPrefetchSummary, list[SkattemeldingFiling]]:
        for c in (failing_as, not_ready_as, healthy_as):
            await _seed_human_benefits_answer(sessions, int(c["id"]), answer=False)
        summary = await scheduled.prefetch_and_validate_due(
            sessions, today=IN_SEASON, client=skatt_client
        )
        async with sessions() as db:
            rows = list(
                await db.scalars(
                    select(SkattemeldingFiling).where(
                        SkattemeldingFiling.status == SkattemeldingStatus.VALIDERT.value
                    )
                )
            )
        return summary, rows

    summary, filings = _run_on_portal(client, exercise)

    assert summary.evaluated == 3
    assert summary.failed == 1
    assert summary.skipped_not_available == 1
    assert summary.validated == 1
    assert {o.company_id: o.status for o in summary.outcomes} == {
        int(failing_as["id"]): "failed",
        int(not_ready_as["id"]): "skipped_not_available",
        int(healthy_as["id"]): "validated",
    }
    assert len(filings) == 1
    assert filings[0].company_id == int(healthy_as["id"])
    assert filings[0].status == SkattemeldingStatus.VALIDERT.value
    assert filings[0].created_by_user_id is None

    # 500 logged at ERROR with zero PII (no orgnr in message/template); 403 logged at WARNING.
    errors = [
        r
        for r in caplog.records
        if r.levelno == logging.ERROR and r.name == "myntos.skattemelding.scheduled"
    ]
    warnings = [
        r
        for r in caplog.records
        if r.levelno == logging.WARNING and r.name == "myntos.skattemelding.scheduled"
    ]
    assert len(errors) == 1
    assert "910000101" not in errors[0].getMessage()
    assert len(warnings) == 1
    assert "910000128" not in warnings[0].getMessage()
