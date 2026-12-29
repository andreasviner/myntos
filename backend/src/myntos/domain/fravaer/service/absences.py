"""Absence CRUD, approval workflow, employer sick-period tracking, and follow-up calendar."""

from __future__ import annotations

from collections.abc import Collection
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import Select, and_, case, false, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.fravaer.errors import (
    AbsenceNotFoundError,
    AbsenceOverlapError,
    AbsenceStateError,
    InvalidAbsenceDataError,
)
from myntos.domain.fravaer.models import AbsenceKind, AbsenceRecord, AbsenceStatus
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn.models import Employee

from ._common import (
    _INACTIVE_ABSENCE_STATUSES,
    _KIND_LABELS_NB,
    _MAX_PG_INT32,
    _SICK_KINDS,
    _VALID_ABSENCE_KINDS,
    _VALID_ABSENCE_STATUSES,
    _VALID_CREATE_STATUSES,
    EMPLOYER_SICK_PERIOD_DAYS,
    MAX_ABSENCE_SPAN_DAYS,
    SickLeaveFollowupCase,
    _check_date_in_range,
    _check_fravaer_decimal,
    _clean_fravaer_text,
    _is_valid_pg_id,
    _load_employee,
    _reject_nul,
    build_sick_leave_milestones,
    count_norwegian_workdays,
)


def _validate_absence_fields(
    *,
    kind: str,
    start_date: date,
    end_date: date,
    degree_percent: Decimal,
    workdays: Decimal | None,
) -> tuple[Decimal, Decimal]:
    if kind not in _VALID_ABSENCE_KINDS:
        raise InvalidAbsenceDataError(f"ugyldig fraværstype «{kind}»")
    _check_date_in_range(start_date, label="startdato")
    _check_date_in_range(end_date, label="sluttdato")
    if end_date < start_date:
        raise InvalidAbsenceDataError("sluttdato kan ikke være før startdato")
    if (end_date - start_date).days + 1 > MAX_ABSENCE_SPAN_DAYS:
        raise InvalidAbsenceDataError(
            f"en enkelt fraværsregistrering kan ikke overstige {MAX_ABSENCE_SPAN_DAYS} dager"
        )
    _check_fravaer_decimal(
        degree_percent,
        error_message="fraværsgrad må være større enn 0 % og høyst 100 %",
        max_abs=Decimal("100.00"),
    )
    clean_degree = degree_percent.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if clean_degree <= ZERO or clean_degree > Decimal("100.00"):
        raise InvalidAbsenceDataError("fraværsgrad må være større enn 0 % og høyst 100 %")

    if workdays is not None:
        _check_fravaer_decimal(
            workdays,
            error_message="antall arbeidsdager må være mellom 0 og 999,99",
            max_abs=Decimal("999.99"),
        )
        clean_workdays = workdays.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    else:
        clean_workdays = count_norwegian_workdays(start_date, end_date, degree_percent=clean_degree)
    if clean_workdays < ZERO or clean_workdays > Decimal("999.99"):
        raise InvalidAbsenceDataError("antall arbeidsdager må være mellom 0 og 999,99")
    return clean_degree, clean_workdays


async def _assert_no_overlap(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    start_date: date,
    end_date: date,
    exclude_absence_id: int | None = None,
) -> None:
    query = select(AbsenceRecord).where(
        AbsenceRecord.company_id == company.id,
        AbsenceRecord.employee_id == employee_id,
        AbsenceRecord.status.notin_(tuple(_INACTIVE_ABSENCE_STATUSES)),
        AbsenceRecord.start_date <= end_date,
        AbsenceRecord.end_date >= start_date,
    )
    if exclude_absence_id is not None:
        query = query.where(AbsenceRecord.id != exclude_absence_id)
    conflict = await db.scalar(query)
    if conflict is not None:
        label = _KIND_LABELS_NB.get(conflict.kind, conflict.kind)
        raise AbsenceOverlapError(
            f"fraværet overlapper med eksisterende {label} "
            f"({conflict.start_date.isoformat()} til {conflict.end_date.isoformat()})"
        )


async def _lock_employee_for_absences(
    db: AsyncSession, *, company_id: int, employee_id: int
) -> None:
    """Serialize all absence writes & sick-period recomputations per employee."""
    await db.execute(
        select(Employee.id)
        .where(Employee.id == employee_id, Employee.company_id == company_id)
        .with_for_update()
    )


async def _recompute_employee_sick_periods(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
) -> None:
    """Recalculate 16-day arbeidsgiverperiode & NAV days across an employee's active sick leaves.

    Under folketrygdloven § 8-19 (3), a new 16-day employer period only begins
    once the employee has returned to work for at least 16 consecutive calendar
    days. Walking all non-cancelled/non-rejected sick leaves in chronological
    order guarantees that editing, rejecting, cancelling, or deleting an earlier
    record keeps every subsequent record accurate.
    """
    rows = list(
        await db.scalars(
            select(AbsenceRecord)
            .where(
                AbsenceRecord.company_id == company.id,
                AbsenceRecord.employee_id == employee_id,
                AbsenceRecord.kind.in_(tuple(_SICK_KINDS)),
            )
            .order_by(AbsenceRecord.start_date.asc(), AbsenceRecord.id.asc())
            .execution_options(populate_existing=True)
        )
    )
    used_employer_days = 0
    prev_end: date | None = None

    for row in rows:
        if row.status in _INACTIVE_ABSENCE_STATUSES:
            row.employer_period_days = 0
            row.nav_period_days = 0
            continue

        if prev_end is not None:
            gap_days = (row.start_date - prev_end).days - 1
            if gap_days >= EMPLOYER_SICK_PERIOD_DAYS:
                used_employer_days = 0

        cal_days = (row.end_date - row.start_date).days + 1
        remaining_cap = max(0, EMPLOYER_SICK_PERIOD_DAYS - used_employer_days)
        emp_days = min(cal_days, remaining_cap)
        nav_days = max(0, cal_days - emp_days)

        row.employer_period_days = emp_days
        row.nav_period_days = nav_days
        used_employer_days += emp_days
        prev_end = row.end_date

    await db.flush()


async def _sick_spell_first_day(
    db: AsyncSession,
    company: Company,
    record: AbsenceRecord,
) -> date:
    """Return the skjæringstidspunkt (first absence day) for ``record``'s sick-leave spell.

    Under folketrygdloven § 8-10 and § 8-19 (3), contiguous sick absences separated
    by fewer than 16 calendar days belong to the same spell and share the G rate
    in effect on the first day of that spell.
    """
    if record.kind not in _SICK_KINDS:
        return record.start_date
    rows = list(
        await db.scalars(
            select(AbsenceRecord)
            .where(
                AbsenceRecord.company_id == company.id,
                AbsenceRecord.employee_id == record.employee_id,
                AbsenceRecord.kind.in_(tuple(_SICK_KINDS)),
                AbsenceRecord.start_date <= record.start_date,
                AbsenceRecord.status.notin_(tuple(_INACTIVE_ABSENCE_STATUSES)),
            )
            .order_by(AbsenceRecord.start_date.asc(), AbsenceRecord.id.asc())
        )
    )
    spell_start = record.start_date
    prev_end: date | None = None
    for row in rows:
        if prev_end is None or (row.start_date - prev_end).days - 1 >= EMPLOYER_SICK_PERIOD_DAYS:
            spell_start = row.start_date
            prev_end = row.end_date
        else:
            prev_end = max(prev_end, row.end_date)
        if row.id == record.id:
            return spell_start
    return record.start_date


async def get_absence(
    db: AsyncSession,
    company: Company,
    absence_id: int,
    *,
    for_update: bool = False,
) -> AbsenceRecord:
    """Load one absence record strictly scoped to ``company.id``, or raise 404."""
    if not _is_valid_pg_id(absence_id):
        raise AbsenceNotFoundError("finner ikke fraværsregistreringen")
    stmt = (
        select(AbsenceRecord)
        .options(selectinload(AbsenceRecord.employee), selectinload(AbsenceRecord.nav_refund_claim))
        .where(AbsenceRecord.id == absence_id, AbsenceRecord.company_id == company.id)
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    row = await db.scalar(stmt)
    if row is None:
        raise AbsenceNotFoundError("finner ikke fraværsregistreringen")
    return row


def _filtered_absence_query(
    company: Company,
    *,
    employee_id: int | None = None,
    kind: str | None = None,
    status: str | None = None,
    year: int | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> Select[tuple[AbsenceRecord]]:
    if kind is not None and kind not in _VALID_ABSENCE_KINDS:
        raise InvalidAbsenceDataError(f"ugyldig fraværstype «{kind}»")
    if status is not None and status not in _VALID_ABSENCE_STATUSES:
        raise InvalidAbsenceDataError(f"ugyldig status «{status}»")
    if year is not None and (isinstance(year, bool) or year < 2000 or year > 2150):
        raise InvalidAbsenceDataError("årstall må være mellom 2000 og 2150")

    query = select(AbsenceRecord).where(AbsenceRecord.company_id == company.id)
    if employee_id is not None:
        if not _is_valid_pg_id(employee_id):
            query = query.where(false())
        else:
            query = query.where(AbsenceRecord.employee_id == employee_id)
    if kind is not None:
        query = query.where(AbsenceRecord.kind == kind)
    if status is not None:
        query = query.where(AbsenceRecord.status == status)
    if year is not None:
        query = query.where(
            AbsenceRecord.start_date <= date(year, 12, 31),
            AbsenceRecord.end_date >= date(year, 1, 1),
        )
    if from_date is not None:
        query = query.where(AbsenceRecord.end_date >= from_date)
    if to_date is not None:
        query = query.where(AbsenceRecord.start_date <= to_date)
    return query


async def count_absence_headlines(
    db: AsyncSession,
    company: Company,
    *,
    today: date,
    employee_id: int | None = None,
    kind: str | None = None,
    status: str | None = None,
    year: int | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> tuple[int, int]:
    """Return ``(pending_count, active_sick_count)`` over the filtered absence set in SQL."""
    base = _filtered_absence_query(
        company,
        employee_id=employee_id,
        kind=kind,
        status=status,
        year=year,
        from_date=from_date,
        to_date=to_date,
    ).subquery()
    pending_expr = func.coalesce(
        func.sum(case((base.c.status == AbsenceStatus.SOKT.value, 1), else_=0)),
        0,
    )
    active_sick_expr = func.coalesce(
        func.sum(
            case(
                (
                    and_(
                        base.c.kind.in_(
                            (AbsenceKind.EGENMELDING.value, AbsenceKind.SYKEMELDING.value)
                        ),
                        base.c.status.in_((AbsenceStatus.SOKT.value, AbsenceStatus.GODKJENT.value)),
                        base.c.start_date <= today,
                        base.c.end_date >= today,
                    ),
                    1,
                ),
                else_=0,
            )
        ),
        0,
    )
    row = (await db.execute(select(pending_expr, active_sick_expr))).one()
    return int(row[0]), int(row[1])


async def list_absences(
    db: AsyncSession,
    company: Company,
    *,
    employee_id: int | None = None,
    kind: str | None = None,
    status: str | None = None,
    year: int | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[AbsenceRecord]:
    """List absence records for ``company`` with optional filters."""
    if isinstance(offset, bool) or offset < 0:
        raise InvalidAbsenceDataError("offset og limit må være gyldige ikke-negative heltall")
    if limit is not None and (isinstance(limit, bool) or limit < 0 or limit > _MAX_PG_INT32):
        raise InvalidAbsenceDataError("offset og limit må være gyldige ikke-negative heltall")

    query = (
        _filtered_absence_query(
            company,
            employee_id=employee_id,
            kind=kind,
            status=status,
            year=year,
            from_date=from_date,
            to_date=to_date,
        )
        .options(selectinload(AbsenceRecord.employee), selectinload(AbsenceRecord.nav_refund_claim))
        .order_by(AbsenceRecord.start_date.desc(), AbsenceRecord.id.desc())
    )
    if offset > _MAX_PG_INT32:
        return []
    if offset > 0:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)

    return list(await db.scalars(query))


async def create_absence(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    kind: str,
    start_date: date,
    end_date: date,
    status: str = AbsenceStatus.SOKT.value,
    workdays: Decimal | None = None,
    degree_percent: Decimal = Decimal("100.00"),
    notes: str | None = None,
    user_id: int | None = None,
) -> AbsenceRecord:
    """Create a new absence record or vacation request with overlap & holiday checks."""
    if status not in _VALID_CREATE_STATUSES:
        raise InvalidAbsenceDataError(
            "ny registrering må opprettes med status «utkast» eller «sokt»"
        )
    emp = await _load_employee(db, company, employee_id)
    await _lock_employee_for_absences(db, company_id=company.id, employee_id=emp.id)
    clean_degree, clean_workdays = _validate_absence_fields(
        kind=kind,
        start_date=start_date,
        end_date=end_date,
        degree_percent=degree_percent,
        workdays=workdays,
    )
    await _assert_no_overlap(
        db,
        company=company,
        employee_id=emp.id,
        start_date=start_date,
        end_date=end_date,
    )

    clean_notes = _clean_fravaer_text(notes, max_len=1000)
    cal_days = (end_date - start_date).days + 1
    nav_days_initial = cal_days if kind == AbsenceKind.FORELDREPERMISJON.value else 0

    record = AbsenceRecord(
        company_id=company.id,
        employee_id=emp.id,
        kind=kind,
        status=status,
        start_date=start_date,
        end_date=end_date,
        workdays=clean_workdays,
        degree_percent=clean_degree,
        employer_period_days=0,
        nav_period_days=nav_days_initial,
        notes=clean_notes,
        requested_by_user_id=user_id,
        created_at=utc_now(),
    )
    db.add(record)
    await db.flush()

    if kind in _SICK_KINDS:
        await _recompute_employee_sick_periods(db, company=company, employee_id=emp.id)

    return await get_absence(db, company, record.id)


async def update_absence(
    db: AsyncSession,
    *,
    company: Company,
    absence_id: int,
    kind: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    workdays: Decimal | None = None,
    recalculate_workdays: bool = False,
    degree_percent: Decimal | None = None,
    notes: str | None = None,
    clear_notes: bool = False,
    status: str | None = None,
) -> AbsenceRecord:
    """Update an editable absence record, or cancel an existing one."""
    if not _is_valid_pg_id(absence_id):
        raise AbsenceNotFoundError("finner ikke fraværsregistreringen")
    clean_notes = _clean_fravaer_text(notes, max_len=1000) if notes is not None else None
    emp_id = await db.scalar(
        select(AbsenceRecord.employee_id).where(
            AbsenceRecord.id == absence_id, AbsenceRecord.company_id == company.id
        )
    )
    if emp_id is None:
        raise AbsenceNotFoundError("finner ikke fraværsregistreringen")
    await _lock_employee_for_absences(db, company_id=company.id, employee_id=int(emp_id))
    record = await get_absence(db, company, absence_id, for_update=True)
    was_sick = record.kind in _SICK_KINDS

    if status == AbsenceStatus.KANSELLERT.value:
        if record.nav_refund_claim_id is not None:
            raise AbsenceStateError(
                "fraværet er koblet til et bokført NAV-refusjonskrav og kan ikke kanselleres"
            )
        record.status = AbsenceStatus.KANSELLERT.value
        if clear_notes:
            record.notes = None
        elif notes is not None:
            record.notes = clean_notes
        if not was_sick:
            record.employer_period_days = 0
            record.nav_period_days = 0
        await db.flush()
        if was_sick:
            await _recompute_employee_sick_periods(
                db, company=company, employee_id=record.employee_id
            )
        return await get_absence(db, company, record.id)

    if record.status not in (AbsenceStatus.UTKAST.value, AbsenceStatus.SOKT.value):
        raise AbsenceStateError(
            "bare registreringer i status «utkast» eller «sokt» kan redigeres "
            "(godkjente fravær kan kanselleres dersom de ikke har NAV-refusjon)"
        )
    if status is not None and status not in _VALID_CREATE_STATUSES:
        raise InvalidAbsenceDataError(
            "bruk endepunktene /godkjenn eller /avvis for å godkjenne eller avslå fravær"
        )

    new_kind = kind if kind is not None else record.kind
    new_start = start_date if start_date is not None else record.start_date
    new_end = end_date if end_date is not None else record.end_date
    new_degree = degree_percent if degree_percent is not None else record.degree_percent

    dates_or_degree_changed = (
        new_start != record.start_date
        or new_end != record.end_date
        or new_degree != record.degree_percent
    )
    explicit_workdays: Decimal | None
    if workdays is not None:
        explicit_workdays = workdays
    elif recalculate_workdays or dates_or_degree_changed:
        explicit_workdays = None
    else:
        explicit_workdays = record.workdays

    clean_degree, clean_workdays = _validate_absence_fields(
        kind=new_kind,
        start_date=new_start,
        end_date=new_end,
        degree_percent=new_degree,
        workdays=explicit_workdays,
    )
    await _assert_no_overlap(
        db,
        company=company,
        employee_id=record.employee_id,
        start_date=new_start,
        end_date=new_end,
        exclude_absence_id=record.id,
    )

    record.kind = new_kind
    record.start_date = new_start
    record.end_date = new_end
    record.degree_percent = clean_degree
    record.workdays = clean_workdays
    if status is not None:
        record.status = status
    if clear_notes:
        record.notes = None
    elif notes is not None:
        record.notes = clean_notes

    if new_kind == AbsenceKind.FORELDREPERMISJON.value:
        record.employer_period_days = 0
        record.nav_period_days = (new_end - new_start).days + 1
    elif new_kind not in _SICK_KINDS:
        record.employer_period_days = 0
        record.nav_period_days = 0

    await db.flush()
    if was_sick or new_kind in _SICK_KINDS:
        await _recompute_employee_sick_periods(db, company=company, employee_id=record.employee_id)

    return await get_absence(db, company, record.id)


async def delete_absence(
    db: AsyncSession,
    *,
    company: Company,
    absence_id: int,
    allowed_statuses: Collection[str] | None = None,
) -> None:
    """Delete an unapproved, rejected, or cancelled absence record.

    When ``allowed_statuses`` is supplied (for example ``(SOKT, UTKAST)`` from
    employee self-service), the status gate is enforced under the canonical
    employee + absence ``FOR UPDATE`` lock so concurrent approvals/rejections
    cannot be deleted via TOCTOU.
    """
    if not _is_valid_pg_id(absence_id):
        raise AbsenceNotFoundError("finner ikke fraværsregistreringen")
    emp_id_lookup = await db.scalar(
        select(AbsenceRecord.employee_id).where(
            AbsenceRecord.id == absence_id, AbsenceRecord.company_id == company.id
        )
    )
    if emp_id_lookup is None:
        raise AbsenceNotFoundError("finner ikke fraværsregistreringen")
    await _lock_employee_for_absences(db, company_id=company.id, employee_id=int(emp_id_lookup))
    record = await get_absence(db, company, absence_id, for_update=True)
    if allowed_statuses is not None and record.status not in allowed_statuses:
        raise AbsenceStateError("bare ubehandlede søknader kan trekkes tilbake")
    if record.status == AbsenceStatus.GODKJENT.value:
        raise AbsenceStateError(
            "godkjente fravær kan ikke slettes direkte; sett status til «kansellert» i stedet"
        )
    if record.nav_refund_claim_id is not None:
        raise AbsenceStateError("fraværet er koblet til et NAV-refusjonskrav og kan ikke slettes")
    emp_id = record.employee_id
    was_sick = record.kind in _SICK_KINDS
    await db.delete(record)
    await db.flush()
    if was_sick:
        await _recompute_employee_sick_periods(db, company=company, employee_id=emp_id)


async def approve_absence(
    db: AsyncSession,
    *,
    company: Company,
    absence_id: int,
    user_id: int | None = None,
) -> AbsenceRecord:
    """Approve a pending (``utkast`` or ``sokt``) absence request."""
    if not _is_valid_pg_id(absence_id):
        raise AbsenceNotFoundError("finner ikke fraværsregistreringen")
    emp_id = await db.scalar(
        select(AbsenceRecord.employee_id).where(
            AbsenceRecord.id == absence_id, AbsenceRecord.company_id == company.id
        )
    )
    if emp_id is None:
        raise AbsenceNotFoundError("finner ikke fraværsregistreringen")
    await _lock_employee_for_absences(db, company_id=company.id, employee_id=int(emp_id))
    record = await get_absence(db, company, absence_id, for_update=True)
    if record.status not in (AbsenceStatus.UTKAST.value, AbsenceStatus.SOKT.value):
        raise AbsenceStateError(
            "bare registreringer med status «utkast» eller «sokt» kan godkjennes"
        )
    if user_id is not None and record.employee is not None and record.employee.user_id == user_id:
        from myntos.domain.identity.access import Permission, has_permission
        from myntos.domain.identity.errors import PermissionDeniedError
        from myntos.domain.identity.models import CompanyMembership, User

        other_managers = list(
            await db.scalars(
                select(CompanyMembership)
                .join(User, User.id == CompanyMembership.user_id)
                .where(
                    CompanyMembership.company_id == company.id,
                    CompanyMembership.user_id != user_id,
                    User.is_active.is_(True),
                    User.deleted_at.is_(None),
                )
            )
        )
        if any(has_permission(m.role, Permission.LEDGER_CLOSE) for m in other_managers):
            raise PermissionDeniedError(
                "du kan ikke godkjenne din egen fraværssøknad når selskapet har en annen leder"
            )

    record.status = AbsenceStatus.GODKJENT.value
    record.approved_by_user_id = user_id
    record.approved_at = utc_now()
    record.rejection_reason = None
    await db.flush()
    if record.kind in _SICK_KINDS:
        await _recompute_employee_sick_periods(db, company=company, employee_id=record.employee_id)
    return await get_absence(db, company, record.id)


async def reject_absence(
    db: AsyncSession,
    *,
    company: Company,
    absence_id: int,
    reason: str,
    user_id: int | None = None,
) -> AbsenceRecord:
    """Reject a pending absence request with a written reason."""
    _reject_nul(reason)
    cleaned = reason.strip()
    if not cleaned:
        raise InvalidAbsenceDataError("avslag krever en skriftlig begrunnelse")
    if not _is_valid_pg_id(absence_id):
        raise AbsenceNotFoundError("finner ikke fraværsregistreringen")
    emp_id = await db.scalar(
        select(AbsenceRecord.employee_id).where(
            AbsenceRecord.id == absence_id, AbsenceRecord.company_id == company.id
        )
    )
    if emp_id is None:
        raise AbsenceNotFoundError("finner ikke fraværsregistreringen")
    await _lock_employee_for_absences(db, company_id=company.id, employee_id=int(emp_id))
    record = await get_absence(db, company, absence_id, for_update=True)
    if record.status not in (AbsenceStatus.UTKAST.value, AbsenceStatus.SOKT.value):
        raise AbsenceStateError("bare registreringer med status «utkast» eller «sokt» kan avslås")

    record.status = AbsenceStatus.AVSLATT.value
    record.approved_by_user_id = user_id
    record.approved_at = utc_now()
    record.rejection_reason = cleaned[:500]
    if record.kind not in _SICK_KINDS:
        record.employer_period_days = 0
        record.nav_period_days = 0
    await db.flush()
    if record.kind in _SICK_KINDS:
        await _recompute_employee_sick_periods(db, company=company, employee_id=record.employee_id)
    return await get_absence(db, company, record.id)


# --- Statutory sick-leave follow-up calendar ------------------------------------------


async def get_sick_leave_followups(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date | None = None,
) -> list[SickLeaveFollowupCase]:
    """Compute statutory Norwegian employer follow-up milestones for active sick leaves.

    Groups contiguous ``egenmelding`` and ``sykemelding`` records (gap < 16 days)
    into sick-leave spells per employee, returning every spell active on ``as_of``
    along with day 16, week 4, week 7, week 26, and week 52 deadlines.
    """
    from myntos.domain.faktura.payments import today_in_norway

    ref_date = as_of or today_in_norway()
    rows = list(
        await db.scalars(
            select(AbsenceRecord)
            .options(selectinload(AbsenceRecord.employee))
            .where(
                AbsenceRecord.company_id == company.id,
                AbsenceRecord.kind.in_(tuple(_SICK_KINDS)),
                AbsenceRecord.status.in_((AbsenceStatus.SOKT.value, AbsenceStatus.GODKJENT.value)),
            )
            .order_by(
                AbsenceRecord.employee_id.asc(),
                AbsenceRecord.start_date.asc(),
                AbsenceRecord.id.asc(),
            )
        )
    )

    # Group contiguous spells per employee.
    by_emp: dict[int, list[AbsenceRecord]] = {}
    for row in rows:
        by_emp.setdefault(row.employee_id, []).append(row)

    cases: list[SickLeaveFollowupCase] = []
    for emp_rows in by_emp.values():
        spells: list[list[AbsenceRecord]] = []
        for rec in emp_rows:
            if not spells:
                spells.append([rec])
                continue
            prev_spell = spells[-1]
            prev_end = max(r.end_date for r in prev_spell)
            gap_days = (rec.start_date - prev_end).days - 1
            if gap_days < EMPLOYER_SICK_PERIOD_DAYS:
                prev_spell.append(rec)
            else:
                spells.append([rec])

        for spell in spells:
            first_day = min(r.start_date for r in spell)
            last_day = max(r.end_date for r in spell)
            if not (first_day <= ref_date <= last_day):
                continue

            # Merge overlapping sick records in the spell so return-to-work gaps
            # (< 16 days) are excluded from sick-day counts and AGP end date.
            merged: list[tuple[date, date]] = []
            for rec in sorted(spell, key=lambda r: (r.start_date, r.end_date)):
                if not merged or rec.start_date > merged[-1][1] + timedelta(days=1):
                    merged.append((rec.start_date, rec.end_date))
                else:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], rec.end_date))

            days_sick = sum(
                (min(end, ref_date) - start).days + 1 for start, end in merged if start <= ref_date
            )
            total_spell_days = sum((end - start).days + 1 for start, end in merged)

            remaining_agp = EMPLOYER_SICK_PERIOD_DAYS
            agp_end = first_day + timedelta(days=EMPLOYER_SICK_PERIOD_DAYS - 1)
            for start, end in merged:
                seg_days = (end - start).days + 1
                if seg_days >= remaining_agp:
                    agp_end = start + timedelta(days=remaining_agp - 1)
                    remaining_agp = 0
                    break
                remaining_agp -= seg_days
            if remaining_agp > 0:
                agp_end = last_day + timedelta(days=remaining_agp)

            latest = spell[-1]
            emp = latest.employee
            milestones = build_sick_leave_milestones(
                first_day, ref_date, employer_period_end=agp_end
            )

            next_ms = next((m for m in milestones if m.days_until_due >= 0), None)
            if next_ms is None and milestones:
                next_ms = milestones[-1]

            cases.append(
                SickLeaveFollowupCase(
                    employee_id=emp.id,
                    employee_name=emp.full_name,
                    fnr_masked=emp.fnr_masked,
                    latest_absence_id=latest.id,
                    kind=latest.kind,
                    status=latest.status,
                    degree_percent=latest.degree_percent,
                    first_absence_day=first_day,
                    current_end_date=last_day,
                    days_sick=days_sick,
                    employer_period_end=agp_end,
                    requires_inntektsmelding=total_spell_days > EMPLOYER_SICK_PERIOD_DAYS,
                    has_nav_refund_claim=any(r.nav_refund_claim_id is not None for r in spell),
                    next_milestone_code=next_ms.code if next_ms else None,
                    next_milestone_due_date=next_ms.due_date if next_ms else None,
                    milestones=milestones,
                )
            )

    cases.sort(key=lambda c: (c.first_absence_day, c.employee_name))
    return cases
