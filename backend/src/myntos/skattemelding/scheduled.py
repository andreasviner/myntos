"""Scheduled AS skattemelding pre-fetch and validation via Altinn 3 systembruker.

During the Norwegian corporate tax-return season (1 February to 31 May, Oslo
time), this job runs once daily from :func:`myntos.main._purge_daily` for every
active, non-deleted, non-test **aksjeselskap (AS)** that:

1. holds an approved Altinn 3 systembruker covering
   ``app_skd_formueinntekt-skattemelding-v2``;
2. has closed its prior financial year (``today.year - 1``);
3. passes all local pre-checks without blocking ``feil`` findings;
4. is not already filed (``sendt`` / ``hos_revisor`` / ``mottatt``) for that
   year and does not already have a ``validert`` or ``avvist`` filing with the
   exact same ``content_hash``.

For each eligible company, it fetches the current ``skattemeldingUpersonlig``
from Skatteetaten using Maskinporten systembruker credentials, builds the
næringsspesifikasjon and request envelope using the company's previously
recorded human answers (never fabricating unanswered statutory declarations),
validates the pair via Skatteetaten's sync (or async >10 MB) validation API,
and persists a standard :class:`SkattemeldingFiling` row with
``created_by_user_id=None``.

**Human checkpoint preserved:** final submission (``POST .../send``) is NEVER
performed here. Skatteetaten requires personal ID-porten authentication for
submission, so the company's representative still reviews the pre-validated
draft on ``/skattemelding/`` and submits with BankID/ID-porten. ENK companies
are strictly excluded because ENK returns file on the owner's personal
fødselsnummer via ID-porten.

**Neon & pool discipline:** outside tax season or when Maskinporten /
Skatteetaten URLs are unconfigured, this module returns immediately without
opening any database connection. Every company runs in isolated short-lived
sessions that release the database connection (:func:`release_db_before_io` /
closed scope) before any Skatteetaten HTTP call.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.maskinporten.client import MaskinportenError
from myntos.core.clock import oslo_today, utc_now
from myntos.core.config import Settings, get_settings
from myntos.db.session import release_db_before_io
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company, FinancialYear
from myntos.domain.verdipapirer import service as verdipapirer_service
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import client as skattemelding_integration
from myntos.skattemelding import (
    codes,
    envelope,
    forhaandsfastsetting,
    schema,
    service,
    upersonlig,
    xmlwriter,
)
from myntos.skattemelding.errors import (
    SkattemeldingNotAvailableError,
    SkattemeldingYearNotSupportedError,
)
from myntos.skattemelding.models import (
    SkattemeldingFiling,
    SkattemeldingStatus,
    SkattemeldingValidationJob,
)

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], AsyncSession]

# Norwegian AS tax-return season: Skatteetaten opens corporate drafts from
# February and the statutory filing deadline is 31 May (skatteforvaltningsloven § 8-2).
SEASON_START_MONTH = 2
SEASON_START_DAY = 1
SEASON_END_MONTH = 5
SEASON_END_DAY = 31

# Transient placeholder passed to ``saft.service.load`` (never persisted to DB).
_SYSTEM_USER = User(
    id=0,
    email="system@erased.invalid",
    full_name="Myntos systembruker",
)

CompanyOutcomeStatus = Literal[
    "validated",
    "rejected",
    "async_started",
    "skipped_not_eligible",
    "skipped_year_open",
    "skipped_already_filed",
    "skipped_blocked",
    "skipped_unchanged",
    "skipped_not_available",
    "failed",
]


@dataclass(frozen=True)
class ScheduledCompanyOutcome:
    company_id: int
    status: CompanyOutcomeStatus
    filing_id: int | None = None
    job_id: str | None = None


@dataclass(frozen=True)
class ScheduledPrefetchSummary:
    year: int
    evaluated: int = 0
    validated: int = 0
    rejected: int = 0
    async_started: int = 0
    skipped_year_open: int = 0
    skipped_already_filed: int = 0
    skipped_blocked: int = 0
    skipped_unchanged: int = 0
    skipped_not_available: int = 0
    failed: int = 0
    skipped_outside_season: bool = False
    skipped_unconfigured: bool = False
    skipped_unsupported_year: bool = False
    outcomes: tuple[ScheduledCompanyOutcome, ...] = ()


@dataclass(frozen=True)
class _Candidate:
    company_id: int
    orgnr: str
    external_ref: str


@dataclass(frozen=True)
class _PreparedWork:
    company_id: int
    orgnr: str
    external_ref: str
    prepared: service.Prepared
    answers: upersonlig.Answers
    valuations: tuple[verdipapirer_service.FormueEntry, ...]
    existing_hashes: frozenset[str]
    open_job_id: str | None = None


def is_tax_season(today: date | None = None) -> bool:
    """Whether ``today`` (Oslo time by default) falls inside AS tax season (1 Feb - 31 May)."""
    current = today or oslo_today()
    start = date(current.year, SEASON_START_MONTH, SEASON_START_DAY)
    end = date(current.year, SEASON_END_MONTH, SEASON_END_DAY)
    return start <= current <= end


def is_scheduled_prefetch_configured(settings: Settings | None = None) -> bool:
    """Whether Maskinporten systembruker and Skatteetaten skattemelding URLs are configured."""
    cfg = settings or get_settings()
    has_mp_key = cfg.maskinporten_key_material is not None or cfg.maskinporten_key_file is not None
    return bool(
        (cfg.maskinporten_client_id or "").strip()
        and has_mp_key
        and cfg.altinn_vendor_orgnr.strip()
        and (cfg.skatteetaten_api_base_url or "").strip()
        and (cfg.altinn_skattemelding_app_url or "").strip()
    )


_PID_RE = re.compile(r"(?<![0-9])[0-9]{11}(?![0-9])")


def _clean_error_text(raw: str) -> str:
    return _PID_RE.sub("<redacted-id>", raw.replace("\x00", ""))[:1000]


def _is_as(company: Company) -> bool:
    return (company.organisation_form or "").strip().upper() == "AS"


def _stored_benefits_answer(filings: list[SkattemeldingFiling]) -> bool | None:
    """Return the company's latest explicit human ``ytelser_til_aksjonaerer`` answer, or None.

    Rule 12: never silently force an unanswered statutory § 10-11 declaration
    to ``False`` on a submittable ``VALIDERT`` filing. Only reuse an answer
    explicitly recorded by a person (``created_by_user_id is not None``) so
    automated runs never fabricate or propagate an unconfirmed default.
    """
    for filing in filings:
        if filing.created_by_user_id is None:
            continue
        stored = filing.answers or {}
        if stored.get("ytelser_besvart") is False:
            continue
        if isinstance(stored.get("ytelser_til_aksjonaerer"), bool):
            return bool(stored["ytelser_til_aksjonaerer"])
    return None


def _latest_checked_filing(filings: list[SkattemeldingFiling]) -> SkattemeldingFiling | None:
    for filing in filings:
        if filing.status in (
            SkattemeldingStatus.VALIDERT.value,
            SkattemeldingStatus.AVVIST.value,
        ):
            return filing
    return None


def _log_validation_rejected(
    *,
    company_id: int,
    year: int,
    schema_year: int,
    result: envelope.Validering,
) -> None:
    """Log ``validertMedFeil`` with static zero-PII template and enum codes only."""
    logger.error(
        "Scheduled AS skattemelding validation rejected (%s) for company %s year %s "
        "(schema_year=%s, reasons=%s, errors=%s)",
        result.result,
        company_id,
        year,
        schema_year,
        ",".join(result.reasons) or "none",
        ",".join(item.type for item in result.errors) or "none",
    )


async def _find_candidates(sessions: SessionFactory, *, year: int) -> list[_Candidate]:
    """Find active, non-test AS companies with a closed ``year`` and approved systembruker."""
    async with sessions() as db:
        rows = (
            await db.execute(
                select(Company.id, Company.orgnr)
                .join(FinancialYear, FinancialYear.company_id == Company.id)
                .where(
                    Company.closed_at.is_(None),
                    Company.is_test.is_(False),
                    Company.orgnr.is_not(None),
                    Company.orgnr != "",
                    func.upper(func.trim(Company.organisation_form)) == "AS",
                    FinancialYear.year == year,
                    FinancialYear.closed_at.is_not(None),
                )
                .order_by(Company.id)
            )
        ).all()
        if not rows:
            return []
        company_ids = [cid for cid, _ in rows]
        sys_rows = list(
            await db.scalars(
                select(CompanySystemUser)
                .where(
                    CompanySystemUser.company_id.in_(company_ids),
                    CompanySystemUser.status == "accepted",
                )
                .order_by(CompanySystemUser.id.desc())
            )
        )
        approved_ref: dict[int, str] = {}
        for row in sys_rows:
            if row.company_id in approved_ref:
                continue
            if row.covers_resource(systemregister.SKATTEMELDING_RESOURCE):
                approved_ref[row.company_id] = row.external_ref
        candidates = [
            _Candidate(company_id=cid, orgnr=orgnr, external_ref=approved_ref[cid])
            for cid, orgnr in rows
            if orgnr and cid in approved_ref
        ]
        await release_db_before_io(db)
        return candidates


async def _prepare_company(
    sessions: SessionFactory,
    candidate: _Candidate,
    *,
    year: int,
) -> tuple[_PreparedWork | None, ScheduledCompanyOutcome | None]:
    """Phase A: read books, check eligibility/dedup, and release DB before any HTTP I/O."""
    async with sessions() as db:
        company = await db.scalar(
            select(Company).where(
                Company.id == candidate.company_id,
                Company.closed_at.is_(None),
                Company.is_test.is_(False),
            )
        )
        if company is None or not _is_as(company) or not company.has_orgnr:
            return None, ScheduledCompanyOutcome(candidate.company_id, "skipped_not_eligible")
        # A dissolved AS's final year requires human-stated likvidasjonsvederlag;
        # never guess it in an automated background run.
        if service.is_final(company, year):
            return None, ScheduledCompanyOutcome(candidate.company_id, "skipped_blocked")

        # Re-verify approved systembruker for this specific company.
        sys_user = await systemuser_service.approved_for_resource(
            db, company, systemregister.SKATTEMELDING_RESOURCE
        )
        if sys_user is None or not company.orgnr:
            return None, ScheduledCompanyOutcome(candidate.company_id, "skipped_not_eligible")

        fy = await db.scalar(
            select(FinancialYear).where(
                FinancialYear.company_id == company.id,
                FinancialYear.year == year,
            )
        )
        if fy is None or fy.closed_at is None:
            return None, ScheduledCompanyOutcome(company.id, "skipped_year_open")

        filings = await service.filings_for(db, company, year)
        if service.latest_filed(filings) is not None:
            return None, ScheduledCompanyOutcome(company.id, "skipped_already_filed")

        prepared = await service.prepare(db, company=company, year=year, user=_SYSTEM_USER)
        if (prepared.auditor.deleted and prepared.auditor.has_auditor is None) or prepared.blocked:
            return None, ScheduledCompanyOutcome(company.id, "skipped_blocked")

        checked_hashes = frozenset(
            f.content_hash
            for f in filings
            if f.status in (SkattemeldingStatus.VALIDERT.value, SkattemeldingStatus.AVVIST.value)
        )

        # Resume an already-running async validation job if one matches current books.
        open_job_id: str | None = None
        open_job_benefits: bool | None = None
        open_job = await db.scalar(
            select(SkattemeldingValidationJob)
            .where(
                SkattemeldingValidationJob.company_id == company.id,
                SkattemeldingValidationJob.year == year,
                SkattemeldingValidationJob.status.in_(("pending", "running")),
            )
            .order_by(SkattemeldingValidationJob.id.desc())
            .limit(1)
        )
        if open_job is not None:
            try:
                job_nsp = service.naeringsspesifikasjon_xml(
                    prepared.nsp,
                    partsnummer=open_job.partsnummer,
                    schema_year=prepared.nsp.effective_schema_year,
                )
                if service.prepared_content_hash(prepared, job_nsp) == open_job.content_hash:
                    open_job_id = open_job.job_id
                    if open_job.created_by_user_id is not None:
                        job_answers = open_job.answers or {}
                        if isinstance(job_answers.get("ytelser_til_aksjonaerer"), bool):
                            open_job_benefits = bool(job_answers["ytelser_til_aksjonaerer"])
            except (xmlwriter.DocumentError, schema.SchemaError, codes.CodeListError):
                pass

        benefits_answer = _stored_benefits_answer(filings)
        if benefits_answer is None:
            benefits_answer = open_job_benefits
        if benefits_answer is None:
            return None, ScheduledCompanyOutcome(company.id, "skipped_blocked")

        answers = upersonlig.Answers(
            benefits_with_shareholders=benefits_answer,
            wound_up=False,
            liquidation_payout=None,
        )

        # Short-circuit before calling Skatteetaten when a prior checked filing
        # already has the exact same content_hash for its partsnummer.
        latest_checked = _latest_checked_filing(filings)
        if latest_checked is not None and open_job_id is None:
            prior_schema_year = service.schema_year_from(latest_checked.answers or {}, default=year)
            if prior_schema_year == prepared.nsp.effective_schema_year:
                try:
                    prior_nsp = service.naeringsspesifikasjon_xml(
                        prepared.nsp,
                        partsnummer=latest_checked.partsnummer,
                        schema_year=prior_schema_year,
                    )
                    if (
                        service.prepared_content_hash(prepared, prior_nsp)
                        == latest_checked.content_hash
                    ):
                        return None, ScheduledCompanyOutcome(company.id, "skipped_unchanged")
                except (xmlwriter.DocumentError, schema.SchemaError, codes.CodeListError):
                    pass

        valuations = tuple(verdipapirer_service.to_formue_entries(prepared.formue_valuations))
        work = _PreparedWork(
            company_id=company.id,
            orgnr=company.orgnr,
            external_ref=sys_user.external_ref,
            prepared=prepared,
            answers=answers,
            valuations=valuations,
            existing_hashes=checked_hashes,
            open_job_id=open_job_id,
        )
        await release_db_before_io(db)
        return work, None


async def _poll_existing_job(
    sessions: SessionFactory,
    client: skattemelding_integration.SkattemeldingClient,
    work: _PreparedWork,
    *,
    year: int,
) -> ScheduledCompanyOutcome:
    assert work.open_job_id is not None  # noqa: S101
    remote = await client.validate_async_status(
        job_id=work.open_job_id,
        systemuser_org=work.orgnr,
        external_ref=work.external_ref,
    )
    if remote.status in ("pending", "running"):
        return ScheduledCompanyOutcome(
            work.company_id, "skipped_unchanged", job_id=work.open_job_id
        )

    async with sessions() as db:
        company = await db.scalar(
            select(Company)
            .where(
                Company.id == work.company_id,
                Company.closed_at.is_(None),
                Company.is_test.is_(False),
            )
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        if company is None or not _is_as(company) or company.orgnr != work.orgnr:
            return ScheduledCompanyOutcome(work.company_id, "skipped_not_eligible")
        if service.is_final(company, year):
            return ScheduledCompanyOutcome(company.id, "skipped_blocked")
        job = await service.get_validation_job(
            db, company=company, year=year, job_id=work.open_job_id, lock=True
        )
        if job.status in ("completed", "failed") or job.filing_id is not None:
            return ScheduledCompanyOutcome(
                work.company_id,
                "skipped_unchanged",
                filing_id=job.filing_id,
                job_id=work.open_job_id,
            )
        if remote.status == "failed":
            logger.error(
                "Scheduled AS async skattemelding validation job failed for company %s year %s",
                work.company_id,
                year,
            )
            job.status = "failed"
            job.error = _clean_error_text(
                remote.error or "asynkron validering feilet hos Skatteetaten"
            )
            job.updated_at = utc_now()
            await db.commit()
            return ScheduledCompanyOutcome(work.company_id, "failed", job_id=work.open_job_id)
        if remote.status == "completed":
            if remote.result is None:
                logger.error(
                    "Scheduled AS async skattemelding job completed without XML for company %s "
                    "year %s",
                    work.company_id,
                    year,
                )
                return ScheduledCompanyOutcome(work.company_id, "failed", job_id=work.open_job_id)
            if service.latest_filed(await service.filings_for(db, company, year)) is not None:
                return ScheduledCompanyOutcome(
                    work.company_id, "skipped_already_filed", job_id=work.open_job_id
                )
            parsed = envelope.parse_validation(remote.result.content)
            if not parsed.accepted:
                _log_validation_rejected(
                    company_id=work.company_id,
                    year=year,
                    schema_year=service.schema_year_from(job.answers or {}, default=year),
                    result=parsed,
                )
            filing = await service.record_validation_from_job(
                db, job=job, validation_xml=remote.result.content, result=parsed
            )
            await db.commit()
            return ScheduledCompanyOutcome(
                work.company_id,
                "validated" if parsed.accepted else "rejected",
                filing_id=filing.id,
                job_id=work.open_job_id,
            )
    return ScheduledCompanyOutcome(work.company_id, "skipped_unchanged", job_id=work.open_job_id)


async def _process_company(
    sessions: SessionFactory,
    client: skattemelding_integration.SkattemeldingClient,
    candidate: _Candidate,
    *,
    year: int,
    settings: Settings,
    async_max_polls: int,
    async_poll_interval: float,
) -> ScheduledCompanyOutcome:
    # Phase A: DB read & eligibility check (session closes before HTTP I/O).
    work, early_outcome = await _prepare_company(sessions, candidate, year=year)
    if early_outcome is not None or work is None:
        return early_outcome or ScheduledCompanyOutcome(
            candidate.company_id, "skipped_not_eligible"
        )

    if work.open_job_id is not None:
        return await _poll_existing_job(sessions, client, work, year=year)

    # Phase B: External Skatteetaten HTTP calls (zero DB connection held).
    try:
        raw_fetched = await client.fetch(
            inntektsaar=year,
            identifier=work.orgnr,
            systemuser_org=work.orgnr,
            external_ref=work.external_ref,
        )
        fetched = envelope.parse_fetch(raw_fetched)
    except skattemelding_integration.SkatteetatenError as error:
        if error.status_code in (403, 404):
            logger.warning(
                "Scheduled AS skattemelding draft not yet available for company %s year %s "
                "(HTTP %s)",
                work.company_id,
                year,
                error.status_code,
            )
            return ScheduledCompanyOutcome(work.company_id, "skipped_not_available")
        raise

    partsnummer = fetched.partsnummer
    if partsnummer is None or fetched.personal:
        logger.error(
            "Scheduled AS skattemelding fetch returned unexpected document type %s for company %s",
            fetched.type,
            work.company_id,
        )
        return ScheduledCompanyOutcome(work.company_id, "failed")

    try:
        assessment = forhaandsfastsetting.resolve_format(fetched, final=False, year=year)
    except (SkattemeldingNotAvailableError, SkattemeldingYearNotSupportedError):
        return ScheduledCompanyOutcome(work.company_id, "skipped_blocked")

    schema_year = assessment.schema_year
    prepared = work.prepared
    if schema_year != prepared.nsp.effective_schema_year:
        prepared = service.rebuild_for_schema_year(prepared, schema_year=schema_year)
        if prepared.blocked:
            return ScheduledCompanyOutcome(work.company_id, "skipped_blocked")

    nsp_xml = service.naeringsspesifikasjon_xml(
        prepared.nsp, partsnummer=partsnummer, schema_year=schema_year
    )
    computed_hash = service.prepared_content_hash(prepared, nsp_xml)
    if computed_hash in work.existing_hashes:
        return ScheduledCompanyOutcome(work.company_id, "skipped_unchanged")

    completed, added_findings = upersonlig.complete(
        fetched,
        prepared.nsp,
        work.answers,
        valuations=work.valuations,
        schema_year=schema_year,
        fremfoert_underskudd=prepared.fremfoert_underskudd,
    )
    request_xml = envelope.request_xml(
        year=year,
        melding=replace(fetched, content=completed),
        naeringsspesifikasjon=nsp_xml,
        innsendingstype=envelope.Innsendingstype.KOMPLETT,
        tin=work.orgnr,
        forhaandsfastsetting=False,
    )
    prepared = replace(
        prepared,
        findings=(
            *prepared.findings,
            *(f for f in added_findings if f not in prepared.findings),
        ),
    )

    validation_xml: bytes | None = None
    parsed_result: envelope.Validering | None = None
    pending_job_id: str | None = None
    pending_job_status: str = "pending"

    if skattemelding_integration.should_use_async(request_xml, settings=settings):
        handle = await client.validate_async_start(
            inntektsaar=year,
            identifier=work.orgnr,
            payload=request_xml,
            systemuser_org=work.orgnr,
            external_ref=work.external_ref,
        )
        pending_job_id = handle.job_id
        pending_job_status = handle.status
        for _ in range(max(0, async_max_polls)):
            if async_poll_interval > 0:
                await asyncio.sleep(async_poll_interval)
            remote = await client.validate_async_status(
                job_id=handle.job_id,
                systemuser_org=work.orgnr,
                external_ref=work.external_ref,
            )
            pending_job_status = remote.status
            if remote.status == "completed":
                if remote.result is None:
                    logger.error(
                        "Scheduled AS async skattemelding validation completed without XML "
                        "for company %s year %s",
                        work.company_id,
                        year,
                    )
                    return ScheduledCompanyOutcome(work.company_id, "failed", job_id=handle.job_id)
                validation_xml = remote.result.content
                parsed_result = envelope.parse_validation(validation_xml)
                break
            if remote.status == "failed":
                logger.error(
                    "Scheduled AS async skattemelding validation failed for company %s year %s",
                    work.company_id,
                    year,
                )
                return ScheduledCompanyOutcome(work.company_id, "failed", job_id=handle.job_id)
    else:
        answer = await client.validate(
            inntektsaar=year,
            identifier=work.orgnr,
            payload=request_xml,
            systemuser_org=work.orgnr,
            external_ref=work.external_ref,
        )
        validation_xml = answer.content
        parsed_result = envelope.parse_validation(validation_xml)

    # Phase C: Persist validated/rejected filing (or still-running async job).
    async with sessions() as db:
        company = await db.scalar(
            select(Company)
            .where(
                Company.id == work.company_id,
                Company.closed_at.is_(None),
                Company.is_test.is_(False),
            )
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        if company is None or not _is_as(company) or company.orgnr != work.orgnr:
            return ScheduledCompanyOutcome(work.company_id, "skipped_not_eligible")
        if service.is_final(company, year):
            return ScheduledCompanyOutcome(company.id, "skipped_blocked")
        # Re-verify approved systembruker and closed financial year post-I/O so
        # revoking systembruker or reopening the year mid-validation blocks persistence.
        fresh_sys_user = await systemuser_service.approved_for_resource(
            db, company, systemregister.SKATTEMELDING_RESOURCE
        )
        if fresh_sys_user is None:
            return ScheduledCompanyOutcome(company.id, "skipped_not_eligible")
        fresh_fy = await db.scalar(
            select(FinancialYear)
            .where(FinancialYear.company_id == company.id, FinancialYear.year == year)
            .execution_options(populate_existing=True)
        )
        if fresh_fy is None or fresh_fy.closed_at is None:
            return ScheduledCompanyOutcome(company.id, "skipped_year_open")

        # Re-check concurrent human validation/submission before writing.
        current_filings = await service.filings_for(db, company, year)
        if service.latest_filed(current_filings) is not None:
            return ScheduledCompanyOutcome(work.company_id, "skipped_already_filed")
        if any(
            f.content_hash == computed_hash
            and f.status in (SkattemeldingStatus.VALIDERT.value, SkattemeldingStatus.AVVIST.value)
            for f in current_filings
        ):
            return ScheduledCompanyOutcome(work.company_id, "skipped_unchanged")

        if parsed_result is not None and validation_xml is not None:
            if not parsed_result.accepted:
                _log_validation_rejected(
                    company_id=company.id,
                    year=year,
                    schema_year=schema_year,
                    result=parsed_result,
                )
            filing = await service.record_validation(
                db,
                company=company,
                prepared=prepared,
                melding=fetched,
                partsnummer=partsnummer,
                answers=work.answers,
                nsp_xml=nsp_xml,
                request_xml=request_xml,
                validation_xml=validation_xml,
                result=parsed_result,
                user_id=None,
                forhaandsfastsetting=False,
                schema_year=schema_year,
            )
            await db.commit()
            return ScheduledCompanyOutcome(
                company.id,
                "validated" if parsed_result.accepted else "rejected",
                filing_id=filing.id,
            )

        assert pending_job_id is not None  # noqa: S101
        job = await service.create_validation_job(
            db,
            company=company,
            prepared=prepared,
            melding=fetched,
            partsnummer=partsnummer,
            answers=work.answers,
            nsp_xml=nsp_xml,
            request_xml=request_xml,
            job_id=pending_job_id,
            status_value=pending_job_status,
            user_id=None,
            forhaandsfastsetting=False,
            schema_year=schema_year,
        )
        await db.commit()
        return ScheduledCompanyOutcome(company.id, "async_started", job_id=job.job_id)


async def prefetch_and_validate_due(
    sessions: SessionFactory,
    *,
    today: date | None = None,
    year: int | None = None,
    enforce_season: bool = True,
    client: skattemelding_integration.SkattemeldingClient | None = None,
    settings: Settings | None = None,
    async_max_polls: int = 3,
    async_poll_interval: float = 5.0,
) -> ScheduledPrefetchSummary:
    """Pre-fetch and validate due AS tax returns via Maskinporten systembruker.

    Returns immediately without touching the database when outside tax season
    (unless ``enforce_season=False``), when the target year has no vendored
    schema, or when Maskinporten / Skatteetaten URLs are unconfigured.
    """
    cfg = settings or get_settings()
    current_day = today or oslo_today()
    target_year = year if year is not None else current_day.year - 1

    if enforce_season and not is_tax_season(current_day):
        return ScheduledPrefetchSummary(year=target_year, skipped_outside_season=True)
    if target_year not in service.supported_years():
        return ScheduledPrefetchSummary(year=target_year, skipped_unsupported_year=True)

    active_client = client
    if active_client is None:
        if not is_scheduled_prefetch_configured(cfg):
            return ScheduledPrefetchSummary(year=target_year, skipped_unconfigured=True)
        active_client = skattemelding_integration.build_client(cfg)

    candidates = await _find_candidates(sessions, year=target_year)
    outcomes: list[ScheduledCompanyOutcome] = []
    counts = {
        "validated": 0,
        "rejected": 0,
        "async_started": 0,
        "skipped_year_open": 0,
        "skipped_already_filed": 0,
        "skipped_blocked": 0,
        "skipped_unchanged": 0,
        "skipped_not_available": 0,
        "failed": 0,
    }

    for candidate in candidates:
        try:
            outcome = await _process_company(
                sessions,
                active_client,
                candidate,
                year=target_year,
                settings=cfg,
                async_max_polls=async_max_polls,
                async_poll_interval=async_poll_interval,
            )
        except (
            skattemelding_integration.SkatteetatenError,
            MaskinportenError,
            envelope.EnvelopeError,
            xmlwriter.DocumentError,
            schema.SchemaError,
            codes.CodeListError,
        ) as error:
            logger.exception(
                "Scheduled AS skattemelding prefetch failed for company %s year %s "
                "(%s, status=%s, code=%s)",
                candidate.company_id,
                target_year,
                type(error).__name__,
                getattr(error, "status_code", None),
                getattr(error, "error_code", None),
            )
            outcome = ScheduledCompanyOutcome(candidate.company_id, "failed")
        except Exception:
            logger.exception(
                "Scheduled AS skattemelding prefetch crashed unexpectedly for company %s year %s",
                candidate.company_id,
                target_year,
            )
            outcome = ScheduledCompanyOutcome(candidate.company_id, "failed")

        outcomes.append(outcome)
        if outcome.status in counts:
            counts[outcome.status] += 1

    return ScheduledPrefetchSummary(
        year=target_year,
        evaluated=len(candidates),
        validated=counts["validated"],
        rejected=counts["rejected"],
        async_started=counts["async_started"],
        skipped_year_open=counts["skipped_year_open"],
        skipped_already_filed=counts["skipped_already_filed"],
        skipped_blocked=counts["skipped_blocked"],
        skipped_unchanged=counts["skipped_unchanged"],
        skipped_not_available=counts["skipped_not_available"],
        failed=counts["failed"],
        outcomes=tuple(outcomes),
    )


async def run_daily_prefetch(sessions: SessionFactory) -> ScheduledPrefetchSummary | None:
    """Guarded daily entrypoint for ``main._purge_daily`` (zero Neon wakeups off-season)."""
    settings = get_settings()
    if not (is_scheduled_prefetch_configured(settings) and is_tax_season()):
        return None
    summary = await prefetch_and_validate_due(sessions, settings=settings)
    if summary.validated or summary.rejected or summary.async_started:
        logger.info(
            "Scheduled AS skattemelding prefetch for %d: validated=%d, rejected=%d, "
            "async=%d, failed=%d",
            summary.year,
            summary.validated,
            summary.rejected,
            summary.async_started,
            summary.failed,
        )
    return summary
