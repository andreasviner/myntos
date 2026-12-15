"""Extended tax, MVA, customs, liquidation, fishery, and migration API endpoints.

All routes live under ``/api/v1/companies/{company_id}/utvidet`` under tag
``"utvidet"`` and enforce strict company isolation through :data:`CurrentCompany`.
"""

from __future__ import annotations

from fastapi import APIRouter

from myntos.api.v1.skatt_ekstra import (
    avvikling as avvikling_routes,
)
from myntos.api.v1.skatt_ekstra import (
    fiskeri as fiskeri_routes,
)
from myntos.api.v1.skatt_ekstra import (
    migrering as migrering_routes,
)
from myntos.api.v1.skatt_ekstra import (
    mva_anlegg as mva_anlegg_routes,
)
from myntos.api.v1.skatt_ekstra import (
    toll as toll_routes,
)
from myntos.api.v1.skatt_ekstra.avvikling import (
    _liquidation_response,
    download_liquidation_protocol_pdf,
    get_liquidation_case,
    get_standalone_yearend_status,
    put_liquidation_case,
)
from myntos.api.v1.skatt_ekstra.fiskeri import (
    _fishing_preview_response,
    _to_deductions,
    book_fishing_settlement,
    create_line_quantity,
    get_line_quantities_summary,
    list_line_quantities,
    preview_fishing_settlement,
)
from myntos.api.v1.skatt_ekstra.migrering import (
    _csv_import_response,
    download_expenses_template_csv,
    download_sales_invoices_template_csv,
    import_bilag_zip,
    import_expenses_spreadsheet,
    import_parties_csv,
    import_products_csv,
    import_sales_invoices_spreadsheet,
    set_invoice_start_number,
)
from myntos.api.v1.skatt_ekstra.mva_anlegg import (
    _prop_preview_response,
    book_proportional_input_vat,
    get_asset_scope_summary,
    get_asset_scope_tag,
    get_mva_kompensasjon,
    get_mva_oss_voec,
    preview_proportional_input_vat,
    put_asset_scope_tag,
)
from myntos.api.v1.skatt_ekstra.schemas import (
    _ZERO,
    AltinnCorrespondenceSummaryResponse,
    AltinnCustomsPullResponse,
    AltinnCustomsStatusResponse,
    AssetScopeSummaryResponse,
    AssetScopeTagRequest,
    AssetScopeTagResponse,
    BilagZipImportResponse,
    BilagZipItemResponse,
    BookCustomsDeclarationRequest,
    BookCustomsDeclarationResponse,
    BulkCsvImportResponse,
    CompensationCodeLineResponse,
    CreateCustomsDeclarationRequest,
    CreateLineQuantityRequest,
    CsvRowOutcomeResponse,
    CustomsDeclarationResponse,
    CustomsImportResponse,
    CustomsImportRowResponse,
    ExpenseSpreadsheetImportResponse,
    FishingDeductionRequest,
    FishingSettlementBookResponse,
    FishingSettlementPreviewResponse,
    FishingSettlementRequest,
    ImportedExpenseRowResponse,
    ImportedSalesInvoiceResponse,
    InvoiceStartNumberRequest,
    InvoiceStartNumberResponse,
    LineQuantityResponse,
    LiquidationStatusResponse,
    LiquidationStepResponse,
    MvaCompensationResponse,
    OssVoecCountryRowResponse,
    OssVoecResponse,
    PreviewLineResponse,
    ProportionalVatBookResponse,
    ProportionalVatPreviewResponse,
    ProportionalVatRequest,
    PullCustomsFromAltinnRequest,
    QuantitySummaryResponse,
    QuantitySummaryRowResponse,
    SalesInvoiceSpreadsheetImportResponse,
    ScopeSaldoBucketResponse,
    StandaloneStepResponse,
    StandaloneYearEndResponse,
    UpsertLiquidationRequest,
)
from myntos.api.v1.skatt_ekstra.toll import (
    _customs_response,
    book_customs_declaration,
    create_customs_declaration,
    get_customs_altinn_status,
    import_customs_declarations,
    list_customs_declarations,
    pull_customs_from_altinn,
)
from myntos.core.clock import oslo_today as _today

router = APIRouter()
router.include_router(toll_routes.router)
router.include_router(mva_anlegg_routes.router)
router.include_router(avvikling_routes.router)
router.include_router(fiskeri_routes.router)
router.include_router(migrering_routes.router)

__all__ = [
    "_ZERO",
    "AltinnCorrespondenceSummaryResponse",
    "AltinnCustomsPullResponse",
    "AltinnCustomsStatusResponse",
    "AssetScopeSummaryResponse",
    "AssetScopeTagRequest",
    "AssetScopeTagResponse",
    "BilagZipImportResponse",
    "BilagZipItemResponse",
    "BookCustomsDeclarationRequest",
    "BookCustomsDeclarationResponse",
    "BulkCsvImportResponse",
    "CompensationCodeLineResponse",
    "CreateCustomsDeclarationRequest",
    "CreateLineQuantityRequest",
    "CsvRowOutcomeResponse",
    "CustomsDeclarationResponse",
    "CustomsImportResponse",
    "CustomsImportRowResponse",
    "ExpenseSpreadsheetImportResponse",
    "FishingDeductionRequest",
    "FishingSettlementBookResponse",
    "FishingSettlementPreviewResponse",
    "FishingSettlementRequest",
    "ImportedExpenseRowResponse",
    "ImportedSalesInvoiceResponse",
    "InvoiceStartNumberRequest",
    "InvoiceStartNumberResponse",
    "LineQuantityResponse",
    "LiquidationStatusResponse",
    "LiquidationStepResponse",
    "MvaCompensationResponse",
    "OssVoecCountryRowResponse",
    "OssVoecResponse",
    "PreviewLineResponse",
    "ProportionalVatBookResponse",
    "ProportionalVatPreviewResponse",
    "ProportionalVatRequest",
    "PullCustomsFromAltinnRequest",
    "QuantitySummaryResponse",
    "QuantitySummaryRowResponse",
    "SalesInvoiceSpreadsheetImportResponse",
    "ScopeSaldoBucketResponse",
    "StandaloneStepResponse",
    "StandaloneYearEndResponse",
    "UpsertLiquidationRequest",
    "_csv_import_response",
    "_customs_response",
    "_fishing_preview_response",
    "_liquidation_response",
    "_prop_preview_response",
    "_to_deductions",
    "_today",
    "book_customs_declaration",
    "book_fishing_settlement",
    "book_proportional_input_vat",
    "create_customs_declaration",
    "create_line_quantity",
    "download_expenses_template_csv",
    "download_liquidation_protocol_pdf",
    "download_sales_invoices_template_csv",
    "get_asset_scope_summary",
    "get_asset_scope_tag",
    "get_customs_altinn_status",
    "get_line_quantities_summary",
    "get_liquidation_case",
    "get_mva_kompensasjon",
    "get_mva_oss_voec",
    "get_standalone_yearend_status",
    "import_bilag_zip",
    "import_customs_declarations",
    "import_expenses_spreadsheet",
    "import_parties_csv",
    "import_products_csv",
    "import_sales_invoices_spreadsheet",
    "list_customs_declarations",
    "list_line_quantities",
    "preview_fishing_settlement",
    "preview_proportional_input_vat",
    "pull_customs_from_altinn",
    "put_asset_scope_tag",
    "put_liquidation_case",
    "router",
    "set_invoice_start_number",
]
