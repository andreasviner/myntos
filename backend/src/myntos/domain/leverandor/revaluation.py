"""Year-end unrealized foreign-currency revaluation (valutavurdering, regnskapsloven § 5-9).

Restates open foreign-currency receivables (``1500``) and payables (``2400``) at
the closing-date rate (Norges Bank midkurs or manual override). Unrealized FX
gains (``8060``) and losses (``8160``) are posted gross, VAT-free, in journal
``BILAG`` with ``voucher_type="valutavurdering"`` and ``party_id`` preserved
(without mutating invoice payment status). Prior unreversed revaluations are
included in carrying NOK so re-runs never double-count; use
:func:`reverse_fx_revaluation` to reverse on 1 January of the following year.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.db.session import release_db_before_io
from myntos.domain.faktura.errors import ExchangeRateUnavailableError, InvalidExchangeRateError
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.faktura.payments import _signed_doc_amount
from myntos.domain.faktura.service import lookup_exchange_rate
from myntos.domain.faktura.service.validation import validate_currency
from myntos.domain.faktura.totals import effective_exchange_rate, nok_restatement, totals
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BAD_DEBT_VOUCHER_TYPE,
    CREDIT_NOTE_REFUND_VOUCHER_TYPE,
    FX_GAIN_ACCOUNT,
    FX_LOSS_ACCOUNT,
    FX_REVALUATION_VOUCHER_TYPE,
    OPPGJOR_JOURNAL_ID,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    REMINDER_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import (
    AlreadyReversedError,
    ChartIncompleteError,
    InvalidAmountError,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.leverandor._revaluation_types import (
    _REVAL_DOC_RE as _REVAL_DOC_RE,
)
from myntos.domain.leverandor._revaluation_types import (
    FxClosingRate as FxClosingRate,
)
from myntos.domain.leverandor._revaluation_types import (
    FxRevaluationBooked as FxRevaluationBooked,
)
from myntos.domain.leverandor._revaluation_types import (
    FxRevaluationItem as FxRevaluationItem,
)
from myntos.domain.leverandor._revaluation_types import (
    FxRevaluationKind as FxRevaluationKind,
)
from myntos.domain.leverandor._revaluation_types import (
    FxRevaluationPreview as FxRevaluationPreview,
)
from myntos.domain.leverandor._revaluation_types import (
    FxRevaluationVoucherLine as FxRevaluationVoucherLine,
)
from myntos.domain.leverandor._revaluation_types import (
    _extract_reval_document_number as _extract_reval_document_number,
)
from myntos.domain.leverandor._revaluation_types import (
    _OpenFxPosition as _OpenFxPosition,
)
from myntos.domain.leverandor.errors import InvalidSupplierInvoiceError
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.service import (
    _RATE_SCALE,
    _signed_inv_amount,
    _validate_exchange_rate,
    effective_nok_gross,
)
from myntos.domain.oppgjor.common import ensure_oppgjor_journal, period_warnings

_DESCRIPTION_LENGTH = 255
_MAX_MANUAL_RATES = 100


async def _prior_revaluation_adjustments(
    db: AsyncSession,
    *,
    company: Company,
    account_number: str,
    as_of_date: date,
) -> dict[tuple[int | None, str], Decimal]:
    """Return net ``debit - credit`` from posted ``valutavurdering`` lines up to ``as_of_date``."""
    rows = (
        await db.execute(
            select(
                TransactionLine.party_id,
                TransactionLine.description,
                TransactionLine.debit,
                TransactionLine.credit,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Account.account_number == account_number,
                Transaction.voucher_type == FX_REVALUATION_VOUCHER_TYPE,
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date <= as_of_date,
            )
        )
    ).all()
    net_by_doc: dict[tuple[int | None, str], Decimal] = {}
    for party_id, desc, debit, credit in rows:
        doc_no = _extract_reval_document_number(desc)
        if doc_no is None:
            continue
        key = (party_id, doc_no)
        net_by_doc[key] = net_by_doc.get(key, ZERO) + ((debit or ZERO) - (credit or ZERO))
    return {k: v for k, v in net_by_doc.items() if v != ZERO}


async def _open_customer_fx_positions(
    db: AsyncSession,
    *,
    company: Company,
    as_of_date: date,
) -> list[_OpenFxPosition]:
    """Open foreign-currency sales invoices on 1500 as of ``as_of_date``."""
    docs = list(
        await db.scalars(
            select(SalesDocument)
            .options(
                selectinload(SalesDocument.lines),
                selectinload(SalesDocument.party),
            )
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
                SalesDocument.document_type == DocumentType.FAKTURA,
                SalesDocument.currency_code != "NOK",
                SalesDocument.issue_date <= as_of_date,
            )
            .order_by(SalesDocument.issue_date, SalesDocument.id)
        )
    )
    if not docs:
        return []

    doc_by_id = {doc.id: doc for doc in docs}
    doc_ids = list(doc_by_id)

    # Credit notes issued on or before as_of_date reducing those invoices.
    credit_notes = list(
        await db.scalars(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines))
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
                SalesDocument.document_type == DocumentType.KREDITNOTA,
                SalesDocument.credits_document_pk.in_(doc_ids),
                SalesDocument.issue_date <= as_of_date,
            )
        )
    )
    credited_foreign: dict[int, Decimal] = {}
    credited_nok: dict[int, Decimal] = {}
    for cn in credit_notes:
        target_id = cn.credits_document_pk
        if target_id is None:
            continue
        cn_tot = totals(cn)
        cn_nok = nok_restatement(cn, cn_tot)
        credited_foreign[target_id] = credited_foreign.get(target_id, ZERO) + cn_tot.payable
        credited_nok[target_id] = credited_nok.get(target_id, ZERO) + (
            cn_nok.payable_nok if cn_nok is not None else cn_tot.payable
        )

    # Payments, reminder charges, and bad-debt write-offs posted on or before as_of_date.
    rows = (
        await db.execute(
            select(
                TransactionLine.settles_document_pk,
                Transaction.voucher_type,
                TransactionLine.debit,
                TransactionLine.credit,
                TransactionLine.currency_code,
                TransactionLine.currency_amount,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date <= as_of_date,
                TransactionLine.settles_document_pk.in_(doc_ids),
            )
        )
    ).all()

    paid_foreign: dict[int, Decimal] = {}
    paid_nok: dict[int, Decimal] = {}
    charges_foreign: dict[int, Decimal] = {}
    charges_nok: dict[int, Decimal] = {}
    writeoff_foreign: dict[int, Decimal] = {}
    writeoff_nok: dict[int, Decimal] = {}

    for row in rows:
        doc_pk = row.settles_document_pk
        if doc_pk is None or doc_pk not in doc_by_id:
            continue
        doc = doc_by_id[doc_pk]
        debit = row.debit or ZERO
        credit = row.credit or ZERO
        if row.voucher_type == REMINDER_VOUCHER_TYPE:
            charges_nok[doc_pk] = charges_nok.get(doc_pk, ZERO) + (debit - credit)
            charges_foreign[doc_pk] = charges_foreign.get(doc_pk, ZERO) + _signed_doc_amount(
                doc,
                debit=debit,
                credit=credit,
                currency_code=row.currency_code,
                currency_amount=row.currency_amount,
                credit_is_positive=False,
            )
        elif row.voucher_type == BAD_DEBT_VOUCHER_TYPE:
            writeoff_nok[doc_pk] = writeoff_nok.get(doc_pk, ZERO) + (credit - debit)
            writeoff_foreign[doc_pk] = writeoff_foreign.get(doc_pk, ZERO) + _signed_doc_amount(
                doc,
                debit=debit,
                credit=credit,
                currency_code=row.currency_code,
                currency_amount=row.currency_amount,
                credit_is_positive=True,
            )
        elif row.voucher_type == CREDIT_NOTE_REFUND_VOUCHER_TYPE:
            continue
        else:
            paid_nok[doc_pk] = paid_nok.get(doc_pk, ZERO) + (credit - debit)
            paid_foreign[doc_pk] = paid_foreign.get(doc_pk, ZERO) + _signed_doc_amount(
                doc,
                debit=debit,
                credit=credit,
                currency_code=row.currency_code,
                currency_amount=row.currency_amount,
                credit_is_positive=True,
            )

    prior_reval_dr_minus_cr = await _prior_revaluation_adjustments(
        db,
        company=company,
        account_number=RECEIVABLES_ACCOUNT,
        as_of_date=as_of_date,
    )

    positions: list[_OpenFxPosition] = []
    for doc in docs:
        doc_tot = totals(doc)
        total_foreign = doc_tot.payable
        cred_f = credited_foreign.get(doc.id, ZERO)
        if cred_f >= total_foreign > ZERO:
            continue
        nok = nok_restatement(doc, doc_tot)
        total_nok = nok.payable_nok if nok is not None else total_foreign
        open_foreign = (
            total_foreign
            - cred_f
            + charges_foreign.get(doc.id, ZERO)
            - paid_foreign.get(doc.id, ZERO)
            - writeoff_foreign.get(doc.id, ZERO)
        )
        base_carrying_nok = (
            total_nok
            - credited_nok.get(doc.id, ZERO)
            + charges_nok.get(doc.id, ZERO)
            - paid_nok.get(doc.id, ZERO)
            - writeoff_nok.get(doc.id, ZERO)
        )
        if open_foreign <= ZERO or base_carrying_nok <= ZERO:
            continue
        doc_number = doc.document_number or str(doc.id)
        # On 1500 (debit-normal), a prior gain debited 1500 (+carrying) and a
        # prior loss credited 1500 (-carrying).
        prior_adj = prior_reval_dr_minus_cr.get((doc.party_id, doc_number), ZERO)
        carrying_nok = quantize_money(base_carrying_nok + prior_adj)
        if prior_adj != ZERO:
            rate = (carrying_nok / open_foreign).quantize(_RATE_SCALE, rounding=ROUND_HALF_UP)
        else:
            rate = (effective_exchange_rate(doc) or Decimal("1.000000")).quantize(
                _RATE_SCALE, rounding=ROUND_HALF_UP
            )
        assert doc.issue_date is not None  # noqa: S101 - issued documents carry issue_date
        positions.append(
            _OpenFxPosition(
                kind=FxRevaluationKind.KUNDEFORDRING,
                account_number=RECEIVABLES_ACCOUNT,
                document_id=doc.id,
                document_number=doc_number,
                document_date=doc.issue_date,
                party_id=doc.party_id,
                party_name=doc.buyer_name,
                is_credit_note=False,
                currency=doc.currency_code,
                open_foreign_amount=open_foreign,
                carrying_rate=rate,
                carrying_nok=carrying_nok,
            )
        )
    return positions


async def _open_supplier_fx_positions(
    db: AsyncSession,
    *,
    company: Company,
    as_of_date: date,
) -> list[_OpenFxPosition]:
    """Open foreign-currency supplier invoices and credit notes on 2400 as of ``as_of_date``."""
    invoices = list(
        await db.scalars(
            select(SupplierInvoice)
            .options(selectinload(SupplierInvoice.party))
            .where(
                SupplierInvoice.company_id == company.id,
                SupplierInvoice.currency != "NOK",
                SupplierInvoice.invoice_date <= as_of_date,
            )
            .order_by(SupplierInvoice.invoice_date, SupplierInvoice.id)
        )
    )
    if not invoices:
        return []

    inv_by_id = {inv.id: inv for inv in invoices}
    inv_ids = list(inv_by_id)
    tx_pks = [inv.transaction_pk for inv in invoices]

    # Reversed purchase vouchers (reversals carry the original posting date <= as_of_date).
    reversed_tx_pks = set(
        await db.scalars(
            select(Transaction.reverses_transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.reverses_transaction_pk.in_(tx_pks),
                Transaction.transaction_date <= as_of_date,
            )
        )
    )

    rows = (
        await db.execute(
            select(
                TransactionLine.settles_supplier_invoice_pk,
                TransactionLine.debit,
                TransactionLine.credit,
                TransactionLine.currency_code,
                TransactionLine.currency_amount,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date <= as_of_date,
                TransactionLine.settles_supplier_invoice_pk.in_(inv_ids),
            )
        )
    ).all()

    paid_foreign: dict[int, Decimal] = {}
    paid_nok: dict[int, Decimal] = {}
    for row in rows:
        inv_pk = row.settles_supplier_invoice_pk
        if inv_pk is None or inv_pk not in inv_by_id:
            continue
        inv = inv_by_id[inv_pk]
        debit = row.debit or ZERO
        credit = row.credit or ZERO
        moved_nok = (credit - debit) if inv.is_credit_note else (debit - credit)
        moved_doc = _signed_inv_amount(
            inv,
            debit=debit,
            credit=credit,
            currency_code=row.currency_code,
            currency_amount=row.currency_amount,
        )
        paid_nok[inv.id] = paid_nok.get(inv.id, ZERO) + moved_nok
        paid_foreign[inv.id] = paid_foreign.get(inv.id, ZERO) + moved_doc

    prior_reval_dr_minus_cr = await _prior_revaluation_adjustments(
        db,
        company=company,
        account_number=PAYABLES_ACCOUNT,
        as_of_date=as_of_date,
    )

    positions: list[_OpenFxPosition] = []
    for inv in invoices:
        if inv.transaction_pk in reversed_tx_pks:
            continue
        open_foreign = inv.gross_amount - paid_foreign.get(inv.id, ZERO)
        base_carrying_nok = effective_nok_gross(inv) - paid_nok.get(inv.id, ZERO)
        if open_foreign <= ZERO or base_carrying_nok <= ZERO:
            continue
        raw_prior = prior_reval_dr_minus_cr.get((inv.party_id, inv.invoice_number), ZERO)
        # Regular payables on 2400 are credit-normal (a loss credits 2400,
        # increasing carrying NOK); supplier credit notes are debit-normal.
        prior_adj = raw_prior if inv.is_credit_note else -raw_prior
        carrying_nok = quantize_money(base_carrying_nok + prior_adj)
        carrying_rate = (
            (carrying_nok / open_foreign).quantize(_RATE_SCALE, rounding=ROUND_HALF_UP)
            if prior_adj != ZERO
            else inv.exchange_rate.quantize(_RATE_SCALE, rounding=ROUND_HALF_UP)
        )
        positions.append(
            _OpenFxPosition(
                kind=FxRevaluationKind.LEVERANDORGJELD,
                account_number=PAYABLES_ACCOUNT,
                document_id=inv.id,
                document_number=inv.invoice_number,
                document_date=inv.invoice_date,
                party_id=inv.party_id,
                party_name=inv.party.name,
                is_credit_note=inv.is_credit_note,
                currency=inv.currency,
                open_foreign_amount=open_foreign,
                carrying_rate=carrying_rate,
                carrying_nok=carrying_nok,
            )
        )
    return positions


async def _reval_vouchers_standing(
    db: AsyncSession, *, company: Company, as_of_date: date, prior_years_only: bool
) -> list[tuple[int, str, date]]:
    """Return standing (not reversed on or before ``as_of_date``) FX revaluation vouchers."""
    date_cond = (
        Transaction.gl_posting_date < date(as_of_date.year, 1, 1)
        if prior_years_only
        else Transaction.gl_posting_date == as_of_date
    )
    revals = (
        await db.execute(
            select(Transaction.id, Transaction.transaction_id, Transaction.gl_posting_date)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.voucher_type == FX_REVALUATION_VOUCHER_TYPE,
                date_cond,
                Transaction.reverses_transaction_pk.is_(None),
                Transaction.posted_at.is_not(None),
            )
        )
    ).all()
    if not revals:
        return []
    # Reversals dated in the following year (1 January) leave 31 December standing.
    reversed_ids = set(
        await db.scalars(
            select(Transaction.reverses_transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.reverses_transaction_pk.in_([r.id for r in revals]),
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date <= as_of_date,
            )
        )
    )
    return [(r.id, r.transaction_id, r.gl_posting_date) for r in revals if r.id not in reversed_ids]


async def _existing_revaluation_warning(
    db: AsyncSession, *, company: Company, as_of_date: date
) -> list[str]:
    """Warn if a standing FX revaluation voucher already exists on ``as_of_date``."""
    standing = await _reval_vouchers_standing(
        db, company=company, as_of_date=as_of_date, prior_years_only=False
    )
    if not standing:
        return []
    joined = ", ".join(tx_no for _, tx_no, _ in standing)
    later_revs = list(
        await db.scalars(
            select(Transaction.gl_posting_date)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.reverses_transaction_pk.in_([s[0] for s in standing]),
                Transaction.posted_at.is_not(None),
                Transaction.gl_posting_date > as_of_date,
            )
        )
    )
    if later_revs:
        rev_day = min(later_revs)
        return [
            f"Det finnes allerede et bokført valutavurderingsbilag per {as_of_date:%d.%m.%Y} "
            f"({joined}) som er tilbakeført i nytt år ({rev_day:%d.%m.%Y}), slik at bilaget "
            f"fortsatt står per {as_of_date:%d.%m.%Y}. Bruk mode=rett ved reversering for å "
            "rette en feil valutavurdering på samme dato."
        ]
    return [
        f"Det finnes allerede et bokført valutavurderingsbilag per {as_of_date:%d.%m.%Y} "
        f"({joined}). Reverser eksisterende bilag på samme dato (mode=rett) før du bokfører "
        "på nytt for å unngå dobbeltføring."
    ]


async def _unreversed_prior_year_revaluation_warning(
    db: AsyncSession, *, company: Company, as_of_date: date
) -> list[str]:
    """Warn if a prior-year FX revaluation has not been reversed by ``as_of_date``."""
    standing = await _reval_vouchers_standing(
        db, company=company, as_of_date=as_of_date, prior_years_only=True
    )
    if not standing:
        return []
    joined = ", ".join(f"{tx_no} ({on:%d.%m.%Y})" for _, tx_no, on in standing)
    return [
        f"Tidligere års valutavurdering ({joined}) er ikke reversert per 1. januar. "
        "Reverser den på 1. januar i påfølgende år for å unngå at gammel kursdifferanse "
        "blir liggende igjen på 1500/2400 etter betaling."
    ]


def _validate_manual_rates(rates: Mapping[str, Decimal] | None) -> dict[str, Decimal]:
    """Validate optional caller-supplied ``{ISO_CODE: nok_per_unit}`` closing rates."""
    manual_rates: dict[str, Decimal] = {}
    if rates is None:
        return manual_rates
    if len(rates) > _MAX_MANUAL_RATES:
        raise InvalidSupplierInvoiceError(f"for mange valutakurser (maks {_MAX_MANUAL_RATES})")
    for raw_code, raw_rate in rates.items():
        if "\x00" in raw_code:
            raise InvalidSupplierInvoiceError("feltet inneholder ugyldige tegn")
        code = validate_currency(raw_code)
        if code == "NOK":
            if (
                not isinstance(raw_rate, Decimal)
                or not raw_rate.is_finite()
                or raw_rate != Decimal("1")
            ):
                raise InvalidExchangeRateError("valutakurs må være 1 for NOK")
            continue
        manual_rates[code] = _validate_exchange_rate(raw_rate)
    return manual_rates


async def _plan_fx_revaluation(
    db: AsyncSession,
    *,
    company: Company,
    as_of_date: date,
    rates: Mapping[str, Decimal] | None = None,
    for_booking: bool = False,
    prefetched_rates: Mapping[str, FxClosingRate] | None = None,
    preloaded_positions: Sequence[_OpenFxPosition] | None = None,
) -> tuple[FxRevaluationPreview, dict[str, Account]]:
    """Compute open FX items, closing rates, gain/loss split, and balanced voucher lines."""
    # Validate caller-provided rates up front so invalid currencies or rates
    # fail clearly even when there are no open items in that currency.
    manual_rates = _validate_manual_rates(rates)

    if preloaded_positions is not None:
        all_positions = list(preloaded_positions)
    else:
        customer_positions = await _open_customer_fx_positions(
            db, company=company, as_of_date=as_of_date
        )
        supplier_positions = await _open_supplier_fx_positions(
            db, company=company, as_of_date=as_of_date
        )
        all_positions = [*customer_positions, *supplier_positions]

    needed_currencies = sorted({pos.currency for pos in all_positions})
    cached = prefetched_rates or {}
    if not for_booking and (set(needed_currencies) - manual_rates.keys() - cached.keys()):
        await release_db_before_io(db)
    closing_rates: dict[str, FxClosingRate] = {}
    for code in needed_currencies:
        if code in manual_rates:
            closing_rates[code] = FxClosingRate(
                currency=code,
                closing_rate=manual_rates[code],
                quoted_on=as_of_date,
                source="manuell",
            )
        elif code in cached:
            closing_rates[code] = cached[code]
        else:
            if for_booking:
                raise ExchangeRateUnavailableError(
                    f"valutakurs for {code} per {as_of_date.isoformat()} er ikke tilgjengelig; "
                    "prøv igjen eller oppgi kurs manuelt"
                )
            fetched = await lookup_exchange_rate(code, on=as_of_date)
            closing_rates[code] = FxClosingRate(
                currency=code,
                closing_rate=fetched.kroner_per_unit.quantize(_RATE_SCALE, rounding=ROUND_HALF_UP),
                quoted_on=fetched.quoted_on,
                source="norges_bank",
            )

    items: list[FxRevaluationItem] = []
    total_gain = ZERO
    total_loss = ZERO
    for pos in all_positions:
        rate_info = closing_rates[pos.currency]
        raw_closing = pos.open_foreign_amount * rate_info.closing_rate
        if (
            not raw_closing.is_finite()
            or abs(raw_closing.adjusted()) > posting.MAX_DECIMAL_EXPONENT
        ):
            raise InvalidAmountError("beløpet er for stort")
        closing_nok = quantize_money(raw_closing)
        # Receivables (1500) and supplier credit notes (2400 debit) gain when closing NOK rises;
        # regular supplier payables (2400 credit) gain when closing NOK falls.
        if pos.kind is FxRevaluationKind.KUNDEFORDRING or pos.is_credit_note:
            fx_diff = closing_nok - pos.carrying_nok
        else:
            fx_diff = pos.carrying_nok - closing_nok
        if fx_diff != ZERO and abs(fx_diff.adjusted()) > posting.MAX_DECIMAL_EXPONENT:
            raise InvalidAmountError("beløpet er for stort")

        gain = max(ZERO, fx_diff)
        loss = -fx_diff if fx_diff < ZERO else ZERO
        total_gain += gain
        total_loss += loss
        if (total_gain != ZERO and abs(total_gain.adjusted()) > posting.MAX_DECIMAL_EXPONENT) or (
            total_loss != ZERO and abs(total_loss.adjusted()) > posting.MAX_DECIMAL_EXPONENT
        ):
            raise InvalidAmountError("beløpet er for stort")
        items.append(
            FxRevaluationItem(
                kind=pos.kind,
                account_number=pos.account_number,
                document_id=pos.document_id,
                document_number=pos.document_number,
                document_date=pos.document_date,
                party_id=pos.party_id,
                party_name=pos.party_name,
                is_credit_note=pos.is_credit_note,
                currency=pos.currency,
                open_foreign_amount=pos.open_foreign_amount,
                carrying_rate=pos.carrying_rate,
                carrying_nok=pos.carrying_nok,
                closing_rate=rate_info.closing_rate,
                closing_nok=closing_nok,
                unrealized_gain=gain,
                unrealized_loss=loss,
                fx_difference=fx_diff,
            )
        )

    if for_booking:
        if total_gain > ZERO:
            await kontoplan.ensure_seeded_account(db, company=company, number=FX_GAIN_ACCOUNT)
        if total_loss > ZERO:
            await kontoplan.ensure_seeded_account(db, company=company, number=FX_LOSS_ACCOUNT)

    accounts = await ledger_service._accounts_by_number(db, company)

    def _acct_desc(number: str, fallback: str) -> str:
        acc = accounts.get(number)
        return acc.description if acc is not None else fallback

    planned_lines: list[FxRevaluationVoucherLine] = []
    for item in items:
        if item.fx_difference == ZERO:
            continue
        acc_fallback = (
            "Kundefordringer" if item.account_number == RECEIVABLES_ACCOUNT else "Leverandørgjeld"
        )
        rate_txt = f"{item.closing_rate:.6f}".rstrip("0").rstrip(".")
        line_desc = (
            f"Valutavurdering {item.document_number} "
            f"({item.currency} {item.open_foreign_amount} @ {rate_txt}), {item.party_name}"
        )[:_DESCRIPTION_LENGTH]
        planned_lines.append(
            FxRevaluationVoucherLine(
                account_number=item.account_number,
                account_description=_acct_desc(item.account_number, acc_fallback),
                party_id=item.party_id,
                party_name=item.party_name,
                description=line_desc,
                debit=item.fx_difference if item.fx_difference > ZERO else ZERO,
                credit=-item.fx_difference if item.fx_difference < ZERO else ZERO,
            )
        )

    if total_gain > ZERO:
        planned_lines.append(
            FxRevaluationVoucherLine(
                account_number=FX_GAIN_ACCOUNT,
                account_description=_acct_desc(FX_GAIN_ACCOUNT, "Valutagevinst"),
                party_id=None,
                party_name=None,
                description=f"Urealisert valutagevinst per {as_of_date:%d.%m.%Y}",
                debit=ZERO,
                credit=total_gain,
            )
        )
    if total_loss > ZERO:
        planned_lines.append(
            FxRevaluationVoucherLine(
                account_number=FX_LOSS_ACCOUNT,
                account_description=_acct_desc(FX_LOSS_ACCOUNT, "Valutatap"),
                party_id=None,
                party_name=None,
                description=f"Urealisert valutatap per {as_of_date:%d.%m.%Y}",
                debit=total_loss,
                credit=ZERO,
            )
        )

    total_debit = sum((ln.debit for ln in planned_lines), ZERO)
    total_credit = sum((ln.credit for ln in planned_lines), ZERO)

    warnings: list[str] = []
    if not for_booking:
        warnings.extend(await period_warnings(db, company, as_of_date))
        warnings.extend(
            await _existing_revaluation_warning(db, company=company, as_of_date=as_of_date)
        )
        warnings.extend(
            await _unreversed_prior_year_revaluation_warning(
                db, company=company, as_of_date=as_of_date
            )
        )

    preview = FxRevaluationPreview(
        as_of_date=as_of_date,
        closing_rates=tuple(closing_rates[c] for c in needed_currencies),
        items=tuple(items),
        total_unrealized_gain=total_gain,
        total_unrealized_loss=total_loss,
        net_fx_effect=total_gain - total_loss,
        total_debit=total_debit,
        total_credit=total_credit,
        lines=tuple(planned_lines),
        warnings=tuple(warnings),
    )
    return preview, accounts


async def preview_fx_revaluation(
    db: AsyncSession,
    *,
    company: Company,
    as_of_date: date,
    rates: Mapping[str, Decimal] | None = None,
) -> FxRevaluationPreview:
    """Preview year-end unrealized FX revaluation across open 1500 and 2400 FX items (read-only)."""
    preview, _ = await _plan_fx_revaluation(
        db, company=company, as_of_date=as_of_date, rates=rates, for_booking=False
    )
    return preview


async def post_fx_revaluation(
    db: AsyncSession,
    *,
    company: Company,
    as_of_date: date,
    rates: Mapping[str, Decimal] | None = None,
    description: str | None = None,
    created_by_user_id: int | None = None,
    agent_key_id: int | None = None,
) -> FxRevaluationBooked:
    """Post a balanced VAT-free FX revaluation voucher on ``as_of_date`` in journal ``BILAG``."""
    if description is not None and "\x00" in description:
        raise InvalidSupplierInvoiceError("feltet inneholder ugyldige tegn")
    # Pre-fetch Norges Bank closing rates OUTSIDE FinancialYear FOR SHARE / Journal locks.
    manual_rates = _validate_manual_rates(rates)
    manual_codes = set(manual_rates)
    pre_positions = [
        *(await _open_customer_fx_positions(db, company=company, as_of_date=as_of_date)),
        *(await _open_supplier_fx_positions(db, company=company, as_of_date=as_of_date)),
    ]
    needed_auto = sorted({pos.currency for pos in pre_positions} - manual_codes)
    prefetched: dict[str, FxClosingRate] = {}
    if needed_auto:
        await release_db_before_io(db)
        for code in needed_auto:
            fetched = await lookup_exchange_rate(code, on=as_of_date)
            prefetched[code] = FxClosingRate(
                currency=code,
                closing_rate=fetched.kroner_per_unit.quantize(_RATE_SCALE, rounding=ROUND_HALF_UP),
                quoted_on=fetched.quoted_on,
                source="norges_bank",
            )

    # Lock FinancialYear -> Journal(BILAG) BEFORE computing open positions and
    # prior-revaluation adjustments so concurrent FX revaluations on different
    # dates serialize instead of double-counting from a stale pre-lock preview.
    # If a newly committed currency appears after pre-fetch, release locks before
    # fetching its rate from Norges Bank so external HTTP never runs under locks.
    financial_year = None
    journal = None
    locked_positions: list[_OpenFxPosition] = []
    for attempt in range(2):
        financial_year = await ledger_service.ensure_financial_year(
            db, company, as_of_date.year, on=as_of_date
        )
        journal = await ensure_oppgjor_journal(db, company)
        await db.execute(select(Journal.id).where(Journal.id == journal.id).with_for_update())
        existing_warning = await _existing_revaluation_warning(
            db, company=company, as_of_date=as_of_date
        )
        if existing_warning:
            raise InvalidSupplierInvoiceError(existing_warning[0])

        locked_positions = [
            *(await _open_customer_fx_positions(db, company=company, as_of_date=as_of_date)),
            *(await _open_supplier_fx_positions(db, company=company, as_of_date=as_of_date)),
        ]
        missing_currencies = sorted(
            {pos.currency for pos in locked_positions} - manual_codes - prefetched.keys()
        )
        if not missing_currencies:
            break
        if attempt == 0:
            await release_db_before_io(db)
            for code in missing_currencies:
                fetched = await lookup_exchange_rate(code, on=as_of_date)
                prefetched[code] = FxClosingRate(
                    currency=code,
                    closing_rate=fetched.kroner_per_unit.quantize(
                        _RATE_SCALE, rounding=ROUND_HALF_UP
                    ),
                    quoted_on=fetched.quoted_on,
                    source="norges_bank",
                )
    assert financial_year is not None and journal is not None  # noqa: S101

    preview, accounts = await _plan_fx_revaluation(
        db,
        company=company,
        as_of_date=as_of_date,
        rates=rates,
        for_booking=True,
        prefetched_rates=prefetched,
        preloaded_positions=locked_positions,
    )
    if not preview.lines:
        raise InvalidSupplierInvoiceError(
            f"det er ingen urealiserte valutadifferanser å bokføre per {as_of_date:%d.%m.%Y}"
        )

    needed_accounts = {ln.account_number for ln in preview.lines}
    for number in needed_accounts:
        if number not in accounts:
            raise ChartIncompleteError(f"kontoplanen mangler konto {number}")
        if not accounts[number].is_active:
            from myntos.domain.ledger.errors import InactiveAccountError

            raise InactiveAccountError(f"konto {number} er deaktivert i kontoplanen")

    voucher_no = await ledger_service._next_voucher_number(db, journal.id, financial_year.year)
    voucher_desc = (
        (description or "").strip() or f"Valutavurdering av åpne poster per {as_of_date:%d.%m.%Y}"
    )[:_DESCRIPTION_LENGTH]

    tx_lines: list[TransactionLine] = []
    for index, planned in enumerate(preview.lines, start=1):
        tx_lines.append(
            TransactionLine(
                record_id=str(index),
                account=accounts[planned.account_number],
                party_id=planned.party_id,
                description=planned.description[:_DESCRIPTION_LENGTH],
                debit=planned.debit,
                credit=planned.credit,
            )
        )

    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=voucher_no,
        financial_year=financial_year.year,
        period=as_of_date.month,
        transaction_date=as_of_date,
        gl_posting_date=as_of_date,
        description=voucher_desc,
        voucher_type=FX_REVALUATION_VOUCHER_TYPE,
        source_document_id=f"VALUTA-{as_of_date.isoformat()}",
        created_by_user_id=created_by_user_id,
    )
    if agent_key_id is not None:
        transaction.created_via_agent_key_id = agent_key_id
    transaction.lines = tx_lines
    posting.post(transaction)
    db.add(transaction)
    await db.flush()

    total_debit, total_credit = posting.totals(transaction)
    return FxRevaluationBooked(
        preview=preview,
        voucher_id=transaction.id,
        voucher_no=transaction.transaction_id,
        journal_id=OPPGJOR_JOURNAL_ID,
        voucher_type=FX_REVALUATION_VOUCHER_TYPE,
        description=voucher_desc,
        total_debit=total_debit,
        total_credit=total_credit,
    )


async def reverse_fx_revaluation(
    db: AsyncSession,
    *,
    company: Company,
    voucher_id: int,
    mode: Literal["nytt_aar", "rett"] = "nytt_aar",
    reversal_date: date | None = None,
    description: str | None = None,
    created_by_user_id: int | None = None,
    agent_key_id: int | None = None,
) -> Transaction:
    """Reverse an FX revaluation voucher in ``nytt_aar`` (1 Jan) or ``rett`` (same date) mode."""
    if description is not None and "\x00" in description:
        raise InvalidSupplierInvoiceError("feltet inneholder ugyldige tegn")
    if mode not in ("nytt_aar", "rett"):
        raise InvalidSupplierInvoiceError("ugyldig reverseringsmodus: bruk 'nytt_aar' eller 'rett'")

    original = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_id)
    if original.voucher_type != FX_REVALUATION_VOUCHER_TYPE:
        raise InvalidSupplierInvoiceError("bilaget er ikke et valutavurderingsbilag")
    if original.reverses_transaction_pk is not None:
        raise AlreadyReversedError("et reverseringsbilag kan ikke reverseres på nytt")

    if reversal_date is not None:
        rev_date = reversal_date
    elif mode == "rett":
        rev_date = original.gl_posting_date
    else:
        if original.gl_posting_date.year >= 9999:
            raise InvalidSupplierInvoiceError("reverseringsdato er utenfor gyldig år")
        rev_date = date(original.gl_posting_date.year + 1, 1, 1)

    if rev_date < original.gl_posting_date:
        raise InvalidSupplierInvoiceError(
            f"reverseringsdato ({rev_date:%d.%m.%Y}) kan ikke være før "
            f"valutavurderingsdatoen ({original.gl_posting_date:%d.%m.%Y})"
        )

    # Canonical lock order: FinancialYear (rev_date.year) -> Journal FOR UPDATE before
    # checking existing_rev and reversing, preventing 3-way Journal -> FY deadlocks with
    # period_locks. Only rev_date.year is locked because mode="nytt_aar" reverses a closed
    # prior-year revaluation on Jan 1 of the next (open) financial year.
    await ledger_service.ensure_financial_year(db, company, rev_date.year, on=rev_date)

    await db.execute(select(Journal.id).where(Journal.id == original.journal_id).with_for_update())
    existing_rev = await db.scalar(
        select(Transaction).where(Transaction.reverses_transaction_pk == original.id)
    )
    if existing_rev is not None:
        if existing_rev.gl_posting_date > original.gl_posting_date:
            raise AlreadyReversedError(
                f"valutavurderingsbilaget er allerede tilbakeført per "
                f"{existing_rev.gl_posting_date:%d.%m.%Y} (nytt år) og kan ikke reverseres på "
                f"nytt på {original.gl_posting_date:%d.%m.%Y}. Bruk mode=rett ved reversering "
                "når en feil valutavurdering skal rettes samme år"
            )
        raise AlreadyReversedError("valutavurderingsbilaget er allerede reversert")

    rev_desc = (
        (description or "").strip()
        or f"Reversering av valutavurdering {original.transaction_id} per {rev_date:%d.%m.%Y}"
    )[:_DESCRIPTION_LENGTH]
    reversal = await ledger_service.reverse_cash_flow(
        db,
        company=company,
        voucher_pk=original.id,
        created_by_user_id=created_by_user_id,
        reversal_date_override=rev_date,
        fx_reversal_mode=mode,
        description_override=rev_desc,
    )
    if agent_key_id is not None:
        reversal.created_via_agent_key_id = agent_key_id
        await db.flush()
    return reversal
