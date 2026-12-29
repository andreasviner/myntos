"""Tests for Shift Scheduling (vaktplan) and Consultancy Capacity Planning (#67).

Covers shift planned-hour computation (including overnight shifts), weekly
Mon-Sun shift rosters & staffing cost estimates, open shifts, bulk publishing,
atomic shift swap approvals (updating WorkShift.employee_id), consultancy
capacity utilization matrices with >100 % overbooking warnings, permissions,
and strict cross-company 404 isolation.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.config import get_settings
from myntos.domain.vaktplan import models as vaktplan_models  # noqa: F401
from myntos.domain.vaktplan.errors import InvalidVaktplanDataError
from myntos.domain.vaktplan.service import compute_planned_hours
from tests.conftest import join_company, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_lonn import TENOR_FNR_1, TENOR_FNR_2


@pytest.fixture
def payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


@pytest.fixture
def vaktplan_client(client: TestClient) -> TestClient:
    """Return the standard test client (vaktplan router is wired in router.py)."""
    return client


def _create_employee(
    client: TestClient, cid: int, *, full_name: str, fnr: str
) -> dict[str, object]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": full_name, "fnr": fnr},
    )
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


def _create_project(client: TestClient, cid: int, *, code: str, name: str) -> dict[str, object]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"code": code, "name": name, "default_hourly_rate": "1400.00"},
    )
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


# --- Pure unit tests -----------------------------------------------------------------


def test_compute_planned_hours_day_and_overnight_shifts() -> None:
    assert compute_planned_hours("08:00", "16:00", 30) == Decimal("7.50")
    assert compute_planned_hours("22:00", "06:00", 30) == Decimal("7.50")
    assert compute_planned_hours("09:00", "13:00", 0) == Decimal("4.00")

    with pytest.raises(InvalidVaktplanDataError):
        compute_planned_hours("08:00", "08:30", 30)
    with pytest.raises(InvalidVaktplanDataError):
        compute_planned_hours("25:00", "16:00", 0)


# --- Full HTTP API integration tests -------------------------------------------------


def test_vaktplan_weekly_roster_swaps_and_consultancy_capacity_matrix(
    vaktplan_client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    session = register(vaktplan_client, "vakt@firma.no", full_name="Planlegger")
    cid = create_company(
        vaktplan_client, session["memberships"][0]["organization_id"], name="Kafe & Konsult AS"
    )["id"]

    emp1 = _create_employee(vaktplan_client, cid, full_name="Ingrid Konsulent", fnr=TENOR_FNR_1)
    emp2 = _create_employee(vaktplan_client, cid, full_name="Per Barista", fnr=TENOR_FNR_2)
    proj1 = _create_project(vaktplan_client, cid, code="P-100", name="ERP-migrering")
    proj2 = _create_project(vaktplan_client, cid, code="P-200", name="Skyløft")

    monday = date(THIS_YEAR, 3, 2)
    # Ensure Monday regardless of THIS_YEAR calendar.
    monday = monday.fromordinal(monday.toordinal() - monday.weekday())
    tuesday = monday.fromordinal(monday.toordinal() + 1)

    # 1. Create assigned shift + open (unassigned) shift in draft.
    sh1 = write(
        vaktplan_client,
        "POST",
        f"/api/v1/companies/{cid}/vaktplan/vakter",
        json={
            "employee_id": emp1["id"],
            "shift_date": monday.isoformat(),
            "start_time": "08:00",
            "end_time": "16:00",
            "break_minutes": 30,
            "role_label": "Dagvakt",
            "hourly_cost_estimate": "320.00",
        },
    )
    assert sh1.status_code == 201, sh1.text
    sh1_body = sh1.json()
    assert sh1_body["planned_hours"] == "7.50"
    assert sh1_body["estimated_cost_nok"] == "2400.00"
    assert sh1_body["status"] == "utkast"

    sh2 = write(
        vaktplan_client,
        "POST",
        f"/api/v1/companies/{cid}/vaktplan/vakter",
        json={
            "employee_id": None,
            "shift_date": tuesday.isoformat(),
            "start_time": "14:00",
            "end_time": "20:00",
            "break_minutes": 30,
            "role_label": "Kveldsvakt",
            "hourly_cost_estimate": "350.00",
        },
    )
    assert sh2.status_code == 201, sh2.text
    assert sh2.json()["employee_id"] is None
    assert sh2.json()["planned_hours"] == "5.50"
    assert sh2.json()["estimated_cost_nok"] == "1925.00"

    # Weekly roster sums hours (13.00) and staffing cost (4325.00), flags 1 open shift & 2 drafts.
    roster = vaktplan_client.get(
        f"/api/v1/companies/{cid}/vaktplan/uke?uke={tuesday.isoformat()}"
    ).json()
    assert roster["week_start"] == monday.isoformat()
    assert roster["total_shifts"] == 2
    assert roster["open_shifts_count"] == 1
    assert roster["draft_shifts_count"] == 2
    assert roster["total_planned_hours"] == "13.00"
    assert roster["total_estimated_cost_nok"] == "4325.00"

    # Publish all shifts in the week.
    pub = write(
        vaktplan_client,
        "POST",
        f"/api/v1/companies/{cid}/vaktplan/publiser",
        json={"week_start": monday.isoformat()},
    )
    assert pub.status_code == 200
    assert pub.json()["published_count"] == 2

    # 2. Shift swap: create -> approve -> WorkShift.employee_id atomically moves to emp2.
    swap = write(
        vaktplan_client,
        "POST",
        f"/api/v1/companies/{cid}/vaktplan/bytter",
        json={
            "shift_id": sh1_body["id"],
            "from_employee_id": emp1["id"],
            "to_employee_id": emp2["id"],
            "reason": "Legetime",
        },
    )
    assert swap.status_code == 201, swap.text
    swap_id = swap.json()["id"]
    assert swap.json()["status"] == "venter"

    # Second pending swap on same shift refused with 409 shift_state.
    dup_swap = write(
        vaktplan_client,
        "POST",
        f"/api/v1/companies/{cid}/vaktplan/bytter",
        json={"shift_id": sh1_body["id"], "from_employee_id": emp1["id"]},
    )
    assert dup_swap.status_code == 409
    assert dup_swap.json()["code"] == "shift_state"

    approved = write(
        vaktplan_client,
        "POST",
        f"/api/v1/companies/{cid}/vaktplan/bytter/{swap_id}/behandle",
        json={"approve": True},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "godkjent"
    assert approved.json()["decided_at"] is not None

    # Verify shift is now assigned to emp2 and status restored to publisert.
    roster_after = vaktplan_client.get(
        f"/api/v1/companies/{cid}/vaktplan/uke?uke={monday.isoformat()}"
    ).json()
    reassigned = next(s for s in roster_after["shifts"] if s["id"] == sh1_body["id"])
    assert reassigned["employee_id"] == emp2["id"]
    assert reassigned["status"] == "publisert"

    # 3. Capacity planning: reject non-Monday, upsert allocations, flag >100 % overbooking.
    bad_day = write(
        vaktplan_client,
        "PUT",
        f"/api/v1/companies/{cid}/vaktplan/allokeringer",
        json={
            "employee_id": emp1["id"],
            "project_id": proj1["id"],
            "week_start": tuesday.isoformat(),
            "allocated_hours": "20.00",
        },
    )
    assert bad_day.status_code == 422
    assert bad_day.json()["code"] == "invalid_vaktplan_data"

    alloc1 = write(
        vaktplan_client,
        "PUT",
        f"/api/v1/companies/{cid}/vaktplan/allokeringer",
        json={
            "employee_id": emp1["id"],
            "project_id": proj1["id"],
            "week_start": monday.isoformat(),
            "allocated_hours": "25.00",
            "notes": "Arkitektur",
        },
    )
    assert alloc1.status_code == 200, alloc1.text

    alloc2 = write(
        vaktplan_client,
        "PUT",
        f"/api/v1/companies/{cid}/vaktplan/allokeringer",
        json={
            "employee_id": emp1["id"],
            "project_id": proj2["id"],
            "week_start": monday.isoformat(),
            "allocated_hours": "20.00",
            "notes": "Workshop",
        },
    )
    assert alloc2.status_code == 200, alloc2.text

    # Capacity matrix: emp1 has 45.00h against 37.50h default capacity -> 120.0 % overbooked!
    matrix = vaktplan_client.get(
        f"/api/v1/companies/{cid}/vaktplan/kapasitet?fra_uke={monday.isoformat()}&uker=2"
    ).json()
    assert matrix["overbooked_cells_count"] == 1
    emp1_row = next(r for r in matrix["rows"] if r["employee_id"] == emp1["id"])
    assert emp1_row["has_overbooking"] is True
    week0 = emp1_row["weeks"][0]
    assert week0["allocated_hours"] == "45.00"
    assert week0["capacity_hours"] == "37.50"
    assert week0["available_hours"] == "-7.50"
    assert week0["utilization_percent"] == "120.0"
    assert week0["overbooked"] is True
    assert len(week0["allocations"]) == 2

    # Remove alloc2 -> overbooking clears.
    assert (
        write(
            vaktplan_client,
            "DELETE",
            f"/api/v1/companies/{cid}/vaktplan/allokeringer/{alloc2.json()['id']}",
        ).status_code
        == 204
    )
    matrix2 = vaktplan_client.get(
        f"/api/v1/companies/{cid}/vaktplan/kapasitet?fra_uke={monday.isoformat()}&uker=2"
    ).json()
    assert matrix2["overbooked_cells_count"] == 0


def test_vaktplan_cross_company_isolation_and_viewer_permissions(
    vaktplan_client: TestClient, payroll_pii_key: str
) -> None:
    del payroll_pii_key
    s1 = register(vaktplan_client, "vakt_a@firma.no", full_name="Eier A")
    cid_a = create_company(vaktplan_client, s1["memberships"][0]["organization_id"], name="Vakt A")[
        "id"
    ]
    emp_a = _create_employee(vaktplan_client, cid_a, full_name="Ansatt A", fnr=TENOR_FNR_1)
    proj_a = _create_project(vaktplan_client, cid_a, code="PA", name="Prosjekt A")

    monday = date(THIS_YEAR, 3, 2)
    monday = monday.fromordinal(monday.toordinal() - monday.weekday())

    shift_a = write(
        vaktplan_client,
        "POST",
        f"/api/v1/companies/{cid_a}/vaktplan/vakter",
        json={
            "employee_id": emp_a["id"],
            "shift_date": monday.isoformat(),
            "start_time": "08:00",
            "end_time": "16:00",
            "role_label": "Vakt A",
            "status": "publisert",
        },
    ).json()
    swap_a = write(
        vaktplan_client,
        "POST",
        f"/api/v1/companies/{cid_a}/vaktplan/bytter",
        json={"shift_id": shift_a["id"], "from_employee_id": emp_a["id"]},
    ).json()
    alloc_a = write(
        vaktplan_client,
        "PUT",
        f"/api/v1/companies/{cid_a}/vaktplan/allokeringer",
        json={
            "employee_id": emp_a["id"],
            "project_id": proj_a["id"],
            "week_start": monday.isoformat(),
            "allocated_hours": "15.00",
        },
    ).json()

    # Viewer on Company A may read, cannot write (403).
    join_company(vaktplan_client, cid_a, email="vakt_leser@firma.no", role="viewer")
    assert vaktplan_client.get(f"/api/v1/companies/{cid_a}/vaktplan/uke").status_code == 200
    assert (
        write(
            vaktplan_client,
            "POST",
            f"/api/v1/companies/{cid_a}/vaktplan/vakter",
            json={
                "shift_date": monday.isoformat(),
                "start_time": "08:00",
                "end_time": "12:00",
                "role_label": "Nektet",
            },
        ).status_code
        == 403
    )

    # Company B receives 404 on every Company A shift, swap, allocation, employee, and project.
    s2 = register(vaktplan_client, "vakt_b@firma.no", full_name="Eier B")
    cid_b = create_company(vaktplan_client, s2["memberships"][0]["organization_id"], name="Vakt B")[
        "id"
    ]

    assert (
        write(
            vaktplan_client,
            "PATCH",
            f"/api/v1/companies/{cid_b}/vaktplan/vakter/{shift_a['id']}",
            json={"role_label": "Lekkasje"},
        ).status_code
        == 404
    )
    assert (
        write(
            vaktplan_client,
            "DELETE",
            f"/api/v1/companies/{cid_b}/vaktplan/vakter/{shift_a['id']}",
        ).status_code
        == 404
    )
    assert (
        write(
            vaktplan_client,
            "POST",
            f"/api/v1/companies/{cid_b}/vaktplan/bytter/{swap_a['id']}/behandle",
            json={"approve": True},
        ).status_code
        == 404
    )
    assert (
        write(
            vaktplan_client,
            "DELETE",
            f"/api/v1/companies/{cid_b}/vaktplan/allokeringer/{alloc_a['id']}",
        ).status_code
        == 404
    )
    assert (
        write(
            vaktplan_client,
            "PUT",
            f"/api/v1/companies/{cid_b}/vaktplan/allokeringer",
            json={
                "employee_id": emp_a["id"],
                "project_id": proj_a["id"],
                "week_start": monday.isoformat(),
                "allocated_hours": "10.00",
            },
        ).status_code
        == 404
    )
