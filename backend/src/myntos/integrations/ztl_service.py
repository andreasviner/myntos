"""High-level ZTL V2 PSD2 orchestration services for Myntos.

Coordinates company onboarding, BankID bank consent, AIS account discovery,
real-time balances, live transaction sync into ``BankStatement`` /
``BankStatementLine``, domestic & cross-border/FX payment initiation, payroll
initiation, separate SCA approval, status polling, cancellation, paid-plan
gating, and idempotent inbound webhook handling.

Every company-scoped query filters strictly on ``company.id``
(``docs/company-isolation.md``), money is ``Decimal`` end-to-end, and logs
never include secrets, tokens, account numbers, or national IDs.
"""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import flag_modified

from myntos import ext
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.domain.bank import camt
from myntos.domain.bank.errors import (
    BankStatementConflictError,
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingConsentRequiredError,
    OpenBankingNotFoundError,
    OpenBankingOnboardingRequiredError,
    OpenBankingPlanRequiredError,
    UnknownStatementAccountError,
    UnsupportedStatementCurrencyError,
)
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    BankPaymentInstruction,
    BankPaymentKind,
    BankWebhookEvent,
    OpenBankingProviderCode,
    PaymentBatch,
    PaymentBatchStatus,
    PaymentItemStatus,
)
from myntos.domain.bank.service import _assert_same, _cut, _held_lines
from myntos.domain.faktura import kid as kid_module
from myntos.domain.ledger.bankkonto import validate_bank_account, validate_iban
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import BankAccountNotFoundError, InvalidBankAccountError
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.lonn.models import PayrollRun
from myntos.integrations import norgesbank, open_banking, ztl
from myntos.integrations.ztl import (
    ZTL_CLIENT,
    PsuContext,
    ZtlAccountEntry,
    ZtlApprovalResult,
    ZtlCancellationResult,
    ZtlClient,
    ZtlPayrollCancellationResult,
    ZtlScaChallenge,
    ZtlSupportedBank,
    canonical_entries_snapshot_bytes,
    default_consent_expiry,
    map_ztl_consent_status,
)
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

_OSLO_TZ = ZoneInfo("Europe/Oslo")
_SANDBOX_MOCK_BIC = "ZTLXDKXX"
_SANDBOX_MOCK_ACCOUNT_RE = re.compile(r"^\d{10,16}$")

# Final states according to ZTL API V2 docs.
FINAL_PAYMENT_STATUSES = frozenset({"Completed", "Rejected", "Cancelled", "Failed"})
FINAL_ONBOARDING_STATUSES = frozenset({"Accepted", "Rejected"})
FINAL_CONSENT_STATUSES = frozenset({"EXPIRED", "REVOKED", "REJECTED"})


def oslo_now(now: datetime | None = None) -> datetime:
    """Return current wall-clock time in ``Europe/Oslo``."""
    return as_utc(now or utc_now()).astimezone(_OSLO_TZ)


@dataclass(frozen=True)
class PlanAccessInfo:
    """Computed PSD2 subscription availability for one company."""

    allowed: bool
    paid_plan_required: bool
    plan_code: str | None = None
    plan_label: str | None = None
    message: str | None = None


@dataclass(frozen=True)
class SyncTransactionsResult:
    """Summary of one live AIS transaction sync into Myntos bank reconciliation."""

    connected_account: BankConnectedAccount
    statement_id: int | None
    from_date: date
    to_date: date
    lines_new: int
    lines_known: int
    skipped_unbooked: int
    booked_balance: Decimal | None
    available_balance: Decimal | None
    balance_currency: str | None
    ais_max_date_range_months: int | None = None
    ais_max_date_range_note: str | None = None


@dataclass(frozen=True)
class PaymentLineInput:
    """One domestic or cross-border payment instruction requested by a human."""

    creditor_name: str
    creditor_account: str
    amount: Decimal
    due_date: date
    currency: str = "NOK"
    creditor_country: str = "NO"
    creditor_bic: str | None = None
    kid: str | None = None
    message: str | None = None
    purpose_code: str = "SUPP"
    creditor_street: str | None = None
    creditor_building_number: str | None = None
    creditor_city: str | None = None
    creditor_post_code: str | None = None
    clearing_code: str | None = None
    regulatory_reporting_code: str | None = None
    regulatory_reporting_info: str | None = None
    end_to_end_id: str | None = None
    payment_batch_item_id: int | None = None


@dataclass(frozen=True)
class PayrollRecipientInput:
    """One employee salary payout line inside a live PSD2 payroll initiation."""

    name: str
    account: str
    amount: Decimal
    currency: str = "NOK"
    country: str = "NO"
    bic: str | None = None
    message: str | None = None
    kid: str | None = None
    street: str | None = None
    building_number: str | None = None
    city: str | None = None
    post_code: str | None = None
    end_to_end_id: str | None = None


@dataclass(frozen=True)
class InitiatePaymentsResult:
    """Result of creating one or more PSD2 payments (single, basket, or mixed)."""

    basket_group_id: str | None
    instructions: tuple[BankPaymentInstruction, ...]
    warnings: tuple[str, ...] = ()
    succeeded_count: int = 0
    failed_count: int = 0


@dataclass(frozen=True)
class InitiatePayrollResult:
    """Result of initiating live PSD2 payroll (splitting domestic vs international)."""

    payroll_instruction: BankPaymentInstruction | None
    international_instructions: tuple[BankPaymentInstruction, ...]
    requires_separate_sca: bool
    timing_note: str | None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ApproveInstructionsResult:
    """SCA approval outcome for one or more persisted payment/payroll instructions."""

    approval_id: str
    status: str
    sca: ZtlScaChallenge | None
    instruction_ids: tuple[int, ...]
    ztl_request_id: str | None = None


@dataclass(frozen=True)
class CancelInstructionResult:
    """Cancellation outcome for one persisted payment or payroll instruction."""

    instruction: BankPaymentInstruction
    cancellation_request_status: str
    sca: ZtlScaChallenge | None
    reason: str | None = None


@dataclass(frozen=True)
class WebhookHandlingResult:
    """Outcome of processing one verified inbound ZTL webhook event."""

    duplicate: bool
    event_type: str
    updated: bool
    resource_id: str | None = None


# --- Paid-plan gating -----------------------------------------------------------


async def evaluate_plan_access(
    db: AsyncSession,
    *,
    company: Company,
    now: datetime | None = None,
) -> PlanAccessInfo:
    """Check whether ``company`` may use live PSD2 Open Banking.

    In ``sandbox``, live PSD2 is always open so testing is free. In
    ``production`` (or whenever ``ZTL_REQUIRE_PAID_PLAN=true``), a paid
    subscription from the deployment's plan plugin is required because ZTL
    charges per onboarded company.
    """
    settings = get_settings()
    required = settings.ztl_paid_plan_required
    ref_now = as_utc(now or utc_now())
    policy = await ext.open_banking_plan_policy(db, company.id, now=ref_now)
    if not required:
        return PlanAccessInfo(
            allowed=True,
            paid_plan_required=False,
            plan_code=policy.plan_code,
            plan_label=policy.plan_label,
            message=None,
        )
    if policy.allowed:
        return PlanAccessInfo(
            allowed=True,
            paid_plan_required=True,
            plan_code=policy.plan_code,
            plan_label=policy.plan_label,
            message=None,
        )
    return PlanAccessInfo(
        allowed=False,
        paid_plan_required=True,
        plan_code=policy.plan_code,
        plan_label=policy.plan_label,
        message=policy.reason
        or (
            "Automatisk bankkobling (PSD2) krever en betalt plan i produksjon. "
            "På gratisplanen kan du fortsatt importere camt.053-kontoutskrifter, "
            "OCR/camt.054 og eksportere pain.001-betalingsfiler gratis."
        ),
    )


async def require_plan_access(
    db: AsyncSession, *, company: Company, now: datetime | None = None
) -> PlanAccessInfo:
    """Raise :class:`OpenBankingPlanRequiredError` (403) when PSD2 is gated on this plan."""
    access = await evaluate_plan_access(db, company=company, now=now)
    if not access.allowed:
        raise OpenBankingPlanRequiredError(
            access.message or "Automatisk bankkobling (PSD2) krever en betalt plan."
        )
    return access


# --- Timing & cutoff rules (Tests #24-26, #31-33) -------------------------------


def evaluate_salary_timing(due_date: date, *, now: datetime | None = None) -> str:
    """Validate Norwegian salary cutoff times (Oslo time) and return payout expectation.

    - Past due date -> 422.
    - Same-day salary initiated at or after 11:00 Oslo time -> 422 telling the
      user to choose the next business day (ZTL Acceptance Test #26).
    - Same-day salary before 11:00 -> expected credit ~15:30 (Test #25).
    - Next-day / future salary -> expected credit 09:30-10:00 on due date (Test #24).
    """
    local = oslo_now(now)
    today = local.date()
    if due_date < today:
        raise InvalidOpenBankingRequestError(
            "Forfallsdato for lønn kan ikke ligge tilbake i tid. "
            "Velg i dag eller en fremtidig virkedag."
        )
    if due_date == today:
        if local.time() >= time(11, 0):
            raise InvalidOpenBankingRequestError(
                "Fristen for lønnsutbetaling med utbetaling i dag var kl. 11:00. "
                "Sett forfallsdato til neste virkedag og prøv igjen."
            )
        return "Lønn godkjent før kl. 11:00 utbetales normalt til ansattkonto ca. kl. 15:30 i dag."
    if due_date == today + timedelta(days=1):
        return (
            "Lønn opprettet før kl. 23:59 med forfall i morgen krediteres normalt "
            "ansattkonto mellom kl. 09:30 og 10:00."
        )
    return f"Lønn er planlagt for utbetaling {due_date.isoformat()} (normalt kl. 09:30-10:00)."


def _is_weekend_fx_closed(local: datetime) -> bool:
    """True from Friday 23:00 through Monday 08:00 Oslo time (ZTL Test #33)."""
    wd = local.weekday()  # Mon=0 .. Sun=6
    t = local.time()
    if wd == 4 and t >= time(23, 0):
        return True
    if wd in (5, 6):
        return True
    return wd == 0 and t < time(8, 0)


def _is_friday_after_cutoff(local: datetime) -> bool:
    """True on Friday between 16:00 and 23:00 Oslo time (ZTL Test #32)."""
    return local.weekday() == 4 and time(16, 0) <= local.time() < time(23, 0)


def _is_forward_due_date(due_date: date, *, today: date) -> bool:
    """Heuristic distinguishing SPOT (today..+2 banking days) from FWD (further out)."""
    business_days = 0
    cursor = today
    while cursor < due_date:
        cursor += timedelta(days=1)
        if cursor.weekday() < 5:
            business_days += 1
            if business_days > 2:
                return True
    return False


def evaluate_cross_border_timing(
    due_date: date,
    *,
    now: datetime | None = None,
) -> tuple[bool, list[str]]:
    """Validate international/FX due date and weekend hours; return ``(is_forward, notices)``."""
    local = oslo_now(now)
    today = local.date()
    if due_date < today:
        raise InvalidOpenBankingRequestError(
            "Forfallsdato for utenlandsbetaling kan ikke ligge tilbake i tid."
        )
    if _is_weekend_fx_closed(local):
        raise InvalidOpenBankingRequestError(
            "Internasjonal betalingstjeneste er stengt i helgen "
            "(fredag kl. 23:00 til mandag kl. 08:00). Prøv igjen fra mandag kl. 08:00."
        )
    is_forward = _is_forward_due_date(due_date, today=today)
    notices: list[str] = []
    if not is_forward and _is_friday_after_cutoff(local):
        notices.append(
            "SPOT-betaling som opprettes fredag etter kl. 16:00 blir utført førstkommende mandag."
        )
    if is_forward:
        notices.append(
            "Dette er en terminbetaling (FWD) med bindende valutakursavtale. "
            "Kansellering etter godkjenning vil medføre kanselleringsgebyr."
        )
    else:
        notices.append(
            "Ved godkjenning av utenlandsbetaling med valutaveksling inngår du en bindende "
            "valutakursavtale. Kansellering kan medføre kanselleringsgebyr."
        )
    return is_forward, notices


# --- Onboarding (Tests #1, #2, #3) ----------------------------------------------


def _resolve_company_orgnr(
    company: Company,
    *,
    organization_number_override: str | None,
    country_code: str,
) -> str:
    env = ztl.resolve_environment()
    if organization_number_override and organization_number_override.strip():
        if env != "sandbox":
            raise InvalidOpenBankingRequestError(
                "Organisasjonsnummer kan ikke overstyres i produksjon."
            )
        cleaned = re.sub(r"\s+", "", organization_number_override.strip())
        if not re.fullmatch(r"\d{8,12}", cleaned):
            raise InvalidOpenBankingRequestError(
                "Test-organisasjonsnummer må bestå av 8 til 12 sifre."
            )
        return cleaned

    if not company.orgnr:
        raise InvalidOpenBankingRequestError(
            "Selskapet mangler organisasjonsnummer. "
            "Registrer organisasjonsnummer under Selskapet først."
        )
    cleaned = re.sub(r"\s+", "", company.orgnr.strip())
    if country_code.upper() == "NO" and env == "production":
        validate_orgnr(cleaned)
    return cleaned


async def get_latest_onboarding(
    db: AsyncSession,
    *,
    company: Company,
    provider: str = OpenBankingProviderCode.ZTL.value,
) -> BankOnboarding | None:
    row: BankOnboarding | None = await db.scalar(
        select(BankOnboarding)
        .where(BankOnboarding.company_id == company.id, BankOnboarding.provider == provider)
        .order_by(BankOnboarding.updated_at.desc(), BankOnboarding.id.desc())
        .limit(1)
    )
    return row


async def start_or_resume_onboarding(
    db: AsyncSession,
    *,
    company: Company,
    redirect_url: str,
    country_code: str = "NO",
    organization_number_override: str | None = None,
    user_id: int | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> BankOnboarding:
    """Start a new ZTL company onboarding or resume an existing active one with a fresh URL.

    Per ZTL V2 docs, resuming onboarding ALWAYS calls ``POST /onboarding`` to
    obtain a fresh browser-unbound URL so users pick up right where they left
    off (ZTL Acceptance Tests #1 and #2).
    """
    await require_plan_access(db, company=company)
    safe_redirect = open_banking._validate_redirect_uri(redirect_url)
    cc = country_code.strip().upper()
    if cc not in {"NO", "SE", "DK"}:
        raise InvalidOpenBankingRequestError("Støttede land for ZTL-onboarding er NO, SE og DK.")
    orgnr = _resolve_company_orgnr(
        company,
        organization_number_override=organization_number_override,
        country_code=cc,
    )

    now = utc_now()
    existing = await db.scalar(
        select(BankOnboarding)
        .where(
            BankOnboarding.company_id == company.id,
            BankOnboarding.provider == OpenBankingProviderCode.ZTL.value,
            BankOnboarding.organization_number == orgnr,
            BankOnboarding.status.notin_(tuple(FINAL_ONBOARDING_STATUSES)),
        )
        .order_by(BankOnboarding.id.desc())
        .limit(1)
    )

    try:
        init = await client.initiate_onboarding(
            country_code=cc,
            organization_number=orgnr,
            redirect_url=safe_redirect,
        )
    except OpenBankingConflictError as conflict:
        detail = getattr(conflict, "ztl_detail", None)
        if detail is not None and detail.failure_code == "COMPANY_ALREADY_EXISTS":
            # Company is already onboarded at ZTL; fetch authoritative status and record Accepted.
            remote_status = await client.get_onboarding_status_by_orgnr(
                country_code=cc, organization_number=orgnr
            )
            ext_id = None
            if isinstance(detail.additional_info, dict) and detail.additional_info.get(
                "onboardingId"
            ):
                ext_id = str(detail.additional_info["onboardingId"]).strip()
            row = existing or BankOnboarding(
                company_id=company.id,
                provider=OpenBankingProviderCode.ZTL.value,
                country_code=cc,
                organization_number=orgnr,
                created_by_user_id=user_id,
                created_at=now,
            )
            row.external_onboarding_id = ext_id or row.external_onboarding_id
            row.status = remote_status.status or "Accepted"
            row.signing_status = remote_status.signing_status
            row.signers_json = [
                {
                    "name": s.name,
                    "status": s.status,
                    "signing_url": s.signing_url,
                    "signed_time": s.signed_time,
                }
                for s in remote_status.signers
            ]
            row.last_ztl_request_id = remote_status.ztl_request_id or detail.ztl_request_id
            row.last_checked_at = now
            row.updated_at = now
            if existing is None:
                db.add(row)
            await db.flush()
            return row
        raise

    if existing is not None:
        row = existing
        row.external_onboarding_id = init.onboarding_id[:128]
        row.onboarding_url = init.url[:1024]
        row.redirect_url = safe_redirect[:1024]
        row.last_ztl_request_id = init.ztl_request_id
        row.updated_at = now
    else:
        row = BankOnboarding(
            company_id=company.id,
            provider=OpenBankingProviderCode.ZTL.value,
            country_code=cc,
            organization_number=orgnr,
            external_onboarding_id=init.onboarding_id[:128],
            status="Created",
            signers_json=[],
            onboarding_url=init.url[:1024],
            redirect_url=safe_redirect[:1024],
            last_ztl_request_id=init.ztl_request_id,
            last_checked_at=now,
            created_by_user_id=user_id,
            created_at=now,
            updated_at=now,
        )
        db.add(row)

    # Fetch live signing status so resuming shows exact signer progress immediately.
    try:
        st = await client.get_onboarding_status(init.onboarding_id)
        row.status = st.status
        row.signing_status = st.signing_status
        row.signers_json = [
            {
                "name": s.name,
                "status": s.status,
                "signing_url": s.signing_url,
                "signed_time": s.signed_time,
            }
            for s in st.signers
        ]
        row.last_ztl_request_id = st.ztl_request_id or row.last_ztl_request_id
        row.last_checked_at = utc_now()
    except Exception:
        logger.warning("Could not refresh ZTL onboarding status immediately after initiation")

    await db.flush()
    return row


async def refresh_onboarding_status(
    db: AsyncSession,
    *,
    company: Company,
    client: ZtlClient = ZTL_CLIENT,
) -> BankOnboarding | None:
    """Poll ZTL for the latest onboarding and international-payments enablement status."""
    row = await get_latest_onboarding(db, company=company)
    if row is None:
        if not company.orgnr or not client._require_credentials():
            return None
        return None

    now = utc_now()
    if row.external_onboarding_id:
        st = await client.get_onboarding_status(row.external_onboarding_id)
    else:
        st = await client.get_onboarding_status_by_orgnr(
            country_code=row.country_code,
            organization_number=row.organization_number,
        )
    row.status = st.status
    row.signing_status = st.signing_status
    row.signers_json = [
        {
            "name": s.name,
            "status": s.status,
            "signing_url": s.signing_url,
            "signed_time": s.signed_time,
        }
        for s in st.signers
    ]
    row.last_ztl_request_id = st.ztl_request_id or row.last_ztl_request_id
    row.last_checked_at = now
    row.updated_at = now

    if row.status == "Accepted":
        try:
            intl_status, _ = await client.get_international_payments_status(
                country_code=row.country_code,
                organization_number=row.organization_number,
            )
            if intl_status:
                row.international_payments_status = intl_status
        except Exception:
            logger.debug(
                "International payments enablement status unavailable for company %s", company.id
            )

    await db.flush()
    return row


async def cancel_company_onboarding(
    db: AsyncSession,
    *,
    company: Company,
    client: ZtlClient = ZTL_CLIENT,
) -> BankOnboarding:
    """Cancel an active ZTL onboarding and refresh status to ``Rejected`` (Test #3)."""
    await require_plan_access(db, company=company)
    row = await get_latest_onboarding(db, company=company)
    if row is None or not row.external_onboarding_id:
        raise OpenBankingNotFoundError("Fant ingen aktiv onboarding å avbryte for dette selskapet.")
    if row.status in FINAL_ONBOARDING_STATUSES:
        raise OpenBankingConflictError(
            f"Onboarding har allerede sluttstatus «{row.status}» og kan ikke avbrytes."
        )

    req_id = await client.cancel_onboarding(row.external_onboarding_id)
    now = utc_now()
    row.last_ztl_request_id = req_id or row.last_ztl_request_id
    try:
        st = await client.get_onboarding_status(row.external_onboarding_id)
        row.status = st.status
        row.signing_status = st.signing_status
        row.last_ztl_request_id = st.ztl_request_id or row.last_ztl_request_id
    except Exception:
        row.status = "Rejected"
    row.last_checked_at = now
    row.updated_at = now
    await db.flush()
    return row


async def start_international_payments_enablement(
    db: AsyncSession,
    *,
    company: Company,
    redirect_url: str,
    client: ZtlClient = ZTL_CLIENT,
) -> BankOnboarding:
    """Initiate ZTL's international-payments KYC flow for an already-onboarded company."""
    await require_plan_access(db, company=company)
    safe_redirect = open_banking._validate_redirect_uri(redirect_url)
    row = await get_latest_onboarding(db, company=company)
    if row is None or row.status != "Accepted":
        raise OpenBankingOnboardingRequiredError(
            "Selskapet må først ha godkjent onboarding hos ZTL (status Accepted) "
            "før utenlandsbetalinger kan aktiveres."
        )
    url, req_id = await client.enable_international_payments(
        country_code=row.country_code,
        organization_number=row.organization_number,
        redirect_url=safe_redirect,
    )
    row.international_payments_url = url[:1024] if url else row.international_payments_url
    row.international_payments_status = "Pending"
    row.last_ztl_request_id = req_id or row.last_ztl_request_id
    row.updated_at = utc_now()
    await db.flush()
    return row


# --- Bank Consent & Account Discovery (Tests #4, #5, #6, #7, #8) ----------------


def _normalise_bban(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = re.sub(r"[\s.-]+", "", raw.strip().upper())
    if cleaned.startswith("NO") and len(cleaned) == 15 and cleaned[4:].isdigit():
        return cleaned[4:]
    if re.fullmatch(r"\d{11}", cleaned):
        return cleaned
    return None


async def create_ztl_consent(
    db: AsyncSession,
    *,
    company: Company,
    bic: str,
    bank_user_id: str,
    redirect_uri: str,
    psu: PsuContext,
    country_code: str = "NO",
    bank_branch: str | None = None,
    usage: str = "BUSINESS",
    bank_account_id: int | None = None,
    valid_days: int = 180,
    preferred_sca_method: str = "Redirect",
    organization_number_override: str | None = None,
    user_id: int | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> tuple[BankConsent, open_banking.ConsentHealth, ZtlScaChallenge | None]:
    """Create a real ZTL V2 bank consent (Test #5) and persist ``BankConsent``."""
    await require_plan_access(db, company=company)
    safe_redirect = open_banking._validate_redirect_uri(redirect_uri)
    if valid_days not in (90, 180):
        raise InvalidOpenBankingRequestError(
            "Gyldighetstid for PSD2-samtykke må være 90 eller 180 dager."
        )
    usage_norm = usage.strip().upper()
    if usage_norm not in {"BUSINESS", "PRIVATE"}:
        raise InvalidOpenBankingRequestError("Samtykketype (usage) må være BUSINESS eller PRIVATE.")
    sca_pref = preferred_sca_method.strip()
    if sca_pref not in {"Redirect", "Qr"}:
        raise InvalidOpenBankingRequestError("SCA-metode må være Redirect eller Qr.")
    if not bank_user_id.strip():
        raise InvalidOpenBankingRequestError(
            "Oppgi bankens bruker-ID (for eksempel nettbank-ID eller test-bruker-ID i sandbox)."
        )

    cc = country_code.strip().upper()
    bic_clean = bic.strip().upper()
    banks = await client.list_supported_banks(cc)
    bank_info: ZtlSupportedBank | None = next((b for b in banks if b.bic == bic_clean), None)
    if bank_info is not None and bank_info.branches and not (bank_branch or "").strip():
        branch_names = ", ".join(f"{b.name} ({b.branch})" for b in bank_info.branches)
        raise InvalidOpenBankingRequestError(
            f"{bank_info.name} krever valg av bankgren (bank_branch): {branch_names}."
        )

    bank_account: CompanyBankAccount | None = None
    if bank_account_id is not None:
        bank_account = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.id == bank_account_id,
                CompanyBankAccount.company_id == company.id,
            )
        )
        if bank_account is None:
            raise BankAccountNotFoundError("finner ikke bankkontoen")

    # Prefer the organization number from the latest Accepted onboarding if present
    # (critical in sandbox when testing reserved orgnrs like 111111111).
    latest_ob = await get_latest_onboarding(db, company=company)
    effective_override = organization_number_override
    if (
        not effective_override
        and ztl.resolve_environment() == "sandbox"
        and latest_ob is not None
        and latest_ob.organization_number
    ):
        effective_override = latest_ob.organization_number

    orgnr = _resolve_company_orgnr(
        company,
        organization_number_override=effective_override,
        country_code=cc,
    )

    resp = await client.create_consent(
        user_id=bank_user_id.strip(),
        bic=bic_clean,
        callback_url=safe_redirect,
        organization_number=orgnr,
        psu=psu,
        preferred_sca_method=sca_pref,
        bank_branch=bank_branch.strip() if bank_branch else None,
        usage=usage_norm,
    )

    now = utc_now()
    mapped_status = map_ztl_consent_status(resp.status)
    consent = BankConsent(
        company_id=company.id,
        provider=OpenBankingProviderCode.ZTL.value,
        bank_account_id=bank_account.id if bank_account is not None else None,
        external_consent_id=resp.consent_id[:128],
        bic=bic_clean[:11],
        bank_name=(bank_info.name[:140] if bank_info is not None else bic_clean),
        bank_branch=bank_branch.strip()[:64] if bank_branch else None,
        usage=usage_norm,
        provider_status=resp.status[:32],
        sca_type=resp.sca.sca_type if resp.sca else None,
        last_ztl_request_id=resp.ztl_request_id,
        status=mapped_status,
        consent_url=(resp.sca.url[:1024] if resp.sca and resp.sca.url else None),
        valid_days=valid_days,
        granted_at=now if mapped_status == BankConsentStatus.AKTIV.value else None,
        expires_at=default_consent_expiry(resp.valid_until, valid_days),
        created_by_user_id=user_id,
        created_at=now,
    )
    consent.bank_account = bank_account
    db.add(consent)
    await db.flush()

    if mapped_status == BankConsentStatus.AKTIV.value:
        await refresh_consent_accounts(db, company=company, consent=consent, psu=psu, client=client)

    return consent, open_banking.evaluate_consent_health(consent), resp.sca


async def get_company_consent(
    db: AsyncSession, *, company: Company, consent_id: int
) -> BankConsent:
    consent = await db.scalar(
        select(BankConsent)
        .where(BankConsent.id == consent_id, BankConsent.company_id == company.id)
        .options(
            selectinload(BankConsent.bank_account),
            selectinload(BankConsent.connected_accounts),
        )
    )
    if consent is None:
        raise OpenBankingNotFoundError("Fant ikke banksamtykket for dette selskapet.")
    return consent


async def refresh_consent_status(
    db: AsyncSession,
    *,
    company: Company,
    consent_id: int,
    psu: PsuContext | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> tuple[BankConsent, open_banking.ConsentHealth, ZtlScaChallenge | None]:
    """Poll ZTL ``GET /api/v2/consents`` and auto-discover accounts when status hits ``VALID``."""
    consent = await get_company_consent(db, company=company, consent_id=consent_id)
    if consent.provider != OpenBankingProviderCode.ZTL.value or not consent.external_consent_id:
        return consent, open_banking.evaluate_consent_health(consent), None

    resp = await client.get_consent(consent_id=consent.external_consent_id, psu=psu)
    now = utc_now()
    mapped = map_ztl_consent_status(resp.status)
    consent.provider_status = resp.status[:32]
    consent.status = mapped
    consent.last_ztl_request_id = resp.ztl_request_id or consent.last_ztl_request_id
    if resp.sca is not None:
        consent.sca_type = resp.sca.sca_type
        if resp.sca.url:
            consent.consent_url = resp.sca.url[:1024]
    if resp.valid_until is not None:
        consent.expires_at = default_consent_expiry(resp.valid_until, consent.valid_days)
    if mapped == BankConsentStatus.AKTIV.value and consent.granted_at is None:
        consent.granted_at = now
    if mapped == BankConsentStatus.TILBAKEKALT.value and consent.revoked_at is None:
        consent.revoked_at = now
    await db.flush()

    if mapped == BankConsentStatus.AKTIV.value:
        try:
            await refresh_consent_accounts(
                db, company=company, consent=consent, psu=psu, client=client
            )
        except Exception:
            logger.warning(
                "Could not auto-fetch accounts right after consent %s became VALID", consent.id
            )

    return consent, open_banking.evaluate_consent_health(consent), resp.sca


async def revoke_company_consent(
    db: AsyncSession,
    *,
    company: Company,
    consent_id: int,
    psu: PsuContext,
    client: ZtlClient = ZTL_CLIENT,
) -> tuple[BankConsent, open_banking.ConsentHealth]:
    """Revoke a ZTL consent at the bank and mark it ``tilbakekalt`` locally."""
    consent = await get_company_consent(db, company=company, consent_id=consent_id)
    now = utc_now()
    if (
        consent.provider == OpenBankingProviderCode.ZTL.value
        and consent.external_consent_id
        and consent.status
        not in {BankConsentStatus.TILBAKEKALT.value, BankConsentStatus.UTLOPT.value}
    ):
        req_id = await client.revoke_consent(consent_id=consent.external_consent_id, psu=psu)
        consent.last_ztl_request_id = req_id or consent.last_ztl_request_id
    consent.status = BankConsentStatus.TILBAKEKALT.value
    consent.provider_status = "REVOKED"
    consent.revoked_at = now
    await db.flush()
    return consent, open_banking.evaluate_consent_health(consent)


async def list_connected_accounts(
    db: AsyncSession, *, company: Company
) -> list[BankConnectedAccount]:
    return list(
        await db.scalars(
            select(BankConnectedAccount)
            .where(BankConnectedAccount.company_id == company.id)
            .options(
                selectinload(BankConnectedAccount.consent),
                selectinload(BankConnectedAccount.company_bank_account),
            )
            .order_by(BankConnectedAccount.created_at.desc(), BankConnectedAccount.id.desc())
        )
    )


async def refresh_consent_accounts(
    db: AsyncSession,
    *,
    company: Company,
    consent: BankConsent,
    psu: PsuContext | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> list[BankConnectedAccount]:
    """Fetch ``GET /api/v2/accounts`` and upsert ``BankConnectedAccount`` rows (Test #8)."""
    if not consent.external_consent_id:
        raise OpenBankingConsentRequiredError("Samtykket mangler ekstern samtykke-ID.")
    if consent.status != BankConsentStatus.AKTIV.value:
        raise OpenBankingConsentRequiredError(
            "Banksamtykket er ikke aktivt (VALID) ennå. Fullfør BankID-godkjenning først."
        )

    remote_accounts, req_id = await client.list_accounts(
        consent_id=consent.external_consent_id, psu=psu
    )
    consent.last_ztl_request_id = req_id or consent.last_ztl_request_id

    company_accounts = list(
        await db.scalars(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id)
        )
    )
    by_bban = {acct.account: acct for acct in company_accounts}

    existing_rows = list(
        await db.scalars(
            select(BankConnectedAccount).where(
                BankConnectedAccount.company_id == company.id,
                BankConnectedAccount.consent_id == consent.id,
            )
        )
    )
    by_ext_id = {row.external_account_id: row for row in existing_rows}

    now = utc_now()
    stored: list[BankConnectedAccount] = []
    for item in remote_accounts:
        bban_norm = _normalise_bban(item.bban) or _normalise_bban(item.iban)
        matched_ba = by_bban.get(bban_norm) if bban_norm else None
        row = by_ext_id.get(item.account_id)
        if row is None:
            row = BankConnectedAccount(
                company_id=company.id,
                consent_id=consent.id,
                provider=consent.provider,
                external_account_id=item.account_id[:128],
                created_at=now,
            )
            db.add(row)
        row.company_bank_account_id = (
            matched_ba.id if matched_ba is not None else row.company_bank_account_id
        )
        row.name = _cut(item.name, 140)
        row.bic = _cut(item.bic or consent.bic, 11)
        row.bban = _cut(item.bban or bban_norm, 34)
        row.iban = _cut(item.iban, 34)
        row.country = _cut(item.country, 2)
        row.account_type = _cut(item.account_type, 64)
        row.currency = (item.currency or "NOK")[:3].upper()
        row.owner_name = _cut(item.owner_name, 140)
        row.updated_at = now
        row.consent = consent
        row.company_bank_account = matched_ba
        stored.append(row)

    await db.flush()
    return stored


async def get_connected_account(
    db: AsyncSession, *, company: Company, connected_account_id: int
) -> BankConnectedAccount:
    row = await db.scalar(
        select(BankConnectedAccount)
        .where(
            BankConnectedAccount.id == connected_account_id,
            BankConnectedAccount.company_id == company.id,
        )
        .options(
            selectinload(BankConnectedAccount.consent),
            selectinload(BankConnectedAccount.company_bank_account),
        )
    )
    if row is None:
        raise OpenBankingNotFoundError("Fant ikke den tilkoblede bankkontoen for dette selskapet.")
    return row


async def fetch_connected_account_balance(
    db: AsyncSession,
    *,
    company: Company,
    connected_account_id: int,
    psu: PsuContext | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> BankConnectedAccount:
    """Fetch real-time booked and available balance from ZTL (Test #6)."""
    acct = await get_connected_account(
        db, company=company, connected_account_id=connected_account_id
    )
    consent = acct.consent
    if (
        consent is None
        or not consent.external_consent_id
        or consent.status != BankConsentStatus.AKTIV.value
    ):
        raise OpenBankingConsentRequiredError(
            "Banksamtykket for denne kontoen er ikke aktivt. "
            "Opprett eller forny samtykket med BankID."
        )
    bal = await client.get_account_balance(
        consent_id=consent.external_consent_id,
        account_id=acct.external_account_id,
        psu=psu,
    )
    now = utc_now()
    acct.booked_balance = bal.booked_amount
    acct.available_balance = bal.available_amount
    acct.balance_currency = bal.available_currency or bal.booked_currency or acct.currency
    acct.balance_fetched_at = now
    acct.updated_at = now
    consent.last_ztl_request_id = bal.ztl_request_id or consent.last_ztl_request_id
    await db.flush()
    return acct


async def _bank_constraints_for_consent(
    consent: BankConsent, *, client: ZtlClient
) -> tuple[ZtlSupportedBank | None, ztl.ZtlBankConstraint | None]:
    if not consent.bic:
        return None, None
    country = "NO"
    if len(consent.bic) >= 6:
        cc = consent.bic[4:6].upper()
        if cc in {"NO", "SE", "DK"}:
            country = cc
    try:
        banks = await client.list_supported_banks(country)
    except Exception:
        return None, None
    bank = next((b for b in banks if b.bic == consent.bic.upper()), None)
    if bank is None:
        return None, None
    return bank, bank.effective_constraints(consent.bank_branch)


def _ztl_entry_to_provider_tx(entry: ZtlAccountEntry) -> open_banking.ProviderTransaction | None:
    if entry.booking_date is None or entry.amount <= ZERO:
        return None
    is_credit = entry.entry_type.strip().lower() == "credit"
    direction = CashFlowDirection.INN if is_credit else CashFlowDirection.UT
    counterparty = entry.debtor_name if is_credit else entry.creditor_name
    if not counterparty:
        counterparty = entry.creditor_name if is_credit else entry.debtor_name
    return open_banking.ProviderTransaction(
        booking_date=entry.booking_date,
        value_date=entry.value_date,
        amount=entry.amount,
        direction=direction,
        currency=entry.currency,
        counterparty_name=counterparty,
        remittance=entry.remittance_unstructured,
        kid=entry.remittance_reference,
        end_to_end_id=entry.end_to_end_id,
        provider_reference=entry.transaction_id,
        additional_info=entry.purpose_text,
    )


async def sync_connected_account_transactions(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    connected_account_id: int,
    from_date: date | None = None,
    to_date: date | None = None,
    psu: PsuContext | None = None,
    user_id: int | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> SyncTransactionsResult:
    """Sync booked ZTL AIS transactions into ``BankStatementLine`` (Test #7).

    Uses ``camt.dedup_keys`` so live PSD2 sync and manual ``camt.053`` uploads
    share identical idempotency keys and never create duplicate bank lines.
    """
    await require_plan_access(db, company=company)
    acct = await get_connected_account(
        db, company=company, connected_account_id=connected_account_id
    )
    consent = acct.consent
    if (
        consent is None
        or not consent.external_consent_id
        or consent.status != BankConsentStatus.AKTIV.value
    ):
        raise OpenBankingConsentRequiredError(
            "Banksamtykket for denne kontoen er ikke aktivt. Opprett eller forny samtykket først."
        )

    # Resolve target CompanyBankAccount for bank reconciliation.
    company_ba = acct.company_bank_account
    if company_ba is None:
        bban_norm = _normalise_bban(acct.bban) or _normalise_bban(acct.iban)
        if bban_norm:
            company_ba = await db.scalar(
                select(CompanyBankAccount).where(
                    CompanyBankAccount.company_id == company.id,
                    CompanyBankAccount.account == bban_norm,
                )
            )
            if company_ba is not None:
                acct.company_bank_account_id = company_ba.id
                acct.company_bank_account = company_ba
    if company_ba is None:
        display_acct = acct.bban or acct.iban or acct.external_account_id
        raise UnknownStatementAccountError(
            f"Bankkontoen {display_acct} er ikke registrert på dette selskapet ennå. "
            "Legg kontoen til under Selskapet (/organisasjon/#selskap) "
            "før du synkroniserer transaksjoner."
        )

    _, constraints = await _bank_constraints_for_consent(consent, client=client)
    max_months = constraints.ais_max_date_range_months if constraints else 12
    max_note = constraints.ais_max_date_range_note if constraints else None

    today = oslo_now().date()
    effective_to = to_date or today
    if from_date is not None:
        effective_from = from_date
    else:
        # Respect bank's declared range; fresh consents (<1h) may support up to 24 months
        # when the bank notes it (e.g. SpareBank 1 / Danske Bank).
        months_back = max_months or 12
        if (
            max_note
            and consent.granted_at is not None
            and (utc_now() - as_utc(consent.granted_at)) < timedelta(minutes=50)
            and "24" in max_note
        ):
            months_back = max(months_back, 24)
        effective_from = effective_to - timedelta(days=months_back * 30)

    if effective_from > effective_to:
        raise InvalidOpenBankingRequestError("Fra-dato kan ikke være etter til-dato.")

    entries, req_id = await client.get_account_entries(
        consent_id=consent.external_consent_id,
        account_id=acct.external_account_id,
        from_date=effective_from,
        to_date=effective_to,
        extended=True,
        psu=psu,
    )
    consent.last_ztl_request_id = req_id or consent.last_ztl_request_id

    # Refresh real-time balance alongside transaction sync so Kontoavstemming stays exact.
    booked_balance = acct.booked_balance
    available_balance = acct.available_balance
    balance_currency = acct.balance_currency or acct.currency
    try:
        bal = await client.get_account_balance(
            consent_id=consent.external_consent_id,
            account_id=acct.external_account_id,
            psu=psu,
        )
        booked_balance = bal.booked_amount
        available_balance = bal.available_amount
        balance_currency = bal.available_currency or bal.booked_currency or acct.currency
        acct.booked_balance = booked_balance
        acct.available_balance = available_balance
        acct.balance_currency = balance_currency
        acct.balance_fetched_at = utc_now()
    except Exception:
        logger.warning("Balance refresh during AIS sync failed for connected account %s", acct.id)

    skipped_unbooked = 0
    provider_txs: list[open_banking.ProviderTransaction] = []
    for entry in entries:
        if entry.status.strip().lower() != "booked":
            skipped_unbooked += 1
            continue
        converted = _ztl_entry_to_provider_tx(entry)
        if converted is not None:
            provider_txs.append(converted)

    parsed_entries = list(open_banking.provider_transactions_to_parsed_entries(provider_txs))

    # Convert foreign-currency entries to NOK via Norges Bank (same rule as camt.053).
    if any(e.currency != camt.NOK for e in parsed_entries):
        rates: dict[tuple[str, date], Decimal] = {}
        converted_entries: list[camt.ParsedEntry] = []
        for parsed_entry in parsed_entries:
            if parsed_entry.currency == camt.NOK:
                converted_entries.append(parsed_entry)
                continue
            rate_key = (parsed_entry.currency, parsed_entry.booking_date)
            if rate_key not in rates:
                try:
                    quoted = await norgesbank.rate_for(
                        parsed_entry.currency, on=parsed_entry.booking_date
                    )
                except norgesbank.RateUnavailableError as error:
                    raise UnsupportedStatementCurrencyError(
                        f"Fant ikke valutakurs fra Norges Bank for {parsed_entry.currency} per "
                        f"{parsed_entry.booking_date.isoformat()}."
                    ) from error
                rates[rate_key] = quoted.kroner_per_unit
            nok_amount = (parsed_entry.amount * rates[rate_key]).quantize(ORE)
            converted_entries.append(
                camt.ParsedEntry(
                    booking_date=parsed_entry.booking_date,
                    value_date=parsed_entry.value_date,
                    amount=nok_amount,
                    direction=parsed_entry.direction,
                    currency=camt.NOK,
                    counterparty_name=parsed_entry.counterparty_name,
                    remittance=parsed_entry.remittance,
                    kid=parsed_entry.kid,
                    end_to_end_id=parsed_entry.end_to_end_id,
                    bank_reference=parsed_entry.bank_reference,
                    additional_info=parsed_entry.additional_info,
                    reversal=parsed_entry.reversal,
                    original_currency=parsed_entry.original_currency or parsed_entry.currency,
                    original_amount=parsed_entry.original_amount or parsed_entry.amount,
                )
            )
        parsed_entries = converted_entries

    keys = camt.dedup_keys(parsed_entries)
    held = await _held_lines(db, company_ba.id, keys)
    claimed: dict[str, camt.ParsedEntry] = {}
    planned_rows: list[tuple[str, camt.ParsedEntry, bool]] = []
    for key, parsed_entry in zip(keys, parsed_entries, strict=True):
        prev = held.get(key)
        earlier = claimed.get(key)
        if prev is not None:
            _assert_same(key, parsed_entry, prev.booking_date, prev.amount, prev.direction)
        elif earlier is not None:
            _assert_same(key, parsed_entry, earlier.booking_date, earlier.amount, earlier.direction)
        known = prev is not None or earlier is not None
        if not known:
            claimed[key] = parsed_entry
        planned_rows.append((key, parsed_entry, known))

    lines_new = sum(1 for _, _, known in planned_rows if not known)
    lines_known = sum(1 for _, _, known in planned_rows if known)

    now = utc_now()
    acct.last_synced_at = now
    acct.updated_at = now
    consent.last_synced_at = now

    # Archive canonical JSON snapshot as primary documentation & persist statement + new lines.
    snapshot = canonical_entries_snapshot_bytes(
        provider=acct.provider,
        account_id=acct.external_account_id,
        account_number=company_ba.account,
        from_date=effective_from,
        to_date=effective_to,
        entries=entries,
        booked_balance=booked_balance,
        available_balance=available_balance,
        currency=acct.currency,
    )
    digest = hashlib.sha256(snapshot).hexdigest()
    existing_file = await db.scalar(
        select(BankStatementFile)
        .where(BankStatementFile.company_id == company.id, BankStatementFile.sha256 == digest)
        .options(selectinload(BankStatementFile.statements))
    )
    if existing_file is not None:
        stmt_id = existing_file.statements[0].id if existing_file.statements else None
        await db.flush()
        return SyncTransactionsResult(
            connected_account=acct,
            statement_id=stmt_id,
            from_date=effective_from,
            to_date=effective_to,
            lines_new=0,
            lines_known=lines_known + lines_new,
            skipped_unbooked=skipped_unbooked,
            booked_balance=booked_balance,
            available_balance=available_balance,
            balance_currency=balance_currency,
            ais_max_date_range_months=max_months,
            ais_max_date_range_note=max_note,
        )

    filename = (
        f"ztl-sync-{company_ba.account}-"
        f"{effective_from.isoformat()}-{effective_to.isoformat()}.json"
    )
    storage_key = await storage.save(
        content=snapshot, filename=filename, content_type="application/json"
    )
    try:
        archived = BankStatementFile(
            company_id=company.id,
            filename=filename,
            content_type="application/json",
            byte_size=len(snapshot),
            sha256=digest,
            storage_key=storage_key,
            camt_version="ztl-v2",
            message_id=_cut(req_id, 128),
            uploaded_by_user_id=user_id,
        )
        db.add(archived)
        await db.flush()

        closing_bal = (booked_balance if booked_balance is not None else ZERO).quantize(ORE)
        net_delta = sum(
            (e.amount if e.direction == CashFlowDirection.INN else -e.amount)
            for e in parsed_entries
        )
        opening_bal = (closing_bal - net_delta).quantize(ORE)

        statement = BankStatement(
            company_id=company.id,
            file_id=archived.id,
            bank_account_id=company_ba.id,
            statement_ref=_cut(f"ZTL-{effective_from.isoformat()}-{effective_to.isoformat()}", 128)
            or "ZTL-SYNC",
            from_date=effective_from,
            to_date=effective_to,
            opening_balance=opening_bal,
            closing_balance=closing_bal,
            lines_new=lines_new,
            lines_known=lines_known,
        )
        db.add(statement)
        await db.flush()

        for dedup_key, parsed_row, known in planned_rows:
            if known:
                continue
            db.add(
                BankStatementLine(
                    company_id=company.id,
                    statement_id=statement.id,
                    bank_account_id=company_ba.id,
                    dedup_key=dedup_key,
                    booking_date=parsed_row.booking_date,
                    value_date=parsed_row.value_date,
                    amount=parsed_row.amount,
                    direction=parsed_row.direction,
                    currency=parsed_row.original_currency or parsed_row.currency,
                    counterparty_name=_cut(parsed_row.counterparty_name, 255),
                    remittance=_cut(parsed_row.remittance, 1000),
                    kid=_cut(parsed_row.kid, 64),
                    end_to_end_id=_cut(parsed_row.end_to_end_id, 64),
                    bank_reference=_cut(parsed_row.bank_reference, 128),
                    additional_info=_cut(parsed_row.additional_info, 500),
                )
            )
        await db.flush()
    except IntegrityError as error:
        try:
            await storage.delete(storage_key)
        except Exception:
            logger.warning(
                "Could not clean up orphaned ZTL sync blob %s", storage_key, exc_info=True
            )
        raise BankStatementConflictError(
            "En annen synkronisering av samme konto ble lagret samtidig. Prøv igjen."
        ) from error
    except Exception:
        try:
            await storage.delete(storage_key)
        except Exception:
            logger.warning(
                "Could not clean up orphaned ZTL sync blob %s", storage_key, exc_info=True
            )
        raise

    return SyncTransactionsResult(
        connected_account=acct,
        statement_id=statement.id,
        from_date=effective_from,
        to_date=effective_to,
        lines_new=lines_new,
        lines_known=lines_known,
        skipped_unbooked=skipped_unbooked,
        booked_balance=booked_balance,
        available_balance=available_balance,
        balance_currency=balance_currency,
        ais_max_date_range_months=max_months,
        ais_max_date_range_note=max_note,
    )


# --- Outgoing Payments, Baskets & Payroll (Tests #4, #9-35) ---------------------


async def _resolve_active_consent_and_account(
    db: AsyncSession,
    *,
    company: Company,
    connected_account_id: int | None = None,
    consent_id: int | None = None,
) -> tuple[BankConsent, BankConnectedAccount]:
    """Resolve an active (VALID) ZTL consent and source account, or raise 409 (Test #4)."""
    if connected_account_id is not None:
        acct = await get_connected_account(
            db, company=company, connected_account_id=connected_account_id
        )
        consent = acct.consent
        if (
            consent is None
            or not consent.external_consent_id
            or consent.status != BankConsentStatus.AKTIV.value
        ):
            raise OpenBankingConsentRequiredError(
                "Du mangler et aktivt banksamtykke for valgt konto. "
                "Opprett nytt samtykke med BankID for å fortsette."
            )
        return consent, acct

    query = (
        select(BankConnectedAccount)
        .join(BankConsent, BankConnectedAccount.consent_id == BankConsent.id)
        .where(
            BankConnectedAccount.company_id == company.id,
            BankConsent.company_id == company.id,
            BankConsent.provider == OpenBankingProviderCode.ZTL.value,
            BankConsent.status == BankConsentStatus.AKTIV.value,
        )
        .options(
            selectinload(BankConnectedAccount.consent),
            selectinload(BankConnectedAccount.company_bank_account),
        )
        .order_by(BankConnectedAccount.id.asc())
    )
    if consent_id is not None:
        query = query.where(BankConsent.id == consent_id)
    acct_row: BankConnectedAccount | None = await db.scalar(query.limit(1))
    if acct_row is None or acct_row.consent is None:
        raise OpenBankingConsentRequiredError(
            "Du mangler et aktivt banksamtykke (PSD2). "
            "Opprett samtykke med BankID før du starter en betaling."
        )
    return acct_row.consent, acct_row


def _normalise_payment_account(
    raw: str,
    *,
    country_code: str,
    bic_context: str | None,
) -> tuple[str, str]:
    """Validate and classify a recipient account as ``("bban", val)`` or ``("iban", val)``."""
    cleaned = re.sub(r"[\s.-]+", "", (raw or "").strip().upper())
    if not cleaned:
        raise InvalidOpenBankingRequestError(
            "Mottakers kontonummer mangler. Oppgi et gyldig kontonummer eller IBAN."
        )
    if re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", cleaned):
        try:
            validate_iban(cleaned)
        except InvalidBankAccountError as error:
            raise InvalidOpenBankingRequestError(
                f"Ugyldig IBAN-kontonummer ({cleaned}). Kontroller kontrollsifrene."
            ) from error
        return "iban", cleaned

    cc = country_code.strip().upper()
    if cc == "NO":
        if not re.fullmatch(r"\d{11}", cleaned):
            raise InvalidOpenBankingRequestError(
                f"Ugyldig norsk kontonummer ({raw}). Et norsk kontonummer må ha 11 sifre."
            )
        try:
            validate_bank_account(cleaned)
        except Exception as error:
            raise InvalidOpenBankingRequestError(
                f"Ugyldig norsk kontonummer ({raw}): kontrollsifferet (mod-11) stemmer ikke."
            ) from error
        return "bban", cleaned

    # Sandbox Denmark mock bank trigger accounts (99990000000001..12) or non-NO BBAN.
    if (
        ztl.resolve_environment() == "sandbox"
        and bic_context == _SANDBOX_MOCK_BIC
        and _SANDBOX_MOCK_ACCOUNT_RE.fullmatch(cleaned)
    ):
        return "bban", cleaned

    if re.fullmatch(r"[A-Z0-9]{6,34}", cleaned):
        return "bban", cleaned

    raise InvalidOpenBankingRequestError(f"Ugyldig kontonummerformat ({raw}).")


def _build_domestic_payload(
    *,
    company: Company,
    consent: BankConsent,
    source_acct: BankConnectedAccount,
    item: PaymentLineInput,
    end_to_end_id: str,
) -> dict[str, Any]:
    src_acct_obj: dict[str, str]
    if source_acct.bban:
        src_acct_obj = {"type": "bban", "bban": re.sub(r"[\s.-]+", "", source_acct.bban)}
    elif source_acct.iban:
        src_acct_obj = {"type": "iban", "iban": re.sub(r"[\s.-]+", "", source_acct.iban.upper())}
    else:
        raise InvalidOpenBankingRequestError("Avsenderkonto mangler BBAN og IBAN.")

    to_type, to_val = _normalise_payment_account(
        item.creditor_account,
        country_code=item.creditor_country,
        bic_context=consent.bic,
    )
    to_acct_obj = {"type": to_type, to_type: to_val}

    from_block: dict[str, Any] = {
        "account": src_acct_obj,
        "contactInformation": {"name": (company.name or "Selskap")[:70]},
        "currency": source_acct.currency,
    }
    if company.orgnr:
        from_block["organizationNumber"] = re.sub(r"\s+", "", company.orgnr)

    payload: dict[str, Any] = {
        "metadata": {"endToEndId": end_to_end_id},
        "from": from_block,
        "to": {
            "account": to_acct_obj,
            "contactInformation": {"name": item.creditor_name.strip()[:70]},
        },
        "amount": {
            "amount": f"{item.amount.quantize(ORE):.2f}",
            "currency": item.currency.strip().upper(),
        },
        "dueDate": item.due_date.isoformat(),
        "purposeCode": item.purpose_code or "SUPP",
    }
    if item.kid and item.kid.strip():
        payload["remittanceInformation"] = {"type": "ocr", "value": item.kid.strip()}
    elif item.message and item.message.strip():
        payload["remittanceInformation"] = {"type": "message", "value": item.message.strip()}
    return payload


def _build_cross_border_payload(
    *,
    company: Company,
    consent: BankConsent,
    source_acct: BankConnectedAccount,
    item: PaymentLineInput,
    end_to_end_id: str,
) -> dict[str, Any]:
    src_bban = re.sub(r"[\s.-]+", "", source_acct.bban or "")
    src_bic = (source_acct.bic or consent.bic or "").strip().upper()
    if not src_bban or not src_bic:
        raise InvalidOpenBankingRequestError(
            "Utenlandsbetaling krever at avsenderkontoen har både BBAN og BIC."
        )

    to_type, to_val = _normalise_payment_account(
        item.creditor_account,
        country_code=item.creditor_country,
        bic_context=consent.bic,
    )
    if to_type == "iban":
        to_acct: dict[str, Any] = {"type": "iban", "iban": to_val}
        if item.creditor_bic:
            to_acct["bic"] = item.creditor_bic.strip().upper()
    else:
        if not item.creditor_bic:
            raise InvalidOpenBankingRequestError(
                "Utenlandsbetaling uten IBAN krever mottakerens BIC/SWIFT-kode."
            )
        to_acct = {
            "type": "bban",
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

    from_block: dict[str, Any] = {
        "account": {"type": "bban", "bic": src_bic, "bban": src_bban},
        "contactInformation": {
            "name": (company.name or "Selskap")[:70],
            "address": from_addr,
        },
        "currency": source_acct.currency,
    }
    if company.orgnr:
        from_block["organizationNumber"] = re.sub(r"\s+", "", company.orgnr)

    payload: dict[str, Any] = {
        "metadata": {"endToEndId": end_to_end_id},
        "from": from_block,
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
        "remittanceInformation": {
            "message": (item.message or item.kid or "Payment")[:140],
        },
    }
    if item.regulatory_reporting_code:
        reg: dict[str, str] = {"code": item.regulatory_reporting_code.strip()}
        if item.regulatory_reporting_info:
            reg["information"] = item.regulatory_reporting_info.strip()[:140]
        payload["regulatoryReporting"] = reg
    return payload


def _is_cross_border(item: PaymentLineInput, *, source_currency: str) -> bool:
    return (
        item.creditor_country.strip().upper() != "NO"
        or item.currency.strip().upper() != source_currency.strip().upper()
    )


def _validate_line_basic(
    item: PaymentLineInput,
    *,
    consent: BankConsent,
    source_currency: str,
    constraints: ztl.ZtlBankConstraint | None,
    today: date,
) -> bool:
    """Validate basic payment fields before sending to ZTL; returns True when cross-border."""
    if not item.creditor_name.strip():
        raise InvalidOpenBankingRequestError("Mottakers navn mangler.")
    if item.amount <= ZERO:
        raise InvalidOpenBankingRequestError("Betalingsbeløpet må være større enn null.")
    if item.due_date < today:
        raise InvalidOpenBankingRequestError(
            "Forfallsdato kan ikke ligge tilbake i tid. Velg dagens dato eller senere."
        )
    if item.kid and item.message:
        raise InvalidOpenBankingRequestError(
            "Oppgi enten KID eller betalingsmelding, ikke begge deler samtidig."
        )
    if item.kid and item.kid.strip() and not kid_module.is_valid(item.kid.strip()):
        raise InvalidOpenBankingRequestError(
            f"KID-nummeret ({item.kid.strip()}) feilet MOD10/MOD11-kontroll."
        )
    _normalise_payment_account(
        item.creditor_account,
        country_code=item.creditor_country,
        bic_context=consent.bic,
    )
    cross_border = _is_cross_border(item, source_currency=source_currency)
    if not cross_border and constraints is not None and item.message:
        max_len = constraints.max_unstructured_remittance_length
        if max_len > 0 and len(item.message.strip()) > max_len:
            raise InvalidOpenBankingRequestError(
                f"Betalingsmeldingen er for lang for valgt bank (maks {max_len} tegn)."
            )
    return cross_border


async def initiate_payments(
    db: AsyncSession,
    *,
    company: Company,
    items: Sequence[PaymentLineInput],
    psu: PsuContext,
    connected_account_id: int | None = None,
    consent_id: int | None = None,
    payment_batch_id: int | None = None,
    user_id: int | None = None,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> InitiatePaymentsResult:
    """Create one or more live PSD2 domestic / cross-border payments via ZTL V2.

    Covers ZTL Acceptance Tests #4, #9-10, #15, #17-21, #29-30, #32-33, #35:
    - Refuses with 409 ``open_banking_consent_required`` when no active consent exists.
    - Checks bank ``maxBasketSize`` before sending multi-item baskets.
    - Rejects past due dates & invalid/missing account numbers cleanly.
    - For multi-item baskets, isolates per-item ZTL failures (e.g. KID on a
      non-OCR account) so remaining valid payments can still be approved.
    - Checks available balance for due-today (or tomorrow after 16:00) payments
      and returns an explicit balance warning when funds are insufficient.
    """
    await require_plan_access(db, company=company, now=now)
    if not items:
        raise InvalidOpenBankingRequestError("Oppgi minst en betalingslinje.")

    consent, source_acct = await _resolve_active_consent_and_account(
        db,
        company=company,
        connected_account_id=connected_account_id,
        consent_id=consent_id,
    )
    bank_info, constraints = await _bank_constraints_for_consent(consent, client=client)

    # Check bank basket limit (Test #15).
    if len(items) > 1 and constraints is not None:
        max_basket = constraints.max_basket_size
        if max_basket <= 0 or len(items) > max_basket:
            bank_label = bank_info.name if bank_info else (consent.bic or "banken")
            raise InvalidOpenBankingRequestError(
                f"Kurven inneholder {len(items)} betalinger, men {bank_label} støtter maksimalt "
                f"{max_basket} betalinger per kurv. Del betalingene i mindre puljer."
            )

    local = oslo_now(now)
    today = local.date()
    warnings: list[str] = []
    item_meta: list[tuple[PaymentLineInput, bool, bool]] = []

    # Validate all lines up front for past due dates, account format, and weekend closures
    # (Tests #19, #20, #21, #32, #33).
    for item in items:
        cross_border = _validate_line_basic(
            item,
            consent=consent,
            source_currency=source_acct.currency,
            constraints=constraints,
            today=today,
        )
        is_forward = False
        if cross_border:
            is_forward, fx_notices = evaluate_cross_border_timing(item.due_date, now=now)
            for msg in fx_notices:
                if msg not in warnings:
                    warnings.append(msg)
        item_meta.append((item, cross_border, is_forward))

    # Best-effort live available balance check (Test #35).
    available_balance = source_acct.available_balance
    try:
        bal = await client.get_account_balance(
            consent_id=consent.external_consent_id or "",
            account_id=source_acct.external_account_id,
            psu=psu,
        )
        if bal.available_amount is not None:
            available_balance = bal.available_amount
            source_acct.available_balance = bal.available_amount
            source_acct.booked_balance = bal.booked_amount
            source_acct.balance_currency = bal.available_currency or source_acct.currency
            source_acct.balance_fetched_at = utc_now()
    except Exception:
        logger.debug("Pre-payment balance check skipped for connected account %s", source_acct.id)

    basket_group_id = f"BKT-{uuid.uuid4().hex[:12].upper()}" if len(items) > 1 else None
    is_basket = len(items) > 1
    created_rows: list[BankPaymentInstruction] = []
    succeeded = 0
    failed = 0
    total_immediate_cost = ZERO
    needs_balance_check = any(
        item.due_date == today
        or (item.due_date == today + timedelta(days=1) and local.time() >= time(16, 0))
        for item, _, _ in item_meta
    )

    for item, cross_border, is_forward in item_meta:
        e2e = (item.end_to_end_id or f"MYN-{uuid.uuid4().hex[:16].upper()}")[:35]
        now_ts = utc_now()
        try:
            if cross_border:
                payload = _build_cross_border_payload(
                    company=company,
                    consent=consent,
                    source_acct=source_acct,
                    item=item,
                    end_to_end_id=e2e,
                )
                res = await client.create_cross_border_payment(
                    consent_id=consent.external_consent_id or "",
                    psu=psu,
                    payload=payload,
                )
            else:
                payload = _build_domestic_payload(
                    company=company,
                    consent=consent,
                    source_acct=source_acct,
                    item=item,
                    end_to_end_id=e2e,
                )
                res = await client.create_domestic_payment(
                    consent_id=consent.external_consent_id or "",
                    psu=psu,
                    payload=payload,
                )

            cost_for_balance = res.cost_amount if res.cost_amount is not None else item.amount
            if item.due_date == today or (
                item.due_date == today + timedelta(days=1) and local.time() >= time(16, 0)
            ):
                total_immediate_cost += cost_for_balance

            row = BankPaymentInstruction(
                company_id=company.id,
                provider=OpenBankingProviderCode.ZTL.value,
                kind=(
                    BankPaymentKind.CROSS_BORDER.value
                    if cross_border
                    else BankPaymentKind.DOMESTIC.value
                ),
                basket_group_id=basket_group_id,
                payment_batch_id=payment_batch_id,
                payment_batch_item_id=item.payment_batch_item_id,
                consent_id=consent.id,
                connected_account_id=source_acct.id,
                external_payment_id=res.payment_id[:128],
                end_to_end_id=e2e,
                source_account=_cut(
                    source_acct.bban or source_acct.iban or source_acct.external_account_id, 34
                )
                or "",
                source_currency=source_acct.currency,
                creditor_name=item.creditor_name.strip()[:140],
                creditor_account=re.sub(r"[\s.-]+", "", item.creditor_account.strip().upper())[:34],
                creditor_bic=item.creditor_bic.strip().upper()[:11] if item.creditor_bic else None,
                creditor_country=item.creditor_country.strip().upper()[:2],
                amount=item.amount.quantize(ORE),
                currency=item.currency.strip().upper()[:3],
                due_date=item.due_date,
                remittance_type=(
                    "cross_border" if cross_border else ("ocr" if item.kid else "message")
                ),
                kid=item.kid.strip()[:25] if item.kid else None,
                message=item.message.strip()[:255] if item.message else None,
                purpose_code=(item.purpose_code or "SUPP")[:8],
                cost_amount=res.cost_amount,
                cost_currency=res.cost_currency,
                exchange_rate=res.exchange_rate,
                quote_expires_at=res.quote_expires_at,
                is_forward=is_forward,
                status=res.payment_status.status[:32],
                status_reason=res.payment_status.status_reason,
                status_reason_text=res.payment_status.status_reason_text,
                last_ztl_request_id=res.ztl_request_id,
                last_status_at=res.payment_status.timestamp or now_ts,
                created_by_user_id=user_id,
                created_at=now_ts,
                updated_at=now_ts,
            )
            db.add(row)
            created_rows.append(row)
            succeeded += 1
        except (InvalidOpenBankingRequestError, OpenBankingConflictError) as err:
            if not is_basket:
                raise
            # Partial basket resilience (Test #18): record the faulty item with its error message
            # so the remaining valid transactions can still be approved cleanly.
            failed += 1
            row = BankPaymentInstruction(
                company_id=company.id,
                provider=OpenBankingProviderCode.ZTL.value,
                kind=(
                    BankPaymentKind.CROSS_BORDER.value
                    if cross_border
                    else BankPaymentKind.DOMESTIC.value
                ),
                basket_group_id=basket_group_id,
                payment_batch_id=payment_batch_id,
                payment_batch_item_id=item.payment_batch_item_id,
                consent_id=consent.id,
                connected_account_id=source_acct.id,
                end_to_end_id=e2e,
                source_account=_cut(
                    source_acct.bban or source_acct.iban or source_acct.external_account_id, 34
                )
                or "",
                source_currency=source_acct.currency,
                creditor_name=item.creditor_name.strip()[:140],
                creditor_account=re.sub(r"[\s.-]+", "", item.creditor_account.strip().upper())[:34],
                creditor_bic=item.creditor_bic.strip().upper()[:11] if item.creditor_bic else None,
                creditor_country=item.creditor_country.strip().upper()[:2],
                amount=item.amount.quantize(ORE),
                currency=item.currency.strip().upper()[:3],
                due_date=item.due_date,
                remittance_type=(
                    "cross_border" if cross_border else ("ocr" if item.kid else "message")
                ),
                kid=item.kid.strip()[:25] if item.kid else None,
                message=item.message.strip()[:255] if item.message else None,
                purpose_code=(item.purpose_code or "SUPP")[:8],
                is_forward=is_forward,
                status="Failed",
                error_code=type(err).__name__[:64],
                error_detail=str(err)[:500],
                created_by_user_id=user_id,
                created_at=now_ts,
                updated_at=now_ts,
            )
            db.add(row)
            created_rows.append(row)

    if (
        needs_balance_check
        and available_balance is not None
        and total_immediate_cost > available_balance
    ):
        balance_warning = (
            f"Betalingsbeløpet ({total_immediate_cost:.2f} {source_acct.currency}) overstiger "
            f"disponibel saldo på konto ({available_balance:.2f} {source_acct.currency})."
        )
        warnings.append(balance_warning)
        for row in created_rows:
            if row.status != "Failed":
                row.insufficient_balance_warned = True

    await db.flush()
    return InitiatePaymentsResult(
        basket_group_id=basket_group_id,
        instructions=tuple(created_rows),
        warnings=tuple(warnings),
        succeeded_count=succeeded,
        failed_count=failed,
    )


async def initiate_payments_from_batch(
    db: AsyncSession,
    *,
    company: Company,
    batch_id: int,
    psu: PsuContext,
    connected_account_id: int | None = None,
    consent_id: int | None = None,
    user_id: int | None = None,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> InitiatePaymentsResult:
    """Send an approved Myntos ``PaymentBatch`` directly to ZTL V2 as live PSD2 payments."""
    batch = await db.scalar(
        select(PaymentBatch)
        .where(PaymentBatch.id == batch_id, PaymentBatch.company_id == company.id)
        .options(selectinload(PaymentBatch.items))
    )
    if batch is None:
        raise OpenBankingNotFoundError("Fant ikke betalingsbunten for dette selskapet.")
    if batch.status not in {PaymentBatchStatus.GODKJENT.value, PaymentBatchStatus.EKSPORTERT.value}:
        raise OpenBankingConflictError(
            "Betalingsbunten må godkjennes i Myntos før den kan sendes direkte til banken via PSD2."
        )

    lines = [
        PaymentLineInput(
            creditor_name=item.creditor_name,
            creditor_account=item.creditor_account,
            amount=item.amount,
            due_date=item.due_date or batch.execution_date,
            currency=item.currency,
            creditor_country=item.creditor_country,
            creditor_bic=item.creditor_bic,
            kid=item.kid,
            message=item.remittance_info,
            purpose_code=(
                "SALA"
                if item.item_kind == "nettolonn"
                else (
                    "TAXS"
                    if item.item_kind in ("forskuddstrekk", "skatt")
                    else ("VATX" if item.item_kind == "mva" else "SUPP")
                )
            ),
            end_to_end_id=item.end_to_end_id,
            payment_batch_item_id=item.id,
        )
        for item in batch.items
    ]
    res = await initiate_payments(
        db,
        company=company,
        items=lines,
        psu=psu,
        connected_account_id=connected_account_id,
        consent_id=consent_id,
        payment_batch_id=batch.id,
        user_id=user_id,
        now=now,
        client=client,
    )
    if res.succeeded_count > 0:
        batch.status = PaymentBatchStatus.SENDT.value
        await db.flush()
    return res


async def initiate_payroll(
    db: AsyncSession,
    *,
    company: Company,
    due_date: date,
    recipients: Sequence[PayrollRecipientInput],
    psu: PsuContext,
    connected_account_id: int | None = None,
    consent_id: int | None = None,
    payroll_run_id: int | None = None,
    user_id: int | None = None,
    now: datetime | None = None,
    client: ZtlClient = ZTL_CLIENT,
) -> InitiatePayrollResult:
    """Initiate live Norway NOK payroll via ``POST /api/v2/payroll`` (Tests #24-28).

    - Enforces Oslo 11:00 same-day salary cutoff (Test #26) and documents expected
      payout windows (Tests #24 & #25).
    - Automatically splits domestic NOK recipients into ZTL ``/api/v2/payroll``
      and international recipients into separate ``/api/v2/payments/cross-border``
      payments so each receives its own BankID SCA approval (Test #27).
    - Warns clearly when total salary exceeds available bank balance (Test #28).
    """
    await require_plan_access(db, company=company, now=now)
    if not recipients:
        raise InvalidOpenBankingRequestError("Oppgi minst en lønnsmottaker.")

    timing_note = evaluate_salary_timing(due_date, now=now)
    consent, source_acct = await _resolve_active_consent_and_account(
        db,
        company=company,
        connected_account_id=connected_account_id,
        consent_id=consent_id,
    )

    if payroll_run_id is not None:
        run = await db.scalar(
            select(PayrollRun).where(
                PayrollRun.id == payroll_run_id, PayrollRun.company_id == company.id
            )
        )
        if run is None:
            raise OpenBankingNotFoundError("Fant ikke lønnskjøringen for dette selskapet.")

    domestic: list[PayrollRecipientInput] = []
    international: list[PayrollRecipientInput] = []
    for r in recipients:
        if r.amount <= ZERO:
            raise InvalidOpenBankingRequestError(f"Lønnsbeløp for {r.name} må være over null.")
        if r.country.strip().upper() == "NO" and r.currency.strip().upper() == "NOK":
            domestic.append(r)
        else:
            international.append(r)

    # Check available balance against total salary (Test #28).
    warnings: list[str] = []
    available_balance = source_acct.available_balance
    try:
        bal = await client.get_account_balance(
            consent_id=consent.external_consent_id or "",
            account_id=source_acct.external_account_id,
            psu=psu,
        )
        if bal.available_amount is not None:
            available_balance = bal.available_amount
            source_acct.available_balance = bal.available_amount
            source_acct.booked_balance = bal.booked_amount
            source_acct.balance_fetched_at = utc_now()
    except Exception:
        logger.debug("Pre-payroll balance check skipped for connected account %s", source_acct.id)

    total_nok_domestic = sum((r.amount.quantize(ORE) for r in domestic), ZERO)
    payroll_row: BankPaymentInstruction | None = None
    now_ts = utc_now()

    if domestic:
        src_bban = re.sub(r"[\s.-]+", "", source_acct.bban or "")
        if not src_bban:
            raise InvalidOpenBankingRequestError(
                "Norsk lønnsutbetaling krever at avsenderkontoen har et norsk 11-sifret BBAN."
            )
        tx_payloads: list[dict[str, Any]] = []
        tx_meta: list[dict[str, object]] = []
        for idx, rec in enumerate(domestic, start=1):
            to_type, to_val = _normalise_payment_account(
                rec.account, country_code="NO", bic_context=consent.bic
            )
            if to_type != "bban":
                raise InvalidOpenBankingRequestError(
                    f"Norsk lønn for {rec.name} krever norsk 11-sifret kontonummer (BBAN)."
                )
            e2e = (rec.end_to_end_id or f"SAL-{uuid.uuid4().hex[:14].upper()}-{idx}")[:35]
            remit: dict[str, str] = (
                {"type": "ocr", "value": rec.kid.strip()}
                if rec.kid and rec.kid.strip()
                else {"type": "message", "value": (rec.message or "Lønn")[:100]}
            )
            tx_payloads.append(
                {
                    "metadata": {"endToEndId": e2e},
                    "name": rec.name.strip()[:70],
                    "account": {"bban": to_val},
                    "amount": {"amount": f"{rec.amount.quantize(ORE):.2f}", "currency": "NOK"},
                    "remittanceInformation": remit,
                }
            )
            tx_meta.append(
                {
                    "endToEndId": e2e,
                    "name": rec.name.strip()[:70],
                    "account": to_val,
                    "amount": f"{rec.amount.quantize(ORE):.2f}",
                    "status": "Unsigned",
                    "statusReason": None,
                }
            )

        from_block: dict[str, Any] = {
            "account": {"bban": src_bban},
            "name": (company.name or "Selskap")[:70],
        }
        if company.orgnr:
            from_block["organizationNumber"] = re.sub(r"\s+", "", company.orgnr)

        created_pr = await client.create_payroll(
            consent_id=consent.external_consent_id or "",
            psu=psu,
            payload={
                "dueDate": due_date.isoformat(),
                "purposeCode": "SALA",
                "from": from_block,
                "transactions": tx_payloads,
            },
        )
        status_by_e2e = {t.end_to_end_id: t for t in created_pr.transactions}
        for entry in tx_meta:
            st = status_by_e2e.get(str(entry["endToEndId"]))
            if st is not None:
                entry["status"] = st.status
                entry["statusReason"] = st.status_reason

        overall_status = _aggregate_payroll_status(tx_meta)
        payroll_row = BankPaymentInstruction(
            company_id=company.id,
            provider=OpenBankingProviderCode.ZTL.value,
            kind=BankPaymentKind.PAYROLL.value,
            consent_id=consent.id,
            connected_account_id=source_acct.id,
            payroll_run_id=payroll_run_id,
            external_payment_id=created_pr.payroll_id[:128],
            end_to_end_id=f"PAYROLL-{uuid.uuid4().hex[:12].upper()}",
            source_account=src_bban[:34],
            source_currency="NOK",
            creditor_name=(
                domestic[0].name.strip()[:140] if len(domestic) == 1 else f"{len(domestic)} ansatte"
            ),
            creditor_account=str(tx_meta[0]["account"])[:34],
            creditor_country="NO",
            amount=total_nok_domestic,
            currency="NOK",
            due_date=due_date,
            remittance_type="payroll",
            message=timing_note[:255],
            purpose_code="SALA",
            status=overall_status,
            payroll_transactions_json=tx_meta,
            last_ztl_request_id=created_pr.ztl_request_id,
            last_status_at=now_ts,
            created_by_user_id=user_id,
            created_at=now_ts,
            updated_at=now_ts,
        )
        db.add(payroll_row)

    intl_rows: list[BankPaymentInstruction] = []
    if international:
        intl_inputs = [
            PaymentLineInput(
                creditor_name=rec.name,
                creditor_account=rec.account,
                amount=rec.amount,
                due_date=due_date,
                currency=rec.currency,
                creditor_country=rec.country,
                creditor_bic=rec.bic,
                message=rec.message or "Salary",
                purpose_code="SALA",
                creditor_street=rec.street,
                creditor_building_number=rec.building_number,
                creditor_city=rec.city,
                creditor_post_code=rec.post_code,
                end_to_end_id=rec.end_to_end_id,
            )
            for rec in international
        ]
        intl_res = await initiate_payments(
            db,
            company=company,
            items=intl_inputs,
            psu=psu,
            connected_account_id=source_acct.id,
            consent_id=consent.id,
            user_id=user_id,
            now=now,
            client=client,
        )
        intl_rows.extend(intl_res.instructions)
        warnings.extend(w for w in intl_res.warnings if w not in warnings)

    total_salary_cost = total_nok_domestic + sum(
        ((r.cost_amount if r.cost_amount is not None else r.amount) for r in intl_rows),
        ZERO,
    )
    if available_balance is not None and total_salary_cost > available_balance:
        bal_msg = (
            f"Samlet lønnsutbetaling ({total_salary_cost:.2f} {source_acct.currency}) overstiger "
            f"disponibel saldo på konto ({available_balance:.2f} {source_acct.currency})."
        )
        if bal_msg not in warnings:
            warnings.append(bal_msg)
        if payroll_row is not None:
            payroll_row.insufficient_balance_warned = True
        for row in intl_rows:
            row.insufficient_balance_warned = True

    requires_separate_sca = payroll_row is not None and len(intl_rows) > 0
    if requires_separate_sca:
        warnings.append(
            "Norske og utenlandske lønnsutbetalinger må signeres separat "
            "med to egne BankID-godkjenninger."
        )

    await db.flush()
    return InitiatePayrollResult(
        payroll_instruction=payroll_row,
        international_instructions=tuple(intl_rows),
        requires_separate_sca=requires_separate_sca,
        timing_note=timing_note,
        warnings=tuple(warnings),
    )


def _aggregate_payroll_status(txs: Sequence[dict[str, object]]) -> str:
    statuses = {str(t.get("status") or "Unknown") for t in txs}
    if not statuses:
        return "Unsigned"
    if len(statuses) == 1:
        return next(iter(statuses))
    if "CustomerActionRequired" in statuses:
        return "CustomerActionRequired"
    if "Unsigned" in statuses:
        return "Unsigned"
    if "InProgress" in statuses:
        return "InProgress"
    if "Completed" in statuses:
        return "Completed"
    if "Rejected" in statuses:
        return "Rejected"
    return "InProgress"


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
    if not consent.external_consent_id or consent.status != BankConsentStatus.AKTIV.value:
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
    db.add(event_row)
    await db.flush()

    updated = False
    new_status = str(data.get("status") or "").strip()

    if event_type.startswith("ONBOARDING_STATUS") and resource_id and new_status:
        ob = await db.scalar(
            select(BankOnboarding)
            .where(BankOnboarding.external_onboarding_id == resource_id)
            .order_by(BankOnboarding.id.desc())
            .limit(1)
        )
        if ob is not None and (
            occurred_at is None
            or ob.last_checked_at is None
            or as_utc(occurred_at) >= as_utc(ob.last_checked_at)
        ):
            ob.status = new_status[:32]
            ob.last_checked_at = occurred_at or utc_now()
            ob.updated_at = utc_now()
            updated = True

    elif event_type.startswith("PAYMENT_STATUS") and resource_id and new_status:
        instr = await db.scalar(
            select(BankPaymentInstruction)
            .where(BankPaymentInstruction.external_payment_id == resource_id)
            .order_by(BankPaymentInstruction.id.desc())
            .limit(1)
        )
        if instr is not None and (
            occurred_at is None
            or instr.last_status_at is None
            or as_utc(occurred_at) >= as_utc(instr.last_status_at)
        ):
            instr.status = new_status[:32]
            if data.get("statusReason") is not None:
                instr.status_reason = str(data["statusReason"]).strip()[:64] or None
            if data.get("statusReasonText") is not None:
                instr.status_reason_text = str(data["statusReasonText"]).strip()[:500] or None
            instr.last_status_at = occurred_at or utc_now()
            instr.updated_at = utc_now()
            await _sync_linked_batch_item_status(db, instr)
            updated = True

    elif event_type.startswith("PAYROLL_STATUS") and resource_id and new_status:
        instr = await db.scalar(
            select(BankPaymentInstruction)
            .where(
                BankPaymentInstruction.external_payment_id == resource_id,
                BankPaymentInstruction.kind == BankPaymentKind.PAYROLL.value,
            )
            .order_by(BankPaymentInstruction.id.desc())
            .limit(1)
        )
        if instr is not None:
            e2e = str(data.get("endToEndId") or "").strip()
            txs = [dict(e) for e in (instr.payroll_transactions_json or [])]
            matched = False
            for entry in txs:
                if e2e and str(entry.get("endToEndId")) == e2e:
                    prev_ts = ztl._parse_datetime(entry.get("timestamp"))
                    if (
                        occurred_at is None
                        or prev_ts is None
                        or as_utc(occurred_at) >= as_utc(prev_ts)
                    ):
                        entry["status"] = new_status[:32]
                        entry["timestamp"] = (occurred_at or utc_now()).isoformat()
                        updated = True
                    matched = True
                    break
            if not matched and e2e:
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

    event_row.processed = True
    await db.flush()
    return WebhookHandlingResult(
        duplicate=False,
        event_type=event_type,
        updated=updated,
        resource_id=resource_id,
    )
