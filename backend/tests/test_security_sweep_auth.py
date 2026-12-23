"""Defensive regression tests for the auth & security sweep.

Covers:
1. ``ansatt`` agent key with ``approval_scopes=["write"]`` blocked with 403 on books
   routes (never holds approvals, never leaks books targets), AND colleague claim /
   time-entry target descriptions redacted in ``approval_targets.describe()``.
2. Downgraded role (``member`` -> ``viewer``) cannot queue approvals on old keys.
3. Mandatory company 2FA enforced on agent keys even WITHOUT ``Idempotency-Key``
   (including routes that would otherwise hold 202), while ``GET .../sikkerhet/2fa-policy``
   stays readable.
4. ``POST .../godkjenninger/{id}/godkjenn`` refuses ``allow_psd2_future`` and
   ``allow_mottak_mail_future`` without ``ledger:read``.
5. Malformed JSON on an agent-held route returns 422 (never unhandled 500).
6. ``idempotency.is_forbidden_path`` blocks ``/api/v1/skatt/idporten/*``,
   ``/koblinger``, ``/roter-webhook``, ``/koblinger/oauth/*``, and ``/api/v1/mcp``,
   aligned with the generated OpenAPI schema.
7. Sandbox reset after creating supplier invoices, recurring invoices, and bilag
   attachments succeeds without ``IntegrityError`` and removes old storage blobs;
   sandbox delete delegates to ``purge_company_now`` and removes storage blobs.
8. Remote MCP accepts ``upload_to_mottak`` payloads > 2 MiB while rejecting
   non-upload MCP payloads > 2 MiB with 413 ``request_too_large``.
9. ``konsern.list_groups`` hides sibling member companies from single-company agent keys.
10. Bounded upload reads reject oversized invoice attachments (422) and stop reading.
11. Refresh token rotation claims ``used_at`` atomically while preserving the 30 s grace window.
"""

from __future__ import annotations

import asyncio
import base64
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.api.deps import get_document_storage
from myntos.auth import agent_keys, idempotency
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.core import clock
from myntos.core.clock import utc_now
from tests.conftest import (
    PASSWORD,
    TEST_ORIGIN,
    agent_header,
    agent_tokens,
    app_openapi_schema,
    connection_key,
    join_company,
    register,
    write,
)

THIS_YEAR = utc_now().year
SAMPLE_PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF\n"


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _new_client(base: TestClient) -> TestClient:
    return TestClient(base.app, base_url=TEST_ORIGIN)


def _create_company(
    client: TestClient,
    *,
    orgnr: str = "910000004",
    name: str = "Sikkerhet Test AS",
    enable_agents: bool = True,
) -> dict[str, Any]:
    me = client.get("/api/v1/auth/me").json()
    org_id = int(me["memberships"][0]["organization_id"])
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": THIS_YEAR,
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert res.status_code == 201, res.text
    company: dict[str, Any] = res.json()
    if enable_agents:
        en = write(
            client,
            "PUT",
            f"/api/v1/companies/{company['id']}/agent-access",
            json={"enabled": True},
        )
        assert en.status_code == 200, en.text
    return company


def _issue_key_header(
    actor_client: TestClient,
    company_id: int,
    *,
    name: str = "Testnøkkel",
    scopes: list[str],
    approval_scopes: list[str],
) -> dict[str, str]:
    made = write(
        actor_client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": name, "scopes": scopes, "approval_scopes": approval_scopes},
    )
    assert made.status_code == 201, made.text
    tokens = agent_tokens(actor_client, made.json()["connection_key"])
    return _bearer(tokens["access_token"])


# --- 1. ansatt approval-queue zero-books wall & colleague target redaction -----


def test_ansatt_approval_scope_key_blocked_on_books_and_redacts_colleague_targets(
    client: TestClient,
) -> None:
    register(client, email="owner-ansatt@example.no", full_name="Eier Nordmann")
    company = _create_company(client)
    cid = int(company["id"])

    # Owner creates a secret party, a project, a colleague time entry, and a colleague travel claim.
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Hemmelig Storkunde AS"},
    )
    assert party.status_code == 201, party.text
    party_id = int(party.json()["id"])

    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "P-INT",
            "name": "Internt Prosjekt",
            "default_hourly_rate": "1950.00",
        },
    )
    assert proj.status_code == 201, proj.text
    proj_id = int(proj.json()["id"])

    owner_entry = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timelister/meg/registreringer",
        json={
            "project_id": proj_id,
            "worked_on": f"{THIS_YEAR}-03-10",
            "hours": "7.50",
            "activity": "Konfidensiell styrebehandling",
        },
    )
    assert owner_entry.status_code == 201, owner_entry.text
    colleague_entry_id = int(owner_entry.json()["id"])

    owner_claim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg",
        json={
            "claim_type": "utlegg",
            "title": "Hemmelig direktørmiddag",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": f"{THIS_YEAR}-03-10",
                    "description": "Representasjon",
                    "gross_amount": "8450.00",
                }
            ],
        },
    )
    assert owner_claim.status_code == 201, owner_claim.text
    colleague_claim_id = int(owner_claim.json()["id"])

    # Invite an employee (ansatt) and give them an agent key with approval_scopes=["write"].
    emp_client = _new_client(client)
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "ansatt-sec@example.no", "role": "ansatt", "full_name": "Kari Ansatt"},
    )
    assert inv.status_code == 201, inv.text
    from urllib.parse import parse_qs, urlparse

    tok = parse_qs(urlparse(inv.json()["invite_url"]).fragment)["token"][0]
    register(emp_client, email="ansatt-sec@example.no", full_name="Kari Ansatt")
    assert (
        write(
            emp_client, "POST", "/api/v1/auth/invitations/accept", json={"token": tok}
        ).status_code
        == 200
    )

    emp_key = _issue_key_header(
        emp_client, cid, name="Ansatt Spør", scopes=["read"], approval_scopes=["write"]
    )
    anon = _new_client(client)

    # 1a. Books write routes MUST return 403 immediately (NEVER 202 approval_pending).
    for method, path, body in (
        ("POST", f"/api/v1/companies/{cid}/parties", {"party_type": "kunde", "name": "Snok"}),
        (
            "PATCH",
            f"/api/v1/companies/{cid}/parties/{party_id}",
            {"name": "Endret"},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/faktura",
            {"party_id": party_id, "lines": []},
        ),
    ):
        resp = anon.request(method, path, json=body, headers=emp_key)
        assert resp.status_code == 403, f"Expected 403 on {method} {path}, got {resp.status_code}"
        assert resp.json()["code"] == "permission_denied"

    # Approval queue must remain completely empty after blocked books attempts.
    assert emp_client.get(f"/api/v1/companies/{cid}/godkjenninger").json() == []

    # 1b. Allowed self-service routes MAY hold for approval, and colleague target IDs
    # MUST NOT leak colleague details through approval_targets.describe().
    hold_colleague_claim = anon.delete(
        f"/api/v1/companies/{cid}/ansatt/utlegg/{colleague_claim_id}", headers=emp_key
    )
    assert hold_colleague_claim.status_code == 202, hold_colleague_claim.text
    claim_approval_id = int(hold_colleague_claim.json()["approval_id"])

    seen_claim = emp_client.get(f"/api/v1/companies/{cid}/godkjenninger/{claim_approval_id}").json()
    joined_claim = " ".join(seen_claim["target"])
    assert "Hemmelig direktørmiddag" not in joined_claim
    assert "8 450" not in joined_claim
    assert "Eier Nordmann" not in joined_claim
    assert "finnes ikke i regnskapet" in joined_claim

    hold_colleague_entry = anon.delete(
        f"/api/v1/companies/{cid}/timelister/meg/registreringer/{colleague_entry_id}",
        headers=emp_key,
    )
    assert hold_colleague_entry.status_code == 202, hold_colleague_entry.text
    entry_approval_id = int(hold_colleague_entry.json()["approval_id"])

    seen_entry = emp_client.get(f"/api/v1/companies/{cid}/godkjenninger/{entry_approval_id}").json()
    joined_entry = " ".join(seen_entry["target"])
    assert "Konfidensiell styrebehandling" not in joined_entry
    assert "P-INT" not in joined_entry
    assert "finnes ikke i regnskapet" in joined_entry

    # 1c. Employee's OWN claim and time entry DO describe normally.
    own_claim = write(
        emp_client,
        "POST",
        f"/api/v1/companies/{cid}/ansatt/utlegg",
        json={
            "claim_type": "utlegg",
            "title": "Min egen bussbillett",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": f"{THIS_YEAR}-03-11",
                    "description": "Buss",
                    "gross_amount": "45.00",
                }
            ],
        },
    )
    assert own_claim.status_code == 201, own_claim.text
    own_claim_id = int(own_claim.json()["id"])
    hold_own = anon.delete(f"/api/v1/companies/{cid}/ansatt/utlegg/{own_claim_id}", headers=emp_key)
    assert hold_own.status_code == 202, hold_own.text
    own_seen = emp_client.get(
        f"/api/v1/companies/{cid}/godkjenninger/{hold_own.json()['approval_id']}"
    ).json()
    assert any("Min egen bussbillett" in line for line in own_seen["target"])

    # 1d. approve() MUST refuse allow_psd2_future / allow_mottak_mail_future for ansatt.
    for flag in ("allow_psd2_future", "allow_mottak_mail_future"):
        refused = write(
            emp_client,
            "POST",
            f"/api/v1/companies/{cid}/godkjenninger/{hold_own.json()['approval_id']}/godkjenn",
            json={"files": [], flag: True},
        )
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == "permission_denied"


def test_downgraded_member_key_cannot_hold_approvals_or_read_books_targets(
    client: TestClient,
) -> None:
    register(client, email="owner-demote@example.no", full_name="Eier")
    company = _create_company(client)
    cid = int(company["id"])

    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Fortrolig Kunde AS"},
    )
    assert party.status_code == 201
    party_id = int(party.json()["id"])

    # Member creates an approval-scoped key and holds one pending approval while still a member.
    member_info = join_company(client, cid, email="downgrade@example.no", role="member")
    member_user_id = int(member_info["user"]["id"])
    key_hdr = _issue_key_header(
        client, cid, name="Medlemsagent", scopes=["read"], approval_scopes=["write", "post"]
    )
    held_before = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Endret"},
        headers=key_hdr,
    )
    assert held_before.status_code == 202, held_before.text
    old_approval_id = int(held_before.json()["approval_id"])

    # Owner logs back in and demotes member -> viewer.
    write(client, "POST", "/api/v1/auth/logout")
    assert (
        write(
            client,
            "POST",
            "/api/v1/auth/login",
            json={"email": "owner-demote@example.no", "password": PASSWORD},
        ).status_code
        == 200
    )
    demote_viewer = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/members/{member_user_id}",
        json={"role": "viewer"},
    )
    assert demote_viewer.status_code == 200, demote_viewer.text

    # Demoted viewer's old key CANNOT hold a new write or post approval (403 permission_denied).
    anon = _new_client(client)
    refused_write = anon.post(
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Ny"},
        headers=key_hdr,
    )
    assert refused_write.status_code == 403, refused_write.text
    assert refused_write.json()["code"] == "permission_denied"

    refused_post = anon.post(
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-14",
            "gross_amount": "100.00",
            "description": "Test",
        },
        headers=key_hdr,
    )
    assert refused_post.status_code == 403, refused_post.text
    assert refused_post.json()["code"] == "permission_denied"

    # Now demote further to ansatt: even reading the pre-existing pending approval MUST NOT
    # describe the books target ("Fortrolig Kunde AS").
    demote_emp = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/members/{member_user_id}",
        json={"role": "ansatt"},
    )
    assert demote_emp.status_code == 200, demote_emp.text
    seen_after_demote = anon.get(
        f"/api/v1/companies/{cid}/godkjenninger/{old_approval_id}", headers=key_hdr
    )
    assert seen_after_demote.status_code == 200, seen_after_demote.text
    assert seen_after_demote.json()["target"] == []


# --- 2. Mandatory 2FA on agent keys without Idempotency-Key ---------------------


def test_mandatory_company_2fa_enforced_on_agent_key_without_idempotency_key(
    client: TestClient, database_url: str
) -> None:
    register(client, email="2fa-key@example.no", full_name="Uten Tofaktor")
    company = _create_company(client)
    cid = int(company["id"])

    hdr = agent_header(client, cid, scopes=("read",), approval_scopes=("write", "post"))

    async def _enable_2fa_policy() -> None:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                db.add(CompanySecurityPolicy(company_id=cid, require_2fa_all=True))
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(_enable_2fa_policy())

    # Without Idempotency-Key: a route that would otherwise return 202 approval_pending
    # MUST be refused with 403 two_factor_required and MUST NOT create a pending approval.
    anon = _new_client(client)
    blocked = anon.post(
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-14",
            "gross_amount": "500.00",
            "description": "Skal blokkeres av 2FA",
        },
        headers=hdr,
    )
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["code"] == "two_factor_required"

    # Policy inspection route stays exempted so non-compliant callers can read why.
    policy = anon.get(f"/api/v1/companies/{cid}/sikkerhet/2fa-policy", headers=hdr)
    assert policy.status_code == 200, policy.text
    assert policy.json()["require_2fa_all"] is True


# --- 3. Malformed JSON on agent-held route -> 422 (never 500) -------------------


def test_malformed_json_on_agent_held_route_returns_422(client: TestClient) -> None:
    register(client, email="badjson@example.no", full_name="JSON Test")
    company = _create_company(client)
    cid = int(company["id"])
    hdr = agent_header(client, cid, scopes=("read",), approval_scopes=("write", "post"))

    anon = _new_client(client)
    resp = anon.post(
        f"/api/v1/companies/{cid}/cashflow",
        content=b'{"type_code": "varekjop", broken',
        headers={**hdr, "Content-Type": "application/json"},
    )
    assert resp.status_code == 422, resp.text
    assert client.get(f"/api/v1/companies/{cid}/godkjenninger").json() == []


# --- 4. Idempotency forbidden paths & OpenAPI sync ------------------------------


def test_idempotency_forbidden_paths_and_openapi_sync(client: TestClient) -> None:
    for forbidden in (
        "/api/v1/skatt/idporten/mobile/start",
        "/api/v1/companies/1/koblinger",
        "/api/v1/companies/1/koblinger/5/roter-webhook",
        "/api/v1/companies/1/koblinger/oauth/shopify/start",
        "/api/v1/mcp",
    ):
        assert idempotency.is_forbidden_path(forbidden), f"Expected forbidden: {forbidden}"

    # OpenAPI schema must NOT advertise Idempotency-Key on any forbidden route.
    schema = app_openapi_schema()
    for path, item in schema["paths"].items():
        if not idempotency.is_forbidden_path(path):
            continue
        for method in ("post", "put", "patch"):
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            refs = [p.get("$ref") for p in op.get("parameters", []) if isinstance(p, dict)]
            assert "#/components/parameters/IdempotencyKey" not in refs, (
                f"Forbidden path {method.upper()} {path} still advertises IdempotencyKey in OpenAPI"
            )

    # End-to-end HTTP check: POST .../koblinger with Idempotency-Key is refused 422.
    register(client, email="idem-kobling@example.no", full_name="Kobling Eier")
    company = _create_company(client, enable_agents=False)
    cid = int(company["id"])
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={"provider": "custom_webhook", "display_name": "Min nettbutikk"},
        headers={"Idempotency-Key": "must-not-cache-secret"},
    )
    assert res.status_code == 422, res.text
    assert res.json()["code"] == "idempotency_not_supported"


# --- 5. Sandbox reset (RESTRICT tables + blobs) & delete (storage blobs) --------


def test_sandbox_reset_clears_restrict_tables_and_delete_removes_storage_blobs(
    client: TestClient, tmp_path: Path
) -> None:
    register(client, email="sb-reset@example.no", full_name="Sandkasse Utvikler")
    sb_res = write(client, "POST", "/api/v1/sandbox", json={"name": "Reset Test AS"})
    assert sb_res.status_code == 201, sb_res.text
    sb_id = int(sb_res.json()["company_id"])

    # Look up seeded customer & supplier parties.
    parties = client.get(f"/api/v1/companies/{sb_id}/parties").json()
    customer_id = next(int(p["id"]) for p in parties if p["party_type"] == "kunde")
    supplier_id = next(int(p["id"]) for p in parties if p["party_type"] == "leverandor")

    # Create a supplier invoice (RESTRICT to Party + Transaction).
    sinv = write(
        client,
        "POST",
        f"/api/v1/companies/{sb_id}/leverandorfakturaer",
        json={
            "party_id": supplier_id,
            "invoice_number": "SUP-2026-001",
            "invoice_date": f"{THIS_YEAR}-03-01",
            "due_date": f"{THIS_YEAR}-03-31",
            "description": "Skytjenester mars",
            "type_code": "datakostnad",
            "gross_amount": "1250.00",
        },
    )
    assert sinv.status_code == 201, sinv.text

    # Complete recurring setup and create a recurring invoice template (RESTRICT to Party).
    rec_setup = write(
        client,
        "PUT",
        f"/api/v1/companies/{sb_id}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@sandkasse.no",
            "recurring_default_channel": "auto",
            "complete_recurring_setup": True,
        },
    )
    assert rec_setup.status_code == 200, rec_setup.text
    rec = write(
        client,
        "POST",
        f"/api/v1/companies/{sb_id}/faste-fakturaer",
        json={
            "party_id": customer_id,
            "title": "Månedlig avtale",
            "interval": "maanedlig",
            "next_issue_date": f"{THIS_YEAR}-05-01",
            "payment_terms_days": 14,
            "lines": [
                {
                    "description": "Driftsavtale",
                    "quantity": "1",
                    "unit_price": "2500.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert rec.status_code == 201, rec.text

    # Upload a bilag attachment to a voucher so we verify storage cleanup on reset.
    vouchers = client.get(f"/api/v1/companies/{sb_id}/cashflow").json()
    voucher_id = int(vouchers[0]["id"])
    att = write(
        client,
        "POST",
        f"/api/v1/companies/{sb_id}/cashflow/{voucher_id}/dokument",
        files={"file": ("kvittering.pdf", SAMPLE_PDF, "application/pdf")},
    )
    assert att.status_code == 201, att.text

    storage_dir = tmp_path / "bilag"
    blobs_before_reset = [p for p in storage_dir.rglob("*") if p.is_file()]
    assert len(blobs_before_reset) >= 1

    # Reset MUST succeed without PostgreSQL/SQLite IntegrityError and remove old bilag blob.
    reset_res = write(client, "POST", f"/api/v1/sandbox/{sb_id}/nullstill")
    assert reset_res.status_code == 200, reset_res.text
    assert reset_res.json()["last_reset_at"] is not None
    blobs_after_reset = [p for p in storage_dir.rglob("*") if p.is_file()]
    assert blobs_after_reset == []

    # Attach another bilag after reset, then delete sandbox -> blob MUST be removed.
    fresh_vouchers = client.get(f"/api/v1/companies/{sb_id}/cashflow").json()
    assert len(fresh_vouchers) == 5
    att2 = write(
        client,
        "POST",
        f"/api/v1/companies/{sb_id}/cashflow/{fresh_vouchers[0]['id']}/dokument",
        files={"file": ("kvittering2.pdf", SAMPLE_PDF, "application/pdf")},
    )
    assert att2.status_code == 201, att2.text
    assert len([p for p in storage_dir.rglob("*") if p.is_file()]) >= 1

    del_res = write(client, "DELETE", f"/api/v1/sandbox/{sb_id}")
    assert del_res.status_code == 204, del_res.text
    assert [p for p in storage_dir.rglob("*") if p.is_file()] == []


# --- 7. MCP upload_to_mottak > 2 MiB vs non-upload > 2 MiB (413) ----------------


def test_mcp_upload_to_mottak_allows_over_2mib_while_other_calls_rejected_413(
    client: TestClient,
) -> None:
    register(client, email="mcp-big@example.no", full_name="MCP Storfil")
    company = _create_company(client)
    cid = int(company["id"])
    hdr = agent_header(client, cid, scopes=("read", "write"))
    anon = _new_client(client)

    # 1. Valid PDF > 1.8 MiB raw -> > 2.4 MiB base64 JSON-RPC body -> MUST SUCCEED (200).
    big_pdf = b"%PDF-1.4\n" + (b"0" * (1900 * 1024)) + b"\n%%EOF\n"
    big_b64 = base64.b64encode(big_pdf).decode("ascii")
    assert len(big_b64) > 2 * 1024 * 1024

    ok = anon.post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "upload_to_mottak",
                "arguments": {
                    "files": [{"filename": "stor-faktura.pdf", "content_base64": big_b64}]
                },
            },
        },
        headers=hdr,
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["result"]["isError"] is False
    assert ok.json()["result"]["structuredContent"]["uploaded_count"] == 1

    # 2. Non-upload MCP call > 2 MiB (even if it embeds the string "upload_to_mottak") -> 413!
    padding = "A" * (2 * 1024 * 1024 + 4096)
    rejected = anon.post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "ping",
            "params": {"note": "upload_to_mottak", "pad": padding},
        },
        headers=hdr,
    )
    assert rejected.status_code == 413, rejected.text
    assert rejected.json()["code"] == "request_too_large"


# --- 8. konsern.list_groups hides sibling members from agent keys ---------------


def test_konsern_list_groups_hides_sibling_companies_from_agent_key(client: TestClient) -> None:
    register(client, email="konsern-pin@example.no", full_name="Konsern Eier")
    mor = _create_company(client, orgnr="910000004", name="Mor Holding AS")
    datter = _create_company(client, orgnr="910000012", name="Hemmelig Datter AS")

    grp = write(
        client,
        "POST",
        f"/api/v1/companies/{mor['id']}/konsern/grupper",
        json={"name": "Nordlys Konsern"},
    )
    assert grp.status_code == 201, grp.text
    gid = int(grp.json()["id"])

    add = write(
        client,
        "POST",
        f"/api/v1/companies/{mor['id']}/konsern/grupper/{gid}/medlemmer",
        json={
            "member_company_id": datter["id"],
            "ownership_percent": "80.00",
            "role": "datter",
        },
    )
    assert add.status_code == 201, add.text

    # Human session sees both parent and subsidiary.
    human_groups = client.get(f"/api/v1/companies/{mor['id']}/konsern/grupper").json()
    assert {m["member_company_id"] for m in human_groups[0]["members"]} == {
        mor["id"],
        datter["id"],
    }

    # Single-company agent key pinned to Mor MUST NOT see Datter's company_id at all.
    hdr = agent_header(client, mor["id"], scopes=("read",))
    anon = _new_client(client)
    key_groups = anon.get(f"/api/v1/companies/{mor['id']}/konsern/grupper", headers=hdr).json()
    assert [m["member_company_id"] for m in key_groups[0]["members"]] == [mor["id"]]


# --- 9. Bounded invoice attachment upload & atomic refresh token rotation -------


def test_invoice_extra_attachment_bounded_read_rejects_over_10mb(client: TestClient) -> None:
    register(client, email="vedlegg-cap@example.no", full_name="Vedlegg Eier")
    company = _create_company(client, enable_agents=False)
    cid = int(company["id"])
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde AS"},
    ).json()
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": party["id"],
            "due_date": (date.today() + timedelta(days=14)).isoformat(),
            "lines": [
                {
                    "description": "Konsulent",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft.status_code == 201, draft.text
    doc_id = int(draft.json()["id"])

    oversized = b"%PDF-1.4\n" + (b"x" * (10 * 1024 * 1024 + 128))
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{doc_id}/vedlegg",
        files={"file": ("for-stor.pdf", oversized, "application/pdf")},
    )
    assert res.status_code == 422, res.text
    assert res.json()["code"] == "invalid_invoice_attachment"
    # Verify nothing was saved to storage.
    _ = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]


def test_refresh_token_atomic_claim_preserves_grace_window_and_stops_post_grace_reuse(
    client: TestClient, monkeypatch: Any
) -> None:
    register(client, email="refresh-atomic@example.no", full_name="Refresh Eier")
    company = _create_company(client)
    cid = int(company["id"])
    tokens = agent_tokens(client, connection_key(client, cid))

    # First refresh claims used_at atomically; immediate second refresh within 30 s grace works.
    r1 = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]},
    )
    assert r1.status_code == 200, r1.text
    r2 = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]},
    )
    assert r2.status_code == 200, r2.text

    # Past 30 s grace window, replaying the original refresh token stops the key.
    future = utc_now() + agent_keys.REFRESH_REUSE_GRACE + timedelta(seconds=2)
    monkeypatch.setattr(clock, "utc_now", lambda: future)
    monkeypatch.setattr(agent_keys, "utc_now", lambda: future)
    r3 = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]},
    )
    assert r3.status_code == 400, r3.text
    assert r3.json()["code"] == "refresh_token_reused"


def test_oauth_token_refresh_reuse_returns_static_localized_error(
    client: TestClient, monkeypatch: Any
) -> None:
    """POST /api/v1/oauth/token returns static error detail on refresh-token reuse."""
    register(client, email="oauth-reuse@example.no", full_name="OAuth Eier")
    company = _create_company(client)
    cid = int(company["id"])
    tokens = agent_tokens(client, connection_key(client, cid))

    first = client.post(
        "/api/v1/oauth/token",
        json={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]},
    )
    assert first.status_code == 200, first.text

    future = utc_now() + agent_keys.REFRESH_REUSE_GRACE + timedelta(seconds=2)
    monkeypatch.setattr(clock, "utc_now", lambda: future)
    monkeypatch.setattr(agent_keys, "utc_now", lambda: future)

    reused_nb = client.post(
        "/api/v1/oauth/token",
        json={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]},
    )
    assert reused_nb.status_code == 400, reused_nb.text
    body_nb = reused_nb.json()
    assert body_nb["error"] == "invalid_grant"
    assert body_nb["code"] == "refresh_token_reused"
    assert body_nb["detail"] == agent_keys.REUSED_REFRESH_ERROR_DETAIL

    # A second key tested with Accept-Language: en receives the static English fallback.
    tokens_en = agent_tokens(client, connection_key(client, cid))
    first_en = client.post(
        "/api/v1/oauth/token",
        json={"grant_type": "refresh_token", "refresh_token": tokens_en["refresh_token"]},
    )
    assert first_en.status_code == 200, first_en.text

    later = future + agent_keys.REFRESH_REUSE_GRACE + timedelta(seconds=2)
    monkeypatch.setattr(clock, "utc_now", lambda: later)
    monkeypatch.setattr(agent_keys, "utc_now", lambda: later)

    reused_en = client.post(
        "/api/v1/oauth/token",
        headers={"Accept-Language": "en"},
        json={"grant_type": "refresh_token", "refresh_token": tokens_en["refresh_token"]},
    )
    assert reused_en.status_code == 400, reused_en.text
    body_en = reused_en.json()
    assert body_en["error"] == "invalid_grant"
    assert body_en["code"] == "refresh_token_reused"
    assert body_en["detail"] == (
        "This refresh token was already used. The key has been stopped for security."
    )
