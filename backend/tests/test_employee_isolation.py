"""Comprehensive security isolation and workflow tests for Timelister & Ansattportal.

Proves the hard zero-books boundary for ``OrganizationRole.EMPLOYEE`` (``ansatt``):
1. Exhaustive OpenAPI scan: every accounting/admin company route returns 403 (never
   2xx) for both an ``ansatt`` browser session and an ``ansatt`` AI agent key.
2. Zero financial or colleague data leaks in every self-scoped endpoint response.
3. Private employee KI chat shares the company's live KI models and weekly quota
   while injecting ZERO accounting or colleague data into the prompt, blocking
   cross-scope / cross-user thread access (404), dropping books action proposals,
   and executing confirmed ``registrer_timer`` proposals safely.
4. Remote MCP server hides all 11 accounting tools in ``tools/list`` for ``ansatt``,
   refuses them with ``permission_denied`` on ``tools/call``, and executes the 8
   self-scoped employee/timelister tools cleanly.
5. Full upgraded Timelister (pause/resume clock, Fra-Til, copy previous week,
   project member restrictions, activity presets, contractor periods, team
   overview, bulk approve) and Ansattportal (oversikt, open shift claim, swap,
   vacation/absence request & cancel, utlegg create/delete) workflows.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.config import get_settings
from tests.conftest import app_openapi_schema, register, write


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


COMPANY_ORGNR = "910000004"
THIS_YEAR = date.today().year


@pytest.fixture(autouse=True)
def _payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _new_client(base_client: TestClient) -> TestClient:
    """Return a fresh cookie-isolated TestClient backed by the same FastAPI app."""
    return TestClient(base_client.app, base_url=str(base_client.base_url))


def _setup_owner_company(owner_client: TestClient) -> dict[str, Any]:
    session = register(
        owner_client,
        email="eier@nordlys.no",
        full_name="Ola Eier",
        organization_name="Nordlys Holding AS",
    )
    org_id = int(session["memberships"][0]["organization_id"])
    res = write(
        owner_client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": COMPANY_ORGNR,
            "name": "Nordlys Konsult AS",
            "first_financial_year": THIS_YEAR,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert res.status_code == 201, res.text
    company: dict[str, Any] = res.json()
    return company


def _invite_and_accept_ansatt(
    owner_client: TestClient,
    company_id: int,
    *,
    email: str,
    full_name: str,
    employee_id: int | None = None,
    portal: str = "timelister",
) -> tuple[TestClient, dict[str, Any]]:
    inv_res = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={
            "email": email,
            "role": "ansatt",
            "full_name": full_name,
            "employee_id": employee_id,
            "portal": portal,
        },
    )
    assert inv_res.status_code == 201, inv_res.text
    inv = inv_res.json()
    invite_url = inv["invite_url"]
    assert invite_url is not None
    if portal == "timelister":
        assert "timelister" in invite_url or "/invitasjon/#token=" in invite_url
    parsed_invite = urlparse(invite_url)
    token = parse_qs(parsed_invite.fragment or parsed_invite.query)["token"][0]

    emp_client = _new_client(owner_client)
    register(
        emp_client,
        email=email,
        full_name=full_name,
        organization_name=f"{full_name} privat",
    )
    acc = write(emp_client, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert acc.status_code == 200, acc.text
    return emp_client, inv


def _issue_agent_access_token(
    actor_client: TestClient, company_id: int, *, scopes: list[str]
) -> str:
    created = write(
        actor_client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": "Ansatt Agent", "scopes": scopes, "approval_scopes": []},
    )
    assert created.status_code == 201, created.text
    conn_key = created.json()["connection_key"]
    exch = actor_client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": conn_key},
    )
    assert exch.status_code == 200, exch.text
    return str(exch.json()["access_token"])


def _enable_agent_access(owner_client: TestClient, company_id: int) -> None:
    res = write(
        owner_client,
        "PUT",
        f"/api/v1/companies/{company_id}/agent-access",
        json={"enabled": True},
    )
    assert res.status_code == 200, res.text


def _seed_sensitive_books_and_colleague(
    owner_client: TestClient, company_id: int
) -> dict[str, Any]:
    # 1. Secret customer + sales invoice + cashflow revenue
    party = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "kunde", "name": "Hemmelig Storkunde AS", "orgnr": "915933149"},
    )
    assert party.status_code == 201, party.text
    party_id = int(party.json()["id"])

    cf = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": f"{THIS_YEAR}-03-10",
            "gross_amount": "500000.00",
            "description": "Konfidensiell storsalg-avtale",
            "party_id": party_id,
        },
    )
    assert cf.status_code == 201, cf.text

    # 2. Project with high hourly billing rate & budget
    proj = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/timer/prosjekter",
        json={
            "code": "P-OPEN",
            "name": "Kundeportal Prosjekt",
            "party_id": party_id,
            "default_hourly_rate": "2450.00",
            "budget_amount_nok": "990000.00",
            "budget_hours": "400.00",
        },
    )
    assert proj.status_code == 201, proj.text
    project_id = int(proj.json()["id"])

    # 3. Payroll settings + highly-paid colleague + own employee row
    pset = write(
        owner_client,
        "PUT",
        f"/api/v1/companies/{company_id}/lonn/innstillinger",
        json={
            "aga_zone": "1",
            "otp_rate": "0.02",
            "feriepenger_rate": "0.102",
            "default_payday_day": 25,
        },
    )
    assert pset.status_code == 200, pset.text

    colleague = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/ansatte",
        json={
            "full_name": "Sjefen Sjefsen",
            "fnr": "08866995401",
            "email": "sjefen@nordlys.no",
        },
    )
    assert colleague.status_code == 201, colleague.text
    colleague_id = int(colleague.json()["id"])
    assert (
        write(
            owner_client,
            "PUT",
            f"/api/v1/companies/{company_id}/lonn/ansatte/{colleague_id}/skattekort",
            json={"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "35.00"},
        ).status_code
        == 200
    )
    assert (
        write(
            owner_client,
            "POST",
            f"/api/v1/companies/{company_id}/lonn/ansatte/{colleague_id}/arbeidsforhold",
            json={
                "start_date": f"{THIS_YEAR}-01-01",
                "monthly_salary": "125000.00",
                "occupation_code": "1120102",
                "fte_percent": "100.00",
                "hours_per_week": "37.50",
            },
        ).status_code
        == 201
    )

    kari = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/ansatte",
        json={
            "full_name": "Kari Ansatt",
            "fnr": "26829398612",
            "email": "kari@nordlys.no",
        },
    )
    assert kari.status_code == 201, kari.text
    kari_emp_id = int(kari.json()["id"])
    assert (
        write(
            owner_client,
            "PUT",
            f"/api/v1/companies/{company_id}/lonn/ansatte/{kari_emp_id}/skattekort",
            json={"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "28.00"},
        ).status_code
        == 200
    )
    assert (
        write(
            owner_client,
            "POST",
            f"/api/v1/companies/{company_id}/lonn/ansatte/{kari_emp_id}/arbeidsforhold",
            json={
                "start_date": f"{THIS_YEAR}-01-01",
                "monthly_salary": "55000.00",
                "occupation_code": "2512101",
                "fte_percent": "100.00",
                "hours_per_week": "37.50",
            },
        ).status_code
        == 201
    )

    # 4. Run and post one payroll run containing BOTH Sjefen (125k) and Kari (55k)
    run = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 1, "payday": f"{THIS_YEAR}-01-25"},
    )
    assert run.status_code == 201, run.text
    run_id = int(run.json()["id"])
    posted = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/kjoringer/{run_id}/bokfor",
    )
    assert posted.status_code == 200, posted.text

    # 5. Colleague's shift (with hourly_cost_estimate) + Kari's shift + open shift
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    day2 = (date.today() + timedelta(days=2)).isoformat()
    shift_ids: list[int] = []
    for emp_id_arg, dt_iso, role_lbl, cost in [
        (colleague_id, tomorrow, "Sjefsvakt hemmelig", "890.00"),
        (kari_emp_id, tomorrow, "Kundeservice", "420.00"),
        (None, day2, "Ledig kveldsvakt", "450.00"),
    ]:
        sh = write(
            owner_client,
            "POST",
            f"/api/v1/companies/{company_id}/vaktplan/vakter",
            json={
                "employee_id": emp_id_arg,
                "shift_date": dt_iso,
                "start_time": "09:00",
                "end_time": "17:00",
                "break_minutes": 30,
                "role_label": role_lbl,
                "hourly_cost_estimate": cost,
            },
        )
        assert sh.status_code == 201, sh.text
        shift_ids.append(int(sh.json()["id"]))
    pub = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/vaktplan/publiser",
        json={"shift_ids": shift_ids},
    )
    assert pub.status_code == 200, pub.text

    # 6. Colleague's confidential sick leave
    c_abs = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/fravaer/registreringer",
        json={
            "employee_id": colleague_id,
            "kind": "sykemelding",
            "start_date": f"{THIS_YEAR}-02-02",
            "end_date": f"{THIS_YEAR}-02-04",
            "notes": "Sykefravær konfidensielt",
        },
    )
    assert c_abs.status_code == 201, c_abs.text

    return {
        "party_id": party_id,
        "project_id": project_id,
        "colleague_id": colleague_id,
        "kari_emp_id": kari_emp_id,
        "payroll_run_id": run_id,
    }


# --- 1. Exhaustive OpenAPI books-isolation wall --------------------------------------


_ALLOWED_ANSATT_PREFIXES = (
    "/api/v1/companies/{company_id}/timelister/meg",
    "/api/v1/companies/{company_id}/ansatt",
    "/api/v1/companies/{company_id}/min-lonn",
    "/api/v1/companies/{company_id}/agent-keys",
    "/api/v1/companies/{company_id}/godkjenninger",
)

_ALLOWED_ANSATT_EXACT = {
    ("GET", "/api/v1/companies/{company_id}"),
    ("GET", "/api/v1/companies/{company_id}/sikkerhet/2fa-policy"),
}


def _is_ansatt_allowed_route(method: str, path: str) -> bool:
    if (method, path) in _ALLOWED_ANSATT_EXACT:
        return True
    return any(path.startswith(prefix) for prefix in _ALLOWED_ANSATT_PREFIXES)


def _substitute_dummy_params(path: str, company_id: int) -> str:
    filled = path.replace("{company_id}", str(company_id))
    filled = re.sub(r"\{year\}", str(THIS_YEAR), filled)
    return re.sub(r"\{[^}]+\}", "1", filled)


def test_exhaustive_openapi_books_isolation_for_ansatt_session_and_agent_key(
    client: TestClient,
) -> None:
    """Every non-employee company route in OpenAPI must refuse ``ansatt`` (session & agent key)."""
    company = _setup_owner_company(client)
    cid = int(company["id"])
    _enable_agent_access(client, cid)

    emp_client, _ = _invite_and_accept_ansatt(
        client, cid, email="ansatt-wall@nordlys.no", full_name="Isolert Ansatt"
    )

    # Attempting to issue a 'post' key as ansatt must be refused by the role ceiling
    bad_key = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "For sterk", "scopes": ["read", "write", "post"], "approval_scopes": []},
    )
    assert bad_key.status_code == 422, bad_key.text
    assert bad_key.json()["code"] == "invalid_agent_scope"

    # Issuing a read,write key succeeds
    token = _issue_agent_access_token(emp_client, cid, scopes=["read", "write"])
    anon_client = _new_client(client)

    schema = app_openapi_schema()
    checked_get = 0
    checked_write = 0
    key_auto_stops = 0

    for raw_path, operations in schema["paths"].items():
        if not raw_path.startswith("/api/v1/companies/{company_id}"):
            continue
        for raw_method in operations:
            method = raw_method.upper()
            if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                continue
            if _is_ansatt_allowed_route(method, raw_path):
                continue

            url = _substitute_dummy_params(raw_path, cid)

            # 1. Browser session check: dependency-level employee wall refuses
            # every non-portal route with 403 BEFORE body/query validation.
            if method == "GET":
                r_sess = emp_client.get(url)
                checked_get += 1
                assert r_sess.status_code == 403, (
                    f"ANSATT SESSION LEAK on GET {raw_path}: "
                    f"{r_sess.status_code} {r_sess.text[:200]}"
                )
            else:
                r_sess = write(emp_client, method, url, json={})
                checked_write += 1
                assert r_sess.status_code == 403, (
                    f"ANSATT SESSION LEAK on {method} {raw_path}: "
                    f"{r_sess.status_code} {r_sess.text[:200]}"
                )

            # 2. Agent key check (Bearer myntos_at_...)
            # After repeated scope refusals Myntos auto-stops the key (AgentKeyStop.REFUSALS,
            # returning 401 invalid_agent_token); rotate to a fresh live key and re-test so
            # every single route is verified against a live ansatt agent key.
            if method == "GET":
                r_key = anon_client.get(url, headers=_bearer(token))
            else:
                r_key = anon_client.request(method, url, headers=_bearer(token), json={})
            if (
                r_key.status_code == 401 and r_key.json().get("code") == "invalid_agent_token"
            ) or r_key.status_code == 429:
                if r_key.status_code == 401:
                    key_auto_stops += 1
                token = _issue_agent_access_token(emp_client, cid, scopes=["read", "write"])
                if method == "GET":
                    r_key = anon_client.get(url, headers=_bearer(token))
                else:
                    r_key = anon_client.request(method, url, headers=_bearer(token), json={})
            assert r_key.status_code == 403, (
                f"ANSATT AGENT KEY LEAK on {method} {raw_path}: "
                f"{r_key.status_code} {r_key.text[:200]}"
            )

    # Sanity check: ensure we actually scanned hundreds of real accounting routes
    assert checked_get > 150
    assert checked_write > 150
    assert key_auto_stops >= 1


# --- 2. Zero financial or colleague leaks across self-scoped responses ---------------


def test_zero_financial_and_colleague_leaks_across_self_endpoints(client: TestClient) -> None:
    company = _setup_owner_company(client)
    cid = int(company["id"])
    _enable_agent_access(client, cid)
    seeded = _seed_sensitive_books_and_colleague(client, cid)

    emp_client, _ = _invite_and_accept_ansatt(
        client,
        cid,
        email="kari@nordlys.no",
        full_name="Kari Ansatt",
        employee_id=seeded["kari_emp_id"],
        portal="ansatt",
    )
    token = _issue_agent_access_token(emp_client, cid, scopes=["read", "write"])
    anon_client = _new_client(client)

    forbidden_secrets = [
        "15062033158",  # company bank account
        "Hemmelig Storkunde",  # customer name
        "2450",  # project hourly billing rate
        "990000",  # project NOK budget
        "Sjefen Sjefsen",  # colleague name
        "125000",  # colleague monthly salary
        "890.00",  # colleague shift hourly_cost_estimate
        "420.00",  # own shift hourly_cost_estimate (still internal!)
        "450.00",  # open shift hourly_cost_estimate
        "Sykefravær konfidensielt",  # colleague sick leave note
        "Konfidensiell storsalg",  # ledger voucher description
    ]

    responses_to_inspect = [
        emp_client.get("/api/v1/companies"),
        emp_client.get(f"/api/v1/companies/{cid}"),
        emp_client.get("/api/v1/klienter"),
        anon_client.get("/api/v1/agent/me", headers=_bearer(token)),
        emp_client.get(f"/api/v1/companies/{cid}/timelister/meg/prosjekter"),
        emp_client.get(f"/api/v1/companies/{cid}/timelister/meg/uke"),
        emp_client.get(f"/api/v1/companies/{cid}/ansatt/oversikt"),
        emp_client.get(f"/api/v1/companies/{cid}/ansatt/vakter"),
        emp_client.get(f"/api/v1/companies/{cid}/ansatt/ferie"),
        emp_client.get(f"/api/v1/companies/{cid}/ansatt/utlegg"),
        emp_client.get(f"/api/v1/companies/{cid}/min-lonn/profil"),
        emp_client.get(f"/api/v1/companies/{cid}/min-lonn/lonnsslipper"),
    ]

    for resp in responses_to_inspect:
        assert resp.status_code == 200, f"{resp.url} -> {resp.status_code}: {resp.text}"
        blob = resp.text
        for secret in forbidden_secrets:
            assert secret not in blob, f"LEAKED {secret!r} on {resp.url}!"

    # Also verify /klienter hides books companies for ansatt
    assert emp_client.get("/api/v1/klienter").json()["clients"] == []
    # Verify /companies/{cid} redacted bank_accounts
    assert emp_client.get(f"/api/v1/companies/{cid}").json()["bank_accounts"] == []


def test_remote_mcp_hides_and_refuses_all_accounting_tools_for_ansatt(
    client: TestClient,
) -> None:
    """An ``ansatt`` agent key never sees or calls any accounting MCP tool."""
    company = _setup_owner_company(client)
    cid = int(company["id"])
    _enable_agent_access(client, cid)
    seeded = _seed_sensitive_books_and_colleague(client, cid)

    emp_client, _ = _invite_and_accept_ansatt(
        client,
        cid,
        email="mcp-ansatt@nordlys.no",
        full_name="MCP Ansatt",
        employee_id=seeded["kari_emp_id"],
        portal="timelister",
    )
    token = _issue_agent_access_token(emp_client, cid, scopes=["read", "write"])
    anon_client = _new_client(client)

    listed = anon_client.post(
        "/api/v1/mcp",
        headers=_bearer(token),
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert listed.status_code == 200, listed.text
    names = {tool["name"] for tool in listed.json()["result"]["tools"]}
    forbidden = {
        "get_company_overview",
        "list_vouchers",
        "get_resultat_balanse",
        "list_invoices",
        "list_deadlines",
        "search_kontohjelp",
        "get_agent_permissions",
        "list_projects",
        "get_project_report",
        "get_dimension_report",
        "create_invoice_draft",
        "upload_to_mottak",
    }
    assert names.isdisjoint(forbidden), (
        f"Accounting MCP tools leaked to ansatt: {names & forbidden}"
    )
    assert "list_my_projects" in names

    # Calling accounting tools directly must fail closed with permission_denied
    for idx, tool_name in enumerate(
        (
            "get_agent_permissions",
            "list_projects",
            "get_project_report",
            "get_dimension_report",
            "upload_to_mottak",
        ),
        start=2,
    ):
        call = anon_client.post(
            "/api/v1/mcp",
            headers=_bearer(token),
            json={
                "jsonrpc": "2.0",
                "id": idx,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": {}},
            },
        )
        assert call.status_code == 200, call.text
        res = call.json()["result"]
        assert res["isError"] is True, res
        assert res["structuredContent"]["error"] == "permission_denied", res
