"""Regression tests for be-ledger-cashflow pass 3 audit fixes.

Covers:
- Composite cashflow total gross exceeding MAX_DECIMAL_EXPONENT returns 422 (not 500 PostingError),
  including immediate 422 at the agent approval gate
- Bulk import preview-vs-booking parity for unseeded farm-addon (landbruk) secondary accounts
  (e.g. 4457 Kalk, 3430 Arealtilskudd grovfôr) when referenced directly or via Konto override
- Bulk import explicit Konto column resetting category override when Kategori is a secondary acct
- Bulk import locked-period subledger (1500/2400) row not depleting unallocated balance budget for
  later open-month rows
- Bulk import vat_only (code 14/15) reporting effective account 2710 matching the actual posted line
- Bulk import >15 leading blank rows followed by banner + header discovery with exact row numbers
- Net-outgoing composite cashflow entries (POST & PUT) containing an INN sales line scheduling
  MVA threshold push notifications
- PATCH /autopost/regler/{rule_id} explicitly clearing all three matchers rejected immediately
  with 422 at the agent approval gate (not 202 approval_pending)
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.domain.ledger.cashflow_import.parsing import _extract_from_row_iter
from myntos.domain.ledger.models import Company
from myntos.domain.notifications import mva_threshold as mva_threshold_notifications
from tests.conftest import agent_header, register, write
from tests.test_cashflow_api import OTHER_ORGNR, THIS_YEAR

ORGNR = "910000004"


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORGNR,
    name: str = "Audit Pass3 AS",
    organisation_form: str = "AS",
    vat_registered: bool = True,
) -> dict[str, Any]:
    session = register(client, email=email, full_name="Kari Nordmann")
    org_id = session["memberships"][0]["organization_id"]
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "organisation_form": organisation_form,
            "first_financial_year": THIS_YEAR,
            "vat_registered": vat_registered,
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


# --- 1. Composite total gross overflow -> 422 (never 500 PostingError) ---------------


def test_composite_total_gross_overflow_returns_422_for_session_and_agent_gate(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p3-comp-overflow@example.no")["id"]
    huge_line = {"type_code": "kontorrekvisita", "gross_amount": "1000000000000000.00"}
    payload = {
        "occurred_on": f"{THIS_YEAR}-03-10",
        "description": "Ti linjer over grensen",
        "lines": [huge_line for _ in range(10)],
    }

    # Direct POST /cashflow/sammensatt -> clean 422 (never 500 PostingError).
    direct = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/sammensatt", json=payload)
    assert direct.status_code == 422, direct.text

    # Agent key with approval_scopes must also receive immediate 422 (not 202 approval_pending).
    hdr = agent_header(client, cid, scopes=("read",), approval_scopes=("write", "post"))
    via_agent = client.post(
        f"/api/v1/companies/{cid}/cashflow/sammensatt",
        headers=hdr,
        json=payload,
    )
    assert via_agent.status_code == 422, via_agent.text

    # PUT /cashflow/sammensatt/{voucher_id} also rejects cleanly with 422.
    orig = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-03-10",
            "gross_amount": "100.00",
            "description": "Opprinnelig",
        },
    )
    assert orig.status_code == 201
    vid = orig.json()["id"]
    edited = write(
        client, "PUT", f"/api/v1/companies/{cid}/cashflow/sammensatt/{vid}", json=payload
    )
    assert edited.status_code == 422, edited.text


# --- 2. Bulk import farm secondary accounts & explicit Konto reset -------------------


def test_bulk_import_auto_seeds_farm_secondary_accounts_and_honors_konto_reset(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p3-farm-imp@example.no", vat_registered=True)["id"]
    # Simulate a farm enabled via næringskode (landbruk=None + naeringskode="01.410")
    # whose LANDBRUK_ACCOUNTS rows have not been materialized in Account yet.
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _set_farm_industry_code() -> None:
        async with sessions() as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            assert company is not None
            company.industry_code = "01.410"
            await db.commit()

    assert client.portal is not None
    client.portal.call(_set_farm_industry_code)

    csv_data = (
        "Dato;Retning;Kategori;Konto;Beskrivelse;Beløp inkl. mva;MVA-kode;Betalt via\n"
        # 1. Farm secondary account 4457 (Kalk) typed directly in Kategori (no dedicated type).
        f"{THIS_YEAR}-04-01;Ut;4457;;Kalk til eng;1250,00;1;Bankkonto\n"
        # 2. Farm secondary income account 3430 via general category + Konto override.
        f"{THIS_YEAR}-04-02;Inn;Annen inntekt;3430;Arealtilskudd grovfôr;5000,00;0;Bankkonto\n"
        # 3. Secondary account 5900 in Kategori explicitly reset back to 7790 in Konto column.
        f"{THIS_YEAR}-04-03;Ut;5900;7790;Konto overstyrer kategori;500,00;0;Bankkonto\n"
    ).encode()

    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("farm.csv", csv_data, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    pbody = prev.json()
    assert pbody["valid_count"] == 3
    assert pbody["error_count"] == 0
    assert [r["account_number"] for r in pbody["rows"]] == ["4457", "3430", "7790"]

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import",
        files={"file": ("farm.csv", csv_data, "text/csv")},
    )
    assert booked.status_code == 200, booked.text
    bbody = booked.json()
    assert bbody["booked_count"] == 3
    assert bbody["error_count"] == 0
    assert [r["account_number"] for r in bbody["rows"]] == ["4457", "3430", "7790"]


# --- 3. Locked-period subledger row does not consume unallocated budget --------------


def test_locked_period_subledger_row_does_not_deplete_unallocated_budget(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p3-sub-lock@example.no", vat_registered=True)["id"]

    # Post an opening balance with 1000 kr unallocated (party_id IS NULL) on 1500.
    ob = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "year": THIS_YEAR,
            "lines": [
                {"account_number": "1500", "debit": "1000.00", "credit": "0.00"},
                {"account_number": "2050", "debit": "0.00", "credit": "1000.00"},
            ],
        },
    )
    assert ob.status_code == 201, ob.text

    # Lock January so Row 1 fails period-lock validation while Row 2 in February is open.
    lock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": THIS_YEAR, "maaned": 1, "notat": "Avstemt januar"},
    )
    assert lock.status_code == 200, lock.text

    csv_data = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Motpart;Betalt via\n"
        f"{THIS_YEAR}-01-15;Inn;kundefordring_oppgjor;Låst måned;800,00;0;;Bankkonto\n"
        f"{THIS_YEAR}-02-15;Inn;kundefordring_oppgjor;Åpen måned;800,00;0;;Bankkonto\n"
    ).encode()

    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        params={"create_missing_parties": "false"},
        files={"file": ("sub_lock.csv", csv_data, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    rows = prev.json()["rows"]
    assert rows[0]["status"] == "error"
    assert rows[1]["status"] == "preview", f"Open-month row should remain valid: {rows[1]}"

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import",
        params={"create_missing_parties": "false"},
        files={"file": ("sub_lock.csv", csv_data, "text/csv")},
    )
    assert booked.status_code == 200, booked.text
    assert booked.json()["booked_count"] == 1
    assert booked.json()["error_count"] == 1
    assert booked.json()["rows"][1]["status"] == "booked"


# --- 4. Bulk import vat_only (code 14) reports actual 2710 account -------------------


def test_bulk_import_vat_only_code_reports_input_vat_account_2710(client: TestClient) -> None:
    cid = _setup_company(client, email="p3-vat-only@example.no", vat_registered=True)["id"]
    csv_data = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Betalt via\n"
        f"{THIS_YEAR}-04-10;Ut;Varekjøp;Tollpass mva;2500,00;14;Bankkonto\n"
    ).encode()

    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("tollpass.csv", csv_data, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["rows"][0]["status"] == "preview"
    assert prev.json()["rows"][0]["account_number"] == "2710"

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import",
        files={"file": ("tollpass.csv", csv_data, "text/csv")},
    )
    assert booked.status_code == 200, booked.text
    row = booked.json()["rows"][0]
    assert row["status"] == "booked"
    assert row["account_number"] == "2710"


# --- 5. >15 leading blank rows followed by banner + header row -----------------------


def test_extract_from_row_iter_finds_header_after_leading_blanks_and_banner() -> None:
    rows = [[""] for _ in range(18)] + [
        ["Regnskap 2026 - eksport"],
        ["Tips: ikke endre overskriftene"],
        ["Dato", "Retning", "Kategori", "Beløp inkl. mva"],
        [f"{THIS_YEAR}-05-01", "Ut", "Varekjøp", "500,00"],
    ]
    headers, parsed = _extract_from_row_iter(rows)
    assert "dato" in headers
    assert len(parsed) == 1
    assert parsed[0][0] == 22


# --- 6. Net-outgoing composite entry with INN line schedules MVA threshold push ------


def test_net_outgoing_composite_with_incoming_line_schedules_mva_threshold_push(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = _setup_company(
        client, email="p3-comp-mva-push@example.no", orgnr=OTHER_ORGNR, vat_registered=False
    )["id"]
    pushes: list[int] = []

    async def spy_push(db: Any, request: Any, background: Any, *, company: Any) -> None:
        pushes.append(company.id)

    monkeypatch.setattr(mva_threshold_notifications, "schedule_mva_threshold_push", spy_push)

    # POST composite: 60 000 INN sale netted against 70 000 UT purchase -> net direction UT.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/sammensatt",
        json={
            "occurred_on": date(THIS_YEAR, 4, 15).isoformat(),
            "description": "Avregning med motregnet kjøp",
            "lines": [
                {"type_code": "salg_utenfor_loven", "gross_amount": "60000.00"},
                {"type_code": "varekjop", "gross_amount": "70000.00"},
            ],
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["direction"] == "ut"
    assert pushes == [cid]

    # PUT composite edit with net direction UT and INN sale line also triggers push.
    pushes.clear()
    edited = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/sammensatt/{created.json()['id']}",
        json={
            "occurred_on": date(THIS_YEAR, 4, 16).isoformat(),
            "description": "Rettet avregning",
            "lines": [
                {"type_code": "salg_utenfor_loven", "gross_amount": "65000.00"},
                {"type_code": "varekjop", "gross_amount": "75000.00"},
            ],
        },
    )
    assert edited.status_code == 201, edited.text
    assert edited.json()["direction"] == "ut"
    assert pushes == [cid]

    # Purely outgoing composite entry does NOT trigger MVA threshold push.
    pushes.clear()
    pure_out = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/sammensatt",
        json={
            "occurred_on": date(THIS_YEAR, 4, 17).isoformat(),
            "description": "To rene utgifter",
            "lines": [
                {"type_code": "kontorrekvisita", "gross_amount": "100.00"},
                {"type_code": "bankgebyr", "gross_amount": "50.00"},
            ],
        },
    )
    assert pure_out.status_code == 201, pure_out.text
    assert pushes == []


# --- 7. PATCH /autopost/regler/{rule_id} clearing all matchers -> immediate 422 ------


def test_patch_autopost_rule_clearing_all_matchers_rejected_immediately_at_approval_gate(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p3-ap-patch-matchers@example.no")["id"]
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/regler",
        json={"supplier_name_contains": "Lev AS", "account_number": "6800", "tax_code": "1"},
    )
    assert created.status_code == 201
    rule_id = created.json()["id"]

    hdr = agent_header(client, cid, scopes=("read", "write"))
    for bad_patch in (
        {"supplier_orgnr": None, "supplier_name_contains": None, "line_keyword": None},
        {"supplier_orgnr": "  ", "supplier_name_contains": "", "line_keyword": "   "},
    ):
        resp = client.patch(
            f"/api/v1/companies/{cid}/autopost/regler/{rule_id}",
            headers=hdr,
            json=bad_patch,
        )
        assert resp.status_code == 422, f"Expected immediate 422 for {bad_patch}: {resp.text}"

    # Clearing only one matcher while leaving another untouched still passes validation
    # (held as 202 approval_pending for agent key because always_approve=True).
    ok_partial = client.patch(
        f"/api/v1/companies/{cid}/autopost/regler/{rule_id}",
        headers=hdr,
        json={"supplier_orgnr": None, "priority": 50},
    )
    assert ok_partial.status_code == 202, ok_partial.text
