"""Unified chronological audit feed (hendelseslogg) for a single company.

Assembles a strictly company-scoped "who did what and when" timeline from
existing immutable bookkeeping records and period-lock events:

- ``bilag``: posted vouchers and reversals (:class:`Transaction`), including
  voucher number, journal, actor name (or GDPR tombstone name) and agent key
  label when posted via a key.
- ``periodelas``: monthly period locks and logged unlocks with mandatory reason
  (:class:`PeriodLockEvent`).
- ``arsavslutning``: financial year closures, logged reopenings and winding-up
  events (:class:`FinancialYearEvent`).
- ``innsending``: statutory filings (MVA, skattemelding, RF-1086 aksjonær,
  RR-0002 årsregnskap).
- ``tilgang``: company memberships and invitations. Controlled separately so
  agent keys never read access records (docs/agents-and-api.md rule 5) and
  non-admin roles never read pending invitations (matching ``members.py``).

Never emits secrets, token hashes, password hashes, fødselsnummer or data from
any other company.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, Select, and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingStatus
from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingStatus
from myntos.core.clock import as_utc
from myntos.domain.arsoppgjor.models import FinancialYearEvent, YearAction
from myntos.domain.identity.models import (
    AgentKey,
    CompanyMembership,
    OrganizationInvitation,
    OrganizationRole,
    User,
)
from myntos.domain.ledger.errors import InvalidReportPeriodError
from myntos.domain.ledger.models import (
    Company,
    Journal,
    PeriodLockAction,
    PeriodLockEvent,
    Transaction,
)
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus

_OSLO = ZoneInfo("Europe/Oslo")

DEFAULT_LIMIT = 50
MAX_LIMIT = 500
_MAX_PG_INT32 = 2_147_483_647
_IN_CHUNK_SIZE = 500


class AuditCategory(enum.StrEnum):
    BILAG = "bilag"
    PERIODELAS = "periodelas"
    ARSAVSLUTNING = "arsavslutning"
    INNSENDING = "innsending"
    TILGANG = "tilgang"


@dataclass(frozen=True)
class AuditEntry:
    id: str
    occurred_at: datetime
    category: AuditCategory
    action: str
    reference: str | None
    summary: str
    reason: str | None
    actor_name: str | None
    via_agent_key: str | None


@dataclass(frozen=True)
class AuditLogPage:
    total: int
    limit: int
    offset: int
    entries: list[AuditEntry]
    fra: date | None
    til: date | None
    category: AuditCategory | None


_ROLE_LABELS: dict[OrganizationRole, str] = {
    OrganizationRole.OWNER: "Eier",
    OrganizationRole.ADMIN: "Administrator",
    OrganizationRole.REGNSKAPSFORER: "Regnskapsfører",
    OrganizationRole.MEMBER: "Medlem",
    OrganizationRole.VIEWER: "Leser",
    OrganizationRole.REVISOR: "Revisor",
    OrganizationRole.EMPLOYEE: "Ansatt",
    OrganizationRole.FAKTURA: "Salg og faktura",
    OrganizationRole.TILBUD: "Tilbud og ordre",
}

_YEAR_ACTION_LABELS: dict[str, str] = {
    YearAction.AVSLUTTET.value: "Regnskapsår avsluttet",
    YearAction.GJENAPNET.value: "Regnskapsår gjenåpnet",
    YearAction.OPPLOST.value: "Selskap markert oppløst",
    YearAction.OPPLOST_ANGRET.value: "Oppløsning angret",
}


def _mva_action(status: str) -> str:
    if status in (FilingStatus.SENDT.value, FilingStatus.MOTTATT.value):
        return "MVA-melding sendt"
    if status == FilingStatus.ANNET_PROGRAM.value:
        return "MVA-termin markert levert i annet program"
    if status == FilingStatus.OPPHEVET.value:
        return "MVA-markering opphevet"
    if status == FilingStatus.AVVIST.value:
        return "MVA-melding avvist ved validering"
    if status == FilingStatus.FEILET.value:
        return "MVA-innsending feilet"
    return "MVA-melding validert"


def _skattemelding_action(status: str) -> str:
    if status in (
        SkattemeldingStatus.SENDT.value,
        SkattemeldingStatus.HOS_REVISOR.value,
        SkattemeldingStatus.MOTTATT.value,
    ):
        return "Skattemelding sendt"
    if status == SkattemeldingStatus.AVVIST.value:
        return "Skattemelding avvist ved kontroll"
    if status == SkattemeldingStatus.FEILET.value:
        return "Skattemelding feilet"
    return "Skattemelding kontrollert"


def _aksjonaer_action(status: str) -> str:
    if status == AksjonaerFilingStatus.FEILET.value:
        return "Aksjonærregisteroppgave feilet"
    if status in (
        AksjonaerFilingStatus.SENDT.value,
        AksjonaerFilingStatus.BEKREFTET.value,
        "mottatt",
        "godkjent",
    ):
        return "Aksjonærregisteroppgave sendt"
    return "Aksjonærregisteroppgave registrert"


def _aarsregnskap_action(status: str) -> str:
    if status in (
        AarsregnskapFilingStatus.SIGNERT.value,
        AarsregnskapFilingStatus.MOTTATT.value,
    ):
        return "Årsregnskap signert og sendt"
    if status == AarsregnskapFilingStatus.LAAST.value:
        return "Årsregnskap låst for signering"
    if status == AarsregnskapFilingStatus.FEILET.value:
        return "Årsregnskap feilet"
    return "Årsregnskap klargjort"


def _role_label(role: OrganizationRole) -> str:
    return _ROLE_LABELS.get(role, role.value)


@dataclass
class _RawEntry:
    id: str
    occurred_at: datetime
    category: AuditCategory
    action: str
    reference: str | None
    summary: str
    reason: str | None
    actor_user_id: int | None
    actor_fallback_name: str | None = None
    via_agent_key_id: int | None = None


def _in_range(occurred_at: datetime, fra: date | None, til: date | None) -> bool:
    if fra is None and til is None:
        return True
    local_day = occurred_at.astimezone(_OSLO).date()
    if fra is not None and local_day < fra:
        return False
    return not (til is not None and local_day > til)


def _sql_utc_bounds(fra: date | None, til: date | None) -> tuple[datetime | None, datetime | None]:
    """Return exact Oslo calendar-day UTC cutoffs shifted by -1us for SQLite + Postgres parity.

    Midnight (00:00:00) in ``Europe/Oslo`` is never ambiguous across DST
    transitions, so ``col > lower_gt`` and ``col <= upper_le`` match
    :func:`_in_range` 1:1 on both PostgreSQL ``TIMESTAMPTZ`` (1us resolution)
    and SQLite ISO timestamps (whether or not fractional seconds are stored, as
    with ``CURRENT_TIMESTAMP``). Exact bounds also guarantee that
    ``.limit(per_source_cap)`` never fills up with out-of-range neighbour-day
    rows before ``_in_range`` runs.
    """
    lower_gt: datetime | None = None
    if fra is not None:
        try:
            lower_gt = datetime(fra.year, fra.month, fra.day, tzinfo=_OSLO).astimezone(
                UTC
            ) - timedelta(microseconds=1)
        except OverflowError:
            lower_gt = None
    upper_le: datetime | None = None
    if til is not None:
        try:
            next_day = til + timedelta(days=1)
            upper_le = datetime(
                next_day.year, next_day.month, next_day.day, tzinfo=_OSLO
            ).astimezone(UTC) - timedelta(microseconds=1)
        except OverflowError:
            upper_le = None
    return lower_gt, upper_le


def _time_bounds_clause(
    column: ColumnElement[Any] | InstrumentedAttribute[Any],
    lower_gt: datetime | None,
    upper_le: datetime | None,
) -> ColumnElement[bool] | None:
    parts: list[ColumnElement[bool]] = []
    if lower_gt is not None:
        parts.append(column > lower_gt)
    if upper_le is not None:
        parts.append(column <= upper_le)
    if not parts:
        return None
    return and_(*parts)


def _apply_time_bounds[T: Select[Any]](
    stmt: T,
    column: ColumnElement[Any] | InstrumentedAttribute[Any],
    lower_gt: datetime | None,
    upper_le: datetime | None,
) -> T:
    clause = _time_bounds_clause(column, lower_gt, upper_le)
    if clause is not None:
        return stmt.where(clause)
    return stmt


async def _truncated_extra_for(
    db: AsyncSession,
    count_stmt: Select[tuple[int]],
    *,
    fetched_count: int,
    emitted_count: int,
    cap: int | None,
) -> int:
    if cap is None or fetched_count < cap:
        return 0
    total_matching = int(await db.scalar(count_stmt) or 0)
    return max(0, total_matching - emitted_count)


async def list_events(
    db: AsyncSession,
    *,
    company: Company,
    fra: date | None = None,
    til: date | None = None,
    category: AuditCategory | None = None,
    include_members: bool = True,
    include_invitations: bool = False,
    limit: int | None = DEFAULT_LIMIT,
    offset: int = 0,
) -> AuditLogPage:
    """Assemble and filter the chronological event log for ``company``.

    Pass ``limit=None`` to retrieve every matching entry (used by CSV export).
    """
    if fra is not None and til is not None and fra > til:
        raise InvalidReportPeriodError("fra-dato kan ikke være etter til-dato")
    offset = min(max(offset, 0), _MAX_PG_INT32)
    if limit is not None:
        limit = max(1, min(limit, MAX_LIMIT))

    wanted = {category} if category is not None else set(AuditCategory)
    sql_lower_gt, sql_upper_le = _sql_utc_bounds(fra, til)
    per_source_cap = (offset + limit) if limit is not None else None
    raw: list[_RawEntry] = []
    truncated_extra = 0

    if AuditCategory.BILAG in wanted:
        tx_stmt = _apply_time_bounds(
            select(Transaction, Journal.journal_id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
            ),
            Transaction.posted_at,
            sql_lower_gt,
            sql_upper_le,
        ).order_by(Transaction.posted_at.desc(), Transaction.id.desc())
        if per_source_cap is not None:
            tx_rows = (await db.execute(tx_stmt.limit(per_source_cap))).all()
        else:
            tx_rows = (await db.execute(tx_stmt)).all()
        tx_emitted = 0
        for tx, journal_code in tx_rows:
            ts = as_utc(tx.posted_at or tx.system_entry_date)
            if not _in_range(ts, fra, til):
                continue
            is_reversal = tx.reverses_transaction_pk is not None
            action = "Bilag reversert" if is_reversal else "Bilag ført"
            ref = f"{journal_code} {tx.transaction_id}"
            summary = f"{tx.description} (bokført {tx.gl_posting_date:%d.%m.%Y})"
            raw.append(
                _RawEntry(
                    id=f"bilag:{tx.id}",
                    occurred_at=ts,
                    category=AuditCategory.BILAG,
                    action=action,
                    reference=ref,
                    summary=summary,
                    reason=None,
                    actor_user_id=tx.created_by_user_id,
                    via_agent_key_id=tx.created_via_agent_key_id,
                )
            )
            tx_emitted += 1
        truncated_extra += await _truncated_extra_for(
            db,
            _apply_time_bounds(
                select(func.count())
                .select_from(Transaction)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                ),
                Transaction.posted_at,
                sql_lower_gt,
                sql_upper_le,
            ),
            fetched_count=len(tx_rows),
            emitted_count=tx_emitted,
            cap=per_source_cap,
        )

    if AuditCategory.PERIODELAS in wanted:
        lock_stmt = _apply_time_bounds(
            select(PeriodLockEvent).where(PeriodLockEvent.company_id == company.id),
            PeriodLockEvent.occurred_at,
            sql_lower_gt,
            sql_upper_le,
        ).order_by(PeriodLockEvent.occurred_at.desc(), PeriodLockEvent.id.desc())
        if per_source_cap is not None:
            lock_stmt = lock_stmt.limit(per_source_cap)
        lock_events = list(await db.scalars(lock_stmt))
        lock_emitted = 0
        for ev in lock_events:
            ts = as_utc(ev.occurred_at)
            if not _in_range(ts, fra, til):
                continue
            period = f"{ev.year:04d}-{ev.month:02d}"
            locked = ev.action == PeriodLockAction.LAAST.value
            action = "Periode låst" if locked else "Periode låst opp"
            summary = f"Regnskapsperiode {period} ble {'låst' if locked else 'låst opp'}"
            raw.append(
                _RawEntry(
                    id=f"periodelas:{ev.id}",
                    occurred_at=ts,
                    category=AuditCategory.PERIODELAS,
                    action=action,
                    reference=period,
                    summary=summary,
                    reason=ev.reason,
                    actor_user_id=ev.user_id,
                )
            )
            lock_emitted += 1
        truncated_extra += await _truncated_extra_for(
            db,
            _apply_time_bounds(
                select(func.count())
                .select_from(PeriodLockEvent)
                .where(PeriodLockEvent.company_id == company.id),
                PeriodLockEvent.occurred_at,
                sql_lower_gt,
                sql_upper_le,
            ),
            fetched_count=len(lock_events),
            emitted_count=lock_emitted,
            cap=per_source_cap,
        )

    if AuditCategory.ARSAVSLUTNING in wanted:
        year_stmt = _apply_time_bounds(
            select(FinancialYearEvent).where(FinancialYearEvent.company_id == company.id),
            FinancialYearEvent.occurred_at,
            sql_lower_gt,
            sql_upper_le,
        ).order_by(FinancialYearEvent.occurred_at.desc(), FinancialYearEvent.id.desc())
        if per_source_cap is not None:
            year_stmt = year_stmt.limit(per_source_cap)
        year_events = list(await db.scalars(year_stmt))
        year_emitted = 0
        for yev in year_events:
            ts = as_utc(yev.occurred_at)
            if not _in_range(ts, fra, til):
                continue
            action = _YEAR_ACTION_LABELS.get(yev.action, f"Regnskapsår ({yev.action})")
            summary = f"{action} for {yev.financial_year}"
            raw.append(
                _RawEntry(
                    id=f"arsavslutning:{yev.id}",
                    occurred_at=ts,
                    category=AuditCategory.ARSAVSLUTNING,
                    action=action,
                    reference=str(yev.financial_year),
                    summary=summary,
                    reason=yev.reason,
                    actor_user_id=yev.user_id,
                )
            )
            year_emitted += 1
        truncated_extra += await _truncated_extra_for(
            db,
            _apply_time_bounds(
                select(func.count())
                .select_from(FinancialYearEvent)
                .where(FinancialYearEvent.company_id == company.id),
                FinancialYearEvent.occurred_at,
                sql_lower_gt,
                sql_upper_le,
            ),
            fetched_count=len(year_events),
            emitted_count=year_emitted,
            cap=per_source_cap,
        )

    if AuditCategory.INNSENDING in wanted:
        mva_ts = func.coalesce(MvaFiling.submitted_at, MvaFiling.validated_at)
        mva_stmt = _apply_time_bounds(
            select(MvaFiling).where(MvaFiling.company_id == company.id),
            mva_ts,
            sql_lower_gt,
            sql_upper_le,
        ).order_by(mva_ts.desc(), MvaFiling.id.desc())
        if per_source_cap is not None:
            mva_stmt = mva_stmt.limit(per_source_cap)
        mva_rows = list(await db.scalars(mva_stmt))
        mva_emitted = 0
        for mf in mva_rows:
            ts = as_utc(mf.submitted_at or mf.validated_at)
            if not _in_range(ts, fra, til):
                continue
            ref = (
                f"MVA {mf.year}"
                if mf.period_type == "aar"
                else f"MVA {mf.year} termin {mf.period_index}"
            )
            action = _mva_action(mf.status)
            summary = f"{ref} ({mf.category}), status: {mf.status}"
            raw.append(
                _RawEntry(
                    id=f"mva:{mf.id}",
                    occurred_at=ts,
                    category=AuditCategory.INNSENDING,
                    action=action,
                    reference=ref,
                    summary=summary,
                    reason=None,
                    actor_user_id=mf.submitted_by_user_id or mf.created_by_user_id,
                    actor_fallback_name=mf.submitted_by_name,
                )
            )
            mva_emitted += 1
        truncated_extra += await _truncated_extra_for(
            db,
            _apply_time_bounds(
                select(func.count())
                .select_from(MvaFiling)
                .where(MvaFiling.company_id == company.id),
                mva_ts,
                sql_lower_gt,
                sql_upper_le,
            ),
            fetched_count=len(mva_rows),
            emitted_count=mva_emitted,
            cap=per_source_cap,
        )

        skatt_ts = func.coalesce(SkattemeldingFiling.submitted_at, SkattemeldingFiling.validated_at)
        skatt_stmt = _apply_time_bounds(
            select(SkattemeldingFiling).where(SkattemeldingFiling.company_id == company.id),
            skatt_ts,
            sql_lower_gt,
            sql_upper_le,
        ).order_by(skatt_ts.desc(), SkattemeldingFiling.id.desc())
        if per_source_cap is not None:
            skatt_stmt = skatt_stmt.limit(per_source_cap)
        skatt_rows = list(await db.scalars(skatt_stmt))
        skatt_emitted = 0
        for sf in skatt_rows:
            ts = as_utc(sf.submitted_at or sf.validated_at)
            if not _in_range(ts, fra, til):
                continue
            ref = f"Skattemelding {sf.year}"
            action = _skattemelding_action(sf.status)
            summary = f"Skattemelding og næringsspesifikasjon for {sf.year}, status: {sf.status}"
            raw.append(
                _RawEntry(
                    id=f"skattemelding:{sf.id}",
                    occurred_at=ts,
                    category=AuditCategory.INNSENDING,
                    action=action,
                    reference=ref,
                    summary=summary,
                    reason=None,
                    actor_user_id=sf.submitted_by_user_id or sf.created_by_user_id,
                    actor_fallback_name=sf.submitted_by_name,
                )
            )
            skatt_emitted += 1
        truncated_extra += await _truncated_extra_for(
            db,
            _apply_time_bounds(
                select(func.count())
                .select_from(SkattemeldingFiling)
                .where(SkattemeldingFiling.company_id == company.id),
                skatt_ts,
                sql_lower_gt,
                sql_upper_le,
            ),
            fetched_count=len(skatt_rows),
            emitted_count=skatt_emitted,
            cap=per_source_cap,
        )

        aksj_stmt = _apply_time_bounds(
            select(AksjonaerFiling).where(AksjonaerFiling.company_id == company.id),
            AksjonaerFiling.submitted_at,
            sql_lower_gt,
            sql_upper_le,
        ).order_by(AksjonaerFiling.submitted_at.desc(), AksjonaerFiling.id.desc())
        if per_source_cap is not None:
            aksj_stmt = aksj_stmt.limit(per_source_cap)
        aksj_rows = list(await db.scalars(aksj_stmt))
        aksj_emitted = 0
        for af in aksj_rows:
            ts = as_utc(af.submitted_at)
            if not _in_range(ts, fra, til):
                continue
            ref = f"RF-1086 {af.year} ({af.share_class_code})"
            action = _aksjonaer_action(af.status)
            summary = (
                f"Aksjonærregisteroppgave (RF-1086) for {af.year}, "
                f"aksjeklasse {af.share_class_code}, status: {af.status}"
            )
            raw.append(
                _RawEntry(
                    id=f"aksjonaer:{af.id}",
                    occurred_at=ts,
                    category=AuditCategory.INNSENDING,
                    action=action,
                    reference=ref,
                    summary=summary,
                    reason=None,
                    actor_user_id=af.submitted_by_user_id,
                )
            )
            aksj_emitted += 1
        truncated_extra += await _truncated_extra_for(
            db,
            _apply_time_bounds(
                select(func.count())
                .select_from(AksjonaerFiling)
                .where(AksjonaerFiling.company_id == company.id),
                AksjonaerFiling.submitted_at,
                sql_lower_gt,
                sql_upper_le,
            ),
            fetched_count=len(aksj_rows),
            emitted_count=aksj_emitted,
            cap=per_source_cap,
        )

        aar_ts = func.coalesce(
            AarsregnskapFiling.signed_at,
            AarsregnskapFiling.locked_at,
            AarsregnskapFiling.created_at,
        )
        aar_stmt = _apply_time_bounds(
            select(AarsregnskapFiling).where(AarsregnskapFiling.company_id == company.id),
            aar_ts,
            sql_lower_gt,
            sql_upper_le,
        ).order_by(aar_ts.desc(), AarsregnskapFiling.id.desc())
        if per_source_cap is not None:
            aar_stmt = aar_stmt.limit(per_source_cap)
        aar_rows = list(await db.scalars(aar_stmt))
        aar_emitted = 0
        for arf in aar_rows:
            ts = as_utc(arf.signed_at or arf.locked_at or arf.created_at)
            if not _in_range(ts, fra, til):
                continue
            ref = f"RR-0002 {arf.year}"
            action = _aarsregnskap_action(arf.status)
            summary = f"Årsregnskap (RR-0002) for {arf.year}, status: {arf.status}"
            raw.append(
                _RawEntry(
                    id=f"aarsregnskap:{arf.id}",
                    occurred_at=ts,
                    category=AuditCategory.INNSENDING,
                    action=action,
                    reference=ref,
                    summary=summary,
                    reason=None,
                    actor_user_id=arf.signed_by_user_id or arf.created_by_user_id,
                    actor_fallback_name=arf.signed_by_name,
                )
            )
            aar_emitted += 1
        truncated_extra += await _truncated_extra_for(
            db,
            _apply_time_bounds(
                select(func.count())
                .select_from(AarsregnskapFiling)
                .where(AarsregnskapFiling.company_id == company.id),
                aar_ts,
                sql_lower_gt,
                sql_upper_le,
            ),
            fetched_count=len(aar_rows),
            emitted_count=aar_emitted,
            cap=per_source_cap,
        )

    if AuditCategory.TILGANG in wanted and (include_members or include_invitations):
        if include_members:
            mem_stmt = _apply_time_bounds(
                select(CompanyMembership).where(CompanyMembership.company_id == company.id),
                CompanyMembership.created_at,
                sql_lower_gt,
                sql_upper_le,
            ).order_by(CompanyMembership.created_at.desc(), CompanyMembership.id.desc())
            if per_source_cap is not None:
                mem_stmt = mem_stmt.limit(per_source_cap)
            members = list(await db.scalars(mem_stmt))
            member_user_ids = sorted({m.user_id for m in members})
            member_names: dict[int, str] = {}
            for start in range(0, len(member_user_ids), _IN_CHUNK_SIZE):
                chunk = member_user_ids[start : start + _IN_CHUNK_SIZE]
                member_names.update(
                    (await db.execute(select(User.id, User.full_name).where(User.id.in_(chunk))))
                    .tuples()
                    .all()
                )
            mem_emitted = 0
            for member in members:
                ts = as_utc(member.created_at)
                if not _in_range(ts, fra, til):
                    continue
                role_text = _role_label(member.role)
                person = member_names.get(member.user_id, f"Bruker #{member.user_id}")
                raw.append(
                    _RawEntry(
                        id=f"medlemskap:{member.id}",
                        occurred_at=ts,
                        category=AuditCategory.TILGANG,
                        action="Tilgang registrert",
                        reference=role_text,
                        summary=f"{person} har rolle {role_text.lower()} for selskapet",
                        reason=None,
                        actor_user_id=member.user_id,
                    )
                )
                mem_emitted += 1
            truncated_extra += await _truncated_extra_for(
                db,
                _apply_time_bounds(
                    select(func.count())
                    .select_from(CompanyMembership)
                    .where(CompanyMembership.company_id == company.id),
                    CompanyMembership.created_at,
                    sql_lower_gt,
                    sql_upper_le,
                ),
                fetched_count=len(members),
                emitted_count=mem_emitted,
                cap=per_source_cap,
            )

        if include_invitations:
            created_in_range = _time_bounds_clause(
                OrganizationInvitation.created_at, sql_lower_gt, sql_upper_le
            )
            accepted_bound = _time_bounds_clause(
                OrganizationInvitation.accepted_at, sql_lower_gt, sql_upper_le
            )
            accepted_in_range: ColumnElement[bool] = (
                and_(OrganizationInvitation.accepted_at.is_not(None), accepted_bound)
                if accepted_bound is not None
                else OrganizationInvitation.accepted_at.is_not(None)
            )
            inv_stmt = select(OrganizationInvitation).where(
                OrganizationInvitation.company_id == company.id
            )
            if created_in_range is not None:
                inv_stmt = inv_stmt.where(or_(created_in_range, accepted_in_range))
            effective_inv_ts = case(
                (accepted_in_range, OrganizationInvitation.accepted_at),
                else_=OrganizationInvitation.created_at,
            )
            inv_stmt = inv_stmt.order_by(effective_inv_ts.desc(), OrganizationInvitation.id.desc())
            if per_source_cap is not None:
                inv_stmt = inv_stmt.limit(per_source_cap)
            invitations = list(await db.scalars(inv_stmt))
            inv_emitted = 0
            for inv in invitations:
                role_text = _role_label(inv.role)
                invitee = (inv.full_name or "").strip() or inv.email
                created_ts = as_utc(inv.created_at)
                if _in_range(created_ts, fra, til):
                    raw.append(
                        _RawEntry(
                            id=f"invitasjon:{inv.id}",
                            occurred_at=created_ts,
                            category=AuditCategory.TILGANG,
                            action="Invitasjon sendt",
                            reference=role_text,
                            summary=f"Inviterte {invitee} som {role_text.lower()}",
                            reason=None,
                            actor_user_id=inv.invited_by_user_id,
                        )
                    )
                    inv_emitted += 1
                if inv.accepted_at is not None:
                    accepted_ts = as_utc(inv.accepted_at)
                    if _in_range(accepted_ts, fra, til):
                        raw.append(
                            _RawEntry(
                                id=f"invitasjon_akseptert:{inv.id}",
                                occurred_at=accepted_ts,
                                category=AuditCategory.TILGANG,
                                action="Invitasjon akseptert",
                                reference=role_text,
                                summary=(
                                    f"Invitasjon for {invitee} ble akseptert ({role_text.lower()})"
                                ),
                                reason=None,
                                actor_user_id=inv.accepted_by_user_id,
                            )
                        )
                        inv_emitted += 1
            if per_source_cap is not None and len(invitations) == per_source_cap:
                created_cnt_stmt = (
                    select(func.count())
                    .select_from(OrganizationInvitation)
                    .where(OrganizationInvitation.company_id == company.id)
                )
                if created_in_range is not None:
                    created_cnt_stmt = created_cnt_stmt.where(created_in_range)
                accepted_cnt_stmt = (
                    select(func.count())
                    .select_from(OrganizationInvitation)
                    .where(
                        OrganizationInvitation.company_id == company.id,
                        accepted_in_range,
                    )
                )
                total_inv_events = int(await db.scalar(created_cnt_stmt) or 0) + int(
                    await db.scalar(accepted_cnt_stmt) or 0
                )
                truncated_extra += max(0, total_inv_events - inv_emitted)

    raw.sort(key=lambda item: (item.occurred_at, item.id), reverse=True)
    total = len(raw) + truncated_extra
    sliced = raw[offset : offset + limit] if limit is not None else raw[offset:]

    user_ids = sorted({item.actor_user_id for item in sliced if item.actor_user_id is not None})
    users: dict[int, str] = {}
    for start in range(0, len(user_ids), _IN_CHUNK_SIZE):
        chunk = user_ids[start : start + _IN_CHUNK_SIZE]
        users.update(
            (await db.execute(select(User.id, User.full_name).where(User.id.in_(chunk))))
            .tuples()
            .all()
        )

    key_ids = sorted(
        {item.via_agent_key_id for item in sliced if item.via_agent_key_id is not None}
    )
    key_names: dict[int, str] = {}
    for start in range(0, len(key_ids), _IN_CHUNK_SIZE):
        chunk = key_ids[start : start + _IN_CHUNK_SIZE]
        key_names.update(
            (
                await db.execute(
                    select(AgentKey.id, AgentKey.name).where(
                        AgentKey.company_id == company.id, AgentKey.id.in_(chunk)
                    )
                )
            )
            .tuples()
            .all()
        )

    entries = [
        AuditEntry(
            id=item.id,
            occurred_at=item.occurred_at,
            category=item.category,
            action=item.action,
            reference=item.reference,
            summary=item.summary,
            reason=item.reason,
            actor_name=(
                users.get(item.actor_user_id)
                if item.actor_user_id is not None
                else item.actor_fallback_name
            )
            or item.actor_fallback_name,
            via_agent_key=(
                key_names.get(item.via_agent_key_id) if item.via_agent_key_id is not None else None
            ),
        )
        for item in sliced
    ]

    return AuditLogPage(
        total=total,
        limit=limit if limit is not None else total,
        offset=offset,
        entries=entries,
        fra=fra,
        til=til,
        category=category,
    )
