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

import re
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from xml.etree import ElementTree as ET

from myntos import __version__
from myntos.amelding.builder import AmeldingPayload
from myntos.amelding.errors import InvalidAmeldingDataError
from myntos.core.clock import utc_now
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn.models import EmploymentType

AMELDING_NAMESPACE = "urn:ske:fastsetting:innsamling:a-meldingen:v2_3"

# RestriksjonIdentifikator in a-meldingen_v2_3.xsd (maxLength 150, ASCII id chars).
_IDENTIFIKATOR_RE = re.compile(r"^[0-9a-zA-Z_.-]{1,150}$")

# Mapping from Myntos internal AGA rule names to Skatteetaten's F197 code list
# (BeregningskodeForArbeidsgiveravgift).
_A02_AGA_RULE_CODES: dict[str, str] = {
    "generelleNaeringer": "generelleNaeringer",
    "landbruk": "jordOgSkogbrukFiskeri",
}


def _sub(parent: ET.Element, tag: str, text: str | None = None) -> ET.Element:
    elem = ET.SubElement(parent, tag)
    if text is not None:
        elem.text = strip_illegal_xml_chars(text)
    return elem


def _fmt_amount(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"


def _fmt_int_amount(value: Decimal) -> str:
    """Format a ``BeloepSomHeltall`` (``xsd:integer``) with no fractional digits."""
    return str(int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)))


def _fmt_rate_pct(rate: Decimal) -> str:
    """Format AGA percentage rate matching Skatteetaten's F197 table (``0`` or ``14.1``)."""
    pct = (rate * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    if pct == ZERO:
        return "0"
    return f"{pct:.1f}"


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
    _sub(opplysningspliktig, "norskIdentifikator", payload.opplysningspliktig_orgnr)

    oppgave = _sub(leveranse, "oppgave")

    # Betalingsinformasjon precedes virksomhet in JuridiskEntitet.
    # From 2026-01, Skatteetaten replaced sumForskuddstrekk with per-payday
    # sumForskuddstrekkPerLoennsutbetalingsdato (rules F173-2 and F522).
    betaling = _sub(oppgave, "betalingsinformasjon")
    if payload.year < 2026 and (payload.total_forskuddstrekk > ZERO or payload.run_ids):
        _sub(betaling, "sumForskuddstrekk", _fmt_int_amount(payload.total_forskuddstrekk))
    _sub(betaling, "sumArbeidsgiveravgift", _fmt_int_amount(payload.total_aga))
    if payload.year >= 2026:
        for payday_row in payload.forskuddstrekk_by_payday:
            if payday_row.amount > ZERO:
                per_day = _sub(betaling, "sumForskuddstrekkPerLoennsutbetalingsdato")
                _sub(per_day, "loennsutbetalingsdato", payday_row.payday.isoformat())
                _sub(per_day, "beloep", _fmt_int_amount(payday_row.amount))

    virksomhet = _sub(oppgave, "virksomhet")
    _sub(virksomhet, "norskIdentifikator", payload.virksomhet_orgnr)

    for person in payload.inntektsmottakere:
        if not person.fnr_plain:
            raise InvalidAmeldingDataError(
                "kan ikke generere A02 XML uten dekryptert fødselsnummer"
            )
        mottaker = _sub(virksomhet, "inntektsmottaker")
        # Per rules F180C/F180D, Norwegian recipients carry only norskIdentifikator;
        # identifiserendeInformasjon is reserved for international identifiers.
        _sub(mottaker, "norskIdentifikator", person.fnr_plain)

        for af in person.arbeidsforhold:
            af_el = _sub(mottaker, "arbeidsforhold")
            _sub(
                af_el,
                "arbeidsforholdId",
                _validate_identifikator(af.arbeidsforhold_id, "arbeidsforholdId"),
            )
            _sub(af_el, "typeArbeidsforhold", af.employment_type)
            _sub(af_el, "startdato", af.start_date.isoformat())
            if af.end_date is not None:
                _sub(af_el, "sluttdato", af.end_date.isoformat())
            _sub(af_el, "antallTimerPerUkeSomEnFullStillingTilsvarer", f"{af.hours_per_week:.2f}")
            _sub(af_el, "avloenningstype", af.remuneration_type)
            if af.occupation_code:
                _sub(af_el, "yrke", af.occupation_code)
            elif af.employment_type in (
                EmploymentType.ORDINAERT.value,
                EmploymentType.MARITIMT.value,
            ):
                raise InvalidAmeldingDataError(
                    "kan ikke generere A02 XML uten yrkeskode (STYRK-98) for arbeidsforhold "
                    f"{af.arbeidsforhold_id}"
                )
            _sub(af_el, "arbeidstidsordning", af.working_time_scheme)
            _sub(af_el, "stillingsprosent", f"{af.fte_percent:.2f}")
            if af.end_date is not None and af.end_reason:
                _sub(af_el, "aarsakTilSluttdato", af.end_reason)

        # In Inntektsmottaker, forskuddstrekk MUST precede inntekt and uses integer
        # amounts (BeloepSomHeltall) with negative sign (formater-v2.3 row 651).
        if person.forskuddstrekk != ZERO:
            total_pos = abs(person.forskuddstrekk)
            extra_pos = min(person.extra_forskuddstrekk, total_pos)
            if payload.year >= 2025 and extra_pos > ZERO:
                ordinary_pos = total_pos - extra_pos
                if ordinary_pos > ZERO:
                    ord_el = _sub(mottaker, "forskuddstrekk")
                    _sub(ord_el, "beskrivelse", "ordinaert")
                    _sub(ord_el, "beloep", _fmt_int_amount(-ordinary_pos))
                ext_el = _sub(mottaker, "forskuddstrekk")
                _sub(ext_el, "beskrivelse", "frivillig")
                _sub(ext_el, "beloep", _fmt_int_amount(-extra_pos))
            else:
                trekk_el = _sub(mottaker, "forskuddstrekk")
                _sub(trekk_el, "beloep", _fmt_int_amount(person.forskuddstrekk))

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
        if aga_line.wage_aga_basis != ZERO:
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
        if aga_line.otp_aga_basis > ZERO:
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
        if nav_line.avgiftsgrunnlag > ZERO:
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
