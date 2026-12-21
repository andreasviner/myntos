"""Tests for CRM & Sales Pipeline (CRM og salgspipeline, #86).

Covers contact person CRUD and primary-contact handling, sales pipeline deals,
stage transitions and probability-weighted NOK forecasts, quote linking,
activity logging & upcoming follow-ups, role permissions, and strict
cross-company 404 isolation.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from myntos.core.clock import oslo_today
from myntos.domain.crm import models as crm_models  # noqa: F401 (registers crm_* tables)
from tests.conftest import join_company, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company


@pytest.fixture
def crm_client(client: TestClient) -> TestClient:
    """Return the standard test client (crm router is wired in router.py)."""
    return client


def _create_customer(
    client: TestClient, cid: int, name: str = "Fjord Design AS"
) -> dict[str, object]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": name, "orgnr": "910000403"},
    )
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


def test_crm_full_lifecycle_contacts_pipeline_weighted_forecast_and_activities(
    crm_client: TestClient,
) -> None:
    session = register(crm_client, "crm@firma.no", full_name="Salgssjef")
    cid = create_company(crm_client, session["memberships"][0]["organization_id"], name="Salg AS")[
        "id"
    ]
    customer = _create_customer(crm_client, cid, "Nordlys Media AS")

    # Create a commercial quote so we can link it to a deal.
    quote_resp = write(
        crm_client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "party_id": customer["id"],
            "issue_date": f"{THIS_YEAR}-04-01",
            "lines": [
                {
                    "description": "Årsavtale rådgivning",
                    "quantity": "1",
                    "unit_price": "120000.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert quote_resp.status_code == 201, quote_resp.text
    quote = quote_resp.json()

    # 1. Contacts CRUD + single primary toggling.
    c1 = write(
        crm_client,
        "POST",
        f"/api/v1/companies/{cid}/crm/kontakter",
        json={
            "party_id": customer["id"],
            "full_name": "Kari Nordmann",
            "role_title": "Daglig leder",
            "email": "kari@nordlys.no",
            "phone": "90011223",
            "is_primary": True,
        },
    )
    assert c1.status_code == 201, c1.text
    c1_id = c1.json()["id"]

    c2 = write(
        crm_client,
        "POST",
        f"/api/v1/companies/{cid}/crm/kontakter",
        json={
            "party_id": customer["id"],
            "full_name": "Ola Hansen",
            "role_title": "Økonomisjef",
            "is_primary": True,
        },
    )
    assert c2.status_code == 201
    contacts = crm_client.get(
        f"/api/v1/companies/{cid}/crm/kontakter?party_id={customer['id']}"
    ).json()
    primaries = [c["id"] for c in contacts if c["is_primary"]]
    assert primaries == [c2.json()["id"]]

    # 2. Deals CRUD + weighted NOK forecast + stage summary.
    d1 = write(
        crm_client,
        "POST",
        f"/api/v1/companies/{cid}/crm/muligheter",
        json={
            "title": "Årsavtale 2026",
            "party_id": customer["id"],
            "contact_id": c1_id,
            "quote_id": quote["id"],
            "stage": "tilbud_sendt",
            "value_nok": "120000.00",
            "probability_percent": 60,
            "expected_close_date": f"{THIS_YEAR}-05-15",
        },
    )
    assert d1.status_code == 201, d1.text
    d1_body = d1.json()
    assert d1_body["weighted_value_nok"] == "72000.00"
    assert d1_body["quote_number"] == quote["quote_number"]

    d2 = write(
        crm_client,
        "POST",
        f"/api/v1/companies/{cid}/crm/muligheter",
        json={
            "title": "Implementering CRM",
            "party_id": customer["id"],
            "stage": "forhandling",
            "value_nok": "80000.00",
            "probability_percent": 75,
        },
    ).json()
    assert d2["weighted_value_nok"] == "60000.00"

    d3 = write(
        crm_client,
        "POST",
        f"/api/v1/companies/{cid}/crm/muligheter",
        json={
            "title": "Liten workshop",
            "stage": "ny",
            "value_nok": "25000.00",
            "probability_percent": 50,
        },
    ).json()

    # Move d3 -> vunnet (auto-sets probability_percent=100) and create a lost deal (auto 0%).
    won = write(
        crm_client,
        "PATCH",
        f"/api/v1/companies/{cid}/crm/muligheter/{d3['id']}",
        json={"stage": "vunnet"},
    )
    assert won.status_code == 200
    assert won.json()["probability_percent"] == 100
    assert won.json()["weighted_value_nok"] == "25000.00"

    lost = write(
        crm_client,
        "POST",
        f"/api/v1/companies/{cid}/crm/muligheter",
        json={
            "title": "Avslått anbud",
            "stage": "tapt",
            "value_nok": "50000.00",
            "lost_reason": "Pris",
        },
    )
    assert lost.status_code == 201
    assert lost.json()["probability_percent"] == 0
    assert lost.json()["weighted_value_nok"] == "0.00"

    # 3. Activities: one overdue task, one upcoming meeting, one completed call.
    yesterday = (oslo_today() - timedelta(days=1)).isoformat()
    next_week = (oslo_today() + timedelta(days=7)).isoformat()

    act1 = write(
        crm_client,
        "POST",
        f"/api/v1/companies/{cid}/crm/aktiviteter",
        json={
            "activity_kind": "oppgave",
            "subject": "Følg opp tilbud T-1",
            "deal_id": d1_body["id"],
            "due_date": yesterday,
        },
    )
    assert act1.status_code == 201, act1.text
    assert act1.json()["party_id"] == customer["id"]  # inherited from deal

    act2 = write(
        crm_client,
        "POST",
        f"/api/v1/companies/{cid}/crm/aktiviteter",
        json={
            "activity_kind": "mote",
            "subject": "Statusmøte kontrakt",
            "party_id": customer["id"],
            "due_date": next_week,
        },
    )
    assert act2.status_code == 201

    # Pipeline summary aggregates open gross (200 000), open weighted (132 000), won (25 000),
    # win rate (50.0 %), overdue (1), upcoming (1).
    summary = crm_client.get(f"/api/v1/companies/{cid}/crm/pipeline").json()
    assert summary["open_deal_count"] == 2
    assert summary["open_pipeline_value_nok"] == "200000.00"
    assert summary["open_weighted_value_nok"] == "132000.00"
    assert summary["won_deal_count"] == 1
    assert summary["won_value_nok"] == "25000.00"
    assert summary["lost_deal_count"] == 1
    assert summary["win_rate_percent"] == "50.0"
    assert summary["overdue_activities_count"] == 1
    assert summary["upcoming_activities_count"] == 1

    # Complete task -> completed_at stamped, upcoming_only returns only act2.
    done = write(
        crm_client,
        "PATCH",
        f"/api/v1/companies/{cid}/crm/aktiviteter/{act1.json()['id']}",
        json={"completed": True},
    )
    assert done.status_code == 200
    assert done.json()["completed"] is True
    assert done.json()["completed_at"] is not None

    upcoming_list = crm_client.get(
        f"/api/v1/companies/{cid}/crm/aktiviteter?upcoming_only=true"
    ).json()
    assert [a["id"] for a in upcoming_list] == [act2.json()["id"]]

    # Delete deal & contact cleanly.
    assert (
        write(
            crm_client, "DELETE", f"/api/v1/companies/{cid}/crm/muligheter/{d2['id']}"
        ).status_code
        == 204
    )
    assert (
        write(crm_client, "DELETE", f"/api/v1/companies/{cid}/crm/kontakter/{c1_id}").status_code
        == 204
    )


def test_crm_cross_company_isolation_and_viewer_permissions(crm_client: TestClient) -> None:
    s1 = register(crm_client, "crm_a@firma.no", full_name="Eier A")
    cid_a = create_company(crm_client, s1["memberships"][0]["organization_id"], name="CRM A")["id"]
    party_a = _create_customer(crm_client, cid_a, "Kunde A")
    contact_a = write(
        crm_client,
        "POST",
        f"/api/v1/companies/{cid_a}/crm/kontakter",
        json={"party_id": party_a["id"], "full_name": "Kontakt A"},
    ).json()
    deal_a = write(
        crm_client,
        "POST",
        f"/api/v1/companies/{cid_a}/crm/muligheter",
        json={"title": "Avtale A", "party_id": party_a["id"], "value_nok": "10000.00"},
    ).json()
    act_a = write(
        crm_client,
        "POST",
        f"/api/v1/companies/{cid_a}/crm/aktiviteter",
        json={"activity_kind": "notat", "subject": "Notat A", "deal_id": deal_a["id"]},
    ).json()

    # Viewer on Company A may read, cannot write (403).
    join_company(crm_client, cid_a, email="crm_leser@firma.no", role="viewer")
    assert crm_client.get(f"/api/v1/companies/{cid_a}/crm/pipeline").status_code == 200
    assert (
        write(
            crm_client,
            "POST",
            f"/api/v1/companies/{cid_a}/crm/muligheter",
            json={"title": "Nektet", "value_nok": "100.00"},
        ).status_code
        == 403
    )

    # Company B cannot read, mutate, delete, or reference Company A's CRM records (all 404).
    s2 = register(crm_client, "crm_b@firma.no", full_name="Eier B")
    cid_b = create_company(crm_client, s2["memberships"][0]["organization_id"], name="CRM B")["id"]

    assert (
        write(
            crm_client,
            "PATCH",
            f"/api/v1/companies/{cid_b}/crm/kontakter/{contact_a['id']}",
            json={"full_name": "Lekkasje"},
        ).status_code
        == 404
    )
    assert (
        crm_client.get(f"/api/v1/companies/{cid_b}/crm/muligheter/{deal_a['id']}").status_code
        == 404
    )
    assert (
        write(
            crm_client,
            "DELETE",
            f"/api/v1/companies/{cid_b}/crm/muligheter/{deal_a['id']}",
        ).status_code
        == 404
    )
    assert (
        write(
            crm_client,
            "PATCH",
            f"/api/v1/companies/{cid_b}/crm/aktiviteter/{act_a['id']}",
            json={"completed": True},
        ).status_code
        == 404
    )
    assert (
        write(
            crm_client,
            "POST",
            f"/api/v1/companies/{cid_b}/crm/kontakter",
            json={"party_id": party_a["id"], "full_name": "Cross Party"},
        ).status_code
        == 404
    )
    assert (
        write(
            crm_client,
            "POST",
            f"/api/v1/companies/{cid_b}/crm/aktiviteter",
            json={"activity_kind": "samtale", "subject": "Cross Deal", "deal_id": deal_a["id"]},
        ).status_code
        == 404
    )
