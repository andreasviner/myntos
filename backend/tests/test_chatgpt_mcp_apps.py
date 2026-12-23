"""Tests for multi-agent MCP Apps (ChatGPT, Claude, Gemini):
- Mandatory boolean tool annotations on every MCP tool
- MCP Apps / OpenAI Apps SDK inline HTML widget resources (resources/list, resources/read)
- Unpaid/overdue sales invoice filtering, supplier purchases (2400), and VAT (MVA) summary tools
- OpenID discovery alias, openai-apps-challenge domain verification, long state, RFC 8707 resource
- Strict company isolation and zero-books ansatt role isolation
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos import ext
from myntos.auth.oauth_mcp import compute_pkce_s256_challenge
from myntos.core.config import get_settings
from myntos.ext import BrandConfig
from tests.conftest import join_company, register, write


def _create_company(
    client: TestClient,
    *,
    orgnr: str,
    name: str,
    vat_registered: bool = True,
) -> int:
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
            "first_financial_year": (date.today() - timedelta(days=30)).year,
            "address_line": "Kirkegata 2",
            "postal_code": "0153",
            "city": "Oslo",
            "vat_registered": vat_registered,
            "bank_account": "15062033158",
        },
    )
    assert res.status_code == 201, res.text
    company_id = int(res.json()["id"])
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{company_id}/agent-access",
            json={"enabled": True},
        ).status_code
        == 200
    )
    return company_id


def _mint_mcp_token(
    client: TestClient,
    *,
    company_id: int,
    scopes: list[str] | None = None,
    state: str | None = None,
    resource: str | None = None,
) -> dict[str, Any]:
    dcr = client.post(
        "/api/v1/oauth/register",
        json={
            "client_name": "Multi-Agent MCP Host",
            "redirect_uris": ["https://chatgpt.com/connector_platform_oauth_redirect"],
        },
    )
    assert dcr.status_code == 201, dcr.text
    client_id = dcr.json()["client_id"]

    verifier = "v" * 64
    challenge = compute_pkce_s256_challenge(verifier)
    auth_body: dict[str, Any] = {
        "client_id": client_id,
        "company_id": company_id,
        "redirect_uri": "https://chatgpt.com/connector_platform_oauth_redirect",
        "scopes": scopes or ["read", "write"],
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if state is not None:
        auth_body["state"] = state
    if resource is not None:
        auth_body["resource"] = resource
    auth = write(client, "POST", "/api/v1/oauth/authorize", json=auth_body)
    assert auth.status_code == 200, auth.text

    tok = client.post(
        "/api/v1/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": auth.json()["code"],
            "redirect_uri": "https://chatgpt.com/connector_platform_oauth_redirect",
            "code_verifier": verifier,
            **({"resource": resource} if resource else {}),
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert tok.status_code == 200, tok.text
    data: dict[str, Any] = tok.json()
    data["auth_state"] = auth.json()["state"]
    return data


def _mcp_call(
    client: TestClient,
    token: str,
    method: str,
    params: dict[str, Any] | None = None,
    req_id: int = 1,
) -> dict[str, Any]:
    res = client.post(
        "/api/v1/mcp",
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200, res.text
    body: dict[str, Any] = res.json()
    return body


def test_discovery_openid_alias_and_openai_apps_challenge(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    discovery_paths = (
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-authorization-server/api/v1/mcp",
        "/.well-known/openid-configuration",
        "/api/v1/oauth/metadata",
    )
    docs = []
    for path in discovery_paths:
        resp = client.get(path)
        assert resp.status_code == 200, (path, resp.text)
        data = resp.json()
        assert data["authorization_response_iss_parameter_supported"] is True, path
        assert data["token_endpoint"].endswith("/api/v1/oauth/token")
        assert data["registration_endpoint"].endswith("/api/v1/oauth/register")
        assert data["code_challenge_methods_supported"] == ["S256"]
        docs.append(data)
    assert len({d["issuer"] for d in docs}) == 1
    assert docs[0] == docs[1] == docs[2] == docs[3]

    # Unset openai-apps-challenge returns 404.
    assert client.get("/.well-known/openai-apps-challenge").status_code == 404

    # Configured token returns exact plain text.
    settings = get_settings()
    monkeypatch.setattr(settings, "openai_apps_challenge_token", "verify-tok-2026-abc")
    challenge = client.get("/.well-known/openai-apps-challenge")
    assert challenge.status_code == 200
    assert challenge.headers["content-type"].startswith("text/plain")
    assert challenge.text == "verify-tok-2026-abc"


def test_oauth_rfc9207_issuer_matches_across_metadata_info_and_authorize(
    client: TestClient,
) -> None:
    """RFC 9207: discovery metadata, /authorize/info, and /authorize expose identical issuer."""
    register(client, email="rfc9207@example.no", full_name="RFC 9207 Bruker")
    company_id = _create_company(client, orgnr="999000010", name="Issuer Test AS")

    meta = client.get("/.well-known/oauth-authorization-server").json()
    expected_issuer = meta["issuer"]
    assert meta["authorization_response_iss_parameter_supported"] is True

    cb = "http://localhost:8765/callback"
    dcr = client.post(
        "/api/v1/oauth/register",
        json={"client_name": "Codex CLI", "redirect_uris": [cb]},
    )
    assert dcr.status_code == 201, dcr.text
    client_id = dcr.json()["client_id"]

    info = client.get(
        "/api/v1/oauth/authorize/info",
        params={"client_id": client_id, "redirect_uri": cb},
    )
    assert info.status_code == 200, info.text
    assert info.json()["issuer"] == expected_issuer

    verifier = "r" * 64
    auth = write(
        client,
        "POST",
        "/api/v1/oauth/authorize",
        json={
            "client_id": client_id,
            "company_id": company_id,
            "redirect_uri": cb,
            "scopes": ["read"],
            "code_challenge": compute_pkce_s256_challenge(verifier),
            "code_challenge_method": "S256",
            "state": "codex-state",
        },
    )
    assert auth.status_code == 200, auth.text
    assert auth.json()["issuer"] == expected_issuer


def test_oauth_accepts_long_state_and_validates_resource_indicator(client: TestClient) -> None:
    register(client, email="longstate@example.no", full_name="Lang State")
    company_id = _create_company(client, orgnr="999000010", name="State Test AS")

    long_state = "S" * 1024
    tokens = _mint_mcp_token(
        client,
        company_id=company_id,
        state=long_state,
        resource=f"{str(client.base_url).rstrip('/')}/api/v1/mcp",
    )
    assert tokens["auth_state"] == long_state
    assert tokens["access_token"].startswith("myntos_at_")

    # Forged resource indicator pointing at another host is refused.
    dcr = client.post(
        "/api/v1/oauth/register",
        json={
            "client_name": "Evil Resource Test",
            "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
        },
    )
    verifier = "x" * 64
    bad_auth = write(
        client,
        "POST",
        "/api/v1/oauth/authorize",
        json={
            "client_id": dcr.json()["client_id"],
            "company_id": company_id,
            "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
            "scopes": ["read"],
            "code_challenge": compute_pkce_s256_challenge(verifier),
            "code_challenge_method": "S256",
            "resource": "https://evil.example/api/v1/mcp",
        },
    )
    assert bad_auth.status_code == 400


def test_mcp_tool_annotations_and_widgets_resources(client: TestClient) -> None:
    register(client, email="widgets@example.no", full_name="Widget Bruker")
    company_id = _create_company(client, orgnr="999000029", name="Widget Demo AS")
    token = _mint_mcp_token(client, company_id=company_id)["access_token"]

    init_reply = _mcp_call(client, token, "initialize")
    init_res = init_reply["result"]
    assert "resources" in init_res["capabilities"]
    assert init_res["serverInfo"]["name"] == "myntos-mcp"
    assert init_res["serverInfo"]["title"] == "Myntos MCP"

    tools = _mcp_call(client, token, "tools/list")["result"]["tools"]
    assert len(tools) >= 21
    for tool in tools:
        ann = tool.get("annotations")
        assert isinstance(ann, dict), f"missing annotations on {tool['name']}"
        assert isinstance(ann.get("readOnlyHint"), bool), tool["name"]
        assert isinstance(ann.get("destructiveHint"), bool), tool["name"]
        assert isinstance(ann.get("openWorldHint"), bool), tool["name"]
        assert ann["destructiveHint"] is False
        assert ann["openWorldHint"] is False

    by_name = {t["name"]: t for t in tools}
    assert by_name["list_invoices"]["annotations"]["readOnlyHint"] is True
    assert by_name["list_purchases"]["annotations"]["readOnlyHint"] is True
    assert by_name["get_vat_summary"]["annotations"]["readOnlyHint"] is True
    assert by_name["create_invoice_draft"]["annotations"]["readOnlyHint"] is False
    assert by_name["upload_to_mottak"]["annotations"]["readOnlyHint"] is False

    # Dual MCP Apps + OpenAI Apps SDK metadata on visual accounting tools.
    for tool_name, expected_uri in [
        ("list_invoices", "ui://widget/invoices.html"),
        ("list_purchases", "ui://widget/purchases.html"),
        ("get_vat_summary", "ui://widget/vat.html"),
        ("get_company_overview", "ui://widget/overview.html"),
        ("create_invoice_draft", "ui://widget/invoice-draft.html"),
        ("upload_to_mottak", "ui://widget/mottak-upload.html"),
    ]:
        meta = by_name[tool_name]["_meta"]
        assert meta["ui"]["resourceUri"] == expected_uri
        assert meta["openai/outputTemplate"] == expected_uri

    # resources/list + resources/read
    resources = _mcp_call(client, token, "resources/list")["result"]["resources"]
    uris = {r["uri"] for r in resources}
    assert {
        "ui://widget/invoices.html",
        "ui://widget/purchases.html",
        "ui://widget/vat.html",
        "ui://widget/overview.html",
        "ui://widget/invoice-draft.html",
        "ui://widget/mottak-upload.html",
    }.issubset(uris)
    for res_entry in resources:
        assert res_entry["mimeType"] == "text/html;profile=mcp-app"

    read_reply = _mcp_call(client, token, "resources/read", {"uri": "ui://widget/invoices.html"})[
        "result"
    ]
    content_item = read_reply["contents"][0]
    assert content_item["mimeType"] == "text/html;profile=mcp-app"
    assert "ui/notifications/tool-result" in content_item["text"]
    assert "window.openai" in content_item["text"]
    assert "Myntos" in content_item["text"]
    # Zero innerHTML usage anywhere in widget templates (prompt-injection / XSS safety).
    assert "innerHTML" not in content_item["text"]

    # Unknown resource URI returns clean JSON-RPC error.
    bad_uri = _mcp_call(client, token, "resources/read", {"uri": "ui://widget/nope.html"})
    assert bad_uri["error"]["code"] == -32002


def test_mcp_custom_brand_theming_and_ansatt_resource_isolation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    register(client, email="owner-brand@example.no", full_name="Eier Brand")
    company_id = _create_company(client, orgnr="999000037", name="Brand Selskap AS")

    custom = BrandConfig(
        name="FjordRegnskap",
        website_url="https://fjordregnskap.example",
        accent_color="#1255cc",
        ink_color="#0e1b2a",
    )
    monkeypatch.setattr(ext, "brand", lambda: custom)
    token = _mint_mcp_token(client, company_id=company_id)["access_token"]

    init_res = _mcp_call(client, token, "initialize")["result"]
    assert init_res["serverInfo"]["name"] == "fjordregnskap-mcp"
    assert init_res["serverInfo"]["title"] == "FjordRegnskap MCP"
    assert "FjordRegnskap" in init_res["instructions"]
    assert "Myntos" not in init_res["instructions"]

    widget_html = _mcp_call(client, token, "resources/read", {"uri": "ui://widget/invoices.html"})[
        "result"
    ]["contents"][0]["text"]
    assert "FjordRegnskap" in widget_html
    assert "#1255cc" in widget_html
    assert "https://fjordregnskap.example/faktura/" in widget_html
    assert "Myntos" not in widget_html

    # Zero-books employee (ansatt) sees zero accounting widget resources.
    join_company(
        client,
        company_id,
        email="ansatt-mcp@example.no",
        role="ansatt",
        full_name="Ansatt MCP",
    )
    emp_token = _mint_mcp_token(client, company_id=company_id, scopes=["read"])["access_token"]
    assert _mcp_call(client, emp_token, "resources/list")["result"]["resources"] == []
    denied_res = _mcp_call(
        client, emp_token, "resources/read", {"uri": "ui://widget/invoices.html"}
    )
    assert denied_res["error"]["code"] == -32002


def test_mcp_unpaid_invoices_purchases_vat_and_company_isolation(client: TestClient) -> None:
    register(client, email="books@example.no", full_name="Regnskap Bruker")
    company_a = _create_company(client, orgnr="999000045", name="Selskap A AS")
    company_b = _create_company(client, orgnr="999000053", name="Selskap B AS")
    today = date.today()
    past_due = (today - timedelta(days=10)).isoformat()
    future_due = (today + timedelta(days=14)).isoformat()

    # Issue two invoices in Company A: one overdue unpaid, one paid.
    draft1 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a}/faktura",
        json={
            "buyer_name": "Kunde Overdue AS",
            "buyer_orgnr": "910000012",
            "buyer_address_line": "Storgata 1",
            "buyer_postal_code": "0155",
            "buyer_city": "Oslo",
            "delivery_date": (today - timedelta(days=25)).isoformat(),
            "delivery_place": "Oslo",
            "due_date": past_due,
            "lines": [
                {
                    "description": "Rådgivning",
                    "quantity": "1",
                    "unit_price": "4560.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft1.status_code == 201, draft1.text
    inv1_id = draft1.json()["id"]
    issue1 = write(client, "POST", f"/api/v1/companies/{company_a}/faktura/{inv1_id}/utsted")
    assert issue1.status_code == 201, issue1.text

    draft2 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a}/faktura",
        json={
            "buyer_name": "Kunde Betalt AS",
            "buyer_orgnr": "910000020",
            "buyer_address_line": "Storgata 2",
            "buyer_postal_code": "0155",
            "buyer_city": "Oslo",
            "delivery_date": today.isoformat(),
            "delivery_place": "Oslo",
            "due_date": future_due,
            "lines": [
                {
                    "description": "Design",
                    "quantity": "1",
                    "unit_price": "2000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft2.status_code == 201, draft2.text
    inv2_id = draft2.json()["id"]
    issue2 = write(client, "POST", f"/api/v1/companies/{company_a}/faktura/{inv2_id}/utsted")
    assert issue2.status_code == 201, issue2.text
    pay2 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a}/faktura/{inv2_id}/innbetalinger",
        json={
            "paid_on": today.isoformat(),
            "amount": "2500.00",
            "payment_method": "bank",
        },
    )
    assert pay2.status_code == 201, pay2.text

    # Register one unpaid supplier invoice in Company A.
    sup = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a}/parties",
        json={"name": "Nordisk Leverandør AS", "party_type": "leverandor"},
    )
    assert sup.status_code == 201, sup.text
    sup_id = sup.json()["id"]
    bill = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a}/leverandorfakturaer",
        json={
            "party_id": sup_id,
            "invoice_number": "SUP-2026-1",
            "invoice_date": (today - timedelta(days=20)).isoformat(),
            "due_date": past_due,
            "description": "Kontorleie",
            "lines": [{"type_code": "husleie", "gross_amount": "5000.00"}],
        },
    )
    assert bill.status_code == 201, bill.text

    token_a = _mint_mcp_token(client, company_id=company_a, scopes=["read"])["access_token"]
    token_b = _mint_mcp_token(client, company_id=company_b, scopes=["read"])["access_token"]

    # list_invoices(payment_status="unpaid") returns only the unpaid 5 700 kr invoice.
    unpaid = _mcp_call(
        client,
        token_a,
        "tools/call",
        {"name": "list_invoices", "arguments": {"payment_status": "unpaid"}},
    )["result"]
    assert unpaid["isError"] is False
    assert unpaid["_meta"]["ui"]["resourceUri"] == "ui://widget/invoices.html"
    sc_inv = unpaid["structuredContent"]
    assert sc_inv["count"] == 1
    assert sc_inv["summary"]["unpaid_count"] == 1
    assert sc_inv["summary"]["unpaid_total_nok"] == "5700.00"
    assert sc_inv["summary"]["overdue_count"] == 1
    assert sc_inv["invoices"][0]["buyer_name"] == "Kunde Overdue AS"
    assert sc_inv["invoices"][0]["payment_state"] == "ubetalt"
    assert sc_inv["invoices"][0]["overdue"] is True

    # list_purchases(status="unpaid") returns the overdue supplier bill.
    purchases = _mcp_call(
        client,
        token_a,
        "tools/call",
        {"name": "list_purchases", "arguments": {"status": "unpaid"}},
    )["result"]
    assert purchases["isError"] is False
    assert purchases["_meta"]["openai/outputTemplate"] == "ui://widget/purchases.html"
    sc_pur = purchases["structuredContent"]
    assert sc_pur["count"] == 1
    assert sc_pur["summary"]["unpaid_count"] == 1
    assert sc_pur["summary"]["unpaid_total_nok"] == "5000.00"
    assert sc_pur["purchases"][0]["supplier_name"] == "Nordisk Leverandør AS"
    assert sc_pur["purchases"][0]["overdue"] is True

    # get_vat_summary returns output VAT from the two issued sales invoices (1140 + 500 = 1640).
    vat = _mcp_call(
        client,
        token_a,
        "tools/call",
        {"name": "get_vat_summary", "arguments": {"year": today.year}},
    )["result"]
    assert vat["isError"] is False
    assert vat["_meta"]["ui"]["resourceUri"] == "ui://widget/vat.html"
    sc_vat = vat["structuredContent"]
    assert sc_vat["vat_registered"] is True
    assert sc_vat["totals"]["output_vat"] == "1640.00"
    assert len(sc_vat["periods"]) >= 1

    # Strict company isolation: Company B's token sees 0 invoices, 0 purchases, 0 VAT.
    inv_b = _mcp_call(
        client,
        token_b,
        "tools/call",
        {"name": "list_invoices", "arguments": {"payment_status": "unpaid"}},
    )["result"]["structuredContent"]
    assert inv_b["count"] == 0
    pur_b = _mcp_call(
        client,
        token_b,
        "tools/call",
        {"name": "list_purchases", "arguments": {"status": "unpaid"}},
    )["result"]["structuredContent"]
    assert pur_b["count"] == 0
    vat_b = _mcp_call(
        client,
        token_b,
        "tools/call",
        {"name": "get_vat_summary", "arguments": {"year": today.year}},
    )["result"]["structuredContent"]
    assert vat_b["totals"]["output_vat"] == "0.00"
