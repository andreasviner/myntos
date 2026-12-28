"""Customers and suppliers: SAF-T ``Customers`` / ``Suppliers``.

A payment records what it was for; a party records who it was with. Both are
needed, for different reasons: the type drives the skattemelding, while the
party is what makes a bilag traceable to a counterparty at an audit, and what
SAF-T's ``CustomerID``/``SupplierID`` on a ledger line refer to.

Two rules from SAF-T shape the model:

- Every party settles against a **balance account**: kundefordringer for a
  customer, leverandørgjeld for a supplier (``BalanceAccountStructure``). It is
  derived from the type rather than chosen, because there is exactly one right
  answer per type in the seeded chart.
- ``party_id`` is the number the *user* knows the party by, unique per company
  and type. It is generated when not supplied, so nobody has to invent a
  numbering scheme before recording their first invoice, but an accountant
  migrating from another system can bring theirs along.
"""

from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.doc_mail import _validate_email_address
from myntos.domain._sql import ilike_pattern
from myntos.domain.faktura.errors import InvalidLanguageError
from myntos.domain.faktura.models import SUPPORTED_LANGUAGES
from myntos.domain.faktura.portal_errors import InvalidPortalRequestError
from myntos.domain.identity.errors import InvalidEmailError
from myntos.domain.ledger.chart import PAYABLES_ACCOUNT, RECEIVABLES_ACCOUNT
from myntos.domain.ledger.country import validate_country_code
from myntos.domain.ledger.errors import (
    ChartIncompleteError,
    DuplicatePartyError,
    PartyNotFoundError,
)
from myntos.domain.ledger.models import Account, Company, Party, PartyType
from myntos.domain.ledger.orgnr import validate_orgnr

# Where auto-generated numbers start, kept apart so a customer and a supplier
# are never confusable by number alone.
_FIRST_NUMBER = {PartyType.KUNDE: 10000, PartyType.LEVERANDOR: 20000}

BALANCE_ACCOUNT = {
    PartyType.KUNDE: RECEIVABLES_ACCOUNT,
    PartyType.LEVERANDOR: PAYABLES_ACCOUNT,
}


async def _balance_account(db: AsyncSession, company: Company, party_type: PartyType) -> Account:
    number = BALANCE_ACCOUNT[party_type]
    account = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == number)
    )
    if account is None:
        raise ChartIncompleteError(
            f"kontoplanen mangler konto {number}, som kreves for {party_type.value}er"
        )
    return account


async def _next_party_id(db: AsyncSession, company: Company, party_type: PartyType) -> str:
    """The next free number for this type.

    Counts numerically from the highest all-digit party_id in use rather than
    SQL string MAX, so crossing 100 000 (``"99999" > "100000"``) or having an
    alphanumeric imported ID (``"CUST-1"``) never causes collisions.
    """
    existing = await db.scalars(
        select(Party.party_id).where(Party.company_id == company.id, Party.party_type == party_type)
    )
    start = _FIRST_NUMBER[party_type]
    highest = start - 1
    for raw_id in existing:
        text = str(raw_id)
        if text.isdigit():
            val = int(text)
            highest = max(highest, val)
    return str(highest + 1)


async def list_parties(
    db: AsyncSession,
    *,
    company: Company,
    party_type: PartyType | None = None,
    search: str | None = None,
    orgnr: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[Party]:
    query = select(Party).where(Party.company_id == company.id)
    if party_type is not None:
        query = query.where(Party.party_type == party_type)
    if orgnr is not None and orgnr.strip():
        digits = "".join(ch for ch in orgnr if ch.isdigit())
        query = query.where(Party.orgnr == digits)
    if search is not None and search.strip():
        pattern = ilike_pattern(search.strip())
        query = query.where(
            or_(
                Party.name.ilike(pattern, escape="\\"),
                Party.party_id.ilike(pattern, escape="\\"),
                Party.orgnr.ilike(pattern, escape="\\"),
                Party.city.ilike(pattern, escape="\\"),
                Party.email.ilike(pattern, escape="\\"),
            )
        )
    query = query.order_by(Party.party_type, Party.name, Party.id)
    if offset > 0:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)
    result = await db.scalars(query)
    return list(result)


async def get_party(db: AsyncSession, *, company: Company, party_pk: int) -> Party:
    """One party belonging to ``company``, or :class:`PartyNotFoundError`.

    Scoped to the company, so a party id from another tenant is simply not
    found, the same answer as one that never existed.
    """
    party = await db.scalar(
        select(Party).where(Party.id == party_pk, Party.company_id == company.id)
    )
    if party is None:
        raise PartyNotFoundError("finner ikke kunden eller leverandøren")
    return party


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _check_invoice_language(language: str | None) -> str | None:
    if language is None:
        return None
    cleaned = language.strip().lower()
    if not cleaned:
        return None
    if cleaned not in SUPPORTED_LANGUAGES:
        raise InvalidLanguageError("støttede fakturaspråk er 'nb' (norsk) og 'en' (engelsk)")
    return cleaned


def _check_email(value: str | None) -> str | None:
    if value is None:
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise InvalidEmailError("e-postadressen er ikke gyldig")
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        return _validate_email_address(cleaned, field_label="e-postadressen").lower()
    except InvalidPortalRequestError as error:
        raise InvalidEmailError("e-postadressen er ikke gyldig") from error


async def create_party(
    db: AsyncSession,
    *,
    company: Company,
    party_type: PartyType,
    name: str,
    orgnr: str | None = None,
    party_id: str | None = None,
    address_line: str | None = None,
    postal_code: str | None = None,
    city: str | None = None,
    country: str = "NO",
    email: str | None = None,
    invoice_language: str | None = None,
    default_buyer_reference: str | None = None,
    default_order_reference: str | None = None,
    reference_required: bool = False,
    is_business: bool | None = None,
) -> Party:
    """Register a customer or a supplier."""
    balance_account = await _balance_account(db, company, party_type)
    validated_orgnr = validate_orgnr(orgnr) if orgnr else None
    party = Party(
        company_id=company.id,
        party_type=party_type,
        party_id=party_id.strip() if party_id else await _next_party_id(db, company, party_type),
        name=name.strip(),
        # Optional, but checked when given: a wrong orgnr on a supplier is
        # wrong on every bilag that ever references them.
        orgnr=validated_orgnr,
        address_line=_clean_optional_text(address_line),
        postal_code=_clean_optional_text(postal_code),
        city=_clean_optional_text(city),
        country=validate_country_code(country),
        email=_check_email(email),
        invoice_language=_check_invoice_language(invoice_language),
        default_buyer_reference=_clean_optional_text(default_buyer_reference),
        default_order_reference=_clean_optional_text(default_order_reference),
        reference_required=reference_required,
        is_business=True if validated_orgnr else is_business,
        balance_account_id=balance_account.id,
    )
    db.add(party)
    try:
        await db.flush()
    except IntegrityError as error:
        raise DuplicatePartyError(f"nummeret {party.party_id} er allerede i bruk") from error
    return party


async def update_party(
    db: AsyncSession,
    *,
    company: Company,
    party_pk: int,
    name: str,
    orgnr: str | None = None,
    address_line: str | None = None,
    postal_code: str | None = None,
    city: str | None = None,
    country: str | None = None,
    update_country: bool = False,
    email: str | None = None,
    update_email: bool = False,
    invoice_language: str | None = None,
    update_invoice_language: bool = False,
    default_buyer_reference: str | None = None,
    update_default_buyer_reference: bool = False,
    default_order_reference: str | None = None,
    update_default_order_reference: bool = False,
    reference_required: bool | None = None,
    is_business: bool | None = None,
    update_is_business: bool = False,
) -> Party:
    """Correct a party's details.

    The number and the type are not editable. Both are referenced by posted
    vouchers, and SAF-T exports them per financial year: changing either would
    silently rewrite what past filings said.
    """
    party = await get_party(db, company=company, party_pk=party_pk)
    party.name = name.strip()
    party.orgnr = validate_orgnr(orgnr) if orgnr else None
    party.address_line = _clean_optional_text(address_line)
    party.postal_code = _clean_optional_text(postal_code)
    party.city = _clean_optional_text(city)
    if update_country and country is not None:
        party.country = validate_country_code(country)
    if update_email:
        party.email = _check_email(email)
    if update_invoice_language:
        party.invoice_language = _check_invoice_language(invoice_language)
    if update_default_buyer_reference:
        party.default_buyer_reference = _clean_optional_text(default_buyer_reference)
    if update_default_order_reference:
        party.default_order_reference = _clean_optional_text(default_order_reference)
    if reference_required is not None:
        party.reference_required = reference_required
    if party.orgnr:
        party.is_business = True
    elif update_is_business:
        party.is_business = is_business
    await db.flush()
    return party
