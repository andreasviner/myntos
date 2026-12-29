"""Search, ranking and route-context resolution for Kontohjelp and Regnskapsordbok.

Pure functions over :mod:`myntos.domain.kontohjelp.catalogue` and
:mod:`myntos.domain.ledger.chart`. No database queries live here: the API route
loads the company's ``Account`` rows when authenticated and passes them in.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from myntos.domain.kontohjelp.catalogue import (
    GLOSSARY_BY_ID,
    GLOSSARY_TERMS,
    ROUTE_HELP_BY_PATH,
    SCENARIOS,
    SCENARIOS_BY_ID,
    AppliesTo,
    GlossaryTerm,
    HelpArticleRef,
    ScenarioEntry,
    TaxDeductible,
)
from myntos.domain.kontohjelp.en_synonyms import expand_query_token_groups
from myntos.domain.kontohjelp.search import (
    _build_prepared_field,
    _normalize_text,
    _score_account,
    _score_glossary,
    _score_scenario,
    tokenize_norwegian,
)
from myntos.domain.ledger.chart import (
    KNOWN_ACCOUNTS,
    LANDBRUK_ACCOUNTS_BY_NUMBER,
    STANDARD_ACCOUNTS,
    SeedAccount,
)
from myntos.domain.ledger.models import Account, AccountType

KontohjelpCategory = Literal["alle", "scenario", "konto", "ordbok"]

MAX_QUERY_LENGTH = 500
MAX_QUERY_TOKENS = 40

_STANDARD_NUMBERS: frozenset[str] = frozenset(a.number for a in STANDARD_ACCOUNTS)

_UNREGISTERED_VAT_NOTE = (
    "Selskapet er ikke mva-registrert: bruk kode 0 (ingen mva) ved ordinære kjøp og salg. "
    "Merk at kjøp av fjernleverbare tjenester fra utlandet over 2 000 kr i kvartalet likevel "
    "utløser omvendt avgiftsplikt."
)

ACCOUNT_CLASS_LABELS: dict[str, str] = {
    "1": "Klasse 1: Eiendeler",
    "2": "Klasse 2: Egenkapital og gjeld",
    "3": "Klasse 3: Salgs- og driftsinntekter",
    "4": "Klasse 4: Varekostnad",
    "5": "Klasse 5: Lønnskostnad",
    "6": "Klasse 6: Annen driftskostnad",
    "7": "Klasse 7: Annen driftskostnad",
    "8": "Klasse 8: Finans, skatt og resultatdisponering",
}


@dataclass(frozen=True)
class AccountOption:
    """Short account reference shown beside a scenario."""

    number: str
    description: str
    in_company_chart: bool | None = None


@dataclass(frozen=True)
class ScenarioMatch:
    """One «Hvilken konto?» scenario, optionally enriched for a specific company."""

    id: str
    title: str
    keywords: tuple[str, ...]
    summary: str
    recommended_account: str
    recommended_account_name: str
    alternative_accounts: tuple[AccountOption, ...]
    vat_rule: str
    vat_note_for_company: str | None
    tax_deductible: TaxDeductible
    applies_to: AppliesTo
    applies_to_company: bool | None
    in_company_chart: bool | None
    legal_ref: str
    app_path: str
    score: int = 0


@dataclass(frozen=True)
class AccountMatch:
    """One NS 4102 account from the public chart or a company's live kontoplan."""

    number: str
    description: str
    account_type: AccountType
    account_class: str
    is_active: bool
    is_custom: bool
    in_company_chart: bool
    is_standard_seed: bool
    score: int = 0


@dataclass(frozen=True)
class RouteHelpBundle:
    """Curated contextual help for one Myntos page route."""

    route: str
    matched_route: str
    page_title: str
    summary: str
    scenarios: tuple[ScenarioMatch, ...]
    glossary: tuple[GlossaryTerm, ...]
    help_articles: tuple[HelpArticleRef, ...]


@dataclass(frozen=True)
class CompanyKontohjelpContext:
    """Company metadata returned with company-scoped Kontohjelp searches."""

    company_id: int
    organisation_form: str | None
    vat_registered: bool
    landbruk: bool
    active_account_count: int


@dataclass(frozen=True)
class KontohjelpResult:
    """Full structured answer for a Kontohjelp lookup."""

    query: str
    category: KontohjelpCategory
    scenarios: tuple[ScenarioMatch, ...]
    accounts: tuple[AccountMatch, ...]
    glossary: tuple[GlossaryTerm, ...]
    route_context: RouteHelpBundle | None = None
    company_context: CompanyKontohjelpContext | None = None


def _normalize_org_form(organisation_form: str | None) -> Literal["AS", "ENK"] | None:
    if organisation_form is None:
        return None
    upper = organisation_form.strip().upper()
    if upper in {"AS", "ASA"}:
        return "AS"
    if upper == "ENK":
        return "ENK"
    return None


def normalize_route(route_path: str) -> str:
    """Normalize a page route path to lowercase leading/trailing slash form (e.g. ``/faktura/``)."""
    cleaned = route_path.strip().split("?", 1)[0].split("#", 1)[0]
    parts = [segment.lower() for segment in cleaned.split("/") if segment]
    if not parts:
        return "/"
    return f"/{'/'.join(parts)}/"


def _account_description_lookup(number: str, company_by_number: dict[str, Account] | None) -> str:
    if company_by_number is not None and number in company_by_number:
        return company_by_number[number].description
    known = KNOWN_ACCOUNTS.get(number)
    return known.description if known is not None else f"Konto {number}"


def _enrich_scenario(
    entry: ScenarioEntry,
    *,
    company_by_number: dict[str, Account] | None,
    org_form: Literal["AS", "ENK"] | None,
    vat_registered: bool | None,
    score: int = 0,
) -> ScenarioMatch:
    rec_in_chart: bool | None = None
    if company_by_number is not None:
        acc = company_by_number.get(entry.recommended_account)
        rec_in_chart = acc is not None and acc.is_active

    alternatives = tuple(
        AccountOption(
            number=alt,
            description=_account_description_lookup(alt, company_by_number),
            in_company_chart=(
                None
                if company_by_number is None
                else (alt in company_by_number and company_by_number[alt].is_active)
            ),
        )
        for alt in entry.alternative_accounts
    )

    applies_to_company: bool | None = None
    if org_form is not None:
        applies_to_company = entry.applies_to in {"alle", org_form}

    vat_note = _UNREGISTERED_VAT_NOTE if vat_registered is False else None

    return ScenarioMatch(
        id=entry.id,
        title=entry.title,
        keywords=entry.keywords,
        summary=entry.summary,
        recommended_account=entry.recommended_account,
        recommended_account_name=_account_description_lookup(
            entry.recommended_account, company_by_number
        ),
        alternative_accounts=alternatives,
        vat_rule=entry.vat_rule,
        vat_note_for_company=vat_note,
        tax_deductible=entry.tax_deductible,
        applies_to=entry.applies_to,
        applies_to_company=applies_to_company,
        in_company_chart=rec_in_chart,
        legal_ref=entry.legal_ref,
        app_path=entry.app_path,
        score=score,
    )


def _account_class_label(number: str) -> str:
    return ACCOUNT_CLASS_LABELS.get(number[:1], "Øvrig")


def _account_from_seed(seed: SeedAccount, *, score: int = 0) -> AccountMatch:
    return AccountMatch(
        number=seed.number,
        description=seed.description,
        account_type=seed.account_type,
        account_class=_account_class_label(seed.number),
        is_active=True,
        is_custom=False,
        in_company_chart=False,
        is_standard_seed=seed.number in _STANDARD_NUMBERS,
        score=score,
    )


def _account_from_company(account: Account, *, score: int = 0) -> AccountMatch:
    return AccountMatch(
        number=account.account_number,
        description=account.description,
        account_type=account.account_type,
        account_class=_account_class_label(account.account_number),
        is_active=account.is_active,
        is_custom=account.account_number not in KNOWN_ACCOUNTS,
        in_company_chart=True,
        is_standard_seed=account.account_number in _STANDARD_NUMBERS,
        score=score,
    )


def context_for_route(
    route_path: str,
    *,
    company_accounts: Sequence[Account] | None = None,
    organisation_form: str | None = None,
    vat_registered: bool | None = None,
) -> RouteHelpBundle:
    """Return the curated contextual help bundle for a Myntos page route.

    Unknown or sub-path routes fall back cleanly to their parent section if one
    exists, and otherwise to the overview bundle (``/``).
    """
    normalized = normalize_route(route_path)
    spec = ROUTE_HELP_BY_PATH.get(normalized)
    if spec is None:
        # Match parent route (e.g. /kom-i-gang/fiken/ -> /kom-i-gang/ if listed, else /).
        parts = [p for p in normalized.split("/") if p]
        while parts and spec is None:
            parts.pop()
            candidate = "/" if not parts else f"/{'/'.join(parts)}/"
            spec = ROUTE_HELP_BY_PATH.get(candidate)
    if spec is None:
        spec = ROUTE_HELP_BY_PATH["/"]

    org_form = _normalize_org_form(organisation_form)
    company_by_number = (
        {acc.account_number: acc for acc in company_accounts}
        if company_accounts is not None
        else None
    )

    scenarios: list[ScenarioMatch] = []
    for scenario_id in spec.scenario_ids:
        entry = SCENARIOS_BY_ID.get(scenario_id)
        if entry is None:
            continue
        if org_form is not None and entry.applies_to not in {"alle", org_form}:
            continue
        scenarios.append(
            _enrich_scenario(
                entry,
                company_by_number=company_by_number,
                org_form=org_form,
                vat_registered=vat_registered,
            )
        )

    glossary = tuple(GLOSSARY_BY_ID[gid] for gid in spec.glossary_ids if gid in GLOSSARY_BY_ID)

    return RouteHelpBundle(
        route=normalized,
        matched_route=spec.route,
        page_title=spec.page_title,
        summary=spec.summary,
        scenarios=tuple(scenarios),
        glossary=glossary,
        help_articles=spec.help_articles,
    )


def search_kontohjelp(
    query: str = "",
    *,
    category: KontohjelpCategory | str | None = None,
    company_accounts: Sequence[Account] | None = None,
    company_id: int | None = None,
    organisation_form: str | None = None,
    vat_registered: bool | None = None,
    landbruk: bool | None = None,
    route_path: str | None = None,
    strict_form_filter: bool = True,
) -> KontohjelpResult:
    """Search and rank «Hvilken konto?» scenarios, NS 4102 accounts and glossary terms.

    When ``company_accounts`` is provided, accounts come directly from the
    company's live kontoplan (including custom accounts added on ``/kontoplan/``),
    scenarios indicate whether the recommended account is active in the
    company's chart, and AS/ENK applicability and VAT registration status adapt
    the results.
    """
    resolved_category: KontohjelpCategory = "alle"
    if category == "scenario":
        resolved_category = "scenario"
    elif category == "konto":
        resolved_category = "konto"
    elif category == "ordbok":
        resolved_category = "ordbok"
    cleaned_query = query.strip()[:MAX_QUERY_LENGTH].strip()
    norm_query = _normalize_text(cleaned_query)
    tokens = tuple(dict.fromkeys(tokenize_norwegian(cleaned_query)))[:MAX_QUERY_TOKENS]
    token_groups = expand_query_token_groups(tokens, norm_query)
    query_prepared = _build_prepared_field(norm_query) if norm_query else None
    org_form = _normalize_org_form(organisation_form)
    company_by_number = (
        {acc.account_number: acc for acc in company_accounts}
        if company_accounts is not None
        else None
    )

    # If the user explicitly asks about AS or ENK in the query (either the
    # abbreviation or the full Norwegian word), do not hide the form they asked
    # about even when viewing inside the opposite company type.
    token_set = set(tokens)
    query_mentions_other_form = (
        org_form == "AS" and bool({"enk", "enkeltpersonforetak"} & token_set)
    ) or (org_form == "ENK" and bool({"as", "aksjeselskap", "aksjeselskaper"} & token_set))
    apply_form_filter = (
        strict_form_filter and org_form is not None and not query_mentions_other_form
    )

    # --- Scenarios ---
    scenario_results: list[ScenarioMatch] = []
    if resolved_category in {"alle", "scenario"}:
        for entry in SCENARIOS:
            if apply_form_filter and entry.applies_to not in {"alle", org_form}:
                continue
            if not token_groups:
                scenario_results.append(
                    _enrich_scenario(
                        entry,
                        company_by_number=company_by_number,
                        org_form=org_form,
                        vat_registered=vat_registered,
                        score=0,
                    )
                )
            else:
                score = _score_scenario(
                    entry,
                    token_groups,
                    cleaned_query,
                    org_form,
                    query_prepared=query_prepared,
                )
                if score > 0:
                    scenario_results.append(
                        _enrich_scenario(
                            entry,
                            company_by_number=company_by_number,
                            org_form=org_form,
                            vat_registered=vat_registered,
                            score=score,
                        )
                    )
        if token_groups:
            scenario_results.sort(
                key=lambda item: (-item.score, item.recommended_account, item.title)
            )

    # --- Accounts ---
    account_results: list[AccountMatch] = []
    if resolved_category in {"alle", "konto"}:
        if company_accounts is not None:
            for acc in sorted(company_accounts, key=lambda a: a.account_number):
                if not token_groups:
                    account_results.append(_account_from_company(acc, score=0))
                else:
                    score = _score_account(
                        acc.account_number, acc.description, acc.account_type.value, token_groups
                    )
                    if score > 0:
                        if acc.is_active:
                            score += 15
                        account_results.append(_account_from_company(acc, score=score))
            if token_groups:
                account_results.sort(
                    key=lambda item: (-item.score, not item.is_active, item.number)
                )
            else:
                # Put active accounts ahead of deactivated ones when browsing.
                account_results.sort(key=lambda item: (not item.is_active, item.number))
        else:
            include_farm = bool(token_groups) or bool(landbruk)
            for number in sorted(KNOWN_ACCOUNTS):
                if not include_farm and number in LANDBRUK_ACCOUNTS_BY_NUMBER:
                    continue
                seed = KNOWN_ACCOUNTS[number]
                if not token_groups:
                    account_results.append(_account_from_seed(seed, score=0))
                else:
                    score = _score_account(
                        seed.number, seed.description, seed.account_type.value, token_groups
                    )
                    if score > 0:
                        if seed.number in _STANDARD_NUMBERS:
                            score += 10
                        account_results.append(_account_from_seed(seed, score=score))
            if token_groups:
                account_results.sort(key=lambda item: (-item.score, item.number))

    # --- Glossary ---
    glossary_results: list[GlossaryTerm] = []
    if resolved_category in {"alle", "ordbok"}:
        if not token_groups:
            glossary_results = list(GLOSSARY_TERMS)
        else:
            scored_terms: list[tuple[int, GlossaryTerm]] = []
            for term in GLOSSARY_TERMS:
                score = _score_glossary(term, token_groups)
                if score > 0:
                    scored_terms.append((score, term))
            scored_terms.sort(key=lambda pair: (-pair[0], pair[1].term))
            glossary_results = [term for _, term in scored_terms]

    route_ctx = (
        context_for_route(
            route_path,
            company_accounts=company_accounts,
            organisation_form=organisation_form,
            vat_registered=vat_registered,
        )
        if route_path
        else None
    )

    company_ctx: CompanyKontohjelpContext | None = None
    if company_id is not None and company_accounts is not None:
        company_ctx = CompanyKontohjelpContext(
            company_id=company_id,
            organisation_form=org_form or organisation_form,
            vat_registered=bool(vat_registered),
            landbruk=bool(landbruk),
            active_account_count=sum(1 for a in company_accounts if a.is_active),
        )

    return KontohjelpResult(
        query=cleaned_query,
        category=resolved_category,
        scenarios=tuple(scenario_results),
        accounts=tuple(account_results),
        glossary=tuple(glossary_results),
        route_context=route_ctx,
        company_context=company_ctx,
    )


__all__ = [
    "ACCOUNT_CLASS_LABELS",
    "MAX_QUERY_LENGTH",
    "MAX_QUERY_TOKENS",
    "AccountMatch",
    "AccountOption",
    "CompanyKontohjelpContext",
    "KontohjelpCategory",
    "KontohjelpResult",
    "RouteHelpBundle",
    "ScenarioMatch",
    "_normalize_text",
    "_score_account",
    "_score_glossary",
    "_score_scenario",
    "context_for_route",
    "normalize_route",
    "search_kontohjelp",
    "tokenize_norwegian",
]
