"""Writing, issuing and crediting a salgsdokument.

Everything that touches the database lives here; the API layer maps HTTP onto
these functions and their errors. Like the other services, nothing commits: the
request owns the transaction, so "assign the number, post the voucher, archive
the PDF" cannot half-happen. That matters more here than anywhere else in the
system: a number handed out without a posted voucher behind it is a gap in the
series, and a gap is what an auditor reads as a deleted invoice.

The lifecycle is deliberately short:

**Draft.** Free to edit, has no number, is not in the books, and is nobody's
document but ours. Compliance is not checked: a half-written invoice is allowed
to be half-written.

**Issue.** The one irreversible step. It checks § 5-1 in full
(:mod:`myntos.domain.faktura.compliance`), takes the next number from the
company's series, posts the double entry, freezes the EHF XML, and files the PDF
in the append-only bilag archive. After it, nothing about the document changes.

**Kreditnota.** The only correction. § 5-2-7 requires a sales document that is
being replaced to be reversed by a credit note, so this issues a mirror document
and posts the reversing voucher through the ledger's own
:func:`~myntos.domain.ledger.posting.build_reversal`, which is what keeps the
credit note visible as a reversal to the SAF-T export and to the cash-flow
listing, rather than as a second invoice that happens to have negative-looking
amounts.

Crediting is all-or-nothing. A partial credit is a different document with its
own lines, and pretending a full reversal covers it would leave the ledger and
the paper disagreeing about how much was actually credited.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, undefer

from myntos.core import holidays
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
    InvalidInvoiceDateError,
    InvalidLanguageError,
    InvalidLineError,
    InvalidNumberSeriesError,
    InvoiceDateChangeNotAllowedError,
    InvoiceNotCompliantError,
    InvoiceNotDraftError,
    InvoiceNotFoundError,
    NotACustomerError,
    NotCreditableError,
    NumberSeriesConflictError,
    UnsupportedCurrencyError,
)
from myntos.domain.faktura.models import (
    DEFAULT_DOCUMENT_NUMBER_FORMAT,
    DEFAULT_LANGUAGE,
    DEFAULT_PAYMENT_TERM_DAYS,
    DEFAULT_SEQUENTIAL_DIGITS,
    DEFAULT_UNIT_CODE,
    DEFAULT_YEAR_DIGITS,
    DEFAULT_YEAR_SEPARATOR,
    MAX_SEQUENTIAL_DIGITS,
    MAX_YEAR_DIGITS,
    MIN_SEQUENTIAL_DIGITS,
    MIN_YEAR_DIGITS,
    SUPPORTED_CURRENCIES,
    SUPPORTED_LANGUAGES,
    VALID_YEAR_SEPARATORS,
    DocumentNumberFormat,
    DocumentSeries,
    DocumentType,
    DocumentYearSeries,
    InvoiceStatus,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.portal_errors import InvalidInvoiceAttachmentError
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
    DocumentShareLink,
    InvoiceExtraAttachment,
    ShareDocumentKind,
)
from myntos.domain.faktura.totals import (
    DocumentTotals,
    allocate_amount,
    line_net,
    nok_restatement,
    totals,
)
from myntos.domain.faktura.vat import VatCategory, category_for
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import period_locks, posting, vatstatus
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
    FinancialYear,
    Journal,
    Party,
    PartyType,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.peppol.models import PeppolTransmission, TransmissionStatus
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


def _normalize_note(note: str | None) -> str | None:
    """Normalise pasted line endings while keeping intentional blank lines."""
    if note is None:
        return None
    normalised = note.replace("\r\n", "\n").replace("\r", "\n").strip()
    return normalised or None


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
    found: the same answer as one that never existed. Pass ``include_ehf=True``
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
    one list ordered by id, which for this table is the same as chronological,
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
    primary key alone: the hole docs/company-isolation.md is about.
    """
    if document.bank_account_id is not None:
        for account in company.bank_accounts:
            if account.id == document.bank_account_id:
                return account
    return company.primary_bank_account


def _snapshot_seller(document: SalesDocument, company: Company, *, on: date | None = None) -> None:
    """Copy the seller's details onto the document.

    Called whenever the draft is written (created or changed) and again at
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
    # (following the company's primary), and that is the point: pinning a draft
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


def _validate_issue_date(value: date) -> date:
    if not 2000 <= value.year <= 2100:
        raise InvalidInvoiceDateError(f"fakturadatoen {value.isoformat()} er utenfor gyldig område")
    return value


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
        if company.is_private and rate > ZERO:
            raise InvalidLineError(
                "privatperson uten organisasjonsnummer kan ikke beregne merverdiavgift på "
                "fakturalinjer. Bruk mva-kode 0 (Ikke mva-registrert)"
            )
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
    issue_date: date | None = None,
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
    chosen_issue_date = _validate_issue_date(issue_date) if issue_date is not None else None
    effective_issue_anchor = chosen_issue_date or now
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

    built_lines = await _build_lines(
        db, company, lines, priced_on=delivery_date or effective_issue_anchor
    )
    checked_doc_rate, checked_doc_amount = _validate_document_discount(
        document_discount_rate, document_discount_amount, lines=built_lines
    )

    document = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTKAST,
        buyer_name=(buyer_name or "").strip(),
        buyer_is_business=buyer_is_business,
        issue_date=chosen_issue_date,
        delivery_date=delivery_date,
        delivery_place=delivery_place,
        due_date=due_date or effective_issue_anchor + timedelta(days=DEFAULT_PAYMENT_TERM_DAYS),
        currency_code=resolved_currency,
        exchange_rate=resolved_exchange_rate,
        exchange_rate_date=resolved_exchange_rate_date,
        buyer_reference=buyer_reference,
        order_reference=order_reference,
        # A manual reference and an automatic one are mutually exclusive.
        payment_reference=None if payment_reference_auto else (payment_reference or None),
        payment_reference_auto=payment_reference_auto,
        note=_normalize_note(note),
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
    _snapshot_seller(document, company, on=delivery_date or effective_issue_anchor)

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
    issue_date: date | None = None,
    clear_issue_date: bool = False,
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
    if clear_issue_date:
        document.issue_date = None
    elif issue_date is not None:
        document.issue_date = _validate_issue_date(issue_date)
    if delivery_date is not None:
        document.delivery_date = delivery_date
    effective_anchor = document.delivery_date or document.issue_date or today or utc_now().date()
    _snapshot_seller(document, company, on=effective_anchor)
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
        document.note = _normalize_note(note)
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
            priced_on=effective_anchor,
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
    document is refused; that one is corrected with a kreditnota.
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


async def copy_as_draft(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    today: date | None = None,
) -> SalesDocument:
    """Create a fresh draft sales invoice copied from an existing document.

    Copies buyer details, line items, discounts, currency, language, references,
    delivery place, note (for invoices, not credit notes' reversal wording), and
    bank account choice (falling back to the current primary account if closed).

    Never copies fields that belong to a single issued document: document number,
    issue date, ledger voucher, frozen EHF XML, attachments, old KID (automatic
    KID is regenerated at issue; manual KID is cleared so two invoices never
    collide in OCR reconciliation), or stale foreign-currency exchange rates.
    """
    source = await get_document(db, company=company, document_pk=document_pk)
    now = today or utc_now().date()

    # Preserve the original payment-term span (e.g. 30 days) when sensible,
    # anchored to today so a copied invoice never inherits a past due date.
    term_days = DEFAULT_PAYMENT_TERM_DAYS
    anchor = source.issue_date or source.delivery_date
    if source.due_date is not None and anchor is not None:
        delta = (source.due_date - anchor).days
        if 0 <= delta <= 365:
            term_days = delta

    active_bank_account_pk = (
        source.bank_account_id
        if source.bank_account_id is not None
        and any(acc.id == source.bank_account_id for acc in company.bank_accounts)
        else None
    )

    copied_lines = [
        LineInput(
            description=line.description,
            quantity=line.quantity,
            unit_price=line.unit_price,
            tax_code=line.tax_code,
            unit_code=line.unit_code,
            discount_rate=line.discount_rate,
            income_account_number=line.income_account_number,
        )
        for line in source.lines
    ]

    return await create_draft(
        db,
        company=company,
        party_pk=source.party_id,
        buyer_name=None if source.party_id is not None else source.buyer_name,
        buyer_orgnr=None if source.party_id is not None else source.buyer_orgnr,
        buyer_address_line=None if source.party_id is not None else source.buyer_address_line,
        buyer_postal_code=None if source.party_id is not None else source.buyer_postal_code,
        buyer_city=None if source.party_id is not None else source.buyer_city,
        buyer_country=None if source.party_id is not None else source.buyer_country,
        buyer_is_business=source.buyer_is_business,
        delivery_date=now,
        delivery_place=source.delivery_place,
        due_date=now + timedelta(days=term_days),
        buyer_reference=source.buyer_reference,
        order_reference=source.order_reference,
        payment_reference=None,
        payment_reference_auto=source.payment_reference_auto,
        bank_account_pk=active_bank_account_pk,
        note=None if source.is_credit_note else source.note,
        reverse_charge=source.reverse_charge,
        document_discount_rate=source.document_discount_rate,
        document_discount_amount=source.document_discount_amount,
        language=source.language,
        currency_code=source.currency_code,
        exchange_rate=None,
        exchange_rate_date=None,
        lines=copied_lines,
        today=now,
    )


def _assert_draft(document: SalesDocument) -> None:
    if document.is_issued:
        raise InvoiceNotDraftError(
            f"faktura {document.document_number} er utstedt og kan ikke endres; "
            f"en utstedt faktura rettes med kreditnota"
        )


# --- Issuing -------------------------------------------------------------------------

_MAX_SERIES_NUMBER = 999_999_999


@dataclass(frozen=True)
class NumberSeriesStatus:
    """Snapshot of a company's invoice numbering settings and § 5-1-3 bounds."""

    number_format: DocumentNumberFormat
    sequence_digits: int
    year_digits: int
    year_separator: str
    sequential_digits: int
    current_year: int
    next_number: int
    next_document_number: str
    minimum_next_number: int
    highest_issued_number: int | None
    sequential_next_number: int
    sequential_minimum_next_number: int
    sequential_highest_issued: int | None
    year_next_number: int
    year_minimum_next_number: int
    year_highest_issued: int | None
    issued_count: int


def format_document_number(
    number_format: DocumentNumberFormat,
    sequence: int,
    *,
    year: int,
    year_digits: int = DEFAULT_YEAR_DIGITS,
    year_separator: str = DEFAULT_YEAR_SEPARATOR,
    sequential_digits: int = DEFAULT_SEQUENTIAL_DIGITS,
) -> str:
    """Format a sequence integer according to ``number_format`` and digit settings.

    ``YEAR_SEQUENCE`` prefixes the four-digit calendar year and optional
    separator (``"-"`` or ``""``), zero-padding the sequence to at least
    ``year_digits`` (2..6, growing naturally past the width without truncation).
    ``SEQUENTIAL`` outputs plain integers when ``sequential_digits == 1``
    (``1, 2, 1051``) or zero-padded integers for ``2..6`` (``0001, 0002``).
    """
    if number_format is DocumentNumberFormat.YEAR_SEQUENCE:
        return f"{year}{year_separator}{sequence:0{year_digits}d}"
    if sequential_digits > 1:
        return f"{sequence:0{sequential_digits}d}"
    return str(sequence)


def _unseparated_year_sequence(
    num: str,
    issue_date: date | None,
    year_series_by_year: dict[int, int],
) -> tuple[int, int] | None:
    """Detect a ``YYYYNNNN`` number issued in ``year_sequence`` without a hyphen.

    Pure-digit numbers can come from either ``sequential`` or unseparated
    ``year_sequence`` (e.g. ``20260001``). Checking that the company has an
    active per-year counter row for ``issue_date.year`` whose counter already
    passed the suffix keeps unseparated yearly invoices out of the sequential
    floor calculation (so switching to ``sequential`` does not force a jump
    past 20 260 001).
    """
    if not num.isdigit() or issue_date is None or len(num) < 6:
        return None
    year_prefix = str(issue_date.year)
    if not num.startswith(year_prefix):
        return None
    year_next = year_series_by_year.get(issue_date.year)
    if year_next is None or year_next <= 1:
        return None
    seq = int(num[4:])
    if 1 <= seq < year_next:
        return (issue_date.year, seq)
    return None


def _highest_issued_in_mode(
    issued_docs: Sequence[tuple[str, date | None]],
    *,
    number_format: DocumentNumberFormat,
    year: int,
    year_series_by_year: dict[int, int],
) -> int | None:
    if number_format is DocumentNumberFormat.SEQUENTIAL:
        parsed = [
            int(num)
            for num, doc_date in issued_docs
            if num.isdigit()
            and _unseparated_year_sequence(num, doc_date, year_series_by_year) is None
        ]
        return max(parsed) if parsed else None
    hyphen_pattern = re.compile(rf"^{year}-(\d+)$")
    parsed_year: list[int] = []
    for num, doc_date in issued_docs:
        if (m := hyphen_pattern.match(num)) is not None:
            parsed_year.append(int(m.group(1)))
            continue
        unsep = _unseparated_year_sequence(num, doc_date, year_series_by_year)
        if unsep is not None and unsep[0] == year:
            parsed_year.append(unsep[1])
    return max(parsed_year) if parsed_year else None


async def _issued_documents_meta(
    db: AsyncSession, company: Company
) -> list[tuple[str, date | None]]:
    rows = await db.execute(
        select(SalesDocument.document_number, SalesDocument.issue_date).where(
            SalesDocument.company_id == company.id,
            SalesDocument.status == InvoiceStatus.UTSTEDT,
            SalesDocument.document_number.is_not(None),
        )
    )
    return [(num, doc_date) for num, doc_date in rows if num is not None]


async def _year_series_map(db: AsyncSession, company: Company) -> dict[int, int]:
    rows = await db.execute(
        select(DocumentYearSeries.year, DocumentYearSeries.next_number).where(
            DocumentYearSeries.company_id == company.id
        )
    )
    return {int(year): int(nxt) for year, nxt in rows}


async def _next_document_number(db: AsyncSession, company: Company, *, issue_date: date) -> str:
    """Take the next number from the company's series for ``issue_date``.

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
        series = DocumentSeries(
            company_id=company.id,
            number_format=DEFAULT_DOCUMENT_NUMBER_FORMAT,
            year_digits=DEFAULT_YEAR_DIGITS,
            year_separator=DEFAULT_YEAR_SEPARATOR,
            sequential_digits=DEFAULT_SEQUENTIAL_DIGITS,
            next_number=1,
        )
        db.add(series)
        await db.flush()

    if series.number_format is DocumentNumberFormat.YEAR_SEQUENCE:
        year = issue_date.year
        year_series = await db.scalar(
            select(DocumentYearSeries)
            .where(
                DocumentYearSeries.company_id == company.id,
                DocumentYearSeries.year == year,
            )
            .with_for_update()
        )
        if year_series is None:
            year_series = DocumentYearSeries(company_id=company.id, year=year, next_number=1)
            db.add(year_series)
            await db.flush()
        number = year_series.next_number
        year_series.next_number = number + 1
        await db.flush()
        return format_document_number(
            series.number_format,
            number,
            year=year,
            year_digits=series.year_digits,
            year_separator=series.year_separator,
            sequential_digits=series.sequential_digits,
        )

    number = series.next_number
    series.next_number = number + 1
    await db.flush()
    return format_document_number(
        series.number_format,
        number,
        year=issue_date.year,
        year_digits=series.year_digits,
        year_separator=series.year_separator,
        sequential_digits=series.sequential_digits,
    )


async def peek_next_document_number(
    db: AsyncSession, *, company: Company, on: date | None = None, offset: int = 0
) -> str:
    """What :func:`_next_document_number` would hand out on ``on``, without taking it.

    No lock and no write, because this is a preview for a form and not a claim on
    the series. Two people looking at a new invoice at the same time see the same
    number, and whichever issues first gets it, which is the honest outcome. The
    alternative, reserving on sight, would let an abandoned draft take a number
    out of the series and leave the gap an auditor reads as a deleted invoice.

    A company that has never configured or issued anything yet has no series row;
    new companies default to ``YEAR_SEQUENCE`` (``YYYY-0001``).
    """
    effective_date = on or utc_now().date()
    series = await db.scalar(select(DocumentSeries).where(DocumentSeries.company_id == company.id))
    fmt = series.number_format if series is not None else DEFAULT_DOCUMENT_NUMBER_FORMAT
    year_digits = series.year_digits if series is not None else DEFAULT_YEAR_DIGITS
    year_separator = series.year_separator if series is not None else DEFAULT_YEAR_SEPARATOR
    sequential_digits = (
        series.sequential_digits if series is not None else DEFAULT_SEQUENTIAL_DIGITS
    )
    if fmt is DocumentNumberFormat.YEAR_SEQUENCE:
        year_next = await db.scalar(
            select(DocumentYearSeries.next_number).where(
                DocumentYearSeries.company_id == company.id,
                DocumentYearSeries.year == effective_date.year,
            )
        )
        return format_document_number(
            fmt,
            (year_next if year_next is not None else 1) + offset,
            year=effective_date.year,
            year_digits=year_digits,
            year_separator=year_separator,
            sequential_digits=sequential_digits,
        )
    seq_next = series.next_number if series is not None else 1
    return format_document_number(
        fmt,
        seq_next + offset,
        year=effective_date.year,
        year_digits=year_digits,
        year_separator=year_separator,
        sequential_digits=sequential_digits,
    )


async def peek_next_number(db: AsyncSession, *, company: Company, on: date | None = None) -> int:
    """The next sequence integer in the company's active series without taking it."""
    effective_date = on or utc_now().date()
    series = await db.scalar(select(DocumentSeries).where(DocumentSeries.company_id == company.id))
    fmt = series.number_format if series is not None else DEFAULT_DOCUMENT_NUMBER_FORMAT
    if fmt is DocumentNumberFormat.YEAR_SEQUENCE:
        year_next = await db.scalar(
            select(DocumentYearSeries.next_number).where(
                DocumentYearSeries.company_id == company.id,
                DocumentYearSeries.year == effective_date.year,
            )
        )
        return year_next if year_next is not None else 1
    return series.next_number if series is not None else 1


async def get_number_series(
    db: AsyncSession,
    *,
    company: Company,
    today: date | None = None,
) -> NumberSeriesStatus:
    """Read the company's invoice numbering configuration and § 5-1-3 bounds."""
    effective_date = today or utc_now().date()
    year = effective_date.year
    series = await db.scalar(select(DocumentSeries).where(DocumentSeries.company_id == company.id))
    year_series_by_year = await _year_series_map(db, company)
    issued_docs = await _issued_documents_meta(db, company)

    fmt = series.number_format if series is not None else DEFAULT_DOCUMENT_NUMBER_FORMAT
    year_digits = series.year_digits if series is not None else DEFAULT_YEAR_DIGITS
    year_separator = series.year_separator if series is not None else DEFAULT_YEAR_SEPARATOR
    sequential_digits = (
        series.sequential_digits if series is not None else DEFAULT_SEQUENTIAL_DIGITS
    )

    seq_counter = series.next_number if series is not None else 1
    seq_highest = _highest_issued_in_mode(
        issued_docs,
        number_format=DocumentNumberFormat.SEQUENTIAL,
        year=year,
        year_series_by_year=year_series_by_year,
    )
    seq_min = max(seq_counter, (seq_highest + 1) if seq_highest is not None else 1)

    year_counter = year_series_by_year.get(year, 1)
    year_highest = _highest_issued_in_mode(
        issued_docs,
        number_format=DocumentNumberFormat.YEAR_SEQUENCE,
        year=year,
        year_series_by_year=year_series_by_year,
    )
    year_min = max(year_counter, (year_highest + 1) if year_highest is not None else 1)

    if fmt is DocumentNumberFormat.YEAR_SEQUENCE:
        active_next = year_counter
        active_min = year_min
        active_highest = year_highest
        active_digits = year_digits
    else:
        active_next = seq_counter
        active_min = seq_min
        active_highest = seq_highest
        active_digits = sequential_digits

    return NumberSeriesStatus(
        number_format=fmt,
        sequence_digits=active_digits,
        year_digits=year_digits,
        year_separator=year_separator,
        sequential_digits=sequential_digits,
        current_year=year,
        next_number=active_next,
        next_document_number=format_document_number(
            fmt,
            active_next,
            year=year,
            year_digits=year_digits,
            year_separator=year_separator,
            sequential_digits=sequential_digits,
        ),
        minimum_next_number=active_min,
        highest_issued_number=active_highest,
        sequential_next_number=seq_counter,
        sequential_minimum_next_number=seq_min,
        sequential_highest_issued=seq_highest,
        year_next_number=year_counter,
        year_minimum_next_number=year_min,
        year_highest_issued=year_highest,
        issued_count=len(issued_docs),
    )


async def update_number_series(
    db: AsyncSession,
    *,
    company: Company,
    number_format: DocumentNumberFormat | None = None,
    next_number: int | None = None,
    year: int | None = None,
    sequence_digits: int | None = None,
    year_separator: str | None = None,
    today: date | None = None,
) -> NumberSeriesStatus:
    """Update a company's invoice numbering format, digit width, separator, and/or next counter.

    Enforces bokføringsforskriften § 5-1-3:
    - Already-issued documents are never altered.
    - Switching between ``year_sequence`` (e.g. ``2026-0001`` or ``20260001``)
      and ``sequential`` (e.g. ``1, 2, 3`` or ``0001, 0002``) preserves each
      format's own monotonic counter and digit preferences so neither series
      can ever collide with an already-issued number.
    - ``next_number`` may only move forward within the chosen format (and year
      for ``year_sequence``), never backwards or onto an already-issued
      document number.
    """
    effective_date = today or utc_now().date()
    if next_number is not None:
        if next_number < 1:
            raise InvalidNumberSeriesError("neste fakturanummer må være minst 1")
        if next_number > _MAX_SERIES_NUMBER:
            raise InvalidNumberSeriesError("neste fakturanummer er for høyt")
    if year is not None and not 1900 <= year <= 9999:
        raise InvalidNumberSeriesError("årstallet må være et firesifret årstall")

    series = await db.scalar(
        select(DocumentSeries).where(DocumentSeries.company_id == company.id).with_for_update()
    )
    if series is None:
        series = DocumentSeries(
            company_id=company.id,
            number_format=DEFAULT_DOCUMENT_NUMBER_FORMAT,
            year_digits=DEFAULT_YEAR_DIGITS,
            year_separator=DEFAULT_YEAR_SEPARATOR,
            sequential_digits=DEFAULT_SEQUENTIAL_DIGITS,
            next_number=1,
        )
        db.add(series)
        await db.flush()

    target_format = number_format if number_format is not None else series.number_format
    if target_format is DocumentNumberFormat.SEQUENTIAL:
        if year is not None:
            raise InvalidNumberSeriesError(
                "årstall kan bare oppgis for årstallsserien, ikke for fortløpende serie"
            )
        if year_separator is not None:
            raise InvalidNumberSeriesError(
                "skilletegn kan bare brukes sammen med årstall og løpenummer"
            )
        if sequence_digits is not None and not (
            MIN_SEQUENTIAL_DIGITS <= sequence_digits <= MAX_SEQUENTIAL_DIGITS
        ):
            raise InvalidNumberSeriesError(
                f"antall sifre for fortløpende serie må være mellom {MIN_SEQUENTIAL_DIGITS} "
                f"og {MAX_SEQUENTIAL_DIGITS}"
            )
    else:
        if sequence_digits is not None and not (
            MIN_YEAR_DIGITS <= sequence_digits <= MAX_YEAR_DIGITS
        ):
            raise InvalidNumberSeriesError(
                f"antall sifre for årstallsserien må være mellom {MIN_YEAR_DIGITS} "
                f"og {MAX_YEAR_DIGITS}"
            )
        if year_separator is not None and year_separator not in VALID_YEAR_SEPARATORS:
            raise InvalidNumberSeriesError(
                "skilletegn må være bindestrek («-») eller uten skilletegn"
            )

    target_year = year if year is not None else effective_date.year
    target_year_digits = (
        sequence_digits
        if target_format is DocumentNumberFormat.YEAR_SEQUENCE and sequence_digits is not None
        else series.year_digits
    )
    target_year_separator = (
        year_separator
        if target_format is DocumentNumberFormat.YEAR_SEQUENCE and year_separator is not None
        else series.year_separator
    )
    target_sequential_digits = (
        sequence_digits
        if target_format is DocumentNumberFormat.SEQUENTIAL and sequence_digits is not None
        else series.sequential_digits
    )

    issued_docs = await _issued_documents_meta(db, company)
    issued_set = {num for num, _ in issued_docs}
    year_series_by_year = await _year_series_map(db, company)

    if target_format is DocumentNumberFormat.YEAR_SEQUENCE:
        year_series = await db.scalar(
            select(DocumentYearSeries)
            .where(
                DocumentYearSeries.company_id == company.id,
                DocumentYearSeries.year == target_year,
            )
            .with_for_update()
        )
        current_counter = year_series.next_number if year_series is not None else 1
        highest_issued = _highest_issued_in_mode(
            issued_docs,
            number_format=DocumentNumberFormat.YEAR_SEQUENCE,
            year=target_year,
            year_series_by_year=year_series_by_year,
        )
        minimum_allowed = max(
            current_counter, (highest_issued + 1) if highest_issued is not None else 1
        )
        if next_number is not None and next_number < minimum_allowed:
            formatted_min = format_document_number(
                DocumentNumberFormat.YEAR_SEQUENCE,
                minimum_allowed,
                year=target_year,
                year_digits=target_year_digits,
                year_separator=target_year_separator,
            )
            raise NumberSeriesConflictError(
                f"kan ikke sette neste løpenummer til {next_number} for {target_year}: "
                f"fakturaserien kan ikke gå bakover (neste tillatte nummer er minst "
                f"{minimum_allowed}, dvs. {formatted_min})"
            )
        desired = max(next_number if next_number is not None else current_counter, minimum_allowed)
        candidate = format_document_number(
            DocumentNumberFormat.YEAR_SEQUENCE,
            desired,
            year=target_year,
            year_digits=target_year_digits,
            year_separator=target_year_separator,
        )
        if candidate in issued_set:
            raise NumberSeriesConflictError(
                f"fakturanummer {candidate} er allerede utstedt; velg et høyere neste nummer "
                f"eller et annet format"
            )
        series.number_format = DocumentNumberFormat.YEAR_SEQUENCE
        series.year_digits = target_year_digits
        series.year_separator = target_year_separator
        if year_series is None:
            year_series = DocumentYearSeries(
                company_id=company.id, year=target_year, next_number=desired
            )
            db.add(year_series)
        else:
            year_series.next_number = desired
    else:
        current_counter = series.next_number
        highest_issued = _highest_issued_in_mode(
            issued_docs,
            number_format=DocumentNumberFormat.SEQUENTIAL,
            year=effective_date.year,
            year_series_by_year=year_series_by_year,
        )
        minimum_allowed = max(
            current_counter, (highest_issued + 1) if highest_issued is not None else 1
        )
        if next_number is not None and next_number < minimum_allowed:
            formatted_min = format_document_number(
                DocumentNumberFormat.SEQUENTIAL,
                minimum_allowed,
                year=effective_date.year,
                sequential_digits=target_sequential_digits,
            )
            raise NumberSeriesConflictError(
                f"kan ikke sette neste fakturanummer til {next_number}: fakturaserien kan ikke "
                f"gå bakover (neste tillatte nummer er minst {minimum_allowed}, "
                f"dvs. {formatted_min})"
            )
        desired = max(next_number if next_number is not None else current_counter, minimum_allowed)
        candidate = format_document_number(
            DocumentNumberFormat.SEQUENTIAL,
            desired,
            year=effective_date.year,
            sequential_digits=target_sequential_digits,
        )
        if candidate in issued_set:
            raise NumberSeriesConflictError(
                f"fakturanummer {candidate} er allerede utstedt; velg et høyere neste nummer "
                f"eller et annet format"
            )
        series.number_format = DocumentNumberFormat.SEQUENTIAL
        series.sequential_digits = target_sequential_digits
        series.next_number = desired

    await db.flush()
    return await get_number_series(
        db,
        company=company,
        today=date(target_year, effective_date.month, min(effective_date.day, 28))
        if year is not None and year != effective_date.year
        else effective_date,
    )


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
    stands, because everything after it is irreversible: there is no way to take
    a number back out of the series, and no edit path to fix a posted voucher.

    ``today`` and ``now`` are parameters rather than clock reads so a caller (a
    test, or a future backdated-issue feature) decides what the document's date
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

    issue_date = _validate_issue_date(today or document.issue_date or utc_now().date())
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
    document.document_number = await _next_document_number(db, company, issue_date=issue_date)
    document.issue_date = issue_date
    document.issued_at = now or utc_now()
    document.status = InvoiceStatus.UTSTEDT

    # The KID, now that there is a number for it to carry. Here rather than in
    # the API layer because it has to be set before the EHF and the PDF are
    # rendered below: a payment reference the printed invoice does not show is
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
    # request is one that can quietly change after it was sent. Private
    # individuals without a 9-digit orgnr cannot issue Peppol/EHF XML.
    if document.seller_orgnr and not document.seller_is_private:
        document.ehf_xml = ehf.render(document, attachments=ehf_attachments)
        for att in embedded_rows:
            att.included_in_ehf = True
    else:
        document.ehf_xml = None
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
    person opens in 2031, so the readable copy goes into the same archive as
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

    issue_date = _validate_issue_date(today or utc_now().date())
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
        document_number=await _next_document_number(db, company, issue_date=issue_date),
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
        note=_normalize_note(note) or default_note,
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
        credit.ehf_xml = (
            ehf.render(credit, original)
            if credit.seller_orgnr and not credit.seller_is_private
            else None
        )
        await _archive_pdf(
            db, storage, company=company, document=credit, transaction=voucher, user_id=user_id
        )
    else:  # pragma: no cover - unreachable through the public API
        credit.ehf_xml = (
            ehf.render(credit, original)
            if credit.seller_orgnr and not credit.seller_is_private
            else None
        )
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
    # enough (a colleague credits what somebody else sent) that copying the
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
        today=today or document.issue_date or utc_now().date(),
        peppol_setup_required=peppol_setup_required,
        attachments=attachments,
    )


# --- Book-aware date checks and atomic invoice date change -----------------------------


def _fmt_date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def previous_month_end_if_lawful(today: date) -> date | None:
    """Return last calendar day of previous month when within § 5-1-3's 15 business days.

    Bokføringsforskriften § 5-1-3 tredje ledd lets a sales document issued within
    the first 15 business days of a month be dated on the last day of the
    preceding month provided delivery took place by then.
    """
    first_of_month = date(today.year, today.month, 1)
    business_days = 0
    cursor = first_of_month
    while cursor <= today:
        if holidays.is_norwegian_business_day(cursor):
            business_days += 1
        cursor += timedelta(days=1)
    if business_days <= 15:
        return first_of_month - timedelta(days=1)
    return None


def is_within_15_business_days_rule(
    issue_date: date, *, today: date, delivery_date: date | None = None
) -> bool:
    """True when ``issue_date`` complies with § 5-1-3 (today/future or lawful prev month-end)."""
    if issue_date >= today:
        return True
    prev_end = previous_month_end_if_lawful(today)
    return (
        prev_end is not None
        and issue_date == prev_end
        and (delivery_date is None or delivery_date <= prev_end)
    )


async def _is_year_closed(db: AsyncSession, *, company: Company, year: int) -> bool:
    closed_at = await db.scalar(
        select(FinancialYear.closed_at).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == year,
        )
    )
    return closed_at is not None


async def _filed_mva_termin_label(db: AsyncSession, *, company: Company, on: date) -> str | None:
    """Return the label of a filed MVA termin covering ``on``, or None when open."""
    rows = (
        await db.execute(
            select(MvaFiling.period_type, MvaFiling.year, MvaFiling.period_index).where(
                MvaFiling.company_id == company.id,
                MvaFiling.year == on.year,
                MvaFiling.status.in_(
                    [
                        FilingStatus.SENDT.value,
                        FilingStatus.MOTTATT.value,
                        FilingStatus.ANNET_PROGRAM.value,
                    ]
                ),
            )
        )
    ).all()
    for period_type_str, year, period_index in rows:
        try:
            termin = Termin(PeriodType(period_type_str), int(year), int(period_index))
        except ValueError:
            continue
        if termin.contains(on):
            return termin.label
    return None


async def _latest_issued_date_in_year(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    exclude_pk: int | None = None,
) -> date | None:
    query = select(func.max(SalesDocument.issue_date)).where(
        SalesDocument.company_id == company.id,
        SalesDocument.status == InvoiceStatus.UTSTEDT,
        SalesDocument.issue_date.is_not(None),
        SalesDocument.issue_date >= date(year, 1, 1),
        SalesDocument.issue_date <= date(year, 12, 31),
    )
    if exclude_pk is not None:
        query = query.where(SalesDocument.id != exclude_pk)
    return await db.scalar(query)


async def _date_book_violations(
    db: AsyncSession,
    *,
    company: Company,
    issue_date: date,
    today_date: date,
    delivery_date: date | None = None,
    exclude_pk: int | None = None,
    has_vat_or_registered: bool = True,
    has_vat_amount: bool = False,
) -> list[compliance.Violation]:
    """Check period locks, closed years, § 5-1-3 backdating, mval § 15-10, MVA, and sequence."""
    found: list[compliance.Violation] = []
    if await _is_year_closed(db, company=company, year=issue_date.year):
        found.append(
            compliance.Violation(
                rule="Årsavslutning",
                field="issue_date",
                message=(
                    f"regnskapsåret {issue_date.year} er lukket. Åpne året på nytt under "
                    "Årsavslutning før du kan bokføre en faktura med denne datoen"
                ),
                severity=compliance.Severity.BLOKKERENDE,
            )
        )
    elif await period_locks.is_period_locked(
        db, company=company, year=issue_date.year, month=issue_date.month
    ):
        found.append(
            compliance.Violation(
                rule="Periodelås",
                field="issue_date",
                message=(
                    f"perioden {issue_date.year:04d}-{issue_date.month:02d} er låst. "
                    "Lås opp perioden under Periodelås før du kan bokføre en faktura med "
                    "denne datoen"
                ),
                severity=compliance.Severity.BLOKKERENDE,
            )
        )

    if not is_within_15_business_days_rule(
        issue_date, today=today_date, delivery_date=delivery_date
    ):
        found.append(
            compliance.Violation(
                rule="bokføringsforskriften § 5-1-3",
                field="issue_date",
                message=(
                    "et nytt salgsdokument skal som hovedregel dateres på utstedelsesdatoen "
                    "(bokføringsforskriften § 5-1-3). Tilbakedatering er bare lov innen de "
                    "første 15 virkedagene i måneden, og da til siste dato i forrige måned "
                    "dersom leveringen skjedde før månedsskiftet. Ble fakturaen opprinnelig "
                    "utstedt i et annet program på denne datoen, bør den i stedet bokføres med "
                    "originalfakturaen som bilag under Betalinger eller Hent regnskap"
                ),
                severity=compliance.Severity.ADVARSEL,
            )
        )

    if delivery_date is not None and issue_date < delivery_date and has_vat_amount:
        found.append(
            compliance.Violation(
                rule="merverdiavgiftsloven § 15-10",
                field="issue_date",
                message=(
                    f"fakturadatoen ({_fmt_date(issue_date)}) er tidligere enn leveringsdatoen "
                    f"({_fmt_date(delivery_date)}). Salgsdokument med merverdiavgift kan som "
                    "hovedregel ikke utstedes før levering"
                ),
                severity=compliance.Severity.ADVARSEL,
            )
        )

    if has_vat_or_registered:
        filed_label = await _filed_mva_termin_label(db, company=company, on=issue_date)
        if filed_label is not None:
            found.append(
                compliance.Violation(
                    rule="Mva-melding",
                    field="issue_date",
                    message=(
                        f"mva-meldingen for {filed_label} er allerede sendt inn. "
                        "Kontroller om du må sende en endringsmelding under Mva etterpå"
                    ),
                    severity=compliance.Severity.ADVARSEL,
                )
            )

    latest_in_year = await _latest_issued_date_in_year(
        db, company=company, year=issue_date.year, exclude_pk=exclude_pk
    )
    if latest_in_year is not None and issue_date < latest_in_year:
        found.append(
            compliance.Violation(
                rule="bokføringsforskriften § 5-1-3 (nummerrekkefølge)",
                field="issue_date",
                message=(
                    f"det finnes allerede utstedte dokumenter i {issue_date.year} med en senere "
                    f"dato ({_fmt_date(latest_in_year)}). Kontroller at fakturadato og "
                    "nummerrekkefølge er i samsvar med bokføringsreglene"
                ),
                severity=compliance.Severity.ADVARSEL,
            )
        )
    return found


async def check_with_books(
    db: AsyncSession,
    *,
    company: Company,
    document: SalesDocument,
    today: date | None = None,
    peppol_setup_required: bool = False,
    attachments: Sequence[compliance.AttachmentLike] = (),
) -> list[compliance.Violation]:
    """Run statutory § 5-1 compliance checks plus book-state checks for the target issue date."""
    actual_today = today or utc_now().date()
    effective_date = document.issue_date or actual_today
    found = check_now(
        document,
        today=effective_date,
        peppol_setup_required=peppol_setup_required,
        attachments=attachments,
    )
    if not document.is_issued:
        doc_tax = totals(document).tax_total
        has_vat_or_reg = bool(
            vatstatus.registered_on(company, document.delivery_date or effective_date)
            or doc_tax > ZERO
        )
        found += await _date_book_violations(
            db,
            company=company,
            issue_date=effective_date,
            today_date=actual_today,
            delivery_date=document.delivery_date,
            exclude_pk=document.id,
            has_vat_or_registered=has_vat_or_reg,
            has_vat_amount=doc_tax > ZERO,
        )
    return found


@dataclass(frozen=True)
class ChangeDatePreview:
    """Dry-run plan of what changing an issued invoice's date will post in the background."""

    original_document_number: str
    original_issue_date: date
    new_issue_date: date
    new_due_date: date | None
    new_delivery_date: date | None
    credit_note_date: date
    credit_note_same_period: bool
    previous_month_end_lawful_date: date | None
    next_credit_note_number: str
    next_invoice_number: str
    was_sent_to_customer: bool
    sent_channels: tuple[str, ...]
    payments_to_transfer_count: int
    payments_to_transfer_amount: Decimal
    payments_to_transfer_nok: Decimal
    payment_transfer_date: date | None
    currency_code: str
    warnings: tuple[compliance.Violation, ...]
    blocking: tuple[compliance.Violation, ...]

    @property
    def can_proceed(self) -> bool:
        return not self.blocking


@dataclass(frozen=True)
class ChangeDateResult:
    """Outcome of an atomic 1-click issued-invoice date change."""

    original: SalesDocument
    credit_note: SalesDocument
    replacement: SalesDocument
    payment_transfer_voucher: Transaction | None
    transferred_payment_amount: Decimal
    transferred_payment_nok: Decimal
    credit_note_date: date
    credit_note_same_period: bool
    was_sent_to_customer: bool
    sent_channels: tuple[str, ...]
    warnings: tuple[compliance.Violation, ...]


async def _sent_channels(
    db: AsyncSession, *, company: Company, document_pk: int
) -> tuple[str, ...]:
    """Identify external channels through which this invoice was already delivered."""
    channels: list[str] = []
    has_ehf = await db.scalar(
        select(PeppolTransmission.id).where(
            PeppolTransmission.company_id == company.id,
            PeppolTransmission.document_pk == document_pk,
            PeppolTransmission.status != TransmissionStatus.FAILED,
        )
    )
    if has_ehf is not None:
        channels.append("ehf")

    has_email = await db.scalar(
        select(DocumentEmailLog.id).where(
            DocumentEmailLog.company_id == company.id,
            DocumentEmailLog.document_kind == DocumentEmailKind.FAKTURA,
            DocumentEmailLog.document_ref_id == document_pk,
            DocumentEmailLog.status == DocumentEmailStatus.SENDT,
        )
    )
    if has_email is not None:
        channels.append("epost")

    has_link = await db.scalar(
        select(DocumentShareLink.id).where(
            DocumentShareLink.company_id == company.id,
            DocumentShareLink.document_kind == ShareDocumentKind.FAKTURA,
            DocumentShareLink.sales_document_id == document_pk,
            DocumentShareLink.revoked_at.is_(None),
        )
    )
    if has_link is not None:
        channels.append("lenke")
    return tuple(channels)


def _shifted_due_date(
    original: SalesDocument, *, new_issue_date: date, explicit_due_date: date | None
) -> date:
    """Compute the replacement invoice's due date, shifting by the original payment term."""
    if explicit_due_date is not None:
        return explicit_due_date
    term_days = DEFAULT_PAYMENT_TERM_DAYS
    if original.due_date is not None and original.issue_date is not None:
        delta = (original.due_date - original.issue_date).days
        if 0 <= delta <= 365:
            term_days = delta
    return new_issue_date + timedelta(days=term_days)


async def _is_date_open_for_posting(db: AsyncSession, *, company: Company, on: date) -> bool:
    if await _is_year_closed(db, company=company, year=on.year):
        return False
    locked = await period_locks.is_period_locked(db, company=company, year=on.year, month=on.month)
    return not locked


def _credit_note_period_warning(
    *, original_issue_date: date, credit_note_date: date
) -> compliance.Violation | None:
    """Explain GBS 1 credit-note dating when the original invoice was in an earlier month."""
    if (original_issue_date.year, original_issue_date.month) == (
        credit_note_date.year,
        credit_note_date.month,
    ):
        return None
    return compliance.Violation(
        rule="GBS 1 (kreditnotadato)",
        field="credit_note_date",
        message=(
            f"kreditnotaen får dagens dato ({_fmt_date(credit_note_date)}) etter "
            "bokføringsforskriften § 5-2-7 og GBS 1 (kreditnotaer tilbakedateres ikke). "
            f"Fordi opprinnelig faktura var datert {_fmt_date(original_issue_date)}, "
            "føres kreditnotaen i inneværende periode og ikke i den opprinnelige måneden"
        ),
        severity=compliance.Severity.ADVARSEL,
    )


async def _resolve_transfer_date(
    db: AsyncSession,
    *,
    company: Company,
    latest_paid_on: date,
    credit_note_date: date,
    today_date: date,
) -> date | None:
    """First open date for reallocating standing 1500 payments: payment date -> credit -> today."""
    for candidate in (latest_paid_on, credit_note_date, today_date):
        if await _is_date_open_for_posting(db, company=company, on=candidate):
            return candidate
    return None


def _check_date_change_eligibility(
    original: SalesDocument,
    *,
    existing_credits: Sequence[SalesDocument],
    settlement_written_off: Decimal,
    settlement_reminder_charges: Decimal,
) -> str | None:
    """Return a Norwegian refusal message when ``original`` cannot be redated, else None."""
    if original.is_credit_note:
        return "en kreditnota kan ikke få endret fakturadato"
    if not original.is_issued or original.issue_date is None or original.document_number is None:
        return "fakturaen er et utkast; endre fakturadato direkte i utkastet i stedet"
    if existing_credits:
        return (
            f"faktura {original.document_number} er allerede kreditert (helt eller delvis) "
            "og kan ikke få endret fakturadato"
        )
    if settlement_written_off > ZERO:
        return (
            f"faktura {original.document_number} er tapsført; reverser tapsføringsbilaget først "
            "hvis du vil endre fakturadato"
        )
    if settlement_reminder_charges > ZERO:
        return (
            f"faktura {original.document_number} har bokførte purregebyrer eller "
            "forsinkelsesrenter; reverser purrebilaget før du endrer dato"
        )
    return None


async def _preview_two_numbers(
    db: AsyncSession, *, company: Company, first_date: date, second_date: date
) -> tuple[str, str]:
    """Predict the next two document numbers (credit note then replacement invoice)."""
    series = await db.scalar(select(DocumentSeries).where(DocumentSeries.company_id == company.id))
    fmt = series.number_format if series is not None else DEFAULT_DOCUMENT_NUMBER_FORMAT
    same_counter = (fmt is DocumentNumberFormat.SEQUENTIAL) or (first_date.year == second_date.year)
    first_num = await peek_next_document_number(db, company=company, on=first_date, offset=0)
    second_num = await peek_next_document_number(
        db, company=company, on=second_date, offset=1 if same_counter else 0
    )
    return first_num, second_num


def _build_prospective_replacement(
    original: SalesDocument,
    *,
    company: Company,
    new_issue_date: date,
    new_due_date: date,
    new_delivery_date: date | None,
    exchange_rate: Decimal | None,
    exchange_rate_date: date | None,
) -> SalesDocument:
    """In-memory snapshot of the replacement invoice for non-mutating compliance preview."""
    active_bank_id = (
        original.bank_account_id
        if original.bank_account_id is not None
        and any(acc.id == original.bank_account_id for acc in company.bank_accounts)
        else None
    )
    prospective = SalesDocument(
        company_id=company.id,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTKAST,
        party_id=original.party_id,
        buyer_name=original.buyer_name,
        buyer_orgnr=original.buyer_orgnr,
        buyer_address_line=original.buyer_address_line,
        buyer_postal_code=original.buyer_postal_code,
        buyer_city=original.buyer_city,
        buyer_country=original.buyer_country,
        buyer_is_business=original.buyer_is_business,
        seller_name=company.name,
        seller_orgnr=company.orgnr,
        bank_account_id=active_bank_id,
        issue_date=new_issue_date,
        delivery_date=new_delivery_date,
        delivery_place=original.delivery_place,
        due_date=new_due_date,
        currency_code=original.currency_code,
        exchange_rate=exchange_rate,
        exchange_rate_date=exchange_rate_date,
        buyer_reference=original.buyer_reference,
        order_reference=original.order_reference,
        payment_reference=None if original.payment_reference_auto else original.payment_reference,
        payment_reference_auto=original.payment_reference_auto,
        note=original.note,
        reverse_charge=original.reverse_charge,
        document_discount_rate=original.document_discount_rate,
        document_discount_amount=original.document_discount_amount,
        language=original.language,
    )
    _snapshot_seller(prospective, company, on=new_delivery_date or new_issue_date)
    prospective.lines = [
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
    return prospective


async def preview_change_issue_date(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    new_issue_date: date,
    new_due_date: date | None = None,
    new_delivery_date: date | None = None,
    today: date | None = None,
    peppol_setup_required: bool = False,
) -> ChangeDatePreview:
    """Compute a complete, read-only preview of changing an issued invoice's date."""
    from myntos.domain.faktura import payments as faktura_payments

    _validate_issue_date(new_issue_date)
    original = await get_document(db, company=company, document_pk=document_pk)
    existing_credits = list(
        await db.scalars(_document_query().where(SalesDocument.credits_document_pk == original.id))
    )
    settlement = (
        await faktura_payments.settlement_of(db, company=company, document=original)
        if original.is_issued and not original.is_credit_note
        else None
    )
    refusal = _check_date_change_eligibility(
        original,
        existing_credits=existing_credits,
        settlement_written_off=settlement.written_off if settlement is not None else ZERO,
        settlement_reminder_charges=(
            settlement.reminder_charges if settlement is not None else ZERO
        ),
    )
    if refusal is not None:
        raise InvoiceDateChangeNotAllowedError(refusal)

    assert original.issue_date is not None  # noqa: S101 - guaranteed by eligibility check
    assert original.document_number is not None  # noqa: S101

    today_date = today or utc_now().date()
    resolved_due_date = _shifted_due_date(
        original, new_issue_date=new_issue_date, explicit_due_date=new_due_date
    )
    resolved_delivery_date = (
        new_delivery_date if new_delivery_date is not None else original.delivery_date
    )

    blocking: list[compliance.Violation] = []
    warnings: list[compliance.Violation] = []

    if new_issue_date == original.issue_date:
        blocking.append(
            compliance.Violation(
                rule="Fakturadato",
                field="issue_date",
                message=(
                    f"ny fakturadato ({_fmt_date(new_issue_date)}) er den samme som dagens "
                    "fakturadato. Velg en annen dato for å flytte fakturaen"
                ),
                severity=compliance.Severity.BLOKKERENDE,
            )
        )

    # GBS 1 Kreditnota & bokføringsforskriften § 5-2-7: a credit note carries
    # its actual date of issue (today), never backdated to erase an earlier period.
    credit_note_date = today_date
    credit_same_period = (original.issue_date.year, original.issue_date.month) == (
        credit_note_date.year,
        credit_note_date.month,
    )
    if await _is_year_closed(db, company=company, year=credit_note_date.year):
        blocking.append(
            compliance.Violation(
                rule="Årsavslutning",
                field="credit_note_date",
                message=(
                    f"regnskapsåret {credit_note_date.year} er lukket. Åpne året under "
                    "Årsavslutning før du kan utstede kreditnota i dag"
                ),
                severity=compliance.Severity.BLOKKERENDE,
            )
        )
    elif await period_locks.is_period_locked(
        db, company=company, year=credit_note_date.year, month=credit_note_date.month
    ):
        blocking.append(
            compliance.Violation(
                rule="Periodelås",
                field="credit_note_date",
                message=(
                    f"inneværende periode ({credit_note_date.year:04d}-"
                    f"{credit_note_date.month:02d}) er låst. "
                    "Lås opp perioden under Periodelås før kreditnotaen kan bokføres"
                ),
                severity=compliance.Severity.BLOKKERENDE,
            )
        )
    period_note = _credit_note_period_warning(
        original_issue_date=original.issue_date, credit_note_date=credit_note_date
    )
    if period_note is not None:
        warnings.append(period_note)

    attachments = list(
        await db.scalars(
            select(InvoiceExtraAttachment)
            .where(
                InvoiceExtraAttachment.company_id == company.id,
                InvoiceExtraAttachment.sales_document_id == original.id,
            )
            .order_by(InvoiceExtraAttachment.id)
        )
    )

    prospective = _build_prospective_replacement(
        original,
        company=company,
        new_issue_date=new_issue_date,
        new_due_date=resolved_due_date,
        new_delivery_date=resolved_delivery_date,
        exchange_rate=original.exchange_rate,
        exchange_rate_date=original.exchange_rate_date,
    )
    for finding in compliance.check(
        prospective,
        today=new_issue_date,
        peppol_setup_required=peppol_setup_required,
        attachments=attachments,
    ):
        if finding.severity is compliance.Severity.BLOKKERENDE:
            blocking.append(finding)
        else:
            warnings.append(finding)

    prospective_tax = totals(prospective).tax_total
    repl_has_vat = bool(
        vatstatus.registered_on(company, resolved_delivery_date or new_issue_date)
        or prospective_tax > ZERO
    )
    for finding in await _date_book_violations(
        db,
        company=company,
        issue_date=new_issue_date,
        today_date=today_date,
        delivery_date=resolved_delivery_date,
        exclude_pk=original.id,
        has_vat_or_registered=repl_has_vat,
        has_vat_amount=prospective_tax > ZERO,
    ):
        if finding.severity is compliance.Severity.BLOKKERENDE:
            blocking.append(finding)
        else:
            warnings.append(finding)

    sent_channels = await _sent_channels(db, company=company, document_pk=original.id)
    was_sent = bool(sent_channels)
    if was_sent:
        channel_names = {
            "ehf": "EHF (Peppol)",
            "epost": "e-post",
            "lenke": "delingslenke",
        }
        via = ", ".join(channel_names.get(ch, ch) for ch in sent_channels)
        warnings.append(
            compliance.Violation(
                rule="Utsendelse til kunde",
                field="sent",
                message=(
                    f"faktura {original.document_number} er allerede sendt til kunden via {via}. "
                    "Når du endrer dato, opprettes både en kreditnota og en ny faktura med nytt "
                    "fakturanummer og ny KID. Husk å sende begge dokumentene til kunden"
                ),
                severity=compliance.Severity.ADVARSEL,
            )
        )

    pay_count = 0
    pay_amount = ZERO
    pay_nok = ZERO
    transfer_date: date | None = None
    if settlement is not None and (settlement.paid > ZERO or settlement.paid_nok > ZERO):
        pay_count = len(settlement.payments)
        pay_amount = settlement.paid
        pay_nok = settlement.paid_nok
        latest_paid = max(p.paid_on for p in settlement.payments)
        transfer_date = await _resolve_transfer_date(
            db,
            company=company,
            latest_paid_on=latest_paid,
            credit_note_date=credit_note_date,
            today_date=today_date,
        )
        if transfer_date is None:
            blocking.append(
                compliance.Violation(
                    rule="Periodelås",
                    field="payment_transfer_date",
                    message=(
                        "finner ingen åpen periode å overføre eksisterende innbetalinger i. "
                        "Lås opp perioden under Periodelås først"
                    ),
                    severity=compliance.Severity.BLOKKERENDE,
                )
            )

    next_credit_num, next_inv_num = await _preview_two_numbers(
        db, company=company, first_date=credit_note_date, second_date=new_issue_date
    )

    return ChangeDatePreview(
        original_document_number=original.document_number,
        original_issue_date=original.issue_date,
        new_issue_date=new_issue_date,
        new_due_date=resolved_due_date,
        new_delivery_date=resolved_delivery_date,
        credit_note_date=credit_note_date,
        credit_note_same_period=credit_same_period,
        previous_month_end_lawful_date=previous_month_end_if_lawful(today_date),
        next_credit_note_number=next_credit_num,
        next_invoice_number=next_inv_num,
        was_sent_to_customer=was_sent,
        sent_channels=sent_channels,
        payments_to_transfer_count=pay_count,
        payments_to_transfer_amount=pay_amount,
        payments_to_transfer_nok=pay_nok,
        payment_transfer_date=transfer_date,
        currency_code=original.currency_code,
        warnings=tuple(warnings),
        blocking=tuple(blocking),
    )


async def change_issue_date(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    new_issue_date: date,
    new_due_date: date | None = None,
    new_delivery_date: date | None = None,
    note: str | None = None,
    user_id: int | None = None,
    today: date | None = None,
    now: datetime | None = None,
    peppol_setup_required: bool = False,
) -> ChangeDateResult:
    """Atomically move an issued invoice to ``new_issue_date`` via compliant background postings.

    In one database transaction, preserving bokføringsloven immutability:
    1. Issues a full credit note reversing ``original``, dated today in accordance
       with bokføringsforskriften § 5-2-7 and GBS 1 (credit notes are not backdated).
    2. Creates and issues a replacement invoice copied from ``original`` with
       ``issue_date = new_issue_date`` (new document number, fresh KID, frozen EHF XML,
       archived PDF, and ``SALG`` voucher in the target period/year).
    3. If ``original`` had standing customer payments, posts a balanced 1500
       reallocation voucher transferring the settlement onto the replacement invoice
       while leaving 1920/1900 and bank reconciliation untouched.
    """
    from myntos.domain.faktura import payments as faktura_payments

    _validate_issue_date(new_issue_date)
    locked = await db.scalar(
        select(SalesDocument)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    if locked is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")

    original = await get_document(db, company=company, document_pk=document_pk)
    existing_credits = list(
        await db.scalars(_document_query().where(SalesDocument.credits_document_pk == original.id))
    )
    settlement = (
        await faktura_payments.settlement_of(db, company=company, document=original)
        if original.is_issued and not original.is_credit_note
        else None
    )
    refusal = _check_date_change_eligibility(
        original,
        existing_credits=existing_credits,
        settlement_written_off=settlement.written_off if settlement is not None else ZERO,
        settlement_reminder_charges=(
            settlement.reminder_charges if settlement is not None else ZERO
        ),
    )
    if refusal is not None:
        raise InvoiceDateChangeNotAllowedError(refusal)

    assert original.issue_date is not None  # noqa: S101
    assert original.document_number is not None  # noqa: S101

    if new_issue_date == original.issue_date:
        raise InvalidInvoiceDateError(
            f"ny fakturadato ({_fmt_date(new_issue_date)}) er den samme som dagens fakturadato"
        )

    today_date = today or utc_now().date()
    issued_at = now or utc_now()
    resolved_due_date = _shifted_due_date(
        original, new_issue_date=new_issue_date, explicit_due_date=new_due_date
    )
    resolved_delivery_date = (
        new_delivery_date if new_delivery_date is not None else original.delivery_date
    )

    # Pre-validate locks and compliance BEFORE allocating any document number or
    # archiving any PDF in object storage so failures leave zero side effects.
    # GBS 1 Kreditnota & bokføringsforskriften § 5-2-7: credit note is dated today.
    credit_note_date = today_date
    credit_same_period = (original.issue_date.year, original.issue_date.month) == (
        credit_note_date.year,
        credit_note_date.month,
    )
    await ledger_service.ensure_financial_year(
        db, company, credit_note_date.year, on=credit_note_date
    )
    await ledger_service.ensure_financial_year(db, company, new_issue_date.year, on=new_issue_date)

    transfer_date: date | None = None
    has_payments = settlement is not None and (settlement.paid > ZERO or settlement.paid_nok > ZERO)
    if has_payments and settlement is not None:
        latest_paid = max(p.paid_on for p in settlement.payments)
        transfer_date = await _resolve_transfer_date(
            db,
            company=company,
            latest_paid_on=latest_paid,
            credit_note_date=credit_note_date,
            today_date=today_date,
        )
        if transfer_date is None:
            # Trigger the exact domain lock error for the current date.
            await ledger_service.ensure_financial_year(db, company, today_date.year, on=today_date)

    # Resolve foreign-currency exchange rate for the new issue date before writing.
    repl_exchange_rate = original.exchange_rate
    repl_exchange_rate_date = original.exchange_rate_date
    if original.currency_code != "NOK" and original.exchange_rate_date is not None:
        try:
            fetched = await norgesbank.rate_for(original.currency_code, on=new_issue_date)
        except norgesbank.RateUnavailableError:
            pass
        else:
            repl_exchange_rate = fetched.kroner_per_unit
            repl_exchange_rate_date = fetched.quoted_on

    orig_attachments = list(
        await db.scalars(
            select(InvoiceExtraAttachment)
            .where(
                InvoiceExtraAttachment.company_id == company.id,
                InvoiceExtraAttachment.sales_document_id == original.id,
            )
            .order_by(InvoiceExtraAttachment.id)
        )
    )

    prospective = _build_prospective_replacement(
        original,
        company=company,
        new_issue_date=new_issue_date,
        new_due_date=resolved_due_date,
        new_delivery_date=resolved_delivery_date,
        exchange_rate=repl_exchange_rate,
        exchange_rate_date=repl_exchange_rate_date,
    )
    pre_violations = compliance.check(
        prospective,
        today=new_issue_date,
        peppol_setup_required=peppol_setup_required,
        attachments=orig_attachments,
    )
    pre_blocking = compliance.blocking(pre_violations)
    if pre_blocking:
        raise InvoiceNotCompliantError(pre_blocking)

    # Load any extra attachment blobs before issuing the credit note so a missing
    # blob never leaves a half-finished date change.
    copied_blobs: list[tuple[InvoiceExtraAttachment, bytes]] = []
    for att in orig_attachments:
        try:
            blob = await storage.load(att.storage_key)
        except ObjectNotFoundError as exc:
            logger.exception("Missing invoice attachment blob %s during date change", att.id)
            raise InvalidInvoiceAttachmentError(
                f"vedlegget «{att.filename}» ble ikke funnet i lagringen; kan ikke kopieres til "
                "den nye fakturaen"
            ) from exc
        copied_blobs.append((att, blob))

    # Capture warnings & sent state before posting.
    warnings: list[compliance.Violation] = [
        v for v in pre_violations if v.severity is compliance.Severity.ADVARSEL
    ]
    period_note = _credit_note_period_warning(
        original_issue_date=original.issue_date, credit_note_date=credit_note_date
    )
    if period_note is not None:
        warnings.append(period_note)
    prospective_tax = totals(prospective).tax_total
    repl_has_vat = bool(
        vatstatus.registered_on(company, resolved_delivery_date or new_issue_date)
        or prospective_tax > ZERO
    )
    warnings += [
        v
        for v in await _date_book_violations(
            db,
            company=company,
            issue_date=new_issue_date,
            today_date=today_date,
            delivery_date=resolved_delivery_date,
            exclude_pk=original.id,
            has_vat_or_registered=repl_has_vat,
            has_vat_amount=prospective_tax > ZERO,
        )
        if v.severity is compliance.Severity.ADVARSEL
    ]
    sent_channels = await _sent_channels(db, company=company, document_pk=original.id)
    was_sent = bool(sent_channels)

    # Step 1: Full credit note reversing the original invoice.
    default_credit_note = (
        f"Invoice date changed on invoice {original.document_number} "
        f"(from {original.issue_date.isoformat()} to {new_issue_date.isoformat()})"
        if original.language == "en"
        else (
            f"Endring av fakturadato på faktura {original.document_number} "
            f"(fra {_fmt_date(original.issue_date)} til {_fmt_date(new_issue_date)})"
        )
    )
    credit_doc = await credit_note(
        db,
        storage,
        company=company,
        document_pk=original.id,
        note=_normalize_note(note) or default_credit_note,
        user_id=user_id,
        today=credit_note_date,
        now=issued_at,
    )

    # Step 2: Create and issue the replacement invoice on new_issue_date.
    active_bank_account_pk = (
        original.bank_account_id
        if original.bank_account_id is not None
        and any(acc.id == original.bank_account_id for acc in company.bank_accounts)
        else None
    )
    copied_lines = [
        LineInput(
            description=line.description,
            quantity=line.quantity,
            unit_price=line.unit_price,
            tax_code=line.tax_code,
            unit_code=line.unit_code,
            discount_rate=line.discount_rate,
            income_account_number=line.income_account_number,
        )
        for line in original.lines
    ]
    replacement_draft = await create_draft(
        db,
        company=company,
        party_pk=original.party_id,
        buyer_name=None if original.party_id is not None else original.buyer_name,
        buyer_orgnr=None if original.party_id is not None else original.buyer_orgnr,
        buyer_address_line=None if original.party_id is not None else original.buyer_address_line,
        buyer_postal_code=None if original.party_id is not None else original.buyer_postal_code,
        buyer_city=None if original.party_id is not None else original.buyer_city,
        buyer_country=None if original.party_id is not None else original.buyer_country,
        buyer_is_business=original.buyer_is_business,
        issue_date=new_issue_date,
        delivery_date=resolved_delivery_date,
        delivery_place=original.delivery_place,
        due_date=resolved_due_date,
        buyer_reference=original.buyer_reference,
        order_reference=original.order_reference,
        payment_reference=None if original.payment_reference_auto else original.payment_reference,
        payment_reference_auto=original.payment_reference_auto,
        bank_account_pk=active_bank_account_pk,
        note=original.note,
        reverse_charge=original.reverse_charge,
        document_discount_rate=original.document_discount_rate,
        document_discount_amount=original.document_discount_amount,
        language=original.language,
        currency_code=original.currency_code,
        exchange_rate=repl_exchange_rate if original.currency_code != "NOK" else None,
        exchange_rate_date=repl_exchange_rate_date if original.currency_code != "NOK" else None,
        lines=copied_lines,
        today=new_issue_date,
    )

    for att, blob in copied_blobs:
        new_key = await storage.save(
            content=blob,
            filename=att.filename,
            content_type=att.content_type,
        )
        db.add(
            InvoiceExtraAttachment(
                company_id=company.id,
                sales_document_id=replacement_draft.id,
                filename=att.filename,
                content_type=att.content_type,
                size_bytes=len(blob),
                storage_key=new_key,
                sha256=att.sha256,
                description=att.description,
                included_in_ehf=False,
                uploaded_by_user_id=user_id,
            )
        )
    if copied_blobs:
        await db.flush()

    replacement = await issue(
        db,
        storage,
        company=company,
        document_pk=replacement_draft.id,
        user_id=user_id,
        today=new_issue_date,
        now=issued_at,
        peppol_setup_required=peppol_setup_required,
    )

    # Step 3: Transfer standing customer payments onto the replacement invoice.
    transfer_voucher: Transaction | None = None
    transferred_amount = ZERO
    transferred_nok = ZERO
    if has_payments and settlement is not None and transfer_date is not None:
        (
            transfer_voucher,
            transferred_amount,
            transferred_nok,
        ) = await faktura_payments.transfer_payments_between_invoices(
            db,
            company=company,
            original=original,
            replacement=replacement,
            settlement=settlement,
            transfer_date=transfer_date,
            user_id=user_id,
            now=issued_at,
        )

    await db.flush()
    return ChangeDateResult(
        original=original,
        credit_note=credit_doc,
        replacement=replacement,
        payment_transfer_voucher=transfer_voucher,
        transferred_payment_amount=transferred_amount,
        transferred_payment_nok=transferred_nok,
        credit_note_date=credit_note_date,
        credit_note_same_period=credit_same_period,
        was_sent_to_customer=was_sent,
        sent_channels=sent_channels,
        warnings=tuple(warnings),
    )
