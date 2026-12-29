"""Norwegian withholding tax (forskuddstrekk) calculation engine (2025-2027).

Implements Skatteetaten's exact withholding rules in pure ``Decimal``:

1. **Tabelltrekk (official Skatteetaten tables for 2025, 2026, and 2027):**
   - Lookups up to 200 000 kr/month read directly from Skatteetaten's published
     monthly wage tables (``data/trekktabeller_<year>.txt.xz``, all 96 tables:
     ``8000``-``8400`` deduction tables, ``9010``-``9400`` addition tables, and
     special tables ``0100``, ``0101``, ``6300``-``7700`` including Finnmark /
     Nord-Troms, 12-month, seafarer, and reduced/zero trygdeavgift tables),
     giving a 0 kr match against Skatteetaten's official schedule.
   - Monthly gross is floored to the nearest 100 kr table bracket before lookup.
   - Above 200 000 kr/month (2.4M+ kr/year, well past the top trinnskatt
     threshold), withholding continues linearly using the exact statutory
     marginal rate for that table and income year.
   - Legacy ``7100`` is accepted as an alias for ``8000`` when entered manually.
   - **No silent year fallback:** requesting a year whose table and statutory
     parameters have not been loaded raises :class:`InvalidPayrollDataError`
     instead of silently computing with another year's schedule.
2. **Prosenttrekk:** flat percentage on taxable gross; halved if ``halv_skatt``
   is requested in November/December.
3. **Frikort:** 0 kr up to ``frikort_belop``, and **50 %** on any amount exceeding
   the remaining frikort balance.
4. **Kildeskatt (PAYE, skatteloven § 19-1 ff.):** flat percentage (typically 25 %)
   on ALL wage and holiday-pay payouts: NEVER eligible for half-tax in Nov/Dec
   and NEVER tax-free on June holiday pay!
5. **Missing tax card (``mangler``):** 50 % statutory fallback
   (skattebetalingsloven § 5-5).

All computed withholding amounts are rounded to whole Norwegian kroner
(``Decimal("1")``, ``ROUND_HALF_UP``) and returned with 2 decimal places
(``Decimal("0.00")``) so ledger lines stay in whole kroner with ``.00`` øre.
"""

from __future__ import annotations

import enum
import functools
import lzma
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Literal

from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn._decimals import check_payroll_decimal
from myntos.domain.lonn.errors import InvalidPayrollDataError

WHOLE_KR = Decimal("1")
ORE = Decimal("0.01")
HUNDRED = Decimal("100")

_DATA_DIR = Path(__file__).parent / "data"
_STEP_KR = 100


class SkattekortType(enum.StrEnum):
    MANGLER = "mangler"
    TABELLKORT = "tabellkort"
    PROSENTKORT = "prosentkort"
    FRIKORT = "frikort"
    KILDESKATT = "kildeskatt"


@dataclass(frozen=True)
class TaxYearParams:
    """Statutory Norwegian income-tax parameters for a calendar year."""

    year: int
    alminnelig_rate: Decimal
    alminnelig_rate_finnmark: Decimal
    finnmark_fradrag: Decimal
    personfradrag: Decimal
    minstefradrag_rate: Decimal
    minstefradrag_max: Decimal
    trygdeavgift_rate: Decimal
    trygdeavgift_lav_rate: Decimal
    trygdeavgift_fribelop: Decimal
    trygdeavgift_phase_in_rate: Decimal
    # Factor converting monthly wage to annualised wage for normal 8000/9000 tables
    # (12.12 in 2025-2026; 12.144 from 2027 per Skatteetaten's holiday-pay adjustment).
    normal_annual_factor: Decimal
    # Tuple of (threshold, upper_or_None, general_rate, finnmark_rate)
    trinnskatt: tuple[tuple[Decimal, Decimal | None, Decimal, Decimal], ...]


PARAMS_2025 = TaxYearParams(
    year=2025,
    alminnelig_rate=Decimal("0.220"),
    alminnelig_rate_finnmark=Decimal("0.185"),
    finnmark_fradrag=Decimal("30000"),
    personfradrag=Decimal("108550"),
    minstefradrag_rate=Decimal("0.46"),
    minstefradrag_max=Decimal("92000"),
    trygdeavgift_rate=Decimal("0.077"),
    trygdeavgift_lav_rate=Decimal("0.051"),
    trygdeavgift_fribelop=Decimal("99650"),
    trygdeavgift_phase_in_rate=Decimal("0.25"),
    normal_annual_factor=Decimal("12.12"),
    trinnskatt=(
        (Decimal("217400"), Decimal("306050"), Decimal("0.017"), Decimal("0.017")),
        (Decimal("306050"), Decimal("697150"), Decimal("0.040"), Decimal("0.040")),
        (Decimal("697150"), Decimal("942400"), Decimal("0.137"), Decimal("0.117")),
        (Decimal("942400"), Decimal("1410750"), Decimal("0.167"), Decimal("0.167")),
        (Decimal("1410750"), None, Decimal("0.177"), Decimal("0.177")),
    ),
)

PARAMS_2026 = TaxYearParams(
    year=2026,
    alminnelig_rate=Decimal("0.220"),
    alminnelig_rate_finnmark=Decimal("0.185"),
    finnmark_fradrag=Decimal("45000"),
    personfradrag=Decimal("114540"),
    minstefradrag_rate=Decimal("0.46"),
    minstefradrag_max=Decimal("95700"),
    trygdeavgift_rate=Decimal("0.076"),
    trygdeavgift_lav_rate=Decimal("0.051"),
    trygdeavgift_fribelop=Decimal("99650"),
    trygdeavgift_phase_in_rate=Decimal("0.25"),
    normal_annual_factor=Decimal("12.12"),
    trinnskatt=(
        (Decimal("226100"), Decimal("318300"), Decimal("0.017"), Decimal("0.017")),
        (Decimal("318300"), Decimal("725050"), Decimal("0.040"), Decimal("0.040")),
        (Decimal("725050"), Decimal("980100"), Decimal("0.137"), Decimal("0.117")),
        (Decimal("980100"), Decimal("1467200"), Decimal("0.168"), Decimal("0.168")),
        (Decimal("1467200"), None, Decimal("0.178"), Decimal("0.178")),
    ),
)

PARAMS_2027 = TaxYearParams(
    year=2027,
    alminnelig_rate=Decimal("0.220"),
    alminnelig_rate_finnmark=Decimal("0.185"),
    finnmark_fradrag=Decimal("45000"),
    personfradrag=Decimal("121155"),
    minstefradrag_rate=Decimal("0.46"),
    minstefradrag_max=Decimal("99550"),
    trygdeavgift_rate=Decimal("0.075"),
    trygdeavgift_lav_rate=Decimal("0.051"),
    trygdeavgift_fribelop=Decimal("99650"),
    trygdeavgift_phase_in_rate=Decimal("0.25"),
    normal_annual_factor=Decimal("12.144"),
    trinnskatt=(
        (Decimal("235150"), Decimal("331050"), Decimal("0.017"), Decimal("0.017")),
        (Decimal("331050"), Decimal("754050"), Decimal("0.040"), Decimal("0.040")),
        (Decimal("754050"), Decimal("1019300"), Decimal("0.137"), Decimal("0.117")),
        (Decimal("1019300"), Decimal("1525900"), Decimal("0.169"), Decimal("0.169")),
        (Decimal("1525900"), None, Decimal("0.179"), Decimal("0.179")),
    ),
)

_PARAMS_BY_YEAR: dict[int, TaxYearParams] = {
    2025: PARAMS_2025,
    2026: PARAMS_2026,
    2027: PARAMS_2027,
}

SUPPORTED_TAX_YEARS: tuple[int, ...] = tuple(sorted(_PARAMS_BY_YEAR))
_MONTHLY_TABLE_PATHS: dict[int, Path] = {
    year: _DATA_DIR / f"trekktabeller_{year}.txt.xz" for year in _PARAMS_BY_YEAR
}


def _supported_years_label() -> str:
    return f"{SUPPORTED_TAX_YEARS[0]}-{SUPPORTED_TAX_YEARS[-1]}"


def tax_params(year: int = 2026) -> TaxYearParams:
    """Return statutory Norwegian income-tax parameters for ``year``.

    Raises :class:`InvalidPayrollDataError` for unsupported years instead of
    silently falling back to another year's tax rates.
    """
    params = _PARAMS_BY_YEAR.get(year)
    if params is None:
        raise InvalidPayrollDataError(
            f"skattesatser og trekktabeller for inntektsåret {year} er ikke lagt inn "
            f"(støttede år: {_supported_years_label()})."
        )
    return params


@dataclass(frozen=True)
class TaxCardInput:
    """Employee tax-card parameters used during payroll calculation."""

    skattekort_type: SkattekortType = SkattekortType.MANGLER
    tabellnummer: str | None = None
    prosent: Decimal | None = None
    frikort_belop: Decimal | None = None
    frikort_brukt: Decimal = ZERO


TrygdeavgiftKind = Literal["standard", "none", "low"]


@dataclass(frozen=True)
class TaxTableSpec:
    """Parsed Norwegian tax table specification (2025+ numbering)."""

    code: str
    finnmark: bool
    months_divisor: Decimal
    alminnelig_adjustment: Decimal  # negative = extra fradrag, positive = extra tillegg
    trygdeavgift_kind: TrygdeavgiftKind = "standard"
    uses_normal_annual_factor: bool = True


# Skatteetaten's 15 special tables alongside the 8000-8400 / 9010-9400 normal tables.
# Each entry maps code -> (finnmark, months_divisor, trygdeavgift_kind).
_SPECIAL_TABLES: dict[str, tuple[bool, Decimal, TrygdeavgiftKind]] = {
    "0100": (False, Decimal("12"), "none"),
    "0101": (False, Decimal("12"), "standard"),
    "6300": (True, Decimal("10.5"), "standard"),
    "6350": (True, Decimal("12"), "standard"),
    "6500": (True, Decimal("12"), "none"),
    "6550": (True, Decimal("10.5"), "none"),
    "6700": (True, Decimal("12"), "low"),
    "7150": (False, Decimal("12"), "standard"),
    "7160": (False, Decimal("12"), "none"),
    "7170": (False, Decimal("10.5"), "none"),
    "7300": (False, Decimal("10.5"), "standard"),
    "7350": (False, Decimal("12"), "standard"),
    "7500": (False, Decimal("12"), "none"),
    "7550": (False, Decimal("10.5"), "none"),
    "7700": (False, Decimal("12"), "low"),
}


@dataclass(frozen=True)
class _MonthlyTaxTable:
    """Contiguous 100 kr monthly withholding lookup table from Skatteetaten."""

    min_grunnlag: int
    max_grunnlag: int
    values: tuple[int, ...]


@functools.lru_cache(maxsize=8)
def _load_monthly_tables(year: int) -> dict[str, _MonthlyTaxTable]:
    """Load Skatteetaten's official monthly wage withholding tables for ``year``."""
    # Validate year first so unsupported years always produce a clear domain error.
    tax_params(year)
    path = _MONTHLY_TABLE_PATHS.get(year)
    if path is None or not path.is_file():
        raise InvalidPayrollDataError(
            f"skattesatser og trekktabeller for inntektsåret {year} er ikke lagt inn "
            f"(støttede år: {_supported_years_label()})."
        )

    raw_tables: dict[str, tuple[int, list[int]]] = {}
    with lzma.open(path, "rt", encoding="ascii") as handle:
        for line in handle:
            if len(line) < 18 or line[4:6] != "10":
                continue
            code = line[:4]
            grunnlag = int(line[6:12])
            trekk = int(line[12:18])
            entry = raw_tables.get(code)
            if entry is None:
                raw_tables[code] = (grunnlag, [trekk])
            else:
                entry[1].append(trekk)

    result: dict[str, _MonthlyTaxTable] = {}
    for code, (min_g, vals) in raw_tables.items():
        max_g = min_g + (len(vals) - 1) * _STEP_KR
        result[code] = _MonthlyTaxTable(
            min_grunnlag=min_g,
            max_grunnlag=max_g,
            values=tuple(vals),
        )
    return result


@dataclass(frozen=True)
class WithholdingResult:
    """Computed forskuddstrekk for one employee in one payroll run."""

    amount: Decimal
    taxable_basis: Decimal
    method_used: str
    halv_skatt_applied: bool


@dataclass(frozen=True)
class VoluntaryExtraTaxResult:
    """Result of layering voluntary extra withholding on top of statutory forskuddstrekk.

    Per skattebetalingsloven § 5-5 andre ledd, an employee may ask the employer
    to withhold *more* tax than the official skattekort prescribes, never *less*.
    ``total_tax`` is always ``>= base_tax`` and ``extra_tax == total_tax - base_tax``.
    """

    total_tax: Decimal
    base_tax: Decimal
    extra_tax: Decimal
    clamped: bool


def round_whole_kr(value: Decimal) -> Decimal:
    """Round a tax amount to whole Norwegian kroner, formatted with ``.00``."""
    value = check_payroll_decimal(value)
    if value <= ZERO:
        return ZERO
    return value.quantize(WHOLE_KR, rounding=ROUND_HALF_UP).quantize(ORE)


def parse_tabellnummer(raw: str | None) -> TaxTableSpec:
    """Validate and decode a Norwegian 2025+ (or legacy 7100) withholding table number.

    Skatteetaten's 2025+ table numbering:
    - ``8000``-``8400`` (steps of 10): 10.5-month deduction tables where the last
      3 digits give the extra deduction in thousands of NOK (``8010`` = 10 000 kr,
      ``8100`` = 100 000 kr, ``8400`` = 400 000 kr).
    - ``9010``-``9400`` (steps of 10): 10.5-month addition tables where the last
      3 digits give the extra addition in thousands of NOK (``9010`` = +10 000 kr,
      ``9400`` = +400 000 kr).
    - Special tables: ``0100``, ``0101``, ``6300``, ``6350``, ``6500``, ``6550``,
      ``6700``, ``7150``, ``7160``, ``7170``, ``7300``, ``7350``, ``7500``,
      ``7550``, ``7700`` (Finnmark / Nord-Troms, 12-month, seafarer, and
      standard-deduction tables).
    - Legacy ``7100`` is accepted as an alias for ``8000``.
    """
    cleaned = (raw or "").strip()
    if not cleaned.isascii() or not cleaned.isdigit() or len(cleaned) != 4:
        raise InvalidPayrollDataError(
            f"ugyldig tabellnummer «{raw}». Oppgi en 4-sifret trekktabell (for eksempel 8000)."
        )
    if cleaned == "7100":
        return TaxTableSpec(
            code="8000",
            finnmark=False,
            months_divisor=Decimal("10.5"),
            alminnelig_adjustment=ZERO,
        )
    if cleaned in _SPECIAL_TABLES:
        finnmark, divisor, trygd_kind = _SPECIAL_TABLES[cleaned]
        return TaxTableSpec(
            code=cleaned,
            finnmark=finnmark,
            months_divisor=divisor,
            alminnelig_adjustment=ZERO,
            trygdeavgift_kind=trygd_kind,
            uses_normal_annual_factor=False,
        )
    num = int(cleaned)
    if 8000 <= num <= 8400 and num % 10 == 0:
        return TaxTableSpec(
            code=cleaned,
            finnmark=False,
            months_divisor=Decimal("10.5"),
            alminnelig_adjustment=Decimal(-(num - 8000) * 1000),
        )
    if 9010 <= num <= 9400 and num % 10 == 0:
        return TaxTableSpec(
            code=cleaned,
            finnmark=False,
            months_divisor=Decimal("10.5"),
            alminnelig_adjustment=Decimal((num - 9000) * 1000),
        )
    raise InvalidPayrollDataError(
        f"tabellnummer «{cleaned}» støttes ikke. Bruk en gyldig trekktabell fra Skatteetaten "
        "(8000-8400, 9010-9400 i trinn på 10, eller spesialtabell som 6300, 7150 eller 7300)."
    )


def _top_marginal_monthly_rate(spec: TaxTableSpec, params: TaxYearParams) -> Decimal:
    """Exact marginal withholding rate per monthly kr above the 200 000 kr table ceiling.

    At 200 000 kr/month (2.4M+ kr/year) every table is above the highest
    trinnskatt bracket and minstefradrag cap, so withholding grows linearly.
    """
    alm_rate = params.alminnelig_rate_finnmark if spec.finnmark else params.alminnelig_rate
    if spec.trygdeavgift_kind == "standard":
        trygd_rate = params.trygdeavgift_rate
    elif spec.trygdeavgift_kind == "low":
        trygd_rate = params.trygdeavgift_lav_rate
    else:
        trygd_rate = ZERO
    _, _, top_gen, top_finn = params.trinnskatt[-1]
    top_trinn = top_finn if spec.finnmark else top_gen
    annual_marginal = alm_rate + trygd_rate + top_trinn
    annual_factor = params.normal_annual_factor if spec.uses_normal_annual_factor else Decimal("12")
    return annual_marginal * annual_factor / spec.months_divisor


def compute_tabelltrekk(
    monthly_gross: Decimal,
    *,
    tabellnummer: str,
    year: int = 2026,
) -> Decimal:
    """Look up monthly Norwegian tabelltrekk in Skatteetaten's official table for ``year``.

    Raises :class:`InvalidPayrollDataError` if ``year`` or ``tabellnummer`` is
    unsupported. Monthly gross is floored to the nearest 100 kr bracket per
    Skatteetaten's table lookup rules; salaries above 200 000 kr/month continue
    linearly at the exact statutory marginal rate for that table and year.
    """
    params = tax_params(year)
    spec = parse_tabellnummer(tabellnummer)
    monthly_gross = check_payroll_decimal(monthly_gross)
    if monthly_gross <= ZERO:
        return ZERO

    tables = _load_monthly_tables(year)
    table = tables.get(spec.code)
    if table is None:
        raise InvalidPayrollDataError(
            f"tabellnummer «{spec.code}» finnes ikke i Skatteetatens trekktabeller for {year}."
        )

    bracket = int(monthly_gross // Decimal(_STEP_KR)) * _STEP_KR
    if bracket < table.min_grunnlag:
        return ZERO

    if bracket <= table.max_grunnlag:
        idx = (bracket - table.min_grunnlag) // _STEP_KR
        tax = Decimal(table.values[idx]).quantize(ORE)
    else:
        base_at_ceiling = Decimal(table.values[-1])
        excess_kr = Decimal(bracket - table.max_grunnlag)
        marginal = _top_marginal_monthly_rate(spec, params)
        tax = round_whole_kr(base_at_ceiling + excess_kr * marginal)

    return min(round_whole_kr(monthly_gross), tax)


def compute_withholding(
    *,
    regular_gross: Decimal,
    extra_taxable: Decimal = ZERO,
    holiday_pay_payout: Decimal = ZERO,
    taxable_holiday_pay: Decimal = ZERO,
    card: TaxCardInput,
    year: int = 2026,
    halv_skatt: bool = False,
    prior_month_regular_gross: Decimal = ZERO,
    prior_month_table_tax: Decimal = ZERO,
    prior_month_table_tax_is_halved: bool = False,
) -> WithholdingResult:
    """Calculate forskuddstrekk for an employee in a monthly payroll run.

    Rules enforced:
    - ``holiday_pay_payout`` is holiday pay earned in a **prior** calendar year
      (trekkfritt under ordinary tax cards per skattebetalingsloven § 5-7 (1) a;
      taxable only under ``kildeskatt``).
    - ``taxable_holiday_pay`` is holiday pay paid out in the **same** calendar
      year it was earned (for example on termination / sluttoppgjør): per
      Skatteetaten rules it is fully taxable (trekkpliktig) under ALL tax cards,
      withheld via the percentage part of a ``tabellkort`` (biinntekt rate) so a
      lump-sum settlement is not over-annualised by 12x in the monthly table.
    - ``kildeskatt``: taxes EVERYTHING (regular + extra + taxable_holiday_pay +
      holiday_pay_payout) at the flat PAYE percentage; NEVER applies half-tax,
      NEVER tax-free June.
    - ``tabellkort``: applies table withholding to ``regular_gross`` and
      percentage withholding (``card.prosent`` if set, else 34 %) to
      ``extra_taxable + taxable_holiday_pay``; prior-year ``holiday_pay_payout``
      is tax-free. Halved when ``halv_skatt=True``. When ``prior_month_regular_gross``
      is positive (prior posted ``tabellkort`` run(s) from the same employer in
      the same calendar month, per skattebetalingsforskriften § 5-10-2 and
      § 5-10-3), table withholding is looked up on the combined monthly regular
      gross minus ``prior_month_table_tax`` (floored at ``0.00``) so splitting a
      month's pay across two runs never under-withholds progressive table tax.
    - ``prosentkort``: flat percentage on
      ``regular_gross + extra_taxable + taxable_holiday_pay``; prior-year
      ``holiday_pay_payout`` is tax-free. Halved when ``halv_skatt=True``.
    - ``frikort``: 0 % up to remaining frikort limit on
      ``regular_gross + extra_taxable + taxable_holiday_pay``, 50 % on anything
      exceeding the limit. Half-tax does not reduce the 50 % over-limit deduction.
    - ``mangler``: 50 % statutory fallback on
      ``regular_gross + extra_taxable + taxable_holiday_pay``.
    """
    regular_gross = check_payroll_decimal(regular_gross)
    extra_taxable = check_payroll_decimal(extra_taxable)
    holiday_pay_payout = check_payroll_decimal(holiday_pay_payout)
    taxable_holiday_pay = check_payroll_decimal(taxable_holiday_pay)
    prior_month_regular_gross = check_payroll_decimal(prior_month_regular_gross)
    prior_month_table_tax = check_payroll_decimal(prior_month_table_tax)
    if card.prosent is not None:
        check_payroll_decimal(
            card.prosent,
            error_message="prosentsats må være mellom 0 og 100",
            max_abs=HUNDRED,
        )
        if card.prosent < ZERO or card.prosent > HUNDRED:
            raise InvalidPayrollDataError("prosentsats må være mellom 0 og 100")
    if card.frikort_belop is not None:
        check_payroll_decimal(card.frikort_belop)
    check_payroll_decimal(card.frikort_brukt)

    reg = max(ZERO, regular_gross)
    ext = max(ZERO, extra_taxable) + max(ZERO, taxable_holiday_pay)
    hol = max(ZERO, holiday_pay_payout)
    wage_basis = reg + ext

    if card.skattekort_type is SkattekortType.KILDESKATT:
        # Kildeskatt (PAYE): flat percentage on all income including holiday pay,
        # never eligible for half-tax in Nov/Dec.
        rate = (card.prosent if card.prosent is not None else Decimal("25.00")) / HUNDRED
        total_basis = wage_basis + hol
        tax = round_whole_kr(total_basis * rate)
        return WithholdingResult(
            amount=min(tax, round_whole_kr(total_basis)),
            taxable_basis=total_basis,
            method_used="kildeskatt",
            halv_skatt_applied=False,
        )

    if wage_basis <= ZERO:
        return WithholdingResult(
            amount=ZERO,
            taxable_basis=ZERO,
            method_used=card.skattekort_type.value,
            halv_skatt_applied=False,
        )

    if card.skattekort_type is SkattekortType.MANGLER:
        tax = round_whole_kr(wage_basis * Decimal("0.50"))
        return WithholdingResult(
            amount=tax,
            taxable_basis=wage_basis,
            method_used="mangler_50_prosent",
            halv_skatt_applied=False,
        )

    if card.skattekort_type is SkattekortType.FRIKORT:
        limit = max(ZERO, card.frikort_belop or ZERO)
        used = max(ZERO, card.frikort_brukt)
        remaining = max(ZERO, limit - used)
        excess = max(ZERO, wage_basis - remaining)
        tax = round_whole_kr(excess * Decimal("0.50")) if excess > ZERO else ZERO
        return WithholdingResult(
            amount=tax,
            taxable_basis=wage_basis,
            method_used="frikort",
            halv_skatt_applied=False,
        )

    if card.skattekort_type is SkattekortType.PROSENTKORT:
        pct = card.prosent if card.prosent is not None else Decimal("50.00")
        raw_tax = wage_basis * (pct / HUNDRED)
        applied_half = False
        if halv_skatt:
            raw_tax = raw_tax / Decimal("2")
            applied_half = True
        tax = min(round_whole_kr(wage_basis), round_whole_kr(raw_tax))
        return WithholdingResult(
            amount=tax,
            taxable_basis=wage_basis,
            method_used="prosentkort",
            halv_skatt_applied=applied_half,
        )

    # TABELLKORT
    tabell = card.tabellnummer or "8000"
    prior_reg = max(ZERO, prior_month_regular_gross)
    prior_tax = max(ZERO, prior_month_table_tax)
    bi_pct = card.prosent if card.prosent is not None else Decimal("34.00")
    extra_tax = round_whole_kr(ext * (bi_pct / HUNDRED)) if ext > ZERO else ZERO
    applied_half = False
    if reg > ZERO and prior_reg > ZERO:
        # skattebetalingsforskriften § 5-10-2 and § 5-10-3: combine regular
        # taxable wages across multiple posted runs in the same calendar month
        # before table lookup, then subtract table tax already withheld.
        combined_table_tax = compute_tabelltrekk(prior_reg + reg, tabellnummer=tabell, year=year)
        if halv_skatt:
            applied_half = True
            if prior_month_table_tax_is_halved:
                combined = max(
                    ZERO,
                    round_whole_kr((combined_table_tax + extra_tax) / Decimal("2")) - prior_tax,
                )
            else:
                incremental_table = max(ZERO, combined_table_tax - prior_tax)
                combined = round_whole_kr((incremental_table + extra_tax) / Decimal("2"))
        else:
            table_tax = max(ZERO, combined_table_tax - prior_tax)
            combined = table_tax + extra_tax
    else:
        table_tax = compute_tabelltrekk(reg, tabellnummer=tabell, year=year) if reg > ZERO else ZERO
        combined = table_tax + extra_tax
        if halv_skatt:
            combined = round_whole_kr(combined / Decimal("2"))
            applied_half = True
    return WithholdingResult(
        amount=min(round_whole_kr(wage_basis), combined),
        taxable_basis=wage_basis,
        method_used=f"tabell_{tabell}",
        halv_skatt_applied=applied_half,
    )


def apply_voluntary_extra_withholding(
    *,
    base_tax: Decimal,
    taxable_base: Decimal,
    extra_tax_amount: Decimal | None = None,
    extra_tax_min_percent: Decimal | None = None,
    target_total_tax: Decimal | None = None,
    employee_name: str | None = None,
    max_payable_before_tax: Decimal | None = None,
) -> VoluntaryExtraTaxResult:
    """Apply voluntary extra withholding (skattebetalingsloven § 5-5 andre ledd).

    One-way guarantee: ``total_tax`` is NEVER reduced below ``base_tax`` from the
    official skattekort.

    When ``target_total_tax`` is supplied, it sets the exact desired total
    withholding (rounded to whole kroner) and supersedes ``extra_tax_amount``
    and ``extra_tax_min_percent``. Values below ``base_tax`` raise
    :class:`InvalidPayrollDataError` because withholding less than the official
    skattekort violates skattebetalingsloven § 5-5.

    Otherwise (using whole-kroner rounding matching ``skattetrekk``):
    1. If ``extra_tax_min_percent`` (> 0) is set and ``taxable_base > 0``:
       ``pct_tax = round_whole_kr(taxable_base * extra_tax_min_percent / 100)``,
       ``target_tax = max(base_tax, pct_tax)``.
       Otherwise ``target_tax = base_tax``.
    2. If ``extra_tax_amount`` (> 0) is set:
       ``desired_tax = target_tax + round_whole_kr(extra_tax_amount)``.
    3. Enforce statutory floor: ``desired_tax = max(base_tax, desired_tax)``.
    4. When ``max_payable_before_tax`` is supplied, clamp voluntary extra tax so
       employee net pay (``max_payable_before_tax - total_tax``) does not go
       below ``0``, without ever reducing below ``base_tax``.
    """
    base_tax = check_payroll_decimal(base_tax)
    taxable_base = check_payroll_decimal(taxable_base)
    if max_payable_before_tax is not None:
        max_payable_before_tax = check_payroll_decimal(max_payable_before_tax)
    statutory_floor = max(ZERO, base_tax)
    if target_total_tax is not None:
        target_total_tax = check_payroll_decimal(
            target_total_tax,
            error_message="oppgi et gyldig skattetrekk i kroner (0 eller høyere)",
        )
        if target_total_tax < ZERO:
            raise InvalidPayrollDataError("skattetrekk denne måneden kan ikke være negativt")
        rounded_target = round_whole_kr(target_total_tax)
        if rounded_target < statutory_floor:
            who = f" for {employee_name}" if employee_name else ""
            raise InvalidPayrollDataError(
                f"skattetrekk{who} ({rounded_target:.0f} kr) kan ikke være lavere enn "
                f"skattekortet ({statutory_floor:.0f} kr) etter skattebetalingsloven § 5-5. "
                "Skal det trekkes mindre, må den ansatte endre skattekortet hos Skatteetaten"
            )
        desired_tax = rounded_target
    else:
        if extra_tax_amount is not None:
            extra_tax_amount = check_payroll_decimal(
                extra_tax_amount,
                error_message="oppgi et gyldig ekstra skattetrekk i kroner (0 eller høyere)",
            )
            if extra_tax_amount < ZERO:
                raise InvalidPayrollDataError(
                    "frivillig ekstra skattetrekk (beløp) kan ikke være negativt"
                )
        if extra_tax_min_percent is not None:
            extra_tax_min_percent = check_payroll_decimal(
                extra_tax_min_percent,
                error_message="minimum skatteprosent må være mellom 0 og 100",
                max_abs=HUNDRED,
            )
            if extra_tax_min_percent < ZERO or extra_tax_min_percent > HUNDRED:
                raise InvalidPayrollDataError("minimum skatteprosent må være mellom 0 og 100")

        eff_pct = (
            extra_tax_min_percent
            if (extra_tax_min_percent is not None and extra_tax_min_percent > ZERO)
            else None
        )
        if eff_pct is not None and taxable_base > ZERO:
            pct_tax = round_whole_kr(taxable_base * (eff_pct / HUNDRED))
            target_tax = max(statutory_floor, pct_tax)
        else:
            target_tax = statutory_floor

        eff_amt = (
            round_whole_kr(extra_tax_amount)
            if (extra_tax_amount is not None and extra_tax_amount > ZERO)
            else ZERO
        )
        desired_tax = max(statutory_floor, target_tax + eff_amt)

    clamped = False
    final_tax = desired_tax
    if desired_tax > statutory_floor and max_payable_before_tax is not None:
        # Floor available cash to whole kroner so total forskuddstrekk remains in
        # whole kroner and net_pay = max_payable_before_tax - final_tax >= 0.
        max_whole_cash = (
            max_payable_before_tax.quantize(WHOLE_KR, rounding=ROUND_DOWN).quantize(ORE)
            if max_payable_before_tax > ZERO
            else ZERO
        )
        ceiling = max(statutory_floor, max_whole_cash)
        if desired_tax > ceiling:
            final_tax = ceiling
            clamped = True

    extra_tax = max(ZERO, final_tax - statutory_floor)
    return VoluntaryExtraTaxResult(
        total_tax=final_tax,
        base_tax=statutory_floor,
        extra_tax=extra_tax,
        clamped=clamped,
    )
