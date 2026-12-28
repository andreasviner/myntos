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
)
from myntos.domain.bank.service import _cut
from myntos.domain.ledger.models import Company
from myntos.integrations import ztl

from ._common import (
    FINAL_PAYMENT_STATUSES,
    WebhookHandlingResult,
    _aggregate_payroll_status,
    _dispatch_bank_webhook_best_effort,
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
    event_id = str(payload.get("id") or "").strip()
    event_type = str(payload.get("type") or event_header or "unknown").strip()
    if event_type == "webhook.test":
        return WebhookHandlingResult(duplicate=False, event_type=event_type, updated=False)

    if not event_id:
        event_id = delivery_id or f"anon-{uuid.uuid4().hex}"

    occurred_at = ztl._parse_datetime(payload.get("occurredAt"))
    data_raw = payload.get("data")
    data: dict[str, Any] = data_raw if isinstance(data_raw, dict) else {}
    resource_id = (
        str(
            data.get("paymentId")
            or data.get("payrollId")
            or data.get("onboardingId")
            or data.get("fxPaymentId")
            or ""
        ).strip()
        or None
    )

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
        delivery_id=_cut(delivery_id, 128),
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
    new_status = str(data.get("status") or "").strip()

    if event_type.startswith("ONBOARDING_STATUS") and resource_id and new_status:
        ob = await db.scalar(
            select(BankOnboarding)
            .join(Company, Company.id == BankOnboarding.company_id)
            .where(
                BankOnboarding.external_onboarding_id == resource_id,
                BankOnboarding.status != "Cancelled",
                Company.closed_at.is_(None),
            )
            .order_by(BankOnboarding.id.desc())
            .limit(1)
        )
        if (
            ob is not None
            and ob.status not in ("Cancelled", "Rejected")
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
        instr = await db.scalar(
            select(BankPaymentInstruction)
            .join(Company, Company.id == BankPaymentInstruction.company_id)
            .where(
                BankPaymentInstruction.external_payment_id == resource_id,
                Company.closed_at.is_(None),
            )
            .order_by(BankPaymentInstruction.id.desc())
            .limit(1)
        )
        if (
            instr is not None
            and instr.status not in FINAL_PAYMENT_STATUSES
            and (
                instr.last_status_at is None
                or (occurred_at is not None and as_utc(occurred_at) >= as_utc(instr.last_status_at))
            )
        ):
            previous_status = instr.status
            instr.status = new_status[:32]
            if data.get("statusReason") is not None:
                instr.status_reason = str(data["statusReason"]).strip()[:64] or None
            if data.get("statusReasonText") is not None:
                instr.status_reason_text = str(data["statusReasonText"]).strip()[:500] or None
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
        instr = await db.scalar(
            select(BankPaymentInstruction)
            .join(Company, Company.id == BankPaymentInstruction.company_id)
            .where(
                BankPaymentInstruction.external_payment_id == resource_id,
                BankPaymentInstruction.kind == BankPaymentKind.PAYROLL.value,
                Company.closed_at.is_(None),
            )
            .order_by(BankPaymentInstruction.id.desc())
            .limit(1)
        )
        if instr is not None and instr.status not in FINAL_PAYMENT_STATUSES:
            previous_status = instr.status
            e2e = str(data.get("endToEndId") or "").strip()
            txs = [dict(e) for e in (instr.payroll_transactions_json or [])]
            matched = False
            for entry in txs:
                if e2e and str(entry.get("endToEndId")) == e2e:
                    matched = True
                    if str(entry.get("status") or "") in FINAL_PAYMENT_STATUSES:
                        break
                    prev_ts = ztl._parse_datetime(entry.get("timestamp"))
                    if prev_ts is None or (
                        occurred_at is not None and as_utc(occurred_at) >= as_utc(prev_ts)
                    ):
                        entry["status"] = new_status[:32]
                        entry["timestamp"] = (occurred_at or utc_now()).isoformat()
                        updated = True
                    break
            if not matched and not txs and e2e:
                txs.append(
                    {
                        "endToEndId": e2e,
                        "status": new_status[:32],
                        "statusReason": None,
                        "timestamp": (occurred_at or utc_now()).isoformat(),
                    }
                )
                updated = True
            if updated:
                instr.payroll_transactions_json = txs
                flag_modified(instr, "payroll_transactions_json")
                instr.status = _aggregate_payroll_status(txs)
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
