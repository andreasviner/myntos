"""Kontohjelp ("Hvilken konto?"), Regnskapsordbok and route contextual help endpoints.

Two read-only endpoints expose the same underlying domain service:

- ``GET /api/v1/kontohjelp`` is public (no credential required) so prospective
  users, search engines and AI assistants can look up NS 4102 accounts, everyday
  Norwegian booking scenarios, accounting terms and page-specific help guides.
- ``GET /api/v1/companies/{company_id}/kontohjelp`` requires ``ledger:read``
  (held by every company role including ``viewer`` and ``revisor``, as well as
  API keys with ``read`` scope) and enriches the results with that company's
  live chart of accounts (including custom accounts), its AS/ENK organisation
  form and its current VAT registration status.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import select

from myntos.api.deps import KEY_READ, NO_KEY_NEEDED, CurrentCompany, DbSession
from myntos.core.clock import utc_now
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.kontohjelp import (
    AppliesTo,
    KontohjelpCategory,
    KontohjelpResult,
    RouteHelpBundle,
    ScenarioMatch,
    TaxDeductible,
    search_kontohjelp,
)
from myntos.domain.ledger import landbruk, vatstatus
from myntos.domain.ledger.models import Account, AccountType

router = APIRouter(tags=["kontohjelp"])

# Matches the 4 000-character limit on the web help/question inputs so long
# natural-language questions (including from already-open tabs) search cleanly
# instead of failing with HTTP 422; ``search_kontohjelp`` bounds scoring work.
MAX_QUERY_PARAM_LENGTH = 4000


class AccountOptionResponse(BaseModel):
    """A concise NS 4102 account reference shown beside a scenario."""

    number: str
    description: str
    in_company_chart: bool | None = None


class KontohjelpScenarioResponse(BaseModel):
    """One «Hvilken konto?» bookkeeping scenario with VAT and tax guidance."""

    id: str
    title: str
    keywords: list[str]
    summary: str
    recommended_account: str
    recommended_account_name: str
    alternative_accounts: list[AccountOptionResponse]
    vat_rule: str
    vat_note_for_company: str | None = None
    tax_deductible: TaxDeductible
    applies_to: AppliesTo
    applies_to_company: bool | None = None
    in_company_chart: bool | None = None
    legal_ref: str
    app_path: str


class KontohjelpAccountResponse(BaseModel):
    """One NS 4102 account from the public reference chart or the company's live kontoplan."""

    number: str
    description: str
    account_type: AccountType
    account_class: str
    is_active: bool
    is_custom: bool
    in_company_chart: bool
    is_standard_seed: bool


class KontohjelpGlossaryTermResponse(BaseModel):
    """One plain-language Norwegian accounting term from Regnskapsordbok."""

    id: str
    term: str
    short_definition: str
    example: str
    related_path: str


class KontohjelpHelpArticleResponse(BaseModel):
    """A reference to one published help article under /llms/help/."""

    slug: str
    title: str
    path: str


class KontohjelpRouteContextResponse(BaseModel):
    """Curated contextual help bundle for a specific Myntos page route."""

    route: str
    matched_route: str
    page_title: str
    summary: str
    scenarios: list[KontohjelpScenarioResponse]
    glossary: list[KontohjelpGlossaryTermResponse]
    help_articles: list[KontohjelpHelpArticleResponse]


class KontohjelpCompanyContextResponse(BaseModel):
    """Company metadata applied when enriching company-scoped Kontohjelp results."""

    company_id: int
    organisation_form: str | None
    vat_registered: bool
    landbruk: bool
    active_account_count: int


class KontohjelpResponse(BaseModel):
    """Combined answer for a Kontohjelp, NS 4102, glossary and route-help query."""

    company_id: int | None = None
    query: str
    category: KontohjelpCategory
    scenarios: list[KontohjelpScenarioResponse]
    accounts: list[KontohjelpAccountResponse]
    glossary: list[KontohjelpGlossaryTermResponse]
    route_context: KontohjelpRouteContextResponse | None = None
    company_context: KontohjelpCompanyContextResponse | None = None


def _scenario_to_response(item: ScenarioMatch) -> KontohjelpScenarioResponse:
    return KontohjelpScenarioResponse(
        id=item.id,
        title=item.title,
        keywords=list(item.keywords),
        summary=item.summary,
        recommended_account=item.recommended_account,
        recommended_account_name=item.recommended_account_name,
        alternative_accounts=[
            AccountOptionResponse(
                number=alt.number,
                description=alt.description,
                in_company_chart=alt.in_company_chart,
            )
            for alt in item.alternative_accounts
        ],
        vat_rule=item.vat_rule,
        vat_note_for_company=item.vat_note_for_company,
        tax_deductible=item.tax_deductible,
        applies_to=item.applies_to,
        applies_to_company=item.applies_to_company,
        in_company_chart=item.in_company_chart,
        legal_ref=item.legal_ref,
        app_path=item.app_path,
    )


def _route_to_response(bundle: RouteHelpBundle) -> KontohjelpRouteContextResponse:
    return KontohjelpRouteContextResponse(
        route=bundle.route,
        matched_route=bundle.matched_route,
        page_title=bundle.page_title,
        summary=bundle.summary,
        scenarios=[_scenario_to_response(item) for item in bundle.scenarios],
        glossary=[
            KontohjelpGlossaryTermResponse(
                id=term.id,
                term=term.term,
                short_definition=term.short_definition,
                example=term.example,
                related_path=term.related_path,
            )
            for term in bundle.glossary
        ],
        help_articles=[
            KontohjelpHelpArticleResponse(slug=art.slug, title=art.title, path=art.path)
            for art in bundle.help_articles
        ],
    )


def _to_response(result: KontohjelpResult) -> KontohjelpResponse:
    return KontohjelpResponse(
        company_id=result.company_context.company_id
        if result.company_context is not None
        else None,
        query=result.query,
        category=result.category,
        scenarios=[_scenario_to_response(item) for item in result.scenarios],
        accounts=[
            KontohjelpAccountResponse(
                number=acc.number,
                description=acc.description,
                account_type=acc.account_type,
                account_class=acc.account_class,
                is_active=acc.is_active,
                is_custom=acc.is_custom,
                in_company_chart=acc.in_company_chart,
                is_standard_seed=acc.is_standard_seed,
            )
            for acc in result.accounts
        ],
        glossary=[
            KontohjelpGlossaryTermResponse(
                id=term.id,
                term=term.term,
                short_definition=term.short_definition,
                example=term.example,
                related_path=term.related_path,
            )
            for term in result.glossary
        ],
        route_context=(
            _route_to_response(result.route_context) if result.route_context is not None else None
        ),
        company_context=(
            KontohjelpCompanyContextResponse(
                company_id=result.company_context.company_id,
                organisation_form=result.company_context.organisation_form,
                vat_registered=result.company_context.vat_registered,
                landbruk=result.company_context.landbruk,
                active_account_count=result.company_context.active_account_count,
            )
            if result.company_context is not None
            else None
        ),
    )


@router.get(
    "/kontohjelp",
    summary="Public Kontohjelp («Hvilken konto?»), NS 4102 chart lookup and accounting glossary",
    openapi_extra=NO_KEY_NEEDED,
)
async def get_public_kontohjelp(
    q: Annotated[
        str,
        Query(
            max_length=MAX_QUERY_PARAM_LENGTH,
            description=(
                "Search phrase in Norwegian bokmål or English, or an NS 4102 account number "
                "(for example «overtidsmat», «programvare utland», «UK freelance consultant», "
                "«reverse charge VAT», «7770»). Handles æ/ø/å and ASCII spellings like ae/oe/aa."
            ),
        ),
    ] = "",
    kategori: Annotated[
        KontohjelpCategory,
        Query(
            description=(
                "Limit results to one section: «alle» (default), «scenario» («Hvilken konto?»), "
                "«konto» (NS 4102 accounts) or «ordbok» (Regnskapsordbok)."
            ),
        ),
    ] = "alle",
    side: Annotated[
        str | None,
        Query(
            max_length=120,
            description=(
                "Optional Myntos web page route (for example «/kontantstrom/», «/faktura/», "
                "«/reise/») to also receive the curated contextual help bundle for that page."
            ),
        ),
    ] = None,
    selskapsform: Annotated[
        Literal["AS", "ENK"] | None,
        Query(
            description=(
                "Optional company form filter: «AS» (aksjeselskap) or «ENK» (enkeltpersonforetak)."
            ),
        ),
    ] = None,
) -> KontohjelpResponse:
    """Search Norwegian «Hvilken konto?» booking guides, NS 4102 accounts and Regnskapsordbok.

    No authentication or API key is required. Norwegian accounting uses the
    four-digit NS 4102 standard chart of accounts (kontoplan) together with
    SAF-T VAT codes (mva-koder) and strict tax deductibility rules (for example
    no VAT or tax deduction on most customer representation, reverse charge
    under code 86 on foreign software/SaaS, and the 30 000 NOK threshold for
    capitalising durable assets).

    Call this route whenever a person asks which account or VAT code to use for
    an everyday Norwegian business cost or income («hvilken konto fører jeg ...
    på?»), wants a plain-language definition from Regnskapsordbok, or needs the
    contextual help bundle for a Myntos page (``side``). For a signed-in company
    with its own live kontoplan (including custom accounts, AS/ENK form and VAT
    registration status), prefer ``GET /api/v1/companies/{company_id}/kontohjelp``.
    """
    result = search_kontohjelp(
        q,
        category=kategori,
        organisation_form=selskapsform,
        route_path=side,
    )
    return _to_response(result)


@router.get(
    "/companies/{company_id}/kontohjelp",
    summary="Company-aware Kontohjelp («Hvilken konto?»), live kontoplan search and route help",
    openapi_extra=KEY_READ,
)
async def get_company_kontohjelp(
    context: CurrentCompany,
    db: DbSession,
    q: Annotated[
        str,
        Query(
            max_length=MAX_QUERY_PARAM_LENGTH,
            description=(
                "Search phrase in Norwegian bokmål or English, or a 4-digit account number "
                "(for example «overtidsmat», «programvare utland», «UK freelance consultant», "
                "«6810»). Matches both the standard Kontohjelp catalogue and custom accounts in "
                "this company's kontoplan."
            ),
        ),
    ] = "",
    kategori: Annotated[
        KontohjelpCategory,
        Query(
            description=(
                "Limit results to one section: «alle» (default), «scenario» («Hvilken konto?»), "
                "«konto» (this company's live kontoplan) or «ordbok» (Regnskapsordbok)."
            ),
        ),
    ] = "alle",
    side: Annotated[
        str | None,
        Query(
            max_length=120,
            description=(
                "Optional Myntos web page route (for example «/kontantstrom/», "
                "«/leverandorfaktura/») to include the curated contextual help bundle for that "
                "page, adapted to this company."
            ),
        ),
    ] = None,
) -> KontohjelpResponse:
    """Search Kontohjelp enriched with this company's live kontoplan, AS/ENK form and VAT status.

    Returns the same structured sections as ``GET /api/v1/kontohjelp``, adapted
    to the company's actual books:

    - ``accounts`` searches this company's live chart of accounts (including any
      custom accounts added on ``/kontoplan/``, marking ``is_custom`` and
      ``is_active``).
    - ``scenarios`` filters AS-only and ENK-only scenarios to match the
      company's registered ``organisation_form`` (unless the query explicitly
      asks about the other form), marks whether ``recommended_account`` is
      currently active in the company's chart (``in_company_chart``), and adds
      ``vat_note_for_company`` when the company is not currently VAT-registered.
    - ``company_context`` summarises the company's ``organisation_form``,
      ``vat_registered`` status, ``landbruk`` add-on state and count of active
      accounts.
    - ``route_context`` (when ``side`` is supplied) returns the plain-language
      page guide, relevant scenarios and direct ``/llms/help/...`` article links.

    Needs ``ledger:read``, which every company role (including ``viewer`` and
    ``revisor``) and every API key with ``read`` scope holds. Answers 404 for a
    company the caller cannot access.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)

    rows = (
        (
            await db.execute(
                select(Account)
                .where(Account.company_id == context.company.id)
                .order_by(Account.account_number)
            )
        )
        .scalars()
        .all()
    )

    vat_reg = vatstatus.registered_on(context.company, utc_now().date())
    result = search_kontohjelp(
        q,
        category=kategori,
        company_accounts=rows,
        company_id=context.company.id,
        organisation_form=context.company.organisation_form,
        vat_registered=vat_reg,
        landbruk=landbruk.is_enabled(context.company),
        route_path=side,
    )
    return _to_response(result)
