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
import re
import sys
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.fravaer._nav_sync_helpers import (
    _API_TO_IM_SCOPE_RESOURCE,
    _OPEN_FORESPOERSEL_STATUSES,
    NavAinntektComparison,
    _map_nav_status_to_draft_status,
    _resolve_employee_for_synced_row,
    _underenhet_orgnr,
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
    InntektsmeldingYtelse,
    NavApiFamily,
    NavForespoersel,
)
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

_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)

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
    db: AsyncSession, company: Company, forespoersel_id: int
) -> NavForespoersel:
    mod = sys.modules.get("myntos.domain.fravaer.nav_sync")
    if mod is None:
        from myntos.domain.fravaer import nav_sync as mod
    assert mod is not None  # noqa: S101
    row: NavForespoersel = await mod.get_nav_forespoersel(db, company, forespoersel_id)
    return row


def _extract_uuid_from_error(err: NavLpsError, *, exclude: set[str | None]) -> str | None:
    """Return a distinct UUID from a NAV 409 error payload/message if NAV included one."""
    explicit = getattr(err, "innsending_id", None) or getattr(err, "inntektsmelding_id", None)
    excluded = {v.lower() for v in exclude if v}
    if isinstance(explicit, str) and explicit.strip():
        cand = explicit.strip()
        if cand.lower() not in excluded:
            return cand[:64]
    for match in _UUID_RE.findall(err.message or ""):
        cand = str(match)
        if cand.lower() not in excluded:
            return cand
    return None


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
        select(NavForespoersel).where(
            NavForespoersel.company_id == company_id,
            NavForespoersel.api_family == api_family,
            NavForespoersel.nav_forespoersel_id == nav_forespoersel_id,
        )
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
    row = await _call_get_nav_forespoersel(db, company, forespoersel_id)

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
    token, _ = await _call_acquire_nav_token(
        db, company, scope=scope, resource=resource, settings=cfg
    )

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


def _build_submission_payload(
    *,
    api_family: str,
    is_omsorg_self_initiated: bool,
    nav_forespoersel_id: str | None,
    ytelse: str,
    plain_fnr: str,
    underenhet: str,
    resolved_aarsak: str,
    resolved_contact_name: str,
    resolved_contact_phone: str,
    employer_period_start: date | None,
    employer_period_end: date | None,
    first_absence_day: date,
    effective_income: Decimal,
    employer_requests_refund: bool,
    refund_amount_monthly: Decimal,
    endring_list: list[dict[str, Any]],
    ref_changes: list[dict[str, Any]],
    nat_list: list[dict[str, Any]],
    omsorgspenger_info: dict[str, Any] | None,
) -> dict[str, Any]:
    refund_amt = refund_amount_monthly if employer_requests_refund else None
    if api_family == NavApiFamily.SYKEPENGER.value:
        return nav_syk.build_inntektsmelding_payload(
            nav_referanse_id=nav_forespoersel_id,
            sykmeldt_fnr=plain_fnr,
            aarsak_innsending=resolved_aarsak,
            arbeidsgiver_tlf=resolved_contact_phone,
            kontaktinformasjon=resolved_contact_name,
            employer_period_start=employer_period_start,
            employer_period_end=employer_period_end,
            monthly_income=effective_income,
            inntektsdato=first_absence_day,
            endring_aarsaker=endring_list,
            employer_requests_refund=employer_requests_refund,
            refund_amount_monthly=refund_amt,
            refusjon_endringer=ref_changes,
            naturalytelser=nat_list,
        )
    if api_family == NavApiFamily.FORELDREPENGER.value:
        if nav_forespoersel_id is None:
            raise NavInntektsmeldingStateError(
                "utkastet mangler kobling til en NAV-forespørsel (nav_forespoersel_id); "
                "hent forespørsler fra NAV først"
            )
        return nav_fp.build_inntektsmelding_payload(
            forespoersel_id=nav_forespoersel_id,
            soeker_fnr=plain_fnr,
            startdato=first_absence_day,
            ytelse=ytelse,
            monthly_income=effective_income,
            contact_name=resolved_contact_name,
            contact_phone=resolved_contact_phone,
            endring_aarsaker=endring_list,
            employer_requests_refund=employer_requests_refund,
            refund_amount_monthly=refund_amt,
            refusjon_endringer=ref_changes,
            naturalytelser=nat_list,
        )
    if is_omsorg_self_initiated and omsorgspenger_info is not None:
        omsorg_refund = (
            refund_amount_monthly
            if employer_requests_refund and refund_amount_monthly > ZERO
            else effective_income
        )
        return nav_sif.build_omsorgspenger_refusjon_payload(
            soeker_fnr=plain_fnr,
            orgnr=underenhet,
            startdato=first_absence_day,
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
    if nav_forespoersel_id is None:
        raise NavInntektsmeldingStateError(
            "utkastet mangler kobling til en NAV-forespørsel (nav_forespoersel_id); "
            "hent forespørsler fra NAV først"
        )
    return nav_sif.build_inntektsmelding_payload(
        forespoersel_id=nav_forespoersel_id,
        soeker_fnr=plain_fnr,
        startdato=first_absence_day,
        ytelse=ytelse,
        monthly_income=effective_income,
        contact_name=resolved_contact_name,
        contact_phone=resolved_contact_phone,
        endring_aarsaker=endring_list,
        employer_requests_refund=employer_requests_refund,
        refund_amount_monthly=refund_amt,
        refusjon_endringer=ref_changes,
        naturalytelser=nat_list,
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
) -> InntektsmeldingDraft:
    """Submit an ``InntektsmeldingDraft`` directly to NAV via Maskinporten systembruker."""
    # Lock strictly within company FIRST so sibling IDs always return 404 and
    # concurrent send attempts serialize before the pre-send state transition.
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
        if draft.nav_status in ("SENDER", "USIKKER"):
            raise NavInntektsmeldingStateError(
                "inntektsmeldingen er allerede under innsending eller har usikker status "
                "hos NAV; oppdater status fra NAV eller oppgi aarsak_innsending='Endring' "
                "hvis du skal sende en endringsmelding"
            )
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
    token, hovedenhet = await _call_acquire_nav_token(
        db, company, scope=scope, resource=resource, settings=cfg
    )
    _, underenhet = await _underenhet_orgnr(db, company, hovedenhet)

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
    company_id = company.id
    draft_forespoersel_id = draft.nav_forespoersel_id
    prior_status = draft.status
    prior_nav_status = draft.nav_status
    prior_submitted_at = draft.submitted_to_nav_at
    prior_submitted_by = draft.submitted_by_user_id

    now = utc_now()
    draft.status = InntektsmeldingStatus.SENDT_NAV.value
    draft.nav_status = "SENDER"
    draft.nav_error_code = None
    draft.nav_error_message = None
    draft.submitted_to_nav_at = now
    draft.submitted_by_user_id = user_id
    await db.commit()

    nav_innsending_id: str
    nav_status: str
    nav_err_code: str | None = None
    nav_err_msg: str | None = None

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
        recovered_id = _extract_uuid_from_error(
            err, exclude={draft_forespoersel_id, err.correlation_id}
        )
        if recovered_id is None and draft_forespoersel_id:
            local_foresp = await db.scalar(
                select(NavForespoersel).where(
                    NavForespoersel.company_id == company_id,
                    NavForespoersel.api_family == api_family,
                    NavForespoersel.nav_forespoersel_id == draft_forespoersel_id,
                )
            )
            if local_foresp is not None and local_foresp.nav_inntektsmelding_id:
                recovered_id = local_foresp.nav_inntektsmelding_id
        if recovered_id is None and draft_forespoersel_id:
            recovered_id, _ = await _lookup_forespoersel_at_nav(
                token,
                api_family=api_family,
                underenhet=underenhet,
                forespoersel_id=draft_forespoersel_id,
                settings=cfg,
            )

        persisted = await db.scalar(
            select(InntektsmeldingDraft).where(
                InntektsmeldingDraft.id == draft_id,
                InntektsmeldingDraft.company_id == company_id,
            )
        )
        if persisted is not None:
            persisted.status = InntektsmeldingStatus.SENDT_NAV.value
            if recovered_id is not None:
                persisted.nav_innsending_id = recovered_id
                persisted.nav_status = "MOTTATT"
                persisted.nav_error_message = _DUPLICATE_WITH_ID_MSG
            else:
                persisted.nav_status = "DUPLIKAT"
                persisted.nav_error_message = _DUPLICATE_WITHOUT_ID_MSG
            persisted.nav_error_code = err.code or "DUPLIKAT"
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
        raise NavInntektsmeldingStateError(
            "NAV avviste inntektsmeldingen fordi den allerede er sendt inn (duplikat)."
        ) from err
    except NavValidationError as err:
        # Persist the definitive validation rejection so the user sees NAV's error code.
        persisted = await db.scalar(
            select(InntektsmeldingDraft).where(
                InntektsmeldingDraft.id == draft_id,
                InntektsmeldingDraft.company_id == company_id,
            )
        )
        if persisted is not None:
            persisted.status = InntektsmeldingStatus.AVVIST_NAV.value
            persisted.nav_status = "AVVIST"
            persisted.nav_error_code = err.code
            persisted.nav_error_message = err.message
            persisted.nav_status_checked_at = now
            await db.commit()
        raise NavInntektsmeldingRemoteError(err.message) from err
    except (NavAuthError, NavNotFoundError) as err:
        # Definitive pre-acceptance rejection (401/403/404): restore prior status.
        persisted = await db.scalar(
            select(InntektsmeldingDraft).where(
                InntektsmeldingDraft.id == draft_id,
                InntektsmeldingDraft.company_id == company_id,
            )
        )
        if persisted is not None:
            persisted.status = prior_status
            persisted.nav_status = prior_nav_status
            persisted.submitted_to_nav_at = prior_submitted_at
            persisted.submitted_by_user_id = prior_submitted_by
            persisted.nav_error_code = err.code
            persisted.nav_error_message = err.message
            persisted.nav_status_checked_at = now
            await db.commit()
        raise NavInntektsmeldingRemoteError(err.message) from err
    except NavLpsError as err:
        persisted = await db.scalar(
            select(InntektsmeldingDraft).where(
                InntektsmeldingDraft.id == draft_id,
                InntektsmeldingDraft.company_id == company_id,
            )
        )
        is_definitive_4xx = (
            err.status_code is not None
            and 400 <= err.status_code < 500
            and err.status_code not in (408, 409)
        )
        if persisted is not None:
            if is_definitive_4xx:
                persisted.status = prior_status
                persisted.nav_status = prior_nav_status
                persisted.submitted_to_nav_at = prior_submitted_at
                persisted.submitted_by_user_id = prior_submitted_by
                persisted.nav_error_code = err.code
                persisted.nav_error_message = err.message
            else:
                # Timeout, 5xx, 408, or unreadable reply: keep SENDT_NAV with
                # USIKKER so the draft never looks unsent before reconciliation.
                persisted.status = InntektsmeldingStatus.SENDT_NAV.value
                persisted.nav_status = "USIKKER"
                persisted.nav_error_code = err.code or "USIKKER_STATUS"
                persisted.nav_error_message = _UNCERTAIN_NAV_ERROR_MSG
            persisted.nav_status_checked_at = now
            await db.commit()
        raise NavInntektsmeldingRemoteError(err.message) from err
    except BaseException:
        persisted = await db.scalar(
            select(InntektsmeldingDraft).where(
                InntektsmeldingDraft.id == draft_id,
                InntektsmeldingDraft.company_id == company_id,
            )
        )
        if persisted is not None:
            persisted.status = InntektsmeldingStatus.SENDT_NAV.value
            persisted.nav_status = "USIKKER"
            persisted.nav_error_code = "USIKKER_STATUS"
            persisted.nav_error_message = _UNCERTAIN_NAV_ERROR_MSG
            persisted.nav_status_checked_at = now
            await db.commit()
        raise

    persisted_ok = await db.scalar(
        select(InntektsmeldingDraft).where(
            InntektsmeldingDraft.id == draft_id,
            InntektsmeldingDraft.company_id == company_id,
        )
    )
    assert persisted_ok is not None  # noqa: S101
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
    return await fravaer_service.get_inntektsmelding_draft(db, company, draft_id)


async def refresh_nav_inntektsmelding_status(
    db: AsyncSession,
    company: Company,
    draft_id: int,
    *,
    settings: Settings | None = None,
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

    token: str | None = None
    if not draft.nav_innsending_id:
        if draft.status != InntektsmeldingStatus.SENDT_NAV.value or not draft.nav_forespoersel_id:
            raise NavInntektsmeldingStateError(
                "utkastet er ikke sendt til NAV ennå (mangler nav_innsending_id)"
            )
        # Try local synced forespørsel first, then query NAV live.
        local_foresp = await db.scalar(
            select(NavForespoersel).where(
                NavForespoersel.company_id == company.id,
                NavForespoersel.api_family == api_family,
                NavForespoersel.nav_forespoersel_id == draft.nav_forespoersel_id,
            )
        )
        recovered_id = local_foresp.nav_inntektsmelding_id if local_foresp is not None else None
        remote_foresp_status: str | None = None
        if recovered_id is None:
            token, hovedenhet = await _call_acquire_nav_token(
                db, company, scope=scope, resource=resource, settings=cfg
            )
            _, underenhet = await _underenhet_orgnr(db, company, hovedenhet)
            recovered_id, remote_foresp_status = await _lookup_forespoersel_at_nav(
                token,
                api_family=api_family,
                underenhet=underenhet,
                forespoersel_id=draft.nav_forespoersel_id,
                settings=cfg,
            )
        if recovered_id is not None:
            now = utc_now()
            draft.nav_innsending_id = recovered_id
            await _mark_matching_forespoersel_answered(
                db,
                company_id=company.id,
                api_family=api_family,
                nav_forespoersel_id=draft.nav_forespoersel_id,
                draft_id=draft.id,
                draft_status=draft.status,
                nav_innsending_id=recovered_id,
                now=now,
            )
            await db.flush()
        elif (
            remote_foresp_status is not None
            and remote_foresp_status.strip().upper() in _OPEN_FORESPOERSEL_STATUSES
            and draft.nav_status in ("SENDER", "USIKKER")
        ):
            draft.status = InntektsmeldingStatus.KLAR.value
            draft.nav_status = None
            draft.nav_error_code = None
            draft.nav_error_message = _CONFIRMED_OPEN_NO_IM_MSG
            draft.nav_status_checked_at = utc_now()
            await db.flush()
            return await fravaer_service.get_inntektsmelding_draft(db, company, draft.id)
        else:
            raise NavInntektsmeldingStateError(
                "utkastet er ikke sendt til NAV ennå (mangler nav_innsending_id)"
            )

    if token is None:
        token, _ = await _call_acquire_nav_token(
            db, company, scope=scope, resource=resource, settings=cfg
        )

    assert draft.nav_innsending_id is not None  # noqa: S101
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
