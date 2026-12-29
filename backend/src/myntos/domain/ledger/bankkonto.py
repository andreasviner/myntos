"""Bank account number validation.

Its own module beside :mod:`myntos.domain.ledger.orgnr`, and for the same
reason: more than one thing needs it, and none of them should have to import a
service to get at it.

A Norwegian kontonummer is eleven digits whose last one is a mod-11 check digit
over the first ten, weighted 2, 3, 4, 5, 6, 7 from the right and repeating:
the same arithmetic :func:`myntos.domain.faktura.kid.mod11_check_digit` already
does, which is why it is borrowed rather than written twice.

Checking the digit matters more here than it looks. The number is printed on
every invoice and put in the ``PayeeFinancialAccount`` of every EHF file, and a
transposed pair is not discovered by the seller; it is discovered by a customer
whose payment bounced, or worse did not, weeks later. An issued salgsdokument
cannot be corrected either; the only fix is a kreditnota.

Only Norwegian account numbers are accepted. A Norwegian IBAN is written
``NO`` + two check digits + the same eleven digits, so one that is pasted in is
reduced to the account number it contains; the IBAN check digits carry no
information the mod-11 digit does not, and are dropped rather than stored. A
foreign IBAN is refused outright: we would be storing something the PDF and
the EHF cannot present correctly, and pretending otherwise is worse than saying
it is not supported yet.
"""

import re

from myntos.domain.faktura.kid import mod11_check_digit
from myntos.domain.ledger.errors import InvalidBankAccountError

# What people type between the groups: 1506.20.33158, 1506 20 33158.
_SEPARATORS = re.compile(r"[\s.\-]")
# A Norwegian IBAN prefix, which is followed by the account number itself.
_NORWEGIAN_IBAN = re.compile(r"^NO\d{2}(?=\d{11}$)", re.IGNORECASE | re.ASCII)


def validate_bank_account(value: str) -> str:
    """Normalise and check a Norwegian kontonummer, or raise.

    Returns the eleven digits without separators, the form the database column
    and the renderers expect. :func:`format_bank_account` puts the grouping back
    for display.
    """
    cleaned = _NORWEGIAN_IBAN.sub("", _SEPARATORS.sub("", value.strip()))
    if not cleaned:
        raise InvalidBankAccountError("kontonummeret er tomt")
    if len(cleaned) != 11 or not (cleaned.isascii() and cleaned.isdigit()):
        raise InvalidBankAccountError(
            "kontonummeret må være elleve siffer. Utenlandske kontonumre og IBAN "
            "utenfor Norge støttes ikke ennå"
        )
    if mod11_check_digit(cleaned[:10]) != cleaned[10]:
        raise InvalidBankAccountError(
            f"kontonummeret {format_bank_account(cleaned)} har feil kontrollsiffer. "
            f"Kontroller det mot nettbanken"
        )
    return cleaned


def format_bank_account(account: str) -> str:
    """``1506.20.33158`` -- the grouping a Norwegian reads an account number in.

    Anything that is not eleven digits is handed back untouched: this is called
    on stored values, and a stored value from before validation existed should be
    shown as it is rather than mangled into a shape it does not have.
    """
    digits = _SEPARATORS.sub("", account)
    if len(digits) != 11 or not (digits.isascii() and digits.isdigit()):
        return account
    return f"{digits[:4]}.{digits[4:6]}.{digits[6:]}"


# ISO 13616 IBAN lengths for common European and EEA jurisdictions. Countries not
# in this table still undergo the generic 15..34 length and mod-97 check.
_IBAN_LENGTHS: dict[str, int] = {
    "AT": 20,
    "BE": 16,
    "BG": 22,
    "CH": 21,
    "CY": 28,
    "CZ": 24,
    "DE": 22,
    "DK": 18,
    "EE": 20,
    "ES": 24,
    "FI": 18,
    "FO": 18,
    "FR": 27,
    "GB": 22,
    "GL": 18,
    "GR": 27,
    "HR": 21,
    "HU": 28,
    "IE": 22,
    "IS": 26,
    "IT": 27,
    "LI": 21,
    "LT": 20,
    "LU": 20,
    "LV": 21,
    "MC": 27,
    "MT": 31,
    "NL": 18,
    "NO": 15,
    "PL": 28,
    "PT": 25,
    "RO": 24,
    "SE": 24,
    "SI": 19,
    "SK": 24,
}

_IBAN_SHAPE = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$", re.ASCII)
# ISO 9362 (SWIFT/BIC): 4-letter bank code, 2-letter country code, 2-char
# location code, and an optional 3-char branch code.
_BIC_SHAPE = re.compile(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")


def _iban_mod97(iban: str) -> int:
    """ISO 7064 MOD 97-10 remainder over an already-normalised IBAN string."""
    rearranged = iban[4:] + iban[:4]
    remainder = 0
    for ch in rearranged:
        if ch.isdigit():
            remainder = (remainder * 10 + int(ch)) % 97
        else:
            code = ord(ch) - ord("A") + 10
            remainder = (remainder * 100 + code) % 97
    return remainder


def validate_iban(value: str) -> str:
    """Normalise and check an ISO 13616 IBAN (structure + mod-97), or raise.

    Returns the compact uppercase IBAN without spaces so EHF XML and storage
    never disagree on formatting.
    """
    cleaned = _SEPARATORS.sub("", value.strip()).upper()
    if not cleaned:
        raise InvalidBankAccountError("IBAN er tomt")
    if not _IBAN_SHAPE.match(cleaned):
        raise InvalidBankAccountError(
            "ugyldig IBAN-format. IBAN starter med to bokstaver for landkode, to "
            "kontrollsiffer og mellom 11 og 30 tegn (for eksempel NO9386011117947)"
        )
    country = cleaned[:2]
    expected_len = _IBAN_LENGTHS.get(country)
    if expected_len is not None and len(cleaned) != expected_len:
        raise InvalidBankAccountError(
            f"IBAN for {country} må ha {expected_len} tegn, men fikk {len(cleaned)}"
        )
    if _iban_mod97(cleaned) != 1:
        raise InvalidBankAccountError(
            f"IBAN {format_iban(cleaned)} har feil kontrollsiffer (mod-97). "
            "Kontroller det mot nettbanken"
        )
    return cleaned


def format_iban(iban: str) -> str:
    """Format a compact IBAN in groups of four characters for display on PDFs."""
    cleaned = _SEPARATORS.sub("", iban.strip()).upper()
    if not _IBAN_SHAPE.match(cleaned):
        return iban
    return " ".join(cleaned[i : i + 4] for i in range(0, len(cleaned), 4))


def validate_bic(value: str) -> str:
    """Normalise and check an ISO 9362 BIC/SWIFT code (8 or 11 chars), or raise."""
    cleaned = _SEPARATORS.sub("", value.strip()).upper()
    if not cleaned:
        raise InvalidBankAccountError("BIC/SWIFT er tomt")
    if not _BIC_SHAPE.match(cleaned):
        raise InvalidBankAccountError(
            "ugyldig BIC/SWIFT-kode. Koden må være 8 eller 11 tegn "
            "(for eksempel DNBANOKK eller DNBANOKKXXX)"
        )
    return cleaned


_EXTERNAL_REF_RE = re.compile(r"^[A-Za-z0-9._/\- ]{1,64}$")
_IBAN_PREFIX_RE = re.compile(r"^[A-Z]{2}\d{2}", re.ASCII)


def validate_external_account(
    value: str,
    *,
    account_kind: str,
    iban: str | None = None,
    label: str | None = None,
    fallback_code: str | None = None,
) -> tuple[str, str | None]:
    """Validate and normalise a non-Norwegian bank, brokerage, or other cash account.

    Returns ``(stored_account_ref, normalised_iban)``.

    - For ``utenlandsk_bank``: accepts an ISO 13616 IBAN (in ``iban`` or directly
      in ``account``, checked with mod-97) or a clean foreign account number/reference.
    - For ``aksjemegler`` (e.g. Nordnet, DNB Markets, Pareto, IBKR) and ``annet``
      (e.g. PayPal, Wise, client deposit): accepts a depot/account number (1..64
      characters) or falls back to ``fallback_code`` (the auto-allocated ``1960``-
      series GL account number) when a descriptive ``label`` is provided.
    """
    raw_value = value.strip()
    raw_iban = (iban or "").strip()
    normalised_iban = validate_iban(raw_iban) if raw_iban else None

    if account_kind == "utenlandsk_bank":
        if not raw_value:
            if normalised_iban is not None:
                return normalised_iban, normalised_iban
            raise InvalidBankAccountError("utenlandsk bankkonto må ha et IBAN eller kontonummer")
        compact = _SEPARATORS.sub("", raw_value).upper()
        if _IBAN_PREFIX_RE.match(compact) and len(compact) >= 15:
            checked_iban = validate_iban(compact)
            if normalised_iban is not None and normalised_iban != checked_iban:
                raise InvalidBankAccountError(
                    "kontonummeret og IBAN-feltet inneholder to ulike IBAN-numre. "
                    "Oppgi samme IBAN, eller la det ene feltet stå tomt"
                )
            return checked_iban, checked_iban
        if not _EXTERNAL_REF_RE.match(raw_value) or len(compact) < 3:
            raise InvalidBankAccountError(
                "kontonummeret for utenlandsk bankkonto må være et gyldig IBAN eller "
                "et kontonummer på minst 3 tegn"
            )
        return raw_value[:64], normalised_iban

    # aksjemegler / annet
    if not raw_value:
        if (label or "").strip() and fallback_code:
            return fallback_code, normalised_iban
        raise InvalidBankAccountError(
            "oppgi enten et kontonummer/depotnummer eller et navn på kontoen "
            "(for eksempel «Nordnet Aksje- og fondskonto»)"
        )
    compact = _SEPARATORS.sub("", raw_value)
    if len(compact) == 11 and compact.isascii() and compact.isdigit():
        # Preserve clean 11-digit formatting when a broker provides a Norwegian
        # BBAN deposit account (such as Nordnet's deposit account).
        return compact, normalised_iban
    if not _EXTERNAL_REF_RE.match(raw_value):
        raise InvalidBankAccountError(
            "kontonummer/referanse kan bare inneholde bokstaver, sifre, punktum, "
            "bindestrek, skråstrek og mellomrom (maks 64 tegn)"
        )
    return raw_value[:64], normalised_iban
