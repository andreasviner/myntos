"""Guided AS liquidation checklist, protocol PDF, and standalone SAF-T year-end routes."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Response

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_write,
)
from myntos.api.files import file_response
from myntos.api.v1.skatt_ekstra.schemas import (
    LiquidationStatusResponse,
    LiquidationStepResponse,
    StandaloneStepResponse,
    StandaloneYearEndResponse,
    UpsertLiquidationRequest,
)
from myntos.core.clock import as_utc
from myntos.core.clock import oslo_today as _today
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.skatt_ekstra import avvikling

router = APIRouter(tags=["utvidet"])


def _liquidation_response(
    company_id: int, view: avvikling.LiquidationStatusView
) -> LiquidationStatusResponse:
    return LiquidationStatusResponse(
        company_id=company_id,
        exists=view.exists,
        dissolution_decision_date=view.dissolution_decision_date,
        brreg_notice_filed_date=view.brreg_notice_filed_date,
        creditor_deadline_date=view.creditor_deadline_date,
        days_until_creditor_deadline=view.days_until_creditor_deadline,
        creditor_notice_expired=view.creditor_notice_expired,
        board_resolution_done=view.board_resolution_done,
        gm_resolution_done=view.gm_resolution_done,
        final_mva_done=view.final_mva_done,
        closing_done=view.closing_done,
        forhaandsfastsetting_done=view.forhaandsfastsetting_done,
        rf1086_likvidasjon_done=view.rf1086_likvidasjon_done,
        archive_exported_done=view.archive_exported_done,
        brreg_deletion_filed_date=view.brreg_deletion_filed_date,
        notes=view.notes,
        updated_at=as_utc(view.updated_at) if view.updated_at is not None else None,
        books_wound_up_on=view.books_wound_up_on,
        auto_final_mva_done=view.auto_final_mva_done,
        auto_closing_done=view.auto_closing_done,
        auto_forhaandsfastsetting_done=view.auto_forhaandsfastsetting_done,
        auto_rf1086_likvidasjon_done=view.auto_rf1086_likvidasjon_done,
        completed_steps=view.completed_steps,
        total_steps=view.total_steps,
        ready_for_deletion=view.ready_for_deletion,
        steps=[
            LiquidationStepResponse(
                key=s.key,
                order=s.order,
                title=s.title,
                legal_ref=s.legal_ref,
                done=s.done,
                auto_detected=s.auto_detected,
                detail=s.detail,
                action_url=s.action_url,
            )
            for s in view.steps
        ],
    )


@router.get(
    "/companies/{company_id}/utvidet/avvikling",
    summary="Get AS liquidation checklist and creditor notice countdown",
    openapi_extra=KEY_READ,
)
async def get_liquidation_case(
    context: CurrentCompany,
    db: DbSession,
) -> LiquidationStatusResponse:
    """Fetch the guided AS liquidation checklist (aksjeloven kapittel 16).

    Combines the saved liquidation checklist with live Myntos bookkeeping facts
    (wound-up date, closed year, filed forhåndsfastsetting, confirmed RF-1086,
    MVA filing) and calculates the mandatory 6-week (42-day) creditor notice
    deadline countdown under aksjeloven § 16-4.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    view = await avvikling.get_liquidation_status(db, company=context.company, today=_today())
    return _liquidation_response(context.company.id, view)


@router.put(
    "/companies/{company_id}/utvidet/avvikling",
    summary="Create or update AS liquidation checklist",
    openapi_extra=key_write("oppdatere avviklingssak og sjekkliste for AS"),
)
async def put_liquidation_case(
    payload: UpsertLiquidationRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> LiquidationStatusResponse:
    """Create or update the company's guided AS liquidation case and checklist.

    Automatically computes ``creditor_deadline_date`` as
    ``brreg_notice_filed_date + 42 days`` (aksjeloven § 16-4 six-week creditor
    notice). Refuses a Foretaksregisteret notice dated before the dissolution
    decision or a final deletion filing dated before the creditor deadline.

    Refusals: 422 ``invalid_liquidation_data``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await avvikling.upsert_liquidation_case(
        db,
        company=context.company,
        dissolution_decision_date=payload.dissolution_decision_date,
        brreg_notice_filed_date=payload.brreg_notice_filed_date,
        board_resolution_done=payload.board_resolution_done,
        gm_resolution_done=payload.gm_resolution_done,
        final_mva_done=payload.final_mva_done,
        closing_done=payload.closing_done,
        forhaandsfastsetting_done=payload.forhaandsfastsetting_done,
        rf1086_likvidasjon_done=payload.rf1086_likvidasjon_done,
        archive_exported_done=payload.archive_exported_done,
        brreg_deletion_filed_date=payload.brreg_deletion_filed_date,
        notes=payload.notes,
        updated_by_user_id=user.id,
        today=_today(),
    )
    return _liquidation_response(context.company.id, view)


@router.get(
    "/companies/{company_id}/utvidet/avvikling/protokoll.pdf",
    summary="Download AS liquidation board or general meeting protocol PDF",
    openapi_extra=KEY_READ,
)
async def download_liquidation_protocol_pdf(
    context: CurrentCompany,
    db: DbSession,
    kind: Annotated[Literal["styre", "generalforsamling"], Query()] = "generalforsamling",
    sted: Annotated[str | None, Query(max_length=120)] = None,
    moteleder: Annotated[str | None, Query(max_length=120)] = None,
    medundertegner: Annotated[str | None, Query(max_length=120)] = None,
) -> Response:
    """Download a printable A4 PDF template for AS dissolution minutes.

    Pass ``kind=styre`` for **Styrevedtak om oppløsning** (aksjeloven § 6-29 /
    § 16-1) or ``kind=generalforsamling`` for **Generalforsamlingsprotokoll om
    oppløsning** (aksjeloven § 16-1 / § 5-16). Pre-fills company name, orgnr,
    dissolution date, creditor deadline, and registered shareholder names.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    filename, pdf_bytes = await avvikling.generate_liquidation_protocol_pdf(
        db,
        company=context.company,
        kind=kind,
        meeting_place=sted,
        chair_name=moteleder,
        cosigner_name=medundertegner,
    )
    return file_response(
        pdf_bytes,
        media_type="application/pdf",
        filename=filename,
        fallback="avviklingsprotokoll.pdf",
        extra_headers={"Cache-Control": "private, no-store"},
    )


@router.get(
    "/companies/{company_id}/utvidet/selvstendig-arsoppgjor/{year}",
    summary="Check standalone SAF-T year-end readiness",
    openapi_extra=KEY_READ,
)
async def get_standalone_yearend_status(
    year: Annotated[int, Path(ge=2000, le=2100)],
    context: CurrentCompany,
    db: DbSession,
) -> StandaloneYearEndResponse:
    """Evaluate standalone SAF-T year-end readiness for ``year``.

    Checks live state across SAF-T import, opening balance & balanced trial
    balance, year-end closing, skattemelding, årsregnskap (RR-0002, AS only),
    and RF-1086 (AS only), returning progress percentage and the next action.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    result = await avvikling.standalone_yearend_status(db, company=context.company, year=year)
    return StandaloneYearEndResponse(
        company_id=context.company.id,
        year=result.year,
        organisation_form=result.organisation_form,
        voucher_count=result.voucher_count,
        imported_voucher_count=result.imported_voucher_count,
        total_debit=result.total_debit,
        total_credit=result.total_credit,
        trial_balance_balanced=result.trial_balance_balanced,
        completed_steps=result.completed_steps,
        applicable_steps=result.applicable_steps,
        completion_percent=result.completion_percent,
        all_done=result.all_done,
        next_recommended_action=result.next_recommended_action,
        next_recommended_url=result.next_recommended_url,
        steps=[
            StandaloneStepResponse(
                key=s.key,
                order=s.order,
                title=s.title,
                status=s.status,
                detail=s.detail,
                action_url=s.action_url,
            )
            for s in result.steps
        ],
    )
