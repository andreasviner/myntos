"""PSD2-confirmed unpaid outgoing sales invoice detection and push dispatch.

Notifying a business owner that a customer has not paid is only useful when
Myntos actually has live bank visibility after the invoice fell due: without an
active, recently synced PSD2 consent the customer may have paid days ago while
the user simply has not uploaded a bank statement yet. Every guard in this
module exists to prevent false alarms:

1. **Civil hours (08:00-21:00 Europe/Oslo).** Overdue-invoice nudges are never
   sent overnight; even the 14-day Time-Sensitive escalation waits until morning
   so Sleep Focus is respected.
2. **Active PSD2 gate.** Only open companies with an active (``aktiv`` or
   ``utlop_snart``), unrevoked, unexpired :class:`BankConsent` and at least one
   recorded ``last_synced_at`` are evaluated.
3. **3-day Norwegian banking clearing buffer & 90-day legacy cap.** Domestic
   payments and weekend settlements take up to three calendar days to land, and
   capping at 90 days avoids flooding a user with ancient historical invoices
   the day they first connect Open Banking.
4. **Bank sync freshness.** The company's latest PSD2 sync date (in Oslo time)
   must be at least ``due_date + 1 day``, proving the bank feed actually checked
   the account after the due date elapsed.
5. **Ledger settlement check.** Only issued ``faktura`` rows whose GL state in
   :func:`myntos.domain.faktura.payments.settlements` is ``ubetalt`` or
   ``delvis_betalt`` with positive ``outstanding`` are eligible; drafts, credit
   notes, paid, credited, and written-off invoices are excluded.
6. **Unmatched incoming bank line guard.** If an unmatched incoming
   :class:`BankStatementLine` on or after the invoice's ``issue_date`` matches
   either the normalized KID (``payment_reference``) or the exact remaining
   unpaid ``Decimal`` amount, the payment is already sitting in the bank waiting
   to be booked, so the alert is suppressed.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.bank.models import BankStatementLine
from myntos.domain.bank.payment_models import BankConsent, BankConsentStatus
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.faktura.payments import PaymentState, Settlement
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.notifications import service as notifications_service
from myntos.domain.notifications.deadlines import OSLO_TZ
from myntos.domain.notifications.models import (
    NotificationCompanyMute,
    NotificationPreference,
    PushDevice,
)
from myntos.domain.notifications.service import SweepSummary

_UTC = ZoneInfo("UTC")

#: Norwegian daytime window during which unpaid-invoice pushes may be sent.
CIVIL_HOUR_START = 8
CIVIL_HOUR_END = 21

#: Days past ``due_date`` required before alerting (domestic clearing buffer).
MIN_DAYS_OVERDUE = 3
#: Threshold matching Norwegian inkassoforskriften § 1-2 (14 days for purring).
URGENT_DAYS_OVERDUE = 14
#: Upper age bound so newly connected PSD2 accounts are never flooded by legacy arrears.
MAX_DAYS_OVERDUE = 90

STAGE_OVERDUE_3D = "overdue_3d"
STAGE_OVERDUE_14D = "overdue_14d"

ACTIVE_CONSENT_STATUSES: tuple[str, ...] = (
    BankConsentStatus.AKTIV.value,
    BankConsentStatus.UTLOP_SNART.value,
)
UNPAID_PAYMENT_STATES: frozenset[PaymentState] = frozenset(
    {
        PaymentState.UBETALT,
        PaymentState.DELVIS_BETALT,
    }
)

_WHITESPACE_RE = re.compile(r"\s+")
_NON_RECONCILED_EXCLUDE_MATCH_KINDS = ("splittet_bilag", "overforing")


@dataclass(frozen=True)
class IncomingBankLine:
    """Minimal projection of an unmatched incoming bank line for payment suppression."""

    booking_date: date
    amount: Decimal
    currency: str
    kid: str | None


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=_UTC)
    return dt.astimezone(_UTC)


def _as_oslo(dt: datetime) -> datetime:
    return _as_utc(dt).astimezone(OSLO_TZ)


def is_civil_hours(now: datetime) -> bool:
    """Return True when ``now`` is within Norwegian daytime hours (08:00-21:00 Oslo)."""
    now_oslo = _as_oslo(now)
    return CIVIL_HOUR_START <= now_oslo.hour < CIVIL_HOUR_END


def normalize_kid(value: str | None) -> str:
    """Normalize a KID or payment reference for cross-feed comparison.

    Removes whitespace and strips bank-inserted leading zeros on numeric KIDs so
    fixed-width camt.053 / PSD2 feeds match Myntos's unpadded KIDs.
    """
    if not value:
        return ""
    cleaned = _WHITESPACE_RE.sub("", value).strip().lower()
    if not cleaned:
        return ""
    if cleaned.isdigit():
        return cleaned.lstrip("0") or "0"
    return cleaned


def stage_for_days_overdue(days_overdue: int) -> str | None:
    """Return the deduplication stage for ``days_overdue``, or ``None`` outside [3, 90]."""
    if MIN_DAYS_OVERDUE <= days_overdue < URGENT_DAYS_OVERDUE:
        return STAGE_OVERDUE_3D
    if URGENT_DAYS_OVERDUE <= days_overdue <= MAX_DAYS_OVERDUE:
        return STAGE_OVERDUE_14D
    return None


def is_sync_fresh_for_due_date(latest_sync_at: datetime, due_date: date) -> bool:
    """True when PSD2 synced on an Oslo calendar day strictly after ``due_date``."""
    return _as_oslo(latest_sync_at).date() >= due_date + timedelta(days=1)


def has_matching_unmatched_bank_line(
    *,
    issue_date: date | None,
    payment_reference: str | None,
    remaining_amount: Decimal,
    currency_code: str,
    bank_lines: Sequence[IncomingBankLine],
    remaining_nok: Decimal | None = None,
) -> bool:
    """Return True if an unmatched incoming bank line likely already paid this invoice.

    Suppresses the unpaid alert when any unmatched incoming movement dated on or
    after ``issue_date`` matches either the normalized KID (when both sides are
    non-empty) or the exact remaining unpaid ``Decimal`` amount.
    """
    if not bank_lines:
        return False

    doc_kid = normalize_kid(payment_reference)
    doc_currency = (currency_code or "NOK").upper()

    for line in bank_lines:
        if issue_date is not None and line.booking_date < issue_date:
            continue

        if doc_kid:
            line_kid = normalize_kid(line.kid)
            if line_kid and line_kid == doc_kid:
                return True

        line_currency = (line.currency or "NOK").upper()
        if line_currency == doc_currency and line.amount == remaining_amount:
            return True
        if (
            doc_currency != "NOK"
            and line_currency == "NOK"
            and remaining_nok is not None
            and remaining_nok > ZERO
            and line.amount == remaining_nok
        ):
            return True

    return False


def _unpaid_category_enabled(prefs: NotificationPreference | None) -> bool:
    if prefs is None:
        return True
    return bool(prefs.enabled) and bool(prefs.unpaid_invoices)


def _role_has_ledger_read(role_str: str) -> bool:
    try:
        role = OrganizationRole(role_str)
    except ValueError:
        return False
    return has_permission(role, Permission.LEDGER_READ)


def _effective_issue_date(doc: SalesDocument) -> date | None:
    if doc.issue_date is not None:
        return doc.issue_date
    if doc.issued_at is not None:
        return _as_oslo(doc.issued_at).date()
    return None


async def _eligible_company_ids(db: AsyncSession) -> list[int]:
    """Return open company IDs with at least one unmuted push recipient for unpaid invoices."""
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
    unpaid_user_ids = [
        uid for uid in active_user_ids if _unpaid_category_enabled(prefs_by_user.get(uid))
    ]
    if not unpaid_user_ids:
        return []

    muted_pairs = {
        (int(uid), int(cid))
        for uid, cid in (
            await db.execute(
                select(
                    NotificationCompanyMute.user_id,
                    NotificationCompanyMute.company_id,
                ).where(NotificationCompanyMute.user_id.in_(unpaid_user_ids))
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
                CompanyMembership.user_id.in_(unpaid_user_ids),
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


async def _latest_psd2_sync_by_company(
    db: AsyncSession,
    company_ids: Sequence[int],
    *,
    now_utc: datetime,
) -> dict[int, datetime]:
    """Return ``{company_id: latest_sync_at_utc}`` for companies with an active, synced consent."""
    if not company_ids:
        return {}

    consents = list(
        await db.scalars(
            select(BankConsent)
            .where(
                BankConsent.company_id.in_(company_ids),
                BankConsent.status.in_(ACTIVE_CONSENT_STATUSES),
                BankConsent.revoked_at.is_(None),
            )
            .options(selectinload(BankConsent.connected_accounts))
        )
    )

    latest_by_company: dict[int, datetime] = {}
    for consent in consents:
        # Compare in Python after normalizing to UTC so SQLite's naive
        # DateTime(timezone=True) round-trip cannot skew timezone offsets.
        if consent.expires_at is not None and _as_utc(consent.expires_at) <= now_utc:
            continue

        sync_timestamps: list[datetime] = []
        if consent.last_synced_at is not None:
            sync_timestamps.append(_as_utc(consent.last_synced_at))
        for account in consent.connected_accounts:
            if account.company_id == consent.company_id and account.last_synced_at is not None:
                sync_timestamps.append(_as_utc(account.last_synced_at))

        if not sync_timestamps:
            continue

        consent_latest = max(sync_timestamps)
        prev = latest_by_company.get(consent.company_id)
        if prev is None or consent_latest > prev:
            latest_by_company[consent.company_id] = consent_latest

    return latest_by_company


async def _unmatched_incoming_bank_lines(
    db: AsyncSession,
    company_id: int,
    *,
    since_date: date | None,
) -> list[IncomingBankLine]:
    """Fetch unmatched incoming bank statement lines for ``company_id`` from ``since_date``."""
    stmt = select(
        BankStatementLine.booking_date,
        BankStatementLine.amount,
        BankStatementLine.currency,
        BankStatementLine.kid,
    ).where(
        BankStatementLine.company_id == company_id,
        BankStatementLine.direction == CashFlowDirection.INN,
        BankStatementLine.transaction_pk.is_(None),
        or_(
            BankStatementLine.match_kind.is_(None),
            BankStatementLine.match_kind.not_in(_NON_RECONCILED_EXCLUDE_MATCH_KINDS),
        ),
        ~BankStatementLine.voucher_matches.any(),
    )
    if since_date is not None:
        stmt = stmt.where(BankStatementLine.booking_date >= since_date)

    rows = (await db.execute(stmt)).all()
    return [
        IncomingBankLine(
            booking_date=booking_date,
            amount=amount,
            currency=currency,
            kid=kid_value,
        )
        for booking_date, amount, currency, kid_value in rows
    ]


async def sweep_unpaid_invoices(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
    ignore_quiet_hours: bool = False,
) -> SweepSummary:
    """Detect PSD2-confirmed overdue unpaid sales invoices and dispatch push notifications."""
    cfg = settings or get_settings()
    if not cfg.push_notifications_enabled:
        return SweepSummary()

    current = now or utc_now()
    if not ignore_quiet_hours and not is_civil_hours(current):
        return SweepSummary()

    # Fast-path exit when no user wants unpaid-invoice notifications on an active device.
    candidate_company_ids = await _eligible_company_ids(db)
    if not candidate_company_ids:
        return SweepSummary()

    now_utc = _as_utc(current)
    latest_sync_by_company = await _latest_psd2_sync_by_company(
        db,
        candidate_company_ids,
        now_utc=now_utc,
    )
    if not latest_sync_by_company:
        return SweepSummary()

    qualifying_ids = sorted(latest_sync_by_company)
    companies = list(
        await db.scalars(
            select(Company)
            .where(
                Company.id.in_(qualifying_ids),
                Company.closed_at.is_(None),
                Company.is_test.is_(False),
            )
            .order_by(Company.id)
        )
    )
    if not companies:
        return SweepSummary()

    today_oslo = _as_oslo(current).date()
    earliest_due = today_oslo - timedelta(days=MAX_DAYS_OVERDUE)
    latest_due = today_oslo - timedelta(days=MIN_DAYS_OVERDUE)

    sent_count = 0
    skipped_count = 0

    for company in companies:
        latest_sync_at = latest_sync_by_company[company.id]
        sync_date_oslo = _as_oslo(latest_sync_at).date()
        max_fresh_due = min(latest_due, sync_date_oslo - timedelta(days=1))
        if max_fresh_due < earliest_due:
            continue

        candidate_docs = list(
            await db.scalars(
                select(SalesDocument)
                .where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.document_type == DocumentType.FAKTURA,
                    SalesDocument.status == InvoiceStatus.UTSTEDT,
                    SalesDocument.due_date.is_not(None),
                    SalesDocument.due_date >= earliest_due,
                    SalesDocument.due_date <= max_fresh_due,
                )
                # ``payments.settlements`` calls ``totals(doc)`` over ``doc.lines``.
                .options(selectinload(SalesDocument.lines))
                .order_by(SalesDocument.due_date, SalesDocument.id)
            )
        )
        if not candidate_docs:
            continue

        settlement_map = await faktura_payments.settlements(
            db,
            company=company,
            documents=candidate_docs,
        )

        unpaid_pairs: list[tuple[SalesDocument, Settlement]] = []
        for doc in candidate_docs:
            if doc.due_date is None or not is_sync_fresh_for_due_date(latest_sync_at, doc.due_date):
                continue
            settlement = settlement_map.get(doc.id)
            if (
                settlement is None
                or settlement.state not in UNPAID_PAYMENT_STATES
                or settlement.outstanding <= ZERO
            ):
                continue
            unpaid_pairs.append((doc, settlement))

        if not unpaid_pairs:
            continue

        issue_floors = [_effective_issue_date(doc) for doc, _ in unpaid_pairs]
        since_date = (
            min(floor for floor in issue_floors if floor is not None)
            if all(floor is not None for floor in issue_floors)
            else None
        )
        bank_lines = await _unmatched_incoming_bank_lines(
            db,
            company.id,
            since_date=since_date,
        )

        for doc, settlement in unpaid_pairs:
            if doc.due_date is None:
                continue
            days_overdue = (today_oslo - doc.due_date).days
            stage = stage_for_days_overdue(days_overdue)
            if stage is None:
                continue

            if bank_lines and has_matching_unmatched_bank_line(
                issue_date=_effective_issue_date(doc),
                payment_reference=doc.payment_reference,
                remaining_amount=settlement.outstanding,
                currency_code=doc.currency_code,
                remaining_nok=settlement.outstanding_nok,
                bank_lines=bank_lines,
            ):
                skipped_count += 1
                continue

            sent = await notifications_service.notify_unpaid_invoice(
                db,
                company_id=company.id,
                sales_document_id=doc.id,
                days_overdue=days_overdue,
                stage=stage,
                settings=cfg,
            )
            if sent > 0:
                sent_count += sent
            else:
                skipped_count += 1

    return SweepSummary(
        companies_checked=len(companies),
        notifications_sent=sent_count,
        notifications_skipped=skipped_count,
        notifications_failed=0,
        unpaid_companies_checked=len(companies),
        unpaid_notifications_sent=sent_count,
    )
