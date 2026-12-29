"""Payment and payout blocking guards backed by per-company attestering rules."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.attestering.errors import ApprovalRequiredBeforePaymentError
from myntos.domain.attestering.models import (
    AttesteringRequest,
    AttesteringRule,
    DocumentKind,
    RequestStatus,
    RuleDocumentKind,
    StepAction,
)
from myntos.domain.attestering.service.eligibility import (
    effective_rules_list,
    steps_satisfy_rules,
)
from myntos.domain.attestering.service.rules import _active_member_roles
from myntos.domain.ledger.models import Company
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.reise.models import TravelClaim

if TYPE_CHECKING:
    from myntos.domain.attestering.service.rules import EffectiveRuleMatch


def normalize_approval_bank_account(raw: str | None) -> str | None:
    """Normalize a BBAN or IBAN into a canonical uppercase comparison key.

    Unwraps 15-character Norwegian IBANs (``NO`` + 2 check digits + 11-digit
    BBAN) to their 11-digit BBAN so formatting differences (dots, spaces, or
    IBAN vs BBAN for the same Norwegian account) compare equal while any actual
    account substitution is rejected.
    """
    if not raw:
        return None
    cleaned = re.sub(r"[\s.-]+", "", raw.strip().upper())
    if not cleaned:
        return None
    if len(cleaned) == 15 and cleaned.startswith("NO") and cleaned[2:].isdigit():
        return cleaned[4:]
    return cleaned[:64]


async def assert_supplier_invoice_approved_for_payment(
    db: AsyncSession,
    company: Company,
    invoice: SupplierInvoice,
    *,
    payment_account: str | None = None,
    evaluate_rules_fn: Callable[..., Awaitable[AttesteringRule | None]],
    evaluate_effective_rules_fn: Callable[..., Awaitable[EffectiveRuleMatch | None]] | None = None,
) -> None:
    """Refuse paying ``invoice`` when an active blocking rule matches without approval.

    Also verifies that the creditor bank account being paid matches the
    ``approved_bank_account`` snapshotted on the latest approved
    :class:`AttesteringRequest`, preventing post-approval bank account
    substitution.
    """
    if invoice.is_credit_note:
        return

    has_blocking_rule = await db.scalar(
        select(AttesteringRule.id)
        .where(
            AttesteringRule.company_id == company.id,
            AttesteringRule.active.is_(True),
            AttesteringRule.block_payment_until_approved.is_(True),
            AttesteringRule.document_kind.in_(
                (RuleDocumentKind.ALLE.value, RuleDocumentKind.LEVERANDORFAKTURA.value)
            ),
        )
        .limit(1)
    )
    if has_blocking_rule is None:
        return

    if "transaction" in sa_inspect(invoice).unloaded:
        invoice = await leverandor_service.get_supplier_invoice(
            db, company=company, supplier_invoice_id=invoice.id
        )

    dim_ids = sorted(
        {
            dim_id
            for line in leverandor_service.lines_of(invoice)
            for dim_id in line.dimension_value_ids
        }
    )
    invoice_amount = leverandor_service.effective_nok_gross(invoice)
    matched: AttesteringRule | None
    effective: EffectiveRuleMatch | None = None
    if evaluate_effective_rules_fn is not None:
        effective = await evaluate_effective_rules_fn(
            db,
            company,
            document_kind=DocumentKind.LEVERANDORFAKTURA,
            amount=invoice_amount,
            party_id=invoice.party_id,
            dimension_value_ids=dim_ids,
        )
        if effective is None or not effective.block_payment_until_approved:
            return
        matched = effective.blocking_rule or effective.primary_rule
    else:
        matched = await evaluate_rules_fn(
            db,
            company,
            document_kind=DocumentKind.LEVERANDORFAKTURA,
            amount=invoice_amount,
            party_id=invoice.party_id,
            dimension_value_ids=dim_ids,
        )
        if matched is None or not matched.block_payment_until_approved:
            return

    approved = await db.scalar(
        select(AttesteringRequest)
        .options(selectinload(AttesteringRequest.steps))
        .where(
            AttesteringRequest.company_id == company.id,
            AttesteringRequest.document_kind == DocumentKind.LEVERANDORFAKTURA.value,
            AttesteringRequest.document_id == invoice.id,
            AttesteringRequest.status == RequestStatus.GODKJENT.value,
            AttesteringRequest.amount == invoice_amount,
        )
        .order_by(AttesteringRequest.decided_at.desc(), AttesteringRequest.id.desc())
        .limit(1)
    )
    if approved is None:
        raise ApprovalRequiredBeforePaymentError(
            f"leverandørfaktura {invoice.invoice_number} krever godkjent attestering før betaling "
            f"(regel «{matched.name}»). Send fakturaen til attestering og få den godkjent først"
        )

    # Re-verify recorded approval steps against the current strictest rule union
    # so adding a stricter OWNER, designated-approver, or 2-approver rule after
    # an earlier lenient approval cannot be bypassed.
    required_rules = effective_rules_list(effective, matched)
    approved_actors = [
        step.actor_user_id
        for step in approved.steps
        if step.action == StepAction.GODKJENT.value and step.actor_user_id is not None
    ]
    active_member_roles = await _active_member_roles(db, company)
    if not steps_satisfy_rules(required_rules, approved_actors, active_member_roles):
        raise ApprovalRequiredBeforePaymentError(
            f"leverandørfaktura {invoice.invoice_number} krever godkjent attestering før betaling "
            f"(regel «{matched.name}»). Send fakturaen til attestering og få den godkjent først"
        )

    norm_approved = normalize_approval_bank_account(approved.approved_bank_account)
    if payment_account is not None:
        norm_payment = normalize_approval_bank_account(payment_account)
        if norm_payment is None:
            raise ApprovalRequiredBeforePaymentError(
                f"kontonummeret for betaling av leverandørfaktura {invoice.invoice_number} "
                f"stemmer ikke med det attesterte kontonummeret (regel «{matched.name}»). "
                "Fakturaen må attesteres på nytt før betaling"
            )
        if norm_approved is None:
            raise ApprovalRequiredBeforePaymentError(
                f"leverandørfaktura {invoice.invoice_number} ble attestert uten kontonummer "
                f"og må attesteres på nytt med kontonummer før betaling "
                f"(regel «{matched.name}»)"
            )
        if norm_approved != norm_payment:
            raise ApprovalRequiredBeforePaymentError(
                f"kontonummeret for betaling av leverandørfaktura {invoice.invoice_number} "
                f"stemmer ikke med det attesterte kontonummeret (regel «{matched.name}»). "
                "Fakturaen må attesteres på nytt før betaling"
            )
    else:
        norm_invoice_acct = normalize_approval_bank_account(invoice.supplier_bank_account)
        if (
            norm_approved is not None
            and norm_invoice_acct is not None
            and norm_approved != norm_invoice_acct
        ):
            raise ApprovalRequiredBeforePaymentError(
                f"kontonummeret på leverandørfaktura {invoice.invoice_number} stemmer ikke med "
                f"det attesterte kontonummeret (regel «{matched.name}»). "
                "Fakturaen må attesteres på nytt før betaling"
            )


async def active_rule_for_travel_claim(
    db: AsyncSession,
    company: Company,
    claim: TravelClaim,
    *,
    evaluate_rules_fn: Callable[..., Awaitable[AttesteringRule | None]],
) -> AttesteringRule | None:
    """Return the active matching ``AttesteringRule`` for ``claim``, or ``None`` (SEC-05)."""
    has_rule = await db.scalar(
        select(AttesteringRule.id)
        .where(
            AttesteringRule.company_id == company.id,
            AttesteringRule.active.is_(True),
            AttesteringRule.document_kind.in_(
                (RuleDocumentKind.ALLE.value, RuleDocumentKind.REISE.value)
            ),
        )
        .limit(1)
    )
    if has_rule is None:
        return None
    return await evaluate_rules_fn(
        db,
        company,
        document_kind=DocumentKind.REISE,
        amount=claim.total_amount,
    )


async def assert_travel_claim_approved_for_booking_or_payout(
    db: AsyncSession,
    company: Company,
    claim: TravelClaim,
    *,
    evaluate_rules_fn: Callable[..., Awaitable[AttesteringRule | None]],
    evaluate_effective_rules_fn: Callable[..., Awaitable[EffectiveRuleMatch | None]] | None = None,
) -> None:
    """Refuse booking/payout/payroll when an active rule requires attestering (SEC-05)."""
    effective: EffectiveRuleMatch | None = None
    matched: AttesteringRule | None
    if evaluate_effective_rules_fn is not None:
        has_rule = await db.scalar(
            select(AttesteringRule.id)
            .where(
                AttesteringRule.company_id == company.id,
                AttesteringRule.active.is_(True),
                AttesteringRule.document_kind.in_(
                    (RuleDocumentKind.ALLE.value, RuleDocumentKind.REISE.value)
                ),
            )
            .limit(1)
        )
        if has_rule is None:
            return
        effective = await evaluate_effective_rules_fn(
            db,
            company,
            document_kind=DocumentKind.REISE,
            amount=claim.total_amount,
        )
        if effective is None:
            return
        matched = effective.primary_rule
    else:
        matched = await active_rule_for_travel_claim(
            db, company, claim, evaluate_rules_fn=evaluate_rules_fn
        )
        if matched is None:
            return

    approved = await db.scalar(
        select(AttesteringRequest)
        .options(selectinload(AttesteringRequest.steps))
        .where(
            AttesteringRequest.company_id == company.id,
            AttesteringRequest.document_kind == DocumentKind.REISE.value,
            AttesteringRequest.document_id == claim.id,
            AttesteringRequest.status == RequestStatus.GODKJENT.value,
            AttesteringRequest.amount == claim.total_amount,
        )
        .order_by(AttesteringRequest.decided_at.desc(), AttesteringRequest.id.desc())
        .limit(1)
    )
    if approved is None:
        raise ApprovalRequiredBeforePaymentError(
            f"krav nr. {claim.claim_number} krever godkjent attestering før bokføring eller "
            f"utbetaling (regel «{matched.name}»). Send kravet til attestering og få det "
            "godkjent først"
        )
    required_rules = effective_rules_list(effective, matched)
    approved_actors = [
        step.actor_user_id
        for step in approved.steps
        if step.action == StepAction.GODKJENT.value and step.actor_user_id is not None
    ]
    active_member_roles = await _active_member_roles(db, company)
    if not steps_satisfy_rules(required_rules, approved_actors, active_member_roles):
        raise ApprovalRequiredBeforePaymentError(
            f"krav nr. {claim.claim_number} krever godkjent attestering før bokføring eller "
            f"utbetaling (regel «{matched.name}»). Send kravet til attestering og få det "
            "godkjent først"
        )
