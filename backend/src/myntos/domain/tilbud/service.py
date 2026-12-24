"""CRUD, lifecycle transitions, exact Decimal totals, and invoice conversion for quotes.

Quotes (``tilbud``) and order confirmations (``ordrebekreftelse``) post nothing
to the general ledger. Converting a quote calls
:func:`myntos.domain.faktura.service.create_draft`, producing a normal draft
:class:`~myntos.domain.faktura.models.SalesDocument` that the user still reviews
and issues on ``/faktura/``.
"""

from __future__ import annotations

import enum
import hashlib
import hmac
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import Select, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura import totals as faktura_totals
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    MAX_INVOICE_NOTE_LENGTH,
    SUPPORTED_LANGUAGES,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.service import LineInput as FakturaLineInput
from myntos.domain.faktura.totals import DocumentTotals
from myntos.domain.faktura.vat import clean_decimal
from myntos.domain.ledger import kontoplan, posting, vatstatus
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.chart import EXEMPT_SALES_ACCOUNT
from myntos.domain.ledger.country import validate_country_code
from myntos.domain.ledger.errors import InvalidCountryCodeError
from myntos.domain.ledger.models import Account, AccountType, Company, Party, PartyType, TaxCode
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.produkter import service as produkt_service
from myntos.domain.tilbud.errors import (
    InvalidQuoteError,
    InvalidQuoteTransitionError,
    QuoteAlreadyInvoicedError,
    QuoteNotDeletableError,
    QuoteNotEditableError,
    QuoteNotFoundError,
)
from myntos.domain.tilbud.models import Quote, QuoteKind, QuoteLine, QuoteStatus

_OSLO: Final = ZoneInfo("Europe/Oslo")

_QUANTITY_EXPONENT: Final = -6
_PRICE_EXPONENT: Final = -4
_DISCOUNT_PERCENT_EXPONENT: Final = -4
_RATE_EXPONENT: Final = -6
_MONEY_EXPONENT: Final = -2
_QUOTE_PREFIX: Final = "T-"
_MAX_NUMBER_RETRIES: Final = 5


class _UnsetType:
    pass


UNSET: Final[_UnsetType] = _UnsetType()


class QuoteStatusAction(enum.StrEnum):
    """Lifecycle actions accepted by ``POST .../tilbud/{quote_id}/status``."""

    UTKAST = "utkast"
    SENDT = "sendt"
    AKSEPTERT = "akseptert"
    AVSLATT = "avslatt"
    UTLOPT = "utlopt"
    ORDREBEKREFTELSE = "ordrebekreftelse"


@dataclass(frozen=True)
class QuoteLineInput:
    """One quote line supplied by the caller before pricing and VAT computation."""

    description: str
    quantity: Decimal
    unit_price: Decimal
    tax_code: str
    unit: str = "stk"
    discount_percent: Decimal = ZERO
    income_account_number: str | None = None
    product_id: int | None = None


def today_in_norway() -> date:
    """Current calendar date in Norway (Europe/Oslo)."""
    return utc_now().astimezone(_OSLO).date()


def is_expired(quote: Quote, *, today: date | None = None) -> bool:
    """Whether an open ``tilbud`` has passed its reply deadline."""
    if quote.kind is not QuoteKind.TILBUD:
        return False
    if quote.status not in (QuoteStatus.UTKAST, QuoteStatus.SENDT):
        return False
    if quote.valid_until is None:
        return False
    return quote.valid_until < (today or today_in_norway())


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


def _quote_query() -> Select[tuple[Quote]]:
    return select(Quote).options(
        selectinload(Quote.lines),
        selectinload(Quote.party),
    )


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _clean_orgnr(value: str | None) -> str | None:
    cleaned = _clean_text(value)
    if cleaned is None:
        return None
    digits = cleaned.replace(" ", "")
    if not (len(digits) == 9 and digits.isdigit()):
        raise InvalidQuoteError("organisasjonsnummer må bestå av 9 sifre")
    return digits


def _check_decimal(value: Decimal, *, field: str, min_exponent: int) -> Decimal:
    if not isinstance(value, Decimal):  # pragma: no cover - pydantic coerces first
        raise InvalidQuoteError(f"{field} må være et tall")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int):
        raise InvalidQuoteError(f"{field} er ikke et gyldig tall")
    if exponent < min_exponent:
        raise InvalidQuoteError(f"{field} har for mange desimaler")
    return value


def _validate_language(language: str) -> str:
    cleaned = language.strip().lower()
    if cleaned not in SUPPORTED_LANGUAGES:
        raise InvalidQuoteError("støttede språk er 'nb' (norsk) og 'en' (engelsk)")
    return cleaned


def _validate_dates(issue_date: date, valid_until: date | None) -> None:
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


async def _next_quote_number(db: AsyncSession, company: Company) -> str:
    """Return the next sequential ``T-<n>`` quote number for ``company``."""
    existing = await db.scalars(select(Quote.quote_number).where(Quote.company_id == company.id))
    highest = 0
    for number in existing:
        raw = number.removeprefix(_QUOTE_PREFIX) if number.startswith(_QUOTE_PREFIX) else number
        if raw.isdigit():
            highest = max(highest, int(raw))
    return f"{_QUOTE_PREFIX}{highest + 1}"


async def _rate_for(db: AsyncSession, company: Company, tax_code: str, on: date) -> Decimal:
    tax = await db.scalar(
        select(TaxCode)
        .where(TaxCode.company_id == company.id, TaxCode.code == tax_code)
        .options(selectinload(TaxCode.rates))
    )
    if tax is None:
        raise InvalidQuoteError(f"mva-koden {tax_code!r} finnes ikke for dette selskapet")
    return posting.rate_on(tax, on)


async def _validate_income_account(db: AsyncSession, company: Company, account_number: str) -> str:
    cleaned = account_number.strip()
    if not cleaned:
        raise InvalidQuoteError("salgskonto mangler")
    account = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == cleaned)
    )
    if account is None and cleaned == EXEMPT_SALES_ACCOUNT:
        account = await kontoplan.ensure_seeded_account(
            db, company=company, number=EXEMPT_SALES_ACCOUNT
        )
    if account is None:
        raise InvalidQuoteError(f"salgskonto {cleaned} finnes ikke i selskapets kontoplan")
    if account.account_type is not AccountType.INNTEKT:
        raise InvalidQuoteError(f"konto {cleaned} er ikke en inntektskonto (klasse 3)")
    return cleaned


async def _build_lines(
    db: AsyncSession,
    company: Company,
    inputs: Sequence[QuoteLineInput],
    *,
    priced_on: date,
) -> list[QuoteLine]:
    lines: list[QuoteLine] = []
    for index, item in enumerate(inputs, start=1):
        description = item.description.strip()
        if not description:
            raise InvalidQuoteError("linjebeskrivelsen kan ikke være tom")
        unit = item.unit.strip()
        if not unit:
            raise InvalidQuoteError("enheten kan ikke være tom")
        option = SALES_TAX_OPTIONS_BY_CODE.get(item.tax_code)
        if option is None:
            raise InvalidQuoteError(
                f"mva-koden {item.tax_code!r} kan ikke brukes på tilbud eller ordrebekreftelse"
            )
        # Unregistered businesses (and private individuals) may not quote VAT
        # (merverdiavgiftsloven § 15-11 / § 15-14).
        allowed = vatstatus.allowed_tax_codes_on(company, priced_on)
        if allowed is not None and item.tax_code not in allowed:
            reason = vatstatus.code_refusal_reason(company, item.tax_code, priced_on)
            raise InvalidQuoteError(reason)
        quantity = _check_decimal(item.quantity, field="antall", min_exponent=_QUANTITY_EXPONENT)
        if quantity <= ZERO:
            raise InvalidQuoteError("antallet må være større enn null")
        unit_price = _check_decimal(item.unit_price, field="pris", min_exponent=_PRICE_EXPONENT)
        if unit_price < ZERO:
            raise InvalidQuoteError("prisen kan ikke være negativ")
        discount_percent = _check_decimal(
            item.discount_percent,
            field="linjerabatt (%)",
            min_exponent=_DISCOUNT_PERCENT_EXPONENT,
        )
        if not ZERO <= discount_percent <= Decimal(100):
            raise InvalidQuoteError("linjerabatten må være mellom 0 og 100 prosent")

        product_id: int | None = None
        if item.product_id is not None:
            # Verify the referenced product belongs to this company so a sibling
            # company's product id can never be attached.
            product = await produkt_service.get_product(
                db, company=company, product_id=item.product_id
            )
            product_id = product.id

        income_account = option.income_account
        if item.income_account_number is not None and item.income_account_number.strip():
            income_account = await _validate_income_account(db, company, item.income_account_number)

        rate = await _rate_for(db, company, item.tax_code, priced_on)
        discount_rate = discount_percent / Decimal(100)
        net = faktura_totals.line_net(
            quantity=quantity, unit_price=unit_price, discount_rate=discount_rate
        )
        lines.append(
            QuoteLine(
                company_id=company.id,
                line_no=index,
                product_id=product_id,
                description=description,
                quantity=quantity,
                unit=unit,
                unit_price=unit_price,
                discount_percent=discount_percent,
                tax_code=item.tax_code,
                tax_rate=rate,
                income_account_number=income_account,
                net_amount=net,
                vat_amount=posting.compute_tax(net, rate),
            )
        )
    return lines


def _validate_buyer_country(value: str | None) -> str:
    if value is None or not value.strip():
        return "NO"
    try:
        return validate_country_code(value)
    except InvalidCountryCodeError as error:
        raise InvalidQuoteError(str(error)) from error


def _is_quote_number_collision(error: IntegrityError) -> bool:
    raw = str(getattr(error, "orig", error)).lower()
    return (
        "uq_quote_company_id" in raw
        or "uq_quote_company_number" in raw
        or ("quote_number" in raw and ("unique" in raw or "duplicate" in raw))
    )


def _clone_lines(lines: Sequence[QuoteLine]) -> list[QuoteLine]:
    return [
        QuoteLine(
            company_id=line.company_id,
            line_no=line.line_no,
            product_id=line.product_id,
            description=line.description,
            quantity=line.quantity,
            unit=line.unit,
            unit_price=line.unit_price,
            discount_percent=line.discount_percent,
            tax_code=line.tax_code,
            tax_rate=line.tax_rate,
            income_account_number=line.income_account_number,
            net_amount=line.net_amount,
            vat_amount=line.vat_amount,
        )
        for line in lines
    ]


def _resolved_party_is_business(party: Party) -> bool:
    """Resolve ``buyer_is_business`` for a saved customer party.

    Customers with a 9-digit Norwegian orgnr are always businesses; otherwise
    honor explicit ``Party.is_business`` (``False`` for private consumers) and
    default to ``True`` when unset so B2B checks are never bypassed silently.
    """
    if party.orgnr:
        return True
    if party.is_business is not None:
        return bool(party.is_business)
    return True


def _snapshot_buyer(
    quote: Quote,
    party: Party,
    *,
    buyer_is_business: bool | None = None,
) -> None:
    quote.party_id = party.id
    quote.buyer_name = party.name
    quote.buyer_orgnr = party.orgnr
    quote.buyer_address_line = party.address_line
    quote.buyer_postal_code = party.postal_code
    quote.buyer_city = party.city
    quote.buyer_country = party.country
    quote.buyer_is_business = (
        _resolved_party_is_business(party) if buyer_is_business is None else bool(buyer_is_business)
    )


async def list_quotes(
    db: AsyncSession,
    *,
    company: Company,
    status: QuoteStatus | None = None,
    kind: QuoteKind | None = None,
    search: str | None = None,
    today: date | None = None,
) -> list[Quote]:
    """List quotes and order confirmations for ``company``, newest first."""
    query = _quote_query().where(Quote.company_id == company.id)
    if kind is not None:
        query = query.where(Quote.kind == kind)
    if status is QuoteStatus.UTLOPT:
        ref_day = today or today_in_norway()
        query = query.where(
            or_(
                Quote.status == QuoteStatus.UTLOPT,
                (
                    (Quote.kind == QuoteKind.TILBUD)
                    & Quote.status.in_((QuoteStatus.UTKAST, QuoteStatus.SENDT))
                    & Quote.valid_until.is_not(None)
                    & (Quote.valid_until < ref_day)
                ),
            )
        )
    elif status is not None:
        query = query.where(Quote.status == status)
    term = _clean_text(search)
    if term is not None:
        pattern = f"%{term}%"
        query = query.where(
            or_(
                Quote.quote_number.ilike(pattern),
                Quote.buyer_name.ilike(pattern),
                Quote.buyer_orgnr.ilike(pattern),
                Quote.buyer_reference.ilike(pattern),
                Quote.intro_text.ilike(pattern),
            )
        )
    result = await db.scalars(query.order_by(Quote.id.desc()))
    return list(result)


async def get_quote(db: AsyncSession, *, company: Company, quote_id: int) -> Quote:
    """Fetch one quote or order confirmation strictly scoped to ``company``."""
    quote = await db.scalar(
        _quote_query().where(Quote.id == quote_id, Quote.company_id == company.id)
    )
    if quote is None:
        raise QuoteNotFoundError("finner ikke tilbudet")
    return quote


async def create_quote(
    db: AsyncSession,
    *,
    company: Company,
    kind: QuoteKind = QuoteKind.TILBUD,
    party_id: int | None = None,
    buyer_name: str | None = None,
    buyer_orgnr: str | None = None,
    buyer_address_line: str | None = None,
    buyer_postal_code: str | None = None,
    buyer_city: str | None = None,
    buyer_country: str | None = None,
    buyer_is_business: bool | None = None,
    buyer_reference: str | None = None,
    issue_date: date | None = None,
    valid_until: date | None = None,
    delivery_date: date | None = None,
    language: str | None = None,
    document_discount_rate: Decimal = ZERO,
    document_discount_amount: Decimal = ZERO,
    intro_text: str | None = None,
    terms_text: str | None = None,
    lines: Sequence[QuoteLineInput] = (),
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> Quote:
    """Create a new draft quote or order confirmation."""
    resolved_issue_date = issue_date or today or today_in_norway()
    _validate_dates(resolved_issue_date, valid_until)

    chosen_party: Party | None = None
    if party_id is not None:
        chosen_party = await party_service.get_party(db, company=company, party_pk=party_id)
        if chosen_party.party_type is not PartyType.KUNDE:
            raise InvalidQuoteError("tilbud og ordrebekreftelse kan bare stiles til en kunde")

    cleaned_buyer_name = (buyer_name or "").strip()
    if chosen_party is None and not cleaned_buyer_name:
        raise InvalidQuoteError("kundenavn mangler")

    resolved_language = _validate_language(
        language
        if language is not None
        else (
            chosen_party.invoice_language
            if chosen_party is not None and chosen_party.invoice_language
            else DEFAULT_LANGUAGE
        )
    )

    built_lines = await _build_lines(
        db, company, lines, priced_on=delivery_date or resolved_issue_date
    )
    checked_rate, checked_amount = _validate_document_discount(
        document_discount_rate, document_discount_amount, lines=built_lines
    )

    cleaned_buyer_orgnr = _clean_orgnr(buyer_orgnr) if chosen_party is None else None
    cleaned_buyer_address = _clean_text(buyer_address_line) if chosen_party is None else None
    cleaned_buyer_postal = _clean_text(buyer_postal_code) if chosen_party is None else None
    cleaned_buyer_city = _clean_text(buyer_city) if chosen_party is None else None
    cleaned_buyer_country = _validate_buyer_country(buyer_country) if chosen_party is None else "NO"
    resolved_manual_business = True if buyer_is_business is None else bool(buyer_is_business)
    cleaned_buyer_ref = _clean_text(buyer_reference)
    cleaned_intro = _clean_text(intro_text)
    cleaned_terms = _clean_text(terms_text)

    # Serialize per-company quote number assignment on PostgreSQL via FOR UPDATE
    # on the Company row, with a savepoint retry loop as a SQLite/race backstop.
    await db.scalar(select(Company.id).where(Company.id == company.id).with_for_update())

    now = utc_now()
    for attempt in range(_MAX_NUMBER_RETRIES):
        quote_number = await _next_quote_number(db, company)
        quote = Quote(
            company_id=company.id,
            quote_number=quote_number,
            kind=kind,
            status=QuoteStatus.UTKAST,
            buyer_name=cleaned_buyer_name,
            buyer_is_business=resolved_manual_business,
            buyer_reference=cleaned_buyer_ref,
            issue_date=resolved_issue_date,
            valid_until=valid_until,
            delivery_date=delivery_date,
            language=resolved_language,
            document_discount_rate=checked_rate,
            document_discount_amount=checked_amount,
            intro_text=cleaned_intro,
            terms_text=cleaned_terms,
            created_by_user_id=created_by_user_id,
            created_at=now,
            updated_at=now,
        )
        if chosen_party is not None:
            _snapshot_buyer(quote, chosen_party, buyer_is_business=buyer_is_business)
        else:
            quote.buyer_orgnr = cleaned_buyer_orgnr
            quote.buyer_address_line = cleaned_buyer_address
            quote.buyer_postal_code = cleaned_buyer_postal
            quote.buyer_city = cleaned_buyer_city
            quote.buyer_country = cleaned_buyer_country

        quote.lines = built_lines if attempt == 0 else _clone_lines(built_lines)
        try:
            async with db.begin_nested():
                db.add(quote)
                await db.flush()
            return quote
        except IntegrityError as error:
            if not _is_quote_number_collision(error) or attempt == _MAX_NUMBER_RETRIES - 1:
                raise
    raise AssertionError("unreachable")  # pragma: no cover


async def update_quote(
    db: AsyncSession,
    *,
    company: Company,
    quote_id: int,
    kind: QuoteKind | _UnsetType = UNSET,
    party_id: int | _UnsetType | None = UNSET,
    buyer_name: str | _UnsetType | None = UNSET,
    buyer_orgnr: str | _UnsetType | None = UNSET,
    buyer_address_line: str | _UnsetType | None = UNSET,
    buyer_postal_code: str | _UnsetType | None = UNSET,
    buyer_city: str | _UnsetType | None = UNSET,
    buyer_country: str | _UnsetType | None = UNSET,
    buyer_is_business: bool | _UnsetType = UNSET,
    buyer_reference: str | _UnsetType | None = UNSET,
    issue_date: date | _UnsetType = UNSET,
    valid_until: date | _UnsetType | None = UNSET,
    delivery_date: date | _UnsetType | None = UNSET,
    language: str | _UnsetType = UNSET,
    document_discount_rate: Decimal | _UnsetType = UNSET,
    document_discount_amount: Decimal | _UnsetType = UNSET,
    intro_text: str | _UnsetType | None = UNSET,
    terms_text: str | _UnsetType | None = UNSET,
    lines: Sequence[QuoteLineInput] | _UnsetType = UNSET,
    today: date | None = None,
) -> Quote:
    """Update an existing quote or order confirmation. Refused once accepted or invoiced."""
    quote = await get_quote(db, company=company, quote_id=quote_id)
    if quote.status is QuoteStatus.FAKTURERT:
        raise QuoteNotEditableError("et tilbud som er omgjort til faktura kan ikke endres")
    if quote.status is QuoteStatus.AKSEPTERT:
        raise QuoteNotEditableError(
            "et akseptert tilbud kan ikke endres. Opprett et nytt tilbud dersom vilkår eller "
            "priser skal endres"
        )

    if not isinstance(kind, _UnsetType):
        quote.kind = kind

    if not isinstance(party_id, _UnsetType):
        if party_id is not None:
            party = await party_service.get_party(db, company=company, party_pk=party_id)
            if party.party_type is not PartyType.KUNDE:
                raise InvalidQuoteError("tilbud og ordrebekreftelse kan bare stiles til en kunde")
            _snapshot_buyer(quote, party)
        else:
            quote.party_id = None

    if not isinstance(buyer_name, _UnsetType):
        cleaned_name = (buyer_name or "").strip()
        if not cleaned_name:
            raise InvalidQuoteError("kundenavn kan ikke være tomt")
        quote.buyer_name = cleaned_name
        if isinstance(party_id, _UnsetType):
            # Explicitly overwriting manual buyer fields detaches from stale party snapshot.
            quote.party_id = None
    if not isinstance(buyer_orgnr, _UnsetType):
        quote.buyer_orgnr = _clean_orgnr(buyer_orgnr)
    if not isinstance(buyer_address_line, _UnsetType):
        quote.buyer_address_line = _clean_text(buyer_address_line)
    if not isinstance(buyer_postal_code, _UnsetType):
        quote.buyer_postal_code = _clean_text(buyer_postal_code)
    if not isinstance(buyer_city, _UnsetType):
        quote.buyer_city = _clean_text(buyer_city)
    if not isinstance(buyer_country, _UnsetType):
        quote.buyer_country = _validate_buyer_country(buyer_country)
    if not isinstance(buyer_is_business, _UnsetType):
        quote.buyer_is_business = buyer_is_business
    if not isinstance(buyer_reference, _UnsetType):
        quote.buyer_reference = _clean_text(buyer_reference)

    if not isinstance(issue_date, _UnsetType):
        quote.issue_date = issue_date
    if not isinstance(valid_until, _UnsetType):
        quote.valid_until = valid_until
    if not isinstance(delivery_date, _UnsetType):
        quote.delivery_date = delivery_date
    _validate_dates(quote.issue_date, quote.valid_until)

    # Extending or clearing the reply deadline on an expired quote revives it
    # automatically so it is no longer stuck in ``utlopt`` with a future deadline.
    if (
        not isinstance(valid_until, _UnsetType)
        and quote.status is QuoteStatus.UTLOPT
        and (quote.valid_until is None or quote.valid_until >= (today or today_in_norway()))
    ):
        quote.status = QuoteStatus.SENDT if quote.sent_at is not None else QuoteStatus.UTKAST

    if not isinstance(language, _UnsetType):
        quote.language = _validate_language(language)
    if not isinstance(intro_text, _UnsetType):
        quote.intro_text = _clean_text(intro_text)
    if not isinstance(terms_text, _UnsetType):
        quote.terms_text = _clean_text(terms_text)

    if not isinstance(lines, _UnsetType):
        built_lines = await _build_lines(
            db, company, lines, priced_on=quote.delivery_date or quote.issue_date
        )
        # Flush deletion of old lines before assigning replacements so the
        # (quote_id, line_no) unique constraint never collides on SQLite/Postgres.
        quote.lines.clear()
        await db.flush()
        quote.lines = built_lines

    target_rate = (
        quote.document_discount_rate
        if isinstance(document_discount_rate, _UnsetType)
        else document_discount_rate
    )
    target_amount = (
        quote.document_discount_amount
        if isinstance(document_discount_amount, _UnsetType)
        else document_discount_amount
    )
    checked_rate, checked_amount = _validate_document_discount(
        target_rate, target_amount, lines=quote.lines
    )
    quote.document_discount_rate = checked_rate
    quote.document_discount_amount = checked_amount
    quote.updated_at = utc_now()

    await db.flush()
    return quote


async def delete_quote(db: AsyncSession, *, company: Company, quote_id: int) -> None:
    """Delete a draft quote. Refuses once sent, accepted, declined, expired, or invoiced."""
    quote = await get_quote(db, company=company, quote_id=quote_id)
    if quote.status is not QuoteStatus.UTKAST:
        raise QuoteNotDeletableError(
            "bare utkast kan slettes. Marker tilbudet som avslått eller utløpt i stedet"
        )
    await db.delete(quote)
    await db.flush()


async def transition_status(
    db: AsyncSession,
    *,
    company: Company,
    quote_id: int,
    action: QuoteStatusAction,
    delivery_date: date | None = None,
    expected_fingerprint: str | None = None,
) -> Quote:
    """Apply a commercial status transition or promote a quote to an order confirmation."""
    quote = await get_quote(db, company=company, quote_id=quote_id)
    if quote.status is QuoteStatus.FAKTURERT:
        raise InvalidQuoteTransitionError(
            "et tilbud som allerede er fakturert kan ikke endre status"
        )

    now = utc_now()

    if action is QuoteStatusAction.UTKAST:
        if quote.status not in (QuoteStatus.AVSLATT, QuoteStatus.UTLOPT):
            raise InvalidQuoteTransitionError(
                f"kan ikke gjenåpne som utkast fra status '{quote.status.value}'"
            )
        quote.status = QuoteStatus.UTKAST
        quote.declined_at = None
        quote.accepted_at = None
        quote.accepted_fingerprint = None
    elif action is QuoteStatusAction.SENDT:
        if quote.status not in (QuoteStatus.UTKAST, QuoteStatus.SENDT):
            raise InvalidQuoteTransitionError(
                f"kan ikke markere som sendt fra status '{quote.status.value}'"
            )
        quote.status = QuoteStatus.SENDT
        if quote.sent_at is None:
            quote.sent_at = now
    elif action is QuoteStatusAction.AKSEPTERT:
        if quote.status not in (QuoteStatus.UTKAST, QuoteStatus.SENDT, QuoteStatus.UTLOPT):
            raise InvalidQuoteTransitionError(
                f"kan ikke markere som akseptert fra status '{quote.status.value}'"
            )
        current_fp = quote_content_fingerprint(quote)
        if expected_fingerprint is not None and not hmac.compare_digest(
            expected_fingerprint.strip().lower(), current_fp
        ):
            raise InvalidQuoteTransitionError(
                "tilbudet ble endret etter at innholdet ble hentet. Last inn på nytt og kontroller "
                "tilbudet før du aksepterer"
            )
        quote.status = QuoteStatus.AKSEPTERT
        quote.accepted_at = now
        quote.accepted_fingerprint = current_fp
        quote.declined_at = None
    elif action is QuoteStatusAction.AVSLATT:
        if quote.status not in (QuoteStatus.UTKAST, QuoteStatus.SENDT, QuoteStatus.UTLOPT):
            raise InvalidQuoteTransitionError(
                f"kan ikke markere som avslått fra status '{quote.status.value}'"
            )
        quote.status = QuoteStatus.AVSLATT
        quote.declined_at = now
        quote.accepted_at = None
        quote.accepted_fingerprint = None
    elif action is QuoteStatusAction.UTLOPT:
        if quote.status not in (QuoteStatus.UTKAST, QuoteStatus.SENDT):
            raise InvalidQuoteTransitionError(
                f"kan ikke markere som utløpt fra status '{quote.status.value}'"
            )
        quote.status = QuoteStatus.UTLOPT
    elif action is QuoteStatusAction.ORDREBEKREFTELSE:
        if quote.status is QuoteStatus.AVSLATT:
            raise InvalidQuoteTransitionError(
                "et avslått tilbud kan ikke gjøres om til ordrebekreftelse"
            )
        quote.kind = QuoteKind.ORDREBEKREFTELSE
        if quote.status in (QuoteStatus.UTKAST, QuoteStatus.SENDT, QuoteStatus.UTLOPT):
            quote.status = QuoteStatus.AKSEPTERT
            if quote.accepted_at is None:
                quote.accepted_at = now
            if quote.accepted_fingerprint is None:
                quote.accepted_fingerprint = quote_content_fingerprint(quote)
        if delivery_date is not None:
            quote.delivery_date = delivery_date

    quote.updated_at = now
    await db.flush()
    return quote


async def convert_to_invoice(
    db: AsyncSession,
    *,
    company: Company,
    quote_id: int,
    due_date: date | None = None,
    delivery_date: date | None = None,
    note: str | None = None,
    today: date | None = None,
) -> tuple[Quote, SalesDocument]:
    """Convert a quote or order confirmation into a real draft invoice in one click.

    Refuses double conversion with :class:`QuoteAlreadyInvoicedError` (HTTP 409
    ``quote_already_invoiced``). Calls :func:`myntos.domain.faktura.service.create_draft`
    so the draft invoice owns identical lines, discounts, language, and totals to
    the exact øre without posting anything to the ledger.
    """
    # Lock the quote row FOR UPDATE (no-op on SQLite) so two simultaneous
    # conversion requests cannot both see status != fakturert and create two
    # draft invoices from the same quote.
    quote = await db.scalar(
        _quote_query()
        .where(Quote.id == quote_id, Quote.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if quote is None:
        raise QuoteNotFoundError("finner ikke tilbudet")
    if quote.status is QuoteStatus.FAKTURERT or quote.converted_invoice_id is not None:
        raise QuoteAlreadyInvoicedError("tilbudet er allerede omgjort til faktura")
    if quote.status is QuoteStatus.AVSLATT:
        raise InvalidQuoteTransitionError("et avslått tilbud kan ikke omgjøres til faktura")
    if not quote.lines:
        raise InvalidQuoteError("tilbudet må ha minst en linje før det kan omgjøres til faktura")

    line_inputs = [
        FakturaLineInput(
            description=line.description,
            quantity=line.quantity,
            unit_price=line.unit_price,
            tax_code=line.tax_code,
            unit_code=produkt_service.unit_code_for_product_unit(line.unit),
            discount_rate=line.discount_percent / Decimal(100),
            income_account_number=line.income_account_number,
        )
        for line in quote.lines
    ]

    effective_delivery = delivery_date if delivery_date is not None else quote.delivery_date
    effective_note = _clean_text(note)
    if effective_note is None and quote.terms_text:
        effective_note = quote.terms_text[:MAX_INVOICE_NOTE_LENGTH]

    draft = await faktura_service.create_draft(
        db,
        company=company,
        party_pk=quote.party_id,
        buyer_name=None if quote.party_id is not None else quote.buyer_name,
        buyer_orgnr=None if quote.party_id is not None else quote.buyer_orgnr,
        buyer_address_line=None if quote.party_id is not None else quote.buyer_address_line,
        buyer_postal_code=None if quote.party_id is not None else quote.buyer_postal_code,
        buyer_city=None if quote.party_id is not None else quote.buyer_city,
        buyer_country=None if quote.party_id is not None else quote.buyer_country,
        buyer_is_business=quote.buyer_is_business,
        delivery_date=effective_delivery,
        due_date=due_date,
        buyer_reference=quote.buyer_reference,
        sales_order_reference=quote.quote_number,
        note=effective_note,
        document_discount_rate=quote.document_discount_rate,
        document_discount_amount=quote.document_discount_amount,
        language=quote.language,
        lines=line_inputs,
        today=today,
    )

    quote.converted_invoice_id = draft.id
    quote.status = QuoteStatus.FAKTURERT
    quote.updated_at = utc_now()
    await db.flush()
    return quote, draft
