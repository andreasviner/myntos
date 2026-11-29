"""One company's deadlines for the coming year, and the ones it has missed.

The list is read, never stored: every fact in it is already somewhere else
(the MVA filings, the skattemelding filings, Brønnøysund's answer, the
company's settings), and a stored copy would be a second answer that goes
stale the moment one of them changes.

**The window** is today and the 365 days after it, so a company sees each
yearly duty once, and the whole of the next MVA year. Behind it, only what is
known to be missed, for at most a year: an MVA term the books cover with
nothing filed for it, or an årsregnskap Brønnøysund had not received when it
was asked after the deadline. A deadline that passed with the answer unknown
is left out rather than shown as missed; «Over fristen» on something filed
from another program is how a list like this stops being read.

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

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingStatus
from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingStatus
from myntos.auth.maskinporten.client import MaskinportenError, get_token_provider
from myntos.core.config import Settings, get_settings
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.frister import rules
from myntos.domain.frister.rules import Kind, Recipient, YearlyDeadline
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company, CompanyRegisterSnapshot, FinancialYear
from myntos.domain.ledger.vatstatus import registered_on
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.models import FilingStatus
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
    #: Statutory/original deadline when Skatteetaten has granted a moved or extended date.
    opprinnelig_frist: date | None = None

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


def _map_skatteetaten_kind(fristtype: str) -> Kind:
    low = fristtype.strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    if "mva" in low or "merverdiavgift" in low:
        return Kind.MVA_MELDING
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

    for item in remote:
        kind = _map_skatteetaten_kind(item.fristtype)
        idx = _match_computed_index(merged, matched, item, kind)
        remote_done = _is_remote_delivered(item.status)

        if idx is not None:
            matched.add(idx)
            existing = merged[idx]
            original: date | None = None
            if (
                item.opprinnelig_fristdato is not None
                and item.opprinnelig_fristdato != item.fristdato
            ):
                original = item.opprinnelig_fristdato
            elif existing.deadline != item.fristdato:
                original = existing.deadline

            done = existing.done
            done_by = existing.done_by
            if done is not True and remote_done:
                done = True
                done_by = DoneBy.SKATTEETATEN

            note = existing.note
            if original is not None and item.fristdato > original:
                orig_str = original.strftime("%d.%m.%Y")
                extension_note = f"Utsatt frist bekreftet av Skatteetaten (opprinnelig {orig_str})."
                note = f"{note} {extension_note}".strip() if note else extension_note

            merged[idx] = replace(
                existing,
                deadline=item.fristdato,
                kilde=FristKilde.SKATTEETATEN,
                opprinnelig_frist=original,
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
            termin=item.termin if kind is Kind.MVA_MELDING else None,
            naering=item.naering if kind is Kind.MVA_MELDING else None,
            kilde=FristKilde.SKATTEETATEN,
            opprinnelig_frist=original,
        )
        if _shown(extra, today):
            extras.append(extra)

    combined = [row for row in merged if _shown(row, today)] + extras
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
    snapshot = await ledger_service.get_register_snapshot(db, company=company)
    books_start = await db.scalar(
        select(func.min(FinancialYear.start_date)).where(FinancialYear.company_id == company.id)
    )
    found = [
        *await _mva(db, company, today, books_start),
        *await _yearly(db, company, today, snapshot),
    ]
    found.sort(key=lambda f: (f.deadline, f.label))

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
        if not frister_configured:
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

    return Frister(
        today=today,
        until=today + WINDOW,
        covers_yearly=rules.covers_yearly(company.organisation_form),
        register_checked_at=snapshot.fetched_at if snapshot is not None else None,
        wound_up_on=company.wound_up_on,
        frister=found,
        skatteetaten_status=skatteetaten_status,
        skatteetaten_melding=skatteetaten_melding,
        skatteetaten_systembruker_klar=systembruker_klar,
    )


async def _mva(
    db: AsyncSession, company: Company, today: date, books_start: date | None
) -> list[Frist]:
    if not company.vat_registered:
        return []
    setup = await naering_module.load(db, company)
    # A year's terms fall due from February to the following April (a yearly
    # primærnæring melding), so the year before the window can still reach it.
    years = list(range((today - WINDOW).year - 1, (today + WINDOW).year + 1))
    found: list[Frist] = []
    for naering in setup.all:
        closing = await mva_service.closing_filings(db, company, naering, setup, years)
        for year in years:
            for termin in naering.terminer(year):
                # Registered by the term's last day: the term registration
                # starts in is the first melding, with the days before it in.
                if not registered_on(company, termin.end):
                    continue
                if company.wound_up_on is not None and termin.start > company.wound_up_on:
                    continue
                filing = closing.get((year, termin.index))
                # Only a term wholly inside the books can be called missing: one
                # before them was the old program's, and nothing in Myntos says
                # whether it went.
                in_books = books_start is not None and termin.start >= books_start
                note = None
                if filing is not None:
                    done: bool | None = True
                    done_by = (
                        DoneBy.MYNTOS
                        if FilingStatus(filing.status).is_filed
                        else DoneBy.ANNET_PROGRAM
                    )
                elif in_books:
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
                    deadline=termin.deadline(naering.category),
                    label=label,
                    year=year,
                    recipient=Recipient.SKATTEETATEN,
                    files_from_myntos=True,
                    done=done,
                    done_by=done_by,
                    note=note,
                    termin=termin.index,
                    naering=naering.category.value if setup.is_split else None,
                )
                if _shown(frist, today):
                    found.append(frist)
    return found


def _register_year(value: object) -> int | None:
    """The year at the front of a register date or year string, or nothing."""
    if not isinstance(value, str) or len(value) < 4 or not value[:4].isdigit():
        return None
    return int(value[:4])


async def _yearly(
    db: AsyncSession,
    company: Company,
    today: date,
    snapshot: CompanyRegisterSnapshot | None,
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
    filed_skattemelding = set(
        await db.scalars(
            select(SkattemeldingFiling.year).where(
                SkattemeldingFiling.company_id == company.id,
                SkattemeldingFiling.status.in_(_FILED_SKATTEMELDING),
            )
        )
    )
    filed_aksjonaer = set(
        await db.scalars(
            select(AksjonaerFiling.year).where(
                AksjonaerFiling.company_id == company.id,
                AksjonaerFiling.status.in_(_FILED_AKSJONAER),
            )
        )
    )
    filed_aarsregnskap = set(
        await db.scalars(
            select(AarsregnskapFiling.year).where(
                AarsregnskapFiling.company_id == company.id,
                AarsregnskapFiling.status.in_(_FILED_AARSREGNSKAP),
            )
        )
    )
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
