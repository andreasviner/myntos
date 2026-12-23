"""Tests for GPS/manual trip metadata and ``POST .../reise/kjorebok/tur``."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import register, write
from tests.test_reise import AS_ORGNR, ENK_ORGNR, _setup_company


def test_enk_gps_trips_auto_append_to_monthly_draft_and_render_pdf(client: TestClient) -> None:
    company = _setup_company(client, organisation_form="ENK", orgnr=ENK_ORGNR)
    cid = company["id"]

    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"code": "P-101", "name": "Befaring Oslo", "default_hourly_rate": "950.00"},
    )
    assert proj.status_code == 201, proj.text
    project_id = proj.json()["id"]

    first = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/kjorebok/tur",
        json={
            "occurred_on": "2026-04-10",
            "from_place": "Storgata 10, 0155 Oslo",
            "to_place": "Bragernes torg 1, 3017 Drammen",
            "km": "42.5",
            "purpose": "Kundebefaring",
            "vehicle_reg": "ev 12345",
            "started_at": "2026-04-10T08:15:00+02:00",
            "ended_at": "2026-04-10T08:52:00+02:00",
            "odometer_start": "45120.0",
            "odometer_end": "45162.5",
            "tracking_source": "gps",
            "project_id": project_id,
        },
    )
    assert first.status_code == 201, first.text
    body1 = first.json()
    assert body1["claim_type"] == "kjorebok"
    assert body1["status"] == "utkast"
    assert body1["title"] == "Kjørebok - april 2026"
    assert len(body1["items"]) == 1
    item1 = body1["items"][0]
    assert item1["tracking_source"] == "gps"
    assert item1["vehicle_reg"] == "EV12345"
    assert item1["project_id"] == project_id
    assert item1["odometer_start"] == "45120.0"
    assert item1["odometer_end"] == "45162.5"
    assert item1["started_at"] is not None
    assert item1["ended_at"] is not None

    # Second drive in the same month auto-appends into the exact same monthly draft.
    second = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/kjorebok/tur",
        json={
            "occurred_on": "2026-04-14",
            "from_place": "Storgata 10, 0155 Oslo",
            "to_place": "Sandvika Storsenter",
            "km": "18.0",
            "purpose": "Levering",
            "vehicle_reg": "EV12345",
            "tracking_source": "manual",
        },
    )
    assert second.status_code == 201, second.text
    body2 = second.json()
    assert body2["id"] == body1["id"]
    assert len(body2["items"]) == 2
    assert body2["items"][1]["line_no"] == 2
    assert body2["items"][1]["tracking_source"] == "manual"
    assert body2["total_amount"] == "211.75"

    pdf_res = client.get(f"/api/v1/companies/{cid}/reise/{body2['id']}/pdf")
    assert pdf_res.status_code == 200
    assert pdf_res.content.startswith(b"%PDF-1.4")


def test_as_gps_trip_creates_reiseregning_with_optional_toll_and_supplements(
    client: TestClient,
) -> None:
    company = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)
    cid = company["id"]

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/kjorebok/tur",
        json={
            "occurred_on": "2026-05-04",
            "from_place": "Karl Johans gate 1, Oslo",
            "to_place": "Lillestrøm Torv",
            "km": "22.0",
            "purpose": "Prosjektmøte",
            "vehicle_reg": "EL54321",
            "started_at": "2026-05-04T09:00:00+02:00",
            "ended_at": "2026-05-04T09:28:00+02:00",
            "tracking_source": "gps",
            "passengers": 1,
            "trailer": True,
            "toll_amount": "58.00",
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["claim_type"] == "reiseregning"
    assert len(body["items"]) == 2
    # 22 km * (3.50 + 1.00 pass + 1.00 trailer) = 121.00 + 58.00 toll = 179.00
    assert body["items"][0]["item_kind"] == "kjoring"
    assert body["items"][0]["gross_amount"] == "121.00"
    assert body["items"][1]["item_kind"] == "utlegg"
    assert body["items"][1]["gross_amount"] == "58.00"
    assert body["total_amount"] == "179.00"


def test_trip_validation_and_cross_company_project_isolation(client: TestClient) -> None:
    c1 = _setup_company(
        client, organisation_form="ENK", orgnr=ENK_ORGNR, email="enk1@example.no", name="Enk 1"
    )
    c2 = _setup_company(
        client, organisation_form="AS", orgnr=AS_ORGNR, email="as2@example.no", name="AS 2"
    )

    # Create a project in c2, then switch back to c1 and verify cross-company project_id fails.
    proj_c2 = write(
        client,
        "POST",
        f"/api/v1/companies/{c2['id']}/timer/prosjekter",
        json={"code": "C2-1", "name": "Hemmelig prosjekt", "default_hourly_rate": "1000.00"},
    )
    assert proj_c2.status_code == 201
    c2_proj_id = proj_c2.json()["id"]

    # Verify timestamp and odometer validation on c2.
    bad_time = write(
        client,
        "POST",
        f"/api/v1/companies/{c2['id']}/reise/kjorebok/tur",
        json={
            "occurred_on": "2026-05-04",
            "from_place": "Oslo",
            "to_place": "Asker",
            "km": "20.0",
            "purpose": "Kundemøte",
            "started_at": "2026-05-04T10:00:00+02:00",
            "ended_at": "2026-05-04T09:00:00+02:00",
        },
    )
    assert bad_time.status_code == 422

    bad_odo = write(
        client,
        "POST",
        f"/api/v1/companies/{c2['id']}/reise/kjorebok/tur",
        json={
            "occurred_on": "2026-05-04",
            "from_place": "Oslo",
            "to_place": "Asker",
            "km": "20.0",
            "purpose": "Kundemøte",
            "odometer_start": "10000.0",
            "odometer_end": "9999.0",
        },
    )
    assert bad_odo.status_code == 422

    # Fresh third company tries to attach c2's project_id -> must be refused (422)
    session3 = register(client, email="enk3@example.no", organization_name="Enk 3 konto")
    c3 = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session3["memberships"][0]["organization_id"],
            "orgnr": "910000020",
            "name": "Enk 3",
            "first_financial_year": 2026,
            "address_line": "Gate 3",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": False,
            "organisation_form": "ENK",
        },
    )
    assert c3.status_code == 201
    cross = write(
        client,
        "POST",
        f"/api/v1/companies/{c3.json()['id']}/reise/kjorebok/tur",
        json={
            "occurred_on": "2026-05-04",
            "from_place": "Oslo",
            "to_place": "Moss",
            "km": "60.0",
            "purpose": "Befaring",
            "project_id": c2_proj_id,
        },
    )
    assert cross.status_code == 422
    assert c1["id"] != c2["id"]
