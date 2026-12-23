"""End-to-end API tests for live NAV LPS Inntektsmelding & Sykmelding integration.

Verifies:
- ``GET .../fravaer/nav/status`` readiness, approved vs. missing Altinn resources,
  and hovedenhet vs. ``PayrollSettings.underenhet_orgnr`` separation.
- Syncing NAV forespørsler across Sykepenger, Foreldrepenger, and K9 SIF
  (including ``OPPLÆRINGSPENGER``), keyed ``fnr_hmac`` employee matching with
  zero plaintext fnr persisted, and incremental ``fraLoepenr`` cursors.
- Syncing NAV sykmeldinger, importing into ``AbsenceRecord`` (updating 16-day
  arbeidsgiverperiode), and human-only official PDF streaming (closed to agent
  keys with 403 ``not_for_agent_keys``).
- Pre-filling drafts from NAV forespørsler, comparing NAV A-inntekt 3-month
  averages (exact ``Decimal``), live submission across all 3 APIs + self-initiated
  omsorgspenger refund claims, error persistence on NAV 400 validation failure,
  409 duplicate handling, and status polling.
- Agent key approval queue (``202 approval_pending``) with real ``Gjelder``
  summaries from ``myntos.auth.approval_targets``.
- Strict cross-company 404 isolation across all new routes.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.config import get_settings
from myntos.domain.fravaer import nav_sync
from myntos.integrations.altinn import systemregister
from myntos.integrations.nav import foreldrepenger, sif, sykepenger
from tests.conftest import agent_header, insert_system_user, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_fravaer import FNR_YOUNG, _setup_employee

HOVEDENHET = "910000004"
UNDERENHET = "910000012"
OTHER_COMPANY = "915933149"

REF_SYK = "11111111-2222-4333-8444-555555555501"
REF_FP = "11111111-2222-4333-8444-555555555502"
REF_SIF = "11111111-2222-4333-8444-555555555503"
SYKM_UUID = "22222222-3333-4444-8555-666666666601"
SEND_UUID_SYK = "aaaaaaaa-1111-4222-8333-444444444401"
SEND_UUID_FP = "aaaaaaaa-1111-4222-8333-444444444402"
SEND_UUID_SIF = "aaaaaaaa-1111-4222-8333-444444444403"
SEND_UUID_OMSORG = "aaaaaaaa-1111-4222-8333-444444444404"


class _RecordingTokenProvider:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def get_access_token(
        self,
        scopes: Any,
        *,
        consumer_org: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> str:
        self.calls.append(
            {
                "scopes": list(scopes),
                "consumer_org": consumer_org,
                "systemuser_org": systemuser_org,
                "external_ref": external_ref,
            }
        )
        return f"fake-mp-token-{'-'.join(scopes)}"


@pytest.fixture
def nav_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[_RecordingTokenProvider]:
    provider = _RecordingTokenProvider()
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("MASKINPORTEN_CLIENT_ID", "test-mp-client")
    monkeypatch.setenv("MASKINPORTEN_JWK", '{"kty":"RSA","kid":"k1"}')
    get_settings.cache_clear()
    monkeypatch.setattr(nav_sync, "get_token_provider", lambda: provider)
    yield provider
    get_settings.cache_clear()


def _setup_company_with_underenhet(client: TestClient, email: str) -> tuple[int, int]:
    session = register(client, email)
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=HOVEDENHET, name="Fjord Tek AS")
    cid = int(company["id"])

    # Configure explicit underenhet_orgnr so we verify hovedenhet vs underenhet separation.
    upd = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/innstillinger",
        json={"underenhet_orgnr": UNDERENHET},
    )
    assert upd.status_code == 200, upd.text

    emp_id = _setup_employee(
        client,
        cid,
        full_name="Kari Nordmann",
        fnr=FNR_YOUNG,
        monthly_salary="55000.00",
    )
    return cid, emp_id


def test_nav_status_and_unavailable_without_systembruker(
    client: TestClient, nav_env: _RecordingTokenProvider
) -> None:
    del nav_env
    cid, _ = _setup_company_with_underenhet(client, "nav-status@example.no")

    st = client.get(f"/api/v1/companies/{cid}/fravaer/nav/status")
    assert st.status_code == 200, st.text
    body = st.json()
    assert body["maskinporten_configured"] is True
    assert body["environment"] == "test"
    assert body["company_orgnr"] == HOVEDENHET
    assert body["underenhet_orgnr"] == UNDERENHET
    assert body["effective_underenhet_orgnr"] == UNDERENHET
    assert body["has_underenhet_configured"] is True
    assert body["sykepenger_inntektsmelding_ready"] is False
    assert body["sykepenger_sykmelding_ready"] is False
    assert body["foreldrepenger_ready"] is False
    assert body["sif_ready"] is False
    assert len(body["missing_resources"]) == 4

    # Attempting to sync without an approved systembruker returns 503.
    resp = write(client, "POST", f"/api/v1/companies/{cid}/fravaer/nav/sykmeldinger/hent", json={})
    assert resp.status_code == 503, resp.text
    assert resp.json()["code"] == "nav_inntektsmelding_not_available"

    # Approve all 4 NAV resources on systembruker.
    insert_system_user(client, cid, external_ref="myntos-nav-ext-1")
    st2 = client.get(f"/api/v1/companies/{cid}/fravaer/nav/status")
    assert st2.status_code == 200
    body2 = st2.json()
    assert body2["sykepenger_inntektsmelding_ready"] is True
    assert body2["sykepenger_sykmelding_ready"] is True
    assert body2["foreldrepenger_ready"] is True
    assert body2["sif_ready"] is True
    assert body2["missing_resources"] == []


def test_sykmelding_sync_import_and_human_only_pdf(
    client: TestClient,
    nav_env: _RecordingTokenProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cid, emp_id = _setup_company_with_underenhet(client, "nav-sykm@example.no")
    insert_system_user(client, cid, external_ref="myntos-sykm-ext")

    syk_payloads: list[dict[str, Any]] = []

    def syk_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/sykmeldinger":
            req_body = json.loads(request.content.decode("utf-8"))
            syk_payloads.append(req_body)
            if req_body.get("fraLoepenr") == 101:
                return httpx.Response(200, json=[])
            return httpx.Response(
                200,
                json=[
                    {
                        "sykmeldingId": SYKM_UUID,
                        "loepenr": 100,
                        "orgnr": UNDERENHET,
                        "sykmeldt": {"fnr": FNR_YOUNG, "navn": "Kari Nordmann"},
                        "status": "SENDT",
                        "sykmeldingsperioder": [
                            {
                                "fom": f"{THIS_YEAR}-03-01",
                                "tom": f"{THIS_YEAR}-03-22",
                                "grad": 100,
                            }
                        ],
                        "meldingTilArbeidsgiver": "Gradvis opptrapping anbefales",
                    }
                ],
            )
        if request.url.path == f"/v1/sykmelding/{SYKM_UUID}/pdf":
            return httpx.Response(200, content=b"%PDF-1.7\nofficial-nav-sykmelding\n%%EOF")
        raise AssertionError(f"Unexpected path {request.url.path}")

    monkeypatch.setattr(
        sykepenger,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(syk_handler)),
    )

    synced = write(
        client, "POST", f"/api/v1/companies/{cid}/fravaer/nav/sykmeldinger/hent", json={}
    )
    assert synced.status_code == 200, synced.text
    s_body = synced.json()
    assert s_body["fetched_count"] == 1
    assert s_body["created_count"] == 1
    assert s_body["matched_employees_count"] == 1
    item = s_body["items"][0]
    assert item["employee_id"] == emp_id
    assert item["fnr_masked"].endswith("*****")
    assert FNR_YOUNG not in synced.text

    # Verify hovedenhet went to Maskinporten while underenhet went to NAV payload.
    assert nav_env.calls[0]["systemuser_org"] == HOVEDENHET
    assert nav_env.calls[0]["external_ref"] == "myntos-sykm-ext"
    assert syk_payloads[0]["orgnr"] == UNDERENHET

    # Second sync advances incremental cursor fraLoepenr = 101.
    synced2 = write(
        client, "POST", f"/api/v1/companies/{cid}/fravaer/nav/sykmeldinger/hent", json={}
    )
    assert synced2.status_code == 200
    assert syk_payloads[1]["fraLoepenr"] == 101

    sykm_id = int(item["id"])

    # Import into absence_record and verify 16-day employer period + 6 NAV days.
    imported = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/nav/sykmeldinger/{sykm_id}/importer",
        json={},
    )
    assert imported.status_code == 201, imported.text
    imp_body = imported.json()
    assert imp_body["sykmelding"]["absence_record_id"] == imp_body["absence"]["id"]
    assert imp_body["absence"]["employer_period_days"] == 16
    assert imp_body["absence"]["nav_period_days"] == 6

    # Re-importing the same sykmelding is rejected with 409.
    dup_imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/nav/sykmeldinger/{sykm_id}/importer",
        json={},
    )
    assert dup_imp.status_code == 409
    assert dup_imp.json()["code"] == "nav_inntektsmelding_state"

    # Human session can download official PDF; agent key is strictly refused (403).
    pdf_resp = client.get(f"/api/v1/companies/{cid}/fravaer/nav/sykmeldinger/{sykm_id}/pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF-")

    key_hdr = agent_header(client, cid, scopes=("read", "write", "post"))
    key_pdf = client.get(
        f"/api/v1/companies/{cid}/fravaer/nav/sykmeldinger/{sykm_id}/pdf",
        headers=key_hdr,
    )
    assert key_pdf.status_code == 403
    assert key_pdf.json()["code"] == "not_for_agent_keys"


def test_forespoersler_draft_ainntekt_submit_poll_and_omsorgspenger(
    client: TestClient,
    nav_env: _RecordingTokenProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cid, emp_id = _setup_company_with_underenhet(client, "nav-im-full@example.no")
    insert_system_user(client, cid, external_ref="myntos-im-ext")

    syk_poll_status = {"status": "GODKJENT"}

    def syk_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/forespoersler":
            return httpx.Response(
                200,
                json=[
                    {
                        "navReferanseId": REF_SYK,
                        "loepenr": 10,
                        "orgnr": UNDERENHET,
                        "fnr": FNR_YOUNG,
                        "status": "AKTIV",
                        "type": "KOMPLETT",
                        "skjaeringstidspunkt": f"{THIS_YEAR}-04-01",
                        "arbeidsgiverperioder": [
                            {"fom": f"{THIS_YEAR}-04-01", "tom": f"{THIS_YEAR}-04-16"}
                        ],
                    }
                ],
            )
        if request.url.path == "/v1/inntekt":
            return httpx.Response(
                200,
                json={
                    "inntektPerMaaned": {
                        f"{THIS_YEAR}-01": 54000.0,
                        f"{THIS_YEAR}-02": 55000.0,
                        f"{THIS_YEAR}-03": 56000.0,
                    },
                    "gjennomsnittAvMaaneder": 55000.0,
                },
            )
        if request.url.path == "/v1/inntektsmelding":
            return httpx.Response(201, json={"innsendingId": SEND_UUID_SYK})
        if request.url.path == f"/v1/inntektsmelding/{SEND_UUID_SYK}":
            return httpx.Response(
                200,
                json={"innsendingId": SEND_UUID_SYK, **syk_poll_status},
            )
        raise AssertionError(f"Unexpected syk path {request.url.path}")

    def fp_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/forespoersel/forespoersler":
            return httpx.Response(
                200,
                json=[
                    {
                        "forespoerselId": REF_FP,
                        "loepenr": 20,
                        "orgnr": UNDERENHET,
                        "soekerFnr": FNR_YOUNG,
                        "status": "UNDER_BEHANDLING",
                        "ytelseType": "FORELDREPENGER",
                        "startdato": f"{THIS_YEAR}-03-01",
                    }
                ],
            )
        if request.url.path == "/v1/inntektsmelding/send-inn":
            return httpx.Response(
                200, json={"inntektsmeldingId": SEND_UUID_FP, "status": "GODKJENT"}
            )
        raise AssertionError(f"Unexpected fp path {request.url.path}")

    def sif_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/forespoersel/forespoersler":
            return httpx.Response(
                200,
                json=[
                    {
                        "forespoerselId": REF_SIF,
                        "loepenr": 30,
                        "orgnr": UNDERENHET,
                        "soekerFnr": FNR_YOUNG,
                        "status": "UNDER_BEHANDLING",
                        "ytelseType": "OPPLÆRINGSPENGER",
                        "etterspurtePerioder": [
                            {"fom": f"{THIS_YEAR}-03-10", "tom": f"{THIS_YEAR}-03-13"}
                        ],
                    }
                ],
            )
        if request.url.path == "/v1/inntektsmelding/send-inn":
            assert "OPPLÆRINGSPENGER" in request.content.decode("utf-8")
            return httpx.Response(200, json=SEND_UUID_SIF)
        if request.url.path == "/v1/inntektsmelding/refusjonskrav-omsorgspenger/send":
            assert "fraværHeleDagenPerioder" in request.content.decode("utf-8")
            return httpx.Response(200, json=SEND_UUID_OMSORG)
        raise AssertionError(f"Unexpected sif path {request.url.path}")

    monkeypatch.setattr(
        sykepenger, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(syk_handler))
    )
    monkeypatch.setattr(
        foreldrepenger,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(fp_handler)),
    )
    monkeypatch.setattr(
        sif, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(sif_handler))
    )

    # 1. Sync all 3 families at once.
    synced = write(
        client, "POST", f"/api/v1/companies/{cid}/fravaer/nav/forespoersler/hent", json={}
    )
    assert synced.status_code == 200, synced.text
    sync_body = synced.json()
    assert sync_body["fetched_count"] == 3
    assert sync_body["created_count"] == 3
    assert set(sync_body["api_families_synced"]) == {"sykepenger", "foreldrepenger", "sif"}

    by_family = {item["api_family"]: item for item in sync_body["items"]}
    assert by_family["sif"]["ytelse"] == "opplaeringspenger"
    assert by_family["sif"]["nav_ytelse_raw"] == "OPPLÆRINGSPENGER"

    # 2. Create draft from Sykepenger forespørsel, compare A-inntekt, submit, and poll status.
    syk_f_id = by_family["sykepenger"]["id"]
    draft_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/nav/forespoersler/{syk_f_id}/utkast",
        json={"contact_phone": "40000000"},
    )
    assert draft_resp.status_code == 201, draft_resp.text
    syk_draft = draft_resp.json()
    assert syk_draft["nav_forespoersel_id"] == REF_SYK
    assert syk_draft["employer_period_start"] == f"{THIS_YEAR}-04-01"
    assert syk_draft["employer_period_end"] == f"{THIS_YEAR}-04-16"
    syk_draft_id = syk_draft["id"]

    # Duplicate Ny draft from same forespørsel is blocked with 409.
    dup_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/nav/forespoersler/{syk_f_id}/utkast",
        json={},
    )
    assert dup_draft.status_code == 409

    # Fetch NAV A-inntekt comparison.
    ainntekt_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{syk_draft_id}/nav-inntekt",
    )
    assert ainntekt_resp.status_code == 200, ainntekt_resp.text
    ai_body = ainntekt_resp.json()
    assert ai_body["gjennomsnitt_av_maaneder"] == "55000.00"
    assert ai_body["difference"] == "0.00"

    # Submit live to NAV Sykepenger.
    sent_syk = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{syk_draft_id}/send",
        json={},
    )
    assert sent_syk.status_code == 200, sent_syk.text
    assert sent_syk.json()["status"] == "sendt_nav"
    assert sent_syk.json()["nav_innsending_id"] == SEND_UUID_SYK
    assert sent_syk.json()["nav_ainntekt_avg"] == "55000.00"

    # Poll status -> transitions to godkjent_nav.
    polled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{syk_draft_id}/oppdater-status",
    )
    assert polled.status_code == 200, polled.text
    assert polled.json()["status"] == "godkjent_nav"
    assert polled.json()["nav_status"] == "GODKJENT"

    # 3. Foreldrepenger draft + live submit (immediately GODKJENT).
    fp_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/nav/forespoersler/{by_family['foreldrepenger']['id']}/utkast",
        json={"contact_phone": "40000000"},
    )
    assert fp_draft.status_code == 201, fp_draft.text
    sent_fp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{fp_draft.json()['id']}/send",
        json={},
    )
    assert sent_fp.status_code == 200, sent_fp.text
    assert sent_fp.json()["status"] == "godkjent_nav"
    assert sent_fp.json()["nav_innsending_id"] == SEND_UUID_FP

    # 4. K9 SIF (OPPLÆRINGSPENGER) draft + live submit (bare UUID response).
    sif_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/nav/forespoersler/{by_family['sif']['id']}/utkast",
        json={"contact_phone": "40000000"},
    )
    assert sif_draft.status_code == 201, sif_draft.text
    sent_sif = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{sif_draft.json()['id']}/send",
        json={},
    )
    assert sent_sif.status_code == 200, sent_sif.text
    assert sent_sif.json()["status"] == "sendt_nav"
    assert sent_sif.json()["nav_innsending_id"] == SEND_UUID_SIF

    # 5. Self-initiated omsorgspenger refund claim (NO nav_forespoersel_id required).
    omsorg_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
        json={
            "employee_id": emp_id,
            "ytelse": "omsorgspenger",
            "first_absence_day": f"{THIS_YEAR}-03-20",
            "contact_phone": "40000000",
        },
    )
    assert omsorg_draft.status_code == 201, omsorg_draft.text
    sent_omsorg = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{omsorg_draft.json()['id']}/send",
        json={
            "omsorgspenger_info": {
                "har_utbetalt_pliktige_dager": True,
                "fravaer_hele_dagen_perioder": [
                    {"fom": f"{THIS_YEAR}-03-20", "tom": f"{THIS_YEAR}-03-22"}
                ],
            }
        },
    )
    assert sent_omsorg.status_code == 200, sent_omsorg.text
    assert sent_omsorg.json()["nav_innsending_id"] == SEND_UUID_OMSORG
    assert all(call["systemuser_org"] == HOVEDENHET for call in nav_env.calls)


def test_nav_validation_rejection_persists_and_duplicate_returns_409(
    client: TestClient,
    nav_env: _RecordingTokenProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del nav_env
    cid, emp_id = _setup_company_with_underenhet(client, "nav-errors@example.no")
    insert_system_user(client, cid, external_ref="myntos-err-ext")

    draft_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
        json={
            "employee_id": emp_id,
            "ytelse": "sykepenger",
            "first_absence_day": f"{THIS_YEAR}-04-01",
            "nav_forespoersel_id": str(uuid.uuid4()),
            "contact_phone": "40000000",
        },
    )
    assert draft_resp.status_code == 201, draft_resp.text
    draft_id = draft_resp.json()["id"]

    # NAV 400 -> persists avvist_nav + error fields and returns 502.
    monkeypatch.setattr(
        sykepenger,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    400,
                    json={"feilkode": "INNTEKT_FEIL", "feilmelding": "Inntekt avviker uten årsak"},
                )
            )
        ),
    )
    err_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}/send",
        json={},
    )
    assert err_resp.status_code == 502
    assert err_resp.json()["code"] == "nav_inntektsmelding_remote"

    read_back = client.get(f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}")
    assert read_back.status_code == 200
    assert read_back.json()["status"] == "avvist_nav"
    assert read_back.json()["nav_error_code"] == "INNTEKT_FEIL"
    assert "Inntekt avviker" in (read_back.json()["nav_error_message"] or "")

    # NAV 409 -> returns 409 nav_inntektsmelding_state.
    monkeypatch.setattr(
        sykepenger,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(409, json={"feilmelding": "Allerede innsendt"})
            )
        ),
    )
    dup_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}/send",
        json={},
    )
    assert dup_resp.status_code == 409
    assert dup_resp.json()["code"] == "nav_inntektsmelding_state"


def test_agent_key_send_holds_with_approval_target_and_cross_company_404(
    client: TestClient,
    nav_env: _RecordingTokenProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del nav_env
    cid, emp_id = _setup_company_with_underenhet(client, "nav-agent-hold@example.no")
    insert_system_user(
        client,
        cid,
        resources=(systemregister.NAV_SYKEPENGER_INNTEKTSMELDING_RESOURCE,),
        external_ref="myntos-agent-ext",
    )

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
    draft_id = draft_resp.json()["id"]

    # Agent key calling /send is ALWAYS held with 202 approval_pending + Gjelder target.
    key_hdr = agent_header(client, cid, scopes=("read", "write", "post"))
    held = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}/send",
        json={},
        headers=key_hdr,
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]

    approvals_list = client.get(f"/api/v1/companies/{cid}/godkjenninger")
    assert approvals_list.status_code == 200
    card = next(item for item in approvals_list.json() if item["id"] == approval_id)
    assert any("Kari Nordmann" in line for line in card["target"])
    assert card["sends_out"] is True

    # Approving executes the live NAV send.
    monkeypatch.setattr(
        sykepenger,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(201, json={"innsendingId": SEND_UUID_SYK})
            )
        ),
    )
    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": []},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "done"
    assert approved.json()["result_status"] == 200

    # Second company in another account gets 404 on every NAV route for cid's draft.
    other_client = TestClient(client.app, base_url=str(client.base_url))
    other_session = register(other_client, "other-nav@example.no")
    other_org = int(other_session["memberships"][0]["organization_id"])
    other_company = create_company(other_client, other_org, orgnr=OTHER_COMPANY, name="Annet AS")
    other_cid = int(other_company["id"])

    for suffix in ("nav-inntekt", "send", "oppdater-status"):
        cross = write(
            other_client,
            "POST",
            f"/api/v1/companies/{other_cid}/fravaer/inntektsmelding/{draft_id}/{suffix}",
            json={},
        )
        assert cross.status_code == 404, f"{suffix}: {cross.text}"
