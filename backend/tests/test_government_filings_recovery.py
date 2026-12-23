"""Regression tests for government filings crash/timeout recovery, locking, 6G, and Oslo dates.

Covers:
1. MVA ``/tilbakemelding`` recovery after a lost Altinn reply (``feilet`` with
   stored ``altinn_instance_id`` -> promotes to ``mottatt``, persists receipt +
   KID + 2740 settlement; keeps ``feilet`` when Altinn confirms unfinished).
2. One-step MVA ``POST /mva/termin/send`` row locking (``FOR UPDATE``) and
   concurrent in-flight duplicate guard.
3. Skattemelding ``/tilbakemelding`` recovery after a lost Altinn reply
   (``feilet`` -> ``mottatt`` / ``sendt`` / ``hos_revisor``; stays ``feilet``
   when Altinn confirms unfinished).
4. NAV Inntektsmelding pre-send commit (``status='sendt_nav'``, ``nav_status='SENDER'``),
   timeout -> ``USIKKER`` + ``oppdater-status`` recovery (both accepted and
   still-open cases), and 409 duplicate recovery (preserving/backfilling NAV ID).
5. Årsregnskap ``with_for_update`` lock, immediate ``altinn_instance_id`` commit
   before upload/validate/confirm, mid-upload crash survival, and duplicate
   concurrent prepare refusal.
6. 6G cap provisional grunnbeløp warning from 1 May 2027 in NAV refund claims,
   Inntektsmelding drafts, and summary PDFs.
7. RF-1086 unclear answers (408/409/timeout) kept as ``sendt``, replacement
   a-melding targeting latest accepted/submitted rather than a failed
   replacement, and Sammenstilling PDF using ``oslo_today()`` past midnight UTC.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Literal

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap.models import AarsregnskapFiling
from myntos.aksjonaer.models import AksjonaerFilingStatus
from myntos.amelding import sammenstilling as sammenstilling_mod
from myntos.amelding import sammenstilling_pdf
from myntos.amelding import service as amelding_service
from myntos.amelding.models import AmeldingStatus, AmeldingSubmission
from myntos.api.v1 import aksjonaer as aksjonaer_api
from myntos.api.v1 import mva as mva_api
from myntos.api.v1 import skattemelding as skattemelding_api
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core import clock as clock_mod
from myntos.core.config import get_settings
from myntos.domain.fravaer import inntektsmelding as im_render
from myntos.domain.fravaer.models import InntektsmeldingDraft
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import NavRefundClaim
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.integrations.altinn import instances as altinn_instances
from myntos.integrations.altinn import systemregister
from myntos.integrations.altinn.instances import AltinnInstanceError, InstanceRef
from myntos.integrations.nav import sykepenger
from myntos.integrations.skatteetaten import aksjonaer as ske_aksjonaer
from myntos.integrations.skatteetaten import amelding as ske_amelding
from tests.conftest import insert_system_user, register, write
from tests.test_aarsregnskap_api import (
    PARTY_ID as BRREG_PARTY_ID,
)
from tests.test_aarsregnskap_api import (
    _approve_systembruker as _approve_brreg_sysuser,
)
from tests.test_aarsregnskap_api import (
    _create_closed_as,
    _enable_brreg_env,
    _stub_brreg_altinn,
)
from tests.test_aksjonaer_api import (
    _approve_systembruker as _approve_rf1086_sysuser,
)
from tests.test_aksjonaer_api import (
    _as_company as _rf1086_as_company,
)
from tests.test_aksjonaer_api import (
    _configure_altinn_and_ske,
    _seed_register,
)
from tests.test_cashflow_api import THIS_YEAR
from tests.test_fravaer import FNR_YOUNG, _setup_employee
from tests.test_kontoplan import in_app
from tests.test_mva_api import (
    INSTANCE_ID as MVA_INSTANCE_ID,
)
from tests.test_mva_api import (
    LAST_YEAR as MVA_LAST_YEAR,
)
from tests.test_mva_api import (
    Skatteetaten as MvaSkatteetaten,
)
from tests.test_mva_api import (
    book as mva_book,
)
from tests.test_mva_api import (
    books as mva_books,
)
from tests.test_mva_api import (
    check as mva_check,
)
from tests.test_mva_api import (
    send as mva_send,
)
from tests.test_mva_api import (
    settlement_lines as mva_settlement_lines,
)
from tests.test_mva_api import (
    skatteetaten as mva_skatteetaten,  # noqa: F401
)
from tests.test_nav_inntektsmelding_api import (
    REF_SYK,
    SEND_UUID_SYK,
    UNDERENHET,
    _RecordingTokenProvider,
    _setup_company_with_underenhet,
)
from tests.test_nav_inntektsmelding_api import (
    nav_env as nav_env,
)
from tests.test_payroll_amelding_hardening import (
    _add_employee,
    _create_employer,
    _post_run,
)
from tests.test_skattemelding_api import (
    INSTANCE_ID as SKATT_INSTANCE_ID,
)
from tests.test_skattemelding_api import (
    Skatteetaten as SkattSkatteetaten,
)
from tests.test_skattemelding_api import (
    books as skatt_books,
)
from tests.test_skattemelding_api import (
    check as skatt_check,
)
from tests.test_skattemelding_api import (
    send as skatt_send,
)
from tests.test_skattemelding_api import (
    skatteetaten as skatt_skatteetaten,  # noqa: F401
)

PRIOR_YEAR = date.today().year - 1


@pytest.fixture
def pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# --- 1. MVA /tilbakemelding recovery after lost Altinn reply -----------------------


def test_mva_tilbakemelding_recovers_failed_filing_when_altinn_ended(
    client: TestClient,
    mva_skatteetaten: MvaSkatteetaten,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When Altinn accepted MVA but the reply timed out, /tilbakemelding promotes & settles."""
    company = mva_books(client)
    cid = company["id"]
    mva_book(client, cid, "salg_hoy_sats", "12500.00")
    filing = mva_check(client, cid).json()

    # Simulate Altinn completing submission (process_calls=2) right before the reply drops.
    real_client = mva_api._client()
    orig_submit = real_client.submit

    async def timeout_after_accept(ref: InstanceRef, *, id_porten_altinn_token: str) -> Any:
        await orig_submit(ref, id_porten_altinn_token=id_porten_altinn_token)
        raise AltinnInstanceError("ReadTimeout waiting for Altinn process/next reply")

    monkeypatch.setattr(real_client, "submit", timeout_after_accept)
    monkeypatch.setattr(mva_api, "_client", lambda: real_client)

    failed = mva_send(client, cid, filing)
    assert failed.status_code == 502, failed.text
    failed_filing = failed.json()["filing"]
    assert failed_filing["status"] == "feilet"
    assert failed_filing["altinn_instance_id"] == MVA_INSTANCE_ID
    assert failed_filing["settlement_voucher_id"] is None
    assert mva_settlement_lines(client, cid) == []

    # Calling /tilbakemelding queries Altinn, promotes feilet -> mottatt, stores KID &
    # receipt PDF, and books the 2740 settlement voucher!
    recovered = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/innsendinger/{filing['id']}/tilbakemelding",
    )
    assert recovered.status_code == 200, recovered.text
    body = recovered.json()
    assert body["status"] == "mottatt"
    assert body["submitted_at"] is not None
    assert body["error"] is None
    assert body["payment_kid"] is not None
    assert body["settlement_voucher_id"] is not None
    assert {d["data_type"] for d in body["documents"]} == {
        "valideringsresultat",
        "betalingsinformasjon",
        "kvittering",
    }
    assert len(mva_settlement_lines(client, cid)) > 0


def test_mva_tilbakemelding_keeps_feilet_when_altinn_did_not_end(
    client: TestClient,
    mva_skatteetaten: MvaSkatteetaten,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If Altinn confirms the instance never ended, /tilbakemelding must NOT promote it."""
    company = mva_books(client)
    cid = company["id"]
    mva_book(client, cid, "salg_hoy_sats", "12500.00")
    filing = mva_check(client, cid).json()

    # Refuse process/next on the first call so the instance stays unfinished on Altinn.
    mva_skatteetaten.refuse_process_at = 1
    failed = mva_send(client, cid, filing)
    assert failed.status_code == 502
    assert failed.json()["filing"]["status"] == "feilet"
    assert failed.json()["filing"]["altinn_instance_id"] == MVA_INSTANCE_ID

    checked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/innsendinger/{filing['id']}/tilbakemelding",
    )
    assert checked.status_code == 200, checked.text
    body = checked.json()
    assert body["status"] == "feilet"
    assert body["settlement_voucher_id"] is None
    assert mva_settlement_lines(client, cid) == []

    # Filing without an Altinn instance ID is still refused with 409.
    fresh = mva_check(client, cid).json()
    no_inst = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/innsendinger/{fresh['id']}/tilbakemelding",
    )
    assert no_inst.status_code == 409
    assert no_inst.json()["code"] == "filing_not_submittable"


# --- 2. One-step MVA send lock & concurrent duplicate prevention -------------------


def test_one_step_mva_send_acquires_lock_and_blocks_inflight_duplicate(
    client: TestClient,
    mva_skatteetaten: MvaSkatteetaten,  # noqa: F811
) -> None:
    """POST /mva/termin/send locks Company FOR UPDATE and refuses while another instance is live."""
    # Verify PostgreSQL dialect emits FOR UPDATE for the Company lock query.
    pg_dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    pg_sql = str(
        select(Company.id).where(Company.id == 1).with_for_update().compile(dialect=pg_dialect)
    )
    assert "FOR UPDATE" in pg_sql.upper()

    company = mva_books(client)
    cid = company["id"]
    mva_book(client, cid, "salg_hoy_sats", "12500.00")

    # Simulate an in-flight filing (status=validert with live altinn_instance_id).
    inflight = mva_check(client, cid).json()

    async def _attach_instance(db: AsyncSession) -> None:
        row = await db.scalar(
            select(MvaFiling).where(MvaFiling.id == inflight["id"], MvaFiling.company_id == cid)
        )
        assert row is not None
        row.altinn_instance_id = MVA_INSTANCE_ID
        await db.commit()

    in_app(client, _attach_instance)

    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/termin/send",
        json={"aar": MVA_LAST_YEAR, "termin": 1, "bekreftet": True},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "filing_not_submittable"
    assert mva_skatteetaten.process_calls == 0

    # Mark the in-flight row feilet so one-step send can proceed, and verify it
    # issues the Company row lock before inserting/submitting!
    async def _clear_inflight(db: AsyncSession) -> None:
        row = await db.scalar(
            select(MvaFiling).where(MvaFiling.id == inflight["id"], MvaFiling.company_id == cid)
        )
        assert row is not None
        row.status = FilingStatus.FEILET.value
        await db.commit()

    in_app(client, _clear_inflight)

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    engine = sessions.kw["bind"]
    captured_sql: list[str] = []

    def _capture(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        captured_sql.append(statement.lower())

    event.listen(engine.sync_engine, "before_cursor_execute", _capture)
    try:
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/termin/send",
            json={"aar": MVA_LAST_YEAR, "termin": 1, "bekreftet": True},
        )
        assert res.status_code == 200, res.text
        assert res.json()["status"] == "mottatt"
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _capture)

    insert_idx = next(i for i, s in enumerate(captured_sql) if "insert into mva_filing" in s)
    lock_indices = [
        i
        for i, s in enumerate(captured_sql)
        if s.startswith("select company.id") and "from company" in s
    ]
    assert lock_indices and min(lock_indices) < insert_idx


# --- 3. Skattemelding /tilbakemelding recovery after lost Altinn reply -------------


def test_skattemelding_tilbakemelding_recovers_failed_filing_when_altinn_ended(
    client: TestClient,
    database_url: str,
    skatt_skatteetaten: SkattSkatteetaten,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When Altinn accepted skattemelding but reply dropped, /tilbakemelding promotes it."""
    company = skatt_books(client, database_url)
    cid = company["id"]
    filing = skatt_check(client, cid).json()

    real_client = skattemelding_api._client()
    orig_submit = real_client.submit

    async def timeout_after_submit(ref: InstanceRef, *, id_porten_altinn_token: str) -> Any:
        await orig_submit(ref, id_porten_altinn_token=id_porten_altinn_token)
        raise AltinnInstanceError("ReadTimeout waiting for Altinn submit reply")

    monkeypatch.setattr(real_client, "submit", timeout_after_submit)
    monkeypatch.setattr(skattemelding_api, "_client", lambda: real_client)

    failed = skatt_send(client, cid, filing)
    assert failed.status_code == 502, failed.text
    assert failed.json()["filing"]["status"] == "feilet"
    assert failed.json()["filing"]["altinn_instance_id"] == SKATT_INSTANCE_ID

    # Case A: Altinn has process_ended=True and no tilbakemelding XML yet -> promotes to sendt!
    skatt_skatteetaten.answers = False
    promoted_sendt = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing['id']}/tilbakemelding",
    )
    assert promoted_sendt.status_code == 200, promoted_sendt.text
    assert promoted_sendt.json()["status"] == "sendt"
    assert promoted_sendt.json()["submitted_at"] is not None
    assert promoted_sendt.json()["error"] is None

    # Case B: Once tilbakemelding XML arrives -> promotes to mottatt with stored doc!
    skatt_skatteetaten.answers = True
    promoted_mottatt = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing['id']}/tilbakemelding",
    )
    assert promoted_mottatt.status_code == 200, promoted_mottatt.text
    body = promoted_mottatt.json()
    assert body["status"] == "mottatt"
    assert [d["data_type"] for d in body["documents"]] == ["tilbakemelding"]


def test_skattemelding_tilbakemelding_keeps_feilet_when_altinn_unfinished(
    client: TestClient,
    database_url: str,
    skatt_skatteetaten: SkattSkatteetaten,  # noqa: F811
) -> None:
    """When upload failed before submission, /tilbakemelding keeps status=feilet."""
    skatt_skatteetaten.refuse_upload = True
    company = skatt_books(client, database_url)
    cid = company["id"]
    filing = skatt_check(client, cid).json()

    failed = skatt_send(client, cid, filing)
    assert failed.status_code == 502
    assert failed.json()["filing"]["status"] == "feilet"
    assert failed.json()["filing"]["altinn_instance_id"] == SKATT_INSTANCE_ID

    checked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing['id']}/tilbakemelding",
    )
    assert checked.status_code == 200, checked.text
    assert checked.json()["status"] == "feilet"


def test_skattemelding_tilbakemelding_recovers_revisor_confirmation_after_timeout(
    client: TestClient,
    database_url: str,
    skatt_skatteetaten: SkattSkatteetaten,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """For a company with revisor, timeout after Altinn confirm recovers feilet -> hos_revisor."""
    company = skatt_books(client, database_url, auditor="Revisjon og Råd AS")
    cid = company["id"]
    filing = skatt_check(client, cid).json()

    real_client = skattemelding_api._client()
    orig_confirm = real_client.confirm

    async def timeout_after_confirm(ref: InstanceRef, *, id_porten_altinn_token: str) -> Any:
        await orig_confirm(ref, id_porten_altinn_token=id_porten_altinn_token)
        raise AltinnInstanceError("ReadTimeout after confirm moved to Task_2Revisor")

    monkeypatch.setattr(real_client, "confirm", timeout_after_confirm)
    monkeypatch.setattr(skattemelding_api, "_client", lambda: real_client)

    failed = skatt_send(client, cid, filing)
    assert failed.status_code == 502
    assert failed.json()["filing"]["status"] == "feilet"
    assert failed.json()["filing"]["altinn_instance_id"] == SKATT_INSTANCE_ID

    recovered = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing['id']}/tilbakemelding",
    )
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["status"] == "hos_revisor"
    assert recovered.json()["error"] is None


# --- 4. NAV inntektsmelding pre-send commit, timeout & duplicate recovery ----------


def test_nav_inntektsmelding_presend_commit_timeout_and_status_recovery(
    client: TestClient,
    nav_env: _RecordingTokenProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """NAV send commits SENDT_NAV/SENDER before HTTP, marks timeout USIKKER, and recovers."""
    del nav_env
    cid, emp_id = _setup_company_with_underenhet(client, "nav-timeout@example.no")
    insert_system_user(client, cid, external_ref="myntos-timeout-ext")

    draft_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
        json={
            "employee_id": emp_id,
            "ytelse": "sykepenger",
            "first_absence_day": f"{THIS_YEAR}-04-01",
            "nav_forespoersel_id": REF_SYK,
            "contact_phone": "40000000",
        },
    )
    assert draft_resp.status_code == 201, draft_resp.text
    draft_id = int(draft_resp.json()["id"])

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    observed_presend: list[tuple[str, str | None, bool]] = []

    async def timeout_handler(request: httpx.Request) -> httpx.Response:
        # Read committed state in an independent DB session while the HTTP call is in flight!
        async with sessions() as check_db:
            row = await check_db.scalar(
                select(InntektsmeldingDraft).where(
                    InntektsmeldingDraft.id == draft_id,
                    InntektsmeldingDraft.company_id == cid,
                )
            )
            assert row is not None
            observed_presend.append(
                (row.status, row.nav_status, row.submitted_to_nav_at is not None)
            )
        raise httpx.ReadTimeout("simulated NAV timeout", request=request)

    monkeypatch.setattr(
        sykepenger,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler)),
    )

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}/send",
        json={},
    )
    assert res.status_code == 502, res.text
    assert observed_presend == [("sendt_nav", "SENDER", True)]

    # Draft must NOT look unsent: status=sendt_nav, nav_status=USIKKER.
    after_timeout = client.get(f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}").json()
    assert after_timeout["status"] == "sendt_nav"
    assert after_timeout["nav_status"] == "USIKKER"
    assert after_timeout["nav_error_code"] == "USIKKER_STATUS"
    assert after_timeout["submitted_to_nav_at"] is not None

    # Blind retry with Ny is blocked (409).
    retry = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}/send",
        json={},
    )
    assert retry.status_code == 409
    assert retry.json()["code"] == "nav_inntektsmelding_state"

    # Polling oppdater-status queries NAV forespørsler, discovers NAV actually received
    # the submission (with SEND_UUID_SYK), backfills nav_innsending_id, and polls GODKJENT!
    def recovery_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/forespoersler":
            return httpx.Response(
                200,
                json=[
                    {
                        "navReferanseId": REF_SYK,
                        "orgnr": UNDERENHET,
                        "sykmeldtFnr": FNR_YOUNG,
                        "status": "BESVART",
                        "inntektsmeldingId": SEND_UUID_SYK,
                        "fom": f"{THIS_YEAR}-04-01",
                    }
                ],
            )
        if request.url.path == f"/v1/inntektsmelding/{SEND_UUID_SYK}":
            return httpx.Response(200, json={"innsendingId": SEND_UUID_SYK, "status": "GODKJENT"})
        return httpx.Response(404)

    monkeypatch.setattr(
        sykepenger,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(recovery_handler)),
    )

    refreshed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}/oppdater-status",
    )
    assert refreshed.status_code == 200, refreshed.text
    rbody = refreshed.json()
    assert rbody["status"] == "godkjent_nav"
    assert rbody["nav_innsending_id"] == SEND_UUID_SYK


def test_nav_inntektsmelding_duplicate_recovers_nav_id_and_persists_sent_state(
    client: TestClient,
    nav_env: _RecordingTokenProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When NAV answers 409 duplicate, Myntos recovers NAV ID and commits sendt_nav."""
    del nav_env
    cid, emp_id = _setup_company_with_underenhet(client, "nav-dup-rec@example.no")
    insert_system_user(client, cid, external_ref="myntos-dup-ext")

    draft_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
        json={
            "employee_id": emp_id,
            "ytelse": "sykepenger",
            "first_absence_day": f"{THIS_YEAR}-04-01",
            "nav_forespoersel_id": REF_SYK,
            "contact_phone": "40000000",
        },
    )
    assert draft_resp.status_code == 201
    draft_id = int(draft_resp.json()["id"])

    def dup_and_lookup(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/inntektsmelding":
            return httpx.Response(
                409, json={"feilkode": "DUPLIKAT", "feilmelding": "Allerede sendt"}
            )
        if request.url.path == "/v1/forespoersler":
            return httpx.Response(
                200,
                json=[
                    {
                        "navReferanseId": REF_SYK,
                        "orgnr": UNDERENHET,
                        "sykmeldtFnr": FNR_YOUNG,
                        "status": "BESVART",
                        "inntektsmeldingId": SEND_UUID_SYK,
                        "fom": f"{THIS_YEAR}-04-01",
                    }
                ],
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        sykepenger,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(dup_and_lookup)),
    )

    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}/send",
        json={},
    )
    assert dup.status_code == 409, dup.text
    assert dup.json()["code"] == "nav_inntektsmelding_state"

    stored = client.get(f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}").json()
    assert stored["status"] == "sendt_nav"
    assert stored["nav_innsending_id"] == SEND_UUID_SYK
    assert stored["nav_status"] == "MOTTATT"


def test_nav_inntektsmelding_timeout_resets_to_klar_when_nav_confirms_open_and_sync_backfills_dup(
    client: TestClient,
    nav_env: _RecordingTokenProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Open forespørsel resets USIKKER -> klar; 409 without ID stores DUPLIKAT & sync backfills."""
    del nav_env
    cid, emp_id = _setup_company_with_underenhet(client, "nav-open-dup@example.no")
    insert_system_user(client, cid, external_ref="myntos-open-ext")

    draft_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
        json={
            "employee_id": emp_id,
            "ytelse": "sykepenger",
            "first_absence_day": f"{THIS_YEAR}-04-01",
            "nav_forespoersel_id": REF_SYK,
            "contact_phone": "40000000",
        },
    )
    assert draft_resp.status_code == 201
    draft_id = int(draft_resp.json()["id"])

    # 1. Timeout leaves USIKKER.
    monkeypatch.setattr(
        sykepenger,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("timeout", request=req))
            )
        ),
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}/send",
            json={},
        ).status_code
        == 502
    )

    # 2. NAV confirms forespørsel is still AKTIV with no inntektsmeldingId -> resets to klar!
    monkeypatch.setattr(
        sykepenger,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    json=[
                        {
                            "navReferanseId": REF_SYK,
                            "orgnr": UNDERENHET,
                            "sykmeldtFnr": FNR_YOUNG,
                            "status": "AKTIV",
                            "fom": f"{THIS_YEAR}-04-01",
                        }
                    ],
                )
            )
        ),
    )
    reconciled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}/oppdater-status",
    )
    assert reconciled.status_code == 200, reconciled.text
    assert reconciled.json()["status"] == "klar"

    # 3. Retry gets 409 duplicate with no ID available yet -> commits DUPLIKAT in sendt_nav.
    monkeypatch.setattr(
        sykepenger,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(409, json={"feilmelding": "Allerede innsendt"})
            )
        ),
    )
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}/send",
        json={},
    )
    assert dup.status_code == 409
    after_dup = client.get(f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}").json()
    assert after_dup["status"] == "sendt_nav"
    assert after_dup["nav_status"] == "DUPLIKAT"
    assert after_dup["nav_innsending_id"] is None

    # 4. Subsequent forespørsel sync carrying NAV's inntektsmeldingId backfills the draft!
    monkeypatch.setattr(
        sykepenger,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    json=[
                        {
                            "navReferanseId": REF_SYK,
                            "orgnr": UNDERENHET,
                            "sykmeldtFnr": FNR_YOUNG,
                            "status": "BESVART",
                            "inntektsmeldingId": SEND_UUID_SYK,
                            "fom": f"{THIS_YEAR}-04-01",
                        }
                    ],
                )
            )
        ),
    )
    sync_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/nav/forespoersler/hent",
        json={"api_families": ["sykepenger"]},
    )
    assert sync_res.status_code == 200, sync_res.text
    backfilled = client.get(f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}").json()
    assert backfilled["nav_innsending_id"] == SEND_UUID_SYK
    assert backfilled["nav_status"] == "MOTTATT"


# --- 5. Årsregnskap lock & immediate altinn_instance_id persistence ----------------


def test_aarsregnskap_commits_instance_id_before_upload_and_blocks_duplicate_prepare(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Filing row & altinn_instance_id are committed before upload; crash never loses instance."""
    company = _create_closed_as(client, year=2025)
    cid = company["id"]
    _enable_brreg_env(monkeypatch)
    _approve_brreg_sysuser(client, cid, monkeypatch)
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={
            "aar": 2025,
            "approval_date": "2026-05-15",
            "confirming_representative": "Kari Nordmann",
        },
    )

    guid = str(uuid.uuid4())
    hoved_id = str(uuid.uuid4())
    under_id = str(uuid.uuid4())
    expected_instance_id = f"{BRREG_PARTY_ID}/{guid}"
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    seen_committed_before_upload: list[str | None] = []

    async def crash_on_upload(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path.endswith("/instances"):
            return httpx.Response(
                201,
                json={
                    "id": expected_instance_id,
                    "data": [
                        {"id": hoved_id, "dataType": "Hovedskjema"},
                        {"id": under_id, "dataType": "Underskjema"},
                    ],
                    "process": {"currentTask": {"elementId": "Utfylling"}, "ended": None},
                },
            )
        if request.method == "PUT" and path.endswith(f"/data/{hoved_id}"):
            # Verify the filing row & instance ID are ALREADY committed in DB!
            async with sessions() as check_db:
                row = await check_db.scalar(
                    select(AarsregnskapFiling)
                    .where(
                        AarsregnskapFiling.company_id == cid,
                        AarsregnskapFiling.year == 2025,
                    )
                    .order_by(AarsregnskapFiling.id.desc())
                    .limit(1)
                )
                seen_committed_before_upload.append(row.altinn_instance_id if row else None)
            raise RuntimeError("simulated worker crash mid-upload")
        return httpx.Response(404)

    monkeypatch.setattr(
        altinn_instances,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(crash_on_upload)),
    )

    crashed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/klargjor",
        json={
            "aar": 2025,
            "aarsresultat": 156000,
            "sum_eiendeler": 230000,
            "bekreftet": True,
        },
    )
    assert crashed.status_code == 500

    assert seen_committed_before_upload == [expected_instance_id]
    overview = client.get(f"/api/v1/companies/{cid}/aarsregnskap?aar=2025").json()
    assert len(overview["filings"]) == 1
    assert overview["filings"][0]["altinn_instance_id"] == expected_instance_id
    assert overview["filings"][0]["status"] == "feilet"

    # Now succeed once (creates a clean LAAST filing); a second identical /klargjor or
    # /send must be refused with 409 so two requests never spawn two Altinn instances!
    trace = _stub_brreg_altinn(monkeypatch)
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/klargjor",
        json={
            "aar": 2025,
            "aarsresultat": 156000,
            "sum_eiendeler": 230000,
            "bekreftet": True,
            "laas": True,
        },
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "laast"
    post_instances_count = sum(
        1 for m, p, _ in trace["auth_headers"] if m == "POST" and p.endswith("/instances")
    )
    assert post_instances_count == 1

    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/klargjor",
        json={
            "aar": 2025,
            "aarsresultat": 156000,
            "sum_eiendeler": 230000,
            "bekreftet": True,
            "laas": True,
        },
    )
    assert dup.status_code == 409, dup.text
    assert dup.json()["code"] == "aarsregnskap_not_submittable"
    assert (
        sum(1 for m, p, _ in trace["auth_headers"] if m == "POST" and p.endswith("/instances")) == 1
    )


# --- 6. Provisional 6G cap warning on/after 1 May 2027 -----------------------------


def test_six_g_cap_provisional_warning_on_and_after_2027_05_01(
    client: TestClient, pii_key: None
) -> None:
    """Claims & drafts on/after 2027-05-01 explicitly warn about provisional 6G; April does not."""
    del pii_key
    session = register(client, "provisional-6g@example.no")
    org_id = int(session["memberships"][0]["organization_id"])
    co_res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000012",
            "name": "Høy Lønn AS",
            "first_financial_year": 2027,
        },
    )
    assert co_res.status_code == 201, co_res.text
    cid = int(co_res.json()["id"])
    # 80 000 kr/mnd exceeds 6G/12 (68 274.50 kr/mnd) so 6G cap actively clips the refund.
    emp_id = _setup_employee(
        client,
        cid,
        full_name="Heidi Høy",
        fnr=FNR_YOUNG,
        monthly_salary="80000.00",
    )

    # 1. Absence starting 2027-04-01 (confirmed 2026-05-01 G rate) -> NO provisional warning.
    apr_abs = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/registreringer",
        json={
            "employee_id": emp_id,
            "kind": "sykemelding",
            "start_date": "2027-04-01",
            "end_date": "2027-04-25",
            "status": "sokt",
        },
    )
    assert apr_abs.status_code == 201, apr_abs.text
    apr_id = int(apr_abs.json()["id"])
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/fravaer/registreringer/{apr_id}/godkjenn"
        ).status_code
        == 200
    )
    apr_refund = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/registreringer/{apr_id}/nav-refusjon",
        json={"booked_date": "2027-04-28"},
    )
    assert apr_refund.status_code == 201, apr_refund.text
    apr_claim_id = int(apr_refund.json()["nav_refund_claim_id"])

    # 2. Absence starting 2027-05-15 (provisional G period!) -> MUST warn about provisional 6G!
    may_abs = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/registreringer",
        json={
            "employee_id": emp_id,
            "kind": "sykemelding",
            "start_date": "2027-05-15",
            "end_date": "2027-06-15",
            "status": "sokt",
        },
    )
    assert may_abs.status_code == 201, may_abs.text
    may_id = int(may_abs.json()["id"])
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/fravaer/registreringer/{may_id}/godkjenn"
        ).status_code
        == 200
    )
    may_refund = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/registreringer/{may_id}/nav-refusjon",
        json={"booked_date": "2027-06-20"},
    )
    assert may_refund.status_code == 201, may_refund.text
    may_claim_id = int(may_refund.json()["nav_refund_claim_id"])

    notes: dict[str, str] = {}

    async def _read_claims(db: AsyncSession) -> None:
        c_apr = await db.scalar(
            select(NavRefundClaim).where(
                NavRefundClaim.id == apr_claim_id, NavRefundClaim.company_id == cid
            )
        )
        c_may = await db.scalar(
            select(NavRefundClaim).where(
                NavRefundClaim.id == may_claim_id, NavRefundClaim.company_id == cid
            )
        )
        assert c_apr is not None and c_may is not None
        notes["apr"] = c_apr.note or ""
        notes["may"] = c_may.note or ""

    in_app(client, _read_claims)
    assert "foreløpig" not in notes["apr"].lower()
    assert "foreløpig 6g-grense" in notes["may"].lower()
    assert "1. mai 2027" in notes["may"]
    assert "avkortet" in notes["may"].lower()
    assert "\u2014" not in notes["may"]

    # 3. InntektsmeldingDraft & render data for 2027-05-15 also carry the provisional warning.
    draft_may = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
        json={
            "employee_id": emp_id,
            "ytelse": "sykepenger",
            "first_absence_day": "2027-05-15",
        },
    )
    assert draft_may.status_code == 201, draft_may.text
    basis_note = draft_may.json()["income_basis_note"] or ""
    assert "foreløpig 6g-grense" in basis_note.lower()
    assert "1. mai 2027" in basis_note
    assert "\u2014" not in basis_note

    render_data = im_render.InntektsmeldingRenderData(
        draft_id=1,
        company_name="Høy Lønn AS",
        company_orgnr="910000012",
        underenhet_orgnr=None,
        company_address=None,
        employee_name="Heidi Høy",
        employee_number="1",
        arbeidsforhold_id="AF-1",
        fte_percent=Decimal("100.0"),
        ytelse="sykepenger",
        status="utkast",
        first_absence_day=date(2027, 5, 15),
        employer_period_start=date(2027, 5, 15),
        employer_period_end=date(2027, 5, 30),
        calculated_monthly_income=Decimal("80000.00"),
        overridden_monthly_income=None,
        income_basis_note=basis_note,
        employer_requests_refund=True,
        refund_amount_monthly=Decimal("68274.50"),
        naturalytelser_dropped_monthly=Decimal("0.00"),
    )
    assert render_data.monthly_6g_cap_provisional is True
    assert render_data.monthly_6g_cap_warning is not None
    pdf_bytes = im_render.render_inntektsmelding_pdf(render_data)
    assert pdf_bytes.startswith(b"%PDF-1.4")


# --- 7. RF-1086 unclear answers, replacement a-melding, and Sammenstilling Oslo date -


def test_rf1086_treats_408_409_and_hovedskjema_timeout_as_uncertain_sendt(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RF-1086 treats 408/409 and 1086H timeouts as uncertain SENDT (matching a-melding)."""
    _configure_altinn_and_ske(monkeypatch)
    monkeypatch.setattr(aksjonaer_api, "_today", lambda: date(2027, 1, 15))
    company = _rf1086_as_company(client)
    cid = company["id"]
    sc_id, _, _ = _seed_register(client, cid)
    _approve_rf1086_sysuser(client, cid, monkeypatch)

    # Case 1: ReadTimeout on 1086H (before hovedskjemaId returns) -> SENDT (not FEILET!).
    def timeout_1086h(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout on 1086H", request=request)

    monkeypatch.setattr(
        ske_aksjonaer,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(timeout_1086h)),
    )
    r_timeout = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": 2026, "share_class_id": sc_id, "bekreftet": True},
    )
    assert r_timeout.status_code == 502, r_timeout.text
    assert r_timeout.json()["filing"]["status"] == AksjonaerFilingStatus.SENDT.value

    # Case 2: HTTP 408 Request Timeout on bekreft -> SENDT (not FEILET!).
    hoved_uuid = str(uuid.uuid4())

    def err408_bekreft(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/1086H"):
            return httpx.Response(200, json={"hovedskjemaId": hoved_uuid})
        if request.url.path.endswith("/1086U"):
            return httpx.Response(200, content=b"")
        if request.url.path.endswith("/bekreft"):
            return httpx.Response(408, json={"kode": "TIMEOUT", "melding": "Tidsavbrudd"})
        return httpx.Response(404)

    monkeypatch.setattr(
        ske_aksjonaer,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(err408_bekreft)),
    )
    r_408 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": 2026, "share_class_id": sc_id, "bekreftet": True, "prov_paa_nytt": True},
    )
    assert r_408.status_code == 502, r_408.text
    assert r_408.json()["filing"]["status"] == AksjonaerFilingStatus.SENDT.value
    assert r_408.json()["filing"]["hovedskjema_id"] == hoved_uuid

    # Case 3: HTTP 409 Conflict on bekreft -> SENDT (not FEILET!).
    def err409_bekreft(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/1086H"):
            return httpx.Response(200, json={"hovedskjemaId": hoved_uuid})
        if request.url.path.endswith("/1086U"):
            return httpx.Response(200, content=b"")
        if request.url.path.endswith("/bekreft"):
            return httpx.Response(409, json={"kode": "CONFLICT", "melding": "Allerede bekreftet"})
        return httpx.Response(404)

    monkeypatch.setattr(
        ske_aksjonaer,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(err409_bekreft)),
    )
    r_409 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": 2026, "share_class_id": sc_id, "bekreftet": True, "prov_paa_nytt": True},
    )
    assert r_409.status_code == 502, r_409.text
    assert r_409.json()["filing"]["status"] == AksjonaerFilingStatus.SENDT.value


def test_replacement_amelding_targets_accepted_submission_not_failed_replacement(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, pii_key: None
) -> None:
    """After an accepted a-melding and a failed replacement, the next replaces the accepted one."""
    del pii_key
    cid = _create_employer(client, email="amelding-repl-chain@example.no", first_year=2026)
    _add_employee(
        client,
        cid,
        full_name="Marte Melding",
        fnr=FNR_YOUNG,
        monthly_salary="50000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    _post_run(client, cid, {"year": 2026, "month": 3, "payday": "2026-03-25"})

    insert_system_user(client, cid, resources=(systemregister.AMELDING_RESOURCE,))
    monkeypatch.setenv("SKATTEETATEN_AMELDING_API_BASE_URL", "https://amelding.test")
    get_settings.cache_clear()
    monkeypatch.setattr(amelding_service, "is_amelding_available", lambda _cfg=None: True)
    monkeypatch.setattr(amelding_service, "get_token_provider", _RecordingTokenProvider)

    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        lev = json.loads(request.content)["leveranse"]
        sent.append(
            {
                "meldingsId": lev.get("meldingsId"),
                "erstatterMeldingsId": lev.get("erstatterMeldingsId"),
            }
        )
        if len(sent) == 2:
            # Second submission (a replacement) times out and never arrives!
            raise httpx.ReadTimeout("lost replacement", request=request)
        return httpx.Response(
            200,
            json={
                "dialogId": str(uuid.uuid4()),
                "forsendelseId": str(uuid.uuid4()),
                "meldingsId": lev.get("meldingsId"),
            },
        )

    monkeypatch.setattr(
        ske_amelding,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    try:
        # 1. First submission succeeds (mark godkjent to represent accepted return M1).
        r1 = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/amelding/send",
            json={"year": 2026, "month": 3},
        )
        assert r1.status_code == 201, r1.text
        sub1_id = int(r1.json()["id"])

        async def _mark_accepted(db: AsyncSession) -> None:
            row = await db.scalar(
                select(AmeldingSubmission).where(
                    AmeldingSubmission.id == sub1_id,
                    AmeldingSubmission.company_id == cid,
                )
            )
            assert row is not None
            row.status = AmeldingStatus.GODKJENT.value
            await db.commit()

        in_app(client, _mark_accepted)

        # 2. Replacement M2 times out -> stored as feilet with submitted_at != None.
        r2 = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/amelding/send",
            json={"year": 2026, "month": 3},
        )
        assert r2.status_code == 502, r2.text

        # 3. Replacement M3 MUST target M1 (the accepted return), NOT the failed replacement M2!
        r3 = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/amelding/send",
            json={"year": 2026, "month": 3},
        )
        assert r3.status_code == 201, r3.text
        assert len(sent) == 3
        assert sent[0]["erstatterMeldingsId"] is None
        assert sent[1]["erstatterMeldingsId"] == sent[0]["meldingsId"]
        assert sent[2]["erstatterMeldingsId"] == sent[0]["meldingsId"]
        assert sent[2]["erstatterMeldingsId"] != sent[1]["meldingsId"]
    finally:
        get_settings.cache_clear()


def test_sammenstilling_uses_oslo_today_just_after_midnight_norway(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, pii_key: None
) -> None:
    """At 2026-12-31 23:30 UTC (2027-01-01 00:30 Oslo), generated_on must be 2027-01-01."""
    del pii_key
    cid = _create_employer(client, email="sammenstilling-oslo@example.no", first_year=2026)
    emp_id, _ = _add_employee(
        client,
        cid,
        full_name="Oslo Midnatt",
        fnr=FNR_YOUNG,
        monthly_salary="45000.00",
        card={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
    )
    _post_run(client, cid, {"year": 2026, "month": 12, "payday": "2026-12-15"})

    # 2026-12-31 23:30 UTC == 2027-01-01 00:30 CET (Europe/Oslo).
    monkeypatch.setattr(clock_mod, "utc_now", lambda: datetime(2026, 12, 31, 23, 30, tzinfo=UTC))

    captured_dates: list[date] = []
    orig_render = sammenstilling_pdf.render_sammenstilling_pdf

    def spy_render(
        data: sammenstilling_pdf.SammenstillingData, *, language: Literal["nb", "en"] = "nb"
    ) -> bytes:
        captured_dates.append(data.generated_on)
        return orig_render(data, language=language)

    monkeypatch.setattr(sammenstilling_pdf, "render_sammenstilling_pdf", spy_render)

    async def _run(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        await sammenstilling_mod.render_sammenstilling_for_employee(
            db, company=co, year=2026, employee_id=emp_id
        )

    in_app(client, _run)
    assert captured_dates == [date(2027, 1, 1)]
