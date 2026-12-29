"""Import and synchronize historical VAT returns (MVA-melding) from Altinn / Skatteetaten.

Companies moving to Myntos mid-year (or verifying historical filings) need two
complementary workflows:

1. **Live sync from Altinn / Skatteetaten** (:func:`sync_mva_from_altinn`):
   combines Skatteetaten's ``mvameldinginnsendingstatus`` API, optional
   ``skatteetaten:mvamelding`` filed-return retrieval (for exact assessed VAT
   and lines), and Altinn Dialogporten (``digdir:dialogporten``) MVA receipts
   when available. Compares every term of a year against Myntos's ledger and,
   when confirmed (``dry_run=False``), records submitted past terms as
   «Sendt fra et annet program» (:mod:`myntos.domain.mva.elsewhere`) without
   ever double-marking or overwriting Myntos's own filings.
2. **XML file import** (:func:`import_mva_xml`):
   parses a standard Skatteetaten ``mvaMeldingDto`` XML file downloaded from
   Altinn (works even without Maskinporten or an Altinn systembruker), enforces
   strict ``orgnr`` company isolation and XXE-safe Expat parsing, produces a
   line-by-line comparison per SAF-T VAT code against Myntos's ledger, and
   optionally records the term as «Sendt fra et annet program» with the exact
   filed ``fastsattMerverdiavgift``.

All monetary amounts are exact :class:`~decimal.Decimal`. Nothing here commits;
callers control the transaction boundary.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.core.clock import oslo_today
from myntos.core.config import Settings, get_settings
from myntos.db.session import release_db_before_io
from myntos.domain.altinn import dialoger
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.mva import elsewhere, service
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva._altinn_dialogs import _DialogMvaReceipt
from myntos.domain.mva._altinn_dialogs import (
    _extract_dialog_termin_index as _extract_dialog_termin_index,
)
from myntos.domain.mva._altinn_dialogs import (
    _extract_mva_receipts_from_dialogs as _extract_mva_receipts_from_dialogs,
)
from myntos.domain.mva._altinn_xml import _MONTH_NAMES, _ORE, _QUARTER_NAMES, _TWO_MONTH_NAMES
from myntos.domain.mva._altinn_xml import (
    MAX_MVA_XML_BYTES as MAX_MVA_XML_BYTES,
)
from myntos.domain.mva._altinn_xml import (
    LineComparison as LineComparison,
)
from myntos.domain.mva._altinn_xml import (
    ReturnComparison as ReturnComparison,
)
from myntos.domain.mva._altinn_xml import (
    _parse_xml_safe as _parse_xml_safe,
)
from myntos.domain.mva._altinn_xml import (
    compare_return_with_ledger as compare_return_with_ledger,
)
from myntos.domain.mva._altinn_xml import (
    parse_mva_melding_xml as parse_mva_melding_xml,
)
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.errors import (
    AlreadyFiledError,
    FiledElsewhereError,
    InvalidFilingDateError,
    InvalidPeriodError,
    MeldingNotBuildableError,
    NotVatRegisteredError,
    PeriodNotOverError,
)
from myntos.domain.mva.melding import Melding
from myntos.domain.mva.models import FilingStatus
from myntos.domain.mva.periods import PeriodType, Termin, parse_period_type
from myntos.integrations.skatteetaten import mva_lookup
from myntos.integrations.skatteetaten.mva_lookup import (
    FiledMvaReturn,
    MvaTermSubmissionStatus,
)

logger = logging.getLogger(__name__)

SyncAction = Literal[
    "allerede_i_myntos",
    "klar_for_merking",
    "ikke_levert",
    "ikke_utlopt",
]

TokenFetcher = Callable[[AsyncSession, Company, str], Awaitable[str]]


# --- Dataclasses -----------------------------------------------------------------


@dataclass(frozen=True)
class AltinnSyncTermRow:
    """One term's reconciliation state between Altinn/Skatteetaten and Myntos."""

    year: int
    termin: int
    label: str
    start: date
    end: date
    deadline: date
    altinn_status: str | None
    altinn_filed_on: date | None
    altinn_reference: str | None
    altinn_amount: Decimal | None
    myntos_status: str | None
    ledger_amount: Decimal
    difference: Decimal | None
    agrees: bool | None
    action: SyncAction
    marked: bool
    filing_id: int | None


@dataclass(frozen=True)
class AltinnMvaSyncResult:
    """Result of synchronizing one year's MVA terms from Altinn / Skatteetaten."""

    year: int
    naering: str
    dry_run: bool
    sources_used: tuple[str, ...]
    notice: str | None
    ready_to_mark_count: int
    marked_count: int
    already_closed_count: int
    open_count: int
    terms: tuple[AltinnSyncTermRow, ...]


@dataclass(frozen=True)
class XmlMvaImportResult:
    """Result of previewing or recording an uploaded ``mvaMeldingDto`` XML return."""

    dry_run: bool
    filed_return: FiledMvaReturn
    comparison: ReturnComparison
    filed_on: date
    already_closed: bool
    already_filed_in_myntos: bool
    already_marked_elsewhere: bool
    marked: bool
    filing_id: int | None


# --- Live Altinn / Skatteetaten sync ---------------------------------------------


async def default_token_fetcher(db: AsyncSession, company: Company, scope: str) -> str:
    sysuser = await systemuser_service.approved_for_company(db, company)
    external_ref = sysuser.external_ref if sysuser is not None else None
    orgnr = company.orgnr
    await release_db_before_io(db)
    provider = get_token_provider()
    if external_ref is not None:
        return await provider.get_access_token(
            [scope], systemuser_org=orgnr, external_ref=external_ref
        )
    return await provider.get_access_token([scope])


def _clamped_filed_on(
    candidate: date | None,
    *,
    termin: Termin,
    deadline: date,
    today: date,
) -> date:
    """Return a valid ``filed_on`` strictly inside ``(termin.end, today]``."""
    chosen = candidate if candidate is not None else deadline
    if chosen > today:
        chosen = today
    if chosen <= termin.end:
        chosen = min(termin.end + timedelta(days=1), today)
    return chosen


_QUARTER_HINT_RE = re.compile(r"\b(?:[1-4]\.\s*kvartal|kvartal\s*[1-4]|q[1-4])\b", re.IGNORECASE)
_ANNUAL_HINT_RE = re.compile(
    r"\b(?:aarlig|årlig|helaar|helår|årstermin|aarstermin)\b",
    re.IGNORECASE,
)


def _period_type_from_term_name(period_name: str | None) -> PeriodType | None:
    """Infer ``PeriodType`` when ``period_name`` explicitly names a period length."""
    if not period_name:
        return None
    low = " ".join(period_name.strip().lower().replace("\u2013", "-").split())
    compact = low.replace(" ", "")
    if compact in _TWO_MONTH_NAMES:
        return PeriodType.TO_MAANEDER
    if compact in _QUARTER_NAMES or low in _QUARTER_NAMES or _QUARTER_HINT_RE.search(low):
        return PeriodType.TRE_MAANEDER
    if compact in _MONTH_NAMES:
        return PeriodType.MAANED
    if _ANNUAL_HINT_RE.search(low):
        return PeriodType.AAR
    return None


def _term_matches_period_type(term: MvaTermSubmissionStatus, period_type: PeriodType) -> bool:
    """Return True only when ``term`` fits ``period_type``'s index range and period naming."""
    if term.termin is None or not 1 <= term.termin <= period_type.per_year:
        return False
    inferred = _period_type_from_term_name(term.period_name)
    return not (inferred is not None and inferred is not period_type)


def _require_vat_applicable_for_year(
    company: Company,
    year: int,
    *,
    category: Meldingskategori,
) -> str:
    orgnr = require_company_orgnr(company, feature="MVA-melding")
    if category is Meldingskategori.OMVENDT_AVGIFTSPLIKT:
        return orgnr
    if not vatstatus.was_registered_during(company, date(year, 1, 1), date(year, 12, 31)):
        raise NotVatRegisteredError(
            "Selskapet er ikke registrert i Merverdiavgiftsregisteret for dette året."
        )
    return orgnr


async def _record_term_idempotently(
    db: AsyncSession,
    *,
    company: Company,
    chosen: naering_module.Naering,
    setup: naering_module.Naeringer,
    termin: Termin,
    filed_on: date,
    amount: Decimal | None,
    voucher_pk: int | None,
    voucher_amount: Decimal | None = None,
    user_id: int | None,
    key_id: int | None,
    book_settlement: bool,
) -> tuple[bool, str | None, int | None]:
    """Record one term via ``elsewhere.record``, skipping cleanly on concurrent close.

    When ``amount`` is omitted (e.g. ``skatteetaten:mvamelding`` is not granted)
    and an imported SAF-T settlement ``voucher_pk`` is linked, records
    ``voucher_amount`` on ``MvaFilingElsewhere`` (matching
    ``mark_year_filed_elsewhere``) so 2740 payment recognition and pre-filing
    reconciliation account for the imported settlement. If linking that voucher
    conflicts because another term already claimed it, retries without a voucher
    using ``amount`` alone.

    Returns ``(marked, myntos_status, filing_id)``.
    """

    async def _existing_closed() -> tuple[str | None, int | None] | None:
        fresh = await service.filings_for(db, company, termin, chosen, setup)
        if (filed := service.latest_filed(fresh)) is not None:
            return filed.status, filed.id
        if (marked_row := service.standing_elsewhere(fresh)) is not None:
            return FilingStatus.ANNET_PROGRAM.value, marked_row.id
        return None

    first_amount = amount if amount is not None else (voucher_amount if voucher_pk else None)
    attempts: list[tuple[int | None, Decimal | None, bool]] = [
        (voucher_pk, first_amount, book_settlement and voucher_pk is None)
    ]
    if voucher_pk is not None:
        attempts.append((None, amount, book_settlement))
    for candidate_voucher, candidate_amount, should_book in attempts:
        try:
            created = await elsewhere.record(
                db,
                company=company,
                naering=chosen,
                setup=setup,
                termin=termin,
                filed_on=filed_on,
                amount=candidate_amount,
                voucher_id=candidate_voucher,
                user_id=user_id,
                key_id=key_id,
                book_settlement=should_book,
            )
            return True, FilingStatus.ANNET_PROGRAM.value, created.id
        except (AlreadyFiledError, FiledElsewhereError):
            existing = await _existing_closed()
            if existing is not None:
                return False, existing[0], existing[1]
            if candidate_voucher is None:
                raise
    return False, None, None


async def sync_mva_from_altinn(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    dry_run: bool = True,
    book_settlement: bool = False,
    naering: str | None = None,
    user_id: int | None = None,
    key_id: int | None = None,
    today: date | None = None,
    settings: Settings | None = None,
    token_fetcher: TokenFetcher | None = None,
) -> AltinnMvaSyncResult:
    """Synchronize submitted VAT terms for ``year`` from Altinn and Skatteetaten.

    Combines every available remote source for this installation:
    1. Skatteetaten ``mvameldinginnsendingstatus`` (authoritative per-term status).
    2. Altinn Dialogporten (``digdir:dialogporten``) MVA receipts for ``year``
       when the company has an approved Altinn 3 systembruker.
    3. Skatteetaten ``skatteetaten:mvamelding`` (optional filed return amounts
       and lines for each submitted term).

    With ``dry_run=True``, previews every term side by side against Myntos's
    books. With ``dry_run=False``, marks every unclosed past submitted term as
    «Sendt fra et annet program» (:func:`elsewhere.record`) without modifying
    terms already filed or marked.
    """
    as_of = today or oslo_today()
    cfg = settings or get_settings()
    fetch_token = token_fetcher or default_token_fetcher

    setup = await naering_module.load(db, company)
    chosen = await service.effective_naering_for_year(db, company, setup.get(naering), setup, year)
    orgnr = _require_vat_applicable_for_year(company, year, category=chosen.category)
    summaries = await service.year_overview(db, company, year, chosen, setup)
    imported_proposals: dict[int, elsewhere.Proposal] = {}

    sources_used: list[str] = []
    warnings: list[str] = []
    status_by_term: dict[int, MvaTermSubmissionStatus] = {}
    dialog_by_term: dict[int, _DialogMvaReceipt] = {}
    returns_by_term: dict[int, FiledMvaReturn] = {}

    # 1. Skatteetaten mvameldinginnsendingstatus
    await release_db_before_io(db)
    if mva_lookup.is_status_configured(cfg):
        try:
            token = await fetch_token(db, company, mva_lookup.STATUS_SCOPE)
            overview = await mva_lookup.fetch_mva_submission_status(
                token, orgnr=orgnr, year=year, settings=cfg
            )
            sources_used.append("skatteetaten_status")
            for term in overview.terms:
                if term.termin is None:
                    continue
                if term.category is not None and term.category != chosen.category.value:
                    continue
                if not _term_matches_period_type(term, chosen.period_type):
                    continue
                status_by_term[term.termin] = term
        except (MaskinportenError, mva_lookup.SkatteetatenMvaLookupError) as err:
            logger.warning(
                "Skatteetaten mvameldinginnsendingstatus failed during Altinn MVA sync "
                "(company %s): %s",
                company.id,
                type(err).__name__,
            )
            warnings.append("Skatteetatens API for innsendingsstatus svarte ikke.")

    # 2. Altinn Dialogporten receipts (automatic complement when systembruker is approved)
    if dialoger.is_dialogporten_available(cfg):
        dialog_result = await dialoger.list_for_company(
            db,
            company=company,
            org="skd",
            limit=100,
            settings=cfg,
        )
        if dialog_result.status == "ok":
            sources_used.append("altinn_dialogporten")
            dialog_by_term = _extract_mva_receipts_from_dialogs(
                dialog_result.items,
                orgnr=orgnr,
                year=year,
                period_type=chosen.period_type,
                category=chosen.category,
            )
        elif dialog_result.status == "utilgjengelig":
            warnings.append("Altinn Dialogporten svarte ikke akkurat nå.")

    # 3. Skatteetaten skatteetaten:mvamelding (exact filed amounts & lines)
    if mva_lookup.is_melding_fetch_configured(cfg):
        candidate_indices: list[int] = []
        if status_by_term or dialog_by_term:
            for summary in summaries:
                idx = summary.termin.index
                st = status_by_term.get(idx)
                if (st is not None and st.status == "levert") or idx in dialog_by_term:
                    candidate_indices.append(idx)
        else:
            candidate_indices = [
                summary.termin.index
                for summary in summaries
                if service.is_past(summary.termin, as_of)
            ]

        if candidate_indices:
            try:
                melding_token = await fetch_token(db, company, mva_lookup.MELDING_SCOPE)
                fetched_any_call = False
                for idx in candidate_indices:
                    filed_ret = await mva_lookup.fetch_filed_mva_melding(
                        melding_token,
                        orgnr=orgnr,
                        year=year,
                        termin=idx,
                        period_type=chosen.period_type.value,
                        category=chosen.category.value,
                        settings=cfg,
                    )
                    fetched_any_call = True
                    if (
                        filed_ret is not None
                        and filed_ret.year == year
                        and filed_ret.termin == idx
                        and (filed_ret.orgnr is None or filed_ret.orgnr == orgnr)
                        and filed_ret.category == chosen.category.value
                        and filed_ret.period_type == chosen.period_type.value
                    ):
                        returns_by_term[idx] = filed_ret
                if fetched_any_call:
                    sources_used.append("skatteetaten_melding")
            except (MaskinportenError, mva_lookup.SkatteetatenMvaLookupError) as err:
                logger.warning(
                    "Skatteetaten mvamelding fetch failed during Altinn MVA sync (company %s): %s",
                    company.id,
                    type(err).__name__,
                )
                warnings.append("Klarte ikke å hente innsendte beløp fra Skatteetaten MVA-melding.")

    # Refresh Company, ledger, and filing state under lock after remote HTTP I/O
    # when writing so concurrent closes, orgnr edits, or schedule changes are caught.
    if not dry_run:
        prev_category = chosen.category
        prev_period_type = chosen.period_type
        company = await naering_module.lock_company(db, company)
        fresh_orgnr = _require_vat_applicable_for_year(company, year, category=prev_category)
        if fresh_orgnr != orgnr:
            raise MeldingNotBuildableError(
                "Organisasjonsnummeret ble endret under synkronisering mot Altinn. Prøv igjen."
            )
        setup = await naering_module.load(db, company)
        chosen = await service.effective_naering_for_year(
            db, company, setup.get(naering), setup, year
        )
        if chosen.category is not prev_category or chosen.period_type is not prev_period_type:
            raise InvalidPeriodError(
                "Mva-innstillingene (terminlengde eller meldingskategori) ble endret under "
                "synkronisering mot Altinn. Kjør synkroniseringen på nytt."
            )
        summaries = await service.year_overview(db, company, year, chosen, setup)
        imported_proposals = await elsewhere.proposals(db, company, summaries, setup)

    # Build side-by-side rows and optionally record klar_for_merking terms.
    rows: list[AltinnSyncTermRow] = []
    ready_to_mark_count = 0
    marked_count = 0
    already_closed_count = 0
    open_count = 0
    skipped_unregistered_levert = False

    for summary in summaries:
        idx = summary.termin.index
        remote_status = status_by_term.get(idx)
        remote_dialog = dialog_by_term.get(idx)
        remote_return = returns_by_term.get(idx)

        altinn_status: str | None = None
        if remote_status is not None:
            altinn_status = remote_status.status
        if altinn_status != "levert" and (remote_return is not None or remote_dialog is not None):
            altinn_status = "levert"

        # Skip unclosed terms completely outside the company's VAT registration
        # window (for mid-year registrations/deregistrations) so dry_run and
        # apply stay consistent and elsewhere.record never aborts the whole
        # year with 409 not_vat_registered on an out-of-window term.
        is_term_vat_applicable = (
            chosen.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
            or vatstatus.was_registered_during(company, summary.termin.start, summary.termin.end)
        )
        if not summary.closed and not is_term_vat_applicable:
            if altinn_status == "levert":
                skipped_unregistered_levert = True
            continue

        altinn_filed_on: date | None = None
        if remote_return is not None and remote_return.filed_on is not None:
            altinn_filed_on = remote_return.filed_on
        elif remote_status is not None and remote_status.submitted_at is not None:
            altinn_filed_on = remote_status.submitted_at.date()
        elif remote_dialog is not None and remote_dialog.filed_on is not None:
            altinn_filed_on = remote_dialog.filed_on

        altinn_reference: str | None = (
            (remote_return.reference if remote_return is not None else None)
            or (remote_status.reference if remote_status is not None else None)
            or (remote_dialog.reference if remote_dialog is not None else None)
        )
        altinn_amount: Decimal | None = (
            remote_return.fastsatt_merverdiavgift.quantize(_ORE)
            if remote_return is not None
            else None
        )

        ledger_amount = summary.melding.fastsatt_merverdiavgift.quantize(_ORE)
        difference = (
            (ledger_amount - altinn_amount).quantize(_ORE) if altinn_amount is not None else None
        )
        term_agrees = elsewhere.agrees(ledger_amount, altinn_amount)

        if summary.filed is not None:
            myntos_status: str | None = summary.filed.status
        elif summary.elsewhere is not None:
            myntos_status = FilingStatus.ANNET_PROGRAM.value
        elif summary.latest is not None:
            myntos_status = summary.latest.status
        else:
            myntos_status = None

        is_past = service.is_past(summary.termin, as_of)
        action: SyncAction
        if summary.closed:
            action = "allerede_i_myntos"
            already_closed_count += 1
        elif not is_past:
            action = "ikke_utlopt"
            open_count += 1
        elif altinn_status == "levert":
            action = "klar_for_merking"
            ready_to_mark_count += 1
        else:
            action = "ikke_levert"
            open_count += 1

        marked = False
        filing_id: int | None = (
            summary.filed.id
            if summary.filed is not None
            else (summary.elsewhere.id if summary.elsewhere is not None else None)
        )

        if not dry_run and action == "klar_for_merking":
            effective_filed_on = _clamped_filed_on(
                altinn_filed_on,
                termin=summary.termin,
                deadline=summary.deadline,
                today=as_of,
            )
            imported_voucher = imported_proposals.get(summary.termin.index)
            marked, recorded_status, recorded_id = await _record_term_idempotently(
                db,
                company=company,
                chosen=chosen,
                setup=setup,
                termin=summary.termin,
                filed_on=effective_filed_on,
                amount=altinn_amount,
                voucher_pk=imported_voucher.voucher_pk if imported_voucher is not None else None,
                voucher_amount=imported_voucher.amount if imported_voucher is not None else None,
                user_id=user_id,
                key_id=key_id,
                book_settlement=book_settlement,
            )
            if marked:
                filing_id = recorded_id
                myntos_status = recorded_status
                marked_count += 1
            else:
                action = "allerede_i_myntos"
                ready_to_mark_count -= 1
                already_closed_count += 1
                if recorded_status is not None:
                    myntos_status = recorded_status
                if recorded_id is not None:
                    filing_id = recorded_id

        rows.append(
            AltinnSyncTermRow(
                year=summary.termin.year,
                termin=idx,
                label=summary.termin.label,
                start=summary.termin.start,
                end=summary.termin.end,
                deadline=summary.deadline,
                altinn_status=altinn_status,
                altinn_filed_on=altinn_filed_on,
                altinn_reference=altinn_reference,
                altinn_amount=altinn_amount,
                myntos_status=myntos_status,
                ledger_amount=ledger_amount,
                difference=difference,
                agrees=term_agrees,
                action=action,
                marked=marked,
                filing_id=filing_id,
            )
        )

    if skipped_unregistered_levert:
        warnings.append(
            "Altinn viser leverte mva-meldinger i terminer utenfor selskapets registrerte "
            "mva-periode i Myntos. Kontroller «Mva-registrert fra» hvis disse skal merkes."
        )

    notice = _build_sync_notice(
        year=year,
        dry_run=dry_run,
        sources_used=sources_used,
        warnings=warnings,
        ready_to_mark_count=ready_to_mark_count,
        marked_count=marked_count,
        rows=rows,
    )

    return AltinnMvaSyncResult(
        year=year,
        naering=chosen.category.value,
        dry_run=dry_run,
        sources_used=tuple(sources_used),
        notice=notice,
        ready_to_mark_count=ready_to_mark_count,
        marked_count=marked_count,
        already_closed_count=already_closed_count,
        open_count=open_count,
        terms=tuple(rows),
    )


def _build_sync_notice(
    *,
    year: int,
    dry_run: bool,
    sources_used: list[str],
    warnings: list[str],
    ready_to_mark_count: int,
    marked_count: int,
    rows: list[AltinnSyncTermRow],
) -> str | None:
    if not sources_used:
        prefix = f"{' '.join(warnings)} " if warnings else ""
        return (
            f"{prefix}Ingen automatisk Altinn- eller Skatteetaten-kilde for MVA-synkronisering er "
            "tilgjengelig for dette selskapet ennå (krever Maskinporten-tilgang eller godkjent "
            "Altinn-systembruker). Du kan laste opp en tidligere mva-melding (XML) fra Altinn "
            "rett ved siden av for å sammenligne mot regnskapet og merke terminen."
        )
    parts: list[str] = []
    if warnings:
        parts.append(" ".join(warnings))
    if not dry_run and marked_count > 0:
        noun = "termin" if marked_count == 1 else "terminer"
        parts.append(f"Merket {marked_count} {noun} for {year} som sendt fra et annet program.")
    elif dry_run and ready_to_mark_count > 0:
        phrase = (
            "1 levert termin"
            if ready_to_mark_count == 1
            else f"{ready_to_mark_count} leverte terminer"
        )
        parts.append(
            f"Fant {phrase} i Altinn for {year} som kan merkes som sendt fra et annet program."
        )
    elif any(row.altinn_status == "levert" for row in rows):
        parts.append(f"Alle leverte terminer i Altinn for {year} er allerede lukket i Myntos.")
    else:
        parts.append(f"Ingen leverte mva-meldinger funnet i Altinn for {year}.")
    return " ".join(parts) if parts else None


# --- XML return import -----------------------------------------------------------


async def import_mva_xml(
    db: AsyncSession,
    *,
    company: Company,
    raw_bytes: bytes,
    filed_on: date | None = None,
    dry_run: bool = True,
    book_settlement: bool = False,
    user_id: int | None = None,
    key_id: int | None = None,
    today: date | None = None,
) -> XmlMvaImportResult:
    """Parse an uploaded Altinn ``mvaMeldingDto`` XML return and compare or mark it.

    Enforces strict ``orgnr`` isolation, VAT registration checks, and XXE-safe
    parsing. With ``dry_run=True``, returns the line-by-line comparison without
    writing to the database. With ``dry_run=False``, records the term as
    «Sendt fra et annet program» with the exact ``fastsattMerverdiavgift`` from
    the XML, refusing if the term is not yet over, already filed from Myntos
    (409 ``already_filed``), or already marked elsewhere (409 ``filed_elsewhere``).
    """
    as_of = today or oslo_today()
    if not dry_run:
        # Serialize concurrent XML imports, orgnr edits, and MVA settings updates
        # before verifying orgnr and computing imported settlement proposals.
        company = await naering_module.lock_company(db, company)
    expected_orgnr = require_company_orgnr(company, feature="MVA-melding")
    parsed = parse_mva_melding_xml(raw_bytes, expected_orgnr=expected_orgnr)

    setup = await naering_module.load(db, company)
    chosen = await service.effective_naering_for_year(
        db, company, setup.get(parsed.category), setup, parsed.year
    )
    parsed_period_type = parse_period_type(parsed.period_type)
    if parsed_period_type is not chosen.period_type:
        raise InvalidPeriodError(
            f"Mva-meldingen har terminlengde «{parsed_period_type.label}», men selskapet er "
            f"satt opp med «{chosen.period_type.label}». Endre terminlengde under "
            "Mva-innstillinger før import."
        )
    termin = chosen.termin(parsed.year, parsed.termin)

    if (
        not vatstatus.was_registered_during(company, termin.start, termin.end)
        and chosen.category is not Meldingskategori.OMVENDT_AVGIFTSPLIKT
    ):
        raise NotVatRegisteredError(
            "Selskapet er ikke registrert i Merverdiavgiftsregisteret for denne terminen."
        )

    melding: Melding | None
    try:
        melding = await service.build_melding(db, company, termin, chosen, setup)
    except MeldingNotBuildableError:
        melding = None

    comparison = compare_return_with_ledger(parsed, melding)

    filings = await service.filings_for(db, company, termin, chosen, setup)
    already_filed_in_myntos = service.latest_filed(filings) is not None
    already_marked_elsewhere = service.standing_elsewhere(filings) is not None
    already_closed = already_filed_in_myntos or already_marked_elsewhere

    deadline = termin.deadline(chosen.category)
    if filed_on is not None:
        if filed_on > as_of or filed_on <= termin.end:
            raise InvalidFilingDateError(
                f"{termin.label} kan bare være sendt mellom "
                f"{termin.end.strftime('%d.%m.%Y')} og i dag"
            )
        effective_filed_on = filed_on
    elif service.is_past(termin, as_of):
        effective_filed_on = _clamped_filed_on(
            parsed.filed_on,
            termin=termin,
            deadline=deadline,
            today=as_of,
        )
    else:
        effective_filed_on = parsed.filed_on or deadline

    marked = False
    filing_id: int | None = None
    if already_filed_in_myntos:
        existing_filed = service.latest_filed(filings)
        filing_id = existing_filed.id if existing_filed is not None else None
    elif already_marked_elsewhere:
        existing_marked = service.standing_elsewhere(filings)
        filing_id = existing_marked.id if existing_marked is not None else None

    if not dry_run:
        if not service.is_past(termin, as_of):
            raise PeriodNotOverError(
                f"terminen slutter {termin.end.strftime('%d.%m.%Y')}; "
                "meldingen kan først merkes fra dagen etter"
            )
        if already_filed_in_myntos:
            raise AlreadyFiledError(
                f"{termin.label} er sendt fra Myntos, så den kan ikke merkes som sendt fra et "
                "annet program"
            )
        if already_marked_elsewhere:
            raise FiledElsewhereError(
                f"{termin.label} er allerede merket som sendt fra et annet program"
            )
        if effective_filed_on > as_of or effective_filed_on <= termin.end:
            raise InvalidFilingDateError(
                f"{termin.label} kan bare være sendt mellom "
                f"{termin.end.strftime('%d.%m.%Y')} og i dag"
            )
        imported_voucher = None
        if melding is not None:
            term_summary = service.PeriodSummary(
                termin=termin,
                deadline=deadline,
                melding=melding,
                latest=None,
                filed=None,
            )
            imported_voucher = (await elsewhere.proposals(db, company, [term_summary], setup)).get(
                termin.index
            )
        created = await elsewhere.record(
            db,
            company=company,
            naering=chosen,
            setup=setup,
            termin=termin,
            filed_on=effective_filed_on,
            amount=parsed.fastsatt_merverdiavgift,
            voucher_id=imported_voucher.voucher_pk if imported_voucher is not None else None,
            user_id=user_id,
            key_id=key_id,
            book_settlement=book_settlement and imported_voucher is None,
        )
        marked = True
        already_closed = True
        already_marked_elsewhere = True
        filing_id = created.id

    return XmlMvaImportResult(
        dry_run=dry_run,
        filed_return=parsed,
        comparison=comparison,
        filed_on=effective_filed_on,
        already_closed=already_closed,
        already_filed_in_myntos=already_filed_in_myntos,
        already_marked_elsewhere=already_marked_elsewhere,
        marked=marked,
        filing_id=filing_id,
    )
