"""Skatteetaten ``mvaregisteravgiftssubjekt`` (Merverdiavgiftsregisteret) client."""

from __future__ import annotations

from typing import Any

import httpx

from myntos.core.clock import utc_now
from myntos.core.config import Settings

from ._common import (
    MvaRegisterStatus,
    SkatteetatenMvaLookupError,
    _clean_text,
    _normalize_category,
    _normalize_period_type,
    _parse_date,
    _parse_error,
    _parse_json_decimal,
    _pkg_client,
    _validate_orgnr,
    logger,
    register_base_url,
)


def parse_register_response(orgnr: str, payload: Any) -> MvaRegisterStatus:
    """Parse a ``mvaregisteravgiftssubjekt`` JSON body into :class:`MvaRegisterStatus`."""
    now = utc_now()
    if not isinstance(payload, dict):
        logger.error("Skatteetaten MVA-register API returned non-object JSON")
        raise SkatteetatenMvaLookupError("Uventet svar fra Skatteetatens MVA-register API.")

    subject = payload.get("avgiftssubjekt")
    root = subject if isinstance(subject, dict) else payload

    raw_reg = root.get("registrertIMvaregisteret")
    if raw_reg is None:
        raw_reg = root.get("erRegistrert")

    reg_date = (
        _parse_date(root.get("registreringsdato"))
        or _parse_date(root.get("registrertDato"))
        or _parse_date(root.get("registrertFraOgMed"))
        or _parse_date(root.get("fom"))
    )
    dereg_date = (
        _parse_date(root.get("slettedato"))
        or _parse_date(root.get("avregistreringsdato"))
        or _parse_date(root.get("registrertTilOgMed"))
        or _parse_date(root.get("tom"))
    )

    categories: list[str] = []
    period_type: str | None = _normalize_period_type(
        root.get("terminlengde") or root.get("skattleggingsperiode") or root.get("oppgavetermin")
    )

    for key in ("meldingskategori", "kategori", "skatteplikt"):
        val = root.get(key)
        if isinstance(val, str):
            norm = _normalize_category(val)
            if norm and norm not in categories:
                categories.append(norm)
        elif isinstance(val, list):
            for entry in val:
                if isinstance(entry, str):
                    norm = _normalize_category(entry)
                    if norm and norm not in categories:
                        categories.append(norm)
                elif isinstance(entry, dict):
                    norm = _normalize_category(
                        entry.get("meldingskategori")
                        or entry.get("kategori")
                        or entry.get("skatteplikttype")
                        or entry.get("type")
                    )
                    if norm and norm not in categories:
                        categories.append(norm)
                    if period_type is None:
                        period_type = _normalize_period_type(
                            entry.get("terminlengde") or entry.get("skattleggingsperiode")
                        )
                    if reg_date is None:
                        reg_date = _parse_date(
                            entry.get("fom")
                            or entry.get("registreringsdato")
                            or entry.get("gyldigFraOgMed")
                        )
                    if dereg_date is None:
                        dereg_date = _parse_date(
                            entry.get("tom")
                            or entry.get("slettedato")
                            or entry.get("gyldigTilOgMed")
                        )

    # Also inspect registreringsperioder / mvaPlikt arrays if present.
    for list_key in ("registreringsperioder", "mvaPlikt", "registreringer"):
        entries = root.get(list_key)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            norm = _normalize_category(
                entry.get("meldingskategori") or entry.get("kategori") or entry.get("type")
            )
            if norm and norm not in categories:
                categories.append(norm)
            if period_type is None:
                period_type = _normalize_period_type(
                    entry.get("terminlengde") or entry.get("skattleggingsperiode")
                )
            if reg_date is None:
                reg_date = _parse_date(entry.get("fom") or entry.get("registreringsdato"))
            if dereg_date is None:
                dereg_date = _parse_date(entry.get("tom") or entry.get("slettedato"))

    raw_status = (_clean_text(root.get("registreringsstatus") or root.get("status")) or "").lower()
    if isinstance(raw_reg, bool):
        registered = raw_reg
    elif raw_status in ("registrert", "aktiv", "active"):
        registered = True
    elif raw_status in ("slettet", "avregistrert", "ikke_registrert"):
        registered = False
    else:
        registered = reg_date is not None and dereg_date is None

    if registered:
        status_norm = "registrert"
    elif dereg_date is not None or "slett" in raw_status or "avregistr" in raw_status:
        status_norm = "slettet"
    else:
        status_norm = "ikke_registrert"

    return MvaRegisterStatus(
        orgnr=orgnr,
        registered=registered,
        status=status_norm,
        registration_date=reg_date,
        deregistration_date=dereg_date,
        category=categories[0] if categories else None,
        categories=tuple(categories),
        period_type=period_type,
        fetched_at=now,
    )


async def fetch_mva_register_status(
    token: str,
    *,
    orgnr: str,
    settings: Settings | None = None,
) -> MvaRegisterStatus:
    """Query Skatteetaten's ``mvaregisteravgiftssubjekt`` API for ``orgnr``.

    Returns an unregistered :class:`MvaRegisterStatus` on HTTP 404 (not in
    Merverdiavgiftsregisteret). Raises :class:`SkatteetatenMvaLookupError` on
    other 4xx/5xx, network errors, or invalid JSON.
    """
    safe_orgnr = _validate_orgnr(orgnr)
    url = f"{register_base_url(settings)}/{safe_orgnr}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    try:
        async with _pkg_client() as client:
            response = await client.get(url, headers=headers)
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten MVA-register API request failed: %s", type(err).__name__, exc_info=err
        )
        raise SkatteetatenMvaLookupError(
            "Klarte ikke å nå Skatteetatens MVA-register API."
        ) from err

    if response.status_code == httpx.codes.NOT_FOUND:
        return MvaRegisterStatus(
            orgnr=safe_orgnr,
            registered=False,
            status="ikke_registrert",
            registration_date=None,
            deregistration_date=None,
            category=None,
            categories=(),
            period_type=None,
            fetched_at=utc_now(),
        )
    if response.status_code >= 400:
        if response.status_code in (401, 403):
            logger.warning("Skatteetaten MVA-register API answered HTTP %d", response.status_code)
        else:
            logger.error("Skatteetaten MVA-register API answered HTTP %d", response.status_code)
        raise _parse_error(response, "MVA-register API")

    try:
        body: Any = _parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        logger.error("Skatteetaten MVA-register API returned unreadable JSON", exc_info=err)
        raise SkatteetatenMvaLookupError(
            "Uventet svar fra Skatteetatens MVA-register API.",
            status_code=response.status_code,
        ) from err

    return parse_register_response(safe_orgnr, body)
