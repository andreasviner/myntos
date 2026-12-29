"""Live Tolletaten TVINN Deklarasjonsoversikt pull via Altinn 3 Correspondence API."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.maskinporten.client import MaskinportenError
from myntos.core.clock import oslo_today
from myntos.core.config import Settings, get_settings
from myntos.db.session import release_db_before_io
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.test_company import require_non_test_company
from myntos.domain.skatt_ekstra._common import (
    MAX_MIGRATION_ROWS,
    PostIoCompanyVerifier,
    reload_open_company,
)
from myntos.domain.skatt_ekstra.errors import (
    CustomsAltinnRemoteError,
    InvalidCustomsDeclarationError,
    InvalidMigrationDataError,
)
from myntos.domain.skatt_ekstra.models import CustomsDeclaration
from myntos.domain.skatt_ekstra.toll.csv_zip import (
    _is_zip_bytes,
    _parse_single_customs_file,
    extract_customs_files_from_zip,
)
from myntos.domain.skatt_ekstra.toll.imports import SeenAmounts, _apply_parsed_items
from myntos.domain.skatt_ekstra.toll.types import (
    _PUBLISHED_ATTACHMENT_STATUSES,
    MAX_ALTINN_CORRESPONDENCES_PER_PULL,
    MAX_ALTINN_PULL_SPAN_DAYS,
    AltinnCorrespondencePullSummary,
    AltinnCustomsPullResult,
    AltinnCustomsStatus,
    CustomsImportRowResult,
    ParsedCustomsRow,
    _SkippedCustomsRow,
    validate_customs_code,
)
from myntos.integrations.altinn import correspondence
from myntos.integrations.altinn import tokens as altinn_tokens

logger = logging.getLogger(__name__)


def _is_altinn_correspondence_available(settings: Settings) -> bool:
    """Whether Maskinporten and Altinn vendor config allow Correspondence pulls."""
    has_mp_key = (
        settings.maskinporten_key_material is not None or settings.maskinporten_key_file is not None
    )
    return bool(
        (settings.maskinporten_client_id or "").strip()
        and has_mp_key
        and settings.altinn_platform_base_url.strip()
        and settings.altinn_vendor_orgnr.strip()
        and settings.altinn_system_name.strip()
        and settings.effective_altinn_system_redirect_url.startswith("https://")
    )


async def get_altinn_toll_status(
    db: AsyncSession,
    *,
    company: Company,
    settings: Settings | None = None,
) -> AltinnCustomsStatus:
    """Read-only check of whether ``company`` can pull TVINN declarations from Altinn."""
    cfg = settings or get_settings()
    inbox_url = correspondence.altinn_inbox_url(cfg)
    resource_id = correspondence.TOLL_DEKLARASJONSOVERSIKT_RESOURCE

    if getattr(company, "is_test", False):
        return AltinnCustomsStatus(
            available=False,
            status="ikke_konfigurert",
            status_message=(
                "Testforetak kan ikke hente tolldeklarasjoner fra Altinn og Tolletaten."
            ),
            resource_id=resource_id,
            altinn_inbox_url=inbox_url,
        )

    if not company.has_orgnr or company.orgnr is None:
        return AltinnCustomsStatus(
            available=False,
            status="mangler_orgnr",
            status_message=(
                "Henting fra Altinn og Tolletaten krever et 9-sifret organisasjonsnummer "
                "på selskapet."
            ),
            resource_id=resource_id,
            altinn_inbox_url=inbox_url,
        )

    if not _is_altinn_correspondence_available(cfg):
        return AltinnCustomsStatus(
            available=False,
            status="ikke_konfigurert",
            status_message=(
                "Altinn-tilkobling for Tolletaten er ikke satt opp i denne installasjonen."
            ),
            resource_id=resource_id,
            altinn_inbox_url=inbox_url,
        )

    approved_for_toll = await systemuser_service.approved_for_resource(db, company, resource_id)
    if approved_for_toll is not None:
        return AltinnCustomsStatus(
            available=True,
            status="klar",
            status_message="Klar for henting av deklarasjonsoversikt fra Tolletaten via Altinn.",
            resource_id=resource_id,
            altinn_inbox_url=inbox_url,
        )

    approved_any = await systemuser_service.approved_for_company(db, company)
    if approved_any is not None:
        return AltinnCustomsStatus(
            available=False,
            status="mangler_ressurs",
            status_message=(
                "Selskapets Altinn-systembruker mangler tilgang til Tolletatens "
                "deklarasjonsoversikt (deklarasjonsoversikt-altinn3). Oppdater systembrukeren "
                "under Innstillinger for selskapet."
            ),
            resource_id=resource_id,
            altinn_inbox_url=inbox_url,
        )

    return AltinnCustomsStatus(
        available=False,
        status="mangler_systembruker",
        status_message=(
            "Selskapet må ha en godkjent Altinn-systembruker med tilgang til Tolletaten for å "
            "hente tolldeklarasjoner. Sett opp systembrukeren under Innstillinger for selskapet."
        ),
        resource_id=resource_id,
        altinn_inbox_url=inbox_url,
    )


def _resolve_pull_date_range(
    *,
    year: int | None,
    from_date: date | None,
    to_date: date | None,
) -> tuple[date, date]:
    if year is not None and (year < 2000 or year > 2100):
        raise InvalidCustomsDeclarationError("ugyldig år for henting av tolldeklarasjoner")
    if from_date is not None and to_date is not None:
        resolved_from, resolved_to = from_date, to_date
    elif from_date is not None:
        end_year = year if year is not None else from_date.year
        resolved_from, resolved_to = from_date, date(end_year, 12, 31)
    elif to_date is not None:
        start_year = year if year is not None else to_date.year
        resolved_from, resolved_to = date(start_year, 1, 1), to_date
    elif year is not None:
        resolved_from, resolved_to = date(year, 1, 1), date(year, 12, 31)
    else:
        current_year = oslo_today().year
        resolved_from, resolved_to = date(current_year, 1, 1), date(current_year, 12, 31)

    if resolved_from > resolved_to:
        raise InvalidCustomsDeclarationError("fra-dato kan ikke være etter til-dato")
    if (resolved_to - resolved_from).days > MAX_ALTINN_PULL_SPAN_DAYS:
        raise InvalidCustomsDeclarationError("tidsrommet kan ikke overstige 366 dager per henting")
    return resolved_from, resolved_to


def _is_structured_attachment(att: correspondence.CorrespondenceAttachment) -> bool:
    name_lower = (att.file_name or att.display_name).lower()
    if name_lower.endswith((".xml", ".csv", ".zip")):
        return True
    data_type_lower = att.data_type.lower()
    return any(tok in data_type_lower for tok in ("xml", "csv", "zip"))


def _is_pdf_attachment(att: correspondence.CorrespondenceAttachment) -> bool:
    name_lower = (att.file_name or att.display_name).lower()
    return name_lower.endswith(".pdf") or "pdf" in att.data_type.lower()


def _is_published_attachment(att: correspondence.CorrespondenceAttachment) -> bool:
    return att.status.strip().casefold() in _PUBLISHED_ATTACHMENT_STATUSES


def _parse_altinn_attachment_sync(
    raw_attachment: bytes,
    *,
    att_name: str,
    default_mva_code: str,
    expected_orgnr: str,
    remaining_budget: int,
) -> list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]]:
    """Unpack and parse one Altinn correspondence attachment off the event loop."""
    files_to_parse: list[tuple[str, bytes]] = (
        extract_customs_files_from_zip(raw_attachment)
        if _is_zip_bytes(raw_attachment) or att_name.lower().endswith(".zip")
        else [(att_name, raw_attachment)]
    )
    parsed_for_att: list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]] = []
    for inner_name, inner_bytes in files_to_parse:
        _, items = _parse_single_customs_file(
            inner_bytes,
            filename=inner_name,
            default_mva_code=default_mva_code,
            expected_orgnr=expected_orgnr,
        )
        if len(parsed_for_att) + len(items) > remaining_budget:
            raise InvalidCustomsDeclarationError(
                f"Filen inneholder flere enn {MAX_MIGRATION_ROWS} deklarasjoner samlet, "
                "som overstiger maksgrensen per import"
            )
        parsed_for_att.extend(items)
    return parsed_for_att


def _map_correspondence_error(err: correspondence.CorrespondenceError) -> CustomsAltinnRemoteError:
    if err.status_code in (401, 403):
        return CustomsAltinnRemoteError(
            "Altinn avviste tilgangen til Tolletatens deklarasjonsoversikt. Kontroller at "
            "systembrukeren har godkjent ressursen deklarasjonsoversikt-altinn3."
        )
    return CustomsAltinnRemoteError(
        "Klarte ikke å hente deklarasjonsoversikt fra Altinn og Tolletaten akkurat nå."
    )


async def pull_declarations_from_altinn(
    db: AsyncSession,
    *,
    company: Company,
    year: int | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    default_mva_code: str = "81",
    dry_run: bool = True,
    created_by_user_id: int | None = None,
    settings: Settings | None = None,
    post_io_verify: PostIoCompanyVerifier | None = None,
) -> AltinnCustomsPullResult:
    """Pull Tolletaten TVINN Deklarasjonsoversikt from Altinn 3 Correspondence API.

    Gracefully returns ``available=False`` without calling the network when the
    deployment is unconfigured or the company lacks an approved Altinn 3
    systembruker covering ``deklarasjonsoversikt-altinn3``. When ``dry_run=False``,
    new import declarations are stored with status ``registrert`` and are never
    automatically booked into the general ledger.
    """
    cfg = settings or get_settings()
    checked_default = validate_customs_code(default_mva_code)
    resolved_from, resolved_to = _resolve_pull_date_range(
        year=year, from_date=from_date, to_date=to_date
    )

    altinn_status = await get_altinn_toll_status(db, company=company, settings=cfg)
    if altinn_status.status != "klar":
        return AltinnCustomsPullResult(
            available=False,
            status=altinn_status.status,
            status_message=altinn_status.status_message,
            dry_run=dry_run,
            from_date=resolved_from,
            to_date=resolved_to,
            correspondences_found=0,
            correspondences_checked=0,
            correspondences=(),
            total_rows=0,
            imported_count=0,
            skipped_count=0,
            error_count=0,
            rows=(),
            altinn_inbox_url=altinn_status.altinn_inbox_url,
        )

    orgnr = company.orgnr
    resource_id = correspondence.TOLL_DEKLARASJONSOVERSIKT_RESOURCE
    sysuser = (
        await systemuser_service.approved_for_resource(db, company, resource_id)
        if orgnr is not None
        else None
    )
    if orgnr is None or sysuser is None:
        return AltinnCustomsPullResult(
            available=False,
            status="mangler_orgnr" if orgnr is None else "mangler_ressurs",
            status_message=altinn_status.status_message,
            dry_run=dry_run,
            from_date=resolved_from,
            to_date=resolved_to,
            correspondences_found=0,
            correspondences_checked=0,
            correspondences=(),
            total_rows=0,
            imported_count=0,
            skipped_count=0,
            error_count=0,
            rows=(),
            altinn_inbox_url=altinn_status.altinn_inbox_url,
        )

    company_id = company.id
    external_ref = sysuser.external_ref
    await release_db_before_io(db)

    try:
        altinn_token = await altinn_tokens.machine_tokens().get_token(
            scopes=(correspondence.SCOPE_READ,),
            systemuser_org=orgnr,
            external_ref=external_ref,
        )
    except MaskinportenError as err:
        logger.error(
            "Maskinporten token failed for Tolletaten Altinn pull: %s",
            type(err).__name__,
            exc_info=err,
        )
        raise CustomsAltinnRemoteError(
            "Klarte ikke å hente tilgang fra Maskinporten for Tolletaten. "
            "Kontroller at systembrukeren er aktiv i Altinn."
        ) from err
    except altinn_tokens.AltinnError as err:
        logger.error(
            "Altinn token exchange failed for Tolletaten pull: %s",
            type(err).__name__,
            exc_info=err,
        )
        raise CustomsAltinnRemoteError(
            "Klarte ikke å veksle token hos Altinn for henting fra Tolletaten."
        ) from err

    from_dt = datetime(
        resolved_from.year, resolved_from.month, resolved_from.day, 0, 0, 0, tzinfo=UTC
    )
    to_dt = datetime(resolved_to.year, resolved_to.month, resolved_to.day, 23, 59, 59, tzinfo=UTC)

    try:
        corr_ids = await correspondence.list_correspondences(
            altinn_token,
            orgnr=orgnr,
            resource_id=resource_id,
            from_dt=from_dt,
            to_dt=to_dt,
            settings=cfg,
        )
    except correspondence.CorrespondenceError as err:
        raise _map_correspondence_error(err) from err

    correspondences_found = len(corr_ids)
    to_check = corr_ids[:MAX_ALTINN_CORRESPONDENCES_PER_PULL]

    # Phase 1 (HTTP + in-memory parsing only; DB connection stays released across
    # all overview & attachment downloads).
    prefetched_corrs: list[
        tuple[
            correspondence.CorrespondenceOverview,
            tuple[str, ...],
            str | None,
            list[
                tuple[
                    str | None,
                    list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]],
                ]
            ],
        ]
    ] = []
    total_parsed_rows = 0

    for corr_id in to_check:
        try:
            overview = await correspondence.get_correspondence_overview(
                altinn_token,
                correspondence_id=corr_id,
                settings=cfg,
            )
        except correspondence.CorrespondenceError as err:
            raise _map_correspondence_error(err) from err

        if overview is None:
            continue

        attachment_names = tuple(
            (att.file_name or att.display_name or att.id) for att in overview.attachments
        )

        # Defense in depth: verify both resourceId and recipient orgnr before downloading.
        if (
            overview.resource_id.strip().casefold() != resource_id.casefold()
            or not correspondence.recipient_matches_orgnr(overview.recipient, orgnr)
        ):
            prefetched_corrs.append(
                (
                    overview,
                    attachment_names,
                    (
                        "Meldingen tilhører en annen ressurs eller et annet organisasjonsnummer "
                        "og ble hoppet over."
                    ),
                    [],
                )
            )
            continue

        downloadable = [
            att
            for att in overview.attachments
            if _is_published_attachment(att)
            and not att.is_encrypted
            and _is_structured_attachment(att)
        ]

        if not downloadable:
            if not overview.attachments:
                note = "Meldingen har ingen vedlegg."
            elif any(att.is_encrypted for att in overview.attachments):
                note = "Vedleggene er kryptert og kan ikke leses automatisk."
            elif any(_is_pdf_attachment(att) for att in overview.attachments):
                note = (
                    "Meldingen inneholder bare PDF-vedlegg uten maskinlesbar XML- eller CSV-fil. "
                    "Last opp filen manuelt eller åpne den i Altinn."
                )
            else:
                note = "Meldingen har ingen maskinlesbare XML-, CSV- eller ZIP-vedlegg."
            prefetched_corrs.append((overview, attachment_names, note, []))
            continue

        downloaded_atts: list[
            tuple[
                str | None,
                list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]],
            ]
        ] = []
        for att in downloadable:
            try:
                raw_attachment = await correspondence.download_attachment(
                    altinn_token,
                    correspondence_id=overview.correspondence_id,
                    attachment_id=att.id,
                    settings=cfg,
                )
            except correspondence.CorrespondenceError as err:
                if err.code == "attachment_too_large":
                    downloaded_atts.append((err.message, []))
                    continue
                raise _map_correspondence_error(err) from err

            if not raw_attachment or not raw_attachment.strip():
                downloaded_atts.append(("vedlegget fra Altinn er tomt", []))
                continue

            att_name = att.file_name or att.display_name
            try:
                parsed_for_att = await asyncio.to_thread(
                    _parse_altinn_attachment_sync,
                    raw_attachment,
                    att_name=att_name,
                    default_mva_code=checked_default,
                    expected_orgnr=orgnr,
                    remaining_budget=max(0, MAX_MIGRATION_ROWS - total_parsed_rows),
                )
            except (InvalidCustomsDeclarationError, InvalidMigrationDataError) as err:
                downloaded_atts.append((str(err), []))
                continue
            total_parsed_rows += len(parsed_for_att)
            downloaded_atts.append((None, parsed_for_att))

        prefetched_corrs.append((overview, attachment_names, None, downloaded_atts))

    # Phase 2 (DB-only; zero external HTTP): lock User -> Company FOR NO KEY UPDATE
    # (when persisting) and re-verify live auth, open non-test status, and orgnr.
    company = await reload_open_company(
        db,
        company_id=company_id,
        lock=not dry_run,
        expected_orgnr=orgnr,
        post_io_verify=post_io_verify,
    )
    require_non_test_company(company, feature="Henting av tolldeklarasjoner fra Altinn")
    existing_numbers = set(
        await db.scalars(
            select(CustomsDeclaration.declaration_number).where(
                CustomsDeclaration.company_id == company.id
            )
        )
    )
    seen_in_pull: dict[str, SeenAmounts] = {}

    corr_summaries: list[AltinnCorrespondencePullSummary] = []
    all_rows: list[CustomsImportRowResult] = []
    total_imported = 0
    total_skipped = 0
    total_errors = 0

    for overview, attachment_names, skip_note, downloaded_atts in prefetched_corrs:
        if skip_note is not None:
            corr_summaries.append(
                AltinnCorrespondencePullSummary(
                    correspondence_id=overview.correspondence_id,
                    published_at=overview.published or overview.created,
                    title=overview.message_title,
                    attachment_names=attachment_names,
                    imported_count=0,
                    skipped_count=0,
                    error_count=0,
                    note=skip_note,
                )
            )
            continue

        corr_imported = 0
        corr_skipped = 0
        corr_errors = 0
        corr_notes: list[str] = []

        for att_error, parsed_for_att in downloaded_atts:
            if att_error is not None:
                corr_errors += 1
                total_errors += 1
                corr_notes.append(att_error)
                all_rows.append(
                    CustomsImportRowResult(
                        row_number=len(all_rows) + 1,
                        declaration_number="",
                        status="error",
                        message=att_error,
                    )
                )
                continue

            att_rows, imp_c, skip_c, err_c = await _apply_parsed_items(
                db,
                company=company,
                parsed_items=parsed_for_att,
                existing_numbers=existing_numbers,
                seen=seen_in_pull,
                dry_run=dry_run,
                created_by_user_id=created_by_user_id,
                row_offset=len(all_rows),
            )
            all_rows.extend(att_rows)
            corr_imported += imp_c
            corr_skipped += skip_c
            corr_errors += err_c
            total_imported += imp_c
            total_skipped += skip_c
            total_errors += err_c

        corr_summaries.append(
            AltinnCorrespondencePullSummary(
                correspondence_id=overview.correspondence_id,
                published_at=overview.published or overview.created,
                title=overview.message_title,
                attachment_names=attachment_names,
                imported_count=corr_imported,
                skipped_count=corr_skipped,
                error_count=corr_errors,
                note="; ".join(corr_notes) if corr_notes else None,
            )
        )

    preview_count = sum(1 for row in all_rows if row.status == "preview")
    if correspondences_found == 0:
        status_message = (
            "Fant ingen deklarasjonsoversikter fra Tolletaten i Altinn for valgt tidsrom."
        )
    elif dry_run:
        if preview_count > 0:
            status_message = (
                f"Fant {preview_count} nye tolldeklarasjoner klare for import fra Altinn."
            )
        elif total_skipped > 0:
            status_message = (
                "Alle tolldeklarasjoner fra Altinn i tidsrommet er allerede registrert eller "
                "hoppet over."
            )
        else:
            status_message = (
                "Fant ingen importdeklarasjoner klare for import i de kontrollerte "
                "Altinn-meldingene."
            )
    elif total_imported > 0:
        status_message = f"Importerte {total_imported} tolldeklarasjoner fra Tolletaten via Altinn."
    elif total_skipped > 0:
        status_message = (
            "Ingen nye tolldeklarasjoner ble importert. Alle i tidsrommet var allerede "
            "registrert eller hoppet over."
        )
    else:
        status_message = (
            "Fant ingen importdeklarasjoner å importere i de kontrollerte Altinn-meldingene."
        )

    if correspondences_found > MAX_ALTINN_CORRESPONDENCES_PER_PULL:
        status_message += (
            " Hentingen er begrenset til 24 meldinger per kjøring; snevre inn tidsrommet "
            "for å hente resten."
        )

    logger.info(
        "Altinn customs pull (dry_run=%s) checked %d/%d correspondences (%d imported, %d skipped, "
        "%d errors) for company %d",
        dry_run,
        len(corr_summaries),
        correspondences_found,
        total_imported,
        total_skipped,
        total_errors,
        company.id,
    )
    return AltinnCustomsPullResult(
        available=True,
        status="ok",
        status_message=status_message,
        dry_run=dry_run,
        from_date=resolved_from,
        to_date=resolved_to,
        correspondences_found=correspondences_found,
        correspondences_checked=len(corr_summaries),
        correspondences=tuple(corr_summaries),
        total_rows=len(all_rows),
        imported_count=total_imported,
        skipped_count=total_skipped,
        error_count=total_errors,
        rows=tuple(all_rows),
        altinn_inbox_url=altinn_status.altinn_inbox_url,
    )
