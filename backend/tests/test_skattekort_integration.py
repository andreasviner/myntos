"""Contract and regression tests for Skatteetaten Skattekort til arbeidsgiver (OpenAPI 3.0.1)."""

from __future__ import annotations

import json
import logging
from decimal import Decimal

import httpx
import pytest

from myntos.core.config import Settings
from myntos.domain.lonn.skattetrekk import SkattekortType
from myntos.integrations.skatteetaten import skattekort as ske_skattekort

FNR_1 = "13830197340"
FNR_2 = "42059199203"
FNR_3 = "24880199664"
FNR_4 = "10829996974"
FNR_5 = "55049199111"
ORGNR = "938193045"


def test_base_url_uses_forskudd_path_and_avoids_doubling() -> None:
    prod_cfg = Settings(skatteetaten_api_base_url="https://api.skatteetaten.no")
    assert ske_skattekort.base_url(prod_cfg) == "https://api.skatteetaten.no/api/forskudd"

    test_cfg = Settings(skatteetaten_api_base_url="https://api-test.sits.no/")
    assert ske_skattekort.base_url(test_cfg) == "https://api-test.sits.no/api/forskudd"

    already_cfg = Settings(skatteetaten_api_base_url="https://api.skatteetaten.no/api/forskudd/")
    assert ske_skattekort.base_url(already_cfg) == "https://api.skatteetaten.no/api/forskudd"

    override_cfg = Settings(
        skatteetaten_api_base_url="https://api.skatteetaten.no",
        skatteetaten_skattekort_api_base_url="https://custom.test/api/forskudd/",
    )
    assert ske_skattekort.base_url(override_cfg) == "https://custom.test/api/forskudd"


@pytest.mark.anyio
async def test_fetch_skattekort_parses_all_openapi_3_0_1_variants_and_polls_204(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(skatteetaten_api_base_url="https://api-test.sits.no")
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(ske_skattekort, "_sleep", fake_sleep)

    poll_count = 0
    captured_order: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal poll_count
        if request.method == "POST" and request.url.path == "/api/forskudd/bestillSkattekort":
            captured_order["idempotensid"] = request.url.params.get("idempotensid")
            captured_order["body"] = json.loads(request.content)
            return httpx.Response(200, json={"bestillingsreferanse": "BR77001"})
        if (
            request.method == "GET"
            and request.url.path == "/api/forskudd/skattekortTilArbeidsgiver/svar/BR77001"
        ):
            poll_count += 1
            if poll_count <= 2:
                return httpx.Response(204)
            return httpx.Response(
                200,
                json={
                    "arbeidsgiver": [
                        {
                            "arbeidsgiveridentifikator": {"organisasjonsnummer": ORGNR},
                            "arbeidstaker": [
                                {
                                    "arbeidstakeridentifikator": FNR_1,
                                    "resultatForSkattekort": "skattekortopplysningerOK",
                                    "inntektsaar": "2026",
                                    "skattekort": {
                                        "utstedtDato": "2026-01-03",
                                        "skattekortidentifikator": "543210",
                                        "forskuddstrekk": [
                                            {
                                                "trekkode": "LOENN_FRA_HOVEDARBEIDSGIVER",
                                                "frikort": {"frikortbeloep": 100000},
                                            },
                                        ],
                                    },
                                },
                                {
                                    "arbeidstakeridentifikator": FNR_2,
                                    "resultatForSkattekort": "skattekortopplysningerOK",
                                    "inntektsaar": 2026,
                                    "skattekort": {
                                        "utstedtDato": "2025-12-07",
                                        "skattekortidentifikator": 10771,
                                        "forskuddstrekk": [
                                            {
                                                "trekkode": "loennFraHovedarbeidsgiver",
                                                "trekktabell": {
                                                    "tabellnummer": "8010",
                                                    "prosentsats": 41,
                                                    "antallMaanederForTrekk": 10.5,
                                                },
                                            },
                                            {
                                                "trekkode": "loennFraBiarbeidsgiver",
                                                "trekkprosent": {"prosentsats": 34},
                                            },
                                        ],
                                    },
                                },
                                {
                                    "arbeidstakeridentifikator": FNR_3,
                                    "resultatForSkattekort": "skattekortopplysningerOK",
                                    "inntektsaar": 2026,
                                    "tilleggsopplysning": ["kildeskattPaaLoenn"],
                                    "skattekort": {
                                        "utstedtDato": "2026-01-24",
                                        "skattekortidentifikator": 10799,
                                        "forskuddstrekk": [
                                            {
                                                "trekkode": "loennFraHovedarbeidsgiver",
                                                "trekkprosent": {
                                                    "prosentsats": 25,
                                                    "antallMaanederForTrekk": 12,
                                                },
                                            }
                                        ],
                                    },
                                },
                                {
                                    "arbeidstakeridentifikator": FNR_4,
                                    "resultatForSkattekort": "ikkeSkattekort",
                                    "inntektsaar": "2026",
                                },
                                {
                                    "arbeidstakeridentifikator": FNR_5,
                                    "resultatForSkattekort": "ikkeTrekkplikt",
                                    "inntektsaar": 2026,
                                },
                            ],
                        }
                    ]
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        ske_skattekort,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    # Mark FNR_2 as secondary employer (biarbeidsgiver) to verify trekkode selection.
    cards = await ske_skattekort.fetch_skattekort_for_employees(
        "tok",
        orgnr=ORGNR,
        year=2026,
        fnrs=[FNR_1, FNR_2, FNR_3, FNR_4, FNR_5],
        contact_email="lonn@firma.no",
        primary_by_fnr={FNR_2: False},
        settings=cfg,
    )

    assert len(sleeps) == 2
    assert all(s >= 2.0 for s in sleeps)
    assert captured_order["idempotensid"]
    body = captured_order["body"]
    assert isinstance(body, dict)
    assert body["bestillingstype"] == "HENT_ALLE_OPPGITTE"
    assert body["kontaktinformasjon"] == {"epostadresse": "lonn@firma.no"}
    assert body["varslingstype"] == "VARSEL_VED_FOERSTE_ENDRING"

    by_fnr = {c.fnr: c for c in cards}
    assert by_fnr[FNR_1].skattekort_type is SkattekortType.FRIKORT
    assert by_fnr[FNR_1].frikort_belop == Decimal("100000")
    assert by_fnr[FNR_1].identifikator == "543210"
    assert by_fnr[FNR_1].year == 2026

    # Biarbeidsgiver gets trekkprosent 34% instead of hovedarbeidsgiver's trekktabell 8010.
    assert by_fnr[FNR_2].skattekort_type is SkattekortType.PROSENTKORT
    assert by_fnr[FNR_2].prosent == Decimal("34")
    assert by_fnr[FNR_2].tabellnummer is None

    assert by_fnr[FNR_3].skattekort_type is SkattekortType.KILDESKATT
    assert by_fnr[FNR_3].prosent == Decimal("25")

    assert by_fnr[FNR_4].skattekort_type is SkattekortType.MANGLER
    assert by_fnr[FNR_4].resultat == "ikkeSkattekort"

    assert by_fnr[FNR_5].skattekort_type is SkattekortType.PROSENTKORT
    assert by_fnr[FNR_5].prosent == Decimal("0.00")
    assert by_fnr[FNR_5].resultat == "ikkeTrekkplikt"


@pytest.mark.anyio
async def test_order_uses_safe_fallback_email_and_logs_zero_pii_on_for_001(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    cfg = Settings(skatteetaten_api_base_url="https://api.skatteetaten.no")
    seen_body: dict[str, object] = {}

    corr_id = "13a865f5-28f9-47db-9abd-ab78977c79fe"

    def handler(request: httpx.Request) -> httpx.Response:
        seen_body.update(json.loads(request.content))
        return httpx.Response(
            400,
            headers={"X-Correlation-Id": corr_id},
            json={
                "feilkode": "FOR_001",
                "beskrivelse": "Request payload validerer ikke",
                "feilmelding": f"Invalid payload for {FNR_1}",
                "detaljer": {
                    "kontaktinformasjon.epostadresse": "Must be a valid email address",
                },
            },
        )

    monkeypatch.setattr(
        ske_skattekort,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    with (
        caplog.at_level(logging.WARNING, logger="myntos.integrations.skatteetaten.skattekort"),
        pytest.raises(ske_skattekort.SkatteetatenSkattekortError) as exc_info,
    ):
        await ske_skattekort.order_skattekort(
            "tok",
            orgnr=ORGNR,
            year=2026,
            fnrs=[FNR_1],
            contact_email="not-an-email",
            settings=cfg,
        )

    # Fallback contact email + INGEN_VARSEL used when user email doesn't match Skatteetaten regex.
    assert seen_body["kontaktinformasjon"] == {"epostadresse": "kontakt@myntos.no"}
    assert seen_body["varslingstype"] == "INGEN_VARSEL"

    err = exc_info.value
    assert err.status_code == 400
    assert err.code == "FOR_001"
    assert err.correlation_id == corr_id
    assert err.detail_keys == ("kontaktinformasjon.epostadresse",)
    # Zero PII in either exception message or logs!
    assert FNR_1 not in err.message
    assert ORGNR not in err.message
    joined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "FOR_001" in joined_logs
    assert corr_id in joined_logs
    assert "kontaktinformasjon.epostadresse" in joined_logs
    assert "/bestillSkattekort" in joined_logs
    assert FNR_1 not in joined_logs
    assert ORGNR not in joined_logs


@pytest.mark.anyio
async def test_poll_timeout_and_ugyldig_inntektsaar(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = Settings(skatteetaten_api_base_url="https://api-test.sits.no")

    async def fake_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(ske_skattekort, "_sleep", fake_sleep)

    # 1. Persistent HTTP 204 -> 504 SKATTEKORT_TIMEOUT.
    monkeypatch.setattr(
        ske_skattekort,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(lambda _req: httpx.Response(204))),
    )
    with pytest.raises(ske_skattekort.SkatteetatenSkattekortError) as timeout_exc:
        await ske_skattekort.fetch_skattekort_batch(
            "tok", bestillingsreferanse="BR999", year=2026, settings=cfg
        )
    assert timeout_exc.value.status_code == 504
    assert timeout_exc.value.code == "SKATTEKORT_TIMEOUT"

    # 2. Top-level status UGYLDIG_INNTEKTSAAR -> status_code=422.
    monkeypatch.setattr(
        ske_skattekort,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(200, json={"status": "UGYLDIG_INNTEKTSAAR"})
            )
        ),
    )
    with pytest.raises(ske_skattekort.SkatteetatenSkattekortError) as year_exc:
        await ske_skattekort.fetch_skattekort_batch(
            "tok", bestillingsreferanse="BR999", year=2029, settings=cfg
        )
    assert year_exc.value.status_code == 422
    assert year_exc.value.code == "UGYLDIG_INNTEKTSAAR"


@pytest.mark.anyio
async def test_chunks_orders_over_1000_fnrs(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = Settings(skatteetaten_api_base_url="https://api-test.sits.no")
    order_sizes: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            body = json.loads(request.content)
            fnrs = body["forespoerselOmSkattekortTilArbeidsgiver"]["arbeidsgiver"][0][
                "arbeidstakeridentifikator"
            ]
            order_sizes.append(len(fnrs))
            return httpx.Response(200, json={"bestillingsreferanse": f"BR{len(order_sizes)}"})
        return httpx.Response(200, json={"arbeidsgiver": []})

    monkeypatch.setattr(
        ske_skattekort,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    fnrs = [f"{10000000000 + i}" for i in range(1005)]
    await ske_skattekort.fetch_skattekort_for_employees(
        "tok", orgnr=ORGNR, year=2026, fnrs=fnrs, settings=cfg
    )
    assert order_sizes == [1000, 5]
