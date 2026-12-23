"""End-to-end tests for updating due_date (forfallsdato) on unpaid/overdue issued invoices.

Covers ``PATCH /api/v1/companies/{company_id}/faktura/{document_id}/forfallsdato``:
- extending due date on an overdue invoice clears ``overdue`` without crediting or creating vouchers
- works on partially paid invoices as well as unpaid invoices
- refuses before ``issue_date`` and unchanged dates (422 ``invalid_invoice_date``)
- refuses drafts, credit notes, paid invoices, credited invoices, and written-off invoices (409)
- preserves frozen EHF XML and original voucher untouched
- enforces ``ledger:write`` permission and company isolation
"""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from tests.conftest import join_company, register, write
from tests.test_faktura_api import (
    create_draft,
    issue,
    make_company,
    signed_in_company,
)

TODAY = utc_now().date()


def test_change_due_date_on_overdue_and_partially_paid_invoice(client: TestClient) -> None:
    """Extending due_date clears overdue, preserves voucher/EHF, and works on partial payments."""
    issue_day = TODAY - timedelta(days=20)
    past_due = TODAY - timedelta(days=5)
    session = register(client)
    company_id = make_company(
        client,
        session["memberships"][0]["organization_id"],
        first_financial_year=issue_day.year,
    )["id"]
    draft = create_draft(
        client,
        company_id,
        issue_date=issue_day.isoformat(),
        delivery_date=issue_day.isoformat(),
        due_date=past_due.isoformat(),
    )
    issued = issue(client, company_id, draft["id"]).json()
    assert issued["overdue"] is True
    assert issued["payment_state"] == "ubetalt"
    original_voucher = issued["voucher_id"]
    ehf_before = client.get(f"/api/v1/companies/{company_id}/faktura/{issued['id']}/ehf").content

    # Extend due date into the future: clears overdue without changing voucher or EHF XML.
    new_due = TODAY + timedelta(days=14)
    resp = write(
        client,
        "patch",
        f"/api/v1/companies/{company_id}/faktura/{issued['id']}/forfallsdato",
        json={"due_date": new_due.isoformat()},
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()
    assert updated["due_date"] == new_due.isoformat()
    assert updated["overdue"] is False
    assert updated["voucher_id"] == original_voucher
    assert updated["document_number"] == issued["document_number"]
    ehf_after = client.get(f"/api/v1/companies/{company_id}/faktura/{issued['id']}/ehf").content
    assert ehf_after == ehf_before

    # Register a partial payment and adjust due date again -> still allowed on delvis_betalt.
    pay = write(
        client,
        "post",
        f"/api/v1/companies/{company_id}/faktura/{issued['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "100.00", "payment_account": "1920"},
    )
    assert pay.status_code == 201, pay.text
    later_due = TODAY + timedelta(days=30)
    resp2 = write(
        client,
        "patch",
        f"/api/v1/companies/{company_id}/faktura/{issued['id']}/forfallsdato",
        json={"due_date": later_due.isoformat()},
    )
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["due_date"] == later_due.isoformat()
    assert resp2.json()["payment_state"] == "delvis_betalt"


def test_change_due_date_refusals_and_permissions(client: TestClient) -> None:
    """Refuses drafts, paid/credited invoices, credit notes, invalid dates, and read-only users."""
    company_id = signed_in_company(client)["id"]
    draft = create_draft(client, company_id)

    # Draft: edit directly instead.
    r_draft = write(
        client,
        "patch",
        f"/api/v1/companies/{company_id}/faktura/{draft['id']}/forfallsdato",
        json={"due_date": (TODAY + timedelta(days=20)).isoformat()},
    )
    assert r_draft.status_code == 409
    assert r_draft.json()["code"] == "invoice_date_change_not_allowed"

    issued = issue(client, company_id, draft["id"]).json()

    # Unchanged due_date -> 422.
    r_same = write(
        client,
        "patch",
        f"/api/v1/companies/{company_id}/faktura/{issued['id']}/forfallsdato",
        json={"due_date": issued["due_date"]},
    )
    assert r_same.status_code == 422
    assert r_same.json()["code"] == "invalid_invoice_date"

    # Before issue_date -> 422.
    r_before = write(
        client,
        "patch",
        f"/api/v1/companies/{company_id}/faktura/{issued['id']}/forfallsdato",
        json={"due_date": (TODAY - timedelta(days=2)).isoformat()},
    )
    assert r_before.status_code == 422
    assert r_before.json()["code"] == "invalid_invoice_date"

    # Paid invoice -> 409.
    pay = write(
        client,
        "post",
        f"/api/v1/companies/{company_id}/faktura/{issued['id']}/innbetalinger",
        json={
            "paid_on": TODAY.isoformat(),
            "amount": issued["gross_total"],
            "payment_account": "1920",
        },
    )
    assert pay.status_code == 201
    r_paid = write(
        client,
        "patch",
        f"/api/v1/companies/{company_id}/faktura/{issued['id']}/forfallsdato",
        json={"due_date": (TODAY + timedelta(days=45)).isoformat()},
    )
    assert r_paid.status_code == 409
    assert r_paid.json()["code"] == "invoice_date_change_not_allowed"

    # Credited invoice + credit note -> both 409.
    draft2 = create_draft(client, company_id)
    issued2 = issue(client, company_id, draft2["id"]).json()
    credit = write(
        client,
        "post",
        f"/api/v1/companies/{company_id}/faktura/{issued2['id']}/kreditnota",
        json={},
    )
    assert credit.status_code == 201
    cn_id = credit.json()["id"]
    for doc_id in (issued2["id"], cn_id):
        r = write(
            client,
            "patch",
            f"/api/v1/companies/{company_id}/faktura/{doc_id}/forfallsdato",
            json={"due_date": (TODAY + timedelta(days=45)).isoformat()},
        )
        assert r.status_code == 409

    # Read-only member -> 403; another company -> 404.
    draft3 = create_draft(client, company_id)
    issued3 = issue(client, company_id, draft3["id"]).json()
    join_company(client, company_id=company_id, email="leser-due@example.com", role="viewer")
    r_reader = write(
        client,
        "patch",
        f"/api/v1/companies/{company_id}/faktura/{issued3['id']}/forfallsdato",
        json={"due_date": (TODAY + timedelta(days=30)).isoformat()},
    )
    assert r_reader.status_code == 403

    other_session = register(client, email="other-due@example.com")
    other_company = make_company(
        client,
        other_session["memberships"][0]["organization_id"],
        orgnr="910000020",
        name="Annet AS",
    )
    r_other = write(
        client,
        "patch",
        f"/api/v1/companies/{other_company['id']}/faktura/{issued3['id']}/forfallsdato",
        json={"due_date": (TODAY + timedelta(days=30)).isoformat()},
    )
    assert r_other.status_code == 404
