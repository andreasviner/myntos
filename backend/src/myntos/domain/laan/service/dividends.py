"""AS dividend (utbytte) decisions, provisions, payouts, and reversals."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.laan.errors import (
    DividendNotFoundError,
    DividendPayoutNotFoundError,
    DividendStateError,
    InvalidLoanDataError,
)
from myntos.domain.laan.models import (
    DividendDecision,
    DividendKind,
    DividendPayout,
    DividendStatus,
)
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    DIVIDEND_DISPOSITION_ACCOUNT,
    DIVIDEND_PAYABLE_ACCOUNT,
    DIVIDEND_PAYOUT_VOUCHER_TYPE,
    DIVIDEND_PROVISION_VOUCHER_TYPE,
    LAAN_JOURNAL_ID,
)
from myntos.domain.ledger.lookups import (
    user_names_by_id as _user_names,
)
from myntos.domain.ledger.lookups import (
    voucher_numbers_by_id as _voucher_numbers,
)
from myntos.domain.ledger.lookups import (
    write_voucher_explanation as _write_explanation,
)
from myntos.domain.ledger.models import Company, Transaction, TransactionLine

from ._common import (
    MAX_NOTES,
    ORE,
    ZERO,
    DividendCreateInput,
    DividendPayoutView,
    DividendView,
    _check_explanation,
    _check_money,
    _ensure_known_active_account,
    _is_valid_pg_int32,
    _laan_journal,
    _lock_open_company,
    _reject_control_chars,
    _require_as_for_dividend,
    _resolve_payment_account,
)


def _dividend_paid_amount(decision: DividendDecision) -> Decimal:
    return sum(
        (p.amount for p in decision.payouts if p.reversal_transaction_pk is None),
        ZERO,
    )


def _build_dividend_view(
    decision: DividendDecision,
    *,
    voucher_nos: dict[int, str],
    user_names: dict[int, str],
) -> DividendView:
    paid = _dividend_paid_amount(decision)
    if decision.status == DividendStatus.REVERSERT.value:
        remaining = ZERO
    else:
        remaining = max(ZERO, decision.total_amount - paid)
    payout_views = [
        DividendPayoutView(
            id=p.id,
            decision_id=p.decision_id,
            paid_on=p.paid_on,
            amount=p.amount,
            payment_account=p.payment_account,
            transaction_id=p.transaction_pk,
            voucher_no=(
                voucher_nos.get(p.transaction_pk) if p.transaction_pk is not None else None
            ),
            reversal_transaction_id=p.reversal_transaction_pk,
            reversal_voucher_no=(
                voucher_nos.get(p.reversal_transaction_pk)
                if p.reversal_transaction_pk is not None
                else None
            ),
            reversed=p.reversal_transaction_pk is not None,
            created_by_id=p.created_by_user_id,
            created_by_name=(
                user_names.get(p.created_by_user_id) if p.created_by_user_id is not None else None
            ),
            created_at=p.created_at,
        )
        for p in decision.payouts
    ]
    return DividendView(
        id=decision.id,
        company_id=decision.company_id,
        journal=LAAN_JOURNAL_ID,
        fiscal_year=decision.fiscal_year,
        decision_date=decision.decision_date,
        kind=DividendKind(decision.kind),
        total_amount=decision.total_amount,
        paid_amount=paid,
        remaining_amount=remaining,
        status=DividendStatus(decision.status),
        provision_transaction_id=decision.provision_transaction_pk,
        provision_voucher_no=(
            voucher_nos.get(decision.provision_transaction_pk)
            if decision.provision_transaction_pk is not None
            else None
        ),
        provision_reversal_id=decision.provision_reversal_pk,
        provision_reversal_voucher_no=(
            voucher_nos.get(decision.provision_reversal_pk)
            if decision.provision_reversal_pk is not None
            else None
        ),
        notes=decision.notes,
        created_by_id=decision.created_by_user_id,
        created_by_name=(
            user_names.get(decision.created_by_user_id)
            if decision.created_by_user_id is not None
            else None
        ),
        created_at=decision.created_at,
        payouts=payout_views,
    )


async def get_dividend_row(
    db: AsyncSession, *, company: Company, dividend_id: int, for_update: bool = False
) -> DividendDecision:
    if not _is_valid_pg_int32(dividend_id):
        raise DividendNotFoundError("finner ikke utbyttevedtaket i dette regnskapet")
    stmt = (
        select(DividendDecision)
        .options(selectinload(DividendDecision.payouts))
        .execution_options(populate_existing=True)
        .where(DividendDecision.id == dividend_id, DividendDecision.company_id == company.id)
    )
    if for_update:
        stmt = stmt.with_for_update()
    decision = await db.scalar(stmt)
    if decision is None:
        raise DividendNotFoundError("finner ikke utbyttevedtaket i dette regnskapet")
    return decision


async def get_dividend_payout_row(
    db: AsyncSession,
    *,
    company: Company,
    dividend_payout_id: int,
    dividend_id: int | None = None,
    for_update: bool = False,
) -> DividendPayout:
    if not _is_valid_pg_int32(dividend_payout_id) or (
        dividend_id is not None and not _is_valid_pg_int32(dividend_id)
    ):
        raise DividendPayoutNotFoundError("finner ikke utbytteutbetalingen i dette regnskapet")
    query = select(DividendPayout).where(
        DividendPayout.id == dividend_payout_id,
        DividendPayout.company_id == company.id,
    )
    if dividend_id is not None:
        query = query.where(DividendPayout.decision_id == dividend_id)
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    payout = await db.scalar(query)
    if payout is None:
        raise DividendPayoutNotFoundError("finner ikke utbytteutbetalingen i dette regnskapet")
    return payout


async def list_dividends(db: AsyncSession, *, company: Company) -> list[DividendView]:
    decisions = list(
        await db.scalars(
            select(DividendDecision)
            .options(selectinload(DividendDecision.payouts))
            .where(DividendDecision.company_id == company.id)
            .order_by(
                DividendDecision.fiscal_year.desc(),
                DividendDecision.decision_date.desc(),
                DividendDecision.id.desc(),
            )
        )
    )
    tx_ids: set[int] = set()
    user_ids: set[int] = set()
    for d in decisions:
        if d.provision_transaction_pk is not None:
            tx_ids.add(d.provision_transaction_pk)
        if d.provision_reversal_pk is not None:
            tx_ids.add(d.provision_reversal_pk)
        if d.created_by_user_id is not None:
            user_ids.add(d.created_by_user_id)
        for p in d.payouts:
            if p.transaction_pk is not None:
                tx_ids.add(p.transaction_pk)
            if p.reversal_transaction_pk is not None:
                tx_ids.add(p.reversal_transaction_pk)
            if p.created_by_user_id is not None:
                user_ids.add(p.created_by_user_id)
    voucher_nos = await _voucher_numbers(db, company, tx_ids)
    user_names = await _user_names(db, user_ids)
    return [
        _build_dividend_view(d, voucher_nos=voucher_nos, user_names=user_names) for d in decisions
    ]


async def get_dividend(db: AsyncSession, *, company: Company, dividend_id: int) -> DividendView:
    decision = await get_dividend_row(db, company=company, dividend_id=dividend_id)
    tx_ids: set[int] = set()
    user_ids: set[int] = set()
    if decision.provision_transaction_pk is not None:
        tx_ids.add(decision.provision_transaction_pk)
    if decision.provision_reversal_pk is not None:
        tx_ids.add(decision.provision_reversal_pk)
    if decision.created_by_user_id is not None:
        user_ids.add(decision.created_by_user_id)
    for p in decision.payouts:
        if p.transaction_pk is not None:
            tx_ids.add(p.transaction_pk)
        if p.reversal_transaction_pk is not None:
            tx_ids.add(p.reversal_transaction_pk)
        if p.created_by_user_id is not None:
            user_ids.add(p.created_by_user_id)
    voucher_nos = await _voucher_numbers(db, company, tx_ids)
    user_names = await _user_names(db, user_ids)
    return _build_dividend_view(decision, voucher_nos=voucher_nos, user_names=user_names)


async def create_dividend(
    db: AsyncSession,
    *,
    company: Company,
    data: DividendCreateInput,
    created_by_user_id: int | None,
) -> DividendDecision:
    company = await _lock_open_company(db, company)
    _require_as_for_dividend(company)
    _reject_control_chars(data.notes, multiline=True)
    if not 2000 <= data.fiscal_year <= 2100:
        raise InvalidLoanDataError("regnskapsåret må være mellom 2000 og 2100")
    amount = _check_money(data.total_amount, label="utbyttebeløp", allow_zero=False)
    notes = (data.notes or "").strip() or None
    if notes is not None and len(notes) > MAX_NOTES:
        raise InvalidLoanDataError(f"notatet kan være høyst {MAX_NOTES} tegn")

    decision = DividendDecision(
        company_id=company.id,
        fiscal_year=data.fiscal_year,
        decision_date=data.decision_date,
        kind=data.kind.value,
        total_amount=amount,
        status=DividendStatus.UTKAST.value,
        notes=notes,
        created_by_user_id=created_by_user_id,
    )
    db.add(decision)
    await db.flush()
    return decision


async def delete_dividend(db: AsyncSession, *, company: Company, dividend_id: int) -> None:
    company = await _lock_open_company(db, company)
    decision = await get_dividend_row(db, company=company, dividend_id=dividend_id, for_update=True)
    if (
        decision.status != DividendStatus.UTKAST.value
        or decision.provision_transaction_pk is not None
        or decision.payouts
    ):
        raise DividendStateError(
            "kan ikke slette et utbyttevedtak som er bokført. "
            "Reverser utbetalinger og avsetning i stedet"
        )
    await db.delete(decision)
    await db.flush()


async def book_dividend_provision(
    db: AsyncSession,
    *,
    company: Company,
    dividend_id: int,
    posting_date: date | None = None,
    booked_by_user_id: int | None = None,
) -> tuple[DividendDecision, Transaction]:
    company = await _lock_open_company(db, company)
    decision = await get_dividend_row(db, company=company, dividend_id=dividend_id, for_update=True)
    _require_as_for_dividend(company)
    if (
        decision.status != DividendStatus.UTKAST.value
        or decision.provision_transaction_pk is not None
    ):
        raise DividendStateError("utbytteavsetningen er allerede bokført eller reversert")

    kind = DividendKind(decision.kind)
    effective_date = posting_date or (
        date(decision.fiscal_year, 12, 31)
        if kind is DividendKind.ORDINAERT
        else decision.decision_date
    )
    financial_year = await ledger_service.ensure_financial_year(
        db, company, effective_date.year, on=effective_date
    )
    disp_acc = await _ensure_known_active_account(
        db, company=company, number=DIVIDEND_DISPOSITION_ACCOUNT
    )
    payable_acc = await _ensure_known_active_account(
        db, company=company, number=DIVIDEND_PAYABLE_ACCOUNT
    )
    journal = await _laan_journal(db, company)

    kind_labels = {
        DividendKind.ORDINAERT: "Ordinært utbytte",
        DividendKind.TILLEGGSUTBYTTE: "Tilleggsutbytte",
        DividendKind.EKSTRAORDINAERT: "Ekstraordinært utbytte",
    }
    voucher_text = f"Avsatt {kind_labels[kind].lower()} {decision.fiscal_year}"[:255]
    amount = decision.total_amount.quantize(ORE)

    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=effective_date.month,
        transaction_date=effective_date,
        gl_posting_date=effective_date,
        description=voucher_text,
        voucher_type=DIVIDEND_PROVISION_VOUCHER_TYPE,
        created_by_user_id=booked_by_user_id,
    )
    tx.lines = [
        TransactionLine(
            record_id="1",
            account=disp_acc,
            description=voucher_text,
            debit=amount,
            credit=ZERO,
        ),
        TransactionLine(
            record_id="2",
            account=payable_acc,
            description=voucher_text,
            debit=ZERO,
            credit=amount,
        ),
    ]
    posting.post(tx)
    db.add(tx)
    await db.flush()
    await _write_explanation(
        db,
        company,
        tx,
        f"Avsetning av {kind_labels[kind].lower()} for regnskapsåret {decision.fiscal_year} "
        f"(vedtatt {decision.decision_date:%d.%m.%Y}): {amount:.2f} kr (Debet 8920 / Kredit 2800).",
    )

    decision.provision_transaction_pk = tx.id
    decision.status = DividendStatus.AVSATT.value
    await db.flush()
    return decision, tx


async def book_dividend_payout(
    db: AsyncSession,
    *,
    company: Company,
    dividend_id: int,
    paid_on: date,
    amount: Decimal,
    payment_account: str = BANK_ACCOUNT,
    booked_by_user_id: int | None = None,
) -> tuple[DividendDecision, DividendPayout, Transaction]:
    company = await _lock_open_company(db, company)
    decision = await get_dividend_row(db, company=company, dividend_id=dividend_id, for_update=True)
    _require_as_for_dividend(company)
    if (
        decision.provision_transaction_pk is None
        or decision.provision_reversal_pk is not None
        or decision.status
        not in (DividendStatus.AVSATT.value, DividendStatus.DELVIS_UTBETALT.value)
    ):
        raise DividendStateError(
            "utbytte må være avsatt (og ikke ferdig utbetalt eller reversert) "
            "før utbetaling kan bokføres"
        )

    payout_amount = _check_money(amount, label="utbetalingsbeløp", allow_zero=False)
    already_paid = _dividend_paid_amount(decision)
    remaining = max(ZERO, decision.total_amount - already_paid)
    if payout_amount > remaining:
        raise DividendStateError(
            f"utbetalingsbeløpet ({payout_amount:.2f} kr) overstiger gjenstående ubetalt utbytte "
            f"({remaining:.2f} kr)"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, paid_on.year, on=paid_on
    )
    payable_acc = await _ensure_known_active_account(
        db, company=company, number=DIVIDEND_PAYABLE_ACCOUNT
    )
    bank_acc = await _resolve_payment_account(db, company=company, payment_account=payment_account)
    journal = await _laan_journal(db, company)

    voucher_text = f"Utbetaling av utbytte ({decision.fiscal_year})"[:255]
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=paid_on.month,
        transaction_date=paid_on,
        gl_posting_date=paid_on,
        description=voucher_text,
        voucher_type=DIVIDEND_PAYOUT_VOUCHER_TYPE,
        created_by_user_id=booked_by_user_id,
    )
    tx.lines = [
        TransactionLine(
            record_id="1",
            account=payable_acc,
            description=voucher_text,
            debit=payout_amount,
            credit=ZERO,
        ),
        TransactionLine(
            record_id="2",
            account=bank_acc,
            description=voucher_text,
            debit=ZERO,
            credit=payout_amount,
        ),
    ]
    posting.post(tx)
    db.add(tx)
    await db.flush()
    await _write_explanation(
        db,
        company,
        tx,
        f"Utbetaling av utbytte for {decision.fiscal_year}: {payout_amount:.2f} kr "
        f"(Debet 2800 / Kredit {bank_acc.account_number}).",
    )

    payout = DividendPayout(
        company_id=company.id,
        decision_id=decision.id,
        paid_on=paid_on,
        amount=payout_amount,
        payment_account=bank_acc.account_number,
        transaction_pk=tx.id,
        created_by_user_id=booked_by_user_id,
    )
    db.add(payout)
    decision.payouts.append(payout)
    new_paid = already_paid + payout_amount
    decision.status = (
        DividendStatus.UTBETALT.value
        if new_paid >= decision.total_amount
        else DividendStatus.DELVIS_UTBETALT.value
    )
    await db.flush()
    return decision, payout, tx


async def reverse_dividend_payout(
    db: AsyncSession,
    *,
    company: Company,
    dividend_id: int,
    dividend_payout_id: int,
    explanation: str,
    reversed_by_user_id: int | None = None,
) -> tuple[DividendDecision, DividendPayout, Transaction]:
    # Lock Company -> DividendDecision -> DividendPayout in canonical order and
    # resolve both IDs under company_id so sibling-company probes always return 404.
    company = await _lock_open_company(db, company)
    decision = await get_dividend_row(db, company=company, dividend_id=dividend_id, for_update=True)
    payout = await get_dividend_payout_row(
        db,
        company=company,
        dividend_payout_id=dividend_payout_id,
        dividend_id=decision.id,
        for_update=True,
    )
    cleaned = _check_explanation(explanation)
    if payout.transaction_pk is None or payout.reversal_transaction_pk is not None:
        raise DividendStateError("utbytteutbetalingen er allerede reversert eller mangler bilag")

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=payout.transaction_pk
    )
    financial_year = await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )
    reversal = posting.build_reversal(
        original,
        transaction_id=await ledger_service._next_voucher_number(
            db, original.journal_id, financial_year.year
        ),
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=financial_year.year,
        description=f"Reversering av {original.transaction_id}: {original.description}"[:255],
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = reversed_by_user_id
    posting.post(reversal)
    db.add(reversal)
    try:
        await db.flush()
    except IntegrityError as error:
        raise DividendStateError(
            "utbytteutbetalingen er allerede reversert eller mangler bilag"
        ) from error
    await _write_explanation(db, company, reversal, cleaned)

    payout.reversal_transaction_pk = reversal.id
    active_paid = _dividend_paid_amount(decision)
    if active_paid <= ZERO:
        decision.status = DividendStatus.AVSATT.value
    elif active_paid < decision.total_amount:
        decision.status = DividendStatus.DELVIS_UTBETALT.value
    else:
        decision.status = DividendStatus.UTBETALT.value
    await db.flush()
    return decision, payout, reversal


async def reverse_dividend_provision(
    db: AsyncSession,
    *,
    company: Company,
    dividend_id: int,
    explanation: str,
    reversed_by_user_id: int | None = None,
) -> tuple[DividendDecision, Transaction]:
    company = await _lock_open_company(db, company)
    decision = await get_dividend_row(db, company=company, dividend_id=dividend_id, for_update=True)
    cleaned = _check_explanation(explanation)
    if decision.provision_transaction_pk is None or decision.provision_reversal_pk is not None:
        raise DividendStateError("utbytteavsetningen er ikke bokført eller er allerede reversert")
    if any(p.reversal_transaction_pk is None for p in decision.payouts):
        raise DividendStateError(
            "alle utbetalinger må reverseres før selve utbytteavsetningen kan reverseres"
        )

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=decision.provision_transaction_pk
    )
    financial_year = await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )
    reversal = posting.build_reversal(
        original,
        transaction_id=await ledger_service._next_voucher_number(
            db, original.journal_id, financial_year.year
        ),
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=financial_year.year,
        description=f"Reversering av {original.transaction_id}: {original.description}"[:255],
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = reversed_by_user_id
    posting.post(reversal)
    db.add(reversal)
    try:
        await db.flush()
    except IntegrityError as error:
        raise DividendStateError(
            "utbytteavsetningen er ikke bokført eller er allerede reversert"
        ) from error
    await _write_explanation(db, company, reversal, cleaned)

    decision.provision_reversal_pk = reversal.id
    decision.status = DividendStatus.REVERSERT.value
    await db.flush()
    return decision, reversal
