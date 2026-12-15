"""Extracted MVA & dimension fixture helpers for sibling-company boundary tests."""

from __future__ import annotations

from collections.abc import Callable

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from tests.conftest import write

THIS_YEAR = utc_now().year


def a_code6_reclassification(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A code-6 pre-registration turnover reclassification in the sibling's books."""
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mva/omsetning-kode6",
        json={
            "occurred_on": f"{THIS_YEAR}-03-14",
            "amount": "10000.00",
            "description": "Omsetning før mva-registrering",
        },
    )
    assert response.status_code == 201, response.text
    reclassification_id = int(response.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/mva/omposteringer", params={"aar": THIS_YEAR}
        )
        assert owner.status_code == 200, owner.text
        assert reclassification_id in {
            item["id"] for item in owner.json()["code6_reclassifications"]
        }

    return reclassification_id, readable


def a_term_transfer(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A VAT termin transfer in the sibling's books, which a reversal would undo."""
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mva/terminflytting",
        json={
            "from_date": f"{THIS_YEAR}-05-15",
            "to_date": f"{THIS_YEAR}-04-30",
            "tax_code": "3",
            "basis": "5000.00",
            "description": "Flytter mva til riktig termin",
        },
    )
    assert response.status_code == 201, response.text
    transfer_id = int(response.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/mva/omposteringer", params={"aar": THIS_YEAR}
        )
        assert owner.status_code == 200, owner.text
        assert transfer_id in {item["id"] for item in owner.json()["term_transfers"]}

    return transfer_id, readable


def a_retroactive_claim(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A § 8-6 tilbakegående avgiftsoppgjør voucher in the sibling's books."""
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mva/registrering/tilbakegaaende",
        json={
            "occurred_on": f"{THIS_YEAR}-04-15",
            "description": "Tilbakegående mva for oppstartsutstyr",
            "items": [
                {
                    "account_number": "6500",
                    "tax_code": "1",
                    "vat_amount": "1000.00",
                    "description": "Verktøy før registrering",
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    retroactive_id = int(response.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/mva/registrering")
        assert owner.status_code == 200, owner.text
        assert retroactive_id in {item["id"] for item in owner.json()["retroactive_claims"]}

    return retroactive_id, readable


def a_dimension(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A dimension the other company sorts its books by, with nothing posted to it."""
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/dimensjoner",
        json={"code": "HEMMELIG", "description": "Hemmelig dimensjon"},
    )
    assert response.status_code == 201, response.text
    dimension_id = int(next(item for item in response.json() if item["code"] == "HEMMELIG")["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/dimensjoner")
        assert owner.status_code == 200, owner.text
        assert dimension_id in {item["id"] for item in owner.json()}

    return dimension_id, readable
