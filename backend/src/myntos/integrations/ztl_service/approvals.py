"""Separate SCA approval, payment polling, FX quote refresh, and cancellation."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

import httpx
from sqlalchemy import (
    func,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import flag_modified

from myntos.core.clock import as_utc
from myntos.core.config import get_settings
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingConsentRequiredError,
    OpenBankingNotFoundError,
    OpenBankingRemoteError,
)
from myntos.domain.bank.payment_models import (
    BankPaymentInstruction,
    BankPaymentKind,
    PaymentBatch,
    PaymentBatchStatus,
    PaymentItemStatus,
)
from myntos.domain.ledger.models import (
    Company,
    Party,
)
from myntos.domain.ledger.posting import (
    ORE,
    ZERO,
)
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.errors import SupplierInvoiceNotFoundError
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.lonn.models import PayrollRun, PayrollRunLine, PayrollRunStatus
from myntos.domain.mva import payments as mva_payments
from myntos.domain.mva.models import MvaFiling
from myntos.domain.mva.periods import UnknownPeriodError
from myntos.integrations import open_banking
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    PsuContext,
    ZtlApprovalResult,
    ZtlCancellationResult,
    ZtlClient,
    ZtlPayrollCancellationResult,
)

from ._common import (
    ACTIVE_CONSENT_STATUSES,
    FINAL_PAYMENT_STATUSES,
    ApproveInstructionsResult,
    CancelInstructionResult,
    PaymentLineInput,
    _aggregate_payroll_status,
    _dispatch_bank_webhook_best_effort,
    logger,
)
from ._common import (
    pkg_oslo_now as oslo_now,
)
from ._common import (
    pkg_utc_now as utc_now,
)
from .consents import get_company_consent
from .fx import (
    _build_fx_validation_payload,
    _require_progress_pdf_eligible,
    archive_payment_progress_pdf,
    download_payment_progress_pdf,
    validate_cross_border_payment_preflight,
)
from .gating import (
    record_completed_payment_fees,
    require_payment_fee_agreement,
    require_plan_access,
)
from .payments import (
    _resolve_active_consent_and_account,
    _validate_line_basic,
    initiate_payments,
)
from .sync import _bank_constraints_for_consent
from .timing import evaluate_cross_border_timing

__all__ = [
    "_build_fx_validation_payload",
    "_require_progress_pdf_eligible",
    "_sync_linked_batch_item_status",
    "approve_payment_instructions",
    "archive_payment_progress_pdf",
    "cancel_payment_instruction",
    "download_payment_progress_pdf",
    "get_payment_instruction",
    "list_payment_instructions",
    "refresh_fx_quote",
    "refresh_payment_instruction_status",
    "validate_cross_border_payment_preflight",
]

# --- Separate SCA Approval, Polling, Refresh Quote & Cancellation ---------------


async def list_payment_instructions(
    db: AsyncSession, *, company: Company, limit: int = 100
) -> list[BankPaymentInstruction]:
    return list(
        await db.scalars(
            select(BankPaymentInstruction)
            .where(BankPaymentInstruction.company_id == company.id)
            .order_by(BankPaymentInstruction.created_at.desc(), BankPaymentInstruction.id.desc())
            .limit(min(max(limit, 1), 200))
        )
    )


async def get_payment_instruction(
    db: AsyncSession, *, company: Company, instruction_id: int
) -> BankPaymentInstruction:
    row = await db.scalar(
        select(BankPaymentInstruction).where(
            BankPaymentInstruction.id == instruction_id,
            BankPaymentInstruction.company_id == company.id,
        )
    )
    if row is None:
        raise OpenBankingNotFoundError("Fant ikke betalingsinstruksjonen for dette selskapet.")
    return row


async def _recheck_underlying_obligations_for_approval(
    db: AsyncSession,
    *,
    company: Company,
    rows: Sequence[BankPaymentInstruction],
) -> None:
    """Re-verify linked supplier invoices, MVA filings, and payroll runs before BankID SCA.

    Between creating an ``Unsigned`` instruction and a human signing it in BankID
    (including retries or four-eyes second approval), the underlying bill may have
    been paid manually, reconciled from a bank statement, or reversed. Refuse SCA
    before money leaves the account.
    """
    requested_per_invoice: dict[int, tuple[Decimal, str]] = {}
    mva_filing_ids: set[int] = set()
    payroll_run_ids: set[int] = set()

    for row in rows:
        bitem = row.payment_batch_item
        supp_id = row.supplier_invoice_id or (
            bitem.supplier_invoice_id if bitem is not None else None
        )
        if supp_id is not None:
            prev_amt, _ = requested_per_invoice.get(supp_id, (ZERO, row.currency))
            requested_per_invoice[supp_id] = (prev_amt + row.amount.quantize(ORE), row.currency)
        if row.mva_filing_id is not None:
            mva_filing_ids.add(row.mva_filing_id)
        pr_id = row.payroll_run_id or (bitem.payroll_run_id if bitem is not None else None)
        if pr_id is not None:
            payroll_run_ids.add(pr_id)

    for inv_id, (req_amount, ccy) in requested_per_invoice.items():
        try:
            inv = await leverandor_service.get_supplier_invoice(
                db, company=company, supplier_invoice_id=inv_id
            )
        except SupplierInvoiceNotFoundError as err:
            raise OpenBankingConflictError(
                "Leverandørfakturaen finnes ikke lenger og kan ikke godkjennes i BankID."
            ) from err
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
        if req_amount > settlement.outstanding.quantize(ORE):
            raise OpenBankingConflictError(
                f"Betalingsbeløpet ({req_amount:.2f} {ccy}) overstiger gjenstående beløp "
                f"({settlement.outstanding:.2f} {ccy}) på leverandørfaktura {inv.invoice_number}."
            )

    if mva_filing_ids:
        filings = list(
            await db.scalars(
                select(MvaFiling).where(
                    MvaFiling.company_id == company.id,
                    MvaFiling.id.in_(sorted(mva_filing_ids)),
                )
            )
        )
        if filings:
            try:
                settled_map = await mva_payments.payments(db, company, filings)
            except UnknownPeriodError:
                settled_map = {}
            for filing in filings:
                mva_settled = settled_map.get(filing.id)
                if mva_settled is not None and mva_settled.paid_by is not None:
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


async def approve_payment_instructions(
    db: AsyncSession,
    *,
    company: Company,
    instruction_ids: Sequence[int],
    callback_url: str,
    psu: PsuContext,
    preferred_sca_method: str = "Redirect",
    fx_terms_accepted: bool = False,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> ApproveInstructionsResult:
    """Start BankID/SCA approval for persisted instructions (Tests #11-12, #22-23, #27, #29-34).

    Works identically for:
    - First approval of an ``Unsigned`` payment or basket.
    - Fresh retry after aborting BankID on desktop or mobile (Tests #12, #22, #23).
    - Second approver signing a ``CustomerActionRequired`` / ``PartlySigned`` four-eyes payment
      (Test #11).
    """
    await require_plan_access(db, company=company, now=now)
    await require_payment_fee_agreement(db, company=company)
    safe_callback = open_banking._validate_redirect_uri(callback_url)
    unique_ids = list(dict.fromkeys(instruction_ids))
    if not unique_ids:
        raise InvalidOpenBankingRequestError("Velg minst en betaling å godkjenne.")

    rows = list(
        await db.scalars(
            select(BankPaymentInstruction)
            .where(
                BankPaymentInstruction.company_id == company.id,
                BankPaymentInstruction.id.in_(unique_ids),
            )
            .options(selectinload(BankPaymentInstruction.payment_batch_item))
        )
    )
    if len(rows) != len(unique_ids):
        raise OpenBankingNotFoundError(
            "En eller flere av de valgte betalingene finnes ikke i dette selskapet."
        )

    kinds = {r.kind for r in rows}
    if BankPaymentKind.PAYROLL.value in kinds and len(kinds) > 1:
        raise InvalidOpenBankingRequestError(
            "Lønnsutbetalinger (norsk lønn) og vanlige/utenlandske betalinger "
            "må godkjennes i separate BankID-signeringer."
        )

    consent_ids = {r.consent_id for r in rows}
    if len(consent_ids) != 1 or None in consent_ids:
        raise InvalidOpenBankingRequestError(
            "Alle betalinger i samme godkjenning må tilhøre samme aktive banksamtykke."
        )
    consent = await get_company_consent(
        db, company=company, consent_id=next(iter(consent_ids)) or 0
    )
    if not consent.external_consent_id or consent.status not in ACTIVE_CONSENT_STATUSES:
        raise OpenBankingConsentRequiredError(
            "Banksamtykket er ikke lenger aktivt. Opprett nytt samtykke med BankID først."
        )

    ref_now = as_utc(now or utc_now())
    ext_ids: list[str] = []
    for row in rows:
        if not row.external_payment_id or row.status in FINAL_PAYMENT_STATUSES:
            raise OpenBankingConflictError(
                f"Betaling #{row.id} har status «{row.status}» og kan ikke godkjennes."
            )
        if row.kind == BankPaymentKind.CROSS_BORDER.value:
            if row.quote_expires_at is not None and as_utc(row.quote_expires_at) <= ref_now:
                raise OpenBankingConflictError(
                    "Valutakursen for utenlandsbetalingen har utløpt. "
                    "Trykk «Oppdater valutakurs» for å hente en ny kurs før du godkjenner."
                )
            if not fx_terms_accepted and not row.fx_terms_accepted:
                raise InvalidOpenBankingRequestError(
                    "Bekreft at du inngår en bindende valutakursavtale "
                    "(med kanselleringsgebyr ved kansellering) før du godkjenner "
                    "utenlandsbetalingen."
                )
        ext_ids.append(row.external_payment_id)

    await _recheck_underlying_obligations_for_approval(db, company=company, rows=rows)

    is_payroll = BankPaymentKind.PAYROLL.value in kinds
    approval: ZtlApprovalResult
    if is_payroll:
        approval = await client.approve_payroll(
            consent_id=consent.external_consent_id,
            psu=psu,
            payroll_ids=ext_ids,
            callback_url=safe_callback,
        )
    else:
        approval = await client.approve_payments(
            consent_id=consent.external_consent_id,
            psu=psu,
            payment_ids=ext_ids,
            callback_url=safe_callback,
            preferred_sca_method=preferred_sca_method,
        )

    now_ts = utc_now()
    for row in rows:
        row.external_approval_id = approval.approval_id[:128]
        row.approval_status = approval.status[:32]
        if approval.sca and approval.sca.url:
            row.approval_url = approval.sca.url[:1024]
        if fx_terms_accepted:
            row.fx_terms_accepted = True
        row.last_ztl_request_id = approval.ztl_request_id or row.last_ztl_request_id
        row.updated_at = now_ts
    await db.flush()

    return ApproveInstructionsResult(
        approval_id=approval.approval_id,
        status=approval.status,
        sca=approval.sca,
        instruction_ids=tuple(r.id for r in rows),
        ztl_request_id=approval.ztl_request_id,
    )


async def refresh_payment_instruction_status(
    db: AsyncSession,
    *,
    company: Company,
    instruction_id: int,
    psu: PsuContext | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> BankPaymentInstruction:
    """Poll ZTL for authoritative live status (Tests #11-14, #16, #22-23)."""
    row = await get_payment_instruction(db, company=company, instruction_id=instruction_id)
    if not row.external_payment_id:
        return row

    previous_status = row.status
    now_ts = utc_now()
    if row.kind == BankPaymentKind.PAYROLL.value:
        txs, req_id = await client.get_payroll_status(row.external_payment_id)
        existing = [dict(e) for e in (row.payroll_transactions_json or [])]
        by_e2e = {str(e.get("endToEndId")): e for e in existing}
        for t in txs:
            target = by_e2e.get(t.end_to_end_id)
            if target is not None:
                target["status"] = t.status
                target["statusReason"] = t.status_reason
                target["timestamp"] = t.timestamp.isoformat() if t.timestamp else None
            else:
                existing.append(
                    {
                        "endToEndId": t.end_to_end_id,
                        "status": t.status,
                        "statusReason": t.status_reason,
                        "timestamp": t.timestamp.isoformat() if t.timestamp else None,
                    }
                )
        row.payroll_transactions_json = existing
        flag_modified(row, "payroll_transactions_json")
        row.status = _aggregate_payroll_status(existing)
        reasons = [t.status_reason for t in txs if t.status_reason]
        row.status_reason = reasons[0] if reasons else None
        row.last_ztl_request_id = req_id or row.last_ztl_request_id
        row.last_status_at = now_ts
        row.updated_at = now_ts
    else:
        st = await client.get_payment_status(row.external_payment_id)
        row.status = st.status[:32]
        row.status_reason = st.status_reason
        row.status_reason_text = st.status_reason_text
        row.last_ztl_request_id = st.ztl_request_id or row.last_ztl_request_id
        row.last_status_at = st.timestamp or now_ts
        row.updated_at = now_ts

        # Optionally refresh approval status when user is actively present and approval started.
        if (
            psu is not None
            and row.external_approval_id
            and row.approval_status == "STARTED"
            and row.consent_id is not None
        ):
            try:
                consent = await get_company_consent(db, company=company, consent_id=row.consent_id)
                if consent.external_consent_id:
                    ap = await client.get_payment_approval_status(
                        consent_id=consent.external_consent_id,
                        approval_id=row.external_approval_id,
                        psu=psu,
                    )
                    row.approval_status = ap.status[:32]
            except Exception:
                logger.debug("Approval status lookup skipped for instruction %s", row.id)

        await _sync_linked_batch_item_status(db, row)

    await db.flush()
    await record_completed_payment_fees(db, row, occurred_at=row.last_status_at or now_ts)
    if row.status != previous_status:
        await _dispatch_bank_webhook_best_effort(
            db,
            company_id=company.id,
            event_type="bank.betaling_oppdatert",
            resource_type="bank_payment_instruction",
            resource_id=row.id,
            data={
                "instruction_id": row.id,
                "kind": row.kind,
                "status": row.status,
                "previous_status": previous_status,
                "status_reason": row.status_reason,
            },
        )
    return row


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


async def cancel_payment_instruction(
    db: AsyncSession,
    *,
    company: Company,
    instruction_id: int,
    callback_url: str,
    psu: PsuContext | None = None,
    preferred_sca_method: str = "Redirect",
    confirm_fx_cancellation_fee: bool = False,
    client: ZtlClient = ZTL_CLIENT,
) -> CancelInstructionResult:
    """Cancel an eligible ZTL payment or payroll (Tests #13, #31)."""
    await require_plan_access(db, company=company)
    safe_callback = open_banking._validate_redirect_uri(callback_url)
    row = await get_payment_instruction(db, company=company, instruction_id=instruction_id)
    if not row.external_payment_id:
        raise OpenBankingConflictError(
            "Betalingen har ingen ekstern betalings-ID og kan ikke kanselleres."
        )
    if row.status in FINAL_PAYMENT_STATUSES:
        raise OpenBankingConflictError(
            f"Betalingen har allerede sluttstatus «{row.status}» og kan ikke kanselleres."
        )
    if (
        (row.is_forward or (row.kind == BankPaymentKind.CROSS_BORDER.value and row.exchange_rate))
        and row.status != "Unsigned"
        and not confirm_fx_cancellation_fee
    ):
        raise OpenBankingConflictError(
            "Kansellering av en igangsatt termin- eller valutabetaling (FWD/FX) vil medføre "
            "kanselleringsgebyr. Bekreft gebyrvarselet for å gjennomføre kanselleringen."
        )

    if row.consent_id is None:
        raise OpenBankingConsentRequiredError("Betalingen mangler tilknyttet banksamtykke.")
    consent = await get_company_consent(db, company=company, consent_id=row.consent_id)
    if not consent.external_consent_id:
        raise OpenBankingConsentRequiredError("Banksamtykket mangler ekstern samtykke-ID.")

    now_ts = utc_now()
    if row.kind == BankPaymentKind.PAYROLL.value:
        pr_res: ZtlPayrollCancellationResult = await client.cancel_payroll(
            consent_id=consent.external_consent_id,
            payroll_id=row.external_payment_id,
            callback_url=safe_callback,
            psu=psu,
        )
        row.external_cancellation_id = pr_res.cancellation_id
        row.cancellation_status = pr_res.cancellation_request_status[:32]
        row.cancellation_url = (
            pr_res.sca.url[:1024] if pr_res.sca and pr_res.sca.url else row.cancellation_url
        )
        row.status = pr_res.current_payroll_status[:32]
        row.last_ztl_request_id = pr_res.ztl_request_id or row.last_ztl_request_id
        row.last_status_at = now_ts
        row.updated_at = now_ts
        await db.flush()
        return CancelInstructionResult(
            instruction=row,
            cancellation_request_status=pr_res.cancellation_request_status,
            sca=pr_res.sca,
            reason=pr_res.reason,
        )

    pay_res: ZtlCancellationResult = await client.cancel_payment(
        consent_id=consent.external_consent_id,
        payment_id=row.external_payment_id,
        callback_url=safe_callback,
        psu=psu,
        preferred_sca_method=preferred_sca_method,
    )
    row.external_cancellation_id = pay_res.cancellation_id
    row.cancellation_status = pay_res.cancellation_request_status[:32]
    row.cancellation_url = (
        pay_res.sca.url[:1024] if pay_res.sca and pay_res.sca.url else row.cancellation_url
    )
    row.status = pay_res.current_status.status[:32]
    row.status_reason = pay_res.current_status.status_reason
    row.status_reason_text = pay_res.current_status.status_reason_text
    row.last_ztl_request_id = pay_res.ztl_request_id or row.last_ztl_request_id
    row.last_status_at = pay_res.current_status.timestamp or now_ts
    row.updated_at = now_ts
    await _sync_linked_batch_item_status(db, row)
    await db.flush()
    return CancelInstructionResult(
        instruction=row,
        cancellation_request_status=pay_res.cancellation_request_status,
        sca=pay_res.sca,
        reason=pay_res.reason,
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


async def refresh_fx_quote(
    db: AsyncSession,
    *,
    company: Company,
    instruction_id: int,
    psu: PsuContext,
    creditor_street: str | None = None,
    creditor_building_number: str | None = None,
    creditor_city: str | None = None,
    creditor_post_code: str | None = None,
    user_id: int | None = None,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> BankPaymentInstruction:
    """Create a fresh cross-border quote after the countdown timer expires (Test #34)."""
    await require_plan_access(db, company=company, now=now)
    await require_payment_fee_agreement(db, company=company)
    old = await get_payment_instruction(db, company=company, instruction_id=instruction_id)
    if old.kind != BankPaymentKind.CROSS_BORDER.value:
        raise InvalidOpenBankingRequestError(
            "Kun utenlandsbetalinger har valutakurs som kan oppdateres."
        )
    if old.status not in {"Unsigned", "Failed", "Cancelled", "Rejected"}:
        raise OpenBankingConflictError(
            f"Betalingen har status «{old.status}» og kan ikke hente ny valutakurs."
        )

    (
        resolved_street,
        resolved_city,
        resolved_post_code,
    ) = await _resolve_creditor_address_for_refresh(
        db,
        company=company,
        old=old,
        creditor_street=creditor_street,
        creditor_city=creditor_city,
        creditor_post_code=creditor_post_code,
    )

    replacement_line = PaymentLineInput(
        creditor_name=old.creditor_name,
        creditor_account=old.creditor_account,
        amount=old.amount,
        due_date=old.due_date,
        currency=old.currency,
        creditor_country=old.creditor_country,
        creditor_bic=old.creditor_bic,
        message=old.message,
        purpose_code=old.purpose_code or "SUPP",
        creditor_street=resolved_street,
        creditor_building_number=creditor_building_number,
        creditor_city=resolved_city,
        creditor_post_code=resolved_post_code,
        payment_batch_item_id=old.payment_batch_item_id,
        supplier_invoice_id=old.supplier_invoice_id,
        mva_filing_id=old.mva_filing_id,
        payroll_run_id=old.payroll_run_id,
    )

    # Pre-validate the replacement locally before cancelling the old quote at
    # ZTL so an invalid address or weekend market closure never voids the old
    # instruction without a replacement.
    active_consent, active_source_acct = await _resolve_active_consent_and_account(
        db,
        company=company,
        connected_account_id=old.connected_account_id,
        consent_id=old.consent_id,
    )
    _, constraints = await _bank_constraints_for_consent(active_consent, client=client)
    _validate_line_basic(
        replacement_line,
        company=company,
        consent=active_consent,
        source_acct=active_source_acct,
        constraints=constraints,
        today=oslo_now(now).date(),
    )
    evaluate_cross_border_timing(replacement_line.due_date, now=now)

    # Attempt to cancel/void the old Unsigned FX payment at ZTL first so we do
    # not leave an orphaned live instruction upstream. If ZTL refuses
    # cancellation (for instance because an unsigned/expired quote cannot be
    # cancelled remotely), record that clearly on the old instruction and still
    # issue the fresh quote.
    local_cancel_err: Exception | None = None
    remote_cancel_note: str | None = None
    if old.status == "Unsigned" and old.external_payment_id and old.consent_id is not None:
        old_consent_ext_id: str | None = None
        try:
            old_consent = await get_company_consent(db, company=company, consent_id=old.consent_id)
            old_consent_ext_id = old_consent.external_consent_id
        except OpenBankingNotFoundError:
            old_consent_ext_id = None
        if old_consent_ext_id:
            cancel_callback = f"{get_settings().frontend_base_url.rstrip('/')}/betalinger/"
            try:
                cancel_res = await client.cancel_payment(
                    consent_id=old_consent_ext_id,
                    payment_id=old.external_payment_id,
                    callback_url=cancel_callback,
                    psu=psu,
                )
            except (
                InvalidOpenBankingRequestError,
                OpenBankingConflictError,
                OpenBankingNotFoundError,
                OpenBankingRemoteError,
                httpx.HTTPError,
            ) as cancel_err:
                logger.warning(
                    "Best-effort ZTL cancel of replaced unsigned FX instruction %s failed (%s)",
                    old.id,
                    type(cancel_err).__name__,
                )
                local_cancel_err = cancel_err
            else:
                now_ts = utc_now()
                old.external_cancellation_id = cancel_res.cancellation_id
                old.cancellation_status = cancel_res.cancellation_request_status[:32]
                if cancel_res.sca and cancel_res.sca.url:
                    old.cancellation_url = cancel_res.sca.url[:1024]
                old.last_ztl_request_id = cancel_res.ztl_request_id or old.last_ztl_request_id
                if cancel_res.cancellation_request_status == "AUTHORIZATION_REQUIRED":
                    remote_cancel_note = (
                        "Erstattet av ny valutakurs (kansellering krever bekreftelse i banken)"
                    )
                    old.error_detail = remote_cancel_note
                    old.updated_at = now_ts
                else:
                    old.status = "Cancelled"
                    old.error_detail = "Erstattet av ny valutakurs (kansellert hos ZTL)"
                    old.last_status_at = cancel_res.current_status.timestamp or now_ts
                    old.updated_at = now_ts
                    await db.commit()

    res = await initiate_payments(
        db,
        company=company,
        items=[replacement_line],
        psu=psu,
        connected_account_id=old.connected_account_id,
        consent_id=old.consent_id,
        payment_batch_id=old.payment_batch_id,
        user_id=user_id,
        exclude_instruction_id=old.id,
        now=now,
        client=client,
    )
    old_refreshed = await get_payment_instruction(db, company=company, instruction_id=old.id)
    if old_refreshed.status == "Unsigned":
        old_refreshed.status = "Cancelled"
        if local_cancel_err is not None:
            old_refreshed.cancellation_status = "LOCAL_ONLY"
            old_refreshed.error_code = type(local_cancel_err).__name__[:64]
            old_refreshed.error_detail = (
                "Erstattet av ny valutakurs (kun kansellert lokalt; "
                f"ZTL kunne ikke kansellere: {local_cancel_err})"
            )[:500]
        elif remote_cancel_note is not None:
            old_refreshed.error_detail = remote_cancel_note
        else:
            old_refreshed.cancellation_status = old_refreshed.cancellation_status or "LOCAL_ONLY"
            old_refreshed.error_detail = "Erstattet av ny valutakurs (kun kansellert lokalt)"
        old_refreshed.updated_at = utc_now()
    await db.flush()
    return res.instructions[0]
