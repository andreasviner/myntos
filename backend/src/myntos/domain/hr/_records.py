"""HR certificates/courses and company equipment register domain operations.

Re-exported by :mod:`myntos.domain.hr.service` so all callers keep importing
from ``myntos.domain.hr.service`` unchanged while both modules stay compact.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import oslo_today, utc_now
from myntos.domain.hr._validation import (
    MAX_EXPIRING_WITHIN_DAYS,
    check_hr_date,
    check_hr_decimal,
    check_opt_hr_date,
    clean_hr_text,
    is_valid_pg_id,
    require_hr_text,
)
from myntos.domain.hr.errors import (
    HrCertificateNotFoundError,
    HrEquipmentNotFoundError,
    InvalidHrDataError,
)
from myntos.domain.hr.models import HrCertificate, HrEquipment
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.errors import EmployeeNotFoundError
from myntos.domain.lonn.models import Employee


async def load_hr_employee(db: AsyncSession, company: Company, employee_id: int) -> Employee:
    """Resolve an employee strictly within ``company`` with PostgreSQL INT32 bounds guard."""
    if not is_valid_pg_id(employee_id):
        raise EmployeeNotFoundError("finner ikke den ansatte")
    return await lonn_service.get_employee(db, company, employee_id)


# --- Certificates & Courses (HrCertificate) ---------------------------------------------


async def list_certificates(
    db: AsyncSession,
    company: Company,
    *,
    employee_id: int | None = None,
    expiring_within_days: int | None = None,
    today: date | None = None,
) -> list[HrCertificate]:
    if employee_id is not None and not is_valid_pg_id(employee_id):
        return []
    query = (
        select(HrCertificate)
        .options(selectinload(HrCertificate.employee))
        .where(HrCertificate.company_id == company.id)
        .order_by(HrCertificate.expires_at.asc().nullslast(), HrCertificate.name.asc())
    )
    if employee_id is not None:
        query = query.where(HrCertificate.employee_id == employee_id)
    if expiring_within_days is not None:
        if expiring_within_days < 0 or expiring_within_days > MAX_EXPIRING_WITHIN_DAYS:
            raise InvalidHrDataError(
                f"expiring_within_days må være mellom 0 og {MAX_EXPIRING_WITHIN_DAYS}"
            )
        ref_today = check_hr_date(today or oslo_today(), label="dato")
        cutoff = ref_today + timedelta(days=expiring_within_days)
        query = query.where(
            HrCertificate.expires_at.is_not(None),
            HrCertificate.expires_at <= cutoff,
        )
    return list(await db.scalars(query))


async def get_certificate(
    db: AsyncSession, company: Company, certificate_id: int, *, for_update: bool = False
) -> HrCertificate:
    if not is_valid_pg_id(certificate_id):
        raise HrCertificateNotFoundError("finner ikke kurset eller sertifikatet")
    stmt = (
        select(HrCertificate)
        .options(selectinload(HrCertificate.employee))
        .where(HrCertificate.id == certificate_id, HrCertificate.company_id == company.id)
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    row = await db.scalar(stmt)
    if row is None:
        raise HrCertificateNotFoundError("finner ikke kurset eller sertifikatet")
    return row


async def create_certificate(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    name: str,
    issuer: str | None = None,
    issued_date: date | None = None,
    expires_at: date | None = None,
    certificate_number: str | None = None,
    notes: str | None = None,
) -> HrCertificate:
    emp = await load_hr_employee(db, company, employee_id)
    clean_name = require_hr_text(
        name, max_len=160, error_message="sertifikatet eller kurset må ha et navn"
    )
    check_opt_hr_date(issued_date, label="utstedelsesdato")
    check_opt_hr_date(expires_at, label="utløpsdato")
    if issued_date is not None and expires_at is not None and expires_at < issued_date:
        raise InvalidHrDataError("utløpsdato kan ikke være før utstedelsesdato")
    row = HrCertificate(
        company_id=company.id,
        employee_id=emp.id,
        name=clean_name,
        issuer=clean_hr_text(issuer, max_len=160),
        issued_date=issued_date,
        expires_at=expires_at,
        certificate_number=clean_hr_text(certificate_number, max_len=80),
        notes=clean_hr_text(notes, max_len=500),
        created_at=utc_now(),
    )
    db.add(row)
    await db.flush()
    return await get_certificate(db, company, row.id)


async def update_certificate(
    db: AsyncSession,
    *,
    company: Company,
    certificate_id: int,
    name: str | None = None,
    issuer: str | None = None,
    issued_date: date | None = None,
    expires_at: date | None = None,
    clear_expires_at: bool = False,
    certificate_number: str | None = None,
    notes: str | None = None,
) -> HrCertificate:
    row = await get_certificate(db, company, certificate_id, for_update=True)
    next_name = (
        require_hr_text(name, max_len=160, error_message="sertifikatet eller kurset må ha et navn")
        if name is not None
        else row.name
    )
    next_issuer = clean_hr_text(issuer, max_len=160) if issuer is not None else row.issuer
    next_cert_no = (
        clean_hr_text(certificate_number, max_len=80)
        if certificate_number is not None
        else row.certificate_number
    )
    next_notes = clean_hr_text(notes, max_len=500) if notes is not None else row.notes
    next_issued = (
        check_hr_date(issued_date, label="utstedelsesdato")
        if issued_date is not None
        else row.issued_date
    )
    next_expires = (
        None
        if clear_expires_at
        else (
            check_hr_date(expires_at, label="utløpsdato")
            if expires_at is not None
            else row.expires_at
        )
    )
    if next_issued is not None and next_expires is not None and next_expires < next_issued:
        raise InvalidHrDataError("utløpsdato kan ikke være før utstedelsesdato")

    row.name = next_name
    row.issuer = next_issuer
    row.issued_date = next_issued
    row.expires_at = next_expires
    row.certificate_number = next_cert_no
    row.notes = next_notes
    await db.flush()
    return row


async def delete_certificate(db: AsyncSession, *, company: Company, certificate_id: int) -> None:
    row = await get_certificate(db, company, certificate_id, for_update=True)
    await db.delete(row)
    await db.flush()


# --- Equipment Register (HrEquipment) ---------------------------------------------------


async def list_equipment(
    db: AsyncSession,
    company: Company,
    *,
    employee_id: int | None = None,
    unreturned_only: bool = False,
) -> list[HrEquipment]:
    if employee_id is not None and not is_valid_pg_id(employee_id):
        return []
    query = (
        select(HrEquipment)
        .options(selectinload(HrEquipment.employee))
        .where(HrEquipment.company_id == company.id)
        .order_by(HrEquipment.returned_on.asc().nullsfirst(), HrEquipment.handed_out_on.desc())
    )
    if employee_id is not None:
        query = query.where(HrEquipment.employee_id == employee_id)
    if unreturned_only:
        query = query.where(HrEquipment.returned_on.is_(None))
    return list(await db.scalars(query))


async def get_equipment(
    db: AsyncSession, company: Company, equipment_id: int, *, for_update: bool = False
) -> HrEquipment:
    if not is_valid_pg_id(equipment_id):
        raise HrEquipmentNotFoundError("finner ikke utstyrsregistreringen")
    stmt = (
        select(HrEquipment)
        .options(selectinload(HrEquipment.employee))
        .where(HrEquipment.id == equipment_id, HrEquipment.company_id == company.id)
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    row = await db.scalar(stmt)
    if row is None:
        raise HrEquipmentNotFoundError("finner ikke utstyrsregistreringen")
    return row


async def create_equipment(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    item_name: str,
    handed_out_on: date,
    serial_number: str | None = None,
    returned_on: date | None = None,
    value_nok: Decimal | None = None,
    notes: str | None = None,
) -> HrEquipment:
    emp = await load_hr_employee(db, company, employee_id)
    clean_name = require_hr_text(item_name, max_len=160, error_message="utstyret må ha et navn")
    check_hr_date(handed_out_on, label="utleveringsdato")
    check_opt_hr_date(returned_on, label="innleveringsdato")
    if returned_on is not None and returned_on < handed_out_on:
        raise InvalidHrDataError("innleveringsdato kan ikke være før utleveringsdato")
    clean_value: Decimal | None = None
    if value_nok is not None:
        check_hr_decimal(
            value_nok, error_message="verdi i NOK må være et gyldig ikke-negativt beløp"
        )
        if value_nok < ZERO:
            raise InvalidHrDataError("verdi i NOK kan ikke være negativ")
        clean_value = quantize_money(value_nok)
    row = HrEquipment(
        company_id=company.id,
        employee_id=emp.id,
        item_name=clean_name,
        serial_number=clean_hr_text(serial_number, max_len=120),
        handed_out_on=handed_out_on,
        returned_on=returned_on,
        value_nok=clean_value,
        notes=clean_hr_text(notes, max_len=500),
        created_at=utc_now(),
    )
    db.add(row)
    await db.flush()
    return await get_equipment(db, company, row.id)


async def update_equipment(
    db: AsyncSession,
    *,
    company: Company,
    equipment_id: int,
    item_name: str | None = None,
    serial_number: str | None = None,
    handed_out_on: date | None = None,
    returned_on: date | None = None,
    clear_returned_on: bool = False,
    value_nok: Decimal | None = None,
    notes: str | None = None,
) -> HrEquipment:
    row = await get_equipment(db, company, equipment_id, for_update=True)
    next_name = (
        require_hr_text(item_name, max_len=160, error_message="utstyret må ha et navn")
        if item_name is not None
        else row.item_name
    )
    next_serial = (
        clean_hr_text(serial_number, max_len=120)
        if serial_number is not None
        else row.serial_number
    )
    next_notes = clean_hr_text(notes, max_len=500) if notes is not None else row.notes
    next_handed = (
        check_hr_date(handed_out_on, label="utleveringsdato")
        if handed_out_on is not None
        else row.handed_out_on
    )
    next_returned = (
        None
        if clear_returned_on
        else (
            check_hr_date(returned_on, label="innleveringsdato")
            if returned_on is not None
            else row.returned_on
        )
    )
    if next_returned is not None and next_returned < next_handed:
        raise InvalidHrDataError("innleveringsdato kan ikke være før utleveringsdato")
    next_value = row.value_nok
    if value_nok is not None:
        check_hr_decimal(
            value_nok, error_message="verdi i NOK må være et gyldig ikke-negativt beløp"
        )
        if value_nok < ZERO:
            raise InvalidHrDataError("verdi i NOK kan ikke være negativ")
        next_value = quantize_money(value_nok)

    row.item_name = next_name
    row.serial_number = next_serial
    row.handed_out_on = next_handed
    row.returned_on = next_returned
    row.value_nok = next_value
    row.notes = next_notes
    await db.flush()
    return row


async def delete_equipment(db: AsyncSession, *, company: Company, equipment_id: int) -> None:
    row = await get_equipment(db, company, equipment_id, for_update=True)
    await db.delete(row)
    await db.flush()
