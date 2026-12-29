"""Pass 2 security & correctness regression tests for ``be-skatteetaten``.

Covers:
1. ``_common.py`` stripping NUL (``\\x00``) and C0/DEL control bytes in
   ``clean_text``, ``clean_scalar_text``, and ``parse_error_payload`` (resolving
   the cross-part handoff from ``be-fravaer-nav-hr``), plus ``validate_header_value``
   header-injection rejection.
2. ``mva.py`` stripping NUL/C0 control bytes from refused validation error bodies.
3. ``aksjonaer.py`` defending ``_safe_int`` against huge-exponent JSON Decimals
   (``1e99999999``), validating ``idempotency_key`` and upstream ``hovedskjemaId``,
   and sanitizing NUL/C0 bytes & non-scalar types in confirm/prefill/error fields.
4. ``client.py`` stripping NUL/C0 bytes in ``SkattemeldingAnswer.outcome`` and
   async failure errors, rejecting empty HTTP 200 XML in ``validate_async_status``,
   decoding BOM-prefixed XML strings in JSON, supporting ``feilkode``, and keeping
   unreadable XML fallback in ``_extract_job_id`` out of ERROR logs.
5. ``krav.py`` and ``frister.py`` closing cross-tenant ``partIdentifikator``
   bypasses (control bytes, hyphens, VAT prefixes), bounding extreme negative
   exponents, and stripping NUL/C0 bytes from text fields.
6. ``skattekort.py`` closing falsy ``0``/``False`` ``organisasjonsnummer``
   cross-tenant bypasses, validating upstream ``bestillingsreferanse``, and
   sanitizing NUL/C0 bytes on tax-card identifiers/results/table numbers.
7. ``amelding`` preventing uncaught ``decimal.InvalidOperation`` on huge AGA
   basis * rate products, stripping NUL/C0 bytes across A03/A07/PDF/submit
   outputs, handling malformed IPv6 Dialogporten attachment URLs, validating
   ``idempotency_key``, and rejecting non-scalar A07 order IDs.
8. ``mva_lookup`` closing falsy ``0``/``False`` and control-byte ``orgnr``
   bypasses, cleaning ``period_name``, and bounding out-of-range ``year``/``termin``.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, cast

import httpx
import pytest

from myntos.core.config import Settings
from myntos.integrations.altinn.dialogporten import (
    DialogAttachment,
    DialogDetail,
    DialogTransmission,
)
from myntos.integrations.altinn.instances import AppInstanceClient, Instance, InstanceRef
from myntos.integrations.skatteetaten import (
    _common,
    aksjonaer,
    amelding,
    frister,
    krav,
    mva,
    mva_lookup,
    skattekort,
)
from myntos.integrations.skatteetaten import client as skatt_client
from myntos.integrations.skatteetaten.amelding import a03_parser, a07_parser, pdf_parser
from myntos.integrations.skatteetaten.mva_lookup import melding as mva_lookup_melding

ORGNR = "910000012"
OTHER_ORGNR = "999999999"
SECRET_FNR = "08866995401"
PROD = Settings(skatteetaten_api_base_url="https://api.skatteetaten.no")


# --- 1. _common.py: NUL/C0 control-byte stripping & header validation ---


def test_common_clean_text_and_error_payload_strip_nul_and_c0_controls() -> None:
    # Directly covers pending handoff from be-fravaer-nav-hr.
    dirty = "MVA\x00-melding\x01\x08\x0b\x0c\x0e\x1f\x7f\tfor\r\n2026"
    assert _common.clean_text(dirty) == "MVA-melding for 2026"
    assert _common.clean_text("\x00\x07\x1b\x7f   ") is None

    assert _common.clean_scalar_text("ref\x00-1") == "ref-1"
    assert _common.clean_scalar_text(12345) == "12345"
    assert _common.clean_scalar_text(True) is None
    assert _common.clean_scalar_text({"bad": "dict"}) is None
    assert _common.clean_scalar_text(["bad"]) is None

    resp = httpx.Response(
        400,
        json={
            "kode": "KB-006",
            "melding": "Feil\x00 i\x07 periode\r\n2026",
            "korrelasjonsid": "corr\x00-id\x1f",
            "detaljer": {f"field_{i}": "x" for i in range(20)},
        },
    )
    parsed = _common.parse_error_payload(resp, default_message="fallback")
    assert parsed.message == "Feil i periode 2026"
    assert parsed.correlation_id == "corr-id"
    assert len(parsed.detail_keys) == 8

    for bad_hdr in ("", "   ", "ok\r\nX-Inject: 1", "ok\nline2", "ok\x00nul", "a" * 300):
        with pytest.raises(ValueError):
            _common.validate_header_value(bad_hdr, label="idempotency_key")
    assert _common.validate_header_value("  abc-123  ") == "abc-123"


# --- 2. mva.py: strip NUL/C0 from validation error body ---


@pytest.mark.anyio
async def test_mva_validate_strips_nul_and_c0_from_error_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = httpx.MockTransport(
        lambda _req: httpx.Response(400, text=f"Avvist\x00 med\x07 fnr {SECRET_FNR}")
    )
    monkeypatch.setattr(mva, "_client", lambda: httpx.AsyncClient(transport=transport))
    cli = mva.MvaMeldingClient(
        validation_base_url="https://idporten-api-test.sits.no",
        app=AppInstanceClient("https://skd.apps.tt02.altinn.no/skd/mva-melding-innsending-v1"),
    )
    with pytest.raises(mva.MvaError) as exc:
        await cli.validate(b"<mvaMeldingDto/>", id_porten_token="idp-tok")
    msg = str(exc.value)
    assert "\x00" not in msg
    assert "\x07" not in msg
    assert SECRET_FNR not in msg


# --- 3. aksjonaer.py: _safe_int DoS guard, header/ID validation, NUL sanitization ---


@pytest.mark.anyio
async def test_aksjonaer_guards_huge_decimal_ints_headers_and_nul_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert aksjonaer._safe_int(Decimal("1e99999999"), 1) == 1
    assert aksjonaer._safe_int(Decimal("-1e99999999"), 1) == 1
    assert aksjonaer._safe_int(Decimal("2.5"), 1) == 1
    assert aksjonaer._safe_int(Decimal("3.0"), 1) == 3
    assert aksjonaer._safe_int("9" * 5000, 1) == 1
    assert aksjonaer._safe_int(True, 1) == 1

    calls: list[httpx.Request] = []

    def fail_if_called(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={})

    monkeypatch.setattr(
        aksjonaer,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(fail_if_called)),
    )
    with pytest.raises(aksjonaer.SkatteetatenAksjonaerError, match="idempotency_key"):
        await aksjonaer.submit_hovedskjema(
            "tok", year=2025, xml="<x/>", idempotency_key="bad\r\nX-Evil: 1", settings=PROD
        )
    with pytest.raises(aksjonaer.SkatteetatenAksjonaerError, match="idempotency_key"):
        await aksjonaer.submit_underskjema(
            "tok",
            year=2025,
            hovedskjema_id="hoved-1",
            xml="<x/>",
            idempotency_key="bad\x00key",
            settings=PROD,
        )
    assert calls == []

    # Malicious hovedskjemaId containing NUL or path traversal is rejected before DB persist.
    for bad_id in ("abc\x00def", "../other", "a/b"):
        t_bad = httpx.MockTransport(
            lambda _r, v=bad_id: httpx.Response(200, json={"hovedskjemaId": v})
        )
        monkeypatch.setattr(aksjonaer, "_client", lambda t=t_bad: httpx.AsyncClient(transport=t))
        with pytest.raises(aksjonaer.SkatteetatenAksjonaerError):
            await aksjonaer.submit_hovedskjema(
                "tok", year=2025, xml="<x/>", idempotency_key="key-1", settings=PROD
            )

    # confirm_submission strips NUL/C0 and refuses dict coercion.
    t_confirm = httpx.MockTransport(
        lambda _r: httpx.Response(
            200,
            json={
                "oppgavegiversLeveranseReferanse": "ref\x00-1",
                "dialogId": {"not": "a-str"},
                "forsendelseId": "fors\x07-2",
            },
        )
    )
    monkeypatch.setattr(aksjonaer, "_client", lambda: httpx.AsyncClient(transport=t_confirm))
    receipt = await aksjonaer.confirm_submission(
        "tok", year=2025, hovedskjema_id="hoved-1", antall_underskjema=1, settings=PROD
    )
    assert receipt.leveranse_referanse == "ref-1"
    assert receipt.dialog_id is None
    assert receipt.forsendelse_id == "fors-2"

    # fetch_prefill handles huge JSON exponent in totalPages without OOM and cleans NUL metadata.
    raw_prefill = (
        b'{"totalItems": 1e99999999, "totalPages": 1e99999999, "currentPage": 0, '
        b'"oppgaveStatus": "GODKJENT\\u0000", '
        b'"dokumenter": [{"aksjeklasse": "01\\u0000", "namespace": {"bad": 1}, '
        b'"dokument": "<x/>"}]}'
    )
    t_prefill = httpx.MockTransport(lambda _r: httpx.Response(200, content=raw_prefill))
    monkeypatch.setattr(aksjonaer, "_client", lambda: httpx.AsyncClient(transport=t_prefill))
    page = await aksjonaer.fetch_prefill("tok", year=2025, orgnr=ORGNR, settings=PROD)
    assert page is not None
    assert page.total_pages == 1
    assert page.oppgave_status == "GODKJENT"
    assert page.dokumenter[0].aksjeklasse == "01"
    assert page.dokumenter[0].namespace is None

    # _parse_error / user_message strips NUL/C0 and redacts fnr.
    err_resp = httpx.Response(
        400,
        json={
            "kode": "AKSJ-001",
            "melding": f"Feil\x00 for {SECRET_FNR}",
            "spesifisering": [
                {"kode": "S1", "sti": "post\x001", "melding": f"Ugyldig\x07 {SECRET_FNR}"}
            ],
        },
    )
    err = aksjonaer._parse_error(err_resp)
    user_msg = err.user_message()
    assert "\x00" not in user_msg
    assert "\x07" not in user_msg
    assert SECRET_FNR not in user_msg


# --- 4. client.py: outcome NUL, empty XML 200, BOM XML in JSON, feilkode, warning log ---


def _make_skatt_client() -> skatt_client.SkattemeldingClient:
    return skatt_client.SkattemeldingClient(
        token_provider=cast(Any, object()),
        base_url="https://api-test.sits.no",
        idporten_base_url="https://idporten-api-test.sits.no",
        app=AppInstanceClient("https://skd.apps.tt02.altinn.no/skd/formueinntekt-skattemelding-v2"),
    )


@pytest.mark.anyio
async def test_client_sanitizes_outcome_handles_empty_xml_bom_feilkode_and_job_log(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    inst = Instance(
        ref=InstanceRef(party_id=51889108, instance_guid="21800e12-17db-4e38-931d-d154aa24ce3d"),
        data=(),
        current_task=None,
        process_ended=True,
        raw={
            "status": {
                "substatus": {
                    "label": "Mottatt\x00",
                    "description": "Skattemelding\x07 er mottatt",
                }
            }
        },
    )
    ans = skatt_client.SkattemeldingAnswer(instance=inst, element=None, content=None)
    assert ans.outcome == ("Mottatt", "Skattemelding er mottatt")

    assert skatt_client._extract_error_code(httpx.Response(400, json={"feilkode": "SME-001"})) == (
        "SME-001"
    )
    assert skatt_client._extract_async_xml({"resultatXml": "\ufeff<ok/>"}) == b"<ok/>"

    cli = _make_skatt_client()

    # Empty HTTP 200 XML must raise instead of returning status="completed" with b"".
    t_empty_xml = httpx.MockTransport(
        lambda _r: httpx.Response(200, content=b"   ", headers={"Content-Type": "application/xml"})
    )
    monkeypatch.setattr(skatt_client, "_client", lambda: httpx.AsyncClient(transport=t_empty_xml))
    with pytest.raises(skatt_client.SkatteetatenError, match="empty body"):
        await cli.validate_async_status(job_id="job-empty-xml", id_porten_token="idp-tok")

    # Failed async job strips NUL/C0 and scrubs fnr.
    t_failed = httpx.MockTransport(
        lambda _r: httpx.Response(
            200, json={"status": "failed", "feilmelding": f"Feil\x00 {SECRET_FNR}"}
        )
    )
    monkeypatch.setattr(skatt_client, "_client", lambda: httpx.AsyncClient(transport=t_failed))
    failed = await cli.validate_async_status(job_id="job-fail", id_porten_token="idp-tok")
    assert failed.status == "failed"
    assert failed.error is not None
    assert "\x00" not in failed.error
    assert SECRET_FNR not in failed.error

    # Unreadable XML that falls back to Location header logs WARNING, never ERROR.
    t_loc = httpx.MockTransport(
        lambda _r: httpx.Response(
            202,
            content=b"<broken",
            headers={"Location": "https://api-test.sits.no/valider/asynkron/job-from-loc"},
        )
    )
    monkeypatch.setattr(skatt_client, "_client", lambda: httpx.AsyncClient(transport=t_loc))
    with caplog.at_level(logging.WARNING, logger="myntos.integrations.skatteetaten.client"):
        job = await cli.validate_async_start(
            inntektsaar=2026, identifier=ORGNR, payload=b"<x/>", id_porten_token="idp-tok"
        )
    assert job.job_id == "job-from-loc"
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []


# --- 5. krav.py & frister.py: partIdentifikator bypasses, negative exp, NUL text ---


def test_krav_and_frister_block_malformed_party_extreme_negative_exp_and_nul() -> None:
    for bad_party in (
        "999-999-999",
        f"{OTHER_ORGNR}\x00",
        f"{ORGNR}\x00",
        f"NO{OTHER_ORGNR}MVA",
        "not-an-id",
    ):
        with pytest.raises(krav.SkatteetatenKravError):
            krav.parse_aapne_krav({"partIdentifikator": bad_party, "skjermet": False}, orgnr=ORGNR)

    # ENK owner 11-digit national ID remains accepted on envelope.
    enk_ok = krav.parse_aapne_krav(
        {"partIdentifikator": SECRET_FNR, "skjermet": False}, orgnr=ORGNR
    )
    assert enk_ok == krav.KravSvar()

    # Extreme negative exponent is rejected rather than silently parsed.
    assert krav._amount(Decimal("1e-999999999")) is None
    assert krav._amount(Decimal("100.50")) == Decimal("100.50")

    # Frister strips NUL/C0 from tittel & beskrivelse via shared _common.clean_text.
    parsed_f = frister.parse_frister_response(
        {
            "virksomhet": ORGNR,
            "kilder": [
                {
                    "kilde": "skatt",
                    "status": "OK",
                    "frister": [
                        {
                            "tittel": "MVA\x00-frist",
                            "aktivitetsbeskrivelse": "Lever\x07 melding",
                            "aktivitetstype": "rapporteringskrav",
                            "frist": "2026-04-10",
                        }
                    ],
                }
            ],
        },
        orgnr=ORGNR,
    )
    assert parsed_f.frister[0].tittel == "MVA-frist"
    assert parsed_f.frister[0].beskrivelse == "Lever melding"


# --- 6. skattekort.py: falsy orgnr bypass, ref validation, NUL sanitization ---


@pytest.mark.anyio
async def test_skattekort_blocks_falsy_orgnr_bad_order_ref_and_cleans_nul(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for bad_org in (0, False, {"orgnr": OTHER_ORGNR}):
        with pytest.raises(skattekort.SkatteetatenSkattekortError) as exc_top:
            skattekort._parse_cards(
                {"organisasjonsnummer": bad_org, "arbeidsgiver": []}, orgnr=ORGNR
            )
        assert exc_top.value.status_code == 502

        with pytest.raises(skattekort.SkatteetatenSkattekortError) as exc_emp:
            skattekort._parse_cards(
                {
                    "arbeidsgiver": [
                        {
                            "arbeidsgiveridentifikator": {"organisasjonsnummer": bad_org},
                            "arbeidstaker": [{"arbeidstakeridentifikator": SECRET_FNR}],
                        }
                    ]
                },
                orgnr=ORGNR,
            )
        assert exc_emp.value.status_code == 502

    cards = skattekort._parse_cards(
        {
            "arbeidsgiver": [
                {
                    "arbeidsgiveridentifikator": {"organisasjonsnummer": ORGNR},
                    "arbeidstaker": [
                        {
                            "arbeidstakeridentifikator": SECRET_FNR,
                            "resultatForSkattekort": "skattekortopplysningerOK\x00",
                            "skattekort": {
                                "skattekortidentifikator": "id\x00-99",
                                "forskuddstrekk": [
                                    {
                                        "trekkode": "loennFraHovedarbeidsgiver",
                                        "trekktabell": {
                                            "tabellnummer": "8050\x00",
                                            "prosentsats": "34",
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                }
            ]
        },
        default_year=2026,
        orgnr=ORGNR,
    )
    assert cards[0].identifikator == "id-99"
    assert cards[0].tabellnummer == "8050"
    assert cards[0].resultat == "skattekortopplysningerOK"

    # Malicious bestillingsreferanse from upstream is rejected at order time.
    t_bad_ref = httpx.MockTransport(
        lambda _r: httpx.Response(200, json={"bestillingsreferanse": "../evil\x00"})
    )
    monkeypatch.setattr(skattekort, "_client", lambda: httpx.AsyncClient(transport=t_bad_ref))
    with pytest.raises(skattekort.SkatteetatenSkattekortError):
        await skattekort.order_skattekort(
            "tok", orgnr=ORGNR, year=2026, fnrs=[SECRET_FNR], settings=PROD
        )


# --- 7. amelding: AGA overflow, NUL/C0 across A03/A07/PDF/submit, IPv6 URL, headers ---


@pytest.mark.anyio
async def test_amelding_prevents_aga_decimal_overflow_cleans_nul_and_validates_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Huge grunnlag * sats (1e15 * 1e15 / 100 = 1e28) must raise SkatteetatenAmeldingError,
    # never uncaught decimal.InvalidOperation.
    overflow_a07 = {
        "mottatt": {
            "opplysningspliktig": {"norskIdentifikator": ORGNR},
            "oppgave": {
                "virksomhet": [
                    {
                        "norskIdentifikator": ORGNR,
                        "arbeidsgiveravgift": {
                            "loennOgGodtgjoerelse": [
                                {
                                    "avgiftsgrunnlagBeloep": "1000000000000000",
                                    "prosentsatsForAvgiftsberegning": "1000000000000000",
                                }
                            ]
                        },
                    }
                ]
            },
        }
    }
    with pytest.raises(amelding.SkatteetatenAmeldingError):
        a07_parser.parse_a07_detailed_json(overflow_a07)

    # NUL/C0 bytes stripped and dict coercion blocked across A07 recipient & employment fields.
    dirty_a07 = {
        "mottatt": {
            "avstemmingstidspunkt": "2026-04-01\x00",
            "opplysningspliktig": {
                "norskIdentifikator": ORGNR,
                "innsendinger": [
                    {"kalendermaaned": "2026-01\x00", "meldingsId": "m\x00-1", "status": "godkjent"}
                ],
            },
            "oppgave": {
                "virksomhet": [
                    {
                        "norskIdentifikator": ORGNR,
                        "inntektsmottaker": [
                            {
                                "norskIdentifikator": f"{SECRET_FNR}\x00",
                                "identifiserendeInformasjon": {
                                    "fornavn": "Ola\x00",
                                    "etternavn": {"nested": "bad"},
                                },
                                "arbeidsforhold": [
                                    {
                                        "arbeidsforholdId": "af\x00-1",
                                        "aarsakTilSluttdato": "slutt\x07",
                                        "avloenningstype": "fastloenn\x00",
                                        "arbeidstidsordning": {"bad": "dict"},
                                    }
                                ],
                            }
                        ],
                    }
                ]
            },
        }
    }
    rep = a07_parser.parse_a07_detailed_json(dirty_a07, reference="ref\x00-a07")
    assert rep.reference == "ref-a07"
    assert rep.safe_raw["avstemmingstidspunkt"] == "2026-04-01"
    assert rep.months[0].meldings_id == "m-1"
    assert rep.recipients[0].fnr == SECRET_FNR
    assert rep.recipients[0].full_name == "Ola"
    emp = rep.recipients[0].employments[0]
    assert emp.arbeidsforhold_id == "af-1"
    assert emp.end_reason == "slutt"
    assert emp.remuneration_type == "fastloenn"
    assert emp.working_time_scheme == "ikkeSkift"

    # A03 parser cleans NUL/C0 & scrubs fnr in status_code, payment, and messages.
    a03 = a03_parser.parse_a03_feedback(
        {
            "status": f"godkjent\x00 {SECRET_FNR}",
            "betalingsinformasjon": {"kontonummer": "76940524802\x00", "agaKid": {"bad": 1}},
            "avvik": [{"alvorlighetsgrad": "info\x00", "kode": "K\x07", "beskrivelse": "Hei\x00"}],
        },
        forsendelses_id="f-1",
        raw_bytes=b"{}",
    )
    assert a03.status_code is not None
    assert "\x00" not in a03.status_code
    assert SECRET_FNR not in a03.status_code
    assert a03.payment.kontonummer == "76940524802"
    assert a03.payment.aga_kid is None
    assert a03.messages[0] == {"alvorlighetsgrad": "info", "kode": "K", "beskrivelse": "Hei"}

    # Malformed IPv6 URL in Dialogporten attachment never raises ValueError.
    dialog = DialogDetail(
        dialog_id="11111111-1111-4111-8111-111111111111",
        org="skd",
        service_resource="urn:altinn:resource:ske-innrapportering-amelding",
        party=f"urn:altinn:organization:identifier-no:{ORGNR}",
        title="A-melding",
        summary="",
        sender_name="Skatteetaten",
        status="New",
        extended_status=None,
        created_at=None,
        updated_at=None,
        due_at=None,
        has_unopened_content=False,
        is_unread=False,
        from_service_owner_transmissions_count=1,
        altinn_url="https://af.altinn.no/inbox/11111111-1111-4111-8111-111111111111",
        additional_info=None,
        transmissions=(
            DialogTransmission(
                id="not-a-uuid",
                type="Information",
                created_at=None,
                sender_name="Skatteetaten",
                title="Vedlegg",
                summary="",
                attachments=(
                    DialogAttachment(
                        id="att-1",
                        display_name="A03",
                        url="https://[::1/",
                        media_type="application/json",
                        api_url="https://[::1/",
                    ),
                ),
            ),
        ),
        attachments=(),
        gui_actions=(),
    )
    assert a03_parser.extract_dialog_a03_forsendelse_id(
        dialog,
        submission_forsendelse_id="22222222-2222-4222-8222-222222222222",
        trusted_base_url="https://ameldingtilbakemelding.api.skatteetaten.no/v1",
    ) == (None, False)

    # submit_amelding rejects CR/LF idempotency_key before I/O and cleans receipt IDs.
    with pytest.raises(amelding.SkatteetatenAmeldingError, match="idempotency_key"):
        await amelding.submit_amelding(
            "tok",
            periode="2026-03",
            opplysningspliktig=ORGNR,
            json_payload={},
            idempotency_key="bad\r\nX-Hdr: 1",
            settings=PROD,
        )

    t_submit = httpx.MockTransport(
        lambda _r: httpx.Response(
            200,
            json={"forsendelseId": "f\x00-1", "dialogId": {"bad": 1}, "meldingsId": "m\x07-1"},
        )
    )
    monkeypatch.setattr(amelding, "_client", lambda: httpx.AsyncClient(transport=t_submit))
    receipt = await amelding.submit_amelding(
        "tok",
        periode="2026-03",
        opplysningspliktig=ORGNR,
        json_payload={},
        idempotency_key="good-key",
        settings=PROD,
    )
    assert receipt.forsendelses_id == "f-1"
    assert receipt.dialog_id is None
    assert receipt.meldings_id == "m-1"

    # Non-scalar A07 order id is rejected instead of stringifying dict into path.
    t_bad_order = httpx.MockTransport(
        lambda _r: httpx.Response(200, json={"id": {"bad": 1}, "status": "KLAR"})
    )
    monkeypatch.setattr(amelding, "_client", lambda: httpx.AsyncClient(transport=t_bad_order))
    with pytest.raises(amelding.SkatteetatenAmeldingError):
        await amelding.fetch_a07_reconciliation(
            "tok", opplysningspliktig=ORGNR, year=2026, month_from=1, month_to=3, settings=PROD
        )

    # PDF parser rejects >64-char digit strings and strips NUL/C0 from text and reference.
    assert pdf_parser._parse_pdf_amount("9" * 100) is None
    pdf_rep = pdf_parser.parse_amelding_pdf_text(
        f"Avstemmingsrapport A07\x00\nOpplysningspliktig: {ORGNR}\n"
        "Kalendermåned: 2026-03\nSum bruttolønn: 10 000,00\n",
        reference="ref\x00-pdf",
    )
    assert pdf_rep.reference == "ref-pdf"
    assert "\x00" not in str(pdf_rep.safe_raw)


# --- 8. mva_lookup: falsy/control-byte orgnr bypass, period_name, year/termin bounds ---


def test_mva_lookup_blocks_falsy_and_nul_orgnr_cleans_period_and_bounds_year_termin() -> None:
    for bad_org in (0, False, f"{ORGNR}\x00"):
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

        with pytest.raises(mva_lookup.SkatteetatenMvaLookupError) as exc_entry:
            mva_lookup.parse_submission_status_response(
                ORGNR,
                2026,
                {"terminer": [{"organisasjonsnummer": bad_org, "aar": 2026, "termin": 1}]},
            )
        assert exc_entry.value.status_code == 502

    # status.py strips NUL/C0 and bounds period_name.
    overview = mva_lookup.parse_submission_status_response(
        ORGNR,
        2026,
        {
            "organisasjonsnummer": ORGNR,
            "terminer": [
                {
                    "aar": 2026,
                    "periode": "januar\x00-februar",
                    "status": "levert",
                }
            ],
        },
    )
    assert overview.terms[0].termin == 1
    assert overview.terms[0].period_name == "januar-februar"

    # melding.py bounds absurd XML/JSON year & termin instead of overflowing PostgreSQL INT4.
    xml_out_of_range = (
        "<mvaMeldingDto>"
        f"<skattepliktig><organisasjonsnummer>{ORGNR}</organisasjonsnummer></skattepliktig>"
        "<skattegrunnlagOgBeregnetSkatt>"
        "<skattleggingsperiode><aar>99999999999999</aar>"
        "<periode><skattleggingsperiodeToMaaneder>999999</skattleggingsperiodeToMaaneder></periode>"
        "</skattleggingsperiode>"
        "<fastsattMerverdiavgift>100</fastsattMerverdiavgift>"
        "</skattegrunnlagOgBeregnetSkatt>"
        "</mvaMeldingDto>"
    ).encode()
    parsed_xml = mva_lookup_melding._parse_filed_return_xml(
        xml_out_of_range,
        fallback_orgnr=ORGNR,
        fallback_year=2026,
        fallback_termin=2,
        fallback_period_type="toMaaneder",
        fallback_category="alminnelig",
    )
    assert parsed_xml.year == 2026
    assert parsed_xml.termin == 2

    parsed_json = mva_lookup_melding._parse_filed_return_json(
        {
            "skattepliktig": {"organisasjonsnummer": ORGNR},
            "skattleggingsperiode": {"aar": 99999999999999},
            "fastsattMerverdiavgift": "100",
        },
        fallback_orgnr=ORGNR,
        fallback_year=2026,
        fallback_termin=3,
        fallback_period_type="toMaaneder",
        fallback_category="alminnelig",
    )
    assert parsed_json.year == 2026
    assert parsed_json.termin == 3
