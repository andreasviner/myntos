"""Organisasjonsnummer validation.

Its own module because two things need it (the company being kept books for,
and the customers and suppliers it trades with), and neither should have to
import the other's service to get at it.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from myntos.domain.ledger.errors import CompanyOrgnrRequiredError, InvalidOrgnrError

if TYPE_CHECKING:
    from myntos.domain.ledger.models import Company

# Mod-11 weights applied to the first eight digits (Brønnøysundregistrene).
_WEIGHTS = (3, 2, 7, 6, 5, 4, 3, 2)
# Accepts bare 9 ASCII digits as well as Norwegian VAT-number spellings copied
# off invoices (e.g. "NO 999 888 777 MVA", "NO999888777", "999 888 777 MVA").
# ASCII-only so non-ASCII digits like Arabic-Indic "٩" or superscripts "³"
# cannot pass as an alternate spelling of an existing orgnr.
_ORGNR_PATTERN = re.compile(r"^(?:NO)?([0-9]{9})(?:MVA)?$", re.IGNORECASE | re.ASCII)


def require_company_orgnr(company: Company, *, feature: str) -> str:
    """Return ``company.orgnr`` or raise :class:`CompanyOrgnrRequiredError`.

    Central guard for features that legally or technically require a 9-digit
    Norwegian organisasjonsnummer (Peppol/EHF, Altinn, Skatteetaten,
    Brønnøysund, MVA-melding, skattemelding, RF-1086, årsregnskap, A-melding).
    Narrows ``company.orgnr`` from ``str | None`` to ``str`` for static typing.
    """
    if company.orgnr and len(company.orgnr) == 9:
        return company.orgnr
    raise CompanyOrgnrRequiredError(
        f"{feature} krever et 9-sifret norsk organisasjonsnummer og er ikke tilgjengelig for "
        "privatperson uten org.nr. Registrerer du foretak (ENK/AS) senere, kan du legge inn "
        "organisasjonsnummeret under Organisasjon → Selskapet."
    )


def validate_orgnr(orgnr: str) -> str:
    """Normalise and check an organisasjonsnummer, or raise.

    The check digit is verified, not just the length. An orgnr identifies a
    party on every filing this system will ever produce, and a transposed pair
    of digits is both easy to type and expensive to discover later; the mod-11
    check catches almost all of them for free.

    A remainder of 1 would demand a check digit of 10, which cannot be written
    as one digit; Brønnøysundregistrene simply never issues those numbers, so
    such an input is invalid rather than a special case.
    """
    compact = "".join(orgnr.split())
    match = _ORGNR_PATTERN.match(compact)
    if match is None:
        raise InvalidOrgnrError("organisasjonsnummer må være ni siffer")
    digits = match.group(1)
    total = sum(int(digit) * weight for digit, weight in zip(digits[:8], _WEIGHTS, strict=True))
    remainder = total % 11
    check_digit = 0 if remainder == 0 else 11 - remainder
    if check_digit == 10 or check_digit != int(digits[8]):
        raise InvalidOrgnrError("organisasjonsnummeret har feil kontrollsiffer")
    return digits
