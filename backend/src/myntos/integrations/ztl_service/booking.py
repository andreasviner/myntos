"""1-click ledger booking and bank-line auto-linking for completed PSD2 payments."""

from __future__ import annotations

import re
from datetime import date
from decimal import (
    ROUND_HALF_UP,
    Decimal,
    InvalidOperation,
)

from sqlalchemy import (
    func,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.bank import service as bank_service
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingNotFoundError,
)
from myntos.domain.bank.models import BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankPaymentInstruction,
    BankPaymentKind,
    PaymentBatchItem,
)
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
)
from myntos.domain.ledger.errors import PeriodLockedError
from myntos.domain.ledger.models import (
    Company,
    CompanyBankAccount,
    FinancialYear,
    Transaction,
)
from myntos.domain.ledger.posting import (
    ORE,
    ZERO,
)
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.lonn.models import PayrollRun
from myntos.domain.mva.models import MvaFiling

from ._common import (
    BookPsd2PaymentResult,
)
from ._common import (
    pkg_utc_now as utc_now,
)

# --- 1-Click Booking of Completed PSD2 Payments --------------------------------


def _normalize_source_account_key(raw: str | None) -> str:
    """Normalize a BBAN or Norwegian IBAN to digits/uppercase for account lookup."""
    if not raw:
        return ""
    cleaned = re.sub(r"[\s.-]+", "", raw.strip().upper())
    if len(cleaned) == 15 and cleaned.startswith("NO") and cleaned[2:].isdigit():
        return cleaned[4:]
    return cleaned


def _parse_exchange_rate_decimal(raw: str | None) -> Decimal | None:
    if not raw:
        return None
    cleaned = raw.strip().replace(",", ".")
    if not cleaned:
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    return value if value > ZERO else None


def _resolve_bank_nok_amount(instruction: BankPaymentInstruction) -> Decimal:
    """Resolve the settled NOK amount debited from the bank for a PSD2 instruction."""
    if instruction.currency.upper() == "NOK":
        return instruction.amount.quantize(ORE)
    cost_ccy = (instruction.cost_currency or instruction.source_currency or "NOK").upper()
    if instruction.cost_amount is not None and cost_ccy == "NOK":
        return instruction.cost_amount.quantize(ORE)
    parsed_rate = _parse_exchange_rate_decimal(instruction.exchange_rate)
    if parsed_rate is not None:
        return (instruction.amount * parsed_rate).quantize(ORE, rounding=ROUND_HALF_UP)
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

    norm_source = _normalize_source_account_key(instruction.source_account)
    if norm_source:
        company_accounts = list(
            await db.scalars(
                select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id)
            )
        )
        for acct in company_accounts:
            if _normalize_source_account_key(acct.account) == norm_source:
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
) -> int | None:
    """Atomically reconcile an unmatched synced bank line matching ``EndToEndId`` + NOK amount."""
    norm_e2e = bank_service.normalize_end_to_end_id(instruction.end_to_end_id)
    if norm_e2e is None:
        return None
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
    instruction = await db.scalar(
        select(BankPaymentInstruction)
        .where(
            BankPaymentInstruction.id == instruction_id,
            BankPaymentInstruction.company_id == company.id,
        )
        .with_for_update()
    )
    if instruction is None:
        raise OpenBankingNotFoundError("Fant ikke PSD2-betalingen for dette selskapet.")
    if instruction.settled_transaction_pk is not None:
        raise OpenBankingConflictError("PSD2-betalingen er allerede bokført i regnskapet.")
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
    matched_line_date: date | None = None
    if paid_on is None and norm_e2e is not None:
        matched_line_date = await db.scalar(
            select(BankStatementLine.booking_date)
            .where(
                BankStatementLine.company_id == company.id,
                func.upper(func.trim(BankStatementLine.end_to_end_id)) == norm_e2e,
                BankStatementLine.direction == CashFlowDirection.UT,
            )
            .order_by(BankStatementLine.id.desc())
            .limit(1)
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
            if instruction.cost_amount is not None and cost_ccy == "NOK":
                nok_paid_amount = instruction.cost_amount.quantize(ORE)
            else:
                parsed_rate = _parse_exchange_rate_decimal(instruction.exchange_rate)
                if parsed_rate is None:
                    raise InvalidOpenBankingRequestError(
                        "Utenlandsbetalingen mangler belastet NOK-beløp eller valutakurs fra "
                        "banken. Registrer betalingen manuelt på leverandørfakturaen."
                    )
                payment_exchange_rate = parsed_rate.quantize(
                    Decimal("0.000001"), rounding=ROUND_HALF_UP
                )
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
        if custom_note is not None:
            desc = custom_note
        elif mva_filing_id is not None:
            filing = await db.scalar(
                select(MvaFiling).where(
                    MvaFiling.id == mva_filing_id,
                    MvaFiling.company_id == company.id,
                )
            )
            if filing is not None:
                desc = f"Mva-oppgjør {filing.year} termin {filing.period_index}"
            else:
                desc = f"Mva-oppgjør (PSD2 {instruction.end_to_end_id})"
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
        run_period: str | None = None
        if payroll_run_id is not None:
            run_period = await db.scalar(
                select(PayrollRun.period).where(
                    PayrollRun.id == payroll_run_id,
                    PayrollRun.company_id == company.id,
                )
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
