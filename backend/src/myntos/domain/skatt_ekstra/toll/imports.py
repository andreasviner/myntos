"""Batch import and preview application for parsed Tolletaten declarations."""

from __future__ import annotations

import asyncio
import logging
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.db.session import release_db_before_io
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.models import Company
from myntos.domain.skatt_ekstra._common import (
    MAX_MIGRATION_ROWS,
    PostIoCompanyVerifier,
    reload_open_company,
)
from myntos.domain.skatt_ekstra.errors import (
    DuplicateCustomsDeclarationError,
    InvalidCustomsDeclarationError,
)
from myntos.domain.skatt_ekstra.models import CustomsDeclaration
from myntos.domain.skatt_ekstra.toll.crud import create_declaration
from myntos.domain.skatt_ekstra.toll.csv_zip import (
    _is_zip_bytes,
    _parse_single_customs_file,
    extract_customs_files_from_zip,
)
from myntos.domain.skatt_ekstra.toll.types import (
    MAX_CUSTOMS_ZIP_TOTAL_BYTES,
    CustomsImportResult,
    CustomsImportRowResult,
    ParsedCustomsRow,
    _SkippedCustomsRow,
    validate_customs_code,
)

logger = logging.getLogger(__name__)

# The amounts of each declaration number already met in this file or pull.
SeenAmounts = tuple[Decimal, Decimal, Decimal | None]


def _amounts(item: ParsedCustomsRow) -> SeenAmounts:
    return (item.customs_value_nok, item.freight_duty_nok, item.vat_basis_nok)


def _row_result(
    row_number: int,
    item: ParsedCustomsRow,
    *,
    status: str,
    message: str,
    declaration_id: int | None = None,
) -> CustomsImportRowResult:
    return CustomsImportRowResult(
        row_number=row_number,
        declaration_number=item.declaration_number,
        status=status,
        message=message,
        declaration_id=declaration_id,
        mva_code=item.mva_code,
        customs_value_nok=item.customs_value_nok,
        vat_amount_nok=item.vat_amount_nok,
        freight_duty_nok=item.freight_duty_nok,
        import_charges_nok=item.import_charges_nok,
        vat_basis_nok=item.vat_basis_nok,
    )


async def _apply_parsed_items(
    db: AsyncSession,
    *,
    company: Company,
    parsed_items: list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]],
    existing_numbers: set[str],
    seen: dict[str, SeenAmounts],
    dry_run: bool,
    created_by_user_id: int | None,
    row_offset: int = 0,
) -> tuple[list[CustomsImportRowResult], int, int, int]:
    """Process parsed rows with dedup, export skipping, preview, or DB insertion."""
    results: list[CustomsImportRowResult] = []
    imported_count = 0
    skipped_count = 0
    error_count = 0

    for idx, (_local_no, item) in enumerate(parsed_items, start=1):
        row_no = row_offset + idx
        if isinstance(item, str):
            error_count += 1
            results.append(
                CustomsImportRowResult(
                    row_number=row_no,
                    declaration_number="",
                    status="error",
                    message=item,
                )
            )
            continue

        if isinstance(item, _SkippedCustomsRow):
            skipped_count += 1
            results.append(
                CustomsImportRowResult(
                    row_number=row_no,
                    declaration_number=item.declaration_number,
                    status=item.status,
                    message=item.message,
                )
            )
            continue

        if item.charges_include_vat_if_unregistered and not vatstatus.registered_on(
            company, item.declaration_date
        ):
            skipped_count += 1
            results.append(
                _row_result(
                    row_no,
                    item,
                    status="skipped_other",
                    message=(
                        "selskapet var ikke mva-registrert på datoen. Da ble mva betalt ved "
                        "innførselen, og den skal ikke føres med kode 81 til 85"
                    ),
                )
            )
            continue

        # The same declaration again, typically once per invoice reference. Never added up.
        first = seen.get(item.declaration_number)
        if first is not None or item.declaration_number in existing_numbers:
            skipped_count += 1
            results.append(
                _row_result(
                    row_no,
                    item,
                    status="skipped_duplicate",
                    message=(
                        "deklarasjonsnummeret finnes allerede"
                        if first is None or first == _amounts(item)
                        else "deklarasjonsnummeret står flere ganger med ulike beløp. Bare den "
                        "første linjen er tatt med, så kontroller mva-grunnlaget"
                    ),
                )
            )
            continue

        seen[item.declaration_number] = _amounts(item)
        if dry_run:
            results.append(
                _row_result(row_no, item, status="preview", message=item.note or "klar for import")
            )
            continue

        try:
            created = await create_declaration(
                db,
                company=company,
                declaration_number=item.declaration_number,
                declaration_date=item.declaration_date,
                supplier_name=item.supplier_name,
                currency=item.currency,
                customs_value_nok=item.customs_value_nok,
                mva_code=item.mva_code,
                freight_duty_nok=item.freight_duty_nok,
                import_charges_nok=item.import_charges_nok,
                vat_basis_nok=item.vat_basis_nok if item.vat_basis_given else None,
                created_by_user_id=created_by_user_id,
            )
        except DuplicateCustomsDeclarationError:
            existing_numbers.add(item.declaration_number)
            skipped_count += 1
            results.append(
                _row_result(
                    row_no,
                    item,
                    status="skipped_duplicate",
                    message="deklarasjonsnummeret finnes allerede",
                )
            )
            continue
        except InvalidCustomsDeclarationError as err:
            error_count += 1
            results.append(
                _row_result(
                    row_no,
                    item,
                    status="error",
                    message=str(err),
                )
            )
            continue
        existing_numbers.add(created.declaration_number)
        imported_count += 1
        results.append(
            _row_result(
                row_no,
                item,
                status="imported",
                message=item.note or "registrert",
                declaration_id=created.id,
            )
        )

    return results, imported_count, skipped_count, error_count


def _parse_customs_upload(
    raw_bytes: bytes,
    *,
    default_mva_code: str,
    expected_orgnr: str | None,
) -> tuple[str, list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]]]:
    """Synchronously unpack and parse an uploaded customs file (run off the event loop)."""
    all_parsed: list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]] = []
    if _is_zip_bytes(raw_bytes):
        source_format = "zip"
        for member_name, member_bytes in extract_customs_files_from_zip(raw_bytes):
            _, items = _parse_single_customs_file(
                member_bytes,
                filename=member_name,
                default_mva_code=default_mva_code,
                expected_orgnr=expected_orgnr,
            )
            if len(all_parsed) + len(items) > MAX_MIGRATION_ROWS:
                raise InvalidCustomsDeclarationError(
                    f"Filen inneholder flere enn {MAX_MIGRATION_ROWS} deklarasjoner samlet, "
                    "som overstiger maksgrensen per import"
                )
            all_parsed.extend(items)
        return source_format, all_parsed

    source_format, all_parsed = _parse_single_customs_file(
        raw_bytes,
        default_mva_code=default_mva_code,
        expected_orgnr=expected_orgnr,
    )
    if len(all_parsed) > MAX_MIGRATION_ROWS:
        raise InvalidCustomsDeclarationError(
            f"Filen inneholder flere enn {MAX_MIGRATION_ROWS} deklarasjoner samlet, "
            "som overstiger maksgrensen per import"
        )
    return source_format, all_parsed


async def import_declarations(
    db: AsyncSession,
    *,
    company: Company,
    raw_bytes: bytes,
    default_mva_code: str = "81",
    dry_run: bool = False,
    created_by_user_id: int | None = None,
    post_io_verify: PostIoCompanyVerifier | None = None,
) -> CustomsImportResult:
    """Import customs declarations from a Tolletaten XML, CSV, or ZIP upload."""
    if len(raw_bytes) > MAX_CUSTOMS_ZIP_TOTAL_BYTES:
        raise InvalidCustomsDeclarationError("tollfilen er for stor")
    if not raw_bytes or not raw_bytes.strip():
        raise InvalidCustomsDeclarationError("filen er tom")
    checked_default = validate_customs_code(default_mva_code)
    company_id = company.id
    expected_orgnr = company.orgnr if company.has_orgnr else None

    await release_db_before_io(db)
    source_format, all_parsed = await asyncio.to_thread(
        _parse_customs_upload,
        raw_bytes,
        default_mva_code=checked_default,
        expected_orgnr=expected_orgnr,
    )

    company = await reload_open_company(
        db,
        company_id=company_id,
        lock=not dry_run,
        expected_orgnr=expected_orgnr,
        post_io_verify=post_io_verify,
    )

    existing_numbers = set(
        await db.scalars(
            select(CustomsDeclaration.declaration_number).where(
                CustomsDeclaration.company_id == company.id
            )
        )
    )
    results, imported_count, skipped_count, error_count = await _apply_parsed_items(
        db,
        company=company,
        parsed_items=all_parsed,
        existing_numbers=existing_numbers,
        seen={},
        dry_run=dry_run,
        created_by_user_id=created_by_user_id,
    )

    logger.info(
        "Customs import (%s, dry_run=%s) processed %d rows for company %d",
        source_format,
        dry_run,
        len(all_parsed),
        company.id,
    )
    return CustomsImportResult(
        source_format=source_format,
        dry_run=dry_run,
        total_rows=len(all_parsed),
        imported_count=imported_count,
        skipped_count=skipped_count,
        error_count=error_count,
        rows=tuple(results),
    )
