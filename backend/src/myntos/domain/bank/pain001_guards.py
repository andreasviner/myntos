"""Shared cross-channel outgoing payment duplicate guards (pain.001 batches + PSD2).

Used by both ISO 20022 ``pain.001`` remittering batches and live ZTL PSD2
payments/payroll so neither channel can double-pay a supplier invoice or
payroll run that is already on its way out via the other channel (or sitting
in another open payment batch).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.bank.errors import PaymentBatchStateError
from myntos.domain.bank.payment_models import (
    BankPaymentInstruction,
    BankPaymentKind,
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchStatus,
    PaymentItemKind,
    PaymentItemStatus,
)
from myntos.domain.ledger.posting import ORE, ZERO

__all__ = [
    "EXPORTED_OR_SENT_BATCH_STATUSES",
    "INACTIVE_PSD2_PAYMENT_STATUSES",
    "OPEN_BATCH_STATUSES",
    "ActivePayrollRecipient",
    "OutgoingPaymentConflict",
    "active_payroll_recipients_for_run",
    "batch_was_exported_as_pain001",
    "find_batch_active_psd2_instructions",
    "find_outgoing_payroll_payment",
    "find_outgoing_supplier_invoice_payment",
    "normalize_payment_account_key",
    "payroll_recipient_matches",
    "raise_batch_conflict",
]

# Shared cross-channel payment status sets used by both pain.001 batches and PSD2.
INACTIVE_PSD2_PAYMENT_STATUSES = frozenset({"Failed", "Rejected", "Cancelled"})
OPEN_BATCH_STATUSES = frozenset(
    {
        PaymentBatchStatus.UTKAST.value,
        PaymentBatchStatus.GODKJENT.value,
        PaymentBatchStatus.EKSPORTERT.value,
        PaymentBatchStatus.SENDT.value,
        PaymentBatchStatus.DELVIS_BETALT.value,
    }
)
EXPORTED_OR_SENT_BATCH_STATUSES = frozenset(
    {
        PaymentBatchStatus.EKSPORTERT.value,
        PaymentBatchStatus.SENDT.value,
        PaymentBatchStatus.BETALT.value,
        PaymentBatchStatus.DELVIS_BETALT.value,
    }
)


@dataclass(frozen=True)
class OutgoingPaymentConflict:
    """An existing open/exported batch item or active PSD2 payment already covering an item."""

    channel: Literal["psd2", "pain001"]
    status: str
    reference: str
    instruction_id: int | None = None
    batch_id: int | None = None


@dataclass(frozen=True)
class ActivePayrollRecipient:
    """One employee salary payout already active or completed across PSD2 or pain.001."""

    account: str
    name_key: str
    amount_key: str
    employee_id: int | None
    channel: Literal["psd2", "pain001"]
    status: str
    reference: str
    instruction_id: int | None = None
    batch_id: int | None = None


def normalize_payment_account_key(raw: str | None) -> str:
    """Strip spaces/punctuation and uppercase a BBAN or IBAN for duplicate comparison."""
    if not raw:
        return ""
    return re.sub(r"[\s.-]+", "", raw.strip().upper())


def batch_was_exported_as_pain001(batch: PaymentBatch) -> bool:
    """True when ``batch`` has already been exported as an ISO 20022 pain.001 file."""
    return (
        batch.exported_at is not None
        or batch.pain001_sha256 is not None
        or batch.status == PaymentBatchStatus.EKSPORTERT.value
    )


def raise_batch_conflict(
    conflict: OutgoingPaymentConflict,
    *,
    subject_nb: str,
) -> None:
    """Raise a consistent ``PaymentBatchStateError`` describing a cross-channel conflict."""
    if conflict.channel == "pain001":
        raise PaymentBatchStateError(
            f"{subject_nb} ligger allerede i betalingsbunt {conflict.reference} "
            f"(status: {conflict.status})"
        )
    raise PaymentBatchStateError(
        f"{subject_nb} har allerede en aktiv eller fullført PSD2-betaling "
        f"(status: {conflict.status})"
    )


async def find_batch_active_psd2_instructions(
    db: AsyncSession,
    *,
    company_id: int,
    batch_id: int,
) -> list[BankPaymentInstruction]:
    """Return all non-inactive PSD2 payment instructions created from ``batch_id``."""
    return list(
        await db.scalars(
            select(BankPaymentInstruction)
            .where(
                BankPaymentInstruction.company_id == company_id,
                BankPaymentInstruction.payment_batch_id == batch_id,
                BankPaymentInstruction.status.notin_(tuple(INACTIVE_PSD2_PAYMENT_STATUSES)),
            )
            .order_by(BankPaymentInstruction.id.asc())
        )
    )


def _active_recipients_from_instruction(
    instr: BankPaymentInstruction,
) -> list[ActivePayrollRecipient]:
    """Extract non-failed salary recipients from a single PSD2 payment instruction.

    For ``PartiallyFailed`` domestic payroll batches, recipients whose individual
    status in ``payroll_transactions_json`` is ``Rejected``, ``Failed``, or
    ``Cancelled`` are excluded so they can be retried without double-paying
    employees whose payouts already succeeded.
    """
    if instr.status in INACTIVE_PSD2_PAYMENT_STATUSES:
        return []
    if (
        instr.kind == BankPaymentKind.PAYROLL.value
        and isinstance(instr.payroll_transactions_json, list)
        and instr.payroll_transactions_json
    ):
        out: list[ActivePayrollRecipient] = []
        for entry in instr.payroll_transactions_json:
            if not isinstance(entry, dict):
                continue
            entry_status = str(entry.get("status") or instr.status).strip()
            if entry_status in INACTIVE_PSD2_PAYMENT_STATUSES:
                continue
            raw_acct = entry.get("account")
            raw_name = entry.get("name")
            raw_amt = entry.get("amount")
            raw_eid = entry.get("employeeId")
            out.append(
                ActivePayrollRecipient(
                    account=normalize_payment_account_key(
                        raw_acct if isinstance(raw_acct, str) else None
                    ),
                    name_key=raw_name.strip().lower() if isinstance(raw_name, str) else "",
                    amount_key=str(raw_amt).strip() if raw_amt is not None else "",
                    employee_id=raw_eid if isinstance(raw_eid, int) else None,
                    channel="psd2",
                    status=entry_status,
                    reference=instr.end_to_end_id,
                    instruction_id=instr.id,
                    batch_id=instr.payment_batch_id,
                )
            )
        return out
    return [
        ActivePayrollRecipient(
            account=normalize_payment_account_key(instr.creditor_account),
            name_key=(instr.creditor_name or "").strip().lower(),
            amount_key=f"{instr.amount.quantize(ORE):.2f}",
            employee_id=None,
            channel="psd2",
            status=instr.status,
            reference=instr.end_to_end_id,
            instruction_id=instr.id,
            batch_id=instr.payment_batch_id,
        )
    ]


def payroll_recipient_matches(
    active: ActivePayrollRecipient,
    *,
    account: str | None = None,
    employee_id: int | None = None,
    name: str | None = None,
    amount: Decimal | None = None,
) -> bool:
    """True when an active/completed salary payout covers the candidate recipient."""
    if employee_id is not None and active.employee_id is not None:
        return active.employee_id == employee_id
    norm_acct = normalize_payment_account_key(account)
    if norm_acct and active.account and norm_acct == active.account:
        return True
    if active.employee_id is None and name:
        norm_name = name.strip().lower()
        if norm_name and active.name_key == norm_name:
            if amount is not None and active.amount_key:
                return active.amount_key == f"{amount.quantize(ORE):.2f}"
            if amount is None and not norm_acct:
                return True
    return False


async def active_payroll_recipients_for_run(
    db: AsyncSession,
    *,
    company_id: int,
    payroll_run_id: int,
    include_open_batches: bool = False,
    exclude_instruction_id: int | None = None,
    exclude_batch_id: int | None = None,
) -> list[ActivePayrollRecipient]:
    """Return every active or completed salary recipient on ``payroll_run_id`` across channels."""
    psd2_stmt = (
        select(BankPaymentInstruction)
        .outerjoin(
            PaymentBatchItem,
            BankPaymentInstruction.payment_batch_item_id == PaymentBatchItem.id,
        )
        .where(
            BankPaymentInstruction.company_id == company_id,
            or_(
                BankPaymentInstruction.payroll_run_id == payroll_run_id,
                and_(
                    PaymentBatchItem.company_id == company_id,
                    PaymentBatchItem.payroll_run_id == payroll_run_id,
                ),
            ),
            BankPaymentInstruction.status.notin_(tuple(INACTIVE_PSD2_PAYMENT_STATUSES)),
        )
        .order_by(BankPaymentInstruction.id.desc())
    )
    if exclude_instruction_id is not None:
        psd2_stmt = psd2_stmt.where(BankPaymentInstruction.id != exclude_instruction_id)
    psd2_rows = list(await db.scalars(psd2_stmt))

    active: list[ActivePayrollRecipient] = []
    for row in psd2_rows:
        if (row.purpose_code or "").strip().upper() == "TAXS":
            continue
        active.extend(_active_recipients_from_instruction(row))

    batch_statuses = (
        OPEN_BATCH_STATUSES | {PaymentBatchStatus.BETALT.value}
        if include_open_batches
        else EXPORTED_OR_SENT_BATCH_STATUSES
    )
    batch_stmt = (
        select(PaymentBatchItem, PaymentBatch)
        .join(PaymentBatch, PaymentBatchItem.batch_id == PaymentBatch.id)
        .where(
            PaymentBatch.company_id == company_id,
            PaymentBatchItem.company_id == company_id,
            PaymentBatchItem.payroll_run_id == payroll_run_id,
            PaymentBatchItem.item_kind == PaymentItemKind.NETTOLONN.value,
            PaymentBatchItem.status != PaymentItemStatus.AVVIST.value,
            PaymentBatch.status.in_(tuple(batch_statuses)),
        )
        .order_by(PaymentBatch.id.desc(), PaymentBatchItem.id.desc())
    )
    if exclude_batch_id is not None:
        batch_stmt = batch_stmt.where(PaymentBatch.id != exclude_batch_id)
    for item, batch in (await db.execute(batch_stmt)).all():
        active.append(
            ActivePayrollRecipient(
                account=normalize_payment_account_key(item.creditor_account),
                name_key=(item.creditor_name or "").strip().lower(),
                amount_key=f"{item.amount.quantize(ORE):.2f}",
                employee_id=item.employee_id,
                channel="pain001",
                status=batch.status,
                reference=batch.batch_reference,
                batch_id=batch.id,
            )
        )
    return active


async def find_outgoing_supplier_invoice_payment(
    db: AsyncSession,
    *,
    company_id: int,
    supplier_invoice_id: int,
    include_open_batches: bool = False,
    exclude_instruction_id: int | None = None,
    exclude_batch_id: int | None = None,
    invoice_total: Decimal | None = None,
    requested_amount: Decimal | None = None,
) -> OutgoingPaymentConflict | None:
    """Shared cross-channel duplicate check for a supplier invoice (PSD2 + pain.001 batches).

    Covers:
    - Any non-inactive ``BankPaymentInstruction`` (including ``Unsigned``, ``InProgress``,
      ``Unknown`` after timeout, and ``Completed`` even after voucher reversal).
    - Any non-rejected ``PaymentBatchItem`` in an exported/sent/paid batch, plus draft/approved
      open batches when ``include_open_batches=True``.

    When ``invoice_total`` is provided and every prior hit is a settled partial payment whose
    combined total still leaves room for ``requested_amount``, returns ``None`` so genuinely
    part-paid supplier invoices can settle their remaining balance cleanly.
    """
    psd2_stmt = (
        select(BankPaymentInstruction)
        .outerjoin(
            PaymentBatchItem,
            BankPaymentInstruction.payment_batch_item_id == PaymentBatchItem.id,
        )
        .where(
            BankPaymentInstruction.company_id == company_id,
            or_(
                BankPaymentInstruction.supplier_invoice_id == supplier_invoice_id,
                and_(
                    PaymentBatchItem.company_id == company_id,
                    PaymentBatchItem.supplier_invoice_id == supplier_invoice_id,
                ),
            ),
            BankPaymentInstruction.status.notin_(tuple(INACTIVE_PSD2_PAYMENT_STATUSES)),
        )
        .order_by(BankPaymentInstruction.id.desc())
    )
    if exclude_instruction_id is not None:
        psd2_stmt = psd2_stmt.where(BankPaymentInstruction.id != exclude_instruction_id)
    psd2_rows = list(await db.scalars(psd2_stmt))

    completed_psd2_total = ZERO
    completed_batch_item_ids: set[int] = set()
    latest_completed: OutgoingPaymentConflict | None = None
    for row in psd2_rows:
        if row.status != "Completed":
            return OutgoingPaymentConflict(
                channel="psd2",
                status=row.status,
                reference=row.end_to_end_id,
                instruction_id=row.id,
                batch_id=row.payment_batch_id,
            )
        completed_psd2_total += row.amount
        if row.payment_batch_item_id is not None:
            completed_batch_item_ids.add(row.payment_batch_item_id)
        if latest_completed is None:
            latest_completed = OutgoingPaymentConflict(
                channel="psd2",
                status=row.status,
                reference=row.end_to_end_id,
                instruction_id=row.id,
                batch_id=row.payment_batch_id,
            )

    batch_statuses = (
        OPEN_BATCH_STATUSES | {PaymentBatchStatus.BETALT.value}
        if include_open_batches
        else EXPORTED_OR_SENT_BATCH_STATUSES
    )
    batch_stmt = (
        select(PaymentBatchItem, PaymentBatch)
        .join(PaymentBatch, PaymentBatchItem.batch_id == PaymentBatch.id)
        .where(
            PaymentBatch.company_id == company_id,
            PaymentBatchItem.company_id == company_id,
            PaymentBatchItem.supplier_invoice_id == supplier_invoice_id,
            PaymentBatchItem.status != PaymentItemStatus.AVVIST.value,
            PaymentBatch.status.in_(tuple(batch_statuses)),
        )
        .order_by(PaymentBatch.id.desc(), PaymentBatchItem.id.desc())
    )
    if exclude_batch_id is not None:
        batch_stmt = batch_stmt.where(PaymentBatch.id != exclude_batch_id)

    completed_batch_only_total = ZERO
    for item, batch in (await db.execute(batch_stmt)).all():
        is_settled_item = item.status == PaymentItemStatus.BETALT.value and batch.status in {
            PaymentBatchStatus.BETALT.value,
            PaymentBatchStatus.DELVIS_BETALT.value,
        }
        if not is_settled_item:
            return OutgoingPaymentConflict(
                channel="pain001",
                status=batch.status,
                reference=batch.batch_reference,
                batch_id=batch.id,
            )
        if item.id not in completed_batch_item_ids:
            completed_batch_only_total += item.amount
        if latest_completed is None:
            latest_completed = OutgoingPaymentConflict(
                channel="pain001",
                status=batch.status,
                reference=batch.batch_reference,
                batch_id=batch.id,
            )

    if latest_completed is None:
        return None
    completed_total = completed_psd2_total + completed_batch_only_total
    if invoice_total is None or completed_total >= invoice_total:
        return latest_completed
    if requested_amount is not None and completed_total + requested_amount > invoice_total:
        return latest_completed
    return None


async def find_outgoing_payroll_payment(
    db: AsyncSession,
    *,
    company_id: int,
    payroll_run_id: int,
    purpose_code: str,
    creditor_account: str | None = None,
    recipient_accounts: Sequence[str] = (),
    recipient_employee_ids: Sequence[int] = (),
    include_open_batches: bool = False,
    exclude_instruction_id: int | None = None,
    exclude_batch_id: int | None = None,
) -> OutgoingPaymentConflict | None:
    """Shared cross-channel duplicate check for a payroll run leg (``SALA`` or ``TAXS``)."""
    norm_purpose = (purpose_code or "SALA").strip().upper()
    batch_statuses = (
        OPEN_BATCH_STATUSES | {PaymentBatchStatus.BETALT.value}
        if include_open_batches
        else EXPORTED_OR_SENT_BATCH_STATUSES
    )

    if norm_purpose == "TAXS":
        psd2_stmt = (
            select(BankPaymentInstruction)
            .outerjoin(
                PaymentBatchItem,
                BankPaymentInstruction.payment_batch_item_id == PaymentBatchItem.id,
            )
            .where(
                BankPaymentInstruction.company_id == company_id,
                or_(
                    BankPaymentInstruction.payroll_run_id == payroll_run_id,
                    and_(
                        PaymentBatchItem.company_id == company_id,
                        PaymentBatchItem.payroll_run_id == payroll_run_id,
                    ),
                ),
                BankPaymentInstruction.status.notin_(tuple(INACTIVE_PSD2_PAYMENT_STATUSES)),
            )
            .order_by(BankPaymentInstruction.id.desc())
        )
        if exclude_instruction_id is not None:
            psd2_stmt = psd2_stmt.where(BankPaymentInstruction.id != exclude_instruction_id)
        for row in await db.scalars(psd2_stmt):
            if (row.purpose_code or "").strip().upper() == "TAXS":
                return OutgoingPaymentConflict(
                    channel="psd2",
                    status=row.status,
                    reference=row.end_to_end_id,
                    instruction_id=row.id,
                    batch_id=row.payment_batch_id,
                )
        tax_batch_stmt = (
            select(PaymentBatchItem, PaymentBatch)
            .join(PaymentBatch, PaymentBatchItem.batch_id == PaymentBatch.id)
            .where(
                PaymentBatch.company_id == company_id,
                PaymentBatchItem.company_id == company_id,
                PaymentBatchItem.payroll_run_id == payroll_run_id,
                PaymentBatchItem.item_kind == PaymentItemKind.FORSKUDDSTREKK.value,
                PaymentBatchItem.status != PaymentItemStatus.AVVIST.value,
                PaymentBatch.status.in_(tuple(batch_statuses)),
            )
            .order_by(PaymentBatch.id.desc(), PaymentBatchItem.id.desc())
            .limit(1)
        )
        if exclude_batch_id is not None:
            tax_batch_stmt = tax_batch_stmt.where(PaymentBatch.id != exclude_batch_id)
        tax_hit = (await db.execute(tax_batch_stmt)).first()
        if tax_hit is not None:
            _, batch = tax_hit
            return OutgoingPaymentConflict(
                channel="pain001",
                status=batch.status,
                reference=batch.batch_reference,
                batch_id=batch.id,
            )
        return None

    active_recipients = await active_payroll_recipients_for_run(
        db,
        company_id=company_id,
        payroll_run_id=payroll_run_id,
        include_open_batches=include_open_batches,
        exclude_instruction_id=exclude_instruction_id,
        exclude_batch_id=exclude_batch_id,
    )
    if not active_recipients:
        return None

    target_accounts = [
        norm
        for raw in (creditor_account, *recipient_accounts)
        if (norm := normalize_payment_account_key(raw))
    ]
    target_eids = list(dict.fromkeys(recipient_employee_ids))
    if not target_accounts and not target_eids:
        first = active_recipients[0]
        return OutgoingPaymentConflict(
            channel=first.channel,
            status=first.status,
            reference=first.reference,
            instruction_id=first.instruction_id,
            batch_id=first.batch_id,
        )

    for rec in active_recipients:
        for eid in target_eids:
            if payroll_recipient_matches(rec, employee_id=eid):
                return OutgoingPaymentConflict(
                    channel=rec.channel,
                    status=rec.status,
                    reference=rec.reference,
                    instruction_id=rec.instruction_id,
                    batch_id=rec.batch_id,
                )
        for acct in target_accounts:
            if payroll_recipient_matches(rec, account=acct):
                return OutgoingPaymentConflict(
                    channel=rec.channel,
                    status=rec.status,
                    reference=rec.reference,
                    instruction_id=rec.instruction_id,
                    batch_id=rec.batch_id,
                )
    return None
