"""Check 1: Bank (1920) reconciliation against bank statements and live PSD2 balances."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, utc_now
from myntos.domain.avstemming.service.types import (
    _ACTIVE_CONSENT_STATUSES,
    BankCheckDetails,
    CheckStatus,
    DetailMetric,
    Psd2AccountReconciliationSnapshot,
    ReconciliationCheck,
    UnmatchedBankLineRow,
    _fmt_nok,
    _fmt_oslo_dt,
)
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
)
from myntos.domain.ledger.chart import BANK_ACCOUNT
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ORE, ZERO
from myntos.integrations import open_banking


async def _load_psd2_bank_snapshot(
    db: AsyncSession, company: Company
) -> tuple[
    tuple[Psd2AccountReconciliationSnapshot, ...],
    Decimal | None,
    Decimal | None,
    datetime | None,
    int,
]:
    """Read cached live PSD2 account balances and expiring consents (DB-only, company-scoped)."""
    ref_now = as_utc(utc_now())
    consents = list(
        await db.scalars(
            select(BankConsent)
            .where(BankConsent.company_id == company.id)
            .order_by(BankConsent.created_at.desc(), BankConsent.id.desc())
        )
    )
    non_revoked_ids = [c.id for c in consents if c.status != BankConsentStatus.TILBAKEKALT.value]
    all_connected_rows: list[BankConnectedAccount] = []
    if non_revoked_ids:
        all_connected_rows = list(
            await db.scalars(
                select(BankConnectedAccount)
                .where(
                    BankConnectedAccount.company_id == company.id,
                    BankConnectedAccount.consent_id.in_(tuple(non_revoked_ids)),
                )
                .options(selectinload(BankConnectedAccount.company_bank_account))
                .order_by(BankConnectedAccount.created_at.desc(), BankConnectedAccount.id.desc())
            )
        )

    evaluated_consents = open_banking.evaluate_company_consents(
        consents, connected_accounts=all_connected_rows, now=ref_now
    )
    active_status_by_consent: dict[int, str] = {}
    expiring_count = 0
    for consent, health in evaluated_consents:
        if health.effective_status in _ACTIVE_CONSENT_STATUSES:
            active_status_by_consent[consent.id] = health.effective_status
        if health.needs_renewal_reminder:
            expiring_count += 1

    if not active_status_by_consent:
        return (), None, None, None, expiring_count

    connected_rows = [
        acct for acct in all_connected_rows if acct.consent_id in active_status_by_consent
    ]

    snapshots: list[Psd2AccountReconciliationSnapshot] = []
    booked_sum = ZERO
    has_booked = False
    avail_sum = ZERO
    has_avail = False
    latest_sync: datetime | None = None

    for acct in connected_rows:
        ccy = (acct.balance_currency or acct.currency or "NOK").strip().upper()
        booked = (
            Decimal(str(acct.booked_balance)).quantize(ORE)
            if acct.booked_balance is not None
            else None
        )
        avail = (
            Decimal(str(acct.available_balance)).quantize(ORE)
            if acct.available_balance is not None
            else None
        )
        account_no = (
            acct.company_bank_account.account
            if acct.company_bank_account is not None
            else (acct.bban or acct.iban)
        )
        snapshots.append(
            Psd2AccountReconciliationSnapshot(
                connected_account_id=acct.id,
                name=acct.name,
                account=account_no,
                currency=ccy,
                booked_balance=booked,
                available_balance=avail,
                balance_fetched_at=acct.balance_fetched_at,
                last_synced_at=acct.last_synced_at,
                consent_status=active_status_by_consent[acct.consent_id],
            )
        )
        if ccy == "NOK":
            if booked is not None:
                booked_sum += booked
                has_booked = True
            if avail is not None:
                avail_sum += avail
                has_avail = True
        if acct.last_synced_at is not None:
            synced_utc = as_utc(acct.last_synced_at)
            if latest_sync is None or synced_utc > as_utc(latest_sync):
                latest_sync = synced_utc

    return (
        tuple(snapshots),
        booked_sum.quantize(ORE) if has_booked else None,
        avail_sum.quantize(ORE) if has_avail else None,
        latest_sync,
        expiring_count,
    )


async def _check_bank(
    db: AsyncSession,
    company: Company,
    *,
    as_of: date,
    today: date,
    gl_1920: Decimal,
    include_psd2: bool = True,
) -> tuple[ReconciliationCheck, BankCheckDetails]:
    stmt_query = select(BankStatement).where(
        BankStatement.company_id == company.id,
        BankStatement.to_date <= as_of,
    )
    if not include_psd2:
        stmt_query = stmt_query.join(
            BankStatementFile, BankStatementFile.id == BankStatement.file_id
        ).where(BankStatementFile.camt_version != "ztl-v2")
    statements = list(
        await db.scalars(
            stmt_query.options(selectinload(BankStatement.bank_account)).order_by(
                BankStatement.to_date.desc(), BankStatement.id.desc()
            )
        )
    )
    latest_per_account: dict[int, BankStatement] = {}
    for stmt in statements:
        if not stmt.has_verified_balance:
            continue
        latest_per_account.setdefault(stmt.bank_account_id, stmt)

    unmatched_query = select(BankStatementLine).where(
        BankStatementLine.company_id == company.id,
        BankStatementLine.booking_date <= as_of,
        ~bank_service.is_line_matched_clause(),
    )
    if not include_psd2:
        unmatched_query = (
            unmatched_query.join(BankStatement, BankStatement.id == BankStatementLine.statement_id)
            .join(BankStatementFile, BankStatementFile.id == BankStatement.file_id)
            .where(BankStatementFile.camt_version != "ztl-v2")
        )
    unmatched_rows = list(
        await db.scalars(
            unmatched_query.order_by(
                BankStatementLine.booking_date.asc(), BankStatementLine.id.asc()
            )
        )
    )
    unmatched = tuple(
        UnmatchedBankLineRow(
            booking_date=line.booking_date,
            direction=line.direction.value,
            amount=Decimal(str(line.amount)).quantize(ORE),
            counterparty_name=line.counterparty_name,
            remittance=line.remittance,
            kid=line.kid,
            bank_reference=line.bank_reference,
        )
        for line in unmatched_rows
    )
    unmatched_count = len(unmatched)

    if include_psd2:
        (
            psd2_accounts,
            psd2_booked_total,
            psd2_available_total,
            psd2_last_synced_at,
            psd2_expiring_consents,
        ) = await _load_psd2_bank_snapshot(db, company)
    else:
        psd2_accounts = ()
        psd2_booked_total = None
        psd2_available_total = None
        psd2_last_synced_at = None
        psd2_expiring_consents = 0
    psd2_connected_count = len(psd2_accounts)

    psd2_metrics: list[DetailMetric] = []
    psd2_issues: list[str] = []
    if psd2_connected_count > 0:
        psd2_metrics.append(
            DetailMetric(
                "Sanntidssaldo i bank (PSD2)",
                _fmt_nok(psd2_booked_total)
                if psd2_booked_total is not None
                else "Ikke hentet ennå",
                psd2_booked_total,
            )
        )
        psd2_metrics.append(
            DetailMetric(
                "Disponibel saldo (PSD2)",
                _fmt_nok(psd2_available_total)
                if psd2_available_total is not None
                else "Ikke hentet ennå",
                psd2_available_total,
            )
        )
        psd2_metrics.append(
            DetailMetric(
                "Sist synkronisert (PSD2)",
                _fmt_oslo_dt(psd2_last_synced_at),
            )
        )
        if as_of == today and psd2_booked_total is not None and gl_1920 != psd2_booked_total:
            live_diff = (gl_1920 - psd2_booked_total).quantize(ORE)
            psd2_issues.append(
                f"Sanntidssaldo i banken (PSD2: {_fmt_nok(psd2_booked_total)}) avviker fra "
                f"hovedbok 1920 ({_fmt_nok(gl_1920)}) med {_fmt_nok(live_diff)} per i dag."
            )
    if psd2_expiring_consents > 0:
        noun = "banksamtykke" if psd2_expiring_consents == 1 else "banksamtykker"
        psd2_issues.append(
            f"{psd2_expiring_consents} {noun} (PSD2) utløper snart eller har utløpt. "
            "Forny samtykket med BankID under Betalinger for å beholde automatisk synkronisering."
        )

    if not latest_per_account:
        has_unverified_statements = len(statements) > 0
        latest_unverified_date = (
            max(s.to_date for s in statements) if has_unverified_statements else None
        )
        details = BankCheckDetails(
            gl_1920_balance=gl_1920,
            statement_closing_balance=None,
            statement_date=latest_unverified_date,
            statement_count=len(statements),
            unmatched_count=unmatched_count,
            unmatched_lines=unmatched,
            psd2_connected_count=psd2_connected_count,
            psd2_booked_total=psd2_booked_total,
            psd2_available_total=psd2_available_total,
            psd2_last_synced_at=psd2_last_synced_at,
            psd2_expiring_consents=psd2_expiring_consents,
            psd2_accounts=psd2_accounts,
        )
        missing_issues: list[str] = []
        if has_unverified_statements:
            summary_text = (
                f"{len(statements)} CSV-kontoutskrift(er) uten bekreftet saldokolonne er importert "
                f"per {as_of:%d.%m.%Y}. Hovedbok 1920 viser {_fmt_nok(gl_1920)}."
            )
            missing_issues.append(
                "Importerte CSV-kontoutskrifter mangler bekreftet sluttbeholdning. Importer en "
                "camt.053-fil, en CSV-fil med saldokolonne eller koble banken med PSD2 for å "
                "dokumentere banksaldoen."
            )
            if unmatched_count > 0:
                missing_issues.append(
                    f"{unmatched_count} banklinje(r) til og med {as_of:%d.%m.%Y} mangler "
                    "kobling til bilag."
                )
        else:
            summary_text = (
                f"Ingen kontoutskrift med bekreftet saldo er importert per {as_of:%d.%m.%Y}. "
                f"Hovedbok 1920 viser {_fmt_nok(gl_1920)}."
            )
            missing_issues.append(
                "Last opp camt.053- eller CSV-kontoutskrift fra banken (eller koble banken med "
                "PSD2) for å dokumentere banksaldoen."
            )
        check = ReconciliationCheck(
            code="bank",
            title="Bank (1920)",
            status="mangler_grunnlag",
            accounts=(BANK_ACCOUNT,),
            gl_balance=gl_1920,
            reference_balance=None,
            difference=None,
            summary=summary_text,
            drilldown_href="/bank/",
            drilldown_label="Gå til bankavstemming",
            metrics=(
                DetailMetric("Saldo hovedbok (1920)", _fmt_nok(gl_1920), gl_1920),
                DetailMetric("Importerte kontoutskrifter", str(len(statements))),
                DetailMetric("Uavstemte banklinjer", str(unmatched_count)),
                *psd2_metrics,
            ),
            issues=(
                *missing_issues,
                *psd2_issues,
            ),
        )
        return check, details

    stmt_closing = sum(
        (Decimal(str(s.closing_balance)).quantize(ORE) for s in latest_per_account.values()),
        start=ZERO,
    ).quantize(ORE)
    latest_date = max(s.to_date for s in latest_per_account.values())
    diff = (gl_1920 - stmt_closing).quantize(ORE)

    issues: list[str] = []
    if diff != ZERO:
        issues.append(
            f"Saldo på 1920 ({_fmt_nok(gl_1920)}) avviker fra siste kontoutskrift "
            f"({_fmt_nok(stmt_closing)}) med {_fmt_nok(diff)}."
        )
    if unmatched_count > 0:
        issues.append(
            f"{unmatched_count} banklinje(r) til og med {as_of:%d.%m.%Y} mangler kobling til bilag."
        )
    if latest_date < as_of:
        issues.append(
            f"Siste importerte kontoutskrift slutter {latest_date:%d.%m.%Y}, før "
            f"avstemmingsdato {as_of:%d.%m.%Y}."
        )

    status: CheckStatus = "avstemt" if (diff == ZERO and unmatched_count == 0) else "avvik"
    if status == "avstemt":
        summary = (
            f"Hovedbok 1920 stemmer med siste kontoutskrift per {latest_date:%d.%m.%Y} "
            f"({_fmt_nok(gl_1920)}), og alle banklinjer er koblet."
        )
    else:
        summary = issues[0]

    issues.extend(psd2_issues)

    details = BankCheckDetails(
        gl_1920_balance=gl_1920,
        statement_closing_balance=stmt_closing,
        statement_date=latest_date,
        statement_count=len(statements),
        unmatched_count=unmatched_count,
        unmatched_lines=unmatched,
        psd2_connected_count=psd2_connected_count,
        psd2_booked_total=psd2_booked_total,
        psd2_available_total=psd2_available_total,
        psd2_last_synced_at=psd2_last_synced_at,
        psd2_expiring_consents=psd2_expiring_consents,
        psd2_accounts=psd2_accounts,
    )
    check = ReconciliationCheck(
        code="bank",
        title="Bank (1920)",
        status=status,
        accounts=(BANK_ACCOUNT,),
        gl_balance=gl_1920,
        reference_balance=stmt_closing,
        difference=diff,
        summary=summary,
        drilldown_href="/bank/",
        drilldown_label="Gå til bankavstemming",
        metrics=(
            DetailMetric("Saldo hovedbok (1920)", _fmt_nok(gl_1920), gl_1920),
            DetailMetric(
                f"Utgående saldo bank ({latest_date:%d.%m.%Y})",
                _fmt_nok(stmt_closing),
                stmt_closing,
            ),
            DetailMetric("Differanse", _fmt_nok(diff), diff),
            DetailMetric("Uavstemte banklinjer", str(unmatched_count)),
            *psd2_metrics,
        ),
        issues=tuple(issues),
    )
    return check, details
