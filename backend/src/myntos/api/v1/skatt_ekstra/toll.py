"""Customs declaration (codes 81-85) and Altinn TVINN pull routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Query, UploadFile, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
    key_send,
    key_write,
)
from myntos.api.v1.skatt_ekstra.schemas import (
    AltinnCorrespondenceSummaryResponse,
    AltinnCustomsPullResponse,
    AltinnCustomsStatusResponse,
    BookCustomsDeclarationRequest,
    BookCustomsDeclarationResponse,
    CreateCustomsDeclarationRequest,
    CustomsDeclarationResponse,
    CustomsImportResponse,
    CustomsImportRowResponse,
    PullCustomsFromAltinnRequest,
)
from myntos.core.clock import as_utc
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.skatt_ekstra import toll
from myntos.domain.skatt_ekstra.models import CustomsDeclaration

router = APIRouter(tags=["utvidet"])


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
    raw = await file.read(toll.MAX_CUSTOMS_ZIP_TOTAL_BYTES + 1)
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
    require_non_test_company(context.company, feature="Henting av tolldeklarasjoner fra Altinn")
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
