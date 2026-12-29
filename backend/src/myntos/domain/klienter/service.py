"""Multi-client overview across every active company a user can open.

Strictly scoped to companies where ``user_id`` holds a
:class:`~myntos.domain.identity.models.CompanyMembership` and the books are
open (``company.closed_at IS NULL``). Every figure is fetched in a small,
constant number of batched SQL queries across those company ids so an
accountant with dozens of clients never triggers an N+1 query cascade.

All monetary comparisons stay in :class:`decimal.Decimal` and mirror the
canonical receivables (:mod:`myntos.domain.faktura.payments`) and payables
(:mod:`myntos.domain.leverandor.service`) settlement rules so counts never
disagree with the individual company pages.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, oslo_today, utc_now
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankPaymentInstruction,
)
from myntos.domain.bank.service import direct_connections_by_account
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.faktura.totals import nok_restatement
from myntos.domain.faktura.totals import totals as invoice_totals
from myntos.domain.frister import service as frister_service
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, UserSession
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BAD_DEBT_VOUCHER_TYPE,
    CREDIT_NOTE_REFUND_VOUCHER_TYPE,
    REMINDER_VOUCHER_TYPE,
)
from myntos.domain.ledger.models import (
    Company,
    CompanyBankAccount,
    Journal,
    PeriodLock,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.settlements import effective_nok_gross
from myntos.domain.mottak import service as mottak_service
from myntos.integrations.open_banking import evaluate_company_consents

today_in_norway = oslo_today

# Highest-priority consent status shown per client when multiple non-revoked ZTL
# consents exist: expired > expiring soon > active > pending.
_PSD2_CONSENT_PRIORITY: dict[str, int] = {
    BankConsentStatus.UTLOPT.value: 4,
    BankConsentStatus.UTLOP_SNART.value: 3,
    BankConsentStatus.AKTIV.value: 2,
    BankConsentStatus.VENTER.value: 1,
}
_ACTIVE_PSD2_CONSENT_STATUSES = frozenset(
    {BankConsentStatus.AKTIV.value, BankConsentStatus.UTLOP_SNART.value}
)
_PENDING_PSD2_PAYMENT_STATUSES = ("Unsigned", "PartlySigned")


@dataclass(frozen=True)
class ClientDeadline:
    """Nearest overdue or upcoming unmet deadline for one client company."""

    title: str
    due_date: date
    overdue: bool
    kind: str


@dataclass(frozen=True)
class ClientOverviewRow:
    """One client company's operational status in the accountant overview."""

    company_id: int
    name: str
    orgnr: str | None
    organisation_form: str | None
    role: OrganizationRole
    verified: bool
    system_user_approved: bool
    next_deadline: ClientDeadline | None
    overdue_deadlines_count: int
    unbooked_incoming_count: int
    open_receivables_count: int
    overdue_receivables_count: int
    open_payables_count: int
    overdue_payables_count: int
    last_voucher_date: date | None
    locked_through: str | None
    is_test: bool = False
    has_logo: bool = False
    logo_version: str | None = None
    psd2_connected_accounts: int = 0
    psd2_consent_status: str | None = None
    psd2_consent_expires_at: datetime | None = None
    psd2_last_synced_at: datetime | None = None
    psd2_pending_payments_count: int = 0
    #: Bank accounts fetched through a direct bank connection, without PSD2.
    direct_bank_accounts: int = 0
    direct_bank_last_synced_at: datetime | None = None


@dataclass(frozen=True)
class ClientOverviewSummary:
    """Headline counts summed across the returned client rows."""

    company_count: int
    overdue_deadlines_total: int
    unbooked_incoming_total: int
    unverified_companies_count: int
    open_receivables_total: int
    overdue_receivables_total: int
    open_payables_total: int
    overdue_payables_total: int


@dataclass(frozen=True)
class ClientOverview:
    """The user's multi-client portfolio snapshot as of ``today``."""

    today: date
    summary: ClientOverviewSummary
    clients: list[ClientOverviewRow]


def _matches_search(company: Company, search: str) -> bool:
    needle = search.strip().casefold()
    if not needle:
        return True
    digits_needle = needle.replace(" ", "")
    if needle in company.name.casefold():
        return True
    if digits_needle and company.orgnr is not None and digits_needle in company.orgnr:
        return True
    return company.organisation_form is not None and needle in company.organisation_form.casefold()


def _pick_next_deadline(
    frister: Sequence[frister_service.Frist], today: date
) -> tuple[ClientDeadline | None, int]:
    """Return ``(next_deadline, overdue_count)`` for one company's deadlines.

    Overdue unmet deadlines take priority over future ones so an accountant
    spots missed filings immediately. Within each bucket, the earliest due date
    wins. Deadlines already known to be met (``done is True``) are skipped.
    """
    overdue = [f for f in frister if f.is_overdue(today)]
    if overdue:
        first = overdue[0]
        return (
            ClientDeadline(
                title=first.label,
                due_date=first.deadline,
                overdue=True,
                kind=first.kind.value,
            ),
            len(overdue),
        )
    upcoming = [f for f in frister if f.deadline >= today and f.done is not True]
    if upcoming:
        first = upcoming[0]
        return (
            ClientDeadline(
                title=first.label,
                due_date=first.deadline,
                overdue=False,
                kind=first.kind.value,
            ),
            0,
        )
    return None, 0


async def _approved_system_users(db: AsyncSession, company_ids: Sequence[int]) -> set[int]:
    rows = await db.scalars(
        select(CompanySystemUser.company_id)
        .where(
            CompanySystemUser.company_id.in_(list(company_ids)),
            func.lower(CompanySystemUser.status) == "accepted",
        )
        .distinct()
    )
    return set(rows.all())


async def _unbooked_incoming_counts(db: AsyncSession, company_ids: Sequence[int]) -> dict[int, int]:
    return await mottak_service.count_unbooked_incoming_by_company(db, company_ids)


async def _last_voucher_dates(
    db: AsyncSession, company_ids: Sequence[int]
) -> dict[int, date | None]:
    rows = (
        await db.execute(
            select(Journal.company_id, func.max(Transaction.transaction_date))
            .join(Transaction, Transaction.journal_id == Journal.id)
            .where(
                Journal.company_id.in_(list(company_ids)),
                Transaction.posted_at.is_not(None),
            )
            .group_by(Journal.company_id)
        )
    ).all()
    return {int(cid): latest for cid, latest in rows}


async def _locked_through_months(
    db: AsyncSession, company_ids: Sequence[int], year: int
) -> dict[int, str]:
    rows = (
        await db.execute(
            select(PeriodLock.company_id, func.max(PeriodLock.month))
            .where(
                PeriodLock.company_id.in_(list(company_ids)),
                PeriodLock.year == year,
                PeriodLock.locked_at.is_not(None),
            )
            .group_by(PeriodLock.company_id)
        )
    ).all()
    return {int(cid): f"{year:04d}-{int(month):02d}" for cid, month in rows if month is not None}


async def _open_receivables_counts(
    db: AsyncSession, company_ids: Sequence[int], today: date
) -> tuple[dict[int, int], dict[int, int]]:
    """Return ``(open_counts, overdue_counts)`` for issued customer invoices."""
    documents = list(
        await db.scalars(
            select(SalesDocument)
            .where(
                SalesDocument.company_id.in_(list(company_ids)),
                SalesDocument.document_type == DocumentType.FAKTURA,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
            )
            .options(selectinload(SalesDocument.lines))
        )
    )
    if not documents:
        return {}, {}

    doc_ids = [doc.id for doc in documents]
    # Only issued credit notes reduce an invoice's outstanding receivable; draft
    # (UTKAST) credit notes never hide open invoices, and partial credit notes
    # reduce the balance rather than excluding the whole invoice.
    credit_notes = list(
        await db.scalars(
            select(SalesDocument)
            .where(
                SalesDocument.company_id.in_(list(company_ids)),
                SalesDocument.document_type == DocumentType.KREDITNOTA,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
                SalesDocument.credits_document_pk.in_(doc_ids),
            )
            .options(selectinload(SalesDocument.lines))
        )
    )
    credited_doc: dict[tuple[int, int], Decimal] = {}
    credited_nok: dict[tuple[int, int], Decimal] = {}
    for note in credit_notes:
        if note.credits_document_pk is None:
            continue
        cn_key = (note.company_id, note.credits_document_pk)
        cn_totals = invoice_totals(note)
        cn_restated = nok_restatement(note, cn_totals)
        credited_doc[cn_key] = credited_doc.get(cn_key, ZERO) + cn_totals.payable
        credited_nok[cn_key] = credited_nok.get(cn_key, ZERO) + (
            cn_restated.payable_nok if cn_restated is not None else cn_totals.payable
        )

    settlement_rows = (
        await db.execute(
            select(
                Journal.company_id,
                TransactionLine.settles_document_pk,
                Transaction.voucher_type,
                TransactionLine.debit,
                TransactionLine.credit,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id.in_(list(company_ids)),
                Transaction.posted_at.is_not(None),
                TransactionLine.settles_document_pk.in_(doc_ids),
            )
        )
    ).all()

    paid: dict[tuple[int, int], Decimal] = {}
    reminder_charges: dict[tuple[int, int], Decimal] = {}
    written_off: dict[tuple[int, int], Decimal] = {}
    for cid, doc_pk, voucher_type, debit, credit in settlement_rows:
        if doc_pk is None:
            continue
        key = (int(cid), int(doc_pk))
        d = debit or ZERO
        c = credit or ZERO
        if voucher_type == REMINDER_VOUCHER_TYPE:
            reminder_charges[key] = reminder_charges.get(key, ZERO) + (d - c)
        elif voucher_type == BAD_DEBT_VOUCHER_TYPE:
            written_off[key] = written_off.get(key, ZERO) + (c - d)
        elif voucher_type == CREDIT_NOTE_REFUND_VOUCHER_TYPE:
            continue
        else:
            paid[key] = paid.get(key, ZERO) + (c - d)

    open_counts: dict[int, int] = {}
    overdue_counts: dict[int, int] = {}
    for doc in documents:
        key = (doc.company_id, doc.id)
        computed = invoice_totals(doc)
        total = computed.payable
        restated = nok_restatement(doc, computed)
        total_nok = restated.payable_nok if restated is not None else total
        cred_amt = credited_doc.get(key, ZERO)
        cred_amt_nok = credited_nok.get(key, ZERO)
        charges_nok = reminder_charges.get(key, ZERO)
        received_nok = paid.get(key, ZERO)
        loss_nok = written_off.get(key, ZERO)

        # Mirror faktura/payments/settlements.py: compare NOK ledger postings
        # against NOK invoice/credit totals, and treat fully credited invoices
        # as carrying only unpaid reminder charges.
        if cred_amt >= total > ZERO:
            outstanding = charges_nok - received_nok
        else:
            outstanding = total_nok - cred_amt_nok + charges_nok - received_nok - loss_nok
        if outstanding > ZERO:
            open_counts[doc.company_id] = open_counts.get(doc.company_id, 0) + 1
            if doc.due_date is not None and doc.due_date < today:
                overdue_counts[doc.company_id] = overdue_counts.get(doc.company_id, 0) + 1
    return open_counts, overdue_counts


async def _open_payables_counts(
    db: AsyncSession, company_ids: Sequence[int], today: date
) -> tuple[dict[int, int], dict[int, int]]:
    """Return ``(open_counts, overdue_counts)`` for unpaid supplier invoices."""
    invoices = list(
        await db.scalars(
            select(SupplierInvoice).where(
                SupplierInvoice.company_id.in_(list(company_ids)),
                SupplierInvoice.is_credit_note.is_(False),
            )
        )
    )
    if not invoices:
        return {}, {}

    inv_ids = [inv.id for inv in invoices]
    tx_pks = [inv.transaction_pk for inv in invoices]
    reversed_rows = (
        await db.execute(
            select(Journal.company_id, Transaction.reverses_transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id.in_(list(company_ids)),
                Transaction.reverses_transaction_pk.in_(tx_pks),
            )
        )
    ).all()
    reversed_tx: set[tuple[int, int]] = {
        (int(cid), int(orig)) for cid, orig in reversed_rows if orig is not None
    }

    settlement_rows = (
        await db.execute(
            select(
                Journal.company_id,
                TransactionLine.settles_supplier_invoice_pk,
                TransactionLine.debit,
                TransactionLine.credit,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id.in_(list(company_ids)),
                Transaction.posted_at.is_not(None),
                TransactionLine.settles_supplier_invoice_pk.in_(inv_ids),
            )
        )
    ).all()
    paid: dict[tuple[int, int], Decimal] = {}
    for cid, inv_pk, debit, credit in settlement_rows:
        if inv_pk is None:
            continue
        key = (int(cid), int(inv_pk))
        paid[key] = paid.get(key, ZERO) + ((debit or ZERO) - (credit or ZERO))

    open_counts: dict[int, int] = {}
    overdue_counts: dict[int, int] = {}
    for inv in invoices:
        if (inv.company_id, inv.transaction_pk) in reversed_tx:
            continue
        outstanding = effective_nok_gross(inv) - paid.get((inv.company_id, inv.id), ZERO)
        if outstanding > ZERO:
            open_counts[inv.company_id] = open_counts.get(inv.company_id, 0) + 1
            if inv.due_date < today:
                overdue_counts[inv.company_id] = overdue_counts.get(inv.company_id, 0) + 1
    return open_counts, overdue_counts


@dataclass(frozen=True)
class _Psd2ClientStatus:
    """Batched PSD2 bank-connection status for one client company."""

    connected_accounts: int = 0
    consent_status: str | None = None
    consent_expires_at: datetime | None = None
    last_synced_at: datetime | None = None
    pending_payments_count: int = 0


def _normalize_psd2_account_no(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = re.sub(r"[\s.-]+", "", raw.strip().upper())
    if not cleaned:
        return None
    if len(cleaned) == 15 and cleaned.startswith("NO") and cleaned[2:].isdigit():
        return cleaned[4:]
    return cleaned


def _psd2_account_identity_keys(
    *,
    company_bank_account_id: int | None,
    company_bank_account_no: str | None,
    bban: str | None,
    iban: str | None,
    external_account_id: str | None,
    fallback_id: int,
) -> tuple[str, ...]:
    keys: list[str] = []
    if company_bank_account_id is not None:
        keys.append(f"ba:{company_bank_account_id}")
    for raw in (company_bank_account_no, bban, iban):
        norm = _normalize_psd2_account_no(raw)
        if norm:
            key = f"acct:{norm}"
            if key not in keys:
                keys.append(key)
    if not keys:
        ext = (external_account_id or "").strip()
        keys.append(f"ext:{ext}" if ext else f"row:{fallback_id}")
    return tuple(keys)


@dataclass(frozen=True)
class _ConsentAccountRef:
    """Lightweight connected-account projection for batched consent supersession."""

    id: int
    consent_id: int
    company_bank_account_id: int | None
    company_bank_account_no: str | None
    bban: str | None
    iban: str | None
    external_account_id: str | None
    created_at: datetime | None


async def _psd2_status_by_company(
    db: AsyncSession,
    company_ids: Sequence[int],
    *,
    now: datetime | None = None,
) -> dict[int, _Psd2ClientStatus]:
    """Fetch per-company PSD2 consent, account, sync, and pending-payment counts in 3 queries."""
    cids = list(company_ids)
    if not cids:
        return {}

    ref_now = as_utc(now or utc_now())
    consents = list(
        await db.scalars(
            select(BankConsent).where(
                BankConsent.company_id.in_(cids),
                BankConsent.status != BankConsentStatus.TILBAKEKALT.value,
            )
        )
    )

    consents_by_co: dict[int, list[BankConsent]] = {}
    non_revoked_consent_ids: set[int] = set()
    for consent in consents:
        non_revoked_consent_ids.add(consent.id)
        consents_by_co.setdefault(consent.company_id, []).append(consent)

    acct_sync_rows: list[tuple[int, int, datetime | None]] = []
    accounts_by_co: dict[int, list[_ConsentAccountRef]] = {}
    if non_revoked_consent_ids:
        raw_acct_rows = (
            await db.execute(
                select(
                    BankConnectedAccount.id,
                    BankConnectedAccount.company_id,
                    BankConnectedAccount.consent_id,
                    BankConnectedAccount.last_synced_at,
                    BankConnectedAccount.company_bank_account_id,
                    CompanyBankAccount.account,
                    BankConnectedAccount.bban,
                    BankConnectedAccount.iban,
                    BankConnectedAccount.external_account_id,
                    BankConnectedAccount.created_at,
                )
                .outerjoin(
                    CompanyBankAccount,
                    CompanyBankAccount.id == BankConnectedAccount.company_bank_account_id,
                )
                .where(
                    BankConnectedAccount.company_id.in_(cids),
                    BankConnectedAccount.consent_id.in_(list(non_revoked_consent_ids)),
                )
            )
        ).all()
        for (
            acct_id,
            cid,
            consent_id,
            last_synced,
            ba_id,
            ba_no,
            bban,
            iban,
            ext_id,
            created_at,
        ) in raw_acct_rows:
            company_id = int(cid)
            c_id = int(consent_id)
            acct_sync_rows.append((company_id, c_id, last_synced))
            accounts_by_co.setdefault(company_id, []).append(
                _ConsentAccountRef(
                    id=int(acct_id),
                    consent_id=c_id,
                    company_bank_account_id=int(ba_id) if ba_id is not None else None,
                    company_bank_account_no=str(ba_no) if ba_no is not None else None,
                    bban=bban,
                    iban=iban,
                    external_account_id=ext_id,
                    created_at=created_at,
                )
            )

    consent_status_by_co: dict[int, str] = {}
    earliest_expiry_by_co: dict[int, datetime] = {}
    active_consent_rank_by_co: dict[int, dict[int, tuple[int, datetime, int]]] = {}
    epoch = as_utc(datetime(1970, 1, 1))

    for company_id, co_consents in consents_by_co.items():
        evaluated = evaluate_company_consents(
            co_consents,
            connected_accounts=accounts_by_co.get(company_id, ()),
            now=ref_now,
        )
        for consent, health in evaluated:
            eff = health.effective_status
            if eff in _ACTIVE_PSD2_CONSENT_STATUSES:
                c_ts_raw = consent.granted_at or consent.created_at
                c_ts = as_utc(c_ts_raw) if c_ts_raw is not None else epoch
                is_aktiv = 1 if eff == BankConsentStatus.AKTIV.value else 0
                active_consent_rank_by_co.setdefault(company_id, {})[consent.id] = (
                    is_aktiv,
                    c_ts,
                    consent.id,
                )
            # Ignore never-granted expired BankID attempts and expired/expiring
            # consents already superseded by a newer active consent for the same bank.
            if (
                eff in {BankConsentStatus.UTLOPT.value, BankConsentStatus.UTLOP_SNART.value}
                and not health.needs_renewal_reminder
            ):
                continue
            prio = _PSD2_CONSENT_PRIORITY.get(eff)
            if prio is not None:
                current = consent_status_by_co.get(company_id)
                if current is None or prio > _PSD2_CONSENT_PRIORITY[current]:
                    consent_status_by_co[company_id] = eff
            if eff in _ACTIVE_PSD2_CONSENT_STATUSES and consent.expires_at is not None:
                exp = as_utc(consent.expires_at)
                prev_exp = earliest_expiry_by_co.get(company_id)
                if prev_exp is None or exp < prev_exp:
                    earliest_expiry_by_co[company_id] = exp

    # Deduplicate overlapping active consents (e.g. renewed AKTIV overlapping
    # expiring UTLOP_SNART) by canonical bank account identity, preferring the
    # newest active consent so client connected-account counts never double.
    connected_counts: dict[int, int] = {}
    for company_id, active_ranks in active_consent_rank_by_co.items():
        active_accts = [
            acct for acct in accounts_by_co.get(company_id, ()) if acct.consent_id in active_ranks
        ]
        active_accts.sort(
            key=lambda a: (
                *active_ranks[a.consent_id],
                as_utc(a.created_at) if a.created_at is not None else epoch,
                a.id,
            ),
            reverse=True,
        )
        seen_keys: set[str] = set()
        unique_count = 0
        for acct in active_accts:
            ident_keys = _psd2_account_identity_keys(
                company_bank_account_id=acct.company_bank_account_id,
                company_bank_account_no=acct.company_bank_account_no,
                bban=acct.bban,
                iban=acct.iban,
                external_account_id=acct.external_account_id,
                fallback_id=acct.id,
            )
            if any(k in seen_keys for k in ident_keys):
                continue
            seen_keys.update(ident_keys)
            unique_count += 1
        connected_counts[company_id] = unique_count

    latest_synced_by_co: dict[int, datetime] = {}
    for company_id, _consent_id, last_synced in acct_sync_rows:
        if last_synced is not None:
            ts = as_utc(last_synced)
            prev_ts = latest_synced_by_co.get(company_id)
            if prev_ts is None or ts > prev_ts:
                latest_synced_by_co[company_id] = ts

    pending_rows = (
        await db.execute(
            select(BankPaymentInstruction.company_id, func.count(BankPaymentInstruction.id))
            .where(
                BankPaymentInstruction.company_id.in_(cids),
                BankPaymentInstruction.status.in_(_PENDING_PSD2_PAYMENT_STATUSES),
            )
            .group_by(BankPaymentInstruction.company_id)
        )
    ).all()
    pending_payments: dict[int, int] = {int(cid): int(count) for cid, count in pending_rows}

    return {
        cid: _Psd2ClientStatus(
            connected_accounts=connected_counts.get(cid, 0),
            consent_status=consent_status_by_co.get(cid),
            consent_expires_at=earliest_expiry_by_co.get(cid),
            last_synced_at=latest_synced_by_co.get(cid),
            pending_payments_count=pending_payments.get(cid, 0),
        )
        for cid in cids
    }


async def _filter_2fa_compliant_pairs(
    db: AsyncSession,
    *,
    user_id: int,
    pairs: Sequence[tuple[Company, CompanyMembership]],
    session: UserSession | None = None,
) -> list[tuple[Company, CompanyMembership]]:
    """Filter out companies whose mandatory 2FA policy ``user_id`` / ``session`` fails."""
    if not pairs:
        return []
    from myntos.auth.company_2fa import non_2fa_compliant_company_ids
    from myntos.domain.identity.models import User

    user = await db.get(User, user_id)
    if user is None or not user.is_active or user.deleted_at is not None:
        return []
    locked_ids = await non_2fa_compliant_company_ids(db, pairs, user, session=session)
    if not locked_ids:
        return list(pairs)
    return [(company, membership) for company, membership in pairs if company.id not in locked_ids]


async def overview_for_user(
    db: AsyncSession,
    *,
    user_id: int,
    today: date | None = None,
    search: str | None = None,
    session: UserSession | None = None,
) -> ClientOverview:
    """Assemble the multi-client overview for every open company ``user_id`` may access."""
    as_of = today or today_in_norway()
    all_pairs: list[tuple[Company, CompanyMembership]] = await ledger_service.list_companies(
        db, user_id=user_id
    )
    # Only companies where the caller can read the books belong in the client
    # accounting overview; zero-books ``ansatt`` memberships must never leak
    # receivables, payables, unbooked invoices, or filing deadlines.
    pairs = [
        (company, membership)
        for company, membership in all_pairs
        if has_permission(membership.role, Permission.LEDGER_READ)
    ]
    # Also hide financial metrics for companies whose mandatory 2FA policy the
    # caller does not yet satisfy (SEC-02), batched across all companies.
    if pairs:
        pairs = await _filter_2fa_compliant_pairs(db, user_id=user_id, pairs=pairs, session=session)
    if search:
        pairs = [
            (company, membership)
            for company, membership in pairs
            if _matches_search(company, search)
        ]

    if not pairs:
        return ClientOverview(
            today=as_of,
            summary=ClientOverviewSummary(
                company_count=0,
                overdue_deadlines_total=0,
                unbooked_incoming_total=0,
                unverified_companies_count=0,
                open_receivables_total=0,
                overdue_receivables_total=0,
                open_payables_total=0,
                overdue_payables_total=0,
            ),
            clients=[],
        )

    companies = [company for company, _ in pairs]
    company_ids = [company.id for company in companies]

    approved_sys = await _approved_system_users(db, company_ids)
    unbooked_counts = await _unbooked_incoming_counts(db, company_ids)
    last_vouchers = await _last_voucher_dates(db, company_ids)
    locked_months = await _locked_through_months(db, company_ids, as_of.year)
    open_rec, overdue_rec = await _open_receivables_counts(db, company_ids, as_of)
    open_pay, overdue_pay = await _open_payables_counts(db, company_ids, as_of)
    psd2_by_company = await _psd2_status_by_company(db, company_ids)
    direct_by_company = await direct_connections_by_account(db, company_ids)
    frister_by_company = await frister_service.for_companies(db, companies, as_of)

    rows: list[ClientOverviewRow] = []
    for company, membership in pairs:
        frister = frister_by_company[company.id].frister
        next_deadline, overdue_count = _pick_next_deadline(frister, as_of)
        psd2 = psd2_by_company.get(company.id, _Psd2ClientStatus())
        direct = direct_by_company.get(company.id, {})
        direct_synced = [
            as_utc(connection.last_synced_at)
            for connection in direct.values()
            if connection.last_synced_at is not None
        ]
        rows.append(
            ClientOverviewRow(
                company_id=company.id,
                name=company.name,
                orgnr=company.orgnr,
                organisation_form=company.organisation_form,
                role=membership.role,
                verified=company.is_verified,
                system_user_approved=company.id in approved_sys,
                is_test=bool(getattr(company, "is_test", False)),
                next_deadline=next_deadline,
                overdue_deadlines_count=overdue_count,
                unbooked_incoming_count=unbooked_counts.get(company.id, 0),
                open_receivables_count=open_rec.get(company.id, 0),
                overdue_receivables_count=overdue_rec.get(company.id, 0),
                open_payables_count=open_pay.get(company.id, 0),
                overdue_payables_count=overdue_pay.get(company.id, 0),
                last_voucher_date=last_vouchers.get(company.id),
                locked_through=locked_months.get(company.id),
                has_logo=company.logo_storage_key is not None,
                logo_version=logo_service.logo_version(company),
                psd2_connected_accounts=psd2.connected_accounts,
                psd2_consent_status=psd2.consent_status,
                psd2_consent_expires_at=psd2.consent_expires_at,
                psd2_last_synced_at=psd2.last_synced_at,
                psd2_pending_payments_count=psd2.pending_payments_count,
                direct_bank_accounts=len(direct),
                direct_bank_last_synced_at=max(direct_synced, default=None),
            )
        )

    # Most urgent clients first: overdue deadlines, then earliest upcoming
    # deadline, then alphabetical by company name.
    rows.sort(
        key=lambda row: (
            -row.overdue_deadlines_count,
            row.next_deadline.due_date if row.next_deadline is not None else date.max,
            row.name.casefold(),
        )
    )

    summary = ClientOverviewSummary(
        company_count=len(rows),
        overdue_deadlines_total=sum(row.overdue_deadlines_count for row in rows),
        unbooked_incoming_total=sum(row.unbooked_incoming_count for row in rows),
        unverified_companies_count=sum(
            1 for row in rows if row.orgnr is not None and not row.verified
        ),
        open_receivables_total=sum(row.open_receivables_count for row in rows),
        overdue_receivables_total=sum(row.overdue_receivables_count for row in rows),
        open_payables_total=sum(row.open_payables_count for row in rows),
        overdue_payables_total=sum(row.overdue_payables_count for row in rows),
    )
    return ClientOverview(today=as_of, summary=summary, clients=rows)
