"""Canonical A02 JSON serializer for Skatteetaten's Innrapportering A-melding REST API.

Conforms to Skatteetaten's OpenAPI 3.0.3 specification
``skatteetaten/innrapportering-amelding-api`` (v0.1.2) for
``POST https://innrapporteringamelding.api.skatteetaten[-test].no/v1/innsending/{periode}/{opplysningspliktig}``.

Schema type invariants (verified against OpenAPI 3.0.3 ``0.1.2``):
- Root object carries lowercase ``"leveranse"`` (unlike A02 XML's ``<Leveranse>``).
- ``BeloepSomHeltall`` fields (``sumArbeidsgiveravgift``, ``sumForskuddstrekk``,
  ``sumForskuddstrekkPerLoennsutbetalingsdato[].beloep``, ``forskuddstrekk[].beloep``)
  are JSON integers (``int``), never floats or strings.
- ``BeloepSomDesimaltall``, ``Desimaltall``, and ``Grunnlagsprosent`` fields are
  JSON strings matching ``^-?[0-9]{1,12}(\\.[0-9]{1,5})?$`` (no floats anywhere).
- ``Boolsk`` fields (``utloeserArbeidsgiveravgift``, ``inngaarIGrunnlagForTrekk``)
  are JSON booleans (``bool``).
- ``virksomhet``, ``inntektsmottaker``, ``arbeidsforhold``, ``forskuddstrekk``,
  ``inntekt``, ``loennOgGodtgjoerelse``, ``tilskuddOgPremieTilPensjon``,
  ``fradragIGrunnlagetForSone``, and ``sumForskuddstrekkPerLoennsutbetalingsdato``
  are JSON arrays.

**GDPR:** The output JSON carries unmasked employee fødselsnumre and must NEVER
be logged or returned to agent API keys.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime
from typing import Any

from myntos import __version__
from myntos.amelding.builder import AmeldingPayload
from myntos.amelding.errors import InvalidAmeldingDataError
from myntos.amelding.xmlwriter import (
    _ORDINARY_OR_MARITIME_TYPES,
    _a02_aga_code,
    _check_finite_decimal,
    _fmt_amount,
    _fmt_rate_pct,
    _fmt_timestamp,
    _int_amount,
    _split_forskuddstrekk_ints,
    _validate_identifikator,
    _validate_norsk_identifikator,
    _validate_occupation_code,
)
from myntos.core.clock import utc_now
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn.models import EmploymentType


def _clean_str(value: str) -> str:
    return strip_illegal_xml_chars(value)


def build_a02_json(
    payload: AmeldingPayload,
    *,
    meldings_id: str,
    erstatter_meldings_id: str | None = None,
    leveringstidspunkt: datetime | None = None,
    spraak: str = "bokmaal",
) -> dict[str, Any]:
    """Serialize ``payload`` (built with ``include_fnr=True``) into OpenAPI 3.0.3 JSON."""
    if not payload.opplysningspliktig_orgnr:
        raise InvalidAmeldingDataError(
            "kan ikke generere A02 JSON uten organisasjonsnummer for opplysningspliktig"
        )
    if not payload.virksomhet_orgnr:
        raise InvalidAmeldingDataError(
            "kan ikke generere A02 JSON uten virksomhetsnummer (underenhet)"
        )

    clean_opplysningspliktig = _validate_norsk_identifikator(
        payload.opplysningspliktig_orgnr, 9, "opplysningspliktig"
    )
    clean_virksomhet = _validate_norsk_identifikator(payload.virksomhet_orgnr, 9, "virksomhet")
    clean_meldings_id = _validate_identifikator(meldings_id, "meldingsId")
    clean_erstatter_id = (
        _validate_identifikator(erstatter_meldings_id, "erstatterMeldingsId")
        if erstatter_meldings_id
        else None
    )

    betalingsinformasjon: dict[str, Any] = {}
    _check_finite_decimal(payload.total_forskuddstrekk)
    if payload.year < 2026 and (payload.total_forskuddstrekk > ZERO or payload.run_ids):
        betalingsinformasjon["sumForskuddstrekk"] = _int_amount(payload.total_forskuddstrekk)
    betalingsinformasjon["sumArbeidsgiveravgift"] = _int_amount(payload.total_aga)
    if payload.year >= 2026:
        per_payday = [
            {
                "loennsutbetalingsdato": payday_row.payday.isoformat(),
                "beloep": payday_int,
            }
            for payday_row in payload.forskuddstrekk_by_payday
            if (payday_int := _int_amount(payday_row.amount)) > 0
        ]
        if per_payday:
            betalingsinformasjon["sumForskuddstrekkPerLoennsutbetalingsdato"] = per_payday

    period_end = date(
        payload.year, payload.month, calendar.monthrange(payload.year, payload.month)[1]
    )
    mottakere: list[dict[str, Any]] = []
    for person in payload.inntektsmottakere:
        if not person.fnr_plain:
            raise InvalidAmeldingDataError(
                "kan ikke generere A02 JSON uten dekryptert fødselsnummer"
            )
        clean_fnr = _validate_norsk_identifikator(person.fnr_plain, 11, "fødselsnummer")
        mottaker: dict[str, Any] = {
            "norskIdentifikator": clean_fnr,
        }

        if person.arbeidsforhold:
            af_list: list[dict[str, Any]] = []
            for af in person.arbeidsforhold:
                is_pension = af.employment_type == EmploymentType.PENSJON.value
                is_ord_or_maritime = af.employment_type in _ORDINARY_OR_MARITIME_TYPES
                effective_end_date = (
                    af.end_date if af.end_date is not None and af.end_date <= period_end else None
                )
                af_obj: dict[str, Any] = {}
                if not is_pension:
                    af_obj["arbeidsforholdId"] = _validate_identifikator(
                        af.arbeidsforhold_id, "arbeidsforholdId"
                    )
                af_obj["typeArbeidsforhold"] = _clean_str(af.employment_type)
                if not is_pension:
                    af_obj["startdato"] = af.start_date.isoformat()
                    if effective_end_date is not None:
                        af_obj["sluttdato"] = effective_end_date.isoformat()
                if is_ord_or_maritime:
                    af_obj["antallTimerPerUkeSomEnFullStillingTilsvarer"] = _fmt_amount(
                        af.hours_per_week
                    )
                    af_obj["avloenningstype"] = _clean_str(af.remuneration_type)
                    af_obj["yrke"] = _validate_occupation_code(
                        af.occupation_code, af.arbeidsforhold_id, fmt="JSON"
                    )
                    af_obj["arbeidstidsordning"] = _clean_str(af.working_time_scheme)
                    af_obj["stillingsprosent"] = _fmt_amount(af.fte_percent)
                    if effective_end_date is not None and af.end_reason:
                        af_obj["aarsakTilSluttdato"] = _clean_str(af.end_reason)
                af_list.append(af_obj)
            mottaker["arbeidsforhold"] = af_list

        trekk_rows = _split_forskuddstrekk_ints(
            person.forskuddstrekk,
            person.extra_forskuddstrekk,
            year=payload.year,
        )
        if trekk_rows:
            trekk_list: list[dict[str, Any]] = []
            for trekk_desc, trekk_int in trekk_rows:
                entry: dict[str, Any] = {"beloep": trekk_int}
                if trekk_desc is not None:
                    entry["beskrivelse"] = trekk_desc
                trekk_list.append(entry)
            mottaker["forskuddstrekk"] = trekk_list

        if person.inntekter:
            inc_list: list[dict[str, Any]] = []
            for inc in person.inntekter:
                loenn_obj: dict[str, Any] = {
                    "beskrivelse": _clean_str(inc.beskrivelse),
                }
                if inc.antall is not None:
                    loenn_obj["antall"] = _fmt_amount(inc.antall)
                inc_list.append(
                    {
                        "fordel": _clean_str(inc.fordel),
                        "utloeserArbeidsgiveravgift": bool(inc.utloeser_arbeidsgiveravgift),
                        "inngaarIGrunnlagForTrekk": bool(inc.trekkpliktig),
                        "beloep": _fmt_amount(inc.beloep),
                        "loennsinntekt": loenn_obj,
                    }
                )
            mottaker["inntekt"] = inc_list

        mottakere.append(mottaker)

    loenn_aga = [
        {
            "beregningskodeForArbeidsgiveravgift": _clean_str(
                _a02_aga_code(aga_line.beregningsregel)
            ),
            "sone": _clean_str(aga_line.sone),
            "avgiftsgrunnlagBeloep": _fmt_amount(aga_line.wage_aga_basis),
            "prosentsatsForAvgiftsberegning": _fmt_rate_pct(aga_line.sats),
        }
        for aga_line in payload.arbeidsgiveravgift
        if _check_finite_decimal(aga_line.wage_aga_basis) != ZERO
    ]
    otp_aga = [
        {
            "beregningskodeForArbeidsgiveravgift": _clean_str(
                _a02_aga_code(aga_line.beregningsregel)
            ),
            "sone": _clean_str(aga_line.sone),
            "avgiftsgrunnlagBeloep": _fmt_amount(aga_line.otp_aga_basis),
            "prosentsatsForAvgiftsberegning": _fmt_rate_pct(aga_line.sats),
        }
        for aga_line in payload.arbeidsgiveravgift
        if _check_finite_decimal(aga_line.otp_aga_basis) != ZERO
    ]
    fradrag_aga = [
        {
            "beregningskodeForArbeidsgiveravgift": _clean_str(
                _a02_aga_code(nav_line.beregningsregel)
            ),
            "sone": _clean_str(nav_line.sone),
            "avgiftsfradragBeloep": _fmt_amount(-abs(nav_line.avgiftsgrunnlag)),
            "prosentsatsForAvgiftsberegning": _fmt_rate_pct(nav_line.sats),
        }
        for nav_line in payload.nav_refund_aga_lines
        if _check_finite_decimal(nav_line.avgiftsgrunnlag) > ZERO
    ]

    if not loenn_aga and not otp_aga and not fradrag_aga and payload.arbeidsgiveravgift:
        first = payload.arbeidsgiveravgift[0]
        loenn_aga.append(
            {
                "beregningskodeForArbeidsgiveravgift": _clean_str(
                    _a02_aga_code(first.beregningsregel)
                ),
                "sone": _clean_str(first.sone),
                "avgiftsgrunnlagBeloep": _fmt_amount(ZERO),
                "prosentsatsForAvgiftsberegning": _fmt_rate_pct(first.sats),
            }
        )

    aga_obj: dict[str, Any] = {}
    if loenn_aga:
        aga_obj["loennOgGodtgjoerelse"] = loenn_aga
    if otp_aga:
        aga_obj["tilskuddOgPremieTilPensjon"] = otp_aga
    if fradrag_aga:
        aga_obj["fradragIGrunnlagetForSone"] = fradrag_aga

    virksomhet_obj: dict[str, Any] = {
        "norskIdentifikator": clean_virksomhet,
    }
    if mottakere:
        virksomhet_obj["inntektsmottaker"] = mottakere
    if aga_obj:
        virksomhet_obj["arbeidsgiveravgift"] = aga_obj

    leveranse: dict[str, Any] = {
        "leveringstidspunkt": _fmt_timestamp(leveringstidspunkt or utc_now()),
        "kalendermaaned": payload.period,
        "kildesystem": _clean_str(f"Myntos {__version__}"[:255]),
        "meldingsId": clean_meldings_id,
        "opplysningspliktig": {
            "norskIdentifikator": clean_opplysningspliktig,
        },
        "oppgave": {
            "betalingsinformasjon": betalingsinformasjon,
            "virksomhet": [virksomhet_obj],
        },
    }
    if clean_erstatter_id is not None:
        leveranse["erstatterMeldingsId"] = clean_erstatter_id
    if spraak in ("bokmaal", "nynorsk", "engelsk"):
        leveranse["spraakForTilbakemelding"] = spraak

    return {"leveranse": leveranse}
