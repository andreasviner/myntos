"""Tests for Zettle (PayPal), SumUp, and Shopify Payments CSV settlement parsers and booking."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.domain.ledger.chart import OPPGJOR_JOURNAL_ID
from myntos.domain.oppgjor.errors import UnsupportedSettlementFormatError
from myntos.domain.oppgjor.parsers import PaymentProvider, parse_settlement_csv
from tests.conftest import register, write

ORG_A = "910000004"
ORG_B = "910000012"


def _setup_company(
    client: TestClient,
    *,
    email: str = "butikk@example.no",
    orgnr: str = ORG_A,
    name: str = "Nordic Nettbutikk AS",
    vat_registered: bool = True,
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
            "first_financial_year": 2026,
            "address_line": "Torggata 8",
            "postal_code": "0181",
            "city": "Oslo",
            "vat_registered": vat_registered,
            "organisation_form": "AS",
            "bank_account": "15062033158",
        },
    )
    assert created.status_code == 201, created.text
    body: dict[str, Any] = created.json()
    return body


# --- Zettle (PayPal Zettle) parser tests --------------------------------------


def test_parse_zettle_norwegian_csv_bom_semicolon_and_unicode_minus() -> None:
    raw = (
        "\ufeffDato;Utbetalingsdato;Utbetalings-ID;Kvitteringsnummer;Betalingsmåte;Type;"
        "Totalt;Gebyr;Netto;Valuta\n"
        "10.03.2026;12.03.2026;ZET-2026-0312;1001;Kort;Kortbetaling;1 250,00;-21,88;1 228,12;NOK\n"
        "11.03.2026;12.03.2026;ZET-2026-0312;1002;Kort;Kortbetaling;750,00;-13,12;736,88;NOK\n"
        "11.03.2026;12.03.2026;ZET-2026-0312;1003;Kort;Kortrefusjon;\u2212250,00;0,00;\u2212250,00;NOK\n"
        "12.03.2026;12.03.2026;ZET-2026-0312;;Bank;Bankutbetaling;-1 715,00;0,00;-1 715,00;NOK\n"
    ).encode("utf-8")

    parsed = parse_settlement_csv(raw, provider="auto", filename="zettle_mars.csv")
    assert parsed.provider == PaymentProvider.ZETTLE
    assert parsed.settlement_reference == "ZET-2026-0312"
    assert parsed.settlement_date == date(2026, 3, 12)
    assert parsed.currency == "NOK"
    assert parsed.gross_sales == Decimal("2000.00")
    assert parsed.refunds == Decimal("250.00")
    assert parsed.fees == Decimal("35.00")
    assert parsed.net_payout == Decimal("1715.00")
    assert parsed.reported_net_payout == Decimal("1715.00")
    assert parsed.discrepancy == Decimal("0.00")
    assert parsed.transaction_count == 3
    assert parsed.warnings == ()


def test_parse_zettle_english_and_cp1252_receipts_without_type_column() -> None:
    # Zettle receipt export using Payment method (no separate Type column) in Windows-1252.
    raw = (
        "Date;Receipt number;Payment method;Card type;Total;Zettle fee;Net;Currency;Description\n"
        "14.04.2026;R-501;Card;Visa;500,00;8,75;491,25;NOK;Kaffe og brød\n"
        "14.04.2026;R-502;Card;Mastercard;-100,00;0,00;-100,00;NOK;Retur blåbær\n"
    ).encode("cp1252")

    parsed = parse_settlement_csv(raw, provider="auto", filename="zettle_apr.csv")
    assert parsed.provider == PaymentProvider.ZETTLE
    assert parsed.settlement_date == date(2026, 4, 14)
    assert parsed.gross_sales == Decimal("500.00")
    assert parsed.refunds == Decimal("100.00")
    assert parsed.fees == Decimal("8.75")
    assert parsed.net_payout == Decimal("391.25")
    assert parsed.discrepancy == Decimal("0.00")
    assert parsed.transaction_count == 2


# --- SumUp parser tests -------------------------------------------------------


def test_parse_sumup_english_csv_skips_failed_and_cancelled_rows() -> None:
    raw = (
        b"Date,Transaction ID,Transaction code,Type,Status,Payment Type,"
        b"Amount,Fee,Payout,Payout date,Payout reference,Currency\n"
        b"2026-03-01 10:15:00,TX-1,T1001,Sales,Successful,Card,"
        b"1000.00,17.50,982.50,2026-03-03,SUMUP-88,NOK\n"
        b"2026-03-01 11:00:00,TX-2,T1002,Sales,Failed,Card,500.00,0.00,0.00,,SUMUP-88,NOK\n"
        b"2026-03-01 11:05:00,TX-3,T1003,Sales,Cancelled,Contactless,"
        b"200.00,0.00,0.00,,SUMUP-88,NOK\n"
        b"2026-03-02 09:30:00,TX-4,T1004,Sales,Successful,Visa,"
        b"500.00,8.75,491.25,2026-03-03,SUMUP-88,NOK\n"
        b"2026-03-02 14:00:00,TX-5,T1005,Refund,Refunded,Visa,"
        b"-250.00,0.00,-250.00,2026-03-03,SUMUP-88,NOK\n"
    )

    parsed = parse_settlement_csv(raw, provider="auto", filename="sumup_payout.csv")
    assert parsed.provider == PaymentProvider.SUMUP
    assert parsed.settlement_reference == "SUMUP-88"
    assert parsed.settlement_date == date(2026, 3, 3)
    assert parsed.gross_sales == Decimal("1500.00")
    assert parsed.refunds == Decimal("250.00")
    assert parsed.fees == Decimal("26.25")
    assert parsed.net_payout == Decimal("1223.75")
    assert parsed.reported_net_payout == Decimal("1223.75")
    assert parsed.discrepancy == Decimal("0.00")
    assert parsed.transaction_count == 3
    assert len(parsed.warnings) == 2
    assert any("Failed" in w for w in parsed.warnings)
    assert any("Cancelled" in w for w in parsed.warnings)


def test_parse_sumup_norwegian_semicolon_csv() -> None:
    raw = (
        "\ufeffDato;Transaksjonskode;Type;Status;Betalingstype;Beløp;SumUp-gebyr;"
        "Utbetaling;Utbetalingsdato;Utbetalingsreferanse;Valuta\n"
        "05.05.2026;SU-01;Salg;Vellykket;Kort;1 250,00;21,88;1 228,12;07.05.2026;SU-PAY-7;NOK\n"
        "05.05.2026;SU-02;Salg;Avvist;Kort;400,00;0,00;0,00;;SU-PAY-7;NOK\n"
        "06.05.2026;SU-03;Gebyr;Vellykket;Kort;-10,00;0,00;-10,00;07.05.2026;SU-PAY-7;NOK\n"
    ).encode("utf-8")

    parsed = parse_settlement_csv(raw, provider="auto")
    assert parsed.provider == PaymentProvider.SUMUP
    assert parsed.settlement_reference == "SU-PAY-7"
    assert parsed.settlement_date == date(2026, 5, 7)
    assert parsed.gross_sales == Decimal("1250.00")
    assert parsed.refunds == Decimal("0.00")
    assert parsed.fees == Decimal("31.88")
    assert parsed.net_payout == Decimal("1218.12")
    assert parsed.discrepancy == Decimal("0.00")
    assert parsed.transaction_count == 2


# --- Shopify Payments parser tests --------------------------------------------


def test_parse_shopify_payments_auto_detect_does_not_collide_with_stripe() -> None:
    # Real Shopify Payments exports carry ``Available On`` (shared with Stripe) and
    # ``Presentment Currency`` (may be EUR while payout ``Currency`` is NOK!).
    raw = (
        b"Transaction Date,Type,Order,Card Brand,Card Source,Payout Status,Payout Date,"
        b"Available On,Amount,Fee,Net,Checkout,Payment Method Name,"
        b"Presentment Amount,Presentment Currency,Currency,Payout ID\n"
        b"2026-04-01 08:23:11 +0200,charge,#1041,visa,online,paid,2026-04-04,"
        b"2026-04-04,1250.00,32.50,1217.50,chk_1,shopify_payments,"
        b"108.70,EUR,NOK,SHP-PO-900\n"
        b"2026-04-02 14:10:00 +0200,charge,#1042,mastercard,online,paid,2026-04-04,"
        b"2026-04-04,750.00,20.50,729.50,chk_2,shopify_payments,"
        b"750.00,NOK,NOK,SHP-PO-900\n"
        b"2026-04-03 09:00:00 +0200,refund,#1041,visa,online,paid,2026-04-04,"
        b"2026-04-04,-250.00,-5.00,-245.00,chk_1,shopify_payments,"
        b"-250.00,NOK,NOK,SHP-PO-900\n"
        b"2026-04-03 10:00:00 +0200,charge,#1043,visa,online,failed,2026-04-04,"
        b"2026-04-04,300.00,0.00,0.00,chk_3,shopify_payments,"
        b"300.00,NOK,NOK,SHP-PO-900\n"
    )

    parsed = parse_settlement_csv(raw, provider="auto", filename="shopify_payout_transactions.csv")
    assert parsed.provider == PaymentProvider.SHOPIFY
    assert parsed.settlement_reference == "SHP-PO-900"
    assert parsed.settlement_date == date(2026, 4, 4)
    assert parsed.currency == "NOK"
    assert parsed.gross_sales == Decimal("2000.00")
    assert parsed.refunds == Decimal("250.00")
    # Fee 32.50 + 20.50 - 5.00 refund rebate = 48.00
    assert parsed.fees == Decimal("48.00")
    assert parsed.net_payout == Decimal("1702.00")
    assert parsed.reported_net_payout == Decimal("1702.00")
    assert parsed.discrepancy == Decimal("0.00")
    assert parsed.transaction_count == 3
    assert len(parsed.warnings) == 1
    assert "failed" in parsed.warnings[0]


def test_parse_shopify_norwegian_and_discrepancy_and_non_nok_refusals() -> None:
    raw_no = (
        "\ufeffTransaksjonsdato;Type;Ordre;Kortmerke;Utbetalingsstatus;Utbetalingsdato;"
        "Beløp;Gebyr;Netto;Valuta;Utbetalings-ID\n"
        "10.06.2026;Belastning;#2001;Visa;Betalt;12.06.2026;1 000,00;25,00;970,00;NOK;SHP-NO-1\n"
    ).encode("utf-8")

    parsed = parse_settlement_csv(raw_no, provider="auto")
    assert parsed.provider == PaymentProvider.SHOPIFY
    assert parsed.net_payout == Decimal("975.00")
    assert parsed.reported_net_payout == Decimal("970.00")
    assert parsed.discrepancy == Decimal("-5.00")
    assert any("Avvik" in w for w in parsed.warnings)

    # Non-NOK refused cleanly for all three new providers.
    for provider, csv_bytes in [
        (
            "zettle",
            b"Date,Receipt number,Type,Total,Fee,Net,Currency\n"
            b"2026-04-01,R1,Sale,100.00,1.75,98.25,EUR\n",
        ),
        (
            "sumup",
            b"Date,Transaction code,Type,Status,Amount,Fee,Payout,Currency\n"
            b"2026-04-01,T1,Sales,Successful,100.00,1.75,98.25,USD\n",
        ),
        (
            "shopify",
            b"Transaction Date,Type,Order,Payout Status,Payout Date,Amount,Fee,Net,Currency\n"
            b"2026-04-01,charge,#1,paid,2026-04-03,100.00,2.50,97.50,EUR\n",
        ),
    ]:
        with pytest.raises(UnsupportedSettlementFormatError):
            parse_settlement_csv(csv_bytes, provider=provider)  # type: ignore[arg-type]


# --- End-to-end API upload, preview, booking & MVA reconciliation -------------


@pytest.mark.parametrize(
    ("expected_provider", "filename", "csv_bytes", "expected_net", "expected_fees"),
    [
        (
            "zettle",
            "zettle.csv",
            (
                b"Date;Payout date;Payout ID;Receipt number;Payment method;"
                b"Type;Total;Fee;Net;Currency\n"
                b"10.01.2026;12.01.2026;Z-10;101;Card;Card payment;1 250,00;25,00;1 225,00;NOK\n"
            ),
            "1225.00",
            "25.00",
        ),
        (
            "sumup",
            "sumup.csv",
            (
                b"Date,Transaction code,Type,Status,Payment Type,"
                b"Amount,Fee,Payout,Payout date,Currency\n"
                b"2026-01-10,SU-1,Sales,Successful,Card,1250.00,20.00,1230.00,2026-01-12,NOK\n"
            ),
            "1230.00",
            "20.00",
        ),
        (
            "shopify",
            "shopify.csv",
            (
                b"Transaction Date,Type,Order,Card Brand,Payout Status,Payout Date,Available On,"
                b"Amount,Fee,Net,Currency,Payout ID\n"
                b"2026-01-10,charge,#500,visa,paid,2026-01-12,2026-01-12,"
                b"1250.00,35.00,1215.00,NOK,SHP-1\n"
            ),
            "1215.00",
            "35.00",
        ),
    ],
)
def test_end_to_end_parse_and_book_new_providers_with_7770_and_mva(
    client: TestClient,
    expected_provider: str,
    filename: str,
    csv_bytes: bytes,
    expected_net: str,
    expected_fees: str,
) -> None:
    company = _setup_company(client, email=f"{expected_provider}@example.no")
    cid = company["id"]

    # 1. Upload & auto-detect preview via POST .../oppgjor/betaling/les
    les = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/les",
        files={"file": (filename, csv_bytes, "text/csv")},
        data={"provider": "auto", "tax_code": "3"},
    )
    assert les.status_code == 200, les.text
    data = les.json()
    assert data["parsed"]["provider"] == expected_provider
    assert data["parsed"]["gross_sales"] == "1250.00"
    assert data["parsed"]["fees"] == expected_fees
    assert data["parsed"]["net_payout"] == expected_net
    assert data["preview"]["net_sales_ex_vat"] == "1000.00"
    assert data["preview"]["vat_amount"] == "250.00"
    assert data["preview"]["fee_account"] == "7770"

    # 2. Book reviewed settlement via POST .../oppgjor/betaling/bokfor
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor",
        json={
            "provider": data["parsed"]["provider"],
            "settlement_reference": data["parsed"]["settlement_reference"],
            "settlement_date": data["parsed"]["settlement_date"],
            "gross_sales": data["parsed"]["gross_sales"],
            "refunds": data["parsed"]["refunds"],
            "fees": data["parsed"]["fees"],
            "tax_code": "3",
            "use_clearing_account": False,
        },
    )
    assert booked.status_code == 201, booked.text
    voucher = booked.json()
    assert voucher["journal_id"] == OPPGJOR_JOURNAL_ID
    assert voucher["voucher_type"] == "betalingsoppgjor"
    by_acct = {(ln["account_number"], ln["debit"], ln["credit"]) for ln in voucher["lines"]}
    assert ("1920", expected_net, "0.00") in by_acct
    assert ("7770", expected_fees, "0.00") in by_acct
    assert ("3000", "0.00", "1000.00") in by_acct
    assert ("2700", "0.00", "250.00") in by_acct

    # Fee line 7770 must carry VAT code 0 (exempt financial services).
    fee_line = next(ln for ln in voucher["lines"] if ln["account_number"] == "7770")
    assert fee_line["tax_code"] == "0"

    # 3. MVA-melding picks up the 250.00 output VAT and reconciles with 0.00 difference.
    mva = client.get(f"/api/v1/companies/{cid}/mva/termin", params={"aar": 2026, "termin": 1})
    assert mva.status_code == 200, mva.text
    assert mva.json()["output_vat"] == "250.00"
    assert mva.json()["reconciliation"]["difference"] == "0.00"
