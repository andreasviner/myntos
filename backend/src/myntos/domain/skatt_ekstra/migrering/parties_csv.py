"""Bulk Customer/Supplier CSV / Excel (``.xlsx``) migration importer."""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura.errors import FakturaError
from myntos.domain.faktura.models import SUPPORTED_LANGUAGES
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.errors import (
    ChartIncompleteError,
    DuplicatePartyError,
    InvalidOrgnrError,
    LedgerError,
)
from myntos.domain.ledger.models import Company, Party, PartyType
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.skatt_ekstra._common import (
    MAX_MIGRATION_FILE_BYTES,
    MAX_MIGRATION_ROWS,
    parse_tabular_rows,
)
from myntos.domain.skatt_ekstra._common import pick_first as _pick
from myntos.domain.skatt_ekstra.errors import InvalidMigrationDataError
from myntos.domain.skatt_ekstra.migrering.common import (
    _PARTY_HEADERS,
    BulkCsvImportResult,
    CsvRowOutcome,
    _clean_orgnr_input,
    _parse_party_type,
)
from myntos.domain.skatt_ekstra.regneark_import.common import _parse_country_code
from myntos.domain.skatt_ekstra.regneark_import.constants import (
    _CITY_MAX,
    _PARTY_ID_MAX,
    _POSTAL_CODE_MAX,
    _SAFT_LONG_TEXT_MAX,
)

logger = logging.getLogger(__name__)


async def import_parties_csv(
    db: AsyncSession,
    *,
    company: Company,
    raw_bytes: bytes,
    default_party_type: PartyType = PartyType.KUNDE,
    dry_run: bool = False,
) -> BulkCsvImportResult:
    """Import customers and/or suppliers from CSV or Excel ``.xlsx`` with orgnr validation."""
    if not raw_bytes or not raw_bytes.strip():
        raise InvalidMigrationDataError("Filen er tom")
    if len(raw_bytes) > MAX_MIGRATION_FILE_BYTES:
        raise InvalidMigrationDataError("Filen er større enn 5 MB")
    headers, rows = parse_tabular_rows(
        raw_bytes,
        preferred_sheets=(
            "kunder",
            "leverand",
            "kontakter",
            "contacts",
            "customers",
            "suppliers",
            "vendors",
        ),
        expected_headers=_PARTY_HEADERS,
        max_rows=MAX_MIGRATION_ROWS,
    )
    if not headers or not rows:
        raise InvalidMigrationDataError("Filen mangler overskrifter eller datarader")

    header_set = set(headers)
    has_supplier_cols = bool(
        header_set
        & {
            "leverandornr",
            "leverandornummer",
            "leverandornavn",
            "vendor",
            "vendor_name",
            "supplier_name",
        }
    )
    has_customer_cols = bool(
        header_set & {"kundenr", "kundenummer", "kundenavn", "customer", "customer_name"}
    )

    existing_keys: set[tuple[PartyType, str]] = {
        (row[0], str(row[1]))
        for row in (
            await db.execute(
                select(Party.party_type, Party.party_id).where(Party.company_id == company.id)
            )
        ).all()
    }
    seen_keys: set[tuple[PartyType, str]] = set()
    outcomes: list[CsvRowOutcome] = []
    valid_rows = 0
    created_count = 0
    skipped_count = 0
    error_count = 0

    for idx, row in enumerate(rows, start=1):
        raw_type = _pick(
            row, "type", "partstype", "party_type", "rolle", "kontakttype", "contact_type"
        )
        row_default = default_party_type
        if not raw_type:
            if has_supplier_cols and not has_customer_cols:
                row_default = PartyType.LEVERANDOR
            elif has_customer_cols and not has_supplier_cols:
                row_default = PartyType.KUNDE
            elif has_supplier_cols and has_customer_cols:
                sup_id = _pick(row, "leverandornr", "leverandornummer", "leverandornavn")
                cust_id = _pick(row, "kundenr", "kundenummer", "kundenavn")
                if sup_id and not cust_id:
                    row_default = PartyType.LEVERANDOR
                elif cust_id and not sup_id:
                    row_default = PartyType.KUNDE
        party_type = _parse_party_type(raw_type, row_default)
        party_id = _pick(
            row,
            "party_id",
            "kundenr",
            "kundenummer",
            "leverandornr",
            "leverandornummer",
            "kontaktnr",
            "accountnumber",
            "account_number",
            "customer_number",
            "supplier_number",
            "nummer",
            "nr",
            "id",
        )
        name = _pick(
            row,
            "navn",
            "kundenavn",
            "leverandornavn",
            "firmanavn",
            "selskap",
            "contactname",
            "contact_name",
            "customer",
            "customer_name",
            "supplier",
            "supplier_name",
            "vendor",
            "vendor_name",
            "company_name",
            "name",
            "company",
        )
        raw_orgnr = _pick(
            row,
            "orgnr",
            "organisasjonsnummer",
            "organisasjonsnr",
            "org_nr",
            "org_number",
            "orgnummer",
            "taxnumber",
            "tax_number",
            "vat_number",
            "business_id",
        )
        address = (
            _pick(
                row,
                "adresse",
                "gateadresse",
                "postadresse",
                "fakturadresse",
                "adresse_1",
                "address_line",
                "address_line_1",
                "address",
                "street_address",
                "poaddressline1",
                "saaddressline1",
                "billing_address",
            )
            or None
        )
        postal_code = (
            _pick(
                row,
                "postnr",
                "postnummer",
                "postal_code",
                "zip",
                "zipcode",
                "zip_code",
                "popostalcode",
                "sapostalcode",
            )
            or None
        )
        city = _pick(row, "poststed", "sted", "by", "city", "pocity", "sacity") or None
        raw_country = _pick(row, "land", "landkode", "country", "pocountry", "sacountry")
        country, country_err = _parse_country_code(raw_country)
        invoice_language = _pick(row, "sprak", "fakturasprak", "invoice_language") or None

        if party_type is None:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(idx, party_id, name, "error", f"ugyldig partstype: {raw_type!r}")
            )
            continue
        if not name:
            error_count += 1
            outcomes.append(CsvRowOutcome(idx, party_id, "", "error", "navn mangler"))
            continue
        if len(name) > _SAFT_LONG_TEXT_MAX:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx,
                    party_id[:_PARTY_ID_MAX],
                    name[:64],
                    "error",
                    f"navn kan være maks {_SAFT_LONG_TEXT_MAX} tegn",
                )
            )
            continue
        if party_id and len(party_id) > _PARTY_ID_MAX:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx,
                    party_id[:_PARTY_ID_MAX],
                    name,
                    "error",
                    f"partnummer kan være maks {_PARTY_ID_MAX} tegn",
                )
            )
            continue
        if address is not None and len(address) > _SAFT_LONG_TEXT_MAX:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx,
                    party_id,
                    name,
                    "error",
                    f"adresse kan være maks {_SAFT_LONG_TEXT_MAX} tegn",
                )
            )
            continue
        if postal_code is not None and len(postal_code) > _POSTAL_CODE_MAX:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx,
                    party_id,
                    name,
                    "error",
                    f"postnummer kan være maks {_POSTAL_CODE_MAX} tegn",
                )
            )
            continue
        if city is not None and len(city) > _CITY_MAX:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx,
                    party_id,
                    name,
                    "error",
                    f"poststed kan være maks {_CITY_MAX} tegn",
                )
            )
            continue
        if invoice_language is not None:
            cleaned_lang = invoice_language.strip().lower()
            if cleaned_lang not in SUPPORTED_LANGUAGES:
                error_count += 1
                outcomes.append(
                    CsvRowOutcome(
                        idx,
                        party_id,
                        name,
                        "error",
                        "støttede fakturaspråk er 'nb' (norsk) og 'en' (engelsk)",
                    )
                )
                continue
            invoice_language = cleaned_lang
        if country_err is not None or country is None:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(idx, party_id, name, "error", country_err or "ugyldig landkode")
            )
            continue

        cleaned_orgnr = _clean_orgnr_input(raw_orgnr)
        if cleaned_orgnr is not None:
            try:
                cleaned_orgnr = validate_orgnr(cleaned_orgnr)
            except InvalidOrgnrError as error:
                error_count += 1
                outcomes.append(CsvRowOutcome(idx, party_id, name, "error", str(error)))
                continue

        if party_id and (
            (party_type, party_id) in existing_keys or (party_type, party_id) in seen_keys
        ):
            skipped_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx,
                    party_id,
                    name,
                    "skipped_duplicate",
                    f"{party_type.value}-nummer {party_id} finnes allerede",
                )
            )
            continue

        if party_id:
            seen_keys.add((party_type, party_id))

        if dry_run:
            valid_rows += 1
            outcomes.append(
                CsvRowOutcome(idx, party_id or "(auto)", name, "preview", "klar for import")
            )
            continue

        try:
            async with db.begin_nested():
                created = await party_service.create_party(
                    db,
                    company=company,
                    party_type=party_type,
                    name=name,
                    orgnr=cleaned_orgnr,
                    party_id=party_id or None,
                    address_line=address,
                    postal_code=postal_code,
                    city=city,
                    country=country,
                    invoice_language=invoice_language,
                )
            existing_keys.add((created.party_type, created.party_id))
            valid_rows += 1
            created_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx, created.party_id, created.name, "created", "opprettet", created.id
                )
            )
        except DuplicatePartyError as error:
            skipped_count += 1
            outcomes.append(CsvRowOutcome(idx, party_id, name, "skipped_duplicate", str(error)))
        except (LedgerError, FakturaError) as error:
            if isinstance(error, ChartIncompleteError):
                logger.exception(
                    "Unexpected chart error importing party row %d for company %d", idx, company.id
                )
                error_count += 1
                outcomes.append(
                    CsvRowOutcome(idx, party_id, name, "error", "Kunne ikke opprette parten")
                )
            else:
                error_count += 1
                outcomes.append(CsvRowOutcome(idx, party_id, name, "error", str(error)))
        except Exception:
            logger.exception(
                "Unexpected error importing party row %d for company %d", idx, company.id
            )
            error_count += 1
            outcomes.append(
                CsvRowOutcome(idx, party_id, name, "error", "Kunne ikke opprette parten")
            )

    return BulkCsvImportResult(
        dry_run=dry_run,
        total_rows=len(rows),
        valid_rows=valid_rows,
        created_count=created_count,
        skipped_count=skipped_count,
        error_count=error_count,
        rows=tuple(outcomes),
    )
