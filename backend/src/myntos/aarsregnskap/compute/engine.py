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
        if abs(diff) <= 5:
            rounding_adj = diff
            if curr_leaf["annen_egenkapital"] != 0 or curr_leaf["udekket_tap"] == 0:
                curr_leaf["annen_egenkapital"] += diff
            else:
                curr_leaf["udekket_tap"] -= diff
            curr = _compute_totals(curr_leaf)

    # Ensure rounded disposition sum matches rounded aarsresultat when closed
    # (or when draft has a closing disposition), absorbing any 1-2 kr rounding residual.
    has_disp = any(
        curr_leaf[k] != 0
        for k in (
            "disp_fond",
            "disp_utbytte",
            "disp_konsernbidrag_mottatt",
            "disp_konsernbidrag_avgitt",
            "disp_udekket_tap",
            "disp_annen_egenkapital",
        )
    )
    if has_disp and curr["sum_overfoeringer"] != curr["aarsresultat"]:
        disp_diff = curr["aarsresultat"] - curr["sum_overfoeringer"]
        if abs(disp_diff) <= 2:
            if curr_leaf["disp_annen_egenkapital"] != 0 or curr_leaf["disp_udekket_tap"] == 0:
                curr_leaf["disp_annen_egenkapital"] += disp_diff
            else:
                curr_leaf["disp_udekket_tap"] += disp_diff
            curr = _compute_totals(curr_leaf)
    elif not has_disp and curr["aarsresultat"] != 0:
        # Preview disposition when year is still open so user sees how result will allocate.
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
        # Manual overrides always win per line (lets companies whose prior year
        # was kept outside Myntos enter exact comparative figures).
        for key, val in prior_raw_overrides.items():
            prior_leaf[key] = val
        prior_totals = _compute_totals(prior_leaf)
        # Apply the same 1-5 kr whole-krone rounding residual absorption to the
        # comparative prior-year balance sheet when computed from balanced books
        # (without manual overrides), so RR-0002-U XML never exports an
        # unbalanced fjoraarets balance sheet.
        if (
            has_prior_books
            and not uses_overrides
            and prior_totals["sum_eiendeler"] != prior_totals["sum_egenkapital_og_gjeld"]
        ):
            prior_exact_assets = sum((exact_prior[k] for k in BALANCE_LEAF_KEYS[:23]), ZERO)
            prior_exact_eq_liab = (
                sum((exact_prior[k] for k in BALANCE_LEAF_KEYS[23:] if k != "udekket_tap"), ZERO)
                - exact_prior["udekket_tap"]
            )
            if abs(prior_exact_assets - prior_exact_eq_liab) < Decimal("0.05"):
                prior_diff = (
                    prior_totals["sum_eiendeler"] - prior_totals["sum_egenkapital_og_gjeld"]
                )
                if abs(prior_diff) <= 5:
                    if prior_leaf["annen_egenkapital"] != 0 or prior_leaf["udekket_tap"] == 0:
                        prior_leaf["annen_egenkapital"] += prior_diff
                    else:
                        prior_leaf["udekket_tap"] -= prior_diff
                    prior_totals = _compute_totals(prior_leaf)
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
