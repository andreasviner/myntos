"""Incoming Peppol / EHF inbox, download, booking, dismiss, and reopen routes."""

from __future__ import annotations

import re
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    can_see_mottak_mail,
    key_post,
    key_write,
)
from myntos.api.files import file_response
from myntos.api.v1 import mottak_helpers
from myntos.api.v1.peppol_helpers import (
    _MAX_PG_INT32,
    PgIdPath,
    capture_post_io_actor,
    lock_company_for_peppol_write,
)
from myntos.api.v1.peppol_helpers import (
    incoming_detail as _incoming_detail,
)
from myntos.api.v1.peppol_helpers import (
    incoming_summary as _incoming_summary,
)
from myntos.api.v1.peppol_schemas import (
    BookIncomingRequest,
    IncomingInvoiceDetailResponse,
    IncomingInvoiceSummaryResponse,
)
from myntos.auth import approvals
from myntos.core.clock import oslo_today
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import NotForAgentKeysError
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.models import Company
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.peppol import incoming_pdf, ubl_reader
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.errors import IncomingInvoiceNotFoundError
from myntos.domain.peppol.models import IncomingDocumentType, IncomingStatus

router = APIRouter(tags=["e-faktura"])

_SAFE_XML_FILENAME = re.compile(r"[^A-Za-z0-9æøåÆØÅ._-]+")


@router.get("/companies/{company_id}/peppol/innkommende", openapi_extra=KEY_READ)
async def list_incoming_ehf(
    context: CurrentCompany,
    db: DbSession,
    status_filter: Annotated[IncomingStatus | None, Query(alias="status")] = None,
    sok: Annotated[str | None, Query(max_length=200)] = None,
    fra: Annotated[date | None, Query()] = None,
    til: Annotated[date | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[IncomingInvoiceSummaryResponse]:
    """List EHF supplier invoices and credit notes received over Peppol for this company.

    Ordered newest first. Pass ``status=ny`` for unbooked invoices waiting in
    the inbox, ``status=bokfort`` for booked ones, or ``status=avvist`` for
    dismissed ones. Optionally filter by case-insensitive substring ``sok``
    (supplier name, orgnr, invoice number, KID/payment reference, or note) and
    date range ``fra``..``til`` (inclusive, ``YYYY-MM-DD``, matched on
    ``issue_date`` or ``received_at``). Each row includes ``suggested_tax_code``
    (read from the EHF's VAT breakdown) and ``suggested_party_id`` (matching an
    existing supplier by orgnr). Amounts are decimal strings, never floats.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await peppol_service.list_incoming(
        db,
        company=context.company,
        status=status_filter,
        sok=sok,
        fra=fra,
        til=til,
        limit=limit,
        offset=offset,
    )
    suppliers = await peppol_service.match_supplier_parties(
        db,
        company=context.company,
        orgnrs=[doc.seller_orgnr for doc in items if doc.seller_orgnr],
    )
    ap_links = await leverandor_service.supplier_invoice_ids_by_voucher(
        db,
        company=context.company,
        voucher_pks=[doc.voucher_id for doc in items if doc.voucher_id is not None],
    )
    today = oslo_today()
    has_orgnr = context.company.orgnr is not None
    return [
        _incoming_summary(
            doc,
            vat_registered=vatstatus.registered_on(context.company, doc.issue_date or today),
            has_orgnr=has_orgnr,
            supplier_by_orgnr=suppliers,
            supplier_invoice_by_voucher=ap_links,
        )
        for doc in items
    ]


@router.get("/companies/{company_id}/peppol/innkommende/{incoming_id}", openapi_extra=KEY_READ)
async def get_incoming_ehf(
    incoming_id: PgIdPath, context: CurrentCompany, db: DbSession
) -> IncomingInvoiceDetailResponse:
    """Read one received EHF invoice or credit note in full, with lines and VAT breakdown.

    Includes the supplier's orgnr, bank account, KID (``payment_reference``),
    every line item, each VAT subtotal, prepaid/payable amounts when present,
    and ``ehf_sha256`` (the digest of the frozen received XML). 404
    ``incoming_invoice_not_found`` if the id does not belong to this company.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    doc = await peppol_service.get_incoming(db, company=context.company, incoming_id=incoming_id)
    suppliers = await peppol_service.match_supplier_parties(
        db,
        company=context.company,
        orgnrs=[doc.seller_orgnr] if doc.seller_orgnr else [],
    )
    ap_links = await leverandor_service.supplier_invoice_ids_by_voucher(
        db,
        company=context.company,
        voucher_pks=[doc.voucher_id] if doc.voucher_id is not None else [],
    )
    return _incoming_detail(
        doc,
        vat_registered=vatstatus.registered_on(context.company, doc.issue_date or oslo_today()),
        has_orgnr=context.company.orgnr is not None,
        supplier_by_orgnr=suppliers,
        supplier_invoice_by_voucher=ap_links,
    )


@router.get("/companies/{company_id}/peppol/innkommende/{incoming_id}/ehf", openapi_extra=KEY_READ)
async def download_incoming_ehf_xml(
    incoming_id: PgIdPath, context: CurrentCompany, db: DbSession
) -> Response:
    """Download the original received EHF UBL XML file exactly as it arrived over Peppol."""
    require_permission(context.membership.role, Permission.LEDGER_READ)
    doc = await peppol_service.get_incoming(db, company=context.company, incoming_id=incoming_id)
    kind = (
        "ehf-kreditnota" if doc.document_type is IncomingDocumentType.KREDITNOTA else "ehf-faktura"
    )
    stem = _SAFE_XML_FILENAME.sub("-", doc.invoice_number.strip()).strip("-")[:60] or str(doc.id)
    return file_response(
        doc.ehf_xml.encode("utf-8"),
        media_type="application/xml; charset=utf-8",
        filename=f"{kind}-{stem}.xml",
        disposition="attachment",
        fallback=f"{kind}-{doc.id}.xml",
    )


@router.get("/companies/{company_id}/peppol/innkommende/{incoming_id}/pdf", openapi_extra=KEY_READ)
async def download_incoming_ehf_pdf(
    incoming_id: PgIdPath, context: CurrentCompany, db: DbSession
) -> Response:
    """Download a readable PDF of a received EHF invoice or credit note.

    Returns the supplier's own embedded PDF when the EHF carried one
    (``has_embedded_pdf: true``), or a clean A4 summary rendered by Myntos
    directly from the frozen UBL XML.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    doc = await peppol_service.get_incoming(db, company=context.company, incoming_id=incoming_id)
    pdf_bytes, filename = incoming_pdf.pdf_for(doc)
    return file_response(
        pdf_bytes,
        media_type="application/pdf",
        filename=filename,
        disposition="attachment",
        fallback=f"ehf-{doc.id}.pdf",
    )


@router.get(
    "/companies/{company_id}/peppol/innkommende/{incoming_id}/vedlegg/{index}",
    openapi_extra=KEY_READ,
)
async def download_incoming_ehf_attachment(
    incoming_id: PgIdPath, index: int, context: CurrentCompany, db: DbSession
) -> Response:
    """Download one embedded attachment (PDF, image, CSV, XLSX or ODS) from a received EHF.

    ``index`` is the zero-based position reported in ``attachments`` on
    ``GET …/peppol/innkommende/{incoming_id}``. Bytes are decoded and validated
    against magic headers/container rules directly from the frozen UBL XML.
    Returns 404 ``incoming_invoice_not_found`` when the incoming EHF does not
    belong to this company or ``index`` is out of range.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    doc = await peppol_service.get_incoming(db, company=context.company, incoming_id=incoming_id)
    attachments = ubl_reader.extract_embedded_attachments(doc.ehf_xml)
    if index < 0 or index >= len(attachments):
        raise IncomingInvoiceNotFoundError("finner ikke vedlegget på denne e-fakturaen")
    att = attachments[index]
    return file_response(
        att.content,
        media_type=att.mime_type,
        filename=att.filename,
        disposition="attachment",
        fallback=f"ehf-{doc.id}-vedlegg-{index}",
    )


@router.post(
    "/companies/{company_id}/peppol/innkommende/{incoming_id}/bokfor",
    status_code=status.HTTP_201_CREATED,
    response_model=IncomingInvoiceDetailResponse,
    openapi_extra=key_post("bokføre en innkommende e-faktura"),
)
async def book_incoming_ehf(
    incoming_id: PgIdPath,
    payload: BookIncomingRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> IncomingInvoiceDetailResponse:
    """Book a received EHF invoice or credit note into the ledger as a posted voucher.

    Posts an immutable double-entry voucher: either already paid against
    1920/1900 (default, same rules as ``POST …/cashflow``), or when
    ``as_supplier_invoice=true`` as an unpaid supplier invoice (or credit note)
    onto 2400 Leverandørgjeld in journal ``KJOP`` with due date, KID and
    supplier bank account pre-filled from the EHF. Supply either ``type_code``
    (a cash-flow category from ``GET …/cashflow/types``) or ``account_number``
    alone to book directly against any active, non-locked cost or balance
    account in the company's kontoplan (for example ``"6600"`` or ``"1700"``).
    Automatically files the readable PDF (the supplier's embedded PDF or
    Myntos's rendered summary) into the append-only bilag archive attached to
    that voucher, and marks the incoming EHF ``bokfort`` with its
    ``voucher_id`` (and ``supplier_invoice_id`` when booked onto 2400).

    Irreversible once posted (needs ``post`` scope for keys; may answer 202
    ``approval_pending``). For NOK invoices, ``gross_amount`` may be omitted to
    use the invoice's own total; for foreign-currency invoices, supply the NOK
    amount paid. Refuses 409 ``incoming_invoice_already_booked``, 409
    ``incoming_invoice_dismissed``, 409 ``duplicate_supplier_invoice``, 404
    ``account_not_found``, 409 ``inactive_account``, 422
    ``invalid_account_number``, 422 ``incoming_invoice_invalid``, or any
    ledger/VAT refusal from booking (e.g. ``closed_financial_year``,
    ``tax_code_not_allowed``).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if context.agent_key is not None and payload.supplier_bank_account is not None:
        raise NotForAgentKeysError(
            "en API-nøkkel kan ikke overstyre leverandørens bankkontonummer fra EHF-fakturaen "
            "(regel 5). Utelat supplier_bank_account for å bruke kontonummeret i EHF-filen."
        )
    if payload.extra_mail_ids and not can_see_mottak_mail(request, context):
        raise NotForAgentKeysError(
            "nøkkelen har ikke tilgang til å koble e-post fra Innboks til innkommende EHF"
        )
    from myntos.domain.timer import project_dimension

    _, resolved_dims = await project_dimension.resolve_project_dimension_ids(
        db,
        company=context.company,
        project_id=payload.project_id,
        dimension_value_ids=payload.dimension_value_ids,
    )
    resolved_lines = await mottak_helpers.build_composite_parts(
        db, company=context.company, lines=payload.lines
    )
    actor = capture_post_io_actor(context)
    replay = request.scope.get(approvals.REPLAY_SCOPE)
    is_mottak_mail_replay = isinstance(replay, approvals.Replay) and replay.is_mottak_mail
    need_mail_read = bool(payload.extra_mail_ids) and not is_mottak_mail_replay
    booked_company: Company = context.company

    async def _post_io_verify() -> Company:
        nonlocal booked_company
        fresh_company, _, _ = await lock_company_for_peppol_write(
            db,
            actor=actor,
            required_permission=Permission.LEDGER_WRITE,
            feature="Bokføring av innkommende e-faktura",
            require_non_test=False,
            require_mottak_mail_read=need_mail_read,
        )
        booked_company = fresh_company
        return fresh_company

    doc, _ = await peppol_service.book_incoming(
        db,
        storage,
        company=context.company,
        incoming_id=incoming_id,
        type_code=payload.type_code,
        occurred_on=payload.occurred_on,
        gross_amount=payload.gross_amount,
        description=payload.description,
        tax_code=payload.tax_code,
        payment_method=payload.payment_method,
        party_id=payload.party_id,
        create_supplier=payload.create_supplier,
        account_number=payload.account_number,
        dimension_value_ids=resolved_dims,
        as_supplier_invoice=payload.as_supplier_invoice,
        due_date=payload.due_date,
        payment_reference=payload.payment_reference,
        supplier_bank_account=payload.supplier_bank_account,
        exchange_rate=payload.exchange_rate,
        exchange_rate_date=payload.exchange_rate_date,
        lines=resolved_lines,
        vat_amount=payload.vat_amount,
        allow_duplicate=payload.allow_duplicate,
        extra_mail_ids=payload.extra_mail_ids,
        created_by_user_id=user.id,
        created_via_agent_key_id=(context.agent_key.id if context.agent_key is not None else None),
        post_io_verify=_post_io_verify,
    )
    suppliers = await peppol_service.match_supplier_parties(
        db,
        company=booked_company,
        orgnrs=[doc.seller_orgnr] if doc.seller_orgnr else [],
    )
    ap_links = await leverandor_service.supplier_invoice_ids_by_voucher(
        db,
        company=booked_company,
        voucher_pks=[doc.voucher_id] if doc.voucher_id is not None else [],
    )
    return _incoming_detail(
        doc,
        vat_registered=vatstatus.registered_on(booked_company, doc.issue_date or oslo_today()),
        has_orgnr=booked_company.orgnr is not None,
        supplier_by_orgnr=suppliers,
        supplier_invoice_by_voucher=ap_links,
    )


@router.post(
    "/companies/{company_id}/peppol/innkommende/{incoming_id}/avvis",
    openapi_extra=key_write("avvise en innkommende e-faktura"),
)
async def dismiss_incoming_ehf(
    incoming_id: PgIdPath, context: CurrentCompany, db: DbSession
) -> IncomingInvoiceDetailResponse:
    """Dismiss an unbooked incoming EHF (for example already booked manually or sent in error).

    Moves the document out of the active ``ny`` inbox to ``avvist``. Nothing is
    deleted (bokføringsloven § 13 keeps received documentation), and a dismissed
    EHF can be returned to ``ny`` with ``POST …/gjenapne``. Refuses 409
    ``incoming_invoice_already_booked`` when already booked.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    doc = await peppol_service.dismiss_incoming(
        db, company=context.company, incoming_id=incoming_id
    )
    suppliers = await peppol_service.match_supplier_parties(
        db,
        company=context.company,
        orgnrs=[doc.seller_orgnr] if doc.seller_orgnr else [],
    )
    return _incoming_detail(
        doc,
        vat_registered=vatstatus.registered_on(context.company, doc.issue_date or oslo_today()),
        has_orgnr=context.company.orgnr is not None,
        supplier_by_orgnr=suppliers,
    )


@router.post(
    "/companies/{company_id}/peppol/innkommende/{incoming_id}/gjenapne",
    openapi_extra=key_write("åpne en avvist e-faktura på nytt"),
)
async def reopen_incoming_ehf(
    incoming_id: PgIdPath, context: CurrentCompany, db: DbSession
) -> IncomingInvoiceDetailResponse:
    """Move a dismissed incoming EHF back to ``ny`` so it can be booked.

    Refuses 409 ``incoming_invoice_already_booked`` when the document is
    already booked.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    doc = await peppol_service.reopen_incoming(db, company=context.company, incoming_id=incoming_id)
    suppliers = await peppol_service.match_supplier_parties(
        db,
        company=context.company,
        orgnrs=[doc.seller_orgnr] if doc.seller_orgnr else [],
    )
    return _incoming_detail(
        doc,
        vat_registered=vatstatus.registered_on(context.company, doc.issue_date or oslo_today()),
        has_orgnr=context.company.orgnr is not None,
        supplier_by_orgnr=suppliers,
    )
