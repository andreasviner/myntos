"""Mellombalanse (aksjeloven § 8-2a), RF-1321, and stored advanced tax schedules."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.konsern.avanser_skatt import (
    ZERO,
    Rf1321ContractorRow,
    _q2,
    compute_schedule,
    render_rf1321_xml,
)
from myntos.domain.konsern.errors import InvalidKonsernDataError
from myntos.domain.konsern.models import VALID_SCHEDULE_KINDS, AdvancedTaxSchedule
from myntos.domain.ledger import report as ledger_report
from myntos.domain.ledger.chart import OPENING_JOURNAL_ID
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.report import Line, PeriodFigures


@dataclass(frozen=True)
class MellombalanseReport:
    company_id: int
    company_name: str
    orgnr: str | None
    start_date: date
    as_of_date: date
    period: PeriodFigures
    sum_eiendeler: Decimal
    sum_egenkapital: Decimal
    bundet_egenkapital: Decimal
    fri_egenkapital_estimat: Decimal
    sum_gjeld: Decimal
    resultat_ytd: Decimal


@dataclass(frozen=True)
class Rf1321Report:
    company_id: int
    financial_year: int
    rows: tuple[Rf1321ContractorRow, ...]
    total_excl_vat: Decimal
    contractor_count: int


def _line_amount(lines: Sequence[Line], key: str) -> Decimal:
    for ln in lines:
        if ln.key == key:
            return ln.amount
    return ZERO


async def compute_mellombalanse(
    db: AsyncSession, *, company: Company, as_of_date: date
) -> MellombalanseReport:
    """Build an interim balance sheet + YTD P&L as of ``as_of_date`` (aksjeloven § 8-2a)."""
    start_date = date(as_of_date.year, 1, 1)
    pf = await ledger_report.for_period(
        db, company=company, start_date=start_date, end_date=as_of_date
    )
    sum_eiendeler = _line_amount(pf.balance_lines, "eiendeler")
    sum_egenkapital = _line_amount(pf.balance_lines, "sum_egenkapital")
    sum_gjeld = _line_amount(pf.balance_lines, "gjeld")
    resultat_ytd = _line_amount(pf.result_lines, "arsresultat")

    # Estimate restricted equity (bundet egenkapital: aksjekapital 2000-2019, overkurs 2020-2029,
    # fond for vurderingsforskjeller 2040-2049).
    bundet = ZERO
    for ln in pf.balance_lines:
        if ln.key == "egenkapital":
            for acc in ln.accounts:
                if acc.account_number[:3] in {"200", "201", "202", "204"}:
                    bundet = _q2(bundet + acc.amount)
    fri_estimat = max(ZERO, _q2(sum_egenkapital - bundet))

    return MellombalanseReport(
        company_id=company.id,
        company_name=company.name,
        orgnr=company.orgnr,
        start_date=start_date,
        as_of_date=as_of_date,
        period=pf,
        sum_eiendeler=sum_eiendeler,
        sum_egenkapital=sum_egenkapital,
        bundet_egenkapital=bundet,
        fri_egenkapital_estimat=fri_estimat,
        sum_gjeld=sum_gjeld,
        resultat_ytd=resultat_ytd,
    )


async def compute_rf1321(
    db: AsyncSession,
    *,
    company: Company,
    financial_year: int,
    party_ids: Sequence[int] | None = None,
) -> Rf1321Report:
    """Summarize annual net payments (excl. VAT) to suppliers for RF-1321 reporting."""
    suppliers = {
        p.id: p
        for p in await db.scalars(
            select(Party).where(
                Party.company_id == company.id,
                Party.party_type == PartyType.LEVERANDOR,
            )
        )
    }
    if not suppliers:
        return Rf1321Report(
            company_id=company.id,
            financial_year=financial_year,
            rows=(),
            total_excl_vat=ZERO,
            contractor_count=0,
        )

    # Fetch posted lines in financial_year (excluding opening IB journal).
    raw_lines = (
        await db.execute(
            select(
                TransactionLine.transaction_pk,
                TransactionLine.party_id,
                TransactionLine.debit,
                TransactionLine.credit,
                Account.account_type,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.financial_year == financial_year,
                Journal.journal_id != OPENING_JOURNAL_ID,
            )
        )
    ).all()

    # Group lines by voucher so supplier invoices (party_id on 2400, net cost on 4xxx-7xxx)
    # and cashflow purchases (party_id directly on 4xxx-7xxx) both resolve accurately.
    by_tx: dict[int, list[tuple[int | None, Decimal, Decimal, AccountType]]] = defaultdict(list)
    for tx_pk, p_id, deb, cred, acc_type in raw_lines:
        by_tx[int(tx_pk)].append(
            (
                int(p_id) if p_id is not None else None,
                Decimal(str(deb)),
                Decimal(str(cred)),
                acc_type,
            )
        )

    totals_by_party: dict[int, Decimal] = defaultdict(lambda: ZERO)
    vouchers_by_party: dict[int, set[int]] = defaultdict(set)

    for tx_pk, lines in by_tx.items():
        tx_supplier_ids = {
            p_id for p_id, _, _, _ in lines if p_id is not None and p_id in suppliers
        }
        if not tx_supplier_ids:
            continue
        single_supplier = next(iter(tx_supplier_ids)) if len(tx_supplier_ids) == 1 else None
        for p_id, deb, cred, acc_type in lines:
            if acc_type is not AccountType.KOSTNAD:
                continue
            target_party = p_id if (p_id is not None and p_id in suppliers) else single_supplier
            if target_party is None:
                continue
            net = _q2(deb - cred)
            if net != ZERO:
                totals_by_party[target_party] = _q2(totals_by_party[target_party] + net)
                vouchers_by_party[target_party].add(tx_pk)

    filter_set = set(party_ids) if party_ids else None
    rows: list[Rf1321ContractorRow] = []
    for p_id, total in totals_by_party.items():
        if total <= ZERO:
            continue
        if filter_set is not None and p_id not in filter_set:
            continue
        party = suppliers[p_id]
        addr_parts = [
            part
            for part in (
                party.address_line,
                " ".join(x for x in (party.postal_code, party.city) if x),
            )
            if part
        ]
        rows.append(
            Rf1321ContractorRow(
                party_id=party.id,
                party_number=party.party_id,
                name=party.name,
                orgnr=party.orgnr,
                address=", ".join(addr_parts) if addr_parts else None,
                total_excl_vat=total,
                voucher_count=len(vouchers_by_party[p_id]),
            )
        )

    rows.sort(key=lambda r: (-r.total_excl_vat, r.name.lower()))
    grand_total = _q2(sum((r.total_excl_vat for r in rows), ZERO))
    return Rf1321Report(
        company_id=company.id,
        financial_year=financial_year,
        rows=tuple(rows),
        total_excl_vat=grand_total,
        contractor_count=len(rows),
    )


async def build_rf1321_xml(
    db: AsyncSession,
    *,
    company: Company,
    financial_year: int,
    party_ids: Sequence[int] | None = None,
) -> bytes:
    orgnr = require_company_orgnr(
        company, feature="RF-1321 (Betalinger til selvstendig næringsdrivende)"
    )
    report = await compute_rf1321(
        db, company=company, financial_year=financial_year, party_ids=party_ids
    )
    return render_rf1321_xml(
        company_name=company.name,
        company_orgnr=orgnr,
        financial_year=financial_year,
        rows=report.rows,
    )


async def get_schedule(
    db: AsyncSession,
    *,
    company: Company,
    financial_year: int,
    schedule_kind: str,
) -> tuple[AdvancedTaxSchedule | None, dict[str, Any] | None]:
    kind = schedule_kind.strip().lower()
    if kind not in VALID_SCHEDULE_KINDS:
        raise InvalidKonsernDataError(f"Ukjent skatteberegningstype: {schedule_kind!r}")
    row = await db.scalar(
        select(AdvancedTaxSchedule).where(
            AdvancedTaxSchedule.company_id == company.id,
            AdvancedTaxSchedule.financial_year == financial_year,
            AdvancedTaxSchedule.schedule_kind == kind,
        )
    )
    if row is None:
        return None, None
    parsed: dict[str, Any] = json.loads(row.payload_json)
    return row, parsed


async def upsert_schedule(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    financial_year: int,
    schedule_kind: str,
    payload: Mapping[str, Any],
) -> tuple[AdvancedTaxSchedule, dict[str, Any]]:
    kind = schedule_kind.strip().lower()
    if kind not in VALID_SCHEDULE_KINDS:
        raise InvalidKonsernDataError(f"Ukjent skatteberegningstype: {schedule_kind!r}")

    computed = compute_schedule(kind, payload, financial_year=financial_year)
    serialized = json.dumps(computed, ensure_ascii=False)

    existing = await db.scalar(
        select(AdvancedTaxSchedule).where(
            AdvancedTaxSchedule.company_id == company.id,
            AdvancedTaxSchedule.financial_year == financial_year,
            AdvancedTaxSchedule.schedule_kind == kind,
        )
    )
    if existing is None:
        existing = AdvancedTaxSchedule(
            company_id=company.id,
            financial_year=financial_year,
            schedule_kind=kind,
            payload_json=serialized,
            updated_by_user_id=user_id,
            updated_at=utc_now(),
        )
        db.add(existing)
    else:
        existing.payload_json = serialized
        existing.updated_by_user_id = user_id
        existing.updated_at = utc_now()
    await db.flush()
    return existing, computed
