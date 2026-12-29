"""Draft and document CRUD, compliance check, copy, and EHF/PDF download routes."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response, status

from myntos.api.deps import (
    FAKTURA_INTEGRATION,
    KEY_READ,
    CurrentCompany,
    DbSession,
    Storage,
    key_write,
)
from myntos.api.files import file_response
from myntos.db.session import release_db_before_io
from myntos.domain.bilag import context as bilag_context
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import merged_pdf as merged_pdf_service
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import pdf as faktura_pdf
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import EhfNotAvailableError
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.faktura.service._common import _MAX_PG_INT32
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.peppol import service as peppol_service

from .helpers import (
    _call_oslo_today,
    _faktura_response,
    _peppol_setup_required,
    _violation_response,
)
from .schemas import (
    CreateFakturaRequest,
    FakturaResponse,
    UpdateFakturaRequest,
    ViolationResponse,
    discount_percent_to_rate,
)

router = APIRouter(tags=["faktura"])

# Upper bound on rows scanned when filtering sales documents by derived
# payment/credit state so a single request can never hydrate an unbounded table.
_MAX_DERIVED_FILTER_SCAN = 2000


def _matches_derived_invoice_filters(
    document: SalesDocument,
    *,
    credit_summary: faktura_service.CreditSummary | None,
    settlement: faktura_payments.Settlement | None,
    payment_state: str | None,
    overdue_only: bool,
    exclude_credited: bool,
    today: date,
) -> bool:
    doc_state = None if settlement is None else settlement.state.value
    if payment_state is not None and doc_state != payment_state:
        return False
    if overdue_only:
        owing = settlement is not None and settlement.state in {
            faktura_payments.PaymentState.UBETALT,
            faktura_payments.PaymentState.DELVIS_BETALT,
        }
        if not (owing and document.due_date is not None and document.due_date < today):
            return False
    if exclude_credited:
        has_credit = bool(credit_summary and credit_summary.document_ids)
        if document.status == InvoiceStatus.UTSTEDT and (
            document.document_type == DocumentType.KREDITNOTA
            or doc_state == "kreditert"
            or (doc_state is None and has_credit)
        ):
            return False
    return True


@router.get("/companies/{company_id}/faktura", openapi_extra=KEY_READ | FAKTURA_INTEGRATION)
async def list_faktura(
    context: CurrentCompany,
    db: DbSession,
    # Aliased because ``status`` is taken by fastapi.status, imported here for
    # the response codes. Annotated rather than a plain default so the Query()
    # call is metadata rather than an argument default.
    status_filter: Annotated[InvoiceStatus | None, Query(alias="status")] = None,
    document_type: Annotated[DocumentType | None, Query()] = None,
    party_id: Annotated[int | None, Query()] = None,
    payment_state: Annotated[
        Literal["ubetalt", "delvis_betalt", "betalt", "kreditert", "tapsfort"] | None, Query()
    ] = None,
    overdue_only: Annotated[bool, Query()] = False,
    exclude_credited: Annotated[bool, Query()] = False,
    fra: Annotated[date | None, Query()] = None,
    til: Annotated[date | None, Query()] = None,
    sok: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[FakturaResponse]:
    """The company's invoice book: drafts, issued invoices and credit notes, newest first.

    A *faktura* is a sales invoice and a *kreditnota* the credit note that
    reverses one; both are in this one list and share one number series. Each
    entry is the whole document: buyer, lines, VAT subtotals and totals (amounts
    as decimal strings), and for a draft also ``violations``, what still stands
    between it and a lawful invoice (the same findings as ``…/kontroll``). An
    issued invoice that has been credited names its credit note in
    ``credited_by_document_id``. An issued faktura says whether it is paid:
    ``payment_state`` (``ubetalt``, ``delvis_betalt``, ``betalt`` or
    ``kreditert``), ``paid_amount``, ``outstanding``, ``overdue`` and the
    ``payments`` registered with ``POST …/faktura/{document_id}/innbetalinger``.

    Optional query filters: ``status`` (``utkast`` or ``utstedt``),
    ``document_type`` (``faktura`` or ``kreditnota``), ``party_id`` (customer
    id), ``payment_state`` (``ubetalt``, ``delvis_betalt``, ``betalt``, or
    ``kreditert``), ``overdue_only=true`` (unpaid invoices past due date),
    ``exclude_credited=true`` (hides credit notes and fully credited invoices
    while keeping drafts and partially credited invoices),
    issue-date range ``fra`` / ``til``, and ``sok`` (case-insensitive search
    across invoice number, buyer name, buyer orgnr, KID, ``buyer_reference``,
    and ``order_reference``). Paginate with ``limit`` (1 to 500, default 100)
    and ``offset``.

    Any role that may read the books may call it. Only this company's documents
    are ever listed.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    needs_issued_only = payment_state is not None or overdue_only
    needs_derived_filter = needs_issued_only or exclude_credited
    effective_status = (
        InvoiceStatus.UTSTEDT if needs_issued_only and status_filter is None else status_filter
    )
    if needs_derived_filter:
        today = _call_oslo_today()
        target_count = offset + limit
        batch_size = min(max(limit * 2, 100), 500)
        cursor = 0
        scanned = 0
        matched: list[
            tuple[
                SalesDocument,
                faktura_service.CreditSummary | None,
                faktura_payments.Settlement | None,
            ]
        ] = []
        while scanned < _MAX_DERIVED_FILTER_SCAN and len(matched) < target_count:
            chunk_limit = min(batch_size, _MAX_DERIVED_FILTER_SCAN - scanned)
            chunk_docs = await faktura_service.list_documents(
                db,
                company=context.company,
                status=effective_status,
                document_type=document_type,
                party_pk=party_id,
                from_date=fra,
                to_date=til,
                search=sok,
                limit=chunk_limit,
                offset=cursor,
            )
            if not chunk_docs:
                break
            chunk_ids = [d.id for d in chunk_docs]
            chunk_summaries = await faktura_service.credit_summaries(
                db, chunk_ids, company_id=context.company.id
            )
            chunk_settled = await faktura_payments.settlements(
                db,
                company=context.company,
                documents=chunk_docs,
                credited_amounts={
                    doc_id: s.credited_amount for doc_id, s in chunk_summaries.items()
                },
                credited_nok_amounts={
                    doc_id: s.credited_amount_nok for doc_id, s in chunk_summaries.items()
                },
            )
            for doc in chunk_docs:
                summary = chunk_summaries.get(doc.id)
                settlement = chunk_settled.get(doc.id)
                if _matches_derived_invoice_filters(
                    doc,
                    credit_summary=summary,
                    settlement=settlement,
                    payment_state=payment_state,
                    overdue_only=overdue_only,
                    exclude_credited=exclude_credited,
                    today=today,
                ):
                    matched.append((doc, summary, settlement))
                    if len(matched) >= target_count:
                        break
            scanned += len(chunk_docs)
            cursor += len(chunk_docs)
            if len(chunk_docs) < chunk_limit:
                break
        page_entries = matched[offset : offset + limit]
        documents = [doc for doc, _, _ in page_entries]
        summaries = {doc.id: summary for doc, summary, _ in page_entries if summary is not None}
        settled = {
            doc.id: settlement for doc, _, settlement in page_entries if settlement is not None
        }
    else:
        documents = await faktura_service.list_documents(
            db,
            company=context.company,
            status=effective_status,
            document_type=document_type,
            party_pk=party_id,
            from_date=fra,
            to_date=til,
            search=sok,
            limit=limit,
            offset=offset,
        )
        summaries = await faktura_service.credit_summaries(
            db, [d.id for d in documents], company_id=context.company.id
        )
        settled = await faktura_payments.settlements(
            db,
            company=context.company,
            documents=documents,
            credited_amounts={doc_id: s.credited_amount for doc_id, s in summaries.items()},
            credited_nok_amounts={doc_id: s.credited_amount_nok for doc_id, s in summaries.items()},
        )
    doc_ids = [d.id for d in documents]
    sent = await peppol_service.latest_transmissions(
        db, company=context.company, document_pks=doc_ids
    )
    refunded = await faktura_payments.refund_settlements(
        db, company=context.company, documents=documents
    )
    attachments_by_doc = await portal_service.list_extra_attachments_for_documents(
        db, company=context.company, document_pks=doc_ids
    )
    internal_notes = await bilag_context.sales_document_internal_notes(
        db, context.company.id, doc_ids
    )
    setup_required = await _peppol_setup_required(db, context.company)
    return [
        _faktura_response(
            document,
            credit_summary=summaries.get(document.id),
            sending=sent.get(document.id),
            settlement=settled.get(document.id),
            refund_settlement=refunded.get(document.id),
            attachments=attachments_by_doc.get(document.id, ()),
            peppol_setup_required=setup_required,
            seller_bank_account_ocr_enabled=faktura_service.chosen_bank_account_ocr_enabled(
                document, context.company
            ),
            seller_bank_account_kid_config=faktura_service.chosen_bank_account_kid_config(
                document, context.company
            ),
            internal_note=internal_notes.get(document.id),
        )
        for document in documents
    ]


@router.post(
    "/companies/{company_id}/faktura",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("lage et utkast til faktura") | FAKTURA_INTEGRATION,
)
async def create_faktura(
    payload: CreateFakturaRequest, context: CurrentCompany, db: DbSession
) -> FakturaResponse:
    """Create a draft sales invoice (fakturautkast). Nothing is numbered, posted, or sent yet.

    Supply buyer details (either ``party_id`` from ``GET …/parties`` or inline
    buyer fields) and one or more ``lines`` with ``description``, ``quantity``,
    ``unit_price`` (decimal string), and ``tax_code`` (from ``GET /api/v1/faktura/katalog``).
    Supports NOK and foreign currencies (with Norges Bank rates), line/document
    discounts, Norwegian or English PDFs (``language``), and automatic KID
    generation (``payment_reference_auto``).

    References: ``buyer_reference`` is «Deres referanse» (EN 16931 BT-10) and
    ``order_reference`` the buyer's purchase order number (BT-13), the PO a
    buyer's accounts payable matches the invoice against. Never put our own
    numbers there: our quote or order number is ``sales_order_reference``
    (BT-14) and a project code ``project_reference`` (BT-11). When the
    request leaves both ``buyer_reference`` and ``order_reference`` out and
    ``party_id`` names a customer with a ``default_buyer_reference`` or
    ``default_order_reference``, those are used; send either key (even as null)
    to opt out. A customer with ``reference_required=true`` gets a blocking
    ``buyer_reference`` violation until one of the two is filled in.

    Returns the saved draft including live ``violations`` (the same compliance
    findings as ``GET …/faktura/{document_id}/kontroll``). Free to edit or delete
    until issued with ``POST …/faktura/{document_id}/utsted``. Refusals: 422
    ``invalid_line``, ``invalid_discount``, ``unsupported_currency``,
    ``unsupported_sales_tax_code``, or ``not_a_customer``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    document = await faktura_service.create_draft(
        db,
        company=context.company,
        party_pk=payload.party_id,
        buyer_name=payload.buyer_name,
        buyer_orgnr=payload.buyer_orgnr,
        buyer_address_line=payload.buyer_address_line,
        buyer_postal_code=payload.buyer_postal_code,
        buyer_city=payload.buyer_city,
        buyer_country=payload.buyer_country,
        buyer_is_business=payload.buyer_is_business,
        issue_date=payload.issue_date,
        delivery_date=payload.delivery_date,
        delivery_place=payload.delivery_place,
        due_date=payload.due_date,
        buyer_reference=payload.buyer_reference,
        order_reference=payload.order_reference,
        sales_order_reference=payload.sales_order_reference,
        project_reference=payload.project_reference,
        project_id=payload.project_id,
        dimension_value_ids=payload.dimension_value_ids,
        payment_reference=payload.payment_reference,
        payment_reference_auto=payload.payment_reference_auto,
        bank_account_pk=payload.bank_account_id,
        note=payload.note,
        reverse_charge=payload.reverse_charge,
        document_discount_rate=discount_percent_to_rate(
            payload.document_discount_percent, is_document=True
        ),
        document_discount_amount=payload.document_discount_amount,
        language=payload.language,
        pdf_style=payload.pdf_style,
        currency_code=payload.currency_code,
        exchange_rate=payload.exchange_rate,
        exchange_rate_date=payload.exchange_rate_date,
        lines=[line.to_input() for line in payload.lines],
        # A key sent, even as null, is an answer; only a request that never
        # mentioned references gets the customer's standing one.
        inherit_party_reference=not (
            {"buyer_reference", "order_reference"} & payload.model_fields_set
        ),
    )
    saved_ctx = await bilag_context.upsert_sales_document_context(
        db,
        company=context.company,
        document=document,
        context_input=payload.booking_context,
        internal_note=payload.internal_note,
        internal_note_sent="internal_note" in payload.model_fields_set,
    )
    setup_required = await _peppol_setup_required(db, context.company)
    violations = await faktura_service.check_with_books(
        db,
        company=context.company,
        document=document,
        today=_call_oslo_today(),
        peppol_setup_required=setup_required,
    )
    return _faktura_response(
        document,
        peppol_setup_required=setup_required,
        violations_override=violations,
        internal_note=saved_ctx.human_note if saved_ctx else None,
    )


@router.get(
    "/companies/{company_id}/faktura/{document_id}",
    openapi_extra=KEY_READ | FAKTURA_INTEGRATION,
)
async def get_faktura(document_id: int, context: CurrentCompany, db: DbSession) -> FakturaResponse:
    """One invoice or credit note, with its lines, VAT subtotals and totals.

    ``status`` says where the document is in its life. ``utkast`` is a draft: it
    has no number, is not in the books, and may be changed with PATCH or
    discarded with DELETE. ``utstedt`` is issued: numbered, posted to the
    ledger, and never changed again, because Norwegian bookkeeping rules
    (bokføringsforskriften § 5-2-7) allow an issued invoice to be corrected only
    by a kreditnota, ``POST …/kreditnota``.

    For a draft, ``violations`` lists what the rules for a sales document
    (bokføringsforskriften § 5-1) still find missing, each with a ``severity``:
    ``blokkerende`` stops it being issued, ``advarsel`` is only worth knowing.
    ``seller_bank_account`` is the kontonummer (bank account number) the
    invoice tells the customer to pay into, taken from the company's own
    accounts; null means the company has none, and then nothing can be issued.
    ``payment_reference`` is the KID, the Norwegian payment reference, which
    issuing sets when ``payment_reference_auto`` is true. Amounts are decimal
    strings.

    On an issued faktura, ``payment_state`` says whether the customer has paid
    (``ubetalt``, ``delvis_betalt``, ``betalt``, or ``kreditert`` once a
    kreditnota cancelled it), ``outstanding`` how much is left, ``overdue``
    whether the due date has passed with money still owed, and ``payments`` the
    payments registered, each with its voucher. Null on a draft and a
    kreditnota.

    404 ``invoice_not_found`` when the id is not one of this company's
    documents: list them with ``GET …/faktura`` to find the right one.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    document = await faktura_service.get_document(
        db, company=context.company, document_pk=document_id
    )
    summaries = await faktura_service.credit_summaries(
        db, [document.id], company_id=context.company.id
    )
    sent = await peppol_service.latest_transmissions(
        db, company=context.company, document_pks=[document.id]
    )
    settled = await faktura_payments.settlements(
        db,
        company=context.company,
        documents=[document],
        credited_amounts={doc_id: s.credited_amount for doc_id, s in summaries.items()},
        credited_nok_amounts={doc_id: s.credited_amount_nok for doc_id, s in summaries.items()},
    )
    refund_settlement = await faktura_payments.refund_settlement_of(
        db, company=context.company, document=document
    )
    attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document.id
    )
    internal_notes = await bilag_context.sales_document_internal_notes(
        db, context.company.id, [document.id]
    )
    setup_required = await _peppol_setup_required(db, context.company)
    violations_override = (
        await faktura_service.check_with_books(
            db,
            company=context.company,
            document=document,
            today=_call_oslo_today(),
            peppol_setup_required=setup_required,
            attachments=attachments,
        )
        if not document.is_issued
        else None
    )
    return _faktura_response(
        document,
        credit_summary=summaries.get(document.id),
        sending=sent.get(document.id),
        settlement=settled.get(document.id),
        refund_settlement=refund_settlement,
        attachments=attachments,
        peppol_setup_required=setup_required,
        violations_override=violations_override,
        internal_note=internal_notes.get(document.id),
    )


@router.patch(
    "/companies/{company_id}/faktura/{document_id}",
    openapi_extra=key_write("endre et fakturautkast"),
)
async def update_faktura(
    document_id: int,
    payload: UpdateFakturaRequest,
    context: CurrentCompany,
    db: DbSession,
) -> FakturaResponse:
    """Update a draft sales invoice (fakturautkast) before it is issued.

    Only fields provided in the request are replaced; pass ``lines`` to replace
    the line list. Returns the updated draft with recalculated totals and live
    § 5-1 compliance ``violations``.

    Refused with 409 ``invoice_not_draft`` once the invoice has been issued
    (bokføringsforskriften § 5-2-7: issued documents are immutable and corrected
    with a credit note via ``POST …/faktura/{document_id}/kreditnota``), 404
    ``invoice_not_found``, or 422 on invalid lines, discounts, or currency.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    fields = payload.model_fields_set

    def _cleared(name: str) -> bool:
        return name in fields and getattr(payload, name) is None

    document = await faktura_service.update_draft(
        db,
        company=context.company,
        document_pk=document_id,
        party_pk=payload.party_id,
        buyer_name=payload.buyer_name,
        buyer_orgnr=payload.buyer_orgnr,
        clear_buyer_orgnr=_cleared("buyer_orgnr"),
        buyer_address_line=payload.buyer_address_line,
        clear_buyer_address_line=_cleared("buyer_address_line"),
        buyer_postal_code=payload.buyer_postal_code,
        clear_buyer_postal_code=_cleared("buyer_postal_code"),
        buyer_city=payload.buyer_city,
        clear_buyer_city=_cleared("buyer_city"),
        buyer_country=payload.buyer_country,
        buyer_is_business=payload.buyer_is_business,
        issue_date=payload.issue_date,
        clear_issue_date=_cleared("issue_date"),
        delivery_date=payload.delivery_date,
        clear_delivery_date=_cleared("delivery_date"),
        delivery_place=payload.delivery_place,
        clear_delivery_place=_cleared("delivery_place"),
        due_date=payload.due_date,
        clear_due_date=_cleared("due_date"),
        buyer_reference=payload.buyer_reference,
        order_reference=payload.order_reference,
        sales_order_reference=payload.sales_order_reference,
        project_reference=payload.project_reference,
        project_id=payload.project_id,
        clear_project=_cleared("project_id"),
        dimension_value_ids=(
            payload.dimension_value_ids if "dimension_value_ids" in fields else None
        ),
        payment_reference=payload.payment_reference,
        payment_reference_auto=payload.payment_reference_auto,
        bank_account_pk=payload.bank_account_id,
        clear_bank_account=_cleared("bank_account_id"),
        note=payload.note,
        reverse_charge=payload.reverse_charge,
        document_discount_rate=(
            None
            if payload.document_discount_percent is None
            else discount_percent_to_rate(payload.document_discount_percent, is_document=True)
        ),
        document_discount_amount=payload.document_discount_amount,
        language=payload.language,
        pdf_style=payload.pdf_style,
        currency_code=payload.currency_code,
        exchange_rate=payload.exchange_rate,
        clear_exchange_rate=_cleared("exchange_rate"),
        exchange_rate_date=payload.exchange_rate_date,
        clear_exchange_rate_date=_cleared("exchange_rate_date"),
        lines=None if payload.lines is None else [line.to_input() for line in payload.lines],
    )
    saved_ctx = await bilag_context.upsert_sales_document_context(
        db,
        company=context.company,
        document=document,
        context_input=payload.booking_context,
        internal_note=payload.internal_note,
        internal_note_sent="internal_note" in payload.model_fields_set,
    )
    attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document.id
    )
    setup_required = await _peppol_setup_required(db, context.company)
    violations = await faktura_service.check_with_books(
        db,
        company=context.company,
        document=document,
        today=_call_oslo_today(),
        peppol_setup_required=setup_required,
        attachments=attachments,
    )
    return _faktura_response(
        document,
        attachments=attachments,
        peppol_setup_required=setup_required,
        violations_override=violations,
        internal_note=saved_ctx.human_note if saved_ctx else None,
    )


@router.delete(
    "/companies/{company_id}/faktura/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette et fakturautkast") | FAKTURA_INTEGRATION,
)
async def delete_faktura(
    document_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> None:
    """Discard a draft.

    Only a draft. It has no number, so discarding it leaves no gap in the series,
    which is the whole reason numbering waits until issue.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    await faktura_service.delete_draft(
        db, company=context.company, document_pk=document_id, storage=storage
    )


@router.post(
    "/companies/{company_id}/faktura/{document_id}/kopier",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("kopiere en faktura til nytt utkast"),
)
async def copy_faktura(document_id: int, context: CurrentCompany, db: DbSession) -> FakturaResponse:
    """Create a fresh draft invoice using an existing invoice, draft, or credit note as a template.

    Copies buyer details (refreshed from the customer register when linked to a
    ``party_id``), lines, discounts, currency, PDF language, references,
    delivery place, invoice note, and bank account selection. Sets fresh
    ``delivery_date`` (today in Norway) and ``due_date`` (preserving the
    original payment-term span in days, or 14 days by default).

    Nothing is numbered, posted, or sent; old KIDs, attachments, and foreign
    exchange rates are deliberately cleared so the new draft starts clean and
    can be freely edited with ``PATCH …/faktura/{document_id}`` or discarded
    with ``DELETE …/faktura/{document_id}``.

    Refusals: 404 ``invoice_not_found`` when ``document_id`` does not belong to
    this company. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    document = await faktura_service.copy_as_draft(
        db,
        company=context.company,
        document_pk=document_id,
        today=_call_oslo_today(),
    )
    setup_required = await _peppol_setup_required(db, context.company)
    violations = await faktura_service.check_with_books(
        db,
        company=context.company,
        document=document,
        today=_call_oslo_today(),
        peppol_setup_required=setup_required,
    )
    return _faktura_response(
        document,
        peppol_setup_required=setup_required,
        violations_override=violations,
    )


@router.get("/companies/{company_id}/faktura/{document_id}/kontroll", openapi_extra=KEY_READ)
async def check_faktura(
    document_id: int, context: CurrentCompany, db: DbSession
) -> list[ViolationResponse]:
    """What still stands between this draft and a lawful invoice.

    Safe to call as often as the form likes: it reads, it does not write, and it
    runs exactly the checks issuing will run.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    document = await faktura_service.get_document(
        db, company=context.company, document_pk=document_id
    )
    attachments = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document.id
    )
    setup_required = await _peppol_setup_required(db, context.company)
    findings = await faktura_service.check_with_books(
        db,
        company=context.company,
        document=document,
        today=_call_oslo_today(),
        peppol_setup_required=setup_required,
        attachments=attachments,
    )
    return [_violation_response(v) for v in findings]


@router.get(
    "/companies/{company_id}/faktura/{document_id}/ehf",
    openapi_extra=KEY_READ | FAKTURA_INTEGRATION,
)
async def download_ehf(document_id: int, context: CurrentCompany, db: DbSession) -> Response:
    """The e-invoice, exactly as it was frozen at issue.

    Served from the stored column rather than regenerated. From 2027 this XML is
    the sales document for a business customer, and a document rebuilt on every
    request is one that can quietly differ from what was sent.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    require_non_test_company(context.company, feature="EHF-nedlasting")
    document = await faktura_service.get_document(
        db, company=context.company, document_pk=document_id, include_ehf=True
    )
    if document.ehf_xml is None:
        if document.is_issued and document.seller_is_private:
            require_company_orgnr(context.company, feature="EHF-fil (elektronisk faktura)")
            raise EhfNotAvailableError(
                "fakturaen ble utstedt uten organisasjonsnummer og har derfor ingen elektronisk "
                "faktura (EHF)"
            )
        raise EhfNotAvailableError(
            "fakturaen er ikke utstedt ennå, så det finnes ingen elektronisk faktura"
        )
    kind = "kreditnota" if document.is_credit_note else "faktura"
    return file_response(
        document.ehf_xml,
        media_type="application/xml",
        filename=f"{kind}-{document.document_number}.xml",
        disposition="attachment",
        fallback=f"{kind}.xml",
    )


@router.get(
    "/companies/{company_id}/faktura/{document_id}/pdf",
    openapi_extra=KEY_READ | FAKTURA_INTEGRATION,
)
async def download_pdf(
    document_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    inline: Annotated[bool, Query()] = False,
) -> Response:
    """The readable copy.

    Rendered on demand rather than served from the archive: for an issued
    document the inputs are frozen, and for a draft this is the preview that
    lets someone see the invoice before committing to it. Embeds the company's
    uploaded logo when one is configured. Pass ``?inline=1`` to render inline
    in a browser preview frame instead of triggering a file download.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    document = await faktura_service.get_document(
        db, company=context.company, document_pk=document_id
    )
    extras = await portal_service.list_extra_attachments(
        db, company=context.company, document_pk=document.id
    )
    await release_db_before_io(db)
    logo = await logo_service.load_logo(storage, company=context.company)
    return file_response(
        faktura_pdf.render(
            document,
            logo=logo,
            attachment_names=[item.filename for item in extras],
            is_test=bool(getattr(context.company, "is_test", False)),
        ),
        media_type="application/pdf",
        filename=faktura_pdf.filename_for(document),
        disposition="inline" if inline else "attachment",
        fallback="faktura.pdf",
    )


@router.get(
    "/companies/{company_id}/faktura/{document_id}/pdf-med-vedlegg",
    openapi_extra=KEY_READ,
)
async def download_merged_pdf(
    document_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    inline: Annotated[bool, Query()] = False,
) -> Response:
    """Download the invoice PDF merged on demand with its visual extra attachments (vedlegg).

    Combines the readable invoice or credit note copy (faktura / kreditnota,
    identical to ``GET …/faktura/{document_id}/pdf``) with every visual
    supplementary attachment uploaded via
    ``POST …/utsendelse/faktura/{document_id}/vedlegg``, ordered
    deterministically by upload time and attachment id:

    - ``application/pdf`` attachments have their pages appended directly.
    - ``image/jpeg``, ``image/png``, and ``image/webp`` attachments are
      EXIF-oriented, flattened onto a clean white background, and fitted
      within A4 margins as one PDF page each.
    - Non-visual formats (``text/csv``, ``.xlsx``, ``.ods``), encrypted or
      corrupt PDFs, unreadable images, and files exceeding page/pixel safety
      limits are skipped gracefully without failing the download.

    Built strictly on demand in memory: the immutable invoice PDF archived in
    the bilag archive at issue (bokføringsloven § 13) is never modified. Works
    for both drafts (carrying the ``UTKAST`` / ``DRAFT`` watermark) and issued
    documents. Pass ``?inline=1`` to render inline in a browser preview frame.

    Response headers include non-PII counters ``X-Merged-Attachments-Count``
    and ``X-Skipped-Attachments-Count``. Refusals: 404 ``invoice_not_found``
    when ``document_id`` does not belong to this company; 403 when the caller
    lacks ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    document = await faktura_service.get_document(
        db, company=context.company, document_pk=document_id
    )
    result = await merged_pdf_service.build_merged_invoice_pdf(
        db,
        storage,
        company=context.company,
        document=document,
    )
    return file_response(
        result.pdf_bytes,
        media_type="application/pdf",
        filename=merged_pdf_service.merged_filename_for(document),
        disposition="inline" if inline else "attachment",
        fallback="faktura-med-vedlegg.pdf",
        extra_headers={
            "X-Merged-Attachments-Count": str(result.included_count),
            "X-Skipped-Attachments-Count": str(len(result.skipped_filenames)),
        },
    )
