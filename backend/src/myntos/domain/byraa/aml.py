"""AML / KYC customer due-diligence service (hvitvaskingsloven §§ 9-18, § 30).

Extracted from :mod:`myntos.domain.byraa.service` and re-exported there so
existing callers keep working unchanged. All queries are strictly scoped to
``company.id`` and never use ``db.get()`` on tenant tables.

Statutory retention (hvitvaskingsloven § 30): completed customer due-diligence
assessments (identity, beneficial owners, PEP screening, and sanctions
screening all verified) must be retained for five years and cannot be deleted
before that retention period expires. Incomplete drafts may still be deleted by
owners/administrators.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import add_years as _add_years
from myntos.core.clock import as_utc, oslo_today, utc_now
from myntos.domain.byraa.errors import AmlCheckNotFoundError, InvalidByraaDataError
from myntos.domain.byraa.models import AML_RISK_LEVELS, AmlKycCheck
from myntos.domain.ledger.models import Company

# Statutory recommended AML review interval in days by risk level.
_REVIEW_INTERVAL_DAYS: Final[dict[str, int]] = {
    "lav": 365 * 3,
    "middels": 365 * 2,
    "hoy": 365,
}

# Hvitvaskingsloven § 30 mandatory retention period for completed CDD records.
AML_RETENTION_YEARS: Final[int] = 5
_MAX_PG_INT32: Final[int] = 2_147_483_647


def _require_no_nul(*values: str | None) -> None:
    for val in values:
        if val is not None and "\x00" in val:
            raise InvalidByraaDataError("feltet inneholder ugyldige tegn")


@dataclass(frozen=True)
class AmlStatusSummary:
    """Computed AML/KYC compliance status for a client company."""

    company_id: int
    status: str  # mangler | ufullstendig | utlopt | forhoyet | godkjent
    latest: AmlKycCheck | None
    is_complete: bool
    is_overdue: bool
    checks: list[AmlKycCheck]


def _default_next_review(risk_level: str, *, reviewed_on: date) -> date:
    days = _REVIEW_INTERVAL_DAYS.get(risk_level, 365)
    return reviewed_on + timedelta(days=days)


def _is_aml_complete(check: AmlKycCheck) -> bool:
    return (
        check.identity_verified
        and check.beneficial_owners_verified
        and check.pep_screened
        and check.sanctions_screened
        and bool(check.purpose_of_relationship.strip())
    )


def _is_aml_completed_for_retention(check: AmlKycCheck) -> bool:
    """Whether an AML assessment is completed and subject to 5-year retention (§ 30)."""
    return (
        check.identity_verified
        and check.beneficial_owners_verified
        and check.pep_screened
        and check.sanctions_screened
    )


def _compute_aml_status(
    company_id: int, checks: list[AmlKycCheck], *, today: date | None = None
) -> AmlStatusSummary:
    as_of = today or oslo_today()
    if not checks:
        return AmlStatusSummary(
            company_id=company_id,
            status="mangler",
            latest=None,
            is_complete=False,
            is_overdue=False,
            checks=[],
        )
    latest = checks[0]
    complete = _is_aml_complete(latest)
    overdue = latest.next_review_due < as_of
    if overdue:
        code = "utlopt"
    elif not complete:
        code = "ufullstendig"
    elif latest.risk_level == "hoy" or latest.pep_flagged:
        code = "forhoyet"
    else:
        code = "godkjent"
    return AmlStatusSummary(
        company_id=company_id,
        status=code,
        latest=latest,
        is_complete=complete,
        is_overdue=overdue,
        checks=checks,
    )


async def get_aml_status(
    db: AsyncSession, *, company: Company, today: date | None = None, limit: int = 200
) -> AmlStatusSummary:
    """Return the latest AML/KYC compliance status and recent history for ``company``."""
    bounded = max(1, min(limit, 500))
    checks = list(
        await db.scalars(
            select(AmlKycCheck)
            .where(AmlKycCheck.company_id == company.id)
            .order_by(AmlKycCheck.reviewed_at.desc(), AmlKycCheck.id.desc())
            .limit(bounded)
        )
    )
    return _compute_aml_status(company.id, checks, today=today)


async def get_aml_check(
    db: AsyncSession,
    *,
    company: Company,
    check_id: int,
    for_update: bool = False,
) -> AmlKycCheck:
    """Load one AML/KYC record strictly scoped to ``company``."""
    if check_id < 1 or check_id > _MAX_PG_INT32:
        raise AmlCheckNotFoundError("fant ingen slik hvitvaskingskontroll for selskapet")
    stmt = select(AmlKycCheck).where(
        AmlKycCheck.id == check_id,
        AmlKycCheck.company_id == company.id,
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    row = await db.scalar(stmt)
    if row is None:
        raise AmlCheckNotFoundError("fant ingen slik hvitvaskingskontroll for selskapet")
    return row


async def create_aml_check(
    db: AsyncSession,
    *,
    company: Company,
    reviewed_by_user_id: int | None,
    risk_level: str,
    identity_verified: bool,
    beneficial_owners_verified: bool,
    pep_screened: bool,
    pep_flagged: bool,
    sanctions_screened: bool,
    purpose_of_relationship: str = "",
    beneficial_owners_summary: str = "",
    assessment_notes: str = "",
    next_review_due: date | None = None,
) -> AmlKycCheck:
    """Record a new customer due-diligence (AML/KYC) assessment for ``company``."""
    _require_no_nul(
        risk_level, purpose_of_relationship, beneficial_owners_summary, assessment_notes
    )
    cleaned_risk = risk_level.strip().lower()
    if cleaned_risk not in AML_RISK_LEVELS:
        raise InvalidByraaDataError("risikonivå må være «lav», «middels» eller «hoy»")
    if pep_flagged and not pep_screened:
        raise InvalidByraaDataError("PEP-kontroll må være markert som utført når PEP-treff er satt")

    now = utc_now()
    due = next_review_due or _default_next_review(cleaned_risk, reviewed_on=oslo_today())
    row = AmlKycCheck(
        company_id=company.id,
        risk_level=cleaned_risk,
        identity_verified=identity_verified,
        beneficial_owners_verified=beneficial_owners_verified,
        pep_screened=pep_screened,
        pep_flagged=pep_flagged,
        sanctions_screened=sanctions_screened,
        purpose_of_relationship=purpose_of_relationship.strip(),
        beneficial_owners_summary=beneficial_owners_summary.strip(),
        assessment_notes=assessment_notes.strip(),
        reviewed_at=now,
        next_review_due=due,
        reviewed_by_user_id=reviewed_by_user_id,
    )
    db.add(row)
    await db.flush()
    return row


async def update_aml_check(
    db: AsyncSession,
    *,
    company: Company,
    check_id: int,
    reviewed_by_user_id: int | None,
    risk_level: str | None = None,
    identity_verified: bool | None = None,
    beneficial_owners_verified: bool | None = None,
    pep_screened: bool | None = None,
    pep_flagged: bool | None = None,
    sanctions_screened: bool | None = None,
    purpose_of_relationship: str | None = None,
    beneficial_owners_summary: str | None = None,
    assessment_notes: str | None = None,
    next_review_due: date | None = None,
) -> AmlKycCheck:
    """Update an existing AML/KYC check strictly within ``company``."""
    _require_no_nul(
        risk_level, purpose_of_relationship, beneficial_owners_summary, assessment_notes
    )
    row = await get_aml_check(db, company=company, check_id=check_id, for_update=True)
    cleaned_risk: str | None = None
    if risk_level is not None:
        cleaned_risk = risk_level.strip().lower()
        if cleaned_risk not in AML_RISK_LEVELS:
            raise InvalidByraaDataError("risikonivå må være «lav», «middels» eller «hoy»")
    next_pep_screened = row.pep_screened if pep_screened is None else pep_screened
    next_pep_flagged = row.pep_flagged if pep_flagged is None else pep_flagged
    if next_pep_flagged and not next_pep_screened:
        raise InvalidByraaDataError("PEP-kontroll må være markert som utført når PEP-treff er satt")

    if _is_aml_completed_for_retention(row):
        next_identity = row.identity_verified if identity_verified is None else identity_verified
        next_bo = (
            row.beneficial_owners_verified
            if beneficial_owners_verified is None
            else beneficial_owners_verified
        )
        next_sanctions = (
            row.sanctions_screened if sanctions_screened is None else sanctions_screened
        )
        if not (next_identity and next_bo and next_pep_screened and next_sanctions):
            raise InvalidByraaDataError(
                "fullført hvitvaskingskontroll kan ikke nedgraderes til ufullstendig "
                "(hvitvaskingsloven § 30). Opprett en ny vurdering ved endrede forhold."
            )

    if cleaned_risk is not None:
        row.risk_level = cleaned_risk
    if identity_verified is not None:
        row.identity_verified = identity_verified
    if beneficial_owners_verified is not None:
        row.beneficial_owners_verified = beneficial_owners_verified
    row.pep_screened = next_pep_screened
    row.pep_flagged = next_pep_flagged
    if sanctions_screened is not None:
        row.sanctions_screened = sanctions_screened
    if purpose_of_relationship is not None:
        row.purpose_of_relationship = purpose_of_relationship.strip()
    if beneficial_owners_summary is not None:
        row.beneficial_owners_summary = beneficial_owners_summary.strip()
    if assessment_notes is not None:
        row.assessment_notes = assessment_notes.strip()
    if next_review_due is not None:
        row.next_review_due = next_review_due
    row.reviewed_at = utc_now()
    row.reviewed_by_user_id = reviewed_by_user_id
    await db.flush()
    return row


async def delete_aml_check(
    db: AsyncSession,
    *,
    company: Company,
    check_id: int,
    now: datetime | None = None,
) -> None:
    """Delete an AML/KYC record strictly scoped to ``company``.

    Refuses deletion of completed assessments under hvitvaskingsloven § 30
    until five years have elapsed since ``reviewed_at``. Incomplete drafts may
    be deleted freely by owners and administrators.
    """
    row = await get_aml_check(db, company=company, check_id=check_id, for_update=True)
    if _is_aml_completed_for_retention(row):
        current = as_utc(now) if now is not None else utc_now()
        retention_until = _add_years(as_utc(row.reviewed_at), AML_RETENTION_YEARS)
        if current < retention_until:
            raise InvalidByraaDataError(
                "fullført hvitvaskingskontroll må oppbevares i fem år etter hvitvaskingsloven "
                "§ 30 og kan ikke slettes før oppbevaringsplikten utløper"
            )
    await db.delete(row)
    await db.flush()
