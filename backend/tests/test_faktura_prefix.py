"""Tests for optional custom alphanumeric invoice number prefixes (§ 5-1-3).

Covers prefix validation and normalisation, ``year_sequence`` and ``sequential``
formatting, reverse-parsing of prefixed document numbers, mid-series immutability
once documents are issued, numeric KID generation across all four KID formats,
PDF rendering, Peppol BIS Billing 3.0 EHF ``<cbc:ID>`` & ``BillingReference``,
and cross-company / role isolation.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from myntos.domain.faktura import ehf, kid
from myntos.domain.faktura.models import DocumentNumberFormat
from myntos.domain.faktura.service.numbering import (
    _highest_issued_in_mode,
    format_document_number,
    normalize_document_prefix,
    strip_document_prefix,
)
from tests.conftest import join_company, register, write
from tests.test_faktura_api import (
    CUSTOMER_ORGNR,
    create_draft,
    enable_ocr,
    issue,
    make_company,
    signed_in_company,
)

# --- Unit tests: formatting, reverse-parsing, and KID ---------------------------------


def test_format_and_strip_document_prefix_handles_all_variants() -> None:
    """Formatting stays within String(32) and reverse-parsing recovers sequence bounds."""
    assert (
        format_document_number(
            DocumentNumberFormat.YEAR_SEQUENCE,
            1,
            year=2026,
            prefix="INV-",
        )
        == "INV-2026-0001"
    )
    assert (
        format_document_number(
            DocumentNumberFormat.SEQUENTIAL,
            1001,
            year=2026,
            prefix="FAK-",
        )
        == "FAK-1001"
    )
    assert (
        format_document_number(
            DocumentNumberFormat.YEAR_SEQUENCE,
            1,
            year=2026,
            prefix="INV",
        )
        == "INV2026-0001"
    )
    # Worst-case length: TEST- (5) + max prefix (9) + YYYY (4) + - (1) + 9 digits = 28 <= 32.
    longest = format_document_number(
        DocumentNumberFormat.YEAR_SEQUENCE,
        999_999_999,
        year=2026,
        year_digits=6,
        year_separator="-",
        prefix="ABCDEFGH-",
        is_test=True,
    )
    assert longest == "TEST-ABCDEFGH-2026-999999999"
    assert len(longest) <= 32

    assert strip_document_prefix("2026-0001") == "2026-0001"
    assert strip_document_prefix("INV-2026-0001", prefix="INV-") == "2026-0001"
    assert strip_document_prefix("TEST-INV-2026-0001", prefix="INV-") == "2026-0001"
    assert strip_document_prefix("FAK-1001", prefix="FAK-") == "1001"
    assert strip_document_prefix("A21001", prefix="A2") == "1001"
    assert strip_document_prefix("A22026-0005", prefix="A2") == "2026-0005"
    assert strip_document_prefix("B2B-2026-0009") == "2026-0009"

    # Reverse-parsing highest issued across yearly, unseparated yearly, and sequential modes.
    issued_year = [
        ("INV-2026-0001", date(2026, 2, 1)),
        ("INV-2026-0007", date(2026, 3, 1)),
        ("INV-20260008", date(2026, 4, 1)),
    ]
    assert (
        _highest_issued_in_mode(
            issued_year,
            number_format=DocumentNumberFormat.YEAR_SEQUENCE,
            year=2026,
            year_series_by_year={2026: 9},
            prefix="INV-",
        )
        == 8
    )
    assert (
        _highest_issued_in_mode(
            issued_year,
            number_format=DocumentNumberFormat.SEQUENTIAL,
            year=2026,
            year_series_by_year={2026: 9},
            prefix="INV-",
        )
        is None
    )

    issued_seq = [("FAK-1001", date(2026, 2, 1)), ("FAK-1005", date(2026, 3, 1))]
    assert (
        _highest_issued_in_mode(
            issued_seq,
            number_format=DocumentNumberFormat.SEQUENTIAL,
            year=2026,
            year_series_by_year={},
            prefix="FAK-",
        )
        == 1005
    )
    assert (
        _highest_issued_in_mode(
            [("A21001", date(2026, 2, 1)), ("A21004", date(2026, 3, 1))],
            number_format=DocumentNumberFormat.SEQUENTIAL,
            year=2026,
            year_series_by_year={},
            prefix="A2",
        )
        == 1004
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", ""),
        ("   ", ""),
        ("inv-", "INV-"),
        ("  fak-  ", "FAK-"),
        ("a-", "A-"),
        ("inv", "INV"),
        ("b2b-", "B2B-"),
        ("abcdefgh-", "ABCDEFGH-"),
        ("test", "TEST"),
    ],
)
def test_normalize_document_prefix_accepts_valid_inputs(raw: str, expected: str) -> None:
    assert normalize_document_prefix(raw) == expected


@pytest.mark.parametrize(
    "doc_number",
    [
        "INV-2026-0042",
        "INV2026-0042",
        "B2B-2026-0042",
        "FAK-1001",
        "B2B-1001",
        "A-0007",
        "TEST-INV-2026-0042",
    ],
)
def test_kid_generation_remains_strictly_numeric_and_valid_with_prefixed_numbers(
    doc_number: str,
) -> None:
    """Every KID format and modulus stays strictly digits with valid check digits."""
    issue_date = date(2026, 11, 25)
    configs = [
        kid.KidConfig(kid_format="unik", kid_length=10, modulus="mod10"),
        kid.KidConfig(kid_format="unik", kid_length=12, modulus="mod11"),
        kid.KidConfig(kid_format="dato_faktura", kid_length=None, modulus="mod10"),
        kid.KidConfig(kid_format="dato_faktura", kid_length=15, modulus="mod11"),
        kid.KidConfig(kid_format="aar_faktura", kid_length=10, modulus="mod10"),
        kid.KidConfig(kid_format="aar_faktura", kid_length=None, modulus="mod11"),
        kid.KidConfig(kid_format="faktura", kid_length=None, modulus="mod10"),
        kid.KidConfig(kid_format="faktura", kid_length=10, modulus="mod11"),
    ]
    for cfg in configs:
        generated = kid.for_document_number(doc_number, issue_date=issue_date, config=cfg)
        preview = kid.preview_for_next(doc_number, issue_date=issue_date, config=cfg)
        for value in (generated, preview):
            assert value.isascii() and value.isdigit(), (doc_number, cfg, value)
            assert kid.is_valid_for_modulus(value, cfg.modulus), (doc_number, cfg, value)
            if cfg.effective_length is not None:
                assert len(value) == cfg.effective_length

    # Specific regression check: prefixed yearly numbers do not duplicate the year or
    # leak alphanumeric prefix digits (e.g. "2" in "B2B-") into aar_faktura or dato_faktura.
    aar_cfg = kid.KidConfig(kid_format="aar_faktura", kid_length=10, modulus="mod10")
    plain_yearly_kid = kid.for_document_number("2026-0042", issue_date=issue_date, config=aar_cfg)
    assert (
        kid.for_document_number("INV-2026-0042", issue_date=issue_date, config=aar_cfg)
        == plain_yearly_kid
    )
    assert (
        kid.for_document_number("B2B-2026-0042", issue_date=issue_date, config=aar_cfg)
        == plain_yearly_kid
    )
    assert (
        kid.for_document_number("INV2026-0042", issue_date=issue_date, config=aar_cfg)
        == plain_yearly_kid
    )

    dato_cfg = kid.KidConfig(kid_format="dato_faktura", kid_length=None, modulus="mod10")
    assert kid.for_document_number(
        "B2B-1001", issue_date=issue_date, config=dato_cfg
    ) == kid.for_document_number("1001", issue_date=issue_date, config=dato_cfg)


# --- End-to-end API tests -------------------------------------------------------------


def test_default_empty_prefix_backwards_compatibility(client: TestClient) -> None:
    """New companies default to empty prefix and keep backwards-compatible numbering."""
    company = signed_in_company(client)
    cid = company["id"]

    initial = client.get(f"/api/v1/companies/{cid}/faktura/nummerserie")
    assert initial.status_code == 200, initial.text
    body = initial.json()
    year = body["current_year"]
    assert body["prefix"] == ""
    assert body["can_change_prefix"] is True
    assert body["next_document_number"] == f"{year}-0001"

    # Setting and then clearing prefix before issuing any invoice is allowed.
    set_resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"prefix": "inv-"},
    )
    assert set_resp.status_code == 200, set_resp.text
    assert set_resp.json()["prefix"] == "INV-"
    assert set_resp.json()["next_document_number"] == f"INV-{year}-0001"

    clear_resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"prefix": "   "},
    )
    assert clear_resp.status_code == 200, clear_resp.text
    assert clear_resp.json()["prefix"] == ""
    assert clear_resp.json()["next_document_number"] == f"{year}-0001"

    issued = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert issued["document_number"] == f"{year}-0001"


def test_year_sequence_with_custom_prefix_and_bounds(client: TestClient) -> None:
    """Setting INV- on year_sequence numbers INV-YYYY-0001, INV-YYYY-0002 and enforces bounds."""
    company = signed_in_company(client)
    cid = company["id"]

    updated = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence", "prefix": "  inv-  "},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    year = body["current_year"]
    assert body["prefix"] == "INV-"
    assert body["can_change_prefix"] is True
    assert body["next_document_number"] == f"INV-{year}-0001"
    assert body["next_payment_reference"].isdigit()
    assert kid.is_valid(body["next_payment_reference"])

    # GET .../neste-nummer agrees with the prefixed preview.
    preview = client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer").json()
    assert preview["document_number"] == f"INV-{year}-0001"
    assert preview["payment_reference"].isdigit()

    first = issue(client, cid, create_draft(client, cid)["id"]).json()
    second = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert first["document_number"] == f"INV-{year}-0001"
    assert second["document_number"] == f"INV-{year}-0002"

    after = client.get(f"/api/v1/companies/{cid}/faktura/nummerserie").json()
    assert after["prefix"] == "INV-"
    assert after["can_change_prefix"] is False
    assert after["highest_issued_number"] == 2
    assert after["year_highest_issued"] == 2
    assert after["minimum_next_number"] == 3
    assert after["next_document_number"] == f"INV-{year}-0003"
    assert after["issued_count"] == 2

    # Advancing forward while keeping the same prefix (omitted or re-sent) still works.
    adv = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence", "prefix": "inv-", "next_number": 10},
    )
    assert adv.status_code == 200, adv.text
    assert adv.json()["next_document_number"] == f"INV-{year}-0010"

    # Moving backwards fails with 409 referencing the prefixed minimum number.
    back = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence", "next_number": 2},
    )
    assert back.status_code == 409
    assert back.json()["code"] == "number_series_conflict"
    assert f"INV-{year}-0010" in back.json()["detail"]


def test_sequential_with_custom_prefix(client: TestClient) -> None:
    """Setting FAK- on sequential starting at 1001 produces FAK-1001, FAK-1002."""
    company = signed_in_company(client)
    cid = company["id"]

    updated = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "sequential", "prefix": "FAK-", "next_number": 1001},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["number_format"] == "sequential"
    assert body["prefix"] == "FAK-"
    assert body["next_document_number"] == "FAK-1001"

    first = issue(client, cid, create_draft(client, cid)["id"]).json()
    second = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert first["document_number"] == "FAK-1001"
    assert second["document_number"] == "FAK-1002"

    status_after = client.get(f"/api/v1/companies/{cid}/faktura/nummerserie").json()
    assert status_after["prefix"] == "FAK-"
    assert status_after["can_change_prefix"] is False
    assert status_after["highest_issued_number"] == 1002
    assert status_after["sequential_highest_issued"] == 1002
    assert status_after["sequential_minimum_next_number"] == 1003
    assert status_after["next_document_number"] == "FAK-1003"


@pytest.mark.parametrize(
    "bad_prefix",
    [
        "123",
        "123-",
        "2026-",
        "ABCDEFGHI",
        "ABCDEFGHI-",
        "VERYLONGPREFIX-",
        "INV_",
        "INV/",
        "INV!",
        "IN V-",
        "FÅK-",
        "ØK-",
        "INV--",
        "IN-V",
        "-INV",
        "-",
        "TEST-",
        "test-",
    ],
)
def test_rejects_invalid_and_reserved_prefixes(client: TestClient, bad_prefix: str) -> None:
    """Invalid syntax, too-long values, digit-only values, and reserved TEST- return 422."""
    company = signed_in_company(client)
    cid = company["id"]

    resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"prefix": bad_prefix},
    )
    assert resp.status_code == 422, (bad_prefix, resp.text)
    assert resp.json()["code"] == "invalid_number_series"


def test_blocks_mid_series_prefix_change_after_issuing_invoice(client: TestClient) -> None:
    """Once any invoice is issued, changing prefix is refused with 409 (§ 5-1-3)."""
    # Case 1: started with empty prefix, then tries to add INV- after issuing.
    company_a = signed_in_company(client)
    cid_a = company_a["id"]
    issue(client, cid_a, create_draft(client, cid_a)["id"])

    add_prefix = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid_a}/faktura/nummerserie",
        json={"prefix": "INV-"},
    )
    assert add_prefix.status_code == 409, add_prefix.text
    assert add_prefix.json()["code"] == "number_series_conflict"
    assert "5-1-3" in add_prefix.json()["detail"]

    # Case 2: started with INV-, then tries to change to FAK- or clear to "" after issuing.
    company_b = make_company(
        client,
        company_a["organization_id"],
        orgnr=CUSTOMER_ORGNR,
        name="Prefiks B AS",
    )
    cid_b = company_b["id"]
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid_b}/faktura/nummerserie",
            json={"prefix": "INV-"},
        ).status_code
        == 200
    )
    issue(client, cid_b, create_draft(client, cid_b)["id"])

    change_to_other = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid_b}/faktura/nummerserie",
        json={"prefix": "FAK-"},
    )
    assert change_to_other.status_code == 409
    assert change_to_other.json()["code"] == "number_series_conflict"

    clear_after = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid_b}/faktura/nummerserie",
        json={"prefix": ""},
    )
    assert clear_after.status_code == 409
    assert clear_after.json()["code"] == "number_series_conflict"

    # Keeping the same prefix while adjusting other settings still succeeds.
    keep_same = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid_b}/faktura/nummerserie",
        json={"prefix": "INV-", "sequence_digits": 5},
    )
    assert keep_same.status_code == 200, keep_same.text
    assert keep_same.json()["prefix"] == "INV-"
    assert keep_same.json()["year_digits"] == 5


def test_prefixed_invoice_renders_cleanly_in_pdf_ehf_and_kid(client: TestClient) -> None:
    """Issued prefixed invoices & credit notes produce valid PDF, EHF <cbc:ID>, and numeric KID."""
    company = signed_in_company(client)
    cid = company["id"]
    enable_ocr(client, company)
    bank_id = company["bank_accounts"][0]["id"]
    # Use aar_faktura fixed 10 digits to exercise pattern-based KID parsing with a prefix.
    ocr_cfg = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_id}",
        json={"ocr_enabled": True, "ocr_kid_format": "aar_faktura", "ocr_kid_length": 10},
    )
    assert ocr_cfg.status_code == 200, ocr_cfg.text

    set_prefix = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence", "prefix": "INV-"},
    )
    assert set_prefix.status_code == 200, set_prefix.text
    year = set_prefix.json()["current_year"]

    issued_resp = issue(client, cid, create_draft(client, cid)["id"])
    assert issued_resp.status_code == 201, issued_resp.text
    issued = issued_resp.json()
    expected_no = f"INV-{year}-0001"
    assert issued["document_number"] == expected_no
    assert issued["payment_reference"] is not None
    assert issued["payment_reference"].isascii() and issued["payment_reference"].isdigit()
    assert len(issued["payment_reference"]) == 10
    assert issued["payment_reference"].startswith(f"{year}00001")
    assert kid.is_valid_for_modulus(issued["payment_reference"], "mod10")

    # PDF contains the prefixed invoice number and safe ASCII filename.
    pdf_resp = client.get(f"/api/v1/companies/{cid}/faktura/{issued['id']}/pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert f"faktura-{expected_no}.pdf" in pdf_resp.headers["content-disposition"]
    assert expected_no.encode("ascii") in pdf_resp.content

    # EHF Peppol BIS Billing 3.0 XML carries prefixed <cbc:ID> and numeric <cbc:PaymentID>.
    xml_parser = etree.XMLParser(resolve_entities=False, no_network=True)
    ehf_resp = client.get(f"/api/v1/companies/{cid}/faktura/{issued['id']}/ehf")
    assert ehf_resp.status_code == 200
    root = etree.fromstring(ehf_resp.content, xml_parser)
    ns = {"cbc": ehf.CBC, "cac": ehf.CAC}
    doc_id = root.findtext("cbc:ID", namespaces=ns)
    payment_id = root.findtext("cac:PaymentMeans/cbc:PaymentID", namespaces=ns)
    assert doc_id == expected_no
    assert payment_id == issued["payment_reference"]

    # Credit note continues the prefixed series and references the prefixed invoice in EHF.
    credit_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/kreditnota",
        json={},
    )
    assert credit_resp.status_code == 201, credit_resp.text
    credit = credit_resp.json()
    expected_credit_no = f"INV-{year}-0002"
    assert credit["document_number"] == expected_credit_no

    credit_ehf = client.get(f"/api/v1/companies/{cid}/faktura/{credit['id']}/ehf")
    assert credit_ehf.status_code == 200
    credit_root = etree.fromstring(credit_ehf.content, xml_parser)
    assert credit_root.findtext("cbc:ID", namespaces=ns) == expected_credit_no
    assert (
        credit_root.findtext(
            "cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID", namespaces=ns
        )
        == expected_no
    )


def test_prefix_cross_company_isolation_and_permissions(client: TestClient) -> None:
    """Each company owns its own prefix independently; other tenants get 404 and viewers 403."""
    owner_session = register(client, email="prefix-owner@example.com")
    org_id = owner_session["memberships"][0]["organization_id"]
    comp_a = make_company(client, org_id, orgnr="910000004", name="Selskap Alpha AS")
    comp_b = make_company(client, org_id, orgnr=CUSTOMER_ORGNR, name="Selskap Beta AS")

    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{comp_a['id']}/faktura/nummerserie",
            json={"prefix": "ALPHA-"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{comp_b['id']}/faktura/nummerserie",
            json={"number_format": "sequential", "prefix": "BETA-", "next_number": 500},
        ).status_code
        == 200
    )

    series_a = client.get(f"/api/v1/companies/{comp_a['id']}/faktura/nummerserie").json()
    series_b = client.get(f"/api/v1/companies/{comp_b['id']}/faktura/nummerserie").json()
    assert series_a["prefix"] == "ALPHA-"
    assert series_b["prefix"] == "BETA-"

    inv_a = issue(client, comp_a["id"], create_draft(client, comp_a["id"])["id"]).json()
    inv_b = issue(client, comp_b["id"], create_draft(client, comp_b["id"])["id"]).json()
    assert inv_a["document_number"] == f"ALPHA-{series_a['current_year']}-0001"
    assert inv_b["document_number"] == "BETA-500"

    # A viewer can read prefix settings but cannot mutate them.
    join_company(client, comp_a["id"], email="prefix-viewer@example.com", role="viewer")
    viewer_get = client.get(f"/api/v1/companies/{comp_a['id']}/faktura/nummerserie")
    assert viewer_get.status_code == 200
    assert viewer_get.json()["prefix"] == "ALPHA-"
    viewer_put = write(
        client,
        "PUT",
        f"/api/v1/companies/{comp_a['id']}/faktura/nummerserie",
        json={"prefix": "HACK-"},
    )
    assert viewer_put.status_code == 403

    # An unrelated user in another account receives 404 (not 403) on both GET and PUT.
    register(client, email="prefix-stranger@example.com")
    assert client.get(f"/api/v1/companies/{comp_a['id']}/faktura/nummerserie").status_code == 404
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{comp_a['id']}/faktura/nummerserie",
            json={"prefix": "OTHER-"},
        ).status_code
        == 404
    )
