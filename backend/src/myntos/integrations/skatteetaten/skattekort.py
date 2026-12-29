"""Skatteetaten Skattekort til arbeidsgiver API HTTP client (OpenAPI 3.0.1).

Fetches employee electronic tax cards (skattekort) from Skatteetaten using
Maskinporten + Altinn 3 systembruker (:data:`SCOPE`, Altinn resource
``ske-skattekort-til-arbeidsgiver``).

Two-step async protocol (``skatteetaten/skattekort-til-arbeidsgiver`` v3.0.1):
1. ``POST /api/forskudd/bestillSkattekort?idempotensid=<uuid4>``: order tax
   cards for up to 1 000 employee national IDs (fødselsnummer / D-nummer) for
   an income year; returns ``bestillingsreferanse`` (e.g. ``BR12345``).
2. Poll ``GET /api/forskudd/skattekortTilArbeidsgiver/svar/{bestillingsid}``
   with 2+ second intervals while HTTP ``204 No Content`` is returned until
   HTTP ``200 OK`` delivers ``SkattekortTilArbeidsgiver`` JSON.

Neither employee fødselsnummer, employer orgnr, contact details, nor raw
upstream payloads are ever logged.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from myntos.core.config import Settings, get_settings
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn.skattetrekk import SkattekortType
from myntos.integrations._http_safety import safe_path_segment, scrub_fnr_text
from myntos.integrations.skatteetaten._common import (
    ResponseTooLargeError,
    clean_scalar_text,
    parse_error_payload,
    parse_json_decimal,
    safe_correlation_id,
    safe_error_code,
    send_bounded_request,
)

logger = logging.getLogger(__name__)

SCOPE = "skatteetaten:skattekorttilarbeidsgiver"
_BASE_PATH = "/api/forskudd"
_ORDER_PATH = "/bestillSkattekort"
_ANSWER_PATH = "/skattekortTilArbeidsgiver/svar"
MAX_FNRS_PER_ORDER = 1000
_FALLBACK_CONTACT_EMAIL = "kontakt@myntos.no"
_HTTP_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_MAX_SKATTEKORT_ORDER_RESPONSE_BYTES = 2 * 1024 * 1024
_MAX_SKATTEKORT_BATCH_RESPONSE_BYTES = 25 * 1024 * 1024

# Skatteetaten OpenAPI 3.0.1 instructs polling every 2+ seconds until HTTP 200.
_POLL_DELAYS: tuple[float, ...] = (2.0, 2.0, 2.5, 3.0, 3.0, 3.5, 4.0, 4.0, 5.0, 5.0)

# Skatteetaten Kontaktinformasjon.epostadresse pattern: [\w-+.]+@([\w-]+\.)+[\w-]{2,10}
# Restrict to ASCII word characters so Java regex validation always accepts it.
_SKE_EMAIL_RE = re.compile(r"^[A-Za-z0-9_.+-]+@([A-Za-z0-9-]+\.)+[A-Za-z0-9-]{2,10}$")
_ORGNR_RE = re.compile(r"^[0-9]{9}$")
_FNR_RE = re.compile(r"^[0-9]{11}$")

_PRIMARY_TREKKODE_PRIORITY: tuple[str, ...] = (
    "loennfrahovedarbeidsgiver",
    "loennfrabiarbeidsgiver",
    "loennfranav",
    "pensjon",
    "pensjonfranav",
)
_SECONDARY_TREKKODE_PRIORITY: tuple[str, ...] = (
    "loennfrabiarbeidsgiver",
    "loennfrahovedarbeidsgiver",
    "loennfranav",
    "pensjon",
    "pensjonfranav",
)
_NON_DELIVERABLE_RESULTS: frozenset[str] = frozenset(
    {
        "ugyldigOrganisasjonsnummer",
        "ugyldigFoedselsEllerDnummer",
        "registrertSomDoed",
    }
)


def _client() -> httpx.AsyncClient:
    """Seam for tests to supply an ``httpx.MockTransport``."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False)


async def _sleep(seconds: float) -> None:
    """Seam for tests to avoid real wall-clock waits while polling Skattekort orders."""
    await asyncio.sleep(seconds)


class SkatteetatenSkattekortError(Exception):
    """Skatteetaten refused or failed a Skattekort til arbeidsgiver request."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        correlation_id: str | None = None,
        detail_keys: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.correlation_id = correlation_id
        self.detail_keys = detail_keys


class SkatteetatenSkattekortNotConfiguredError(SkatteetatenSkattekortError):
    """Skatteetaten Skattekort base URL is not configured on this deployment."""


@dataclass(frozen=True)
class FetchedTaxCard:
    """One employee's electronic tax card parsed from Skatteetaten's response."""

    fnr: str
    skattekort_type: SkattekortType
    tabellnummer: str | None = None
    prosent: Decimal | None = None
    frikort_belop: Decimal | None = None
    identifikator: str | None = None
    year: int | None = None
    resultat: str = "skattekortopplysningerOK"
    deliverable: bool = True


@dataclass(frozen=True)
class SkattekortOrderResult:
    bestillingsreferanse: str
    dialogreferanse: str | None = None
    cards: tuple[FetchedTaxCard, ...] = ()


def is_configured(settings: Settings | None = None) -> bool:
    cfg = settings or get_settings()
    return bool(
        (cfg.skatteetaten_skattekort_api_base_url or "").strip()
        or (cfg.skatteetaten_api_base_url or "").strip()
    )


def base_url(settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    override = (cfg.skatteetaten_skattekort_api_base_url or "").strip().rstrip("/")
    if override:
        return override
    raw = (cfg.skatteetaten_api_base_url or "").strip().rstrip("/")
    if not raw:
        raise SkatteetatenSkattekortNotConfiguredError(
            "Skatteetaten Skattekort API er ikke konfigurert på denne installasjonen."
        )
    if raw.endswith(_BASE_PATH):
        return raw
    return f"{raw}{_BASE_PATH}"


def _parse_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    raw = str(value).strip().replace(",", ".")
    if not raw or len(raw) > 64:
        return None
    try:
        dec = Decimal(raw)
        if not dec.is_finite() or abs(dec.adjusted()) > 15:
            return None
        return dec
    except (InvalidOperation, ValueError):
        return None


def _parse_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        cleaned = value.strip()
        if len(cleaned) <= 18 and cleaned.isascii() and cleaned.isdigit():
            return int(cleaned)
    return None


def _parse_json_decimal(response: httpx.Response) -> Any:
    return parse_json_decimal(response)


def _friendly_error_message(
    *,
    status_code: int,
    code: str | None,
    fallback: str,
) -> str:
    """Return a clear, zero-PII Norwegian error message for Skatteetaten responses."""
    if status_code in (401, 403):
        return (
            "Skatteetaten avviste forespørselen om skattekort (mangler gyldig tilgang). "
            "Kontroller at selskapets Altinn-systembruker har tilgang til "
            "«Skattekort til arbeidsgiver» (tilgangspakke Lønn)."
        )
    if code == "FOR_001":
        return "Skatteetaten avviste skattekortbestillingen fordi opplysningene ikke validerte."
    if code == "FOR_002":
        return "Skatteetaten klarte ikke å tolke skattekortbestillingen."
    if code == "FOR_003":
        return "Ugyldig bestillingsreferanse ved henting av skattekort fra Skatteetaten."
    if code == "FOR_004":
        return "Skatteetaten krevde arbeidsgiver i skattekortbestillingen."
    if status_code >= 500:
        return (
            f"Skatteetatens tjeneste for skattekort svarte med midlertidig feil "
            f"(HTTP {status_code}). Prøv igjen om et øyeblikk."
        )
    return scrub_fnr_text(fallback, limit=500)


def _parse_and_log_error(
    response: httpx.Response,
    *,
    method: str,
    endpoint_template: str,
) -> SkatteetatenSkattekortError:
    default_msg = f"Skatteetaten Skattekort API svarte HTTP {response.status_code}."
    parsed = parse_error_payload(response, default_message=default_msg)
    err_code = safe_error_code(parsed.code)
    log_corr_id = safe_correlation_id(parsed.correlation_id)
    safe_corr = scrub_fnr_text(parsed.correlation_id, limit=64) if parsed.correlation_id else None
    message = _friendly_error_message(
        status_code=response.status_code,
        code=err_code,
        fallback=parsed.message or default_msg,
    )
    keys_str = ",".join(parsed.detail_keys) if parsed.detail_keys else "-"
    # Log diagnostic details at WARNING here; domain_error_handler emits the single
    # authoritative ERROR row on /drift/ when SkattekortRemoteError (HTTP 502) escapes.
    logger.warning(
        "Skatteetaten Skattekort %s %s failed: HTTP %d code=%s correlation_id=%s detail_keys=%s",
        method,
        endpoint_template,
        response.status_code,
        err_code or "-",
        log_corr_id or "-",
        keys_str,
    )
    return SkatteetatenSkattekortError(
        message,
        status_code=response.status_code,
        code=err_code,
        correlation_id=safe_corr,
        detail_keys=parsed.detail_keys,
    )


def _resolve_contact(contact_email: str | None) -> tuple[dict[str, str], str]:
    """Build valid ``kontaktinformasjon`` + ``varslingstype`` per OpenAPI 3.0.1."""
    cleaned = (contact_email or "").strip()
    if cleaned and _SKE_EMAIL_RE.fullmatch(cleaned):
        return {"epostadresse": cleaned}, "VARSEL_VED_FOERSTE_ENDRING"
    return {"epostadresse": _FALLBACK_CONTACT_EMAIL}, "INGEN_VARSEL"


def _normalize_trekkode(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    return raw.strip().lower().replace("_", "")


def _select_forskuddstrekk(
    entries: list[dict[str, Any]], *, is_primary_employer: bool
) -> dict[str, Any] | None:
    if not entries:
        return None
    priority = _PRIMARY_TREKKODE_PRIORITY if is_primary_employer else _SECONDARY_TREKKODE_PRIORITY
    by_code: dict[str, dict[str, Any]] = {}
    for item in entries:
        code = _normalize_trekkode(item.get("trekkode"))
        if code and code not in by_code:
            by_code[code] = item
    for wanted in priority:
        if wanted in by_code:
            return by_code[wanted]
    return entries[0]


def _has_kildeskatt_flag(entry: dict[str, Any]) -> bool:
    raw_info = entry.get("tilleggsopplysning")
    items: list[str] = []
    if isinstance(raw_info, list):
        items = [str(v) for v in raw_info if v is not None]
    elif isinstance(raw_info, str):
        items = [raw_info]
    for item in items:
        norm = item.strip().lower().replace("_", "")
        if "kildeskatt" in norm:
            return True
    return False


def _extract_orgnr_field(raw: Any) -> tuple[bool, str]:
    """Return ``(present, orgnr_text)``; flags malformed non-scalar values as mismatched."""
    if raw is None:
        return False, ""
    if isinstance(raw, bool) or not isinstance(raw, (str, int)):
        return True, "<invalid>"
    cleaned = str(raw).strip()
    if not cleaned:
        return False, ""
    return True, cleaned


def _extract_employee_entries(
    payload: dict[str, Any], *, orgnr: str | None = None
) -> list[dict[str, Any]]:
    """Extract ``SkattekortMelding`` items from ``SkattekortTilArbeidsgiver`` JSON."""
    expected_orgnr = orgnr.strip() if orgnr else None
    top_present, top_orgnr = _extract_orgnr_field(payload.get("organisasjonsnummer"))
    if expected_orgnr and top_present and top_orgnr != expected_orgnr:
        logger.error("Skatteetaten Skattekort API answered for a different organisation")
        raise SkatteetatenSkattekortError(
            "Skattekort-svaret fra Skatteetaten tilhører et annet organisasjonsnummer.",
            status_code=502,
        )

    raw_employers = payload.get("arbeidsgiver")
    if isinstance(raw_employers, list):
        matched_workers: list[dict[str, Any]] = []
        unlabelled_workers: list[dict[str, Any]] = []
        matched_employer = False
        mismatched_employer = False
        for employer in raw_employers:
            if not isinstance(employer, dict):
                continue
            ident = employer.get("arbeidsgiveridentifikator")
            emp_present, emp_orgnr = (
                _extract_orgnr_field(ident.get("organisasjonsnummer"))
                if isinstance(ident, dict)
                else (False, "")
            )
            workers = employer.get("arbeidstaker")
            worker_dicts = (
                [w for w in workers if isinstance(w, dict)] if isinstance(workers, list) else []
            )
            if expected_orgnr and emp_present:
                if emp_orgnr != expected_orgnr:
                    mismatched_employer = True
                    continue
                matched_employer = True
                matched_workers.extend(worker_dicts)
            else:
                unlabelled_workers.extend(worker_dicts)
        if matched_employer:
            return matched_workers
        if mismatched_employer:
            logger.error("Skatteetaten Skattekort API answered for a different organisation")
            raise SkatteetatenSkattekortError(
                "Skattekort-svaret fra Skatteetaten tilhører et annet organisasjonsnummer.",
                status_code=502,
            )
        if unlabelled_workers or not payload.get("arbeidstakere"):
            return unlabelled_workers

    # Defensive fallback for simplified/legacy fixtures without an arbeidsgiver wrapper.
    for key in ("arbeidstaker", "arbeidstakere", "skattekort", "skattekortListe"):
        raw = payload.get(key)
        if isinstance(raw, list):
            return [w for w in raw if isinstance(w, dict)]
    return []


def _parse_cards(
    payload: Any,
    *,
    default_year: int | None = None,
    orgnr: str | None = None,
    primary_by_fnr: Mapping[str, bool] | None = None,
) -> tuple[FetchedTaxCard, ...]:
    if not isinstance(payload, dict):
        logger.warning("Skatteetaten Skattekort API returned non-object JSON")
        raise SkatteetatenSkattekortError(
            "Uventet svar fra Skatteetaten ved henting av skattekort."
        )

    top_status = str(payload.get("status") or "").strip().upper()
    if top_status and top_status != "FORESPOERSEL_OK":
        if top_status == "INGEN_ENDRINGER":
            return ()
        if top_status == "UGYLDIG_INNTEKTSAAR":
            logger.warning(
                "Skatteetaten Skattekort answer returned status=%s",
                top_status,
            )
            raise SkatteetatenSkattekortError(
                "Skatteetaten har ikke åpnet skattekort for valgt inntektsår ennå, "
                "eller inntektsåret er ugyldig.",
                status_code=422,
                code=top_status,
            )
        safe_status = safe_error_code(top_status)
        logger.warning(
            "Skatteetaten Skattekort answer returned unexpected status=%s", safe_status or "-"
        )
        raise SkatteetatenSkattekortError(
            "Skatteetaten avviste forespørselen om skattekort.",
            status_code=502,
            code=safe_status,
        )

    entries = _extract_employee_entries(payload, orgnr=orgnr)
    results: list[FetchedTaxCard] = []
    for entry in entries:
        fnr_raw = entry.get("arbeidstakeridentifikator") or entry.get("fnr") or entry.get("id")
        if not isinstance(fnr_raw, str):
            continue
        fnr = fnr_raw.strip()
        if not _FNR_RE.fullmatch(fnr):
            continue

        year = (
            _parse_int(entry.get("inntektsaar"))
            or _parse_int(payload.get("inntektsaar"))
            or default_year
        )
        raw_card = entry.get("skattekort")
        card_obj: dict[str, Any] = raw_card if isinstance(raw_card, dict) else {}
        raw_ident = card_obj.get("skattekortidentifikator") or entry.get("skattekortidentifikator")
        ident = clean_scalar_text(raw_ident, max_len=128)

        resultat = (
            clean_scalar_text(
                entry.get("resultatForSkattekort") or entry.get("resultatPaaForespoersel"),
                max_len=128,
            )
            or "skattekortopplysningerOK"
        )

        if resultat in _NON_DELIVERABLE_RESULTS:
            results.append(
                FetchedTaxCard(
                    fnr=fnr,
                    skattekort_type=SkattekortType.MANGLER,
                    identifikator=ident,
                    year=year,
                    resultat=resultat,
                    deliverable=False,
                )
            )
            continue

        if resultat == "ikkeSkattekort" or entry.get("ikkeSkattekort") is True:
            results.append(
                FetchedTaxCard(
                    fnr=fnr,
                    skattekort_type=SkattekortType.MANGLER,
                    identifikator=ident,
                    year=year,
                    resultat="ikkeSkattekort",
                )
            )
            continue

        if resultat == "ikkeTrekkplikt":
            results.append(
                FetchedTaxCard(
                    fnr=fnr,
                    skattekort_type=SkattekortType.PROSENTKORT,
                    prosent=ZERO,
                    identifikator=ident,
                    year=year,
                    resultat="ikkeTrekkplikt",
                )
            )
            continue

        has_kildeskatt = _has_kildeskatt_flag(entry) or (
            resultat == "trekkEtterReglerOmKildeskattPaaPensjon15Prosent"
        )
        is_primary = primary_by_fnr.get(fnr, True) if primary_by_fnr is not None else True

        raw_trekk = card_obj.get("forskuddstrekk")
        trekk_items = (
            [t for t in raw_trekk if isinstance(t, dict)] if isinstance(raw_trekk, list) else []
        )
        chosen = _select_forskuddstrekk(trekk_items, is_primary_employer=is_primary)

        tabell: str | None = None
        prosent: Decimal | None = None
        frikort: Decimal | None = None
        card_type = SkattekortType.MANGLER

        if chosen is not None:
            raw_tabell = chosen.get("trekktabell")
            raw_frikort = chosen.get("frikort")
            raw_prosent = chosen.get("trekkprosent")
            if isinstance(raw_tabell, dict):
                tabell = clean_scalar_text(raw_tabell.get("tabellnummer"), max_len=32)
                prosent = _parse_decimal(raw_tabell.get("prosentsats"))
                card_type = SkattekortType.TABELLKORT
            elif isinstance(raw_frikort, dict):
                parsed_frikort = _parse_decimal(raw_frikort.get("frikortbeloep"))
                frikort = parsed_frikort if parsed_frikort is not None else ZERO
                card_type = SkattekortType.FRIKORT
            elif isinstance(raw_prosent, dict):
                prosent = _parse_decimal(raw_prosent.get("prosentsats"))
                card_type = (
                    SkattekortType.KILDESKATT if has_kildeskatt else SkattekortType.PROSENTKORT
                )
            else:
                # Flat/legacy fallback if trekktabell/frikort/trekkprosent wrapper is absent.
                tabell = clean_scalar_text(
                    chosen.get("tabellnummer") or chosen.get("tabell"), max_len=32
                )
                prosent = _parse_decimal(
                    chosen.get("prosentsats")
                    if chosen.get("prosentsats") is not None
                    else chosen.get("prosent")
                )
                frikort = _parse_decimal(
                    chosen.get("frikortbeloep")
                    if chosen.get("frikortbeloep") is not None
                    else chosen.get("frikortBelop")
                )
                raw_type = _normalize_trekkode(
                    chosen.get("skattekorttype") or chosen.get("trekkode") or chosen.get("type")
                )
                if has_kildeskatt or "kildeskatt" in raw_type or chosen.get("erKildeskatt"):
                    card_type = SkattekortType.KILDESKATT
                elif "frikort" in raw_type or (
                    frikort is not None and not tabell and prosent is None
                ):
                    card_type = SkattekortType.FRIKORT
                elif "tabell" in raw_type or tabell:
                    card_type = SkattekortType.TABELLKORT
                elif "prosent" in raw_type or prosent is not None:
                    card_type = SkattekortType.PROSENTKORT
        elif resultat == "trekkEtterReglerOmKildeskattPaaPensjon15Prosent":
            card_type = SkattekortType.KILDESKATT
            prosent = Decimal("15.00")
        elif has_kildeskatt:
            card_type = SkattekortType.KILDESKATT
            prosent = Decimal("25.00")

        results.append(
            FetchedTaxCard(
                fnr=fnr,
                skattekort_type=card_type,
                tabellnummer=tabell,
                prosent=prosent,
                frikort_belop=frikort,
                identifikator=ident,
                year=year,
                resultat=resultat,
            )
        )
    return tuple(results)


async def order_skattekort(
    token: str,
    *,
    orgnr: str,
    year: int,
    fnrs: list[str],
    contact_email: str | None = None,
    idempotency_id: str | None = None,
    settings: Settings | None = None,
) -> SkattekortOrderResult:
    """POST ``/bestillSkattekort`` to start an async tax-card order for ``fnrs``."""
    clean_orgnr = orgnr.strip()
    if not _ORGNR_RE.fullmatch(clean_orgnr):
        raise SkatteetatenSkattekortError("Ugyldig organisasjonsnummer for skattekortbestilling.")
    clean_fnrs = [f.strip() for f in fnrs if _FNR_RE.fullmatch(f.strip())]
    if not clean_fnrs:
        raise SkatteetatenSkattekortError(
            "Ingen gyldige 11-sifrede fødselsnumre å bestille skattekort for."
        )
    if len(clean_fnrs) > MAX_FNRS_PER_ORDER:
        raise SkatteetatenSkattekortError(
            f"Skatteetaten tillater høyst {MAX_FNRS_PER_ORDER} fødselsnumre per bestilling."
        )

    contact_info, varslingstype = _resolve_contact(contact_email)
    idem_key = (idempotency_id or "").strip() or str(uuid.uuid4())
    url = f"{base_url(settings)}{_ORDER_PATH}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    body: dict[str, Any] = {
        "inntektsaar": year,
        "bestillingstype": "HENT_ALLE_OPPGITTE",
        "kontaktinformasjon": contact_info,
        "varslingstype": varslingstype,
        "forespoerselOmSkattekortTilArbeidsgiver": {
            "arbeidsgiver": [
                {
                    "arbeidsgiveridentifikator": {"organisasjonsnummer": clean_orgnr},
                    "arbeidstakeridentifikator": clean_fnrs,
                }
            ]
        },
    }
    try:
        async with _client() as client:
            response = await send_bounded_request(
                client,
                "POST",
                url,
                params={"idempotensid": idem_key},
                json=body,
                headers=headers,
                max_bytes=_MAX_SKATTEKORT_ORDER_RESPONSE_BYTES,
            )
    except ResponseTooLargeError as err:
        logger.warning(
            "Skatteetaten Skattekort POST %s response exceeded %d bytes",
            _ORDER_PATH,
            err.max_bytes,
        )
        raise SkatteetatenSkattekortError(
            "Svaret fra Skatteetatens tjeneste for skattekort var for stort.",
            status_code=502,
        ) from err
    except httpx.HTTPError as err:
        logger.warning(
            "Skatteetaten Skattekort POST %s transport error: %s",
            _ORDER_PATH,
            type(err).__name__,
        )
        raise SkatteetatenSkattekortError(
            "Klarte ikke å nå Skatteetatens tjeneste for skattekort."
        ) from err

    if not (200 <= response.status_code < 300):
        raise _parse_and_log_error(response, method="POST", endpoint_template=_ORDER_PATH)

    try:
        payload: Any = _parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        logger.warning(
            "Skatteetaten Skattekort POST %s returned unreadable JSON (HTTP %d)",
            _ORDER_PATH,
            response.status_code,
        )
        raise SkatteetatenSkattekortError(
            "Uventet svar fra Skatteetaten ved bestilling av skattekort.",
            status_code=response.status_code,
        ) from err

    if not isinstance(payload, dict):
        logger.warning(
            "Skatteetaten Skattekort POST %s returned non-object JSON (HTTP %d)",
            _ORDER_PATH,
            response.status_code,
        )
        raise SkatteetatenSkattekortError(
            "Uventet svar fra Skatteetaten ved bestilling av skattekort.",
            status_code=response.status_code,
        )

    raw_ref = payload.get("bestillingsreferanse") or payload.get("referanse")
    ref = raw_ref.strip() if isinstance(raw_ref, str) else ""
    dialog_ref = clean_scalar_text(payload.get("dialogreferanse"), max_len=128)
    if not ref or len(ref) > 128:
        logger.warning(
            "Skatteetaten Skattekort POST %s returned no bestillingsreferanse (HTTP %d)",
            _ORDER_PATH,
            response.status_code,
        )
        raise SkatteetatenSkattekortError(
            "Skatteetaten returnerte ingen bestillingsreferanse for skattekortbestillingen.",
            status_code=response.status_code,
        )
    try:
        safe_path_segment(ref, label="bestillingsreferanse", error_cls=SkatteetatenSkattekortError)
    except SkatteetatenSkattekortError as err:
        logger.warning(
            "Skatteetaten Skattekort POST %s returned invalid bestillingsreferanse (HTTP %d)",
            _ORDER_PATH,
            response.status_code,
        )
        raise SkatteetatenSkattekortError(
            "Uventet svar fra Skatteetaten ved bestilling av skattekort.",
            status_code=response.status_code,
        ) from err
    return SkattekortOrderResult(bestillingsreferanse=ref, dialogreferanse=dialog_ref)


async def fetch_skattekort_batch(
    token: str,
    *,
    bestillingsreferanse: str,
    year: int,
    orgnr: str | None = None,
    primary_by_fnr: Mapping[str, bool] | None = None,
    settings: Settings | None = None,
) -> tuple[FetchedTaxCard, ...]:
    """Poll ``GET /skattekortTilArbeidsgiver/svar/{bestillingsid}`` until HTTP 200."""
    safe_ref = safe_path_segment(
        bestillingsreferanse, label="bestillingsreferanse", error_cls=SkatteetatenSkattekortError
    )
    url = f"{base_url(settings)}{_ANSWER_PATH}/{safe_ref}"
    endpoint_template = f"{_ANSWER_PATH}/{{bestillingsid}}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }

    response: httpx.Response | None = None
    try:
        async with _client() as client:
            for attempt in range(len(_POLL_DELAYS) + 1):
                response = await send_bounded_request(
                    client,
                    "GET",
                    url,
                    headers=headers,
                    max_bytes=_MAX_SKATTEKORT_BATCH_RESPONSE_BYTES,
                )
                if response.status_code != 204:
                    break
                if attempt < len(_POLL_DELAYS):
                    await _sleep(_POLL_DELAYS[attempt])
    except ResponseTooLargeError as err:
        logger.warning(
            "Skatteetaten Skattekort GET %s response exceeded %d bytes",
            endpoint_template,
            err.max_bytes,
        )
        raise SkatteetatenSkattekortError(
            "Svaret fra Skatteetatens tjeneste for skattekort var for stort.",
            status_code=502,
        ) from err
    except httpx.HTTPError as err:
        logger.warning(
            "Skatteetaten Skattekort GET %s transport error: %s",
            endpoint_template,
            type(err).__name__,
        )
        raise SkatteetatenSkattekortError(
            "Klarte ikke å hente bestilte skattekort fra Skatteetaten."
        ) from err

    if response is None or response.status_code == 204:
        logger.warning(
            "Skatteetaten Skattekort GET %s still pending (HTTP 204) after %d polls",
            endpoint_template,
            len(_POLL_DELAYS) + 1,
        )
        raise SkatteetatenSkattekortError(
            "Skatteetaten bruker litt tid på å klargjøre skattekortene. Prøv igjen om et øyeblikk.",
            status_code=504,
            code="SKATTEKORT_TIMEOUT",
        )

    if not (200 <= response.status_code < 300):
        raise _parse_and_log_error(response, method="GET", endpoint_template=endpoint_template)

    try:
        payload: Any = _parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        logger.warning(
            "Skatteetaten Skattekort GET %s returned unreadable JSON (HTTP %d)",
            endpoint_template,
            response.status_code,
        )
        raise SkatteetatenSkattekortError(
            "Uventet svar fra Skatteetaten ved henting av skattekort.",
            status_code=response.status_code,
        ) from err

    return _parse_cards(payload, default_year=year, orgnr=orgnr, primary_by_fnr=primary_by_fnr)


async def fetch_skattekort_for_employees(
    token: str,
    *,
    orgnr: str,
    year: int,
    fnrs: list[str],
    contact_email: str | None = None,
    primary_by_fnr: Mapping[str, bool] | None = None,
    settings: Settings | None = None,
) -> tuple[FetchedTaxCard, ...]:
    """Order, poll, and parse electronic tax cards (chunked to 1 000 fnrs/order)."""
    non_empty = [raw.strip() for raw in fnrs if raw.strip()]
    if not non_empty:
        return ()

    deduped: list[str] = []
    seen: set[str] = set()
    for cleaned in non_empty:
        if _FNR_RE.fullmatch(cleaned) and cleaned not in seen:
            seen.add(cleaned)
            deduped.append(cleaned)
    if not deduped:
        raise SkatteetatenSkattekortError(
            "Ingen gyldige 11-sifrede fødselsnumre å bestille skattekort for."
        )

    all_cards: list[FetchedTaxCard] = []
    for offset in range(0, len(deduped), MAX_FNRS_PER_ORDER):
        chunk = deduped[offset : offset + MAX_FNRS_PER_ORDER]
        order = await order_skattekort(
            token,
            orgnr=orgnr,
            year=year,
            fnrs=chunk,
            contact_email=contact_email,
            settings=settings,
        )
        if order.cards:
            all_cards.extend(order.cards)
            continue
        batch_cards = await fetch_skattekort_batch(
            token,
            bestillingsreferanse=order.bestillingsreferanse,
            year=year,
            orgnr=orgnr,
            primary_by_fnr=primary_by_fnr,
            settings=settings,
        )
        all_cards.extend(batch_cards)
    return tuple(all_cards)
