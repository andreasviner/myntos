"""Read-only view builders for MVA code-6 reclassifications and termin transfers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.codes import MVA_CODES
from myntos.domain.mva.periods import PeriodType, UnknownPeriodError, parse_period_type, termin_for

ADJUSTMENT_JOURNAL_ID = "MVAJ"
TERMINFLYTTING_VOUCHER_TYPE = "mva_terminflytting"
KODE6_RECLASS_VOUCHER_TYPE = "mva_kode6_ompostering"
_PAIR_PREFIX = "mvaflytt:"
ZERO = Decimal("0.00")


def _period_type(company: Company) -> PeriodType:
    raw = company.vat_period_type or PeriodType.TO_MAANEDER.value
    try:
        return parse_period_type(raw)
    except UnknownPeriodError:
        return PeriodType.TO_MAANEDER


def _pair_key(source_document_id: str | None) -> tuple[str, str] | None:
    if not source_document_id or not source_document_id.startswith(_PAIR_PREFIX):
        return None
    parts = source_document_id.rsplit(":", 1)
    if len(parts) != 2 or parts[1] not in {"fra", "til"}:
        return None
    return parts[0], parts[1]


@dataclass(frozen=True)
class Code6ReclassificationView:
    id: int
    voucher_no: str
    occurred_on: date
    termin_label: str
    tax_code: str
    basis: Decimal
    account_number: str
    account_description: str
    description: str
    is_reversal: bool
    reversed_by_id: int | None


@dataclass(frozen=True)
class TermTransferView:
    id: int
    from_voucher_id: int
    from_voucher_no: str
    from_date: date
    from_termin_label: str
    to_voucher_id: int
    to_voucher_no: str
    to_date: date
    to_termin_label: str
    tax_code: str
    side: str
    basis: Decimal
    vat_amount: Decimal
    account_number: str
    account_description: str
    description: str
    is_reversed: bool
    reversed_by_from_id: int | None
    reversed_by_to_id: int | None


def describe_code6_reclassification(
    company: Company,
    transaction: Transaction,
    reversed_by_id: int | None,
    *,
    period_type: PeriodType | None = None,
) -> Code6ReclassificationView | None:
    taxed = next((ln for ln in transaction.lines if ln.tax_code is not None), None)
    if taxed is None or taxed.tax_code is None:
        return None
    base = taxed.tax_base or ZERO
    signed_base = -base if (taxed.debit or ZERO) > ZERO else base
    resolved_pt = period_type if period_type is not None else _period_type(company)
    return Code6ReclassificationView(
        id=transaction.id,
        voucher_no=transaction.transaction_id,
        occurred_on=transaction.transaction_date,
        termin_label=termin_for(resolved_pt, transaction.gl_posting_date).label,
        tax_code=taxed.tax_code.code,
        basis=signed_base,
        account_number=taxed.account.account_number,
        account_description=taxed.account.description,
        description=transaction.description,
        is_reversal=transaction.reverses_transaction_pk is not None,
        reversed_by_id=reversed_by_id,
    )


def describe_term_transfer(
    company: Company,
    from_tx: Transaction,
    to_tx: Transaction,
    *,
    reversed_by_from_id: int | None,
    reversed_by_to_id: int | None,
    from_period_type: PeriodType | None = None,
    to_period_type: PeriodType | None = None,
) -> TermTransferView | None:
    taxed = next((ln for ln in to_tx.lines if ln.tax_code is not None), None)
    if taxed is None or taxed.tax_code is None:
        return None
    code = taxed.tax_code.code
    known = MVA_CODES.get(code)
    side = known.kind.value if known is not None else "utgaaende"
    basis = taxed.tax_base or ZERO
    vat = (taxed.credit_tax_amount or ZERO) + (taxed.debit_tax_amount or ZERO)
    default_pt = _period_type(company)
    from_termin = termin_for(from_period_type or default_pt, from_tx.gl_posting_date)
    to_termin = termin_for(to_period_type or default_pt, to_tx.gl_posting_date)
    suffix = f" (ut av {from_termin.label})"
    clean_desc = (
        from_tx.description.removesuffix(suffix)
        if from_tx.description.endswith(suffix)
        else from_tx.description
    )
    return TermTransferView(
        id=from_tx.id,
        from_voucher_id=from_tx.id,
        from_voucher_no=from_tx.transaction_id,
        from_date=from_tx.transaction_date,
        from_termin_label=from_termin.label,
        to_voucher_id=to_tx.id,
        to_voucher_no=to_tx.transaction_id,
        to_date=to_tx.transaction_date,
        to_termin_label=to_termin.label,
        tax_code=code,
        side=side,
        basis=basis,
        vat_amount=vat,
        account_number=taxed.account.account_number,
        account_description=taxed.account.description,
        description=clean_desc,
        is_reversed=reversed_by_from_id is not None or reversed_by_to_id is not None,
        reversed_by_from_id=reversed_by_from_id,
        reversed_by_to_id=reversed_by_to_id,
    )


async def resolve_period_type_for_line(
    db: AsyncSession,
    company: Company,
    setup: naering_module.Naeringer,
    *,
    day: date,
    account_number: str,
) -> PeriodType:
    """Resolve the effective historical / split-næring ``PeriodType`` for ``(day, account)``."""
    cat = setup.of_line(day, account_number)
    eff = await mva_service.effective_naering_for_year(
        db, company, setup.get(cat.value), setup, day.year
    )
    return eff.period_type


async def list_reclassifications(
    db: AsyncSession, *, company: Company, financial_year: int
) -> tuple[list[TermTransferView], list[Code6ReclassificationView]]:
    """Return ``(term_transfers, code6_reclassifications)`` touching ``financial_year``."""
    setup = await naering_module.load(db, company)
    code6_txs = list(
        await db.scalars(
            ledger_service._voucher_query()
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == ADJUSTMENT_JOURNAL_ID,
                Transaction.voucher_type == KODE6_RECLASS_VOUCHER_TYPE,
                Transaction.financial_year == financial_year,
            )
            .order_by(Transaction.transaction_date.desc(), Transaction.id.desc())
        )
    )
    code6_reversals = await ledger_service._reversal_map(db, [t.id for t in code6_txs])
    code6_views: list[Code6ReclassificationView] = []
    for t in code6_txs:
        taxed = next((ln for ln in t.lines if ln.tax_code is not None), None)
        pt = (
            await resolve_period_type_for_line(
                db,
                company,
                setup,
                day=t.gl_posting_date,
                account_number=taxed.account.account_number,
            )
            if taxed is not None
            else None
        )
        view = describe_code6_reclassification(
            company, t, code6_reversals.get(t.id), period_type=pt
        )
        if view is not None:
            code6_views.append(view)

    # Find pair tokens touching financial_year, then load both halves so cross-year
    # transfers (e.g. Nov-Dec -> Jan-Feb) display complete pair info in either year.
    matching_refs = list(
        await db.scalars(
            select(Transaction.source_document_id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == ADJUSTMENT_JOURNAL_ID,
                Transaction.voucher_type == TERMINFLYTTING_VOUCHER_TYPE,
                Transaction.reverses_transaction_pk.is_(None),
                Transaction.financial_year == financial_year,
                Transaction.source_document_id.is_not(None),
            )
        )
    )
    pair_prefixes = {parsed[0] for ref in matching_refs if (parsed := _pair_key(ref)) is not None}
    if not pair_prefixes:
        return [], code6_views

    wanted_refs = [f"{prefix}:{role}" for prefix in pair_prefixes for role in ("fra", "til")]
    pair_txs = list(
        await db.scalars(
            ledger_service._voucher_query()
            .where(
                Journal.company_id == company.id,
                Journal.journal_id == ADJUSTMENT_JOURNAL_ID,
                Transaction.voucher_type == TERMINFLYTTING_VOUCHER_TYPE,
                Transaction.reverses_transaction_pk.is_(None),
                Transaction.source_document_id.in_(wanted_refs),
            )
            .order_by(Transaction.id.desc())
        )
    )
    pair_reversals = await ledger_service._reversal_map(db, [t.id for t in pair_txs])
    grouped: dict[str, dict[str, Transaction]] = {}
    for tx in pair_txs:
        parsed = _pair_key(tx.source_document_id)
        if parsed is None:
            continue
        grouped.setdefault(parsed[0], {})[parsed[1]] = tx

    transfers: list[TermTransferView] = []
    for roles in grouped.values():
        from_tx = roles.get("fra")
        to_tx = roles.get("til")
        if from_tx is None or to_tx is None:
            continue
        taxed = next((ln for ln in to_tx.lines if ln.tax_code is not None), None)
        from_pt: PeriodType | None = None
        to_pt: PeriodType | None = None
        if taxed is not None:
            acc_no = taxed.account.account_number
            from_pt = await resolve_period_type_for_line(
                db, company, setup, day=from_tx.gl_posting_date, account_number=acc_no
            )
            to_pt = await resolve_period_type_for_line(
                db, company, setup, day=to_tx.gl_posting_date, account_number=acc_no
            )
        transfer_view = describe_term_transfer(
            company,
            from_tx,
            to_tx,
            reversed_by_from_id=pair_reversals.get(from_tx.id),
            reversed_by_to_id=pair_reversals.get(to_tx.id),
            from_period_type=from_pt,
            to_period_type=to_pt,
        )
        if transfer_view is not None:
            transfers.append(transfer_view)
    transfers.sort(key=lambda item: (item.from_date, item.id), reverse=True)
    return transfers, code6_views
