"""Dataclasses, error builder, and explicit-VAT resolution for expense spreadsheet imports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from myntos.domain.ledger import posting
from myntos.domain.ledger.cashflow import CashFlowType
from myntos.domain.ledger.chart import NO_VAT_CODE, SeedTaxCode
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.service.allocation import resolve_explicit_vat


@dataclass(frozen=True)
class ExpenseImportOutcome:
    row_number: int
    expense_date: date | None
    due_date: date | None
    invoice_number: str | None
    supplier_name: str
    party_action: str  # "existing" | "will_create" | "created" | "none" | "error"
    description: str
    category_code: str
    category_label: str
    account_number: str
    tax_code: str
    currency: str
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal
    payment_mode: Literal["betalt", "ubetalt"]
    status: str  # "preview" | "booked_paid" | "registered_unpaid" | "error"
    message: str
    voucher_id: int | None = None
    voucher_no: str | None = None
    supplier_invoice_id: int | None = None


@dataclass(frozen=True)
class ExpenseSpreadsheetImportResult:
    dry_run: bool
    default_status: Literal["betalt", "ubetalt"]
    total_rows: int
    valid_count: int
    booked_paid_count: int
    registered_unpaid_count: int
    error_count: int
    total_net: Decimal
    total_vat: Decimal
    total_gross: Decimal
    rows: tuple[ExpenseImportOutcome, ...]


@dataclass(frozen=True)
class _ResolvedVatSplit:
    preview_net: Decimal
    preview_vat: Decimal
    explicit_vat_override: Decimal | None
    unpaid_split_lines: tuple[tuple[Decimal, str, str], ...] | None


def _expense_error_outcome(
    *,
    row_number: int,
    invoice_number: str,
    supplier_name: str,
    description: str,
    currency: str,
    message: str,
    expense_date: date | None = None,
    due_date: date | None = None,
    category: CashFlowType,
    account_number: str | None = None,
    tax_code: str = NO_VAT_CODE,
    payment_mode: Literal["betalt", "ubetalt"],
) -> ExpenseImportOutcome:
    return ExpenseImportOutcome(
        row_number=row_number,
        expense_date=expense_date,
        due_date=due_date,
        invoice_number=invoice_number or None,
        supplier_name=supplier_name,
        party_action="error",
        description=description or supplier_name or category.label,
        category_code=category.code,
        category_label=category.label,
        account_number=account_number or category.account_number,
        tax_code=tax_code,
        currency=currency,
        net_amount=ZERO,
        vat_amount=ZERO,
        gross_amount=ZERO,
        payment_mode=payment_mode,
        status="error",
        message=message,
    )


def _resolve_expense_vat_split(
    *,
    gross_amount: Decimal,
    vat_input: Decimal | None,
    tax_code: str,
    tax_rate: Decimal,
    seed_tax: SeedTaxCode | None,
    payment_mode: Literal["betalt", "ubetalt"],
) -> tuple[_ResolvedVatSplit | None, str | None]:
    """Resolve preview net/VAT, optional explicit VAT override, and unpaid partial-VAT split."""
    if seed_tax is not None and seed_tax.vat_only:
        return _ResolvedVatSplit(ZERO, gross_amount, None, None), None
    if seed_tax is not None and seed_tax.reverse_charge:
        return _ResolvedVatSplit(
            gross_amount, posting.compute_tax(gross_amount, tax_rate), None, None
        ), None
    if vat_input is None or tax_code == NO_VAT_CODE or tax_rate <= ZERO:
        preview_net, preview_vat = posting.split_gross(gross_amount, tax_rate)
        return _ResolvedVatSplit(preview_net, preview_vat, None, None), None

    try:
        taxable_net, resolved_vat, vat_free = resolve_explicit_vat(
            gross_amount,
            tax_rate,
            tax_code=tax_code,
            seed=seed_tax,
            vat_amount=vat_input,
        )
    except LedgerError as err:
        return None, str(err)

    if vat_free < ZERO:
        return (
            None,
            f"oppgitt mva-beløp ({vat_input:.2f}) overstiger mva-satsen for mva-kode {tax_code}",
        )

    preview_vat = resolved_vat
    preview_net = quantize_money(gross_amount - resolved_vat)
    unpaid_split_lines: tuple[tuple[Decimal, str, str], ...] | None = None
    if payment_mode == "ubetalt":
        if vat_free > ZERO:
            taxable_gross = quantize_money(taxable_net + resolved_vat)
            if taxable_net <= ZERO or abs(
                posting.split_gross(taxable_gross, tax_rate)[1] - resolved_vat
            ) > Decimal("0.01"):
                return (
                    None,
                    f"oppgitt mva-beløp ({vat_input:.2f}) stemmer ikke med "
                    f"mva-kode {tax_code} for ubetalt leverandørfaktura",
                )
            unpaid_split_lines = (
                (taxable_gross, tax_code, ""),
                (vat_free, NO_VAT_CODE, " (mva-fri del)"),
            )
        elif abs(posting.split_gross(gross_amount, tax_rate)[1] - resolved_vat) > Decimal("0.02"):
            return (
                None,
                f"oppgitt mva-beløp ({vat_input:.2f}) stemmer ikke med "
                f"mva-kode {tax_code} for ubetalt leverandørfaktura",
            )
    return _ResolvedVatSplit(preview_net, preview_vat, resolved_vat, unpaid_split_lines), None
