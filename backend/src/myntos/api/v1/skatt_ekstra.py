"""Extended tax, MVA, customs, liquidation, fishery, and migration API endpoints.

All routes live under ``/api/v1/companies/{company_id}/utvidet`` under tag
``"utvidet"`` and enforce strict company isolation through :data:`CurrentCompany`.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, File, Query, Response, UploadFile, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
    key_send,
    key_write,
)
from myntos.api.files import file_response
from myntos.core.clock import as_utc
from myntos.core.clock import oslo_today as _today
from myntos.core.formatting import filename_orgnr
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.models import PartyType
from myntos.domain.skatt_ekstra import (
    avvikling,
    fiskeri,
    migrering,
    mva_ekstra,
    regneark_import,
    toll,
)
from myntos.domain.skatt_ekstra.models import CustomsDeclaration

router = APIRouter(tags=["utvidet"])

_ZERO = Decimal("0.00")


# --- Shared response shapes -----------------------------------------------------


class PreviewLineResponse(BaseModel):
    account_number: str
    account_name: str
    description: str
    debit: Decimal
    credit: Decimal
    tax_code: str | None = None
    tax_amount: Decimal | None = None


# --- Customs declarations (81-85) -----------------------------------------------


class CustomsDeclarationResponse(BaseModel):
    company_id: int
    id: int
    declaration_number: str
    declaration_date: date
    supplier_name: str
    currency: str
    customs_value_nok: Decimal
    mva_code: str
    vat_amount_nok: Decimal
    freight_duty_nok: Decimal
    status: str
    transaction_pk: int | None
    created_at: datetime


class CreateCustomsDeclarationRequest(BaseModel):
    declaration_number: str = Field(min_length=1, max_length=64)
    declaration_date: date
    supplier_name: str = Field(min_length=1, max_length=255)
    currency: str = Field(default="NOK", min_length=3, max_length=3)
    customs_value_nok: Decimal = Field(gt=0)
    mva_code: str = Field(min_length=2, max_length=8)
    freight_duty_nok: Decimal = Field(default=_ZERO, ge=0)


class BookCustomsDeclarationRequest(BaseModel):
    cost_account_number: str = Field(default="4000", min_length=1, max_length=32)
    contra_account_number: str = Field(default="2400", min_length=1, max_length=32)


class BookCustomsDeclarationResponse(BaseModel):
    company_id: int
    declaration: CustomsDeclarationResponse
    voucher_id: int
    voucher_no: str


class CustomsImportRowResponse(BaseModel):
    row_number: int
    declaration_number: str
    status: str
    message: str
    declaration_id: int | None = None
    mva_code: str | None = None
    customs_value_nok: Decimal | None = None
    vat_amount_nok: Decimal | None = None


class CustomsImportResponse(BaseModel):
    company_id: int
    source_format: str
    dry_run: bool
    total_rows: int
    imported_count: int
    skipped_count: int
    error_count: int
    rows: list[CustomsImportRowResponse]


class AltinnCustomsStatusResponse(BaseModel):
    company_id: int
    available: bool
    status: str
    status_message: str
    resource_id: str
    altinn_inbox_url: str


class PullCustomsFromAltinnRequest(BaseModel):
    year: int | None = Field(default=None, ge=2000, le=2100)
    from_date: date | None = None
    to_date: date | None = None
    default_mva_code: str = Field(default="81", min_length=2, max_length=8)
    dry_run: bool = True


class AltinnCorrespondenceSummaryResponse(BaseModel):
    correspondence_id: str
    published_at: datetime | None
    title: str
    attachment_names: list[str]
    imported_count: int
    skipped_count: int
    error_count: int
    note: str | None = None


class AltinnCustomsPullResponse(BaseModel):
    company_id: int
    available: bool
    status: str
    status_message: str
    dry_run: bool
    from_date: date
    to_date: date
    correspondences_found: int
    correspondences_checked: int
    correspondences: list[AltinnCorrespondenceSummaryResponse]
    total_rows: int
    imported_count: int
    skipped_count: int
    error_count: int
    rows: list[CustomsImportRowResponse]
    altinn_inbox_url: str


def _customs_response(row: CustomsDeclaration) -> CustomsDeclarationResponse:
    return CustomsDeclarationResponse(
        company_id=row.company_id,
        id=row.id,
        declaration_number=row.declaration_number,
        declaration_date=row.declaration_date,
        supplier_name=row.supplier_name,
        currency=row.currency,
        customs_value_nok=row.customs_value_nok,
        mva_code=row.mva_code,
        vat_amount_nok=row.vat_amount_nok,
        freight_duty_nok=row.freight_duty_nok,
        status=row.status,
        transaction_pk=row.transaction_pk,
        created_at=as_utc(row.created_at),
    )


@router.get(
    "/companies/{company_id}/utvidet/toll",
    summary="List customs declarations (81-85)",
    openapi_extra=KEY_READ,
)
async def list_customs_declarations(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    status_filter: Annotated[str | None, Query(alias="status", max_length=16)] = None,
) -> list[CustomsDeclarationResponse]:
    """List registered Tolletaten import customs declarations for the company.

    Returns declarations ordered newest-first, optionally filtered by calendar
    ``year`` and ``status`` (``registrert``, ``bokfort``, or ``reversert``).
    Norwegian VAT-registered businesses self-assess import VAT on codes 81-85
    under merverdiavgiftsloven § 11-1 annet ledd.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await toll.list_declarations(
        db, company=context.company, year=year, status=status_filter
    )
    return [_customs_response(row) for row in rows]


@router.post(
    "/companies/{company_id}/utvidet/toll",
    status_code=status.HTTP_201_CREATED,
    summary="Register customs declaration",
    openapi_extra=key_write("registrere en tolldeklarasjon"),
)
async def create_customs_declaration(
    payload: CreateCustomsDeclarationRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> CustomsDeclarationResponse:
    """Register a manual Tolletaten import customs declaration (codes 81-85).

    Does not post to the general ledger yet. Call ``POST …/utvidet/toll/{declaration_id}/bokfor``
    to post the balanced reverse-charge import VAT voucher. Automatically
    computes ``vat_amount_nok`` from ``customs_value_nok`` and ``mva_code``:
    25 % for ``81``/``82``, 15 % for ``83``/``84``, and 0 % for ``85``.

    Refusals: 409 ``duplicate_customs_declaration`` if ``declaration_number`` is
    already registered in this company; 422 ``invalid_customs_declaration`` for
    invalid code, currency, or sub-øre precision. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    created = await toll.create_declaration(
        db,
        company=context.company,
        declaration_number=payload.declaration_number,
        declaration_date=payload.declaration_date,
        supplier_name=payload.supplier_name,
        currency=payload.currency,
        customs_value_nok=payload.customs_value_nok,
        mva_code=payload.mva_code,
        freight_duty_nok=payload.freight_duty_nok,
        created_by_user_id=user.id,
    )
    return _customs_response(created)


@router.post(
    "/companies/{company_id}/utvidet/toll/importer",
    summary="Import customs declarations from Tolletaten XML, CSV, or ZIP",
    openapi_extra=key_write("importere tolldeklarasjoner fra XML, CSV eller ZIP"),
)
async def import_customs_declarations(
    file: Annotated[UploadFile, File(...)],
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    default_mva_code: Annotated[str, Query(max_length=8)] = "81",
    dry_run: Annotated[bool, Query()] = False,
) -> CustomsImportResponse:
    """Import customs declarations from Tolletaten XML (Deklarasjonsoversikt), CSV, or ZIP.

    Supports UTF-8 BOM and Windows-1252 CSV files with ``;`` or ``,`` delimiters,
    Tolletaten XML exports (rejecting DOCTYPE/ENTITY declarations), and ZIP
    archives containing XML/CSV files (rejecting encrypted, nested, or traversal
    entries). Export declarations (utførsel) are automatically skipped. Pass
    ``dry_run=true`` to preview parsed rows and duplicate detection without
    storing anything. Imported rows start in status ``registrert`` and can be
    booked individually into the ledger afterwards.

    Refusals: 422 ``invalid_customs_declaration`` if the file is empty, malformed,
    or ``default_mva_code`` is not in 81-85. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw = await file.read()
    result = await toll.import_declarations(
        db,
        company=context.company,
        raw_bytes=raw,
        default_mva_code=default_mva_code,
        dry_run=dry_run,
        created_by_user_id=user.id,
    )
    return CustomsImportResponse(
        company_id=context.company.id,
        source_format=result.source_format,
        dry_run=result.dry_run,
        total_rows=result.total_rows,
        imported_count=result.imported_count,
        skipped_count=result.skipped_count,
        error_count=result.error_count,
        rows=[
            CustomsImportRowResponse(
                row_number=r.row_number,
                declaration_number=r.declaration_number,
                status=r.status,
                message=r.message,
                declaration_id=r.declaration_id,
                mva_code=r.mva_code,
                customs_value_nok=r.customs_value_nok,
                vat_amount_nok=r.vat_amount_nok,
            )
            for r in result.rows
        ],
    )


@router.post(
    "/companies/{company_id}/utvidet/toll/{declaration_id}/bokfor",
    summary="Book import VAT voucher from customs declaration",
    openapi_extra=key_post("bokføre innførselsmva fra tolldeklarasjon"),
)
async def book_customs_declaration(
    declaration_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: BookCustomsDeclarationRequest | None = None,
) -> BookCustomsDeclarationResponse:
    """Book a balanced ``BILAG`` reverse-charge import VAT voucher for a customs declaration.

    Posts a memo debit/credit basis pair on ``cost_account_number`` (default
    ``4000``) carrying SAF-T ``TaxInformation`` for code 81-85 so the Norwegian
    MVA-melding reports both output and deductible input import VAT accurately
    without double-counting the foreign supplier invoice cost. Deductible import
    VAT (codes 81/83) debits ``2711`` and credits ``2700``; non-deductible import
    VAT (codes 82/84) debits ``cost_account_number`` and credits ``2700``.
    Optional ``freight_duty_nok`` debits ``cost_account_number`` and credits
    ``contra_account_number`` (default ``2400``).

    Enforces period locks, open financial years, and VAT registration status on
    ``declaration_date``. Irreversible once posted.

    Refusals: 404 ``customs_declaration_not_found`` when missing or owned by
    another company; 409 ``customs_declaration_state`` if already booked; 409
    ``period_locked`` / ``closed_financial_year`` / ``not_vat_registered``.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or BookCustomsDeclarationRequest()
    decl, tx = await toll.book_declaration(
        db,
        company=context.company,
        declaration_id=declaration_id,
        cost_account_number=body.cost_account_number,
        contra_account_number=body.contra_account_number,
        created_by_user_id=user.id,
    )
    return BookCustomsDeclarationResponse(
        company_id=context.company.id,
        declaration=_customs_response(decl),
        voucher_id=tx.id,
        voucher_no=tx.transaction_id,
    )


@router.get(
    "/companies/{company_id}/utvidet/toll/altinn-status",
    summary="Check Altinn status for Tolletaten TVINN customs pull",
    openapi_extra=KEY_READ,
)
async def get_customs_altinn_status(
    context: CurrentCompany,
    db: DbSession,
) -> AltinnCustomsStatusResponse:
    """Check whether live Tolletaten TVINN Deklarasjonsoversikt pull is ready via Altinn.

    Purely read-only database and configuration check (makes no outbound network
    calls). Norwegian VAT-registered importers receive monthly TVINN customs
    declaration overviews (``deklarasjonsoversikt-altinn3``) from Tolletaten in
    Altinn 3 for self-assessing import VAT (``innførselsmva``, codes 81-85).

    Returns ``available=true`` and ``status="klar"`` when this deployment has
    Maskinporten and Altinn vendor config and the company holds an approved
    Altinn 3 systembruker covering ``deklarasjonsoversikt-altinn3``. Otherwise
    returns ``available=false`` with ``status`` in ``mangler_orgnr``,
    ``ikke_konfigurert``, ``mangler_systembruker``, or ``mangler_ressurs`` and a
    Bokmål explanation.

    Refusals: 403 ``permission_denied`` without ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    st = await toll.get_altinn_toll_status(db, company=context.company)
    return AltinnCustomsStatusResponse(
        company_id=context.company.id,
        available=st.available,
        status=st.status,
        status_message=st.status_message,
        resource_id=st.resource_id,
        altinn_inbox_url=st.altinn_inbox_url,
    )


@router.post(
    "/companies/{company_id}/utvidet/toll/hent-fra-altinn",
    summary="Pull Tolletaten TVINN customs declarations from Altinn",
    openapi_extra=key_send("hente tolldeklarasjoner (TVINN) fra Altinn og Tolletaten"),
)
async def pull_customs_from_altinn(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: PullCustomsFromAltinnRequest | None = None,
) -> AltinnCustomsPullResponse:
    """Pull Tolletaten TVINN Deklarasjonsoversikt from Altinn 3 Correspondence API.

    Fetches published Tolletaten customs declaration overviews (Altinn resource
    ``deklarasjonsoversikt-altinn3``) for the company's organisation number
    using its approved Altinn 3 systembruker, parses XML/CSV/ZIP attachments,
    skips export declarations (``utførsel``) and already-registered declaration
    numbers, and notes PDF-only correspondences cleanly.

    Pass ``dry_run=true`` (the default) to preview declarations without writing
    to the database. When ``dry_run=false``, new import declarations are stored
    in status ``registrert`` and are never auto-booked into the general ledger;
    call ``POST …/utvidet/toll/{declaration_id}/bokfor`` to post import VAT
    vouchers (codes 81-85).

    If the deployment is unconfigured or the company lacks an approved
    systembruker with ``deklarasjonsoversikt-altinn3``, responds 200 with
    ``available=false`` and an explanatory ``status`` instead of failing.

    Refusals: 202 ``approval_pending`` when called with an AI agent key (outbound
    Altinn request via ``key_send`` always waits for human approval on
    ``/godkjenning/``); 403 ``permission_denied`` / ``missing_scope`` without
    ``ledger:write`` or ``post`` scope; 422 ``invalid_customs_declaration`` for
    invalid ``default_mva_code`` (must be 81-85) or invalid/too-wide date range
    (max 366 days); 502 ``customs_altinn_remote`` if Maskinporten or Altinn
    Correspondence API fails. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or PullCustomsFromAltinnRequest()
    result = await toll.pull_declarations_from_altinn(
        db,
        company=context.company,
        year=body.year,
        from_date=body.from_date,
        to_date=body.to_date,
        default_mva_code=body.default_mva_code,
        dry_run=body.dry_run,
        created_by_user_id=user.id,
    )
    return AltinnCustomsPullResponse(
        company_id=context.company.id,
        available=result.available,
        status=result.status,
        status_message=result.status_message,
        dry_run=result.dry_run,
        from_date=result.from_date,
        to_date=result.to_date,
        correspondences_found=result.correspondences_found,
        correspondences_checked=result.correspondences_checked,
        correspondences=[
            AltinnCorrespondenceSummaryResponse(
                correspondence_id=c.correspondence_id,
                published_at=as_utc(c.published_at) if c.published_at is not None else None,
                title=c.title,
                attachment_names=list(c.attachment_names),
                imported_count=c.imported_count,
                skipped_count=c.skipped_count,
                error_count=c.error_count,
                note=c.note,
            )
            for c in result.correspondences
        ],
        total_rows=result.total_rows,
        imported_count=result.imported_count,
        skipped_count=result.skipped_count,
        error_count=result.error_count,
        rows=[
            CustomsImportRowResponse(
                row_number=r.row_number,
                declaration_number=r.declaration_number,
                status=r.status,
                message=r.message,
                declaration_id=r.declaration_id,
                mva_code=r.mva_code,
                customs_value_nok=r.customs_value_nok,
                vat_amount_nok=r.vat_amount_nok,
            )
            for r in result.rows
        ],
        altinn_inbox_url=result.altinn_inbox_url,
    )


# --- Proportional input VAT, MVA kompensasjon, EU OSS / VOEC --------------------


class ProportionalVatRequest(BaseModel):
    occurred_on: date
    gross_amount: Decimal = Field(gt=0)
    vat_rate_percent: Decimal = Field(default=Decimal("25"))
    deductible_percent: Decimal = Field(ge=0, le=100)
    cost_account_number: str = Field(default="6300", min_length=1, max_length=32)
    contra_account_number: str = Field(default="1920", min_length=1, max_length=32)
    description: str = Field(default="Forholdsmessig mva-fradrag", max_length=255)
    party_id: int | None = None


class ProportionalVatPreviewResponse(BaseModel):
    company_id: int
    occurred_on: date
    gross_amount: Decimal
    vat_rate_percent: Decimal
    deductible_percent: Decimal
    input_tax_code: str
    deductible_net: Decimal
    deductible_vat: Decimal
    non_deductible_gross: Decimal
    total_vat_in_gross: Decimal
    non_deductible_vat: Decimal
    cost_account_number: str
    contra_account_number: str
    description: str
    lines: list[PreviewLineResponse]


class ProportionalVatBookResponse(ProportionalVatPreviewResponse):
    voucher_id: int
    voucher_no: str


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


class CompensationCodeLineResponse(BaseModel):
    mva_kode: str
    basis_nok: Decimal
    vat_amount_nok: Decimal
    rounded_vat_kr: Decimal
    line_count: int


class MvaCompensationResponse(BaseModel):
    company_id: int
    year: int
    period: int | None
    from_date: date
    to_date: date
    orgnr: str
    lines: list[CompensationCodeLineResponse]
    total_basis_nok: Decimal
    total_eligible_vat_nok: Decimal
    kompensasjonsbelop_kr: Decimal
    minimum_threshold_nok: Decimal
    over_minimum_threshold: bool
    xml: str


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

    Aggregates posted input VAT lines (codes 1, 11, 12, 13, 14, 15, 81, 83) for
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


class OssVoecCountryRowResponse(BaseModel):
    country_code: str
    scheme: str
    vat_rate_percent: Decimal
    net_nok: Decimal
    vat_nok: Decimal
    gross_nok: Decimal
    invoice_count: int
    credit_note_count: int


class OssVoecResponse(BaseModel):
    company_id: int
    year: int
    quarter: int | None
    from_date: date
    to_date: date
    rows: list[OssVoecCountryRowResponse]
    total_voec_net_nok: Decimal
    total_voec_vat_nok: Decimal
    total_eu_oss_net_nok: Decimal
    total_eu_oss_vat_nok: Decimal
    total_other_export_net_nok: Decimal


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


# --- Per-næring / per-kommune fixed asset grouping ------------------------------


class AssetScopeTagRequest(BaseModel):
    naering_code: str | None = Field(default=None, max_length=32)
    naering_name: str | None = Field(default=None, max_length=120)
    kommune_number: str | None = Field(default=None, max_length=4)
    kommune_name: str | None = Field(default=None, max_length=120)


class AssetScopeTagResponse(BaseModel):
    company_id: int
    asset_id: int
    description: str
    saldogruppe: str
    account_number: str
    naering_code: str | None
    naering_name: str | None
    kommune_number: str | None
    kommune_name: str | None


class ScopeSaldoBucketResponse(BaseModel):
    naering_code: str | None
    naering_name: str | None
    kommune_number: str | None
    kommune_name: str | None
    saldogruppe: str
    asset_count: int
    total_cost: Decimal
    total_grants: Decimal
    total_disposals: Decimal
    net_cost_basis: Decimal
    estimated_tax_closing: Decimal


class AssetScopeSummaryResponse(BaseModel):
    company_id: int
    year: int
    total_assets: int
    tagged_assets: int
    buckets: list[ScopeSaldoBucketResponse]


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


# --- Guided AS Liquidation Wizard & Standalone SAF-T Year-End -------------------


class LiquidationStepResponse(BaseModel):
    key: str
    order: int
    title: str
    legal_ref: str
    done: bool
    auto_detected: bool
    detail: str
    action_url: str | None = None


class LiquidationStatusResponse(BaseModel):
    company_id: int
    exists: bool
    dissolution_decision_date: date | None
    brreg_notice_filed_date: date | None
    creditor_deadline_date: date | None
    days_until_creditor_deadline: int | None
    creditor_notice_expired: bool
    board_resolution_done: bool
    gm_resolution_done: bool
    final_mva_done: bool
    closing_done: bool
    forhaandsfastsetting_done: bool
    rf1086_likvidasjon_done: bool
    archive_exported_done: bool
    brreg_deletion_filed_date: date | None
    notes: str
    updated_at: datetime | None
    books_wound_up_on: date | None
    auto_final_mva_done: bool
    auto_closing_done: bool
    auto_forhaandsfastsetting_done: bool
    auto_rf1086_likvidasjon_done: bool
    completed_steps: int
    total_steps: int
    ready_for_deletion: bool
    steps: list[LiquidationStepResponse]


class UpsertLiquidationRequest(BaseModel):
    dissolution_decision_date: date
    brreg_notice_filed_date: date | None = None
    board_resolution_done: bool = False
    gm_resolution_done: bool = False
    final_mva_done: bool = False
    closing_done: bool = False
    forhaandsfastsetting_done: bool = False
    rf1086_likvidasjon_done: bool = False
    archive_exported_done: bool = False
    brreg_deletion_filed_date: date | None = None
    notes: str = Field(default="", max_length=2000)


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


class StandaloneStepResponse(BaseModel):
    key: str
    order: int
    title: str
    status: str
    detail: str
    action_url: str


class StandaloneYearEndResponse(BaseModel):
    company_id: int
    year: int
    organisation_form: str | None
    voucher_count: int
    imported_voucher_count: int
    total_debit: Decimal
    total_credit: Decimal
    trial_balance_balanced: bool
    completed_steps: int
    applicable_steps: int
    completion_percent: int
    all_done: bool
    next_recommended_action: str | None
    next_recommended_url: str | None
    steps: list[StandaloneStepResponse]


@router.get(
    "/companies/{company_id}/utvidet/selvstendig-arsoppgjor/{year}",
    summary="Check standalone SAF-T year-end readiness",
    openapi_extra=KEY_READ,
)
async def get_standalone_yearend_status(
    year: int,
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


# --- Fishing settlements (11.11 % MVA code 32) & Farming quantities -------------


class FishingDeductionRequest(BaseModel):
    kind: Literal["lagavgift", "produktavgift", "lott", "annet"] = "lagavgift"
    label: str = Field(min_length=1, max_length=120)
    amount: Decimal = Field(gt=0)
    account_number: str | None = Field(default=None, max_length=32)
    tax_code: str = Field(default="0", max_length=8)


class FishingSettlementRequest(BaseModel):
    settlement_date: date
    sales_org_name: str = Field(min_length=1, max_length=200)
    settlement_ref: str | None = Field(default=None, max_length=128)
    gross_catch_ex_vat: Decimal = Field(gt=0)
    vat_code: str = Field(default="32", max_length=8)
    income_account_number: str = Field(default="3000", max_length=32)
    bank_account_number: str = Field(default="1920", max_length=32)
    deductions: list[FishingDeductionRequest] = Field(default_factory=list)
    party_id: int | None = None
    catch_kg: Decimal | None = Field(default=None, gt=0)
    species_label: str | None = Field(default=None, max_length=120)
    dimension_value_id: int | None = None


class FishingSettlementPreviewResponse(BaseModel):
    company_id: int
    settlement_date: date
    sales_org_name: str
    settlement_ref: str | None
    gross_catch_ex_vat: Decimal
    vat_code: str
    vat_rate: Decimal
    vat_amount: Decimal
    gross_catch_inc_vat: Decimal
    total_deductions: Decimal
    net_payout: Decimal
    catch_kg: Decimal | None
    species_label: str | None
    lines: list[PreviewLineResponse]


class FishingSettlementBookResponse(FishingSettlementPreviewResponse):
    voucher_id: int
    voucher_no: str
    quantity_id: int | None = None


def _fishing_preview_response(
    company_id: int, preview: fiskeri.FishingSettlementPreview
) -> FishingSettlementPreviewResponse:
    return FishingSettlementPreviewResponse(
        company_id=company_id,
        settlement_date=preview.settlement_date,
        sales_org_name=preview.sales_org_name,
        settlement_ref=preview.settlement_ref,
        gross_catch_ex_vat=preview.gross_catch_ex_vat,
        vat_code=preview.vat_code,
        vat_rate=preview.vat_rate,
        vat_amount=preview.vat_amount,
        gross_catch_inc_vat=preview.gross_catch_inc_vat,
        total_deductions=preview.total_deductions,
        net_payout=preview.net_payout,
        catch_kg=preview.catch_kg,
        species_label=preview.species_label,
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


def _to_deductions(items: list[FishingDeductionRequest]) -> list[fiskeri.FishingDeductionInput]:
    return [
        fiskeri.FishingDeductionInput(
            kind=item.kind,
            label=item.label,
            amount=item.amount,
            account_number=item.account_number,
            tax_code=item.tax_code,
        )
        for item in items
    ]


@router.post(
    "/companies/{company_id}/utvidet/fiskeri/oppgjor/forhandsvis",
    summary="Preview fishing settlement voucher (11.11% VAT code 32)",
    openapi_extra=KEY_PREVIEW,
)
async def preview_fishing_settlement(
    payload: FishingSettlementRequest,
    context: CurrentCompany,
    db: DbSession,
) -> FishingSettlementPreviewResponse:
    """Preview a Norwegian fishing settlement voucher (råfisklag / sildelaget).

    Calculates 11.11 % output VAT under merverdiavgiftsloven § 5-5 (SAF-T code
    ``32``), itemizes deductions (``lagavgift``, ``produktavgift``, ``lott``,
    ``annet``), and derives the net bank payout without posting anything.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    preview = await fiskeri.preview_fishing_settlement(
        db,
        company=context.company,
        settlement_date=payload.settlement_date,
        sales_org_name=payload.sales_org_name,
        gross_catch_ex_vat=payload.gross_catch_ex_vat,
        vat_code=payload.vat_code,
        income_account_number=payload.income_account_number,
        bank_account_number=payload.bank_account_number,
        deductions=_to_deductions(payload.deductions),
        settlement_ref=payload.settlement_ref,
        catch_kg=payload.catch_kg,
        species_label=payload.species_label,
    )
    return _fishing_preview_response(context.company.id, preview)


@router.post(
    "/companies/{company_id}/utvidet/fiskeri/oppgjor/bokfor",
    status_code=status.HTTP_201_CREATED,
    summary="Book fishing settlement voucher (11.11% VAT code 32)",
    openapi_extra=key_post("bokføre fiskerioppgjør med 11,11 % mva"),
)
async def book_fishing_settlement(
    payload: FishingSettlementRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FishingSettlementBookResponse:
    """Post a balanced composite fishing settlement voucher (11.11 % MVA code 32).

    Credits the catch revenue account with SAF-T code ``32`` (11.11 %), credits
    ``2700`` with output VAT, debits levies and crew share (``lagavgift``,
    ``produktavgift``, ``lott``), and debits the bank account for net payout.
    When ``catch_kg`` is provided, automatically records a matching ``kg``
    quantity row linked to the posted voucher and optional ``dimension_value_id``.

    Enforces period locks, open financial years, and VAT registration status.
    Irreversible once posted. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    preview, tx, qty = await fiskeri.book_fishing_settlement(
        db,
        company=context.company,
        settlement_date=payload.settlement_date,
        sales_org_name=payload.sales_org_name,
        gross_catch_ex_vat=payload.gross_catch_ex_vat,
        vat_code=payload.vat_code,
        income_account_number=payload.income_account_number,
        bank_account_number=payload.bank_account_number,
        deductions=_to_deductions(payload.deductions),
        settlement_ref=payload.settlement_ref,
        party_pk=payload.party_id,
        catch_kg=payload.catch_kg,
        species_label=payload.species_label,
        dimension_value_id=payload.dimension_value_id,
        created_by_user_id=user.id,
    )
    base = _fishing_preview_response(context.company.id, preview)
    return FishingSettlementBookResponse(
        **base.model_dump(),
        voucher_id=tx.id,
        voucher_no=tx.transaction_id,
        quantity_id=qty.id if qty is not None else None,
    )


class CreateLineQuantityRequest(BaseModel):
    transaction_pk: int
    dimension_value_id: int | None = None
    quantity: Decimal
    unit: Literal["liter", "kg", "stk", "dyr", "m3", "dekar", "timer"]
    item_label: str = Field(min_length=1, max_length=120)


class LineQuantityResponse(BaseModel):
    company_id: int
    id: int
    transaction_pk: int
    voucher_no: str
    transaction_date: date
    dimension_value_id: int | None
    dimension_value_code: str | None
    dimension_value_label: str | None
    quantity: Decimal
    unit: str
    item_label: str
    created_at: datetime


class QuantitySummaryRowResponse(BaseModel):
    dimension_value_id: int | None
    dimension_value_code: str | None
    dimension_value_label: str | None
    unit: str
    item_label: str
    total_quantity: Decimal
    entry_count: int


class QuantitySummaryResponse(BaseModel):
    company_id: int
    year: int | None
    rows: list[QuantitySummaryRowResponse]


@router.get(
    "/companies/{company_id}/utvidet/mengder",
    summary="List voucher line farming and production quantities",
    openapi_extra=KEY_READ,
)
async def list_line_quantities(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    dimension_value_id: Annotated[int | None, Query()] = None,
    unit: Annotated[str | None, Query(max_length=16)] = None,
    transaction_pk: Annotated[int | None, Query()] = None,
) -> list[LineQuantityResponse]:
    """List physical quantities (liter, kg, stk, dyr, m3, dekar, timer) linked to vouchers.

    Supports filtering by financial ``year``, ``dimension_value_id`` (e.g. a
    farm driftsgren), ``unit``, and ``transaction_pk``.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await fiskeri.list_line_quantities(
        db,
        company=context.company,
        year=year,
        dimension_value_id=dimension_value_id,
        unit=unit,
        transaction_pk=transaction_pk,
    )
    return [
        LineQuantityResponse(
            company_id=context.company.id,
            id=r.id,
            transaction_pk=r.transaction_pk,
            voucher_no=r.voucher_no,
            transaction_date=r.transaction_date,
            dimension_value_id=r.dimension_value_id,
            dimension_value_code=r.dimension_value_code,
            dimension_value_label=r.dimension_value_label,
            quantity=r.quantity,
            unit=r.unit,
            item_label=r.item_label,
            created_at=as_utc(r.created_at),
        )
        for r in rows
    ]


@router.post(
    "/companies/{company_id}/utvidet/mengder",
    status_code=status.HTTP_201_CREATED,
    summary="Record farming or production quantity on a posted voucher",
    openapi_extra=key_write("registrere mengde og enhet på bilag"),
)
async def create_line_quantity(
    payload: CreateLineQuantityRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> LineQuantityResponse:
    """Attach a physical quantity measurement (e.g. litres of milk, kg of fish, dekar) to a voucher.

    Refusals: 404 ``voucher_not_found`` or ``dimension_not_found`` when the
    referenced voucher or dimension value does not belong to this company;
    422 ``invalid_line_quantity`` for zero quantity, invalid unit, or >3 decimals.
    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    created = await fiskeri.record_line_quantity(
        db,
        company=context.company,
        transaction_pk=payload.transaction_pk,
        quantity=payload.quantity,
        unit=payload.unit,
        item_label=payload.item_label,
        dimension_value_id=payload.dimension_value_id,
        created_by_user_id=user.id,
    )
    views = await fiskeri.list_line_quantities(
        db, company=context.company, transaction_pk=created.transaction_pk
    )
    match = next(v for v in views if v.id == created.id)
    return LineQuantityResponse(
        company_id=context.company.id,
        id=match.id,
        transaction_pk=match.transaction_pk,
        voucher_no=match.voucher_no,
        transaction_date=match.transaction_date,
        dimension_value_id=match.dimension_value_id,
        dimension_value_code=match.dimension_value_code,
        dimension_value_label=match.dimension_value_label,
        quantity=match.quantity,
        unit=match.unit,
        item_label=match.item_label,
        created_at=as_utc(match.created_at),
    )


@router.get(
    "/companies/{company_id}/utvidet/mengder/sammendrag",
    summary="Summarize recorded quantities by driftsgren and unit",
    openapi_extra=KEY_READ,
)
async def get_line_quantities_summary(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> QuantitySummaryResponse:
    """Aggregate physical farming and fishery quantities by driftsgren, unit, and item label.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await fiskeri.summarize_line_quantities(db, company=context.company, year=year)
    return QuantitySummaryResponse(
        company_id=context.company.id,
        year=year,
        rows=[
            QuantitySummaryRowResponse(
                dimension_value_id=r.dimension_value_id,
                dimension_value_code=r.dimension_value_code,
                dimension_value_label=r.dimension_value_label,
                unit=r.unit,
                item_label=r.item_label,
                total_quantity=r.total_quantity,
                entry_count=r.entry_count,
            )
            for r in rows
        ],
    )


# --- Migration tools (#17) ------------------------------------------------------


class CsvRowOutcomeResponse(BaseModel):
    row_number: int
    identifier: str
    name: str
    status: str
    message: str
    created_id: int | None = None


class BulkCsvImportResponse(BaseModel):
    company_id: int
    dry_run: bool
    total_rows: int
    valid_rows: int
    created_count: int
    skipped_count: int
    error_count: int
    rows: list[CsvRowOutcomeResponse]


class InvoiceStartNumberRequest(BaseModel):
    start_number: int = Field(ge=1, le=999_999_999)


class InvoiceStartNumberResponse(BaseModel):
    company_id: int
    previous_next_number: int
    next_number: int
    highest_issued_number: int | None


class BilagZipItemResponse(BaseModel):
    path: str
    filename: str
    content_type: str | None
    byte_size: int
    status: str
    message: str
    matched_voucher_id: int | None = None
    matched_voucher_no: str | None = None
    attachment_id: int | None = None
    imported_document_id: int | None = None


class BilagZipImportResponse(BaseModel):
    company_id: int
    export_name: str
    dry_run: bool
    total_files: int
    matched_count: int
    archived_unmatched_count: int
    skipped_count: int
    items: list[BilagZipItemResponse]


def _csv_import_response(
    company_id: int, result: migrering.BulkCsvImportResult
) -> BulkCsvImportResponse:
    return BulkCsvImportResponse(
        company_id=company_id,
        dry_run=result.dry_run,
        total_rows=result.total_rows,
        valid_rows=result.valid_rows,
        created_count=result.created_count,
        skipped_count=result.skipped_count,
        error_count=result.error_count,
        rows=[
            CsvRowOutcomeResponse(
                row_number=r.row_number,
                identifier=r.identifier,
                name=r.name,
                status=r.status,
                message=r.message,
                created_id=r.created_id,
            )
            for r in result.rows
        ],
    )


@router.post(
    "/companies/{company_id}/utvidet/migrering/produkter-csv",
    summary="Bulk import products from CSV",
    openapi_extra=key_write("importere produkter fra CSV"),
)
async def import_products_csv(
    file: Annotated[UploadFile, File(...)],
    context: CurrentCompany,
    db: DbSession,
    dry_run: Annotated[bool, Query()] = False,
) -> BulkCsvImportResponse:
    """Bulk import products into the company's product catalogue from CSV or Excel (``.xlsx``).

    Supports CSV (UTF-8 BOM / Windows-1252, automatic ``;`` / ``\\t`` / ``,``
    delimiter detection) and Excel ``.xlsx`` exports from Tripletex, Fiken,
    PowerOffice Go, Conta, Visma, Uni/DNB/SB1, Xero, and QuickBooks, with
    Norwegian decimal formatting (``1 250,50``) and percentage VAT aliases
    (``25%`` -> code ``3``). Pass ``dry_run=true`` to validate and preview rows
    without creating any products.

    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw = await file.read()
    result = await migrering.import_products_csv(
        db, company=context.company, raw_bytes=raw, dry_run=dry_run
    )
    return _csv_import_response(context.company.id, result)


@router.post(
    "/companies/{company_id}/utvidet/migrering/parter-csv",
    summary="Bulk import customers and suppliers from CSV",
    openapi_extra=key_write("importere kunder og leverandører fra CSV"),
)
async def import_parties_csv(
    file: Annotated[UploadFile, File(...)],
    context: CurrentCompany,
    db: DbSession,
    default_type: Annotated[Literal["kunde", "leverandor"], Query()] = "kunde",
    dry_run: Annotated[bool, Query()] = False,
) -> BulkCsvImportResponse:
    """Bulk import customers/suppliers from CSV or Excel (``.xlsx``) with orgnr validation.

    Supports CSV (UTF-8 BOM / Windows-1252, ``;`` / ``\\t`` / ``,``) and Excel
    ``.xlsx`` contact lists from Tripletex, Fiken, PowerOffice Go, Conta,
    Visma, Uni/DNB/SB1, Xero, and QuickBooks. Automatically detects customer vs
    supplier from a ``type`` column or unambiguous ``kundenr``/``leverandornr``
    headers (falling back to ``default_type``). Pass ``dry_run=true`` to
    preview validation results without writing anything.

    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw = await file.read()
    result = await migrering.import_parties_csv(
        db,
        company=context.company,
        raw_bytes=raw,
        default_party_type=PartyType(default_type),
        dry_run=dry_run,
    )
    return _csv_import_response(context.company.id, result)


@router.post(
    "/companies/{company_id}/utvidet/migrering/faktura-startnummer",
    summary="Advance sales invoice series start number",
    openapi_extra=key_post("sette startnummer for fakturaserien"),
)
async def set_invoice_start_number(
    payload: InvoiceStartNumberRequest,
    context: CurrentCompany,
    db: DbSession,
) -> InvoiceStartNumberResponse:
    """Advance the company's sales invoice number series to continue from another system.

    Updates ``sales_document_series.next_number`` so the next issued sales
    invoice receives ``start_number``. Enforces bokføringsforskriften § 5-1-3 by
    refusing any value that would move backwards below the current series counter
    or at/below an already-issued invoice number.

    Refusals: 409 ``invoice_start_number_conflict`` when moving backwards;
    422 ``invalid_migration_data``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await migrering.set_invoice_start_number(
        db, company=context.company, start_number=payload.start_number
    )
    return InvoiceStartNumberResponse(
        company_id=context.company.id,
        previous_next_number=result.previous_next_number,
        next_number=result.next_number,
        highest_issued_number=result.highest_issued_number,
    )


@router.post(
    "/companies/{company_id}/utvidet/migrering/bilag-zip",
    summary="Import and match voucher attachments from a ZIP archive",
    openapi_extra=key_post("importere og matche bilagsvedlegg fra ZIP"),
)
async def import_bilag_zip(
    file: Annotated[UploadFile, File(...)],
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    software: Annotated[str | None, Query(max_length=120)] = None,
    dry_run: Annotated[bool, Query()] = False,
) -> BilagZipImportResponse:
    """Unpack a generic ZIP archive of PDFs, images, and EHF XML and match to posted vouchers.

    Designed for bilag exports from Fiken (including ``bilag/<year>/<nr>-...``
    paths and ``ehf/inn/*.xml``), PowerOffice Go, Conta, Visma eAccounting,
    Tripletex (including ``Bilag-240-2026.pdf`` and date-split vouchers), DNB,
    SpareBank 1, and Uni Economy. Inspects real file magic bytes (PDF, PNG,
    JPEG, WebP, GIF, HEIC, plus DTD-safe EHF/UBL XML), strips calendar dates so
    dates are never misread as voucher numbers, attaches matched PDFs/images to
    their posted vouchers in the append-only bilag archive (even if the same
    bytes were already archived without a voucher link during SAF-T import),
    and stores unmatched files and original EHF XML documents safely in the
    company's append-only imported document archive so nothing is lost or
    mis-attached. Pass ``dry_run=true`` to inspect matches first.

    Refusals: 422 ``invalid_migration_data`` for invalid ZIP archives or safety
    limit breaches. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw = await file.read()
    export_name = (file.filename or "bilag-eksport.zip").strip() or "bilag-eksport.zip"
    result = await migrering.import_bilag_zip(
        db,
        storage,
        company=context.company,
        raw_zip=raw,
        export_name=export_name,
        software=software,
        dry_run=dry_run,
        uploaded_by_user_id=user.id,
    )
    return BilagZipImportResponse(
        company_id=context.company.id,
        export_name=result.export_name,
        dry_run=result.dry_run,
        total_files=result.total_files,
        matched_count=result.matched_count,
        archived_unmatched_count=result.archived_unmatched_count,
        skipped_count=result.skipped_count,
        items=[
            BilagZipItemResponse(
                path=item.path,
                filename=item.filename,
                content_type=item.content_type,
                byte_size=item.byte_size,
                status=item.status,
                message=item.message,
                matched_voucher_id=item.matched_voucher_id,
                matched_voucher_no=item.matched_voucher_no,
                attachment_id=item.attachment_id,
                imported_document_id=item.imported_document_id,
            )
            for item in result.items
        ],
    )


# --- Plain-language spreadsheet imports (sales invoices & expenses) -------------


class ImportedSalesInvoiceResponse(BaseModel):
    row_numbers: list[int]
    invoice_ref: str
    customer_name: str
    customer_orgnr: str | None = None
    party_action: str
    invoice_date: date | None = None
    due_date: date | None = None
    currency: str
    line_count: int
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    paid_date: date | None = None
    status: str
    message: str
    document_id: int | None = None
    document_number: str | None = None
    payment_voucher_id: int | None = None
    payment_voucher_no: str | None = None


class SalesInvoiceSpreadsheetImportResponse(BaseModel):
    company_id: int
    dry_run: bool
    mode: Literal["utkast", "utstedt"]
    total_rows: int
    total_invoices: int
    valid_count: int
    created_count: int
    issued_count: int
    payments_recorded_count: int
    error_count: int
    total_net: Decimal
    total_vat: Decimal
    total_gross: Decimal
    invoices: list[ImportedSalesInvoiceResponse]


class ImportedExpenseRowResponse(BaseModel):
    row_number: int
    expense_date: date | None = None
    due_date: date | None = None
    invoice_number: str | None = None
    supplier_name: str
    party_action: str
    description: str
    category_code: str
    category_label: str
    account_number: str
    tax_code: str
    currency: str
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal
    payment_mode: Literal["betalt", "ubetalt"]
    status: str
    message: str
    voucher_id: int | None = None
    voucher_no: str | None = None
    supplier_invoice_id: int | None = None


class ExpenseSpreadsheetImportResponse(BaseModel):
    company_id: int
    dry_run: bool
    default_status: Literal["betalt", "ubetalt"]
    total_rows: int
    valid_count: int
    booked_paid_count: int
    registered_unpaid_count: int
    error_count: int
    total_net: Decimal
    total_vat: Decimal
    total_gross: Decimal
    rows: list[ImportedExpenseRowResponse]


@router.post(
    "/companies/{company_id}/utvidet/migrering/fakturaer-csv",
    summary="Import sales invoices from CSV or Excel (.xlsx)",
    openapi_extra=key_post("importere salgsfakturaer fra CSV eller Excel"),
)
async def import_sales_invoices_spreadsheet(
    file: Annotated[UploadFile, File(...)],
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    mode: Annotated[Literal["utkast", "utstedt"], Query()] = "utkast",
    create_missing_parties: Annotated[bool, Query()] = True,
    register_payments: Annotated[bool, Query()] = False,
    dry_run: Annotated[bool, Query()] = False,
) -> SalesInvoiceSpreadsheetImportResponse:
    """Import plain-language sales invoices from CSV or Excel (``.xlsx``).

    Accepts single-row-per-invoice or multi-row-per-invoice sheets (rows with
    the same ``fakturanr`` / ``invoice_no`` / ``referanse`` are grouped onto one
    invoice). Supports UTF-8 BOM and Windows-1252 CSV (auto-detecting ``;``,
    ``\\t``, or ``,``) as well as Excel ``.xlsx`` files up to 5 MB / 500 rows.
    Accepts either net unit price (``enhetspris`` / ``netto``) or gross amount
    incl. VAT (``belop`` / ``belop_inkl_mva``), deriving exact ``Decimal`` net
    prices so net + VAT equals gross to the øre. Non-VAT-registered companies
    automatically receive SAF-T VAT code ``0``.

    - ``mode="utkast"`` (default, reversible): creates editable draft invoices
      visible under ``/faktura/``.
    - ``mode="utstedt"`` (posts immutable vouchers): creates and immediately
      issues § 5-1-compliant invoices with gapless numbering, PDF archive, and
      ledger postings (``1500`` / ``3000`` / ``2700``). When
      ``register_payments=true`` and a row has ``betalt_dato`` / ``paid_date``,
      also books the customer payment receipt.
    - ``dry_run=true`` validates every invoice, computes exact totals, and shows
      customer matching without writing anything to the database.

    Each invoice runs in its own savepoint so one invalid row does not block
    valid invoices. Refusals: 403 when lacking ``ledger:write``; 404 for foreign
    companies; 422 ``invalid_migration_data`` if the file is empty, malformed,
    or exceeds size/row limits.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw = await file.read(regneark_import.MAX_SPREADSHEET_BYTES + 1)
    result = await regneark_import.import_sales_invoices_spreadsheet(
        db,
        storage,
        company=context.company,
        raw_bytes=raw,
        mode=mode,
        create_missing_parties=create_missing_parties,
        register_payments=register_payments,
        dry_run=dry_run,
        created_by_user_id=user.id,
        today=_today(),
    )
    return SalesInvoiceSpreadsheetImportResponse(
        company_id=context.company.id,
        dry_run=result.dry_run,
        mode=result.mode,
        total_rows=result.total_rows,
        total_invoices=result.total_invoices,
        valid_count=result.valid_count,
        created_count=result.created_count,
        issued_count=result.issued_count,
        payments_recorded_count=result.payments_recorded_count,
        error_count=result.error_count,
        total_net=result.total_net,
        total_vat=result.total_vat,
        total_gross=result.total_gross,
        invoices=[
            ImportedSalesInvoiceResponse(
                row_numbers=list(inv.row_numbers),
                invoice_ref=inv.invoice_ref,
                customer_name=inv.customer_name,
                customer_orgnr=inv.customer_orgnr,
                party_action=inv.party_action,
                invoice_date=inv.invoice_date,
                due_date=inv.due_date,
                currency=inv.currency,
                line_count=inv.line_count,
                net_total=inv.net_total,
                vat_total=inv.vat_total,
                gross_total=inv.gross_total,
                paid_date=inv.paid_date,
                status=inv.status,
                message=inv.message,
                document_id=inv.document_id,
                document_number=inv.document_number,
                payment_voucher_id=inv.payment_voucher_id,
                payment_voucher_no=inv.payment_voucher_no,
            )
            for inv in result.invoices
        ],
    )


@router.post(
    "/companies/{company_id}/utvidet/migrering/utgifter-csv",
    summary="Import expenses and supplier bills from CSV or Excel (.xlsx)",
    openapi_extra=key_post("importere utgifter og leverandørfakturaer fra CSV eller Excel"),
)
async def import_expenses_spreadsheet(
    file: Annotated[UploadFile, File(...)],
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    default_status: Annotated[Literal["betalt", "ubetalt"], Query()] = "betalt",
    default_category: Annotated[str | None, Query(max_length=64)] = None,
    create_missing_parties: Annotated[bool, Query()] = True,
    dry_run: Annotated[bool, Query()] = False,
) -> ExpenseSpreadsheetImportResponse:
    """Import plain-language expenses and unpaid supplier bills from CSV or Excel (``.xlsx``).

    Designed for spreadsheets without double-entry debit/credit columns. Resolves
    Norwegian and English category names (such as «Programvare», «Kontorrekvisita»,
    «Husleie», «Reise», «Markedsføring») or 4-digit NS 4102 account numbers onto
    Myntos cash-flow categories, respecting the company's VAT registration status
    on each expense date.

    - Paid rows (``status=betalt`` / ``ja`` / ``yes`` or ``default_status="betalt"``)
      book directly via bank (``1920``) or cash (``1900`` when ``betalt_via=kontant``).
    - Unpaid rows (``status=ubetalt`` / ``nei`` / ``no`` or ``default_status="ubetalt"``)
      register an unpaid supplier invoice on ``2400`` (leverandørgjeld), ready to
      be paid and reconciled under ``/leverandorfaktura/``.
    - ``dry_run=true`` previews resolved category, account number, VAT code,
      exact net/VAT/gross split, supplier match, and any per-row errors without
      writing anything.

    Each row runs inside its own savepoint so a closed financial year or invalid
    row does not block valid rows. Refusals: 403 when lacking ``ledger:write``;
    404 for foreign companies; 422 ``invalid_migration_data`` for empty,
    malformed, oversized (> 5 MB / > 500 rows) files or invalid ``default_category``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw = await file.read(regneark_import.MAX_SPREADSHEET_BYTES + 1)
    result = await regneark_import.import_expenses_spreadsheet(
        db,
        company=context.company,
        raw_bytes=raw,
        default_status=default_status,
        default_category=default_category,
        create_missing_parties=create_missing_parties,
        dry_run=dry_run,
        created_by_user_id=user.id,
    )
    return ExpenseSpreadsheetImportResponse(
        company_id=context.company.id,
        dry_run=result.dry_run,
        default_status=result.default_status,
        total_rows=result.total_rows,
        valid_count=result.valid_count,
        booked_paid_count=result.booked_paid_count,
        registered_unpaid_count=result.registered_unpaid_count,
        error_count=result.error_count,
        total_net=result.total_net,
        total_vat=result.total_vat,
        total_gross=result.total_gross,
        rows=[
            ImportedExpenseRowResponse(
                row_number=r.row_number,
                expense_date=r.expense_date,
                due_date=r.due_date,
                invoice_number=r.invoice_number,
                supplier_name=r.supplier_name,
                party_action=r.party_action,
                description=r.description,
                category_code=r.category_code,
                category_label=r.category_label,
                account_number=r.account_number,
                tax_code=r.tax_code,
                currency=r.currency,
                net_amount=r.net_amount,
                vat_amount=r.vat_amount,
                gross_amount=r.gross_amount,
                payment_mode=r.payment_mode,
                status=r.status,
                message=r.message,
                voucher_id=r.voucher_id,
                voucher_no=r.voucher_no,
                supplier_invoice_id=r.supplier_invoice_id,
            )
            for r in result.rows
        ],
    )


@router.get(
    "/companies/{company_id}/utvidet/migrering/mal/fakturaer.csv",
    summary="Download CSV template for sales invoice import",
    openapi_extra=KEY_READ,
)
async def download_sales_invoices_template_csv(
    context: CurrentCompany,
) -> Response:
    """Download a UTF-8 BOM semicolon CSV template for importing sales invoices.

    Includes Norwegian column headers and two ready-to-edit example rows using
    either ``25%`` or ``0%`` VAT depending on the company's MVA registration
    status. Open directly in Excel, Numbers, or Google Sheets.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    content = regneark_import.sales_invoices_template_csv(
        vat_registered=context.company.vat_registered,
        year=_today().year,
    )
    return file_response(
        content,
        media_type="text/csv; charset=utf-8",
        filename="myntos-mal-salgsfakturaer.csv",
        fallback="myntos-mal-salgsfakturaer.csv",
        extra_headers={"Cache-Control": "private, no-store"},
    )


@router.get(
    "/companies/{company_id}/utvidet/migrering/mal/utgifter.csv",
    summary="Download CSV template for expenses and supplier bills import",
    openapi_extra=KEY_READ,
)
async def download_expenses_template_csv(
    context: CurrentCompany,
) -> Response:
    """Download a UTF-8 BOM semicolon CSV template for importing expenses and supplier bills.

    Includes Norwegian column headers and two example rows (one already paid
    expense and one unpaid supplier bill on ``2400``), adapted to the company's
    MVA registration status. Open directly in Excel, Numbers, or Google Sheets.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    content = regneark_import.expenses_template_csv(
        vat_registered=context.company.vat_registered,
        year=_today().year,
    )
    return file_response(
        content,
        media_type="text/csv; charset=utf-8",
        filename="myntos-mal-utgifter.csv",
        fallback="myntos-mal-utgifter.csv",
        extra_headers={"Cache-Control": "private, no-store"},
    )
