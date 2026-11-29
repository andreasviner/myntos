"""Exportable chronological audit/event log (hendelseslogg): JSON, CSV, RBAC, isolation."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.api.v1 import arsoppgjor as arsoppgjor_api
from tests.conftest import (
    agent_header,
    insert_aarsregnskap_filing,
    insert_aksjonaer_filing,
    insert_mva_filing,
    insert_skattemelding_filing,
    join_company,
    register,
    write,
)

ORGNR_A = "910000004"
ORGNR_B = "910000012"


def _company(
    client: TestClient,
    org_id: int,
    *,
    orgnr: str = ORGNR_A,
    name: str = "Nordlys Konsult AS",
) -> dict[str, Any]:
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2026,
            "organisation_form": "AS",
            "vat_registered": True,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def test_audit_log_assembles_all_categories_and_filters_and_paginates(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(arsoppgjor_api, "_today", lambda: date(2027, 2, 1))
    session = register(client, email="kari@example.no", full_name="Kari Nordmann")
    company = _company(client, session["memberships"][0]["organization_id"])
    cid = company["id"]

    # 1. Bilag: post voucher via human session, reverse it, and post another via an agent key.
    cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2026-02-10",
            "gross_amount": "2500.00",
            "description": "Konsulentbistand",
            "payment_method": "bank",
        },
    )
    assert cf.status_code == 201, cf.text
    rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{cf.json()['id']}/reversal")
    assert rev.status_code == 201, rev.text

    post_hdr = agent_header(client, cid, scopes=("read", "write", "post"))
    cf_agent = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2026-02-11",
            "gross_amount": "1000.00",
            "description": "Automatisk ført",
            "payment_method": "bank",
        },
        headers=post_hdr,
    )
    assert cf_agent.status_code == 201, cf_agent.text

    # 2. Periodelas: lock and unlock January with a reason.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas",
            json={"aar": 2026, "maaned": 1, "notat": "Ferdig januar"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas-opp",
            json={"aar": 2026, "maaned": 1, "begrunnelse": "Rette bilagsdato i januar"},
        ).status_code
        == 200
    )

    # 3. Arsavslutning: close 2026 and reopen with a reason.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/arsavslutning",
            json={"aar": 2026, "skattekostnad": "0.00", "bekreftet": True},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/arsavslutning/gjenapning",
            json={
                "aar": 2026,
                "begrunnelse": "Mottok forsinket leverandørfaktura fra desember",
                "bekreftet": True,
            },
        ).status_code
        == 200
    )

    # 4. Innsending: MVA, skattemelding, RF-1086, RR-0002.
    insert_mva_filing(client, cid, year=2026, index=1, status="mottatt")
    insert_skattemelding_filing(client, cid, year=2026, status="mottatt")
    insert_aksjonaer_filing(client, cid, year=2026, status="bekreftet")
    insert_aarsregnskap_filing(client, cid, year=2026, status="mottatt")

    # 5. Tilgang: invite a colleague (creates pending invitation).
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "kollega@example.no", "full_name": "Ola Kollega", "role": "member"},
    )
    assert inv.status_code == 201, inv.text
    invite_url = inv.json()["invite_url"]

    # Fetch full audit log as human owner.
    resp = client.get(f"/api/v1/companies/{cid}/hendelseslogg?limit=200")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    categories = {e["category"] for e in data["entries"]}
    assert categories == {"bilag", "periodelas", "arsavslutning", "innsending", "tilgang"}

    # Strictly ordered newest-first.
    timestamps = [datetime.fromisoformat(e["occurred_at"]) for e in data["entries"]]
    assert timestamps == sorted(timestamps, reverse=True)

    # Never leaks invitation token/URL or secret hashes.
    raw_text = resp.text
    assert invite_url not in raw_text
    assert "token=" not in raw_text

    # Agent-posted voucher names the agent key label and author.
    agent_entries = [e for e in data["entries"] if e["via_agent_key"] == "Testagent"]
    assert len(agent_entries) == 1
    assert agent_entries[0]["actor_name"] == "Kari Nordmann"

    # Category filter works.
    lock_only = client.get(f"/api/v1/companies/{cid}/hendelseslogg?type=periodelas").json()
    assert lock_only["total"] == 2
    assert all(e["category"] == "periodelas" for e in lock_only["entries"])
    assert any(e["reason"] == "Rette bilagsdato i januar" for e in lock_only["entries"])

    # Pagination works.
    page1 = client.get(f"/api/v1/companies/{cid}/hendelseslogg?limit=3&offset=0").json()
    page2 = client.get(f"/api/v1/companies/{cid}/hendelseslogg?limit=3&offset=3").json()
    assert len(page1["entries"]) == 3
    assert len(page2["entries"]) == 3
    assert {e["id"] for e in page1["entries"]}.isdisjoint({e["id"] for e in page2["entries"]})
    assert page1["total"] == data["total"]

    # Date range validation: fra > til returns 422 invalid_report_period.
    bad_range = client.get(f"/api/v1/companies/{cid}/hendelseslogg?fra=2026-05-01&til=2026-04-01")
    assert bad_range.status_code == 422
    assert bad_range.json()["code"] == "invalid_report_period"

    # Narrow date range far in the past returns 0 entries cleanly.
    empty_range = client.get(
        f"/api/v1/companies/{cid}/hendelseslogg?fra=2020-01-01&til=2020-01-31"
    ).json()
    assert empty_range["total"] == 0
    assert empty_range["entries"] == []


def test_audit_log_rbac_hides_access_from_agent_keys_and_invitations_from_members(
    client: TestClient,
) -> None:
    session = register(client, email="owner@example.no", full_name="Eier")
    cid = _company(client, session["memberships"][0]["organization_id"])["id"]

    # Create a pending invitation.
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "hemmelig-invitert@example.no", "role": "viewer"},
    )
    assert inv.status_code == 201

    # Agent key with read must NEVER see `tilgang` events (neither unfiltered nor filtered).
    hdr = agent_header(client, cid, scopes=("read",))
    key_all = client.get(f"/api/v1/companies/{cid}/hendelseslogg", headers=hdr).json()
    assert all(e["category"] != "tilgang" for e in key_all["entries"])
    assert "hemmelig-invitert@example.no" not in str(key_all)

    key_tilgang = client.get(
        f"/api/v1/companies/{cid}/hendelseslogg?type=tilgang", headers=hdr
    ).json()
    assert key_tilgang["total"] == 0
    assert key_tilgang["entries"] == []

    # Human viewer sees memberships (MEMBER_READ) but NOT pending invitations (MEMBER_MANAGE).
    join_company(client, cid, email="leser@example.no", full_name="Leser", role="viewer")
    viewer_tilgang = client.get(f"/api/v1/companies/{cid}/hendelseslogg?type=tilgang").json()
    actions = {e["action"] for e in viewer_tilgang["entries"]}
    assert "Tilgang registrert" in actions
    assert "Invitasjon sendt" not in actions
    assert "hemmelig-invitert@example.no" not in str(viewer_tilgang)


def test_audit_log_csv_utf8_bom_semicolon_and_formula_injection_defence(
    client: TestClient,
) -> None:
    session = register(client, full_name="Åse Østberg")
    cid = _company(client, session["memberships"][0]["organization_id"], name="Bærum Ås AS")["id"]

    # Seed potentially dangerous spreadsheet formula strings in description and unlock reason.
    cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2026-03-05",
            "gross_amount": "500.00",
            "description": '=HYPERLINK("http://evil.invalid","klikk")',
            "payment_method": "bank",
        },
    )
    assert cf.status_code == 201
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas",
            json={"aar": 2026, "maaned": 3},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas-opp",
            json={"aar": 2026, "maaned": 3, "begrunnelse": "+cmd|' /C calc'!A0"},
        ).status_code
        == 200
    )

    resp = client.get(f"/api/v1/companies/{cid}/hendelseslogg/csv")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/csv")
    assert "attachment;" in resp.headers["content-disposition"]

    raw = resp.content
    # UTF-8 BOM for Norwegian Excel + CRLF line endings.
    assert raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" in raw

    text = raw.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    assert rows[0] == ["Hendelseslogg"]
    assert "Bærum Ås AS" in rows[1]
    assert rows[5] == [
        "Tidspunkt (Oslo)",
        "Kategori",
        "Handling",
        "Referanse",
        "Beskrivelse",
        "Begrunnelse",
        "Utført av",
        "Via nøkkel",
    ]
    data_rows = rows[6:]
    # Formula-injection payloads must be neutralized with a leading apostrophe.
    descriptions = [r[4] for r in data_rows]
    reasons = [r[5] for r in data_rows]
    assert any(d.startswith("'=HYPERLINK") for d in descriptions)
    assert any(r.startswith("'+cmd|") for r in reasons)
    assert any(r[6] == "Åse Østberg" for r in data_rows)

    # Filtered CSV respects `type=periodelas`.
    filtered = client.get(f"/api/v1/companies/{cid}/hendelseslogg/csv?type=periodelas")
    assert filtered.status_code == 200
    f_rows = list(csv.reader(io.StringIO(filtered.content.decode("utf-8-sig")), delimiter=";"))
    assert f_rows[3] == ["Kategori", "Periodelås"]
    assert all(r[1] == "Periodelås" for r in f_rows[6:])


def test_audit_log_strict_company_isolation(client: TestClient) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    comp_a = _company(client, org_id, orgnr=ORGNR_A, name="Klient En AS")
    comp_b = _company(client, org_id, orgnr=ORGNR_B, name="Klient To AS")

    write(
        client,
        "POST",
        f"/api/v1/companies/{comp_b['id']}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2026-04-05",
            "gross_amount": "9999.00",
            "description": "HEMMELIG-KLIENT-TO-TEKST",
            "payment_method": "bank",
        },
    )

    resp_a = client.get(f"/api/v1/companies/{comp_a['id']}/hendelseslogg")
    assert resp_a.status_code == 200
    assert "HEMMELIG-KLIENT-TO-TEKST" not in resp_a.text

    csv_a = client.get(f"/api/v1/companies/{comp_a['id']}/hendelseslogg/csv")
    assert csv_a.status_code == 200
    assert "HEMMELIG-KLIENT-TO-TEKST" not in csv_a.content.decode("utf-8-sig")


def test_revisor_reads_audit_log_with_revisor_label_and_no_private_invitations(
    client: TestClient,
) -> None:
    session = register(client, email="eier-rev@example.no", full_name="Eier Nordmann")
    company = _company(client, session["memberships"][0]["organization_id"])
    cid = company["id"]

    # Create a pending invitation for someone else that must remain hidden from revisor.
    pending = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={
            "email": "hemmelig-invitert@example.no",
            "full_name": "Hemmelig Gjest",
            "role": "member",
        },
    )
    assert pending.status_code == 201, pending.text
    secret_token = pending.json()["invite_url"].split("token=")[1]

    # Join a revisor to the company.
    join_company(
        client,
        cid,
        email="revisor@revisjon.no",
        full_name="Ragna Revisor",
        role="revisor",
    )

    resp = client.get(f"/api/v1/companies/{cid}/hendelseslogg?limit=200")
    assert resp.status_code == 200, resp.text
    entries = resp.json()["entries"]
    assert any(
        e["category"] == "tilgang"
        and e["action"] == "Tilgang registrert"
        and e["reference"] == "Revisor"
        for e in entries
    )
    assert "hemmelig-invitert@example.no" not in resp.text
    assert "Hemmelig Gjest" not in resp.text
    assert secret_token not in resp.text

    csv_resp = client.get(f"/api/v1/companies/{cid}/hendelseslogg/csv")
    assert csv_resp.status_code == 200, csv_resp.text
    csv_text = csv_resp.content.decode("utf-8-sig")
    assert "Revisor" in csv_text
    assert secret_token not in csv_text
