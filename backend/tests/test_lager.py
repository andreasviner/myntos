"""Tests for Inventory, Purchasing & Logistics (lager og logistikk, #56).

Covers weighted-average and FIFO valuation, A4 Norwegian Innkjøpsordre and
Plukkliste PDF rendering, warehouse CRUD, stock settings & low-stock alerts,
purchase orders & goods receipt (varemottak), warehouse transfers, stocktaking
(varetelling) with balanced 1460/4300 posting and period-lock enforcement,
role permissions, and strict cross-company 404 isolation.
"""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from myntos.domain.lager import po_pdf
from myntos.domain.lager.models import MovementKind, StockMovement
from myntos.domain.lager.service import valuation_from_movements
from tests.conftest import join_company, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company


@pytest.fixture
def lager_client(client: TestClient) -> TestClient:
    """Return the standard test client (lager router is wired in router.py)."""
    return client


def _create_supplier(
    client: TestClient, cid: int, name: str = "Nordic Grossist AS"
) -> dict[str, object]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": name, "orgnr": "910000403"},
    )
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


def _create_product(
    client: TestClient,
    cid: int,
    *,
    name: str,
    unit_price: str = "500.00",
    cost_price: str = "200.00",
) -> dict[str, object]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={
            "name": name,
            "unit": "stk",
            "unit_price": unit_price,
            "cost_price": cost_price,
            "tax_code": "3",
        },
    )
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


# --- Pure unit tests: valuation & PDFs -----------------------------------------------


def test_weighted_average_and_fifo_valuation_exact_decimal() -> None:
    # Receive 10 @ 100.00 (= 1000), receive 10 @ 200.00 (= 2000), sell 12 units -> 8 left.
    movs = [
        StockMovement(
            movement_kind=MovementKind.MOTTAK.value,
            moved_on=date(THIS_YEAR, 1, 10),
            quantity_delta=Decimal("10.000"),
            unit_cost=Decimal("100.00"),
        ),
        StockMovement(
            movement_kind=MovementKind.MOTTAK.value,
            moved_on=date(THIS_YEAR, 1, 15),
            quantity_delta=Decimal("10.000"),
            unit_cost=Decimal("200.00"),
        ),
        StockMovement(
            movement_kind=MovementKind.UTTAK.value,
            moved_on=date(THIS_YEAR, 1, 20),
            quantity_delta=Decimal("-12.000"),
            unit_cost=Decimal("0.00"),
        ),
    ]

    wavg = valuation_from_movements(movs, method="vektet_snitt")
    # Weighted avg unit cost = 3000 / 20 = 150.00 -> 8 * 150 = 1200.00
    assert wavg.on_hand_qty == Decimal("8.000")
    assert wavg.unit_cost == Decimal("150.00")
    assert wavg.inventory_value_nok == Decimal("1200.00")

    fifo = valuation_from_movements(movs, method="fifo")
    # FIFO consumes all 10 @ 100 + 2 @ 200 -> 8 left @ 200.00 = 1600.00
    assert fifo.on_hand_qty == Decimal("8.000")
    assert fifo.unit_cost == Decimal("200.00")
    assert fifo.inventory_value_nok == Decimal("1600.00")


def test_po_and_pick_list_pdf_generation() -> None:
    po_bytes = po_pdf.render_purchase_order_pdf(
        po_pdf.PurchaseOrderPdfData(
            po_number=7,
            status="sendt",
            order_date=date(THIS_YEAR, 3, 10),
            expected_date=date(THIS_YEAR, 3, 20),
            currency="NOK",
            notes="Leveres til vareinngang bak bygget.",
            company_name="Fjord Handel AS",
            company_orgnr="910000403",
            company_address="Bryggen 1, 5003 Bergen",
            company_email="innkjop@fjordhandel.no",
            company_phone="55 00 11 22",
            supplier_name="Nordic Grossist AS",
            supplier_orgnr="930553506",
            supplier_address="Industriveien 8, 0665 Oslo",
            warehouse_code="HOVED",
            warehouse_name="Hovedlager Bergen",
            warehouse_address="Bryggen 1, 5003 Bergen",
            lines=(
                po_pdf.PurchaseOrderPdfLine(
                    line_no=1,
                    product_number="1001",
                    description="Kaffebønner 1 kg",
                    ordered_qty=Decimal("20.000"),
                    received_qty=Decimal("5.000"),
                    unit_price=Decimal("145.50"),
                    tax_code="1",
                    line_total=Decimal("2910.00"),
                ),
            ),
            net_total=Decimal("2910.00"),
        )
    )
    assert po_bytes.startswith(b"%PDF-1.4")
    po_text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(po_bytes)).pages)
    for fragment in (
        "INNKJØPSORDRE",
        "IO-7",
        "Fjord Handel AS",
        "Nordic Grossist AS",
        "Hovedlager Bergen",
        "Kaffebønner 1 kg",
        "2 910,00",
    ):
        assert fragment in po_text, f"missing {fragment!r}"

    pick_bytes = po_pdf.render_pick_list_pdf(
        po_pdf.PickListPdfData(
            company_name="Fjord Handel AS",
            company_orgnr="910000403",
            warehouse_code="HOVED",
            warehouse_name="Hovedlager Bergen",
            warehouse_address="Bryggen 1, 5003 Bergen",
            generated_on=date(THIS_YEAR, 3, 12),
            reference="Ordre #44",
            lines=(
                po_pdf.PickListPdfLine(
                    sku_location="A-02-1",
                    barcode="7038010012345",
                    product_number="1001",
                    product_name="Kaffebønner 1 kg",
                    unit="stk",
                    on_hand_qty=Decimal("15.000"),
                    pick_qty=Decimal("4.000"),
                ),
            ),
        )
    )
    assert pick_bytes.startswith(b"%PDF-1.4")
    pick_text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pick_bytes)).pages)
    for fragment in (
        "PLUKKLISTE",
        "Hovedlager Bergen",
        "A-02-1",
        "7038010012345",
        "Kaffebønner 1 kg",
    ):
        assert fragment in pick_text, f"missing {fragment!r}"


# --- Full HTTP API integration tests -------------------------------------------------


def test_lager_full_workflow_po_goods_receipt_transfers_stocktake_and_period_lock(
    lager_client: TestClient,
) -> None:
    session = register(lager_client, "lager@firma.no", full_name="Lager Sjef")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(lager_client, org_id, name="Lager Handel AS")
    cid = company["id"]

    supplier = _create_supplier(lager_client, cid)
    p1 = _create_product(
        lager_client, cid, name="Kaffekvern", unit_price="1200.00", cost_price="400.00"
    )
    p2 = _create_product(
        lager_client, cid, name="Filterpakke", unit_price="99.00", cost_price="25.00"
    )

    # 1. Create two warehouses (first auto-defaults to is_default=True).
    wh1_resp = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid}/lager/lagre",
        json={"code": "hoved", "name": "Hovedlager Oslo", "address": "Lagerveien 1"},
    )
    assert wh1_resp.status_code == 201, wh1_resp.text
    wh1 = wh1_resp.json()
    assert wh1["code"] == "HOVED"
    assert wh1["is_default"] is True

    # Duplicate warehouse code -> 409 duplicate_warehouse.
    dup_wh = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid}/lager/lagre",
        json={"code": "HOVED", "name": "Duplikat"},
    )
    assert dup_wh.status_code == 409
    assert dup_wh.json()["code"] == "duplicate_warehouse"

    wh2 = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid}/lager/lagre",
        json={"code": "BUTIKK", "name": "Butikklager Sentrum"},
    ).json()
    assert wh2["is_default"] is False

    # 2. Configure item settings (FIFO on p1 with reorder point 5, vektet_snitt on p2).
    set1 = write(
        lager_client,
        "PUT",
        f"/api/v1/companies/{cid}/lager/innstillinger/{p1['id']}",
        json={
            "track_stock": True,
            "valuation_method": "fifo",
            "reorder_point": "5.000",
            "barcode": "7031234567890",
            "sku_location": "B-01",
        },
    )
    assert set1.status_code == 200, set1.text
    assert set1.json()["valuation_method"] == "fifo"

    # Before receipt, p1 is at 0 <= 5 so low_stock_only surfaces it!
    low_before = lager_client.get(
        f"/api/v1/companies/{cid}/lager/oversikt?low_stock_only=true"
    ).json()
    assert low_before["low_stock_count"] == 1
    assert low_before["rows"][0]["product_id"] == p1["id"]
    assert low_before["rows"][0]["below_reorder"] is True

    # 3. Create Purchase Order -> mark sendt -> partial + full goods receipt (varemottak).
    po_resp = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid}/lager/innkjopsordrer",
        json={
            "supplier_id": supplier["id"],
            "warehouse_id": wh1["id"],
            "order_date": f"{THIS_YEAR}-02-01",
            "expected_date": f"{THIS_YEAR}-02-10",
            "notes": "Haster",
            "lines": [
                {
                    "product_id": p1["id"],
                    "description": "Kaffekvern pro",
                    "ordered_qty": "10.000",
                    "unit_price": "400.00",
                    "tax_code": "1",
                },
                {
                    "product_id": p2["id"],
                    "description": "Filterpakke 100 stk",
                    "ordered_qty": "20.000",
                    "unit_price": "25.00",
                    "tax_code": "1",
                },
            ],
        },
    )
    assert po_resp.status_code == 201, po_resp.text
    po = po_resp.json()
    assert po["po_number"] == 1
    assert po["status"] == "utkast"
    assert po["net_total"] == "4500.00"
    line1_id = po["lines"][0]["id"]
    line2_id = po["lines"][1]["id"]

    sent = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid}/lager/innkjopsordrer/{po['id']}/status",
        json={"status": "sendt"},
    )
    assert sent.status_code == 200
    assert sent.json()["status"] == "sendt"

    # Cannot delete warehouse used by PO -> 409 warehouse_in_use.
    del_used = write(lager_client, "DELETE", f"/api/v1/companies/{cid}/lager/lagre/{wh1['id']}")
    assert del_used.status_code == 409
    assert del_used.json()["code"] == "warehouse_in_use"

    # Partial receipt of 6 units of p1 @ 400.00.
    rec1 = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid}/lager/innkjopsordrer/{po['id']}/mottak",
        json={
            "received_on": f"{THIS_YEAR}-02-05",
            "reference": "Følgeseddel 1",
            "batch_number": "BATCH-A",
            "lines": [{"line_id": line1_id, "receive_qty": "6.000"}],
        },
    )
    assert rec1.status_code == 201, rec1.text
    assert rec1.json()["purchase_order"]["status"] == "delvis_mottatt"
    assert len(rec1.json()["movements"]) == 1
    assert rec1.json()["movements"][0]["movement_kind"] == "mottak"

    # Receive remaining 4 units of p1 @ 500.00 (cost override!) + all 20 of p2 @ 25.00.
    rec2 = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid}/lager/innkjopsordrer/{po['id']}/mottak",
        json={
            "received_on": f"{THIS_YEAR}-02-08",
            "lines": [
                {"line_id": line1_id, "receive_qty": "4.000", "unit_cost": "500.00"},
                {"line_id": line2_id, "receive_qty": "20.000"},
            ],
        },
    )
    assert rec2.status_code == 201, rec2.text
    assert rec2.json()["purchase_order"]["status"] == "mottatt"

    # PO PDF and Plukkliste PDF both return valid application/pdf bytes.
    po_pdf_resp = lager_client.get(f"/api/v1/companies/{cid}/lager/innkjopsordrer/{po['id']}/pdf")
    assert po_pdf_resp.status_code == 200
    assert po_pdf_resp.headers["content-type"] == "application/pdf"
    assert po_pdf_resp.content.startswith(b"%PDF-1.4")

    pick_pdf_resp = lager_client.get(
        f"/api/v1/companies/{cid}/lager/lagre/{wh1['id']}/plukkliste/pdf?reference=Plukk-1"
    )
    assert pick_pdf_resp.status_code == 200
    assert pick_pdf_resp.headers["content-type"] == "application/pdf"
    assert pick_pdf_resp.content.startswith(b"%PDF-1.4")

    # 4. Transfer 3 units of p1 from HOVED -> BUTIKK.
    tr = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid}/lager/overforing",
        json={
            "from_warehouse_id": wh1["id"],
            "to_warehouse_id": wh2["id"],
            "product_id": p1["id"],
            "quantity": "3.000",
            "moved_on": f"{THIS_YEAR}-02-12",
        },
    )
    assert tr.status_code == 201, tr.text
    assert tr.json()["outgoing"]["quantity_delta"] == "-3.000"
    assert tr.json()["incoming"]["quantity_delta"] == "3.000"

    # Over-transfer refused with 409 insufficient_stock.
    bad_tr = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid}/lager/overforing",
        json={
            "from_warehouse_id": wh2["id"],
            "to_warehouse_id": wh1["id"],
            "product_id": p1["id"],
            "quantity": "99.000",
            "moved_on": f"{THIS_YEAR}-02-13",
        },
    )
    assert bad_tr.status_code == 409
    assert bad_tr.json()["code"] == "insufficient_stock"

    # Live overview on HOVED: p1 has 7 left under FIFO (3*400 + 4*500 = 3200), p2 20*25 = 500.
    ov = lager_client.get(f"/api/v1/companies/{cid}/lager/oversikt?warehouse_id={wh1['id']}").json()
    assert ov["total_inventory_value_nok"] == "3700.00"
    by_prod = {row["product_id"]: row for row in ov["rows"]}
    assert by_prod[p1["id"]]["on_hand_qty"] == "7.000"
    assert by_prod[p1["id"]]["inventory_value_nok"] == "3200.00"

    # 5. Stocktake on HOVED with shrinkage on p2 (16 vs 20 -> -4 * 25 = -100.00)
    # and post_to_ledger=True -> reconciles 1460 from 0.00 to total company stock value
    # (wh1: p1 3200 + p2 400 = 3600; wh2: p1 3*400 = 1200 -> total 4800.00). Because
    # ledger_delta (+4800) differs from counted variance (-100), explicit confirmation
    # is required first!
    st_unconfirmed = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh1["id"],
            "counted_on": f"{THIS_YEAR}-02-28",
            "reference": "Månedstelling februar",
            "post_to_ledger": True,
            "items": [{"product_id": p2["id"], "counted_qty": "16.000"}],
        },
    )
    assert st_unconfirmed.status_code == 409, st_unconfirmed.text
    assert st_unconfirmed.json()["code"] == "stocktake_reconciliation_confirmation_required"

    st_resp = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh1["id"],
            "counted_on": f"{THIS_YEAR}-02-28",
            "reference": "Månedstelling februar",
            "post_to_ledger": True,
            "confirm_ledger_reconciliation": True,
            "items": [{"product_id": p2["id"], "counted_qty": "16.000"}],
        },
    )
    assert st_resp.status_code == 201, st_resp.text
    st = st_resp.json()
    assert st["posted_to_ledger"] is True
    assert st["journal_id"] == "LAGER"
    assert st["voucher_id"] is not None
    assert st["total_variance_value_nok"] == "-100.00"
    assert st["lines"][0]["variance_qty"] == "-4.000"

    # Verify the posted 1460/4300 voucher matches the company's live inventory value!
    ov_after = lager_client.get(f"/api/v1/companies/{cid}/lager/oversikt").json()
    assert ov_after["total_inventory_value_nok"] == "4800.00"
    tb = lager_client.get(
        f"/api/v1/companies/{cid}/regnskap/saldobalanse?fra={THIS_YEAR}-01-01&til={THIS_YEAR}-12-31"
    ).json()
    assert tb["totals"]["balanced"] is True
    acct_rows = {row["account_number"]: row for row in tb["rows"]}
    assert acct_rows["1460"]["closing_balance"] == "4800.00"
    assert acct_rows["4300"]["period_credit"] == "4800.00"

    # A follow-up shrinkage count (p2: 12 vs 16 -> -100.00) posts Dr 4300 / Cr 1460 for 100.00,
    # keeping 1460 aligned at 4700.00.
    st2_resp = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh1["id"],
            "counted_on": f"{THIS_YEAR}-02-28",
            "reference": "Kontrolltelling februar",
            "post_to_ledger": True,
            "items": [{"product_id": p2["id"], "counted_qty": "12.000"}],
        },
    )
    assert st2_resp.status_code == 201, st2_resp.text
    tb2 = lager_client.get(
        f"/api/v1/companies/{cid}/regnskap/saldobalanse?fra={THIS_YEAR}-01-01&til={THIS_YEAR}-12-31"
    ).json()
    acct_rows2 = {row["account_number"]: row for row in tb2["rows"]}
    assert acct_rows2["4300"]["period_debit"] == "100.00"
    assert acct_rows2["1460"]["period_credit"] == "100.00"
    assert acct_rows2["1460"]["closing_balance"] == "4700.00"

    # 6. Lock February and verify period-lock refuses another ledger-posted stocktake in February!
    lock_resp = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": THIS_YEAR, "maaned": 2, "notat": "Lukket februar"},
    )
    assert lock_resp.status_code == 200, lock_resp.text

    blocked_st = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh1["id"],
            "counted_on": f"{THIS_YEAR}-02-28",
            "post_to_ledger": True,
            "items": [{"product_id": p2["id"], "counted_qty": "15.000"}],
        },
    )
    assert blocked_st.status_code == 409
    assert blocked_st.json()["code"] == "period_locked"


def test_lager_cross_company_isolation_and_viewer_permissions(lager_client: TestClient) -> None:
    s1 = register(lager_client, "lager_a@firma.no", full_name="Eier A")
    cid_a = create_company(lager_client, s1["memberships"][0]["organization_id"], name="Selskap A")[
        "id"
    ]
    wh_a = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid_a}/lager/lagre",
        json={"code": "A1", "name": "Lager A"},
    ).json()
    sup_a = _create_supplier(lager_client, cid_a, "Lev A")
    prod_a = _create_product(lager_client, cid_a, name="Vare A")
    po_a = write(
        lager_client,
        "POST",
        f"/api/v1/companies/{cid_a}/lager/innkjopsordrer",
        json={
            "supplier_id": sup_a["id"],
            "warehouse_id": wh_a["id"],
            "order_date": f"{THIS_YEAR}-03-01",
            "lines": [
                {
                    "product_id": prod_a["id"],
                    "description": "Vare A",
                    "ordered_qty": "2",
                    "unit_price": "100.00",
                }
            ],
        },
    ).json()

    # Viewer on Company A may read, cannot write (403).
    join_company(lager_client, cid_a, email="leser_lager@firma.no", role="viewer")
    assert lager_client.get(f"/api/v1/companies/{cid_a}/lager/oversikt").status_code == 200
    assert (
        write(
            lager_client,
            "POST",
            f"/api/v1/companies/{cid_a}/lager/lagre",
            json={"code": "NO", "name": "Nektet"},
        ).status_code
        == 403
    )

    # Second completely separate organization / company B.
    s2 = register(lager_client, "lager_b@firma.no", full_name="Eier B")
    cid_b = create_company(lager_client, s2["memberships"][0]["organization_id"], name="Selskap B")[
        "id"
    ]

    # Every sub-resource belonging to Company A returns 404 when accessed under Company B!
    assert (
        write(
            lager_client,
            "PATCH",
            f"/api/v1/companies/{cid_b}/lager/lagre/{wh_a['id']}",
            json={"name": "Stjålet"},
        ).status_code
        == 404
    )
    assert (
        write(
            lager_client,
            "PUT",
            f"/api/v1/companies/{cid_b}/lager/innstillinger/{prod_a['id']}",
            json={"reorder_point": "1"},
        ).status_code
        == 404
    )
    assert (
        lager_client.get(f"/api/v1/companies/{cid_b}/lager/innkjopsordrer/{po_a['id']}").status_code
        == 404
    )
    assert (
        lager_client.get(
            f"/api/v1/companies/{cid_b}/lager/innkjopsordrer/{po_a['id']}/pdf"
        ).status_code
        == 404
    )
    assert (
        lager_client.get(
            f"/api/v1/companies/{cid_b}/lager/lagre/{wh_a['id']}/plukkliste/pdf"
        ).status_code
        == 404
    )
    assert (
        write(
            lager_client,
            "POST",
            f"/api/v1/companies/{cid_b}/lager/innkjopsordrer",
            json={
                "supplier_id": sup_a["id"],
                "warehouse_id": wh_a["id"],
                "order_date": f"{THIS_YEAR}-03-01",
                "lines": [{"description": "Cross", "ordered_qty": "1", "unit_price": "10.00"}],
            },
        ).status_code
        == 404
    )
