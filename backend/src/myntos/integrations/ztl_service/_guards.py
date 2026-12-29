"""Duplicate-payment guards for live PSD2 supplier, MVA, and payroll initiations.

Delegates supplier-invoice and payroll duplicate checks to the shared
cross-channel guard in :mod:`myntos.domain.bank.pain001_guards` so BOTH
exported ``pain.001`` batches AND active/completed/uncertain PSD2 payments
block duplicate payouts. Payments whose prior instructions ended in ``Failed``,
``Rejected``, or ``Cancelled`` (including failed individual recipients inside a
``PartiallyFailed`` payroll) may be retried cleanly.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.bank.errors import OpenBankingConflictError
from myntos.domain.bank.pain001_guards import (
    OutgoingPaymentConflict,
    find_outgoing_payroll_payment,
    find_outgoing_supplier_invoice_payment,
    normalize_payment_account_key,
)
from myntos.domain.bank.payment_models import BankPaymentInstruction

from ._common import INACTIVE_PAYMENT_STATUSES

normalize_creditor_account_key = normalize_payment_account_key


def raise_supplier_invoice_conflict(
    conflict: OutgoingPaymentConflict,
    *,
    invoice_number: str,
) -> None:
    """Raise ``OpenBankingConflictError`` for a cross-channel supplier-invoice duplicate."""
    if conflict.channel == "pain001":
        raise OpenBankingConflictError(
            f"Leverandørfaktura {invoice_number} er allerede eksportert i betalingsbunt "
            f"{conflict.reference} (status: {conflict.status}). "
            "Kontroller betalingsbunten før du sender via PSD2."
        )
    raise OpenBankingConflictError(
        f"Leverandørfaktura {invoice_number} har allerede en aktiv eller fullført "
        f"bankbetaling (status: {conflict.status}). "
        "Avbryt eller bokfør den eksisterende betalingen før du oppretter en ny."
    )


def raise_payroll_conflict(
    conflict: OutgoingPaymentConflict,
    *,
    is_tax: bool,
) -> None:
    """Raise ``OpenBankingConflictError`` for a cross-channel payroll duplicate."""
    if conflict.channel == "pain001":
        if is_tax:
            raise OpenBankingConflictError(
                "Forskuddstrekk for denne lønnskjøringen er allerede eksportert i betalingsbunt "
                f"{conflict.reference} (status: {conflict.status}). "
                "Kontroller betalingsbunten før du sender via PSD2."
            )
        raise OpenBankingConflictError(
            "Lønnskjøringen er allerede eksportert i betalingsbunt "
            f"{conflict.reference} (status: {conflict.status}). "
            "Kontroller betalingsbunten før du sender via PSD2."
        )
    if is_tax:
        raise OpenBankingConflictError(
            "Forskuddstrekk for denne lønnskjøringen har allerede en aktiv eller fullført "
            f"bankbetaling (status: {conflict.status}). "
            "Avbryt eller bokfør den eksisterende betalingen før du oppretter en ny."
        )
    raise OpenBankingConflictError(
        "Lønnskjøringen har allerede en aktiv eller fullført bankbetaling "
        f"(status: {conflict.status}). "
        "Avbryt eller bokfør den eksisterende betalingen før du oppretter en ny."
    )


async def find_active_supplier_invoice_payment(
    db: AsyncSession,
    *,
    company_id: int,
    supplier_invoice_id: int,
    exclude_instruction_id: int | None = None,
    exclude_batch_id: int | None = None,
    invoice_total: Decimal | None = None,
    requested_amount: Decimal | None = None,
    invoice_currency: str | None = None,
) -> OutgoingPaymentConflict | None:
    """Return any active/completed PSD2 payment or exported pain.001 batch for this bill."""
    return await find_outgoing_supplier_invoice_payment(
        db,
        company_id=company_id,
        supplier_invoice_id=supplier_invoice_id,
        include_open_batches=False,
        exclude_instruction_id=exclude_instruction_id,
        exclude_batch_id=exclude_batch_id,
        invoice_total=invoice_total,
        requested_amount=requested_amount,
        invoice_currency=invoice_currency,
    )


async def find_active_mva_filing_payment(
    db: AsyncSession,
    *,
    company_id: int,
    mva_filing_id: int,
    exclude_instruction_id: int | None = None,
) -> BankPaymentInstruction | None:
    """Return any active, uncertain, or completed PSD2 payment linked to ``mva_filing_id``."""
    stmt = (
        select(BankPaymentInstruction)
        .where(
            BankPaymentInstruction.company_id == company_id,
            BankPaymentInstruction.mva_filing_id == mva_filing_id,
            BankPaymentInstruction.status.notin_(tuple(INACTIVE_PAYMENT_STATUSES)),
        )
        .order_by(BankPaymentInstruction.id.desc())
        .limit(1)
    )
    if exclude_instruction_id is not None:
        stmt = stmt.where(BankPaymentInstruction.id != exclude_instruction_id)
    existing: BankPaymentInstruction | None = await db.scalar(stmt)
    return existing


async def find_active_batch_item_payment(
    db: AsyncSession,
    *,
    company_id: int,
    payment_batch_item_id: int,
    exclude_instruction_id: int | None = None,
) -> BankPaymentInstruction | None:
    """Return any live, completed, or ``Unknown`` PSD2 instruction for a payment-batch line."""
    stmt = (
        select(BankPaymentInstruction)
        .where(
            BankPaymentInstruction.company_id == company_id,
            BankPaymentInstruction.payment_batch_item_id == payment_batch_item_id,
            BankPaymentInstruction.status.notin_(tuple(INACTIVE_PAYMENT_STATUSES)),
        )
        .order_by(BankPaymentInstruction.id.desc())
        .limit(1)
    )
    if exclude_instruction_id is not None:
        stmt = stmt.where(BankPaymentInstruction.id != exclude_instruction_id)
    existing: BankPaymentInstruction | None = await db.scalar(stmt)
    return existing


async def find_active_payroll_payment(
    db: AsyncSession,
    *,
    company_id: int,
    payroll_run_id: int,
    purpose_code: str,
    creditor_account: str | None = None,
    recipient_accounts: Sequence[str] = (),
    recipient_employee_ids: Sequence[int] = (),
    is_domestic_payroll_batch: bool = False,
    exclude_instruction_id: int | None = None,
    exclude_batch_id: int | None = None,
) -> OutgoingPaymentConflict | None:
    """Return an active/completed PSD2 or exported pain.001 conflict for a payroll run leg."""
    _ = is_domestic_payroll_batch
    return await find_outgoing_payroll_payment(
        db,
        company_id=company_id,
        payroll_run_id=payroll_run_id,
        purpose_code=purpose_code,
        creditor_account=creditor_account,
        recipient_accounts=recipient_accounts,
        recipient_employee_ids=recipient_employee_ids,
        include_open_batches=False,
        exclude_instruction_id=exclude_instruction_id,
        exclude_batch_id=exclude_batch_id,
    )
