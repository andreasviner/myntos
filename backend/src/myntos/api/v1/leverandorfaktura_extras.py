"""Supplier prepayments, credit-note offsets (2400), and year-end FX revaluation routes."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
)
from myntos.api.v1.leverandorfaktura_schemas import (
    ApplySupplierCreditNoteRequest,
    ApplySupplierPrepaymentRequest,
    CreateSupplierPrepaymentRequest,
    FxClosingRateResponse,
    FxRevaluationBookedResponse,
    FxRevaluationItemResponse,
    FxRevaluationPreviewResponse,
    FxRevaluationVoucherLineResponse,
    PostFxRevaluationRequest,
    ReverseCreditNoteOffsetRequest,
    ReverseFxRevaluationRequest,
    ReversePrepaymentRequest,
    SupplierCreditNoteApplicationListResponse,
    SupplierCreditNoteApplicationResponse,
    SupplierCreditNoteOffsetResponse,
    SupplierExchangeRateResponse,
    SupplierPrepaymentApplicationResponse,
    SupplierPrepaymentListResponse,
    SupplierPrepaymentResponse,
)
from myntos.db.session import release_db_before_io
from myntos.domain.faktura import service as faktura_service
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.leverandor import credit_note_offset as credit_note_offset_service
from myntos.domain.leverandor import prepayments as prepayments_service
from myntos.domain.leverandor import revaluation as revaluation_service
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.credit_note_offset import (
    CreditNoteApplicationView,
    CreditNoteOffsetResult,
)
from myntos.domain.leverandor.prepayments import PrepaymentView
from myntos.domain.leverandor.revaluation import (
    FxRevaluationBooked,
    FxRevaluationPreview,
)

router = APIRouter(tags=["leverandørfaktura"])


def _prepayment_response(view: PrepaymentView) -> SupplierPrepaymentResponse:
    return SupplierPrepaymentResponse(
        id=view.id,
        company_id=view.company_id,
        party_id=view.party_id,
        supplier_name=view.supplier_name,
        supplier_orgnr=view.supplier_orgnr,
        prepayment_account_code=view.prepayment_account_code,
        payment_account_code=view.payment_account_code,
        payment_date=view.payment_date,
        amount=view.amount,
        applied_amount=view.applied_amount,
        remaining_amount=view.remaining_amount,
        status=view.status,
        description=view.description,
        reference=view.reference,
        voucher_id=view.voucher_id,
        voucher_no=view.voucher_no,
        reversed_by_voucher_id=view.reversed_by_voucher_id,
        reversed_by_voucher_no=view.reversed_by_voucher_no,
        created_by_id=view.created_by_id,
        created_by_name=view.created_by_name,
        created_at=view.created_at,
        applications=[
            SupplierPrepaymentApplicationResponse(
                id=app.id,
                prepayment_id=app.prepayment_id,
                supplier_invoice_id=app.supplier_invoice_id,
                supplier_invoice_number=app.supplier_invoice_number,
                applied_amount=app.applied_amount,
                applied_date=app.applied_date,
                voucher_id=app.voucher_id,
                voucher_no=app.voucher_no,
                reversed_by_voucher_id=app.reversed_by_voucher_id,
                reversed_by_voucher_no=app.reversed_by_voucher_no,
                created_at=app.created_at,
            )
            for app in view.applications
        ],
    )


def _revaluation_preview_response(
    company_id: int, preview: FxRevaluationPreview
) -> FxRevaluationPreviewResponse:
    return FxRevaluationPreviewResponse(
        company_id=company_id,
        as_of_date=preview.as_of_date,
        closing_rates=[
            FxClosingRateResponse(
                currency=r.currency,
                closing_rate=r.closing_rate,
                quoted_on=r.quoted_on,
                source=r.source,
            )
            for r in preview.closing_rates
        ],
        items=[
            FxRevaluationItemResponse(
                kind=item.kind,
                account_number=item.account_number,
                document_id=item.document_id,
                document_number=item.document_number,
                document_date=item.document_date,
                party_id=item.party_id,
                party_name=item.party_name,
                is_credit_note=item.is_credit_note,
                currency=item.currency,
                open_foreign_amount=item.open_foreign_amount,
                carrying_rate=item.carrying_rate,
                carrying_nok=item.carrying_nok,
                closing_rate=item.closing_rate,
                closing_nok=item.closing_nok,
                unrealized_gain=item.unrealized_gain,
                unrealized_loss=item.unrealized_loss,
                fx_difference=item.fx_difference,
            )
            for item in preview.items
        ],
        total_unrealized_gain=preview.total_unrealized_gain,
        total_unrealized_loss=preview.total_unrealized_loss,
        net_fx_effect=preview.net_fx_effect,
        total_debit=preview.total_debit,
        total_credit=preview.total_credit,
        lines=[
            FxRevaluationVoucherLineResponse(
                account_number=ln.account_number,
                account_description=ln.account_description,
                party_id=ln.party_id,
                party_name=ln.party_name,
                description=ln.description,
                debit=ln.debit,
                credit=ln.credit,
            )
            for ln in preview.lines
        ],
        warnings=list(preview.warnings),
    )


def _revaluation_booked_response(
    company_id: int, booked: FxRevaluationBooked
) -> FxRevaluationBookedResponse:
    base = _revaluation_preview_response(company_id, booked.preview)
    return FxRevaluationBookedResponse(
        **base.model_dump(),
        voucher_id=booked.voucher_id,
        voucher_no=booked.voucher_no,
        journal_id=booked.journal_id,
        voucher_type=booked.voucher_type,
        description=booked.description,
    )


def _credit_note_application_response(
    view: CreditNoteApplicationView,
) -> SupplierCreditNoteApplicationResponse:
    return SupplierCreditNoteApplicationResponse(
        id=view.id,
        company_id=view.company_id,
        credit_note_id=view.credit_note_id,
        credit_note_number=view.credit_note_number,
        supplier_invoice_id=view.supplier_invoice_id,
        supplier_invoice_number=view.supplier_invoice_number,
        party_id=view.party_id,
        supplier_name=view.supplier_name,
        currency=view.currency,
        applied_amount=view.applied_amount,
        applied_date=view.applied_date,
        voucher_id=view.voucher_id,
        voucher_no=view.voucher_no,
        reversed_by_voucher_id=view.reversed_by_voucher_id,
        reversed_by_voucher_no=view.reversed_by_voucher_no,
        created_by_id=view.created_by_id,
        created_by_name=view.created_by_name,
        created_at=view.created_at,
    )


def _credit_note_offset_response(
    company_id: int, result: CreditNoteOffsetResult
) -> SupplierCreditNoteOffsetResponse:
    return SupplierCreditNoteOffsetResponse(
        company_id=company_id,
        application=_credit_note_application_response(result.application),
        credit_note_paid_amount=result.credit_note_settlement.paid_amount,
        credit_note_outstanding=result.credit_note_settlement.outstanding,
        credit_note_payment_state=result.credit_note_settlement.payment_state,
        invoice_paid_amount=result.invoice_settlement.paid_amount,
        invoice_outstanding=result.invoice_settlement.outstanding,
        invoice_payment_state=result.invoice_settlement.payment_state,
    )


@router.get(
    "/companies/{company_id}/leverandorfakturaer/{credit_note_id}/avregninger",
    openapi_extra=KEY_READ,
)
async def list_supplier_credit_note_applications(
    credit_note_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> SupplierCreditNoteApplicationListResponse:
    """List offset applications (avregninger on 2400) for a supplier credit note or invoice.

    Returns every posted offset application (both active and reversed) linked to
    ``credit_note_id``, together with derived ``applied_amount``,
    ``remaining_amount``, and ``payment_state``. Works for both a supplier credit
    note (listing invoices it has been offset against) and a regular supplier
    invoice (listing credit notes applied to reduce it).

    Refusals: 404 ``supplier_invoice_not_found`` if the document does not exist
    or belongs to another company. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    listed = await credit_note_offset_service.list_credit_note_applications(
        db, company=context.company, credit_note_id=credit_note_id
    )
    return SupplierCreditNoteApplicationListResponse(
        company_id=context.company.id,
        document_id=listed.document_id,
        is_credit_note=listed.is_credit_note,
        currency=listed.currency,
        gross_amount=listed.gross_amount,
        applied_amount=listed.applied_amount,
        remaining_amount=listed.remaining_amount,
        payment_state=listed.payment_state,
        items=[_credit_note_application_response(item) for item in listed.items],
    )


@router.post(
    "/companies/{company_id}/leverandorfakturaer/{credit_note_id}/avregn",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("avregne leverandørkreditnota mot leverandørfaktura"),
)
async def apply_supplier_credit_note(
    credit_note_id: int,
    payload: ApplySupplierCreditNoteRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SupplierCreditNoteOffsetResponse:
    """Offset part or all of an open supplier credit note against an unpaid supplier invoice.

    Posts an immutable zero-cash, VAT-free voucher in journal ``KJOP`` on
    ``applied_date`` (defaulting to today in Norway): ``Debit 2400`` settling
    ``supplier_invoice_id`` and ``Credit 2400`` settling ``credit_note_id`` (both
    carrying the supplier ``party_id`` and ``settles_supplier_invoice_pk``).
    Derived ``paid_amount``, ``outstanding``, ``payment_state``, open payables
    totals, overdue totals, and liquidity forecasts update automatically for
    both documents.

    Omit ``applied_amount`` to automatically offset the maximum eligible amount
    ``min(credit_note_remaining, invoice_outstanding)``. Both documents must
    belong to this company, share the exact same supplier and currency, and be
    open (not reversed or already settled). Enforces open financial years,
    monthly period locks, and wound-up company limits on ``applied_date``.

    Refusals: 404 ``supplier_invoice_not_found``, 422
    ``invalid_credit_note_offset`` / ``credit_note_offset_supplier_mismatch`` /
    ``credit_note_offset_exceeds_remaining`` / ``payment_exceeds_outstanding``,
    409 ``supplier_invoice_not_payable`` / ``period_locked`` /
    ``closed_financial_year`` / ``period_outside_books``. Needs ``ledger:write``
    and ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await credit_note_offset_service.apply_credit_note(
        db,
        company=context.company,
        credit_note_id=credit_note_id,
        supplier_invoice_id=payload.supplier_invoice_id,
        applied_amount=payload.applied_amount,
        applied_date=payload.applied_date,
        created_by_user_id=user.id,
    )
    return _credit_note_offset_response(context.company.id, result)


@router.post(
    "/companies/{company_id}/leverandorfakturaer/avregninger/{application_id}/reversering",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("reversere avregning av leverandørkreditnota"),
)
async def reverse_supplier_credit_note_application(
    application_id: int,
    payload: ReverseCreditNoteOffsetRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SupplierCreditNoteOffsetResponse:
    """Reverse one supplier credit-note offset application with a written reason.

    Posts a mirrored reversal voucher in journal ``KJOP`` on the original offset
    posting date via ``posting.build_reversal`` (keeping
    ``settles_supplier_invoice_pk`` on both 2400 lines so both the credit note
    and the supplier invoice reopen automatically), enforces period locks and
    open financial years, and stores ``reason`` (5 to 4000 characters) in
    ``VoucherExplanation``.

    Refusals: 404 ``supplier_credit_note_application_not_found``, 409
    ``credit_note_offset_already_reversed`` / ``period_locked`` /
    ``closed_financial_year`` / ``period_outside_books``, 422
    ``invalid_credit_note_offset``. Needs ``ledger:write`` and ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await credit_note_offset_service.reverse_credit_note_application(
        db,
        company=context.company,
        application_id=application_id,
        reason=payload.reason,
        created_by_user_id=user.id,
    )
    return _credit_note_offset_response(context.company.id, result)


@router.get("/companies/{company_id}/leverandorfaktura/forskudd", openapi_extra=KEY_READ)
async def list_supplier_prepayments(
    context: CurrentCompany,
    db: DbSession,
    status_filter: Annotated[
        Literal["apen", "delvis_avregnet", "avregnet", "reversert", "alle"],
        Query(alias="status"),
    ] = "alle",
    party_id: Annotated[int | None, Query()] = None,
) -> SupplierPrepaymentListResponse:
    """List supplier advance payments (forskuddsbetalinger) with derived balances and applications.

    Each prepayment carries its derived ``applied_amount``, ``remaining_amount``,
    ``status`` (``apen``, ``delvis_avregnet``, ``avregnet``, or ``reversert``),
    and full list of invoice ``applications``. Filter optionally by ``status``
    or ``party_id``. Amounts are decimal strings. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items, summary = await prepayments_service.list_prepayments(
        db,
        company=context.company,
        party_id=party_id,
        status_filter=status_filter,
    )
    return SupplierPrepaymentListResponse(
        company_id=context.company.id,
        open_total=summary.open_total,
        open_count=summary.open_count,
        items=[_prepayment_response(v) for v in items],
    )


@router.post(
    "/companies/{company_id}/leverandorfaktura/forskudd",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("føre forskuddsbetaling til leverandør"),
)
async def create_supplier_prepayment(
    payload: CreateSupplierPrepaymentRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SupplierPrepaymentResponse:
    """Record a VAT-free supplier advance payment (forskuddsbetaling til leverandør).

    Posts an immutable balanced voucher in journal ``KJOP`` on ``payment_date``:
    ``Debit 1480`` (Forskuddsbetaling til leverandører, default) or ``1570``
    carrying the supplier ``party_id``, ``Credit 1920`` (or another active bank
    account in the company's kontoplan). Enforces open financial year and
    monthly period locks on ``payment_date``.

    Refusals: 404 ``party_not_found``, 422 ``not_a_supplier``,
    ``invalid_supplier_prepayment``, 409 ``period_locked``,
    ``closed_financial_year``, ``inactive_account``. Needs ``ledger:write`` and
    ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await prepayments_service.record_prepayment(
        db,
        company=context.company,
        party_id=payload.party_id,
        payment_date=payload.payment_date,
        amount=payload.amount,
        prepayment_account_code=payload.prepayment_account_code,
        payment_account_code=payload.payment_account_code,
        description=payload.description,
        reference=payload.reference,
        created_by_user_id=user.id,
    )
    return _prepayment_response(view)


@router.post(
    "/companies/{company_id}/leverandorfaktura/forskudd/{prepayment_id}/avregn",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("avregne leverandørforskudd mot leverandørfaktura"),
)
async def apply_supplier_prepayment(
    prepayment_id: int,
    payload: ApplySupplierPrepaymentRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SupplierPrepaymentResponse:
    """Apply part or all of a supplier prepayment against an unpaid 2400 supplier invoice.

    Posts an immutable VAT-free voucher in journal ``KJOP`` on ``applied_date``:
    ``Debit 2400`` (carrying the supplier ``party_id`` and
    ``settles_supplier_invoice_pk`` so the invoice's derived ``paid_amount`` and
    ``outstanding`` update automatically) / ``Credit 1480`` (or ``1570``, with
    supplier ``party_id``).

    Validates that both records belong to this company and the same supplier,
    neither is reversed, ``amount`` does not exceed the prepayment's
    ``remaining_amount`` or the invoice's ``outstanding``, and the period is
    unlocked. Refusals: 404 ``supplier_prepayment_not_found`` /
    ``supplier_invoice_not_found``, 422 ``prepayment_supplier_mismatch`` /
    ``prepayment_exceeds_remaining`` / ``payment_exceeds_outstanding``, 409
    ``prepayment_already_reversed`` / ``supplier_invoice_not_payable`` /
    ``period_locked``. Needs ``ledger:write`` and ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view, _ = await prepayments_service.apply_prepayment(
        db,
        company=context.company,
        prepayment_id=prepayment_id,
        supplier_invoice_id=payload.supplier_invoice_id,
        amount=payload.amount,
        applied_date=payload.applied_date,
        created_by_user_id=user.id,
    )
    return _prepayment_response(view)


@router.post(
    "/companies/{company_id}/leverandorfaktura/forskudd/{prepayment_id}/avregninger/{application_id}/reverser",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("reversere avregning av leverandørforskudd"),
)
async def reverse_supplier_prepayment_application(
    prepayment_id: int,
    application_id: int,
    payload: ReversePrepaymentRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SupplierPrepaymentResponse:
    """Reverse one prepayment application via ``posting.build_reversal`` with a written reason.

    Posts a mirror voucher in journal ``KJOP`` on the application's original
    posting date (restoring both the prepayment's ``remaining_amount`` and the
    supplier invoice's ``outstanding`` balance), enforces period locks, and
    records ``reason`` in ``VoucherExplanation``.

    Refusals: 404 ``supplier_prepayment_not_found`` /
    ``supplier_prepayment_application_not_found``, 409
    ``prepayment_application_already_reversed`` / ``period_locked`` /
    ``closed_financial_year``, 422 ``invalid_supplier_prepayment``. Needs
    ``ledger:write`` and ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await prepayments_service.reverse_application(
        db,
        company=context.company,
        prepayment_id=prepayment_id,
        application_id=application_id,
        reason=payload.reason,
        created_by_user_id=user.id,
    )
    return _prepayment_response(view)


@router.post(
    "/companies/{company_id}/leverandorfaktura/forskudd/{prepayment_id}/reverser",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("reversere forskuddsbetaling til leverandør"),
)
async def reverse_supplier_prepayment(
    prepayment_id: int,
    payload: ReversePrepaymentRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SupplierPrepaymentResponse:
    """Reverse a supplier prepayment via ``posting.build_reversal`` with a written reason.

    Refuses with 409 ``prepayment_has_applications`` if any non-reversed invoice
    applications still stand against this prepayment (reverse the applications
    first). Enforces period locks and open financial years on the original
    voucher date and stores ``reason`` in ``VoucherExplanation``.

    Refusals: 404 ``supplier_prepayment_not_found``, 409
    ``prepayment_has_applications`` / ``prepayment_already_reversed`` /
    ``period_locked`` / ``closed_financial_year``, 422
    ``invalid_supplier_prepayment``. Needs ``ledger:write`` and ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await prepayments_service.reverse_prepayment(
        db,
        company=context.company,
        prepayment_id=prepayment_id,
        reason=payload.reason,
        created_by_user_id=user.id,
    )
    return _prepayment_response(view)


@router.get(
    "/companies/{company_id}/leverandorfaktura/valutakurs",
    summary="Hent valutakurs fra Norges Bank",
    openapi_extra=KEY_READ,
)
async def get_supplier_exchange_rate(
    context: CurrentCompany,
    db: DbSession,
    valuta: Annotated[str, Query(min_length=3, max_length=3)],
    dato: Annotated[date | None, Query()] = None,
) -> SupplierExchangeRateResponse:
    """Look up Norges Bank's published midkurs for foreign-currency supplier invoices.

    Returns NOK per 1 unit of ``valuta`` on or before ``dato`` (defaulting to
    today in Norway), automatically looking back up to 10 days over weekends
    and Norwegian public holidays and dividing out Norges Bank's ``UNIT_MULT``
    (e.g. JPY and ISK quoted per 100 units).

    Refusals: 422 ``unsupported_currency`` for unknown currency codes, and 502
    ``exchange_rate_unavailable`` when Norges Bank cannot be reached or has no
    published rate around ``dato``. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    await release_db_before_io(db)
    rate = await faktura_service.lookup_exchange_rate(
        valuta, on=dato or leverandor_service.today_in_norway()
    )
    return SupplierExchangeRateResponse(
        currency_code=rate.currency_code,
        quoted_on=rate.quoted_on,
        exchange_rate=rate.kroner_per_unit,
    )


@router.get(
    "/companies/{company_id}/leverandorfaktura/valutavurdering",
    summary="Forhåndsvis årsavslutning: valutavurdering",
    openapi_extra=KEY_READ,
)
async def preview_fx_revaluation_endpoint(
    context: CurrentCompany,
    db: DbSession,
    as_of_date: Annotated[date | None, Query()] = None,
) -> FxRevaluationPreviewResponse:
    """Preview year-end unrealized FX revaluation (regnskapsloven § 5-9) without posting.

    Scans all open foreign-currency customer invoices (``1500 Kundefordringer``)
    and open foreign-currency supplier invoices/credit notes (``2400 Leverandørgjeld``)
    as of ``as_of_date`` (defaulting to ``YYYY-12-31`` of the current year),
    fetches Norges Bank's closing midkurs per currency, compares carrying NOK
    against closing-date NOK per open item, and separates gross unrealized FX
    gain (``8060 Valutagevinst``, Cr) from gross unrealized FX loss
    (``8160 Valutatap``, Dr), VAT-free.

    Read-only: writes nothing to the database. Also surfaces period-lock,
    closed-year, and duplicate-revaluation warnings. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    closing_date = as_of_date or date(leverandor_service.today_in_norway().year, 12, 31)
    preview = await revaluation_service.preview_fx_revaluation(
        db,
        company=context.company,
        as_of_date=closing_date,
    )
    return _revaluation_preview_response(context.company.id, preview)


@router.post(
    "/companies/{company_id}/leverandorfaktura/valutavurdering",
    status_code=status.HTTP_201_CREATED,
    summary="Bokfør årsavslutning: valutavurdering",
    openapi_extra=key_post("bokføre valutavurdering"),
)
async def post_fx_revaluation_endpoint(
    payload: PostFxRevaluationRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FxRevaluationBookedResponse:
    """Post a single balanced VAT-free year-end FX revaluation voucher (regnskapsloven § 5-9).

    Revalues all open foreign-currency customer receivables (``1500``) and
    supplier payables/credit notes (``2400``) as of ``as_of_date`` using
    caller-supplied ``rates`` (optional ``{ISO_CODE: nok_per_unit}`` dict) and
    Norges Bank's published closing midkurs for any remaining currencies.

    Posts one immutable VAT-free voucher in journal ``BILAG`` with
    ``voucher_type="valutavurdering"``: each open item with a non-zero NOK
    difference adjusts ``1500`` or ``2400`` (with its counterparty ``party_id``
    and without altering invoice payment status), with gross unrealized gains
    credited to ``8060 Valutagevinst`` and gross unrealized losses debited to
    ``8160 Valutatap``. Enforces financial-year and monthly period locks, and
    can be undone via standard voucher reversal
    (``POST /api/v1/companies/{company_id}/cashflow/{voucher_id}/reversal``).

    Refusals: 422 ``invalid_supplier_invoice`` when there are no unrealized FX
    differences to book, 422 ``unsupported_currency`` / ``invalid_exchange_rate``,
    502 ``exchange_rate_unavailable``, 409 ``period_locked`` /
    ``closed_financial_year``, 403 ``permission_denied``. Needs ``ledger:write``
    and ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    booked = await revaluation_service.post_fx_revaluation(
        db,
        company=context.company,
        as_of_date=payload.as_of_date,
        rates=payload.rates,
        description=payload.description,
        created_by_user_id=user.id,
        agent_key_id=context.agent_key.id if context.agent_key is not None else None,
    )
    return _revaluation_booked_response(context.company.id, booked)


@router.post(
    "/companies/{company_id}/leverandorfaktura/valutavurdering/{transaction_pk}/reverser",
    status_code=status.HTTP_201_CREATED,
    summary="Reverser årsavslutning: valutavurdering (nytt år eller rett samme dato)",
    openapi_extra=key_post("reversere valutavurdering"),
)
async def reverse_fx_revaluation_endpoint(
    transaction_pk: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    mode: Annotated[Literal["nytt_aar", "rett"], Query()] = "nytt_aar",
    reversal_date: Annotated[date | None, Query()] = None,
    payload: ReverseFxRevaluationRequest | None = None,
) -> dict[str, object]:
    """Reverse a posted year-end FX revaluation voucher in ``nytt_aar`` or ``rett`` mode.

    Supports two explicit modes (passed as query parameter ``?mode=…`` or JSON
    body ``{"mode": "…"}``):

    - ``nytt_aar`` (default): posts the reversal on 1 January of the following
      year (``date(original.gl_posting_date.year + 1, 1, 1)``), unwinding a
      valid year-end revaluation at the start of the new financial year without
      reopening the closed prior year.
    - ``rett``: posts the reversal on ``original.gl_posting_date`` (e.g. 31
      December), cancelling an erroneous revaluation in the same financial year
      so a corrected revaluation can be posted on the same date.

    An explicit ``reversal_date`` (query or body) overrides the default date
    (must be on or after ``original.gl_posting_date``). Refusals: 404
    ``voucher_not_found``, 409 ``already_reversed`` / ``closed_financial_year``
    / ``period_locked``, 422 ``invalid_supplier_invoice``. Needs
    ``ledger:write`` and ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    effective_mode: Literal["nytt_aar", "rett"] = (
        payload.mode if payload is not None and payload.mode is not None else mode
    )
    effective_date = (
        payload.reversal_date
        if payload is not None and payload.reversal_date is not None
        else reversal_date
    )
    effective_desc = payload.description if payload is not None else None
    reversal = await revaluation_service.reverse_fx_revaluation(
        db,
        company=context.company,
        voucher_id=transaction_pk,
        mode=effective_mode,
        reversal_date=effective_date,
        description=effective_desc,
        created_by_user_id=user.id,
        agent_key_id=context.agent_key.id if context.agent_key is not None else None,
    )
    return {
        "company_id": context.company.id,
        "voucher_id": reversal.id,
        "voucher_no": reversal.transaction_id,
        "reverses_voucher_id": reversal.reverses_transaction_pk,
        "mode": effective_mode,
        "reversal_date": reversal.gl_posting_date.isoformat(),
    }
