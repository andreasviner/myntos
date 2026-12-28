"""Tests for payment-service settlements (Vipps/Stripe/Klarna) and daily cash Z-reports."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.domain.ledger.chart import OPPGJOR_ACCOUNTS, OPPGJOR_JOURNAL_ID
from myntos.domain.oppgjor.errors import UnsupportedSettlementFormatError
from myntos.domain.oppgjor.parsers import PaymentProvider, parse_settlement_csv
from myntos.saft import codes as saft_codes
from tests.conftest import agent_header, register, verify_latest_email, write

ORGNR = "910000004"


def _setup_company(
    client: TestClient,
    *,
    first_financial_year: int = 2026,
    vat_registered: bool = True,
    orgnr: str = ORGNR,
    name: str = "Kaffe og Kort AS",
    email: str = "eier@kaffekort.no",
) -> dict[str, Any]:
    session = register(client, email=email, organization_name=f"{name} konto")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": first_financial_year,
            "address_line": "Karl Johans gate 12",
            "postal_code": "0154",
            "city": "Oslo",
            "vat_registered": vat_registered,
            "organisation_form": "AS",
            "bank_account": "15062033158",
        },
    )
    assert created.status_code == 201, created.text
    body: dict[str, Any] = created.json()
    return body


def _invite_user(
    owner_client: TestClient,
    company_id: int,
    *,
    email: str,
    role: str,
) -> TestClient:
    invited = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={"email": email, "role": role},
    )
    assert invited.status_code == 201, invited.text
    token = invited.json()["invite_url"].split("token=", maxsplit=1)[1]
    other = TestClient(owner_client.app, base_url=str(owner_client.base_url))
    register(other, email=email)
    verify_latest_email(other, email=email)
    accepted = write(other, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert accepted.status_code == 200, accepted.text
    return other


# --- Chart and parser unit tests ----------------------------------------------


def test_oppgjor_on_demand_accounts_have_valid_saft_groupings() -> None:
    for spec in OPPGJOR_ACCOUNTS:
        assert spec.grouping_category is not None
        assert spec.grouping_code is not None
        assert (
            saft_codes.is_valid_grouping(2026, spec.grouping_category, spec.grouping_code) is True
        )


def test_parse_vipps_csv_with_utf8_bom_semicolon_and_norwegian_decimals() -> None:
    raw_csv = (
        "\ufeffOppgjørsdato;Oppgjørs-ID;Type;Beskrivelse;Beløp;Gebyr;Netto;Valuta\n"
        "14.01.2026;VIPPS-2026-014;Sale;Ordre #101;1 250,00;21,88;1 228,12;NOK\n"
        "14.01.2026;VIPPS-2026-014;Salg;Ordre #102;1 250,00;21,87;1 228,13;NOK\n"
        "14.01.2026;VIPPS-2026-014;Refund;Retur #101;-250,00;0,00;-250,00;NOK\n"
        "14.01.2026;VIPPS-2026-014;Gebyr;Månedsgebyr;-11,75;0,00;-11,75;NOK\n"
    ).encode("utf-8")

    parsed = parse_settlement_csv(raw_csv, provider="auto", filename="vipps_jan.csv")
    assert parsed.provider == PaymentProvider.VIPPS
    assert parsed.settlement_reference == "VIPPS-2026-014"
    assert parsed.settlement_date == date(2026, 1, 14)
    assert parsed.currency == "NOK"
    assert parsed.gross_sales == Decimal("2500.00")
    assert parsed.refunds == Decimal("250.00")
    assert parsed.fees == Decimal("55.50")
    assert parsed.net_payout == Decimal("2194.50")
    assert parsed.discrepancy == Decimal("0.00")
    assert parsed.transaction_count == 4
    assert parsed.warnings == ()


def test_parse_stripe_csv_auto_detect_with_payout_cross_check() -> None:
    raw_csv = (
        b"id,created,available_on,type,amount,fee,net,currency,description\n"
        b"txn_1,2026-02-10 10:15:00,2026-02-12,charge,1000.00,26.00,974.00,nok,Web order 1\n"
        b"txn_2,2026-02-10 11:00:00,2026-02-12,charge,500.00,14.50,485.50,nok,Web order 2\n"
        b"txn_3,2026-02-11 09:00:00,2026-02-12,refund,-250.00,0.00,-250.00,nok,Partial refund\n"
        b"txn_4,2026-02-11 12:00:00,2026-02-12,stripe_fee,-10.00,0.00,-10.00,nok,Radar fee\n"
        b"po_1,2026-02-12 06:00:00,2026-02-12,payout,-1199.50,0.00,-1199.50,nok,STRIPE PAYOUT\n"
    )

    parsed = parse_settlement_csv(raw_csv, provider="auto", filename="stripe_balance.csv")
    assert parsed.provider == PaymentProvider.STRIPE
    assert parsed.settlement_date == date(2026, 2, 12)
    assert parsed.currency == "NOK"
    assert parsed.gross_sales == Decimal("1500.00")
    assert parsed.refunds == Decimal("250.00")
    assert parsed.fees == Decimal("50.50")
    assert parsed.net_payout == Decimal("1199.50")
    assert parsed.reported_net_payout == Decimal("1199.50")
    assert parsed.discrepancy == Decimal("0.00")
    assert parsed.transaction_count == 4


def test_parse_stripe_itemized_fee_row_with_both_gross_and_fee() -> None:
    """Stripe itemized Billing usage fee rows populate both gross and fee (net = gross - fee)."""
    raw_csv = (
        b"balance_transaction_id,created_utc,available_on_utc,currency,gross,fee,net,"
        b"reporting_category,description\n"
        b"txn_1,2026-03-01 10:00:00,2026-03-03 00:00:00,nok,1000.00,26.00,974.00,"
        b"charge,Subscription invoice\n"
        b"txn_2,2026-03-02 00:00:00,2026-03-03 00:00:00,nok,-2.94,0.76,-3.70,"
        b"fee,Billing - Usage Fee\n"
    )

    parsed = parse_settlement_csv(raw_csv, provider="auto", filename="stripe_itemized.csv")
    assert parsed.provider == PaymentProvider.STRIPE
    assert parsed.settlement_date == date(2026, 3, 3)
    assert parsed.gross_sales == Decimal("1000.00")
    assert parsed.refunds == Decimal("0.00")
    # 26.00 charge fee + (2.94 + 0.76) Billing usage fee = 29.70
    assert parsed.fees == Decimal("29.70")
    assert parsed.net_payout == Decimal("970.30")
    assert parsed.reported_net_payout == Decimal("970.30")
    assert parsed.discrepancy == Decimal("0.00")
    assert parsed.warnings == ()
    assert parsed.rows[1].fee_amount == Decimal("3.70")
    assert parsed.rows[1].net_amount == Decimal("-3.70")


def test_parse_standalone_fee_row_rebates_corruption_and_duplicate_columns() -> None:
    # 1. Stripe fee credit/rebate (positive gross + negative fee -> positive net) reduces fees.
    rebate_csv = (
        b"balance_transaction_id,available_on,currency,gross,fee,net,reporting_category,description\n"
        b"txn_1,2026-03-05,nok,1000.00,30.00,970.00,charge,Order\n"
        b"txn_2,2026-03-05,nok,-2.94,-0.76,-2.18,fee,Partial fee rebate\n"
        b"txn_3,2026-03-05,nok,2.94,-0.76,3.70,fee,Billing - Usage Fee Credit\n"
    )
    rebated = parse_settlement_csv(rebate_csv, provider="auto")
    # 30.00 + 2.18 - 3.70 = 28.48; net = 970.00 - 2.18 + 3.70 = 971.52
    assert rebated.fees == Decimal("28.48")
    assert rebated.net_payout == Decimal("971.52")
    assert rebated.reported_net_payout == Decimal("971.52")
    assert rebated.discrepancy == Decimal("0.00")
    assert rebated.warnings == ()

    # 2. Corrupted net on a Stripe fee row still surfaces a discrepancy warning.
    corrupt_csv = (
        b"balance_transaction_id,available_on,currency,gross,fee,net,reporting_category,description\n"
        b"txn_1,2026-03-05,nok,-2.94,0.76,-5.00,fee,Billing - Usage Fee\n"
    )
    corrupt = parse_settlement_csv(corrupt_csv, provider="stripe")
    assert corrupt.fees == Decimal("3.70")
    assert corrupt.net_payout == Decimal("-3.70")
    assert corrupt.reported_net_payout == Decimal("-5.00")
    assert corrupt.discrepancy == Decimal("-1.30")
    assert any("Avvik" in w for w in corrupt.warnings)

    # 3. Non-Stripe standalone fee row with both columns: additive vs duplicated confirmed by net.
    vipps_additive = (
        b"SettlementDate,SettlementId,TransactionType,Amount,Fee,NetAmount,Currency\n"
        b"2026-03-06,V-ADD,Sale,100.00,2.00,98.00,NOK\n"
        b"2026-03-06,V-ADD,Fee,-2.94,0.76,-3.70,NOK\n"
    )
    parsed_add = parse_settlement_csv(vipps_additive, provider="vipps")
    assert parsed_add.fees == Decimal("5.70")
    assert parsed_add.discrepancy == Decimal("0.00")

    vipps_duplicate = (
        b"SettlementDate,SettlementId,TransactionType,Amount,Fee,NetAmount,Currency\n"
        b"2026-03-06,V-DUP,Sale,100.00,2.00,98.00,NOK\n"
        b"2026-03-06,V-DUP,Fee,-10.00,10.00,-10.00,NOK\n"
    )
    parsed_dup = parse_settlement_csv(vipps_duplicate, provider="vipps")
    assert parsed_dup.fees == Decimal("12.00")
    assert parsed_dup.discrepancy == Decimal("0.00")


def test_stripe_itemized_usage_fee_preview_and_booking_posts_full_7770(client: TestClient) -> None:
    company = _setup_company(client, email="stripe-billing@kaffekort.no")
    cid = company["id"]

    stripe_csv = (
        b"balance_transaction_id,available_on,currency,gross,fee,net,reporting_category,description\n"
        b"txn_1,2026-03-03,nok,1000.00,26.00,974.00,charge,Subscription\n"
        b"txn_2,2026-03-03,nok,-2.94,0.76,-3.70,fee,Billing - Usage Fee\n"
    )
    les = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/les",
        files={"file": ("stripe_itemized.csv", stripe_csv, "text/csv")},
        data={"provider": "auto", "tax_code": "3"},
    )
    assert les.status_code == 200, les.text
    parsed = les.json()["parsed"]
    assert parsed["fees"] == "29.70"
    assert parsed["net_payout"] == "970.30"
    assert parsed["discrepancy"] == "0.00"
    assert parsed["warnings"] == []

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor",
        json={
            "provider": parsed["provider"],
            "settlement_reference": parsed["settlement_reference"],
            "settlement_date": parsed["settlement_date"],
            "gross_sales": parsed["gross_sales"],
            "refunds": parsed["refunds"],
            "fees": parsed["fees"],
            "tax_code": "3",
        },
    )
    assert booked.status_code == 201, booked.text
    by_acc = {line["account_number"]: line for line in booked.json()["lines"]}
    assert by_acc["7770"]["debit"] == "29.70"
    assert by_acc["1920"]["debit"] == "970.30"


def test_parse_klarna_csv_auto_detect() -> None:
    raw_csv = (
        b"sale_date;payout_date;settlement_id;type;amount;merchant_fee;currency;order_id\n"
        b"2026-01-18;2026-01-20;KL-991;SALE;2000,00;59,80;NOK;ORD-1\n"
        b"2026-01-19;2026-01-20;KL-991;RETURN;-500,00;0,00;NOK;ORD-2\n"
        b"2026-01-20;2026-01-20;KL-991;FEE;0,00;15,20;NOK;KL-FEE\n"
    )

    parsed = parse_settlement_csv(raw_csv, provider="auto", filename="klarna_settlement.csv")
    assert parsed.provider == PaymentProvider.KLARNA
    assert parsed.settlement_reference == "KL-991"
    assert parsed.settlement_date == date(2026, 1, 20)
    assert parsed.gross_sales == Decimal("2000.00")
    assert parsed.refunds == Decimal("500.00")
    assert parsed.fees == Decimal("75.00")
    assert parsed.net_payout == Decimal("1425.00")
    assert parsed.discrepancy == Decimal("0.00")


def test_parse_settlement_csv_flags_discrepancy_and_rejects_bad_or_non_nok() -> None:
    discrepant_vipps = (
        b"SettlementDate,SettlementId,TransactionType,Amount,Fee,NetAmount,Currency\n"
        b"2026-01-15,V-1,Sale,1000.00,20.00,975.00,NOK\n"
    )
    parsed = parse_settlement_csv(discrepant_vipps, provider="vipps")
    assert parsed.net_payout == Decimal("980.00")
    assert parsed.reported_net_payout == Decimal("975.00")
    assert parsed.discrepancy == Decimal("-5.00")
    assert len(parsed.warnings) >= 1

    eur_stripe = (
        b"created,available_on,type,amount,fee,net,currency\n"
        b"2026-01-15,2026-01-16,charge,100.00,3.00,97.00,eur\n"
    )
    with pytest.raises(UnsupportedSettlementFormatError):
        parse_settlement_csv(eur_stripe, provider="stripe")

    with pytest.raises(UnsupportedSettlementFormatError):
        parse_settlement_csv(b"foo,bar\n1,2\n", provider="auto")

    with pytest.raises(UnsupportedSettlementFormatError):
        parse_settlement_csv(b"", provider="auto")


# --- Daily cash Z-report (dagsoppgjør) end-to-end tests -----------------------


def test_z_report_multi_vat_multi_payment_mva_melding_and_saft(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]

    payload = {
        "settlement_date": "2026-01-20",
        "z_number": "Z-0042",
        "description": "Dagsoppgjør kasse 1",
        "sales_lines": [
            {"tax_code": "3", "gross_amount": "12500.00"},  # 10 000 net + 2 500 mva
            {"tax_code": "31", "gross_amount": "2300.00"},  # 2 000 net + 300 mva
            {"tax_code": "33", "gross_amount": "1120.00"},  # 1 000 net + 120 mva
            {"tax_code": "5", "gross_amount": "500.00"},  # 500 fritatt
            {"tax_code": "6", "gross_amount": "250.00"},  # 250 unntatt
        ],
        "payment_lines": [
            {"method": "kontant", "amount": "2670.00"},  # 1900
            {"method": "bankkort", "amount": "9000.00", "account_number": "1580"},
            {"method": "vipps", "amount": "4500.00", "account_number": "1920"},
            {"method": "gavekort", "amount": "500.00"},  # 2900
        ],
    }

    # 1. Preview stores nothing and accurately predicts auto-created accounts.
    preview_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor/forhandsvis",
        json=payload,
    )
    assert preview_res.status_code == 200, preview_res.text
    preview = preview_res.json()
    assert preview["company_id"] == cid
    assert preview["total_sales_gross"] == "16670.00"
    assert preview["total_sales_net"] == "13750.00"
    assert preview["total_vat"] == "2920.00"
    assert preview["total_payments"] == "16670.00"
    assert preview["variance"] == "0.00"
    assert preview["variance_account"] is None
    assert preview["total_debit"] == "16670.00"
    assert preview["total_credit"] == "16670.00"
    assert preview["is_balanced"] is True
    assert set(preview["will_create_accounts"]) >= {"1580", "2900"}

    # Confirm preview created zero vouchers.
    assert client.get(f"/api/v1/companies/{cid}/bilag?aar=2026").json()["vouchers"] == []

    # 2. Book the Z-report into journal BILAG.
    booked_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor",
        json=payload,
    )
    assert booked_res.status_code == 201, booked_res.text
    booked = booked_res.json()
    assert booked["company_id"] == cid
    assert booked["journal_id"] == OPPGJOR_JOURNAL_ID
    assert booked["voucher_type"] == "dagsoppgjor"
    assert booked["source_document_id"] == "Z-0042"
    assert booked["total_debit"] == "16670.00"
    assert booked["total_credit"] == "16670.00"

    # 3. Verify MVA-melding picks up every VAT code and reconciles 2700 to 0.00 diff.
    mva_res = client.get(f"/api/v1/companies/{cid}/mva/termin?aar=2026&termin=1")
    assert mva_res.status_code == 200, mva_res.text
    mva = mva_res.json()
    assert mva["output_vat"] == "2920.00"
    assert mva["fastsatt_merverdiavgift"] == "2920.00"
    assert mva["reconciliation"]["difference"] == "0.00"
    by_code = {line["mva_kode"]: line for line in mva["lines"]}
    assert by_code["3"]["grunnlag"] == "10000.00"
    assert by_code["3"]["merverdiavgift"] == "2500.00"
    assert by_code["31"]["grunnlag"] == "2000.00"
    assert by_code["31"]["merverdiavgift"] == "300.00"
    assert by_code["33"]["grunnlag"] == "1000.00"
    assert by_code["33"]["merverdiavgift"] == "120.00"
    assert by_code["5"]["grunnlag"] == "500.00"
    assert by_code["5"]["merverdiavgift"] == "0.00"

    # 4. SAF-T readiness check passes with auto-created 1580 and 2900 accounts.
    saft_check = client.get(f"/api/v1/companies/{cid}/saft/kontroll?aar=2026")
    assert saft_check.status_code == 200, saft_check.text
    assert saft_check.json()["exportable"] is True


def test_z_report_kassedifferanse_and_unbalanced_refusals(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]

    # Small shortage (-15.50) within default tolerance -> Debit 7790, tax_code "0".
    shortage_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor",
        json={
            "settlement_date": "2026-01-21",
            "z_number": "Z-0043",
            "sales_lines": [{"tax_code": "3", "gross_amount": "1000.00"}],
            "payment_lines": [{"method": "kontant", "amount": "984.50"}],
            "allow_variance": True,
        },
    )
    assert shortage_res.status_code == 201, shortage_res.text
    shortage = shortage_res.json()
    assert shortage["total_debit"] == "1000.00"
    assert shortage["total_credit"] == "1000.00"
    var_lines = [line for line in shortage["lines"] if line["account_number"] == "7790"]
    assert len(var_lines) == 1
    assert var_lines[0]["debit"] == "15.50"
    assert var_lines[0]["tax_code"] == "0"

    # Small overage (+12.00) -> Credit 3900, tax_code "0".
    overage_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor",
        json={
            "settlement_date": "2026-01-22",
            "z_number": "Z-0044",
            "sales_lines": [{"tax_code": "3", "gross_amount": "1000.00"}],
            "payment_lines": [{"method": "kontant", "amount": "1012.00"}],
            "allow_variance": True,
        },
    )
    assert overage_res.status_code == 201, overage_res.text
    overage = overage_res.json()
    assert overage["total_debit"] == "1012.00"
    assert overage["total_credit"] == "1012.00"
    over_lines = [line for line in overage["lines"] if line["account_number"] == "3900"]
    assert len(over_lines) == 1
    assert over_lines[0]["credit"] == "12.00"
    assert over_lines[0]["tax_code"] == "0"

    # Unbalanced refused when allow_variance=False.
    refused_strict = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor/forhandsvis",
        json={
            "settlement_date": "2026-01-23",
            "sales_lines": [{"tax_code": "3", "gross_amount": "1000.00"}],
            "payment_lines": [{"method": "kontant", "amount": "999.00"}],
            "allow_variance": False,
        },
    )
    assert refused_strict.status_code == 422
    assert refused_strict.json()["code"] == "unbalanced_z_report"

    # Large variance (> 100.00) refused without variance_reason, accepted with reason.
    large_payload = {
        "settlement_date": "2026-01-23",
        "sales_lines": [{"tax_code": "3", "gross_amount": "1000.00"}],
        "payment_lines": [{"method": "kontant", "amount": "750.00"}],
        "allow_variance": True,
    }
    refused_large = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor",
        json=large_payload,
    )
    assert refused_large.status_code == 422
    assert refused_large.json()["code"] == "unbalanced_z_report"

    accepted_large = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor",
        json={**large_payload, "variance_reason": "Tellefeil ved skiftbytte, bekreftet."},
    )
    assert accepted_large.status_code == 201, accepted_large.text


def test_z_report_non_vat_company_and_reversal_without_bank_or_cash(client: TestClient) -> None:
    company = _setup_company(client, vat_registered=False, email="ikke-mva@kaffekort.no")
    cid = company["id"]

    # Non-VAT company cannot use tax_code="3".
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor/forhandsvis",
        json={
            "settlement_date": "2026-01-25",
            "sales_lines": [{"tax_code": "3", "gross_amount": "500.00"}],
            "payment_lines": [{"method": "bankkort", "amount": "500.00", "account_number": "1580"}],
        },
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == "tax_code_not_allowed"

    # Non-VAT company books cleanly with tax_code="0" paid solely via 1580.
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor",
        json={
            "settlement_date": "2026-01-25",
            "z_number": "Z-100",
            "sales_lines": [{"tax_code": "0", "gross_amount": "500.00"}],
            "payment_lines": [{"method": "bankkort", "amount": "500.00", "account_number": "1580"}],
        },
    )
    assert booked.status_code == 201, booked.text
    voucher = booked.json()
    assert all(line["account_number"] != "2700" for line in voucher["lines"])
    assert any(
        line["account_number"] == "3100" and line["credit"] == "500.00" for line in voucher["lines"]
    )

    # Direct PUT replace on /cashflow/{id} is refused (immutable settlement voucher).
    put_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/{voucher['voucher_id']}",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2026-01-25",
            "gross_amount": "500.00",
            "tax_code": "0",
            "description": "Forsøk på endring",
        },
    )
    assert put_res.status_code == 409
    assert put_res.json()["code"] == "cannot_reverse_here"

    # Normal reversal via POST /cashflow/{id}/reversal succeeds even with 1580 only.
    rev_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{voucher['voucher_id']}/reversal",
        json={"reason": "Feil Z-rapport registrert"},
    )
    assert rev_res.status_code == 201, rev_res.text


def test_z_report_and_settlement_respect_period_lock(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]

    # Lock January 2026.
    locked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 1, "notat": "MVA avstemt"},
    )
    assert locked.status_code == 200, locked.text

    z_payload = {
        "settlement_date": "2026-01-15",
        "sales_lines": [{"tax_code": "3", "gross_amount": "1250.00"}],
        "payment_lines": [{"method": "kontant", "amount": "1250.00"}],
    }
    # Preview still works and surfaces a period-lock warning.
    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor/forhandsvis",
        json=z_payload,
    )
    assert preview.status_code == 200
    assert any("låst" in w.lower() for w in preview.json()["warnings"])

    # Booking Z-report and payment settlement in locked month both fail with 409 period_locked.
    z_book = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor",
        json=z_payload,
    )
    assert z_book.status_code == 409
    assert z_book.json()["code"] == "period_locked"

    s_book = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor",
        json={
            "provider": "vipps",
            "settlement_reference": "V-LOCK",
            "settlement_date": "2026-01-15",
            "gross_sales": "1250.00",
            "refunds": "0.00",
            "fees": "25.00",
            "tax_code": "3",
        },
    )
    assert s_book.status_code == 409
    assert s_book.json()["code"] == "period_locked"

    # Unlock January -> both succeed.
    unlocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-opp",
        json={"aar": 2026, "maaned": 1, "begrunnelse": "Skal etterføre dagsoppgjør for januar."},
    )
    assert unlocked.status_code == 200, unlocked.text
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor", json=z_payload
        ).status_code
        == 201
    )


# --- Payment-service settlements end-to-end tests -----------------------------


def test_vipps_csv_upload_preview_booking_mva_and_reversal(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]

    vipps_csv = (
        "\ufeffOppgjørsdato;Oppgjørs-ID;Type;Beskrivelse;Beløp;Gebyr;Netto;Valuta\n"
        "12.01.2026;VIPPS-42;Sale;Netthandel #1;1 500,00;26,25;1 473,75;NOK\n"
        "12.01.2026;VIPPS-42;Sale;Netthandel #2;1 000,00;17,50;982,50;NOK\n"
        "12.01.2026;VIPPS-42;Refund;Retur #1;-250,00;0,00;-250,00;NOK\n"
    ).encode("utf-8")

    # 1. Upload CSV for parse + preview.
    les_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/les",
        files={"file": ("vipps.csv", vipps_csv, "text/csv")},
        data={"provider": "auto", "tax_code": "3"},
    )
    assert les_res.status_code == 200, les_res.text
    body = les_res.json()
    assert body["company_id"] == cid
    parsed = body["parsed"]
    preview = body["preview"]
    assert parsed["provider"] == "vipps"
    assert parsed["gross_sales"] == "2500.00"
    assert parsed["refunds"] == "250.00"
    assert parsed["fees"] == "43.75"
    assert parsed["net_payout"] == "2206.25"
    assert preview["net_sales_gross"] == "2250.00"
    assert preview["net_sales_ex_vat"] == "1800.00"
    assert preview["vat_amount"] == "450.00"
    assert preview["total_debit"] == "2250.00"
    assert preview["total_credit"] == "2250.00"

    # 2. Book reviewed settlement.
    book_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor",
        json={
            "provider": parsed["provider"],
            "settlement_reference": parsed["settlement_reference"],
            "settlement_date": parsed["settlement_date"],
            "gross_sales": parsed["gross_sales"],
            "refunds": parsed["refunds"],
            "fees": parsed["fees"],
            "tax_code": preview["tax_code"],
            "income_account": preview["income_account"],
            "payout_account": preview["payout_account"],
            "fee_account": preview["fee_account"],
        },
    )
    assert book_res.status_code == 201, book_res.text
    booked = book_res.json()
    assert booked["journal_id"] == OPPGJOR_JOURNAL_ID
    assert booked["voucher_type"] == "betalingsoppgjor"
    assert booked["source_document_id"] == "VIPPS-42"

    by_acc = {line["account_number"]: line for line in booked["lines"]}
    assert by_acc["1920"]["debit"] == "2206.25"
    assert by_acc["7770"]["debit"] == "43.75"
    assert by_acc["7770"]["tax_code"] == "0"
    assert by_acc["3000"]["credit"] == "1800.00"
    assert by_acc["3000"]["tax_code"] == "3"
    assert by_acc["3000"]["credit_tax_amount"] == "450.00"
    assert by_acc["2700"]["credit"] == "450.00"

    # 3. MVA-melding agrees with ledger down to 0.00.
    mva = client.get(f"/api/v1/companies/{cid}/mva/termin?aar=2026&termin=1").json()
    assert mva["output_vat"] == "450.00"
    assert mva["reconciliation"]["difference"] == "0.00"

    # 4. Reversal zeroes out VAT and ledger.
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{booked['voucher_id']}/reversal",
        json={"reason": "Dobbeltimportert Vipps-oppgjør"},
    )
    assert rev.status_code == 201, rev.text
    mva_after = client.get(f"/api/v1/companies/{cid}/mva/termin?aar=2026&termin=1").json()
    assert mva_after["output_vat"] == "0.00"
    assert mva_after["reconciliation"]["difference"] == "0.00"


def test_stripe_clearing_account_and_negative_net_refund_settlement(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]

    # 1. Stripe CSV with clearing account 1580 auto-created.
    stripe_csv = (
        b"id,created,available_on,type,amount,fee,net,currency,description\n"
        b"txn_1,2026-02-05,2026-02-06,charge,1250.00,32.50,1217.50,nok,Subscription\n"
    )
    les_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/les",
        files={"file": ("stripe.csv", stripe_csv, "text/csv")},
        data={"provider": "auto", "use_clearing_account": "true"},
    )
    assert les_res.status_code == 200, les_res.text
    assert les_res.json()["preview"]["payout_account"] == "1580"
    assert "1580" in les_res.json()["preview"]["will_create_accounts"]

    booked_stripe = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor",
        json={
            "provider": "stripe",
            "settlement_reference": "STR-2026-0206",
            "settlement_date": "2026-02-06",
            "gross_sales": "1250.00",
            "refunds": "0.00",
            "fees": "32.50",
            "tax_code": "3",
            "use_clearing_account": True,
        },
    )
    assert booked_stripe.status_code == 201, booked_stripe.text
    assert any(
        line["account_number"] == "1580" and line["debit"] == "1217.50"
        for line in booked_stripe.json()["lines"]
    )

    # 2. Negative net settlement (refunds > gross_sales) flips sides cleanly & nets MVA!
    neg_book = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor",
        json={
            "provider": "klarna",
            "settlement_reference": "KL-REFUND-1",
            "settlement_date": "2026-02-10",
            "gross_sales": "250.00",
            "refunds": "1000.00",
            "fees": "25.00",
            "tax_code": "3",
        },
    )
    assert neg_book.status_code == 201, neg_book.text
    neg = neg_book.json()
    # Net sales = -750.00 (Dr 3000 600.00, Dr 2700 150.00), fee Dr 7770 25.00, Cr 1920 775.00.
    assert neg["total_debit"] == "775.00"
    assert neg["total_credit"] == "775.00"
    by_acc = {line["account_number"]: line for line in neg["lines"]}
    assert by_acc["3000"]["debit"] == "600.00"
    assert by_acc["3000"]["debit_tax_amount"] == "150.00"
    assert by_acc["2700"]["debit"] == "150.00"
    assert by_acc["7770"]["debit"] == "25.00"
    assert by_acc["7770"]["tax_code"] == "0"
    assert by_acc["1920"]["credit"] == "775.00"

    # Termin 1 (Jan+Feb): Stripe output VAT (+250.00) + Klarna net refund VAT (-150.00) = +100.00!
    mva = client.get(f"/api/v1/companies/{cid}/mva/termin?aar=2026&termin=1").json()
    assert mva["output_vat"] == "100.00"
    assert mva["reconciliation"]["difference"] == "0.00"


def test_settlement_upload_errors_and_non_nok_refusal(client: TestClient) -> None:
    company = _setup_company(client)
    cid = company["id"]

    bad_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/les",
        files={"file": ("broken.csv", b"colA,colB\nfoo,bar\n", "text/csv")},
        data={"provider": "auto"},
    )
    assert bad_res.status_code == 422
    assert bad_res.json()["code"] == "unsupported_settlement_format"

    eur_csv = (
        b"sale_date,payout_date,type,amount,merchant_fee,currency\n"
        b"2026-01-10,2026-01-12,SALE,100.00,2.50,EUR\n"
    )
    eur_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/les",
        files={"file": ("klarna_eur.csv", eur_csv, "text/csv")},
        data={"provider": "klarna"},
    )
    assert eur_res.status_code == 422
    assert eur_res.json()["code"] == "unsupported_settlement_format"


# --- Permissions and agent-key scopes -----------------------------------------


@pytest.mark.parametrize("role", ["viewer", "revisor"])
def test_readonly_roles_can_preview_and_parse_but_cannot_post(
    client: TestClient,
    role: str,
) -> None:
    company = _setup_company(client, email=f"owner-{role}@kaffekort.no")
    cid = company["id"]
    readonly = _invite_user(client, cid, email=f"{role}@kaffekort.no", role=role)

    z_payload = {
        "settlement_date": "2026-01-20",
        "sales_lines": [{"tax_code": "3", "gross_amount": "1250.00"}],
        "payment_lines": [{"method": "kontant", "amount": "1250.00"}],
    }
    vipps_csv = (
        b"SettlementDate,SettlementId,TransactionType,Amount,Fee,NetAmount,Currency\n"
        b"2026-01-20,V-RO,Sale,1250.00,25.00,1225.00,NOK\n"
    )

    # Read/preview routes succeed (200).
    assert (
        write(
            readonly,
            "POST",
            f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor/forhandsvis",
            json=z_payload,
        ).status_code
        == 200
    )
    assert (
        write(
            readonly,
            "POST",
            f"/api/v1/companies/{cid}/oppgjor/betaling/les",
            files={"file": ("vipps.csv", vipps_csv, "text/csv")},
            data={"provider": "vipps"},
        ).status_code
        == 200
    )

    # Booking routes fail with 403 permission_denied.
    z_book = write(
        readonly,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor",
        json=z_payload,
    )
    assert z_book.status_code == 403
    assert z_book.json()["code"] == "permission_denied"

    s_book = write(
        readonly,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor",
        json={
            "provider": "vipps",
            "settlement_reference": "V-RO",
            "settlement_date": "2026-01-20",
            "gross_sales": "1250.00",
            "refunds": "0.00",
            "fees": "25.00",
            "tax_code": "3",
        },
    )
    assert s_book.status_code == 403
    assert s_book.json()["code"] == "permission_denied"


def test_agent_key_read_can_preview_and_post_requires_post_scope_or_approval(
    client: TestClient,
) -> None:
    company = _setup_company(client, email="agent-owner@kaffekort.no")
    cid = company["id"]

    read_only_header = agent_header(client, cid, scopes=("read",))
    z_payload = {
        "settlement_date": "2026-01-20",
        "z_number": "Z-KEY-1",
        "sales_lines": [{"tax_code": "3", "gross_amount": "1250.00"}],
        "payment_lines": [{"method": "kontant", "amount": "1250.00"}],
    }

    # Read key can preview and parse.
    assert (
        client.post(
            f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor/forhandsvis",
            json=z_payload,
            headers=read_only_header,
        ).status_code
        == 200
    )
    # Read key cannot post (403 missing_scope).
    denied = client.post(
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor",
        json=z_payload,
        headers=read_only_header,
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "missing_scope"

    # Key with approval_scopes=("post",) gets 202 approval_pending and executes when approved.
    approval_header = agent_header(client, cid, scopes=("read", "write"), approval_scopes=("post",))
    held = client.post(
        f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor",
        json=z_payload,
        headers=approval_header,
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]

    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": []},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "done"
    assert approved.json()["result_status"] == 201
