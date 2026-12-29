"""Payload parsers, error translation, log redaction, and failure classification for ZTL V2."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from myntos.core.clock import as_utc
from myntos.domain.bank.errors import InvalidOpenBankingRequestError, OpenBankingRemoteError
from myntos.domain.ledger.posting import ORE

from .types import (
    ZtlBankConstraint,
    ZtlErrorDetail,
    ZtlPaymentStatus,
    ZtlScaChallenge,
    logger,
)

# Known ZTL structured failure/validation codes mapped to clear Bokmål messages.
_ZTL_FAILURE_MESSAGES: dict[str, str] = {
    "INVALID_ACCOUNT": "Kontonummeret er ugyldig eller støttes ikke av banken.",
    "INVALID_BBAN": "Ugyldig norsk kontonummer (BBAN). Kontroller at alle 11 sifre stemmer.",
    "INVALID_IBAN": "Ugyldig IBAN-kontonummer. Kontroller landkode og kontrollsifre.",
    "INVALID_BIC": "Ugyldig BIC/SWIFT-kode for banken.",
    "INVALID_USER_ID": (
        "Ugyldig bruker-ID for valgt bank. Kontroller at bruker-ID-en stemmer med bankens format."
    ),
    "INVALID_ORGANIZATION_NUMBER": (
        "Ugyldig organisasjonsnummer for valgt bank. Kontroller at organisasjonsnummeret stemmer."
    ),
    "UNKNOWN_CUSTOMER": (
        "Banken fant ingen konto for oppgitt bruker-ID og organisasjonsnummer. "
        "Kontroller bruker-ID i banken og eventuelt valg av bankgren."
    ),
    "AUTHENTICATION_TEMPORARY_UNAVAILABLE": (
        "Bankens innlogging er midlertidig opptatt "
        "(ofte fordi en annen godkjenning allerede pågår). "
        "Vent et øyeblikk og prøv igjen."
    ),
    "INVALID_DUE_DATE": "Forfallsdato kan ikke ligge tilbake i tid eller være ugyldig.",
    "INVALID_KID": (
        "KID-nummeret ble avvist av banken. Kontroller at mottakerkontoen har OCR-avtale."
    ),
    "INVALID_OCR": "KID/OCR-referansen er ugyldig eller mottakerkontoen mangler OCR-avtale.",
    "OCR_NOT_SUPPORTED": (
        "Mottakerkontoen har ikke OCR-avtale for KID. Bruk vanlig melding i stedet."
    ),
    "COMPANY_ALREADY_EXISTS": "Selskapet er allerede onboardet hos ZTL.",
    "COMPANY_IS_DISABLED": (
        "Selskapet er deaktivert hos ZTL. Kontakt ZTL support for å åpne det igjen."
    ),
    "COMPANY_DISABLED_FOR_INTERNATIONAL_PAYMENTS": (
        "Utenlandsbetalinger er ikke aktivert for dette selskapet hos ZTL ennå. "
        "Start aktivering av utenlandsbetalinger først."
    ),
    "CONSENT_EXPIRED": "Banksamtykket har utløpt. Opprett et nytt samtykke med BankID.",
    "CONSENT_REVOKED": "Banksamtykket er tilbakekalt. Opprett et nytt samtykke med BankID.",
    "CONSENT_INVALID": (
        "Banksamtykket er ikke gyldig for denne operasjonen. Forny samtykket med BankID."
    ),
    "INSUFFICIENT_FUNDS": "Det er ikke tilstrekkelig dekning på kontoen for denne betalingen.",
    "WEEKEND_CLOSED": (
        "Internasjonal betalingstjeneste er stengt i helgen "
        "(fredag kl. 23:00 til mandag kl. 08:00)."
    ),
    "FX_MARKET_CLOSED": "Valutamarkedet er stengt i helgen. Prøv igjen fra mandag kl. 08:00.",
    "QUOTE_EXPIRED": "Valutakursen har utløpt. Hent en ny valutakurs før du godkjenner betalingen.",
    "INVALID_CREATION_TIME": (
        "Internasjonal betaling kan ikke opprettes i helger eller på bankhelligdager."
    ),
    "INVALID_FROM_ACCOUNT": "Avsender- og mottakerkonto kan ikke være samme kontonummer.",
    "INVALID_FROM_COUNTRY": "Avsenderland stemmer ikke med BIC-koden for avsenderbanken.",
    "INVALID_TO_ADDRESS": "En eller flere adressefelter for mottaker er ugyldige eller mangler.",
    "INVALID_TO_ACCOUNT": "Mottakers IBAN og BBAN kan ikke være identiske.",
    "INVALID_BBAN_OR_IBAN": "Oppgi enten IBAN eller BBAN for mottakerkontoen.",
    "IBAN_BIC_MISMATCH": "Oppgitt IBAN stemmer ikke overens med oppgitt BIC/SWIFT-kode.",
    "INVALID_BENEFICIARY_COUNTRY": "Mottakerlandet støttes ikke for utenlandsbetaling.",
    "INVALID_AMOUNT": "Beløpet overstiger tillatt grense for valgt valuta og forfallsdato.",
    "INVALID_QUOTE_CURRENCY_SCALE": "Ugyldig antall desimaler for valgt mottakervaluta.",
    "INVALID_CURRENCY": "Valgt valuta godtas ikke for oppgitt mottakerland.",
    "CURRENCY_PAIR_MISMATCH": "Belastningsvaluta og mottakervaluta kan ikke være identiske.",
    "INVALID_RECIPIENT_INFO": (
        "Mottakeropplysningene oppfyller ikke landspesifikke krav for valgt mottakerland."
    ),
    "INVALID_REMITTANCE_INFORMATION": "Betalingsmelding eller tilleggsinformasjon er ugyldig.",
}

_OCR_REJECTION_CODES: frozenset[str] = frozenset(
    {"INVALID_OCR", "INVALID_KID", "OCR_NOT_SUPPORTED"}
)

_MISSING_OCR_AGREEMENT_PHRASES: tuple[str, ...] = (
    "no valid ocr agreement",
    "no ocr agreement",
    "missing ocr agreement",
    "ocr agreement",
    "ocr not supported",
    "ocr is not supported",
    "does not have ocr",
    "not registered for ocr",
)

_LOG_ID_SEGMENT_RE = re.compile(r"/\d{8,14}(?=/|$)")
_LOG_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_LOG_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)
_LOG_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{8,30}\b", re.IGNORECASE)
_LOG_NUMBER_RE = re.compile(r"\b\d[\d .-]{4,}\d\b|\d{5,}")

_ZTL_USER_REFUSAL_CODES: frozenset[str] = frozenset(
    {
        "INVALID_ACCOUNT",
        "INVALID_BBAN",
        "INVALID_IBAN",
        "INVALID_BIC",
        "INVALID_USER_ID",
        "INVALID_ORGANIZATION_NUMBER",
        "UNKNOWN_CUSTOMER",
        "AUTHENTICATION_TEMPORARY_UNAVAILABLE",
        "INVALID_DUE_DATE",
        "INVALID_KID",
        "INVALID_OCR",
        "OCR_NOT_SUPPORTED",
        "COMPANY_ALREADY_EXISTS",
        "CONSENT_EXPIRED",
        "CONSENT_REVOKED",
        "CONSENT_INVALID",
        "INSUFFICIENT_FUNDS",
        "WEEKEND_CLOSED",
        "FX_MARKET_CLOSED",
        "QUOTE_EXPIRED",
        "INVALID_CREATION_TIME",
        "INVALID_FROM_ACCOUNT",
        "INVALID_FROM_COUNTRY",
        "INVALID_TO_ADDRESS",
        "INVALID_TO_ACCOUNT",
        "INVALID_BBAN_OR_IBAN",
        "IBAN_BIC_MISMATCH",
        "INVALID_BENEFICIARY_COUNTRY",
        "INVALID_AMOUNT",
        "INVALID_QUOTE_CURRENCY_SCALE",
        "INVALID_CURRENCY",
        "CURRENCY_PAIR_MISMATCH",
        "INVALID_RECIPIENT_INFO",
        "INVALID_REMITTANCE_INFORMATION",
    }
)


def _validate_https_url(raw_url: str, *, label: str) -> str:
    cleaned = raw_url.strip()
    parsed = urlparse(cleaned)
    port_valid = True
    try:
        _ = parsed.port
    except ValueError:
        port_valid = False
    if (
        not cleaned
        or "\\" in cleaned
        or not port_valid
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned)
        or parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        logger.error("ZTL returned invalid non-HTTPS URL for %s", label)
        raise OpenBankingRemoteError(f"ZTL Payment returnerte en ugyldig nettadresse for {label}")
    return cleaned


def _parse_decimal(raw: Any) -> Decimal | None:
    if raw is None or raw == "":
        return None
    try:
        dec = Decimal(str(raw))
    except InvalidOperation:
        return None
    if not dec.is_finite() or abs(dec.adjusted()) > 15:
        return None
    return dec.quantize(ORE)


def _parse_date(raw: Any) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def _parse_datetime(raw: Any) -> datetime | None:
    if not raw:
        return None
    text = str(raw).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return as_utc(datetime.fromisoformat(text))
    except ValueError:
        return None


def _parse_sca(raw: Any) -> ZtlScaChallenge | None:
    if not isinstance(raw, dict):
        return None
    sca_type = str(raw.get("type") or "").strip().lower()
    if sca_type == "redirect":
        url_raw = str(raw.get("url") or "").strip()
        if not url_raw:
            return None
        return ZtlScaChallenge(
            sca_type="redirect",
            url=_validate_https_url(url_raw, label="SCA-redirect"),
        )
    if sca_type == "qr":
        return ZtlScaChallenge(
            sca_type="qr",
            qr_image=str(raw.get("qrImage") or "") or None,
            qr_code=str(raw.get("qrCode") or "") or None,
            qr_type=str(raw.get("qrType") or "") or None,
        )
    return None


def _parse_constraint(raw: Any) -> ZtlBankConstraint | None:
    if not isinstance(raw, dict):
        return None
    return ZtlBankConstraint(
        max_basket_size=int(raw.get("maxBasketSize") or 0),
        max_information_field_length=int(raw.get("maxInformationFieldLength") or 35),
        max_unstructured_remittance_length=int(
            raw.get("maxUnstructuredRemittanceInfoLength") or 107
        ),
        cancel_sca_required=bool(raw.get("cancelSCARequired", True)),
        valid_characters_pattern=(
            str(raw["validInformationFieldCharactersPattern"])
            if raw.get("validInformationFieldCharactersPattern")
            else None
        ),
        ais_max_date_range_months=(
            int(raw["aisMaxDateRangeMonths"])
            if raw.get("aisMaxDateRangeMonths") is not None
            else None
        ),
        ais_max_date_range_note=(
            str(raw["aisMaxDateRangeNote"]) if raw.get("aisMaxDateRangeNote") else None
        ),
        max_bulk_size=(int(raw["maxBulkSize"]) if raw.get("maxBulkSize") is not None else None),
    )


def _parse_payment_status(raw: Any, *, ztl_request_id: str | None = None) -> ZtlPaymentStatus:
    if not isinstance(raw, dict):
        return ZtlPaymentStatus(
            status="Unknown",
            status_reason=None,
            status_reason_text=None,
            timestamp=None,
            ztl_request_id=ztl_request_id,
        )
    return ZtlPaymentStatus(
        status=str(raw.get("status") or "Unknown").strip(),
        status_reason=str(raw["statusReason"]).strip() if raw.get("statusReason") else None,
        status_reason_text=(
            str(raw["statusReasonText"]).strip()[:500] if raw.get("statusReasonText") else None
        ),
        timestamp=_parse_datetime(raw.get("timestamp")),
        ztl_request_id=ztl_request_id,
    )


def _parse_error_detail(response: httpx.Response) -> ZtlErrorDetail:
    ztl_req_id = response.headers.get("ztl-request-id") or response.headers.get("ztlrequestid")
    failure_code: str | None = None
    message = ""
    field_errors: list[dict[str, str]] = []
    additional_info: dict[str, Any] = {}

    try:
        body: Any = response.json()
    except (ValueError, RecursionError):
        body = None

    if isinstance(body, dict):
        if not ztl_req_id and body.get("ztlRequestId"):
            ztl_req_id = str(body["ztlRequestId"])
        elif not ztl_req_id and body.get("traceId"):
            ztl_req_id = str(body["traceId"])
        if body.get("failure"):
            failure_code = str(body["failure"]).strip()
        elif body.get("failureCode"):
            failure_code = str(body["failureCode"]).strip()
        elif body.get("code"):
            failure_code = str(body["code"]).strip()
        message = str(
            body.get("message")
            or body.get("reason")
            or body.get("detail")
            or body.get("title")
            or ""
        ).strip()
        if isinstance(body.get("additionalInformation"), dict):
            additional_info = dict(body["additionalInformation"])
        if body.get("code") and (body.get("path") or body.get("reason")):
            field_errors.append(
                {
                    "code": str(body.get("code", "")),
                    "reason": str(body.get("reason", "")),
                    "path": str(body.get("path", "")),
                }
            )
        if isinstance(body.get("errors"), list):
            for err in body["errors"]:
                if isinstance(err, dict):
                    field_errors.append(
                        {
                            "code": str(err.get("code", "")),
                            "reason": str(err.get("reason") or err.get("message") or ""),
                            "path": str(err.get("path", "")),
                        }
                    )
    elif isinstance(body, list):
        for item in body:
            if isinstance(item, dict):
                code = str(item.get("code") or "").strip()
                if not failure_code and code:
                    failure_code = code
                field_errors.append(
                    {
                        "code": code,
                        "reason": str(item.get("reason") or item.get("message") or "").strip(),
                        "path": str(item.get("path") or "").strip(),
                    }
                )

    return ZtlErrorDetail(
        http_status=response.status_code,
        failure_code=failure_code,
        ztl_request_id=ztl_req_id,
        message=message[:400],
        field_errors=tuple(field_errors),
        additional_info=additional_info,
    )


def _normalise_code(code: str | None) -> str:
    if not code:
        return ""
    upper = code.strip().upper()
    if upper in _ZTL_FAILURE_MESSAGES:
        return upper
    parts: list[str] = []
    for idx, ch in enumerate(code.strip()):
        if (
            ch.isupper()
            and idx > 0
            and (code[idx - 1].islower() or (idx + 1 < len(code) and code[idx + 1].islower()))
        ):
            parts.append("_")
        parts.append(ch.upper())
    return "".join(parts).lstrip("_").replace("__", "_")


def _detail_codes(detail: ZtlErrorDetail | None) -> set[str]:
    if detail is None:
        return set()
    codes: set[str] = set()
    top = _normalise_code(detail.failure_code)
    if top:
        codes.add(top)
    for fe in detail.field_errors:
        fe_code = _normalise_code(fe.get("code"))
        if fe_code:
            codes.add(fe_code)
    return codes


def is_ocr_rejection_detail(detail: ZtlErrorDetail | None) -> bool:
    """Return True when ZTL rejected a payment because of its KID/OCR reference."""
    return bool(_detail_codes(detail) & _OCR_REJECTION_CODES)


def is_missing_ocr_agreement_detail(detail: ZtlErrorDetail | None) -> bool:
    """Return True ONLY when ZTL/bank explicitly reports that the recipient lacks an OCR agreement.

    Narrow by design: a generic ``INVALID_KID`` / ``INVALID_OCR`` on a recipient
    that *does* hold an OCR agreement (e.g. wrong length or check digit) must
    never silently fall back to a plain text message.
    """
    if detail is None:
        return False
    codes = _detail_codes(detail)
    if "OCR_NOT_SUPPORTED" in codes:
        return True
    if not (codes & _OCR_REJECTION_CODES):
        return False
    texts = [detail.message] + [fe.get("reason", "") for fe in detail.field_errors]
    combined = " ".join(texts).lower()
    return any(phrase in combined for phrase in _MISSING_OCR_AGREEMENT_PHRASES)


def is_missing_ocr_agreement_error(err: BaseException) -> bool:
    """Return True when ``err`` carries a ZTL detail proving no OCR agreement exists."""
    detail = getattr(err, "ztl_detail", None)
    return isinstance(detail, ZtlErrorDetail) and is_missing_ocr_agreement_detail(detail)


def _lookup_failure_message(code: str | None) -> str | None:
    if not code:
        return None
    normalised = _normalise_code(code)
    return _ZTL_FAILURE_MESSAGES.get(normalised)


def _translate_field_errors(detail: ZtlErrorDetail, *, limit: int | None = None) -> list[str]:
    """Convert ZTL structured field errors into human-readable Norwegian Bokmål strings."""
    items = detail.field_errors[:limit] if limit is not None else detail.field_errors
    out: list[str] = []
    for fe in items:
        mapped = _lookup_failure_message(fe.get("code"))
        if mapped:
            msg = mapped
        elif fe.get("path") and fe.get("reason"):
            msg = f"{fe['path']}: {fe['reason']}"
        elif fe.get("reason"):
            msg = fe["reason"]
        elif fe.get("code"):
            msg = fe["code"]
        else:
            continue
        if msg not in out:
            out.append(msg)
    return out


def _redact_log_path(path: str) -> str:
    """Mask organization or account number path segments before writing to logs."""
    return _LOG_ID_SEGMENT_RE.sub("/{redacted}", path)


def _redact_log_message(message: str | None) -> str:
    """Scrub account/organization numbers, IBANs, emails, and UUIDs from ZTL error reasons."""
    if not message:
        return "none"
    cleaned = " ".join(message.split())
    if not cleaned:
        return "none"
    cleaned = _LOG_EMAIL_RE.sub("<email>", cleaned)
    cleaned = _LOG_UUID_RE.sub("<uuid>", cleaned)
    cleaned = _LOG_IBAN_RE.sub("<iban>", cleaned)
    cleaned = _LOG_NUMBER_RE.sub("<num>", cleaned)
    return cleaned[:160]


def _is_expected_user_input_refusal(detail: ZtlErrorDetail) -> bool:
    """Return True when a ZTL 4xx response is an expected end-user input or bank rule refusal.

    Keeps genuine partner/auth/upstream 4xx and 5xx failures at ERROR so /drift/
    alerts stay actionable while user typos (such as entering a national ID
    instead of a 7-character DNB corporate user ID) log at WARNING.
    """
    if detail.http_status not in (400, 409, 422):
        return False
    if detail.failure_code and detail.failure_code.upper() in _ZTL_USER_REFUSAL_CODES:
        return True
    if detail.field_errors and all(
        _lookup_failure_message(fe.get("code")) is not None for fe in detail.field_errors
    ):
        return True
    msg_lower = detail.message.lower()
    return any(
        needle in msg_lower
        for needle in (
            "invalid userid",
            "dnb requires userid",
            "private accounts are not supported",
            "unknown customer",
            "does not have an account",
            "company already exists",
        )
    )


def _is_daily_access_limit_detail(detail: ZtlErrorDetail) -> bool:
    """Return True when ZTL/bank refuses an unattended call due to PSD2 RTS daily access limits.

    PSD2 RTS Art. 36(5)(b) caps unattended account-information accesses (without
    live ``PSU-IP-Address`` / ``PSU-User-Agent`` headers) at 4 per 24-hour
    window, and banks vary in how they count calls across endpoints or rolling
    windows. ZTL surfaces this as HTTP 400 ``ACCESS_DENIED`` with ``Daily access
    limit reached without PSU presence`` (or HTTP 429 / ``ACCESS_EXCEEDED``).
    Other ``ACCESS_DENIED`` failures stay at ERROR so genuine auth or permission
    bugs remain visible.
    """
    if detail.http_status == 429:
        return True
    if detail.http_status not in (400, 403):
        return False
    code = (detail.failure_code or "").upper()
    if code in {"ACCESS_EXCEEDED", "RATE_LIMIT_EXCEEDED"}:
        return True
    if code not in {"", "ACCESS_DENIED"}:
        return False
    msg_lower = detail.message.lower()
    return (
        "daily access limit" in msg_lower
        or ("access limit" in msg_lower and "psu" in msg_lower)
        or "access_exceeded" in msg_lower
    )


def _is_company_already_exists_detail(detail: ZtlErrorDetail) -> bool:
    """Return True when a ZTL error indicates the company already exists in ZTL's registry."""
    if detail.failure_code == "COMPANY_ALREADY_EXISTS":
        return True
    msg_lower = detail.message.lower()
    return "company already exists" in msg_lower or "already exists" in msg_lower


def _friendly_ztl_error_message(detail: ZtlErrorDetail, *, action_nb: str) -> str:
    """Translate ZTL structured failure/validation codes into safe Norwegian Bokmål."""
    if _is_daily_access_limit_detail(detail):
        return (
            "Bankens daglige grense for automatiske oppdateringer uten innlogget bruker "
            "(PSD2, maks 4 per døgn) er nådd. Prøv igjen fra nettleseren din, eller vent til "
            "neste døgn."
        )

    if is_missing_ocr_agreement_detail(detail):
        return _ZTL_FAILURE_MESSAGES["OCR_NOT_SUPPORTED"]

    mapped_top = _lookup_failure_message(detail.failure_code)
    if mapped_top:
        return mapped_top

    if detail.field_errors:
        parts = _translate_field_errors(detail, limit=4)
        if parts:
            return " ".join(parts)

    msg_lower = detail.message.lower()
    if "company already exists" in msg_lower or "already exists" in msg_lower:
        return (
            "Dette organisasjonsnummeret finnes allerede i ZTLs onboarding-register "
            "(for eksempel fra en tidligere påbegynt eller avbrutt selskapsgodkjenning). "
            "Fullfør selskapsgodkjenningen hos ZTL for å koble til banken, eller kontakt "
            "kontakt@myntos.no for hjelp."
        )
    if "dnb requires userid" in msg_lower:
        return (
            "DNB Bedrift krever din 7-tegns bruker-ID (2 bokstaver og 5 siffer, "
            "f.eks. TB12345 eller TX12345), ikke fødselsnummer. Du finner den i "
            "DNB Nettbank Bedrift under navnet ditt."
        )
    if "invalid userid" in msg_lower:
        return (
            "Ugyldig bruker-ID for valgt bank. Kontroller at bruker-ID-en stemmer "
            "med bankens format."
        )
    if "private accounts are not supported" in msg_lower:
        return (
            "Privatkonto (PRIVATE) støttes ikke for denne selskapsformen eller banken. "
            "Velg «Bedriftskonto (BUSINESS)»."
        )

    safe_msg = _redact_log_message(detail.message)

    if detail.http_status == 403:
        return (
            f"ZTL Payment avviste tilgang ved {action_nb}. Kontroller at selskapet er ferdig "
            "onboardet og har rettigheten aktivert."
        )
    if detail.http_status == 404:
        return f"Fant ikke ressursen hos ZTL Payment ved {action_nb}."
    if detail.http_status == 409:
        return (
            f"Konflikt hos ZTL Payment ved {action_nb}. Hent oppdatert status før du prøver igjen."
        )
    if detail.http_status in (400, 422):
        if safe_msg != "none":
            return f"ZTL Payment avviste forespørselen ved {action_nb}: {safe_msg}"
        return (
            f"ZTL Payment avviste forespørselen ved {action_nb}. Kontroller feltene og prøv igjen."
        )
    return (
        f"Fikk ikke kontakt med ZTL Payment ved {action_nb}. "
        "Kontroller tilkobling og nøkler, og prøv igjen."
    )


_COUNTRY_CODE_RE = re.compile(r"^[A-Z]{2}$")


def _safe_country_code(country_code: str) -> str:
    """Validate an ISO 3166-1 alpha-2 country code before interpolating into a ZTL path."""
    cc = country_code.strip().upper()
    if not _COUNTRY_CODE_RE.fullmatch(cc):
        raise InvalidOpenBankingRequestError(
            "Ugyldig landkode (forventet to bokstaver, for eksempel NO eller SE)."
        )
    return cc


def _safe_path_segment(value: str, *, label: str = "identifikator") -> str:
    """Validate and percent-encode one ZTL URL path segment, blocking dot-segment traversal."""
    cleaned = value.strip()
    if (
        not cleaned
        or cleaned in {".", ".."}
        or "/" in cleaned
        or "\\" in cleaned
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned)
    ):
        raise InvalidOpenBankingRequestError(f"Ugyldig {label} for bankoppslag.")
    return quote(cleaned, safe="")
