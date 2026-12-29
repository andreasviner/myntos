"""Hydrated read-side queries for accrual schedules."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Account, Company, Journal, Party, Transaction
from myntos.domain.periodisering.models import (
    AccrualKind,
    AccrualSchedule,
    AccrualStatus,
    InstallmentStatus,
)
from myntos.domain.periodisering.service.planning import (
    ZERO,
    InstallmentView,
    ScheduleView,
    _has_standing_clearing_voucher,
    derive_status,
    is_fully_reversed,
)
from myntos.domain.periodisering.service.posting import get_schedule_row


async def _hydrate_schedules(
    db: AsyncSession, company: Company, schedules: Sequence[AccrualSchedule], today: date
) -> list[ScheduleView]:
    if not schedules:
        return []

    account_descriptions = {
        str(number): str(desc)
        for number, desc in await db.execute(
            select(Account.account_number, Account.description).where(
                Account.company_id == company.id
            )
        )
    }

    party_ids = {s.party_id for s in schedules if s.party_id is not None}
    party_names: dict[int, str] = {}
    if party_ids:
        for pk, name in await db.execute(
            select(Party.id, Party.name).where(
                Party.company_id == company.id, Party.id.in_(party_ids)
            )
        ):
            party_names[int(pk)] = str(name)

    tx_pks: set[int] = set()
    for s in schedules:
        for pk in (
            s.reclassification_transaction_pk,
            s.reclassification_reversal_transaction_pk,
            s.source_transaction_pk,
        ):
            if pk is not None:
                tx_pks.add(pk)
        for inst in s.installments:
            if inst.transaction_pk is not None:
                tx_pks.add(inst.transaction_pk)
            if inst.reversal_transaction_pk is not None:
                tx_pks.add(inst.reversal_transaction_pk)

    voucher_nos: dict[int, str] = {}
    if tx_pks:
        for pk, tx_id in await db.execute(
            select(Transaction.id, Transaction.transaction_id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Journal.company_id == company.id, Transaction.id.in_(tx_pks))
        ):
            voucher_nos[int(pk)] = str(tx_id)

    authors = await ledger_service._author_names(db, [s.created_by_user_id for s in schedules])

    views: list[ScheduleView] = []
    for s in schedules:
        installment_views: list[InstallmentView] = []
        posted_count = 0
        remaining_count = 0
        cancelled_count = 0
        reversed_count = 0
        due_count = 0
        posted_amount = ZERO
        remaining_amount = ZERO

        fully_rev = is_fully_reversed(s)
        reclass_reversed = s.reclassification_reversal_transaction_pk is not None
        has_clearing = _has_standing_clearing_voucher(s)
        for inst in sorted(s.installments, key=lambda row: row.installment_no):
            st = InstallmentStatus(inst.status)
            if st is InstallmentStatus.BOKFORT:
                posted_count += 1
                posted_amount += inst.amount
            elif st is InstallmentStatus.PLANLAGT:
                remaining_count += 1
                remaining_amount += inst.amount
                if inst.posting_date <= today:
                    due_count += 1
            elif st is InstallmentStatus.AVBRUTT:
                cancelled_count += 1
            elif st is InstallmentStatus.REVERSERT:
                reversed_count += 1
                # A standing cancellation clearing voucher sweeps the full
                # unreleased balance (total_amount - posted_amount), including
                # any previously reversed installment, back to 0.00.
                if not fully_rev and not reclass_reversed and not has_clearing:
                    remaining_amount += inst.amount

            installment_views.append(
                InstallmentView(
                    id=inst.id,
                    installment_no=inst.installment_no,
                    period_year=inst.period_year,
                    period_month=inst.period_month,
                    posting_date=inst.posting_date,
                    amount=inst.amount,
                    status=st,
                    transaction_id=inst.transaction_pk,
                    voucher_no=(
                        voucher_nos.get(inst.transaction_pk)
                        if inst.transaction_pk is not None
                        else None
                    ),
                    reversal_transaction_id=inst.reversal_transaction_pk,
                    reversal_voucher_no=(
                        voucher_nos.get(inst.reversal_transaction_pk)
                        if inst.reversal_transaction_pk is not None
                        else None
                    ),
                    posted_at=inst.posted_at,
                    reversed_at=inst.reversed_at,
                )
            )

        views.append(
            ScheduleView(
                id=s.id,
                company_id=s.company_id,
                kind=AccrualKind(s.kind),
                status=derive_status(s),
                description=s.description,
                note=s.note,
                total_amount=s.total_amount,
                result_account_number=s.result_account_number,
                result_account_description=account_descriptions.get(s.result_account_number),
                balance_account_number=s.balance_account_number,
                balance_account_description=account_descriptions.get(s.balance_account_number),
                start_year=s.start_year,
                start_month=s.start_month,
                months=s.months,
                for_omklassifisering=s.for_omklassifisering,
                reclassification_date=s.reclassification_date,
                reclassification_transaction_id=s.reclassification_transaction_pk,
                reclassification_voucher_no=(
                    voucher_nos.get(s.reclassification_transaction_pk)
                    if s.reclassification_transaction_pk is not None
                    else None
                ),
                reclassification_reversal_transaction_id=(
                    s.reclassification_reversal_transaction_pk
                ),
                reclassification_reversal_voucher_no=(
                    voucher_nos.get(s.reclassification_reversal_transaction_pk)
                    if s.reclassification_reversal_transaction_pk is not None
                    else None
                ),
                source_transaction_id=s.source_transaction_pk,
                source_voucher_no=(
                    voucher_nos.get(s.source_transaction_pk)
                    if s.source_transaction_pk is not None
                    else None
                ),
                party_id=s.party_id,
                party_name=party_names.get(s.party_id) if s.party_id is not None else None,
                dimension_value_ids=tuple(int(v) for v in (s.dimension_value_ids or [])),
                posted_count=posted_count,
                remaining_count=remaining_count,
                cancelled_count=cancelled_count,
                reversed_count=reversed_count,
                due_count=due_count,
                posted_amount=posted_amount,
                remaining_amount=remaining_amount,
                cancelled_at=s.cancelled_at,
                cancel_reason=s.cancel_reason,
                created_by_id=s.created_by_user_id,
                created_by_name=(
                    authors.get(s.created_by_user_id) if s.created_by_user_id is not None else None
                ),
                created_at=s.created_at,
                installments=installment_views,
            )
        )
    return views


async def list_schedules(
    db: AsyncSession,
    *,
    company: Company,
    today: date,
    status_filter: AccrualStatus | None = None,
) -> list[ScheduleView]:
    """List every accrual schedule for ``company``, newest first."""
    rows = list(
        await db.scalars(
            select(AccrualSchedule)
            .where(AccrualSchedule.company_id == company.id)
            .options(selectinload(AccrualSchedule.installments))
            .order_by(AccrualSchedule.created_at.desc(), AccrualSchedule.id.desc())
        )
    )
    views = await _hydrate_schedules(db, company, rows, today)
    if status_filter is not None:
        return [view for view in views if view.status is status_filter]
    return views


async def get_schedule(
    db: AsyncSession, *, company: Company, schedule_id: int, today: date
) -> ScheduleView:
    """Load one schedule belonging to ``company``, fully hydrated."""
    schedule = await get_schedule_row(db, company=company, schedule_id=schedule_id)
    return (await _hydrate_schedules(db, company, [schedule], today))[0]
