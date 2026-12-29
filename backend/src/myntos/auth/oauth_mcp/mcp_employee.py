"""Self-scoped employee & timelister Remote MCP tool executors (zero books/colleagues)."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.agent_keys import KeyAccess
from myntos.core.clock import as_utc, utc_now
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.fravaer.errors import FravaerError
from myntos.domain.fravaer.models import AbsenceRecord
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.errors import InvalidIdempotencyKeyError
from myntos.domain.identity.models import AgentKeyScope, CompanyMembership
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import PayrollRun, PayrollRunLine, PayrollRunStatus
from myntos.domain.timer import self_service as timer_self_service
from myntos.domain.timer import timelister as timelister_service
from myntos.domain.timer.duration import (
    format_duration,
    resolve_entry_duration,
    seconds_to_exact_minutes,
)
from myntos.domain.timer.errors import TimerError
from myntos.domain.timer.models import TimeEntryKind
from myntos.domain.vaktplan import service as vaktplan_service
from myntos.domain.vaktplan.errors import InvalidVaktplanDataError
from myntos.domain.vaktplan.models import WorkShift, WorkShiftStatus

from .mcp_accounting import _mcp_tool_err, _mcp_tool_ok, _parse_decimal_arg
from .mcp_idempotency import (
    MAX_PG_INT32,
    parse_mcp_bool_arg,
    parse_mcp_int_arg,
    parse_mcp_year_arg,
    run_idempotent_mcp_tool,
    validate_mcp_idempotency_key,
)

_OSLO_TZ = ZoneInfo("Europe/Oslo")
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _parse_int_arg(
    raw: Any,
    field: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    kwargs: dict[str, int] = {}
    if min_value is not None:
        kwargs["min_value"] = min_value
    if max_value is not None:
        kwargs["max_value"] = max_value
    return parse_mcp_int_arg(raw, field, **kwargs)


def _parse_optional_text_arg(raw: Any, field: str, *, default: str = "") -> str:
    if raw is None:
        return default
    if not isinstance(raw, str):
        raise ValueError(f"{field} må være en tekststreng")
    if "\x00" in raw:
        raise ValueError("ugyldige kontrolltegn i tekstfelt")
    return raw.strip()


def _parse_mcp_clock_or_iso(raw: Any, *, worked_on: date) -> datetime | None:
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str):
        raise ValueError("klokkeslett må være en tekststreng (HH:MM eller ISO-8601)")
    text = raw.strip()
    match = _HHMM_RE.match(text)
    if match:
        return datetime.combine(
            worked_on, time(int(match.group(1)), int(match.group(2))), tzinfo=_OSLO_TZ
        )
    dt = datetime.fromisoformat(text)
    return dt.replace(tzinfo=_OSLO_TZ) if dt.tzinfo is None else dt


async def _call_employee_mcp_tool(
    db: AsyncSession,
    *,
    access: KeyAccess,
    company: Company,
    membership: CompanyMembership,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any] | None:
    """Execute one self-scoped employee/timelister MCP tool, or return ``None`` if unknown."""
    key = access.key

    if tool_name == "list_my_projects":
        if not has_permission(membership.role, Permission.TIME_SELF_READ):
            return _mcp_tool_err("manglende tilgang til egne prosjekter", "permission_denied")
        projects = await timer_self_service.list_allowed_projects(
            db, company=company, user=access.user, role=membership.role
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "count": len(projects),
                "projects": [
                    {
                        "id": p.id,
                        "code": p.code,
                        "name": p.name,
                        "active": p.active,
                        "activities": [
                            {"id": a.id, "name": a.name, "default_billable": a.default_billable}
                            for a in p.activities
                        ],
                    }
                    for p in projects
                ],
            }
        )

    if tool_name == "get_my_week":
        if not has_permission(membership.role, Permission.TIME_SELF_READ):
            return _mcp_tool_err("manglende tilgang til egen timeliste", "permission_denied")
        target_day = utc_now().astimezone(_OSLO_TZ).date()
        raw_week_date = arguments.get("week_date")
        if raw_week_date is not None and raw_week_date != "":
            if not isinstance(raw_week_date, str):
                return _mcp_tool_err("ugyldig week_date (bruk YYYY-MM-DD)", "invalid_date")
            try:
                target_day = date.fromisoformat(raw_week_date.strip())
            except ValueError:
                return _mcp_tool_err("ugyldig week_date (bruk YYYY-MM-DD)", "invalid_date")
        try:
            week = await timer_self_service.get_self_weekly_timesheet(
                db, company=company, user=access.user, week_date=target_day
            )
        except TimerError as exc:
            await db.rollback()
            return _mcp_tool_err(str(exc), "timer_error")
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "iso_year": week.iso_year,
                "iso_week": week.iso_week,
                "week_start": week.week_start.isoformat(),
                "week_end": week.week_end.isoformat(),
                "normal_hours_per_week": str(week.normal_hours_per_week),
                "total_worked_hours": str(week.total_worked_hours),
                "total_worked_duration_seconds": week.total_worked_duration_seconds,
                "total_worked_duration_display": format_duration(
                    week.total_worked_duration_seconds
                ),
                "normal_hours": str(week.normal_hours),
                "overtime_50_hours": str(week.overtime_50_hours),
                "overtime_100_hours": str(week.overtime_100_hours),
                "evening_weekend_hours": str(week.evening_weekend_hours),
                "avspasering_hours": str(week.avspasering_hours),
                "flexitime_balance_hours": str(week.flexitime_balance_hours),
                "period_status": week.period.period.status if week.period else None,
                "warnings": list(week.warnings),
                "days": [
                    {
                        "worked_on": d.worked_on.isoformat(),
                        "is_public_holiday": d.is_public_holiday,
                        "holiday_name": d.holiday_name,
                        "expected_hours": str(d.expected_hours),
                        "total_worked_hours": str(d.total_worked_hours),
                        "total_worked_duration_seconds": d.total_worked_duration_seconds,
                        "total_worked_duration_display": format_duration(
                            d.total_worked_duration_seconds
                        ),
                        "entries": [
                            {
                                "id": e.id,
                                "project_id": e.project_id,
                                "project_code": e.project.code if e.project else "",
                                "project_name": e.project.name if e.project else "",
                                "hours": str(e.hours),
                                "duration_seconds": e.duration_seconds,
                                "duration_minutes": seconds_to_exact_minutes(e.duration_seconds),
                                "duration_display": format_duration(e.duration_seconds),
                                "activity": e.activity,
                                "description": e.description,
                                "entry_kind": e.entry_kind,
                                "billable": e.billable,
                                "locked": (
                                    e.invoiced_document_id is not None
                                    or e.payroll_run_id is not None
                                    or e.worked_on in week.locked_dates
                                ),
                            }
                            for e in d.entries
                        ],
                    }
                    for d in week.days
                ],
            }
        )

    if tool_name == "log_my_hours":
        if not has_permission(membership.role, Permission.TIME_SELF_WRITE):
            return _mcp_tool_err("rollen din mangler time:self:write-tilgang", "permission_denied")
        if AgentKeyScope.WRITE not in key.scope_set:
            if AgentKeyScope.WRITE in key.approval_scope_set:
                return _mcp_tool_err(
                    "denne nøkkelen krever menneskelig godkjenning for «write». "
                    f"Kall POST /api/v1/companies/{company.id}/timelister/meg/registreringer "
                    "direkte slik at forespørselen havner i godkjenningskøen.",
                    "approval_required",
                )
            return _mcp_tool_err(
                "nøkkelen mangler tilgangen «write» for å registrere timer", "missing_scope"
            )
        raw_idempotency_key = arguments.get("idempotency_key")
        try:
            validate_mcp_idempotency_key(raw_idempotency_key)
        except InvalidIdempotencyKeyError as exc:
            return _mcp_tool_err(str(exc), "invalid_idempotency_key")
        try:
            project_id = _parse_int_arg(
                arguments["project_id"], "project_id", min_value=1, max_value=MAX_PG_INT32
            )
            raw_worked_on = arguments["worked_on"]
            if not isinstance(raw_worked_on, str):
                raise ValueError("worked_on må være en dato (YYYY-MM-DD)")
            worked_on = date.fromisoformat(raw_worked_on.strip())
            hours_arg = (
                _parse_decimal_arg(arguments["hours"], "hours")
                if arguments.get("hours") is not None and arguments.get("hours") != ""
                else None
            )
            raw_duration = arguments.get("duration")
            if raw_duration is None or raw_duration == "":
                duration_arg: str | None = None
            elif isinstance(raw_duration, str):
                duration_arg = raw_duration.strip() or None
            else:
                raise ValueError("duration må være en tekststreng (for eksempel '1:20')")
            raw_duration_minutes = arguments.get("duration_minutes")
            duration_minutes_arg = (
                _parse_int_arg(
                    raw_duration_minutes,
                    "duration_minutes",
                    min_value=-1_000_000,
                    max_value=1_000_000,
                )
                if raw_duration_minutes is not None and raw_duration_minutes != ""
                else None
            )
            started_dt = _parse_mcp_clock_or_iso(arguments.get("started_at"), worked_on=worked_on)
            ended_dt = _parse_mcp_clock_or_iso(arguments.get("ended_at"), worked_on=worked_on)
            raw_break = arguments.get("break_minutes")
            break_minutes = (
                _parse_int_arg(
                    raw_break,
                    "break_minutes",
                    min_value=-1_000_000,
                    max_value=1_000_000,
                )
                if raw_break is not None and raw_break != ""
                else 0
            )
            raw_entry_kind = arguments.get("entry_kind")
            if raw_entry_kind is None or raw_entry_kind == "":
                entry_kind = TimeEntryKind.NORMAL.value
            elif isinstance(raw_entry_kind, str):
                if "\x00" in raw_entry_kind:
                    raise ValueError("ugyldige kontrolltegn i tekstfelt")
                entry_kind = raw_entry_kind.strip() or TimeEntryKind.NORMAL.value
            else:
                raise ValueError("entry_kind må være en tekststreng")
            activity = _parse_optional_text_arg(arguments.get("activity"), "activity")
            description = _parse_optional_text_arg(arguments.get("description"), "description")
            billable = parse_mcp_bool_arg(arguments.get("billable"), "billable", default=True)
        except (KeyError, ValueError, TypeError) as exc:
            return _mcp_tool_err(f"ugyldige parametre: {exc}", "invalid_params")

        try:
            resolved_duration_seconds = resolve_entry_duration(
                hours=hours_arg,
                duration=duration_arg,
                duration_minutes=duration_minutes_arg,
                started_at=started_dt,
                ended_at=ended_dt,
                break_minutes=break_minutes,
            )
        except TimerError as exc:
            await db.rollback()
            return _mcp_tool_err(str(exc), "timer_error")

        company_id = company.id
        user_id = access.user.id
        role = membership.role
        canonical_request = {
            "project_id": project_id,
            "worked_on": worked_on.isoformat(),
            "duration_seconds": resolved_duration_seconds,
            "started_at": as_utc(started_dt).isoformat() if started_dt is not None else None,
            "ended_at": as_utc(ended_dt).isoformat() if ended_dt is not None else None,
            "break_minutes": break_minutes,
            "entry_kind": entry_kind,
            "activity": activity,
            "description": description,
            "billable": billable,
        }

        async def _create_entry_payload() -> dict[str, Any]:
            entry = await timer_self_service.create_self_time_entry(
                db,
                company=company,
                user=access.user,
                role=role,
                project_id=project_id,
                worked_on=worked_on,
                hours=hours_arg,
                duration=duration_arg,
                duration_minutes=duration_minutes_arg,
                activity=activity,
                description=description,
                billable=billable,
                started_at=started_dt,
                ended_at=ended_dt,
                break_minutes=break_minutes,
                entry_kind=entry_kind,
            )
            return {
                "id": entry.id,
                "company_id": company_id,
                "project_id": entry.project_id,
                "project_code": entry.project.code if entry.project else "",
                "project_name": entry.project.name if entry.project else "",
                "worked_on": entry.worked_on.isoformat(),
                "hours": str(entry.hours),
                "duration_seconds": entry.duration_seconds,
                "duration_minutes": seconds_to_exact_minutes(entry.duration_seconds),
                "duration_display": format_duration(entry.duration_seconds),
                "activity": entry.activity,
                "description": entry.description,
                "entry_kind": entry.entry_kind,
                "billable": entry.billable,
            }

        try:
            return await run_idempotent_mcp_tool(
                db,
                company_id=company_id,
                user_id=user_id,
                tool_name="log_my_hours",
                raw_idempotency_key=raw_idempotency_key,
                canonical_request=canonical_request,
                execute=_create_entry_payload,
                ok_fn=_mcp_tool_ok,
                err_fn=_mcp_tool_err,
                refresh_objects=(company, access.user),
            )
        except TimerError as exc:
            await db.rollback()
            return _mcp_tool_err(str(exc), "timer_error")

    if tool_name == "start_my_clock":
        if not has_permission(membership.role, Permission.TIME_SELF_WRITE):
            return _mcp_tool_err("rollen din mangler time:self:write-tilgang", "permission_denied")
        if AgentKeyScope.WRITE not in key.scope_set:
            if AgentKeyScope.WRITE in key.approval_scope_set:
                return _mcp_tool_err(
                    "å starte stempling krever manuell godkjenning for denne nøkkelen "
                    "(bruk REST API POST /api/v1/companies/{id}/timelister/meg/stempling/start)",
                    "approval_required",
                )
            return _mcp_tool_err(
                "nøkkelen mangler tilgangen «write» for å starte stempling", "missing_scope"
            )
        try:
            project_id = _parse_int_arg(
                arguments["project_id"], "project_id", min_value=1, max_value=MAX_PG_INT32
            )
            activity = _parse_optional_text_arg(arguments.get("activity"), "activity")
            description = _parse_optional_text_arg(arguments.get("description"), "description")
            raw_entry_kind = arguments.get("entry_kind")
            if raw_entry_kind is None or raw_entry_kind == "":
                entry_kind = TimeEntryKind.NORMAL.value
            elif isinstance(raw_entry_kind, str):
                if "\x00" in raw_entry_kind:
                    raise ValueError("ugyldige kontrolltegn i tekstfelt")
                entry_kind = raw_entry_kind.strip() or TimeEntryKind.NORMAL.value
            else:
                raise ValueError("entry_kind må være en tekststreng")
            billable = parse_mcp_bool_arg(arguments.get("billable"), "billable", default=True)
        except (KeyError, ValueError, TypeError) as exc:
            return _mcp_tool_err(f"ugyldige parametre: {exc}", "invalid_params")
        try:
            await timer_self_service.assert_project_allowed(
                db, company=company, user=access.user, role=membership.role, project_id=project_id
            )
            own_emp = await timer_self_service.resolve_own_employee(
                db, company_id=company.id, user_id=access.user.id
            )
            clock = await timelister_service.start_clock(
                db,
                company=company,
                user=access.user,
                project_id=project_id,
                employee_id=own_emp.id if own_emp is not None else None,
                activity=activity,
                description=description,
                billable=billable,
                entry_kind=entry_kind,
            )
        except TimerError as exc:
            await db.rollback()
            return _mcp_tool_err(str(exc), "timer_error")
        return _mcp_tool_ok(
            {
                "id": clock.id,
                "company_id": company.id,
                "project_id": clock.project_id,
                "project_code": clock.project.code if clock.project else "",
                "project_name": clock.project.name if clock.project else "",
                "started_at": as_utc(clock.started_at).isoformat(),
                "activity": clock.activity,
                "entry_kind": clock.entry_kind,
            }
        )

    if tool_name == "stop_my_clock":
        if not has_permission(membership.role, Permission.TIME_SELF_WRITE):
            return _mcp_tool_err("rollen din mangler time:self:write-tilgang", "permission_denied")
        if AgentKeyScope.WRITE not in key.scope_set:
            if AgentKeyScope.WRITE in key.approval_scope_set:
                return _mcp_tool_err(
                    "å stoppe stempling krever manuell godkjenning for denne nøkkelen "
                    "(bruk REST API POST /api/v1/companies/{id}/timelister/meg/stempling/stopp)",
                    "approval_required",
                )
            return _mcp_tool_err(
                "nøkkelen mangler tilgangen «write» for å stoppe stempling", "missing_scope"
            )
        try:
            raw_break = arguments.get("break_minutes")
            break_minutes = (
                _parse_int_arg(
                    raw_break,
                    "break_minutes",
                    min_value=-1_000_000,
                    max_value=1_000_000,
                )
                if raw_break is not None and raw_break != ""
                else 0
            )
            raw_stop_activity = arguments.get("activity")
            raw_stop_description = arguments.get("description")
            if raw_stop_activity is not None and not isinstance(raw_stop_activity, str):
                return _mcp_tool_err("activity må være en tekststreng", "invalid_params")
            if raw_stop_description is not None and not isinstance(raw_stop_description, str):
                return _mcp_tool_err("description må være en tekststreng", "invalid_params")
            stop_activity = raw_stop_activity.strip() if raw_stop_activity is not None else None
            stop_description = (
                raw_stop_description.strip() if raw_stop_description is not None else None
            )
            if (stop_activity is not None and "\x00" in stop_activity) or (
                stop_description is not None and "\x00" in stop_description
            ):
                return _mcp_tool_err("ugyldige kontrolltegn i tekstfelt", "invalid_params")
        except (ValueError, TypeError) as exc:
            return _mcp_tool_err(str(exc), "timer_error")
        try:
            own_emp = await timer_self_service.resolve_own_employee(
                db, company_id=company.id, user_id=access.user.id
            )
            entry = await timelister_service.stop_clock(
                db,
                company=company,
                user=access.user,
                employee_id=own_emp.id if own_emp is not None else None,
                break_minutes=break_minutes,
                activity=stop_activity,
                description=stop_description,
                own_only=True,
            )
        except TimerError as exc:
            await db.rollback()
            return _mcp_tool_err(str(exc), "timer_error")
        return _mcp_tool_ok(
            {
                "id": entry.id,
                "company_id": company.id,
                "project_id": entry.project_id,
                "project_code": entry.project.code if entry.project else "",
                "project_name": entry.project.name if entry.project else "",
                "worked_on": entry.worked_on.isoformat(),
                "hours": str(entry.hours),
                "duration_seconds": entry.duration_seconds,
                "duration_minutes": seconds_to_exact_minutes(entry.duration_seconds),
                "duration_display": format_duration(entry.duration_seconds),
                "activity": entry.activity,
                "entry_kind": entry.entry_kind,
            }
        )

    if tool_name == "get_my_shifts":
        if not has_permission(membership.role, Permission.EMPLOYEE_SELF_READ):
            return _mcp_tool_err("manglende tilgang til egne vakter", "permission_denied")
        today = utc_now().astimezone(_OSLO_TZ).date()
        raw_from = arguments.get("date_from")
        raw_to = arguments.get("date_to")
        try:
            if raw_from is not None and raw_from != "":
                if not isinstance(raw_from, str):
                    raise ValueError("date_from")
                d_from = date.fromisoformat(raw_from.strip())
                vaktplan_service._check_vaktplan_date(d_from, label="date_from")
            else:
                d_from = today
            if raw_to is not None and raw_to != "":
                if not isinstance(raw_to, str):
                    raise ValueError("date_to")
                d_to = date.fromisoformat(raw_to.strip())
                vaktplan_service._check_vaktplan_date(d_to, label="date_to")
            else:
                d_to = d_from + timedelta(days=28)
        except ValueError:
            return _mcp_tool_err("ugyldig datoformat (bruk YYYY-MM-DD)", "invalid_date")
        except InvalidVaktplanDataError as exc:
            return _mcp_tool_err(str(exc), "invalid_date")
        if d_to < d_from:
            return _mcp_tool_err("date_to må være lik eller etter date_from", "invalid_date")
        if (d_to - d_from).days > 366:
            d_to = d_from + timedelta(days=366)
        own_emp = await timer_self_service.resolve_own_employee(
            db, company_id=company.id, user_id=access.user.id
        )
        if own_emp is None:
            return _mcp_tool_ok(
                {
                    "company_id": company.id,
                    "has_employee_profile": False,
                    "my_shifts": [],
                    "open_shifts": [],
                }
            )
        my_shifts = list(
            await db.scalars(
                select(WorkShift)
                .where(
                    WorkShift.company_id == company.id,
                    WorkShift.employee_id == own_emp.id,
                    WorkShift.shift_date >= d_from,
                    WorkShift.shift_date <= d_to,
                    WorkShift.status.in_(
                        (WorkShiftStatus.PUBLISERT.value, WorkShiftStatus.BYTTE_ONSKET.value)
                    ),
                )
                .order_by(WorkShift.shift_date.asc(), WorkShift.start_time.asc())
                .limit(200)
            )
        )
        open_shifts = list(
            await db.scalars(
                select(WorkShift)
                .where(
                    WorkShift.company_id == company.id,
                    WorkShift.employee_id.is_(None),
                    WorkShift.shift_date >= d_from,
                    WorkShift.shift_date <= d_to,
                    WorkShift.status == WorkShiftStatus.PUBLISERT.value,
                )
                .order_by(WorkShift.shift_date.asc(), WorkShift.start_time.asc())
                .limit(200)
            )
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "has_employee_profile": True,
                "date_from": d_from.isoformat(),
                "date_to": d_to.isoformat(),
                "my_shifts": [
                    {
                        "id": s.id,
                        "shift_date": s.shift_date.isoformat(),
                        "start_time": s.start_time,
                        "end_time": s.end_time,
                        "break_minutes": s.break_minutes,
                        "planned_hours": str(s.planned_hours),
                        "role_label": s.role_label,
                        "status": s.status,
                    }
                    for s in my_shifts
                ],
                "open_shifts": [
                    {
                        "id": s.id,
                        "shift_date": s.shift_date.isoformat(),
                        "start_time": s.start_time,
                        "end_time": s.end_time,
                        "break_minutes": s.break_minutes,
                        "planned_hours": str(s.planned_hours),
                        "role_label": s.role_label,
                        "status": s.status,
                    }
                    for s in open_shifts
                ],
            }
        )

    if tool_name == "get_my_vacation_balance":
        if not has_permission(membership.role, Permission.EMPLOYEE_SELF_READ):
            return _mcp_tool_err("manglende tilgang til egen feriesaldo", "permission_denied")
        try:
            year = parse_mcp_year_arg(
                arguments.get("year"),
                default=utc_now().astimezone(_OSLO_TZ).year,
                min_value=2000,
                max_value=2150,
            )
        except ValueError as exc:
            return _mcp_tool_err(str(exc), "invalid_params")
        own_emp = await timer_self_service.resolve_own_employee(
            db, company_id=company.id, user_id=access.user.id
        )
        if own_emp is None:
            return _mcp_tool_ok(
                {
                    "company_id": company.id,
                    "year": year,
                    "has_employee_profile": False,
                    "balance": None,
                    "absences": [],
                }
            )
        try:
            balances = await fravaer_service.get_vacation_balances(db, company, year)
        except FravaerError as exc:
            return _mcp_tool_err(str(exc), "fravaer_error")
        own_bal = next((b for b in balances if b.employee_id == own_emp.id), None)
        absences = list(
            await db.scalars(
                select(AbsenceRecord)
                .where(
                    AbsenceRecord.company_id == company.id,
                    AbsenceRecord.employee_id == own_emp.id,
                )
                .order_by(AbsenceRecord.start_date.desc(), AbsenceRecord.id.desc())
                .limit(20)
            )
        )
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "year": year,
                "has_employee_profile": True,
                "balance": (
                    {
                        "entitled_days": own_bal.entitled_days,
                        "transferred_days": own_bal.transferred_days,
                        "total_available_days": str(own_bal.total_available_days),
                        "used_days": str(own_bal.used_days),
                        "planned_days": str(own_bal.planned_days),
                        "remaining_days": str(own_bal.remaining_days),
                    }
                    if own_bal is not None
                    else None
                ),
                "absences": [
                    {
                        "id": a.id,
                        "kind": a.kind,
                        "status": a.status,
                        "start_date": a.start_date.isoformat(),
                        "end_date": a.end_date.isoformat(),
                        "workdays": str(a.workdays),
                    }
                    for a in absences
                ],
            }
        )

    if tool_name == "list_my_payslips":
        if not has_permission(membership.role, Permission.EMPLOYEE_SELF_READ):
            return _mcp_tool_err("manglende tilgang til egne lønnsslipper", "permission_denied")
        own_emp = await timer_self_service.resolve_own_employee(
            db, company_id=company.id, user_id=access.user.id
        )
        if own_emp is None:
            return _mcp_tool_ok(
                {
                    "company_id": company.id,
                    "has_employee_profile": False,
                    "payslips": [],
                }
            )
        rows = (
            await db.execute(
                select(PayrollRun, PayrollRunLine)
                .join(PayrollRunLine, PayrollRunLine.payroll_run_id == PayrollRun.id)
                .where(
                    PayrollRun.company_id == company.id,
                    PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                    PayrollRunLine.company_id == company.id,
                    PayrollRunLine.employee_id == own_emp.id,
                )
                .order_by(PayrollRun.year.desc(), PayrollRun.month.desc(), PayrollRun.id.desc())
                .limit(24)
            )
        ).all()
        return _mcp_tool_ok(
            {
                "company_id": company.id,
                "has_employee_profile": True,
                "payslips": [
                    {
                        "run_id": run.id,
                        "period": run.period,
                        "payday": run.payday.isoformat(),
                        "gross_salary": str(ln.gross_salary),
                        "forskuddstrekk": str(ln.forskuddstrekk),
                        "net_pay": str(ln.net_pay),
                    }
                    for run, ln in rows
                ],
            }
        )

    return None
