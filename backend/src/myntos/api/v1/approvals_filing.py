"""Filing-request validation helpers for agent approval requests."""

from __future__ import annotations

from datetime import timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.v1.approvals_schemas import FilingRequest
from myntos.core.clock import utc_now
from myntos.domain.identity.errors import AlreadyFiledError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.mva import naering as mva_naering
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.errors import (
    FiledElsewhereError,
    InvalidPeriodError,
    NotVatRegisteredError,
    PeriodNotOverError,
)
from myntos.skattemelding import service as skattemelding_service
from myntos.skattemelding.errors import SkattemeldingYearNotSupportedError

_OSLO = ZoneInfo("Europe/Oslo")


async def mva_filing_request(
    db: AsyncSession, company: Company, payload: FilingRequest
) -> tuple[int, int, str | None, str]:
    """The termin an MVA request names, refused as the MVA page would refuse filing it."""
    require_non_test_company(company, feature="Innsending av MVA-melding til Skatteetaten")
    require_company_orgnr(company, feature="MVA-melding")
    if not company.vat_registered:
        raise NotVatRegisteredError(
            "selskapet er ikke registrert i Merverdiavgiftsregisteret, så det sendes ingen "
            "mva-melding"
        )
    if payload.termin is None:
        raise InvalidPeriodError("si hvilken termin mva-meldingen gjelder")
    setup = await mva_naering.load(db, company)
    chosen = setup.get(payload.naering)
    termin = chosen.termin(payload.aar, payload.termin)
    # NULL is the main melding, which is all a company with one ever has, so
    # a request from before two meldinger existed still means what it meant.
    category = None if chosen.is_main else chosen.category.value
    # Oslo's date, as the MVA page has it: a termin ends at midnight here.
    if not mva_service.is_past(termin, utc_now().astimezone(_OSLO).date()):
        raise PeriodNotOverError(
            f"terminen slutter {termin.end.strftime('%d.%m.%Y')}; meldingen kan sendes fra "
            "dagen etter"
        )
    filings = await mva_service.filings_for(db, company, termin, chosen, setup)
    if mva_service.latest_filed(filings) is not None:
        raise AlreadyFiledError(f"{termin.index}. termin {termin.year} er allerede sendt")
    if mva_service.standing_elsewhere(filings) is not None:
        raise FiledElsewhereError(
            f"{termin.index}. termin {termin.year} er merket som sendt fra et annet program"
        )
    label = f"at du sender mva-meldingen for {termin.index}. termin {termin.year}" + (
        "" if category is None else f" ({chosen.label.lower()})"
    )
    return termin.year, termin.index, category, label


async def skattemelding_filing_request(
    db: AsyncSession, company: Company, payload: FilingRequest
) -> tuple[int, None, None]:
    """The income year a skattemelding request names, refused as the page would refuse it."""
    require_non_test_company(company, feature="Innsending av skattemelding til Skatteetaten")
    require_company_orgnr(company, feature="Skattemelding for næringsdrivende (AS/ENK)")
    year = payload.aar
    skattemelding_service.require_supported(year, company=company)
    if not skattemelding_service.is_over(company, year, utc_now().astimezone(_OSLO).date()):
        first = skattemelding_service.last_day(company, year) + timedelta(days=1)
        raise SkattemeldingYearNotSupportedError(
            f"skattemeldingen for {year} kan sendes fra {first:%d.%m.%Y}"
        )
    filings = await skattemelding_service.filings_for(db, company, year)
    if skattemelding_service.latest_filed(filings) is not None:
        raise AlreadyFiledError(f"skattemeldingen for {year} er allerede sendt")
    return year, None, None
