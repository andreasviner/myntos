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
from collections.abc import Sequence
from dataclasses import asdict
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Query, Request, status
from pydantic import BaseModel, Field, ValidationError

from myntos import ext
from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    OutgoingMail,
    Storage,
    can_see_psd2,
    key_write,
)
from myntos.api.v1.enhetsregisteret import RegisteredUnitResponse, RoleResponse
from myntos.api.v1.skatt import authorized_parties_for
from myntos.auth.idporten import client as idporten_client
from myntos.auth.idporten import vault as idporten_vault
from myntos.core.clock import as_utc, utc_now
from myntos.core.config import get_settings
from myntos.domain.data_sharing import service as data_sharing_service
from myntos.domain.data_sharing.models import DataSharingLevel
from myntos.domain.faktura import kid as faktura_kid
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import PdfStyle
from myntos.domain.identity import register_match
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.access import (
    Permission,
    has_permission,
    permissions_for,
    require_permission,
)
from myntos.domain.identity.models import CompanyMembership
from myntos.domain.identity.register_match import RegisterAccess
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger import setup as setup_service
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.mottak import service as mottak_service
from myntos.integrations import ademico, brreg, open_banking
from myntos.integrations.altinn.authorized_parties import flatten
from myntos.integrations.brreg import BrregError

router = APIRouter(tags=["companies"])


class BankAccountResponse(BaseModel):
    """One kontonummer, as stored.

    ``account`` is eleven digits with no separators, the form the EHF file and
    the PDF use. The interface groups it for reading (``1506.20.33158``); the
    wire does not, because a grouped number is a display of a value rather than
    the value.
    """

    id: int
    account: str
    label: str | None
    iban: str | None = None
    bic: str | None = None
    # The one an invoice is paid into when it names none itself. Exactly one
    # account carries it, for as long as the company has any at all.
    is_primary: bool
    # Whether this Norwegian bank account has an active Nets OCR/KID agreement.
    # Outgoing invoices default to automatic KID only when this is true.
    ocr_enabled: bool = False
    # Automatic KID format: "unik" (default — unique non-pattern opaque digits
    # + check, fixed length, default 10), "dato_faktura" (YYYYMMDD + invoice
    # number + check), "aar_faktura" (YYYY + invoice number + check), or
    # "faktura" (invoice number + check).
    ocr_kid_format: Literal["dato_faktura", "aar_faktura", "faktura", "unik"] = "unik"
    # Optional fixed total KID digit length (4-25 for "faktura", 6-25 for
    # "aar_faktura", 8-25 for "unik" [defaults to 10], 10-25 for
    # "dato_faktura", including check digit). Null means variable length (or 10 for "unik").
    ocr_kid_length: int | None = 10
    # Check-digit modulus agreed in the bank's OCR contract ("mod10" or "mod11").
    ocr_kid_modulus: Literal["mod10", "mod11"] = "mod10"


class CompanyResponse(BaseModel):
    id: int
    organization_id: int
    orgnr: str | None
    is_private: bool = False
    name: str
    address_line: str | None
    postal_code: str | None
    city: str | None
    currency_code: str
    # What a salgsdokument has to be able to state about the seller (see
    # bokføringsforskriften § 5-1-2 and myntos.domain.faktura).
    vat_registered: bool
    # The day the registration took effect, when later than the start of the
    # books. Decides the VAT defaults of new entries dated before it; null is
    # "registered for as long as these books go back".
    vat_registered_from: date | None
    # The last day the company was registered in Merverdiavgiftsregisteret
    # (inclusive), when it has deregistered or is deregistering. Entries dated
    # on or before this day keep full VAT codes even after vat_registered is
    # false; entries after it cannot use VAT codes.
    vat_registered_until: date | None
    in_foretaksregisteret: bool
    organisation_form: str | None
    # Every account the company is paid into, primary first. A list and not a
    # field: a business with a driftskonto and a skattetrekkskonto has two, and
    # which one an invoice names is a per-invoice choice with this default.
    # Empty is the ordinary state of new books, and it is what stops a
    # salgsdokument being issued (see myntos.domain.faktura.compliance).
    bank_accounts: list[BankAccountResponse]
    # Whether this company's bilag may be shown to a model. See
    # myntos.domain.ledger.models.Company.
    ki_enabled: bool
    # Whether keys for agents and integrations may be made for and used in these
    # books. Switched by PUT /companies/{id}/agent-access, never by the PATCH
    # below: it is access, and it has its own permission. See
    # myntos.domain.ledger.models.Company.
    agent_access_enabled: bool
    # What these books let Myntos use to improve Myntos, ``none`` unless an
    # owner or admin chose otherwise. Changed by PUT /companies/{id}/datadeling,
    # never by the PATCH below. See docs/data-sharing.md.
    data_sharing: DataSharingLevel
    # --- Copied from Enhetsregisteret ---
    # Refreshed by POST /companies/{id}/hent and by a confirmation. The register
    # is the authority for all of them, so these are a cache with a timestamp
    # rather than a second opinion; register_synced_at is null until it has
    # been read for this company at least once.
    industry_code: str | None
    industry_description: str | None
    website: str | None
    phone: str | None
    email: str | None
    parent_orgnr: str | None
    register_synced_at: datetime | None
    # Whether somebody has proved through Altinn that they may act for this
    # orgnr. False is the ordinary state for books somebody just typed an orgnr
    # into, and the interface says "ubekreftet" rather than hiding anything:
    # bookkeeping is not gated on it, ownership is.
    verified: bool
    verified_at: datetime | None
    # Always "free": the books cost nothing (see Company.plan). Kept in the
    # response so a client that reads it does not break. A company's KI plan is
    # a month at a time, so it is read from GET …/ki, not from here.
    plan: str
    # The last day of the books when the company has been dissolved (oppløst),
    # and null while it is in business. Set by POST
    # /companies/{id}/arsavslutning/opplosning; nothing may be posted after it,
    # and its year's skattemelding is a forhåndsfastsetting.
    wound_up_on: date | None = None
    # Earliest open financial year in Myntos («Første regnskapsår i Myntos»),
    # derived from min(FinancialYear.year). Redacted to null for zero-books
    # roles without ledger:read.
    first_financial_year: int | None = None
    # True when the company has uploaded a logo (GET/PUT/DELETE …/faktura/logo).
    has_logo: bool = False
    # Opaque 12-char cache tag that changes whenever the logo is replaced, or null when unset.
    logo_version: str | None = None
    # How the uploaded logo is arranged on outgoing PDFs (PATCH …/faktura/logo).
    logo_layout: logo_service.LogoLayout = logo_service.LogoLayout.SIDE_BY_SIDE
    # Default visual style preset for newly created invoice PDFs (PATCH …/faktura/utseende).
    invoice_pdf_style: PdfStyle = PdfStyle.STANDARD
    # Number of unhandled (``ny``) incoming EHF + e-mail invoices waiting in
    # Mottatt (/innkommende/). Populated on GET /companies and
    # GET /companies/{company_id} so the top navigation badge paints with zero
    # extra round trips; redacted to 0 for zero-books roles without ledger:read.
    unbooked_incoming_count: int = 0
    # Actionable pending setup step codes (``bankkonto``, ``adresse``,
    # ``bekreft_selskap``, ``efaktura``, ``altinn_systembruker``, and
    # ``bankintegrasjon`` when a paid tier unlocks live PSD2) so the header
    # setup badge paints with zero extra round trips. Empty for roles without
    # ``organization:manage``, synthetic sandboxes, and wound-up companies.
    setup_pending_steps: list[str] = Field(default_factory=list)
    role: str
    permissions: list[str]


class CreateCompanyRequest(BaseModel):
    organization_id: int
    # Nine digits for a registered business; omit or pass null together with
    # address_line (and optionally is_private=true or organisation_form="PRIVAT")
    # to set up books for a private individual without an orgnr.
    orgnr: str | None = Field(default=None, max_length=11)
    is_private: bool = False
    name: str = Field(min_length=1, max_length=255)
    address_line: str | None = Field(default=None, max_length=255)
    postal_code: str | None = Field(default=None, max_length=16)
    city: str | None = Field(default=None, max_length=128)
    # Which year the books start in. Everything before it is refused, because
    # the seeded VAT rates are only asserted from this year onwards.
    first_financial_year: int | None = Field(default=None, ge=2000, le=2100)
    # Normally taken from Enhetsregisteret by the signup flow rather than typed.
    vat_registered: bool = False
    in_foretaksregisteret: bool = False
    organisation_form: str | None = Field(default=None, max_length=16)
    # The account the signup form asks for, which becomes the company's primary.
    # It has no counterpart on the update below: accounts are a collection, and
    # /companies/{id}/bankkontoer owns them. Kept here because a new company has
    # no accounts to add one *to* yet, and asking for the first one while the
    # person is already filling in a form is the cheap moment.
    bank_account: str | None = Field(default=None, max_length=34)
    # Optional subscription plan code and agreement confirmation used by
    # commercial deployments that require selecting a plan at company setup.
    plan: str | None = Field(default=None, max_length=32)
    terms_accepted: bool = Field(default=False)
    # Validated in the route via identity_service.validate_email_address() so
    # typos return localized 422 invalid_email rather than raw Pydantic 422s.
    billing_email: str | None = Field(
        default=None, max_length=320, json_schema_extra={"format": "email"}
    )


class ConfirmCompanyRequest(BaseModel):
    """What the person has already said yes to. Optional: no body is all false."""

    even_if_claimed: bool = Field(
        default=False,
        description=(
            "True when the person has been told that another account in Myntos "
            "has confirmed this company already, and wants to confirm it here too. "
            "Send it only after showing them that, never on the first attempt."
        ),
    )


class UpdateCompanyRequest(BaseModel):
    """Every field omitted is left alone.

    The orgnr is here, unlike the other keys in this system, because it is nine
    digits somebody typed and a typo in it is worth being able to correct. It
    stops being editable the moment ownership is confirmed (see
    :func:`myntos.domain.ledger.service.update_company_profile`).
    """

    orgnr: str | None = Field(default=None, min_length=9, max_length=11)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    address_line: str | None = Field(default=None, max_length=255)
    postal_code: str | None = Field(default=None, max_length=16)
    city: str | None = Field(default=None, max_length=128)
    vat_registered: bool | None = None
    # Sent as null to clear it, which is why the route reads whether the key
    # was present rather than whether it is None.
    vat_registered_from: date | None = None
    vat_registered_until: date | None = None
    in_foretaksregisteret: bool | None = None
    organisation_form: str | None = Field(default=None, max_length=16)
    ki_enabled: bool | None = None
    # Earliest financial year in Myntos. Changing it is subject to bookkeeping
    # safeguards (see :func:`myntos.domain.ledger.service.change_first_financial_year`).
    first_financial_year: int | None = Field(default=None, ge=2000, le=2100)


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
) -> CompanyResponse:
    can_read_books = has_permission(membership.role, Permission.LEDGER_READ)
    can_manage = has_permission(membership.role, Permission.ORGANIZATION_MANAGE)
    return CompanyResponse(
        id=company.id,
        organization_id=company.organization_id,
        orgnr=company.orgnr,
        is_private=company.is_private,
        name=company.name,
        address_line=company.address_line,
        postal_code=company.postal_code,
        city=company.city,
        currency_code=company.currency_code,
        vat_registered=company.vat_registered if can_read_books else False,
        vat_registered_from=company.vat_registered_from if can_read_books else None,
        vat_registered_until=company.vat_registered_until if can_read_books else None,
        in_foretaksregisteret=company.in_foretaksregisteret if can_read_books else False,
        organisation_form=company.organisation_form,
        # Sorted here rather than trusted from the relationship: the collection
        # is ordered on load, and a row added or promoted in this same request
        # sits wherever it was appended. The interface reads "the first one" as
        # "the one invoices go to", so the order has to be a fact rather than a
        # coincidence of when the flush happened. Redacted for zero-books roles
        # (e.g. ``ansatt``) so company bank accounts never leak outside books.
        bank_accounts=(
            [
                BankAccountResponse(
                    id=account.id,
                    account=account.account,
                    label=account.label,
                    iban=account.iban,
                    bic=account.bic,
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
            if can_read_books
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
    return _company_response(
        company,
        membership,
        unbooked_incoming_count=unbooked_incoming_count,
        first_financial_year=first_financial_year,
        setup_pending_steps=setup_pending_map.get(company.id, []),
    )


@router.get("/companies")
async def list_companies(user: CurrentUser, db: DbSession) -> list[CompanyResponse]:
    """Every set of books (selskap) the signed-in caller has access to.

    Returns each company's metadata (``orgnr``, ``name``, VAT status, bank
    accounts, KI settings, ``first_financial_year``,
    ``unbooked_incoming_count``, and ``setup_pending_steps``) together with the
    caller's role and exact backend ``permissions`` list for that company.
    Browser sessions only; API keys are scoped to a single company and call
    ``GET /api/v1/agent/me`` instead.
    """
    companies = await ledger_service.list_companies(db, user_id=user.id)
    readable_ids = [
        company.id
        for company, membership in companies
        if has_permission(membership.role, Permission.LEDGER_READ)
    ]
    incoming_counts = await mottak_service.count_unbooked_incoming_by_company(db, readable_ids)
    first_years = await ledger_service.first_financial_years_by_company(db, readable_ids)
    setup_pending_map = await setup_service.pending_setup_steps_by_company(
        db,
        companies,
        capabilities=_setup_capabilities(),
    )
    return [
        _company_response(
            company,
            membership,
            unbooked_incoming_count=incoming_counts.get(company.id, 0),
            first_financial_year=first_years.get(company.id),
            setup_pending_steps=setup_pending_map.get(company.id, []),
        )
        for company, membership in companies
    ]


class CompanyLogoItemResponse(BaseModel):
    """One company's logo packaged as a data URL for the multi-company selector."""

    company_id: int
    logo_version: str
    content_type: str
    data_url: str


class CompanyLogosResponse(BaseModel):
    """Logos for the caller's companies that have one uploaded."""

    logos: list[CompanyLogoItemResponse]


_MAX_LOGO_BATCH_IDS = 50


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
    """Set up a new company's or private individual's books under one of the caller's organizations.

    Seeds the NS 4102 chart of accounts, VAT codes, first financial year, and
    optional primary bank account, then best-effort enriches register fields
    from Brønnøysundregistrene when a 9-digit ``orgnr`` is provided. Omit
    ``orgnr`` (or pass ``is_private=true`` / ``organisation_form="PRIVAT"``)
    with ``name`` and ``address_line`` to create a private-person profile
    without VAT or orgnr. Requires ``organization:manage``. Refusals: 409
    ``duplicate_company`` or ``company_orgnr_required``, 422 ``invalid_orgnr``,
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
        terms_accepted=payload.terms_accepted,
        billing_email=validated_billing_email,
    )
    ext.validate_company_creation(options=creation_options)

    company = await ledger_service.create_company(
        db,
        organization=membership.organization,
        # The creator owns the books they set up, and starts as the only person
        # who can open them. Everyone else is invited to this company by name.
        created_by_user_id=user.id,
        orgnr=payload.orgnr,
        is_private=payload.is_private,
        name=payload.name,
        first_financial_year=payload.first_financial_year or utc_now().year,
        address_line=payload.address_line,
        postal_code=payload.postal_code,
        city=payload.city,
        vat_registered=payload.vat_registered,
        in_foretaksregisteret=payload.in_foretaksregisteret,
        organisation_form=payload.organisation_form,
        bank_account=payload.bank_account,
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
    if company.has_orgnr:
        with contextlib.suppress(BrregError):
            await _refresh(db, company, created_for)
    return await _company_response_with_counts(db, company, created_for)


class RoleAccessResponse(RoleResponse):
    """A registered role, plus whether that person can open these books.

    The board list and the member list are two answers to almost the same
    question, and until this field existed nothing said whether they agreed. A
    daglig leder nobody ever invited looked exactly like one who logs in daily.

    Deliberately a subclass rather than three more fields on
    :class:`~myntos.api.v1.enhetsregisteret.RoleResponse`, for a reason that
    would otherwise bite silently: the stored register snapshot is a dump of
    ``RoleResponse``, so anything added there would be *written into the
    snapshot* and served back weeks later as though the register had said it.
    Access is resolved fresh on every read, from the membership table, which is
    the only way it can be right.

    ``access`` is never a permission and never enforces anything. See
    :mod:`myntos.domain.identity.register_match` for what a name match is
    actually worth.
    """

    access: RegisterAccess = RegisterAccess.NONE
    # The organization role they hold, or would hold on accepting. Null when
    # nobody was matched.
    access_role: str | None = None
    # The Myntos-side name, when it differs from the register's, so an
    # administrator can see why two spellings were treated as one person.
    access_name: str | None = None
    # Where a pending invitation went, so "invitert" can say to which address.
    access_email: str | None = None


class RegisterResponse(BaseModel):
    """What Enhetsregisteret says about a company, and when it said it.

    Served by two endpoints with the same shape on purpose. ``GET .../register``
    hands back what is stored, without leaving the building; ``POST .../hent``
    asks Brønnøysund and hands back the answer it stored. The page that renders
    one renders the other, and does not need to know which it got.
    """

    unit: RegisteredUnitResponse
    roles: list[RoleAccessResponse]
    # When the register was asked. Shown beside the data, because a cached
    # answer that does not say how old it is invites being read as current.
    fetched_at: datetime


class RefreshResponse(RegisterResponse):
    """A register answer that was just fetched, and what it moved on the way in."""

    company: CompanyResponse
    # Field names, in the response model's own vocabulary, so the interface can
    # name what changed rather than saying "something did". Empty when the
    # register agreed with everything already stored, which is the ordinary case
    # and worth saying plainly.
    changed: list[str]


async def _with_access(
    db: DbSession,
    *,
    company_id: int,
    roles: Sequence[RoleResponse],
    may_manage_members: bool,
) -> list[RoleAccessResponse]:
    """Say, for each registered role holder, whether they can see these books.

    One query for the members and one for the pending invitations, then a pure
    match per role, rather than a lookup per name, which on a board of nine is
    nine round trips for an answer that changes when somebody is invited.

    Nothing is short-circuited when the list is empty: a company with no
    pending invitations still has members, and one with no roles simply
    produces no rows.

    Both lists are the *company's*, because that is what access now means: a
    board member who can open these books has a membership on them, and a
    pending invitation names them too. Somebody who keeps the account's other
    companies does not appear here at all, which is the point.

    ``may_manage_members`` decides whether the *address* a pending invitation
    went to travels with it. This list is readable by everyone who can open the
    company, a viewer included; the invitation list is not
    (``MEMBER_MANAGE``), and answering with an invited address here would route
    around that. The state still shows, because "this person has been asked" is
    a fact about the board. Only the address is withheld.
    """
    if not roles:
        return []
    members = [
        register_match.MemberName(
            user_id=member.user_id,
            role=member.role,
            account_name=member.user.full_name,
            verified_name=(
                member.user.government_identity.full_name
                if member.user.government_identity is not None
                else None
            ),
        )
        for member in await identity_service.list_company_members(db, company_id)
    ]
    invitations = [
        register_match.InvitedName(
            invitation_id=invitation.id,
            role=invitation.role,
            email=invitation.email,
            full_name=invitation.full_name,
        )
        for invitation in await identity_service.list_invitations(db, company_id)
    ]
    decorated: list[RoleAccessResponse] = []
    for role in roles:
        found = register_match.match_person(
            role.name, orgnr=role.orgnr, members=members, invitations=invitations
        )
        decorated.append(
            RoleAccessResponse(
                **role.model_dump(),
                access=found.access,
                access_role=None if found.role is None else found.role.value,
                access_name=found.matched_name,
                access_email=found.email if may_manage_members else None,
            )
        )
    return decorated


def _role_response(role: brreg.Role) -> RoleResponse:
    return RoleResponse(
        group=role.group,
        group_description=role.group_description,
        code=role.code,
        description=role.description,
        name=role.name,
        orgnr=role.orgnr,
        elected_by=role.elected_by,
    )


async def _refresh(
    db: DbSession, company: Company, membership: CompanyMembership
) -> RefreshResponse:
    """Read the register and copy what it says onto ``company``.

    Every failure here is :mod:`myntos.integrations.brreg`'s own error, which
    the error handler renders: 404 for a number the register does not know,
    410 for a deleted unit, 502 for a register that would not answer. None of
    them is dressed up as success: a refresh that quietly did nothing would
    leave the interface claiming the company was up to date.
    """
    orgnr = require_company_orgnr(company, feature="Oppslag mot Enhetsregisteret")
    unit = await brreg.lookup_unit(orgnr)
    changed = await ledger_service.refresh_company_from_register(db, company=company, unit=unit)
    # The roles ride along on the unit's success rather than gating it: they are
    # a second request, and letting it throw the first one's result away would
    # mean a company with an odd role list could never be refreshed at all.
    # ``None`` rather than ``[]`` is the difference between "the register says
    # this company has no roles" and "we did not get to ask", and only the first
    # should replace what is already stored.
    roles: list[brreg.Role] | None = None
    with contextlib.suppress(BrregError):
        roles = await brreg.fetch_roles(orgnr, parent_orgnr=unit.parent_orgnr)

    unit_response = RegisteredUnitResponse(**asdict(unit))
    role_responses = None if roles is None else [_role_response(role) for role in roles]
    # Stored in the shape it is served in, so the cached answer and this one are
    # the same document. See ledger_service.store_register_snapshot.
    snapshot = await ledger_service.store_register_snapshot(
        db,
        company=company,
        unit=unit_response.model_dump(mode="json"),
        roles=(
            None
            if role_responses is None
            else [item.model_dump(mode="json") for item in role_responses]
        ),
    )
    return RefreshResponse(
        company=await _company_response_with_counts(db, company, membership),
        changed=changed,
        unit=unit_response,
        # What was just stored, which after a failed role lookup is what was
        # stored before, the board we last knew about rather than none. The
        # access marks are resolved here rather than stored, for the reason
        # RoleAccessResponse gives.
        roles=await _with_access(
            db,
            company_id=company.id,
            roles=[RoleResponse(**item) for item in snapshot.roles],
            # Every route that reaches here has already required
            # ORGANIZATION_MANAGE, which only admins and owners hold and which
            # carries MEMBER_MANAGE with it, so there is no viewer on this path
            # to withhold an invited address from.
            may_manage_members=True,
        ),
        fetched_at=as_utc(snapshot.fetched_at),
    )


@router.get("/companies/{company_id}/register")
async def read_register(context: CurrentCompany, db: DbSession) -> RegisterResponse | None:
    """What the register last said about this company, without asking it again.

    ``null`` when nothing has been stored yet, or when everything stored was
    fetched under an orgnr this company no longer has.

    This is what a page load should use. Asking Brønnøysund on every visit
    spends a round trip on an answer that changes a few times a year, and makes
    the page depend on a service that has nothing to do with whether the books
    work. ``POST .../hent`` stays the way to ask for a fresh one.

    Readable by anyone with ``ledger:read``, unlike the refresh: this is a lookup
    of what is already stored, and it writes nothing. Zero-books roles
    (``ansatt``) are refused with 403 because this endpoint maps registered
    board members onto company access.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    snapshot = await ledger_service.get_register_snapshot(db, company=context.company)
    if snapshot is None:
        return None
    try:
        unit = RegisteredUnitResponse(**snapshot.unit)
        stored = [RoleResponse(**role) for role in snapshot.roles]
    except ValidationError:
        # A snapshot stored before a field was added or renamed. Answering
        # "nothing stored" sends the caller to the refresh, which replaces it,
        # a better outcome than a 500 on a cache.
        return None
    return RegisterResponse(
        unit=unit,
        # Resolved now, not when the snapshot was stored: who can see the books
        # changes when somebody is invited, and the register's answer does not.
        roles=await _with_access(
            db,
            company_id=context.company.id,
            roles=stored,
            may_manage_members=has_permission(context.membership.role, Permission.MEMBER_MANAGE),
        ),
        fetched_at=as_utc(snapshot.fetched_at),
    )


@router.post(
    "/companies/{company_id}/hent",
    openapi_extra=key_write("hente selskapets opplysninger fra Enhetsregisteret på nytt"),
)
async def refresh_company(context: CurrentCompany, db: DbSession) -> RefreshResponse:
    """Re-read everything Enhetsregisteret says about this company.

    The register is the authority for the address, the organisasjonsform, the
    næringskode, the contact details and (the two that decide what an invoice
    may claim) the VAT and Foretaksregisteret markings. Businesses move, cross
    the VAT threshold and change their næring, and none of those events tells
    Myntos anything. This is how the copy catches up.

    ``ORGANIZATION_MANAGE`` because it can change what every future
    salgsdokument claims about the seller, which is the same reason editing
    those fields by hand needs it.

    The name is deliberately not touched (see
    :func:`myntos.domain.ledger.service.refresh_company_from_register`).

    With a key, ``roles`` comes back empty. Signed in, each board member
    carries whether they have access to these books, and who has access is
    never a key's to read (docs/agents-and-api.md rule 5, the reason
    ``GET …/register`` is closed to keys). The board itself is public: read it
    from ``GET /api/v1/enhetsregisteret/{orgnr}/roller``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    require_company_orgnr(context.company, feature="Oppslag mot Enhetsregisteret")
    refreshed = await _refresh(db, context.company, context.membership)
    if context.agent_key is not None:
        refreshed.roles = []
    return refreshed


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

    ``ORGANIZATION_MANAGE``, the same permission as creating a set of books:
    settling whose company this is is an administrative act, and the personal
    ID-porten login it rests on belongs to the person making it.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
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


class CompanySetupStepResponse(BaseModel):
    """One setup step in a company's guided account setup checklist («Oppsett»)."""

    code: str
    title: str
    description: str
    completed: bool
    status: Literal["ferdig", "pagaar", "mangler", "krever_plan"]
    status_note: str | None = None
    href: str
    action_label: str
    required_permission: str
    can_complete: bool
    info_href: str | None = None
    info_label: str | None = None


class CompanySetupResponse(BaseModel):
    """Guided account setup checklist («Oppsett») for one company."""

    company_id: int
    paid_plan_active: bool
    paid_plan_label: str | None = None
    bank_integration_available: bool
    total_count: int
    completed_count: int
    remaining_count: int
    actionable_remaining_count: int
    all_done: bool
    steps: list[CompanySetupStepResponse]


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
    complete it.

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
        steps=[
            CompanySetupStepResponse(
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
            for step in status_obj.steps
        ],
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
    company = await ledger_service.update_company_profile(
        db,
        company=context.company,
        orgnr=payload.orgnr,
        name=payload.name,
        address_line=payload.address_line,
        postal_code=payload.postal_code,
        city=payload.city,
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
    if company.has_orgnr and company.orgnr != was:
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


# --- Bank accounts ----------------------------------------------------------------
#
# Every one of these answers with the whole :class:`CompanyResponse` rather than
# with the account that changed. Deliberate: the frontend keeps one record per
# company (docs/company-isolation.md), and handing back half a company would
# leave the page merging two shapes and deciding which is newer. Promoting an
# account changes another account's row as well, so "the account that changed"
# was never one row in the first place.


class CreateBankAccountRequest(BaseModel):
    # Eleven digits; separators and a Norwegian IBAN prefix are accepted and
    # stripped, and the mod-11 check digit is verified in the domain, so the
    # bound here is only the upper shape. Empty strings flow into
    # :func:`validate_bank_account` so callers receive a domain 422
    # ``invalid_bank_account`` refusal rather than a raw Pydantic validation error.
    account: str = Field(max_length=34)
    label: str | None = Field(default=None, max_length=64)
    # Optional ISO 13616 IBAN and ISO 9362 BIC/SWIFT for international and
    # foreign-currency invoices (validated in domain/ledger/bankkonto.py).
    iban: str | None = Field(default=None, max_length=42)
    bic: str | None = Field(default=None, max_length=16)
    # Omitted means "not the default", except on the first account, where the
    # domain makes it primary regardless: a company with accounts and no default
    # is a company whose next invoice has nowhere to be paid.
    is_primary: bool = False
    # Set true only when this bank account has an active Nets OCR/KID agreement
    # with the bank; without one, Norwegian banks reject KID payments.
    ocr_enabled: bool = False
    ocr_kid_format: str = Field(default="unik", max_length=24)
    ocr_kid_length: int | None = None
    ocr_kid_modulus: str = Field(default="mod10", max_length=8)


class UpdateBankAccountRequest(BaseModel):
    """Every field omitted is left alone.

    An empty ``label``, ``iban``, or ``bic`` clears the field. An empty
    ``account`` is refused, because an account row with no number is not a thing
    that can exist: deleting it is. Setting ``ocr_kid_length`` explicitly to
    ``null`` switches back to variable KID length.
    """

    account: str | None = Field(default=None, max_length=34)
    label: str | None = Field(default=None, max_length=64)
    iban: str | None = Field(default=None, max_length=42)
    bic: str | None = Field(default=None, max_length=16)
    # ``true`` promotes this account and demotes whichever held it. ``false`` is
    # accepted on any other account, so a form that resubmits every field it
    # shows goes on working, and refused on the primary itself with
    # ``primary_bank_account_required``.
    is_primary: bool | None = None
    ocr_enabled: bool | None = None
    ocr_kid_format: str | None = Field(default=None, max_length=24)
    ocr_kid_length: int | None = None
    ocr_kid_modulus: str | None = Field(default=None, max_length=8)


@router.post("/companies/{company_id}/bankkontoer", status_code=status.HTTP_201_CREATED)
async def add_bank_account(
    payload: CreateBankAccountRequest, context: CurrentCompany, db: DbSession
) -> CompanyResponse:
    """Add a kontonummer the company is paid into.

    ``ORGANIZATION_MANAGE`` and not ``LEDGER_WRITE``, for the same reason as the
    company's own details: this is not a bookkeeping entry, it is where every
    future invoice tells the customer to send money, and an issued
    salgsdokument can only be corrected with a kreditnota.

    Two refusals worth telling apart: 422 ``invalid_bank_account`` for a number,
    IBAN, BIC, or OCR KID setting that fails validation, and 409
    ``duplicate_bank_account`` for a Norwegian account number the company
    already holds.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    await ledger_service.add_bank_account(
        db,
        company=context.company,
        account=payload.account,
        label=payload.label,
        iban=payload.iban,
        bic=payload.bic,
        is_primary=payload.is_primary,
        ocr_enabled=payload.ocr_enabled,
        ocr_kid_format=payload.ocr_kid_format,
        ocr_kid_length=(
            payload.ocr_kid_length
            if "ocr_kid_length" in payload.model_fields_set
            else ledger_service.UNSET
        ),
        ocr_kid_modulus=payload.ocr_kid_modulus,
    )
    return await _company_response_with_counts(db, context.company, context.membership)


@router.patch("/companies/{company_id}/bankkontoer/{bank_account_id}")
async def update_bank_account(
    payload: UpdateBankAccountRequest,
    bank_account_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> CompanyResponse:
    """Correct a number, rename an account, update IBAN/BIC/OCR KID settings, or set primary.

    An account belonging to another company is a 404 and not a 403, like every
    other sub-resource here: these ids are sequential, and confirming which of
    them exist would turn the API into a way to count somebody else's accounts.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    fields = payload.model_fields_set
    await ledger_service.update_bank_account(
        db,
        company=context.company,
        bank_account_pk=bank_account_id,
        account=payload.account,
        label=payload.label,
        iban=payload.iban,
        bic=payload.bic,
        is_primary=payload.is_primary,
        ocr_enabled=payload.ocr_enabled,
        ocr_kid_format=payload.ocr_kid_format,
        ocr_kid_length=(
            payload.ocr_kid_length if "ocr_kid_length" in fields else ledger_service.UNSET
        ),
        ocr_kid_modulus=payload.ocr_kid_modulus,
    )
    return await _company_response_with_counts(db, context.company, context.membership)


@router.delete("/companies/{company_id}/bankkontoer/{bank_account_id}")
async def delete_bank_account(
    bank_account_id: int, context: CurrentCompany, db: DbSession
) -> CompanyResponse:
    """Close an account. Issued documents keep the number they were issued with.

    Nothing is refused: a salgsdokument carries its own snapshot, and a draft
    pointed at this account falls back to the primary the next time it is saved.
    Deleting the primary promotes the oldest account that remains, so the
    company never ends up with several accounts and no default.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    await ledger_service.delete_bank_account(
        db, company=context.company, bank_account_pk=bank_account_id
    )
    return await _company_response_with_counts(db, context.company, context.membership)
