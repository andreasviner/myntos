"""Live PSD2 outgoing payments, payroll, BankID approval, cancellation, and booking routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query, Request, Response, status

from myntos.api.deps import (
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
    key_psd2_read,
    key_write,
)
from myntos.api.files import file_response
from myntos.api.v1._open_banking_sca import sca_response as _sca_response
from myntos.core.error_messages_en import localize_list, localize_text
from myntos.domain.identity.access import Permission, require_permission
from myntos.integrations import ztl_service

from ._auth_guards import PgIdPath, make_human_post_io_verifier, make_post_io_verifier
from .helpers import (
    _schedule_queued_bank_webhooks,
    extract_psu,
    instruction_response,
    optional_psu,
)
from .schemas import (
    ApprovePsd2InstructionsRequest,
    ApprovePsd2InstructionsResponse,
    ArchivedPaymentProofResponse,
    BookPsd2PaymentRequest,
    BookPsd2PaymentResponse,
    CancelPsd2InstructionRequest,
    CancelPsd2InstructionResponse,
    InitiatePsd2MvaFilingRequest,
    InitiatePsd2PaymentsRequest,
    InitiatePsd2PaymentsResponse,
    InitiatePsd2PayrollRequest,
    InitiatePsd2PayrollResponse,
    InitiatePsd2PayrollRunRequest,
    InitiatePsd2PayrollRunResponse,
    InitiatePsd2SupplierInvoicesRequest,
    InitiatePsd2TaxClaimRequest,
    PaymentInstructionResponse,
    RefreshFxQuoteRequest,
)

router = APIRouter(tags=["betalinger"])


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/betalinger",
    summary="List persisted live PSD2 payment and payroll instructions for this company",
    openapi_extra=key_psd2_read("se PSD2-betalinger og betalingsstatus"),
)
async def list_open_banking_payments(
    context: CurrentCompany,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[PaymentInstructionResponse]:
    """Return every live PSD2 domestic payment, cross-border/FX payment, and payroll
    instruction initiated for this company, including BankID approval state, four-eyes
    ``PartlySigned`` status, FX quote deadlines, and cancellation state.

    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await ztl_service.list_payment_instructions(db, company=context.company, limit=limit)
    return [instruction_response(r) for r in rows]


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/{instruction_id}",
    summary="Read stored status for one PSD2 payment or payroll instruction",
    openapi_extra=key_psd2_read("se status for en PSD2-betaling"),
)
async def get_open_banking_payment_status(
    instruction_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> PaymentInstructionResponse:
    """Return one persisted PSD2 payment or payroll instruction strictly from the database
    without polling ZTL or emitting webhooks. Use ``POST .../betalinger/{instruction_id}/oppdater``
    to poll the bank live for updated status.

    Returns 404 ``open_banking_not_found`` for another company's instruction. Needs
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    row = await ztl_service.get_payment_instruction(
        db, company=context.company, instruction_id=instruction_id
    )
    return instruction_response(row)


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/{instruction_id}/oppdater",
    summary="Refresh live status for one PSD2 payment or payroll instruction from ZTL",
    openapi_extra=key_write(
        "oppdatere status for en PSD2-betaling fra banken",
        psd2=True,
    ),
)
async def refresh_open_banking_payment_status(
    instruction_id: PgIdPath,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    db: DbSession,
) -> PaymentInstructionResponse:
    """Poll ZTL live for one persisted PSD2 payment or payroll instruction so status
    changes made in the nettbank (such as cancellation, four-eyes ``PartlySigned``,
    ``InsufficientFunds``, or ``Completed``) are persisted immediately and any status-change
    webhooks are dispatched.

    Returns 404 ``open_banking_not_found`` for another company's instruction. Needs
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    verify = make_post_io_verifier(
        db,
        request,
        context,
        permission=Permission.LEDGER_WRITE,
        require_psd2_access=True,
        require_non_test=False,
    )
    row = await ztl_service.refresh_payment_instruction_status(
        db,
        company=context.company,
        instruction_id=instruction_id,
        psu=optional_psu(request),
        post_io_verify=verify,
    )
    response = instruction_response(row)
    await _schedule_queued_bank_webhooks(db, request, background)
    return response


@router.get(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/{instruction_id}/kvittering.pdf",
    summary="Download ZTL cross-border payment progress proof PDF",
    response_class=Response,
    openapi_extra=key_psd2_read("laste ned betalingsbevis (PDF) fra banken (PSD2)"),
)
async def download_open_banking_payment_proof_pdf(
    instruction_id: PgIdPath,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> Response:
    """Download the bank's cross-border payment progress confirmation PDF from ZTL
    (``GET /api/v2/payments/{paymentId}/progress-pdf``) for a cross-border FX payment in
    ``InProgress`` or ``Completed`` status.

    Refusals: 404 ``open_banking_not_found``; 409 ``open_banking_conflict`` (non-FX or
    ineligible status); 502 ``open_banking_remote``; 503 ``open_banking_not_configured``.
    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    verify = make_post_io_verifier(
        db,
        request,
        context,
        permission=Permission.LEDGER_READ,
        require_psd2_access=True,
        require_non_test=False,
    )
    res = await ztl_service.download_payment_progress_pdf(
        db,
        company=context.company,
        instruction_id=instruction_id,
        post_io_verify=verify,
    )
    return file_response(
        res.pdf_bytes,
        media_type="application/pdf",
        filename=res.filename,
        disposition="attachment",
        fallback="betalingsbevis.pdf",
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/{instruction_id}/arkiver-kvittering",
    status_code=status.HTTP_201_CREATED,
    summary="Download ZTL payment proof PDF and archive it in the company's dokumentarkiv",
    openapi_extra=key_post(
        "arkivere betalingsbevis (PDF) fra banken i dokumentarkivet",
        psd2=True,
    ),
)
async def archive_open_banking_payment_proof_pdf(
    instruction_id: PgIdPath,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> ArchivedPaymentProofResponse:
    """Fetch the ZTL cross-border payment progress PDF for an ``InProgress`` or ``Completed``
    FX payment and store it as an archived document in the company's ``dokumentarkiv`` with a
    descriptive title and ``betalingsbevis-{end_to_end_id}.pdf`` filename.

    Refusals: 404 ``open_banking_not_found``; 409 ``open_banking_conflict``; 502
    ``open_banking_remote``; 503 ``open_banking_not_configured``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    verify = make_post_io_verifier(
        db,
        request,
        context,
        permission=Permission.LEDGER_WRITE,
        require_psd2_access=True,
        require_non_test=False,
    )
    view, instr, req_id = await ztl_service.archive_payment_progress_pdf(
        db,
        storage,
        company=context.company,
        instruction_id=instruction_id,
        user_id=user.id,
        post_io_verify=verify,
    )
    doc = view.document
    return ArchivedPaymentProofResponse(
        company_id=context.company.id,
        instruction_id=instr.id,
        document_id=doc.id,
        title=doc.title,
        filename=doc.filename,
        content_type=doc.content_type,
        byte_size=doc.byte_size,
        sha256=doc.sha256,
        uploaded_at=doc.uploaded_at,
        uploaded_by_user_id=doc.uploaded_by_user_id,
        uploaded_by_name=view.uploaded_by_name,
        ztl_request_id=req_id,
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/betalinger",
    status_code=status.HTTP_201_CREATED,
    summary="Initiate one or more live PSD2 domestic or cross-border/FX payments (human-only)",
)
async def initiate_open_banking_payments(
    payload: InitiatePsd2PaymentsRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> InitiatePsd2PaymentsResponse:
    """Create one payment, a basket of domestic and/or cross-border/FX payments, or send an
    approved Myntos ``PaymentBatch`` directly to ZTL V2.

    **Strictly human-only (no agent/integration keys):** moving money out of the bank is
    never open to API keys (rule 5). Creation and BankID SCA approval are separate steps so
    aborting BankID or closing the browser leaves the unsigned payment ready to approve in
    Myntos. Validates bank ``maxBasketSize``, due dates, account numbers, KID checksums,
    weekend FX closure, and available balance warnings. When sending a ``PaymentBatch`` that
    was already exported as a ``pain.001`` file, requires ``confirm_channel_switch=true``.
    Retrying a partially-sent batch skips already-sent or uncertain (``Unknown``) lines so
    remaining lines can be completed safely. Refusals: 403 ``open_banking_plan_required``;
    409 ``open_banking_consent_required`` or ``open_banking_conflict``; 422
    ``invalid_open_banking_request``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    psu = extract_psu(request)
    verify = make_human_post_io_verifier(db, request, context)
    if payload.payment_batch_id is not None:
        res = await ztl_service.initiate_payments_from_batch(
            db,
            company=context.company,
            batch_id=payload.payment_batch_id,
            psu=psu,
            connected_account_id=payload.connected_account_id,
            consent_id=payload.consent_id,
            user_id=user.id,
            confirm_channel_switch=payload.confirm_channel_switch,
            post_io_verify=verify,
        )
    else:
        lines = [
            ztl_service.PaymentLineInput(
                creditor_name=item.creditor_name,
                creditor_account=item.creditor_account,
                amount=item.amount,
                due_date=item.due_date,
                currency=item.currency,
                creditor_country=item.creditor_country,
                creditor_bic=item.creditor_bic,
                kid=item.kid,
                message=item.message,
                purpose_code=item.purpose_code,
                creditor_street=item.creditor_street,
                creditor_building_number=item.creditor_building_number,
                creditor_city=item.creditor_city,
                creditor_post_code=item.creditor_post_code,
                clearing_code=item.clearing_code,
                regulatory_reporting_code=item.regulatory_reporting_code,
                regulatory_reporting_info=item.regulatory_reporting_info,
                supplier_invoice_id=item.supplier_invoice_id,
                mva_filing_id=item.mva_filing_id,
            )
            for item in payload.items
        ]
        res = await ztl_service.initiate_payments(
            db,
            company=context.company,
            items=lines,
            psu=psu,
            connected_account_id=payload.connected_account_id,
            consent_id=payload.consent_id,
            user_id=user.id,
            post_io_verify=verify,
        )
    return InitiatePsd2PaymentsResponse(
        company_id=context.company.id,
        basket_group_id=res.basket_group_id,
        succeeded_count=res.succeeded_count,
        failed_count=res.failed_count,
        warnings=localize_list(res.warnings),
        instructions=[instruction_response(r) for r in res.instructions],
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/lonn",
    status_code=status.HTTP_201_CREATED,
    summary="Initiate live PSD2 salary payout (Norway NOK + international split, human-only)",
)
async def initiate_open_banking_payroll(
    payload: InitiatePsd2PayrollRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> InitiatePsd2PayrollResponse:
    """Create a live PSD2 salary payout via ZTL V2. Norwegian NOK salaries are bundled into
    ``POST /api/v2/payroll`` (``purposeCode=SALA``), while any international recipients are
    automatically separated into cross-border payment(s) requiring a second BankID SCA
    approval. Enforces the 11:00 Oslo same-day salary cutoff and warns if total salary
    exceeds available balance.

    **Strictly human-only (no agent/integration keys).** Refusals: 403
    ``open_banking_plan_required``; 409 ``open_banking_consent_required``; 422
    ``invalid_open_banking_request``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    res = await ztl_service.initiate_payroll(
        db,
        company=context.company,
        due_date=payload.due_date,
        recipients=[
            ztl_service.PayrollRecipientInput(
                name=r.name,
                account=r.account,
                amount=r.amount,
                currency=r.currency,
                country=r.country,
                bic=r.bic,
                message=r.message,
                kid=r.kid,
                street=r.street,
                building_number=r.building_number,
                city=r.city,
                post_code=r.post_code,
            )
            for r in payload.recipients
        ],
        psu=extract_psu(request),
        connected_account_id=payload.connected_account_id,
        consent_id=payload.consent_id,
        payroll_run_id=payload.payroll_run_id,
        user_id=user.id,
        post_io_verify=make_human_post_io_verifier(db, request, context),
    )
    return InitiatePsd2PayrollResponse(
        company_id=context.company.id,
        payroll_instruction=(
            instruction_response(res.payroll_instruction)
            if res.payroll_instruction is not None
            else None
        ),
        international_instructions=[
            instruction_response(r) for r in res.international_instructions
        ],
        requires_separate_sca=res.requires_separate_sca,
        timing_note=localize_text(res.timing_note) if res.timing_note else None,
        warnings=localize_list(res.warnings),
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/leverandorfakturaer",
    status_code=status.HTTP_201_CREATED,
    summary="Initiate live PSD2 payment(s) for open supplier invoices (human-only)",
)
async def initiate_open_banking_supplier_invoices(
    payload: InitiatePsd2SupplierInvoicesRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> InitiatePsd2PaymentsResponse:
    """Create live PSD2 payment instruction(s) for one or more open supplier invoices
    (leverandørfakturaer), supporting both domestic Norwegian NOK (BBAN/KID) and foreign
    cross-border FX bills.

    Applies Myntos's accounting safety rules: refuses credit notes, reversed or already-paid
    invoices, overpayments, missing bank accounts, and invoices blocked by an active purchase
    approval rule (``attestering``). Links each persisted instruction via
    ``supplier_invoice_id`` for 1-click booking once settled.

    If a recipient account lacks an active Nets OCR agreement (``No valid OCR agreement was
    found`` / ``OCR_NOT_SUPPORTED``), Myntos prepares the domestic instruction using the
    invoice number as a plain payment message and surfaces an explicit warning before BankID
    approval. Callers may also override KID with a plain payment message explicitly via
    ``messages`` or ``use_message_instead_of_kid``.

    **Strictly human-only (no agent/integration keys):** moving money out of the bank is
    never open to API keys. Refusals: 403 ``open_banking_plan_required``; 404
    ``supplier_invoice_not_found``; 409 ``open_banking_conflict`` or
    ``open_banking_consent_required``; 422 ``open_banking_ocr_not_supported`` or
    ``invalid_open_banking_request``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    res = await ztl_service.initiate_supplier_invoice_payments(
        db,
        company=context.company,
        supplier_invoice_ids=payload.supplier_invoice_ids,
        amounts=payload.amounts,
        creditor_accounts=payload.creditor_accounts,
        creditor_bics=payload.creditor_bics,
        creditor_countries=payload.creditor_countries,
        messages=payload.messages,
        use_message_instead_of_kid=payload.use_message_instead_of_kid,
        due_date=payload.due_date,
        psu=extract_psu(request),
        connected_account_id=payload.connected_account_id,
        consent_id=payload.consent_id,
        user_id=user.id,
        post_io_verify=make_human_post_io_verifier(db, request, context),
    )
    return InitiatePsd2PaymentsResponse(
        company_id=context.company.id,
        basket_group_id=res.basket_group_id,
        succeeded_count=res.succeeded_count,
        failed_count=res.failed_count,
        warnings=localize_list(res.warnings),
        instructions=[instruction_response(r) for r in res.instructions],
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/lonnskjoringer/{payroll_run_id}",
    status_code=status.HTTP_201_CREATED,
    summary=(
        "Initiate live PSD2 salary and forskuddstrekk payout from a posted payroll run (human-only)"
    ),
)
async def initiate_open_banking_payroll_run(
    payroll_run_id: PgIdPath,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: InitiatePsd2PayrollRunRequest | None = None,
) -> InitiatePsd2PayrollRunResponse:
    """Create live PSD2 payout instruction(s) directly from a posted payroll run
    (``bokført lønnskjøring``).

    - Sends Norwegian NOK net salaries via ZTL ``POST /api/v2/payroll`` (``SALA``), enforcing
      the 11:00 Oslo same-day salary cutoff and automatically splitting any non-Norwegian
      employees into separate cross-border instructions.
    - When ``include_forskuddstrekk`` is true (default) and withholding tax is positive, also
      creates a separate domestic ``TAXS`` payment to Skatteetaten (``76940524802``) with a
      default due date of the next Norwegian business day after salary payout (2026
      *Fremtidens innkreving* rule).

    **Strictly human-only (no agent/integration keys).** Refusals: 403
    ``open_banking_plan_required``; 404 ``open_banking_not_found``; 409
    ``open_banking_conflict`` or ``open_banking_consent_required``; 422
    ``invalid_open_banking_request``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    body = payload or InitiatePsd2PayrollRunRequest()
    res = await ztl_service.initiate_payroll_from_run(
        db,
        company=context.company,
        payroll_run_id=payroll_run_id,
        psu=extract_psu(request),
        due_date=body.due_date,
        include_forskuddstrekk=body.include_forskuddstrekk,
        forskuddstrekk_kid=body.forskuddstrekk_kid,
        forskuddstrekk_due_date=body.forskuddstrekk_due_date,
        connected_account_id=body.connected_account_id,
        consent_id=body.consent_id,
        user_id=user.id,
        post_io_verify=make_human_post_io_verifier(db, request, context),
    )
    return InitiatePsd2PayrollRunResponse(
        company_id=context.company.id,
        payroll_instruction=(
            instruction_response(res.payroll_instruction)
            if res.payroll_instruction is not None
            else None
        ),
        international_instructions=[
            instruction_response(r) for r in res.international_instructions
        ],
        forskuddstrekk_instruction=(
            instruction_response(res.forskuddstrekk_instruction)
            if res.forskuddstrekk_instruction is not None
            else None
        ),
        requires_separate_sca=res.requires_separate_sca,
        timing_note=localize_text(res.timing_note) if res.timing_note else None,
        warnings=localize_list(res.warnings),
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/mva/{filing_id}",
    status_code=status.HTTP_201_CREATED,
    summary="Initiate live PSD2 VAT payment from a filed MVA return (human-only)",
)
async def initiate_open_banking_mva_filing(
    filing_id: PgIdPath,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    payload: InitiatePsd2MvaFilingRequest | None = None,
) -> InitiatePsd2PaymentsResponse:
    """Create a live PSD2 domestic VAT payment (``VATX``) to Skatteetaten using the account
    number, KID, due date, and payable amount from the filed MVA return's
    ``betalingsinformasjon``. Refuses refunds (``beløp <= 0``) or filings without payment
    details, and links the instruction via ``mva_filing_id`` for 1-click booking once settled.

    **Strictly human-only (no agent/integration keys).** Refusals: 403
    ``open_banking_plan_required``; 404 ``open_banking_not_found``; 409
    ``open_banking_conflict`` or ``open_banking_consent_required``; 422
    ``invalid_open_banking_request``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    body = payload or InitiatePsd2MvaFilingRequest()
    res = await ztl_service.initiate_mva_filing_payment(
        db,
        company=context.company,
        filing_id=filing_id,
        psu=extract_psu(request),
        due_date=body.due_date,
        amount=body.amount,
        connected_account_id=body.connected_account_id,
        consent_id=body.consent_id,
        user_id=user.id,
        storage=storage,
        post_io_verify=make_human_post_io_verifier(db, request, context),
    )
    return InitiatePsd2PaymentsResponse(
        company_id=context.company.id,
        basket_group_id=res.basket_group_id,
        succeeded_count=res.succeeded_count,
        failed_count=res.failed_count,
        warnings=localize_list(res.warnings),
        instructions=[instruction_response(r) for r in res.instructions],
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/skattekrav",
    status_code=status.HTTP_201_CREATED,
    summary="Initiate live PSD2 payment for an open Skatteetaten tax or VAT claim (human-only)",
)
async def initiate_open_banking_tax_claim(
    payload: InitiatePsd2TaxClaimRequest,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> InitiatePsd2PaymentsResponse:
    """Create a live PSD2 domestic payment (``TAXS`` or ``VATX``) for an open Skatteetaten
    claim shown under ``/meldinger/``. Validates Norwegian 11-digit mod-11 account number
    and MOD10/MOD11 KID (when provided).

    **Strictly human-only (no agent/integration keys).** Refusals: 403
    ``open_banking_plan_required``; 409 ``open_banking_consent_required``; 422
    ``invalid_open_banking_request``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    res = await ztl_service.initiate_tax_claim_payment(
        db,
        company=context.company,
        creditor_account=payload.creditor_account,
        amount=payload.amount,
        due_date=payload.due_date,
        psu=extract_psu(request),
        kid=payload.kid,
        description=payload.description,
        creditor_name=payload.creditor_name,
        purpose_code=payload.purpose_code,
        connected_account_id=payload.connected_account_id,
        consent_id=payload.consent_id,
        user_id=user.id,
        post_io_verify=make_human_post_io_verifier(db, request, context),
    )
    return InitiatePsd2PaymentsResponse(
        company_id=context.company.id,
        basket_group_id=res.basket_group_id,
        succeeded_count=res.succeeded_count,
        failed_count=res.failed_count,
        warnings=localize_list(res.warnings),
        instructions=[instruction_response(r) for r in res.instructions],
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/godkjenn",
    summary="Start BankID / SCA approval for persisted PSD2 payments or payroll (human-only)",
)
async def approve_open_banking_payments(
    payload: ApprovePsd2InstructionsRequest,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> ApprovePsd2InstructionsResponse:
    """Start a ZTL BankID/SCA approval session for one or more persisted PSD2 payments or a
    payroll instruction. Also used for retrying after an aborted BankID flow and for a second
    approver signing a four-eyes ``PartlySigned`` payment. Enforces binding FX quote
    acceptance and live quote expiry checks on cross-border payments.

    **Strictly human-only (no agent/integration keys).** Refusals: 404
    ``open_banking_not_found``; 409 ``open_banking_consent_required`` or
    ``open_banking_conflict``; 422 ``invalid_open_banking_request``. Needs
    ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    res = await ztl_service.approve_payment_instructions(
        db,
        company=context.company,
        instruction_ids=payload.instruction_ids,
        callback_url=payload.callback_url,
        psu=extract_psu(request),
        preferred_sca_method=payload.preferred_sca_method,
        fx_terms_accepted=payload.fx_terms_accepted,
        post_io_verify=make_human_post_io_verifier(db, request, context),
    )
    return ApprovePsd2InstructionsResponse(
        company_id=context.company.id,
        approval_id=res.approval_id,
        status=res.status,
        sca=_sca_response(res.sca),
        instruction_ids=list(res.instruction_ids),
        ztl_request_id=res.ztl_request_id,
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/{instruction_id}/oppdater-kurs",
    status_code=status.HTTP_201_CREATED,
    summary="Request a fresh FX quote for an expired cross-border payment (human-only)",
)
async def refresh_open_banking_fx_quote(
    instruction_id: PgIdPath,
    request: Request,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: RefreshFxQuoteRequest | None = None,
) -> PaymentInstructionResponse:
    """Request a new cross-border exchange rate quote from ZTL when an unsigned SPOT/FWD
    payment's quote countdown timer has expired.

    **Strictly human-only (no agent/integration keys).** Refusals: 404
    ``open_banking_not_found``; 409 ``open_banking_conflict``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    body = payload or RefreshFxQuoteRequest()
    new_row = await ztl_service.refresh_fx_quote(
        db,
        company=context.company,
        instruction_id=instruction_id,
        psu=extract_psu(request),
        creditor_street=body.creditor_street,
        creditor_building_number=body.creditor_building_number,
        creditor_city=body.creditor_city,
        creditor_post_code=body.creditor_post_code,
        user_id=user.id,
        post_io_verify=make_human_post_io_verifier(db, request, context),
    )
    return instruction_response(new_row)


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/{instruction_id}/avbryt",
    summary="Cancel an eligible live PSD2 payment or payroll instruction (human-only)",
)
async def cancel_open_banking_payment(
    instruction_id: PgIdPath,
    payload: CancelPsd2InstructionRequest,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
) -> CancelPsd2InstructionResponse:
    """Request cancellation of a live PSD2 payment or payroll at the bank via ZTL. Returns
    an SCA challenge when the bank requires BankID signing to cancel (``callback_url`` is
    required for live bank cancellation). For initiated forward or FX payments, requires
    explicit ``confirm_fx_cancellation_fee=true`` confirmation. For unconfirmed
    ``Initiating``/``Unknown`` rows without an external bank payment ID, requires explicit
    ``confirm_dismiss_unconfirmed=true`` confirmation after checking online banking
    (``callback_url`` is optional for local dismissal).

    **Strictly human-only (no agent/integration keys).** Refusals: 404
    ``open_banking_not_found``; 409 ``open_banking_conflict``. Needs ``organization:manage``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    res = await ztl_service.cancel_payment_instruction(
        db,
        company=context.company,
        instruction_id=instruction_id,
        callback_url=payload.callback_url,
        psu=optional_psu(request),
        preferred_sca_method=payload.preferred_sca_method,
        confirm_fx_cancellation_fee=payload.confirm_fx_cancellation_fee,
        confirm_dismiss_unconfirmed=payload.confirm_dismiss_unconfirmed,
        post_io_verify=make_human_post_io_verifier(db, request, context),
    )
    return CancelPsd2InstructionResponse(
        company_id=context.company.id,
        instruction=instruction_response(res.instruction),
        cancellation_request_status=res.cancellation_request_status,
        sca=_sca_response(res.sca),
        reason=localize_text(res.reason) if res.reason else None,
    )


@router.post(
    "/companies/{company_id}/betalinger/bankkobling/betalinger/{instruction_id}/bokfor",
    status_code=status.HTTP_201_CREATED,
    summary="Book a completed PSD2 payment instruction into the general ledger in one click",
    openapi_extra=key_post("bokføre en fullført PSD2-betaling i regnskapet", psd2=True),
)
async def book_open_banking_payment(
    instruction_id: PgIdPath,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: BookPsd2PaymentRequest | None = None,
) -> BookPsd2PaymentResponse:
    """Book a completed live PSD2 payment instruction (``status == "Completed"``) into the
    company's general ledger (bokføre fullført PSD2-betaling) and reconcile any matching
    synced bank statement line atomically by ``end_to_end_id`` and NOK amount.

    Always an explicit user- or API-approved action (never auto-posted during AIS sync;
    ``post`` agent scope waits for human approval unless the key holds ``post``). Resolves
    the company's mapped GL bank account (default ``1920``, or e.g. ``1921`` / ``2390``)
    and books:

    - **Supplier invoice** (``supplier_invoice_id`` or batch item link): settles ``2400``
      against the bank GL account, booking exact realized FX gain (``8060``) or loss
      (``8160``) when ZTL recorded a settled NOK ``cost_amount`` on a foreign-currency bill.
    - **MVA filing** (``mva_filing_id`` or MVA batch item): posts ``Dr 2740`` / ``Cr <bank>``
      via ``mva_oppgjor`` (VAT-free).
    - **Payroll** (``payroll_run_id``, ``kind == "payroll"``, or payroll batch item): posts
      ``Dr 2930 Skyldig lønn`` for net salaries or ``Dr 2600 Forskuddstrekk`` for
      withholding tax (``forskuddstrekk`` / ``purpose_code == "TAXS"``) against ``Cr <bank>``.
    - **Other unlinked payments**: pass ``cashflow_type_code`` (an outgoing ``UT`` cash-flow
      type from ``GET .../cashflow/types``) to post directly.

    Refusals: 404 ``open_banking_not_found``; 409 ``open_banking_conflict`` (already booked
    or not yet ``Completed``), ``period_locked``, or ``closed_financial_year``; 422
    ``invalid_open_banking_request``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or BookPsd2PaymentRequest()
    res = await ztl_service.book_completed_payment_instruction(
        db,
        company=context.company,
        instruction_id=instruction_id,
        paid_on=body.paid_on,
        cashflow_type_code=body.cashflow_type_code,
        note=body.note,
        user_id=user.id,
    )
    return BookPsd2PaymentResponse(
        company_id=context.company.id,
        instruction=instruction_response(res.instruction),
        voucher_id=res.voucher_id,
        voucher_no=res.voucher_no,
        booked_on=res.booked_on,
        linked_bank_line_id=res.linked_bank_line_id,
    )
