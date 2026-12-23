"""Altinn A07 Payroll Bootstrap domain service.

Imports employees, employments (``arbeidsforhold``), payroll settings
(``underenhet_orgnr`` and ``aga_zone``), and an optional read-only A07
reconciliation snapshot from either:

1. Direct live fetch from Skatteetaten's Avstemmingsrapport A-melding API
   (``utenInntektsmottakere=False``) using the company's approved Altinn 3
   systembruker covering ``ske-avstemmingsinformasjon-amelding``.
2. An uploaded A07 Avstemmingsinformasjon file (JSON or XML downloaded from
   Altinn), allowing companies without a systembruker to onboard cleanly.

Accounting invariant:
- A07 reports aggregate multi-month figures per employee without monthly
  payslip splits, bank payout rows (1920), or holiday pay accruals (2940).
  Importing an A07 therefore NEVER creates a ``PayrollRun``, NEVER generates a
  monthly payslip, and NEVER posts a ``LONN`` ledger voucher. Historical
  accounting balances belong in SAF-T (``/tidligere-program/``) or opening
  balances (``/inngaende-balanse/``).

Strict invariants:
- Every DB query filters explicitly on ``company.id`` (docs/company-isolation.md).
- If the A07 report's ``opplysningspliktig_orgnr`` differs from ``company.orgnr``,
  the import is refused with :class:`InvalidAmeldingDataError` (HTTP 422).
- Plaintext employee ``fnr`` is NEVER logged, NEVER stored in ``details``, and
  NEVER returned in any preview or result dataclass (only ``fnr_masked``).
- All monetary calculations use :class:`decimal.Decimal` end-to-end.
- Nothing commits here; the FastAPI request owns the transaction boundary.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.amelding import reconcile
from myntos.amelding import service as amelding_service
from myntos.amelding.errors import (
    AmeldingNotAvailableError,
    AmeldingRemoteError,
    InvalidAmeldingDataError,
)
from myntos.amelding.models import AmeldingReconciliation
from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.bilag import text as bilag_text
from myntos.domain.ledger.chart import SALARY_EXPENSE_ACCOUNT
from myntos.domain.ledger.errors import InvalidOrgnrError
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.orgnr import require_company_orgnr, validate_orgnr
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import aga, feriepenger, pii
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.domain.lonn.models import (
    Employee,
    Employment,
    EmploymentType,
    PayrollSettings,
)
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import amelding as ske_amelding
from myntos.integrations.skatteetaten.amelding import (
    A07DetailedReport,
)

logger = logging.getLogger(__name__)

_OCCUPATION_RE = re.compile(r"^[0-9]{7}$")
_VALID_EMPLOYMENT_TYPES: frozenset[str] = frozenset(e.value for e in EmploymentType)
_DEFAULT_OCCUPATION_CODE = "1120105"


@dataclass(frozen=True)
class A07ImportEmploymentPreview:
    """One employment relationship detected in an A07 report."""

    arbeidsforhold_id: str
    employment_type: str
    start_date: date
    end_date: date | None
    occupation_code: str
    fte_percent: Decimal
    hours_per_week: Decimal
    action: str  # "opprettes" | "eksisterer"


@dataclass(frozen=True)
class A07ImportRecipientPreview:
    """One employee detected in A07. Carries masked ``fnr_masked`` ONLY."""

    fnr_masked: str
    full_name: str
    action: str  # "opprettes" | "eksisterer" | "ugyldig_fnr"
    employee_id: int | None
    employments: tuple[A07ImportEmploymentPreview, ...]
    new_employments_count: int
    gross_total: Decimal
    feriepenger_basis: Decimal
    forskuddstrekk: Decimal
    otp_amount: Decimal


@dataclass(frozen=True)
class A07ImportResult:
    """Structured preview or completed result of an Altinn A07 bootstrap import."""

    company_id: int
    source: str  # "skatteetaten_a07" | "fil"
    dry_run: bool
    a07_reference: str | None
    opplysningspliktig_orgnr: str | None
    virksomhet_orgnr: str | None
    aga_zone: str | None
    year: int | None
    month_from: int | None
    month_to: int | None
    will_update_settings: bool
    settings_updated: bool
    employees_created: int
    employees_existing: int
    employments_created: int
    employments_existing: int
    invalid_recipients_skipped: int
    sum_gross: Decimal
    sum_forskuddstrekk: Decimal
    sum_aga: Decimal
    sum_aga_basis: Decimal
    existing_salary_in_ledger: Decimal
    ledger_already_has_salary: bool
    ytd_payroll_imported: bool
    payroll_run_id: int | None
    voucher_number: str | None
    reconciliation_id: int | None
    warnings: tuple[str, ...]
    recipients: tuple[A07ImportRecipientPreview, ...]


def _validate_period_args(year: int | None, month_from: int | None, month_to: int | None) -> None:
    if year is not None and not 2020 <= year <= 2100:
        raise InvalidAmeldingDataError(f"ugyldig år for A07-import: {year}")
    if month_from is not None and not 1 <= month_from <= 12:
        raise InvalidAmeldingDataError(f"ugyldig fra-måned for A07-import: {month_from}")
    if month_to is not None and not 1 <= month_to <= 12:
        raise InvalidAmeldingDataError(f"ugyldig til-måned for A07-import: {month_to}")
    if month_from is not None and month_to is not None and month_from > month_to:
        raise InvalidAmeldingDataError(
            f"fra-måned ({month_from}) kan ikke være etter til-måned ({month_to})"
        )


def _refuse_synthetic_ytd_payroll(import_ytd_payroll: bool) -> None:
    """Refuse ``import_ytd_payroll=True`` rather than creating a fake monthly payroll run.

    Posting cumulative multi-month A07 totals onto a single ``PayrollRun`` (such
    as December) leaks full-year figures into monthly A-meldinger, employee
    payslips, NAV 3-month income averages, and unpaid liability accounts.
    """
    if import_ytd_payroll:
        raise InvalidAmeldingDataError(
            "A07-import bokfører ikke lenger samlet historisk lønnskjøring eller lønnsslipp, "
            "fordi A07 mangler fordeling per måned og bankutbetaling. Importer ansatte, "
            "arbeidsforhold og lønnsinnstillinger uten å bokføre lønn her, og bruk Tidligere "
            "program (SAF-T) eller Inngående balanse for historiske regnskapstall."
        )


async def _existing_salary_in_ledger(db: AsyncSession, company: Company, year: int) -> Decimal:
    """Net posted debit on salary accounts (5000/5300/5330) across all journals for ``year``."""
    row = (
        await db.execute(
            select(
                func.coalesce(func.sum(TransactionLine.debit), ZERO),
                func.coalesce(func.sum(TransactionLine.credit), ZERO),
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id == company.id,
                Transaction.financial_year == year,
                Transaction.posted_at.is_not(None),
                Account.account_number.in_((SALARY_EXPENSE_ACCOUNT, "5300", "5330")),
            )
        )
    ).one()
    net = Decimal(str(row[0])) - Decimal(str(row[1]))
    return net.quantize(Decimal("0.01"))


async def _save_reconciliation_snapshot(
    db: AsyncSession,
    *,
    company: Company,
    report: A07DetailedReport,
    year: int,
    month_from: int,
    month_to: int,
    user_id: int | None,
) -> AmeldingReconciliation:
    """Persist a read-only A07 reconciliation snapshot against ``LONN`` ledger totals."""
    gross = quantize_money(report.sum_gross)
    tax = quantize_money(report.sum_forskuddstrekk)
    aga_amt = quantize_money(report.sum_aga)
    aga_basis = quantize_money(report.sum_aga_basis)

    ledger_totals = await reconcile.ledger_payroll_totals(
        db, company=company, year=year, month_from=month_from, month_to=month_to
    )
    rec_result = reconcile.compare_figures(
        year=year,
        month_from=month_from,
        month_to=month_to,
        source="a07",
        a07_reference=report.reference,
        reported_gross=gross,
        reported_forskuddstrekk=tax,
        reported_aga=aga_amt,
        reported_aga_basis=aga_basis,
        ledger=ledger_totals,
    )
    rec_row = AmeldingReconciliation(
        company_id=company.id,
        year=year,
        month_from=month_from,
        month_to=month_to,
        a07_reference=report.reference[:128] if report.reference else None,
        a07_gross=rec_result.reported_gross,
        a07_forskuddstrekk=rec_result.reported_forskuddstrekk,
        a07_aga=rec_result.reported_aga,
        a07_aga_basis=rec_result.reported_aga_basis,
        ledger_5000=rec_result.ledger_5000,
        ledger_2600=rec_result.ledger_2600,
        ledger_2770=rec_result.ledger_2770,
        diff_gross=rec_result.diff_gross,
        diff_forskuddstrekk=rec_result.diff_forskuddstrekk,
        diff_aga=rec_result.diff_aga,
        is_balanced=rec_result.is_balanced,
        details=report.safe_raw,
        created_at=utc_now(),
        created_by_user_id=user_id,
    )
    db.add(rec_row)
    await db.flush()
    return rec_row


async def apply_a07_report(
    db: AsyncSession,
    *,
    company: Company,
    report: A07DetailedReport,
    source: str,
    year: int | None = None,
    month_from: int | None = None,
    month_to: int | None = None,
    save_reconciliation: bool = True,
    import_ytd_payroll: bool = False,
    dry_run: bool = True,
    user_id: int | None = None,
    settings: Settings | None = None,
) -> A07ImportResult:
    """Preview (``dry_run=True``) or apply an :class:`A07DetailedReport` to ``company``.

    Idempotent: re-importing the same A07 skips existing employees (matched via
    per-company HMAC of ``fnr``) and existing employments (matched via
    ``arbeidsforhold_id``), never overwriting bank accounts or tax cards.
    Never creates a synthetic ``PayrollRun`` or ``LONN`` ledger voucher.
    """
    _refuse_synthetic_ytd_payroll(import_ytd_payroll)
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    _validate_period_args(year, month_from, month_to)
    cfg = settings or get_settings()

    # Strict company isolation: refuse A07 reports belonging to another orgnr.
    if report.opplysningspliktig_orgnr and report.opplysningspliktig_orgnr != orgnr:
        raise InvalidAmeldingDataError(
            f"A07-rapporten gjelder organisasjonsnummer {report.opplysningspliktig_orgnr}, "
            f"ikke dette selskapet ({orgnr})."
        )

    eff_year = year if year is not None else report.year
    eff_month_from = month_from if month_from is not None else report.month_from
    eff_month_to = month_to if month_to is not None else report.month_to
    if eff_month_from is not None and eff_month_to is not None and eff_month_from > eff_month_to:
        raise InvalidAmeldingDataError(
            f"fra-måned ({eff_month_from}) kan ikke være etter til-måned ({eff_month_to})"
        )

    warnings: list[str] = []

    # 1. Payroll settings bootstrap (underenhet_orgnr & aga_zone).
    existing_settings = await db.scalar(
        select(PayrollSettings).where(PayrollSettings.company_id == company.id)
    )
    valid_underenhet: str | None = None
    if report.virksomhet_orgnr:
        try:
            valid_underenhet = validate_orgnr(report.virksomhet_orgnr)
        except InvalidOrgnrError:
            warnings.append(
                f"Virksomhetsnummeret «{report.virksomhet_orgnr}» i A07-rapporten har ugyldig "
                "kontrollsiffer og ble ikke lagt inn i lønnsinnstillingene."
            )

    valid_aga_zone: str | None = report.aga_zone if report.aga_zone in aga.VALID_AGA_ZONES else None
    needs_underenhet = valid_underenhet is not None and (
        existing_settings is None or not existing_settings.underenhet_orgnr
    )
    needs_aga_zone = valid_aga_zone is not None and (
        existing_settings is None or existing_settings.aga_zone != valid_aga_zone
    )
    will_update_settings = needs_underenhet or needs_aga_zone

    now = utc_now()
    settings_updated = False
    if not dry_run and will_update_settings:
        if existing_settings is None:
            new_settings = PayrollSettings(
                company_id=company.id,
                underenhet_orgnr=valid_underenhet,
                aga_zone=valid_aga_zone or "1",
                aga_beregningsregel="generelleNaeringer",
                default_feriepenger_rate=feriepenger.RATE_FIVE_WEEKS,
                otp_rate=Decimal("0.0200"),
                default_payday_day=25,
                updated_at=now,
                updated_by_user_id=user_id,
            )
            db.add(new_settings)
        else:
            if needs_underenhet:
                existing_settings.underenhet_orgnr = valid_underenhet
            if needs_aga_zone and valid_aga_zone is not None:
                existing_settings.aga_zone = valid_aga_zone
            existing_settings.updated_at = now
            existing_settings.updated_by_user_id = user_id
        await db.flush()
        settings_updated = True

    # 2. Load all existing company employees & employments (strictly scoped to company.id).
    existing_employees = list(
        await db.scalars(
            select(Employee)
            .options(selectinload(Employee.employments))
            .where(Employee.company_id == company.id)
        )
    )
    emp_by_hmac: dict[str, Employee] = {e.fnr_hmac: e for e in existing_employees}
    existing_af_ids: set[str] = set(
        await db.scalars(
            select(Employment.arbeidsforhold_id).where(Employment.company_id == company.id)
        )
    )

    fallback_start = date(eff_year or now.year, eff_month_from or 1, 1)

    employees_created = 0
    employees_existing = 0
    employments_created = 0
    employments_existing = 0
    invalid_recipients_skipped = 0

    recipient_previews: list[A07ImportRecipientPreview] = []

    for rec in report.recipients:
        try:
            clean_fnr = pii.validate_fnr(rec.fnr)
        except InvalidPayrollDataError:
            invalid_recipients_skipped += 1
            recipient_previews.append(
                A07ImportRecipientPreview(
                    fnr_masked="****** *****",
                    full_name=(rec.full_name or "Ukjent ansatt")[:255],
                    action="ugyldig_fnr",
                    employee_id=None,
                    employments=(),
                    new_employments_count=0,
                    gross_total=rec.gross_total,
                    feriepenger_basis=rec.feriepenger_basis,
                    forskuddstrekk=rec.forskuddstrekk,
                    otp_amount=rec.otp_amount,
                )
            )
            continue

        hmac_candidates = pii.fnr_hmac_candidates(company.id, clean_fnr, settings=cfg)
        digest = hmac_candidates[0]
        masked = pii.mask_fnr(clean_fnr)
        existing_emp = next(
            (emp_by_hmac[cand] for cand in hmac_candidates if cand in emp_by_hmac),
            None,
        )

        default_name = (rec.full_name or "").strip()[:255] or f"Ansatt {masked[:6]}"
        emp_obj: Employee | None = existing_emp
        if existing_emp is not None:
            emp_action = "eksisterer"
            display_name = existing_emp.full_name
            employees_existing += 1
        else:
            emp_action = "opprettes"
            display_name = default_name
            employees_created += 1
            if not dry_run:
                emp_obj = Employee(
                    company_id=company.id,
                    full_name=default_name,
                    fnr_encrypted=pii.seal_fnr(clean_fnr, settings=cfg),
                    fnr_hmac=digest,
                    fnr_masked=masked,
                    birth_date=pii.birth_date_from_fnr(clean_fnr),
                    country_code="NO",
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                )
                db.add(emp_obj)
                await db.flush()
                emp_by_hmac[digest] = emp_obj

        has_existing_primary = bool(
            existing_emp is not None and any(e.is_primary for e in existing_emp.employments)
        )
        af_previews: list[A07ImportEmploymentPreview] = []
        new_afs_for_emp = 0

        for idx, af in enumerate(rec.employments, start=1):
            af_id = af.arbeidsforhold_id.strip()[:64] or f"A07-{digest[:8]}-{idx}"
            emp_type = (
                af.employment_type
                if af.employment_type in _VALID_EMPLOYMENT_TYPES
                else EmploymentType.ORDINAERT.value
            )
            start_dt = af.start_date or fallback_start
            end_dt = af.end_date if (af.end_date is not None and af.end_date >= start_dt) else None
            end_reason = af.end_reason[:64] if (end_dt is not None and af.end_reason) else None
            occ = (
                af.occupation_code
                if (af.occupation_code and _OCCUPATION_RE.match(af.occupation_code))
                else _DEFAULT_OCCUPATION_CODE
            )
            fte = (
                af.fte_percent if ZERO <= af.fte_percent <= Decimal("100.00") else Decimal("100.00")
            )
            hours = (
                af.hours_per_week
                if ZERO < af.hours_per_week <= Decimal("168.00")
                else Decimal("37.50")
            )
            remun = (af.remuneration_type or "fastloenn").strip()[:32] or "fastloenn"
            work_scheme = (af.working_time_scheme or "ikkeSkift").strip()[:32] or "ikkeSkift"
            salary_type = "timeloenn" if remun == "timeloenn" else "fastloenn"

            if af_id in existing_af_ids:
                af_action = "eksisterer"
                employments_existing += 1
            else:
                af_action = "opprettes"
                employments_created += 1
                new_afs_for_emp += 1
                existing_af_ids.add(af_id)
                if not dry_run and emp_obj is not None:
                    is_prim = not has_existing_primary
                    has_existing_primary = True
                    new_af = Employment(
                        company_id=company.id,
                        employee_id=emp_obj.id,
                        arbeidsforhold_id=af_id,
                        employment_type=emp_type,
                        start_date=start_dt,
                        end_date=end_dt,
                        end_reason=end_reason,
                        occupation_code=occ,
                        fte_percent=fte,
                        hours_per_week=hours,
                        salary_type=salary_type,
                        monthly_salary=ZERO,
                        remuneration_type=remun,
                        working_time_scheme=work_scheme,
                        is_primary=is_prim,
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(new_af)
                    await db.flush()

            af_previews.append(
                A07ImportEmploymentPreview(
                    arbeidsforhold_id=af_id,
                    employment_type=emp_type,
                    start_date=start_dt,
                    end_date=end_dt,
                    occupation_code=occ,
                    fte_percent=fte,
                    hours_per_week=hours,
                    action=af_action,
                )
            )

        recipient_previews.append(
            A07ImportRecipientPreview(
                fnr_masked=masked,
                full_name=display_name,
                action=emp_action,
                employee_id=emp_obj.id if emp_obj is not None else None,
                employments=tuple(af_previews),
                new_employments_count=new_afs_for_emp,
                gross_total=rec.gross_total,
                feriepenger_basis=rec.feriepenger_basis,
                forskuddstrekk=rec.forskuddstrekk,
                otp_amount=rec.otp_amount,
            )
        )

    if invalid_recipients_skipped > 0:
        warnings.append(
            f"Hoppet over {invalid_recipients_skipped} inntektsmottaker(e) med ugyldig "
            "fødselsnummer eller D-nummer i A07-rapporten."
        )
    if not report.recipients:
        if source == "pdf":
            warnings.append(
                "PDF-importen registrerer bekreftede måneder og sumtall til avstemming. "
                "For å importere ansatte og arbeidsforhold-ID automatisk, bruk "
                "«Hent direkte fra Skatteetaten (A07)» eller last opp A07 som JSON eller XML."
            )
        else:
            warnings.append(
                "A07-rapporten inneholder ingen inntektsmottakere. Kontroller at rapporten er "
                "bestilt med inntektsmottakere inkludert."
            )

    # 3. Inspect existing salary in ledger for informational context.
    existing_salary = ZERO
    if eff_year is not None:
        existing_salary = await _existing_salary_in_ledger(db, company, eff_year)
    ledger_already_has_salary = existing_salary != ZERO

    # 4. Optional read-only A07 reconciliation snapshot (never posts GL or PayrollRun).
    reconciliation_id: int | None = None
    if save_reconciliation and not dry_run and eff_year is not None and eff_month_to is not None:
        rec_row = await _save_reconciliation_snapshot(
            db,
            company=company,
            report=report,
            year=eff_year,
            month_from=eff_month_from or 1,
            month_to=eff_month_to,
            user_id=user_id,
        )
        reconciliation_id = rec_row.id
        await amelding_service.sync_elsewhere_from_a07_months(
            db,
            company=company,
            months=report.months,
            a07_reference=report.reference,
            user_id=user_id,
        )

    return A07ImportResult(
        company_id=company.id,
        source=source,
        dry_run=dry_run,
        a07_reference=report.reference,
        opplysningspliktig_orgnr=report.opplysningspliktig_orgnr,
        virksomhet_orgnr=report.virksomhet_orgnr,
        aga_zone=valid_aga_zone,
        year=eff_year,
        month_from=eff_month_from,
        month_to=eff_month_to,
        will_update_settings=will_update_settings,
        settings_updated=settings_updated,
        employees_created=employees_created,
        employees_existing=employees_existing,
        employments_created=employments_created,
        employments_existing=employments_existing,
        invalid_recipients_skipped=invalid_recipients_skipped,
        sum_gross=report.sum_gross,
        sum_forskuddstrekk=report.sum_forskuddstrekk,
        sum_aga=report.sum_aga,
        sum_aga_basis=report.sum_aga_basis,
        existing_salary_in_ledger=existing_salary,
        ledger_already_has_salary=ledger_already_has_salary,
        ytd_payroll_imported=False,
        payroll_run_id=None,
        voucher_number=None,
        reconciliation_id=reconciliation_id,
        warnings=tuple(warnings),
        recipients=tuple(recipient_previews),
    )


async def import_a07_from_skatteetaten(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month_from: int = 1,
    month_to: int = 12,
    save_reconciliation: bool = True,
    import_ytd_payroll: bool = False,
    dry_run: bool = True,
    user_id: int | None = None,
    settings: Settings | None = None,
) -> A07ImportResult:
    """Fetch detailed A07 (``utenInntektsmottakere=False``) from Skatteetaten and import."""
    _refuse_synthetic_ytd_payroll(import_ytd_payroll)
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    _validate_period_args(year, month_from, month_to)
    cfg = settings or get_settings()

    if not amelding_service.is_amelding_available(cfg):
        raise AmeldingNotAvailableError(
            "Skatteetaten A-melding API er ikke konfigurert i denne installasjonen. "
            "Du kan fortsatt laste opp en A07-fil (JSON eller XML) fra Altinn."
        )
    sysuser = await systemuser_service.approved_for_resource(
        db, company, systemregister.AMELDING_AVSTEMMING_RESOURCE
    )
    if sysuser is None:
        raise AmeldingNotAvailableError(
            "Selskapet mangler godkjent Altinn-systembruker med tilgang til "
            "«A-melding avstemmingsinformasjon (A07)». Oppdater systembruker under "
            "Innstillinger for selskapet → Altinn-tilkobling, eller last opp en A07-fil."
        )

    try:
        token = await get_token_provider().get_access_token(
            [ske_amelding.SCOPE],
            systemuser_org=orgnr,
            external_ref=sysuser.external_ref,
        )
        report = await ske_amelding.fetch_a07_detailed(
            token,
            opplysningspliktig=orgnr,
            year=year,
            month_from=month_from,
            month_to=month_to,
            settings=cfg,
        )
    except MaskinportenError as err:
        logger.warning("Maskinporten token failed for A07 import (company=%s)", company.id)
        raise AmeldingRemoteError(
            "Klarte ikke å hente tilgangstoken fra Maskinporten for A07-import."
        ) from err
    except ske_amelding.SkatteetatenAmeldingError as err:
        logger.warning(
            "Skatteetaten A07 import fetch failed (company=%s status=%s code=%s)",
            company.id,
            err.status_code,
            err.code or "-",
        )
        raise AmeldingRemoteError(err.message) from err

    return await apply_a07_report(
        db,
        company=company,
        report=report,
        source="skatteetaten_a07",
        year=year,
        month_from=month_from,
        month_to=month_to,
        save_reconciliation=save_reconciliation,
        import_ytd_payroll=import_ytd_payroll,
        dry_run=dry_run,
        user_id=user_id,
        settings=cfg,
    )


async def import_a07_from_file(
    db: AsyncSession,
    *,
    company: Company,
    raw_bytes: bytes,
    year: int | None = None,
    month_from: int | None = None,
    month_to: int | None = None,
    save_reconciliation: bool = True,
    import_ytd_payroll: bool = False,
    dry_run: bool = True,
    user_id: int | None = None,
    settings: Settings | None = None,
) -> A07ImportResult:
    """Parse an uploaded A-melding / A07 file (PDF, JSON, or XML) for ``company``."""
    _refuse_synthetic_ytd_payroll(import_ytd_payroll)
    require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    _validate_period_args(year, month_from, month_to)

    if not raw_bytes or not raw_bytes.strip():
        raise InvalidAmeldingDataError("A07-filen er tom.")
    if len(raw_bytes) > ske_amelding.MAX_A07_FILE_BYTES:
        raise InvalidAmeldingDataError("A07-filen er for stor (maks 25 MB).")

    trimmed = raw_bytes.lstrip()
    if trimmed.startswith(b"%PDF-"):
        extracted = await bilag_text.extract_text_isolated(raw_bytes, max_pages=50)
        if extracted.encrypted:
            raise InvalidAmeldingDataError("PDF-filen er passordbeskyttet og kan ikke leses.")
        if extracted.unreadable:
            raise InvalidAmeldingDataError(
                "Klarte ikke å lese PDF-filen. Kontroller at den ikke er skadet, eller last opp "
                "A07 i JSON- eller XML-format fra Altinn."
            )
        if extracted.is_empty:
            raise InvalidAmeldingDataError(
                "PDF-filen inneholder ingen lesbar tekst (ser ut som et skannet bilde). Last ned "
                "A07-rapporten som JSON eller XML fra Altinn, eller bruk direkte henting fra "
                "Skatteetaten."
            )
        try:
            report = ske_amelding.parse_amelding_pdf_text(extracted.text)
        except ske_amelding.SkatteetatenAmeldingError as err:
            raise InvalidAmeldingDataError(err.message) from err
        source = "pdf"
    else:
        try:
            report = ske_amelding.parse_a07_file(raw_bytes)
        except ske_amelding.SkatteetatenAmeldingError as err:
            raise InvalidAmeldingDataError(err.message) from err
        source = "fil"

    return await apply_a07_report(
        db,
        company=company,
        report=report,
        source=source,
        year=year,
        month_from=month_from,
        month_to=month_to,
        save_reconciliation=save_reconciliation,
        import_ytd_payroll=import_ytd_payroll,
        dry_run=dry_run,
        user_id=user_id,
        settings=settings,
    )
