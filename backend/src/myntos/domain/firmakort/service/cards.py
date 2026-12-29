"""Corporate card CRUD and company-wide reconciliation / missing-receipt summaries."""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.firmakort.errors import (
    CardTransactionStateError,
    CorporateCardNotFoundError,
)
from myntos.domain.firmakort.models import (
    DEFAULT_CARD_LIABILITY_ACCOUNT,
    CardIssuer,
    CardTransaction,
    CardTxStatus,
    CorporateCard,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.oppgjor.common import load_accounts_by_number as _company_accounts

from ._common import (
    MAX_CARD_NAME,
    MAX_HOLDER_NAME,
    CardholderSummary,
    CorporateCardView,
    FirmakortSummaryView,
    LiabilityAccountBalance,
    _clean_last_four,
    _clean_required,
    _ensure_liability_account,
    _liability_balances,
    _resolve_employee_id,
    _reversed_matched_tx_ids,
    get_card_row,
)


async def list_cards(
    db: AsyncSession, *, company: Company, active_only: bool = False
) -> list[CorporateCardView]:
    """List every corporate card belonging to ``company`` with reconciliation totals."""
    stmt = select(CorporateCard).where(CorporateCard.company_id == company.id)
    if active_only:
        stmt = stmt.where(CorporateCard.active.is_(True))
    cards = list(await db.scalars(stmt.order_by(CorporateCard.active.desc(), CorporateCard.id)))
    if not cards:
        return []

    card_ids = [c.id for c in cards]
    tx_rows = list(
        await db.scalars(
            select(CardTransaction).where(
                CardTransaction.company_id == company.id,
                CardTransaction.card_id.in_(card_ids),
            )
        )
    )
    reversed_ids = await _reversed_matched_tx_ids(db, company, tx_rows)
    by_card: dict[int, list[CardTransaction]] = defaultdict(list)
    for tx in tx_rows:
        by_card[tx.card_id].append(tx)

    balances = await _liability_balances(db, company, [c.liability_account for c in cards])

    views: list[CorporateCardView] = []
    for card in cards:
        txs = by_card.get(card.id, [])
        unrec = [t for t in txs if t.status == CardTxStatus.UAVSTEMT.value or t.id in reversed_ids]
        missing = [t for t in txs if t.receipt_missing and t.status != CardTxStatus.IGNORERT.value]
        _, liab_bal = balances.get(card.liability_account, (card.liability_account, ZERO))
        views.append(
            CorporateCardView(
                id=card.id,
                company_id=card.company_id,
                card_name=card.card_name,
                last_four=card.last_four,
                issuer=CardIssuer(card.issuer),
                holder_name=card.holder_name,
                employee_id=card.employee_id,
                liability_account=card.liability_account,
                active=card.active,
                created_at=card.created_at,
                unreconciled_count=len(unrec),
                unreconciled_amount=sum((t.amount for t in unrec), start=ZERO).quantize(ORE),
                missing_receipt_count=len(missing),
                missing_receipt_amount=sum((t.amount for t in missing), start=ZERO).quantize(ORE),
                total_transactions=len(txs),
                liability_balance=liab_bal,
            )
        )
    return views


async def get_card_view(db: AsyncSession, *, company: Company, card_id: int) -> CorporateCardView:
    """Return one hydrated corporate card view or raise 404."""
    await get_card_row(db, company=company, card_id=card_id)
    for view in await list_cards(db, company=company):
        if view.id == card_id:
            return view
    raise CorporateCardNotFoundError("finner ikke firmakortet i dette selskapet")


async def create_card(
    db: AsyncSession,
    *,
    company: Company,
    card_name: str,
    last_four: str,
    issuer: CardIssuer = CardIssuer.ANNET,
    holder_name: str,
    employee_id: int | None = None,
    liability_account: str = DEFAULT_CARD_LIABILITY_ACCOUNT,
    active: bool = True,
    created_by_user_id: int | None = None,
) -> CorporateCardView:
    """Register a corporate credit or expense card for ``company``."""
    clean_name = _clean_required(card_name, field="kortnavn", max_len=MAX_CARD_NAME)
    clean_four = _clean_last_four(last_four)
    clean_holder = _clean_required(holder_name, field="kortholder", max_len=MAX_HOLDER_NAME)
    resolved_emp = await _resolve_employee_id(db, company, employee_id)

    accounts = await _company_accounts(db, company)
    liab_acct = await _ensure_liability_account(db, company, accounts, liability_account)

    card = CorporateCard(
        company_id=company.id,
        card_name=clean_name,
        last_four=clean_four,
        issuer=issuer.value,
        holder_name=clean_holder,
        employee_id=resolved_emp,
        liability_account=liab_acct.account_number,
        active=active,
        created_by_user_id=created_by_user_id,
    )
    db.add(card)
    await db.flush()
    return await get_card_view(db, company=company, card_id=card.id)


async def update_card(
    db: AsyncSession,
    *,
    company: Company,
    card_id: int,
    card_name: str | None = None,
    last_four: str | None = None,
    issuer: CardIssuer | None = None,
    holder_name: str | None = None,
    employee_id: int | None = None,
    clear_employee_id: bool = False,
    liability_account: str | None = None,
    active: bool | None = None,
) -> CorporateCardView:
    """Update a corporate card's metadata, linked employee, liability account, or active flag."""
    # Canonical lock order: CorporateCard FOR UPDATE -> CardTransaction (ASC).
    card = await get_card_row(db, company=company, card_id=card_id, for_update=True)
    if card_name is not None:
        card.card_name = _clean_required(card_name, field="kortnavn", max_len=MAX_CARD_NAME)
    if last_four is not None:
        card.last_four = _clean_last_four(last_four)
    if issuer is not None:
        card.issuer = issuer.value
    if holder_name is not None:
        card.holder_name = _clean_required(holder_name, field="kortholder", max_len=MAX_HOLDER_NAME)
    if clear_employee_id:
        card.employee_id = None
    elif employee_id is not None:
        card.employee_id = await _resolve_employee_id(db, company, employee_id)
    if liability_account is not None:
        accounts = await _company_accounts(db, company)
        liab_acct = await _ensure_liability_account(db, company, accounts, liability_account)
        if liab_acct.account_number != card.liability_account:
            locked_txs = list(
                await db.scalars(
                    select(CardTransaction)
                    .where(
                        CardTransaction.company_id == company.id,
                        CardTransaction.card_id == card.id,
                    )
                    .order_by(CardTransaction.id.asc())
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            )
            if any(row.status == CardTxStatus.BOKFORT.value for row in locked_txs):
                raise CardTransactionStateError(
                    "kan ikke endre gjeldskonto på et firmakort som har bokførte "
                    "transaksjoner. Reverser de bokførte transaksjonene først eller "
                    "opprett et nytt kort"
                )
        card.liability_account = liab_acct.account_number
    if active is not None:
        card.active = active
    await db.flush()
    return await get_card_view(db, company=company, card_id=card.id)


async def delete_card(db: AsyncSession, *, company: Company, card_id: int) -> None:
    """Delete a corporate card that has no matched or booked accounting history."""
    # Canonical lock order: CorporateCard FOR UPDATE -> CardTransaction (ASC),
    # preventing concurrent booking/matching/CSV import from racing cascade-delete.
    card = await get_card_row(db, company=company, card_id=card_id, for_update=True)
    all_tx_rows = list(
        await db.scalars(
            select(CardTransaction)
            .where(
                CardTransaction.company_id == company.id,
                CardTransaction.card_id == card.id,
            )
            .order_by(CardTransaction.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    linked_rows = [
        row
        for row in all_tx_rows
        if row.status in (CardTxStatus.MATCHET.value, CardTxStatus.BOKFORT.value)
    ]
    reversed_ids = await _reversed_matched_tx_ids(db, company, linked_rows)
    active_linked = [row for row in linked_rows if row.id not in reversed_ids]
    if active_linked:
        raise CardTransactionStateError(
            "kortet har bokførte eller matchede transaksjoner og kan ikke slettes. "
            "Deaktiver kortet i stedet for å bevare historikken"
        )
    await db.delete(card)
    await db.flush()


async def get_summary(db: AsyncSession, *, company: Company) -> FirmakortSummaryView:
    """Return company-wide corporate card reconciliation KPIs & per-cardholder receipt tracker."""
    cards = list(
        await db.scalars(
            select(CorporateCard)
            .where(CorporateCard.company_id == company.id)
            .order_by(CorporateCard.active.desc(), CorporateCard.id)
        )
    )
    txs = list(
        await db.scalars(select(CardTransaction).where(CardTransaction.company_id == company.id))
    )
    reversed_ids = await _reversed_matched_tx_ids(db, company, txs)
    by_card: dict[int, list[CardTransaction]] = defaultdict(list)
    for tx in txs:
        by_card[tx.card_id].append(tx)

    card_liab_nums = {c.liability_account for c in cards}
    query_liab_nums = sorted(card_liab_nums | {DEFAULT_CARD_LIABILITY_ACCOUNT})
    balances = await _liability_balances(db, company, query_liab_nums)
    # Surface the default 2385 Kredittkortgjeld balance whenever it exists and
    # has a non-zero GL balance (for instance from direct credit-card cashflow
    # bookings), even if no CorporateCard rows have been registered yet.
    if DEFAULT_CARD_LIABILITY_ACCOUNT not in card_liab_nums:
        default_entry = balances.get(DEFAULT_CARD_LIABILITY_ACCOUNT)
        if default_entry is None or default_entry[1] == ZERO:
            balances.pop(DEFAULT_CARD_LIABILITY_ACCOUNT, None)

    unrec_count = 0
    unrec_amount = ZERO
    matched_count = 0
    booked_count = 0
    ignored_count = 0
    missing_count = 0
    missing_amount = ZERO

    for tx in txs:
        effective = CardTxStatus.UAVSTEMT.value if tx.id in reversed_ids else tx.status
        if effective == CardTxStatus.UAVSTEMT.value:
            unrec_count += 1
            unrec_amount += tx.amount
        elif effective == CardTxStatus.MATCHET.value:
            matched_count += 1
        elif effective == CardTxStatus.BOKFORT.value:
            booked_count += 1
        elif effective == CardTxStatus.IGNORERT.value:
            ignored_count += 1
        if tx.receipt_missing and effective != CardTxStatus.IGNORERT.value:
            missing_count += 1
            missing_amount += tx.amount

    cardholders: list[CardholderSummary] = []
    for card in cards:
        ctxs = by_card.get(card.id, [])
        c_unrec = [
            t for t in ctxs if t.status == CardTxStatus.UAVSTEMT.value or t.id in reversed_ids
        ]
        c_missing = [
            t for t in ctxs if t.receipt_missing and t.status != CardTxStatus.IGNORERT.value
        ]
        c_matched = sum(
            1 for t in ctxs if t.status == CardTxStatus.MATCHET.value and t.id not in reversed_ids
        )
        c_booked = sum(1 for t in ctxs if t.status == CardTxStatus.BOKFORT.value)
        _, liab_bal = balances.get(card.liability_account, (card.liability_account, ZERO))
        cardholders.append(
            CardholderSummary(
                card_id=card.id,
                card_name=card.card_name,
                last_four=card.last_four,
                issuer=CardIssuer(card.issuer),
                holder_name=card.holder_name,
                employee_id=card.employee_id,
                liability_account=card.liability_account,
                active=card.active,
                unreconciled_count=len(c_unrec),
                unreconciled_amount=sum((t.amount for t in c_unrec), start=ZERO).quantize(ORE),
                missing_receipt_count=len(c_missing),
                missing_receipt_amount=sum((t.amount for t in c_missing), start=ZERO).quantize(ORE),
                matched_count=c_matched,
                booked_count=c_booked,
                liability_balance=liab_bal,
            )
        )

    liab_views = tuple(
        LiabilityAccountBalance(
            account_number=acct_no,
            description=desc,
            balance=bal,
        )
        for acct_no, (desc, bal) in sorted(balances.items())
    )
    total_liab = sum((item.balance for item in liab_views), start=ZERO).quantize(ORE)

    return FirmakortSummaryView(
        company_id=company.id,
        total_cards=len(cards),
        active_cards=sum(1 for c in cards if c.active),
        unreconciled_count=unrec_count,
        unreconciled_amount=unrec_amount.quantize(ORE),
        matched_count=matched_count,
        booked_count=booked_count,
        ignored_count=ignored_count,
        missing_receipt_count=missing_count,
        missing_receipt_amount=missing_amount.quantize(ORE),
        total_liability_balance=total_liab,
        liability_accounts=liab_views,
        cardholders=tuple(cardholders),
    )
