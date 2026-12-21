"""Domain services for the accounting bureau workspace (byråfunksjonalitet).

All operations are strictly scoped to ``company.id`` and never use ``db.get()``
on company-scoped rows. Monetary amounts stay in :class:`decimal.Decimal`
(never ``float``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, oslo_today, utc_now
from myntos.domain.byraa.errors import (
    AmlCheckNotFoundError,
    ChecklistItemNotFoundError,
    ChecklistNotFoundError,
    EngagementLetterNotFoundError,
    InvalidByraaDataError,
    VoucherCommentNotFoundError,
)
from myntos.domain.byraa.models import (
    AML_RISK_LEVELS,
    CHECKLIST_KINDS,
    CHECKLIST_STATUSES,
    ENGAGEMENT_STATUSES,
    AmlKycCheck,
    ClientChecklist,
    ClientChecklistItem,
    EngagementLetter,
    VoucherComment,
)
from myntos.domain.byraa.oppdragsavtale_pdf import (
    EngagementLetterPdfData,
    render_oppdragsavtale_pdf,
)
from myntos.domain.identity.models import User
from myntos.domain.ledger.errors import InvalidOrgnrError, VoucherNotFoundError
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ZERO


@dataclass(frozen=True)
class ChecklistTemplate:
    """Norwegian starter checklist template for GRFS quality control."""

    kind: str
    default_title: str
    description: str
    items: tuple[str, ...]


CHECKLIST_TEMPLATES: Final[dict[str, ChecklistTemplate]] = {
    "mva": ChecklistTemplate(
        kind="mva",
        default_title="Mva-kontroll før termininnsending",
        description=(
            "Kvalitetskontroll av grunnlag, mva-koder og mva-kontoer før innsending av mva-melding."
        ),
        items=(
            "Alle inngående og utgående bilag for terminen er bokført",
            "Bankkontoer er avstemt ut terminperioden",
            "Kontroll av mva-koder (1, 3, 14, 52 og fritak) mot dokumentasjon",
            "Kontroll av utgående fakturaer, kreditnotaer og eventuell omvendt avgiftsplikt",
            "Avstemming av mva-kontoer (2700, 2710 og 2740) mot mva-oppgaven",
            "Mva-melding validert, sendt til Skatteetaten og kvittering arkivert",
        ),
    ),
    "lonn": ChecklistTemplate(
        kind="lonn",
        default_title="Lønnskontroll og a-melding",
        description=(
            "Månedlig kontroll før utbetaling av lønn og innsending av a-melding (A02/A03)."
        ),
        items=(
            "Oppdaterte skattekort er hentet fra Skatteetaten",
            "Timer, overtid, tillegg, utlegg og fravær er kontrollert og godkjent",
            "Feriepenger, OTP og arbeidsgiveravgift etter sone er beregnet riktig",
            (
                "Forskuddstrekk er klargjort for direkte betaling til Skatteetaten "
                "(7694 05 24802) første virkedag etter lønningsdag"
            ),
            "A-melding (A02) er sendt innen 5. i påfølgende måned og A03 kontrollert",
            "Lønnsslipper er levert og lønnsbilag er bokført",
        ),
    ),
    "maaned": ChecklistTemplate(
        kind="maaned",
        default_title="Månedlig avstemming og periodelås",
        description="Fast månedlig kvalitetskontroll etter GRFS før periodelås settes.",
        items=(
            "Driftskonto (1920) og øvrige bankkontoer er avstemt mot kontoutskrift",
            "Åpne kundefordringer (1500) er gjennomgått og forfalte poster fulgt opp",
            "Åpen leverandørgjeld (2400) er gjennomgått og avvik avklart",
            "Lønn, forskuddstrekk, arbeidsgiveravgift og mva er avstemt",
            "Periodiseringer og vesentlige resultatposter er gjennomgått",
            "Regnskapsmåneden er låst med periodelås i Myntos",
        ),
    ),
    "arsoppgjor": ChecklistTemplate(
        kind="arsoppgjor",
        default_title="Årsoppgjør og kvalitetskontroll (GRFS)",
        description=(
            "Helhetlig kontroll fra balanseavstemming til skattemelding, "
            "årsregnskap og årsavslutning."
        ),
        items=(
            "Komplett bank- og balanseavstemming per 31.12 med dokumentasjon",
            "Varetelling, periodiseringer og avskrivninger på anleggsmidler er bokført",
            "Lønn og sammenstillingsoppgaver er avstemt mot årets a-meldinger",
            "Aksjonærregisteroppgave (RF-1086) er kontrollert og levert innen 31. januar",
            "Skattemelding med næringsspesifikasjon er gjennomgått og levert innen 31. mai",
            "Årsregnskap med noter er utarbeidet og godkjent av styre og generalforsamling",
            "Årsregnskap er innsendt til Regnskapsregisteret innen 31. juli",
            "Årsavslutning er bokført og regnskapsåret er lukket",
        ),
    ),
}

# Statutory recommended AML review interval in days by risk level.
_REVIEW_INTERVAL_DAYS: Final[dict[str, int]] = {
    "lav": 365 * 3,
    "middels": 365 * 2,
    "hoy": 365,
}


@dataclass(frozen=True)
class AmlStatusSummary:
    """Computed AML/KYC compliance status for a client company."""

    company_id: int
    status: str  # mangler | ufullstendig | utlopt | forhoyet | godkjent
    latest: AmlKycCheck | None
    is_complete: bool
    is_overdue: bool
    checks: list[AmlKycCheck]


def _validate_money(value: Decimal | None, *, field_name: str) -> Decimal | None:
    if value is None:
        return None
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidByraaDataError(f"{field_name} kan ha maksimalt to desimaler (øre)")
    if value < ZERO:
        raise InvalidByraaDataError(f"{field_name} kan ikke være negativ")
    return value.quantize(Decimal("0.01"))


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


# --- AML / KYC (hvitvaskingsloven) --------------------------------------------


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


async def get_aml_check(db: AsyncSession, *, company: Company, check_id: int) -> AmlKycCheck:
    """Load one AML/KYC record strictly scoped to ``company``."""
    row = await db.scalar(
        select(AmlKycCheck).where(
            AmlKycCheck.id == check_id,
            AmlKycCheck.company_id == company.id,
        )
    )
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
    cleaned_risk = risk_level.strip().lower()
    if cleaned_risk not in AML_RISK_LEVELS:
        raise InvalidByraaDataError("risikonivå må være «lav», «middels» eller «hoy»")
    if pep_flagged and not pep_screened:
        raise InvalidByraaDataError("PEP-kontroll må være markert som utført når PEP-treff er satt")

    now = utc_now()
    due = next_review_due or _default_next_review(cleaned_risk, reviewed_on=now.date())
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
    row = await get_aml_check(db, company=company, check_id=check_id)
    cleaned_risk: str | None = None
    if risk_level is not None:
        cleaned_risk = risk_level.strip().lower()
        if cleaned_risk not in AML_RISK_LEVELS:
            raise InvalidByraaDataError("risikonivå må være «lav», «middels» eller «hoy»")
    next_pep_screened = row.pep_screened if pep_screened is None else pep_screened
    next_pep_flagged = row.pep_flagged if pep_flagged is None else pep_flagged
    if next_pep_flagged and not next_pep_screened:
        raise InvalidByraaDataError("PEP-kontroll må være markert som utført når PEP-treff er satt")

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


async def delete_aml_check(db: AsyncSession, *, company: Company, check_id: int) -> None:
    """Delete an AML/KYC record strictly scoped to ``company``."""
    row = await get_aml_check(db, company=company, check_id=check_id)
    await db.delete(row)
    await db.flush()


# --- Engagement letters (oppdragsavtale) --------------------------------------


async def list_engagement_letters(
    db: AsyncSession, *, company: Company, limit: int = 200
) -> list[EngagementLetter]:
    """List engagement letters for ``company``, newest first."""
    bounded = max(1, min(limit, 500))
    return list(
        await db.scalars(
            select(EngagementLetter)
            .where(EngagementLetter.company_id == company.id)
            .order_by(EngagementLetter.created_at.desc(), EngagementLetter.id.desc())
            .limit(bounded)
        )
    )


async def get_engagement_letter(
    db: AsyncSession, *, company: Company, letter_id: int
) -> EngagementLetter:
    """Fetch one engagement letter strictly scoped to ``company``."""
    row = await db.scalar(
        select(EngagementLetter).where(
            EngagementLetter.id == letter_id,
            EngagementLetter.company_id == company.id,
        )
    )
    if row is None:
        raise EngagementLetterNotFoundError("fant ingen slik oppdragsavtale for selskapet")
    return row


async def create_engagement_letter(
    db: AsyncSession,
    *,
    company: Company,
    created_by_user_id: int | None,
    firm_name: str,
    firm_orgnr: str,
    accountant_name: str,
    client_signer_name: str = "",
    scope_bookkeeping: bool = True,
    scope_vat: bool = True,
    scope_payroll: bool = False,
    scope_year_end: bool = True,
    scope_advisory: bool = False,
    monthly_fee_nok: Decimal | None = None,
    hourly_rate_nok: Decimal | None = None,
    effective_from: date,
    status: str = "utkast",
    notes: str = "",
) -> EngagementLetter:
    """Create a GRFS-compliant engagement letter for ``company``."""
    cleaned_firm = firm_name.strip()
    cleaned_accountant = accountant_name.strip()
    if not cleaned_firm:
        raise InvalidByraaDataError("navn på regnskapsforetak mangler")
    if not cleaned_accountant:
        raise InvalidByraaDataError("navn på oppdragsansvarlig regnskapsfører mangler")
    try:
        valid_orgnr = validate_orgnr(firm_orgnr)
    except InvalidOrgnrError as exc:
        raise InvalidByraaDataError(f"ugyldig org.nr. for regnskapsforetak: {exc}") from exc

    cleaned_status = status.strip().lower()
    if cleaned_status not in ENGAGEMENT_STATUSES:
        raise InvalidByraaDataError(
            "status for oppdragsavtale må være «utkast», «sendt», «signert» eller «avsluttet»"
        )
    if not any((scope_bookkeeping, scope_vat, scope_payroll, scope_year_end, scope_advisory)):
        raise InvalidByraaDataError("velg minst ett tjenesteområde i oppdragsavtalen")

    monthly = _validate_money(monthly_fee_nok, field_name="månedspris")
    hourly = _validate_money(hourly_rate_nok, field_name="timepris")
    now = utc_now()
    row = EngagementLetter(
        company_id=company.id,
        firm_name=cleaned_firm,
        firm_orgnr=valid_orgnr,
        accountant_name=cleaned_accountant,
        client_signer_name=client_signer_name.strip(),
        scope_bookkeeping=scope_bookkeeping,
        scope_vat=scope_vat,
        scope_payroll=scope_payroll,
        scope_year_end=scope_year_end,
        scope_advisory=scope_advisory,
        monthly_fee_nok=monthly,
        hourly_rate_nok=hourly,
        effective_from=effective_from,
        status=cleaned_status,
        signed_at=now if cleaned_status == "signert" else None,
        notes=notes.strip(),
        created_by_user_id=created_by_user_id,
        created_at=now,
    )
    db.add(row)
    await db.flush()
    return row


async def update_engagement_letter(
    db: AsyncSession,
    *,
    company: Company,
    letter_id: int,
    firm_name: str | None = None,
    firm_orgnr: str | None = None,
    accountant_name: str | None = None,
    client_signer_name: str | None = None,
    scope_bookkeeping: bool | None = None,
    scope_vat: bool | None = None,
    scope_payroll: bool | None = None,
    scope_year_end: bool | None = None,
    scope_advisory: bool | None = None,
    monthly_fee_nok: Decimal | None = None,
    update_monthly_fee: bool = False,
    hourly_rate_nok: Decimal | None = None,
    update_hourly_rate: bool = False,
    effective_from: date | None = None,
    status: str | None = None,
    notes: str | None = None,
) -> EngagementLetter:
    """Update an engagement letter strictly within ``company``."""
    row = await get_engagement_letter(db, company=company, letter_id=letter_id)
    # Validate every candidate value before mutating the tracked ORM row.
    cleaned_firm: str | None = None
    if firm_name is not None:
        cleaned_firm = firm_name.strip()
        if not cleaned_firm:
            raise InvalidByraaDataError("navn på regnskapsforetak kan ikke være tomt")
    cleaned_orgnr: str | None = None
    if firm_orgnr is not None:
        try:
            cleaned_orgnr = validate_orgnr(firm_orgnr)
        except InvalidOrgnrError as exc:
            raise InvalidByraaDataError(f"ugyldig org.nr. for regnskapsforetak: {exc}") from exc
    cleaned_accountant: str | None = None
    if accountant_name is not None:
        cleaned_accountant = accountant_name.strip()
        if not cleaned_accountant:
            raise InvalidByraaDataError("navn på oppdragsansvarlig kan ikke være tomt")
    next_bookkeeping = row.scope_bookkeeping if scope_bookkeeping is None else scope_bookkeeping
    next_vat = row.scope_vat if scope_vat is None else scope_vat
    next_payroll = row.scope_payroll if scope_payroll is None else scope_payroll
    next_year_end = row.scope_year_end if scope_year_end is None else scope_year_end
    next_advisory = row.scope_advisory if scope_advisory is None else scope_advisory
    if not any((next_bookkeeping, next_vat, next_payroll, next_year_end, next_advisory)):
        raise InvalidByraaDataError("velg minst ett tjenesteområde i oppdragsavtalen")
    validated_monthly = (
        _validate_money(monthly_fee_nok, field_name="månedspris")
        if update_monthly_fee
        else row.monthly_fee_nok
    )
    validated_hourly = (
        _validate_money(hourly_rate_nok, field_name="timepris")
        if update_hourly_rate
        else row.hourly_rate_nok
    )
    cleaned_status: str | None = None
    if status is not None:
        cleaned_status = status.strip().lower()
        if cleaned_status not in ENGAGEMENT_STATUSES:
            raise InvalidByraaDataError(
                "status for oppdragsavtale må være «utkast», «sendt», «signert» eller «avsluttet»"
            )

    if cleaned_firm is not None:
        row.firm_name = cleaned_firm
    if cleaned_orgnr is not None:
        row.firm_orgnr = cleaned_orgnr
    if cleaned_accountant is not None:
        row.accountant_name = cleaned_accountant
    if client_signer_name is not None:
        row.client_signer_name = client_signer_name.strip()
    row.scope_bookkeeping = next_bookkeeping
    row.scope_vat = next_vat
    row.scope_payroll = next_payroll
    row.scope_year_end = next_year_end
    row.scope_advisory = next_advisory
    if update_monthly_fee:
        row.monthly_fee_nok = validated_monthly
    if update_hourly_rate:
        row.hourly_rate_nok = validated_hourly
    if effective_from is not None:
        row.effective_from = effective_from
    if cleaned_status is not None:
        row.status = cleaned_status
        if cleaned_status == "signert" and row.signed_at is None:
            row.signed_at = utc_now()
        elif cleaned_status == "utkast":
            row.signed_at = None
    if notes is not None:
        row.notes = notes.strip()
    await db.flush()
    return row


async def delete_engagement_letter(db: AsyncSession, *, company: Company, letter_id: int) -> None:
    """Delete an engagement letter strictly within ``company``."""
    row = await get_engagement_letter(db, company=company, letter_id=letter_id)
    await db.delete(row)
    await db.flush()


async def build_engagement_letter_pdf(
    db: AsyncSession, *, company: Company, letter_id: int
) -> tuple[EngagementLetter, bytes]:
    """Render an A4 GRFS Oppdragsavtale PDF for ``letter_id`` in ``company``."""
    letter = await get_engagement_letter(db, company=company, letter_id=letter_id)
    address_parts = [
        part.strip()
        for part in (
            company.address_line or "",
            " ".join(p for p in (company.postal_code or "", company.city or "") if p).strip(),
        )
        if part.strip()
    ]
    data = EngagementLetterPdfData(
        letter_id=letter.id,
        firm_name=letter.firm_name,
        firm_orgnr=letter.firm_orgnr,
        accountant_name=letter.accountant_name,
        client_name=company.name,
        client_orgnr=company.orgnr,
        client_address=", ".join(address_parts) if address_parts else None,
        client_signer_name=letter.client_signer_name,
        scope_bookkeeping=letter.scope_bookkeeping,
        scope_vat=letter.scope_vat,
        scope_payroll=letter.scope_payroll,
        scope_year_end=letter.scope_year_end,
        scope_advisory=letter.scope_advisory,
        monthly_fee_nok=letter.monthly_fee_nok,
        hourly_rate_nok=letter.hourly_rate_nok,
        effective_from=letter.effective_from,
        status=letter.status,
        signed_at=as_utc(letter.signed_at) if letter.signed_at is not None else None,
        notes=letter.notes,
        generated_on=oslo_today(),
    )
    return letter, render_oppdragsavtale_pdf(data)


# --- Quality-control checklists -----------------------------------------------


async def list_checklists(
    db: AsyncSession,
    *,
    company: Company,
    checklist_kind: str | None = None,
    period_label: str | None = None,
    limit: int = 200,
) -> list[ClientChecklist]:
    """List quality-control checklists with their items for ``company``."""
    bounded = max(1, min(limit, 500))
    query = (
        select(ClientChecklist)
        .where(ClientChecklist.company_id == company.id)
        .options(selectinload(ClientChecklist.items))
        .order_by(ClientChecklist.created_at.desc(), ClientChecklist.id.desc())
        .limit(bounded)
    )
    if checklist_kind is not None and checklist_kind.strip():
        query = query.where(ClientChecklist.checklist_kind == checklist_kind.strip().lower())
    if period_label is not None and period_label.strip():
        query = query.where(ClientChecklist.period_label == period_label.strip())
    return list(await db.scalars(query))


async def get_checklist(
    db: AsyncSession, *, company: Company, checklist_id: int
) -> ClientChecklist:
    """Fetch one checklist (with items) strictly scoped to ``company``."""
    row = await db.scalar(
        select(ClientChecklist)
        .where(
            ClientChecklist.id == checklist_id,
            ClientChecklist.company_id == company.id,
        )
        .options(selectinload(ClientChecklist.items))
    )
    if row is None:
        raise ChecklistNotFoundError("fant ingen slik sjekkliste for selskapet")
    return row


def _sync_checklist_status(checklist: ClientChecklist) -> None:
    if checklist.items and all(item.completed for item in checklist.items):
        checklist.status = "ferdig"
    else:
        checklist.status = "apen"


async def create_checklist(
    db: AsyncSession,
    *,
    company: Company,
    created_by_user_id: int | None,
    period_label: str,
    checklist_kind: str,
    title: str | None = None,
    due_date: date | None = None,
    use_template: bool = True,
    items: Sequence[str] = (),
) -> ClientChecklist:
    """Create a quality-control checklist, optionally pre-populated from a starter template."""
    cleaned_kind = checklist_kind.strip().lower()
    if cleaned_kind not in CHECKLIST_KINDS:
        raise InvalidByraaDataError(
            "sjekklistetype må være «mva», «lonn», «maaned», «arsoppgjor» eller «egendefinert»"
        )
    cleaned_period = period_label.strip()
    if not cleaned_period:
        raise InvalidByraaDataError(
            "periode (for eksempel «2026-T1» eller «Årsoppgjør 2026») mangler"
        )

    template = CHECKLIST_TEMPLATES.get(cleaned_kind)
    resolved_title = (title or "").strip()
    if not resolved_title:
        if template is not None:
            resolved_title = f"{template.default_title} - {cleaned_period}"
        else:
            raise InvalidByraaDataError("tittel på sjekklisten mangler")

    step_titles: list[str]
    cleaned_custom = [step.strip() for step in items if step.strip()]
    if cleaned_custom:
        step_titles = cleaned_custom
    elif use_template and template is not None:
        step_titles = list(template.items)
    else:
        step_titles = []

    checklist = ClientChecklist(
        company_id=company.id,
        period_label=cleaned_period,
        checklist_kind=cleaned_kind,
        title=resolved_title[:200],
        due_date=due_date,
        status="apen",
        created_by_user_id=created_by_user_id,
        created_at=utc_now(),
        items=[
            ClientChecklistItem(
                company_id=company.id,
                title=step[:240],
                sort_order=idx,
                completed=False,
                note="",
            )
            for idx, step in enumerate(step_titles, start=1)
        ],
    )
    db.add(checklist)
    await db.flush()
    return await get_checklist(db, company=company, checklist_id=checklist.id)


async def update_checklist(
    db: AsyncSession,
    *,
    company: Company,
    checklist_id: int,
    title: str | None = None,
    period_label: str | None = None,
    due_date: date | None = None,
    update_due_date: bool = False,
    status: str | None = None,
) -> ClientChecklist:
    """Update checklist metadata or status strictly within ``company``."""
    checklist = await get_checklist(db, company=company, checklist_id=checklist_id)
    cleaned_title: str | None = None
    if title is not None:
        cleaned_title = title.strip()
        if not cleaned_title:
            raise InvalidByraaDataError("tittel på sjekklisten kan ikke være tom")
    cleaned_period: str | None = None
    if period_label is not None:
        cleaned_period = period_label.strip()
        if not cleaned_period:
            raise InvalidByraaDataError("periode kan ikke være tom")
    cleaned_status: str | None = None
    if status is not None:
        cleaned_status = status.strip().lower()
        if cleaned_status not in CHECKLIST_STATUSES:
            raise InvalidByraaDataError("status må være «apen» eller «ferdig»")

    if cleaned_title is not None:
        checklist.title = cleaned_title[:200]
    if cleaned_period is not None:
        checklist.period_label = cleaned_period[:40]
    if update_due_date:
        checklist.due_date = due_date
    if cleaned_status is not None:
        checklist.status = cleaned_status
    await db.flush()
    return checklist


async def delete_checklist(db: AsyncSession, *, company: Company, checklist_id: int) -> None:
    """Delete a checklist and all of its items strictly within ``company``."""
    checklist = await get_checklist(db, company=company, checklist_id=checklist_id)
    await db.delete(checklist)
    await db.flush()


async def add_checklist_item(
    db: AsyncSession,
    *,
    company: Company,
    checklist_id: int,
    title: str,
    note: str = "",
) -> ClientChecklist:
    """Append a new item to a checklist strictly within ``company``."""
    checklist = await get_checklist(db, company=company, checklist_id=checklist_id)
    cleaned_title = title.strip()
    if not cleaned_title:
        raise InvalidByraaDataError("tittel på sjekklistepunkt mangler")
    next_order = max((item.sort_order for item in checklist.items), default=0) + 1
    item = ClientChecklistItem(
        company_id=company.id,
        checklist_id=checklist.id,
        title=cleaned_title[:240],
        sort_order=next_order,
        completed=False,
        note=note.strip()[:1000],
    )
    checklist.items.append(item)
    _sync_checklist_status(checklist)
    await db.flush()
    return checklist


async def update_checklist_item(
    db: AsyncSession,
    *,
    company: Company,
    checklist_id: int,
    item_id: int,
    actor_user_id: int | None,
    title: str | None = None,
    completed: bool | None = None,
    note: str | None = None,
) -> ClientChecklist:
    """Toggle completion or edit a single checklist item strictly within ``company``."""
    checklist = await get_checklist(db, company=company, checklist_id=checklist_id)
    target = next((item for item in checklist.items if item.id == item_id), None)
    if target is None or target.company_id != company.id:
        raise ChecklistItemNotFoundError("fant ikke sjekklistepunktet")
    if title is not None:
        cleaned = title.strip()
        if not cleaned:
            raise InvalidByraaDataError("tittel på sjekklistepunkt kan ikke være tom")
        target.title = cleaned[:240]
    if note is not None:
        target.note = note.strip()[:1000]
    if completed is not None:
        target.completed = completed
        if completed:
            target.completed_at = utc_now()
            target.completed_by_user_id = actor_user_id
        else:
            target.completed_at = None
            target.completed_by_user_id = None
    _sync_checklist_status(checklist)
    await db.flush()
    return checklist


async def delete_checklist_item(
    db: AsyncSession,
    *,
    company: Company,
    checklist_id: int,
    item_id: int,
) -> ClientChecklist:
    """Delete one item from a checklist strictly within ``company``."""
    checklist = await get_checklist(db, company=company, checklist_id=checklist_id)
    target = next((item for item in checklist.items if item.id == item_id), None)
    if target is None or target.company_id != company.id:
        raise ChecklistItemNotFoundError("fant ikke sjekklistepunktet")
    checklist.items.remove(target)
    await db.delete(target)
    _sync_checklist_status(checklist)
    await db.flush()
    return checklist


# --- Voucher comments (bilagskommentarer) -------------------------------------


@dataclass(frozen=True)
class VoucherCommentView:
    """Enriched voucher comment with voucher reference and author display names."""

    comment: VoucherComment
    voucher_no: str
    voucher_date: date
    voucher_description: str
    author_name: str | None
    resolved_by_name: str | None


async def _ensure_company_voucher(
    db: AsyncSession, *, company: Company, transaction_pk: int
) -> Transaction:
    tx = await db.scalar(
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Transaction.id == transaction_pk,
            Journal.company_id == company.id,
        )
    )
    if tx is None:
        raise VoucherNotFoundError("fant ikke bilaget i dette selskapet")
    return tx


async def _enrich_comments(
    db: AsyncSession, *, company: Company, comments: Sequence[VoucherComment]
) -> list[VoucherCommentView]:
    if not comments:
        return []
    tx_pks = {c.transaction_pk for c in comments}
    tx_rows = list(
        await db.scalars(
            select(Transaction)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Transaction.id.in_(tx_pks), Journal.company_id == company.id)
        )
    )
    tx_by_id = {tx.id: tx for tx in tx_rows}

    user_ids = {
        uid
        for c in comments
        for uid in (c.author_user_id, c.resolved_by_user_id)
        if uid is not None
    }
    user_names: dict[int, str] = {}
    if user_ids:
        for uid, full_name in (
            await db.execute(select(User.id, User.full_name).where(User.id.in_(user_ids)))
        ).all():
            user_names[int(uid)] = str(full_name)

    views: list[VoucherCommentView] = []
    for comment in comments:
        tx = tx_by_id.get(comment.transaction_pk)
        if tx is None:
            continue
        views.append(
            VoucherCommentView(
                comment=comment,
                voucher_no=tx.transaction_id,
                voucher_date=tx.transaction_date,
                voucher_description=tx.description or "",
                author_name=(
                    user_names.get(comment.author_user_id)
                    if comment.author_user_id is not None
                    else None
                ),
                resolved_by_name=(
                    user_names.get(comment.resolved_by_user_id)
                    if comment.resolved_by_user_id is not None
                    else None
                ),
            )
        )
    return views


async def list_voucher_comments(
    db: AsyncSession,
    *,
    company: Company,
    transaction_pk: int | None = None,
    unresolved_only: bool = False,
) -> list[VoucherCommentView]:
    """List voucher comments strictly within ``company``, newest first."""
    query = select(VoucherComment).where(VoucherComment.company_id == company.id)
    if transaction_pk is not None:
        query = query.where(VoucherComment.transaction_pk == transaction_pk)
    if unresolved_only:
        query = query.where(VoucherComment.resolved.is_(False))
    query = query.order_by(VoucherComment.created_at.desc(), VoucherComment.id.desc())
    rows = list(await db.scalars(query))
    return await _enrich_comments(db, company=company, comments=rows)


async def create_voucher_comment(
    db: AsyncSession,
    *,
    company: Company,
    transaction_pk: int,
    author_user_id: int | None,
    body: str,
) -> VoucherCommentView:
    """Attach a review comment to a posted voucher belonging to ``company``."""
    await _ensure_company_voucher(db, company=company, transaction_pk=transaction_pk)
    cleaned = body.strip()
    if not cleaned:
        raise InvalidByraaDataError("kommentarteksten kan ikke være tom")
    row = VoucherComment(
        company_id=company.id,
        transaction_pk=transaction_pk,
        author_user_id=author_user_id,
        body=cleaned[:2000],
        resolved=False,
        created_at=utc_now(),
    )
    db.add(row)
    await db.flush()
    views = await _enrich_comments(db, company=company, comments=[row])
    return views[0]


async def update_voucher_comment(
    db: AsyncSession,
    *,
    company: Company,
    comment_id: int,
    actor_user_id: int | None,
    body: str | None = None,
    resolved: bool | None = None,
) -> VoucherCommentView:
    """Edit text or toggle resolved state on a voucher comment strictly within ``company``."""
    row = await db.scalar(
        select(VoucherComment).where(
            VoucherComment.id == comment_id,
            VoucherComment.company_id == company.id,
        )
    )
    if row is None:
        raise VoucherCommentNotFoundError("fant ingen slik bilagskommentar for selskapet")
    if body is not None:
        cleaned = body.strip()
        if not cleaned:
            raise InvalidByraaDataError("kommentarteksten kan ikke være tom")
        row.body = cleaned[:2000]
    if resolved is not None:
        row.resolved = resolved
        if resolved:
            row.resolved_at = utc_now()
            row.resolved_by_user_id = actor_user_id
        else:
            row.resolved_at = None
            row.resolved_by_user_id = None
    await db.flush()
    views = await _enrich_comments(db, company=company, comments=[row])
    return views[0]


async def delete_voucher_comment(db: AsyncSession, *, company: Company, comment_id: int) -> None:
    """Delete a voucher comment strictly within ``company``."""
    row = await db.scalar(
        select(VoucherComment).where(
            VoucherComment.id == comment_id,
            VoucherComment.company_id == company.id,
        )
    )
    if row is None:
        raise VoucherCommentNotFoundError("fant ingen slik bilagskommentar for selskapet")
    await db.delete(row)
    await db.flush()
