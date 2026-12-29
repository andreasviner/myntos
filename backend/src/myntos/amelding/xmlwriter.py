"""Canonical A02 XML writer for Norwegian A-melding (version 2.3).

Produces UTF-8 XML validated against Skatteetaten's official
``a-meldingen_v2_3.xsd`` (``urn:ske:fastsetting:innsamling:a-meldingen:v2_3``):

- ``<melding xmlns="urn:ske:fastsetting:innsamling:a-meldingen:v2_3">``
  - ``<Leveranse>`` (capital ``L`` per ``EDAG_M``) in strict XSD sequence:
    ``leveringstidspunkt``, ``kalendermaaned``, ``kildesystem``, optional
    ``erstatterMeldingsId``, ``meldingsId``, ``opplysningspliktig``, ``oppgave``.
  - ``<oppgave>`` (``JuridiskEntitet``):
    - ``<betalingsinformasjon>`` before ``<virksomhet>`` with whole-kroner
      (``BeloepSomHeltall`` / ``xsd:integer``) totals: ``sumArbeidsgiveravgift``,
      and ``sumForskuddstrekkPerLoennsutbetalingsdato`` for periods ``>= 2026-01``
      (Skatteetaten rules F173-2 / F522) or ``sumForskuddstrekk`` for ``< 2026-01``.
    - ``<virksomhet>`` (9-digit underenhet orgnr):
      - each ``<inntektsmottaker>`` with ``norskIdentifikator``,
        ``arbeidsforhold``, ``forskuddstrekk`` (strictly before ``inntekt`` with
        negative integer ``beloep``), and ``inntekt`` (``fordel`` on ``inntekt``,
        followed by ``utloeserArbeidsgiveravgift``, ``inngaarIGrunnlagForTrekk``,
        ``beloep``, and ``loennsinntekt``).
      - ``<arbeidsgiveravgift>`` inside ``<virksomhet>`` with
        ``loennOgGodtgjoerelse``, ``tilskuddOgPremieTilPensjon``, and negative
        ``fradragIGrunnlagetForSone``.

**GDPR:** The output XML carries unmasked employee fødselsnumre and must NEVER
be logged or returned to agent API keys.
"""

from __future__ import annotations

import calendar
import re
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from xml.etree import ElementTree as ET

from myntos import __version__
from myntos.amelding.builder import AmeldingPayload
from myntos.amelding.errors import InvalidAmeldingDataError
from myntos.core.clock import utc_now
from myntos.core.xml_safe import append_subelement as _sub
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ZERO
from myntos.domain.lonn.models import EmploymentType

AMELDING_NAMESPACE = "urn:ske:fastsetting:innsamling:a-meldingen:v2_3"

# RestriksjonIdentifikator in a-meldingen_v2_3.xsd (maxLength 150, ASCII id chars).
_IDENTIFIKATOR_RE = re.compile(r"^[0-9a-zA-Z_.-]{1,150}\Z")
_OCCUPATION_RE = re.compile(r"^[0-9]{7}\Z")

# Employment types that carry ordinary/maritime work-schedule & occupation fields.
_ORDINARY_OR_MARITIME_TYPES: frozenset[str] = frozenset(
    {
        EmploymentType.ORDINAERT.value,
        EmploymentType.MARITIMT.value,
    }
)

# Mapping from Myntos internal AGA rule names to Skatteetaten's F197 code list
# (BeregningskodeForArbeidsgiveravgift).
_A02_AGA_RULE_CODES: dict[str, str] = {
    "generelleNaeringer": "generelleNaeringer",
    "landbruk": "jordOgSkogbrukFiskeri",
}


def _check_finite_decimal(value: Decimal) -> Decimal:
    """Reject non-finite or extreme-exponent Decimals before quantization."""
    if not value.is_finite() or abs(value.adjusted()) > MAX_DECIMAL_EXPONENT:
        raise InvalidAmeldingDataError("beløp på a-melding må være et gyldig tall")
    return value


def _fmt_amount(value: Decimal) -> str:
    checked = _check_finite_decimal(value)
    return f"{checked.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"


def _int_amount(value: Decimal) -> int:
    """Round a ``Decimal`` amount to a whole-kroner ``BeloepSomHeltall`` integer."""
    checked = _check_finite_decimal(value)
    return int(checked.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _fmt_int_amount(value: Decimal) -> str:
    """Format a ``BeloepSomHeltall`` (``xsd:integer``) with no fractional digits."""
    return str(_int_amount(value))


def _validate_norsk_identifikator(value: str, expected_digits: int, field_name: str) -> str:
    """Validate a 9-digit orgnr or 11-digit fødselsnummer without echoing sensitive values."""
    cleaned = value.strip()
    if len(cleaned) != expected_digits or not cleaned.isascii() or not cleaned.isdigit():
        raise InvalidAmeldingDataError(
            f"ugyldig {field_name} for a-melding: må bestå av nøyaktig {expected_digits} siffer"
        )
    return cleaned


def _split_forskuddstrekk_ints(
    forskuddstrekk: Decimal,
    extra_forskuddstrekk: Decimal,
    *,
    year: int,
) -> list[tuple[str | None, int]]:
    """Split recipient withholding into whole-kroner ``(beskrivelse, beloep)`` rows.

    Rounds the total first and derives ``ordinaert = total - frivillig`` so the
    emitted integer kroner always sum identically to the rounded total and never
    emit bogus ``0``-kr entries.
    """
    _check_finite_decimal(forskuddstrekk)
    _check_finite_decimal(extra_forskuddstrekk)
    if forskuddstrekk == ZERO:
        return []
    total_int = _int_amount(forskuddstrekk)
    if total_int == 0:
        return []
    if total_int < 0 and year >= 2025 and extra_forskuddstrekk > ZERO:
        total_pos = -total_int
        extra_int = min(_int_amount(extra_forskuddstrekk), total_pos)
        if extra_int > 0:
            ordinary_int = total_pos - extra_int
            rows: list[tuple[str | None, int]] = []
            if ordinary_int > 0:
                rows.append(("ordinaert", -ordinary_int))
            rows.append(("frivillig", -extra_int))
            return rows
    return [(None, total_int)]


def _fmt_rate_pct(rate: Decimal) -> str:
    """Format AGA percentage rate matching Skatteetaten's F197 table (``0`` or ``14.1``)."""
    checked = _check_finite_decimal(rate)
    pct = (checked * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    if pct == ZERO:
        return "0"
    return f"{pct:.1f}"


def _validate_occupation_code(
    value: str | None, arbeidsforhold_id: str, *, fmt: str = "XML"
) -> str:
    """Validate a 7-digit STYRK-98 occupation code for ordinary/maritime employments."""
    cleaned = (value or "").strip()
    if not _OCCUPATION_RE.match(cleaned):
        raise InvalidAmeldingDataError(
            f"kan ikke generere A02 {fmt} uten yrkeskode (STYRK-98) for arbeidsforhold "
            f"{arbeidsforhold_id}"
        )
    return cleaned


def _fmt_timestamp(ts: datetime) -> str:
    utc_ts = ts.astimezone(UTC) if ts.tzinfo is not None else ts.replace(tzinfo=UTC)
    return utc_ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def _a02_aga_code(rule: str) -> str:
    return _A02_AGA_RULE_CODES.get(rule, rule)


def _validate_identifikator(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not _IDENTIFIKATOR_RE.match(cleaned):
        raise InvalidAmeldingDataError(
            f"ugyldig {field_name} for a-melding: kan kun inneholde tegnene a-z, A-Z, 0-9, "
            "punktum, bindestrek og understrek (maks 150 tegn)"
        )
    return cleaned


def build_a02_xml(
    payload: AmeldingPayload,
    *,
    meldings_id: str,
    erstatter_meldings_id: str | None = None,
    leveringstidspunkt: datetime | None = None,
) -> str:
    """Serialize ``payload`` (built with ``include_fnr=True``) into A-melding v2.3 XML."""
    if not payload.opplysningspliktig_orgnr:
        raise InvalidAmeldingDataError(
            "kan ikke generere A02 XML uten organisasjonsnummer for opplysningspliktig"
        )
    if not payload.virksomhet_orgnr:
        raise InvalidAmeldingDataError(
            "kan ikke generere A02 XML uten virksomhetsnummer (underenhet)"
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

    root = ET.Element("melding", {"xmlns": AMELDING_NAMESPACE})
    leveranse = _sub(root, "Leveranse")
    _sub(leveranse, "leveringstidspunkt", _fmt_timestamp(leveringstidspunkt or utc_now()))
    _sub(leveranse, "kalendermaaned", payload.period)
    _sub(leveranse, "kildesystem", f"Myntos {__version__}"[:255])
    if clean_erstatter_id is not None:
        _sub(leveranse, "erstatterMeldingsId", clean_erstatter_id)
    _sub(leveranse, "meldingsId", clean_meldings_id)

    opplysningspliktig = _sub(leveranse, "opplysningspliktig")
    _sub(opplysningspliktig, "norskIdentifikator", clean_opplysningspliktig)

    oppgave = _sub(leveranse, "oppgave")

    # Betalingsinformasjon precedes virksomhet in JuridiskEntitet.
    # From 2026-01, Skatteetaten replaced sumForskuddstrekk with per-payday
    # sumForskuddstrekkPerLoennsutbetalingsdato (rules F173-2 and F522).
    betaling = _sub(oppgave, "betalingsinformasjon")
    _check_finite_decimal(payload.total_forskuddstrekk)
    if payload.year < 2026 and (payload.total_forskuddstrekk > ZERO or payload.run_ids):
        _sub(betaling, "sumForskuddstrekk", _fmt_int_amount(payload.total_forskuddstrekk))
    _sub(betaling, "sumArbeidsgiveravgift", _fmt_int_amount(payload.total_aga))
    if payload.year >= 2026:
        for payday_row in payload.forskuddstrekk_by_payday:
            payday_int = _int_amount(payday_row.amount)
            if payday_int > 0:
                per_day = _sub(betaling, "sumForskuddstrekkPerLoennsutbetalingsdato")
                _sub(per_day, "loennsutbetalingsdato", payday_row.payday.isoformat())
                _sub(per_day, "beloep", str(payday_int))

    virksomhet = _sub(oppgave, "virksomhet")
    _sub(virksomhet, "norskIdentifikator", clean_virksomhet)
    period_end = date(
        payload.year, payload.month, calendar.monthrange(payload.year, payload.month)[1]
    )

    for person in payload.inntektsmottakere:
        if not person.fnr_plain:
            raise InvalidAmeldingDataError(
                "kan ikke generere A02 XML uten dekryptert fødselsnummer"
            )
        clean_fnr = _validate_norsk_identifikator(person.fnr_plain, 11, "fødselsnummer")
        mottaker = _sub(virksomhet, "inntektsmottaker")
        # Per rules F180C/F180D, Norwegian recipients carry only norskIdentifikator;
        # identifiserendeInformasjon is reserved for international identifiers.
        _sub(mottaker, "norskIdentifikator", clean_fnr)

        for af in person.arbeidsforhold:
            af_el = _sub(mottaker, "arbeidsforhold")
            is_pension = af.employment_type == EmploymentType.PENSJON.value
            is_ord_or_maritime = af.employment_type in _ORDINARY_OR_MARITIME_TYPES
            effective_end_date = (
                af.end_date if af.end_date is not None and af.end_date <= period_end else None
            )
            if not is_pension:
                _sub(
                    af_el,
                    "arbeidsforholdId",
                    _validate_identifikator(af.arbeidsforhold_id, "arbeidsforholdId"),
                )
            _sub(af_el, "typeArbeidsforhold", af.employment_type)
            if not is_pension:
                _sub(af_el, "startdato", af.start_date.isoformat())
                if effective_end_date is not None:
                    _sub(af_el, "sluttdato", effective_end_date.isoformat())
            if is_ord_or_maritime:
                _sub(
                    af_el,
                    "antallTimerPerUkeSomEnFullStillingTilsvarer",
                    _fmt_amount(af.hours_per_week),
                )
                _sub(af_el, "avloenningstype", af.remuneration_type)
                _sub(
                    af_el,
                    "yrke",
                    _validate_occupation_code(af.occupation_code, af.arbeidsforhold_id, fmt="XML"),
                )
                _sub(af_el, "arbeidstidsordning", af.working_time_scheme)
                _sub(af_el, "stillingsprosent", _fmt_amount(af.fte_percent))
                if effective_end_date is not None and af.end_reason:
                    _sub(af_el, "aarsakTilSluttdato", af.end_reason)

        # In Inntektsmottaker, forskuddstrekk MUST precede inntekt and uses integer
        # amounts (BeloepSomHeltall) with negative sign (formater-v2.3 row 651).
        for trekk_desc, trekk_int in _split_forskuddstrekk_ints(
            person.forskuddstrekk,
            person.extra_forskuddstrekk,
            year=payload.year,
        ):
            trekk_el = _sub(mottaker, "forskuddstrekk")
            if trekk_desc is not None:
                _sub(trekk_el, "beskrivelse", trekk_desc)
            _sub(trekk_el, "beloep", str(trekk_int))

        for inc in person.inntekter:
            inc_el = _sub(mottaker, "inntekt")
            _sub(inc_el, "fordel", inc.fordel)
            _sub(
                inc_el,
                "utloeserArbeidsgiveravgift",
                "true" if inc.utloeser_arbeidsgiveravgift else "false",
            )
            _sub(
                inc_el,
                "inngaarIGrunnlagForTrekk",
                "true" if inc.trekkpliktig else "false",
            )
            _sub(inc_el, "beloep", _fmt_amount(inc.beloep))
            loenn_el = _sub(inc_el, "loennsinntekt")
            _sub(loenn_el, "beskrivelse", inc.beskrivelse)
            if inc.antall is not None:
                _sub(loenn_el, "antall", _fmt_amount(inc.antall))

    # Employer national insurance (arbeidsgiveravgift) lives inside <virksomhet>,
    # after <inntektsmottaker>, with separate gross wage/OTP basis elements and
    # negative fradragIGrunnlagetForSone for NAV refunds (rule F183B).
    aga_group = _sub(virksomhet, "arbeidsgiveravgift")
    emitted_wage_or_otp = False
    for aga_line in payload.arbeidsgiveravgift:
        if _check_finite_decimal(aga_line.wage_aga_basis) != ZERO:
            wage_el = _sub(aga_group, "loennOgGodtgjoerelse")
            _sub(
                wage_el,
                "beregningskodeForArbeidsgiveravgift",
                _a02_aga_code(aga_line.beregningsregel),
            )
            _sub(wage_el, "sone", aga_line.sone)
            _sub(wage_el, "avgiftsgrunnlagBeloep", _fmt_amount(aga_line.wage_aga_basis))
            _sub(wage_el, "prosentsatsForAvgiftsberegning", _fmt_rate_pct(aga_line.sats))
            emitted_wage_or_otp = True

    for aga_line in payload.arbeidsgiveravgift:
        if _check_finite_decimal(aga_line.otp_aga_basis) != ZERO:
            otp_el = _sub(aga_group, "tilskuddOgPremieTilPensjon")
            _sub(
                otp_el,
                "beregningskodeForArbeidsgiveravgift",
                _a02_aga_code(aga_line.beregningsregel),
            )
            _sub(otp_el, "sone", aga_line.sone)
            _sub(otp_el, "avgiftsgrunnlagBeloep", _fmt_amount(aga_line.otp_aga_basis))
            _sub(otp_el, "prosentsatsForAvgiftsberegning", _fmt_rate_pct(aga_line.sats))
            emitted_wage_or_otp = True

    if not emitted_wage_or_otp and not payload.nav_refund_aga_lines and payload.arbeidsgiveravgift:
        first = payload.arbeidsgiveravgift[0]
        zero_el = _sub(aga_group, "loennOgGodtgjoerelse")
        _sub(zero_el, "beregningskodeForArbeidsgiveravgift", _a02_aga_code(first.beregningsregel))
        _sub(zero_el, "sone", first.sone)
        _sub(zero_el, "avgiftsgrunnlagBeloep", _fmt_amount(ZERO))
        _sub(zero_el, "prosentsatsForAvgiftsberegning", _fmt_rate_pct(first.sats))

    for nav_line in payload.nav_refund_aga_lines:
        if _check_finite_decimal(nav_line.avgiftsgrunnlag) > ZERO:
            ref_el = _sub(aga_group, "fradragIGrunnlagetForSone")
            _sub(
                ref_el,
                "beregningskodeForArbeidsgiveravgift",
                _a02_aga_code(nav_line.beregningsregel),
            )
            _sub(ref_el, "sone", nav_line.sone)
            # Negative refund deduction basis per Skatteetaten formater-v2.3 row 242 / F183B.
            _sub(ref_el, "avgiftsfradragBeloep", _fmt_amount(-abs(nav_line.avgiftsgrunnlag)))
            _sub(ref_el, "prosentsatsForAvgiftsberegning", _fmt_rate_pct(nav_line.sats))

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")
