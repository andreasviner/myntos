"""Sibling-company boundary helpers for securities (verdipapirer), VERD events, and transfers."""

from __future__ import annotations

from collections.abc import Callable

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from tests.conftest import write

CUSTOMER_ORGNR = "915933149"
THIS_YEAR = utc_now().year


def a_security(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An owned security belonging to the other client."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "Hemmelig Aksje AS",
            "orgnr": CUSTOMER_ORGNR,
            "quantity": "100",
            "acquisition_cost": "50000.00",
        },
    )
    assert made.status_code == 201, made.text
    sec_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/verdipapirer")
        assert owner.status_code == 200, owner.text
        assert sec_id in {item["id"] for item in owner.json()["securities"]}

    return sec_id, readable


def a_formue_valuation(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A tax-wealth (formue) valuation belonging to the other client."""
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/verdipapirer/formue",
        json={
            "tax_year": 2025,
            "asset_kind": "eiendom",
            "label": "Hemmelig Næringseiendom",
            "kommune_nr": "0301",
            "gnr_bnr": "10/20",
            "book_value": "1000000.00",
            "formue_value": "1500000.00",
        },
    )
    assert made.status_code == 201, made.text
    val_id = int(made.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/verdipapirer/formue", params={"tax_year": 2025}
        )
        assert owner.status_code == 200, owner.text
        assert val_id in {item["id"] for item in owner.json()["valuations"]}

    return val_id, readable


def a_security_event(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A posted VERD security purchase event belonging to the other client."""
    sec_id, _ = a_security(client, company_id)
    bought = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/verdipapirer/{sec_id}/kjop",
        json={
            "event_date": f"{THIS_YEAR}-02-15",
            "quantity": "10",
            "gross_amount": "5000.00",
            "fee_amount": "49.00",
        },
    )
    assert bought.status_code == 201, bought.text
    event_id = int(bought.json()["event"]["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/verdipapirer")
        assert owner.status_code == 200, owner.text
        events = [ev["id"] for s in owner.json()["securities"] for ev in s.get("transactions", [])]
        assert event_id in events

    return event_id, readable


def a_verdipapir_transfer(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A posted 1920 -> 1960 VERD inter-account transfer belonging to the other client."""
    added = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={
            "account": "Nordnet-998877",
            "label": "Hemmelig Nordnet",
            "account_kind": "aksjemegler",
            "currency": "NOK",
        },
    )
    assert added.status_code == 201, added.text
    gl_acc = next(
        b["ledger_account_number"]
        for b in added.json()["bank_accounts"]
        if b["account_kind"] == "aksjemegler"
    )
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/verdipapirer/overforing",
        json={
            "occurred_on": f"{THIS_YEAR}-02-10",
            "from_account": "1920",
            "to_account": gl_acc,
            "amount": "25000.00",
            "description": "Overføring til Nordnet",
        },
    )
    assert posted.status_code == 201, posted.text
    voucher_id = int(posted.json()["voucher_id"])

    def readable() -> None:
        ov = client.get(
            f"/api/v1/companies/{company_id}/verdipapirer/oversikt",
            params={"aar": THIS_YEAR},
        )
        assert ov.status_code == 200, ov.text
        assert voucher_id in {tr["voucher_id"] for tr in ov.json()["recent_transfers"]}

    return voucher_id, readable
