"""Unit and API tests for brokerage trade-history CSV preview and VERD import (GAP-P11).

Covers:
- Pure CSV/TSV parsing: Nordnet UTF-16LE BOM tab-delimited (buys, sells,
  dividends paired with separate ``UTENLANDSK KILDESKATT`` rows, deposit/
  withdrawal skip pointing to ``1920 <-> 1960``, cancelled rows, English
  Nordnet exports, foreign currency FX conversion & missing-FX review flag).
- Generic Norwegian semicolon-delimited CSV with inline ``Kildeskatt``.
- Preview matching by ISIN first then normalized name, Rule 12 safe defaults
  (never silently granting ``fritaksmetoden`` on foreign/fund holdings or ENK),
  and duplicate detection (both external ref tag and manual-entry tuple match,
  without false-positiving a second distinct same-day trade).
- Atomic ``POST .../verdipapirer/csv/importer`` booking into journal ``VERD``:
  chronological buy-before-sell ordering, FIFO cost basis, kurtasje
  capitalization, ``1960`` brokerage account, GL reconciliation (``avstemt``),
  refusal when ``create_missing_securities=false``, idempotent re-import,
  rollback atomicity on oversell or closed financial year, and strict
  cross-company isolation (404 on foreign company or foreign ``security_id``).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from myntos.domain.verdipapirer import csv_import
from myntos.domain.verdipapirer.errors import InvalidOwnedSecurityError
from tests.conftest import register, write

ORGNR_A = "910000004"
ORGNR_B = "915933149"
DRIFT = "15062033158"
THIS_YEAR = utc_now().year
PREV_YEAR = THIS_YEAR - 1


def _nordnet_utf16le_sample(year: int) -> bytes:
    """Realistic Nordnet Norwegian export (UTF-16LE BOM, tab-delimited, newest-first)."""
    hdr = (
        "Id\tBokføringsdag\tHandelsdag\tPortefølje\tTransaksjonstype\tVerdipapir\tISIN\t"
        "Antall\tKurs\tAvgifter\tBeløp\tValuta\tVekslingskurs\tTransaksjonstekst\tMakuleringsdato"
    )
    rows = [
        f"NN-105\t{year}-05-20\t{year}-05-20\t112233\tUTENLANDSK KILDESKATT\tApple Inc.\t"
        "US0378331005\t0\t0\t0\t-600,00\tNOK\t1\tKildeskatt 15 %\t",
        f"NN-104\t{year}-05-20\t{year}-05-20\t112233\tUTBYTTE\tApple Inc.\tUS0378331005\t"
        "0\t0\t0\t4 000,00\tNOK\t1\tUtbytte Apple\t",
        f"NN-103\t{year}-04-12\t{year}-04-10\t112233\tSOLGT\tEquinor ASA\tNO0010096985\t"
        "120\t300,00\t40,00\t35 960,00\tNOK\t1\t\t",
        f"NN-999\t{year}-03-01\t{year}-03-01\t112233\tKJØPT\tEquinor ASA\tNO0010096985\t"
        f"50\t250,00\t29,00\t-12 529,00\tNOK\t1\tFeilordre\t{year}-03-01",
        f"NN-102\t{year}-02-03\t{year}-02-01\t112233\tKJØPT\tEquinor ASA\tNO0010096985\t"
        "100\t300,00\t50,00\t-30 050,00\tNOK\t1\tTranche 2\t",
        f"NN-101\t{year}-01-17\t{year}-01-15\t112233\tKJØPT\tEquinor ASA\tNO0010096985\t"
        "100\t200,00\t50,00\t-20 050,00\tNOK\t1\tTranche 1\t",
        f"NN-100\t{year}-01-10\t\t112233\tINNSKUDD\t\t\t0\t0\t0\t100 000,00\tNOK\t1\t"
        "Bankoverføring\t",
    ]
    return ("\n".join([hdr, *rows]) + "\n").encode("utf-16")


def _make_company(
    client: TestClient,
    *,
    email: str = "investor@example.no",
    orgnr: str = ORGNR_A,
    name: str = "Nordmann Invest AS",
    org_form: str = "AS",
    first_year: int = PREV_YEAR,
) -> dict[str, Any]:
    session = register(client, email)
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": name,
            "organisation_form": org_form,
            "first_financial_year": first_year,
            "bank_account": DRIFT,
        },
    )
    assert created.status_code == 201, created.text
    return cast(dict[str, Any], created.json())


def _add_nordnet(client: TestClient, company_id: int) -> str:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={
            "account": "Nordnet-11223344",
            "label": "Nordnet AF-konto",
            "account_kind": "aksjemegler",
            "currency": "NOK",
        },
    )
    assert res.status_code == 201, res.text
    broker = next(a for a in res.json()["bank_accounts"] if a["account_kind"] == "aksjemegler")
    return str(broker["ledger_account_number"])


# --- Pure parser unit tests --------------------------------------------------------


def test_parse_nordnet_utf16le_pairs_kildeskatt_and_skips_transfers() -> None:
    """UTF-16LE Nordnet TSV parses exact Decimals, pairs kildeskatt, skips deposits/cancelled."""
    res = csv_import.parse_broker_csv(_nordnet_utf16le_sample(THIS_YEAR))
    assert res.detected_broker == "nordnet"
    assert res.encoding == "utf-16-le"
    assert res.delimiter == "\t"
    assert res.total_raw_rows == 7
    # 7 raw rows -> 6 logical rows (UTBYTTE + UTENLANDSK KILDESKATT combined into 1).
    assert len(res.rows) == 6
    assert any("1920" in w and "1960" in w for w in res.warnings)

    deposit = next(r for r in res.rows if r.event_kind == "cash_transfer")
    assert deposit.status == "skipped"
    assert deposit.skip_reason is not None and "1920 <-> 1960" in deposit.skip_reason

    cancelled = next(r for r in res.rows if r.external_id == "NN-999")
    assert cancelled.status == "skipped"
    assert cancelled.skip_reason is not None and "Makulert" in cancelled.skip_reason

    buys = [r for r in res.rows if r.event_kind == "kjop"]
    assert len(buys) == 2
    assert buys[0].gross_amount == Decimal("20000.00")
    assert buys[0].fee_amount == Decimal("50.00")
    assert buys[0].net_amount == Decimal("20050.00")
    assert buys[1].gross_amount == Decimal("30000.00")

    sale = next(r for r in res.rows if r.event_kind == "salg")
    assert sale.quantity == Decimal("120.000000")
    assert sale.gross_amount == Decimal("36000.00")
    assert sale.fee_amount == Decimal("40.00")
    assert sale.net_amount == Decimal("35960.00")

    div = next(r for r in res.rows if r.event_kind == "utbytte")
    assert div.combined_withholding_tax is True
    assert len(div.source_row_numbers) == 2
    assert div.gross_amount == Decimal("4000.00")
    assert div.withholding_tax == Decimal("600.00")
    assert div.net_amount == Decimal("3400.00")


def test_parse_generic_semicolon_csv_with_inline_kildeskatt_and_fx() -> None:
    """Generic semicolon UTF-8 BOM CSV with inline kildeskatt, FX rate, and missing-FX warning."""
    raw = (
        "\ufeffDato;Type;Navn;ISIN;Antall;Kurs;Kurtasje;Beløp;Kildeskatt;Valuta;Vekslingskurs\n"
        f"15.02.{THIS_YEAR};Kjøp;DNB Bank ASA;NO0010161896;50;210,00;29,00;10 500,00;0;NOK;1\n"
        f"20.05.{THIS_YEAR};Utbytte;DNB Bank ASA;NO0010161896;0;0;0;850,00;127,50;NOK;1\n"
        f"01.06.{THIS_YEAR};Buy;Microsoft Corp;US5949181045;10;400.00;5.00;4005.00;0;USD;10,50\n"
        f"05.06.{THIS_YEAR};Buy;Nvidia Corp;US67066G1040;5;120.00;1.00;601.00;0;USD;\n"
        f"10.06.{THIS_YEAR};Uttak;;;0;0;0;-5 000,00;0;NOK;1\n"
    ).encode()
    res = csv_import.parse_broker_csv(raw)
    assert res.detected_broker == "generisk_csv"
    assert res.delimiter == ";"
    assert res.encoding == "utf-8-sig"

    dnb_buy = next(r for r in res.rows if r.isin == "NO0010161896" and r.event_kind == "kjop")
    assert dnb_buy.gross_amount == Decimal("10500.00")
    assert dnb_buy.fee_amount == Decimal("29.00")
    assert dnb_buy.net_amount == Decimal("10529.00")

    dnb_div = next(r for r in res.rows if r.isin == "NO0010161896" and r.event_kind == "utbytte")
    assert dnb_div.gross_amount == Decimal("850.00")
    assert dnb_div.withholding_tax == Decimal("127.50")
    assert dnb_div.net_amount == Decimal("722.50")

    msft = next(r for r in res.rows if r.isin == "US5949181045")
    assert msft.status == "ready"
    assert msft.gross_amount == Decimal("42000.00")
    assert msft.fee_amount == Decimal("52.50")
    assert msft.net_amount == Decimal("42052.50")

    nvda = next(r for r in res.rows if r.isin == "US67066G1040")
    assert nvda.status == "needs_review"
    assert nvda.needs_review is True
    assert any("Vekslingskurs" in w for w in nvda.warnings)


def test_parse_nordnet_english_export_and_rejects_bad_files() -> None:
    """English Nordnet TSV pairs DIVIDEND + WITHHOLDING TAX; bad/binary files are refused."""
    en_tsv = (
        "Id\tAccounting date\tTrade date\tTransaction type\tSecurity\tISIN\tQuantity\tPrice\t"
        "Charges\tAmount\tCurrency\tExchange rate\n"
        f"E1\t{THIS_YEAR}-01-10\t\tDEPOSIT\t\t\t0\t0\t0\t50000.00\tNOK\t1\n"
        f"E2\t{THIS_YEAR}-01-15\t{THIS_YEAR}-01-15\tBUY\tKLP AksjeGlobal Indeks\tNO0010776958\t"
        "10\t1000.00\t0.00\t-10000.00\tNOK\t1\n"
        f"E3\t{THIS_YEAR}-05-10\t{THIS_YEAR}-05-10\tDIVIDEND\tApple Inc\tUS0378331005\t"
        "0\t0\t0\t100.00\tUSD\t10.50\n"
        f"E4\t{THIS_YEAR}-05-10\t{THIS_YEAR}-05-10\tWITHHOLDING TAX\tApple Inc\tUS0378331005\t"
        "0\t0\t0\t-15.00\tUSD\t10.50\n"
    ).encode()
    res = csv_import.parse_broker_csv(en_tsv)
    assert res.detected_broker == "nordnet"
    div = next(r for r in res.rows if r.event_kind == "utbytte")
    assert div.combined_withholding_tax is True
    assert div.gross_amount == Decimal("1050.00")
    assert div.withholding_tax == Decimal("157.50")
    assert div.net_amount == Decimal("892.50")

    with pytest.raises(InvalidOwnedSecurityError, match="tom"):
        csv_import.parse_broker_csv(b"   \n")
    with pytest.raises(InvalidOwnedSecurityError, match="PDF"):
        csv_import.parse_broker_csv(b"%PDF-1.7 fake")
    with pytest.raises(InvalidOwnedSecurityError, match="Excel"):
        csv_import.parse_broker_csv(b"PK\x03\x04 fake xlsx")
    with pytest.raises(InvalidOwnedSecurityError, match="kolonneoverskrift"):
        csv_import.parse_broker_csv(b"foo;bar;baz\n1;2;3\n")


# --- End-to-end API tests ----------------------------------------------------------


def test_nordnet_csv_preview_import_fifo_gl_reconciliation_and_dedup(client: TestClient) -> None:
    """Full Nordnet UTF-16LE flow: preview, ISIN match, new security creation, FIFO GL & dedup."""
    company = _make_company(client)
    cid = company["id"]
    broker_gl = _add_nordnet(client, cid)
    assert broker_gl == "1960"

    # Transfer 100 000 kr to 1960 manually (as guided for INNSKUDD).
    tr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/overforing",
        json={
            "occurred_on": f"{THIS_YEAR}-01-10",
            "from_account": "1920",
            "to_account": "1960",
            "amount": "100000.00",
        },
    )
    assert tr.status_code == 201, tr.text

    # Pre-register Equinor ASA (matched by ISIN) while leaving Apple Inc. unregistered.
    eq = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "Equinor ASA",
            "isin": "NO0010096985",
            "account_code": "1350",
            "broker_account_number": "1960",
            "fritaksmetoden_eligible": True,
        },
    )
    assert eq.status_code == 201, eq.text
    eq_id = eq.json()["id"]

    # 1. Preview UTF-16LE Nordnet TSV.
    csv_bytes = _nordnet_utf16le_sample(THIS_YEAR)
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/csv/forhandsvis",
        files={"file": ("nordnet.csv", csv_bytes, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    pdata = prev.json()
    assert pdata["detected_broker"] == "nordnet"
    assert pdata["default_cash_account_code"] == "1960"
    assert pdata["ready_count"] == 4
    assert pdata["skipped_count"] == 2
    assert pdata["duplicate_count"] == 0
    assert len(pdata["new_securities"]) == 1
    apple_new = pdata["new_securities"][0]
    assert apple_new["isin"] == "US0378331005"
    assert apple_new["country_code"] == "US"
    assert apple_new["suggested_security_type"] == "aksje_utenlandsk"
    # Rule 12: non-EEA US stock MUST default to fritaksmetoden_eligible=False!
    assert apple_new["suggested_fritaksmetoden_eligible"] is False

    ready_rows = [r for r in pdata["rows"] if r["status"] == "ready"]
    assert all(r["matched_security_id"] == eq_id for r in ready_rows if r["isin"] == "NO0010096985")
    apple_row = next(r for r in ready_rows if r["isin"] == "US0378331005")
    assert apple_row["matched_security_id"] is None
    assert apple_row["will_create_security"] is True
    assert apple_row["combined_withholding_tax"] is True
    assert Decimal(apple_row["withholding_tax"]) == Decimal("600.00")

    import_payload_rows = [
        {
            "row_index": r["row_index"],
            "event_kind": r["event_kind"],
            "event_date": r["event_date"],
            "security_id": r["matched_security_id"],
            "security_name": r["security_name"],
            "isin": r["isin"],
            "security_type": r["suggested_security_type"],
            "account_code": r["suggested_account_code"],
            "country_code": r["suggested_country_code"],
            "fritaksmetoden_eligible": r["suggested_fritaksmetoden_eligible"],
            "quantity": r["quantity"],
            "gross_amount": r["gross_amount"],
            "fee_amount": r["fee_amount"],
            "withholding_tax": r["withholding_tax"],
            "external_id": r["external_id"],
            "note": r["note"],
        }
        for r in ready_rows
    ]

    # 2. Refuses silently creating Apple when create_missing_securities=False (Rule 12).
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/csv/importer",
        json={"rows": import_payload_rows, "create_missing_securities": False},
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "invalid_owned_security"

    # 3. Confirm import with create_missing_securities=True (even if sent newest-first!).
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/csv/importer",
        json={
            "rows": list(reversed(import_payload_rows)),
            "create_missing_securities": True,
            "cost_method": "fifo",
        },
    )
    assert imp.status_code == 201, imp.text
    idata = imp.json()
    assert idata["journal"] == "VERD"
    assert idata["cash_account_code"] == "1960"
    assert idata["imported_count"] == 4
    assert idata["skipped_duplicates"] == 0
    assert len(idata["created_securities"]) == 1
    assert idata["created_securities"][0]["isin"] == "US0378331005"
    assert idata["created_securities"][0]["fritaksmetoden_eligible"] is False

    # 4. Verify exact FIFO cost basis, 1960 cash balance, and 1350 GL reconciliation!
    # 1960 = 100 000 - 20 050 - 30 050 + 35 960 + (4 000 - 600) = 89 260.00.
    # Equinor FIFO sale 120 shares: 100*200.50 + 20*300.50 = 26 060 -> remaining 80 shares, 24 040.
    ov = client.get(f"/api/v1/companies/{cid}/verdipapirer/oversikt", params={"aar": THIS_YEAR})
    assert ov.status_code == 200, ov.text
    nordnet_bal = next(
        b for b in ov.json()["broker_accounts"] if b["ledger_account_number"] == "1960"
    )
    assert Decimal(nordnet_bal["gl_balance"]) == Decimal("89260.00")
    recon = next(r for r in ov.json()["gl_reconciliation"] if r["account_number"] == "1350")
    assert recon["status"] == "avstemt"
    assert Decimal(recon["gl_balance"]) == Decimal("24040.00")
    assert Decimal(recon["register_book_value"]) == Decimal("24040.00")

    secs = client.get(f"/api/v1/companies/{cid}/verdipapirer").json()["securities"]
    eq_after = next(s for s in secs if s["id"] == eq_id)
    assert Decimal(eq_after["quantity"]) == Decimal("80")
    assert Decimal(eq_after["acquisition_cost"]) == Decimal("24040.00")
    assert Decimal(eq_after["realized_gain_loss"]) == Decimal("9900.00")

    # 5. Re-uploading the same CSV marks all 4 events as already_imported=True / duplicate!
    prev2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/csv/forhandsvis",
        files={"file": ("nordnet.csv", csv_bytes, "text/csv")},
    )
    assert prev2.status_code == 200, prev2.text
    assert prev2.json()["ready_count"] == 0
    assert prev2.json()["duplicate_count"] == 4
    assert all(
        r["already_imported"] is True for r in prev2.json()["rows"] if r["status"] == "duplicate"
    )

    # 6. Re-importing same payload is idempotent (0 posted, 4 skipped_duplicates).
    imp2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/csv/importer",
        json={"rows": import_payload_rows, "create_missing_securities": True},
    )
    assert imp2.status_code == 201, imp2.text
    assert imp2.json()["imported_count"] == 0
    assert imp2.json()["skipped_duplicates"] == 4


def test_duplicate_detection_matches_manual_booking_without_false_positive_on_second_trade(
    client: TestClient,
) -> None:
    """Manual booking is caught by tuple fingerprint, while a 2nd identical trade stays ready."""
    company = _make_company(client)
    cid = company["id"]
    sec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={"security_type": "aksje_norsk", "name": "Orkla ASA", "account_code": "1350"},
    ).json()
    sid = sec["id"]

    # Manually book one 10-share buy on THIS_YEAR-03-10 for 800 + 29 = 829 kr (no external_id).
    b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{sid}/kjop",
        json={
            "event_date": f"{THIS_YEAR}-03-10",
            "quantity": "10",
            "gross_amount": "800.00",
            "fee_amount": "29.00",
        },
    )
    assert b.status_code == 201, b.text

    # Upload CSV with TWO identical 10-share buys (by normalized name without "ASA"):
    # first matches the existing manual entry; second must remain ready!
    raw = (
        "Dato;Type;Navn;Antall;Kurs;Kurtasje;Beløp;Valuta\n"
        f"{THIS_YEAR}-03-10;Kjøp;Orkla;10;80,00;29,00;-829,00;NOK\n"
        f"{THIS_YEAR}-03-10;Kjøp;Orkla;10;80,00;29,00;-829,00;NOK\n"
    ).encode()
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/csv/forhandsvis",
        files={"file": ("orkla.csv", raw, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["duplicate_count"] == 1
    assert prev.json()["ready_count"] == 1
    assert all(r["matched_security_id"] == sid for r in prev.json()["rows"])


def test_atomic_rollback_on_oversell_and_cross_company_isolation(client: TestClient) -> None:
    """Failed row rolls back entire batch (zero securities/vouchers), and cross-company gets 404."""
    comp_a = _make_company(client, email="a@example.no", orgnr=ORGNR_A, name="Alpha AS")
    cid_a = comp_a["id"]

    # Batch where row 1 creates a new security + buys 10 shares, row 2 tries to sell 50 -> 422.
    bad_batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/verdipapirer/csv/importer",
        json={
            "create_missing_securities": True,
            "rows": [
                {
                    "row_index": 1,
                    "event_kind": "kjop",
                    "event_date": f"{THIS_YEAR}-02-01",
                    "security_name": "Telenor ASA",
                    "isin": "NO0010063308",
                    "quantity": "10",
                    "gross_amount": "1200.00",
                    "fee_amount": "29.00",
                },
                {
                    "row_index": 2,
                    "event_kind": "salg",
                    "event_date": f"{THIS_YEAR}-02-15",
                    "security_name": "Telenor ASA",
                    "isin": "NO0010063308",
                    "quantity": "50",
                    "gross_amount": "6500.00",
                    "fee_amount": "29.00",
                },
            ],
        },
    )
    assert bad_batch.status_code == 422, bad_batch.text
    # Entire savepoint rolled back: Telenor ASA must NOT exist in Company A's register!
    secs_a = client.get(f"/api/v1/companies/{cid_a}/verdipapirer").json()["securities"]
    assert secs_a == []

    # Create a real security in Company A so Company B can attempt to smuggle its ID.
    sec_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/verdipapirer",
        json={"security_type": "aksje_norsk", "name": "Hemmelig AS", "account_code": "1350"},
    ).json()
    sec_a_id = sec_a["id"]

    # Register separate user & Company B.
    comp_b = _make_company(client, email="b@example.no", orgnr=ORGNR_B, name="Beta AS")
    cid_b = comp_b["id"]

    # 1. Company B cannot call Company A's preview or import endpoints -> 404.
    r_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/verdipapirer/csv/forhandsvis",
        files={"file": ("test.csv", b"Dato;Type;Navn\n2026-01-01;Kjop;X\n", "text/csv")},
    )
    assert r_prev.status_code == 404, r_prev.text

    r_imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/verdipapirer/csv/importer",
        json={
            "rows": [
                {
                    "row_index": 1,
                    "event_kind": "kjop",
                    "event_date": f"{THIS_YEAR}-02-01",
                    "security_name": "X",
                    "quantity": "1",
                    "gross_amount": "100.00",
                }
            ]
        },
    )
    assert r_imp.status_code == 404, r_imp.text

    # 2. Company B smuggling Company A's security_id into Company B's import -> 404!
    smuggle = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/verdipapirer/csv/importer",
        json={
            "rows": [
                {
                    "row_index": 1,
                    "event_kind": "kjop",
                    "event_date": f"{THIS_YEAR}-02-01",
                    "security_id": sec_a_id,
                    "quantity": "1",
                    "gross_amount": "100.00",
                }
            ]
        },
    )
    assert smuggle.status_code == 404, smuggle.text
    assert smuggle.json()["code"] == "owned_security_not_found"


def test_enk_company_defaults_fritaksmetoden_false_even_for_norwegian_share(
    client: TestClient,
) -> None:
    """Rule 12: ENK never gets fritaksmetoden_eligible=True suggested for Norwegian shares."""
    enk = _make_company(
        client, email="enk@example.no", orgnr=ORGNR_A, name="Ola Nordmann ENK", org_form="ENK"
    )
    raw = (
        f"Dato;Type;Verdipapir;ISIN;Antall;Kurs;Kurtasje;Beløp;Valuta\n"
        f"{THIS_YEAR}-03-01;Kjøp;Equinor ASA;NO0010096985;10;280,00;29,00;-2829,00;NOK\n"
    ).encode()
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{enk['id']}/verdipapirer/csv/forhandsvis",
        files={"file": ("enk.csv", raw, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["new_securities"][0]["suggested_fritaksmetoden_eligible"] is False
