"""Cancelling remaining planned installments and reversing posted accrual vouchers."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today, utc_now
from myntos.domain.ledger import period_locks, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import ACCRUAL_RELEASE_VOUCHER_TYPE
from myntos.domain.ledger.errors import AlreadyReversedError, CompanyNotFoundError
from myntos.domain.ledger.lookups import MAX_EXPLANATION
from myntos.domain.ledger.lookups import write_voucher_explanation as _write_explanation
from myntos.domain.ledger.models import Company, FinancialYear, Journal, Transaction
from myntos.domain.periodisering.errors import (
    AccrualNotCancellableError,
    AccrualNothingToReverseError,
    AccrualScheduleNotFoundError,
    InvalidAccrualError,
)
from myntos.domain.periodisering.models import (
    AccrualInstallment,
    AccrualKind,
    AccrualSchedule,
    InstallmentStatus,
)
from myntos.domain.periodisering.service.planning import (
    _KIND_LABELS,
    MAX_CANCEL_REASON,
    MIN_EXPLANATION,
    ZERO,
    _has_standing_clearing_voucher,
    _is_valid_pg_int32,
    _reject_control_chars,
)
from myntos.domain.periodisering.service.posting import (
    _accrual_journal,
    _post_pair,
    _resolve_schedule_accounts_and_meta,
    get_schedule_row,
)


async def _pick_cancellation_settlement_date(
    db: AsyncSession,
    *,
    company: Company,
    planned: Sequence[AccrualInstallment],
    requested: date | None,
) -> date:
    if requested is not None:
        return requested
    candidate = min(item.posting_date for item in planned)
    if company.wound_up_on is not None and candidate > company.wound_up_on:
        candidate = company.wound_up_on
    fy = await db.scalar(
        select(FinancialYear)
        .where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == candidate.year,
        )
        .execution_options(populate_existing=True)
    )
    closed = fy is not None and fy.closed_at is not None
    locked = await period_locks.is_period_locked(
        db, company=company, year=candidate.year, month=candidate.month
    )
    if closed or locked:
        today = oslo_today()
        fallback = min(today, company.wound_up_on) if company.wound_up_on is not None else today
        if fallback > candidate:
            return fallback
    return candidate


async def cancel_schedule(
    db: AsyncSession,
    *,
    company: Company,
    schedule_id: int,
    reason: str | None = None,
    settlement_date: date | None = None,
    settle_remaining: bool = True,
    created_by_user_id: int | None = None,
) -> AccrualSchedule:
    """Cancel all remaining unposted installments and clear any remaining deferral balance.

    Already-posted monthly vouchers stay immutable. Unless the upfront deferral
    was already reversed (or ``settle_remaining=False``), posts one balanced
    VAT-free clearing voucher in ``PERIOD`` moving the remaining unreleased
    balance off the deferral account (e.g. ``1700`` / ``2970``) back to the
    result account so cancelling a schedule never leaves an orphaned balance on
    the balance sheet.
    """
    # Canonical lock order: Company -> AccrualSchedule -> FinancialYear -> Journal.
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    company = locked_company
    if not _is_valid_pg_int32(schedule_id):
        raise AccrualScheduleNotFoundError("finner ikke periodiseringsplanen")
    _reject_control_chars(reason, multiline=True)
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

    posted_amount = sum(
        (
            item.amount
            for item in schedule.installments
            if item.status == InstallmentStatus.BOKFORT.value
        ),
        ZERO,
    )
    remaining_to_clear = schedule.total_amount - posted_amount
    has_unreversed_deferral = schedule.reclassification_reversal_transaction_pk is None and (
        not schedule.for_omklassifisering or schedule.reclassification_transaction_pk is not None
    )
    clearing_tx: Transaction | None = None
    if settle_remaining and has_unreversed_deferral and remaining_to_clear > ZERO:
        post_on = await _pick_cancellation_settlement_date(
            db, company=company, planned=planned, requested=settlement_date
        )
        (
            result_account,
            balance_account,
            party,
            dim_values,
        ) = await _resolve_schedule_accounts_and_meta(db, company, schedule)
        journal = await _accrual_journal(db, company)
        kind = AccrualKind(schedule.kind)
        is_cost = kind is AccrualKind.FORSKUDDSBETALT_KOSTNAD
        debit_acc = result_account if is_cost else balance_account
        credit_acc = balance_account if is_cost else result_account
        reason_suffix = f" Årsak: {cleaned_reason}" if cleaned_reason else ""
        clearing_tx = await _post_pair(
            db,
            company=company,
            journal=journal,
            posting_date=post_on,
            voucher_type=ACCRUAL_RELEASE_VOUCHER_TYPE,
            description=f"Avbrutt periodisering (restoppgjør): {schedule.description}",
            explanation=(
                f"Periodisering ({_KIND_LABELS[kind]}): {schedule.description}. "
                f"Oppløsning av gjenstående balanseført rest på {remaining_to_clear:.2f} kr "
                f"ved avbrytelse av planen.{reason_suffix}"
            ),
            debit_account=debit_acc,
            credit_account=credit_acc,
            amount=remaining_to_clear,
            result_account_is_debit=is_cost,
            party=party,
            dimension_values=dim_values,
            created_by_user_id=created_by_user_id,
        )

    for item in planned:
        item.status = InstallmentStatus.AVBRUTT.value
        if clearing_tx is not None:
            item.transaction_pk = clearing_tx.id
            item.posted_at = clearing_tx.posted_at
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
    # Canonical lock order: Company -> AccrualSchedule -> FinancialYear -> Journal.
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    company = locked_company
    if not _is_valid_pg_int32(schedule_id):
        raise AccrualScheduleNotFoundError("finner ikke periodiseringsplanen")
    _reject_control_chars(explanation, multiline=True)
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
    if not full_reversal and include_reclassification is True:
        raise InvalidAccrualError(
            "kan ikke tilbakeføre den opprinnelige avsetningen ved delvis reversering "
            "av enkeltterminer; reverser hele periodiseringsplanen uten å angi terminer"
        )
    if not full_reversal and _has_standing_clearing_voucher(schedule):
        raise InvalidAccrualError(
            "kan ikke reversere enkeltterminer på en avbrutt periodisering med restoppgjør; "
            "reverser hele periodiseringsplanen uten å angi terminer"
        )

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

    # On full reversal of a previously cancelled schedule, also reverse the
    # cancellation clearing voucher (shared across cancelled installments).
    cancelled_clearing_items: list[AccrualInstallment] = (
        [
            item
            for item in schedule.installments
            if item.status == InstallmentStatus.AVBRUTT.value
            and item.transaction_pk is not None
            and item.reversal_transaction_pk is None
        ]
        if full_reversal
        else []
    )

    want_reclass = (
        include_reclassification if include_reclassification is not None else full_reversal
    )
    reverse_reclass = (
        want_reclass
        and schedule.reclassification_transaction_pk is not None
        and schedule.reclassification_reversal_transaction_pk is None
    )

    if not target_installments and not cancelled_clearing_items and not reverse_reclass:
        raise AccrualNothingToReverseError(
            "det finnes ingen bokførte, ikke-reverserte periodiseringsbilag å tilbakeføre"
        )

    voucher_pks: list[int] = list(
        dict.fromkeys(
            pk
            for pk in [
                *(item.transaction_pk for item in target_installments),
                *(item.transaction_pk for item in cancelled_clearing_items),
                (schedule.reclassification_transaction_pk if reverse_reclass else None),
            ]
            if pk is not None
        )
    )

    loaded_vouchers = {
        tx.id: tx
        for tx in await db.scalars(
            ledger_service._voucher_query().where(
                Journal.company_id == company.id, Transaction.id.in_(voucher_pks)
            )
        )
    }
    existing_reversals = await ledger_service._reversal_map(db, voucher_pks, company_id=company.id)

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
    reversed_by_tx: dict[int, Transaction] = {}
    for item in sorted(target_installments, key=lambda row: row.installment_no):
        assert item.transaction_pk is not None  # noqa: S101
        rev = await _post_one_reversal(loaded_vouchers[item.transaction_pk])
        reversed_by_tx[item.transaction_pk] = rev
        item.status = InstallmentStatus.REVERSERT.value
        item.reversal_transaction_pk = rev.id
        item.reversed_at = rev.posted_at
        reversals.append(rev)

    for item in sorted(cancelled_clearing_items, key=lambda row: row.installment_no):
        assert item.transaction_pk is not None  # noqa: S101
        existing_clearing_rev = reversed_by_tx.get(item.transaction_pk)
        if existing_clearing_rev is None:
            existing_clearing_rev = await _post_one_reversal(loaded_vouchers[item.transaction_pk])
            reversed_by_tx[item.transaction_pk] = existing_clearing_rev
            reversals.append(existing_clearing_rev)
        item.reversal_transaction_pk = existing_clearing_rev.id
        item.reversed_at = existing_clearing_rev.posted_at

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
