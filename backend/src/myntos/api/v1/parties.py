"""Customers and suppliers.

Master data, not bookkeeping: creating a customer changes nothing in the
ledger, which is why it needs only :attr:`Permission.LEDGER_WRITE` and why
there is an editing route at all. Posted vouchers reference a party, so the
number and the type stay fixed once created (see
:func:`myntos.domain.ledger.parties.update_party`).

There is no delete. A party referenced by a posted voucher cannot be removed
without either breaking the reference or rewriting history, and the party who
has never been used is harmless.
"""

from typing import Annotated

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import and_, or_, select

from myntos.api.deps import (
    FAKTURA_INTEGRATION,
    KEY_READ,
    CurrentCompany,
    DbSession,
    key_write,
)
from myntos.api.psd2_gate import parse_int_path_param
from myntos.core.clock import utc_now
from myntos.db.session import release_db_before_io
from myntos.domain.faktura.errors import InvalidRecurringInvoiceError
from myntos.domain.faktura.models import RecurringAutomationMode, RecurringInvoice
from myntos.domain.faktura.portal_errors import InvalidAutoPurringPlanError
from myntos.domain.faktura.portal_models import AutoPurringPlan
from myntos.domain.identity.access import Permission, has_permission, require_permission
from myntos.domain.identity.errors import PermissionDeniedError
from myntos.domain.identity.models import AgentApproval, AgentApprovalStatus
from myntos.domain.ledger import parties
from myntos.domain.ledger.errors import CompanyNotFoundError, InvalidOrgnrError
from myntos.domain.ledger.models import Company, Party, PartyType
from myntos.domain.parter import warnings as party_warnings
from myntos.domain.parter.warnings import (
    MAX_BATCH_PARTIES,
    CounterpartyCheckResult,
    RegisterStatus,
    WarningSeverity,
)

router = APIRouter(tags=["parter"])
_MAX_PG_INT32 = 2_147_483_647

_AGENT_AUTO_SEND_PARTY_GUARD_MSG = (
    "en API-nøkkel kan ikke endre en kunde som er knyttet til en aktiv fast faktura med "
    "automatisk utsending eller en ventende godkjenning for utsending; gjør endringen selv i Myntos"
)
_AGENT_AUTO_PURRING_PARTY_GUARD_MSG = (
    "en API-nøkkel kan ikke endre en kunde mens automatisk e-postutsending for purreplan er "
    "aktivert; gjør endringen selv i Myntos"
)


def _path_targets_customer_send(
    raw_path: str,
    *,
    company_id: int,
    linked_template_ids: frozenset[int],
) -> bool:
    """Return True when ``raw_path`` is a purreplan run or send route for a linked template.

    Parses integer segments via :func:`parse_int_path_param` so non-canonical segments
    (for example ``005`` or ``+5``) or stripped prefixes cannot bypass the guard.
    """
    parts = [p for p in raw_path.strip("/").split("/") if p]
    if len(parts) >= 2 and parts[0] == "api" and parts[1] == "v1":
        parts = parts[2:]
    if len(parts) < 4 or parts[0] != "companies":
        return False
    if parse_int_path_param(parts[1]) != company_id:
        return False
    tail = parts[2:]
    if tail == ["utsendelse", "purreplan", "kjor"]:
        return True
    if len(tail) == 3 and tail[0] == "faste-fakturaer" and tail[2] in {"automatisering", "kjor"}:
        tid = parse_int_path_param(tail[1])
        return tid is not None and tid in linked_template_ids
    return False


class PartyResponse(BaseModel):
    id: int
    party_type: PartyType
    party_id: str
    name: str
    orgnr: str | None
    address_line: str | None
    postal_code: str | None
    city: str | None
    country: str = "NO"
    email: str | None = None
    invoice_language: str | None = None
    default_buyer_reference: str | None = None
    default_order_reference: str | None = None
    reference_required: bool = False
    is_business: bool | None = None
    balance_account_id: int


class CreatePartyRequest(BaseModel):
    party_type: PartyType
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    # Up to 24 chars so pasted Norwegian VAT-number formats like
    # "NO 999 888 777 MVA" reach validate_orgnr instead of failing raw length
    # validation before normalisation.
    orgnr: str | None = Field(default=None, max_length=24)
    # Generated when omitted, so nobody has to invent a numbering scheme before
    # registering their first supplier.
    party_id: str | None = Field(default=None, max_length=64)
    address_line: str | None = Field(default=None, max_length=255)
    postal_code: str | None = Field(default=None, max_length=16)
    city: str | None = Field(default=None, max_length=128)
    country: str = Field(default="NO", max_length=8)
    email: str | None = Field(default=None, max_length=255)
    invoice_language: str | None = Field(default=None, max_length=8)
    # «Standard referanse»: copied onto a new invoice draft to this customer
    # that is created without a reference of its own.
    default_buyer_reference: str | None = Field(default=None, max_length=128)
    # «Standard bestillingsnummer (PO)»: a framework-agreement PO, copied
    # under the same rule.
    default_order_reference: str | None = Field(default=None, max_length=128)
    # «Krever referanse»: issue refuses an invoice to this customer that has
    # neither «Deres referanse» nor a PO number.
    reference_required: bool = False
    # Optional explicit B2B/private classification (True = business, False = private consumer,
    # None = unset). Customers with a Norwegian orgnr are always treated as businesses.
    is_business: bool | None = None


class UpdatePartyRequest(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    orgnr: str | None = Field(default=None, max_length=24)
    address_line: str | None = Field(default=None, max_length=255)
    postal_code: str | None = Field(default=None, max_length=16)
    city: str | None = Field(default=None, max_length=128)
    country: str | None = Field(default=None, max_length=8)
    email: str | None = Field(default=None, max_length=255)
    invoice_language: str | None = Field(default=None, max_length=8)
    # Both changed only when present in the body, like ``invoice_language``,
    # so a caller that predates them does not wipe them on every edit.
    default_buyer_reference: str | None = Field(default=None, max_length=128)
    default_order_reference: str | None = Field(default=None, max_length=128)
    reference_required: bool | None = None
    is_business: bool | None = None


def _party_response(party: Party) -> PartyResponse:
    return PartyResponse(
        id=party.id,
        party_type=party.party_type,
        party_id=party.party_id,
        name=party.name,
        orgnr=party.orgnr,
        address_line=party.address_line,
        postal_code=party.postal_code,
        city=party.city,
        country=party.country,
        email=party.email,
        invoice_language=party.invoice_language,
        default_buyer_reference=party.default_buyer_reference,
        default_order_reference=party.default_order_reference,
        reference_required=party.reference_required,
        is_business=party.is_business,
        balance_account_id=party.balance_account_id,
    )


@router.get("/companies/{company_id}/parties", openapi_extra=KEY_READ | FAKTURA_INTEGRATION)
async def list_parties(
    context: CurrentCompany,
    db: DbSession,
    party_type: PartyType | None = None,
    sok: Annotated[str | None, Query(max_length=120)] = None,
    orgnr: Annotated[str | None, Query(max_length=24)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[PartyResponse]:
    """The company's customers and suppliers, by type and then by name.

    A party is who the company trades with: a customer (``kunde``) an invoice is
    addressed to, or a supplier (``leverandor``) a payment went to. It is master
    data rather than bookkeeping, and SAF-T exports it as the customer and
    supplier ledgers (kunde- og leverandørreskontro).

    Optional query filters: ``party_type`` (``kunde`` or ``leverandor``),
    ``sok`` (case-insensitive search across name, party number, orgnr, city,
    and email), ``orgnr`` (exact 9-digit Norwegian orgnr match, ignoring spaces),
    and optional pagination via ``limit`` (1-500) and ``offset``.

    Two numbers, and they are easy to mix up. ``id`` is the one the API takes
    back: it is what ``party_id`` means on an invoice and in
    ``…/faktura/neste-nummer``. ``party_id`` here is the number the person knows
    the party by, generated from 10000 for customers and 20000 for suppliers.

    A party carries no bank account number. Roles with ``ledger:read`` see both
    customers and suppliers; roles with only ``customers:read`` (such as
    ``tilbud``) see customers (``kunde``) only.
    """
    effective_type = party_type
    is_integration_key = context.agent_key is not None and context.agent_key.is_integration
    if is_integration_key or not has_permission(context.membership.role, Permission.LEDGER_READ):
        require_permission(context.membership.role, Permission.CUSTOMERS_READ)
        if party_type is PartyType.LEVERANDOR:
            raise PermissionDeniedError("role lacks permission to read suppliers")
        effective_type = PartyType.KUNDE
    found = await parties.list_parties(
        db,
        company=context.company,
        party_type=effective_type,
        search=sok,
        orgnr=orgnr,
        limit=limit,
        offset=offset,
    )
    return [_party_response(party) for party in found]


@router.get("/companies/{company_id}/parties/{party_pk}", openapi_extra=KEY_READ)
async def get_party(
    party_pk: int,
    context: CurrentCompany,
    db: DbSession,
) -> PartyResponse:
    """Fetch one customer (``kunde``) or supplier (``leverandor``) by its API ``id``.

    Returns the party's name, ``party_type``, human-facing ``party_id`` number,
    ``orgnr``, postal address, two-letter ISO ``country`` code, optional billing
    ``email``, default ``invoice_language``, the customer's standing invoice
    reference and PO number (``default_buyer_reference``, ``default_order_reference``)
    and whether its invoices must carry one
    (``reference_required``), and ledger balance account id. Refusals: 404
    ``party_not_found`` when unknown or belonging to another company. Needs
    ``ledger:read`` (or ``customers:read`` for customers).
    """
    can_read_books = has_permission(context.membership.role, Permission.LEDGER_READ)
    if not can_read_books:
        require_permission(context.membership.role, Permission.CUSTOMERS_READ)
    party = await parties.get_party(db, company=context.company, party_pk=party_pk)
    if not can_read_books and party.party_type is not PartyType.KUNDE:
        raise PermissionDeniedError("role lacks permission to read suppliers")
    return _party_response(party)


@router.post(
    "/companies/{company_id}/parties",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("legge til en kunde eller leverandør") | FAKTURA_INTEGRATION,
)
async def create_party(
    payload: CreatePartyRequest, context: CurrentCompany, db: DbSession
) -> PartyResponse:
    """Register a customer (``kunde``) or a supplier (``leverandor``).

    Changes nothing in the ledger. ``name`` is required. ``orgnr``, the
    nine-digit Norwegian organisasjonsnummer, is optional, since private persons
    and foreign companies have none, but its check digit is verified when given.
    ``party_id``, the number the person will know the party by, is generated
    when omitted: from 10000 for customers and from 20000 for suppliers.

    The type and that number can never be changed afterwards, because posted
    vouchers and SAF-T exports refer to them, and there is no delete. Look in
    ``GET …/parties`` first so the same customer is not registered twice. A
    customer an invoice will be addressed to needs an orgnr or an address
    (``address_line`` or ``postal_code``), or the invoice cannot be issued
    (bokføringsforskriften § 5-1-2).

    Optional invoicing settings for a customer: ``email`` (billing e-mail used
    as the default recipient for invoices, quotes, recurring templates, and
    automatic reminders; also filled in automatically on the first successful
    document e-mail when blank), ``default_buyer_reference``
    («Deres referanse», EN 16931 BT-10) and ``default_order_reference`` (the
    customer's standing purchase order number, BT-13) are copied onto new
    invoice drafts that are created without a reference, and
    ``reference_required=true`` makes
    issue refuse an invoice to the customer that has neither
    ``buyer_reference`` nor ``order_reference``. Use them for buyers whose
    accounts payable rejects invoices without their reference or PO number.
    Neither changes an invoice that is already issued.

    Refusals: 409 ``duplicate_party`` when that ``party_id`` is already taken for
    this type (leave it out and one is generated); 422 ``invalid_orgnr`` when
    the number's check digit is wrong (look it up in Enhetsregisteret, or leave
    it out); 422 ``invalid_country_code`` when ``country`` is not a two-letter
    ISO 3166-1 alpha-2 code; 422 ``invalid_email`` when ``email`` is malformed;
    422 ``invalid_language`` when ``invoice_language`` is neither ``"nb"`` nor
    ``"en"``.
    """
    is_integration_key = context.agent_key is not None and context.agent_key.is_integration
    if is_integration_key or not has_permission(context.membership.role, Permission.LEDGER_WRITE):
        require_permission(context.membership.role, Permission.CUSTOMERS_WRITE)
        if payload.party_type is not PartyType.KUNDE:
            raise PermissionDeniedError("role lacks permission to create suppliers")
    party = await parties.create_party(
        db,
        company=context.company,
        party_type=payload.party_type,
        name=payload.name,
        orgnr=payload.orgnr,
        party_id=payload.party_id,
        address_line=payload.address_line,
        postal_code=payload.postal_code,
        city=payload.city,
        country=payload.country,
        email=payload.email,
        invoice_language=payload.invoice_language,
        default_buyer_reference=payload.default_buyer_reference,
        default_order_reference=payload.default_order_reference,
        reference_required=payload.reference_required,
        is_business=payload.is_business,
    )
    return _party_response(party)


@router.patch(
    "/companies/{company_id}/parties/{party_pk}",
    openapi_extra=key_write("endre en kunde eller leverandør"),
)
async def update_party(
    party_pk: int, payload: UpdatePartyRequest, context: CurrentCompany, db: DbSession
) -> PartyResponse:
    """Correct a customer's or supplier's name, orgnr, address, country, email, and language.

    Replaces ``name``, ``orgnr``, ``address_line``, ``postal_code`` and ``city``:
    any of those left out is cleared, not kept. ``country``, ``email``,
    ``invoice_language``, ``default_buyer_reference``,
    ``default_order_reference`` and ``reference_required`` are updated only
    when included in the request body so existing callers that
    omit them do not wipe them. Changing them affects new drafts and later
    issues only, never an invoice already issued. Read the party from
    ``GET …/parties`` first and send back the values that are not changing.
    The type and the number (``party_id``) cannot be changed, because posted
    vouchers and SAF-T exports refer to them.

    An issued invoice keeps the buyer details it was issued with, for good. A
    draft copies the customer's details when it is saved with that customer, so
    a draft saved before this change shows the old ones until it is saved again
    with ``party_id``.

    Refusals: 404 ``party_not_found`` when the id is not one of this company's
    parties; 422 ``invalid_orgnr`` when the number's check digit is wrong; 422
    ``invalid_country_code`` when ``country`` is not a two-letter ISO code; 422
    ``invalid_email`` when ``email`` is malformed; 422 ``invalid_language`` when
    ``invoice_language`` is unsupported; 422 ``invalid_recurring_invoice`` when
    an AI agent key tries to edit a customer linked to an active ``auto_send``
    recurring invoice or pending send approval.
    """
    can_write_books = has_permission(context.membership.role, Permission.LEDGER_WRITE)
    existing: Party | None = None
    if not can_write_books:
        require_permission(context.membership.role, Permission.CUSTOMERS_WRITE)
        existing = await parties.get_party(db, company=context.company, party_pk=party_pk)
        if existing.party_type is not PartyType.KUNDE:
            raise PermissionDeniedError("role lacks permission to update suppliers")
    if context.agent_key is not None:
        if existing is None:
            existing = await parties.get_party(db, company=context.company, party_pk=party_pk)
        if existing.party_type is PartyType.KUNDE:
            # Canonical lock order: Company (FOR NO KEY UPDATE) -> RecurringInvoice (ASC)
            # -> AutoPurringPlan. Locking Company first prevents 0-row AutoPurringPlan races
            # with concurrent PUT /utsendelse/purreplan, while key_share=True avoids AB-BA
            # deadlocks with PostgreSQL FOR KEY SHARE locks from concurrent SalesDocument
            # INSERTs after RecurringInvoice locks in recurring/runner.py. Filtering
            # closed_at IS NULL refuses edits if the company closed concurrently.
            locked_company = await db.scalar(
                select(Company.id)
                .where(Company.id == context.company.id, Company.closed_at.is_(None))
                .with_for_update(key_share=True)
            )
            if locked_company is None:
                raise CompanyNotFoundError("finner ikke selskapet")
            linked_templates = list(
                await db.scalars(
                    select(RecurringInvoice)
                    .where(
                        RecurringInvoice.company_id == context.company.id,
                        RecurringInvoice.party_id == existing.id,
                    )
                    .order_by(RecurringInvoice.id.asc())
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            )
            if any(
                tpl.automation_mode == RecurringAutomationMode.AUTO_SEND.value
                for tpl in linked_templates
            ):
                raise InvalidRecurringInvoiceError(_AGENT_AUTO_SEND_PARTY_GUARD_MSG)
            auto_purring_plan = await db.scalar(
                select(AutoPurringPlan)
                .where(AutoPurringPlan.company_id == context.company.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if auto_purring_plan is not None and auto_purring_plan.auto_email_via_eea:
                raise InvalidAutoPurringPlanError(_AGENT_AUTO_PURRING_PARTY_GUARD_MSG)
            linked_template_ids = frozenset(tpl.id for tpl in linked_templates)
            active_paths = await db.scalars(
                select(AgentApproval.path).where(
                    AgentApproval.company_id == context.company.id,
                    or_(
                        AgentApproval.status == AgentApprovalStatus.RUNNING,
                        and_(
                            AgentApproval.status == AgentApprovalStatus.PENDING,
                            AgentApproval.expires_at > utc_now(),
                        ),
                    ),
                )
            )
            if any(
                _path_targets_customer_send(
                    raw_path,
                    company_id=context.company.id,
                    linked_template_ids=linked_template_ids,
                )
                for raw_path in active_paths
            ):
                raise InvalidRecurringInvoiceError(_AGENT_AUTO_SEND_PARTY_GUARD_MSG)
    party = await parties.update_party(
        db,
        company=context.company,
        party_pk=party_pk,
        name=payload.name,
        orgnr=payload.orgnr,
        address_line=payload.address_line,
        postal_code=payload.postal_code,
        city=payload.city,
        country=payload.country,
        update_country="country" in payload.model_fields_set and payload.country is not None,
        email=payload.email,
        update_email="email" in payload.model_fields_set,
        invoice_language=payload.invoice_language,
        update_invoice_language="invoice_language" in payload.model_fields_set,
        default_buyer_reference=payload.default_buyer_reference,
        update_default_buyer_reference="default_buyer_reference" in payload.model_fields_set,
        default_order_reference=payload.default_order_reference,
        update_default_order_reference="default_order_reference" in payload.model_fields_set,
        reference_required=payload.reference_required,
        is_business=payload.is_business,
        update_is_business="is_business" in payload.model_fields_set,
    )
    return _party_response(party)


# --- Enhetsregisteret & MVA counterparty register warnings (Tier 3 #39) ----------


class RegisterWarningItem(BaseModel):
    code: str
    severity: WarningSeverity
    title: str
    message: str


class RegisterCheckItemResponse(BaseModel):
    party_pk: int | None
    party_name: str | None
    party_type: PartyType | None
    orgnr: str | None
    checked: bool
    register_status: RegisterStatus
    registered_name: str | None
    organisation_form: str | None
    registered_in_vat_register: bool | None
    bankrupt: bool | None
    under_liquidation: bool | None
    under_forced_liquidation: bool | None
    deleted_on: str | None
    unavailable_message: str | None
    warnings: list[RegisterWarningItem]


class RegisterCheckResponse(RegisterCheckItemResponse):
    company_id: int


class BatchRegisterCheckRequest(BaseModel):
    party_ids: list[int] = Field(min_length=1, max_length=MAX_BATCH_PARTIES)
    med_mva: bool = False


class BatchRegisterCheckResponse(BaseModel):
    company_id: int
    checked_count: int
    warning_count: int
    unavailable_count: int
    results: list[RegisterCheckItemResponse]


def _check_item(result: CounterpartyCheckResult) -> RegisterCheckItemResponse:
    return RegisterCheckItemResponse(
        party_pk=result.party_pk,
        party_name=result.party_name,
        party_type=result.party_type,
        orgnr=result.orgnr,
        checked=result.checked,
        register_status=result.register_status,
        registered_name=result.registered_name,
        organisation_form=result.organisation_form,
        registered_in_vat_register=result.registered_in_vat_register,
        bankrupt=result.bankrupt,
        under_liquidation=result.under_liquidation,
        under_forced_liquidation=result.under_forced_liquidation,
        deleted_on=result.deleted_on,
        unavailable_message=result.unavailable_message,
        warnings=[
            RegisterWarningItem(
                code=w.code,
                severity=w.severity,
                title=w.title,
                message=w.message,
            )
            for w in result.warnings
        ],
    )


@router.get("/companies/{company_id}/parter/registerkontroll", openapi_extra=KEY_READ)
async def check_party_register(
    context: CurrentCompany,
    db: DbSession,
    orgnr: Annotated[str | None, Query(max_length=64)] = None,
    party_pk: int | None = None,
    med_mva: bool = False,
) -> RegisterCheckResponse:
    """Check one customer, supplier, or organisasjonsnummer in Brønnøysundregistrene.

    Non-blocking free register and VAT compliance check (registerkontroll).
    Pass either ``party_pk`` (one of this company's registered parties) or a
    9-digit Norwegian ``orgnr``. Flags bankruptcy (``konkurs``), forced or
    voluntary liquidation (``under_tvangsavvikling``, ``under_avvikling``),
    deleted entities (``slettet``), unknown numbers (``ikke_funnet``), and
    suppliers charging VAT without being registered in Merverdiavgiftsregisteret
    (``ikke_mva_registrert`` when ``med_mva=true`` or the supplier has posted
    input VAT lines, guarding against loss of VAT deduction under mval. § 8-1).

    If Enhetsregisteret is unreachable, answers 200 with ``checked=false`` and
    ``register_status="utilgjengelig"`` instead of failing. Open to every role
    with ``ledger:read`` (including ``revisor`` and ``viewer``).

    Refusals: 404 ``party_not_found`` when ``party_pk`` does not belong to this
    company; 422 ``invalid_orgnr`` when neither parameter is given or the orgnr
    fails the mod-11 check digit.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company_id = context.company.id
    if party_pk is None and not (orgnr and orgnr.strip()):
        raise InvalidOrgnrError("oppgi enten organisasjonsnummer (orgnr) eller party_pk")
    if party_pk is not None:
        result = await party_warnings.check_party(
            db,
            company=context.company,
            party_pk=party_pk,
            charges_vat=med_mva,
        )
    else:
        assert orgnr is not None  # noqa: S101
        await release_db_before_io(db)
        result = await party_warnings.check_orgnr(orgnr, charges_vat=med_mva)
    item = _check_item(result)
    return RegisterCheckResponse(company_id=company_id, **item.model_dump())


@router.post("/companies/{company_id}/parter/registerkontroll", openapi_extra=KEY_READ)
async def check_parties_register_batch(
    payload: BatchRegisterCheckRequest,
    context: CurrentCompany,
    db: DbSession,
) -> BatchRegisterCheckResponse:
    """Batch-check up to 50 of this company's parties against Enhetsregisteret.

    Read-only and non-blocking: looks up each party's organisasjonsnummer in
    Brønnøysundregistrene (with short in-process caching and graceful fallback
    if the register is unreachable) and returns warnings per party for
    bankruptcy, liquidation, deletion, and non-VAT-registered suppliers.

    Parties without an ``orgnr`` (private persons or foreign businesses) are
    returned with ``register_status="mangler_orgnr"`` and zero warnings. Party
    ids belonging to another company are ignored. Set ``med_mva=true`` to check
    all listed suppliers as VAT-charging; otherwise suppliers with posted input
    VAT lines in the company's ledger are checked automatically.

    Open to every role with ``ledger:read`` (including ``revisor`` and
    ``viewer``). Refusals: 422 when ``party_ids`` is empty or exceeds 50 items.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company_id = context.company.id
    summary = await party_warnings.check_parties_batch(
        db,
        company=context.company,
        party_ids=payload.party_ids,
        charges_vat=payload.med_mva,
    )
    return BatchRegisterCheckResponse(
        company_id=company_id,
        checked_count=summary.checked_count,
        warning_count=summary.warning_count,
        unavailable_count=summary.unavailable_count,
        results=[_check_item(item) for item in summary.results],
    )
