"""Shared constants, view dataclasses, and PII-key-rotation-safe matching for NAV LPS sync."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.config import Settings, get_settings
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.fravaer.models import (
    InntektsmeldingStatus,
    NavApiFamily,
    NavForespoersel,
    NavSykmelding,
)
from myntos.domain.ledger.models import Company
from myntos.domain.lonn import pii
from myntos.domain.lonn.errors import PayrollPiiNotAvailableError
from myntos.domain.lonn.models import Employee, PayrollSettings
from myntos.integrations.altinn import systemregister
from myntos.integrations.nav import foreldrepenger as nav_fp
from myntos.integrations.nav import sif as nav_sif
from myntos.integrations.nav import sykepenger as nav_syk

ALL_NAV_RESOURCES: tuple[str, ...] = (
    systemregister.NAV_SYKEPENGER_INNTEKTSMELDING_RESOURCE,
    systemregister.NAV_SYKEPENGER_SYKMELDING_RESOURCE,
    systemregister.NAV_FORELDREPENGER_INNTEKTSMELDING_RESOURCE,
    systemregister.NAV_SIF_INNTEKTSMELDING_RESOURCE,
)

_RESOURCE_LABELS_NB: dict[str, str] = {
    systemregister.NAV_SYKEPENGER_INNTEKTSMELDING_RESOURCE: "NAV Inntektsmelding sykepenger",
    systemregister.NAV_SYKEPENGER_SYKMELDING_RESOURCE: "NAV Sykmeldinger",
    systemregister.NAV_FORELDREPENGER_INNTEKTSMELDING_RESOURCE: (
        "NAV Inntektsmelding foreldrepenger"
    ),
    systemregister.NAV_SIF_INNTEKTSMELDING_RESOURCE: "NAV Inntektsmelding sykdom i familien",
}

_API_TO_IM_SCOPE_RESOURCE: dict[str, tuple[str, str]] = {
    NavApiFamily.SYKEPENGER.value: (
        nav_syk.SCOPE,
        systemregister.NAV_SYKEPENGER_INNTEKTSMELDING_RESOURCE,
    ),
    NavApiFamily.FORELDREPENGER.value: (
        nav_fp.SCOPE,
        systemregister.NAV_FORELDREPENGER_INNTEKTSMELDING_RESOURCE,
    ),
    NavApiFamily.SIF.value: (
        nav_sif.SCOPE,
        systemregister.NAV_SIF_INNTEKTSMELDING_RESOURCE,
    ),
}

_VALID_API_FAMILIES = frozenset(_API_TO_IM_SCOPE_RESOURCE.keys())
_OPEN_FORESPOERSEL_STATUSES = frozenset({"AKTIV", "UNDER_BEHANDLING", "NY", "OPEN"})


@dataclass(frozen=True)
class NavLpsStatusView:
    """Readiness snapshot for NAV LPS Inntektsmelding & Sykmelding integration."""

    maskinporten_configured: bool
    environment: str
    company_orgnr: str | None
    underenhet_orgnr: str | None
    effective_underenhet_orgnr: str | None
    has_underenhet_configured: bool
    sykepenger_inntektsmelding_ready: bool
    sykepenger_sykmelding_ready: bool
    foreldrepenger_ready: bool
    sif_ready: bool
    approved_resources: tuple[str, ...]
    missing_resources: tuple[str, ...]
    open_forespoersler_count: int
    unimported_sykmeldinger_count: int
    last_forespoersler_sync_at: datetime | None
    last_sykmeldinger_sync_at: datetime | None


@dataclass(frozen=True)
class NavForespoerselSyncResult:
    """Outcome of syncing NAV inntektsmelding requests across one or more API families."""

    fetched_count: int
    created_count: int
    updated_count: int
    matched_employees_count: int
    api_families_synced: tuple[str, ...]
    items: list[NavForespoersel]


@dataclass(frozen=True)
class NavSykmeldingSyncResult:
    """Outcome of syncing NAV sykmeldinger from ``sykepenger-api``."""

    fetched_count: int
    created_count: int
    updated_count: int
    matched_employees_count: int
    items: list[NavSykmelding]


@dataclass(frozen=True)
class NavAinntektComparison:
    """Comparison between NAV's A-inntekt 3-month basis and Myntos's draft calculation."""

    draft_id: int
    api_family: str
    nav_forespoersel_id: str
    inntektsdato: date
    inntekt_per_maaned: dict[str, Decimal | None]
    gjennomsnitt_av_maaneder: Decimal
    myntos_calculated_monthly_income: Decimal
    effective_monthly_income: Decimal
    difference: Decimal


def is_nav_lps_configured(settings: Settings | None = None) -> bool:
    """Whether Maskinporten client credentials are configured on this deployment."""
    cfg = settings or get_settings()
    has_mp_key = cfg.maskinporten_key_material is not None or cfg.maskinporten_key_file is not None
    return bool((cfg.maskinporten_client_id or "").strip() and has_mp_key)


async def _underenhet_orgnr(
    db: AsyncSession, company: Company, hovedenhet_orgnr: str
) -> tuple[str | None, str]:
    settings_row = await db.scalar(
        select(PayrollSettings).where(PayrollSettings.company_id == company.id)
    )
    configured = (
        (settings_row.underenhet_orgnr or "").strip() if settings_row is not None else ""
    ) or None
    return configured, configured or hovedenhet_orgnr


async def _employee_hmac_map(db: AsyncSession, company: Company) -> dict[str, Employee]:
    rows = list(await db.scalars(select(Employee).where(Employee.company_id == company.id)))
    return {emp.fnr_hmac: emp for emp in rows if emp.fnr_hmac}


def _match_fnr_safely(
    company_id: int,
    raw_fnr: str | None,
    emp_by_hmac: dict[str, Employee],
    *,
    settings: Settings | None = None,
) -> tuple[Employee | None, str | None, str]:
    """Match an incoming NAV 11-digit fnr across active + rotated HMAC keys without storing fnr."""
    if not raw_fnr:
        return None, None, "****** *****"
    digits = raw_fnr.strip()
    if len(digits) != 11 or not digits.isdigit():
        return None, None, "****** *****"
    masked = pii.mask_fnr(digits)
    if not pii.is_pii_encryption_configured(settings):
        return None, None, masked
    candidates = pii.fnr_hmac_candidates(company_id, digits, settings=settings)
    primary_digest = candidates[0]
    matched = next((emp_by_hmac[cand] for cand in candidates if cand in emp_by_hmac), None)
    return matched, primary_digest, masked


def _map_nav_status_to_draft_status(nav_status: str) -> str:
    upper = nav_status.strip().upper()
    if upper in ("GODKJENT", "FERDIG", "OK"):
        return InntektsmeldingStatus.GODKJENT_NAV.value
    if upper in ("AVVIST", "FEILET"):
        return InntektsmeldingStatus.AVVIST_NAV.value
    return InntektsmeldingStatus.SENDT_NAV.value


async def _resolve_employee_for_synced_row(
    db: AsyncSession,
    company: Company,
    *,
    stored_employee_id: int | None,
    stored_fnr_hmac: str | None,
    override_employee_id: int | None,
    settings: Settings | None = None,
) -> Employee | None:
    if override_employee_id is not None:
        return await fravaer_service._load_employee(db, company, override_employee_id)
    if stored_employee_id is not None:
        return await fravaer_service._load_employee(db, company, stored_employee_id)
    if stored_fnr_hmac:
        matched: Employee | None = await db.scalar(
            select(Employee)
            .options(selectinload(Employee.employments))
            .where(
                Employee.company_id == company.id,
                Employee.fnr_hmac == stored_fnr_hmac,
            )
        )
        if matched is not None:
            return matched
        # After PAYROLL_PII_ENCRYPTION_KEY rotation (before every row is re-encrypted
        # or for NAV rows synced under the prior key), check all valid HMAC candidates
        # derived from each company employee's decrypted fnr.
        cfg = settings or get_settings()
        if (
            pii.is_pii_encryption_configured(cfg)
            and cfg.payroll_pii_encryption_key.strip()
            and cfg.government_token_key.strip()
        ):
            employees = list(
                await db.scalars(
                    select(Employee)
                    .options(selectinload(Employee.employments))
                    .where(Employee.company_id == company.id)
                )
            )
            for emp in employees:
                try:
                    plain_fnr = pii.open_fnr(emp.fnr_encrypted, settings=cfg)
                except PayrollPiiNotAvailableError:
                    continue
                if stored_fnr_hmac in pii.fnr_hmac_candidates(company.id, plain_fnr, settings=cfg):
                    return emp
    return None
