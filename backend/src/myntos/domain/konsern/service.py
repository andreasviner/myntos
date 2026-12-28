"""Business logic for group consolidation (konsern), Mellombalanse, RF-1321 & advanced tax.

Security boundary:
- Every group, member, elimination, and schedule belongs to ``company.id`` and
  is queried strictly with ``company_id == company.id`` (404 across tenants).
- Before adding a member company or reading ANY consolidated figures across
  member companies, the service verifies that the calling user holds an active
  :class:`~myntos.domain.identity.models.CompanyMembership` carrying
  :attr:`~myntos.domain.identity.access.Permission.LEDGER_READ` on EVERY
  ``member_company_id`` in the group, and refuses cross-company reads when
  called with a single-company agent key.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import AgentKey, CompanyMembership, UserSession
from myntos.domain.konsern.avanser_skatt import (
    ZERO,
    _q2,
)
from myntos.domain.konsern.errors import (
    DuplicateKonsernMemberError,
    InvalidKonsernDataError,
    KonsernEliminationNotFoundError,
    KonsernGroupNotFoundError,
    KonsernMemberNotFoundError,
    UnauthorizedGroupMemberError,
)
from myntos.domain.konsern.models import (
    VALID_MEMBER_ROLES,
    CompanyGroup,
    CompanyGroupMember,
    GroupMemberRole,
    IntercompanyElimination,
)
from myntos.domain.konsern.reports import (
    MellombalanseReport,
    Rf1321Report,
    build_rf1321_xml,
    compute_mellombalanse,
    compute_rf1321,
    get_schedule,
    upsert_schedule,
)
from myntos.domain.ledger import report as ledger_report
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import (
    AccountType,
    Company,
)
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
from myntos.domain.ledger.test_company import require_non_test_company

HUNDRED = Decimal("100.00")


# --- Data transfer structures -----------------------------------------------------------


@dataclass(frozen=True)
class GroupMemberView:
    id: int
    group_id: int
    member_company_id: int
    member_company_name: str
    member_orgnr: str | None
    ownership_percent: Decimal
    role: str


@dataclass(frozen=True)
class GroupView:
    id: int
    company_id: int
    name: str
    description: str | None
    created_at: datetime
    members: tuple[GroupMemberView, ...]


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


# --- Helpers ----------------------------------------------------------------------------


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


def _line_amount(lines: Sequence[Line], key: str) -> Decimal:
    for ln in lines:
        if ln.key == key:
            return ln.amount
    return ZERO


async def _load_group(db: AsyncSession, *, company: Company, group_id: int) -> CompanyGroup:
    group = await db.scalar(
        select(CompanyGroup)
        .options(selectinload(CompanyGroup.members), selectinload(CompanyGroup.eliminations))
        .where(CompanyGroup.id == group_id, CompanyGroup.company_id == company.id)
    )
    if group is None:
        raise KonsernGroupNotFoundError("finner ikke konsernet")
    return group


async def _verify_member_access(
    db: AsyncSession,
    *,
    parent_company: Company,
    user_id: int,
    member_company_ids: Sequence[int],
    agent_key: AgentKey | None,
    not_found_on_missing: bool = False,
    session: UserSession | None = None,
) -> dict[int, Company]:
    """Verify caller holds ``CompanyMembership`` with ``ledger:read`` on EVERY company."""
    unique_ids = sorted(set(member_company_ids))
    if not unique_ids:
        return {}

    if agent_key is not None:
        for cid in unique_ids:
            if cid != parent_company.id:
                raise UnauthorizedGroupMemberError(
                    "En selskapsbundet API-nøkkel kan ikke lese regnskapstall på tvers av "
                    "selskaper i konsernet. Logg inn i Myntos for å kjøre konsernkonsolidering."
                )

    rows = (
        await db.execute(
            select(Company, CompanyMembership)
            .join(CompanyMembership, CompanyMembership.company_id == Company.id)
            .where(
                Company.id.in_(unique_ids),
                Company.closed_at.is_(None),
                CompanyMembership.user_id == user_id,
            )
        )
    ).all()

    allowed: dict[int, Company] = {}
    for comp, membership in rows:
        if has_permission(membership.role, Permission.LEDGER_READ):
            allowed[comp.id] = comp

    missing = [cid for cid in unique_ids if cid not in allowed]
    if missing:
        if not_found_on_missing:
            raise CompanyNotFoundError("finner ikke selskapet eller du mangler tilgang")
        raise UnauthorizedGroupMemberError(
            "Du mangler lesetilgang (ledger:read) til ett eller flere selskaper i konsernet."
        )

    # Enforce per-company mandatory 2FA policy on every subsidiary in the group
    # so a non-2FA user cannot read a 2FA-protected subsidiary via a non-2FA parent.
    from myntos.auth import passkeys as passkey_auth
    from myntos.domain.identity.models import User

    user = await db.get(User, user_id)
    if user is not None:
        for comp in allowed.values():
            await passkey_auth.assert_company_2fa_satisfied(db, comp, user, session=session)
    return allowed


# --- Group & Member CRUD ----------------------------------------------------------------


async def list_groups(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    pinned_company_id: int | None = None,
) -> list[GroupView]:
    groups = list(
        await db.scalars(
            select(CompanyGroup)
            .options(selectinload(CompanyGroup.members))
            .where(CompanyGroup.company_id == company.id)
            .order_by(CompanyGroup.id)
        )
    )
    member_ids = {m.member_company_id for g in groups for m in g.members}
    if pinned_company_id is not None:
        # Rule 9: a single-company agent key must never learn names/orgnrs of
        # sibling companies its person keeps in the same corporate group.
        member_ids = {cid for cid in member_ids if cid == pinned_company_id}
    # Only expose names/orgnrs of open member companies the caller actually has access to.
    names_by_id: dict[int, tuple[str, str | None]] = {}
    if member_ids:
        rows = (
            await db.execute(
                select(Company.id, Company.name, Company.orgnr, CompanyMembership.role)
                .join(CompanyMembership, CompanyMembership.company_id == Company.id)
                .where(
                    Company.id.in_(member_ids),
                    Company.closed_at.is_(None),
                    CompanyMembership.user_id == user_id,
                )
            )
        ).all()
        for cid, cname, corgnr, role in rows:
            if has_permission(role, Permission.LEDGER_READ):
                names_by_id[int(cid)] = (
                    str(cname),
                    str(corgnr) if corgnr is not None else None,
                )

    views: list[GroupView] = []
    for g in groups:
        mviews = tuple(
            GroupMemberView(
                id=m.id,
                group_id=g.id,
                member_company_id=m.member_company_id,
                member_company_name=names_by_id.get(
                    m.member_company_id, ("Uautorisert selskap", None)
                )[0],
                member_orgnr=names_by_id.get(m.member_company_id, ("", None))[1],
                ownership_percent=m.ownership_percent,
                role=m.role,
            )
            for m in g.members
            if pinned_company_id is None or m.member_company_id == pinned_company_id
        )
        views.append(
            GroupView(
                id=g.id,
                company_id=g.company_id,
                name=g.name,
                description=g.description,
                created_at=g.created_at,
                members=mviews,
            )
        )
    return views


async def create_group(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    name: str,
    description: str | None = None,
) -> GroupView:
    cleaned = name.strip()
    if not cleaned:
        raise InvalidKonsernDataError("Konsernnavn må fylles ut")
    group = CompanyGroup(
        company_id=company.id,
        name=cleaned,
        description=description.strip() if description and description.strip() else None,
        created_by_user_id=user_id,
    )
    db.add(group)
    await db.flush()

    # Automatically include the owning company as parent ('mor') at 100 %.
    parent_member = CompanyGroupMember(
        company_id=company.id,
        group_id=group.id,
        member_company_id=company.id,
        ownership_percent=HUNDRED,
        role=GroupMemberRole.MOR.value,
    )
    db.add(parent_member)
    await db.flush()

    return GroupView(
        id=group.id,
        company_id=group.company_id,
        name=group.name,
        description=group.description,
        created_at=group.created_at,
        members=(
            GroupMemberView(
                id=parent_member.id,
                group_id=group.id,
                member_company_id=company.id,
                member_company_name=company.name,
                member_orgnr=company.orgnr,
                ownership_percent=parent_member.ownership_percent,
                role=parent_member.role,
            ),
        ),
    )


async def delete_group(db: AsyncSession, *, company: Company, group_id: int) -> None:
    group = await _load_group(db, company=company, group_id=group_id)
    await db.delete(group)
    await db.flush()


async def add_group_member(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    agent_key: AgentKey | None,
    group_id: int,
    member_company_id: int,
    ownership_percent: Decimal = HUNDRED,
    role: str = GroupMemberRole.DATTER.value,
    session: UserSession | None = None,
) -> GroupMemberView:
    group = await _load_group(db, company=company, group_id=group_id)
    cleaned_role = role.strip().lower()
    if cleaned_role not in VALID_MEMBER_ROLES:
        raise InvalidKonsernDataError("Rolle i konsernet må være 'mor' eller 'datter'")
    pct = _q2(ownership_percent)
    if pct <= ZERO or pct > HUNDRED:
        raise InvalidKonsernDataError("Eierandel må være mellom 0,01 % og 100,00 %")

    allowed = await _verify_member_access(
        db,
        parent_company=company,
        user_id=user_id,
        member_company_ids=[member_company_id],
        agent_key=agent_key,
        not_found_on_missing=True,
        session=session,
    )
    target = allowed[member_company_id]
    if bool(getattr(company, "is_test", False)) != bool(getattr(target, "is_test", False)):
        require_non_test_company(
            target if getattr(target, "is_test", False) else company,
            feature="Blanding av testforetak og ekte selskap i konsern",
        )

    member = CompanyGroupMember(
        company_id=company.id,
        group_id=group.id,
        member_company_id=target.id,
        ownership_percent=pct,
        role=cleaned_role,
    )
    db.add(member)
    try:
        await db.flush()
    except IntegrityError as exc:
        raise DuplicateKonsernMemberError("Selskapet er allerede lagt til i konsernet") from exc

    return GroupMemberView(
        id=member.id,
        group_id=group.id,
        member_company_id=target.id,
        member_company_name=target.name,
        member_orgnr=target.orgnr,
        ownership_percent=member.ownership_percent,
        role=member.role,
    )


async def remove_group_member(
    db: AsyncSession, *, company: Company, group_id: int, member_id: int
) -> None:
    await _load_group(db, company=company, group_id=group_id)
    member = await db.scalar(
        select(CompanyGroupMember).where(
            CompanyGroupMember.id == member_id,
            CompanyGroupMember.group_id == group_id,
            CompanyGroupMember.company_id == company.id,
        )
    )
    if member is None:
        raise KonsernMemberNotFoundError("finner ikke konsernselskapet")
    await db.delete(member)
    await db.flush()


# --- Intercompany Eliminations ----------------------------------------------------------


async def list_eliminations(
    db: AsyncSession,
    *,
    company: Company,
    group_id: int,
    financial_year: int | None = None,
) -> list[IntercompanyElimination]:
    await _load_group(db, company=company, group_id=group_id)
    query = select(IntercompanyElimination).where(
        IntercompanyElimination.company_id == company.id,
        IntercompanyElimination.group_id == group_id,
    )
    if financial_year is not None:
        query = query.where(IntercompanyElimination.financial_year == financial_year)
    query = query.order_by(
        IntercompanyElimination.financial_year.desc(), IntercompanyElimination.id
    )
    return list(await db.scalars(query))


async def create_elimination(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    group_id: int,
    financial_year: int,
    account_number: str,
    description: str,
    debit: Decimal = ZERO,
    credit: Decimal = ZERO,
) -> IntercompanyElimination:
    await _load_group(db, company=company, group_id=group_id)
    acc = account_number.strip()
    desc = description.strip()
    if not acc or len(acc) > 32:
        raise InvalidKonsernDataError("Kontonummer må oppgis (maks 32 tegn)")
    if not desc:
        raise InvalidKonsernDataError("Beskrivelse av elimineringen må fylles ut")
    d = _q2(debit)
    c = _q2(credit)
    if d < ZERO or c < ZERO:
        raise InvalidKonsernDataError("Debet og kredit kan ikke være negative")
    if d == ZERO and c == ZERO:
        raise InvalidKonsernDataError("Enten debet eller kredit må være større enn null")
    if d > ZERO and c > ZERO:
        raise InvalidKonsernDataError("Før enten debet eller kredit på hver elimineringslinje")

    row = IntercompanyElimination(
        company_id=company.id,
        group_id=group_id,
        financial_year=financial_year,
        account_number=acc,
        description=desc,
        debit=d,
        credit=c,
        created_by_user_id=user_id,
    )
    db.add(row)
    await db.flush()
    return row


async def delete_elimination(
    db: AsyncSession, *, company: Company, group_id: int, elimination_id: int
) -> None:
    await _load_group(db, company=company, group_id=group_id)
    row = await db.scalar(
        select(IntercompanyElimination).where(
            IntercompanyElimination.id == elimination_id,
            IntercompanyElimination.group_id == group_id,
            IntercompanyElimination.company_id == company.id,
        )
    )
    if row is None:
        raise KonsernEliminationNotFoundError("finner ikke elimineringslinjen")
    await db.delete(row)
    await db.flush()


# --- Group Consolidation Engine ---------------------------------------------------------


async def consolidate_group(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    agent_key: AgentKey | None,
    group_id: int,
    financial_year: int,
    session: UserSession | None = None,
) -> ConsolidatedReport:
    """Compute consolidated Resultatregnskap & Balanse across authorized member companies."""
    group = await _load_group(db, company=company, group_id=group_id)
    if not group.members:
        raise InvalidKonsernDataError("Konsernet har ingen registrerte selskaper")

    # CRITICAL SECURITY CHECK: verify caller has ledger:read on EVERY member BEFORE reading.
    member_companies = await _verify_member_access(
        db,
        parent_company=company,
        user_id=user_id,
        member_company_ids=[m.member_company_id for m in group.members],
        agent_key=agent_key,
        not_found_on_missing=False,
        session=session,
    )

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

    # Load eliminations for the selected year.
    eliminations = await list_eliminations(
        db, company=company, group_id=group.id, financial_year=financial_year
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


__all__ = [
    "MellombalanseReport",
    "Rf1321Report",
    "build_rf1321_xml",
    "compute_mellombalanse",
    "compute_rf1321",
    "get_schedule",
    "upsert_schedule",
]
