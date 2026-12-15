"""CSV bank statement parsing, preview, import, overlap dedup, and reconciliation."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.domain.bank.csv_import import CsvColumnMapping, parse_csv
from myntos.domain.bank.errors import (
    InvalidBankStatementError,
    UnsupportedStatementCurrencyError,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from tests.conftest import PASSWORD, agent_header, join_company, register, write

FIXTURES = Path(__file__).parent / "fixtures" / "bank"
MARCH_CAMT = (FIXTURES / "camt053_v02_mars.xml").read_bytes()

ACCOUNT = "15062033158"
YEAR = 2026


def _company(
    client: TestClient,
    *,
    orgnr: str = "910000004",
    bank_account: str | None = ACCOUNT,
    session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    session = session or register(client)
    payload: dict[str, Any] = {
        "organization_id": session["memberships"][0]["organization_id"],
        "orgnr": orgnr,
        "name": "CSV Test AS",
        "first_financial_year": YEAR,
        "vat_registered": True,
    }
    if bank_account is not None:
        payload["bank_account"] = bank_account
    response = write(client, "POST", "/api/v1/companies", json=payload)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


# --- Pure parser unit tests -----------------------------------------------------------


def test_parse_dnb_cp1252_reverse_chronological_with_verified_balance() -> None:
    # Newest-first DNB export in Windows-1252 with split Ut/Inn and running Saldo.
    raw = (
        "Dato;Forklaring;Rentedato;Ut fra konto;Inn på konto;Saldo;Arkivreferanse\r\n"
        "15.03.2026;Varekjøp Kontorland AS;15.03.2026;1 250,00;;13 750,00;DNB-2026-002\r\n"
        "10.03.2026;Innbetaling KID: 0000123456;10.03.2026;;5 000,00;15 000,00;DNB-2026-001\r\n"
    ).encode("cp1252")

    parsed = parse_csv(raw)
    assert parsed.detected_bank == "DNB"
    assert parsed.delimiter == ";"
    assert parsed.encoding == "cp1252"
    assert parsed.has_verified_balance is True
    assert parsed.opening_balance == Decimal("10000.00")
    assert parsed.closing_balance == Decimal("13750.00")
    assert parsed.from_date == date(2026, 3, 10)
    assert parsed.to_date == date(2026, 3, 15)
    assert len(parsed.entries) == 2

    out_row, in_row = parsed.entries
    assert out_row.direction == CashFlowDirection.UT
    assert out_row.amount == Decimal("1250.00")
    assert out_row.bank_reference == "DNB-2026-002"
    assert in_row.direction == CashFlowDirection.INN
    assert in_row.amount == Decimal("5000.00")
    assert in_row.kid == "0000123456"


def test_parse_nordea_preamble_extracts_account_and_counterparties() -> None:
    raw = (
        "Nordea Bedrift Kontoutskrift\n"
        "Kontonummer;1506.20.33158\n"
        "\n"
        "Bokføringsdato;Beløp;Avsender;Mottaker;Navn;Tittel;Saldo;Valuta\n"
        "2026-03-01;2500,50;Kunde Nord AS;;;Faktura 101;12500,50;NOK\n"
        "2026-03-02;-49,00;;Nordea Bank;;Bankgebyr;12451,50;NOK\n"
    ).encode("utf-8-sig")

    parsed = parse_csv(raw)
    assert parsed.detected_bank == "Nordea"
    assert parsed.detected_account_number == ACCOUNT
    assert parsed.has_verified_balance is True
    assert parsed.opening_balance == Decimal("10000.00")
    assert parsed.closing_balance == Decimal("12451.50")
    assert parsed.entries[0].counterparty_name == "Kunde Nord AS"
    assert parsed.entries[1].counterparty_name == "Nordea Bank"


def test_parse_sparebank1_skips_reserved_rows_and_handles_no_balance_column() -> None:
    raw = (
        "Dato;Beskrivelse;Rentedato;Ut av konto;Inn på konto\n"
        ";Reservert kortkjøp Kafé;;89,00;\n"
        "12.03.2026;Strømregning Fjordkraft;12.03.2026;890,50;\n"
        "14.03.2026;Vipps oppgjør;14.03.2026;;3 200,00\n"
    ).encode()

    parsed = parse_csv(raw)
    assert parsed.detected_bank == "SpareBank 1"
    assert parsed.skipped_unbooked == 1
    assert parsed.has_verified_balance is False
    assert parsed.opening_balance == Decimal("0.00")
    assert parsed.closing_balance == Decimal("0.00")
    assert any("saldokolonne" in w.lower() for w in parsed.warnings)
    assert len(parsed.entries) == 2


def test_parse_revolut_skips_pending_and_reverted_states() -> None:
    raw = (
        b"Type,Product,Started Date,Completed Date,Description,Amount,Currency,State,Balance\n"
        b"CARD_PAYMENT,Current,2026-03-10 08:00:00,2026-03-10 09:00:00,Figma,"
        b"-150.00,NOK,COMPLETED,9850.00\n"
        b"CARD_PAYMENT,Current,2026-03-11 08:00:00,,Pending Hotel,-1200.00,NOK,PENDING,8650.00\n"
        b"CARD_PAYMENT,Current,2026-03-11 09:00:00,2026-03-11 09:01:00,Declined,"
        b"-50.00,NOK,REVERTED,9850.00\n"
    )

    parsed = parse_csv(raw)
    assert parsed.detected_bank == "Revolut"
    assert parsed.skipped_unbooked == 2
    assert len(parsed.entries) == 1
    assert parsed.entries[0].booking_date == date(2026, 3, 10)
    assert parsed.entries[0].amount == Decimal("150.00")
    assert parsed.entries[0].direction == CashFlowDirection.UT
    assert parsed.has_verified_balance is True
    assert parsed.opening_balance == Decimal("10000.00")
    assert parsed.closing_balance == Decimal("9850.00")


def test_parse_csv_with_filtered_balance_marks_unverified() -> None:
    # Running balance jumps by 500 kr due to a missing intermediate transaction.
    raw = (
        "Dato;Tekst;Beløp;Saldo\n01.03.2026;Inn;1000,00;11000,00\n05.03.2026;Ut;-200,00;10300,00\n"
    ).encode()

    parsed = parse_csv(raw)
    assert parsed.has_verified_balance is False
    assert any("bekreftes rad for rad" in w for w in parsed.warnings)


def test_parse_csv_with_custom_column_mapping_and_sign_inversion() -> None:
    # Comma-separated with unconventional headers
    raw = b"A_D,B_V,C_T\n2026-03-01,200.00,Kontorrekvisita\n2026-03-02,-1000.00,Kundeinnbetaling\n"

    parsed = parse_csv(
        raw,
        mapping=CsvColumnMapping(
            delimiter=",",
            date_column="A_D",
            amount_column="B_V",
            description_column="C_T",
            invert_amount_sign=True,
        ),
    )
    assert parsed.entries[0].direction == CashFlowDirection.UT
    assert parsed.entries[0].amount == Decimal("200.00")
    assert parsed.entries[1].direction == CashFlowDirection.INN
    assert parsed.entries[1].amount == Decimal("1000.00")


@pytest.mark.parametrize(
    ("payload", "expected_fragment"),
    [
        (b"", "tom"),
        (b"%PDF-1.7\n1 0 obj\n", "PDF"),
        (b"PK\x03\x04xlsx-bytes", "Excel"),
        (b'<?xml version="1.0"?><Document/>', "camt.053"),
        (b"Dato;Tekst;Belop\n99.99.2026;Feil;100,00\n", "ugyldig dato"),
        (
            b"Dato;Tekst;Ut fra konto;Inn pa konto\n01.03.2026;Begge;100,00;200,00\n",
            "både inn- og ut",
        ),
    ],
)
def test_parse_csv_refuses_bad_inputs(payload: bytes, expected_fragment: str) -> None:
    with pytest.raises(InvalidBankStatementError, match=expected_fragment):
        parse_csv(payload)


def test_parse_csv_refuses_mixed_currencies() -> None:
    raw = (
        "Dato;Tekst;Beløp;Valuta\n01.03.2026;Norsk;100,00;NOK\n02.03.2026;Euro;50,00;EUR\n"
    ).encode()
    with pytest.raises(UnsupportedStatementCurrencyError, match="flere valutaer"):
        parse_csv(raw)


# --- API & reconciliation integration tests -------------------------------------------


def test_csv_preview_import_download_and_idempotency(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]
    ba_id = company["bank_accounts"][0]["id"]

    csv_bytes = (
        "Dato;Forklaring;Rentedato;Ut fra konto;Inn på konto;Saldo;Arkivreferanse\n"
        "10.03.2026;Innbetaling faktura KID: 100001;10.03.2026;;12 500,00;22 500,00;CSVREF-1\n"
        "14.03.2026;Kontorland AS;14.03.2026;1 250,00;;21 250,00;CSVREF-2\n"
        ";Reservert kortkjøp;;99,00;;;\n"
    ).encode()

    # 1. Preview stores nothing
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter/forhandsvis-csv",
        files={"file": ("dnb-mars.csv", csv_bytes, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    pdata = prev.json()
    assert pdata["detected_bank"] == "DNB"
    assert pdata["suggested_bank_account_id"] == ba_id
    assert pdata["total_rows"] == 2
    assert pdata["new_rows"] == 2
    assert pdata["skipped_unbooked"] == 1
    assert pdata["has_verified_balance"] is True
    assert pdata["opening_balance"] == "10000.00"
    assert pdata["closing_balance"] == "21250.00"
    assert pdata["already_imported"] is False
    assert len(pdata["sample_lines"]) == 2

    # Verify preview did not persist anything
    assert client.get(f"/api/v1/companies/{cid}/bank/kontoutskrifter").json() == []

    # 2. Import persists statement, lines, and verbatim CSV archive
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter/csv",
        data={"bank_account_id": str(ba_id)},
        files={"file": ("dnb-mars.csv", csv_bytes, "text/csv")},
    )
    assert imp.status_code == 201, imp.text
    idata = imp.json()
    assert idata["already_imported"] is False
    assert idata["skipped_unbooked"] == 1
    assert len(idata["statements"]) == 1
    stmt = idata["statements"][0]
    assert stmt["camt_version"] == "csv-v1"
    assert stmt["has_verified_balance"] is True
    assert stmt["opening_balance"] == "10000.00"
    assert stmt["closing_balance"] == "21250.00"
    assert stmt["lines_new"] == 2
    assert stmt["lines_known"] == 0

    # Download archived CSV byte-for-byte
    dl = client.get(f"/api/v1/companies/{cid}/bank/kontoutskrifter/{stmt['id']}/fil")
    assert dl.status_code == 200
    assert dl.headers["content-type"].startswith("text/csv")
    assert dl.content == csv_bytes

    # Re-importing the exact same CSV is idempotent
    imp2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter/csv",
        data={"bank_account_id": str(ba_id)},
        files={"file": ("dnb-mars.csv", csv_bytes, "text/csv")},
    )
    assert imp2.status_code == 201, imp2.text
    assert imp2.json()["already_imported"] is True

    # Lines appear in /bank/linjer and support normal booking
    lines = client.get(f"/api/v1/companies/{cid}/bank/linjer").json()
    assert len(lines) == 2
    out_line = next(line for line in lines if line["direction"] == "ut")
    assert out_line["amount"] == "1250.00"
    post_voucher = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{out_line['id']}/bilag",
        json={"type_code": "kontorrekvisita", "description": "Kontorland fra CSV"},
    )
    assert post_voucher.status_code == 201, post_voucher.text
    assert post_voucher.json()["match_kind"] == "opprettet"


def test_csv_overlap_dedup_against_existing_camt053_lines(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]
    ba_id = company["bank_accounts"][0]["id"]

    # Import March camt.053 first (3 booked movements).
    camt_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": ("mars.xml", MARCH_CAMT, "application/xml")},
    )
    assert camt_resp.status_code == 201, camt_resp.text
    before_lines = client.get(f"/api/v1/companies/{cid}/bank/linjer").json()
    sample_existing = before_lines[0]

    # Build a CSV containing one line matching an existing camt.053 movement (without AcctSvcrRef)
    # plus one genuinely new line on 2026-03-25.
    sign = "" if sample_existing["direction"] == "inn" else "-"
    overlap_line = (
        f"{sample_existing['booking_date']};Overlappende post fra nettbank;"
        f"{sign}{sample_existing['amount']}\n"
    )
    overlap_csv = (
        f"Dato;Tekst;Beløp\n{overlap_line}2026-03-25;Ny bevegelse kun i CSV;-350,00\n"
    ).encode()

    # Preview with default skip_existing_matches=True catches the overlap
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter/forhandsvis-csv",
        data={"bank_account_id": str(ba_id)},
        files={"file": ("overlapp.csv", overlap_csv, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    pdata = prev.json()
    assert pdata["overlap_skipped_rows"] == 1
    assert pdata["new_rows"] == 1
    assert pdata["sample_lines"][0]["status"] == "overlapp"
    assert pdata["sample_lines"][1]["status"] == "ny"

    # Importing skips the overlapping line and adds only the 1 new line
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter/csv",
        data={"bank_account_id": str(ba_id)},
        files={"file": ("overlapp.csv", overlap_csv, "text/csv")},
    )
    assert imp.status_code == 201, imp.text
    stmt = imp.json()["statements"][0]
    assert stmt["lines_new"] == 1
    assert stmt["lines_known"] == 1
    after_lines = client.get(f"/api/v1/companies/{cid}/bank/linjer").json()
    assert len(after_lines) == len(before_lines) + 1


def test_balanceless_csv_does_not_poison_avstemming_closing_balance(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]
    ba_id = company["bank_accounts"][0]["id"]

    # Post a real cash-flow receipt so ledger 1920 has a non-zero balance (+5000.00).
    v = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": f"{YEAR}-03-10",
            "gross_amount": "5000.00",
            "description": "Konsulenttjeneste",
        },
    )
    assert v.status_code == 201, v.text

    # Import a CSV WITHOUT a Saldo column
    no_bal_csv = (f"Dato;Tekst;Beløp\n{YEAR}-03-10;Kundeinnbetaling;5000,00\n").encode()
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter/csv",
        data={"bank_account_id": str(ba_id)},
        files={"file": ("uten-saldo.csv", no_bal_csv, "text/csv")},
    )
    assert imp.status_code == 201, imp.text
    assert imp.json()["statements"][0]["has_verified_balance"] is False

    # /avstemming/ must NOT report a fake 5000 vs 0 discrepancy; it reports mangler_grunnlag
    # while still showing the 1 unmatched CSV bank line.
    avst = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"per_dato": f"{YEAR}-03-31"},
    )
    assert avst.status_code == 200, avst.text
    bank_check = next(c for c in avst.json()["checks"] if c["code"] == "bank")
    assert bank_check["status"] == "mangler_grunnlag"
    assert bank_check["reference_balance"] is None
    metrics = {m["label"]: m["value"] for m in bank_check["metrics"]}
    assert metrics["Importerte kontoutskrifter"] == "1"
    assert metrics["Uavstemte banklinjer"] == "1"

    # Now import a CSV WITH a verified running Saldo closing at 5000.00 -> avstemming uses it!
    with_bal_csv = (
        f"Dato;Tekst;Beløp;Saldo\n{YEAR}-03-10;Kundeinnbetaling;5000,00;5000,00\n"
    ).encode()
    imp_bal = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter/csv",
        data={"bank_account_id": str(ba_id)},
        files={"file": ("med-saldo.csv", with_bal_csv, "text/csv")},
    )
    assert imp_bal.status_code == 201, imp_bal.text
    assert imp_bal.json()["statements"][0]["has_verified_balance"] is True

    avst2 = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"per_dato": f"{YEAR}-03-31"},
    )
    assert avst2.status_code == 200, avst2.text
    bank_check2 = next(c for c in avst2.json()["checks"] if c["code"] == "bank")
    assert bank_check2["reference_balance"] == "5000.00"


def test_csv_tenant_isolation_permissions_and_english_localization(client: TestClient) -> None:
    session = register(client)
    c1 = _company(client, orgnr="910000004", bank_account=ACCOUNT, session=session)
    c2 = _company(client, orgnr="910000012", bank_account="15062033158", session=session)

    csv_bytes = b"Dato;Tekst;Belop\n2026-03-10;Test;-100,00\n"

    # Passing company 2's bank_account_id into company 1 returns 422 unknown_statement_account.
    wrong_acct = write(
        client,
        "POST",
        f"/api/v1/companies/{c1['id']}/bank/kontoutskrifter/csv",
        data={"bank_account_id": str(c2["bank_accounts"][0]["id"])},
        files={"file": ("test.csv", csv_bytes, "text/csv")},
    )
    assert wrong_acct.status_code == 422
    assert wrong_acct.json()["code"] == "unknown_statement_account"

    # English Accept-Language translates warnings and error details cleanly.
    prev_en = write(
        client,
        "POST",
        f"/api/v1/companies/{c1['id']}/bank/kontoutskrifter/forhandsvis-csv",
        files={"file": ("test.csv", csv_bytes, "text/csv")},
        headers={"Accept-Language": "en"},
    )
    assert prev_en.status_code == 200, prev_en.text
    assert any("no balance column" in w.lower() for w in prev_en.json()["warnings"])

    bad_en = write(
        client,
        "POST",
        f"/api/v1/companies/{c1['id']}/bank/kontoutskrifter/forhandsvis-csv",
        files={"file": ("bad.pdf", b"%PDF-1.7\n", "application/pdf")},
        headers={"Accept-Language": "en"},
    )
    assert bad_en.status_code == 422
    assert "PDF" in bad_en.json()["detail"]
    assert "not a CSV file" in bad_en.json()["detail"]

    # Custom mapping JSON works through API
    custom_csv = b"X1,X2,X3\n2026-03-11,450.00,Custom\n"
    prev_custom = write(
        client,
        "POST",
        f"/api/v1/companies/{c1['id']}/bank/kontoutskrifter/forhandsvis-csv",
        data={
            "mapping_json": json.dumps(
                {
                    "delimiter": ",",
                    "date_column": "X1",
                    "amount_column": "X2",
                    "description_column": "X3",
                    "invert_amount_sign": True,
                }
            )
        },
        files={"file": ("custom.csv", custom_csv, "text/csv")},
    )
    assert prev_custom.status_code == 200, prev_custom.text
    assert prev_custom.json()["sample_lines"][0]["direction"] == "ut"
    assert prev_custom.json()["sample_lines"][0]["amount"] == "450.00"

    # Viewer (leser) cannot preview or import
    join_company(client, c1["id"], email="leser-csv@example.no", role="viewer")
    viewer_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{c1['id']}/bank/kontoutskrifter/forhandsvis-csv",
        files={"file": ("test.csv", csv_bytes, "text/csv")},
    )
    assert viewer_prev.status_code == 403

    # Re-login as owner and test agent key scopes: KEY_PREVIEW works without post, /csv holds 202.
    login_resp = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "kari@example.no", "password": PASSWORD},
    )
    assert login_resp.status_code == 200, login_resp.text
    header = agent_header(client, c1["id"], scopes=["read", "write"], approval_scopes=["post"])
    key_prev = client.post(
        f"/api/v1/companies/{c1['id']}/bank/kontoutskrifter/forhandsvis-csv",
        files={"file": ("test.csv", csv_bytes, "text/csv")},
        headers=header,
    )
    assert key_prev.status_code == 200, key_prev.text

    key_imp = client.post(
        f"/api/v1/companies/{c1['id']}/bank/kontoutskrifter/csv",
        data={"bank_account_id": str(c1["bank_accounts"][0]["id"])},
        files={"file": ("test.csv", csv_bytes, "text/csv")},
        headers={**header, "Myntos-Note": "Importerer%20CSV%20for%20mars"},
    )
    assert key_imp.status_code == 202, key_imp.text
    assert key_imp.json()["code"] == "approval_pending"
