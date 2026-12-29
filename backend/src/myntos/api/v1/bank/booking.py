"""Direct booking, attachment upload, EHF/mail booking, and settlement from bank lines."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, Request, UploadFile, status

from myntos.api.deps import (
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    can_see_psd2,
    key_post,
)
from myntos.api.files import read_upload_capped
from myntos.api.v1.bank.helpers import _line_response, _parse_dimension_ids_form
from myntos.api.v1.bank.schemas import (
    BookIncomingEhfFromLineRequest,
    BookIncomingMailFromLineRequest,
    CompositeFromLineItemRequest,
    CreateCompositeFromLineRequest,
    CreateFromLineRequest,
    LineResponse,
    MultiMatchInvoicesRequest,
)
from myntos.db.session import release_db_before_io
from myntos.domain.bank import multi_match as bank_multi_match
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.multi_match import (
    CustomerInvoiceAllocation,
    SupplierInvoiceAllocation,
)
from myntos.domain.bilag.errors import UnsupportedDocumentError
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import InvalidAccountNumberError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.service import CompositePart
from myntos.domain.mottak import service as mottak_service
from myntos.domain.timer import project_dimension

router = APIRouter(tags=["bank"])


async def _composite_line_parts(
    db: DbSession,
    *,
    company: Company,
    items: list[CompositeFromLineItemRequest] | None,
    default_project_id: int | None = None,
) -> list[tuple[CompositePart, CashFlowDirection | None]] | None:
    if not items:
        return None
    result: list[tuple[CompositePart, CashFlowDirection | None]] = []
    for item in items:
        eff_project = item.project_id if item.project_id is not None else default_project_id
        _, dim_ids = await project_dimension.resolve_project_dimension_ids(
            db,
            company=company,
            project_id=eff_project,
            dimension_value_ids=item.dimension_value_ids,
        )
        result.append(
            (
                CompositePart(
                    type_code=(item.type_code or "").strip(),
                    gross_amount=item.gross_amount,
                    tax_code=item.tax_code,
                    account_number=item.account_number,
                    description=item.description,
                    dimension_value_ids=tuple(dim_ids),
                    party_pk=item.party_id,
                ),
                item.direction,
            )
        )
    return result


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/bilag",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("føre et bilag for en banklinje"),
)
async def create_from_line(
    line_id: int,
    payload: CreateFromLineRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> LineResponse:
    """Post a new payment voucher (bilag) directly from an unmatched bank line and reconcile them.

    Books the exact bank line date, direction, and amount using the chosen
    cashflow ``type_code`` (from ``GET …/cashflow/types``), optional ``tax_code``,
    ``party_id``, ``account_number``, and ``dimension_value_ids``, and marks the
    bank line matched. Irreversible (``post`` scope). Refusals: 404
    ``bank_line_not_found``; 409 ``bank_line_already_matched``,
    ``period_locked``, or ``closed_financial_year``; 422
    ``unknown_cash_flow_type``, ``unknown_tax_code``, or ``bank_match_mismatch``.
    Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    _, dimension_value_ids = await project_dimension.resolve_project_dimension_ids(
        db,
        company=context.company,
        project_id=payload.project_id,
        dimension_value_ids=payload.dimension_value_ids,
    )
    line, _ = await bank_service.create_entry_from_line(
        db,
        company=context.company,
        line_pk=line_id,
        type_code=payload.type_code,
        description=payload.description,
        tax_code=payload.tax_code,
        party_pk=payload.party_id,
        account_number=payload.account_number,
        dimension_value_ids=dimension_value_ids,
        # From the session, never the payload, for the reason record_entry gives.
        created_by_user_id=user.id,
    )
    return _line_response(line)


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/bilag-med-vedlegg",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("føre et bilag med vedlegg for en banklinje"),
)
async def create_from_line_with_attachments(
    line_id: int,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
    storage: Storage,
    description: Annotated[str, Form(min_length=1, max_length=255)],
    files: Annotated[list[UploadFile], File()],
    type_code: Annotated[str | None, Form(max_length=64)] = None,
    tax_code: Annotated[str | None, Form(max_length=32)] = None,
    party_id: Annotated[int | None, Form()] = None,
    account_number: Annotated[str | None, Form(max_length=32)] = None,
    project_id: Annotated[int | None, Form()] = None,
    dimension_value_ids: Annotated[str | None, Form()] = None,
) -> LineResponse:
    """Post a new voucher from a bank line, archive 1-10 receipt files, and reconcile atomically.

    Accepts ``multipart/form-data`` so a user or agent can attach receipts or
    PDFs (PDF, PNG, JPEG, WebP, GIF, HEIC; max 25 MB each, up to 10 files) and
    post + reconcile the bank line in one single transaction. Every file is
    validated by magic bytes before anything is posted, so an invalid file never
    leaves an undocumented voucher behind.

    Uses the bank line's exact ``booking_date``, ``amount``, and ``direction``.
    Pass ``dimension_value_ids`` as a JSON array (``"[1, 2]"``) or
    comma-separated integers when tagging departments or projects. Irreversible
    (``post`` scope; may answer 202 ``approval_pending``).

    Refusals: 404 ``bank_line_not_found``, ``party_not_found``,
    ``dimension_not_found``; 409 ``bank_line_already_matched``,
    ``period_locked``, ``closed_financial_year``, ``inactive_account``; 413
    ``document_too_large``; 415 ``unsupported_document``; 422
    ``bank_match_mismatch``, ``unknown_cash_flow_type``, ``unknown_tax_code``,
    ``tax_code_not_allowed``, ``invalid_dimension``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if len(files) > mottak_service.MAX_DIRECT_UPLOAD_FILES:
        raise UnsupportedDocumentError(
            f"du kan legge ved høyst {mottak_service.MAX_DIRECT_UPLOAD_FILES} filer samtidig"
        )
    dim_ids = _parse_dimension_ids_form(dimension_value_ids)
    await release_db_before_io(db)
    uploads: list[tuple[str | None, bytes]] = []
    for upload in files:
        raw = await read_upload_capped(upload, max_bytes=MAX_ATTACHMENT_BYTES)
        uploads.append((upload.filename, raw))
    cleaned_type = (type_code or "").strip() or None
    cleaned_tax = (tax_code or "").strip() or None
    cleaned_account = (account_number or "").strip() or None
    if cleaned_type is None and cleaned_account is None:
        raise InvalidAccountNumberError(
            "oppgi enten kategori (type_code) eller kontonummer (account_number)"
        )
    _, merged_dim_ids = await project_dimension.resolve_project_dimension_ids(
        db,
        company=context.company,
        project_id=project_id,
        dimension_value_ids=dim_ids,
    )
    line, _ = await bank_service.create_entry_from_line_with_attachments(
        db,
        storage,
        company=context.company,
        line_pk=line_id,
        type_code=cleaned_type,
        description=description.strip(),
        tax_code=cleaned_tax,
        party_pk=party_id,
        files=uploads,
        account_number=cleaned_account,
        dimension_value_ids=merged_dim_ids,
        created_by_user_id=user.id,
    )
    return _line_response(line)


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/ehf/{incoming_id}",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre mottatt EHF fra en banklinje"),
)
async def book_incoming_ehf_from_line(
    line_id: int,
    incoming_id: int,
    payload: BookIncomingEhfFromLineRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
    storage: Storage,
) -> LineResponse:
    """Book an unhandled incoming EHF directly from a bank line, archive its PDF, and reconcile.

    Locks both the bank line and the ``PeppolIncomingDocument`` (``status=ny``)
    ``FOR UPDATE`` inside this company, posts one immutable cash-flow voucher
    dated on ``line.booking_date`` for the exact bank ``amount`` and
    ``direction`` (respecting ``faktura`` -> ``ut`` and ``kreditnota`` ->
    ``inn``), matches or creates the supplier party when ``create_supplier`` is
    true, archives the EHF PDF (and any embedded attachments) in the append-only
    bilag archive, marks the EHF ``bokfort``, and links the bank line as
    ``opprettet`` in one atomic transaction.

    Irreversible (``post`` scope; may answer 202 ``approval_pending``, showing
    both the bank line and the EHF in ``target``). Refusals: 404
    ``bank_line_not_found`` or ``incoming_invoice_not_found``; 409
    ``bank_line_already_matched``, ``incoming_invoice_already_booked``,
    ``incoming_invoice_dismissed``, ``period_locked``, or
    ``closed_financial_year``; 422 ``bank_match_mismatch``,
    ``unknown_cash_flow_type``, ``unknown_tax_code``, or
    ``tax_code_not_allowed``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    _, dimension_value_ids = await project_dimension.resolve_project_dimension_ids(
        db,
        company=context.company,
        project_id=payload.project_id,
        dimension_value_ids=payload.dimension_value_ids,
    )
    composite_parts = await _composite_line_parts(
        db,
        company=context.company,
        items=payload.lines,
        default_project_id=payload.project_id,
    )
    line, _, _ = await bank_service.book_incoming_ehf_from_line(
        db,
        storage,
        company=context.company,
        line_pk=line_id,
        incoming_id=incoming_id,
        type_code=payload.type_code,
        description=payload.description,
        tax_code=payload.tax_code,
        party_pk=payload.party_id,
        create_supplier=payload.create_supplier,
        account_number=payload.account_number,
        dimension_value_ids=dimension_value_ids,
        lines=composite_parts,
        vat_amount=payload.vat_amount,
        created_by_user_id=user.id,
        created_via_agent_key_id=context.agent_key.id if context.agent_key is not None else None,
    )
    return _line_response(line)


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/mottak/{mail_id}",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre mottatt bilag fra en banklinje", mottak_mail=True),
)
async def book_incoming_mail_from_line(
    line_id: int,
    mail_id: int,
    payload: BookIncomingMailFromLineRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
    storage: Storage,
) -> LineResponse:
    """Book an unhandled Mottatt e-mail or uploaded document from a bank line and reconcile.

    Locks both the bank line and the ``IncomingMailDocument`` (``status=ny``)
    ``FOR UPDATE`` inside this company, posts one immutable cash-flow voucher
    dated on ``line.booking_date`` for the exact bank ``amount`` and
    ``direction``, copies the original PDF/image into the append-only bilag
    archive on that voucher, marks the Mottatt row ``bokfort``, and links the
    bank line as ``opprettet`` in one atomic transaction.

    Irreversible (``post`` scope; may answer 202 ``approval_pending``, showing
    both the bank line and the Mottatt item in ``target``). Refusals: 404
    ``bank_line_not_found`` or ``mail_document_not_found``; 409
    ``bank_line_already_matched``, ``mail_document_already_booked``,
    ``mail_document_dismissed``, ``period_locked``, or
    ``closed_financial_year``; 422 ``bank_match_mismatch``,
    ``unknown_cash_flow_type``, ``unknown_tax_code``, or
    ``tax_code_not_allowed``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    _, dimension_value_ids = await project_dimension.resolve_project_dimension_ids(
        db,
        company=context.company,
        project_id=payload.project_id,
        dimension_value_ids=payload.dimension_value_ids,
    )
    composite_parts = await _composite_line_parts(
        db,
        company=context.company,
        items=payload.lines,
        default_project_id=payload.project_id,
    )
    line, _, _ = await bank_service.book_incoming_mail_from_line(
        db,
        storage,
        company=context.company,
        line_pk=line_id,
        mail_id=mail_id,
        type_code=payload.type_code,
        description=payload.description,
        tax_code=payload.tax_code,
        party_pk=payload.party_id,
        account_number=payload.account_number,
        dimension_value_ids=dimension_value_ids,
        lines=composite_parts,
        vat_amount=payload.vat_amount,
        created_by_user_id=user.id,
        created_via_agent_key_id=context.agent_key.id if context.agent_key is not None else None,
    )
    return _line_response(line)


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/faktura/{document_id}",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("føre en banklinje som innbetaling på en faktura"),
)
async def settle_invoice_from_line(
    line_id: int,
    document_id: int,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> LineResponse:
    """Register an incoming bank line as the customer's payment of an invoice.

    The same posting as ``POST
    /api/v1/companies/{company_id}/faktura/{document_id}/innbetalinger``
    (bank 1920 debited, kundefordringer 1500 credited with the invoice's
    customer, the 1500 line naming the invoice), with the date and the amount
    taken from the bank line rather than typed, and the line then linked to the
    voucher as ``opprettet``. No body.

    When an incoming line carries the KID of an issued invoice, ``GET
    …/bank/linjer`` says which in ``invoice``, with what is still
    ``outstanding``; that is the usual pair to send here. A customer who left
    the KID out still paid, so any incoming line may pay any open invoice of
    this company. Both ids are in the path so a person approving a key's
    request sees the bank line and the invoice described from the books.

    Refuses a line already reconciled (409 ``bank_line_already_matched``), an
    outgoing line (422 ``bank_match_mismatch``), an invoice that is a draft, a
    kreditnota or credited (409 ``not_payable``), a line for more than is still
    owed (422 ``payment_exceeds_outstanding``: book the excess some other way,
    or pay the invoices it covers by hand), a closed financial year (409
    ``closed_financial_year``), and ids that are not this company's (404
    ``bank_line_not_found``, ``invoice_not_found``). Needs the role Medlem or
    above.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line, _, _ = await bank_service.settle_invoice_from_line(
        db,
        company=context.company,
        line_pk=line_id,
        document_pk=document_id,
        # From the session, never the payload, for the reason record_entry gives.
        created_by_user_id=user.id,
    )
    # The hint as the list would show it now, so the page that pressed the
    # button sees the invoice paid without fetching the list again.
    invoices = await bank_service.invoices_by_kid(
        db, company=context.company, kids=[line.kid] if line.kid else []
    )
    return _line_response(line, invoices=invoices)


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/leverandorfaktura/{supplier_invoice_id}",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("føre en banklinje som betaling av en leverandørfaktura"),
)
async def settle_supplier_invoice_from_line(
    line_id: int,
    supplier_invoice_id: int,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> LineResponse:
    """Register an outgoing bank line as payment of an open supplier invoice.

    Posts the same double entry as
    ``POST /api/v1/companies/{company_id}/leverandorfakturaer/{supplier_invoice_id}/betalinger``
    (debit 2400 with supplier party and ``settles_supplier_invoice_pk``, credit
    1920 Bank; reversed for an incoming refund of a supplier credit note),
    using the bank line's booking date and amount, and links the line to the
    posted payment voucher as ``opprettet``. No body.

    Unmatched outgoing lines in ``GET …/bank/linjer`` include ranked matches in
    ``supplier_invoice_suggestions`` (by KID, amount, invoice number and
    supplier name). Any open supplier invoice of this company may be settled
    from an outgoing line even when KID is missing.

    Refuses a line already reconciled (409 ``bank_line_already_matched``),
    wrong direction (422 ``bank_match_mismatch``), a reversed or already paid
    supplier invoice (409 ``supplier_invoice_not_payable``), overpayment (422
    ``payment_exceeds_outstanding``), a closed financial year (409
    ``closed_financial_year``), and ids outside this company (404
    ``bank_line_not_found``, ``supplier_invoice_not_found``). Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line, _, _ = await bank_service.settle_supplier_invoice_from_line(
        db,
        company=context.company,
        line_pk=line_id,
        supplier_invoice_pk=supplier_invoice_id,
        created_by_user_id=user.id,
    )
    show_psd2 = can_see_psd2(request, context)
    psd2_instructions = (
        await bank_service.psd2_instructions_for_lines(db, company=context.company, lines=[line])
        if show_psd2
        else None
    )
    connected_accounts = (
        await bank_service.connected_accounts_by_bank_account(
            db, company=context.company, active_only=True
        )
        if show_psd2
        else None
    )
    return _line_response(
        line,
        psd2_instructions=psd2_instructions,
        connected_accounts=connected_accounts,
    )


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/flere-fakturaer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre en banklinje mot flere fakturaer"),
)
async def settle_multiple_invoices_from_line(
    line_id: int,
    payload: MultiMatchInvoicesRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> LineResponse:
    """Match one bank statement line across multiple open customer or supplier invoices.

    Posts **one balanced multi-line voucher** dated on ``line.booking_date`` in
    journal ``KONTANT`` and reconciles the bank line atomically as
    ``opprettet``:

    - For an incoming bank line (``inn``): send ``allocations`` with
      ``[{document_id, amount}]``. Posts debit ``1920`` Bank for the full bank
      line amount and one credit line on ``1500`` Kundefordringer per invoice
      carrying that invoice's ``party_id`` and ``settles_document_pk``.
    - For an outgoing bank line (``ut``): send ``supplier_allocations`` with
      ``[{supplier_invoice_id, amount}]``. Posts one debit line on ``2400``
      Leverandørgjeld per supplier bill carrying that supplier's ``party_id``
      and ``settles_supplier_invoice_pk``, and credit ``1920`` Bank for the full
      bank line amount (reversed for incoming supplier credit-note refunds).

    The sum of all allocated amounts (decimal strings, whole øre) must normally
    equal the bank line's amount to the exact øre, and each allocation must be
    positive and no greater than what remains open on that invoice. When a
    customer overpays (bank line exceeds the allocated customer invoice total),
    pass ``allow_overpayment=true`` (and optionally
    ``overpayment_account_number``, defaulting safely to ``2900`` Forskudd fra
    kunder, auto-seeded if absent, or another active non-locked account such as
    ``7740`` Øreavrunding or ``3900`` Annen driftsinntekt) to credit the exact
    remainder onto that account in the same balanced voucher.

    Refuses empty or mixed allocations, duplicate invoice ids, wrong direction,
    or sum mismatch (422 ``bank_match_mismatch``), locked/bank/subledger
    overpayment accounts (422 ``invalid_account_number``), unknown or inactive
    overpayment accounts (404 ``account_not_found``, 409 ``inactive_account``),
    already matched lines (409 ``bank_line_already_matched``),
    draft/credited/written-off/reversed or already paid invoices (409
    ``not_payable``, ``supplier_invoice_not_payable``), overpayment on any
    invoice (422 ``payment_exceeds_outstanding``), future booking date (422
    ``payment_in_future``), locked periods or closed years (409
    ``period_locked``, ``closed_financial_year``), and ids outside this company
    (404 ``bank_line_not_found``, ``invoice_not_found``,
    ``supplier_invoice_not_found``). Irreversible; reversing the posted voucher
    automatically reopens every settled invoice. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    line, _ = await bank_multi_match.settle_multiple_invoices_from_line(
        db,
        company=context.company,
        line_pk=line_id,
        customer_allocations=[
            CustomerInvoiceAllocation(document_id=a.document_id, amount=a.amount)
            for a in payload.allocations
        ],
        supplier_allocations=[
            SupplierInvoiceAllocation(supplier_invoice_id=a.supplier_invoice_id, amount=a.amount)
            for a in payload.supplier_allocations
        ],
        description=payload.description,
        allow_overpayment=payload.allow_overpayment,
        overpayment_account_number=payload.overpayment_account_number,
        created_by_user_id=user.id,
    )
    invoices = await bank_service.invoices_by_kid(
        db, company=context.company, kids=[line.kid] if line.kid else []
    )
    return _line_response(line, invoices=invoices)


@router.post(
    "/companies/{company_id}/bank/linjer/{line_id}/sammensatt",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre banklinje som sammensatt bilag"),
)
async def create_composite_from_line(
    line_id: int,
    payload: CreateCompositeFromLineRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> LineResponse:
    """Split a bank statement line straight into a composite entry (sammensatt bilag).

    Built for farm settlements (Tine, Fatland, Felleskjøpet: milk or slaughter
    income less levies, cooperative share and set-off feed) and payment-service
    payouts (Vipps, Stripe: gross sales less processing fee), where several
    trades with different accounts or VAT rates net to one bank line.

    Send at least two ``lines``, each with ``type_code``, positive
    ``gross_amount`` (decimal string), and optional ``direction``, ``tax_code``,
    ``account_number``, ``party_id``, ``dimension_value_ids``, and
    ``description``. The net signed cash effect of all lines (sum of ``inn``
    lines minus sum of ``ut`` lines) must equal the bank line's signed amount
    to the exact øre. Posts one immutable ``sammensatt`` voucher via
    ``record_composite`` dated on ``line.booking_date`` and reconciles the bank
    line as ``opprettet`` in one atomic transaction.

    Refuses already matched lines (409 ``bank_line_already_matched``), net sum
    or line direction mismatch (422 ``bank_match_mismatch``), unknown category
    or VAT code (422 ``unknown_cash_flow_type``, ``unknown_tax_code``,
    ``tax_code_not_allowed``), disabled farming add-on (409
    ``segment_not_enabled``), locked periods or closed years (409
    ``period_locked``, ``closed_financial_year``), and ids outside this company
    (404 ``bank_line_not_found``, ``party_not_found``, ``dimension_not_found``).
    Irreversible; undo via voucher reversal. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    parts = await _composite_line_parts(db, company=context.company, items=payload.lines)
    assert parts is not None  # noqa: S101 - min_length=2 on payload.lines
    line, _ = await bank_service.create_composite_from_line(
        db,
        company=context.company,
        line_pk=line_id,
        description=payload.description,
        parts=parts,
        party_pk=payload.party_id,
        created_by_user_id=user.id,
    )
    return _line_response(line)
