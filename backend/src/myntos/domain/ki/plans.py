"""What a company can buy, and what it gets for it.

A table in code rather than in the database, for the same reason as the
category catalogue: a price is a promise printed on ``/priser/`` and
``/planer/``, and a promise should change in a reviewed commit, not in a row
somebody edited. A subscription or period copies the plan's price and NOK value
allowance onto its own row, so changing a plan here never changes what a company
already paid for in a running period.

**Value-based quotas (NOK internally, % for the user).** Paid KI levels
(«Medium», «Smart» and «Ultra») run on different models with very different
per-token costs, and Løynd's live tiers update automatically as newer models
arrive. In addition, an operator may configure fixed monthly per-company
integration overhead (``KI_QUOTA_MONTHLY_BASE_COST_NOK``) and per-document EHF
costs (``PEPPOL_EHF_UNIT_COST_NOK``) in ``.env`` so direct third-party running
costs are accounted for without exposing contract prices in public code or UI.
Every paid request and configured integration event deducts its NOK cost from
the company's weekly value budget, and the UI and API report only the remaining
percentage (0 to 100 %).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from myntos.core.config import get_settings

#: Merverdiavgift on a service sold in Norway, the general rate. Myntos sells
#: to Norwegian companies only, so there is no other rate to choose between.
VAT_RATE = Decimal("0.25")
CURRENCY = "NOK"
_ORE = Decimal("0.01")
DEFAULT_QUOTA_BUDGET_RATIO = Decimal("0.75")
_MIN_WEEKLY_VALUE_NOK = Decimal("0.01")

#: Monthly Peppol EHF fair-use cap (sent + received) on the free tier (no KI plan).
FREE_EHF_MONTHLY_LIMIT = 100

#: Published date of ``/vilkar/#ki-planer`` recorded on ``ki_subscription.terms_version``
#: whenever an owner explicitly confirms a subscription order or plan change.
CURRENT_TERMS_VERSION = "2026-11-30"


@dataclass(frozen=True)
class Plan:
    """One plan as the page shows it and the invoice or checkout charges it."""

    code: str
    #: Bokmål, shown on /planer/, /priser/ and on the invoice line.
    name: str
    #: Kroner per month, excluding merverdiavgift, as /priser/ prints it for a
    #: company that deducts the VAT.
    price_excl_vat: Decimal
    #: Baseline weekly value budget in NOK (ex. VAT) when no fixed monthly
    #: overhead is configured via ``KI_QUOTA_MONTHLY_BASE_COST_NOK``. Resets
    #: every Monday 00:00 Oslo time; never exposed directly to users (UI shows %).
    weekly_value_nok: Decimal
    #: Relative tier label printed on /planer/ and /priser/ (no token or kr counts).
    quota_label: str
    #: One line for the plan's card.
    summary: str
    #: Whether this plan unlocks the top «Ultra» tier (Vertex AI EU / Gemini).
    includes_ultra: bool = False
    #: Monthly Peppol EHF fair-use cap (sent + received) while this plan is active.
    ehf_monthly_limit: int = FREE_EHF_MONTHLY_LIMIT

    @property
    def monthly_value_nok(self) -> Decimal:
        """Total baseline value budget for a legacy one-off paid month (4 weeks)."""
        return (self.weekly_value_nok * Decimal(4)).quantize(_ORE)

    @property
    def vat(self) -> Decimal:
        return (self.price_excl_vat * VAT_RATE).quantize(_ORE)

    @property
    def price_incl_vat(self) -> Decimal:
        """What is charged with 25 % Norwegian VAT."""
        return self.price_excl_vat + self.vat


PLANS: tuple[Plan, ...] = (
    Plan(
        code="start",
        name="KI Start",
        price_excl_vat=Decimal("49.00"),
        weekly_value_nok=Decimal("9.00"),
        quota_label="Standard ukekvote",
        summary="For enkel og moderat bruk av sterkere KI.",
        includes_ultra=False,
        ehf_monthly_limit=500,
    ),
    Plan(
        code="pluss",
        name="KI Pluss",
        price_excl_vat=Decimal("149.00"),
        weekly_value_nok=Decimal("28.00"),
        quota_label="5× ukekvote",  # noqa: RUF001
        summary="For jevn bruk av KI i den daglige driften.",
        includes_ultra=False,
        ehf_monthly_limit=1500,
    ),
    Plan(
        code="pro",
        name="KI Pro",
        price_excl_vat=Decimal("399.00"),
        weekly_value_nok=Decimal("75.00"),
        quota_label="15× ukekvote",  # noqa: RUF001
        summary="For selskaper som bruker KI aktivt og vil ha «Ultra».",
        includes_ultra=True,
        ehf_monthly_limit=5000,
    ),
    Plan(
        code="ekspert",
        name="KI Ekspert",
        price_excl_vat=Decimal("1999.00"),
        weekly_value_nok=Decimal("375.00"),
        quota_label="80× ukekvote",  # noqa: RUF001
        summary="For større, KI-drevne selskaper med høyt volum.",
        includes_ultra=True,
        ehf_monthly_limit=20000,
    ),
)

_BY_CODE = {plan.code: plan for plan in PLANS}


def by_code(code: str) -> Plan | None:
    return _BY_CODE.get(code)


def effective_ehf_monthly_limit(plan_code: str | None) -> int | None:
    """Monthly Peppol EHF fair-use cap for ``plan_code`` (``None`` = free tier).

    Reads any tier override from ``.env`` first, otherwise falls back to
    :data:`FREE_EHF_MONTHLY_LIMIT` or :attr:`Plan.ehf_monthly_limit`.
    Returns ``None`` when the effective limit is ``0`` (cap disabled).
    """
    settings = get_settings()
    if plan_code is None:
        raw = (
            settings.peppol_ehf_free_monthly_limit
            if settings.peppol_ehf_free_monthly_limit is not None
            else FREE_EHF_MONTHLY_LIMIT
        )
        return raw if raw > 0 else None

    overrides: dict[str, int | None] = {
        "start": settings.peppol_ehf_start_monthly_limit,
        "pluss": settings.peppol_ehf_pluss_monthly_limit,
        "pro": settings.peppol_ehf_pro_monthly_limit,
        "ekspert": settings.peppol_ehf_ekspert_monthly_limit,
    }
    override = overrides.get(plan_code)
    if override is not None:
        return override if override > 0 else None
    plan = by_code(plan_code)
    fallback = plan.ehf_monthly_limit if plan is not None else FREE_EHF_MONTHLY_LIMIT
    return fallback if fallback > 0 else None


def effective_weekly_value_nok(
    plan: Plan,
    *,
    monthly_base_cost_nok: Decimal | None = None,
    budget_ratio: Decimal | None = None,
    ehf_unit_cost_nok: Decimal | None = None,
    ehf_included_monthly_count: int | None = None,
) -> Decimal:
    """Weekly NOK (ex. VAT) usage budget for ``plan`` given runtime ``.env`` settings.

    When ``KI_QUOTA_MONTHLY_BASE_COST_NOK`` is 0, ``KI_QUOTA_BUDGET_RATIO`` is
    at its default (0.75), and no monthly included EHF cost is reserved
    (``PEPPOL_EHF_UNIT_COST_NOK * PEPPOL_EHF_INCLUDED_MONTHLY_COUNT == 0``),
    returns ``plan.weekly_value_nok`` unchanged.

    Otherwise subtracts the configured fixed monthly per-company overhead from
    ``plan.price_excl_vat``, applies ``budget_ratio``, divides across 4 weeks,
    and removes the weekly share of the included monthly EHF buffer
    (``ehf_included_monthly_count * ehf_unit_cost_nok / 4``) from the AI budget
    so the first ``N`` sent/received EHFs each month never reduce the user's
    weekly KI quota percentage.
    """
    settings = get_settings()
    base_cost = (
        settings.ki_quota_monthly_base_cost_nok
        if monthly_base_cost_nok is None
        else monthly_base_cost_nok
    )
    ratio = settings.ki_quota_budget_ratio if budget_ratio is None else budget_ratio
    ehf_cost = settings.peppol_ehf_unit_cost_nok if ehf_unit_cost_nok is None else ehf_unit_cost_nok
    included_ehf = (
        settings.peppol_ehf_included_monthly_count
        if ehf_included_monthly_count is None
        else ehf_included_monthly_count
    )
    ehf_reserve_monthly = max(ehf_cost, Decimal("0.00")) * Decimal(max(included_ehf, 0))
    if base_cost <= 0 and ratio == DEFAULT_QUOTA_BUDGET_RATIO and ehf_reserve_monthly <= 0:
        return plan.weekly_value_nok
    if base_cost <= 0 and ratio == DEFAULT_QUOTA_BUDGET_RATIO:
        base_weekly = plan.weekly_value_nok
    else:
        net_monthly = max(plan.price_excl_vat - max(base_cost, Decimal("0.00")), Decimal("0.00"))
        base_weekly = net_monthly * ratio / Decimal(4)
    weekly = (base_weekly - (ehf_reserve_monthly / Decimal(4))).quantize(
        _ORE, rounding=ROUND_HALF_UP
    )
    return max(weekly, _MIN_WEEKLY_VALUE_NOK)


def effective_monthly_value_nok(
    plan: Plan,
    *,
    monthly_base_cost_nok: Decimal | None = None,
    budget_ratio: Decimal | None = None,
    ehf_unit_cost_nok: Decimal | None = None,
    ehf_included_monthly_count: int | None = None,
) -> Decimal:
    """Four-week NOK (ex. VAT) usage budget for a legacy one-off period."""
    weekly = effective_weekly_value_nok(
        plan,
        monthly_base_cost_nok=monthly_base_cost_nok,
        budget_ratio=budget_ratio,
        ehf_unit_cost_nok=ehf_unit_cost_nok,
        ehf_included_monthly_count=ehf_included_monthly_count,
    )
    return (weekly * Decimal(4)).quantize(_ORE)
