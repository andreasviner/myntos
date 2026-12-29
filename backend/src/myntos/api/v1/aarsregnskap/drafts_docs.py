"""Årsregnskap overview, draft editing, prior-year import, and XML/PDF preview routes."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Query, Response, UploadFile

from myntos.aarsregnskap import pdf as aarsregnskap_pdf
from myntos.aarsregnskap import prior_import, xmlwriter
from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError
from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_write,
)
from myntos.api.files import file_response, read_upload_capped
from myntos.db.session import release_db_before_io
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.test_company import require_non_test_company

from .helpers import (
    _call_fetch_brreg_regnskap,
    _call_today_norway,
    _default_year,
    _overview_response,
)
from .schemas import (
    AarsregnskapImportResponse,
    AarsregnskapOverviewResponse,
    FetchBrregPayload,
    SaveDraftPayload,
)

router = APIRouter(tags=["aarsregnskap"])


@router.get(
    "/companies/{company_id}/aarsregnskap",
    openapi_extra=KEY_READ,
)
async def get_aarsregnskap(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    aar: int | None = Query(default=None, ge=1980, le=2100),
) -> AarsregnskapOverviewResponse:
    """Read the computed annual accounts (årsregnskap, RR-0002) for a financial year.

    Computes resultatregnskap, disponeringer, and balanse (with comparative
    prior-year figures from the books or manual overrides), resolves mandatory
    small-company notes (regnskapsloven § 7-35 ff.) using linked shareholder
    and fixed-asset registers, runs pre-flight compliance checks, and lists
    past Altinn 3 filings for the year.

    Needs ``ledger:read``. Read-only; does not contact Altinn.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar if aar is not None else _default_year()
    computed = await aarsregnskap_service.build_computed(
        db, context.company, year, today=_call_today_norway()
    )
    return await _overview_response(db, context, user, computed)


@router.put(
    "/companies/{company_id}/aarsregnskap",
    openapi_extra=key_write("oppdatere utkast og noter for årsregnskapet"),
)
async def save_aarsregnskap_draft(
    payload: SaveDraftPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AarsregnskapOverviewResponse:
    """Save editable annual accounts settings, prior-year figures, notes, and minutes data.

    Persists RR-0002 Hovedskjema metadata (``small_company``, ``is_parent``,
    ``auditor_elected_out``, ``approval_date``, ``confirming_representative``,
    ``contact_email``), board and general-meeting minutes details, optional
    manual prior-year comparative figures (``prior_year_overrides``), and
    structured small-company notes plus custom notes (``notes``).

    Does not touch the general ledger or contact Altinn. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw_payload = payload.model_dump(exclude_unset=True)
    year = int(raw_payload.pop("aar"))
    if "board_members" in raw_payload and raw_payload["board_members"] is not None:
        raw_payload["board_members"] = [
            {"name": m.name, "role": m.role} for m in (payload.board_members or [])
        ]
    await aarsregnskap_service.upsert_draft(
        db,
        context.company,
        year,
        user_id=user.id,
        payload=raw_payload,
    )
    computed = await aarsregnskap_service.build_computed(
        db, context.company, year, today=_call_today_norway()
    )
    return await _overview_response(db, context, user, computed)


@router.post(
    "/companies/{company_id}/aarsregnskap/hent-brreg",
    openapi_extra=key_write("hente fjorårets årsregnskap fra Brønnøysundregistrene"),
)
async def fetch_aarsregnskap_from_brreg(
    payload: FetchBrregPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> AarsregnskapImportResponse:
    """Fetch prior-year annual accounts from Brønnøysundregistrene's open Regnskapsregisteret API.

    Queries ``data.brreg.no/regnskapsregisteret/regnskap/{orgnr}`` (public,
    no authentication required), maps the latest prior-year company statement
    into RR-0002-U comparative lines (``prior_year_overrides``), and saves
    them on the company's draft for ``aar``.

    Does not touch the general ledger or Altinn. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    require_non_test_company(
        context.company, feature="Henting av årsregnskap fra Brønnøysundregistrene"
    )
    orgnr = require_company_orgnr(context.company, feature="Årsregnskap (RR-0002)")
    await release_db_before_io(db)
    records = await _call_fetch_brreg_regnskap(orgnr)
    before = await aarsregnskap_service.build_computed(
        db, context.company, payload.aar, today=_call_today_norway()
    )
    known_cap = before.current_values.get("selskapskapital") or None
    imported = prior_import.parse_brreg_regnskap_json(
        records,
        for_year=payload.aar,
        known_share_capital=known_cap,
    )
    await aarsregnskap_service.apply_prior_year_import(
        db,
        context.company,
        payload.aar,
        user_id=user.id,
        imported=imported,
    )
    computed = await aarsregnskap_service.build_computed(
        db, context.company, payload.aar, today=_call_today_norway()
    )
    return AarsregnskapImportResponse(
        source=imported.source,
        source_year=imported.source_year,
        lines_imported=imported.lines_imported,
        notes=list(imported.notes),
        overview=await _overview_response(db, context, user, computed),
    )


@router.post(
    "/companies/{company_id}/aarsregnskap/importer-fjoraret",
    openapi_extra=key_write("importere fjorårstall for årsregnskapet fra fil"),
)
async def import_aarsregnskap_prior_files(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    files: Annotated[list[UploadFile], File(...)],
    aar: Annotated[int | None, Form(ge=1980, le=2100)] = None,
) -> AarsregnskapImportResponse:
    """Import prior-year comparative annual accounts from XML, ZIP, or CSV files.

    Auto-detects and parses:

    - Brønnøysund **RR-0002 / RR-0002-U XML** (or a ZIP archive of both),
      reading exact line-by-line figures by ORID.
    - Skatteetaten **Næringsspesifikasjon XML** (standalone, envelope, or ZIP),
      mapping NS 4102 næringsposter through the company's Brønnøysund account
      mapping.
    - **Saldobalanse CSV/TSV** exported from another accounting system,
      classified through the same Brønnøysund account mapping.

    Saves imported figures as ``prior_year_overrides`` on the company's draft
    for ``aar``. Does not post vouchers or contact Altinn. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    year = aar if aar is not None else _default_year()
    if len(files) > prior_import._MAX_UPLOAD_FILES:
        raise InvalidAarsregnskapDataError(
            f"du kan laste opp høyst {prior_import._MAX_UPLOAD_FILES} filer om gangen"
        )
    # Release the read transaction before streaming up to 25 MB from the client.
    await release_db_before_io(db)
    uploads: list[tuple[str, bytes]] = []
    total_bytes = 0
    for upload in files:
        remaining = prior_import._MAX_UNPACKED_BYTES - total_bytes
        if remaining <= 0:
            raise InvalidAarsregnskapDataError(
                "opplastede filer overstiger maksgrensen på 25 MB samlet"
            )
        data = await read_upload_capped(upload, max_bytes=remaining)
        total_bytes += len(data)
        if total_bytes > prior_import._MAX_UNPACKED_BYTES:
            raise InvalidAarsregnskapDataError(
                "opplastede filer overstiger maksgrensen på 25 MB samlet"
            )
        uploads.append((upload.filename or "fil", data))

    current_computed = await aarsregnskap_service.build_computed(
        db, context.company, year, today=_call_today_norway()
    )
    imported = prior_import.parse_prior_year_uploads(
        uploads,
        for_year=year,
        expected_orgnr=context.company.orgnr,
        account_mapping=current_computed.draft.account_mapping or None,
    )
    await aarsregnskap_service.apply_prior_year_import(
        db,
        context.company,
        year,
        user_id=user.id,
        imported=imported,
    )
    computed = await aarsregnskap_service.build_computed(
        db, context.company, year, today=_call_today_norway()
    )
    return AarsregnskapImportResponse(
        source=imported.source,
        source_year=imported.source_year,
        lines_imported=imported.lines_imported,
        notes=list(imported.notes),
        overview=await _overview_response(db, context, user, computed),
    )


@router.get(
    "/companies/{company_id}/aarsregnskap/xml",
    openapi_extra=KEY_READ,
)
async def preview_aarsregnskap_xml(
    context: CurrentCompany,
    db: DbSession,
    aar: int | None = Query(default=None, ge=1980, le=2100),
    del_skjema: Literal["hovedskjema", "underskjema"] = Query(default="underskjema", alias="del"),
) -> Response:
    """Preview or download the generated RR-0002 Hovedskjema or RR-0002-U Underskjema XML.

    Returns ``application/xml`` matching Brønnøysundregistrene's official
    ``brg/aarsregnskap-vanlig-202406`` schemas. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    require_company_orgnr(context.company, feature="Årsregnskap (RR-0002)")
    year = aar if aar is not None else _default_year()
    computed = await aarsregnskap_service.build_computed(
        db, context.company, year, today=_call_today_norway()
    )
    if del_skjema == "hovedskjema":
        xml_str = xmlwriter.render_hovedskjema(context.company, computed)
        filename = f"aarsregnskap-{year}-hovedskjema.xml"
    else:
        xml_str = xmlwriter.render_underskjema(computed)
        filename = f"aarsregnskap-{year}-selskapsregnskap.xml"
    return file_response(
        xml_str.encode("utf-8"),
        media_type="application/xml",
        filename=filename,
        disposition="attachment",
        fallback="aarsregnskap.xml",
    )


@router.get(
    "/companies/{company_id}/aarsregnskap/pdf",
    openapi_extra=KEY_READ,
)
async def download_aarsregnskap_pdf(
    context: CurrentCompany,
    db: DbSession,
    aar: int | None = Query(default=None, ge=1980, le=2100),
    dokument: Literal["aarsregnskap", "styreprotokoll", "generalforsamling"] = Query(
        default="aarsregnskap"
    ),
) -> Response:
    """Download a printable PDF for annual accounts, board minutes, or general meeting minutes.

    ``dokument=aarsregnskap`` renders the full årsregnskap (resultatregnskap,
    balanse with comparative prior year, all mandatory and custom notes, and
    board signature lines). ``styreprotokoll`` and ``generalforsamling`` render
    pre-filled minutes templates under aksjeloven § 6-29 and § 5-16.

    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = aar if aar is not None else _default_year()
    computed = await aarsregnskap_service.build_computed(
        db, context.company, year, today=_call_today_norway()
    )
    if dokument == "styreprotokoll":
        content = aarsregnskap_pdf.render_styreprotokoll_pdf(context.company, computed)
        filename = f"styreprotokoll-{year}.pdf"
    elif dokument == "generalforsamling":
        content = aarsregnskap_pdf.render_generalforsamling_pdf(context.company, computed)
        filename = f"generalforsamlingsprotokoll-{year}.pdf"
    else:
        content = aarsregnskap_pdf.render_aarsregnskap_pdf(context.company, computed)
        filename = f"aarsregnskap-{year}.pdf"
    return file_response(
        content,
        media_type="application/pdf",
        filename=filename,
        disposition="attachment",
        fallback="aarsregnskap.pdf",
    )
