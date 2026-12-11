"""Kontohjelp ("Hvilken konto?"), Regnskapsordbok and route contextual help.

Pure domain data and search/ranking logic with no database tables of its own.
Company-scoped requests pass the company's live ``Account`` rows, organisation
form and VAT registration status so the same catalogue adapts to what is active
in that set of books.
"""

from myntos.domain.kontohjelp.catalogue import (
    GLOSSARY_BY_ID,
    GLOSSARY_TERMS,
    ROUTE_HELP_BY_PATH,
    SCENARIOS,
    SCENARIOS_BY_ID,
    AppliesTo,
    GlossaryTerm,
    HelpArticleRef,
    RouteHelpSpec,
    ScenarioEntry,
    TaxDeductible,
)
from myntos.domain.kontohjelp.service import (
    MAX_QUERY_LENGTH,
    MAX_QUERY_TOKENS,
    AccountMatch,
    CompanyKontohjelpContext,
    KontohjelpCategory,
    KontohjelpResult,
    RouteHelpBundle,
    ScenarioMatch,
    context_for_route,
    normalize_route,
    search_kontohjelp,
)

__all__ = [
    "GLOSSARY_BY_ID",
    "GLOSSARY_TERMS",
    "MAX_QUERY_LENGTH",
    "MAX_QUERY_TOKENS",
    "ROUTE_HELP_BY_PATH",
    "SCENARIOS",
    "SCENARIOS_BY_ID",
    "AccountMatch",
    "AppliesTo",
    "CompanyKontohjelpContext",
    "GlossaryTerm",
    "HelpArticleRef",
    "KontohjelpCategory",
    "KontohjelpResult",
    "RouteHelpBundle",
    "RouteHelpSpec",
    "ScenarioEntry",
    "ScenarioMatch",
    "TaxDeductible",
    "context_for_route",
    "normalize_route",
    "search_kontohjelp",
]
