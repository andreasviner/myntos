"""Pre-send validation and durable reservation helpers for live ZTL PSD2 payments.

Separates DB row locking from external ZTL HTTP calls:
1. :func:`validate_payment_lines` validates company ownership, approvals,
   duplicate guards, account formats, and FX timing read-only (no ``FOR UPDATE``).
2. :func:`reserve_payment_line` locks affected rows in canonical order
   (``PaymentBatch -> SupplierInvoice -> MvaFiling -> PayrollRun``), re-verifies
   approvals and active duplicate guards, and commits a durable
   ``status="Initiating"`` :class:`BankPaymentInstruction` **before** calling ZTL.
   Because ``"Initiating"`` is an active status (not in
   ``INACTIVE_PAYMENT_STATUSES``), concurrent initiations block immediately while
   all DB row locks are released prior to external HTTP I/O.
3. :func:`finalize_payment_reservation_success`,
   :func:`cancel_payment_reservation`, :func:`mark_payment_reservation_failed`,
   and :func:`mark_payment_reservation_unknown` reconcile the reservation row
   after ZTL returns or fails.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.attestering import service as attestering_service
from myntos.domain.attestering.errors import ApprovalRequiredBeforePaymentError
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingNotFoundError,
)
from myntos.domain.bank.pain001_guards import batch_was_exported_as_pain001
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankPaymentInstruction,
    BankPaymentKind,
    OpenBankingProviderCode,
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchStatus,
    PaymentItemStatus,
)
from myntos.domain.bank.service import _cut
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.lonn.models import PayrollRun, PayrollRunStatus
from myntos.domain.mva.models import MvaFiling
from myntos.integrations.ztl import (
    ZtlBankConstraint,
    ZtlPaymentCreation,
    ZtlPayrollCreation,
)

from ._common import (
    PaymentLineInput,
    PayrollRecipientInput,
    PostIoVerify,
    _aggregate_payroll_status,
    _safe_quantize_amount,
    logger,
)
from ._common import pkg_utc_now as utc_now
from ._guards import (
    find_active_batch_item_payment as _find_active_batch_item_payment,
)
from ._guards import (
    find_active_mva_filing_payment as _find_active_mva_filing_payment,
)
from ._guards import (
    find_active_payroll_payment as _find_active_payroll_payment,
)
from ._guards import (
    find_active_supplier_invoice_payment as _find_active_supplier_invoice_payment,
)
from ._guards import (
    normalize_creditor_account_key as _normalize_creditor_account_key,
)
from ._guards import (
    raise_payroll_conflict as _raise_payroll_conflict,
)
from ._guards import (
    raise_supplier_invoice_conflict as _raise_supplier_invoice_conflict,
)
from ._payloads import _validate_line_basic
from .timing import evaluate_cross_border_timing


async def validate_payment_lines(
    db: AsyncSession,
    *,
    company: Company,
    consent: BankConsent,
    source_acct: BankConnectedAccount,
    constraints: ZtlBankConstraint | None,
    items: Sequence[PaymentLineInput],
    payment_batch_id: int | None,
    exclude_instruction_id: int | None,
    today: date,
    now: datetime | None,
) -> tuple[list[tuple[PaymentLineInput, bool, bool]], list[str]]:
    """Read-only upfront validation of all lines before any external ZTL HTTP call."""
    warnings: list[str] = []
    item_meta: list[tuple[PaymentLineInput, bool, bool]] = []

    supplier_inv_ids = sorted(
        {item.supplier_invoice_id for item in items if item.supplier_invoice_id is not None}
    )
    invoices_by_id: dict[int, SupplierInvoice] = {}
    if supplier_inv_ids:
        inv_rows = list(
            await db.scalars(
                select(SupplierInvoice)
                .where(
                    SupplierInvoice.company_id == company.id,
                    SupplierInvoice.id.in_(supplier_inv_ids),
                )
                .order_by(SupplierInvoice.id.asc())
            )
        )
        invoices_by_id = {row.id: row for row in inv_rows}

    mva_filing_ids = sorted(
        {item.mva_filing_id for item in items if item.mva_filing_id is not None}
    )
    owned_mva_ids: set[int] = set()
    if mva_filing_ids:
        owned_mva_ids = set(
            await db.scalars(
                select(MvaFiling.id)
                .where(
                    MvaFiling.company_id == company.id,
                    MvaFiling.id.in_(mva_filing_ids),
                )
                .order_by(MvaFiling.id.asc())
            )
        )

    payroll_run_ids = sorted(
        {item.payroll_run_id for item in items if item.payroll_run_id is not None}
    )
    payroll_runs_by_id: dict[int, PayrollRun] = {}
    if payroll_run_ids:
        pr_rows = list(
            await db.scalars(
                select(PayrollRun)
                .where(
                    PayrollRun.company_id == company.id,
                    PayrollRun.id.in_(payroll_run_ids),
                )
                .order_by(PayrollRun.id.asc())
            )
        )
        payroll_runs_by_id = {row.id: row for row in pr_rows}

    seen_supplier_invoice_ids: set[int] = set()
    seen_mva_filing_ids: set[int] = set()
    seen_payroll_tax_runs: set[int] = set()
    seen_payroll_salary_keys: set[tuple[int, str]] = set()
    for item in items:
        if item.supplier_invoice_id is not None:
            owned_inv = invoices_by_id.get(item.supplier_invoice_id)
            if owned_inv is None:
                raise OpenBankingNotFoundError(
                    "Fant ikke leverandørfakturaen som betalingen peker på."
                )
            if owned_inv.is_credit_note:
                raise InvalidOpenBankingRequestError(
                    f"Leverandørkreditnota {owned_inv.invoice_number} kan ikke betales som "
                    "utbetaling."
                )
            inv_currency = (owned_inv.currency or "NOK").strip().upper()
            item_currency = (item.currency or "NOK").strip().upper()
            if item_currency != inv_currency:
                raise InvalidOpenBankingRequestError(
                    f"Valutaen på betalingen ({item_currency}) samsvarer ikke med valutaen "
                    f"på leverandørfaktura {owned_inv.invoice_number} ({inv_currency})."
                )
            if item.supplier_invoice_id in seen_supplier_invoice_ids:
                raise OpenBankingConflictError(
                    f"Leverandørfaktura {owned_inv.invoice_number} er oppgitt flere ganger "
                    "i samme betalingsforespørsel."
                )
            seen_supplier_invoice_ids.add(item.supplier_invoice_id)
            try:
                await attestering_service.assert_supplier_invoice_approved_for_payment(
                    db,
                    company,
                    owned_inv,
                    payment_account=item.creditor_account,
                )
            except ApprovalRequiredBeforePaymentError as err:
                raise OpenBankingConflictError(str(err)) from err
            existing_payment = await _find_active_supplier_invoice_payment(
                db,
                company_id=company.id,
                supplier_invoice_id=owned_inv.id,
                exclude_instruction_id=exclude_instruction_id,
                exclude_batch_id=payment_batch_id,
                invoice_total=owned_inv.gross_amount,
                requested_amount=item.amount,
                invoice_currency=inv_currency,
            )
            if existing_payment is not None:
                _raise_supplier_invoice_conflict(
                    existing_payment, invoice_number=owned_inv.invoice_number
                )
        if item.mva_filing_id is not None:
            if item.mva_filing_id not in owned_mva_ids:
                raise OpenBankingNotFoundError("Fant ikke mva-meldingen som betalingen peker på.")
            if item.mva_filing_id in seen_mva_filing_ids:
                raise OpenBankingConflictError(
                    "Mva-meldingen er oppgitt flere ganger i samme betalingsforespørsel."
                )
            seen_mva_filing_ids.add(item.mva_filing_id)
            existing_mva_payment = await _find_active_mva_filing_payment(
                db,
                company_id=company.id,
                mva_filing_id=item.mva_filing_id,
                exclude_instruction_id=exclude_instruction_id,
            )
            if existing_mva_payment is not None:
                raise OpenBankingConflictError(
                    "Mva-meldingen har allerede en aktiv eller fullført bankbetaling "
                    f"(status: {existing_mva_payment.status}). "
                    "Avbryt eller bokfør den eksisterende betalingen før du oppretter en ny."
                )
        if item.payroll_run_id is not None:
            owned_pr = payroll_runs_by_id.get(item.payroll_run_id)
            if owned_pr is None:
                raise OpenBankingNotFoundError("Fant ikke lønnskjøringen som betalingen peker på.")
            if owned_pr.status != PayrollRunStatus.BOKFORT.value:
                raise OpenBankingConflictError(
                    "Lønnskjøringen må være bokført før utbetaling kan sendes til banken via PSD2."
                )
            norm_purpose = (item.purpose_code or "SALA").strip().upper()
            if norm_purpose == "TAXS":
                if item.payroll_run_id in seen_payroll_tax_runs:
                    raise OpenBankingConflictError(
                        "Forskuddstrekk for denne lønnskjøringen er oppgitt flere ganger "
                        "i samme betalingsforespørsel."
                    )
                seen_payroll_tax_runs.add(item.payroll_run_id)
                existing_tax_payment = await _find_active_payroll_payment(
                    db,
                    company_id=company.id,
                    payroll_run_id=item.payroll_run_id,
                    purpose_code="TAXS",
                    exclude_instruction_id=exclude_instruction_id,
                    exclude_batch_id=payment_batch_id,
                )
                if existing_tax_payment is not None:
                    _raise_payroll_conflict(existing_tax_payment, is_tax=True)
            else:
                norm_acct = _normalize_creditor_account_key(item.creditor_account)
                sal_key = (item.payroll_run_id, norm_acct)
                if norm_acct and sal_key in seen_payroll_salary_keys:
                    raise OpenBankingConflictError(
                        "Lønnsutbetaling til samme mottaker i denne lønnskjøringen er oppgitt "
                        "flere ganger i samme betalingsforespørsel."
                    )
                if norm_acct:
                    seen_payroll_salary_keys.add(sal_key)
                existing_salary_payment = await _find_active_payroll_payment(
                    db,
                    company_id=company.id,
                    payroll_run_id=item.payroll_run_id,
                    purpose_code=norm_purpose,
                    creditor_account=norm_acct or None,
                    exclude_instruction_id=exclude_instruction_id,
                    exclude_batch_id=payment_batch_id,
                )
                if existing_salary_payment is not None:
                    _raise_payroll_conflict(existing_salary_payment, is_tax=False)
        cross_border = _validate_line_basic(
            item,
            company=company,
            consent=consent,
            source_acct=source_acct,
            constraints=constraints,
            today=today,
        )
        is_forward = False
        if cross_border:
            is_forward, fx_notices = evaluate_cross_border_timing(item.due_date, now=now)
            for msg in fx_notices:
                if msg not in warnings:
                    warnings.append(msg)
        item_meta.append((item, cross_border, is_forward))

    return item_meta, warnings


async def reserve_payment_line(
    db: AsyncSession,
    *,
    company: Company,
    consent_id: int,
    source_acct: BankConnectedAccount,
    item: PaymentLineInput,
    cross_border: bool,
    is_forward: bool,
    e2e: str,
    basket_group_id: str | None,
    payment_batch_id: int | None,
    user_id: int | None,
    exclude_instruction_id: int | None,
    skip_existing_batch_items: bool,
    confirm_channel_switch: bool = False,
    balance_snapshot: tuple[Decimal | None, Decimal | None, str | None] | None = None,
    post_io_verify: PostIoVerify | None = None,
) -> BankPaymentInstruction | None:
    """Lock targets in canonical order, re-check guards, and commit an ``Initiating`` row.

    Canonical lock order:
    ``User -> Company -> PaymentBatch -> BankPaymentInstruction -> SupplierInvoice``
    ``-> MvaFiling -> PayrollRun``.
    Committing the ``Initiating`` row releases all DB row locks BEFORE external
    ZTL HTTP I/O while blocking concurrent duplicate payment initiations.
    Returns ``None`` when ``skip_existing_batch_items`` skips an already-sent batch line.
    """
    if post_io_verify is not None:
        await post_io_verify(True)
    if payment_batch_id is not None:
        locked_batch = await db.scalar(
            select(PaymentBatch)
            .where(PaymentBatch.id == payment_batch_id, PaymentBatch.company_id == company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked_batch is None:
            raise OpenBankingNotFoundError("Fant ikke betalingsbunten for dette selskapet.")
        if locked_batch.status == PaymentBatchStatus.UTKAST.value:
            raise OpenBankingConflictError(
                "Betalingsbunten må godkjennes i Myntos før den kan sendes direkte "
                "til banken via PSD2."
            )
        if locked_batch.status in {
            PaymentBatchStatus.AVVIST.value,
            PaymentBatchStatus.BETALT.value,
        }:
            raise OpenBankingConflictError(
                f"Betalingsbunten har status «{locked_batch.status}» og kan ikke sendes via PSD2."
            )
        if batch_was_exported_as_pain001(locked_batch) and not confirm_channel_switch:
            raise OpenBankingConflictError(
                "Betalingsbunten er allerede eksportert som pain.001-fil. Bekreft kanalbytte "
                "(confirm_channel_switch=true) hvis du likevel vil sende den via PSD2."
            )
    if exclude_instruction_id is not None:
        # Serialize FX replacement against concurrent BankID approval/webhooks
        # so an old instruction that moved to InProgress/Completed can never
        # spawn a second live payment.
        excluded_instr = await db.scalar(
            select(BankPaymentInstruction)
            .where(
                BankPaymentInstruction.id == exclude_instruction_id,
                BankPaymentInstruction.company_id == company.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if excluded_instr is None:
            raise OpenBankingNotFoundError("Fant ikke betalingsinstruksjonen for dette selskapet.")
        if excluded_instr.status not in {"Unsigned", "Failed", "Cancelled", "Rejected"}:
            raise OpenBankingConflictError(
                f"Betalingen har status «{excluded_instr.status}» og kan ikke hente ny valutakurs."
            )
    if item.payment_batch_item_id is not None:
        batch_item_stmt = select(PaymentBatchItem).where(
            PaymentBatchItem.id == item.payment_batch_item_id,
            PaymentBatchItem.company_id == company.id,
        )
        if payment_batch_id is None:
            batch_item_stmt = batch_item_stmt.with_for_update()
        batch_item = await db.scalar(batch_item_stmt.execution_options(populate_existing=True))
        if batch_item is None or (
            payment_batch_id is not None and batch_item.batch_id != payment_batch_id
        ):
            raise OpenBankingNotFoundError("Fant ikke betalingsbunten for dette selskapet.")
        if batch_item.status == PaymentItemStatus.BETALT.value:
            if skip_existing_batch_items:
                return None
            raise OpenBankingConflictError(
                "Betalingslinjen har allerede en aktiv eller ukjent PSD2-betaling "
                f"(status: {batch_item.status})."
            )
        existing_item = await _find_active_batch_item_payment(
            db,
            company_id=company.id,
            payment_batch_item_id=item.payment_batch_item_id,
            exclude_instruction_id=exclude_instruction_id,
        )
        if existing_item is not None:
            if skip_existing_batch_items:
                return None
            raise OpenBankingConflictError(
                "Betalingslinjen har allerede en aktiv eller ukjent PSD2-betaling "
                f"(status: {existing_item.status})."
            )
    if item.supplier_invoice_id is not None:
        owned_inv = await db.scalar(
            select(SupplierInvoice)
            .where(
                SupplierInvoice.id == item.supplier_invoice_id,
                SupplierInvoice.company_id == company.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if owned_inv is None:
            raise OpenBankingNotFoundError("Fant ikke leverandørfakturaen som betalingen peker på.")
        if owned_inv.is_credit_note:
            raise InvalidOpenBankingRequestError(
                f"Leverandørkreditnota {owned_inv.invoice_number} kan ikke betales som utbetaling."
            )
        inv_currency = (owned_inv.currency or "NOK").strip().upper()
        item_currency = (item.currency or "NOK").strip().upper()
        if item_currency != inv_currency:
            raise InvalidOpenBankingRequestError(
                f"Valutaen på betalingen ({item_currency}) samsvarer ikke med valutaen "
                f"på leverandørfaktura {owned_inv.invoice_number} ({inv_currency})."
            )
        try:
            await attestering_service.assert_supplier_invoice_approved_for_payment(
                db,
                company,
                owned_inv,
                payment_account=item.creditor_account,
            )
        except ApprovalRequiredBeforePaymentError as err:
            raise OpenBankingConflictError(str(err)) from err
        settlement = await leverandor_service.settlement_of(db, company=company, invoice=owned_inv)
        if settlement.reversed_by_voucher_id is not None:
            raise OpenBankingConflictError(
                f"Leverandørfaktura {owned_inv.invoice_number} er reversert og kan ikke betales."
            )
        if settlement.outstanding <= ZERO:
            raise OpenBankingConflictError(
                f"Leverandørfaktura {owned_inv.invoice_number} er allerede betalt."
            )
        unbooked_stmt = (
            select(BankPaymentInstruction.amount)
            .outerjoin(
                PaymentBatchItem,
                BankPaymentInstruction.payment_batch_item_id == PaymentBatchItem.id,
            )
            .where(
                BankPaymentInstruction.company_id == company.id,
                or_(
                    BankPaymentInstruction.supplier_invoice_id == owned_inv.id,
                    and_(
                        PaymentBatchItem.company_id == company.id,
                        PaymentBatchItem.supplier_invoice_id == owned_inv.id,
                    ),
                ),
                BankPaymentInstruction.status == "Completed",
                BankPaymentInstruction.settled_transaction_pk.is_(None),
                func.upper(BankPaymentInstruction.currency) == inv_currency,
            )
        )
        if exclude_instruction_id is not None:
            unbooked_stmt = unbooked_stmt.where(BankPaymentInstruction.id != exclude_instruction_id)
        unbooked_completed = sum((amt for amt in await db.scalars(unbooked_stmt)), ZERO)
        effective_outstanding = max(ZERO, settlement.outstanding - unbooked_completed)
        if effective_outstanding <= ZERO:
            raise OpenBankingConflictError(
                f"Leverandørfaktura {owned_inv.invoice_number} er allerede betalt."
            )
        if item.amount > effective_outstanding:
            raise OpenBankingConflictError(
                f"Betalingsbeløpet for leverandørfaktura {owned_inv.invoice_number} må være "
                f"mellom 0,01 og gjenstående beløp ({effective_outstanding:.2f} {inv_currency})."
            )
        existing_payment = await _find_active_supplier_invoice_payment(
            db,
            company_id=company.id,
            supplier_invoice_id=owned_inv.id,
            exclude_instruction_id=exclude_instruction_id,
            exclude_batch_id=payment_batch_id,
            invoice_total=owned_inv.gross_amount,
            requested_amount=item.amount,
            invoice_currency=inv_currency,
        )
        if existing_payment is not None:
            _raise_supplier_invoice_conflict(
                existing_payment, invoice_number=owned_inv.invoice_number
            )
    if item.mva_filing_id is not None:
        locked_mva_id = await db.scalar(
            select(MvaFiling.id)
            .where(MvaFiling.id == item.mva_filing_id, MvaFiling.company_id == company.id)
            .with_for_update()
        )
        if locked_mva_id is None:
            raise OpenBankingNotFoundError("Fant ikke mva-meldingen som betalingen peker på.")
        existing_mva = await _find_active_mva_filing_payment(
            db,
            company_id=company.id,
            mva_filing_id=item.mva_filing_id,
            exclude_instruction_id=exclude_instruction_id,
        )
        if existing_mva is not None:
            raise OpenBankingConflictError(
                "Mva-meldingen har allerede en aktiv eller fullført bankbetaling "
                f"(status: {existing_mva.status}). "
                "Avbryt eller bokfør den eksisterende betalingen før du oppretter en ny."
            )
    if item.payroll_run_id is not None:
        locked_pr_id = await db.scalar(
            select(PayrollRun.id)
            .where(PayrollRun.id == item.payroll_run_id, PayrollRun.company_id == company.id)
            .with_for_update()
        )
        if locked_pr_id is None:
            raise OpenBankingNotFoundError("Fant ikke lønnskjøringen som betalingen peker på.")
        locked_pr_status = await db.scalar(
            select(PayrollRun.status).where(
                PayrollRun.id == locked_pr_id, PayrollRun.company_id == company.id
            )
        )
        if locked_pr_status != PayrollRunStatus.BOKFORT.value:
            raise OpenBankingConflictError(
                "Lønnskjøringen må være bokført før utbetaling kan sendes til banken via PSD2."
            )
        norm_purpose = (item.purpose_code or "SALA").strip().upper()
        norm_acct = _normalize_creditor_account_key(item.creditor_account)
        existing_pr = await _find_active_payroll_payment(
            db,
            company_id=company.id,
            payroll_run_id=item.payroll_run_id,
            purpose_code=norm_purpose,
            creditor_account=norm_acct or None if norm_purpose != "TAXS" else None,
            recipient_employee_ids=(
                [item.employee_id]
                if norm_purpose != "TAXS" and item.employee_id is not None
                else ()
            ),
            exclude_instruction_id=exclude_instruction_id,
            exclude_batch_id=payment_batch_id,
        )
        if existing_pr is not None:
            _raise_payroll_conflict(existing_pr, is_tax=(norm_purpose == "TAXS"))

    now_ts = utc_now()
    if balance_snapshot is not None:
        avail, booked, bal_cur = balance_snapshot
        if avail is not None:
            persisted_acct = await db.scalar(
                select(BankConnectedAccount).where(
                    BankConnectedAccount.id == source_acct.id,
                    BankConnectedAccount.company_id == company.id,
                )
            )
            if persisted_acct is not None:
                persisted_acct.available_balance = avail
                persisted_acct.booked_balance = booked
                persisted_acct.balance_currency = bal_cur or persisted_acct.currency
                persisted_acct.balance_fetched_at = now_ts

    reservation = BankPaymentInstruction(
        company_id=company.id,
        provider=OpenBankingProviderCode.ZTL.value,
        kind=(
            BankPaymentKind.CROSS_BORDER.value if cross_border else BankPaymentKind.DOMESTIC.value
        ),
        basket_group_id=basket_group_id,
        payment_batch_id=payment_batch_id,
        payment_batch_item_id=item.payment_batch_item_id,
        supplier_invoice_id=item.supplier_invoice_id,
        mva_filing_id=item.mva_filing_id,
        payroll_run_id=item.payroll_run_id,
        consent_id=consent_id,
        connected_account_id=source_acct.id,
        external_payment_id=None,
        end_to_end_id=e2e,
        source_account=_cut(
            source_acct.bban or source_acct.iban or source_acct.external_account_id, 34
        )
        or "",
        source_currency=source_acct.currency,
        creditor_name=item.creditor_name.strip()[:140],
        creditor_account=re.sub(r"[\s.-]+", "", item.creditor_account.strip().upper())[:34],
        creditor_bic=item.creditor_bic.strip().upper()[:11] if item.creditor_bic else None,
        creditor_country=item.creditor_country.strip().upper()[:2],
        amount=_safe_quantize_amount(item.amount),
        currency=item.currency.strip().upper()[:3],
        due_date=item.due_date,
        remittance_type=("cross_border" if cross_border else ("ocr" if item.kid else "message")),
        kid=item.kid.strip()[:25] if item.kid else None,
        message=item.message.strip()[:255] if item.message else None,
        purpose_code=(item.purpose_code or "SUPP")[:8],
        is_forward=is_forward,
        status="Initiating",
        created_by_user_id=user_id,
        created_at=now_ts,
        updated_at=now_ts,
    )
    db.add(reservation)
    await db.commit()
    return reservation


async def finalize_payment_reservation_success(
    db: AsyncSession,
    *,
    company_id: int,
    reservation_id: int,
    res: ZtlPaymentCreation,
    cross_border: bool,
    effective_kid: str | None,
    effective_message: str | None,
) -> BankPaymentInstruction:
    """Update a committed ``Initiating`` row with ZTL's accepted payment response."""
    row = await db.scalar(
        select(BankPaymentInstruction)
        .where(
            BankPaymentInstruction.id == reservation_id,
            BankPaymentInstruction.company_id == company_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise OpenBankingNotFoundError("Fant ikke betalingsreservasjonen etter opprettelse.")
    now_ts = utc_now()
    row.external_payment_id = res.payment_id[:128]
    row.remittance_type = (
        "cross_border" if cross_border else ("ocr" if effective_kid else "message")
    )
    row.kid = effective_kid.strip()[:25] if effective_kid else None
    row.message = effective_message.strip()[:255] if effective_message else None
    row.cost_amount = res.cost_amount
    row.cost_currency = res.cost_currency
    row.exchange_rate = res.exchange_rate
    row.quote_expires_at = res.quote_expires_at
    row.status = res.payment_status.status[:32]
    row.status_reason = res.payment_status.status_reason
    row.status_reason_text = res.payment_status.status_reason_text
    row.last_ztl_request_id = res.ztl_request_id
    row.last_status_at = res.payment_status.timestamp or now_ts
    row.updated_at = now_ts
    await db.commit()
    return row


async def cancel_payment_reservation(
    db: AsyncSession,
    *,
    company_id: int,
    reservation_id: int,
) -> None:
    """Remove a single-item ``Initiating`` reservation definitively rejected by ZTL."""
    if db.in_transaction():
        await db.rollback()
    row = await db.scalar(
        select(BankPaymentInstruction)
        .where(
            BankPaymentInstruction.id == reservation_id,
            BankPaymentInstruction.company_id == company_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is not None and row.status == "Initiating" and row.external_payment_id is None:
        await db.delete(row)
        await db.commit()
    else:
        await db.rollback()


async def mark_payment_reservation_failed(
    db: AsyncSession,
    *,
    company_id: int,
    reservation_id: int,
    err: Exception,
) -> BankPaymentInstruction:
    """Mark a basket item's ``Initiating`` reservation as ``Failed`` after ZTL 4xx."""
    if db.in_transaction():
        await db.rollback()
    row = await db.scalar(
        select(BankPaymentInstruction)
        .where(
            BankPaymentInstruction.id == reservation_id,
            BankPaymentInstruction.company_id == company_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        await db.rollback()
        raise OpenBankingNotFoundError("Fant ikke betalingsreservasjonen.")
    row.status = "Failed"
    row.error_code = type(err).__name__[:64]
    row.error_detail = str(err)[:500]
    row.updated_at = utc_now()
    await db.commit()
    return row


async def mark_payment_reservation_unknown(
    db: AsyncSession,
    *,
    company_id: int,
    reservation_id: int,
    remote_err: BaseException,
    is_timeout: bool,
    cross_border: bool,
    effective_kid: str | None,
    effective_message: str | None,
) -> None:
    """Mark an ``Initiating`` reservation ``Unknown`` after transport, timeout, or cancel."""
    if db.in_transaction():
        await db.rollback()
    row = await db.scalar(
        select(BankPaymentInstruction)
        .where(
            BankPaymentInstruction.id == reservation_id,
            BankPaymentInstruction.company_id == company_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        await db.rollback()
        return
    row.remittance_type = (
        "cross_border" if cross_border else ("ocr" if effective_kid else "message")
    )
    row.kid = effective_kid.strip()[:25] if effective_kid else None
    row.message = effective_message.strip()[:255] if effective_message else None
    row.status = "Unknown"
    row.status_reason = (
        "CancelledDuringHttp"
        if isinstance(remote_err, asyncio.CancelledError)
        else ("NetworkTimeout" if is_timeout else "TransportError")
    )
    row.error_code = type(remote_err).__name__[:64]
    row.error_detail = (
        "Ukjent status etter nettverksfeil eller tidsavbrudd mot ZTL. "
        "Kontroller nettbanken før du eventuelt oppretter betalingen på nytt."
    )
    row.updated_at = utc_now()
    await db.commit()


async def persist_post_http_recovery(
    db: AsyncSession,
    *,
    company_id: int,
    reservation_id: int,
    external_payment_id: str,
    ztl_request_id: str | None = None,
) -> None:
    """After ZTL accepted a payment/payroll, ensure ``external_payment_id`` is persisted.

    Never deletes a live bank payment/payroll reservation if normal DB
    finalization fails; rolls back and stamps ``external_payment_id`` with
    ``status="Unknown"`` so the operator can refresh status instead of
    double-paying.
    """
    await db.rollback()
    try:
        row = await db.scalar(
            select(BankPaymentInstruction)
            .where(
                BankPaymentInstruction.id == reservation_id,
                BankPaymentInstruction.company_id == company_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            await db.rollback()
            return
        if row.external_payment_id == external_payment_id[:128] and row.status != "Initiating":
            await db.rollback()
            return
        row.external_payment_id = external_payment_id[:128]
        row.status = "Unknown"
        row.status_reason = "PostAcceptPersistenceError"
        row.last_ztl_request_id = ztl_request_id or row.last_ztl_request_id
        row.updated_at = utc_now()
        await db.commit()
    except Exception:
        logger.exception(
            "Failed post-HTTP recovery persistence for reservation=%s external_id=%s",
            reservation_id,
            external_payment_id,
        )


async def reserve_payroll_instruction(
    db: AsyncSession,
    *,
    company: Company,
    consent_id: int,
    source_acct: BankConnectedAccount,
    src_bban: str,
    due_date: date,
    domestic: Sequence[PayrollRecipientInput],
    tx_meta: list[dict[str, object]],
    total_nok_domestic: Decimal,
    timing_note: str,
    payroll_run_id: int | None,
    user_id: int | None,
    e2e: str,
    balance_snapshot: tuple[Decimal | None, Decimal | None, str | None] | None = None,
    post_io_verify: PostIoVerify | None = None,
) -> BankPaymentInstruction:
    """Lock ``User -> Company -> PayrollRun``, re-verify guards, and commit ``Initiating`` row."""
    if post_io_verify is not None:
        await post_io_verify(True)
    if payroll_run_id is not None:
        run = await db.scalar(
            select(PayrollRun)
            .where(PayrollRun.id == payroll_run_id, PayrollRun.company_id == company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if run is None:
            raise OpenBankingNotFoundError("Fant ikke lønnskjøringen for dette selskapet.")
        if run.status != PayrollRunStatus.BOKFORT.value:
            raise OpenBankingConflictError(
                "Lønnskjøringen må være bokført før utbetaling kan sendes til banken via PSD2."
            )
        existing_dom = await _find_active_payroll_payment(
            db,
            company_id=company.id,
            payroll_run_id=payroll_run_id,
            purpose_code="SALA",
            recipient_accounts=[r.account for r in domestic],
            recipient_employee_ids=[r.employee_id for r in domestic if r.employee_id is not None],
            is_domestic_payroll_batch=True,
        )
        if existing_dom is not None:
            _raise_payroll_conflict(existing_dom, is_tax=False)

    now_ts = utc_now()
    if balance_snapshot is not None:
        avail, booked, bal_cur = balance_snapshot
        if avail is not None:
            persisted_acct = await db.scalar(
                select(BankConnectedAccount).where(
                    BankConnectedAccount.id == source_acct.id,
                    BankConnectedAccount.company_id == company.id,
                )
            )
            if persisted_acct is not None:
                persisted_acct.available_balance = avail
                persisted_acct.booked_balance = booked
                persisted_acct.balance_currency = bal_cur or persisted_acct.currency
                persisted_acct.balance_fetched_at = now_ts

    reservation = BankPaymentInstruction(
        company_id=company.id,
        provider=OpenBankingProviderCode.ZTL.value,
        kind=BankPaymentKind.PAYROLL.value,
        consent_id=consent_id,
        connected_account_id=source_acct.id,
        payroll_run_id=payroll_run_id,
        external_payment_id=None,
        end_to_end_id=e2e,
        source_account=src_bban[:34],
        source_currency="NOK",
        creditor_name=(
            domestic[0].name.strip()[:140] if len(domestic) == 1 else f"{len(domestic)} ansatte"
        ),
        creditor_account=str(tx_meta[0]["account"])[:34],
        creditor_country="NO",
        amount=total_nok_domestic,
        currency="NOK",
        due_date=due_date,
        remittance_type="payroll",
        message=timing_note[:255],
        purpose_code="SALA",
        status="Initiating",
        payroll_transactions_json=tx_meta,
        created_by_user_id=user_id,
        created_at=now_ts,
        updated_at=now_ts,
    )
    db.add(reservation)
    await db.commit()
    return reservation


async def finalize_payroll_reservation_success(
    db: AsyncSession,
    *,
    company_id: int,
    reservation_id: int,
    created_pr: ZtlPayrollCreation,
    tx_meta: list[dict[str, object]],
) -> BankPaymentInstruction:
    """Persist ZTL's accepted domestic payroll response onto the ``Initiating`` row."""
    row = await db.scalar(
        select(BankPaymentInstruction)
        .where(
            BankPaymentInstruction.id == reservation_id,
            BankPaymentInstruction.company_id == company_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise OpenBankingNotFoundError("Fant ikke lønnsreservasjonen etter opprettelse.")
    now_ts = utc_now()
    status_by_e2e = {t.end_to_end_id: t for t in created_pr.transactions}
    for entry in tx_meta:
        st = status_by_e2e.get(str(entry["endToEndId"]))
        if st is not None:
            entry["status"] = st.status
            entry["statusReason"] = st.status_reason
    row.external_payment_id = created_pr.payroll_id[:128]
    row.status = _aggregate_payroll_status(tx_meta)
    row.payroll_transactions_json = tx_meta
    row.last_ztl_request_id = created_pr.ztl_request_id
    row.last_status_at = now_ts
    row.updated_at = now_ts
    await db.commit()
    return row


async def mark_payroll_reservation_unknown(
    db: AsyncSession,
    *,
    company_id: int,
    reservation_id: int,
    remote_err: BaseException,
    is_timeout: bool,
) -> None:
    """Mark a domestic payroll ``Initiating`` row ``Unknown`` on transport, timeout, or cancel."""
    if db.in_transaction():
        await db.rollback()
    row = await db.scalar(
        select(BankPaymentInstruction)
        .where(
            BankPaymentInstruction.id == reservation_id,
            BankPaymentInstruction.company_id == company_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        await db.rollback()
        return
    row.status = "Unknown"
    row.status_reason = (
        "CancelledDuringHttp"
        if isinstance(remote_err, asyncio.CancelledError)
        else ("NetworkTimeout" if is_timeout else "TransportError")
    )
    row.error_code = type(remote_err).__name__[:64]
    row.error_detail = (
        "Ukjent status etter nettverksfeil eller tidsavbrudd mot ZTL under lønnsutbetaling. "
        "Kontroller nettbanken før du eventuelt oppretter lønnsutbetalingen på nytt."
    )
    row.updated_at = utc_now()
    await db.commit()
