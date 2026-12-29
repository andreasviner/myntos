"""Catalogue, logo, PDF style, number-series, next-number, and FX rate routes for faktura.

Included on the parent ``faktura`` router **before** ``/faktura/{document_id}`` so
literal path segments (``logo``, ``utseende``, ``nummerserie``, ``neste-nummer``,
``valutakurs``) never collide with the integer ``document_id`` parameter.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, File, Query, Response, UploadFile, status

from myntos import ext
from myntos.api.deps import (
    FAKTURA_INTEGRATION,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
    key_write,
)
from myntos.api.files import file_response
from myntos.core.config import get_settings
from myntos.core.i18n import is_english
from myntos.db.session import release_db_before_io
from myntos.domain.faktura import compliance, kid, portal_email
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import pdf as faktura_pdf
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS, UNITS
from myntos.domain.faktura.errors import InvalidInvoiceDateError
from myntos.domain.faktura.models import (
    DEFAULT_PAYMENT_TERM_DAYS,
    DEFAULT_UNIT_CODE,
    PdfStyle,
)
from myntos.domain.faktura.vat import percent
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.ledger.chart import TAX_CODES_BY_CODE

from .helpers import _call_oslo_today, _number_series_response
from .schemas import (
    EmailStylePreviewResponse,
    EmailStyleResponse,
    ExchangeRateResponse,
    FakturaCatalogueResponse,
    InvoiceSeriesResponse,
    LogoResponse,
    NextNumberResponse,
    PdfStyleResponse,
    SalesTaxOptionResponse,
    UnitResponse,
    UpdateEmailStyleRequest,
    UpdateInvoiceSeriesRequest,
    UpdateLogoLayoutRequest,
    UpdatePdfStyleRequest,
)

router = APIRouter(tags=["faktura"])


@router.get("/faktura/katalog", openapi_extra=KEY_READ | FAKTURA_INTEGRATION)
async def catalogue(user: CurrentUser) -> FakturaCatalogueResponse:
    """The VAT treatments and units an invoice line may use.

    Requires a session but no company: the catalogue is the same for everyone,
    and the rates shown here are the seeded ones. The rate that ends up on a line
    is resolved per company and per delivery date when the line is saved.
    """
    del user
    return FakturaCatalogueResponse(
        tax_options=[
            SalesTaxOptionResponse(
                tax_code=option.tax_code,
                label=option.label,
                income_account=option.income_account,
                note=option.note,
                rate_percent=percent(TAX_CODES_BY_CODE[option.tax_code].rate),
            )
            for option in SALES_TAX_OPTIONS
        ],
        units=[UnitResponse(code=unit.code, label=unit.label) for unit in UNITS],
        default_unit=DEFAULT_UNIT_CODE,
        default_payment_term_days=DEFAULT_PAYMENT_TERM_DAYS,
        e_invoice_mandatory_from=compliance.E_INVOICE_MANDATORY_FROM,
        # A deployment-level fact only: this endpoint has no company, and the
        # company's own KI switch is checked where it matters, in the optional
        # drafting plugin routes. The page consults both before showing the boxes.
        ai_available=(drafting_cfg := ext.invoice_drafting_config())[0],
        ai_max_chars=drafting_cfg[1],
        previous_month_end_lawful_date=faktura_service.previous_month_end_if_lawful(
            _call_oslo_today()
        ),
    )


@router.get("/companies/{company_id}/faktura/logo", openapi_extra=KEY_READ)
async def get_faktura_logo(context: CurrentCompany, db: DbSession, storage: Storage) -> Response:
    """Return the company's uploaded logo image (JPEG), or 404 when none is set.

    Used on invoice, credit note, quote, packing slip, and payment reminder PDFs
    as well as in the web company selector. Registered before
    ``/faktura/{document_id}`` so the literal ``logo`` segment never collides
    with the integer document id parameter. Requires ``ledger:read`` or
    ``quotes:read``.
    """
    if not has_permission(context.membership.role, Permission.LEDGER_READ):
        require_permission(context.membership.role, Permission.QUOTES_READ)
    await release_db_before_io(db)
    raw, content_type = await logo_service.get_logo_bytes(storage, company=context.company)
    return file_response(
        raw,
        media_type=content_type,
        filename="firmalogo.jpg",
        disposition="inline",
        fallback="firmalogo.jpg",
    )


@router.put(
    "/companies/{company_id}/faktura/logo",
    openapi_extra=key_write("laste opp firmalogo"),
)
async def upload_faktura_logo(
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    file: Annotated[UploadFile, File()],
) -> LogoResponse:
    """Upload or replace the company logo used on invoice PDFs and in the company selector.

    Accepts PNG, JPEG, or WebP up to 2 MB (verified by magic bytes and decoded in
    an isolated child process). Transparent PNG/WebP backgrounds are composited
    onto white, EXIF metadata is stripped, and the result is stored as a
    normalised baseline JPEG so the pure-Python PDF renderer embeds it cleanly
    on invoices, credit notes, quotes, packing slips, and payment reminders, and
    the website can show it in the multi-company selector. Replaces any prior
    logo.

    Refusals: 422 ``invalid_logo`` when empty, larger than 2 MB, or not a valid
    PNG/JPEG/WebP image. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    content = await file.read(logo_service.MAX_LOGO_BYTES + 1)
    uploaded = await logo_service.upload_logo(db, storage, company=context.company, content=content)
    return LogoResponse(
        has_logo=True,
        logo_version=logo_service.logo_version(context.company),
        logo_layout=logo_service.logo_layout_of(context.company),
        content_type=logo_service.LOGO_CONTENT_TYPE,
        width_px=uploaded.width_px,
        height_px=uploaded.height_px,
    )


@router.patch(
    "/companies/{company_id}/faktura/logo",
    openapi_extra=key_write("endre plassering av firmalogo på PDF"),
)
async def update_faktura_logo_layout(
    context: CurrentCompany,
    db: DbSession,
    payload: UpdateLogoLayoutRequest,
) -> LogoResponse:
    """Update how the company's uploaded logo is arranged on outgoing PDF headers.

    Applies to newly rendered invoice, credit note, quote, order confirmation,
    packing slip, and payment reminder PDFs. Already issued documents keep the
    archived PDF bytes they were issued with. Every layout keeps the seller's
    full legal name on the PDF (bokføringsforskriften § 5-1-1 nr. 2). Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    updated = await logo_service.update_logo_layout(
        db, company=context.company, layout=payload.logo_layout
    )
    return LogoResponse(
        has_logo=context.company.logo_storage_key is not None,
        logo_version=logo_service.logo_version(context.company),
        logo_layout=updated,
    )


@router.delete(
    "/companies/{company_id}/faktura/logo",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("fjerne firmalogo"),
)
async def delete_faktura_logo(
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> None:
    """Remove the company's uploaded logo from both database and storage.

    Future rendered PDFs and the web company selector will omit the logo; PDFs
    already archived in the bilag archive keep the bytes they were issued with.
    Refusals: 404 ``logo_not_found`` when the company has no logo uploaded.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await logo_service.delete_logo(db, storage, company=context.company)


@router.patch(
    "/companies/{company_id}/faktura/utseende",
    openapi_extra=key_write("endre standard fakturautseende"),
)
async def update_faktura_pdf_style(
    context: CurrentCompany,
    db: DbSession,
    payload: UpdatePdfStyleRequest,
) -> PdfStyleResponse:
    """Update the company's default visual style for newly created invoice PDFs.

    Applies as the default for new invoice drafts (`standard`, `moderne`,
    `klassisk`, `minimalistisk`, or `kontrast`). Individual drafts can still
    override `pdf_style` when created or edited, and already issued invoices
    always keep the visual style they were issued with. Registered before
    ``/faktura/{document_id}`` so the literal ``utseende`` segment never
    collides with integer document ids. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    updated = await faktura_service.update_company_pdf_style(
        db, company=context.company, pdf_style=payload.invoice_pdf_style
    )
    return PdfStyleResponse(invoice_pdf_style=updated)


@router.get(
    "/companies/{company_id}/faktura/utseende/eksempel",
    openapi_extra=KEY_READ,
)
async def preview_faktura_pdf_style(
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    stil: Annotated[PdfStyle | None, Query()] = None,
    logo_utforming: Annotated[logo_service.LogoLayout | None, Query()] = None,
    spraak: Annotated[Literal["nb", "en"] | None, Query()] = None,
    inline: Annotated[bool, Query()] = False,
) -> Response:
    """Render an unsaved sample invoice PDF showing a chosen visual style and logo layout.

    Uses the company's real seller details, uploaded logo (and logo layout),
    primary bank account, and OCR/KID format (when enabled) with realistic
    sample lines so a person can compare ``standard``, ``moderne``,
    ``klassisk``, ``minimalistisk``, and ``kontrast`` (or ``side_by_side``,
    ``stacked``, ``compact_name``, and ``none`` logo header placements) before
    saving a default or issuing an invoice. Stores nothing and takes no number
    from the invoice series. Pass ``?stil=<style>`` (defaults to the company's
    configured style), ``?logo_utforming=<layout>`` (defaults to the company's
    configured logo layout), ``?spraak=nb|en`` (defaults to the active request
    language), and ``?inline=1`` for inline browser framing. Registered before
    ``/faktura/{document_id}`` so the literal ``utseende`` segment never
    collides with integer document ids. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    today = _call_oslo_today()
    chosen_style = stil or faktura_service.company_pdf_style_of(context.company)
    chosen_lang = spraak or ("en" if is_english() else "nb")
    series = await faktura_service.get_number_series(db, company=context.company, today=today)
    sample = faktura_pdf.build_sample_document(
        context.company,
        style=chosen_style,
        language=chosen_lang,
        issue_date=today,
        document_number=series.next_document_number,
        prefix=series.prefix,
    )
    await release_db_before_io(db)
    logo = await logo_service.load_logo(
        storage, company=context.company, layout_override=logo_utforming
    )
    filename = (
        f"sample-invoice-{chosen_style.value}.pdf"
        if chosen_lang == "en"
        else f"eksempel-faktura-{chosen_style.value}.pdf"
    )
    return file_response(
        faktura_pdf.render(sample, logo=logo, style=chosen_style),
        media_type="application/pdf",
        filename=filename,
        disposition="inline" if inline else "attachment",
        fallback="eksempel-faktura.pdf",
    )


@router.patch(
    "/companies/{company_id}/faktura/epost-utseende",
    openapi_extra=key_write("endre utseende på faktura-e-post"),
)
async def update_faktura_email_style(
    context: CurrentCompany,
    db: DbSession,
    payload: UpdateEmailStyleRequest,
) -> EmailStyleResponse:
    """Update the company's visual theme and/or logo header layout for outgoing document emails.

    Applies to outgoing invoice, credit note, quote, payment reminder, and
    recurring invoice HTML emails sent via the EEA document mail transport.
    Supply ``invoice_email_style`` (`standard`, `moderne`, `klassisk`,
    `minimalistisk`, or `kontrast`), ``email_logo_layout`` (`side_by_side`,
    `stacked`, `compact_name`, `top_right`, or `none`), or both. Registered before
    ``/faktura/{document_id}`` so the literal ``epost-utseende`` segment never
    collides with integer document ids. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if payload.invoice_email_style is not None:
        await faktura_service.update_company_email_style(
            db, company=context.company, email_style=payload.invoice_email_style
        )
    if payload.email_logo_layout is not None:
        await logo_service.update_email_logo_layout(
            db, company=context.company, layout=payload.email_logo_layout
        )
    return EmailStyleResponse(
        invoice_email_style=faktura_service.company_email_style_of(context.company),
        email_logo_layout=logo_service.email_logo_layout_of(context.company),
    )


@router.get(
    "/companies/{company_id}/faktura/epost-utseende/eksempel",
    openapi_extra=KEY_READ,
)
async def preview_faktura_email_style(
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    stil: Annotated[PdfStyle | None, Query()] = None,
    logo_utforming: Annotated[logo_service.EmailLogoLayout | None, Query()] = None,
    spraak: Annotated[Literal["nb", "en"] | None, Query()] = None,
) -> EmailStylePreviewResponse:
    """Render an unsaved sample invoice email showing a chosen email theme and logo layout.

    Uses the company's real name, reply-to email, uploaded logo (embedded as a
    data URL for safe browser iframe framing), primary bank account, and
    OCR/KID preview with realistic sample invoice details so a person can
    compare all five email styles (``standard``, ``moderne``, ``klassisk``,
    ``minimalistisk``, ``kontrast``) and all five logo header placements
    (``side_by_side``, ``stacked``, ``compact_name``, ``top_right``, ``none``)
    before saving.
    Stores nothing, sends no email, and takes no number from the invoice
    series. Registered before ``/faktura/{document_id}``. Requires
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    today = _call_oslo_today()
    chosen_style = stil or faktura_service.company_email_style_of(context.company)
    chosen_layout = (
        logo_utforming
        if logo_utforming is not None
        else logo_service.email_logo_layout_of(context.company)
    )
    chosen_lang = spraak or ("en" if is_english() else "nb")
    series = await faktura_service.get_number_series(db, company=context.company, today=today)
    upcoming = series.next_document_number
    primary_account = context.company.primary_bank_account
    if primary_account is not None and not getattr(primary_account, "is_invoice_eligible", True):
        primary_account = None
    preview_kid = (
        kid.preview_for_next(
            upcoming,
            issue_date=today,
            config=kid.config_from_bank_account(primary_account),
            prefix=series.prefix,
        )
        if primary_account is not None and primary_account.ocr_enabled
        else None
    )
    await release_db_before_io(db)
    logo = await logo_service.load_email_logo(
        storage, company=context.company, layout_override=chosen_layout
    )
    preview_bank_account: str | None = None
    if primary_account is not None:
        if (
            getattr(primary_account, "account_kind", "norsk_bank") == "utenlandsk_bank"
            and primary_account.iban
        ):
            preview_bank_account = primary_account.iban
        else:
            preview_bank_account = primary_account.account
    sample = portal_email.build_sample_email_preview(
        seller_name=context.company.name,
        reply_to=context.company.email,
        document_number=upcoming,
        issue_date=today,
        bank_account=preview_bank_account,
        payment_reference=preview_kid,
        style=chosen_style,
        logo_layout=chosen_layout,
        logo=logo,
        portal_base_url=get_settings().frontend_base_url,
        language=chosen_lang,
        iban=primary_account.iban if primary_account is not None else None,
        bic=primary_account.bic if primary_account is not None else None,
    )
    return EmailStylePreviewResponse(
        company_id=context.company.id,
        style=sample.style,
        logo_layout=sample.logo_layout,
        subject=sample.subject,
        text_body=sample.text_body,
        html_body=sample.html_body,
        reply_to=sample.reply_to,
        has_logo=context.company.logo_storage_key is not None,
    )


@router.get("/companies/{company_id}/faktura/nummerserie", openapi_extra=KEY_READ)
async def get_number_series(context: CurrentCompany, db: DbSession) -> InvoiceSeriesResponse:
    """Read the company's invoice numbering settings and next-number preview.

    Returns whether the company uses yearly numbering with leading calendar year
    (``year_sequence``, the default for new companies; resets each calendar
    year with configurable ``year_digits`` 2-6 and ``year_separator`` ``"-"``
    or ``""``) or continuous numbering (``sequential``, plain integers by
    default or optional zero-padding via ``sequential_digits`` 1-6), the
    optional custom alphanumeric ``prefix`` (e.g. ``""``, ``"INV-"``,
    ``"FAK-"``) and whether ``can_change_prefix`` is still true (only before
    the company's first issued invoice or credit note under
    bokføringsforskriften § 5-1-3), along with the exact preview of the next
    document number and numeric KID and the § 5-1-3 minimum allowed next number
    for each mode. Registered before ``/faktura/{document_id}``. Requires
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    today = _call_oslo_today()
    status_obj = await faktura_service.get_number_series(db, company=context.company, today=today)
    preview_date = (
        date(status_obj.current_year, today.month, min(today.day, 28))
        if status_obj.current_year != today.year
        else today
    )
    return _number_series_response(
        status_obj,
        issue_date=preview_date,
        kid_config=kid.config_from_bank_account(context.company.primary_bank_account),
    )


@router.put(
    "/companies/{company_id}/faktura/nummerserie",
    openapi_extra=key_post("endre fakturanummerering"),
)
async def update_number_series(
    payload: UpdateInvoiceSeriesRequest,
    context: CurrentCompany,
    db: DbSession,
) -> InvoiceSeriesResponse:
    """Update invoice numbering format, optional prefix, digits, separator, or next number.

    Switches between ``year_sequence`` (leading year resetting each calendar
    year, e.g. ``2026-0001``, ``20260001``, or ``INV-2026-0001``) and
    ``sequential`` (continuous numbers, plain or zero-padded, e.g. ``1001`` or
    ``FAK-1001``), optionally sets a custom alphanumeric ``prefix`` (trimmed
    and uppercased; ``""`` for no prefix, or 1-8 uppercase ASCII letters/digits
    starting with a letter and optionally ending with ``-`` such as ``"INV-"``,
    ``"FAK-"``, ``"A-"``, or ``"INV"``; ``"TEST-"`` is reserved for practice
    test companies), optionally sets ``sequence_digits`` (2-6 for
    ``year_sequence``, 1-6 for ``sequential`` where 1 means no leading zeros)
    and ``year_separator`` (``"-"`` or ``""`` for ``year_sequence``), and
    optionally advances ``next_number`` forward within the chosen format (and
    calendar ``year`` when using ``year_sequence``). Enforces
    bokføringsforskriften § 5-1-3: already-issued invoices and credit notes are
    never changed, ``prefix`` can only be changed before the company has issued
    any invoice or credit note, and counters can never move backwards or
    collide with an already-issued document number. Registered before
    ``/faktura/{document_id}``.

    Refusals: 409 ``number_series_conflict`` when changing ``prefix`` after
    issuing documents, when ``next_number`` would move backwards, or when the
    resulting number was already issued; 422 ``invalid_number_series`` for
    invalid ``prefix`` syntax (including reserved ``TEST-``), invalid bounds,
    invalid ``sequence_digits`` or ``year_separator``, or supplying
    ``year``/``year_separator`` in ``sequential`` mode. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    today = _call_oslo_today()
    status_obj = await faktura_service.update_number_series(
        db,
        company=context.company,
        number_format=payload.number_format,
        prefix=payload.prefix,
        next_number=payload.next_number,
        year=payload.year,
        sequence_digits=payload.sequence_digits,
        year_separator=payload.year_separator,
        today=today,
    )
    preview_date = (
        date(status_obj.current_year, today.month, min(today.day, 28))
        if status_obj.current_year != today.year
        else today
    )
    return _number_series_response(
        status_obj,
        issue_date=preview_date,
        kid_config=kid.config_from_bank_account(context.company.primary_bank_account),
    )


@router.get("/companies/{company_id}/faktura/neste-nummer", openapi_extra=KEY_READ)
async def next_number(
    context: CurrentCompany,
    db: DbSession,
    on: Annotated[date | None, Query()] = None,
    bank_account_id: Annotated[int | None, Query()] = None,
) -> NextNumberResponse:
    """The number and KID the next issued invoice would get.

    Registered **before** ``/faktura/{document_id}``, and that is load-bearing
    rather than tidy: the path parameter there matches any segment and is only
    then validated as an ``int``, so a route declared after it would answer 422
    for this URL instead of running.

    Pass optional ``?on=YYYY-MM-DD`` to preview the document number and KID for
    a chosen invoice date (important for ``YYYY-XXXX`` yearly number series and
    for the date prefix in the automatic KID), and optional
    ``?bank_account_id=<id>`` to preview the KID using that bank account's OCR
    format, length, and modulus (defaults to the company's primary bank
    account). Also returns ``previous_month_end_lawful_date`` during the first
    15 Norwegian business days of a month (bokføringsforskriften § 5-1-3 tredje
    ledd).

    It reserves nothing. Nothing is taken from the number series and nothing is
    written, so an invoice issued between this call and the next issue, or
    issuing on a later day, moves the preview on, which is why the form labels
    what it shows as a preview rather than printing it as settled. Reserving
    instead would mean a draft that was never issued had taken a number out of
    the series, and a gap in the series is what an auditor reads as a deleted
    invoice.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    today = _call_oslo_today()
    preview_date = on or today
    if not 1900 <= preview_date.year <= 9999:
        raise InvalidInvoiceDateError("fakturadatoen må ha et firesifret årstall")
    series = await faktura_service.get_number_series(
        db, company=context.company, today=preview_date
    )
    upcoming = series.next_document_number
    selected_account = context.company.primary_bank_account
    if bank_account_id is not None:
        for acct in context.company.bank_accounts:
            if acct.id == bank_account_id:
                selected_account = acct
                break
    return NextNumberResponse(
        document_number=upcoming,
        payment_reference=kid.preview_for_next(
            upcoming,
            issue_date=preview_date,
            config=kid.config_from_bank_account(selected_account),
            prefix=series.prefix,
        ),
        prefix=series.prefix,
    )


@router.get("/companies/{company_id}/faktura/valutakurs", openapi_extra=KEY_READ)
async def get_exchange_rate(
    context: CurrentCompany,
    db: DbSession,
    valuta: Annotated[str, Query(min_length=3, max_length=3)],
    dato: Annotated[date | None, Query()] = None,
) -> ExchangeRateResponse:
    """Look up Norges Bank's published midkurs for foreign-currency invoicing.

    Returns NOK per 1 unit of ``valuta`` on ``dato`` (defaulting to today in
    Norway), automatically looking back up to 10 days over weekends and
    Norwegian public holidays and dividing out Norges Bank's ``UNIT_MULT``
    (e.g. JPY and ISK quoted per 100 units).

    Registered before ``/faktura/{document_id}`` so the literal ``valutakurs``
    segment never collides with the integer document id parameter. Refusals:
    422 ``unsupported_currency`` for unknown currency codes, and 502
    ``exchange_rate_unavailable`` when Norges Bank cannot be reached or has no
    published rate around ``dato``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    await release_db_before_io(db)
    rate = await faktura_service.lookup_exchange_rate(valuta, on=dato or _call_oslo_today())
    return ExchangeRateResponse(
        currency_code=rate.currency_code,
        quoted_on=rate.quoted_on,
        exchange_rate=rate.kroner_per_unit,
    )
