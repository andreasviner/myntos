"""Separate SCA approval, payment polling, FX quote refresh, cancellation, PDFs, and preflight."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import flag_modified

from myntos.core.clock import as_utc
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingConsentRequiredError,
    OpenBankingNotFoundError,
)
from myntos.domain.bank.payment_models import (
    BankPaymentInstruction,
    BankPaymentKind,
    PaymentBatch,
    PaymentBatchStatus,
    PaymentItemStatus,
)
from myntos.domain.dokumentarkiv import service as dokumentarkiv_service
from myntos.domain.ledger.models import (
    Company,
    CompanyBankAccount,
)
from myntos.domain.ledger.posting import (
    ORE,
    ZERO,
)
from myntos.integrations import (
    open_banking,
    ztl,
)
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    PsuContext,
    ZtlApprovalResult,
    ZtlCancellationResult,
    ZtlClient,
    ZtlPayrollCancellationResult,
)
from myntos.storage.base import DocumentStorage

from ._common import (
    ACTIVE_CONSENT_STATUSES,
    FINAL_PAYMENT_STATUSES,
    ApproveInstructionsResult,
    CancelInstructionResult,
    FxValidationResult,
    PaymentLineInput,
    PaymentProgressPdfResult,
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
from .consents import (
    get_company_consent,
    get_connected_account,
)
from .gating import (
    record_completed_payment_fees,
    require_payment_fee_agreement,
    require_plan_access,
)
from .onboarding import (
    _resolve_company_orgnr,
    get_latest_onboarding,
)
from .payments import (
    _normalise_payment_account,
    _resolve_active_consent_and_account,
    initiate_payments,
)
from .timing import evaluate_cross_border_timing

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
            select(BankPaymentInstruction).where(
                BankPaymentInstruction.company_id == company.id,
                BankPaymentInstruction.id.in_(unique_ids),
            )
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
    if row.status in {"Completed", "Cancelled", "Rejected", "Failed"}:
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


async def refresh_fx_quote(
    db: AsyncSession,
    *,
    company: Company,
    instruction_id: int,
    psu: PsuContext,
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

    res = await initiate_payments(
        db,
        company=company,
        items=[
            PaymentLineInput(
                creditor_name=old.creditor_name,
                creditor_account=old.creditor_account,
                amount=old.amount,
                due_date=old.due_date,
                currency=old.currency,
                creditor_country=old.creditor_country,
                creditor_bic=old.creditor_bic,
                message=old.message,
                purpose_code=old.purpose_code or "SUPP",
                payment_batch_item_id=old.payment_batch_item_id,
                supplier_invoice_id=old.supplier_invoice_id,
                mva_filing_id=old.mva_filing_id,
                payroll_run_id=old.payroll_run_id,
            )
        ],
        psu=psu,
        connected_account_id=old.connected_account_id,
        consent_id=old.consent_id,
        payment_batch_id=old.payment_batch_id,
        user_id=user_id,
        now=now,
        client=client,
    )
    if old.status == "Unsigned":
        old.status = "Cancelled"
        old.error_detail = "Erstattet av ny valutakurs"
        old.updated_at = utc_now()
    await db.flush()
    return res.instructions[0]


def _require_progress_pdf_eligible(instr: BankPaymentInstruction) -> str:
    """Validate that a payment instruction has a downloadable ZTL FX progress PDF."""
    if not instr.external_payment_id:
        raise OpenBankingConflictError(
            "Betalingen mangler ekstern betalings-ID hos ZTL og har ikke betalingsbevis."
        )
    if instr.kind != BankPaymentKind.CROSS_BORDER.value:
        raise OpenBankingConflictError(
            "Betalingsbevis (PDF) fra ZTL er kun tilgjengelig for utenlandsbetalinger (FX)."
        )
    if instr.status not in {"InProgress", "Completed"}:
        raise OpenBankingConflictError(
            "Betalingsbevis (PDF) er kun tilgjengelig når utenlandsbetalingen har status "
            f"«InProgress» eller «Completed» (nåværende status: «{instr.status}»)."
        )
    return instr.external_payment_id


async def download_payment_progress_pdf(
    db: AsyncSession,
    *,
    company: Company,
    instruction_id: int,
    client: ZtlClient = ZTL_CLIENT,
) -> PaymentProgressPdfResult:
    """Download the ZTL FX payment progress proof PDF for a cross-border instruction."""
    instr = await get_payment_instruction(db, company=company, instruction_id=instruction_id)
    external_id = _require_progress_pdf_eligible(instr)
    pdf_bytes, req_id = await client.get_payment_progress_pdf(external_id)
    safe_e2e = re.sub(
        r"[^A-Za-z0-9._-]+", "-", (instr.end_to_end_id or str(instr.id)).strip()
    ).strip("-") or str(instr.id)
    filename = f"betalingsbevis-{safe_e2e}.pdf"
    if req_id:
        instr.last_ztl_request_id = req_id
        await db.flush()
    return PaymentProgressPdfResult(
        instruction=instr,
        pdf_bytes=pdf_bytes,
        filename=filename,
        ztl_request_id=req_id,
    )


async def archive_payment_progress_pdf(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    instruction_id: int,
    user_id: int | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> tuple[dokumentarkiv_service.DocumentView, BankPaymentInstruction, str | None]:
    """Download a ZTL FX payment proof PDF and store it in the company's dokumentarkiv."""
    downloaded = await download_payment_progress_pdf(
        db, company=company, instruction_id=instruction_id, client=client
    )
    instr = downloaded.instruction
    title = (
        f"Betalingsbevis {instr.creditor_name} "
        f"({instr.amount:.2f} {instr.currency}, {instr.due_date.isoformat()})"
    )[:200]
    doc = await dokumentarkiv_service.upload_document(
        db,
        storage,
        company=company,
        content=downloaded.pdf_bytes,
        filename=downloaded.filename,
        title=title,
        party_id=None,
        loan_id=None,
        contract_id=None,
        uploaded_by_user_id=user_id,
    )
    view = await dokumentarkiv_service.describe(db, company=company, document_id=doc.id)
    return view, instr, downloaded.ztl_request_id


def _build_fx_validation_payload(
    *,
    company: Company,
    orgnr: str,
    src_bban: str,
    src_bic: str,
    src_currency: str,
    item: PaymentLineInput,
    end_to_end_id: str,
    bic_context: str | None = None,
) -> dict[str, Any]:
    """Build a ZTL ``QuoteRequest`` payload for ``POST /api/fx/payments/validate``."""
    to_type, to_val = _normalise_payment_account(
        item.creditor_account,
        country_code=item.creditor_country,
        bic_context=bic_context,
    )
    to_acct: dict[str, Any]
    if to_type == "iban":
        to_acct = {"iban": to_val}
        if item.creditor_bic:
            to_acct["bic"] = item.creditor_bic.strip().upper()
    else:
        if not item.creditor_bic:
            raise InvalidOpenBankingRequestError(
                "Utenlandsbetaling uten IBAN krever mottakerens BIC/SWIFT-kode."
            )
        to_acct = {
            "bban": to_val,
            "bic": item.creditor_bic.strip().upper(),
        }
        if item.clearing_code:
            to_acct["clearingCode"] = item.clearing_code.strip()

    from_addr = {
        "streetName": (company.address_line or "Storgata")[:70],
        "buildingNumber": "1",
        "city": (company.city or "Oslo")[:35],
        "postCode": (company.postal_code or "0150")[:16],
        "country": "NO",
    }
    to_addr = {
        "streetName": (item.creditor_street or "Main Street")[:70],
        "buildingNumber": (item.creditor_building_number or "1")[:16],
        "city": (item.creditor_city or "City")[:35],
        "postCode": (item.creditor_post_code or "1000")[:16],
        "country": item.creditor_country.strip().upper(),
    }

    remit: dict[str, Any] = {
        "unstructured": (item.message or item.kid or "Payment")[:140],
    }
    if item.kid and item.kid.strip():
        remit["structured"] = item.kid.strip()[:35]
    if item.regulatory_reporting_code or item.regulatory_reporting_info:
        add_info: list[dict[str, str]] = []
        if item.regulatory_reporting_code:
            add_info.append({"type": "Purpose", "value": item.regulatory_reporting_code.strip()})
        if item.regulatory_reporting_info:
            add_info.append(
                {"type": "Reason", "value": item.regulatory_reporting_info.strip()[:140]}
            )
        remit["additionalInformation"] = add_info

    return {
        "metadata": {
            "organizationCountryCode": "NO",
            "organizationNumber": orgnr,
            "endToEndId": end_to_end_id,
        },
        "from": {
            "bban": src_bban,
            "bic": src_bic,
            "contactInformation": {
                "name": (company.name or "Selskap")[:70],
                "address": from_addr,
            },
            "currency": src_currency.strip().upper(),
            "country": "NO",
        },
        "to": {
            "account": to_acct,
            "contactInformation": {
                "name": item.creditor_name.strip()[:70],
                "address": to_addr,
            },
        },
        "amount": {
            "amount": f"{item.amount.quantize(ORE):.2f}",
            "currency": item.currency.strip().upper(),
        },
        "dueDate": item.due_date.isoformat(),
        "remittanceInformation": remit,
    }


async def validate_cross_border_payment_preflight(
    db: AsyncSession,
    *,
    company: Company,
    item: PaymentLineInput,
    connected_account_id: int | None = None,
    consent_id: int | None = None,
    allow_psd2_account_lookup: bool = True,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> FxValidationResult:
    """Validate a cross-border FX payment against local cutoff rules and ZTL before initiation."""
    await require_plan_access(db, company=company, now=now)
    src_bban = ""
    src_bic = ""
    src_currency = "NOK"
    bic_context: str | None = None

    if allow_psd2_account_lookup:
        if connected_account_id is not None:
            acct = await get_connected_account(
                db, company=company, connected_account_id=connected_account_id
            )
            src_bban = re.sub(r"[\s.-]+", "", acct.bban or "")
            src_bic = (
                (acct.bic or (acct.consent.bic if acct.consent else None) or "").strip().upper()
            )
            src_currency = (acct.currency or "NOK").strip().upper()
            bic_context = acct.consent.bic if acct.consent else acct.bic
        elif consent_id is not None:
            consent = await get_company_consent(db, company=company, consent_id=consent_id)
            bic_context = consent.bic
            acct_row = next(iter(consent.connected_accounts), None)
            if acct_row is not None:
                src_bban = re.sub(r"[\s.-]+", "", acct_row.bban or "")
                src_bic = (acct_row.bic or consent.bic or "").strip().upper()
                src_currency = (acct_row.currency or "NOK").strip().upper()
            else:
                src_bic = (consent.bic or "").strip().upper()
        else:
            try:
                consent, acct = await _resolve_active_consent_and_account(db, company=company)
                src_bban = re.sub(r"[\s.-]+", "", acct.bban or "")
                src_bic = (acct.bic or consent.bic or "").strip().upper()
                src_currency = (acct.currency or "NOK").strip().upper()
                bic_context = consent.bic
            except OpenBankingConsentRequiredError:
                pass

    if not src_bban or not src_bic:
        primary_ba = await db.scalar(
            select(CompanyBankAccount)
            .where(CompanyBankAccount.company_id == company.id)
            .order_by(CompanyBankAccount.is_primary.desc(), CompanyBankAccount.id.asc())
            .limit(1)
        )
        if primary_ba is not None:
            src_bban = src_bban or re.sub(r"[\s.-]+", "", primary_ba.account or "")
            src_bic = src_bic or (primary_ba.bic or "").strip().upper()
            src_currency = (primary_ba.currency or src_currency or "NOK").strip().upper()

    if not src_bban or not src_bic:
        raise InvalidOpenBankingRequestError(
            "Utenlandsbetaling krever at avsenderkontoen har både BBAN og BIC."
        )

    latest_ob = (
        await get_latest_onboarding(db, company=company)
        if ztl.resolve_environment() == "sandbox"
        else None
    )
    orgnr_override = latest_ob.organization_number if latest_ob is not None else None
    orgnr = _resolve_company_orgnr(
        company, organization_number_override=orgnr_override, country_code="NO"
    )

    local_errors: list[str] = []
    warnings: list[str] = []
    is_forward = False
    today = oslo_now(now).date()

    if not item.creditor_name.strip():
        local_errors.append("Mottakers navn mangler.")
    if item.amount <= ZERO:
        local_errors.append("Betalingsbeløpet må være større enn null.")
    if item.due_date < today:
        local_errors.append(
            "Forfallsdato kan ikke ligge tilbake i tid. Velg dagens dato eller senere."
        )
    else:
        try:
            is_forward, fx_notices = evaluate_cross_border_timing(item.due_date, now=now)
            warnings.extend(fx_notices)
        except InvalidOpenBankingRequestError as err:
            local_errors.append(str(err))

    e2e = (item.end_to_end_id or f"VAL-{uuid.uuid4().hex[:16].upper()}")[:35]
    try:
        payload = _build_fx_validation_payload(
            company=company,
            orgnr=orgnr,
            src_bban=src_bban,
            src_bic=src_bic,
            src_currency=src_currency,
            item=item,
            end_to_end_id=e2e,
            bic_context=bic_context,
        )
    except InvalidOpenBankingRequestError as err:
        local_errors.append(str(err))
        return FxValidationResult(
            valid=False,
            errors=tuple(local_errors),
            warnings=tuple(warnings),
            is_forward=is_forward,
            ztl_request_id=None,
        )

    if local_errors:
        return FxValidationResult(
            valid=False,
            errors=tuple(local_errors),
            warnings=tuple(warnings),
            is_forward=is_forward,
            ztl_request_id=None,
        )

    valid, remote_errors, req_id = await client.validate_fx_payment(payload)
    return FxValidationResult(
        valid=valid,
        errors=tuple(remote_errors),
        warnings=tuple(warnings),
        is_forward=is_forward,
        ztl_request_id=req_id,
    )
