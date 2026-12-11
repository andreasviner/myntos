"""Proportional input VAT, MVA compensation, EU OSS/VOEC, and per-næring/kommune assets.

Four specialized Norwegian VAT and tax-reporting helpers:

1. **Proportional input VAT (forholdsmessig fradrag, mval § 8-2)**: splits a
   gross shared purchase into deductible net + input VAT (codes 1/11/13) and a
   non-deductible gross share (code 0) in one balanced ``BILAG`` voucher.
2. **MVA compensation (merverdiavgiftskompensasjon)**: computes eligible input
   VAT compensation per two-month term or calendar year and exports structured
   Skatteetaten-aligned ``kompensasjon`` XML alongside JSON totals.
3. **EU OSS / VOEC B2C summary**: aggregates issued consumer invoices and credit
   notes by buyer country code (``NO`` VOEC vs EU-27 OSS vs non-EU exports) into
   quarterly/yearly totals and CSV export.
4. **Per-næring / per-kommune fixed asset grouping**: tags existing
   :class:`~myntos.domain.anlegg.models.FixedAsset` rows with næring and
   4-digit Norwegian kommunenummer and summarizes tax bases/saldi per group.
"""

from __future__ import annotations

import csv
import io
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.anlegg import saldo as anlegg_saldo
from myntos.domain.anlegg.models import FixedAsset
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.faktura.totals import nok_restatement
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.ledger import parties, period_locks, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    INPUT_VAT_ACCOUNT,
    OPENING_JOURNAL_ID,
    OUTPUT_VAT_ACCOUNT,
    SETTLEMENT_JOURNAL_ID,
)
from myntos.domain.ledger.errors import InactiveAccountError
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.mva.codes import Meldingskategori, Spesifikasjon
from myntos.domain.mva.errors import NotVatRegisteredError
from myntos.domain.mva.melding import MELDING_NAMESPACE, in_kroner
from myntos.domain.skatt_ekstra._common import (
    IMPORT_INPUT_VAT_ACCOUNT,
    ZERO,
    check_money,
    ensure_bilag_journal,
)
from myntos.domain.skatt_ekstra.errors import (
    FixedAssetScopeNotFoundError,
    InvalidFixedAssetScopeError,
    InvalidProportionalVatError,
)
from myntos.domain.skatt_ekstra.models import FixedAssetScopeTag

PROPORTIONAL_VOUCHER_TYPE = "forholdsmessig_mva"

#: Input VAT SAF-T code by Norwegian VAT rate percent (25 %, 15 %, 12 %).
RATE_TO_INPUT_CODE: dict[Decimal, str] = {
    Decimal("25"): "1",
    Decimal("15"): "11",
    Decimal("12"): "13",
}

#: Codes eligible for MVA compensation reporting.
COMPENSATION_ELIGIBLE_CODES: frozenset[str] = frozenset(
    {"1", "11", "12", "13", "14", "15", "81", "83"}
)

#: Statutory minimum annual claim for non-municipal claimants (mva-komp.loven § 6).
COMPENSATION_MINIMUM_THRESHOLD = Decimal("20000.00")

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


# --- 1. Proportional input VAT (forholdsmessig fradrag, #23b) --------------------


@dataclass(frozen=True)
class PreviewVoucherLine:
    account_number: str
    account_name: str
    description: str
    debit: Decimal
    credit: Decimal
    tax_code: str | None = None
    tax_amount: Decimal | None = None


@dataclass(frozen=True)
class ProportionalVatPreview:
    occurred_on: date
    gross_amount: Decimal
    vat_rate_percent: Decimal
    deductible_percent: Decimal
    input_tax_code: str
    deductible_net: Decimal
    deductible_vat: Decimal
    non_deductible_gross: Decimal
    total_vat_in_gross: Decimal
    non_deductible_vat: Decimal
    cost_account_number: str
    contra_account_number: str
    description: str
    lines: tuple[PreviewVoucherLine, ...]


def _resolve_rate_percent(vat_rate_percent: Decimal) -> tuple[Decimal, Decimal, str]:
    normalized = vat_rate_percent.normalize()
    for rate_pct, code in RATE_TO_INPUT_CODE.items():
        if normalized == rate_pct:
            return rate_pct, (rate_pct / Decimal("100")).quantize(Decimal("0.000001")), code
    raise InvalidProportionalVatError(
        "mva-sats for forholdsmessig fradrag må være 25, 15 eller 12 prosent"
    )


def _check_deductible_percent(value: Decimal) -> Decimal:
    if not value.is_finite():
        raise InvalidProportionalVatError("fradragsprosenten er ikke et gyldig tall")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidProportionalVatError("fradragsprosenten kan ha maks to desimaler")
    if value < ZERO or value > Decimal("100"):
        raise InvalidProportionalVatError("fradragsprosenten må være mellom 0 og 100")
    return value.quantize(Decimal("0.01"))


def compute_proportional_split(
    *,
    gross_amount: Decimal,
    vat_rate_percent: Decimal,
    deductible_percent: Decimal,
) -> tuple[Decimal, Decimal, str, Decimal, Decimal, Decimal, Decimal, Decimal]:
    """Pure Decimal calculation of the deductible/non-deductible proportional VAT split.

    Returns ``(rate_pct, rate_fraction, input_code, deductible_net, deductible_vat,
    non_deductible_gross, total_vat_in_gross, non_deductible_vat)`` guaranteeing
    ``deductible_net + deductible_vat + non_deductible_gross == gross_amount``.
    """
    try:
        checked_gross = check_money(gross_amount, field_name="bruttobeløp", allow_zero=False)
    except ValueError as error:
        raise InvalidProportionalVatError(str(error)) from error
    rate_pct, rate_fraction, input_code = _resolve_rate_percent(vat_rate_percent)
    checked_pct = _check_deductible_percent(deductible_percent)

    deductible_gross = posting.quantize_money(checked_gross * checked_pct / Decimal("100"))
    non_deductible_gross = checked_gross - deductible_gross

    if deductible_gross > ZERO:
        deductible_net, deductible_vat = posting.split_gross(deductible_gross, rate_fraction)
    else:
        deductible_net, deductible_vat = ZERO, ZERO

    _, total_vat = posting.split_gross(checked_gross, rate_fraction)
    non_deductible_vat = max(ZERO, total_vat - deductible_vat)
    return (
        rate_pct,
        rate_fraction,
        input_code,
        deductible_net,
        deductible_vat,
        non_deductible_gross,
        total_vat,
        non_deductible_vat,
    )


def _validate_prop_accounts(
    accounts: dict[str, Account],
    cost_account_number: str,
    contra_account_number: str,
) -> tuple[Account, Account, Account]:
    cost_no = cost_account_number.strip()
    contra_no = contra_account_number.strip()
    if cost_no in {OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, IMPORT_INPUT_VAT_ACCOUNT}:
        raise InvalidProportionalVatError(f"konto {cost_no} kan ikke brukes som kostnadskonto")
    if contra_no in {OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, IMPORT_INPUT_VAT_ACCOUNT}:
        raise InvalidProportionalVatError(f"konto {contra_no} kan ikke brukes som motkonto")
    cost = accounts.get(cost_no)
    if cost is None:
        raise InvalidProportionalVatError(f"kostnadskonto {cost_no} finnes ikke i kontoplanen")
    if not cost.is_active:
        raise InactiveAccountError(f"konto {cost_no} er deaktivert i kontoplanen")
    contra = accounts.get(contra_no)
    if contra is None:
        raise InvalidProportionalVatError(f"motkonto {contra_no} finnes ikke i kontoplanen")
    if not contra.is_active:
        raise InactiveAccountError(f"konto {contra_no} er deaktivert i kontoplanen")
    input_vat = accounts.get(INPUT_VAT_ACCOUNT)
    if input_vat is None:
        raise InvalidProportionalVatError("kontoplanen mangler konto 2710 for inngående mva")
    return cost, contra, input_vat


async def preview_proportional_vat(
    db: AsyncSession,
    *,
    company: Company,
    occurred_on: date,
    gross_amount: Decimal,
    vat_rate_percent: Decimal,
    deductible_percent: Decimal,
    cost_account_number: str,
    contra_account_number: str = "1920",
    description: str = "Forholdsmessig mva-fradrag",
) -> ProportionalVatPreview:
    """Preview the balanced voucher lines for a proportional input VAT purchase."""
    (
        rate_pct,
        _rate_fraction,
        input_code,
        deductible_net,
        deductible_vat,
        non_deductible_gross,
        total_vat,
        non_deductible_vat,
    ) = compute_proportional_split(
        gross_amount=gross_amount,
        vat_rate_percent=vat_rate_percent,
        deductible_percent=deductible_percent,
    )
    accounts = await ledger_service._accounts_by_number(db, company)
    cost, contra, input_vat = _validate_prop_accounts(
        accounts, cost_account_number, contra_account_number
    )
    checked_gross = gross_amount.quantize(Decimal("0.01"))
    text = description.strip() or "Forholdsmessig mva-fradrag"

    preview_lines: list[PreviewVoucherLine] = []
    if deductible_net > ZERO:
        preview_lines.append(
            PreviewVoucherLine(
                account_number=cost.account_number,
                account_name=cost.description,
                description=f"{text} (fradragsberettiget andel {deductible_percent}%)",
                debit=deductible_net,
                credit=ZERO,
                tax_code=input_code,
                tax_amount=deductible_vat,
            )
        )
    if deductible_vat > ZERO:
        preview_lines.append(
            PreviewVoucherLine(
                account_number=input_vat.account_number,
                account_name=input_vat.description,
                description=f"Inngående mva, kode {input_code}",
                debit=deductible_vat,
                credit=ZERO,
            )
        )
    if non_deductible_gross > ZERO:
        preview_lines.append(
            PreviewVoucherLine(
                account_number=cost.account_number,
                account_name=cost.description,
                description=f"{text} (ikke fradragsberettiget andel)",
                debit=non_deductible_gross,
                credit=ZERO,
                tax_code="0",
                tax_amount=ZERO,
            )
        )
    preview_lines.append(
        PreviewVoucherLine(
            account_number=contra.account_number,
            account_name=contra.description,
            description=text,
            debit=ZERO,
            credit=checked_gross,
        )
    )

    return ProportionalVatPreview(
        occurred_on=occurred_on,
        gross_amount=checked_gross,
        vat_rate_percent=rate_pct,
        deductible_percent=deductible_percent.quantize(Decimal("0.01")),
        input_tax_code=input_code,
        deductible_net=deductible_net,
        deductible_vat=deductible_vat,
        non_deductible_gross=non_deductible_gross,
        total_vat_in_gross=total_vat,
        non_deductible_vat=non_deductible_vat,
        cost_account_number=cost.account_number,
        contra_account_number=contra.account_number,
        description=text,
        lines=tuple(preview_lines),
    )


async def book_proportional_vat(
    db: AsyncSession,
    *,
    company: Company,
    occurred_on: date,
    gross_amount: Decimal,
    vat_rate_percent: Decimal,
    deductible_percent: Decimal,
    cost_account_number: str,
    contra_account_number: str = "1920",
    description: str = "Forholdsmessig mva-fradrag",
    party_pk: int | None = None,
    created_by_user_id: int | None = None,
) -> tuple[ProportionalVatPreview, Transaction]:
    """Post one balanced ``BILAG`` voucher splitting deductible and non-deductible VAT."""
    preview = await preview_proportional_vat(
        db,
        company=company,
        occurred_on=occurred_on,
        gross_amount=gross_amount,
        vat_rate_percent=vat_rate_percent,
        deductible_percent=deductible_percent,
        cost_account_number=cost_account_number,
        contra_account_number=contra_account_number,
        description=description,
    )
    if preview.deductible_vat > ZERO and not vatstatus.registered_on(company, occurred_on):
        raise NotVatRegisteredError(
            f"selskapet var ikke mva-registrert {occurred_on.isoformat()}, og kan ikke "
            "kreve forholdsmessig mva-fradrag"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, occurred_on.year, on=occurred_on
    )
    await period_locks.require_period_open(db, company=company, on=occurred_on)

    accounts = await ledger_service._accounts_by_number(db, company)
    cost, contra, input_vat = _validate_prop_accounts(
        accounts, cost_account_number, contra_account_number
    )
    party = (
        None
        if party_pk is None
        else await parties.get_party(db, company=company, party_pk=party_pk)
    )

    lines: list[TransactionLine] = []
    rec_no = 1
    if preview.deductible_net > ZERO:
        tax_ded = await ledger_service._resolve_tax_code(db, company, preview.input_tax_code)
        rate = posting.rate_on(tax_ded, occurred_on)
        ded_line = TransactionLine(
            record_id=str(rec_no),
            account=cost,
            party=party,
            description=(
                f"{preview.description} (fradragsberettiget {preview.deductible_percent}%)"
            )[:255],
            debit=preview.deductible_net,
            credit=ZERO,
        )
        posting.set_tax_information(
            ded_line,
            tax_code=tax_ded,
            rate=rate,
            basis=preview.deductible_net,
            amount=preview.deductible_vat,
        )
        lines.append(ded_line)
        rec_no += 1

    if preview.deductible_vat > ZERO:
        lines.append(
            TransactionLine(
                record_id=str(rec_no),
                account=input_vat,
                description=f"Inngående mva, kode {preview.input_tax_code}"[:255],
                debit=preview.deductible_vat,
                credit=ZERO,
            )
        )
        rec_no += 1

    if preview.non_deductible_gross > ZERO:
        tax_zero = await ledger_service._resolve_tax_code(db, company, "0")
        non_ded_line = TransactionLine(
            record_id=str(rec_no),
            account=cost,
            party=party,
            description=f"{preview.description} (ikke fradragsberettiget andel)"[:255],
            debit=preview.non_deductible_gross,
            credit=ZERO,
        )
        posting.set_tax_information(
            non_ded_line,
            tax_code=tax_zero,
            rate=Decimal("0.000000"),
            basis=preview.non_deductible_gross,
            amount=ZERO,
        )
        lines.append(non_ded_line)
        rec_no += 1

    lines.append(
        TransactionLine(
            record_id=str(rec_no),
            account=contra,
            party=party if contra.account_number == "2400" else None,
            description=preview.description[:255],
            debit=ZERO,
            credit=preview.gross_amount,
        )
    )

    journal = await ensure_bilag_journal(db, company)
    tx_no = await ledger_service._next_voucher_number(db, journal.id, financial_year.year)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=tx_no,
        financial_year=financial_year.year,
        period=occurred_on.month,
        transaction_date=occurred_on,
        gl_posting_date=occurred_on,
        description=preview.description[:255],
        voucher_type=PROPORTIONAL_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
    )
    tx.lines = lines
    posting.post(tx)
    db.add(tx)
    await db.flush()
    return preview, tx


# --- 2. MVA kompensasjon (#83) ---------------------------------------------------


@dataclass(frozen=True)
class CompensationCodeLine:
    mva_kode: str
    basis_nok: Decimal
    vat_amount_nok: Decimal
    rounded_vat_kr: Decimal
    line_count: int


@dataclass(frozen=True)
class MvaCompensationSummary:
    year: int
    period: int | None
    from_date: date
    to_date: date
    orgnr: str
    lines: tuple[CompensationCodeLine, ...]
    total_basis_nok: Decimal
    total_eligible_vat_nok: Decimal
    kompensasjonsbelop_kr: Decimal
    minimum_threshold_nok: Decimal
    over_minimum_threshold: bool
    xml: str


def _period_date_range(year: int, period: int | None) -> tuple[date, date]:
    if period is None:
        return date(year, 1, 1), date(year, 12, 31)
    if not 1 <= period <= 6:
        raise InvalidProportionalVatError("kompensasjonstermin må være mellom 1 og 6 (eller tom)")
    start_month = (period - 1) * 2 + 1
    end_month = start_month + 1
    if end_month == 12:
        end_day = date(year, 12, 31)
    else:
        end_day = date(year, end_month + 1, 1) - (date(2000, 1, 2) - date(2000, 1, 1))
    return date(year, start_month, 1), end_day


def _build_compensation_xml(
    *,
    orgnr: str,
    year: int,
    period: int | None,
    lines: tuple[CompensationCodeLine, ...],
    total_kr: Decimal,
) -> str:
    root = ET.Element("mvaMeldingDto", {"xmlns": MELDING_NAMESPACE})
    innsending = ET.SubElement(root, "innsending")
    ET.SubElement(innsending, "regnskapssystemnavn").text = "Myntos"
    skattegrunnlag = ET.SubElement(root, "skattegrunnlagOgBeregnetSkatt")
    skattepliktig = ET.SubElement(root, "skattepliktig")
    ET.SubElement(skattepliktig, "organisasjonsnummer").text = orgnr
    ET.SubElement(root, "meldingskategori").text = Meldingskategori.KOMPENSASJON.value
    periode_el = ET.SubElement(root, "skattleggingsperiode")
    ET.SubElement(periode_el, "skattleggingsperiodetype").text = (
        "toMaaneder" if period is not None else "aar"
    )
    ET.SubElement(periode_el, "skattleggingsperiode").text = (
        f"{period}. termin" if period is not None else "aarlig"
    )
    ET.SubElement(periode_el, "aar").text = str(year)

    for line in lines:
        if line.rounded_vat_kr == ZERO:
            continue
        spec = ET.SubElement(skattegrunnlag, "mvaSpesifikasjonslinje")
        ET.SubElement(spec, "mvaKode").text = line.mva_kode
        ET.SubElement(spec, "spesifikasjon").text = Spesifikasjon.KOMPENSASJONSRETT.value
        # Compensation claimed back is reported negative on the melding (refund).
        ET.SubElement(spec, "merverdiavgift").text = str(int(-line.rounded_vat_kr))

    ET.SubElement(root, "fastsattMerverdiavgift").text = str(int(-total_kr))
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")


async def compute_mva_kompensasjon(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    period: int | None = None,
) -> MvaCompensationSummary:
    """Compute eligible MVA compensation per code and build Skatteetaten-aligned XML."""
    orgnr = require_company_orgnr(company, feature="MVA-kompensasjon")
    from_date, to_date = _period_date_range(year, period)
    rows = (
        await db.execute(
            select(
                TaxCode.code,
                TransactionLine.debit,
                TransactionLine.credit,
                TransactionLine.tax_base,
                TransactionLine.debit_tax_amount,
                TransactionLine.credit_tax_amount,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(TaxCode, TaxCode.id == TransactionLine.tax_code_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id.not_in((SETTLEMENT_JOURNAL_ID, OPENING_JOURNAL_ID)),
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date >= from_date,
                Transaction.gl_posting_date <= to_date,
                TaxCode.code.in_(COMPENSATION_ELIGIBLE_CODES),
            )
        )
    ).all()

    basis_by_code: dict[str, Decimal] = defaultdict(lambda: ZERO)
    vat_by_code: dict[str, Decimal] = defaultdict(lambda: ZERO)
    count_by_code: dict[str, int] = defaultdict(int)

    for code, debit, credit, tax_base, debit_tax, credit_tax in rows:
        net_vat = (debit_tax or ZERO) - (credit_tax or ZERO)
        signed_base = (
            (tax_base or ZERO) if (debit or ZERO) > (credit or ZERO) else -(tax_base or ZERO)
        )
        basis_by_code[str(code)] += signed_base
        vat_by_code[str(code)] += net_vat
        count_by_code[str(code)] += 1

    code_lines: list[CompensationCodeLine] = []
    for code in sorted(vat_by_code.keys(), key=int):
        vat_val = vat_by_code[code].quantize(Decimal("0.01"))
        basis_val = basis_by_code[code].quantize(Decimal("0.01"))
        if vat_val == ZERO and basis_val == ZERO:
            continue
        code_lines.append(
            CompensationCodeLine(
                mva_kode=code,
                basis_nok=basis_val,
                vat_amount_nok=vat_val,
                rounded_vat_kr=in_kroner(vat_val),
                line_count=count_by_code[code],
            )
        )

    total_basis = sum((ln.basis_nok for ln in code_lines), start=ZERO)
    total_vat = sum((ln.vat_amount_nok for ln in code_lines), start=ZERO)
    total_kr = sum((ln.rounded_vat_kr for ln in code_lines), start=ZERO)
    xml = _build_compensation_xml(
        orgnr=orgnr,
        year=year,
        period=period,
        lines=tuple(code_lines),
        total_kr=total_kr,
    )
    return MvaCompensationSummary(
        year=year,
        period=period,
        from_date=from_date,
        to_date=to_date,
        orgnr=orgnr,
        lines=tuple(code_lines),
        total_basis_nok=total_basis,
        total_eligible_vat_nok=total_vat,
        kompensasjonsbelop_kr=total_kr,
        minimum_threshold_nok=COMPENSATION_MINIMUM_THRESHOLD,
        over_minimum_threshold=total_vat >= COMPENSATION_MINIMUM_THRESHOLD,
        xml=xml,
    )


# --- 3. EU OSS / VOEC (#83) ------------------------------------------------------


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
                row.scheme,
                row.country_code,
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
        country = (doc.buyer_country or "NO").strip().upper()
        scheme = classify_b2c_scheme(country)
        sign = Decimal("-1") if doc.document_type is DocumentType.KREDITNOTA else Decimal("1")
        fx = doc.exchange_rate if doc.currency_code != "NOK" and doc.exchange_rate else Decimal("1")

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


# --- 4. Per-næring / per-kommune fixed asset grouping (#83) ----------------------


@dataclass(frozen=True)
class AssetScopeTagView:
    asset_id: int
    description: str
    saldogruppe: str
    account_number: str
    naering_code: str | None
    naering_name: str | None
    kommune_number: str | None
    kommune_name: str | None


@dataclass(frozen=True)
class ScopeSaldoBucket:
    naering_code: str | None
    naering_name: str | None
    kommune_number: str | None
    kommune_name: str | None
    saldogruppe: str
    asset_count: int
    total_cost: Decimal
    total_grants: Decimal
    total_disposals: Decimal
    net_cost_basis: Decimal
    estimated_tax_closing: Decimal


@dataclass(frozen=True)
class AssetScopeSummary:
    year: int
    total_assets: int
    tagged_assets: int
    buckets: tuple[ScopeSaldoBucket, ...]


async def _require_asset(db: AsyncSession, company: Company, asset_id: int) -> FixedAsset:
    asset = await db.scalar(
        select(FixedAsset).where(
            FixedAsset.id == asset_id,
            FixedAsset.company_id == company.id,
        )
    )
    if asset is None:
        raise FixedAssetScopeNotFoundError("finner ikke driftsmiddelet")
    return asset


async def get_asset_scope_tag(
    db: AsyncSession, *, company: Company, asset_id: int
) -> AssetScopeTagView:
    """Fetch næring and kommune scope tag for one fixed asset owned by ``company``."""
    asset = await _require_asset(db, company, asset_id)
    tag = await db.scalar(
        select(FixedAssetScopeTag).where(
            FixedAssetScopeTag.company_id == company.id,
            FixedAssetScopeTag.asset_id == asset.id,
        )
    )
    return AssetScopeTagView(
        asset_id=asset.id,
        description=asset.description,
        saldogruppe=asset.saldogruppe,
        account_number=asset.account_number,
        naering_code=tag.naering_code if tag is not None else None,
        naering_name=tag.naering_name if tag is not None else None,
        kommune_number=tag.kommune_number if tag is not None else None,
        kommune_name=tag.kommune_name if tag is not None else None,
    )


async def upsert_asset_scope_tag(
    db: AsyncSession,
    *,
    company: Company,
    asset_id: int,
    naering_code: str | None = None,
    naering_name: str | None = None,
    kommune_number: str | None = None,
    kommune_name: str | None = None,
) -> AssetScopeTagView:
    """Create or update the per-næring / per-kommune grouping tag for a fixed asset."""
    asset = await _require_asset(db, company, asset_id)
    cleaned_kommune = kommune_number.strip() if kommune_number else None
    if cleaned_kommune is not None and (len(cleaned_kommune) != 4 or not cleaned_kommune.isdigit()):
        raise InvalidFixedAssetScopeError("kommunenummer må bestå av nøyaktig 4 sifre")

    cleaned_naering_code = (naering_code.strip()[:32] or None) if naering_code else None
    cleaned_naering_name = (naering_name.strip()[:120] or None) if naering_name else None
    cleaned_kommune_name = (kommune_name.strip()[:120] or None) if kommune_name else None

    tag = await db.scalar(
        select(FixedAssetScopeTag).where(
            FixedAssetScopeTag.company_id == company.id,
            FixedAssetScopeTag.asset_id == asset.id,
        )
    )
    if tag is None:
        tag = FixedAssetScopeTag(
            company_id=company.id,
            asset_id=asset.id,
            naering_code=cleaned_naering_code,
            naering_name=cleaned_naering_name,
            kommune_number=cleaned_kommune,
            kommune_name=cleaned_kommune_name,
        )
        db.add(tag)
    else:
        tag.naering_code = cleaned_naering_code
        tag.naering_name = cleaned_naering_name
        tag.kommune_number = cleaned_kommune
        tag.kommune_name = cleaned_kommune_name
    await db.flush()

    return AssetScopeTagView(
        asset_id=asset.id,
        description=asset.description,
        saldogruppe=asset.saldogruppe,
        account_number=asset.account_number,
        naering_code=tag.naering_code,
        naering_name=tag.naering_name,
        kommune_number=tag.kommune_number,
        kommune_name=tag.kommune_name,
    )


async def summarize_assets_by_scope(
    db: AsyncSession, *, company: Company, year: int
) -> AssetScopeSummary:
    """Summarize fixed assets and tax saldo closing figures per næring, kommune, and saldogruppe."""
    assets = list(
        await db.scalars(
            select(FixedAsset)
            .where(FixedAsset.company_id == company.id)
            .order_by(FixedAsset.saldogruppe, FixedAsset.id)
        )
    )
    tags = list(
        await db.scalars(
            select(FixedAssetScopeTag).where(FixedAssetScopeTag.company_id == company.id)
        )
    )
    tag_by_asset = {t.asset_id: t for t in tags}

    # Pull tax closing values per asset / collective saldogruppe where available.
    spec = await anlegg_saldo.specification(db, company=company, year=year)
    closing_by_asset_id: dict[int, Decimal] = {}
    closing_by_group: dict[str, Decimal] = {}
    for row in spec.saldi:
        if row.asset_id is not None:
            closing_by_asset_id[row.asset_id] = row.closing
        else:
            closing_by_group[row.saldogruppe.value] = (
                closing_by_group.get(row.saldogruppe.value, ZERO) + row.closing
            )

    # Active assets up to and including ``year`` for each collective group, used to
    # allocate collective saldo closing proportionally when split across næring/kommune.
    group_basis_total: dict[str, Decimal] = defaultdict(lambda: ZERO)
    active_assets: list[FixedAsset] = []
    for asset in assets:
        if asset.acquired_on.year > year:
            continue
        active_assets.append(asset)
        net_asset_basis = max(
            ZERO,
            asset.cost
            - anlegg_saldo.grant_deducted(asset)
            - (
                anlegg_saldo.proceeds_for_tax(asset)
                if asset.disposed_on is not None and asset.disposed_on.year <= year
                else ZERO
            ),
        )
        group_basis_total[asset.saldogruppe] += net_asset_basis

    grouped: dict[tuple[str | None, str | None, str | None, str | None, str], list[FixedAsset]] = (
        defaultdict(list)
    )
    tagged_count = 0

    for asset in active_assets:
        tag = tag_by_asset.get(asset.id)
        if tag is not None and (tag.naering_code or tag.kommune_number):
            tagged_count += 1
        key = (
            tag.naering_code if tag is not None else None,
            tag.naering_name if tag is not None else None,
            tag.kommune_number if tag is not None else None,
            tag.kommune_name if tag is not None else None,
            asset.saldogruppe,
        )
        grouped[key].append(asset)

    buckets: list[ScopeSaldoBucket] = []
    for (ncode, nname, knum, kname, grp), grp_assets in sorted(
        grouped.items(),
        key=lambda item: (
            item[0][0] or "zzzz",
            item[0][2] or "9999",
            item[0][4],
        ),
    ):
        total_cost = sum((a.cost for a in grp_assets), start=ZERO)
        total_grants = sum((anlegg_saldo.grant_deducted(a) for a in grp_assets), start=ZERO)
        total_disposals = sum(
            (
                anlegg_saldo.proceeds_for_tax(a)
                if a.disposed_on is not None and a.disposed_on.year <= year
                else ZERO
                for a in grp_assets
            ),
            start=ZERO,
        )
        net_basis = (total_cost - total_grants - total_disposals).quantize(Decimal("0.01"))

        est_closing = ZERO
        for a in grp_assets:
            if a.id in closing_by_asset_id:
                est_closing += closing_by_asset_id[a.id]
            elif a.saldogruppe in closing_by_group and group_basis_total[a.saldogruppe] > ZERO:
                a_basis = max(
                    ZERO,
                    a.cost
                    - anlegg_saldo.grant_deducted(a)
                    - (
                        anlegg_saldo.proceeds_for_tax(a)
                        if a.disposed_on is not None and a.disposed_on.year <= year
                        else ZERO
                    ),
                )
                share = a_basis / group_basis_total[a.saldogruppe]
                est_closing += posting.quantize_money(closing_by_group[a.saldogruppe] * share)

        buckets.append(
            ScopeSaldoBucket(
                naering_code=ncode,
                naering_name=nname,
                kommune_number=knum,
                kommune_name=kname,
                saldogruppe=grp,
                asset_count=len(grp_assets),
                total_cost=total_cost.quantize(Decimal("0.01")),
                total_grants=total_grants.quantize(Decimal("0.01")),
                total_disposals=total_disposals.quantize(Decimal("0.01")),
                net_cost_basis=net_basis,
                estimated_tax_closing=est_closing.quantize(Decimal("0.01")),
            )
        )

    return AssetScopeSummary(
        year=year,
        total_assets=len(active_assets),
        tagged_assets=tagged_count,
        buckets=tuple(buckets),
    )
