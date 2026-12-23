"""Electronic and manual tax card (skattekort) management."""

from __future__ import annotations

import sys
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import pii, skattetrekk
from myntos.domain.lonn.errors import (
    InvalidPayrollDataError,
    SkattekortNotAvailableError,
    SkattekortRemoteError,
)
from myntos.domain.lonn.models import Employee
from myntos.domain.lonn.skattetrekk import SkattekortType
from myntos.domain.lonn.tax_card_models import EmployeeTaxCard
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import skattekort as ske_skattekort

from ._common import logger
from .employees import get_employee


def _ensure_legacy_card_persisted(
    db: AsyncSession, *, emp: Employee, target_year: int, now: datetime
) -> None:
    """Snapshot legacy ``employee.skattekort_*`` into ``employee_tax_card`` before new year."""
    if emp.skattekort_year is None or emp.skattekort_year == target_year:
        return
    if any(c.year == emp.skattekort_year for c in emp.tax_cards):
        return
    legacy = EmployeeTaxCard(
        company_id=emp.company_id,
        employee_id=emp.id,
        year=emp.skattekort_year,
        skattekort_type=emp.skattekort_type,
        skattekort_tabell=emp.skattekort_tabell,
        skattekort_prosent=emp.skattekort_prosent,
        skattekort_frikort_belop=emp.skattekort_frikort_belop,
        skattekort_frikort_brukt=emp.skattekort_frikort_brukt,
        skattekort_source=emp.skattekort_source,
        skattekort_fetched_at=emp.skattekort_fetched_at,
        skattekort_identifikator=emp.skattekort_identifikator,
        created_at=emp.created_at or now,
        updated_at=emp.updated_at or now,
    )
    emp.tax_cards.append(legacy)
    db.add(legacy)


def _sync_employee_latest_tax_card(emp: Employee) -> None:
    """Mirror the highest-year ``EmployeeTaxCard`` onto legacy ``employee.skattekort_*`` columns."""
    if not emp.tax_cards:
        return
    latest = max(emp.tax_cards, key=lambda c: c.year)
    emp.skattekort_type = latest.skattekort_type
    emp.skattekort_year = latest.year
    emp.skattekort_tabell = latest.skattekort_tabell
    emp.skattekort_prosent = latest.skattekort_prosent
    emp.skattekort_frikort_belop = latest.skattekort_frikort_belop
    emp.skattekort_frikort_brukt = latest.skattekort_frikort_brukt
    emp.skattekort_source = latest.skattekort_source
    emp.skattekort_fetched_at = latest.skattekort_fetched_at
    emp.skattekort_identifikator = latest.skattekort_identifikator


def _upsert_employee_tax_card(
    db: AsyncSession,
    *,
    emp: Employee,
    year: int,
    card_type: SkattekortType,
    tabellnummer: str | None,
    prosent: Decimal | None,
    frikort_belop: Decimal | None,
    frikort_brukt: Decimal | None,
    source: str,
    fetched_at: datetime,
    identifikator: str | None = None,
) -> EmployeeTaxCard:
    """Upsert one ``(employee_id, year)`` tax-card row and keep ``emp.skattekort_*`` synced."""
    _ensure_legacy_card_persisted(db, emp=emp, target_year=year, now=fetched_at)
    existing = next((c for c in emp.tax_cards if c.year == year), None)

    if frikort_brukt is not None:
        resolved_frikort_brukt = quantize_money(frikort_brukt)
    elif (
        existing is not None
        and existing.skattekort_type == SkattekortType.FRIKORT.value
        and card_type is SkattekortType.FRIKORT
    ):
        # Preserving already-used frikort is only valid when updating the SAME year's frikort.
        resolved_frikort_brukt = existing.skattekort_frikort_brukt
    else:
        # New year or switching card type: always start used frikort at 0.00 kr.
        resolved_frikort_brukt = ZERO

    if existing is None:
        card = EmployeeTaxCard(
            company_id=emp.company_id,
            employee_id=emp.id,
            year=year,
            skattekort_type=card_type.value,
            skattekort_tabell=tabellnummer,
            skattekort_prosent=prosent,
            skattekort_frikort_belop=frikort_belop,
            skattekort_frikort_brukt=resolved_frikort_brukt,
            skattekort_source=source,
            skattekort_fetched_at=fetched_at,
            skattekort_identifikator=identifikator,
            created_at=fetched_at,
            updated_at=fetched_at,
        )
        emp.tax_cards.append(card)
        db.add(card)
    else:
        existing.skattekort_type = card_type.value
        existing.skattekort_tabell = tabellnummer
        existing.skattekort_prosent = prosent
        existing.skattekort_frikort_belop = frikort_belop
        existing.skattekort_frikort_brukt = resolved_frikort_brukt
        existing.skattekort_source = source
        existing.skattekort_fetched_at = fetched_at
        existing.skattekort_identifikator = identifikator
        existing.updated_at = fetched_at
        card = existing

    emp.tax_cards.sort(key=lambda c: c.year)
    _sync_employee_latest_tax_card(emp)
    emp.updated_at = fetched_at
    return card


def _pkg_is_skattekort_available(settings: Settings | None = None) -> bool:
    """Resolve ``is_skattekort_available`` via the package namespace for test monkeypatches."""
    pkg = sys.modules.get("myntos.domain.lonn.service")
    fn = getattr(pkg, "is_skattekort_available", is_skattekort_available)
    return bool(fn(settings))


def _pkg_get_token_provider() -> Any:
    """Resolve ``get_token_provider`` via the package namespace for test monkeypatches."""
    pkg = sys.modules.get("myntos.domain.lonn.service")
    fn = getattr(pkg, "get_token_provider", get_token_provider)
    return fn()


def is_skattekort_available(settings: Settings | None = None) -> bool:
    """Whether Maskinporten and Skatteetaten Skattekort API are configured."""
    cfg = settings or get_settings()
    has_mp_key = cfg.maskinporten_key_material is not None or cfg.maskinporten_key_file is not None
    return bool(
        (cfg.maskinporten_client_id or "").strip()
        and has_mp_key
        and ske_skattekort.is_configured(cfg)
    )


async def set_manual_skattekort(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    skattekort_type: str,
    year: int,
    tabellnummer: str | None = None,
    prosent: Decimal | None = None,
    frikort_belop: Decimal | None = None,
    frikort_brukt: Decimal | None = None,
) -> Employee:
    """Manually register or update an employee's tax card (fallback when not fetched)."""
    emp = await get_employee(db, company, employee_id)
    try:
        card_type = SkattekortType(skattekort_type)
    except ValueError as err:
        raise InvalidPayrollDataError(
            "ugyldig skattekorttype. Velg tabellkort, prosentkort, frikort, kildeskatt eller "
            "mangler."
        ) from err

    if not 2020 <= year <= 2100:
        raise InvalidPayrollDataError("ugyldig inntektsår for skattekort")

    clean_tabell: str | None = None
    clean_prosent: Decimal | None = None
    clean_frikort: Decimal | None = None

    if card_type is SkattekortType.TABELLKORT:
        spec = skattetrekk.parse_tabellnummer(tabellnummer or "8000")
        clean_tabell = spec.code
        if prosent is not None:
            if prosent < ZERO or prosent > Decimal("100"):
                raise InvalidPayrollDataError("prosentsats for biinntekt må være mellom 0 og 100")
            clean_prosent = prosent.quantize(Decimal("0.01"))
    elif card_type in (SkattekortType.PROSENTKORT, SkattekortType.KILDESKATT):
        if prosent is None or prosent < ZERO or prosent > Decimal("100"):
            raise InvalidPayrollDataError("prosentsats må være mellom 0 og 100")
        clean_prosent = prosent.quantize(Decimal("0.01"))
    elif card_type is SkattekortType.FRIKORT:
        if frikort_belop is None or frikort_belop < ZERO:
            raise InvalidPayrollDataError("frikortbeløp må være 0 eller større")
        clean_frikort = quantize_money(frikort_belop)

    if frikort_brukt is not None and frikort_brukt < ZERO:
        raise InvalidPayrollDataError("brukt frikortbeløp kan ikke være negativt")

    now = utc_now()
    _upsert_employee_tax_card(
        db,
        emp=emp,
        year=year,
        card_type=card_type,
        tabellnummer=clean_tabell,
        prosent=clean_prosent,
        frikort_belop=clean_frikort,
        frikort_brukt=frikort_brukt,
        source="manuell",
        fetched_at=now,
    )
    await db.flush()
    return emp


def _is_primary_employer_for_year(emp: Employee, year: int) -> bool:
    """Whether this company is the employee's primary employer (hovedarbeidsgiver) in ``year``."""
    active_in_year = [
        af
        for af in emp.employments
        if af.start_date.year <= year and (af.end_date is None or af.end_date.year >= year)
    ]
    candidates = active_in_year or list(emp.employments)
    if not candidates:
        return True
    return any(af.is_primary for af in candidates)


async def fetch_skattekort_from_skatteetaten(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    employee_ids: list[int] | None = None,
    contact_email: str | None = None,
    settings: Settings | None = None,
) -> tuple[list[Employee], int]:
    """Fetch electronic tax cards from Skatteetaten via Maskinporten systembruker."""
    if not 2020 <= year <= 2100:
        raise InvalidPayrollDataError("ugyldig inntektsår for skattekort")
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    cfg = settings or get_settings()
    if not _pkg_is_skattekort_available(cfg):
        raise SkattekortNotAvailableError(
            "Skatteetaten Skattekort API er ikke konfigurert i denne installasjonen. "
            "Registrer skattekort manuelt på den ansatte."
        )
    sysuser = await systemuser_service.approved_for_resource(
        db, company, systemregister.SKATTEKORT_RESOURCE
    )
    if sysuser is None:
        raise SkattekortNotAvailableError(
            "Selskapet mangler godkjent Altinn-systembruker med tilgang til "
            "«Skattekort til arbeidsgiver». Opprett eller oppdater systembruker under "
            "Innstillinger for selskapet → Altinn-tilkobling."
        )

    query = (
        select(Employee)
        .options(selectinload(Employee.employments), selectinload(Employee.tax_cards))
        .where(Employee.company_id == company.id, Employee.is_active.is_(True))
        .order_by(Employee.id)
    )
    if employee_ids is not None:
        if not employee_ids:
            raise InvalidPayrollDataError("ingen aktive ansatte å hente skattekort for")
        query = query.where(Employee.id.in_(employee_ids))
    employees = list(await db.scalars(query))
    if not employees:
        raise InvalidPayrollDataError("ingen aktive ansatte å hente skattekort for")

    fnr_to_emp: dict[str, Employee] = {}
    primary_by_fnr: dict[str, bool] = {}
    for emp in employees:
        plain_fnr = pii.open_fnr(emp.fnr_encrypted, settings=cfg)
        fnr_to_emp[plain_fnr] = emp
        primary_by_fnr[plain_fnr] = _is_primary_employer_for_year(emp, year)

    try:
        token = await _pkg_get_token_provider().get_access_token(
            [ske_skattekort.SCOPE],
            systemuser_org=orgnr,
            external_ref=sysuser.external_ref,
        )
        cards = await ske_skattekort.fetch_skattekort_for_employees(
            token,
            orgnr=orgnr,
            year=year,
            fnrs=list(fnr_to_emp.keys()),
            contact_email=contact_email,
            primary_by_fnr=primary_by_fnr,
            settings=cfg,
        )
    except MaskinportenError as err:
        # Maskinporten client already logged the upstream failure at ERROR, and
        # domain_error_handler records the HTTP 502 SkattekortRemoteError; keep
        # this contextual line at WARNING to avoid duplicate /drift rows.
        logger.warning(
            "Maskinporten token failed for Skattekort (company=%s year=%d)",
            company.id,
            year,
        )
        raise SkattekortRemoteError(
            "Klarte ikke å hente tilgangstoken fra Maskinporten for skattekort."
        ) from err
    except ske_skattekort.SkatteetatenSkattekortError as err:
        if err.code == "UGYLDIG_INNTEKTSAAR":
            logger.warning(
                "Skatteetaten Skattekort refused year=%d for company=%s (code=%s)",
                year,
                company.id,
                err.code,
            )
            raise InvalidPayrollDataError(err.message) from err
        logger.warning(
            "Skatteetaten Skattekort failed for company=%s year=%d "
            "(status=%s code=%s correlation_id=%s)",
            company.id,
            year,
            err.status_code,
            err.code or "-",
            err.correlation_id or "-",
        )
        raise SkattekortRemoteError(err.message) from err

    now = utc_now()
    updated_count = 0
    for card in cards:
        if not card.deliverable:
            logger.warning(
                "Skatteetaten Skattekort non-deliverable result=%s for company=%s year=%d",
                card.resultat,
                company.id,
                year,
            )
            continue
        matched_emp = fnr_to_emp.get(card.fnr)
        if matched_emp is None:
            continue
        target_year = card.year or year
        clean_prosent: Decimal | None = None
        if card.prosent is not None and ZERO <= card.prosent <= Decimal("100"):
            clean_prosent = card.prosent.quantize(Decimal("0.01"))
        clean_frikort: Decimal | None = None
        if card.frikort_belop is not None and card.frikort_belop >= ZERO:
            clean_frikort = quantize_money(card.frikort_belop)

        # Deliberately preserve extra_tax_amount and extra_tax_min_percent
        # (skattebetalingsloven § 5-5 andre ledd) across Skatteetaten refreshes.
        _upsert_employee_tax_card(
            db,
            emp=matched_emp,
            year=target_year,
            card_type=card.skattekort_type,
            tabellnummer=card.tabellnummer[:16] if card.tabellnummer else None,
            prosent=clean_prosent,
            frikort_belop=clean_frikort,
            frikort_brukt=None,
            source="skatteetaten",
            fetched_at=now,
            identifikator=card.identifikator[:64] if card.identifikator else None,
        )
        updated_count += 1

    await db.flush()
    return employees, updated_count
