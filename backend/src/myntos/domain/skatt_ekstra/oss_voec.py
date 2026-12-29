"""EU OSS / VOEC B2C VAT summary and spreadsheet-safe CSV export.

Extracted from :mod:`myntos.domain.skatt_ekstra.mva_ekstra` and re-exported
there so all existing callers remain backwards compatible.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.faktura.totals import nok_restatement
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.ledger import posting
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.report_csv import _safe_text
from myntos.domain.skatt_ekstra._common import ZERO
from myntos.domain.skatt_ekstra.errors import InvalidProportionalVatError

#: All 27 EU member state ISO-3166 alpha-2 country codes for EU OSS reporting.
EU_MEMBER_STATES: frozenset[str] = frozenset(
    {
        "AT",
        "BE",
        "BG",
        "HR",
        "CY",
        "CZ",
        "DK",
        "EE",
        "FI",
        "FR",
        "DE",
        "GR",
        "HU",
        "IE",
        "IT",
        "LV",
        "LT",
        "LU",
        "MT",
        "NL",
        "PL",
        "PT",
        "RO",
        "SK",
        "SI",
        "ES",
        "SE",
    }
)


@dataclass(frozen=True)
class OssVoecCountryRow:
    country_code: str
    scheme: str  # "VOEC" | "EU_OSS" | "EXPORT_OTHER"
    vat_rate_percent: Decimal
    net_nok: Decimal
    vat_nok: Decimal
    gross_nok: Decimal
    invoice_count: int
    credit_note_count: int


@dataclass(frozen=True)
class OssVoecSummary:
    year: int
    quarter: int | None
    from_date: date
    to_date: date
    rows: tuple[OssVoecCountryRow, ...]
    total_voec_net_nok: Decimal
    total_voec_vat_nok: Decimal
    total_eu_oss_net_nok: Decimal
    total_eu_oss_vat_nok: Decimal
    total_other_export_net_nok: Decimal
    csv_content: str


def _quarter_date_range(year: int, quarter: int | None) -> tuple[date, date]:
    if not 2000 <= year <= 2100:
        raise InvalidProportionalVatError(f"ugyldig regnskapsår: {year}")
    if quarter is None:
        return date(year, 1, 1), date(year, 12, 31)
    if not 1 <= quarter <= 4:
        raise InvalidProportionalVatError("kvartal må være mellom 1 og 4 (eller tomt)")
    start_month = (quarter - 1) * 3 + 1
    end_month = start_month + 2
    if end_month == 12:
        end_day = date(year, 12, 31)
    else:
        end_day = date(year, end_month + 1, 1) - (date(2000, 1, 2) - date(2000, 1, 1))
    return date(year, start_month, 1), end_day


def classify_b2c_scheme(country_code: str) -> str:
    """Classify buyer country into VOEC (Norway), EU_OSS (EU-27), or EXPORT_OTHER."""
    code = country_code.strip().upper()
    if code == "NO":
        return "VOEC"
    if code in EU_MEMBER_STATES:
        return "EU_OSS"
    return "EXPORT_OTHER"


def render_oss_voec_csv(
    *, year: int, quarter: int | None, rows: tuple[OssVoecCountryRow, ...]
) -> str:
    """Render semicolon-delimited UTF-8 CSV for EU OSS / VOEC reporting."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\n")
    period_label = f"{year}-Q{quarter}" if quarter is not None else str(year)
    writer.writerow(
        [
            "Periode",
            "Ordning",
            "Landkode",
            "Mva-sats (%)",
            "Netto NOK",
            "Mva NOK",
            "Brutto NOK",
            "Antall fakturaer",
            "Antall kreditnotaer",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                period_label,
                _safe_text(row.scheme),
                _safe_text(row.country_code),
                f"{row.vat_rate_percent:.2f}",
                f"{row.net_nok:.2f}",
                f"{row.vat_nok:.2f}",
                f"{row.gross_nok:.2f}",
                str(row.invoice_count),
                str(row.credit_note_count),
            ]
        )
    return buf.getvalue()


async def compute_oss_voec_summary(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    quarter: int | None = None,
) -> OssVoecSummary:
    """Aggregate issued B2C sales documents by country and scheme (VOEC / EU OSS)."""
    from_date, to_date = _quarter_date_range(year, quarter)
    docs = list(
        await db.scalars(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines))
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
                SalesDocument.buyer_is_business.is_(False),
                SalesDocument.issue_date >= from_date,
                SalesDocument.issue_date <= to_date,
            )
            .order_by(SalesDocument.issue_date, SalesDocument.id)
        )
    )

    net_acc: dict[tuple[str, str, Decimal], Decimal] = defaultdict(lambda: ZERO)
    vat_acc: dict[tuple[str, str, Decimal], Decimal] = defaultdict(lambda: ZERO)
    inv_docs: dict[tuple[str, str, Decimal], set[int]] = defaultdict(set)
    cn_docs: dict[tuple[str, str, Decimal], set[int]] = defaultdict(set)

    for doc in docs:
        country = ((doc.buyer_country or "").strip() or "NO").upper()
        scheme = classify_b2c_scheme(country)
        sign = Decimal("-1") if doc.document_type is DocumentType.KREDITNOTA else Decimal("1")
        fx = (
            doc.exchange_rate
            if doc.currency_code != "NOK"
            and doc.exchange_rate is not None
            and doc.exchange_rate > ZERO
            else Decimal("1")
        )

        # Use document-level NOK restatement subtotals when available.
        computed = invoice_totals(doc)
        restated = nok_restatement(doc, computed)
        if restated is not None:
            for sub in restated.subtotals:
                rate_pct = (sub.rate * Decimal("100")).quantize(Decimal("0.01"))
                key = (country, scheme, rate_pct)
                net_acc[key] += sign * sub.taxable_amount_nok
                vat_acc[key] += sign * sub.tax_amount_nok
                if doc.document_type is DocumentType.KREDITNOTA:
                    cn_docs[key].add(doc.id)
                else:
                    inv_docs[key].add(doc.id)
            continue

        # For NOK invoices, also read from ``computed.subtotals`` so document-level
        # discounts (``document_discount_rate`` / ``document_discount_amount``) are
        # reflected accurately instead of summing raw undiscounted lines.
        for tax_sub in computed.subtotals:
            rate_pct = (tax_sub.rate * Decimal("100")).quantize(Decimal("0.01"))
            key = (country, scheme, rate_pct)
            net_nok = posting.quantize_money(tax_sub.taxable_amount * fx)
            vat_nok = posting.quantize_money(tax_sub.tax_amount * fx)
            net_acc[key] += sign * net_nok
            vat_acc[key] += sign * vat_nok
            if doc.document_type is DocumentType.KREDITNOTA:
                cn_docs[key].add(doc.id)
            else:
                inv_docs[key].add(doc.id)

    summary_rows: list[OssVoecCountryRow] = []
    for key in sorted(net_acc.keys(), key=lambda k: (k[1], k[0], -k[2])):
        country, scheme, rate_pct = key
        net_val = net_acc[key].quantize(Decimal("0.01"))
        vat_val = vat_acc[key].quantize(Decimal("0.01"))
        summary_rows.append(
            OssVoecCountryRow(
                country_code=country,
                scheme=scheme,
                vat_rate_percent=rate_pct,
                net_nok=net_val,
                vat_nok=vat_val,
                gross_nok=(net_val + vat_val).quantize(Decimal("0.01")),
                invoice_count=len(inv_docs[key]),
                credit_note_count=len(cn_docs[key]),
            )
        )

    rows_tuple = tuple(summary_rows)
    return OssVoecSummary(
        year=year,
        quarter=quarter,
        from_date=from_date,
        to_date=to_date,
        rows=rows_tuple,
        total_voec_net_nok=sum((r.net_nok for r in rows_tuple if r.scheme == "VOEC"), start=ZERO),
        total_voec_vat_nok=sum((r.vat_nok for r in rows_tuple if r.scheme == "VOEC"), start=ZERO),
        total_eu_oss_net_nok=sum(
            (r.net_nok for r in rows_tuple if r.scheme == "EU_OSS"), start=ZERO
        ),
        total_eu_oss_vat_nok=sum(
            (r.vat_nok for r in rows_tuple if r.scheme == "EU_OSS"), start=ZERO
        ),
        total_other_export_net_nok=sum(
            (r.net_nok for r in rows_tuple if r.scheme == "EXPORT_OTHER"), start=ZERO
        ),
        csv_content=render_oss_voec_csv(year=year, quarter=quarter, rows=rows_tuple),
    )
