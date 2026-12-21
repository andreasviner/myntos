"""Domain orchestration for Skatteetaten Krav og betalinger (taxpayer ledger).

Fetches live open claims, payments, and refunds for a single company through
its approved Altinn 3 systembruker (``ske-krav-og-betalinger``) and computes
exact ``Decimal`` totals.

Never stores raw upstream balances: Skatteetaten's own ledger is the source of
truth and changes as soon as a payment clears or interest accrues. Returns a
structured status object when Maskinporten is unconfigured, the company has no
approved systembruker, or Skatteetaten's pilot restricts production lookups
(HTTP 403), so callers and the UI always see an honest, safe explanation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.core.config import Settings, get_settings
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.models import Company
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import krav as ske_krav
from myntos.integrations.skatteetaten.krav import (
    MAX_RANGE_DAYS,
    BetalingItem,
    KravItem,
    KravOgBetalingerSnapshot,
    TilgodeItem,
)

logger = logging.getLogger(__name__)

_ZERO = Decimal("0.00")

KravStatus = Literal[
    "ok",
    "ikke_konfigurert",
    "mangler_systembruker",
    "ingen_tilgang_pilot",
    "utilgjengelig",
]

PILOT_MERKNAD = (
    "Skatteetatens Krav og betalinger API er i pilotperiode i produksjon og krever "
    "at selskapet har levert minst en melding via Myntos og godkjent Altinn-systembruker "
    "med tilgang til «Krav og betalinger hos Skatteetaten». Opplysningene vises kun for "
    "dette selskapet."
)


class InvalidKravPeriodError(LedgerError):
    """The requested date window for Krav og betalinger is invalid or exceeds 365 days."""


@dataclass(frozen=True)
class KravOversikt:
    """Structured response for a company's Skatteetaten Krav og betalinger view."""

    tilgjengelig: bool
    status: KravStatus
    status_melding: str | None
    pilot_merknad: str
    systembruker_godkjent: bool
    fra_dato: date
    til_dato: date
    hentet_tidspunkt: datetime | None
    sum_utestaaende: Decimal
    sum_forfalt: Decimal
    sum_renter: Decimal
    sum_tilgode: Decimal
    sum_innbetalinger: Decimal
    sum_utbetalinger: Decimal
    netto_saldo: Decimal
    krav: tuple[KravItem, ...]
    betalinger: tuple[BetalingItem, ...]
    tilgode: tuple[TilgodeItem, ...]


def is_krav_available(settings: Settings | None = None) -> bool:
    """Whether Maskinporten + Skatteetaten Krav og betalinger are configured."""
    cfg = settings or get_settings()
    has_mp_key = cfg.maskinporten_key_material is not None or cfg.maskinporten_key_file is not None
    return bool(
        (cfg.maskinporten_client_id or "").strip() and has_mp_key and ske_krav.is_configured(cfg)
    )


def validate_period(
    *,
    today: date,
    fra_dato: date | None,
    til_dato: date | None,
) -> tuple[date, date]:
    """Resolve and validate the lookup period (at most 365 days per Skatteetaten)."""
    end = til_dato or today
    start = fra_dato or (end - timedelta(days=365))
    if start > end:
        raise InvalidKravPeriodError("fra_dato kan ikke være etter til_dato.")
    if (end - start).days > MAX_RANGE_DAYS:
        raise InvalidKravPeriodError(
            "Skatteetaten tillater maks ett års oppslag (365 dager) per forespørsel."
        )
    return start, end


def summarize_snapshot(
    snapshot: KravOgBetalingerSnapshot,
    *,
    today: date,
    fra_dato: date,
    til_dato: date,
) -> KravOversikt:
    """Compute exact ``Decimal`` totals from a live Skatteetaten snapshot."""
    sum_utestaaende = _ZERO
    sum_forfalt = _ZERO
    sum_renter = _ZERO
    for item in snapshot.krav:
        total_krav = item.gjenstaaende_belop + item.renter_belop + item.gebyr_belop
        if item.gjenstaaende_belop > _ZERO or item.renter_belop > _ZERO or item.gebyr_belop > _ZERO:
            sum_utestaaende += total_krav
            sum_renter += item.renter_belop
            is_overdue = item.status == "forfalt" or (
                item.forfallsdato is not None
                and item.forfallsdato < today
                and item.gjenstaaende_belop > _ZERO
            )
            if is_overdue:
                sum_forfalt += total_krav

    sum_tilgode = sum((item.belop for item in snapshot.tilgode), _ZERO)
    sum_innbetalinger = sum(
        (item.belop for item in snapshot.betalinger if item.retning == "innbetaling"),
        _ZERO,
    )
    sum_utbetalinger = sum(
        (item.belop for item in snapshot.betalinger if item.retning == "utbetaling"),
        _ZERO,
    )
    netto_saldo = sum_utestaaende - sum_tilgode

    sorted_krav = tuple(
        sorted(
            snapshot.krav,
            key=lambda k: (k.forfallsdato or date.max, k.beskrivelse),
        )
    )
    sorted_betalinger = tuple(
        sorted(
            snapshot.betalinger,
            key=lambda b: (b.dato or date.min, b.beskrivelse),
            reverse=True,
        )
    )

    return KravOversikt(
        tilgjengelig=True,
        status="ok",
        status_melding=None,
        pilot_merknad=PILOT_MERKNAD,
        systembruker_godkjent=True,
        fra_dato=fra_dato,
        til_dato=til_dato,
        hentet_tidspunkt=snapshot.hentet_tidspunkt,
        sum_utestaaende=sum_utestaaende,
        sum_forfalt=sum_forfalt,
        sum_renter=sum_renter,
        sum_tilgode=sum_tilgode,
        sum_innbetalinger=sum_innbetalinger,
        sum_utbetalinger=sum_utbetalinger,
        netto_saldo=netto_saldo,
        krav=sorted_krav,
        betalinger=sorted_betalinger,
        tilgode=snapshot.tilgode,
    )


def _unavailable(
    *,
    status: KravStatus,
    message: str,
    systembruker_godkjent: bool,
    fra_dato: date,
    til_dato: date,
) -> KravOversikt:
    return KravOversikt(
        tilgjengelig=False,
        status=status,
        status_melding=message,
        pilot_merknad=PILOT_MERKNAD,
        systembruker_godkjent=systembruker_godkjent,
        fra_dato=fra_dato,
        til_dato=til_dato,
        hentet_tidspunkt=None,
        sum_utestaaende=_ZERO,
        sum_forfalt=_ZERO,
        sum_renter=_ZERO,
        sum_tilgode=_ZERO,
        sum_innbetalinger=_ZERO,
        sum_utbetalinger=_ZERO,
        netto_saldo=_ZERO,
        krav=(),
        betalinger=(),
        tilgode=(),
    )


async def fetch_for_company(
    db: AsyncSession,
    *,
    company: Company,
    today: date,
    fra_dato: date | None = None,
    til_dato: date | None = None,
    settings: Settings | None = None,
) -> KravOversikt:
    """Fetch Krav og betalinger for ``company``, returning a safe structured status."""
    cfg = settings or get_settings()
    start, end = validate_period(today=today, fra_dato=fra_dato, til_dato=til_dato)

    if getattr(company, "is_test", False):
        return _unavailable(
            status="ikke_konfigurert",
            message="Krav og betalinger fra Skatteetaten er ikke tilgjengelig i et testforetak.",
            systembruker_godkjent=False,
            fra_dato=start,
            til_dato=end,
        )
    if not company.has_orgnr or company.orgnr is None:
        return _unavailable(
            status="ikke_konfigurert",
            message=(
                "Krav og betalinger fra Skatteetaten krever 9-sifret organisasjonsnummer "
                "og er ikke tilgjengelig for privatperson uten org.nr."
            ),
            systembruker_godkjent=False,
            fra_dato=start,
            til_dato=end,
        )
    orgnr = company.orgnr

    if not is_krav_available(cfg):
        return _unavailable(
            status="ikke_konfigurert",
            message="Krav og betalinger fra Skatteetaten er ikke satt opp i denne installasjonen.",
            systembruker_godkjent=False,
            fra_dato=start,
            til_dato=end,
        )

    sysuser = await systemuser_service.approved_for_resource(
        db, company, systemregister.KRAV_OG_BETALINGER_RESOURCE
    )
    if sysuser is None:
        return _unavailable(
            status="mangler_systembruker",
            message=(
                "Selskapet har ikke en godkjent Altinn-systembruker med tilgang til "
                "«Krav og betalinger hos Skatteetaten» ennå. Opprett eller oppdater "
                "systembrukeren under Innstillinger for selskapet."
            ),
            systembruker_godkjent=False,
            fra_dato=start,
            til_dato=end,
        )

    try:
        token = await get_token_provider().get_access_token(
            [ske_krav.SCOPE],
            systemuser_org=orgnr,
            external_ref=sysuser.external_ref,
        )
        snapshot = await ske_krav.fetch_krav_og_betalinger(
            token,
            orgnr=orgnr,
            from_date=start,
            to_date=end,
            settings=cfg,
        )
    except MaskinportenError:
        logger.warning("Maskinporten token failed for Krav og betalinger (company %s)", company.id)
        return _unavailable(
            status="utilgjengelig",
            message=(
                "Klarte ikke å hente tilgang fra Maskinporten for systembrukeren. "
                "Kontroller at systembrukeren fortsatt er aktiv i Altinn."
            ),
            systembruker_godkjent=True,
            fra_dato=start,
            til_dato=end,
        )
    except ske_krav.SkatteetatenKravError as err:
        logger.warning(
            "Skatteetaten Krav og betalinger failed for company %s (status=%s code=%s)",
            company.id,
            err.status_code,
            err.code,
        )
        if err.status_code in (401, 403):
            return _unavailable(
                status="ingen_tilgang_pilot",
                message=(
                    "Skatteetaten ga ikke tilgang til krav og betalinger for dette selskapet "
                    "nå. Under Skatteetatens pilotperiode gjelder oppslag bare selskaper med "
                    "innvilget tilgang og tidligere innrapportering via Myntos."
                ),
                systembruker_godkjent=True,
                fra_dato=start,
                til_dato=end,
            )
        return _unavailable(
            status="utilgjengelig",
            message="Klarte ikke å hente krav og betalinger fra Skatteetaten akkurat nå.",
            systembruker_godkjent=True,
            fra_dato=start,
            til_dato=end,
        )

    return summarize_snapshot(snapshot, today=today, fra_dato=start, til_dato=end)
