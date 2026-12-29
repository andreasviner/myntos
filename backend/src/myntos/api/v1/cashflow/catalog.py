"""Cash-flow category and VAT code catalogue routes."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter
from sqlalchemy import select

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession
from myntos.core.brand import brand_name
from myntos.core.clock import oslo_today
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.faktura.vat import percent
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger import kontoplan, landbruk, vatstatus
from myntos.domain.ledger.cashflow import requires_bilag as cashflow_requires_bilag
from myntos.domain.ledger.cashflow import types_for
from myntos.domain.ledger.chart import (
    ADVANCE_TAX_ACCOUNT,
    AGA_PAYABLE_ACCOUNT,
    CREDIT_CARD_ACCOUNT,
    EXEMPT_SALES_ACCOUNT,
    KNOWN_ACCOUNTS,
    LANDBRUK_ACCOUNTS,
    LANDBRUK_ACCOUNTS_BY_NUMBER,
    SALARY_PAYABLE_ACCOUNT,
    STANDARD_TAX_CODES,
    TAX_PAYABLE_ACCOUNT,
)
from myntos.domain.ledger.models import Account, AccountType
from myntos.domain.mva.codes import kind_of

from .schemas import (
    CashFlowTypeResponse,
    CatalogueAccountResponse,
    CatalogueResponse,
    CompanyCatalogueResponse,
    TaxCodeResponse,
)

router = APIRouter(tags=["kontantstrøm"])


def _branded_note(note: str) -> str:
    """Substitute the active brand name in catalogue help notes."""
    brand = brand_name()
    return note if brand == "Myntos" else note.replace("Myntos", brand)


@router.get("/cashflow/types", openapi_extra=KEY_READ)
async def catalogue(user: CurrentUser) -> CatalogueResponse:
    """The selectable categories and VAT codes.

    Requires a session but no company: the catalogue is the same for everyone,
    and the signup flow needs it before the first company exists. A type's
    ``books_as`` and a code's ``kind`` say which codes go with which type, as
    described under ``GET /api/v1/companies/{company_id}/cashflow/types``.
    """
    del user
    return CatalogueResponse(
        types=[
            CashFlowTypeResponse(
                code=entry.code,
                label=entry.label,
                direction=entry.direction,
                account_number=entry.account_number,
                default_tax_code=entry.default_tax_code,
                note=_branded_note(entry.note),
                reverses=entry.reverses,
                books_as=entry.books_as,
                requires_bilag=cashflow_requires_bilag(entry.code),
            )
            for entry in types_for()
        ],
        tax_codes=[
            TaxCodeResponse(
                code=seed.code,
                description=seed.description,
                rate_percent=percent(seed.rate),
                kind=kind_of(seed.code),
            )
            for seed in STANDARD_TAX_CODES
        ],
        max_attachment_bytes=MAX_ATTACHMENT_BYTES,
    )


@router.get("/companies/{company_id}/cashflow/types", openapi_extra=KEY_READ)
async def company_catalogue(
    context: CurrentCompany,
    db: DbSession,
    dato: date | None = None,
) -> CompanyCatalogueResponse:
    """The catalogue for this company's books, as of ``dato`` (or today).

    What the entry form should load. The shared ``/cashflow/types`` stays for
    the signup flow, which needs it before a company exists, and it describes
    a registered business, which is what its defaults assume.

    ``types`` are the categories a payment can be registered under, each with
    its direction (``inn`` money in, ``ut`` money out), the account it books
    to, the VAT code it assumes and a ``note`` in bokmål stating that
    assumption, which is worth showing the person before they accept it.
    Property rent (``husleie``, 6300) defaults to code ``0`` (no VAT) because
    real-estate rental is VAT-exempt unless the landlord is voluntarily
    registered (mval. § 3-11 / § 2-3); choose code ``1`` when the invoice
    specifies 25 % VAT. Owner withdrawal (``privatuttak``, 2060) is omitted
    for separate legal entities (AS, ASA, SA, NUF, STI, FLI, etc.), which have
    no private account and must use payroll, dividends, or reported shareholder
    loans instead. A category with ``reverses`` set is a refund (refusjon,
    money back on a purchase) or a kreditnota (money back to a customer).
    ``tax_codes`` are the VAT codes this company may use: only code 0 and a
    few reverse-charge codes when it is not VAT-registered
    (``vat_registered``). ``accounts`` are the other accounts a category may
    be moved to, same type only.

    A VAT code belongs to one side of a trade, and so does a category. A
    category's ``books_as`` is its side: ``inn`` a sale, ``ut`` a purchase,
    which on a refund or a kreditnota is the opposite of ``direction``. A
    code's ``kind`` is what the MVA-melding reads it as: ``utgaaende`` (output
    VAT) goes with a sale, ``inngaaende`` (input VAT) and ``omvendt`` (reverse
    charge: an import, a service bought from abroad) with a purchase, and a
    code without a ``kind`` (0, no VAT) with either. Choose a code from the
    category's side. One from the other side is accepted, and puts the VAT on
    the category's side of the books while the melding reports it as the
    code's.

    ``segments`` lists the add-ons the company has. With ``landbruk`` (the
    farming add-on, ``GET /api/v1/companies/{company_id}/landbruk``) the
    catalogue also carries the farm's categories, marked ``segment:
    "landbruk"``: settlements from the dairy or slaughterhouse, production
    subsidies (produksjonstilskudd), feed, fertiliser and the deductions on a
    settlement. Their accounts are added to the kontoplan the first time they
    are used if they are not there yet, and are offered here either way.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    company = context.company
    on_date = dato or oslo_today()
    registered = vatstatus.registered_on(company, on_date)
    allowed = vatstatus.allowed_tax_codes_on(company, on_date)
    segments = landbruk.segments_for(company)
    all_accounts = list(await db.scalars(select(Account).where(Account.company_id == company.id)))
    accounts = {
        account.account_number: CatalogueAccountResponse(
            number=account.account_number,
            description=account.description,
            account_type=account.account_type,
        )
        for account in all_accounts
        if account.is_active
    }
    known = {account.account_number for account in all_accounts}
    if EXEMPT_SALES_ACCOUNT not in known:
        # Companies created before 3200 joined STANDARD_ACCOUNTS still see
        # «Salg unntatt mva» and auto-seed 3200 on first use.
        accounts[EXEMPT_SALES_ACCOUNT] = CatalogueAccountResponse(
            number=EXEMPT_SALES_ACCOUNT,
            description="Salgsinntekt, unntatt merverdiavgift",
            account_type=AccountType.INNTEKT,
        )
    if CREDIT_CARD_ACCOUNT not in known:
        # Companies created before 2385 Kredittkortgjeld joined STANDARD_ACCOUNTS
        # still see «Betaling av kredittkort» right away and auto-seed 2385 on
        # first use, matching how LANDBRUK_ACCOUNTS work below.
        accounts[CREDIT_CARD_ACCOUNT] = CatalogueAccountResponse(
            number=CREDIT_CARD_ACCOUNT,
            description="Kredittkortgjeld",
            account_type=AccountType.GJELD,
        )
    if TAX_PAYABLE_ACCOUNT not in known:
        # Companies created before 2500 joined STANDARD_ACCOUNTS still see
        # «Betalt restskatt / betalbar skatt» and auto-seed 2500 on first use.
        accounts[TAX_PAYABLE_ACCOUNT] = CatalogueAccountResponse(
            number=TAX_PAYABLE_ACCOUNT,
            description="Betalbar skatt, ikke fastsatt",
            account_type=AccountType.GJELD,
        )
    if ADVANCE_TAX_ACCOUNT not in known:
        # Companies created before 2540 joined STANDARD_ACCOUNTS still see
        # «Forskuddsskatt» and auto-seed 2540 on first use.
        accounts[ADVANCE_TAX_ACCOUNT] = CatalogueAccountResponse(
            number=ADVANCE_TAX_ACCOUNT,
            description="Forskuddsskatt",
            account_type=AccountType.GJELD,
        )
    if AGA_PAYABLE_ACCOUNT not in known:
        # Companies created before 2770 Skyldig arbeidsgiveravgift joined
        # STANDARD_ACCOUNTS still see «Innbetalt skyldig arbeidsgiveravgift»
        # and auto-seed 2770 on first use.
        accounts[AGA_PAYABLE_ACCOUNT] = CatalogueAccountResponse(
            number=AGA_PAYABLE_ACCOUNT,
            description="Skyldig arbeidsgiveravgift",
            account_type=AccountType.GJELD,
        )
    if SALARY_PAYABLE_ACCOUNT not in known:
        # Companies created before 2930 Skyldig lønn joined STANDARD_ACCOUNTS
        # still see «Utbetalt skyldig nettolønn» and auto-seed 2930 on first use.
        accounts[SALARY_PAYABLE_ACCOUNT] = CatalogueAccountResponse(
            number=SALARY_PAYABLE_ACCOUNT,
            description="Skyldig lønn",
            account_type=AccountType.GJELD,
        )
    if landbruk.SEGMENT in segments:
        # The add-on's accounts a farm has not got yet, because its næringskode
        # switched the add-on on and nobody has posted to them. Offered as if
        # they were there, since posting adds them (ledger.service._accounts_for);
        # one the company has switched off is not offered, since it is there.
        for seed in LANDBRUK_ACCOUNTS:
            if seed.number not in known:
                accounts[seed.number] = CatalogueAccountResponse(
                    number=seed.number,
                    description=seed.description,
                    account_type=seed.account_type,
                )
    types: list[CashFlowTypeResponse] = []
    for entry in types_for(segments=segments, organisation_form=company.organisation_form):
        own = accounts.get(entry.account_number)
        if own is None:
            continue
        if not registered and entry.code in vatstatus.REGISTERED_ONLY_TYPES:
            continue
        types.append(
            CashFlowTypeResponse(
                code=entry.code,
                label=entry.label,
                direction=entry.direction,
                account_number=entry.account_number,
                default_tax_code=vatstatus.default_tax_code(entry.default_tax_code, registered),
                note=_branded_note(entry.note),
                reverses=entry.reverses,
                account_type=own.account_type,
                segment=entry.segment,
                books_as=entry.books_as,
                requires_bilag=cashflow_requires_bilag(entry.code),
            )
        )
    standard_extra = [
        CatalogueAccountResponse(
            number=seed.number,
            description=seed.description,
            account_type=seed.account_type,
        )
        for number, seed in sorted(KNOWN_ACCOUNTS.items())
        if number not in known
        and number not in accounts
        and number not in kontoplan.LOCKED_ACCOUNTS
        and (number not in LANDBRUK_ACCOUNTS_BY_NUMBER or landbruk.SEGMENT in segments)
    ]
    return CompanyCatalogueResponse(
        types=types,
        tax_codes=[
            TaxCodeResponse(
                code=seed.code,
                description=seed.description,
                rate_percent=percent(seed.rate),
                kind=kind_of(seed.code),
            )
            for seed in STANDARD_TAX_CODES
            if allowed is None or seed.code in allowed
        ],
        max_attachment_bytes=MAX_ATTACHMENT_BYTES,
        vat_registered=registered,
        vat_registered_from=company.vat_registered_from,
        vat_registered_until=company.vat_registered_until,
        accounts=[
            account
            for number, account in sorted(accounts.items())
            if number not in kontoplan.LOCKED_ACCOUNTS
        ],
        standard_accounts=standard_extra,
        segments=sorted(segments),
    )
