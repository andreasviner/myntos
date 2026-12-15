"""Unit tests for the three NAV LPS HTTP clients (Sykepenger, Foreldrepenger, K9 SIF).

Uses ``httpx.MockTransport`` injected through each client's ``_client()`` seam so
zero network traffic ever runs. Verifies:
- Production vs. test base URL resolution and explicit overrides.
- Raw Maskinporten Bearer auth + UUID4 ``X-Correlation-Id`` headers.
- Exact ``Decimal`` parsing for NAV A-inntekt responses (never float drift).
- Exact wire schemas for all 3 NAV APIs (including null-preserving sykepenger
  keys, ``UPPER_SNAKE`` vs. ``PascalCase`` naturalytelser, literal ``Æ`` in
  ``OPPLÆRINGSPENGER``, literal ``æ`` in ``fraværHeleDagenPerioder`` /
  ``fraværDelerAvDager``, and K9 bare JSON UUID string responses).
- Strict UUID validation and 10 MB cap on sykmelding PDFs.
- Zero PII (fnr / employee name) in logs and scrubbed error messages.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import date
from decimal import Decimal

import httpx
import pytest

from myntos.core.config import Settings
from myntos.integrations.nav import foreldrepenger, sif, sykepenger
from myntos.integrations.nav.errors import (
    NavAuthError,
    NavDuplicateError,
    NavLpsError,
    NavNotFoundError,
    NavValidationError,
    naturalytelse_to_pascal,
    naturalytelse_to_upper_snake,
)

FAKE_FNR = "12049020032"
FAKE_ORGNR = "910000012"
SAMPLE_UUID = "11111111-2222-4333-8444-555555555555"
INNSENDING_UUID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


def _mock_client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]


def test_base_url_resolution_prod_test_and_override() -> None:
    test_cfg = Settings(
        maskinporten_well_known_url="https://test.maskinporten.no/.well-known/oauth-authorization-server"
    )
    assert test_cfg.resolved_nav_sykepenger_base_url == "https://sykepenger-api.ekstern.dev.nav.no"
    assert (
        test_cfg.resolved_nav_foreldrepenger_base_url
        == "https://foreldrepenger-inntektsmelding-api.ekstern.dev.nav.no"
    )
    assert test_cfg.resolved_nav_sif_base_url == "https://k9-inntektsmelding-api.ekstern.dev.nav.no"

    prod_cfg = Settings(
        maskinporten_well_known_url="https://maskinporten.no/.well-known/oauth-authorization-server"
    )
    assert prod_cfg.resolved_nav_sykepenger_base_url == "https://sykepenger-api.nav.no"
    assert (
        prod_cfg.resolved_nav_foreldrepenger_base_url
        == "https://foreldrepenger-inntektsmelding-api.nav.no"
    )
    assert prod_cfg.resolved_nav_sif_base_url == "https://k9-inntektsmelding-api.nav.no"

    override_cfg = Settings(
        nav_sykepenger_api_base_url="https://custom-syk.example.no/",
        nav_foreldrepenger_api_base_url="https://custom-fp.example.no/",
        nav_sif_api_base_url="https://custom-sif.example.no/",
    )
    assert override_cfg.resolved_nav_sykepenger_base_url == "https://custom-syk.example.no"
    assert override_cfg.resolved_nav_foreldrepenger_base_url == "https://custom-fp.example.no"
    assert override_cfg.resolved_nav_sif_base_url == "https://custom-sif.example.no"


def test_naturalytelse_casing_roundtrip() -> None:
    assert naturalytelse_to_upper_snake("ElektroniskKommunikasjon") == "ELEKTRONISK_KOMMUNIKASJON"
    assert naturalytelse_to_pascal("ELEKTRONISK_KOMMUNIKASJON") == "ElektroniskKommunikasjon"
    assert naturalytelse_to_pascal("BIL") == "Bil"
    assert naturalytelse_to_upper_snake("FriTransport") == "FRI_TRANSPORT"


@pytest.mark.anyio
async def test_sykepenger_sykmeldinger_forespoersler_inntekt_submit_and_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        assert request.headers["authorization"] == "Bearer mp-jwt-token"
        # Every NAV call carries a valid UUID4 X-Correlation-Id header.
        uuid.UUID(request.headers["x-correlation-id"])

        path = request.url.path
        if path == "/v1/sykmeldinger":
            body = json.loads(request.content.decode("utf-8"))
            assert body["orgnr"] == FAKE_ORGNR
            assert body["fraLoepenr"] == 42
            return httpx.Response(
                200,
                json=[
                    {
                        "sykmeldingId": SAMPLE_UUID,
                        "loepenr": 43,
                        "orgnr": FAKE_ORGNR,
                        "sykmeldt": {"fnr": FAKE_FNR, "navn": "Kari Nordmann"},
                        "status": "SENDT",
                        "sendtTidspunkt": "2026-04-02T09:15:00Z",
                        "sykmeldingsperioder": [
                            {"fom": "2026-04-01", "tom": "2026-04-14", "gradert": {"grad": 50}},
                            {"fom": "2026-04-15", "tom": "2026-04-25", "grad": 100},
                        ],
                        "egenmeldingsperioder": [{"fom": "2026-03-30", "tom": "2026-03-31"}],
                        "meldingTilArbeidsgiver": "Trenger hjemmekontor",
                    }
                ],
            )
        if path == f"/v1/sykmelding/{SAMPLE_UUID}/pdf":
            assert request.headers["accept"] == "application/pdf"
            return httpx.Response(200, content=b"%PDF-1.7\nfake-sykmelding\n%%EOF")
        if path == "/v1/forespoersler":
            return httpx.Response(
                200,
                json=[
                    {
                        "navReferanseId": SAMPLE_UUID,
                        "loepenr": 12,
                        "orgnr": FAKE_ORGNR,
                        "fnr": FAKE_FNR,
                        "status": "AKTIV",
                        "type": "KOMPLETT",
                        "skjaeringstidspunkt": "2026-04-01",
                        "arbeidsgiverperioder": [{"fom": "2026-04-01", "tom": "2026-04-16"}],
                    }
                ],
            )
        if path == "/v1/inntekt":
            assert request.url.params["navReferanseId"] == SAMPLE_UUID
            assert request.url.params["inntektsdato"] == "2026-04-01"
            return httpx.Response(
                200,
                json={
                    "inntektPerMaaned": {
                        "2026-01": 52123.45,
                        "2026-02": 52123.45,
                        "2026-03": None,
                    },
                    "gjennomsnittAvMaaneder": 52123.45,
                },
            )
        if path == "/v1/inntektsmelding":
            body = json.loads(request.content.decode("utf-8"))
            # Every required top-level key must be present even when null.
            expected_keys = {
                "navReferanseId",
                "sykmeldtFnr",
                "aarsakInnsending",
                "arbeidsgiverTlf",
                "kontaktinformasjon",
                "avsender",
                "agp",
                "inntekt",
                "refusjon",
                "naturalytelser",
            }
            assert expected_keys <= set(body.keys())
            assert body["navReferanseId"] == SAMPLE_UUID
            assert body["sykmeldtFnr"] == FAKE_FNR
            assert body["agp"] is None
            assert body["refusjon"] is None
            assert body["naturalytelser"] == [
                {
                    "naturalytelse": "ELEKTRONISK_KOMMUNIKASJON",
                    "verdiBeloep": 366.0,
                    "sluttdato": "2026-04-01",
                }
            ]
            assert body["avsender"]["systemNavn"] == "Myntos"
            return httpx.Response(201, json={"innsendingId": INNSENDING_UUID})
        if path == f"/v1/inntektsmelding/{INNSENDING_UUID}":
            return httpx.Response(
                200,
                json={
                    "innsendingId": INNSENDING_UUID,
                    "status": "FEILET",
                    "valideringsfeil": {
                        "feilkode": "UGYLDIG_AGP",
                        "feilmelding": "Arbeidsgiverperioden stemmer ikke for 12049020032",
                    },
                },
            )
        raise AssertionError(f"Unexpected path {path}")

    monkeypatch.setattr(sykepenger, "_client", lambda: _mock_client(handler))

    syks = await sykepenger.fetch_sykmeldinger("mp-jwt-token", orgnr=FAKE_ORGNR, fra_loepenr=42)
    assert len(syks) == 1
    assert syks[0].sykmelding_id == SAMPLE_UUID
    assert syks[0].start_date == date(2026, 4, 1)
    assert syks[0].end_date == date(2026, 4, 25)
    assert syks[0].degree_percent == Decimal("100.00")
    assert syks[0].fnr == FAKE_FNR
    assert syks[0].followup_note == "Trenger hjemmekontor"

    pdf = await sykepenger.fetch_sykmelding_pdf("mp-jwt-token", sykmelding_id=SAMPLE_UUID)
    assert pdf.startswith(b"%PDF-")

    foresps = await sykepenger.fetch_forespoersler("mp-jwt-token", orgnr=FAKE_ORGNR)
    assert len(foresps) == 1
    assert foresps[0].nav_referanse_id == SAMPLE_UUID
    assert foresps[0].first_absence_day == date(2026, 4, 1)

    ainntekt = await sykepenger.fetch_inntekt(
        "mp-jwt-token", nav_referanse_id=SAMPLE_UUID, inntektsdato=date(2026, 4, 1)
    )
    assert ainntekt.gjennomsnitt_av_maaneder == Decimal("52123.45")
    assert isinstance(ainntekt.gjennomsnitt_av_maaneder, Decimal)
    assert ainntekt.inntekt_per_maaned["2026-01"] == Decimal("52123.45")
    assert ainntekt.inntekt_per_maaned["2026-03"] is None

    payload = sykepenger.build_inntektsmelding_payload(
        nav_referanse_id=SAMPLE_UUID,
        sykmeldt_fnr=FAKE_FNR,
        aarsak_innsending="Ny",
        arbeidsgiver_tlf="40000000",
        kontaktinformasjon="Ola Leder",
        employer_period_start=None,
        employer_period_end=None,
        monthly_income=Decimal("52500.00"),
        inntektsdato=date(2026, 4, 1),
        employer_requests_refund=False,
        refund_amount_monthly=None,
        naturalytelser=[
            {
                "naturalytelse": "ElektroniskKommunikasjon",
                "beloep_per_maaned": "366.00",
                "bortfaller_fra": "2026-04-01",
            }
        ],
    )
    submitted = await sykepenger.submit_inntektsmelding("mp-jwt-token", payload=payload)
    assert submitted.innsending_id == INNSENDING_UUID
    assert submitted.status == "MOTTATT"

    status_res = await sykepenger.get_inntektsmelding("mp-jwt-token", innsending_id=INNSENDING_UUID)
    assert status_res.status == "FEILET"
    assert status_res.feilkode == "UGYLDIG_AGP"
    # Defense-in-depth: 11-digit fnr scrubbed from NAV error message.
    assert FAKE_FNR not in (status_res.feilmelding or "")
    assert "***********" in (status_res.feilmelding or "")


@pytest.mark.anyio
async def test_sykmelding_pdf_uuid_validation_and_10mb_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(NavValidationError):
        await sykepenger.fetch_sykmelding_pdf("tok", sykmelding_id="../etc/passwd")

    oversized = b"%PDF-1.7\n" + (b"x" * (sykepenger.MAX_SYKMELDING_PDF_BYTES + 10))
    monkeypatch.setattr(
        sykepenger,
        "_client",
        lambda: _mock_client(lambda _req: httpx.Response(200, content=oversized)),
    )
    with pytest.raises(NavLpsError, match="10 MB"):
        await sykepenger.fetch_sykmelding_pdf("tok", sykmelding_id=SAMPLE_UUID)


@pytest.mark.anyio
async def test_foreldrepenger_full_lifecycle(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/forespoersel/forespoersler":
            return httpx.Response(
                200,
                json=[
                    {
                        "forespoerselId": SAMPLE_UUID,
                        "loepenr": 5,
                        "orgnr": FAKE_ORGNR,
                        "soekerFnr": FAKE_FNR,
                        "status": "UNDER_BEHANDLING",
                        "ytelseType": "SVANGERSKAPSPENGER",
                        "startdato": "2026-05-01",
                    }
                ],
            )
        if path == f"/v1/inntekt/{SAMPLE_UUID}":
            return httpx.Response(
                200,
                json={
                    "inntektPerMaaned": {"2026-02": 60000.50, "2026-03": 60000.50},
                    "gjennomsnittAvMaaneder": 60000.50,
                },
            )
        if path == "/v1/inntektsmelding/send-inn":
            body = json.loads(request.content.decode("utf-8"))
            assert body["forespoerselId"] == SAMPLE_UUID
            assert body["soekerFnr"] == FAKE_FNR
            assert body["ytelse"] == "SVANGERSKAPSPENGER"
            assert body["kontaktinformasjon"] == {
                "arbeidsgiverNavn": "Ola Leder",
                "arbeidsgiverTlf": "40000000",
            }
            assert body["naturalytelser"] == [
                {
                    "naturalytelse": "Bil",
                    "beloepPerMaaned": 4500.0,
                    "bortfallerFra": "2026-05-01",
                    "bortfallerTil": "2026-08-01",
                }
            ]
            assert body["refusjon"] == {
                "beloepPerMaaned": 60000.5,
                "endringer": [{"beloepPerMaaned": 30000.0, "startdato": "2026-07-01"}],
            }
            return httpx.Response(
                200,
                json={"inntektsmeldingId": INNSENDING_UUID, "status": "GODKJENT"},
            )
        if path == f"/v1/inntektsmelding/hent/{INNSENDING_UUID}":
            return httpx.Response(
                200,
                json={"inntektsmeldingId": INNSENDING_UUID, "status": "GODKJENT"},
            )
        raise AssertionError(f"Unexpected path {path}")

    monkeypatch.setattr(foreldrepenger, "_client", lambda: _mock_client(handler))

    foresps = await foreldrepenger.fetch_forespoersler("tok", orgnr=FAKE_ORGNR)
    assert len(foresps) == 1
    assert foresps[0].ytelse == "svangerskapspenger"
    assert foresps[0].startdato == date(2026, 5, 1)

    ainntekt = await foreldrepenger.fetch_inntekt("tok", forespoersel_id=SAMPLE_UUID)
    assert ainntekt.gjennomsnitt_av_maaneder == Decimal("60000.50")

    payload = foreldrepenger.build_inntektsmelding_payload(
        forespoersel_id=SAMPLE_UUID,
        soeker_fnr=FAKE_FNR,
        startdato=date(2026, 5, 1),
        ytelse="svangerskapspenger",
        monthly_income=Decimal("60000.50"),
        contact_name="Ola Leder",
        contact_phone="40000000",
        employer_requests_refund=True,
        refund_amount_monthly=Decimal("60000.50"),
        refusjon_endringer=[{"beloep_per_maaned": "30000.00", "startdato": "2026-07-01"}],
        naturalytelser=[
            {
                "naturalytelse": "BIL",
                "beloep_per_maaned": "4500.00",
                "bortfaller_fra": "2026-05-01",
                "bortfaller_til": "2026-08-01",
            }
        ],
    )
    res = await foreldrepenger.submit_inntektsmelding("tok", payload=payload)
    assert res.inntektsmelding_id == INNSENDING_UUID
    assert res.status == "GODKJENT"

    st = await foreldrepenger.get_inntektsmelding("tok", inntektsmelding_id=INNSENDING_UUID)
    assert st.status == "GODKJENT"


@pytest.mark.anyio
async def test_sif_opplaeringspenger_bare_uuid_and_omsorgspenger_literal_ae(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/forespoersel/forespoersler":
            return httpx.Response(
                200,
                json=[
                    {
                        "forespoerselId": SAMPLE_UUID,
                        "loepenr": 99,
                        "orgnr": FAKE_ORGNR,
                        "soekerFnr": FAKE_FNR,
                        "status": "UNDER_BEHANDLING",
                        "ytelseType": "OPPLÆRINGSPENGER",
                        "etterspurtePerioder": [{"fom": "2026-06-01", "tom": "2026-06-05"}],
                    }
                ],
            )
        if path == "/v1/inntektsmelding/send-inn":
            raw_text = request.content.decode("utf-8")
            assert "OPPLÆRINGSPENGER" in raw_text
            # K9 returns a bare JSON UUID string.
            return httpx.Response(200, json=INNSENDING_UUID)
        if path == "/v1/inntektsmelding/refusjonskrav-omsorgspenger/send":
            raw_text = request.content.decode("utf-8")
            # Literal Norwegian 'æ' must be preserved on the wire.
            assert '"fraværHeleDagenPerioder"' in raw_text
            assert '"fraværDelerAvDager"' in raw_text
            body = json.loads(raw_text)
            assert body["orgnr"] == FAKE_ORGNR
            assert body["omsorgspengerInfo"]["harUtbetaltPliktigeDager"] is True
            assert body["omsorgspengerInfo"]["fraværHeleDagenPerioder"] == [
                {"fom": "2026-06-10", "tom": "2026-06-12"}
            ]
            assert body["omsorgspengerInfo"]["fraværDelerAvDager"] == [
                {"dato": "2026-06-15", "timer": 3.5}
            ]
            return httpx.Response(200, json=INNSENDING_UUID)
        raise AssertionError(f"Unexpected path {path}")

    monkeypatch.setattr(sif, "_client", lambda: _mock_client(handler))

    foresps = await sif.fetch_forespoersler("tok", orgnr=FAKE_ORGNR)
    assert len(foresps) == 1
    assert foresps[0].ytelse == "opplaeringspenger"
    assert foresps[0].ytelse_raw == "OPPLÆRINGSPENGER"
    assert foresps[0].startdato == date(2026, 6, 1)

    payload = sif.build_inntektsmelding_payload(
        forespoersel_id=SAMPLE_UUID,
        soeker_fnr=FAKE_FNR,
        startdato=date(2026, 6, 1),
        ytelse="opplaeringspenger",
        monthly_income=Decimal("48000.00"),
        contact_name="Ola Leder",
        contact_phone="40000000",
    )
    sent = await sif.submit_inntektsmelding("tok", payload=payload)
    assert sent.inntektsmelding_id == INNSENDING_UUID
    assert sent.status == "MOTTATT"

    omsorg_payload = sif.build_omsorgspenger_refusjon_payload(
        soeker_fnr=FAKE_FNR,
        orgnr=FAKE_ORGNR,
        startdato=date(2026, 6, 10),
        refund_amount_monthly=Decimal("48000.00"),
        contact_name="Ola Leder",
        contact_phone="40000000",
        har_utbetalt_pliktige_dager=True,
        fravaer_hele_dagen_perioder=[{"fom": "2026-06-10", "tom": "2026-06-12"}],
        fravaer_deler_av_dager=[{"dato": "2026-06-15", "timer": "3.50"}],
    )
    omsorg_res = await sif.submit_omsorgspenger_refusjon("tok", payload=omsorg_payload)
    assert omsorg_res.inntektsmelding_id == INNSENDING_UUID


@pytest.mark.anyio
async def test_nav_error_mapping_and_zero_pii_logging(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="myntos.integrations.nav")

    for status_code, expected_exc in (
        (400, NavValidationError),
        (401, NavAuthError),
        (403, NavAuthError),
        (404, NavNotFoundError),
        (409, NavDuplicateError),
        (500, NavLpsError),
    ):

        def _make_handler(code: int) -> object:
            def _h(_req: httpx.Request) -> httpx.Response:
                return httpx.Response(
                    code,
                    json={
                        "feilkode": f"ERR_{code}",
                        "feilmelding": f"Feil for Kari Nordmann ({FAKE_FNR})",
                    },
                )

            return _h

        monkeypatch.setattr(
            sykepenger, "_client", lambda c=status_code: _mock_client(_make_handler(c))
        )
        with pytest.raises(expected_exc) as exc_info:
            await sykepenger.submit_inntektsmelding(
                "tok",
                payload={"sykmeldtFnr": FAKE_FNR, "kontaktinformasjon": "Kari Nordmann"},
            )
        assert FAKE_FNR not in str(exc_info.value)

    # Zero PII in logs across every error level.
    full_log = "\n".join(record.getMessage() for record in caplog.records)
    assert FAKE_FNR not in full_log
    assert "Kari Nordmann" not in full_log
