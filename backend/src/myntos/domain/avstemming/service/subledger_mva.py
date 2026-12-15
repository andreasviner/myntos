"""Checks 2, 3 & 4: Kundereskontro (1500), Leverandørreskontro (2400), and MVA (2700-2740)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.avstemming.service.types import (
    CheckStatus,
    DetailMetric,
    MvaCheckDetails,
    MvaTermRow,
    ReconciliationCheck,
    _fmt_nok,
)
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger import statutory, vatstatus
from myntos.domain.ledger.chart import (
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import reconciliation as mva_reconciliation
from myntos.domain.mva import service as mva_service


async def _check_subledger(
    db: AsyncSession,
    company: Company,
    *,
    party_type: PartyType,
    year: int,
    as_of: date,
) -> tuple[ReconciliationCheck, statutory.SubledgerReport]:
    report = await statutory.subledger(
        db,
        company=company,
        party_type=party_type,
        as_of=as_of,
        period_start=date(year, 1, 1),
    )
    is_customer = party_type is PartyType.KUNDE
    open_items_count = sum(len(p.open_items) for p in report.parties)
    overdue_total = (
        report.totals.aging.dager_1_30
        + report.totals.aging.dager_31_60
        + report.totals.aging.dager_61_90
        + report.totals.aging.over_90
    ).quantize(ORE)

    if is_customer:
        code = "kundereskontro"
        title = "Kundereskontro (1500)"
        accounts = report.control_accounts or (RECEIVABLES_ACCOUNT,)
        href = "/faktura/"
        label = "Åpne fakturaer"
        party_word = "kunder"
        item_word = "åpne kundefakturaer"
    else:
        code = "leverandorreskontro"
        title = "Leverandørreskontro (2400)"
        accounts = report.control_accounts or (PAYABLES_ACCOUNT,)
        href = "/leverandorfaktura/"
        label = "Åpne leverandørfakturaer"
        party_word = "leverandører"
        item_word = "åpne leverandørfakturaer"

    issues: list[str] = []
    if not report.reconciles:
        issues.append(
            f"Ufordelt differanse på {_fmt_nok(report.unallocated_balance)} på samlekonto "
            f"{', '.join(accounts)} som mangler kobling til part."
        )
    if overdue_total > ZERO:
        issues.append(f"Herav forfalt per {as_of:%d.%m.%Y}: {_fmt_nok(overdue_total)}.")

    status: CheckStatus = "avstemt" if report.reconciles else "avvik"
    if report.reconciles:
        summary = (
            f"Hovedbok ({_fmt_nok(report.control_account_balance)}) stemmer på øret med "
            f"{open_items_count} {item_word} fordelt på {len(report.parties)} {party_word}."
        )
    else:
        summary = issues[0]

    check = ReconciliationCheck(
        code=code,
        title=title,
        status=status,
        accounts=accounts,
        gl_balance=report.control_account_balance,
        reference_balance=report.totals.closing_balance,
        difference=report.unallocated_balance,
        summary=summary,
        drilldown_href=href,
        drilldown_label=label,
        metrics=(
            DetailMetric(
                f"Saldo hovedbok ({', '.join(accounts)})",
                _fmt_nok(report.control_account_balance),
                report.control_account_balance,
            ),
            DetailMetric(
                "Sum åpne poster per part",
                _fmt_nok(report.totals.closing_balance),
                report.totals.closing_balance,
            ),
            DetailMetric(
                "Ufordelt differanse",
                _fmt_nok(report.unallocated_balance),
                report.unallocated_balance,
            ),
            DetailMetric("Forfalt beløp", _fmt_nok(overdue_total), overdue_total),
            DetailMetric("Antall åpne poster", str(open_items_count)),
        ),
        issues=tuple(issues),
    )
    return check, report


async def _year_vat_coding_diff(
    db: AsyncSession, company: Company, *, year: int, as_of: date
) -> Decimal:
    """Compare non-settlement 2700/2710/2711 postings against reportable tax-coded lines."""
    start = date(year, 1, 1)
    # Non-settlement postings on VAT accounts in [Jan 1, as_of].
    rows = (
        await db.execute(
            select(
                Account.account_number,
                func.coalesce(func.sum(TransactionLine.debit), ZERO),
                func.coalesce(func.sum(TransactionLine.credit), ZERO),
            )
            .join(TransactionLine, TransactionLine.account_id == Account.id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date >= start,
                Transaction.gl_posting_date <= as_of,
                Account.account_number.in_((OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, "2711")),
                *ledger_service.not_a_settlement(),
            )
            .group_by(Account.account_number)
        )
    ).all()
    gl_out = ZERO
    gl_in = ZERO
    for num, dr, cr in rows:
        d = Decimal(str(dr)).quantize(ORE)
        c = Decimal(str(cr)).quantize(ORE)
        if num == OUTPUT_VAT_ACCOUNT:
            gl_out += c - d
        else:
            gl_in += d - c

    # Reportable VAT lines in [Jan 1, as_of] via statutory.vat_report.
    report = await statutory.vat_report(db, company=company, start_date=start, end_date=as_of)
    return ((gl_out - gl_in) - report.net_vat).quantize(ORE)


async def _check_mva(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    as_of: date,
    bal_2700: Decimal,
    bal_2710: Decimal,
    bal_2711: Decimal,
    bal_2740: Decimal,
) -> tuple[ReconciliationCheck, MvaCheckDetails]:
    net_vat_gl = (bal_2700 - (bal_2710 + bal_2711) + bal_2740).quantize(ORE)
    vat_accounts = (OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT, "2711", VAT_SETTLEMENT_ACCOUNT)

    if not vatstatus.was_registered_during(company, date(year, 1, 1), as_of):
        has_balance = any(v != ZERO for v in (bal_2700, bal_2710, bal_2711, bal_2740))
        details = MvaCheckDetails(
            vat_registered=False,
            balance_2700=bal_2700,
            balance_2710=bal_2710,
            balance_2711=bal_2711,
            balance_2740=bal_2740,
            net_vat_gl=net_vat_gl,
            expected_open_2740=ZERO,
            coding_difference=net_vat_gl if has_balance else ZERO,
            terms=(),
        )
        if not has_balance:
            return (
                ReconciliationCheck(
                    code="mva",
                    title="Merverdiavgift (2700-2740)",
                    status="ikke_relevant",
                    accounts=vat_accounts,
                    gl_balance=ZERO,
                    reference_balance=ZERO,
                    difference=ZERO,
                    summary="Selskapet er ikke mva-registrert og har ingen saldo på mva-kontoene.",
                    drilldown_href="/mva/",
                    drilldown_label="Gå til MVA-melding",
                    metrics=(DetailMetric("Mva-registrering", "Ikke registrert"),),
                ),
                details,
            )
        issue = (
            "Selskapet er ikke registrert i Merverdiavgiftsregisteret, men har bokført "
            f"saldo på mva-kontoene (netto {_fmt_nok(net_vat_gl)})."
        )
        return (
            ReconciliationCheck(
                code="mva",
                title="Merverdiavgift (2700-2740)",
                status="avvik",
                accounts=vat_accounts,
                gl_balance=net_vat_gl,
                reference_balance=ZERO,
                difference=net_vat_gl,
                summary=issue,
                drilldown_href="/mva/",
                drilldown_label="Kontroller MVA-kontoer",
                metrics=(
                    DetailMetric("2700 Utgående mva", _fmt_nok(bal_2700), bal_2700),
                    DetailMetric("2710/2711 Inngående mva", _fmt_nok(bal_2710 + bal_2711)),
                    DetailMetric("2740 Oppgjørskonto mva", _fmt_nok(bal_2740), bal_2740),
                ),
                issues=(issue,),
            ),
            details,
        )

    setup = await naering_module.load(db, company)
    earliest = await mva_reconciliation._earliest_posting_date(db, company)
    term_rows: list[MvaTermRow] = []
    unfiled_ended: list[str] = []
    changed_after_filing: list[str] = []
    expected_unsettled_vat = ZERO

    for naering in setup.all:
        summaries = await mva_service.year_overview(db, company, year, naering=naering, setup=setup)
        for item in summaries:
            is_ended = item.termin.end <= as_of
            term_rows.append(
                MvaTermRow(
                    termin_index=item.termin.index,
                    label=item.termin.label,
                    naering=naering.category.value,
                    end_date=item.termin.end,
                    is_ended=is_ended,
                    closed=item.closed,
                    changed_since_filed=item.changed_since_filed,
                    fastsatt_mva=item.melding.fastsatt_merverdiavgift,
                )
            )
            if item.changed_since_filed:
                changed_after_filing.append(item.termin.label)
            if not item.closed and item.termin.start <= as_of:
                expected_unsettled_vat += (
                    item.melding.booked_output_vat - item.melding.booked_input_vat
                )
            if is_ended and not item.closed:
                has_term_activity = (
                    item.melding.booked_output_vat != ZERO or item.melding.booked_input_vat != ZERO
                )
                active_by_date = earliest is not None and item.termin.end >= earliest
                if has_term_activity or active_by_date:
                    unfiled_ended.append(item.termin.label)

    expected_open_2740 = await mva_reconciliation._expected_not_yet_due_2740(
        db, company, today=as_of
    )
    unexpected_2740 = (bal_2740 - expected_open_2740).quantize(ORE)
    coding_diff = await _year_vat_coding_diff(db, company, year=year, as_of=as_of)

    issues: list[str] = []
    if unfiled_ended:
        issues.append(
            f"{len(unfiled_ended)} avsluttet(e) mva-termin(er) mangler levert melding: "
            + ", ".join(unfiled_ended)
            + "."
        )
    if changed_after_filing:
        issues.append(
            "Bokføringen er endret etter innsending for: " + ", ".join(changed_after_filing) + "."
        )
    if coding_diff != ZERO:
        issues.append(
            f"Avvik på {_fmt_nok(coding_diff)} mellom mva-kontoer (2700/2710/2711) og "
            "mva-kodede linjer i perioden (sjekk direkte manuelle føringer uten mva-kode)."
        )
    if unexpected_2740 != ZERO:
        issues.append(
            f"Konto 2740 Oppgjørskonto mva har åpen saldo {_fmt_nok(bal_2740)} som avviker med "
            f"{_fmt_nok(unexpected_2740)} fra ikke-forfalte leverte mva-meldinger."
        )

    reference_vat = (expected_unsettled_vat + expected_open_2740).quantize(ORE)
    total_diff = (coding_diff + unexpected_2740).quantize(ORE)
    status: CheckStatus = "avstemt" if not issues else "avvik"
    filed_count = sum(1 for t in term_rows if t.closed)
    ended_count = sum(1 for t in term_rows if t.is_ended)

    if status == "avstemt":
        summary = (
            f"Mva-kontoene stemmer med mva-meldingene ({filed_count} av {ended_count} "
            f"avsluttede terminer levert, 2740 saldo {_fmt_nok(bal_2740)})."
        )
    else:
        summary = issues[0]

    details = MvaCheckDetails(
        vat_registered=True,
        balance_2700=bal_2700,
        balance_2710=bal_2710,
        balance_2711=bal_2711,
        balance_2740=bal_2740,
        net_vat_gl=net_vat_gl,
        expected_open_2740=expected_open_2740,
        coding_difference=coding_diff,
        terms=tuple(term_rows),
    )
    check = ReconciliationCheck(
        code="mva",
        title="Merverdiavgift (2700-2740)",
        status=status,
        accounts=vat_accounts,
        gl_balance=net_vat_gl,
        reference_balance=reference_vat,
        difference=total_diff,
        summary=summary,
        drilldown_href="/mva/",
        drilldown_label="Gå til MVA-melding",
        metrics=(
            DetailMetric("2700 Utgående mva", _fmt_nok(bal_2700), bal_2700),
            DetailMetric(
                "2710/2711 Inngående mva",
                _fmt_nok(bal_2710 + bal_2711),
                bal_2710 + bal_2711,
            ),
            DetailMetric("2740 Oppgjørskonto mva", _fmt_nok(bal_2740), bal_2740),
            DetailMetric("Leverte terminer", f"{filed_count} av {ended_count} avsluttede"),
            DetailMetric("Kodeavvik i perioden", _fmt_nok(coding_diff), coding_diff),
        ),
        issues=tuple(issues),
    )
    return check, details
