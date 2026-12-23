"""Tests for Remote MCP idempotency_key (#56) and exact duration precision (#55)."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.idempotency import STALE_LOCK_AFTER
from myntos.core.clock import utc_now
from myntos.domain.identity.models import IdempotencyRecord
from myntos.domain.timer.models import TimeEntry
from tests.conftest import (
    TEST_ORIGIN,
    agent_header,
    agent_tokens,
    connection_key,
    join_company,
    register,
    write,
)


def _setup_company_with_project(
    client: TestClient, *, email: str, orgnr: str = "999000010", name: str = "MCP Timer AS"
) -> tuple[int, int]:
    register(client, email=email, full_name="Mcp Eier")
    me = client.get("/api/v1/auth/me").json()
    org_id = int(me["memberships"][0]["organization_id"])
    comp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2026,
            "vat_registered": True,
        },
    )
    assert comp.status_code == 201, comp.text
    cid = int(comp.json()["id"])
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-access",
            json={"enabled": True},
        ).status_code
        == 200
    )
    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "P-100",
            "name": "Kundeprosjekt",
            "default_hourly_rate": "1200.00",
            "default_tax_code": "3",
        },
    )
    assert proj.status_code == 201, proj.text
    return cid, int(proj.json()["id"])


def _mcp_call(
    client: TestClient,
    headers: dict[str, str],
    *,
    tool_name: str,
    arguments: dict[str, Any],
    req_id: int = 1,
) -> dict[str, Any]:
    resp = client.post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return dict(resp.json()["result"])


def test_mcp_tool_schemas_expose_duration_and_idempotency_key(client: TestClient) -> None:
    cid, _ = _setup_company_with_project(client, email="mcp-schema@example.no")
    hdr = agent_header(client, cid, scopes=("read", "write"))

    resp = client.post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers=hdr,
    )
    assert resp.status_code == 200, resp.text
    by_name = {tool["name"]: tool for tool in resp.json()["result"]["tools"]}

    log_props = by_name["log_my_hours"]["inputSchema"]["properties"]
    assert "duration" in log_props
    assert "duration_minutes" in log_props
    assert log_props["duration_minutes"]["minimum"] == 1
    assert log_props["duration_minutes"]["maximum"] == 1440
    assert log_props["idempotency_key"]["type"] == "string"
    assert log_props["idempotency_key"]["minLength"] == 1
    assert log_props["idempotency_key"]["maxLength"] == 128

    draft_props = by_name["create_invoice_draft"]["inputSchema"]["properties"]
    assert draft_props["idempotency_key"]["type"] == "string"
    assert draft_props["idempotency_key"]["minLength"] == 1
    assert draft_props["idempotency_key"]["maxLength"] == 128


def test_mcp_log_my_hours_exact_duration_week_projects_and_clock(client: TestClient) -> None:
    cid, pid = _setup_company_with_project(client, email="mcp-duration@example.no")
    hdr = agent_header(client, cid, scopes=("read", "write"))
    work_day = "2026-04-06"  # Monday in ISO week 15

    # 1. Three 1:20 entries via duration, duration_minutes, and started_at/ended_at.
    r1 = _mcp_call(
        client,
        hdr,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": work_day,
            "duration": "1:20",
            "activity": "Utvikling",
            "description": "Økt 1",
        },
        req_id=1,
    )
    r2 = _mcp_call(
        client,
        hdr,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": work_day,
            "duration_minutes": 80,
            "activity": "Utvikling",
            "description": "Økt 2",
        },
        req_id=2,
    )
    r3 = _mcp_call(
        client,
        hdr,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": work_day,
            "started_at": "08:00",
            "ended_at": "09:20",
            "activity": "Utvikling",
            "description": "Økt 3",
        },
        req_id=3,
    )
    for res in (r1, r2, r3):
        assert res["isError"] is False, res
        sc = res["structuredContent"]
        assert sc["duration_seconds"] == 4800
        assert sc["duration_minutes"] == 80
        assert sc["duration_display"] == "1 t 20 min"
        assert sc["hours"] == "1.33"

    # Conflicting explicit duration inputs are refused cleanly.
    bad = _mcp_call(
        client,
        hdr,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": work_day,
            "duration": "1:20",
            "hours": "1.50",
            "activity": "Utvikling",
        },
        req_id=4,
    )
    assert bad["isError"] is True
    assert bad["structuredContent"]["error"] == "timer_error"

    # 2. get_my_week sums exact seconds -> 14400 s = 4 t 00 min = 4.00 h (NOT 3.99!).
    week = _mcp_call(
        client,
        hdr,
        tool_name="get_my_week",
        arguments={"week_date": work_day},
        req_id=5,
    )
    assert week["isError"] is False, week
    wsc = week["structuredContent"]
    assert wsc["total_worked_hours"] == "4.00"
    assert wsc["total_worked_duration_seconds"] == 14400
    assert wsc["total_worked_duration_display"] == "4 t 00 min"
    monday = next(d for d in wsc["days"] if d["worked_on"] == work_day)
    assert monday["total_worked_hours"] == "4.00"
    assert monday["total_worked_duration_seconds"] == 14400
    assert monday["total_worked_duration_display"] == "4 t 00 min"
    assert len(monday["entries"]) == 3
    for entry in monday["entries"]:
        assert entry["duration_seconds"] == 4800
        assert entry["duration_minutes"] == 80
        assert entry["duration_display"] == "1 t 20 min"

    # 3. list_projects and get_project_report carry exact duration totals too.
    listed = _mcp_call(client, hdr, tool_name="list_projects", arguments={}, req_id=6)
    assert listed["isError"] is False, listed
    proj_item = listed["structuredContent"]["projects"][0]
    assert proj_item["total_hours"] == "4.00"
    assert proj_item["total_duration_seconds"] == 14400
    assert proj_item["total_duration_display"] == "4 t 00 min"
    assert proj_item["billable_duration_seconds"] == 14400
    assert proj_item["unbilled_duration_seconds"] == 14400
    assert proj_item["billed_duration_seconds"] == 0

    rep = _mcp_call(
        client,
        hdr,
        tool_name="get_project_report",
        arguments={"project_id": pid},
        req_id=7,
    )
    assert rep["isError"] is False, rep
    rep_proj = rep["structuredContent"]["projects"][0]
    assert rep_proj["total_hours"] == "4.00"
    assert rep_proj["total_duration_seconds"] == 14400
    assert rep_proj["total_duration_display"] == "4 t 00 min"
    assert rep_proj["unbilled_duration_seconds"] == 14400
    assert rep_proj["billed_duration_seconds"] == 0

    # 4. start_my_clock + stop_my_clock returns exact duration fields.
    started = _mcp_call(
        client,
        hdr,
        tool_name="start_my_clock",
        arguments={"project_id": pid, "activity": "Support"},
        req_id=8,
    )
    assert started["isError"] is False, started
    stopped = _mcp_call(
        client,
        hdr,
        tool_name="stop_my_clock",
        arguments={"activity": "Support"},
        req_id=9,
    )
    assert stopped["isError"] is False, stopped
    ssc = stopped["structuredContent"]
    assert isinstance(ssc["duration_seconds"], int)
    assert ssc["duration_seconds"] >= 1
    assert "duration_minutes" in ssc
    assert isinstance(ssc["duration_display"], str) and ssc["duration_display"]


def test_mcp_log_my_hours_idempotency_replay_conflict_rotation_and_isolation(
    client: TestClient,
) -> None:
    cid, pid = _setup_company_with_project(client, email="mcp-idem@example.no")
    ck = connection_key(client, cid, scopes=("read", "write"))
    tokens = agent_tokens(client, ck)
    hdr1 = {"Authorization": f"Bearer {tokens['access_token']}"}
    work_day = "2026-04-07"

    # 1. Invalid idempotency_key values return structured invalid_idempotency_key error.
    for bad_key in ("", "   ", "has space", "nøkkel-æøå", "x" * 129, 12345):
        err = _mcp_call(
            client,
            hdr1,
            tool_name="log_my_hours",
            arguments={
                "project_id": pid,
                "worked_on": work_day,
                "duration": "1:30",
                "activity": "Utvikling",
                "idempotency_key": bad_key,
            },
        )
        assert err["isError"] is True, bad_key
        assert err["structuredContent"]["error"] == "invalid_idempotency_key"

    # 2. Failed domain call (missing activity) NEVER poisons the idempotency key.
    failed = _mcp_call(
        client,
        hdr1,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": work_day,
            "duration": "1:30",
            "activity": "",
            "idempotency_key": "retry-after-fix-01",
        },
    )
    assert failed["isError"] is True
    assert failed["structuredContent"]["error"] == "timer_error"

    fixed = _mcp_call(
        client,
        hdr1,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": work_day,
            "hours": "1.5",
            "activity": "Utvikling",
            "idempotency_key": "retry-after-fix-01",
        },
    )
    assert fixed["isError"] is False, fixed
    original_id = fixed["structuredContent"]["id"]
    assert "idempotency_replayed" not in fixed["structuredContent"]

    # 3. Canonical equivalence: "1.5" vs "1.50" vs duration="1:30" vs explicit defaults replays!
    replayed_dec = _mcp_call(
        client,
        hdr1,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": work_day,
            "hours": "1.50",
            "activity": "Utvikling",
            "description": "",
            "break_minutes": 0,
            "entry_kind": "normal",
            "billable": True,
            "idempotency_key": "retry-after-fix-01",
        },
    )
    assert replayed_dec["isError"] is False, replayed_dec
    assert replayed_dec["structuredContent"]["id"] == original_id
    assert replayed_dec["structuredContent"]["idempotency_replayed"] is True

    # 4. Token rotation for the same user in the same company STILL deduplicates.
    refreshed = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]},
    )
    assert refreshed.status_code == 200, refreshed.text
    hdr2 = {"Authorization": f"Bearer {refreshed.json()['access_token']}"}
    replayed_rot = _mcp_call(
        client,
        hdr2,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": work_day,
            "duration": "1:30",
            "activity": "Utvikling",
            "idempotency_key": "retry-after-fix-01",
        },
    )
    assert replayed_rot["isError"] is False, replayed_rot
    assert replayed_rot["structuredContent"]["id"] == original_id
    assert replayed_rot["structuredContent"]["idempotency_replayed"] is True

    # 5. Different payload with the same idempotency_key returns idempotency_conflict.
    conflict = _mcp_call(
        client,
        hdr2,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": work_day,
            "duration": "2:00",
            "activity": "Utvikling",
            "idempotency_key": "retry-after-fix-01",
        },
    )
    assert conflict["isError"] is True
    assert conflict["structuredContent"]["error"] == "idempotency_conflict"

    # 6. Calls without idempotency_key keep creating distinct rows (backwards compatibility).
    no_key_1 = _mcp_call(
        client,
        hdr2,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": work_day,
            "duration": "0:30",
            "activity": "Møte",
        },
    )
    no_key_2 = _mcp_call(
        client,
        hdr2,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": work_day,
            "duration": "0:30",
            "activity": "Møte",
        },
    )
    assert no_key_1["isError"] is False and no_key_2["isError"] is False
    assert no_key_1["structuredContent"]["id"] != no_key_2["structuredContent"]["id"]

    # 7. Same user in a DIFFERENT company can reuse the same key independently.
    me = client.get("/api/v1/auth/me").json()
    org_id = int(me["memberships"][0]["organization_id"])
    c2_resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "999000029",
            "name": "MCP Selskap To AS",
            "first_financial_year": 2026,
            "vat_registered": True,
        },
    )
    assert c2_resp.status_code == 201, c2_resp.text
    cid2 = int(c2_resp.json()["id"])
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid2}/agent-access",
            json={"enabled": True},
        ).status_code
        == 200
    )
    p2_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid2}/timer/prosjekter",
        json={"code": "P-200", "name": "Prosjekt To", "default_hourly_rate": "1000.00"},
    )
    assert p2_resp.status_code == 201, p2_resp.text
    pid2 = int(p2_resp.json()["id"])
    hdr_c2 = agent_header(client, cid2, scopes=("read", "write"))
    c2_res = _mcp_call(
        client,
        hdr_c2,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid2,
            "worked_on": work_day,
            "duration": "2:00",
            "activity": "Utvikling",
            "idempotency_key": "retry-after-fix-01",
        },
    )
    assert c2_res["isError"] is False, c2_res
    assert c2_res["structuredContent"]["company_id"] == cid2
    assert c2_res["structuredContent"]["id"] != original_id

    # 8. Different user in the SAME company can reuse the same key independently.
    join_company(client, cid, email="colleague@example.no", role="ansatt")
    colleague_key_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Ansatt MCP", "scopes": ["read", "write"], "approval_scopes": []},
    )
    assert colleague_key_resp.status_code == 201, colleague_key_resp.text
    colleague_toks = agent_tokens(client, colleague_key_resp.json()["connection_key"])
    colleague_hdr = {"Authorization": f"Bearer {colleague_toks['access_token']}"}
    colleague_res = _mcp_call(
        client,
        colleague_hdr,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": work_day,
            "duration": "2:00",
            "activity": "Utvikling",
            "idempotency_key": "retry-after-fix-01",
        },
    )
    assert colleague_res["isError"] is False, colleague_res
    assert colleague_res["structuredContent"]["id"] != original_id
    assert "idempotency_replayed" not in colleague_res["structuredContent"]


def test_mcp_create_invoice_draft_idempotency_and_tool_isolation(client: TestClient) -> None:
    cid, pid = _setup_company_with_project(client, email="mcp-draft-idem@example.no")
    hdr = agent_header(client, cid, scopes=("read", "write"))

    # Use key "shared-key-01" on log_my_hours first; it must NOT collide with create_invoice_draft.
    log_r = _mcp_call(
        client,
        hdr,
        tool_name="log_my_hours",
        arguments={
            "project_id": pid,
            "worked_on": "2026-04-08",
            "duration": "1:00",
            "activity": "Rådgivning",
            "idempotency_key": "shared-key-01",
        },
    )
    assert log_r["isError"] is False, log_r

    # Create invoice draft with the exact same key string under create_invoice_draft.
    first = _mcp_call(
        client,
        hdr,
        tool_name="create_invoice_draft",
        arguments={
            "buyer_name": "Idempotent Kunde AS",
            "idempotency_key": "shared-key-01",
            "lines": [
                {
                    "description": "Konsulentarbeid",
                    "quantity": "4",
                    "unit_price": "1500",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert first["isError"] is False, first
    draft_id = first["structuredContent"]["id"]
    assert "idempotency_replayed" not in first["structuredContent"]
    assert "_meta" in first

    # Retry with canonically equivalent decimals ("4.00", "1500.00") replays the same draft.
    replay = _mcp_call(
        client,
        hdr,
        tool_name="create_invoice_draft",
        arguments={
            "buyer_name": "Idempotent Kunde AS",
            "currency_code": "nok",
            "idempotency_key": "shared-key-01",
            "lines": [
                {
                    "description": "Konsulentarbeid",
                    "quantity": "4.00",
                    "unit_price": "1500.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert replay["isError"] is False, replay
    assert replay["structuredContent"]["id"] == draft_id
    assert replay["structuredContent"]["idempotency_replayed"] is True
    assert "_meta" in replay

    # Only 1 draft exists.
    listed = _mcp_call(client, hdr, tool_name="list_invoices", arguments={"status": "utkast"})
    assert listed["structuredContent"]["count"] == 1

    # Payload change with same key returns idempotency_conflict.
    conflict = _mcp_call(
        client,
        hdr,
        tool_name="create_invoice_draft",
        arguments={
            "buyer_name": "Idempotent Kunde AS",
            "idempotency_key": "shared-key-01",
            "lines": [
                {
                    "description": "Konsulentarbeid",
                    "quantity": "5",
                    "unit_price": "1500.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert conflict["isError"] is True
    assert conflict["structuredContent"]["error"] == "idempotency_conflict"

    # Invalid key returns invalid_idempotency_key.
    bad = _mcp_call(
        client,
        hdr,
        tool_name="create_invoice_draft",
        arguments={
            "buyer_name": "Idempotent Kunde AS",
            "idempotency_key": "bad key",
            "lines": [{"description": "Test", "quantity": "1", "unit_price": "100.00"}],
        },
    )
    assert bad["isError"] is True
    assert bad["structuredContent"]["error"] == "invalid_idempotency_key"


def test_mcp_idempotency_expired_and_in_progress_states(client: TestClient) -> None:
    cid, pid = _setup_company_with_project(client, email="mcp-expiry@example.no")
    hdr = agent_header(client, cid, scopes=("read", "write"))
    me = client.get("/api/v1/auth/me").json()
    uid = int(me["user"]["id"])
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    args = {
        "project_id": pid,
        "worked_on": "2026-04-09",
        "duration": "1:00",
        "activity": "Utvikling",
        "idempotency_key": "expiring-key-01",
    }
    first = _mcp_call(client, hdr, tool_name="log_my_hours", arguments=args)
    assert first["isError"] is False, first
    first_id = first["structuredContent"]["id"]

    # Expire the record -> next call with same key creates a fresh entry.
    async def _expire_record() -> None:
        async with sessions() as db:
            rec = await db.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.actor_key == f"user:{uid}",
                    IdempotencyRecord.company_scope == cid,
                    IdempotencyRecord.idempotency_key == "expiring-key-01",
                )
            )
            assert rec is not None
            rec.expires_at = utc_now() - timedelta(minutes=1)
            await db.commit()

    client.portal.call(_expire_record)
    second = _mcp_call(client, hdr, tool_name="log_my_hours", arguments=args)
    assert second["isError"] is False, second
    assert second["structuredContent"]["id"] != first_id
    assert "idempotency_replayed" not in second["structuredContent"]

    # Fresh in_progress row -> returns idempotency_in_progress (same hash) or conflict (other).
    async def _mark_in_progress(stale: bool) -> None:
        async with sessions() as db:
            rec = await db.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.actor_key == f"user:{uid}",
                    IdempotencyRecord.company_scope == cid,
                    IdempotencyRecord.idempotency_key == "expiring-key-01",
                )
            )
            assert rec is not None
            rec.state = "in_progress"
            rec.response_body = None
            rec.created_at = (
                utc_now() - (STALE_LOCK_AFTER + timedelta(minutes=1)) if stale else utc_now()
            )
            await db.commit()

    client.portal.call(_mark_in_progress, False)
    in_prog = _mcp_call(client, hdr, tool_name="log_my_hours", arguments=args)
    assert in_prog["isError"] is True
    assert in_prog["structuredContent"]["error"] == "idempotency_in_progress"

    conflict_in_prog = _mcp_call(
        client,
        hdr,
        tool_name="log_my_hours",
        arguments={**args, "duration": "2:00"},
    )
    assert conflict_in_prog["isError"] is True
    assert conflict_in_prog["structuredContent"]["error"] == "idempotency_conflict"

    # Stale in_progress row (> STALE_LOCK_AFTER) is cleared and replaced cleanly.
    client.portal.call(_mark_in_progress, True)
    recovered = _mcp_call(client, hdr, tool_name="log_my_hours", arguments=args)
    assert recovered["isError"] is False, recovered
    assert recovered["structuredContent"]["id"] != second["structuredContent"]["id"]


def test_mcp_log_my_hours_concurrent_duplicate_calls_create_single_entry(
    client: TestClient,
) -> None:
    """Simultaneous HTTP calls with the same idempotency_key produce exactly one TimeEntry."""
    cid, pid = _setup_company_with_project(client, email="mcp-concurrent@example.no")
    hdr = agent_header(client, cid, scopes=("read", "write"))
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    payload = {
        "jsonrpc": "2.0",
        "id": 42,
        "method": "tools/call",
        "params": {
            "name": "log_my_hours",
            "arguments": {
                "project_id": pid,
                "worked_on": date(2026, 4, 10).isoformat(),
                "duration": "1:20",
                "activity": "Utvikling",
                "description": "Samtidig kall",
                "idempotency_key": "concurrent-uuid-0001",
            },
        },
    }

    async def _fire_concurrent() -> tuple[list[dict[str, Any]], int]:
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url=TEST_ORIGIN) as aclient:
            responses = await asyncio.gather(
                aclient.post("/api/v1/mcp", json=payload, headers=hdr),
                aclient.post("/api/v1/mcp", json=payload, headers=hdr),
                aclient.post("/api/v1/mcp", json=payload, headers=hdr),
            )
        results = []
        for resp in responses:
            assert resp.status_code == 200, resp.text
            results.append(resp.json()["result"])
        async with sessions() as db:
            entries = list(
                await db.scalars(
                    select(TimeEntry).where(
                        TimeEntry.company_id == cid,
                        TimeEntry.project_id == pid,
                    )
                )
            )
        return results, len(entries)

    results, entry_count = client.portal.call(_fire_concurrent)
    assert entry_count == 1
    assert all(r["isError"] is False for r in results), results
    ids = {r["structuredContent"]["id"] for r in results}
    assert len(ids) == 1
    replayed_flags = [bool(r["structuredContent"].get("idempotency_replayed")) for r in results]
    assert replayed_flags.count(False) == 1
    assert replayed_flags.count(True) == 2
    assert all(r["structuredContent"]["duration_seconds"] == 4800 for r in results)
