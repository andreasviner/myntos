"""Products register (produktregister) API and domain tests."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import join_company, register, write
from tests.test_faktura_api import make_company


def _setup_company(client: TestClient, *, vat_registered: bool = True) -> dict[str, object]:
    session = register(client, email="produkter@example.com")
    org_id = session["memberships"][0]["organization_id"]
    return make_company(client, org_id, vat_registered=vat_registered)


def test_product_crud_auto_numbering_and_unit_codes(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]

    first = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={
            "name": "Konsulenttime",
            "description": "Senior rådgivning",
            "unit": "time",
            "unit_price": "1500.00",
            "cost_price": "650.00",
            "tax_code": "3",
        },
    )
    assert first.status_code == 201, first.text
    p1 = first.json()
    assert p1["product_number"] == "1001"
    assert p1["unit"] == "time"
    assert p1["unit_code"] == "HUR"
    assert p1["unit_price"] == "1500.00"
    assert p1["cost_price"] == "650.00"
    assert p1["tax_code"] == "3"
    assert p1["sales_account_number"] == "3000"
    assert p1["active"] is True

    second = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={
            "name": "Månedlig drift",
            "unit": "mnd",
            "unit_price": "4900.00",
            "tax_code": "3",
            "sales_account_number": "3100",
        },
    )
    assert second.status_code == 201, second.text
    p2 = second.json()
    assert p2["product_number"] == "1002"
    assert p2["unit_code"] == "MON"
    assert p2["sales_account_number"] == "3100"

    custom = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={
            "product_number": "KM-01",
            "name": "Kjøregodtgjørelse",
            "unit": "km",
            "unit_price": "5.00",
            "tax_code": "5",
        },
    )
    assert custom.status_code == 201, custom.text
    assert custom.json()["unit_code"] == "KMT"
    assert custom.json()["sales_account_number"] == "3100"

    # Duplicate product_number in same company -> 409 duplicate_product.
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={"product_number": "KM-01", "name": "Duplikat", "unit_price": "10.00"},
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == "duplicate_product"

    # Partial update + soft deactivate.
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/produkter/{p2['id']}",
        json={"unit_price": "5200.00", "active": False},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["unit_price"] == "5200.00"
    assert patched.json()["active"] is False
    assert patched.json()["name"] == "Månedlig drift"

    # Active-only filter and search.
    all_items = client.get(f"/api/v1/companies/{cid}/produkter").json()
    assert len(all_items) == 3
    active_items = client.get(f"/api/v1/companies/{cid}/produkter?active_only=true").json()
    assert len(active_items) == 2
    assert all(item["active"] for item in active_items)

    searched = client.get(f"/api/v1/companies/{cid}/produkter?sok=rådgivning").json()
    assert [item["id"] for item in searched] == [p1["id"]]

    # Clean delete returns 204.
    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/produkter/{p1['id']}")
    assert deleted.status_code == 204
    remaining = client.get(f"/api/v1/companies/{cid}/produkter").json()
    assert all(item["id"] != p1["id"] for item in remaining)


def test_product_validation_rejects_bad_price_tax_code_and_non_income_account(
    client: TestClient,
) -> None:
    company = _setup_company(client)
    cid = company["id"]

    # Sub-øre precision refused.
    sub_ore = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={"name": "Sub-øre", "unit_price": "10.005"},
    )
    assert sub_ore.status_code == 422
    assert sub_ore.json()["code"] == "invalid_product"

    # Input VAT code ("1") cannot be used on sales products.
    bad_tax = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={"name": "Feil mva", "unit_price": "100.00", "tax_code": "1"},
    )
    assert bad_tax.status_code == 422
    assert bad_tax.json()["code"] == "invalid_product"

    # Balance/bank account (1920) is not an income account.
    bad_account = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={"name": "Feil konto", "unit_price": "100.00", "sales_account_number": "1920"},
    )
    assert bad_account.status_code == 422
    assert bad_account.json()["code"] == "invalid_product"


def test_product_permissions_and_company_isolation(client: TestClient) -> None:
    session = register(client, email="owner-prod@example.com")
    org_id = session["memberships"][0]["organization_id"]
    company_a = make_company(client, org_id, orgnr="910000004", name="Selskap A AS")
    company_b = make_company(client, org_id, orgnr="910000012", name="Selskap B AS")

    # Both companies can use product_number "1001" independently.
    pa = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a['id']}/produkter",
        json={"product_number": "1001", "name": "Produkt A", "unit_price": "100.00"},
    )
    pb = write(
        client,
        "POST",
        f"/api/v1/companies/{company_b['id']}/produkter",
        json={"product_number": "1001", "name": "Produkt B", "unit_price": "200.00"},
    )
    assert pa.status_code == 201 and pb.status_code == 201

    # Sibling company cannot edit or delete company_a's product.
    cross_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company_b['id']}/produkter/{pa.json()['id']}",
        json={"name": "Kuppet"},
    )
    assert cross_patch.status_code == 404
    assert cross_patch.json()["code"] == "product_not_found"

    # Viewer can read products but cannot create, update, or delete.
    join_company(client, company_a["id"], email="viewer-prod@example.com", role="viewer")
    viewer_list = client.get(f"/api/v1/companies/{company_a['id']}/produkter")
    assert viewer_list.status_code == 200
    assert len(viewer_list.json()) == 1

    viewer_create = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a['id']}/produkter",
        json={"name": "Ikke lov", "unit_price": "50.00"},
    )
    assert viewer_create.status_code == 403


def test_delete_product_refused_with_409_when_stock_movements_exist(
    client: TestClient,
) -> None:
    """Item 7: deleting a product with stock history returns 409 and preserves movements."""
    from datetime import date

    company = _setup_company(client)
    cid = company["id"]

    p_with_stock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={"name": "Kaffemaskin", "unit_price": "3000.00", "cost_price": "1500.00"},
    ).json()
    p_unused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/produkter",
        json={"name": "Engangsvare", "unit_price": "100.00"},
    ).json()

    wh = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/lagre",
        json={"code": "HOVED", "name": "Hovedlager", "is_default": True},
    )
    assert wh.status_code == 201, wh.text

    mov = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/bevegelser",
        json={
            "warehouse_id": wh.json()["id"],
            "product_id": p_with_stock["id"],
            "movement_kind": "mottak",
            "quantity_delta": "5.000",
            "unit_cost": "1500.00",
            "moved_on": date.today().isoformat(),
            "reference": "Startbeholdning",
        },
    )
    assert mov.status_code == 201, mov.text

    # Deleting a product with stock history is refused with 409 product_has_stock_movements.
    blocked = write(client, "DELETE", f"/api/v1/companies/{cid}/produkter/{p_with_stock['id']}")
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "product_has_stock_movements"
    assert "Deaktiver produktet i stedet" in blocked.json()["detail"]

    # Stock movement history remains intact.
    movements = client.get(
        f"/api/v1/companies/{cid}/lager/bevegelser?product_id={p_with_stock['id']}"
    ).json()
    assert len(movements) == 1
    assert movements[0]["id"] == mov.json()["id"]

    # Deactivating works cleanly as the recommended alternative.
    deactivated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/produkter/{p_with_stock['id']}",
        json={"active": False},
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["active"] is False

    # Deleting a product without stock movements still succeeds with 204.
    ok_delete = write(client, "DELETE", f"/api/v1/companies/{cid}/produkter/{p_unused['id']}")
    assert ok_delete.status_code == 204
