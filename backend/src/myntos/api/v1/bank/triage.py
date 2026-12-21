"""Internal bank transfer and built-in smart fee/interest batch booking routes."""

from __future__ import annotations

from fastapi import APIRouter, status

from myntos.api.deps import CurrentCompany, CurrentUser, DbSession, key_post
from myntos.api.v1.bank.helpers import _line_response
from myntos.api.v1.bank.schemas import (
    BatchInternalTransfersRequest,
    BatchInternalTransfersResponse,
    BookSmartLinesRequest,
    BookSmartLinesResponse,
    ReconcileInternalTransferRequest,
    ReconcileInternalTransferResponse,
)
from myntos.domain.bank import smart_suggestions as bank_smart
from myntos.domain.bank import transfers as bank_transfers
from myntos.domain.identity.access import Permission, require_permission

router = APIRouter(tags=["bank"])


@router.post(
    "/companies/{company_id}/bank/overforinger",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("avstemme en intern overføring mellom egne bankkontoer"),
)
async def reconcile_internal_transfer(
    payload: ReconcileInternalTransferRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> ReconcileInternalTransferResponse:
    """Reconcile one internal bank transfer between two of the company's own bank accounts.

    Pairs an outgoing bank line (``from_line_id``, direction ``ut``) on one
    registered bank account with the matching incoming bank line
    (``to_line_id``, direction ``inn``) of the exact same amount and currency on
    a second registered bank account in the same company.

    - When the two bank accounts map to **different** GL accounts (for example
      ``1920`` Driftskonto and ``1921`` Sparekonto), posts **one balanced
      ``kontooverforing`` voucher** (``Dr to_gl / Cr from_gl``, VAT code ``0``)
      and links both lines to it.
    - When both bank accounts share the **same** GL account (for example both
      mapped to ``1920``), reconciles both lines directly as an internal
      transfer pair with ``voucher_id: null`` and zero net GL effect.

    Refusals: 404 ``bank_line_not_found`` or ``bank_account_not_found``;
    409 ``bank_line_already_matched``, ``period_locked``,
    ``closed_financial_year``, or ``inactive_account``; 422
    ``bank_match_mismatch`` if directions, accounts, currency, or amounts do
    not match. Needs ``ledger:write`` and the ``post`` agent scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await bank_transfers.reconcile_internal_transfer(
        db,
        company=context.company,
        from_line_pk=payload.from_line_id,
        to_line_pk=payload.to_line_id,
        description=payload.description,
        user_id=user.id,
    )
    transfer_pairs = await bank_transfers.load_transfer_pairs_for_lines(
        db, company=context.company, lines=[result.from_line, result.to_line]
    )
    return ReconcileInternalTransferResponse(
        company_id=context.company.id,
        from_line=_line_response(
            result.from_line, transfer_pair=transfer_pairs.get(result.from_line.id)
        ),
        to_line=_line_response(result.to_line, transfer_pair=transfer_pairs.get(result.to_line.id)),
        voucher_id=result.transaction.id if result.transaction is not None else None,
        voucher_no=(result.transaction.transaction_id if result.transaction is not None else None),
        same_ledger_account=result.same_ledger_account,
    )


@router.post(
    "/companies/{company_id}/bank/overforinger/masse",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("avstemme interne overføringer mellom egne bankkontoer"),
)
async def reconcile_internal_transfers_batch(
    payload: BatchInternalTransfersRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> BatchInternalTransfersResponse:
    """Atomically reconcile an explicitly confirmed batch of internal transfer pairs.

    Accepts ``pairs: [{from_line_id, to_line_id, description?}]`` (1 to 100
    pairs with disjoint bank line IDs). Each pair obeys the same GL posting
    rules as ``POST .../bank/overforinger``: different GL accounts post one
    balanced ``kontooverforing`` voucher; identical GL accounts pair cleanly
    with zero net GL effect. If any pair fails validation, the whole batch
    rolls back. Needs ``ledger:write`` and the ``post`` agent scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    results = await bank_transfers.reconcile_internal_transfers_batch(
        db,
        company=context.company,
        pairs=[(p.from_line_id, p.to_line_id, p.description) for p in payload.pairs],
        user_id=user.id,
    )
    all_lines = [line for res in results for line in (res.from_line, res.to_line)]
    transfer_pairs = await bank_transfers.load_transfer_pairs_for_lines(
        db, company=context.company, lines=all_lines
    )
    items = [
        ReconcileInternalTransferResponse(
            company_id=context.company.id,
            from_line=_line_response(
                res.from_line, transfer_pair=transfer_pairs.get(res.from_line.id)
            ),
            to_line=_line_response(res.to_line, transfer_pair=transfer_pairs.get(res.to_line.id)),
            voucher_id=res.transaction.id if res.transaction is not None else None,
            voucher_no=res.transaction.transaction_id if res.transaction is not None else None,
            same_ledger_account=res.same_ledger_account,
        )
        for res in results
    ]
    vouchers_created = sum(1 for res in results if res.transaction is not None)
    return BatchInternalTransfersResponse(
        company_id=context.company.id,
        reconciled_pairs=len(results),
        vouchers_created=vouchers_created,
        results=items,
    )


@router.post(
    "/companies/{company_id}/bank/smartforslag/bokfor",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("bokføre bankgebyrer og renter fra banklinjer"),
)
async def book_smart_lines(
    payload: BookSmartLinesRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> BookSmartLinesResponse:
    """Atomically book confirmed built-in bank fee and bank interest suggestions.

    Accepts ``line_ids`` (1 to 100 unmatched bank lines that carry a built-in
    ``smart_suggestion`` such as bank/card fees on ``7770`` or bank interest on
    ``8050``/``8150``, VAT code ``0``). When ``group_same_day`` is true
    (default), lines sharing the same bank account, booking date, category, and
    direction are booked into **one** combined voucher linked to every line via
    ``bank_voucher_split_line`` (``match_kind="splittet_bilag"``); singletons
    link 1:1 as ``opprettet``.

    Refusals: 404 ``bank_line_not_found``; 409 ``bank_line_already_matched``,
    ``period_locked``, or ``closed_financial_year``; 422
    ``bank_match_mismatch`` if any selected line is not recognized as a routine
    bank fee or interest line. Irreversible; undo via voucher reversal. Needs
    ``ledger:write`` and the ``post`` agent scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await bank_smart.book_smart_lines(
        db,
        company=context.company,
        line_pks=payload.line_ids,
        group_same_day=payload.group_same_day,
        created_by_user_id=user.id,
    )
    split_vouchers = await bank_transfers.load_split_vouchers_for_lines(
        db, company=context.company, lines=result.lines
    )
    return BookSmartLinesResponse(
        company_id=context.company.id,
        vouchers_created=result.vouchers_created,
        lines_reconciled=result.lines_reconciled,
        lines=[
            _line_response(line, split_voucher=split_vouchers.get(line.id)) for line in result.lines
        ],
    )
