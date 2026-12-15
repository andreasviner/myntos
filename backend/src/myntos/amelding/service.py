"""A-melding orchestration service: preview, A02 XML, submission, A03 polling, A07, Sammenstilling.

Every query filters explicitly on ``company.id`` (docs/company-isolation.md).
Nothing here commits; the API request owns the transaction boundary.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.amelding import builder, reconcile, sammenstilling_pdf, xmlwriter
from myntos.amelding.builder import AmeldingPayload
from myntos.amelding.errors import (
    AmeldingAlreadyClosedError,
    AmeldingNotAvailableError,
    AmeldingNotFiledElsewhereError,
    AmeldingNotFoundError,
    AmeldingNotReadyError,
    AmeldingRemoteError,
    InvalidAmeldingDataError,
)
from myntos.amelding.models import AmeldingReconciliation, AmeldingStatus, AmeldingSubmission
from myntos.amelding.reconcile import ReconciliationResult
from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.core.clock import oslo_today, utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.formatting import filename_orgnr
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.frister import rules as frister_rules
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.errors import EmployeeNotFoundError
from myntos.domain.lonn.models import (
    Employee,
    Employment,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollSettings,
)
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import amelding as ske_amelding
from myntos.integrations.skatteetaten.amelding import A07MonthlyRow
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

logger = logging.getLogger(__name__)
_PERIOD_YM_RE = re.compile(r"^(\d{4})-(\d{2})$")


def is_amelding_available(settings: Settings | None = None) -> bool:
    """Whether Maskinporten and Skatteetaten A-melding API are configured."""
    cfg = settings or get_settings()
    has_mp_key = cfg.maskinporten_key_material is not None or cfg.maskinporten_key_file is not None
    return bool(
        (cfg.maskinporten_client_id or "").strip()
        and has_mp_key
        and ske_amelding.is_configured(cfg)
    )


async def list_submissions(
    db: AsyncSession,
    company: Company,
    *,
    year: int | None = None,
    include_withdrawn: bool = False,
) -> list[AmeldingSubmission]:
    query = (
        select(AmeldingSubmission)
        .where(AmeldingSubmission.company_id == company.id)
        .order_by(
            AmeldingSubmission.year.desc(),
            AmeldingSubmission.month.desc(),
            AmeldingSubmission.id.desc(),
        )
    )
    if year is not None:
        query = query.where(AmeldingSubmission.year == year)
    if not include_withdrawn:
        query = query.where(AmeldingSubmission.status != AmeldingStatus.OPPHEVET.value)
    return list(await db.scalars(query))


async def get_submission(
    db: AsyncSession, company: Company, amelding_id: int
) -> AmeldingSubmission:
    row = await db.scalar(
        select(AmeldingSubmission).where(
            AmeldingSubmission.id == amelding_id,
            AmeldingSubmission.company_id == company.id,
        )
    )
    if row is None:
        raise AmeldingNotFoundError("finner ikke a-meldingen")
    return row


async def preview(db: AsyncSession, *, company: Company, year: int, month: int) -> AmeldingPayload:
    """Build a JSON-safe preview payload (masked fnr only)."""
    return await builder.build_amelding(
        db, company=company, year=year, month=month, include_fnr=False
    )


async def build_preview_xml(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month: int,
    settings: Settings | None = None,
) -> tuple[str, str]:
    """Generate canonical A02 XML for human download (never open to agent keys)."""
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    standing_elsewhere = await db.scalar(
        select(AmeldingSubmission.id)
        .where(
            AmeldingSubmission.company_id == company.id,
            AmeldingSubmission.year == year,
            AmeldingSubmission.month == month,
            AmeldingSubmission.status == AmeldingStatus.ANNET_PROGRAM.value,
        )
        .limit(1)
    )
    if standing_elsewhere is not None:
        raise AmeldingAlreadyClosedError(
            f"A-melding for {year:04d}-{month:02d} er merket som sendt fra et annet program. "
            "Angre merkingen først hvis du vil sende en erstatningsmelding fra Myntos."
        )

    payload = await builder.build_amelding(
        db, company=company, year=year, month=month, include_fnr=True, settings=settings
    )
    if not payload.submittable:
        first_msg = next(f.message for f in payload.findings if f.blocking)
        raise AmeldingNotReadyError(first_msg)
    ref = f"myntos-{orgnr}-{payload.period}-utkast"
    xml = xmlwriter.build_a02_xml(payload, meldings_id=ref)
    filename = f"amelding-{orgnr}-{payload.period}.xml"
    return xml, filename


async def submit(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    year: int,
    month: int,
    user_id: int | None,
    settings: Settings | None = None,
) -> AmeldingSubmission:
    """Build A02 XML, archive it, and submit to Skatteetaten via Maskinporten systembruker."""
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    cfg = settings or get_settings()
    if not is_amelding_available(cfg):
        raise AmeldingNotAvailableError(
            "Skatteetaten A-melding API er ikke konfigurert i denne installasjonen. "
            "Du kan laste ned A02 XML og levere manuelt i Altinn."
        )
    sysuser = await systemuser_service.approved_for_resource(
        db, company, systemregister.AMELDING_RESOURCE
    )
    if sysuser is None:
        raise AmeldingNotAvailableError(
            "Selskapet mangler godkjent Altinn-systembruker med tilgang til «A-melding». "
            "Opprett eller oppdater systembruker under Innstillinger for selskapet → "
            "Altinn-tilkobling."
        )

    standing_elsewhere = await db.scalar(
        select(AmeldingSubmission.id)
        .where(
            AmeldingSubmission.company_id == company.id,
            AmeldingSubmission.year == year,
            AmeldingSubmission.month == month,
            AmeldingSubmission.status == AmeldingStatus.ANNET_PROGRAM.value,
        )
        .limit(1)
    )
    if standing_elsewhere is not None:
        raise AmeldingAlreadyClosedError(
            f"A-melding for {year:04d}-{month:02d} er merket som sendt fra et annet program. "
            "Angre merkingen først hvis du vil sende en erstatningsmelding fra Myntos."
        )

    payload = await builder.build_amelding(
        db, company=company, year=year, month=month, include_fnr=True, settings=cfg
    )
    if not payload.submittable:
        first_msg = next(f.message for f in payload.findings if f.blocking)
        raise AmeldingNotReadyError(first_msg)
    assert payload.virksomhet_orgnr is not None  # noqa: S101

    prior_meldings_id = await db.scalar(
        select(AmeldingSubmission.idempotency_key)
        .where(
            AmeldingSubmission.company_id == company.id,
            AmeldingSubmission.year == year,
            AmeldingSubmission.month == month,
            AmeldingSubmission.status == AmeldingStatus.GODKJENT.value,
        )
        .order_by(AmeldingSubmission.id.desc())
        .limit(1)
    )
    is_replacement = prior_meldings_id is not None
    idempotency_key = str(uuid.uuid4())
    xml_str = xmlwriter.build_a02_xml(
        payload,
        meldings_id=idempotency_key,
        erstatter_meldings_id=prior_meldings_id,
    )

    xml_key = await storage.save(
        content=xml_str.encode("utf-8"),
        filename=f"amelding-{orgnr}-{payload.period}.xml",
        content_type="application/xml",
    )

    now = utc_now()
    row = AmeldingSubmission(
        company_id=company.id,
        year=year,
        month=month,
        period=payload.period,
        status=AmeldingStatus.UTKAST.value,
        idempotency_key=idempotency_key,
        is_replacement=is_replacement,
        opplysningspliktig_orgnr=orgnr,
        virksomhet_orgnr=payload.virksomhet_orgnr,
        total_gross=payload.total_gross,
        total_forskuddstrekk=payload.total_forskuddstrekk,
        total_aga=payload.total_aga,
        total_aga_basis=payload.total_aga_basis,
        employee_count=len(payload.inntektsmottakere),
        betaling_kontonummer=payload.payment_account,
        forskuddstrekk_forfall=payload.expected_forskuddstrekk_due_date,
        aga_forfall=payload.expected_aga_due_date,
        a02_xml_storage_key=xml_key,
        created_at=now,
        created_by_user_id=user_id,
    )
    db.add(row)
    await db.flush()

    try:
        token = await get_token_provider().get_access_token(
            [ske_amelding.SCOPE],
            systemuser_org=orgnr,
            external_ref=sysuser.external_ref,
        )
        receipt = await ske_amelding.submit_amelding(
            token,
            periode=payload.period,
            opplysningspliktig=orgnr,
            xml_payload=xml_str,
            idempotency_key=idempotency_key,
            settings=cfg,
        )
    except MaskinportenError as err:
        row.status = AmeldingStatus.FEILET.value
        row.error_message = "Klarte ikke å hente tilgangstoken fra Maskinporten for a-melding."
        await db.flush()
        logger.exception("Maskinporten token failed for A-melding (company %s)", company.id)
        raise AmeldingRemoteError(row.error_message) from err
    except ske_amelding.SkatteetatenAmeldingError as err:
        row.status = AmeldingStatus.FEILET.value
        row.error_message = err.message[:1000]
        await db.flush()
        logger.exception(
            "Skatteetaten A-melding submit failed for company %s (status=%s code=%s)",
            company.id,
            err.status_code,
            err.code,
        )
        raise AmeldingRemoteError(err.message) from err

    row.forsendelses_id = receipt.forsendelses_id
    row.dialog_id = receipt.dialog_id
    row.status = receipt.status
    row.submitted_at = utc_now()
    row.submitted_by_user_id = user_id
    if receipt.status == AmeldingStatus.GODKJENT.value:
        row.confirmed_at = row.submitted_at
    await db.flush()
    return row


async def poll_a03_feedback(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    amelding_id: int,
    settings: Settings | None = None,
) -> AmeldingSubmission:
    """Fetch A03 processing feedback and payment details (KID, account, due dates)."""
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    cfg = settings or get_settings()
    row = await get_submission(db, company, amelding_id)
    if not row.forsendelses_id:
        raise AmeldingNotReadyError(
            "a-meldingen mangler forsendelsesId og kan ikke oppdateres fra Skatteetaten"
        )
    if not is_amelding_available(cfg):
        raise AmeldingNotAvailableError(
            "Skatteetaten A-melding API er ikke konfigurert i denne installasjonen"
        )
    sysuser = await systemuser_service.approved_for_resource(
        db, company, systemregister.AMELDING_RESOURCE
    )
    if sysuser is None:
        raise AmeldingNotAvailableError(
            "Selskapet mangler godkjent Altinn-systembruker for «A-melding»"
        )

    try:
        token = await get_token_provider().get_access_token(
            [ske_amelding.SCOPE],
            systemuser_org=orgnr,
            external_ref=sysuser.external_ref,
        )
        feedback = await ske_amelding.fetch_a03_feedback(
            token, forsendelses_id=row.forsendelses_id, settings=cfg
        )
    except MaskinportenError as err:
        logger.exception("Maskinporten token failed for A03 poll (company %s)", company.id)
        raise AmeldingRemoteError(
            "Klarte ikke å hente tilgangstoken fra Maskinporten for A03-tilbakemelding."
        ) from err
    except ske_amelding.SkatteetatenAmeldingError as err:
        logger.exception(
            "Skatteetaten A03 poll failed for company %s (status=%s code=%s)",
            company.id,
            err.status_code,
            err.code,
        )
        raise AmeldingRemoteError(err.message) from err

    a03_key = await storage.save(
        content=feedback.raw_bytes,
        filename=f"amelding-a03-{orgnr}-{row.period}.json",
        content_type="application/json",
    )

    row.status = feedback.status
    row.a03_status_code = feedback.status_code
    row.a03_messages = list(feedback.messages)
    row.a03_storage_key = a03_key
    if feedback.payment.kontonummer:
        row.betaling_kontonummer = feedback.payment.kontonummer
    if feedback.payment.forskuddstrekk_kid:
        row.forskuddstrekk_kid = feedback.payment.forskuddstrekk_kid
    if feedback.payment.forskuddstrekk_forfall:
        row.forskuddstrekk_forfall = feedback.payment.forskuddstrekk_forfall
    if feedback.payment.aga_kid:
        row.aga_kid = feedback.payment.aga_kid
    if feedback.payment.aga_forfall:
        row.aga_forfall = feedback.payment.aga_forfall
    if feedback.status == AmeldingStatus.GODKJENT.value:
        row.confirmed_at = utc_now()
    elif feedback.status == AmeldingStatus.AVVIST.value and feedback.messages:
        row.error_message = "; ".join(
            m.get("beskrivelse", "") for m in feedback.messages if m.get("beskrivelse")
        )[:1000]

    await db.flush()
    return row


async def get_submission_xml(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    amelding_id: int,
) -> tuple[bytes, str]:
    """Read archived A02 XML for a submission (restricted to human users, never keys)."""
    row = await get_submission(db, company, amelding_id)
    if not row.a02_xml_storage_key:
        raise AmeldingNotFoundError("finner ikke lagret A02 XML for denne a-meldingen")
    try:
        xml_bytes = await storage.load(row.a02_xml_storage_key)
    except ObjectNotFoundError as err:
        logger.exception("Archived A02 XML missing from storage for amelding %s", row.id)
        raise AmeldingNotFoundError("finner ikke lagret A02 XML i dokumentlageret") from err
    slug = filename_orgnr(company.orgnr, company_id=company.id)
    return xml_bytes, f"amelding-{slug}-{row.period}-id{row.id}.xml"


# --- A07 Reconciliation -----------------------------------------------------------------


async def get_reconciliation(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month_from: int = 1,
    month_to: int = 12,
) -> tuple[ReconciliationResult, AmeldingReconciliation | None]:
    """Compare latest A07 snapshot (or accepted A-melding submissions) against LONN ledger."""
    ledger = await reconcile.ledger_payroll_totals(
        db, company=company, year=year, month_from=month_from, month_to=month_to
    )
    latest_a07 = await db.scalar(
        select(AmeldingReconciliation)
        .where(
            AmeldingReconciliation.company_id == company.id,
            AmeldingReconciliation.year == year,
            AmeldingReconciliation.month_from == month_from,
            AmeldingReconciliation.month_to == month_to,
        )
        .order_by(AmeldingReconciliation.created_at.desc(), AmeldingReconciliation.id.desc())
        .limit(1)
    )
    if latest_a07 is not None:
        result = reconcile.compare_figures(
            year=year,
            month_from=month_from,
            month_to=month_to,
            source="a07",
            a07_reference=latest_a07.a07_reference,
            reported_gross=latest_a07.a07_gross,
            reported_forskuddstrekk=latest_a07.a07_forskuddstrekk,
            reported_aga=latest_a07.a07_aga,
            reported_aga_basis=latest_a07.a07_aga_basis,
            ledger=ledger,
        )
        return result, latest_a07

    # Fallback when no A07 has been fetched yet: sum latest accepted or filed-elsewhere
    # submission per month.
    subs = list(
        await db.scalars(
            select(AmeldingSubmission)
            .where(
                AmeldingSubmission.company_id == company.id,
                AmeldingSubmission.year == year,
                AmeldingSubmission.month >= month_from,
                AmeldingSubmission.month <= month_to,
                AmeldingSubmission.status.in_(
                    (AmeldingStatus.GODKJENT.value, AmeldingStatus.ANNET_PROGRAM.value)
                ),
            )
            .order_by(AmeldingSubmission.month.asc(), AmeldingSubmission.id.desc())
        )
    )
    latest_by_month: dict[int, AmeldingSubmission] = {}
    for sub in subs:
        if sub.month not in latest_by_month:
            latest_by_month[sub.month] = sub

    rep_gross = sum((s.total_gross for s in latest_by_month.values()), ZERO)
    rep_tax = sum((s.total_forskuddstrekk for s in latest_by_month.values()), ZERO)
    rep_aga = sum((s.total_aga for s in latest_by_month.values()), ZERO)
    rep_aga_basis = sum((s.total_aga_basis for s in latest_by_month.values()), ZERO)

    result = reconcile.compare_figures(
        year=year,
        month_from=month_from,
        month_to=month_to,
        source="innsendte_ameldinger",
        a07_reference=None,
        reported_gross=rep_gross,
        reported_forskuddstrekk=rep_tax,
        reported_aga=rep_aga,
        reported_aga_basis=rep_aga_basis,
        ledger=ledger,
    )
    return result, None


async def fetch_and_reconcile_a07(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month_from: int = 1,
    month_to: int = 12,
    user_id: int | None,
    settings: Settings | None = None,
    today: date | None = None,
) -> tuple[ReconciliationResult, AmeldingReconciliation, list[AmeldingSubmission]]:
    """Fetch official A07 avstemmingsrapport from Skatteetaten and reconcile against LONN ledger.

    Also records any unclosed past calendar months confirmed by Skatteetaten in
    A07's ``innsendinger`` list as ``annet_program`` (source ``"a07"``) so
    migrated companies immediately see those months as delivered and clear false
    overdue A-melding deadlines without re-submitting from Myntos.
    """
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    cfg = settings or get_settings()
    # Validate period range first.
    ledger = await reconcile.ledger_payroll_totals(
        db, company=company, year=year, month_from=month_from, month_to=month_to
    )
    if not is_amelding_available(cfg):
        raise AmeldingNotAvailableError(
            "Skatteetaten A-melding API er ikke konfigurert i denne installasjonen"
        )
    sysuser = await systemuser_service.approved_for_resource(
        db, company, systemregister.AMELDING_AVSTEMMING_RESOURCE
    )
    if sysuser is None:
        raise AmeldingNotAvailableError(
            "Selskapet mangler godkjent Altinn-systembruker med tilgang til "
            "«A-melding avstemmingsinformasjon (A07)»."
        )

    try:
        token = await get_token_provider().get_access_token(
            [ske_amelding.SCOPE],
            systemuser_org=orgnr,
            external_ref=sysuser.external_ref,
        )
        report = await ske_amelding.fetch_a07_reconciliation(
            token,
            opplysningspliktig=orgnr,
            year=year,
            month_from=month_from,
            month_to=month_to,
            settings=cfg,
        )
    except MaskinportenError as err:
        logger.exception("Maskinporten token failed for A07 fetch (company %s)", company.id)
        raise AmeldingRemoteError(
            "Klarte ikke å hente tilgangstoken fra Maskinporten for A07-avstemming."
        ) from err
    except ske_amelding.SkatteetatenAmeldingError as err:
        logger.exception(
            "Skatteetaten A07 fetch failed for company %s (status=%s code=%s)",
            company.id,
            err.status_code,
            err.code,
        )
        raise AmeldingRemoteError(err.message) from err

    result = reconcile.compare_figures(
        year=year,
        month_from=month_from,
        month_to=month_to,
        source="a07",
        a07_reference=report.reference,
        reported_gross=report.sum_gross,
        reported_forskuddstrekk=report.sum_forskuddstrekk,
        reported_aga=report.sum_aga,
        reported_aga_basis=report.sum_aga_basis,
        ledger=ledger,
    )
    rec = AmeldingReconciliation(
        company_id=company.id,
        year=year,
        month_from=month_from,
        month_to=month_to,
        a07_reference=report.reference,
        a07_gross=result.reported_gross,
        a07_forskuddstrekk=result.reported_forskuddstrekk,
        a07_aga=result.reported_aga,
        a07_aga_basis=result.reported_aga_basis,
        ledger_5000=result.ledger_5000,
        ledger_2600=result.ledger_2600,
        ledger_2770=result.ledger_2770,
        diff_gross=result.diff_gross,
        diff_forskuddstrekk=result.diff_forskuddstrekk,
        diff_aga=result.diff_aga,
        is_balanced=result.is_balanced,
        details=report.raw,
        created_at=utc_now(),
        created_by_user_id=user_id,
    )
    db.add(rec)
    await db.flush()
    synced = await sync_elsewhere_from_a07_months(
        db,
        company=company,
        months=report.months,
        a07_reference=report.reference,
        user_id=user_id,
        today=today,
    )
    return result, rec, synced


# --- Filed elsewhere («Sendt fra et annet program») & A07 month sync --------------------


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
        if not isinstance(item, dict):
            continue
        ym = parse_period_ym(item.get("periode"))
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

    eff_today = today or oslo_today()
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

    row = AmeldingSubmission(
        company_id=company.id,
        year=year,
        month=month,
        period=period,
        status=AmeldingStatus.ANNET_PROGRAM.value,
        idempotency_key=str(uuid.uuid4()),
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
) -> AmeldingSubmission:
    """Take back an ``annet_program`` statement (status -> ``opphevet``)."""
    row = await get_submission(db, company, amelding_id)
    if row.status != AmeldingStatus.ANNET_PROGRAM.value:
        raise AmeldingNotFiledElsewhereError(
            "bare en a-melding som er merket som sendt fra et annet program, kan angres"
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
    eff_today = today or oslo_today()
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
        row = AmeldingSubmission(
            company_id=company.id,
            year=yr,
            month=mo,
            period=f"{yr:04d}-{mo:02d}",
            status=AmeldingStatus.ANNET_PROGRAM.value,
            idempotency_key=str(uuid.uuid4()),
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


# --- Annual Sammenstillingsoppgave (skatteforvaltningsloven § 7-12) ---------------------


@dataclass(frozen=True)
class SammenstillingEmployeeSummary:
    employee_id: int
    employee_name: str
    employee_number: str | None
    fnr_masked: str
    total_gross: Decimal
    total_holiday_pay_payout: Decimal
    total_vacation_deduction: Decimal
    total_forskuddstrekk: Decimal
    total_feriepenger_basis: Decimal
    total_feriepenger_accrued: Decimal
    total_otp: Decimal
    months_paid: int


async def list_sammenstilling(
    db: AsyncSession, *, company: Company, year: int
) -> list[SammenstillingEmployeeSummary]:
    """List every employee with posted payroll in ``year`` and their annual summary."""
    if not 2020 <= year <= 2100:
        raise InvalidAmeldingDataError(f"ugyldig år for sammenstillingsoppgave: {year}")

    runs = list(
        await db.scalars(
            select(PayrollRun)
            .options(selectinload(PayrollRun.lines).selectinload(PayrollRunLine.employee))
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
            )
            .order_by(PayrollRun.month, PayrollRun.id)
        )
    )
    grouped: dict[int, list[tuple[PayrollRun, PayrollRunLine]]] = {}
    for run in runs:
        for ln in run.lines:
            grouped.setdefault(ln.employee_id, []).append((run, ln))

    fp_adjustments = await lonn_service.standing_feriepenger_adjustments_by_employee(
        db, company, year=year
    )
    summaries: list[SammenstillingEmployeeSummary] = []
    for emp_id, items in grouped.items():
        emp = items[0][1].employee
        months = {run.period for run, _ in items}
        adj_fp, _ = fp_adjustments.get(emp_id, (ZERO, ZERO))
        summaries.append(
            SammenstillingEmployeeSummary(
                employee_id=emp_id,
                employee_name=emp.full_name if emp else items[0][1].employee_name,
                employee_number=emp.employee_number if emp else None,
                fnr_masked=emp.fnr_masked if emp else "****** *****",
                total_gross=sum((ln.gross_salary for _, ln in items), ZERO),
                total_holiday_pay_payout=sum((ln.holiday_pay_payout for _, ln in items), ZERO),
                total_vacation_deduction=sum((ln.vacation_deduction for _, ln in items), ZERO),
                total_forskuddstrekk=sum((ln.forskuddstrekk for _, ln in items), ZERO),
                total_feriepenger_basis=sum((ln.feriepenger_basis for _, ln in items), ZERO),
                total_feriepenger_accrued=max(
                    ZERO, sum((ln.feriepenger_accrued for _, ln in items), ZERO) + adj_fp
                ),
                total_otp=sum((ln.otp_amount for _, ln in items), ZERO),
                months_paid=len(months),
            )
        )
    summaries.sort(key=lambda s: (s.employee_name, s.employee_id))
    return summaries


async def render_sammenstilling_for_employee(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    employee_id: int,
    today: date | None = None,
) -> tuple[bytes, str]:
    """Render annual Sammenstillingsoppgave PDF for one employee (no fnr printed)."""
    if not 2020 <= year <= 2100:
        raise InvalidAmeldingDataError(f"ugyldig år for sammenstillingsoppgave: {year}")

    emp = await db.scalar(
        select(Employee)
        .options(selectinload(Employee.employments))
        .where(Employee.id == employee_id, Employee.company_id == company.id)
    )
    if emp is None:
        raise EmployeeNotFoundError("finner ikke den ansatte")

    rows = (
        await db.execute(
            select(PayrollRun, PayrollRunLine)
            .join(PayrollRunLine, PayrollRunLine.payroll_run_id == PayrollRun.id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRunLine.employee_id == emp.id,
            )
            .order_by(PayrollRun.month, PayrollRun.id)
        )
    ).all()

    by_period: dict[str, list[PayrollRunLine]] = {}
    all_lines: list[PayrollRunLine] = []
    for run, ln in rows:
        by_period.setdefault(run.period, []).append(ln)
        all_lines.append(ln)

    month_rows = tuple(
        sammenstilling_pdf.SammenstillingMonthRow(
            period=period,
            gross_salary=sum((ln.gross_salary for ln in period_lines), ZERO),
            holiday_pay_payout=sum((ln.holiday_pay_payout for ln in period_lines), ZERO),
            forskuddstrekk=sum((ln.forskuddstrekk for ln in period_lines), ZERO),
            feriepenger_basis=sum((ln.feriepenger_basis for ln in period_lines), ZERO),
        )
        for period, period_lines in sorted(by_period.items())
    )

    year_start = date(year, 1, 1)
    year_end = date(year, 12, 31)
    employments = tuple(
        sammenstilling_pdf.SammenstillingEmploymentRow(
            arbeidsforhold_id=e.arbeidsforhold_id,
            start_date=e.start_date,
            end_date=e.end_date,
            fte_percent=e.fte_percent,
            occupation_code=e.occupation_code,
        )
        for e in emp.employments
        if e.start_date <= year_end and (e.end_date is None or e.end_date >= year_start)
    )

    fp_adjustments = await lonn_service.standing_feriepenger_adjustments_by_employee(
        db, company, year=year
    )
    adj_fp, _ = fp_adjustments.get(emp.id, (ZERO, ZERO))
    addr_parts = [p.strip() for p in (company.address_line, company.postal_code, company.city) if p]
    pdf_bytes = sammenstilling_pdf.render_sammenstilling_pdf(
        sammenstilling_pdf.SammenstillingData(
            year=year,
            generated_on=today or utc_now().date(),
            company_name=company.name,
            company_orgnr=company.orgnr,
            company_address=", ".join(addr_parts) if addr_parts else None,
            employee_name=emp.full_name,
            employee_number=emp.employee_number,
            total_gross=sum((ln.gross_salary for ln in all_lines), ZERO),
            total_holiday_pay_payout=sum((ln.holiday_pay_payout for ln in all_lines), ZERO),
            total_vacation_deduction=sum((ln.vacation_deduction for ln in all_lines), ZERO),
            total_forskuddstrekk=sum((ln.forskuddstrekk for ln in all_lines), ZERO),
            total_feriepenger_basis=sum((ln.feriepenger_basis for ln in all_lines), ZERO),
            total_feriepenger_accrued=max(
                ZERO, sum((ln.feriepenger_accrued for ln in all_lines), ZERO) + adj_fp
            ),
            total_otp=sum((ln.otp_amount for ln in all_lines), ZERO),
            employments=employments,
            months=month_rows,
        )
    )
    return pdf_bytes, f"sammenstillingsoppgave-{year}-{emp.id}.pdf"
