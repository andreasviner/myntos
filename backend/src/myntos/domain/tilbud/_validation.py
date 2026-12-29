"""Pure totals, content fingerprinting, and field validation for quotes (tilbud)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Final

from myntos.core.clock import oslo_today
from myntos.domain.faktura import totals as faktura_totals
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    SUPPORTED_LANGUAGES,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.service._common import _MAX_MONEY_AMOUNT
from myntos.domain.faktura.service.validation import (
    _check_decimal as _check_faktura_decimal,
)
from myntos.domain.faktura.totals import DocumentTotals
from myntos.domain.faktura.vat import clean_decimal
from myntos.domain.ledger.country import validate_country_code
from myntos.domain.ledger.errors import InvalidCountryCodeError
from myntos.domain.ledger.parties import _clean_optional_text as _clean_text
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ZERO, quantize_money
from myntos.domain.tilbud.errors import InvalidQuoteError
from myntos.domain.tilbud.models import Quote, QuoteKind, QuoteLine, QuoteStatus

_RATE_EXPONENT: Final = -6
_MONEY_EXPONENT: Final = -2


def is_expired(quote: Quote, *, today: date | None = None) -> bool:
    """Whether an open ``tilbud`` has passed its reply deadline."""
    if quote.kind is not QuoteKind.TILBUD:
        return False
    if quote.status not in (QuoteStatus.UTKAST, QuoteStatus.SENDT):
        return False
    if quote.valid_until is None:
        return False
    return quote.valid_until < (today or oslo_today())


def quote_totals(quote: Quote) -> DocumentTotals:
    """Compute VAT breakdown and totals using :mod:`myntos.domain.faktura.totals`.

    Builds transient in-memory ``SalesDocument`` and ``SalesDocumentLine`` objects
    so quote arithmetic cannot drift from draft invoice arithmetic by a single øre.
    """
    proxy_document = SalesDocument(
        reverse_charge=False,
        document_discount_rate=quote.document_discount_rate,
        document_discount_amount=quote.document_discount_amount,
    )
    proxy_lines = [
        SalesDocumentLine(
            tax_code=line.tax_code,
            tax_rate=line.tax_rate,
            net_amount=line.net_amount,
        )
        for line in quote.lines
    ]
    return faktura_totals.totals(proxy_document, proxy_lines)


def quote_content_fingerprint(quote: Quote) -> str:
    """Deterministic SHA-256 fingerprint of a quote's binding commercial content.

    Covers buyer identity, lines, quantities, unit prices, discounts, VAT codes
    and rates, document-level discounts, computed totals, currency, validity
    deadline, delivery date, intro, and terms so any edit between customer view
    and acceptance is detected reliably across SQLite and PostgreSQL.
    """
    computed = quote_totals(quote)
    payload = {
        "kind": quote.kind.value,
        "currency": "NOK",
        "language": quote.language or DEFAULT_LANGUAGE,
        "issue_date": quote.issue_date.isoformat(),
        "valid_until": quote.valid_until.isoformat() if quote.valid_until is not None else None,
        "delivery_date": (
            quote.delivery_date.isoformat() if quote.delivery_date is not None else None
        ),
        "buyer": {
            "name": quote.buyer_name,
            "orgnr": quote.buyer_orgnr,
            "address_line": quote.buyer_address_line,
            "postal_code": quote.buyer_postal_code,
            "city": quote.buyer_city,
            "country": quote.buyer_country,
            "is_business": bool(quote.buyer_is_business),
            "reference": quote.buyer_reference,
        },
        "document_discount_rate": format(clean_decimal(quote.document_discount_rate), "f"),
        "document_discount_amount": format(quantize_money(quote.document_discount_amount), "f"),
        "intro_text": quote.intro_text,
        "terms_text": quote.terms_text,
        "lines": [
            {
                "line_no": line.line_no,
                "description": line.description,
                "quantity": format(clean_decimal(line.quantity), "f"),
                "unit": line.unit,
                "unit_price": format(clean_decimal(line.unit_price), "f"),
                "discount_percent": format(clean_decimal(line.discount_percent), "f"),
                "tax_code": line.tax_code,
                "tax_rate": format(clean_decimal(line.tax_rate), "f"),
                "net_amount": format(quantize_money(line.net_amount), "f"),
                "vat_amount": format(quantize_money(line.vat_amount), "f"),
            }
            for line in sorted(quote.lines, key=lambda ln: ln.line_no)
        ],
        "totals": {
            "line_total": format(quantize_money(computed.line_total), "f"),
            "allowance_total": format(quantize_money(computed.allowance_total), "f"),
            "tax_exclusive": format(quantize_money(computed.tax_exclusive), "f"),
            "tax_total": format(quantize_money(computed.tax_total), "f"),
            "payable": format(quantize_money(computed.payable), "f"),
        },
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _clean_orgnr(value: str | None) -> str | None:
    cleaned = _clean_text(value)
    if cleaned is None:
        return None
    digits = cleaned.replace(" ", "")
    if not (len(digits) == 9 and digits.isascii() and digits.isdigit()):
        raise InvalidQuoteError("organisasjonsnummer må bestå av 9 sifre")
    return digits


def _check_decimal(value: Decimal, *, field: str, min_exponent: int) -> Decimal:
    if isinstance(value, Decimal):
        raw_exponent = value.as_tuple().exponent
        if (
            not isinstance(raw_exponent, int)
            or abs(raw_exponent) > MAX_DECIMAL_EXPONENT
            or abs(value.adjusted()) > MAX_DECIMAL_EXPONENT
        ):
            raise InvalidQuoteError(f"{field} er ikke et gyldig tall")
    return _check_faktura_decimal(
        value, field=field, min_exponent=min_exponent, error_cls=InvalidQuoteError
    )


def _validate_language(language: str) -> str:
    cleaned = language.strip().lower()
    if cleaned not in SUPPORTED_LANGUAGES:
        raise InvalidQuoteError("støttede språk er 'nb' (norsk) og 'en' (engelsk)")
    return cleaned


def _validate_dates(
    issue_date: date,
    valid_until: date | None,
    delivery_date: date | None = None,
) -> None:
    for value in (issue_date, valid_until, delivery_date):
        if value is not None and not 2000 <= value.year <= 2100:
            raise InvalidQuoteError(f"datoen {value.isoformat()} er utenfor gyldig område")
    if valid_until is not None and valid_until < issue_date:
        raise InvalidQuoteError("svarfrist (gyldig til) kan ikke være før utstedelsesdato")


def _validate_document_discount(
    rate: Decimal,
    amount: Decimal,
    *,
    lines: Sequence[QuoteLine] | None = None,
) -> tuple[Decimal, Decimal]:
    checked_rate = _check_decimal(rate, field="dokumentrabatt (%)", min_exponent=_RATE_EXPONENT)
    checked_amount = _check_decimal(
        amount, field="dokumentrabatt (kr)", min_exponent=_MONEY_EXPONENT
    )
    if not ZERO <= checked_rate <= Decimal(1):
        raise InvalidQuoteError("dokumentrabatt i prosent må være mellom 0 og 100")
    if checked_amount < ZERO:
        raise InvalidQuoteError("dokumentrabatt i kroner kan ikke være negativ")
    if checked_amount > _MAX_MONEY_AMOUNT:
        raise InvalidQuoteError("beløpet er for stort")
    if checked_rate > ZERO and checked_amount > ZERO:
        raise InvalidQuoteError(
            "velg enten prosentrabatt eller beløpsrabatt på dokumentet, ikke begge deler"
        )
    if checked_amount > ZERO and lines:
        positive_line_sum = sum(
            (line.net_amount for line in lines if line.net_amount > ZERO), start=ZERO
        )
        if checked_amount > positive_line_sum:
            raise InvalidQuoteError(
                "dokumentrabatten i kroner kan ikke være større enn linjesummen eks. mva"
            )
    return checked_rate, checked_amount


def _validate_buyer_country(value: str | None) -> str:
    if value is None or not value.strip():
        return "NO"
    try:
        return validate_country_code(value)
    except InvalidCountryCodeError as error:
        raise InvalidQuoteError(str(error)) from error
