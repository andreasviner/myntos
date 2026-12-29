"""Regression tests for be-faktura-core Pass 4 audit fixes."""

from __future__ import annotations

import inspect
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from myntos.api.v1.faktura.payments import _check_payment_bounds
from myntos.core.clock import oslo_today
from myntos.domain.faktura import compliance, pakkseddel
from myntos.domain.faktura.models import InvoiceStatus
from myntos.domain.faktura.service import create_draft as service_create_draft
from myntos.domain.ledger.errors import InvalidAmountError
from myntos.domain.ledger.models import Company
from myntos.domain.tilbud.models import Quote, QuoteKind, QuoteLine, QuoteStatus
from tests.conftest import register, write
from tests.test_faktura_api import (
    create_draft,
    issue,
    make_company,
    signed_in_company,
)
from tests.test_faktura_domain import TODAY, make_document, make_line
from tests.test_faktura_pdf import content_streams


def test_non_vat_seller_blocks_zero_tax_standard_lines_and_export_code_52(
    client: TestClient,
) -> None:
    """Non-VAT sellers cannot slip Standard VAT lines (0 kr tax) or export code 52 (BR-G-02)."""
    # 1. Pure compliance unit checks:
    # 100%-discounted code 3 line alongside code 0 has tax_total == 0, still illegal under § 15-14.
    disc_standard_doc = make_document(
        vat_registered=False,
        lines=[
            make_line(
                line_no=1, quantity="1", unit_price="100.00", discount_rate="1", tax_code="3"
            ),
            make_line(line_no=2, quantity="1", unit_price="500.00", tax_code="0"),
        ],
    )
    disc_blocking = compliance.blocking(compliance.check(disc_standard_doc, today=TODAY))
    assert [v.field for v in disc_blocking] == ["seller_vat_registered"]
    assert disc_blocking[0].rule == "merverdiavgiftsloven § 15-14"

    # 0.01 kr code 3 line rounds 25% VAT to 0.00, must still block.
    tiny_standard_doc = make_document(
        vat_registered=False,
        lines=[make_line(line_no=1, quantity="1", unit_price="0.01", tax_code="3")],
    )
    tiny_blocking = compliance.blocking(compliance.check(tiny_standard_doc, today=TODAY))
    assert [v.field for v in tiny_blocking] == ["seller_vat_registered"]

    # Export code 52 (category G) requires Seller VAT ID BT-31 under EN 16931 BR-G-02.
    export_doc = make_document(
        vat_registered=False,
        lines=[make_line(line_no=1, quantity="1", unit_price="1000.00", tax_code="52")],
    )
    export_blocking = compliance.blocking(compliance.check(export_doc, today=TODAY))
    assert [v.field for v in export_blocking] == ["lines"]
    assert export_blocking[0].rule == "EN 16931 BR-G-02"

    # Reverse charge maps to category AE (not S or G), so it remains allowed with a warning.
    rc_doc = make_document(
        vat_registered=False,
        reverse_charge=True,
        lines=[make_line(line_no=1, quantity="1", unit_price="1000.00", tax_code="3")],
    )
    assert compliance.blocking(compliance.check(rc_doc, today=TODAY)) == []

    # 2. Full API path (including English response and partial credit note guards):
    session = register(client, email="nonvat-pass4@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(client, org_id, vat_registered=False)
    cid = company["id"]

    draft_52 = create_draft(
        client,
        cid,
        lines=[
            {
                "description": "Eksport",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "52",
            }
        ],
    )
    check_en = client.get(
        f"/api/v1/companies/{cid}/faktura/{draft_52['id']}/kontroll",
        headers={"Accept-Language": "en"},
    )
    assert check_en.status_code == 200
    br_g_02 = [v for v in check_en.json() if v["rule"] == "EN 16931 BR-G-02"]
    assert len(br_g_02) == 1
    assert br_g_02[0]["severity"] == "blokkerende"
    assert "BR-G-02" in br_g_02[0]["message"]

    refused_52 = issue(client, cid, draft_52["id"])
    assert refused_52.status_code == 422, refused_52.text
    assert refused_52.json()["code"] == "invoice_not_compliant"

    draft_zero_std = create_draft(
        client,
        cid,
        lines=[
            {
                "description": "Gratis mva-linje",
                "quantity": "1",
                "unit_price": "100.00",
                "discount_percent": "100",
                "tax_code": "3",
            },
            {
                "description": "Vanlig linje",
                "quantity": "1",
                "unit_price": "500.00",
                "tax_code": "0",
            },
        ],
    )
    refused_std = issue(client, cid, draft_zero_std["id"])
    assert refused_std.status_code == 422, refused_std.text
    assert refused_std.json()["code"] == "invoice_not_compliant"

    # Issue a valid non-VAT invoice using code 0, then verify partial credit notes
    # cannot sneak in a 100%-discounted code 3 or code 52 line or consume a number.
    valid_draft = create_draft(
        client,
        cid,
        lines=[
            {
                "description": "Rådgivning",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "0",
            }
        ],
    )
    valid_inv = issue(client, cid, valid_draft["id"]).json()
    before_no = client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer").json()[
        "document_number"
    ]

    for bad_code in ("3", "52"):
        bad_cn = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{valid_inv['id']}/kreditnota",
            json={
                "lines": [
                    {
                        "description": "Null-linje",
                        "quantity": "1",
                        "unit_price": "100.00",
                        "discount_percent": "100",
                        "tax_code": bad_code,
                    },
                    {
                        "description": "Delkreditering",
                        "quantity": "1",
                        "unit_price": "200.00",
                        "tax_code": "0",
                    },
                ]
            },
        )
        assert bad_cn.status_code == 422, (bad_code, bad_cn.status_code, bad_cn.text)
        assert bad_cn.json()["code"] == "invalid_line"

    after_no = client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer").json()["document_number"]
    assert after_no == before_no


def test_redate_preview_reflects_updated_linked_party_details(client: TestClient) -> None:
    """Redate preview uses the linked customer's current Party record, matching execution."""
    company = signed_in_company(client)
    cid = company["id"]
    today = oslo_today()

    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Kunde Redate AS",
            "orgnr": "910000012",
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "country": "NO",
        },
    )
    assert party.status_code == 201, party.text
    party_id = party.json()["id"]

    draft = create_draft(
        client,
        cid,
        party_id=party_id,
        buyer_name=None,
        buyer_orgnr=None,
        buyer_address_line=None,
        buyer_postal_code=None,
        buyer_city=None,
    )
    issued = issue(client, cid, draft["id"]).json()

    # Clear both orgnr and address on the Party so a replacement invoice created
    # from this Party violates bokføringsforskriften § 5-1-2.
    upd = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={
            "name": "Kunde Redate AS",
            "orgnr": None,
            "address_line": None,
            "postal_code": None,
            "city": None,
        },
    )
    assert upd.status_code == 200, upd.text

    new_date = (today + timedelta(days=1)).isoformat()
    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato/forhandsvis",
        json={"issue_date": new_date},
    )
    assert preview.status_code == 200, preview.text
    preview_body = preview.json()
    assert preview_body["can_proceed"] is False
    assert any(v["field"] == "buyer_address_line" for v in preview_body["blocking"])

    # Executing redate refuses cleanly with 422 before consuming any invoice number.
    before_no = client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer").json()[
        "document_number"
    ]
    exec_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato",
        json={"issue_date": new_date},
    )
    assert exec_res.status_code == 422, exec_res.text
    assert exec_res.json()["code"] == "invoice_not_compliant"
    after_no = client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer").json()["document_number"]
    assert after_no == before_no


def test_pakkseddel_with_prices_applies_document_discounts_on_invoice_and_quote() -> None:
    """Packing slips with prices deduct document discounts from Sum eks. mva / Total excl. VAT."""
    inv = make_document(
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0042",
        issue_date=TODAY,
        document_discount_rate=Decimal("0.200000"),
        lines=[make_line(line_no=1, quantity="10", unit_price="1000.00", tax_code="3")],
    )
    priced_inv = content_streams(pakkseddel.render_for_invoice(inv, include_prices=True)).decode(
        "cp1252"
    )
    assert "Rabatt: -2 000,00 NOK" in priced_inv
    assert "Sum eks. mva: 8 000,00 NOK" in priced_inv
    assert "Sum eks. mva: 10 000,00 NOK" not in priced_inv

    unpriced_inv = content_streams(pakkseddel.render_for_invoice(inv, include_prices=False)).decode(
        "cp1252"
    )
    assert "2 000,00" not in unpriced_inv
    assert "8 000,00" not in unpriced_inv

    company = Company(
        name="Nordmann Consulting AS",
        orgnr="910000004",
        address_line="Kirkegata 2",
        postal_code="0153",
        city="Oslo",
        vat_registered=True,
    )
    quote_en = Quote(
        company_id=1,
        quote_number="T-17",
        kind=QuoteKind.ORDREBEKREFTELSE,
        status=QuoteStatus.AKSEPTERT,
        buyer_name="Nordic Buyer Ltd",
        issue_date=TODAY,
        delivery_date=TODAY,
        language="en",
        document_discount_rate=Decimal("0.000000"),
        document_discount_amount=Decimal("500.00"),
        lines=[
            QuoteLine(
                company_id=1,
                line_no=1,
                description="Widget pack",
                quantity=Decimal("5"),
                unit="pcs",
                unit_price=Decimal("1000.00"),
                discount_percent=Decimal("0"),
                tax_code="3",
                tax_rate=Decimal("0.250000"),
                income_account_number="3000",
                net_amount=Decimal("5000.00"),
                vat_amount=Decimal("1250.00"),
            )
        ],
    )
    priced_quote = content_streams(
        pakkseddel.render_for_quote(quote_en, company, include_prices=True)
    ).decode("cp1252")
    assert "Discount: -500,00 NOK" in priced_quote
    assert "Total excl. VAT: 4 500,00 NOK" in priced_quote
    assert "Total excl. VAT: 5 000,00 NOK" not in priced_quote


def test_patch_draft_can_clear_bank_account_id_back_to_primary_and_create_draft_signature(
    client: TestClient,
) -> None:
    """Explicit null bank_account_id resets a draft to company primary; dead create kwargs gone."""
    params = inspect.signature(service_create_draft).parameters
    for dead_param in (
        "clear_buyer_orgnr",
        "clear_buyer_address_line",
        "clear_buyer_postal_code",
        "clear_buyer_city",
    ):
        assert dead_param not in params

    company = signed_in_company(client)
    cid = company["id"]
    primary_account = company["bank_accounts"][0]["account"]

    second_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "12345678903", "label": "Sekundærkonto"},
    )
    assert second_res.status_code == 201, second_res.text
    second_acct = next(
        a for a in second_res.json()["bank_accounts"] if a["account"] == "12345678903"
    )

    draft = create_draft(client, cid, bank_account_id=second_acct["id"])
    assert draft["bank_account_id"] == second_acct["id"]
    assert draft["seller_bank_account"] == "12345678903"

    # Omitting bank_account_id keeps the chosen secondary account untouched.
    untouched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        json={"buyer_reference": "REF-KEEP"},
    )
    assert untouched.status_code == 200, untouched.text
    assert untouched.json()["bank_account_id"] == second_acct["id"]
    assert untouched.json()["seller_bank_account"] == "12345678903"

    # Explicitly sending bank_account_id=null resets to the company's primary account.
    reset = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        json={"bank_account_id": None},
    )
    assert reset.status_code == 200, reset.text
    assert reset.json()["bank_account_id"] is None
    assert reset.json()["seller_bank_account"] == primary_account


def test_copy_faktura_includes_book_violations_such_as_period_lock(client: TestClient) -> None:
    """POST .../kopier runs check_with_books so period locks appear immediately on the response."""
    company = signed_in_company(client)
    cid = company["id"]
    today = oslo_today()

    draft = create_draft(client, cid)
    issued = issue(client, cid, draft["id"]).json()

    lock_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": today.year, "maaned": today.month},
    )
    assert lock_res.status_code == 200, lock_res.text

    copied = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{issued['id']}/kopier")
    assert copied.status_code == 201, copied.text
    copy_body = copied.json()
    assert any(
        v["field"] == "issue_date" and v["rule"] == "Periodelås" and v["severity"] == "blokkerende"
        for v in copy_body["violations"]
    )

    kontroll = client.get(f"/api/v1/companies/{cid}/faktura/{copy_body['id']}/kontroll")
    assert kontroll.status_code == 200
    assert copy_body["violations"] == kontroll.json()


def test_credit_note_refund_preserves_attachments_and_rejects_non_finite_bounds(
    client: TestClient,
) -> None:
    """POST .../refusjon keeps credit-note attachments; _check_payment_bounds rejects NaN/Inf."""
    for non_finite in (Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity"), Decimal("-Infinity")):
        with pytest.raises(InvalidAmountError):
            _check_payment_bounds(non_finite)

    company = signed_in_company(client)
    cid = company["id"]
    today = oslo_today()

    draft = create_draft(client, cid)
    issued = issue(client, cid, draft["id"]).json()

    paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/innbetalinger",
        json={"paid_on": today.isoformat(), "amount": issued["gross_total"]},
    )
    assert paid.status_code == 201, paid.text

    cn_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/kreditnota",
        json={"note": "Full kreditering før refusjon"},
    )
    assert cn_res.status_code == 201, cn_res.text
    cn = cn_res.json()

    att_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{cn['id']}/vedlegg",
        files={
            "file": (
                "refusjonsgrunnlag.pdf",
                b"%PDF-1.4\n1 0 obj <<>> endobj\n%%EOF\n",
                "application/pdf",
            )
        },
    )
    assert att_res.status_code == 201, att_res.text

    refund_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn['id']}/refusjon",
        json={"refunded_on": today.isoformat(), "amount": cn["gross_total"]},
    )
    assert refund_res.status_code == 201, refund_res.text
    refund_body = refund_res.json()
    assert len(refund_body["refunds"]) == 1
    assert [a["filename"] for a in refund_body["attachments"]] == ["refusjonsgrunnlag.pdf"]
