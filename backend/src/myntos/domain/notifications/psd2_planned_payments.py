"""PSD2-backed detection of unpaid incoming/supplier bills with no planned payment.

Norwegian businesses with PSD2 Open Banking connected expect a timely nudge
when a supplier invoice or incoming EHF bill is about to fall due without any
payment scheduled yet.

**What PSD2 can and cannot verify (documented honestly):**
- **Scheduled/initiated via Myntos / plugin (ZTL PIS or ``pain.001``):** YES.
  Any non-failed :class:`BankPaymentInstruction` (``Unsigned``, ``PartlySigned``,
  ``CustomerActionRequired``, ``Scheduled``, ``InProgress``, ``Completed``) or
  non-rejected :class:`PaymentBatchItem` (on a non-rejected :class:`PaymentBatch`)
  matching the bill by ``supplier_invoice_id``, normalized KID, or exact remaining
  ``Decimal`` amount + supplier bank account counts as a planned payment and
  suppresses reminders.
- **Already executed at the bank (PSD2 AIS booked movement, unbooked in GL):**
  YES. Any unmatched outgoing :class:`BankStatementLine` (``direction == "ut"``,
  ``transaction_pk IS NULL``) booked on or after the invoice date matching the
  normalized KID or exact remaining ``Decimal`` amount suppresses reminders.
- **Manually typed directly in an external nettbank's forfallregister:** NO.
  ZTL V2 AIS does not expose future-dated standing orders or external
  forfallregister entries; the UI states this clearly so users know what is
  checked.

**Reminder cadence (anchored to 15:00 Europe/Oslo Norwegian domestic cutoff):**
- ``48`` hours before -> ``due_date - 2 days`` at ``15:00 Oslo`` (standard)
- ``24`` hours before -> ``due_date - 1 day`` at ``15:00 Oslo`` (standard)
- ``6`` hours before -> ``due_date`` at ``09:00 Oslo`` (Time-Sensitive on iOS)
- ``0`` hours (at deadline) -> ``due_date`` at ``15:00 Oslo`` (Time-Sensitive on iOS)

Every user chooses which of ``[48, 24, 6, 0]`` they want in
``notification_preference.supplier_due_hours`` so reminder frequency is fully
editable.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.bank.models import BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConsent,
    BankConsentStatus,
    BankPaymentInstruction,
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchStatus,
    PaymentItemStatus,
)
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.service import SupplierPaymentState
from myntos.domain.notifications import service as notifications_service
from myntos.domain.notifications.deadlines import OSLO_TZ
from myntos.domain.notifications.models import (
    ALLOWED_SUPPLIER_DUE_HOURS,
    NotificationCompanyMute,
    NotificationPreference,
    PushDevice,
)
from myntos.domain.notifications.psd2_unpaid import normalize_kid
from myntos.domain.notifications.service import SweepSummary
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)

_UTC = ZoneInfo("UTC")

#: Norwegian domestic same-day payment execution cutoff (15:00 Europe/Oslo).
PAYMENT_CUTOFF_HOUR = 15

#: Hours before payment cutoff eligible for alerts (strictly ordered descending).
DUE_HOURS: tuple[int, ...] = ALLOWED_SUPPLIER_DUE_HOURS  # (48, 24, 6, 0)

#: Terminal ZTL PIS statuses that do NOT represent an active/planned/paid payment.
_FAILED_INSTRUCTION_STATUSES: frozenset[str] = frozenset({"Rejected", "Cancelled", "Failed"})

ACTIVE_CONSENT_STATUSES: tuple[str, ...] = (
    BankConsentStatus.AKTIV.value,
    BankConsentStatus.UTLOP_SNART.value,
)

_UNPAID_SUPPLIER_STATES: frozenset[SupplierPaymentState] = frozenset(
    {
        SupplierPaymentState.UBETALT,
        SupplierPaymentState.DELVIS_BETALT,
        SupplierPaymentState.FORFALT,
    }
)

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]")
_NON_RECONCILED_EXCLUDE_MATCH_KINDS = ("splittet_bilag", "overforing")


@dataclass(frozen=True)
class PlannedPaymentRef:
    """Normalized projection of a scheduled/in-flight PIS or batch payment."""

    supplier_invoice_id: int | None
    amount: Decimal
    currency: str
    kid: str | None
    creditor_account: str | None


@dataclass(frozen=True)
class OutgoingBankLine:
    """Minimal projection of an unmatched outgoing booked bank movement."""

    booking_date: date
    amount: Decimal
    currency: str
    kid: str | None


@dataclass(frozen=True)
class DueBill:
    """Unpaid supplier invoice or unbooked incoming EHF approaching its due date."""

    company_id: int
    source: str  # "leverandorfaktura" | "ehf"
    bill_id: int
    supplier_invoice_id: int | None
    issue_date: date | None
    due_date: date
    remaining_amount: Decimal
    currency: str
    payment_reference: str | None
    supplier_bank_account: str | None
    route: str


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=_UTC)
    return dt.astimezone(_UTC)


def _as_oslo(dt: datetime) -> datetime:
    return _as_utc(dt).astimezone(OSLO_TZ)


def normalize_account(value: str | None) -> str:
    """Normalize a Norwegian BBAN or IBAN by stripping spaces, dots, and hyphens."""
    if not value:
        return ""
    return _NON_ALNUM_RE.sub("", value.strip().lower())


def due_stage_windows(due_date: date) -> dict[int, tuple[datetime, datetime]]:
    """Return ``{hours_before: (start_oslo, end_oslo)}`` for ``due_date``.

    Anchored at ``15:00 Europe/Oslo`` on ``due_date`` (Norwegian domestic
    same-day payment cutoff):
    - ``48``: ``due_date - 2d 15:00`` to ``due_date - 1d 09:00`` (18h catch-up)
    - ``24``: ``due_date - 1d 15:00`` to ``due_date 09:00``
    - ``6``:  ``due_date 09:00`` to ``due_date 15:00``
    - ``0``:  ``due_date 15:00`` to ``due_date 21:00`` (6h window; never overnight)
    """
    cutoff = datetime.combine(due_date, time(PAYMENT_CUTOFF_HOUR, 0), tzinfo=OSLO_TZ)
    t48 = cutoff - timedelta(hours=48)
    t24 = cutoff - timedelta(hours=24)
    t6 = cutoff - timedelta(hours=6)
    t0 = cutoff
    return {
        48: (t48, min(t48 + timedelta(hours=18), t24)),
        24: (t24, t6),
        6: (t6, t0),
        0: (t0, t0 + timedelta(hours=6)),
    }


def evaluate_due_hours_for_bill(due_date: date, *, now: datetime) -> list[int]:
    """Return the hour stage(s) currently active at ``now`` for ``due_date``."""
    now_oslo = _as_oslo(now)
    windows = due_stage_windows(due_date)
    return [hour for hour in DUE_HOURS if windows[hour][0] <= now_oslo < windows[hour][1]]


def is_bill_planned_or_paid(
    bill: DueBill,
    *,
    planned_payments: Sequence[PlannedPaymentRef],
    outgoing_bank_lines: Sequence[OutgoingBankLine],
) -> bool:
    """Return True if a payment is already planned, in-flight, or booked at the bank."""
    bill_kid = normalize_kid(bill.payment_reference)
    bill_acct = normalize_account(bill.supplier_bank_account)
    bill_ccy = (bill.currency or "NOK").upper()

    for ref in planned_payments:
        if (
            bill.supplier_invoice_id is not None
            and ref.supplier_invoice_id is not None
            and ref.supplier_invoice_id == bill.supplier_invoice_id
        ):
            return True

        ref_ccy = (ref.currency or "NOK").upper()
        if bill_kid:
            ref_kid = normalize_kid(ref.kid)
            if ref_kid and ref_kid == bill_kid:
                return True

        if (
            ref_ccy == bill_ccy
            and ref.amount == bill.remaining_amount
            and bill_acct
            and normalize_account(ref.creditor_account) == bill_acct
        ):
            return True

    for line in outgoing_bank_lines:
        if bill.issue_date is not None and line.booking_date < bill.issue_date:
            continue
        if bill_kid:
            line_kid = normalize_kid(line.kid)
            if line_kid and line_kid == bill_kid:
                return True
        line_ccy = (line.currency or "NOK").upper()
        if line_ccy == bill_ccy and line.amount == bill.remaining_amount:
            return True

    return False


def _role_has_ledger_read(role_str: str) -> bool:
    try:
        role = OrganizationRole(role_str)
    except ValueError:
        return False
    return has_permission(role, Permission.LEDGER_READ)


def _supplier_due_enabled(prefs: NotificationPreference | None) -> bool:
    if prefs is None:
        return True
    if not prefs.enabled or not prefs.supplier_due_reminders:
        return False
    return bool(notifications_service.parse_supplier_due_hours(prefs.supplier_due_hours))


async def _eligible_company_ids(db: AsyncSession) -> list[int]:
    """Return open company IDs with at least one unmuted recipient for bill due reminders."""
    active_user_ids = list(
        await db.scalars(
            select(PushDevice.user_id)
            .join(User, User.id == PushDevice.user_id)
            .where(
                PushDevice.is_active.is_(True),
                User.is_active.is_(True),
                User.deleted_at.is_(None),
            )
            .distinct()
        )
    )
    if not active_user_ids:
        return []

    prefs_by_user = {
        row.user_id: row
        for row in await db.scalars(
            select(NotificationPreference).where(
                NotificationPreference.user_id.in_(active_user_ids)
            )
        )
    }
    eligible_user_ids = [
        uid for uid in active_user_ids if _supplier_due_enabled(prefs_by_user.get(uid))
    ]
    if not eligible_user_ids:
        return []

    muted_pairs = {
        (int(uid), int(cid))
        for uid, cid in (
            await db.execute(
                select(
                    NotificationCompanyMute.user_id,
                    NotificationCompanyMute.company_id,
                ).where(NotificationCompanyMute.user_id.in_(eligible_user_ids))
            )
        ).all()
    }

    membership_rows = (
        await db.execute(
            select(
                CompanyMembership.company_id,
                CompanyMembership.user_id,
                CompanyMembership.role,
            )
            .join(Company, Company.id == CompanyMembership.company_id)
            .where(
                CompanyMembership.user_id.in_(eligible_user_ids),
                Company.closed_at.is_(None),
                Company.is_test.is_(False),
            )
        )
    ).all()

    return sorted(
        {
            int(cid)
            for cid, uid, role_str in membership_rows
            if _role_has_ledger_read(role_str) and (int(uid), int(cid)) not in muted_pairs
        }
    )


async def _companies_with_active_psd2(
    db: AsyncSession,
    company_ids: Sequence[int],
    *,
    now_utc: datetime,
) -> set[int]:
    """Return company IDs that currently hold an active, unrevoked, unexpired PSD2 consent."""
    if not company_ids:
        return set()
    consents = list(
        await db.scalars(
            select(BankConsent).where(
                BankConsent.company_id.in_(company_ids),
                BankConsent.status.in_(ACTIVE_CONSENT_STATUSES),
                BankConsent.revoked_at.is_(None),
            )
        )
    )
    active: set[int] = set()
    for consent in consents:
        if consent.expires_at is not None and _as_utc(consent.expires_at) <= now_utc:
            continue
        active.add(consent.company_id)
    return active


async def _load_planned_payments(db: AsyncSession, company_id: int) -> list[PlannedPaymentRef]:
    refs: list[PlannedPaymentRef] = []

    instructions = list(
        await db.scalars(
            select(BankPaymentInstruction).where(
                BankPaymentInstruction.company_id == company_id,
                BankPaymentInstruction.status.notin_(tuple(_FAILED_INSTRUCTION_STATUSES)),
            )
        )
    )
    for instr in instructions:
        refs.append(
            PlannedPaymentRef(
                supplier_invoice_id=instr.supplier_invoice_id,
                amount=instr.amount,
                currency=instr.currency,
                kid=instr.kid,
                creditor_account=instr.creditor_account,
            )
        )

    batch_items = list(
        await db.scalars(
            select(PaymentBatchItem)
            .join(PaymentBatch, PaymentBatch.id == PaymentBatchItem.batch_id)
            .where(
                PaymentBatch.company_id == company_id,
                PaymentBatch.status != PaymentBatchStatus.AVVIST.value,
                PaymentBatchItem.status != PaymentItemStatus.AVVIST.value,
            )
        )
    )
    for item in batch_items:
        refs.append(
            PlannedPaymentRef(
                supplier_invoice_id=item.supplier_invoice_id,
                amount=item.amount,
                currency=item.currency,
                kid=item.kid,
                creditor_account=item.creditor_account,
            )
        )

    return refs


async def _load_unmatched_outgoing_bank_lines(
    db: AsyncSession,
    company_id: int,
    *,
    since: date,
) -> list[OutgoingBankLine]:
    rows = list(
        await db.scalars(
            select(BankStatementLine).where(
                BankStatementLine.company_id == company_id,
                BankStatementLine.direction == CashFlowDirection.UT,
                BankStatementLine.transaction_pk.is_(None),
                BankStatementLine.booking_date >= since,
                ~BankStatementLine.voucher_matches.any(),
            )
        )
    )
    return [
        OutgoingBankLine(
            booking_date=line.booking_date,
            amount=line.amount,
            currency=line.currency,
            kid=line.kid,
        )
        for line in rows
        if line.match_kind not in _NON_RECONCILED_EXCLUDE_MATCH_KINDS
    ]


async def _collect_due_bills(
    db: AsyncSession,
    company: Company,
    *,
    today_oslo: date,
) -> list[DueBill]:
    window_start = today_oslo
    window_end = today_oslo + timedelta(days=2)
    bills: list[DueBill] = []

    # 1. Posted unpaid supplier invoices (leverandørfaktura on 2400).
    supplier_invoices = list(
        await db.scalars(
            select(SupplierInvoice)
            .where(
                SupplierInvoice.company_id == company.id,
                SupplierInvoice.is_credit_note.is_(False),
                SupplierInvoice.due_date >= window_start,
                SupplierInvoice.due_date <= window_end,
            )
            .order_by(SupplierInvoice.due_date.asc(), SupplierInvoice.id.asc())
        )
    )
    if supplier_invoices:
        settled = await leverandor_service.settlements(
            db, company=company, invoices=supplier_invoices, today=today_oslo
        )
        for inv in supplier_invoices:
            st = settled.get(inv.id)
            if st is None:
                continue
            if st.payment_state not in _UNPAID_SUPPLIER_STATES or st.outstanding <= ZERO:
                continue
            bills.append(
                DueBill(
                    company_id=company.id,
                    source="leverandorfaktura",
                    bill_id=inv.id,
                    supplier_invoice_id=inv.id,
                    issue_date=inv.invoice_date,
                    due_date=inv.due_date,
                    remaining_amount=st.outstanding,
                    currency=inv.currency,
                    payment_reference=inv.payment_reference,
                    supplier_bank_account=inv.supplier_bank_account,
                    route=f"/innkommende/leverandor/{inv.id}",
                )
            )

    # 2. Unbooked incoming Peppol EHF invoices sitting in Mottatt with a due_date.
    unbooked_ehf = list(
        await db.scalars(
            select(PeppolIncomingDocument)
            .where(
                PeppolIncomingDocument.company_id == company.id,
                PeppolIncomingDocument.status == IncomingStatus.NY,
                PeppolIncomingDocument.document_type == IncomingDocumentType.FAKTURA,
                PeppolIncomingDocument.due_date.is_not(None),
                PeppolIncomingDocument.due_date >= window_start,
                PeppolIncomingDocument.due_date <= window_end,
            )
            .order_by(PeppolIncomingDocument.due_date.asc(), PeppolIncomingDocument.id.asc())
        )
    )
    for ehf in unbooked_ehf:
        if ehf.due_date is None or ehf.gross_amount <= ZERO:
            continue
        bills.append(
            DueBill(
                company_id=company.id,
                source="ehf",
                bill_id=ehf.id,
                supplier_invoice_id=None,
                issue_date=ehf.issue_date,
                due_date=ehf.due_date,
                remaining_amount=ehf.gross_amount,
                currency=ehf.currency,
                payment_reference=ehf.payment_reference,
                supplier_bank_account=ehf.seller_bank_account,
                route=f"/innkommende/ehf/{ehf.id}",
            )
        )

    return bills


async def sweep_unplanned_bills(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> SweepSummary:
    """Alert PSD2-connected companies when a bill nears its due date with no planned payment."""
    cfg = settings or get_settings()
    if not cfg.push_notifications_enabled:
        return SweepSummary()

    current = now or utc_now()
    now_utc = _as_utc(current)
    today_oslo = _as_oslo(current).date()

    candidate_company_ids = await _eligible_company_ids(db)
    if not candidate_company_ids:
        return SweepSummary()

    psd2_company_ids = await _companies_with_active_psd2(db, candidate_company_ids, now_utc=now_utc)
    if not psd2_company_ids:
        return SweepSummary()

    companies = list(
        await db.scalars(
            select(Company)
            .where(
                Company.id.in_(sorted(psd2_company_ids)),
                Company.closed_at.is_(None),
                Company.is_test.is_(False),
            )
            .order_by(Company.id.asc())
        )
    )
    if not companies:
        return SweepSummary()

    sent_total = 0
    for company in companies:
        bills = await _collect_due_bills(db, company, today_oslo=today_oslo)
        if not bills:
            continue

        planned_payments = await _load_planned_payments(db, company.id)
        issue_dates = [b.issue_date for b in bills if b.issue_date is not None]
        since_date = min(issue_dates) if issue_dates else today_oslo - timedelta(days=90)
        outgoing_lines = await _load_unmatched_outgoing_bank_lines(db, company.id, since=since_date)

        for bill in bills:
            active_hours = evaluate_due_hours_for_bill(bill.due_date, now=current)
            if not active_hours:
                continue
            if is_bill_planned_or_paid(
                bill,
                planned_payments=planned_payments,
                outgoing_bank_lines=outgoing_lines,
            ):
                continue

            for hours_before in active_hours:
                sent_total += await notifications_service.notify_unplanned_bill_due(
                    db,
                    company_id=company.id,
                    source=bill.source,
                    bill_id=bill.bill_id,
                    due_date=bill.due_date,
                    hours_before=hours_before,
                    route=bill.route,
                    settings=cfg,
                )

    return SweepSummary(
        supplier_due_companies_checked=len(companies),
        supplier_due_notifications_sent=sent_total,
    )
