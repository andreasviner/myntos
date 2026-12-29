"""Regression tests for be-fravaer-nav-hr audit pass 1."""

from __future__ import annotations

import gzip
import logging
import uuid
from collections.abc import Awaitable, Callable, Iterator
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import Settings, get_settings
from myntos.domain.fravaer import nav_sync
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.fravaer.errors import InvalidAbsenceDataError, NavInntektsmeldingStateError
from myntos.domain.fravaer.models import InntektsmeldingDraft, InntektsmeldingStatus
from myntos.domain.fravaer.service._common import (
    build_sick_leave_milestones,
    count_nav_weekdays,
    count_norwegian_workdays,
)
from myntos.domain.hr import service as hr_service
from myntos.domain.hr.errors import InvalidHrDataError
from myntos.domain.ledger.models import Company
from myntos.domain.vaktplan import capacity as vp_cap
from myntos.domain.vaktplan import service as vp_svc
from myntos.domain.vaktplan.errors import InvalidVaktplanDataError
from myntos.integrations.nav import _common as nav_common
from myntos.integrations.nav import errors as nav_errors
from myntos.integrations.nav import foreldrepenger as nav_fp
from myntos.integrations.nav import sif as nav_sif
from myntos.integrations.nav import sykepenger as nav_syk
from myntos.integrations.nav.errors import NavLpsError
from tests.conftest import insert_system_user, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_fravaer import FNR_YOUNG, _setup_employee
from tests.test_lonn import TENOR_FNR_1

SAMPLE_UUID = "11111111-2222-4333-8444-555555555555"
SEND_UUID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
ORGNR = "910000012"


def _session_factory(client: TestClient) -> Callable[[], AsyncSession]:
    return client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined,no-any-return]


def _run_with_session[T](client: TestClient, fn: Callable[[AsyncSession], Awaitable[T]]) -> T:
    factory = _session_factory(client)

    async def _runner() -> T:
        async with factory() as session:
            result = await fn(session)
            await session.commit()
            return result

    assert client.portal is not None
    return client.portal.call(_runner)


@pytest.fixture(autouse=True)
def _pii_key_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


# --- 1. NAV integration PII scrubbing, redirect safety, and input validation ---


@pytest.mark.anyio
async def test_nav_error_code_zero_pii_logging_and_truncation_boundary_fnr_scrubbing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Free-text error codes never reach logs; fnr straddling char 400 is scrubbed before slice."""
    caplog.set_level(logging.DEBUG, logger="myntos.integrations.nav")
    padding = "A" * 395
    boundary_msg = f"{padding}{FNR_YOUNG} ettertekst"
    pii_code = f"Ugyldig fnr {FNR_YOUNG} for Kari Nordmann"

    err_resp = httpx.Response(
        500,
        json={"error": pii_code, "feilmelding": boundary_msg},
    )
    with pytest.raises(NavLpsError) as exc_info:
        nav_errors.raise_for_nav_error(
            err_resp, api_name="sykepenger", operation="submit", correlation_id="corr-1"
        )

    assert FNR_YOUNG not in exc_info.value.message
    assert FNR_YOUNG[:6] not in exc_info.value.message
    assert FNR_YOUNG not in (exc_info.value.code or "")
    logs = "\n".join(r.getMessage() for r in caplog.records)
    assert FNR_YOUNG not in logs
    assert "Kari Nordmann" not in logs
    assert "feilkode=redacted" in logs

    # Machine-token error codes remain logged cleanly.
    caplog.clear()
    tok_resp = httpx.Response(400, json={"feilkode": "UGYLDIG_AGP", "feilmelding": "Feil"})
    with pytest.raises(NavLpsError):
        nav_errors.raise_for_nav_error(
            tok_resp, api_name="sykepenger", operation="submit", correlation_id="corr-2"
        )
    assert "feilkode=UGYLDIG_AGP" in "\n".join(r.getMessage() for r in caplog.records)

    # All three NAV clients scrub fnr straddling char 400 in 200 status/submit responses too.
    def _fp_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "inntektsmeldingId": SEND_UUID,
                "status": "AVVIST",
                "feilkode": f"ERR_{FNR_YOUNG}",
                "feilmelding": boundary_msg,
            },
        )

    def _syk_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "innsendingId": SEND_UUID,
                "status": "FEILET",
                "valideringsfeil": {
                    "feilkode": f"ERR_{FNR_YOUNG}",
                    "feilmelding": boundary_msg,
                },
            },
        )

    monkeypatch.setattr(
        nav_fp, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_fp_handler))
    )
    monkeypatch.setattr(
        nav_sif, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_fp_handler))
    )
    monkeypatch.setattr(
        nav_syk, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_syk_handler))
    )

    for status_obj in (
        await nav_fp.get_inntektsmelding("t", inntektsmelding_id=SEND_UUID),
        await nav_fp.submit_inntektsmelding("t", payload={}),
        await nav_sif.get_inntektsmelding("t", inntektsmelding_id=SEND_UUID),
        await nav_sif.submit_inntektsmelding("t", payload={}),
        await nav_syk.get_inntektsmelding("t", innsending_id=SEND_UUID),
    ):
        assert FNR_YOUNG not in (status_obj.feilmelding or "")
        assert FNR_YOUNG[:6] not in (status_obj.feilmelding or "")
        assert FNR_YOUNG not in (status_obj.feilkode or "")


@pytest.mark.anyio
async def test_nav_bounded_requests_refuse_redirects_and_pdf_gzip_bomb(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """NAV HTTP helpers block redirects even on permissive clients and stop PDF gzip bombs."""
    seen_hosts: list[str] = []

    def _redir_handler(req: httpx.Request) -> httpx.Response:
        seen_hosts.append(req.url.host)
        return httpx.Response(302, headers={"Location": "https://evil.example/steal-token"})

    permissive_client = lambda: httpx.AsyncClient(  # noqa: E731
        transport=httpx.MockTransport(_redir_handler),
        follow_redirects=True,
    )

    with pytest.raises(NavLpsError) as post_err:
        await nav_common._post_nav_json(
            client_factory=permissive_client,
            url="https://sykepenger-api.ekstern.dev.nav.no/v1/test",
            token="secret-mp-jwt",
            body={},
            api_name="sykepenger",
            operation="post",
            network_error_message="net",
            log=nav_syk.logger,
        )
    assert post_err.value.status_code == 302

    with pytest.raises(NavLpsError) as get_err:
        await nav_common._get_nav_json(
            client_factory=permissive_client,
            url="https://sykepenger-api.ekstern.dev.nav.no/v1/test",
            token="secret-mp-jwt",
            api_name="sykepenger",
            operation="get",
            network_error_message="net",
            log=nav_syk.logger,
        )
    assert get_err.value.status_code == 302

    monkeypatch.setattr(nav_syk, "_client", permissive_client)
    with pytest.raises(NavLpsError) as pdf_err:
        await nav_syk.fetch_sykmelding_pdf("secret-mp-jwt", sykmelding_id=SAMPLE_UUID)
    assert pdf_err.value.status_code == 302
    assert "evil.example" not in seen_hosts

    # Gzip-compressed PDF expanding beyond 10 MB is rejected with 10 MB error.
    bomb_raw = b"%PDF-1.7\n" + (b"\x00" * (nav_syk.MAX_SYKMELDING_PDF_BYTES + 4096))
    bomb_gz = gzip.compress(bomb_raw)
    assert len(bomb_gz) < 200_000

    monkeypatch.setattr(
        nav_syk,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    content=bomb_gz,
                    headers={"Content-Encoding": "gzip", "Content-Type": "application/pdf"},
                )
            )
        ),
    )
    with pytest.raises(NavLpsError, match="10 MB"):
        await nav_syk.fetch_sykmelding_pdf("secret-mp-jwt", sykmelding_id=SAMPLE_UUID)


@pytest.mark.anyio
async def test_nav_inverted_periods_non_ascii_digits_and_malformed_aarsaker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inverted upstream periods, Unicode numerals, and missing aarsak keys never cause 500s."""
    arabic_fnr = "١٢٣٤٥٦٧٨٩٠١"  # 11 Arabic-Indic digits (not ASCII)
    assert nav_errors.extract_int("١٢٣") is None
    assert nav_errors.extract_int("123") == 123

    def _syk_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "sykmeldingId": SAMPLE_UUID,
                    "orgnr": ORGNR,
                    "loepenr": "١٢",
                    "fnr": arabic_fnr,
                    "sykmeldingsperioder": [
                        {"fom": "2026-04-20", "tom": "2026-04-10"},  # inverted -> dropped
                    ],
                    "fom": "2026-04-20",
                    "tom": "2026-04-10",  # inverted fallback -> whole record dropped
                },
                {
                    "sykmeldingId": SEND_UUID,
                    "orgnr": ORGNR,
                    "fnr": arabic_fnr,
                    "sykmeldingsperioder": [
                        {"fom": "2026-04-20", "tom": "2026-04-10"},  # inverted -> dropped
                        {"fom": "2026-04-01", "tom": "2026-04-05", "grad": 100},
                    ],
                },
            ],
        )

    monkeypatch.setattr(
        nav_syk, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_syk_handler))
    )
    syks = await nav_syk.fetch_sykmeldinger("t", orgnr=ORGNR)
    assert len(syks) == 1
    assert syks[0].sykmelding_id == SEND_UUID
    assert syks[0].start_date == date(2026, 4, 1)
    assert syks[0].end_date == date(2026, 4, 5)
    assert syks[0].fnr is None

    def _sif_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/forespoersel/forespoersler":
            return httpx.Response(
                200,
                json=[
                    {
                        "forespoerselId": SAMPLE_UUID,
                        "orgnr": ORGNR,
                        "soekerFnr": arabic_fnr,
                        "etterspurtePerioder": [
                            {"fom": "2026-06-10", "tom": "2026-06-01"},
                            {"fom": "2026-06-01", "tom": "2026-06-05"},
                        ],
                    }
                ],
            )
        return httpx.Response(200, json=f"  {SEND_UUID}\r\n ")

    monkeypatch.setattr(
        nav_sif, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(_sif_handler))
    )
    sif_items = await nav_sif.fetch_forespoersler("t", orgnr=ORGNR)
    assert len(sif_items) == 1
    assert sif_items[0].soeker_fnr is None
    assert sif_items[0].etterspurte_perioder == ({"fom": "2026-06-01", "tom": "2026-06-05"},)
    sent_sif = await nav_sif.submit_inntektsmelding("t", payload={})
    assert sent_sif.inntektsmelding_id == SEND_UUID

    # Malformed endring_aarsaker entries lacking 'aarsak' are skipped safely.
    bad_aarsaker: list[dict[str, Any]] = [{}, {"aarsak": "   "}, {"aarsak": "FERIE"}]
    syk_pl = nav_syk.build_inntektsmelding_payload(
        nav_referanse_id=SAMPLE_UUID,
        sykmeldt_fnr=FNR_YOUNG,
        aarsak_innsending="Ny",
        arbeidsgiver_tlf="40000000",
        kontaktinformasjon="Ola",
        employer_period_start=None,
        employer_period_end=None,
        monthly_income=Decimal("50000.00"),
        inntektsdato=date(2026, 4, 1),
        endring_aarsaker=bad_aarsaker,
    )
    assert syk_pl["inntekt"]["endringAarsaker"] == [{"aarsak": "FERIE"}]

    fp_pl = nav_fp.build_inntektsmelding_payload(
        forespoersel_id=SAMPLE_UUID,
        soeker_fnr=FNR_YOUNG,
        startdato=date(2026, 4, 1),
        ytelse="foreldrepenger",
        monthly_income=Decimal("50000.00"),
        contact_name="Ola",
        contact_phone="40000000",
        endring_aarsaker=bad_aarsaker,
    )
    assert fp_pl["inntekt"]["endringAarsaker"] == [{"aarsak": "FERIE"}]

    omsorg_pl = nav_sif.build_omsorgspenger_refusjon_payload(
        soeker_fnr=FNR_YOUNG,
        orgnr=ORGNR,
        startdato=date(2026, 4, 1),
        refund_amount_monthly=Decimal("50000.00"),
        contact_name="Ola",
        contact_phone="40000000",
        har_utbetalt_pliktige_dager=True,
        fravaer_hele_dagen_perioder=[{"fom": "2026-04-01", "tom": "2026-04-02"}],
        endring_aarsaker=bad_aarsaker,
    )
    assert omsorg_pl["refusjon"]["endringAarsaker"] == [{"aarsak": "FERIE"}]


# --- 2. Post-I/O re-lock guards and negative NAV A-inntekt clamping ---


def test_nav_post_io_relock_guards_and_negative_ainntekt_clamping(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stale status polls & A-inntekt lookups cannot clobber concurrent writes; negative avg OK."""
    monkeypatch.setenv("MASKINPORTEN_CLIENT_ID", "test-mp-client")
    monkeypatch.setenv("MASKINPORTEN_JWK", '{"kty":"RSA","kid":"k1"}')
    get_settings.cache_clear()

    class _StubToken:
        async def get_access_token(self, *_args: Any, **_kwargs: Any) -> str:
            return "fake-token"

    monkeypatch.setattr(nav_sync, "get_token_provider", _StubToken)

    sess = register(client, "nav-relock@example.no")
    org_id = int(sess["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORGNR, name="Relock AS")
    cid = int(company["id"])
    insert_system_user(client, cid, external_ref="ext-relock")
    emp_id = _setup_employee(
        client, cid, full_name="Kari Relock", fnr=FNR_YOUNG, monthly_salary="50000.00"
    )

    draft_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
        json={
            "employee_id": emp_id,
            "ytelse": "sykepenger",
            "first_absence_day": f"{THIS_YEAR}-04-01",
            "nav_forespoersel_id": SAMPLE_UUID,
            "contact_phone": "40000000",
        },
    )
    assert draft_resp.status_code == 201, draft_resp.text
    draft_id = int(draft_resp.json()["id"])

    # 1. Negative NAV A-inntekt average does not violate DB CHECK (nav_ainntekt_avg >= 0).
    monkeypatch.setattr(
        nav_syk,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    json={
                        "inntektPerMaaned": {f"{THIS_YEAR}-01": -500.0, f"{THIS_YEAR}-02": 0.0},
                        "gjennomsnittAvMaaneder": -250.0,
                    },
                )
            )
        ),
    )
    neg_resp = write(
        client, "POST", f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}/nav-inntekt"
    )
    assert neg_resp.status_code == 200, neg_resp.text
    assert neg_resp.json()["gjennomsnitt_av_maaneder"] == "-250.00"
    stored_draft = client.get(f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{draft_id}").json()
    assert stored_draft["nav_ainntekt_avg"] == "0.00"

    # 2. Stale status poll must not overwrite a concurrent Endring that cleared nav_innsending_id.
    async def _prep_sent(db: AsyncSession) -> None:
        await db.execute(
            update(InntektsmeldingDraft)
            .where(InntektsmeldingDraft.id == draft_id)
            .values(
                status=InntektsmeldingStatus.SENDT_NAV.value,
                nav_innsending_id=SEND_UUID,
                nav_status="MOTTATT",
            )
        )

    _run_with_session(client, _prep_sent)

    async def _simulate_stale_poll(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None

        async def _racing_get_im(
            *_args: Any, **_kwargs: Any
        ) -> nav_syk.SykepengerInntektsmeldingStatus:
            # Another request starts an Endring while NAV HTTP is in flight.
            await db.execute(
                update(InntektsmeldingDraft)
                .where(InntektsmeldingDraft.id == draft_id)
                .values(nav_innsending_id=None, nav_status="SENDER")
            )
            await db.commit()
            return nav_syk.SykepengerInntektsmeldingStatus(
                innsending_id=SEND_UUID, status="GODKJENT"
            )

        monkeypatch.setattr(nav_syk, "get_inntektsmelding", _racing_get_im)
        with pytest.raises(NavInntektsmeldingStateError, match="endret eller sendt på nytt"):
            await nav_sync.refresh_nav_inntektsmelding_status(
                db,
                co,
                draft_id,
                settings=Settings(maskinporten_client_id="c", maskinporten_jwk="{}"),
            )
        refreshed = await fravaer_service.get_inntektsmelding_draft(
            db, co, draft_id, populate_existing=True
        )
        assert refreshed.nav_status == "SENDER"
        assert refreshed.nav_innsending_id is None

    _run_with_session(client, _simulate_stale_poll)

    # 3. Stale A-inntekt lookup must not overwrite a concurrently re-linked draft.
    async def _simulate_stale_ainntekt(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        await db.execute(
            update(InntektsmeldingDraft)
            .where(InntektsmeldingDraft.id == draft_id)
            .values(
                status=InntektsmeldingStatus.UTKAST.value,
                nav_innsending_id=None,
                nav_status=None,
                nav_forespoersel_id=SAMPLE_UUID,
                nav_ainntekt_avg=Decimal("10000.00"),
            )
        )
        await db.commit()

        other_ref = str(uuid.uuid4())

        async def _racing_fetch_inntekt(
            *_args: Any, **_kwargs: Any
        ) -> nav_errors.NavAinntektResponse:
            await db.execute(
                update(InntektsmeldingDraft)
                .where(InntektsmeldingDraft.id == draft_id)
                .values(nav_forespoersel_id=other_ref)
            )
            await db.commit()
            return nav_errors.NavAinntektResponse(
                inntekt_per_maaned={f"{THIS_YEAR}-01": Decimal("99999.00")},
                gjennomsnitt_av_maaneder=Decimal("99999.00"),
            )

        monkeypatch.setattr(nav_syk, "fetch_inntekt", _racing_fetch_inntekt)
        with pytest.raises(NavInntektsmeldingStateError, match="endret mens A-inntekt"):
            await nav_sync.fetch_nav_ainntekt_for_draft(
                db,
                co,
                draft_id,
                settings=Settings(maskinporten_client_id="c", maskinporten_jwk="{}"),
            )
        refreshed = await fravaer_service.get_inntektsmelding_draft(
            db, co, draft_id, populate_existing=True
        )
        assert refreshed.nav_forespoersel_id == other_ref
        assert refreshed.nav_ainntekt_avg == Decimal("10000.00")

    _run_with_session(client, _simulate_stale_ainntekt)


# --- 3. Fravær DoS date bounds, Decimal safety, half-AGP, XML missing orgnr ---


def test_fravaer_date_bounds_decimal_safety_and_xml_missing_orgnr(
    client: TestClient,
) -> None:
    """Fravær rejects DoS spans, extreme years, non-finite Decimals, half-AGP, missing orgnr."""
    # O(1) count_nav_weekdays matches brute-force counting across cross-year spans.
    s_d, e_d = date(2025, 12, 20), date(2026, 2, 15)
    expected_wd = sum(
        1 for i in range((e_d - s_d).days + 1) if (s_d + timedelta(days=i)).weekday() < 5
    )
    assert count_nav_weekdays(s_d, e_d) == Decimal(expected_wd)

    with pytest.raises(InvalidAbsenceDataError):
        count_norwegian_workdays(date(1, 1, 1), date(9999, 12, 31))
    with pytest.raises(InvalidAbsenceDataError):
        build_sick_leave_milestones(date(9999, 12, 30), date(2026, 4, 1))

    sess = register(client, "fravaer-audit@example.no")
    org_id = int(sess["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORGNR, name="Fravær Audit AS")
    cid = int(company["id"])
    emp_id = _setup_employee(
        client, cid, full_name="Per Fravær", fnr=FNR_YOUNG, monthly_salary="45000.00"
    )

    # Multi-century / >3-year absence spans rejected cleanly with 422 (no CPU hang or DB overflow).
    for start_s, end_s in (("0001-01-01", "9999-12-31"), ("2020-01-01", "2025-12-31")):
        r = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/fravaer/registreringer",
            json={
                "employee_id": emp_id,
                "kind": "ferie",
                "start_date": start_s,
                "end_date": end_s,
            },
        )
        assert r.status_code == 422, r.text
        assert r.json()["code"] == "invalid_absence_data"

    # Non-finite and extreme-exponent Decimals return 422 (never InvalidOperation 500).
    for bad_dec in ("NaN", "Infinity", "1e30"):
        r_deg = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/fravaer/registreringer",
            json={
                "employee_id": emp_id,
                "kind": "sykemelding",
                "start_date": f"{THIS_YEAR}-04-01",
                "end_date": f"{THIS_YEAR}-04-05",
                "degree_percent": bad_dec,
            },
        )
        assert r_deg.status_code == 422, r_deg.text
        r_wd = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/fravaer/registreringer",
            json={
                "employee_id": emp_id,
                "kind": "ferie",
                "start_date": f"{THIS_YEAR}-04-01",
                "end_date": f"{THIS_YEAR}-04-05",
                "workdays": bad_dec,
            },
        )
        assert r_wd.status_code == 422, r_wd.text

    # Half-specified AGP rejected on draft create.
    r_half = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
        json={
            "employee_id": emp_id,
            "ytelse": "sykepenger",
            "first_absence_day": f"{THIS_YEAR}-04-01",
            "employer_period_start": f"{THIS_YEAR}-04-01",
        },
    )
    assert r_half.status_code == 422, r_half.text
    assert r_half.json()["code"] == "invalid_absence_data"

    # Non-finite Decimals and inverted dates in nested NAV schema items return 422 (not 500).
    r_nat_inf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
        json={
            "employee_id": emp_id,
            "ytelse": "sykepenger",
            "first_absence_day": f"{THIS_YEAR}-04-01",
            "naturalytelser": [
                {
                    "naturalytelse": "BIL",
                    "beloep_per_maaned": "Infinity",
                    "bortfaller_fra": f"{THIS_YEAR}-04-01",
                }
            ],
        },
    )
    assert r_nat_inf.status_code == 422, r_nat_inf.text

    r_inv_dates = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
        json={
            "employee_id": emp_id,
            "ytelse": "sykepenger",
            "first_absence_day": f"{THIS_YEAR}-04-01",
            "endring_aarsaker": [
                {
                    "aarsak": "FERIE",
                    "fom": f"{THIS_YEAR}-04-10",
                    "tom": f"{THIS_YEAR}-04-01",
                }
            ],
        },
    )
    assert r_inv_dates.status_code == 422, r_inv_dates.text

    # Create valid draft, then verify XML export returns 422 (not bare ValueError 500)
    # if the company has no orgnr / underenhet_orgnr.
    draft_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
        json={
            "employee_id": emp_id,
            "ytelse": "sykepenger",
            "first_absence_day": f"{THIS_YEAR}-04-01",
        },
    )
    assert draft_ok.status_code == 201, draft_ok.text
    did = int(draft_ok.json()["id"])

    async def _clear_orgnr(db: AsyncSession) -> None:
        await db.execute(update(Company).where(Company.id == cid).values(orgnr=None))

    _run_with_session(client, _clear_orgnr)
    r_xml = client.get(f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{did}/xml")
    assert r_xml.status_code == 422, r_xml.text
    assert r_xml.json()["code"] == "invalid_absence_data"

    async def _restore_orgnr(db: AsyncSession) -> None:
        await db.execute(update(Company).where(Company.id == cid).values(orgnr=ORGNR))

    _run_with_session(client, _restore_orgnr)

    # Non-finite override on draft PATCH returns 422.
    r_patch_inf = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{did}",
        json={"overridden_monthly_income": "1e30"},
    )
    assert r_patch_inf.status_code == 422, r_patch_inf.text

    # Approved long sick leave + NaN refund_amount on /nav-refusjon returns 422 (not 500).
    sick = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/registreringer",
        json={
            "employee_id": emp_id,
            "kind": "sykemelding",
            "start_date": f"{THIS_YEAR}-02-01",
            "end_date": f"{THIS_YEAR}-02-25",
        },
    )
    assert sick.status_code == 201, sick.text
    aid = int(sick.json()["id"])
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/fravaer/registreringer/{aid}/godkjenn"
        ).status_code
        == 200
    )
    r_ref_nan = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/registreringer/{aid}/nav-refusjon",
        json={"refund_amount": "NaN"},
    )
    assert r_ref_nan.status_code == 422, r_ref_nan.text


# --- 4. HR sub-cent weekly_hours, Decimal bounds, midlertidig end_date, extreme dates ---


def test_hr_validation_sub_cent_hours_decimals_midlertidig_and_extreme_dates(
    client: TestClient,
) -> None:
    """HR rejects sub-cent weekly_hours, non-finite Decimals, open midlertidig, extreme dates."""
    sess = register(client, "hr-audit@example.no")
    org_id = int(sess["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORGNR, name="HR Audit AS")
    cid = int(company["id"])
    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Anne HR", "fnr": TENOR_FNR_1},
    ).json()
    emp_id = int(emp["id"])

    # Sub-cent weekly_hours=0.001 previously quantized to 0.00 and triggered DB CHECK 500.
    r_sub = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/hr/kontrakter",
        json={
            "employee_id": emp_id,
            "contract_type": "fast",
            "title": "Utvikler",
            "start_date": f"{THIS_YEAR}-01-01",
            "workplace": "Oslo",
            "weekly_hours": "0.001",
        },
    )
    assert r_sub.status_code == 422, r_sub.text
    assert r_sub.json()["code"] == "invalid_hr_data"

    # midlertidig contract without end_date must be rejected (aml. § 14-6 / § 15-6).
    r_mid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/hr/kontrakter",
        json={
            "employee_id": emp_id,
            "contract_type": "midlertidig",
            "title": "Vikar",
            "start_date": f"{THIS_YEAR}-01-01",
            "workplace": "Oslo",
            "weekly_hours": "37.50",
        },
    )
    assert r_mid.status_code == 422, r_mid.text
    assert r_mid.json()["code"] == "invalid_hr_data"

    # Non-finite / huge-exponent Decimals on create + signed contract PATCH + equipment -> 422.
    for bad_dec in ("NaN", "Infinity", "1e30"):
        r_sal = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/hr/kontrakter",
            json={
                "employee_id": emp_id,
                "contract_type": "fast",
                "title": "Utvikler",
                "start_date": f"{THIS_YEAR}-01-01",
                "workplace": "Oslo",
                "weekly_hours": "37.50",
                "monthly_salary": bad_dec,
            },
        )
        assert r_sal.status_code == 422, r_sal.text
        r_eq = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/hr/utstyr",
            json={
                "employee_id": emp_id,
                "item_name": "Laptop",
                "handed_out_on": f"{THIS_YEAR}-01-01",
                "value_nok": bad_dec,
            },
        )
        assert r_eq.status_code == 422, r_eq.text

    # Signed contract PATCH with non-finite salary returns 422 (not InvalidOperation 500).
    con = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/hr/kontrakter",
        json={
            "employee_id": emp_id,
            "contract_type": "fast",
            "title": "Utvikler",
            "start_date": f"{THIS_YEAR}-01-01",
            "workplace": "Oslo",
            "weekly_hours": "37.50",
            "monthly_salary": "60000.00",
            "status": "signert",
        },
    )
    assert con.status_code == 201, con.text
    con_id = int(con.json()["id"])
    r_signed_nan = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/hr/kontrakter/{con_id}",
        json={"monthly_salary": "Infinity"},
    )
    assert r_signed_nan.status_code == 422, r_signed_nan.text

    # Extreme reference_date on checklist template returns 422 (not OverflowError 500).
    for extreme_d in ("0001-01-01", "9999-12-01"):
        r_tpl = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/hr/sjekkliste/mal",
            json={"employee_id": emp_id, "phase": "offboarding", "reference_date": extreme_d},
        )
        assert r_tpl.status_code == 422, r_tpl.text
        assert r_tpl.json()["code"] == "invalid_hr_data"

    # Dirty-session guard: failing update_certificate must not mutate row in memory.
    async def _check_no_dirty_mutation(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        cert = await hr_service.create_certificate(
            db,
            company=co,
            employee_id=emp_id,
            name="HMS-kurs",
            issued_date=date(2026, 5, 1),
            expires_at=date(2027, 5, 1),
        )
        with pytest.raises(InvalidHrDataError):
            await hr_service.update_certificate(
                db,
                company=co,
                certificate_id=cert.id,
                expires_at=date(2026, 4, 1),
            )
        assert cert.expires_at == date(2027, 5, 1)

    _run_with_session(client, _check_no_dirty_mutation)


# --- 5. Vaktplan Decimal overflow, update_shift break bypass, and extreme date bounds ---


def test_vaktplan_decimal_bounds_update_shift_break_and_date_overflow(
    client: TestClient,
) -> None:
    """Vaktplan rejects huge/non-finite Decimals, invalid break on PATCH, and extreme dates."""
    with pytest.raises(InvalidVaktplanDataError):
        vp_svc._check_hours(Decimal("1e30"), field="Timer", max_hours=Decimal("24.00"))
    with pytest.raises(InvalidVaktplanDataError):
        vp_svc._check_money(Decimal("1e30"), field="Kostnad")
    with pytest.raises(InvalidVaktplanDataError):
        vp_cap._check_allocation_hours(Decimal("1e30"))

    sess = register(client, "vaktplan-audit@example.no")
    org_id = int(sess["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORGNR, name="Vakt Audit AS")
    cid = int(company["id"])
    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Lars Vakt", "fnr": TENOR_FNR_1},
    ).json()
    emp_id = int(emp["id"])
    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"code": "VP-AUD", "name": "Audit Prosjekt"},
    ).json()
    proj_id = int(proj["id"])

    monday = date(THIS_YEAR, 3, 2)
    monday = monday - timedelta(days=monday.weekday())

    # Huge / infinite hourly_cost_estimate returns 422 (previously InvalidOperation 500).
    for bad_cost in ("Infinity", "1e30"):
        r_bad = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/vaktplan/vakter",
            json={
                "shift_date": monday.isoformat(),
                "start_time": "08:00",
                "end_time": "16:00",
                "role_label": "Dag",
                "hourly_cost_estimate": bad_cost,
            },
        )
        assert r_bad.status_code == 422, r_bad.text

    # Create valid shift, then verify PATCH cannot bypass break >= shift duration via planned_hours.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/vaktplan/vakter",
        json={
            "employee_id": emp_id,
            "shift_date": monday.isoformat(),
            "start_time": "08:00",
            "end_time": "16:00",
            "break_minutes": 30,
            "role_label": "Dag",
        },
    )
    assert created.status_code == 201, created.text
    shift_id = int(created.json()["id"])

    r_bad_break = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/vaktplan/vakter/{shift_id}",
        json={
            "start_time": "08:00",
            "end_time": "08:30",
            "break_minutes": 60,
            "planned_hours": "1.00",
        },
    )
    assert r_bad_break.status_code == 422, r_bad_break.text
    assert r_bad_break.json()["code"] == "invalid_vaktplan_data"

    # Extreme dates return 422 instead of OverflowError 500 across roster/capacity/publish/alloc.
    assert client.get(f"/api/v1/companies/{cid}/vaktplan/uke?uke=9999-12-31").status_code == 422
    assert (
        client.get(
            f"/api/v1/companies/{cid}/vaktplan/kapasitet?fra_uke=9999-12-27&uker=4"
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/vaktplan/publiser",
            json={"week_start": "9999-12-31"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/vaktplan/allokeringer",
            json={
                "employee_id": emp_id,
                "project_id": proj_id,
                "week_start": "9999-12-27",
                "allocated_hours": "10.00",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/vaktplan/vakter",
            json={
                "shift_date": "9999-12-31",
                "start_time": "08:00",
                "end_time": "16:00",
                "role_label": "Fremtid",
            },
        ).status_code
        == 422
    )
