"""Proportional VAT, MVA compensation, EU OSS/VOEC, and fixed asset scope routes."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response, status

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
    key_write,
)
from myntos.api.files import file_response
from myntos.api.v1.skatt_ekstra.schemas import (
    AssetScopeSummaryResponse,
    AssetScopeTagRequest,
    AssetScopeTagResponse,
    CompensationCodeLineResponse,
    MvaCompensationResponse,
    OssVoecCountryRowResponse,
    OssVoecResponse,
    PreviewLineResponse,
    ProportionalVatBookResponse,
    ProportionalVatPreviewResponse,
    ProportionalVatRequest,
    ScopeSaldoBucketResponse,
)
from myntos.core.clock import oslo_today as _today
from myntos.core.formatting import filename_orgnr
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.skatt_ekstra import mva_ekstra

router = APIRouter(tags=["utvidet"])


def _prop_preview_response(
    company_id: int, preview: mva_ekstra.ProportionalVatPreview
) -> ProportionalVatPreviewResponse:
    return ProportionalVatPreviewResponse(
        company_id=company_id,
        occurred_on=preview.occurred_on,
        gross_amount=preview.gross_amount,
        vat_rate_percent=preview.vat_rate_percent,
        deductible_percent=preview.deductible_percent,
        input_tax_code=preview.input_tax_code,
        deductible_net=preview.deductible_net,
        deductible_vat=preview.deductible_vat,
        non_deductible_gross=preview.non_deductible_gross,
        total_vat_in_gross=preview.total_vat_in_gross,
        non_deductible_vat=preview.non_deductible_vat,
        cost_account_number=preview.cost_account_number,
        contra_account_number=preview.contra_account_number,
        description=preview.description,
        lines=[
            PreviewLineResponse(
                account_number=ln.account_number,
                account_name=ln.account_name,
                description=ln.description,
                debit=ln.debit,
                credit=ln.credit,
                tax_code=ln.tax_code,
                tax_amount=ln.tax_amount,
            )
            for ln in preview.lines
        ],
    )


@router.post(
    "/companies/{company_id}/utvidet/mva/forholdsmessig/forhandsvis",
    summary="Preview proportional input VAT voucher",
    openapi_extra=KEY_PREVIEW,
)
async def preview_proportional_input_vat(
    payload: ProportionalVatRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ProportionalVatPreviewResponse:
    """Preview a proportional input VAT split (forholdsmessig fradrag, mval § 8-2).

    Calculates exact ``Decimal`` lines splitting ``gross_amount`` into a
    deductible share (net cost + input VAT on code ``1``/``11``/``13`` and
    account ``2710``) and a non-deductible gross cost share (code ``0``) that
    sum back to ``gross_amount`` to the exact øre. Stores nothing.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    preview = await mva_ekstra.preview_proportional_vat(
        db,
        company=context.company,
        occurred_on=payload.occurred_on,
        gross_amount=payload.gross_amount,
        vat_rate_percent=payload.vat_rate_percent,
        deductible_percent=payload.deductible_percent,
        cost_account_number=payload.cost_account_number,
        contra_account_number=payload.contra_account_number,
        description=payload.description,
    )
    return _prop_preview_response(context.company.id, preview)


@router.post(
    "/companies/{company_id}/utvidet/mva/forholdsmessig/bokfor",
    status_code=status.HTTP_201_CREATED,
    summary="Book proportional input VAT voucher",
    openapi_extra=key_post("bokføre kjøp med forholdsmessig mva-fradrag"),
)
async def book_proportional_input_vat(
    payload: ProportionalVatRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ProportionalVatBookResponse:
    """Post a balanced ``BILAG`` voucher with proportional input VAT deduction (mval § 8-2).

    Used by businesses with mixed VAT-liable and VAT-exempt turnover (delt
    virksomhet). Splits a shared gross purchase into deductible net+VAT (SAF-T
    code ``1`` for 25 %, ``11`` for 15 %, ``13`` for 12 %) and non-deductible
    gross cost (code ``0``) in a single immutable voucher. Enforces period locks,
    open financial year, and VAT registration status on ``occurred_on``.

    Refusals: 409 ``period_locked`` / ``closed_financial_year`` /
    ``not_vat_registered``; 422 ``invalid_proportional_vat``. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    preview, tx = await mva_ekstra.book_proportional_vat(
        db,
        company=context.company,
        occurred_on=payload.occurred_on,
        gross_amount=payload.gross_amount,
        vat_rate_percent=payload.vat_rate_percent,
        deductible_percent=payload.deductible_percent,
        cost_account_number=payload.cost_account_number,
        contra_account_number=payload.contra_account_number,
        description=payload.description,
        party_pk=payload.party_id,
        created_by_user_id=user.id,
    )
    base = _prop_preview_response(context.company.id, preview)
    return ProportionalVatBookResponse(
        **base.model_dump(),
        voucher_id=tx.id,
        voucher_no=tx.transaction_id,
    )


@router.get(
    "/companies/{company_id}/utvidet/mva/kompensasjon",
    summary="Compute MVA compensation summary and XML",
    openapi_extra=KEY_READ,
    response_model=MvaCompensationResponse,
)
async def get_mva_kompensasjon(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    period: Annotated[int | None, Query(ge=1, le=6)] = None,
    output_format: Annotated[Literal["json", "xml"], Query(alias="format")] = "json",
) -> MvaCompensationResponse | Response:
    """Compute eligible input VAT compensation (merverdiavgiftskompensasjon) and XML.

    Aggregates posted input VAT lines (codes 1, 11, 13, 14, 15, 81, 83, 86, 88, 91) for
    the requested calendar ``year`` and optional two-month ``period`` (1-6),
    checks the statutory 20 000 NOK annual minimum threshold, and builds a
    Skatteetaten-aligned ``kompensasjon`` XML document. Pass ``format=xml`` to
    download the raw XML file.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    chosen_year = year if year is not None else _today().year
    summary = await mva_ekstra.compute_mva_kompensasjon(
        db, company=context.company, year=chosen_year, period=period
    )
    if output_format == "xml":
        suffix = f"-t{period}" if period is not None else ""
        filename = f"mva-kompensasjon-{summary.orgnr}-{chosen_year}{suffix}.xml"
        return file_response(
            summary.xml.encode("utf-8"),
            media_type="application/xml; charset=utf-8",
            filename=filename,
            fallback="mva-kompensasjon.xml",
            extra_headers={"Cache-Control": "private, no-store"},
        )
    return MvaCompensationResponse(
        company_id=context.company.id,
        year=summary.year,
        period=summary.period,
        from_date=summary.from_date,
        to_date=summary.to_date,
        orgnr=summary.orgnr,
        lines=[
            CompensationCodeLineResponse(
                mva_kode=ln.mva_kode,
                basis_nok=ln.basis_nok,
                vat_amount_nok=ln.vat_amount_nok,
                rounded_vat_kr=ln.rounded_vat_kr,
                line_count=ln.line_count,
            )
            for ln in summary.lines
        ],
        total_basis_nok=summary.total_basis_nok,
        total_eligible_vat_nok=summary.total_eligible_vat_nok,
        kompensasjonsbelop_kr=summary.kompensasjonsbelop_kr,
        minimum_threshold_nok=summary.minimum_threshold_nok,
        over_minimum_threshold=summary.over_minimum_threshold,
        xml=summary.xml,
    )


@router.get(
    "/companies/{company_id}/utvidet/mva/oss-voec",
    summary="Aggregate EU OSS and VOEC foreign B2C sales",
    openapi_extra=KEY_READ,
    response_model=OssVoecResponse,
)
async def get_mva_oss_voec(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    quarter: Annotated[int | None, Query(ge=1, le=4)] = None,
    output_format: Annotated[Literal["json", "csv"], Query(alias="format")] = "json",
) -> OssVoecResponse | Response:
    """Aggregate issued B2C sales invoices and credit notes for EU OSS and VOEC reporting.

    Groups consumer sales (``buyer_is_business = false``) by buyer ISO-3166
    country code and VAT rate, separating Norway (``VOEC``), EU-27 member states
    (``EU_OSS``), and other non-EU destinations (``EXPORT_OTHER``). Foreign
    currencies are converted to NOK using the locked invoice exchange rate. Pass
    ``format=csv`` for a semicolon-delimited UTF-8 CSV download.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    chosen_year = year if year is not None else _today().year
    summary = await mva_ekstra.compute_oss_voec_summary(
        db, company=context.company, year=chosen_year, quarter=quarter
    )
    if output_format == "csv":
        suffix = f"-Q{quarter}" if quarter is not None else ""
        filename = (
            f"oss-voec-{filename_orgnr(context.company.orgnr, company_id=context.company.id)}"
            f"-{chosen_year}{suffix}.csv"
        )
        return file_response(
            summary.csv_content.encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            filename=filename,
            fallback="oss-voec.csv",
            extra_headers={"Cache-Control": "private, no-store"},
        )
    return OssVoecResponse(
        company_id=context.company.id,
        year=summary.year,
        quarter=summary.quarter,
        from_date=summary.from_date,
        to_date=summary.to_date,
        rows=[
            OssVoecCountryRowResponse(
                country_code=r.country_code,
                scheme=r.scheme,
                vat_rate_percent=r.vat_rate_percent,
                net_nok=r.net_nok,
                vat_nok=r.vat_nok,
                gross_nok=r.gross_nok,
                invoice_count=r.invoice_count,
                credit_note_count=r.credit_note_count,
            )
            for r in summary.rows
        ],
        total_voec_net_nok=summary.total_voec_net_nok,
        total_voec_vat_nok=summary.total_voec_vat_nok,
        total_eu_oss_net_nok=summary.total_eu_oss_net_nok,
        total_eu_oss_vat_nok=summary.total_eu_oss_vat_nok,
        total_other_export_net_nok=summary.total_other_export_net_nok,
    )


@router.get(
    "/companies/{company_id}/utvidet/anlegg-gruppering/sammendrag",
    summary="Summarize fixed assets by næring and kommune",
    openapi_extra=KEY_READ,
)
async def get_asset_scope_summary(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> AssetScopeSummaryResponse:
    """Summarize registered fixed assets and tax saldo bases per næring and kommune.

    Supports Norwegian businesses and farms holding fixed assets across multiple
    industries (næringer) or municipalities (kommuner, 4-digit kommunenummer)
    for skattemelding and eiendomsskatt / skattefordeling reporting.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    chosen_year = year if year is not None else _today().year
    summary = await mva_ekstra.summarize_assets_by_scope(
        db, company=context.company, year=chosen_year
    )
    return AssetScopeSummaryResponse(
        company_id=context.company.id,
        year=summary.year,
        total_assets=summary.total_assets,
        tagged_assets=summary.tagged_assets,
        buckets=[
            ScopeSaldoBucketResponse(
                naering_code=b.naering_code,
                naering_name=b.naering_name,
                kommune_number=b.kommune_number,
                kommune_name=b.kommune_name,
                saldogruppe=b.saldogruppe,
                asset_count=b.asset_count,
                total_cost=b.total_cost,
                total_grants=b.total_grants,
                total_disposals=b.total_disposals,
                net_cost_basis=b.net_cost_basis,
                estimated_tax_closing=b.estimated_tax_closing,
            )
            for b in summary.buckets
        ],
    )


@router.get(
    "/companies/{company_id}/utvidet/anlegg-gruppering/{asset_id}",
    summary="Get fixed asset næring and kommune scope tag",
    openapi_extra=KEY_READ,
)
async def get_asset_scope_tag(
    asset_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> AssetScopeTagResponse:
    """Fetch the optional næring and kommune scope tag for one fixed asset.

    Refusals: 404 ``fixed_asset_scope_not_found`` when ``asset_id`` does not
    belong to this company. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    view = await mva_ekstra.get_asset_scope_tag(db, company=context.company, asset_id=asset_id)
    return AssetScopeTagResponse(
        company_id=context.company.id,
        asset_id=view.asset_id,
        description=view.description,
        saldogruppe=view.saldogruppe,
        account_number=view.account_number,
        naering_code=view.naering_code,
        naering_name=view.naering_name,
        kommune_number=view.kommune_number,
        kommune_name=view.kommune_name,
    )


@router.put(
    "/companies/{company_id}/utvidet/anlegg-gruppering/{asset_id}",
    summary="Set fixed asset næring and kommune scope tag",
    openapi_extra=key_write("oppdatere næring- og kommunetilknytning på driftsmiddel"),
)
async def put_asset_scope_tag(
    asset_id: int,
    payload: AssetScopeTagRequest,
    context: CurrentCompany,
    db: DbSession,
) -> AssetScopeTagResponse:
    """Create or update the per-næring and per-kommune scope tag on a fixed asset.

    ``kommune_number`` must be a 4-digit Norwegian kommunenummer (e.g. ``0301``
    for Oslo) or omitted. Changes metadata only and never modifies posted
    depreciation vouchers.

    Refusals: 404 ``fixed_asset_scope_not_found`` when ``asset_id`` is not in
    this company; 422 ``invalid_fixed_asset_scope`` for malformed kommunenummer.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await mva_ekstra.upsert_asset_scope_tag(
        db,
        company=context.company,
        asset_id=asset_id,
        naering_code=payload.naering_code,
        naering_name=payload.naering_name,
        kommune_number=payload.kommune_number,
        kommune_name=payload.kommune_name,
    )
    return AssetScopeTagResponse(
        company_id=context.company.id,
        asset_id=view.asset_id,
        description=view.description,
        saldogruppe=view.saldogruppe,
        account_number=view.account_number,
        naering_code=view.naering_code,
        naering_name=view.naering_name,
        kommune_number=view.kommune_number,
        kommune_name=view.kommune_name,
    )
