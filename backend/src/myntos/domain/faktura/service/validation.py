"""Seller/buyer snapshots, bank/KID helpers, FX/line validation, and compliance checks."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import oslo_today
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.db.session import has_active_tx_locks, has_uncommitted_writes, release_db_before_io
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
    InvoiceNotFoundError,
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
from myntos.domain.ledger.company_submodels import BankAccountKind
from myntos.domain.ledger.errors import InactiveAccountError, UnknownTaxCodeError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    CompanyBankAccount,
    Party,
    TaxCode,
)
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.integrations import norgesbank

from ._common import (
    _EXCHANGE_RATE_EXPONENT,
    _MAX_EXCHANGE_RATE,
    _MAX_MONEY_AMOUNT,
    _MAX_QUANTITY,
    _MAX_UNIT_PRICE,
    _MONEY_EXPONENT,
    _PRICE_EXPONENT,
    _QUANTITY_EXPONENT,
    _RATE_EXPONENT,
    LineInput,
    _assert_draft,
    _require_valid_document_pk,
    get_document,
)

# --- Writing a draft -----------------------------------------------------------------


def _chosen_bank_account(document: SalesDocument, company: Company) -> CompanyBankAccount | None:
    """The account this document is paid into, resolved against the company now.

    The document may name one (``bank_account_id``); if it does not, or if the
    one it named has since been closed or marked ineligible for invoicing (e.g.
    a brokerage or deposit account), the company's primary invoice-eligible
    account answers. Scanned rather than queried because ``bank_accounts`` is
    eagerly loaded, and scanned against *this* company because the alternative
    is a lookup by primary key alone: the hole docs/company-isolation.md is
    about.
    """
    if document.bank_account_id is not None:
        for account in company.bank_accounts:
            if account.id == document.bank_account_id and getattr(
                account, "is_invoice_eligible", True
            ):
                return account
    primary = company.primary_bank_account
    if primary is not None and getattr(primary, "is_invoice_eligible", True):
        return primary
    return None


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
    """Generate the invoice KID, guaranteeing per-company uniqueness across all formats.

    Structured formats (``dato_faktura``, ``aar_faktura``, ``faktura``) derive
    from the company's unbroken document number series first, and are still
    checked against existing ``payment_reference`` rows so fixed-length MOD11
    adjustments or short fixed-length wrap-arounds can never assign a duplicate
    KID to two invoices in the same company.
    """
    if config.kid_format != "unik":
        series_prefix = (
            await db.scalar(
                select(DocumentSeries.prefix).where(DocumentSeries.company_id == company.id)
            )
            or ""
        )
        candidate = kid.for_document_number(
            document_number,
            issue_date=issue_date,
            config=config,
            prefix=series_prefix,
        )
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
        fallback_len = config.effective_length or len(candidate)
        for _ in range(64):
            alt = kid.generate_random_kid(length=fallback_len, modulus=config.modulus)
            alt_collision = await db.scalar(
                select(SalesDocument.id)
                .where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.payment_reference == alt,
                )
                .limit(1)
            )
            if alt_collision is None:
                return alt
        return candidate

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
        on
        or (
            document.issue_date
            if document.supplements_document_pk is not None
            else (document.delivery_date or document.issue_date)
        )
        or oslo_today()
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
    if account is None:
        document.seller_bank_account = None
        document.seller_iban = None
        document.seller_bic = None
    else:
        # Foreign bank accounts allow up to 64-char internal references in
        # CompanyBankAccount.account, whereas SalesDocument.seller_bank_account
        # is VARCHAR(34) and carries the routable payment identifier (IBAN).
        if (
            getattr(account, "account_kind", BankAccountKind.NORSK_BANK.value)
            == BankAccountKind.UTENLANDSK_BANK.value
            and account.iban
        ):
            document.seller_bank_account = account.iban
        else:
            document.seller_bank_account = account.account[:34]
        document.seller_iban = account.iban
        document.seller_bic = account.bic


def _clean_reference(value: str | None) -> str | None:
    """A reference as stored: trimmed, XML-safe, and ``None`` rather than empty."""
    if value is None:
        return None
    return strip_illegal_xml_chars(value).strip()[:128] or None


def _clean_optional_text(value: str | None) -> str | None:
    """Trim optional text fields, stripping XML-illegal controls and blank strings."""
    if value is None:
        return None
    return strip_illegal_xml_chars(value).strip() or None


def _clean_optional_buyer_orgnr(value: str | None) -> str | None:
    """Normalize and MOD-11 validate an optional buyer orgnr, or return ``None`` if blank."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    return validate_orgnr(cleaned)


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
    return ZERO if value == ZERO else value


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


def validate_language(language: str) -> str:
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


def validate_currency(currency_code: str) -> str:
    cleaned = currency_code.strip().upper()
    if len(cleaned) != 3 or cleaned not in SUPPORTED_CURRENCIES:
        raise UnsupportedCurrencyError(
            f"valutaen {currency_code!r} støttes ikke. Oppgi en gyldig ISO-4217-valutakode "
            "(for eksempel NOK, EUR, USD, GBP, SEK, DKK eller CHF)"
        )
    return cleaned


async def prefetch_norgesbank_rate(
    db: AsyncSession, *, currency_code: str, on: date
) -> norgesbank.Rate | None:
    """Release any idle read connection and fetch Norges Bank midkurs before taking DB locks."""
    if await release_db_before_io(db) is False:
        return None
    try:
        return await norgesbank.rate_for(currency_code, on=on)
    except norgesbank.RateUnavailableError:
        return None


async def lock_draft_with_prefetched_rate(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    today: date | None,
    prefetched_fx: norgesbank.Rate | None = None,
) -> tuple[SalesDocument, date, norgesbank.Rate | None]:
    """Pre-fetch Norges Bank FX outside row locks, then lock the draft ``FOR UPDATE``.

    Ensures zero external HTTP runs while holding ``SalesDocument FOR UPDATE`` and
    returns a fresh ``populate_existing=True`` draft alongside ``issue_date`` and
    any pre-fetched midkurs matching ``(document.currency_code, issue_date)``.
    When ``prefetched_fx`` is supplied by an enclosing write transaction (e.g.
    recurring auto-send or spreadsheet import), skips ``release_db_before_io`` so
    the caller's transaction/savepoint is never committed prematurely.
    """
    _require_valid_document_pk(document_pk)
    pre_doc = await db.scalar(
        select(SalesDocument).where(
            SalesDocument.id == document_pk, SalesDocument.company_id == company.id
        )
    )
    if pre_doc is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")
    _assert_draft(pre_doc)
    pre_issue_date = _validate_issue_date(today or pre_doc.issue_date or oslo_today())
    prefetched_key: tuple[str, date] | None = None
    resolved_fx: norgesbank.Rate | None = None
    if (
        prefetched_fx is not None
        and prefetched_fx.currency_code.upper() == pre_doc.currency_code.upper()
    ):
        prefetched_key = (pre_doc.currency_code, pre_issue_date)
        resolved_fx = prefetched_fx
    elif (
        pre_doc.currency_code != "NOK"
        and pre_doc.currency_code in SUPPORTED_CURRENCIES
        and pre_doc.exchange_rate is None
    ):
        prefetched_key = (pre_doc.currency_code, pre_issue_date)
        resolved_fx = await prefetch_norgesbank_rate(
            db, currency_code=pre_doc.currency_code, on=pre_issue_date
        )

    document: SalesDocument | None = None
    issue_date = pre_issue_date
    had_prior_locks = has_active_tx_locks(db)
    for attempt in range(2):
        locked = await db.scalar(
            select(SalesDocument)
            .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked is None:
            raise InvoiceNotFoundError("finner ikke fakturaen")
        document = await get_document(
            db, company=company, document_pk=document_pk, populate_existing=True
        )
        _assert_draft(document)
        issue_date = _validate_issue_date(today or document.issue_date or oslo_today())
        needs_fx = (
            document.currency_code != "NOK"
            and document.currency_code in SUPPORTED_CURRENCIES
            and document.exchange_rate is None
        )
        if (
            needs_fx
            and prefetched_key != (document.currency_code, issue_date)
            and attempt == 0
            and not db.in_nested_transaction()
            and not has_uncommitted_writes(db)
            and not had_prior_locks
        ):
            # Release the read-only SalesDocument FOR UPDATE lock before HTTP via
            # commit (zero uncommitted writes; preserves expire_on_commit=False
            # ORM state on caller-held objects such as company and document).
            await db.commit()
            prefetched_key = (document.currency_code, issue_date)
            resolved_fx = await prefetch_norgesbank_rate(
                db, currency_code=document.currency_code, on=issue_date
            )
            continue
        break
    assert document is not None  # noqa: S101
    matched_fx = resolved_fx if prefetched_key == (document.currency_code, issue_date) else None
    return document, issue_date, matched_fx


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
    if exchange_rate > _MAX_EXCHANGE_RATE:
        raise InvalidExchangeRateError("valutakursen er for høy")
    return exchange_rate


async def lookup_exchange_rate(currency_code: str, *, on: date) -> norgesbank.Rate:
    """Look up Norges Bank's published midkurs for ``currency_code`` on or before ``on``."""
    currency = validate_currency(currency_code)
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
    checked_rate = _check_decimal(
        rate,
        field="fakturarabatt (%)",
        min_exponent=_RATE_EXPONENT,
        error_cls=InvalidDiscountError,
    )
    checked_amount = _check_decimal(
        amount,
        field="fakturarabatt (kr)",
        min_exponent=_MONEY_EXPONENT,
        error_cls=InvalidDiscountError,
    )
    if not ZERO <= checked_rate <= Decimal(1):
        raise InvalidDiscountError("fakturarabatt i prosent må være mellom 0 og 100")
    if checked_amount < ZERO:
        raise InvalidDiscountError("fakturarabatt i kroner kan ikke være negativ")
    if checked_amount > _MAX_MONEY_AMOUNT:
        raise InvalidDiscountError("fakturarabatten i kroner er for høy")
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


async def _validate_income_account(
    db: AsyncSession,
    company: Company,
    account_number: str,
    *,
    require_active: bool = True,
) -> str:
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
    if require_active and not account.is_active:
        raise InactiveAccountError(
            f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen før bokføring"
        )
    return cleaned


async def _build_lines(
    db: AsyncSession,
    company: Company,
    inputs: Sequence[LineInput],
    *,
    priced_on: date,
    require_active_accounts: bool = True,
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
        if quantity > _MAX_QUANTITY:
            raise InvalidLineError("antallet er for høyt")
        unit_price = _check_decimal(item.unit_price, field="pris", min_exponent=_PRICE_EXPONENT)
        if unit_price < ZERO:
            raise InvalidLineError("prisen kan ikke være negativ")
        if unit_price > _MAX_UNIT_PRICE:
            raise InvalidLineError("prisen er for høy")
        discount_rate = _check_decimal(
            item.discount_rate, field="rabatt", min_exponent=_RATE_EXPONENT
        )
        if not ZERO <= discount_rate <= Decimal(1):
            raise InvalidLineError("rabatten må være mellom 0 og 100 prosent")

        income_account = option.income_account
        if item.income_account_number is not None and item.income_account_number.strip():
            income_account = await _validate_income_account(
                db,
                company,
                item.income_account_number,
                require_active=require_active_accounts,
            )

        rate = await _rate_for(db, company, item.tax_code, priced_on)
        if company.is_private and rate > ZERO:
            raise InvalidLineError(
                "privatperson uten organisasjonsnummer kan ikke beregne merverdiavgift på "
                "fakturalinjer. Bruk mva-kode 0 (Ikke mva-registrert)"
            )
        try:
            extended = quantize_money(quantity * unit_price)
            net = line_net(quantity=quantity, unit_price=unit_price, discount_rate=discount_rate)
        except InvalidOperation as exc:
            raise InvalidLineError("linjebeløpet er for høyt") from exc
        if extended > _MAX_MONEY_AMOUNT or net > _MAX_MONEY_AMOUNT:
            raise InvalidLineError("linjebeløpet er for høyt")
        lines.append(
            SalesDocumentLine(
                line_no=index,
                description=strip_illegal_xml_chars(item.description).strip(),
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
