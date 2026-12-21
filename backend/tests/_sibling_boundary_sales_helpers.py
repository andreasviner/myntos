"""Sales/recurring fixture builders extracted from ``test_sibling_company_boundary.py``."""

from __future__ import annotations

from collections.abc import Callable

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from tests.conftest import write

CUSTOMER_ORGNR = "915933149"
THIS_YEAR = utc_now().year


def a_product(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A product in the sibling company's product register."""
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/produkter",
        json={
            "name": "Hemmelig konsulenttime",
            "unit": "time",
            "unit_price": "1500.00",
            "tax_code": "3",
        },
    )
    assert created.status_code == 201, created.text
    product_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/produkter")
        assert owner.status_code == 200, owner.text
        assert any(item["id"] == product_id for item in owner.json())

    return product_id, readable


def a_recurring_invoice(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A recurring invoice template belonging to the sibling company."""
    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "party_type": "kunde",
            "name": "Hemmelig Abonnent AS",
            "orgnr": CUSTOMER_ORGNR,
        },
    )
    assert customer.status_code == 201, customer.text
    party_id = int(customer.json()["id"])

    setup = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@example.no",
            "recurring_default_channel": "auto",
            "complete_recurring_setup": True,
        },
    )
    assert setup.status_code == 200, setup.text

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/faste-fakturaer",
        json={
            "party_id": party_id,
            "title": "Månedlig driftsavtale",
            "interval": "maanedlig",
            "next_issue_date": f"{THIS_YEAR}-05-01",
            "lines": [
                {
                    "description": "Fast driftsavtale",
                    "quantity": "1",
                    "unit_code": "MON",
                    "unit_price": "5000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    recurring_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/faste-fakturaer")
        assert owner.status_code == 200, owner.text
        assert any(item["id"] == recurring_id for item in owner.json())

    return recurring_id, readable
