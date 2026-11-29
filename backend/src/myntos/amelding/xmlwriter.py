"""Canonical A02 XML writer for Norwegian A-melding.

Produces UTF-8 XML matching Skatteetaten's A-melding A02 structure:
- ``<melding xmlns="urn:no:skatteetaten:fastsetting:innrapportering:amelding:v1">``
- ``<leveranse>`` with ``<kildesystem>Myntos</kildesystem>`` and
  ``<kalendermaaned>YYYY-MM</kalendermaaned>``,
  ``<opplysningspliktig>`` (main unit orgnr), and ``<oppgave>`` containing:
  - ``<virksomhet>`` (9-digit underenhet orgnr) with each ``<inntektsmottaker>``
    (``norskIdentifikator``, ``arbeidsforhold``, ``inntekt``, negative ``forskuddstrekk``),
  - ``<arbeidsgiveravgift>`` aggregated per AGA zone.
- ``<forskuddstrekk><beloep>`` is strictly negative per Skatteetaten's A02 rules.

**GDPR:** The output XML carries unmasked employee fødselsnumre and must NEVER
be logged or returned to agent API keys.
"""

from __future__ import annotations

from decimal import Decimal
from xml.etree import ElementTree as ET

from myntos import __version__
from myntos.amelding.builder import AmeldingPayload
from myntos.amelding.errors import InvalidAmeldingDataError
from myntos.domain.ledger.posting import ZERO

AMELDING_NAMESPACE = "urn:no:skatteetaten:fastsetting:innrapportering:amelding:v1"


def _sub(parent: ET.Element, tag: str, text: str | None = None) -> ET.Element:
    elem = ET.SubElement(parent, tag)
    if text is not None:
        elem.text = text
    return elem


def _fmt_amount(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01')):.2f}"


def _fmt_rate_pct(rate: Decimal) -> str:
    return f"{(rate * Decimal('100')).quantize(Decimal('0.1')):.1f}"


def build_a02_xml(
    payload: AmeldingPayload,
    *,
    leveranse_referanse: str,
    erstatningsmelding: bool = False,
) -> str:
    """Serialize ``payload`` (built with ``include_fnr=True``) into canonical A02 XML."""
    if not payload.virksomhet_orgnr:
        raise InvalidAmeldingDataError(
            "kan ikke generere A02 XML uten virksomhetsnummer (underenhet)"
        )

    root = ET.Element("melding", {"xmlns": AMELDING_NAMESPACE})
    leveranse = _sub(root, "leveranse")
    _sub(leveranse, "kildesystem", f"Myntos {__version__}")
    _sub(leveranse, "oppgavegiversLeveranseReferanse", leveranse_referanse)
    _sub(leveranse, "kalendermaaned", payload.period)
    if erstatningsmelding:
        _sub(leveranse, "erstatningsmelding", "true")

    opplysningspliktig = _sub(leveranse, "opplysningspliktig")
    _sub(opplysningspliktig, "norskIdentifikator", payload.opplysningspliktig_orgnr)

    oppgave = _sub(leveranse, "oppgave")
    virksomhet = _sub(oppgave, "virksomhet")
    _sub(virksomhet, "norskIdentifikator", payload.virksomhet_orgnr)

    for person in payload.inntektsmottakere:
        if not person.fnr_plain:
            raise InvalidAmeldingDataError(
                "kan ikke generere A02 XML uten dekryptert fødselsnummer"
            )
        mottaker = _sub(virksomhet, "inntektsmottaker")
        _sub(mottaker, "norskIdentifikator", person.fnr_plain)
        _sub(mottaker, "identifiserendeInformasjon")
        info = mottaker.find("identifiserendeInformasjon")
        assert info is not None  # noqa: S101
        _sub(info, "navn", person.full_name)

        for af in person.arbeidsforhold:
            af_el = _sub(mottaker, "arbeidsforhold")
            _sub(af_el, "arbeidsforholdId", af.arbeidsforhold_id)
            _sub(af_el, "typeArbeidsforhold", af.employment_type)
            _sub(af_el, "startdato", af.start_date.isoformat())
            if af.end_date is not None:
                _sub(af_el, "sluttdato", af.end_date.isoformat())
                if af.end_reason:
                    _sub(af_el, "aarsakTilSluttdato", af.end_reason)
            _sub(af_el, "antallTimerPrUkeSomEnFullStillingTilsvarer", f"{af.hours_per_week:.2f}")
            _sub(af_el, "avloenningstype", af.remuneration_type)
            _sub(af_el, "arbeidstidsordning", af.working_time_scheme)
            _sub(af_el, "yrke", af.occupation_code)
            _sub(af_el, "stillingsprosent", f"{af.fte_percent:.2f}")

        for inc in person.inntekter:
            inc_el = _sub(mottaker, "inntekt")
            _sub(inc_el, "beloep", _fmt_amount(inc.beloep))
            _sub(
                inc_el,
                "utloeserArbeidsgiveravgift",
                "true" if inc.utloeser_arbeidsgiveravgift else "false",
            )
            _sub(
                inc_el,
                "inngaarIGrunnlagForFeriepenger",
                "true" if inc.inngaar_i_feriepengegrunnlag else "false",
            )
            _sub(
                inc_el,
                "inngaarIGrunnlagForTrekk",
                "true" if inc.trekkpliktig else "false",
            )
            loenn_el = _sub(inc_el, "loennsinntekt")
            _sub(loenn_el, "beskrivelse", inc.beskrivelse)
            _sub(loenn_el, "fordel", inc.fordel)
            if inc.antall is not None:
                _sub(loenn_el, "antall", _fmt_amount(inc.antall))

        if person.forskuddstrekk != ZERO:
            trekk_el = _sub(mottaker, "forskuddstrekk")
            # Negative amount per Skatteetaten A-melding specification!
            _sub(trekk_el, "beloep", _fmt_amount(person.forskuddstrekk))

    # Employer national insurance (arbeidsgiveravgift) per zone, plus any NAV refund
    # AGA reduction booked in the month.
    aga_group = _sub(oppgave, "arbeidsgiveravgift")
    for aga_line in payload.arbeidsgiveravgift:
        zone_el = _sub(aga_group, "avgiftPerSone")
        _sub(zone_el, "sone", aga_line.sone)
        _sub(zone_el, "beregningsregel", aga_line.beregningsregel)
        _sub(zone_el, "avgiftsgrunnlag", _fmt_amount(aga_line.avgiftsgrunnlag))
        _sub(zone_el, "prosentsats", _fmt_rate_pct(aga_line.sats))
        _sub(zone_el, "beregnetAvgift", _fmt_amount(aga_line.beregnet_avgift))
    for nav_line in payload.nav_refund_aga_lines:
        ref_el = _sub(aga_group, "refusjonArbeidsgiveravgift")
        _sub(ref_el, "sone", nav_line.sone)
        _sub(ref_el, "avgiftsgrunnlag", _fmt_amount(nav_line.avgiftsgrunnlag))
        _sub(ref_el, "prosentsats", _fmt_rate_pct(nav_line.sats))
        _sub(ref_el, "refundertAvgift", _fmt_amount(nav_line.refundert_avgift))

    # Summary totals block (leveranseoppsummering)
    summary = _sub(oppgave, "oppsummering")
    _sub(summary, "sumLoenn", _fmt_amount(payload.total_gross))
    _sub(
        summary,
        "sumForskuddstrekk",
        _fmt_amount(-payload.total_forskuddstrekk if payload.total_forskuddstrekk > ZERO else ZERO),
    )
    _sub(summary, "sumArbeidsgiveravgiftsgrunnlag", _fmt_amount(payload.total_aga_basis))
    _sub(summary, "sumArbeidsgiveravgift", _fmt_amount(payload.total_aga))

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")
