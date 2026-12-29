"""Legal entity and Peppol SML/SMP receiving registration endpoints for Ademico V2."""

from __future__ import annotations

from typing import Any

from myntos.integrations._http_safety import safe_path_segment

from .transport import _json_request
from .types import (
    NORWEGIAN_SCHEME,
    SUPPORTED_DOCUMENTS,
    AdemicoUnavailableError,
    RemoteEntity,
    _ademico_timestamp,
    _normalize_v2_timestamp,
    logger,
)


def _entity_id(raw: object) -> str | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return str(raw)
    if isinstance(raw, str):
        cleaned = raw.strip()
        return cleaned or None
    return None


def _entity_from_registration(
    legal_entity_id: str,
    raw_regs: object,
    orgnr: str,
    *,
    legal_entity_details: object = None,
) -> RemoteEntity | None:
    if not isinstance(raw_regs, list):
        return None
    publish_in_directory = False
    registration_date: str | None = None
    if isinstance(legal_entity_details, dict):
        publish_in_directory = bool(legal_entity_details.get("publishInPeppolDirectory"))
        raw_reg_date = legal_entity_details.get("registrationDate")
        if isinstance(raw_reg_date, str) and raw_reg_date.strip():
            registration_date = raw_reg_date.strip()
    for reg in raw_regs:
        if not isinstance(reg, dict):
            continue
        details = reg.get("peppolRegistrationDetails")
        if not isinstance(details, dict):
            continue
        ident = details.get("peppolIdentifier")
        if not isinstance(ident, dict):
            continue
        if ident.get("scheme") == NORWEGIAN_SCHEME and str(ident.get("identifier") or "") == orgnr:
            return RemoteEntity(
                legal_entity_id=legal_entity_id,
                peppol_registration_id=_entity_id(reg.get("peppolRegistrationId")),
                orgnr=orgnr,
                receiving_enabled=bool(details.get("peppolRegistration")),
                publish_in_directory=publish_in_directory,
                registration_date=registration_date,
            )
    return None


async def find_legal_entity(orgnr: str) -> RemoteEntity | None:
    """Find the existing Ademico legal entity for ``0192:<orgnr>``, if any."""
    page = 0
    page_size = 100
    max_pages = 100
    for _ in range(max_pages):
        body = await _json_request(
            "GET",
            "/api/peppol/v2/legal-entities",
            params={"page": page, "pageSize": page_size},
            allow_not_found=False,
        )
        entities = body.get("legalEntities")
        if not isinstance(entities, list):
            logger.error(
                "Ademico returned unexpected legalEntities shape (keys=%s)",
                ",".join(sorted(str(key) for key in body)[:20]),
            )
            raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
        for raw in entities:
            if not isinstance(raw, dict):
                continue
            entity_id = _entity_id(raw.get("legalEntityId"))
            if entity_id is None:
                continue
            found = _entity_from_registration(
                entity_id,
                raw.get("peppolRegistrations"),
                orgnr,
                legal_entity_details=raw.get("legalEntityDetails"),
            )
            if found is not None:
                return found
        pagination = body.get("pagination")
        raw_count = pagination.get("count") if isinstance(pagination, dict) else 0
        count = raw_count if isinstance(raw_count, int) and not isinstance(raw_count, bool) else 0
        if not entities or (page + 1) * page_size >= count:
            return None
        page += 1
    logger.error("Ademico legal-entities pagination exceeded %d pages", max_pages)
    return None


def _legal_entity_details(
    *,
    name: str,
    address: str,
    postal_code: str,
    city: str,
    publish: bool,
    registration_date: str | None = None,
) -> dict[str, Any]:
    """Legal entity metadata for Ademico. No email or phone is ever sent.

    Ademico requires ``registrationDate`` on legal-entity updates (especially
    when ``publishInPeppolDirectory`` is enabled), and V2 requires an explicit
    UTC ``Z`` or offset. Preserve the existing value from Ademico whenever
    present, falling back to the current UTC timestamp.
    """
    return {
        "publishInPeppolDirectory": publish,
        "name": name,
        "countryCode": "NO",
        "geographicalInformation": f"{address}, {postal_code} {city}",
        "registrationDate": _normalize_v2_timestamp(registration_date),
    }


def _registration_details(*, orgnr: str, receiving: bool) -> dict[str, Any]:
    return {
        "peppolIdentifier": {"scheme": NORWEGIAN_SCHEME, "identifier": orgnr},
        "supportedDocuments": list(SUPPORTED_DOCUMENTS),
        "peppolRegistration": receiving,
    }


async def _find_registration_id(legal_entity_id: str, orgnr: str) -> str | None:
    safe_entity = safe_path_segment(
        legal_entity_id, label="legal_entity_id", error_cls=AdemicoUnavailableError
    )
    body = await _json_request(
        "GET", f"/api/peppol/v2/legal-entities/{safe_entity}/peppol-registrations"
    )
    found = _entity_from_registration(legal_entity_id, body.get("peppolRegistrations"), orgnr)
    return found.peppol_registration_id if found is not None else None


async def create_legal_entity(
    *,
    orgnr: str,
    name: str,
    address: str,
    postal_code: str,
    city: str,
    receiving: bool = False,
) -> RemoteEntity:
    """Create a legal entity in Ademico (send-only by default; receiving on opt-in)."""
    reg_date = _ademico_timestamp()
    body = await _json_request(
        "POST",
        "/api/peppol/v2/legal-entities",
        json={
            "legalEntityDetails": _legal_entity_details(
                name=name,
                address=address,
                postal_code=postal_code,
                city=city,
                publish=receiving,
                registration_date=reg_date,
            ),
            "peppolRegistrations": [_registration_details(orgnr=orgnr, receiving=receiving)],
        },
    )
    legal_entity_id = _entity_id(body.get("legalEntityId"))
    if legal_entity_id is None:
        logger.error(
            "Ademico legal-entity creation returned no legalEntityId (keys=%s)",
            ",".join(sorted(str(key) for key in body)[:20]),
        )
        raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
    registration_id = await _find_registration_id(legal_entity_id, orgnr)
    return RemoteEntity(
        legal_entity_id=legal_entity_id,
        peppol_registration_id=registration_id,
        orgnr=orgnr,
        receiving_enabled=receiving,
        publish_in_directory=receiving,
        registration_date=reg_date,
    )


async def set_receiving(
    legal_entity_id: str,
    registration_id: str,
    *,
    orgnr: str,
    name: str,
    address: str,
    postal_code: str,
    city: str,
    enabled: bool,
    registration_date: str | None = None,
    update_registration: bool = True,
) -> None:
    """Publish (``enabled=True``) or unpublish (``enabled=False``) receiving in SML/SMP.

    Updates the Peppol registration first so an ELMA conflict fails before
    touching the directory flag, then keeps ``publishInPeppolDirectory`` in
    step with ``enabled``.
    """
    safe_entity = safe_path_segment(
        legal_entity_id, label="legal_entity_id", error_cls=AdemicoUnavailableError
    )
    safe_reg = safe_path_segment(
        registration_id, label="registration_id", error_cls=AdemicoUnavailableError
    )
    if update_registration:
        await _json_request(
            "PUT",
            f"/api/peppol/v2/legal-entities/{safe_entity}/peppol-registrations/{safe_reg}",
            json={
                "peppolRegistrationDetails": _registration_details(orgnr=orgnr, receiving=enabled)
            },
        )
    await _json_request(
        "PUT",
        f"/api/peppol/v2/legal-entities/{safe_entity}",
        json={
            "legalEntityDetails": _legal_entity_details(
                name=name,
                address=address,
                postal_code=postal_code,
                city=city,
                publish=enabled,
                registration_date=registration_date,
            )
        },
    )
