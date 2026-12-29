"""Quotes and order confirmations (tilbud og ordrebekreftelse) API endpoints.

Pre-sale commercial documents strictly scoped to ``company_id`` via
:data:`CurrentCompany`. Quotes never post accounting vouchers; converting a
quote creates a normal draft sales invoice through
:func:`myntos.domain.faktura.service.create_draft`.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field, model_validator

from myntos.api.deps import KEY_READ, CurrentCompany, DbSession, Storage, key_write
from myntos.api.files import file_response
from myntos.core.clock import as_utc
from myntos.db.session import release_db_before_io
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura.models import DEFAULT_LANGUAGE, MAX_INVOICE_NOTE_LENGTH
from myntos.domain.faktura.totals import totals as faktura_totals
from myntos.domain.faktura.vat import clean_decimal, percent
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.tilbud import pdf as tilbud_pdf
from myntos.domain.tilbud import service as tilbud_service
from myntos.domain.tilbud.models import Quote, QuoteKind, QuoteLine, QuoteStatus
from myntos.domain.tilbud.service import QuoteLineInput, QuoteStatusAction

router = APIRouter(tags=["tilbud"])

_MAX_PG_INT32 = 2_147_483_647
_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _reject_control_values(value: Any) -> None:
    if isinstance(value, str):
        if _CTRL_CHARS_RE.search(value):
            raise ValueError("feltet inneholder ugyldige tegn")
    elif isinstance(value, dict):
        for k, v in value.items():
            _reject_control_values(k)
            _reject_control_values(v)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_control_values(item)


class _SafeRequestModel(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _no_control_chars(cls, data: Any) -> Any:
        _reject_control_values(data)
        return data


class QuoteLinePayload(_SafeRequestModel):
    product_id: int | None = None
    description: str = Field(min_length=1, max_length=500)
    quantity: Decimal = Field(gt=0)
    unit: str = Field(default="stk", min_length=1, max_length=16)
    unit_price: Decimal = Field(ge=0)
    discount_percent: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    tax_code: str = Field(min_length=1, max_length=32)
    income_account_number: str | None = Field(default=None, max_length=32)

    def to_input(self) -> QuoteLineInput:
        return QuoteLineInput(
            product_id=self.product_id,
            description=self.description,
            quantity=self.quantity,
            unit=self.unit,
            unit_price=self.unit_price,
            discount_percent=self.discount_percent,
            tax_code=self.tax_code,
            income_account_number=self.income_account_number,
        )


class QuoteLineResponse(BaseModel):
    line_no: int
    product_id: int | None
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    discount_percent: Decimal
    tax_code: str
    tax_rate_percent: Decimal
    income_account_number: str
    net_amount: Decimal
    vat_amount: Decimal


class QuoteTaxSubtotalResponse(BaseModel):
    category: str
    rate_percent: Decimal
    reason: str | None
    taxable_amount: Decimal
    tax_amount: Decimal


class QuoteResponse(BaseModel):
    id: int
    company_id: int
    quote_number: str
    kind: QuoteKind
    status: QuoteStatus
    is_expired: bool

    party_id: int | None
    buyer_name: str
    buyer_orgnr: str | None
    buyer_address_line: str | None
    buyer_postal_code: str | None
    buyer_city: str | None
    buyer_country: str
    buyer_is_business: bool
    buyer_reference: str | None

    issue_date: date
    valid_until: date | None
    delivery_date: date | None
    language: str

    document_discount_percent: Decimal
    document_discount_amount: Decimal
    intro_text: str | None
    terms_text: str | None

    lines: list[QuoteLineResponse]
    subtotals: list[QuoteTaxSubtotalResponse]
    line_total: Decimal
    allowance_total: Decimal
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal

    converted_invoice_id: int | None
    content_fingerprint: str
    accepted_fingerprint: str | None = None
    sent_at: datetime | None
    accepted_at: datetime | None
    declined_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CreateQuoteRequest(_SafeRequestModel):
    kind: QuoteKind = QuoteKind.TILBUD
    party_id: int | None = None
    buyer_name: str | None = Field(default=None, max_length=255)
    buyer_orgnr: str | None = Field(default=None, max_length=11)
    buyer_address_line: str | None = Field(default=None, max_length=255)
    buyer_postal_code: str | None = Field(default=None, max_length=16)
    buyer_city: str | None = Field(default=None, max_length=128)
    buyer_country: str | None = Field(default=None, max_length=8)
    buyer_is_business: bool | None = None
    buyer_reference: str | None = Field(default=None, max_length=128)
    issue_date: date | None = None
    valid_until: date | None = None
    delivery_date: date | None = None
    language: str | None = Field(default=None, max_length=8)
    document_discount_percent: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    document_discount_amount: Decimal = Field(default=Decimal("0"), ge=0)
    intro_text: str | None = Field(default=None, max_length=4000)
    terms_text: str | None = Field(default=None, max_length=4000)
    lines: list[QuoteLinePayload] = Field(default_factory=list, max_length=500)


class UpdateQuoteRequest(_SafeRequestModel):
    kind: QuoteKind | None = None
    party_id: int | None = None
    buyer_name: str | None = Field(default=None, max_length=255)
    buyer_orgnr: str | None = Field(default=None, max_length=11)
    buyer_address_line: str | None = Field(default=None, max_length=255)
    buyer_postal_code: str | None = Field(default=None, max_length=16)
    buyer_city: str | None = Field(default=None, max_length=128)
    buyer_country: str | None = Field(default=None, max_length=8)
    buyer_is_business: bool | None = None
    buyer_reference: str | None = Field(default=None, max_length=128)
    issue_date: date | None = None
    valid_until: date | None = None
    delivery_date: date | None = None
    language: str | None = Field(default=None, max_length=8)
    document_discount_percent: Decimal | None = Field(default=None, ge=0, le=100)
    document_discount_amount: Decimal | None = Field(default=None, ge=0)
    intro_text: str | None = Field(default=None, max_length=4000)
    terms_text: str | None = Field(default=None, max_length=4000)
    lines: list[QuoteLinePayload] | None = Field(default=None, max_length=500)


class QuoteStatusRequest(_SafeRequestModel):
    status: QuoteStatusAction
    delivery_date: date | None = None
    expected_fingerprint: str | None = Field(default=None, max_length=128)


class ConvertQuoteRequest(_SafeRequestModel):
    due_date: date | None = None
    delivery_date: date | None = None
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)


class ConvertQuoteResponse(BaseModel):
    quote: QuoteResponse
    invoice_id: int
    invoice_status: str
    invoice_net_total: Decimal
    invoice_vat_total: Decimal
    invoice_gross_total: Decimal


def _line_response(line: QuoteLine) -> QuoteLineResponse:
    return QuoteLineResponse(
        line_no=line.line_no,
        product_id=line.product_id,
        description=line.description,
        quantity=clean_decimal(line.quantity),
        unit=line.unit,
        unit_price=line.unit_price,
        discount_percent=clean_decimal(line.discount_percent),
        tax_code=line.tax_code,
        tax_rate_percent=percent(line.tax_rate),
        income_account_number=line.income_account_number,
        net_amount=line.net_amount,
        vat_amount=line.vat_amount,
    )


def _quote_response(quote: Quote) -> QuoteResponse:
    computed = tilbud_service.quote_totals(quote)
    return QuoteResponse(
        id=quote.id,
        company_id=quote.company_id,
        quote_number=quote.quote_number,
        kind=quote.kind,
        status=quote.status,
        is_expired=tilbud_service.is_expired(quote),
        party_id=quote.party_id,
        buyer_name=quote.buyer_name,
        buyer_orgnr=quote.buyer_orgnr,
        buyer_address_line=quote.buyer_address_line,
        buyer_postal_code=quote.buyer_postal_code,
        buyer_city=quote.buyer_city,
        buyer_country=quote.buyer_country,
        buyer_is_business=quote.buyer_is_business,
        buyer_reference=quote.buyer_reference,
        issue_date=quote.issue_date,
        valid_until=quote.valid_until,
        delivery_date=quote.delivery_date,
        language=quote.language or DEFAULT_LANGUAGE,
        document_discount_percent=percent(quote.document_discount_rate),
        document_discount_amount=quote.document_discount_amount,
        intro_text=quote.intro_text,
        terms_text=quote.terms_text,
        lines=[_line_response(line) for line in quote.lines],
        subtotals=[
            QuoteTaxSubtotalResponse(
                category=sub.category.value,
                rate_percent=sub.percent,
                reason=sub.reason,
                taxable_amount=sub.taxable_amount,
                tax_amount=sub.tax_amount,
            )
            for sub in computed.subtotals
        ],
        line_total=computed.line_total,
        allowance_total=computed.allowance_total,
        net_total=computed.tax_exclusive,
        vat_total=computed.tax_total,
        gross_total=computed.payable,
        converted_invoice_id=quote.converted_invoice_id,
        content_fingerprint=tilbud_service.quote_content_fingerprint(quote),
        accepted_fingerprint=quote.accepted_fingerprint,
        sent_at=as_utc(quote.sent_at) if quote.sent_at is not None else None,
        accepted_at=as_utc(quote.accepted_at) if quote.accepted_at is not None else None,
        declined_at=as_utc(quote.declined_at) if quote.declined_at is not None else None,
        created_at=as_utc(quote.created_at),
        updated_at=as_utc(quote.updated_at),
    )


@router.get("/companies/{company_id}/tilbud", openapi_extra=KEY_READ)
async def list_tilbud(
    context: CurrentCompany,
    db: DbSession,
    quote_status: Annotated[QuoteStatus | None, Query(alias="status")] = None,
    kind: Annotated[QuoteKind | None, Query()] = None,
    sok: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[QuoteResponse]:
    """List quotes (tilbud) and order confirmations (ordrebekreftelse) for the company.

    Quotes and order confirmations are pre-sale commercial offers and post nothing
    to the general ledger. Results are ordered newest first with exact Decimal
    VAT subtotals and totals matching the sales invoice engine to the øre.
    Paginate with ``limit`` (1 to 500, default 100) and ``offset``.

    Optional query filters: ``status`` (``utkast``, ``sendt``, ``akseptert``,
    ``avslatt``, ``utlopt``, or ``fakturert``; ``utlopt`` also matches open quotes
    whose ``valid_until`` reply deadline has passed), ``kind`` (``tilbud`` or
    ``ordrebekreftelse``), and ``sok`` (case-insensitive substring match against
    quote number, customer name, orgnr, reference, or intro text).

    Requires ``quotes:read``.
    """
    require_permission(context.membership.role, Permission.QUOTES_READ)
    items = await tilbud_service.list_quotes(
        db,
        company=context.company,
        status=quote_status,
        kind=kind,
        search=sok.replace("\x00", "") if sok is not None else None,
        limit=limit,
        offset=offset,
    )
    return [_quote_response(item) for item in items]


@router.post(
    "/companies/{company_id}/tilbud",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette tilbud eller ordrebekreftelse"),
)
async def create_tilbud(
    payload: CreateQuoteRequest, context: CurrentCompany, db: DbSession
) -> QuoteResponse:
    """Create a new draft quote (tilbud) or order confirmation (ordrebekreftelse).

    Changes nothing in the general ledger. Myntos assigns the next sequential
    per-company number (``T-1``, ``T-2``, ...). Supply either a registered
    customer via ``party_id`` (must have ``party_type: "kunde"``) or manual
    ``buyer_name`` and optional address/orgnr. When ``party_id`` is set and
    ``buyer_is_business`` is omitted, ``buyer_is_business`` inherits from the
    customer (``true`` when the customer has an ``orgnr``, otherwise
    ``Party.is_business`` when set, defaulting to ``true``). Lines accept decimal strings for
    ``quantity``, ``unit_price`` (ex VAT in NOK), and ``discount_percent``
    (0 to 100), plus a Norwegian sales VAT code (``3``, ``31``, ``33``, ``5``,
    ``6``, ``52``, or ``0``) and optional ``product_id`` from ``produkter``.

    Document-level discounts (``document_discount_percent`` or
    ``document_discount_amount`` ex VAT) are mutually exclusive and allocated
    across VAT buckets identically to sales invoices. ``language`` accepts
    ``"nb"`` (Norwegian Bokmål) or ``"en"`` (English), defaulting to the
    customer's ``invoice_language`` when ``party_id`` is set.

    Refusals: 404 ``party_not_found`` or ``product_not_found`` if a referenced id
    does not belong to this company; 422 ``invalid_quote`` if customer, dates,
    discounts, language, VAT code, income account, or line values are invalid.
    Requires ``quotes:write``.
    """
    require_permission(context.membership.role, Permission.QUOTES_WRITE)
    quote = await tilbud_service.create_quote(
        db,
        company=context.company,
        kind=payload.kind,
        party_id=payload.party_id,
        buyer_name=payload.buyer_name,
        buyer_orgnr=payload.buyer_orgnr,
        buyer_address_line=payload.buyer_address_line,
        buyer_postal_code=payload.buyer_postal_code,
        buyer_city=payload.buyer_city,
        buyer_country=payload.buyer_country,
        buyer_is_business=payload.buyer_is_business,
        buyer_reference=payload.buyer_reference,
        issue_date=payload.issue_date,
        valid_until=payload.valid_until,
        delivery_date=payload.delivery_date,
        language=payload.language,
        document_discount_rate=payload.document_discount_percent / Decimal(100),
        document_discount_amount=payload.document_discount_amount,
        intro_text=payload.intro_text,
        terms_text=payload.terms_text,
        lines=[line.to_input() for line in payload.lines],
        created_by_user_id=context.membership.user_id,
    )
    return _quote_response(quote)


@router.get("/companies/{company_id}/tilbud/{quote_id}", openapi_extra=KEY_READ)
async def get_tilbud(quote_id: int, context: CurrentCompany, db: DbSession) -> QuoteResponse:
    """Fetch a single quote (tilbud) or order confirmation (ordrebekreftelse) with lines and totals.

    Refusals: 404 ``quote_not_found`` when the id does not belong to this company.
    Requires ``quotes:read``.
    """
    require_permission(context.membership.role, Permission.QUOTES_READ)
    quote = await tilbud_service.get_quote(db, company=context.company, quote_id=quote_id)
    return _quote_response(quote)


@router.patch(
    "/companies/{company_id}/tilbud/{quote_id}",
    openapi_extra=key_write("oppdatere tilbud eller ordrebekreftelse"),
)
async def update_tilbud(
    quote_id: int,
    payload: UpdateQuoteRequest,
    context: CurrentCompany,
    db: DbSession,
) -> QuoteResponse:
    """Update fields or lines on an existing quote or order confirmation.

    Only fields present in the request body are modified. Sending ``lines``
    replaces the line list and recomputes VAT subtotals and totals. Allowed on
    any quote that has not yet been accepted or converted to an invoice
    (``status`` not in ``akseptert``, ``fakturert``). Extending or clearing
    ``valid_until`` to today or a future date on an expired (``utlopt``) quote
    automatically restores its status to ``sendt`` (if previously sent) or
    ``utkast``.

    Refusals: 404 ``quote_not_found`` (or ``party_not_found`` / ``product_not_found``);
    409 ``quote_not_editable`` once status is ``akseptert`` or ``fakturert``;
    422 ``invalid_quote`` on invalid dates, discounts, language, VAT codes, or line values.
    Requires ``quotes:write``.
    """
    require_permission(context.membership.role, Permission.QUOTES_WRITE)
    fields = payload.model_fields_set
    quote = await tilbud_service.update_quote(
        db,
        company=context.company,
        quote_id=quote_id,
        kind=payload.kind
        if "kind" in fields and payload.kind is not None
        else tilbud_service.UNSET,
        party_id=payload.party_id if "party_id" in fields else tilbud_service.UNSET,
        buyer_name=payload.buyer_name if "buyer_name" in fields else tilbud_service.UNSET,
        buyer_orgnr=payload.buyer_orgnr if "buyer_orgnr" in fields else tilbud_service.UNSET,
        buyer_address_line=(
            payload.buyer_address_line if "buyer_address_line" in fields else tilbud_service.UNSET
        ),
        buyer_postal_code=(
            payload.buyer_postal_code if "buyer_postal_code" in fields else tilbud_service.UNSET
        ),
        buyer_city=payload.buyer_city if "buyer_city" in fields else tilbud_service.UNSET,
        buyer_country=payload.buyer_country if "buyer_country" in fields else tilbud_service.UNSET,
        buyer_is_business=(
            payload.buyer_is_business
            if "buyer_is_business" in fields and payload.buyer_is_business is not None
            else tilbud_service.UNSET
        ),
        buyer_reference=(
            payload.buyer_reference if "buyer_reference" in fields else tilbud_service.UNSET
        ),
        issue_date=(
            payload.issue_date
            if "issue_date" in fields and payload.issue_date is not None
            else tilbud_service.UNSET
        ),
        valid_until=payload.valid_until if "valid_until" in fields else tilbud_service.UNSET,
        delivery_date=payload.delivery_date if "delivery_date" in fields else tilbud_service.UNSET,
        language=(
            payload.language
            if "language" in fields and payload.language is not None
            else tilbud_service.UNSET
        ),
        document_discount_rate=(
            payload.document_discount_percent / Decimal(100)
            if "document_discount_percent" in fields
            and payload.document_discount_percent is not None
            else tilbud_service.UNSET
        ),
        document_discount_amount=(
            payload.document_discount_amount
            if "document_discount_amount" in fields and payload.document_discount_amount is not None
            else tilbud_service.UNSET
        ),
        intro_text=payload.intro_text if "intro_text" in fields else tilbud_service.UNSET,
        terms_text=payload.terms_text if "terms_text" in fields else tilbud_service.UNSET,
        lines=(
            [line.to_input() for line in payload.lines]
            if "lines" in fields and payload.lines is not None
            else tilbud_service.UNSET
        ),
    )
    return _quote_response(quote)


@router.delete(
    "/companies/{company_id}/tilbud/{quote_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette utkast til tilbud"),
)
async def delete_tilbud(quote_id: int, context: CurrentCompany, db: DbSession) -> None:
    """Delete a draft quote or order confirmation (status ``utkast`` only).

    Quotes that have already been sent, accepted, declined, expired, or invoiced
    cannot be deleted so commercial history stays intact.

    Refusals: 404 ``quote_not_found`` when not in this company; 409
    ``quote_not_deletable`` when status is not ``utkast``. Requires ``quotes:write``.
    """
    require_permission(context.membership.role, Permission.QUOTES_WRITE)
    await tilbud_service.delete_quote(db, company=context.company, quote_id=quote_id)


@router.post(
    "/companies/{company_id}/tilbud/{quote_id}/status",
    openapi_extra=key_write("oppdatere status på tilbud"),
)
async def update_tilbud_status(
    quote_id: int,
    payload: QuoteStatusRequest,
    context: CurrentCompany,
    db: DbSession,
) -> QuoteResponse:
    """Advance the lifecycle status of a quote or promote it to an order confirmation.

    Posts nothing to the ledger. Accepted ``status`` actions:
    - ``utkast``: reopens a declined (``avslatt``) or expired (``utlopt``) quote
      back to draft so it can be revised and resent.
    - ``sendt``: marks a draft quote/order as sent and records ``sent_at``.
    - ``akseptert``: marks an open quote as accepted and records ``accepted_at``.
    - ``avslatt``: marks an open quote as declined and records ``declined_at``.
    - ``utlopt``: marks a draft or sent quote as expired.
    - ``ordrebekreftelse``: promotes a ``tilbud`` into an ``ordrebekreftelse``
      (also setting status to ``akseptert`` if still open, and optionally setting
      ``delivery_date``).

    Refusals: 404 ``quote_not_found``; 409 ``invalid_quote_transition`` when the
    transition is disallowed from the current status (for example once ``fakturert``
    or when promoting a declined quote). Requires ``quotes:write``.
    """
    require_permission(context.membership.role, Permission.QUOTES_WRITE)
    quote = await tilbud_service.transition_status(
        db,
        company=context.company,
        quote_id=quote_id,
        action=payload.status,
        delivery_date=payload.delivery_date,
        expected_fingerprint=payload.expected_fingerprint,
    )
    return _quote_response(quote)


@router.post(
    "/companies/{company_id}/tilbud/{quote_id}/til-faktura",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette fakturautkast fra tilbud"),
)
async def convert_tilbud_to_faktura(
    quote_id: int,
    context: CurrentCompany,
    db: DbSession,
    payload: ConvertQuoteRequest | None = None,
) -> ConvertQuoteResponse:
    """Convert a quote or order confirmation into a draft sales invoice in one click.

    Copies the customer (or buyer snapshot), all item lines with discounts,
    document-level discount, language, buyer reference, quote number as
    ``order_reference``, and delivery date into a real draft ``SalesDocument``
    with identical totals to the øre. Sets the quote's ``status`` to ``fakturert``
    and stores ``converted_invoice_id``. Nothing is posted to the general ledger
    until the resulting draft invoice is reviewed and issued under Faktura.

    Refusals: 404 ``quote_not_found``; 409 ``quote_already_invoiced`` if this
    quote was already converted; 409 ``invalid_quote_transition`` if the quote is
    declined (``avslatt``); 422 ``invalid_quote`` if the quote has no lines.
    Requires ``invoices:write``.
    """
    require_permission(context.membership.role, Permission.QUOTES_WRITE)
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    opts = payload or ConvertQuoteRequest()
    quote, draft = await tilbud_service.convert_to_invoice(
        db,
        company=context.company,
        quote_id=quote_id,
        due_date=opts.due_date,
        delivery_date=opts.delivery_date,
        note=opts.note,
    )
    invoice_totals = faktura_totals(draft)
    return ConvertQuoteResponse(
        quote=_quote_response(quote),
        invoice_id=draft.id,
        invoice_status=draft.status.value,
        invoice_net_total=invoice_totals.tax_exclusive,
        invoice_vat_total=invoice_totals.tax_total,
        invoice_gross_total=invoice_totals.payable,
    )


@router.get("/companies/{company_id}/tilbud/{quote_id}/pdf", openapi_extra=KEY_READ)
async def download_tilbud_pdf(
    quote_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> Response:
    """Download a printable PDF for the quote (tilbud) or order confirmation (ordrebekreftelse).

    Rendered in Norwegian Bokmål (``Tilbud`` / ``Ordrebekreftelse``) or English
    (``Quote`` / ``Order Confirmation``) according to ``language``, including the
    company's uploaded invoice logo when configured, seller and buyer blocks,
    reply deadline or delivery date, itemized lines with discounts, VAT summary,
    intro text, and terms.

    Refusals: 404 ``quote_not_found`` when the id does not belong to this company.
    Requires ``quotes:read``.
    """
    require_permission(context.membership.role, Permission.QUOTES_READ)
    quote = await tilbud_service.get_quote(db, company=context.company, quote_id=quote_id)
    await release_db_before_io(db)
    logo = await logo_service.load_logo(storage, company=context.company)
    pdf_bytes = tilbud_pdf.render(quote, context.company, logo=logo)
    return file_response(
        pdf_bytes,
        media_type="application/pdf",
        filename=tilbud_pdf.filename_for(quote),
    )
