"""Supplier invoice, prepayment, and credit-note offset builders for sibling boundary tests."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from tests.conftest import write

THIS_YEAR = utc_now().year


def a_supplier_invoice(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An unpaid supplier invoice belonging to the sibling company."""
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": "Hemmelig Leverandør AS"},
    )
    assert supplier.status_code == 201, supplier.text
    party_id = int(supplier.json()["id"])

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer",
        json={
            "party_id": party_id,
            "invoice_number": f"LEV-{company_id}-{uuid.uuid4().hex[:6]}",
            "invoice_date": f"{THIS_YEAR}-03-10",
            "due_date": f"{THIS_YEAR}-03-24",
            "lines": [{"type_code": "varekjop", "gross_amount": "1250.00"}],
        },
    )
    assert created.status_code == 201, created.text
    supplier_invoice_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/leverandorfakturaer/{supplier_invoice_id}"
        )
        assert owner.status_code == 200, owner.text

    return supplier_invoice_id, readable


def a_supplier_credit_note(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An open supplier credit note belonging to the sibling company."""
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": "Hemmelig Kreditnotaleverandør AS"},
    )
    assert supplier.status_code == 201, supplier.text
    party_id = int(supplier.json()["id"])

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer",
        json={
            "party_id": party_id,
            "invoice_number": f"KN-{company_id}-{uuid.uuid4().hex[:6]}",
            "invoice_date": f"{THIS_YEAR}-03-11",
            "due_date": f"{THIS_YEAR}-03-25",
            "is_credit_note": True,
            "lines": [{"type_code": "varekjop", "gross_amount": "500.00"}],
        },
    )
    assert created.status_code == 201, created.text
    credit_note_id = int(created.json()["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/leverandorfakturaer/{credit_note_id}/avregninger"
        )
        assert owner.status_code == 200, owner.text

    return credit_note_id, readable


def a_credit_note_application(
    client: TestClient, company_id: int
) -> tuple[int, Callable[[], None]]:
    """A posted supplier credit-note offset application belonging to the sibling company."""
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": "Hemmelig Offsetleverandør AS"},
    )
    assert supplier.status_code == 201, supplier.text
    party_id = int(supplier.json()["id"])

    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer",
        json={
            "party_id": party_id,
            "invoice_number": f"OFF-INV-{company_id}-{uuid.uuid4().hex[:6]}",
            "invoice_date": f"{THIS_YEAR}-03-10",
            "due_date": f"{THIS_YEAR}-03-24",
            "lines": [{"type_code": "varekjop", "gross_amount": "2000.00"}],
        },
    )
    assert inv.status_code == 201, inv.text
    invoice_id = int(inv.json()["id"])

    cn = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer",
        json={
            "party_id": party_id,
            "invoice_number": f"OFF-KN-{company_id}-{uuid.uuid4().hex[:6]}",
            "invoice_date": f"{THIS_YEAR}-03-11",
            "due_date": f"{THIS_YEAR}-03-25",
            "is_credit_note": True,
            "lines": [{"type_code": "varekjop", "gross_amount": "600.00"}],
        },
    )
    assert cn.status_code == 201, cn.text
    credit_note_id = int(cn.json()["id"])

    applied = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer/{credit_note_id}/avregn",
        json={
            "supplier_invoice_id": invoice_id,
            "applied_amount": "600.00",
            "applied_date": f"{THIS_YEAR}-03-12",
        },
    )
    assert applied.status_code == 201, applied.text
    application_id = int(applied.json()["application"]["id"])

    def readable() -> None:
        owner = client.get(
            f"/api/v1/companies/{company_id}/leverandorfakturaer/{credit_note_id}/avregninger"
        )
        assert owner.status_code == 200, owner.text
        assert any(item["id"] == application_id for item in owner.json()["items"])

    return application_id, readable


def a_prepayment_application(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A prepayment application against a supplier invoice belonging to the sibling company."""
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": "Hemmelig Avregningsleverandør AS"},
    )
    assert supplier.status_code == 201, supplier.text
    party_id = int(supplier.json()["id"])

    prep = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfaktura/forskudd",
        json={
            "party_id": party_id,
            "payment_date": f"{THIS_YEAR}-03-05",
            "amount": "5000.00",
            "prepayment_account_code": "1480",
        },
    )
    assert prep.status_code == 201, prep.text
    prepayment_id = int(prep.json()["id"])

    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer",
        json={
            "party_id": party_id,
            "invoice_number": f"FORSK-{company_id}-{uuid.uuid4().hex[:6]}",
            "invoice_date": f"{THIS_YEAR}-03-10",
            "due_date": f"{THIS_YEAR}-03-24",
            "lines": [{"type_code": "varekjop", "gross_amount": "2500.00"}],
        },
    )
    assert inv.status_code == 201, inv.text
    invoice_id = int(inv.json()["id"])

    applied = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfaktura/forskudd/{prepayment_id}/avregn",
        json={
            "supplier_invoice_id": invoice_id,
            "amount": "1500.00",
            "applied_date": f"{THIS_YEAR}-03-12",
        },
    )
    assert applied.status_code == 201, applied.text
    application_id = int(applied.json()["applications"][0]["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/leverandorfaktura/forskudd")
        assert owner.status_code == 200, owner.text
        app_ids = {
            app["id"] for item in owner.json()["items"] for app in item.get("applications", [])
        }
        assert application_id in app_ids

    return application_id, readable
