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
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.lonn.models import PayrollRun, PayrollRunStatus

__all__ = [
    "EXPORTED_OR_SENT_BATCH_STATUSES",
    "INACTIVE_PSD2_PAYMENT_STATUSES",
    "MAX_PG_INT32",
    "OPEN_BATCH_STATUSES",
    "ActivePayrollRecipient",
    "OutgoingPaymentConflict",
    "active_payroll_recipients_for_run",
    "batch_was_exported_as_pain001",
    "find_batch_active_psd2_instructions",
    "find_outgoing_payroll_payment",
    "find_outgoing_supplier_invoice_payment",
    "is_valid_pg_int32",
    "lock_and_check_approval_conflicts",
    "lock_and_check_export_conflicts",
    "lock_open_company",
    "normalize_payment_account_key",
    "payroll_recipient_matches",
    "raise_batch_conflict",
]

MAX_PG_INT32 = 2_147_483_647


def is_valid_pg_int32(value: int) -> bool:
    """Return True iff ``value`` is a positive PostgreSQL ``INT4`` primary key."""
    return 1 <= value <= MAX_PG_INT32


async def lock_open_company(db: AsyncSession, company_id: int) -> None:
    """Acquire ``Company FOR NO KEY UPDATE`` and refuse writes against closed companies."""
    if not is_valid_pg_int32(company_id):
        raise CompanyNotFoundError("finner ikke selskapet")
    locked = await db.scalar(
        select(Company.id)
        .where(Company.id == company_id, Company.closed_at.is_(None))
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise CompanyNotFoundError("finner ikke selskapet")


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
    """Strip spaces/punctuation, uppercase, and reduce Norwegian IBANs to 11-digit BBAN."""
    if not raw:
        return ""
    cleaned = re.sub(r"[\s.-]+", "", raw.strip().upper())
    if (
        len(cleaned) == 15
        and cleaned.startswith("NO")
        and cleaned[2:].isascii()
        and cleaned[2:].isdigit()
    ):
        return cleaned[4:]
    return cleaned


def batch_was_exported_as_pain001(batch: PaymentBatch) -> bool:
    """True when ``batch`` has already been exported as an ISO 20022 pain.001 file."""
    return (
        batch.exported_at is not None
        or batch.pain001_sha256 is not None
        or batch.pain002_received_at is not None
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
                    employee_id=(
                        raw_eid
                        if isinstance(raw_eid, int) and not isinstance(raw_eid, bool)
                        else None
                    ),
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
    invoice_currency: str | None = None,
) -> OutgoingPaymentConflict | None:
    """Shared cross-channel duplicate check for a supplier invoice (PSD2 + pain.001 batches).

    Covers:
    - Any non-inactive ``BankPaymentInstruction`` (including ``Unsigned``, ``InProgress``,
      ``Unknown`` after timeout, and ``Completed`` even after voucher reversal).
    - Any non-rejected ``PaymentBatchItem`` in an exported/sent/paid batch, plus draft/approved
      open batches when ``include_open_batches=True``.

    When ``invoice_total`` is provided and every prior hit is a settled partial payment in the
    same currency whose combined total still leaves room for ``requested_amount``, returns
    ``None`` so genuinely part-paid supplier invoices can settle their remaining balance cleanly.
    """
    norm_invoice_currency = (invoice_currency or "").strip().upper() or None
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
    completed_currencies: set[str] = set()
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
        row_currency = (row.currency or "NOK").strip().upper()
        if norm_invoice_currency is not None and row_currency != norm_invoice_currency:
            return OutgoingPaymentConflict(
                channel="psd2",
                status=row.status,
                reference=row.end_to_end_id,
                instruction_id=row.id,
                batch_id=row.payment_batch_id,
            )
        completed_currencies.add(row_currency)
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
        item_currency = (item.currency or "NOK").strip().upper()
        if norm_invoice_currency is not None and item_currency != norm_invoice_currency:
            return OutgoingPaymentConflict(
                channel="pain001",
                status=batch.status,
                reference=batch.batch_reference,
                batch_id=batch.id,
            )
        completed_currencies.add(item_currency)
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
    if len(completed_currencies) > 1:
        return latest_completed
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


async def lock_and_check_export_conflicts(
    db: AsyncSession,
    *,
    company_id: int,
    batch: PaymentBatch,
    company: Company | None = None,
    check_conflicts: bool = True,
) -> None:
    """Lock target ``SupplierInvoice`` and ``PayrollRun`` rows ASC before pain.001 export.

    Mirrors ZTL PSD2's canonical ``PaymentBatch -> SupplierInvoice ASC -> PayrollRun ASC``
    lock order so concurrent PSD2 initiation and ``GODKJENT -> EKSPORTERT`` pain.001
    export serialize without AB-BA deadlocks or cross-channel double payments.
    Also re-verifies that linked supplier invoices remain open/approved and linked
    payroll runs remain posted (never reversed between approval and export).
    """
    inv_ids = sorted({item.supplier_invoice_id for item in batch.items if item.supplier_invoice_id})
    inv_map: dict[int, SupplierInvoice] = {}
    if inv_ids:
        inv_rows = await db.scalars(
            select(SupplierInvoice)
            .where(
                SupplierInvoice.company_id == company_id,
                SupplierInvoice.id.in_(inv_ids),
            )
            .order_by(SupplierInvoice.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        inv_map = {row.id: row for row in inv_rows}

    payroll_run_ids = sorted({item.payroll_run_id for item in batch.items if item.payroll_run_id})
    payroll_map: dict[int, PayrollRun] = {}
    if payroll_run_ids:
        pr_rows = await db.scalars(
            select(PayrollRun)
            .where(
                PayrollRun.company_id == company_id,
                PayrollRun.id.in_(payroll_run_ids),
            )
            .order_by(PayrollRun.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        payroll_map = {row.id: row for row in pr_rows}

    # Always refuse exporting reversed/missing payroll runs or reversed/settled/unapproved bills.
    for run_id in payroll_run_ids:
        run = payroll_map.get(run_id)
        if run is None or run.status != PayrollRunStatus.BOKFORT.value:
            raise PaymentBatchStateError(
                "en lønnskjøring i betalingsbunten er reversert eller ikke bokført lenger"
            )

    if inv_ids and company is not None:
        from myntos.domain.attestering import service as attestering_service
        from myntos.domain.leverandor.service import SupplierPaymentState

        for inv_id in inv_ids:
            if inv_id not in inv_map:
                raise PaymentBatchStateError(
                    "en leverandørfaktura i betalingsbunten finnes ikke lenger og kan ikke "
                    "eksporteres"
                )
        settlements = await leverandor_service.settlements(
            db, company=company, invoices=[inv_map[inv_id] for inv_id in inv_ids]
        )
        batch_amount_by_inv: dict[int, Decimal] = {}
        for item in batch.items:
            if item.supplier_invoice_id is None:
                continue
            inv = inv_map[item.supplier_invoice_id]
            st = settlements[inv.id]
            if st.payment_state is SupplierPaymentState.REVERSERT or st.outstanding <= ZERO:
                raise PaymentBatchStateError(
                    f"leverandørfaktura {inv.invoice_number} er allerede betalt eller reversert "
                    "og kan ikke eksporteres for remittering"
                )
            next_total = batch_amount_by_inv.get(inv.id, ZERO) + item.amount
            if item.amount > st.outstanding or next_total > st.outstanding:
                raise PaymentBatchStateError(
                    f"betalingsbeløpet for leverandørfaktura {inv.invoice_number} "
                    f"({next_total:.2f} kr) overstiger gjenværende utestående "
                    f"({st.outstanding:.2f} kr) og kan ikke eksporteres"
                )
            batch_amount_by_inv[inv.id] = next_total
            await attestering_service.assert_supplier_invoice_approved_for_payment(
                db,
                company,
                inv,
                payment_account=item.creditor_account,
            )

    if not check_conflicts:
        return

    for item in batch.items:
        if item.supplier_invoice_id is not None:
            conflict_inv = inv_map.get(item.supplier_invoice_id)
            conflict = await find_outgoing_supplier_invoice_payment(
                db,
                company_id=company_id,
                supplier_invoice_id=item.supplier_invoice_id,
                include_open_batches=False,
                exclude_batch_id=batch.id,
                invoice_total=conflict_inv.gross_amount if conflict_inv is not None else None,
                requested_amount=item.amount,
                invoice_currency=(
                    conflict_inv.currency if conflict_inv is not None else item.currency
                ),
            )
            if conflict is not None:
                inv_label = (
                    conflict_inv.invoice_number
                    if conflict_inv is not None
                    else str(item.supplier_invoice_id)
                )
                raise_batch_conflict(conflict, subject_nb=f"leverandørfaktura {inv_label}")
        if item.payroll_run_id is not None:
            purpose = "TAXS" if item.item_kind == PaymentItemKind.FORSKUDDSTREKK.value else "SALA"
            p_conflict = await find_outgoing_payroll_payment(
                db,
                company_id=company_id,
                payroll_run_id=item.payroll_run_id,
                purpose_code=purpose,
                creditor_account=item.creditor_account if purpose == "SALA" else None,
                recipient_employee_ids=(
                    [item.employee_id] if purpose == "SALA" and item.employee_id is not None else ()
                ),
                include_open_batches=False,
                exclude_batch_id=batch.id,
            )
            if p_conflict is not None:
                subject = (
                    "forskuddstrekk for denne lønnskjøringen"
                    if purpose == "TAXS"
                    else "lønnsutbetalingen for denne lønnskjøringen"
                )
                raise_batch_conflict(p_conflict, subject_nb=subject)


async def lock_and_check_approval_conflicts(
    db: AsyncSession,
    *,
    company: Company,
    batch: PaymentBatch,
) -> None:
    """Re-verify open balances, attestering, posted payroll, and conflicts before approval."""
    supplier_items = [item for item in batch.items if item.supplier_invoice_id is not None]
    if supplier_items:
        from myntos.domain.attestering import service as attestering_service
        from myntos.domain.leverandor.service import SupplierPaymentState

        locked_invs: dict[int, SupplierInvoice] = {}
        locked_outstanding: dict[int, Decimal] = {}
        for inv_id in sorted(
            {item.supplier_invoice_id for item in supplier_items if item.supplier_invoice_id}
        ):
            await db.execute(
                select(SupplierInvoice.id)
                .where(SupplierInvoice.id == inv_id, SupplierInvoice.company_id == company.id)
                .with_for_update()
            )
            inv = await leverandor_service.get_supplier_invoice(
                db, company=company, supplier_invoice_id=inv_id, populate_existing=True
            )
            settlement = await leverandor_service.settlement_of(db, company=company, invoice=inv)
            if (
                settlement.payment_state is SupplierPaymentState.REVERSERT
                or settlement.outstanding <= ZERO
            ):
                raise PaymentBatchStateError(
                    f"leverandørfaktura {inv.invoice_number} er allerede betalt eller reversert "
                    "og kan ikke godkjennes for remittering"
                )
            locked_invs[inv_id] = inv
            locked_outstanding[inv_id] = settlement.outstanding
        batch_amount_by_inv: dict[int, Decimal] = {}
        for item in supplier_items:
            if item.supplier_invoice_id is not None:
                inv = locked_invs[item.supplier_invoice_id]
                outstanding = locked_outstanding[item.supplier_invoice_id]
                next_total = batch_amount_by_inv.get(inv.id, ZERO) + item.amount
                if item.amount > outstanding or next_total > outstanding:
                    raise PaymentBatchStateError(
                        f"betalingsbeløpet for leverandørfaktura {inv.invoice_number} "
                        f"({next_total:.2f} kr) overstiger gjenværende utestående "
                        f"({outstanding:.2f} kr) og kan ikke godkjennes"
                    )
                batch_amount_by_inv[inv.id] = next_total
                await attestering_service.assert_supplier_invoice_approved_for_payment(
                    db,
                    company,
                    inv,
                    payment_account=item.creditor_account,
                )
                conflict = await find_outgoing_supplier_invoice_payment(
                    db,
                    company_id=company.id,
                    supplier_invoice_id=inv.id,
                    include_open_batches=False,
                    exclude_batch_id=batch.id,
                    invoice_total=inv.gross_amount,
                    requested_amount=item.amount,
                    invoice_currency=inv.currency,
                )
                if conflict is not None:
                    raise_batch_conflict(
                        conflict, subject_nb=f"leverandørfaktura {inv.invoice_number}"
                    )
    payroll_ids = sorted({item.payroll_run_id for item in batch.items if item.payroll_run_id})
    for run_id in payroll_ids:
        run = await db.scalar(
            select(PayrollRun)
            .where(PayrollRun.id == run_id, PayrollRun.company_id == company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if run is None or run.status != PayrollRunStatus.BOKFORT.value:
            raise PaymentBatchStateError(
                "en lønnskjøring i betalingsbunten er reversert eller ikke bokført lenger"
            )
        run_items = [item for item in batch.items if item.payroll_run_id == run_id]
        sal_items = [
            item for item in run_items if item.item_kind == PaymentItemKind.NETTOLONN.value
        ]
        if sal_items:
            sal_conflict = await find_outgoing_payroll_payment(
                db,
                company_id=company.id,
                payroll_run_id=run_id,
                purpose_code="SALA",
                recipient_accounts=[it.creditor_account for it in sal_items],
                recipient_employee_ids=[
                    it.employee_id for it in sal_items if it.employee_id is not None
                ],
                include_open_batches=False,
                exclude_batch_id=batch.id,
            )
            if sal_conflict is not None:
                raise_batch_conflict(
                    sal_conflict, subject_nb="lønnsutbetalingen for denne lønnskjøringen"
                )
        if any(item.item_kind == PaymentItemKind.FORSKUDDSTREKK.value for item in run_items):
            tax_conflict = await find_outgoing_payroll_payment(
                db,
                company_id=company.id,
                payroll_run_id=run_id,
                purpose_code="TAXS",
                include_open_batches=False,
                exclude_batch_id=batch.id,
            )
            if tax_conflict is not None:
                raise_batch_conflict(
                    tax_conflict, subject_nb="forskuddstrekk for denne lønnskjøringen"
                )
