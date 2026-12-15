"""One company's deadlines for the coming year, and the ones it has missed.

The list is read, never stored: every fact in it is already somewhere else
(the MVA filings, the skattemelding filings, Brønnøysund's answer, the
company's settings), and a stored copy would be a second answer that goes
stale the moment one of them changes.

**The window** is today and the 365 days after it, so a company sees each
yearly duty once, and the whole of the next MVA year. Behind it, only what is
known to be missed, for at most a year: an MVA term inside the company's VAT
registration window and books that has reportable VAT activity (or an unsubmitted
validation attempt) with nothing filed for it and no later MVA term for the same
melding already delivered, or an årsregnskap Brønnøysund had not received when
it was asked after the deadline. A deadline that passed with the answer unknown,
including an empty 0 kr MVA term with nothing booked or attempted, a term
before the company was VAT-registered, or an old unfiled MVA term preceding a
later delivered return (most likely filed elsewhere or skipped), is left out
rather than shown as missed; «Over fristen» on something filed from another
program or before registration is how a list like this stops being read.

**Skatteetaten Frister API (opt-in per request).** When requested with
``hent_fra_skatteetaten=True`` and the company holds an approved Altinn 3
systembruker covering ``ske-frister``, Myntos fetches Skatteetaten's official
deadlines for the company and merges them in: Skatteetaten's date always wins
over the statutory date computed from Norwegian law (for example when the
company was granted an extension / utsatt frist), and every row records
``kilde`` (``"skatteetaten"`` vs ``"beregnet"``). Failures fall back gracefully
to the computed list so the page never breaks.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingStatus
from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingStatus
from myntos.amelding import service as amelding_service
from myntos.amelding.models import AmeldingReconciliation, AmeldingStatus, AmeldingSubmission
from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.core.config import Settings, get_settings
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.frister import rules
from myntos.domain.frister.rules import Kind, Recipient, YearlyDeadline
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyRegisterSnapshot,
    FinancialYear,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.lonn.models import Employee, Employment, PayrollRun, PayrollRunStatus
from myntos.domain.mva import melding as melding_module
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.melding import TaxedLine
from myntos.domain.mva.models import (
    FilingStatus,
    MvaFiling,
    MvaSecondNaering,
    MvaSecondNaeringAccount,
)
from myntos.domain.mva.periods import PeriodType, Termin, UnknownPeriodError, parse_period_type
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import frister as ske_frister
from myntos.integrations.skatteetaten.frister import SkatteetatenFrist
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus

logger = logging.getLogger(__name__)

#: How far ahead the list reaches, and how far back a missed deadline stays on it.
WINDOW = timedelta(days=365)

_FILED_SKATTEMELDING = [s.value for s in SkattemeldingStatus if s.is_filed]
_FILED_AKSJONAER = [s.value for s in AksjonaerFilingStatus if s.is_filed]
_FILED_AARSREGNSKAP = [s.value for s in AarsregnskapFilingStatus if s.is_filed]
_FORSKUDD_TERMIN_RE = re.compile(r"(\d+)\.\s*termin", re.IGNORECASE)


class DoneBy:
    """Who says a deadline is met. Strings, because the API repeats them as they are."""

    MYNTOS = "myntos"
    # The person said another program filed the MVA term (``annet_program``).
    ANNET_PROGRAM = "annet_program"
    # Brønnøysund's register lists the year's annual accounts as received.
    REGNSKAPSREGISTERET = "regnskapsregisteret"
    # Skatteetaten's Frister API marked the duty as delivered.
    SKATTEETATEN = "skatteetaten"


class FristKilde:
    """Where a deadline date came from."""

    BEREGNET = "beregnet"
    SKATTEETATEN = "skatteetaten"


@dataclass(frozen=True)
class Frist:
    kind: Kind
    deadline: date
    label: str
    #: The year the duty is about: the income year, or the MVA term's year.
    year: int
    recipient: Recipient
    files_from_myntos: bool
    #: True met, False not met (and Myntos knows), None not known to Myntos.
    done: bool | None
    done_by: str | None = None
    note: str | None = None
    #: The MVA term's number in its year, as the MVA routes take it.
    termin: int | None = None
    #: The MVA melding's category, only for a company that files two.
    naering: str | None = None
    #: Whether the date came from Myntos's statutory calculation or Skatteetaten's Frister API.
    kilde: str = FristKilde.BEREGNET
    #: Original statutory date when moved off a weekend/holiday or extended by Skatteetaten.
    opprinnelig_frist: date | None = None
    #: Norwegian name of the weekend day or public holiday that shifted ``opprinnelig_frist``.
    flyttet_grunn: str | None = None

    def is_overdue(self, today: date) -> bool:
        return self.done is False and self.deadline < today


@dataclass(frozen=True)
class Frister:
    today: date
    until: date
    #: Whether the yearly duties of the company's form are in the list at all.
    covers_yearly: bool
    #: When Brønnøysund was last asked, which is as fresh as the årsregnskap line is.
    register_checked_at: datetime | None
    wound_up_on: date | None
    frister: list[Frist]
    #: Outcome of optional Skatteetaten Frister API lookup.
    skatteetaten_status: str = "ikke_hentet"
    skatteetaten_melding: str | None = None
    #: True when this deployment has Frister configured AND company has an approved systembruker.
    skatteetaten_systembruker_klar: bool = False


def is_frister_available(settings: Settings | None = None) -> bool:
    """Whether Maskinporten + Skatteetaten Frister API are configured."""
    cfg = settings or get_settings()
    has_mp_key = cfg.maskinporten_key_material is not None or cfg.maskinporten_key_file is not None
    return bool(
        (cfg.maskinporten_client_id or "").strip() and has_mp_key and ske_frister.is_configured(cfg)
    )


def _shown(frist: Frist, today: date) -> bool:
    """In the window ahead, or behind it and known to be missed."""
    if today <= frist.deadline <= today + WINDOW:
        return True
    return frist.done is False and today - WINDOW <= frist.deadline < today


_MONTH_NAMES: dict[int, str] = {
    1: "januar",
    2: "februar",
    3: "mars",
    4: "april",
    5: "mai",
    6: "juni",
    7: "juli",
    8: "august",
    9: "september",
    10: "oktober",
    11: "november",
    12: "desember",
}


def _map_skatteetaten_kind(fristtype: str) -> Kind:
    low = fristtype.strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    if "mva" in low or "merverdiavgift" in low:
        return Kind.MVA_MELDING
    if "amelding" in low:
        return Kind.A_MELDING
    if "skattemelding" in low:
        return Kind.SKATTEMELDING
    if "aksjonaer" in low or "aksjonær" in low or "1086" in low:
        return Kind.AKSJONAERREGISTEROPPGAVE
    if "forskudd" in low:
        return Kind.FORSKUDDSSKATT
    return Kind.ANNEN_SKATTEFRIST


def _forskudd_termin_from_label(label: str) -> int | None:
    match = _FORSKUDD_TERMIN_RE.search(label)
    if match is None:
        return None
    return int(match.group(1))


def _is_remote_delivered(status: str | None) -> bool:
    if not status:
        return False
    low = status.strip().lower()
    return low in {"levert", "mottatt", "innlevert", "fullfort", "fullført", "oppfylt"}


def _match_computed_index(
    computed: Sequence[Frist],
    matched_indices: set[int],
    remote: SkatteetatenFrist,
    kind: Kind,
) -> int | None:
    """Find the best computed row matching ``remote``, or ``None`` if extra."""
    candidates: list[int] = []
    for idx, row in enumerate(computed):
        if idx in matched_indices or row.kind is not kind:
            continue
        if kind is Kind.MVA_MELDING:
            if remote.aar is not None and row.year != remote.aar:
                continue
            if remote.termin is not None and row.termin != remote.termin:
                continue
            if (
                remote.naering is not None
                and row.naering is not None
                and row.naering != remote.naering
            ):
                continue
            if (
                remote.aar is None
                and remote.termin is None
                and abs((row.deadline - remote.fristdato).days) > 45
            ):
                continue
            candidates.append(idx)
        elif kind is Kind.A_MELDING:
            if remote.aar is not None and row.year != remote.aar:
                continue
            if remote.termin is not None and row.termin != remote.termin:
                continue
            if (
                remote.aar is None
                and remote.termin is None
                and abs((row.deadline - remote.fristdato).days) > 20
            ):
                continue
            candidates.append(idx)
        elif kind in (Kind.SKATTEMELDING, Kind.AKSJONAERREGISTEROPPGAVE):
            if remote.aar is not None:
                if row.year == remote.aar:
                    candidates.append(idx)
            elif row.deadline.year == remote.fristdato.year:
                candidates.append(idx)
        elif kind is Kind.FORSKUDDSSKATT:
            if remote.aar is not None and row.year != remote.aar:
                continue
            row_termin = _forskudd_termin_from_label(row.label)
            if remote.termin is not None and row_termin is not None and row_termin != remote.termin:
                continue
            if remote.termin is None and abs((row.deadline - remote.fristdato).days) > 45:
                continue
            candidates.append(idx)

    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        # Tie-break by closest statutory date when e.g. split MVA has no naering tag.
        return min(candidates, key=lambda i: abs((computed[i].deadline - remote.fristdato).days))
    return None


def merge_skatteetaten_frister(
    computed: Sequence[Frist],
    remote: Sequence[SkatteetatenFrist],
    today: date,
) -> list[Frist]:
    """Merge Skatteetaten's official deadlines onto Myntos's computed list.

    Skatteetaten's date always wins when a computed row matches, recording
    ``kilde="skatteetaten"`` and preserving the statutory date in
    ``opprinnelig_frist`` when Skatteetaten moved or extended it. Deadlines
    Skatteetaten reports that Myntos has no rule for (such as a response
    deadline for skjønnsfastsetting) are appended cleanly.
    """
    merged = list(computed)
    matched: set[int] = set()
    extras: list[Frist] = []
    is_split_mva = any(r.kind is Kind.MVA_MELDING and r.naering is not None for r in merged)
    latest_delivered_mva: dict[str | None, tuple[int, int]] = {}
    latest_delivered_amelding: tuple[int, int] | None = None

    def _record_delivered_mva(frist: Frist) -> None:
        nonlocal latest_delivered_amelding
        if frist.kind is Kind.MVA_MELDING and frist.done is True and frist.termin is not None:
            bucket = frist.naering if is_split_mva else None
            key = (frist.year, frist.termin)
            prev = latest_delivered_mva.get(bucket)
            if prev is None or key > prev:
                latest_delivered_mva[bucket] = key
        elif frist.kind is Kind.A_MELDING and frist.done is True and frist.termin is not None:
            key = (frist.year, frist.termin)
            if latest_delivered_amelding is None or key > latest_delivered_amelding:
                latest_delivered_amelding = key

    for item in remote:
        kind = _map_skatteetaten_kind(item.fristtype)
        idx = _match_computed_index(merged, matched, item, kind)
        remote_done = _is_remote_delivered(item.status)

        if idx is not None:
            matched.add(idx)
            existing = merged[idx]
            # If Skatteetaten confirms the same weekend/holiday-shifted date we
            # already computed, preserve the shift metadata instead of calling
            # it a company-specific extension.
            confirmed_calendar_shift = (
                item.fristdato == existing.deadline
                and existing.flyttet_grunn is not None
                and (
                    item.opprinnelig_fristdato is None
                    or item.opprinnelig_fristdato == existing.opprinnelig_frist
                )
            )
            if confirmed_calendar_shift:
                original = existing.opprinnelig_frist
                flyttet_grunn: str | None = existing.flyttet_grunn
                note = existing.note
            else:
                original = None
                if (
                    item.opprinnelig_fristdato is not None
                    and item.opprinnelig_fristdato != item.fristdato
                ):
                    original = item.opprinnelig_fristdato
                elif existing.deadline != item.fristdato:
                    original = existing.deadline
                flyttet_grunn = None
                note = existing.note
                if original is not None and item.fristdato > original:
                    orig_str = original.strftime("%d.%m.%Y")
                    extension_note = (
                        f"Utsatt frist bekreftet av Skatteetaten (opprinnelig {orig_str})."
                    )
                    note = f"{note} {extension_note}".strip() if note else extension_note

            done = existing.done
            done_by = existing.done_by
            if done is not True and remote_done:
                done = True
                done_by = DoneBy.SKATTEETATEN

            merged[idx] = replace(
                existing,
                deadline=item.fristdato,
                kilde=FristKilde.SKATTEETATEN,
                opprinnelig_frist=original,
                flyttet_grunn=flyttet_grunn,
                done=done,
                done_by=done_by,
                note=note,
            )
            continue

        # Extra Skatteetaten deadline that Myntos has no computed rule for.
        label = item.tittel or f"Frist fra Skatteetaten ({item.fristtype})"
        original = (
            item.opprinnelig_fristdato
            if (
                item.opprinnelig_fristdato is not None
                and item.opprinnelig_fristdato != item.fristdato
            )
            else None
        )
        extra = Frist(
            kind=kind,
            deadline=item.fristdato,
            label=label,
            year=item.aar or item.fristdato.year,
            recipient=Recipient.SKATTEETATEN,
            files_from_myntos=False,
            done=True if remote_done else None,
            done_by=DoneBy.SKATTEETATEN if remote_done else None,
            note=None,
            termin=item.termin if kind in (Kind.MVA_MELDING, Kind.A_MELDING) else None,
            naering=item.naering if kind is Kind.MVA_MELDING else None,
            kilde=FristKilde.SKATTEETATEN,
            opprinnelig_frist=original,
        )
        _record_delivered_mva(extra)
        if _shown(extra, today):
            extras.append(extra)

    for row in merged:
        _record_delivered_mva(row)

    def _superseded_past_mva(row: Frist) -> bool:
        if row.termin is None or row.done is not False or row.deadline >= today:
            return False
        if row.kind is Kind.MVA_MELDING:
            bucket = row.naering if is_split_mva else None
            latest = latest_delivered_mva.get(bucket)
            return latest is not None and (row.year, row.termin) < latest
        if row.kind is Kind.A_MELDING:
            return (
                latest_delivered_amelding is not None
                and (row.year, row.termin) < latest_delivered_amelding
            )
        return False

    combined = [
        row for row in merged if not _superseded_past_mva(row) and _shown(row, today)
    ] + extras
    combined.sort(key=lambda f: (f.deadline, f.label))
    return combined


async def for_company(
    db: AsyncSession,
    company: Company,
    today: date,
    *,
    hent_fra_skatteetaten: bool = False,
    settings: Settings | None = None,
) -> Frister:
    cfg = settings or get_settings()
    base = (await for_companies(db, [company], today))[company.id]
    found = list(base.frister)

    frister_configured = is_frister_available(cfg)
    sysuser = (
        await systemuser_service.approved_for_resource(db, company, systemregister.FRISTER_RESOURCE)
        if frister_configured
        else None
    )
    systembruker_klar = frister_configured and sysuser is not None

    skatteetaten_status = "ikke_hentet"
    skatteetaten_melding: str | None = None

    if hent_fra_skatteetaten:
        if not company.has_orgnr or company.orgnr is None:
            skatteetaten_status = "ikke_konfigurert"
            skatteetaten_melding = (
                "Privatperson uten organisasjonsnummer har ikke frister fra Skatteetatens "
                "virksomhets-API."
            )
        elif not frister_configured:
            skatteetaten_status = "ikke_konfigurert"
            skatteetaten_melding = (
                "Skatteetatens Frister API er ikke satt opp i denne installasjonen. "
                "Viser beregnede lovpålagte frister."
            )
        elif sysuser is None:
            skatteetaten_status = "mangler_systembruker"
            skatteetaten_melding = (
                "Selskapet mangler godkjent Altinn-systembruker med tilgang til "
                "«Frister hos Skatteetaten». Viser beregnede lovpålagte frister."
            )
        else:
            try:
                token = await get_token_provider().get_access_token(
                    [ske_frister.SCOPE],
                    systemuser_org=company.orgnr,
                    external_ref=sysuser.external_ref,
                )
                remote = await ske_frister.fetch_frister(
                    token,
                    orgnr=company.orgnr,
                    from_date=today - timedelta(days=90),
                    to_date=today + WINDOW,
                    settings=cfg,
                )
                found = merge_skatteetaten_frister(found, remote, today)
                skatteetaten_status = "hentet"
                if not remote:
                    skatteetaten_melding = (
                        "Skatteetaten returnerte ingen egne frister for perioden. "
                        "Viser beregnede lovpålagte frister."
                    )
            except MaskinportenError:
                logger.warning("Maskinporten token failed for Frister API (company %s)", company.id)
                skatteetaten_status = "utilgjengelig"
                skatteetaten_melding = (
                    "Klarte ikke å hente tilgang fra Maskinporten for systembrukeren. "
                    "Viser beregnede lovpålagte frister."
                )
            except ske_frister.SkatteetatenFristerError as err:
                logger.warning(
                    "Skatteetaten Frister API failed for company %s (status=%s code=%s)",
                    company.id,
                    err.status_code,
                    err.code,
                )
                skatteetaten_status = "utilgjengelig"
                if err.status_code in (401, 403):
                    skatteetaten_melding = (
                        "Skatteetaten ga ikke tilgang til Frister API for dette selskapet. "
                        "Selskapet må ha levert minst en melding via Myntos og godkjent "
                        "systembruker for «Frister hos Skatteetaten». Viser beregnede frister."
                    )
                else:
                    skatteetaten_melding = (
                        "Klarte ikke å hente frister fra Skatteetaten akkurat nå. "
                        "Viser beregnede lovpålagte frister."
                    )

    return replace(
        base,
        frister=found,
        skatteetaten_status=skatteetaten_status,
        skatteetaten_melding=skatteetaten_melding,
        skatteetaten_systembruker_klar=systembruker_klar,
    )


_ZERO = Decimal("0.00")
_ReportableLine = tuple[date, str, TaxedLine]


def _naeringer_from_loaded(
    company: Company,
    second_row: MvaSecondNaering | None,
    second_accounts: frozenset[str] = frozenset(),
) -> naering_module.Naeringer:
    """Build a company's MVA melding setup from pre-fetched rows."""
    main = naering_module.Naering(
        category=naering_module.main_category(company),
        period_type=naering_module.main_period_type(company),
        is_main=True,
    )
    if second_row is None:
        return naering_module.Naeringer(main=main)
    try:
        period_type = parse_period_type(second_row.period_type)
    except UnknownPeriodError:
        period_type = PeriodType.TO_MAANEDER
    return naering_module.Naeringer(
        main=main,
        second=naering_module.Naering(
            category=naering_module.other_category(main.category),
            period_type=period_type,
            is_main=False,
            valid_from=second_row.valid_from,
        ),
        second_accounts=second_accounts,
    )


def _filings_from_loaded(
    filings: Sequence[MvaFiling],
    naering: naering_module.Naering,
    setup: naering_module.Naeringer,
) -> tuple[dict[tuple[int, int], MvaFiling], set[tuple[int, int]]]:
    """Return ``(closing_by_term, standing_terms)`` for one melding setup.

    ``closing_by_term`` holds terms closed by a Myntos submission or an
    ``annet_program`` declaration. ``standing_terms`` holds every term with any
    non-withdrawn filing record (including ``validert``, ``avvist``, ``feilet``),
    so an unsubmitted validation attempt on a 0 kr return still stays visible.
    """
    matching = [
        f
        for f in filings
        if f.period_type == naering.period_type.value
        and (not setup.is_split or f.category == naering.category.value)
    ]
    closing: dict[tuple[int, int], MvaFiling] = {}
    standing_terms: set[tuple[int, int]] = set()
    for key in {(f.year, f.period_index) for f in matching}:
        mine = mva_service.standing([f for f in matching if (f.year, f.period_index) == key])
        if not mine:
            continue
        standing_terms.add(key)
        found = next((f for f in mine if FilingStatus(f.status).is_filed), None)
        found = found or mva_service.standing_elsewhere(mine)
        if found is not None:
            closing[key] = found
    return closing, standing_terms


def _term_has_vat_activity(
    company: Company,
    termin: Termin,
    naering: naering_module.Naering,
    setup: naering_module.Naeringer,
    company_lines: Sequence[_ReportableLine],
) -> bool:
    """Whether ``termin`` carries any reportable VAT lines in the ledger.

    Uses the exact aggregation rules of :func:`myntos.domain.mva.melding.build`
    so reversed vouchers that net to zero count as empty (0 kr), while exempt
    turnover (codes 5/6/52) or reverse-charge lines that net to 0 kr still count
    as reportable activity. An unbuildable VAT code also returns ``True`` so a
    broken posting is never hidden.
    """
    if not company_lines:
        return False
    lines = [
        taxed
        for posting_date, account_number, taxed in company_lines
        if termin.contains(posting_date)
        and (not setup.is_split or setup.of_line(posting_date, account_number) is naering.category)
    ]
    if not lines:
        return False
    try:
        melding = melding_module.build(
            lines,
            termin=termin,
            category=naering.category,
            orgnr=company.orgnr,
        )
    except melding_module.MeldingError:
        return True
    return bool(melding.lines)


async def for_companies(
    db: AsyncSession, companies: Sequence[Company], today: date
) -> dict[int, Frister]:
    """Compute deadlines for many companies in a constant number of SQL queries.

    Shares the exact MVA and yearly rules with :func:`for_company`, so the
    multi-client overview (/klienter/) and each company's own /frister/ page
    always agree.
    """
    if not companies:
        return {}
    company_ids = [company.id for company in companies]
    by_id = {company.id: company for company in companies}

    raw_snapshots = list(
        await db.scalars(
            select(CompanyRegisterSnapshot).where(
                CompanyRegisterSnapshot.company_id.in_(company_ids)
            )
        )
    )
    # Ignore stale snapshots captured under a previous orgnr (matching
    # ledger_service.get_register_snapshot).
    snapshots: dict[int, CompanyRegisterSnapshot] = {
        snap.company_id: snap
        for snap in raw_snapshots
        if snap.orgnr == by_id[snap.company_id].orgnr
    }

    books_start_rows = (
        await db.execute(
            select(FinancialYear.company_id, func.min(FinancialYear.start_date))
            .where(FinancialYear.company_id.in_(company_ids))
            .group_by(FinancialYear.company_id)
        )
    ).all()
    books_starts: dict[int, date | None] = {int(cid): start for cid, start in books_start_rows}

    years = list(range((today - WINDOW).year - 1, (today + WINDOW).year + 1))

    vat_ids = [
        company.id
        for company in companies
        if company.vat_registered
        or company.vat_registered_until is not None
        or naering_module.main_category(company) is Meldingskategori.OMVENDT_AVGIFTSPLIKT
    ]
    second_by_company: dict[int, MvaSecondNaering] = {}
    second_accounts_by_company: dict[int, set[str]] = {}
    mva_filings_by_company: dict[int, list[MvaFiling]] = {}
    setup_by_company: dict[int, naering_module.Naeringer] = {}
    reportable_lines_by_company: dict[int, list[_ReportableLine]] = {}
    if vat_ids:
        for row in await db.scalars(
            select(MvaSecondNaering).where(MvaSecondNaering.company_id.in_(vat_ids))
        ):
            second_by_company[row.company_id] = row
        if second_by_company:
            for cid, acc_no in (
                await db.execute(
                    select(MvaSecondNaeringAccount.company_id, Account.account_number)
                    .join(Account, Account.id == MvaSecondNaeringAccount.account_id)
                    .where(MvaSecondNaeringAccount.company_id.in_(list(second_by_company.keys())))
                )
            ).all():
                second_accounts_by_company.setdefault(int(cid), set()).add(str(acc_no))
        for filing in await db.scalars(
            select(MvaFiling)
            .where(MvaFiling.company_id.in_(vat_ids), MvaFiling.year >= years[0])
            .order_by(MvaFiling.id.desc())
        ):
            mva_filings_by_company.setdefault(filing.company_id, []).append(filing)

        # Only fetch reportable VAT lines for companies that actually have a past
        # unfiled term (or a Brreg-inferred pre-registration term) to inspect,
        # bounded to the narrowest date span needed, in one batch SQL query.
        companies_needing_lines: set[int] = set()
        min_line_date: date | None = None
        max_line_date: date | None = None
        for cid in vat_ids:
            comp = by_id[cid]
            setup = _naeringer_from_loaded(
                comp,
                second_by_company.get(cid),
                frozenset(second_accounts_by_company.get(cid, ())),
            )
            setup_by_company[cid] = setup
            snap = snapshots.get(cid)
            snap_unit = snap.unit if snap is not None and isinstance(snap.unit, dict) else None
            books_start = books_starts.get(cid)
            filings = mva_filings_by_company.get(cid, ())
            for naering in setup.all:
                closing, standing_terms = _filings_from_loaded(filings, naering, setup)
                latest_closed = max(closing, default=None)
                is_omvendt = naering.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
                for year in years:
                    for termin in naering.terminer(year):
                        if not is_omvendt and not vatstatus.was_registered_during(
                            comp, termin.start, termin.end
                        ):
                            continue
                        if comp.wound_up_on is not None and termin.start > comp.wound_up_on:
                            continue
                        deadline = termin.deadline(naering.category)
                        if not (today - WINDOW <= deadline <= today + WINDOW):
                            continue
                        key = (year, termin.index)
                        if key in closing or key in standing_terms:
                            continue
                        if deadline < today and latest_closed is not None and key < latest_closed:
                            continue
                        inferred_reg = is_omvendt or vatstatus.was_registered_during(
                            comp, termin.start, termin.end, register_unit=snap_unit
                        )
                        in_books = books_start is not None and termin.start >= books_start
                        needs_check = (not inferred_reg) or (deadline < today and in_books)
                        if needs_check:
                            companies_needing_lines.add(cid)
                            if min_line_date is None or termin.start < min_line_date:
                                min_line_date = termin.start
                            if max_line_date is None or termin.end > max_line_date:
                                max_line_date = termin.end

        if companies_needing_lines and min_line_date is not None and max_line_date is not None:
            line_rows = (
                await db.execute(
                    select(
                        Journal.company_id,
                        Transaction.gl_posting_date,
                        Account.account_number,
                        TaxCode.standard_tax_code,
                        TransactionLine.tax_rate,
                        TransactionLine.debit,
                        TransactionLine.tax_base,
                        TransactionLine.debit_tax_amount,
                        TransactionLine.credit_tax_amount,
                        TransactionLine.vat_specification,
                    )
                    .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                    .join(Journal, Journal.id == Transaction.journal_id)
                    .join(TaxCode, TaxCode.id == TransactionLine.tax_code_id)
                    .join(Account, Account.id == TransactionLine.account_id)
                    .where(
                        Journal.company_id.in_(list(companies_needing_lines)),
                        Transaction.posted_at.is_not(None),
                        TaxCode.is_reportable.is_(True),
                        Transaction.gl_posting_date >= min_line_date,
                        Transaction.gl_posting_date <= max_line_date,
                    )
                )
            ).all()
            for (
                cid,
                posting_date,
                account_number,
                code,
                rate,
                debit,
                base,
                debit_tax,
                credit_tax,
                spesifikasjon,
            ) in line_rows:
                taxed = TaxedLine(
                    code=str(code),
                    rate=rate if isinstance(rate, Decimal) else _ZERO,
                    is_debit=isinstance(debit, Decimal) and debit > _ZERO,
                    base=base if isinstance(base, Decimal) else _ZERO,
                    debit_tax=debit_tax if isinstance(debit_tax, Decimal) else _ZERO,
                    credit_tax=credit_tax if isinstance(credit_tax, Decimal) else _ZERO,
                    spesifikasjon=spesifikasjon if isinstance(spesifikasjon, str) else None,
                )
                reportable_lines_by_company.setdefault(int(cid), []).append(
                    (posting_date, str(account_number), taxed)
                )

    yearly_ids = [
        company.id for company in companies if rules.covers_yearly(company.organisation_form)
    ]
    filed_skatt: dict[int, set[int]] = {}
    filed_aksjonaer: dict[int, set[int]] = {}
    filed_aarsregnskap: dict[int, set[int]] = {}
    if yearly_ids:
        for cid, yr in (
            await db.execute(
                select(SkattemeldingFiling.company_id, SkattemeldingFiling.year).where(
                    SkattemeldingFiling.company_id.in_(yearly_ids),
                    SkattemeldingFiling.status.in_(_FILED_SKATTEMELDING),
                )
            )
        ).all():
            filed_skatt.setdefault(int(cid), set()).add(int(yr))
        for cid, yr in (
            await db.execute(
                select(AksjonaerFiling.company_id, AksjonaerFiling.year).where(
                    AksjonaerFiling.company_id.in_(yearly_ids),
                    AksjonaerFiling.status.in_(_FILED_AKSJONAER),
                )
            )
        ).all():
            filed_aksjonaer.setdefault(int(cid), set()).add(int(yr))
        for cid, yr in (
            await db.execute(
                select(AarsregnskapFiling.company_id, AarsregnskapFiling.year).where(
                    AarsregnskapFiling.company_id.in_(yearly_ids),
                    AarsregnskapFiling.status.in_(_FILED_AARSREGNSKAP),
                )
            )
        ).all():
            filed_aarsregnskap.setdefault(int(cid), set()).add(int(yr))

    # Payroll & A-melding deadlines: ONLY for companies with at least one active
    # employee or at least one posted payroll run (zero-employee companies stay clean).
    active_emp_company_ids: set[int] = {
        int(cid)
        for cid in await db.scalars(
            select(Employee.company_id)
            .where(Employee.company_id.in_(company_ids), Employee.is_active.is_(True))
            .distinct()
        )
    }
    posted_runs_by_company: dict[int, set[tuple[int, int]]] = {}
    for cid, yr, mo in (
        await db.execute(
            select(PayrollRun.company_id, PayrollRun.year, PayrollRun.month).where(
                PayrollRun.company_id.in_(company_ids),
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
            )
        )
    ).all():
        posted_runs_by_company.setdefault(int(cid), set()).add((int(yr), int(mo)))

    payroll_company_ids = active_emp_company_ids | set(posted_runs_by_company.keys())
    accepted_amelding_by_company: dict[int, set[tuple[int, int]]] = {}
    elsewhere_amelding_by_company: dict[int, dict[tuple[int, int], str]] = {}
    withdrawn_amelding_by_company: dict[int, set[tuple[int, int]]] = {}
    a07_confirmed_by_company: dict[int, set[tuple[int, int]]] = {}
    payroll_start_by_company: dict[int, tuple[int, int]] = {}
    if payroll_company_ids:
        for cid, yr, mo, st, src in (
            await db.execute(
                select(
                    AmeldingSubmission.company_id,
                    AmeldingSubmission.year,
                    AmeldingSubmission.month,
                    AmeldingSubmission.status,
                    AmeldingSubmission.filed_elsewhere_source,
                ).where(
                    AmeldingSubmission.company_id.in_(payroll_company_ids),
                    AmeldingSubmission.status.in_(
                        (
                            AmeldingStatus.GODKJENT.value,
                            AmeldingStatus.ANNET_PROGRAM.value,
                            AmeldingStatus.OPPHEVET.value,
                        )
                    ),
                )
            )
        ).all():
            ym_key = (int(yr), int(mo))
            cid_int = int(cid)
            if st == AmeldingStatus.GODKJENT.value:
                accepted_amelding_by_company.setdefault(cid_int, set()).add(ym_key)
            elif st == AmeldingStatus.ANNET_PROGRAM.value:
                elsewhere_amelding_by_company.setdefault(cid_int, {})[ym_key] = str(
                    src or "manuell"
                )
            elif st == AmeldingStatus.OPPHEVET.value:
                withdrawn_amelding_by_company.setdefault(cid_int, set()).add(ym_key)

        # Stored A07 reconciliation snapshots carry Skatteetaten's confirmed
        # calendar months (details["maaneder"]). Honour them directly so
        # companies that already fetched A07 immediately clear historical
        # A-melding deadlines without re-submitting from Myntos.
        for cid, details in (
            await db.execute(
                select(
                    AmeldingReconciliation.company_id,
                    AmeldingReconciliation.details,
                ).where(
                    AmeldingReconciliation.company_id.in_(payroll_company_ids),
                    AmeldingReconciliation.year.in_(years),
                )
            )
        ).all():
            if not isinstance(details, dict):
                continue
            cid_int = int(cid)
            for period_str in amelding_service.extract_confirmed_months(details):
                ym_parsed = amelding_service.parse_period_ym(period_str)
                if ym_parsed is not None:
                    a07_confirmed_by_company.setdefault(cid_int, set()).add(ym_parsed)

        for cid, min_emp_start in (
            await db.execute(
                select(Employment.company_id, func.min(Employment.start_date))
                .where(Employment.company_id.in_(payroll_company_ids))
                .group_by(Employment.company_id)
            )
        ).all():
            if min_emp_start is not None:
                payroll_start_by_company[int(cid)] = (min_emp_start.year, min_emp_start.month)

        for cid, min_emp_created in (
            await db.execute(
                select(Employee.company_id, func.min(Employee.created_at))
                .where(Employee.company_id.in_(payroll_company_ids))
                .group_by(Employee.company_id)
            )
        ).all():
            if min_emp_created is not None:
                cand = (min_emp_created.year, min_emp_created.month)
                prev = payroll_start_by_company.get(int(cid))
                if prev is None or cand < prev:
                    payroll_start_by_company[int(cid)] = cand

        for cid, run_months in posted_runs_by_company.items():
            if run_months:
                cand = min(run_months)
                prev = payroll_start_by_company.get(cid)
                if prev is None or cand < prev:
                    payroll_start_by_company[cid] = cand

    result: dict[int, Frister] = {}
    for company in companies:
        snapshot = snapshots.get(company.id)
        found: list[Frist] = []
        if company.id in setup_by_company:
            found.extend(
                _mva_from_loaded(
                    company,
                    today,
                    books_starts.get(company.id),
                    snapshot,
                    setup_by_company[company.id],
                    mva_filings_by_company.get(company.id, ()),
                    reportable_lines_by_company.get(company.id, ()),
                    years,
                )
            )
        if company.id in payroll_company_ids:
            found.extend(
                _payroll_from_loaded(
                    company,
                    today,
                    books_starts.get(company.id),
                    payroll_start_by_company.get(company.id, (today.year, today.month)),
                    posted_runs_by_company.get(company.id, set()),
                    accepted_amelding_by_company.get(company.id, set()),
                    elsewhere_amelding_by_company.get(company.id, {}),
                    a07_confirmed_by_company.get(company.id, set())
                    - withdrawn_amelding_by_company.get(company.id, set()),
                    years,
                )
            )
        found.extend(
            _yearly_from_loaded(
                company,
                today,
                snapshot,
                filed_skatt.get(company.id, set()),
                filed_aksjonaer.get(company.id, set()),
                filed_aarsregnskap.get(company.id, set()),
            )
        )
        found.sort(key=lambda f: (f.deadline, f.label))
        result[company.id] = Frister(
            today=today,
            until=today + WINDOW,
            covers_yearly=rules.covers_yearly(company.organisation_form),
            register_checked_at=snapshot.fetched_at if snapshot is not None else None,
            wound_up_on=company.wound_up_on,
            frister=found,
        )
    return result


def _payroll_from_loaded(
    company: Company,
    today: date,
    books_start: date | None,
    activity_start: tuple[int, int],
    posted_runs: set[tuple[int, int]],
    accepted_amelding: set[tuple[int, int]],
    elsewhere_amelding: dict[tuple[int, int], str],
    a07_confirmed_amelding: set[tuple[int, int]],
    years: Sequence[int],
) -> list[Frist]:
    """Build monthly A-melding and annual Sammenstillingsoppgave deadlines.

    Matches the non-nagging invariant of :func:`_mva_from_loaded`:
    - Months accepted from Myntos, marked ``annet_program``, or confirmed in a
      fetched Skatteetaten A07 report count as met (``done=True``).
    - Once a later month has been delivered, older unfiled past-deadline months
      are omitted rather than flagged as «Over fristen».
    - A past-deadline month with no posted ``PayrollRun`` in Myntos stays
      ``done=None`` (unknown) rather than «Over fristen», because a migrated
      company with historical ``Employment.start_date`` values almost certainly
      filed pre-Myntos months from its previous program or Altinn.
    """
    found: list[Frist] = []
    books_start_ym = (books_start.year, books_start.month) if books_start is not None else None
    all_closed = accepted_amelding | set(elsewhere_amelding.keys()) | a07_confirmed_amelding
    latest_closed = max(all_closed, default=None)

    for year in years:
        for month in range(1, 13):
            ym = (year, month)
            if ym < activity_start:
                continue
            if company.wound_up_on is not None and date(year, month, 1) > company.wound_up_on:
                continue
            am_deadline, am_orig, am_reason = rules.a_melding_deadline_with_shift(year, month)
            if ym in accepted_amelding:
                done: bool | None = True
                done_by: str | None = DoneBy.MYNTOS
            elif ym in elsewhere_amelding:
                done = True
                done_by = (
                    DoneBy.SKATTEETATEN if elsewhere_amelding[ym] == "a07" else DoneBy.ANNET_PROGRAM
                )
            elif ym in a07_confirmed_amelding:
                done = True
                done_by = DoneBy.SKATTEETATEN
            elif am_deadline < today:
                if latest_closed is not None and ym < latest_closed:
                    continue
                # Past deadline with nothing filed in Myntos or confirmed via A07:
                # only flag as missed when Myntos actually holds a posted payroll
                # run for the month. Without one, pre-migration months were likely
                # filed in the previous program and must not fill «Neste frister»
                # with false «Over fristen» rows.
                done, done_by = (False, None) if ym in posted_runs else (None, None)
            elif ym in posted_runs or (books_start_ym is not None and ym >= books_start_ym):
                done, done_by = False, None
            else:
                done, done_by = None, None
            frist = Frist(
                kind=Kind.A_MELDING,
                deadline=am_deadline,
                label=f"A-melding for {_MONTH_NAMES[month]} {year}",
                year=year,
                recipient=Recipient.SKATTEETATEN,
                files_from_myntos=True,
                done=done,
                done_by=done_by,
                termin=month,
                opprinnelig_frist=am_orig,
                flyttet_grunn=am_reason,
            )
            if _shown(frist, today):
                found.append(frist)

        if year < activity_start[0]:
            continue
        if company.wound_up_on is not None and year > company.wound_up_on.year:
            continue
        sum_deadline, sum_orig, sum_reason = rules.sammenstillingsoppgave_deadline_with_shift(year)
        summary_frist = Frist(
            kind=Kind.SAMMENSTILLINGSOPPGAVE,
            deadline=sum_deadline,
            label=f"Sammenstillingsoppgave til ansatte for {year}",
            year=year,
            recipient=Recipient.ANSATTE,
            files_from_myntos=True,
            done=None,
            done_by=None,
            note=(
                "Lovpålagt årsoppgave til hver ansatt (skatteforvaltningsloven § 7-12). "
                "Last ned PDF per ansatt fra a-meldingssiden."
            ),
            opprinnelig_frist=sum_orig,
            flyttet_grunn=sum_reason,
        )
        if _shown(summary_frist, today):
            found.append(summary_frist)

    return found


def _mva_from_loaded(
    company: Company,
    today: date,
    books_start: date | None,
    snapshot: CompanyRegisterSnapshot | None,
    setup: naering_module.Naeringer,
    filings: Sequence[MvaFiling],
    company_lines: Sequence[_ReportableLine],
    years: Sequence[int],
) -> list[Frist]:
    found: list[Frist] = []
    snapshot_unit = (
        snapshot.unit if snapshot is not None and isinstance(snapshot.unit, dict) else None
    )
    for naering in setup.all:
        closing, standing_terms = _filings_from_loaded(filings, naering, setup)
        latest_closed = max(closing, default=None)
        for year in years:
            for termin in naering.terminer(year):
                # Active for at least one day of the term: the term registration
                # starts in is the first melding, and a mid-term deregistration
                # still owes its closing melding. ``omvendtAvgiftsplikt`` applies
                # to companies NOT registered in Merverdiavgiftsregisteret, so it
                # skips the registration gate.
                is_omvendt = naering.category is Meldingskategori.OMVENDT_AVGIFTSPLIKT
                if not is_omvendt and not vatstatus.was_registered_during(
                    company, termin.start, termin.end
                ):
                    continue
                if company.wound_up_on is not None and termin.start > company.wound_up_on:
                    continue
                key = (year, termin.index)
                filing = closing.get(key)
                has_standing = key in standing_terms
                deadline, orig_deadline, shift_reason = termin.deadline_with_shift(naering.category)
                # Once a later term for the same melding has been delivered
                # (filed from Myntos or marked ``annet_program``), older unfiled
                # past-deadline terms were almost certainly filed elsewhere or
                # skipped. Omit them from ``frister`` so they stop nagging as
                # «Over fristen» (they remain visible on ``/mva/``).
                if (
                    filing is None
                    and deadline < today
                    and latest_closed is not None
                    and key < latest_closed
                ):
                    continue
                # When ``vat_registered_from`` was never typed in, Brønnøysund's
                # snapshot still knows when the company entered the VAT register
                # (or was founded). Drop pre-registration terms unless the books
                # actually carry a filing or reportable VAT for that term (e.g.
                # retroactive registration approved after the term ended).
                inferred_registered = is_omvendt or vatstatus.was_registered_during(
                    company, termin.start, termin.end, register_unit=snapshot_unit
                )
                has_activity: bool | None = None
                if not inferred_registered and filing is None and not has_standing:
                    has_activity = _term_has_vat_activity(
                        company, termin, naering, setup, company_lines
                    )
                    if not has_activity:
                        continue
                # Only a term wholly inside the books can be called missing: one
                # before them was the old program's, and nothing in Myntos says
                # whether it went.
                in_books = books_start is not None and termin.start >= books_start
                note = None
                if filing is not None:
                    done: bool | None = True
                    done_by: str | None = (
                        DoneBy.MYNTOS
                        if FilingStatus(filing.status).is_filed
                        else DoneBy.ANNET_PROGRAM
                    )
                elif in_books:
                    if deadline < today and not has_standing:
                        if has_activity is None:
                            has_activity = _term_has_vat_activity(
                                company, termin, naering, setup, company_lines
                            )
                        # Past deadline with nothing filed, no check/submission
                        # attempt, and zero reportable VAT in the books (0 kr).
                        # Leave ``done`` unknown so pre-registration,
                        # pre-migration, or empty 0 kr terms do not fill up
                        # «Frister» and «Neste frister» with false overdue rows.
                        done, done_by = (False, None) if has_activity else (None, None)
                    else:
                        done, done_by = False, None
                else:
                    done, done_by = None, None
                    note = (
                        "Perioden er fra før regnskapet i Myntos begynner. Er meldingen sendt "
                        "fra et annet program, kan du si det på mva-siden."
                    )
                label = f"Mva-melding for {termin.label}"
                if setup.is_split:
                    label += f", {naering.label.lower()}"
                frist = Frist(
                    kind=Kind.MVA_MELDING,
                    deadline=deadline,
                    label=label,
                    year=year,
                    recipient=Recipient.SKATTEETATEN,
                    files_from_myntos=True,
                    done=done,
                    done_by=done_by,
                    note=note,
                    termin=termin.index,
                    naering=naering.category.value if setup.is_split else None,
                    opprinnelig_frist=orig_deadline,
                    flyttet_grunn=shift_reason,
                )
                if _shown(frist, today):
                    found.append(frist)
    return found


def _register_year(value: object) -> int | None:
    """The year at the front of a register date or year string, or nothing."""
    if not isinstance(value, str) or len(value) < 4 or not value[:4].isdigit():
        return None
    return int(value[:4])


def _yearly_from_loaded(
    company: Company,
    today: date,
    snapshot: CompanyRegisterSnapshot | None,
    filed_skattemelding: set[int],
    filed_aksjonaer: set[int],
    filed_aarsregnskap: set[int],
) -> list[Frist]:
    if not rules.covers_yearly(company.organisation_form):
        return []
    unit = snapshot.unit if snapshot is not None and isinstance(snapshot.unit, dict) else {}
    # No duty for a year the company did not exist in. Stiftelsesdato first:
    # an AS exists from its founding, and is registered some days later.
    founded = _register_year(unit.get("established_on")) or _register_year(
        unit.get("registered_on")
    )
    years = range((today - WINDOW).year - 1, (today + WINDOW).year + 1)
    last_accounts = _register_year(unit.get("last_submitted_annual_accounts"))
    asked_on = snapshot.fetched_at.date() if snapshot is not None else None

    found: list[Frist] = []
    for year in years:
        if founded is not None and year < founded:
            continue
        # The last year of a wound-up company has no calendar date: its
        # skattemelding goes before the company is deleted
        # (docs/integrations/skatteetaten.md, «A dissolved company's last
        # year»), and the page says so instead of naming a day it is not.
        if company.wound_up_on is not None and year >= company.wound_up_on.year:
            continue
        for duty in rules.yearly(company.organisation_form, year):
            done, done_by = _yearly_done(
                duty,
                filed_skattemelding,
                filed_aksjonaer,
                filed_aarsregnskap,
                last_accounts,
                asked_on,
            )
            frist = Frist(
                kind=duty.kind,
                deadline=duty.deadline,
                label=duty.label,
                year=duty.year,
                recipient=duty.recipient,
                files_from_myntos=duty.files_from_myntos,
                done=done,
                done_by=done_by,
                note=duty.note,
                opprinnelig_frist=duty.opprinnelig_frist,
                flyttet_grunn=duty.flyttet_grunn,
            )
            if _shown(frist, today):
                found.append(frist)
    return found


def _yearly_done(
    duty: YearlyDeadline,
    filed_skattemelding: set[int],
    filed_aksjonaer: set[int],
    filed_aarsregnskap: set[int],
    last_accounts: int | None,
    asked_on: date | None,
) -> tuple[bool | None, str | None]:
    if duty.kind is Kind.SKATTEMELDING and duty.files_from_myntos:
        # Filed from Myntos is known. Not filed from Myntos is not «not filed»:
        # the first year in Myntos usually went from the old program.
        return (True, DoneBy.MYNTOS) if duty.year in filed_skattemelding else (None, None)
    if duty.kind is Kind.AKSJONAERREGISTEROPPGAVE and duty.files_from_myntos:
        return (True, DoneBy.MYNTOS) if duty.year in filed_aksjonaer else (None, None)
    if duty.kind is Kind.ARSREGNSKAP:
        if duty.files_from_myntos and duty.year in filed_aarsregnskap:
            return True, DoneBy.MYNTOS
        if last_accounts is not None:
            if last_accounts >= duty.year:
                return True, DoneBy.REGNSKAPSREGISTERET
            # Missing only when the register was asked after the deadline. Asked
            # before it, «not yet received» is what every company's answer says.
            if asked_on is not None and asked_on > duty.deadline:
                return False, None
    return None, None
