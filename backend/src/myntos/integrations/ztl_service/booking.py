"""1-click ledger booking and bank-line auto-linking for completed PSD2 payments."""

from __future__ import annotations

import re
from datetime import (
    date,
    timedelta,
)
from decimal import (
    ROUND_HALF_UP,
    Decimal,
    InvalidOperation,
)

from sqlalchemy import (
    exists,
    func,
    not_,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import (
    aliased,
    selectinload,
)

from myntos.domain.bank import service as bank_service
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingNotFoundError,
)
from myntos.domain.bank.models import BankLineTransferPair, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankPaymentInstruction,
    BankPaymentKind,
    BankVoucherSplitLine,
    PaymentBatchItem,
)
from myntos.domain.bank.service._booking_guards import expected_psd2_nok_band, parse_fx_rate
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.ledger import (
    cashflow,
    period_locks,
)
from myntos.domain.ledger import (
    service as ledger_service,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    SALARY_PAYABLE_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
    WITHHOLDING_TAX_ACCOUNT,
)
from myntos.domain.ledger.errors import PeriodLockedError
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import (
    ORE,
    ZERO,
)
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import PayrollRun
from myntos.domain.mva import payments as mva_payments
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import Termin, UnknownPeriodError, parse_period_type

from ._common import (
    BookPsd2PaymentResult,
)
from ._common import (
    pkg_utc_now as utc_now,
)

# --- 1-Click Booking of Completed PSD2 Payments --------------------------------


def normalize_source_account_key(raw: str | None) -> str:
    """Normalize a BBAN or Norwegian IBAN to digits/uppercase for account lookup."""
    if not raw:
        return ""
    cleaned = re.sub(r"[\s.-]+", "", raw.strip().upper())
    if len(cleaned) == 15 and cleaned.startswith("NO") and cleaned[2:].isdigit():
        return cleaned[4:]
    return cleaned


def _resolve_bank_nok_amount(instruction: BankPaymentInstruction) -> Decimal:
    """Resolve the settled NOK amount debited from the bank for a PSD2 instruction."""
    if instruction.currency.upper() == "NOK":
        return instruction.amount.quantize(ORE)
    cost_ccy = (instruction.cost_currency or instruction.source_currency or "NOK").upper()
    if instruction.cost_amount is not None and instruction.cost_amount > ZERO and cost_ccy == "NOK":
        return instruction.cost_amount.quantize(ORE)
    parsed_rate = parse_fx_rate(instruction.exchange_rate)
    if parsed_rate is not None:
        try:
            product = instruction.amount * parsed_rate
            if product.is_finite() and abs(product.adjusted()) <= 12:
                return product.quantize(ORE, rounding=ROUND_HALF_UP)
        except InvalidOperation:
            pass
    raise InvalidOpenBankingRequestError(
        "Utenlandsbetalingen mangler belastet NOK-beløp eller valutakurs fra banken. "
        "Bokfør betalingen fra Bankavstemming når transaksjonen er synkronisert."
    )


async def _resolve_instruction_bank_gl_account(
    db: AsyncSession,
    *,
    company: Company,
    instruction: BankPaymentInstruction,
) -> str:
    """Resolve the company GL account for a PSD2 payment instruction (fallback 1920)."""
    if instruction.connected_account_id is not None:
        conn = await db.scalar(
            select(BankConnectedAccount)
            .where(
                BankConnectedAccount.id == instruction.connected_account_id,
                BankConnectedAccount.company_id == company.id,
            )
            .options(selectinload(BankConnectedAccount.company_bank_account))
        )
        if conn is not None and conn.company_bank_account is not None:
            return conn.company_bank_account.effective_ledger_account

    norm_source = normalize_source_account_key(instruction.source_account)
    if norm_source:
        company_accounts = list(
            await db.scalars(
                select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id)
            )
        )
        for acct in company_accounts:
            if normalize_source_account_key(acct.account) == norm_source:
                return acct.effective_ledger_account
    return BANK_ACCOUNT


def _credit_on_bank_account(tx: Transaction, bank_gl_account: str, fallback: Decimal) -> Decimal:
    """Return the exact credit posted to ``bank_gl_account`` on ``tx``."""
    for line in tx.lines:
        if line.account.account_number == bank_gl_account and (line.credit or ZERO) > ZERO:
            return line.credit.quantize(ORE)
    return fallback.quantize(ORE)


async def _try_auto_link_psd2_bank_line(
    db: AsyncSession,
    *,
    company: Company,
    instruction: BankPaymentInstruction,
    tx: Transaction,
    booked_bank_nok: Decimal,
    user_id: int | None,
    locked_lines: list[BankStatementLine] | None = None,
) -> int | None:
    """Atomically reconcile an unmatched synced bank line matching ``EndToEndId`` + NOK amount.

    When ``locked_lines`` is supplied (already locked ``FOR UPDATE`` in ascending ID order
    before ``BankPaymentInstruction`` and ``Journal``), no new ``BankStatementLine`` lock is
    acquired after posting the voucher, preserving canonical lock order.
    """
    norm_e2e = bank_service.normalize_end_to_end_id(instruction.end_to_end_id)
    if norm_e2e is None:
        return None
    line: BankStatementLine | None = None
    if locked_lines is not None:
        for candidate in reversed(locked_lines):
            if not candidate.is_matched and candidate.amount == booked_bank_nok:
                line = candidate
                break
    else:
        line = await db.scalar(
            select(BankStatementLine)
            .where(
                BankStatementLine.company_id == company.id,
                func.upper(func.trim(BankStatementLine.end_to_end_id)) == norm_e2e,
                BankStatementLine.direction == CashFlowDirection.UT,
                BankStatementLine.amount == booked_bank_nok,
                ~bank_service.is_line_matched_clause(),
            )
            .options(selectinload(BankStatementLine.voucher_matches))
            .order_by(BankStatementLine.id.desc())
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    if line is None or line.is_matched:
        return None

    # Obey period locks and closed financial years on the bank line's booking date.
    try:
        await period_locks.require_period_open(db, company=company, on=line.booking_date)
    except PeriodLockedError:
        return None
    fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == line.booking_date.year,
        )
    )
    if fy is not None and fy.closed_at is not None:
        return None

    line.transaction_pk = tx.id
    line.match_kind = bank_service.MATCH_CREATED
    line.matched_at = utc_now()
    line.matched_by_user_id = user_id
    return line.id


async def _find_matched_e2e_voucher(
    db: AsyncSession,
    *,
    company: Company,
    norm_e2e: str | None,
    expected_nok: Decimal | None = None,
    expected_nok_band: tuple[Decimal, Decimal] | None = None,
) -> Transaction | None:
    """Return a standing voucher already matched to a bank line with ``norm_e2e``."""
    if norm_e2e is None:
        return None
    query = select(BankStatementLine).where(
        BankStatementLine.company_id == company.id,
        func.upper(func.trim(BankStatementLine.end_to_end_id)) == norm_e2e,
        BankStatementLine.direction == CashFlowDirection.UT,
        bank_service.is_line_matched_clause(),
    )
    band = (
        expected_nok_band
        if expected_nok_band is not None
        else ((expected_nok, expected_nok) if expected_nok is not None else None)
    )
    if band is not None:
        low, high = band
        query = query.where(
            BankStatementLine.amount >= low,
            BankStatementLine.amount <= high,
        )
    lines = list(
        await db.scalars(
            query.options(selectinload(BankStatementLine.voucher_matches)).order_by(
                BankStatementLine.id.desc()
            )
        )
    )
    candidate_ids: list[int] = []
    line_ids = [line.id for line in lines]
    for line in lines:
        if line.transaction_pk is not None:
            candidate_ids.append(line.transaction_pk)
        for m in line.voucher_matches:
            candidate_ids.append(m.transaction_pk)
    if line_ids:
        split_tx_ids = await db.scalars(
            select(BankVoucherSplitLine.transaction_pk).where(
                BankVoucherSplitLine.company_id == company.id,
                BankVoucherSplitLine.bank_line_id.in_(line_ids),
            )
        )
        candidate_ids.extend(int(tx_pk) for tx_pk in split_tx_ids)
        transfer_tx_ids = await db.scalars(
            select(BankLineTransferPair.transaction_pk).where(
                BankLineTransferPair.company_id == company.id,
                BankLineTransferPair.transaction_pk.is_not(None),
                or_(
                    BankLineTransferPair.from_line_id.in_(line_ids),
                    BankLineTransferPair.to_line_id.in_(line_ids),
                ),
            )
        )
        candidate_ids.extend(int(tx_pk) for tx_pk in transfer_tx_ids if tx_pk is not None)
    if not candidate_ids:
        return None

    rev = aliased(Transaction)
    found: Transaction | None = await db.scalar(
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.id.in_(candidate_ids),
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            not_(
                exists(
                    select(rev.id)
                    .join(Journal, Journal.id == rev.journal_id)
                    .where(
                        Journal.company_id == company.id,
                        rev.reverses_transaction_pk == Transaction.id,
                        rev.posted_at.is_not(None),
                    )
                )
            ),
        )
        .order_by(Transaction.id.desc())
        .limit(1)
    )
    return found


async def _find_standing_obligation_payment(
    db: AsyncSession,
    *,
    company: Company,
    debit_account_number: str,
    bank_gl: str,
    around_date: date,
    amount: Decimal | None = None,
    window_days: int = 30,
    exclude_instruction_id: int | None = None,
    exclude_transaction_pks: set[int] | None = None,
    min_date: date | None = None,
) -> Transaction | None:
    """Find an unlinked standing posted voucher debiting ``debit_account_number`` from a bank GL.

    Always ignores vouchers already claimed by another ``BankPaymentInstruction``
    (``settled_transaction_pk``) or listed in ``exclude_transaction_pks`` (e.g.
    vouchers already attributed to an earlier VAT term) so consecutive monthly
    salary, withholding tax, or VAT payments with identical amounts are never
    blocked by a prior period's booking.
    """
    rev = aliased(Transaction)
    rev_journal = aliased(Journal)
    other_instr = aliased(BankPaymentInstruction)
    debit_line = aliased(TransactionLine)
    debit_acct = aliased(Account)
    credit_line = aliased(TransactionLine)
    credit_acct = aliased(Account)

    lower_date = around_date - timedelta(days=window_days)
    if min_date is not None and min_date > lower_date:
        lower_date = min_date

    debit_conds = [
        debit_line.transaction_pk == Transaction.id,
        debit_acct.id == debit_line.account_id,
        debit_acct.company_id == company.id,
        debit_acct.account_number == debit_account_number,
        debit_line.debit > ZERO,
    ]
    if amount is not None:
        debit_conds.append(debit_line.debit == amount.quantize(ORE))

    other_instr_conds = [
        other_instr.company_id == company.id,
        other_instr.settled_transaction_pk == Transaction.id,
    ]
    if exclude_instruction_id is not None:
        other_instr_conds.append(other_instr.id != exclude_instruction_id)

    where_clauses = [
        Journal.company_id == company.id,
        Transaction.posted_at.is_not(None),
        Transaction.reverses_transaction_pk.is_(None),
        Transaction.transaction_date >= lower_date,
        Transaction.transaction_date <= around_date + timedelta(days=window_days),
        not_(
            exists(
                select(rev.id)
                .join(rev_journal, rev_journal.id == rev.journal_id)
                .where(
                    rev_journal.company_id == company.id,
                    rev.reverses_transaction_pk == Transaction.id,
                    rev.posted_at.is_not(None),
                )
            )
        ),
        not_(exists(select(other_instr.id).where(*other_instr_conds))),
        exists(
            select(debit_line.id)
            .join(debit_acct, debit_acct.id == debit_line.account_id)
            .where(*debit_conds)
        ),
        exists(
            select(credit_line.id)
            .join(credit_acct, credit_acct.id == credit_line.account_id)
            .where(
                credit_line.transaction_pk == Transaction.id,
                credit_acct.company_id == company.id,
                credit_line.credit > ZERO,
                or_(
                    credit_acct.account_number == bank_gl,
                    credit_acct.account_number == BANK_ACCOUNT,
                    credit_acct.is_bank_account.is_(True),
                ),
            )
        ),
    ]
    if exclude_transaction_pks:
        where_clauses.append(Transaction.id.notin_(sorted(exclude_transaction_pks)))

    existing_tx: Transaction | None = await db.scalar(
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(*where_clauses)
        .order_by(Transaction.transaction_date.desc(), Transaction.id.desc())
        .limit(1)
    )
    return existing_tx


async def book_completed_payment_instruction(
    db: AsyncSession,
    *,
    company: Company,
    instruction_id: int,
    paid_on: date | None = None,
    cashflow_type_code: str | None = None,
    note: str | None = None,
    user_id: int | None = None,
) -> BookPsd2PaymentResult:
    """Book a completed live PSD2 payment instruction into the general ledger in 1 click.

    Always an explicit user/API action (never auto-posted during AIS sync). Posts an
    immutable double-entry voucher obeying period locks and closed years, links any
    matching synced ``BankStatementLine`` atomically by ``end_to_end_id`` + NOK amount,
    and records ``settled_transaction_pk`` on the instruction to prevent double booking.
    """
    # Enforce canonical BankStatementLine -> BankPaymentInstruction -> SupplierInvoice ->
    # FinancialYear -> Journal lock order so concurrent bank-line booking/reconciliation
    # cannot deadlock AB-BA against PSD2 payment booking.
    pre_row = (
        await db.execute(
            select(BankPaymentInstruction.id, BankPaymentInstruction.end_to_end_id).where(
                BankPaymentInstruction.id == instruction_id,
                BankPaymentInstruction.company_id == company.id,
            )
        )
    ).first()
    if pre_row is None:
        raise OpenBankingNotFoundError("Fant ikke PSD2-betalingen for dette selskapet.")

    pre_norm_e2e = bank_service.normalize_end_to_end_id(pre_row.end_to_end_id)
    locked_e2e_lines: list[BankStatementLine] = []
    if pre_norm_e2e is not None:
        locked_e2e_lines = list(
            await db.scalars(
                select(BankStatementLine)
                .where(
                    BankStatementLine.company_id == company.id,
                    func.upper(func.trim(BankStatementLine.end_to_end_id)) == pre_norm_e2e,
                    BankStatementLine.direction == CashFlowDirection.UT,
                )
                .options(selectinload(BankStatementLine.voucher_matches))
                .order_by(BankStatementLine.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )

    instruction = await db.scalar(
        select(BankPaymentInstruction)
        .where(
            BankPaymentInstruction.id == instruction_id,
            BankPaymentInstruction.company_id == company.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if instruction is None:
        raise OpenBankingNotFoundError("Fant ikke PSD2-betalingen for dette selskapet.")
    if instruction.settled_transaction_pk is not None:
        rev_tx = aliased(Transaction)
        rev_journal = aliased(Journal)
        was_reversed = (
            await db.scalar(
                select(rev_tx.id)
                .join(rev_journal, rev_journal.id == rev_tx.journal_id)
                .where(
                    rev_journal.company_id == company.id,
                    rev_tx.reverses_transaction_pk == instruction.settled_transaction_pk,
                    rev_tx.posted_at.is_not(None),
                )
                .limit(1)
            )
            is not None
        )
        if not was_reversed:
            raise OpenBankingConflictError("PSD2-betalingen er allerede bokført i regnskapet.")
    if instruction.status == "PartiallyFailed":
        raise OpenBankingConflictError(
            "Lønnsutbetalingen er delvis avvist av banken og kan ikke bokføres samlet. "
            "Bokfør de faktisk gjennomførte utbetalingene via Bankavstemming."
        )
    if instruction.status != "Completed":
        raise OpenBankingConflictError(
            "Kun fullførte PSD2-betalinger kan bokføres. "
            f"Nåværende status er «{instruction.status}»."
        )

    batch_item: PaymentBatchItem | None = None
    if instruction.payment_batch_item_id is not None:
        batch_item = await db.scalar(
            select(PaymentBatchItem).where(
                PaymentBatchItem.id == instruction.payment_batch_item_id,
                PaymentBatchItem.company_id == company.id,
            )
        )

    supplier_invoice_id = instruction.supplier_invoice_id or (
        batch_item.supplier_invoice_id if batch_item is not None else None
    )
    mva_filing_id = instruction.mva_filing_id
    payroll_run_id = instruction.payroll_run_id or (
        batch_item.payroll_run_id if batch_item is not None else None
    )
    batch_item_kind = batch_item.item_kind if batch_item is not None else None

    bank_gl = await _resolve_instruction_bank_gl_account(
        db, company=company, instruction=instruction
    )

    norm_e2e = bank_service.normalize_end_to_end_id(instruction.end_to_end_id)
    expected_band = expected_psd2_nok_band(instruction)
    already_matched_tx = await _find_matched_e2e_voucher(
        db, company=company, norm_e2e=norm_e2e, expected_nok_band=expected_band
    )
    if already_matched_tx is not None:
        raise OpenBankingConflictError(
            "Betalingen er allerede bokført fra banklinjen "
            f"(bilag {already_matched_tx.transaction_id})."
        )
    matched_line_date: date | None = None
    if paid_on is None and norm_e2e is not None:
        if norm_e2e == pre_norm_e2e and locked_e2e_lines:
            for candidate_line in reversed(locked_e2e_lines):
                if not candidate_line.is_matched and (
                    expected_band is None
                    or (expected_band[0] <= candidate_line.amount <= expected_band[1])
                ):
                    matched_line_date = candidate_line.booking_date
                    break
        else:
            date_query = select(BankStatementLine.booking_date).where(
                BankStatementLine.company_id == company.id,
                func.upper(func.trim(BankStatementLine.end_to_end_id)) == norm_e2e,
                BankStatementLine.direction == CashFlowDirection.UT,
                ~bank_service.is_line_matched_clause(),
            )
            if expected_band is not None:
                date_query = date_query.where(
                    BankStatementLine.amount >= expected_band[0],
                    BankStatementLine.amount <= expected_band[1],
                )
            matched_line_date = await db.scalar(
                date_query.order_by(BankStatementLine.id.desc()).limit(1)
            )
    booked_on = (
        paid_on
        or matched_line_date
        or min(instruction.due_date, faktura_payments.today_in_norway())
    )
    custom_note = note.strip() if note and note.strip() else None

    if supplier_invoice_id is not None:
        invoice = await leverandor_service.get_supplier_invoice(
            db, company=company, supplier_invoice_id=supplier_invoice_id
        )
        nok_paid_amount: Decimal | None = None
        payment_exchange_rate: Decimal | None = None
        if invoice.currency != "NOK":
            cost_ccy = (instruction.cost_currency or instruction.source_currency or "NOK").upper()
            if (
                instruction.cost_amount is not None
                and instruction.cost_amount > ZERO
                and cost_ccy == "NOK"
            ):
                nok_paid_amount = instruction.cost_amount.quantize(ORE)
            else:
                parsed_rate = parse_fx_rate(instruction.exchange_rate)
                if parsed_rate is None:
                    raise InvalidOpenBankingRequestError(
                        "Utenlandsbetalingen mangler belastet NOK-beløp eller valutakurs fra "
                        "banken. Registrer betalingen manuelt på leverandørfakturaen."
                    )
                try:
                    payment_exchange_rate = parsed_rate.quantize(
                        Decimal("0.000001"), rounding=ROUND_HALF_UP
                    )
                except InvalidOperation as error:
                    raise InvalidOpenBankingRequestError(
                        "Utenlandsbetalingen mangler belastet NOK-beløp eller valutakurs fra "
                        "banken. Registrer betalingen manuelt på leverandørfakturaen."
                    ) from error
        _, tx, _ = await leverandor_service.register_payment(
            db,
            company=company,
            supplier_invoice_id=supplier_invoice_id,
            paid_on=booked_on,
            amount=instruction.amount.quantize(ORE),
            payment_method=PaymentMethod.BANK,
            payment_account_number=bank_gl,
            nok_paid_amount=nok_paid_amount,
            payment_exchange_rate=payment_exchange_rate,
            created_by_user_id=user_id,
        )
        booked_bank_nok = _credit_on_bank_account(
            tx, bank_gl, nok_paid_amount or instruction.amount.quantize(ORE)
        )
    elif mva_filing_id is not None or batch_item_kind == "mva":
        bank_nok_amount = _resolve_bank_nok_amount(instruction)
        filing: MvaFiling | None = None
        mva_min_date: date | None = None
        other_mva_vouchers: set[int] = set()
        trackable_mva_statuses = [s.value for s in FilingStatus if s.is_filed] + [
            FilingStatus.ANNET_PROGRAM.value
        ]
        all_filed_mva = list(
            await db.scalars(
                select(MvaFiling)
                .where(
                    MvaFiling.company_id == company.id,
                    MvaFiling.status.in_(trackable_mva_statuses),
                )
                .order_by(MvaFiling.id)
            )
        )
        if mva_filing_id is not None:
            filing = await db.scalar(
                select(MvaFiling).where(
                    MvaFiling.id == mva_filing_id,
                    MvaFiling.company_id == company.id,
                )
            )
            if filing is not None:
                try:
                    mva_min_date = Termin(
                        parse_period_type(filing.period_type), filing.year, filing.period_index
                    ).end + timedelta(days=1)
                except UnknownPeriodError:
                    mva_min_date = None
                if all(f.id != filing.id for f in all_filed_mva):
                    all_filed_mva.append(filing)
        all_mva_settled: dict[int, mva_payments.Settlement] = {}
        if all_filed_mva:
            try:
                all_mva_settled = await mva_payments.payments(db, company, all_filed_mva)
            except UnknownPeriodError:
                all_mva_settled = {}
        for fid, settled in all_mva_settled.items():
            if settled.paid_by is not None and fid != mva_filing_id:
                other_mva_vouchers.add(settled.paid_by.voucher_pk)
        if filing is not None:
            mva_settled = all_mva_settled.get(filing.id)
            if mva_settled is not None and mva_settled.paid_by is not None:
                raise OpenBankingConflictError(
                    f"Mva-betalingen på {bank_nok_amount:.2f} kr er allerede bokført "
                    f"(bilag {mva_settled.paid_by.voucher_no}, "
                    f"{mva_settled.paid_by.date.isoformat()}). "
                    "Kontroller Bankavstemming eller bilaget før du bokfører på nytt."
                )
            already_booked_same_filing = await db.scalar(
                select(BankPaymentInstruction).where(
                    BankPaymentInstruction.company_id == company.id,
                    BankPaymentInstruction.mva_filing_id == filing.id,
                    BankPaymentInstruction.id != instruction.id,
                    BankPaymentInstruction.settled_transaction_pk.is_not(None),
                )
            )
            if already_booked_same_filing is not None:
                raise OpenBankingConflictError(
                    f"Mva-betalingen på {bank_nok_amount:.2f} kr for denne terminen er "
                    "allerede bokført via en annen bankbetaling. "
                    "Kontroller Bankavstemming eller bilaget før du bokfører på nytt."
                )
        existing_mva_tx = await _find_standing_obligation_payment(
            db,
            company=company,
            debit_account_number=VAT_SETTLEMENT_ACCOUNT,
            bank_gl=bank_gl,
            around_date=booked_on,
            amount=bank_nok_amount,
            exclude_instruction_id=instruction.id,
            exclude_transaction_pks=other_mva_vouchers or None,
            min_date=mva_min_date,
        )
        if existing_mva_tx is not None:
            raise OpenBankingConflictError(
                f"Mva-betalingen på {bank_nok_amount:.2f} kr er allerede bokført "
                f"(bilag {existing_mva_tx.transaction_id}, "
                f"{existing_mva_tx.transaction_date.isoformat()}). "
                "Kontroller Bankavstemming eller bilaget før du bokfører på nytt."
            )
        if custom_note is not None:
            desc = custom_note
        elif filing is not None:
            desc = f"Mva-oppgjør {filing.year} termin {filing.period_index}"
        else:
            desc = f"Mva-oppgjør (PSD2 {instruction.end_to_end_id})"
        tx = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="mva_oppgjor",
            occurred_on=booked_on,
            gross_amount=bank_nok_amount,
            description=desc[:255],
            payment_method=PaymentMethod.BANK,
            payment_account_number=bank_gl,
            created_by_user_id=user_id,
        )
        booked_bank_nok = _credit_on_bank_account(tx, bank_gl, bank_nok_amount)
    elif (
        payroll_run_id is not None
        or instruction.kind == BankPaymentKind.PAYROLL.value
        or batch_item_kind in {"nettolonn", "forskuddstrekk"}
    ):
        bank_nok_amount = _resolve_bank_nok_amount(instruction)
        is_forskuddstrekk = (
            batch_item_kind == "forskuddstrekk"
            or (instruction.purpose_code or "").strip().upper() == "TAXS"
        )
        obligation_acct = WITHHOLDING_TAX_ACCOUNT if is_forskuddstrekk else SALARY_PAYABLE_ACCOUNT
        obligation_label = "Forskuddstrekk" if is_forskuddstrekk else "Lønnsutbetaling"
        run_row: PayrollRun | None = None
        if payroll_run_id is not None:
            run_row = await db.scalar(
                select(PayrollRun).where(
                    PayrollRun.id == payroll_run_id,
                    PayrollRun.company_id == company.id,
                )
            )
        run_period = run_row.period if run_row is not None else None
        if payroll_run_id is not None:
            run_min_date = (
                min(date(run_row.year, run_row.month, 1), run_row.payday)
                if run_row is not None
                else None
            )
            run_status = (
                await lonn_service.payment_status_by_run(db, company, [payroll_run_id])
            ).get(payroll_run_id)
            item_status = (
                (run_status.forskuddstrekk if is_forskuddstrekk else run_status.net_salary)
                if run_status is not None
                else None
            )
            # Only block when THIS payroll run is already paid or has insufficient
            # remaining unpaid balance after an earlier booking for this run; never
            # because a previous month's payroll run had the same net amount.
            if item_status is not None and item_status.status == "paid":
                raise OpenBankingConflictError(
                    f"{obligation_label} for denne lønnskjøringen er allerede bokført. "
                    "Kontroller Bankavstemming eller lønnsoversikten før du bokfører på nytt."
                )
            if (
                item_status is not None
                and item_status.status == "partial"
                and item_status.remaining_amount < bank_nok_amount
            ):
                raise OpenBankingConflictError(
                    f"{obligation_label} på {bank_nok_amount:.2f} kr overstiger gjenstående "
                    f"ubetalt beløp ({item_status.remaining_amount:.2f} kr) på denne "
                    "lønnskjøringen. Kontroller Bankavstemming før du bokfører på nytt."
                )
            if item_status is None:
                existing_payroll_tx = await _find_standing_obligation_payment(
                    db,
                    company=company,
                    debit_account_number=obligation_acct,
                    bank_gl=bank_gl,
                    around_date=booked_on,
                    amount=bank_nok_amount,
                    exclude_instruction_id=instruction.id,
                    min_date=run_min_date,
                )
                if existing_payroll_tx is not None:
                    raise OpenBankingConflictError(
                        f"{obligation_label} på {bank_nok_amount:.2f} kr er allerede bokført "
                        f"(bilag {existing_payroll_tx.transaction_id}, "
                        f"{existing_payroll_tx.transaction_date.isoformat()}). "
                        "Kontroller Bankavstemming eller bilaget før du bokfører på nytt."
                    )
        else:
            existing_payroll_tx = await _find_standing_obligation_payment(
                db,
                company=company,
                debit_account_number=obligation_acct,
                bank_gl=bank_gl,
                around_date=booked_on,
                amount=bank_nok_amount,
                window_days=14,
                exclude_instruction_id=instruction.id,
            )
            if existing_payroll_tx is not None:
                raise OpenBankingConflictError(
                    f"{obligation_label} på {bank_nok_amount:.2f} kr er allerede bokført "
                    f"(bilag {existing_payroll_tx.transaction_id}, "
                    f"{existing_payroll_tx.transaction_date.isoformat()}). "
                    "Kontroller Bankavstemming eller bilaget før du bokfører på nytt."
                )
        if is_forskuddstrekk:
            desc = (
                custom_note
                or (f"Forskuddstrekk lønn {run_period}" if run_period else None)
                or f"Forskuddstrekk ({instruction.creditor_name})"
            )
            tx = await ledger_service.record_cash_flow(
                db,
                company=company,
                type_code="forskuddstrekk",
                occurred_on=booked_on,
                gross_amount=bank_nok_amount,
                description=desc[:255],
                payment_method=PaymentMethod.BANK,
                payment_account_number=bank_gl,
                created_by_user_id=user_id,
            )
        else:
            desc = (
                custom_note
                or (f"Utbetalt nettolønn {run_period}" if run_period else None)
                or f"Utbetalt nettolønn ({instruction.creditor_name})"
            )
            tx = await ledger_service.record_liability_payout(
                db,
                company=company,
                debit_account_number=SALARY_PAYABLE_ACCOUNT,
                occurred_on=booked_on,
                amount=bank_nok_amount,
                description=desc[:255],
                voucher_type="lonnsutbetaling",
                payment_account_number=bank_gl,
                created_by_user_id=user_id,
            )
        booked_bank_nok = _credit_on_bank_account(tx, bank_gl, bank_nok_amount)
    elif cashflow_type_code and cashflow_type_code.strip():
        entry_type = cashflow.get_type(cashflow_type_code.strip())
        if entry_type.direction is not CashFlowDirection.UT:
            raise InvalidOpenBankingRequestError(
                "Valgt betalingstype må gjelde penger ut for en utgående PSD2-betaling."
            )
        bank_nok_amount = _resolve_bank_nok_amount(instruction)
        ref_part = instruction.message or instruction.kid or instruction.end_to_end_id
        desc = custom_note or f"{instruction.creditor_name} ({ref_part})"
        tx = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code=entry_type.code,
            occurred_on=booked_on,
            gross_amount=bank_nok_amount,
            description=desc[:255],
            payment_method=PaymentMethod.BANK,
            payment_account_number=bank_gl,
            created_by_user_id=user_id,
        )
        booked_bank_nok = _credit_on_bank_account(tx, bank_gl, bank_nok_amount)
    else:
        raise InvalidOpenBankingRequestError(
            "PSD2-betalingen er ikke koblet til en leverandørfaktura, mva-melding eller "
            "lønnskjøring. Velg en betalingstype (cashflow_type_code) eller bokfør "
            "betalingen fra Bankavstemming."
        )

    linked_line_id = await _try_auto_link_psd2_bank_line(
        db,
        company=company,
        instruction=instruction,
        tx=tx,
        booked_bank_nok=booked_bank_nok,
        user_id=user_id,
        locked_lines=locked_e2e_lines if norm_e2e == pre_norm_e2e else [],
    )
    instruction.settled_transaction_pk = tx.id
    instruction.updated_at = utc_now()
    await db.flush()
    return BookPsd2PaymentResult(
        instruction=instruction,
        voucher_id=tx.id,
        voucher_no=tx.transaction_id,
        booked_on=booked_on,
        linked_bank_line_id=linked_line_id,
    )
