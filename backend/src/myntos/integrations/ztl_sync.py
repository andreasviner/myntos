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

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from weakref import WeakKeyDictionary

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.db.session import release_db_before_io
from myntos.domain.bank.errors import (
    BankStatementError,
    OpenBankingRateLimitedError,
    OpenBankingRemoteError,
)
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
from myntos.integrations.ztl import ZTL_CLIENT, ZtlClient
from myntos.integrations.ztl_service import (
    ACTIVE_CONSENT_STATUSES,
    FINAL_ONBOARDING_STATUSES,
    FINAL_PAYMENT_STATUSES,
)
from myntos.integrations.ztl_service._sync_schedule import (
    _current_day_slot_utc,
    _min_auto_sync_gap,
    _next_sweep_sleep_seconds,
    _resolve_auto_sync_slots,
    clear_ais_failure_backoff,
    is_ais_in_failure_backoff,
    record_ais_failure,
    reset_ais_failure_backoff,
)
from myntos.integrations.ztl_sync_cli import main
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

_FIRST_SWEEP_DELAY_SECONDS = 45
_PAYMENT_POLL_WINDOW = timedelta(days=45)
_PENDING_CONSENT_POLL_WINDOW = timedelta(hours=48)
_AUTO_SYNC_OVERLAP_DAYS = 14

_sweep_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()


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
                        Company.is_test.is_(False),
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
                ext_onboarding_id = ob.external_onboarding_id
                country_code = ob.country_code
                organization_number = ob.organization_number

                # Release DB before slow ZTL HTTP calls, then re-lock FOR UPDATE
                # so concurrent cancel/webhook transitions are never overwritten.
                await release_db_before_io(db)
                st = await client.get_onboarding_status(ext_onboarding_id)
                intl_status: str | None = None
                if st.status == "Accepted":
                    try:
                        intl_status, _ = await client.get_international_payments_status(
                            country_code=country_code,
                            organization_number=organization_number,
                        )
                    except (OpenBankingRemoteError, BankStatementError, httpx.HTTPError):
                        logger.debug(
                            "ZTL international payments status unavailable during sweep "
                            "for company=%s onboarding=%s",
                            company_id,
                            ob_id,
                        )

                locked_ob = await db.scalar(
                    select(BankOnboarding)
                    .where(
                        BankOnboarding.id == ob_id,
                        BankOnboarding.company_id == company_id,
                    )
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if locked_ob is None or locked_ob.status in FINAL_ONBOARDING_STATUSES:
                    await db.rollback()
                    continue
                old_state = (
                    locked_ob.status,
                    locked_ob.signing_status,
                    locked_ob.international_payments_status,
                )
                locked_ob.status = st.status
                locked_ob.signing_status = st.signing_status
                locked_ob.signers_json = [
                    {
                        "name": s.name,
                        "status": s.status,
                        "signing_url": s.signing_url,
                        "signed_time": s.signed_time,
                    }
                    for s in st.signers
                ]
                locked_ob.last_ztl_request_id = st.ztl_request_id or locked_ob.last_ztl_request_id
                locked_ob.last_checked_at = ref_now
                locked_ob.updated_at = ref_now
                if intl_status:
                    locked_ob.international_payments_status = intl_status

                await db.commit()
                if (
                    locked_ob.status,
                    locked_ob.signing_status,
                    locked_ob.international_payments_status,
                ) != old_state:
                    updated += 1
            except (OpenBankingRemoteError, BankStatementError, httpx.HTTPError) as exc:
                await db.rollback()
                errors += 1
                logger.warning(
                    "ZTL sweep failed polling onboarding=%s company=%s (%s)",
                    ob_id,
                    company_id,
                    type(exc).__name__,
                )
            except Exception:
                await db.rollback()
                errors += 1
                logger.exception(
                    "Unexpected error in ZTL sweep polling onboarding=%s company=%s",
                    ob_id,
                    company_id,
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
                        Company.is_test.is_(False),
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
                    select(Company).where(
                        Company.id == company_id,
                        Company.closed_at.is_(None),
                        Company.is_test.is_(False),
                    )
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
            except (OpenBankingRemoteError, BankStatementError, httpx.HTTPError) as exc:
                await db.rollback()
                errors += 1
                logger.warning(
                    "ZTL sweep failed polling payment=%s company=%s (%s)",
                    instr_id,
                    company_id,
                    type(exc).__name__,
                )
            except Exception:
                await db.rollback()
                errors += 1
                logger.exception(
                    "Unexpected error in ZTL sweep polling payment=%s company=%s",
                    instr_id,
                    company_id,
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
                        Company.is_test.is_(False),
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
                    select(Company).where(
                        Company.id == company_id,
                        Company.closed_at.is_(None),
                        Company.is_test.is_(False),
                    )
                )
                if company is None:
                    continue
                consent = await db.scalar(
                    select(BankConsent).where(
                        BankConsent.id == consent_id,
                        BankConsent.company_id == company.id,
                    )
                )
                if consent is None or consent.status == BankConsentStatus.TILBAKEKALT.value:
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
                        locked = await db.scalar(
                            select(BankConsent)
                            .where(
                                BankConsent.id == consent_id,
                                BankConsent.company_id == company.id,
                            )
                            .with_for_update()
                            .execution_options(populate_existing=True)
                        )
                        if locked is None or locked.status == BankConsentStatus.TILBAKEKALT.value:
                            await db.rollback()
                            continue
                        consent = locked
                        if (
                            consent.status == BankConsentStatus.VENTER.value
                            and consent.expires_at is not None
                            and as_utc(consent.expires_at) <= ref_now
                        ):
                            consent.status = BankConsentStatus.UTLOPT.value
                            changed = True

                if consent.status in ACTIVE_CONSENT_STATUSES:
                    health = open_banking.evaluate_consent_health(consent, now=ref_now)
                    needs_status_write = (
                        health.effective_status == BankConsentStatus.UTLOPT.value
                        or (
                            health.effective_status == BankConsentStatus.UTLOP_SNART.value
                            and consent.status != BankConsentStatus.UTLOP_SNART.value
                        )
                    )
                    if (
                        health.effective_status == BankConsentStatus.UTLOP_SNART.value
                        and not needs_status_write
                    ):
                        consents_expiring_soon += 1
                    elif needs_status_write:
                        locked = await db.scalar(
                            select(BankConsent)
                            .where(
                                BankConsent.id == consent_id,
                                BankConsent.company_id == company.id,
                            )
                            .with_for_update()
                            .execution_options(populate_existing=True)
                        )
                        if locked is None or locked.status == BankConsentStatus.TILBAKEKALT.value:
                            await db.rollback()
                            continue
                        consent = locked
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

                if changed and consent.status != BankConsentStatus.TILBAKEKALT.value:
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
            except (OpenBankingRemoteError, BankStatementError, httpx.HTTPError) as exc:
                await db.rollback()
                errors += 1
                logger.warning(
                    "ZTL sweep failed refreshing consent=%s company=%s (%s)",
                    consent_id,
                    company_id,
                    type(exc).__name__,
                )
            except Exception:
                await db.rollback()
                errors += 1
                logger.exception(
                    "Unexpected error in ZTL sweep refreshing consent=%s company=%s",
                    consent_id,
                    company_id,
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
        raw_rows = list(
            (
                await db.execute(
                    select(
                        BankConnectedAccount.id,
                        BankConnectedAccount.company_id,
                        BankConnectedAccount.company_bank_account_id,
                        BankConnectedAccount.bban,
                        BankConnectedAccount.iban,
                        BankConsent.status,
                    )
                    .join(BankConsent, BankConsent.id == BankConnectedAccount.consent_id)
                    .join(Company, Company.id == BankConnectedAccount.company_id)
                    .where(
                        Company.closed_at.is_(None),
                        Company.is_test.is_(False),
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

    if not raw_rows:
        return 0, 0, 0, 0, 0, 0

    # When multiple active consents cover the same physical bank account on a
    # company (e.g. proactive renewal before the older consent expires), keep
    # only the newest/strongest active connected account so background sweeps
    # never double-spend PSD2 daily quotas or mix consent-scoped IDs.
    best_by_physical: dict[tuple[int, str, str], tuple[tuple[int, int], int]] = {}
    for acct_id, company_id, ba_id, bban, iban, consent_status in raw_rows:
        bban_norm = ztl_service._normalise_bban(bban) or ztl_service._normalise_bban(iban)
        if bban_norm:
            phys_key = (company_id, "bban", bban_norm)
        elif ba_id is not None:
            phys_key = (company_id, "ba", str(ba_id))
        else:
            phys_key = (company_id, "acct", str(acct_id))
        status_rank = 2 if consent_status == BankConsentStatus.AKTIV.value else 1
        priority = (status_rank, acct_id)
        current_best = best_by_physical.get(phys_key)
        if current_best is None or priority > current_best[0]:
            best_by_physical[phys_key] = (priority, acct_id)

    selected_ids = {aid for _, aid in best_by_physical.values()}
    rows = [
        (acct_id, company_id) for acct_id, company_id, *_ in raw_rows if acct_id in selected_ids
    ]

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
                    select(Company).where(
                        Company.id == company_id,
                        Company.closed_at.is_(None),
                        Company.is_test.is_(False),
                    )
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

                if acct.last_auto_sync_at is not None and is_ais_in_failure_backoff(
                    acct_id, ref_now, sessions=sessions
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
                clear_ais_failure_backoff(acct_id, sessions=sessions)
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
            except (OpenBankingRemoteError, BankStatementError, httpx.HTTPError) as exc:
                await db.rollback()
                failures, _ = record_ais_failure(acct_id, ref_now, sessions=sessions)
                failed_acct = await db.scalar(
                    select(BankConnectedAccount).where(
                        BankConnectedAccount.id == acct_id,
                        BankConnectedAccount.company_id == company_id,
                    )
                )
                if failed_acct is not None:
                    if failed_acct.auto_sync_window_date != oslo_today:
                        failed_acct.auto_sync_window_date = oslo_today
                        failed_acct.auto_sync_window_count = 1
                    else:
                        failed_acct.auto_sync_window_count += 1
                    failed_acct.last_auto_sync_at = ref_now
                    await db.commit()
                errors += 1
                logger.warning(
                    "ZTL unattended AIS sync failed for company=%s connected_account=%s "
                    "(%s, consecutive_failures=%d)",
                    company_id,
                    acct_id,
                    type(exc).__name__,
                    failures,
                )
            except Exception:
                await db.rollback()
                failures, _ = record_ais_failure(acct_id, ref_now, sessions=sessions)
                failed_acct = await db.scalar(
                    select(BankConnectedAccount).where(
                        BankConnectedAccount.id == acct_id,
                        BankConnectedAccount.company_id == company_id,
                    )
                )
                if failed_acct is not None:
                    if failed_acct.auto_sync_window_date != oslo_today:
                        failed_acct.auto_sync_window_date = oslo_today
                        failed_acct.auto_sync_window_count = 1
                    else:
                        failed_acct.auto_sync_window_count += 1
                    failed_acct.last_auto_sync_at = ref_now
                    await db.commit()
                errors += 1
                logger.exception(
                    "Unexpected error in ZTL unattended AIS sync for company=%s "
                    "connected_account=%s (consecutive_failures=%d)",
                    company_id,
                    acct_id,
                    failures,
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


__all__ = [
    "ZtlSweepSummary",
    "_current_day_slot_utc",
    "_min_auto_sync_gap",
    "_next_sweep_sleep_seconds",
    "_resolve_auto_sync_slots",
    "clear_ais_failure_backoff",
    "is_ais_in_failure_backoff",
    "main",
    "record_ais_failure",
    "reset_ais_failure_backoff",
    "sweep_and_report",
    "sweep_regularly",
    "sync_once",
]


if __name__ == "__main__":  # pragma: no cover - operator CLI
    raise SystemExit(main())
