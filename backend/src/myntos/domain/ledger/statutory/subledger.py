"""Kunde- og leverandørspesifikasjon (Reskontro / Open Items & Aging)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.ledger.chart import (
    OPENING_JOURNAL_ID,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
)
from myntos.domain.ledger.errors import InvalidReportPeriodError
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.statutory.common import ZERO, _to_decimal, _today_in_norway
from myntos.domain.leverandor.models import SupplierInvoice


@dataclass(frozen=True)
class AgingBreakdown:
    """Open balance split by days overdue as of ``as_of``."""

    ikke_forfalt: Decimal = ZERO
    dager_1_30: Decimal = ZERO
    dager_31_60: Decimal = ZERO
    dager_61_90: Decimal = ZERO
    over_90: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return (
            self.ikke_forfalt + self.dager_1_30 + self.dager_31_60 + self.dager_61_90 + self.over_90
        )

    def plus(self, other: AgingBreakdown) -> AgingBreakdown:
        return AgingBreakdown(
            ikke_forfalt=self.ikke_forfalt + other.ikke_forfalt,
            dager_1_30=self.dager_1_30 + other.dager_1_30,
            dager_31_60=self.dager_31_60 + other.dager_31_60,
            dager_61_90=self.dager_61_90 + other.dager_61_90,
            over_90=self.over_90 + other.over_90,
        )


@dataclass(frozen=True)
class OpenItem:
    """One open receivable or payable item contributing to a party's balance."""

    reference: str
    document_date: date
    due_date: date
    days_overdue: int
    amount: Decimal
    description: str


@dataclass(frozen=True)
class SubledgerPartyRow:
    party_pk: int
    party_number: str
    name: str
    orgnr: str | None
    balance_account: str
    opening_balance: Decimal
    period_debit: Decimal
    period_credit: Decimal
    closing_balance: Decimal
    aging: AgingBreakdown
    open_items: tuple[OpenItem, ...]


@dataclass(frozen=True)
class SubledgerTotals:
    opening_balance: Decimal
    period_debit: Decimal
    period_credit: Decimal
    closing_balance: Decimal
    aging: AgingBreakdown


@dataclass(frozen=True)
class SubledgerReport:
    party_type: PartyType
    as_of: date
    period_start: date
    control_accounts: tuple[str, ...]
    parties: tuple[SubledgerPartyRow, ...]
    totals: SubledgerTotals
    control_account_balance: Decimal
    unallocated_balance: Decimal
    reconciles: bool


@dataclass(frozen=True)
class _RawSubledgerLine:
    line_id: int
    tx_pk: int
    reverses_tx_pk: int | None
    tx_date: date
    voucher_no: str
    journal_id: str
    description: str
    account_id: int
    party_id: int | None
    debit: Decimal
    credit: Decimal
    settles_document_pk: int | None
    settles_supplier_invoice_pk: int | None = None


def _bucket_for_days(days_overdue: int) -> str:
    if days_overdue <= 0:
        return "ikke_forfalt"
    if days_overdue <= 30:
        return "dager_1_30"
    if days_overdue <= 60:
        return "dager_31_60"
    if days_overdue <= 90:
        return "dager_61_90"
    return "over_90"


@dataclass
class _MutableOpenItem:
    reference: str
    document_date: date
    due_date: date
    amount: Decimal
    description: str


def _compute_party_open_items(
    lines: list[_RawSubledgerLine],
    *,
    party_type: PartyType,
    as_of: date,
    tx_to_doc: dict[int, SalesDocument],
    docs_by_id: dict[int, SalesDocument],
    tx_to_supplier_inv: dict[int, SupplierInvoice] | None = None,
    supplier_invs_by_id: dict[int, SupplierInvoice] | None = None,
) -> tuple[AgingBreakdown, tuple[OpenItem, ...]]:
    """Derive open items and exact aging buckets summing to the party's balance.

    Linked issued sales invoices and their payments (``settles_document_pk``) or
    credit notes (``credits_document_pk``), as well as registered supplier
    invoices/credit notes and their payments (``settles_supplier_invoice_pk``)
    or reversals, are netted per document using its exact ``due_date``. Unlinked
    lines (opening balances, imports, manual vouchers) first cancel exact
    reversal pairs and then apply FIFO matching of credits against oldest
    charges, falling back to ``transaction_date`` as due date. Any leftover
    unlinked credit also offsets oldest positive linked documents (for instance
    a manual bank payment without a settlement link) before landing as a credit
    balance in ``ikke_forfalt``.

    Invariant: ``aging.total == sum(signed amounts of lines)`` to the exact øre.
    """
    is_customer = party_type is PartyType.KUNDE
    sup_by_tx = tx_to_supplier_inv or {}
    sup_by_id = supplier_invs_by_id or {}

    def _signed(line: _RawSubledgerLine) -> Decimal:
        return (line.debit - line.credit) if is_customer else (line.credit - line.debit)

    # 1. Partition lines into linked-to-SalesDocument / SupplierInvoice vs unlinked.
    linked_groups: dict[int, list[_RawSubledgerLine]] = defaultdict(list)
    linked_supplier_groups: dict[int, list[_RawSubledgerLine]] = defaultdict(list)
    unlinked: list[_RawSubledgerLine] = []

    for line in lines:
        if is_customer:
            root_doc_id: int | None = None
            if line.settles_document_pk is not None and line.settles_document_pk in docs_by_id:
                target = docs_by_id[line.settles_document_pk]
                if (
                    target.credits_document_pk is not None
                    and target.credits_document_pk in docs_by_id
                ):
                    root_doc_id = target.credits_document_pk
                else:
                    root_doc_id = target.id
            elif line.tx_pk in tx_to_doc:
                doc = tx_to_doc[line.tx_pk]
                if doc.credits_document_pk is not None and doc.credits_document_pk in docs_by_id:
                    root_doc_id = doc.credits_document_pk
                else:
                    root_doc_id = doc.id
            elif line.reverses_tx_pk is not None and line.reverses_tx_pk in tx_to_doc:
                doc = tx_to_doc[line.reverses_tx_pk]
                if doc.credits_document_pk is not None and doc.credits_document_pk in docs_by_id:
                    root_doc_id = doc.credits_document_pk
                else:
                    root_doc_id = doc.id
            if root_doc_id is not None:
                linked_groups[root_doc_id].append(line)
            else:
                unlinked.append(line)
        else:
            root_sup_id: int | None = None
            if (
                line.settles_supplier_invoice_pk is not None
                and line.settles_supplier_invoice_pk in sup_by_id
            ):
                root_sup_id = line.settles_supplier_invoice_pk
            elif line.tx_pk in sup_by_tx:
                root_sup_id = sup_by_tx[line.tx_pk].id
            elif line.reverses_tx_pk is not None and line.reverses_tx_pk in sup_by_tx:
                root_sup_id = sup_by_tx[line.reverses_tx_pk].id
            if root_sup_id is not None:
                linked_supplier_groups[root_sup_id].append(line)
            else:
                unlinked.append(line)

    # 2. Compute net residual per linked sales or supplier invoice.
    linked_items: list[_MutableOpenItem] = []
    for doc_id, group_lines in linked_groups.items():
        residual = sum((_signed(ln) for ln in group_lines), ZERO)
        if residual == ZERO:
            continue
        doc = docs_by_id[doc_id]
        doc_date = doc.issue_date or group_lines[0].tx_date
        due_date = doc.due_date or doc_date
        prefix = "Kreditnota" if doc.document_type is DocumentType.KREDITNOTA else "Faktura"
        ref = (
            f"{prefix} {doc.document_number}" if doc.document_number else group_lines[0].voucher_no
        )
        linked_items.append(
            _MutableOpenItem(
                reference=ref,
                document_date=doc_date,
                due_date=due_date,
                amount=residual,
                description=group_lines[0].description,
            )
        )

    for sup_id, group_lines in linked_supplier_groups.items():
        residual = sum((_signed(ln) for ln in group_lines), ZERO)
        if residual == ZERO:
            continue
        inv = sup_by_id[sup_id]
        prefix = "Leverandørkreditnota" if inv.is_credit_note else "Leverandørfaktura"
        ref = f"{prefix} {inv.invoice_number}"
        linked_items.append(
            _MutableOpenItem(
                reference=ref,
                document_date=inv.invoice_date,
                due_date=inv.due_date,
                amount=residual,
                description=inv.description or group_lines[0].description,
            )
        )

    # 3. Cancel exact reversal pairs inside unlinked lines so reversing a newer
    #    voucher never eats an older open item during FIFO matching.
    tx_ids_present = {ln.tx_pk for ln in unlinked}
    cancelled_txs: set[int] = set()
    for ln in unlinked:
        if ln.reverses_tx_pk is not None and ln.reverses_tx_pk in tx_ids_present:
            cancelled_txs.add(ln.tx_pk)
            cancelled_txs.add(ln.reverses_tx_pk)

    # Keep only non-cancelled unlinked lines (verify net of cancelled pair is zero;
    # if somehow asymmetrical, keep them in unlinked so sum invariant never drifts).
    active_unlinked: list[_RawSubledgerLine] = []
    cancelled_lines: list[_RawSubledgerLine] = []
    for ln in unlinked:
        if ln.tx_pk in cancelled_txs:
            cancelled_lines.append(ln)
        else:
            active_unlinked.append(ln)
    if sum((_signed(ln) for ln in cancelled_lines), ZERO) != ZERO:
        active_unlinked.extend(cancelled_lines)

    active_unlinked.sort(key=lambda ln: (ln.tx_date, ln.tx_pk, ln.line_id))

    unlinked_charges: list[_MutableOpenItem] = []
    unlinked_credit = ZERO
    latest_credit_date = as_of
    latest_credit_ref = ""
    for ln in active_unlinked:
        amt = _signed(ln)
        if amt > ZERO:
            unlinked_charges.append(
                _MutableOpenItem(
                    reference=ln.voucher_no,
                    document_date=ln.tx_date,
                    due_date=ln.tx_date,
                    amount=amt,
                    description=ln.description,
                )
            )
        elif amt < ZERO:
            unlinked_credit += -amt
            latest_credit_date = ln.tx_date
            latest_credit_ref = ln.voucher_no

    # 4. FIFO offset unlinked credits against oldest unlinked charges first.
    if unlinked_credit > ZERO:
        for item in unlinked_charges:
            if unlinked_credit == ZERO:
                break
            applied = min(item.amount, unlinked_credit)
            item.amount -= applied
            unlinked_credit -= applied

    # 5. If unlinked credit remains (e.g. a manual payment against an issued
    #    invoice), offset oldest positive linked invoices FIFO too.
    if unlinked_credit > ZERO:
        positive_linked = sorted(
            (it for it in linked_items if it.amount > ZERO),
            key=lambda it: (it.due_date, it.document_date, it.reference),
        )
        for item in positive_linked:
            if unlinked_credit == ZERO:
                break
            applied = min(item.amount, unlinked_credit)
            item.amount -= applied
            unlinked_credit -= applied

    final_items: list[OpenItem] = []
    buckets: dict[str, Decimal] = {
        "ikke_forfalt": ZERO,
        "dager_1_30": ZERO,
        "dager_31_60": ZERO,
        "dager_61_90": ZERO,
        "over_90": ZERO,
    }

    for item in [*linked_items, *unlinked_charges]:
        if item.amount == ZERO:
            continue
        days_overdue = (as_of - item.due_date).days if item.amount > ZERO else 0
        bucket = _bucket_for_days(days_overdue) if item.amount > ZERO else "ikke_forfalt"
        buckets[bucket] += item.amount
        final_items.append(
            OpenItem(
                reference=item.reference,
                document_date=item.document_date,
                due_date=item.due_date,
                days_overdue=max(0, days_overdue),
                amount=item.amount,
                description=item.description,
            )
        )

    if unlinked_credit > ZERO:
        buckets["ikke_forfalt"] -= unlinked_credit
        final_items.append(
            OpenItem(
                reference=latest_credit_ref or "Kreditsaldo",
                document_date=latest_credit_date,
                due_date=as_of,
                days_overdue=0,
                amount=-unlinked_credit,
                description="Forskudd / kreditsaldo",
            )
        )

    final_items.sort(key=lambda it: (it.due_date, it.document_date, it.reference))
    aging = AgingBreakdown(
        ikke_forfalt=buckets["ikke_forfalt"],
        dager_1_30=buckets["dager_1_30"],
        dager_31_60=buckets["dager_31_60"],
        dager_61_90=buckets["dager_61_90"],
        over_90=buckets["over_90"],
    )
    return aging, tuple(final_items)


async def subledger(
    db: AsyncSession,
    *,
    company: Company,
    party_type: PartyType,
    as_of: date | None = None,
    period_start: date | None = None,
    include_zero: bool = False,
) -> SubledgerReport:
    """Compute Kunde- eller leverandørspesifikasjon (bokføringsloven § 5 nr. 3-4).

    Natural sign convention:
    - Customers (``kunde``, control account 1500): positive = receivable owed
      by the customer (debit - credit).
    - Suppliers (``leverandor``, control account 2400): positive = payable owed
      to the supplier (credit - debit).

    Reconciles ``totals.closing_balance + unallocated_balance`` to the exact GL
    balance of the control account(s) as of ``as_of``.
    """
    cutoff = as_of or _today_in_norway()
    start = period_start or date(cutoff.year, 1, 1)
    if start > cutoff:
        raise InvalidReportPeriodError("fra-dato kan ikke være etter per-dato")

    accounts_by_id = {
        acc.id: acc
        for acc in await db.scalars(select(Account).where(Account.company_id == company.id))
    }
    parties = list(
        await db.scalars(
            select(Party)
            .where(Party.company_id == company.id, Party.party_type == party_type)
            .order_by(Party.name, Party.party_id)
        )
    )
    parties_by_id = {party.id: party for party in parties}

    default_number = RECEIVABLES_ACCOUNT if party_type is PartyType.KUNDE else PAYABLES_ACCOUNT
    control_ids: set[int] = {
        party.balance_account_id for party in parties if party.balance_account_id in accounts_by_id
    }
    for acc in accounts_by_id.values():
        if acc.account_number == default_number:
            control_ids.add(acc.id)

    control_numbers = tuple(
        sorted(
            accounts_by_id[acc_id].account_number
            for acc_id in control_ids
            if acc_id in accounts_by_id
        )
    )
    if not control_ids:
        return SubledgerReport(
            party_type=party_type,
            as_of=cutoff,
            period_start=start,
            control_accounts=control_numbers,
            parties=(),
            totals=SubledgerTotals(ZERO, ZERO, ZERO, ZERO, AgingBreakdown()),
            control_account_balance=ZERO,
            unallocated_balance=ZERO,
            reconciles=True,
        )

    raw_rows = (
        await db.execute(
            select(
                TransactionLine.id,
                Transaction.id,
                Transaction.reverses_transaction_pk,
                Transaction.transaction_date,
                Transaction.transaction_id,
                Journal.journal_id,
                Transaction.description,
                TransactionLine.description,
                TransactionLine.account_id,
                TransactionLine.party_id,
                TransactionLine.debit,
                TransactionLine.credit,
                TransactionLine.settles_document_pk,
                TransactionLine.settles_supplier_invoice_pk,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Transaction.posted_at.is_not(None),
                TransactionLine.account_id.in_(control_ids),
                Transaction.transaction_date <= cutoff,
            )
            .order_by(Transaction.transaction_date, Transaction.id, TransactionLine.id)
        )
    ).all()

    all_lines: list[_RawSubledgerLine] = [
        _RawSubledgerLine(
            line_id=int(line_id),
            tx_pk=int(tx_pk),
            reverses_tx_pk=int(rev_pk) if rev_pk is not None else None,
            tx_date=tx_date,
            voucher_no=str(voucher_no),
            journal_id=str(journal_code),
            description=(line_desc or "").strip() or (tx_desc or "").strip(),
            account_id=int(acc_id),
            party_id=int(p_id) if p_id is not None else None,
            debit=_to_decimal(debit),
            credit=_to_decimal(credit),
            settles_document_pk=int(settles_pk) if settles_pk is not None else None,
            settles_supplier_invoice_pk=(
                int(settles_sup_pk) if settles_sup_pk is not None else None
            ),
        )
        for (
            line_id,
            tx_pk,
            rev_pk,
            tx_date,
            voucher_no,
            journal_code,
            tx_desc,
            line_desc,
            acc_id,
            p_id,
            debit,
            credit,
            settles_pk,
            settles_sup_pk,
        ) in raw_rows
    ]

    tx_to_doc: dict[int, SalesDocument] = {}
    docs_by_id: dict[int, SalesDocument] = {}
    tx_to_supplier_inv: dict[int, SupplierInvoice] = {}
    supplier_invs_by_id: dict[int, SupplierInvoice] = {}
    if party_type is PartyType.KUNDE:
        docs = list(
            await db.scalars(
                select(SalesDocument).where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.status == InvoiceStatus.UTSTEDT,
                )
            )
        )
        for doc in docs:
            docs_by_id[doc.id] = doc
            if doc.transaction_pk is not None:
                tx_to_doc[doc.transaction_pk] = doc
    else:
        supplier_invs = list(
            await db.scalars(
                select(SupplierInvoice).where(SupplierInvoice.company_id == company.id)
            )
        )
        for inv in supplier_invs:
            supplier_invs_by_id[inv.id] = inv
            tx_to_supplier_inv[inv.transaction_pk] = inv

    is_customer = party_type is PartyType.KUNDE

    def _signed_amount(debit: Decimal, credit: Decimal) -> Decimal:
        return (debit - credit) if is_customer else (credit - debit)

    control_balance = sum((_signed_amount(ln.debit, ln.credit) for ln in all_lines), ZERO)

    lines_by_party: dict[int, list[_RawSubledgerLine]] = defaultdict(list)
    for ln in all_lines:
        if ln.party_id is not None and ln.party_id in parties_by_id:
            lines_by_party[ln.party_id].append(ln)

    party_rows: list[SubledgerPartyRow] = []
    tot_opening = ZERO
    tot_debit = ZERO
    tot_credit = ZERO
    tot_closing = ZERO
    tot_aging = AgingBreakdown()

    for party in parties:
        p_lines = lines_by_party.get(party.id, [])
        opening = ZERO
        p_deb = ZERO
        p_cred = ZERO
        for ln in p_lines:
            is_opening = ln.tx_date < start or (
                ln.journal_id == OPENING_JOURNAL_ID and ln.tx_date == start
            )
            if is_opening:
                opening += _signed_amount(ln.debit, ln.credit)
            else:
                p_deb += ln.debit
                p_cred += ln.credit
        closing = opening + _signed_amount(p_deb, p_cred)
        if (
            not include_zero
            and opening == ZERO
            and p_deb == ZERO
            and p_cred == ZERO
            and closing == ZERO
        ):
            continue

        aging, open_items = _compute_party_open_items(
            p_lines,
            party_type=party_type,
            as_of=cutoff,
            tx_to_doc=tx_to_doc,
            docs_by_id=docs_by_id,
            tx_to_supplier_inv=tx_to_supplier_inv,
            supplier_invs_by_id=supplier_invs_by_id,
        )
        bal_acc = accounts_by_id.get(party.balance_account_id)
        party_rows.append(
            SubledgerPartyRow(
                party_pk=party.id,
                party_number=party.party_id,
                name=party.name,
                orgnr=party.orgnr,
                balance_account=bal_acc.account_number if bal_acc is not None else default_number,
                opening_balance=opening,
                period_debit=p_deb,
                period_credit=p_cred,
                closing_balance=closing,
                aging=aging,
                open_items=open_items,
            )
        )
        tot_opening += opening
        tot_debit += p_deb
        tot_credit += p_cred
        tot_closing += closing
        tot_aging = tot_aging.plus(aging)

    unallocated = control_balance - tot_closing
    return SubledgerReport(
        party_type=party_type,
        as_of=cutoff,
        period_start=start,
        control_accounts=control_numbers,
        parties=tuple(party_rows),
        totals=SubledgerTotals(
            opening_balance=tot_opening,
            period_debit=tot_debit,
            period_credit=tot_credit,
            closing_balance=tot_closing,
            aging=tot_aging,
        ),
        control_account_balance=control_balance,
        unallocated_balance=unallocated,
        reconciles=unallocated == ZERO,
    )
