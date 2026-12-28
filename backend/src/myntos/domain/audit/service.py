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
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingStatus
from myntos.aksjonaer.models import AksjonaerFiling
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
    if status == "feilet":
        return "Aksjonærregisteroppgave feilet"
    if status in ("sendt", "mottatt", "godkjent"):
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
    offset = max(offset, 0)
    if limit is not None:
        limit = max(1, min(limit, MAX_LIMIT))

    wanted = {category} if category is not None else set(AuditCategory)
    raw: list[_RawEntry] = []

    if AuditCategory.BILAG in wanted:
        tx_rows = (
            await db.execute(
                select(Transaction, Journal.journal_id)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                )
            )
        ).all()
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

    if AuditCategory.PERIODELAS in wanted:
        lock_events = list(
            await db.scalars(
                select(PeriodLockEvent).where(PeriodLockEvent.company_id == company.id)
            )
        )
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

    if AuditCategory.ARSAVSLUTNING in wanted:
        year_events = list(
            await db.scalars(
                select(FinancialYearEvent).where(FinancialYearEvent.company_id == company.id)
            )
        )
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

    if AuditCategory.INNSENDING in wanted:
        mva_rows = list(
            await db.scalars(select(MvaFiling).where(MvaFiling.company_id == company.id))
        )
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

        skatt_rows = list(
            await db.scalars(
                select(SkattemeldingFiling).where(SkattemeldingFiling.company_id == company.id)
            )
        )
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

        aksj_rows = list(
            await db.scalars(
                select(AksjonaerFiling).where(AksjonaerFiling.company_id == company.id)
            )
        )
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

        aar_rows = list(
            await db.scalars(
                select(AarsregnskapFiling).where(AarsregnskapFiling.company_id == company.id)
            )
        )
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

    if AuditCategory.TILGANG in wanted and (include_members or include_invitations):
        if include_members:
            members = list(
                await db.scalars(
                    select(CompanyMembership).where(CompanyMembership.company_id == company.id)
                )
            )
            member_user_ids = {m.user_id for m in members}
            member_names: dict[int, str] = {}
            if member_user_ids:
                member_names = dict(
                    (
                        await db.execute(
                            select(User.id, User.full_name).where(User.id.in_(member_user_ids))
                        )
                    )
                    .tuples()
                    .all()
                )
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

        if include_invitations:
            invitations = list(
                await db.scalars(
                    select(OrganizationInvitation).where(
                        OrganizationInvitation.company_id == company.id
                    )
                )
            )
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

    raw.sort(key=lambda item: (item.occurred_at, item.id), reverse=True)
    total = len(raw)
    sliced = raw[offset : offset + limit] if limit is not None else raw[offset:]

    user_ids = {item.actor_user_id for item in sliced if item.actor_user_id is not None}
    users: dict[int, str] = {}
    if user_ids:
        users = dict(
            (await db.execute(select(User.id, User.full_name).where(User.id.in_(user_ids))))
            .tuples()
            .all()
        )

    key_ids = {item.via_agent_key_id for item in sliced if item.via_agent_key_id is not None}
    key_names: dict[int, str] = {}
    if key_ids:
        key_names = dict(
            (
                await db.execute(
                    select(AgentKey.id, AgentKey.name).where(
                        AgentKey.company_id == company.id, AgentKey.id.in_(key_ids)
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
