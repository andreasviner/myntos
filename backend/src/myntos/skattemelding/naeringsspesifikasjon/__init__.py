"""The næringsspesifikasjon, built from the books: a projection, like the SAF-T file.

Every account in Myntos carries, per financial year, the næringsspesifikasjon
post it belongs to (``AccountGrouping``: SAF-T's ``GroupingCategory`` and
``GroupingCode`` are the næringsspesifikasjon's own sections and posts). So the
result and the balance are the SAF-T snapshot's accounts summed per post, and
the saldo specification is the anleggsregister's
(:func:`myntos.domain.anlegg.saldo.specification`). Nothing here is a second
reading of the ledger: the figures come from :mod:`myntos.saft.service`, which
already decides what an opening balance is and what an ``IB`` voucher counts as.

**Inputs only, never what Skatteetaten derives.** Sums, the year's result,
the skattemessig resultat, a saldo's closing value and its year's depreciation
are all computed by Skatteetaten from what is sent, and a sent value that
differs from its own is ``avvikNaeringsopplysninger`` and a refused melding.
:mod:`myntos.skattemelding.xmlwriter` refuses to write one (``erAvledet`` in
the XSD). Myntos still computes them, the way Skatteetaten's published
calculations do (``github.com/Skatteetaten/skattemeldingen``, ``src/kotlin``),
for two reasons: the person is shown them before anything is sent, and one of
them must be repeated as an input (``fordeltSkattemessigResultat``, which
Skatteetaten refuses when it is more than 1 000 kroner from its own figure).

**The year's depreciation is a rate.** The saldo specification has no field
for an amount depreciated: Skatteetaten computes ``grunnlag x sats``. The law
says «inntil» the group's rate, and a company that took less is saying so by
sending a lower rate. So the rate sent is ``depreciation ÷ grunnlag x 100``,
which the XSD lets carry ten decimals, enough to come back to the same øre.

**Signs.** Each post's amount is sent as the books read it on its own side
(income and liabilities as credit, costs and assets as debit), turned round for
a post Skatteetaten subtracts (``kategori`` ``negativ``: 3300 særavgifter, 2080
udekket tap, 7099). So 2080 with a debit of 5 000 is sent as 5 000, as the
examples send it.

**What is built.** Aksjeselskap (AS, full regnskapsplikt) and enkeltpersonforetak
(ENK, ingen regnskapsplikt or full regnskapsplikt above the regnskapsloven § 1-2
asset threshold). Under ``ingenRegnskapsplikt``, Skatteetaten creates several
result and balance posts itself from specifications (``saldoavskrevetAnleggsmiddel``,
``gevinstOgTapskonto``, ``spesifikasjonAvOmloepsmiddel``): Myntos keeps all posts in
the preview and omits the auto-created ones from the XML when sending the
corresponding specification so Skatteetaten never double-counts them.
"""

from __future__ import annotations

from myntos.skattemelding.naeringsspesifikasjon.builder import (
    _asset_total,
    _equity_changes,
    _form,
    _linear_line,
    _non_depreciable_line,
    _posts,
    _rate,
    _saldi,
    _saldo_line,
    build,
    payout,
)
from myntos.skattemelding.naeringsspesifikasjon.document import (
    _auto_derived_posts,
    _beloep,
    _gain_loss_node,
    _ikke_avskrivbart_node,
    _jordbrukskonto_node,
    _lineaert_node,
    _lines,
    _omloepsmiddel_spec,
    _saldo_node,
    _toemmerkonto_node,
    document,
)
from myntos.skattemelding.naeringsspesifikasjon.types import (
    _CENT,
    _COST_CATEGORIES,
    _EQUITY,
    _HUNDRED,
    _NEGATIVE_SALDO_EQUITY_GROUPS,
    _NEVER_NEGATIVE,
    _RATE,
    _SALDO_BALANCE_POST,
    _TAX,
    ENK_FULL_REGNSKAPSPLIKT_ASSETS,
    FORDELT_ID,
    FORDELT_TOLERANCE,
    GENERAL_RULES,
    SECTIONS,
    SMALL_COMPANY_BALANCE,
    SMALL_COMPANY_BALANCE_PRE_2024,
    SMALL_COMPANY_EMPLOYEES,
    SMALL_COMPANY_REVENUE,
    SMALL_COMPANY_REVENUE_PRE_2024,
    SMALL_COMPANY_RULES,
    ZERO,
    AccountFigures,
    EnkDocumentDetails,
    EquityChange,
    GainLossLine,
    Grunnlag,
    JordbrukskontoSpec,
    LinearAssetLine,
    Naeringsspesifikasjon,
    NonDepreciableAssetLine,
    PermanentDifference,
    Post,
    Regnskapsplikt,
    SaldoLine,
    TemporaryDifferenceInput,
    TemporaryDifferenceLine,
    ToemmerkontoSpec,
    Virksomhetstype,
    _money,
    _Section,
    small_company_thresholds,
)

__all__ = [
    "ENK_FULL_REGNSKAPSPLIKT_ASSETS",
    "FORDELT_ID",
    "FORDELT_TOLERANCE",
    "GENERAL_RULES",
    "SECTIONS",
    "SMALL_COMPANY_BALANCE",
    "SMALL_COMPANY_BALANCE_PRE_2024",
    "SMALL_COMPANY_EMPLOYEES",
    "SMALL_COMPANY_REVENUE",
    "SMALL_COMPANY_REVENUE_PRE_2024",
    "SMALL_COMPANY_RULES",
    "ZERO",
    "_CENT",
    "_COST_CATEGORIES",
    "_EQUITY",
    "_HUNDRED",
    "_NEGATIVE_SALDO_EQUITY_GROUPS",
    "_NEVER_NEGATIVE",
    "_RATE",
    "_SALDO_BALANCE_POST",
    "_TAX",
    "AccountFigures",
    "EnkDocumentDetails",
    "EquityChange",
    "GainLossLine",
    "Grunnlag",
    "JordbrukskontoSpec",
    "LinearAssetLine",
    "Naeringsspesifikasjon",
    "NonDepreciableAssetLine",
    "PermanentDifference",
    "Post",
    "Regnskapsplikt",
    "SaldoLine",
    "TemporaryDifferenceInput",
    "TemporaryDifferenceLine",
    "ToemmerkontoSpec",
    "Virksomhetstype",
    "_Section",
    "_asset_total",
    "_auto_derived_posts",
    "_beloep",
    "_equity_changes",
    "_form",
    "_gain_loss_node",
    "_ikke_avskrivbart_node",
    "_jordbrukskonto_node",
    "_lineaert_node",
    "_linear_line",
    "_lines",
    "_money",
    "_non_depreciable_line",
    "_omloepsmiddel_spec",
    "_posts",
    "_rate",
    "_saldi",
    "_saldo_line",
    "_saldo_node",
    "_toemmerkonto_node",
    "build",
    "document",
    "payout",
    "small_company_thresholds",
]
