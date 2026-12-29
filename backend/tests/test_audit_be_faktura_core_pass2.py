"""Regression tests for be-faktura-core Pass 2 audit fixes and cross-part handoffs."""

from __future__ import annotations

import time
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from myntos.domain.faktura import compliance, ehf, kid, totals
from myntos.domain.faktura.models import InvoiceStatus, SalesDocument
from myntos.domain.faktura.pdf.metrics import text_width, truncate, wrap
from myntos.domain.faktura.service.numbering import strip_document_prefix
from tests.conftest import write
from tests.test_faktura_api import create_draft, draft_payload, issue, signed_in_company
from tests.test_faktura_domain import TODAY, make_document, make_line


def test_kid_rejects_unicode_digits_without_crashing() -> None:
    """Handoff 1: is_valid & is_valid_for_modulus enforce ASCII digits on all Unicode digit sets."""
    non_ascii_samples = [
        "\u00b2\u00b2",  # superscript 22
        "\u00b2\u00b3",  # superscript 23
        "  \u00b2\u00b2  ",
        "\u0661\u0662\u0663\u0664\u0665",  # Arabic-Indic digits
        "\uff11\uff12\uff13\uff14\uff15",  # Fullwidth digits
        "123\u00b2",
    ]
    for sample in non_ascii_samples:
        assert kid.is_valid(sample) is False, sample
        assert kid.is_valid_for_modulus(sample, "mod10") is False, sample
        assert kid.is_valid_for_modulus(sample, "mod11") is False, sample

    # Valid ASCII KIDs still pass both functions.
    valid_mod10 = kid.build("2026-0001", issue_date=TODAY, kid_format="dato_faktura")
    assert kid.is_valid(valid_mod10) is True
    assert kid.is_valid_for_modulus(valid_mod10, "mod10") is True

    # Prefix strippers handle non-ASCII leading characters cleanly without crashing.
    assert strip_document_prefix("INV-2026-0001") == "2026-0001"
    assert strip_document_prefix("\u00b22026-0001") == "\u00b22026-0001"


def test_pdf_metrics_truncate_linear_time_bold_and_control_char_normalization() -> None:
    """Handoff 2: truncate() runs in O(N) time, honours bold/serif, and strips control chars."""
    # Control characters are normalised identically to _encode() before measuring.
    noisy = "Linje 1\r\nLinje 2\tmed\x00kontroll\x07tegn\x7fslutt"
    assert truncate(noisy, 9, 500) == "Linje 1 Linje 2 medkontrolltegnslutt"
    assert text_width("A\x00B\r\nC", 9) == text_width("AB C", 9)
    assert wrap("\x00\x07", 9, 200) == []

    # Bold lowercase text is wider than regular, so bold=True truncates earlier at the same limit.
    phrase = "mmmmmmmmmm"
    limit = text_width(phrase, 10, bold=False)
    assert truncate(phrase, 10, limit, bold=False) == phrase
    bold_truncated = truncate(phrase, 10, limit, bold=True)
    assert bold_truncated.endswith("…")
    assert text_width(bold_truncated, 10, bold=True) <= limit

    # Serif mode respects Times metrics with bold too.
    serif_trunc = truncate(
        "A very long classic serif heading for testing", 11, 100, bold=True, serif=True
    )
    assert serif_trunc.endswith("…")
    assert text_width(serif_trunc, 11, bold=True, serif=True) <= 100

    # Tiny limit never crashes and returns ellipsis.
    assert truncate("abc", 9, 1.0) == "…"
    assert truncate("", 9, 100.0) == ""

    # 50k-char untrusted string must complete in milliseconds (no O(N^2) DoS).
    huge = "Abcd1234 " * 6000
    t0 = time.perf_counter()
    short = truncate(huge, 9, 120.0)
    elapsed = time.perf_counter() - t0
    assert short.endswith("…")
    assert text_width(short, 9) <= 120.0
    assert elapsed < 0.25, f"truncate took {elapsed:.3f}s on 54k chars"


def test_allocate_amount_water_fills_binding_caps_exact_ore() -> None:
    """allocate_amount honours sum(shares) == total even when high-weight buckets hit their cap."""
    # High-weight bucket capped at 1.00; second bucket must absorb the remaining 99.00.
    shares = totals.allocate_amount(
        Decimal("100.00"),
        [Decimal("100"), Decimal("1")],
        caps=[Decimal("1.00"), Decimal("100.00")],
    )
    assert shares == [Decimal("1.00"), Decimal("99.00")]
    assert sum(shares) == Decimal("100.00")

    # Cascading multi-round cap saturation across three buckets.
    cascading = totals.allocate_amount(
        Decimal("50.00"),
        [Decimal("100"), Decimal("50"), Decimal("1")],
        caps=[Decimal("10.00"), Decimal("15.00"), Decimal("100.00")],
    )
    assert cascading == [Decimal("10.00"), Decimal("15.00"), Decimal("25.00")]

    # Fractional caps floor to whole øre so sum never exceeds actual allocatable caps.
    frac = totals.allocate_amount(
        Decimal("10.00"),
        [Decimal("1"), Decimal("1")],
        caps=[Decimal("1.004"), Decimal("1.004")],
    )
    assert frac == [Decimal("1.00"), Decimal("1.00")]

    with pytest.raises(ValueError, match="caps length"):
        totals.allocate_amount(Decimal("10.00"), [Decimal("1"), Decimal("1")], caps=[Decimal("5")])


def test_fx_nok_restatement_never_zeroes_vat_bearing_bucket_and_issues_cleanly(
    client: TestClient,
) -> None:
    """Multi-bucket FX rounding diff must never zero a VAT-bearing bucket's NOK basis."""
    line_vat = make_line(
        line_no=1,
        quantity="1",
        unit_price="0.02",
        tax_code="3",
    )
    line_zero = make_line(
        line_no=2,
        quantity="1",
        unit_price="0.01",
        tax_code="5",
    )
    doc = make_document(
        currency_code="EUR",
        exchange_rate=Decimal("0.50"),
        lines=[line_vat, line_zero],
    )
    restated = totals.nok_restatement(doc)
    assert restated is not None
    for sub in restated.subtotals:
        if sub.tax_amount_nok > Decimal("0"):
            assert sub.taxable_amount_nok > Decimal("0")
    assert restated.tax_exclusive_nok + restated.tax_total_nok == restated.payable_nok

    # Full API issue path must post a balanced voucher without PostingError.
    company = signed_in_company(client)
    cid = company["id"]
    draft_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(
            currency_code="EUR",
            exchange_rate="0.50",
            lines=[
                {
                    "description": "Avgiftspliktig",
                    "quantity": "1",
                    "unit_price": "0.02",
                    "tax_code": "3",
                },
                {
                    "description": "Avgiftsfri",
                    "quantity": "1",
                    "unit_price": "0.01",
                    "tax_code": "5",
                },
            ],
        ),
    )
    assert draft_res.status_code == 201, draft_res.text
    issued = issue(client, cid, draft_res.json()["id"])
    assert issued.status_code == 201, issued.text
    assert issued.json()["voucher_id"] is not None


def test_discount_percent_overflow_and_extended_line_and_sub_ore_payments_return_422(
    client: TestClient,
) -> None:
    """Extreme discount exponents, huge 100%-discounted lines, and sub-øre payments return 422."""
    company = signed_in_company(client)
    cid = company["id"]

    # Line discount_percent extreme exponents -> 422 invalid_line (never 500 decimal.Overflow).
    for bad_pct in ("1e99999999", "1e-99999999", "12.34567"):
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura",
            json=draft_payload(
                lines=[
                    {
                        "description": "Test",
                        "quantity": "1",
                        "unit_price": "100.00",
                        "tax_code": "3",
                        "discount_percent": bad_pct,
                    }
                ]
            ),
        )
        assert res.status_code == 422, (bad_pct, res.status_code, res.text)
        assert res.json()["code"] == "invalid_line"

    # Document discount_percent extreme exponents & excess decimals -> 422 invalid_discount.
    for bad_doc_pct in ("1e99999999", "1e-99999999", "12.34567"):
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura",
            json=draft_payload(document_discount_percent=bad_doc_pct),
        )
        assert res.status_code == 422, (bad_doc_pct, res.status_code, res.text)
        assert res.json()["code"] == "invalid_discount"

    # Document discount_amount excess decimals -> 422 invalid_discount (not invalid_line).
    bad_doc_amt = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(document_discount_amount="10.005"),
    )
    assert bad_doc_amt.status_code == 422, bad_doc_amt.text
    assert bad_doc_amt.json()["code"] == "invalid_discount"

    # Huge undiscounted extended amount with 100% discount -> 422 invalid_line.
    huge_100_disc = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(
            lines=[
                {
                    "description": "100% rabatt på ekstremt beløp",
                    "quantity": "999999999999",
                    "unit_price": "999999999999.9999",
                    "tax_code": "3",
                    "discount_percent": "100",
                }
            ]
        ),
    )
    assert huge_100_disc.status_code == 422, huge_100_disc.text
    assert huge_100_disc.json()["code"] == "invalid_line"

    # Sub-øre payment on NOK and FX invoices -> 422 invalid_amount.
    draft = create_draft(client, cid)
    issued = issue(client, cid, draft["id"]).json()
    sub_ore_nok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "0.001"},
    )
    assert sub_ore_nok.status_code == 422, sub_ore_nok.text
    assert sub_ore_nok.json()["code"] == "invalid_amount"

    fx_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(
            currency_code="EUR",
            exchange_rate="11.50",
            lines=[
                {"description": "FX", "quantity": "1", "unit_price": "100.00", "tax_code": "52"}
            ],
        ),
    ).json()
    fx_issued = issue(client, cid, fx_draft["id"]).json()
    sub_ore_fx = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{fx_issued['id']}/innbetalinger",
        json={
            "paid_on": TODAY.isoformat(),
            "paid_nok": "100.00",
            "settled_foreign_amount": "0.001",
        },
    )
    assert sub_ore_fx.status_code == 422, sub_ore_fx.text
    assert sub_ore_fx.json()["code"] == "invalid_amount"

    # Credit-note extreme document_discount_percent -> 422 invalid_discount (not 500).
    bad_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/kreditnota",
        json={
            "lines": [
                {"description": "Del", "quantity": "1", "unit_price": "100.00", "tax_code": "3"}
            ],
            "document_discount_percent": "1e99999999",
        },
    )
    assert bad_cn.status_code == 422, bad_cn.text
    assert bad_cn.json()["code"] == "invalid_discount"


def test_compliance_payment_does_not_hide_bank_account_or_kid_when_due_date_missing() -> None:
    """Missing due_date must not suppress missing seller_bank_account or invalid KID findings."""
    doc = make_document(
        due_date=None,
        seller_bank_account="   ",
        seller_orgnr="   ",
        payment_reference="12345",
        payment_reference_auto=False,
    )
    violations = compliance.check(doc, today=TODAY, seller_bank_account_ocr_enabled=False)
    fields = {v.field for v in violations}
    assert "due_date" in fields
    assert "seller_bank_account" in fields
    assert "seller_orgnr" in fields
    assert "payment_reference" in fields

    # Whitespace-only payment_reference must not emit bogus KID/OCR warnings.
    clean_doc = make_document(payment_reference="   ", payment_reference_auto=False)
    clean_violations = compliance.check(
        clean_doc, today=TODAY, seller_bank_account_ocr_enabled=False
    )
    assert not any(v.field == "payment_reference" for v in clean_violations)


def test_draft_reference_normalization_copy_with_inactive_dim_and_redate_preview_ref_required(
    client: TestClient,
) -> None:
    """Verify reference trimming, inactive-dimension copy, and redate reference_required."""
    company = signed_in_company(client)
    cid = company["id"]

    # 1. Whitespace-only buyer_reference / order_reference normalize to None on create_draft.
    trimmed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(buyer_reference="   ", order_reference="  PO-42  "),
    )
    assert trimmed.status_code == 201, trimmed.text
    assert trimmed.json()["buyer_reference"] is None
    assert trimmed.json()["order_reference"] == "PO-42"

    # 2. Copy an invoice whose dimension value was later deactivated: keep active, drop inactive.
    dims_after_1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVD1", "description": "Avdeling 1"},
    ).json()
    dim_type_1 = next(d for d in dims_after_1 if d["code"] == "AVD1")
    val_active = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_type_1['id']}/verdier",
        json={"value": "A1", "description": "Aktiv avdeling"},
    ).json()
    active_vid = next(d for d in val_active if d["id"] == dim_type_1["id"])["values"][0]["id"]

    dims_after_2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVD2", "description": "Avdeling 2"},
    ).json()
    dim_type_2 = next(d for d in dims_after_2 if d["code"] == "AVD2")
    val_inactive = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_type_2['id']}/verdier",
        json={"value": "A2", "description": "Nedlagt avdeling"},
    ).json()
    inactive_vid = next(d for d in val_inactive if d["id"] == dim_type_2["id"])["values"][0]["id"]

    dim_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(dimension_value_ids=[active_vid, inactive_vid]),
    )
    assert dim_draft.status_code == 201, dim_draft.text
    dim_issued = issue(client, cid, dim_draft.json()["id"]).json()

    # Deactivate the second dimension value, then copy the issued invoice.
    deact = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/dimensjonsverdier/{inactive_vid}",
        json={"is_active": False},
    )
    assert deact.status_code == 200, deact.text

    copied = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{dim_issued['id']}/kopier")
    assert copied.status_code == 201, copied.text
    assert copied.json()["dimension_value_ids"] == [active_vid]

    # 3. Redate preview must catch party.reference_required enabled after invoice issue.
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "RefKunde AS",
            "orgnr": "910000012",
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "reference_required": False,
        },
    ).json()
    party_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(
            party_id=party["id"],
            buyer_name=None,
            buyer_orgnr=None,
            buyer_reference=None,
            order_reference=None,
        ),
    )
    assert party_draft.status_code == 201, party_draft.text
    party_issued = issue(client, cid, party_draft.json()["id"]).json()

    upd_party = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party['id']}",
        json={"name": "RefKunde AS", "reference_required": True},
    )
    assert upd_party.status_code == 200, upd_party.text

    new_date = (TODAY + timedelta(days=1)).isoformat()
    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{party_issued['id']}/endre-dato/forhandsvis",
        json={"issue_date": new_date},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["can_proceed"] is False
    assert any(v["field"] == "buyer_reference" for v in body["blocking"])


def test_ehf_csv_del_char_seller_orgnr_trim_and_dimension_bool_guard() -> None:
    """CSV sniffing rejects DEL (0x7f), EHF trims seller_orgnr, and dim IDs drop bools."""
    assert ehf.sniff_ehf_attachment_type(b"a,b\n1,\x7f2\n", "data.csv") is None

    doc = make_document(
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0009",
        issue_date=TODAY,
        seller_orgnr=" 987654321 ",
        seller_vat_registered=True,
        lines=[make_line()],
    )
    xml = ehf.render(doc)
    assert "NO987654321MVA" in xml
    assert " 987654321 " not in xml

    sample_doc = SalesDocument(
        company_id=1,
        buyer_name="Kunde",
        seller_name="Selger",
    )
    sample_doc.set_dimension_value_ids([True, False, 5, 5])
    assert sample_doc.get_dimension_value_ids() == [5]
