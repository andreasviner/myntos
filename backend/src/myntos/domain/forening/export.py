"""Norwegian Excel CSV and Skatteetaten XML exports for Gaveinnberetning."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from xml.etree import ElementTree as ET

from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.forening.service import GiftReportSummary
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.report_csv import _encode_csv, _fmt_amount, _safe_text


def render_gaveinnberetning_csv(company: Company, summary: GiftReportSummary) -> bytes:
    """Export annual Gaveinnberetning donor summary as Norwegian Excel CSV."""
    org_row = (
        ["Organisasjon", _safe_text(company.name), "Org.nr.", _safe_text(company.orgnr)]
        if company.orgnr
        else ["Organisasjon", _safe_text(company.name)]
    )
    rows: list[list[str]] = [
        ["Gaveinnberetning (skatteloven § 6-50)"],
        org_row,
        ["Inntektsår", str(summary.financial_year)],
        [
            "Grenser",
            f"Minstegrense {_fmt_amount(summary.min_threshold_nok)} kr",
            f"Maks fradrag {_fmt_amount(summary.max_deduction_nok)} kr",
        ],
        [],
        [
            "Giver",
            "Org.nr. / maskert ID",
            "Antall gaver",
            "Totalt gitt (NOK)",
            "Kvalifiserer (>= 500 kr)",
            "Innberettes (NOK)",
            "Fradragsberettiget (maks 25 000 kr)",
            "Merknad",
        ],
    ]
    for donor in summary.donors:
        note = "Mangler ID for innberetning" if donor.missing_identifier_warning else ""
        rows.append(
            [
                _safe_text(donor.donor_name),
                _safe_text(donor.donor_id_masked or ""),
                str(donor.gift_count),
                _fmt_amount(donor.total_given_nok),
                "Ja" if donor.qualifies else "Nei",
                _fmt_amount(donor.reportable_amount_nok),
                _fmt_amount(donor.deductible_capped_nok),
                note,
            ]
        )
    rows.append([])
    rows.append(
        [
            "SUM",
            f"{summary.qualifying_donor_count} kvalifiserende givere",
            str(summary.total_gift_count),
            _fmt_amount(summary.total_gifts_nok),
            "",
            _fmt_amount(summary.total_reportable_nok),
            _fmt_amount(summary.total_deductible_capped_nok),
            "",
        ]
    )
    return _encode_csv(rows)


def render_gaveinnberetning_xml(company: Company, summary: GiftReportSummary) -> bytes:
    """Build annual Gaveinnberetning XML (qualifying donors >= 500 kr)."""
    orgnr = require_company_orgnr(company, feature="Gaveinnberetning (skatteloven § 6-50)")
    root = ET.Element(
        "melding",
        attrib={
            "skjema": "Gaveinnberetning",
            "xmlns": "urn:no:skatteetaten:fastsetting:grunnlagsdata:gaver:v1",
        },
    )
    leveranse = ET.SubElement(root, "leveranse")
    ET.SubElement(leveranse, "kildesystem").text = "Myntos"
    ET.SubElement(leveranse, "inntektsaar").text = str(summary.financial_year)

    oppgavegiver = ET.SubElement(leveranse, "oppgavegiver")
    ET.SubElement(oppgavegiver, "organisasjonsnummer").text = strip_illegal_xml_chars(orgnr)
    ET.SubElement(oppgavegiver, "navn").text = strip_illegal_xml_chars(company.name)

    gaver = ET.SubElement(leveranse, "gaver")
    reported_sum = 0
    deductible_sum = 0
    reported_count = 0
    for donor in summary.donors:
        if not donor.qualifies:
            continue
        reported_count += 1
        whole_given = int(
            donor.reportable_amount_nok.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        )
        whole_ded = int(donor.deductible_capped_nok.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        reported_sum += whole_given
        deductible_sum += whole_ded
        el = ET.SubElement(gaver, "gave")
        ET.SubElement(el, "giverNavn").text = strip_illegal_xml_chars(donor.donor_name)
        if donor.donor_id_masked:
            ET.SubElement(el, "giverId").text = strip_illegal_xml_chars(donor.donor_id_masked)
        ET.SubElement(el, "beloep").text = str(whole_given)
        ET.SubElement(el, "fradragsberettigetBeloep").text = str(whole_ded)

    oppsummering = ET.SubElement(leveranse, "oppsummering")
    ET.SubElement(oppsummering, "antallGivere").text = str(reported_count)
    ET.SubElement(oppsummering, "sumBeloep").text = str(reported_sum)
    ET.SubElement(oppsummering, "sumFradragsberettigetBeloep").text = str(deductible_sum)

    ET.indent(root, space="  ")
    body: bytes = ET.tostring(root, encoding="utf-8")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + body
