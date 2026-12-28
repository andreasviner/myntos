"""Companies: the bookkeeping-obligated entities inside an organization.

An organization is the account and the tenant; a company is a set of books with
an orgnr. A sole trader has one of each, an accounting firm has one
organization and many companies. Nothing here is reachable without a membership
in the owning organization, and a company belonging to someone else's
organization answers 404 rather than 403.

Creating a company also seeds its kontoplan, VAT codes and first financial year
(see :func:`myntos.domain.ledger.service.create_company` for why that happens
here rather than lazily).

Creating one says nothing about *whose* company it is. ``POST
/companies/{id}/bekreft`` is the step that settles that: the caller's ID-porten
login is spent on Altinn's list of parties they may act for, and only an orgnr
on that list may be confirmed. When somebody else has confirmed the orgnr
already, the first attempt gets ``company_already_claimed``, and the person
chooses between asking for access there and confirming anyway
(``even_if_claimed``).
"""

import contextlib
from typing import Literal

from fastapi import APIRouter, Query, Request, status
from pydantic import BaseModel

from myntos import ext
from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentSession,
    CurrentUser,
    DbSession,
    OutgoingMail,
    Storage,
    can_see_psd2,
)
from myntos.api.v1.companies_schemas import (
    BankAccountResponse,
    CompanyLogoItemResponse,
    CompanyLogosResponse,
    CompanySetupResponse,
    CompanySetupStepResponse,
    ConfirmCompanyRequest,
    CreateCompanyRequest,
    UpdateCompanyRequest,
)
from myntos.api.v1.companies_schemas import (
    CompanyResponse as CompanyResponse,
)
from myntos.api.v1.skatt import authorized_parties_for
from myntos.auth.company_2fa import non_2fa_compliant_company_ids
from myntos.auth.idporten import client as idporten_client
from myntos.auth.idporten import vault as idporten_vault
from myntos.core.clock import as_utc, oslo_today
from myntos.core.config import get_settings
from myntos.domain.bank import service as bank_service
from myntos.domain.data_sharing import service as data_sharing_service
from myntos.domain.data_sharing.models import DataSharingLevel
from myntos.domain.faktura import kid as faktura_kid
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.access import (
    Permission,
    has_permission,
    permissions_for,
    require_permission,
)
from myntos.domain.identity.models import CompanyMembership
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger import setup as setup_service
from myntos.domain.ledger.demo_company_seed import seed_test_company_sample_data
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.mottak import service as mottak_service
from myntos.integrations import ademico, open_banking
from myntos.integrations.altinn.authorized_parties import flatten
from myntos.integrations.brreg import BrregError

router = APIRouter(tags=["companies"])


def _setup_capabilities() -> setup_service.SetupDeploymentCapabilities:
    """Resolve which optional integrations are enabled in this deployment."""
    # Imported lazily to avoid circular import because systembruker.py reuses
    # ``_refresh`` from this module.
    from myntos.api.v1.systembruker import is_systemuser_available

    settings = get_settings()
    return setup_service.SetupDeploymentCapabilities(
        idporten_available=idporten_client.is_configured(settings)
        and idporten_vault.is_configured(settings),
        peppol_available=ademico.is_configured(),
        systemuser_available=is_systemuser_available(settings),
        open_banking_available=any(p.configured for p in open_banking.list_provider_statuses()),
    )


def _company_response(
    company: Company,
    membership: CompanyMembership,
    *,
    unbooked_incoming_count: int = 0,
    first_financial_year: int | None = None,
    setup_pending_steps: list[str] | None = None,
    connected_bank_names: tuple[dict[int, str], dict[str, str]] | None = None,
    books_accessible: bool = True,
) -> CompanyResponse:
    can_read_books = books_accessible and has_permission(membership.role, Permission.LEDGER_READ)
    can_read_invoices = can_read_books or (
        books_accessible and has_permission(membership.role, Permission.INVOICES_READ)
    )
    can_read_sales_tax = can_read_books or (
        books_accessible and has_permission(membership.role, Permission.QUOTES_READ)
    )
    can_manage = books_accessible and has_permission(
        membership.role, Permission.ORGANIZATION_MANAGE
    )
    return CompanyResponse(
        id=company.id,
        organization_id=company.organization_id,
        orgnr=company.orgnr,
        is_private=company.is_private,
        is_test=bool(getattr(company, "is_test", False)),
        name=company.name,
        address_line=company.address_line,
        postal_code=company.postal_code,
        city=company.city,
        currency_code=company.currency_code,
        vat_registered=company.vat_registered if can_read_sales_tax else False,
        vat_registered_from=company.vat_registered_from if can_read_sales_tax else None,
        vat_registered_until=company.vat_registered_until if can_read_sales_tax else None,
        in_foretaksregisteret=company.in_foretaksregisteret if can_read_sales_tax else False,
        organisation_form=company.organisation_form,
        # Sorted here rather than trusted from the relationship: the collection
        # is ordered on load, and a row added or promoted in this same request
        # sits wherever it was appended. The interface reads "the first one" as
        # "the one invoices go to", so the order has to be a fact rather than a
        # coincidence of when the flush happened. Redacted for zero-books roles
        # (e.g. ``ansatt``, ``tilbud``) so company bank accounts never leak outside
        # books/invoicing. For sales-only ``faktura``, omit PSD2 bank_name and
        # ledger_account_number so zero banking/ledger internals are exposed.
        bank_accounts=(
            [
                BankAccountResponse(
                    id=account.id,
                    account=account.account,
                    account_kind=getattr(account, "account_kind", "norsk_bank") or "norsk_bank",
                    label=account.label,
                    bank_name=(
                        bank_service.resolve_connected_bank_name(
                            account.id, account.account, connected_bank_names
                        )
                        if can_read_books
                        else None
                    ),
                    iban=account.iban,
                    bic=account.bic,
                    currency=getattr(account, "currency", "NOK") or "NOK",
                    ledger_account_number=(
                        getattr(account, "ledger_account_number", None) if can_read_books else None
                    ),
                    is_primary=account.is_primary,
                    ocr_enabled=bool(getattr(account, "ocr_enabled", False)),
                    ocr_kid_format=faktura_kid.config_from_bank_account(account).kid_format,
                    ocr_kid_length=faktura_kid.config_from_bank_account(account).kid_length,
                    ocr_kid_modulus=faktura_kid.config_from_bank_account(account).modulus,
                )
                for account in sorted(
                    company.bank_accounts, key=lambda account: (not account.is_primary, account.id)
                )
            ]
            if can_read_invoices
            else []
        ),
        ki_enabled=company.ki_enabled,
        agent_access_enabled=company.agent_access_enabled,
        data_sharing=(
            data_sharing_service.level_of(company) if can_read_books else DataSharingLevel.NONE
        ),
        industry_code=company.industry_code if can_read_books else None,
        industry_description=company.industry_description if can_read_books else None,
        website=company.website,
        phone=company.phone,
        email=company.email,
        parent_orgnr=company.parent_orgnr if can_read_books else None,
        register_synced_at=(
            None
            if not can_read_books or company.register_synced_at is None
            else as_utc(company.register_synced_at)
        ),
        verified=company.is_verified,
        # Through as_utc, because SQLite hands back a naive datetime while
        # PostgreSQL hands back an aware one, and the same row would otherwise
        # serialise with a trailing "Z" on the response that wrote it and
        # without one on every response that read it back.
        verified_at=None if company.verified_at is None else as_utc(company.verified_at),
        plan=company.plan,
        wound_up_on=company.wound_up_on if can_read_books else None,
        first_financial_year=first_financial_year if can_read_books else None,
        has_logo=company.logo_storage_key is not None,
        logo_version=logo_service.logo_version(company),
        logo_layout=logo_service.logo_layout_of(company),
        invoice_pdf_style=faktura_service.company_pdf_style_of(company),
        invoice_email_style=faktura_service.company_email_style_of(company),
        email_logo_layout=logo_service.email_logo_layout_of(company),
        invoice_bcc_email=company.invoice_bcc_email if can_read_invoices else None,
        recurring_default_channel=_recurring_channel_of(company),
        recurring_setup_completed=(
            company.is_recurring_setup_complete if can_read_invoices else False
        ),
        recurring_setup_completed_at=(
            None
            if not can_read_invoices or company.recurring_setup_completed_at is None
            else as_utc(company.recurring_setup_completed_at)
        ),
        unbooked_incoming_count=unbooked_incoming_count if can_read_books else 0,
        setup_pending_steps=list(setup_pending_steps or []) if can_manage else [],
        role=membership.role.value,
        permissions=sorted(permission.value for permission in permissions_for(membership.role)),
    )


async def _company_response_with_counts(
    db: DbSession,
    company: Company,
    membership: CompanyMembership,
    *,
    include_psd2: bool = True,
) -> CompanyResponse:
    """Build a single ``CompanyResponse`` including Mottatt count, start year, and setup steps."""
    can_read_books = has_permission(membership.role, Permission.LEDGER_READ)
    unbooked_incoming_count = (
        (await mottak_service.count_unbooked_incoming(db, company_id=company.id)).total
        if can_read_books
        else 0
    )
    first_financial_year = (
        await ledger_service.first_financial_year_for(db, company.id) if can_read_books else None
    )
    setup_pending_map = await setup_service.pending_setup_steps_by_company(
        db,
        [(company, membership)],
        capabilities=_setup_capabilities(),
        include_psd2=include_psd2,
    )
    bank_names_map = (
        await bank_service.connected_bank_names_by_company(db, [company.id])
        if can_read_books and include_psd2
        else {}
    )
    return _company_response(
        company,
        membership,
        unbooked_incoming_count=unbooked_incoming_count,
        first_financial_year=first_financial_year,
        setup_pending_steps=setup_pending_map.get(company.id, []),
        connected_bank_names=bank_names_map.get(company.id),
    )


@router.get("/companies")
async def list_companies(
    user: CurrentUser, session: CurrentSession, db: DbSession
) -> list[CompanyResponse]:
    """Every set of books (selskap) the signed-in caller has access to.

    Returns each company's metadata (``orgnr``, ``name``, VAT status, bank
    accounts, KI settings, ``first_financial_year``,
    ``unbooked_incoming_count``, and ``setup_pending_steps``) together with the
    caller's role and exact backend ``permissions`` list for that company.
    Browser sessions only; API keys are scoped to a single company and call
    ``GET /api/v1/agent/me`` instead.
    """
    companies = await ledger_service.list_companies(db, user_id=user.id)
    locked_2fa_ids = await non_2fa_compliant_company_ids(db, companies, user, session=session)
    accessible_companies = [
        (company, membership)
        for company, membership in companies
        if company.id not in locked_2fa_ids
    ]
    readable_ids = [
        company.id
        for company, membership in accessible_companies
        if has_permission(membership.role, Permission.LEDGER_READ)
    ]
    incoming_counts = await mottak_service.count_unbooked_incoming_by_company(db, readable_ids)
    first_years = await ledger_service.first_financial_years_by_company(db, readable_ids)
    setup_pending_map = await setup_service.pending_setup_steps_by_company(
        db,
        accessible_companies,
        capabilities=_setup_capabilities(),
    )
    bank_names_map = await bank_service.connected_bank_names_by_company(db, readable_ids)
    return [
        _company_response(
            company,
            membership,
            unbooked_incoming_count=incoming_counts.get(company.id, 0),
            first_financial_year=first_years.get(company.id),
            setup_pending_steps=setup_pending_map.get(company.id, []),
            connected_bank_names=bank_names_map.get(company.id),
            books_accessible=company.id not in locked_2fa_ids,
        )
        for company, membership in companies
    ]


_MAX_LOGO_BATCH_IDS = 50


def _recurring_channel_of(
    company: Company,
) -> Literal["auto", "ehf", "epost", "ehf_og_epost", "ingen"]:
    raw = (getattr(company, "recurring_default_channel", None) or "auto").strip()
    if raw == "ehf":
        return "ehf"
    if raw == "epost":
        return "epost"
    if raw == "ehf_og_epost":
        return "ehf_og_epost"
    if raw == "ingen":
        return "ingen"
    return "auto"


def _parse_company_ids_param(raw: str | None) -> set[int] | None:
    if raw is None or not raw.strip():
        return None
    parsed: set[int] = set()
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        if cleaned.isdigit():
            value = int(cleaned)
            if value > 0:
                parsed.add(value)
                if len(parsed) >= _MAX_LOGO_BATCH_IDS:
                    break
    return parsed


@router.get("/companies/logos")
async def list_company_logos(
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    company_ids: str | None = Query(
        default=None,
        max_length=512,
        description=(
            "Optional comma-separated company IDs (up to 50) to fetch logos for. "
            "IDs the signed-in caller does not hold an active membership on, closed "
            "companies, and companies without a logo are silently omitted."
        ),
    ),
) -> CompanyLogosResponse:
    """Logos for the signed-in caller's companies, for the multi-company selector.

    Registered before ``/companies/{company_id}`` so the literal ``logos``
    segment never collides with the integer company id parameter. Returns base64
    data URLs of normalised JPEG logos strictly for active companies where the
    caller holds a ``CompanyMembership`` (including zero-books employee roles,
    since a company's logo is non-financial branding). Closed companies and
    other users' company IDs are never returned or acknowledged.

    Browser sessions only; API keys are scoped to a single company and receive
    403 ``not_for_agent_keys`` here.
    """
    pairs = await ledger_service.list_companies(db, user_id=user.id)
    requested = _parse_company_ids_param(company_ids)
    selected = [
        company
        for company, _membership in pairs
        if company.logo_storage_key is not None and (requested is None or company.id in requested)
    ][:_MAX_LOGO_BATCH_IDS]
    loaded = await logo_service.load_company_logos_batch(storage, companies=selected)
    return CompanyLogosResponse(
        logos=[
            CompanyLogoItemResponse(
                company_id=item.company_id,
                logo_version=item.logo_version,
                content_type=item.content_type,
                data_url=item.data_url,
            )
            for item in loaded
        ]
    )


@router.post("/companies", status_code=status.HTTP_201_CREATED)
async def create_company(
    payload: CreateCompanyRequest,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    mailer: OutgoingMail,
) -> CompanyResponse:
    """Set up a new company's, private individual's, or test company's books.

    Seeds the NS 4102 chart of accounts, VAT codes, first financial year, and
    optional primary bank account, then best-effort enriches register fields
    from Brønnøysundregistrene when a 9-digit ``orgnr`` is provided. Omit
    ``orgnr`` (or pass ``is_private=true`` / ``organisation_form="PRIVAT"``)
    with ``name`` and ``address_line`` to create a private-person profile
    without VAT or orgnr. Pass ``is_test=true`` to create an isolated practice
    test company (*testforetak*) with a synthetic ``999xxxxxx`` orgnr and hard
    blocks on all external sends/filings; set ``seed_sample_data=true`` as well
    to pre-fill synthetic customers, a supplier, products, sample vouchers, and
    editable invoice drafts. Requires ``organization:manage``. Refusals: 409
    ``duplicate_company``, ``company_orgnr_required``, ``test_company_limit``,
    or ``test_company_forbidden``; 422 ``invalid_orgnr``,
    ``private_address_required``, or ``invalid_bank_account``.
    """
    membership = await identity_service.get_membership(
        db, organization_id=payload.organization_id, user_id=user.id
    )
    # Adding a set of books is an administrative act, not a bookkeeping one:
    # it changes what the organization is responsible for reporting.
    require_permission(membership.role, Permission.ORGANIZATION_MANAGE)

    raw_billing_email = (payload.billing_email or "").strip()
    validated_billing_email = (
        identity_service.validate_email_address(raw_billing_email) if raw_billing_email else None
    )
    creation_options = ext.CompanyCreationOptions(
        plan=payload.plan,
        billing_interval=payload.billing_interval,
        terms_accepted=payload.terms_accepted,
        billing_email=validated_billing_email,
        is_test=payload.is_test,
    )
    ext.validate_company_creation(options=creation_options)

    first_year = payload.first_financial_year or oslo_today().year
    company = await ledger_service.create_company(
        db,
        organization=membership.organization,
        # The creator owns the books they set up, and starts as the only person
        # who can open them. Everyone else is invited to this company by name.
        created_by_user_id=user.id,
        orgnr=payload.orgnr,
        is_private=payload.is_private,
        is_test=payload.is_test,
        name=payload.name,
        first_financial_year=first_year,
        address_line=payload.address_line,
        postal_code=payload.postal_code,
        city=payload.city,
        vat_registered=payload.vat_registered,
        in_foretaksregisteret=payload.in_foretaksregisteret,
        organisation_form=payload.organisation_form,
        bank_account=payload.bank_account,
    )
    if payload.is_test and payload.seed_sample_data:
        await seed_test_company_sample_data(
            db,
            company=company,
            user_id=user.id,
            financial_year=first_year,
        )
    await ext.on_company_created(
        db,
        company=company,
        user_id=user.id,
        user_email=user.email,
        options=creation_options,
        storage=storage,
        mailer=mailer,
    )
    # The organization is deliberately *not* renamed after these books, however
    # provisional its own name still is: an account wearing one of its
    # companies' names cannot be told apart, on screen, from one company's data
    # having appeared under another company's name. See the note where
    # ``adopt_name_if_placeholder`` used to be, in domain/identity/service.py.
    # Fill in everything else the register knows (næringskode, contact details,
    # the main unit a subunit belongs to) without the client having had to ask
    # for them. The signup form only ever looked up a name and an address, and
    # every field left empty here is one somebody types later, or does not.
    #
    # Best effort, like the confirmation: the books are set up either way, and a
    # slow Brønnøysund must not turn a completed signup into an error page.
    # The creator's own access, made by create_company: they own these books.
    created_for = await identity_service.get_company_membership(
        db, company_id=company.id, user_id=user.id
    )
    if company.has_orgnr and not company.is_test:
        with contextlib.suppress(BrregError):
            await _refresh(db, company, created_for)
    return await _company_response_with_counts(db, company, created_for)


@router.post("/companies/{company_id}/bekreft")
async def verify_company(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: ConfirmCompanyRequest | None = None,
) -> CompanyResponse:
    """Confirm, through Altinn, that these books belong to the caller.

    Creating a company proves nothing: anyone can type nine digits. This is the
    step that turns it into a claim, and the evidence is the same one a
    submission will later rest on: Altinn's own list of parties the person may
    act for, read from their ID-porten login.

    Three refusals, and each is a different thing for the interface to say:

    - **409 without a code**: no usable government login. The way out is the
      ID-porten button, not an error message.
    - **403 ``not_authorized_for_party``**: the login worked and Altinn does not
      list this orgnr. Rights are granted in Altinn, by the company, not here.
    - **409 ``company_already_claimed``**: another account confirmed this
      orgnr first. A warning, not a wall: the frontend asks the person whether
      to go on, and «Ja» sends the request again with ``even_if_claimed``,
      which confirms these books too. Both sets can then file for the company,
      which is why nobody gets the second without being asked. The other way
      forward is asking an administrator there for access.
    - **409 ``test_company_forbidden``**: test companies cannot be confirmed in
      Altinn.

    ``ORGANIZATION_MANAGE``, the same permission as creating a set of books:
    settling whose company this is is an administrative act, and the personal
    ID-porten login it rests on belongs to the person making it.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_non_test_company(context.company, feature="Eierskapsbekreftelse i Altinn")
    require_company_orgnr(context.company, feature="Eierskapsbekreftelse i Altinn")
    parties = await authorized_parties_for(db, user)
    # Subunits included, and flattened the same way the picker shows them: a
    # regnskapsfører engaged for one department holds rights on the subunit's
    # own orgnr, not on the main unit's.
    by_orgnr = {
        party.orgnr: party.party_id
        for party in flatten(parties)
        if party.is_usable and party.orgnr is not None
    }
    company = await ledger_service.confirm_company_ownership(
        db,
        company=context.company,
        user_id=user.id,
        authorized_parties=by_orgnr,
        even_if_claimed=payload is not None and payload.even_if_claimed,
    )
    # And bring the register's picture along with it. Confirming is the moment
    # somebody has just told us this company is theirs, which is exactly when a
    # stale address or a missing næringskode is worth fixing, and doing it here
    # means the ordinary path never leaves a company half-filled waiting for
    # somebody to press a second button.
    #
    # Best effort: the claim is established either way, and Brønnøysund being
    # slow is not a reason to refuse a confirmation that already succeeded.
    with contextlib.suppress(BrregError):
        await _refresh(db, company, context.membership)
    return await _company_response_with_counts(db, company, context.membership)


@router.get("/companies/{company_id}", openapi_extra=KEY_READ)
async def get_company(request: Request, context: CurrentCompany, db: DbSession) -> CompanyResponse:
    """One company's details, and what the caller may do with its books.

    A company (selskap) is one set of books for one Norwegian business, and it
    is what every other path under ``/companies/{company_id}/`` is about. This
    is its record as the Selskapet page shows it: the name, the
    organisasjonsnummer (``orgnr``, the nine digits Brønnøysundregistrene gives
    every business), the address, and the facts every invoice has to repeat
    about the seller:

    - ``vat_registered``, ``vat_registered_from`` and ``vat_registered_until``:
      whether the company is in Merverdiavgiftsregisteret ("mva-registrert"),
      from which day, and until which day (inclusive) if deregistered. An
      unregistered company may not charge VAT on its invoices after
      ``vat_registered_until``, while entries dated on or before it keep VAT.
    - ``in_foretaksregisteret``: whether every invoice must say
      "Foretaksregisteret" and give the head office address.
    - ``bank_accounts``: every kontonummer the company is paid into, eleven
      digits, the main one ("hovedkonto") first. Empty is the ordinary state of
      new books, and no invoice can be issued until there is one.
    - ``first_financial_year``: the earliest financial year open for these
      books in Myntos («Første regnskapsår i Myntos»), or null for roles
      without ``ledger:read``.

    ``verified`` says whether somebody has proved through Altinn, with their
    own ID-porten login, that they may act for this orgnr ("bekreftet").
    Bookkeeping works either way. The fields copied from Enhetsregisteret are
    as fresh as ``register_synced_at``; ``POST /companies/{company_id}/hent``
    refreshes them. ``role`` and ``permissions`` are the caller's own on these
    books: decide what to offer from ``permissions``, never from a role name.

    Readable by every role, and by a key with the ``read`` scope. Changing the
    details by hand, and any change to a kontonummer, is the person's to do in
    the app; no key may. A company the caller cannot open answers 404.
    """
    return await _company_response_with_counts(
        db,
        context.company,
        context.membership,
        include_psd2=can_see_psd2(request, context),
    )


def _setup_step_response(step: setup_service.CompanySetupStep) -> CompanySetupStepResponse:
    return CompanySetupStepResponse(
        code=step.code.value,
        title=step.title,
        description=step.description,
        completed=step.completed,
        status=step.status,
        status_note=step.status_note,
        href=step.href,
        action_label=step.action_label,
        required_permission=step.required_permission,
        can_complete=step.can_complete,
        info_href=step.info_href,
        info_label=step.info_label,
    )


@router.get(
    "/companies/{company_id}/oppsett",
    summary="Company account setup checklist and remaining onboarding steps",
    openapi_extra=KEY_READ,
)
async def get_company_setup(
    request: Request, context: CurrentCompany, db: DbSession
) -> CompanySetupResponse:
    """Return the guided account setup checklist («Oppsett») for this company.

    Lists each relevant setup step (bank account ``bankkonto``, business address
    ``adresse``, company logo ``firmalogo``, Altinn company verification
    ``bekreft_selskap``, Peppol EHF ``efaktura``, Altinn 3
    ``altinn_systembruker``, and live PSD2 ``bankintegrasjon``) with its
    completion state (``ferdig``, ``pagaar``, ``mangler``, or ``krever_plan``),
    a plain-language Norwegian explanation, and the exact app deep link to
    complete it, plus optional ``advanced_steps`` (such as recurring invoice
    setup ``faste_fakturaer``).

    Only steps whose backing integration is configured on this deployment are
    included. When Open Banking is configured, paying companies receive
    ``bankintegrasjon`` as an actionable step linking to
    ``/organisasjon/#bankintegrasjon``, while non-paying companies receive it with
    status ``krever_plan`` linking to ``/planer/`` (excluded from
    ``remaining_count`` and ``setup_pending_steps``). Synthetic ``999xxxxxx``
    sandbox companies and dissolved companies return an empty step list.

    Read-only and database-only (zero external network calls). Requires
    ``ledger:read``; zero-books employee roles (``ansatt``) receive 403
    ``permission_denied``. External AI agent keys without PSD2 read access
    receive the checklist without the ``bankintegrasjon`` step.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    status_obj = await setup_service.get_company_setup_status(
        db,
        company=context.company,
        membership=context.membership,
        capabilities=_setup_capabilities(),
        include_psd2=can_see_psd2(request, context),
    )
    return CompanySetupResponse(
        company_id=status_obj.company_id,
        paid_plan_active=status_obj.paid_plan_active,
        paid_plan_label=status_obj.paid_plan_label,
        bank_integration_available=status_obj.bank_integration_available,
        total_count=status_obj.total_count,
        completed_count=status_obj.completed_count,
        remaining_count=status_obj.remaining_count,
        actionable_remaining_count=status_obj.actionable_remaining_count,
        all_done=status_obj.all_done,
        steps=[_setup_step_response(step) for step in status_obj.steps],
        advanced_steps=[_setup_step_response(step) for step in status_obj.advanced_steps],
    )


@router.patch("/companies/{company_id}")
async def update_company(
    payload: UpdateCompanyRequest, context: CurrentCompany, db: DbSession
) -> CompanyResponse:
    """Correct the company's details, including what its invoices may claim.

    ``ORGANIZATION_MANAGE`` rather than ``LEDGER_WRITE``: whether the business is
    registered for VAT is not a bookkeeping entry, it is a statement about the
    entity that every future salgsdokument will repeat, and an ordinary member
    posting payments has no business changing it.

    Refusals (409): ``company_orgnr_locked`` when the orgnr is moved on a
    company somebody has confirmed, ``duplicate_company`` when the organization
    already keeps books under the number, and
    ``first_financial_year_closed_year``, ``first_financial_year_opening_exists``,
    ``first_financial_year_entries_exist`` or
    ``first_financial_year_change_blocked`` when ``first_financial_year``
    cannot safely move to the requested year.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    # Held before the update, which mutates the company in place. Comparing the
    # two normalised numbers afterwards is the only way to tell a real move from
    # a form resubmitting the same orgnr with spaces in it.
    was = context.company.orgnr
    email_sent = "email" in payload.model_fields_set
    raw_email = (payload.email or "").strip() if email_sent else ""
    validated_email = identity_service.validate_email_address(raw_email) if raw_email else None
    bcc_sent = "invoice_bcc_email" in payload.model_fields_set
    raw_bcc = (payload.invoice_bcc_email or "").strip() if bcc_sent else ""
    validated_bcc = identity_service.validate_email_address(raw_bcc) if raw_bcc else None
    company = await ledger_service.update_company_profile(
        db,
        company=context.company,
        orgnr=payload.orgnr,
        name=payload.name,
        address_line=payload.address_line,
        postal_code=payload.postal_code,
        city=payload.city,
        email=validated_email,
        clear_email=email_sent and validated_email is None,
        invoice_bcc_email=validated_bcc,
        clear_invoice_bcc_email=bcc_sent and validated_bcc is None,
        recurring_default_channel=payload.recurring_default_channel,
        complete_recurring_setup=payload.complete_recurring_setup,
        vat_registered=payload.vat_registered,
        in_foretaksregisteret=payload.in_foretaksregisteret,
        organisation_form=payload.organisation_form,
        ki_enabled=payload.ki_enabled,
        vat_registered_from=payload.vat_registered_from,
        clear_vat_registered_from=(
            "vat_registered_from" in payload.model_fields_set
            and payload.vat_registered_from is None
        ),
        vat_registered_until=payload.vat_registered_until,
        clear_vat_registered_until=(
            "vat_registered_until" in payload.model_fields_set
            and payload.vat_registered_until is None
        ),
    )
    if payload.first_financial_year is not None:
        await ledger_service.change_first_financial_year(
            db,
            company=company,
            new_year=payload.first_financial_year,
        )
    if company.has_orgnr and company.orgnr != was and not company.is_test:
        # The stored address, næringskode and contact details describe the orgnr
        # that was there a moment ago. Leaving them would be worse than never
        # having had them: they would read as this company's details while
        # belonging to a different one.
        #
        # Best effort, like every other refresh here: the correction has already
        # been made, and Brønnøysund being slow is not a reason to refuse it.
        with contextlib.suppress(BrregError):
            await _refresh(db, company, context.membership)
    return await _company_response_with_counts(db, company, context.membership)


class DataSharingRequest(BaseModel):
    level: DataSharingLevel


@router.put("/companies/{company_id}/datadeling")
async def set_data_sharing(
    payload: DataSharingRequest, context: CurrentCompany, db: DbSession
) -> CompanyResponse:
    """Choose what these books let Myntos use to make Myntos better.

    Four levels, each sharing everything the one before it does:

    - ``none``: nothing. The default, for every company.
    - ``usage``: which pages and features are used, how often, how long they
      take and what fails. Nothing from the books.
    - ``anonymised``: usage, and how Myntos's proposals for a bilag were
      corrected (the category, account and VAT code proposed against the ones
      chosen), with no names, organisation numbers, amounts, free text or
      documents.
    - ``everything``: the bilag (receipts and invoices) and everything entered
      about them, **as they are, not anonymised**: the names, addresses and
      amounts of customers, suppliers and employees included. Read by the
      people who build Myntos, kept in the EEA, and never used to train a
      model.

    ``organization:manage`` (owners and admins), as for the KI switch: it is a
    statement about the books, made by the people responsible for them, and it
    has to hold whoever is signed in. Never through a key: what leaves the
    books for Myntos's own use is the company's decision about its tools, not
    one its tools may make.

    Every change is logged with who made it. Lowering the level stops the use
    at once. Setting the level it already has changes nothing and logs
    nothing. Answers with the whole company, like every other change to it.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    company = await data_sharing_service.choose(
        db, context.company, payload.level, user_id=context.membership.user_id
    )
    return await _company_response_with_counts(db, company, context.membership)


# --- Sub-routers mounted onto the companies router --------------------------------

from myntos.api.v1.companies_bank import router as _bank_router  # noqa: E402
from myntos.api.v1.companies_register import _refresh  # noqa: E402
from myntos.api.v1.companies_register import router as _register_router  # noqa: E402

router.include_router(_register_router)
router.include_router(_bank_router)
