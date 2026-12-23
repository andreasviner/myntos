"""End-to-end API and domain tests for time tracking, projects, and re-invoicing."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from tests.conftest import agent_header, register, write

THIS_YEAR = utc_now().year
ORGNR = "910000004"
SIBLING_ORGNR = "910000012"
CUSTOMER_ORGNR = "915933149"


def _setup_company(
    client: TestClient, *, email: str = "timer@example.no", orgnr: str = ORGNR
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email, full_name="Kari Konsulent")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "Konsulent AS",
            "first_financial_year": THIS_YEAR,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": True,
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


def _create_supplier(client: TestClient, company_id: int) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": "Leverandør AS"},
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def test_project_crud_with_customer_dimension_and_validation(client: TestClient) -> None:
    _, company = _setup_company(client)
    cid = company["id"]
    customer = _create_customer(client, cid)
    supplier = _create_supplier(client, cid)

    # Create a dimension + value to link optionally to the project.
    dim_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "PROSJ", "description": "Prosjekt"},
    )
    assert dim_resp.status_code == 201, dim_resp.text
    dim_id = next(d["id"] for d in dim_resp.json() if d["code"] == "PROSJ")
    val_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "100", "description": "Nettportal"},
    )
    assert val_resp.status_code == 201, val_resp.text
    dim_val_id = next(d for d in val_resp.json() if d["id"] == dim_id)["values"][0]["id"]

    # Auto-generated code P-001 when code omitted.
    p1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "name": "Nettportal 2026",
            "party_id": customer["id"],
            "dimension_value_id": dim_val_id,
            "default_hourly_rate": "1450.00",
            "default_tax_code": "3",
            "budget_hours": "40.00",
        },
    )
    assert p1.status_code == 201, p1.text
    body1 = p1.json()
    assert body1["code"] == "P-001"
    assert body1["party_id"] == customer["id"]
    assert body1["party_name"] == "Kunde AS"
    assert body1["dimension_value_id"] == dim_val_id
    assert "Nettportal" in body1["dimension_label"]
    assert body1["default_hourly_rate"] == "1450.00"
    assert body1["budget_hours"] == "40.00"
    assert body1["summary"]["budget_hours_remaining"] == "40.00"

    # Case-insensitive duplicate code refused with 409.
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"code": "p-001", "name": "Duplikat"},
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == "duplicate_project_code"

    # Linking a supplier party is refused with 422.
    bad_party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"name": "Feil part", "party_id": supplier["id"]},
    )
    assert bad_party.status_code == 422
    assert bad_party.json()["code"] == "invalid_timer_data"

    # Update project fields and clear optional links with explicit null.
    updated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/timer/prosjekter/{body1['id']}",
        json={
            "name": "Nettportal fase 2",
            "default_hourly_rate": "1600.00",
            "budget_hours": None,
            "dimension_value_id": None,
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Nettportal fase 2"
    assert updated.json()["default_hourly_rate"] == "1600.00"
    assert updated.json()["budget_hours"] is None
    assert updated.json()["dimension_value_id"] is None

    # Empty project can be deleted cleanly.
    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/timer/prosjekter/{body1['id']}")
    assert deleted.status_code == 204
    listed = client.get(f"/api/v1/companies/{cid}/timer/prosjekter")
    assert listed.status_code == 200
    assert listed.json() == []


def test_time_entries_summary_rebill_and_one_click_invoicing_lifecycle(client: TestClient) -> None:
    _, company = _setup_company(client, email="bill@example.no")
    cid = company["id"]
    customer = _create_customer(client, cid, "Fjordbygg AS")

    # Post an underlying cost voucher so a rebill expense can link to it.
    voucher = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "reise",
            "occurred_on": f"{THIS_YEAR}-05-02",
            "gross_amount": "1120.00",
            "description": "Togbillett Bergen",
        },
    )
    assert voucher.status_code == 201, voucher.text
    voucher_id = voucher.json()["id"]

    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "FB-26",
            "name": "Rådgivning Fjordbygg",
            "party_id": customer["id"],
            "default_hourly_rate": "1200.00",
            "default_tax_code": "3",
            "budget_hours": "20.00",
        },
    ).json()
    pid = proj["id"]

    # Log 3 entries: two billable "Utvikling" at default rate 1200, one billable
    # "Arkitektur" at custom rate 1500, and one non-billable internal meeting.
    e1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "worked_on": f"{THIS_YEAR}-05-01",
            "hours": "4.50",
            "activity": "Utvikling",
            "description": "API-design",
        },
    )
    assert e1.status_code == 201, e1.text
    assert e1.json()["hourly_rate"] == "1200.00"
    assert e1.json()["amount"] == "5400.00"
    assert e1.json()["user_name"] == "Kari Konsulent"

    e2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "worked_on": f"{THIS_YEAR}-05-02",
            "hours": "3.00",
            "activity": "Utvikling",
            "description": "Tester",
        },
    )
    assert e2.status_code == 201

    e3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "worked_on": f"{THIS_YEAR}-05-03",
            "hours": "2.00",
            "hourly_rate": "1500.00",
            "activity": "Arkitektur",
            "description": "Gjennomgang",
        },
    )
    assert e3.status_code == 201

    e_internal = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "worked_on": f"{THIS_YEAR}-05-03",
            "hours": "1.50",
            "billable": False,
            "activity": "Internmøte",
            "description": "Status",
        },
    )
    assert e_internal.status_code == 201

    # Add a rebill outlay with 15 % markup linked to the travel voucher.
    exp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/viderefakturering",
        json={
            "project_id": pid,
            "transaction_pk": voucher_id,
            "description": "Togreise Bergen",
            "cost_amount": "1000.00",
            "markup_percent": "15.00",
            "tax_code": "3",
        },
    )
    assert exp.status_code == 201, exp.text
    exp_body = exp.json()
    assert exp_body["billable_amount"] == "1150.00"
    assert exp_body["transaction_pk"] == voucher_id

    # Project with entries cannot be deleted (409 project_in_use).
    del_proj = write(client, "DELETE", f"/api/v1/companies/{cid}/timer/prosjekter/{pid}")
    assert del_proj.status_code == 409
    assert del_proj.json()["code"] == "project_in_use"

    # Verify derived summary before invoicing.
    overview = client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/oversikt")
    assert overview.status_code == 200
    summary = overview.json()["summary"]
    assert summary["total_hours"] == "11.00"
    assert summary["billable_hours"] == "9.50"
    assert summary["unbilled_hours"] == "9.50"
    assert summary["billed_hours"] == "0.00"
    # 7.5 * 1200 = 9000 + 2 * 1500 = 3000 -> 12000.00
    assert summary["unbilled_hours_amount"] == "12000.00"
    assert summary["unbilled_expenses_total"] == "1150.00"
    assert summary["unbilled_amount"] == "13150.00"
    assert summary["budget_hours_remaining"] == "9.00"
    assert summary["unbilled_entry_count"] == 3
    assert summary["unbilled_expense_count"] == 1

    # 1-click bill to draft invoice grouped by activity.
    billed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={"group_by": "aktivitet"},
    )
    assert billed.status_code == 201, billed.text
    billed_body = billed.json()
    assert billed_body["status"] == "utkast"
    assert billed_body["buyer_name"] == "Fjordbygg AS"
    assert billed_body["billed_entry_count"] == 3
    assert billed_body["billed_hours"] == "9.50"
    assert billed_body["billed_expense_count"] == 1
    assert billed_body["line_count"] == 3  # Arkitektur + Utvikling + Utlegg
    assert billed_body["net_total"] == "13150.00"
    assert billed_body["vat_total"] == "3287.50"
    assert billed_body["gross_total"] == "16437.50"

    # Verify the created draft invoice directly via /faktura/{id}.
    draft = client.get(f"/api/v1/companies/{cid}/faktura/{billed_body['document_id']}")
    assert draft.status_code == 200, draft.text
    draft_body = draft.json()
    assert draft_body["status"] == "utkast"
    # The project code is the project reference (BT-11), never the buyer's PO
    # (BT-13): a buyer matching on POs would find no order called «FB-26».
    assert draft_body["project_reference"] == "FB-26"
    assert draft_body["order_reference"] is None
    assert len(draft_body["lines"]) == 3
    assert draft_body["lines"][0]["unit_code"] == "HUR"
    assert Decimal(draft_body["lines"][0]["quantity"]) == Decimal("2.00")
    assert draft_body["lines"][1]["unit_code"] == "HUR"
    assert Decimal(draft_body["lines"][1]["quantity"]) == Decimal("7.50")
    assert draft_body["lines"][2]["unit_code"] == "EA"
    assert Decimal(draft_body["lines"][2]["unit_price"]) == Decimal("1150.00")

    # Summary now reflects billed hours and zero unbilled.
    after = client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/oversikt").json()["summary"]
    assert after["billed_hours"] == "9.50"
    assert after["unbilled_hours"] == "0.00"
    assert after["unbilled_amount"] == "0.00"

    # Invoiced entry cannot be edited or deleted (409 entry_already_invoiced).
    edit_invoiced = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/timer/registreringer/{e1.json()['id']}",
        json={"hours": "5.00"},
    )
    assert edit_invoiced.status_code == 409
    assert edit_invoiced.json()["code"] == "entry_already_invoiced"

    del_invoiced = write(
        client, "DELETE", f"/api/v1/companies/{cid}/timer/registreringer/{e1.json()['id']}"
    )
    assert del_invoiced.status_code == 409
    assert del_invoiced.json()["code"] == "entry_already_invoiced"

    # Invoiced expense cannot be deleted (409 expense_already_invoiced).
    del_exp = write(
        client, "DELETE", f"/api/v1/companies/{cid}/timer/viderefakturering/{exp_body['id']}"
    )
    assert del_exp.status_code == 409
    assert del_exp.json()["code"] == "expense_already_invoiced"

    # Re-billing the same project finds nothing left (409 nothing_to_invoice).
    again = write(
        client, "POST", f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer", json={}
    )
    assert again.status_code == 409
    assert again.json()["code"] == "nothing_to_invoice"

    # Explicitly re-billing an already invoiced entry refuses with 409 entry_already_invoiced.
    explicit_double = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={"entry_ids": [e1.json()["id"]]},
    )
    assert explicit_double.status_code == 409
    assert explicit_double.json()["code"] == "entry_already_invoiced"

    # Discarding the unissued draft invoice frees entries via ON DELETE SET NULL!
    discard = write(
        client, "DELETE", f"/api/v1/companies/{cid}/faktura/{billed_body['document_id']}"
    )
    assert discard.status_code == 204
    reopened = client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/oversikt").json()[
        "summary"
    ]
    assert reopened["unbilled_hours"] == "9.50"
    assert reopened["billed_hours"] == "0.00"

    # Re-bill per line ("linje") without expenses.
    billed_linje = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={"group_by": "linje", "include_expenses": False},
    )
    assert billed_linje.status_code == 201, billed_linje.text
    assert billed_linje.json()["line_count"] == 3  # 3 individual time entry lines
    assert billed_linje.json()["billed_expense_count"] == 0
    assert billed_linje.json()["net_total"] == "12000.00"


def test_timer_validation_inactive_project_and_customer_requirement(client: TestClient) -> None:
    _, company = _setup_company(client, email="val@example.no")
    cid = company["id"]

    # Project without customer.
    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"name": "Uten kunde", "default_hourly_rate": "1000.00"},
    ).json()
    pid = proj["id"]

    # Hours <= 0 or > 24 rejected (422).
    for bad_hours in ("0", "-1.00", "24.50"):
        resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/registreringer",
            json={
                "project_id": pid,
                "worked_on": date(THIS_YEAR, 4, 1).isoformat(),
                "hours": bad_hours,
                "activity": "Test",
            },
        )
        assert resp.status_code == 422

    # Valid entry logged.
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "worked_on": date(THIS_YEAR, 4, 1).isoformat(),
            "hours": "2.00",
            "activity": "Rådgivning",
        },
    )
    assert ok.status_code == 201

    # Billing without a customer on project or payload fails with 422 project_customer_required.
    no_cust = write(
        client, "POST", f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer", json={}
    )
    assert no_cust.status_code == 422
    assert no_cust.json()["code"] == "project_customer_required"

    # Passing party_id override succeeds.
    customer = _create_customer(client, cid, "Override Kunde AS")
    with_override = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={"party_id": customer["id"]},
    )
    assert with_override.status_code == 201
    assert with_override.json()["buyer_name"] == "Override Kunde AS"

    # Deactivating project blocks new entries and expenses (409 project_inactive).
    write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}",
        json={"active": False},
    )
    blocked_entry = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "worked_on": date(THIS_YEAR, 4, 2).isoformat(),
            "hours": "1.00",
            "activity": "Sent arbeid",
        },
    )
    assert blocked_entry.status_code == 409
    assert blocked_entry.json()["code"] == "project_inactive"


def test_timer_permissions_and_agent_approval_target(client: TestClient) -> None:
    _, company = _setup_company(client, email="owner-timer@example.no")
    cid = company["id"]
    customer = _create_customer(client, cid)

    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "AG-1",
            "name": "Agentprosjekt",
            "party_id": customer["id"],
            "default_hourly_rate": "1000.00",
        },
    ).json()
    pid = proj["id"]
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": pid,
            "worked_on": f"{THIS_YEAR}-06-01",
            "hours": "4.00",
            "activity": "Konsulent",
        },
    )

    # Invite a viewer: can read, cannot write.
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "viewer-timer@example.no", "role": "viewer"},
    )
    token = inv.json()["invite_url"].split("token=", maxsplit=1)[1]
    viewer = TestClient(client.app, base_url=str(client.base_url))
    register(viewer, "viewer-timer@example.no", full_name="Leser")
    write(viewer, "POST", "/api/v1/auth/invitations/accept", json={"token": token})

    assert viewer.get(f"/api/v1/companies/{cid}/timer/prosjekter").status_code == 200
    assert (
        write(
            viewer,
            "POST",
            f"/api/v1/companies/{cid}/timer/prosjekter",
            json={"name": "Forbudt"},
        ).status_code
        == 403
    )

    # Agent key with approval_scopes=("write",) holds POST .../fakturer and
    # populates the target description from approval_targets.py.
    hdr = agent_header(client, cid, scopes=("read",), approval_scopes=("write",))
    held = client.post(
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={"group_by": "aktivitet"},
        headers=hdr,
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]

    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}")
    assert card.status_code == 200, card.text
    card_body = card.json()
    assert card_body["label"] == "opprette fakturautkast fra timer og utlegg"
    assert any("AG-1" in line and "Agentprosjekt" in line for line in card_body["target"])

    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": []},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "done"
    assert approved.json()["result_status"] == 201


def test_bill_project_to_draft_carries_over_outlay_receipt_attachments(
    client: TestClient,
) -> None:
    """Finding 4: billing project outlays copies EHF-compatible voucher receipts onto the draft."""
    _, company = _setup_company(client, email="outlay-att@example.no")
    cid = company["id"]
    customer = _create_customer(client, cid)

    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "OUT-1",
            "name": "Reiseprosjekt",
            "party_id": customer["id"],
            "default_hourly_rate": "1200.00",
        },
    ).json()
    pid = proj["id"]

    # Post an expense voucher and attach a PDF receipt, a PNG receipt, a duplicate PDF, and a WebP.
    voucher = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "datakostnad",
            "occurred_on": f"{THIS_YEAR}-05-10",
            "gross_amount": "850.00",
            "description": "Togbillett Oslo-Bergen",
            "payment_method": "bank",
        },
    )
    assert voucher.status_code == 201, voucher.text
    tx_pk = voucher.json()["id"]

    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
    webp_bytes = b"RIFF\x10\x00\x00\x00WEBP" + b"\x00" * 12

    for fname, raw, mime in [
        ("togbillett.pdf", pdf_bytes, "application/pdf"),
        ("kvittering.png", png_bytes, "image/png"),
        ("togbillett-kopi.pdf", pdf_bytes, "application/pdf"),  # same sha256 -> deduped
        ("bilde.webp", webp_bytes, "image/webp"),  # not EHF-compatible -> skipped
    ]:
        up = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow/{tx_pk}/dokument",
            files={"file": (fname, raw, mime)},
        )
        assert up.status_code == 201, up.text

    exp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/viderefakturering",
        json={
            "project_id": pid,
            "transaction_pk": tx_pk,
            "description": "Togbillett Oslo-Bergen",
            "cost_amount": "850.00",
            "markup_percent": "0.00",
            "tax_code": "3",
        },
    )
    assert exp.status_code == 201, exp.text

    billed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={"include_expenses": True, "include_outlay_attachments": True},
    )
    assert billed.status_code == 201, billed.text
    body = billed.json()
    assert body["billed_expense_count"] == 1
    assert body["attached_receipt_count"] == 2

    extra_atts = client.get(
        f"/api/v1/companies/{cid}/utsendelse/faktura/{body['document_id']}/vedlegg"
    ).json()
    assert [att["filename"] for att in extra_atts] == ["togbillett.pdf", "kvittering.png"]
    assert all((att["description"] or "").startswith("Utlegg:") for att in extra_atts)

    # Also verify include_outlay_attachments=False skips copying receipts.
    exp2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/viderefakturering",
        json={
            "project_id": pid,
            "transaction_pk": tx_pk,
            "description": "Ekstra utlegg",
            "cost_amount": "200.00",
            "tax_code": "3",
        },
    )
    assert exp2.status_code == 201, exp2.text
    billed_no_att = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={"include_expenses": True, "include_outlay_attachments": False},
    )
    assert billed_no_att.status_code == 201, billed_no_att.text
    assert billed_no_att.json()["attached_receipt_count"] == 0
    extra_atts_2 = client.get(
        f"/api/v1/companies/{cid}/utsendelse/faktura/{billed_no_att.json()['document_id']}/vedlegg"
    ).json()
    assert extra_atts_2 == []


def test_bill_project_to_foreign_currency_gbp_draft_and_issue_uk_customer(
    client: TestClient,
) -> None:
    """Billing project hours + travel outlays in GBP converts exact NOK amounts cleanly."""
    _, company = _setup_company(client)
    cid = int(company["id"])

    uk_customer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Thames Advisory Ltd",
            "address_line": "10 Whitehall",
            "postal_code": "SW1A 2DY",
            "city": "London",
            "country": "GB",
        },
    ).json()

    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "P-GBP",
            "name": "UK Advisory",
            "party_id": uk_customer["id"],
            "default_hourly_rate": "1350.00",
            "default_tax_code": "52",
        },
    ).json()
    pid = proj["id"]

    # 10 hours * 1350 NOK = 13 500 NOK -> 1000.00 GBP at rate 13.50
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/registreringer",
            json={
                "project_id": pid,
                "worked_on": f"{THIS_YEAR}-06-15",
                "hours": "10.00",
                "activity": "Advisory",
            },
        ).status_code
        == 201
    )
    # 2700 NOK travel outlay -> 200.00 GBP at rate 13.50
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/timer/viderefakturering",
            json={
                "project_id": pid,
                "description": "London flights and hotel",
                "cost_amount": "2700.00",
                "markup_percent": "0.00",
                "tax_code": "52",
            },
        ).status_code
        == 201
    )

    billed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/fakturer",
        json={
            "currency_code": "GBP",
            "exchange_rate": "13.5000",
            "language": "en",
            "delivery_date": f"{THIS_YEAR}-06-15",
            "include_expenses": True,
        },
    )
    assert billed.status_code == 201, billed.text
    res = billed.json()
    assert res["currency_code"] == "GBP"
    assert res["exchange_rate"] == "13.5000"
    assert res["net_total"] == "1200.00"
    assert res["vat_total"] == "0.00"
    assert res["gross_total"] == "1200.00"

    draft_id = res["document_id"]
    draft = client.get(f"/api/v1/companies/{cid}/faktura/{draft_id}").json()
    assert draft["currency_code"] == "GBP"
    assert draft["language"] == "en"
    assert draft["buyer_country"] == "GB"
    assert draft["project_reference"] == "P-GBP"

    # Fill delivery_place (bokføringsforskriften § 5-1-1 nr. 4) then issue to UK customer
    # without a Norwegian orgnr.
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft_id}",
        json={"delivery_place": "London"},
    )
    assert patched.status_code == 200, patched.text

    issued = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{draft_id}/utsted",
        json={"issue_date": f"{THIS_YEAR}-06-15"},
    )
    assert issued.status_code == 201, issued.text
    assert issued.json()["status"] == "utstedt"
    assert issued.json()["currency_code"] == "GBP"
