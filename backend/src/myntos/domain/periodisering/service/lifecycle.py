"""Cancelling remaining planned installments and reversing posted accrual vouchers."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import AlreadyReversedError
from myntos.domain.ledger.lookups import MAX_EXPLANATION
from myntos.domain.ledger.lookups import write_voucher_explanation as _write_explanation
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.periodisering.errors import (
    AccrualNotCancellableError,
    AccrualNothingToReverseError,
    InvalidAccrualError,
)
from myntos.domain.periodisering.models import (
    AccrualInstallment,
    AccrualSchedule,
    InstallmentStatus,
)
from myntos.domain.periodisering.service.planning import MAX_CANCEL_REASON, MIN_EXPLANATION
from myntos.domain.periodisering.service.posting import get_schedule_row


async def cancel_schedule(
    db: AsyncSession,
    *,
    company: Company,
    schedule_id: int,
    reason: str | None = None,
) -> AccrualSchedule:
    """Cancel all remaining unposted installments without touching posted vouchers."""
    await db.execute(
        select(AccrualSchedule.id)
        .where(AccrualSchedule.id == schedule_id, AccrualSchedule.company_id == company.id)
        .with_for_update()
    )
    schedule = await get_schedule_row(db, company=company, schedule_id=schedule_id)
    cleaned_reason = (reason or "").strip() or None
    if cleaned_reason is not None and len(cleaned_reason) > MAX_CANCEL_REASON:
        raise InvalidAccrualError(f"årsaken til avbrytelse kan være høyst {MAX_CANCEL_REASON} tegn")
    planned = [
        item for item in schedule.installments if item.status == InstallmentStatus.PLANLAGT.value
    ]
    if not planned:
        raise AccrualNotCancellableError(
            "periodiseringsplanen har ingen gjenværende planlagte terminer å avbryte"
        )
    for item in planned:
        item.status = InstallmentStatus.AVBRUTT.value
    schedule.cancelled_at = utc_now()
    schedule.cancel_reason = cleaned_reason
    await db.flush()
    return schedule


async def reverse_schedule(
    db: AsyncSession,
    *,
    company: Company,
    schedule_id: int,
    explanation: str,
    installment_ids: Sequence[int] | None = None,
    include_reclassification: bool | None = None,
    created_by_user_id: int | None = None,
) -> tuple[AccrualSchedule, list[Transaction]]:
    """Reverse posted accrual vouchers via :func:`posting.build_reversal` with a reason.

    When ``installment_ids`` is omitted, reverses every posted unreversed
    installment plus any unreversed initial reclassification voucher, and also
    cancels any remaining unposted installments so the schedule stops cleanly.
    When ``installment_ids`` is given, reverses only those posted installments
    (plus the reclassification voucher if ``include_reclassification=True``).
    """
    await db.execute(
        select(AccrualSchedule.id)
        .where(AccrualSchedule.id == schedule_id, AccrualSchedule.company_id == company.id)
        .with_for_update()
    )
    schedule = await get_schedule_row(db, company=company, schedule_id=schedule_id)
    text = explanation.strip()
    if len(text) < MIN_EXPLANATION:
        raise InvalidAccrualError(
            "skriv en begrunnelse på minst 10 tegn for hvorfor periodiseringsbilagene "
            "tilbakeføres (bokføringsforskriften § 5-12)"
        )
    if len(text) > MAX_EXPLANATION:
        raise InvalidAccrualError(f"begrunnelsen kan være høyst {MAX_EXPLANATION} tegn")

    by_id = {item.id: item for item in schedule.installments}
    full_reversal = installment_ids is None

    target_installments: list[AccrualInstallment] = []
    if installment_ids is not None:
        seen_ids: set[int] = set()
        for inst_id in installment_ids:
            if inst_id in seen_ids:
                continue
            seen_ids.add(inst_id)
            item = by_id.get(inst_id)
            if item is None:
                raise InvalidAccrualError(
                    f"termin {inst_id} tilhører ikke denne periodiseringsplanen"
                )
            if item.status != InstallmentStatus.BOKFORT.value or item.transaction_pk is None:
                raise InvalidAccrualError(
                    f"termin {item.installment_no} ({item.period_year}-{item.period_month:02d}) "
                    "er ikke et bokført bilag som kan tilbakeføres"
                )
            target_installments.append(item)
    else:
        target_installments = [
            item
            for item in schedule.installments
            if item.status == InstallmentStatus.BOKFORT.value and item.transaction_pk is not None
        ]

    want_reclass = (
        include_reclassification if include_reclassification is not None else full_reversal
    )
    reverse_reclass = (
        want_reclass
        and schedule.reclassification_transaction_pk is not None
        and schedule.reclassification_reversal_transaction_pk is None
    )

    if not target_installments and not reverse_reclass:
        raise AccrualNothingToReverseError(
            "det finnes ingen bokførte, ikke-reverserte periodiseringsbilag å tilbakeføre"
        )

    voucher_pks: list[int] = [
        item.transaction_pk for item in target_installments if item.transaction_pk is not None
    ]
    if reverse_reclass and schedule.reclassification_transaction_pk is not None:
        voucher_pks.append(schedule.reclassification_transaction_pk)

    loaded_vouchers = {
        tx.id: tx
        for tx in await db.scalars(
            ledger_service._voucher_query().where(
                Journal.company_id == company.id, Transaction.id.in_(voucher_pks)
            )
        )
    }
    existing_reversals = await ledger_service._reversal_map(db, voucher_pks)

    # Validate every voucher and financial year before posting any reversal.
    for pk in voucher_pks:
        tx = loaded_vouchers.get(pk)
        if tx is None:
            raise AccrualNothingToReverseError("finner ikke bilaget som skal tilbakeføres")
        if pk in existing_reversals:
            raise AlreadyReversedError(f"bilag {tx.transaction_id} er allerede reversert")
        await ledger_service.ensure_financial_year(
            db, company, tx.financial_year, on=tx.gl_posting_date
        )

    async def _post_one_reversal(original: Transaction) -> Transaction:
        reversal = posting.build_reversal(
            original,
            transaction_id=await ledger_service._next_voucher_number(
                db, original.journal_id, original.financial_year
            ),
            gl_posting_date=original.gl_posting_date,
            period=original.period,
            financial_year=original.financial_year,
            description=f"Reversering av periodisering {original.transaction_id}",
        )
        reversal.reverses_transaction_pk = original.id
        reversal.created_by_user_id = created_by_user_id
        posting.post(reversal)
        db.add(reversal)
        await db.flush()
        await _write_explanation(db, company, reversal, text)
        return reversal

    reversals: list[Transaction] = []
    for item in sorted(target_installments, key=lambda row: row.installment_no):
        assert item.transaction_pk is not None  # noqa: S101
        rev = await _post_one_reversal(loaded_vouchers[item.transaction_pk])
        item.status = InstallmentStatus.REVERSERT.value
        item.reversal_transaction_pk = rev.id
        item.reversed_at = rev.posted_at
        reversals.append(rev)

    if reverse_reclass and schedule.reclassification_transaction_pk is not None:
        rev = await _post_one_reversal(loaded_vouchers[schedule.reclassification_transaction_pk])
        schedule.reclassification_reversal_transaction_pk = rev.id
        reversals.append(rev)

    if full_reversal:
        had_planned = False
        for item in schedule.installments:
            if item.status == InstallmentStatus.PLANLAGT.value:
                item.status = InstallmentStatus.AVBRUTT.value
                had_planned = True
        if had_planned and schedule.cancelled_at is None:
            schedule.cancelled_at = utc_now()
            schedule.cancel_reason = text[:MAX_CANCEL_REASON]

    await db.flush()
    return schedule, reversals
