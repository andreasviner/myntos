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
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.amelding import reconcile
from myntos.amelding import service as amelding_service
from myntos.amelding._post_io import (
    AmeldingPostIoCaller,
    clean_db_text,
    verify_amelding_post_io_access,
)
from myntos.amelding.errors import (
    AmeldingNotAvailableError,
    AmeldingRemoteError,
    InvalidAmeldingDataError,
)
from myntos.amelding.models import AmeldingReconciliation
from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.db.session import release_db_before_io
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
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ZERO, quantize_money
from myntos.domain.lonn import aga, feriepenger, pii
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.domain.lonn.models import (
    Employee,
    Employment,
    EmploymentType,
    PayrollSettings,
)
from myntos.integrations._http_safety import scrub_fnr_text
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import amelding as ske_amelding
from myntos.integrations.skatteetaten.amelding import (
    A07DetailedReport,
)

logger = logging.getLogger(__name__)

_OCCUPATION_RE = re.compile(r"^[0-9]{7}\Z")
_ARBEIDSFORHOLD_ID_RE = re.compile(r"^[0-9a-zA-Z_.-]{1,64}\Z")
_VALID_EMPLOYMENT_TYPES: frozenset[str] = frozenset(e.value for e in EmploymentType)
MAX_A07_RECIPIENTS = 5_000
MAX_A07_EMPLOYMENTS = 10_000


def _safe_money(value: Decimal) -> Decimal:
    """Validate and quantize an A07 monetary figure, rejecting NaN/Inf/huge exponents."""
    if not value.is_finite() or abs(value.adjusted()) > MAX_DECIMAL_EXPONENT:
        raise InvalidAmeldingDataError("beløp på a-melding må være et gyldig tall")
    return quantize_money(value)


def _clean_text(value: str | None, *, max_len: int) -> str:
    """Strip XML-illegal/NUL control characters and collapse surrounding whitespace."""
    if not value:
        return ""
    cleaned = strip_illegal_xml_chars(value).replace("\r", " ").replace("\n", " ").strip()
    return cleaned[:max_len]


@dataclass(frozen=True)
class A07ImportEmploymentPreview:
    """One employment relationship detected in an A07 report."""

    arbeidsforhold_id: str
    employment_type: str
    start_date: date
    end_date: date | None
    occupation_code: str | None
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
    if year is not None and (isinstance(year, bool) or not 2020 <= year <= 2100):
        raise InvalidAmeldingDataError(f"ugyldig år for A07-import: {year}")
    if month_from is not None and (isinstance(month_from, bool) or not 1 <= month_from <= 12):
        raise InvalidAmeldingDataError(f"ugyldig fra-måned for A07-import: {month_from}")
    if month_to is not None and (isinstance(month_to, bool) or not 1 <= month_to <= 12):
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
                Account.company_id == company.id,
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
    gross = _safe_money(report.sum_gross)
    tax = _safe_money(report.sum_forskuddstrekk)
    aga_amt = _safe_money(report.sum_aga)
    aga_basis = _safe_money(report.sum_aga_basis)

    ledger_totals = await reconcile.ledger_payroll_totals(
        db, company=company, year=year, month_from=month_from, month_to=month_to
    )
    clean_ref = clean_db_text(report.reference, max_len=128, scrub_fnr=True)
    rec_result = reconcile.compare_figures(
        year=year,
        month_from=month_from,
        month_to=month_to,
        source="a07",
        a07_reference=clean_ref,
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
        a07_reference=clean_ref,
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
    caller_access: AmeldingPostIoCaller | None = None,
    expected_orgnr: str | None = None,
    require_non_test: bool = False,
    feature: str = "Import av A07",
) -> A07ImportResult:
    """Preview (``dry_run=True``) or apply an :class:`A07DetailedReport` to ``company``.

    Idempotent: re-importing the same A07 skips existing employees (matched via
    per-company HMAC of ``fnr``) and existing employments (matched via
    ``arbeidsforhold_id``), never overwriting bank accounts or tax cards.
    Never creates a synthetic ``PayrollRun`` or ``LONN`` ledger voucher.
    """
    _refuse_synthetic_ytd_payroll(import_ytd_payroll)
    _validate_period_args(year, month_from, month_to)
    cfg = settings or get_settings()

    if len(report.recipients) > MAX_A07_RECIPIENTS or (
        sum(len(r.employments) for r in report.recipients) > MAX_A07_EMPLOYMENTS
    ):
        raise InvalidAmeldingDataError(
            "A07-rapporten inneholder for mange inntektsmottakere eller arbeidsforhold for én "
            "import."
        )

    safe_sum_gross = _safe_money(report.sum_gross)
    safe_sum_tax = _safe_money(report.sum_forskuddstrekk)
    safe_sum_aga = _safe_money(report.sum_aga)
    safe_sum_aga_basis = _safe_money(report.sum_aga_basis)

    eff_year = year if year is not None else report.year
    eff_month_from = month_from if month_from is not None else report.month_from
    eff_month_to = month_to if month_to is not None else report.month_to
    # Validate merged effective period bounds upfront so dry_run=True and
    # dry_run=False agree and invalid years fail before locking or writing.
    _validate_period_args(eff_year, eff_month_from, eff_month_to)

    warnings: list[str] = []

    target_company = company
    if not dry_run or caller_access is not None or expected_orgnr is not None:
        # Serialize concurrent A07 bootstrap imports per company (canonical
        # User -> Company FOR NO KEY UPDATE on writes) and always re-verify live
        # caller auth/session/key/membership/2FA, open company, and orgnr after
        # external Skatteetaten or PDF-subprocess I/O even on dry_run=True.
        target_company = await verify_amelding_post_io_access(
            db,
            company_id=company.id,
            expected_orgnr=expected_orgnr,
            feature=feature,
            require_non_test=require_non_test,
            caller_access=caller_access,
            lock=(not dry_run),
            orgnr_changed_detail=(
                "Selskapets organisasjonsnummer ble endret under henting av A07. Prøv igjen."
            ),
        )

    orgnr = require_company_orgnr(target_company, feature="Lønn, skattekort og A-melding")
    # Strict company isolation: refuse A07 reports belonging to another orgnr.
    if report.opplysningspliktig_orgnr and report.opplysningspliktig_orgnr != orgnr:
        safe_report_orgnr = scrub_fnr_text(
            _clean_text(report.opplysningspliktig_orgnr, max_len=32), limit=32
        )
        raise InvalidAmeldingDataError(
            f"A07-rapporten gjelder organisasjonsnummer {safe_report_orgnr}, "
            f"ikke dette selskapet ({orgnr})."
        )

    # 1. Payroll settings bootstrap (underenhet_orgnr & aga_zone).
    existing_settings = await db.scalar(
        select(PayrollSettings)
        .where(PayrollSettings.company_id == target_company.id)
        .execution_options(populate_existing=True)
    )
    valid_underenhet: str | None = None
    if report.virksomhet_orgnr:
        try:
            valid_underenhet = validate_orgnr(report.virksomhet_orgnr)
        except InvalidOrgnrError:
            safe_virk = scrub_fnr_text(_clean_text(report.virksomhet_orgnr, max_len=32), limit=32)
            warnings.append(
                f"Virksomhetsnummeret «{safe_virk}» i A07-rapporten har ugyldig "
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
            try:
                async with db.begin_nested():
                    new_settings = PayrollSettings(
                        company_id=target_company.id,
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
                    await db.flush()
            except IntegrityError:
                existing_settings = await db.scalar(
                    select(PayrollSettings)
                    .where(PayrollSettings.company_id == target_company.id)
                    .execution_options(populate_existing=True)
                )
        if existing_settings is not None:
            changed_existing = False
            if valid_underenhet is not None and not existing_settings.underenhet_orgnr:
                existing_settings.underenhet_orgnr = valid_underenhet
                changed_existing = True
            if valid_aga_zone is not None and existing_settings.aga_zone != valid_aga_zone:
                existing_settings.aga_zone = valid_aga_zone
                changed_existing = True
            if changed_existing:
                existing_settings.updated_at = now
                existing_settings.updated_by_user_id = user_id
                await db.flush()
                settings_updated = True
        else:
            settings_updated = True

    # 2. Load all existing company employees & employments (strictly scoped to company.id).
    existing_employees = list(
        await db.scalars(
            select(Employee)
            .options(selectinload(Employee.employments))
            .where(Employee.company_id == target_company.id)
            .execution_options(populate_existing=True)
        )
    )
    emp_by_hmac: dict[str, Employee] = {e.fnr_hmac: e for e in existing_employees}
    existing_af_ids: set[str] = set(
        await db.scalars(
            select(Employment.arbeidsforhold_id).where(Employment.company_id == target_company.id)
        )
    )

    fallback_start = date(eff_year or now.year, eff_month_from or 1, 1)

    employees_created = 0
    employees_existing = 0
    employments_created = 0
    employments_existing = 0
    invalid_recipients_skipped = 0
    dry_run_seen_digests: set[str] = set()

    recipient_previews: list[A07ImportRecipientPreview] = []

    for rec in report.recipients:
        rec_gross = _safe_money(rec.gross_total)
        rec_fp_basis = _safe_money(rec.feriepenger_basis)
        rec_tax = _safe_money(rec.forskuddstrekk)
        rec_otp = _safe_money(rec.otp_amount)
        try:
            clean_fnr = pii.validate_fnr(rec.fnr)
        except InvalidPayrollDataError:
            invalid_recipients_skipped += 1
            recipient_previews.append(
                A07ImportRecipientPreview(
                    fnr_masked="****** *****",
                    full_name=_clean_text(rec.full_name, max_len=255) or "Ukjent ansatt",
                    action="ugyldig_fnr",
                    employee_id=None,
                    employments=(),
                    new_employments_count=0,
                    gross_total=rec_gross,
                    feriepenger_basis=rec_fp_basis,
                    forskuddstrekk=rec_tax,
                    otp_amount=rec_otp,
                )
            )
            continue

        hmac_candidates = pii.fnr_hmac_candidates(target_company.id, clean_fnr, settings=cfg)
        digest = hmac_candidates[0]
        masked = pii.mask_fnr(clean_fnr)
        existing_emp = next(
            (emp_by_hmac[cand] for cand in hmac_candidates if cand in emp_by_hmac),
            None,
        )

        default_name = _clean_text(rec.full_name, max_len=255) or f"Ansatt {masked[:6]}"
        emp_obj: Employee | None = existing_emp
        if existing_emp is not None:
            emp_action = "eksisterer"
            display_name = existing_emp.full_name
            employees_existing += 1
        elif dry_run and digest in dry_run_seen_digests:
            emp_action = "eksisterer"
            display_name = default_name
            employees_existing += 1
        else:
            emp_action = "opprettes"
            display_name = default_name
            if not dry_run:
                try:
                    async with db.begin_nested():
                        emp_obj = Employee(
                            company_id=target_company.id,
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
                    employees_created += 1
                except IntegrityError:
                    emp_obj = await db.scalar(
                        select(Employee)
                        .options(selectinload(Employee.employments))
                        .where(
                            Employee.company_id == target_company.id,
                            Employee.fnr_hmac.in_(hmac_candidates),
                        )
                        .execution_options(populate_existing=True)
                    )
                    if emp_obj is None:
                        raise
                    existing_emp = emp_obj
                    emp_by_hmac[emp_obj.fnr_hmac] = emp_obj
                    emp_action = "eksisterer"
                    display_name = emp_obj.full_name
                    employees_existing += 1
            else:
                dry_run_seen_digests.add(digest)
                employees_created += 1

        has_existing_primary = bool(
            existing_emp is not None and any(e.is_primary for e in existing_emp.employments)
        )
        af_previews: list[A07ImportEmploymentPreview] = []
        new_afs_for_emp = 0

        for idx, af in enumerate(rec.employments, start=1):
            raw_af_id = _clean_text(af.arbeidsforhold_id, max_len=64)
            if raw_af_id:
                if not _ARBEIDSFORHOLD_ID_RE.match(raw_af_id):
                    raise InvalidAmeldingDataError(
                        "A07-filen inneholder en arbeidsforhold-ID med ugyldige tegn "
                        "(kun bokstavene A-Z, tall og _, . eller - er tillatt)."
                    )
                af_id = raw_af_id
            else:
                af_id = f"A07-{digest[:8]}-{idx}"
            emp_type = (
                af.employment_type
                if af.employment_type in _VALID_EMPLOYMENT_TYPES
                else EmploymentType.ORDINAERT.value
            )
            start_dt = af.start_date or fallback_start
            end_dt = af.end_date if (af.end_date is not None and af.end_date >= start_dt) else None
            end_reason = (
                (_clean_text(af.end_reason, max_len=64) or None) if end_dt is not None else None
            )
            clean_occ = _clean_text(af.occupation_code, max_len=16)
            occ = clean_occ if (clean_occ and _OCCUPATION_RE.match(clean_occ)) else None
            fte = (
                af.fte_percent.quantize(Decimal("0.01"))
                if (
                    af.fte_percent.is_finite()
                    and abs(af.fte_percent.adjusted()) <= MAX_DECIMAL_EXPONENT
                    and ZERO <= af.fte_percent <= Decimal("100.00")
                )
                else Decimal("100.00")
            )
            hours = (
                af.hours_per_week.quantize(Decimal("0.01"))
                if (
                    af.hours_per_week.is_finite()
                    and abs(af.hours_per_week.adjusted()) <= MAX_DECIMAL_EXPONENT
                    and ZERO < af.hours_per_week <= Decimal("168.00")
                )
                else Decimal("37.50")
            )
            remun = _clean_text(af.remuneration_type, max_len=32) or "fastloenn"
            work_scheme = _clean_text(af.working_time_scheme, max_len=32) or "ikkeSkift"
            salary_type = "timeloenn" if remun == "timeloenn" else "fastloenn"

            if af_id in existing_af_ids:
                af_action = "eksisterer"
                employments_existing += 1
            else:
                af_action = "opprettes"
                existing_af_ids.add(af_id)
                if not dry_run and emp_obj is not None:
                    is_prim = not has_existing_primary
                    try:
                        async with db.begin_nested():
                            new_af = Employment(
                                company_id=target_company.id,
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
                        has_existing_primary = True
                        employments_created += 1
                        new_afs_for_emp += 1
                    except IntegrityError:
                        af_action = "eksisterer"
                        employments_existing += 1
                else:
                    employments_created += 1
                    new_afs_for_emp += 1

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
                gross_total=rec_gross,
                feriepenger_basis=rec_fp_basis,
                forskuddstrekk=rec_tax,
                otp_amount=rec_otp,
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
        existing_salary = await _existing_salary_in_ledger(db, target_company, eff_year)
    ledger_already_has_salary = existing_salary != ZERO

    # 4. Optional read-only A07 reconciliation snapshot (never posts GL or PayrollRun).
    clean_ref = clean_db_text(report.reference, max_len=128, scrub_fnr=True)
    reconciliation_id: int | None = None
    if save_reconciliation and not dry_run and eff_year is not None and eff_month_to is not None:
        rec_row = await _save_reconciliation_snapshot(
            db,
            company=target_company,
            report=report,
            year=eff_year,
            month_from=eff_month_from or 1,
            month_to=eff_month_to,
            user_id=user_id,
        )
        reconciliation_id = rec_row.id
        await amelding_service.sync_elsewhere_from_a07_months(
            db,
            company=target_company,
            months=report.months,
            a07_reference=clean_ref,
            user_id=user_id,
        )

    return A07ImportResult(
        company_id=target_company.id,
        source=source,
        dry_run=dry_run,
        a07_reference=clean_ref,
        opplysningspliktig_orgnr=orgnr if report.opplysningspliktig_orgnr else None,
        virksomhet_orgnr=valid_underenhet,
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
        sum_gross=safe_sum_gross,
        sum_forskuddstrekk=safe_sum_tax,
        sum_aga=safe_sum_aga,
        sum_aga_basis=safe_sum_aga_basis,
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
    caller_access: AmeldingPostIoCaller | None = None,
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

    company_id = company.id
    external_ref = sysuser.external_ref
    await release_db_before_io(db)

    try:
        token = await get_token_provider().get_access_token(
            [ske_amelding.SCOPE],
            systemuser_org=orgnr,
            external_ref=external_ref,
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
        logger.warning("Maskinporten token failed for A07 import (company=%s)", company_id)
        raise AmeldingRemoteError(
            "Klarte ikke å hente tilgangstoken fra Maskinporten for A07-import."
        ) from err
    except ske_amelding.SkatteetatenAmeldingError as err:
        logger.warning(
            "Skatteetaten A07 import fetch failed (company=%s status=%s code=%s)",
            company_id,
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
        caller_access=caller_access,
        expected_orgnr=orgnr,
        require_non_test=True,
        feature="Henting av A07 fra Skatteetaten",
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
    caller_access: AmeldingPostIoCaller | None = None,
) -> A07ImportResult:
    """Parse an uploaded A-melding / A07 file (PDF, JSON, or XML) for ``company``."""
    _refuse_synthetic_ytd_payroll(import_ytd_payroll)
    orgnr = require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    _validate_period_args(year, month_from, month_to)

    if not raw_bytes or not raw_bytes.strip():
        raise InvalidAmeldingDataError("A07-filen er tom.")
    if len(raw_bytes) > ske_amelding.MAX_A07_FILE_BYTES:
        raise InvalidAmeldingDataError("A07-filen er for stor (maks 25 MB).")

    trimmed = raw_bytes.lstrip()
    if trimmed.startswith(b"%PDF-"):
        await release_db_before_io(db)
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
        caller_access=caller_access if (source == "pdf" or not dry_run) else None,
        expected_orgnr=orgnr if source == "pdf" else None,
        require_non_test=False,
        feature="Import av A07-fil",
    )
