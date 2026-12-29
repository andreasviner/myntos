"""Pure Norwegian advanced corporate and partnership tax calculators + RF-1321 XML.

All arithmetic uses exact :class:`decimal.Decimal` with ``ROUND_HALF_UP`` to
øre (two decimals). No database access; fully deterministic and unit-testable.

Covers:
- **SkatteFUNN** (skatteloven § 16-40): 19 % R&D tax credit, 25 000 000 kr
  annual eligible cost cap, 700 kr/hour internal rate cap, 1 850 hours/year
  per employee cap.
- **Konsernbidrag** (skatteloven §§ 10-2 to 10-4): 22 % corporate tax effect
  when within taxable income and > 90 % group ownership, plus balanced NS 4102
  voucher lines preview.
- **Rentebegrensning** (skatteloven § 6-41): 25 % tax-EBITDA cap, 25 MNOK
  group threshold / 5 MNOK related-party threshold outside groups, equity
  escape rule (2 percentage point tolerance), and 10-year carry-forward.
- **DA / ANS deltakerfastsetting** (RF-1215 / RF-1221, skatteloven §§ 10-40 to
  10-45): splits taxable result and net wealth across partners by ownership
  percentage with exact øre remainder allocation, plus withdrawal taxation
  above tax + shielding with 1.72 upward adjustment factor (2026).
- **RF-1321 XML** (skatteforvaltningsloven § 7-10): draft XML summary of
  payments to self-employed contractors. Official Skatteetaten/Altinn XSD
  validation is not bundled in this repository yet, so validate the exported
  XML before filing.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from xml.etree import ElementTree as ET

from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.konsern.errors import InvalidKonsernDataError
from myntos.domain.ledger.posting import quantize_money

ZERO = Decimal("0.00")
HUNDRED = Decimal("100")
_q2 = quantize_money

# Statutory Norwegian constants (2026).
CORPORATE_TAX_RATE = Decimal("0.22")
SKATTEFUNN_CREDIT_RATE = Decimal("0.19")
SKATTEFUNN_ANNUAL_CAP_NOK = Decimal("25000000.00")
SKATTEFUNN_MAX_HOURLY_RATE_NOK = Decimal("700.00")
SKATTEFUNN_MAX_HOURS_PER_PERSON = Decimal("1850.00")

INTEREST_EBITDA_RATE = Decimal("0.25")
INTEREST_GROUP_THRESHOLD_NOK = Decimal("25000000.00")
INTEREST_STANDALONE_THRESHOLD_NOK = Decimal("5000000.00")
INTEREST_EQUITY_ESCAPE_TOLERANCE_PP = Decimal("2.00")
INTEREST_CARRYFORWARD_YEARS = 10

PARTNERSHIP_UPWARD_FACTOR = Decimal("1.72")
MAX_SCHEDULE_ROWS = 500
MAX_SKATTEFUNN_HEADCOUNT = 100_000
MAX_SCHEDULE_AMOUNT = Decimal("999999999999.99")

#: Official Norwegian shielding interest rate (skjermingsrente, percent) for
#: personal shareholders and partners in DA/ANS partnerships (skatteloven
#: §§ 10-12 and 10-42), set annually by Skattedirektoratet in January of the
#: following year.
PARTNER_SHIELDING_RATES_PERCENT: dict[int, Decimal] = {
    2022: Decimal("1.70"),
    2023: Decimal("3.20"),
    2024: Decimal("3.90"),
    2025: Decimal("3.60"),
}
LATEST_KNOWN_SHIELDING_YEAR: int = max(PARTNER_SHIELDING_RATES_PERCENT)
DEFAULT_SHIELDING_RATE_PERCENT: Decimal = PARTNER_SHIELDING_RATES_PERCENT[
    LATEST_KNOWN_SHIELDING_YEAR
]


def partner_shielding_rate_for_year(year: int | None) -> tuple[Decimal, bool, int]:
    """Return ``(rate_percent, is_provisional, source_year)`` for DA/ANS shielding interest.

    Known income years return Skattedirektoratet's official rate with
    ``is_provisional=False``. Future years (not yet officially set) and omitted
    years fall back to the latest known year with ``is_provisional=True`` so
    calculations never silently treat a carry-forward estimate as final. Years
    before the table fall back to the earliest known year with
    ``is_provisional=True``.
    """
    if year is None:
        return DEFAULT_SHIELDING_RATE_PERCENT, True, LATEST_KNOWN_SHIELDING_YEAR
    if year in PARTNER_SHIELDING_RATES_PERCENT:
        return PARTNER_SHIELDING_RATES_PERCENT[year], False, year
    if year > LATEST_KNOWN_SHIELDING_YEAR:
        return DEFAULT_SHIELDING_RATE_PERCENT, True, LATEST_KNOWN_SHIELDING_YEAR
    earliest = min(PARTNER_SHIELDING_RATES_PERCENT)
    return PARTNER_SHIELDING_RATES_PERCENT[earliest], True, earliest


def _dec(raw: Any, *, field: str, default: Decimal | None = None) -> Decimal:
    if raw is None or raw == "":
        if default is not None:
            return default
        raise InvalidKonsernDataError(f"{field} må oppgis")
    if isinstance(raw, (bool, dict, list, tuple, set)):
        raise InvalidKonsernDataError(f"{field} må være et gyldig desimaltall")
    text = str(raw).strip().replace(",", ".")
    if len(text) > 64:
        raise InvalidKonsernDataError(f"{field} må være et endelig tall innenfor tillatt område")
    try:
        val = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise InvalidKonsernDataError(f"{field} må være et gyldig desimaltall") from exc
    if (
        not val.is_finite()
        or abs(val) > MAX_SCHEDULE_AMOUNT
        or (val != ZERO and val.adjusted() < -15)
    ):
        raise InvalidKonsernDataError(f"{field} må være et endelig tall innenfor tillatt område")
    return val


def _non_neg(raw: Any, *, field: str, default: Decimal = ZERO) -> Decimal:
    val = _dec(raw, field=field, default=default)
    if val < ZERO:
        raise InvalidKonsernDataError(f"{field} kan ikke være negativt")
    return val


def _bool(raw: Any, *, default: bool = False) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        return raw.strip().lower() in {"true", "1", "ja", "yes"}
    return bool(raw)


def _str(raw: Any, *, default: str = "", max_len: int = 200) -> str:
    if raw is None:
        return default
    text = str(raw)
    if "\x00" in text:
        raise InvalidKonsernDataError("feltet inneholder ugyldige tegn")
    return text.strip()[:max_len]


# --- 1. SkatteFUNN (skatteloven § 16-40) -----------------------------------------------


def calculate_skattefunn(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Validate input and calculate Norwegian SkatteFUNN 19 % R&D tax credit."""
    project_number = _str(payload.get("project_number"))
    project_name = _str(payload.get("project_name")) or "FoU-prosjekt"
    external_rd_costs = _q2(_non_neg(payload.get("external_rd_costs"), field="Innkjøpt FoU"))
    other_direct_costs = _q2(
        _non_neg(payload.get("other_direct_costs"), field="Andre direkte prosjektkostnader")
    )
    public_grants = _q2(_non_neg(payload.get("public_grants"), field="Annen offentlig støtte"))

    raw_personnel = payload.get("personnel")
    personnel_rows: list[dict[str, Any]] = []
    warnings: list[str] = []

    if isinstance(raw_personnel, list) and len(raw_personnel) > 0:
        if len(raw_personnel) > MAX_SCHEDULE_ROWS:
            raise InvalidKonsernDataError(
                f"SkatteFUNN-skjemaet støtter høyst {MAX_SCHEDULE_ROWS} ansattlinjer"
            )
        for idx, item in enumerate(raw_personnel, start=1):
            if not isinstance(item, Mapping):
                raise InvalidKonsernDataError(f"Ansattlinje {idx} må være et objekt")
            name = _str(item.get("employee_name")) or f"Ansatt {idx}"
            hours = _q2(_non_neg(item.get("hours"), field=f"Timer ({name})"))
            rate = _q2(
                _non_neg(
                    item.get("hourly_rate"),
                    field=f"Timesats ({name})",
                    default=SKATTEFUNN_MAX_HOURLY_RATE_NOK,
                )
            )
            capped_hours = min(hours, SKATTEFUNN_MAX_HOURS_PER_PERSON)
            capped_rate = min(rate, SKATTEFUNN_MAX_HOURLY_RATE_NOK)
            if hours > SKATTEFUNN_MAX_HOURS_PER_PERSON:
                warnings.append(
                    f"{name}: {hours} timer er avkortet til maksgrensen 1 850 timer per år."
                )
            if rate > SKATTEFUNN_MAX_HOURLY_RATE_NOK:
                warnings.append(
                    f"{name}: timesats {rate} kr er avkortet til maksgrensen 700 kr/time."
                )
            eligible = _q2(capped_hours * capped_rate)
            personnel_rows.append(
                {
                    "employee_name": name,
                    "hours": str(hours),
                    "hourly_rate": str(rate),
                    "capped_hours": str(capped_hours),
                    "capped_hourly_rate": str(capped_rate),
                    "eligible_cost_nok": str(eligible),
                }
            )
        eligible_internal = sum((Decimal(row["eligible_cost_nok"]) for row in personnel_rows), ZERO)
    else:
        # Shorthand single-line mode: internal_hours + internal_hourly_rate (+ headcount).
        hours = _q2(_non_neg(payload.get("internal_hours"), field="Interne FoU-timer"))
        rate = _q2(
            _non_neg(
                payload.get("internal_hourly_rate"),
                field="Intern timesats",
                default=SKATTEFUNN_MAX_HOURLY_RATE_NOK,
            )
        )
        headcount_raw = payload.get("employee_count", 1)
        if isinstance(headcount_raw, bool):
            raise InvalidKonsernDataError("Antall ansatte må være et heltall")
        try:
            headcount = int(headcount_raw if headcount_raw is not None else 1)
        except (TypeError, ValueError) as exc:
            raise InvalidKonsernDataError("Antall ansatte må være et heltall") from exc
        if not 1 <= headcount <= MAX_SKATTEFUNN_HEADCOUNT:
            raise InvalidKonsernDataError(
                f"Antall ansatte må være mellom 1 og {MAX_SKATTEFUNN_HEADCOUNT}"
            )
        max_hours = SKATTEFUNN_MAX_HOURS_PER_PERSON * Decimal(headcount)
        capped_hours = min(hours, max_hours)
        capped_rate = min(rate, SKATTEFUNN_MAX_HOURLY_RATE_NOK)
        if hours > max_hours:
            warnings.append(
                f"Interne timer ({hours}) overstiger maksgrensen på {max_hours} timer "
                f"({headcount} ansatte x 1 850 timer)."
            )
        if rate > SKATTEFUNN_MAX_HOURLY_RATE_NOK:
            warnings.append(f"Intern timesats ({rate} kr) er avkortet til maksgrensen 700 kr/time.")
        eligible_internal = _q2(capped_hours * capped_rate)
        if hours > ZERO:
            personnel_rows.append(
                {
                    "employee_name": f"Internt FoU-personell ({headcount} stk)",
                    "hours": str(hours),
                    "hourly_rate": str(rate),
                    "capped_hours": str(capped_hours),
                    "capped_hourly_rate": str(capped_rate),
                    "eligible_cost_nok": str(eligible_internal),
                }
            )

    total_before_cap = _q2(eligible_internal + external_rd_costs + other_direct_costs)
    capped_basis = min(total_before_cap, SKATTEFUNN_ANNUAL_CAP_NOK)
    if total_before_cap > SKATTEFUNN_ANNUAL_CAP_NOK:
        warnings.append(
            "Totale prosjektkostnader overstiger årlig beløpsgrense på 25 000 000 kr "
            "(skatteloven § 16-40) og er avkortet."
        )
    tax_credit = _q2(capped_basis * SKATTEFUNN_CREDIT_RATE)
    if public_grants > ZERO:
        warnings.append(
            "Kontroller samlet offentlig støtte (ESA-støtteintensitet): annen offentlig støtte "
            f"({public_grants} kr) kan gi avkortning dersom total støtte overstiger tillatt grense."
        )

    return {
        "input": {
            "project_number": project_number,
            "project_name": project_name,
            "external_rd_costs": str(external_rd_costs),
            "other_direct_costs": str(other_direct_costs),
            "public_grants": str(public_grants),
            "personnel": personnel_rows,
        },
        "result": {
            "credit_rate_percent": "19.00",
            "annual_cap_nok": str(SKATTEFUNN_ANNUAL_CAP_NOK),
            "max_hourly_rate_nok": str(SKATTEFUNN_MAX_HOURLY_RATE_NOK),
            "max_hours_per_person": str(SKATTEFUNN_MAX_HOURS_PER_PERSON),
            "eligible_internal_nok": str(_q2(eligible_internal)),
            "external_rd_costs_nok": str(external_rd_costs),
            "other_direct_costs_nok": str(other_direct_costs),
            "total_eligible_before_cap_nok": str(total_before_cap),
            "capped_basis_nok": str(_q2(capped_basis)),
            "tax_credit_nok": str(tax_credit),
            "public_grants_nok": str(public_grants),
            "warnings": warnings,
        },
    }


# --- 2. Konsernbidrag (skatteloven §§ 10-2 til 10-4) -----------------------------------


def calculate_konsernbidrag(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Calculate tax-effective vs. non-tax-effective group contribution + voucher preview."""
    direction = _str(payload.get("direction"), default="avgitt").lower()
    if direction not in {"avgitt", "mottatt"}:
        raise InvalidKonsernDataError("Retning for konsernbidrag må være 'avgitt' eller 'mottatt'")

    counterparty_name = _str(payload.get("counterparty_name")) or "Konsernselskap"
    counterparty_orgnr = _str(payload.get("counterparty_orgnr"))
    amount = _q2(_non_neg(payload.get("amount_nok"), field="Konsernbidrag beløp"))
    if amount <= ZERO:
        raise InvalidKonsernDataError("Konsernbidrag beløp må være større enn null")

    with_tax_effect = _bool(payload.get("with_tax_effect"), default=True)
    ownership_over_90 = _bool(payload.get("ownership_over_90_percent"), default=True)

    giver_income_raw = payload.get("giver_taxable_income_before")
    giver_income: Decimal | None = None
    if giver_income_raw is not None and str(giver_income_raw).strip() != "":
        giver_income = _q2(
            _dec(giver_income_raw, field="Givers skattepliktige inntekt før konsernbidrag")
        )

    warnings: list[str] = []
    if with_tax_effect and not ownership_over_90:
        warnings.append(
            "Skatteloven § 10-4 krever mer enn 90 % eier- og stemmeandel ved inntektsårets "
            "utgang for at konsernbidrag skal ha skattemessig virkning."
        )

    if with_tax_effect and ownership_over_90:
        if giver_income is not None:
            deductible_part = min(amount, max(ZERO, giver_income))
            if deductible_part < amount:
                warnings.append(
                    "Givers skattepliktige inntekt dekker ikke hele beløpet; overskytende "
                    f"({amount - deductible_part} kr) behandles uten skatteeffekt."
                )
        else:
            deductible_part = amount
    else:
        deductible_part = ZERO

    non_deductible_part = _q2(amount - deductible_part)
    tax_effect = _q2(deductible_part * CORPORATE_TAX_RATE)
    net_equity_impact = _q2(amount - tax_effect)

    voucher_lines: list[dict[str, str]] = []
    if direction == "avgitt":
        if net_equity_impact > ZERO:
            voucher_lines.append(
                {
                    "account_number": "8930",
                    "account_name": "Konsernbidrag (avgitt, netto etter skatteeffekt)",
                    "debit": str(net_equity_impact),
                    "credit": "0.00",
                }
            )
        if tax_effect > ZERO:
            voucher_lines.append(
                {
                    "account_number": "2500",
                    "account_name": "Betalbar skatt, ikke utlignet (skatteeffekt 22 %)",
                    "debit": str(tax_effect),
                    "credit": "0.00",
                }
            )
        voucher_lines.append(
            {
                "account_number": "2920",
                "account_name": f"Gjeld til selskap i samme konsern ({counterparty_name})",
                "debit": "0.00",
                "credit": str(amount),
            }
        )
    else:
        voucher_lines.append(
            {
                "account_number": "1550",
                "account_name": f"Fordring på selskap i samme konsern ({counterparty_name})",
                "debit": str(amount),
                "credit": "0.00",
            }
        )
        if deductible_part > ZERO:
            voucher_lines.append(
                {
                    "account_number": "8930",
                    "account_name": "Mottatt konsernbidrag med skatteeffekt (netto 78 %)",
                    "debit": "0.00",
                    "credit": str(_q2(deductible_part - tax_effect)),
                }
            )
        if non_deductible_part > ZERO:
            voucher_lines.append(
                {
                    "account_number": "2050",
                    "account_name": "Annen egenkapital (mottatt konsernbidrag uten skatteeffekt)",
                    "debit": "0.00",
                    "credit": str(non_deductible_part),
                }
            )
        if tax_effect > ZERO:
            voucher_lines.append(
                {
                    "account_number": "2500",
                    "account_name": "Betalbar skatt, ikke utlignet (skatteeffekt 22 %)",
                    "debit": "0.00",
                    "credit": str(tax_effect),
                }
            )

    sum_debit = sum((Decimal(ln["debit"]) for ln in voucher_lines), ZERO)
    sum_credit = sum((Decimal(ln["credit"]) for ln in voucher_lines), ZERO)

    return {
        "input": {
            "direction": direction,
            "counterparty_name": counterparty_name,
            "counterparty_orgnr": counterparty_orgnr,
            "amount_nok": str(amount),
            "with_tax_effect": with_tax_effect,
            "ownership_over_90_percent": ownership_over_90,
            "giver_taxable_income_before": str(giver_income) if giver_income is not None else None,
        },
        "result": {
            "tax_rate_percent": "22.00",
            "gross_amount_nok": str(amount),
            "with_tax_effect_nok": str(_q2(deductible_part)),
            "without_tax_effect_nok": str(non_deductible_part),
            "tax_effect_nok": str(tax_effect),
            "net_equity_impact_nok": str(net_equity_impact),
            "voucher_balanced": sum_debit == sum_credit,
            "voucher_total_nok": str(_q2(sum_debit)),
            "voucher_lines": voucher_lines,
            "warnings": warnings,
        },
    }


# --- 3. Rentebegrensning (skatteloven § 6-41) ------------------------------------------


def calculate_rentebegrensning(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Check Norwegian interest deduction limitation (skatteloven § 6-41)."""
    is_in_group = _bool(payload.get("is_in_group"), default=True)
    net_interest = _q2(
        _non_neg(payload.get("net_interest_expense_nok"), field="Netto rentekostnad")
    )
    related_interest = _q2(
        _non_neg(
            payload.get("related_party_net_interest_nok"),
            field="Netto renter til nærstående",
        )
    )
    if related_interest > net_interest > ZERO:
        related_interest = net_interest

    # Allow passing tax_ebitda_nok directly or deriving from ordinary income + depreciation.
    if payload.get("tax_ebitda_nok") is not None and str(payload.get("tax_ebitda_nok")).strip():
        tax_ebitda = _q2(_dec(payload.get("tax_ebitda_nok"), field="Skattemessig EBITDA"))
        ordinary_income = None
        tax_depr = ZERO
    else:
        ordinary_income = _q2(
            _dec(
                payload.get("ordinary_taxable_income_nok"),
                field="Alminnelig inntekt før rentebegrensning",
                default=ZERO,
            )
        )
        tax_depr = _q2(
            _non_neg(payload.get("tax_depreciation_nok"), field="Skattemessige avskrivninger")
        )
        tax_ebitda = _q2(ordinary_income + net_interest + tax_depr)

    eq_company_raw = payload.get("equity_ratio_company_percent")
    eq_group_raw = payload.get("equity_ratio_group_percent")
    eq_company = (
        _q2(_dec(eq_company_raw, field="Egenkapitalandel selskap (%)"))
        if eq_company_raw is not None and str(eq_company_raw).strip() != ""
        else None
    )
    eq_group = (
        _q2(_dec(eq_group_raw, field="Egenkapitalandel konsern (%)"))
        if eq_group_raw is not None and str(eq_group_raw).strip() != ""
        else None
    )

    threshold = INTEREST_GROUP_THRESHOLD_NOK if is_in_group else INTEREST_STANDALONE_THRESHOLD_NOK
    ebitda_cap = _q2(max(ZERO, tax_ebitda) * INTEREST_EBITDA_RATE)

    equity_escape_applies = False
    if is_in_group and eq_company is not None and eq_group is not None:
        equity_escape_applies = eq_company >= (eq_group - INTEREST_EQUITY_ESCAPE_TOLERANCE_PP)

    above_threshold = net_interest > threshold
    notes: list[str] = []

    if not above_threshold:
        disallowed = ZERO
        notes.append(
            f"Netto rentekostnad ({net_interest} kr) er innenfor terskelbeløpet på "
            f"{threshold} kr - ingen rentebegrensning utløses."
        )
    elif equity_escape_applies:
        disallowed = ZERO
        notes.append(
            "Balansebasert unntaksregel (skatteloven § 6-41 åttende ledd) er oppfylt "
            "(egenkapitalandel minst på nivå med konsernet minus 2 prosentpoeng)."
        )
    else:
        raw_excess = max(ZERO, _q2(net_interest - ebitda_cap))
        # Outside a group, only related-party interest can be disallowed.
        disallowed = raw_excess if is_in_group else min(raw_excess, related_interest)
        if disallowed > ZERO:
            notes.append(
                f"Avskåret rentefradrag på {disallowed} kr kan fremføres i inntil "
                f"{INTEREST_CARRYFORWARD_YEARS} år (skatteloven § 6-41)."
            )
        else:
            notes.append(
                "Netto rentekostnad ligger innenfor 25 % av skattemessig EBITDA - "
                "fullt rentefradrag."
            )

    deductible = _q2(net_interest - disallowed)
    return {
        "input": {
            "is_in_group": is_in_group,
            "net_interest_expense_nok": str(net_interest),
            "related_party_net_interest_nok": str(related_interest),
            "tax_ebitda_nok": str(tax_ebitda),
            "ordinary_taxable_income_nok": (
                str(ordinary_income) if ordinary_income is not None else None
            ),
            "tax_depreciation_nok": str(tax_depr),
            "equity_ratio_company_percent": str(eq_company) if eq_company is not None else None,
            "equity_ratio_group_percent": str(eq_group) if eq_group is not None else None,
        },
        "result": {
            "threshold_nok": str(threshold),
            "above_threshold": above_threshold,
            "ebitda_cap_rate_percent": "25.00",
            "tax_ebitda_nok": str(tax_ebitda),
            "ebitda_cap_nok": str(ebitda_cap),
            "equity_escape_applies": equity_escape_applies,
            "deductible_interest_nok": str(deductible),
            "disallowed_interest_nok": str(disallowed),
            "carryforward_years": INTEREST_CARRYFORWARD_YEARS,
            "notes": notes,
        },
    }


# --- 4. DA / ANS Deltakerfastsetting (RF-1215 / RF-1221) -------------------------------


def _allocate_exact(total: Decimal, weights: Sequence[Decimal]) -> list[Decimal]:
    """Split ``total`` proportionally across ``weights`` (summing to 100) with exact øre sum."""
    if not weights:
        return []
    raw_shares = [_q2(total * w / HUNDRED) for w in weights]
    remainder = _q2(total - sum(raw_shares, ZERO))
    if remainder != ZERO:
        largest_idx = max(range(len(weights)), key=lambda i: weights[i])
        raw_shares[largest_idx] = _q2(raw_shares[largest_idx] + remainder)
    return raw_shares


def _optional_year(payload: Mapping[str, Any], explicit: int | None) -> int | None:
    if explicit is not None:
        return explicit
    raw = payload.get("financial_year", payload.get("inntektsaar"))
    if raw is None or raw == "":
        return None
    try:
        year = int(str(raw).strip())
    except ValueError as exc:
        raise InvalidKonsernDataError("Inntektsår må være et heltall") from exc
    if not 2000 <= year <= 2100:
        raise InvalidKonsernDataError("Inntektsår må være mellom 2000 og 2100")
    return year


def calculate_deltakerfastsetting(
    payload: Mapping[str, Any], *, financial_year: int | None = None
) -> dict[str, Any]:
    """Split DA/ANS taxable result, wealth and withdrawals across partners (RF-1215 helper)."""
    taxable_result = _q2(
        _dec(payload.get("company_taxable_result_nok"), field="Selskapets skattepliktige resultat")
    )
    net_wealth = _q2(
        _dec(
            payload.get("company_net_wealth_nok"),
            field="Selskapets netto formue",
            default=ZERO,
        )
    )
    resolved_year = _optional_year(payload, financial_year)
    raw_shielding = payload.get("shielding_rate_percent")
    notes: list[str] = []
    if raw_shielding is not None and raw_shielding != "":
        shielding_rate = _q2(_non_neg(raw_shielding, field="Skjermingsrente (%)"))
        if shielding_rate > HUNDRED:
            raise InvalidKonsernDataError(
                "Skjermingsrente (%) må være et endelig tall innenfor tillatt område"
            )
        shielding_rate_provisional = False
        shielding_rate_source_year = resolved_year
    else:
        (
            shielding_rate,
            shielding_rate_provisional,
            shielding_rate_source_year,
        ) = partner_shielding_rate_for_year(resolved_year)
        if shielding_rate_provisional:
            if resolved_year is not None:
                notes.append(
                    f"Skjermingsrenten for {resolved_year} er ikke fastsatt i tabellen ennå. "
                    f"Foreløpig sats {shielding_rate} % fra {shielding_rate_source_year} er brukt."
                )
            else:
                notes.append(
                    f"Inntektsår og skjermingsrente ble ikke oppgitt. Foreløpig sats "
                    f"{shielding_rate} % fra {shielding_rate_source_year} er brukt."
                )

    raw_partners = payload.get("partners")
    if not isinstance(raw_partners, list) or len(raw_partners) == 0:
        raise InvalidKonsernDataError("Oppgi minst en deltaker for deltakerfastsetting")
    if len(raw_partners) > MAX_SCHEDULE_ROWS:
        raise InvalidKonsernDataError(
            f"Deltakerfastsetting støtter høyst {MAX_SCHEDULE_ROWS} deltakere"
        )

    parsed: list[dict[str, Any]] = []
    weights: list[Decimal] = []
    for idx, item in enumerate(raw_partners, start=1):
        if not isinstance(item, Mapping):
            raise InvalidKonsernDataError(f"Deltaker {idx} må være et objekt")
        name = _str(item.get("name"))
        if not name:
            raise InvalidKonsernDataError(f"Navn mangler for deltaker {idx}")
        pct = _q2(_non_neg(item.get("ownership_percent"), field=f"Eierandel ({name})"))
        if pct <= ZERO or pct > HUNDRED:
            raise InvalidKonsernDataError(
                f"Eierandel for {name} må være mellom 0,01 og 100 prosent"
            )
        work_rem = _q2(
            _non_neg(item.get("work_remuneration_nok"), field=f"Arbeidsgodtgjørelse ({name})")
        )
        withdrawals = _q2(_non_neg(item.get("withdrawals_nok"), field=f"Uttak ({name})"))
        contribution = _q2(
            _non_neg(item.get("capital_contribution_nok"), field=f"Innskudd ({name})")
        )
        shielding_basis = _q2(
            _non_neg(item.get("shielding_basis_nok"), field=f"Skjermingsgrunnlag ({name})")
        )
        # Never retain plaintext 11-digit national IDs.
        ident = _str(item.get("identifier_masked"))
        digits = "".join(ch for ch in ident if ch.isdigit())
        if len(digits) == 11:
            ident = f"{digits[:6]}*****"
        parsed.append(
            {
                "name": name,
                "identifier_masked": ident,
                "ownership_percent": pct,
                "work_remuneration_nok": work_rem,
                "withdrawals_nok": withdrawals,
                "capital_contribution_nok": contribution,
                "shielding_basis_nok": shielding_basis,
            }
        )
        weights.append(pct)

    total_pct = _q2(sum(weights, ZERO))
    if total_pct != _q2(HUNDRED):
        raise InvalidKonsernDataError(
            f"Summen av deltakernes eierandeler må være nøyaktig 100,00 % (er {total_pct} %)"
        )

    result_shares = _allocate_exact(taxable_result, weights)
    wealth_shares = _allocate_exact(net_wealth, weights)

    partner_results: list[dict[str, Any]] = []
    total_tax = ZERO
    total_withdrawals = ZERO
    total_work_rem = ZERO

    for idx, p in enumerate(parsed):
        res_share = result_shares[idx]
        wealth_share = wealth_shares[idx]
        ord_tax = _q2(max(ZERO, res_share) * CORPORATE_TAX_RATE)
        shielding_ded = _q2(p["shielding_basis_nok"] * shielding_rate / HUNDRED)
        # Skatteloven § 10-42: utdeling redusert med skatt på overskuddsandel og skjerming.
        taxable_withdrawal_base = max(ZERO, _q2(p["withdrawals_nok"] - ord_tax - shielding_ded))
        upward_addition = _q2(taxable_withdrawal_base * PARTNERSHIP_UPWARD_FACTOR)
        withdrawal_tax = _q2(upward_addition * CORPORATE_TAX_RATE)
        partner_total_tax = _q2(ord_tax + withdrawal_tax)

        total_tax += partner_total_tax
        total_withdrawals += p["withdrawals_nok"]
        total_work_rem += p["work_remuneration_nok"]

        partner_results.append(
            {
                "name": p["name"],
                "identifier_masked": p["identifier_masked"],
                "ownership_percent": str(p["ownership_percent"]),
                "share_of_result_nok": str(res_share),
                "share_of_wealth_nok": str(wealth_share),
                "work_remuneration_nok": str(p["work_remuneration_nok"]),
                "withdrawals_nok": str(p["withdrawals_nok"]),
                "capital_contribution_nok": str(p["capital_contribution_nok"]),
                "shielding_basis_nok": str(p["shielding_basis_nok"]),
                "shielding_deduction_nok": str(shielding_ded),
                "ordinary_income_tax_nok": str(ord_tax),
                "taxable_withdrawal_base_nok": str(taxable_withdrawal_base),
                "upward_adjusted_addition_nok": str(upward_addition),
                "withdrawal_tax_nok": str(withdrawal_tax),
                "total_estimated_tax_nok": str(partner_total_tax),
            }
        )

    return {
        "input": {
            "company_taxable_result_nok": str(taxable_result),
            "company_net_wealth_nok": str(net_wealth),
            "shielding_rate_percent": str(shielding_rate),
            "partners": [
                {
                    "name": p["name"],
                    "identifier_masked": p["identifier_masked"],
                    "ownership_percent": str(p["ownership_percent"]),
                    "work_remuneration_nok": str(p["work_remuneration_nok"]),
                    "withdrawals_nok": str(p["withdrawals_nok"]),
                    "capital_contribution_nok": str(p["capital_contribution_nok"]),
                    "shielding_basis_nok": str(p["shielding_basis_nok"]),
                }
                for p in parsed
            ],
        },
        "result": {
            "ownership_total_percent": str(total_pct),
            "upward_adjustment_factor": str(PARTNERSHIP_UPWARD_FACTOR),
            "shielding_rate_percent": str(shielding_rate),
            "shielding_rate_provisional": shielding_rate_provisional,
            "shielding_rate_source_year": shielding_rate_source_year,
            "company_taxable_result_nok": str(taxable_result),
            "company_net_wealth_nok": str(net_wealth),
            "total_work_remuneration_nok": str(_q2(total_work_rem)),
            "total_withdrawals_nok": str(_q2(total_withdrawals)),
            "total_estimated_tax_nok": str(_q2(total_tax)),
            "notes": notes,
            "partners": partner_results,
        },
    }


def compute_schedule(
    schedule_kind: str,
    payload: Mapping[str, Any],
    *,
    financial_year: int | None = None,
) -> dict[str, Any]:
    """Dispatch calculation for any of the four advanced tax schedules."""
    if schedule_kind == "skattefunn":
        return calculate_skattefunn(payload)
    if schedule_kind == "konsernbidrag":
        return calculate_konsernbidrag(payload)
    if schedule_kind == "rentebegrensning":
        return calculate_rentebegrensning(payload)
    if schedule_kind == "deltakerfastsetting":
        return calculate_deltakerfastsetting(payload, financial_year=financial_year)
    raise InvalidKonsernDataError(f"Ukjent skatteberegningstype: {schedule_kind!r}")


# --- 5. RF-1321 XML (Betalinger til selvstendig næringsdrivende) -----------------------


@dataclass(frozen=True)
class Rf1321ContractorRow:
    party_id: int
    party_number: str
    name: str
    orgnr: str | None
    address: str | None
    total_excl_vat: Decimal
    voucher_count: int


def render_rf1321_xml(
    *,
    company_name: str,
    company_orgnr: str,
    financial_year: int,
    rows: Sequence[Rf1321ContractorRow],
) -> bytes:
    """Build a draft RF-1321 XML export for payments to self-employed contractors.

    Note: official Skatteetaten/Altinn XSD schema validation is not bundled in
    this repository yet, so validate the exported XML before filing.
    """
    root = ET.Element(
        "melding",
        attrib={
            "skjema": "RF-1321",
            "xmlns": "urn:no:skatteetaten:fastsetting:avgift:rf1321:v1",
        },
    )
    leveranse = ET.SubElement(root, "leveranse")
    ET.SubElement(leveranse, "kildesystem").text = "Myntos"
    ET.SubElement(leveranse, "inntektsaar").text = str(financial_year)

    oppgavegiver = ET.SubElement(leveranse, "oppgavegiver")
    ET.SubElement(oppgavegiver, "organisasjonsnummer").text = strip_illegal_xml_chars(company_orgnr)
    ET.SubElement(oppgavegiver, "navn").text = strip_illegal_xml_chars(company_name)

    mottakere = ET.SubElement(leveranse, "mottakere")
    total_whole_kr = 0
    for row in rows:
        whole_kr = int(row.total_excl_vat.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        total_whole_kr += whole_kr
        mottaker = ET.SubElement(mottakere, "mottaker")
        if row.orgnr:
            ET.SubElement(mottaker, "organisasjonsnummer").text = strip_illegal_xml_chars(row.orgnr)
        ET.SubElement(mottaker, "navn").text = strip_illegal_xml_chars(row.name)
        if row.address:
            ET.SubElement(mottaker, "adresse").text = strip_illegal_xml_chars(row.address)
        ET.SubElement(mottaker, "utbetaltBeloepEksMva").text = str(whole_kr)
        ET.SubElement(mottaker, "antallBilag").text = str(row.voucher_count)

    oppsummering = ET.SubElement(leveranse, "oppsummering")
    ET.SubElement(oppsummering, "antallMottakere").text = str(len(rows))
    ET.SubElement(oppsummering, "sumUtbetaltBeloepEksMva").text = str(total_whole_kr)

    ET.indent(root, space="  ")
    body: bytes = ET.tostring(root, encoding="utf-8")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + body
