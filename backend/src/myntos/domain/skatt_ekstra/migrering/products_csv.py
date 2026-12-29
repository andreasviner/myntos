"""Bulk Product CSV / Excel (``.xlsx``) migration importer."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.faktura.service._common import _MAX_MONEY_AMOUNT
from myntos.domain.ledger.chart import EXEMPT_SALES_ACCOUNT
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.models import Account, AccountType, Company
from myntos.domain.produkter import service as produkt_service
from myntos.domain.produkter.errors import DuplicateProductError, InvalidProductError
from myntos.domain.produkter.models import Product
from myntos.domain.skatt_ekstra._common import (
    MAX_MIGRATION_FILE_BYTES,
    MAX_MIGRATION_ROWS,
    ZERO,
    parse_decimal_text,
    parse_tabular_rows,
)
from myntos.domain.skatt_ekstra._common import pick_first as _pick
from myntos.domain.skatt_ekstra.errors import InvalidMigrationDataError
from myntos.domain.skatt_ekstra.migrering.common import (
    _PRODUCT_HEADERS,
    BulkCsvImportResult,
    CsvRowOutcome,
    _normalize_sales_tax_code,
    _parse_bool,
)


async def import_products_csv(
    db: AsyncSession,
    *,
    company: Company,
    raw_bytes: bytes,
    dry_run: bool = False,
) -> BulkCsvImportResult:
    """Import products from CSV or Excel ``.xlsx`` with dry-run preview."""
    if not raw_bytes or not raw_bytes.strip():
        raise InvalidMigrationDataError("Filen er tom")
    if len(raw_bytes) > MAX_MIGRATION_FILE_BYTES:
        raise InvalidMigrationDataError("Filen er større enn 5 MB")
    headers, rows = parse_tabular_rows(
        raw_bytes,
        preferred_sheets=("produkter", "products", "varer", "items", "artikler"),
        expected_headers=_PRODUCT_HEADERS,
        max_rows=MAX_MIGRATION_ROWS,
    )
    if not headers or not rows:
        raise InvalidMigrationDataError("Filen mangler overskrifter eller datarader")

    existing_numbers = set(
        await db.scalars(select(Product.product_number).where(Product.company_id == company.id))
    )
    company_accounts: dict[str, Account] = {
        acct.account_number: acct
        for acct in await db.scalars(select(Account).where(Account.company_id == company.id))
    }
    seen_numbers: set[str] = set()
    outcomes: list[CsvRowOutcome] = []
    valid_rows = 0
    created_count = 0
    skipped_count = 0
    error_count = 0

    for idx, row in enumerate(rows, start=1):
        prod_no = _pick(
            row,
            "produktnummer",
            "produktkode",
            "varenr",
            "varenummer",
            "artikkelnr",
            "artikkelnummer",
            "nummer",
            "nr",
            "product_number",
            "product_code",
            "itemcode",
            "item_code",
            "code",
            "sku",
        )
        name = _pick(
            row,
            "navn",
            "produktnavn",
            "varenavn",
            "artikkelnavn",
            "itemname",
            "item_name",
            "product_service_name",
            "product_name",
            "product_service",
            "name",
            "title",
        )
        description = (
            _pick(
                row, "beskrivelse", "description", "salesdescription", "sales_description", "tekst"
            )
            or None
        )
        unit = _pick(row, "enhet", "enhetsnavn", "unit") or "stk"
        raw_price = _pick(
            row,
            "enhetspris",
            "pris",
            "salgspris",
            "utpris",
            "pris_eks_mva",
            "unit_price",
            "salesunitprice",
            "sales_unit_price",
            "sales_price_rate",
            "sales_price",
            "price",
            "rate",
        )
        raw_cost = _pick(
            row,
            "kostpris",
            "innkjopspris",
            "innpris",
            "cost_price",
            "purchasesunitprice",
            "purchases_unit_price",
            "cost",
        )
        raw_tax = _pick(
            row,
            "mva_kode",
            "mvakode",
            "mva",
            "mva_sats",
            "mvasats",
            "tax_code",
            "vat_code",
            "salestaxtype",
            "sales_tax_type",
            "tax_rate",
        )
        sales_account = (
            _pick(
                row,
                "salgskonto",
                "konto",
                "inntektskonto",
                "sales_account_number",
                "sales_account",
                "salesaccount",
                "income_account",
                "account",
            )
            or None
        )
        if sales_account and " " in sales_account:
            sales_account = sales_account.split(" ", 1)[0].strip()
        active = _parse_bool(_pick(row, "aktiv", "active"), default=True)

        if not name:
            error_count += 1
            outcomes.append(CsvRowOutcome(idx, prod_no, "", "error", "produktnavn mangler"))
            continue
        if len(name) > 255:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx, prod_no, name[:64], "error", "produktnavn kan være maks 255 tegn"
                )
            )
            continue
        if prod_no and len(prod_no) > 64:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx, prod_no[:64], name, "error", "produktnummer kan være maks 64 tegn"
                )
            )
            continue
        if len(unit) > 16:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(idx, prod_no, name, "error", "enhet kan være maks 16 tegn")
            )
            continue

        unit_price = parse_decimal_text(raw_price, max_decimals=2) if raw_price else ZERO
        if unit_price is None or unit_price < ZERO or unit_price > _MAX_MONEY_AMOUNT:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(idx, prod_no, name, "error", f"ugyldig enhetspris: {raw_price!r}")
            )
            continue

        cost_price: Decimal | None = None
        if raw_cost:
            cost_price = parse_decimal_text(raw_cost, max_decimals=2)
            if cost_price is None or cost_price < ZERO or cost_price > _MAX_MONEY_AMOUNT:
                error_count += 1
                outcomes.append(
                    CsvRowOutcome(idx, prod_no, name, "error", f"ugyldig kostpris: {raw_cost!r}")
                )
                continue

        tax_code = _normalize_sales_tax_code(raw_tax, vat_registered=company.vat_registered)
        if tax_code not in SALES_TAX_OPTIONS_BY_CODE:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(idx, prod_no, name, "error", f"ugyldig mva-kode: {raw_tax!r}")
            )
            continue
        if not company.vat_registered and tax_code != "0":
            error_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx,
                    prod_no,
                    name,
                    "error",
                    f"selskapet er ikke mva-registrert og kan ikke bruke mva-kode {tax_code!r}",
                )
            )
            continue

        if prod_no and (prod_no in existing_numbers or prod_no in seen_numbers):
            skipped_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx, prod_no, name, "skipped_duplicate", "produktnummeret finnes allerede"
                )
            )
            continue

        if prod_no:
            seen_numbers.add(prod_no)

        if dry_run:
            # Validate sales account purely in memory so preview never mutates the DB
            # (e.g. seeding 3200) or fires N+1 queries.
            chosen_acct = (
                sales_account
                if sales_account is not None
                else SALES_TAX_OPTIONS_BY_CODE[tax_code].income_account
            ).strip()
            if not chosen_acct:
                error_count += 1
                outcomes.append(CsvRowOutcome(idx, prod_no, name, "error", "salgskonto mangler"))
                continue
            acct = company_accounts.get(chosen_acct)
            if acct is None and chosen_acct != EXEMPT_SALES_ACCOUNT:
                error_count += 1
                outcomes.append(
                    CsvRowOutcome(
                        idx,
                        prod_no,
                        name,
                        "error",
                        f"konto {chosen_acct} finnes ikke i selskapets kontoplan",
                    )
                )
                continue
            if acct is not None and acct.account_type is not AccountType.INNTEKT:
                error_count += 1
                outcomes.append(
                    CsvRowOutcome(
                        idx,
                        prod_no,
                        name,
                        "error",
                        f"konto {chosen_acct} er ikke en inntektskonto (klasse 3)",
                    )
                )
                continue
            valid_rows += 1
            outcomes.append(
                CsvRowOutcome(idx, prod_no or "(auto)", name, "preview", "klar for import")
            )
            continue

        try:
            async with db.begin_nested():
                created = await produkt_service.create_product(
                    db,
                    company=company,
                    product_number=prod_no or None,
                    name=name,
                    description=description,
                    unit=unit,
                    unit_price=unit_price.quantize(Decimal("0.01")),
                    cost_price=(
                        cost_price.quantize(Decimal("0.01")) if cost_price is not None else None
                    ),
                    tax_code=tax_code,
                    sales_account_number=sales_account,
                    active=active,
                )
            existing_numbers.add(created.product_number)
            valid_rows += 1
            created_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx, created.product_number, created.name, "created", "opprettet", created.id
                )
            )
        except DuplicateProductError as error:
            skipped_count += 1
            outcomes.append(CsvRowOutcome(idx, prod_no, name, "skipped_duplicate", str(error)))
        except (InvalidProductError, LedgerError) as error:
            error_count += 1
            outcomes.append(CsvRowOutcome(idx, prod_no, name, "error", str(error)))

    return BulkCsvImportResult(
        dry_run=dry_run,
        total_rows=len(rows),
        valid_rows=valid_rows,
        created_count=created_count,
        skipped_count=skipped_count,
        error_count=error_count,
        rows=tuple(outcomes),
    )
