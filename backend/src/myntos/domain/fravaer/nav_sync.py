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
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.auth.maskinporten import MaskinportenError, get_token_provider
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.fravaer._nav_inntektsmelding import (
    _effective_naturalytelser as _effective_naturalytelser,
)
from myntos.domain.fravaer._nav_inntektsmelding import (
    create_draft_from_forespoersel as create_draft_from_forespoersel,
)
from myntos.domain.fravaer._nav_inntektsmelding import (
    fetch_nav_ainntekt_for_draft as fetch_nav_ainntekt_for_draft,
)
from myntos.domain.fravaer._nav_inntektsmelding import (
    refresh_nav_inntektsmelding_status as refresh_nav_inntektsmelding_status,
)
from myntos.domain.fravaer._nav_inntektsmelding import (
    submit_inntektsmelding_to_nav as submit_inntektsmelding_to_nav,
)
from myntos.domain.fravaer._nav_sync_helpers import (
    _API_TO_IM_SCOPE_RESOURCE,
    _OPEN_FORESPOERSEL_STATUSES,
    _RESOURCE_LABELS_NB,
    _VALID_API_FAMILIES,
    ALL_NAV_RESOURCES,
    NavAinntektComparison,
    NavForespoerselSyncResult,
    NavLpsStatusView,
    NavSykmeldingSyncResult,
    _employee_hmac_map,
    _map_nav_status_to_draft_status,
    _match_fnr_safely,
    _resolve_employee_for_synced_row,
    _underenhet_orgnr,
    is_nav_lps_configured,
)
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
from myntos.domain.lonn.models import PayrollSettings
from myntos.integrations.altinn import systemregister
from myntos.integrations.nav import foreldrepenger as nav_fp
from myntos.integrations.nav import sif as nav_sif
from myntos.integrations.nav import sykepenger as nav_syk
from myntos.integrations.nav.errors import NavLpsError

logger = logging.getLogger(__name__)

__all__ = [
    "ALL_NAV_RESOURCES",
    "_OPEN_FORESPOERSEL_STATUSES",
    "NavAinntektComparison",
    "NavForespoerselSyncResult",
    "NavLpsStatusView",
    "NavSykmeldingSyncResult",
    "_effective_naturalytelser",
    "_employee_hmac_map",
    "_map_nav_status_to_draft_status",
    "_match_fnr_safely",
    "_resolve_employee_for_synced_row",
    "create_draft_from_forespoersel",
    "fetch_nav_ainntekt_for_draft",
    "is_nav_lps_configured",
    "refresh_nav_inntektsmelding_status",
    "submit_inntektsmelding_to_nav",
]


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

            # Reconcile any uncertain/duplicate linked draft that missed NAV's
            # innsendingId due to a lost reply or 409 conflict.
            target_draft_id = (
                existing.draft_id if existing is not None else None
            ) or linked_draft_id
            if target_draft_id is not None and item["nav_im_id"]:
                linked_draft = await db.scalar(
                    select(InntektsmeldingDraft).where(
                        InntektsmeldingDraft.id == target_draft_id,
                        InntektsmeldingDraft.company_id == company.id,
                    )
                )
                if linked_draft is not None and linked_draft.nav_innsending_id is None:
                    linked_draft.nav_innsending_id = item["nav_im_id"]
                    if linked_draft.nav_status in ("SENDER", "USIKKER", "DUPLIKAT"):
                        linked_draft.status = InntektsmeldingStatus.SENDT_NAV.value
                        linked_draft.nav_status = "MOTTATT"
                        linked_draft.nav_error_code = None
                        linked_draft.nav_error_message = None
                        linked_draft.nav_status_checked_at = now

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
