"""End-to-end tests for Remote MCP ``upload_to_mottak`` (Claude, Gemini, ChatGPT, etc.)."""

from __future__ import annotations

import base64
from datetime import date, timedelta
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import agent_header, join_company, register, write

# Minimal valid magic-byte payloads matching bilag_service.validate_document.
_SAMPLE_PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF\n"
_SAMPLE_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _create_company(
    client: TestClient,
    *,
    orgnr: str = "910000004",
    name: str = "Mottak MCP Demo AS",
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
            "vat_registered": True,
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


def _mcp_tool_call(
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


def test_mcp_upload_to_mottak_base64_and_data_uri_stores_in_mottak(client: TestClient) -> None:
    register(client, email="mcp-mottak@example.no", full_name="Mottak MCP Eier")
    company_id = _create_company(client)
    hdr = agent_header(client, company_id, scopes=("read", "write"))

    # Permissions check lists upload_to_mottak in draft_tools, never read_tools.
    perms = _mcp_tool_call(client, hdr, tool_name="get_agent_permissions", arguments={})
    assert perms["isError"] is False
    mcp_tools = perms["structuredContent"]["mcp_tools"]
    assert "upload_to_mottak" in mcp_tools["draft_tools"]
    assert "upload_to_mottak" not in mcp_tools["read_tools"]

    pdf_data_uri = "data:application/pdf;base64," + base64.b64encode(_SAMPLE_PDF).decode("ascii")
    png_b64 = base64.b64encode(_SAMPLE_PNG).decode("ascii")

    res = _mcp_tool_call(
        client,
        hdr,
        tool_name="upload_to_mottak",
        arguments={
            "note": "Kaffekvittering og PDF-faktura",
            "files": [
                {"filename": "faktura-1001.pdf", "content_base64": pdf_data_uri},
                {"filename": "kvittering.png", "content_base64": png_b64},
            ],
        },
        req_id=2,
    )
    assert res["isError"] is False, res
    sc = res["structuredContent"]
    assert sc["company_id"] == company_id
    assert sc["uploaded_count"] == 2
    assert sc["source_kind"] == "opplasting"
    assert sc["sender_trust"] == "egen_opplasting"
    assert res["_meta"]["ui"]["resourceUri"] == "ui://widget/mottak-upload.html"
    assert res["_meta"]["openai/outputTemplate"] == "ui://widget/mottak-upload.html"

    docs = sc["documents"]
    assert len(docs) == 2
    assert {d["filename"] for d in docs} == {"faktura-1001.pdf", "kvittering.png"}
    assert all(d["status"] == "ny" for d in docs)
    assert all(d["source_kind"] == "opplasting" for d in docs)
    assert all(d["subject"] == "Kaffekvittering og PDF-faktura" for d in docs)

    # Items appear in the exact same Mottatt inbox on PC/web/mobile with original bytes intact.
    listed = client.get(f"/api/v1/companies/{company_id}/mottak/epost?status=ny")
    assert listed.status_code == 200, listed.text
    rows = listed.json()
    assert len(rows) == 2
    by_name = {r["filename"]: r for r in rows}
    assert by_name["faktura-1001.pdf"]["source_kind"] == "opplasting"
    assert by_name["faktura-1001.pdf"]["sender_trust"] == "egen_opplasting"
    assert by_name["faktura-1001.pdf"]["security_warnings"] == []

    dl_pdf = client.get(
        f"/api/v1/companies/{company_id}/mottak/epost/{by_name['faktura-1001.pdf']['id']}/fil"
    )
    assert dl_pdf.status_code == 200
    assert dl_pdf.content == _SAMPLE_PDF

    dl_png = client.get(
        f"/api/v1/companies/{company_id}/mottak/epost/{by_name['kvittering.png']['id']}/fil"
    )
    assert dl_png.status_code == 200
    assert dl_png.content == _SAMPLE_PNG

    # Uploading the exact same file again without an idempotency key flags a duplicate.
    dup_res = _mcp_tool_call(
        client,
        hdr,
        tool_name="upload_to_mottak",
        arguments={"files": [{"filename": "kvittering-kopi.png", "content_base64": png_b64}]},
        req_id=3,
    )
    assert dup_res["isError"] is False, dup_res
    assert dup_res["structuredContent"]["documents"][0]["possible_duplicate_reason"] == "same_file"


def test_mcp_upload_to_mottak_idempotency_replay_and_conflict(client: TestClient) -> None:
    register(client, email="mcp-mottak-idem@example.no", full_name="Idempotens Bruker")
    company_id = _create_company(client, orgnr="910000012", name="Idempotens AS")
    hdr = agent_header(client, company_id, scopes=("read", "write"))
    pdf_b64 = base64.b64encode(_SAMPLE_PDF).decode("ascii")
    png_b64 = base64.b64encode(_SAMPLE_PNG).decode("ascii")

    first = _mcp_tool_call(
        client,
        hdr,
        tool_name="upload_to_mottak",
        arguments={
            "idempotency_key": "mottak-upload-uuid-001",
            "note": "Reisekvittering",
            "files": [{"filename": "reise.pdf", "content_base64": pdf_b64}],
        },
        req_id=1,
    )
    assert first["isError"] is False, first
    first_id = first["structuredContent"]["documents"][0]["id"]
    assert first["structuredContent"].get("idempotency_replayed") is not True

    # Identical retry replays without creating a second Mottatt row.
    replay = _mcp_tool_call(
        client,
        hdr,
        tool_name="upload_to_mottak",
        arguments={
            "idempotency_key": "mottak-upload-uuid-001",
            "note": "Reisekvittering",
            "files": [{"filename": "reise.pdf", "content_base64": pdf_b64}],
        },
        req_id=2,
    )
    assert replay["isError"] is False, replay
    assert replay["structuredContent"]["idempotency_replayed"] is True
    assert replay["structuredContent"]["documents"][0]["id"] == first_id

    listed = client.get(f"/api/v1/companies/{company_id}/mottak/epost?status=ny").json()
    assert len(listed) == 1

    # Reusing the same idempotency_key with different content is refused.
    conflict = _mcp_tool_call(
        client,
        hdr,
        tool_name="upload_to_mottak",
        arguments={
            "idempotency_key": "mottak-upload-uuid-001",
            "note": "Reisekvittering",
            "files": [{"filename": "annet.png", "content_base64": png_b64}],
        },
        req_id=3,
    )
    assert conflict["isError"] is True
    assert conflict["structuredContent"]["error"] == "idempotency_conflict"


def test_mcp_upload_to_mottak_enforces_scopes_roles_isolation_and_magic_bytes(
    client: TestClient,
) -> None:
    register(client, email="mcp-mottak-sec@example.no", full_name="Sikkerhet Eier")
    company_id = _create_company(client, orgnr="910000020", name="Sikkerhet AS")
    other_company_id = _create_company(client, orgnr="910000039", name="Annet Selskap AS")
    png_b64 = base64.b64encode(_SAMPLE_PNG).decode("ascii")
    valid_args = {"files": [{"filename": "bilag.png", "content_base64": png_b64}]}

    # 1. Read-only key cannot upload (missing_scope) and sees empty draft_tools.
    read_hdr = agent_header(client, company_id, scopes=("read",))
    no_scope = _mcp_tool_call(
        client, read_hdr, tool_name="upload_to_mottak", arguments=valid_args, req_id=1
    )
    assert no_scope["isError"] is True
    assert no_scope["structuredContent"]["error"] == "missing_scope"

    read_perms = _mcp_tool_call(
        client, read_hdr, tool_name="get_agent_permissions", arguments={}, req_id=10
    )
    assert read_perms["structuredContent"]["mcp_tools"]["draft_tools"] == []

    # 2. Approval-gated write key CANNOT bypass /godkjenning/ via MCP.
    approval_hdr = agent_header(client, company_id, scopes=("read",), approval_scopes=("write",))
    gated = _mcp_tool_call(
        client, approval_hdr, tool_name="upload_to_mottak", arguments=valid_args, req_id=2
    )
    assert gated["isError"] is True
    assert gated["structuredContent"]["error"] == "approval_required"

    # 3. Cross-company argument is blocked by the company pin.
    write_hdr = agent_header(client, company_id, scopes=("read", "write"))
    cross = _mcp_tool_call(
        client,
        write_hdr,
        tool_name="upload_to_mottak",
        arguments={**valid_args, "company_id": other_company_id},
        req_id=3,
    )
    assert cross["isError"] is True
    assert cross["structuredContent"]["error"] == "company_scope_violation"

    # 4. Disguised HTML/script file is rejected by magic-byte validation without storing anything.
    evil_b64 = base64.b64encode(b"<html><script>alert(1)</script></html>").decode("ascii")
    evil = _mcp_tool_call(
        client,
        write_hdr,
        tool_name="upload_to_mottak",
        arguments={"files": [{"filename": "faktura.pdf", "content_base64": evil_b64}]},
        req_id=4,
    )
    assert evil["isError"] is True
    assert evil["structuredContent"]["error"] == "unsupported_document"

    # 5. Bad base64 and >10 files are rejected cleanly.
    bad_b64 = _mcp_tool_call(
        client,
        write_hdr,
        tool_name="upload_to_mottak",
        arguments={"files": [{"filename": "x.png", "content_base64": "!!!not-base64!!!"}]},
        req_id=5,
    )
    assert bad_b64["isError"] is True
    assert bad_b64["structuredContent"]["error"] == "invalid_params"

    too_many = _mcp_tool_call(
        client,
        write_hdr,
        tool_name="upload_to_mottak",
        arguments={
            "files": [{"filename": f"f-{i}.png", "content_base64": png_b64} for i in range(11)]
        },
        req_id=6,
    )
    assert too_many["isError"] is True
    assert too_many["structuredContent"]["error"] == "invalid_params"

    # Verify the upload widget resource renders safely with zero innerHTML.
    widget = client.post(
        "/api/v1/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 7,
            "method": "resources/read",
            "params": {"uri": "ui://widget/mottak-upload.html"},
        },
        headers=write_hdr,
    ).json()["result"]
    html = widget["contents"][0]["text"]
    assert "renderMottakUpload" in html
    assert "/innkommende/" in html
    assert "innerHTML" not in html

    # Verify nothing leaked into Mottatt for either company before switching to viewer.
    assert client.get(f"/api/v1/companies/{company_id}/mottak/epost?status=ny").json() == []
    assert client.get(f"/api/v1/companies/{other_company_id}/mottak/epost?status=ny").json() == []

    # 6. Viewer (Leser) role cannot mint a write key (422) and gets permission_denied on upload.
    join_company(client, company_id, email="leser-mottak@example.no", role="viewer")
    viewer_write_attempt = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": "Leser Write", "scopes": ["read", "write"], "approval_scopes": []},
    )
    assert viewer_write_attempt.status_code == 422
    assert viewer_write_attempt.json()["code"] == "invalid_agent_scope"

    viewer_key_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": "Leser Agent", "scopes": ["read"], "approval_scopes": []},
    )
    assert viewer_key_resp.status_code == 201, viewer_key_resp.text
    viewer_tok_resp = client.post(
        "/api/v1/agent/token",
        json={
            "grant_type": "connection_key",
            "connection_key": viewer_key_resp.json()["connection_key"],
        },
    )
    assert viewer_tok_resp.status_code == 200, viewer_tok_resp.text
    viewer_hdr = {"Authorization": f"Bearer {viewer_tok_resp.json()['access_token']}"}
    viewer_res = _mcp_tool_call(
        client, viewer_hdr, tool_name="upload_to_mottak", arguments=valid_args, req_id=8
    )
    assert viewer_res["isError"] is True
    assert viewer_res["structuredContent"]["error"] == "permission_denied"
