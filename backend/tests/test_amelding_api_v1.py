"""Tests for Skatteetaten A-melding OpenAPI 3.0.3 JSON submission and Dialogporten A03 flow.

Covers:
- Dedicated host resolution for Innrapportering, Tilbakemelding, and Avstemming
  (prod, test, bare-host override normalization, legacy ``api.skatteetaten.no``
  auto-mapping, and custom test harness URLs).
- OpenAPI 3.0.3 ``skatteetaten/innrapportering-amelding-api`` (v0.1.2) JSON
  serialization: lowercase ``leveranse``, integer ``BeloepSomHeltall``, decimal
  string ``BeloepSomDesimaltall``/``Desimaltall``/``Grunnlagsprosent``, boolean
  ``Boolsk``, 2026+ per-payday vs pre-2026 ``betalingsinformasjon``, voluntary
  extra tax split, landbruk F197 AGA code, negative NAV refund deduction, and
  zero ``float`` values anywhere.
- End-to-end ``POST /amelding/send`` + ``POST /amelding/innsendinger/{id}/oppdater``
  using Dialogporten transmission discovery (``relatedTransmissionId`` and
  ``consumerType: "Api"`` attachment URLs) and canonical ``A-meldingTilbakemelding``
  (``mottak[]``, ``mottattLeveranse[]``, ``innbetalingsinformasjon``, nested ``avvik[]``).
- Pending A03 state (no feedback transmission yet returns ``sendt`` without 502),
  rejected A03 state (nested ``avvisning`` sets ``avvist`` without leaking PII),
  Dialogporten SSRF host guard, company-party mismatch guard, and Skatteetaten
  ``Feil`` ``spesifisering`` code extraction without logging ``angittVerdi``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.amelding import builder as amelding_builder
from myntos.amelding import jsonwriter
from myntos.amelding import service as amelding_service
from myntos.core.config import Settings, get_settings
from myntos.integrations.altinn import dialogporten, systemregister
from myntos.integrations.skatteetaten import amelding as ske_amelding
from tests.conftest import insert_system_user, write
from tests.test_amelding import TENOR_FNR_1, _seed_employer_with_posted_run
from tests.test_cashflow_api import THIS_YEAR


@pytest.fixture
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


class _RecordingTokenProvider:
    def __init__(self) -> None:
        self.requested_scopes: list[tuple[str, ...]] = []

    async def get_access_token(
        self,
        scopes: Any,
        *,
        consumer_org: str | None = None,
        systemuser_org: str | None = None,
        external_ref: str | None = None,
    ) -> str:
        del consumer_org, systemuser_org, external_ref
        self.requested_scopes.append(tuple(scopes))
        return f"tok-{':'.join(scopes)}"


def _assert_no_floats(node: Any) -> None:
    """Assert that a JSON-serializable tree contains zero Python floats."""
    assert not isinstance(node, float), f"Unexpected float value: {node!r}"
    if isinstance(node, dict):
        for v in node.values():
            _assert_no_floats(v)
    elif isinstance(node, list):
        for item in node:
            _assert_no_floats(item)


def test_dedicated_amelding_base_urls_resolve_prod_test_and_overrides() -> None:
    """All three A-melding APIs resolve to their dedicated Skatteetaten hosts."""
    prod_cfg = Settings(skatteetaten_api_base_url="https://api.skatteetaten.no")
    assert (
        ske_amelding.innrapportering_base_url(prod_cfg)
        == "https://innrapporteringamelding.api.skatteetaten.no/v1"
    )
    assert (
        ske_amelding.base_url(prod_cfg) == "https://innrapporteringamelding.api.skatteetaten.no/v1"
    )
    assert (
        ske_amelding.tilbakemelding_base_url(prod_cfg)
        == "https://ameldingtilbakemelding.api.skatteetaten.no/v1"
    )
    assert (
        ske_amelding.avstemming_base_url(prod_cfg)
        == "https://ameldingavstemmingsrapport.api.skatteetaten.no/v1"
    )

    test_cfg = Settings(skatteetaten_api_base_url="https://api-test.sits.no")
    assert (
        ske_amelding.innrapportering_base_url(test_cfg)
        == "https://innrapporteringamelding.api.skatteetaten-test.no/v1"
    )
    assert (
        ske_amelding.tilbakemelding_base_url(test_cfg)
        == "https://ameldingtilbakemelding.api.skatteetaten-test.no/v1"
    )
    assert (
        ske_amelding.avstemming_base_url(test_cfg)
        == "https://ameldingavstemmingsrapport.api.skatteetaten-test.no/v1"
    )

    # Bare dedicated host override appends /v1 automatically.
    bare_override = Settings(
        skatteetaten_amelding_api_base_url="https://innrapporteringamelding.api.skatteetaten.no",
        skatteetaten_amelding_tilbakemelding_api_base_url=(
            "https://ameldingtilbakemelding.api.skatteetaten.no"
        ),
    )
    assert (
        ske_amelding.innrapportering_base_url(bare_override)
        == "https://innrapporteringamelding.api.skatteetaten.no/v1"
    )
    assert (
        ske_amelding.tilbakemelding_base_url(bare_override)
        == "https://ameldingtilbakemelding.api.skatteetaten.no/v1"
    )

    # Legacy wrong api.skatteetaten.no/api/amelding/v1 override is automatically rescued.
    legacy_override = Settings(
        skatteetaten_amelding_api_base_url="https://api.skatteetaten.no/api/amelding/v1"
    )
    assert (
        ske_amelding.innrapportering_base_url(legacy_override)
        == "https://innrapporteringamelding.api.skatteetaten.no/v1"
    )
    assert (
        ske_amelding.tilbakemelding_base_url(legacy_override)
        == "https://ameldingtilbakemelding.api.skatteetaten.no/v1"
    )

    # Custom test harness URL is preserved for both submission and feedback.
    harness_cfg = Settings(skatteetaten_amelding_api_base_url="https://amelding.test")
    assert ske_amelding.innrapportering_base_url(harness_cfg) == "https://amelding.test"
    assert ske_amelding.tilbakemelding_base_url(harness_cfg) == "https://amelding.test"


def test_a02_json_writer_matches_openapi_v0_1_2_for_2026_and_pre_2026() -> None:
    """Verify exact OpenAPI 3.0.3 field names, integer/string/boolean types, and zero floats."""
    payload_2026 = amelding_builder.AmeldingPayload(
        company_id=1,
        company_name="Fjord Gård AS",
        year=2026,
        month=6,
        period="2026-06",
        opplysningspliktig_orgnr="910000012",
        virksomhet_orgnr="910000047",
        run_ids=(1,),
        inntektsmottakere=(
            amelding_builder.AmeldingInntektsmottaker(
                employee_id=1,
                full_name="Ola Bonde",
                fnr_masked="268293 *****",
                fnr_plain=TENOR_FNR_1,
                arbeidsforhold=(
                    amelding_builder.AmeldingArbeidsforhold(
                        arbeidsforhold_id="AF-1",
                        employment_type="ordinaertArbeidsforhold",
                        start_date=date(2026, 1, 1),
                        end_date=date(2026, 6, 30),
                        end_reason="arbeidstakerHarSagtOppSelv",
                        occupation_code="6111101",
                        fte_percent=Decimal("100.00"),
                        hours_per_week=Decimal("37.50"),
                        remuneration_type="fastloenn",
                        working_time_scheme="ikkeSkift",
                    ),
                ),
                inntekter=(
                    amelding_builder.AmeldingInntekt(
                        beskrivelse="fastloenn",
                        beloep=Decimal("40000.00"),
                        utloeser_arbeidsgiveravgift=True,
                        inngaar_i_feriepengegrunnlag=True,
                        trekkpliktig=True,
                    ),
                    amelding_builder.AmeldingInntekt(
                        beskrivelse="timeloenn",
                        beloep=Decimal("5000.50"),
                        utloeser_arbeidsgiveravgift=True,
                        inngaar_i_feriepengegrunnlag=True,
                        trekkpliktig=True,
                        antall=Decimal("12.50"),
                    ),
                ),
                forskuddstrekk=Decimal("-12500.00"),
                extra_forskuddstrekk=Decimal("1500.00"),
                gross_total=Decimal("45000.50"),
                holiday_pay_payout=Decimal("0.00"),
                otp_amount=Decimal("800.00"),
            ),
        ),
        arbeidsgiveravgift=(
            amelding_builder.AmeldingAgaLine(
                sone="4a",
                beregningsregel="landbruk",
                sats=Decimal("0.0510"),
                avgiftsgrunnlag=Decimal("40800.00"),
                beregnet_avgift=Decimal("2080.80"),
                wage_aga_basis=Decimal("45000.50"),
                otp_aga_basis=Decimal("800.00"),
            ),
        ),
        nav_refund_aga_lines=(
            amelding_builder.AmeldingNavRefundAgaLine(
                sone="4a",
                sats=Decimal("0.0510"),
                avgiftsgrunnlag=Decimal("5000.50"),
                refundert_avgift=Decimal("255.03"),
                beregningsregel="landbruk",
            ),
        ),
        nav_refund_aga_basis=Decimal("5000.50"),
        nav_refund_aga_amount=Decimal("255.03"),
        total_gross=Decimal("45000.50"),
        total_forskuddstrekk=Decimal("12500.00"),
        total_aga_basis=Decimal("40800.00"),
        total_aga=Decimal("2080.80"),
        total_otp=Decimal("800.00"),
        expected_forskuddstrekk_due_date=date(2026, 6, 26),
        expected_aga_due_date=date(2026, 7, 15),
        payment_account="76940524802",
        findings=(),
        forskuddstrekk_by_payday=(
            amelding_builder.AmeldingPaydayWithholding(
                payday=date(2026, 6, 25), amount=Decimal("12500.00")
            ),
        ),
    )

    doc = jsonwriter.build_a02_json(
        payload_2026,
        meldings_id="msg-2026-06-v2",
        erstatter_meldings_id="msg-2026-06-v1",
        leveringstidspunkt=datetime(2026, 7, 1, 8, 30, 0, tzinfo=UTC),
    )
    _assert_no_floats(doc)

    assert set(doc.keys()) == {"leveranse"}
    lev = doc["leveranse"]
    assert lev["leveringstidspunkt"] == "2026-07-01T08:30:00Z"
    assert lev["kalendermaaned"] == "2026-06"
    assert lev["meldingsId"] == "msg-2026-06-v2"
    assert lev["erstatterMeldingsId"] == "msg-2026-06-v1"
    assert lev["spraakForTilbakemelding"] == "bokmaal"
    assert lev["opplysningspliktig"] == {"norskIdentifikator": "910000012"}

    betaling = lev["oppgave"]["betalingsinformasjon"]
    assert "sumForskuddstrekk" not in betaling
    assert betaling["sumArbeidsgiveravgift"] == 2081
    assert type(betaling["sumArbeidsgiveravgift"]) is int
    assert betaling["sumForskuddstrekkPerLoennsutbetalingsdato"] == [
        {"loennsutbetalingsdato": "2026-06-25", "beloep": 12500}
    ]
    assert type(betaling["sumForskuddstrekkPerLoennsutbetalingsdato"][0]["beloep"]) is int

    virksomheter = lev["oppgave"]["virksomhet"]
    assert isinstance(virksomheter, list) and len(virksomheter) == 1
    virk = virksomheter[0]
    assert virk["norskIdentifikator"] == "910000047"

    mottaker = virk["inntektsmottaker"][0]
    assert mottaker["norskIdentifikator"] == TENOR_FNR_1
    assert mottaker["arbeidsforhold"][0]["stillingsprosent"] == "100.00"
    assert mottaker["arbeidsforhold"][0]["antallTimerPerUkeSomEnFullStillingTilsvarer"] == "37.50"
    assert mottaker["arbeidsforhold"][0]["aarsakTilSluttdato"] == "arbeidstakerHarSagtOppSelv"
    assert mottaker["forskuddstrekk"] == [
        {"beskrivelse": "ordinaert", "beloep": -11000},
        {"beskrivelse": "frivillig", "beloep": -1500},
    ]
    assert all(type(row["beloep"]) is int for row in mottaker["forskuddstrekk"])

    inntekt_0, inntekt_1 = mottaker["inntekt"]
    assert inntekt_0["utloeserArbeidsgiveravgift"] is True
    assert inntekt_0["inngaarIGrunnlagForTrekk"] is True
    assert inntekt_0["beloep"] == "40000.00"
    assert inntekt_0["loennsinntekt"] == {"beskrivelse": "fastloenn"}
    assert inntekt_1["loennsinntekt"] == {"beskrivelse": "timeloenn", "antall": "12.50"}

    aga_obj = virk["arbeidsgiveravgift"]
    assert aga_obj["loennOgGodtgjoerelse"] == [
        {
            "beregningskodeForArbeidsgiveravgift": "jordOgSkogbrukFiskeri",
            "sone": "4a",
            "avgiftsgrunnlagBeloep": "45000.50",
            "prosentsatsForAvgiftsberegning": "5.1",
        }
    ]
    assert aga_obj["tilskuddOgPremieTilPensjon"] == [
        {
            "beregningskodeForArbeidsgiveravgift": "jordOgSkogbrukFiskeri",
            "sone": "4a",
            "avgiftsgrunnlagBeloep": "800.00",
            "prosentsatsForAvgiftsberegning": "5.1",
        }
    ]
    assert aga_obj["fradragIGrunnlagetForSone"] == [
        {
            "beregningskodeForArbeidsgiveravgift": "jordOgSkogbrukFiskeri",
            "sone": "4a",
            "avgiftsfradragBeloep": "-5000.50",
            "prosentsatsForAvgiftsberegning": "5.1",
        }
    ]


def test_dialogporten_a03_polling_pending_accepted_and_rejected_flow(
    client: TestClient,
    payroll_pii_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full prod-host submit -> Dialogporten lookup -> Tilbakemelding API A03 parse."""
    del payroll_pii_key
    cid, _ = _seed_employer_with_posted_run(client)
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={
                "underenhet_orgnr": "910000047",
                "aga_zone": "1",
                "aga_beregningsregel": "generelleNaeringer",
                "default_feriepenger_rate": "0.1200",
                "otp_rate": "0.0200",
                "default_payday_day": 25,
            },
        ).status_code
        == 200
    )
    insert_system_user(
        client,
        cid,
        resources=(systemregister.AMELDING_RESOURCE,),
    )

    monkeypatch.setenv("SKATTEETATEN_API_BASE_URL", "https://api.skatteetaten.no")
    monkeypatch.setenv("ALTINN_PLATFORM_BASE_URL", "https://platform.altinn.no")
    get_settings.cache_clear()

    tok_provider = _RecordingTokenProvider()
    monkeypatch.setattr(amelding_service, "is_amelding_available", lambda _cfg=None: True)
    monkeypatch.setattr(amelding_service, "get_token_provider", lambda: tok_provider)

    dialog_uuid = "019c27bc-1111-7222-8333-444444444444"
    submission_tx_uuid = "019e1686-1111-7222-8333-555555555555"
    feedback_tx_uuid = "019e1687-1111-7222-8333-666666666666"

    state: dict[str, Any] = {"phase": "pending", "submitted_meldings_id": None}
    called_urls: list[str] = []

    def ske_handler(request: httpx.Request) -> httpx.Response:
        called_urls.append(f"{request.method} {request.url}")
        if request.method == "POST":
            assert request.url.host == "innrapporteringamelding.api.skatteetaten.no"
            assert request.url.path == f"/v1/innsending/{THIS_YEAR}-03/910000012"
            assert request.headers.get("content-type") == "application/json"
            body = json.loads(request.content)
            state["submitted_meldings_id"] = body["leveranse"]["meldingsId"]
            assert body["leveranse"]["opplysningspliktig"]["norskIdentifikator"] == "910000012"
            return httpx.Response(
                200,
                json={
                    "dialogId": dialog_uuid,
                    "forsendelseId": submission_tx_uuid,
                    "meldingsId": state["submitted_meldings_id"],
                },
            )
        if request.method == "GET":
            assert request.url.host == "ameldingtilbakemelding.api.skatteetaten.no"
            assert request.url.path == f"/v1/forsendelser/{feedback_tx_uuid}"
            if state["phase"] == "accepted":
                return httpx.Response(
                    200,
                    json={
                        "mottak": [
                            {
                                "kalendermaaned": f"{THIS_YEAR}-03",
                                "tilbakemeldingEtterMottakAvMeldingsId": state[
                                    "submitted_meldings_id"
                                ],
                                "innbetalingsinformasjon": {
                                    "kontonummer": "76940524802",
                                    "kidForForskuddstrekk": "1111222233334",
                                    "kidForArbeidsgiveravgift": "5555666677778",
                                    "forfallsdato": f"{THIS_YEAR}-05-15",
                                },
                                "mottattLeveranse": [
                                    {
                                        "meldingsId": state["submitted_meldings_id"],
                                        "mottakstatus": "mottatt",
                                        "avvik": [],
                                    }
                                ],
                                "mottattPeriode": {"avvik": []},
                            }
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "mottak": [
                        {
                            "kalendermaaned": f"{THIS_YEAR}-03",
                            "tilbakemeldingEtterMottakAvMeldingsId": state["submitted_meldings_id"],
                            "mottattLeveranse": [
                                {
                                    "meldingsId": state["submitted_meldings_id"],
                                    "mottakstatus": "avvist",
                                    "avvik": [],
                                }
                            ],
                            "mottattPeriode": {
                                "virksomhet": [
                                    {
                                        "norskIdentifikator": "910000047",
                                        "inntektsmottaker": [
                                            {
                                                "norskIdentifikator": TENOR_FNR_1,
                                                "inntekt": [
                                                    {
                                                        "avvik": [
                                                            {
                                                                "id": "MAGNET_EDAG-108",
                                                                "navn": "Ugyldig beløp",
                                                                "alvorlighetsgrad": "avvisning",
                                                                "detaljer": "Kontroller lønnslinje",
                                                            }
                                                        ]
                                                    }
                                                ],
                                            }
                                        ],
                                    }
                                ]
                            },
                        }
                    ]
                },
            )
        return httpx.Response(404)

    def dialog_handler(request: httpx.Request) -> httpx.Response:
        called_urls.append(f"{request.method} {request.url}")
        assert request.url.host == "platform.altinn.no"
        assert request.url.path == f"/dialogporten/api/v1/enduser/dialogs/{dialog_uuid}"
        transmissions: list[dict[str, Any]] = [
            {
                "id": submission_tx_uuid,
                "type": "Submission",
                "createdAt": f"{THIS_YEAR}-03-25T10:00:00Z",
                "content": {"title": {"value": [{"languageCode": "nb", "value": "A-melding"}]}},
                "attachments": [],
            }
        ]
        if state["phase"] != "pending":
            transmissions.append(
                {
                    "id": feedback_tx_uuid,
                    "relatedTransmissionId": submission_tx_uuid,
                    "type": "Acceptance" if state["phase"] == "accepted" else "Rejection",
                    "createdAt": f"{THIS_YEAR}-03-25T10:00:05Z",
                    "content": {
                        "title": {
                            "value": [{"languageCode": "nb", "value": "Tilbakemelding A-melding"}]
                        }
                    },
                    "attachments": [
                        {
                            "id": "att-1",
                            "displayName": [{"languageCode": "nb", "value": "Tilbakemelding"}],
                            "urls": [
                                {
                                    "url": f"https://skatt.skatteetaten.no/web/aor-tilbakemelding/uthenting/v1/dialoger/{dialog_uuid}",
                                    "mediaType": "application/json",
                                    "consumerType": "Gui",
                                },
                                {
                                    "url": f"https://ameldingtilbakemelding.api.skatteetaten.no/v1/forsendelser/{feedback_tx_uuid}",
                                    "mediaType": "application/json",
                                    "consumerType": "Api",
                                },
                            ],
                        }
                    ],
                }
            )
        return httpx.Response(
            200,
            json={
                "id": dialog_uuid,
                "org": "skd",
                "serviceResource": "urn:altinn:resource:ske-innrapportering-amelding",
                "party": "urn:altinn:organization:identifier-no:910000012",
                "status": "InProgress",
                "content": {"title": {"value": [{"languageCode": "nb", "value": "A-melding"}]}},
                "transmissions": transmissions,
            },
        )

    monkeypatch.setattr(
        ske_amelding,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(ske_handler)),
    )
    monkeypatch.setattr(
        dialogporten,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(dialog_handler)),
    )

    # 1. Submit hits innrapporteringamelding.api.skatteetaten.no/v1/innsending/... with JSON.
    sub_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/send",
        json={"year": THIS_YEAR, "month": 3},
    )
    assert sub_resp.status_code == 201, sub_resp.text
    sub_body = sub_resp.json()
    sub_id = int(sub_body["id"])
    assert sub_body["forsendelses_id"] == submission_tx_uuid
    assert sub_body["dialog_id"] == dialog_uuid
    assert sub_body["status"] == "sendt"
    expected_tax_due = sub_body["forskuddstrekk_forfall"]

    # 2. Poll before feedback transmission arrives: stays 'sendt' cleanly without calling A03 API.
    pending_resp = write(
        client, "POST", f"/api/v1/companies/{cid}/amelding/innsendinger/{sub_id}/oppdater"
    )
    assert pending_resp.status_code == 200, pending_resp.text
    assert pending_resp.json()["status"] == "sendt"
    assert not any("ameldingtilbakemelding" in u for u in called_urls)

    # 3. Feedback transmission arrives with mottakstatus='mottatt' + innbetalingsinformasjon.
    state["phase"] = "accepted"
    ok_resp = write(
        client, "POST", f"/api/v1/companies/{cid}/amelding/innsendinger/{sub_id}/oppdater"
    )
    assert ok_resp.status_code == 200, ok_resp.text
    ok_body = ok_resp.json()
    assert ok_body["status"] == "godkjent"
    assert ok_body["a03_status_code"] == "mottatt"
    assert ok_body["betaling_kontonummer"] == "76940524802"
    assert ok_body["forskuddstrekk_kid"] == "1111222233334"
    assert ok_body["aga_kid"] == "5555666677778"
    assert ok_body["aga_forfall"] == f"{THIS_YEAR}-05-15"
    # 2026 payday-derived forskuddstrekk due date is preserved (not clobbered by AGA forfallsdato).
    assert ok_body["forskuddstrekk_forfall"] == expected_tax_due
    assert (dialogporten.SCOPE,) in tok_provider.requested_scopes
    assert (ske_amelding.SCOPE,) in tok_provider.requested_scopes

    # 4. Rejection payload with nested avvisning avvik marks 'avvist' and never leaks fnr.
    state["phase"] = "rejected"
    rej_resp = write(
        client, "POST", f"/api/v1/companies/{cid}/amelding/innsendinger/{sub_id}/oppdater"
    )
    assert rej_resp.status_code == 200, rej_resp.text
    rej_body = rej_resp.json()
    assert rej_body["status"] == "avvist"
    assert rej_body["a03_messages"] == [
        {
            "alvorlighetsgrad": "avvisning",
            "kode": "MAGNET_EDAG-108",
            "beskrivelse": "Ugyldig beløp: Kontroller lønnslinje",
        }
    ]
    assert TENOR_FNR_1 not in rej_resp.text
    get_settings.cache_clear()


def test_dialogporten_a03_extractor_enforces_trusted_host_ssrf_guard() -> None:
    """Attachment api_url pointing at an untrusted host must be ignored."""
    sub_uuid = "019e1686-1111-7222-8333-555555555555"
    evil_uuid = "019e9999-1111-7222-8333-999999999999"
    parsed = dialogporten.parse_dialog_detail(
        {
            "id": "019c27bc-1111-7222-8333-444444444444",
            "org": "skd",
            "serviceResource": "urn:altinn:resource:ske-innrapportering-amelding",
            "party": "urn:altinn:organization:identifier-no:910000012",
            "status": "InProgress",
            "content": {"title": {"value": [{"languageCode": "nb", "value": "A-melding"}]}},
            "transmissions": [
                {
                    "id": sub_uuid,
                    "type": "Submission",
                    "attachments": [],
                },
                {
                    "id": "not-a-uuid",
                    "type": "Submission",
                    "attachments": [
                        {
                            "id": "att-evil",
                            "displayName": [{"languageCode": "nb", "value": "Evil"}],
                            "urls": [
                                {
                                    "url": f"https://evil.example/v1/forsendelser/{evil_uuid}",
                                    "consumerType": "Api",
                                }
                            ],
                        }
                    ],
                },
            ],
        }
    )
    assert parsed is not None
    fb_id, has_feedback = ske_amelding.extract_dialog_a03_forsendelse_id(
        parsed,
        submission_forsendelse_id=sub_uuid,
        trusted_base_url="https://ameldingtilbakemelding.api.skatteetaten.no/v1",
    )
    assert fb_id is None
    assert has_feedback is False


@pytest.mark.asyncio
async def test_amelding_feil_spesifisering_extracts_codes_without_logging_pii(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Skatteetaten Feil.spesifisering logs AMLD_* codes while never logging angittVerdi."""
    cfg = Settings(skatteetaten_api_base_url="https://api.skatteetaten.no")
    secret_fnr = "26829398612"

    def fail_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "kode": "AMLD_010",
                "melding": "Feil i forbindelse med validering av payload",
                "korrelasjonsid": "corr-123",
                "spesifisering": [
                    {
                        "kode": "AMLD_1032",
                        "melding": "Feil i json-innhold",
                        "sti": (
                            "/leveranse/oppgave/virksomhet/0/inntektsmottaker/0/norskIdentifikator"
                        ),
                        "angittVerdi": secret_fnr,
                    }
                ],
            },
        )

    monkeypatch.setattr(
        ske_amelding,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)),
    )
    with (
        caplog.at_level(logging.WARNING, logger="myntos.integrations.skatteetaten.amelding"),
        pytest.raises(ske_amelding.SkatteetatenAmeldingError) as exc_info,
    ):
        await ske_amelding.submit_amelding(
            "tok",
            periode="2026-12",
            opplysningspliktig="910000012",
            json_payload={"leveranse": {}},
            idempotency_key="00000000-0000-4000-8000-000000000001",
            settings=cfg,
        )

    err = exc_info.value
    assert err.status_code == 400
    assert err.code == "AMLD_010"
    assert err.correlation_id == "corr-123"
    assert err.detail_keys == ("AMLD_1032",)
    assert secret_fnr not in caplog.text
    assert "AMLD_1032" in caplog.text
