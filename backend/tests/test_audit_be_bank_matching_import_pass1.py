"""Regression tests for Pass 1 audit of ``be-bank-matching-import``."""

from __future__ import annotations

import csv
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.core.clock import utc_now
from myntos.db.session import get_session
from myntos.domain.bank import camt, csv_import, matching, ocr, pdf_import
from myntos.domain.bank.errors import InvalidBankStatementError, InvalidOcrFileError
from myntos.domain.bank.payment_models import BankPaymentInstruction, OcrImportFile
from myntos.domain.bank.service import _booking_guards
from myntos.domain.bank.service import _common as bank_common
from myntos.domain.bank.service import dedup as bank_dedup
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Account, Company
from tests.conftest import PASSWORD, register, write

FIXTURES = Path(__file__).parent / "fixtures" / "bank"
MARCH = (FIXTURES / "camt053_v02_mars.xml").read_bytes()

ACCOUNT_A = "15062033158"
ACCOUNT_B = "12345678903"
ORGNR_A = "910000004"
ORGNR_B = "910000012"
YEAR = 2026


def _minimal_pdf() -> bytes:
    """Minimal valid single-page PDF with digital text."""
    stream = b"BT /F1 11 Tf 50 760 Td (DNB Kontoutskrift 1506.20.33158) Tj ET"
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [4 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        (
            b"4 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents 5 0 R >> endobj\n"
        ),
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode() + stream + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _create_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str,
    name: str,
    bank_account: str = ACCOUNT_A,
) -> dict[str, Any]:
    session = register(client, email)
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": YEAR,
            "vat_registered": True,
            "bank_account": bank_account,
        },
    )
    assert resp.status_code == 201, resp.text
    return cast(dict[str, Any], resp.json())


def _import_march(client: TestClient, company_id: int) -> list[dict[str, Any]]:
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bank/kontoutskrifter",
        files={"file": ("mars.xml", MARCH, "application/xml")},
    )
    assert imp.status_code == 201, imp.text
    resp = client.get(f"/api/v1/companies/{company_id}/bank/linjer")
    assert resp.status_code == 200, resp.text
    return cast(list[dict[str, Any]], resp.json())


# --- 1. update_bank_account_gl_mapping blocks locked & cash accounts ----------


@pytest.mark.asyncio
async def test_gl_mapping_refuses_locked_control_and_cash_accounts(client: TestClient) -> None:
    company = _create_company(client, email="gl-map@example.no", orgnr=ORGNR_A, name="Map AS")
    cid = company["id"]
    ba_id = company["bank_accounts"][0]["id"]

    # 1900 (CASH_ACCOUNT) must be refused with 422.
    cash_resp = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/betalinger/bankkonto/{ba_id}/hovedbokskonto",
        json={"ledger_account_number": "1900"},
    )
    assert cash_resp.status_code == 422, cash_resp.text

    # Locked system/subledger/VAT control accounts must be refused (409 account_in_use)
    # and MUST NOT be mutated to is_bank_account=True.
    for locked_number in ("1500", "2400", "2740"):
        resp = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/betalinger/bankkonto/{ba_id}/hovedbokskonto",
            json={"ledger_account_number": locked_number},
        )
        assert resp.status_code == 409, f"{locked_number}: {resp.status_code} {resp.text}"
        assert resp.json()["code"] == "account_in_use"

    app = cast(FastAPI, client.app)
    async for db in app.dependency_overrides[get_session]():
        for locked_number in ("1500", "2400", "2740"):
            acc = await db.scalar(
                select(Account).where(
                    Account.company_id == cid, Account.account_number == locked_number
                )
            )
            assert acc is not None
            assert acc.is_bank_account is False
        break


# --- 2. matching.extract_foreign_amounts huge-digit DoS protection ------------


def test_matching_extract_foreign_amounts_ignores_oversized_digits() -> None:
    huge = f"Varekjøp EUR {'9' * 35}.00 hos Butikk AS"
    assert matching.extract_foreign_amounts(huge) == []
    assert matching.extract_foreign_amounts("Varekjøp EUR 158.78 Kurs: 11.40") == [
        ("EUR", Decimal("158.78"))
    ]


# --- 3. CSV NUL bytes past 4096 & csv.Error hardening -------------------------


def test_csv_nul_byte_past_4096_and_csv_error_raise_domain_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    header = b"Dato;Forklaring;Belop\n"
    padding_row = b"2026-03-01;Vanlig betaling med lang tekst for utfylling av buffer;-10,00\n"
    payload = header + (padding_row * 80) + b"2026-03-02;Med NUL\x00etter 4096;-25,00\n"
    assert payload.index(b"\x00") > 4096
    with pytest.raises(InvalidBankStatementError):
        csv_import.parse_csv(payload)

    def _boom_reader(*_args: Any, **_kwargs: Any) -> Any:
        def _gen() -> Any:
            raise csv.Error("field larger than field limit")
            yield []  # pragma: no cover

        return _gen()

    valid_csv = b"Dato;Forklaring;Belop\n2026-03-01;Test;-10,00\n"
    monkeypatch.setattr(csv, "reader", _boom_reader)
    with pytest.raises(InvalidBankStatementError):
        csv_import.parse_csv(valid_csv)
    with pytest.raises(InvalidBankStatementError):
        csv_import.parse_csv(valid_csv, mapping=csv_import.CsvColumnMapping(skip_rows=0))


# --- 4. camt.053 zero-amount booked entry & PRCD date.max overflow ------------


def test_camt_refuses_zero_amount_entry_and_prcd_max_date_overflow() -> None:
    zero_entry_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02">'
        "<BkToCstmrStmt><Stmt><Id>S-ZERO</Id>"
        f"<Acct><Id><Othr><Id>{ACCOUNT_A}</Id></Othr></Id><Ccy>NOK</Ccy></Acct>"
        "<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy='NOK'>100.00</Amt>"
        "<CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-03-01</Dt></Dt></Bal>"
        "<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy='NOK'>100.00</Amt>"
        "<CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-03-31</Dt></Dt></Bal>"
        "<Ntry><Amt Ccy='NOK'>0.00</Amt><CdtDbtInd>CRDT</CdtDbtInd>"
        "<Sts>BOOK</Sts><BookgDt><Dt>2026-03-10</Dt></BookgDt></Ntry>"
        "</Stmt></BkToCstmrStmt></Document>"
    ).encode()
    with pytest.raises(InvalidBankStatementError):
        camt.parse(zero_entry_xml)

    prcd_max_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02">'
        "<BkToCstmrStmt><Stmt><Id>S-MAX</Id>"
        f"<Acct><Id><Othr><Id>{ACCOUNT_A}</Id></Othr></Id><Ccy>NOK</Ccy></Acct>"
        "<Bal><Tp><CdOrPrtry><Cd>PRCD</Cd></CdOrPrtry></Tp><Amt Ccy='NOK'>0.00</Amt>"
        "<CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>9999-12-31</Dt></Dt></Bal>"
        "<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy='NOK'>0.00</Amt>"
        "<CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>9999-12-31</Dt></Dt></Bal>"
        "</Stmt></BkToCstmrStmt></Document>"
    ).encode()
    with pytest.raises(InvalidBankStatementError):
        camt.parse(prcd_max_xml)


# --- 5. Non-NOK camt.054 refused at parse and settlement time -----------------


@pytest.mark.asyncio
async def test_camt054_refuses_foreign_currency_and_legacy_non_nok_item_not_settled(
    client: TestClient,
) -> None:
    eur_camt054 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.054.001.04">'
        "<BkToCstmrDbtCdtNtfctn><GrpHdr><MsgId>EUR-054</MsgId></GrpHdr>"
        f"<Ntfctn><Id>N1</Id><Acct><Id><Othr><Id>{ACCOUNT_A}</Id></Othr></Id></Acct>"
        "<Ntry><Amt Ccy='EUR'>100.00</Amt><CdtDbtInd>CRDT</CdtDbtInd>"
        "<Sts>BOOK</Sts><BookgDt><Dt>2026-03-10</Dt></BookgDt>"
        "<NtryDtls><TxDtls><Amt Ccy='EUR'>100.00</Amt>"
        "<RmtInf><Strd><CdtrRefInf><Ref>00012345</Ref></CdtrRefInf></Strd></RmtInf>"
        "</TxDtls></NtryDtls></Ntry>"
        "</Ntfctn></BkToCstmrDbtCdtNtfctn></Document>"
    ).encode()
    with pytest.raises(InvalidOcrFileError):
        ocr.parse_ocr_file(eur_camt054)

    # Also verify defense-in-depth on any legacy non-NOK item already stored in items_json.
    company = _create_company(client, email="ocr-fx@example.no", orgnr=ORGNR_A, name="OCR FX AS")
    cid = company["id"]
    app = cast(FastAPI, client.app)
    async for db in app.dependency_overrides[get_session]():
        comp = await db.get(Company, cid)
        assert comp is not None
        doc = SalesDocument(
            company_id=cid,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTSTEDT,
            document_number="2026-0001",
            issue_date=date(YEAR, 3, 1),
            due_date=date(YEAR, 3, 15),
            buyer_name="Kunde AS",
            seller_name="OCR FX AS",
            currency_code="NOK",
            payment_reference="00012345",
            issued_at=utc_now(),
        )
        db.add(doc)
        rec = OcrImportFile(
            company_id=cid,
            filename="legacy-eur.xml",
            file_format="camt054",
            byte_size=10,
            sha256="a" * 64,
            storage_key="ocr/legacy-eur.xml",
            status="importert",
            total_count=1,
            matched_count=0,
            settled_count=0,
            total_amount=Decimal("100.00"),
            items_json=[
                {
                    "index": 0,
                    "payment_date": f"{YEAR}-03-10",
                    "amount": "100.00",
                    "currency": "EUR",
                    "direction": "inn",
                    "kid": "00012345",
                    "payer_name": "Kunde AS",
                    "payer_account": None,
                    "remittance": None,
                    "reference": "R1",
                    "settled_voucher_id": None,
                    "settled_voucher_no": None,
                    "settled_document_id": None,
                }
            ],
        )
        db.add(rec)
        await db.flush()
        items, matched_cnt, _ = await ocr._evaluate_items(
            db, company=comp, raw_items=rec.items_json
        )
        assert matched_cnt == 0
        assert items[0].match_status == "ukjent_kid"
        with pytest.raises(InvalidOcrFileError):
            await ocr.settle_ocr_import(db, company=comp, ocr_file_id=rec.id, user_id=None)
        break


# --- 6. Bank rules huge-exponent Decimal & batch 404 isolation ----------------


def test_bank_rules_huge_exponent_and_batch_foreign_id_isolation(client: TestClient) -> None:
    comp_a = _create_company(client, email="rule-a@example.no", orgnr=ORGNR_A, name="Regel A AS")
    cid_a = comp_a["id"]

    # Huge exponent in min_amount / max_amount must return 422, never 500.
    huge_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/bank/regler",
        json={
            "name": "Huge",
            "direction": "ut",
            "match_text": "gebyr",
            "min_amount": "1e1000",
            "type_code": "bankgebyr",
        },
    )
    assert huge_resp.status_code == 422, huge_resp.text
    assert huge_resp.json()["code"] == "invalid_bank_rule"

    # Batch rule apply: own locked-period line + foreign company's line/rule must answer 404.
    lines_a = _import_march(client, cid_a)
    own_line_id = lines_a[0]["id"]
    rule_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/bank/regler",
        json={
            "name": "Gebyr",
            "direction": "ut",
            "match_text": "gebyr",
            "type_code": "bankgebyr",
        },
    ).json()
    # Lock March 2026 on Company A so hitting period lock first would have raised 409.
    lock_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/periodelas/laas",
        json={"aar": YEAR, "maaned": 3, "notat": "Låst mars"},
    )
    assert lock_resp.status_code in (200, 201), lock_resp.text

    comp_b = _create_company(client, email="rule-b@example.no", orgnr=ORGNR_B, name="Regel B AS")
    cid_b = comp_b["id"]
    lines_b = _import_march(client, cid_b)
    foreign_line_id = lines_b[0]["id"]
    rule_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/bank/regler",
        json={
            "name": "Gebyr B",
            "direction": "ut",
            "match_text": "gebyr",
            "type_code": "bankgebyr",
        },
    ).json()

    # Re-login as Company A's user.
    login_a = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "rule-a@example.no", "password": PASSWORD},
    )
    assert login_a.status_code == 200

    # Foreign line_id in batch alongside own locked-period line -> 404 (never 409).
    batch_foreign_line = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/bank/regler/bokfor-forslag",
        json={
            "items": [
                {"line_id": own_line_id, "rule_id": rule_a["id"]},
                {"line_id": foreign_line_id, "rule_id": rule_a["id"]},
            ]
        },
    )
    assert batch_foreign_line.status_code == 404, batch_foreign_line.text
    assert batch_foreign_line.json()["code"] == "bank_line_not_found"

    # Foreign rule_id in batch alongside own locked-period line -> 404 (never 409).
    batch_foreign_rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/bank/regler/bokfor-forslag",
        json={
            "items": [
                {"line_id": own_line_id, "rule_id": rule_b["id"]},
            ]
        },
    )
    assert batch_foreign_rule.status_code == 404, batch_foreign_rule.text
    assert batch_foreign_rule.json()["code"] == "bank_rule_not_found"


# --- 7. PDF/CSV Decimal huge exponents & sub-øre 0.004 override ---------------


def test_pdf_and_csv_huge_exponents_and_sub_ore_override_return_422(client: TestClient) -> None:
    assert pdf_import.verify_balances(Decimal("1e1000"), Decimal("1e1000"), ()) is False
    assert pdf_import.verify_balances(Decimal("NaN"), Decimal("0.00"), ()) is False

    company = _create_company(client, email="pdf-dec@example.no", orgnr=ORGNR_A, name="PDF Dec AS")
    cid = company["id"]
    ba_id = company["bank_accounts"][0]["id"]
    pdf_bytes = _minimal_pdf()

    # Sub-øre 0.004 override must return 422 invalid_bank_statement (not 409 IntegrityError).
    sub_ore = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/pdf",
        files={"file": ("subore.pdf", pdf_bytes, "application/pdf")},
        data={
            "bank_account_id": str(ba_id),
            "transactions_json": json.dumps(
                [{"booking_date": f"{YEAR}-03-10", "direction": "inn", "amount": "0.004"}]
            ),
        },
    )
    assert sub_ore.status_code == 422, sub_ore.text
    assert sub_ore.json()["code"] == "invalid_bank_statement"

    # Huge exponent opening_balance must return 422 invalid_bank_statement (not 500).
    huge_bal = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/pdf",
        files={"file": ("hugebal.pdf", pdf_bytes, "application/pdf")},
        data={
            "bank_account_id": str(ba_id),
            "opening_balance": "1e1000",
            "closing_balance": "1e1000",
            "transactions_json": json.dumps(
                [{"booking_date": f"{YEAR}-03-10", "direction": "inn", "amount": "100.00"}]
            ),
        },
    )
    assert huge_bal.status_code == 422, huge_bal.text
    assert huge_bal.json()["code"] == "invalid_bank_statement"

    # Huge exponent exchange_rate on CSV preview & PDF preview returns 422.
    csv_bytes = b"Dato;Forklaring;Belop\n2026-03-10;Kunde;100,00\n"
    huge_csv_fx = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter/forhandsvis-csv",
        files={"file": ("fx.csv", csv_bytes, "text/csv")},
        data={"exchange_rate": "1e1000"},
    )
    assert huge_csv_fx.status_code == 422, huge_csv_fx.text
    assert huge_csv_fx.json()["code"] == "invalid_bank_statement"

    huge_pdf_fx = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/pdf/forhandsvis",
        files={"file": ("fx.pdf", pdf_bytes, "application/pdf")},
        data={"exchange_rate": "1e1000"},
    )
    assert huge_pdf_fx.status_code == 422, huge_pdf_fx.text
    assert huge_pdf_fx.json()["code"] == "invalid_bank_statement"


# --- 8. Multi-match & composite huge-exponent Decimal returns 422 -------------


def test_multi_match_and_composite_huge_exponent_returns_422(client: TestClient) -> None:
    company = _create_company(client, email="mm-dec@example.no", orgnr=ORGNR_A, name="MM Dec AS")
    cid = company["id"]
    lines = _import_march(client, cid)
    inn_line = next(ln for ln in lines if ln["direction"] == "inn")

    mm_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{inn_line['id']}/flere-fakturaer",
        json={"allocations": [{"document_id": 999999, "amount": "1e100"}]},
    )
    assert mm_resp.status_code == 422, mm_resp.text
    assert mm_resp.json()["code"] == "invalid_amount"

    comp_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{inn_line['id']}/sammensatt",
        json={
            "description": "Huge composite",
            "lines": [
                {"type_code": "salg_hoy_sats", "gross_amount": "1e100"},
                {"type_code": "bankgebyr", "gross_amount": "10.00"},
            ],
        },
    )
    assert comp_resp.status_code == 422, comp_resp.text
    assert comp_resp.json()["code"] == "invalid_amount"


# --- 9 & 10. confirm_match & batch transfers 404 isolation --------------------


def test_confirm_match_and_batch_transfers_return_404_for_foreign_ids_even_when_locked(
    client: TestClient,
) -> None:
    comp_a = _create_company(client, email="iso-a@example.no", orgnr=ORGNR_A, name="Iso A AS")
    cid_a = comp_a["id"]
    lines_a = _import_march(client, cid_a)
    line_a = lines_a[0]

    # Lock March 2026 on Company A.
    assert write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/periodelas/laas",
        json={"aar": YEAR, "maaned": 3, "notat": "Låst mars"},
    ).status_code in (200, 201)

    comp_b = _create_company(client, email="iso-b@example.no", orgnr=ORGNR_B, name="Iso B AS")
    cid_b = comp_b["id"]
    lines_b = _import_march(client, cid_b)
    foreign_line_id = lines_b[0]["id"]
    voucher_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{YEAR}-03-14",
            "gross_amount": "1250.00",
            "description": "Bilag B",
        },
    ).json()

    # Re-login as Company A's user.
    assert (
        write(
            client,
            "POST",
            "/api/v1/auth/login",
            json={"email": "iso-a@example.no", "password": PASSWORD},
        ).status_code
        == 200
    )

    # confirm_match with foreign voucher_id on a locked-period line must answer 404 (never 409).
    confirm_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/bank/linjer/{line_a['id']}/avstemming",
        json={"voucher_id": voucher_b["id"]},
    )
    assert confirm_resp.status_code == 404, confirm_resp.text
    assert confirm_resp.json()["code"] == "voucher_not_found"

    # reconcile_internal_transfers_batch with foreign line_id alongside own locked line -> 404.
    xfer_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/bank/overforinger/masse",
        json={"pairs": [{"from_line_id": line_a["id"], "to_line_id": foreign_line_id}]},
    )
    assert xfer_resp.status_code == 404, xfer_resp.text
    assert xfer_resp.json()["code"] == "bank_line_not_found"


# --- 11. parse_fx_rate non-finite & huge exponent protection ------------------


def test_parse_fx_rate_rejects_non_finite_and_huge_exponents() -> None:
    for bad in ("Infinity", "-Infinity", "NaN", "1e1000", "0", "-1.5", ""):
        assert _booking_guards.parse_fx_rate(bad) is None
    assert _booking_guards.parse_fx_rate("11,45") == Decimal("11.45")

    instr = BankPaymentInstruction(
        company_id=1,
        provider="ztl",
        kind="cross_border",
        end_to_end_id="E2E-INF",
        source_account=ACCOUNT_A,
        source_currency="NOK",
        creditor_name="Foreign AB",
        creditor_account="SE1234567890",
        creditor_country="SE",
        amount=Decimal("100.00"),
        currency="EUR",
        due_date=date(YEAR, 3, 10),
        exchange_rate="Infinity",
    )
    assert _booking_guards.expected_psd2_nok_band(instr) is None


# --- 12. invoices_by_kid excludes credit notes & dedup date bounds ------------


@pytest.mark.asyncio
async def test_invoices_by_kid_excludes_credit_notes_and_dedup_handles_extreme_dates(
    client: TestClient,
) -> None:
    company = _create_company(client, email="kid-cn@example.no", orgnr=ORGNR_A, name="KID CN AS")
    cid = company["id"]
    ba_id = company["bank_accounts"][0]["id"]
    app = cast(FastAPI, client.app)
    async for db in app.dependency_overrides[get_session]():
        comp = await db.get(Company, cid)
        assert comp is not None
        cn = SalesDocument(
            company_id=cid,
            document_type=DocumentType.KREDITNOTA,
            status=InvoiceStatus.UTSTEDT,
            document_number="K2026-0001",
            issue_date=date(YEAR, 3, 1),
            due_date=date(YEAR, 3, 15),
            buyer_name="Kunde AS",
            seller_name="KID CN AS",
            currency_code="NOK",
            payment_reference="99887766",
            issued_at=utc_now(),
        )
        db.add(cn)
        await db.flush()
        hints = await bank_common.invoices_by_kid(db, company=comp, kids=["99887766"])
        assert "99887766" not in hints

        # Extreme boundary dates must not raise OverflowError in plan_bank_lines.
        extreme_entries = [
            camt.ParsedEntry(
                booking_date=date.min,
                value_date=None,
                amount=Decimal("10.00"),
                direction=CashFlowDirection.INN,
                currency="NOK",
                counterparty_name="Min",
                remittance=None,
                kid=None,
                end_to_end_id=None,
                bank_reference="MIN-1",
                additional_info=None,
            ),
            camt.ParsedEntry(
                booking_date=date.max,
                value_date=None,
                amount=Decimal("20.00"),
                direction=CashFlowDirection.UT,
                currency="NOK",
                counterparty_name="Max",
                remittance=None,
                kid=None,
                end_to_end_id=None,
                bank_reference="MAX-1",
                additional_info=None,
            ),
        ]
        plan = await bank_dedup.plan_bank_lines(
            db,
            company_id=cid,
            bank_account_id=ba_id,
            entries=extreme_entries,
            source="camt053",
            mutate_existing=False,
        )
        assert len(plan.rows) == 2
        break
