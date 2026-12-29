"""Top-level orchestration for deterministic årsregnskap (RR-0002 / RR-0002-U) computation."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from myntos.aarsregnskap.compute.findings import _compute_content_hash, _evaluate_findings
from myntos.aarsregnskap.compute.mapping import _aggregate_year, _compute_totals
from myntos.aarsregnskap.compute.notes import _build_notes
from myntos.aarsregnskap.compute.schema import (
    ALL_OVERRIDE_KEYS,
    BALANCE_LEAF_KEYS,
    OFF_BALANCE_LEAF_KEYS,
    RESULT_LEAF_KEYS,
    ZERO,
)
from myntos.aarsregnskap.compute.statements import _build_statement_lines
from myntos.aarsregnskap.compute.types import (
    ComputedAarsregnskap,
    DraftInput,
    FixedAssetNoteSummary,
    LedgerAccountBalance,
    ShareholderSummary,
    _parse_int,
    round_kr,
)
from myntos.domain.ledger.models import Company

_DISP_KEYS = (
    "disp_fond",
    "disp_utbytte",
    "disp_konsernbidrag_mottatt",
    "disp_konsernbidrag_avgitt",
    "disp_udekket_tap",
    "disp_annen_egenkapital",
)


def _exact_disposition_diff(exact: dict[str, Decimal]) -> Decimal:
    """Exact Decimal difference between årsresultat and sum overføringer/disponeringer."""
    driftsinntekter = exact["salgsinntekt"] + exact["annen_driftsinntekt"]
    driftskostnader = (
        exact["beholdningsendring_varer"]
        + exact["varekostnad"]
        + exact["lonnskostnad"]
        + exact["avskrivning"]
        + exact["nedskrivning"]
        + exact["annen_driftskostnad"]
    )
    finansinntekter = (
        exact["finansinntekt_konsern"]
        + exact["finansinntekt_andre_inv"]
        + exact["renteinntekt_konsern"]
        + exact["annen_renteinntekt"]
        + exact["annen_finansinntekt"]
    )
    finanskostnader = (
        exact["verdireduksjon_fin_instr"]
        + exact["nedskrivning_fin_eiendeler"]
        + exact["rentekostnad_konsern"]
        + exact["annen_rentekostnad"]
        + exact["annen_finanskostnad"]
    )
    aarsresultat = (
        (driftsinntekter - driftskostnader)
        + (finansinntekter - finanskostnader)
        - exact["skattekostnad"]
    )
    sum_overfoeringer = (
        exact["disp_fond"]
        + exact["disp_utbytte"]
        - exact["disp_konsernbidrag_mottatt"]
        + exact["disp_konsernbidrag_avgitt"]
        + exact["disp_udekket_tap"]
        + exact["disp_annen_egenkapital"]
    )
    return abs(aarsresultat - sum_overfoeringer)


def _max_rounding_residual(exact: dict[str, Decimal], keys: tuple[str, ...]) -> int:
    """Maximum whole-krone rounding residual across ``keys`` (up to 0.5 kr per non-zero leaf)."""
    nonzero_leaf_count = sum(1 for k in keys if exact.get(k, ZERO) != ZERO)
    return max(5, nonzero_leaf_count // 2 + 1)


def _absorb_disposition_rounding(
    leaf: dict[str, int], totals: dict[str, int], exact: dict[str, Decimal]
) -> dict[str, int]:
    """Absorb whole-krone disposition rounding residual when exact Decimal books match."""
    if not any(leaf[k] != 0 or exact[k] != ZERO for k in _DISP_KEYS):
        return totals
    if totals["sum_overfoeringer"] == totals["aarsresultat"]:
        return totals
    if _exact_disposition_diff(exact) >= Decimal("0.05"):
        return totals
    disp_diff = totals["aarsresultat"] - totals["sum_overfoeringer"]
    if abs(disp_diff) <= _max_rounding_residual(exact, RESULT_LEAF_KEYS):
        if leaf["disp_annen_egenkapital"] != 0 or (
            leaf["disp_udekket_tap"] == 0 and exact["disp_udekket_tap"] == ZERO
        ):
            leaf["disp_annen_egenkapital"] += disp_diff
        else:
            leaf["disp_udekket_tap"] += disp_diff
        return _compute_totals(leaf)
    return totals


def _absorb_rounding_residual(leaf: dict[str, int], diff: int) -> None:
    """Absorb a small whole-krone rounding residual into retained equity without negatives."""
    if leaf["annen_egenkapital"] != 0 or leaf["udekket_tap"] == 0:
        leaf["annen_egenkapital"] += diff
    else:
        leaf["udekket_tap"] -= diff
    if leaf["annen_egenkapital"] < 0:
        leaf["udekket_tap"] += -leaf["annen_egenkapital"]
        leaf["annen_egenkapital"] = 0
    if leaf["udekket_tap"] < 0:
        leaf["annen_egenkapital"] += -leaf["udekket_tap"]
        leaf["udekket_tap"] = 0


def compute_aarsregnskap(
    *,
    company: Company,
    year: int,
    start_date: date,
    end_date: date,
    year_closed: bool,
    current_movements: list[LedgerAccountBalance],
    current_cumulative: list[LedgerAccountBalance],
    prior_movements: list[LedgerAccountBalance] | None,
    prior_cumulative: list[LedgerAccountBalance] | None,
    draft: DraftInput,
    shareholders: list[ShareholderSummary] | None = None,
    share_count: int | None = None,
    par_value: Decimal | None = None,
    fixed_assets: FixedAssetNoteSummary | None = None,
    today: date | None = None,
    brreg_last_submitted_year: int | None = None,
) -> ComputedAarsregnskap:
    """Compute the complete årsregnskap (RR-0002 / RR-0002-U) and compliance checks."""
    form = (company.organisation_form or "").strip().upper() or None
    mapping = draft.account_mapping or None
    exact_curr, payroll_curr, extras_curr, accounts_by_key, account_assignments = _aggregate_year(
        current_movements, current_cumulative, account_mapping=mapping
    )

    curr_leaf: dict[str, int] = {key: round_kr(val) for key, val in exact_curr.items()}
    # Off-balance-sheet items come from draft notes (garantier / pantstillelser).
    raw_notes = draft.notes or {}
    curr_leaf["garantistillelser"] = _parse_int(raw_notes.get("garantiforpliktelser"), 0)
    curr_leaf["pantstillelser"] = _parse_int(raw_notes.get("pantstillelser_gjeld"), 0)

    curr = _compute_totals(curr_leaf)

    # Check exact Decimal balance vs rounded balance: if the exact Decimal books
    # balance (as double-entry guarantees) and rounding multiple lines to whole
    # NOK produced a small 1-5 kr rounding difference, absorb it cleanly so
    # sumEiendeler == sumEgenkapitalGjeld in Brreg's RR-0002-U validation.
    exact_assets = sum(
        (exact_curr[k] for k in BALANCE_LEAF_KEYS[:23]),
        ZERO,
    )
    exact_eq_liab = (
        sum((exact_curr[k] for k in BALANCE_LEAF_KEYS[23:] if k != "udekket_tap"), ZERO)
        - exact_curr["udekket_tap"]
    )
    exact_diff = abs(exact_assets - exact_eq_liab)
    rounding_adj = 0
    if exact_diff < Decimal("0.05") and curr["sum_eiendeler"] != curr["sum_egenkapital_og_gjeld"]:
        diff = curr["sum_eiendeler"] - curr["sum_egenkapital_og_gjeld"]
        if abs(diff) <= _max_rounding_residual(exact_curr, BALANCE_LEAF_KEYS):
            rounding_adj = diff
            _absorb_rounding_residual(curr_leaf, diff)
            curr = _compute_totals(curr_leaf)

    # Ensure rounded disposition sum matches rounded aarsresultat when exact
    # Decimal books match, absorbing any 1-5 kr whole-krone rounding residual
    # (including closed years whose sub-krone exact disposition rounded to 0).
    has_disp = any(curr_leaf[k] != 0 or exact_curr[k] != ZERO for k in _DISP_KEYS)
    if has_disp:
        curr = _absorb_disposition_rounding(curr_leaf, curr, exact_curr)
    elif not year_closed and curr["aarsresultat"] != 0:
        # Preview disposition only while the year is still open; a closed year
        # without 89xx postings must trigger blocking disponering_stemmer_ikke.
        if curr["aarsresultat"] > 0:
            curr_leaf["disp_annen_egenkapital"] = curr["aarsresultat"]
        else:
            curr_leaf["disp_udekket_tap"] = curr["aarsresultat"]
        curr = _compute_totals(curr_leaf)

    # --- Prior-year comparative figures ---
    has_prior_books = prior_movements is not None and prior_cumulative is not None
    payroll_prior: dict[str, Decimal] | None = None
    prior_raw_overrides = {
        k: int(v) for k, v in (draft.prior_year_overrides or {}).items() if k in ALL_OVERRIDE_KEYS
    }
    uses_overrides = bool(prior_raw_overrides)
    has_prior = has_prior_books or uses_overrides

    prior_values: dict[str, int | None] = {}
    if has_prior:
        if has_prior_books and prior_movements is not None and prior_cumulative is not None:
            exact_prior, payroll_prior, _, _, _ = _aggregate_year(
                prior_movements, prior_cumulative, account_mapping=mapping
            )
            prior_leaf = {key: round_kr(val) for key, val in exact_prior.items()}
        else:
            prior_leaf = dict.fromkeys(
                (*RESULT_LEAF_KEYS, *BALANCE_LEAF_KEYS, *OFF_BALANCE_LEAF_KEYS), 0
            )
        # Drop stale book-derived payroll breakdown when manual/imported overrides
        # govern prior-year P&L (or lonnskostnad is explicitly overridden).
        if uses_overrides or "lonnskostnad" in prior_raw_overrides:
            payroll_prior = None
        # Manual overrides always win per line (lets companies whose prior year
        # was kept outside Myntos enter exact comparative figures).
        for key, val in prior_raw_overrides.items():
            prior_leaf[key] = val
        prior_totals = _compute_totals(prior_leaf)
        # Apply the same 1-5 kr whole-krone rounding residual absorption to the
        # comparative prior-year balance sheet and disposition when computed from
        # balanced books (without manual overrides), so RR-0002-U XML never
        # exports unbalanced fjoraarets totals.
        if has_prior_books and not uses_overrides:
            if prior_totals["sum_eiendeler"] != prior_totals["sum_egenkapital_og_gjeld"]:
                prior_exact_assets = sum((exact_prior[k] for k in BALANCE_LEAF_KEYS[:23]), ZERO)
                prior_exact_eq_liab = (
                    sum(
                        (exact_prior[k] for k in BALANCE_LEAF_KEYS[23:] if k != "udekket_tap"),
                        ZERO,
                    )
                    - exact_prior["udekket_tap"]
                )
                if abs(prior_exact_assets - prior_exact_eq_liab) < Decimal("0.05"):
                    prior_diff = (
                        prior_totals["sum_eiendeler"] - prior_totals["sum_egenkapital_og_gjeld"]
                    )
                    if abs(prior_diff) <= _max_rounding_residual(exact_prior, BALANCE_LEAF_KEYS):
                        _absorb_rounding_residual(prior_leaf, prior_diff)
                        prior_totals = _compute_totals(prior_leaf)
            prior_totals = _absorb_disposition_rounding(prior_leaf, prior_totals, exact_prior)
        prior_values = dict(prior_totals)
    else:
        for key in curr:
            prior_values[key] = None

    # --- Notes ---
    resolved_notes = _build_notes(
        year=year,
        draft=draft,
        current=curr,
        prior=prior_values,
        has_prior=has_prior,
        payroll_curr=payroll_curr,
        payroll_prior=payroll_prior,
        extras_curr=extras_curr,
        shareholders=list(shareholders or ()),
        share_count=share_count,
        par_value=par_value,
        fixed_assets=fixed_assets or FixedAssetNoteSummary(),
    )

    # --- Structured statement rows ---
    (
        result_lines,
        disposition_lines,
        balance_asset_lines,
        balance_equity_liability_lines,
        off_balance_lines,
    ) = _build_statement_lines(
        curr=curr,
        prior_values=prior_values,
        exact_curr=exact_curr,
        accounts_by_key=accounts_by_key,
        has_prior=has_prior,
    )

    # --- Compliance checks (feil = blocks filing, merknad = advisory) ---
    findings, balance_diff, rep = _evaluate_findings(
        form=form,
        year=year,
        end_date=end_date,
        year_closed=year_closed,
        today=today,
        curr=curr,
        prior_values=prior_values,
        draft=draft,
        resolved_notes=resolved_notes,
        has_prior=has_prior,
    )

    # Deterministic content hash over everything sent in RR-0002 + RR-0002-U.
    content_hash = _compute_content_hash(
        company=company,
        year=year,
        start_date=start_date,
        end_date=end_date,
        curr=curr,
        prior_values=prior_values,
        draft=draft,
        confirming_representative=rep,
        resolved_notes=resolved_notes,
    )

    return ComputedAarsregnskap(
        year=year,
        start_date=start_date,
        end_date=end_date,
        year_closed=year_closed,
        organisation_form=form,
        has_prior_year_in_books=has_prior_books,
        uses_prior_year_overrides=uses_overrides,
        result_lines=result_lines,
        disposition_lines=disposition_lines,
        balance_asset_lines=balance_asset_lines,
        balance_equity_liability_lines=balance_equity_liability_lines,
        off_balance_lines=off_balance_lines,
        current_values=curr,
        prior_values=prior_values,
        driftsinntekter=curr["sum_driftsinntekter"],
        driftsresultat=curr["driftsresultat"],
        resultat_for_skatt=curr["resultat_for_skatt"],
        skattekostnad=curr["skattekostnad"],
        aarsresultat=curr["aarsresultat"],
        sum_anleggsmidler=curr["sum_anleggsmidler"],
        sum_omlopsmidler=curr["sum_omlopsmidler"],
        sum_eiendeler=curr["sum_eiendeler"],
        sum_innskutt_egenkapital=curr["sum_innskutt_egenkapital"],
        sum_opptjent_egenkapital=curr["sum_opptjent_egenkapital"],
        sum_egenkapital=curr["sum_egenkapital"],
        sum_langsiktig_gjeld=curr["sum_langsiktig_gjeld"],
        sum_kortsiktig_gjeld=curr["sum_kortsiktig_gjeld"],
        sum_gjeld=curr["sum_gjeld"],
        sum_egenkapital_og_gjeld=curr["sum_egenkapital_og_gjeld"],
        balance_diff=balance_diff,
        rounding_adjustment=rounding_adj,
        notes=resolved_notes,
        draft=draft,
        findings=findings,
        content_hash=content_hash,
        account_assignments=tuple(account_assignments),
        brreg_last_submitted_year=brreg_last_submitted_year,
    )
