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
from dataclasses import replace
from datetime import date, timedelta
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
from myntos.domain.frister.mva_deadlines import (
    _ZERO,
    _collect_mva_line_window,
    _filings_from_loaded,
    _mva_and_zero_terms_from_loaded,
    _mva_from_loaded,
    _naeringer_from_loaded,
    _ReportableLine,
    _term_has_vat_activity,
    effective_period_types_from_loaded,
    filter_delivered_zero_mva_terms,
)
from myntos.domain.frister.rules import Kind, Recipient
from myntos.domain.frister.types import (
    WINDOW,
    DoneBy,
    Frist,
    Frister,
    FristKilde,
    UnmarkedZeroMvaTerm,
    _shown,
)
from myntos.domain.frister.yearly_deadlines import (
    _register_year,
    _yearly_done,
    _yearly_from_loaded,
)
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
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.melding import TaxedLine
from myntos.domain.mva.models import (
    MvaFiling,
    MvaSecondNaering,
    MvaSecondNaeringAccount,
)
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import frister as ske_frister
from myntos.integrations.skatteetaten.frister import SkatteetatenFrist
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus

logger = logging.getLogger(__name__)

_FILED_SKATTEMELDING = [s.value for s in SkattemeldingStatus if s.is_filed]
_FILED_AKSJONAER = [s.value for s in AksjonaerFilingStatus if s.is_filed]
_FILED_AARSREGNSKAP = [s.value for s in AarsregnskapFilingStatus if s.is_filed]
_FORSKUDD_TERMIN_RE = re.compile(r"(\d+)\.\s*termin", re.IGNORECASE)

__all__ = [
    "WINDOW",
    "_ZERO",
    "DoneBy",
    "Frist",
    "FristKilde",
    "Frister",
    "UnmarkedZeroMvaTerm",
    "_ReportableLine",
    "_filings_from_loaded",
    "_mva_from_loaded",
    "_naeringer_from_loaded",
    "_register_year",
    "_shown",
    "_term_has_vat_activity",
    "_yearly_done",
    "_yearly_from_loaded",
    "effective_period_types_from_loaded",
    "for_companies",
    "for_company",
    "is_frister_available",
    "merge_skatteetaten_frister",
]


def is_frister_available(settings: Settings | None = None) -> bool:
    """Whether Maskinporten + Skatteetaten Frister API are configured."""
    cfg = settings or get_settings()
    has_mp_key = cfg.maskinporten_key_material is not None or cfg.maskinporten_key_file is not None
    return bool(
        (cfg.maskinporten_client_id or "").strip() and has_mp_key and ske_frister.is_configured(cfg)
    )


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
                delivered_mva = [
                    (int(item.aar), int(item.termin), item.naering)
                    for item in remote
                    if _map_skatteetaten_kind(item.fristtype) is Kind.MVA_MELDING
                    and _is_remote_delivered(item.status)
                    and item.aar is not None
                    and item.termin is not None
                ]
                if base.unmarked_zero_mva_terms and delivered_mva:
                    base = replace(
                        base,
                        unmarked_zero_mva_terms=filter_delivered_zero_mva_terms(
                            base.unmarked_zero_mva_terms, delivered_mva
                        ),
                    )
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
        (
            setup_by_company,
            companies_needing_lines,
            min_line_date,
            max_line_date,
        ) = _collect_mva_line_window(
            vat_ids,
            by_id,
            second_by_company,
            second_accounts_by_company,
            snapshots,
            books_starts,
            mva_filings_by_company,
            years,
            today,
        )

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
    sent_amelding_by_company: dict[int, set[tuple[int, int]]] = {}
    rejected_latest_by_company: dict[int, set[tuple[int, int]]] = {}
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
                )
                .where(
                    AmeldingSubmission.company_id.in_(payroll_company_ids),
                    AmeldingSubmission.status.in_(
                        (
                            AmeldingStatus.GODKJENT.value,
                            AmeldingStatus.SENDT.value,
                            AmeldingStatus.AVVIST.value,
                            AmeldingStatus.ANNET_PROGRAM.value,
                            AmeldingStatus.OPPHEVET.value,
                        )
                    ),
                )
                .order_by(AmeldingSubmission.id.desc())
            )
        ).all():
            ym_key = (int(yr), int(mo))
            cid_int = int(cid)
            if st == AmeldingStatus.GODKJENT.value:
                accepted_amelding_by_company.setdefault(cid_int, set()).add(ym_key)
            elif st == AmeldingStatus.SENDT.value:
                if ym_key not in rejected_latest_by_company.get(cid_int, ()):
                    sent_amelding_by_company.setdefault(cid_int, set()).add(ym_key)
            elif st == AmeldingStatus.AVVIST.value:
                if ym_key not in sent_amelding_by_company.get(cid_int, ()):
                    rejected_latest_by_company.setdefault(cid_int, set()).add(ym_key)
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
        unmarked_zero: list[UnmarkedZeroMvaTerm] = []
        if company.id in setup_by_company:
            mva_rows, unmarked_zero = _mva_and_zero_terms_from_loaded(
                company,
                today,
                books_starts.get(company.id),
                snapshot,
                setup_by_company[company.id],
                mva_filings_by_company.get(company.id, ()),
                reportable_lines_by_company.get(company.id, ()),
                years,
            )
            found.extend(mva_rows)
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
                    sent_amelding=sent_amelding_by_company.get(company.id, set()),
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
            unmarked_zero_mva_terms=tuple(unmarked_zero),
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
    *,
    sent_amelding: set[tuple[int, int]] | frozenset[tuple[int, int]] = frozenset(),
) -> list[Frist]:
    """Build monthly A-melding and annual Sammenstillingsoppgave deadlines.

    - Months accepted from Myntos, sent from Myntos and awaiting A03 feedback,
      marked ``annet_program``, or confirmed in a fetched Skatteetaten A07
      report count as met (``done=True``, never overdue).
    - A sent (``sendt``) A-melding awaiting A03 feedback remains visible with a
      clear note rather than showing as overdue, so the user is not prompted to
      send a duplicate A-melding while Skatteetaten is processing it.
    - A past-deadline month with a posted ``PayrollRun`` in Myntos and no
      accepted/sent/external filing stays visible as overdue (``done=False``)
      even after a later month has been filed, so a skipped A-melding never
      vanishes silently from ``/frister``.
    - A past-deadline month with no posted ``PayrollRun`` in Myntos stays
      ``done=None`` (unknown) rather than «Over fristen», because a migrated
      company with historical ``Employment.start_date`` values almost certainly
      filed pre-Myntos months from its previous program or Altinn.
    """
    found: list[Frist] = []
    books_start_ym = (books_start.year, books_start.month) if books_start is not None else None

    for year in years:
        for month in range(1, 13):
            ym = (year, month)
            if ym < activity_start:
                continue
            if company.wound_up_on is not None and date(year, month, 1) > company.wound_up_on:
                continue
            am_deadline, am_orig, am_reason = rules.a_melding_deadline_with_shift(year, month)
            am_note: str | None = None
            awaiting_a03 = False
            if ym in accepted_amelding:
                done: bool | None = True
                done_by: str | None = DoneBy.MYNTOS
            elif ym in sent_amelding:
                done = True
                done_by = DoneBy.MYNTOS
                am_note = "Sendt fra Myntos, venter på tilbakemelding (A03) fra Skatteetaten."
                awaiting_a03 = True
            elif ym in elsewhere_amelding:
                done = True
                done_by = (
                    DoneBy.SKATTEETATEN if elsewhere_amelding[ym] == "a07" else DoneBy.ANNET_PROGRAM
                )
            elif ym in a07_confirmed_amelding:
                done = True
                done_by = DoneBy.SKATTEETATEN
            elif am_deadline < today:
                # Past deadline with nothing filed in Myntos or confirmed via A07:
                # flag as missed whenever Myntos holds a posted payroll run for the
                # month (even if a later month was filed). Months without a posted
                # run stay unknown so pre-migration months never create false alerts.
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
                note=am_note,
                termin=month,
                opprinnelig_frist=am_orig,
                flyttet_grunn=am_reason,
            )
            if _shown(frist, today) or (awaiting_a03 and today - WINDOW <= am_deadline < today):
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
