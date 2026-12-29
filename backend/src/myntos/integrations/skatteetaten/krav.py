"""Skatteetaten Krav og betalinger API HTTP client (``regnskapssystem``).

Fetches a company's open claims, payments and refunds from Skatteetaten using
Maskinporten + Altinn 3 systembruker (:data:`SCOPE`, Altinn resource
``ske-krav-og-betalinger``). Follows version 1.5.0 of the published spec:
``skatteetaten.github.io/api-dokumentasjon/api/kravogbetalinger``.

The API has its own host and four endpoints under
``/{rettighetspakke}/{norskidentifikator}/``:

- ``aapnekrav``: claims with something left to pay, and payments not yet placed
  on a claim, as they stand now. Takes no dates.
- ``krav``: every claim in a period of at most one year.
- ``innbetalinger`` and ``utbetalinger``: payments in the same kind of period.

**An answer is only empty when Skatteetaten says so.** A company that reads
«nothing outstanding» may let a claim go to collection, so the only two ways to
an empty list are a readable HTTP 200 without rows and HTTP 404 with the code
:data:`NOTHING_FOUND_CODE`. Any other 404 (an unknown address, an unknown
identifier) is an error. A 200 can also be incomplete: ``skjermet`` hides
claims, ``feilmelding`` says a source was down, and a row may be unreadable.
Each of those becomes a :class:`Mangel`, never a missing row nobody hears about.

Amounts are :class:`~decimal.Decimal` from the first byte
(``json.loads(..., parse_float=Decimal)``). Identifiers of persons, names of
account owners and the upstream error texts are neither returned nor logged.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

import httpx

from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.i18n import current_language
from myntos.integrations._http_safety import scrub_fnr_text
from myntos.integrations.skatteetaten._common import (
    ParsedErrorPayload,
    ResponseTooLargeError,
    parse_error_payload,
    parse_json_decimal,
    resolve_dedicated_base_url,
    safe_correlation_id,
    safe_error_code,
    send_bounded_request,
    strip_control_chars,
)
from myntos.integrations.skatteetaten._common import clean_text as _clean_text
from myntos.integrations.skatteetaten._common import parse_iso_date as _parse_date

logger = logging.getLogger(__name__)

SCOPE = "skatteetaten:kravogbetalinger"
RETTIGHETSPAKKE = "regnskapssystem"
PROD_BASE_URL = "https://kravogbetalinger.api.skatteetaten.no/v1"
TEST_BASE_URL = "https://kravogbetalinger.api.skatteetaten-test.no/v1"
_HOST_MARKER = "kravogbetalinger"
_HTTP_TIMEOUT = httpx.Timeout(20.0, connect=8.0)
_MAX_KRAV_RESPONSE_BYTES = 10 * 1024 * 1024
_TWO_PLACES = Decimal("0.01")
_ZERO = Decimal("0.00")

# The only 404 that means «nothing registered for this company and period».
# KB-009 is also a 404 and means that the identifier was not recognised.
NOTHING_FOUND_CODE = "KB-007"
UNKNOWN_IDENTIFIER_CODE = "KB-009"

# Skatteetaten answers for at most one year (365 inclusive days) per lookup.
MAX_RANGE_DAYS = 365

_AMOUNT_RE = re.compile(r"^-?[0-9]{1,15}(?:\.[0-9]+)?$")
# The spec's ``Kundeidentifikator``. A trailing hyphen is a real control
# character in a KID (modulus 11), so it is part of the number.
_KID_RE = re.compile(r"^[0-9]{1,24}-$|^[0-9]{1,25}$")
_ORGNR_RE = re.compile(r"^[0-9]{9}$")
_FNR_RE = re.compile(r"^[0-9]{11}$")
_PREFERRED_LANGUAGES = {"en": ("en", "nb", "no", "nn"), "nb": ("nb", "no", "nn")}

KravOmraade = Literal["krav", "innbetalinger", "utbetalinger"]
MangelAarsak = Literal["skjermet", "teknisk_feil", "planlagt_nedetid", "uleselig", "ikke_hentet"]


def _client() -> httpx.AsyncClient:
    """HTTP client seam so tests can supply an ``httpx.MockTransport``."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False)


class SkatteetatenKravError(Exception):
    """Skatteetaten refused or could not answer a Krav og betalinger request."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.correlation_id = correlation_id


class SkatteetatenKravNotConfiguredError(SkatteetatenKravError):
    """Neither ``SKATTEETATEN_KRAV_API_BASE_URL`` nor ``SKATTEETATEN_API_BASE_URL`` is set."""


@dataclass(frozen=True)
class KravItem:
    """One due date of a claim, or the whole claim when its parts do not add up."""

    krav_id: str | None
    kravtype: str
    beskrivelse: str
    periode: str | None
    opprinnelig_belop: Decimal
    gjenstaaende_belop: Decimal
    renter_belop: Decimal
    # The API reports no fee of its own. Kept so readers of the field still work.
    gebyr_belop: Decimal
    forfallsdato: date | None
    kid: str | None
    kontonummer: str | None
    status: str
    # A sole proprietor's answer can hold claims on the owner as a person.
    annen_part: bool = False


@dataclass(frozen=True)
class BetalingItem:
    """One incoming or outgoing payment with Skatteetaten."""

    betaling_id: str | None
    retning: Literal["innbetaling", "utbetaling"]
    dato: date | None
    belop: Decimal
    beskrivelse: str
    kid: str | None
    kontonummer: str | None
    status: str | None


@dataclass(frozen=True)
class TilgodeItem:
    """One amount Skatteetaten holds for the company: a credit, or an unplaced payment."""

    tilgode_id: str | None
    beskrivelse: str
    belop: Decimal
    periode: str | None
    status: str | None


@dataclass(frozen=True)
class Mangel:
    """One part of the answer that is missing or incomplete, and why."""

    omraade: KravOmraade
    aarsak: MangelAarsak


@dataclass(frozen=True)
class KravOgBetalingerSnapshot:
    """Live snapshot of a company's Skatteetaten ledger (reskontro)."""

    orgnr: str
    hentet_tidspunkt: datetime
    krav: tuple[KravItem, ...]
    betalinger: tuple[BetalingItem, ...]
    tilgode: tuple[TilgodeItem, ...]
    mangler: tuple[Mangel, ...] = ()


@dataclass(frozen=True)
class KravSvar:
    """What ``aapnekrav`` or ``krav`` answered."""

    krav: tuple[KravItem, ...] = ()
    tilgode: tuple[TilgodeItem, ...] = ()
    mangler: tuple[Mangel, ...] = ()


@dataclass(frozen=True)
class BetalingSvar:
    """What ``innbetalinger`` or ``utbetalinger`` answered."""

    betalinger: tuple[BetalingItem, ...] = ()
    mangler: tuple[Mangel, ...] = ()


def is_configured(settings: Settings | None = None) -> bool:
    """Whether a Skatteetaten Krav og betalinger base URL is configured."""
    cfg = settings or get_settings()
    return bool(
        (cfg.skatteetaten_krav_api_base_url or "").strip()
        or (cfg.skatteetaten_api_base_url or "").strip()
    )


def base_url(settings: Settings | None = None) -> str:
    """Resolve Skatteetaten's Krav og betalinger base URL (production or test)."""
    cfg = settings or get_settings()
    resolved = resolve_dedicated_base_url(
        explicit_override=cfg.skatteetaten_krav_api_base_url,
        general_api_url=cfg.skatteetaten_api_base_url,
        host_marker=_HOST_MARKER,
        prod_url=PROD_BASE_URL,
        test_url=TEST_BASE_URL,
    )
    if resolved is None:
        raise SkatteetatenKravNotConfiguredError(
            "Skatteetaten Krav og betalinger API er ikke konfigurert på denne installasjonen."
        )
    return resolved


# --- Reading single values ----------------------------------------------------------


def _amount(value: Any) -> Decimal | None:
    """An amount in kroner and øre, or ``None`` when it cannot be read.

    Never zero for something unreadable: zero is an answer («nothing left to
    pay»), and the caller has to be able to tell the two apart.
    """
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if len(stripped) > 64 or not _AMOUNT_RE.fullmatch(stripped):
            return None
        value = stripped
    try:
        amount = Decimal(value)
        if not amount.is_finite() or amount.adjusted() > 14 or amount.adjusted() < -15:
            return None
        return amount.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None


def _kid(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = "".join(value.split())
    return cleaned if _KID_RE.fullmatch(cleaned) else None


def _kontonummer(value: Any) -> str | None:
    """A full Norwegian account number. Skatteetaten masks private ones, which are left out."""
    if not isinstance(value, str):
        return None
    cleaned = re.sub(r"[\s.]", "", value)
    return cleaned if len(cleaned) == 11 and cleaned.isascii() and cleaned.isdigit() else None


def _own_text(nb: str, en: str) -> str:
    """Words of our own beside Skatteetaten's, in the language :func:`_spraaktekst` picks.

    Chosen here and not translated in the API layer: that translation reports
    texts it does not know, and Skatteetaten's texts must not end up in a log.
    """
    return en if current_language() == "en" else nb


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _payment_info(raw: Any) -> tuple[str | None, str | None]:
    info = _object(raw)
    return _kid(info.get("kidnummer")), _kontonummer(_object(info.get("konto")).get("kontonummer"))


def _spraaktekst(value: Any, *, max_len: int = 240) -> str | None:
    """The text of a ``MultiSpraakTekst`` in the reader's language, else Norwegian, else any."""
    entries = _object(value).get("spraakTekst")
    if not isinstance(entries, list):
        return None
    texts: dict[str, str] = {}
    for entry in entries:
        text = _clean_text(_object(entry).get("tekst"), max_len=max_len)
        if text is None:
            continue
        language = _object(entry).get("spraak")
        key = language.strip().lower()[:2] if isinstance(language, str) else ""
        texts.setdefault(key, text)
    for language in _PREFERRED_LANGUAGES.get(current_language(), _PREFERRED_LANGUAGES["nb"]):
        if language in texts:
            return texts[language]
    return next(iter(texts.values()), None)


def _periode(value: Any) -> str | None:
    """The period in words. ``aar`` is added when the text alone does not say which year."""
    period = _object(value)
    raw_year = period.get("aar")
    year = (
        str(raw_year).strip()
        if isinstance(raw_year, (str, int)) and not isinstance(raw_year, bool)
        else ""
    )
    if not re.fullmatch(r"[0-9]{4}", year):
        year = ""
    text = _spraaktekst(period.get("periodeBeskrivelse"), max_len=48) or _clean_text(
        period.get("terminTekniskNavn"), max_len=48
    )
    if text is not None:
        return text if not year or year in text else f"{text} {year}"
    if year:
        return year
    start, end = _parse_date(period.get("fraDato")), _parse_date(period.get("tilDato"))
    if start is not None and end is not None:
        return f"{start.isoformat()} – {end.isoformat()}"  # noqa: RUF001
    return None


def _is_other_party(raw: dict[str, Any], orgnr: str) -> bool:
    party = raw.get("partIdentifikator")
    if not isinstance(party, str):
        return False
    cleaned = re.sub(r"\s+", "", strip_control_chars(party))
    return bool(cleaned) and cleaned != orgnr


# --- Reading claims -----------------------------------------------------------------


@dataclass(frozen=True)
class _Forfall:
    """One due date of a claim, before it is known whether the parts add up."""

    forfallsdato: date | None
    opprinnelig: Decimal
    gjenstaaende: Decimal
    kid: str | None
    kontonummer: str | None


@dataclass(frozen=True)
class _ParsedKrav:
    rows: tuple[KravItem, ...]
    tilgode: TilgodeItem | None
    complete: bool


def _read_forfall(raw: Any) -> _Forfall | None:
    if not isinstance(raw, dict):
        return None
    opprinnelig = _amount(raw.get("opprinneligBeloep"))
    gjenstaaende = _amount(raw.get("gjenstaaendeBeloep"))
    if opprinnelig is None or gjenstaaende is None:
        return None
    kid, kontonummer = _payment_info(raw.get("betalingsinformasjon"))
    return _Forfall(
        forfallsdato=_parse_date(raw.get("forfallsdato")),
        opprinnelig=opprinnelig,
        gjenstaaende=gjenstaaende,
        kid=kid,
        kontonummer=kontonummer,
    )


def _shared[T](values: Iterable[T | None]) -> T | None:
    """The value all parts agree on, so nobody pays one part with another part's KID."""
    distinct = set(values)
    return distinct.pop() if len(distinct) == 1 else None


def _claim_status(opprinnelig: Decimal, gjenstaaende: Decimal) -> str:
    if gjenstaaende <= _ZERO:
        return "betalt"
    return "delvis_betalt" if gjenstaaende < opprinnelig else "aapen"


def _read_krav(raw: Any, *, orgnr: str) -> _ParsedKrav | None:
    """One ``Krav``. ``None`` when it cannot be read at all, so the caller says so."""
    if not isinstance(raw, dict):
        return None
    opprinnelig = _amount(raw.get("opprinneligBeloep"))
    gjenstaaende = _amount(raw.get("gjenstaaendeBeloep"))
    if opprinnelig is None or gjenstaaende is None:
        return None

    krav_id = _clean_text(raw.get("kravidentifikator"), max_len=128)
    kravtype = _clean_text(raw.get("kravtype"), max_len=80) or "krav"
    beskrivelse = _spraaktekst(raw.get("kravbeskrivelse")) or kravtype
    periode = _periode(raw.get("kravperiode"))
    if gjenstaaende < _ZERO:
        # Skatteetaten writes a credit as a claim with a negative amount.
        credit = TilgodeItem(
            tilgode_id=krav_id,
            beskrivelse=beskrivelse,
            belop=-gjenstaaende,
            periode=periode,
            status=None,
        )
        return _ParsedKrav(rows=(), tilgode=credit, complete=True)

    raw_interest = raw.get("stipulerteRenter")
    renter = _ZERO if raw_interest is None else _amount(raw_interest)
    raw_parts = raw.get("kravforfall")
    parts = [_read_forfall(part) for part in raw_parts] if isinstance(raw_parts, list) else [None]
    readable = [part for part in parts if part is not None]
    complete = (
        renter is not None
        and len(readable) == len(parts)
        and all(part.forfallsdato is not None for part in readable)
    )

    open_parts = sorted(
        (part for part in readable if part.gjenstaaende > _ZERO),
        key=lambda part: part.forfallsdato or date.max,
    )
    adds_up = sum((part.gjenstaaende for part in readable), _ZERO) == gjenstaaende and all(
        part.gjenstaaende >= _ZERO for part in readable
    )
    if not open_parts or not adds_up:
        # The claim's own amount is what is owed. The parts then only tell when.
        source = open_parts or readable
        dates = [part.forfallsdato for part in source if part.forfallsdato is not None]
        open_parts = [
            _Forfall(
                forfallsdato=min(dates, default=None),
                opprinnelig=opprinnelig,
                gjenstaaende=gjenstaaende,
                kid=_shared(part.kid for part in source),
                kontonummer=_shared(part.kontonummer for part in source),
            )
        ]

    rows = tuple(
        KravItem(
            krav_id=krav_id,
            kravtype=kravtype,
            beskrivelse=beskrivelse,
            periode=periode,
            opprinnelig_belop=part.opprinnelig,
            gjenstaaende_belop=part.gjenstaaende,
            # The interest belongs to the claim, so it is counted once.
            renter_belop=(renter or _ZERO) if index == 0 else _ZERO,
            gebyr_belop=_ZERO,
            forfallsdato=part.forfallsdato,
            kid=part.kid,
            kontonummer=part.kontonummer,
            status=_claim_status(part.opprinnelig, part.gjenstaaende),
            annen_part=_is_other_party(raw, orgnr),
        )
        for index, part in enumerate(open_parts)
    )
    return _ParsedKrav(rows=rows, tilgode=None, complete=complete)


# --- Reading payments ---------------------------------------------------------------


def _joined_descriptions(items: Any) -> str | None:
    """What a payment covered, as «Restskatt 2023/02, Forskuddsskatt»."""
    if not isinstance(items, list):
        return None
    names: list[str] = []
    for item in items:
        text = _spraaktekst(_object(item).get("kravbeskrivelse"), max_len=80)
        if text is None:
            continue
        periode = _periode(_object(item).get("kravperiode"))
        name = text if periode is None or periode in text else f"{text} {periode}"
        if name not in names:
            names.append(name)
    return ", ".join(names[:3]) or None


def _read_innbetaling(raw: Any) -> BetalingItem | None:
    if not isinstance(raw, dict):
        return None
    belop = _amount(raw.get("innbetaltBeloep"))
    dato = _parse_date(raw.get("innbetalingsdato"))
    if belop is None or dato is None:
        return None
    unplaced = _amount(raw.get("uplassertBeloep"))
    return BetalingItem(
        betaling_id=_clean_text(raw.get("innbetalingsidentifikator"), max_len=128),
        retning="innbetaling",
        dato=dato,
        belop=abs(belop),
        beskrivelse=_joined_descriptions(raw.get("plassertKrav"))
        or _own_text("Innbetaling til Skatteetaten", "Payment to Skatteetaten"),
        kid=_payment_info(raw.get("innbetaltFra"))[0],
        kontonummer=_kontonummer(_object(raw.get("mottakersKontonummer")).get("kontonummer")),
        status="uplassert" if unplaced is not None and unplaced > _ZERO else None,
    )


def _read_utbetaling(raw: Any) -> BetalingItem | None:
    if not isinstance(raw, dict):
        return None
    belop = _amount(raw.get("utbetaltBeloep"))
    dato = _parse_date(raw.get("utbetaltdato"))
    if belop is None or dato is None:
        return None
    grunnlag = _object(raw.get("grunnlagForUtbetaling"))
    kid, kontonummer = _payment_info(raw.get("betaltTil"))
    status = {"bekreftet": "bekreftet", "underUtbetaling": "under_utbetaling"}
    return BetalingItem(
        betaling_id=_clean_text(raw.get("utbetalingsidentifikator"), max_len=128),
        retning="utbetaling",
        dato=dato,
        belop=abs(belop),
        beskrivelse=_joined_descriptions(grunnlag.get("kreditKrav"))
        or _own_text("Utbetaling fra Skatteetaten", "Payment from Skatteetaten"),
        kid=kid,
        kontonummer=kontonummer,
        status=status.get(str(raw.get("utbetalingstatus"))),
    )


def _read_unplaced(raw: Any) -> tuple[TilgodeItem | None, bool]:
    """The part of a payment no claim has used yet, and whether the row could be read."""
    unplaced = _amount(_object(raw).get("uplassertBeloep"))
    if unplaced is None:
        return None, False
    if unplaced <= _ZERO:
        return None, True
    return (
        TilgodeItem(
            tilgode_id=_clean_text(raw.get("innbetalingsidentifikator"), max_len=128),
            beskrivelse=_own_text(
                "Innbetaling som ikke er plassert på et krav",
                "Payment not yet placed on a claim",
            ),
            belop=unplaced,
            periode=None,
            status="uplassert",
        ),
        True,
    )


# --- Reading whole answers ----------------------------------------------------------


def _unreadable() -> SkatteetatenKravError:
    return SkatteetatenKravError("Uventet svar fra Skatteetatens tjeneste for krav og betalinger.")


def _read_envelope(payload: Any, *, orgnr: str, omraade: KravOmraade) -> set[Mangel]:
    """Check the fields every answer must have, and collect what it says is missing.

    ``partIdentifikator`` and ``skjermet`` are required by the spec. An answer
    without them is some other JSON, for instance from a proxy, and must not be
    read as a company with no claims.
    """
    if not isinstance(payload, dict):
        raise _unreadable()
    party = payload.get("partIdentifikator")
    shielded = payload.get("skjermet")
    if (
        not isinstance(party, str)
        or not party.strip()
        or strip_control_chars(party) != party
        or not isinstance(shielded, bool)
    ):
        raise _unreadable()
    party_digits = re.sub(r"\s+", "", party)
    if party_digits != orgnr and not _FNR_RE.fullmatch(party_digits):
        logger.error("Skatteetaten Krav og betalinger answered for another organisation")
        raise _unreadable()

    missing: set[Mangel] = set()
    if shielded:
        missing.add(Mangel(omraade, "skjermet"))
    deviations = payload.get("feilmelding")
    for deviation in deviations if isinstance(deviations, list) else [deviations]:
        if deviation is None:
            continue
        planned = _object(deviation).get("avvikstype") == "planlagtNedetid"
        missing.add(Mangel(omraade, "planlagt_nedetid" if planned else "teknisk_feil"))
    return missing


def _rows(payload: dict[str, Any], key: str) -> list[Any]:
    """A list of rows. The spec lets an empty list be left out, but not be anything else."""
    rows = payload.get(key)
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise _unreadable()
    return rows


def _sorted(missing: Iterable[Mangel]) -> tuple[Mangel, ...]:
    return tuple(sorted(missing, key=lambda item: (item.omraade, item.aarsak)))


def _parse_claims(payload: Any, *, orgnr: str, claims_key: str) -> KravSvar:
    missing = _read_envelope(payload, orgnr=orgnr, omraade="krav")
    krav: list[KravItem] = []
    tilgode: list[TilgodeItem] = []
    for raw in _rows(payload, claims_key):
        parsed = _read_krav(raw, orgnr=orgnr)
        if parsed is None or not parsed.complete:
            missing.add(Mangel("krav", "uleselig"))
        if parsed is None:
            continue
        krav.extend(parsed.rows)
        if parsed.tilgode is not None:
            tilgode.append(parsed.tilgode)
    for raw in _rows(payload, "innbetalingMedUplassertBeloep"):
        unplaced, readable = _read_unplaced(raw)
        if not readable:
            missing.add(Mangel("krav", "uleselig"))
        if unplaced is not None:
            tilgode.append(unplaced)
    return KravSvar(krav=tuple(krav), tilgode=tuple(tilgode), mangler=_sorted(missing))


def parse_aapne_krav(payload: Any, *, orgnr: str) -> KravSvar:
    """Read an ``aapnekrav`` answer (``AapneKrav``)."""
    return _parse_claims(payload, orgnr=orgnr, claims_key="aapentKravMedGjenstaaendeBeloep")


def parse_alle_krav(payload: Any, *, orgnr: str) -> KravSvar:
    """Read a ``krav`` answer (``AlleKrav``), settled claims included."""
    return _parse_claims(payload, orgnr=orgnr, claims_key="krav")


def parse_innbetalinger(payload: Any, *, orgnr: str) -> BetalingSvar:
    """Read an ``innbetalinger`` answer (``Innbetalinger``)."""
    missing = _read_envelope(payload, orgnr=orgnr, omraade="innbetalinger")
    parsed = [_read_innbetaling(raw) for raw in _rows(payload, "innbetaling")]
    if None in parsed:
        missing.add(Mangel("innbetalinger", "uleselig"))
    return BetalingSvar(
        betalinger=tuple(item for item in parsed if item is not None), mangler=_sorted(missing)
    )


def parse_utbetalinger(payload: Any, *, orgnr: str) -> BetalingSvar:
    """Read an ``utbetalinger`` answer (``Utbetalinger``)."""
    missing = _read_envelope(payload, orgnr=orgnr, omraade="utbetalinger")
    parsed = [_read_utbetaling(raw) for raw in _rows(payload, "utbetaling")]
    if None in parsed:
        missing.add(Mangel("utbetalinger", "uleselig"))
    return BetalingSvar(
        betalinger=tuple(item for item in parsed if item is not None), mangler=_sorted(missing)
    )


# --- HTTP ---------------------------------------------------------------------------


def _error_from(
    response: httpx.Response,
    *,
    endpoint: str,
    parsed: ParsedErrorPayload | None = None,
    code: str | None = None,
) -> SkatteetatenKravError:
    message = f"Skatteetaten Krav og betalinger API svarte HTTP {response.status_code}."
    err_payload = parsed or parse_error_payload(response, default_message=message)
    err_code = code if parsed is not None else safe_error_code(err_payload.code)
    corr_id = safe_correlation_id(err_payload.correlation_id)
    detail_keys = ",".join(err_payload.detail_keys) if err_payload.detail_keys else "-"
    expected = response.status_code in (401, 403) or err_code == UNKNOWN_IDENTIFIER_CODE
    logger.log(
        logging.WARNING if expected else logging.ERROR,
        "Skatteetaten Krav og betalinger (%s) answered HTTP %d, code %s "
        "(correlation_id=%s, detail_keys=%s)",
        endpoint,
        response.status_code,
        err_code,
        corr_id or "-",
        detail_keys,
    )
    safe_corr = (
        scrub_fnr_text(err_payload.correlation_id, limit=64) if err_payload.correlation_id else None
    )
    return SkatteetatenKravError(
        message,
        status_code=response.status_code,
        code=err_code,
        correlation_id=safe_corr,
    )


async def _get(
    token: str,
    *,
    orgnr: str,
    endpoint: str,
    params: dict[str, str] | None = None,
    settings: Settings | None = None,
) -> Any | None:
    """GET one endpoint. ``None`` only when Skatteetaten says nothing is registered."""
    if not _ORGNR_RE.fullmatch(orgnr):
        raise SkatteetatenKravError("Krav og betalinger krever 9-sifret organisasjonsnummer.")
    url = f"{base_url(settings)}/{RETTIGHETSPAKKE}/{orgnr}/{endpoint}"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    try:
        async with _client() as client:
            response = await send_bounded_request(
                client,
                "GET",
                url,
                params=params,
                headers=headers,
                max_bytes=_MAX_KRAV_RESPONSE_BYTES,
            )
    except ResponseTooLargeError as err:
        logger.error(
            "Skatteetaten Krav og betalinger (%s) response exceeded %d bytes",
            endpoint,
            err.max_bytes,
        )
        raise SkatteetatenKravError(
            "Svaret fra Skatteetatens tjeneste for krav og betalinger var for stort.",
            status_code=502,
        ) from err
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten Krav og betalinger (%s) request failed: %s", endpoint, type(err).__name__
        )
        raise SkatteetatenKravError(
            "Klarte ikke å nå Skatteetatens tjeneste for krav og betalinger."
        ) from err

    if response.status_code != httpx.codes.OK:
        parsed = parse_error_payload(
            response,
            default_message=(
                f"Skatteetaten Krav og betalinger API svarte HTTP {response.status_code}."
            ),
        )
        code = safe_error_code(parsed.code)
        # HTTP 404 KB-007 is Skatteetaten's normal "nothing registered" answer, not an error.
        if response.status_code == httpx.codes.NOT_FOUND and code == NOTHING_FOUND_CODE:
            return None
        raise _error_from(response, endpoint=endpoint, parsed=parsed, code=code)
    try:
        # Numbers go straight to Decimal, so a float never touches an amount.
        body = parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        logger.error("Skatteetaten Krav og betalinger (%s) returned unreadable JSON", endpoint)
        raise _unreadable() from err
    if body is None:
        raise _unreadable()
    return body


def _period_params(from_date: date, to_date: date) -> dict[str, str]:
    # fraOgMed and tilOgMed are inclusive: end - 365 days through end is 366 days
    # (1 year + 1 day in a non-leap year), which Skatteetaten refuses with 400 KB-006.
    if from_date > to_date or (to_date - from_date).days + 1 > MAX_RANGE_DAYS:
        raise ValueError("Skatteetaten answers for at most one year per lookup")
    return {"fraOgMed": from_date.isoformat(), "tilOgMed": to_date.isoformat()}


async def fetch_aapne_krav(token: str, *, orgnr: str, settings: Settings | None = None) -> KravSvar:
    """GET ``/regnskapssystem/{orgnr}/aapnekrav``: what is open right now."""
    body = await _get(token, orgnr=orgnr, endpoint="aapnekrav", settings=settings)
    return KravSvar() if body is None else parse_aapne_krav(body, orgnr=orgnr)


async def fetch_alle_krav(
    token: str,
    *,
    orgnr: str,
    from_date: date,
    to_date: date,
    settings: Settings | None = None,
) -> KravSvar:
    """GET ``/regnskapssystem/{orgnr}/krav``: every claim in a period, settled ones too."""
    body = await _get(
        token,
        orgnr=orgnr,
        endpoint="krav",
        params=_period_params(from_date, to_date),
        settings=settings,
    )
    return KravSvar() if body is None else parse_alle_krav(body, orgnr=orgnr)


async def fetch_innbetalinger(
    token: str,
    *,
    orgnr: str,
    from_date: date,
    to_date: date,
    settings: Settings | None = None,
) -> BetalingSvar:
    """GET ``/regnskapssystem/{orgnr}/innbetalinger``: payments from the company."""
    body = await _get(
        token,
        orgnr=orgnr,
        endpoint="innbetalinger",
        params=_period_params(from_date, to_date),
        settings=settings,
    )
    return BetalingSvar() if body is None else parse_innbetalinger(body, orgnr=orgnr)


async def fetch_utbetalinger(
    token: str,
    *,
    orgnr: str,
    from_date: date,
    to_date: date,
    settings: Settings | None = None,
) -> BetalingSvar:
    """GET ``/regnskapssystem/{orgnr}/utbetalinger``: payments to the company."""
    body = await _get(
        token,
        orgnr=orgnr,
        endpoint="utbetalinger",
        params=_period_params(from_date, to_date),
        settings=settings,
    )
    return BetalingSvar() if body is None else parse_utbetalinger(body, orgnr=orgnr)


async def _or_missing(answer: Awaitable[BetalingSvar], omraade: KravOmraade) -> BetalingSvar:
    try:
        return await answer
    except SkatteetatenKravError:
        return BetalingSvar(mangler=(Mangel(omraade, "ikke_hentet"),))


async def fetch_krav_og_betalinger(
    token: str,
    *,
    orgnr: str,
    from_date: date,
    to_date: date,
    settings: Settings | None = None,
) -> KravOgBetalingerSnapshot:
    """The open claims as they stand now, and the payments in the period.

    The open claims are the answer people act on, so a failure there raises
    :class:`SkatteetatenKravError`. The payments are history beside it: when
    one of them fails, the snapshot is returned with that part in ``mangler``.
    """
    # Validate the period before hitting aapnekrav so invalid ranges never leave Myntos.
    _period_params(from_date, to_date)
    aapne = await fetch_aapne_krav(token, orgnr=orgnr, settings=settings)

    inn, ut = await asyncio.gather(
        _or_missing(
            fetch_innbetalinger(
                token, orgnr=orgnr, from_date=from_date, to_date=to_date, settings=settings
            ),
            "innbetalinger",
        ),
        _or_missing(
            fetch_utbetalinger(
                token, orgnr=orgnr, from_date=from_date, to_date=to_date, settings=settings
            ),
            "utbetalinger",
        ),
    )
    return KravOgBetalingerSnapshot(
        orgnr=orgnr,
        hentet_tidspunkt=utc_now(),
        krav=aapne.krav,
        betalinger=(*inn.betalinger, *ut.betalinger),
        tilgode=aapne.tilgode,
        mangler=(*aapne.mangler, *inn.mangler, *ut.mangler),
    )
