"""Internal bank transfers between two of a company's own bank accounts.

Companies with more than one bank account (for example a primary operating
account on ``1920`` plus a savings, card, or tax-withholding account on
``1921``/``1950``/``1960`` or another account mapped to ``1920``) routinely see
paired ``-X`` / ``+X`` lines whenever money moves between their own accounts.

- **Detection** (:func:`suggest_internal_transfers`) pairs unmatched outgoing
  and incoming movements of the exact same positive ``Decimal`` amount and
  currency across two distinct :class:`CompanyBankAccount` rows within
  :data:`TRANSFER_DATE_WINDOW_DAYS` days, using greedy 1-to-1 matching so
  duplicate transfers on the same day pair cleanly without cross-claiming.
- **Reconciliation** (:func:`reconcile_internal_transfer` and
  :func:`reconcile_internal_transfers_batch`) locks both lines inside the
  caller's company and either:
  1. posts **one balanced ``kontooverforing`` voucher**
     (``Dr to_gl / Cr from_gl``, no VAT) when the two bank accounts map to
     different GL accounts, linking both bank lines via
     :class:`BankLineTransferPair`; or
  2. links both bank lines directly via :class:`BankLineTransferPair` with
     ``transaction_pk = None`` when both physical bank accounts share the same
     GL account (zero net GL effect, avoiding noisy self-debit/self-credit
     vouchers).

Nothing is posted or reconciled automatically on import: every pairing waits
for explicit confirmation from a person (or an agent with the ``post`` scope).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.core.i18n import is_english
from myntos.domain.bank.errors import (
    BankLineAlreadyMatchedError,
    BankLineNotFoundError,
    BankMatchMismatchError,
)
from myntos.domain.bank.models import BankLineTransferPair, BankStatementLine
from myntos.domain.bank.payment_models import BankPaymentInstruction, BankVoucherSplitLine
from myntos.domain.bank.service._common import (
    _MAX_PG_INT32,
    _ORE,
    MATCH_INTERNAL_TRANSFER,
    InvoiceHint,
    get_line,
    is_line_matched_clause,
)
from myntos.domain.bank.service.suggestions import (
    normalize_end_to_end_id,
    resolve_psd2_instruction_links,
)
from myntos.domain.faktura.payments import PaymentState
from myntos.domain.ledger import period_locks, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.bankkonto import format_bank_account
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    BankAccountNotFoundError,
    ClosedFinancialYearError,
    InactiveAccountError,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    FinancialYear,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO

TRANSFER_DATE_WINDOW_DAYS = 3
MAX_BATCH_TRANSFERS = 100
_MIN_TRANSFER_SCORE = 75
_STRONG_TRANSFER_SCORE = 85
_VOUCHER_TYPE_INTERNAL_TRANSFER = "kontooverforing"
_LEGAL_FORM_SUFFIX_RE = re.compile(
    r"\b(as|asa|enk|da|ans|nuf|sa|ba|ks|sti|org|ltd|limited|ab|aps|gmbh)\b\.?$",
    re.IGNORECASE,
)
_TRANSFER_HINTS: tuple[str, ...] = (
    "overføring",
    "overforing",
    "egen konto",
    "egne konto",
    "mellom egne",
    "internt",
    "intern overf",
    "fra konto",
    "til konto",
    "skattetrekk",
    "sparekonto",
    "driftskonto",
)


@dataclass(frozen=True)
class InternalTransferSuggestion:
    """Proposed internal transfer pairing two unmatched own-account bank lines."""

    from_line_id: int
    to_line_id: int
    paired_line_id: int
    from_bank_account_id: int
    from_account: str
    from_account_label: str | None
    from_ledger_account: str
    to_bank_account_id: int
    to_account: str
    to_account_label: str | None
    to_ledger_account: str
    same_ledger_account: bool
    booking_date: date
    paired_booking_date: date
    amount: Decimal
    score: int
    reasons: tuple[str, ...]

    @property
    def strong(self) -> bool:
        return self.score >= _STRONG_TRANSFER_SCORE


@dataclass(frozen=True)
class ReconciledTransferInfo:
    """Metadata attached to a reconciled ``overforing`` bank line response."""

    paired_line_id: int
    other_bank_account_id: int
    other_account: str
    other_account_label: str | None
    other_ledger_account: str
    same_ledger_account: bool
    voucher: Transaction | None


@dataclass(frozen=True)
class InternalTransferResult:
    """Result of reconciling one internal transfer pair."""

    pair: BankLineTransferPair
    from_line: BankStatementLine
    to_line: BankStatementLine
    transaction: Transaction | None
    same_ledger_account: bool


def _norm_company_stem(name: str | None) -> str:
    if not name:
        return ""
    cleaned = " ".join(name.strip().casefold().split())
    stripped = _LEGAL_FORM_SUFFIX_RE.sub("", cleaned).strip(" .,-")
    return stripped if len(stripped) >= 3 else cleaned


def _compact_digits(value: str | None) -> str:
    if not value:
        return ""
    return "".join(ch for ch in value if ch.isdigit())


def _line_text(line: BankStatementLine) -> str:
    return " ".join(
        part
        for part in (line.counterparty_name, line.remittance, line.additional_info)
        if part and part.strip()
    )


def _has_self_or_transfer_signal(
    out_line: BankStatementLine,
    in_line: BankStatementLine,
    *,
    company_stem: str,
    from_account: CompanyBankAccount,
    to_account: CompanyBankAccount,
) -> bool:
    combined = f"{_line_text(out_line)} {_line_text(in_line)}".casefold()
    if company_stem and company_stem in combined:
        return True
    if any(hint in combined for hint in _TRANSFER_HINTS):
        return True
    out_digits = _compact_digits(_line_text(out_line))
    in_digits = _compact_digits(_line_text(in_line))
    to_acct_digits = _compact_digits(to_account.account)
    from_acct_digits = _compact_digits(from_account.account)
    if to_acct_digits and len(to_acct_digits) >= 7 and to_acct_digits in out_digits:
        return True
    return bool(from_acct_digits and len(from_acct_digits) >= 7 and from_acct_digits in in_digits)


def _is_external_payment(
    line: BankStatementLine,
    *,
    psd2_instructions: Mapping[str, BankPaymentInstruction] | None,
    invoices: Mapping[str, InvoiceHint] | None,
) -> bool:
    if line.direction is CashFlowDirection.INN and line.kid and invoices:
        hint = invoices.get(line.kid)
        if hint is not None and hint.state in {PaymentState.UBETALT, PaymentState.DELVIS_BETALT}:
            return True
    if psd2_instructions:
        e2e = normalize_end_to_end_id(line.end_to_end_id)
        instr = psd2_instructions.get(e2e) if e2e is not None else None
        if instr is not None:
            supp_id, payroll_id, mva_id, _ = resolve_psd2_instruction_links(instr)
            if supp_id is not None or payroll_id is not None or mva_id is not None:
                return True
    return False


def find_internal_transfer_pairs(
    lines: Sequence[BankStatementLine],
    *,
    bank_accounts: Mapping[int, CompanyBankAccount],
    company_name: str,
    psd2_instructions: Mapping[str, BankPaymentInstruction] | None = None,
    invoices: Mapping[str, InvoiceHint] | None = None,
    target_line_ids: set[int] | None = None,
) -> dict[int, InternalTransferSuggestion]:
    """Pure greedy 1-to-1 pairing of unmatched internal bank transfer lines."""
    if len(bank_accounts) < 2:
        return {}
    en = is_english()
    company_stem = _norm_company_stem(company_name)

    outgoing: list[BankStatementLine] = []
    incoming: list[BankStatementLine] = []
    for line in lines:
        if line.is_matched or line.bank_account_id not in bank_accounts:
            continue
        if _is_external_payment(line, psd2_instructions=psd2_instructions, invoices=invoices):
            continue
        if line.direction is CashFlowDirection.UT:
            outgoing.append(line)
        elif line.direction is CashFlowDirection.INN:
            incoming.append(line)

    if not outgoing or not incoming:
        return {}

    incoming_by_key: dict[tuple[Decimal, str], list[BankStatementLine]] = {}
    for in_line in incoming:
        key = (in_line.amount.quantize(_ORE), (in_line.currency or "NOK").upper())
        incoming_by_key.setdefault(key, []).append(in_line)

    scored_pairs: list[
        tuple[int, int, int, int, int, BankStatementLine, BankStatementLine, tuple[str, ...]]
    ] = []
    for out_line in outgoing:
        key = (out_line.amount.quantize(_ORE), (out_line.currency or "NOK").upper())
        peers = incoming_by_key.get(key)
        if not peers:
            continue
        from_ba = bank_accounts[out_line.bank_account_id]
        for in_line in peers:
            if in_line.bank_account_id == out_line.bank_account_id:
                continue
            day_diff = (in_line.booking_date - out_line.booking_date).days
            abs_days = abs(day_diff)
            if abs_days > TRANSFER_DATE_WINDOW_DAYS:
                continue
            to_ba = bank_accounts[in_line.bank_account_id]

            points = 55
            reasons: list[str] = [
                "Same amount across two of the company's bank accounts"
                if en
                else "Samme beløp på to av selskapets bankkontoer"
            ]
            if abs_days == 0:
                points += 30
                reasons.append("Same booking date" if en else "Samme bokføringsdato")
            elif abs_days == 1:
                points += 20
                reasons.append(
                    "1 day between booking dates" if en else "1 dag mellom bokføringsdatoene"
                )
            else:
                points += 10
                reasons.append(
                    f"{abs_days} days between booking dates"
                    if en
                    else f"{abs_days} dager mellom bokføringsdatoene"
                )

            if _has_self_or_transfer_signal(
                out_line,
                in_line,
                company_stem=company_stem,
                from_account=from_ba,
                to_account=to_ba,
            ):
                points += 25
                reasons.append(
                    "Company name or transfer wording in the bank text"
                    if en
                    else "Selskapsnavn eller overføringstekst i banklinjen"
                )

            capped = min(points, 100)
            if capped < _MIN_TRANSFER_SCORE:
                continue
            # Prefer in_line on or after out_line when dates differ.
            direction_order = 0 if day_diff >= 0 else 1
            scored_pairs.append(
                (
                    -capped,
                    abs_days,
                    direction_order,
                    out_line.id,
                    in_line.id,
                    out_line,
                    in_line,
                    tuple(reasons),
                )
            )

    scored_pairs.sort(key=lambda item: item[:5])
    used_out: set[int] = set()
    used_in: set[int] = set()
    suggestions: dict[int, InternalTransferSuggestion] = {}

    for neg_score, _, _, _, _, out_line, in_line, pair_reasons in scored_pairs:
        if out_line.id in used_out or in_line.id in used_in:
            continue
        used_out.add(out_line.id)
        used_in.add(in_line.id)
        from_ba = bank_accounts[out_line.bank_account_id]
        to_ba = bank_accounts[in_line.bank_account_id]
        from_gl = from_ba.effective_ledger_account
        to_gl = to_ba.effective_ledger_account
        same_gl = from_gl == to_gl
        score = -neg_score

        if target_line_ids is None or out_line.id in target_line_ids:
            suggestions[out_line.id] = InternalTransferSuggestion(
                from_line_id=out_line.id,
                to_line_id=in_line.id,
                paired_line_id=in_line.id,
                from_bank_account_id=from_ba.id,
                from_account=from_ba.account,
                from_account_label=from_ba.label,
                from_ledger_account=from_gl,
                to_bank_account_id=to_ba.id,
                to_account=to_ba.account,
                to_account_label=to_ba.label,
                to_ledger_account=to_gl,
                same_ledger_account=same_gl,
                booking_date=out_line.booking_date,
                paired_booking_date=in_line.booking_date,
                amount=out_line.amount.quantize(_ORE),
                score=score,
                reasons=pair_reasons,
            )
        if target_line_ids is None or in_line.id in target_line_ids:
            suggestions[in_line.id] = InternalTransferSuggestion(
                from_line_id=out_line.id,
                to_line_id=in_line.id,
                paired_line_id=out_line.id,
                from_bank_account_id=from_ba.id,
                from_account=from_ba.account,
                from_account_label=from_ba.label,
                from_ledger_account=from_gl,
                to_bank_account_id=to_ba.id,
                to_account=to_ba.account,
                to_account_label=to_ba.label,
                to_ledger_account=to_gl,
                same_ledger_account=same_gl,
                booking_date=in_line.booking_date,
                paired_booking_date=out_line.booking_date,
                amount=in_line.amount.quantize(_ORE),
                score=score,
                reasons=pair_reasons,
            )
    return suggestions


async def suggest_internal_transfers(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
    psd2_instructions: Mapping[str, BankPaymentInstruction] | None = None,
    invoices: Mapping[str, InvoiceHint] | None = None,
) -> dict[int, InternalTransferSuggestion]:
    """Detect internal transfer suggestions across all of ``company``'s bank accounts.

    Loads unmatched lines across every bank account in ``company`` within the
    date window around ``lines`` so filtering ``/bank/`` to a single account
    still surfaces internal transfer pairs cleanly.
    """
    open_lines = [line for line in lines if not line.is_matched]
    if not open_lines:
        return {}
    bank_accounts_list = list(
        await db.scalars(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id)
        )
    )
    if len(bank_accounts_list) < 2:
        return {}
    bank_accounts = {ba.id: ba for ba in bank_accounts_list}

    earliest = min(line.booking_date for line in open_lines) - timedelta(
        days=TRANSFER_DATE_WINDOW_DAYS
    )
    latest = max(line.booking_date for line in open_lines) + timedelta(
        days=TRANSFER_DATE_WINDOW_DAYS
    )
    pool = list(
        await db.scalars(
            select(BankStatementLine)
            .where(
                BankStatementLine.company_id == company.id,
                BankStatementLine.booking_date >= earliest,
                BankStatementLine.booking_date <= latest,
                ~is_line_matched_clause(),
            )
            .options(selectinload(BankStatementLine.voucher_matches))
            .order_by(BankStatementLine.booking_date.desc(), BankStatementLine.id.desc())
            .limit(1000)
        )
    )
    by_id: dict[int, BankStatementLine] = {line.id: line for line in pool}
    for line in open_lines:
        by_id.setdefault(line.id, line)
    return find_internal_transfer_pairs(
        list(by_id.values()),
        bank_accounts=bank_accounts,
        company_name=company.name,
        psd2_instructions=psd2_instructions,
        invoices=invoices,
        target_line_ids={line.id for line in open_lines},
    )


def _account_display(ba: CompanyBankAccount) -> str:
    formatted = format_bank_account(ba.account)
    if ba.label and ba.label.strip():
        return f"{ba.label.strip()} ({formatted})"
    return formatted


async def _require_open_date(db: AsyncSession, *, company: Company, on: date) -> FinancialYear:
    await period_locks.require_period_open(db, company=company, on=on)
    financial_year = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == on.year,
        )
    )
    if financial_year is not None and financial_year.closed_at is not None:
        raise ClosedFinancialYearError(
            f"regnskapsåret {on.year} er avsluttet. "
            "Gjenåpne året under Årsavslutning før banklinjene kan avstemmes"
        )
    return await ledger_service.ensure_financial_year(db, company, on.year, on=on)


async def _active_gl_account(db: AsyncSession, *, company: Company, account_number: str) -> Account:
    acc = await db.scalar(
        select(Account).where(
            Account.company_id == company.id,
            Account.account_number == account_number,
        )
    )
    if acc is None:
        raise AccountNotFoundError(
            f"finner ikke hovedbokskonto {account_number} i selskapets kontoplan"
        )
    if not acc.is_active:
        raise InactiveAccountError(
            f"hovedbokskonto {account_number} er deaktivert. Aktiver den i kontoplanen først"
        )
    return acc


async def reconcile_internal_transfer(
    db: AsyncSession,
    *,
    company: Company,
    from_line_pk: int,
    to_line_pk: int,
    description: str | None = None,
    user_id: int | None = None,
) -> InternalTransferResult:
    """Reconcile a pair of own-account bank lines as an internal transfer.

    Locks both rows in ascending primary-key order inside ``company`` so
    concurrent requests never deadlock and sibling-company IDs always 404.
    Posts a balanced ``Dr to_gl / Cr from_gl`` voucher when the two bank
    accounts map to different GL accounts, or links both lines directly with
    ``transaction_pk = None`` when both share the same GL account.
    """
    if from_line_pk == to_line_pk:
        raise BankMatchMismatchError(
            "fra-linje og til-linje må være to ulike banklinjer på ulike bankkontoer"
        )
    first_pk, second_pk = sorted((from_line_pk, to_line_pk))
    first_line = await get_line(db, company=company, line_pk=first_pk, for_update=True)
    second_line = await get_line(db, company=company, line_pk=second_pk, for_update=True)
    from_line = first_line if first_line.id == from_line_pk else second_line
    to_line = second_line if second_line.id == to_line_pk else first_line

    if from_line.is_matched or to_line.is_matched:
        raise BankLineAlreadyMatchedError("en av banklinjene i overføringen er allerede avstemt")
    if from_line.direction is not CashFlowDirection.UT:
        raise BankMatchMismatchError("fra-linjen må være en utbetaling (penger ut av kontoen)")
    if to_line.direction is not CashFlowDirection.INN:
        raise BankMatchMismatchError("til-linjen må være en innbetaling (penger inn på kontoen)")
    if from_line.bank_account_id == to_line.bank_account_id:
        raise BankMatchMismatchError("intern overføring krever to ulike bankkontoer i selskapet")
    if from_line.currency.upper() != to_line.currency.upper():
        raise BankMatchMismatchError(
            "banklinjene har ulike valutaer og kan ikke kobles som direkte intern overføring"
        )
    if from_line.amount.quantize(_ORE) != to_line.amount.quantize(_ORE):
        raise BankMatchMismatchError(
            "beløpene på fra-linjen og til-linjen må være helt like på øret"
        )

    from_ba = await db.scalar(
        select(CompanyBankAccount).where(
            CompanyBankAccount.id == from_line.bank_account_id,
            CompanyBankAccount.company_id == company.id,
        )
    )
    to_ba = await db.scalar(
        select(CompanyBankAccount).where(
            CompanyBankAccount.id == to_line.bank_account_id,
            CompanyBankAccount.company_id == company.id,
        )
    )
    if from_ba is None or to_ba is None:
        raise BankAccountNotFoundError("finner ikke begge bankkontoene på selskapet")

    fy_by_date = {
        day: await _require_open_date(db, company=company, on=day)
        for day in sorted({from_line.booking_date, to_line.booking_date})
    }
    fy = fy_by_date[from_line.booking_date]

    from_gl = from_ba.effective_ledger_account
    to_gl = to_ba.effective_ledger_account
    same_gl = from_gl == to_gl
    amount = from_line.amount.quantize(_ORE)
    transaction: Transaction | None = None

    if not same_gl:
        from_acc = await _active_gl_account(db, company=company, account_number=from_gl)
        to_acc = await _active_gl_account(db, company=company, account_number=to_gl)
        journal = await ledger_service._cash_journal(db, company)
        voucher_no = await ledger_service._next_voucher_number(db, journal.id, fy.year)
        cleaned_desc = (description or "").replace("\x00", "").strip()
        if not cleaned_desc:
            en = is_english()
            cleaned_desc = (
                f"Internal transfer {_account_display(from_ba)} -> {_account_display(to_ba)}"
                if en
                else (
                    f"Overføring mellom egne kontoer: "
                    f"{_account_display(from_ba)} til {_account_display(to_ba)}"
                )
            )
        tx = Transaction(
            journal_id=journal.id,
            transaction_id=voucher_no,
            financial_year=fy.year,
            period=from_line.booking_date.month,
            transaction_date=from_line.booking_date,
            gl_posting_date=from_line.booking_date,
            description=cleaned_desc[:255],
            voucher_type=_VOUCHER_TYPE_INTERNAL_TRANSFER,
            created_by_user_id=user_id,
        )
        tx.lines = [
            TransactionLine(
                record_id="1",
                account=to_acc,
                description=f"Innskudd fra {from_gl}"[:255],
                debit=amount,
                credit=ZERO,
            ),
            TransactionLine(
                record_id="2",
                account=from_acc,
                description=f"Overført til {to_gl}"[:255],
                debit=ZERO,
                credit=amount,
            ),
        ]
        posting.post(tx)
        db.add(tx)
        await db.flush()
        transaction = tx

    now = utc_now()
    pair = BankLineTransferPair(
        company_id=company.id,
        from_line_id=from_line.id,
        to_line_id=to_line.id,
        transaction_pk=transaction.id if transaction is not None else None,
        matched_at=now,
        matched_by_user_id=user_id,
    )
    pair.transaction = transaction
    db.add(pair)

    for line in (from_line, to_line):
        line.match_kind = MATCH_INTERNAL_TRANSFER
        line.matched_at = now
        line.matched_by_user_id = user_id

    try:
        await db.flush()
    except IntegrityError as error:
        raise BankLineAlreadyMatchedError(
            "en av banklinjene ble avstemt samtidig. Prøv igjen"
        ) from error

    return InternalTransferResult(
        pair=pair,
        from_line=from_line,
        to_line=to_line,
        transaction=transaction,
        same_ledger_account=same_gl,
    )


async def reconcile_internal_transfers_batch(
    db: AsyncSession,
    *,
    company: Company,
    pairs: Sequence[tuple[int, int, str | None]],
    user_id: int | None = None,
) -> list[InternalTransferResult]:
    """Atomically reconcile an explicitly confirmed list of internal transfer pairs."""
    if not pairs:
        raise BankMatchMismatchError("velg minst ett par med overføringer som skal avstemmes")
    if len(pairs) > MAX_BATCH_TRANSFERS:
        raise BankMatchMismatchError(
            f"du kan avstemme høyst {MAX_BATCH_TRANSFERS} interne overføringer per forsendelse"
        )
    seen_lines: set[int] = set()
    for from_pk, to_pk, _ in pairs:
        if from_pk == to_pk or from_pk in seen_lines or to_pk in seen_lines:
            raise BankMatchMismatchError(
                "samme banklinje kan ikke være med mer enn en gang i listen over overføringer"
            )
        seen_lines.add(from_pk)
        seen_lines.add(to_pk)

    # Acquire row locks for every referenced line in ascending primary-key order
    # upfront, then pre-lock distinct FinancialYear rows in ascending date order
    # BEFORE pair 1 acquires Journal(KASSE) FOR UPDATE.
    if any(pk < 1 or pk > _MAX_PG_INT32 for pk in seen_lines):
        raise BankLineNotFoundError("finner ikke banklinjen")
    locked_lines = list(
        await db.scalars(
            select(BankStatementLine)
            .where(
                BankStatementLine.company_id == company.id,
                BankStatementLine.id.in_(sorted(seen_lines)),
            )
            .order_by(BankStatementLine.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    # Verify every referenced line belongs to ``company`` BEFORE checking period
    # locks or closed years so any foreign line id always answers 404.
    if len(locked_lines) != len(seen_lines):
        raise BankLineNotFoundError("finner ikke banklinjen")
    for booking_day in sorted({ln.booking_date for ln in locked_lines}):
        await _require_open_date(db, company=company, on=booking_day)

    results: list[InternalTransferResult] = []
    for from_pk, to_pk, desc in pairs:
        results.append(
            await reconcile_internal_transfer(
                db,
                company=company,
                from_line_pk=from_pk,
                to_line_pk=to_pk,
                description=desc,
                user_id=user_id,
            )
        )
    return results


async def load_transfer_pairs_for_lines(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
) -> dict[int, ReconciledTransferInfo]:
    """Load reconciled :class:`BankLineTransferPair` metadata for ``lines`` in one query."""
    transfer_line_ids = [line.id for line in lines if line.match_kind == MATCH_INTERNAL_TRANSFER]
    if not transfer_line_ids:
        return {}
    pairs = list(
        await db.scalars(
            select(BankLineTransferPair)
            .where(
                BankLineTransferPair.company_id == company.id,
                or_(
                    BankLineTransferPair.from_line_id.in_(transfer_line_ids),
                    BankLineTransferPair.to_line_id.in_(transfer_line_ids),
                ),
            )
            .options(
                selectinload(BankLineTransferPair.from_line),
                selectinload(BankLineTransferPair.to_line),
                selectinload(BankLineTransferPair.transaction),
            )
        )
    )
    if not pairs:
        return {}
    bank_accounts = {
        ba.id: ba
        for ba in await db.scalars(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id)
        )
    }
    by_line: dict[int, ReconciledTransferInfo] = {}
    for pair in pairs:
        from_ba = bank_accounts.get(pair.from_line.bank_account_id)
        to_ba = bank_accounts.get(pair.to_line.bank_account_id)
        if from_ba is None or to_ba is None:
            continue
        same_gl = from_ba.effective_ledger_account == to_ba.effective_ledger_account
        by_line[pair.from_line_id] = ReconciledTransferInfo(
            paired_line_id=pair.to_line_id,
            other_bank_account_id=to_ba.id,
            other_account=to_ba.account,
            other_account_label=to_ba.label,
            other_ledger_account=to_ba.effective_ledger_account,
            same_ledger_account=same_gl,
            voucher=pair.transaction,
        )
        by_line[pair.to_line_id] = ReconciledTransferInfo(
            paired_line_id=pair.from_line_id,
            other_bank_account_id=from_ba.id,
            other_account=from_ba.account,
            other_account_label=from_ba.label,
            other_ledger_account=from_ba.effective_ledger_account,
            same_ledger_account=same_gl,
            voucher=pair.transaction,
        )
    return by_line


async def load_split_vouchers_for_lines(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
) -> dict[int, tuple[Transaction, int]]:
    """Map reconciled ``splittet_bilag`` line id -> ``(voucher, sibling_count)`` in one query."""
    split_line_ids = [line.id for line in lines if line.match_kind == "splittet_bilag"]
    if not split_line_ids:
        return {}
    rows = list(
        await db.scalars(
            select(BankVoucherSplitLine)
            .where(
                BankVoucherSplitLine.company_id == company.id,
                BankVoucherSplitLine.bank_line_id.in_(split_line_ids),
            )
            .options(selectinload(BankVoucherSplitLine.transaction))
        )
    )
    if not rows:
        return {}
    tx_ids = sorted({row.transaction_pk for row in rows})
    all_siblings = list(
        await db.scalars(
            select(BankVoucherSplitLine.transaction_pk).where(
                BankVoucherSplitLine.company_id == company.id,
                BankVoucherSplitLine.transaction_pk.in_(tx_ids),
            )
        )
    )
    counts: dict[int, int] = {}
    for tx_pk in all_siblings:
        counts[tx_pk] = counts.get(tx_pk, 0) + 1
    return {
        row.bank_line_id: (row.transaction, counts.get(row.transaction_pk, 1))
        for row in rows
        if row.transaction is not None
    }
