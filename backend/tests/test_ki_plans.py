"""The KI plans: their arithmetic, and the copy the prerendered pages print.

/priser/ and /ki/ are built ahead of time, so the prices they show are a
copy in ``frontend/src/data/kiplaner.ts``, not an answer from the API. A copy
is a promise that can drift from what the card is charged; this file is what
stops it.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from myntos.core.config import get_settings
from myntos.domain.ki.plans import (
    FREE_EHF_MONTHLY_LIMIT,
    PLANS,
    VAT_RATE,
    by_code,
    effective_ehf_monthly_limit,
    effective_monthly_value_nok,
    effective_weekly_value_nok,
)

_REPO = Path(__file__).resolve().parents[2]
_PRINTED = _REPO / "frontend" / "src" / "data" / "kiplaner.ts"
#: What an answer engine quotes when asked what Myntos costs. Prose, so only
#: the cheapest price is checked: it is the number in the sentence.
_LLMS_TXT = _REPO / "docs" / "agents" / "llms.txt"

_ENTRY = re.compile(
    r"\{\s*code:\s*'(?P<code>[^']+)',\s*"
    r"name:\s*'(?P<name>[^']+)',\s*"
    r"priceExclVat:\s*'(?P<excl>[^']+)',\s*"
    r"priceInclVat:\s*'(?P<incl>[^']+)',\s*"
    r"quotaLabel:\s*'(?P<quota_label>[^']+)',\s*"
    r"summary:\s*'(?P<summary>[^']+)',\s*"
    r"includesUltra:\s*(?P<includes_ultra>true|false),\s*"
    r"ehfMonthlyLimit:\s*(?P<ehf_monthly_limit>\d+),\s*\}",
)
_FREE_EHF = re.compile(r"export const FREE_EHF_MONTHLY_LIMIT = (?P<limit>\d+);")


def _printed() -> list[dict[str, str]]:
    source = _PRINTED.read_text(encoding="utf-8")
    return [match.groupdict() for match in _ENTRY.finditer(source)]


def test_the_pages_print_every_plan_the_checkout_sells_in_the_same_order() -> None:
    printed = _printed()
    assert [entry["code"] for entry in printed] == [plan.code for plan in PLANS]


def test_the_printed_price_name_quota_label_and_line_are_the_backends() -> None:
    for entry in _printed():
        plan = by_code(entry["code"])
        assert plan is not None
        assert entry["name"] == plan.name
        assert Decimal(entry["excl"]) == plan.price_excl_vat
        assert Decimal(entry["incl"]) == plan.price_incl_vat
        assert entry["quota_label"] == plan.quota_label
        assert entry["summary"] == plan.summary
        assert (entry["includes_ultra"] == "true") is plan.includes_ultra
        assert int(entry["ehf_monthly_limit"]) == plan.ehf_monthly_limit
    free_match = _FREE_EHF.search(_PRINTED.read_text(encoding="utf-8"))
    assert free_match is not None
    assert int(free_match.group("limit")) == FREE_EHF_MONTHLY_LIMIT


def test_what_is_paid_is_the_price_with_vat_in_whole_ore() -> None:
    for plan in PLANS:
        assert plan.vat == (plan.price_excl_vat * VAT_RATE).quantize(Decimal("0.01"))
        assert plan.price_incl_vat == plan.price_excl_vat + plan.vat
        assert plan.price_incl_vat.as_tuple().exponent == -2


def test_plans_are_listed_cheapest_first_and_give_more_for_more() -> None:
    prices = [plan.price_excl_vat for plan in PLANS]
    weekly = [plan.weekly_value_nok for plan in PLANS]
    monthly = [plan.monthly_value_nok for plan in PLANS]
    assert prices == sorted(prices)
    assert weekly == sorted(weekly)
    assert len(set(weekly)) == len(weekly)
    assert monthly == [amount * 4 for amount in weekly]
    assert len({plan.code for plan in PLANS}) == len(PLANS)


def test_an_unknown_code_is_no_plan() -> None:
    assert by_code("gratis") is None
    assert by_code("") is None


def test_llms_txt_quotes_the_cheapest_plan_at_its_price() -> None:
    cheapest = PLANS[0].price_excl_vat
    kroner = f"{cheapest:f}".removesuffix(".00").replace(".", ",")
    price_line = next(
        line
        for line in _LLMS_TXT.read_text(encoding="utf-8").splitlines()
        if line.startswith("- **Price.**")
    )
    assert f"from {kroner} kr a month excluding VAT" in price_line


def test_effective_weekly_value_reads_env_base_cost_and_ratio(
    monkeypatch: object,
) -> None:
    # Default (0 base cost, 0.75 ratio) keeps each plan's baseline weekly budget.
    start = by_code("start")
    pluss = by_code("pluss")
    assert start is not None and pluss is not None
    assert effective_weekly_value_nok(start) == start.weekly_value_nok
    assert effective_monthly_value_nok(start) == start.monthly_value_nok

    # Configuring a monthly base overhead in env reduces the remaining weekly
    # budget across every plan while keeping higher plans strictly larger.
    import pytest

    assert isinstance(monkeypatch, pytest.MonkeyPatch)
    monkeypatch.setenv("KI_QUOTA_MONTHLY_BASE_COST_NOK", "17.00")
    monkeypatch.setenv("KI_QUOTA_BUDGET_RATIO", "0.75")
    get_settings.cache_clear()
    try:
        # (49 - 17) * 0.75 / 4 = 6.00; (149 - 17) * 0.75 / 4 = 24.75.
        assert effective_weekly_value_nok(start) == Decimal("6.00")
        assert effective_monthly_value_nok(start) == Decimal("24.00")
        assert effective_weekly_value_nok(pluss) == Decimal("24.75")
        assert effective_weekly_value_nok(pluss) > effective_weekly_value_nok(start)

        # Configuring a per-EHF unit cost pre-funds the included monthly EHF
        # buffer (default 4/month) out of the AI budget so those first 4 EHFs
        # never drop the user's weekly KI quota percentage.
        # Base 5.00 + EHF 1.50 * 4/month (= 1.50/week):
        # Start: (49 - 5) * 0.75 / 4 - 1.50 = 8.25 - 1.50 = 6.75.
        # Pluss: (149 - 5) * 0.75 / 4 - 1.50 = 27.00 - 1.50 = 25.50.
        monkeypatch.setenv("KI_QUOTA_MONTHLY_BASE_COST_NOK", "5.00")
        monkeypatch.setenv("PEPPOL_EHF_UNIT_COST_NOK", "1.50")
        get_settings.cache_clear()
        assert effective_weekly_value_nok(start) == Decimal("6.75")
        assert effective_monthly_value_nok(start) == Decimal("27.00")
        assert effective_weekly_value_nok(pluss) == Decimal("25.50")

        # Setting included count to 0 removes the upfront EHF reserve.
        monkeypatch.setenv("PEPPOL_EHF_INCLUDED_MONTHLY_COUNT", "0")
        get_settings.cache_clear()
        assert effective_weekly_value_nok(start) == Decimal("8.25")

        # Zero base cost with EHF unit cost subtracts the EHF reserve cleanly
        # from plan.weekly_value_nok (9.00 - 1.50 = 7.50).
        monkeypatch.delenv("KI_QUOTA_MONTHLY_BASE_COST_NOK", raising=False)
        monkeypatch.delenv("PEPPOL_EHF_INCLUDED_MONTHLY_COUNT", raising=False)
        get_settings.cache_clear()
        assert effective_weekly_value_nok(start) == Decimal("7.50")
    finally:
        monkeypatch.delenv("KI_QUOTA_MONTHLY_BASE_COST_NOK", raising=False)
        monkeypatch.delenv("KI_QUOTA_BUDGET_RATIO", raising=False)
        monkeypatch.delenv("PEPPOL_EHF_UNIT_COST_NOK", raising=False)
        monkeypatch.delenv("PEPPOL_EHF_INCLUDED_MONTHLY_COUNT", raising=False)
        get_settings.cache_clear()


def test_ehf_monthly_fair_use_caps_scale_by_tier_and_support_env_overrides(
    monkeypatch: object,
) -> None:
    import pytest

    assert FREE_EHF_MONTHLY_LIMIT == 100
    assert effective_ehf_monthly_limit(None) == 100
    tier_limits = [effective_ehf_monthly_limit(plan.code) for plan in PLANS]
    assert tier_limits == [500, 1500, 5000, 20000]
    assert all(limit is not None and limit > FREE_EHF_MONTHLY_LIMIT for limit in tier_limits)

    assert isinstance(monkeypatch, pytest.MonkeyPatch)
    monkeypatch.setenv("PEPPOL_EHF_FREE_MONTHLY_LIMIT", "75")
    monkeypatch.setenv("PEPPOL_EHF_PRO_MONTHLY_LIMIT", "0")
    get_settings.cache_clear()
    try:
        assert effective_ehf_monthly_limit(None) == 75
        assert effective_ehf_monthly_limit("pro") is None
        assert effective_ehf_monthly_limit("start") == 500
    finally:
        monkeypatch.delenv("PEPPOL_EHF_FREE_MONTHLY_LIMIT", raising=False)
        monkeypatch.delenv("PEPPOL_EHF_PRO_MONTHLY_LIMIT", raising=False)
        get_settings.cache_clear()
