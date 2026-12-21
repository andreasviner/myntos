"""Booking engine tests for canonical commerce events (multi-VAT, Rule 12, auto-post)."""

from __future__ import annotations

import hashlib
import hmac
import json
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import register, write

ORGNR = "910000004"


def _create_company(
    client: TestClient,
    *,
    vat_registered: bool = True,
    orgnr: str = ORGNR,
    email: str = "eier@nettbutikk.no",
) -> dict[str, Any]:
    session = register(client, email=email, organization_name="Nettbutikk Konto")
    org_id = session["memberships"][0]["organization_id"]
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "Nordlys Nettbutikk AS",
            "first_financial_year": 2026,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": vat_registered,
            "organisation_form": "AS",
            "bank_account": "15062033158",
        },
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


def _create_webhook_conn(
    client: TestClient,
    company_id: int,
    *,
    default_tax_code: str | None = None,
    auto_post: bool = False,
    use_clearing_account: bool = True,
) -> tuple[dict[str, Any], str]:
    config: dict[str, Any] = {"use_clearing_account": use_clearing_account}
    if default_tax_code is not None:
        config["default_tax_code"] = default_tax_code
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/koblinger",
        json={
            "provider": "generic_webhook",
            "display_name": "Kasse 1",
            "config": config,
            "auto_post": auto_post,
            "verify_connection": False,
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return body["connection"], body["webhook_secret"]


def _send_webhook(
    client: TestClient,
    public_id: str,
    secret: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    res = client.post(
        f"/api/v1/webhooks/koblinger/{public_id}",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Myntos-Signature": f"sha256={sig}",
        },
    )
    assert res.status_code == 200, res.text
    return dict(res.json())


def test_multi_vat_daily_sales_with_gift_card_fees_and_payments_books_balanced(
    client: TestClient,
) -> None:
    company = _create_company(client, vat_registered=True)
    cid = company["id"]
    conn, secret = _create_webhook_conn(client, cid, use_clearing_account=True)

    # 1250 kr @ 25% (1000 net + 250 VAT), 230 kr @ 15% (200 net + 30 VAT),
    # 500 kr gift card -> 1980 gross.
    # Fees 30 kr (VAT-free 7770), cash 450 (1900), card 1500 (1580) -> DR/CR 1980.
    hook = _send_webhook(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "z-2026-04-15",
            "event_kind": "daily_sales",
            "event_date": "2026-04-15",
            "reference": "Z-100",
            "description": "Dagsoppgjør Kasse 1",
            "currency": "NOK",
            "sales_lines": [
                {"vat_rate_pct": "25", "gross_amount": "1250.00", "description": "Varer 25 %"},
                {"vat_rate_pct": "15", "gross_amount": "230.00", "description": "Mat 15 %"},
                {
                    "category": "gift_card",
                    "gross_amount": "500.00",
                    "description": "Solgt gavekort",
                },
            ],
            "fee_lines": [{"amount": "30.00", "description": "Terminalgebyr"}],
            "payment_lines": [
                {"method": "kontant", "amount": "450.00"},
                {"method": "bankkort", "amount": "1500.00"},
            ],
        },
    )
    assert hook["created_count"] == 1
    ev_id = hook["event_ids"][0]

    # Duplicate webhook is idempotently skipped
    dup = _send_webhook(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "z-2026-04-15",
            "event_kind": "daily_sales",
            "event_date": "2026-04-15",
            "reference": "Z-100",
            "currency": "NOK",
            "sales_lines": [{"tax_code": "3", "gross_amount": "1250.00"}],
            "payment_lines": [{"method": "kontant", "amount": "1250.00"}],
        },
    )
    assert dup["created_count"] == 0
    assert dup["duplicate_count"] == 1

    # Preview
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/{ev_id}/forhandsvis",
        json={},
    )
    assert prev.status_code == 200, prev.text
    p = prev.json()
    assert p["can_book"] is True
    assert Decimal(p["total_debit"]) == Decimal(p["total_credit"]) == Decimal("1980.00")

    # Verify fee on 7770 has tax_code "0" and gift card lands on 2900
    fee_line = next(ln for ln in p["lines"] if ln["account_number"] == "7770")
    assert fee_line["tax_code"] == "0"
    assert Decimal(fee_line["debit"]) == Decimal("30.00")
    assert any(
        ln["account_number"] == "2900" and Decimal(ln["credit"]) == Decimal("500.00")
        for ln in p["lines"]
    )
    vat_total = sum(
        (Decimal(ln["credit"]) for ln in p["lines"] if ln["account_number"] == "2700"),
        start=Decimal("0.00"),
    )
    assert vat_total == Decimal("280.00")

    # Book
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/{ev_id}/bokfor",
        json={},
    )
    assert booked.status_code == 201, booked.text
    b = booked.json()
    assert b["journal_id"] == "BILAG"
    assert Decimal(b["total_debit"]) == Decimal("1980.00")

    # Second booking attempt is refused (already booked)
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/{ev_id}/bokfor",
        json={},
    )
    assert again.status_code == 409
    assert again.json()["code"] == "connector_event_already_booked"


def test_rule12_ambiguous_zero_vat_on_vat_company_requires_explicit_confirmation(
    client: TestClient,
) -> None:
    company = _create_company(client, vat_registered=True, email="rule12@nettbutikk.no")
    cid = company["id"]
    conn, secret = _create_webhook_conn(client, cid, default_tax_code=None, auto_post=True)

    # Provider sends 0% VAT on a VAT-registered company -> MUST NOT silently book as 25% or 5!
    hook = _send_webhook(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "zero-vat-1",
            "event_kind": "settlement",
            "event_date": "2026-04-16",
            "reference": "SETT-ZERO-1",
            "currency": "NOK",
            "sales_lines": [{"vat_rate_pct": "0", "gross_amount": "1000.00"}],
            "fees": "20.00",
            "net_amount": "980.00",
        },
    )
    assert hook["auto_booked_count"] == 0
    assert hook["needs_review_count"] == 1
    ev_id = hook["event_ids"][0]

    # Booking without explicit VAT code override must be blocked
    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/{ev_id}/bokfor",
        json={},
    )
    assert blocked.status_code == 400
    assert blocked.json()["code"] == "connector_event_needs_review"

    # Preview confirms needs_review on line 0
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/{ev_id}/forhandsvis",
        json={},
    )
    assert prev.status_code == 200
    assert prev.json()["can_book"] is False
    assert prev.json()["sale_lines"][0]["needs_review"] is True

    # User explicitly confirms export VAT code "52" -> books cleanly with 0 kr VAT on 3100
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/{ev_id}/bokfor",
        json={"tax_code_overrides": {"0": "52"}},
    )
    assert booked.status_code == 201, booked.text
    sales_line = next(ln for ln in booked.json()["lines"] if ln["account_number"] == "3100")
    assert sales_line["tax_code"] == "52"
    assert Decimal(sales_line["credit"]) == Decimal("1000.00")


def test_opt_in_auto_post_books_clean_event_and_holds_non_nok_or_locked_period(
    client: TestClient,
) -> None:
    company = _create_company(client, vat_registered=True, email="autopost@nettbutikk.no")
    cid = company["id"]
    conn, secret = _create_webhook_conn(client, cid, default_tax_code="3", auto_post=True)

    # 1. Clean NOK event with explicit 25% VAT auto-books immediately
    clean = _send_webhook(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "auto-clean-1",
            "event_kind": "settlement",
            "event_date": "2026-04-17",
            "reference": "AUTO-1",
            "currency": "NOK",
            "sales_lines": [{"tax_code": "3", "gross_amount": "1250.00"}],
            "fees": "25.00",
            "net_amount": "1225.00",
        },
    )
    assert clean["auto_booked_count"] == 1
    assert clean["needs_review_count"] == 0

    ev = client.get(f"/api/v1/companies/{cid}/koblinger/hendelser/{clean['event_ids'][0]}").json()
    assert ev["status"] == "booked"
    assert ev["auto_booked"] is True
    assert ev["booked_voucher_no"] is not None

    # 2. Non-NOK event is held for review even with auto_post=True
    eur = _send_webhook(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "auto-eur-1",
            "event_kind": "settlement",
            "event_date": "2026-04-17",
            "reference": "AUTO-EUR",
            "currency": "EUR",
            "sales_lines": [{"tax_code": "52", "gross_amount": "100.00"}],
            "fees": "2.00",
            "net_amount": "98.00",
        },
    )
    assert eur["auto_booked_count"] == 0
    assert eur["needs_review_count"] == 1


def test_net_refund_settlement_flips_debit_credit_cleanly(client: TestClient) -> None:
    company = _create_company(client, vat_registered=True, email="refund@nettbutikk.no")
    cid = company["id"]
    conn, secret = _create_webhook_conn(client, cid, default_tax_code="3")

    hook = _send_webhook(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "refund-day-1",
            "event_kind": "settlement",
            "event_date": "2026-04-18",
            "reference": "REF-1",
            "currency": "NOK",
            "sales_lines": [{"tax_code": "3", "gross_amount": "-625.00"}],
            "fees": "10.00",
            "net_amount": "-635.00",
        },
    )
    ev_id = hook["event_ids"][0]
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/{ev_id}/bokfor",
        json={},
    )
    assert booked.status_code == 201, booked.text
    b = booked.json()
    assert Decimal(b["total_debit"]) == Decimal(b["total_credit"]) == Decimal("635.00")
    assert any(
        ln["account_number"] == "3000" and Decimal(ln["debit"]) == Decimal("500.00")
        for ln in b["lines"]
    )
    assert any(
        ln["account_number"] == "2700" and Decimal(ln["debit"]) == Decimal("125.00")
        for ln in b["lines"]
    )
    assert any(
        ln["account_number"] == "1580" and Decimal(ln["credit"]) == Decimal("635.00")
        for ln in b["lines"]
    )


def test_non_vat_company_and_vat_registered_from_boundary_respects_rule12(
    client: TestClient,
) -> None:
    """Non-VAT periods must NEVER silently coerce 25% VAT into 0%, while 0% books cleanly."""
    company = _create_company(client, vat_registered=False, email="nonvat@nettbutikk.no")
    cid = company["id"]
    conn, secret = _create_webhook_conn(client, cid, auto_post=True)

    # 1. Non-VAT company receives 25% VAT from webshop -> MUST be held, never rewritten to 0%
    conflict = _send_webhook(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "nonvat-conflict-25",
            "event_kind": "daily_sales",
            "event_date": "2026-04-15",
            "reference": "NV-25",
            "currency": "NOK",
            "sales_lines": [{"vat_rate_pct": "25", "gross_amount": "1250.00"}],
            "payment_lines": [{"method": "bankkort", "amount": "1250.00"}],
        },
    )
    assert conflict["auto_booked_count"] == 0
    assert conflict["needs_review_count"] == 1
    conflict_id = conflict["event_ids"][0]
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/{conflict_id}/bokfor",
        json={},
    )
    assert refused.status_code == 400
    assert refused.json()["code"] == "connector_event_needs_review"

    # 2. Non-VAT company receives 0% VAT -> auto-books cleanly to 3100 code "0"
    clean_zero = _send_webhook(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "nonvat-clean-0",
            "event_kind": "daily_sales",
            "event_date": "2026-04-16",
            "reference": "NV-0",
            "currency": "NOK",
            "sales_lines": [{"vat_rate_pct": "0", "gross_amount": "800.00"}],
            "payment_lines": [{"method": "bankkort", "amount": "800.00"}],
        },
    )
    assert clean_zero["auto_booked_count"] == 1
    ev_zero = client.get(
        f"/api/v1/companies/{cid}/koblinger/hendelser/{clean_zero['event_ids'][0]}"
    ).json()
    assert ev_zero["status"] == "booked"

    # 3. Register company for VAT starting 2026-06-01 (vat_registered_from boundary)
    upd = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}",
        json={"vat_registered": True, "vat_registered_from": "2026-06-01"},
    )
    assert upd.status_code == 200, upd.text

    # Before 2026-06-01: 25% VAT is still refused on event_date 2026-05-10
    pre_reg = _send_webhook(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "pre-reg-25",
            "event_kind": "daily_sales",
            "event_date": "2026-05-10",
            "reference": "PRE-25",
            "currency": "NOK",
            "sales_lines": [{"vat_rate_pct": "25", "gross_amount": "1250.00"}],
            "payment_lines": [{"method": "bankkort", "amount": "1250.00"}],
        },
    )
    assert pre_reg["auto_booked_count"] == 0
    assert pre_reg["needs_review_count"] == 1

    # On/after 2026-06-01: 25% VAT auto-books cleanly to tax code "3"
    post_reg = _send_webhook(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "post-reg-25",
            "event_kind": "daily_sales",
            "event_date": "2026-06-15",
            "reference": "POST-25",
            "currency": "NOK",
            "sales_lines": [{"vat_rate_pct": "25", "gross_amount": "1250.00"}],
            "payment_lines": [{"method": "bankkort", "amount": "1250.00"}],
        },
    )
    assert post_reg["auto_booked_count"] == 1


def test_period_lock_blocks_auto_post_and_manual_booking(client: TestClient) -> None:
    company = _create_company(client, vat_registered=True, email="lock@nettbutikk.no")
    cid = company["id"]
    conn, secret = _create_webhook_conn(client, cid, default_tax_code="3", auto_post=True)

    # Lock April 2026
    locked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 4, "notat": "Avsluttet april"},
    )
    assert locked.status_code == 200, locked.text

    # Event dated inside locked month MUST NOT auto-post and MUST fail manual booking
    hook = _send_webhook(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "locked-april-1",
            "event_kind": "settlement",
            "event_date": "2026-04-20",
            "reference": "LCK-1",
            "currency": "NOK",
            "sales_lines": [{"tax_code": "3", "gross_amount": "1250.00"}],
            "fees": "25.00",
            "net_amount": "1225.00",
        },
    )
    assert hook["auto_booked_count"] == 0
    assert hook["needs_review_count"] == 1
    ev_id = hook["event_ids"][0]

    manual = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/{ev_id}/bokfor",
        json={},
    )
    assert manual.status_code == 400
    assert manual.json()["code"] == "connector_event_needs_review"


def test_rounding_variance_tolerance_and_large_imbalance_block(client: TestClient) -> None:
    company = _create_company(client, vat_registered=True, email="rounding@nettbutikk.no")
    cid = company["id"]
    conn, secret = _create_webhook_conn(client, cid, auto_post=False)

    # 1. Tiny 0.25 kr rounding difference (<= 0.50 kr) balances cleanly via 3900/7790 (VAT code 0)
    small = _send_webhook(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "round-small-1",
            "event_kind": "daily_sales",
            "event_date": "2026-04-21",
            "reference": "RND-OK",
            "currency": "NOK",
            "sales_lines": [{"tax_code": "3", "gross_amount": "1000.00"}],
            "payment_lines": [{"method": "bankkort", "amount": "1000.25"}],
        },
    )
    small_id = small["event_ids"][0]
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/{small_id}/bokfor",
        json={},
    )
    assert booked.status_code == 201, booked.text
    b = booked.json()
    assert Decimal(b["total_debit"]) == Decimal(b["total_credit"]) == Decimal("1000.25")
    round_line = next(ln for ln in b["lines"] if ln["account_number"] == "3900")
    assert round_line["tax_code"] == "0"
    assert Decimal(round_line["credit"]) == Decimal("0.25")

    # 2. Material 1.50 kr imbalance (> 0.50 kr) blocks booking and requires review
    big = _send_webhook(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "round-big-1",
            "event_kind": "daily_sales",
            "event_date": "2026-04-22",
            "reference": "RND-ERR",
            "currency": "NOK",
            "sales_lines": [{"tax_code": "3", "gross_amount": "1000.00"}],
            "payment_lines": [{"method": "bankkort", "amount": "1001.50"}],
        },
    )
    assert big["needs_review_count"] == 1
    big_id = big["event_ids"][0]
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/{big_id}/bokfor",
        json={},
    )
    assert refused.status_code == 400
    assert refused.json()["code"] == "connector_event_needs_review"


def test_booked_commerce_voucher_exports_clean_saft_financial_xml(client: TestClient) -> None:
    """Bokføringsloven § 13 / SAF-T v1.30: booked commerce vouchers export valid SAF-T XML."""
    company = _create_company(client, vat_registered=True, email="saft@nettbutikk.no")
    cid = company["id"]
    conn, secret = _create_webhook_conn(client, cid, use_clearing_account=True)

    hook = _send_webhook(
        client,
        conn["public_id"],
        secret,
        {
            "event_id": "saft-ev-1",
            "event_kind": "daily_sales",
            "event_date": "2026-04-25",
            "reference": "Z-SAFT-1",
            "description": "Zettle dagsoppgjør 25.04.2026",
            "currency": "NOK",
            "sales_lines": [
                {"vat_rate_pct": "25", "gross_amount": "1250.00"},
                {"vat_rate_pct": "15", "gross_amount": "230.00"},
            ],
            "fee_lines": [{"amount": "20.00", "description": "Kortgebyr"}],
            "payment_lines": [
                {"method": "kontant", "amount": "460.00"},
                {"method": "bankkort", "amount": "1000.00"},
            ],
        },
    )
    ev_id = hook["event_ids"][0]
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/{ev_id}/bokfor",
        json={},
    )
    assert booked.status_code == 201, booked.text

    check = client.get(f"/api/v1/companies/{cid}/saft/kontroll?aar=2026")
    assert check.status_code == 200, check.text
    assert check.json()["exportable"] is True

    xml_res = client.get(f"/api/v1/companies/{cid}/saft/fil?aar=2026")
    assert xml_res.status_code == 200, xml_res.text
    xml_text = xml_res.text
    assert "<AuditFile" in xml_text
    assert "Z-SAFT-1" in xml_text
    assert "7770" in xml_text
