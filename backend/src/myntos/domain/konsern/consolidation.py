"""Group consolidation calculation engine (Konsernregnskap).

Computes consolidated Resultatregnskap & Balanse across verified member
companies, applies intercompany eliminations, and splits consolidated result
and equity between majority and non-controlling (minority) interests.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.konsern.avanser_skatt import ZERO, _q2
from myntos.domain.konsern.models import (
    CompanyGroup,
    GroupMemberRole,
    IntercompanyElimination,
)
from myntos.domain.konsern.reports import line_amount as _line_amount
from myntos.domain.ledger import report as ledger_report
from myntos.domain.ledger.models import AccountType, Company
from myntos.domain.ledger.report import (
    _BALANCE_LAYOUT,
    _RESULT_LAYOUT,
    _UNDISPOSED,
    AccountFigure,
    Line,
    LineKind,
    Side,
    _is_result,
    _lay_out,
    _signed,
    group_of,
)

HUNDRED = Decimal("100.00")


@dataclass(frozen=True)
class ConsolidatedMemberSummary:
    company_id: int
    company_name: str
    orgnr: str | None
    role: str
    ownership_percent: Decimal
    driftsinntekter: Decimal
    driftsresultat: Decimal
    arsresultat: Decimal
    sum_eiendeler: Decimal
    sum_egenkapital: Decimal
    sum_gjeld: Decimal
    minority_share_result: Decimal
    minority_share_equity: Decimal


@dataclass(frozen=True)
class ConsolidatedLine:
    key: str
    label: str
    kind: LineKind
    sum_companies: Decimal
    eliminations: Decimal
    consolidated: Decimal
    accounts: tuple[AccountFigure, ...] = ()


@dataclass(frozen=True)
class ConsolidatedReport:
    group_id: int
    group_name: str
    financial_year: int
    members: tuple[ConsolidatedMemberSummary, ...]
    eliminations: tuple[IntercompanyElimination, ...]
    elimination_debit_total: Decimal
    elimination_credit_total: Decimal
    eliminations_balanced: bool
    result_lines: tuple[ConsolidatedLine, ...]
    balance_lines: tuple[ConsolidatedLine, ...]
    consolidated_result: Decimal
    majority_share_result: Decimal
    minority_share_result: Decimal
    consolidated_equity: Decimal
    majority_share_equity: Decimal
    minority_share_equity: Decimal


def _infer_account_type(account_number: str) -> AccountType:
    first = account_number.strip()[:1]
    if first == "1":
        return AccountType.EIENDEL
    if first == "2":
        if account_number.strip().startswith("20"):
            return AccountType.EGENKAPITAL
        return AccountType.GJELD
    if first == "3":
        return AccountType.INNTEKT
    if first == "8":
        if account_number.strip().startswith("80"):
            return AccountType.INNTEKT
        return AccountType.KOSTNAD
    return AccountType.KOSTNAD


async def build_consolidated_report(
    db: AsyncSession,
    *,
    group: CompanyGroup,
    member_companies: Mapping[int, Company],
    eliminations: Sequence[IntercompanyElimination],
    financial_year: int,
) -> ConsolidatedReport:
    """Consolidate Resultatregnskap & Balanse across verified ``member_companies``."""
    start_date = date(financial_year, 1, 1)
    end_date = date(financial_year, 12, 31)

    company_result_groups: dict[str, dict[str, tuple[str, Decimal]]] = defaultdict(dict)
    company_balance_groups: dict[str, dict[str, tuple[str, Decimal]]] = defaultdict(dict)
    company_undisposed = ZERO

    member_summaries: list[ConsolidatedMemberSummary] = []
    minority_result_total = ZERO
    minority_equity_total = ZERO

    for member in group.members:
        comp = member_companies[member.member_company_id]
        pf = await ledger_report.for_period(
            db, company=comp, start_date=start_date, end_date=end_date
        )

        # Accumulate per-account figures into group buckets.
        for ln in pf.result_lines:
            if ln.kind is LineKind.GROUP:
                bucket = company_result_groups[ln.key]
                for acc in ln.accounts:
                    prev_desc, prev_amt = bucket.get(acc.account_number, (acc.description, ZERO))
                    bucket[acc.account_number] = (prev_desc, _q2(prev_amt + acc.amount))

        for ln in pf.balance_lines:
            if ln.kind is LineKind.GROUP:
                if ln.key == _UNDISPOSED.key:
                    company_undisposed = _q2(company_undisposed + ln.amount)
                else:
                    bucket = company_balance_groups[ln.key]
                    for acc in ln.accounts:
                        prev_desc, prev_amt = bucket.get(
                            acc.account_number, (acc.description, ZERO)
                        )
                        bucket[acc.account_number] = (prev_desc, _q2(prev_amt + acc.amount))

        driftsinntekter = _line_amount(pf.result_lines, "driftsinntekter")
        driftsresultat = _line_amount(pf.result_lines, "driftsresultat")
        arsresultat = _line_amount(pf.result_lines, "arsresultat")
        sum_eiendeler = _line_amount(pf.balance_lines, "eiendeler")
        sum_egenkapital = _line_amount(pf.balance_lines, "sum_egenkapital")
        sum_gjeld = _line_amount(pf.balance_lines, "gjeld")

        minority_frac = (
            (HUNDRED - member.ownership_percent) / HUNDRED
            if member.role == GroupMemberRole.DATTER.value
            else ZERO
        )
        min_res = _q2(arsresultat * minority_frac)
        min_eq = _q2(sum_egenkapital * minority_frac)
        minority_result_total = _q2(minority_result_total + min_res)
        minority_equity_total = _q2(minority_equity_total + min_eq)

        member_summaries.append(
            ConsolidatedMemberSummary(
                company_id=comp.id,
                company_name=comp.name,
                orgnr=comp.orgnr,
                role=member.role,
                ownership_percent=member.ownership_percent,
                driftsinntekter=driftsinntekter,
                driftsresultat=driftsresultat,
                arsresultat=arsresultat,
                sum_eiendeler=sum_eiendeler,
                sum_egenkapital=sum_egenkapital,
                sum_gjeld=sum_gjeld,
                minority_share_result=min_res,
                minority_share_equity=min_eq,
            )
        )

    elim_debit_total = _q2(sum((e.debit for e in eliminations), ZERO))
    elim_credit_total = _q2(sum((e.credit for e in eliminations), ZERO))
    eliminations_balanced = elim_debit_total == elim_credit_total

    elim_result_groups: dict[str, dict[str, tuple[str, Decimal]]] = defaultdict(dict)
    elim_balance_groups: dict[str, dict[str, tuple[str, Decimal]]] = defaultdict(dict)
    elim_undisposed = ZERO

    for e in eliminations:
        net = _q2(e.debit - e.credit)
        acc_type = _infer_account_type(e.account_number)
        grp = group_of(e.account_number, acc_type)
        signed_amt = _signed(grp, net)
        if _is_result(grp):
            elim_undisposed = _q2(elim_undisposed - net)
            if grp.side is not Side.DISPOSITION:
                bucket = elim_result_groups[grp.key]
                prev_desc, prev_amt = bucket.get(e.account_number, (e.description, ZERO))
                bucket[e.account_number] = (prev_desc, _q2(prev_amt + signed_amt))
        else:
            bucket = elim_balance_groups[grp.key]
            prev_desc, prev_amt = bucket.get(e.account_number, (e.description, ZERO))
            bucket[e.account_number] = (prev_desc, _q2(prev_amt + signed_amt))

    def _to_account_lists(
        mapping: dict[str, dict[str, tuple[str, Decimal]]],
    ) -> dict[str, list[AccountFigure]]:
        out: dict[str, list[AccountFigure]] = {}
        for key, acc_map in mapping.items():
            figs = [
                AccountFigure(acc_no, desc, amt)
                for acc_no, (desc, amt) in sorted(acc_map.items())
                if amt != ZERO
            ]
            if figs:
                out[key] = figs
        return out

    def _merge_maps(
        left: dict[str, dict[str, tuple[str, Decimal]]],
        right: dict[str, dict[str, tuple[str, Decimal]]],
    ) -> dict[str, dict[str, tuple[str, Decimal]]]:
        merged: dict[str, dict[str, tuple[str, Decimal]]] = defaultdict(dict)
        for src in (left, right):
            for key, acc_map in src.items():
                for acc_no, (desc, amt) in acc_map.items():
                    prev_desc, prev_amt = merged[key].get(acc_no, (desc, ZERO))
                    merged[key][acc_no] = (prev_desc, _q2(prev_amt + amt))
        return merged

    cons_result_map = _merge_maps(company_result_groups, elim_result_groups)
    cons_balance_map = _merge_maps(company_balance_groups, elim_balance_groups)
    cons_undisposed = _q2(company_undisposed + elim_undisposed)

    shown_result = set(company_result_groups) | set(elim_result_groups)
    shown_balance = set(company_balance_groups) | set(elim_balance_groups)
    if company_undisposed != ZERO or elim_undisposed != ZERO:
        shown_balance.add(_UNDISPOSED.key)

    comp_res_lines = _lay_out(
        _RESULT_LAYOUT, _to_account_lists(company_result_groups), shown_result
    )
    elim_res_lines = _lay_out(_RESULT_LAYOUT, _to_account_lists(elim_result_groups), shown_result)
    cons_res_lines = _lay_out(_RESULT_LAYOUT, _to_account_lists(cons_result_map), shown_result)

    comp_bal_lines = _lay_out(
        _BALANCE_LAYOUT,
        _to_account_lists(company_balance_groups),
        shown_balance,
        {_UNDISPOSED.key: company_undisposed},
    )
    elim_bal_lines = _lay_out(
        _BALANCE_LAYOUT,
        _to_account_lists(elim_balance_groups),
        shown_balance,
        {_UNDISPOSED.key: elim_undisposed},
    )
    cons_bal_lines = _lay_out(
        _BALANCE_LAYOUT,
        _to_account_lists(cons_balance_map),
        shown_balance,
        {_UNDISPOSED.key: cons_undisposed},
    )

    def _combine_lines(
        comp_lines: list[Line], elim_lines: list[Line], cons_lines: list[Line]
    ) -> tuple[ConsolidatedLine, ...]:
        e_by_key = {ln.key: ln.amount for ln in elim_lines}
        c_by_key = {ln.key: ln.amount for ln in comp_lines}
        return tuple(
            ConsolidatedLine(
                key=ln.key,
                label=ln.label,
                kind=ln.kind,
                sum_companies=c_by_key.get(ln.key, ZERO),
                eliminations=e_by_key.get(ln.key, ZERO),
                consolidated=ln.amount,
                accounts=ln.accounts,
            )
            for ln in cons_lines
        )

    combined_result = _combine_lines(comp_res_lines, elim_res_lines, cons_res_lines)
    combined_balance = _combine_lines(comp_bal_lines, elim_bal_lines, cons_bal_lines)

    cons_result_val = _line_amount(cons_res_lines, "arsresultat")
    cons_equity_val = _line_amount(cons_bal_lines, "sum_egenkapital")

    return ConsolidatedReport(
        group_id=group.id,
        group_name=group.name,
        financial_year=financial_year,
        members=tuple(member_summaries),
        eliminations=tuple(eliminations),
        elimination_debit_total=elim_debit_total,
        elimination_credit_total=elim_credit_total,
        eliminations_balanced=eliminations_balanced,
        result_lines=combined_result,
        balance_lines=combined_balance,
        consolidated_result=cons_result_val,
        majority_share_result=_q2(cons_result_val - minority_result_total),
        minority_share_result=minority_result_total,
        consolidated_equity=cons_equity_val,
        majority_share_equity=_q2(cons_equity_val - minority_equity_total),
        minority_share_equity=minority_equity_total,
    )
