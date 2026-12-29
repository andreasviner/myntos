"""Check 1: Bank (1920) reconciliation against bank statements and live PSD2 balances."""

from __future__ import annotations

import re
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
    _fmt_oslo_dt,
)
from myntos.domain.avstemming.skatt_booking import format_nok as _fmt_nok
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


def _normalize_psd2_account_no(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = re.sub(r"[\s.-]+", "", raw.strip().upper())
    if not cleaned:
        return None
    if len(cleaned) == 15 and cleaned.startswith("NO") and cleaned[2:].isdigit():
        return cleaned[4:]
    return cleaned


def _connected_account_identity_keys(acct: BankConnectedAccount) -> tuple[str, ...]:
    keys: list[str] = []
    if acct.company_bank_account_id is not None:
        keys.append(f"ba:{acct.company_bank_account_id}")
    ba_no = acct.company_bank_account.account if acct.company_bank_account is not None else None
    for raw in (ba_no, acct.bban, acct.iban):
        norm = _normalize_psd2_account_no(raw)
        if norm:
            key = f"acct:{norm}"
            if key not in keys:
                keys.append(key)
    if not keys:
        ext = (acct.external_account_id or "").strip()
        keys.append(f"ext:{ext}" if ext else f"row:{acct.id}")
    return tuple(keys)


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
    consent_by_id: dict[int, BankConsent] = {}
    expiring_count = 0
    for consent, health in evaluated_consents:
        consent_by_id[consent.id] = consent
        if health.effective_status in _ACTIVE_CONSENT_STATUSES:
            active_status_by_consent[consent.id] = health.effective_status
        if health.needs_renewal_reminder:
            expiring_count += 1

    if not active_status_by_consent:
        return (), None, None, None, expiring_count

    epoch = as_utc(datetime(1970, 1, 1))

    def _consent_rank(acct: BankConnectedAccount) -> tuple[int, datetime, int, datetime, int]:
        c = consent_by_id[acct.consent_id]
        is_aktiv = 1 if active_status_by_consent[c.id] == BankConsentStatus.AKTIV.value else 0
        c_ts_raw = c.granted_at or c.created_at
        c_ts = as_utc(c_ts_raw) if c_ts_raw is not None else epoch
        a_ts = as_utc(acct.created_at) if acct.created_at is not None else epoch
        return (is_aktiv, c_ts, c.id, a_ts, acct.id)

    connected_rows = [
        acct for acct in all_connected_rows if acct.consent_id in active_status_by_consent
    ]
    connected_rows.sort(key=_consent_rank, reverse=True)

    snapshots: list[Psd2AccountReconciliationSnapshot] = []
    seen_identities: set[str] = set()
    booked_sum = ZERO
    has_booked = False
    avail_sum = ZERO
    has_avail = False
    latest_sync: datetime | None = None

    for acct in connected_rows:
        ident_keys = _connected_account_identity_keys(acct)
        if any(k in seen_identities for k in ident_keys):
            continue
        seen_identities.update(ident_keys)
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
    gl_bank_by_account: dict[str, Decimal] | None = None,
) -> tuple[ReconciliationCheck, BankCheckDetails]:
    bank_gl_map: dict[str, Decimal] = (
        dict(gl_bank_by_account) if gl_bank_by_account else {BANK_ACCOUNT: gl_1920}
    )
    bank_gl_accounts = tuple(bank_gl_map.keys())
    gl_bank_total = sum(bank_gl_map.values(), start=ZERO).quantize(ORE)
    accounts_label = "/".join(bank_gl_accounts)
    is_multi_gl = len(bank_gl_accounts) > 1
    per_account_metrics: list[DetailMetric] = (
        [
            DetailMetric(f"Saldo hovedbok ({acc})", _fmt_nok(bal), bal)
            for acc, bal in bank_gl_map.items()
        ]
        if is_multi_gl
        else []
    )

    stmt_query = select(BankStatement).where(
        BankStatement.company_id == company.id,
        BankStatement.to_date <= as_of,
    )
    if not include_psd2:
        stmt_query = stmt_query.join(
            BankStatementFile, BankStatementFile.id == BankStatement.file_id
        ).where(BankStatementFile.camt_version.notin_(open_banking.psd2_statement_formats()))
    statements = list(
        await db.scalars(
            stmt_query.options(
                selectinload(BankStatement.bank_account), selectinload(BankStatement.file)
            ).order_by(BankStatement.to_date.desc(), BankStatement.id.desc())
        )
    )
    latest_per_account: dict[int, BankStatement] = {}
    for stmt in statements:
        if not bank_service.has_known_balance(stmt):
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
            .where(BankStatementFile.camt_version.notin_(open_banking.psd2_statement_formats()))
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
        if as_of == today and psd2_booked_total is not None and gl_bank_total != psd2_booked_total:
            live_diff = (gl_bank_total - psd2_booked_total).quantize(ORE)
            psd2_issues.append(
                f"Sanntidssaldo i banken (PSD2: {_fmt_nok(psd2_booked_total)}) avviker fra "
                f"hovedbok {accounts_label} ({_fmt_nok(gl_bank_total)}) med "
                f"{_fmt_nok(live_diff)} per i dag."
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
            gl_1920_balance=gl_bank_total,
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
                f"{len(statements)} kontoutskrift(er) uten bekreftet saldo er importert "
                f"per {as_of:%d.%m.%Y}. Hovedbok {accounts_label} viser {_fmt_nok(gl_bank_total)}."
            )
            missing_issues.append(
                "De importerte kontoutskriftene mangler bekreftet sluttbeholdning. Importer en "
                "camt.053-fil eller en CSV-fil med saldokolonne, eller koble til banken, for å "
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
                f"Hovedbok {accounts_label} viser {_fmt_nok(gl_bank_total)}."
            )
            missing_issues.append(
                "Last opp camt.053- eller CSV-kontoutskrift fra banken (eller koble til banken) "
                "for å dokumentere banksaldoen."
            )
        check = ReconciliationCheck(
            code="bank",
            title=f"Bank ({accounts_label})",
            status="mangler_grunnlag",
            accounts=bank_gl_accounts,
            gl_balance=gl_bank_total,
            reference_balance=None,
            difference=None,
            summary=summary_text,
            drilldown_href="/bank/",
            drilldown_label="Gå til bankavstemming",
            metrics=(
                DetailMetric(
                    f"Saldo hovedbok ({accounts_label})",
                    _fmt_nok(gl_bank_total),
                    gl_bank_total,
                ),
                *per_account_metrics,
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
    oldest_latest_date = min(s.to_date for s in latest_per_account.values())
    diff = (gl_bank_total - stmt_closing).quantize(ORE)

    # Check each bank GL account independently when multiple bank GL accounts exist so
    # offsetting discrepancies (e.g. 1920 +500 kr and 1921 -500 kr) are never hidden.
    per_account_issues: list[str] = []
    if is_multi_gl:
        stmt_by_gl: dict[str, Decimal] = {}
        for stmt in latest_per_account.values():
            gl_acc = (
                stmt.bank_account.effective_ledger_account
                if stmt.bank_account is not None
                else BANK_ACCOUNT
            )
            stmt_by_gl[gl_acc] = (
                stmt_by_gl.get(gl_acc, ZERO) + Decimal(str(stmt.closing_balance)).quantize(ORE)
            ).quantize(ORE)
        for acc, gl_bal in bank_gl_map.items():
            if acc in stmt_by_gl:
                acc_stmt = stmt_by_gl[acc]
                acc_diff = (gl_bal - acc_stmt).quantize(ORE)
                if acc_diff != ZERO:
                    per_account_issues.append(
                        f"Saldo på {acc} ({_fmt_nok(gl_bal)}) avviker fra siste kontoutskrift "
                        f"for kontoen ({_fmt_nok(acc_stmt)}) med {_fmt_nok(acc_diff)}."
                    )
            elif gl_bal != ZERO:
                per_account_issues.append(
                    f"Konto {acc} har hovedbokssaldo {_fmt_nok(gl_bal)}, men mangler "
                    f"kontoutskrift med bekreftet saldo per {as_of:%d.%m.%Y}."
                )
        for acc, acc_stmt in sorted(stmt_by_gl.items()):
            if acc not in bank_gl_map and acc_stmt != ZERO:
                per_account_issues.append(
                    f"Kontoutskrift for konto {acc} viser {_fmt_nok(acc_stmt)}, men kontoen "
                    "mangler i bankoppsettet."
                )

    issues: list[str] = []
    if diff != ZERO:
        issues.append(
            f"Saldo på {accounts_label} ({_fmt_nok(gl_bank_total)}) avviker fra siste "
            f"kontoutskrift ({_fmt_nok(stmt_closing)}) med {_fmt_nok(diff)}."
        )
    issues.extend(per_account_issues)
    if unmatched_count > 0:
        issues.append(
            f"{unmatched_count} banklinje(r) til og med {as_of:%d.%m.%Y} mangler kobling til bilag."
        )
    if latest_date < as_of:
        issues.append(
            f"Siste importerte kontoutskrift slutter {latest_date:%d.%m.%Y}, før "
            f"avstemmingsdato {as_of:%d.%m.%Y}."
        )
    elif oldest_latest_date < as_of:
        issues.append(
            f"Siste importerte kontoutskrift slutter {oldest_latest_date:%d.%m.%Y}, før "
            f"avstemmingsdato {as_of:%d.%m.%Y}."
        )

    status: CheckStatus = (
        "avstemt"
        if (
            diff == ZERO
            and not per_account_issues
            and unmatched_count == 0
            and oldest_latest_date >= as_of
        )
        else "avvik"
    )
    if status == "avstemt":
        summary = (
            f"Hovedbok {accounts_label} stemmer med siste kontoutskrift per "
            f"{latest_date:%d.%m.%Y} ({_fmt_nok(gl_bank_total)}), og alle banklinjer er koblet."
        )
    else:
        summary = issues[0]

    issues.extend(psd2_issues)

    details = BankCheckDetails(
        gl_1920_balance=gl_bank_total,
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
        title=f"Bank ({accounts_label})",
        status=status,
        accounts=bank_gl_accounts,
        gl_balance=gl_bank_total,
        reference_balance=stmt_closing,
        difference=diff,
        summary=summary,
        drilldown_href="/bank/",
        drilldown_label="Gå til bankavstemming",
        metrics=(
            DetailMetric(
                f"Saldo hovedbok ({accounts_label})",
                _fmt_nok(gl_bank_total),
                gl_bank_total,
            ),
            *per_account_metrics,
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
