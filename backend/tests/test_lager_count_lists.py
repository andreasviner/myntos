"""Every stocktake keeps its count list (bokføringsforskriften § 6-1)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.core.error_messages_en import localize_text
from tests.conftest import join_company, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company


@pytest.fixture
def stock(client: TestClient) -> dict[str, Any]:
    """A company with ten cups at 50.00 in its warehouse."""
    org_id = register(client)["memberships"][0]["organization_id"]
    base = f"/api/v1/companies/{create_company(client, org_id)['id']}"

    def post(path: str, **body: object) -> dict[str, Any]:
        response = write(client, "POST", f"{base}{path}", json=body)
        assert response.status_code == 201, response.text
        return dict(response.json())

    warehouse = post("/lager/lagre", code="HOVED", name="Hovedlager", is_default=True)
    product = post("/produkter", name="Kopp", unit="stk", unit_price="100.00", cost_price="50.00")
    post(
        "/lager/bevegelser",
        warehouse_id=warehouse["id"],
        product_id=product["id"],
        movement_kind="mottak",
        quantity_delta="10.000",
        unit_cost="50.00",
        moved_on=f"{THIS_YEAR}-01-10",
    )
    return {"base": base, "post": post, "warehouse": warehouse, "product": product}


def _count(stock: dict[str, Any], quantity: str, **more: object) -> dict[str, Any]:
    item = {"product_id": stock["product"]["id"], "counted_qty": quantity}
    if "unit_cost_override" in more:
        item["unit_cost_override"] = more.pop("unit_cost_override")
    body = {
        "warehouse_id": stock["warehouse"]["id"],
        "counted_on": f"{THIS_YEAR}-01-31",
        "items": [item],
    }
    return dict(stock["post"]("/lager/varetelling", **(body | more)))


def test_a_count_where_everything_matched_is_kept(
    client: TestClient, stock: dict[str, Any]
) -> None:
    done = _count(stock, "10", reference="Kontroll januar", unit_cost_override="50.00")
    assert done["total_variance_value_nok"] == "0.00"
    assert done["lines"][0]["movement_id"] is None

    [saved] = client.get(f"{stock['base']}/lager/varetelling").json()
    assert saved["id"] == done["count_id"]
    assert (saved["counted_on"], saved["warehouse_name"], saved["reference"]) == (
        f"{THIS_YEAR}-01-31",
        "Hovedlager",
        "Kontroll januar",
    )
    assert saved["counted_by"]
    assert saved["counted_value_nok"] == "500.00"
    assert (saved["voucher_id"], saved["reversed"]) == (None, False)
    [line] = saved["lines"]
    assert (line["product_name"], line["unit"], line["counted_qty"]) == ("Kopp", "stk", "10.000")
    assert (line["unit_cost"], line["counted_value_nok"]) == ("50.00", "500.00")
    # The person repeated the cost Myntos had, so the method is still the method.
    assert line["valuation"] == "vektet_snitt"


def test_the_list_keeps_the_name_and_cost_of_the_day(
    client: TestClient, stock: dict[str, Any]
) -> None:
    _count(stock, "8", unit_cost_override="40.00")
    renamed = write(
        client,
        "PATCH",
        f"{stock['base']}/produkter/{stock['product']['id']}",
        json={"name": "Krus", "cost_price": "70.00"},
    )
    assert renamed.status_code == 200, renamed.text
    [saved] = client.get(f"{stock['base']}/lager/varetelling").json()
    [line] = saved["lines"]
    assert line["product_name"] == "Kopp"
    assert (line["book_qty"], line["counted_qty"]) == ("10.000", "8.000")
    assert (line["counted_value_nok"], line["valuation"]) == ("320.00", "oppgitt")


def test_a_reversed_count_says_so_and_the_year_filter_works(
    client: TestClient, stock: dict[str, Any]
) -> None:
    done = _count(stock, "9", post_to_ledger=True, confirm_ledger_reconciliation=True)
    assert done["voucher_id"] is not None
    stock["post"](f"/lager/varetelling/{done['voucher_id']}/reverser", reason="Talt feil hylle")
    url = f"{stock['base']}/lager/varetelling"
    [saved] = client.get(url, params={"aar": THIS_YEAR}).json()
    assert saved["reversed"] is True
    assert saved["voucher_no"] == done["voucher_no"]
    assert client.get(url, params={"aar": THIS_YEAR - 1}).json() == []


def test_a_refused_count_leaves_no_list(client: TestClient, stock: dict[str, Any]) -> None:
    refused = write(
        client,
        "POST",
        f"{stock['base']}/lager/varetelling",
        json={
            "warehouse_id": stock["warehouse"]["id"],
            "counted_on": f"{THIS_YEAR}-01-31",
            "post_to_ledger": True,
            "items": [{"product_id": stock["product"]["id"], "counted_qty": "9"}],
        },
    )
    assert refused.json()["code"] == "stocktake_reconciliation_confirmation_required"
    # Words and amounts for a person, in both languages.
    assert "fra 0,00 kr til 450,00 kr" in refused.json()["detail"]
    assert "confirm_ledger" not in refused.json()["detail"]
    english = localize_text(refused.json()["detail"], language="en")
    assert "from 0,00 NOK to 450,00 NOK" in english
    assert client.get(f"{stock['base']}/lager/varetelling").json() == []


def test_readers_see_their_own_company_only(client: TestClient, stock: dict[str, Any]) -> None:
    _count(stock, "10")
    cid = int(stock["base"].rsplit("/", 1)[1])
    join_company(client, cid, role="viewer", email="leser@example.no")
    assert len(client.get(f"{stock['base']}/lager/varetelling").json()) == 1

    client.cookies.clear()
    register(client, email="annen@example.no")
    assert client.get(f"{stock['base']}/lager/varetelling").status_code == 404
