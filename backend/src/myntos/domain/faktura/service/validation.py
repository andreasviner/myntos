"""Seller/buyer snapshots, bank/KID helpers, FX/line validation, and compliance checks."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import oslo_today
from myntos.domain.faktura import compliance, kid
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE, UNIT_CODES
from myntos.domain.faktura.errors import (
    ExchangeRateUnavailableError,
    InvalidDiscountError,
    InvalidExchangeRateError,
    InvalidInvoiceDateError,
    InvalidLanguageError,
    InvalidLineError,
    InvalidPdfStyleError,
    UnsupportedCurrencyError,
)
from myntos.domain.faktura.models import (
    SUPPORTED_CURRENCIES,
    SUPPORTED_LANGUAGES,
    SUPPORTED_PDF_STYLES,
    DocumentSeries,
    PdfStyle,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.totals import line_net
from myntos.domain.ledger import kontoplan, posting, vatstatus
from myntos.domain.ledger.chart import EXEMPT_SALES_ACCOUNT
from myntos.domain.ledger.errors import UnknownTaxCodeError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    CompanyBankAccount,
    Party,
    TaxCode,
)
from myntos.domain.ledger.posting import ZERO
from myntos.integrations import norgesbank

from ._common import (
    _EXCHANGE_RATE_EXPONENT,
    _MONEY_EXPONENT,
    _PRICE_EXPONENT,
    _QUANTITY_EXPONENT,
    _RATE_EXPONENT,
    LineInput,
)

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


def chosen_bank_account_ocr_enabled(document: SalesDocument, company: Company) -> bool | None:
    """Whether the bank account ``document`` pays into has an active OCR/KID agreement."""
    account = _chosen_bank_account(document, company)
    if account is None:
        return None
    return bool(getattr(account, "ocr_enabled", False))


def chosen_bank_account_kid_config(document: SalesDocument, company: Company) -> kid.KidConfig:
    """OCR/KID format, length, and modulus configured on ``document``'s receiving account."""
    return kid.config_from_bank_account(_chosen_bank_account(document, company))


async def _generate_unique_kid(
    db: AsyncSession,
    *,
    company: Company,
    document_number: str,
    issue_date: date,
    config: kid.KidConfig,
) -> str:
    """Generate the invoice KID, guaranteeing per-company uniqueness for opaque KIDs.

    Structured formats (``dato_faktura``, ``aar_faktura``, ``faktura``) derive
    from the company's unbroken document number series. Opaque non-pattern KIDs
    (``unik``) are drawn via ``secrets`` and verified against existing
    ``payment_reference`` rows for the same company so OCR matching can never
    collide.
    """
    if config.kid_format != "unik":
        series_prefix = (
            await db.scalar(
                select(DocumentSeries.prefix).where(DocumentSeries.company_id == company.id)
            )
            or ""
        )
        return kid.for_document_number(
            document_number,
            issue_date=issue_date,
            config=config,
            prefix=series_prefix,
        )

    candidate = kid.generate_opaque(length=config.kid_length, modulus=config.modulus)
    for _ in range(32):
        collision = await db.scalar(
            select(SalesDocument.id)
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.payment_reference == candidate,
            )
            .limit(1)
        )
        if collision is None:
            return candidate
        candidate = kid.generate_opaque(length=config.kid_length, modulus=config.modulus)
    return candidate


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
    effective_date = (
        (document.issue_date or oslo_today())
        if document.supplements_document_pk is not None
        else (on or document.delivery_date or document.issue_date or oslo_today())
    )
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


def _clean_reference(value: str | None) -> str | None:
    """A reference as stored: trimmed, and ``None`` rather than an empty string."""
    if value is None:
        return None
    return value.strip()[:128] or None


def _snapshot_buyer(document: SalesDocument, party: Party) -> None:
    # The relationship as well as the id: compliance reads the customer's
    # «Krever referanse» through ``document.party``, and a draft that only had
    # its id changed would still be checked against the customer it had before.
    document.party = party
    document.party_id = party.id
    document.buyer_name = party.name
    document.buyer_orgnr = party.orgnr
    document.buyer_address_line = party.address_line
    document.buyer_postal_code = party.postal_code
    document.buyer_city = party.city
    document.buyer_country = party.country


def _check_decimal(
    value: Decimal,
    *,
    field: str,
    min_exponent: int,
    error_cls: type[Exception] = InvalidLineError,
) -> Decimal:
    if not isinstance(value, Decimal):  # pragma: no cover - pydantic coerces first
        raise error_cls(f"{field} må være et tall")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int):
        raise error_cls(f"{field} er ikke et gyldig tall")
    if exponent < min_exponent:
        raise error_cls(f"{field} har for mange desimaler")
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


def _validate_pdf_style(pdf_style: str | PdfStyle) -> str:
    cleaned = (pdf_style.value if isinstance(pdf_style, PdfStyle) else pdf_style).strip().lower()
    if cleaned not in SUPPORTED_PDF_STYLES:
        raise InvalidPdfStyleError(
            "støttede fakturastiler er 'standard', 'moderne', 'klassisk', "
            "'minimalistisk' og 'kontrast'"
        )
    return cleaned


def company_pdf_style_of(company: Company) -> PdfStyle:
    """Return ``company``'s configured default PDF style, defaulting to ``standard``."""
    raw = getattr(company, "invoice_pdf_style", None)
    if isinstance(raw, PdfStyle):
        return raw
    if isinstance(raw, str):
        try:
            return PdfStyle(raw.strip().lower())
        except ValueError:
            return PdfStyle.STANDARD
    return PdfStyle.STANDARD


async def update_company_pdf_style(
    db: AsyncSession,
    *,
    company: Company,
    pdf_style: PdfStyle,
) -> PdfStyle:
    """Persist ``company``'s default visual style for newly created invoice PDFs."""
    validated = PdfStyle(_validate_pdf_style(pdf_style))
    company.invoice_pdf_style = validated.value
    await db.flush()
    return validated


def company_email_style_of(company: Company) -> PdfStyle:
    """Return ``company``'s resolved outbound email style, falling back to PDF style."""
    raw = getattr(company, "invoice_email_style", None)
    if isinstance(raw, PdfStyle):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return PdfStyle(raw.strip().lower())
        except ValueError:
            return company_pdf_style_of(company)
    return company_pdf_style_of(company)


def effective_email_style_of(
    company: Company,
    *,
    document_style: PdfStyle | str | None = None,
) -> PdfStyle:
    """Resolve the visual style for an outbound email.

    An explicit ``company.invoice_email_style`` takes precedence so email look
    can be customized independently from PDFs; when unset (``None``), emails
    inherit ``document_style`` (if supplied) or the company's default PDF style.
    """
    raw = getattr(company, "invoice_email_style", None)
    if isinstance(raw, PdfStyle):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return PdfStyle(raw.strip().lower())
        except ValueError:
            pass
    if isinstance(document_style, PdfStyle):
        return document_style
    if isinstance(document_style, str) and document_style.strip():
        try:
            return PdfStyle(document_style.strip().lower())
        except ValueError:
            pass
    return company_pdf_style_of(company)


async def update_company_email_style(
    db: AsyncSession,
    *,
    company: Company,
    email_style: PdfStyle,
) -> PdfStyle:
    """Persist ``company``'s dedicated visual style for outgoing document emails."""
    validated = PdfStyle(_validate_pdf_style(email_style))
    company.invoice_email_style = validated.value
    await db.flush()
    return validated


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
    if account is None and cleaned == EXEMPT_SALES_ACCOUNT:
        # Companies created before 3200 joined STANDARD_ACCOUNTS get it on first
        # use so unregistered or mixed-activity businesses can mark exempt lines.
        account = await kontoplan.ensure_seeded_account(
            db, company=company, number=EXEMPT_SALES_ACCOUNT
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


# --- Presentation helpers ---------------------------------------------------------------


def check_now(
    document: SalesDocument,
    *,
    company: Company | None = None,
    today: date | None = None,
    peppol_setup_required: bool = False,
    attachments: Sequence[compliance.AttachmentLike] = (),
) -> list[compliance.Violation]:
    """What still stands between this draft and a lawful issue."""
    return compliance.check(
        document,
        today=today or document.issue_date or oslo_today(),
        peppol_setup_required=peppol_setup_required,
        attachments=attachments,
        seller_bank_account_ocr_enabled=(
            chosen_bank_account_ocr_enabled(document, company) if company is not None else None
        ),
        seller_bank_account_kid_config=(
            chosen_bank_account_kid_config(document, company) if company is not None else None
        ),
    )
