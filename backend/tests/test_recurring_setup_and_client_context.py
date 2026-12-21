"""Tests for recurring-invoice setup routes/gating and zero-PII client context."""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient

from myntos.core.client_context import (
    normalize_client_source,
    resolve_request_client_from_headers,
)
from tests.conftest import agent_header, register, write
from tests.test_cashflow_api import create_company
from tests.test_faktura_api import signed_in_company


def test_client_source_detection_recognizes_explicit_header_and_mobile_ua() -> None:
    assert resolve_request_client_from_headers({}) == "web"
    assert (
        resolve_request_client_from_headers(
            {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X) Chrome/131.0"}
        )
        == "web"
    )
    assert resolve_request_client_from_headers({"User-Agent": "MyntosMobile/1.0 (iOS)"}) == "app"
    assert (
        resolve_request_client_from_headers({"User-Agent": "MyntosMobile/1.2 (Android)"}) == "app"
    )
    assert resolve_request_client_from_headers({"X-Myntos-Client": "mobile_app"}) == "app"
    assert resolve_request_client_from_headers({"X-Myntos-Client": "app"}) == "app"
    assert (
        resolve_request_client_from_headers(
            {"X-Myntos-Client": "web", "User-Agent": "MyntosMobile/1.0 (iOS)"}
        )
        == "web"
    )
    assert normalize_client_source("app") == "app"
    assert normalize_client_source("mobile_app") == "app"
    assert normalize_client_source("browser") == "web"
    assert normalize_client_source(None) == "web"


def test_recurring_setup_endpoint_and_creation_gate_nb_and_en(client: TestClient) -> None:
    reg = register(client, email="rec-gate-owner@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    company = create_company(client, org_id, name="Oppsett Gate AS", orgnr="910000004")
    cid = company["id"]
    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde AS", "orgnr": "910000012"},
    )
    assert customer.status_code == 201, customer.text
    party_id = customer.json()["id"]

    # 1. Before any bank account, reply-to email, or confirmation: all three are missing.
    status_0 = client.get(f"/api/v1/companies/{cid}/faste-fakturaer/oppsett")
    assert status_0.status_code == 200, status_0.text
    body_0 = status_0.json()
    assert body_0["ready"] is False
    assert body_0["has_bank_account"] is False
    assert body_0["can_complete"] is True
    assert body_0["missing_requirements"] == ["bank_account", "email", "confirmation"]

    recurring_payload = {
        "party_id": party_id,
        "title": "Månedlig drift",
        "interval": "maanedlig",
        "next_issue_date": date.today().isoformat(),
        "lines": [
            {
                "description": "Nettside drift",
                "quantity": "1",
                "unit_code": "MON",
                "unit_price": "1500.00",
                "tax_code": "3",
            }
        ],
    }

    # Creating a recurring invoice before setup is refused with 422 invalid_recurring_setup.
    blocked_0 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json=recurring_payload,
    )
    assert blocked_0.status_code == 422, blocked_0.text
    assert blocked_0.json()["code"] == "invalid_recurring_setup"
    assert "bankkonto" in blocked_0.json()["detail"].lower()
    assert "svaradresse" in blocked_0.json()["detail"].lower()

    # English locale translates the setup refusal cleanly.
    blocked_en = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json=recurring_payload,
        headers={"Accept-Language": "en"},
    )
    assert blocked_en.status_code == 422, blocked_en.text
    assert blocked_en.json()["code"] == "invalid_recurring_setup"
    assert "Complete the recurring invoice setup" in blocked_en.json()["detail"]
    assert "company bank account" in blocked_en.json()["detail"]

    # Completing setup via PUT without a bank account is refused.
    no_bank = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@oppsett.no",
            "recurring_default_channel": "auto",
            "complete_recurring_setup": True,
        },
    )
    assert no_bank.status_code == 422, no_bank.text
    assert no_bank.json()["code"] == "invalid_recurring_setup"

    # 2. Add a bank account -> only email + confirmation remain.
    bank = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "1520.34.91244", "label": "Driftskonto"},
    )
    assert bank.status_code == 201, bank.text

    status_1 = client.get(f"/api/v1/companies/{cid}/faste-fakturaer/oppsett").json()
    assert status_1["ready"] is False
    assert status_1["has_bank_account"] is True
    assert status_1["missing_requirements"] == ["email", "confirmation"]

    # Completing setup without email is refused.
    no_email = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={"recurring_default_channel": "epost", "complete_recurring_setup": True},
    )
    assert no_email.status_code == 422, no_email.text
    assert no_email.json()["code"] == "invalid_recurring_setup"

    # 3. Complete setup via PUT .../faste-fakturaer/oppsett (including optional BCC).
    done = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@oppsett.no",
            "invoice_bcc_email": "arkiv@oppsett.no",
            "recurring_default_channel": "ehf_og_epost",
            "complete_recurring_setup": True,
        },
    )
    assert done.status_code == 200, done.text
    done_body = done.json()
    assert done_body["ready"] is True
    assert done_body["recurring_setup_completed"] is True
    assert done_body["email"] == "faktura@oppsett.no"
    assert done_body["invoice_bcc_email"] == "arkiv@oppsett.no"
    assert done_body["recurring_default_channel"] == "ehf_og_epost"
    assert done_body["missing_requirements"] == []

    # 4. Now POST .../faste-fakturaer succeeds!
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json=recurring_payload,
    )
    assert created.status_code == 201, created.text
    assert created.json()["title"] == "Månedlig drift"


def test_agent_key_can_read_and_complete_recurring_setup(client: TestClient) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    headers = agent_header(client, cid, scopes=("read", "write"))

    get_resp = client.get(f"/api/v1/companies/{cid}/faste-fakturaer/oppsett", headers=headers)
    assert get_resp.status_code == 200, get_resp.text
    assert get_resp.json()["ready"] is False
    assert get_resp.json()["missing_requirements"] == ["email", "confirmation"]

    # Changing company reply-to email / invoice BCC email always waits on /godkjenning/
    # even when the key holds ``write`` scope, preventing silent invoice exfiltration.
    put_resp = client.put(
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        headers=headers,
        json={
            "email": "faktura@agenttest.no",
            "recurring_default_channel": "auto",
            "complete_recurring_setup": True,
        },
    )
    assert put_resp.status_code == 202, put_resp.text
    approval_id = put_resp.json()["approval_id"]

    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": []},
    )
    assert approved.status_code == 200, approved.text
    after = client.get(f"/api/v1/companies/{cid}/faste-fakturaer/oppsett", headers=headers)
    assert after.status_code == 200, after.text
    assert after.json()["ready"] is True
    assert after.json()["email"] == "faktura@agenttest.no"
