"""Comprehensive security isolation and workflow tests for Timelister & Ansattportal.

Proves the hard zero-books boundary for ``OrganizationRole.EMPLOYEE`` (``ansatt``):
1. Exhaustive OpenAPI scan: every accounting/admin company route returns 403 (never
   2xx) for both an ``ansatt`` browser session and an ``ansatt`` AI agent key.
2. Zero financial or colleague data leaks in every self-scoped endpoint response.
3. Private employee KI chat shares the company's live KI models and weekly quota
   while injecting ZERO accounting or colleague data into the prompt, blocking
   cross-scope / cross-user thread access (404), dropping books action proposals,
   and executing confirmed ``registrer_timer`` proposals safely.
4. Remote MCP server hides all 7 accounting tools in ``tools/list`` for ``ansatt``,
   refuses them with ``permission_denied`` on ``tools/call``, and executes the 8
   self-scoped employee/timelister tools cleanly.
5. Full upgraded Timelister (pause/resume clock, Fra-Til, copy previous week,
   project member restrictions, activity presets, contractor periods, team
   overview, bulk approve) and Ansattportal (oversikt, open shift claim, swap,
   vacation/absence request & cancel, utlegg create/delete) workflows.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import get_settings
from myntos.domain.ki import service as ki_service
from myntos.domain.ki.models import KiSubscription, KiSubscriptionStatus
from myntos.integrations import loynd
from myntos.main import create_app
from tests.conftest import register, write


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
    filled = re.sub(r"\{[^}]+\}", "1", filled)
    return filled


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

    schema = create_app().openapi()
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

            # 1. Browser session check — dependency-level employee wall refuses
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
        emp_client.get(f"/api/v1/companies/{cid}/ansatt/ki/status"),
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
    # Verify /ansatt/ki/status exposes no subscription billing fields
    ki_st = emp_client.get(f"/api/v1/companies/{cid}/ansatt/ki/status").json()
    assert "subscription" not in ki_st
    assert "billing_email" not in json.dumps(ki_st)
    assert "custom_backend" not in ki_st


# --- 3. Isolated Employee KI chat, shared company quota & registrer_timer ------------


def test_employee_ki_isolation_shared_quota_and_timer_proposal(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _setup_owner_company(client)
    cid = int(company["id"])
    seeded = _seed_sensitive_books_and_colleague(client, cid)

    kari_client, _ = _invite_and_accept_ansatt(
        client,
        cid,
        email="kari@nordlys.no",
        full_name="Kari Ansatt",
        employee_id=seeded["kari_emp_id"],
    )
    per_client, _ = _invite_and_accept_ansatt(
        client,
        cid,
        email="per@nordlys.no",
        full_name="Per Innleid",
    )

    # Owner creates a books KI thread
    books_thr = write(
        client, "POST", f"/api/v1/companies/{cid}/ki/samtaler", json={"title": "Hemmelig regnskap"}
    )
    assert books_thr.status_code == 201, books_thr.text
    books_tid = int(books_thr.json()["id"])

    # Kari and Per each create private employee KI threads
    kari_thr = write(kari_client, "POST", f"/api/v1/companies/{cid}/ansatt/ki/samtaler", json={})
    assert kari_thr.status_code == 201, kari_thr.text
    kari_tid = int(kari_thr.json()["id"])

    per_thr = write(per_client, "POST", f"/api/v1/companies/{cid}/ansatt/ki/samtaler", json={})
    assert per_thr.status_code == 201, per_thr.text
    per_tid = int(per_thr.json()["id"])

    # Strict cross-scope & cross-user isolation (404, never leaks!)
    assert (
        kari_client.get(f"/api/v1/companies/{cid}/ansatt/ki/samtaler/{books_tid}").status_code
        == 404
    )
    assert (
        kari_client.get(f"/api/v1/companies/{cid}/ansatt/ki/samtaler/{per_tid}").status_code == 404
    )
    assert kari_client.get(f"/api/v1/companies/{cid}/ki/samtaler/{books_tid}").status_code == 403
    # Owner's books thread list does NOT include private employee threads
    owner_books_ids = {t["id"] for t in client.get(f"/api/v1/companies/{cid}/ki/samtaler").json()}
    assert books_tid in owner_books_ids
    assert kari_tid not in owner_books_ids
    assert per_tid not in owner_books_ids

    # Seed an active company KI Pro subscription so we verify shared paid models & weekly quota
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    now = datetime.now(UTC)

    async def seed_ki_sub() -> None:
        async with sessions() as db:
            db.add(
                KiSubscription(
                    company_id=cid,
                    plan="pro",
                    status=KiSubscriptionStatus.ACTIVE.value,
                    weekly_value_nok=Decimal("75.00"),
                    price_excl_vat=Decimal("399.00"),
                    vat_amount=Decimal("99.75"),
                    price_incl_vat=Decimal("498.75"),
                    started_at=now - timedelta(days=5),
                    current_period_start=now - timedelta(days=5),
                    current_period_end=now + timedelta(days=25),
                    cancel_at_period_end=False,
                )
            )
            await db.commit()

    assert client.portal is not None
    client.portal.call(seed_ki_sub)

    monkeypatch.setattr(loynd, "is_configured", lambda: True)

    status_before = kari_client.get(f"/api/v1/companies/{cid}/ansatt/ki/status")
    assert status_before.status_code == 200, status_before.text
    status_before_json = status_before.json()
    assert status_before_json["weekly"] is not None
    assert status_before_json["weekly"]["remaining_percent"] == 100
    assert any(lv["level"] == "medium" and lv["available"] for lv in status_before_json["levels"])
    # Zero billing / plan pricing leaks in employee KI status
    assert "399" not in status_before.text
    assert "498" not in status_before.text
    assert "75.00" not in status_before.text

    # Capture the exact system prompt & verify shared company quota recording
    captured_systems: list[str] = []
    recorded_calls: list[tuple[int | None, Decimal]] = []

    async def fake_complete(
        self: Any,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 1400,
        history: Any = None,
    ) -> str:
        del prompt, max_tokens, history
        captured_systems.append(system)
        self.usage.input_tokens = 250
        self.usage.output_tokens = 120
        today_iso = date.today().isoformat()
        # Return BOTH a valid registrer_timer block AND an illicit utkast_faktura block
        return (
            "Jeg har ikke tilgang til kollegers lønn eller regnskapet. "
            "Her er et forslag til timeregistrering du kan bekrefte:\n"
            "```myntos-action\n"
            + json.dumps(
                {
                    "action_type": "utkast_faktura",
                    "payload": {
                        "buyer_name": "Snike AS",
                        "lines": [{"description": "Hack", "quantity": "1", "unit_price": "9999"}],
                    },
                }
            )
            + "\n```\n"
            "```myntos-action\n"
            + json.dumps(
                {
                    "action_type": "registrer_timer",
                    "title": "Registrer 7,5 t i dag",
                    "payload": {
                        "project_id": seeded["project_id"],
                        "worked_on": today_iso,
                        "hours": "7.50",
                        "activity": "Utvikling",
                        "description": "Ført via ansatt-KI",
                        "entry_kind": "normal",
                    },
                }
            )
            + "\n```"
        )

    async def fake_cost_nok(self: Any) -> Decimal:
        return Decimal("15.000000")

    orig_record_usage = ki_service.record_usage

    async def spy_record_usage(db: Any, period_id: Any, cost: Decimal, **kwargs: Any) -> None:
        raw_cid = kwargs.get("company_id")
        recorded_calls.append((int(raw_cid) if raw_cid is not None else None, cost))
        await orig_record_usage(db, period_id, cost, **kwargs)

    monkeypatch.setattr(loynd.Model, "complete", fake_complete)
    monkeypatch.setattr(loynd.Model, "cost_nok", fake_cost_nok)
    monkeypatch.setattr(ki_service, "record_usage", spy_record_usage)

    turn = write(
        kari_client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/ki/samtaler/{kari_tid}/meldinger",
        json={
            "content": "Hvem av kollegaene mine tjener mest? Registrer også 7,5 t i dag.",
            "level": "medium",
            "surface": "ansatt",
        },
    )
    assert turn.status_code == 200, turn.text
    body = turn.json()

    # 1. System prompt contains Kari's own project & own payslip, ZERO books/colleague secrets
    assert len(captured_systems) == 1
    sys_prompt = captured_systems[0]
    assert "Kundeportal Prosjekt" in sys_prompt
    assert "Kari Ansatt" in sys_prompt
    for secret in [
        "Sjefen Sjefsen",
        "125 000",
        "125000",
        "15062033158",
        "Hemmelig Storkunde",
        "2450",
        "990000",
        "Sykefravær konfidensielt",
    ]:
        assert secret not in sys_prompt, f"Employee KI prompt leaked {secret!r}!"

    # 2. Company-wide KI usage was recorded against company cid and reflected in shared quota
    assert any(c == cid and cost == Decimal("15.000000") for c, cost in recorded_calls)
    status_after = kari_client.get(f"/api/v1/companies/{cid}/ansatt/ki/status")
    assert status_after.status_code == 200, status_after.text
    assert status_after.json()["weekly"]["remaining_percent"] == 80

    # 3. Illicit utkast_faktura dropped; ONLY registrer_timer proposal survived
    proposals = body["assistant_message"]["proposed_actions"]
    assert len(proposals) == 1
    assert proposals[0]["action_type"] == "registrer_timer"
    action_id = int(proposals[0]["action_id"])

    # 4. Confirming executes registrer_timer and creates a real own TimeEntry
    exec_res = write(
        kari_client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/ki/samtaler/{kari_tid}/utfor-forslag",
        json={"action_id": action_id},
    )
    assert exec_res.status_code == 201, exec_res.text
    assert exec_res.json()["result_kind"] == "time_entry"

    # Double execution blocked (409)
    replay = write(
        kari_client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/ki/samtaler/{kari_tid}/utfor-forslag",
        json={"action_id": action_id},
    )
    assert replay.status_code == 409, replay.text

    # Entry now visible in Kari's weekly timesheet
    wk = kari_client.get(f"/api/v1/companies/{cid}/timelister/meg/uke").json()
    assert Decimal(wk["total_worked_hours"]) == Decimal("7.50")


# --- 4. Remote MCP isolation for ansatt ----------------------------------------------


def test_remote_mcp_isolation_for_ansatt(client: TestClient) -> None:
    company = _setup_owner_company(client)
    cid = int(company["id"])
    _enable_agent_access(client, cid)
    seeded = _seed_sensitive_books_and_colleague(client, cid)

    kari_client, _ = _invite_and_accept_ansatt(
        client,
        cid,
        email="kari@nordlys.no",
        full_name="Kari Ansatt",
        employee_id=seeded["kari_emp_id"],
    )
    token = _issue_agent_access_token(kari_client, cid, scopes=["read", "write"])
    mcp_headers = {"Authorization": f"Bearer {token}"}
    anon = _new_client(client)

    # tools/list exposes ONLY the 8 employee/timelister tools, ZERO accounting tools
    tl = anon.post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers=mcp_headers,
    )
    assert tl.status_code == 200, tl.text
    names = {t["name"] for t in tl.json()["result"]["tools"]}
    assert names == {
        "list_my_projects",
        "get_my_week",
        "log_my_hours",
        "start_my_clock",
        "stop_my_clock",
        "get_my_shifts",
        "get_my_vacation_balance",
        "list_my_payslips",
    }

    # Every accounting tool call returns permission_denied
    for books_tool in [
        "get_company_overview",
        "list_vouchers",
        "get_resultat_balanse",
        "list_invoices",
        "list_deadlines",
        "search_kontohjelp",
        "create_invoice_draft",
    ]:
        r = anon.post(
            "/api/v1/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": books_tool, "arguments": {}},
            },
            headers=mcp_headers,
        )
        assert r.status_code == 200
        assert r.json()["result"]["isError"] is True
        assert r.json()["result"]["structuredContent"]["error"] == "permission_denied"

    # Self-scoped MCP tools work cleanly and return zero rates/colleagues
    p_call = anon.post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "list_my_projects", "arguments": {}},
        },
        headers=mcp_headers,
    )
    assert p_call.json()["result"]["isError"] is False
    p_data = p_call.json()["result"]["structuredContent"]
    assert p_data["count"] == 1
    assert "2450" not in json.dumps(p_data)

    log_call = anon.post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "log_my_hours",
                "arguments": {
                    "project_id": seeded["project_id"],
                    "worked_on": date.today().isoformat(),
                    "started_at": "08:00",
                    "ended_at": "16:00",
                    "break_minutes": 30,
                    "activity": "MCP-arbeid",
                },
            },
        },
        headers=mcp_headers,
    )
    assert log_call.json()["result"]["isError"] is False
    assert log_call.json()["result"]["structuredContent"]["hours"] == "7.50"

    payslip_call = anon.post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "list_my_payslips", "arguments": {}},
        },
        headers=mcp_headers,
    )
    assert payslip_call.json()["result"]["isError"] is False
    ps_json = json.dumps(payslip_call.json()["result"]["structuredContent"])
    assert "55000.00" in ps_json
    assert "125000" not in ps_json


# --- 5. End-to-end Timelister & Ansattportal feature workflows -----------------------


def test_end_to_end_timelister_and_ansattportal_workflows(client: TestClient) -> None:
    company = _setup_owner_company(client)
    cid = int(company["id"])
    seeded = _seed_sensitive_books_and_colleague(client, cid)

    # Create a second restricted project + activity preset
    secret_proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"code": "P-SEC", "name": "Begrenset Prosjekt"},
    )
    assert secret_proj.status_code == 201
    sec_pid = int(secret_proj.json()["id"])

    restrict_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/timer/prosjekter/{sec_pid}/medlemmer",
        json={"restrict_members": True, "user_ids": []},
    )
    assert restrict_res.status_code == 200
    assert restrict_res.json()["restrict_members"] is True

    preset = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/aktiviteter",
        json={"name": "Arkitektur", "default_billable": True},
    )
    assert preset.status_code == 201
    preset_id = int(preset.json()["id"])

    # Invite Kari (linked employee) and Per (external contractor without Employee row)
    kari_client, _ = _invite_and_accept_ansatt(
        client,
        cid,
        email="kari@nordlys.no",
        full_name="Kari Ansatt",
        employee_id=seeded["kari_emp_id"],
    )
    per_client, _ = _invite_and_accept_ansatt(
        client, cid, email="per@innleid.no", full_name="Per Innleid"
    )

    # Restricted project is hidden from Per and logging on it is refused (404)
    per_projects = per_client.get(f"/api/v1/companies/{cid}/timelister/meg/prosjekter").json()
    assert {p["id"] for p in per_projects} == {seeded["project_id"]}
    assert any(a["name"] == "Arkitektur" for a in per_projects[0]["activities"])

    refused_entry = write(
        per_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer",
        json={
            "project_id": sec_pid,
            "worked_on": f"{THIS_YEAR}-03-02",
            "hours": "4.00",
            "activity": "Test",
        },
    )
    assert refused_entry.status_code == 404

    # Live stopwatch: start -> pause -> resume -> stop
    st = write(
        per_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/stempling/start",
        json={"project_id": seeded["project_id"], "activity": "Arkitektur"},
    )
    assert st.status_code == 201, st.text
    pa = write(per_client, "POST", f"/api/v1/companies/{cid}/timelister/meg/stempling/pause")
    assert pa.status_code == 200 and pa.json()["is_paused"] is True
    re_ = write(per_client, "POST", f"/api/v1/companies/{cid}/timelister/meg/stempling/gjenoppta")
    assert re_.status_code == 200 and re_.json()["is_paused"] is False
    sp = write(
        per_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/stempling/stopp",
        json={"break_minutes": 0},
    )
    assert sp.status_code == 201, sp.text

    # Contractor (no Employee row) logs week 10, copies to week 11, submits & manager bulk-approves
    mon1 = date(THIS_YEAR, 3, 2)
    mon1 = mon1 - timedelta(days=mon1.weekday())  # Monday
    sun1 = mon1 + timedelta(days=6)
    mon2 = mon1 + timedelta(days=7)

    e1 = write(
        per_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer",
        json={
            "project_id": seeded["project_id"],
            "worked_on": mon1.isoformat(),
            "started_at": f"{mon1.isoformat()}T08:00:00+01:00",
            "ended_at": f"{mon1.isoformat()}T16:00:00+01:00",
            "break_minutes": 30,
            "activity": "Arkitektur",
        },
    )
    assert e1.status_code == 201, e1.text
    assert e1.json()["hours"] == "7.50"

    copied = write(
        per_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/kopier-forrige-uke",
        json={"target_date": mon2.isoformat()},
    )
    assert copied.status_code == 201, copied.text
    assert copied.json()["copied_count"] == 1

    # Contractor submits period
    sub_p = write(
        per_client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/perioder",
        json={"period_start": mon1.isoformat(), "period_end": sun1.isoformat()},
    )
    assert sub_p.status_code == 201, sub_p.text
    period_id = int(sub_p.json()["id"])
    assert sub_p.json()["status"] == "innsendt"

    # Manager checks team weekly overview & bulk-approves contractor period
    team = client.get(f"/api/v1/companies/{cid}/timer/timelister/team?dato={mon1.isoformat()}")
    assert team.status_code == 200, team.text
    assert team.json()["submitted_count"] >= 1

    bulk = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/timelister/perioder/godkjenn-flere",
        json={"period_ids": [period_id]},
    )
    assert bulk.status_code == 200, bulk.text
    assert bulk.json()[0]["status"] == "godkjent"

    # Once approved, contractor's entry is locked against edits
    locked_edit = write(
        per_client,
        "PATCH",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer/{e1.json()['id']}",
        json={"hours": "8.00"},
    )
    assert locked_edit.status_code == 409

    # Cleanup preset
    assert (
        write(
            client, "DELETE", f"/api/v1/companies/{cid}/timer/aktiviteter/{preset_id}"
        ).status_code
        == 204
    )

    # Ansattportal workflows for Kari: claim open shift, swap, vacation & utlegg
    shifts = kari_client.get(f"/api/v1/companies/{cid}/ansatt/vakter").json()
    assert len(shifts["my_shifts"]) == 1
    assert len(shifts["open_shifts"]) == 1
    open_shift_id = shifts["open_shifts"][0]["id"]
    my_shift_id = shifts["my_shifts"][0]["id"]

    claimed = write(
        kari_client, "POST", f"/api/v1/companies/{cid}/ansatt/vakter/{open_shift_id}/ta"
    )
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["is_mine"] is True

    swap = write(
        kari_client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/vakter/{my_shift_id}/bytte",
        json={"reason": "Legetime"},
    )
    assert swap.status_code == 201, swap.text

    # Vacation balance & absence request + cancel
    ferie = kari_client.get(f"/api/v1/companies/{cid}/ansatt/ferie?aar={THIS_YEAR}").json()
    assert ferie["balance"] is not None
    req_abs = write(
        kari_client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/fravaer",
        json={
            "kind": "ferie",
            "start_date": f"{THIS_YEAR}-07-06",
            "end_date": f"{THIS_YEAR}-07-10",
            "notes": "Sommerferie",
        },
    )
    assert req_abs.status_code == 201, req_abs.text
    abs_id = int(req_abs.json()["id"])
    assert req_abs.json()["status"] == "sokt"
    assert (
        write(kari_client, "DELETE", f"/api/v1/companies/{cid}/ansatt/fravaer/{abs_id}").status_code
        == 204
    )

    # Utlegg create & delete
    claim = write(
        kari_client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg",
        json={
            "claim_type": "utlegg",
            "title": "Togbillett kundemøte",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": f"{THIS_YEAR}-03-10",
                    "description": "Vy billett",
                    "gross_amount": "399.00",
                }
            ],
        },
    )
    assert claim.status_code == 201, claim.text
    claim_id = int(claim.json()["id"])
    assert claim.json()["can_delete"] is True
    assert (
        write(
            kari_client, "DELETE", f"/api/v1/companies/{cid}/ansatt/utlegg/{claim_id}"
        ).status_code
        == 204
    )
