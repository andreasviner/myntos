"""Comprehensive tests for invoice reminders (purring, inkassovarsel),
statutory default interest (forsinkelsesrente), and bad-debt write-offs
(tap på fordring, konto 7830).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import re
import zipfile
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.deps import get_document_storage
from myntos.db.session import get_session
from myntos.domain.faktura import reminders, reminders_pdf
from myntos.domain.faktura.models import InvoiceReminder, InvoiceStatus, ReminderKind, SalesDocument
from myntos.domain.faktura.payments import today_in_norway
from myntos.domain.identity.closure import _stored_keys, close_company, purge_expired
from myntos.domain.identity.erasure import is_named_by_records
from myntos.domain.ledger.models import Company, Journal, Transaction
from tests.conftest import join_company, register, write
from tests.test_faktura_api import (
    create_draft,
    issue,
    make_company,
)
from tests.test_faktura_domain import make_document
from tests.test_faktura_pdf import XREF_ENTRY, content_streams

TODAY = today_in_norway()
_PURRING_FIRST_YEAR = (TODAY - timedelta(days=90)).year


def _purring_company(client: TestClient) -> dict[str, Any]:
    session = register(client)
    return make_company(
        client,
        session["memberships"][0]["organization_id"],
        first_financial_year=_PURRING_FIRST_YEAR,
    )


def _issued_overdue_invoice(
    client: TestClient,
    company_id: int,
    *,
    days_overdue: int = 20,
    buyer_is_business: bool = False,
    party_id: int | None = None,
    lines: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], date]:
    """Create and issue an invoice whose due date is ``days_overdue`` days before TODAY."""
    due = TODAY - timedelta(days=days_overdue)
    delivery = due - timedelta(days=14)
    overrides: dict[str, Any] = {
        "buyer_is_business": buyer_is_business,
        "delivery_date": delivery.isoformat(),
        "delivery_place": "Oslo",
        "due_date": due.isoformat(),
    }
    if party_id is not None:
        overrides["party_id"] = party_id
        overrides.pop("buyer_is_business", None)
    if lines is not None:
        overrides["lines"] = lines
    draft = create_draft(client, company_id, **overrides)
    resp = issue(client, company_id, draft["id"])
    assert resp.status_code == 201, resp.text
    return resp.json(), due


def _create_customer(client: TestClient, company_id: int, name: str = "Treg Kunde AS") -> int:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "party_type": "kunde",
            "name": name,
            "orgnr": "915933149",
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
        },
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


# --- Pure statutory rules, interest math, and PDF structure ----------------------------


def test_inkassosats_and_max_purregebyr_schedule() -> None:
    """Inkassoforskriften § 1-2 caps purregebyr at 1/20 of inkassosats, rounded half-up."""
    assert reminders.inkassosats_on(date(2025, 12, 31)) == Decimal("700.00")
    assert reminders.max_purregebyr_on(date(2025, 12, 31)) == Decimal("35.00")

    assert reminders.inkassosats_on(date(2026, 1, 1)) == Decimal("750.00")
    # 750 / 20 = 37.50 -> rounded half-up to nearest krone = 38.00 kr.
    assert reminders.max_purregebyr_on(date(2026, 1, 1)) == Decimal("38.00")
    assert reminders.max_purregebyr_on(date(2026, 11, 28)) == Decimal("38.00")


def test_statutory_default_interest_rates_and_fallback() -> None:
    assert reminders.statutory_interest_rate_on(date(2025, 3, 15)) == (Decimal("0.125000"), False)
    assert reminders.statutory_interest_rate_on(date(2025, 9, 1)) == (Decimal("0.122500"), False)
    assert reminders.statutory_interest_rate_on(date(2026, 4, 10)) == (Decimal("0.120000"), False)
    assert reminders.statutory_interest_rate_on(date(2026, 10, 1)) == (Decimal("0.122500"), False)
    assert reminders.statutory_interest_rate_on(date(2027, 3, 1)) == (Decimal("0.125000"), False)

    # Beyond the latest published half-year falls back to latest known rate and flags warning.
    rate, fallback = reminders.statutory_interest_rate_on(date(2028, 2, 1))
    assert rate == Decimal("0.125000")
    assert fallback is True


def test_daily_interest_single_period_and_cross_boundary() -> None:
    # 10 000 kr * 12.00 % * 30 / 365 = 98.630136... -> 98.63 kr.
    amount, days, rate, fallback = reminders.calculate_default_interest(
        Decimal("10000.00"),
        interest_from=date(2026, 3, 2),
        through=date(2026, 3, 31),
    )
    assert days == 30
    assert rate == Decimal("0.120000")
    assert fallback is False
    assert amount == Decimal("98.63")

    # Crosses 2026 H1 (12.00 %) -> 2026 H2 (12.25 %):
    # 10 days (Jun 21..30) at 12.00 % + 10 days (Jul 1..10) at 12.25 %.
    # Exact = (10000 * 0.12 * 10 + 10000 * 0.1225 * 10) / 365 = 24250 / 365 = 66.438356... -> 66.44
    crossed, c_days, c_rate, c_fb = reminders.calculate_default_interest(
        Decimal("10000.00"),
        interest_from=date(2026, 6, 21),
        through=date(2026, 7, 10),
    )
    assert c_days == 20
    assert c_rate == Decimal("0.122500")
    assert c_fb is False
    assert crossed == Decimal("66.44")

    # Zero principal or reversed date range returns zero.
    zero_amt, zero_days, _, _ = reminders.calculate_default_interest(
        Decimal("10000.00"),
        interest_from=date(2026, 4, 10),
        through=date(2026, 4, 9),
    )
    assert zero_amt == Decimal("0.00")
    assert zero_days == 0


def test_reminder_pdf_structure_winansi_and_statutory_inkassovarsel_text() -> None:
    doc: SalesDocument = make_document(
        buyer_name="Ørjan Åsen Ærlig AS",
        seller_bank_account="15062033158",
        payment_reference="2026040119",
    )
    doc.status = InvoiceStatus.UTSTEDT
    doc.document_number = "42"
    doc.issue_date = date(2026, 4, 1)
    doc.due_date = date(2026, 4, 15)

    raw = reminders_pdf.render_reminder(
        document=doc,
        kind=ReminderKind.INKASSOVARSEL,
        sequence_no=2,
        sent_date=date(2026, 5, 5),
        new_due_date=date(2026, 5, 19),
        invoice_total=Decimal("12500.00"),
        previously_paid=Decimal("2500.00"),
        prior_charges=Decimal("38.00"),
        principal_amount=Decimal("10000.00"),
        fee_amount=Decimal("38.00"),
        interest_amount=Decimal("65.75"),
        interest_rate=Decimal("0.120000"),
        interest_days=20,
        total_amount=Decimal("10141.75"),
    )

    assert raw.startswith(b"%PDF-1.4")
    assert raw.rstrip().endswith(b"%%EOF")

    # Verify xref byte offsets and stream lengths.
    startxref = int(raw.rsplit(b"startxref", maxsplit=1)[1].split(b"%%EOF")[0].strip())
    assert raw[startxref : startxref + 4] == b"xref"
    entries = XREF_ENTRY.findall(raw[startxref:])
    assert entries[0][2] == b"f"
    for number, (offset, _gen, kind) in enumerate(entries[1:], start=1):
        assert kind == b"n"
        assert raw[int(offset) :].startswith(b"%d 0 obj" % number)
    for declared, stream in re.findall(
        rb"<< /Length (\d+) >>\nstream\n(.*?)\nendstream", raw, re.DOTALL
    ):
        assert len(stream) == int(declared)

    streams = content_streams(raw)
    assert "INKASSOVARSEL".encode("cp1252") in streams
    assert "Ørjan Åsen Ærlig AS".encode("cp1252") in streams
    assert "Ørjan".encode() not in streams
    assert "sendt til inkasso".encode("cp1252") in streams
    assert "15062033158".encode("cp1252") in streams
    assert "2026040119".encode("cp1252") in streams

    # Betalingspåminnelse must NOT carry inkassovarsel warning wording.
    informal = reminders_pdf.render_reminder(
        document=doc,
        kind=ReminderKind.BETALINGSPAMINNELSE,
        sequence_no=1,
        sent_date=date(2026, 4, 20),
        new_due_date=date(2026, 4, 27),
        invoice_total=Decimal("12500.00"),
        previously_paid=Decimal("0.00"),
        prior_charges=Decimal("0.00"),
        principal_amount=Decimal("12500.00"),
        fee_amount=Decimal("0.00"),
        interest_amount=Decimal("0.00"),
        interest_rate=Decimal("0.000000"),
        interest_days=0,
        total_amount=Decimal("12500.00"),
    )
    assert "BETALINGSPÅMINNELSE".encode("cp1252") in content_streams(informal)
    assert "sendt til inkasso".encode("cp1252") not in content_streams(informal)


# --- API refusal & permission matrix ---------------------------------------------------


def test_refuses_draft_credit_note_not_overdue_paid_credited_and_viewer(
    client: TestClient,
) -> None:
    company = _purring_company(client)
    cid = company["id"]

    # 1. Draft refused (409).
    draft = create_draft(client, cid, buyer_is_business=False)
    r_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}/purringer",
        json={"kind": "betalingspaminnelse"},
    )
    assert r_draft.status_code == 409, r_draft.text
    assert r_draft.json()["code"] == "reminder_not_allowed"

    # 2. Issued invoice NOT yet overdue refused (409).
    future_draft = create_draft(
        client,
        cid,
        buyer_is_business=False,
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
    )
    not_due = issue(client, cid, future_draft["id"]).json()
    r_not_due = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{not_due['id']}/purringer",
        json={"kind": "betalingspaminnelse"},
    )
    assert r_not_due.status_code == 409, r_not_due.text

    # 3. Paid invoice refused (409).
    overdue_paid, _ = _issued_overdue_invoice(client, cid, days_overdue=20)
    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{overdue_paid['id']}/innbetalinger",
        json={
            "paid_on": TODAY.isoformat(),
            "amount": overdue_paid["gross_total"],
            "payment_method": "bank",
        },
    )
    assert pay.status_code == 201, pay.text
    r_paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{overdue_paid['id']}/purringer",
        json={"kind": "betalingspaminnelse"},
    )
    assert r_paid.status_code == 409, r_paid.text

    # 4. Credited invoice and its credit note both refused (409).
    overdue_cred, _ = _issued_overdue_invoice(client, cid, days_overdue=20)
    cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{overdue_cred['id']}/kreditnota",
        json={"note": "Feil"},
    )
    assert cn.status_code == 201, cn.text
    cn_id = cn.json()["id"]
    for doc_id in (overdue_cred["id"], cn_id):
        resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{doc_id}/purringer",
            json={"kind": "betalingspaminnelse"},
        )
        assert resp.status_code == 409, resp.text
        wo = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{doc_id}/tapsfor",
            json={},
        )
        assert wo.status_code == 409, wo.text

    # 5. Viewer may read/preview reminders but cannot issue a reminder or write off (403).
    open_overdue, _ = _issued_overdue_invoice(client, cid, days_overdue=20)
    join_company(client, cid, email="viewer@example.no", role="viewer")

    assert (
        client.get(f"/api/v1/companies/{cid}/faktura/{open_overdue['id']}/purringer").status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{open_overdue['id']}/purringer/forhandsvis",
            json={"kind": "betalingspaminnelse"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{open_overdue['id']}/purringer",
            json={"kind": "betalingspaminnelse"},
        ).status_code
        == 403
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{open_overdue['id']}/tapsfor",
            json={},
        ).status_code
        == 403
    )


# --- Betalingspåminnelse, Purring, Inkassovarsel, and Payment Settlement ---------------


def test_betalingspaminnelse_zero_fee_archives_pdf_without_voucher(client: TestClient) -> None:
    company = _purring_company(client)
    cid = company["id"]
    invoice, _ = _issued_overdue_invoice(client, cid, days_overdue=5)

    # Fee on betalingspåminnelse is refused (422).
    bad = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/purringer",
        json={"kind": "betalingspaminnelse", "fee_amount": "35.00"},
    )
    assert bad.status_code == 422, bad.text

    # Valid betalingspåminnelse archives PDF without posting a ledger voucher.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/purringer",
        json={"kind": "betalingspaminnelse", "sent_date": TODAY.isoformat()},
    )
    assert created.status_code == 201, created.text
    rem = created.json()
    assert rem["kind"] == "betalingspaminnelse"
    assert rem["sequence_no"] == 1
    assert Decimal(rem["fee_amount"]) == Decimal("0.00")
    assert Decimal(rem["interest_amount"]) == Decimal("0.00")
    assert rem["voucher_id"] is None
    assert rem["voucher_no"] is None

    # Download archived PDF and verify exact sha256 match.
    pdf_resp = client.get(
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/purringer/{rem['id']}/pdf"
    )
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.content.startswith(b"%PDF-1.4")
    assert hashlib.sha256(pdf_resp.content).hexdigest() == rem["pdf_sha256"]


def test_purring_enforces_14_day_rule_fee_cap_posts_voucher_and_settles_with_payment(
    client: TestClient,
) -> None:
    company = _purring_company(client)
    cid = company["id"]
    party_id = _create_customer(client, cid)

    # 10 days overdue: purring fee and inkassovarsel both refused.
    early, _ = _issued_overdue_invoice(client, cid, days_overdue=10, party_id=party_id)
    overview = client.get(f"/api/v1/companies/{cid}/faktura/{early['id']}/purringer").json()
    assert overview["eligibility"]["can_remind"] is True
    assert overview["eligibility"]["fee_allowed"] is False
    assert overview["eligibility"]["inkassovarsel_allowed"] is False

    too_early_fee = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{early['id']}/purringer",
        json={"kind": "purring", "fee_amount": "35.00"},
    )
    assert too_early_fee.status_code == 409, too_early_fee.text

    too_early_inkasso = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{early['id']}/purringer",
        json={"kind": "inkassovarsel", "fee_amount": "0.00"},
    )
    assert too_early_inkasso.status_code == 409, too_early_inkasso.text

    # 20 days overdue: fee allowed up to statutory cap, deadline >= 14 days required.
    overdue, _ = _issued_overdue_invoice(client, cid, days_overdue=20, party_id=party_id)
    max_fee = reminders.max_purregebyr_on(TODAY)

    # Exceeding statutory fee cap -> 422.
    over_cap = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{overdue['id']}/purringer",
        json={"kind": "purring", "fee_amount": str(max_fee + Decimal("1.00"))},
    )
    assert over_cap.status_code == 422, over_cap.text

    # Too short new_due_date (< 14 days) -> 422.
    short_deadline = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{overdue['id']}/purringer",
        json={
            "kind": "purring",
            "sent_date": TODAY.isoformat(),
            "new_due_date": (TODAY + timedelta(days=10)).isoformat(),
            "fee_amount": str(max_fee),
        },
    )
    assert short_deadline.status_code == 422, short_deadline.text

    # Issue valid purring with max fee + statutory interest.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{overdue['id']}/purringer",
        json={
            "kind": "purring",
            "sent_date": TODAY.isoformat(),
            "fee_amount": str(max_fee),
            "include_interest": True,
        },
    )
    assert created.status_code == 201, created.text
    rem = created.json()
    assert rem["voucher_id"] is not None
    assert rem["voucher_no"] is not None
    fee = Decimal(rem["fee_amount"])
    interest = Decimal(rem["interest_amount"])
    assert fee == max_fee
    assert interest > Decimal("0.00")

    # Verify balanced VAT-exempt ledger voucher: D 1500, K 3900, K 8050.
    bilag_page = client.get(
        f"/api/v1/companies/{cid}/bilag",
        params={"aar": TODAY.year, "journal": "SALG"},
    ).json()
    voucher = next(v for v in bilag_page["vouchers"] if v["id"] == rem["voucher_id"])
    by_acc = {ln["account_number"]: ln for ln in voucher["lines"]}
    assert Decimal(by_acc["1500"]["debit"]) == fee + interest
    assert Decimal(by_acc["3900"]["credit"]) == fee
    assert Decimal(by_acc["8050"]["credit"]) == interest
    assert all(ln["tax_code"] is None for ln in voucher["lines"])
    assert len(voucher["documents"]) == 1

    # Invoice outstanding now includes original total + fee + interest.
    refreshed = client.get(f"/api/v1/companies/{cid}/faktura/{overdue['id']}").json()
    expected_total = Decimal(overdue["gross_total"]) + fee + interest
    assert Decimal(refreshed["outstanding"]) == expected_total
    assert Decimal(rem["total_amount"]) == expected_total

    # Customer paying the full updated total settles the invoice cleanly.
    paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{overdue['id']}/innbetalinger",
        json={
            "paid_on": TODAY.isoformat(),
            "amount": str(expected_total),
            "payment_method": "bank",
        },
    )
    assert paid.status_code == 201, paid.text
    assert paid.json()["payment_state"] == "betalt"
    assert Decimal(paid.json()["outstanding"]) == Decimal("0.00")


def test_inkassovarsel_two_fee_cap_non_compounding_and_reversal(client: TestClient) -> None:
    company = _purring_company(client)
    cid = company["id"]
    party_id = _create_customer(client, cid)

    # Due 55 days ago so we can send multiple reminders spaced >= 14 days apart up to TODAY.
    invoice, due = _issued_overdue_invoice(client, cid, days_overdue=55, party_id=party_id)
    principal = Decimal(invoice["gross_total"])
    sent_1 = due + timedelta(days=15)
    sent_2_too_soon = sent_1 + timedelta(days=10)
    sent_2 = sent_1 + timedelta(days=15)
    sent_3 = sent_2 + timedelta(days=15)

    fee_1 = reminders.max_purregebyr_on(sent_1)
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/purringer",
        json={
            "kind": "purring",
            "sent_date": sent_1.isoformat(),
            "fee_amount": str(fee_1),
            "include_interest": True,
        },
    )
    assert r1.status_code == 201, r1.text
    rem1 = r1.json()
    expected_int_1, _, _, _ = reminders.calculate_default_interest(
        principal, interest_from=due + timedelta(days=1), through=sent_1
    )
    assert Decimal(rem1["interest_amount"]) == expected_int_1

    # Inkassovarsel with fee only 10 days after prior fee-bearing purring -> refused (409).
    fee_2 = reminders.max_purregebyr_on(sent_2)
    r2_early = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/purringer",
        json={
            "kind": "inkassovarsel",
            "sent_date": sent_2_too_soon.isoformat(),
            "fee_amount": str(fee_2),
        },
    )
    assert r2_early.status_code == 409, r2_early.text

    # Preview and issue inkassovarsel 15 days after rem1: mandatory statutory text,
    # non-compounding incremental interest on original principal ONLY for days 16..30.
    prev2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/purringer/forhandsvis",
        json={
            "kind": "inkassovarsel",
            "sent_date": sent_2.isoformat(),
            "fee_amount": str(fee_2),
            "include_interest": True,
        },
    )
    assert prev2.status_code == 200, prev2.text
    p2 = prev2.json()
    assert p2["allowed"] is True
    assert p2["statutory_notice"] == reminders_pdf.INKASSOVARSEL_STATUTORY_TEXT
    assert Decimal(p2["principal_amount"]) == principal
    expected_int_2, _, _, _ = reminders.calculate_default_interest(
        principal, interest_from=sent_1 + timedelta(days=1), through=sent_2
    )
    assert Decimal(p2["interest_amount"]) == expected_int_2

    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/purringer",
        json={
            "kind": "inkassovarsel",
            "sent_date": sent_2.isoformat(),
            "fee_amount": str(fee_2),
            "include_interest": True,
        },
    )
    assert r2.status_code == 201, r2.text
    rem2 = r2.json()
    assert rem2["sequence_no"] == 2
    pdf2 = client.get(
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/purringer/{rem2['id']}/pdf"
    ).content
    assert "sendt til inkasso".encode("cp1252") in content_streams(pdf2)

    # Third fee-bearing notice is refused under inkassoforskriften § 1-3 (max 2).
    r3_fee = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/purringer",
        json={
            "kind": "purring",
            "sent_date": sent_3.isoformat(),
            "fee_amount": str(fee_2),
        },
    )
    assert r3_fee.status_code == 409, r3_fee.text

    # Third notice with fee=0 is allowed.
    r3_zero = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/purringer",
        json={
            "kind": "purring",
            "sent_date": sent_3.isoformat(),
            "fee_amount": "0.00",
        },
    )
    assert r3_zero.status_code == 201, r3_zero.text

    # Reversing rem2's voucher reduces outstanding and flags voucher_reversed=True.
    before_rev = Decimal(
        client.get(f"/api/v1/companies/{cid}/faktura/{invoice['id']}").json()["outstanding"]
    )
    rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{rem2['voucher_id']}/reversal")
    assert rev.status_code == 201, rev.text
    after_rev = Decimal(
        client.get(f"/api/v1/companies/{cid}/faktura/{invoice['id']}").json()["outstanding"]
    )
    assert before_rev - after_rev == fee_2 + expected_int_2

    listed = client.get(f"/api/v1/companies/{cid}/faktura/{invoice['id']}/purringer").json()
    rem2_listed = next(r for r in listed["reminders"] if r["id"] == rem2["id"])
    assert rem2_listed["voucher_reversed"] is True


# --- Bad-debt write-off (tap på fordring, 7830) & MVA tapPåKrav ------------------------


def test_write_off_single_rate_posts_7830_2710_reports_tap_pa_krav_and_reverses(
    client: TestClient,
) -> None:
    company = _purring_company(client)
    cid = company["id"]
    party_id = _create_customer(client, cid)

    invoice, _ = _issued_overdue_invoice(
        client,
        cid,
        days_overdue=30,
        party_id=party_id,
        lines=[
            {
                "description": "Konsulenttimer",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
            }
        ],
    )
    assert Decimal(invoice["gross_total"]) == Decimal("1250.00")

    wo = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/tapsfor",
        json={
            "written_off_on": TODAY.isoformat(),
            "reclaim_vat": True,
            "reason": "Kunden er slått konkurs, fordringen er endelig tapt.",
        },
    )
    assert wo.status_code == 201, wo.text
    result = wo.json()
    assert result["payment_state"] == "tapsfort"
    assert Decimal(result["gross_written_off"]) == Decimal("1250.00")
    assert Decimal(result["net_loss"]) == Decimal("1000.00")
    assert Decimal(result["vat_reclaimed"]) == Decimal("250.00")
    assert len(result["vat_lines"]) == 1
    assert result["vat_lines"][0]["input_tax_code"] == "1"

    # Invoice now shows tapsfort, zero outstanding, not overdue.
    inv_after = client.get(f"/api/v1/companies/{cid}/faktura/{invoice['id']}").json()
    assert inv_after["payment_state"] == "tapsfort"
    assert Decimal(inv_after["outstanding"]) == Decimal("0.00")
    assert inv_after["overdue"] is False

    # Double write-off or payment on a written-off invoice is refused (409).
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/tapsfor",
        json={},
    )
    assert again.status_code == 409, again.text
    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "100.00", "payment_method": "bank"},
    )
    assert pay.status_code == 409, pay.text

    # MVA-melding for TODAY's termin automatically contains the tapPåKrav deduction
    # on code 1 (-250 kr) with zero double-counting.
    termin_index = (TODAY.month - 1) // 2 + 1
    melding = client.get(
        f"/api/v1/companies/{cid}/mva/termin",
        params={"aar": TODAY.year, "termin": termin_index},
    )
    assert melding.status_code == 200, melding.text
    m_data = melding.json()
    tap_lines = [
        ln for ln in m_data["lines"] if ln["spesifikasjon"] == "tapPåKrav" and ln["mva_kode"] == "1"
    ]
    assert len(tap_lines) == 1
    assert Decimal(tap_lines[0]["merverdiavgift"]) == Decimal("-250")
    assert Decimal(m_data["input_vat"]) == Decimal("250")
    assert Decimal(m_data["reconciliation"]["difference"]) == Decimal("0.00")

    # Kundespesifikasjon open items for this customer drop to 0.
    kunde_spec = client.get(
        f"/api/v1/companies/{cid}/regnskap/reskontro",
        params={"type": "kunde", "inkluder_null": "true"},
    )
    assert kunde_spec.status_code == 200, kunde_spec.text
    for row in kunde_spec.json()["parties"]:
        if row["party_id"] == party_id:
            assert Decimal(row["closing_balance"]) == Decimal("0.00")
            assert row["open_items"] == []

    # Reversing the write-off voucher reopens the invoice and cancels tapPåKrav.
    rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{result['voucher_id']}/reversal")
    assert rev.status_code == 201, rev.text
    reopened = client.get(f"/api/v1/companies/{cid}/faktura/{invoice['id']}").json()
    assert reopened["payment_state"] == "ubetalt"
    assert Decimal(reopened["outstanding"]) == Decimal("1250.00")

    melding_after = client.get(
        f"/api/v1/companies/{cid}/mva/termin",
        params={"aar": TODAY.year, "termin": termin_index},
    ).json()
    assert [ln for ln in melding_after["lines"] if ln["spesifikasjon"] == "tapPåKrav"] == []
    assert Decimal(melding_after["input_vat"]) == Decimal("0")
    assert Decimal(melding_after["reconciliation"]["difference"]) == Decimal("0.00")


def test_write_off_multi_rate_partial_payment_and_reminder_fee(client: TestClient) -> None:
    """Proportional VAT split across 25 %, 15 %, and 0 % lines, while VAT-exempt
    reminder charges go entirely to 7830 with zero VAT reclaim."""
    company = _purring_company(client)
    cid = company["id"]
    party_id = _create_customer(client, cid)

    # Gross = 1250 (25 %) + 230 (15 %) + 100 (0 %) = 1580.00 kr.
    invoice, _ = _issued_overdue_invoice(
        client,
        cid,
        days_overdue=20,
        party_id=party_id,
        lines=[
            {
                "description": "Tjeneste 25%",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
            },
            {"description": "Mat 15%", "quantity": "1", "unit_price": "200.00", "tax_code": "31"},
            {
                "description": "Eksport 0%",
                "quantity": "1",
                "unit_price": "100.00",
                "tax_code": "52",
            },
        ],
    )
    assert Decimal(invoice["gross_total"]) == Decimal("1580.00")

    # Customer pays half the invoice (790.00 kr), leaving 790.00 principal.
    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "790.00", "payment_method": "bank"},
    )
    assert pay.status_code == 201, pay.text

    # Add a formal purring with statutory fee (0 % VAT).
    fee = reminders.max_purregebyr_on(TODAY)
    rem = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/purringer",
        json={"kind": "purring", "sent_date": TODAY.isoformat(), "fee_amount": str(fee)},
    )
    assert rem.status_code == 201, rem.text

    # Remaining outstanding = 790.00 principal + fee.
    wo = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/tapsfor",
        json={"written_off_on": TODAY.isoformat(), "reclaim_vat": True},
    )
    assert wo.status_code == 201, wo.text
    data = wo.json()
    expected_gross = Decimal("790.00") + fee
    assert Decimal(data["gross_written_off"]) == expected_gross
    # Half of original VAT: 125.00 (code 1) + 15.00 (code 11) = 140.00 kr; fee carries 0 VAT.
    assert Decimal(data["vat_reclaimed"]) == Decimal("140.00")
    assert Decimal(data["net_loss"]) == expected_gross - Decimal("140.00")
    by_code = {ln["input_tax_code"]: Decimal(ln["vat_amount"]) for ln in data["vat_lines"]}
    assert by_code == {"1": Decimal("125.00"), "11": Decimal("15.00")}


def test_write_off_without_vat_reclaim_or_unregistered_company(client: TestClient) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]

    # Non-VAT-registered company: full amount lands on 7830, zero on 2710.
    unreg = make_company(
        client,
        org_id,
        orgnr="910000012",
        vat_registered=False,
        first_financial_year=_PURRING_FIRST_YEAR,
    )
    inv_unreg, _ = _issued_overdue_invoice(
        client,
        unreg["id"],
        days_overdue=20,
        lines=[
            {"description": "Tjeneste", "quantity": "1", "unit_price": "500.00", "tax_code": "0"}
        ],
    )
    wo_unreg = write(
        client,
        "POST",
        f"/api/v1/companies/{unreg['id']}/faktura/{inv_unreg['id']}/tapsfor",
        json={"reclaim_vat": True},
    )
    assert wo_unreg.status_code == 201, wo_unreg.text
    assert Decimal(wo_unreg.json()["vat_reclaimed"]) == Decimal("0.00")
    assert Decimal(wo_unreg.json()["net_loss"]) == Decimal("500.00")

    # VAT-registered company opting out (reclaim_vat=False): full gross to 7830, zero 2710.
    reg = make_company(
        client,
        org_id,
        orgnr="910000004",
        vat_registered=True,
        first_financial_year=_PURRING_FIRST_YEAR,
    )
    inv_reg, _ = _issued_overdue_invoice(client, reg["id"], days_overdue=20)
    wo_opt_out = write(
        client,
        "POST",
        f"/api/v1/companies/{reg['id']}/faktura/{inv_reg['id']}/tapsfor",
        json={"reclaim_vat": False},
    )
    assert wo_opt_out.status_code == 201, wo_opt_out.text
    assert Decimal(wo_opt_out.json()["vat_reclaimed"]) == Decimal("0.00")
    assert Decimal(wo_opt_out.json()["net_loss"]) == Decimal(inv_reg["gross_total"])


# --- Repatriation ZIP, Company Closure Purge, and GDPR Erasure -------------------------


def test_repatriation_closure_purge_and_erasure_include_reminders(client: TestClient) -> None:
    session = register(client)
    user_id = int(session["user"]["id"])
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(
        client, org_id, vat_registered=True, first_financial_year=_PURRING_FIRST_YEAR
    )
    cid = company["id"]

    invoice, _ = _issued_overdue_invoice(client, cid, days_overdue=20)
    fee = reminders.max_purregebyr_on(TODAY)

    # 1. Fee-free reminder (no ledger voucher) + 2. Fee-bearing reminder (with voucher).
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/purringer",
        json={"kind": "betalingspaminnelse", "sent_date": (TODAY - timedelta(days=5)).isoformat()},
    )
    assert r1.status_code == 201, r1.text
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice['id']}/purringer",
        json={"kind": "purring", "sent_date": TODAY.isoformat(), "fee_amount": str(fee)},
    )
    assert r2.status_code == 201, r2.text

    # Complete repatriation ZIP includes archived reminder PDFs under fakturaer/purringer/.
    export_resp = client.get(f"/api/v1/companies/{cid}/eksport/komplett")
    assert export_resp.status_code == 200, export_resp.text
    with zipfile.ZipFile(io.BytesIO(export_resp.content)) as zf:
        names = zf.namelist()
        reminder_entries = [n for n in names if n.startswith("fakturaer/purringer/")]
        assert len(reminder_entries) == 2
        for entry_name in reminder_entries:
            assert zf.read(entry_name).startswith(b"%PDF-1.4")

    # GDPR erasure check: user who issued reminders is named by retained records.
    override_db = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]

    async def _check_erasure_and_purge() -> None:
        sessions = override_db()
        db = await sessions.__anext__()
        try:
            assert await is_named_by_records(db, user_id) is True

            # Verify storage keys exist and are included in closure's _stored_keys.
            keys = list(
                await db.scalars(
                    select(InvoiceReminder.pdf_storage_key).where(InvoiceReminder.company_id == cid)
                )
            )
            assert len(keys) == 2
            all_stored = await _stored_keys(db, cid)
            for key in keys:
                assert key in all_stored
                assert (await storage.load(key)).startswith(b"%PDF-1.4")

            # Close and then purge after retention expires: no FK RESTRICT errors,
            # all reminder rows and stored PDFs removed cleanly.
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            plan = await close_company(db, comp, user_id=user_id, today=TODAY)
            assert plan.retain_until is not None
            await db.commit()

            purged = await purge_expired(db, storage, today=plan.retain_until + timedelta(days=1))
            assert cid in purged

            remaining_reminders = list(
                await db.scalars(
                    select(InvoiceReminder.id).where(InvoiceReminder.company_id == cid)
                )
            )
            assert remaining_reminders == []
            remaining_tx = list(
                await db.scalars(
                    select(Transaction.id)
                    .join(Journal, Journal.id == Transaction.journal_id)
                    .where(Journal.company_id == cid)
                )
            )
            assert remaining_tx == []
        finally:
            with contextlib.suppress(StopAsyncIteration):
                await sessions.__anext__()

    assert client.portal is not None
    client.portal.call(_check_erasure_and_purge)
