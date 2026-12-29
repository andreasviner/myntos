"""Company routes for customer groups, mass draft invoicing, auto-purring, and inkasso."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Path, status
from sqlalchemy import select

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    OutgoingMail,
    Storage,
    key_send,
    key_write,
)
from myntos.auth import rate_limit
from myntos.core.brand import brand_name
from myntos.core.clock import as_utc
from myntos.core.doc_mail import DocumentMailNotConfiguredError, is_eea_doc_mail_configured
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura.portal_models import AutoPurringPlan
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.identity.errors import EmailVerificationRequiredError, NotForAgentKeysError
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.test_company import require_non_test_company

from .helpers import _group_response, _plan_response
from .schemas import (
    _MAX_PG_INT32,
    AddGroupMembersRequest,
    AutoPurringPlanResponse,
    AutoPurringPreviewResponse,
    CreateCustomerGroupRequest,
    CreatedAutoPurringResponse,
    CustomerGroupResponse,
    DueAutoPurringItemResponse,
    InkassoCaseResponse,
    InkassoExportRequest,
    InkassoExportResponse,
    InkassoReminderHistoryResponse,
    MassInvoiceDraftItem,
    MassInvoiceRequest,
    MassInvoiceResponse,
    RunAutoPurringRequest,
    RunAutoPurringResponse,
    UpdateAutoPurringPlanRequest,
    UpdateCustomerGroupRequest,
)

PgIdPath = Annotated[int, Path(ge=1, le=_MAX_PG_INT32)]

router = APIRouter(tags=["utsendelse"])


# --- Company Routes: Customer Groups & Mass Draft Invoicing -----------------------------


@router.get(
    "/companies/{company_id}/utsendelse/kundegrupper",
    summary="List customer groups for mass invoicing",
    openapi_extra=KEY_READ,
)
async def list_kundegrupper(
    context: CurrentCompany,
    db: DbSession,
) -> list[CustomerGroupResponse]:
    """List all customer groups (kundegrupper) configured for the company, including their
    default payment terms in days and customer members.

    Customer groups make it fast to generate one draft sales invoice per customer for
    recurring membership fees, retainers, or shared campaigns. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    groups = await mass_service.list_customer_groups(db, company=context.company)
    return [_group_response(group) for group in groups]


@router.post(
    "/companies/{company_id}/utsendelse/kundegrupper",
    status_code=status.HTTP_201_CREATED,
    summary="Create a customer group",
    openapi_extra=key_write("opprette kundegruppe"),
)
async def create_kundegruppe(
    payload: CreateCustomerGroupRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CustomerGroupResponse:
    """Create a named customer group (kundegruppe) with default payment terms (default 14 days).

    Group names are unique per company (case-insensitive). Posts nothing to the ledger.
    Refusals: 409 ``duplicate_customer_group`` if the name already exists; 422
    ``invalid_customer_group`` if fields are out of range. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    group = await mass_service.create_customer_group(
        db,
        company=context.company,
        name=payload.name,
        description=payload.description,
        default_payment_terms_days=payload.default_payment_terms_days,
    )
    return _group_response(group)


@router.get(
    "/companies/{company_id}/utsendelse/kundegrupper/{group_id}",
    summary="Get one customer group and its members",
    openapi_extra=KEY_READ,
)
async def get_kundegruppe(
    group_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> CustomerGroupResponse:
    """Fetch one customer group (kundegruppe) and its customer members strictly scoped to the
    company.

    Refusals: 404 ``customer_group_not_found`` when ``group_id`` does not belong to this
    company. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    group = await mass_service.get_customer_group(db, company=context.company, group_id=group_id)
    return _group_response(group)


@router.patch(
    "/companies/{company_id}/utsendelse/kundegrupper/{group_id}",
    summary="Update a customer group",
    openapi_extra=key_write("oppdatere kundegruppe"),
)
async def update_kundegruppe(
    group_id: PgIdPath,
    payload: UpdateCustomerGroupRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CustomerGroupResponse:
    """Update the name, description, or default payment terms of a customer group.

    Refusals: 404 ``customer_group_not_found``; 409 ``duplicate_customer_group`` if renamed to
    an existing group; 422 ``invalid_customer_group``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    fields = payload.model_fields_set
    group = await mass_service.update_customer_group(
        db,
        company=context.company,
        group_id=group_id,
        name=payload.name if "name" in fields else None,
        description=payload.description if "description" in fields else None,
        description_set="description" in fields,
        default_payment_terms_days=(
            payload.default_payment_terms_days if "default_payment_terms_days" in fields else None
        ),
    )
    return _group_response(group)


@router.delete(
    "/companies/{company_id}/utsendelse/kundegrupper/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a customer group",
    openapi_extra=key_write("slette kundegruppe"),
)
async def delete_kundegruppe(
    group_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Delete a customer group (kundegruppe) and its membership links without deleting any
    customers or invoices.

    Refusals: 404 ``customer_group_not_found`` if ``group_id`` does not belong to this
    company. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    await mass_service.delete_customer_group(db, company=context.company, group_id=group_id)


@router.post(
    "/companies/{company_id}/utsendelse/kundegrupper/{group_id}/medlemmer",
    summary="Add customers to a customer group",
    openapi_extra=key_write("legge til kunder i kundegruppe"),
)
async def add_kundegruppe_medlemmer(
    group_id: PgIdPath,
    payload: AddGroupMembersRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CustomerGroupResponse:
    """Add one or more registered customers (``party_type: "kunde"``) to a customer group.

    Idempotent: customers already in the group are kept without error. Suppliers are rejected.
    Refusals: 404 ``customer_group_not_found`` or ``party_not_found`` when an id belongs to
    another company; 422 ``invalid_customer_group`` if a party is a supplier.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    group = await mass_service.add_group_members(
        db,
        company=context.company,
        group_id=group_id,
        party_ids=payload.party_ids,
    )
    return _group_response(group)


@router.delete(
    "/companies/{company_id}/utsendelse/kundegrupper/{group_id}/medlemmer/{party_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a customer from a customer group",
    openapi_extra=key_write("fjerne kunde fra kundegruppe"),
)
async def remove_kundegruppe_medlem(
    group_id: PgIdPath,
    party_id: PgIdPath,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Remove a customer membership from a customer group without modifying the customer record.

    Refusals: 404 ``customer_group_not_found`` if the group or membership does not exist in
    this company. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    await mass_service.remove_group_member(
        db, company=context.company, group_id=group_id, party_id=party_id
    )


@router.post(
    "/companies/{company_id}/utsendelse/kundegrupper/{group_id}/massefakturer",
    status_code=status.HTTP_201_CREATED,
    summary="Generate draft sales invoices for all customers in a group",
    openapi_extra=key_write("opprette massefakturautkast for kundegruppe"),
)
async def create_massefaktura_utkast(
    group_id: PgIdPath,
    payload: MassInvoiceRequest,
    context: CurrentCompany,
    db: DbSession,
) -> MassInvoiceResponse:
    """Create one draft sales invoice (``status: "utkast"``) per customer in a customer group
    within one atomic database transaction.

    Never auto-issues invoices, never assigns invoice numbers, and never posts to the general
    ledger; every generated draft must be reviewed and issued under Faktura (bokføringsforskriften
    § 5-1). Uses the group's ``default_payment_terms_days`` unless ``due_days`` is supplied.

    Refusals: 404 ``customer_group_not_found``; 422 ``invalid_customer_group`` if the group has
    no customers or line inputs fail validation. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    group, drafts = await mass_service.create_mass_invoice_drafts(
        db,
        company=context.company,
        group_id=group_id,
        lines=[line.to_input() for line in payload.lines],
        due_days=payload.due_days,
        delivery_date=payload.delivery_date,
        delivery_place=payload.delivery_place,
        order_reference=payload.order_reference,
        note=payload.note,
        language=payload.language,
        currency_code=payload.currency_code,
        exchange_rate=payload.exchange_rate,
        exchange_rate_date=payload.exchange_rate_date,
        buyer_is_business=payload.buyer_is_business,
        customer_buyer_is_business=payload.customer_buyer_is_business,
    )
    items: list[MassInvoiceDraftItem] = []
    total_gross = Decimal("0.00")
    for doc in drafts:
        computed = invoice_totals(doc)
        total_gross += computed.payable
        items.append(
            MassInvoiceDraftItem(
                document_id=doc.id,
                party_id=doc.party_id,
                buyer_name=doc.buyer_name,
                buyer_is_business=doc.buyer_is_business,
                status=doc.status.value,
                due_date=doc.due_date,
                net_total=computed.tax_exclusive,
                vat_total=computed.tax_total,
                gross_total=computed.payable,
            )
        )
    return MassInvoiceResponse(
        company_id=context.company.id,
        group_id=group.id,
        group_name=group.name,
        draft_count=len(items),
        total_gross=total_gross,
        drafts=items,
    )


# --- Company Routes: Auto-Purring Plans & Inkasso Export --------------------------------


@router.get(
    "/companies/{company_id}/utsendelse/purreplan",
    summary="Read company automatic purring plan settings",
    openapi_extra=KEY_READ,
)
async def get_purreplan(
    context: CurrentCompany,
    db: DbSession,
) -> AutoPurringPlanResponse:
    """Fetch the company's scheduled reminder escalation plan (purreplan), or statutory
    Norwegian defaults when not yet customized (7 days betalingspåminnelse, 15 days formal
    purring, 30 days inkassovarsel, statutory default interest enabled).

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    plan = await mass_service.get_auto_purring_plan(db, company=context.company)
    return _plan_response(plan)


@router.put(
    "/companies/{company_id}/utsendelse/purreplan",
    summary="Update company automatic purring plan settings",
    openapi_extra=key_write("oppdatere automatisk purreplan"),
)
async def update_purreplan(
    payload: UpdateAutoPurringPlanRequest,
    context: CurrentCompany,
    user: CurrentUser,
    post: OutgoingMail,
    db: DbSession,
) -> AutoPurringPlanResponse:
    """Create or update the company's automatic reminder escalation plan (purreplan).

    Enforces Norwegian debt-collection rules: formal ``purring`` with statutory fee requires at
    least 14 days after the original due date (inkassoforskriften § 1-2), informal reminder must
    precede formal purring, and ``inkassovarsel`` must be at least 14 days after formal purring
    (inkassoforskriften § 1-3 and inkassoloven § 9).

    Refusals: 422 ``invalid_auto_purring_plan`` if thresholds violate Norwegian 14-day rules;
    403 ``not_for_agent_keys`` when an agent key tries to enable ``auto_email_via_eea`` or
    modify a plan that already has ``auto_email_via_eea`` enabled;
    409 ``test_company_forbidden`` or 403 ``email_verification_required`` when enabling
    automatic EEA email delivery from a test company or an unverified account.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    if context.agent_key is not None:
        if payload.auto_email_via_eea:
            raise NotForAgentKeysError(
                "en API-nøkkel kan ikke slå på automatisk utsendelse av e-post for purreplan "
                f"(regel 5). Personen må slå på e-postutsendelse selv i {brand_name()}."
            )
        # Canonical lock order: Company (FOR NO KEY UPDATE) -> AutoPurringPlan
        # (matching upsert_auto_purring_plan without conflicting with FK FOR KEY SHARE).
        locked_company_id = await db.scalar(
            select(Company.id)
            .where(Company.id == context.company.id, Company.closed_at.is_(None))
            .with_for_update(key_share=True)
        )
        if locked_company_id is None:
            raise CompanyNotFoundError("finner ikke selskapet")
        existing_plan = await db.scalar(
            select(AutoPurringPlan)
            .where(AutoPurringPlan.company_id == context.company.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if existing_plan is not None and existing_plan.auto_email_via_eea:
            raise NotForAgentKeysError(
                "en API-nøkkel kan ikke endre purreplanen mens automatisk utsendelse av e-post "
                f"er slått på (regel 5). Personen må gjøre endringen selv i {brand_name()}."
            )
    if payload.auto_email_via_eea:
        require_non_test_company(context.company, feature="Utsending av dokument på e-post")
        if post.configured and user.email_verified_at is None:
            raise EmailVerificationRequiredError(
                "bekreft e-postadressen din først (lenken i e-posten fra Myntos) før du sender "
                "dokumenter på e-post"
            )
    plan = await mass_service.upsert_auto_purring_plan(
        db,
        company=context.company,
        enabled=payload.enabled,
        reminder_days_after_due=payload.reminder_days_after_due,
        purring_days_after_due=payload.purring_days_after_due,
        inkassovarsel_days_after_due=payload.inkassovarsel_days_after_due,
        include_default_interest=payload.include_default_interest,
        auto_email_via_eea=payload.auto_email_via_eea,
        updated_by_user_id=context.membership.user_id,
    )
    return _plan_response(plan)


@router.get(
    "/companies/{company_id}/utsendelse/purreplan/forfalte",
    summary="Preview overdue invoices due for next purring step",
    openapi_extra=KEY_READ,
)
async def preview_forfalte_purringer(
    context: CurrentCompany,
    db: DbSession,
) -> AutoPurringPreviewResponse:
    """Preview every open overdue sales invoice currently due for its next scheduled notice
    (``betalingspaminnelse``, ``purring``, or ``inkassovarsel``) under the company's purreplan.

    Computes exact remaining principal, statutory fee ceiling (1/20 of current inkassosats:
    38.00 kr from 2026), daily statutory default interest (forsinkelsesrenteloven § 3), and
    new due date without persisting anything or posting to the ledger. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    result = await mass_service.preview_due_auto_purring(db, company=context.company)
    return AutoPurringPreviewResponse(
        company_id=context.company.id,
        as_of_date=result.as_of_date,
        plan=_plan_response(result.plan),
        due_count=len(result.items),
        items=[
            DueAutoPurringItemResponse(
                document_id=item.document_id,
                document_number=item.document_number,
                buyer_name=item.buyer_name,
                due_date=item.due_date,
                days_overdue=item.days_overdue,
                recommended_kind=item.recommended_kind,
                sequence_no=item.sequence_no,
                new_due_date=item.new_due_date,
                principal_amount=item.principal_amount,
                fee_amount=item.fee_amount,
                interest_amount=item.interest_amount,
                total_amount=item.total_amount,
                allowed=item.allowed,
                blocking_reason=item.blocking_reason,
                warnings=list(item.warnings),
                recipient_email=item.recipient_email,
            )
            for item in result.items
        ],
    )


@router.post(
    "/companies/{company_id}/utsendelse/purreplan/kjor",
    status_code=status.HTTP_201_CREATED,
    summary="Issue due reminders according to the auto-purring plan",
    openapi_extra=key_send("kjøre forfalte purringer og inkassovarsler"),
)
async def run_forfalte_purringer(
    context: CurrentCompany,
    user: CurrentUser,
    post: OutgoingMail,
    db: DbSession,
    storage: Storage,
    payload: RunAutoPurringRequest | None = None,
) -> RunAutoPurringResponse:
    """Issue due payment reminders, formal purringer, and inkassovarsler according to the
    company's auto-purring plan.

    Every issued reminder goes through the statutory reminder service: PDFs are archived in
    append-only document storage (bokføringsloven § 13), and any non-zero statutory fee or
    default interest posts an immutable balanced voucher (Dr 1500 / Cr 3900 / Cr 8050).
    Optionally pass ``document_ids`` to restrict which overdue invoices are processed, and
    ``recipient_emails`` + ``send_emails: true`` to dispatch via EEA document email.

    When ``send_emails`` is true, enforces the same pre-send checks as single document
    emails before creating reminders or vouchers: non-test company, configured EEA mail
    transport, verified account email address (when account mail is configured), and
    per-user / per-company send rate limits.

    Requires ``ledger:write`` and agent scope ``send`` because reminders may be dispatched
    externally and vouchers may be posted.
    """
    require_permission(context.membership.role, Permission.INVOICES_WRITE)
    opts = payload or RunAutoPurringRequest()
    plan = await mass_service.get_auto_purring_plan(db, company=context.company)
    allow_plan_auto_email = bool(opts.send_emails or plan.auto_email_via_eea)
    rate_check = None
    if allow_plan_auto_email:
        require_non_test_company(context.company, feature="Utsending av dokument på e-post")
        if not is_eea_doc_mail_configured():
            raise DocumentMailNotConfiguredError
        if post.configured and user.email_verified_at is None:
            raise EmailVerificationRequiredError(
                "bekreft e-postadressen din først (lenken i e-posten fra Myntos) før du sender "
                "dokumenter på e-post"
            )
        rate_limit.check_document_email_rate_limit(user_id=user.id, company_id=context.company.id)
        uid = user.id
        cid = context.company.id

        def _rate_check() -> None:
            rate_limit.check_document_email_rate_limit(user_id=uid, company_id=cid)

        rate_check = _rate_check
    result = await mass_service.run_due_auto_purring(
        db,
        storage,
        company=context.company,
        document_ids=opts.document_ids,
        recipient_emails=opts.recipient_emails,
        send_emails=opts.send_emails,
        created_by_user_id=context.membership.user_id,
        email_rate_limit_check=rate_check,
        respect_plan_auto_email=allow_plan_auto_email,
    )
    return RunAutoPurringResponse(
        company_id=context.company.id,
        as_of_date=result.as_of_date,
        created_count=len(result.created),
        created=[
            CreatedAutoPurringResponse(
                document_id=item.document_id,
                document_number=item.document_number,
                buyer_name=item.buyer_name,
                reminder_id=item.reminder_id,
                kind=item.kind,
                sequence_no=item.sequence_no,
                fee_amount=item.fee_amount,
                interest_amount=item.interest_amount,
                total_amount=item.total_amount,
                voucher_no=item.voucher_no,
                email_sent=item.email_sent,
                email_error=item.email_error,
            )
            for item in result.created
        ],
        skipped_document_ids=list(result.skipped_document_ids),
        skipped_missing_email_document_ids=list(result.skipped_missing_email_document_ids),
    )


@router.post(
    "/companies/{company_id}/utsendelse/inkasso/eksport",
    summary="Build structured JSON and CSV debt-collection hand-off bundle",
    openapi_extra=KEY_READ,
)
async def export_inkasso_pakke(
    context: CurrentCompany,
    db: DbSession,
    payload: InkassoExportRequest | None = None,
) -> InkassoExportResponse:
    """Build a structured JSON and Norwegian semicolon-delimited CSV hand-off package ready
    for Norwegian debt-collection agencies (Kravia, Kredinor, Intrum, Svea).

    Includes debtor orgnr/address, original invoice dates and KID, remaining principal, booked
    statutory fees and interest, accrued unbilled default interest up to today, complete
    purring history, and statutory readiness checks under inkassoloven §§ 9-10 (whether an
    ``inkassovarsel`` was sent and its 14-day deadline has elapsed). Read-only: changes nothing
    in the database.

    Refusals: 404 ``invoice_not_found`` if any supplied ``document_ids`` belongs to another
    company. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.INVOICES_READ)
    opts = payload or InkassoExportRequest()
    bundle = await mass_service.build_inkasso_export_bundle(
        db,
        company=context.company,
        document_ids=opts.document_ids,
    )
    return InkassoExportResponse(
        company_id=bundle.company_id,
        exported_at=as_utc(bundle.exported_at),
        as_of_date=bundle.as_of_date,
        creditor_name=bundle.creditor_name,
        creditor_orgnr=bundle.creditor_orgnr,
        creditor_bank_account=bundle.creditor_bank_account,
        creditor_iban=bundle.creditor_iban,
        case_count=len(bundle.cases),
        total_principal=bundle.total_principal,
        total_fees=bundle.total_fees,
        total_interest=bundle.total_interest,
        total_claim=bundle.total_claim,
        cases=[
            InkassoCaseResponse(
                document_id=case.document_id,
                document_number=case.document_number,
                issue_date=case.issue_date,
                due_date=case.due_date,
                days_overdue=case.days_overdue,
                currency_code=case.currency_code,
                payment_reference=case.payment_reference,
                debtor_name=case.debtor_name,
                debtor_orgnr=case.debtor_orgnr,
                debtor_address_line=case.debtor_address_line,
                debtor_postal_code=case.debtor_postal_code,
                debtor_city=case.debtor_city,
                debtor_country=case.debtor_country,
                original_amount=case.original_amount,
                paid_amount=case.paid_amount,
                remaining_principal=case.remaining_principal,
                booked_fees=case.booked_fees,
                booked_interest=case.booked_interest,
                accrued_unbilled_interest=case.accrued_unbilled_interest,
                statutory_interest_rate_percent=case.statutory_interest_rate_percent,
                total_claim_amount=case.total_claim_amount,
                has_inkassovarsel=case.has_inkassovarsel,
                inkassovarsel_sent_date=case.inkassovarsel_sent_date,
                inkassovarsel_deadline=case.inkassovarsel_deadline,
                ready_for_inkasso=case.ready_for_inkasso,
                warnings=list(case.warnings),
                reminders=[
                    InkassoReminderHistoryResponse(
                        sequence_no=rem.sequence_no,
                        kind=rem.kind,
                        sent_date=rem.sent_date,
                        new_due_date=rem.new_due_date,
                        fee_amount=rem.fee_amount,
                        interest_amount=rem.interest_amount,
                    )
                    for rem in case.reminders
                ],
            )
            for case in bundle.cases
        ],
        csv_filename=bundle.csv_filename,
        csv_content=bundle.csv_content,
    )
