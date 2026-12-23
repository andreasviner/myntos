"""Filed-elsewhere («Sendt fra et annet program») statements and A07 month syncing."""

from __future__ import annotations

import re
import sys
import uuid
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.amelding import reconcile, xmlwriter
from myntos.amelding.errors import (
    AmeldingAlreadyClosedError,
    AmeldingNotFiledElsewhereError,
    AmeldingNotFoundError,
    InvalidAmeldingDataError,
)
from myntos.amelding.models import AmeldingStatus, AmeldingSubmission
from myntos.core.clock import oslo_today, utc_now
from myntos.domain.frister import rules as frister_rules
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn.models import (
    Employment,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollSettings,
)
from myntos.integrations.skatteetaten.amelding import A07MonthlyRow

_PERIOD_YM_RE = re.compile(r"^(\d{4})-(\d{2})$")
_MAX_EXTERNAL_MELDINGS_ID_LEN = 128


def _validate_external_meldings_id(
    raw: str | None, *, field_name: str = "meldingsId"
) -> str | None:
    """Validate an optional external A-melding ``meldingsId`` for ``erstatterMeldingsId``."""
    if raw is None or not raw.strip():
        return None
    cleaned = xmlwriter._validate_identifikator(raw, field_name)
    if len(cleaned) > _MAX_EXTERNAL_MELDINGS_ID_LEN:
        raise InvalidAmeldingDataError(
            f"ugyldig {field_name} for a-melding: kan være høyst "
            f"{_MAX_EXTERNAL_MELDINGS_ID_LEN} tegn"
        )
    return cleaned


def _today_oslo() -> date:
    """Resolve ``oslo_today`` via ``myntos.amelding.service`` for test monkeypatches."""
    svc = sys.modules.get("myntos.amelding.service")
    fn = getattr(svc, "oslo_today", oslo_today)
    res: date = fn()
    return res


def parse_period_ym(value: object) -> tuple[int, int] | None:
    """Parse ``"YYYY-MM"`` into ``(year, month)``, or ``None`` if invalid."""
    if not isinstance(value, str):
        return None
    match = _PERIOD_YM_RE.match(value.strip())
    if match is None:
        return None
    yr = int(match.group(1))
    mo = int(match.group(2))
    if not (2020 <= yr <= 2100 and 1 <= mo <= 12):
        return None
    return yr, mo


def extract_confirmed_months(details: dict[str, Any] | None) -> list[str]:
    """Return sorted unique ``"YYYY-MM"`` periods confirmed in an A07 ``details`` JSON blob."""
    if not isinstance(details, dict):
        return []
    raw_months = details.get("maaneder")
    if not isinstance(raw_months, list):
        return []
    found: set[str] = set()
    for item in raw_months:
        if isinstance(item, dict):
            ym = parse_period_ym(item.get("periode"))
        elif isinstance(item, str):
            ym = parse_period_ym(item)
        else:
            continue
        if ym is not None:
            found.add(f"{ym[0]:04d}-{ym[1]:02d}")
    return sorted(found)


async def _employee_count_for_month(
    db: AsyncSession, company: Company, year: int, month: int
) -> int:
    """Distinct employees paid in posted LONN runs for ``(year, month)``, or active employments."""
    paid_count = int(
        await db.scalar(
            select(func.count(func.distinct(PayrollRunLine.employee_id)))
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.month == month,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
            )
        )
        or 0
    )
    if paid_count > 0:
        return paid_count
    month_start = date(year, month, 1)
    next_month_start = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return int(
        await db.scalar(
            select(func.count(func.distinct(Employment.employee_id))).where(
                Employment.company_id == company.id,
                Employment.start_date < next_month_start,
                (Employment.end_date.is_(None) | (Employment.end_date >= month_start)),
            )
        )
        or 0
    )


async def record_filed_elsewhere(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month: int,
    filed_on: date,
    total_gross: Decimal | None = None,
    total_forskuddstrekk: Decimal | None = None,
    total_aga: Decimal | None = None,
    external_meldings_id: str | None = None,
    source: str = "manuell",
    note: str | None = None,
    user_id: int | None,
    today: date | None = None,
) -> AmeldingSubmission:
    """Record that a monthly A-melding was submitted from another program or Altinn.

    Mirrors MVA's ``annet_program`` statement: prevents accidental re-submission
    from Myntos, clears the month's overdue deadline on ``/frister/``, and can
    be withdrawn cleanly via :func:`withdraw_filed_elsewhere`.
    """
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    if not 2020 <= year <= 2100:
        raise InvalidAmeldingDataError(f"ugyldig år for a-melding: {year}")
    if not 1 <= month <= 12:
        raise InvalidAmeldingDataError(f"ugyldig måned for a-melding: {month}")
    if source not in {"manuell", "a07"}:
        raise InvalidAmeldingDataError(f"ugyldig kilde for ekstern a-melding: {source}")

    eff_today = today or _today_oslo()
    if (year, month) > (eff_today.year, eff_today.month):
        raise InvalidAmeldingDataError(
            "kan ikke merke en fremtidig måned som sendt fra et annet program"
        )
    if filed_on > eff_today:
        raise InvalidAmeldingDataError("innsendingsdato kan ikke være i fremtiden")

    for amount in (total_gross, total_forskuddstrekk, total_aga):
        if amount is not None and amount < ZERO:
            raise InvalidAmeldingDataError("beløp på a-melding kan ikke være negative")

    period = f"{year:04d}-{month:02d}"
    existing_statuses = set(
        await db.scalars(
            select(AmeldingSubmission.status).where(
                AmeldingSubmission.company_id == company.id,
                AmeldingSubmission.year == year,
                AmeldingSubmission.month == month,
                AmeldingSubmission.status.in_(
                    (AmeldingStatus.GODKJENT.value, AmeldingStatus.ANNET_PROGRAM.value)
                ),
            )
        )
    )
    if AmeldingStatus.GODKJENT.value in existing_statuses:
        raise AmeldingAlreadyClosedError(
            f"A-melding for {period} er allerede sendt og godkjent fra Myntos, og kan ikke "
            "merkes som sendt fra et annet program."
        )
    if AmeldingStatus.ANNET_PROGRAM.value in existing_statuses:
        raise AmeldingAlreadyClosedError(
            f"A-melding for {period} er allerede merket som sendt fra et annet program."
        )

    if total_gross is None or total_forskuddstrekk is None or total_aga is None:
        ledger = await reconcile.ledger_payroll_totals(
            db, company=company, year=year, month_from=month, month_to=month
        )
        eff_gross = (
            total_gross.quantize(Decimal("0.01"))
            if total_gross is not None
            else ledger.account_5000_gross
        )
        eff_tax = (
            total_forskuddstrekk.quantize(Decimal("0.01"))
            if total_forskuddstrekk is not None
            else ledger.account_2600_forskuddstrekk
        )
        eff_aga = (
            total_aga.quantize(Decimal("0.01"))
            if total_aga is not None
            else ledger.account_2770_aga
        )
    else:
        eff_gross = total_gross.quantize(Decimal("0.01"))
        eff_tax = total_forskuddstrekk.quantize(Decimal("0.01"))
        eff_aga = total_aga.quantize(Decimal("0.01"))

    payroll_settings = await db.scalar(
        select(PayrollSettings).where(PayrollSettings.company_id == company.id)
    )
    virksomhet_orgnr = (
        payroll_settings.underenhet_orgnr
        if payroll_settings is not None and payroll_settings.underenhet_orgnr
        else orgnr
    )
    emp_count = await _employee_count_for_month(db, company, year, month)
    clean_note = note.strip()[:500] if note and note.strip() else None
    clean_ext_id = _validate_external_meldings_id(
        external_meldings_id, field_name="external_meldings_id"
    )

    row = AmeldingSubmission(
        company_id=company.id,
        year=year,
        month=month,
        period=period,
        status=AmeldingStatus.ANNET_PROGRAM.value,
        idempotency_key=str(uuid.uuid4()),
        forsendelses_id=clean_ext_id,
        is_replacement=False,
        opplysningspliktig_orgnr=orgnr,
        virksomhet_orgnr=virksomhet_orgnr,
        total_gross=eff_gross,
        total_forskuddstrekk=eff_tax,
        total_aga=eff_aga,
        total_aga_basis=ZERO,
        employee_count=emp_count,
        filed_elsewhere_on=filed_on,
        filed_elsewhere_source=source,
        filed_elsewhere_note=clean_note,
        created_at=utc_now(),
        created_by_user_id=user_id,
    )
    db.add(row)
    await db.flush()
    return row


async def withdraw_filed_elsewhere(
    db: AsyncSession,
    *,
    company: Company,
    amelding_id: int,
    user_id: int | None,
    replacement_meldings_id: str | None = None,
    confirm_not_filed_at_skatteetaten: bool = False,
) -> AmeldingSubmission:
    """Take back an ``annet_program`` statement (status -> ``opphevet``).

    Skatteetaten adds multiple original A-meldinger for the same month together
    unless the replacement carries ``erstatterMeldingsId``. Therefore, taking
    back an ``annet_program`` mark requires either:
    - an external ``meldingsId`` already stored on the row (from A07 or
      ``external_meldings_id``) or supplied via ``replacement_meldings_id``, OR
    - an explicit ``confirm_not_filed_at_skatteetaten=True`` confirming that
      the mark was entered by mistake and no A-melding was actually filed at
      Skatteetaten for that month.
    """
    row = await db.scalar(
        select(AmeldingSubmission)
        .where(
            AmeldingSubmission.id == amelding_id,
            AmeldingSubmission.company_id == company.id,
        )
        .with_for_update()
    )
    if row is None:
        raise AmeldingNotFoundError("finner ikke a-meldingen")
    if row.status != AmeldingStatus.ANNET_PROGRAM.value:
        raise AmeldingNotFiledElsewhereError(
            "bare en a-melding som er merket som sendt fra et annet program, kan angres"
        )

    clean_rep_id = _validate_external_meldings_id(
        replacement_meldings_id, field_name="replacement_meldings_id"
    )
    if clean_rep_id is not None and confirm_not_filed_at_skatteetaten:
        raise InvalidAmeldingDataError(
            "kan ikke kombinere replacement_meldings_id med "
            "confirm_not_filed_at_skatteetaten=true. Oppgi enten meldingsId fra det andre "
            "programmet for erstatningsmelding, eller bekreft at måneden aldri ble sendt til "
            "Skatteetaten."
        )
    if clean_rep_id is not None:
        row.forsendelses_id = clean_rep_id
    elif confirm_not_filed_at_skatteetaten and row.filed_elsewhere_source != "a07":
        row.forsendelses_id = None

    if not row.forsendelses_id and not confirm_not_filed_at_skatteetaten:
        raise InvalidAmeldingDataError(
            "kan ikke angre «Sendt fra et annet program» uten å oppgi det andre programmets "
            "meldingsId (replacement_meldings_id), fordi en ny a-melding fra Myntos uten "
            "erstatterMeldingsId vil gjøre at Skatteetaten teller begge a-meldingene dobbelt. "
            "Oppgi meldingsId fra det andre programmet (eller fra A07 i Altinn), eller bekreft "
            "med confirm_not_filed_at_skatteetaten=true hvis måneden ble merket ved en feil og "
            "aldri ble sendt til Skatteetaten."
        )

    row.status = AmeldingStatus.OPPHEVET.value
    row.withdrawn_at = utc_now()
    row.withdrawn_by_user_id = user_id
    await db.flush()
    return row


async def sync_elsewhere_from_a07_months(
    db: AsyncSession,
    *,
    company: Company,
    months: Sequence[A07MonthlyRow],
    a07_reference: str | None,
    user_id: int | None,
    today: date | None = None,
) -> list[AmeldingSubmission]:
    """Idempotently record A07-confirmed calendar months as ``annet_program`` (source ``a07``).

    Skips months already accepted in Myntos, already marked ``annet_program``,
    explicitly withdrawn (``opphevet``), or in the future.
    """
    if not months:
        return []
    eff_today = today or _today_oslo()
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")

    candidates: list[tuple[int, int, A07MonthlyRow]] = []
    seen_ym: set[tuple[int, int]] = set()
    for item in months:
        ym = parse_period_ym(item.period)
        if ym is None or ym in seen_ym or ym > (eff_today.year, eff_today.month):
            continue
        seen_ym.add(ym)
        candidates.append((ym[0], ym[1], item))
    if not candidates:
        return []

    existing_rows = (
        await db.execute(
            select(AmeldingSubmission.year, AmeldingSubmission.month).where(
                AmeldingSubmission.company_id == company.id,
                AmeldingSubmission.status.in_(
                    (
                        AmeldingStatus.GODKJENT.value,
                        AmeldingStatus.ANNET_PROGRAM.value,
                        AmeldingStatus.OPPHEVET.value,
                    )
                ),
            )
        )
    ).all()
    skip_ym = {(int(yr), int(mo)) for yr, mo in existing_rows}

    payroll_settings = await db.scalar(
        select(PayrollSettings).where(PayrollSettings.company_id == company.id)
    )
    virksomhet_orgnr = (
        payroll_settings.underenhet_orgnr
        if payroll_settings is not None and payroll_settings.underenhet_orgnr
        else orgnr
    )
    note = (
        f"Bekreftet via A07 fra Skatteetaten (ref. {a07_reference})"
        if a07_reference
        else "Bekreftet via A07 fra Skatteetaten"
    )[:500]

    created: list[AmeldingSubmission] = []
    now = utc_now()
    for yr, mo, item in candidates:
        if (yr, mo) in skip_ym:
            continue
        ledger = await reconcile.ledger_payroll_totals(
            db, company=company, year=yr, month_from=mo, month_to=mo
        )
        statutory_due, _, _ = frister_rules.a_melding_deadline_with_shift(yr, mo)
        filed_on = min(statutory_due, eff_today)
        emp_count = await _employee_count_for_month(db, company, yr, mo)
        ext_meldings_id: str | None = None
        if item.meldings_id:
            try:
                ext_meldings_id = _validate_external_meldings_id(item.meldings_id)
            except InvalidAmeldingDataError:
                ext_meldings_id = None
        row = AmeldingSubmission(
            company_id=company.id,
            year=yr,
            month=mo,
            period=f"{yr:04d}-{mo:02d}",
            status=AmeldingStatus.ANNET_PROGRAM.value,
            idempotency_key=str(uuid.uuid4()),
            forsendelses_id=ext_meldings_id,
            is_replacement=False,
            opplysningspliktig_orgnr=orgnr,
            virksomhet_orgnr=virksomhet_orgnr,
            total_gross=item.gross if item.gross > ZERO else ledger.account_5000_gross,
            total_forskuddstrekk=item.forskuddstrekk,
            total_aga=item.aga,
            total_aga_basis=item.aga_basis,
            employee_count=emp_count,
            filed_elsewhere_on=filed_on,
            filed_elsewhere_source="a07",
            filed_elsewhere_note=note,
            created_at=now,
            created_by_user_id=user_id,
        )
        db.add(row)
        created.append(row)

    if created:
        await db.flush()
    return created
