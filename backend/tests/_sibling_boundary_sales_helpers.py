"""Sales/recurring fixture builders extracted from ``test_sibling_company_boundary.py``."""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Callable

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from myntos.db.session import get_session
from tests.conftest import insert_incoming_ehf, insert_incoming_mail, write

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


def an_incoming_invoice(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A supplier's EHF invoice received into the sibling's inbox."""
    incoming_id = insert_incoming_ehf(client, company_id)

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/peppol/innkommende/{incoming_id}")
        assert owner.status_code == 200, owner.text

    return incoming_id, readable


def an_incoming_attachment_index(
    client: TestClient, company_id: int
) -> tuple[int, Callable[[], None]]:
    del client, company_id
    return 0, lambda: None


def an_incoming_mail(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An emailed supplier PDF received into the sibling's @myntos.no inbox."""
    mail_id = insert_incoming_mail(client, company_id)

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/mottak/epost/{mail_id}")
        assert owner.status_code == 200, owner.text

    return mail_id, readable


def a_peppol_transmission(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """An uncertain Peppol EHF transmission belonging to the sibling company."""
    from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
    from myntos.domain.peppol.models import PeppolTransmission, TransmissionStatus

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def insert() -> tuple[int, int]:
        sessions = override()
        session = await sessions.__anext__()
        now = utc_now()
        doc = SalesDocument(
            company_id=company_id,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTSTEDT,
            document_number=99000 + int(uuid.uuid4().int % 9000),
            issue_date=now.date(),
            due_date=now.date(),
            delivery_date=now.date(),
            seller_name="Sibling AS",
            seller_orgnr="910000001",
            buyer_name="Kunde AS",
            buyer_orgnr=CUSTOMER_ORGNR,
            issued_at=now,
        )
        session.add(doc)
        await session.flush()
        tx = PeppolTransmission(
            company_id=company_id,
            document_pk=doc.id,
            remote_document_id=f"uncertain-{doc.id}-{uuid.uuid4().hex[:8]}",
            recipient=f"0192:{CUSTOMER_ORGNR}",
            status=TransmissionStatus.PENDING,
            failure_category="send_uncertain",
            failure_message="Usikker levering",
            sent_at=now,
        )
        session.add(tx)
        await session.flush()
        tx_id = int(tx.id)
        doc_id = int(doc.id)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()
        return tx_id, doc_id

    portal = client.portal
    assert portal is not None, "a_peppol_transmission needs the client inside its with-block"
    tx_id, doc_id = portal.call(insert)

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/faktura/{doc_id}/forsendelse")
        assert owner.status_code == 200, owner.text
        assert owner.json()["id"] == tx_id

    return tx_id, readable
