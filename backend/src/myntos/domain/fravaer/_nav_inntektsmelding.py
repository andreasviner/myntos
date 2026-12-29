"""Live NAV LPS Inntektsmelding draft creation, A-inntekt lookup, submission, and recovery.

Extracted from :mod:`myntos.domain.fravaer.nav_sync` to keep both modules
focused and well under the domain file-size cap. All public functions are
re-exported by :mod:`myntos.domain.fravaer.nav_sync` so callers and tests keep
working unchanged.

Crash & timeout safety:
- :func:`submit_inntektsmelding_to_nav` locks the draft row (``FOR UPDATE``)
  and commits an in-progress ``status='sendt_nav'`` / ``nav_status='SENDER'``
  state **before** calling NAV (mirroring ``amelding.service.submit`` and
  satisfying the DB CHECK constraint on ``inntektsmelding_draft.status``).
- On a network timeout, HTTP 5xx, or lost reply, the draft stays durably in
  ``status='sendt_nav'`` with ``nav_status='USIKKER'`` instead of looking
  unsent, blocking accidental duplicate submissions.
- On NAV HTTP 409 (duplicate), any available NAV ``innsendingId`` is recovered
  (from the error text, local ``NavForespoersel``, or a live forespørsel
  lookup) and committed alongside ``status='sendt_nav'`` before raising 409.
- :func:`refresh_nav_inntektsmelding_status` reconciles uncertain/duplicate
  drafts lacking ``nav_innsending_id`` by checking NAV's forespørsler,
  backfilling the NAV ID when accepted or resetting to ``klar`` only when NAV
  confirms the forespørsel is still open without any received submission.
"""

from __future__ import annotations

import logging
import sys
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import as_utc, utc_now
from myntos.core.config import Settings, get_settings
from myntos.db.session import release_db_before_io, run_uninterruptible
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.fravaer._nav_post_io import NavPostIoCaller, verify_nav_post_io_access
from myntos.domain.fravaer._nav_sync_helpers import (
    _API_TO_IM_SCOPE_RESOURCE,
    _OPEN_FORESPOERSEL_STATUSES,
    NavAinntektComparison,
    _build_submission_payload,
    _earliest_period_start,
    _effective_naturalytelser,
    _extract_uuid_from_error,
    _map_nav_status_to_draft_status,
    _resolve_employee_for_synced_row,
    _select_agp_from_periods,
    _underenhet_orgnr,
    _validate_draft_for_submission,
)
from myntos.domain.fravaer.errors import (
    InntektsmeldingNotFoundError,
    InvalidAbsenceDataError,
    NavInntektsmeldingRemoteError,
    NavInntektsmeldingStateError,
)
from myntos.domain.fravaer.models import (
    InntektsmeldingDraft,
    InntektsmeldingStatus,
    NavApiFamily,
    NavForespoersel,
)
from myntos.domain.fravaer.service._common import _is_valid_pg_id
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import pii
from myntos.integrations.nav import foreldrepenger as nav_fp
from myntos.integrations.nav import sif as nav_sif
from myntos.integrations.nav import sykepenger as nav_syk
from myntos.integrations.nav.errors import (
    NavAinntektResponse,
    NavAuthError,
    NavDuplicateError,
    NavLpsError,
    NavNotFoundError,
    NavValidationError,
)

logger = logging.getLogger(__name__)

_UNCERTAIN_NAV_ERROR_MSG = (
    "Tilkoblingen mot NAV feilet eller ga tidsavbrudd under innsending. "
    "Inntektsmeldingen kan likevel være mottatt av NAV. Oppdater status fra NAV "
    "eller hent forespørsler før du prøver på nytt."
)
_DUPLICATE_WITH_ID_MSG = (
    "NAV oppga at inntektsmeldingen allerede er sendt inn. Innsendings-ID er hentet "
    "fra NAV; bruk oppdater-status for å kontrollere behandling."
)
_DUPLICATE_WITHOUT_ID_MSG = (
    "NAV oppga at inntektsmeldingen allerede er sendt inn. Synkroniser forespørsler "
    "fra NAV eller sjekk Altinn for innsendings-ID før eventuell endringsmelding."
)
_CONFIRMED_OPEN_NO_IM_MSG = (
    "Forespørselen står fortsatt åpen hos NAV uten mottatt inntektsmelding. Du kan sende på nytt."
)


_SENDER_STALE_RESET_AFTER = timedelta(minutes=5)


async def _lock_draft_row(
    db: AsyncSession, *, company_id: int, draft_id: int
) -> InntektsmeldingDraft | None:
    """Lock and refresh one ``InntektsmeldingDraft`` row scoped to ``company_id``."""
    if not _is_valid_pg_id(draft_id):
        return None
    row = await db.scalar(
        select(InntektsmeldingDraft)
        .where(
            InntektsmeldingDraft.id == draft_id,
            InntektsmeldingDraft.company_id == company_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return row if isinstance(row, InntektsmeldingDraft) else None


async def _call_acquire_nav_token(
    db: AsyncSession,
    company: Company,
    *,
    scope: str,
    resource: str,
    settings: Settings | None = None,
) -> tuple[str, str]:
    """Dispatch through ``nav_sync._acquire_nav_token`` so test monkeypatches apply."""
    mod = sys.modules.get("myntos.domain.fravaer.nav_sync")
    if mod is None:
        from myntos.domain.fravaer import nav_sync as mod
    assert mod is not None  # noqa: S101
    result: tuple[str, str] = await mod._acquire_nav_token(
        db, company, scope=scope, resource=resource, settings=settings
    )
    return result


async def _call_get_nav_forespoersel(
    db: AsyncSession, company: Company, forespoersel_id: int, *, lock: bool = False
) -> NavForespoersel:
    mod = sys.modules.get("myntos.domain.fravaer.nav_sync")
    if mod is None:
        from myntos.domain.fravaer import nav_sync as mod
    assert mod is not None  # noqa: S101
    row: NavForespoersel = await mod.get_nav_forespoersel(db, company, forespoersel_id, lock=lock)
    return row


async def _lookup_forespoersel_at_nav(
    token: str,
    *,
    api_family: str,
    underenhet: str,
    forespoersel_id: str,
    settings: Settings,
) -> tuple[str | None, str | None]:
    """Best-effort lookup of ``(nav_inntektsmelding_id, forespoersel_status)`` at NAV."""
    target = forespoersel_id.strip().lower()
    try:
        if api_family == NavApiFamily.SYKEPENGER.value:
            for s in await nav_syk.fetch_forespoersler(token, orgnr=underenhet, settings=settings):
                if s.nav_referanse_id.strip().lower() == target:
                    return s.nav_inntektsmelding_id, s.status
        elif api_family == NavApiFamily.FORELDREPENGER.value:
            for fp in await nav_fp.fetch_forespoersler(token, orgnr=underenhet, settings=settings):
                if fp.forespoersel_id.strip().lower() == target:
                    return fp.nav_inntektsmelding_id, fp.status
        else:
            for k9 in await nav_sif.fetch_forespoersler(token, orgnr=underenhet, settings=settings):
                if k9.forespoersel_id.strip().lower() == target:
                    return k9.nav_inntektsmelding_id, k9.status
    except Exception:
        logger.debug(
            "Best-effort NAV forespørsel reconciliation lookup skipped for family=%s",
            api_family,
            exc_info=True,
        )
    return None, None


async def _mark_matching_forespoersel_answered(
    db: AsyncSession,
    *,
    company_id: int,
    api_family: str,
    nav_forespoersel_id: str | None,
    draft_id: int,
    draft_status: str,
    nav_innsending_id: str | None,
    now: Any,
) -> None:
    if not nav_forespoersel_id:
        return
    foresp = await db.scalar(
        select(NavForespoersel)
        .where(
            NavForespoersel.company_id == company_id,
            NavForespoersel.api_family == api_family,
            NavForespoersel.nav_forespoersel_id == nav_forespoersel_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if foresp is None:
        return
    foresp.draft_id = draft_id
    if nav_innsending_id is not None:
        foresp.nav_inntektsmelding_id = nav_innsending_id
    if draft_status != InntektsmeldingStatus.AVVIST_NAV.value:
        foresp.status = "BESVART" if api_family == NavApiFamily.SYKEPENGER.value else "FERDIG"
    foresp.synced_at = now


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
    row = await _call_get_nav_forespoersel(db, company, forespoersel_id, lock=True)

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
    first_day = row.first_absence_day or _earliest_period_start(periods)
    if first_day is None:
        raise InvalidAbsenceDataError(
            "forespørselen mangler første fraværsdag; opprett utkastet manuelt med startdato"
        )

    agp_start = None
    agp_end = None
    if row.api_family == NavApiFamily.SYKEPENGER.value and periods:
        agp_start, agp_end = _select_agp_from_periods(periods, first_absence_day=first_day)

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
    caller_access: NavPostIoCaller | None = None,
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
    forespoersel_id = draft.nav_forespoersel_id
    first_absence_day = draft.first_absence_day
    token, hovedenhet = await _call_acquire_nav_token(
        db, company, scope=scope, resource=resource, settings=cfg
    )
    await release_db_before_io(db)

    try:
        ainntekt: NavAinntektResponse
        if api_family == NavApiFamily.SYKEPENGER.value:
            ainntekt = await nav_syk.fetch_inntekt(
                token,
                nav_referanse_id=forespoersel_id,
                inntektsdato=first_absence_day,
                settings=cfg,
            )
        elif api_family == NavApiFamily.FORELDREPENGER.value:
            ainntekt = await nav_fp.fetch_inntekt(
                token,
                forespoersel_id=forespoersel_id,
                settings=cfg,
            )
        else:
            ainntekt = await nav_sif.fetch_inntekt(
                token,
                forespoersel_id=forespoersel_id,
                settings=cfg,
            )
    except NavLpsError as err:
        raise NavInntektsmeldingRemoteError(err.message) from err

    avg = quantize_money(ainntekt.gjennomsnitt_av_maaneder)
    await verify_nav_post_io_access(
        db,
        company_id=company.id,
        feature="Oppslag mot NAV A-inntekt",
        expected_orgnr=hovedenhet,
        caller_access=caller_access,
    )
    locked = await _lock_draft_row(db, company_id=company.id, draft_id=draft_id)
    if locked is None:
        raise InntektsmeldingNotFoundError("finner ikke utkastet til inntektsmelding")
    if (
        locked.nav_forespoersel_id != forespoersel_id
        or locked.first_absence_day != first_absence_day
    ):
        raise NavInntektsmeldingStateError(
            "utkastet ble endret mens A-inntekt ble hentet fra NAV; prøv på nytt"
        )
    # DB CHECK requires nav_ainntekt_avg >= 0; clamp stored summary while preserving
    # any negative NAV average (e.g. retroactive correction) in the live comparison.
    locked.nav_ainntekt_avg = max(ZERO, avg)
    await db.flush()
    draft = locked

    effective = (
        draft.overridden_monthly_income
        if draft.overridden_monthly_income is not None
        else draft.calculated_monthly_income
    )
    diff = quantize_money(effective - avg)
    return NavAinntektComparison(
        draft_id=draft.id,
        api_family=api_family,
        nav_forespoersel_id=draft.nav_forespoersel_id or forespoersel_id,
        inntektsdato=draft.first_absence_day,
        inntekt_per_maaned=ainntekt.inntekt_per_maaned,
        gjennomsnitt_av_maaneder=avg,
        myntos_calculated_monthly_income=draft.calculated_monthly_income,
        effective_monthly_income=effective,
        difference=diff,
    )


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
    caller_access: NavPostIoCaller | None = None,
) -> InntektsmeldingDraft:
    """Submit an ``InntektsmeldingDraft`` directly to NAV via Maskinporten systembruker."""
    cfg = settings or get_settings()
    # Read & validate unlocked first so we can acquire the Maskinporten OAuth
    # token with ZERO DB row locks held across external HTTP I/O.
    initial_draft = await fravaer_service.get_inntektsmelding_draft(db, company, draft_id)
    (_, pre_api_family, _, _, _, _) = _validate_draft_for_submission(
        initial_draft,
        company=company,
        contact_name=contact_name,
        contact_phone=contact_phone,
        aarsak_innsending=aarsak_innsending,
        omsorgspenger_info=omsorgspenger_info,
    )
    pii.open_fnr(initial_draft.employee.fnr_encrypted, settings=cfg)

    scope, resource = _API_TO_IM_SCOPE_RESOURCE[pre_api_family]
    await release_db_before_io(db)
    token, hovedenhet = await _call_acquire_nav_token(
        db, company, scope=scope, resource=resource, settings=cfg
    )
    # Re-verify open company & live caller access in canonical User -> Company
    # lock order AFTER Maskinporten token HTTP and BEFORE locking the draft or
    # transmitting anything to NAV.
    company = await verify_nav_post_io_access(
        db,
        company_id=company.id,
        feature="Innsending av inntektsmelding til NAV",
        expected_orgnr=hovedenhet,
        caller_access=caller_access,
    )
    _, underenhet = await _underenhet_orgnr(db, company, hovedenhet)

    # Now lock strictly within company (refreshing any concurrent state) and
    # commit the unambiguous SENDER reservation BEFORE calling NAV submission HTTP.
    locked_id = await db.scalar(
        select(InntektsmeldingDraft.id)
        .where(
            InntektsmeldingDraft.id == draft_id,
            InntektsmeldingDraft.company_id == company.id,
        )
        .with_for_update()
    )
    if locked_id is None:
        raise InntektsmeldingNotFoundError("finner ikke utkastet til inntektsmelding")
    draft = await fravaer_service.get_inntektsmelding_draft(
        db, company, draft_id, populate_existing=True
    )
    (
        resolved_aarsak,
        api_family,
        is_omsorg_self_initiated,
        resolved_contact_name,
        resolved_contact_phone,
        effective_income,
    ) = _validate_draft_for_submission(
        draft,
        company=company,
        contact_name=contact_name,
        contact_phone=contact_phone,
        aarsak_innsending=aarsak_innsending,
        omsorgspenger_info=omsorgspenger_info,
    )
    if api_family != pre_api_family:
        scope, resource = _API_TO_IM_SCOPE_RESOURCE[api_family]
        # Release the read-only locks (zero writes) before re-acquiring Maskinporten token.
        await db.commit()
        token, hovedenhet = await _call_acquire_nav_token(
            db, company, scope=scope, resource=resource, settings=cfg
        )
        company = await verify_nav_post_io_access(
            db,
            company_id=company.id,
            feature="Innsending av inntektsmelding til NAV",
            expected_orgnr=hovedenhet,
            caller_access=caller_access,
        )
        _, underenhet = await _underenhet_orgnr(db, company, hovedenhet)
        locked_id = await db.scalar(
            select(InntektsmeldingDraft.id)
            .where(
                InntektsmeldingDraft.id == draft_id,
                InntektsmeldingDraft.company_id == company.id,
            )
            .with_for_update()
        )
        if locked_id is None:
            raise InntektsmeldingNotFoundError("finner ikke utkastet til inntektsmelding")
        draft = await fravaer_service.get_inntektsmelding_draft(
            db, company, draft_id, populate_existing=True
        )
        (
            resolved_aarsak,
            api_family,
            is_omsorg_self_initiated,
            resolved_contact_name,
            resolved_contact_phone,
            effective_income,
        ) = _validate_draft_for_submission(
            draft,
            company=company,
            contact_name=contact_name,
            contact_phone=contact_phone,
            aarsak_innsending=aarsak_innsending,
            omsorgspenger_info=omsorgspenger_info,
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
    endring_list = fravaer_service.decode_json_list(draft.endring_aarsaker_json)
    nat_list = _effective_naturalytelser(draft)
    ref_changes = fravaer_service.decode_json_list(draft.refusjon_endringer_json)

    payload = _build_submission_payload(
        api_family=api_family,
        is_omsorg_self_initiated=is_omsorg_self_initiated,
        nav_forespoersel_id=draft.nav_forespoersel_id,
        ytelse=draft.ytelse,
        plain_fnr=plain_fnr,
        underenhet=underenhet,
        resolved_aarsak=resolved_aarsak,
        resolved_contact_name=resolved_contact_name,
        resolved_contact_phone=resolved_contact_phone,
        employer_period_start=draft.employer_period_start,
        employer_period_end=draft.employer_period_end,
        first_absence_day=draft.first_absence_day,
        effective_income=effective_income,
        employer_requests_refund=draft.employer_requests_refund,
        refund_amount_monthly=draft.refund_amount_monthly,
        endring_list=endring_list,
        ref_changes=ref_changes,
        nat_list=nat_list,
        omsorgspenger_info=omsorgspenger_info,
    )

    # Snapshot prior state and commit an unambiguous in-progress state BEFORE
    # calling NAV (satisfying the status CHECK constraint) so a timeout, lost
    # reply, or process crash never leaves the draft looking unsent.
    # Clear nav_innsending_id so a failed Endring timeout never polls the prior
    # accepted UUID and falsely marks the amendment GODKJENT_NAV.
    company_id = company.id
    draft_forespoersel_id = draft.nav_forespoersel_id
    prior_status = draft.status
    prior_nav_status = draft.nav_status
    prior_nav_innsending_id = draft.nav_innsending_id
    prior_submitted_at = draft.submitted_to_nav_at
    prior_submitted_by = draft.submitted_by_user_id

    now = utc_now()
    draft.status = InntektsmeldingStatus.SENDT_NAV.value
    draft.nav_status = "SENDER"
    draft.nav_innsending_id = None
    draft.nav_error_code = None
    draft.nav_error_message = None
    draft.submitted_to_nav_at = now
    draft.submitted_by_user_id = user_id
    await db.commit()

    nav_innsending_id: str
    nav_status: str
    nav_err_code: str | None = None
    nav_err_msg: str | None = None

    async def _persist_duplicate(recovered_id: str | None, err_code: str | None) -> None:
        persisted = await _lock_draft_row(db, company_id=company_id, draft_id=draft_id)
        if persisted is None:
            return
        persisted.status = InntektsmeldingStatus.SENDT_NAV.value
        if recovered_id is not None:
            persisted.nav_innsending_id = recovered_id
            persisted.nav_status = "MOTTATT"
            persisted.nav_error_message = _DUPLICATE_WITH_ID_MSG
        else:
            persisted.nav_status = "DUPLIKAT"
            persisted.nav_error_message = _DUPLICATE_WITHOUT_ID_MSG
        persisted.nav_error_code = err_code or "DUPLIKAT"
        persisted.nav_status_checked_at = now
        await _mark_matching_forespoersel_answered(
            db,
            company_id=company_id,
            api_family=api_family,
            nav_forespoersel_id=draft_forespoersel_id,
            draft_id=draft_id,
            draft_status=persisted.status,
            nav_innsending_id=recovered_id or persisted.nav_innsending_id,
            now=now,
        )
        await db.commit()

    async def _persist_validation_rejection(err_code: str | None, err_msg: str) -> None:
        persisted = await _lock_draft_row(db, company_id=company_id, draft_id=draft_id)
        if persisted is None:
            return
        persisted.status = InntektsmeldingStatus.AVVIST_NAV.value
        persisted.nav_status = "AVVIST"
        persisted.nav_error_code = err_code
        persisted.nav_error_message = err_msg
        persisted.nav_status_checked_at = now
        await db.commit()

    async def _restore_pre_acceptance(err_code: str | None, err_msg: str) -> None:
        persisted = await _lock_draft_row(db, company_id=company_id, draft_id=draft_id)
        if persisted is None:
            return
        persisted.status = prior_status
        persisted.nav_status = prior_nav_status
        persisted.nav_innsending_id = prior_nav_innsending_id
        persisted.submitted_to_nav_at = prior_submitted_at
        persisted.submitted_by_user_id = prior_submitted_by
        persisted.nav_error_code = err_code
        persisted.nav_error_message = err_msg
        persisted.nav_status_checked_at = now
        await db.commit()

    async def _persist_uncertain(err_code: str | None = None) -> None:
        persisted = await _lock_draft_row(db, company_id=company_id, draft_id=draft_id)
        if persisted is None:
            return
        persisted.status = InntektsmeldingStatus.SENDT_NAV.value
        persisted.nav_status = "USIKKER"
        persisted.nav_error_code = err_code or "USIKKER_STATUS"
        persisted.nav_error_message = _UNCERTAIN_NAV_ERROR_MSG
        persisted.nav_status_checked_at = now
        await db.commit()

    async def _persist_accepted() -> None:
        persisted_ok = await _lock_draft_row(db, company_id=company_id, draft_id=draft_id)
        if persisted_ok is None:
            raise InntektsmeldingNotFoundError("finner ikke utkastet til inntektsmelding")
        persisted_ok.nav_innsending_id = nav_innsending_id
        persisted_ok.nav_status = nav_status
        persisted_ok.status = _map_nav_status_to_draft_status(nav_status)
        persisted_ok.nav_error_code = nav_err_code
        persisted_ok.nav_error_message = nav_err_msg
        persisted_ok.submitted_to_nav_at = now
        persisted_ok.submitted_by_user_id = user_id
        persisted_ok.nav_status_checked_at = now
        await _mark_matching_forespoersel_answered(
            db,
            company_id=company_id,
            api_family=api_family,
            nav_forespoersel_id=draft_forespoersel_id,
            draft_id=draft_id,
            draft_status=persisted_ok.status,
            nav_innsending_id=nav_innsending_id,
            now=now,
        )
        await db.commit()

    try:
        if api_family == NavApiFamily.SYKEPENGER.value:
            syk_res = await nav_syk.submit_inntektsmelding(token, payload=payload, settings=cfg)
            nav_innsending_id = syk_res.innsending_id
            nav_status = syk_res.status
        elif api_family == NavApiFamily.FORELDREPENGER.value:
            fp_res = await nav_fp.submit_inntektsmelding(token, payload=payload, settings=cfg)
            nav_innsending_id = fp_res.inntektsmelding_id
            nav_status = fp_res.status
            nav_err_code = fp_res.feilkode
            nav_err_msg = fp_res.feilmelding
        elif is_omsorg_self_initiated:
            sif_res = await nav_sif.submit_omsorgspenger_refusjon(
                token, payload=payload, settings=cfg
            )
            nav_innsending_id = sif_res.inntektsmelding_id
            nav_status = sif_res.status
            nav_err_code = sif_res.feilkode
            nav_err_msg = sif_res.feilmelding
        else:
            sif_res = await nav_sif.submit_inntektsmelding(token, payload=payload, settings=cfg)
            nav_innsending_id = sif_res.inntektsmelding_id
            nav_status = sif_res.status
            nav_err_code = sif_res.feilkode
            nav_err_msg = sif_res.feilmelding
    except NavDuplicateError as err:
        # NAV confirmed the inntektsmelding was already submitted. Reconcile
        # any NAV ID from the error text, local forespørsel, or live lookup
        # before committing status='sendt_nav' so the record is never lost.
        # On an amendment ("Endring"), never fall back to or accept the prior
        # accepted submission's UUID (from draft or local_foresp), which would
        # cause subsequent status polling to falsely mark the amendment GODKJENT_NAV.
        is_amendment = resolved_aarsak == "Endring"
        local_foresp_im_id: str | None = None
        if draft_forespoersel_id:
            local_foresp = await db.scalar(
                select(NavForespoersel).where(
                    NavForespoersel.company_id == company_id,
                    NavForespoersel.api_family == api_family,
                    NavForespoersel.nav_forespoersel_id == draft_forespoersel_id,
                )
            )
            if local_foresp is not None and local_foresp.nav_inntektsmelding_id:
                local_foresp_im_id = local_foresp.nav_inntektsmelding_id
        excluded_uuids: set[str | None] = {draft_forespoersel_id, err.correlation_id}
        if is_amendment:
            excluded_uuids.add(prior_nav_innsending_id)
            excluded_uuids.add(local_foresp_im_id)
        recovered_id = _extract_uuid_from_error(err, exclude=excluded_uuids)
        if recovered_id is None and not is_amendment and local_foresp_im_id is not None:
            recovered_id = local_foresp_im_id
        if recovered_id is None and draft_forespoersel_id:
            await release_db_before_io(db)
            remote_id, _ = await _lookup_forespoersel_at_nav(
                token,
                api_family=api_family,
                underenhet=underenhet,
                forespoersel_id=draft_forespoersel_id,
                settings=cfg,
            )
            excluded_lower = {u.lower() for u in excluded_uuids if u}
            if remote_id is not None and (
                not is_amendment or remote_id.lower() not in excluded_lower
            ):
                recovered_id = remote_id

        await run_uninterruptible(_persist_duplicate(recovered_id, err.code))
        raise NavInntektsmeldingStateError(
            "NAV avviste inntektsmeldingen fordi den allerede er sendt inn (duplikat)."
        ) from err
    except NavValidationError as err:
        # Persist the definitive validation rejection so the user sees NAV's error code.
        await run_uninterruptible(_persist_validation_rejection(err.code, err.message))
        raise NavInntektsmeldingRemoteError(err.message) from err
    except (NavAuthError, NavNotFoundError) as err:
        # Definitive pre-acceptance rejection (401/403/404): restore prior status & ID.
        await run_uninterruptible(_restore_pre_acceptance(err.code, err.message))
        raise NavInntektsmeldingRemoteError(err.message) from err
    except NavLpsError as err:
        is_definitive_4xx = (
            err.status_code is not None
            and 400 <= err.status_code < 500
            and err.status_code not in (408, 409)
        )
        if is_definitive_4xx:
            await run_uninterruptible(_restore_pre_acceptance(err.code, err.message))
        else:
            # Timeout, 5xx, 408, or unreadable reply: keep SENDT_NAV with
            # USIKKER so the draft never looks unsent before reconciliation.
            await run_uninterruptible(_persist_uncertain(err.code))
        raise NavInntektsmeldingRemoteError(err.message) from err
    except BaseException:
        await run_uninterruptible(_persist_uncertain())
        raise

    await run_uninterruptible(_persist_accepted())
    if caller_access is not None:
        await verify_nav_post_io_access(
            db,
            company_id=company_id,
            feature="Innsending av inntektsmelding til NAV",
            caller_access=caller_access,
            lock_company=False,
        )
    return await fravaer_service.get_inntektsmelding_draft(db, company, draft_id)


async def refresh_nav_inntektsmelding_status(
    db: AsyncSession,
    company: Company,
    draft_id: int,
    *,
    settings: Settings | None = None,
    caller_access: NavPostIoCaller | None = None,
) -> InntektsmeldingDraft:
    """Poll NAV for the latest validation/processing status of a submitted draft.

    For uncertain or duplicate submissions whose ``nav_innsending_id`` was lost
    in transit, reconciles against NAV's forespørsler first: backfills the NAV
    ID and polls live status when NAV received the submission, or resets to
    ``klar`` if NAV confirms the forespørsel is still open without one.
    """
    # Look up strictly within company FIRST so sibling IDs always return 404.
    draft = await fravaer_service.get_inntektsmelding_draft(db, company, draft_id)
    cfg = settings or get_settings()
    api_family = draft.nav_ytelse_api or fravaer_service.ytelse_to_nav_api_family(draft.ytelse)
    scope, resource = _API_TO_IM_SCOPE_RESOURCE[api_family]
    innsending_id = draft.nav_innsending_id
    forespoersel_id = draft.nav_forespoersel_id
    draft_status_snapshot = draft.status
    draft_aarsak_snapshot = draft.aarsak_innsending

    token: str | None = None
    hovedenhet: str | None = None
    if not innsending_id:
        if draft_status_snapshot != InntektsmeldingStatus.SENDT_NAV.value or not forespoersel_id:
            raise NavInntektsmeldingStateError(
                "utkastet er ikke sendt til NAV ennå (mangler nav_innsending_id)"
            )
        local_foresp = await db.scalar(
            select(NavForespoersel).where(
                NavForespoersel.company_id == company.id,
                NavForespoersel.api_family == api_family,
                NavForespoersel.nav_forespoersel_id == forespoersel_id,
            )
        )
        prior_foresp_im_id = (
            local_foresp.nav_inntektsmelding_id if local_foresp is not None else None
        )
        # For an amendment ("Endring") whose nav_innsending_id was cleared on SENDER,
        # local_foresp still holds the *previous* accepted UUID; never treat that
        # stale UUID as the new amendment's ID.
        recovered_id = None if draft_aarsak_snapshot == "Endring" else prior_foresp_im_id
        remote_foresp_status: str | None = None
        if recovered_id is None:
            token, hovedenhet = await _call_acquire_nav_token(
                db, company, scope=scope, resource=resource, settings=cfg
            )
            _, underenhet = await _underenhet_orgnr(db, company, hovedenhet)
            await release_db_before_io(db)
            remote_id, remote_foresp_status = await _lookup_forespoersel_at_nav(
                token,
                api_family=api_family,
                underenhet=underenhet,
                forespoersel_id=forespoersel_id,
                settings=cfg,
            )
            if remote_id is not None and (
                draft_aarsak_snapshot != "Endring"
                or prior_foresp_im_id is None
                or remote_id.lower() != prior_foresp_im_id.lower()
            ):
                recovered_id = remote_id
        await verify_nav_post_io_access(
            db,
            company_id=company.id,
            feature="Statusoppdatering av inntektsmelding fra NAV",
            expected_orgnr=hovedenhet,
            caller_access=caller_access,
        )
        locked = await _lock_draft_row(db, company_id=company.id, draft_id=draft_id)
        if locked is None:
            raise InntektsmeldingNotFoundError("finner ikke utkastet til inntektsmelding")
        if locked.nav_innsending_id:
            innsending_id = locked.nav_innsending_id
            # Release the read-only FOR UPDATE lock before NAV HTTP without
            # expiring caller-held ORM objects (expire_on_commit=False).
            await db.commit()
        elif recovered_id is not None:
            now = utc_now()
            locked.nav_innsending_id = recovered_id
            innsending_id = recovered_id
            await _mark_matching_forespoersel_answered(
                db,
                company_id=company.id,
                api_family=api_family,
                nav_forespoersel_id=forespoersel_id,
                draft_id=locked.id,
                draft_status=locked.status,
                nav_innsending_id=recovered_id,
                now=now,
            )
            await db.commit()
        elif (
            remote_foresp_status is not None
            and remote_foresp_status.strip().upper() in _OPEN_FORESPOERSEL_STATUSES
            and locked.nav_status in ("SENDER", "USIKKER")
        ):
            now = utc_now()
            if locked.nav_status == "SENDER" and (
                locked.submitted_to_nav_at is not None
                and (now - as_utc(locked.submitted_to_nav_at)) < _SENDER_STALE_RESET_AFTER
            ):
                raise NavInntektsmeldingStateError(
                    "inntektsmeldingen er fortsatt under innsending til NAV; "
                    "vent et par minutter før du oppdaterer status på nytt"
                )
            locked.status = InntektsmeldingStatus.KLAR.value
            locked.nav_status = None
            locked.nav_error_code = None
            locked.nav_error_message = _CONFIRMED_OPEN_NO_IM_MSG
            locked.nav_status_checked_at = now
            await db.flush()
            return await fravaer_service.get_inntektsmelding_draft(
                db, company, locked.id, populate_existing=True
            )
        else:
            raise NavInntektsmeldingStateError(
                "utkastet er ikke sendt til NAV ennå (mangler nav_innsending_id)"
            )

    await release_db_before_io(db)
    if token is None:
        token, hovedenhet = await _call_acquire_nav_token(
            db, company, scope=scope, resource=resource, settings=cfg
        )

    assert innsending_id is not None  # noqa: S101
    try:
        if api_family == NavApiFamily.SYKEPENGER.value:
            syk_st = await nav_syk.get_inntektsmelding(
                token, innsending_id=innsending_id, settings=cfg
            )
            raw_status = syk_st.status
            err_code = syk_st.feilkode
            err_msg = syk_st.feilmelding
        elif api_family == NavApiFamily.FORELDREPENGER.value:
            fp_st = await nav_fp.get_inntektsmelding(
                token, inntektsmelding_id=innsending_id, settings=cfg
            )
            raw_status = fp_st.status
            err_code = fp_st.feilkode
            err_msg = fp_st.feilmelding
        else:
            sif_st = await nav_sif.get_inntektsmelding(
                token, inntektsmelding_id=innsending_id, settings=cfg
            )
            raw_status = sif_st.status
            err_code = sif_st.feilkode
            err_msg = sif_st.feilmelding
    except NavLpsError as err:
        raise NavInntektsmeldingRemoteError(err.message) from err

    await verify_nav_post_io_access(
        db,
        company_id=company.id,
        feature="Statusoppdatering av inntektsmelding fra NAV",
        expected_orgnr=hovedenhet,
        caller_access=caller_access,
    )
    locked_final = await _lock_draft_row(db, company_id=company.id, draft_id=draft_id)
    if locked_final is None:
        raise InntektsmeldingNotFoundError("finner ikke utkastet til inntektsmelding")
    if locked_final.nav_innsending_id != innsending_id:
        raise NavInntektsmeldingStateError(
            "utkastet ble endret eller sendt på nytt mens status ble hentet fra NAV"
        )
    locked_final.nav_status = raw_status
    locked_final.status = _map_nav_status_to_draft_status(raw_status)
    locked_final.nav_error_code = err_code
    locked_final.nav_error_message = err_msg
    locked_final.nav_status_checked_at = utc_now()
    await db.flush()
    return await fravaer_service.get_inntektsmelding_draft(
        db, company, draft_id, populate_existing=True
    )
