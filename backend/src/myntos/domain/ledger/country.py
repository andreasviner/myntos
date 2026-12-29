"""ISO 3166-1 alpha-2 country code validation and display names.

Its own small module beside :mod:`myntos.domain.ledger.orgnr` and
:mod:`myntos.domain.ledger.bankkonto` because parties, sales invoices, quotes,
and outgoing ISO 20022 payment instructions all validate two-letter country
codes and must agree on the rule.
"""

from __future__ import annotations

import re

from myntos.domain.ledger.errors import InvalidCountryCodeError
from myntos.saft.codes import ISO_COUNTRY_CODES

_COUNTRY_CODE = re.compile(r"^[A-Z]{2}$")

# Display names for common trading partners on invoice and quote PDFs. Countries
# outside this map fall back cleanly to their two-letter ISO 3166-1 alpha-2 code.
_COUNTRY_NAMES_NB: dict[str, str] = {
    "NO": "Norge",
    "SE": "Sverige",
    "DK": "Danmark",
    "FI": "Finland",
    "IS": "Island",
    "DE": "Tyskland",
    "GB": "Storbritannia",
    "US": "USA",
    "NL": "Nederland",
    "BE": "Belgia",
    "FR": "Frankrike",
    "ES": "Spania",
    "IT": "Italia",
    "PL": "Polen",
    "CH": "Sveits",
    "AT": "Østerrike",
    "IE": "Irland",
    "PT": "Portugal",
    "CZ": "Tsjekkia",
    "EE": "Estland",
    "LV": "Latvia",
    "LT": "Litauen",
    "LU": "Luxembourg",
    "CA": "Canada",
    "AU": "Australia",
    "JP": "Japan",
    "SG": "Singapore",
    "CN": "Kina",
    "IN": "India",
}

_COUNTRY_NAMES_EN: dict[str, str] = {
    "NO": "Norway",
    "SE": "Sweden",
    "DK": "Denmark",
    "FI": "Finland",
    "IS": "Iceland",
    "DE": "Germany",
    "GB": "United Kingdom",
    "US": "United States",
    "NL": "Netherlands",
    "BE": "Belgium",
    "FR": "France",
    "ES": "Spain",
    "IT": "Italy",
    "PL": "Poland",
    "CH": "Switzerland",
    "AT": "Austria",
    "IE": "Ireland",
    "PT": "Portugal",
    "CZ": "Czechia",
    "EE": "Estonia",
    "LV": "Latvia",
    "LT": "Lithuania",
    "LU": "Luxembourg",
    "CA": "Canada",
    "AU": "Australia",
    "JP": "Japan",
    "SG": "Singapore",
    "CN": "China",
    "IN": "India",
}


# Reverse lookup for country names returned by external registers (for example
# Brønnøysundregistrene's ``land`` field when ``landkode`` is absent in fixtures
# or older payloads).
_COUNTRY_CODE_BY_NAME: dict[str, str] = {
    **{name.casefold(): code for code, name in _COUNTRY_NAMES_NB.items()},
    **{name.casefold(): code for code, name in _COUNTRY_NAMES_EN.items()},
    "noreg": "NO",
    "uk": "GB",
    "great britain": "GB",
    "united states of america": "US",
}


def resolve_country_code(
    code: str | None = None,
    *,
    name: str | None = None,
) -> str | None:
    """Resolve an ISO 3166-1 alpha-2 code from a code or display name, or ``None``.

    External registers like Enhetsregisteret provide both ``landkode`` (``"NO"``)
    and ``land`` (``"Norge"``). Preferring the validated two-letter code and
    falling back to known country names ensures callers never receive a display
    name where a two-letter ISO code is required.
    """
    if isinstance(code, str):
        cleaned = code.strip().upper()
        if cleaned in ISO_COUNTRY_CODES:
            return cleaned
        mapped = _COUNTRY_CODE_BY_NAME.get(cleaned.casefold())
        if mapped is not None:
            return mapped
    if isinstance(name, str):
        cleaned_name = " ".join(name.strip().split())
        if cleaned_name:
            upper_name = cleaned_name.upper()
            if upper_name in ISO_COUNTRY_CODES:
                return upper_name
            return _COUNTRY_CODE_BY_NAME.get(cleaned_name.casefold())
    return None


def validate_country_code(value: str) -> str:
    """Normalise and check a two-letter ISO 3166-1 alpha-2 country code, or raise."""
    cleaned = value.strip().upper()
    if not _COUNTRY_CODE.match(cleaned) or cleaned not in ISO_COUNTRY_CODES:
        raise InvalidCountryCodeError(
            "ugyldig landkode. Oppgi en tobokstavs ISO-landkode "
            "(for eksempel NO, SE, DE, GB eller US)"
        )
    return cleaned


def country_name(code: str, *, language: str = "nb") -> str:
    """Human-readable country label for PDFs, falling back to the ISO code."""
    cleaned = code.strip().upper()
    table = _COUNTRY_NAMES_EN if language == "en" else _COUNTRY_NAMES_NB
    return table.get(cleaned, cleaned)
