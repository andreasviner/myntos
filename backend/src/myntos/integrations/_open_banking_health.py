"""Consent health, 90/180-day PSD2 renewal reminders, and supersession helpers.

Provider-agnostic Open Banking consent lifecycle evaluation used across
:mod:`myntos.integrations.open_banking`, client portfolios, dashboards,
liquidity views, and background sweeps.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from myntos.core.clock import as_utc, utc_now
from myntos.domain.bank.payment_models import BankConsent, BankConsentStatus

# Days before PSD2 consent expiry when Myntos displays a renewal reminder.
RENEWAL_REMINDER_DAYS = 14

_ACTIVE_CONSENT_STATUSES: frozenset[str] = frozenset(
    {BankConsentStatus.AKTIV.value, BankConsentStatus.UTLOP_SNART.value}
)


@dataclass(frozen=True)
class ConsentHealth:
    """Computed expiry and renewal-reminder state for one :class:`BankConsent`."""

    effective_status: str
    days_until_expiry: int | None
    needs_renewal_reminder: bool
    renewal_message: str | None


class ConnectedAccountRef(Protocol):
    """Minimal account fields used to match accounts across renewed bank consents."""

    @property
    def consent_id(self) -> int: ...

    @property
    def company_bank_account_id(self) -> int | None: ...

    @property
    def bban(self) -> str | None: ...

    @property
    def iban(self) -> str | None: ...

    @property
    def external_account_id(self) -> str | None: ...


def consent_was_granted(
    consent: BankConsent,
    *,
    has_connected_accounts: bool = False,
) -> bool:
    """True when a consent was actually approved (not an abandoned BankID attempt).

    Live PSD2 consents set ``granted_at`` the moment status reaches ``VALID``
    (``aktiv``). Consents in ``aktiv``/``utlop_snart``, with a prior
    ``last_synced_at``, or with discovered connected accounts are also treated
    as granted so legacy or test fixtures that omit ``granted_at`` behave
    accurately.
    """
    return (
        consent.granted_at is not None
        or consent.last_synced_at is not None
        or has_connected_accounts
        or consent.status in _ACTIVE_CONSENT_STATUSES
    )


def evaluate_consent_health(
    consent: BankConsent,
    *,
    now: datetime | None = None,
    has_connected_accounts: bool = False,
) -> ConsentHealth:
    """Evaluate expiry, effective status, and 90/180-day PSD2 renewal reminder."""
    reference_now = as_utc(now or utc_now())
    if consent.status in {
        BankConsentStatus.TILBAKEKALT.value,
        BankConsentStatus.FEILET.value,
    }:
        return ConsentHealth(
            effective_status=consent.status,
            days_until_expiry=None,
            needs_renewal_reminder=False,
            renewal_message=None,
        )

    # An uncompleted BankID authorization (``venter``) was never granted, so its
    # timeout must never ask the user to "renew" a connection they never had.
    if consent.status == BankConsentStatus.VENTER.value:
        if consent.expires_at is not None and as_utc(consent.expires_at) <= reference_now:
            return ConsentHealth(
                effective_status=BankConsentStatus.UTLOPT.value,
                days_until_expiry=None,
                needs_renewal_reminder=False,
                renewal_message=None,
            )
        return ConsentHealth(
            effective_status=BankConsentStatus.VENTER.value,
            days_until_expiry=None,
            needs_renewal_reminder=False,
            renewal_message=None,
        )

    # A consent already marked ``utlopt`` (e.g. provider reported EXPIRED) never has
    # remaining days even if its initial fallback ``expires_at`` is still ahead.
    if consent.status == BankConsentStatus.UTLOPT.value:
        if not consent_was_granted(consent, has_connected_accounts=has_connected_accounts):
            return ConsentHealth(
                effective_status=BankConsentStatus.UTLOPT.value,
                days_until_expiry=None,
                needs_renewal_reminder=False,
                renewal_message=None,
            )
        return ConsentHealth(
            effective_status=BankConsentStatus.UTLOPT.value,
            days_until_expiry=0,
            needs_renewal_reminder=True,
            renewal_message=(
                f"PSD2-samtykket ({consent.valid_days} dager) har utløpt. "
                "Forny samtykket med BankID for å gjenoppta automatisk banksynkronisering."
            ),
        )

    if consent.expires_at is None:
        is_soon = consent.status == BankConsentStatus.UTLOP_SNART.value
        return ConsentHealth(
            effective_status=consent.status,
            days_until_expiry=None,
            needs_renewal_reminder=is_soon,
            renewal_message=(
                "PSD2-samtykket utløper snart. "
                "Forny samtykket snart for å unngå opphold i banktransaksjonene."
                if is_soon
                else None
            ),
        )
    expires_utc = as_utc(consent.expires_at)
    delta_seconds = (expires_utc - reference_now).total_seconds()
    days_remaining = int(delta_seconds // 86400)

    if delta_seconds <= 0:
        return ConsentHealth(
            effective_status=BankConsentStatus.UTLOPT.value,
            days_until_expiry=0,
            needs_renewal_reminder=True,
            renewal_message=(
                f"PSD2-samtykket ({consent.valid_days} dager) har utløpt. "
                "Forny samtykket med BankID for å gjenoppta automatisk banksynkronisering."
            ),
        )
    if days_remaining <= RENEWAL_REMINDER_DAYS and consent.status in _ACTIVE_CONSENT_STATUSES:
        return ConsentHealth(
            effective_status=BankConsentStatus.UTLOP_SNART.value,
            days_until_expiry=days_remaining,
            needs_renewal_reminder=True,
            renewal_message=(
                f"PSD2-samtykket utløper om {days_remaining} dager. "
                "Forny samtykket snart for å unngå opphold i banktransaksjonene."
            ),
        )
    effective = (
        BankConsentStatus.AKTIV.value
        if consent.status in _ACTIVE_CONSENT_STATUSES
        else consent.status
    )
    return ConsentHealth(
        effective_status=effective,
        days_until_expiry=days_remaining,
        needs_renewal_reminder=False,
        renewal_message=None,
    )


def _connected_account_identity(acct: ConnectedAccountRef) -> str | None:
    """Stable per-account key matching the same bank account across renewed consents."""
    raw_bban = re.sub(r"[\s.-]+", "", (acct.bban or "").strip().upper())
    if raw_bban.startswith("NO") and len(raw_bban) == 15 and raw_bban[4:].isdigit():
        raw_bban = raw_bban[4:]
    if raw_bban:
        return f"bban:{raw_bban}"
    raw_iban = re.sub(r"[\s.-]+", "", (acct.iban or "").strip().upper())
    if raw_iban.startswith("NO") and len(raw_iban) == 15 and raw_iban[4:].isdigit():
        return f"bban:{raw_iban[4:]}"
    if raw_iban:
        return f"iban:{raw_iban}"
    if acct.company_bank_account_id is not None:
        return f"ba:{acct.company_bank_account_id}"
    ext = (acct.external_account_id or "").strip()
    return f"ext:{ext}" if ext else None


def _consent_covers_scope(replacement: BankConsent, target: BankConsent) -> bool:
    """True when ``replacement`` covers the same bank/branch/usage/account scope as ``target``."""
    if replacement.company_id != target.company_id or replacement.provider != target.provider:
        return False
    rep_bic = (replacement.bic or "").strip().upper()
    tgt_bic = (target.bic or "").strip().upper()
    if rep_bic and tgt_bic:
        if rep_bic != tgt_bic:
            return False
        rep_branch = (replacement.bank_branch or "").strip().upper()
        tgt_branch = (target.bank_branch or "").strip().upper()
        if rep_branch != tgt_branch:
            return False
        rep_usage = (replacement.usage or "BUSINESS").strip().upper()
        tgt_usage = (target.usage or "BUSINESS").strip().upper()
        if rep_usage != tgt_usage:
            return False
        return (
            replacement.bank_account_id is None
            or replacement.bank_account_id == target.bank_account_id
        )
    return (
        replacement.bank_account_id is not None
        and replacement.bank_account_id == target.bank_account_id
    )


def _consent_order_key(consent: BankConsent) -> tuple[datetime, int]:
    """Monotonic recency key so newer expired consents supersede older ones without cycles."""
    ts = consent.granted_at or consent.created_at
    ts_utc = as_utc(ts) if ts is not None else as_utc(datetime(1970, 1, 1))
    return (ts_utc, consent.id or 0)


def _is_same_consent(a: BankConsent, b: BankConsent) -> bool:
    if a is b:
        return True
    return a.id is not None and b.id is not None and a.id == b.id


def _is_consent_superseded(
    target: BankConsent,
    target_health: ConsentHealth,
    evaluated: Sequence[tuple[BankConsent, ConsentHealth]],
    accounts_by_consent: dict[int, set[str]],
) -> bool:
    """True when a newer active (or newer expired) consent already covers ``target``."""
    qualifying: list[BankConsent] = []
    for candidate, cand_health in evaluated:
        if _is_same_consent(candidate, target):
            continue
        if not _consent_covers_scope(candidate, target):
            continue
        if target_health.effective_status == BankConsentStatus.UTLOPT.value:
            if cand_health.effective_status in _ACTIVE_CONSENT_STATUSES or (
                cand_health.effective_status == BankConsentStatus.UTLOPT.value
                and cand_health.needs_renewal_reminder
                and _consent_order_key(candidate) > _consent_order_key(target)
            ):
                qualifying.append(candidate)
        elif target_health.effective_status == BankConsentStatus.UTLOP_SNART.value:
            if cand_health.effective_status != BankConsentStatus.AKTIV.value:
                continue
            if (
                candidate.expires_at is None
                or target.expires_at is None
                or as_utc(candidate.expires_at) > as_utc(target.expires_at)
            ):
                qualifying.append(candidate)

    if not qualifying:
        return False

    target_accounts = accounts_by_consent.get(target.id, set()) if target.id is not None else set()
    if not target_accounts:
        return True
    covered_accounts: set[str] = set()
    for rep in qualifying:
        if rep.id is not None:
            covered_accounts.update(accounts_by_consent.get(rep.id, set()))
    return target_accounts <= covered_accounts


def evaluate_company_consents(
    consents: Sequence[BankConsent],
    *,
    connected_accounts: Sequence[ConnectedAccountRef] | None = None,
    now: datetime | None = None,
) -> list[tuple[BankConsent, ConsentHealth]]:
    """Evaluate every consent on one company, suppressing stale superseded reminders."""
    ref_now = as_utc(now or utc_now())
    accounts_by_consent: dict[int, set[str]] = {}
    consents_with_accounts: set[int] = set()
    if connected_accounts is not None:
        for acct in connected_accounts:
            consents_with_accounts.add(acct.consent_id)
            ident = _connected_account_identity(acct)
            if ident is not None:
                accounts_by_consent.setdefault(acct.consent_id, set()).add(ident)

    base_evaluated: list[tuple[BankConsent, ConsentHealth]] = [
        (
            consent,
            evaluate_consent_health(
                consent,
                now=ref_now,
                has_connected_accounts=(
                    consent.id is not None and consent.id in consents_with_accounts
                ),
            ),
        )
        for consent in consents
    ]

    resolved: list[tuple[BankConsent, ConsentHealth]] = []
    for consent, health in base_evaluated:
        if health.needs_renewal_reminder and _is_consent_superseded(
            consent, health, base_evaluated, accounts_by_consent
        ):
            resolved.append(
                (
                    consent,
                    ConsentHealth(
                        effective_status=health.effective_status,
                        days_until_expiry=health.days_until_expiry,
                        needs_renewal_reminder=False,
                        renewal_message=None,
                    ),
                )
            )
        else:
            resolved.append((consent, health))
    return resolved
