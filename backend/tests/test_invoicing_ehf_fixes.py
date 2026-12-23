"""Regression tests for invoicing, credit notes, supplier invoices, mass billing, and EHF fixes.

Covers:
1. (#8) Duplicate supplier invoice guard on (company_id, party_id, invoice_number)
   with allow_duplicate opt-in and reversed-invoice exemption.
2. (#15) Refusing credit notes on invoices with an active bad-debt write-off.
3. (#16) Refusing credit-note refunds exceeding net cash paid by the customer.
4. (#17) Credit-note accounting sign for negative-total EHF invoices and received
   EHF credit notes (both paid cash-flow and unpaid 2400 supplier credit notes).
5. (#18) Prepaid EHF invoices booked from TaxInclusiveAmount (full cost + VAT),
   surfacing PrepaidAmount and PayableAmount cleanly.
6. (#41) Scheduled auto-purring background sweep for enabled plans (Neon-safe
   >= 5-minute aligned cadence and idempotency).
7. (#42) Mass invoicing preserves buyer_is_business=True for businesses without
   an orgnr so the 2027 mandatory B2B e-invoice check is never skipped.
8. (#49) Copying a previous invoice preserves custom income_account_number on
   every line through issue and ledger posting.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from email.message import EmailMessage
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core import doc_mail
from myntos.domain.faktura import compliance
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.payments import today_in_norway
from myntos.domain.peppol import incoming_pdf, ubl_reader
from myntos.domain.peppol.models import IncomingDocumentType, IncomingStatus, PeppolIncomingDocument
from tests.conftest import (
    _SAMPLE_INCOMING_EHF,
    insert_incoming_ehf,
    register,
    verify_latest_email,
    write,
)
from tests.test_faktura_api import create_draft, issue, make_company, signed_in_company

TODAY = today_in_norway()
THIS_YEAR = TODAY.year
ORG_A = "910000004"
ORG_B = "910000012"
SUPPLIER_ORG_1 = "915933149"
SUPPLIER_ORG_2 = "982463718"


def _trial_balance(client: TestClient, company_id: int, year: int) -> dict[str, Decimal]:
    res = client.get(
        f"/api/v1/companies/{company_id}/regnskap/saldobalanse",
        params={"aar": year},
    )
    assert res.status_code == 200, res.text
    rows = res.json()["rows"]
    return {row["account_number"]: Decimal(row["closing_balance"]) for row in rows}


def _voucher_lines(client: TestClient, company_id: int, voucher_id: int) -> list[dict[str, Any]]:
    res = client.get(f"/api/v1/companies/{company_id}/bilag", params={"aar": THIS_YEAR})
    assert res.status_code == 200, res.text
    for row in res.json()["vouchers"]:
        if row["id"] == voucher_id:
            return list(row["lines"])
    raise AssertionError(f"voucher {voucher_id} not found")


def _create_party(
    client: TestClient,
    company_id: int,
    *,
    party_type: str,
    name: str,
    orgnr: str | None = None,
) -> dict[str, Any]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": party_type, "name": name, "orgnr": orgnr},
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


# --- #8: Duplicate supplier invoice guard -----------------------------------------------


def test_duplicate_supplier_invoice_refused_unless_reversed_or_confirmed(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    sup1 = _create_party(
        client, cid, party_type="leverandor", name="Kontorland AS", orgnr=SUPPLIER_ORG_1
    )
    sup2 = _create_party(
        client, cid, party_type="leverandor", name="Papirhuset AS", orgnr=SUPPLIER_ORG_2
    )
    inv_date = date(THIS_YEAR, 3, 2) if date(THIS_YEAR, 3, 2) <= TODAY else TODAY
    due_date = inv_date + timedelta(days=14)

    payload = {
        "party_id": sup1["id"],
        "invoice_number": "FAK-ØÅ-1001",
        "invoice_date": inv_date.isoformat(),
        "due_date": due_date.isoformat(),
        "lines": [
            {"type_code": "kontorrekvisita", "gross_amount": "12500.00", "tax_code": "1"},
        ],
    }
    first = write(client, "POST", f"/api/v1/companies/{cid}/leverandorfakturaer", json=payload)
    assert first.status_code == 201, first.text
    first_id = first.json()["id"]

    # Same supplier + case-insensitive/whitespace-padded invoice number -> 409 conflict.
    dup_payload = {**payload, "invoice_number": "  fak-øå-1001  "}
    dup = write(client, "POST", f"/api/v1/companies/{cid}/leverandorfakturaer", json=dup_payload)
    assert dup.status_code == 409, dup.text
    assert dup.json()["code"] == "duplicate_supplier_invoice"

    # Trial balance still shows only one invoice (2400 = -12 500, 6800 = 10 000, 2710 = 2 500).
    tb = _trial_balance(client, cid, THIS_YEAR)
    assert tb["2400"] == Decimal("-12500.00")
    assert tb["6800"] == Decimal("10000.00")
    assert tb["2710"] == Decimal("2500.00")

    # Different supplier with same invoice number is allowed.
    other_sup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={**payload, "party_id": sup2["id"]},
    )
    assert other_sup.status_code == 201, other_sup.text

    # Explicit allow_duplicate=True permits intentional override.
    override = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={**payload, "allow_duplicate": True},
    )
    assert override.status_code == 201, override.text

    # Reversing both active invoices for sup1 allows re-registering without allow_duplicate.
    for inv_id in (first_id, override.json()["id"]):
        rev = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_id}/reversering",
        )
        assert rev.status_code == 201, rev.text

    reregistered = write(
        client, "POST", f"/api/v1/companies/{cid}/leverandorfakturaer", json=payload
    )
    assert reregistered.status_code == 201, reregistered.text


# --- #15: Credit note after bad-debt write-off ------------------------------------------


def test_credit_note_refused_after_bad_debt_write_off_until_reversed(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(client, cid)
    inv = issue(client, cid, draft["id"]).json()

    # Write off the open invoice onto 7830 + 2710 (reclaim VAT).
    write_off = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/tapsfor",
        json={
            "written_off_on": TODAY.isoformat(),
            "reclaim_vat": True,
            "reason": "Konkursbo sluttet uten dividende",
        },
    )
    assert write_off.status_code == 201, write_off.text
    write_off_voucher_id = write_off.json()["voucher_id"]

    mid = _trial_balance(client, cid, THIS_YEAR)
    assert mid["1500"] == Decimal("0.00")
    assert mid["7830"] == Decimal("15000.00")
    assert mid["2710"] == Decimal("3750.00")

    # Issuing a credit note must be refused so AR and VAT are never reversed twice.
    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={"note": "Feil fakturert"},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "not_creditable"
    assert "tapsført" in blocked.json()["detail"].lower()

    after_blocked = _trial_balance(client, cid, THIS_YEAR)
    assert after_blocked["1500"] == Decimal("0.00")
    assert after_blocked["2700"] == mid["2700"]
    assert after_blocked["2710"] == Decimal("3750.00")

    # Reversing the write-off voucher reopens the invoice so a credit note can now be issued.
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{write_off_voucher_id}/reversal",
    )
    assert rev.status_code == 201, rev.text

    allowed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={"note": "Feil fakturert etter reversert tapsføring"},
    )
    assert allowed.status_code == 201, allowed.text

    final = _trial_balance(client, cid, THIS_YEAR)
    assert final["1500"] == Decimal("0.00")
    assert final["2700"] == Decimal("0.00")
    assert final["2710"] == Decimal("0.00")
    assert final["3000"] == Decimal("0.00")
    assert final["7830"] == Decimal("0.00")


# --- #16: Credit-note refund capped at actual customer payments -------------------------


def test_refund_refused_on_unpaid_invoice_and_capped_at_net_paid_amount(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    # 1. Never-paid invoice -> full credit note -> refund must be refused (409 not_refundable).
    draft1 = create_draft(client, cid)
    inv1 = issue(client, cid, draft1["id"]).json()
    cn1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv1['id']}/kreditnota",
        json={"note": "Feil fakturert"},
    ).json()
    assert Decimal(cn1["remaining_refundable"]) == Decimal("0.00")

    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn1['id']}/refusjon",
        json={"refunded_on": TODAY.isoformat(), "amount": "18750.00"},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "not_refundable"

    tb1 = _trial_balance(client, cid, THIS_YEAR)
    assert tb1.get("1920", Decimal("0.00")) == Decimal("0.00")
    assert tb1.get("1500", Decimal("0.00")) == Decimal("0.00")

    # 2. Partially paid (5 000 of 18 750) -> full credit note -> max refund is 5 000.
    draft2 = create_draft(client, cid)
    inv2 = issue(client, cid, draft2["id"]).json()
    pay2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv2['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "5000.00"},
    )
    assert pay2.status_code == 201, pay2.text
    cn2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv2['id']}/kreditnota",
        json={"note": "Avbestilt"},
    ).json()
    assert Decimal(cn2["remaining_refundable"]) == Decimal("5000.00")

    too_much = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn2['id']}/refusjon",
        json={"refunded_on": TODAY.isoformat(), "amount": "5000.01"},
    )
    assert too_much.status_code == 422, too_much.text
    assert too_much.json()["code"] == "refund_exceeds_credit_note"

    ok_refund = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn2['id']}/refusjon",
        json={"refunded_on": TODAY.isoformat(), "amount": "5000.00"},
    )
    assert ok_refund.status_code == 201, ok_refund.text
    assert Decimal(ok_refund.json()["remaining_refundable"]) == Decimal("0.00")

    # 3. Partial payment (4 000 of 10 000) + partial credit note (2 000): customer still owes 4 000.
    draft3 = create_draft(
        client,
        cid,
        lines=[
            {"description": "Leveranse", "quantity": "1", "unit_price": "8000.00", "tax_code": "3"}
        ],
    )
    inv3 = issue(client, cid, draft3["id"]).json()
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{inv3['id']}/innbetalinger",
            json={"paid_on": TODAY.isoformat(), "amount": "4000.00"},
        ).status_code
        == 201
    )
    cn3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv3['id']}/kreditnota",
        json={
            "note": "Delvis avslag",
            "lines": [
                {"description": "Avslag", "quantity": "1", "unit_price": "1600.00", "tax_code": "3"}
            ],
        },
    ).json()
    assert Decimal(cn3["remaining_refundable"]) == Decimal("0.00")
    ref3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn3['id']}/refusjon",
        json={"refunded_on": TODAY.isoformat(), "amount": "1000.00"},
    )
    assert ref3.status_code == 409, ref3.text
    assert ref3.json()["code"] == "not_refundable"


# --- #17: Negative-total EHF & received CreditNote booking sign -------------------------


def test_negative_total_ehf_and_received_credit_note_book_with_credit_sign(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    inv_dt = date(THIS_YEAR, 3, 14) if date(THIS_YEAR, 3, 14) <= TODAY else TODAY
    inv_date = inv_dt.isoformat()
    due_date = (inv_dt + timedelta(days=14)).isoformat()

    # 1. Incoming EHF <Invoice> carrying negative total (-1 250.00, qty -1).
    neg_xml = _SAMPLE_INCOMING_EHF
    for old, new in (
        (b">250.00<", b">-250.00<"),
        (b">1000.00<", b">-1000.00<"),
        (b">1250.00<", b">-1250.00<"),
    ):
        neg_xml = neg_xml.replace(old, new)
    neg_xml = neg_xml.replace(
        b'<cbc:PriceAmount currencyID="NOK">-1000.00',
        b'<cbc:PriceAmount currencyID="NOK">1000.00',
    )
    neg_xml = neg_xml.replace(b'unitCode="EA">1<', b'unitCode="EA">-1<')
    neg_xml = neg_xml.replace(b"2026-03-14", inv_date.encode()).replace(
        b"2026-03-28", due_date.encode()
    )

    doc_ap = insert_incoming_ehf(client, cid, raw_xml=neg_xml)
    booked_ap = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{doc_ap}/bokfor",
        json={"type_code": "kontorrekvisita", "as_supplier_invoice": True},
    )
    assert booked_ap.status_code == 201, booked_ap.text
    ap_lines = {
        ln["account_number"]: (Decimal(ln["debit"]), Decimal(ln["credit"]))
        for ln in _voucher_lines(client, cid, booked_ap.json()["voucher_id"])
    }
    assert ap_lines["2400"] == (Decimal("1250.00"), Decimal("0.00"))
    assert ap_lines["6800"] == (Decimal("0.00"), Decimal("1000.00"))
    assert ap_lines["2710"] == (Decimal("0.00"), Decimal("250.00"))

    # Negative-total EHF booked directly against bank (as_supplier_invoice=False)
    # also reverses cost and input VAT.
    neg_paid_xml = neg_xml.replace(b"LEV-2026-001", b"LEV-NEG-PAID")
    doc_paid = insert_incoming_ehf(client, cid, raw_xml=neg_paid_xml)
    booked_paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{doc_paid}/bokfor",
        json={"type_code": "kontorrekvisita", "as_supplier_invoice": False},
    )
    assert booked_paid.status_code == 201, booked_paid.text
    paid_lines = {
        ln["account_number"]: (Decimal(ln["debit"]), Decimal(ln["credit"]))
        for ln in _voucher_lines(client, cid, booked_paid.json()["voucher_id"])
    }
    assert paid_lines["1920"] == (Decimal("1250.00"), Decimal("0.00"))
    assert paid_lines["6800"] == (Decimal("0.00"), Decimal("1000.00"))
    assert paid_lines["2710"] == (Decimal("0.00"), Decimal("250.00"))

    # 2. Incoming UBL <CreditNote> booked as paid cash-flow AND as unpaid 2400 credit note.
    cn_xml = (
        _SAMPLE_INCOMING_EHF.replace(b"ubl:schema:xsd:Invoice-2", b"ubl:schema:xsd:CreditNote-2")
        .replace(b"<Invoice ", b"<CreditNote ")
        .replace(b"</Invoice>", b"</CreditNote>")
        .replace(b"InvoiceLine>", b"CreditNoteLine>")
        .replace(b"cbc:InvoicedQuantity", b"cbc:CreditedQuantity")
        .replace(b"2026-03-14", inv_date.encode())
        .replace(b"2026-03-28", due_date.encode())
    )

    cn_paid_doc = insert_incoming_ehf(
        client, cid, raw_xml=cn_xml.replace(b"LEV-2026-001", b"KN-PAID-1")
    )
    cn_paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{cn_paid_doc}/bokfor",
        json={"type_code": "kontorrekvisita", "as_supplier_invoice": False},
    )
    assert cn_paid.status_code == 201, cn_paid.text
    cn_paid_lines = {
        ln["account_number"]: (Decimal(ln["debit"]), Decimal(ln["credit"]))
        for ln in _voucher_lines(client, cid, cn_paid.json()["voucher_id"])
    }
    assert cn_paid_lines["1920"] == (Decimal("1250.00"), Decimal("0.00"))
    assert cn_paid_lines["6800"] == (Decimal("0.00"), Decimal("1000.00"))
    assert cn_paid_lines["2710"] == (Decimal("0.00"), Decimal("250.00"))

    cn_ap_doc = insert_incoming_ehf(
        client, cid, raw_xml=cn_xml.replace(b"LEV-2026-001", b"KN-UNPAID-1")
    )
    cn_ap = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{cn_ap_doc}/bokfor",
        json={"type_code": "kontorrekvisita", "as_supplier_invoice": True},
    )
    assert cn_ap.status_code == 201, cn_ap.text
    cn_ap_lines = {
        ln["account_number"]: (Decimal(ln["debit"]), Decimal(ln["credit"]))
        for ln in _voucher_lines(client, cid, cn_ap.json()["voucher_id"])
    }
    assert cn_ap_lines["2400"] == (Decimal("1250.00"), Decimal("0.00"))
    assert cn_ap_lines["6800"] == (Decimal("0.00"), Decimal("1000.00"))
    assert cn_ap_lines["2710"] == (Decimal("0.00"), Decimal("250.00"))


# --- #18: Prepaid EHF booked at TaxInclusiveAmount --------------------------------------


def test_prepaid_ehf_books_full_tax_inclusive_cost_and_vat_and_surfaces_payable(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    inv_dt = date(THIS_YEAR, 3, 14) if date(THIS_YEAR, 3, 14) <= TODAY else TODAY
    inv_date = inv_dt.isoformat()
    due_date = (inv_dt + timedelta(days=14)).isoformat()
    prepaid_xml = (
        _SAMPLE_INCOMING_EHF.replace(
            b'<cbc:PayableAmount currencyID="NOK">1250.00</cbc:PayableAmount>',
            b'<cbc:PrepaidAmount currencyID="NOK">500.00</cbc:PrepaidAmount>'
            b'<cbc:PayableAmount currencyID="NOK">750.00</cbc:PayableAmount>',
        )
        .replace(b"2026-03-14", inv_date.encode())
        .replace(b"2026-03-28", due_date.encode())
    )

    parsed = ubl_reader.parse_ehf(prepaid_xml)
    assert parsed.net_amount == Decimal("1000.00")
    assert parsed.vat_amount == Decimal("250.00")
    assert parsed.gross_amount == Decimal("1250.00")
    assert parsed.prepaid_amount == Decimal("500.00")
    assert parsed.payable_amount == Decimal("750.00")

    doc_id = insert_incoming_ehf(client, cid, raw_xml=prepaid_xml)
    detail = client.get(f"/api/v1/companies/{cid}/peppol/innkommende/{doc_id}").json()
    assert Decimal(detail["net_amount"]) == Decimal("1000.00")
    assert Decimal(detail["vat_amount"]) == Decimal("250.00")
    assert Decimal(detail["gross_amount"]) == Decimal("1250.00")
    assert Decimal(detail["prepaid_amount"]) == Decimal("500.00")
    assert Decimal(detail["payable_amount"]) == Decimal("750.00")

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{doc_id}/bokfor",
        json={"type_code": "kontorrekvisita", "as_supplier_invoice": True},
    )
    assert booked.status_code == 201, booked.text

    lines = {
        ln["account_number"]: (Decimal(ln["debit"]), Decimal(ln["credit"]))
        for ln in _voucher_lines(client, cid, booked.json()["voucher_id"])
    }
    # Full 1 000 kr cost + 250 kr VAT (not 600 kr / 150 kr from the 750 kr remainder!).
    assert lines["6800"] == (Decimal("1000.00"), Decimal("0.00"))
    assert lines["2710"] == (Decimal("250.00"), Decimal("0.00"))
    assert lines["2400"] == (Decimal("0.00"), Decimal("1250.00"))

    # Rendered PDF summary handles prepaid breakdown without error.
    pdf_bytes = incoming_pdf.render_summary(
        PeppolIncomingDocument(
            id=1,
            company_id=cid,
            transmission_id="prepaid-pdf-test",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number=parsed.invoice_number,
            issue_date=parsed.issue_date,
            due_date=parsed.due_date,
            currency=parsed.currency,
            net_amount=parsed.net_amount,
            vat_amount=parsed.vat_amount,
            gross_amount=parsed.gross_amount,
            seller_name=parsed.seller_name,
            seller_orgnr=parsed.seller_orgnr,
            seller_peppol_id=parsed.seller_peppol_id,
            buyer_reference=parsed.buyer_reference,
            order_reference=parsed.order_reference,
            payment_reference=parsed.payment_reference,
            seller_bank_account=parsed.seller_bank_account,
            note=parsed.note,
            lines_json=parsed.lines_json(),
            tax_subtotals_json=parsed.tax_subtotals_json(),
            ehf_xml=prepaid_xml.decode("utf-8"),
            ehf_sha256="a" * 64,
            has_embedded_pdf=False,
            status=IncomingStatus.NY,
            received_at=datetime.now(UTC),
        )
    )
    assert pdf_bytes.startswith(b"%PDF-")


# --- #41: Scheduled auto-purring background sweep ---------------------------------------


def test_scheduled_auto_purring_sweep_runs_enabled_plans_and_is_idempotent(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = register(client, "sweep-purring@example.no")
    verify_latest_email(client)
    org_id = session["memberships"][0]["organization_id"]
    comp_on = make_company(client, org_id, orgnr=ORG_A, name="Aktiv Purring AS")
    comp_off = make_company(client, org_id, orgnr=ORG_B, name="Avskrudd Purring AS")

    # Enable scheduled auto-purring on comp_on (initially without auto_email_via_eea);
    # leave disabled on comp_off.
    for cid, enabled in ((comp_on["id"], True), (comp_off["id"], False)):
        res = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/utsendelse/purreplan",
            json={
                "enabled": enabled,
                "reminder_days_after_due": 7,
                "purring_days_after_due": 15,
                "inkassovarsel_days_after_due": 30,
                "include_default_interest": True,
                "auto_email_via_eea": False,
            },
        )
        assert res.status_code == 200, res.text

    # Issue an overdue invoice (10 days past due -> betalingspåminnelse due) in each company.
    due_date = TODAY - timedelta(days=10)
    issue_date = due_date - timedelta(days=14)
    if issue_date.year < THIS_YEAR:
        # Handle early-January runs cleanly without crossing into a closed/unopened prior year.
        issue_date = date(THIS_YEAR, 1, 1)
        due_date = date(THIS_YEAR, 1, 2)
        sweep_today = date(THIS_YEAR, 1, 12)
    else:
        sweep_today = TODAY

    inv_on = issue(
        client,
        comp_on["id"],
        create_draft(
            client,
            comp_on["id"],
            issue_date=issue_date.isoformat(),
            delivery_date=issue_date.isoformat(),
            due_date=due_date.isoformat(),
        )["id"],
    ).json()
    inv_off = issue(
        client,
        comp_off["id"],
        create_draft(
            client,
            comp_off["id"],
            issue_date=issue_date.isoformat(),
            delivery_date=issue_date.isoformat(),
            due_date=due_date.isoformat(),
        )["id"],
    ).json()

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage_factory = client.app.dependency_overrides[get_document_storage]  # type: ignore[attr-defined]

    # Default interval respects Neon >= 5-minute scale-to-zero invariant.
    assert mass_service.DEFAULT_AUTO_PURRING_SWEEP_INTERVAL_SECONDS >= 300

    # With auto_email_via_eea=False, the automated sweep must NOT create unsent reminders.
    blocked = asyncio.run(
        mass_service.sweep_due_auto_purring(sessions, storage_factory, today=sweep_today)
    )
    assert blocked.companies_checked == 1
    assert blocked.reminders_created == 0
    assert blocked.skipped_email_disabled == 1

    # Enable EEA auto-email, configure SMTP, and record the customer's email via invoice send.
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea-test.eu")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos-eea.no")
    sent_messages: list[EmailMessage] = []
    monkeypatch.setattr(
        doc_mail,
        "_deliver_smtp",
        lambda msg, _settings: sent_messages.append(msg),
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{comp_on['id']}/utsendelse/purreplan",
            json={
                "enabled": True,
                "reminder_days_after_due": 7,
                "purring_days_after_due": 15,
                "inkassovarsel_days_after_due": 30,
                "include_default_interest": True,
                "auto_email_via_eea": True,
            },
        ).status_code
        == 200
    )
    mail_send = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_on['id']}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": inv_on["id"],
            "recipient_email": "kunde@aktivpurring.no",
        },
    )
    assert mail_send.status_code == 201, mail_send.text
    sent_messages.clear()

    first = asyncio.run(
        mass_service.sweep_due_auto_purring(sessions, storage_factory, today=sweep_today)
    )
    assert first.companies_checked == 1
    assert first.reminders_created == 1
    assert first.emails_sent == 1
    assert first.failed == 0
    assert len(sent_messages) == 1

    rem_on = client.get(
        f"/api/v1/companies/{comp_on['id']}/faktura/{inv_on['id']}/purringer"
    ).json()["reminders"]
    rem_off = client.get(
        f"/api/v1/companies/{comp_off['id']}/faktura/{inv_off['id']}/purringer"
    ).json()["reminders"]
    assert len(rem_on) == 1
    assert rem_on[0]["kind"] == "betalingspaminnelse"
    assert len(rem_off) == 0

    # Second sweep on the same day is strictly idempotent.
    second = asyncio.run(
        mass_service.sweep_due_auto_purring(sessions, storage_factory, today=sweep_today)
    )
    assert second.reminders_created == 0
    assert second.emails_sent == 0
    assert second.failed == 0

    # sweep_regularly returns immediately when interval is disabled via env var.
    import os

    prev_env = os.environ.get("AUTO_PURRING_SWEEP_INTERVAL_SECONDS")
    os.environ["AUTO_PURRING_SWEEP_INTERVAL_SECONDS"] = "0"
    try:
        asyncio.run(mass_service.sweep_regularly(lambda: sessions, storage_factory))
    finally:
        if prev_env is None:
            os.environ.pop("AUTO_PURRING_SWEEP_INTERVAL_SECONDS", None)
        else:
            os.environ["AUTO_PURRING_SWEEP_INTERVAL_SECONDS"] = prev_env


# --- #42: Mass invoicing keeps buyer_is_business=True without orgnr ---------------------


def test_mass_invoicing_does_not_downgrade_business_without_orgnr_to_private(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    biz_no_orgnr = _create_party(
        client, cid, party_type="kunde", name="Nordmann Konsulent AS", orgnr=None
    )
    biz_plain_name = _create_party(
        client, cid, party_type="kunde", name="Fjord Rådgivning", orgnr=None
    )
    biz_with_orgnr = _create_party(
        client, cid, party_type="kunde", name="Verifisert Kunde AS", orgnr=SUPPLIER_ORG_1
    )

    group = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper",
        json={"name": "Bedriftskunder", "default_payment_terms_days": 14},
    ).json()
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/utsendelse/kundegrupper/{group['id']}/medlemmer",
            json={"party_ids": [biz_no_orgnr["id"], biz_plain_name["id"], biz_with_orgnr["id"]]},
        ).status_code
        == 200
    )

    mass = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper/{group['id']}/massefakturer",
        json={
            "lines": [
                {
                    "description": "Fast bistand",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ]
        },
    )
    assert mass.status_code == 201, mass.text
    draft_ids = [item["document_id"] for item in mass.json()["drafts"]]
    assert len(draft_ids) == 3

    for doc_id in draft_ids:
        doc = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}").json()
        assert doc["buyer_is_business"] is True

    # Under the 2027 B2B e-invoice rule, drafts missing buyer_orgnr carry a blocking violation.
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _check_2027_violations() -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        async with sessions() as db:
            from sqlalchemy import select

            from myntos.domain.ledger.models import Company

            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            for doc_id in draft_ids:
                document = await faktura_service.get_document(db, company=comp, document_pk=doc_id)
                violations = compliance.check(document, today=date(2027, 1, 15))
                out[document.buyer_name] = [
                    v.field for v in violations if v.severity is compliance.Severity.BLOKKERENDE
                ]
        return out

    blocking_by_buyer = asyncio.run(_check_2027_violations())
    assert "buyer_orgnr" in blocking_by_buyer["Nordmann Konsulent AS"]
    assert "buyer_orgnr" in blocking_by_buyer["Fjord Rådgivning"]
    assert "buyer_orgnr" not in blocking_by_buyer["Verifisert Kunde AS"]


# --- #49: Copy previous invoice preserves custom income account -------------------------


def test_copy_invoice_preserves_custom_income_account_number(client: TestClient) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    # Add a custom class-3 revenue account (3050).
    acct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={
            "number": "3050",
            "description": "Salgsinntekt rådgivning",
            "account_type": "inntekt",
            "grouping_category": "salgsinntekt",
            "grouping_code": "3000",
        },
    )
    assert acct.status_code == 201, acct.text

    draft = create_draft(
        client,
        cid,
        lines=[
            {
                "description": "Rådgivning",
                "quantity": "2",
                "unit_price": "1000.00",
                "tax_code": "3",
                "income_account_number": "3050",
            },
            {
                "description": "Matleveranse",
                "quantity": "1",
                "unit_price": "500.00",
                "tax_code": "31",
                "income_account_number": "3010",
            },
        ],
    )
    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    orig = issued.json()
    assert [ln["income_account_number"] for ln in orig["lines"]] == ["3050", "3010"]

    copied_resp = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{orig['id']}/kopier")
    assert copied_resp.status_code == 201, copied_resp.text
    copied = copied_resp.json()
    assert copied["status"] == "utkast"
    assert [ln["income_account_number"] for ln in copied["lines"]] == ["3050", "3010"]

    # Issuing the copied draft posts revenue onto the preserved accounts (3050 and 3010).
    reissued = issue(client, cid, copied["id"])
    assert reissued.status_code == 201, reissued.text
    lines = _voucher_lines(client, cid, reissued.json()["voucher_id"])
    credited_accounts = {
        ln["account_number"]: Decimal(ln["credit"]) for ln in lines if Decimal(ln["credit"]) > 0
    }
    assert credited_accounts["3050"] == Decimal("2000.00")
    assert credited_accounts["3010"] == Decimal("500.00")
