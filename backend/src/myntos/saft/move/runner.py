"""Year-by-year streaming move execution: opening balance, setup, and voucher posting."""

from __future__ import annotations

import logging
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.arsoppgjor import opening
from myntos.domain.arsoppgjor.errors import (
    InvalidOpeningBalanceError,
    OpeningBalanceNotAllowedError,
)
from myntos.domain.arsoppgjor.findings import Finding, Severity, blocking, feil, merknad
from myntos.domain.ledger import kontoplan, landbruk, period_locks
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import (
    Account,
    AccountGrouping,
    Company,
    CompanyBankAccount,
    FinancialYear,
)
from myntos.saft import codes as saft_codes
from myntos.saft.errors import InvalidSaftFileError, SaftWrongYearError
from myntos.saft.mapping import (
    AccountMappingChoice,
    build_source_account_summaries,
    load_company_mappings,
    propose_bank_splits,
)
from myntos.saft.move.ordering import order_files
from myntos.saft.move.setup import (
    _add_accounts,
    _add_dimensions,
    _add_parties,
    _has_books_before,
    _mark_bank_accounts,
    _merge_accounts,
    _merge_dimensions,
    _merge_parties,
    _moved,
    record_observed_rates,
)
from myntos.saft.move.types import (
    _RESOLVED_BY_ADDING,
    MAX_TOTAL_LINES,
    ZERO,
    MoveReport,
    OpeningAction,
    OpeningReport,
    ProgressCallback,
    SourceFile,
    YearFinding,
    YearReport,
)
from myntos.saft.opening_import import AccountToAdd, PartyToAdd, from_balances
from myntos.saft.voucher_import import DimensionToAdd, account_map, plan, post

logger = logging.getLogger(__name__)

# A year ends at midnight in Norway.
_OSLO = ZoneInfo("Europe/Oslo")


def _max_total_lines() -> int:
    pkg = sys.modules.get("myntos.saft.move")
    return (
        int(getattr(pkg, "MAX_TOTAL_LINES", MAX_TOTAL_LINES))
        if pkg is not None
        else MAX_TOTAL_LINES
    )


async def _open_preview_earlier_years(
    db: AsyncSession, company: Company, first_file: int, first_before: int
) -> list[int]:
    """Insert preview-only ``FinancialYear`` and ``AccountGrouping`` rows without row locks.

    Unlike :func:`ledger_service.open_earlier_years`, this never executes
    ``UPDATE`` against existing ``TaxRate`` or ``Account`` rows, so read-only
    previews never take exclusive row locks on live company metadata.
    """
    if first_file >= first_before:
        return []
    accounts = list(await db.scalars(select(Account).where(Account.company_id == company.id)))
    later_groupings: dict[int, AccountGrouping] = {}
    for grp in await db.scalars(
        select(AccountGrouping)
        .join(Account, Account.id == AccountGrouping.account_id)
        .where(
            Account.company_id == company.id,
            AccountGrouping.financial_year >= first_before,
        )
        .order_by(AccountGrouping.financial_year)
    ):
        later_groupings.setdefault(grp.account_id, grp)

    opened: list[int] = []
    for yr in range(first_file, first_before):
        db.add(
            FinancialYear(
                company_id=company.id,
                year=yr,
                start_date=date(yr, 1, 1),
                end_date=date(yr, 12, 31),
            )
        )
        for account in accounts:
            inherited = later_groupings.get(account.id)
            if inherited is not None and not saft_codes.is_choosable_grouping(
                yr, inherited.grouping_category, inherited.grouping_code
            ):
                inherited = None
            db.add(kontoplan.grouping_for_new_year(account, inherited, yr))
        opened.append(yr)
    await db.flush()
    return opened


async def apply(
    db: AsyncSession,
    *,
    company: Company,
    files: Sequence[SourceFile],
    fra_aar: int | None = None,
    til: date | None = None,
    created_by_user_id: int | None = None,
    may_chart: bool = True,
    today: date | None = None,
    on_year: ProgressCallback | None = None,
    account_mappings: Mapping[str, AccountMappingChoice] | None = None,
    preview: bool = False,
) -> MoveReport:
    """Bring every year in ``files`` over, one year at a time, and say what was done.

    Nothing is committed: the caller commits when :attr:`MoveReport.postable`,
    and rolls back otherwise or to preview. Each year's vouchers are loaded on
    demand (:meth:`SourceFile.load`), planned, posted (flushed and expunged from
    the session identity map), and discarded before the next year is read, so
    multi-decade imports stay flat in memory while keeping one atomic database
    transaction.

    When ``preview`` is False (actual posting), acquires ``Company FOR UPDATE``
    strictly before any ``FinancialYear``, ``TaxRate``, or ``Account`` mutation
    so lock ordering stays canonical and AB-BA deadlocks cannot occur. When
    ``preview`` is True (rolled-back read-only review), avoids acquiring
    ``Company FOR UPDATE`` / ``FinancialYear FOR UPDATE`` and avoids updating
    existing ``TaxRate`` / ``Account`` rows so live writes never stall.
    """
    by_year = order_files(company, files, fra_aar=fra_aar)
    years = list(by_year)
    today = today or utc_now().astimezone(_OSLO).date()
    first_file, last_file = years[0], years[-1]
    findings: list[YearFinding] = []

    def note(finding: Finding, year: int | None = None) -> None:
        findings.append(YearFinding(year, finding))

    if not preview:
        # Canonical lock order: acquire Company FOR UPDATE on an open company
        # before any TaxRate, Account, FinancialYear, or Transaction mutation.
        locked = await db.scalar(
            select(Company.id)
            .where(Company.id == company.id, Company.closed_at.is_(None))
            .with_for_update()
        )
        if locked is None:
            raise CompanyNotFoundError("finner ikke selskapet")

    first_row = await opening.first_year(db, company)
    first_before = first_row.year if first_row is not None else None
    state = await opening.state(db, company=company)
    standing = state.standing

    # --- The years ------------------------------------------------------------------
    closed = set(
        await db.scalars(
            select(FinancialYear.year).where(
                FinancialYear.company_id == company.id, FinancialYear.closed_at.is_not(None)
            )
        )
    )
    if first_before is not None and first_file < first_before and closed:
        raise SaftWrongYearError(
            f"regnskapsåret {min(closed)} er avsluttet i Myntos. År før {first_before} kan bare "
            f"hentes inn mens årene etter er åpne, fordi de endrer saldoene de startet med: "
            f"gjenåpne {max(closed)} under Årsavslutning først"
        )
    if (
        first_before is not None
        and first_file > first_before
        and standing is None
        and not await _has_books_before(db, company, first_file)
    ):
        raise SaftWrongYearError(
            f"regnskapet i Myntos starter i {first_before}, men filene starter i {first_file}. "
            f"Last opp filene fra og med {first_before}, så kommer inngående balanse fra den "
            "første av dem"
        )
    # Open earlier years upfront without loading all vouchers into memory;
    # in preview mode insert only FinancialYear/AccountGrouping rows without
    # updating existing TaxRate/Account rows so live writes are never blocked.
    if first_before is not None:
        opened = (
            await _open_preview_earlier_years(db, company, first_file, first_before)
            if preview
            else await ledger_service.open_earlier_years(db, company, first_file)
        )
    else:
        opened = []
    for year in years:
        if year not in closed:
            opened_now = await db.scalar(
                select(FinancialYear.id).where(
                    FinancialYear.company_id == company.id, FinancialYear.year == year
                )
            )
            if opened_now is None:
                await ledger_service.ensure_financial_year(db, company, year)
                opened.append(year)
    first_after = min(first_file, first_before) if first_before is not None else first_file
    created = date(first_after, 1, 1)

    account_groups: list[Sequence[AccountToAdd]] = []
    party_groups: list[Sequence[PartyToAdd]] = []
    dimension_groups: list[Sequence[DimensionToAdd]] = []

    # --- Opening balance setup (header + MasterFiles only) --------------------------
    action: OpeningAction | None = None
    first_balances = by_year[first_file].balances
    all_balances = [by_year[year].balances for year in years]
    existing_accounts_before: dict[str, Account] = {
        account.account_number: account
        for account in await db.scalars(select(Account).where(Account.company_id == company.id))
    }
    company_bank_accounts = list(
        await db.scalars(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id)
        )
    )
    is_farm = landbruk.is_enabled(company)
    opens_at_zero = not any(a.opening for a in first_balances.accounts) and not any(
        p.opening for p in first_balances.parties
    )
    if first_file == first_after:
        if standing is not None and standing.transaction_date.year == first_file:
            action = "keep"
        elif opens_at_zero:
            action = "none"
        elif standing is None:
            action = "post"
        else:
            action = "replace"
    moves = (
        account_map(standing, first_balances.accounts)
        if standing is not None and action == "replace"
        else {}
    )
    all_source_accounts_flat = [acc for bal in all_balances for acc in bal.accounts]
    standing_moves = account_map(standing, all_source_accounts_flat) if standing is not None else {}
    standing_choices: dict[str, AccountMappingChoice] = {
        src: AccountMappingChoice(target_number=tgt) for src, tgt in standing_moves.items()
    }
    if account_mappings is None:
        saved_mappings = await load_company_mappings(db, company)
        base_mappings = {**standing_choices, **saved_mappings}
        effective_mappings = propose_bank_splits(
            all_balances,
            existing_accounts=existing_accounts_before,
            company_bank_accounts=company_bank_accounts,
            saved_mappings=base_mappings,
            is_farm=is_farm,
        )
    else:
        # Preserve standing opening-balance moves unless explicitly overridden.
        effective_mappings = {**standing_choices, **account_mappings}

    if action in ("post", "replace"):
        opening_needs = await from_balances(
            db,
            company=company,
            found=first_balances,
            account_mappings=effective_mappings,
        )
        if opening_needs.accounts_to_add:
            account_groups.append(opening_needs.accounts_to_add)
            if may_chart:
                await _add_accounts(
                    db,
                    company,
                    opening_needs.accounts_to_add,
                    created=created,
                    user_id=created_by_user_id,
                )
        if opening_needs.parties_to_add:
            party_groups.append(opening_needs.parties_to_add)
            await _add_parties(db, company, opening_needs.parties_to_add)

    # Mark bank accounts already in the chart (including accounts added for the
    # opening balance above) BEFORE re-reading the opening balance below so its
    # own merknad sees them marked and stays quiet. In preview mode we compute
    # the markings without mutating existing Account rows.
    bank_findings, bank_marked_targets = await _mark_bank_accounts(
        db,
        company,
        all_balances,
        may_chart=may_chart,
        account_mappings=effective_mappings,
        mutate=not preview,
    )
    for finding in bank_findings:
        note(finding)

    # --- Posting the opening balance ------------------------------------------------
    opening_report: OpeningReport | None = None
    merged_finding_emitted = False
    if action == "keep" and standing is not None:
        opening_report = OpeningReport(
            year=first_file,
            action="keep",
            replaces=None,
            replaces_year=None,
            lines=len(standing.lines),
            total=standing.total,
        )
    elif action in ("post", "replace"):
        read = await from_balances(
            db,
            company=company,
            found=first_balances,
            account_mappings=effective_mappings,
        )
        lines = _moved(read.lines, moves)
        for finding in read.review.findings:
            # The review's own refusals come back from the posting below, for
            # the lines as moved; only the file's notes are read from here.
            if finding.severity is Severity.MERKNAD:
                if (
                    preview
                    and may_chart
                    and finding.code == "bankkonto_utenfor_1920"
                    and any(
                        f"konto {num} " in finding.message.lower() for num in bank_marked_targets
                    )
                ):
                    continue
                if finding.code == "kontoer_slatt_sammen":
                    merged_finding_emitted = True
                note(finding, first_file)
        if preview:
            # Read-only opening validation: never acquire Company/FinancialYear FOR UPDATE.
            first_fy = await opening.first_year(db, company)
            if first_fy is None:
                note(
                    feil("aar_ikke_tillatt", "Selskapet har ikke noe regnskapsår."),
                    first_file,
                )
            elif first_fy.closed_at is not None:
                note(
                    feil(
                        "aar_ikke_tillatt",
                        f"Regnskapsåret {first_fy.year} er avsluttet, og inngående balanse kan "
                        "bare føres i et åpent år. Gjenåpne året først hvis balansen må rettes.",
                    ),
                    first_file,
                )
            else:
                checked = await opening.review(db, company=company, lines=lines)
                for finding in blocking(checked.findings):
                    if finding.code not in _RESOLVED_BY_ADDING or not may_chart:
                        note(finding, first_file)
                if not blocking(checked.findings):
                    if action == "replace" and standing is not None:
                        await period_locks.require_period_open(
                            db, company=company, on=standing.transaction_date
                        )
                    await period_locks.require_period_open(
                        db, company=company, on=first_fy.start_date
                    )
        else:
            try:
                await opening.post_opening(
                    db,
                    company=company,
                    lines=lines,
                    correct=action == "replace",
                    created_by_user_id=created_by_user_id,
                )
            except InvalidOpeningBalanceError as error:
                for finding in error.findings:
                    if finding.code not in _RESOLVED_BY_ADDING or not may_chart:
                        note(finding, first_file)
            except OpeningBalanceNotAllowedError as error:
                note(
                    feil("aar_ikke_tillatt", f"{str(error)[:1].upper()}{str(error)[1:]}."),
                    first_file,
                )
        opening_report = OpeningReport(
            year=first_file,
            action=action,
            replaces=standing.voucher_no if standing is not None else None,
            replaces_year=standing.transaction_date.year if standing is not None else None,
            lines=len(lines),
            total=sum((line.debit for line in lines), ZERO),
        )
        if action == "replace" and standing is not None:
            moved_text = (
                " Kontoene du hadde flyttet i den, er flyttet i den nye også ("
                + ", ".join(f"{source} på {target}" for source, target in sorted(moves.items()))
                + ")."
                if moves
                else ""
            )
            note(
                merknad(
                    "inngaende_balanse_flyttes",
                    f"Inngående balanse for {standing.transaction_date.year} (bilag "
                    f"{standing.voucher_no}) reverseres, og en ny føres per 1. januar "
                    f"{first_file} fra filen for {first_file}. "
                    f"{standing.transaction_date.year} åpner da med det "
                    f"{standing.transaction_date.year - 1} sluttet med i Myntos." + moved_text,
                ),
                first_file,
            )
    elif action == "none":
        replaced = standing if standing is not None else None
        if replaced is not None:
            if preview:
                await period_locks.require_period_open(
                    db, company=company, on=replaced.transaction_date
                )
            else:
                await opening.reverse_opening(
                    db, company=company, created_by_user_id=created_by_user_id
                )
        opening_report = OpeningReport(
            year=first_file,
            action="none",
            replaces=replaced.voucher_no if replaced is not None else None,
            replaces_year=replaced.transaction_date.year if replaced is not None else None,
            lines=0,
            total=ZERO,
        )
        note(
            merknad(
                "ingen_inngaende_saldoer",
                f"Filen for {first_file} har ingen saldoer per 1. januar: regnskapet i det gamle "
                f"programmet startet i {first_file}, og det starter på null her også. Alt står i "
                "bilagene."
                + (
                    f" Inngående balanse for {replaced.transaction_date.year} (bilag "
                    f"{replaced.voucher_no}) reverseres, fordi {replaced.transaction_date.year} nå "
                    f"åpner med det {replaced.transaction_date.year - 1} sluttet med."
                    if replaced is not None
                    else ""
                ),
            ),
            first_file,
        )
    elif first_before is not None and first_file > first_before:
        note(
            merknad(
                "aapning_fra_myntos",
                f"{first_file} åpner med det {first_file - 1} sluttet med i Myntos. Saldoene per "
                f"1. januar {first_file} i filen brukes ikke.",
            ),
            first_file,
        )
    if opened and first_before is not None and first_after < first_before:
        note(
            merknad(
                "aar_lagt_til",
                f"Regnskapet i Myntos starter i {first_after}, ikke i {first_before}: "
                + ", ".join(str(year) for year in sorted(opened) if year < first_before)
                + " legges til foran.",
            )
        )

    # --- Streaming the years one at a time ------------------------------------------
    reports: list[YearReport] = []
    vat_filed = False
    added_voucher_accounts = False
    observed: dict[str, set[Decimal]] = {}
    total_lines = 0
    max_total_lines = _max_total_lines()
    source_line_counts: dict[str, int] = defaultdict(int)

    for index, year in enumerate(years):
        source = by_year[year]
        balances = source.balances
        if year in closed:
            note(
                feil(
                    "aaret_er_avsluttet",
                    f"Regnskapsåret {year} er avsluttet i Myntos, og bilag kan bare føres i et "
                    "åpent år. Gjenåpne det under Årsavslutning, eller ta filen for året ut av "
                    "opplastingen.",
                ),
                year,
            )
            continue
        if on_year is not None:
            await on_year(year, index, len(years), source.name)

        entries = await source.load()
        total_lines += sum(len(tx.lines) for tx in entries.transactions)
        if total_lines > max_total_lines:
            logger.error(
                "SAF-T import rejected: cumulative voucher lines exceeded MAX_TOTAL_LINES "
                "(lines=%d, limit=%d, years=%d)",
                total_lines,
                max_total_lines,
                len(years),
            )
            limit_fmt = f"{max_total_lines:,}".replace(",", "\u00a0")
            raise InvalidSaftFileError(
                f"filene har til sammen mer enn {limit_fmt} bilagslinjer, som er flere enn "
                "Myntos fører i en import. Velg et senere startår under «Flere valg» for å "
                "hente inn færre år om gangen"
            )
        if first_before is not None and year < first_before:
            record_observed_rates(entries, observed)

        year_til = til if year == last_file else None
        planned = await plan(
            db,
            company=company,
            found=entries,
            til=year_til,
            year=year,
            require_opening=False,
            account_mappings=effective_mappings,
        )
        added_here = False
        if planned.accounts_to_add:
            account_groups.append(planned.accounts_to_add)
            if may_chart:
                await _add_accounts(
                    db,
                    company,
                    planned.accounts_to_add,
                    created=created,
                    user_id=created_by_user_id,
                )
                added_here = True
                added_voucher_accounts = True
        if planned.parties_to_add:
            party_groups.append(planned.parties_to_add)
            await _add_parties(db, company, planned.parties_to_add)
            added_here = True
        if planned.dimensions_to_add:
            dimension_groups.append(planned.dimensions_to_add)
            if may_chart:
                await _add_dimensions(db, company, planned.dimensions_to_add, preview=preview)
                added_here = True
        if added_here:
            planned = await plan(
                db,
                company=company,
                found=entries,
                til=year_til,
                year=year,
                require_opening=False,
                account_mappings=effective_mappings,
            )

        for src_id, count in planned.source_line_counts.items():
            source_line_counts[src_id] += count

        for finding in planned.findings:
            if finding.code in _RESOLVED_BY_ADDING and may_chart:
                continue
            if finding.code == "mva_meldinger_sendt":
                vat_filed = True
                continue
            if finding.code == "kontoer_slatt_sammen":
                if merged_finding_emitted:
                    continue
                merged_finding_emitted = True
            note(finding, year)
        if planned.postable:
            await post(
                db,
                company=company,
                found=entries,
                til=planned.through,
                created_by_user_id=created_by_user_id,
                year=year,
                planned=planned,
                lock_company=False,
                preview=preview,
            )
        reports.append(
            YearReport(
                year=year,
                file_name=source.name,
                software=balances.software,
                start=balances.start,
                end=balances.end,
                # Tripletex writes the whole year as the selection whenever the
                # file was taken; a year still running is not complete.
                complete=balances.end == date(year, 12, 31) and date(year, 12, 31) < today,
                through=planned.through,
                opened=year in opened,
                vouchers=len(planned.vouchers),
                lines=planned.line_count,
                first_date=planned.first_date,
                last_date=planned.last_date,
                already_imported=planned.already_imported,
                later=planned.later,
                months=planned.months,
                software_id=balances.software_id,
            )
        )
        # Drop this year's parsed vouchers and plan before reading the next year.
        del entries, planned

    accounts_to_add = _merge_accounts(account_groups)
    parties_to_add = _merge_parties(party_groups)
    dimensions_to_add = _merge_dimensions(dimension_groups)

    if accounts_to_add and not may_chart:
        note(
            feil(
                "kontoplan_krever_administrator",
                f"Filene fører på {len(accounts_to_add)} kontoer som ikke er i kontoplanen, og "
                "bare en administrator eller eier kan legge til kontoer. Be en av dem om å føre "
                "regnskapet fra filene.",
            )
        )
    if dimensions_to_add and not may_chart:
        note(
            feil(
                "dimensjoner_krever_administrator",
                f"Filene fører på {len(dimensions_to_add)} avdelinger eller produkter som ikke er "
                "satt opp i Myntos, og bare en administrator eller eier kan sette dem opp. Be en "
                "av dem om å føre regnskapet fra filene.",
            )
        )
    if added_voucher_accounts:
        more_bank_findings, more_bank_marked = await _mark_bank_accounts(
            db,
            company,
            all_balances,
            may_chart=may_chart,
            account_mappings=effective_mappings,
            mutate=not preview,
        )
        bank_marked_targets |= more_bank_marked
        for finding in more_bank_findings:
            note(finding)
    if not preview and first_before is not None and first_file < first_before and observed:
        await ledger_service.extend_observed_tax_rates(
            db,
            company,
            first=first_file,
            old_first=first_before,
            observed_rates=observed,
        )

    auto_split_pairs = [
        (src, choice.target_number)
        for src, choice in sorted(effective_mappings.items())
        if choice.auto_split
    ]
    if auto_split_pairs:
        note(
            merknad(
                "bankkontoer_fordelt",
                "Filen har flere bankkontoer under samme hovedkonto, og Myntos foreslår egne "
                "bankkontoer ("
                + ", ".join(f"{src} til {tgt}" for src, tgt in auto_split_pairs[:5])
                + (" …" if len(auto_split_pairs) > 5 else "")
                + ") så hver bankkonto beholder egen saldo og egne bilag. Du kan endre eller "
                "slå dem sammen under «Bankkontoer i filen» før føring.",
            )
        )

    if vat_filed:
        note(
            merknad(
                "mva_meldinger_sendt",
                "Bilagene har mva, og Mva-siden i Myntos regner dem med i terminene sine. Har "
                "det gamle programmet sendt mva-meldingen for en termin, skal den ikke sendes på "
                "nytt fra Myntos: merk den «Sendt fra et annet program» på Mva-siden, der Myntos "
                "foreslår terminene det gamle programmet gjorde opp.",
            )
        )
    previous = [report.year for report in reports if report.complete and report.year < last_file]
    if previous:
        note(
            merknad(
                "tidligere_aar_aapne",
                "Årene "
                + ", ".join(str(year) for year in previous)
                + " er ferdige i det gamle programmet, men åpne i Myntos. Avslutt dem under "
                "Årsavslutning, eldste først: skatten og disponeringen det gamle programmet "
                "førte, blir stående, og Myntos fører bare det som mangler.",
            )
        )

    added_lookup = {add.number: (add.description, add.is_bank_account) for add in accounts_to_add}
    source_accounts, unused_source_accounts = build_source_account_summaries(
        all_balances,
        line_counts=source_line_counts,
        effective_mappings=effective_mappings,
        existing_accounts=existing_accounts_before,
        added_accounts=added_lookup,
        bank_marked_targets=bank_marked_targets,
        is_farm=is_farm,
    )

    return MoveReport(
        years=reports,
        opening=opening_report,
        first_year_before=first_before,
        first_year_after=first_after,
        years_opened=sorted(opened),
        accounts_to_add=accounts_to_add,
        parties_to_add=parties_to_add,
        dimensions_to_add=dimensions_to_add,
        findings=findings,
        source_accounts=source_accounts,
        account_mappings=effective_mappings,
        unused_source_accounts=unused_source_accounts,
    )
