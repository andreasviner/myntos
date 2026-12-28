"""Securities register (verdipapirer), VERD ledger posting, broker transfers, and formue routes."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
    key_write,
)
from myntos.api.v1.verdipapirer_csv import router as _csv_router
from myntos.api.v1.verdipapirer_formue import router as _formue_router
from myntos.api.v1.verdipapirer_schemas import (
    AccountTransferItemResponse,
    AccountTransferPayload,
    AccountTransferPostedResponse,
    BrokerAccountBalanceResponse,
    FritaksmetodenOverviewResponse,
    OwnedSecurityResponse,
    SecuritiesListResponse,
    SecuritiesOverviewResponse,
    SecurityCreatePayload,
    SecurityDividendPayload,
    SecurityEventPostedResponse,
    SecurityGlReconciliationResponse,
    SecurityPatchPayload,
    SecurityPurchasePayload,
    SecurityReversalPayload,
    SecuritySalePayload,
    SecurityTransactionResponse,
    SecurityValuationPayload,
)
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.chart import BANK_FEE_ACCOUNT, VERDIPAPIR_JOURNAL_ID
from myntos.domain.ledger.lookups import voucher_numbers_by_id as _voucher_numbers
from myntos.domain.ledger.models import Company
from myntos.domain.verdipapirer import service
from myntos.domain.verdipapirer.models import (
    OwnedSecurity,
    SecurityTransaction,
)

router = APIRouter(tags=["verdipapirer"])
router.include_router(_formue_router)
router.include_router(_csv_router)
_ZERO = Decimal("0.00")
_UNIT_QUANT = Decimal("0.0001")


# --- Response builders -------------------------------------------------------------


def _event_response(
    ev: SecurityTransaction, voucher_nos: dict[int, str]
) -> SecurityTransactionResponse:
    return SecurityTransactionResponse(
        id=ev.id,
        security_id=ev.security_id,
        event_type=ev.event_type,
        event_date=ev.event_date,
        quantity=ev.quantity,
        price_per_unit=ev.price_per_unit,
        gross_amount=ev.gross_amount,
        fee_amount=ev.fee_amount,
        withholding_tax=ev.withholding_tax,
        cost_basis_delta=ev.cost_basis_delta,
        book_value_adjustment_delta=ev.book_value_adjustment_delta,
        realized_gain_loss=ev.realized_gain_loss,
        payment_account_number=ev.payment_account_number,
        counter_account_number=ev.counter_account_number,
        transaction_id=ev.transaction_pk,
        voucher_no=voucher_nos.get(ev.transaction_pk) if ev.transaction_pk is not None else None,
        reversal_transaction_id=ev.reversal_transaction_pk,
        reversal_voucher_no=(
            voucher_nos.get(ev.reversal_transaction_pk)
            if ev.reversal_transaction_pk is not None
            else None
        ),
        reversed=ev.reversal_transaction_pk is not None,
        note=ev.note,
        created_at=ev.created_at,
    )


async def _collect_voucher_nos(
    db: DbSession, company: Company, securities: Sequence[OwnedSecurity]
) -> dict[int, str]:
    tx_ids: set[int] = set()
    for sec in securities:
        for ev in sec.__dict__.get("transactions") or ():
            if ev.transaction_pk is not None:
                tx_ids.add(ev.transaction_pk)
            if ev.reversal_transaction_pk is not None:
                tx_ids.add(ev.reversal_transaction_pk)
    if not tx_ids:
        return {}
    return await _voucher_numbers(db, company, tx_ids)


def _security_response(
    row: OwnedSecurity, voucher_nos: dict[int, str] | None = None
) -> OwnedSecurityResponse:
    vmap = voucher_nos or {}
    txs = row.__dict__.get("transactions") or []
    avg_cost = (
        (row.acquisition_cost / row.quantity).quantize(_UNIT_QUANT, rounding=ROUND_HALF_UP)
        if row.quantity > Decimal("0")
        else None
    )
    return OwnedSecurityResponse(
        id=row.id,
        company_id=row.company_id,
        security_type=row.security_type,
        name=row.name,
        orgnr=row.orgnr,
        isin=row.isin,
        country_code=row.country_code,
        quantity=row.quantity,
        acquisition_cost=row.acquisition_cost,
        account_code=row.account_code,
        broker_account_number=row.broker_account_number,
        book_value_adjustment=row.book_value_adjustment,
        book_value=row.book_value,
        average_cost_per_unit=avg_cost,
        fritaksmetoden_eligible=row.fritaksmetoden_eligible,
        acquired_on=row.acquired_on,
        disposed_on=row.disposed_on,
        realized_gain_loss=row.realized_gain_loss,
        dividends_received=row.dividends_received,
        note=row.note,
        created_at=row.created_at,
        updated_at=row.updated_at,
        transactions=[_event_response(ev, vmap) for ev in txs],
    )


# --- Overview & broker-account transfers -------------------------------------------


@router.get("/companies/{company_id}/verdipapirer/oversikt", openapi_extra=KEY_READ)
async def securities_overview(
    context: CurrentCompany,
    db: DbSession,
    aar: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> SecuritiesOverviewResponse:
    """Consolidated securities & broker-account (1960) overview for one income year.

    Returns live GL balances for every bank, brokerage (1960, 1961, ...), and
    foreign cash account, GL-vs-register reconciliation per securities balance
    account (1350, 1810, 1360, etc.), year-specific AS fritaksmetoden permanent
    differences, and recent inter-account transfers in journal ``VERD``.

    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar or faktura_payments.today_in_norway().year
    ov = await service.get_securities_overview(db, company=context.company, year=year)
    return SecuritiesOverviewResponse(
        company_id=ov.company_id,
        year=ov.year,
        as_of=ov.as_of,
        broker_accounts=[
            BrokerAccountBalanceResponse(
                bank_account_id=item.bank_account_id,
                account_kind=item.account_kind,
                account=item.account,
                label=item.label,
                currency=item.currency,
                ledger_account_number=item.ledger_account_number,
                ledger_account_description=item.ledger_account_description,
                gl_balance=item.gl_balance,
            )
            for item in ov.broker_accounts
        ],
        gl_reconciliation=[
            SecurityGlReconciliationResponse(
                account_number=r.account_number,
                description=r.description,
                register_book_value=r.register_book_value,
                gl_balance=r.gl_balance,
                difference=r.difference,
                status=r.status,
            )
            for r in ov.gl_reconciliation
        ],
        year_fritaksmetoden=FritaksmetodenOverviewResponse(
            exempt_dividends=ov.year_fritaksmetoden.exempt_dividends,
            taxable_three_percent=ov.year_fritaksmetoden.taxable_three_percent,
            exempt_realized_gain=ov.year_fritaksmetoden.exempt_realized_gain,
            non_deductible_realized_loss=ov.year_fritaksmetoden.non_deductible_realized_loss,
            security_count=ov.year_fritaksmetoden.security_count,
        ),
        recent_transfers=[
            AccountTransferItemResponse(
                voucher_id=t.voucher_id,
                voucher_no=t.voucher_no,
                occurred_on=t.occurred_on,
                from_account=t.from_account,
                from_account_description=t.from_account_description,
                to_account=t.to_account,
                to_account_description=t.to_account_description,
                amount=t.amount,
                fee_amount=t.fee_amount,
                description=t.description,
                reversed=t.reversed,
                reversal_voucher_no=t.reversal_voucher_no,
                created_at=t.created_at,
            )
            for t in ov.recent_transfers
        ],
    )


@router.post(
    "/companies/{company_id}/verdipapirer/overforing",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("føre en overføring mellom bank- og meglerkonto"),
)
async def post_account_transfer(
    payload: AccountTransferPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AccountTransferPostedResponse:
    """Post an internal transfer between bank and broker/foreign accounts (e.g. 1920 <-> 1960).

    Posts an immutable voucher in journal ``VERD``: Debit ``to_account`` (plus
    optional ``fee_amount`` to ``7770 Bank- og kortgebyr``) and Credit
    ``from_account``. Both accounts must be active bank or broker accounts
    (``1920``, ``1900``, or marked ``is_bank_account`` such as ``1960``).

    Refusals: 404 ``account_not_found``; 409 ``inactive_account``,
    ``period_locked``, or ``closed_financial_year``; 422
    ``invalid_owned_security``. Needs ``ledger:write``; a key needs ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    tx = await service.record_account_transfer(
        db,
        company=context.company,
        data=service.AccountTransferInput(
            occurred_on=payload.occurred_on,
            from_account=payload.from_account,
            to_account=payload.to_account,
            amount=payload.amount,
            fee_amount=payload.fee_amount,
            description=payload.description,
        ),
        created_by_user_id=user.id,
    )
    return AccountTransferPostedResponse(
        company_id=context.company.id,
        journal=VERDIPAPIR_JOURNAL_ID,
        voucher_id=tx.id,
        voucher_no=tx.transaction_id,
        occurred_on=tx.transaction_date,
        from_account=payload.from_account.strip(),
        to_account=payload.to_account.strip(),
        amount=payload.amount.quantize(Decimal("0.01")),
        fee_amount=payload.fee_amount.quantize(Decimal("0.01")),
        description=tx.description,
    )


@router.post(
    "/companies/{company_id}/verdipapirer/overforinger/{voucher_id}/reverser",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("reversere en kontooverføring"),
)
async def reverse_account_transfer(
    voucher_id: int,
    payload: SecurityReversalPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AccountTransferPostedResponse:
    """Reverse a posted bank-to-broker transfer in journal ``VERD`` with a written reason.

    Posts a linked reversal voucher preserving the immutable audit trail.
    Requires a written ``explanation`` of at least 10 characters.

    Refusals: 404 ``voucher_not_found`` or ``security_transaction_not_found``;
    409 ``security_state``, ``period_locked``, or ``closed_financial_year``;
    422 ``invalid_owned_security``. Needs ``ledger:write``; a key needs ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    rev = await service.reverse_account_transfer(
        db,
        company=context.company,
        voucher_id=voucher_id,
        explanation=payload.explanation,
        reversed_by_user_id=user.id,
    )
    # In the reversal voucher, the original destination account is credited and
    # the original source account is debited (with any fee line credited).
    orig_from = next((ln for ln in rev.lines if ln.debit > _ZERO), None)
    orig_fee = next(
        (
            ln
            for ln in rev.lines
            if ln.credit > _ZERO and ln.account.account_number == BANK_FEE_ACCOUNT
        ),
        None,
    )
    orig_to = next(
        (
            ln
            for ln in rev.lines
            if ln.credit > _ZERO and ln.account.account_number != BANK_FEE_ACCOUNT
        ),
        None,
    )
    return AccountTransferPostedResponse(
        company_id=context.company.id,
        journal=VERDIPAPIR_JOURNAL_ID,
        voucher_id=rev.id,
        voucher_no=rev.transaction_id,
        occurred_on=rev.transaction_date,
        from_account=orig_from.account.account_number if orig_from is not None else "",
        to_account=orig_to.account.account_number if orig_to is not None else "",
        amount=orig_to.credit.quantize(Decimal("0.01")) if orig_to is not None else _ZERO,
        fee_amount=orig_fee.credit.quantize(Decimal("0.01")) if orig_fee is not None else _ZERO,
        description=rev.description,
    )


@router.post(
    "/companies/{company_id}/verdipapirer/hendelser/{event_id}/reverser",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("reversere en verdipapirhendelse"),
)
async def reverse_security_event(
    event_id: int,
    payload: SecurityReversalPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SecurityEventPostedResponse:
    """Reverse a posted buy, sell, dividend, or fair-value event with a written reason.

    Posts an immutable linked reversal voucher in ``VERD`` and safely restores
    the security's quantity, cost basis, book-value adjustment, dividends, or
    realized gain/loss. Refuses reversing a purchase if later unreversed sales
    rely on those shares.

    Refusals: 404 ``security_transaction_not_found``; 409 ``security_state``,
    ``period_locked``, or ``closed_financial_year``; 422
    ``invalid_owned_security``. Needs ``ledger:write``; a key needs ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    sec, ev, rev = await service.reverse_security_transaction(
        db,
        company=context.company,
        event_id=event_id,
        explanation=payload.explanation,
        reversed_by_user_id=user.id,
    )
    vmap = await _collect_voucher_nos(db, context.company, [sec])
    vmap[rev.id] = rev.transaction_id
    return SecurityEventPostedResponse(
        company_id=context.company.id,
        journal=VERDIPAPIR_JOURNAL_ID,
        voucher_id=rev.id,
        voucher_no=rev.transaction_id,
        event=_event_response(ev, vmap),
        security=_security_response(sec, vmap),
    )


# --- OwnedSecurity CRUD & ledger-posting endpoints ---------------------------------


@router.get("/companies/{company_id}/verdipapirer", openapi_extra=KEY_READ)
async def list_securities(context: CurrentCompany, db: DbSession) -> SecuritiesListResponse:
    """List the company's owned securities together with posted transaction history.

    Returns every registered holding, its historical cost basis (kostpris),
    accounting book value (kostpris + verdiendringer), average cost per unit,
    preferred broker cash account (e.g. 1960), posted VERD transactions, and
    aggregate totals.

    Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_securities(db, company=context.company)
    vmap = await _collect_voucher_nos(db, context.company, rows)
    return SecuritiesListResponse(
        company_id=context.company.id,
        securities=[_security_response(r, vmap) for r in rows],
        total_acquisition_cost=sum((r.acquisition_cost for r in rows), _ZERO),
        total_book_value=sum((r.book_value for r in rows), _ZERO),
        total_dividends_received=sum((r.dividends_received for r in rows), _ZERO),
        total_realized_gain_loss=sum((r.realized_gain_loss for r in rows), _ZERO),
    )


@router.post(
    "/companies/{company_id}/verdipapirer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("registrere et verdipapir"),
)
async def create_security(
    payload: SecurityCreatePayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> OwnedSecurityResponse:
    """Register an owned security (verdipapir) in the company's securities register.

    ``security_type`` is one of ``aksje_norsk``, ``aksje_utenlandsk``,
    ``aksjefond``, ``rentefond``, ``obligasjon``, or ``annet``.
    ``account_code`` is the NS 4102 balance-sheet account (``1350`` for
    long-term shares, ``1810`` for market-based current shares/funds, ``1360``
    or ``1830`` for bonds). ``broker_account_number`` optionally links a
    default brokerage or bank GL account (e.g. ``1960`` for Nordnet).

    Refusals: 422 ``invalid_owned_security``. Needs ``ledger:write``; a key
    needs ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await service.create_security(
        db,
        company=context.company,
        data=service.SecurityInput(
            security_type=payload.security_type,
            name=payload.name,
            orgnr=payload.orgnr,
            isin=payload.isin,
            country_code=payload.country_code,
            quantity=payload.quantity,
            acquisition_cost=payload.acquisition_cost,
            account_code=payload.account_code,
            broker_account_number=payload.broker_account_number,
            book_value_adjustment=payload.book_value_adjustment,
            fritaksmetoden_eligible=payload.fritaksmetoden_eligible,
            acquired_on=payload.acquired_on,
            disposed_on=payload.disposed_on,
            realized_gain_loss=payload.realized_gain_loss,
            dividends_received=payload.dividends_received,
            note=payload.note,
        ),
        created_by_user_id=user.id,
    )
    return _security_response(row)


@router.patch(
    "/companies/{company_id}/verdipapirer/{security_id}",
    openapi_extra=key_write("oppdatere et verdipapir"),
)
async def update_security(
    security_id: int,
    payload: SecurityPatchPayload,
    context: CurrentCompany,
    db: DbSession,
) -> OwnedSecurityResponse:
    """Update an existing security in the company's securities register.

    Only fields supplied in the request body are changed; omitted fields keep
    their current values.

    Refusals: 404 ``owned_security_not_found``; 422 ``invalid_owned_security``.
    Needs ``ledger:write``; a key needs ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    existing = await service.get_security(db, company=context.company, security_id=security_id)
    sent = payload.model_fields_set
    merged = service.SecurityInput(
        security_type=payload.security_type
        if "security_type" in sent and payload.security_type is not None
        else existing.security_type,
        name=payload.name if "name" in sent and payload.name is not None else existing.name,
        orgnr=payload.orgnr if "orgnr" in sent else existing.orgnr,
        isin=payload.isin if "isin" in sent else existing.isin,
        country_code=payload.country_code
        if "country_code" in sent and payload.country_code is not None
        else existing.country_code,
        quantity=payload.quantity
        if "quantity" in sent and payload.quantity is not None
        else existing.quantity,
        acquisition_cost=payload.acquisition_cost
        if "acquisition_cost" in sent and payload.acquisition_cost is not None
        else existing.acquisition_cost,
        account_code=payload.account_code
        if "account_code" in sent and payload.account_code is not None
        else existing.account_code,
        broker_account_number=payload.broker_account_number
        if "broker_account_number" in sent
        else existing.broker_account_number,
        book_value_adjustment=payload.book_value_adjustment
        if "book_value_adjustment" in sent and payload.book_value_adjustment is not None
        else existing.book_value_adjustment,
        fritaksmetoden_eligible=payload.fritaksmetoden_eligible
        if "fritaksmetoden_eligible" in sent and payload.fritaksmetoden_eligible is not None
        else existing.fritaksmetoden_eligible,
        acquired_on=payload.acquired_on if "acquired_on" in sent else existing.acquired_on,
        disposed_on=payload.disposed_on if "disposed_on" in sent else existing.disposed_on,
        realized_gain_loss=payload.realized_gain_loss
        if "realized_gain_loss" in sent and payload.realized_gain_loss is not None
        else existing.realized_gain_loss,
        dividends_received=payload.dividends_received
        if "dividends_received" in sent and payload.dividends_received is not None
        else existing.dividends_received,
        note=payload.note if "note" in sent else existing.note,
    )
    row = await service.update_security(
        db, company=context.company, security_id=security_id, data=merged
    )
    vmap = await _collect_voucher_nos(db, context.company, [row])
    return _security_response(row, vmap)


@router.delete(
    "/companies/{company_id}/verdipapirer/{security_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette et verdipapir"),
)
async def delete_security(security_id: int, context: CurrentCompany, db: DbSession) -> Response:
    """Delete a security from the company's register when it has no posted VERD vouchers.

    Refuses deletion with 409 ``security_state`` once accounting vouchers have
    been posted against the holding (bokføringsloven § 13); reverse posted
    events instead.

    Refusals: 404 ``owned_security_not_found``; 409 ``security_state``.
    Needs ``ledger:write``; a key needs ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_security(db, company=context.company, security_id=security_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/companies/{company_id}/verdipapirer/{security_id}/kjop",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre kjøp av verdipapir"),
)
async def post_security_purchase(
    security_id: int,
    payload: SecurityPurchasePayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SecurityEventPostedResponse:
    """Book a purchase of shares, fund units, or bonds directly into journal ``VERD``.

    Capitalizes brokerage commission (``fee_amount``, kurtasje) into acquisition
    cost (regnskapsloven § 5-4 / skatteloven § 10-32): Debit the security's
    balance-sheet account (e.g. ``1350`` or ``1810``) for ``gross_amount +
    fee_amount`` and Credit ``payment_account`` (defaults to the security's
    broker account such as ``1960`` or ``1920``). Updates quantity and cost
    basis atomically.

    Refusals: 404 ``owned_security_not_found`` or ``account_not_found``; 409
    ``inactive_account``, ``period_locked``, or ``closed_financial_year``; 422
    ``invalid_owned_security``. Needs ``ledger:write``; a key needs ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    sec, ev, tx = await service.record_security_purchase(
        db,
        company=context.company,
        security_id=security_id,
        data=service.SecurityPurchaseInput(
            event_date=payload.event_date,
            quantity=payload.quantity,
            gross_amount=payload.gross_amount,
            fee_amount=payload.fee_amount,
            payment_account=payload.payment_account,
            note=payload.note,
        ),
        created_by_user_id=user.id,
    )
    vmap = await _collect_voucher_nos(db, context.company, [sec])
    vmap[tx.id] = tx.transaction_id
    return SecurityEventPostedResponse(
        company_id=context.company.id,
        journal=VERDIPAPIR_JOURNAL_ID,
        voucher_id=tx.id,
        voucher_no=tx.transaction_id,
        event=_event_response(ev, vmap),
        security=_security_response(sec, vmap),
    )


@router.post(
    "/companies/{company_id}/verdipapirer/{security_id}/salg",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre salg av verdipapir"),
)
async def post_security_sale(
    security_id: int,
    payload: SecuritySalePayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SecurityEventPostedResponse:
    """Book a partial or full sale of an owned security with automatic FIFO or average cost.

    Computes the cost basis released (default ``fifo`` per skatteloven § 10-36,
    or ``snitt`` for weighted average), deducts ``fee_amount`` (kurtasje) from
    gross proceeds, debits ``payment_account`` (e.g. ``1960`` or ``1920``),
    credits the security's balance-sheet account (``1350``/``1810``), and posts
    realized gain (Cr ``8074``/``8079``) or loss (Dr ``8174``/``8179``).

    Refusals: 404 ``owned_security_not_found`` or ``account_not_found``; 409
    ``inactive_account``, ``period_locked``, or ``closed_financial_year``; 422
    ``invalid_owned_security``. Needs ``ledger:write``; a key needs ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    sec, ev, tx = await service.record_security_sale(
        db,
        company=context.company,
        security_id=security_id,
        data=service.SecuritySaleInput(
            event_date=payload.event_date,
            quantity=payload.quantity,
            gross_amount=payload.gross_amount,
            fee_amount=payload.fee_amount,
            payment_account=payload.payment_account,
            cost_method=payload.cost_method,
            note=payload.note,
        ),
        created_by_user_id=user.id,
    )
    vmap = await _collect_voucher_nos(db, context.company, [sec])
    vmap[tx.id] = tx.transaction_id
    return SecurityEventPostedResponse(
        company_id=context.company.id,
        journal=VERDIPAPIR_JOURNAL_ID,
        voucher_id=tx.id,
        voucher_no=tx.transaction_id,
        event=_event_response(ev, vmap),
        security=_security_response(sec, vmap),
    )


@router.post(
    "/companies/{company_id}/verdipapirer/{security_id}/utbytte",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre mottatt utbytte"),
)
async def post_security_dividend(
    security_id: int,
    payload: SecurityDividendPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SecurityEventPostedResponse:
    """Book a received dividend or bond interest distribution into journal ``VERD``.

    Debits ``payment_account`` (e.g. ``1960`` Nordnet or ``1920``) for
    ``gross_amount - withholding_tax``, optionally debits ``8179`` for foreign
    withholding tax (kildeskatt), and credits ``8090`` (or ``8050`` for bond
    funds/bonds) for ``gross_amount``. Automatically feeds into AS
    fritaksmetoden permanent differences for ``event_date.year``.

    Refusals: 404 ``owned_security_not_found`` or ``account_not_found``; 409
    ``inactive_account``, ``period_locked``, or ``closed_financial_year``; 422
    ``invalid_owned_security``. Needs ``ledger:write``; a key needs ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    sec, ev, tx = await service.record_security_dividend(
        db,
        company=context.company,
        security_id=security_id,
        data=service.SecurityDividendInput(
            event_date=payload.event_date,
            gross_amount=payload.gross_amount,
            withholding_tax=payload.withholding_tax,
            payment_account=payload.payment_account,
            income_account=payload.income_account,
            note=payload.note,
        ),
        created_by_user_id=user.id,
    )
    vmap = await _collect_voucher_nos(db, context.company, [sec])
    vmap[tx.id] = tx.transaction_id
    return SecurityEventPostedResponse(
        company_id=context.company.id,
        journal=VERDIPAPIR_JOURNAL_ID,
        voucher_id=tx.id,
        voucher_no=tx.transaction_id,
        event=_event_response(ev, vmap),
        security=_security_response(sec, vmap),
    )


@router.post(
    "/companies/{company_id}/verdipapirer/{security_id}/verdiendring",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre verdiendring på verdipapir"),
)
async def post_security_valuation(
    security_id: int,
    payload: SecurityValuationPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SecurityEventPostedResponse:
    """Book a year-end fair-value adjustment or write-down (nedskrivning / verdiendring).

    Posts the difference between ``new_book_value`` and the holding's current
    book value against ``8115`` (13xx write-down), ``8100`` (18xx fair-value
    decrease), or ``8080`` (fair-value increase / write-down reversal), while
    keeping tax acquisition cost (inngangsverdi) unchanged. Enforces the
    regnskapsloven § 5-3 historical cost ceiling on ``13xx`` fixed assets.

    Refusals: 404 ``owned_security_not_found`` or ``account_not_found``; 409
    ``inactive_account``, ``period_locked``, or ``closed_financial_year``; 422
    ``invalid_owned_security``. Needs ``ledger:write``; a key needs ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    sec, ev, tx = await service.record_security_valuation(
        db,
        company=context.company,
        security_id=security_id,
        data=service.SecurityValuationInput(
            event_date=payload.event_date,
            new_book_value=payload.new_book_value,
            note=payload.note,
        ),
        created_by_user_id=user.id,
    )
    vmap = await _collect_voucher_nos(db, context.company, [sec])
    vmap[tx.id] = tx.transaction_id
    return SecurityEventPostedResponse(
        company_id=context.company.id,
        journal=VERDIPAPIR_JOURNAL_ID,
        voucher_id=tx.id,
        voucher_no=tx.transaction_id,
        event=_event_response(ev, vmap),
        security=_security_response(sec, vmap),
    )
