"""Pass-1 audit regression tests for be-tilbud-produkter-crm.

Covers:
- PostgreSQL FOR NO KEY UPDATE (key_share=True) across tilbud, produkter, crm,
  lager, and forening lock sites (including pending tilbud/service.py:579 handoff)
- Unbounded, high-exponent (0E+30 / 1e30), and non-finite Decimal 500 prevention
  across all 5 domains (tilbud, produkter, crm, lager, forening)
- Tilbud date bounds, VAT re-validation/repricing on date-only PATCH,
  ORDREBEKREFTELSE fingerprint guard, SQL pagination, and long-text PDF pagination
- Produkter auto-number retry & savepoint isolation on duplicate IntegrityError
- Lager reserved stocktake batch-prefix guard, atomic PO goods receipt
  pre-validation, empty pick-list product_ids=[], stocktake date bounds, and PO PDF
- Forening member_ids=[] batch dues refusal (must not invoice all members),
  member auto-number retry, CSV formula sanitization, and UTC timestamps
"""

from __future__ import annotations

import asyncio
import inspect
import io
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from myntos.domain.crm import service as crm_service
from myntos.domain.crm.errors import InvalidCrmDataError
from myntos.domain.forening import export as forening_export
from myntos.domain.forening import service as forening_service
from myntos.domain.forening.errors import DuplicateMemberNumberError, InvalidForeningDataError
from myntos.domain.lager import po_pdf
from myntos.domain.lager import service as lager_service
from myntos.domain.lager.errors import InvalidLagerDataError
from myntos.domain.lager.service import (
    movements as lager_movements,
)
from myntos.domain.lager.service import (
    purchase_orders as lager_pos,
)
from myntos.domain.lager.service import (
    stocktake as lager_stocktake,
)
from myntos.domain.lager.service import (
    warehouses as lager_warehouses,
)
from myntos.domain.ledger.models import Company
from myntos.domain.produkter import service as produkt_service
from myntos.domain.produkter.errors import DuplicateProductError, InvalidProductError
from myntos.domain.tilbud import service as tilbud_service
from myntos.domain.tilbud.errors import InvalidQuoteError
from myntos.domain.tilbud.service import QuoteLineInput
from tests.conftest import register, write
from tests.test_faktura_api import make_company

THIS_YEAR = date.today().year


def _session_factory(database_url: str) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _run_in_db(database_url: str, fn: Any) -> Any:
    async def _runner() -> Any:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                result = await fn(db)
                await db.commit()
                return result
        finally:
            await engine.dispose()

    return asyncio.run(_runner())


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000004",
    vat_registered: bool = True,
) -> dict[str, Any]:
    session = register(client, email=email)
    org_id = int(session["memberships"][0]["organization_id"])
    return make_company(client, org_id, orgnr=orgnr, vat_registered=vat_registered)


# --- 1. PostgreSQL FOR NO KEY UPDATE (key_share=True) lock verification -----------------


def test_company_and_parent_row_locks_use_for_no_key_update() -> None:
    """Every Company/Party/PO/Journal lock uses key_share=True to avoid FK deadlocks."""
    lock_helpers: list[Callable[..., Any]] = [
        tilbud_service._lock_open_company,
        produkt_service._lock_open_company,
        crm_service._lock_open_company,
        lager_warehouses._lock_open_company,
        forening_service._lock_open_company,
    ]
    for helper in lock_helpers:
        src = inspect.getsource(helper)
        assert ".with_for_update()" not in src
        assert "with_for_update(key_share=True)" in src

    checked_functions: list[Callable[..., Any]] = [
        tilbud_service.create_quote,
        tilbud_service.convert_to_invoice,
        produkt_service.create_product,
        produkt_service.delete_product,
        crm_service.create_contact,
        crm_service.update_contact,
        lager_warehouses.create_warehouse,
        lager_warehouses.update_warehouse,
        lager_warehouses.delete_warehouse,
        lager_warehouses.upsert_item_settings,
        lager_movements.record_movement,
        lager_movements.transfer_stock,
        lager_pos.create_purchase_order,
        lager_pos.update_purchase_order,
        lager_pos.update_purchase_order_status,
        lager_pos.receive_purchase_order,
        lager_stocktake.perform_stocktake,
        lager_stocktake.reverse_stocktake_voucher,
        forening_service.create_member,
    ]
    for fn in checked_functions:
        src = inspect.getsource(fn)
        assert ".with_for_update()" not in src, (
            f"{fn.__module__}.{fn.__qualname__} still uses bare .with_for_update()"
        )
        assert "with_for_update(key_share=True)" in src or "_lock_open_company(" in src, (
            f"{fn.__module__}.{fn.__qualname__} must use key_share=True or _lock_open_company"
        )


# --- 2. Tilbud: Decimal bounds, dates, VAT repricing, fingerprint, pagination & PDF -----


def test_tilbud_rejects_unbounded_decimals_and_out_of_range_dates(
    client: TestClient, database_url: str
) -> None:
    company = _setup_company(client, email="tilbud-bounds@example.com")
    cid = int(company["id"])
    today = date.today()

    # HTTP 422 (never 500) on unbounded Decimal quantities, unit prices, extended totals, discounts.
    bad_payloads: list[dict[str, Any]] = [
        {
            "buyer_name": "Kunde AS",
            "issue_date": today.isoformat(),
            "lines": [
                {
                    "description": "Gigantantall",
                    "quantity": "1e30",
                    "unit_price": "10.00",
                    "tax_code": "3",
                }
            ],
        },
        {
            "buyer_name": "Kunde AS",
            "issue_date": today.isoformat(),
            "lines": [
                {
                    "description": "Gigantpris",
                    "quantity": "1",
                    "unit_price": "1e30",
                    "tax_code": "3",
                }
            ],
        },
        {
            "buyer_name": "Kunde AS",
            "issue_date": today.isoformat(),
            "lines": [
                {
                    "description": "Utvidet overflow",
                    "quantity": "1000000000",
                    "unit_price": "1000000000",
                    "tax_code": "3",
                }
            ],
        },
        {
            "buyer_name": "Kunde AS",
            "issue_date": today.isoformat(),
            "document_discount_amount": "1e30",
            "lines": [],
        },
        {
            "buyer_name": "Kunde AS",
            "issue_date": "1999-12-31",
            "lines": [],
        },
        {
            "buyer_name": "Kunde AS",
            "issue_date": today.isoformat(),
            "delivery_date": "2101-01-01",
            "lines": [],
        },
    ]
    for payload in bad_payloads:
        res = write(client, "POST", f"/api/v1/companies/{cid}/tilbud", json=payload)
        assert res.status_code == 422, f"expected 422 for {payload}: {res.status_code} {res.text}"
        assert res.json()["code"] == "invalid_quote"

    # Domain-layer guard against non-finite and high-exponent zero Decimals (0E+30).
    async def _check_domain(db: AsyncSession) -> None:
        co = await db.scalar(select(Company).where(Company.id == cid))
        assert co is not None
        for bad in (Decimal("0E+30"), Decimal("1e30"), Decimal("NaN"), Decimal("Infinity")):
            with pytest.raises(InvalidQuoteError):
                await tilbud_service.create_quote(
                    db,
                    company=co,
                    buyer_name="Kunde AS",
                    issue_date=today,
                    lines=[
                        QuoteLineInput(
                            description="Test",
                            quantity=Decimal("1"),
                            unit_price=bad,
                            tax_code="3",
                        )
                    ],
                )
            with pytest.raises(InvalidQuoteError):
                await tilbud_service.create_quote(
                    db,
                    company=co,
                    buyer_name="Kunde AS",
                    issue_date=today,
                    document_discount_amount=bad,
                )

    _run_in_db(database_url, _check_domain)


def test_tilbud_date_patch_revalidates_vat_and_order_checks_fingerprint_and_pagination(
    client: TestClient, database_url: str
) -> None:
    company = _setup_company(client, email="tilbud-vat-fp@example.com", vat_registered=True)
    cid = int(company["id"])

    # Set vat_registered_from mid-year so pre-registration dates refuse VAT code "3".
    reg_from = date(THIS_YEAR, 7, 1)

    async def _set_vat_from(db: AsyncSession) -> None:
        co = await db.scalar(select(Company).where(Company.id == cid))
        assert co is not None
        co.vat_registered_from = reg_from
        await db.flush()

    _run_in_db(database_url, _set_vat_from)

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "buyer_name": "Kunde AS",
            "issue_date": date(THIS_YEAR, 7, 5).isoformat(),
            "delivery_date": date(THIS_YEAR, 7, 10).isoformat(),
            "lines": [
                {
                    "description": "Konsulentbistand",
                    "quantity": "2",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    qid = int(created.json()["id"])
    fp = created.json()["content_fingerprint"]

    # Moving delivery_date before vat_registered_from without resending lines must fail 422.
    bad_move = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/tilbud/{qid}",
        json={"delivery_date": date(THIS_YEAR, 6, 15).isoformat()},
    )
    assert bad_move.status_code == 422, bad_move.text
    assert bad_move.json()["code"] == "invalid_quote"

    # Promoting to ordrebekreftelse with a stale fingerprint must be refused (409).
    stale_promote = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{qid}/status",
        json={"status": "ordrebekreftelse", "expected_fingerprint": "0" * 64},
    )
    assert stale_promote.status_code == 409, stale_promote.text
    assert stale_promote.json()["code"] == "invalid_quote_transition"

    # Promoting with the matching fingerprint succeeds.
    ok_promote = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{qid}/status",
        json={"status": "ordrebekreftelse", "expected_fingerprint": fp},
    )
    assert ok_promote.status_code == 200, ok_promote.text
    assert ok_promote.json()["kind"] == "ordrebekreftelse"

    # Create two more quotes and verify SQL limit/offset pagination.
    for idx in range(2):
        r = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/tilbud",
            json={
                "buyer_name": f"Paginert Kunde {idx}",
                "issue_date": date(THIS_YEAR, 7, 10).isoformat(),
                "lines": [],
            },
        )
        assert r.status_code == 201, r.text
    page1 = client.get(f"/api/v1/companies/{cid}/tilbud?limit=2&offset=0").json()
    page2 = client.get(f"/api/v1/companies/{cid}/tilbud?limit=2&offset=2").json()
    assert len(page1) == 2
    assert len(page2) == 1
    assert {q["id"] for q in page1}.isdisjoint({q["id"] for q in page2})


def test_tilbud_pdf_paginates_long_terms_and_wraps_long_buyer_name(client: TestClient) -> None:
    company = _setup_company(client, email="tilbud-longpdf@example.com")
    cid = int(company["id"])
    long_buyer = "Nordisk Langt Selskapsnavn For Konsulenttjenester og Systemintegrasjon AS"
    long_intro = ("Innledning om leveransen og fremdriftsplan for prosjektet. " * 35).strip()
    long_terms = (
        " ".join(f"Vilkårspunkt-{i}: Levering skjer i henhold til avtale." for i in range(1, 55))
        + " SLUTTVILKÅR-999."
    )
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "buyer_name": long_buyer,
            "buyer_reference": "Kari Nordmann",
            "issue_date": date.today().isoformat(),
            "intro_text": long_intro[:3800],
            "terms_text": long_terms[:3800],
            "lines": [
                {
                    "description": f"Leveransepost {idx}",
                    "quantity": "1",
                    "unit_price": "500.00",
                    "tax_code": "3",
                }
                for idx in range(1, 10)
            ],
        },
    )
    assert created.status_code == 201, created.text
    pdf_res = client.get(f"/api/v1/companies/{cid}/tilbud/{created.json()['id']}/pdf")
    assert pdf_res.status_code == 200
    reader = PdfReader(io.BytesIO(pdf_res.content))
    assert len(reader.pages) >= 2
    full_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "SLUTTVILKÅR-999" in full_text
    assert "Vilkårspunkt-1" in full_text


# --- 3. Produkter: Decimal bounds, savepoint isolation, auto-number collision retry -----


def test_produkter_rejects_unbounded_decimals_and_recovers_from_duplicate_savepoint(
    client: TestClient, database_url: str
) -> None:
    company = _setup_company(client, email="prod-bounds@example.com")
    cid = int(company["id"])

    for field in ("unit_price", "cost_price"):
        payload: dict[str, Any] = {"name": "Dyrt produkt", "unit_price": "100.00"}
        payload[field] = "1e30"
        res = write(client, "POST", f"/api/v1/companies/{cid}/produkter", json=payload)
        assert res.status_code == 422, f"{field}: {res.status_code} {res.text}"
        assert res.json()["code"] == "invalid_product"

    async def _check_domain(db: AsyncSession) -> None:
        co = await db.scalar(select(Company).where(Company.id == cid))
        assert co is not None
        for bad in (Decimal("0E+30"), Decimal("1e30"), Decimal("NaN"), Decimal("Infinity")):
            with pytest.raises(InvalidProductError):
                await produkt_service.create_product(db, company=co, name="Bad", unit_price=bad)

        p1 = await produkt_service.create_product(
            db, company=co, product_number="DUP-1", name="First", unit_price=Decimal("100.00")
        )
        # Explicit collision must roll back only its savepoint so the session stays usable.
        with pytest.raises(DuplicateProductError):
            await produkt_service.create_product(
                db, company=co, product_number="DUP-1", name="Second", unit_price=Decimal("200.00")
            )
        p2 = await produkt_service.create_product(
            db, company=co, name="After savepoint", unit_price=Decimal("50.00")
        )
        assert p1.product_number == "DUP-1"
        assert p2.product_number == "1001"

    _run_in_db(database_url, _check_domain)


# --- 4. CRM: Decimal bounds & primary contact consistency -------------------------------


def test_crm_rejects_unbounded_and_non_finite_deal_values(
    client: TestClient, database_url: str
) -> None:
    company = _setup_company(client, email="crm-bounds@example.com")
    cid = int(company["id"])

    for bad_str in ("1e30", "1000000000000000"):
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/crm/muligheter",
            json={"title": "Gigantavtale", "value_nok": bad_str},
        )
        assert res.status_code == 422, f"{bad_str}: {res.status_code} {res.text}"
        assert res.json()["code"] == "invalid_crm_data"

    async def _check_domain(db: AsyncSession) -> None:
        co = await db.scalar(select(Company).where(Company.id == cid))
        assert co is not None
        for bad in (Decimal("0E+30"), Decimal("1e30"), Decimal("NaN"), Decimal("Infinity")):
            with pytest.raises(InvalidCrmDataError):
                await crm_service.create_deal(db, company=co, title="Bad", value_nok=bad)

    _run_in_db(database_url, _check_domain)


# --- 5. Lager: Decimal bounds, reserved batches, atomic PO receipt, pick list & PDF -----


def test_lager_bounds_reserved_batch_atomic_receipt_and_empty_pick_list(
    client: TestClient, database_url: str
) -> None:
    company = _setup_company(client, email="lager-audit@example.com")
    cid = int(company["id"])
    today = date.today()

    wh = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/lagre",
        json={"code": "HOVED", "name": "Hovedlager", "is_default": True},
    ).json()
    prod = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={"name": "Bolter", "unit_price": "50.00", "cost_price": "25.00"},
    ).json()
    sup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Jernvare Grossist AS", "orgnr": "915933149"},
    ).json()

    # Unbounded reorder_point / quantity_delta / unit_cost / extended PO amount -> 422, never 500.
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lager/innstillinger/{prod['id']}",
            json={"reorder_point": "1e30"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/bevegelser",
            json={
                "warehouse_id": wh["id"],
                "product_id": prod["id"],
                "movement_kind": "mottak",
                "quantity_delta": "1e30",
                "unit_cost": "10.00",
                "moved_on": today.isoformat(),
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/bevegelser",
            json={
                "warehouse_id": wh["id"],
                "product_id": prod["id"],
                "movement_kind": "mottak",
                "quantity_delta": "10.000",
                "unit_cost": "1e30",
                "moved_on": today.isoformat(),
            },
        ).status_code
        == 422
    )
    # Extended qty * unit_price overflow on PO -> 422.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/innkjopsordrer",
            json={
                "supplier_id": sup["id"],
                "warehouse_id": wh["id"],
                "order_date": today.isoformat(),
                "lines": [
                    {
                        "product_id": prod["id"],
                        "description": "Overflow-linje",
                        "ordered_qty": "100000000",
                        "unit_price": "100000000.00",
                    }
                ],
            },
        ).status_code
        == 422
    )
    # Stocktake out-of-range year and unbounded counted_qty -> 422.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/varetelling",
            json={
                "warehouse_id": wh["id"],
                "counted_on": "1999-12-31",
                "items": [{"product_id": prod["id"], "counted_qty": "5.000"}],
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/varetelling",
            json={
                "warehouse_id": wh["id"],
                "counted_on": today.isoformat(),
                "items": [{"product_id": prod["id"], "counted_qty": "1e30"}],
            },
        ).status_code
        == 422
    )

    # Reserved stocktake batch prefixes must be rejected on manual movements.
    for forged_batch in ("VARETELLING-1", "rev-varetelling-99"):
        bad_batch = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/bevegelser",
            json={
                "warehouse_id": wh["id"],
                "product_id": prod["id"],
                "movement_kind": "mottak",
                "quantity_delta": "5.000",
                "unit_cost": "25.00",
                "moved_on": today.isoformat(),
                "batch_number": forged_batch,
            },
        )
        assert bad_batch.status_code == 422, bad_batch.text
        assert bad_batch.json()["code"] == "invalid_lager_data"

    # Seed valid stock + PO with 2 lines to test atomic PO receipt validation & empty pick list.
    po = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/innkjopsordrer",
        json={
            "supplier_id": sup["id"],
            "warehouse_id": wh["id"],
            "order_date": today.isoformat(),
            "lines": [
                {
                    "product_id": prod["id"],
                    "description": "Bolter pakke 1",
                    "ordered_qty": "10.000",
                    "unit_price": "25.00",
                },
                {
                    "product_id": prod["id"],
                    "description": "Bolter pakke 2",
                    "ordered_qty": "5.000",
                    "unit_price": "25.00",
                },
            ],
        },
    ).json()
    line1_id = po["lines"][0]["id"]
    line2_id = po["lines"][1]["id"]

    # Duplicate line_id exceeding ordered_qty or failing on line 2 must NOT mutate line 1.
    async def _check_atomic_and_picklist(db: AsyncSession) -> None:
        co = await db.scalar(select(Company).where(Company.id == cid))
        assert co is not None
        with pytest.raises(InvalidLagerDataError):
            await lager_service.receive_purchase_order(
                db,
                company=co,
                po_id=po["id"],
                received_on=today,
                lines=[
                    lager_service.GoodsReceiptLineInput(line_id=line1_id, receive_qty=Decimal("6")),
                    lager_service.GoodsReceiptLineInput(line_id=line2_id, receive_qty=Decimal("9")),
                ],
            )
        reloaded = await lager_service.get_purchase_order(db, company=co, po_id=po["id"])
        assert reloaded.lines[0].received_qty == Decimal("0.000")

        # Valid receipt so warehouse holds stock, then verify product_ids=[] yields empty pick list.
        await lager_service.receive_purchase_order(
            db,
            company=co,
            po_id=po["id"],
            received_on=today,
            lines=[lager_service.GoodsReceiptLineInput(line_id=line1_id, receive_qty=Decimal("5"))],
        )
        empty_pdf, _ = await lager_service.build_pick_list_pdf(
            db, company=co, warehouse_id=wh["id"], product_ids=[]
        )
        empty_text = "\n".join(
            p.extract_text() or "" for p in PdfReader(io.BytesIO(empty_pdf)).pages
        )
        assert "Ingen lagerførte varer å plukke" in empty_text
        assert "Bolter" not in empty_text

    _run_in_db(database_url, _check_atomic_and_picklist)


def test_po_pdf_dynamic_pagination_with_long_addresses_and_many_lines() -> None:
    lines = tuple(
        po_pdf.PurchaseOrderPdfLine(
            line_no=i,
            product_number=f"ART-{i:03d}",
            description=f"Lagervare nummer {i}",
            ordered_qty=Decimal("2.000"),
            received_qty=Decimal("0.000"),
            unit_price=Decimal("100.00"),
            tax_code="1",
            line_total=Decimal("200.00"),
        )
        for i in range(1, 35)
    )
    pdf_bytes = po_pdf.render_purchase_order_pdf(
        po_pdf.PurchaseOrderPdfData(
            po_number=99,
            status="sendt",
            order_date=date(THIS_YEAR, 4, 1),
            expected_date=date(THIS_YEAR, 4, 15),
            currency="NOK",
            notes="Viktig sluttmerknad for levering til lasterampe B.",
            company_name="Et Veldig Langt Norsk Handelsselskap Med Mange Ord i Navnet AS",
            company_orgnr="910000403",
            company_address="Storgata 1, 0155 Oslo",
            company_email="innkjop@example.no",
            company_phone="22 00 11 22",
            supplier_name="Leverandør AS",
            supplier_orgnr="915933149",
            supplier_address=("Industriveien 100, Bygg B, Port 4, " * 5).strip(),
            warehouse_code="HOVED",
            warehouse_name="Hovedlager",
            warehouse_address=("Lagerveien 200, Hall C, Ramp 9, " * 5).strip(),
            lines=lines,
            net_total=Decimal("6800.00"),
        )
    )
    reader = PdfReader(io.BytesIO(pdf_bytes))
    assert len(reader.pages) >= 2
    full_text = "\n".join(p.extract_text() or "" for p in reader.pages)
    assert "ART-034" in full_text
    assert "Viktig sluttmerknad" in full_text


# --- 6. Forening: Decimal bounds, member_ids=[] refusal, savepoint & CSV safety ---------


def test_forening_rejects_unbounded_decimals_and_empty_member_ids_list(
    client: TestClient, database_url: str
) -> None:
    company = _setup_company(client, email="forening-audit@example.com", vat_registered=False)
    cid = int(company["id"])
    today = date.today()

    # Seed one active member with dues > 0.
    m1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/forening/medlemmer",
        json={"full_name": "Kari Medlem", "annual_dues_nok": "450.00"},
    )
    assert m1.status_code == 201, m1.text
    assert m1.json()["created_at"].endswith(("Z", "+00:00"))

    # Explicitly passing member_ids=[] MUST refuse with 422 and NEVER invoice all members!
    empty_batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/forening/kontingent/fakturer",
        json={"year": THIS_YEAR, "member_ids": []},
    )
    assert empty_batch.status_code == 422, empty_batch.text
    assert empty_batch.json()["code"] == "invalid_forening_data"
    invoices = client.get(f"/api/v1/companies/{cid}/faktura").json()
    assert invoices == []

    # Unbounded Decimals on member dues, gift amount, and momskompensasjon query params -> 422.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/forening/medlemmer",
            json={"full_name": "Dyrt Medlem", "annual_dues_nok": "1e30"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/forening/medlemmer/{m1.json()['id']}",
            json={"annual_dues_nok": "1e30"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/forening/gaver",
            json={
                "donor_name": "Stor Giver",
                "gift_date": today.isoformat(),
                "amount_nok": "1e30",
            },
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/forening/momskompensasjon",
            params={"aar": THIS_YEAR, "fradrag_nok": "1e30"},
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/forening/momskompensasjon",
            params={"aar": THIS_YEAR, "driftskostnader_nok": "1e30"},
        ).status_code
        == 422
    )

    # Domain-layer guard against 0E+30 / NaN / Infinity and savepoint duplicate recovery.
    async def _check_domain(db: AsyncSession) -> None:
        co = await db.scalar(select(Company).where(Company.id == cid))
        assert co is not None
        for bad in (Decimal("0E+30"), Decimal("1e30"), Decimal("NaN"), Decimal("Infinity")):
            with pytest.raises(InvalidForeningDataError):
                await forening_service.create_member(
                    db, company=co, full_name="Bad", annual_dues_nok=bad
                )
            with pytest.raises(InvalidForeningDataError):
                await forening_service.create_gift(
                    db,
                    company=co,
                    user_id=1,
                    donor_name="Bad",
                    donor_id_masked=None,
                    gift_date=today,
                    amount_nok=bad,
                )
            with pytest.raises(InvalidForeningDataError):
                await forening_service.calculate_momskompensasjon(
                    db, company=co, financial_year=THIS_YEAR, deductions_nok=bad
                )

        # Duplicate explicit member number rolls back only its savepoint.
        with pytest.raises(DuplicateMemberNumberError):
            await forening_service.create_member(
                db, company=co, full_name="Duplikat", member_number=m1.json()["member_number"]
            )
        m2 = await forening_service.create_member(
            db, company=co, full_name="Neste Medlem", annual_dues_nok=Decimal("200.00")
        )
        assert m2.member_number == "M-0002"

    _run_in_db(database_url, _check_domain)

    # CSV formula injection neutralization across org name, orgnr, donor name, donor id.
    evil_company = Company(name="=CMD('calc')", orgnr="=1+1")
    summary = forening_service.GiftReportSummary(
        company_id=cid,
        financial_year=THIS_YEAR,
        min_threshold_nok=Decimal("500.00"),
        max_deduction_nok=Decimal("25000.00"),
        total_gift_count=1,
        total_gifts_nok=Decimal("1000.00"),
        qualifying_donor_count=1,
        total_reportable_nok=Decimal("1000.00"),
        total_deductible_capped_nok=Decimal("1000.00"),
        donors=(
            forening_service.DonorSummaryRow(
                donor_name="+SUM(A1:A2)",
                donor_id_masked="@HYPERLINK(1)",
                gift_count=1,
                total_given_nok=Decimal("1000.00"),
                qualifies=True,
                reportable_amount_nok=Decimal("1000.00"),
                deductible_capped_nok=Decimal("1000.00"),
                missing_identifier_warning=False,
            ),
        ),
    )
    csv_text = forening_export.render_gaveinnberetning_csv(evil_company, summary).decode(
        "utf-8-sig"
    )
    assert "'=CMD('calc')" in csv_text
    assert "'=1+1" in csv_text
    assert "'+SUM(A1:A2)" in csv_text
    assert "'@HYPERLINK(1)" in csv_text
