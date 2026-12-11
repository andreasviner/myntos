"""ISO 3166-1 alpha-2 country code validation and display names.

Its own small module beside :mod:`myntos.domain.ledger.orgnr` and
:mod:`myntos.domain.ledger.bankkonto` because parties, sales invoices, quotes,
and outgoing ISO 20022 payment instructions all validate two-letter country
codes and must agree on the rule.
"""

from __future__ import annotations

import re

from myntos.domain.ledger.errors import InvalidCountryCodeError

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


def validate_country_code(value: str) -> str:
    """Normalise and check a two-letter ISO 3166-1 alpha-2 country code, or raise."""
    cleaned = value.strip().upper()
    if not _COUNTRY_CODE.match(cleaned):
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
