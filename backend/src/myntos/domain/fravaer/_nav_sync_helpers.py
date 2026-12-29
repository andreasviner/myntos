"""Shared constants, view dataclasses, and PII-key-rotation-safe matching for NAV LPS sync."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.config import Settings, get_settings
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.fravaer.errors import (
    InvalidAbsenceDataError,
    NavForespoerselNotFoundError,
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
from myntos.domain.fravaer.service._common import (
    _is_valid_pg_id,
    _reject_nested_nul,
    _reject_nul,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn import pii
from myntos.domain.lonn.errors import PayrollPiiNotAvailableError
from myntos.domain.lonn.models import Employee, PayrollSettings
from myntos.integrations.altinn import systemregister
from myntos.integrations.nav import foreldrepenger as nav_fp
from myntos.integrations.nav import sif as nav_sif
from myntos.integrations.nav import sykepenger as nav_syk
from myntos.integrations.nav.errors import NavLpsError

_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)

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
    if len(digits) != 11 or not digits.isascii() or not digits.isdigit():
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


def _validate_draft_for_submission(
    draft: InntektsmeldingDraft,
    *,
    company: Company,
    contact_name: str | None,
    contact_phone: str | None,
    aarsak_innsending: str | None,
    omsorgspenger_info: dict[str, Any] | None,
) -> tuple[str, str, bool, str, str, Decimal]:
    """Validate draft status & required fields; returns resolved submission inputs."""
    resolved_aarsak = aarsak_innsending or draft.aarsak_innsending or "Ny"
    if resolved_aarsak not in ("Ny", "Endring"):
        raise InvalidAbsenceDataError("aarsak_innsending må være «Ny» eller «Endring»")

    if draft.nav_status in ("SENDER", "USIKKER"):
        # Unconditionally block concurrent or uncertain submissions, including
        # Endring, so a second POST can never race an in-flight or unverified attempt.
        raise NavInntektsmeldingStateError(
            "inntektsmeldingen er allerede under innsending eller har usikker status "
            "hos NAV; oppdater status fra NAV før du prøver på nytt"
        )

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

    if omsorgspenger_info is not None:
        _reject_nested_nul(omsorgspenger_info)

    _reject_nul(contact_name)
    _reject_nul(contact_phone)
    resolved_contact_name = (contact_name or draft.contact_name or company.name).strip()[:120]
    resolved_contact_phone = (contact_phone or draft.contact_phone or "").strip()[:32]
    _reject_nul(resolved_contact_name)
    _reject_nul(resolved_contact_phone)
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
    return (
        resolved_aarsak,
        api_family,
        is_omsorg_self_initiated,
        resolved_contact_name,
        resolved_contact_phone,
        effective_income,
    )


def _apply_forespoersel_update(
    target: NavForespoersel,
    item: dict[str, Any],
    *,
    emp_id: int | None,
    digest: str | None,
    masked: str,
    periods_str: str | None,
    egen_str: str | None,
    linked_draft_id: int | None,
    now: datetime,
) -> None:
    if target.employee_id is None and emp_id is not None:
        target.employee_id = emp_id
    if digest is not None:
        target.fnr_hmac = digest
    if masked != "****** *****":
        target.fnr_masked = masked
    if item["loepenr"] is not None:
        target.nav_loepenr = item["loepenr"]
    target.status = item["status"]
    if item["ftype"] is not None:
        target.forespoersel_type = item["ftype"]
    if item["first_day"] is not None:
        target.first_absence_day = item["first_day"]
    if item["inntektsdato"] is not None:
        target.inntektsdato = item["inntektsdato"]
    if periods_str is not None:
        target.periods_json = periods_str
    if egen_str is not None:
        target.egenmeldinger_json = egen_str
    if item["nav_im_id"] is not None:
        target.nav_inntektsmelding_id = item["nav_im_id"]
    if target.draft_id is None and linked_draft_id is not None:
        target.draft_id = linked_draft_id
    target.synced_at = now


def _apply_sykmelding_update(
    target: NavSykmelding,
    item: Any,
    *,
    emp_id: int | None,
    digest: str | None,
    masked: str,
    periods_str: str | None,
    egen_str: str | None,
    now: datetime,
) -> None:
    if target.employee_id is None and emp_id is not None:
        target.employee_id = emp_id
    if digest is not None:
        target.fnr_hmac = digest
    if masked != "****** *****":
        target.fnr_masked = masked
    if item.employee_name is not None:
        target.employee_name = item.employee_name
    if item.loepenr is not None:
        target.nav_loepenr = item.loepenr
    target.status = item.status
    target.start_date = item.start_date
    target.end_date = item.end_date
    target.degree_percent = item.degree_percent
    if periods_str is not None:
        target.periods_json = periods_str
    if egen_str is not None:
        target.egenmeldinger_json = egen_str
    if item.followup_note is not None:
        target.followup_note = item.followup_note
    if item.sent_at is not None:
        target.sent_at = item.sent_at
    target.synced_at = now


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


def _parse_sorted_periods(periods: list[dict[str, Any]]) -> list[tuple[date, date]]:
    """Parse and chronologically sort valid ``(fom, tom)`` date intervals from NAV periods."""
    parsed: list[tuple[date, date]] = []
    for entry in periods:
        raw_fom = entry.get("fom")
        raw_tom = entry.get("tom")
        if not raw_fom or not raw_tom:
            continue
        try:
            fom = date.fromisoformat(str(raw_fom)[:10])
            tom = date.fromisoformat(str(raw_tom)[:10])
        except ValueError:
            continue
        if tom >= fom:
            parsed.append((fom, tom))
    parsed.sort()
    return parsed


def _earliest_period_start(periods: list[dict[str, Any]]) -> date | None:
    """Return the earliest valid ``fom`` date across ``periods``, or ``None``."""
    parsed = _parse_sorted_periods(periods)
    if parsed:
        return parsed[0][0]
    foms: list[date] = []
    for entry in periods:
        raw_fom = entry.get("fom")
        if not raw_fom:
            continue
        try:
            foms.append(date.fromisoformat(str(raw_fom)[:10]))
        except ValueError:
            continue
    return min(foms) if foms else None


def _select_agp_from_periods(
    periods: list[dict[str, Any]],
    *,
    first_absence_day: date | None,
) -> tuple[date | None, date | None]:
    """Derive a statutory <= 16-day AGP ``(start, end)`` from NAV forespørsel periods.

    Handles unsorted period lists, multi-segment AGP spells (< 16-day gap under
    folketrygdloven § 8-19 (3)), prior unrelated spells, and > 16-day
    sykmelding fallback periods (capped at the 16th actual sick day).
    """
    parsed = _parse_sorted_periods(periods)
    if not parsed:
        return None, None

    merged: list[tuple[date, date]] = []
    for fom, tom in parsed:
        if not merged or fom > merged[-1][1] + timedelta(days=1):
            merged.append((fom, tom))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], tom))

    agp_cap = fravaer_service.EMPLOYER_SICK_PERIOD_DAYS
    spells: list[list[tuple[date, date]]] = []
    for seg in merged:
        if not spells:
            spells.append([seg])
            continue
        prev_end = spells[-1][-1][1]
        gap = (seg[0] - prev_end).days - 1
        if gap < agp_cap:
            spells[-1].append(seg)
        else:
            spells.append([seg])

    chosen = spells[0]
    if first_absence_day is not None:
        containing = [s for s in spells if s[0][0] <= first_absence_day <= s[-1][1]]
        if containing:
            chosen = containing[-1]
        else:
            following = [s for s in spells if s[0][0] >= first_absence_day]
            chosen = following[0] if following else spells[-1]

    agp_start = chosen[0][0]
    remaining = agp_cap
    agp_end = chosen[0][1]
    for fom, tom in chosen:
        seg_days = (tom - fom).days + 1
        if seg_days >= remaining:
            agp_end = fom + timedelta(days=remaining - 1)
            break
        remaining -= seg_days
        agp_end = tom
    return agp_start, agp_end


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


# --- Local synced-row queries & sykmelding import -------------------------------------


async def get_nav_forespoersel(
    db: AsyncSession,
    company: Company,
    forespoersel_id: int,
    *,
    lock: bool = False,
) -> NavForespoersel:
    """Load one synced NAV forespørsel strictly scoped to ``company.id``, or raise 404."""
    if not _is_valid_pg_id(forespoersel_id):
        raise NavForespoerselNotFoundError("finner ikke NAV-forespørselen om inntektsmelding")
    query = (
        select(NavForespoersel)
        .options(selectinload(NavForespoersel.employee), selectinload(NavForespoersel.draft))
        .where(NavForespoersel.id == forespoersel_id, NavForespoersel.company_id == company.id)
        .execution_options(populate_existing=True)
    )
    if lock:
        query = query.with_for_update()
    row = await db.scalar(query)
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
    if status is not None and "\x00" in status:
        return []
    if employee_id is not None and not _is_valid_pg_id(employee_id):
        return []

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
    db: AsyncSession,
    company: Company,
    sykmelding_id: int,
    *,
    lock: bool = False,
) -> NavSykmelding:
    """Load one synced NAV sykmelding strictly scoped to ``company.id``, or raise 404."""
    if not _is_valid_pg_id(sykmelding_id):
        raise NavSykmeldingNotFoundError("finner ikke NAV-sykmeldingen")
    query = (
        select(NavSykmelding)
        .options(
            selectinload(NavSykmelding.employee),
            selectinload(NavSykmelding.absence_record),
        )
        .where(NavSykmelding.id == sykmelding_id, NavSykmelding.company_id == company.id)
        .execution_options(populate_existing=True)
    )
    if lock:
        query = query.with_for_update()
    row = await db.scalar(query)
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
    if employee_id is not None and not _is_valid_pg_id(employee_id):
        return []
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


async def import_nav_sykmelding(
    db: AsyncSession,
    company: Company,
    sykmelding_id: int,
    *,
    employee_id: int | None = None,
    user_id: int | None = None,
) -> tuple[NavSykmelding, AbsenceRecord]:
    """Import one synced NAV sykmelding into ``AbsenceRecord`` (strictly company-scoped)."""
    row = await get_nav_sykmelding(db, company, sykmelding_id, lock=True)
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
