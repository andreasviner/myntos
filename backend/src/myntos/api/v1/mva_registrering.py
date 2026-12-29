"""MVA registration goal, 50 000 kr threshold tracking, etterfakturering, and § 8-6 endpoints.

Every step of becoming VAT-registered in Norway is exposed as a documented
public API route under ``/api/v1/companies/{company_id}/mva/registrering/*``:

- ``GET .../mva/registrering``: rolling 12-month taxable turnover against the
  50 000 kr (or 140 000 kr charitable) threshold, crossing date/invoice, draft
  projection, etterfakturering candidates, tilbakegående avgiftsoppgjør (§ 8-6)
  candidates & posted claims, and a 4-step checklist.
- ``PATCH .../mva/registrering/maal``: hide/show the homescreen goal card or
  switch between the standard 50 000 kr and charitable 140 000 kr threshold.
- ``PUT .../mva/registrering/ekstern-omsetning``: record or clear self-attested
  prior-system taxable turnover for mid-year movers (threshold tracking only).
- ``POST .../mva/registrering/aktiver``: activate VAT registration on the
  company with its effective start date and termin length.
- ``POST .../mva/registrering/etterfakturer/forhandsvis``: read-only preview of
  crediting a 0 % invoice and issuing its VAT replacement with automatic
  payment transfer.
- ``POST .../mva/registrering/etterfakturer``: atomically execute
  etterfakturering av mva (credit note + replacement VAT invoice + payment
  reallocation).
- ``POST .../mva/registrering/tilbakegaaende``: post a consolidated § 8-6
  tilbakegående avgiftsoppgjør voucher in journal ``MVAJ``.
- ``POST .../mva/registrering/tilbakegaaende/{retroactive_id}/reversering``:
  reverse a posted tilbakegående avgiftsoppgjør voucher.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
    key_write,
)
from myntos.api.v1.faktura.helpers import _peppol_setup_required, _violation_response
from myntos.api.v1.faktura.schemas import ViolationResponse
from myntos.api.v1.mva_helpers import _snapshot_unit
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.mva import etterfakturering as etter_domain
from myntos.domain.mva import registration as reg_domain
from myntos.domain.mva import registration_diagnostics as reg_diag
from myntos.domain.mva import tilbakegaaende as retro_domain
from myntos.domain.mva.errors import InvalidPeriodError

router = APIRouter(tags=["mva"])


# --- Response & Request Schemas ---------------------------------------------------


class EtterfakturaCandidateResponse(BaseModel):
    document_id: int
    document_number: str
    issue_date: date
    delivery_date: date | None
    buyer_name: str
    currency_code: str
    net_amount: Decimal
    already_paid: Decimal
    estimated_vat_25: Decimal
    is_crossing_invoice: bool


class CompletedEtterfakturaResponse(BaseModel):
    original_document_id: int
    original_document_number: str | None
    replacement_document_id: int
    replacement_document_number: str
    issue_date: date
    buyer_name: str
    currency_code: str
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal


class RetroactiveCandidateResponse(BaseModel):
    source_transaction_id: int
    voucher_no: str
    occurred_on: date
    account_number: str
    account_description: str
    description: str
    gross_amount: Decimal
    suggested_tax_code: str
    suggested_vat_amount: Decimal


class RetroactiveClaimItemResponse(BaseModel):
    id: int
    source_transaction_id: int | None
    account_number: str
    tax_code: str
    vat_amount: Decimal
    original_gross_amount: Decimal | None
    description: str


class RetroactiveClaimVoucherResponse(BaseModel):
    company_id: int
    id: int
    voucher_no: str
    occurred_on: date
    description: str
    total_vat: Decimal
    item_count: int
    is_reversal: bool
    reversed_by_id: int | None
    items: list[RetroactiveClaimItemResponse]


class ChecklistStepResponse(BaseModel):
    key: str
    title: str
    detail: str
    done: bool
    action_needed: bool


class ExcludedIncomeBreakdownResponse(BaseModel):
    reason_code: str
    account_number: str
    account_name: str
    tax_code: str | None
    journal_code: str
    entry_count: int
    amount: Decimal
    voucher_ids: list[int]
    voucher_numbers: list[str]
    reclassify_hint: str


class MvaRegistrationOverviewResponse(BaseModel):
    company_id: int
    as_of: date
    window_start: date
    window_end: date
    status: str
    show_on_home: bool
    vat_registered: bool
    vat_registered_from: date | None
    suggested_registered_from: date | None
    threshold_amount: Decimal
    charitable_threshold: bool
    goal_hidden: bool
    rolling_12m_turnover: Decimal
    booked_taxable_turnover_12m: Decimal
    total_taxable_turnover_12m: Decimal
    excluded_income_12m: Decimal
    excluded_income_breakdown: list[ExcludedIncomeBreakdownResponse]
    external_prior_turnover_amount: Decimal | None
    external_prior_turnover_as_of: date | None
    external_prior_turnover_note: str | None
    external_prior_turnover_applied: Decimal
    includes_external_prior_turnover: bool
    external_prior_turnover_expired: bool
    external_prior_turnover_disclaimer: str | None
    remaining_amount: Decimal
    progress_percent: int
    crossed_on: date | None
    crossing_voucher_id: int | None
    crossing_invoice_id: int | None
    crossing_invoice_number: str | None
    draft_invoices_count: int
    draft_invoices_total: Decimal
    projected_with_drafts: Decimal
    draft_would_cross: bool
    etterfakturering_candidates: list[EtterfakturaCandidateResponse]
    completed_etterfakturaer: list[CompletedEtterfakturaResponse]
    retroactive_window_start: date
    retroactive_window_end: date
    retroactive_candidates: list[RetroactiveCandidateResponse]
    estimated_recoverable_vat: Decimal
    retroactive_claims: list[RetroactiveClaimVoucherResponse]
    total_claimed_vat: Decimal
    suggested_melding_merknad: str | None
    checklist: list[ChecklistStepResponse]
    skatteetaten_url: str


class UpdateGoalSettingsRequest(BaseModel):
    goal_hidden: bool | None = None
    charitable_threshold: bool | None = None


class UpdateExternalPriorTurnoverRequest(BaseModel):
    amount: Decimal | None = None
    as_of: date | None = None
    note: str | None = Field(default=None, max_length=255)


class ActivateVatRegistrationRequest(BaseModel):
    vat_registered_from: date
    vat_period_type: str | None = Field(default=None, max_length=32)
    vat_category: str | None = Field(default=None, max_length=32)


class EtterfakturaRequest(BaseModel):
    document_id: int
    tax_code: str = Field(default="3", min_length=1, max_length=8)
    line_tax_codes: dict[int, Annotated[str, Field(max_length=8)]] | None = Field(
        default=None, max_length=500
    )
    issue_date: date | None = None
    due_date: date | None = None
    note: str | None = Field(default=None, max_length=2000)


class EtterfakturaLinePreviewResponse(BaseModel):
    line_no: int
    description: str
    tax_code: str
    tax_rate: Decimal
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal


class EtterfakturaPreviewResponse(BaseModel):
    company_id: int
    original_document_id: int
    original_document_number: str
    original_issue_date: date
    buyer_name: str
    currency_code: str
    original_gross_amount: Decimal
    already_paid_amount: Decimal
    already_paid_nok: Decimal
    payments_to_transfer_count: int
    next_credit_note_number: str
    next_invoice_number: str
    issue_date: date
    due_date: date
    new_net_total: Decimal
    new_vat_total: Decimal
    new_gross_total: Decimal
    remaining_to_pay: Decimal
    note_preview: str
    lines: list[EtterfakturaLinePreviewResponse]
    warnings: list[ViolationResponse]
    blocking: list[ViolationResponse]
    can_proceed: bool


class EtterfakturaExecuteResponse(BaseModel):
    company_id: int
    original_document_id: int
    original_document_number: str
    credit_note_id: int
    credit_note_number: str
    replacement_document_id: int
    replacement_document_number: str
    transferred_payment_amount: Decimal
    transferred_payment_nok: Decimal
    payment_transfer_voucher_id: int | None


class RetroactiveItemPayload(BaseModel):
    account_number: str = Field(min_length=1, max_length=32)
    tax_code: str = Field(default="1", min_length=1, max_length=8)
    vat_amount: Decimal
    description: str = Field(default="", max_length=255)
    source_transaction_id: int | None = None
    original_gross_amount: Decimal | None = None


class CreateRetroactiveClaimRequest(BaseModel):
    occurred_on: date
    description: str = Field(default="", max_length=255)
    items: list[RetroactiveItemPayload] = Field(min_length=1, max_length=100)


# --- Serializers ------------------------------------------------------------------


def _retro_voucher_response(
    company_id: int, view: retro_domain.RetroactiveClaimVoucherView
) -> RetroactiveClaimVoucherResponse:
    return RetroactiveClaimVoucherResponse(
        company_id=company_id,
        id=view.id,
        voucher_no=view.voucher_no,
        occurred_on=view.occurred_on,
        description=view.description,
        total_vat=view.total_vat,
        item_count=view.item_count,
        is_reversal=view.is_reversal,
        reversed_by_id=view.reversed_by_id,
        items=[
            RetroactiveClaimItemResponse(
                id=item.id,
                source_transaction_id=item.source_transaction_id,
                account_number=item.account_number,
                tax_code=item.tax_code,
                vat_amount=item.vat_amount,
                original_gross_amount=item.original_gross_amount,
                description=item.description,
            )
            for item in view.items
        ],
    )


def _overview_response(
    company_id: int, overview: reg_domain.VatRegistrationOverview
) -> MvaRegistrationOverviewResponse:
    snap = overview.snapshot
    retro = overview.retroactive
    return MvaRegistrationOverviewResponse(
        company_id=company_id,
        as_of=snap.as_of,
        window_start=snap.window_start,
        window_end=snap.window_end,
        status=snap.status.value,
        show_on_home=overview.show_on_home,
        vat_registered=snap.vat_registered,
        vat_registered_from=snap.vat_registered_from,
        suggested_registered_from=overview.suggested_registered_from,
        threshold_amount=snap.threshold_amount,
        charitable_threshold=snap.charitable_threshold,
        goal_hidden=snap.goal_hidden,
        rolling_12m_turnover=snap.rolling_12m_turnover,
        booked_taxable_turnover_12m=snap.booked_taxable_turnover_12m,
        total_taxable_turnover_12m=snap.total_taxable_turnover_12m,
        excluded_income_12m=snap.excluded_income_12m,
        excluded_income_breakdown=[
            ExcludedIncomeBreakdownResponse(
                reason_code=b.reason_code.value,
                account_number=b.account_number,
                account_name=b.account_name,
                tax_code=b.tax_code,
                journal_code=b.journal_code,
                entry_count=b.entry_count,
                amount=b.amount,
                voucher_ids=list(b.voucher_ids),
                voucher_numbers=list(b.voucher_numbers),
                reclassify_hint=b.reclassify_hint,
            )
            for b in snap.excluded_income_breakdown
        ],
        external_prior_turnover_amount=snap.external_prior_turnover_amount,
        external_prior_turnover_as_of=snap.external_prior_turnover_as_of,
        external_prior_turnover_note=snap.external_prior_turnover_note,
        external_prior_turnover_applied=snap.external_prior_turnover_applied,
        includes_external_prior_turnover=snap.includes_external_prior_turnover,
        external_prior_turnover_expired=snap.external_prior_turnover_expired,
        external_prior_turnover_disclaimer=snap.external_prior_turnover_disclaimer,
        remaining_amount=snap.remaining_amount,
        progress_percent=snap.progress_percent,
        crossed_on=snap.crossed_on,
        crossing_voucher_id=snap.crossing_voucher_id,
        crossing_invoice_id=snap.crossing_invoice_id,
        crossing_invoice_number=snap.crossing_invoice_number,
        draft_invoices_count=snap.draft_invoices_count,
        draft_invoices_total=snap.draft_invoices_total,
        projected_with_drafts=snap.projected_with_drafts,
        draft_would_cross=snap.draft_would_cross,
        etterfakturering_candidates=[
            EtterfakturaCandidateResponse(
                document_id=c.document_id,
                document_number=c.document_number,
                issue_date=c.issue_date,
                delivery_date=c.delivery_date,
                buyer_name=c.buyer_name,
                currency_code=c.currency_code,
                net_amount=c.net_amount,
                already_paid=c.already_paid,
                estimated_vat_25=c.estimated_vat_25,
                is_crossing_invoice=c.is_crossing_invoice,
            )
            for c in overview.etterfakturering_candidates
        ],
        completed_etterfakturaer=[
            CompletedEtterfakturaResponse(
                original_document_id=c.original_document_id,
                original_document_number=c.original_document_number,
                replacement_document_id=c.replacement_document_id,
                replacement_document_number=c.replacement_document_number,
                issue_date=c.issue_date,
                buyer_name=c.buyer_name,
                currency_code=c.currency_code,
                net_amount=c.net_amount,
                vat_amount=c.vat_amount,
                gross_amount=c.gross_amount,
            )
            for c in overview.completed_etterfakturaer
        ],
        retroactive_window_start=retro.window_start,
        retroactive_window_end=retro.window_end,
        retroactive_candidates=[
            RetroactiveCandidateResponse(
                source_transaction_id=c.source_transaction_id,
                voucher_no=c.voucher_no,
                occurred_on=c.occurred_on,
                account_number=c.account_number,
                account_description=c.account_description,
                description=c.description,
                gross_amount=c.gross_amount,
                suggested_tax_code=c.suggested_tax_code,
                suggested_vat_amount=c.suggested_vat_amount,
            )
            for c in retro.candidates
        ],
        estimated_recoverable_vat=retro.estimated_recoverable_vat,
        retroactive_claims=[_retro_voucher_response(company_id, claim) for claim in retro.claims],
        total_claimed_vat=retro.total_claimed_vat,
        suggested_melding_merknad=retro.suggested_melding_merknad,
        checklist=[
            ChecklistStepResponse(
                key=step.key,
                title=step.title,
                detail=step.detail,
                done=step.done,
                action_needed=step.action_needed,
            )
            for step in overview.checklist
        ],
        skatteetaten_url=overview.skatteetaten_url,
    )


# --- Routes -----------------------------------------------------------------------


@router.get("/companies/{company_id}/mva/registrering", openapi_extra=KEY_READ)
async def get_mva_registration_overview(
    context: CurrentCompany,
    db: DbSession,
    dato: Annotated[date | None, Query()] = None,
) -> MvaRegistrationOverviewResponse:
    """Read the company's MVA registration goal progress and full 50 000 kr workflow state.

    Computes rolling 12-month taxable turnover (mval § 2-1, standard 50 000 kr
    or charitable 140 000 kr) directly from posted sales vouchers (accounts
    3000-3199 excluding code 6) plus any active self-attested prior-system
    turnover (kept separate as ``booked_taxable_turnover_12m`` vs
    ``total_taxable_turnover_12m``), returns ``excluded_income_breakdown``
    explaining why non-qualifying revenue (imported ``3200``-``3999``, SAF-T
    code ``6``, or exempt accounts) was excluded, identifies the exact crossing
    date and invoice, projects open draft invoices, lists issued 0 % invoices
    ready for ``etterfakturering av mva``, scans eligible pre-registration
    purchases from the last 3 years for ``tilbakegående avgiftsoppgjør``
    (mval § 8-6), and returns a 4-step guided checklist.

    Optional query parameter ``dato`` (``YYYY-MM-DD``) evaluates the rolling
    12-month window as of that date (defaults to today in Oslo time).
    ``show_on_home`` is ``true`` only while the company has an orgnr, is not
    yet VAT-registered, and has not set ``goal_hidden``. Amounts are returned
    as decimal strings. Needs ``ledger:read``; a key needs ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    if dato is not None and not 2000 <= dato.year <= 2100:
        raise InvalidPeriodError(f"året {dato.year} er utenfor gyldig område (2000-2100)")
    unit = await _snapshot_unit(db, context.company)
    overview = await reg_domain.get_registration_overview(
        db, company=context.company, as_of=dato, register_unit=unit
    )
    return _overview_response(context.company.id, overview)


@router.patch(
    "/companies/{company_id}/mva/registrering/maal",
    openapi_extra=key_write("endre innstillinger for mva-målet"),
)
async def update_mva_goal_settings(
    payload: UpdateGoalSettingsRequest,
    context: CurrentCompany,
    db: DbSession,
) -> MvaRegistrationOverviewResponse:
    """Update per-company MVA registration goal settings (hide/show card or 140 000 kr threshold).

    Set ``goal_hidden: true`` to hide the «Mål: Bli mva-registrert» card on the
    overview for permanently VAT-exempt entities (such as holding companies or
    medical clinics), or ``goal_hidden: false`` to display it again. Set
    ``charitable_threshold: true`` to apply the 140 000 kr threshold for
    charitable and non-profit organisations under mval § 2-1 (1) second
    sentence instead of 50 000 kr.

    Refusals: 422 ``invalid_adjustment`` for private individuals without an
    organisasjonsnummer. Needs ``organization:manage``; a key needs ``write``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    await reg_domain.update_goal_settings(
        db,
        company=context.company,
        goal_hidden=payload.goal_hidden,
        charitable_threshold=payload.charitable_threshold,
    )
    unit = await _snapshot_unit(db, context.company)
    overview = await reg_domain.get_registration_overview(
        db, company=context.company, register_unit=unit
    )
    return _overview_response(context.company.id, overview)


@router.put(
    "/companies/{company_id}/mva/registrering/ekstern-omsetning",
    openapi_extra=key_write("registrere ekstern omsetning før oppstart for mva-grense"),
)
async def update_mva_external_prior_turnover(
    payload: UpdateExternalPriorTurnoverRequest,
    context: CurrentCompany,
    db: DbSession,
) -> MvaRegistrationOverviewResponse:
    """Record or clear self-attested prior-system taxable turnover for VAT threshold tracking.

    For businesses migrating mid-year with only opening balances (no individual
    prior sales vouchers in Myntos), records ``amount`` (decimal string ``>= 0``;
    ``"0.00"`` or ``null`` clears the attestation), ``as_of`` (required when
    ``amount > 0``, not in the future), and optional ``note`` (max 255 chars).
    Included in ``total_taxable_turnover_12m`` only while ``as_of`` falls
    within the rolling 12-month window and used solely for 50 000 kr /
    140 000 kr threshold tracking (never MVA-melding or Skattemelding).

    Refusals: 422 ``invalid_adjustment`` for negative amounts, >2 decimals,
    missing or future ``as_of``, or private individuals without an orgnr.
    Needs ``ledger:write``; a key needs ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await reg_diag.update_external_prior_turnover(
        db,
        company=context.company,
        amount=payload.amount,
        as_of=payload.as_of,
        note=payload.note,
    )
    unit = await _snapshot_unit(db, context.company)
    overview = await reg_domain.get_registration_overview(
        db, company=context.company, register_unit=unit
    )
    return _overview_response(context.company.id, overview)


@router.post(
    "/companies/{company_id}/mva/registrering/aktiver",
    openapi_extra=key_write("aktivere mva-registrering for selskapet"),
)
async def activate_mva_registration(
    payload: ActivateVatRegistrationRequest,
    context: CurrentCompany,
    db: DbSession,
) -> MvaRegistrationOverviewResponse:
    """Activate MVA registration for the company once approved by Skatteetaten.

    Sets ``vat_registered = true`` and ``vat_registered_from`` (the effective
    date from Skatteetaten's vedtak or the crossing invoice), clears any prior
    deregistration end date, and switches the company away from quarterly
    ``omvendtAvgiftsplikt`` to ordinary ``alminnelig`` (or ``primaernaering``)
    VAT reporting. Posted vouchers are never modified.

    Refusals: 422 ``invalid_adjustment`` for invalid dates, unsupported period
    types, or private individuals without an orgnr. Needs
    ``organization:manage``; a key needs ``write``.
    """
    require_permission(context.membership.role, Permission.ORGANIZATION_MANAGE)
    await reg_domain.activate_vat_registration(
        db,
        company=context.company,
        vat_registered_from=payload.vat_registered_from,
        vat_period_type=payload.vat_period_type,
        vat_category=payload.vat_category,
    )
    unit = await _snapshot_unit(db, context.company)
    overview = await reg_domain.get_registration_overview(
        db, company=context.company, register_unit=unit
    )
    return _overview_response(context.company.id, overview)


@router.post(
    "/companies/{company_id}/mva/registrering/etterfakturer/forhandsvis",
    openapi_extra=KEY_PREVIEW,
)
async def preview_etterfakturering(
    payload: EtterfakturaRequest,
    context: CurrentCompany,
    db: DbSession,
) -> EtterfakturaPreviewResponse:
    """Read-only preview of etterfakturering av mva on an issued 0 % invoice.

    Shows the credit note and replacement VAT invoice numbers, recalculated VAT
    totals per line, any already-paid customer amount that will be reallocated
    automatically on account 1500 (so only the unpaid VAT remains open), and
    all compliance findings before anything is posted. Lines originally booked
    to exempt account 3200-3299 automatically default to code ``6`` (0 % exempt);
    pass ``line_tax_codes`` (accepting ``3``, ``31``, ``33``, ``5``,
    ``52``, ``6``) to override individual lines on mixed invoices.

    Call this before ``POST …/mva/registrering/etterfakturer`` and show the
    amounts and warnings to the user. Needs ``ledger:read``; a key needs
    ``write`` (``KEY_PREVIEW``).
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    setup_required = await _peppol_setup_required(db, context.company)
    preview = await etter_domain.preview_etterfaktura(
        db,
        company=context.company,
        document_pk=payload.document_id,
        tax_code=payload.tax_code,
        line_tax_codes=payload.line_tax_codes,
        issue_date=payload.issue_date,
        due_date=payload.due_date,
        note=payload.note,
        peppol_setup_required=setup_required,
    )
    return EtterfakturaPreviewResponse(
        company_id=context.company.id,
        original_document_id=preview.original_document_id,
        original_document_number=preview.original_document_number,
        original_issue_date=preview.original_issue_date,
        buyer_name=preview.buyer_name,
        currency_code=preview.currency_code,
        original_gross_amount=preview.original_gross_amount,
        already_paid_amount=preview.already_paid_amount,
        already_paid_nok=preview.already_paid_nok,
        payments_to_transfer_count=preview.payments_to_transfer_count,
        next_credit_note_number=preview.next_credit_note_number,
        next_invoice_number=preview.next_invoice_number,
        issue_date=preview.issue_date,
        due_date=preview.due_date,
        new_net_total=preview.new_net_total,
        new_vat_total=preview.new_vat_total,
        new_gross_total=preview.new_gross_total,
        remaining_to_pay=preview.remaining_to_pay,
        note_preview=preview.note_preview,
        lines=[
            EtterfakturaLinePreviewResponse(
                line_no=ln.line_no,
                description=ln.description,
                tax_code=ln.tax_code,
                tax_rate=ln.tax_rate,
                net_amount=ln.net_amount,
                vat_amount=ln.vat_amount,
                gross_amount=ln.gross_amount,
            )
            for ln in preview.lines
        ],
        warnings=[_violation_response(v) for v in preview.warnings],
        blocking=[_violation_response(v) for v in preview.blocking],
        can_proceed=preview.can_proceed,
    )


@router.post(
    "/companies/{company_id}/mva/registrering/etterfakturer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("etterfakturere mva på en utstedt faktura"),
)
async def execute_etterfakturering(
    payload: EtterfakturaRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
) -> EtterfakturaExecuteResponse:
    """Atomically execute etterfakturering av mva on an issued 0 % invoice.

    Irreversible posting. Issues a full credit note for the original 0 %
    invoice, issues a replacement VAT invoice (with the seller's ``MVA`` suffix,
    chosen VAT code(s), frozen EHF XML, and archived PDF), and transfers any
    standing customer payment onto the replacement invoice on account 1500 so
    only the unpaid VAT difference remains open.

    Always preview with ``POST …/etterfakturer/forhandsvis`` and get user
    confirmation first. A key needs the ``post`` scope (or waits on
    ``/godkjenning/``). Refusals: 404 ``invoice_not_found``; 409
    ``not_vat_registered``; 422 ``invalid_adjustment`` or
    ``invoice_not_compliant``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    setup_required = await _peppol_setup_required(db, context.company)
    result = await etter_domain.execute_etterfaktura(
        db,
        storage,
        company=context.company,
        document_pk=payload.document_id,
        tax_code=payload.tax_code,
        line_tax_codes=payload.line_tax_codes,
        issue_date=payload.issue_date,
        due_date=payload.due_date,
        note=payload.note,
        user_id=user.id,
        peppol_setup_required=setup_required,
    )
    assert result.original.document_number is not None  # noqa: S101
    assert result.credit_note.document_number is not None  # noqa: S101
    assert result.replacement.document_number is not None  # noqa: S101
    return EtterfakturaExecuteResponse(
        company_id=context.company.id,
        original_document_id=result.original.id,
        original_document_number=result.original.document_number,
        credit_note_id=result.credit_note.id,
        credit_note_number=result.credit_note.document_number,
        replacement_document_id=result.replacement.id,
        replacement_document_number=result.replacement.document_number,
        transferred_payment_amount=result.transferred_payment_amount,
        transferred_payment_nok=result.transferred_payment_nok,
        payment_transfer_voucher_id=(
            None if result.payment_transfer_voucher is None else result.payment_transfer_voucher.id
        ),
    )


@router.post(
    "/companies/{company_id}/mva/registrering/tilbakegaaende",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("føre tilbakegående avgiftsoppgjør (mval § 8-6)"),
)
async def create_retroactive_claim(
    payload: CreateRetroactiveClaimRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> RetroactiveClaimVoucherResponse:
    """Post a tilbakegående avgiftsoppgjør (mval § 8-6) input VAT deduction voucher.

    Irreversible posting (reversing via ``POST …/tilbakegaaende/{retroactive_id}/reversering``
    undoes it cleanly). Debits ``2710 Inngående merverdiavgift`` and credits
    each purchase's original expense or asset account with the claimed VAT
    amount under input VAT code ``1`` (25 %), ``11`` (15 %), ``13`` (12 %), or
    ``12`` (11.11 %) so the deduction lands in the MVA-melding for
    ``occurred_on``'s termin and reconciles 2710 to 0.00 kr.

    Pass monetary amounts as decimal strings. Each item may reference a
    pre-registration purchase voucher via ``source_transaction_id`` (guarded
    against double-claiming and dates outside the 3-year § 8-6 window) or omit
    it for manual pre-Myntos entries.

    Refusals: 409 ``not_vat_registered``; 422 ``invalid_adjustment``; 404
    ``voucher_not_found``; 409 ``closed_financial_year`` or
    ``inactive_account``. Needs ``ledger:write``; a key needs ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await retro_domain.record_retroactive_claim(
        db,
        company=context.company,
        occurred_on=payload.occurred_on,
        items=[
            retro_domain.RetroactiveItemInput(
                account_number=item.account_number,
                tax_code=item.tax_code,
                vat_amount=item.vat_amount,
                description=item.description,
                source_transaction_id=item.source_transaction_id,
                original_gross_amount=item.original_gross_amount,
            )
            for item in payload.items
        ],
        description=payload.description,
        created_by_user_id=user.id,
    )
    return _retro_voucher_response(context.company.id, view)


@router.post(
    "/companies/{company_id}/mva/registrering/tilbakegaaende/{retroactive_id}/reversering",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("reversere et tilbakegående avgiftsoppgjør"),
)
async def reverse_retroactive_claim(
    retroactive_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> RetroactiveClaimVoucherResponse:
    """Reverse a posted tilbakegående avgiftsoppgjør (§ 8-6) voucher.

    Posts an immutable mirror voucher dated on the original claim's date so the
    MVA-melding and account 2710 net back to zero, and unlocks the claimed
    pre-registration source vouchers so they can be included in a corrected
    claim.

    Refusals: 404 ``adjustment_not_found``; 409 ``already_reversed``; 409
    ``closed_financial_year``. Needs ``ledger:write``; a key needs ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await retro_domain.reverse_retroactive_claim(
        db,
        company=context.company,
        voucher_pk=retroactive_id,
        created_by_user_id=user.id,
    )
    return _retro_voucher_response(context.company.id, view)
