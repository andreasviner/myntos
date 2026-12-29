"""Pass 1 security & correctness regression tests for ``be-skatteetaten``.

Covers:
1. ``_common.py`` re-exporting ``_http_safety.send_bounded_request`` and
   ``ResponseTooLargeError`` (enforcing ``follow_redirects=False`` even on a
   permissive client), rejecting 11-digit fødselsnumre in ``detail_keys``, and
   blocking trailing-newline log injection in ``safe_error_code`` and
   ``safe_correlation_id``.
2. ``frister.py`` and ``krav.py`` rejecting trailing newlines in ``orgnr``,
   normalizing ``aktivitetstype``, rejecting empty or spaced wrong-company
   ``partIdentifikator``, and validating date ranges in ``fetch_krav_og_betalinger``
   before sending any outbound HTTP call.
3. ``mva_lookup`` blocking cross-tenant ``orgnr`` bypasses via non-string JSON
   values (e.g. integer ``999999999`` or dict/bool), preventing 5,000-digit
   ``_parse_int`` crashes, handling UTF-8 BOM XML, and normalizing negated
   ``registreringsstatus`` variants like ``ikkeRegistrert``.
4. ``skattekort.py`` bounding Decimal exponents/lengths and 5,000-digit ints,
   validating/filtering fnrs before chunking multi-batch orders, normalizing
   blank ``tabellnummer`` to ``None``, and avoiding truthiness bugs on
   ``ikkeSkattekort``.
5. ``client.py`` sanitizing ``prepare_forhaandsfastsetting`` status/refusal
   codes, validating ``variant`` at runtime, handling UTF-8 BOM XML and 202/empty
   ``/resultat`` responses in async validation, and avoiding spurious ERROR logs
   when probing non-base64 fields before ``/resultat``.
6. ``aksjonaer.py`` failing closed (502) instead of silently truncating when
   ``fetch_all_prefill`` exceeds ``_MAX_PREFILL_PAGES``.
7. ``amelding`` enforcing ``_MAX_XML_DEPTH`` inside ``parse_xml_bytes`` with the
   accurate nesting error message, scrubbing PII/oversized metadata out of
   ``safe_raw`` (JSON/XML/PDF), handling multi-element foreign AGA XML blocks,
   and collecting direct top-level ``mottak["avvik"]``.
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Any, cast

import httpx
import pytest

from myntos.core.config import Settings
from myntos.domain.lonn.skattetrekk import SkattekortType
from myntos.integrations import _http_safety
from myntos.integrations.altinn.instances import AppInstanceClient
from myntos.integrations.skatteetaten import (
    _common,
    aksjonaer,
    amelding,
    frister,
    krav,
    mva_lookup,
    skattekort,
)
from myntos.integrations.skatteetaten import client as skatt_client
from myntos.integrations.skatteetaten.amelding import a03_parser, a07_parser, pdf_parser
from myntos.integrations.skatteetaten.mva_lookup import _common as mva_lookup_common
from myntos.integrations.skatteetaten.mva_lookup import melding as mva_lookup_melding

ORGNR = "910000012"
OTHER_ORGNR = "999999999"
SECRET_FNR = "08866995401"
PROD = Settings(skatteetaten_api_base_url="https://api.skatteetaten.no")


# --- 1. _common.py: unified send_bounded_request, fnr-free detail_keys, fullmatch ---


@pytest.mark.anyio
async def test_common_reexports_http_safety_and_disables_redirects() -> None:
    assert _common.send_bounded_request is _http_safety.send_bounded_request
    assert _common.ResponseTooLargeError is _http_safety.ResponseTooLargeError

    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://evil.example/steal-token"})

    # Even if a caller supplies follow_redirects=True, send_bounded_request must not follow it.
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=True
    ) as client:
        resp = await _common.send_bounded_request(
            client,
            "GET",
            "https://api.skatteetaten.no/v1/test",
            headers={"Authorization": "Bearer secret-token"},
            max_bytes=4096,
        )
    assert resp.status_code == 302
    assert seen_urls == ["https://api.skatteetaten.no/v1/test"]


def test_common_rejects_fnr_in_detail_keys_and_trailing_newlines() -> None:
    resp = httpx.Response(
        400,
        json={
            "kode": "FOR_001",
            "detaljer": {
                SECRET_FNR: "raw fnr key",
                f"arbeidstaker[{SECRET_FNR}].navn": "embedded fnr key",
                "kontaktinformasjon.epostadresse": "safe key",
            },
            "spesifisering": [
                {"kode": SECRET_FNR},
                {"kode": f"ERR-{SECRET_FNR}"},
                {"kode": "MAGNET_EDAG-108"},
            ],
        },
    )
    parsed = _common.parse_error_payload(resp, default_message="feil")
    assert parsed.detail_keys == ("kontaktinformasjon.epostadresse", "MAGNET_EDAG-108")
    assert SECRET_FNR not in str(parsed.detail_keys)

    # Trailing newline must NOT pass regex `$` matching (prevents log injection).
    assert _common.safe_error_code("KB-001\n") is None
    assert _common.safe_error_code("KB-001") == "KB-001"
    uuid_str = "13a865f5-28f9-47db-9abd-ab78977c79fe"
    assert _common.safe_correlation_id(f"{uuid_str}\n") is None
    assert _common.safe_correlation_id(uuid_str) == uuid_str


# --- 2. frister.py & krav.py: trailing newline orgnr, envelope orgnr, fail-fast period ---


@pytest.mark.anyio
async def test_frister_and_krav_reject_trailing_newline_orgnr_before_io(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={})

    make_cli = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))  # noqa: E731
    monkeypatch.setattr(frister, "_client", make_cli)
    monkeypatch.setattr(krav, "_client", make_cli)

    with pytest.raises(frister.SkatteetatenFristerError):
        await frister.fetch_forfalte("tok", orgnr=f"{ORGNR}\n", settings=PROD)

    with pytest.raises(krav.SkatteetatenKravError):
        await krav.fetch_aapne_krav("tok", orgnr=f"{ORGNR}\n", settings=PROD)

    # fetch_krav_og_betalinger must reject invalid periods BEFORE calling aapnekrav.
    with pytest.raises(ValueError, match="one year"):
        await krav.fetch_krav_og_betalinger(
            "tok",
            orgnr=ORGNR,
            from_date=date(2025, 1, 1),
            to_date=date(2026, 12, 31),
            settings=PROD,
        )
    assert calls == []


def test_frister_normalizes_aktivitetstype_and_krav_rejects_empty_or_spaced_wrong_party() -> None:
    parsed = frister.parse_frister_response(
        {
            "virksomhet": ORGNR,
            "kilder": [
                {
                    "kilde": "skatt",
                    "status": "OK",
                    "frister": [
                        {
                            "tittel": "Skattemelding",
                            "aktivitetstype": " Rapporteringskrav ",
                            "frist": "2026-05-31",
                        }
                    ],
                }
            ],
        },
        orgnr=ORGNR,
    )
    assert parsed.frister[0].aktivitetstype == "rapporteringskrav"

    for bad_party in ("", "   ", "999 999 999", f"{OTHER_ORGNR}\n"):
        with pytest.raises(krav.SkatteetatenKravError):
            krav.parse_aapne_krav({"partIdentifikator": bad_party, "skjermet": False}, orgnr=ORGNR)


# --- 3. mva_lookup: non-string orgnr bypass, 5000-digit int, BOM XML, ikkeRegistrert ---


def test_mva_lookup_rejects_non_string_mismatched_orgnr_and_5000_digit_int() -> None:
    # Integer or non-string orgnr for another company must NOT bypass verification.
    for bad_org in (int(OTHER_ORGNR), True, {"orgnr": OTHER_ORGNR}, [OTHER_ORGNR]):
        with pytest.raises(mva_lookup.SkatteetatenMvaLookupError) as exc_reg:
            mva_lookup.parse_register_response(
                ORGNR, {"organisasjonsnummer": bad_org, "registrertIMvaregisteret": True}
            )
        assert exc_reg.value.status_code == 502

        with pytest.raises(mva_lookup.SkatteetatenMvaLookupError) as exc_status:
            mva_lookup.parse_submission_status_response(
                ORGNR, 2026, {"organisasjonsnummer": bad_org, "terminer": []}
            )
        assert exc_status.value.status_code == 502

        with pytest.raises(mva_lookup.SkatteetatenMvaLookupError) as exc_meld:
            mva_lookup_melding._parse_filed_return_json(
                {
                    "skattepliktig": {"organisasjonsnummer": bad_org},
                    "fastsattMerverdiavgift": "100",
                },
                fallback_orgnr=ORGNR,
                fallback_year=2026,
                fallback_termin=1,
                fallback_period_type="toMaaneder",
                fallback_category="alminnelig",
            )
        assert exc_meld.value.status_code == 502

    # Matching integer orgnr succeeds cleanly.
    ok_reg = mva_lookup.parse_register_response(
        ORGNR, {"organisasjonsnummer": int(ORGNR), "registrertIMvaregisteret": True}
    )
    assert ok_reg.registered is True

    # 5,000-digit string never triggers Python int-str-digits ValueError crash.
    assert mva_lookup_common._parse_int("9" * 5000) is None

    # Negated registreringsstatus variants must not fall through to reg_date -> registered=True.
    for raw_status in ("ikkeRegistrert", "ikke registrert", "ikke-registrert", "notRegistered"):
        res = mva_lookup.parse_register_response(
            ORGNR,
            {
                "organisasjonsnummer": ORGNR,
                "registreringsstatus": raw_status,
                "registreringsdato": "2020-01-01",
            },
        )
        assert res.registered is False
        assert res.status == "ikke_registrert"


@pytest.mark.anyio
async def test_mva_lookup_melding_parses_utf8_bom_xml_without_xml_content_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    xml_body = (
        '\ufeff  <?xml version="1.0" encoding="UTF-8"?>'
        "<mvaMeldingDto>"
        f"<skattepliktig><organisasjonsnummer>{ORGNR}</organisasjonsnummer></skattepliktig>"
        "<meldingskategori>alminnelig</meldingskategori>"
        "<skattegrunnlagOgBeregnetSkatt>"
        "<skattleggingsperiode><aar>2026</aar>"
        "<periode><skattleggingsperiodeToMaaneder>januar-februar</skattleggingsperiodeToMaaneder></periode>"
        "</skattleggingsperiode>"
        "<fastsattMerverdiavgift>2500</fastsattMerverdiavgift>"
        "</skattegrunnlagOgBeregnetSkatt>"
        "</mvaMeldingDto>"
    ).encode()

    transport = httpx.MockTransport(
        lambda _req: httpx.Response(
            200, content=xml_body, headers={"Content-Type": "application/octet-stream"}
        )
    )
    monkeypatch.setattr(mva_lookup, "_client", lambda: httpx.AsyncClient(transport=transport))
    ret = await mva_lookup.fetch_filed_mva_melding(
        "tok", orgnr=ORGNR, year=2026, termin=1, period_type="toMaaneder", settings=PROD
    )
    assert ret is not None
    assert ret.orgnr == ORGNR
    assert ret.fastsatt_merverdiavgift == Decimal("2500.00")


# --- 4. skattekort.py: exponent/5000-digit guards, pre-chunk validation, blank tabell ---


def test_skattekort_bounds_decimals_and_5000_digit_int_and_normalizes_blank_tabell() -> None:
    assert skattekort._parse_decimal("1e100000") is None
    assert skattekort._parse_decimal("0e-999999999") is None
    assert skattekort._parse_decimal("1" * 100) is None
    assert skattekort._parse_decimal("34,5") == Decimal("34.5")
    assert skattekort._parse_int("9" * 5000) is None

    cards = skattekort._parse_cards(
        {
            "arbeidsgiver": [
                {
                    "arbeidsgiveridentifikator": {"organisasjonsnummer": ORGNR},
                    "arbeidstaker": [
                        {
                            "arbeidstakeridentifikator": SECRET_FNR,
                            "resultatForSkattekort": "skattekortopplysningerOK",
                            "ikkeSkattekort": "false",
                            "inntektsaar": "9" * 5000,
                            "skattekort": {
                                "forskuddstrekk": [
                                    {
                                        "trekkode": "loennFraHovedarbeidsgiver",
                                        "trekktabell": {
                                            "tabellnummer": "   ",
                                            "prosentsats": "1e500000",
                                        },
                                    }
                                ]
                            },
                        }
                    ],
                }
            ]
        },
        default_year=2026,
        orgnr=ORGNR,
    )
    assert len(cards) == 1
    assert cards[0].skattekort_type is SkattekortType.TABELLKORT
    assert cards[0].tabellnummer is None
    assert cards[0].prosent is None
    assert cards[0].year == 2026


@pytest.mark.anyio
async def test_skattekort_filters_invalid_fnrs_before_chunking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order_sizes: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            body = _common.parse_json_decimal(request.content)
            fnrs = body["forespoerselOmSkattekortTilArbeidsgiver"]["arbeidsgiver"][0][
                "arbeidstakeridentifikator"
            ]
            order_sizes.append(len(fnrs))
            return httpx.Response(200, json={"bestillingsreferanse": f"BR{len(order_sizes)}"})
        return httpx.Response(200, json={"arbeidsgiver": []})

    monkeypatch.setattr(
        skattekort,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    # 1,000 valid fnrs + 1 invalid string must yield ONE clean 1,000-fnr order (not fail chunk 2).
    mixed = [f"{10000000000 + i}" for i in range(1000)] + ["not-an-fnr"]
    await skattekort.fetch_skattekort_for_employees(
        "tok", orgnr=ORGNR, year=2026, fnrs=mixed, settings=PROD
    )
    assert order_sizes == [1000]

    # Non-empty input containing zero valid fnrs fails fast before any HTTP call.
    with pytest.raises(skattekort.SkatteetatenSkattekortError):
        await skattekort.fetch_skattekort_for_employees(
            "tok", orgnr=ORGNR, year=2026, fnrs=["invalid"], settings=PROD
        )
    assert order_sizes == [1000]


# --- 5. client.py: refusal sanitization, variant allowlist, async validation edge cases ---


def _make_skatt_client() -> skatt_client.SkattemeldingClient:
    return skatt_client.SkattemeldingClient(
        token_provider=cast(Any, object()),
        base_url="https://api-test.sits.no",
        idporten_base_url="https://idporten-api-test.sits.no",
        app=AppInstanceClient("https://skd.apps.tt02.altinn.no/skd/formueinntekt-skattemelding-v2"),
    )


@pytest.mark.anyio
async def test_client_sanitizes_forhaandsfastsetting_status_and_validates_variant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli = _make_skatt_client()

    # Unknown / traversal variant is refused before any HTTP call.
    with pytest.raises(skatt_client.SkatteetatenError, match="variant"):
        await cli.fetch(
            inntektsaar=2026,
            identifier=ORGNR,
            variant=cast(Any, "../admin"),
            id_porten_token="idp-tok",
        )

    # Malicious 400 JSON status containing an fnr must not become refusal.
    transport_400 = httpx.MockTransport(
        lambda _req: httpx.Response(400, json={"status": f"FEIL {SECRET_FNR}"})
    )
    monkeypatch.setattr(skatt_client, "_client", lambda: httpx.AsyncClient(transport=transport_400))
    with pytest.raises(skatt_client.SkatteetatenError) as exc_400:
        await cli.prepare_forhaandsfastsetting(
            inntektsaar=2026, identifier=ORGNR, id_porten_token="idp-tok"
        )
    assert exc_400.value.refusal is None
    assert SECRET_FNR not in str(exc_400.value)

    # Malicious 200 JSON status containing an fnr is rejected rather than returned to callers.
    transport_200 = httpx.MockTransport(
        lambda _req: httpx.Response(200, json={"status": f"BAD {SECRET_FNR}"})
    )
    monkeypatch.setattr(skatt_client, "_client", lambda: httpx.AsyncClient(transport=transport_200))
    with pytest.raises(skatt_client.SkatteetatenError):
        await cli.prepare_forhaandsfastsetting(
            inntektsaar=2026, identifier=ORGNR, id_porten_token="idp-tok"
        )


@pytest.mark.anyio
async def test_client_async_validation_handles_non_base64_resultat_and_202_or_empty_result(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    cli = _make_skatt_client()

    # 1. Completed JSON with non-base64 "resultat": "OK" falls back to /resultat without ERROR logs.
    def ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/resultat"):
            return httpx.Response(200, content=b"<valideringsresultat/>")
        return httpx.Response(200, json={"status": "completed", "resultat": "OK"})

    monkeypatch.setattr(
        skatt_client,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)),
    )
    with caplog.at_level(logging.WARNING, logger="myntos.integrations.skatteetaten.client"):
        status = await cli.validate_async_status(job_id="job-ok", id_porten_token="idp-tok")
    assert status.status == "completed"
    assert status.result is not None and status.result.content == b"<valideringsresultat/>"
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []

    # 2. /resultat returning 202 Accepted reports status="running" instead of completed empty bytes.
    def accepted_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/resultat"):
            return httpx.Response(202, content=b"")
        return httpx.Response(200, json={"status": "completed"})

    monkeypatch.setattr(
        skatt_client,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(accepted_handler)),
    )
    running = await cli.validate_async_status(job_id="job-202", id_porten_token="idp-tok")
    assert running.status == "running"

    # 3. /resultat returning 200 with empty body raises SkatteetatenError.
    def empty_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/resultat"):
            return httpx.Response(200, content=b"   ")
        return httpx.Response(200, json={"status": "completed"})

    monkeypatch.setattr(
        skatt_client,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(empty_handler)),
    )
    with pytest.raises(skatt_client.SkatteetatenError, match="empty body"):
        await cli.validate_async_status(job_id="job-empty", id_porten_token="idp-tok")


# --- 6. aksjonaer.py: fail closed on total_pages > _MAX_PREFILL_PAGES ---


@pytest.mark.anyio
async def test_aksjonaer_fetch_all_prefill_fails_closed_above_page_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_prefill(
        _tok: str, *, year: int, orgnr: str, page: int = 0, settings: Settings | None = None
    ) -> aksjonaer.PrefillPage:
        del year, orgnr, settings
        return aksjonaer.PrefillPage(
            total_items=100,
            total_pages=aksjonaer._MAX_PREFILL_PAGES + 1,
            current_page=page,
            oppgave_status="GODKJENT",
            dokumenter=(aksjonaer.PrefillDocument(None, None, "<x/>"),),
        )

    monkeypatch.setattr(aksjonaer, "fetch_prefill", fake_prefill)
    with pytest.raises(aksjonaer.SkatteetatenAksjonaerError) as exc:
        await aksjonaer.fetch_all_prefill("tok", year=2025, orgnr=ORGNR, settings=PROD)
    assert exc.value.status_code == 502


# --- 7. amelding: XML depth message, zero-PII safe_raw, multi-element AGA, mottak.avvik ---


def test_amelding_xml_depth_safe_raw_pii_scrubbing_and_mottak_avvik() -> None:
    # 1. XML nested > _MAX_XML_DEPTH reports the nesting error (not DTD/XXE).
    depth = a07_parser._MAX_XML_DEPTH + 10
    deep_xml = b"<a>" * depth + b"</a>" * depth
    with pytest.raises(amelding.SkatteetatenAmeldingError, match="dypt nøstet"):
        a07_parser.parse_a07_xml(deep_xml)

    # 2. A07 JSON/XML metadata fields in safe_raw scrub 11-digit fnr & cap lengths.
    payload = {
        "mottatt": {
            "avstemmingstidspunkt": f"2026-04-01T10:00:00Z {SECRET_FNR}",
            "fomKalendermaaned": SECRET_FNR,
            "tomKalendermaaned": "2026-03 " + "x" * 200,
            "opplysningspliktig": {
                "norskIdentifikator": ORGNR,
                "innsendinger": [
                    {
                        "kalendermaaned": f"2026-01 {SECRET_FNR}",
                        "meldingsId": "m1",
                        "status": "godkjent",
                        "mottattAvgiftOgTrekkTotalt": {
                            "sumForskuddstrekk": "-1000",
                            "sumArbeidsgiveravgift": "500",
                        },
                    }
                ],
            },
            "oppgave": {
                "virksomhet": [
                    {
                        "norskIdentifikator": ORGNR,
                        "inntektsmottaker": [
                            {"norskIdentifikator": {"malformed": "dict"}},
                        ],
                        "arbeidsgiveravgift": {
                            "utenlandskeMedSaerskiltProsentsats": [
                                {
                                    "avgiftsgrunnlagBeloep": "10000",
                                    "prosentsatsForAvgiftsberegning": "10",
                                },
                                {
                                    "avgiftsgrunnlagBeloep": "20000",
                                    "prosentsatsForAvgiftsberegning": "5",
                                },
                            ]
                        },
                    }
                ]
            },
        }
    }
    detailed = a07_parser.parse_a07_detailed_json(payload, reference=f"ref-{SECRET_FNR}")
    assert SECRET_FNR not in str(detailed.safe_raw)
    assert detailed.recipients == ()
    assert detailed.sum_aga_basis == Decimal("30000.00")
    assert detailed.sum_aga == Decimal("2000.00")

    # 3. PDF parser rejects 11-digit fnr extracted as Referanse and scrubs safe_raw.
    pdf_text = (
        "Avstemmingsrapport A07\n"
        f"Opplysningspliktig: {ORGNR}\n"
        f"Referanse: {SECRET_FNR}\n"
        "Kalendermåned: 2026-03\n"
        "Sum bruttolønn: 50 000,00\n"
    )
    pdf_rep = pdf_parser.parse_amelding_pdf_text(pdf_text)
    assert pdf_rep.reference is None
    assert SECRET_FNR not in str(pdf_rep.safe_raw)

    # 4. OpenAPI A03 parser collects and scrubs direct mottak["avvik"].
    a03 = a03_parser.parse_a03_feedback(
        {
            "mottak": [
                {
                    "avvik": [
                        {
                            "alvorlighetsgrad": "avvisning",
                            "id": f"K-{SECRET_FNR}",
                            "detaljer": f"Avvist for {SECRET_FNR}",
                        }
                    ]
                }
            ]
        },
        forsendelses_id="f-1",
        raw_bytes=b"{}",
    )
    assert a03.status == "avvist"
    assert len(a03.messages) == 1
    assert SECRET_FNR not in str(a03.messages)
