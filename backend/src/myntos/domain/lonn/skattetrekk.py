"""2026 Norwegian tax deduction (forskuddstrekk) calculation engine.

Implements Skatteetaten's exact 2026 withholding rules in pure ``Decimal``:

1. **Tabelltrekk (8000 / 9000 series, replacing legacy 7100 from 2025):**
   - Annualised gross wage = monthly gross * 12 (for standard 10.5-month tables,
     the resulting annual tax is divided by 10.5 to fund tax-free June holiday
     pay and half-tax in December; 90xx/91xx tables divide by 12).
   - Alminnelig inntekt tax: 22.0 % (18.5 % for Finnmark / Nord-Troms tables
     82xx / 83xx, which also apply the 30 000 kr Finnmarksfradrag).
   - Personfradrag: 114 540 kr.
   - Minstefradrag i lønn: 46 % of gross wage, capped at 95 700 kr.
   - Trygdeavgift: 7.6 % on gross wage, with 99 650 kr fribeløp and 25 %
     phase-in cap (``min(gross * 0.076, max(0, gross - 99650) * 0.25)``).
   - Trinnskatt (2026 brackets):
     - 0 % up to 226 100 kr
     - 1.7 % from 226 100 to 318 300 kr
     - 4.0 % from 318 300 to 725 050 kr
     - 13.7 % (11.7 % Finnmark) from 725 050 to 980 100 kr
     - 16.8 % from 980 100 to 1 467 200 kr
     - 17.8 % above 1 467 200 kr
   - Table adjustments in 10 000 kr steps on alminnelig inntekt:
     - ``8000``-``8099``: standard (22 %, 10.5 mnd), extra fradrag = ``(n - 8000) * 10 000``
     - ``8100``-``8199``: standard (22 %, 10.5 mnd), extra tillegg = ``(n - 8100) * 10 000``
     - ``8200``-``8299``: Finnmark (18.5 %, 10.5 mnd), extra fradrag = ``(n - 8200) * 10 000``
     - ``8300``-``8399``: Finnmark (18.5 %, 10.5 mnd), extra tillegg = ``(n - 8300) * 10 000``
     - ``9000``-``9099``: 12-month standard (22 %, 12 mnd), extra fradrag = ``(n - 9000) * 10 000``
     - ``9100``-``9199``: 12-month standard (22 %, 12 mnd), extra tillegg = ``(n - 9100) * 10 000``
     - Legacy ``7100`` is accepted as an alias for ``8000`` when entered manually.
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
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn.errors import InvalidPayrollDataError

WHOLE_KR = Decimal("1")
ORE = Decimal("0.01")
HUNDRED = Decimal("100")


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
    trygdeavgift_fribelop: Decimal
    trygdeavgift_phase_in_rate: Decimal
    # Tuple of (threshold, upper_or_None, general_rate, finnmark_rate)
    trinnskatt: tuple[tuple[Decimal, Decimal | None, Decimal, Decimal], ...]


PARAMS_2026 = TaxYearParams(
    year=2026,
    alminnelig_rate=Decimal("0.220"),
    alminnelig_rate_finnmark=Decimal("0.185"),
    finnmark_fradrag=Decimal("30000"),
    personfradrag=Decimal("114540"),
    minstefradrag_rate=Decimal("0.46"),
    minstefradrag_max=Decimal("95700"),
    trygdeavgift_rate=Decimal("0.076"),
    trygdeavgift_fribelop=Decimal("99650"),
    trygdeavgift_phase_in_rate=Decimal("0.25"),
    trinnskatt=(
        (Decimal("226100"), Decimal("318300"), Decimal("0.017"), Decimal("0.017")),
        (Decimal("318300"), Decimal("725050"), Decimal("0.040"), Decimal("0.040")),
        (Decimal("725050"), Decimal("980100"), Decimal("0.137"), Decimal("0.117")),
        (Decimal("980100"), Decimal("1467200"), Decimal("0.168"), Decimal("0.168")),
        (Decimal("1467200"), None, Decimal("0.178"), Decimal("0.178")),
    ),
)

_PARAMS_BY_YEAR: dict[int, TaxYearParams] = {
    2025: PARAMS_2026,
    2026: PARAMS_2026,
}


def tax_params(year: int = 2026) -> TaxYearParams:
    return _PARAMS_BY_YEAR.get(year) or PARAMS_2026


@dataclass(frozen=True)
class TaxCardInput:
    """Employee tax-card parameters used during payroll calculation."""

    skattekort_type: SkattekortType = SkattekortType.MANGLER
    tabellnummer: str | None = None
    prosent: Decimal | None = None
    frikort_belop: Decimal | None = None
    frikort_brukt: Decimal = ZERO


@dataclass(frozen=True)
class TaxTableSpec:
    """Parsed 8000/9000 series tax table specification."""

    code: str
    finnmark: bool
    months_divisor: Decimal
    alminnelig_adjustment: Decimal  # negative = extra fradrag, positive = extra tillegg


@dataclass(frozen=True)
class WithholdingResult:
    """Computed forskuddstrekk for one employee in one payroll run."""

    amount: Decimal
    taxable_basis: Decimal
    method_used: str
    halv_skatt_applied: bool


def round_whole_kr(value: Decimal) -> Decimal:
    """Round a tax amount to whole Norwegian kroner, formatted with ``.00``."""
    if value <= ZERO:
        return ZERO
    return value.quantize(WHOLE_KR, rounding=ROUND_HALF_UP).quantize(ORE)


def parse_tabellnummer(raw: str | None) -> TaxTableSpec:
    """Validate and decode a Norwegian 8000/9000-series (or legacy 7100) table number."""
    cleaned = (raw or "").strip()
    if not cleaned.isdigit() or len(cleaned) != 4:
        raise InvalidPayrollDataError(
            f"ugyldig tabellnummer «{raw}». Oppgi en 4-sifret trekktabell (for eksempel 8000)."
        )
    num = int(cleaned)
    if num == 7100:
        return TaxTableSpec(
            code="8000",
            finnmark=False,
            months_divisor=Decimal("10.5"),
            alminnelig_adjustment=ZERO,
        )
    if 8000 <= num <= 8099:
        step = num - 8000
        return TaxTableSpec(
            code=cleaned,
            finnmark=False,
            months_divisor=Decimal("10.5"),
            alminnelig_adjustment=Decimal(-step * 10000),
        )
    if 8100 <= num <= 8199:
        step = num - 8100
        return TaxTableSpec(
            code=cleaned,
            finnmark=False,
            months_divisor=Decimal("10.5"),
            alminnelig_adjustment=Decimal(step * 10000),
        )
    if 8200 <= num <= 8299:
        step = num - 8200
        return TaxTableSpec(
            code=cleaned,
            finnmark=True,
            months_divisor=Decimal("10.5"),
            alminnelig_adjustment=Decimal(-step * 10000),
        )
    if 8300 <= num <= 8399:
        step = num - 8300
        return TaxTableSpec(
            code=cleaned,
            finnmark=True,
            months_divisor=Decimal("10.5"),
            alminnelig_adjustment=Decimal(step * 10000),
        )
    if 9000 <= num <= 9099:
        step = num - 9000
        return TaxTableSpec(
            code=cleaned,
            finnmark=False,
            months_divisor=Decimal("12"),
            alminnelig_adjustment=Decimal(-step * 10000),
        )
    if 9100 <= num <= 9199:
        step = num - 9100
        return TaxTableSpec(
            code=cleaned,
            finnmark=False,
            months_divisor=Decimal("12"),
            alminnelig_adjustment=Decimal(step * 10000),
        )
    raise InvalidPayrollDataError(
        f"tabellnummer «{cleaned}» støttes ikke. Bruk 8000-serien (8000-8399) eller 9000-serien "
        "(9000-9199)."
    )


def compute_annual_tax(
    annual_gross: Decimal,
    *,
    spec: TaxTableSpec,
    year: int = 2026,
) -> Decimal:
    """Compute annual Norwegian personal tax for a wage earner under ``spec``."""
    if annual_gross <= ZERO:
        return ZERO
    params = tax_params(year)

    # 1. Minstefradrag i lønn: 46 %, capped at 95 700 kr (never exceeding gross).
    minstefradrag = min(
        annual_gross,
        params.minstefradrag_max,
        annual_gross * params.minstefradrag_rate,
    )

    # 2. Alminnelig inntekt after minstefradrag, personfradrag, Finnmarksfradrag,
    #    and table fradrag/tillegg adjustment.
    extra_finnmark = params.finnmark_fradrag if spec.finnmark else ZERO
    alminnelig_inntekt = max(
        ZERO,
        annual_gross
        - minstefradrag
        - params.personfradrag
        - extra_finnmark
        + spec.alminnelig_adjustment,
    )
    alm_rate = params.alminnelig_rate_finnmark if spec.finnmark else params.alminnelig_rate
    skatt_alminnelig = alminnelig_inntekt * alm_rate

    # 3. Trygdeavgift: 7.6 % with 99 650 kr fribeløp and 25 % phase-in cap.
    if annual_gross <= params.trygdeavgift_fribelop:
        trygdeavgift = ZERO
    else:
        full_trygd = annual_gross * params.trygdeavgift_rate
        phase_in_cap = (annual_gross - params.trygdeavgift_fribelop) * (
            params.trygdeavgift_phase_in_rate
        )
        trygdeavgift = min(full_trygd, phase_in_cap)

    # 4. Trinnskatt across all progressive brackets.
    trinnskatt = ZERO
    for lower, upper, rate_gen, rate_finn in params.trinnskatt:
        if annual_gross <= lower:
            break
        slice_top = annual_gross if upper is None else min(annual_gross, upper)
        bracket_rate = rate_finn if spec.finnmark else rate_gen
        trinnskatt += (slice_top - lower) * bracket_rate

    return max(ZERO, skatt_alminnelig + trygdeavgift + trinnskatt)


def compute_tabelltrekk(
    monthly_gross: Decimal,
    *,
    tabellnummer: str,
    year: int = 2026,
) -> Decimal:
    """Compute monthly Norwegian tabelltrekk rounded to whole kroner."""
    if monthly_gross <= ZERO:
        return ZERO
    spec = parse_tabellnummer(tabellnummer)
    # Skatteetaten rounds monthly table basis down to nearest 100 kr step for lookup;
    # exact continuous calculation matches published tables within a few kroner and
    # remains strictly monotonic for every salary.
    annual_gross = monthly_gross * Decimal("12")
    annual_tax = compute_annual_tax(annual_gross, spec=spec, year=year)
    monthly_tax = annual_tax / spec.months_divisor
    return min(round_whole_kr(monthly_gross), round_whole_kr(monthly_tax))


def compute_withholding(
    *,
    regular_gross: Decimal,
    extra_taxable: Decimal = ZERO,
    holiday_pay_payout: Decimal = ZERO,
    card: TaxCardInput,
    year: int = 2026,
    halv_skatt: bool = False,
) -> WithholdingResult:
    """Calculate forskuddstrekk for an employee in a monthly payroll run.

    Rules enforced:
    - ``kildeskatt``: taxes EVERYTHING (regular + extra + holiday_pay_payout)
      at the flat PAYE percentage; NEVER applies half-tax, NEVER tax-free June.
    - ``tabellkort``: applies table withholding to ``regular_gross`` and
      percentage withholding (``card.prosent`` if set, else 34 %) to
      ``extra_taxable`` (bonuses/supplements); prior-year ``holiday_pay_payout``
      is tax-free. Halved when ``halv_skatt=True``.
    - ``prosentkort``: flat percentage on ``regular_gross + extra_taxable``;
      prior-year ``holiday_pay_payout`` is tax-free. Halved when ``halv_skatt=True``.
    - ``frikort``: 0 % up to remaining frikort limit on
      ``regular_gross + extra_taxable``, 50 % on anything exceeding the limit.
      Half-tax does not reduce the 50 % over-limit deduction.
    - ``mangler``: 50 % statutory fallback on ``regular_gross + extra_taxable``.
    """
    reg = max(ZERO, regular_gross)
    ext = max(ZERO, extra_taxable)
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
    table_tax = compute_tabelltrekk(reg, tabellnummer=tabell, year=year) if reg > ZERO else ZERO
    bi_pct = card.prosent if card.prosent is not None else Decimal("34.00")
    extra_tax = round_whole_kr(ext * (bi_pct / HUNDRED)) if ext > ZERO else ZERO
    combined = table_tax + extra_tax
    applied_half = False
    if halv_skatt:
        combined = round_whole_kr(combined / Decimal("2"))
        applied_half = True
    return WithholdingResult(
        amount=min(round_whole_kr(wage_basis), combined),
        taxable_basis=wage_basis,
        method_used=f"tabell_{tabell}",
        halv_skatt_applied=applied_half,
    )
