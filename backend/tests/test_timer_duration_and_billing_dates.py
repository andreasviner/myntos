"""Tests for GitHub #55 (exact duration precision & HH:MM input) and #54 (billing date range).

Covers:
- Pure unit tests for :mod:`myntos.domain.timer.duration` parsing, validation,
  conversion, rational amount arithmetic, and localized formatting.
- Issue #55 concrete scenario: three ``1:20`` sessions at ``1 200 kr/t`` yield
  exact ``4.00`` hours (``4 t 00 min`` / ``14 400 s``) in project summaries and
  profitability reports, and exact ``4 800.00 kr`` net on draft invoices for
  BOTH ``group_by="aktivitet"`` AND ``group_by="linje"``, plus full official
  OASIS UBL 2.1 XSD + CEN EN 16931 + Peppol BIS Billing 3.0 Schematron EHF
  validation (``PEPPOL-EN16931-R120``).
- Self-service ``/timelister/meg/*`` exact duration inputs, weekly grid totals,
  ``kopier-forrige-uke`` precision carry-over, and live ``stempling`` clock precision.
- Issue #54 ``POST .../timer/prosjekter/{id}/fakturer`` optional ``date_from`` /
  ``date_to`` filtering and conflict validation against ``entry_ids``.
- Alembic revision ``c5d6e7f8a955`` upgrade, legacy backfill, schema parity,
  precision-loss downgrade guard, and clean downgrade on an isolated SQLite DB.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from myntos.domain.timer.duration import (
    compute_amount_from_seconds,
    compute_duration_seconds_from_range,
    entry_hours_from_seconds,
    format_duration_en,
    format_duration_nb,
    hours_to_seconds,
    minutes_to_seconds,
    parse_duration_to_seconds,
    resolve_entry_duration,
    seconds_to_exact_minutes,
    seconds_to_hours_2dp,
    seconds_to_invoice_quantity,
)
from myntos.domain.timer.errors import InvalidTimerDataError
from tests.conftest import register, write
from tests.test_faktura_ehf_validation import Validator

THIS_YEAR = utc_now().year
SELLER_ORGNR = "910000004"
CUSTOMER_ORGNR = "915933149"


def _setup_ehf_ready_company(
    client: TestClient, *, email: str = "precision@example.no"
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email, full_name="Kari Konsulent")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": SELLER_ORGNR,
            "name": "Presisjon Konsulent AS",
            "first_financial_year": THIS_YEAR,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": True,
            "in_foretaksregisteret": True,
            "organisation_form": "AS",
            "bank_account": "15062033158",
        },
    )
    assert created.status_code == 201, created.text
    return session, created.json()


def _create_customer(client: TestClient, company_id: int, name: str = "Kunde AS") -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "party_type": "kunde",
            "name": name,
            "orgnr": CUSTOMER_ORGNR,
            "address_line": "Kundegata 5",
            "postal_code": "0150",
            "city": "Oslo",
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


# --- 1. Pure unit tests for duration helpers -----------------------------------------


def test_duration_parsing_conversion_and_formatting() -> None:
    assert parse_duration_to_seconds("1:20") == 4800
    assert parse_duration_to_seconds("01:20") == 4800
    assert parse_duration_to_seconds("0:45") == 2700
    assert parse_duration_to_seconds("7:30") == 27000
    assert parse_duration_to_seconds("24:00") == 86400
    assert parse_duration_to_seconds("1.5") == 5400
    assert parse_duration_to_seconds("1,5") == 5400
    assert parse_duration_to_seconds("7.50") == 27000
    assert parse_duration_to_seconds("1.33") == 4788

    for bad in (
        "",
        "   ",
        "0:00",
        "1:60",
        "24:01",
        "25:00",
        "-1:20",
        "1:5",
        "abc",
        "1.333",
        "-1.5",
    ):
        with pytest.raises(InvalidTimerDataError):
            parse_duration_to_seconds(bad)

    assert minutes_to_seconds(80) == 4800
    assert minutes_to_seconds(1440) == 86400
    for bad_min in (0, -1, 1441):
        with pytest.raises(InvalidTimerDataError):
            minutes_to_seconds(bad_min)

    assert hours_to_seconds(Decimal("0.01")) == 36
    assert hours_to_seconds(Decimal("1.50")) == 5400
    assert hours_to_seconds(Decimal("24.00")) == 86400
    for bad_h in (Decimal("0"), Decimal("-0.5"), Decimal("24.01"), Decimal("1.333")):
        with pytest.raises(InvalidTimerDataError):
            hours_to_seconds(bad_h)

    assert (
        compute_duration_seconds_from_range(
            started_at=datetime(THIS_YEAR, 5, 1, 9, 0, tzinfo=UTC),
            ended_at=datetime(THIS_YEAR, 5, 1, 10, 20, tzinfo=UTC),
            break_minutes=0,
        )
        == 4800
    )
    assert (
        compute_duration_seconds_from_range(
            started_at=datetime(THIS_YEAR, 5, 1, 9, 0, tzinfo=UTC),
            ended_at=datetime(THIS_YEAR, 5, 1, 10, 50, tzinfo=UTC),
            break_minutes=30,
        )
        == 4800
    )

    # Conflicting explicit duration inputs are rejected cleanly.
    with pytest.raises(InvalidTimerDataError):
        resolve_entry_duration(hours=Decimal("1.50"), duration="1:30")
    with pytest.raises(InvalidTimerDataError):
        resolve_entry_duration(duration="1:20", duration_minutes=80)
    with pytest.raises(InvalidTimerDataError):
        resolve_entry_duration()

    # Exact rational amount & 6-decimal invoice quantity without scientific notation.
    assert compute_amount_from_seconds(4800, Decimal("1200.00")) == Decimal("1600.00")
    assert compute_amount_from_seconds(14400, Decimal("1200.00")) == Decimal("4800.00")
    assert compute_amount_from_seconds(4788, Decimal("1200.00")) == Decimal("1596.00")

    q4 = seconds_to_invoice_quantity(14400)
    assert q4 == Decimal("4") and str(q4) == "4"
    q10 = seconds_to_invoice_quantity(36000)
    assert q10 == Decimal("10") and str(q10) == "10"  # never "1E+1"
    assert seconds_to_invoice_quantity(5400) == Decimal("1.5")
    assert seconds_to_invoice_quantity(4800) == Decimal("1.333333")
    assert seconds_to_invoice_quantity(4788) == Decimal("1.33")

    assert seconds_to_hours_2dp(4800) == Decimal("1.33")
    assert seconds_to_hours_2dp(14400) == Decimal("4.00")
    assert entry_hours_from_seconds(10) == Decimal("0.01")

    assert seconds_to_exact_minutes(4800) == 80
    assert seconds_to_exact_minutes(4788) is None

    assert format_duration_nb(14400) == "4 t 00 min"
    assert format_duration_en(14400) == "4 h 00 min"
    assert format_duration_nb(4800) == "1 t 20 min"
    assert format_duration_en(4800) == "1 h 20 min"
    assert format_duration_nb(4788) == "1,33 t"
    assert format_duration_en(4788) == "1.33 h"
    assert format_duration_nb(10) == "0,01 t"
    assert format_duration_en(10) == "0.01 h"


# --- 2. Issue #55 end-to-end: 3 x 1:20 -> 4 t 00 min, 4 800 kr, valid EHF ------------


def test_issue_55_three_sessions_of_1_20_exact_report_billing_and_ehf(
    client: TestClient,
) -> None:
    _, company = _setup_ehf_ready_company(client, email="issue55@example.no")
    cid = company["id"]
    customer = _create_customer(client, cid, "Kunde Presisjon AS")

    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "P-55",
            "name": "Presisjonsrådgivning",
            "party_id": customer["id"],
            "default_hourly_rate": "1200.00",
            "default_tax_code": "3",
            "budget_hours": "10.00",
        },
    ).json()
    pid = proj["id"]

    # Log three 1:20 sessions via all three exact input styles:
    # 1) duration="1:20", 2) duration_minutes=80, 3) started_at..ended_at (09:00-10:20).
    e1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "worked_on": f"{THIS_YEAR}-05-01",
            "duration": "1:20",
            "activity": "Rådgivning",
            "description": "Økt 1",
        },
    )
    assert e1.status_code == 201, e1.text
    e1_body = e1.json()
    assert e1_body["hours"] == "1.33"
    assert e1_body["duration_seconds"] == 4800
    assert e1_body["duration_minutes"] == 80
    assert e1_body["duration_display"] == "1 t 20 min"
    assert e1_body["amount"] == "1600.00"

    e2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "worked_on": f"{THIS_YEAR}-05-02",
            "duration_minutes": 80,
            "activity": "Rådgivning",
            "description": "Økt 2",
        },
    )
    assert e2.status_code == 201, e2.text
    assert e2.json()["duration_seconds"] == 4800
    assert e2.json()["amount"] == "1600.00"

    e3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "worked_on": f"{THIS_YEAR}-05-03",
            "started_at": datetime(THIS_YEAR, 5, 3, 9, 0, tzinfo=UTC).isoformat(),
            "ended_at": datetime(THIS_YEAR, 5, 3, 10, 20, tzinfo=UTC).isoformat(),
            "activity": "Rådgivning",
            "description": "Økt 3",
        },
    )
    assert e3.status_code == 201, e3.text
    assert e3.json()["duration_seconds"] == 4800
    assert e3.json()["amount"] == "1600.00"

    # English language header localizes duration_display and error details.
    listed_en = client.get(
        f"/api/v1/companies/{cid}/timer/registreringer?project_id={pid}",
        headers={"Accept-Language": "en"},
    )
    assert listed_en.status_code == 200
    assert listed_en.json()[0]["duration_display"] == "1 h 20 min"

    bad_en = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "worked_on": f"{THIS_YEAR}-05-04",
            "duration": "1:60",
            "activity": "Test",
        },
        headers={"Accept-Language": "en"},
    )
    assert bad_en.status_code == 422
    assert bad_en.json()["code"] == "invalid_timer_data"
    assert "between 00 and 59" in bad_en.json()["detail"]

    # Project overview summary: exact 4.00 hours (4 t 00 min) and 4 800.00 kr.
    overview = client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/oversikt").json()
    summary = overview["summary"]
    assert summary["total_hours"] == "4.00"
    assert summary["total_duration_seconds"] == 14400
    assert summary["total_duration_display"] == "4 t 00 min"
    assert summary["unbilled_hours"] == "4.00"
    assert summary["unbilled_duration_seconds"] == 14400
    assert summary["unbilled_hours_amount"] == "4800.00"
    assert summary["budget_hours_remaining"] == "6.00"

    # Project profitability report: exact 4.00 hours (4 t 00 min) and 4 800.00 kr WIP.
    prof = client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/lonnsomhet").json()
    assert prof["total_hours"] == "4.00"
    assert prof["total_duration_seconds"] == 14400
    assert prof["total_duration_display"] == "4 t 00 min"
    assert prof["unbilled_wip_nok"] == "4800.00"

    validator = Validator()

    # Case A: group_by="aktivitet" -> 1 line with qty=4, net=4 800.00, valid EHF.
    billed_grouped = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={"group_by": "aktivitet", "delivery_date": f"{THIS_YEAR}-05-03"},
    )
    assert billed_grouped.status_code == 201, billed_grouped.text
    bg = billed_grouped.json()
    assert bg["billed_hours"] == "4.00"
    assert bg["billed_duration_seconds"] == 14400
    assert bg["billed_duration_display"] == "4 t 00 min"
    assert bg["net_total"] == "4800.00"
    assert bg["vat_total"] == "1200.00"
    assert bg["gross_total"] == "6000.00"

    draft_g = client.get(f"/api/v1/companies/{cid}/faktura/{bg['document_id']}").json()
    assert len(draft_g["lines"]) == 1
    assert Decimal(draft_g["lines"][0]["quantity"]) == Decimal("4")
    assert draft_g["lines"][0]["net_amount"] == "4800.00"

    # Set delivery_place, issue invoice, and run official XSD + CEN + Peppol Schematron.
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faktura/{bg['document_id']}",
            json={"delivery_place": "Oslo"},
        ).status_code
        == 200
    )
    issued_g = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{bg['document_id']}/utsted",
        json={"issue_date": f"{THIS_YEAR}-05-04"},
    )
    assert issued_g.status_code == 201, issued_g.text
    ehf_g = client.get(f"/api/v1/companies/{cid}/faktura/{bg['document_id']}/ehf")
    assert ehf_g.status_code == 200, ehf_g.text
    fatal_g = [f for f in validator.validate(ehf_g.text) if f.fatal]
    assert fatal_g == [], fatal_g

    # Case B: group_by="linje" on a second batch of 3 x 1:20 -> 3 lines of 1.333333 HUR,
    # each 1 600.00 kr -> net 4 800.00 kr, passing PEPPOL-EN16931-R120!
    for day in (10, 11, 12):
        r = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/registreringer",
            json={
                "project_id": pid,
                "worked_on": f"{THIS_YEAR}-05-{day:02d}",
                "duration": "1:20",
                "activity": "Rådgivning",
                "description": f"Dag {day}",
            },
        )
        assert r.status_code == 201, r.text

    billed_lines = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={"group_by": "linje", "delivery_date": f"{THIS_YEAR}-05-12"},
    )
    assert billed_lines.status_code == 201, billed_lines.text
    bl = billed_lines.json()
    assert bl["line_count"] == 3
    assert bl["billed_hours"] == "4.00"
    assert bl["billed_duration_seconds"] == 14400
    assert bl["net_total"] == "4800.00"
    assert bl["vat_total"] == "1200.00"
    assert bl["gross_total"] == "6000.00"

    draft_l = client.get(f"/api/v1/companies/{cid}/faktura/{bl['document_id']}").json()
    for line in draft_l["lines"]:
        assert Decimal(line["quantity"]) == Decimal("1.333333")
        assert line["net_amount"] == "1600.00"
        assert "(1 t 20 min)" in line["description"]

    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faktura/{bl['document_id']}",
            json={"delivery_place": "Oslo"},
        ).status_code
        == 200
    )
    issued_l = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{bl['document_id']}/utsted",
        json={"issue_date": f"{THIS_YEAR}-05-13"},
    )
    assert issued_l.status_code == 201, issued_l.text
    ehf_l = client.get(f"/api/v1/companies/{cid}/faktura/{bl['document_id']}/ehf")
    assert ehf_l.status_code == 200, ehf_l.text
    fatal_l = [f for f in validator.validate(ehf_l.text) if f.fatal]
    assert fatal_l == [], fatal_l


# --- 3. Self-service, PATCH, copy-previous-week, and live stopwatch precision --------


def test_self_service_duration_inputs_copy_week_patch_and_stopwatch(client: TestClient) -> None:
    _, company = _setup_ehf_ready_company(client, email="selfdur@example.no")
    cid = company["id"]
    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"code": "S-1", "name": "Selvbetjening", "default_hourly_rate": "1200.00"},
    ).json()
    pid = proj["id"]

    # Pick a clean Monday in October without Norwegian public holidays so copy-previous-week
    # copies all 3 entries intact.
    mon = date(THIS_YEAR, 10, 5)
    mon = mon.fromordinal(mon.toordinal() - mon.weekday())
    tue = date.fromordinal(mon.toordinal() + 1)
    wed = date.fromordinal(mon.toordinal() + 2)
    next_mon = date.fromordinal(mon.toordinal() + 7)

    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer",
        json={
            "project_id": pid,
            "worked_on": mon.isoformat(),
            "duration": "1:20",
            "activity": "Utvikling",
        },
    )
    assert r1.status_code == 201, r1.text
    assert r1.json()["duration_seconds"] == 4800
    assert r1.json()["duration_minutes"] == 80
    assert r1.json()["duration_display"] == "1 t 20 min"
    assert "hourly_rate" not in r1.json()
    assert "amount" not in r1.json()

    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer",
        json={
            "project_id": pid,
            "worked_on": tue.isoformat(),
            "duration_minutes": 80,
            "activity": "Utvikling",
        },
    )
    assert r2.status_code == 201, r2.text

    r3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer",
        json={
            "project_id": pid,
            "worked_on": wed.isoformat(),
            "started_at": datetime(wed.year, wed.month, wed.day, 9, 0, tzinfo=UTC).isoformat(),
            "ended_at": datetime(wed.year, wed.month, wed.day, 10, 20, tzinfo=UTC).isoformat(),
            "activity": "Utvikling",
        },
    )
    assert r3.status_code == 201, r3.text

    # Weekly grid sums exact seconds -> 4.00 h / 4 t 00 min.
    week = client.get(f"/api/v1/companies/{cid}/timelister/meg/uke?dato={mon.isoformat()}").json()
    assert week["total_worked_hours"] == "4.00"
    assert week["total_worked_duration_seconds"] == 14400
    assert week["total_worked_duration_display"] == "4 t 00 min"

    # Copy previous week carries over exact 4800 s per entry (not 4788 s!).
    copied = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/kopier-forrige-uke",
        json={"target_date": next_mon.isoformat()},
    )
    assert copied.status_code == 201, copied.text
    copied_entries = copied.json()["entries"]
    assert len(copied_entries) == 3
    assert all(e["duration_seconds"] == 4800 for e in copied_entries)

    # PATCH with duration updates both duration_seconds and hours; conflicting inputs fail 422.
    eid = copied_entries[0]["id"]
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer/{eid}",
        json={"duration": "2:40"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["duration_seconds"] == 9600
    assert patched.json()["hours"] == "2.67"
    assert patched.json()["duration_display"] == "2 t 40 min"

    conflict = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer/{eid}",
        json={"hours": "2.00", "duration": "2:00"},
    )
    assert conflict.status_code == 422
    assert conflict.json()["code"] == "invalid_timer_data"

    # Live stopwatch: 09:00 -> 10:20 saves exact 4800 s (1 t 20 min).
    t0 = datetime(THIS_YEAR, 10, 15, 9, 0, 0, tzinfo=UTC)
    t1 = datetime(THIS_YEAR, 10, 15, 10, 20, 0, tzinfo=UTC)
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/stempling/start",
            json={"project_id": pid, "activity": "Klokke", "started_at": t0.isoformat()},
        ).status_code
        == 201
    )
    stopped = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/stempling/stopp",
        json={"ended_at": t1.isoformat()},
    )
    assert stopped.status_code == 201, stopped.text
    assert stopped.json()["duration_seconds"] == 4800
    assert stopped.json()["duration_display"] == "1 t 20 min"
    assert stopped.json()["amount"] == "1600.00"

    # Sub-18s stopwatch click: exact 10 s stored, legacy hours clamped to 0.01.
    t2 = datetime(THIS_YEAR, 10, 15, 11, 0, 0, tzinfo=UTC)
    t3 = datetime(THIS_YEAR, 10, 15, 11, 0, 10, tzinfo=UTC)
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/stempling/start",
            json={"project_id": pid, "activity": "Kort", "started_at": t2.isoformat()},
        ).status_code
        == 201
    )
    short_stop = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/stempling/stopp",
        json={"ended_at": t3.isoformat()},
    )
    assert short_stop.status_code == 201, short_stop.text
    assert short_stop.json()["duration_seconds"] == 10
    assert short_stop.json()["hours"] == "0.01"


# --- 4. Issue #54: bill_project_to_draft optional date_from / date_to parity ---------


def test_issue_54_bill_project_date_range_filtering_and_validation(client: TestClient) -> None:
    _, company = _setup_ehf_ready_company(client, email="issue54@example.no")
    cid = company["id"]
    customer = _create_customer(client, cid, "Periode Kunde AS")
    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "P-54",
            "name": "Månedsfakturering",
            "party_id": customer["id"],
            "default_hourly_rate": "1000.00",
            "default_tax_code": "3",
        },
    ).json()
    pid = proj["id"]

    dec1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "worked_on": f"{THIS_YEAR}-12-10",
            "hours": "3.00",
            "activity": "Konsulent",
        },
    ).json()
    dec2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "worked_on": f"{THIS_YEAR}-12-20",
            "hours": "2.00",
            "activity": "Konsulent",
        },
    ).json()
    jan1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "worked_on": f"{THIS_YEAR + 1}-01-05",
            "hours": "4.00",
            "activity": "Konsulent",
        },
    ).json()

    # Conflict: both entry_ids and date_from/date_to -> 422 invalid_timer_data.
    conflict = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={
            "entry_ids": [dec1["id"]],
            "date_from": f"{THIS_YEAR}-12-01",
            "date_to": f"{THIS_YEAR}-12-31",
        },
    )
    assert conflict.status_code == 422
    assert conflict.json()["code"] == "invalid_timer_data"

    # Inverted date_from > date_to -> 422 invalid_timer_data.
    inverted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={
            "date_from": f"{THIS_YEAR}-12-31",
            "date_to": f"{THIS_YEAR}-12-01",
        },
    )
    assert inverted.status_code == 422
    assert inverted.json()["code"] == "invalid_timer_data"

    # Empty range -> 409 nothing_to_invoice.
    empty_range = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={
            "date_from": f"{THIS_YEAR}-11-01",
            "date_to": f"{THIS_YEAR}-11-30",
            "include_expenses": False,
        },
    )
    assert empty_range.status_code == 409
    assert empty_range.json()["code"] == "nothing_to_invoice"

    # Bill ONLY December entries; January entry must remain unbilled!
    dec_bill = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={
            "date_from": f"{THIS_YEAR}-12-01",
            "date_to": f"{THIS_YEAR}-12-31",
            "include_expenses": False,
        },
    )
    assert dec_bill.status_code == 201, dec_bill.text
    assert dec_bill.json()["billed_entry_count"] == 2
    assert dec_bill.json()["billed_hours"] == "5.00"
    assert dec_bill.json()["net_total"] == "5000.00"

    # Verify January entry is still unbilled, December entries are billed.
    entries_after = client.get(
        f"/api/v1/companies/{cid}/timer/registreringer?project_id={pid}"
    ).json()
    by_id = {e["id"]: e for e in entries_after}
    assert by_id[dec1["id"]]["invoiced_document_id"] == dec_bill.json()["document_id"]
    assert by_id[dec2["id"]]["invoiced_document_id"] == dec_bill.json()["document_id"]
    assert by_id[jan1["id"]]["invoiced_document_id"] is None

    # Subsequent billing with date_from in January picks up the remaining January entry.
    jan_bill = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={"date_from": f"{THIS_YEAR + 1}-01-01", "include_expenses": False},
    )
    assert jan_bill.status_code == 201, jan_bill.text
    assert jan_bill.json()["billed_entry_count"] == 1
    assert jan_bill.json()["billed_hours"] == "4.00"
    assert jan_bill.json()["net_total"] == "4000.00"


# --- 5. Alembic migration c5d6e7f8a955 backfill & downgrade guard --------------------


def test_alembic_migration_c5d6e7f8a955_backfill_and_downgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "migration_test.db"
    db_url = f"sqlite+aiosqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    from myntos.core.config import get_settings

    get_settings.cache_clear()
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))

    try:
        # 1. Upgrade to the revision immediately preceding c5d6e7f8a955.
        command.upgrade(cfg, "b4c5d6e7f854")

        # Insert minimal parent rows and two legacy time_entry rows (1.50 h and 1.33 h).
        with sqlite3.connect(db_file) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(
                "INSERT INTO organization (id, slug, name, name_is_placeholder, created_at) "
                "VALUES (1, 'org-1', 'Org', 0, '2026-01-01T00:00:00Z')"
            )
            conn.execute(
                "INSERT INTO company "
                "(id, organization_id, name, country, currency_code, vat_registered, "
                "vat_period_type, vat_category, vat_registration_goal_hidden, "
                "vat_threshold_charitable, in_foretaksregisteret, plan, ki_enabled, "
                "agent_access_enabled, data_sharing, logo_layout, invoice_pdf_style, "
                "recurring_default_channel, is_test, created_at) "
                "VALUES (1, 1, 'Test AS', 'NO', 'NOK', 1, 'bimonthly', 'ordinary', 0, 0, "
                "0, 'gratis', 0, 0, 'none', 'top', 'standard', 'email', 0, "
                "'2026-01-01T00:00:00Z')"
            )
            conn.execute(
                "INSERT INTO time_project "
                "(id, company_id, code, name, default_hourly_rate, default_tax_code, "
                "billing_type, progress_percent, active, restrict_members, created_at) "
                "VALUES (1, 1, 'P-001', 'Prosjekt', 1200.00, '3', 'timepris', 0.00, 1, 0, "
                "'2026-01-01T00:00:00Z')"
            )
            conn.execute(
                "INSERT INTO time_entry "
                "(id, company_id, project_id, worked_on, break_minutes, hours, hourly_rate, "
                "billable, entry_kind, activity, description, created_at) "
                "VALUES "
                "(1, 1, 1, '2026-05-01', 0, 1.50, 1200.00, 1, 'normal', 'Dev', '', "
                "'2026-05-01T10:00:00Z'),"
                "(2, 1, 1, '2026-05-02', 0, 1.33, 1200.00, 1, 'normal', 'Dev', '', "
                "'2026-05-02T10:00:00Z')"
            )
            conn.commit()

        # 2. Upgrade to c5d6e7f8a955 explicitly (stays future-proof when newer migrations land).
        command.upgrade(cfg, "c5d6e7f8a955")
        with sqlite3.connect(db_file) as conn:
            rows = conn.execute(
                "SELECT id, duration_seconds FROM time_entry ORDER BY id"
            ).fetchall()
        assert rows == [(1, 5400), (2, 4788)]

        # 3. Insert an exact 1:20 row (4800 s, hours=1.33) -> downgrade must refuse!
        with sqlite3.connect(db_file) as conn:
            conn.execute(
                "INSERT INTO time_entry "
                "(id, company_id, project_id, worked_on, break_minutes, hours, duration_seconds, "
                "hourly_rate, billable, entry_kind, activity, description, created_at) "
                "VALUES (3, 1, 1, '2026-05-03', 0, 1.33, 4800, 1200.00, 1, 'normal', 'Dev', '', "
                "'2026-05-03T10:00:00Z')"
            )
            conn.commit()
        with pytest.raises(RuntimeError, match="Cannot downgrade c5d6e7f8a955"):
            command.downgrade(cfg, "b4c5d6e7f854")

        # 4. Removing the sub-decimal row lets downgrade succeed cleanly.
        with sqlite3.connect(db_file) as conn:
            conn.execute("DELETE FROM time_entry WHERE id = 3")
            conn.commit()
        command.downgrade(cfg, "b4c5d6e7f854")
        with sqlite3.connect(db_file) as conn:
            col_names = {r[1] for r in conn.execute("PRAGMA table_info(time_entry)").fetchall()}
        assert "duration_seconds" not in col_names

        # 5. Re-upgrading to c5d6e7f8a955 restores duration_seconds cleanly.
        command.upgrade(cfg, "c5d6e7f8a955")
        with sqlite3.connect(db_file) as conn:
            rows = conn.execute(
                "SELECT id, duration_seconds FROM time_entry ORDER BY id"
            ).fetchall()
        assert rows == [(1, 5400), (2, 4788)]
    finally:
        get_settings.cache_clear()
