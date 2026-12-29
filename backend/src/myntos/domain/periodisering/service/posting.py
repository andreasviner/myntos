"""Schedule creation, journal/voucher posting helpers, and installment posting."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger import dimensions, kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    ACCRUAL_DEFERRAL_VOUCHER_TYPE,
    ACCRUAL_JOURNAL_DESCRIPTION,
    ACCRUAL_JOURNAL_ID,
    ACCRUAL_JOURNAL_TYPE,
    ACCRUAL_RELEASE_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    CompanyNotFoundError,
    InactiveAccountError,
)
from myntos.domain.ledger.lookups import write_voucher_explanation as _write_explanation
from myntos.domain.ledger.models import (
    Account,
    Company,
    DimensionValue,
    FinancialYear,
    Journal,
    Party,
    Transaction,
    TransactionLine,
)
from myntos.domain.periodisering.errors import (
    AccrualNothingToPostError,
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
    ZERO,
    AccrualInput,
    _is_valid_pg_int32,
)
from myntos.domain.periodisering.service.preview import _resolve_input


async def _accrual_journal(db: AsyncSession, company: Company) -> Journal:
    stmt = select(Journal).where(
        Journal.company_id == company.id, Journal.journal_id == ACCRUAL_JOURNAL_ID
    )
    journal = await db.scalar(stmt)
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=ACCRUAL_JOURNAL_ID,
            description=ACCRUAL_JOURNAL_DESCRIPTION,
            journal_type=ACCRUAL_JOURNAL_TYPE,
        )
        try:
            async with db.begin_nested():
                db.add(journal)
                await db.flush()
        except IntegrityError:
            journal = await db.scalar(stmt.execution_options(populate_existing=True))
            if journal is None:
                raise
    return journal


async def _post_pair(
    db: AsyncSession,
    *,
    company: Company,
    journal: Journal,
    posting_date: date,
    voucher_type: str,
    description: str,
    explanation: str,
    debit_account: Account,
    credit_account: Account,
    amount: Decimal,
    result_account_is_debit: bool,
    party: Party | None,
    dimension_values: Sequence[DimensionValue],
    created_by_user_id: int | None,
) -> Transaction:
    """Post one balanced two-line accrual voucher (no VAT) with documentation."""
    financial_year = await ledger_service.ensure_financial_year(
        db, company, posting_date.year, on=posting_date
    )
    voucher_text = description.strip()[:255]
    debit_line = TransactionLine(
        record_id="1",
        account=debit_account,
        party=party if result_account_is_debit else None,
        description=voucher_text,
        debit=amount,
        credit=ZERO,
    )
    credit_line = TransactionLine(
        record_id="2",
        account=credit_account,
        party=party if not result_account_is_debit else None,
        description=voucher_text,
        debit=ZERO,
        credit=amount,
    )
    if dimension_values:
        target_line = debit_line if result_account_is_debit else credit_line
        dimensions.allocate(target_line, dimension_values)

    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=posting_date.month,
        transaction_date=posting_date,
        gl_posting_date=posting_date,
        description=voucher_text,
        voucher_type=voucher_type,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = [debit_line, credit_line]
    posting.post(transaction)
    db.add(transaction)
    await db.flush()
    await _write_explanation(db, company, transaction, explanation)
    return transaction


def _reclassification_explanation(
    kind: AccrualKind,
    description: str,
    total_amount: Decimal,
    start_year: int,
    start_month: int,
    months: int,
    note: str | None,
) -> str:
    base = (
        f"Periodisering ({_KIND_LABELS[kind]}): {description}. "
        f"Avsetning på {total_amount:.2f} kr fordelt over {months} måneder "
        f"fra {start_year}-{start_month:02d}. "
        "Mva står uendret på opprinnelig bilag i tråd med merverdiavgiftsloven."
    )
    return f"{base} {note}" if note else base


def _release_explanation(
    kind: AccrualKind,
    description: str,
    installment_no: int,
    months: int,
    period_year: int,
    period_month: int,
    note: str | None,
) -> str:
    base = (
        f"Periodisering ({_KIND_LABELS[kind]}): {description}. "
        f"Termin {installment_no} av {months} ({period_year}-{period_month:02d})."
    )
    return f"{base} {note}" if note else base


async def get_schedule_row(
    db: AsyncSession, *, company: Company, schedule_id: int
) -> AccrualSchedule:
    """Load one schedule belonging to ``company`` (never ``db.get``)."""
    if not _is_valid_pg_int32(schedule_id):
        raise AccrualScheduleNotFoundError("finner ikke periodiseringsplanen")
    schedule = await db.scalar(
        select(AccrualSchedule)
        .where(
            AccrualSchedule.id == schedule_id,
            AccrualSchedule.company_id == company.id,
        )
        .options(selectinload(AccrualSchedule.installments))
        .execution_options(populate_existing=True)
    )
    if schedule is None:
        raise AccrualScheduleNotFoundError("finner ikke periodiseringsplanen")
    return schedule


async def _resolve_schedule_accounts_and_meta(
    db: AsyncSession, company: Company, schedule: AccrualSchedule
) -> tuple[Account, Account, Party | None, tuple[DimensionValue, ...]]:
    accounts = {
        account.account_number: account
        for account in await db.scalars(select(Account).where(Account.company_id == company.id))
    }
    result_account = accounts.get(schedule.result_account_number)
    if result_account is None:
        raise AccountNotFoundError(f"kontoplanen mangler konto {schedule.result_account_number}")
    if not result_account.is_active:
        raise InactiveAccountError(
            f"konto {schedule.result_account_number} er deaktivert. Aktiver den før du bokfører"
        )
    balance_account = accounts.get(schedule.balance_account_number)
    if balance_account is None:
        raise AccountNotFoundError(f"kontoplanen mangler konto {schedule.balance_account_number}")
    if not balance_account.is_active:
        raise InactiveAccountError(
            f"konto {schedule.balance_account_number} er deaktivert. Aktiver den før du bokfører"
        )
    party: Party | None = None
    if schedule.party_id is not None:
        party = await db.scalar(
            select(Party).where(Party.id == schedule.party_id, Party.company_id == company.id)
        )
    dim_values: tuple[DimensionValue, ...] = ()
    if schedule.dimension_value_ids:
        dim_values = await dimensions.resolve(
            db, company=company, value_ids=schedule.dimension_value_ids
        )
    return result_account, balance_account, party, dim_values


async def _post_selected_installments(
    db: AsyncSession,
    *,
    company: Company,
    schedule: AccrualSchedule,
    targets: Sequence[AccrualInstallment],
    result_account: Account,
    balance_account: Account,
    party: Party | None,
    dimension_values: Sequence[DimensionValue],
    journal: Journal | None,
    created_by_user_id: int | None,
) -> list[Transaction]:
    # Pre-check every financial year before posting any installment so a closed
    # year in the middle of a batch fails cleanly with zero partial postings.
    for item in targets:
        await ledger_service.ensure_financial_year(
            db, company, item.period_year, on=item.posting_date
        )

    active_journal = journal or await _accrual_journal(db, company)
    kind = AccrualKind(schedule.kind)
    is_cost = kind is AccrualKind.FORSKUDDSBETALT_KOSTNAD
    # Monthly release: cost debits result_account / credits balance_account;
    # deferred revenue debits balance_account / credits result_account.
    debit_acc = result_account if is_cost else balance_account
    credit_acc = balance_account if is_cost else result_account

    posted: list[Transaction] = []
    for item in sorted(targets, key=lambda row: row.installment_no):
        tx = await _post_pair(
            db,
            company=company,
            journal=active_journal,
            posting_date=item.posting_date,
            voucher_type=ACCRUAL_RELEASE_VOUCHER_TYPE,
            description=(
                f"Periodisering ({item.installment_no}/{schedule.months}): {schedule.description}"
            ),
            explanation=_release_explanation(
                kind,
                schedule.description,
                item.installment_no,
                schedule.months,
                item.period_year,
                item.period_month,
                schedule.note,
            ),
            debit_account=debit_acc,
            credit_account=credit_acc,
            amount=item.amount,
            result_account_is_debit=is_cost,
            party=party,
            dimension_values=dimension_values,
            created_by_user_id=created_by_user_id,
        )
        item.status = InstallmentStatus.BOKFORT.value
        item.transaction_pk = tx.id
        item.posted_at = tx.posted_at
        # Re-posting a previously reversed installment replaces its active link
        # while the prior original + reversal vouchers stay immutable in PERIOD.
        item.reversal_transaction_pk = None
        item.reversed_at = None
        posted.append(tx)
    await db.flush()
    return posted


def _schedule_is_fully_reversed(schedule: AccrualSchedule) -> bool:
    """True when every posted voucher on ``schedule`` has been reversed and nothing stays active."""
    if (
        schedule.reclassification_transaction_pk is not None
        and schedule.reclassification_reversal_transaction_pk is None
    ):
        return False
    return all(
        item.status in (InstallmentStatus.REVERSERT.value, InstallmentStatus.AVBRUTT.value)
        and (item.transaction_pk is None or item.reversal_transaction_pk is not None)
        for item in schedule.installments
    )


async def create_schedule(
    db: AsyncSession,
    *,
    company: Company,
    data: AccrualInput,
    today: date,
    bokfor_forfalte: bool = False,
    created_by_user_id: int | None = None,
) -> AccrualSchedule:
    """Create a schedule, optionally posting the initial deferral and due installments."""
    # Canonical lock order: Company -> Transaction/AccrualSchedule -> FinancialYear -> Journal.
    locked_company = await db.scalar(
        select(Company)
        .where(Company.id == company.id, Company.closed_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_company is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    company = locked_company
    resolved = await _resolve_input(db, company=company, data=data)

    # Prevent accruing the same source voucher / result account twice while an
    # active (non-fully-reversed) accrual schedule already covers it.
    if resolved.source_transaction is not None:
        await db.execute(
            select(Transaction.id)
            .where(Transaction.id == resolved.source_transaction.id)
            .with_for_update()
        )
        existing_schedules = list(
            await db.scalars(
                select(AccrualSchedule)
                .where(
                    AccrualSchedule.company_id == company.id,
                    AccrualSchedule.source_transaction_pk == resolved.source_transaction.id,
                    AccrualSchedule.result_account_number == resolved.result_account.account_number,
                )
                .options(selectinload(AccrualSchedule.installments))
            )
        )
        standing = [s for s in existing_schedules if not _schedule_is_fully_reversed(s)]
        if standing:
            raise InvalidAccrualError(
                f"bilag {resolved.source_transaction.transaction_id} har allerede en aktiv "
                f"periodisering på konto {resolved.result_account.account_number}. "
                "Reverser den eksisterende periodiseringen først dersom bilaget skal "
                "periodiseres på nytt"
            )

    # Reject schedules whose dates fall outside the company's valid book span
    # (before first financial year or after wound_up_on).
    earliest = await db.scalar(
        select(FinancialYear.year)
        .where(FinancialYear.company_id == company.id)
        .order_by(FinancialYear.year.asc())
        .limit(1)
    )
    wound_up = company.wound_up_on
    for item in resolved.installments:
        if wound_up is not None and item.posting_date > wound_up:
            raise InvalidAccrualError(
                f"selskapet er oppløst {wound_up:%d.%m.%Y}; kan ikke opprette periodisering "
                f"som løper etter oppløsningsdatoen ({item.period_year}-{item.period_month:02d})"
            )
        if earliest is not None and item.period_year < int(earliest):
            raise InvalidAccrualError(
                f"selskapets første regnskapsår i Myntos er {int(earliest)}; "
                f"kan ikke periodisere på {item.period_year}"
            )

    balance_account = resolved.balance_account
    if balance_account is None:
        balance_account = await kontoplan.ensure_seeded_account(
            db, company=company, number=resolved.balance_account_number
        )

    schedule = AccrualSchedule(
        company_id=company.id,
        kind=resolved.kind.value,
        description=resolved.description,
        note=resolved.note,
        total_amount=resolved.total_amount,
        result_account_number=resolved.result_account.account_number,
        balance_account_number=balance_account.account_number,
        start_year=resolved.start_year,
        start_month=resolved.start_month,
        months=resolved.months,
        for_omklassifisering=resolved.for_omklassifisering,
        reclassification_date=resolved.reclassification_date,
        source_transaction_pk=(
            resolved.source_transaction.id if resolved.source_transaction is not None else None
        ),
        party_id=resolved.party.id if resolved.party is not None else None,
        dimension_value_ids=[v.id for v in resolved.dimension_values],
        created_by_user_id=created_by_user_id,
    )
    schedule.installments = [
        AccrualInstallment(
            company_id=company.id,
            installment_no=item.installment_no,
            period_year=item.period_year,
            period_month=item.period_month,
            posting_date=item.posting_date,
            amount=item.amount,
            status=InstallmentStatus.PLANLAGT.value,
        )
        for item in resolved.installments
    ]
    db.add(schedule)
    await db.flush()

    journal: Journal | None = None
    if resolved.for_omklassifisering and resolved.reclassification_date is not None:
        journal = await _accrual_journal(db, company)
        is_cost = resolved.kind is AccrualKind.FORSKUDDSBETALT_KOSTNAD
        debit_acc = balance_account if is_cost else resolved.result_account
        credit_acc = resolved.result_account if is_cost else balance_account
        reclass_tx = await _post_pair(
            db,
            company=company,
            journal=journal,
            posting_date=resolved.reclassification_date,
            voucher_type=ACCRUAL_DEFERRAL_VOUCHER_TYPE,
            description=f"Periodisering avsetning: {resolved.description}",
            explanation=_reclassification_explanation(
                resolved.kind,
                resolved.description,
                resolved.total_amount,
                resolved.start_year,
                resolved.start_month,
                resolved.months,
                resolved.note,
            ),
            debit_account=debit_acc,
            credit_account=credit_acc,
            amount=resolved.total_amount,
            # On reclassification: cost credits result_account; income debits result_account.
            result_account_is_debit=not is_cost,
            party=resolved.party,
            dimension_values=resolved.dimension_values,
            created_by_user_id=created_by_user_id,
        )
        schedule.reclassification_transaction_pk = reclass_tx.id
        await db.flush()

    if bokfor_forfalte:
        due = [item for item in schedule.installments if item.posting_date <= today]
        if due:
            await _post_selected_installments(
                db,
                company=company,
                schedule=schedule,
                targets=due,
                result_account=resolved.result_account,
                balance_account=balance_account,
                party=resolved.party,
                dimension_values=resolved.dimension_values,
                journal=journal,
                created_by_user_id=created_by_user_id,
            )

    return schedule


async def post_installments(
    db: AsyncSession,
    *,
    company: Company,
    schedule_id: int,
    today: date,
    up_to_date: date | None = None,
    installment_ids: Sequence[int] | None = None,
    created_by_user_id: int | None = None,
) -> tuple[AccrualSchedule, list[Transaction]]:
    """Post due or explicitly chosen unposted installments for one schedule."""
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
    await db.execute(
        select(AccrualSchedule.id)
        .where(AccrualSchedule.id == schedule_id, AccrualSchedule.company_id == company.id)
        .with_for_update()
    )
    schedule = await get_schedule_row(db, company=company, schedule_id=schedule_id)
    if schedule.reclassification_reversal_transaction_pk is not None:
        raise InvalidAccrualError(
            "kan ikke bokføre terminer etter at den opprinnelige avsetningen "
            "(omklassifiseringen) er tilbakeført"
        )
    by_id = {item.id: item for item in schedule.installments}

    # Reversed installments may only be re-posted when explicitly picked by id
    # while the schedule is still active (not cancelled and its upfront
    # reclassification has not been reversed). Ordinary "book due up to date"
    # runs (installment_ids is None) strictly book PLANLAGT installments so an
    # intentionally reversed month is never silently re-booked on the next run.
    can_repost_reversed = (
        installment_ids is not None
        and schedule.cancelled_at is None
        and schedule.reclassification_reversal_transaction_pk is None
    )
    postable_statuses = (
        (InstallmentStatus.PLANLAGT.value, InstallmentStatus.REVERSERT.value)
        if can_repost_reversed
        else (InstallmentStatus.PLANLAGT.value,)
    )

    if installment_ids is not None:
        if not installment_ids:
            raise InvalidAccrualError("velg minst en termin som skal bokføres")
        targets: list[AccrualInstallment] = []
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
            if item.status not in postable_statuses:
                raise InvalidAccrualError(
                    f"termin {item.installment_no} ({item.period_year}-{item.period_month:02d}) "
                    f"har status «{item.status}» og kan ikke bokføres"
                )
            targets.append(item)
    else:
        cutoff = up_to_date or today
        targets = [
            item
            for item in schedule.installments
            if item.status in postable_statuses and item.posting_date <= cutoff
        ]
        if not targets:
            raise AccrualNothingToPostError(
                f"ingen planlagte terminer har forfalt til og med {cutoff.isoformat()}"
            )

    result_account, balance_account, party, dim_values = await _resolve_schedule_accounts_and_meta(
        db, company, schedule
    )
    posted = await _post_selected_installments(
        db,
        company=company,
        schedule=schedule,
        targets=targets,
        result_account=result_account,
        balance_account=balance_account,
        party=party,
        dimension_values=dim_values,
        journal=None,
        created_by_user_id=created_by_user_id,
    )
    return schedule, posted
