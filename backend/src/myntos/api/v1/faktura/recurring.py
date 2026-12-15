"""Recurring invoice template (faste fakturaer / abonnement) routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, status

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_write
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.identity.access import Permission, require_permission

from .helpers import _faktura_response, _peppol_setup_required, _recurring_response
from .schemas import (
    CreateRecurringInvoiceRequest,
    GenerateRecurringResponse,
    RecurringInvoiceResponse,
    UpdateRecurringInvoiceRequest,
)

router = APIRouter(tags=["faktura"])


@router.get("/companies/{company_id}/faste-fakturaer", openapi_extra=KEY_READ)
async def list_faste_fakturaer(
    context: CurrentCompany,
    db: DbSession,
    active_only: Annotated[bool, Query()] = False,
) -> list[RecurringInvoiceResponse]:
    """List the company's recurring invoice templates (faste fakturaer / abonnement).

    Active templates sort first by ``next_issue_date`` so upcoming billing runs
    appear at the top. Generating from a template always creates a normal draft
    invoice (``utkast``) and never auto-issues or sends over Peppol.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    templates = await recurring_service.list_recurring(
        db, company=context.company, active_only=active_only
    )
    return [_recurring_response(item) for item in templates]


@router.post(
    "/companies/{company_id}/faste-fakturaer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette en fast faktura"),
)
async def create_fast_faktura(
    payload: CreateRecurringInvoiceRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> RecurringInvoiceResponse:
    """Create a recurring invoice template for a registered customer.

    ``interval`` is one of ``maanedlig`` (monthly), ``kvartalsvis`` (quarterly),
    ``halvaarlig`` (semi-annual), or ``aarlig`` (annual). ``lines`` uses the
    same line shape as ``POST …/faktura``. When ``language`` is omitted, the
    customer's default ``invoice_language`` (or ``nb``) is used.

    Does not issue any invoice or post anything to the ledger. Call
    ``POST …/faste-fakturaer/{recurring_id}/generer`` or
    ``POST …/faste-fakturaer/generer-forfalte`` to create editable drafts.

    Refusals: 404 ``party_not_found`` when ``party_id`` is not in this company;
    422 ``not_a_customer``, ``invalid_recurring_invoice``, ``invalid_line``,
    ``invalid_discount``, or ``invalid_language``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    template = await recurring_service.create_recurring(
        db,
        company=context.company,
        party_id=payload.party_id,
        title=payload.title,
        interval=payload.interval,
        next_issue_date=payload.next_issue_date,
        end_date=payload.end_date,
        payment_terms_days=payload.payment_terms_days,
        language=payload.language,
        delivery_place=payload.delivery_place,
        buyer_reference=payload.buyer_reference,
        order_reference=payload.order_reference,
        note=payload.note,
        document_discount_rate=payload.document_discount_percent / 100,
        document_discount_amount=payload.document_discount_amount,
        lines=[line.to_input() for line in payload.lines],
        active=payload.active,
        created_by_user_id=user.id,
    )
    return _recurring_response(template)


@router.post(
    "/companies/{company_id}/faste-fakturaer/generer-forfalte",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette fakturautkast for forfalte faste fakturaer"),
)
async def generate_due_faste_fakturaer(
    context: CurrentCompany,
    db: DbSession,
) -> list[GenerateRecurringResponse]:
    """Create draft invoices for every active recurring template due on or before today.

    Registered before ``/faste-fakturaer/{recurring_id}`` so the literal segment
    never collides with the integer id parameter. Each generated document is an
    ordinary editable ``utkast`` (never auto-issued or transmitted over Peppol),
    and each template's ``next_issue_date`` advances by one interval (auto-pausing
    when the new date passes ``end_date``).

    Returns an empty list when no active templates are due today. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    generated = await recurring_service.generate_due_drafts(db, company=context.company)
    setup_required = await _peppol_setup_required(db, context.company)
    return [
        GenerateRecurringResponse(
            draft=_faktura_response(
                draft,
                peppol_setup_required=setup_required,
                seller_bank_account_ocr_enabled=faktura_service.chosen_bank_account_ocr_enabled(
                    draft, context.company
                ),
                seller_bank_account_kid_config=faktura_service.chosen_bank_account_kid_config(
                    draft, context.company
                ),
            ),
            template=_recurring_response(template),
        )
        for draft, template in generated
    ]


@router.patch(
    "/companies/{company_id}/faste-fakturaer/{recurring_id}",
    openapi_extra=key_write("endre en fast faktura"),
)
async def update_fast_faktura(
    recurring_id: int,
    payload: UpdateRecurringInvoiceRequest,
    context: CurrentCompany,
    db: DbSession,
) -> RecurringInvoiceResponse:
    """Update fields on an existing recurring invoice template, or pause/resume it.

    Only fields present in the request body are updated. Previously generated
    drafts and issued invoices are unaffected.

    Refusals: 404 ``recurring_invoice_not_found`` when the id is not in this
    company; 422 on invalid dates, lines, discount, or language. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    template = await recurring_service.update_recurring(
        db,
        company=context.company,
        recurring_id=recurring_id,
        party_id=payload.party_id
        if "party_id" in fields and payload.party_id is not None
        else recurring_service.UNSET,
        title=payload.title
        if "title" in fields and payload.title is not None
        else recurring_service.UNSET,
        interval=payload.interval
        if "interval" in fields and payload.interval is not None
        else recurring_service.UNSET,
        next_issue_date=payload.next_issue_date
        if "next_issue_date" in fields and payload.next_issue_date is not None
        else recurring_service.UNSET,
        end_date=payload.end_date if "end_date" in fields else recurring_service.UNSET,
        payment_terms_days=payload.payment_terms_days
        if "payment_terms_days" in fields and payload.payment_terms_days is not None
        else recurring_service.UNSET,
        language=payload.language
        if "language" in fields and payload.language is not None
        else recurring_service.UNSET,
        delivery_place=payload.delivery_place
        if "delivery_place" in fields
        else recurring_service.UNSET,
        buyer_reference=payload.buyer_reference
        if "buyer_reference" in fields
        else recurring_service.UNSET,
        order_reference=payload.order_reference
        if "order_reference" in fields
        else recurring_service.UNSET,
        note=payload.note if "note" in fields else recurring_service.UNSET,
        document_discount_rate=(
            payload.document_discount_percent / 100
            if "document_discount_percent" in fields
            and payload.document_discount_percent is not None
            else recurring_service.UNSET
        ),
        document_discount_amount=(
            payload.document_discount_amount
            if "document_discount_amount" in fields and payload.document_discount_amount is not None
            else recurring_service.UNSET
        ),
        lines=(
            [line.to_input() for line in payload.lines]
            if "lines" in fields and payload.lines is not None
            else recurring_service.UNSET
        ),
        active=payload.active
        if "active" in fields and payload.active is not None
        else recurring_service.UNSET,
    )
    return _recurring_response(template)


@router.delete(
    "/companies/{company_id}/faste-fakturaer/{recurring_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette en fast faktura"),
)
async def delete_fast_faktura(recurring_id: int, context: CurrentCompany, db: DbSession) -> None:
    """Delete a recurring invoice template without affecting already-created drafts or invoices.

    Refusals: 404 ``recurring_invoice_not_found`` when the id is not in this
    company. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await recurring_service.delete_recurring(db, company=context.company, recurring_id=recurring_id)


@router.post(
    "/companies/{company_id}/faste-fakturaer/{recurring_id}/generer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette fakturautkast fra fast faktura"),
)
async def generate_fast_faktura(
    recurring_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> GenerateRecurringResponse:
    """Generate one editable draft invoice from ``recurring_id`` and advance its schedule.

    Always creates a normal ``utkast`` invoice (never auto-issues or sends over
    Peppol) with ``delivery_date`` set to the template's ``next_issue_date`` and
    ``due_date`` offset by ``payment_terms_days``. Advances ``next_issue_date``
    by one interval and automatically deactivates the template if the next date
    exceeds ``end_date``.

    Refusals: 404 ``recurring_invoice_not_found`` when the id is not in this
    company; 422 ``invalid_recurring_invoice`` when the template is paused or
    past its ``end_date``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    draft, template = await recurring_service.generate_draft(
        db, company=context.company, recurring_id=recurring_id
    )
    setup_required = await _peppol_setup_required(db, context.company)
    return GenerateRecurringResponse(
        draft=_faktura_response(
            draft,
            peppol_setup_required=setup_required,
            seller_bank_account_ocr_enabled=faktura_service.chosen_bank_account_ocr_enabled(
                draft, context.company
            ),
            seller_bank_account_kid_config=faktura_service.chosen_bank_account_kid_config(
                draft, context.company
            ),
        ),
        template=_recurring_response(template),
    )
