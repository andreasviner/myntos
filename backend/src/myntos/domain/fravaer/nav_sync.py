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
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.maskinporten import MaskinportenError, get_token_provider
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.db.session import release_db_before_io
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.fravaer import service as fravaer_service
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
from myntos.domain.fravaer._nav_post_io import (
    NavPostIoCaller as NavPostIoCaller,
)
from myntos.domain.fravaer._nav_post_io import (
    verify_nav_post_io_access,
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
    _apply_forespoersel_update,
    _apply_sykmelding_update,
    _employee_hmac_map,
    _match_fnr_safely,
    _resolve_employee_for_synced_row,
    _underenhet_orgnr,
    get_nav_forespoersel,
    get_nav_sykmelding,
    import_nav_sykmelding,
    is_nav_lps_configured,
    list_nav_forespoersler,
    list_nav_sykmeldinger,
)
from myntos.domain.fravaer.errors import (
    InvalidAbsenceDataError,
    NavInntektsmeldingNotAvailableError,
    NavInntektsmeldingRemoteError,
)
from myntos.domain.fravaer.models import (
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
    "NavPostIoCaller",
    "NavSykmeldingSyncResult",
    "_employee_hmac_map",
    "_match_fnr_safely",
    "_resolve_employee_for_synced_row",
    "create_draft_from_forespoersel",
    "fetch_nav_ainntekt_for_draft",
    "get_nav_forespoersel",
    "get_nav_sykmelding",
    "import_nav_sykmelding",
    "is_nav_lps_configured",
    "list_nav_forespoersler",
    "list_nav_sykmeldinger",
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
    external_ref = sysuser.external_ref
    await release_db_before_io(db)

    try:
        token = await get_token_provider().get_access_token(
            [scope],
            systemuser_org=hovedenhet_orgnr,
            external_ref=external_ref,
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


# --- Live NAV sync: forespørsler & sykmeldinger ---------------------------------------


async def sync_nav_forespoersler(
    db: AsyncSession,
    company: Company,
    *,
    api_families: list[str] | None = None,
    fom: date | None = None,
    tom: date | None = None,
    settings: Settings | None = None,
    caller_access: NavPostIoCaller | None = None,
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

    hovedenhet = require_company_orgnr(company, feature="NAV Inntektsmelding og sykmelding")
    _, underenhet = await _underenhet_orgnr(db, company, hovedenhet)
    max_lope_by_family: dict[str, int] = {}
    if fom is None and tom is None:
        max_rows = (
            await db.execute(
                select(NavForespoersel.api_family, func.max(NavForespoersel.nav_loepenr))
                .where(
                    NavForespoersel.company_id == company.id,
                    NavForespoersel.api_family.in_(target_families),
                )
                .group_by(NavForespoersel.api_family)
            )
        ).all()
        for fam_key, max_val in max_rows:
            if max_val is not None:
                max_lope_by_family[str(fam_key)] = int(max_val)

    # Phase 1 (HTTP-only): acquire token + fetch all families' payloads strictly
    # after release_db_before_io and BEFORE any DB writes/upserts.
    fetched_by_family: list[tuple[str, list[dict[str, Any]]]] = []
    for family in target_families:
        scope, resource = _API_TO_IM_SCOPE_RESOURCE[family]
        token, _ = await _acquire_nav_token(
            db, company, scope=scope, resource=resource, settings=cfg
        )
        fra_loepenr: int | None = (
            max_lope_by_family[family] + 1 if family in max_lope_by_family else None
        )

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
        fetched_by_family.append((family, normalized_rows))

    # Phase 2 (DB-only): re-verify open company & live caller access in
    # canonical User -> Company lock order, then pre-lock target drafts and
    # existing forespørsler (InntektsmeldingDraft.id ASC -> NavForespoersel.id ASC).
    company = await verify_nav_post_io_access(
        db,
        company_id=company.id,
        feature="Henting av forespørsler fra NAV",
        expected_orgnr=hovedenhet,
        caller_access=caller_access,
    )
    emp_by_hmac = await _employee_hmac_map(db, company)
    now = utc_now()
    sorted_items: list[tuple[str, dict[str, Any]]] = sorted(
        ((family, item) for family, rows_in_fam in fetched_by_family for item in rows_in_fam),
        key=lambda pair: (pair[0], str(pair[1]["ref_id"])),
    )
    fetched_total = len(sorted_items)
    created_total = 0
    updated_total = 0
    matched_total = 0

    reconcile_refs = {str(item["ref_id"]) for _, item in sorted_items if item["nav_im_id"]}
    locked_drafts_by_id: dict[int, InntektsmeldingDraft] = {}
    if reconcile_refs:
        candidate_draft_ids = set(
            await db.scalars(
                select(InntektsmeldingDraft.id).where(
                    InntektsmeldingDraft.company_id == company.id,
                    InntektsmeldingDraft.nav_forespoersel_id.in_(reconcile_refs),
                )
            )
        )
        candidate_draft_ids.update(
            did
            for did in await db.scalars(
                select(NavForespoersel.draft_id).where(
                    NavForespoersel.company_id == company.id,
                    NavForespoersel.nav_forespoersel_id.in_(reconcile_refs),
                    NavForespoersel.draft_id.is_not(None),
                )
            )
            if did is not None
        )
        if candidate_draft_ids:
            for d_row in await db.scalars(
                select(InntektsmeldingDraft)
                .where(
                    InntektsmeldingDraft.company_id == company.id,
                    InntektsmeldingDraft.id.in_(sorted(candidate_draft_ids)),
                )
                .order_by(InntektsmeldingDraft.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            ):
                locked_drafts_by_id[d_row.id] = d_row

    existing_by_key: dict[tuple[str, str], NavForespoersel] = {}
    if sorted_items:
        all_refs = sorted({str(item["ref_id"]) for _, item in sorted_items})
        all_families = sorted({family for family, _ in sorted_items})
        for f_row in await db.scalars(
            select(NavForespoersel)
            .where(
                NavForespoersel.company_id == company.id,
                NavForespoersel.api_family.in_(all_families),
                NavForespoersel.nav_forespoersel_id.in_(all_refs),
            )
            .order_by(NavForespoersel.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ):
            existing_by_key[(f_row.api_family, f_row.nav_forespoersel_id)] = f_row

    missed_reconciliations: dict[int, tuple[str, str | None]] = {}

    def _reconcile_draft_im_id(
        draft: InntektsmeldingDraft,
        *,
        nav_im_id: str,
        prior_im_id: str | None,
    ) -> None:
        # Only backfill submitted uncertain/duplicate drafts, and never stamp an
        # amendment ("Endring") with the forespørsel's prior accepted UUID.
        if (
            draft.nav_innsending_id is not None
            or draft.status != InntektsmeldingStatus.SENDT_NAV.value
            or draft.nav_status not in ("SENDER", "USIKKER", "DUPLIKAT")
            or (
                draft.aarsak_innsending == "Endring"
                and prior_im_id is not None
                and nav_im_id.lower() == prior_im_id.lower()
            )
        ):
            return
        draft.nav_innsending_id = nav_im_id
        draft.nav_status = "MOTTATT"
        draft.nav_error_code = None
        draft.nav_error_message = None
        draft.nav_status_checked_at = now

    for family, item in sorted_items:
        emp, digest, masked = _match_fnr_safely(company.id, item["fnr"], emp_by_hmac, settings=cfg)
        if emp is not None:
            matched_total += 1
        emp_id = emp.id if emp is not None else None
        ref_id = str(item["ref_id"])

        existing = existing_by_key.get((family, ref_id))
        prior_im_id: str | None = existing.nav_inntektsmelding_id if existing is not None else None
        periods_str = fravaer_service.encode_json_list(item["periods"]) if item["periods"] else None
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
                InntektsmeldingDraft.nav_forespoersel_id == ref_id,
            )
            .order_by(InntektsmeldingDraft.id.desc())
            .limit(1)
        )

        if existing is None:
            row = NavForespoersel(
                company_id=company.id,
                employee_id=emp_id,
                api_family=family,
                nav_forespoersel_id=ref_id,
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
            try:
                async with db.begin_nested():
                    db.add(row)
                    await db.flush()
                existing_by_key[(family, ref_id)] = row
                created_total += 1
            except IntegrityError:
                existing = await db.scalar(
                    select(NavForespoersel)
                    .where(
                        NavForespoersel.company_id == company.id,
                        NavForespoersel.api_family == family,
                        NavForespoersel.nav_forespoersel_id == ref_id,
                    )
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if existing is None:  # pragma: no cover - defensive
                    raise
                prior_im_id = existing.nav_inntektsmelding_id
                existing_by_key[(family, ref_id)] = existing
                _apply_forespoersel_update(
                    existing,
                    item,
                    emp_id=emp_id,
                    digest=digest,
                    masked=masked,
                    periods_str=periods_str,
                    egen_str=egen_str,
                    linked_draft_id=linked_draft_id,
                    now=now,
                )
                updated_total += 1
        else:
            _apply_forespoersel_update(
                existing,
                item,
                emp_id=emp_id,
                digest=digest,
                masked=masked,
                periods_str=periods_str,
                egen_str=egen_str,
                linked_draft_id=linked_draft_id,
                now=now,
            )
            updated_total += 1

        # Reconcile any uncertain/duplicate linked draft that missed NAV's
        # innsendingId due to a lost reply or 409 conflict. Never lock a newly
        # discovered draft while holding NavForespoersel FOR UPDATE (would
        # invert InntektsmeldingDraft -> NavForespoersel); defer to Phase 2b.
        target_draft_id = (existing.draft_id if existing is not None else None) or linked_draft_id
        if target_draft_id is not None and item["nav_im_id"]:
            nav_im_id = str(item["nav_im_id"])
            linked_draft = locked_drafts_by_id.get(target_draft_id)
            if linked_draft is None:
                missed_reconciliations[target_draft_id] = (nav_im_id, prior_im_id)
            else:
                _reconcile_draft_im_id(linked_draft, nav_im_id=nav_im_id, prior_im_id=prior_im_id)

    await db.flush()

    # Phase 2b: commit Phase 2a to release NavForespoersel locks before locking
    # any concurrently created drafts in ascending id order.
    if missed_reconciliations and not db.in_nested_transaction():
        await db.commit()
        for missed_draft in await db.scalars(
            select(InntektsmeldingDraft)
            .where(
                InntektsmeldingDraft.company_id == company.id,
                InntektsmeldingDraft.id.in_(sorted(missed_reconciliations)),
            )
            .order_by(InntektsmeldingDraft.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ):
            nav_im_id, missed_prior_im_id = missed_reconciliations[missed_draft.id]
            _reconcile_draft_im_id(
                missed_draft, nav_im_id=nav_im_id, prior_im_id=missed_prior_im_id
            )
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
    caller_access: NavPostIoCaller | None = None,
) -> NavSykmeldingSyncResult:
    """Fetch and upsert digital sick notes (sykmeldinger) from NAV Sykepenger LPS API."""
    cfg = settings or get_settings()
    if fom is not None and tom is not None and tom < fom:
        raise InvalidAbsenceDataError("til-dato kan ikke være før fra-dato")

    hovedenhet = require_company_orgnr(company, feature="NAV Inntektsmelding og sykmelding")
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

    token, _ = await _acquire_nav_token(
        db,
        company,
        scope=nav_syk.SCOPE,
        resource=systemregister.NAV_SYKEPENGER_SYKMELDING_RESOURCE,
        settings=cfg,
    )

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

    company = await verify_nav_post_io_access(
        db,
        company_id=company.id,
        feature="Henting av sykmeldinger fra NAV",
        expected_orgnr=hovedenhet,
        caller_access=caller_access,
    )
    emp_by_hmac = await _employee_hmac_map(db, company)
    now = utc_now()
    created_total = 0
    updated_total = 0
    matched_total = 0

    sorted_remote = sorted(remote_items, key=lambda it: it.sykmelding_id)
    existing_syk_by_id: dict[str, NavSykmelding] = {}
    if sorted_remote:
        syk_ids = sorted({it.sykmelding_id for it in sorted_remote})
        for s_row in await db.scalars(
            select(NavSykmelding)
            .where(
                NavSykmelding.company_id == company.id,
                NavSykmelding.nav_sykmelding_id.in_(syk_ids),
            )
            .order_by(NavSykmelding.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ):
            existing_syk_by_id[s_row.nav_sykmelding_id] = s_row

    for item in sorted_remote:
        emp, digest, masked = _match_fnr_safely(company.id, item.fnr, emp_by_hmac, settings=cfg)
        if emp is not None:
            matched_total += 1
        emp_id = emp.id if emp is not None else None

        existing = existing_syk_by_id.get(item.sykmelding_id)
        periods_str = fravaer_service.encode_json_list(list(item.periods)) if item.periods else None
        egen_str = (
            fravaer_service.encode_json_list(list(item.egenmeldinger))
            if item.egenmeldinger
            else None
        )

        if existing is None:
            row = NavSykmelding(
                company_id=company.id,
                employee_id=emp_id,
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
            try:
                async with db.begin_nested():
                    db.add(row)
                    await db.flush()
                existing_syk_by_id[item.sykmelding_id] = row
                created_total += 1
            except IntegrityError:
                existing = await db.scalar(
                    select(NavSykmelding)
                    .where(
                        NavSykmelding.company_id == company.id,
                        NavSykmelding.nav_sykmelding_id == item.sykmelding_id,
                    )
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if existing is None:  # pragma: no cover - defensive
                    raise
                existing_syk_by_id[item.sykmelding_id] = existing
                _apply_sykmelding_update(
                    existing,
                    item,
                    emp_id=emp_id,
                    digest=digest,
                    masked=masked,
                    periods_str=periods_str,
                    egen_str=egen_str,
                    now=now,
                )
                updated_total += 1
        else:
            _apply_sykmelding_update(
                existing,
                item,
                emp_id=emp_id,
                digest=digest,
                masked=masked,
                periods_str=periods_str,
                egen_str=egen_str,
                now=now,
            )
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


async def fetch_nav_sykmelding_pdf(
    db: AsyncSession,
    company: Company,
    sykmelding_id: int,
    *,
    settings: Settings | None = None,
    caller_access: NavPostIoCaller | None = None,
) -> tuple[bytes, str]:
    """Fetch NAV's official sykmelding PDF (human-only; contains unmasked fnr)."""
    # Look up strictly within company FIRST so sibling IDs always get 404.
    row = await get_nav_sykmelding(db, company, sykmelding_id)
    nav_sykmelding_id = row.nav_sykmelding_id
    filename = f"sykmelding-{row.id}-{row.start_date.isoformat()}.pdf"
    cfg = settings or get_settings()
    token, hovedenhet = await _acquire_nav_token(
        db,
        company,
        scope=nav_syk.SCOPE,
        resource=systemregister.NAV_SYKEPENGER_SYKMELDING_RESOURCE,
        settings=cfg,
    )
    try:
        pdf_bytes = await nav_syk.fetch_sykmelding_pdf(
            token, sykmelding_id=nav_sykmelding_id, settings=cfg
        )
    except NavLpsError as err:
        raise NavInntektsmeldingRemoteError(err.message) from err

    # Re-verify open company, live caller session/membership, and row existence
    # post-I/O BEFORE returning an unmasked-FNR medical sykmelding PDF.
    fresh_company = await verify_nav_post_io_access(
        db,
        company_id=company.id,
        feature="Henting av sykmelding fra NAV",
        expected_orgnr=hovedenhet,
        caller_access=caller_access,
    )
    await get_nav_sykmelding(db, fresh_company, sykmelding_id)
    return pdf_bytes, filename
