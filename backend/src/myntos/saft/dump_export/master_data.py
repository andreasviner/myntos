"""Master-data export sections (accounts, dimensions, parties, products) for regnskap dumps."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger.models import Account, Company, DimensionType, Party
from myntos.domain.produkter.models import Product
from myntos.saft.dump_export.common import (
    _ACCOUNT_TYPE_TO_PORTABLE,
    _PARTY_TYPE_TO_PORTABLE,
    ZERO,
    _build_csv,
    _dec_str,
    _dimension_kind,
    _DumpWriter,
    _fmt_nok_csv,
)


async def _export_accounts(
    db: AsyncSession,
    writer: _DumpWriter,
    *,
    company: Company,
    year: int | None,
) -> tuple[list[Account], list[dict[str, Any]]]:
    """Export accounts with latest grouping & opening balances (JSON + CSV)."""
    accounts = list(
        await db.scalars(
            select(Account)
            .options(
                selectinload(Account.groupings),
                selectinload(Account.opening_balances),
            )
            .where(Account.company_id == company.id)
            .order_by(Account.account_number)
        )
    )
    accounts_json: list[dict[str, Any]] = []
    for acc in accounts:
        latest_group = max(acc.groupings, key=lambda g: g.financial_year) if acc.groupings else None
        obs: dict[str, str] = {}
        for ob in acc.opening_balances:
            if year is not None and ob.financial_year != year:
                continue
            net_ob = ob.opening_debit - ob.opening_credit
            if net_ob != ZERO:
                obs[str(ob.financial_year)] = f"{net_ob:.2f}"
        accounts_json.append(
            {
                "number": acc.account_number,
                "name": acc.description,
                "account_type": _ACCOUNT_TYPE_TO_PORTABLE.get(acc.account_type, "expense"),
                "default_vat_code": None,
                "grouping_category": (latest_group.grouping_category if latest_group else "NA"),
                "grouping_code": latest_group.grouping_code if latest_group else "NA",
                "is_active": acc.is_active,
                "is_bank_account": acc.is_bank_account or acc.account_number in {"1900", "1920"},
                "opening_balances": obs,
            }
        )
    writer.add_json("data/kontoplan.json", accounts_json)
    writer.add_bytes(
        "rapporter/kontoplan.csv",
        _build_csv(
            ["Konto", "Kontonavn", "Type", "Gruppering", "Aktiv"],
            [
                [
                    a["number"],
                    a["name"],
                    a["account_type"],
                    f"{a['grouping_category']}/{a['grouping_code']}",
                    "Ja" if a["is_active"] else "Nei",
                ]
                for a in accounts_json
            ],
        ),
    )
    return accounts, accounts_json


async def _export_dimensions(
    db: AsyncSession,
    writer: _DumpWriter,
    *,
    company: Company,
) -> tuple[list[DimensionType], list[dict[str, Any]]]:
    """Export dimension types and values (``data/dimensjoner.json``)."""
    dim_types = list(
        await db.scalars(
            select(DimensionType)
            .options(selectinload(DimensionType.values))
            .where(DimensionType.company_id == company.id)
            .order_by(DimensionType.code)
        )
    )
    dimensions_json: list[dict[str, Any]] = []
    for dt in dim_types:
        kind = _dimension_kind(dt.code, dt.description)
        for val in sorted(dt.values, key=lambda v: v.value):
            dimensions_json.append(
                {
                    "kind": kind,
                    "type_code": dt.code,
                    "type_name": dt.description,
                    "code": val.value,
                    "name": val.description,
                    "is_active": dt.is_active and val.is_active,
                }
            )
    writer.add_json("data/dimensjoner.json", dimensions_json)
    return dim_types, dimensions_json


async def _export_parties(
    db: AsyncSession,
    writer: _DumpWriter,
    *,
    company: Company,
    year: int | None,
) -> tuple[dict[int, str], list[dict[str, Any]]]:
    """Export customers & suppliers (``data/parter.json`` and customer/supplier CSVs)."""
    parties = list(
        await db.scalars(
            select(Party)
            .options(
                selectinload(Party.balance_account),
                selectinload(Party.opening_balances),
            )
            .where(Party.company_id == company.id)
            .order_by(Party.party_type, Party.party_id, Party.id)
        )
    )
    party_key_by_id: dict[int, str] = {}
    parties_json: list[dict[str, Any]] = []
    customer_rows: list[list[Any]] = []
    supplier_rows: list[list[Any]] = []
    for party in parties:
        portable_type = _PARTY_TYPE_TO_PORTABLE.get(party.party_type, "customer")
        pkey = f"{portable_type}:{party.party_id}"
        party_key_by_id[party.id] = pkey
        p_obs: dict[str, str] = {}
        for pob in party.opening_balances:
            if year is not None and pob.financial_year != year:
                continue
            net_pob = pob.opening_debit - pob.opening_credit
            if net_pob != ZERO:
                p_obs[str(pob.financial_year)] = f"{net_pob:.2f}"
        parties_json.append(
            {
                "party_key": pkey,
                "party_type": portable_type,
                "party_number": party.party_id,
                "name": party.name,
                "orgnr": party.orgnr or "",
                "address": party.address_line or "",
                "postal_code": party.postal_code or "",
                "city": party.city or "",
                "country": party.country or "NO",
                "email": party.email or "",
                "phone": "",
                "bank_account": "",
                "iban": "",
                "bic": "",
                "invoice_language": party.invoice_language or "nb",
                "peppol_endpoint": "",
                "payment_terms_days": 14,
                "notes": "",
                "balance_account": (
                    party.balance_account.account_number if party.balance_account else None
                ),
                "opening_balances": p_obs,
                "is_active": True,
            }
        )
        row = [
            party.party_id,
            party.name,
            party.orgnr or "",
            party.address_line or "",
            party.postal_code or "",
            party.city or "",
            party.country or "NO",
        ]
        if portable_type == "customer":
            customer_rows.append(row)
        else:
            supplier_rows.append(row)
    writer.add_json("data/parter.json", parties_json)
    party_csv_headers = [
        "Nummer",
        "Navn",
        "Org.nr.",
        "Adresse",
        "Postnr.",
        "Poststed",
        "Land",
    ]
    writer.add_bytes("rapporter/kunder.csv", _build_csv(party_csv_headers, customer_rows))
    writer.add_bytes("rapporter/leverandorer.csv", _build_csv(party_csv_headers, supplier_rows))
    return party_key_by_id, parties_json


async def _export_products(
    db: AsyncSession,
    writer: _DumpWriter,
    *,
    company: Company,
) -> list[dict[str, Any]]:
    """Export products (``data/produkter.json`` + ``rapporter/produkter.csv``)."""
    products = list(
        await db.scalars(
            select(Product)
            .where(Product.company_id == company.id)
            .order_by(Product.product_number, Product.id)
        )
    )
    products_json = [
        {
            "code": prod.product_number,
            "name": prod.name,
            "description": prod.description or "",
            "unit": prod.unit,
            "unit_price": _dec_str(prod.unit_price),
            "cost_price": _dec_str(prod.cost_price),
            "sales_account": prod.sales_account_number,
            "vat_code": prod.tax_code,
            "is_active": prod.active,
        }
        for prod in products
    ]
    writer.add_json("data/produkter.json", products_json)
    writer.add_bytes(
        "rapporter/produkter.csv",
        _build_csv(
            [
                "Produktnummer",
                "Navn",
                "Beskrivelse",
                "Enhet",
                "Pris eks. mva",
                "Innkjøpspris",
                "Salgskonto",
                "MVA-kode",
                "Aktiv",
            ],
            [
                [
                    p.product_number,
                    p.name,
                    p.description or "",
                    p.unit,
                    _fmt_nok_csv(p.unit_price),
                    _fmt_nok_csv(p.cost_price) if p.cost_price is not None else "",
                    p.sales_account_number,
                    p.tax_code,
                    "Ja" if p.active else "Nei",
                ]
                for p in products
            ],
        ),
    )
    return products_json
