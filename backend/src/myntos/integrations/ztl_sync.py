"""Background PSD2 sweep engine and operator CLI for ZTL Payment V2.

Mirrors :mod:`myntos.integrations.peppol_sync`: ZTL pushes real-time status
changes to ``POST /api/v1/webhooks/ztl``, while this periodic background sweep
acts as both a safety net for missed webhook deliveries and the scheduled
unattended AIS transaction/balance synchroniser.

Key safety & compliance invariants:
- **Zero-PII logs and summaries:** every log line uses ``%s``/``%d`` format
  arguments with integer IDs or exception class names only; secrets, tokens,
  bank account numbers, and counterparty names are never logged.
- **Truthful PSU headers:** background sweeps run without an active human
  session, so ``psu=None`` is passed on every ZTL call (never fabricating
  ``PSU-IP-Address`` or ``PSU-User-Agent``).
- **PSD2 RTS Art. 36(5) rate limit & schedule:** unattended AIS syncs are capped
  at ``ZTL_AUTO_SYNC_MAX_PER_DAY`` (default 2, keeping even banks that count
  ``entries`` + ``balances`` separately within the 4/24h RTS limit) and scheduled
  on Oslo wall-clock slots anchored at ``00:15`` (default ``00:15`` and ``12:15``
  via ``ZTL_AUTO_SYNC_TIMES_OSLO``) so payments settling at ``00:00`` are captured
  without ever running in the ``00:00``-``00:14`` window. Persistent
  ``bank_connected_account.auto_sync_window_*`` and ``last_auto_sync_at`` guards
  prevent restarts and midnight rollovers from bursting rolling 24-hour bank
  windows, and bank-reported daily access limits back off cleanly.
- **Paid-plan gating:** when ``ZTL_REQUIRE_PAID_PLAN`` is active (default in
  production), companies without an eligible plan are skipped cleanly.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import stat
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from weakref import WeakKeyDictionary
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.db.session import get_session_factory
from myntos.domain.bank.errors import BankStatementError, OpenBankingRateLimitedError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    BankPaymentInstruction,
    OpenBankingProviderCode,
)
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.webhooks import service as webhook_service
from myntos.integrations import open_banking, ztl, ztl_service
from myntos.integrations.ztl import (
    DEFAULT_WEBHOOK_EVENT_TYPES,
    ZTL_CLIENT,
    ZtlClient,
    ZtlWebhookSubscription,
)
from myntos.integrations.ztl_service import (
    ACTIVE_CONSENT_STATUSES,
    FINAL_ONBOARDING_STATUSES,
    FINAL_PAYMENT_STATUSES,
)
from myntos.storage import get_storage
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

_OSLO_TZ = ZoneInfo("Europe/Oslo")
_FIRST_SWEEP_DELAY_SECONDS = 45
_PAYMENT_POLL_WINDOW = timedelta(days=45)
_PENDING_CONSENT_POLL_WINDOW = timedelta(hours=48)
_AUTO_SYNC_OVERLAP_DAYS = 14
_DEFAULT_AUTO_SYNC_OFFSET_MINUTES = 15
_SLOT_WAKEUP_BUFFER_SECONDS = 5.0
_SLOT_MIN_GAP_BUFFER = timedelta(hours=1, minutes=30)

_sweep_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()


def _default_auto_sync_slots(max_per_day: int) -> tuple[time, ...]:
    """Derive evenly spaced ``Europe/Oslo`` wall-clock slots anchored at ``00:15``.

    Anchoring 15 minutes past midnight (``00:15`` and ``12:15`` for the default
    2/day) gives banks time to book ``00:00`` settlements before the overnight
    unattended AIS sync runs.
    """
    if max_per_day <= 0:
        return ()
    count = min(max_per_day, 24)
    step_minutes = 1440 // count
    minutes = sorted(
        {(_DEFAULT_AUTO_SYNC_OFFSET_MINUTES + idx * step_minutes) % 1440 for idx in range(count)}
    )
    return tuple(time(m // 60, m % 60) for m in minutes)


def _resolve_auto_sync_slots(max_per_day: int, raw_times: str | None) -> tuple[time, ...]:
    """Resolve configured ``Europe/Oslo`` unattended AIS sync wall-clock slots.

    - ``None`` derives ``max_per_day`` slots starting at ``00:15`` (default ``00:15``, ``12:15``).
    - Empty/whitespace string disables fixed wall-clock slots (pure interval pacing).
    - Comma-separated ``HH:MM`` tokens parse into sorted unique Oslo times; invalid
      values log a warning and fall back to derived defaults rather than crashing sweeps.
    """
    if max_per_day <= 0:
        return ()
    if raw_times is None:
        return _default_auto_sync_slots(max_per_day)
    cleaned = raw_times.strip()
    if not cleaned:
        return ()
    parsed: list[time] = []
    for token in cleaned.split(","):
        part = token.strip()
        if not part:
            continue
        bits = part.split(":")
        if len(bits) != 2 or not (bits[0].isdigit() and bits[1].isdigit()):
            logger.warning("Ignoring invalid ZTL_AUTO_SYNC_TIMES_OSLO value; using default slots")
            return _default_auto_sync_slots(max_per_day)
        hour, minute = int(bits[0]), int(bits[1])
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            logger.warning(
                "Ignoring out-of-range ZTL_AUTO_SYNC_TIMES_OSLO value; using default slots"
            )
            return _default_auto_sync_slots(max_per_day)
        parsed.append(time(hour, minute))
    if not parsed:
        return _default_auto_sync_slots(max_per_day)
    return tuple(sorted(set(parsed)))


def _slot_dt_utc(local_day: date, slot: time) -> datetime:
    """Convert one ``Europe/Oslo`` calendar date + wall-clock slot into UTC."""
    return datetime(
        local_day.year,
        local_day.month,
        local_day.day,
        slot.hour,
        slot.minute,
        tzinfo=_OSLO_TZ,
        fold=0,
    ).astimezone(UTC)


def _current_day_slot_utc(ref_now: datetime, slots: tuple[time, ...]) -> datetime | None:
    """Return the latest Oslo slot on ``ref_now``'s Oslo date that is ``<= ref_now``.

    Returns ``None`` before today's earliest slot (for example ``00:00``-``00:14``
    Oslo time) so unattended syncs never fire right at midnight before ``00:00``
    payments have settled, even if a prior day's late slot was missed.
    """
    utc_ref = as_utc(ref_now)
    oslo_day = ztl_service.oslo_now(utc_ref).date()
    today_slots = [_slot_dt_utc(oslo_day, slot) for slot in slots]
    eligible = [dt for dt in today_slots if dt <= utc_ref]
    return max(eligible) if eligible else None


def _next_slot_utc(ref_now: datetime, slots: tuple[time, ...]) -> datetime:
    """Return the earliest ``Europe/Oslo`` slot strictly after ``ref_now`` (in UTC)."""
    utc_ref = as_utc(ref_now)
    oslo_day = ztl_service.oslo_now(utc_ref).date()
    candidates = [
        _slot_dt_utc(oslo_day + timedelta(days=day_offset), slot)
        for day_offset in (0, 1)
        for slot in slots
    ]
    return min(dt for dt in candidates if dt > utc_ref)


def _min_auto_sync_gap(max_per_day: int, slots: tuple[time, ...]) -> timedelta | None:
    """Return the minimum rolling gap between unattended AIS attempts for one account.

    With fixed Oslo slots (e.g. ``00:15`` and ``12:15``), subtracts a 90-minute buffer
    from the shortest nominal slot interval so DST spring-forward days (11h between
    ``00:15 CET`` and ``12:15 CEST``) and minor loop drift never push a scheduled slot
    late, while still blocking back-to-back catch-up bursts across midnight. Without
    fixed slots, enforces strict ``24h / max_per_day`` spacing.
    """
    if max_per_day <= 0:
        return None
    if not slots:
        return timedelta(seconds=86400 // max_per_day)
    slot_minutes = [s.hour * 60 + s.minute for s in slots]
    if len(slot_minutes) == 1:
        shortest_minutes = 1440
    else:
        gaps = [slot_minutes[idx + 1] - slot_minutes[idx] for idx in range(len(slot_minutes) - 1)]
        gaps.append((1440 - slot_minutes[-1]) + slot_minutes[0])
        shortest_minutes = min(gaps)
    return max(timedelta(minutes=30), timedelta(minutes=shortest_minutes) - _SLOT_MIN_GAP_BUFFER)


def _next_sweep_sleep_seconds(interval: int, *, now: datetime | None = None) -> float:
    """Return seconds to sleep until the next sweep or Oslo AIS slot, whichever is first."""
    base = float(interval)
    settings = get_settings()
    slots = _resolve_auto_sync_slots(
        settings.ztl_auto_sync_max_per_day,
        settings.ztl_auto_sync_times_oslo,
    )
    if not slots:
        return base
    ref_now = as_utc(now or utc_now())
    next_slot = _next_slot_utc(ref_now, slots)
    until_slot = (next_slot - ref_now).total_seconds() + _SLOT_WAKEUP_BUFFER_SECONDS
    if 0 < until_slot < base:
        return until_slot
    return base


def _sweep_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _sweep_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _sweep_locks[loop] = lock
    return lock


@dataclass(frozen=True)
class ZtlSweepSummary:
    """Zero-PII operational counts from one ZTL background sweep."""

    onboardings_updated: int = 0
    payments_updated: int = 0
    consents_updated: int = 0
    consents_expiring_soon: int = 0
    accounts_synced: int = 0
    lines_new: int = 0
    auto_settled_invoices: int = 0
    auto_settled_supplier_invoices: int = 0
    accounts_rate_limited: int = 0
    errors: int = 0


async def _sweep_onboardings(
    sessions: async_sessionmaker[AsyncSession],
    *,
    client: ZtlClient,
    ref_now: datetime,
) -> tuple[int, int]:
    """Poll non-final ZTL company onboardings scoped to active companies."""
    async with sessions() as db:
        rows = list(
            (
                await db.execute(
                    select(BankOnboarding.id, BankOnboarding.company_id)
                    .join(Company, Company.id == BankOnboarding.company_id)
                    .where(
                        Company.closed_at.is_(None),
                        BankOnboarding.provider == OpenBankingProviderCode.ZTL.value,
                        BankOnboarding.external_onboarding_id.is_not(None),
                        BankOnboarding.status.notin_(tuple(FINAL_ONBOARDING_STATUSES)),
                    )
                    .order_by(BankOnboarding.id.asc())
                )
            ).all()
        )

    updated = 0
    errors = 0
    for ob_id, company_id in rows:
        async with sessions() as db:
            try:
                ob = await db.scalar(
                    select(BankOnboarding).where(
                        BankOnboarding.id == ob_id,
                        BankOnboarding.company_id == company_id,
                    )
                )
                if ob is None or not ob.external_onboarding_id:
                    continue
                if ob.status in FINAL_ONBOARDING_STATUSES:
                    continue
                old_state = (ob.status, ob.signing_status, ob.international_payments_status)
                st = await client.get_onboarding_status(ob.external_onboarding_id)
                ob.status = st.status
                ob.signing_status = st.signing_status
                ob.signers_json = [
                    {
                        "name": s.name,
                        "status": s.status,
                        "signing_url": s.signing_url,
                        "signed_time": s.signed_time,
                    }
                    for s in st.signers
                ]
                ob.last_ztl_request_id = st.ztl_request_id or ob.last_ztl_request_id
                ob.last_checked_at = ref_now
                ob.updated_at = ref_now

                if ob.status == "Accepted":
                    try:
                        intl_status, _ = await client.get_international_payments_status(
                            country_code=ob.country_code,
                            organization_number=ob.organization_number,
                        )
                        if intl_status:
                            ob.international_payments_status = intl_status
                    except Exception:
                        logger.debug(
                            "ZTL international payments status unavailable during sweep "
                            "for company=%s onboarding=%s",
                            company_id,
                            ob_id,
                        )

                await db.commit()
                if (ob.status, ob.signing_status, ob.international_payments_status) != old_state:
                    updated += 1
            except Exception as exc:
                await db.rollback()
                errors += 1
                logger.warning(
                    "ZTL sweep failed polling onboarding=%s company=%s (%s)",
                    ob_id,
                    company_id,
                    type(exc).__name__,
                )
    return updated, errors


async def _sweep_payments(
    sessions: async_sessionmaker[AsyncSession],
    *,
    client: ZtlClient,
    ref_now: datetime,
    deliver_webhooks: bool = False,
    webhook_transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[int, int]:
    """Poll non-final ZTL payment/payroll instructions created within the last 45 days."""
    cutoff = ref_now - _PAYMENT_POLL_WINDOW
    async with sessions() as db:
        rows = list(
            (
                await db.execute(
                    select(BankPaymentInstruction.id, BankPaymentInstruction.company_id)
                    .join(Company, Company.id == BankPaymentInstruction.company_id)
                    .where(
                        Company.closed_at.is_(None),
                        BankPaymentInstruction.provider == OpenBankingProviderCode.ZTL.value,
                        BankPaymentInstruction.external_payment_id.is_not(None),
                        BankPaymentInstruction.status.notin_(tuple(FINAL_PAYMENT_STATUSES)),
                        BankPaymentInstruction.created_at >= cutoff,
                    )
                    .order_by(BankPaymentInstruction.id.asc())
                )
            ).all()
        )

    updated = 0
    errors = 0
    for instr_id, company_id in rows:
        delivery_ids: list[int] = []
        async with sessions() as db:
            try:
                company = await db.scalar(
                    select(Company).where(Company.id == company_id, Company.closed_at.is_(None))
                )
                if company is None:
                    continue
                instr = await db.scalar(
                    select(BankPaymentInstruction).where(
                        BankPaymentInstruction.id == instr_id,
                        BankPaymentInstruction.company_id == company.id,
                    )
                )
                if instr is None or instr.status in FINAL_PAYMENT_STATUSES:
                    continue
                old_status = instr.status
                old_reason = instr.status_reason
                old_txs = instr.payroll_transactions_json
                refreshed = await ztl_service.refresh_payment_instruction_status(
                    db,
                    company=company,
                    instruction_id=instr_id,
                    psu=None,
                    client=client,
                )
                queued = db.info.pop("ztl_outbound_webhook_delivery_ids", [])
                if isinstance(queued, list):
                    delivery_ids = [int(i) for i in queued]
                await db.commit()
                if (
                    refreshed.status != old_status
                    or refreshed.status_reason != old_reason
                    or refreshed.payroll_transactions_json != old_txs
                ):
                    updated += 1
            except Exception as exc:
                await db.rollback()
                errors += 1
                logger.warning(
                    "ZTL sweep failed polling payment=%s company=%s (%s)",
                    instr_id,
                    company_id,
                    type(exc).__name__,
                )
        if deliver_webhooks and delivery_ids:
            await webhook_service.deliver_queued_by_ids(
                sessions, delivery_ids, transport=webhook_transport
            )
    return updated, errors


async def _sweep_consents(
    sessions: async_sessionmaker[AsyncSession],
    *,
    client: ZtlClient,
    ref_now: datetime,
    deliver_webhooks: bool = False,
    webhook_transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[int, int, int]:
    """Refresh consent expiry states and poll recent ``venter`` consents (< 48h old)."""
    poll_cutoff = ref_now - _PENDING_CONSENT_POLL_WINDOW
    async with sessions() as db:
        rows = list(
            (
                await db.execute(
                    select(BankConsent.id, BankConsent.company_id)
                    .join(Company, Company.id == BankConsent.company_id)
                    .where(
                        Company.closed_at.is_(None),
                        BankConsent.provider == OpenBankingProviderCode.ZTL.value,
                        BankConsent.status.in_(
                            (
                                BankConsentStatus.AKTIV.value,
                                BankConsentStatus.UTLOP_SNART.value,
                                BankConsentStatus.VENTER.value,
                            )
                        ),
                    )
                    .order_by(BankConsent.id.asc())
                )
            ).all()
        )

    consents_updated = 0
    consents_expiring_soon = 0
    errors = 0
    for consent_id, company_id in rows:
        delivery_ids: list[int] = []
        async with sessions() as db:
            try:
                company = await db.scalar(
                    select(Company).where(Company.id == company_id, Company.closed_at.is_(None))
                )
                if company is None:
                    continue
                consent = await db.scalar(
                    select(BankConsent).where(
                        BankConsent.id == consent_id,
                        BankConsent.company_id == company.id,
                    )
                )
                if consent is None:
                    continue
                initial_status = consent.status
                was_granted = open_banking.consent_was_granted(consent)
                changed = False
                if consent.status == BankConsentStatus.VENTER.value:
                    if consent.external_consent_id and as_utc(consent.created_at) >= poll_cutoff:
                        plan_access = await ztl_service.evaluate_plan_access(
                            db, company=company, now=ref_now
                        )
                        if plan_access.allowed:
                            prev_status = consent.status
                            consent, _, _ = await ztl_service.refresh_consent_status(
                                db,
                                company=company,
                                consent_id=consent_id,
                                psu=None,
                                client=client,
                            )
                            if consent.status != prev_status:
                                changed = True
                    elif consent.expires_at is not None and as_utc(consent.expires_at) <= ref_now:
                        consent.status = BankConsentStatus.UTLOPT.value
                        changed = True

                if consent.status in ACTIVE_CONSENT_STATUSES:
                    health = open_banking.evaluate_consent_health(consent, now=ref_now)
                    if health.effective_status == BankConsentStatus.UTLOPT.value:
                        if consent.granted_at is None:
                            consent.granted_at = consent.created_at
                        consent.status = BankConsentStatus.UTLOPT.value
                        changed = True
                    elif health.effective_status == BankConsentStatus.UTLOP_SNART.value:
                        consents_expiring_soon += 1
                        if consent.status != BankConsentStatus.UTLOP_SNART.value:
                            consent.status = BankConsentStatus.UTLOP_SNART.value
                            changed = True

                if changed:
                    # Only emit ``bank.samtykke_utloper`` for consents that were
                    # actually granted; an abandoned ``venter`` BankID attempt
                    # timing out to ``EXPIRED`` is not a lost bank connection.
                    if (
                        (was_granted or open_banking.consent_was_granted(consent))
                        and consent.status != initial_status
                        and consent.status
                        in {
                            BankConsentStatus.UTLOP_SNART.value,
                            BankConsentStatus.UTLOPT.value,
                        }
                    ):
                        await ztl_service._dispatch_bank_webhook_best_effort(
                            db,
                            company_id=company.id,
                            event_type="bank.samtykke_utloper",
                            resource_type="bank_consent",
                            resource_id=consent.id,
                            data={
                                "consent_id": consent.id,
                                "status": consent.status,
                                "expires_at": (
                                    as_utc(consent.expires_at).isoformat()
                                    if consent.expires_at is not None
                                    else None
                                ),
                            },
                        )
                    queued = db.info.pop("ztl_outbound_webhook_delivery_ids", [])
                    if isinstance(queued, list):
                        delivery_ids = [int(i) for i in queued]
                    await db.commit()
                    consents_updated += 1
            except Exception as exc:
                await db.rollback()
                errors += 1
                logger.warning(
                    "ZTL sweep failed refreshing consent=%s company=%s (%s)",
                    consent_id,
                    company_id,
                    type(exc).__name__,
                )
        if deliver_webhooks and delivery_ids:
            await webhook_service.deliver_queued_by_ids(
                sessions, delivery_ids, transport=webhook_transport
            )
    return consents_updated, consents_expiring_soon, errors


async def _sweep_ais_accounts(
    sessions: async_sessionmaker[AsyncSession],
    storage: DocumentStorage | Callable[[], DocumentStorage],
    *,
    client: ZtlClient,
    ref_now: datetime,
    deliver_webhooks: bool = False,
    webhook_transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[int, int, int, int, int, int]:
    """Run unattended AIS syncs respecting PSD2 RTS Art. 36(5) daily access limits."""
    async with sessions() as db:
        rows = list(
            (
                await db.execute(
                    select(BankConnectedAccount.id, BankConnectedAccount.company_id)
                    .join(BankConsent, BankConsent.id == BankConnectedAccount.consent_id)
                    .join(Company, Company.id == BankConnectedAccount.company_id)
                    .where(
                        Company.closed_at.is_(None),
                        BankConsent.provider == OpenBankingProviderCode.ZTL.value,
                        BankConsent.status.in_(tuple(ACTIVE_CONSENT_STATUSES)),
                        BankConsent.auto_sync_enabled.is_(True),
                        BankConsent.external_consent_id.is_not(None),
                    )
                    .order_by(
                        BankConnectedAccount.last_auto_sync_at.asc().nullsfirst(),
                        BankConnectedAccount.id.asc(),
                    )
                )
            ).all()
        )

    if not rows:
        return 0, 0, 0, 0, 0, 0

    settings = get_settings()
    oslo_today = ztl_service.oslo_now(ref_now).date()
    max_per_day = settings.ztl_auto_sync_max_per_day
    slots = _resolve_auto_sync_slots(max_per_day, settings.ztl_auto_sync_times_oslo)
    current_slot_utc = _current_day_slot_utc(ref_now, slots) if slots else None
    min_gap = _min_auto_sync_gap(max_per_day, slots)
    resolved_storage: DocumentStorage | None = None

    accounts_synced = 0
    lines_new = 0
    auto_settled_invoices = 0
    auto_settled_supplier_invoices = 0
    accounts_rate_limited = 0
    errors = 0

    for acct_id, company_id in rows:
        delivery_ids: list[int] = []
        async with sessions() as db:
            try:
                company = await db.scalar(
                    select(Company).where(Company.id == company_id, Company.closed_at.is_(None))
                )
                if company is None:
                    continue
                acct = await db.scalar(
                    select(BankConnectedAccount)
                    .where(
                        BankConnectedAccount.id == acct_id,
                        BankConnectedAccount.company_id == company.id,
                    )
                    .options(
                        selectinload(BankConnectedAccount.consent),
                        selectinload(BankConnectedAccount.company_bank_account),
                    )
                )
                if (
                    acct is None
                    or acct.consent is None
                    or not acct.consent.auto_sync_enabled
                    or acct.consent.status not in ACTIVE_CONSENT_STATUSES
                ):
                    continue

                if acct.company_bank_account_id is None:
                    bban_norm = ztl_service._normalise_bban(
                        acct.bban
                    ) or ztl_service._normalise_bban(acct.iban)
                    if not bban_norm:
                        continue
                    matched_ba = await db.scalar(
                        select(CompanyBankAccount).where(
                            CompanyBankAccount.company_id == company.id,
                            CompanyBankAccount.account == bban_norm,
                        )
                    )
                    if matched_ba is None:
                        continue
                    acct.company_bank_account_id = matched_ba.id
                    acct.company_bank_account = matched_ba

                plan_access = await ztl_service.evaluate_plan_access(
                    db, company=company, now=ref_now
                )
                if not plan_access.allowed:
                    continue

                today_count = (
                    acct.auto_sync_window_count if acct.auto_sync_window_date == oslo_today else 0
                )
                if max_per_day <= 0 or today_count >= max_per_day:
                    accounts_rate_limited += 1
                    continue

                if slots:
                    if current_slot_utc is None:
                        # Before today's first Oslo slot (e.g. 00:00-00:14): wait so
                        # midnight bank settlements post before the overnight sync runs.
                        accounts_rate_limited += 1
                        continue
                    if (
                        acct.last_auto_sync_at is not None
                        and as_utc(acct.last_auto_sync_at) >= current_slot_utc
                    ):
                        accounts_rate_limited += 1
                        continue
                    if (
                        acct.last_synced_at is not None
                        and current_slot_utc <= as_utc(acct.last_synced_at) <= ref_now
                    ):
                        # A live user sync already ran in this slot; wait for the next slot.
                        accounts_rate_limited += 1
                        continue

                if (
                    min_gap is not None
                    and acct.last_auto_sync_at is not None
                    and (ref_now - as_utc(acct.last_auto_sync_at)) < min_gap
                ):
                    accounts_rate_limited += 1
                    continue

                if resolved_storage is None:
                    resolved_storage = storage() if callable(storage) else storage

                from_date = (
                    min(
                        oslo_today,
                        ztl_service.oslo_now(acct.last_synced_at).date()
                        - timedelta(days=_AUTO_SYNC_OVERLAP_DAYS),
                    )
                    if acct.last_synced_at is not None
                    else None
                )
                sync_res = await ztl_service.sync_connected_account_transactions(
                    db,
                    resolved_storage,
                    company=company,
                    connected_account_id=acct_id,
                    from_date=from_date,
                    to_date=oslo_today,
                    psu=None,
                    user_id=None,
                    client=client,
                )
                target = sync_res.connected_account
                if target.auto_sync_window_date != oslo_today:
                    target.auto_sync_window_date = oslo_today
                    target.auto_sync_window_count = 1
                else:
                    target.auto_sync_window_count += 1
                target.last_auto_sync_at = ref_now
                target.last_synced_at = ref_now

                queued = db.info.pop("ztl_outbound_webhook_delivery_ids", [])
                if isinstance(queued, list):
                    delivery_ids = [int(i) for i in queued]
                await db.commit()
                accounts_synced += 1
                lines_new += sync_res.lines_new
                auto_settled_invoices += sync_res.auto_settled_invoices_count
                auto_settled_supplier_invoices += sync_res.auto_settled_supplier_invoices_count
            except OpenBankingRateLimitedError:
                await db.rollback()
                limited_acct = await db.scalar(
                    select(BankConnectedAccount).where(
                        BankConnectedAccount.id == acct_id,
                        BankConnectedAccount.company_id == company_id,
                    )
                )
                if limited_acct is not None:
                    if limited_acct.auto_sync_window_date != oslo_today:
                        limited_acct.auto_sync_window_date = oslo_today
                        limited_acct.auto_sync_window_count = 1
                    else:
                        limited_acct.auto_sync_window_count += 1
                    limited_acct.last_auto_sync_at = ref_now
                    await db.commit()
                accounts_rate_limited += 1
                logger.warning(
                    "ZTL unattended AIS sync hit bank daily access limit for company=%s "
                    "connected_account=%s; backing off until next pacing window",
                    company_id,
                    acct_id,
                )
            except Exception as exc:
                await db.rollback()
                errors += 1
                logger.warning(
                    "ZTL unattended AIS sync failed for company=%s connected_account=%s (%s)",
                    company_id,
                    acct_id,
                    type(exc).__name__,
                )
        if deliver_webhooks and delivery_ids:
            await webhook_service.deliver_queued_by_ids(
                sessions, delivery_ids, transport=webhook_transport
            )

    return (
        accounts_synced,
        lines_new,
        auto_settled_invoices,
        auto_settled_supplier_invoices,
        accounts_rate_limited,
        errors,
    )


async def sync_once(
    sessions: async_sessionmaker[AsyncSession],
    storage: DocumentStorage | Callable[[], DocumentStorage],
    *,
    client: ZtlClient = ZTL_CLIENT,
    sync_ais: bool = True,
    now: datetime | None = None,
    deliver_webhooks: bool | None = None,
    webhook_transport: httpx.AsyncBaseTransport | None = None,
) -> ZtlSweepSummary:
    """Run one complete ZTL background sweep across onboardings, payments, consents, and AIS.

    Returns an empty :class:`ZtlSweepSummary` immediately when ZTL credentials
    are not configured. Serialized per event loop so concurrent runs never
    collide or double-spend PSD2 RTS daily AIS quotas.
    """
    if ztl.resolve_credentials() is None:
        return ZtlSweepSummary()

    from myntos.api.v1 import webhooks as webhooks_api

    effective_transport = (
        webhook_transport if webhook_transport is not None else webhooks_api.get_webhook_transport()
    )
    should_deliver = (
        deliver_webhooks if deliver_webhooks is not None else (effective_transport is not None)
    )

    ref_now = as_utc(now or utc_now())
    async with _sweep_lock():
        onboardings_updated, ob_errors = await _sweep_onboardings(
            sessions, client=client, ref_now=ref_now
        )
        payments_updated, pay_errors = await _sweep_payments(
            sessions,
            client=client,
            ref_now=ref_now,
            deliver_webhooks=should_deliver,
            webhook_transport=effective_transport,
        )
        consents_updated, consents_expiring_soon, consent_errors = await _sweep_consents(
            sessions,
            client=client,
            ref_now=ref_now,
            deliver_webhooks=should_deliver,
            webhook_transport=effective_transport,
        )
        accounts_synced = 0
        lines_new = 0
        auto_settled_invoices = 0
        auto_settled_supplier_invoices = 0
        accounts_rate_limited = 0
        ais_errors = 0
        if sync_ais:
            (
                accounts_synced,
                lines_new,
                auto_settled_invoices,
                auto_settled_supplier_invoices,
                accounts_rate_limited,
                ais_errors,
            ) = await _sweep_ais_accounts(
                sessions,
                storage,
                client=client,
                ref_now=ref_now,
                deliver_webhooks=should_deliver,
                webhook_transport=effective_transport,
            )

        return ZtlSweepSummary(
            onboardings_updated=onboardings_updated,
            payments_updated=payments_updated,
            consents_updated=consents_updated,
            consents_expiring_soon=consents_expiring_soon,
            accounts_synced=accounts_synced,
            lines_new=lines_new,
            auto_settled_invoices=auto_settled_invoices,
            auto_settled_supplier_invoices=auto_settled_supplier_invoices,
            accounts_rate_limited=accounts_rate_limited,
            errors=ob_errors + pay_errors + consent_errors + ais_errors,
        )


async def sweep_and_report(
    sessions: async_sessionmaker[AsyncSession],
    storage: DocumentStorage | Callable[[], DocumentStorage],
    *,
    client: ZtlClient = ZTL_CLIENT,
) -> ZtlSweepSummary:
    """Execute one background sweep round and log zero-PII operational counts."""
    if ztl.resolve_credentials() is None:
        return ZtlSweepSummary()
    try:
        summary = await sync_once(sessions, storage, client=client, deliver_webhooks=True)
    except BankStatementError as exc:
        logger.warning("ZTL background sweep stopped after provider error (%s)", type(exc).__name__)
        return ZtlSweepSummary(errors=1)
    except Exception:
        logger.exception("Unexpected error during ZTL background sweep")
        return ZtlSweepSummary(errors=1)

    if (
        summary.onboardings_updated
        or summary.payments_updated
        or summary.consents_updated
        or summary.accounts_synced
        or summary.errors
    ):
        logger.info(
            "ZTL sweep completed: onboardings=%d payments=%d consents=%d expiring_soon=%d "
            "accounts_synced=%d lines_new=%d auto_settled_invoices=%d "
            "auto_settled_supplier_invoices=%d rate_limited=%d errors=%d",
            summary.onboardings_updated,
            summary.payments_updated,
            summary.consents_updated,
            summary.consents_expiring_soon,
            summary.accounts_synced,
            summary.lines_new,
            summary.auto_settled_invoices,
            summary.auto_settled_supplier_invoices,
            summary.accounts_rate_limited,
            summary.errors,
        )
    return summary


async def sweep_regularly(
    sessions: async_sessionmaker[AsyncSession],
    storage: DocumentStorage | Callable[[], DocumentStorage],
) -> None:
    """Background loop started by FastAPI lifespan. Silent when disabled or unconfigured."""
    interval = get_settings().ztl_sweep_interval_seconds
    if interval <= 0:
        return
    await asyncio.sleep(_FIRST_SWEEP_DELAY_SECONDS)
    while True:
        interval = get_settings().ztl_sweep_interval_seconds
        if interval <= 0:
            return
        await sweep_and_report(sessions, storage)
        await asyncio.sleep(_next_sweep_sleep_seconds(interval))


# --- Operator CLI ---------------------------------------------------------------


def _select_subscription(
    subs: tuple[ZtlWebhookSubscription, ...],
    *,
    subscription_id: str | None,
    target_url: str | None,
) -> ZtlWebhookSubscription | None:
    if subscription_id:
        wanted = subscription_id.strip()
        for sub in subs:
            if sub.subscription_id == wanted:
                return sub
        return None
    if target_url:
        wanted_url = target_url.strip().rstrip("/")
        for sub in subs:
            if sub.target_url.rstrip("/") == wanted_url:
                return sub
    if len(subs) == 1:
        return subs[0]
    return None


def _write_secret_file(path: Path, secret: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"ZTL_WEBHOOK_SIGNING_SECRET={secret}\n")
    except Exception:
        os.close(fd)
        raise


def _resolve_bearer_from_env(bearer_env: str | None) -> str | None:
    if not bearer_env:
        return None
    env_name = bearer_env.strip()
    raw = os.environ.get(env_name, "").strip()
    if raw:
        return raw
    if env_name == "ZTL_WEBHOOK_BEARER_TOKEN":
        token = get_settings().ztl_webhook_bearer_token
        if token is not None and token.get_secret_value().strip():
            return token.get_secret_value().strip()
    return None


async def _cmd_check(client: ZtlClient = ZTL_CLIENT) -> int:
    settings = get_settings()
    creds = ztl.resolve_credentials()
    env = ztl.resolve_environment()
    print(f"environment:                {env}")
    if creds is None:
        print("credentials:                MISSING")
        return 1
    print(f"api_base_url:               {creds.api_base_url}")
    print(f"oidc_base_url:              {creds.oidc_base_url}")
    print(f"onboarding_base_url:        {creds.onboarding_base_url}")
    print(f"partner_id_set:             {bool(creds.partner_id)}")
    print(f"webhook_secret_configured:  {settings.ztl_webhook_configured}")

    await client._get_access_token(creds, force_refresh=True)
    print("oauth2_token:               OK")

    bank_counts: list[str] = []
    for cc in ("NO", "SE", "DK"):
        banks = await client.list_supported_banks(cc, force_refresh=True)
        bank_counts.append(f"{cc}={len(banks)}")
    print(f"supported_banks:            {', '.join(bank_counts)}")

    company_types = await client.list_supported_company_types("NO")
    codes = ", ".join(ct.code for ct in company_types) or "-"
    print(f"supported_company_types_no: {len(company_types)} ({codes})")

    subs = await client.list_webhook_subscriptions()
    print(f"webhook_subscriptions:      {len(subs)}")
    for sub in subs:
        print(
            f"  - id={sub.subscription_id} enabled={sub.enabled} "
            f"url={sub.target_url} bearer={sub.has_bearer_token} "
            f"events={','.join(sub.event_types)}"
        )
    return 0


async def _cmd_status(client: ZtlClient = ZTL_CLIENT) -> int:
    settings = get_settings()
    creds = ztl.resolve_credentials()
    print(f"environment:                {ztl.resolve_environment()}")
    print(f"api_base_url:               {creds.api_base_url if creds else '-'}")
    print(f"webhook_secret_configured:  {settings.ztl_webhook_configured}")
    subs = await client.list_webhook_subscriptions()
    print(f"subscriptions:              {len(subs)}")
    for sub in subs:
        print(
            f"\n[{sub.subscription_id}] enabled={sub.enabled} "
            f"bearer={sub.has_bearer_token} url={sub.target_url}"
        )
        print(f"  events: {', '.join(sub.event_types)}")
        page = await client.list_webhook_deliveries(sub.subscription_id, limit=50)
        counts = Counter(d.status for d in page.deliveries)
        summary_str = ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) if counts else "none"
        print(f"  recent_deliveries ({len(page.deliveries)}): {summary_str}")
        if page.deliveries:
            latest = page.deliveries[0]
            print(
                f"  latest: id={latest.delivery_id} event={latest.event_type} "
                f"status={latest.status} http={latest.last_response_code or '-'} "
                f"attempts={latest.attempt_count}"
            )
    return 0


async def _cmd_on(
    *,
    target_url: str,
    event_types: list[str],
    bearer_env: str | None,
    secret_out: Path | None,
    client: ZtlClient = ZTL_CLIENT,
) -> int:
    bearer_token = _resolve_bearer_from_env(bearer_env)
    if bearer_env and not bearer_token:
        print(f"Environment variable {bearer_env} is empty or unset; aborting.")
        return 1

    subs = await client.list_webhook_subscriptions()
    existing = _select_subscription(subs, subscription_id=None, target_url=target_url)
    if existing is not None:
        updated = await client.update_webhook_subscription(
            existing.subscription_id,
            target_url=target_url,
            event_types=event_types,
        )
        if bearer_token:
            updated = await client.rotate_webhook_bearer_token(
                updated.subscription_id, bearer_token=bearer_token
            )
        print(
            f"Updated ZTL webhook subscription {updated.subscription_id} "
            f"-> {updated.target_url} ({', '.join(updated.event_types)})"
        )
        return 0

    created = await client.create_webhook_subscription(
        target_url=target_url,
        event_types=event_types,
        bearer_token=bearer_token,
    )
    print(
        f"Created ZTL webhook subscription {created.subscription.subscription_id} "
        f"-> {created.subscription.target_url} ({', '.join(created.subscription.event_types)})"
    )
    if secret_out is not None:
        _write_secret_file(secret_out, created.signing_secret)
        print(f"Saved one-time signing secret (mode 0600) to {secret_out}")
    else:
        print(
            "One-time signing secret (store in ZTL_WEBHOOK_SIGNING_SECRET and restart backend):\n"
            f"    ZTL_WEBHOOK_SIGNING_SECRET={created.signing_secret}"
        )
    return 0


async def _cmd_off(
    *,
    subscription_id: str | None,
    target_url: str | None,
    client: ZtlClient = ZTL_CLIENT,
) -> int:
    subs = await client.list_webhook_subscriptions()
    target = _select_subscription(subs, subscription_id=subscription_id, target_url=target_url)
    if target is None:
        print("No matching ZTL webhook subscription found.")
        return 1
    await client.delete_webhook_subscription(target.subscription_id)
    print(f"Deleted ZTL webhook subscription {target.subscription_id} ({target.target_url}).")
    return 0


async def _cmd_test(
    *,
    subscription_id: str | None,
    target_url: str | None,
    client: ZtlClient = ZTL_CLIENT,
) -> int:
    subs = await client.list_webhook_subscriptions()
    target = _select_subscription(subs, subscription_id=subscription_id, target_url=target_url)
    if target is None:
        print("No matching ZTL webhook subscription found.")
        return 1
    result = await client.test_webhook_subscription(target.subscription_id)
    print(f"subscription_id: {target.subscription_id}")
    print(f"delivery_id:     {result.delivery_id}")
    print(f"succeeded:       {result.succeeded}")
    if result.error:
        print(f"error:           {result.error}")
    return 0 if result.succeeded else 1


async def _cmd_deliveries(
    *,
    subscription_id: str | None,
    target_url: str | None,
    status_filter: str | None,
    cursor: str | None,
    limit: int,
    client: ZtlClient = ZTL_CLIENT,
) -> int:
    subs = await client.list_webhook_subscriptions()
    target = _select_subscription(subs, subscription_id=subscription_id, target_url=target_url)
    if target is None:
        print("No matching ZTL webhook subscription found.")
        return 1
    page = await client.list_webhook_deliveries(
        target.subscription_id,
        cursor=cursor,
        status=status_filter,
        limit=limit,
    )
    print(f"subscription_id: {target.subscription_id} ({len(page.deliveries)} deliveries)")
    for d in page.deliveries:
        created = d.created_at.isoformat() if d.created_at else "-"
        http_label = str(d.last_response_code or "-")
        print(
            f"  {d.delivery_id}  {d.status:<11}  http={http_label:<4} "
            f"attempts={d.attempt_count:<2}  {d.event_type}  {created}"
            + (f"  err={d.last_error}" if d.last_error else "")
        )
    if page.next_cursor:
        print(f"next_cursor:     {page.next_cursor}")
    return 0


async def _cmd_retry(
    *,
    delivery_id: str,
    subscription_id: str | None,
    target_url: str | None,
    client: ZtlClient = ZTL_CLIENT,
) -> int:
    subs = await client.list_webhook_subscriptions()
    target = _select_subscription(subs, subscription_id=subscription_id, target_url=target_url)
    if target is None:
        print("No matching ZTL webhook subscription found.")
        return 1
    res = await client.retry_webhook_delivery(target.subscription_id, delivery_id)
    print(f"Queued retry for delivery {res.delivery_id} on subscription {target.subscription_id}.")
    return 0


async def _cmd_rotate_secret(
    *,
    subscription_id: str | None,
    target_url: str | None,
    secret_out: Path | None,
    client: ZtlClient = ZTL_CLIENT,
) -> int:
    subs = await client.list_webhook_subscriptions()
    target = _select_subscription(subs, subscription_id=subscription_id, target_url=target_url)
    if target is None:
        print("No matching ZTL webhook subscription found.")
        return 1
    rotated = await client.rotate_webhook_secret(target.subscription_id)
    print(f"Rotated signing secret for subscription {rotated.subscription_id}.")
    if secret_out is not None:
        _write_secret_file(secret_out, rotated.signing_secret)
        print(f"Saved rotated signing secret (mode 0600) to {secret_out}")
    else:
        print(
            "One-time signing secret (update ZTL_WEBHOOK_SIGNING_SECRET and restart backend):\n"
            f"    ZTL_WEBHOOK_SIGNING_SECRET={rotated.signing_secret}"
        )
    return 0


async def _cmd_sweep(*, sync_ais: bool, client: ZtlClient = ZTL_CLIENT) -> int:
    sessions = get_session_factory()
    summary = await sync_once(sessions, get_storage, client=client, sync_ais=sync_ais)
    print(f"onboardings_updated:   {summary.onboardings_updated}")
    print(f"payments_updated:      {summary.payments_updated}")
    print(f"consents_updated:      {summary.consents_updated}")
    print(f"consents_expiring_soon:{summary.consents_expiring_soon}")
    print(f"accounts_synced:       {summary.accounts_synced}")
    print(f"lines_new:             {summary.lines_new}")
    print(f"accounts_rate_limited: {summary.accounts_rate_limited}")
    print(f"errors:                {summary.errors}")
    return 0 if summary.errors == 0 else 1


def main(argv: list[str] | None = None, *, client: ZtlClient = ZTL_CLIENT) -> int:
    """Operator CLI for ZTL Payment V2 connectivity, webhooks, and background sweeps."""
    settings = get_settings()
    parser = argparse.ArgumentParser(
        prog="python -m myntos.integrations.ztl_sync",
        description="Manage ZTL Payment V2 connectivity, webhook subscriptions, and PSD2 sweeps.",
    )
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("check", help="Read-only connectivity, bank, company-type, and webhook check.")
    sub.add_parser("status", help="List configured ZTL webhook subscriptions and delivery stats.")

    p_on = sub.add_parser("on", help="Create or update the ZTL webhook subscription.")
    p_on.add_argument(
        "--url",
        default=settings.ztl_webhook_url,
        help="Target HTTPS webhook URL (default: ZTL_WEBHOOK_URL).",
    )
    p_on.add_argument(
        "--bearer-env",
        default=None,
        help="Optional env var holding the webhook bearer token (never pass secrets on CLI).",
    )
    p_on.add_argument(
        "--event-types",
        nargs="+",
        default=list(DEFAULT_WEBHOOK_EVENT_TYPES),
        help="ZTL webhook event types to subscribe to.",
    )
    p_on.add_argument(
        "--secret-out",
        type=Path,
        default=None,
        help="Write the one-time signing secret to a mode-0600 file instead of stdout.",
    )

    p_off = sub.add_parser("off", help="Delete the matching ZTL webhook subscription.")
    p_off.add_argument("--id", dest="subscription_id", default=None)
    p_off.add_argument("--url", default=settings.ztl_webhook_url)

    p_test = sub.add_parser("test", help="Trigger a ZTL webhook.test delivery.")
    p_test.add_argument("--id", dest="subscription_id", default=None)
    p_test.add_argument("--url", default=settings.ztl_webhook_url)

    p_deliv = sub.add_parser("deliveries", help="List recent webhook deliveries.")
    p_deliv.add_argument("--id", dest="subscription_id", default=None)
    p_deliv.add_argument("--url", default=settings.ztl_webhook_url)
    p_deliv.add_argument(
        "--status",
        choices=("PENDING", "IN_PROGRESS", "DELIVERED", "FAILED"),
        default=None,
    )
    p_deliv.add_argument("--cursor", default=None)
    p_deliv.add_argument("--limit", type=int, default=20)

    p_retry = sub.add_parser("retry", help="Queue a manual retry for a webhook delivery.")
    p_retry.add_argument("delivery_id")
    p_retry.add_argument("--id", dest="subscription_id", default=None)
    p_retry.add_argument("--url", default=settings.ztl_webhook_url)

    p_rot = sub.add_parser("rotate-secret", help="Rotate the ZTL webhook HMAC signing secret.")
    p_rot.add_argument("--id", dest="subscription_id", default=None)
    p_rot.add_argument("--url", default=settings.ztl_webhook_url)
    p_rot.add_argument("--secret-out", type=Path, default=None)

    p_sweep = sub.add_parser("sweep", help="Run one ZTL background sweep pass now.")
    p_sweep.add_argument("--no-ais", action="store_true", help="Skip unattended AIS sync.")

    args = parser.parse_args(argv)

    if args.action == "check":
        return asyncio.run(_cmd_check(client=client))
    if args.action == "status":
        return asyncio.run(_cmd_status(client=client))
    if args.action == "on":
        return asyncio.run(
            _cmd_on(
                target_url=args.url,
                event_types=args.event_types,
                bearer_env=args.bearer_env,
                secret_out=args.secret_out,
                client=client,
            )
        )
    if args.action == "off":
        return asyncio.run(
            _cmd_off(
                subscription_id=args.subscription_id,
                target_url=args.url,
                client=client,
            )
        )
    if args.action == "test":
        return asyncio.run(
            _cmd_test(
                subscription_id=args.subscription_id,
                target_url=args.url,
                client=client,
            )
        )
    if args.action == "deliveries":
        return asyncio.run(
            _cmd_deliveries(
                subscription_id=args.subscription_id,
                target_url=args.url,
                status_filter=args.status,
                cursor=args.cursor,
                limit=args.limit,
                client=client,
            )
        )
    if args.action == "retry":
        return asyncio.run(
            _cmd_retry(
                delivery_id=args.delivery_id,
                subscription_id=args.subscription_id,
                target_url=args.url,
                client=client,
            )
        )
    if args.action == "rotate-secret":
        return asyncio.run(
            _cmd_rotate_secret(
                subscription_id=args.subscription_id,
                target_url=args.url,
                secret_out=args.secret_out,
                client=client,
            )
        )
    if args.action == "sweep":
        return asyncio.run(_cmd_sweep(sync_ais=not args.no_ais, client=client))
    return 2


if __name__ == "__main__":  # pragma: no cover - operator CLI
    raise SystemExit(main())
