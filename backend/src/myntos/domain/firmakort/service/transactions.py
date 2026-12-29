"""CSV import (with foreign-currency conversion), listing, receipt updates, and matching."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import and_, exists, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from myntos.db.session import release_db_before_io
from myntos.domain.firmakort import parsers
from myntos.domain.firmakort.errors import (
    CardTransactionStateError,
    InvalidCardStatementError,
)
from myntos.domain.firmakort.models import CardTransaction, CardTxStatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
)
from myntos.domain.ledger.models import AccountType, Company, Journal, Transaction
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ORE, ZERO
from myntos.integrations import norgesbank

from ._common import (
    CardImportResult,
    CardTransactionView,
    _check_exchange_rate,
    _hydrate_transactions,
    _is_matched_voucher_reversed,
    get_card_row,
    get_transaction_row,
)


async def _convert_foreign_row_to_nok(
    row: parsers.ParsedCardRow,
    *,
    exchange_rate: Decimal | None,
) -> tuple[Decimal, Decimal, str]:
    """Convert a non-NOK card statement row to NOK using explicit rate or Norges Bank midkurs.

    Refuses with :class:`InvalidCardStatementError` rather than silently importing
    foreign currency 1:1 as NOK.
    """
    foreign_amt = (row.foreign_amount if row.foreign_amount is not None else row.amount).quantize(
        ORE
    )
    if exchange_rate is not None:
        raw_nok = foreign_amt * exchange_rate
        if not raw_nok.is_finite() or abs(raw_nok.adjusted()) > MAX_DECIMAL_EXPONENT:
            raise InvalidCardStatementError(
                f"Omregnet NOK-beløp på linje {row.row_number} er for stort."
            )
        nok_amt = raw_nok.quantize(ORE, rounding=ROUND_HALF_UP)
        if nok_amt == ZERO:
            raise InvalidCardStatementError(
                f"Omregnet NOK-beløp på linje {row.row_number} ble 0,00 kr."
            )
        note = (
            f"Linje {row.row_number}: {foreign_amt:.2f} {row.currency} omregnet til "
            f"{nok_amt:.2f} NOK med oppgitt valutakurs {exchange_rate}."
        )
        return nok_amt, foreign_amt, note

    try:
        rate = await norgesbank.rate_for(row.currency, on=row.tx_date)
    except norgesbank.RateUnavailableError as err:
        raise InvalidCardStatementError(
            f"Kortutskriften inneholder beløp i {row.currency} uten NOK-beløp "
            f"(linje {row.row_number}), og valutakurs fra Norges Bank var ikke tilgjengelig "
            f"for {row.tx_date.isoformat()}. Last opp en utskrift med NOK-beløp eller oppgi "
            "valutakurs for å importere."
        ) from err

    raw_nb_nok = foreign_amt * rate.kroner_per_unit
    if not raw_nb_nok.is_finite() or abs(raw_nb_nok.adjusted()) > MAX_DECIMAL_EXPONENT:
        raise InvalidCardStatementError(
            f"Omregnet NOK-beløp på linje {row.row_number} er for stort."
        )
    nok_amt = rate.to_kroner(foreign_amt)
    if nok_amt == ZERO:
        raise InvalidCardStatementError(
            f"Omregnet NOK-beløp på linje {row.row_number} ble 0,00 kr."
        )
    note = (
        f"Linje {row.row_number}: {foreign_amt:.2f} {row.currency} omregnet til "
        f"{nok_amt:.2f} NOK med Norges Banks midkurs {rate.kroner_per_unit:.4f} "
        f"({rate.quoted_on.isoformat()}). Kontroller mot faktisk belastet NOK-beløp på "
        "kortfakturaen."
    )
    return nok_amt, foreign_amt, note


async def import_csv(
    db: AsyncSession,
    *,
    company: Company,
    card_id: int,
    content: bytes,
    invert_signs: bool = False,
    exchange_rate: Decimal | None = None,
    created_by_user_id: int | None = None,
) -> CardImportResult:
    """Import a corporate card CSV statement with deterministic SHA-256 deduplication."""
    card = await get_card_row(db, company=company, card_id=card_id)
    checked_rate = (
        _check_exchange_rate(exchange_rate, field="valutakurs")
        if exchange_rate is not None
        else None
    )
    parsed = parsers.parse_card_csv(content, invert_signs=invert_signs)

    incoming_hashes = list(dict.fromkeys(r.dedup_hash for r in parsed.rows))
    existing_hashes: set[str] = set()
    for start in range(0, len(incoming_hashes), 1000):
        chunk = incoming_hashes[start : start + 1000]
        existing_hashes.update(
            await db.scalars(
                select(CardTransaction.dedup_hash).where(
                    CardTransaction.company_id == company.id,
                    CardTransaction.card_id == card.id,
                    CardTransaction.dedup_hash.in_(chunk),
                )
            )
        )

    warnings = list(parsed.warnings)
    skipped = 0
    seen_in_batch: set[str] = set()
    to_import: list[parsers.ParsedCardRow] = []
    for row in parsed.rows:
        if row.dedup_hash in existing_hashes or row.dedup_hash in seen_in_batch:
            skipped += 1
            continue
        seen_in_batch.add(row.dedup_hash)
        to_import.append(row)

    # Resolve all foreign-currency FX rates OUTSIDE any DB writes/connection.
    if checked_rate is None and any(not row.amount_is_nok for row in to_import):
        await release_db_before_io(db)
    prepared: list[tuple[parsers.ParsedCardRow, Decimal, Decimal | None]] = []
    for row in to_import:
        nok_amount = row.amount
        foreign_amount = row.foreign_amount
        if not row.amount_is_nok:
            nok_amount, foreign_amount, fx_warning = await _convert_foreign_row_to_nok(
                row, exchange_rate=checked_rate
            )
            warnings.append(fx_warning)
        prepared.append((row, nok_amount, foreign_amount))

    created_rows: list[CardTransaction] = []
    if prepared:
        # Lock CorporateCard FOR UPDATE after external FX HTTP (404 if deleted
        # concurrently) and re-check dedup hashes against committed state so
        # concurrent imports stay idempotent instead of failing on unique/FK constraints.
        card = await get_card_row(db, company=company, card_id=card_id, for_update=True)
        prepared_hashes = [row.dedup_hash for row, _, _ in prepared]
        fresh_existing: set[str] = set()
        for start in range(0, len(prepared_hashes), 1000):
            chunk = prepared_hashes[start : start + 1000]
            fresh_existing.update(
                await db.scalars(
                    select(CardTransaction.dedup_hash).where(
                        CardTransaction.company_id == company.id,
                        CardTransaction.card_id == card.id,
                        CardTransaction.dedup_hash.in_(chunk),
                    )
                )
            )
        for row, nok_amount, foreign_amount in prepared:
            if row.dedup_hash in fresh_existing:
                skipped += 1
                continue
            tx_row = CardTransaction(
                company_id=company.id,
                card_id=card.id,
                tx_date=row.tx_date,
                merchant=row.merchant,
                description=row.description,
                amount=nok_amount,
                currency=row.currency,
                foreign_amount=foreign_amount,
                dedup_hash=row.dedup_hash,
                status=CardTxStatus.UAVSTEMT.value,
                matched_transaction_pk=None,
                receipt_missing=row.receipt_missing,
                created_by_user_id=created_by_user_id,
            )
            tx_row.card = card
            db.add(tx_row)
            created_rows.append(tx_row)

    await db.flush()
    hydrated = await _hydrate_transactions(db, company, created_rows)
    return CardImportResult(
        card_id=card.id,
        detected_issuer=parsed.detected_issuer,
        imported_count=len(created_rows),
        skipped_duplicates=skipped,
        warnings=tuple(warnings),
        transactions=tuple(hydrated),
    )


async def list_transactions(
    db: AsyncSession,
    *,
    company: Company,
    card_id: int | None = None,
    status: CardTxStatus | None = None,
    mangler_kvittering: bool | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[CardTransactionView]:
    """List corporate card transactions for ``company`` with optional filters."""
    stmt = (
        select(CardTransaction)
        .options(selectinload(CardTransaction.card))
        .where(CardTransaction.company_id == company.id)
    )
    if card_id is not None:
        # Ensure card belongs to company (404 across companies)
        await get_card_row(db, company=company, card_id=card_id)
        stmt = stmt.where(CardTransaction.card_id == card_id)
    if status is CardTxStatus.UAVSTEMT or status is CardTxStatus.MATCHET:
        rev_tx = aliased(Transaction)
        rev_journal = aliased(Journal)
        matched_voucher_reversed = exists(
            select(rev_tx.id)
            .join(rev_journal, rev_journal.id == rev_tx.journal_id)
            .where(
                rev_journal.company_id == company.id,
                rev_tx.reverses_transaction_pk == CardTransaction.matched_transaction_pk,
                rev_tx.posted_at.is_not(None),
            )
        )
        if status is CardTxStatus.UAVSTEMT:
            stmt = stmt.where(
                or_(
                    CardTransaction.status == CardTxStatus.UAVSTEMT.value,
                    and_(
                        CardTransaction.status == CardTxStatus.MATCHET.value,
                        CardTransaction.matched_transaction_pk.is_not(None),
                        matched_voucher_reversed,
                    ),
                )
            )
        else:
            stmt = stmt.where(
                CardTransaction.status == CardTxStatus.MATCHET.value,
                not_(
                    and_(
                        CardTransaction.matched_transaction_pk.is_not(None),
                        matched_voucher_reversed,
                    )
                ),
            )
    elif status is not None:
        stmt = stmt.where(CardTransaction.status == status.value)
    if mangler_kvittering is True:
        stmt = stmt.where(
            CardTransaction.receipt_missing.is_(True),
            CardTransaction.status != CardTxStatus.IGNORERT.value,
        )
    elif mangler_kvittering is False:
        stmt = stmt.where(CardTransaction.receipt_missing.is_(False))
    if from_date is not None:
        stmt = stmt.where(CardTransaction.tx_date >= from_date)
    if to_date is not None:
        stmt = stmt.where(CardTransaction.tx_date <= to_date)

    ordered = stmt.order_by(CardTransaction.tx_date.desc(), CardTransaction.id.desc())
    if offset > 0:
        ordered = ordered.offset(offset)
    if limit is not None:
        ordered = ordered.limit(limit)
    rows = list(await db.scalars(ordered))
    return await _hydrate_transactions(db, company, rows)


async def update_transaction(
    db: AsyncSession,
    *,
    company: Company,
    tx_id: int,
    receipt_missing: bool | None = None,
    ignore: bool | None = None,
) -> CardTransactionView:
    """Toggle missing-receipt flag or mark an unreconciled card transaction ignored/unignored."""
    tx = await get_transaction_row(
        db, company=company, tx_id=tx_id, for_update=(ignore is not None)
    )
    if receipt_missing is not None:
        tx.receipt_missing = receipt_missing
    if ignore is not None:
        if ignore:
            if tx.status == CardTxStatus.MATCHET.value and await _is_matched_voucher_reversed(
                db, company, tx
            ):
                tx.status = CardTxStatus.UAVSTEMT.value
                tx.matched_transaction_pk = None
            if tx.status != CardTxStatus.UAVSTEMT.value:
                raise CardTransactionStateError("bare uavstemte korttransaksjoner kan ignoreres")
            tx.status = CardTxStatus.IGNORERT.value
            tx.receipt_missing = False
        else:
            if tx.status != CardTxStatus.IGNORERT.value:
                raise CardTransactionStateError(
                    "bare ignorerte korttransaksjoner kan gjenåpnes som uavstemte"
                )
            tx.status = CardTxStatus.UAVSTEMT.value
    await db.flush()
    return (await _hydrate_transactions(db, company, [tx]))[0]


_NOK_MATCH_TOLERANCE = Decimal("1.00")
_FX_MATCH_MIN_TOLERANCE = Decimal("5.00")
_FX_MATCH_REL_TOLERANCE = Decimal("0.05")


def _validate_voucher_match_amount(tx: CardTransaction, voucher: Transaction) -> None:
    """Refuse matching a card line to a voucher with an incompatible amount or sign."""
    expected_abs = abs(tx.amount).quantize(ORE)
    tolerance = (
        _NOK_MATCH_TOLERANCE
        if tx.currency == "NOK"
        else max(_FX_MATCH_MIN_TOLERANCE, (expected_abs * _FX_MATCH_REL_TOLERANCE).quantize(ORE))
    )

    liab_acct_no = tx.card.liability_account
    liab_lines = [ln for ln in voucher.lines if ln.account.account_number == liab_acct_no]
    if liab_lines:
        # On the card's liability account (e.g. 2385), purchases are credits (positive net)
        # and card refunds are debits (negative net).
        liab_net = sum((ln.credit - ln.debit for ln in liab_lines), ZERO).quantize(ORE)
        if liab_net == ZERO:
            raise CardTransactionStateError(
                f"bilaget ({voucher.transaction_id}) har netto 0,00 kr på konto {liab_acct_no} "
                "og kan ikke matches mot korttransaksjonen"
            )
        if (tx.amount > ZERO and liab_net < ZERO) or (tx.amount < ZERO and liab_net > ZERO):
            raise CardTransactionStateError(
                f"bilaget ({voucher.transaction_id}) har motsatt fortegn av korttransaksjonen "
                f"({tx.amount:.2f} kr) på konto {liab_acct_no}"
            )
        actual_abs = abs(liab_net).quantize(ORE)
        if abs(actual_abs - expected_abs) > tolerance:
            raise CardTransactionStateError(
                f"beløpet på bilaget ({voucher.transaction_id}, {actual_abs:.2f} kr) "
                f"avviker for mye fra korttransaksjonen ({expected_abs:.2f} kr)"
            )
        return

    total_debit = sum((ln.debit for ln in voucher.lines), ZERO).quantize(ORE)
    if total_debit <= ZERO:
        raise CardTransactionStateError(
            f"bilaget ({voucher.transaction_id}) har ingen beløpslinjer som kan matches "
            "mot korttransaksjonen"
        )

    vat_out = sum(
        (ln.credit for ln in voucher.lines if ln.account.account_number == OUTPUT_VAT_ACCOUNT),
        ZERO,
    )
    vat_in = sum(
        (ln.debit for ln in voucher.lines if ln.account.account_number == INPUT_VAT_ACCOUNT),
        ZERO,
    )
    candidates: list[Decimal] = [total_debit]
    # Reverse-charge vouchers book self-assessed VAT on both 2700 and 2710, so the
    # card payment amount equals total debit minus the self-assessed VAT pair.
    reverse_charge_vat = min(vat_out, vat_in)
    if reverse_charge_vat > ZERO:
        candidates.append((total_debit - reverse_charge_vat).quantize(ORE))

    # Also consider net settlement amount on bank/cash or non-VAT liability accounts.
    settlement_net = sum(
        (
            ln.credit - ln.debit
            for ln in voucher.lines
            if ln.account.account_number not in {INPUT_VAT_ACCOUNT, OUTPUT_VAT_ACCOUNT}
            and (
                ln.account.account_number == BANK_ACCOUNT
                or ln.account.is_bank_account
                or ln.account.account_type is AccountType.GJELD
            )
        ),
        ZERO,
    ).quantize(ORE)
    if settlement_net != ZERO:
        if (tx.amount > ZERO and settlement_net < ZERO) or (
            tx.amount < ZERO and settlement_net > ZERO
        ):
            raise CardTransactionStateError(
                f"bilaget ({voucher.transaction_id}) har motsatt fortegn av korttransaksjonen "
                f"({tx.amount:.2f} kr)"
            )
        candidates.append(abs(settlement_net).quantize(ORE))

    closest_amt = min(candidates, key=lambda c: abs(c - expected_abs))
    if abs(closest_amt - expected_abs) > tolerance:
        raise CardTransactionStateError(
            f"beløpet på bilaget ({voucher.transaction_id}, {closest_amt:.2f} kr) "
            f"avviker for mye fra korttransaksjonen ({expected_abs:.2f} kr)"
        )


async def match_transaction(
    db: AsyncSession,
    *,
    company: Company,
    tx_id: int,
    voucher_id: int,
    receipt_received: bool = True,
) -> CardTransactionView:
    """Match an unreconciled corporate card transaction to an existing posted voucher."""
    tx = await get_transaction_row(db, company=company, tx_id=tx_id, for_update=True)
    if tx.status == CardTxStatus.MATCHET.value and await _is_matched_voucher_reversed(
        db, company, tx
    ):
        tx.status = CardTxStatus.UAVSTEMT.value
        tx.matched_transaction_pk = None
    if tx.status != CardTxStatus.UAVSTEMT.value:
        raise CardTransactionStateError(
            "korttransaksjonen er allerede avstemt, bokført eller ignorert"
        )
    voucher = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_id)
    if voucher.posted_at is None:
        raise CardTransactionStateError("bilaget er ikke bokført og kan ikke matches")
    if voucher.reverses_transaction_pk is not None:
        raise CardTransactionStateError(
            "et reverseringsbilag kan ikke matches mot en korttransaksjon"
        )
    # Serialize concurrent matches targeting the same GL voucher across cards
    # BEFORE checking reversal/existing-match status to eliminate TOCTOU races.
    await db.execute(select(Transaction.id).where(Transaction.id == voucher.id).with_for_update())
    is_reversed = (
        await db.scalar(
            select(Transaction.id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.reverses_transaction_pk == voucher.id,
                Transaction.posted_at.is_not(None),
            )
            .limit(1)
        )
        is not None
    )
    if is_reversed:
        raise CardTransactionStateError(
            "et reversert bilag kan ikke matches mot en korttransaksjon"
        )
    other_active_id = await db.scalar(
        select(CardTransaction.id)
        .where(
            CardTransaction.company_id == company.id,
            CardTransaction.id != tx.id,
            CardTransaction.status.in_((CardTxStatus.MATCHET.value, CardTxStatus.BOKFORT.value)),
            CardTransaction.matched_transaction_pk == voucher.id,
        )
        .limit(1)
    )
    if other_active_id is not None:
        raise CardTransactionStateError(
            f"bilaget ({voucher.transaction_id}) er allerede koblet til en annen korttransaksjon"
        )
    _validate_voucher_match_amount(tx, voucher)

    tx.status = CardTxStatus.MATCHET.value
    tx.matched_transaction_pk = voucher.id
    if receipt_received:
        tx.receipt_missing = False
    await db.flush()
    return (await _hydrate_transactions(db, company, [tx]))[0]


async def unmatch_transaction(
    db: AsyncSession,
    *,
    company: Company,
    tx_id: int,
) -> CardTransactionView:
    """Undo a manual voucher match (``matchet`` -> ``uavstemt``). Booked vouchers must reverse."""
    tx = await get_transaction_row(db, company=company, tx_id=tx_id, for_update=True)
    if tx.status != CardTxStatus.MATCHET.value:
        raise CardTransactionStateError(
            "bare manuelt matchede korttransaksjoner kan avkobles. "
            "Bokførte bilag må reverseres med begrunnelse"
        )
    tx.status = CardTxStatus.UAVSTEMT.value
    tx.matched_transaction_pk = None
    await db.flush()
    return (await _hydrate_transactions(db, company, [tx]))[0]
