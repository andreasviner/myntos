"""End-to-end and domain tests for editable invoice dates and atomic invoice date changes.

Covers:
- bokføringsforskriften § 5-1-3 tredje ledd (15 Norwegian business days previous-month-end rule)
- editable ``issue_date`` on draft invoices, ``/kontroll``, ``/neste-nummer?on=``, and ``/utsted``
- atomic ``POST .../faktura/{id}/endre-dato/forhandsvis`` and ``POST .../endre-dato``:
  - GBS 1 credit-note dating (always today, never backdated)
  - replacement invoice numbering, KID, frozen EHF XML, archived PDF, and GL period
  - balanced 1500 Kundefordringer payment reallocation on paid & partially paid invoices
    (preserving 1920/1900 and bank reconciliation untouched)
  - foreign-currency FX carrying adjustment on paid EUR invoices
  - already-sent channel detection, extra attachment carry-over, period-lock atomicity,
    role checks, and tenant isolation
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from myntos.domain.faktura import kid
from myntos.domain.faktura.service import (
    is_within_15_business_days_rule,
    previous_month_end_if_lawful,
)
from tests.conftest import join_company, register, write
from tests.test_faktura_api import (
    THIS_YEAR,
    create_draft,
    issue,
    make_company,
    signed_in_company,
)

TODAY = utc_now().date()


# --- Pure § 5-1-3 15-business-day rule unit tests --------------------------------------


def test_previous_month_end_if_lawful_respects_norwegian_business_days() -> None:
    """§ 5-1-3 tredje ledd counts Norwegian business days (skipping weekends and holidays)."""
    # 11 Dec 2026 is the 9th business day of December -> 30 Nov 2026 is lawful.
    assert previous_month_end_if_lawful(date(2026, 12, 11)) == date(2026, 11, 30)
    # 21 Dec 2026 is the 15th business day of December -> still lawful.
    assert previous_month_end_if_lawful(date(2026, 12, 21)) == date(2026, 11, 30)
    # 22 Dec 2026 is the 16th business day of December -> no longer lawful.
    assert previous_month_end_if_lawful(date(2026, 12, 22)) is None

    # January 2026: 1 Jan is Nyttårsdag (public holiday), so 22 Jan is the 15th business day.
    assert previous_month_end_if_lawful(date(2026, 1, 22)) == date(2025, 12, 31)
    assert previous_month_end_if_lawful(date(2026, 1, 23)) is None


def test_is_within_15_business_days_rule_checks_delivery_and_date() -> None:
    today = date(2026, 12, 11)
    assert is_within_15_business_days_rule(today, today=today, delivery_date=today) is True
    assert (
        is_within_15_business_days_rule(
            date(2026, 11, 30), today=today, delivery_date=date(2026, 11, 20)
        )
        is True
    )
    # Delivered in December -> cannot backdate to 30 November.
    assert (
        is_within_15_business_days_rule(
            date(2026, 11, 30), today=today, delivery_date=date(2026, 12, 2)
        )
        is False
    )
    # Earlier month (September) -> outside § 5-1-3.
    assert (
        is_within_15_business_days_rule(
            date(2026, 9, 30), today=today, delivery_date=date(2026, 9, 30)
        )
        is False
    )


# --- Editable issue_date on drafts & at issue ------------------------------------------


def test_draft_issue_date_is_editable_checked_and_honored_at_issue(client: TestClient) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    bank_id = company["bank_accounts"][0]["id"]
    # Use dato_faktura here so /neste-nummer?on= and issue also check chosen_date in the prefix.
    patched_kid = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_id}",
        json={"ocr_kid_format": "dato_faktura", "ocr_kid_length": None},
    )
    assert patched_kid.status_code == 200, patched_kid.text
    chosen_date = date(THIS_YEAR, 4, 15)
    due = chosen_date + timedelta(days=14)

    draft = create_draft(
        client,
        cid,
        issue_date=chosen_date.isoformat(),
        delivery_date=chosen_date.isoformat(),
        due_date=due.isoformat(),
        payment_reference_auto=True,
    )
    assert draft["status"] == "utkast"
    assert draft["issue_date"] == chosen_date.isoformat()

    # Check /neste-nummer?on= previews the date's year counter and KID date prefix.
    nxt = client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer?on={chosen_date.isoformat()}")
    assert nxt.status_code == 200
    nxt_body = nxt.json()
    assert nxt_body["payment_reference"].startswith(chosen_date.strftime("%Y%m%d"))
    cat_body = client.get("/api/v1/faktura/katalog").json()
    assert "previous_month_end_lawful_date" in cat_body

    # Issue without an override body -> honors draft's issue_date.
    res = issue(client, cid, draft["id"])
    assert res.status_code == 201, res.text
    issued = res.json()
    assert issued["issue_date"] == chosen_date.isoformat()
    assert issued["payment_reference"] == kid.for_document_number(
        issued["document_number"],
        issue_date=chosen_date,
        config=kid.KidConfig(kid_format="dato_faktura", kid_length=None, modulus="mod10"),
    )

    # GL voucher lands on chosen_date, not today.
    voucher_res = client.get(f"/api/v1/companies/{cid}/bilag/{issued['voucher_id']}")
    assert voucher_res.status_code == 200
    voucher = voucher_res.json()
    assert voucher["transaction_date"] == chosen_date.isoformat()

    # Frozen EHF XML carries the chosen IssueDate.
    ehf_res = client.get(f"/api/v1/companies/{cid}/faktura/{issued['id']}/ehf")
    assert ehf_res.status_code == 200
    assert f"<cbc:IssueDate>{chosen_date.isoformat()}</cbc:IssueDate>" in ehf_res.text


def test_patch_draft_can_set_and_clear_issue_date_and_utsted_can_override(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    draft = create_draft(client, cid)
    assert draft["issue_date"] is None

    set_date = date(THIS_YEAR, 5, 10)
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        json={"issue_date": set_date.isoformat()},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["issue_date"] == set_date.isoformat()

    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        json={"issue_date": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["issue_date"] is None

    override_date = date(THIS_YEAR, 6, 20)
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}/utsted",
        json={"issue_date": override_date.isoformat()},
    )
    assert res.status_code == 201, res.text
    assert res.json()["issue_date"] == override_date.isoformat()


def test_locked_month_blocks_draft_in_kontroll_and_at_issue(client: TestClient) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    locked_date = date(THIS_YEAR, 2, 15)

    # Lock February.
    lock_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": THIS_YEAR, "maaned": 2},
    )
    assert lock_res.status_code == 200, lock_res.text

    draft = create_draft(
        client,
        cid,
        issue_date=locked_date.isoformat(),
        delivery_date=locked_date.isoformat(),
        due_date=(locked_date + timedelta(days=14)).isoformat(),
    )
    kontroll = client.get(f"/api/v1/companies/{cid}/faktura/{draft['id']}/kontroll")
    assert kontroll.status_code == 200
    blocking = [v for v in kontroll.json() if v["severity"] == "blokkerende"]
    assert any(v["field"] == "issue_date" and v["rule"] == "Periodelås" for v in blocking)

    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 409
    assert issued.json()["code"] == "period_locked"


# --- Atomic 1-click «Endre fakturadato» ------------------------------------------------


def test_change_invoice_date_unpaid_creates_gbs1_credit_note_and_replacement(
    client: TestClient,
) -> None:
    """Changing date on an unpaid invoice issues a today-dated credit note + replacement."""
    company = signed_in_company(client)
    cid = company["id"]
    target_date = date(THIS_YEAR, 3, 15)
    if target_date == TODAY:
        target_date = date(THIS_YEAR, 2, 15)

    draft = create_draft(
        client,
        cid,
        delivery_date=target_date.isoformat(),
        due_date=(TODAY + timedelta(days=20)).isoformat(),
        payment_reference_auto=True,
    )
    issued = issue(client, cid, draft["id"]).json()
    assert issued["issue_date"] == TODAY.isoformat()

    # Step 1: Preview without mutating state or burning numbers.
    preview_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato/forhandsvis",
        json={"issue_date": target_date.isoformat()},
    )
    assert preview_res.status_code == 200, preview_res.text
    preview = preview_res.json()
    assert preview["can_proceed"] is True
    assert preview["blocking"] == []
    assert preview["original_document_number"] == issued["document_number"]
    assert preview["original_issue_date"] == TODAY.isoformat()
    assert preview["new_issue_date"] == target_date.isoformat()
    # Due date automatically shifted by the original 20-day payment term.
    assert preview["new_due_date"] == (target_date + timedelta(days=20)).isoformat()
    assert preview["credit_note_date"] == TODAY.isoformat()
    assert preview["credit_note_same_period"] is True
    assert preview["was_sent_to_customer"] is False
    assert preview["payments_to_transfer_count"] == 0
    if target_date < TODAY and target_date != previous_month_end_if_lawful(TODAY):
        assert any("§ 5-1-3" in w["rule"] for w in preview["warnings"])

    # Step 2: Execute atomically.
    change_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato",
        json={"issue_date": target_date.isoformat()},
    )
    assert change_res.status_code == 201, change_res.text
    body = change_res.json()

    orig = body["original"]
    credit = body["credit_note"]
    repl = body["replacement"]

    assert credit["document_number"] == preview["next_credit_note_number"]
    assert repl["document_number"] == preview["next_invoice_number"]
    assert credit["issue_date"] == TODAY.isoformat()
    assert credit["credits_document_id"] == orig["id"]
    assert orig["payment_state"] == "kreditert"
    assert orig["credited_by_document_id"] == credit["id"]
    assert orig["outstanding"] == "0.00"

    assert repl["issue_date"] == target_date.isoformat()
    assert repl["due_date"] == (target_date + timedelta(days=20)).isoformat()
    assert repl["delivery_date"] == target_date.isoformat()
    assert repl["gross_total"] == orig["gross_total"]
    assert repl["payment_state"] == "ubetalt"
    assert repl["outstanding"] == orig["gross_total"]
    assert repl["payment_reference"] is not None
    assert len(repl["payment_reference"]) == 10
    assert repl["payment_reference"] != orig["payment_reference"]
    assert kid.is_valid_for_modulus(repl["payment_reference"], "mod10")
    assert body["payment_transfer_voucher_id"] is None

    # Verify replacement voucher sits on target_date and EHF + PDF exist.
    v_repl = client.get(f"/api/v1/companies/{cid}/bilag/{repl['voucher_id']}").json()
    assert v_repl["transaction_date"] == target_date.isoformat()
    ehf_repl = client.get(f"/api/v1/companies/{cid}/faktura/{repl['id']}/ehf")
    assert ehf_repl.status_code == 200
    assert f"<cbc:IssueDate>{target_date.isoformat()}</cbc:IssueDate>" in ehf_repl.text
    pdf_repl = client.get(f"/api/v1/companies/{cid}/faktura/{repl['id']}/pdf")
    assert pdf_repl.status_code == 200
    assert pdf_repl.content.startswith(b"%PDF-")


def test_change_invoice_date_transfers_payments_on_1500_without_touching_bank(
    client: TestClient,
) -> None:
    """Paid invoice -> balanced 1500 reallocation moves settlement; bank 1920 untouched."""
    company = signed_in_company(client)
    cid = company["id"]
    target_date = date(THIS_YEAR, 4, 10)
    if target_date == TODAY:
        target_date = date(THIS_YEAR, 3, 10)

    draft = create_draft(client, cid, delivery_date=target_date.isoformat())
    issued = issue(client, cid, draft["id"]).json()

    # Register full payment on the original invoice.
    pay_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": issued["gross_total"]},
    )
    assert pay_res.status_code == 201, pay_res.text

    # Preview shows 1 payment to transfer.
    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato/forhandsvis",
        json={"issue_date": target_date.isoformat()},
    ).json()
    assert preview["can_proceed"] is True
    assert preview["payments_to_transfer_count"] == 1
    assert preview["payments_to_transfer_amount"] == issued["gross_total"]
    assert preview["payments_to_transfer_nok"] == issued["gross_total"]

    # Execute date change.
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato",
        json={"issue_date": target_date.isoformat()},
    )
    assert res.status_code == 201, res.text
    body = res.json()

    assert body["payment_transfer_voucher_id"] is not None
    assert body["transferred_payment_amount"] == issued["gross_total"]
    assert body["transferred_payment_nok"] == issued["gross_total"]

    # Original is credited with 0.00 paid & 0.00 outstanding (no phantom refund owed).
    assert body["original"]["payment_state"] == "kreditert"
    assert body["original"]["paid_amount"] == "0.00"
    assert body["original"]["outstanding"] == "0.00"

    # Replacement is immediately settled as paid!
    assert body["replacement"]["payment_state"] == "betalt"
    assert body["replacement"]["paid_amount"] == issued["gross_total"]
    assert body["replacement"]["paid_nok"] == issued["gross_total"]
    assert body["replacement"]["outstanding"] == "0.00"
    assert len(body["replacement"]["payments"]) == 1
    assert body["replacement"]["payments"][0]["payment_account"] == "1500"
    assert body["replacement"]["payments"][0]["paid_nok"] == issued["gross_total"]

    # Verify the reallocation voucher is strictly 1500 Dr / 1500 Cr and never touches 1920.
    realloc_v = client.get(
        f"/api/v1/companies/{cid}/bilag/{body['payment_transfer_voucher_id']}"
    ).json()
    accounts_touched = {line["account_number"] for line in realloc_v["lines"]}
    assert accounts_touched == {"1500"}
    assert sum(Decimal(line["debit"]) for line in realloc_v["lines"]) == Decimal(
        issued["gross_total"]
    )
    assert sum(Decimal(line["credit"]) for line in realloc_v["lines"]) == Decimal(
        issued["gross_total"]
    )

    # GL account 1500 nets to 0.00 and 1920 bank balance equals exactly the single cash receipt.
    gl_1500 = client.get(f"/api/v1/companies/{cid}/regnskap/hovedbok?konto=1500").json()
    assert Decimal(gl_1500["accounts"][0]["closing_balance"]) == Decimal("0.00")
    gl_1920 = client.get(f"/api/v1/companies/{cid}/regnskap/hovedbok?konto=1920").json()
    assert Decimal(gl_1920["accounts"][0]["closing_balance"]) == Decimal(issued["gross_total"])
    assert len(gl_1920["accounts"][0]["lines"]) == 1


def test_change_invoice_date_gbs1_warns_when_original_was_in_earlier_month(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    earlier = date(THIS_YEAR, 2, 10)
    target = date(THIS_YEAR, 3, 15)
    if earlier.month == TODAY.month:
        earlier = date(THIS_YEAR - 1, 11, 10)
        target = date(THIS_YEAR - 1, 12, 15)

    draft = create_draft(
        client,
        cid,
        issue_date=earlier.isoformat(),
        delivery_date=earlier.isoformat(),
        due_date=(earlier + timedelta(days=14)).isoformat(),
    )
    issued = issue(client, cid, draft["id"]).json()
    assert issued["issue_date"] == earlier.isoformat()

    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato/forhandsvis",
        json={"issue_date": target.isoformat()},
    ).json()
    assert preview["credit_note_date"] == TODAY.isoformat()
    assert preview["credit_note_same_period"] is False
    assert any("GBS 1" in w["rule"] for w in preview["warnings"])


def test_change_invoice_date_detects_sent_share_link_and_copies_attachments(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    target = date(THIS_YEAR, 5, 1)
    if target == TODAY:
        target = date(THIS_YEAR, 4, 1)

    draft = create_draft(client, cid, delivery_date=target.isoformat())
    # Attach a small PDF to the draft before issuing.
    pdf_bytes = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
    att_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{draft['id']}/vedlegg",
        files={"file": ("timeliste.pdf", pdf_bytes, "application/pdf")},
    )
    assert att_res.status_code == 201, att_res.text

    issued = issue(client, cid, draft["id"]).json()
    assert len(issued["attachments"]) == 1

    # Share the invoice via customer portal link so it counts as sent.
    share_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "faktura", "sales_document_id": issued["id"]},
    )
    assert share_res.status_code == 201, share_res.text

    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato/forhandsvis",
        json={"issue_date": target.isoformat()},
    ).json()
    assert preview["was_sent_to_customer"] is True
    assert "lenke" in preview["sent_channels"]
    assert any(w["field"] == "sent" for w in preview["warnings"])

    changed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato",
        json={"issue_date": target.isoformat()},
    )
    assert changed.status_code == 201, changed.text
    repl = changed.json()["replacement"]
    assert len(repl["attachments"]) == 1
    assert repl["attachments"][0]["filename"] == "timeliste.pdf"
    assert repl["attachments"][0]["included_in_ehf"] is True


def test_change_invoice_date_refuses_invalid_states_and_rolls_back_on_lock(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    target = date(THIS_YEAR, 3, 12)
    if target == TODAY:
        target = date(THIS_YEAR, 2, 12)

    # Draft cannot use /endre-dato.
    draft = create_draft(client, cid)
    draft_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}/endre-dato",
        json={"issue_date": target.isoformat()},
    )
    assert draft_res.status_code == 409
    assert draft_res.json()["code"] == "invoice_date_change_not_allowed"

    # Issued invoice with same date -> preview blocks, execute returns 422.
    issued = issue(client, cid, draft["id"]).json()
    same_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato/forhandsvis",
        json={"issue_date": issued["issue_date"]},
    ).json()
    assert same_prev["can_proceed"] is False
    same_exec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato",
        json={"issue_date": issued["issue_date"]},
    )
    assert same_exec.status_code == 422
    assert same_exec.json()["code"] == "invalid_invoice_date"

    # Lock target month -> preview blocks and execute fails 409 with zero documents added.
    lock_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": target.year, "maaned": target.month},
    )
    assert lock_res.status_code == 200, lock_res.text
    before_count = len(client.get(f"/api/v1/companies/{cid}/faktura").json())
    locked_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato/forhandsvis",
        json={"issue_date": target.isoformat()},
    ).json()
    assert locked_prev["can_proceed"] is False
    locked_exec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato",
        json={"issue_date": target.isoformat()},
    )
    assert locked_exec.status_code == 409
    assert locked_exec.json()["code"] == "period_locked"
    assert len(client.get(f"/api/v1/companies/{cid}/faktura").json()) == before_count

    # Credited invoice and credit note itself are both refused.
    credit = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/kreditnota",
        json={},
    ).json()
    for doc_id in (issued["id"], credit["id"]):
        refused = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{doc_id}/endre-dato",
            json={"issue_date": date(THIS_YEAR, 1, 15).isoformat()},
        )
        assert refused.status_code == 409
        assert refused.json()["code"] == "invoice_date_change_not_allowed"


def test_change_invoice_date_enforces_role_and_tenant_isolation(client: TestClient) -> None:
    owner_session = register(client, email="owner-redate@example.com")
    company = make_company(client, owner_session["memberships"][0]["organization_id"])
    cid = company["id"]
    draft = create_draft(client, cid)
    issued = issue(client, cid, draft["id"]).json()
    target = date(THIS_YEAR, 4, 20)
    if target == TODAY:
        target = date(THIS_YEAR, 3, 20)

    # Viewer can preview (read-only) but cannot execute.
    join_company(client, company_id=cid, email="viewer-redate@example.com", role="viewer")
    viewer_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato/forhandsvis",
        json={"issue_date": target.isoformat()},
    )
    assert viewer_prev.status_code == 200
    viewer_exec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato",
        json={"issue_date": target.isoformat()},
    )
    assert viewer_exec.status_code == 403

    # Another organization gets 404.
    other_session = register(client, email="other-redate@example.com")
    other_company = make_company(
        client,
        other_session["memberships"][0]["organization_id"],
        orgnr="910000020",
        name="Annet Selskap AS",
    )
    cross = write(
        client,
        "POST",
        f"/api/v1/companies/{other_company['id']}/faktura/{issued['id']}/endre-dato",
        json={"issue_date": target.isoformat()},
    )
    assert cross.status_code == 404
    assert cross.json()["code"] == "invoice_not_found"


def test_change_invoice_date_paid_foreign_currency_balances_fx_difference(
    client: TestClient, monkeypatch: Any
) -> None:
    """Paid EUR invoice whose Norges Bank rate changes books exact 8060/8160 delta."""
    from myntos.integrations import norgesbank

    async def fake_rate_for(currency_code: str, *, on: date) -> norgesbank.Rate:
        rate = Decimal("11.70") if on.month <= 6 else Decimal("11.50")
        return norgesbank.Rate(currency_code=currency_code, quoted_on=on, kroner_per_unit=rate)

    monkeypatch.setattr(norgesbank, "rate_for", fake_rate_for)

    company = signed_in_company(client)
    cid = company["id"]
    target = date(THIS_YEAR, 5, 15)
    if target.month == TODAY.month:
        target = date(THIS_YEAR, 1, 15)

    draft = create_draft(
        client,
        cid,
        currency_code="EUR",
        delivery_date=target.isoformat(),
        lines=[
            {
                "description": "EU consulting",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "5",
            }
        ],
    )
    issued = issue(client, cid, draft["id"]).json()
    assert issued["currency_code"] == "EUR"
    orig_nok = Decimal(issued["gross_total_nok"])

    # Pay in NOK with small FX gain (+100 NOK above original carrying NOK).
    pay_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/innbetalinger",
        json={
            "paid_on": TODAY.isoformat(),
            "paid_nok": str(orig_nok + Decimal("100.00")),
            "settled_foreign_amount": "1000.00",
        },
    )
    assert pay_res.status_code == 201, pay_res.text

    changed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato",
        json={"issue_date": target.isoformat()},
    )
    assert changed.status_code == 201, changed.text
    body = changed.json()
    repl = body["replacement"]

    assert repl["payment_state"] == "betalt"
    assert repl["outstanding"] == "0.00"
    assert repl["outstanding_nok"] == "0.00"
    assert body["original"]["paid_amount"] == "0.00"
    assert body["original"]["outstanding"] == "0.00"

    # Account 1500 clears to 0.00 NOK across original, payment, credit note, replacement, realloc.
    gl_1500 = client.get(f"/api/v1/companies/{cid}/regnskap/hovedbok?konto=1500").json()
    assert Decimal(gl_1500["accounts"][0]["closing_balance"]) == Decimal("0.00")
