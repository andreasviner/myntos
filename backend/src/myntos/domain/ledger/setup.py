"""Company account setup checklist and remaining onboarding steps.

Single backend source of truth for what still needs to be configured on a
company before everyday bookkeeping, invoicing, government filing, and (for
paid plans) live PSD2 bank integration work smoothly.

Design choices:
- Pure database reads only: never performs external network calls (Brreg,
  Altinn, Ademico, or ZTL) because ``GET /api/v1/companies`` runs on every
  signed-in page load.
- Deployment-aware: integration steps (Altinn ownership confirmation, EHF over
  Peppol, Altinn 3 systembruker, and live PSD2 bank integration) are only
  offered when the deployment actually has those integrations configured.
- Paid-tier-aware for bank integration: live PSD2 bank integration carries a
  recurring aggregator cost per company in production. When Open Banking is
  configured, paying companies get ``bankintegrasjon`` as an active actionable
  step (included in the setup badge counter), while non-paying companies still
  see ``bankintegrasjon`` in ``/oppsett`` with status ``krever_plan`` linking
  to ``/planer/`` (grayed out and never counted in the red badge).
- A direct bank connection (``/organisasjon/#tilkoblinger``) also connects the bank:
  the ``bankintegrasjon`` step is then done, with or without a paid plan.
- Strictly company-scoped and permission-aware: ``setup_pending_steps`` is
  empty for roles without ``organization:manage`` (so members, viewers, and
  zero-books employees never see an actionable badge they cannot clear), for
  synthetic ``999xxxxxx`` developer sandboxes, and for wound-up companies.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.core.brand import brand_name
from myntos.core.clock import as_utc, utc_now
from myntos.core.i18n import is_english
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
)
from myntos.domain.bank.service import direct_bank_names_by_company
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import CompanyMembership
from myntos.domain.ledger.models import Company
from myntos.domain.peppol.models import PeppolRegistration
from myntos.integrations import open_banking

_SANDBOX_ORGNR_RE = re.compile(r"^999\d{6}$")
_ACTIVE_CONSENT_STATUSES = frozenset(
    {BankConsentStatus.AKTIV.value, BankConsentStatus.UTLOP_SNART.value}
)
_FINAL_ONBOARDING_STATUSES = frozenset({"Accepted", "Rejected", "Cancelled"})

SetupStepStatus = Literal["ferdig", "pagaar", "mangler", "krever_plan"]


class SetupStepCode(enum.StrEnum):
    """Stable machine identifier for each company setup step."""

    BANKKONTO = "bankkonto"
    ADRESSE = "adresse"
    FIRMALOGO = "firmalogo"
    BEKREFT_SELSKAP = "bekreft_selskap"
    EFAKTURA = "efaktura"
    ALTINN_SYSTEMBRUKER = "altinn_systembruker"
    BANKINTEGRASJON = "bankintegrasjon"
    FASTE_FAKTURAER = "faste_fakturaer"


@dataclass(frozen=True)
class SetupDeploymentCapabilities:
    """Which optional integrations are configured on this Myntos deployment."""

    idporten_available: bool
    peppol_available: bool
    systemuser_available: bool
    open_banking_available: bool


@dataclass(frozen=True)
class CompanySetupStep:
    """One actionable setup item for a company."""

    code: SetupStepCode
    title: str
    description: str
    completed: bool
    status: SetupStepStatus
    status_note: str | None
    href: str
    action_label: str
    required_permission: str
    can_complete: bool
    info_href: str | None = None
    info_label: str | None = None


@dataclass(frozen=True)
class CompanySetupStatus:
    """Complete setup checklist snapshot for one company."""

    company_id: int
    paid_plan_active: bool
    paid_plan_label: str | None
    bank_integration_available: bool
    steps: tuple[CompanySetupStep, ...]
    advanced_steps: tuple[CompanySetupStep, ...] = ()

    @property
    def total_count(self) -> int:
        return sum(1 for step in self.steps if step.status != "krever_plan")

    @property
    def completed_count(self) -> int:
        return sum(1 for step in self.steps if step.completed)

    @property
    def remaining_count(self) -> int:
        return sum(1 for step in self.steps if not step.completed and step.status != "krever_plan")

    @property
    def actionable_remaining_count(self) -> int:
        return sum(
            1
            for step in self.steps
            if not step.completed and step.status != "krever_plan" and step.can_complete
        )

    @property
    def all_done(self) -> bool:
        return self.remaining_count == 0


def is_sandbox_orgnr(orgnr: str | None) -> bool:
    """True for synthetic ``999xxxxxx`` developer sandbox organisation numbers."""
    if not orgnr:
        return False
    return _SANDBOX_ORGNR_RE.match(orgnr.replace(" ", "")) is not None


def _has_complete_address(company: Company) -> bool:
    return bool(
        (company.address_line or "").strip()
        and (company.postal_code or "").strip()
        and (company.city or "").strip()
    )


def _is_consent_currently_active(consent: BankConsent, *, now: datetime) -> bool:
    if consent.status not in _ACTIVE_CONSENT_STATUSES:
        return False
    if consent.expires_at is None:
        return True
    return as_utc(consent.expires_at) > now


_EN_PLAN_LABELS: dict[str, str] = {
    "Gratis": "Free",
    "KI Start": "AI Start",
    "KI Pluss": "AI Plus",
    "KI Pro": "AI Pro",
    "KI Ekspert": "AI Expert",
}


def _localize_plan_label(label: str | None, *, en: bool) -> str | None:
    if label is None or not en:
        return label
    return _EN_PLAN_LABELS.get(label, label)


def _evaluate_bank_integration_step(
    *,
    consents: Sequence[BankConsent],
    connected_accounts: Sequence[BankConnectedAccount] | None = None,
    latest_onboarding: BankOnboarding | None,
    paid_plan_label: str | None,
    can_complete: bool,
    now: datetime,
    en: bool = False,
) -> CompanySetupStep:
    if en:
        plan_suffix = f" Included in your plan ({paid_plan_label})." if paid_plan_label else ""
        description = (
            "Connect your company's bank accounts directly for automatic bank statements, "
            f"real-time balances, and direct payments with BankID.{plan_suffix}"
        )
        title = "Bank integration"
    else:
        plan_suffix = (
            f" Inkludert i abonnementet ditt ({paid_plan_label})." if paid_plan_label else ""
        )
        description = (
            "Koble selskapets bankkontoer direkte for automatisk kontoutskrift, "
            f"sanntidssaldo og direkte betalinger med BankID.{plan_suffix}"
        )
        title = "Bankintegrasjon"

    evaluated = open_banking.evaluate_company_consents(
        consents, connected_accounts=connected_accounts, now=now
    )
    active_consents = [
        (c, h) for c, h in evaluated if h.effective_status in _ACTIVE_CONSENT_STATUSES
    ]
    if active_consents:
        expiring_soon = any(
            h.effective_status == BankConsentStatus.UTLOP_SNART.value and h.needs_renewal_reminder
            for _, h in active_consents
        )
        return CompanySetupStep(
            code=SetupStepCode.BANKINTEGRASJON,
            title=title,
            description=description,
            completed=True,
            status="ferdig",
            status_note=(
                (
                    "The bank consent is expiring soon and should be renewed with BankID."
                    if en
                    else "Banksamtykket utløper snart og bør fornyes med BankID."
                )
                if expiring_soon
                else None
            ),
            href="/organisasjon/#bankintegrasjon",
            action_label="Manage bank integration" if en else "Administrer bankintegrasjon",
            required_permission=Permission.ORGANIZATION_MANAGE.value,
            can_complete=can_complete,
        )

    pending_consent = any(
        h.effective_status == BankConsentStatus.VENTER.value for _, h in evaluated
    )
    expired_consent = any(
        h.effective_status == BankConsentStatus.UTLOPT.value and h.needs_renewal_reminder
        for _, h in evaluated
    )

    if pending_consent:
        return CompanySetupStep(
            code=SetupStepCode.BANKINTEGRASJON,
            title=title,
            description=description,
            completed=False,
            status="pagaar",
            status_note=(
                "The bank consent is awaiting BankID approval."
                if en
                else "Banksamtykket venter på godkjenning med BankID."
            ),
            href="/organisasjon/#bankintegrasjon",
            action_label="Complete bank integration" if en else "Fullfør bankintegrasjon",
            required_permission=Permission.ORGANIZATION_MANAGE.value,
            can_complete=can_complete,
        )

    if expired_consent:
        return CompanySetupStep(
            code=SetupStepCode.BANKINTEGRASJON,
            title=title,
            description=description,
            completed=False,
            status="pagaar",
            status_note=(
                "The bank consent has expired and must be renewed with BankID."
                if en
                else "Banksamtykket er utløpt og må fornyes med BankID."
            ),
            href="/organisasjon/#bankintegrasjon",
            action_label="Renew bank integration" if en else "Forny bankintegrasjon",
            required_permission=Permission.ORGANIZATION_MANAGE.value,
            can_complete=can_complete,
        )

    if latest_onboarding is not None:
        if latest_onboarding.status == "Accepted":
            return CompanySetupStep(
                code=SetupStepCode.BANKINTEGRASJON,
                title=title,
                description=description,
                completed=False,
                status="pagaar",
                status_note=(
                    (
                        "Company approval is complete. "
                        "Create a bank consent with BankID to connect your accounts."
                    )
                    if en
                    else (
                        "Selskapsgodkjenningen er ferdig. "
                        "Opprett banksamtykke med BankID for å koble til kontoene."
                    )
                ),
                href="/organisasjon/#bankintegrasjon",
                action_label="Connect bank" if en else "Koble til bank",
                required_permission=Permission.ORGANIZATION_MANAGE.value,
                can_complete=can_complete,
            )
        if latest_onboarding.status not in _FINAL_ONBOARDING_STATUSES:
            return CompanySetupStep(
                code=SetupStepCode.BANKINTEGRASJON,
                title=title,
                description=description,
                completed=False,
                status="pagaar",
                status_note=(
                    ("Company approval is in progress. Complete signing to connect your bank.")
                    if en
                    else (
                        "Selskapsgodkjenningen er påbegynt. "
                        "Fullfør signeringen for å koble til banken."
                    )
                ),
                href="/organisasjon/#bankintegrasjon",
                action_label="Complete bank integration" if en else "Fullfør bankintegrasjon",
                required_permission=Permission.ORGANIZATION_MANAGE.value,
                can_complete=can_complete,
            )

    return CompanySetupStep(
        code=SetupStepCode.BANKINTEGRASJON,
        title=title,
        description=description,
        completed=False,
        status="mangler",
        status_note=None,
        href="/organisasjon/#bankintegrasjon",
        action_label="Set up bank integration" if en else "Sett opp bankintegrasjon",
        required_permission=Permission.ORGANIZATION_MANAGE.value,
        can_complete=can_complete,
    )


def _direct_bank_step(
    bank_names: Sequence[str], *, can_complete: bool, en: bool
) -> CompanySetupStep:
    """The bank step of a company whose bank is connected without PSD2."""
    names = ", ".join(bank_names)
    return CompanySetupStep(
        code=SetupStepCode.BANKINTEGRASJON,
        title="Bank integration" if en else "Bankintegrasjon",
        description=(
            "The bank statement is fetched directly from the bank."
            if en
            else "Kontoutskriften hentes direkte fra banken."
        ),
        completed=True,
        status="ferdig",
        status_note=f"Connected: {names}" if en else f"Tilkoblet: {names}",
        href="/organisasjon/#tilkoblinger",
        action_label="Manage connections" if en else "Administrer tilkoblinger",
        required_permission=Permission.ORGANIZATION_MANAGE.value,
        can_complete=can_complete,
    )


async def get_company_setup_status(
    db: AsyncSession,
    *,
    company: Company,
    membership: CompanyMembership,
    capabilities: SetupDeploymentCapabilities,
    include_psd2: bool = True,
    now: datetime | None = None,
) -> CompanySetupStatus:
    """Compute the full setup checklist for a single company (DB-only)."""
    ref_now = as_utc(now or utc_now())
    can_manage = has_permission(membership.role, Permission.ORGANIZATION_MANAGE)
    is_business = not company.is_private and company.orgnr is not None
    is_sandbox = bool(getattr(company, "is_test", False)) or is_sandbox_orgnr(company.orgnr)

    # Test companies, synthetic sandboxes, and dissolved companies have nothing left to onboard.
    if is_sandbox or company.wound_up_on is not None:
        return CompanySetupStatus(
            company_id=company.id,
            paid_plan_active=False,
            paid_plan_label=None,
            bank_integration_available=False,
            steps=(),
        )

    plan_policy = (
        await ext.open_banking_plan_policy(db, company.id, now=ref_now)
        if is_business and capabilities.open_banking_available
        else ext.OpenBankingPlanPolicy(allowed=False)
    )
    paid_plan_active = bool(plan_policy.allowed and plan_policy.plan_code is not None)
    en = is_english()
    localized_plan_label = _localize_plan_label(plan_policy.plan_label, en=en)
    bank_integration_available = bool(
        include_psd2 and is_business and capabilities.open_banking_available and plan_policy.allowed
    )

    steps: list[CompanySetupStep] = []

    has_bank_account = any(acct.is_invoice_eligible for acct in company.bank_accounts)
    steps.append(
        CompanySetupStep(
            code=SetupStepCode.BANKKONTO,
            title="Add bank account" if en else "Legg til bankkonto",
            description=(
                (
                    "Register at least one bank account number for the company so you can send "
                    "invoices and reconcile bank transactions."
                )
                if en
                else (
                    "Registrer minst ett kontonummer for selskapet slik at du kan sende "
                    "fakturaer og avstemme bankbevegelser."
                )
            ),
            completed=has_bank_account,
            status="ferdig" if has_bank_account else "mangler",
            status_note=None,
            href="/organisasjon/#selskap",
            action_label=(
                ("Manage accounts" if has_bank_account else "Add bank account")
                if en
                else ("Administrer kontoer" if has_bank_account else "Legg til kontonummer")
            ),
            required_permission=Permission.ORGANIZATION_MANAGE.value,
            can_complete=can_manage,
        )
    )

    has_address = _has_complete_address(company)
    steps.append(
        CompanySetupStep(
            code=SetupStepCode.ADRESSE,
            title="Business address" if en else "Forretningsadresse",
            description=(
                (
                    "Street address, postal code, and city must appear on all invoices and "
                    "are used when registering for e-invoicing."
                )
                if en
                else (
                    "Gateadresse, postnummer og poststed må stå på alle fakturaer og "
                    "brukes ved registrering for e-faktura."
                )
            ),
            completed=has_address,
            status="ferdig" if has_address else "mangler",
            status_note=None,
            href="/organisasjon/#selskap",
            action_label=(
                ("View address" if has_address else "Add address")
                if en
                else ("Se adresse" if has_address else "Legg til adresse")
            ),
            required_permission=Permission.ORGANIZATION_MANAGE.value,
            can_complete=can_manage,
        )
    )

    if is_business:
        has_logo = company.logo_storage_key is not None
        steps.append(
            CompanySetupStep(
                code=SetupStepCode.FIRMALOGO,
                title="Add company logo" if en else "Legg til firmalogo",
                description=(
                    (
                        "Upload the company's logo so it appears on invoices, quotes, "
                        "and in the company switcher."
                    )
                    if en
                    else (
                        "Last opp logoen til selskapet så den vises på fakturaer, tilbud "
                        "og i selskapsvelgeren."
                    )
                ),
                completed=has_logo,
                status="ferdig" if has_logo else "mangler",
                status_note=None,
                href="/organisasjon/#selskap-logo",
                action_label=(
                    ("Manage logo" if has_logo else "Upload logo")
                    if en
                    else ("Administrer firmalogo" if has_logo else "Last opp firmalogo")
                ),
                required_permission=Permission.ORGANIZATION_MANAGE.value,
                can_complete=can_manage,
            )
        )

    if is_business and capabilities.idporten_available:
        steps.append(
            CompanySetupStep(
                code=SetupStepCode.BEKREFT_SELSKAP,
                title="Verify company in Altinn" if en else "Bekreft selskapet i Altinn",
                description=(
                    (
                        "Verify via ID-porten or Altinn that you are authorised to act for the "
                        "company. Required to enable e-invoicing (EHF)."
                    )
                    if en
                    else (
                        "Vis gjennom ID-porten eller Altinn at du kan opptre for selskapet. "
                        "Kreves for å aktivere e-faktura (EHF)."
                    )
                ),
                completed=company.is_verified,
                status="ferdig" if company.is_verified else "mangler",
                status_note=None,
                href="/organisasjon/#selskap",
                action_label=(
                    ("Verified" if company.is_verified else "Verify company")
                    if en
                    else ("Bekreftet" if company.is_verified else "Bekreft selskapet")
                ),
                required_permission=Permission.ORGANIZATION_MANAGE.value,
                can_complete=can_manage,
            )
        )

    if is_business and capabilities.peppol_available:
        peppol_reg = await db.scalar(
            select(PeppolRegistration).where(PeppolRegistration.company_id == company.id)
        )
        peppol_done = peppol_reg is not None and peppol_reg.verified_at is not None
        peppol_note: str | None = None
        if peppol_done and peppol_reg is not None and not peppol_reg.receiving_enabled:
            peppol_note = (
                "Active for sending EHF. Receiving can be turned on whenever you want."
                if en
                else "Aktiv for sending av EHF. Mottak kan slås på når du vil."
            )
        steps.append(
            CompanySetupStep(
                code=SetupStepCode.EFAKTURA,
                title="Enable e-invoicing (EHF)" if en else "Aktiver e-faktura (EHF)",
                description=(
                    (
                        "Register the company on Peppol to send and optionally receive "
                        f"e-invoices (EHF) directly in {brand_name()}."
                    )
                    if en
                    else (
                        "Registrer selskapet på Peppol for å sende og eventuelt motta "
                        f"e-faktura (EHF) direkte i {brand_name()}."
                    )
                ),
                completed=peppol_done,
                status="ferdig" if peppol_done else "mangler",
                status_note=peppol_note,
                href="/organisasjon/#efaktura",
                action_label=(
                    ("Manage e-invoicing" if peppol_done else "Enable e-invoicing")
                    if en
                    else ("Administrer e-faktura" if peppol_done else "Aktiver e-faktura")
                ),
                required_permission=Permission.ORGANIZATION_MANAGE.value,
                can_complete=can_manage,
            )
        )

    if is_business and capabilities.systemuser_available:
        sys_rows = list(
            await db.scalars(
                select(CompanySystemUser)
                .where(CompanySystemUser.company_id == company.id)
                .order_by(CompanySystemUser.id.desc())
            )
        )
        approved_sys = any(row.is_approved for row in sys_rows)
        pending_sys = not approved_sys and any(row.status.casefold() == "new" for row in sys_rows)
        sys_status: SetupStepStatus = (
            "ferdig" if approved_sys else ("pagaar" if pending_sys else "mangler")
        )
        steps.append(
            CompanySetupStep(
                code=SetupStepCode.ALTINN_SYSTEMBRUKER,
                title=(
                    "Connect to Altinn (system user)" if en else "Koble til Altinn (systembruker)"
                ),
                description=(
                    (
                        f"Grant {brand_name()} access in Altinn for electronic tax cards, "
                        "deadlines, messages from Skatteetaten, A-melding, RF-1086, and annual "
                        "accounts."
                    )
                    if en
                    else (
                        f"Gi {brand_name()} tilgang i Altinn for elektronisk skattekort, frister, "
                        "meldinger fra Skatteetaten, a-melding, RF-1086 og årsregnskap."
                    )
                ),
                completed=approved_sys,
                status=sys_status,
                status_note=(
                    (
                        "The request is awaiting approval in Altinn."
                        if en
                        else "Forespørselen venter på godkjenning i Altinn."
                    )
                    if pending_sys
                    else None
                ),
                href="/organisasjon/#altinn",
                action_label=(
                    (
                        "Manage Altinn"
                        if approved_sys
                        else ("Complete in Altinn" if pending_sys else "Connect to Altinn")
                    )
                    if en
                    else (
                        "Administrer Altinn"
                        if approved_sys
                        else ("Fullfør i Altinn" if pending_sys else "Koble til Altinn")
                    )
                ),
                required_permission=Permission.ORGANIZATION_MANAGE.value,
                can_complete=can_manage,
            )
        )

    if include_psd2 and is_business and capabilities.open_banking_available:
        if bank_integration_available:
            consents = list(
                await db.scalars(
                    select(BankConsent)
                    .where(BankConsent.company_id == company.id)
                    .order_by(BankConsent.id.desc())
                )
            )
            connected_accounts: list[BankConnectedAccount] = []
            if consents:
                connected_accounts = list(
                    await db.scalars(
                        select(BankConnectedAccount).where(
                            BankConnectedAccount.company_id == company.id,
                            BankConnectedAccount.consent_id.in_([c.id for c in consents]),
                        )
                    )
                )
            latest_onboarding = await db.scalar(
                select(BankOnboarding)
                .where(BankOnboarding.company_id == company.id)
                .order_by(BankOnboarding.id.desc())
                .limit(1)
            )
            bank_step = _evaluate_bank_integration_step(
                consents=consents,
                connected_accounts=connected_accounts,
                latest_onboarding=latest_onboarding,
                paid_plan_label=localized_plan_label,
                can_complete=can_manage,
                now=ref_now,
                en=en,
            )
        else:
            bank_step = CompanySetupStep(
                code=SetupStepCode.BANKINTEGRASJON,
                title="Bank integration" if en else "Bankintegrasjon",
                description=(
                    (
                        "Connect your company's bank accounts directly for automatic bank "
                        "statements, real-time balances, and direct payments with BankID. "
                        "This carries a fixed monthly fee per connected company on our side, "
                        "but you can always upload bank statements manually (camt.053) "
                        "for free."
                    )
                    if en
                    else (
                        "Koble selskapets bankkontoer direkte for automatisk kontoutskrift, "
                        "sanntidssaldo og direkte betalinger med BankID. Dette koster oss et "
                        "fast månedsgebyr per tilkoblet selskap, men du kan alltid laste opp "
                        "kontoutskrifter manuelt (camt.053) gratis."
                    )
                ),
                completed=False,
                status="krever_plan",
                status_note=(
                    (
                        "Not included in the free trial."
                        if en
                        else "Ikke inkludert i gratis prøveperiode."
                    )
                    if plan_policy.plan_code not in (None, "free")
                    else None
                ),
                href="/planer/",
                action_label="View plans" if en else "Se planer",
                required_permission=Permission.ORGANIZATION_MANAGE.value,
                can_complete=False,
                info_href="/betalte-tillegg/#bankintegrasjon",
                info_label="Learn more" if en else "Les mer her",
            )
        if not bank_step.completed:
            direct_banks = await direct_bank_names_by_company(db, [company.id])
            if company.id in direct_banks:
                bank_step = _direct_bank_step(
                    direct_banks[company.id], can_complete=can_manage, en=en
                )
        steps.append(bank_step)

    advanced_steps: list[CompanySetupStep] = []
    recurring_done = company.is_recurring_setup_complete
    recurring_note: str | None = None
    if recurring_done and company.email:
        if company.invoice_bcc_email:
            recurring_note = (
                f"Reply-To: {company.email} · Blind copy: {company.invoice_bcc_email}"
                if en
                else f"Svar til: {company.email} · Blindkopi: {company.invoice_bcc_email}"
            )
        else:
            recurring_note = f"Reply-To: {company.email}" if en else f"Svar til: {company.email}"
    elif company.recurring_setup_completed_at is not None:
        if not (company.email or "").strip():
            recurring_note = (
                "Missing company reply-to email address."
                if en
                else "Mangler svaradresse (e-post) for selskapet."
            )
        elif not has_bank_account:
            recurring_note = (
                "Missing bank account for the company."
                if en
                else "Mangler bankkonto for selskapet."
            )

    advanced_steps.append(
        CompanySetupStep(
            code=SetupStepCode.FASTE_FAKTURAER,
            title="Recurring invoice setup" if en else "Oppsett for faste fakturaer",
            description=(
                (
                    "Choose a reply-to email, optional blind copy (BCC), and default delivery "
                    "channel before creating recurring invoices and subscriptions."
                )
                if en
                else (
                    "Velg svaradresse, eventuell blindkopi (BCC) og standard leveringsmåte "
                    "før du tar i bruk faste fakturaer og abonnement."
                )
            ),
            completed=recurring_done,
            status="ferdig" if recurring_done else "mangler",
            status_note=recurring_note,
            href="/faktura/#innstillinger-faste",
            action_label=(
                ("Manage recurring invoices" if recurring_done else "Set up recurring invoices")
                if en
                else (
                    "Administrer faste fakturaer" if recurring_done else "Sett opp faste fakturaer"
                )
            ),
            required_permission=Permission.ORGANIZATION_MANAGE.value,
            can_complete=can_manage,
        )
    )

    return CompanySetupStatus(
        company_id=company.id,
        paid_plan_active=paid_plan_active,
        paid_plan_label=localized_plan_label,
        bank_integration_available=bank_integration_available,
        steps=tuple(steps),
        advanced_steps=tuple(advanced_steps),
    )


async def pending_setup_steps_by_company(
    db: AsyncSession,
    companies_with_memberships: Sequence[tuple[Company, CompanyMembership]],
    *,
    capabilities: SetupDeploymentCapabilities,
    include_psd2: bool = True,
    now: datetime | None = None,
) -> dict[int, list[str]]:
    """Batch-compute actionable pending setup step codes for a list of companies.

    Called by ``GET /api/v1/companies`` so the top navigation setup badge renders
    with zero extra round trips. Uses at most one batched query per enabled
    integration and skips companies where the caller lacks ``organization:manage``
    (including zero-books employee roles), synthetic sandboxes, and wound-up
    companies.
    """
    ref_now = as_utc(now or utc_now())
    result: dict[int, list[str]] = {
        company.id: [] for company, _membership in companies_with_memberships
    }

    eligible: list[Company] = [
        company
        for company, membership in companies_with_memberships
        if has_permission(membership.role, Permission.ORGANIZATION_MANAGE)
        and company.wound_up_on is None
        and not getattr(company, "is_test", False)
        and not is_sandbox_orgnr(company.orgnr)
    ]
    if not eligible:
        return result

    business_ids = [
        company.id for company in eligible if not company.is_private and company.orgnr is not None
    ]

    peppol_verified_ids: set[int] = set()
    if business_ids and capabilities.peppol_available:
        rows = await db.scalars(
            select(PeppolRegistration.company_id).where(
                PeppolRegistration.company_id.in_(business_ids),
                PeppolRegistration.verified_at.is_not(None),
            )
        )
        peppol_verified_ids = set(rows)

    systemuser_approved_ids: set[int] = set()
    if business_ids and capabilities.systemuser_available:
        rows = await db.scalars(
            select(CompanySystemUser.company_id)
            .where(
                CompanySystemUser.company_id.in_(business_ids),
                func.lower(CompanySystemUser.status) == "accepted",
            )
            .distinct()
        )
        systemuser_approved_ids = set(rows)

    paid_bank_ids: set[int] = set()
    connected_bank_ids: set[int] = set()
    if business_ids and include_psd2 and capabilities.open_banking_available:
        for company_id in business_ids:
            policy = await ext.open_banking_plan_policy(db, company_id, now=ref_now)
            if policy.allowed:
                paid_bank_ids.add(company_id)

        if paid_bank_ids:
            consent_rows = list(
                await db.scalars(
                    select(BankConsent).where(
                        BankConsent.company_id.in_(paid_bank_ids),
                        BankConsent.status.in_(_ACTIVE_CONSENT_STATUSES),
                    )
                )
            )
            for consent in consent_rows:
                if _is_consent_currently_active(consent, now=ref_now):
                    connected_bank_ids.add(consent.company_id)
            connected_bank_ids |= (await direct_bank_names_by_company(db, paid_bank_ids)).keys()

    for company in eligible:
        pending: list[str] = []
        if not any(acct.is_invoice_eligible for acct in company.bank_accounts):
            pending.append(SetupStepCode.BANKKONTO.value)
        if not _has_complete_address(company):
            pending.append(SetupStepCode.ADRESSE.value)

        is_business = not company.is_private and company.orgnr is not None
        if is_business:
            if company.logo_storage_key is None:
                pending.append(SetupStepCode.FIRMALOGO.value)
            if capabilities.idporten_available and not company.is_verified:
                pending.append(SetupStepCode.BEKREFT_SELSKAP.value)
            if capabilities.peppol_available and company.id not in peppol_verified_ids:
                pending.append(SetupStepCode.EFAKTURA.value)
            if capabilities.systemuser_available and company.id not in systemuser_approved_ids:
                pending.append(SetupStepCode.ALTINN_SYSTEMBRUKER.value)
            if company.id in paid_bank_ids and company.id not in connected_bank_ids:
                pending.append(SetupStepCode.BANKINTEGRASJON.value)

        result[company.id] = pending

    return result
