"""Approval pre-checks, monotonic status ranking, and creditor address helpers.

Extracted from :mod:`myntos.integrations.ztl_service.approvals` to keep the
approval/cancellation/FX-refresh orchestration module concise (Rule 11).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

import httpx
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc
from myntos.core.config import get_settings
from myntos.db.session import run_uninterruptible
from myntos.domain.attestering import service as attestering_service
from myntos.domain.attestering.errors import ApprovalRequiredBeforePaymentError
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingNotFoundError,
    OpenBankingRemoteError,
)
from myntos.domain.bank.pain001_guards import normalize_payment_account_key
from myntos.domain.bank.payment_models import (
    BankPaymentInstruction,
    BankPaymentKind,
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchStatus,
    PaymentItemStatus,
)
from myntos.domain.ledger.models import Company, Party
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.errors import SupplierInvoiceNotFoundError
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import PayrollRun, PayrollRunLine, PayrollRunStatus
from myntos.domain.mva import payments as mva_payments
from myntos.domain.mva.models import MvaFiling
from myntos.domain.mva.periods import UnknownPeriodError
from myntos.integrations.ztl import PsuContext, ZtlCancellationResult, ZtlClient

from ._common import FINAL_PAYMENT_STATUSES, logger
from ._common import pkg_utc_now as utc_now

_PAYMENT_STATUS_RANK: dict[str, int] = {
    "Initiating": 0,
    "Unknown": 0,
    "Unsigned": 1,
    "CustomerActionRequired": 2,
    "PartlySigned": 2,
    "Cancelling": 2,
    "Pending": 3,
    "InProgress": 3,
    "Scheduled": 3,
    "Completed": 4,
    "PartiallyFailed": 4,
    "Rejected": 4,
    "Cancelled": 4,
    "Failed": 4,
}


def _is_stale_payment_status(
    current_status: str,
    incoming_status: str,
    *,
    current_at: datetime | None = None,
    incoming_at: datetime | None = None,
) -> bool:
    """Return True when ``incoming_status`` would regress a newer/more-progressed state."""
    if current_status in FINAL_PAYMENT_STATUSES:
        return incoming_status != current_status
    cur_rank = _PAYMENT_STATUS_RANK.get(current_status)
    inc_rank = _PAYMENT_STATUS_RANK.get(incoming_status)
    if cur_rank is not None and inc_rank is not None and inc_rank < cur_rank:
        return True
    return (
        current_at is not None
        and incoming_at is not None
        and as_utc(incoming_at) < as_utc(current_at)
    )


def _extract_payroll_recipient_keys(
    instr: BankPaymentInstruction,
    *,
    only_completed: bool = False,
) -> tuple[set[str], set[int]]:
    """Extract normalized recipient account keys and employee IDs from a payroll instruction."""
    accounts: set[str] = set()
    employee_ids: set[int] = set()
    if instr.kind == BankPaymentKind.PAYROLL.value and instr.payroll_transactions_json:
        for entry in instr.payroll_transactions_json:
            if not isinstance(entry, dict):
                continue
            if only_completed and str(entry.get("status") or "").strip() != "Completed":
                continue
            acct = normalize_payment_account_key(str(entry.get("account") or ""))
            if acct:
                accounts.add(acct)
            emp_id = entry.get("employeeId")
            if isinstance(emp_id, int):
                employee_ids.add(emp_id)
    elif not only_completed or instr.status == "Completed":
        acct = normalize_payment_account_key(instr.creditor_account)
        if acct:
            accounts.add(acct)
        if (
            instr.payment_batch_item is not None
            and instr.payment_batch_item.employee_id is not None
        ):
            employee_ids.add(instr.payment_batch_item.employee_id)
    return accounts, employee_ids


async def _recheck_underlying_obligations_for_approval(
    db: AsyncSession,
    *,
    company: Company,
    rows: Sequence[BankPaymentInstruction],
) -> None:
    """Re-verify linked supplier invoices, MVA filings, and payroll runs before BankID SCA.

    Between creating an ``Unsigned`` instruction and a human signing it in BankID
    (including retries or four-eyes second approval), the underlying bill may have
    been paid manually, paid via an unbooked ``Completed`` PSD2 payment, reconciled
    from a bank statement, or reversed. Refuse SCA before money leaves the account.
    """
    approving_ids = sorted({row.id for row in rows})
    requested_per_invoice: dict[int, tuple[Decimal, str]] = {}
    invoice_rows: dict[int, list[BankPaymentInstruction]] = {}
    mva_filing_ids: set[int] = set()
    payroll_run_ids: set[int] = set()
    payroll_tax_rows: dict[int, list[BankPaymentInstruction]] = {}
    payroll_sala_rows: dict[int, list[BankPaymentInstruction]] = {}

    for row in rows:
        bitem = row.payment_batch_item
        supp_id = row.supplier_invoice_id or (
            bitem.supplier_invoice_id if bitem is not None else None
        )
        if supp_id is not None:
            prev_amt, _ = requested_per_invoice.get(supp_id, (ZERO, row.currency))
            requested_per_invoice[supp_id] = (prev_amt + row.amount.quantize(ORE), row.currency)
            invoice_rows.setdefault(supp_id, []).append(row)
        if row.mva_filing_id is not None:
            mva_filing_ids.add(row.mva_filing_id)
        pr_id = row.payroll_run_id or (bitem.payroll_run_id if bitem is not None else None)
        if pr_id is not None:
            payroll_run_ids.add(pr_id)
            purpose = (row.purpose_code or "SALA").strip().upper()
            if purpose == "TAXS":
                payroll_tax_rows.setdefault(pr_id, []).append(row)
            else:
                payroll_sala_rows.setdefault(pr_id, []).append(row)

    for inv_id, (req_amount, ccy) in requested_per_invoice.items():
        try:
            inv = await leverandor_service.get_supplier_invoice(
                db, company=company, supplier_invoice_id=inv_id
            )
        except SupplierInvoiceNotFoundError as err:
            raise OpenBankingConflictError(
                "Leverandørfakturaen finnes ikke lenger og kan ikke godkjennes i BankID."
            ) from err
        for inv_row in invoice_rows.get(inv_id, ()):
            try:
                await attestering_service.assert_supplier_invoice_approved_for_payment(
                    db,
                    company,
                    inv,
                    payment_account=inv_row.creditor_account,
                )
            except ApprovalRequiredBeforePaymentError as err:
                raise OpenBankingConflictError(str(err)) from err
        settlement = await leverandor_service.settlement_of(db, company=company, invoice=inv)
        if settlement.reversed_by_voucher_id is not None:
            raise OpenBankingConflictError(
                f"Leverandørfaktura {inv.invoice_number} er reversert og kan ikke godkjennes "
                "i BankID."
            )
        if settlement.outstanding <= ZERO:
            raise OpenBankingConflictError(
                f"Leverandørfaktura {inv.invoice_number} er allerede betalt i regnskapet og "
                "kan ikke godkjennes i BankID."
            )
        inv_currency = (inv.currency or "NOK").strip().upper()
        unbooked_stmt = (
            select(BankPaymentInstruction.amount)
            .outerjoin(
                PaymentBatchItem,
                BankPaymentInstruction.payment_batch_item_id == PaymentBatchItem.id,
            )
            .where(
                BankPaymentInstruction.company_id == company.id,
                or_(
                    BankPaymentInstruction.supplier_invoice_id == inv.id,
                    and_(
                        PaymentBatchItem.company_id == company.id,
                        PaymentBatchItem.supplier_invoice_id == inv.id,
                    ),
                ),
                BankPaymentInstruction.status == "Completed",
                BankPaymentInstruction.settled_transaction_pk.is_(None),
                func.upper(BankPaymentInstruction.currency) == inv_currency,
            )
        )
        if approving_ids:
            unbooked_stmt = unbooked_stmt.where(BankPaymentInstruction.id.notin_(approving_ids))
        unbooked_completed = sum((amt for amt in await db.scalars(unbooked_stmt)), ZERO)
        effective_outstanding = max(ZERO, settlement.outstanding.quantize(ORE) - unbooked_completed)
        if effective_outstanding <= ZERO:
            raise OpenBankingConflictError(
                f"Leverandørfaktura {inv.invoice_number} er allerede betalt i regnskapet og "
                "kan ikke godkjennes i BankID."
            )
        if req_amount > effective_outstanding:
            raise OpenBankingConflictError(
                f"Betalingsbeløpet ({req_amount:.2f} {ccy}) overstiger gjenstående beløp "
                f"({effective_outstanding:.2f} {ccy}) på leverandørfaktura {inv.invoice_number}."
            )

    if mva_filing_ids:
        sorted_mva_ids = sorted(mva_filing_ids)
        filings = list(
            await db.scalars(
                select(MvaFiling).where(
                    MvaFiling.company_id == company.id,
                    MvaFiling.id.in_(sorted_mva_ids),
                )
            )
        )
        if filings:
            try:
                settled_map = await mva_payments.payments(db, company, filings)
            except UnknownPeriodError:
                settled_map = {}
            unbooked_mva_stmt = select(BankPaymentInstruction.mva_filing_id).where(
                BankPaymentInstruction.company_id == company.id,
                BankPaymentInstruction.mva_filing_id.in_(sorted_mva_ids),
                BankPaymentInstruction.status == "Completed",
                BankPaymentInstruction.settled_transaction_pk.is_(None),
            )
            if approving_ids:
                unbooked_mva_stmt = unbooked_mva_stmt.where(
                    BankPaymentInstruction.id.notin_(approving_ids)
                )
            unbooked_mva_ids = set(await db.scalars(unbooked_mva_stmt))
            for filing in filings:
                mva_settled = settled_map.get(filing.id)
                if (mva_settled is not None and mva_settled.paid_by is not None) or (
                    filing.id in unbooked_mva_ids
                ):
                    raise OpenBankingConflictError(
                        "Mva-meldingen er allerede betalt i regnskapet og kan ikke godkjennes "
                        "i BankID."
                    )

    for run_id in sorted(payroll_run_ids):
        run = await db.scalar(
            select(PayrollRun).where(
                PayrollRun.id == run_id,
                PayrollRun.company_id == company.id,
            )
        )
        if run is None or run.status != PayrollRunStatus.BOKFORT.value:
            raise OpenBankingConflictError(
                "Lønnskjøringen er reversert eller ikke bokført lenger og kan ikke godkjennes "
                "i BankID."
            )
        tax_rows = payroll_tax_rows.get(run_id, [])
        sala_rows = payroll_sala_rows.get(run_id, [])

        # Re-check live ledger liabilities (2930 / 2600) whenever the payroll run has a
        # posted GL voucher so payouts already settled manually or via booked PSD2 vouchers
        # cannot be BankID-approved a second time.
        if run.transaction_pk is not None:
            run_status = (await lonn_service.payment_status_by_run(db, company, [run_id])).get(
                run_id
            )
            if run_status is not None:
                if tax_rows:
                    tax_status = run_status.forskuddstrekk
                    if tax_status.status == "paid":
                        raise OpenBankingConflictError(
                            "Forskuddstrekk for denne lønnskjøringen er allerede betalt i "
                            "regnskapet og kan ikke godkjennes i BankID."
                        )
                    req_tax = sum((r.amount.quantize(ORE) for r in tax_rows), ZERO)
                    if tax_status.status == "partial" and req_tax > tax_status.remaining_amount:
                        raise OpenBankingConflictError(
                            f"Utbetalingsbeløpet ({req_tax:.2f} kr) overstiger gjenstående "
                            f"ubetalt beløp ({tax_status.remaining_amount:.2f} kr) på "
                            "lønnskjøringen og kan ikke godkjennes i BankID."
                        )
                if sala_rows:
                    net_status = run_status.net_salary
                    if net_status.status == "paid":
                        raise OpenBankingConflictError(
                            "Lønnsutbetalingen for denne lønnskjøringen er allerede betalt i "
                            "regnskapet og kan ikke godkjennes i BankID."
                        )
                    req_sala = sum(
                        (
                            (
                                r.cost_amount.quantize(ORE)
                                if r.cost_amount is not None
                                and r.cost_amount > ZERO
                                and (r.cost_currency or r.source_currency or "NOK").upper() == "NOK"
                                else r.amount.quantize(ORE)
                            )
                            for r in sala_rows
                            if r.currency.upper() == "NOK"
                            or (
                                r.cost_amount is not None
                                and r.cost_amount > ZERO
                                and (r.cost_currency or r.source_currency or "NOK").upper() == "NOK"
                            )
                        ),
                        ZERO,
                    )
                    if net_status.status == "partial" and req_sala > net_status.remaining_amount:
                        raise OpenBankingConflictError(
                            f"Utbetalingsbeløpet ({req_sala:.2f} kr) overstiger gjenstående "
                            f"ubetalt beløp ({net_status.remaining_amount:.2f} kr) på "
                            "lønnskjøringen og kan ikke godkjennes i BankID."
                        )

        completed_pr_stmt = (
            select(BankPaymentInstruction)
            .outerjoin(
                PaymentBatchItem,
                BankPaymentInstruction.payment_batch_item_id == PaymentBatchItem.id,
            )
            .options(selectinload(BankPaymentInstruction.payment_batch_item))
            .where(
                BankPaymentInstruction.company_id == company.id,
                or_(
                    BankPaymentInstruction.payroll_run_id == run_id,
                    and_(
                        PaymentBatchItem.company_id == company.id,
                        PaymentBatchItem.payroll_run_id == run_id,
                    ),
                ),
                BankPaymentInstruction.status.in_(("Completed", "PartiallyFailed")),
            )
        )
        if approving_ids:
            completed_pr_stmt = completed_pr_stmt.where(
                BankPaymentInstruction.id.notin_(approving_ids)
            )
        completed_pr_rows = list(await db.scalars(completed_pr_stmt))
        if not completed_pr_rows:
            continue
        if tax_rows and any(
            (r.purpose_code or "SALA").strip().upper() == "TAXS" and r.status == "Completed"
            for r in completed_pr_rows
        ):
            raise OpenBankingConflictError(
                "Forskuddstrekk for denne lønnskjøringen har allerede en fullført bankbetaling "
                "og kan ikke godkjennes på nytt i BankID."
            )
        if sala_rows:
            completed_sala = [
                r for r in completed_pr_rows if (r.purpose_code or "SALA").strip().upper() != "TAXS"
            ]
            if completed_sala:
                req_accts: set[str] = set()
                req_emps: set[int] = set()
                for srow in sala_rows:
                    accts, emps = _extract_payroll_recipient_keys(srow)
                    req_accts.update(accts)
                    req_emps.update(emps)
                for done in completed_sala:
                    is_partial = done.status == "PartiallyFailed"
                    done_accts, done_emps = _extract_payroll_recipient_keys(
                        done, only_completed=is_partial
                    )
                    if (
                        (req_accts and done_accts and not req_accts.isdisjoint(done_accts))
                        or (req_emps and done_emps and not req_emps.isdisjoint(done_emps))
                        or (not is_partial and not done_accts and not done_emps)
                    ):
                        raise OpenBankingConflictError(
                            "Lønnskjøringen har allerede en fullført bankbetaling for denne "
                            "mottakeren og kan ikke godkjennes på nytt i BankID."
                        )


async def _resolve_creditor_address_for_refresh(
    db: AsyncSession,
    *,
    company: Company,
    old: BankPaymentInstruction,
    creditor_street: str | None,
    creditor_city: str | None,
    creditor_post_code: str | None,
) -> tuple[str | None, str | None, str | None]:
    """Resolve creditor postal address from request overrides or linked company records."""
    street = (creditor_street or "").strip() or None
    city = (creditor_city or "").strip() or None
    post_code = (creditor_post_code or "").strip() or None
    if street and city and post_code:
        return street, city, post_code

    if old.supplier_invoice_id is not None:
        inv = await db.scalar(
            select(SupplierInvoice)
            .where(
                SupplierInvoice.id == old.supplier_invoice_id,
                SupplierInvoice.company_id == company.id,
            )
            .options(selectinload(SupplierInvoice.party))
        )
        if inv is not None and inv.party is not None:
            street = street or (inv.party.address_line or "").strip() or None
            city = city or (inv.party.city or "").strip() or None
            post_code = post_code or (inv.party.postal_code or "").strip() or None
            if street and city and post_code:
                return street, city, post_code

    if old.payroll_run_id is not None:
        lines = list(
            await db.scalars(
                select(PayrollRunLine)
                .where(
                    PayrollRunLine.company_id == company.id,
                    PayrollRunLine.payroll_run_id == old.payroll_run_id,
                )
                .options(selectinload(PayrollRunLine.employee))
            )
        )
        old_acct = re.sub(r"[\s.-]+", "", (old.creditor_account or "").upper())
        for ln in lines:
            emp = ln.employee
            if emp is None:
                continue
            emp_acct = re.sub(r"[\s.-]+", "", (emp.bank_account or "").upper())
            if (old_acct and emp_acct == old_acct) or ln.employee_name.strip().lower() == (
                old.creditor_name or ""
            ).strip().lower():
                street = street or (emp.address_line or "").strip() or None
                city = city or (emp.city or "").strip() or None
                post_code = post_code or (emp.postal_code or "").strip() or None
                if street and city and post_code:
                    return street, city, post_code

    party = await db.scalar(
        select(Party)
        .where(
            Party.company_id == company.id,
            func.lower(func.trim(Party.name)) == (old.creditor_name or "").strip().lower(),
        )
        .order_by(Party.id.desc())
        .limit(1)
    )
    if party is not None:
        street = street or (party.address_line or "").strip() or None
        city = city or (party.city or "").strip() or None
        post_code = post_code or (party.postal_code or "").strip() or None
    return street, city, post_code


async def _lock_instruction_with_batch(
    db: AsyncSession,
    *,
    company_id: int,
    instruction_id: int,
    payment_batch_id: int | None,
) -> BankPaymentInstruction:
    """Lock ``PaymentBatch`` (if linked) -> ``BankPaymentInstruction`` in canonical order."""
    if payment_batch_id is not None:
        await db.execute(
            select(PaymentBatch.id)
            .where(PaymentBatch.id == payment_batch_id, PaymentBatch.company_id == company_id)
            .with_for_update()
        )
    locked = await db.scalar(
        select(BankPaymentInstruction)
        .where(
            BankPaymentInstruction.id == instruction_id,
            BankPaymentInstruction.company_id == company_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise OpenBankingNotFoundError("Fant ikke betalingsinstruksjonen i dette selskapet.")
    return locked


async def _sync_linked_batch_item_status(db: AsyncSession, row: BankPaymentInstruction) -> None:
    """Propagate live ZTL status back onto linked ``PaymentBatchItem`` / ``PaymentBatch``."""
    if row.payment_batch_id is None:
        return
    batch = await db.scalar(
        select(PaymentBatch)
        .where(PaymentBatch.id == row.payment_batch_id, PaymentBatch.company_id == row.company_id)
        .options(selectinload(PaymentBatch.items))
    )
    if batch is None:
        return
    if row.payment_batch_item_id is not None:
        for item in batch.items:
            if item.id == row.payment_batch_item_id:
                if row.status == "Completed":
                    item.status = PaymentItemStatus.BETALT.value
                elif row.status in {"Rejected", "Cancelled", "Failed"}:
                    item.status = PaymentItemStatus.AVVIST.value
                elif row.status == "InProgress":
                    item.status = PaymentItemStatus.AKSEPTERT.value
                item.bank_status_code = row.status[:16]
                item.bank_status_reason = row.status_reason or row.error_detail
    item_statuses = {item.status for item in batch.items}
    if item_statuses == {PaymentItemStatus.BETALT.value}:
        batch.status = PaymentBatchStatus.BETALT.value
    elif item_statuses <= {PaymentItemStatus.AVVIST.value}:
        batch.status = PaymentBatchStatus.AVVIST.value
    elif PaymentItemStatus.BETALT.value in item_statuses:
        batch.status = PaymentBatchStatus.DELVIS_BETALT.value


_FX_CLAIMED_OR_REPLACEABLE = frozenset(
    {"Cancelling", "Unsigned", "Failed", "Cancelled", "Rejected"}
)


async def _claim_and_cancel_old_fx_instruction(
    db: AsyncSession,
    *,
    company_id: int,
    old_id: int,
    old_batch_id: int | None,
    old_consent_ext_id: str | None,
    psu: PsuContext,
    now: datetime | None,
    client: ZtlClient,
) -> None:
    """Lock, claim ``Cancelling``, and cancel an old FX instruction before replacement.

    Fails closed (never creating a replacement FX payment) whenever the old
    instruction is no longer unsigned/cancellable, already started BankID
    approval, requires ``AUTHORIZATION_REQUIRED`` SCA to cancel, hits a
    transport/5xx error, or still appears active/unexpired at ZTL on 4xx.
    """
    locked_old = await _lock_instruction_with_batch(
        db, company_id=company_id, instruction_id=old_id, payment_batch_id=old_batch_id
    )
    if locked_old.status not in {"Unsigned", "Failed", "Cancelled", "Rejected"}:
        await db.rollback()
        raise OpenBankingConflictError(
            f"Betalingen har status «{locked_old.status}» og kan ikke hente ny valutakurs."
        )
    if locked_old.cancellation_status == "AUTHORIZATION_REQUIRED":
        await db.rollback()
        raise OpenBankingConflictError(
            "Kansellering av den eksisterende betalingen krever bekreftelse i banken "
            "før ny valutakurs kan hentes."
        )
    if locked_old.status == "Unsigned" and locked_old.external_approval_id:
        await db.rollback()
        raise OpenBankingConflictError(
            "Betalingen har allerede startet BankID-godkjenning. "
            "Oppdater status eller kanseller betalingen før du henter ny valutakurs."
        )

    locked_ext_payment_id = locked_old.external_payment_id
    locked_quote_expires_at = locked_old.quote_expires_at
    has_live_unsigned_remote = bool(locked_old.status == "Unsigned" and locked_ext_payment_id)
    if not has_live_unsigned_remote:
        await db.commit()
        return

    locked_old.status = "Cancelling"
    locked_old.updated_at = utc_now()

    async def _commit_claim() -> None:
        await db.commit()

    await run_uninterruptible(_commit_claim())

    assert locked_ext_payment_id is not None  # noqa: S101
    cancel_callback = f"{get_settings().frontend_base_url.rstrip('/')}/betalinger/"
    cancel_res: ZtlCancellationResult | None = None
    cancel_4xx_err: Exception | None = None

    async def _restore_if_still_cancelling(
        *, next_status: str = "Unsigned", status_ts: datetime | None = None
    ) -> None:
        row_r = await _lock_instruction_with_batch(
            db, company_id=company_id, instruction_id=old_id, payment_batch_id=old_batch_id
        )
        if row_r.status == "Cancelling":
            row_r.status = next_status[:32]
            if status_ts is not None:
                row_r.last_status_at = status_ts
            row_r.updated_at = utc_now()
            await db.commit()
        else:
            await db.rollback()

    if old_consent_ext_id is not None:
        try:
            cancel_res = await client.cancel_payment(
                consent_id=old_consent_ext_id,
                payment_id=locked_ext_payment_id,
                callback_url=cancel_callback,
                psu=psu,
            )
        except (
            InvalidOpenBankingRequestError,
            OpenBankingConflictError,
            OpenBankingNotFoundError,
        ) as err:
            logger.warning(
                "ZTL cancel of replaced FX instruction %s returned 4xx (%s)",
                old_id,
                type(err).__name__,
            )
            cancel_4xx_err = err
        except (OpenBankingRemoteError, httpx.HTTPError) as remote_err:
            logger.warning(
                "ZTL cancel of replaced FX instruction %s failed with remote/transport error (%s)",
                old_id,
                type(remote_err).__name__,
            )
            await run_uninterruptible(_restore_if_still_cancelling())
            if isinstance(remote_err, OpenBankingRemoteError):
                raise
            raise OpenBankingRemoteError(
                "Fikk ikke kontakt med ZTL Payment for å kansellere eksisterende valutakurs. "
                "Kontroller status på betalingen før du prøver igjen."
            ) from remote_err
        except BaseException:
            await run_uninterruptible(_restore_if_still_cancelling())
            raise
    else:
        # Original consent is missing so remote cancel cannot be called; fall into the
        # live ZTL status-probe path below (which needs no consent ID) and fail closed
        # unless ZTL confirms the old payment is terminal or an expired Unsigned quote.
        cancel_4xx_err = OpenBankingConflictError(
            "Banksamtykket for den opprinnelige betalingen mangler."
        )

    if cancel_res is not None:
        if cancel_res.cancellation_request_status == "AUTHORIZATION_REQUIRED":
            restored_status = (
                cancel_res.current_status.status[:32]
                if cancel_res.current_status
                and cancel_res.current_status.status
                and cancel_res.current_status.status != "Cancelled"
                else "Unsigned"
            )

            async def _record_auth_required() -> str:
                row_a = await _lock_instruction_with_batch(
                    db,
                    company_id=company_id,
                    instruction_id=old_id,
                    payment_batch_id=old_batch_id,
                )
                if row_a.status not in {"Cancelling", "Unsigned"}:
                    cur = row_a.status
                    await db.rollback()
                    return cur
                now_ts = utc_now()
                row_a.status = restored_status
                row_a.external_cancellation_id = cancel_res.cancellation_id
                row_a.cancellation_status = "AUTHORIZATION_REQUIRED"
                if cancel_res.sca and cancel_res.sca.url:
                    row_a.cancellation_url = cancel_res.sca.url[:1024]
                row_a.last_ztl_request_id = cancel_res.ztl_request_id or row_a.last_ztl_request_id
                row_a.error_detail = (
                    "Kansellering krever bekreftelse i banken før ny valutakurs kan hentes"
                )
                row_a.updated_at = now_ts
                await db.commit()
                return ""

            raced_status = await run_uninterruptible(_record_auth_required())
            if raced_status:
                raise OpenBankingConflictError(
                    f"Betalingen har status «{raced_status}» og kan ikke hente ny valutakurs."
                )
            raise OpenBankingConflictError(
                "Kansellering av den eksisterende betalingen krever bekreftelse i banken "
                "før ny valutakurs kan hentes."
            )

        cur_remote = (
            cancel_res.current_status.status[:32]
            if cancel_res.current_status and cancel_res.current_status.status
            else "Cancelled"
        )
        if cur_remote not in {"Cancelled", "Failed", "Rejected", "Expired", "Unsigned"}:
            await run_uninterruptible(
                _restore_if_still_cancelling(
                    next_status=cur_remote,
                    status_ts=cancel_res.current_status.timestamp,
                )
            )
            raise OpenBankingConflictError(
                f"Betalingen har status «{cur_remote}» og kan ikke hente ny valutakurs."
            )

        async def _commit_cancelled() -> str:
            row_c = await _lock_instruction_with_batch(
                db, company_id=company_id, instruction_id=old_id, payment_batch_id=old_batch_id
            )
            if row_c.status not in _FX_CLAIMED_OR_REPLACEABLE:
                cur = row_c.status
                await db.rollback()
                return cur
            now_ts = utc_now()
            row_c.external_cancellation_id = cancel_res.cancellation_id
            row_c.cancellation_status = cancel_res.cancellation_request_status[:32]
            if cancel_res.sca and cancel_res.sca.url:
                row_c.cancellation_url = cancel_res.sca.url[:1024]
            row_c.last_ztl_request_id = cancel_res.ztl_request_id or row_c.last_ztl_request_id
            if row_c.status not in FINAL_PAYMENT_STATUSES:
                row_c.status = "Cancelled"
                row_c.error_detail = "Erstattet av ny valutakurs (kansellert hos ZTL)"
                row_c.last_status_at = cancel_res.current_status.timestamp or now_ts
            row_c.updated_at = now_ts
            await db.commit()
            return ""

        raced_status = await run_uninterruptible(_commit_cancelled())
        if raced_status:
            raise OpenBankingConflictError(
                f"Betalingen har status «{raced_status}» og kan ikke hente ny valutakurs."
            )
        return

    assert cancel_4xx_err is not None  # noqa: S101
    row_check = await _lock_instruction_with_batch(
        db, company_id=company_id, instruction_id=old_id, payment_batch_id=old_batch_id
    )
    if row_check.status not in _FX_CLAIMED_OR_REPLACEABLE:
        cur_status = row_check.status
        await db.rollback()
        raise OpenBankingConflictError(
            f"Betalingen har status «{cur_status}» og kan ikke hente ny valutakurs."
        )
    await db.rollback()

    try:
        live_st_obj = await client.get_payment_status(locked_ext_payment_id)
    except BaseException as probe_err:
        await run_uninterruptible(_restore_if_still_cancelling())
        if not isinstance(probe_err, Exception):
            raise
        raise OpenBankingConflictError(
            "Kunne ikke bekrefte at den eksisterende betalingen er kansellert eller "
            "utløpt hos ZTL. Kontroller status før du henter ny valutakurs."
        ) from probe_err

    live_st = live_st_obj.status[:32]
    ref_now = as_utc(now or utc_now())
    is_terminal_remote = live_st in {"Cancelled", "Rejected", "Failed", "Expired"}
    is_expired_unsigned = (
        live_st == "Unsigned"
        and locked_quote_expires_at is not None
        and as_utc(locked_quote_expires_at) <= ref_now
    )
    if not (is_terminal_remote or is_expired_unsigned):
        await run_uninterruptible(
            _restore_if_still_cancelling(
                next_status=live_st,
                status_ts=live_st_obj.timestamp,
            )
        )
        raise OpenBankingConflictError(
            f"Betalingen har status «{live_st}» hos banken og kan ikke erstattes "
            "før den er kansellert eller utløpt."
        )

    async def _commit_local_only() -> str:
        row_l = await _lock_instruction_with_batch(
            db, company_id=company_id, instruction_id=old_id, payment_batch_id=old_batch_id
        )
        if row_l.status not in _FX_CLAIMED_OR_REPLACEABLE:
            cur = row_l.status
            await db.rollback()
            return cur
        now_ts = utc_now()
        row_l.status = "Cancelled" if live_st in {"Unsigned", "Expired", "Cancelled"} else live_st
        row_l.cancellation_status = "LOCAL_ONLY"
        row_l.error_code = type(cancel_4xx_err).__name__[:64]
        row_l.error_detail = (
            "Erstattet av ny valutakurs (kun kansellert lokalt; "
            f"ZTL kunne ikke kansellere: {cancel_4xx_err})"
        )[:500]
        row_l.last_status_at = live_st_obj.timestamp or now_ts
        row_l.updated_at = now_ts
        await db.commit()
        return ""

    raced_status = await run_uninterruptible(_commit_local_only())
    if raced_status:
        raise OpenBankingConflictError(
            f"Betalingen har status «{raced_status}» og kan ikke hente ny valutakurs."
        )
