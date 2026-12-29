"""Fishing settlements (råfisklag / sildelaget, 11.11 % MVA code 32) and farming quantities.

Norwegian primary-industry extensions (#58):

1. **Fishing settlement (fangstoppgjør / sluttseddel)**:
   Sales of wild marine resources through fishermen's sales organisations
   (Norges Råfisklag, Norges Sildesalgslag, Surofi, etc.) carry the statutory
   **11.11 % output VAT rate** (merverdiavgiftsloven § 5-5, SAF-T code ``32``).
   The settlement voucher credits the catch revenue account with SAF-T code ``32``
   and ``2700`` with 11.11 % output VAT, debits deductions (``lagavgift``,
   ``produktavgift``, ``lott``, or other catch deductions, with optional input
   VAT on taxed deductions), and debits the bank account (``1920``) for the net
   payout, optionally attaching catch kilograms as a :class:`LineQuantity`.

2. **Farming & production quantities (:class:`LineQuantity`)**:
   Attaches physical volume/quantity records (``liter``, ``kg``, ``stk``,
   ``dyr``, ``m3``, ``dekar``, ``timer``) to posted vouchers and optional
   ``driftsgren``/dimension values so primary-sector businesses can aggregate
   litres of milk, kg of fish, or dekar of grain alongside NOK financials.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.core.clock import utc_now
from myntos.domain.ledger import parties, period_locks, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    IMPORT_INPUT_VAT_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.dimensions import DimensionNotFoundError
from myntos.domain.ledger.errors import (
    InactiveAccountError,
    VoucherNotFoundError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    DimensionType,
    DimensionValue,
    Journal,
    PartyType,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.mva.errors import NotVatRegisteredError
from myntos.domain.skatt_ekstra._common import (
    ZERO,
    check_money,
    ensure_bilag_journal,
    has_nul_byte,
    is_valid_pg_int32,
)
from myntos.domain.skatt_ekstra.errors import (
    InvalidFishingSettlementError,
    InvalidLineQuantityError,
)
from myntos.domain.skatt_ekstra.models import QUANTITY_UNITS, LineQuantity
from myntos.domain.skatt_ekstra.mva_ekstra import PreviewVoucherLine

FISHING_VOUCHER_TYPE = "fiskerioppgjor"
FISHING_VAT_CODE = "32"

DEDUCTION_KINDS: frozenset[str] = frozenset({"lagavgift", "produktavgift", "lott", "annet"})
DEDUCTION_DEFAULT_ACCOUNTS: dict[str, str] = {
    "lagavgift": "7790",
    "produktavgift": "7790",
    "lott": "5000",
    "annet": "7790",
}
ALLOWED_DEDUCTION_TAX_CODES: frozenset[str] = frozenset({"0", "1", "11", "13"})
_MAX_LINE_QUANTITY = Decimal("99999999999.999")  # Matches Numeric(14, 3) column limit
_BLOCKED_FISHING_ACCOUNTS: frozenset[str] = frozenset(
    {
        OUTPUT_VAT_ACCOUNT,
        INPUT_VAT_ACCOUNT,
        IMPORT_INPUT_VAT_ACCOUNT,
        VAT_SETTLEMENT_ACCOUNT,
    }
)
# Deduction lines never carry a subledger party, so 1500/2400 must be refused
# on deductions (bank payout lines check & attach party explicitly below).
_BLOCKED_DEDUCTION_ACCOUNTS: frozenset[str] = _BLOCKED_FISHING_ACCOUNTS | frozenset(
    {RECEIVABLES_ACCOUNT, PAYABLES_ACCOUNT}
)


@dataclass(frozen=True)
class FishingDeductionInput:
    kind: str  # "lagavgift" | "produktavgift" | "lott" | "annet"
    label: str
    amount: Decimal
    account_number: str | None = None
    tax_code: str = "0"


@dataclass(frozen=True)
class FishingSettlementPreview:
    settlement_date: date
    sales_org_name: str
    settlement_ref: str | None
    gross_catch_ex_vat: Decimal
    vat_code: str
    vat_rate: Decimal
    vat_amount: Decimal
    gross_catch_inc_vat: Decimal
    total_deductions: Decimal
    net_payout: Decimal
    catch_kg: Decimal | None
    species_label: str | None
    lines: tuple[PreviewVoucherLine, ...]


def _validate_account(
    accounts: dict[str, Account],
    number: str,
    label: str,
    *,
    require_income: bool = False,
    blocked: frozenset[str] = _BLOCKED_FISHING_ACCOUNTS,
) -> Account:
    cleaned = number.strip()
    account = accounts.get(cleaned)
    if account is None:
        raise InvalidFishingSettlementError(f"{label} {cleaned!r} finnes ikke i kontoplanen")
    if not account.is_active:
        raise InactiveAccountError(f"konto {cleaned} er deaktivert i kontoplanen")
    if require_income and account.account_type is not AccountType.INNTEKT:
        raise InvalidFishingSettlementError(f"konto {cleaned} er ikke en inntektskonto (klasse 3)")
    if cleaned in blocked:
        raise InvalidFishingSettlementError(f"konto {cleaned} kan ikke velges her")
    return account


async def _validate_deductions(
    db: AsyncSession,
    *,
    company: Company,
    settlement_date: date,
    deductions: list[FishingDeductionInput],
    accounts: dict[str, Account],
) -> list[tuple[FishingDeductionInput, Account, TaxCode | None, Decimal, Decimal, Decimal]]:
    resolved: list[
        tuple[FishingDeductionInput, Account, TaxCode | None, Decimal, Decimal, Decimal]
    ] = []
    tax_cache: dict[str, tuple[TaxCode, Decimal]] = {}
    for item in deductions:
        if any(
            has_nul_byte(v) for v in (item.kind, item.label, item.account_number, item.tax_code)
        ):
            raise InvalidFishingSettlementError("feltet inneholder ugyldige tegn")
        kind = item.kind.strip().lower()
        if kind not in DEDUCTION_KINDS:
            allowed = ", ".join(sorted(DEDUCTION_KINDS))
            raise InvalidFishingSettlementError(
                f"ugyldig trekktype {item.kind!r}. Gyldige typer er {allowed}"
            )
        try:
            gross = check_money(item.amount, field_name=f"trekk ({item.label})", allow_zero=False)
        except ValueError as error:
            raise InvalidFishingSettlementError(str(error)) from error
        tax_code_str = item.tax_code.strip() or "0"
        if tax_code_str not in ALLOWED_DEDUCTION_TAX_CODES:
            raise InvalidFishingSettlementError(
                f"ugyldig mva-kode {tax_code_str!r} på trekk; bruk 0, 1, 11 eller 13"
            )
        acct_no = (item.account_number or "").strip() or DEDUCTION_DEFAULT_ACCOUNTS[kind]
        acct = _validate_account(
            accounts, acct_no, f"konto for {kind}", blocked=_BLOCKED_DEDUCTION_ACCOUNTS
        )
        if tax_code_str == "0":
            tax_obj: TaxCode | None = None
            rate = Decimal("0.000000")
        else:
            cached = tax_cache.get(tax_code_str)
            if cached is None:
                resolved_tax = await ledger_service._resolve_tax_code(db, company, tax_code_str)
                resolved_rate = posting.rate_on(resolved_tax, settlement_date)
                cached = (resolved_tax, resolved_rate)
                tax_cache[tax_code_str] = cached
            tax_obj, rate = cached
        if rate > ZERO:
            net, vat = posting.split_gross(gross, rate)
        else:
            net, vat = gross, ZERO
        resolved.append(
            (
                FishingDeductionInput(
                    kind=kind,
                    label=item.label.strip() or kind,
                    amount=gross,
                    account_number=acct.account_number,
                    tax_code=tax_code_str,
                ),
                acct,
                tax_obj,
                net,
                vat,
                rate,
            )
        )
    return resolved


async def preview_fishing_settlement(
    db: AsyncSession,
    *,
    company: Company,
    settlement_date: date,
    sales_org_name: str,
    gross_catch_ex_vat: Decimal,
    vat_code: str = FISHING_VAT_CODE,
    income_account_number: str = "3000",
    bank_account_number: str = BANK_ACCOUNT,
    deductions: list[FishingDeductionInput] | None = None,
    settlement_ref: str | None = None,
    catch_kg: Decimal | None = None,
    species_label: str | None = None,
) -> FishingSettlementPreview:
    """Preview the balanced composite voucher for a Norwegian fishing settlement."""
    if any(
        has_nul_byte(v)
        for v in (
            sales_org_name,
            vat_code,
            income_account_number,
            bank_account_number,
            settlement_ref,
            species_label,
        )
    ):
        raise InvalidFishingSettlementError("feltet inneholder ugyldige tegn")
    cleaned_org = sales_org_name.strip()
    if not cleaned_org:
        raise InvalidFishingSettlementError("salgslag / kjøpernavn kan ikke være tomt")
    try:
        checked_catch = check_money(gross_catch_ex_vat, field_name="fangstverdi", allow_zero=False)
    except ValueError as error:
        raise InvalidFishingSettlementError(str(error)) from error

    checked_vat_code = vat_code.strip()
    if checked_vat_code not in {FISHING_VAT_CODE, "0"}:
        raise InvalidFishingSettlementError(
            "mva-kode for fiskerioppgjør må være 32 (11,11 % råfisk/marine ressurser) eller 0"
        )
    if catch_kg is not None:
        if not catch_kg.is_finite() or catch_kg <= ZERO:
            raise InvalidFishingSettlementError("fangstmengde (kg) må være større enn null")
        if catch_kg > _MAX_LINE_QUANTITY:
            raise InvalidFishingSettlementError("fangstmengde (kg) overstiger maksgrensen")
        exp = catch_kg.as_tuple().exponent
        if not isinstance(exp, int) or exp < -3:
            raise InvalidFishingSettlementError("fangstmengde (kg) kan ha maks tre desimaler")

    accounts = await ledger_service._accounts_by_number(db, company)
    income_acct = _validate_account(
        accounts, income_account_number, "inntektskonto", require_income=True
    )
    bank_acct = _validate_account(accounts, bank_account_number, "bankkonto")
    output_vat_acct = accounts.get(OUTPUT_VAT_ACCOUNT)
    input_vat_acct = accounts.get(INPUT_VAT_ACCOUNT)
    if output_vat_acct is None or input_vat_acct is None:
        raise InvalidFishingSettlementError("kontoplanen mangler mva-kontoer 2700/2710")

    sales_tax = await ledger_service._resolve_tax_code(db, company, checked_vat_code)
    rate = posting.rate_on(sales_tax, settlement_date)
    vat_amount = posting.compute_tax(checked_catch, rate)
    gross_inc_vat = (checked_catch + vat_amount).quantize(Decimal("0.01"))
    try:
        gross_inc_vat = check_money(
            gross_inc_vat, field_name="brutto fangstoppgjør", allow_zero=False
        )
    except ValueError as error:
        raise InvalidFishingSettlementError(str(error)) from error
    if vat_amount > ZERO and not output_vat_acct.is_active:
        raise InactiveAccountError(f"konto {OUTPUT_VAT_ACCOUNT} er deaktivert i kontoplanen")

    resolved_deductions = await _validate_deductions(
        db,
        company=company,
        settlement_date=settlement_date,
        deductions=deductions or [],
        accounts=accounts,
    )
    if any(d_vat > ZERO for _, _, _, _, d_vat, _ in resolved_deductions) and (
        not input_vat_acct.is_active
    ):
        raise InactiveAccountError(f"konto {INPUT_VAT_ACCOUNT} er deaktivert i kontoplanen")
    total_deductions = sum((item.amount for item, _, _, _, _, _ in resolved_deductions), start=ZERO)
    net_payout = (gross_inc_vat - total_deductions).quantize(Decimal("0.01"))
    if net_payout < ZERO:
        raise InvalidFishingSettlementError(
            f"sum trekk ({total_deductions} kr) overstiger brutto fangstoppgjør "
            f"({gross_inc_vat} kr)"
        )

    ref_suffix = f" ({settlement_ref.strip()})" if settlement_ref and settlement_ref.strip() else ""
    preview_lines: list[PreviewVoucherLine] = [
        PreviewVoucherLine(
            account_number=income_acct.account_number,
            account_name=income_acct.description,
            description=f"Fangstoppgjør {cleaned_org}{ref_suffix}",
            debit=ZERO,
            credit=checked_catch,
            tax_code=checked_vat_code,
            tax_amount=vat_amount,
        )
    ]
    if vat_amount > ZERO:
        preview_lines.append(
            PreviewVoucherLine(
                account_number=output_vat_acct.account_number,
                account_name=output_vat_acct.description,
                description="Utgående mva fisk og marine ressurser (11,11 %, kode 32)",
                debit=ZERO,
                credit=vat_amount,
            )
        )
    for item, acct, _d_tax, d_net, d_vat, _d_rate in resolved_deductions:
        preview_lines.append(
            PreviewVoucherLine(
                account_number=acct.account_number,
                account_name=acct.description,
                description=f"{item.label} ({item.kind})",
                debit=d_net,
                credit=ZERO,
                tax_code=item.tax_code if item.tax_code != "0" else None,
                tax_amount=d_vat if d_vat > ZERO else None,
            )
        )
        if d_vat > ZERO:
            preview_lines.append(
                PreviewVoucherLine(
                    account_number=input_vat_acct.account_number,
                    account_name=input_vat_acct.description,
                    description=f"Inngående mva på {item.label}, kode {item.tax_code}",
                    debit=d_vat,
                    credit=ZERO,
                )
            )
    if net_payout > ZERO:
        preview_lines.append(
            PreviewVoucherLine(
                account_number=bank_acct.account_number,
                account_name=bank_acct.description,
                description=f"Netto utbetaling fangstoppgjør {cleaned_org}{ref_suffix}",
                debit=net_payout,
                credit=ZERO,
            )
        )

    cleaned_ref = (
        settlement_ref.strip()[:128] if settlement_ref and settlement_ref.strip() else None
    )
    return FishingSettlementPreview(
        settlement_date=settlement_date,
        sales_org_name=cleaned_org,
        settlement_ref=cleaned_ref,
        gross_catch_ex_vat=checked_catch,
        vat_code=checked_vat_code,
        vat_rate=rate,
        vat_amount=vat_amount,
        gross_catch_inc_vat=gross_inc_vat,
        total_deductions=total_deductions.quantize(Decimal("0.01")),
        net_payout=net_payout,
        catch_kg=catch_kg.quantize(Decimal("0.001")) if catch_kg is not None else None,
        species_label=species_label.strip()[:120]
        if species_label and species_label.strip()
        else None,
        lines=tuple(preview_lines),
    )


async def book_fishing_settlement(
    db: AsyncSession,
    *,
    company: Company,
    settlement_date: date,
    sales_org_name: str,
    gross_catch_ex_vat: Decimal,
    vat_code: str = FISHING_VAT_CODE,
    income_account_number: str = "3000",
    bank_account_number: str = BANK_ACCOUNT,
    deductions: list[FishingDeductionInput] | None = None,
    settlement_ref: str | None = None,
    party_pk: int | None = None,
    catch_kg: Decimal | None = None,
    species_label: str | None = None,
    dimension_value_id: int | None = None,
    created_by_user_id: int | None = None,
) -> tuple[FishingSettlementPreview, Transaction, LineQuantity | None]:
    """Post a balanced fishing settlement voucher and optional catch kg LineQuantity."""
    preview = await preview_fishing_settlement(
        db,
        company=company,
        settlement_date=settlement_date,
        sales_org_name=sales_org_name,
        gross_catch_ex_vat=gross_catch_ex_vat,
        vat_code=vat_code,
        income_account_number=income_account_number,
        bank_account_number=bank_account_number,
        deductions=deductions,
        settlement_ref=settlement_ref,
        catch_kg=catch_kg,
        species_label=species_label,
    )
    if preview.vat_code == FISHING_VAT_CODE and not vatstatus.registered_on(
        company, settlement_date
    ):
        raise NotVatRegisteredError(
            f"selskapet var ikke mva-registrert {settlement_date.isoformat()}, og kan ikke "
            "beregne 11,11 % utgående mva (kode 32)"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, settlement_date.year, on=settlement_date
    )
    await period_locks.require_period_open(db, company=company, on=settlement_date)

    accounts = await ledger_service._accounts_by_number(db, company)
    income_acct = _validate_account(
        accounts, income_account_number, "inntektskonto", require_income=True
    )
    bank_acct = _validate_account(accounts, bank_account_number, "bankkonto")
    output_vat_acct = accounts[OUTPUT_VAT_ACCOUNT]
    input_vat_acct = accounts[INPUT_VAT_ACCOUNT]
    party = (
        None
        if party_pk is None
        else await parties.get_party(db, company=company, party_pk=party_pk)
    )
    if dimension_value_id is not None:
        await _require_dimension_value(db, company, dimension_value_id)

    sales_tax = await ledger_service._resolve_tax_code(db, company, preview.vat_code)
    sales_rate = posting.rate_on(sales_tax, settlement_date)
    sales_vat = posting.compute_tax(preview.gross_catch_ex_vat, sales_rate)

    ref_suffix = f" ({preview.settlement_ref})" if preview.settlement_ref else ""
    tx_lines: list[TransactionLine] = []
    rec_no = 1

    income_line = TransactionLine(
        record_id=str(rec_no),
        account=income_acct,
        party=party,
        description=f"Fangstoppgjør {preview.sales_org_name}{ref_suffix}"[:255],
        debit=ZERO,
        credit=preview.gross_catch_ex_vat,
    )
    posting.set_tax_information(
        income_line,
        tax_code=sales_tax,
        rate=sales_rate,
        basis=preview.gross_catch_ex_vat,
        amount=sales_vat,
    )
    tx_lines.append(income_line)
    rec_no += 1

    if sales_vat > ZERO:
        tx_lines.append(
            TransactionLine(
                record_id=str(rec_no),
                account=output_vat_acct,
                description="Utgående mva fisk og marine ressurser (11,11 %, kode 32)",
                debit=ZERO,
                credit=sales_vat,
            )
        )
        rec_no += 1

    resolved_deductions = await _validate_deductions(
        db,
        company=company,
        settlement_date=settlement_date,
        deductions=deductions or [],
        accounts=accounts,
    )
    for item, acct, d_tax, d_net, d_vat, d_rate in resolved_deductions:
        ded_line = TransactionLine(
            record_id=str(rec_no),
            account=acct,
            description=f"{item.label} ({item.kind})"[:255],
            debit=d_net,
            credit=ZERO,
        )
        if item.tax_code != "0" and d_tax is not None:
            if not vatstatus.registered_on(company, settlement_date):
                raise NotVatRegisteredError(
                    f"selskapet var ikke mva-registrert {settlement_date.isoformat()} for "
                    f"mva-kode {item.tax_code} på trekk"
                )
            posting.set_tax_information(
                ded_line, tax_code=d_tax, rate=d_rate, basis=d_net, amount=d_vat
            )
        tx_lines.append(ded_line)
        rec_no += 1
        if d_vat > ZERO:
            tx_lines.append(
                TransactionLine(
                    record_id=str(rec_no),
                    account=input_vat_acct,
                    description=f"Inngående mva {item.label}, kode {item.tax_code}"[:255],
                    debit=d_vat,
                    credit=ZERO,
                )
            )
            rec_no += 1

    if preview.net_payout > ZERO:
        if bank_acct.account_number == RECEIVABLES_ACCOUNT:
            if party is None:
                raise InvalidFishingSettlementError(
                    f"konto {bank_acct.account_number} krever at motpart oppgis"
                )
            if party.party_type is not PartyType.KUNDE:
                raise InvalidFishingSettlementError("konto 1500 krever en kunde som motpart")
        elif bank_acct.account_number == PAYABLES_ACCOUNT:
            if party is None:
                raise InvalidFishingSettlementError(
                    f"konto {bank_acct.account_number} krever at motpart oppgis"
                )
            if party.party_type is not PartyType.LEVERANDOR:
                raise InvalidFishingSettlementError("konto 2400 krever en leverandør som motpart")
        tx_lines.append(
            TransactionLine(
                record_id=str(rec_no),
                account=bank_acct,
                party=(
                    party
                    if bank_acct.account_number in {RECEIVABLES_ACCOUNT, PAYABLES_ACCOUNT}
                    else None
                ),
                description=f"Netto utbetaling fangstoppgjør {preview.sales_org_name}{ref_suffix}"[
                    :255
                ],
                debit=preview.net_payout,
                credit=ZERO,
            )
        )

    journal = await ensure_bilag_journal(db, company)
    tx_no = await ledger_service._next_voucher_number(db, journal.id, financial_year.year)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=tx_no,
        financial_year=financial_year.year,
        period=settlement_date.month,
        transaction_date=settlement_date,
        gl_posting_date=settlement_date,
        description=f"Fiskerioppgjør {preview.sales_org_name}{ref_suffix}"[:255],
        voucher_type=FISHING_VOUCHER_TYPE,
        source_document_id=preview.settlement_ref,
        created_by_user_id=created_by_user_id,
    )
    tx.lines = tx_lines
    posting.post(tx)
    db.add(tx)
    await db.flush()

    qty_row: LineQuantity | None = None
    if preview.catch_kg is not None and preview.catch_kg > ZERO:
        qty_row = await record_line_quantity(
            db,
            company=company,
            transaction_pk=tx.id,
            quantity=preview.catch_kg,
            unit="kg",
            item_label=preview.species_label or "Fangst",
            dimension_value_id=dimension_value_id,
            created_by_user_id=created_by_user_id,
        )

    return preview, tx, qty_row


# --- Farming / Production Quantities (LineQuantity) -----------------------------


@dataclass(frozen=True)
class LineQuantityView:
    id: int
    transaction_pk: int
    voucher_no: str
    transaction_date: date
    dimension_value_id: int | None
    dimension_value_code: str | None
    dimension_value_label: str | None
    quantity: Decimal
    unit: str
    item_label: str
    created_at: datetime


@dataclass(frozen=True)
class QuantitySummaryRow:
    dimension_value_id: int | None
    dimension_value_code: str | None
    dimension_value_label: str | None
    unit: str
    item_label: str
    total_quantity: Decimal
    entry_count: int


async def _require_company_transaction(
    db: AsyncSession, company: Company, transaction_pk: int
) -> Transaction:
    if not is_valid_pg_int32(transaction_pk):
        raise VoucherNotFoundError("finner ikke bilaget i dette selskapet")
    tx = await db.scalar(
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(Transaction.id == transaction_pk, Journal.company_id == company.id)
    )
    if tx is None:
        raise VoucherNotFoundError("finner ikke bilaget i dette selskapet")
    if tx.posted_at is None:
        raise InvalidLineQuantityError("kan bare registrere mengde på et bokført bilag")
    return tx


async def _require_dimension_value(
    db: AsyncSession, company: Company, dimension_value_id: int
) -> DimensionValue:
    if not is_valid_pg_int32(dimension_value_id):
        raise DimensionNotFoundError("finner ikke driftsgrenen/dimensjonsverdien i dette selskapet")
    dim_val = await db.scalar(
        select(DimensionValue)
        .join(DimensionType, DimensionType.id == DimensionValue.dimension_type_id)
        .where(
            DimensionValue.id == dimension_value_id,
            DimensionType.company_id == company.id,
        )
    )
    if dim_val is None:
        raise DimensionNotFoundError("finner ikke driftsgrenen/dimensjonsverdien i dette selskapet")
    return dim_val


async def record_line_quantity(
    db: AsyncSession,
    *,
    company: Company,
    transaction_pk: int,
    quantity: Decimal,
    unit: str,
    item_label: str,
    dimension_value_id: int | None = None,
    created_by_user_id: int | None = None,
) -> LineQuantity:
    """Attach a physical quantity record to a posted voucher belonging to ``company``."""
    if has_nul_byte(unit) or has_nul_byte(item_label):
        raise InvalidLineQuantityError("feltet inneholder ugyldige tegn")
    await _require_company_transaction(db, company, transaction_pk)
    if dimension_value_id is not None:
        await _require_dimension_value(db, company, dimension_value_id)

    cleaned_unit = unit.strip().lower()
    if cleaned_unit not in QUANTITY_UNITS:
        allowed = ", ".join(QUANTITY_UNITS)
        raise InvalidLineQuantityError(f"ugyldig enhet {unit!r}. Gyldige enheter er {allowed}")
    cleaned_label = item_label.strip()
    if not cleaned_label:
        raise InvalidLineQuantityError("vare-/mengdebeskrivelse kan ikke være tom")
    if not quantity.is_finite() or quantity == Decimal("0"):
        raise InvalidLineQuantityError("mengde må være et gyldig tall ulik null")
    if abs(quantity) > _MAX_LINE_QUANTITY:
        raise InvalidLineQuantityError("mengde overstiger maksgrensen")
    exp = quantity.as_tuple().exponent
    if not isinstance(exp, int) or exp < -3:
        raise InvalidLineQuantityError("mengde kan ha maks tre desimaler")

    row = LineQuantity(
        company_id=company.id,
        transaction_pk=transaction_pk,
        dimension_value_id=dimension_value_id,
        quantity=quantity.quantize(Decimal("0.001")),
        unit=cleaned_unit,
        item_label=cleaned_label[:120],
        created_by_user_id=created_by_user_id,
        created_at=utc_now(),
    )
    db.add(row)
    await db.flush()
    return row


async def list_line_quantities(
    db: AsyncSession,
    *,
    company: Company,
    year: int | None = None,
    dimension_value_id: int | None = None,
    unit: str | None = None,
    transaction_pk: int | None = None,
) -> list[LineQuantityView]:
    """List recorded physical quantities scoped to ``company``."""
    query = (
        select(
            LineQuantity,
            Transaction.transaction_id,
            Transaction.transaction_date,
            DimensionValue.value,
            DimensionValue.description,
        )
        .join(Transaction, Transaction.id == LineQuantity.transaction_pk)
        .outerjoin(DimensionValue, DimensionValue.id == LineQuantity.dimension_value_id)
        .where(LineQuantity.company_id == company.id)
    )
    if year is not None:
        query = query.where(Transaction.financial_year == year)
    if dimension_value_id is not None:
        if not is_valid_pg_int32(dimension_value_id):
            return []
        query = query.where(LineQuantity.dimension_value_id == dimension_value_id)
    if unit is not None and unit.strip():
        cleaned = unit.strip().lower()
        if cleaned not in QUANTITY_UNITS:
            raise InvalidLineQuantityError(f"ugyldig enhetsfilter: {unit!r}")
        query = query.where(LineQuantity.unit == cleaned)
    if transaction_pk is not None:
        if not is_valid_pg_int32(transaction_pk):
            return []
        query = query.where(LineQuantity.transaction_pk == transaction_pk)

    ordered = query.order_by(Transaction.transaction_date.desc(), LineQuantity.id.desc())
    rows = (await db.execute(ordered)).all()
    return [
        LineQuantityView(
            id=qty.id,
            transaction_pk=qty.transaction_pk,
            voucher_no=str(tx_no),
            transaction_date=tx_date,
            dimension_value_id=qty.dimension_value_id,
            dimension_value_code=str(dim_val) if dim_val is not None else None,
            dimension_value_label=str(dim_desc) if dim_desc is not None else None,
            quantity=qty.quantity,
            unit=qty.unit,
            item_label=qty.item_label,
            created_at=qty.created_at,
        )
        for qty, tx_no, tx_date, dim_val, dim_desc in rows
    ]


async def summarize_line_quantities(
    db: AsyncSession,
    *,
    company: Company,
    year: int | None = None,
) -> list[QuantitySummaryRow]:
    """Aggregate recorded quantities on active posted vouchers by driftsgren, unit, and label."""
    reversal = aliased(Transaction, name="qty_reversal")
    query = (
        select(
            LineQuantity.dimension_value_id,
            DimensionValue.value,
            DimensionValue.description,
            LineQuantity.unit,
            LineQuantity.item_label,
            func.sum(LineQuantity.quantity),
            func.count(LineQuantity.id),
        )
        .join(Transaction, Transaction.id == LineQuantity.transaction_pk)
        .outerjoin(DimensionValue, DimensionValue.id == LineQuantity.dimension_value_id)
        .where(
            LineQuantity.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            ~select(reversal.id)
            .where(
                reversal.reverses_transaction_pk == Transaction.id,
                reversal.posted_at.is_not(None),
            )
            .exists(),
        )
        .group_by(
            LineQuantity.dimension_value_id,
            DimensionValue.value,
            DimensionValue.description,
            LineQuantity.unit,
            LineQuantity.item_label,
        )
        .order_by(DimensionValue.value, LineQuantity.unit, LineQuantity.item_label)
    )
    if year is not None:
        query = query.where(Transaction.financial_year == year)

    rows = (await db.execute(query)).all()
    return [
        QuantitySummaryRow(
            dimension_value_id=dim_id,
            dimension_value_code=str(dim_code) if dim_code is not None else None,
            dimension_value_label=str(dim_desc) if dim_desc is not None else None,
            unit=str(unit),
            item_label=str(label),
            total_quantity=Decimal(total).quantize(Decimal("0.001")),
            entry_count=int(cnt),
        )
        for dim_id, dim_code, dim_desc, unit, label, total, cnt in rows
    ]
