"""Idempotent inbound ZTL webhook processing."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from myntos.core.clock import as_utc
from myntos.domain.bank.payment_models import (
    BankOnboarding,
    BankPaymentInstruction,
    BankPaymentKind,
    BankWebhookEvent,
    OpenBankingProviderCode,
    PaymentBatch,
)
from myntos.domain.bank.service import _cut
from myntos.domain.ledger.models import Company
from myntos.integrations import ztl

from ._approval_helpers import _is_stale_payment_status
from ._common import (
    FINAL_ONBOARDING_STATUSES,
    FINAL_PAYMENT_STATUSES,
    WebhookHandlingResult,
    _aggregate_payroll_status,
    _dispatch_bank_webhook_best_effort,
    _strip_nul,
)
from ._common import (
    pkg_utc_now as utc_now,
)
from .approvals import _sync_linked_batch_item_status
from .gating import record_completed_payment_fees

# --- Inbound ZTL Webhooks -------------------------------------------------------


async def process_ztl_webhook_event(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    delivery_id: str | None = None,
    event_header: str | None = None,
) -> WebhookHandlingResult:
    """Idempotently persist and apply one verified ZTL webhook event.

    Uses ``event_id`` as idempotency key and compares ``occurredAt`` against
    stored ``last_status_at`` so delayed out-of-order deliveries never overwrite
    a newer status. Tolerates unknown future event types gracefully.
    """
    clean_delivery_id = _strip_nul(delivery_id)
    clean_event_header = _strip_nul(event_header)
    event_id = (_strip_nul(str(payload.get("id") or "")) or "").strip()
    event_type = (
        _strip_nul(str(payload.get("type") or clean_event_header or "unknown")) or ""
    ).strip()
    if event_type == "webhook.test":
        return WebhookHandlingResult(duplicate=False, event_type=event_type, updated=False)

    if not event_id:
        event_id = (clean_delivery_id or "").strip() or f"anon-{uuid.uuid4().hex}"

    occurred_at = ztl._parse_datetime(payload.get("occurredAt"))
    data_raw = payload.get("data")
    data: dict[str, Any] = data_raw if isinstance(data_raw, dict) else {}
    resource_id = (
        _strip_nul(
            str(
                data.get("paymentId")
                or data.get("payrollId")
                or data.get("onboardingId")
                or data.get("fxPaymentId")
                or ""
            )
        )
        or ""
    ).strip() or None

    existing = await db.scalar(
        select(BankWebhookEvent).where(
            BankWebhookEvent.provider == OpenBankingProviderCode.ZTL.value,
            BankWebhookEvent.event_id == event_id[:128],
        )
    )
    if existing is not None:
        return WebhookHandlingResult(
            duplicate=True,
            event_type=event_type,
            updated=False,
            resource_id=existing.resource_id,
        )

    event_row = BankWebhookEvent(
        provider=OpenBankingProviderCode.ZTL.value,
        event_id=event_id[:128],
        delivery_id=_cut(clean_delivery_id, 128),
        event_type=event_type[:64],
        resource_id=_cut(resource_id, 128),
        occurred_at=occurred_at,
        received_at=utc_now(),
        processed=False,
    )
    try:
        async with db.begin_nested():
            db.add(event_row)
            await db.flush()
    except IntegrityError:
        return WebhookHandlingResult(
            duplicate=True,
            event_type=event_type,
            updated=False,
            resource_id=resource_id,
        )

    updated = False
    new_status = (_strip_nul(str(data.get("status") or "")) or "").strip()

    if event_type.startswith("ONBOARDING_STATUS") and resource_id and new_status:
        ob = await db.scalar(
            select(BankOnboarding)
            .where(
                BankOnboarding.external_onboarding_id == resource_id,
                BankOnboarding.status != "Cancelled",
                BankOnboarding.company_id.in_(
                    select(Company.id).where(Company.closed_at.is_(None))
                ),
            )
            .order_by(BankOnboarding.id.desc())
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            ob is not None
            and ob.status not in FINAL_ONBOARDING_STATUSES
            and (
                ob.last_checked_at is None
                or (occurred_at is not None and as_utc(occurred_at) >= as_utc(ob.last_checked_at))
            )
        ):
            ob.status = new_status[:32]
            ob.last_checked_at = occurred_at or utc_now()
            ob.updated_at = utc_now()
            updated = True

    elif event_type.startswith("PAYMENT_STATUS") and resource_id and new_status:
        instr_meta = (
            await db.execute(
                select(
                    BankPaymentInstruction.id,
                    BankPaymentInstruction.company_id,
                    BankPaymentInstruction.payment_batch_id,
                )
                .where(
                    BankPaymentInstruction.external_payment_id == resource_id,
                    BankPaymentInstruction.company_id.in_(
                        select(Company.id).where(Company.closed_at.is_(None))
                    ),
                )
                .order_by(BankPaymentInstruction.id.desc())
                .limit(1)
            )
        ).one_or_none()
        instr: BankPaymentInstruction | None = None
        if instr_meta is not None:
            instr_id, instr_company_id, instr_batch_id = instr_meta
            # Canonical lock order: PaymentBatch (when set) -> BankPaymentInstruction.
            if instr_batch_id is not None:
                await db.execute(
                    select(PaymentBatch.id)
                    .where(
                        PaymentBatch.id == instr_batch_id,
                        PaymentBatch.company_id == instr_company_id,
                    )
                    .with_for_update()
                )
            instr = await db.scalar(
                select(BankPaymentInstruction)
                .where(
                    BankPaymentInstruction.id == instr_id,
                    BankPaymentInstruction.company_id == instr_company_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        if (
            instr is not None
            and instr.status not in FINAL_PAYMENT_STATUSES
            and not _is_stale_payment_status(
                instr.status,
                new_status[:32],
                current_at=instr.last_status_at,
                incoming_at=occurred_at,
            )
            and (
                instr.last_status_at is None
                or (occurred_at is not None and as_utc(occurred_at) >= as_utc(instr.last_status_at))
            )
        ):
            previous_status = instr.status
            instr.status = new_status[:32]
            if data.get("statusReason") is not None:
                instr.status_reason = (_strip_nul(str(data["statusReason"])) or "").strip()[
                    :64
                ] or None
            if data.get("statusReasonText") is not None:
                instr.status_reason_text = (
                    _strip_nul(str(data["statusReasonText"])) or ""
                ).strip()[:500] or None
            instr.last_status_at = occurred_at or utc_now()
            instr.updated_at = utc_now()
            await _sync_linked_batch_item_status(db, instr)
            await record_completed_payment_fees(
                db, instr, occurred_at=occurred_at or instr.last_status_at
            )
            updated = True
            if instr.status != previous_status:
                await _dispatch_bank_webhook_best_effort(
                    db,
                    company_id=instr.company_id,
                    event_type="bank.betaling_oppdatert",
                    resource_type="bank_payment_instruction",
                    resource_id=instr.id,
                    data={
                        "instruction_id": instr.id,
                        "kind": instr.kind,
                        "status": instr.status,
                        "previous_status": previous_status,
                        "status_reason": instr.status_reason,
                    },
                )

    elif event_type.startswith("PAYROLL_STATUS") and resource_id and new_status:
        pr_meta = (
            await db.execute(
                select(
                    BankPaymentInstruction.id,
                    BankPaymentInstruction.company_id,
                    BankPaymentInstruction.payment_batch_id,
                )
                .where(
                    BankPaymentInstruction.external_payment_id == resource_id,
                    BankPaymentInstruction.kind == BankPaymentKind.PAYROLL.value,
                    BankPaymentInstruction.company_id.in_(
                        select(Company.id).where(Company.closed_at.is_(None))
                    ),
                )
                .order_by(BankPaymentInstruction.id.desc())
                .limit(1)
            )
        ).one_or_none()
        instr = None
        if pr_meta is not None:
            pr_id, pr_company_id, pr_batch_id = pr_meta
            if pr_batch_id is not None:
                await db.execute(
                    select(PaymentBatch.id)
                    .where(
                        PaymentBatch.id == pr_batch_id,
                        PaymentBatch.company_id == pr_company_id,
                    )
                    .with_for_update()
                )
            instr = await db.scalar(
                select(BankPaymentInstruction)
                .where(
                    BankPaymentInstruction.id == pr_id,
                    BankPaymentInstruction.company_id == pr_company_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        if instr is not None and instr.status not in FINAL_PAYMENT_STATUSES:
            previous_status = instr.status
            e2e = (_strip_nul(str(data.get("endToEndId") or "")) or "").strip()
            txs = [dict(e) for e in (instr.payroll_transactions_json or [])]
            matched = False
            for entry in txs:
                if e2e and str(entry.get("endToEndId")) == e2e:
                    matched = True
                    cur_entry_status = str(entry.get("status") or "")
                    if cur_entry_status in FINAL_PAYMENT_STATUSES:
                        break
                    prev_ts = ztl._parse_datetime(entry.get("timestamp"))
                    if not _is_stale_payment_status(
                        cur_entry_status,
                        new_status[:32],
                        current_at=prev_ts,
                        incoming_at=occurred_at,
                    ) and (
                        prev_ts is None
                        or (occurred_at is not None and as_utc(occurred_at) >= as_utc(prev_ts))
                    ):
                        entry["status"] = new_status[:32]
                        if data.get("statusReason") is not None:
                            entry["statusReason"] = (
                                _strip_nul(str(data["statusReason"])) or ""
                            ).strip()[:64] or None
                        entry["timestamp"] = (occurred_at or utc_now()).isoformat()
                        updated = True
                    break
            if not matched and not txs and e2e:
                txs.append(
                    {
                        "endToEndId": e2e,
                        "status": new_status[:32],
                        "statusReason": (
                            (_strip_nul(str(data["statusReason"])) or "").strip()[:64] or None
                            if data.get("statusReason") is not None
                            else None
                        ),
                        "timestamp": (occurred_at or utc_now()).isoformat(),
                    }
                )
                updated = True
            if updated:
                instr.payroll_transactions_json = txs
                flag_modified(instr, "payroll_transactions_json")
                next_agg = _aggregate_payroll_status(txs)
                if not _is_stale_payment_status(instr.status, next_agg):
                    instr.status = next_agg
                    reasons = [str(e["statusReason"]) for e in txs if e.get("statusReason")]
                    if reasons:
                        instr.status_reason = reasons[0][:64]
                instr.last_status_at = occurred_at or utc_now()
                instr.updated_at = utc_now()
                await record_completed_payment_fees(
                    db, instr, occurred_at=occurred_at or instr.last_status_at
                )
                if instr.status != previous_status:
                    await _dispatch_bank_webhook_best_effort(
                        db,
                        company_id=instr.company_id,
                        event_type="bank.betaling_oppdatert",
                        resource_type="bank_payment_instruction",
                        resource_id=instr.id,
                        data={
                            "instruction_id": instr.id,
                            "kind": instr.kind,
                            "status": instr.status,
                            "previous_status": previous_status,
                            "status_reason": instr.status_reason,
                        },
                    )

    event_row.processed = True
    await db.flush()
    return WebhookHandlingResult(
        duplicate=False,
        event_type=event_type,
        updated=updated,
        resource_id=resource_id,
    )
