"""Writing, issuing and crediting a salgsdokument.

Everything that touches the database lives here; the API layer maps HTTP onto
these functions and their errors. Like the other services, nothing commits — the
request owns the transaction, so "assign the number, post the voucher, archive
the PDF" cannot half-happen. That matters more here than anywhere else in the
system: a number handed out without a posted voucher behind it is a gap in the
series, and a gap is what an auditor reads as a deleted invoice.

The lifecycle is deliberately short:

**Draft.** Free to edit, has no number, is not in the books, and is nobody's
document but ours. Compliance is not checked — a half-written invoice is allowed
to be half-written.

**Issue.** The one irreversible step. It checks § 5-1 in full
(:mod:`myntos.domain.faktura.compliance`), takes the next number from the
company's series, posts the double entry, freezes the EHF XML, and files the PDF
in the append-only bilag archive. After it, nothing about the document changes.

**Kreditnota.** The only correction. § 5-2-7 requires a sales document that is
being replaced to be reversed by a credit note, so this issues a mirror document
and posts the reversing voucher through the ledger's own
:func:`~myntos.domain.ledger.posting.build_reversal` — which is what keeps the
credit note visible as a reversal to the SAF-T export and to the cash-flow
listing, rather than as a second invoice that happens to have negative-looking
amounts.

Crediting is all-or-nothing. A partial credit is a different document with its
own lines, and pretending a full reversal covers it would leave the ledger and
the paper disagreeing about how much was actually credited.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, undefer

from myntos.core.clock import utc_now
from myntos.domain.bilag import service as bilag_service
from myntos.domain.faktura import compliance, ehf, kid, pdf
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE, UNIT_CODES
from myntos.domain.faktura.errors import (
    AlreadyCreditedError,
    CreditExceedsInvoiceError,
    ExchangeRateUnavailableError,
    InvalidDiscountError,
    InvalidExchangeRateError,
    InvalidLanguageError,
    InvalidLineError,
    InvoiceNotCompliantError,
    InvoiceNotDraftError,
    InvoiceNotFoundError,
    NotACustomerError,
    NotCreditableError,
    UnsupportedCurrencyError,
)
from myntos.domain.faktura.models import (
    DEFAULT_LANGUAGE,
    DEFAULT_PAYMENT_TERM_DAYS,
    DEFAULT_UNIT_CODE,
    SUPPORTED_CURRENCIES,
    SUPPORTED_LANGUAGES,
    DocumentSeries,
    DocumentType,
    InvoiceStatus,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.portal_errors import InvalidInvoiceAttachmentError
from myntos.domain.faktura.portal_models import InvoiceExtraAttachment
from myntos.domain.faktura.totals import (
    DocumentTotals,
    allocate_amount,
    line_net,
    nok_restatement,
    totals,
)
from myntos.domain.faktura.vat import VatCategory, category_for
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    OUTPUT_VAT_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    SALES_JOURNAL_DESCRIPTION,
    SALES_JOURNAL_ID,
    SALES_JOURNAL_TYPE,
)
from myntos.domain.ledger.country import validate_country_code
from myntos.domain.ledger.errors import ChartIncompleteError, UnknownTaxCodeError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    CompanyBankAccount,
    Journal,
    Party,
    PartyType,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO
from myntos.integrations import norgesbank
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)

# A quantity may be fractional but not unbounded -- six decimals is what the
# column holds, and more than that is a typo rather than a measurement.
_QUANTITY_EXPONENT = -6
_PRICE_EXPONENT = -4
_RATE_EXPONENT = -6
_EXCHANGE_RATE_EXPONENT = -8
_MONEY_EXPONENT = -2


@dataclass(frozen=True)
class LineInput:
    """One line as the caller supplies it, before it is priced and taxed."""

    description: str
    quantity: Decimal
    unit_price: Decimal
    tax_code: str
    unit_code: str = DEFAULT_UNIT_CODE
    discount_rate: Decimal = ZERO
    income_account_number: str | None = None


@dataclass(frozen=True)
class CreditSummary:
    """Credit notes issued against a single sales invoice."""

    document_ids: tuple[int, ...]
    credited_amount: Decimal
    credited_amount_nok: Decimal = ZERO


# --- Reading -----------------------------------------------------------------------


def _document_query() -> Select[tuple[SalesDocument]]:
    return select(SalesDocument).options(
        selectinload(SalesDocument.lines),
        selectinload(SalesDocument.party),
    )


async def get_document(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    include_ehf: bool = False,
) -> SalesDocument:
    """One document belonging to ``company``, with its lines loaded.

    Scoped to the company, so a document id from another tenant is simply not
    found — the same answer as one that never existed. Pass ``include_ehf=True``
    only when the caller actually needs the frozen XML bytes (download/send),
    because ``ehf_xml`` is deferred to avoid transferring base64 attachment
    payloads on ordinary reads.
    """
    query = _document_query()
    if include_ehf:
        query = query.options(undefer(SalesDocument.ehf_xml))
    document = await db.scalar(
        query.where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
    )
    if document is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")
    return document


async def list_documents(
    db: AsyncSession,
    *,
    company: Company,
    status: InvoiceStatus | None = None,
    document_type: DocumentType | None = None,
    party_pk: int | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
    limit: int | None = 100,
    offset: int = 0,
) -> list[SalesDocument]:
    """The invoice book, newest first.

    Drafts sort by creation and issued documents by number, but both come back in
    one list ordered by id — which for this table is the same as chronological,
    and avoids a sort key that is NULL for half the rows.
    """
    query = _document_query().where(SalesDocument.company_id == company.id)
    if status is not None:
        query = query.where(SalesDocument.status == status)
    if document_type is not None:
        query = query.where(SalesDocument.document_type == document_type)
    if party_pk is not None:
        query = query.where(SalesDocument.party_id == party_pk)
    if from_date is not None:
        query = query.where(SalesDocument.issue_date >= from_date)
    if to_date is not None:
        query = query.where(SalesDocument.issue_date <= to_date)
    if search is not None and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.where(
            or_(
                SalesDocument.document_number.ilike(pattern),
                SalesDocument.buyer_name.ilike(pattern),
                SalesDocument.buyer_orgnr.ilike(pattern),
                SalesDocument.payment_reference.ilike(pattern),
                SalesDocument.buyer_reference.ilike(pattern),
                SalesDocument.order_reference.ilike(pattern),
            )
        )
    query = query.order_by(SalesDocument.id.desc())
    if offset > 0:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)
    result = await db.scalars(query)
    return list(result)


async def credit_summaries(
    db: AsyncSession, document_pks: Sequence[int]
) -> dict[int, CreditSummary]:
    """``{invoice id: CreditSummary}`` across all credit notes referencing ``document_pks``."""
    if not document_pks:
        return {}
    notes = list(
        await db.scalars(
            _document_query()
            .where(SalesDocument.credits_document_pk.in_(document_pks))
            .order_by(SalesDocument.id)
        )
    )
    grouped: dict[int, list[SalesDocument]] = {}
    for note in notes:
        if note.credits_document_pk is not None:
            grouped.setdefault(note.credits_document_pk, []).append(note)

    def _note_nok(note: SalesDocument) -> Decimal:
        restated = nok_restatement(note)
        return restated.payable_nok if restated is not None else totals(note).payable

    return {
        invoice_id: CreditSummary(
            document_ids=tuple(note.id for note in cn_list),
            credited_amount=sum((totals(note).payable for note in cn_list), start=ZERO),
            credited_amount_nok=sum((_note_nok(note) for note in cn_list), start=ZERO),
        )
        for invoice_id, cn_list in grouped.items()
    }


async def credited_by(db: AsyncSession, document_pks: Sequence[int]) -> dict[int, int]:
    """``{invoice id: latest credit note id}`` for the given documents."""
    if not document_pks:
        return {}
    rows = await db.execute(
        select(SalesDocument.credits_document_pk, SalesDocument.id)
        .where(SalesDocument.credits_document_pk.in_(document_pks))
        .order_by(SalesDocument.id)
    )
    return {credited: note for credited, note in rows if credited is not None}


# --- Writing a draft -----------------------------------------------------------------


def _chosen_bank_account(document: SalesDocument, company: Company) -> CompanyBankAccount | None:
    """The account this document is paid into, resolved against the company now.

    The document may name one (``bank_account_id``); if it does not, or if the
    one it named has since been closed, the company's primary account answers.
    Scanned rather than queried because ``bank_accounts`` is eagerly loaded, and
    scanned against *this* company because the alternative is a lookup by
    primary key alone — the hole docs/company-isolation.md is about.
    """
    if document.bank_account_id is not None:
        for account in company.bank_accounts:
            if account.id == document.bank_account_id:
                return account
    return company.primary_bank_account


def _snapshot_seller(document: SalesDocument, company: Company, *, on: date | None = None) -> None:
    """Copy the seller's details onto the document.

    Called whenever the draft is written — created or changed — and again at
    issue: the draft shows a preview that has to be accurate, and the issued
    document has to reflect the company as it stood at that moment rather than as
    it stood whenever the draft was started. ``on`` is the delivery date (when
    the supply happened) or the issue/current date, so a company with
    ``vat_registered_from`` or ``vat_registered_until`` invoices with VAT only
    for supplies inside its registration window.
    """
    effective_date = on or document.delivery_date or document.issue_date or utc_now().date()
    document.seller_name = company.name
    document.seller_orgnr = company.orgnr
    document.seller_address_line = company.address_line
    document.seller_postal_code = company.postal_code
    document.seller_city = company.city
    document.seller_country = company.country
    document.seller_vat_registered = vatstatus.registered_on(company, effective_date)
    document.seller_in_foretaksregisteret = company.in_foretaksregisteret
    document.seller_organisation_form = company.organisation_form
    # A choice that no longer exists is dropped rather than re-pointed, and a
    # document that never made one is left alone. Both end up in the same state
    # — following the company's primary — and that is the point: pinning a draft
    # to whichever account happened to be primary the first time it was saved
    # would make a company that later changes its primary keep invoicing on the
    # old one, silently, from a form that shows no account selected.
    account = _chosen_bank_account(document, company)
    if document.bank_account_id is not None and (
        account is None or account.id != document.bank_account_id
    ):
        document.bank_account_id = None
    document.seller_bank_account = None if account is None else account.account
    document.seller_iban = None if account is None else account.iban
    document.seller_bic = None if account is None else account.bic


def _snapshot_buyer(document: SalesDocument, party: Party) -> None:
    document.party_id = party.id
    document.buyer_name = party.name
    document.buyer_orgnr = party.orgnr
    document.buyer_address_line = party.address_line
    document.buyer_postal_code = party.postal_code
    document.buyer_city = party.city
    document.buyer_country = party.country


def _check_decimal(value: Decimal, *, field: str, min_exponent: int) -> Decimal:
    if not isinstance(value, Decimal):  # pragma: no cover - pydantic coerces first
        raise InvalidLineError(f"{field} må være et tall")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int):
        raise InvalidLineError(f"{field} er ikke et gyldig tall")
    if exponent < min_exponent:
        raise InvalidLineError(f"{field} har for mange desimaler")
    return value


async def _rate_for(db: AsyncSession, company: Company, tax_code: str, on: date) -> Decimal:
    """The rate in force for ``tax_code`` on ``on``, from the company's own table.

    Read through the company's tax codes rather than from the seed constants: the
    rates are date-effective per company, and a hardcoded 25 % would be wrong for
    every period on the other side of a rate change.
    """
    tax = await db.scalar(
        select(TaxCode)
        .where(
            TaxCode.company_id == company.id,
            TaxCode.code == tax_code,
        )
        .options(selectinload(TaxCode.rates))
    )
    if tax is None:
        raise UnknownTaxCodeError(f"mva-koden {tax_code!r} finnes ikke for dette selskapet")
    return posting.rate_on(tax, on)


def _validate_language(language: str) -> str:
    cleaned = language.strip().lower()
    if cleaned not in SUPPORTED_LANGUAGES:
        raise InvalidLanguageError("støttede fakturaspråk er 'nb' (norsk) og 'en' (engelsk)")
    return cleaned


def _validate_currency(currency_code: str) -> str:
    cleaned = currency_code.strip().upper()
    if len(cleaned) != 3 or cleaned not in SUPPORTED_CURRENCIES:
        raise UnsupportedCurrencyError(
            f"valutaen {currency_code!r} støttes ikke. Oppgi en gyldig ISO-4217-valutakode "
            "(for eksempel NOK, EUR, USD, GBP, SEK, DKK eller CHF)"
        )
    return cleaned


def _validate_exchange_rate(exchange_rate: Decimal) -> Decimal:
    if not isinstance(exchange_rate, Decimal):  # pragma: no cover - pydantic coerces first
        raise InvalidExchangeRateError("valutakurs må være et tall")
    exponent = exchange_rate.as_tuple().exponent
    if not isinstance(exponent, int):
        raise InvalidExchangeRateError("valutakurs er ikke et gyldig tall")
    if exponent < _EXCHANGE_RATE_EXPONENT:
        raise InvalidExchangeRateError("valutakurs kan ha maksimalt 8 desimaler")
    if exchange_rate <= ZERO:
        raise InvalidExchangeRateError("valutakurs må være større enn null")
    return exchange_rate


async def lookup_exchange_rate(currency_code: str, *, on: date) -> norgesbank.Rate:
    """Look up Norges Bank's published midkurs for ``currency_code`` on or before ``on``."""
    currency = _validate_currency(currency_code)
    if currency == "NOK":
        return norgesbank.Rate(
            currency_code="NOK",
            quoted_on=on,
            kroner_per_unit=Decimal("1"),
        )
    try:
        return await norgesbank.rate_for(currency, on=on)
    except norgesbank.RateUnavailableError as exc:
        raise ExchangeRateUnavailableError(
            f"fant ingen valutakurs for {currency} fra Norges Bank rundt {on.isoformat()}. "
            "Oppgi valutakurs manuelt eller prøv igjen senere"
        ) from exc


def _validate_document_discount(
    rate: Decimal,
    amount: Decimal,
    *,
    lines: Sequence[SalesDocumentLine] | None = None,
) -> tuple[Decimal, Decimal]:
    checked_rate = _check_decimal(rate, field="fakturarabatt (%)", min_exponent=_RATE_EXPONENT)
    checked_amount = _check_decimal(
        amount, field="fakturarabatt (kr)", min_exponent=_MONEY_EXPONENT
    )
    if not ZERO <= checked_rate <= Decimal(1):
        raise InvalidDiscountError("fakturarabatt i prosent må være mellom 0 og 100")
    if checked_amount < ZERO:
        raise InvalidDiscountError("fakturarabatt i kroner kan ikke være negativ")
    if checked_rate > ZERO and checked_amount > ZERO:
        raise InvalidDiscountError(
            "velg enten prosentrabatt eller beløpsrabatt på fakturaen, ikke begge deler"
        )
    if checked_amount > ZERO and lines:
        positive_line_sum = sum(
            (line.net_amount for line in lines if line.net_amount > ZERO), start=ZERO
        )
        if checked_amount > positive_line_sum:
            raise InvalidDiscountError(
                "fakturarabatten i kroner kan ikke være større enn linjesummen eks. mva"
            )
    return checked_rate, checked_amount


async def _validate_income_account(db: AsyncSession, company: Company, account_number: str) -> str:
    cleaned = account_number.strip()
    account = await db.scalar(
        select(Account).where(
            Account.company_id == company.id,
            Account.account_number == cleaned,
        )
    )
    if account is None:
        raise InvalidLineError(f"salgskonto {cleaned} finnes ikke i selskapets kontoplan")
    if account.account_type is not AccountType.INNTEKT:
        raise InvalidLineError(f"konto {cleaned} er ikke en inntektskonto (klasse 3)")
    return cleaned


async def _build_lines(
    db: AsyncSession,
    company: Company,
    inputs: Sequence[LineInput],
    *,
    priced_on: date,
) -> list[SalesDocumentLine]:
    """Turn the caller's lines into stored lines, priced and taxed.

    ``priced_on`` decides which VAT rate is snapshotted. It is the delivery date
    when there is one, because that is when the supply happened and therefore
    which rate applies -- not the date somebody happened to type the invoice.
    """
    lines: list[SalesDocumentLine] = []
    for index, item in enumerate(inputs, start=1):
        option = SALES_TAX_OPTIONS_BY_CODE.get(item.tax_code)
        if option is None:
            raise UnknownTaxCodeError(
                f"mva-koden {item.tax_code!r} kan ikke brukes på en salgsfaktura"
            )
        if item.unit_code not in UNIT_CODES:
            raise InvalidLineError(f"ukjent enhet: {item.unit_code!r}")
        quantity = _check_decimal(item.quantity, field="antall", min_exponent=_QUANTITY_EXPONENT)
        if quantity <= ZERO:
            raise InvalidLineError("antallet må være større enn null")
        unit_price = _check_decimal(item.unit_price, field="pris", min_exponent=_PRICE_EXPONENT)
        if unit_price < ZERO:
            raise InvalidLineError("prisen kan ikke være negativ")
        discount_rate = _check_decimal(
            item.discount_rate, field="rabatt", min_exponent=_RATE_EXPONENT
        )
        if not ZERO <= discount_rate <= Decimal(1):
            raise InvalidLineError("rabatten må være mellom 0 og 100 prosent")

        income_account = option.income_account
        if item.income_account_number is not None and item.income_account_number.strip():
            income_account = await _validate_income_account(db, company, item.income_account_number)

        rate = await _rate_for(db, company, item.tax_code, priced_on)
        net = line_net(quantity=quantity, unit_price=unit_price, discount_rate=discount_rate)
        lines.append(
            SalesDocumentLine(
                line_no=index,
                description=item.description.strip(),
                quantity=quantity,
                unit_code=item.unit_code,
                unit_price=unit_price,
                discount_rate=discount_rate,
                tax_code=item.tax_code,
                tax_rate=rate,
                income_account_number=income_account,
                net_amount=net,
                # Per line, for display and for the ledger's per-code grouping.
                # The document's VAT total is computed from the § 5-1-5 groups,
                # not by adding these up -- see myntos.domain.faktura.totals.
                vat_amount=posting.compute_tax(net, rate),
            )
        )
    return lines


async def create_draft(
    db: AsyncSession,
    *,
    company: Company,
    party_pk: int | None = None,
    buyer_name: str | None = None,
    buyer_orgnr: str | None = None,
    buyer_address_line: str | None = None,
    buyer_postal_code: str | None = None,
    buyer_city: str | None = None,
    buyer_country: str | None = None,
    buyer_is_business: bool = True,
    delivery_date: date | None = None,
    delivery_place: str | None = None,
    due_date: date | None = None,
    buyer_reference: str | None = None,
    order_reference: str | None = None,
    payment_reference: str | None = None,
    payment_reference_auto: bool = True,
    bank_account_pk: int | None = None,
    note: str | None = None,
    reverse_charge: bool = False,
    document_discount_rate: Decimal = ZERO,
    document_discount_amount: Decimal = ZERO,
    language: str | None = None,
    currency_code: str = "NOK",
    exchange_rate: Decimal | None = None,
    exchange_rate_date: date | None = None,
    lines: Sequence[LineInput] = (),
    today: date | None = None,
) -> SalesDocument:
    """Start a new faktura.

    The buyer comes either from a registered customer (``party_pk``) or typed in.
    When ``language`` is omitted and ``party_pk`` names a customer with a default
    ``invoice_language``, that default is carried onto the draft.
    """
    now = today or utc_now().date()
    chosen_party: Party | None = None
    if party_pk is not None:
        chosen_party = await party_service.get_party(db, company=company, party_pk=party_pk)
        if chosen_party.party_type is not PartyType.KUNDE:
            raise NotACustomerError("en faktura kan bare stiles til en kunde")

    resolved_language = _validate_language(
        language
        if language is not None
        else (
            chosen_party.invoice_language
            if chosen_party is not None and chosen_party.invoice_language
            else DEFAULT_LANGUAGE
        )
    )
    resolved_currency = _validate_currency(currency_code)
    if resolved_currency == "NOK":
        resolved_exchange_rate: Decimal | None = Decimal("1")
        resolved_exchange_rate_date: date | None = None
    else:
        resolved_exchange_rate = (
            _validate_exchange_rate(exchange_rate) if exchange_rate is not None else None
        )
        resolved_exchange_rate_date = (
            exchange_rate_date if resolved_exchange_rate is not None else None
        )

    built_lines = await _build_lines(db, company, lines, priced_on=delivery_date or now)
    checked_doc_rate, checked_doc_amount = _validate_document_discount(
        document_discount_rate, document_discount_amount, lines=built_lines
    )

    document = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTKAST,
        buyer_name=(buyer_name or "").strip(),
        buyer_is_business=buyer_is_business,
        delivery_date=delivery_date,
        delivery_place=delivery_place,
        due_date=due_date or now + timedelta(days=DEFAULT_PAYMENT_TERM_DAYS),
        currency_code=resolved_currency,
        exchange_rate=resolved_exchange_rate,
        exchange_rate_date=resolved_exchange_rate_date,
        buyer_reference=buyer_reference,
        order_reference=order_reference,
        # A manual reference and an automatic one are mutually exclusive.
        payment_reference=None if payment_reference_auto else (payment_reference or None),
        payment_reference_auto=payment_reference_auto,
        note=note,
        reverse_charge=reverse_charge,
        document_discount_rate=checked_doc_rate,
        document_discount_amount=checked_doc_amount,
        language=resolved_language,
        # Snapshot placeholders; overwritten immediately below.
        seller_name=company.name,
        seller_orgnr=company.orgnr,
    )
    if bank_account_pk is not None:
        chosen = await ledger_service.get_bank_account(
            db, company=company, bank_account_pk=bank_account_pk
        )
        document.bank_account_id = chosen.id
    _snapshot_seller(document, company, on=delivery_date or now)

    if chosen_party is not None:
        _snapshot_buyer(document, chosen_party)
    else:
        document.buyer_orgnr = buyer_orgnr
        document.buyer_address_line = buyer_address_line
        document.buyer_postal_code = buyer_postal_code
        document.buyer_city = buyer_city
        document.buyer_country = (
            validate_country_code(buyer_country)
            if (buyer_country is not None and buyer_country.strip())
            else "NO"
        )

    document.lines = built_lines
    db.add(document)
    await db.flush()
    return document


async def update_draft(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    party_pk: int | None = None,
    buyer_name: str | None = None,
    buyer_orgnr: str | None = None,
    buyer_address_line: str | None = None,
    buyer_postal_code: str | None = None,
    buyer_city: str | None = None,
    buyer_country: str | None = None,
    buyer_is_business: bool | None = None,
    delivery_date: date | None = None,
    delivery_place: str | None = None,
    due_date: date | None = None,
    buyer_reference: str | None = None,
    order_reference: str | None = None,
    payment_reference: str | None = None,
    payment_reference_auto: bool | None = None,
    bank_account_pk: int | None = None,
    note: str | None = None,
    reverse_charge: bool | None = None,
    document_discount_rate: Decimal | None = None,
    document_discount_amount: Decimal | None = None,
    language: str | None = None,
    currency_code: str | None = None,
    exchange_rate: Decimal | None = None,
    exchange_rate_date: date | None = None,
    lines: Sequence[LineInput] | None = None,
    today: date | None = None,
) -> SalesDocument:
    """Change a draft. Refuses once the document has been issued."""
    # Lock the draft row before checking status or calling Norges Bank so two
    # concurrent issue() calls cannot both pass _assert_draft and allocate two
    # invoice numbers / duplicate SALG vouchers.
    locked = await db.scalar(
        select(SalesDocument)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    if locked is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")
    document = await get_document(db, company=company, document_pk=document_pk)
    _assert_draft(document)
    if bank_account_pk is not None:
        chosen = await ledger_service.get_bank_account(
            db, company=company, bank_account_pk=bank_account_pk
        )
        document.bank_account_id = chosen.id

    if party_pk is not None:
        party = await party_service.get_party(db, company=company, party_pk=party_pk)
        if party.party_type is not PartyType.KUNDE:
            raise NotACustomerError("en faktura kan bare stiles til en kunde")
        _snapshot_buyer(document, party)
    elif buyer_name is not None:
        document.party_id = None
        document.buyer_name = buyer_name.strip()
        document.buyer_orgnr = buyer_orgnr
        document.buyer_address_line = buyer_address_line
        document.buyer_postal_code = buyer_postal_code
        document.buyer_city = buyer_city
        if buyer_country is not None:
            document.buyer_country = (
                validate_country_code(buyer_country) if buyer_country.strip() else "NO"
            )
    elif buyer_country is not None and document.party_id is None:
        document.buyer_country = (
            validate_country_code(buyer_country) if buyer_country.strip() else "NO"
        )

    if buyer_is_business is not None:
        document.buyer_is_business = buyer_is_business
    if delivery_date is not None:
        document.delivery_date = delivery_date
    _snapshot_seller(document, company, on=document.delivery_date or today or utc_now().date())
    if delivery_place is not None:
        document.delivery_place = delivery_place
    if due_date is not None:
        document.due_date = due_date
    if buyer_reference is not None:
        document.buyer_reference = buyer_reference
    if order_reference is not None:
        document.order_reference = order_reference
    if payment_reference is not None:
        document.payment_reference = payment_reference.strip() or None
        document.payment_reference_auto = False
    if payment_reference_auto is not None:
        document.payment_reference_auto = payment_reference_auto
        if payment_reference_auto:
            document.payment_reference = None
    if note is not None:
        document.note = note
    if reverse_charge is not None:
        document.reverse_charge = reverse_charge
    if language is not None:
        document.language = _validate_language(language)

    previous_currency = document.currency_code
    if currency_code is not None:
        document.currency_code = _validate_currency(currency_code)
    if document.currency_code == "NOK":
        document.exchange_rate = Decimal("1")
        document.exchange_rate_date = None
    elif exchange_rate is not None:
        document.exchange_rate = _validate_exchange_rate(exchange_rate)
        document.exchange_rate_date = exchange_rate_date
    elif document.currency_code != previous_currency:
        # Drop the previous currency's rate so issue() fetches the new
        # currency's Norges Bank rate rather than silently reusing a stale one.
        document.exchange_rate = None
        document.exchange_rate_date = None
    elif exchange_rate_date is not None:
        document.exchange_rate_date = exchange_rate_date

    next_lines: list[SalesDocumentLine] = list(document.lines)
    if lines is not None:
        replacement = await _build_lines(
            db,
            company,
            lines,
            priced_on=document.delivery_date or today or utc_now().date(),
        )
        next_lines = replacement

    next_rate = (
        document_discount_rate
        if document_discount_rate is not None
        else document.document_discount_rate
    )
    next_amount = (
        document_discount_amount
        if document_discount_amount is not None
        else document.document_discount_amount
    )
    checked_rate, checked_amount = _validate_document_discount(
        next_rate, next_amount, lines=next_lines
    )
    document.document_discount_rate = checked_rate
    document.document_discount_amount = checked_amount

    if lines is not None:
        document.lines.clear()
        await db.flush()
        document.lines = next_lines
    await db.flush()
    return document


async def delete_draft(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    storage: DocumentStorage | None = None,
) -> None:
    """Discard a draft.

    Legitimate precisely because a draft has no number: nothing was issued, so
    nothing is missing from the series afterwards. The same call on an issued
    document is refused — that one is corrected with a kreditnota.
    """
    # Lock the draft row before checking status or calling Norges Bank so two
    # concurrent issue() calls cannot both pass _assert_draft and allocate two
    # invoice numbers / duplicate SALG vouchers.
    locked = await db.scalar(
        select(SalesDocument)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    if locked is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")
    document = await get_document(db, company=company, document_pk=document_pk)
    _assert_draft(document)
    attachment_keys = list(
        await db.scalars(
            select(InvoiceExtraAttachment.storage_key).where(
                InvoiceExtraAttachment.company_id == company.id,
                InvoiceExtraAttachment.sales_document_id == document.id,
            )
        )
    )
    await db.delete(document)
    await db.flush()
    if storage is not None:
        for key in attachment_keys:
            try:
                await storage.delete(key)
            except Exception:  # pragma: no cover - best-effort draft blob cleanup
                logger.exception("Could not delete draft invoice attachment blob %s", key)


def _assert_draft(document: SalesDocument) -> None:
    if document.is_issued:
        raise InvoiceNotDraftError(
            f"faktura {document.document_number} er utstedt og kan ikke endres; "
            f"en utstedt faktura rettes med kreditnota"
        )


# --- Issuing -------------------------------------------------------------------------


async def _next_document_number(db: AsyncSession, company: Company) -> str:
    """Take the next number from the company's series.

    ``with_for_update`` locks the counter row for the rest of the transaction, so
    two concurrent issues queue rather than both reading the same value. SQLite
    renders no locking clause and ignores it, which is fine: the unique
    constraint on ``(company_id, document_number)`` is the backstop that turns a
    race into a failed request instead of two invoices sharing a number.
    """
    series = await db.scalar(
        select(DocumentSeries).where(DocumentSeries.company_id == company.id).with_for_update()
    )
    if series is None:
        series = DocumentSeries(company_id=company.id, next_number=1)
        db.add(series)
        await db.flush()
    number = series.next_number
    series.next_number = number + 1
    await db.flush()
    return str(number)


async def peek_next_number(db: AsyncSession, *, company: Company) -> int:
    """What :func:`_next_document_number` would hand out, without taking it.

    No lock and no write, because this is a preview for a form and not a claim on
    the series. Two people looking at a new invoice at the same time see the same
    number, and whichever issues first gets it — which is the honest outcome. The
    alternative, reserving on sight, would let an abandoned draft take a number
    out of the series and leave the gap an auditor reads as a deleted invoice.

    A company that has never issued anything has no series row yet; the answer is
    then 1, which is what :func:`_next_document_number` would create.
    """
    series = await db.scalar(
        select(DocumentSeries.next_number).where(DocumentSeries.company_id == company.id)
    )
    return series if series is not None else 1


async def _sales_journal(db: AsyncSession, company: Company) -> Journal:
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company.id, Journal.journal_id == SALES_JOURNAL_ID
        )
    )
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=SALES_JOURNAL_ID,
            description=SALES_JOURNAL_DESCRIPTION,
            journal_type=SALES_JOURNAL_TYPE,
        )
        db.add(journal)
        await db.flush()
    return journal


async def _accounts(db: AsyncSession, company: Company, numbers: set[str]) -> dict[str, Account]:
    found = await db.scalars(
        select(Account).where(Account.company_id == company.id, Account.account_number.in_(numbers))
    )
    accounts = {account.account_number: account for account in found}
    missing = numbers - accounts.keys()
    if missing:
        raise ChartIncompleteError(
            f"kontoplanen mangler konto {', '.join(sorted(missing))}, som fakturaen skal føres på"
        )
    return accounts


async def _build_voucher(
    db: AsyncSession,
    *,
    company: Company,
    document: SalesDocument,
    computed: DocumentTotals,
    journal: Journal,
    voucher_no: str,
    financial_year: int,
    created_by_user_id: int | None = None,
    is_credit: bool = False,
) -> Transaction:
    """The double entry behind an issued invoice or partial credit note.

    For an invoice: debit 1500 kundefordringer with gross, credit each revenue
    account with its net (after document allowance), credit 2700 utgående mva
    with the tax. For a credit note (``is_credit=True``): the exact mirror
    (credit 1500, debit each revenue account with debit tax information, debit
    2700) so MVA-melding and kundereskontro net to the exact øre.

    Lines are grouped by the exact EN 16931 VAT breakdown bucket used in
    :func:`myntos.domain.faktura.totals.totals`, then split across
    ``(tax_code, income_account_number)`` via :func:`allocate_amount` so
    voucher net and VAT totals agree with ``computed`` to the exact øre even
    with document-level discounts and custom product revenue accounts.
    """
    assert document.issue_date is not None  # noqa: S101 - set before this
    nok = nok_restatement(document, computed)
    if nok is None:  # pragma: no cover - compliance checks exchange_rate before issue
        raise posting.PostingError(
            f"mangler gyldig valutakurs for {document.currency_code} ved bokføring"
        )
    is_foreign = document.currency_code != "NOK"

    bucket_lines: dict[tuple[str, Decimal], list[SalesDocumentLine]] = {}
    all_tax_codes: set[str] = set()
    for line in document.lines:
        treatment = category_for(line.tax_code, reverse_charge=document.reverse_charge)
        rate = line.tax_rate if treatment.category is VatCategory.STANDARD else ZERO
        bucket_lines.setdefault((treatment.category.value, rate), []).append(line)
        all_tax_codes.add(line.tax_code)

    numbers = {RECEIVABLES_ACCOUNT, OUTPUT_VAT_ACCOUNT} | {
        line.income_account_number for line in document.lines
    }
    accounts = await _accounts(db, company, numbers)
    tax_codes = await _tax_codes(db, company, all_tax_codes)

    party = document.party
    kind_label = "Kreditnota" if is_credit else "Faktura"
    label = f"{kind_label} {document.document_number}"

    receivable = TransactionLine(
        record_id="1",
        account=accounts[RECEIVABLES_ACCOUNT],
        party=party,
        description=f"{label}, {document.buyer_name}",
        debit=ZERO if is_credit else nok.payable_nok,
        credit=nok.payable_nok if is_credit else ZERO,
        currency_code=document.currency_code,
        currency_amount=computed.payable if is_foreign else None,
        exchange_rate=nok.exchange_rate if is_foreign else None,
    )
    lines = [receivable]

    allowance_by_bucket = {
        (item.category.value, item.rate): item.amount for item in computed.allowances
    }
    vat_total = ZERO
    next_record_id = 2

    for subtotal, nok_subtotal in zip(computed.subtotals, nok.subtotals, strict=True):
        bucket_key = (subtotal.category.value, subtotal.rate)
        group = bucket_lines.get(bucket_key, [])
        if not group:
            continue

        subgroups: dict[tuple[str, str], Decimal] = {}
        for line in group:
            sg_key = (line.tax_code, line.income_account_number)
            subgroups[sg_key] = subgroups.get(sg_key, ZERO) + line.net_amount

        ordered_sg = sorted(subgroups.items())
        sg_bases = [basis for _, basis in ordered_sg]
        bucket_allowance = allowance_by_bucket.get(bucket_key, ZERO)
        sg_allowances = allocate_amount(bucket_allowance, sg_bases, caps=sg_bases)
        sg_nets = [basis - allow for basis, allow in zip(sg_bases, sg_allowances, strict=True)]
        if is_foreign:
            sg_nets_nok = allocate_amount(nok_subtotal.taxable_amount_nok, sg_nets)
            sg_vats_nok = allocate_amount(nok_subtotal.tax_amount_nok, sg_nets_nok)
        else:
            sg_nets_nok = sg_nets
            sg_vats_nok = allocate_amount(subtotal.tax_amount, sg_nets)

        for (tax_code, account_number), net_foreign, net_nok, vat_nok in zip(
            [k for k, _ in ordered_sg], sg_nets, sg_nets_nok, sg_vats_nok, strict=True
        ):
            if net_nok == ZERO:
                continue
            vat_total += vat_nok
            income = TransactionLine(
                record_id=str(next_record_id),
                account=accounts[account_number],
                party=party,
                description=label,
                debit=net_nok if is_credit else ZERO,
                credit=ZERO if is_credit else net_nok,
                currency_code=document.currency_code,
                currency_amount=net_foreign if is_foreign else None,
                exchange_rate=nok.exchange_rate if is_foreign else None,
            )
            posting.set_tax_information(
                income,
                tax_code=tax_codes[tax_code],
                rate=subtotal.rate,
                basis=net_nok,
                amount=vat_nok,
            )
            lines.append(income)
            next_record_id += 1

    if vat_total != nok.tax_total_nok:  # pragma: no cover - guards a partition bug
        raise posting.PostingError(
            f"merverdiavgiften i bilaget ({vat_total}) er ikke den samme som på "
            f"dokumentet ({nok.tax_total_nok})"
        )
    if vat_total > ZERO:
        lines.append(
            TransactionLine(
                record_id=str(next_record_id),
                account=accounts[OUTPUT_VAT_ACCOUNT],
                description=f"Utgående mva, {label}",
                debit=vat_total if is_credit else ZERO,
                credit=ZERO if is_credit else vat_total,
            )
        )

    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=voucher_no,
        financial_year=financial_year,
        period=document.issue_date.month,
        transaction_date=document.issue_date,
        gl_posting_date=document.issue_date,
        description=f"{label}, {document.buyer_name}",
        voucher_type=document.document_type.value,
        # SAF-T SourceDocumentID: the invoice/credit note number this entry documents.
        source_document_id=document.document_number,
        created_by_user_id=created_by_user_id,
    )
    transaction.lines = lines
    return transaction


async def _tax_codes(db: AsyncSession, company: Company, codes: set[str]) -> dict[str, TaxCode]:
    found = await db.scalars(
        select(TaxCode).where(
            TaxCode.company_id == company.id,
            TaxCode.code.in_(codes),
        )
    )
    resolved = {tax.code: tax for tax in found}
    missing = codes - resolved.keys()
    if missing:
        raise UnknownTaxCodeError(
            f"mva-kodene {', '.join(sorted(missing))} finnes ikke for dette selskapet"
        )
    return resolved


async def _voucher_number(db: AsyncSession, journal: Journal, year: int) -> str:
    """The next bilagsnummer in the sales journal, matching the register's format."""
    return await ledger_service._next_voucher_number(db, journal.id, year)


async def issue(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    user_id: int | None = None,
    today: date | None = None,
    now: datetime | None = None,
    peppol_setup_required: bool = False,
) -> SalesDocument:
    """Issue a draft: check it, number it, post it, and file it.

    The order is not negotiable. Compliance runs **first**, on the document as it
    stands, because everything after it is irreversible — there is no way to take
    a number back out of the series, and no edit path to fix a posted voucher.

    ``today`` and ``now`` are parameters rather than clock reads so a caller — a
    test, or a future backdated-issue feature — decides what the document's date
    is, and so the e-invoice rule's cutover can be exercised from both sides.
    """
    # Lock the draft row before checking status or calling Norges Bank so two
    # concurrent issue() calls cannot both pass _assert_draft and allocate two
    # invoice numbers / duplicate SALG vouchers.
    locked = await db.scalar(
        select(SalesDocument)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    if locked is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")
    document = await get_document(db, company=company, document_pk=document_pk)
    _assert_draft(document)

    issue_date = today or utc_now().date()
    # Re-snapshot: the company may have been corrected since the draft started,
    # and the document has to say what is true on the supply / issue date.
    _snapshot_seller(document, company, on=document.delivery_date or issue_date)

    # Lock an exchange rate before compliance runs so foreign-currency invoices
    # automatically use Norges Bank's midkurs on/before issue_date when the user
    # did not supply a rate manually. If Norges Bank cannot be reached, leaving
    # exchange_rate=None makes compliance.check() refuse under § 5-1-1 nr. 6.
    if document.currency_code == "NOK":
        if document.exchange_rate is None:
            document.exchange_rate = Decimal("1")
        document.exchange_rate_date = None
    elif document.currency_code in SUPPORTED_CURRENCIES and document.exchange_rate is None:
        try:
            fetched = await norgesbank.rate_for(document.currency_code, on=issue_date)
        except norgesbank.RateUnavailableError:
            pass
        else:
            document.exchange_rate = fetched.kroner_per_unit
            document.exchange_rate_date = fetched.quoted_on

    draft_attachments = list(
        await db.scalars(
            select(InvoiceExtraAttachment)
            .where(
                InvoiceExtraAttachment.company_id == company.id,
                InvoiceExtraAttachment.sales_document_id == document.id,
            )
            .order_by(InvoiceExtraAttachment.id)
        )
    )

    violations = compliance.check(
        document,
        today=issue_date,
        peppol_setup_required=peppol_setup_required,
        attachments=draft_attachments,
    )
    blocking = compliance.blocking(violations)
    if blocking:
        raise InvoiceNotCompliantError(blocking)

    # Load all EHF-compatible attachment payloads from storage BEFORE allocating
    # a document number or posting to the ledger, so a missing blob cannot leave
    # a half-built invoice or consume a number from the gapless series.
    embedded_rows: list[InvoiceExtraAttachment] = []
    ehf_attachments: list[ehf.EhfAttachment] = []
    for att in draft_attachments:
        if att.content_type not in ehf.EHF_ALLOWED_MIME_TYPES:
            continue
        try:
            raw_bytes = await storage.load(att.storage_key)
        except ObjectNotFoundError as exc:
            logger.exception("Missing draft invoice attachment blob %s at issue", att.id)
            raise InvalidInvoiceAttachmentError(
                f"vedlegget «{att.filename}» ble ikke funnet i lagringen; fjern det eller last "
                f"det opp på nytt før utstedelse"
            ) from exc
        embedded_rows.append(att)
        ehf_attachments.append(
            ehf.EhfAttachment(
                id=f"VEDLEGG-{len(ehf_attachments) + 1}",
                filename=att.filename,
                mime_type=att.content_type,
                content=raw_bytes,
                description=att.description,
            )
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, issue_date.year, on=issue_date
    )
    document.document_number = await _next_document_number(db, company)
    document.issue_date = issue_date
    document.issued_at = now or utc_now()
    document.status = InvoiceStatus.UTSTEDT

    # The KID, now that there is a number for it to carry. Here rather than in
    # the API layer because it has to be set before the EHF and the PDF are
    # rendered below — a payment reference the printed invoice does not show is
    # a payment nobody can reconcile.
    if document.payment_reference_auto:
        document.payment_reference = kid.for_document_number(
            document.document_number, issue_date=issue_date
        )

    computed = totals(document)
    journal = await _sales_journal(db, company)
    transaction = await _build_voucher(
        db,
        company=company,
        document=document,
        computed=computed,
        journal=journal,
        voucher_no=await _voucher_number(db, journal, financial_year.year),
        financial_year=financial_year.year,
        created_by_user_id=user_id,
    )
    posting.post(transaction, now=document.issued_at)
    db.add(transaction)
    await db.flush()
    document.transaction_pk = transaction.id

    # Frozen here, not regenerated on download: from 2027 this XML *is* the sales
    # document for a business customer, and a document that is rebuilt on every
    # request is one that can quietly change after it was sent.
    document.ehf_xml = ehf.render(document, attachments=ehf_attachments)
    for att in embedded_rows:
        att.included_in_ehf = True
    await _archive_pdf(
        db,
        storage,
        company=company,
        document=document,
        transaction=transaction,
        user_id=user_id,
        attachment_names=[att.filename for att in draft_attachments],
    )
    await db.flush()
    return document


async def _archive_pdf(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document: SalesDocument,
    transaction: Transaction,
    user_id: int | None,
    attachment_names: Sequence[str] = (),
) -> None:
    """File the rendered PDF in the append-only bilag archive.

    The sales document has to be kept for five years in a form that can be read
    (bokføringsloven § 13). The EHF XML is kept on the row, but XML is not what a
    person opens in 2031 — so the readable copy goes into the same archive as
    every uploaded bilag, attached to the voucher it documents.

    The voucher is passed in rather than reached through
    ``document.transaction``: that relationship is lazy, and touching a lazy
    relationship on an async session raises rather than loading it.
    """
    logo = await logo_service.load_logo(storage, company=company)
    await bilag_service.attach_document(
        db,
        storage,
        company=company,
        transaction=transaction,
        content=pdf.render(document, logo=logo, attachment_names=attachment_names),
        filename=pdf.filename_for(document),
        uploaded_by_user_id=user_id,
    )


# --- Crediting -------------------------------------------------------------------------


async def credit_note(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    note: str | None = None,
    lines: Sequence[LineInput] | None = None,
    document_discount_rate: Decimal | None = None,
    document_discount_amount: Decimal | None = None,
    user_id: int | None = None,
    today: date | None = None,
    now: datetime | None = None,
) -> SalesDocument:
    """Credit an issued faktura in full or in part with a kreditnota (§ 5-2-7).

    When ``lines`` is omitted, issues a 1-click full credit note mirroring the
    original invoice and reversing its voucher through
    :func:`~myntos.domain.ledger.posting.build_reversal` (keeping
    ``reverses_transaction_pk`` set).

    When ``lines`` is supplied, issues a partial (or custom-line) credit note
    provided the cumulative gross credited across all credit notes for this
    invoice never exceeds the original invoice's payable total. The partial
    credit note posts a balanced ``SALG`` voucher crediting 1500 and debiting
    revenue + output VAT to the exact øre.
    """
    await db.execute(
        select(SalesDocument.id)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    original = await get_document(db, company=company, document_pk=document_pk)
    if original.is_credit_note:
        raise NotCreditableError("en kreditnota kan ikke krediteres")
    if not original.is_issued:
        raise NotCreditableError(
            "fakturaen er ikke utstedt ennå; et utkast slettes i stedet for å krediteres"
        )

    existing_credits = list(
        await db.scalars(_document_query().where(SalesDocument.credits_document_pk == original.id))
    )
    original_total = totals(original).payable
    credited_so_far = sum((totals(cn).payable for cn in existing_credits), start=ZERO)
    remaining_creditable = original_total - credited_so_far
    if remaining_creditable <= ZERO:
        raise AlreadyCreditedError("fakturaen er allerede kreditert")

    issue_date = today or utc_now().date()
    issued_at = now or utc_now()
    is_partial_custom = lines is not None

    unit_label = "kr" if original.currency_code == "NOK" else original.currency_code
    if not is_partial_custom:
        if existing_credits:
            raise CreditExceedsInvoiceError(
                f"faktura {original.document_number} er allerede delvis kreditert med "
                f"{credited_so_far:.2f} {unit_label}; oppgi egne linjer for å kreditere "
                f"restbeløpet på {remaining_creditable:.2f} {unit_label}"
            )
        credit_lines = [
            SalesDocumentLine(
                line_no=line.line_no,
                description=line.description,
                quantity=line.quantity,
                unit_code=line.unit_code,
                unit_price=line.unit_price,
                discount_rate=line.discount_rate,
                tax_code=line.tax_code,
                tax_rate=line.tax_rate,
                income_account_number=line.income_account_number,
                net_amount=line.net_amount,
                vat_amount=line.vat_amount,
            )
            for line in original.lines
        ]
        credit_doc_rate = original.document_discount_rate
        credit_doc_amount = original.document_discount_amount
    else:
        if not lines:
            raise InvalidLineError("kreditnotaen må ha minst en linje")
        for item in lines:
            if not item.description.strip():
                raise InvalidLineError("linjebeskrivelsen kan ikke være tom")
        priced_on = original.delivery_date or original.issue_date or issue_date
        credit_lines = await _build_lines(db, company, lines, priced_on=priced_on)
        credit_doc_rate, credit_doc_amount = _validate_document_discount(
            document_discount_rate if document_discount_rate is not None else ZERO,
            document_discount_amount if document_discount_amount is not None else ZERO,
            lines=credit_lines,
        )

    default_note = (
        f"Credit note for invoice {original.document_number}"
        if original.language == "en"
        else f"Kreditering av faktura {original.document_number}"
    )

    credit = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.KREDITNOTA,
        status=InvoiceStatus.UTSTEDT,
        document_number=await _next_document_number(db, company),
        issue_date=issue_date,
        issued_at=issued_at,
        credits_document_pk=original.id,
        party_id=original.party_id,
        buyer_name=original.buyer_name,
        buyer_orgnr=original.buyer_orgnr,
        buyer_address_line=original.buyer_address_line,
        buyer_postal_code=original.buyer_postal_code,
        buyer_city=original.buyer_city,
        buyer_country=original.buyer_country,
        buyer_is_business=original.buyer_is_business,
        seller_name=original.seller_name,
        seller_orgnr=original.seller_orgnr,
        seller_address_line=original.seller_address_line,
        seller_postal_code=original.seller_postal_code,
        seller_city=original.seller_city,
        seller_country=original.seller_country,
        seller_vat_registered=original.seller_vat_registered,
        seller_in_foretaksregisteret=original.seller_in_foretaksregisteret,
        seller_organisation_form=original.seller_organisation_form,
        seller_bank_account=original.seller_bank_account,
        seller_iban=original.seller_iban,
        seller_bic=original.seller_bic,
        bank_account_id=original.bank_account_id,
        delivery_date=original.delivery_date,
        delivery_place=original.delivery_place,
        currency_code=original.currency_code,
        exchange_rate=original.exchange_rate,
        exchange_rate_date=original.exchange_rate_date,
        buyer_reference=original.buyer_reference,
        order_reference=original.order_reference,
        payment_reference_auto=False,
        reverse_charge=original.reverse_charge,
        document_discount_rate=credit_doc_rate,
        document_discount_amount=credit_doc_amount,
        language=original.language,
        note=note or default_note,
    )
    credit.lines = credit_lines

    credit_computed = totals(credit)
    if credit_computed.payable <= ZERO:
        raise InvalidLineError("kreditnotaen må ha et beløp større enn null")
    if not original.seller_vat_registered and credit_computed.tax_total > ZERO:
        raise InvalidLineError(
            "selskapet var ikke mva-registrert på fakturaen og kan ikke kreditere merverdiavgift"
        )
    if credit_computed.payable > remaining_creditable:
        raise CreditExceedsInvoiceError(
            f"kreditnotaen ({credit_computed.payable:.2f} {unit_label}) overstiger gjenstående "
            f"krediterbart beløp ({remaining_creditable:.2f} {unit_label}) på faktura "
            f"{original.document_number}"
        )

    db.add(credit)
    await db.flush()

    if original.transaction_pk is not None:
        if not is_partial_custom:
            voucher = await _reverse_voucher(
                db,
                company=company,
                original_pk=original.transaction_pk,
                on=issue_date,
                created_by_user_id=user_id,
            )
        else:
            financial_year = await ledger_service.ensure_financial_year(
                db, company, issue_date.year, on=issue_date
            )
            journal = await _sales_journal(db, company)
            # Ensure credit.party is attached for voucher creation without lazy-loading.
            credit.party = original.party
            voucher = await _build_voucher(
                db,
                company=company,
                document=credit,
                computed=credit_computed,
                journal=journal,
                voucher_no=await _voucher_number(db, journal, financial_year.year),
                financial_year=financial_year.year,
                created_by_user_id=user_id,
                is_credit=True,
            )
        posting.post(voucher, now=issued_at)
        db.add(voucher)
        await db.flush()
        credit.transaction_pk = voucher.id
        credit.ehf_xml = ehf.render(credit, original)
        await _archive_pdf(
            db, storage, company=company, document=credit, transaction=voucher, user_id=user_id
        )
    else:  # pragma: no cover - unreachable through the public API
        credit.ehf_xml = ehf.render(credit, original)
    await db.flush()
    return credit


async def _reverse_voucher(
    db: AsyncSession,
    *,
    company: Company,
    original_pk: int,
    on: date,
    created_by_user_id: int | None = None,
) -> Transaction:
    """Build the reversing voucher for the invoice's ledger entry.

    Dated on the credit note's own date rather than the invoice's: unlike a
    mistyped payment, a credited invoice is not an error being erased but a
    change that happened later, and backdating it into a period that may already
    have been reported would restate an MVA-melding that was correct when filed.
    """
    original = await ledger_service.get_voucher(db, company=company, voucher_pk=original_pk)
    financial_year = await ledger_service.ensure_financial_year(db, company, on.year, on=on)
    journal = await _sales_journal(db, company)
    reversal = posting.build_reversal(
        original,
        transaction_id=await _voucher_number(db, journal, financial_year.year),
        gl_posting_date=on,
        period=on.month,
        financial_year=financial_year.year,
    )
    reversal.transaction_date = on
    reversal.reverses_transaction_pk = original.id
    # The person crediting, not the person who invoiced. Those differ often
    # enough — a colleague credits what somebody else sent — that copying the
    # original's author would misattribute the correction.
    reversal.created_by_user_id = created_by_user_id
    return reversal


# --- Presentation helpers ---------------------------------------------------------------


def check_now(
    document: SalesDocument,
    *,
    today: date | None = None,
    peppol_setup_required: bool = False,
    attachments: Sequence[compliance.AttachmentLike] = (),
) -> list[compliance.Violation]:
    """What still stands between this draft and a lawful issue."""
    return compliance.check(
        document,
        today=today or utc_now().date(),
        peppol_setup_required=peppol_setup_required,
        attachments=attachments,
    )
