"""The skattemelding from the books: load the figures, build the pair, keep what was checked.

The one module in :mod:`myntos.skattemelding` that reads the database. It turns
a company's year into the plain :class:`~myntos.skattemelding.naeringsspesifikasjon.Grunnlag`
the builder takes, from three places that already answer the question for
someone else:

- **the accounts**, opening and closing, with the post each is grouped on, from
  :func:`myntos.saft.service.load`, which already decides what a year's opening
  balance is and what an ``IB`` voucher counts as. A second reading of the
  ledger here would be a second answer to that question, and the two would
  drift;
- **the saldo specification**, from the anleggsregister
  (:func:`myntos.domain.anlegg.saldo.specification`);
- **whether the company has a revisor**, from the Enhetsregisteret snapshot the
  company page keeps (``REVI`` among the roles). Not a guess when there is no
  snapshot: the review says to fetch it, because the answer decides the Altinn
  instance's revisor step, and both ways of getting it wrong leave a filing
  Skatteetaten has to sort out by hand (docs/integrations/skatteetaten.md).
  Nor for a company the register has **deleted**, whose roles it no longer
  lists at all: the person says, at the check.

A **wound-up company's last year** (``company.wound_up_on``) ends on its last
day, not on 31 December, and is filed as soon as that day is past, as a
forhåndsfastsetting (myntos.domain.arsoppgjor.winding_up).

Like :mod:`myntos.domain.mva.service`, every query goes through the company:
filings are looked up with their ``company_id``, never by id alone
(docs/company-isolation.md).
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos import __version__
from myntos.core.clock import utc_now
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg import saldo as saldo_module
from myntos.domain.anlegg.errors import AnleggError
from myntos.domain.arsoppgjor import buskap, skattekort
from myntos.domain.arsoppgjor.errors import FinancialYearNotFoundError
from myntos.domain.arsoppgjor.findings import Finding, Severity, feil, merknad
from myntos.domain.identity.models import User
from myntos.domain.ledger import landbruk
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import CLOSING_JOURNAL_ID, OPENING_JOURNAL_ID
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.verdipapirer import service as verdipapirer_service
from myntos.domain.verdipapirer.models import FormueValuation
from myntos.domain.verdipapirer.service import FritaksmetodenSummary
from myntos.saft import service as saft_service
from myntos.skattemelding import codes, personlig, schema, upersonlig, xmlwriter
from myntos.skattemelding.envelope import FetchedMelding, Innsendingstype, Validering
from myntos.skattemelding.errors import (
    InvalidSkattemeldingImportError,
    SkattemeldingAttachmentNotFoundError,
    SkattemeldingFilingNotFoundError,
    SkattemeldingValidationJobNotFoundError,
    SkattemeldingYearNotSupportedError,
)
from myntos.skattemelding.models import (
    SkattemeldingAttachment,
    SkattemeldingFiling,
    SkattemeldingFilingDocument,
    SkattemeldingGrunnlag,
    SkattemeldingStatus,
    SkattemeldingValidationJob,
)
from myntos.skattemelding.naeringsspesifikasjon import (
    ZERO,
    AccountFigures,
    EnkDocumentDetails,
    Grunnlag,
    JordbrukskontoSpec,
    Naeringsspesifikasjon,
    TemporaryDifferenceInput,
    ToemmerkontoSpec,
    build,
    document,
)
from myntos.skattemelding.prior_import import ImportedSkattemeldingPrior

# Enhetsregisteret's rollegruppe for the revisor.
_AUDITOR_GROUP = "REVI"
# ENK private withdrawal/injection accounts closed at year end.
_PRIVATE_ACCOUNTS = ("2055", "2060")


def is_enk(company: Company) -> bool:
    return (company.organisation_form or "").strip().upper() == "ENK"


def supported_years() -> list[int]:
    """The income years Myntos has Skatteetaten's schemas and code lists for."""
    return sorted(
        set(schema.NAERINGSSPESIFIKASJON)
        & set(schema.SKATTEMELDING_UPERSONLIG)
        & set(schema.SKATTEMELDING_PERSONLIG)
        & codes.YEARS
    )


def supported_years_for(company: Company | None = None) -> list[int]:
    """Income years supported for ``company``, including a wound-up AS filing on year - 1's schema.

    During calendar year N (before Skatteetaten publishes year N's model in late
    autumn / early year N+1), production serves forhåndsfastsetting drafts in
    ``fjoraaretsSkattemelding`` (year N-1's schema and code lists). Allowing a
    wound-up AS's dissolution year when year N-1 is vendored keeps early filing
    working across calendar year rollovers before year N's XSD exists.
    """
    years = supported_years()
    if company is not None and not is_enk(company) and company.wound_up_on is not None:
        final_year = company.wound_up_on.year
        if final_year not in years and (final_year - 1) in years:
            years = sorted([*years, final_year])
    return years


def require_supported(year: int, *, company: Company | None = None) -> None:
    allowed = supported_years_for(company)
    if year not in allowed:
        years = ", ".join(str(y) for y in allowed)
        raise SkattemeldingYearNotSupportedError(
            f"Myntos lager skattemeldingen for inntektsårene {years}, ikke for {year}"
        )


def default_schema_year(year: int, *, company: Company | None = None) -> int:
    """The schema/code-list year to preview ``year`` with (``year - 1`` for unvendored final AS)."""
    require_supported(year, company=company)
    return year if year in supported_years() else year - 1


def last_day(company: Company, year: int) -> date:
    """The income year's last day: 31 December, or a wound-up company's last day."""
    wound_up = company.wound_up_on
    if wound_up is not None and wound_up.year == year:
        return wound_up
    return date(year, 12, 31)


def is_final(company: Company, year: int) -> bool:
    """The wound-up AS's last year, whose skattemelding is a forhåndsfastsetting.

    Skatteetaten does not support forhåndsfastsetting for personal taxpayers
    (ENK owners file in the ordinary assessment the following spring).
    """
    return (
        not is_enk(company) and company.wound_up_on is not None and company.wound_up_on.year == year
    )


def is_over(company: Company, year: int, today: date) -> bool:
    """Whether the income year has ended, so its skattemelding may be checked and filed."""
    return today > last_day(company, year)


@dataclass(frozen=True)
class Auditor:
    """What Enhetsregisteret, as the company page last fetched it, says about a revisor."""

    #: None when Myntos has no register answer for the company.
    has_auditor: bool | None
    name: str | None = None
    #: The register has deleted the company and lists no roles for it, so the
    #: person answers instead (``revisor`` in the check's body).
    deleted: bool = False
    #: The person's answer, for a deleted company.
    answered: bool = False
    #: Additional register facts carried along from the same snapshot for ENK defaults.
    municipality_number: str | None = None
    industry_code: str | None = None
    industry_description: str | None = None
    established_on: date | None = None


def _parse_iso_date(value: object) -> date | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _str_or_none(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


async def auditor(db: AsyncSession, company: Company, *, answer: bool | None = None) -> Auditor:
    """Whether the company has a revisor, from the register, or from ``answer`` when it cannot say.

    A deleted company's role list comes back empty (the register answers 404
    for it), which would read as "no revisor"; that is a guess, so it is
    ``None`` until the person answers.
    """
    snapshot = await ledger_service.get_register_snapshot(db, company=company)
    if snapshot is None:
        return Auditor(has_auditor=None)
    unit = snapshot.unit if isinstance(snapshot.unit, dict) else {}
    municipality_number = _str_or_none(unit.get("municipality_number"))
    industry_code = _str_or_none(unit.get("industry_code"))
    industry_description = _str_or_none(unit.get("industry_description"))
    established_on = _parse_iso_date(unit.get("established_on"))
    for role in snapshot.roles or []:
        if role.get("group") == _AUDITOR_GROUP and not role.get("resigned"):
            name = role.get("name")
            return Auditor(
                has_auditor=True,
                name=name if isinstance(name, str) else None,
                municipality_number=municipality_number,
                industry_code=industry_code,
                industry_description=industry_description,
                established_on=established_on,
            )
    if unit.get("deleted_on"):
        return Auditor(
            has_auditor=answer,
            deleted=True,
            answered=answer is not None,
            municipality_number=municipality_number,
            industry_code=industry_code,
            industry_description=industry_description,
            established_on=established_on,
        )
    return Auditor(
        has_auditor=False,
        municipality_number=municipality_number,
        industry_code=industry_code,
        industry_description=industry_description,
        established_on=established_on,
    )


def _auditor_findings(found: Auditor) -> list[Finding]:
    if found.deleted and found.has_auditor is None:
        return [
            merknad(
                "revisor_ukjent_slettet",
                "Selskapet er slettet fra Enhetsregisteret, som da ikke lenger viser hvem som "
                "hadde roller i det. Myntos vet derfor ikke om selskapet hadde revisor, og spør "
                "deg når du kontrollerer skattemeldingen.",
            )
        ]
    if found.has_auditor is None:
        return [
            feil(
                "revisor_ukjent",
                "Myntos vet ikke om selskapet har revisor. Hent opplysningene fra "
                "Enhetsregisteret under Selskap, så ser Myntos det der. Det avgjør om "
                "revisoren skal bekrefte næringsspesifikasjonen før Skatteetaten behandler den.",
            )
        ]
    if found.has_auditor and found.answered:
        return [
            merknad(
                "revisor_bekrefter",
                "Du har oppgitt at selskapet har revisor. Når du har sendt, må revisoren bekrefte "
                "næringsspesifikasjonen i Skatteetatens løsning før Skatteetaten behandler "
                "skattemeldingen.",
            )
        ]
    if found.has_auditor:
        return [
            merknad(
                "revisor_bekrefter",
                f"Enhetsregisteret oppgir {found.name or 'en revisor'} som revisor. Når du har "
                "sendt, må revisoren bekrefte næringsspesifikasjonen i Skatteetatens løsning "
                "før Skatteetaten behandler skattemeldingen.",
            )
        ]
    return []


async def _private_movements(
    db: AsyncSession, *, company: Company, year: int
) -> tuple[Decimal, Decimal]:
    """Pre-closing private withdrawals and cash injections on 2055/2060 for an ENK."""
    rows = await db.execute(
        select(
            Account.account_number,
            func.coalesce(func.sum(TransactionLine.debit), 0),
            func.coalesce(func.sum(TransactionLine.credit), 0),
        )
        .join(TransactionLine, TransactionLine.account_id == Account.id)
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Account.company_id == company.id,
            Account.account_number.in_(_PRIVATE_ACCOUNTS),
            Transaction.financial_year == year,
            Transaction.posted_at.is_not(None),
            Journal.journal_id.not_in((CLOSING_JOURNAL_ID, OPENING_JOURNAL_ID)),
        )
        .group_by(Account.account_number)
    )
    withdrawals = ZERO
    injections = ZERO
    for _, debit, credit in rows:
        net = Decimal(str(debit)) - Decimal(str(credit))
        if net > ZERO:
            withdrawals += net
        elif net < ZERO:
            injections += -net
    return withdrawals, injections


async def grunnlag(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    user: User,
    found: Auditor,
    schema_year: int | None = None,
) -> Grunnlag:
    """The year's figures from the books, as plain values."""
    financial_year = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id, FinancialYear.year == year
        )
    )
    if financial_year is None:
        raise FinancialYearNotFoundError(f"selskapet har ikke noe regnskapsår {year} i Myntos")
    snapshot = await saft_service.load(
        db,
        company=company,
        year=year,
        exported_by=user,
        software_version=__version__,
        created_at=utc_now(),
    )
    accounts = tuple(
        AccountFigures(
            number=account.account_id,
            name=account.description,
            category=account.grouping_category,
            code=account.grouping_code,
            opening=account.opening.net,
            closing=account.closing.net,
        )
        for account in snapshot.audit.accounts
    )
    private_withdrawals = ZERO
    private_injections = ZERO
    farm_count_totals: tuple[tuple[str, Decimal], ...] = ()
    jordbrukskonto_spec: JordbrukskontoSpec | None = None
    toemmerkonto_spec: ToemmerkontoSpec | None = None
    if is_enk(company):
        private_withdrawals, private_injections = await _private_movements(
            db, company=company, year=year
        )
        if landbruk.is_enabled(company):
            count = await buskap.year_count(db, company=company, year=year)
            if count is not None:
                farm_count_totals = tuple(
                    (item.naeringsspesifikasjon, item.closing)
                    for item in count.totals
                    if item.closing > ZERO
                )
            card_state = await skattekort.get_state(db, company=company, year=year)
            if card_state.saved:
                if card_state.jordbrukskonto.aktiv:
                    jk = card_state.jordbrukskonto
                    jordbrukskonto_spec = JordbrukskontoSpec(
                        driftsenhet=card_state.driftsenhet,
                        kommunenummer=card_state.kommunenummer,
                        opening=jk.inngaaende_saldo,
                        transferred=jk.overfoert_fra_drift,
                        rate_percent=jk.valgt_sats,
                        basis=jk.grunnlag,
                        income=jk.inntektsfoering,
                        deduction=jk.fradragsfoering,
                        closing=jk.utgaaende_saldo,
                    )
                if card_state.toemmerkonto.aktiv:
                    tk = card_state.toemmerkonto
                    toemmerkonto_spec = ToemmerkontoSpec(
                        driftsenhet=card_state.driftsenhet,
                        opening=tk.inngaaende_saldo,
                        transferred=tk.overfoert_fra_skogbruk,
                        rate_percent=tk.valgt_sats,
                        basis=tk.grunnlag,
                        income=tk.inntektsfoering,
                        deduction=tk.fradragsfoering,
                        closing=tk.utgaaende_saldo,
                    )
    fritaksmetoden_summary: FritaksmetodenSummary | None = None
    if not is_enk(company):
        securities = await verdipapirer_service.list_securities(db, company=company)
        if securities:
            fritaksmetoden_summary = verdipapirer_service.summarize_fritaksmetoden(
                securities, year=year
            )
    saved_grunnlag = await get_grunnlag_row(db, company=company, year=year)
    temp_diffs = _decode_temp_diffs(
        saved_grunnlag.midlertidige_forskjeller if saved_grunnlag else []
    )
    opening_equity_override = (
        saved_grunnlag.inngaaende_egenkapital_overstyring if saved_grunnlag is not None else None
    )
    return Grunnlag(
        year=year,
        start=financial_year.start_date,
        end=financial_year.end_date,
        organisation_form=company.organisation_form,
        year_closed=financial_year.closed_at is not None,
        has_auditor=bool(found.has_auditor),
        accounts=accounts,
        saldo=await saldo_module.specification(db, company=company, year=year),
        wound_up=is_final(company, year),
        private_withdrawals=private_withdrawals,
        private_injections=private_injections,
        farm_count_totals=farm_count_totals,
        jordbrukskonto=jordbrukskonto_spec,
        toemmerkonto=toemmerkonto_spec,
        fritaksmetoden=fritaksmetoden_summary,
        temporary_differences=temp_diffs,
        opening_equity_override=opening_equity_override,
        schema_year=schema_year,
    )


@dataclass(frozen=True)
class Prepared:
    """A year's næringsspesifikasjon as the books have it now, and everything said about it."""

    nsp: Naeringsspesifikasjon
    auditor: Auditor
    #: The builder's findings, the revisor's, the formue's, and (for ENK) personinntekt's.
    findings: tuple[Finding, ...]
    formue: upersonlig.Formue
    accounts: tuple[AccountFigures, ...] = ()
    personinntekt: personlig.Personinntekt | None = None
    naeringstype_forslag: str | None = None
    kommunenummer_forslag: str | None = None
    naeringsbeskrivelse_forslag: str | None = None
    antall_maaneder_forslag: int | None = None
    andel_innehaver_forslag: Decimal | None = None
    farm_tax_card: skattekort.FarmTaxCardState | None = None
    formue_valuations: tuple[FormueValuation, ...] = ()
    fritaksmetoden: FritaksmetodenSummary | None = None
    raw: Grunnlag | None = None
    fremfoert_underskudd: Decimal | None = None
    opening_equity_override: Decimal | None = None
    prior_import_source: dict[str, Any] = field(default_factory=dict)

    @property
    def blocked(self) -> bool:
        return any(finding.severity is Severity.FEIL for finding in self.findings)


async def prepare(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    user: User,
    auditor_answer: bool | None = None,
    enk_answers: personlig.EnkAnswers | None = None,
    schema_year: int | None = None,
) -> Prepared:
    target_schema_year = (
        schema_year if schema_year is not None else default_schema_year(year, company=company)
    )
    if target_schema_year not in supported_years():
        require_supported(target_schema_year)
    found = await auditor(db, company, answer=auditor_answer)
    raw = await grunnlag(
        db,
        company=company,
        year=year,
        user=user,
        found=found,
        schema_year=target_schema_year,
    )
    nsp = build(raw)
    saved_grunnlag = await get_grunnlag_row(db, company=company, year=year)
    fremfoert_underskudd = (
        saved_grunnlag.fremfoert_underskudd if saved_grunnlag is not None else None
    )
    opening_equity_override = (
        saved_grunnlag.inngaaende_egenkapital_overstyring if saved_grunnlag is not None else None
    )
    prior_import_source = (
        dict(saved_grunnlag.source_info or {}) if saved_grunnlag is not None else {}
    )
    valuations = await verdipapirer_service.list_formue_valuations(
        db, company=company, tax_year=year
    )
    formue_entries = verdipapirer_service.to_formue_entries(valuations)
    if nsp.is_enk:
        naeringstype_forslag = personlig.suggest_naeringstype(
            industry_code=found.industry_code, landbruk_enabled=landbruk.is_enabled(company)
        )
        kommunenummer_forslag = (
            found.municipality_number
            if found.municipality_number
            and len(found.municipality_number) == 4
            and found.municipality_number.isdigit()
            else None
        )
        naeringsbeskrivelse_forslag = (found.industry_description or company.name or "").strip()[
            :255
        ] or None
        antall_maaneder_forslag = (
            13 - found.established_on.month
            if found.established_on is not None and found.established_on.year == year
            else personlig.DEFAULT_MONTHS
        )
        farm_card = (
            await skattekort.get_state(db, company=company, year=year)
            if landbruk.is_enabled(company)
            else None
        )
        andel_innehaver_forslag = (
            farm_card.jordbruksfradrag.innehaver_andel_prosent
            if farm_card is not None and farm_card.saved
            else personlig.DEFAULT_OWNER_SHARE
        )
        effective = enk_answers or personlig.EnkAnswers(
            naeringstype=naeringstype_forslag,
            kommunenummer=(
                (farm_card.kommunenummer if farm_card is not None and farm_card.saved else None)
                or kommunenummer_forslag
            ),
            naeringsbeskrivelse=naeringsbeskrivelse_forslag,
            antall_maaneder=antall_maaneder_forslag,
            andel_innehaver=andel_innehaver_forslag,
        )
        formue_values, formue_findings = personlig.formue(nsp, valuations=formue_entries)
        pi, pi_findings = personlig.compute_personinntekt(
            nsp, accounts=raw.accounts, answers=effective
        )
        return Prepared(
            nsp=nsp,
            auditor=found,
            findings=(*nsp.findings, *_auditor_findings(found), *formue_findings, *pi_findings),
            formue=formue_values,
            accounts=raw.accounts,
            personinntekt=pi,
            naeringstype_forslag=naeringstype_forslag,
            kommunenummer_forslag=effective.kommunenummer,
            naeringsbeskrivelse_forslag=naeringsbeskrivelse_forslag,
            antall_maaneder_forslag=antall_maaneder_forslag,
            andel_innehaver_forslag=andel_innehaver_forslag,
            farm_tax_card=farm_card,
            formue_valuations=tuple(valuations),
            fritaksmetoden=raw.fritaksmetoden,
            raw=raw,
            fremfoert_underskudd=fremfoert_underskudd,
            opening_equity_override=opening_equity_override,
            prior_import_source=prior_import_source,
        )
    formue_values, formue_findings = upersonlig.formue(nsp, valuations=formue_entries)
    return Prepared(
        nsp=nsp,
        auditor=found,
        findings=(*nsp.findings, *_auditor_findings(found), *formue_findings),
        formue=formue_values,
        accounts=raw.accounts,
        formue_valuations=tuple(valuations),
        fritaksmetoden=raw.fritaksmetoden,
        raw=raw,
        fremfoert_underskudd=fremfoert_underskudd,
        opening_equity_override=opening_equity_override,
        prior_import_source=prior_import_source,
    )


def rebuild_for_schema_year(prepared: Prepared, *, schema_year: int) -> Prepared:
    """Rebuild an AS ``Prepared`` against ``schema_year`` without re-querying the database.

    Used when Skatteetaten serves a forhåndsfastsetting in ``fjoraaretsSkattemelding``
    (``schema_year = year - 1``) after previewing against ``year``, and when
    computing ``matches_books`` for a stored filing validated in an earlier
    schema year.
    """
    if prepared.nsp.effective_schema_year == schema_year:
        return prepared
    if prepared.raw is None or prepared.nsp.is_enk:
        raise ValueError("cannot rebuild næringsspesifikasjon for another schema year")
    rebuilt_raw = replace(prepared.raw, schema_year=schema_year)
    nsp = build(rebuilt_raw)
    formue_entries = verdipapirer_service.to_formue_entries(prepared.formue_valuations)
    formue_values, formue_findings = upersonlig.formue(nsp, valuations=formue_entries)
    return replace(
        prepared,
        nsp=nsp,
        findings=(*nsp.findings, *_auditor_findings(prepared.auditor), *formue_findings),
        formue=formue_values,
        raw=rebuilt_raw,
    )


def naeringsspesifikasjon_xml(
    nsp: Naeringsspesifikasjon,
    *,
    partsnummer: int,
    enk_details: EnkDocumentDetails | None = None,
    schema_year: int | None = None,
) -> bytes:
    target_schema_year = schema_year if schema_year is not None else nsp.effective_schema_year
    return xmlwriter.write(
        schema.naeringsspesifikasjon(target_schema_year),
        document(nsp, partsreferanse=partsnummer, enk_details=enk_details),
    )


def content_hash(nsp_xml: bytes) -> str:
    """SHA-256 of the næringsspesifikasjon, which carries no timestamp or reference."""
    return hashlib.sha256(nsp_xml).hexdigest()


# --- Filings ------------------------------------------------------------------------------


async def filings_for(db: AsyncSession, company: Company, year: int) -> list[SkattemeldingFiling]:
    """The year's filings, newest first."""
    return list(
        await db.scalars(
            select(SkattemeldingFiling)
            .where(SkattemeldingFiling.company_id == company.id, SkattemeldingFiling.year == year)
            .options(selectinload(SkattemeldingFiling.documents))
            .order_by(SkattemeldingFiling.id.desc())
        )
    )


def latest_filed(filings: Sequence[SkattemeldingFiling]) -> SkattemeldingFiling | None:
    """The newest filing that was sent, which is the one Skatteetaten holds."""
    return next(
        (f for f in filings if SkattemeldingStatus(f.status).is_filed),
        None,
    )


async def get_filing(
    db: AsyncSession, company: Company, filing_id: int, *, lock: bool = False
) -> SkattemeldingFiling:
    """One filing, through its company. ``lock`` for the reason MVA's ``get_filing`` gives."""
    query = (
        select(SkattemeldingFiling)
        .where(SkattemeldingFiling.id == filing_id, SkattemeldingFiling.company_id == company.id)
        .options(selectinload(SkattemeldingFiling.documents))
    )
    if lock:
        query = query.with_for_update(of=SkattemeldingFiling)
    filing = await db.scalar(query)
    if filing is None:
        raise SkattemeldingFilingNotFoundError("finner ikke skattemeldingen")
    return filing


def answers_json(
    answers: upersonlig.Answers,
    *,
    forhaandsfastsetting: bool,
    schema_year: int | None = None,
    forhaandsfastsetting_format: str | None = None,
) -> dict[str, Any]:
    """What the person said, and what kind of melding it went into, as the filing keeps it."""
    stored: dict[str, Any] = {
        "ytelser_til_aksjonaerer": answers.benefits_with_shareholders,
        "fullt_avviklet": answers.wound_up,
        "likvidasjonsvederlag": answers.liquidation_payout,
        "forhaandsfastsetting": forhaandsfastsetting,
        "innsendingstype": Innsendingstype.KOMPLETT.value,
    }
    if schema_year is not None:
        stored["skjema_aar"] = schema_year
    if forhaandsfastsetting_format is not None:
        stored["forhaandsfastsetting_format"] = forhaandsfastsetting_format
    return stored


def schema_year_from(stored: dict[str, Any], *, default: int) -> int:
    """The schema year recorded on a filing's answers, or ``default`` for older rows."""
    raw = stored.get("skjema_aar")
    return raw if isinstance(raw, int) and not isinstance(raw, bool) else default


def enk_answers_json(answers: personlig.EnkAnswers) -> dict[str, Any]:
    """What the ENK owner chose at the check. Never stores fødselsnummer."""
    return {
        "naeringstype": answers.naeringstype,
        "kommunenummer": answers.kommunenummer,
        "naeringsbeskrivelse": answers.naeringsbeskrivelse,
        "innsendingstype": answers.innsendingstype.value,
        "antall_maaneder": answers.antall_maaneder,
        "andel_innehaver": str(answers.andel_innehaver),
    }


def enk_answers_from(stored: dict[str, Any]) -> personlig.EnkAnswers:
    raw_type = stored.get("innsendingstype")
    try:
        innsendingstype = (
            Innsendingstype(raw_type)
            if isinstance(raw_type, str)
            else Innsendingstype.IKKE_KOMPLETT
        )
    except ValueError:
        innsendingstype = Innsendingstype.IKKE_KOMPLETT
    raw_share = stored.get("andel_innehaver")
    try:
        share = Decimal(str(raw_share)) if raw_share is not None else personlig.DEFAULT_OWNER_SHARE
    except InvalidOperation:
        share = personlig.DEFAULT_OWNER_SHARE
    raw_months = stored.get("antall_maaneder")
    months = (
        raw_months
        if isinstance(raw_months, int) and 1 <= raw_months <= 12
        else personlig.DEFAULT_MONTHS
    )
    raw_naering = stored.get("naeringstype")
    naeringstype = (
        raw_naering
        if isinstance(raw_naering, str) and raw_naering
        else personlig.DEFAULT_NAERINGSTYPE
    )
    raw_kommune = stored.get("kommunenummer")
    kommunenummer = raw_kommune if isinstance(raw_kommune, str) and raw_kommune else None
    raw_desc = stored.get("naeringsbeskrivelse")
    naeringsbeskrivelse = raw_desc if isinstance(raw_desc, str) and raw_desc else None
    return personlig.EnkAnswers(
        naeringstype=naeringstype,
        kommunenummer=kommunenummer,
        naeringsbeskrivelse=naeringsbeskrivelse,
        innsendingstype=innsendingstype,
        antall_maaneder=months,
        andel_innehaver=share,
    )


def payout_from(stored: dict[str, Any]) -> int | None:
    """The payout the person stated, from a filing's answers; None before there was one."""
    payout = stored.get("likvidasjonsvederlag")
    return payout if isinstance(payout, int) else None


def answers_from(stored: dict[str, Any]) -> upersonlig.Answers:
    return upersonlig.Answers(
        benefits_with_shareholders=bool(stored["ytelser_til_aksjonaerer"]),
        wound_up=bool(stored.get("fullt_avviklet")),
        liquidation_payout=payout_from(stored),
    )


async def record_validation(
    db: AsyncSession,
    *,
    company: Company,
    prepared: Prepared,
    melding: FetchedMelding,
    partsnummer: int,
    answers: upersonlig.Answers | personlig.EnkAnswers,
    nsp_xml: bytes,
    request_xml: bytes,
    validation_xml: bytes,
    result: Validering,
    user_id: int | None,
    forhaandsfastsetting: bool = False,
    schema_year: int | None = None,
    forhaandsfastsetting_format: str | None = None,
) -> SkattemeldingFiling:
    nsp = prepared.nsp
    stored_answers = (
        enk_answers_json(answers)
        if isinstance(answers, personlig.EnkAnswers)
        else answers_json(
            answers,
            forhaandsfastsetting=forhaandsfastsetting,
            schema_year=schema_year if schema_year is not None else nsp.effective_schema_year,
            forhaandsfastsetting_format=forhaandsfastsetting_format,
        )
    )
    filing = SkattemeldingFiling(
        company_id=company.id,
        year=nsp.year,
        status=(
            SkattemeldingStatus.VALIDERT if result.accepted else SkattemeldingStatus.AVVIST
        ).value,
        melding_id=melding.id[:64],
        partsnummer=partsnummer,
        request_xml=request_xml.decode("utf-8"),
        content_hash=content_hash(nsp_xml),
        answers=stored_answers,
        has_auditor=bool(prepared.auditor.has_auditor),
        aarsresultat=nsp.result,
        skattemessig_resultat=nsp.taxable_result,
        beregnet_skatt=result.computed_tax,
        findings=[
            {"severity": f.severity.value, "code": f.code, "message": f.message}
            for f in prepared.findings
        ],
        validation_status=result.result[:64],
        validation_xml=validation_xml.decode("utf-8", errors="replace"),
        validated_at=utc_now(),
        created_by_user_id=user_id,
        documents=[],
    )
    db.add(filing)
    await db.flush()
    return filing


async def record_document(
    db: AsyncSession,
    filing: SkattemeldingFiling,
    *,
    data_type: str,
    filename: str,
    content_type: str,
    content: bytes,
    storage_key: str,
) -> SkattemeldingFilingDocument:
    stored = SkattemeldingFilingDocument(
        filing_id=filing.id,
        data_type=data_type,
        filename=filename,
        content_type=content_type,
        byte_size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        storage_key=storage_key,
        fetched_at=utc_now(),
    )
    filing.documents.append(stored)
    await db.flush()
    return stored


# --- User PDF attachments (skattemelding-vedlegg) ---------------------------------


async def list_attachments(
    db: AsyncSession, *, company: Company, year: int
) -> list[SkattemeldingAttachment]:
    return list(
        await db.scalars(
            select(SkattemeldingAttachment)
            .where(
                SkattemeldingAttachment.company_id == company.id,
                SkattemeldingAttachment.year == year,
            )
            .order_by(SkattemeldingAttachment.id)
        )
    )


async def get_attachment(
    db: AsyncSession, *, company: Company, year: int, attachment_id: int
) -> SkattemeldingAttachment:
    row = await db.scalar(
        select(SkattemeldingAttachment).where(
            SkattemeldingAttachment.id == attachment_id,
            SkattemeldingAttachment.company_id == company.id,
            SkattemeldingAttachment.year == year,
        )
    )
    if row is None:
        raise SkattemeldingAttachmentNotFoundError("finner ikke vedlegget til skattemeldingen")
    return row


async def create_attachment(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    filename: str,
    content_type: str,
    content: bytes,
    storage_key: str,
    user_id: int | None,
    bilag_attachment_id: int | None = None,
) -> SkattemeldingAttachment:
    row = SkattemeldingAttachment(
        company_id=company.id,
        year=year,
        bilag_attachment_id=bilag_attachment_id,
        filename=filename[:255],
        content_type=content_type[:128],
        byte_size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        storage_key=storage_key,
        created_by_user_id=user_id,
    )
    db.add(row)
    await db.flush()
    return row


async def delete_attachment(
    db: AsyncSession, *, company: Company, year: int, attachment_id: int
) -> SkattemeldingAttachment:
    row = await get_attachment(db, company=company, year=year, attachment_id=attachment_id)
    await db.delete(row)
    await db.flush()
    return row


# --- Asynchronous validation jobs (>10 MB) ----------------------------------------


async def create_validation_job(
    db: AsyncSession,
    *,
    company: Company,
    prepared: Prepared,
    melding: FetchedMelding,
    partsnummer: int,
    answers: upersonlig.Answers | personlig.EnkAnswers,
    nsp_xml: bytes,
    request_xml: bytes,
    job_id: str,
    status_value: str,
    user_id: int | None,
    forhaandsfastsetting: bool = False,
    schema_year: int | None = None,
    forhaandsfastsetting_format: str | None = None,
) -> SkattemeldingValidationJob:
    nsp = prepared.nsp
    stored_answers = (
        enk_answers_json(answers)
        if isinstance(answers, personlig.EnkAnswers)
        else answers_json(
            answers,
            forhaandsfastsetting=forhaandsfastsetting,
            schema_year=schema_year if schema_year is not None else nsp.effective_schema_year,
            forhaandsfastsetting_format=forhaandsfastsetting_format,
        )
    )
    job = SkattemeldingValidationJob(
        company_id=company.id,
        year=nsp.year,
        job_id=job_id[:128],
        status=status_value[:32],
        melding_id=melding.id[:64],
        partsnummer=partsnummer,
        request_xml=request_xml.decode("utf-8"),
        content_hash=content_hash(nsp_xml),
        answers=stored_answers,
        has_auditor=bool(prepared.auditor.has_auditor),
        forhaandsfastsetting=forhaandsfastsetting,
        aarsresultat=nsp.result,
        skattemessig_resultat=nsp.taxable_result,
        findings=[
            {"severity": f.severity.value, "code": f.code, "message": f.message}
            for f in prepared.findings
        ],
        created_by_user_id=user_id,
    )
    db.add(job)
    await db.flush()
    return job


async def get_validation_job(
    db: AsyncSession, *, company: Company, year: int, job_id: str
) -> SkattemeldingValidationJob:
    job = await db.scalar(
        select(SkattemeldingValidationJob).where(
            SkattemeldingValidationJob.company_id == company.id,
            SkattemeldingValidationJob.year == year,
            SkattemeldingValidationJob.job_id == job_id,
        )
    )
    if job is None:
        raise SkattemeldingValidationJobNotFoundError("finner ikke den asynkrone valideringsjobben")
    return job


async def record_validation_from_job(
    db: AsyncSession,
    *,
    job: SkattemeldingValidationJob,
    validation_xml: bytes,
    result: Validering,
) -> SkattemeldingFiling:
    filing = SkattemeldingFiling(
        company_id=job.company_id,
        year=job.year,
        status=(
            SkattemeldingStatus.VALIDERT if result.accepted else SkattemeldingStatus.AVVIST
        ).value,
        melding_id=job.melding_id,
        partsnummer=job.partsnummer,
        request_xml=job.request_xml,
        content_hash=job.content_hash,
        answers=job.answers,
        has_auditor=job.has_auditor,
        aarsresultat=job.aarsresultat,
        skattemessig_resultat=job.skattemessig_resultat,
        beregnet_skatt=result.computed_tax,
        findings=job.findings,
        validation_status=result.result[:64],
        validation_xml=validation_xml.decode("utf-8", errors="replace"),
        validated_at=utc_now(),
        created_by_user_id=job.created_by_user_id,
        documents=[],
    )
    db.add(filing)
    await db.flush()
    job.filing_id = filing.id
    job.status = "completed"
    job.error = None
    job.updated_at = utc_now()
    await db.flush()
    return filing


# --- Prior-year carry-forward values (SkattemeldingGrunnlag) ----------------------

_SALDO_DEFAULT_ACCOUNTS: dict[str, tuple[str, ...]] = {
    "a": ("1280", "1250", "1200"),
    "b": ("1080", "1000"),
    "c": ("1230", "1238", "1200"),
    "c2": ("1238", "1230", "1200"),
    "d": ("1200", "1205", "1250", "1280"),
    "j": ("1120", "1100", "1105"),
}


def _opt_decimal(raw: Any) -> Decimal | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, Decimal):
        return raw.quantize(Decimal("0.01"))
    try:
        return Decimal(str(raw).replace(" ", "").replace(",", ".")).quantize(Decimal("0.01"))
    except InvalidOperation as err:
        raise InvalidSkattemeldingImportError(f"ugyldig beløp: {raw!r}") from err


def _decode_temp_diffs(
    raw_items: list[dict[str, Any]] | None,
) -> tuple[TemporaryDifferenceInput, ...]:
    out: list[TemporaryDifferenceInput] = []
    for entry in raw_items or ():
        if not isinstance(entry, dict):
            continue
        ftype = str(entry.get("type") or "").strip()
        if not ftype:
            continue
        try:
            regn = _opt_decimal(entry.get("regnskapsmessig"))
            skatt = _opt_decimal(entry.get("skattemessig"))
            regn_prev = _opt_decimal(entry.get("regnskapsmessig_forrige"))
            skatt_prev = _opt_decimal(entry.get("skattemessig_forrige"))
        except InvalidSkattemeldingImportError:
            continue
        besk = str(entry.get("beskrivelse") or "").strip()[:255] or None
        out.append(
            TemporaryDifferenceInput(
                type=ftype,
                regnskapsmessig=regn,
                skattemessig=skatt,
                regnskapsmessig_forrige=regn_prev,
                skattemessig_forrige=skatt_prev,
                beskrivelse=besk,
            )
        )
    return tuple(out)


def _encode_temp_diffs(
    items: Sequence[TemporaryDifferenceInput],
    *,
    code_year: int,
) -> list[dict[str, Any]]:
    valid_types = codes.by_code(code_year, codes.TEMPORARY_DIFFERENCE)
    encoded: list[dict[str, Any]] = []
    for item in items:
        ftype = item.type.strip()
        if ftype not in valid_types:
            raise InvalidSkattemeldingImportError(
                f"Ukjent midlertidig forskjellstype «{ftype}» for {code_year}."
            )
        encoded.append(
            {
                "type": ftype,
                "regnskapsmessig": (
                    str(item.regnskapsmessig.quantize(Decimal("0.01")))
                    if item.regnskapsmessig is not None
                    else None
                ),
                "skattemessig": (
                    str(item.skattemessig.quantize(Decimal("0.01")))
                    if item.skattemessig is not None
                    else None
                ),
                "regnskapsmessig_forrige": (
                    str(item.regnskapsmessig_forrige.quantize(Decimal("0.01")))
                    if item.regnskapsmessig_forrige is not None
                    else None
                ),
                "skattemessig_forrige": (
                    str(item.skattemessig_forrige.quantize(Decimal("0.01")))
                    if item.skattemessig_forrige is not None
                    else None
                ),
                "beskrivelse": (item.beskrivelse or "").strip()[:255] or None,
            }
        )
    return encoded


async def get_grunnlag_row(
    db: AsyncSession, *, company: Company, year: int
) -> SkattemeldingGrunnlag | None:
    row: SkattemeldingGrunnlag | None = await db.scalar(
        select(SkattemeldingGrunnlag).where(
            SkattemeldingGrunnlag.company_id == company.id,
            SkattemeldingGrunnlag.year == year,
        )
    )
    return row


async def upsert_grunnlag(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    user_id: int | None,
    fremfoert_underskudd: Decimal | None = None,
    set_fremfoert_underskudd: bool = False,
    midlertidige_forskjeller: Sequence[TemporaryDifferenceInput] | None = None,
    inngaaende_egenkapital_overstyring: Decimal | None = None,
    set_inngaaende_egenkapital: bool = False,
    source_info: dict[str, Any] | None = None,
) -> SkattemeldingGrunnlag:
    """Create or update prior-year carry-forward values for ``company`` and ``year``."""
    require_supported(year, company=company)
    code_year = default_schema_year(year, company=company)
    row = await get_grunnlag_row(db, company=company, year=year)
    if row is None:
        row = SkattemeldingGrunnlag(company_id=company.id, year=year)
        db.add(row)

    if set_fremfoert_underskudd:
        if fremfoert_underskudd is not None and fremfoert_underskudd < ZERO:
            raise InvalidSkattemeldingImportError(
                "Fremførbart underskudd fra tidligere år kan ikke være negativt."
            )
        row.fremfoert_underskudd = (
            fremfoert_underskudd.quantize(Decimal("0.01"))
            if fremfoert_underskudd is not None
            else None
        )

    if midlertidige_forskjeller is not None:
        row.midlertidige_forskjeller = _encode_temp_diffs(
            midlertidige_forskjeller, code_year=code_year
        )

    if set_inngaaende_egenkapital:
        row.inngaaende_egenkapital_overstyring = (
            inngaaende_egenkapital_overstyring.quantize(Decimal("0.01"))
            if inngaaende_egenkapital_overstyring is not None
            else None
        )

    if source_info is not None:
        row.source_info = dict(source_info)

    row.updated_by_user_id = user_id
    row.updated_at = utc_now()
    await db.flush()
    return row


async def _pick_asset_account(db: AsyncSession, company: Company, saldogruppe: str) -> str | None:
    preferred = _SALDO_DEFAULT_ACCOUNTS.get(saldogruppe, ())
    accounts = list(
        await db.scalars(
            select(Account).where(
                Account.company_id == company.id,
                Account.is_active.is_(True),
                Account.account_type == AccountType.EIENDEL,
            )
        )
    )
    by_number = {a.account_number: a for a in accounts}
    for cand in preferred:
        if cand in by_number:
            return cand
    # Fall back to any active 1000-1299 fixed-asset account in the company's chart.
    for acc in sorted(accounts, key=lambda a: a.account_number):
        if acc.account_number[:2] in ("10", "11", "12"):
            return acc.account_number
    return None


async def apply_prior_year_import(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    user_id: int | None,
    imported: ImportedSkattemeldingPrior,
) -> tuple[SkattemeldingGrunnlag, list[str], int]:
    """Persist imported prior-year skattemelding values into SkattemeldingGrunnlag and register.

    Returns ``(row, notes, saldi_imported_count)``.
    """
    require_supported(year, company=company)
    code_year = default_schema_year(year, company=company)
    valid_temp_types = codes.by_code(code_year, codes.TEMPORARY_DIFFERENCE)

    notes = list(imported.notes)
    filtered_temp: list[TemporaryDifferenceInput] = []
    skipped_temp: list[str] = []
    for td in imported.midlertidige_forskjeller:
        if td.type in valid_temp_types:
            filtered_temp.append(
                TemporaryDifferenceInput(
                    type=td.type,
                    regnskapsmessig=td.regnskapsmessig,
                    skattemessig=td.skattemessig,
                    regnskapsmessig_forrige=td.regnskapsmessig_forrige,
                    skattemessig_forrige=td.skattemessig_forrige,
                    beskrivelse=td.beskrivelse,
                )
            )
        else:
            skipped_temp.append(td.type)
    if skipped_temp:
        notes.append(
            "Følgende midlertidige forskjellstyper finnes ikke i kodelisten for "
            f"{code_year} og ble hoppet over: {', '.join(skipped_temp)}."
        )

    # Try importing collective saldogrupper (a, b, c, c2, d, j) + GTK into anleggsregister.
    opening_rows: list[anlegg_register.OpeningInput] = []
    individual_notes: list[str] = []
    for item in imported.saldi:
        if item.saldogruppe in anlegg_register.OPENING_GROUPS:
            acc_no = await _pick_asset_account(db, company, item.saldogruppe)
            if acc_no is None:
                notes.append(
                    f"Saldogruppe {item.saldogruppe} ({item.opening_value} kr) kunne ikke "
                    "legges i anleggsregisteret fordi selskapet mangler aktiv anleggskonto."
                )
                continue
            opening_rows.append(
                anlegg_register.OpeningInput(
                    saldogruppe=item.saldogruppe,
                    account_number=acc_no,
                    amount=item.opening_value,
                )
            )
        else:
            individual_notes.append(
                f"Saldogruppe {item.saldogruppe} ({item.label}: {item.opening_value} kr)"
            )
    if imported.gevinst_og_tapskonto is not None and imported.gevinst_og_tapskonto != ZERO:
        opening_rows.append(
            anlegg_register.OpeningInput(
                saldogruppe=saldo_module.GTK,
                account_number=None,
                amount=imported.gevinst_og_tapskonto,
            )
        )

    saldi_imported = 0
    if opening_rows:
        try:
            await anlegg_register.set_openings(
                db,
                company=company,
                year=year,
                rows=opening_rows,
                created_by_user_id=user_id,
            )
            saldi_imported = len(opening_rows)
            notes.append(
                f"Overførte {saldi_imported} inngående saldo(er) til anleggsregisteret for {year}."
            )
        except AnleggError as err:
            notes.append(
                f"Inngående saldogrupper kunne ikke lagres i anleggsregisteret for {year}: {err}"
            )

    if individual_notes:
        notes.append(
            "Enkeltdriftsmidler i gruppe e-i registreres per objekt under Anleggsmidler med "
            "inngående verdi: " + "; ".join(individual_notes) + "."
        )

    source_info = {
        "source": imported.source,
        "source_year": imported.source_year,
        "imported_at": utc_now().isoformat(),
        "saldi_imported": saldi_imported,
        "temp_diffs_imported": len(filtered_temp),
    }

    row = await upsert_grunnlag(
        db,
        company=company,
        year=year,
        user_id=user_id,
        fremfoert_underskudd=imported.fremfoert_underskudd,
        set_fremfoert_underskudd=imported.fremfoert_underskudd is not None,
        midlertidige_forskjeller=filtered_temp if imported.midlertidige_forskjeller else None,
        inngaaende_egenkapital_overstyring=imported.inngaaende_egenkapital,
        set_inngaaende_egenkapital=imported.inngaaende_egenkapital is not None,
        source_info=source_info,
    )
    return row, notes, saldi_imported
