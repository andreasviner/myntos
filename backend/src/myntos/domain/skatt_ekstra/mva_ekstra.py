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

import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import __version__
from myntos.core.xml_safe import serialize_xml_str
from myntos.domain.ledger import parties, period_locks, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    INPUT_VAT_ACCOUNT,
    OPENING_JOURNAL_ID,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    SETTLEMENT_JOURNAL_ID,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.errors import InactiveAccountError
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    PartyType,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.errors import NotVatRegisteredError
from myntos.domain.mva.melding import (
    MELDING_NAMESPACE,
    SYSTEM_NAME,
    format_amount,
    in_kroner,
)
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.skatt_ekstra._asset_scope import (
    AssetScopeSummary as AssetScopeSummary,
)
from myntos.domain.skatt_ekstra._asset_scope import (
    AssetScopeTagView as AssetScopeTagView,
)
from myntos.domain.skatt_ekstra._asset_scope import (
    ScopeSaldoBucket as ScopeSaldoBucket,
)
from myntos.domain.skatt_ekstra._asset_scope import (
    _require_asset as _require_asset,
)
from myntos.domain.skatt_ekstra._asset_scope import (
    get_asset_scope_tag as get_asset_scope_tag,
)
from myntos.domain.skatt_ekstra._asset_scope import (
    summarize_assets_by_scope as summarize_assets_by_scope,
)
from myntos.domain.skatt_ekstra._asset_scope import (
    upsert_asset_scope_tag as upsert_asset_scope_tag,
)
from myntos.domain.skatt_ekstra._common import (
    IMPORT_INPUT_VAT_ACCOUNT,
    ZERO,
    check_money,
    ensure_bilag_journal,
    has_nul_byte,
)
from myntos.domain.skatt_ekstra.errors import (
    InvalidProportionalVatError,
)
from myntos.domain.skatt_ekstra.oss_voec import (
    OssVoecCountryRow as OssVoecCountryRow,
)
from myntos.domain.skatt_ekstra.oss_voec import (
    compute_oss_voec_summary as compute_oss_voec_summary,
)
from myntos.domain.skatt_ekstra.oss_voec import (
    render_oss_voec_csv as render_oss_voec_csv,
)

PROPORTIONAL_VOUCHER_TYPE = "forholdsmessig_mva"

#: Input VAT SAF-T code by Norwegian VAT rate percent (25 %, 15 %, 12 %).
RATE_TO_INPUT_CODE: dict[Decimal, str] = {
    Decimal("25"): "1",
    Decimal("15"): "11",
    Decimal("12"): "13",
}

#: Codes eligible for MVA compensation reporting (``<kompensasjon>SANN</kompensasjon>``
#: in Skatteetaten's ``mvaKodeSAFT.xml`` kodeliste).
COMPENSATION_ELIGIBLE_CODES: frozenset[str] = frozenset(
    {"1", "11", "13", "14", "15", "81", "83", "86", "88", "91"}
)

#: Statutory minimum annual claim for non-municipal claimants (mva-komp.loven § 6).
COMPENSATION_MINIMUM_THRESHOLD = Decimal("20000.00")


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
    if not vat_rate_percent.is_finite() or abs(vat_rate_percent.adjusted()) > 15:
        raise InvalidProportionalVatError(
            "mva-sats for forholdsmessig fradrag må være 25, 15 eller 12 prosent"
        )
    normalized = vat_rate_percent.normalize()
    for rate_pct, code in RATE_TO_INPUT_CODE.items():
        if normalized == rate_pct:
            return rate_pct, (rate_pct / Decimal("100")).quantize(Decimal("0.000001")), code
    raise InvalidProportionalVatError(
        "mva-sats for forholdsmessig fradrag må være 25, 15 eller 12 prosent"
    )


def _check_deductible_percent(value: Decimal) -> Decimal:
    if not value.is_finite() or abs(value.adjusted()) > 15:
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


_BLOCKED_PROP_ACCOUNTS: frozenset[str] = frozenset(
    {
        OUTPUT_VAT_ACCOUNT,
        INPUT_VAT_ACCOUNT,
        IMPORT_INPUT_VAT_ACCOUNT,
        VAT_SETTLEMENT_ACCOUNT,
    }
)


def _validate_prop_accounts(
    accounts: dict[str, Account],
    cost_account_number: str,
    contra_account_number: str,
    *,
    require_input_vat: bool = True,
) -> tuple[Account, Account, Account]:
    cost_no = cost_account_number.strip()
    contra_no = contra_account_number.strip()
    if cost_no in _BLOCKED_PROP_ACCOUNTS:
        raise InvalidProportionalVatError(f"konto {cost_no} kan ikke brukes som kostnadskonto")
    if contra_no in _BLOCKED_PROP_ACCOUNTS:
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
    if require_input_vat and not input_vat.is_active:
        raise InactiveAccountError(f"konto {INPUT_VAT_ACCOUNT} er deaktivert i kontoplanen")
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
    if any(has_nul_byte(v) for v in (description, cost_account_number, contra_account_number)):
        raise InvalidProportionalVatError("feltet inneholder ugyldige tegn")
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
        accounts,
        cost_account_number,
        contra_account_number,
        require_input_vat=deductible_vat > ZERO,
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
    if (
        preview.deductible_net > ZERO or preview.deductible_vat > ZERO
    ) and not vatstatus.registered_on(company, occurred_on):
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
        accounts,
        cost_account_number,
        contra_account_number,
        require_input_vat=preview.deductible_vat > ZERO,
    )
    party = (
        None
        if party_pk is None
        else await parties.get_party(db, company=company, party_pk=party_pk)
    )
    for acct in (cost, contra):
        if acct.account_number == PAYABLES_ACCOUNT:
            if party is None:
                raise InvalidProportionalVatError(
                    f"konto {acct.account_number} krever at motpart oppgis"
                )
            if party.party_type is not PartyType.LEVERANDOR:
                raise InvalidProportionalVatError("konto 2400 krever en leverandør som motpart")
        elif acct.account_number == RECEIVABLES_ACCOUNT:
            if party is None:
                raise InvalidProportionalVatError(
                    f"konto {acct.account_number} krever at motpart oppgis"
                )
            if party.party_type is not PartyType.KUNDE:
                raise InvalidProportionalVatError("konto 1500 krever en kunde som motpart")

    lines: list[TransactionLine] = []
    rec_no = 1
    if preview.deductible_net > ZERO:
        tax_ded = await ledger_service._resolve_tax_code(db, company, preview.input_tax_code)
        rate = posting.rate_on(tax_ded, occurred_on)
        expected_rate = preview.vat_rate_percent / Decimal("100")
        if rate != expected_rate:
            actual_pct = format((rate * Decimal("100")).normalize(), "f")
            expected_pct = format(preview.vat_rate_percent.normalize(), "f")
            raise InvalidProportionalVatError(
                f"mva-kode {preview.input_tax_code} har sats {actual_pct} % på "
                f"{occurred_on.isoformat()}, ikke {expected_pct} %"
            )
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
            party=(
                party if contra.account_number in {PAYABLES_ACCOUNT, RECEIVABLES_ACCOUNT} else None
            ),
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
    if not 2000 <= year <= 2100:
        raise InvalidProportionalVatError(f"ugyldig regnskapsår: {year}")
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
    """Serialize ``mvaMeldingDto`` XML matching Skatteetaten's v1.0 XSD."""
    termin = (
        Termin(PeriodType.TO_MAANEDER, year, period)
        if period is not None
        else Termin(PeriodType.AAR, year, 1)
    )
    ns = f"{{{MELDING_NAMESPACE}}}"
    root = ET.Element(f"{ns}mvaMeldingDto")

    innsending = ET.SubElement(root, f"{ns}innsending")
    ET.SubElement(
        innsending, f"{ns}regnskapssystemsreferanse"
    ).text = f"myntos-komp-{orgnr}-{year}-{period if period is not None else 'aar'}"
    system = ET.SubElement(innsending, f"{ns}regnskapssystem")
    ET.SubElement(system, f"{ns}systemnavn").text = SYSTEM_NAME
    ET.SubElement(system, f"{ns}systemversjon").text = __version__

    grunnlag = ET.SubElement(root, f"{ns}skattegrunnlagOgBeregnetSkatt")
    periode_el = ET.SubElement(grunnlag, f"{ns}skattleggingsperiode")
    ET.SubElement(
        ET.SubElement(periode_el, f"{ns}periode"), f"{ns}{termin.period_type.element}"
    ).text = termin.name
    ET.SubElement(periode_el, f"{ns}aar").text = str(termin.year)
    ET.SubElement(grunnlag, f"{ns}fastsattMerverdiavgift").text = format_amount(-total_kr)

    for line in lines:
        if line.rounded_vat_kr == ZERO:
            continue
        spec = ET.SubElement(grunnlag, f"{ns}mvaSpesifikasjonslinje")
        ET.SubElement(spec, f"{ns}mvaKode").text = line.mva_kode
        # Per Skatteetaten's mvaSpesifikasjon.xml, ``kompensasjonsrett`` is valid
        # only on alminneligPrimær / omvendtAvgiftsplikt returns, never on ordinary
        # lines inside ``<meldingskategori>kompensasjon</meldingskategori>``.
        # Compensation claimed back is reported negative on the melding (refund).
        ET.SubElement(spec, f"{ns}merverdiavgift").text = format_amount(-line.rounded_vat_kr)

    ET.SubElement(root, f"{ns}betalingsinformasjon")
    skattepliktig = ET.SubElement(root, f"{ns}skattepliktig")
    ET.SubElement(skattepliktig, f"{ns}organisasjonsnummer").text = orgnr
    ET.SubElement(root, f"{ns}meldingskategori").text = Meldingskategori.KOMPENSASJON.value
    return serialize_xml_str(root, default_namespace=MELDING_NAMESPACE)


async def _compensation_rows_for_range(
    db: AsyncSession,
    *,
    company: Company,
    from_date: date,
    to_date: date,
) -> list[
    tuple[str, Decimal | None, Decimal | None, Decimal | None, Decimal | None, Decimal | None]
]:
    """Fetch posted ordinary reportable compensation-eligible input VAT lines.

    Excludes lines carrying a ``vat_specification`` (``tapPåKrav``, ``justering``,
    ``tilbakeføringAvInngåendeMerverdiavgift``, etc.) so ordinary VAT adjustments
    cannot leak into MVA compensation totals.
    """
    result = (
        await db.execute(
            select(
                TaxCode.standard_tax_code,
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
                TaxCode.is_reportable.is_(True),
                TaxCode.standard_tax_code.in_(COMPENSATION_ELIGIBLE_CODES),
                TransactionLine.vat_specification.is_(None),
            )
        )
    ).all()
    return [
        (str(code), debit, credit, tax_base, debit_tax, credit_tax)
        for code, debit, credit, tax_base, debit_tax, credit_tax in result
    ]


async def compute_mva_kompensasjon(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    period: int | None = None,
) -> MvaCompensationSummary:
    """Compute eligible MVA compensation per code and build XSD-valid Skatteetaten XML."""
    orgnr = require_company_orgnr(company, feature="MVA-kompensasjon")
    from_date, to_date = _period_date_range(year, period)
    rows = await _compensation_rows_for_range(
        db, company=company, from_date=from_date, to_date=to_date
    )

    basis_by_code: dict[str, Decimal] = defaultdict(lambda: ZERO)
    vat_by_code: dict[str, Decimal] = defaultdict(lambda: ZERO)
    count_by_code: dict[str, int] = defaultdict(int)

    for code, debit, credit, tax_base, debit_tax, credit_tax in rows:
        net_vat = (debit_tax or ZERO) - (credit_tax or ZERO)
        signed_base = (
            (tax_base or ZERO) if (debit or ZERO) > (credit or ZERO) else -(tax_base or ZERO)
        )
        basis_by_code[code] += signed_base
        vat_by_code[code] += net_vat
        count_by_code[code] += 1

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

    # Statutory minimum threshold (mva-komp.loven § 6, 20 000 kr) applies per
    # full calendar year, not per individual 2-month termin.
    if period is None:
        annual_eligible_vat = total_vat
    else:
        year_rows = await _compensation_rows_for_range(
            db,
            company=company,
            from_date=date(year, 1, 1),
            to_date=date(year, 12, 31),
        )
        annual_eligible_vat = sum(
            (
                (debit_tax or ZERO) - (credit_tax or ZERO)
                for _, _, _, _, debit_tax, credit_tax in year_rows
            ),
            start=ZERO,
        ).quantize(Decimal("0.01"))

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
        over_minimum_threshold=annual_eligible_vat >= COMPENSATION_MINIMUM_THRESHOLD,
        xml=xml,
    )


# --- 3. EU OSS / VOEC (#83) (re-exported from oss_voec.py above) -----------------


# --- 4. Per-næring / per-kommune fixed asset grouping (#83) ----------------------
# Implemented in _asset_scope.py and re-exported above.
