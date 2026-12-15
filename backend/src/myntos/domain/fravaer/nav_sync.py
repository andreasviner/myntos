"""Live NAV LPS integration service: sykmeldinger, forespørsler, A-inntekt, and submission.

Orchestrates Myntos's database records with NAV's three LPS Maskinporten APIs:
1. Sykepenger (``nav:helseytelser/sykepenger``, resources
   ``nav_sykepenger_inntektsmelding`` & ``nav_sykepenger_sykmelding``)
2. Foreldrepenger & Svangerskapspenger (``nav:inntektsmelding/foreldrepenger``,
   resource ``nav_foreldrepenger_inntektsmelding``)
3. Sykdom i familien / K9 (``nav:inntektsmelding/sif``, resource
   ``nav_sykdom-i-familien_inntektsmelding``)

Hard invariants enforced here:
- **Strict company isolation:** every sub-resource lookup filters on
  ``company.id`` BEFORE checking Maskinporten/systembruker availability, so a
  sibling company's ID always answers 404.
- **Hovedenhet vs. underenhet:** Maskinporten systembruker tokens always name
  the legal entity (``company.orgnr``), whereas NAV API filter/submission
  payloads use ``PayrollSettings.underenhet_orgnr or company.orgnr``.
- **Zero plaintext ``fnr`` persistence or logging:** incoming national IDs are
  matched against ``Employee.fnr_hmac`` using keyed per-company HMAC-SHA256 and
  stored only as ``fnr_hmac`` + ``fnr_masked``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.auth.maskinporten import MaskinportenError, get_token_provider
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.fravaer.errors import (
    InvalidAbsenceDataError,
    NavForespoerselNotFoundError,
    NavInntektsmeldingNotAvailableError,
    NavInntektsmeldingRemoteError,
    NavInntektsmeldingStateError,
    NavSykmeldingNotFoundError,
)
from myntos.domain.fravaer.models import (
    AbsenceKind,
    AbsenceRecord,
    AbsenceStatus,
    InntektsmeldingDraft,
    InntektsmeldingStatus,
    InntektsmeldingYtelse,
    NavApiFamily,
    NavForespoersel,
    NavSykmelding,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import pii
from myntos.domain.lonn.models import Employee, PayrollSettings
from myntos.integrations.altinn import systemregister
from myntos.integrations.nav import foreldrepenger as nav_fp
from myntos.integrations.nav import sif as nav_sif
from myntos.integrations.nav import sykepenger as nav_syk
from myntos.integrations.nav.errors import (
    NavAinntektResponse,
    NavAuthError,
    NavDuplicateError,
    NavLpsError,
    NavValidationError,
)

logger = logging.getLogger(__name__)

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


async def _acquire_nav_token(
    db: AsyncSession,
    company: Company,
    *,
    scope: str,
    resource: str,
    settings: Settings | None = None,
) -> tuple[str, str]:
    """Acquire a raw Maskinporten systembruker JWT for ``company`` and ``resource``.

    Returns ``(token, hovedenhet_orgnr)``. Never performs an Altinn token
    exchange because NAV introspects the Maskinporten JWT directly.
    """
    cfg = settings or get_settings()
    hovedenhet_orgnr = require_company_orgnr(company, feature="NAV Inntektsmelding og sykmelding")
    if not is_nav_lps_configured(cfg):
        raise NavInntektsmeldingNotAvailableError(
            "NAV-integrasjonen (Maskinporten) er ikke konfigurert i denne installasjonen."
        )

    sysuser = await systemuser_service.approved_for_resource(db, company, resource)
    if sysuser is None:
        label = _RESOURCE_LABELS_NB.get(resource, resource)
        raise NavInntektsmeldingNotAvailableError(
            f"Selskapet mangler godkjent Altinn-systembruker med tilgang til «{label}» "
            f"({resource}). Opprett eller oppdater systembruker under Innstillinger for "
            "selskapet → Altinn-tilkobling."
        )

    try:
        token = await get_token_provider().get_access_token(
            [scope],
            systemuser_org=hovedenhet_orgnr,
            external_ref=sysuser.external_ref,
        )
    except MaskinportenError as err:
        logger.error("Maskinporten token request failed for NAV resource %s", resource)
        raise NavInntektsmeldingRemoteError(
            "Klarte ikke å hente tilgangstoken fra Maskinporten for NAV."
        ) from err
    return token, hovedenhet_orgnr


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
    """Match an incoming NAV 11-digit fnr without ever storing plaintext fnr."""
    if not raw_fnr:
        return None, None, "****** *****"
    digits = raw_fnr.strip()
    if len(digits) != 11 or not digits.isdigit():
        return None, None, "****** *****"
    masked = pii.mask_fnr(digits)
    if not pii.is_pii_encryption_configured(settings):
        return None, None, masked
    digest = pii.fnr_hmac(company_id, digits, settings=settings)
    return emp_by_hmac.get(digest), digest, masked


def _map_nav_status_to_draft_status(nav_status: str) -> str:
    upper = nav_status.strip().upper()
    if upper in ("GODKJENT", "FERDIG", "OK"):
        return InntektsmeldingStatus.GODKJENT_NAV.value
    if upper in ("AVVIST", "FEILET"):
        return InntektsmeldingStatus.AVVIST_NAV.value
    return InntektsmeldingStatus.SENDT_NAV.value


# --- Status & local queries -----------------------------------------------------------


async def get_nav_lps_status(
    db: AsyncSession,
    company: Company,
    *,
    settings: Settings | None = None,
) -> NavLpsStatusView:
    """Return connection readiness, approved resources, and local queue counts for NAV LPS."""
    cfg = settings or get_settings()
    mp_ok = is_nav_lps_configured(cfg)
    company_orgnr = (company.orgnr or "").strip() or None
    settings_row = await db.scalar(
        select(PayrollSettings).where(PayrollSettings.company_id == company.id)
    )
    underenhet = (
        (settings_row.underenhet_orgnr or "").strip() if settings_row is not None else ""
    ) or None
    effective_underenhet = underenhet or company_orgnr

    approved: list[str] = []
    missing: list[str] = []
    for res in ALL_NAV_RESOURCES:
        sysuser = await systemuser_service.approved_for_resource(db, company, res)
        if sysuser is not None:
            approved.append(res)
        else:
            missing.append(res)
    approved_set = set(approved)

    open_foresp_count = int(
        (
            await db.scalar(
                select(func.count(NavForespoersel.id)).where(
                    NavForespoersel.company_id == company.id,
                    NavForespoersel.status.in_(tuple(_OPEN_FORESPOERSEL_STATUSES)),
                )
            )
        )
        or 0
    )
    unimported_sykm_count = int(
        (
            await db.scalar(
                select(func.count(NavSykmelding.id)).where(
                    NavSykmelding.company_id == company.id,
                    NavSykmelding.absence_record_id.is_(None),
                )
            )
        )
        or 0
    )
    last_foresp_sync = await db.scalar(
        select(func.max(NavForespoersel.synced_at)).where(NavForespoersel.company_id == company.id)
    )
    last_sykm_sync = await db.scalar(
        select(func.max(NavSykmelding.synced_at)).where(NavSykmelding.company_id == company.id)
    )

    has_orgnr = company_orgnr is not None
    return NavLpsStatusView(
        maskinporten_configured=mp_ok,
        environment="production" if cfg._nav_is_production else "test",
        company_orgnr=company_orgnr,
        underenhet_orgnr=underenhet,
        effective_underenhet_orgnr=effective_underenhet,
        has_underenhet_configured=underenhet is not None,
        sykepenger_inntektsmelding_ready=mp_ok
        and has_orgnr
        and systemregister.NAV_SYKEPENGER_INNTEKTSMELDING_RESOURCE in approved_set,
        sykepenger_sykmelding_ready=mp_ok
        and has_orgnr
        and systemregister.NAV_SYKEPENGER_SYKMELDING_RESOURCE in approved_set,
        foreldrepenger_ready=mp_ok
        and has_orgnr
        and systemregister.NAV_FORELDREPENGER_INNTEKTSMELDING_RESOURCE in approved_set,
        sif_ready=mp_ok
        and has_orgnr
        and systemregister.NAV_SIF_INNTEKTSMELDING_RESOURCE in approved_set,
        approved_resources=tuple(approved),
        missing_resources=tuple(missing),
        open_forespoersler_count=open_foresp_count,
        unimported_sykmeldinger_count=unimported_sykm_count,
        last_forespoersler_sync_at=last_foresp_sync,
        last_sykmeldinger_sync_at=last_sykm_sync,
    )


async def get_nav_forespoersel(
    db: AsyncSession, company: Company, forespoersel_id: int
) -> NavForespoersel:
    """Load one synced NAV forespørsel strictly scoped to ``company.id``, or raise 404."""
    row = await db.scalar(
        select(NavForespoersel)
        .options(selectinload(NavForespoersel.employee), selectinload(NavForespoersel.draft))
        .where(NavForespoersel.id == forespoersel_id, NavForespoersel.company_id == company.id)
    )
    if row is None:
        raise NavForespoerselNotFoundError("finner ikke NAV-forespørselen om inntektsmelding")
    return row


async def list_nav_forespoersler(
    db: AsyncSession,
    company: Company,
    *,
    api_family: str | None = None,
    status: str | None = None,
    employee_id: int | None = None,
) -> list[NavForespoersel]:
    """List synced NAV forespørsler for ``company`` with optional filters."""
    if api_family is not None and api_family not in _VALID_API_FAMILIES:
        raise InvalidAbsenceDataError(
            "ugyldig NAV-tjeneste; velg sykepenger, foreldrepenger eller sif"
        )

    query = (
        select(NavForespoersel)
        .options(selectinload(NavForespoersel.employee), selectinload(NavForespoersel.draft))
        .where(NavForespoersel.company_id == company.id)
        .order_by(NavForespoersel.first_absence_day.desc(), NavForespoersel.id.desc())
    )
    if api_family is not None:
        query = query.where(NavForespoersel.api_family == api_family)
    if status is not None:
        query = query.where(NavForespoersel.status == status)
    if employee_id is not None:
        query = query.where(NavForespoersel.employee_id == employee_id)
    return list(await db.scalars(query))


async def get_nav_sykmelding(
    db: AsyncSession, company: Company, sykmelding_id: int
) -> NavSykmelding:
    """Load one synced NAV sykmelding strictly scoped to ``company.id``, or raise 404."""
    row = await db.scalar(
        select(NavSykmelding)
        .options(
            selectinload(NavSykmelding.employee),
            selectinload(NavSykmelding.absence_record),
        )
        .where(NavSykmelding.id == sykmelding_id, NavSykmelding.company_id == company.id)
    )
    if row is None:
        raise NavSykmeldingNotFoundError("finner ikke NAV-sykmeldingen")
    return row


async def list_nav_sykmeldinger(
    db: AsyncSession,
    company: Company,
    *,
    employee_id: int | None = None,
    only_unimported: bool = False,
) -> list[NavSykmelding]:
    """List synced NAV sykmeldinger for ``company``."""
    query = (
        select(NavSykmelding)
        .options(
            selectinload(NavSykmelding.employee),
            selectinload(NavSykmelding.absence_record),
        )
        .where(NavSykmelding.company_id == company.id)
        .order_by(NavSykmelding.start_date.desc(), NavSykmelding.id.desc())
    )
    if employee_id is not None:
        query = query.where(NavSykmelding.employee_id == employee_id)
    if only_unimported:
        query = query.where(NavSykmelding.absence_record_id.is_(None))
    return list(await db.scalars(query))


# --- Live NAV sync: forespørsler & sykmeldinger ---------------------------------------


async def sync_nav_forespoersler(
    db: AsyncSession,
    company: Company,
    *,
    api_families: list[str] | None = None,
    fom: date | None = None,
    tom: date | None = None,
    settings: Settings | None = None,
) -> NavForespoerselSyncResult:
    """Fetch and upsert inntektsmelding requests from NAV across requested API families."""
    cfg = settings or get_settings()
    if fom is not None and tom is not None and tom < fom:
        raise InvalidAbsenceDataError("til-dato kan ikke være før fra-dato")

    if api_families is not None:
        cleaned_families = list(dict.fromkeys(f.strip().lower() for f in api_families if f.strip()))
        if not cleaned_families:
            raise InvalidAbsenceDataError(
                "velg minst en NAV-tjeneste (sykepenger, foreldrepenger eller sif)"
            )
        invalid = [f for f in cleaned_families if f not in _VALID_API_FAMILIES]
        if invalid:
            raise InvalidAbsenceDataError(
                "ugyldig NAV-tjeneste; velg sykepenger, foreldrepenger eller sif"
            )
        target_families = cleaned_families
    else:
        # Auto-select every NAV forespørsel family whose Altinn resource is approved.
        require_company_orgnr(company, feature="NAV Inntektsmelding og sykmelding")
        if not is_nav_lps_configured(cfg):
            raise NavInntektsmeldingNotAvailableError(
                "NAV-integrasjonen (Maskinporten) er ikke konfigurert i denne installasjonen."
            )
        target_families = []
        for fam, (_scope, res) in _API_TO_IM_SCOPE_RESOURCE.items():
            if await systemuser_service.approved_for_resource(db, company, res) is not None:
                target_families.append(fam)
        if not target_families:
            raise NavInntektsmeldingNotAvailableError(
                "Selskapet mangler godkjent Altinn-systembruker med tilgang til NAV "
                "Inntektsmelding. Opprett eller oppdater systembruker under Innstillinger for "
                "selskapet → Altinn-tilkobling."
            )

    emp_by_hmac = await _employee_hmac_map(db, company)
    now = utc_now()
    fetched_total = 0
    created_total = 0
    updated_total = 0
    matched_total = 0

    for family in target_families:
        scope, resource = _API_TO_IM_SCOPE_RESOURCE[family]
        token, hovedenhet = await _acquire_nav_token(
            db, company, scope=scope, resource=resource, settings=cfg
        )
        _, underenhet = await _underenhet_orgnr(db, company, hovedenhet)

        fra_loepenr: int | None = None
        if fom is None and tom is None:
            max_lope = await db.scalar(
                select(func.max(NavForespoersel.nav_loepenr)).where(
                    NavForespoersel.company_id == company.id,
                    NavForespoersel.api_family == family,
                )
            )
            if max_lope is not None:
                fra_loepenr = int(max_lope) + 1

        try:
            normalized_rows: list[dict[str, Any]] = []
            if family == NavApiFamily.SYKEPENGER.value:
                syk_items = await nav_syk.fetch_forespoersler(
                    token,
                    orgnr=underenhet,
                    fom=fom,
                    tom=tom,
                    fra_loepenr=fra_loepenr,
                    settings=cfg,
                )
                for s in syk_items:
                    normalized_rows.append(
                        {
                            "ref_id": s.nav_referanse_id,
                            "loepenr": s.loepenr,
                            "orgnr": s.orgnr,
                            "fnr": s.fnr,
                            "ytelse": InntektsmeldingYtelse.SYKEPENGER.value,
                            "ytelse_raw": "SYKEPENGER",
                            "ftype": s.forespoersel_type,
                            "status": s.status,
                            "first_day": s.first_absence_day,
                            "inntektsdato": s.inntektsdato,
                            "periods": list(s.periods),
                            "egenmeldinger": list(s.egenmeldinger),
                            "nav_im_id": s.nav_inntektsmelding_id,
                            "created_at": s.created_at,
                        }
                    )
            elif family == NavApiFamily.FORELDREPENGER.value:
                fp_items = await nav_fp.fetch_forespoersler(
                    token,
                    orgnr=underenhet,
                    fom=fom,
                    tom=tom,
                    fra_loepenr=fra_loepenr,
                    settings=cfg,
                )
                for f_item in fp_items:
                    normalized_rows.append(
                        {
                            "ref_id": f_item.forespoersel_id,
                            "loepenr": f_item.loepenr,
                            "orgnr": f_item.orgnr,
                            "fnr": f_item.soeker_fnr,
                            "ytelse": f_item.ytelse,
                            "ytelse_raw": f_item.ytelse_raw,
                            "ftype": None,
                            "status": f_item.status,
                            "first_day": f_item.startdato,
                            "inntektsdato": f_item.startdato,
                            "periods": [],
                            "egenmeldinger": [],
                            "nav_im_id": f_item.nav_inntektsmelding_id,
                            "created_at": f_item.created_at,
                        }
                    )
            else:
                sif_items = await nav_sif.fetch_forespoersler(
                    token,
                    orgnr=underenhet,
                    fom=fom,
                    tom=tom,
                    fra_loepenr=fra_loepenr,
                    settings=cfg,
                )
                for k9 in sif_items:
                    normalized_rows.append(
                        {
                            "ref_id": k9.forespoersel_id,
                            "loepenr": k9.loepenr,
                            "orgnr": k9.orgnr,
                            "fnr": k9.soeker_fnr,
                            "ytelse": k9.ytelse,
                            "ytelse_raw": k9.ytelse_raw,
                            "ftype": None,
                            "status": k9.status,
                            "first_day": k9.startdato,
                            "inntektsdato": k9.startdato,
                            "periods": list(k9.etterspurte_perioder),
                            "egenmeldinger": [],
                            "nav_im_id": k9.nav_inntektsmelding_id,
                            "created_at": k9.created_at,
                        }
                    )
        except NavLpsError as err:
            raise NavInntektsmeldingRemoteError(err.message) from err

        fetched_total += len(normalized_rows)

        for item in normalized_rows:
            emp, digest, masked = _match_fnr_safely(
                company.id, item["fnr"], emp_by_hmac, settings=cfg
            )
            if emp is not None:
                matched_total += 1

            existing = await db.scalar(
                select(NavForespoersel).where(
                    NavForespoersel.company_id == company.id,
                    NavForespoersel.api_family == family,
                    NavForespoersel.nav_forespoersel_id == item["ref_id"],
                )
            )
            periods_str = (
                fravaer_service.encode_json_list(item["periods"]) if item["periods"] else None
            )
            egen_str = (
                fravaer_service.encode_json_list(item["egenmeldinger"])
                if item["egenmeldinger"]
                else None
            )

            # Check if an existing InntektsmeldingDraft in this company already links to this ref.
            linked_draft_id = await db.scalar(
                select(InntektsmeldingDraft.id)
                .where(
                    InntektsmeldingDraft.company_id == company.id,
                    InntektsmeldingDraft.nav_forespoersel_id == item["ref_id"],
                )
                .order_by(InntektsmeldingDraft.id.desc())
                .limit(1)
            )

            if existing is None:
                row = NavForespoersel(
                    company_id=company.id,
                    employee_id=emp.id if emp is not None else None,
                    api_family=family,
                    nav_forespoersel_id=item["ref_id"],
                    nav_loepenr=item["loepenr"],
                    underenhet_orgnr=item["orgnr"][:9],
                    fnr_hmac=digest,
                    fnr_masked=masked,
                    ytelse=item["ytelse"],
                    nav_ytelse_raw=item["ytelse_raw"],
                    forespoersel_type=item["ftype"],
                    status=item["status"],
                    first_absence_day=item["first_day"],
                    inntektsdato=item["inntektsdato"],
                    periods_json=periods_str,
                    egenmeldinger_json=egen_str,
                    nav_inntektsmelding_id=item["nav_im_id"],
                    draft_id=linked_draft_id,
                    nav_created_at=item["created_at"],
                    synced_at=now,
                    created_at=now,
                )
                db.add(row)
                created_total += 1
            else:
                if existing.employee_id is None and emp is not None:
                    existing.employee_id = emp.id
                if digest is not None:
                    existing.fnr_hmac = digest
                if masked != "****** *****":
                    existing.fnr_masked = masked
                if item["loepenr"] is not None:
                    existing.nav_loepenr = item["loepenr"]
                existing.status = item["status"]
                if item["ftype"] is not None:
                    existing.forespoersel_type = item["ftype"]
                if item["first_day"] is not None:
                    existing.first_absence_day = item["first_day"]
                if item["inntektsdato"] is not None:
                    existing.inntektsdato = item["inntektsdato"]
                if periods_str is not None:
                    existing.periods_json = periods_str
                if egen_str is not None:
                    existing.egenmeldinger_json = egen_str
                if item["nav_im_id"] is not None:
                    existing.nav_inntektsmelding_id = item["nav_im_id"]
                if existing.draft_id is None and linked_draft_id is not None:
                    existing.draft_id = linked_draft_id
                existing.synced_at = now
                updated_total += 1

    await db.flush()
    items = await list_nav_forespoersler(db, company)
    return NavForespoerselSyncResult(
        fetched_count=fetched_total,
        created_count=created_total,
        updated_count=updated_total,
        matched_employees_count=matched_total,
        api_families_synced=tuple(target_families),
        items=items,
    )


async def sync_nav_sykmeldinger(
    db: AsyncSession,
    company: Company,
    *,
    fom: date | None = None,
    tom: date | None = None,
    settings: Settings | None = None,
) -> NavSykmeldingSyncResult:
    """Fetch and upsert digital sick notes (sykmeldinger) from NAV Sykepenger LPS API."""
    cfg = settings or get_settings()
    if fom is not None and tom is not None and tom < fom:
        raise InvalidAbsenceDataError("til-dato kan ikke være før fra-dato")

    token, hovedenhet = await _acquire_nav_token(
        db,
        company,
        scope=nav_syk.SCOPE,
        resource=systemregister.NAV_SYKEPENGER_SYKMELDING_RESOURCE,
        settings=cfg,
    )
    _, underenhet = await _underenhet_orgnr(db, company, hovedenhet)

    fra_loepenr: int | None = None
    if fom is None and tom is None:
        max_lope = await db.scalar(
            select(func.max(NavSykmelding.nav_loepenr)).where(
                NavSykmelding.company_id == company.id
            )
        )
        if max_lope is not None:
            fra_loepenr = int(max_lope) + 1

    try:
        remote_items = await nav_syk.fetch_sykmeldinger(
            token,
            orgnr=underenhet,
            fom=fom,
            tom=tom,
            fra_loepenr=fra_loepenr,
            settings=cfg,
        )
    except NavLpsError as err:
        raise NavInntektsmeldingRemoteError(err.message) from err

    emp_by_hmac = await _employee_hmac_map(db, company)
    now = utc_now()
    created_total = 0
    updated_total = 0
    matched_total = 0

    for item in remote_items:
        emp, digest, masked = _match_fnr_safely(company.id, item.fnr, emp_by_hmac, settings=cfg)
        if emp is not None:
            matched_total += 1

        existing = await db.scalar(
            select(NavSykmelding).where(
                NavSykmelding.company_id == company.id,
                NavSykmelding.nav_sykmelding_id == item.sykmelding_id,
            )
        )
        periods_str = fravaer_service.encode_json_list(list(item.periods)) if item.periods else None
        egen_str = (
            fravaer_service.encode_json_list(list(item.egenmeldinger))
            if item.egenmeldinger
            else None
        )

        if existing is None:
            row = NavSykmelding(
                company_id=company.id,
                employee_id=emp.id if emp is not None else None,
                nav_sykmelding_id=item.sykmelding_id,
                nav_loepenr=item.loepenr,
                underenhet_orgnr=item.orgnr[:9],
                fnr_hmac=digest,
                fnr_masked=masked,
                employee_name=item.employee_name,
                status=item.status,
                start_date=item.start_date,
                end_date=item.end_date,
                degree_percent=item.degree_percent,
                periods_json=periods_str,
                egenmeldinger_json=egen_str,
                followup_note=item.followup_note,
                sent_at=item.sent_at,
                synced_at=now,
                created_at=now,
            )
            db.add(row)
            created_total += 1
        else:
            if existing.employee_id is None and emp is not None:
                existing.employee_id = emp.id
            if digest is not None:
                existing.fnr_hmac = digest
            if masked != "****** *****":
                existing.fnr_masked = masked
            if item.employee_name is not None:
                existing.employee_name = item.employee_name
            if item.loepenr is not None:
                existing.nav_loepenr = item.loepenr
            existing.status = item.status
            existing.start_date = item.start_date
            existing.end_date = item.end_date
            existing.degree_percent = item.degree_percent
            if periods_str is not None:
                existing.periods_json = periods_str
            if egen_str is not None:
                existing.egenmeldinger_json = egen_str
            if item.followup_note is not None:
                existing.followup_note = item.followup_note
            if item.sent_at is not None:
                existing.sent_at = item.sent_at
            existing.synced_at = now
            updated_total += 1

    await db.flush()
    items = await list_nav_sykmeldinger(db, company)
    return NavSykmeldingSyncResult(
        fetched_count=len(remote_items),
        created_count=created_total,
        updated_count=updated_total,
        matched_employees_count=matched_total,
        items=items,
    )


async def _resolve_employee_for_synced_row(
    db: AsyncSession,
    company: Company,
    *,
    stored_employee_id: int | None,
    stored_fnr_hmac: str | None,
    override_employee_id: int | None,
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
        return matched
    return None


async def import_nav_sykmelding(
    db: AsyncSession,
    company: Company,
    sykmelding_id: int,
    *,
    employee_id: int | None = None,
    user_id: int | None = None,
) -> tuple[NavSykmelding, AbsenceRecord]:
    """Import one synced NAV sykmelding into ``AbsenceRecord`` (strictly company-scoped)."""
    row = await get_nav_sykmelding(db, company, sykmelding_id)
    if row.absence_record_id is not None:
        raise NavInntektsmeldingStateError("sykmeldingen er allerede importert til fraværslisten")

    emp = await _resolve_employee_for_synced_row(
        db,
        company,
        stored_employee_id=row.employee_id,
        stored_fnr_hmac=row.fnr_hmac,
        override_employee_id=employee_id,
    )
    if emp is None:
        raise NavInntektsmeldingStateError(
            "sykmeldingen er ikke koblet til en ansatt i Myntos ennå; legg til den ansatte "
            "under Lønn først eller oppgi employee_id"
        )

    note_parts = [f"Importert fra NAV sykmelding ({row.nav_sykmelding_id})"]
    if row.followup_note:
        note_parts.append(row.followup_note)
    combined_note = " - ".join(note_parts)[:1000]

    absence = await fravaer_service.create_absence(
        db,
        company=company,
        employee_id=emp.id,
        kind=AbsenceKind.SYKEMELDING.value,
        start_date=row.start_date,
        end_date=row.end_date,
        status=AbsenceStatus.SOKT.value,
        degree_percent=row.degree_percent,
        notes=combined_note,
        user_id=user_id,
    )
    row.employee_id = emp.id
    row.absence_record_id = absence.id
    await db.flush()
    updated = await get_nav_sykmelding(db, company, row.id)
    return updated, absence


async def fetch_nav_sykmelding_pdf(
    db: AsyncSession,
    company: Company,
    sykmelding_id: int,
    *,
    settings: Settings | None = None,
) -> tuple[bytes, str]:
    """Fetch NAV's official sykmelding PDF (human-only; contains unmasked fnr)."""
    # Look up strictly within company FIRST so sibling IDs always get 404.
    row = await get_nav_sykmelding(db, company, sykmelding_id)
    cfg = settings or get_settings()
    token, _ = await _acquire_nav_token(
        db,
        company,
        scope=nav_syk.SCOPE,
        resource=systemregister.NAV_SYKEPENGER_SYKMELDING_RESOURCE,
        settings=cfg,
    )
    try:
        pdf_bytes = await nav_syk.fetch_sykmelding_pdf(
            token, sykmelding_id=row.nav_sykmelding_id, settings=cfg
        )
    except NavLpsError as err:
        raise NavInntektsmeldingRemoteError(err.message) from err

    filename = f"sykmelding-{row.id}-{row.start_date.isoformat()}.pdf"
    return pdf_bytes, filename


# --- Draft creation from forespørsel, A-inntekt lookup, live submit & status poll -----


async def create_draft_from_forespoersel(
    db: AsyncSession,
    company: Company,
    forespoersel_id: int,
    *,
    employee_id: int | None = None,
    absence_record_id: int | None = None,
    overridden_monthly_income: Decimal | None = None,
    employer_requests_refund: bool = True,
    refund_amount_monthly: Decimal | None = None,
    contact_name: str | None = None,
    contact_phone: str | None = None,
    aarsak_innsending: str = "Ny",
    user_id: int | None = None,
) -> InntektsmeldingDraft:
    """Create a pre-filled ``InntektsmeldingDraft`` from a synced NAV forespørsel."""
    row = await get_nav_forespoersel(db, company, forespoersel_id)

    if row.draft_id is not None and aarsak_innsending == "Ny":
        existing_draft = await db.scalar(
            select(InntektsmeldingDraft).where(
                InntektsmeldingDraft.id == row.draft_id,
                InntektsmeldingDraft.company_id == company.id,
            )
        )
        if (
            existing_draft is not None
            and existing_draft.status != InntektsmeldingStatus.AVVIST_NAV.value
        ):
            raise NavInntektsmeldingStateError(
                "det finnes allerede et inntektsmeldingsutkast for denne NAV-forespørselen"
            )

    emp = await _resolve_employee_for_synced_row(
        db,
        company,
        stored_employee_id=row.employee_id,
        stored_fnr_hmac=row.fnr_hmac,
        override_employee_id=employee_id,
    )
    if emp is None:
        raise NavInntektsmeldingStateError(
            "forespørselen er ikke koblet til en ansatt i Myntos ennå; legg til den ansatte "
            "under Lønn først eller oppgi employee_id"
        )

    periods = fravaer_service.decode_json_list(row.periods_json)
    first_day = row.first_absence_day
    if first_day is None and periods and periods[0].get("fom"):
        try:
            first_day = date.fromisoformat(str(periods[0]["fom"]))
        except ValueError:
            first_day = None
    if first_day is None:
        raise InvalidAbsenceDataError(
            "forespørselen mangler første fraværsdag; opprett utkastet manuelt med startdato"
        )

    agp_start: date | None = None
    agp_end: date | None = None
    if row.api_family == NavApiFamily.SYKEPENGER.value and periods:
        try:
            agp_start = date.fromisoformat(str(periods[0]["fom"]))
            agp_end = date.fromisoformat(str(periods[0]["tom"]))
        except (KeyError, ValueError):
            agp_start = None
            agp_end = None

    draft = await fravaer_service.create_inntektsmelding_draft(
        db,
        company=company,
        employee_id=emp.id,
        ytelse=row.ytelse,
        first_absence_day=first_day,
        absence_record_id=absence_record_id,
        employer_period_start=agp_start,
        employer_period_end=agp_end,
        overridden_monthly_income=overridden_monthly_income,
        employer_requests_refund=employer_requests_refund,
        refund_amount_monthly=refund_amount_monthly,
        nav_forespoersel_id=row.nav_forespoersel_id,
        nav_ytelse_api=row.api_family,
        contact_name=(contact_name or company.name)[:120],
        contact_phone=contact_phone,
        aarsak_innsending=aarsak_innsending,
        user_id=user_id,
    )
    row.employee_id = emp.id
    row.draft_id = draft.id
    await db.flush()
    return draft


async def fetch_nav_ainntekt_for_draft(
    db: AsyncSession,
    company: Company,
    draft_id: int,
    *,
    settings: Settings | None = None,
) -> NavAinntektComparison:
    """Fetch NAV's 3-month A-inntekt basis for a draft linked to a NAV forespørsel."""
    # Look up strictly within company FIRST so sibling IDs always return 404.
    draft = await fravaer_service.get_inntektsmelding_draft(db, company, draft_id)
    if not draft.nav_forespoersel_id:
        raise NavInntektsmeldingStateError(
            "utkastet må være koblet til en NAV-forespørsel (nav_forespoersel_id) for å hente "
            "A-inntekt fra NAV"
        )

    cfg = settings or get_settings()
    api_family = draft.nav_ytelse_api or fravaer_service.ytelse_to_nav_api_family(draft.ytelse)
    scope, resource = _API_TO_IM_SCOPE_RESOURCE[api_family]
    token, _ = await _acquire_nav_token(db, company, scope=scope, resource=resource, settings=cfg)

    try:
        ainntekt: NavAinntektResponse
        if api_family == NavApiFamily.SYKEPENGER.value:
            ainntekt = await nav_syk.fetch_inntekt(
                token,
                nav_referanse_id=draft.nav_forespoersel_id,
                inntektsdato=draft.first_absence_day,
                settings=cfg,
            )
        elif api_family == NavApiFamily.FORELDREPENGER.value:
            ainntekt = await nav_fp.fetch_inntekt(
                token,
                forespoersel_id=draft.nav_forespoersel_id,
                settings=cfg,
            )
        else:
            ainntekt = await nav_sif.fetch_inntekt(
                token,
                forespoersel_id=draft.nav_forespoersel_id,
                settings=cfg,
            )
    except NavLpsError as err:
        raise NavInntektsmeldingRemoteError(err.message) from err

    avg = quantize_money(ainntekt.gjennomsnitt_av_maaneder)
    draft.nav_ainntekt_avg = avg
    await db.flush()

    effective = (
        draft.overridden_monthly_income
        if draft.overridden_monthly_income is not None
        else draft.calculated_monthly_income
    )
    diff = quantize_money(effective - avg)
    return NavAinntektComparison(
        draft_id=draft.id,
        api_family=api_family,
        nav_forespoersel_id=draft.nav_forespoersel_id,
        inntektsdato=draft.first_absence_day,
        inntekt_per_maaned=ainntekt.inntekt_per_maaned,
        gjennomsnitt_av_maaneder=avg,
        myntos_calculated_monthly_income=draft.calculated_monthly_income,
        effective_monthly_income=effective,
        difference=diff,
    )


def _effective_naturalytelser(draft: InntektsmeldingDraft) -> list[dict[str, Any]]:
    stored = fravaer_service.decode_json_list(draft.naturalytelser_json)
    if stored:
        return stored
    if draft.naturalytelser_dropped_monthly > ZERO:
        return [
            {
                "naturalytelse": "ANNET",
                "beloepPerMaaned": draft.naturalytelser_dropped_monthly,
                "verdiBeloep": draft.naturalytelser_dropped_monthly,
                "sluttdato": draft.first_absence_day.isoformat(),
                "bortfallerFra": draft.first_absence_day.isoformat(),
            }
        ]
    return []


async def submit_inntektsmelding_to_nav(
    db: AsyncSession,
    company: Company,
    draft_id: int,
    *,
    contact_name: str | None = None,
    contact_phone: str | None = None,
    aarsak_innsending: str | None = None,
    endring_aarsaker: list[dict[str, Any]] | None = None,
    naturalytelser: list[dict[str, Any]] | None = None,
    refusjon_endringer: list[dict[str, Any]] | None = None,
    omsorgspenger_info: dict[str, Any] | None = None,
    user_id: int | None = None,
    settings: Settings | None = None,
) -> InntektsmeldingDraft:
    """Submit an ``InntektsmeldingDraft`` directly to NAV via Maskinporten systembruker."""
    # Look up strictly within company FIRST so sibling IDs always return 404.
    draft = await fravaer_service.get_inntektsmelding_draft(db, company, draft_id)
    cfg = settings or get_settings()

    resolved_aarsak = aarsak_innsending or draft.aarsak_innsending or "Ny"
    if resolved_aarsak not in ("Ny", "Endring"):
        raise InvalidAbsenceDataError("aarsak_innsending må være «Ny» eller «Endring»")

    if (
        draft.status
        in (InntektsmeldingStatus.SENDT_NAV.value, InntektsmeldingStatus.GODKJENT_NAV.value)
        and resolved_aarsak != "Endring"
    ):
        raise NavInntektsmeldingStateError(
            "inntektsmeldingen er allerede sendt til NAV; oppgi aarsak_innsending='Endring' "
            "for å sende en endringsmelding"
        )

    api_family = draft.nav_ytelse_api or fravaer_service.ytelse_to_nav_api_family(draft.ytelse)
    is_omsorg_self_initiated = (
        api_family == NavApiFamily.SIF.value
        and draft.ytelse == InntektsmeldingYtelse.OMSORGSPENGER.value
        and not draft.nav_forespoersel_id
    )
    if is_omsorg_self_initiated:
        if not omsorgspenger_info:
            raise InvalidAbsenceDataError(
                "refusjonskrav for omsorgspenger uten NAV-forespørsel krever omsorgspenger_info"
            )
    elif not draft.nav_forespoersel_id:
        raise NavInntektsmeldingStateError(
            "utkastet mangler kobling til en NAV-forespørsel (nav_forespoersel_id); "
            "hent forespørsler fra NAV først"
        )

    resolved_contact_name = (contact_name or draft.contact_name or company.name).strip()[:120]
    resolved_contact_phone = (contact_phone or draft.contact_phone or "").strip()[:32]
    if not resolved_contact_phone:
        raise InvalidAbsenceDataError(
            "oppgi telefonnummer for kontaktperson (contact_phone) før innsending til NAV"
        )

    effective_income = (
        draft.overridden_monthly_income
        if draft.overridden_monthly_income is not None
        else draft.calculated_monthly_income
    )
    if effective_income <= ZERO:
        raise InvalidAbsenceDataError(
            "månedsinntekt må være større enn 0 kr før innsending til NAV"
        )

    # Persist submission metadata updates on the draft before calling NAV.
    draft.contact_name = resolved_contact_name
    draft.contact_phone = resolved_contact_phone
    draft.aarsak_innsending = resolved_aarsak
    draft.nav_ytelse_api = api_family
    if endring_aarsaker is not None:
        draft.endring_aarsaker_json = fravaer_service.encode_json_list(endring_aarsaker)
    if naturalytelser is not None:
        draft.naturalytelser_json = fravaer_service.encode_json_list(naturalytelser)
    if refusjon_endringer is not None:
        draft.refusjon_endringer_json = fravaer_service.encode_json_list(refusjon_endringer)

    plain_fnr = pii.open_fnr(draft.employee.fnr_encrypted, settings=cfg)

    scope, resource = _API_TO_IM_SCOPE_RESOURCE[api_family]
    token, hovedenhet = await _acquire_nav_token(
        db, company, scope=scope, resource=resource, settings=cfg
    )
    _, underenhet = await _underenhet_orgnr(db, company, hovedenhet)

    endring_list = fravaer_service.decode_json_list(draft.endring_aarsaker_json)
    nat_list = _effective_naturalytelser(draft)
    ref_changes = fravaer_service.decode_json_list(draft.refusjon_endringer_json)
    refund_amt = draft.refund_amount_monthly if draft.employer_requests_refund else None

    now = utc_now()
    nav_innsending_id: str
    nav_status: str
    nav_err_code: str | None = None
    nav_err_msg: str | None = None

    try:
        if api_family == NavApiFamily.SYKEPENGER.value:
            payload = nav_syk.build_inntektsmelding_payload(
                nav_referanse_id=draft.nav_forespoersel_id,
                sykmeldt_fnr=plain_fnr,
                aarsak_innsending=resolved_aarsak,
                arbeidsgiver_tlf=resolved_contact_phone,
                kontaktinformasjon=resolved_contact_name,
                employer_period_start=draft.employer_period_start,
                employer_period_end=draft.employer_period_end,
                monthly_income=effective_income,
                inntektsdato=draft.first_absence_day,
                endring_aarsaker=endring_list,
                employer_requests_refund=draft.employer_requests_refund,
                refund_amount_monthly=refund_amt,
                refusjon_endringer=ref_changes,
                naturalytelser=nat_list,
            )
            syk_res = await nav_syk.submit_inntektsmelding(token, payload=payload, settings=cfg)
            nav_innsending_id = syk_res.innsending_id
            nav_status = syk_res.status
        elif api_family == NavApiFamily.FORELDREPENGER.value:
            fp_ref = draft.nav_forespoersel_id
            if fp_ref is None:
                raise NavInntektsmeldingStateError(
                    "utkastet mangler kobling til en NAV-forespørsel (nav_forespoersel_id); "
                    "hent forespørsler fra NAV først"
                )
            payload = nav_fp.build_inntektsmelding_payload(
                forespoersel_id=fp_ref,
                soeker_fnr=plain_fnr,
                startdato=draft.first_absence_day,
                ytelse=draft.ytelse,
                monthly_income=effective_income,
                contact_name=resolved_contact_name,
                contact_phone=resolved_contact_phone,
                endring_aarsaker=endring_list,
                employer_requests_refund=draft.employer_requests_refund,
                refund_amount_monthly=refund_amt,
                refusjon_endringer=ref_changes,
                naturalytelser=nat_list,
            )
            fp_res = await nav_fp.submit_inntektsmelding(token, payload=payload, settings=cfg)
            nav_innsending_id = fp_res.inntektsmelding_id
            nav_status = fp_res.status
            nav_err_code = fp_res.feilkode
            nav_err_msg = fp_res.feilmelding
        elif is_omsorg_self_initiated and omsorgspenger_info is not None:
            omsorg_refund = (
                draft.refund_amount_monthly
                if draft.employer_requests_refund and draft.refund_amount_monthly > ZERO
                else effective_income
            )
            payload = nav_sif.build_omsorgspenger_refusjon_payload(
                soeker_fnr=plain_fnr,
                orgnr=underenhet,
                startdato=draft.first_absence_day,
                refund_amount_monthly=omsorg_refund,
                contact_name=resolved_contact_name,
                contact_phone=resolved_contact_phone,
                har_utbetalt_pliktige_dager=bool(
                    omsorgspenger_info.get("har_utbetalt_pliktige_dager", True)
                ),
                fravaer_hele_dagen_perioder=list(
                    omsorgspenger_info.get("fravaer_hele_dagen_perioder") or []
                ),
                fravaer_deler_av_dager=list(omsorgspenger_info.get("fravaer_deler_av_dager") or []),
                trukket_perioder=list(omsorgspenger_info.get("trukket_perioder") or []),
                endring_aarsaker=endring_list,
            )
            sif_res = await nav_sif.submit_omsorgspenger_refusjon(
                token, payload=payload, settings=cfg
            )
            nav_innsending_id = sif_res.inntektsmelding_id
            nav_status = sif_res.status
            nav_err_code = sif_res.feilkode
            nav_err_msg = sif_res.feilmelding
        else:
            sif_ref = draft.nav_forespoersel_id
            if sif_ref is None:
                raise NavInntektsmeldingStateError(
                    "utkastet mangler kobling til en NAV-forespørsel (nav_forespoersel_id); "
                    "hent forespørsler fra NAV først"
                )
            payload = nav_sif.build_inntektsmelding_payload(
                forespoersel_id=sif_ref,
                soeker_fnr=plain_fnr,
                startdato=draft.first_absence_day,
                ytelse=draft.ytelse,
                monthly_income=effective_income,
                contact_name=resolved_contact_name,
                contact_phone=resolved_contact_phone,
                endring_aarsaker=endring_list,
                employer_requests_refund=draft.employer_requests_refund,
                refund_amount_monthly=refund_amt,
                refusjon_endringer=ref_changes,
                naturalytelser=nat_list,
            )
            sif_res = await nav_sif.submit_inntektsmelding(token, payload=payload, settings=cfg)
            nav_innsending_id = sif_res.inntektsmelding_id
            nav_status = sif_res.status
            nav_err_code = sif_res.feilkode
            nav_err_msg = sif_res.feilmelding
    except NavDuplicateError as err:
        raise NavInntektsmeldingStateError(
            "NAV avviste inntektsmeldingen fordi den allerede er sendt inn (duplikat)."
        ) from err
    except NavValidationError as err:
        # Persist the validation rejection before raising so the user sees NAV's error code.
        draft.status = InntektsmeldingStatus.AVVIST_NAV.value
        draft.nav_status = "AVVIST"
        draft.nav_error_code = err.code
        draft.nav_error_message = err.message
        draft.nav_status_checked_at = now
        await db.commit()
        raise NavInntektsmeldingRemoteError(err.message) from err
    except NavAuthError as err:
        raise NavInntektsmeldingRemoteError(err.message) from err
    except NavLpsError as err:
        raise NavInntektsmeldingRemoteError(err.message) from err

    draft.nav_innsending_id = nav_innsending_id
    draft.nav_status = nav_status
    draft.status = _map_nav_status_to_draft_status(nav_status)
    draft.nav_error_code = nav_err_code
    draft.nav_error_message = nav_err_msg
    draft.submitted_to_nav_at = now
    draft.submitted_by_user_id = user_id
    draft.nav_status_checked_at = now

    # Mark matching synced NavForespoersel as answered when submission was accepted/received.
    if draft.nav_forespoersel_id:
        foresp = await db.scalar(
            select(NavForespoersel).where(
                NavForespoersel.company_id == company.id,
                NavForespoersel.api_family == api_family,
                NavForespoersel.nav_forespoersel_id == draft.nav_forespoersel_id,
            )
        )
        if foresp is not None:
            foresp.draft_id = draft.id
            foresp.nav_inntektsmelding_id = nav_innsending_id
            if draft.status != InntektsmeldingStatus.AVVIST_NAV.value:
                foresp.status = (
                    "BESVART" if api_family == NavApiFamily.SYKEPENGER.value else "FERDIG"
                )
            foresp.synced_at = now

    await db.flush()
    return await fravaer_service.get_inntektsmelding_draft(db, company, draft.id)


async def refresh_nav_inntektsmelding_status(
    db: AsyncSession,
    company: Company,
    draft_id: int,
    *,
    settings: Settings | None = None,
) -> InntektsmeldingDraft:
    """Poll NAV for the latest validation/processing status of a submitted draft."""
    # Look up strictly within company FIRST so sibling IDs always return 404.
    draft = await fravaer_service.get_inntektsmelding_draft(db, company, draft_id)
    if not draft.nav_innsending_id:
        raise NavInntektsmeldingStateError(
            "utkastet er ikke sendt til NAV ennå (mangler nav_innsending_id)"
        )

    cfg = settings or get_settings()
    api_family = draft.nav_ytelse_api or fravaer_service.ytelse_to_nav_api_family(draft.ytelse)
    scope, resource = _API_TO_IM_SCOPE_RESOURCE[api_family]
    token, _ = await _acquire_nav_token(db, company, scope=scope, resource=resource, settings=cfg)

    try:
        if api_family == NavApiFamily.SYKEPENGER.value:
            syk_st = await nav_syk.get_inntektsmelding(
                token, innsending_id=draft.nav_innsending_id, settings=cfg
            )
            raw_status = syk_st.status
            err_code = syk_st.feilkode
            err_msg = syk_st.feilmelding
        elif api_family == NavApiFamily.FORELDREPENGER.value:
            fp_st = await nav_fp.get_inntektsmelding(
                token, inntektsmelding_id=draft.nav_innsending_id, settings=cfg
            )
            raw_status = fp_st.status
            err_code = fp_st.feilkode
            err_msg = fp_st.feilmelding
        else:
            sif_st = await nav_sif.get_inntektsmelding(
                token, inntektsmelding_id=draft.nav_innsending_id, settings=cfg
            )
            raw_status = sif_st.status
            err_code = sif_st.feilkode
            err_msg = sif_st.feilmelding
    except NavLpsError as err:
        raise NavInntektsmeldingRemoteError(err.message) from err

    draft.nav_status = raw_status
    draft.status = _map_nav_status_to_draft_status(raw_status)
    draft.nav_error_code = err_code
    draft.nav_error_message = err_msg
    draft.nav_status_checked_at = utc_now()
    await db.flush()
    return await fravaer_service.get_inntektsmelding_draft(db, company, draft.id)
