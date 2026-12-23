"""1-click booking, reversal, and monthly bank settlement for corporate cards (firmakort)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import exists, not_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from myntos.domain.firmakort.errors import (
    CardTransactionStateError,
    InvalidCorporateCardError,
)
from myntos.domain.firmakort.models import CardTransaction, CardTxStatus
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import kontoplan, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    NO_VAT_CODE,
    OUTPUT_VAT_ACCOUNT,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    ChartIncompleteError,
    InactiveAccountError,
    InvalidAmountError,
    TaxCodeNotAllowedError,
)
from myntos.domain.ledger.models import (
    AccountType,
    Company,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.ledger.service import PaymentMethod

from ._common import (
    _FORBIDDEN_EXPENSE_ACCOUNTS,
    ALLOWED_CARD_TAX_CODES,
    CARD_SETTLEMENT_VOUCHER_TYPE,
    CARD_TX_VOUCHER_TYPE,
    KORT_JOURNAL_ID,
    MAX_EXPLANATION,
    MIN_EXPLANATION,
    CardBookingResult,
    CardSettlementResult,
    _check_exchange_rate,
    _check_positive_money,
    _company_accounts,
    _ensure_liability_account,
    _hydrate_transactions,
    _is_matched_voucher_reversed,
    _kort_journal,
    _liability_balances,
    _write_explanation,
    get_card_row,
    get_transaction_row,
)


async def _resolve_tax_code(db: AsyncSession, company: Company, code: str) -> TaxCode:
    tax = await db.scalar(
        select(TaxCode)
        .options(selectinload(TaxCode.rates))
        .where(TaxCode.company_id == company.id, TaxCode.code == code)
    )
    if tax is None:
        raise InvalidCorporateCardError(f"selskapet har ingen mva-kode {code}")
    return tax


def _apply_foreign_nok_resolution(
    tx: CardTransaction,
    *,
    nok_amount: Decimal | None,
    exchange_rate: Decimal | None,
) -> None:
    """Guard against booking unconverted foreign-currency rows 1:1 as NOK."""
    if nok_amount is not None and exchange_rate is not None:
        raise InvalidCorporateCardError(
            "oppgi enten nok_amount eller exchange_rate, ikke begge samtidig"
        )
    if tx.currency == "NOK":
        return

    if tx.foreign_amount is None:
        if nok_amount is not None:
            checked_nok = _check_positive_money(nok_amount, field="NOK-beløp")
            tx.foreign_amount = tx.amount
            tx.amount = -checked_nok if tx.amount < ZERO else checked_nok
            return
        if exchange_rate is not None:
            checked_rate = _check_exchange_rate(exchange_rate, field="valutakurs")
            converted = (tx.amount * checked_rate).quantize(ORE, rounding=ROUND_HALF_UP)
            if converted == ZERO:
                raise InvalidAmountError("omregnet NOK-beløp må være større enn null")
            tx.foreign_amount = tx.amount
            tx.amount = converted
            return
        raise InvalidCorporateCardError(
            f"Korttransaksjonen er i {tx.currency} uten omregnet NOK-beløp og kan ikke bokføres "
            "1:1 som norske kroner. Oppgi belastet NOK-beløp (nok_amount) eller valutakurs "
            "(exchange_rate) før bokføring."
        )

    # Already converted (foreign_amount preserved): allow optional exact-settled NOK adjustment.
    if nok_amount is not None:
        checked_nok = _check_positive_money(nok_amount, field="NOK-beløp")
        tx.amount = -checked_nok if tx.amount < ZERO else checked_nok
    elif exchange_rate is not None:
        checked_rate = _check_exchange_rate(exchange_rate, field="valutakurs")
        converted = (tx.foreign_amount * checked_rate).quantize(ORE, rounding=ROUND_HALF_UP)
        if converted == ZERO:
            raise InvalidAmountError("omregnet NOK-beløp må være større enn null")
        tx.amount = converted


async def book_transaction(
    db: AsyncSession,
    *,
    company: Company,
    tx_id: int,
    expense_account: str,
    tax_code: str = NO_VAT_CODE,
    posting_date: date | None = None,
    description: str | None = None,
    receipt_received: bool = False,
    dimension_value_ids: Sequence[int] = (),
    nok_amount: Decimal | None = None,
    exchange_rate: Decimal | None = None,
    user_id: int | None = None,
) -> CardBookingResult:
    """1-click book a corporate card transaction onto expense + VAT vs card liability account.

    - Positive ``tx.amount`` (purchase): Debit expense (+ Debit ``2710`` input
      VAT) / Credit ``card.liability_account`` (default ``2385``).
    - Negative ``tx.amount`` (refund): Debit ``card.liability_account`` / Credit
      expense (+ Credit ``2710`` input VAT).
    - Reverse-charge codes (``86``-``89``, ``81``-``85``): full amount booked as
      cost, with self-assessed VAT posted to ``2700`` (and ``2710`` when
      deductible, or added to expense when non-deductible).
    """
    tx = await get_transaction_row(db, company=company, tx_id=tx_id, for_update=True)
    if tx.status == CardTxStatus.MATCHET.value and await _is_matched_voucher_reversed(
        db, company, tx
    ):
        tx.status = CardTxStatus.UAVSTEMT.value
        tx.matched_transaction_pk = None
    if tx.status != CardTxStatus.UAVSTEMT.value:
        raise CardTransactionStateError("bare uavstemte korttransaksjoner kan bokføres direkte")

    _apply_foreign_nok_resolution(tx, nok_amount=nok_amount, exchange_rate=exchange_rate)

    book_date = posting_date or tx.tx_date
    financial_year = await ledger_service.ensure_financial_year(
        db, company, book_date.year, on=book_date
    )

    accounts = await _company_accounts(db, company)
    liab_acct = await _ensure_liability_account(db, company, accounts, tx.card.liability_account)

    exp_no = expense_account.strip()
    if exp_no in _FORBIDDEN_EXPENSE_ACCOUNTS or exp_no == liab_acct.account_number:
        raise InvalidCorporateCardError(
            f"konto {exp_no} kan ikke brukes som kostnads-/eiendelskonto ved kortbokføring"
        )
    exp_acct = accounts.get(exp_no)
    if exp_acct is None:
        raise AccountNotFoundError(
            f"kontoplanen har ingen konto {exp_no}. Opprett kontoen under Kontoplan eller "
            "velg en eksisterende kostnadskonto"
        )
    if not exp_acct.is_active:
        raise InactiveAccountError(
            f"konto {exp_no} er deaktivert. Aktiver den i kontoplanen før bokføring"
        )
    if exp_acct.account_type not in (AccountType.KOSTNAD, AccountType.EIENDEL):
        raise InvalidCorporateCardError(
            f"konto {exp_no} må være en kostnads- eller eiendelskonto (klasse 1 eller 4-8)"
        )

    code = (tax_code or NO_VAT_CODE).strip() or NO_VAT_CODE
    if code not in ALLOWED_CARD_TAX_CODES:
        raise InvalidCorporateCardError(
            f"mva-kode {code} kan ikke brukes ved kortbokføring. "
            "Bruk 0 (ingen mva), 1 (25 %), 11 (15 %), 12 (11,11 %), 13 (12 %) eller "
            "86-89 for kjøp av tjenester fra utlandet"
        )

    allowed = vatstatus.allowed_tax_codes_on(company, book_date)
    if allowed is not None and code not in allowed:
        raise TaxCodeNotAllowedError(vatstatus.code_refusal_reason(company, code, book_date))

    dim_values = await dimension_service.resolve(
        db, company=company, value_ids=tuple(dimension_value_ids)
    )

    gross = abs(tx.amount).quantize(ORE)
    is_refund = tx.amount < ZERO
    line_desc = (description or "").strip()[:255] or f"{tx.merchant} ({tx.card.card_name})"[:255]

    lines: list[TransactionLine] = []
    seed = TAX_CODES_BY_CODE.get(code)
    is_reverse_charge = seed is not None and seed.reverse_charge

    if code == NO_VAT_CODE:
        basis_line = TransactionLine(
            account=exp_acct,
            description=line_desc,
            debit=ZERO if is_refund else gross,
            credit=gross if is_refund else ZERO,
        )
        if dim_values:
            dimension_service.allocate(basis_line, dim_values)
        lines.append(basis_line)
    elif is_reverse_charge:
        tax = await _resolve_tax_code(db, company, code)
        rate = posting.rate_on(tax, book_date)
        vat = posting.quantize_money(gross * rate)
        basis_line = TransactionLine(
            account=exp_acct,
            description=line_desc,
            debit=ZERO if is_refund else gross,
            credit=gross if is_refund else ZERO,
        )
        posting.set_tax_information(basis_line, tax_code=tax, rate=rate, basis=gross, amount=vat)
        if dim_values:
            dimension_service.allocate(basis_line, dim_values)
        lines.append(basis_line)
        if vat > ZERO:
            if OUTPUT_VAT_ACCOUNT not in accounts:
                raise ChartIncompleteError(
                    f"kontoplanen mangler konto {OUTPUT_VAT_ACCOUNT} for utgående mva"
                )
            out_vat_acct = accounts[OUTPUT_VAT_ACCOUNT]
            lines.append(
                TransactionLine(
                    account=out_vat_acct,
                    description=f"Beregnet mva tjenestekjøp utland, kode {code}"[:255],
                    debit=vat if is_refund else ZERO,
                    credit=ZERO if is_refund else vat,
                )
            )
            if seed is not None and seed.deductible:
                if INPUT_VAT_ACCOUNT not in accounts:
                    raise ChartIncompleteError(
                        f"kontoplanen mangler konto {INPUT_VAT_ACCOUNT} for inngående mva"
                    )
                in_vat_acct = accounts[INPUT_VAT_ACCOUNT]
                lines.append(
                    TransactionLine(
                        account=in_vat_acct,
                        description=f"Fradrag mva tjenestekjøp utland, kode {code}"[:255],
                        debit=ZERO if is_refund else vat,
                        credit=vat if is_refund else ZERO,
                    )
                )
            else:
                non_ded_line = TransactionLine(
                    account=exp_acct,
                    description=f"Ikke fradragsberettiget mva utland, kode {code}"[:255],
                    debit=ZERO if is_refund else vat,
                    credit=vat if is_refund else ZERO,
                )
                if dim_values:
                    dimension_service.allocate(non_ded_line, dim_values)
                lines.append(non_ded_line)
    else:
        tax = await _resolve_tax_code(db, company, code)
        rate = posting.rate_on(tax, book_date)
        net, vat = posting.split_gross(gross, rate)
        if net == ZERO:
            net, vat = gross, ZERO
        basis_line = TransactionLine(
            account=exp_acct,
            description=line_desc,
            debit=ZERO if is_refund else net,
            credit=net if is_refund else ZERO,
        )
        posting.set_tax_information(basis_line, tax_code=tax, rate=rate, basis=net, amount=vat)
        if dim_values:
            dimension_service.allocate(basis_line, dim_values)
        lines.append(basis_line)
        if vat > ZERO:
            if INPUT_VAT_ACCOUNT not in accounts:
                raise ChartIncompleteError(
                    f"kontoplanen mangler konto {INPUT_VAT_ACCOUNT} for inngående mva"
                )
            in_vat_acct = accounts[INPUT_VAT_ACCOUNT]
            lines.append(
                TransactionLine(
                    account=in_vat_acct,
                    description=f"Inngående mva kode {code} ({tx.merchant})"[:255],
                    debit=ZERO if is_refund else vat,
                    credit=vat if is_refund else ZERO,
                )
            )

    lines.append(
        TransactionLine(
            account=liab_acct,
            description=(f"Firmakort {tx.card.card_name} (*{tx.card.last_four}): {tx.merchant}")[
                :255
            ],
            debit=gross if is_refund else ZERO,
            credit=ZERO if is_refund else gross,
        )
    )

    for idx, line in enumerate(lines, start=1):
        line.record_id = str(idx)

    journal = await _kort_journal(db, company)
    voucher = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=book_date.month,
        transaction_date=book_date,
        gl_posting_date=book_date,
        description=line_desc,
        voucher_type=CARD_TX_VOUCHER_TYPE,
        source_document_id=f"KORT-{tx.card_id}-{tx.id}",
        created_by_user_id=user_id,
    )
    voucher.lines = lines
    posting.post(voucher)
    db.add(voucher)
    await db.flush()

    fx_note = (
        f" (originalbeløp {tx.foreign_amount:.2f} {tx.currency})"
        if tx.foreign_amount is not None and tx.currency != "NOK"
        else ""
    )
    await _write_explanation(
        db,
        company,
        voucher,
        f"Firmakorttransaksjon {tx.tx_date.isoformat()} på {tx.card.card_name} "
        f"(*{tx.card.last_four}, {tx.card.holder_name}): {tx.merchant}, "
        f"{tx.amount:.2f} NOK{fx_note}. Motkonto {liab_acct.account_number}.",
    )

    tx.status = CardTxStatus.BOKFORT.value
    tx.matched_transaction_pk = voucher.id
    if receipt_received:
        tx.receipt_missing = False
    await db.flush()

    hydrated = (await _hydrate_transactions(db, company, [tx]))[0]
    return CardBookingResult(
        transaction=hydrated,
        voucher_id=voucher.id,
        voucher_no=voucher.transaction_id,
        journal=KORT_JOURNAL_ID,
    )


async def reverse_booked_transaction(
    db: AsyncSession,
    *,
    company: Company,
    tx_id: int,
    explanation: str,
    user_id: int | None = None,
) -> CardBookingResult:
    """Reverse a directly booked corporate card voucher via ``posting.build_reversal``."""
    reason = explanation.strip()
    if len(reason) < MIN_EXPLANATION:
        raise InvalidCorporateCardError(
            f"begrunnelsen for reversering må være minst {MIN_EXPLANATION} tegn "
            "(bokføringsforskriften § 5-12)"
        )
    if len(reason) > MAX_EXPLANATION:
        raise InvalidCorporateCardError(f"begrunnelsen kan være høyst {MAX_EXPLANATION} tegn")

    tx = await get_transaction_row(db, company=company, tx_id=tx_id, for_update=True)
    if tx.status != CardTxStatus.BOKFORT.value or tx.matched_transaction_pk is None:
        raise CardTransactionStateError("bare bokførte korttransaksjoner kan reverseres her")

    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=tx.matched_transaction_pk
    )
    await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )

    reversal_no = await ledger_service._next_voucher_number(
        db, original.journal_id, original.financial_year
    )
    reversal = posting.build_reversal(
        original,
        transaction_id=reversal_no,
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=original.financial_year,
        description=f"Reversering av {original.transaction_id}: {reason[:180]}"[:255],
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = user_id
    posting.post(reversal)
    db.add(reversal)
    await db.flush()
    await _write_explanation(db, company, reversal, reason)

    tx.status = CardTxStatus.UAVSTEMT.value
    tx.matched_transaction_pk = None
    await db.flush()

    hydrated = (await _hydrate_transactions(db, company, [tx]))[0]
    return CardBookingResult(
        transaction=hydrated,
        voucher_id=reversal.id,
        voucher_no=reversal.transaction_id,
        journal=KORT_JOURNAL_ID,
    )


async def settle_card(
    db: AsyncSession,
    *,
    company: Company,
    card_id: int,
    amount: Decimal,
    settlement_date: date,
    payment_method: PaymentMethod = PaymentMethod.BANK,
    bank_account_number: str | None = None,
    description: str | None = None,
    user_id: int | None = None,
) -> CardSettlementResult:
    """Book a monthly corporate card statement payment: Dr 2385 / Cr 1920."""
    card = await get_card_row(db, company=company, card_id=card_id, for_update=True)
    pay_amount = _check_positive_money(amount, field="oppgjørsbeløp")

    source_doc_id = f"KORT-OPPGJOR-{card.id}-{settlement_date.isoformat()}"
    rev_alias = aliased(Transaction)
    rev_journal = aliased(Journal)
    existing_settlement = await db.scalar(
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.voucher_type == CARD_SETTLEMENT_VOUCHER_TYPE,
            Transaction.source_document_id == source_doc_id,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            not_(
                exists(
                    select(rev_alias.id)
                    .join(rev_journal, rev_journal.id == rev_alias.journal_id)
                    .where(
                        rev_journal.company_id == company.id,
                        rev_alias.reverses_transaction_pk == Transaction.id,
                        rev_alias.posted_at.is_not(None),
                    )
                )
            ),
        )
        .order_by(Transaction.id.desc())
        .limit(1)
    )
    if existing_settlement is not None:
        raise CardTransactionStateError(
            f"kortoppgjøret for {card.card_name} den {settlement_date.isoformat()} er allerede "
            f"bokført (bilag {existing_settlement.transaction_id}). Reverser det eksisterende "
            "oppgjørsbilaget først hvis beløpet eller kontoen var feil"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, settlement_date.year, on=settlement_date
    )
    accounts = await _company_accounts(db, company)
    liab_acct = await _ensure_liability_account(db, company, accounts, card.liability_account)

    target_bank_no = (bank_account_number or "").strip() or payment_method.account_number
    if not target_bank_no:
        target_bank_no = BANK_ACCOUNT
    bank_acct = accounts.get(target_bank_no)
    if bank_acct is None:
        raise AccountNotFoundError(f"kontoplanen har ingen bankkonto {target_bank_no}")
    if not bank_acct.is_active:
        raise InactiveAccountError(f"bankkonto {target_bank_no} er deaktivert")
    if not kontoplan.counts_as_bank(bank_acct):
        raise InvalidCorporateCardError(
            f"konto {target_bank_no} er ikke merket som bank- eller kontantkonto"
        )

    desc = (description or "").strip()[:255] or (
        f"Kortoppgjør {card.card_name} (*{card.last_four}) {settlement_date.isoformat()}"
    )[:255]

    # Post card statement bank settlements in the cash/payment journal (not ``KORT``)
    # so they reconcile against bank statement lines and can be reversed through both
    # the general voucher register and :func:`reverse_settlement`.
    journal = await ledger_service._cash_journal(db, company)
    voucher = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=settlement_date.month,
        transaction_date=settlement_date,
        gl_posting_date=settlement_date,
        description=desc,
        voucher_type=CARD_SETTLEMENT_VOUCHER_TYPE,
        source_document_id=source_doc_id,
        created_by_user_id=user_id,
    )
    voucher.lines = [
        TransactionLine(
            record_id="1",
            account=liab_acct,
            description=desc,
            debit=pay_amount,
            credit=ZERO,
        ),
        TransactionLine(
            record_id="2",
            account=bank_acct,
            description=desc,
            debit=ZERO,
            credit=pay_amount,
        ),
    ]
    posting.post(voucher)
    db.add(voucher)
    await db.flush()
    await _write_explanation(
        db,
        company,
        voucher,
        f"Betaling av firmakortfaktura for {card.card_name} (*{card.last_four}, "
        f"{card.holder_name}): Debet {liab_acct.account_number} / Kredit "
        f"{bank_acct.account_number}, beløp {pay_amount:.2f} kr.",
    )

    balances = await _liability_balances(db, company, [liab_acct.account_number])
    _, remaining = balances.get(liab_acct.account_number, (liab_acct.description, ZERO))
    return CardSettlementResult(
        card_id=card.id,
        voucher_id=voucher.id,
        voucher_no=voucher.transaction_id,
        journal=journal.journal_id,
        settlement_date=settlement_date,
        amount=pay_amount,
        liability_account=liab_acct.account_number,
        bank_account=bank_acct.account_number,
        remaining_liability_balance=remaining,
    )


async def reverse_settlement(
    db: AsyncSession,
    *,
    company: Company,
    voucher_id: int,
    explanation: str,
    card_id: int | None = None,
    user_id: int | None = None,
) -> CardSettlementResult:
    """Reverse a posted corporate card settlement voucher (legacy ``KORT`` or cash journal)."""
    reason = explanation.strip()
    if len(reason) < MIN_EXPLANATION:
        raise InvalidCorporateCardError(
            f"begrunnelsen for reversering må være minst {MIN_EXPLANATION} tegn "
            "(bokføringsforskriften § 5-12)"
        )
    if len(reason) > MAX_EXPLANATION:
        raise InvalidCorporateCardError(f"begrunnelsen kan være høyst {MAX_EXPLANATION} tegn")

    original = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_id)
    if (
        original.voucher_type != CARD_SETTLEMENT_VOUCHER_TYPE
        or original.reverses_transaction_pk is not None
        or original.posted_at is None
    ):
        raise CardTransactionStateError(
            "bilaget er ikke et bokført firmakortoppgjør og kan ikke reverseres her"
        )

    parsed_card_id = card_id
    src_id = original.source_document_id or ""
    if src_id.startswith("KORT-OPPGJOR-"):
        parts = src_id.split("-")
        if len(parts) >= 3 and parts[2].isdigit():
            src_card_id = int(parts[2])
            if card_id is not None and src_card_id != card_id:
                raise CardTransactionStateError("bilaget tilhører ikke dette firmakortet")
            parsed_card_id = src_card_id

    if parsed_card_id is not None:
        card = await get_card_row(db, company=company, card_id=parsed_card_id, for_update=True)
        liab_acct_no = card.liability_account
        resolved_card_id = card.id
    else:
        liab_line = next((ln for ln in original.lines if ln.debit > ZERO), None)
        liab_acct_no = liab_line.account.account_number if liab_line is not None else "2385"
        resolved_card_id = 0

    already_reversed = await db.scalar(
        select(Transaction.id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.reverses_transaction_pk == original.id,
            Transaction.posted_at.is_not(None),
        )
        .limit(1)
    )
    if already_reversed is not None:
        raise CardTransactionStateError("kortoppgjøret er allerede reversert")

    await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )

    reversal_no = await ledger_service._next_voucher_number(
        db, original.journal_id, original.financial_year
    )
    reversal = posting.build_reversal(
        original,
        transaction_id=reversal_no,
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=original.financial_year,
        description=f"Reversering av {original.transaction_id}: {reason[:180]}"[:255],
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = user_id
    posting.post(reversal)
    db.add(reversal)
    await db.flush()
    await _write_explanation(db, company, reversal, reason)

    journal_code = (
        await db.scalar(
            select(Journal.journal_id).where(
                Journal.id == original.journal_id, Journal.company_id == company.id
            )
        )
        or KORT_JOURNAL_ID
    )
    bank_line = next((ln for ln in original.lines if ln.credit > ZERO), None)
    bank_acct_no = bank_line.account.account_number if bank_line is not None else BANK_ACCOUNT
    amount = (bank_line.credit if bank_line is not None else ZERO).quantize(ORE)

    balances = await _liability_balances(db, company, [liab_acct_no])
    _, remaining = balances.get(liab_acct_no, ("", ZERO))
    return CardSettlementResult(
        card_id=resolved_card_id,
        voucher_id=reversal.id,
        voucher_no=reversal.transaction_id,
        journal=journal_code,
        settlement_date=original.transaction_date,
        amount=amount,
        liability_account=liab_acct_no,
        bank_account=bank_acct_no,
        remaining_liability_balance=remaining,
    )
