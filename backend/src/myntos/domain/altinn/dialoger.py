"""Domain orchestration for Altinn Dialogporten correspondence and receipts.

Lists and reads a company's Altinn dialogs (Skatteetaten letters, MVA /
skattemelding / RF-1086 / RR-0002 receipts, skatteoppgjør) through the company's
approved Altinn 3 systembruker (``digdir:dialogporten``).

Enforces strict company isolation on every response:
- Listing always passes ``party=urn:altinn:organization:identifier-no:{orgnr}``
  and filters out any item whose ``party`` disagrees with ``company.orgnr``.
- Detail lookup strictly validates UUID shape before any upstream call, checks
  ``party_matches_orgnr(detail.party, company.orgnr)``, and answers 404
  (:class:`DialogNotFoundError`) whenever the dialog is missing, belongs to
  another company, or the company has no approved systembruker.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.core.config import Settings, get_settings
from myntos.db.session import release_db_before_io
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.altinn.errors import DialogNotFoundError, DialogportenRemoteError
from myntos.domain.ledger.models import Company
from myntos.integrations.altinn import dialogporten
from myntos.integrations.altinn.dialogporten import (
    DialogDetail,
    DialogSummary,
    altinn_inbox_root_url,
    parse_dialog_uuid,
    party_matches_orgnr,
)

logger = logging.getLogger(__name__)

DialogerStatus = Literal[
    "ok",
    "ikke_konfigurert",
    "mangler_systembruker",
    "utilgjengelig",
]


@dataclass(frozen=True)
class DialogerOversikt:
    """Structured result for listing a company's Altinn Dialogporten items."""

    tilgjengelig: bool
    status: DialogerStatus
    status_melding: str | None
    systembruker_godkjent: bool
    altinn_innboks_url: str
    items: tuple[DialogSummary, ...]
    has_next_page: bool
    continuation_token: str | None


def is_dialogporten_available(settings: Settings | None = None) -> bool:
    """Whether Maskinporten and Altinn platform URL are configured for Dialogporten."""
    cfg = settings or get_settings()
    has_mp_key = cfg.maskinporten_key_material is not None or cfg.maskinporten_key_file is not None
    return bool(
        (cfg.maskinporten_client_id or "").strip()
        and has_mp_key
        and cfg.altinn_platform_base_url.strip()
    )


async def list_for_company(
    db: AsyncSession,
    *,
    company: Company,
    org: str | None = None,
    status: str | None = None,
    search: str | None = None,
    limit: int = 25,
    continuation_token: str | None = None,
    settings: Settings | None = None,
) -> DialogerOversikt:
    """Fetch a company's Dialogporten items, returning a safe status when unavailable."""
    cfg = settings or get_settings()
    inbox_url = altinn_inbox_root_url(cfg)

    if getattr(company, "is_test", False):
        return DialogerOversikt(
            tilgjengelig=False,
            status="ikke_konfigurert",
            status_melding="Altinn Dialogporten er ikke tilgjengelig i et testforetak.",
            systembruker_godkjent=False,
            altinn_innboks_url=inbox_url,
            items=(),
            has_next_page=False,
            continuation_token=None,
        )
    if not company.has_orgnr or company.orgnr is None:
        return DialogerOversikt(
            tilgjengelig=False,
            status="ikke_konfigurert",
            status_melding=(
                "Altinn Dialogporten krever 9-sifret organisasjonsnummer og er ikke tilgjengelig "
                "for privatperson uten org.nr."
            ),
            systembruker_godkjent=False,
            altinn_innboks_url=inbox_url,
            items=(),
            has_next_page=False,
            continuation_token=None,
        )
    orgnr = company.orgnr

    if not is_dialogporten_available(cfg):
        return DialogerOversikt(
            tilgjengelig=False,
            status="ikke_konfigurert",
            status_melding="Altinn Dialogporten er ikke satt opp i denne installasjonen.",
            systembruker_godkjent=False,
            altinn_innboks_url=inbox_url,
            items=(),
            has_next_page=False,
            continuation_token=None,
        )

    sysuser = await systemuser_service.approved_for_company(db, company)
    if sysuser is None:
        return DialogerOversikt(
            tilgjengelig=False,
            status="mangler_systembruker",
            status_melding=(
                "Selskapet må ha en godkjent Altinn-systembruker for å hente meldinger og "
                "kvitteringer fra Altinn. Sett opp systembrukeren under Innstillinger for "
                "selskapet."
            ),
            systembruker_godkjent=False,
            altinn_innboks_url=inbox_url,
            items=(),
            has_next_page=False,
            continuation_token=None,
        )

    external_ref = sysuser.external_ref
    await release_db_before_io(db)

    try:
        token = await get_token_provider().get_access_token(
            [dialogporten.SCOPE],
            systemuser_org=orgnr,
            external_ref=external_ref,
        )
        page = await dialogporten.list_dialogs(
            token,
            orgnr=orgnr,
            org=org,
            status=status,
            search=search,
            limit=limit,
            continuation_token=continuation_token,
            settings=cfg,
        )
    except MaskinportenError:
        logger.warning("Maskinporten token failed for Dialogporten (company %s)", company.id)
        return DialogerOversikt(
            tilgjengelig=False,
            status="utilgjengelig",
            status_melding=(
                "Klarte ikke å hente tilgang fra Maskinporten for systembrukeren. "
                "Kontroller at systembrukeren fortsatt er aktiv i Altinn."
            ),
            systembruker_godkjent=True,
            altinn_innboks_url=inbox_url,
            items=(),
            has_next_page=False,
            continuation_token=None,
        )
    except dialogporten.DialogportenError as err:
        logger.warning(
            "Altinn Dialogporten list failed for company %s (status=%s)",
            company.id,
            err.status_code,
        )
        return DialogerOversikt(
            tilgjengelig=False,
            status="utilgjengelig",
            status_melding="Klarte ikke å hente meldinger fra Altinn Dialogporten akkurat nå.",
            systembruker_godkjent=True,
            altinn_innboks_url=inbox_url,
            items=(),
            has_next_page=False,
            continuation_token=None,
        )

    # Defense in depth: fail closed on missing party and only keep dialogs
    # whose party matches this company's orgnr.
    scoped_items = tuple(
        item for item in page.items if item.party and party_matches_orgnr(item.party, orgnr)
    )
    return DialogerOversikt(
        tilgjengelig=True,
        status="ok",
        status_melding=None,
        systembruker_godkjent=True,
        altinn_innboks_url=inbox_url,
        items=scoped_items,
        has_next_page=page.has_next_page,
        continuation_token=page.continuation_token,
    )


async def get_for_company(
    db: AsyncSession,
    *,
    company: Company,
    dialog_id: str,
    settings: Settings | None = None,
) -> DialogDetail:
    """Fetch one Dialogporten dialog for ``company``, strictly verifying ownership."""
    canonical = parse_dialog_uuid(dialog_id)
    if canonical is None:
        raise DialogNotFoundError("finner ikke meldingen i Altinn")

    cfg = settings or get_settings()
    if (
        getattr(company, "is_test", False)
        or not company.has_orgnr
        or company.orgnr is None
        or not is_dialogporten_available(cfg)
    ):
        raise DialogNotFoundError("finner ikke meldingen i Altinn")
    orgnr = company.orgnr

    sysuser = await systemuser_service.approved_for_company(db, company)
    if sysuser is None:
        raise DialogNotFoundError("finner ikke meldingen i Altinn")

    external_ref = sysuser.external_ref
    await release_db_before_io(db)

    try:
        token = await get_token_provider().get_access_token(
            [dialogporten.SCOPE],
            systemuser_org=orgnr,
            external_ref=external_ref,
        )
        detail = await dialogporten.get_dialog(token, dialog_id=canonical, settings=cfg)
    except MaskinportenError as err:
        logger.warning("Maskinporten token failed for Dialogporten detail (company %s)", company.id)
        raise DialogportenRemoteError(
            "Klarte ikke å hente tilgang fra Maskinporten for å åpne meldingen."
        ) from err
    except dialogporten.DialogportenError as err:
        logger.warning(
            "Altinn Dialogporten detail failed for company %s (status=%s)",
            company.id,
            err.status_code,
        )
        if err.status_code in (401, 403, 404):
            raise DialogNotFoundError("finner ikke meldingen i Altinn") from err
        raise DialogportenRemoteError(
            "Klarte ikke å hente meldingen fra Altinn Dialogporten akkurat nå."
        ) from err

    if detail is None:
        raise DialogNotFoundError("finner ikke meldingen i Altinn")

    # Defense in depth: refuse any dialog whose party does not match company.orgnr.
    if not detail.party or not party_matches_orgnr(detail.party, orgnr):
        raise DialogNotFoundError("finner ikke meldingen i Altinn")

    return detail
