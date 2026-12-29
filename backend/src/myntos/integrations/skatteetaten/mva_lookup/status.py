"""Skatteetaten ``mvameldinginnsendingstatus`` (MVA term submission status) client."""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx

from myntos.core.clock import utc_now
from myntos.core.config import Settings
from myntos.integrations.skatteetaten._common import (
    ResponseTooLargeError,
    send_bounded_request,
)

from ._common import (
    _PERIOD_NAME_TO_INDEX,
    _TERMIN_RE,
    _YEAR_RE,
    MvaSubmissionStatusOverview,
    MvaTermSubmissionStatus,
    SkatteetatenMvaLookupError,
    _clean_text,
    _first_present,
    _normalize_category,
    _normalize_term_status,
    _parse_date,
    _parse_datetime,
    _parse_error,
    _parse_int,
    _parse_json_decimal,
    _pkg_client,
    _validate_orgnr,
    _verify_response_orgnr,
    logger,
    status_base_url,
)

_MAX_STATUS_RESPONSE_BYTES = 5 * 1024 * 1024


def _extract_term_index(
    raw: dict[str, Any], period_obj: dict[str, Any]
) -> tuple[int | None, str | None]:
    period_name: str | None = None
    candidates: list[Any] = [
        raw.get("termin"),
        period_obj.get("termin"),
        raw.get("skattleggingsperiode"),
        period_obj.get("skattleggingsperiode"),
        period_obj.get("periode"),
        raw.get("periode"),
        raw.get("periodeKode"),
    ]
    nested_periode = period_obj.get("periode")
    if isinstance(nested_periode, dict):
        candidates.extend(nested_periode.values())
    raw_periode = raw.get("periode")
    if isinstance(raw_periode, dict):
        candidates.extend(raw_periode.values())

    for candidate in candidates:
        cleaned = _clean_text(candidate, max_len=64)
        if cleaned is not None:
            period_name = period_name or cleaned
            low = cleaned.lower()
            if low in _PERIOD_NAME_TO_INDEX:
                return _PERIOD_NAME_TO_INDEX[low], cleaned
        num = _parse_int(candidate)
        if num is not None and 1 <= num <= 12:
            return num, period_name or str(num)

    if period_name is not None:
        tail = _YEAR_RE.sub("", period_name)
        match = _TERMIN_RE.search(tail)
        if match is not None:
            return int(match.group(1)), period_name
    return None, period_name


def parse_submission_status_response(
    orgnr: str, year: int, payload: Any, *, today: date | None = None
) -> MvaSubmissionStatusOverview:
    """Parse a ``mvameldinginnsendingstatus`` JSON body into terms for ``year``."""
    now = utc_now()
    as_of = today or now.date()

    raw_items: Any
    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        top_orgnr = _first_present(payload.get("organisasjonsnummer"), payload.get("orgnr"))
        if top_orgnr is None:
            top_ident = payload.get("norskIdentifikator")
            top_orgnr = (
                top_ident.get("organisasjonsnummer") if isinstance(top_ident, dict) else top_ident
            )
        _verify_response_orgnr(
            top_orgnr, expected_orgnr=orgnr, label="API for MVA innsendingsstatus"
        )
        raw_items = (
            payload.get("innsendingstatus")
            or payload.get("innsendingsstatus")
            or payload.get("terminer")
            or payload.get("meldinger")
            or payload.get("items")
            or []
        )
    else:
        logger.error("Skatteetaten MVA innsendingsstatus API returned unexpected JSON shape")
        raise SkatteetatenMvaLookupError(
            "Uventet svar fra Skatteetatens API for MVA innsendingsstatus."
        )
    if not isinstance(raw_items, list):
        logger.error("Skatteetaten MVA innsendingsstatus API returned non-list items")
        raise SkatteetatenMvaLookupError(
            "Uventet svar fra Skatteetatens API for MVA innsendingsstatus."
        )

    terms: list[MvaTermSubmissionStatus] = []
    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        skattepliktig = entry.get("skattepliktig")
        entry_orgnr = _first_present(
            entry.get("organisasjonsnummer"),
            entry.get("orgnr"),
            skattepliktig.get("organisasjonsnummer") if isinstance(skattepliktig, dict) else None,
        )
        _verify_response_orgnr(
            entry_orgnr, expected_orgnr=orgnr, label="API for MVA innsendingsstatus"
        )
        period_obj = entry.get("skattleggingsperiode")
        period_dict = period_obj if isinstance(period_obj, dict) else {}
        item_year = (
            _parse_int(entry.get("aar"))
            or _parse_int(entry.get("skattleggingsaar"))
            or _parse_int(period_dict.get("aar"))
            or year
        )
        if item_year != year:
            continue
        termin_idx, period_name = _extract_term_index(entry, period_dict)
        deadline = (
            _parse_date(entry.get("leveringsfrist"))
            or _parse_date(entry.get("fristdato"))
            or _parse_date(entry.get("frist"))
        )
        submitted_at = (
            _parse_datetime(entry.get("innsendingstidspunkt"))
            or _parse_datetime(entry.get("levertTidspunkt"))
            or _parse_datetime(entry.get("mottattTidspunkt"))
        )
        category = _normalize_category(
            entry.get("meldingskategori") or entry.get("kategori") or entry.get("naering")
        )
        status_norm = _normalize_term_status(
            entry.get("status") or entry.get("innsendingsstatus"),
            deadline=deadline,
            today=as_of,
        )
        reference = _clean_text(
            entry.get("referanse")
            or entry.get("altinnReferanse")
            or entry.get("regnskapssystemsreferanse"),
            max_len=128,
        )
        terms.append(
            MvaTermSubmissionStatus(
                year=item_year,
                termin=termin_idx,
                period_name=period_name,
                category=category,
                status=status_norm,
                submitted_at=submitted_at,
                deadline=deadline,
                reference=reference,
            )
        )

    terms.sort(key=lambda item: (item.termin or 99, item.period_name or ""))
    return MvaSubmissionStatusOverview(
        orgnr=orgnr,
        year=year,
        terms=tuple(terms),
        fetched_at=now,
    )


async def fetch_mva_submission_status(
    token: str,
    *,
    orgnr: str,
    year: int,
    settings: Settings | None = None,
) -> MvaSubmissionStatusOverview:
    """Query Skatteetaten's ``mvameldinginnsendingstatus`` API for ``orgnr`` and ``year``.

    Returns an empty term list on HTTP 404. Raises
    :class:`SkatteetatenMvaLookupError` on other 4xx/5xx, network errors, or
    invalid JSON.
    """
    safe_orgnr = _validate_orgnr(orgnr)
    url = f"{status_base_url(settings)}/{safe_orgnr}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    params = {"aar": str(year)}
    try:
        async with _pkg_client() as client:
            response = await send_bounded_request(
                client,
                "GET",
                url,
                params=params,
                headers=headers,
                max_bytes=_MAX_STATUS_RESPONSE_BYTES,
            )
    except ResponseTooLargeError as err:
        logger.error(
            "Skatteetaten MVA innsendingsstatus API response exceeded %d bytes",
            err.max_bytes,
        )
        raise SkatteetatenMvaLookupError(
            "Svaret fra Skatteetatens API for MVA innsendingsstatus var for stort.",
            status_code=502,
        ) from err
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten MVA innsendingsstatus API request failed: %s",
            type(err).__name__,
            exc_info=err,
        )
        raise SkatteetatenMvaLookupError(
            "Klarte ikke å nå Skatteetatens API for MVA innsendingsstatus."
        ) from err

    if response.status_code == httpx.codes.NOT_FOUND:
        return MvaSubmissionStatusOverview(
            orgnr=safe_orgnr,
            year=year,
            terms=(),
            fetched_at=utc_now(),
        )
    if not (200 <= response.status_code < 300):
        if response.status_code in (401, 403):
            logger.warning(
                "Skatteetaten MVA innsendingsstatus API answered HTTP %d", response.status_code
            )
        else:
            logger.error(
                "Skatteetaten MVA innsendingsstatus API answered HTTP %d", response.status_code
            )
        raise _parse_error(response, "MVA innsendingsstatus API")

    try:
        body: Any = _parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        logger.error(
            "Skatteetaten MVA innsendingsstatus API returned unreadable JSON", exc_info=err
        )
        raise SkatteetatenMvaLookupError(
            "Uventet svar fra Skatteetatens API for MVA innsendingsstatus.",
            status_code=response.status_code,
        ) from err

    return parse_submission_status_response(safe_orgnr, year, body)
