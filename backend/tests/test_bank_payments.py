"""Comprehensive unit, API, and cross-company isolation tests for Batch 1A:

- Feature #73: Multi-bank-account GL mapping (1920/1921/2390), per-account GL balance
  comparison, foreign-currency camt.053 statements, and many-to-one voucher splitting
  across multiple bank statement lines.
- Feature #16: Nets OCR Giro fixed-width & ISO 20022 camt.054 XML incoming KID payment
  parsers, SHA-256 deduplication, live open-invoice matching, and atomic batch settlement.
- Feature #11: ISO 20022 pain.001.001.03 payment batch builder (supplier invoices, posted
  payroll runs + Skatteetaten 76940524802, manual tax/MVA), two-person approval control,
  and pain.002.001.03 bank status report parsing.
- Feature #9: Pluggable Open Banking / PSD2 framework (ZTL, Aritma, Neonomics), consent
  lifecycle with 90/180-day renewal reminders, and ProviderTransaction -> ParsedEntry adapter.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.db.base import Base
from myntos.domain.bank import camt, ocr, pain001
from myntos.domain.bank.errors import (
    InvalidOcrFileError,
    InvalidPain002Error,
    UnbalancedBankStatementError,
    UnsupportedStatementCurrencyError,
)
from myntos.domain.bank.payment_models import (
    BankConsent,
    BankConsentStatus,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.integrations import norgesbank, open_banking
from tests.conftest import agent_header, join_company, register, write
from tests.test_bank_api import ACCOUNT, YEAR
from tests.test_bank_rules_and_multi import _camt053
from tests.test_faktura_api import create_draft, issue

ACCOUNT_SECOND = "98765432103"
CREDITOR_ACCOUNT_A = "12345678903"
CREDITOR_ACCOUNT_B = "98765432103"
ORGNR_A = "910000004"
ORGNR_B = "910000012"
SUPPLIER_ORGNR = "915933149"


@pytest.fixture
def payments_client(client: TestClient) -> TestClient:
    """Return the standard test client (bank_payments router is wired in router.py)."""
    return client


def _create_company(
    client: TestClient,
    *,
    orgnr: str = ORGNR_A,
    name: str = "Betalingstest AS",
    bank_account: str = ACCOUNT,
    session: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    sess = session or register(client)
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": sess["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": YEAR,
            "vat_registered": True,
            "bank_account": bank_account,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json(), sess


def _build_fx_camt053(
    *,
    currency: str = "EUR",
    account: str = ACCOUNT,
    opening: str = "1000.00",
    entries: list[tuple[str, str, str, str]],
) -> bytes:
    """Build a balanced camt.053.001.02 XML statement in any ISO currency."""
    opening_dec = Decimal(opening)
    closing_dec = opening_dec
    crdt_sum = Decimal("0.00")
    dbit_sum = Decimal("0.00")
    ntry_xml: list[str] = []
    for idx, (amt_str, ind, bdate, ref) in enumerate(entries, start=1):
        amt = Decimal(amt_str)
        if ind == "CRDT":
            closing_dec += amt
            crdt_sum += amt
        else:
            closing_dec -= amt
            dbit_sum += amt
        ntry_xml.append(
            f"<Ntry><NtryRef>{idx}</NtryRef>"
            f'<Amt Ccy="{currency}">{amt:.2f}</Amt>'
            f"<CdtDbtInd>{ind}</CdtDbtInd><Sts>BOOK</Sts>"
            f"<BookgDt><Dt>{bdate}</Dt></BookgDt>"
            f"<ValDt><Dt>{bdate}</Dt></ValDt>"
            f"<AcctSvcrRef>{ref}</AcctSvcrRef>"
            f"<AddtlNtryInf>FX {currency} postering {idx}</AddtlNtryInf></Ntry>"
        )
    closing_ind = "CRDT" if closing_dec >= 0 else "DBIT"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02">'
        "<BkToCstmrStmt>"
        "<GrpHdr><MsgId>FX-MSG-1</MsgId><CreDtTm>2026-03-31T08:00:00Z</CreDtTm></GrpHdr>"
        "<Stmt><Id>FX-STMT-1</Id>"
        "<FrToDt><FrDtTm>2026-03-01T00:00:00Z</FrDtTm>"
        "<ToDtTm>2026-03-31T23:59:59Z</ToDtTm></FrToDt>"
        f"<Acct><Id><IBAN>NO65{account}</IBAN></Id><Ccy>{currency}</Ccy></Acct>"
        f"<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp>"
        f'<Amt Ccy="{currency}">{opening_dec:.2f}</Amt>'
        f"<CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-03-01</Dt></Dt></Bal>"
        f"<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp>"
        f'<Amt Ccy="{currency}">{abs(closing_dec):.2f}</Amt>'
        f"<CdtDbtInd>{closing_ind}</CdtDbtInd><Dt><Dt>2026-03-31</Dt></Dt></Bal>"
        f"<TxsSummry>"
        f"<TtlCdtNtries><Sum>{crdt_sum:.2f}</Sum></TtlCdtNtries>"
        f"<TtlDbtNtries><Sum>{dbit_sum:.2f}</Sum></TtlDbtNtries>"
        f"</TxsSummry>"
        f"{''.join(ntry_xml)}"
        "</Stmt></BkToCstmrStmt></Document>"
    ).encode()


def _build_camt054(
    *,
    account: str = ACCOUNT,
    items: list[tuple[str, str, str, str]],
    msg_id: str = "CAMT054-MSG-1",
) -> bytes:
    """Build a Norwegian batch ISO 20022 camt.054.001.04 XML notification.

    Each item is ``(kid, amount_nok, payer_name, ref)``.
    """
    total = sum((Decimal(amt) for _, amt, _, _ in items), Decimal("0.00"))
    tx_xml = []
    for kid_val, amt, payer, ref in items:
        tx_xml.append(
            "<TxDtls>"
            f"<Refs><AcctSvcrRef>{ref}</AcctSvcrRef><EndToEndId>E2E-{ref}</EndToEndId></Refs>"
            f'<Amt Ccy="NOK">{Decimal(amt):.2f}</Amt>'
            "<CdtDbtInd>CRDT</CdtDbtInd>"
            f"<RltdPties><Dbtr><Nm>{payer}</Nm></Dbtr></RltdPties>"
            "<RmtInf><Strd><CdtrRefInf>"
            "<Tp><CdOrPrtry><Cd>SCOR</Cd></CdOrPrtry></Tp>"
            f"<Ref>{kid_val}</Ref>"
            "</CdtrRefInf></Strd></RmtInf>"
            "</TxDtls>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.054.001.04">'
        "<BkToCstmrDbtCdtNtfctn>"
        f"<GrpHdr><MsgId>{msg_id}</MsgId><CreDtTm>2026-03-20T07:00:00Z</CreDtTm></GrpHdr>"
        "<Ntfctn><Id>NTFCTN-1</Id>"
        f"<Acct><Id><IBAN>NO65{account}</IBAN></Id><Ccy>NOK</Ccy></Acct>"
        "<Ntry>"
        f'<Amt Ccy="NOK">{total:.2f}</Amt>'
        "<CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts>"
        f"<BookgDt><Dt>{YEAR}-03-20</Dt></BookgDt>"
        f"<ValDt><Dt>{YEAR}-03-20</Dt></ValDt>"
        f"<NtryDtls>{''.join(tx_xml)}</NtryDtls>"
        "</Ntry></Ntfctn></BkToCstmrDbtCdtNtfctn></Document>"
    ).encode()


def _build_pain002(
    *,
    original_msg_id: str,
    group_status: str,
    tx_statuses: Sequence[tuple[str, str, str | None, str | None]] = (),
) -> bytes:
    """Build an ISO 20022 pain.002.001.03 payment status report XML."""
    tx_blocks = []
    for e2e, sts, rsn_cd, addtl in tx_statuses:
        rsn_xml = ""
        if rsn_cd or addtl:
            cd_xml = f"<Rsn><Cd>{rsn_cd}</Cd></Rsn>" if rsn_cd else ""
            inf_xml = f"<AddtlInf>{addtl}</AddtlInf>" if addtl else ""
            rsn_xml = f"<StsRsnInf>{cd_xml}{inf_xml}</StsRsnInf>"
        tx_blocks.append(
            "<TxInfAndSts>"
            f"<OrgnlEndToEndId>{e2e}</OrgnlEndToEndId>"
            f"<TxSts>{sts}</TxSts>"
            f"{rsn_xml}"
            "</TxInfAndSts>"
        )
    pmt_block = (
        f"<OrgnlPmtInfAndSts><OrgnlPmtInfId>{original_msg_id}-P1</OrgnlPmtInfId>"
        f"{''.join(tx_blocks)}</OrgnlPmtInfAndSts>"
        if tx_blocks
        else ""
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.002.001.03">'
        "<CstmrPmtStsRpt>"
        "<GrpHdr><MsgId>PSR-20260325-01</MsgId><CreDtTm>2026-03-25T10:00:00Z</CreDtTm></GrpHdr>"
        "<OrgnlGrpInfAndSts>"
        f"<OrgnlMsgId>{original_msg_id}</OrgnlMsgId>"
        "<OrgnlMsgNmId>pain.001.001.03</OrgnlMsgNmId>"
        f"<GrpSts>{group_status}</GrpSts>"
        "</OrgnlGrpInfAndSts>"
        f"{pmt_block}"
        "</CstmrPmtStsRpt></Document>"
    ).encode()


# --- 1. Schema identifier check (PostgreSQL 63-byte limit) ----------------------


def test_all_payment_model_identifiers_fit_postgresql() -> None:
    """Every new table, constraint, FK, and index identifier must be <= 63 bytes."""
    new_tables = (
        "payment_batch",
        "payment_batch_item",
        "bank_consent",
        "ocr_import_file",
        "bank_voucher_split_line",
    )
    for table_name in new_tables:
        assert table_name in Base.metadata.tables
        table = Base.metadata.tables[table_name]
        assert len(table_name) <= 63
        for constraint in table.constraints:
            if constraint.name:
                assert len(str(constraint.name)) <= 63, f"too long: {constraint.name}"
        for index in table.indexes:
            if index.name:
                assert len(str(index.name)) <= 63, f"too long: {index.name}"


# --- 2. FX camt.053 parsing & NOK conversion (#73) ------------------------------


def test_fx_camt053_eur_statement_parses_and_converts_to_nok() -> None:
    eur_xml = _build_fx_camt053(
        currency="EUR",
        opening="1000.00",
        entries=[
            ("250.50", "CRDT", "2026-03-10", "EUR-REF-1"),
            ("50.00", "DBIT", "2026-03-15", "EUR-REF-2"),
        ],
    )
    parsed = camt.parse(eur_xml)
    (stmt,) = parsed.statements
    assert stmt.currency == "EUR"
    assert stmt.opening_balance == Decimal("1000.00")
    assert stmt.closing_balance == Decimal("1200.50")
    assert len(stmt.entries) == 2
    assert stmt.entries[0].currency == "EUR"
    assert stmt.entries[0].original_currency == "EUR"
    assert stmt.entries[0].original_amount == Decimal("250.50")

    converted = camt.convert_statement_to_nok(stmt, default_rate=Decimal("11.50"))
    assert converted.opening_balance == Decimal("11500.00")
    assert converted.closing_balance == Decimal("13805.75")
    first = converted.entries[0]
    assert first.currency == "NOK"
    assert first.amount == Decimal("2880.75")
    assert first.original_currency == "EUR"
    assert first.original_amount == Decimal("250.50")
    assert first.exchange_rate == Decimal("11.50")


def test_fx_camt053_unbalanced_and_mixed_currency_are_refused() -> None:
    eur_xml = _build_fx_camt053(
        currency="USD",
        opening="500.00",
        entries=[("100.00", "CRDT", "2026-03-10", "USD-1")],
    )
    broken_balance = eur_xml.replace(b">600.00<", b">601.00<")
    with pytest.raises(UnbalancedBankStatementError, match="går ikke opp"):
        camt.parse(broken_balance)

    mixed_ccy = eur_xml.replace(b'<Amt Ccy="USD">100.00</Amt>', b'<Amt Ccy="EUR">100.00</Amt>')
    with pytest.raises(UnsupportedStatementCurrencyError, match="EUR"):
        camt.parse(mixed_ccy)


def test_fx_camt053_import_uses_norges_bank_rate(
    payments_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_rate(currency_code: str, *, on: date) -> norgesbank.Rate:
        assert currency_code == "EUR"
        return norgesbank.Rate(currency_code="EUR", quoted_on=on, kroner_per_unit=Decimal("11.40"))

    monkeypatch.setattr(norgesbank, "rate_for", fake_rate)
    company, _ = _create_company(payments_client)
    cid = company["id"]

    eur_xml = _build_fx_camt053(
        currency="EUR",
        opening="100.00",
        entries=[("50.00", "CRDT", f"{YEAR}-03-10", "EUR-IMPORT-1")],
    )
    resp = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": ("eur.xml", eur_xml, "application/xml")},
    )
    assert resp.status_code == 201, resp.text
    (stmt,) = resp.json()["statements"]
    assert stmt["opening_balance"] == "1140.00"
    assert stmt["closing_balance"] == "1710.00"

    lines = payments_client.get(f"/api/v1/companies/{cid}/bank/linjer").json()
    assert len(lines) == 1
    assert lines[0]["amount"] == "570.00"
    assert "EUR 50.00 @ 11.40" in (lines[0]["additional_info"] or "")


# --- 3. Multi-bank-account GL mapping & balance comparison (#73) ----------------


def test_bank_account_gl_mapping_and_balance_comparison(payments_client: TestClient) -> None:
    company, _ = _create_company(payments_client)
    cid = company["id"]
    primary_id = company["bank_accounts"][0]["id"]

    # Add a second bank account and a custom GL account 1921.
    added_ba = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": ACCOUNT_SECOND, "label": "Valutakonto EUR"},
    )
    assert added_ba.status_code == 201, added_ba.text
    second_id = next(
        b["id"] for b in added_ba.json()["bank_accounts"] if b["account"] == ACCOUNT_SECOND
    )

    added_gl = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={
            "number": "1921",
            "description": "Bankinnskudd valutakonto EUR",
            "account_type": "eiendel",
        },
        params={"aar": YEAR},
    )
    assert added_gl.status_code == 201, added_gl.text

    # Map second bank account to GL 1921 + EUR.
    mapped = write(
        payments_client,
        "PATCH",
        f"/api/v1/companies/{cid}/betalinger/bankkonto/{second_id}/hovedbokskonto",
        json={"ledger_account_number": "1921", "currency": "EUR"},
    )
    assert mapped.status_code == 200, mapped.text
    assert mapped.json()["effective_ledger_account"] == "1921"
    assert mapped.json()["currency"] == "EUR"

    # Refuses non-balance account (3000 revenue).
    bad_gl = write(
        payments_client,
        "PATCH",
        f"/api/v1/companies/{cid}/betalinger/bankkonto/{second_id}/hovedbokskonto",
        json={"ledger_account_number": "3000"},
    )
    assert bad_gl.status_code == 422

    # Post 1000.00 into 1920 and import matching camt.053 on primary account (0 -> 1000.00).
    cf = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": f"{YEAR}-03-10",
            "gross_amount": "1000.00",
            "description": "Kontantsalg til bank",
        },
    )
    assert cf.status_code == 201, cf.text

    xml = _camt053(
        [{"amount": "1000.00", "direction": "CRDT", "booking_date": f"{YEAR}-03-10"}],
        account=ACCOUNT,
        opening="0.00",
    )
    imp = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": ("mars.xml", xml, "application/xml")},
    )
    assert imp.status_code == 201, imp.text

    comp = payments_client.get(f"/api/v1/companies/{cid}/betalinger/kontoavstemming")
    assert comp.status_code == 200, comp.text
    by_id = {row["bank_account_id"]: row for row in comp.json()}
    assert by_id[primary_id]["ledger_account_number"] == "1920"
    assert by_id[primary_id]["gl_balance"] == "1000.00"
    assert by_id[primary_id]["statement_closing_balance"] == "1000.00"
    assert by_id[primary_id]["difference"] == "0.00"
    assert by_id[primary_id]["status"] == "avstemt"
    assert by_id[second_id]["ledger_account_number"] == "1921"
    assert by_id[second_id]["currency"] == "EUR"
    assert by_id[second_id]["status"] == "mangler_utskrift"

    # Cross-company 404 on bank_account_id
    other, _ = _create_company(
        payments_client,
        orgnr=ORGNR_B,
        name="Annet AS",
        session=register(payments_client, "b@ex.no"),
    )
    cross = write(
        payments_client,
        "PATCH",
        f"/api/v1/companies/{other['id']}/betalinger/bankkonto/{second_id}/hovedbokskonto",
        json={"ledger_account_number": "1920"},
    )
    assert cross.status_code == 404


# --- 4. Many-to-one voucher split across multiple bank lines (#73) --------------


def test_split_one_voucher_across_multiple_bank_lines_and_unmatch(
    payments_client: TestClient,
) -> None:
    company, _ = _create_company(payments_client)
    cid = company["id"]

    voucher = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{YEAR}-03-14",
            "gross_amount": "3000.00",
            "description": "Delt leverandørutbetaling",
        },
    ).json()

    xml = _camt053(
        [
            {"amount": "1200.00", "direction": "DBIT", "booking_date": f"{YEAR}-03-15"},
            {"amount": "1800.00", "direction": "DBIT", "booking_date": f"{YEAR}-03-16"},
            {"amount": "500.00", "direction": "DBIT", "booking_date": f"{YEAR}-03-17"},
        ]
    )
    imp = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": ("split.xml", xml, "application/xml")},
    )
    assert imp.status_code == 201, imp.text

    lines = payments_client.get(f"/api/v1/companies/{cid}/bank/linjer").json()
    l_1200 = next(row for row in lines if row["amount"] == "1200.00")
    l_1800 = next(row for row in lines if row["amount"] == "1800.00")
    l_500 = next(row for row in lines if row["amount"] == "500.00")

    # Wrong sum -> 422
    bad = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/splitt-bilag",
        json={"voucher_id": voucher["id"], "line_ids": [l_1200["id"], l_500["id"]]},
    )
    assert bad.status_code == 422, bad.text

    # Exact øre sum -> 200
    ok = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/splitt-bilag",
        json={"voucher_id": voucher["id"], "line_ids": [l_1200["id"], l_1800["id"]]},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["total_amount"] == "3000.00"
    assert len(ok.json()["lines"]) == 2

    # Both lines now appear as matched (only l_500 remains unmatched).
    unmatched = payments_client.get(
        f"/api/v1/companies/{cid}/bank/linjer", params={"status": "uavstemt"}
    ).json()
    assert [row["id"] for row in unmatched] == [l_500["id"]]

    # Voucher is no longer listed as unmatched.
    unmatched_v = payments_client.get(f"/api/v1/companies/{cid}/bank/uavstemte-bilag").json()
    assert all(v["voucher_id"] != voucher["id"] for v in unmatched_v)

    # Removing match on one split line cleanly unmatches both sibling lines.
    removed = write(
        payments_client,
        "DELETE",
        f"/api/v1/companies/{cid}/bank/linjer/{l_1200['id']}/avstemming",
    )
    assert removed.status_code == 200, removed.text
    unmatched_after = payments_client.get(
        f"/api/v1/companies/{cid}/bank/linjer", params={"status": "uavstemt"}
    ).json()
    assert len(unmatched_after) == 3


# --- 5. Nets OCR Giro & ISO 20022 camt.054 incoming KID payments (#16) ----------


def test_nets_ocr_and_camt054_parsers_and_validation() -> None:
    ocr_bytes = ocr.build_nets_ocr_file(
        account_number=ACCOUNT,
        payments=[
            ("2026030114", Decimal("1250.00"), date(2026, 3, 18), CREDITOR_ACCOUNT_A),
            ("2026030122", Decimal("499.50"), date(2026, 3, 19), None),
        ],
    )
    parsed = ocr.parse_ocr_file(ocr_bytes)
    assert parsed.file_format.value == "nets_ocr"
    assert parsed.bank_account_number == ACCOUNT
    assert len(parsed.payments) == 2
    assert parsed.payments[0].kid == "2026030114"
    assert parsed.payments[0].amount == Decimal("1250.00")
    assert parsed.payments[0].payer_account == CREDITOR_ACCOUNT_A
    assert parsed.total_amount == Decimal("1749.50")

    # Corrupted trailer sum is rejected.
    corrupted = ocr_bytes.replace(b"00000000000174950", b"00000000000174951")
    with pytest.raises(InvalidOcrFileError, match="summerer til"):
        ocr.parse_ocr_file(corrupted)

    # camt.054 batch TxDtls parsing + DTD bomb rejection.
    c54 = _build_camt054(
        items=[
            ("2026030114", "1250.00", "Fjordkunde AS", "C54-1"),
            ("2026030122", "499.50", "Nordlys AS", "C54-2"),
        ]
    )
    parsed_c54 = ocr.parse_ocr_file(c54)
    assert parsed_c54.file_format.value == "camt054"
    assert len(parsed_c54.payments) == 2
    assert parsed_c54.payments[0].payer_name == "Fjordkunde AS"

    xxe = (
        b'<?xml version="1.0"?>'
        b'<!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/passwd">]>'
        b"<Document>&a;</Document>"
    )
    with pytest.raises(InvalidOcrFileError, match="DTD"):
        ocr.parse_ocr_file(xxe)


def test_ocr_and_camt054_import_dedup_settle_and_period_lock(
    payments_client: TestClient,
) -> None:
    company, _ = _create_company(payments_client)
    cid = company["id"]
    # Enable OCR agreement on the primary bank account so issued invoices get automatic KIDs.
    primary_ba_id = company["bank_accounts"][0]["id"]
    ocr_patch = write(
        payments_client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{primary_ba_id}",
        json={"ocr_enabled": True},
    )
    assert ocr_patch.status_code == 200, ocr_patch.text

    # Create a customer and issue 2 invoices (with auto-generated KIDs).
    party = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "party_id": "K1",
            "name": "Kunde En AS",
            "orgnr": SUPPLIER_ORGNR,
        },
    )
    assert party.status_code == 201, party.text
    party_id = party.json()["id"]

    d1 = create_draft(
        payments_client,
        cid,
        party_id=party_id,
        issue_date=f"{YEAR}-03-01",
        due_date=f"{YEAR}-03-15",
        lines=[
            {
                "description": "Konsulenttimer",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
            }
        ],
    )
    inv1_resp = issue(payments_client, cid, d1["id"])
    assert inv1_resp.status_code in (200, 201), inv1_resp.text
    inv1 = inv1_resp.json()
    kid1 = inv1["payment_reference"]
    total1 = Decimal(inv1["gross_total"])

    d2 = create_draft(
        payments_client,
        cid,
        party_id=party_id,
        issue_date=f"{YEAR}-03-02",
        due_date=f"{YEAR}-03-16",
        lines=[
            {
                "description": "Rådgivning",
                "quantity": "1",
                "unit_price": "2000.00",
                "tax_code": "3",
            }
        ],
    )
    inv2_resp = issue(payments_client, cid, d2["id"])
    assert inv2_resp.status_code in (200, 201), inv2_resp.text
    inv2 = inv2_resp.json()
    kid2 = inv2["payment_reference"]
    total2 = Decimal(inv2["gross_total"])

    # Import Nets OCR file paying inv1 in full + 1 unknown KID.
    ocr_bytes = ocr.build_nets_ocr_file(
        account_number=ACCOUNT,
        payments=[
            (kid1, total1, date(YEAR, 3, 18), CREDITOR_ACCOUNT_A),
            ("9999999998", Decimal("500.00"), date(YEAR, 3, 18), None),
        ],
    )
    imp = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/ocr/importer",
        files={"file": ("nets.ocr", ocr_bytes, "text/plain")},
    )
    assert imp.status_code == 201, imp.text
    body = imp.json()
    assert body["already_imported"] is False
    assert body["matched_count"] == 1
    assert body["items"][0]["match_status"] == "treff"
    assert body["items"][0]["document_id"] == inv1["id"]
    assert body["items"][1]["match_status"] == "ukjent_kid"

    # Re-uploading identical bytes deduplicates via SHA-256.
    dup = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/ocr/importer",
        files={"file": ("nets.ocr", ocr_bytes, "text/plain")},
    )
    assert dup.status_code == 201
    assert dup.json()["already_imported"] is True
    assert dup.json()["id"] == body["id"]

    # Settle atomically via 1-click endpoint.
    settled = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/ocr/{body['id']}/bokfor",
        json={},
    )
    assert settled.status_code == 200, settled.text
    assert settled.json()["newly_settled_count"] == 1
    assert Decimal(settled.json()["settled_total"]) == total1
    assert settled.json()["status"] == "bokfort"

    # Invoice 1 is now paid.
    refreshed_inv1 = payments_client.get(f"/api/v1/companies/{cid}/faktura/{inv1['id']}").json()
    assert refreshed_inv1["payment_state"] == "betalt"

    # Second settle returns 409 ocr_already_settled.
    again = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/ocr/{body['id']}/bokfor",
        json={},
    )
    assert again.status_code == 409
    assert again.json()["code"] == "ocr_already_settled"

    # Import camt.054 for inv2, lock March, and verify settlement refuses with 409 period_locked.
    c54_bytes = _build_camt054(items=[(kid2, f"{total2:.2f}", "Kunde En AS", "C54-INV2")])
    imp2 = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/ocr/importer",
        files={"file": ("camt054.xml", c54_bytes, "application/xml")},
    )
    assert imp2.status_code == 201, imp2.text
    ocr2_id = imp2.json()["id"]

    lock = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": YEAR, "maaned": 3},
    )
    assert lock.status_code in (200, 201), lock.text

    blocked = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/ocr/{ocr2_id}/bokfor",
        json={},
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "period_locked"

    # Cross-company 404 isolation
    other, _ = _create_company(
        payments_client,
        orgnr=ORGNR_B,
        name="Annet Selskap AS",
        session=register(payments_client, "ocr-other@example.no"),
    )
    cross = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{other['id']}/betalinger/ocr/{ocr2_id}/bokfor",
        json={},
    )
    assert cross.status_code == 404


# --- 6. ISO 20022 pain.001 remittering, two-person approval & pain.002 (#11) ----


def test_pain001_supplier_and_manual_workflow_two_person_approval_and_pain002(
    payments_client: TestClient,
) -> None:
    company, owner_session = _create_company(payments_client)
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]

    # Create supplier & supplier invoice on 2400.
    supp = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "leverandor",
            "party_id": "L1",
            "name": "Nordisk Leverandør AS",
            "orgnr": SUPPLIER_ORGNR,
        },
    )
    assert supp.status_code == 201, supp.text
    supp_id = supp.json()["id"]

    bill = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supp_id,
            "invoice_number": "LEV-2026-100",
            "invoice_date": f"{YEAR}-03-05",
            "due_date": f"{YEAR}-03-25",
            "payment_reference": "202603051000",
            "supplier_bank_account": CREDITOR_ACCOUNT_A,
            "description": "Kontorutstyr",
            "lines": [{"type_code": "kontorrekvisita", "gross_amount": "2500.00"}],
        },
    )
    assert bill.status_code == 201, bill.text
    bill_id = bill.json()["id"]

    # Invalid mod-11 creditor account is refused (422).
    bad_acct = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{YEAR}-03-25",
            "manual_items": [
                {
                    "item_kind": "mva",
                    "creditor_name": "Skatteetaten",
                    "creditor_account": "15062033518",  # transposed invalid mod-11
                    "amount": "1000.00",
                }
            ],
        },
    )
    assert bad_acct.status_code == 422

    # Create mixed batch: 1 supplier invoice (with valid KID) + 1 manual MVA line (unstructured).
    created = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{YEAR}-03-25",
            "require_two_person_approval": True,
            "note": "Mars remittering",
            "supplier_invoice_ids": [bill_id],
            "manual_items": [
                {
                    "item_kind": "mva",
                    "creditor_name": "Skatteetaten MVA",
                    "creditor_account": pain001.SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT,
                    "amount": "4500.00",
                    "remittance_info": "MVA 1. termin 2026",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    batch = created.json()
    batch_id = batch["id"]
    assert batch["status"] == "utkast"
    assert batch["item_count"] == 2
    assert batch["total_amount"] == "7000.00"

    # Cannot export XML while draft (409).
    pre_export = payments_client.get(
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain001.xml"
    )
    assert pre_export.status_code == 409
    assert pre_export.json()["code"] == "payment_batch_state"

    # Creator cannot self-approve when two-person approval is required (409).
    self_approve = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/godkjenn",
    )
    assert self_approve.status_code == 409
    assert self_approve.json()["code"] == "self_approval_forbidden"

    # Agent key is strictly refused on human-only /godkjenn (403 not_for_agent_keys).
    hdrs = agent_header(payments_client, cid, scopes=("read", "write", "post"))
    agent_approve = payments_client.post(
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/godkjenn",
        headers=hdrs,
    )
    assert agent_approve.status_code == 403
    assert agent_approve.json()["code"] == "not_for_agent_keys"

    # Invite a second member to approve the batch.
    join_company(payments_client, cid, email="approver@example.no", role="admin")
    approved = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/godkjenn",
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "godkjent"
    assert approved.json()["approved_by_user_id"] != owner_session["user"]["id"]

    # Export pain.001.001.03 XML -> transitions to eksportert.
    xml_resp = payments_client.get(
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain001.xml"
    )
    assert xml_resp.status_code == 200, xml_resp.text
    assert "application/xml" in xml_resp.headers["content-type"]
    root = ET.fromstring(xml_resp.content)  # noqa: S314 - our own generated test XML
    ns = {"p": pain001.PAIN001_NAMESPACE}
    assert root.findtext(".//p:GrpHdr/p:MsgId", namespaces=ns) == batch["batch_reference"]
    assert root.findtext(".//p:GrpHdr/p:NbOfTxs", namespaces=ns) == "2"
    assert root.findtext(".//p:GrpHdr/p:CtrlSum", namespaces=ns) == "7000.00"
    txs = root.findall(".//p:CdtTrfTxInf", namespaces=ns)
    assert len(txs) == 2
    # Item 1 has Strd KID and NO Ustrd; Item 2 has Ustrd and NO Strd.
    assert txs[0].findtext(".//p:RmtInf/p:Strd/p:CdtrRefInf/p:Ref", namespaces=ns) == "202603051000"
    assert txs[0].find(".//p:RmtInf/p:Ustrd", namespaces=ns) is None
    assert txs[1].findtext(".//p:RmtInf/p:Ustrd", namespaces=ns) == "MVA 1. termin 2026"
    assert txs[1].find(".//p:RmtInf/p:Strd", namespaces=ns) is None

    # Upload pain.002 status report with 1 settled (ACSC) and 1 rejected (RJCT).
    e2e_1 = batch["items"][0]["end_to_end_id"]
    e2e_2 = batch["items"][1]["end_to_end_id"]
    p002_bytes = _build_pain002(
        original_msg_id=batch["batch_reference"],
        group_status="PART",
        tx_statuses=[
            (e2e_1, "ACSC", None, None),
            (e2e_2, "RJCT", "AM04", "Ikke dekning på konto"),
        ],
    )
    p002_resp = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain002",
        files={"file": ("pain002.xml", p002_bytes, "application/xml")},
    )
    assert p002_resp.status_code == 200, p002_resp.text
    updated = p002_resp.json()
    assert updated["status"] == "delvis_betalt"
    assert updated["pain002_status"] == "PART"
    assert updated["items"][0]["status"] == "betalt"
    assert updated["items"][1]["status"] == "avvist"
    assert "AM04" in (updated["items"][1]["bank_status_reason"] or "")

    # Wrong OrgnlMsgId pain.002 is refused (422).
    wrong_p002 = _build_pain002(original_msg_id="OTHER-BATCH-REF", group_status="ACSC")
    bad_p002 = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain002",
        files={"file": ("wrong.xml", wrong_p002, "application/xml")},
    )
    assert bad_p002.status_code == 422
    assert bad_p002.json()["code"] == "invalid_pain002"

    # Cross-company 404 isolation
    other, _ = _create_company(
        payments_client,
        orgnr=ORGNR_B,
        name="Bunnlinje AS",
        session=register(payments_client, "pay-other@example.no"),
    )
    assert (
        payments_client.get(
            f"/api/v1/companies/{other['id']}/betalinger/remittering/{batch_id}"
        ).status_code
        == 404
    )
    assert (
        write(
            payments_client,
            "POST",
            f"/api/v1/companies/{other['id']}/betalinger/remittering/{batch_id}/godkjenn",
        ).status_code
        == 404
    )
    assert (
        payments_client.get(
            f"/api/v1/companies/{other['id']}/betalinger/remittering/{batch_id}/pain001.xml"
        ).status_code
        == 404
    )


def test_pain001_from_posted_payroll_run_with_skatteetaten_forskuddstrekk(
    payments_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    try:
        company, _ = _create_company(payments_client)
        cid = company["id"]
        source_acct_id = company["bank_accounts"][0]["id"]

        # Create employee with valid mod-11 bank account, 30 % tax card, and employment.
        emp = write(
            payments_client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte",
            json={
                "full_name": "Kari Ansatt",
                "fnr": "08866995401",
                "bank_account": CREDITOR_ACCOUNT_B,
            },
        )
        assert emp.status_code == 201, emp.text
        emp_id = emp.json()["id"]

        tc = write(
            payments_client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
            json={"skattekort_type": "prosentkort", "year": YEAR, "prosent": "30.00"},
        )
        assert tc.status_code == 200, tc.text

        af = write(
            payments_client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
            json={
                "start_date": f"{YEAR}-01-01",
                "monthly_salary": "50000.00",
                "occupation_code": "2512101",
                "fte_percent": "100.00",
                "hours_per_week": "37.50",
            },
        )
        assert af.status_code == 201, af.text

        run_resp = write(
            payments_client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer",
            json={"year": YEAR, "month": 3, "payday": f"{YEAR}-03-25"},
        )
        assert run_resp.status_code == 201, run_resp.text
        run_id = run_resp.json()["id"]

        posted = write(
            payments_client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor",
        )
        assert posted.status_code == 200, posted.text

        batch_resp = write(
            payments_client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/remittering",
            json={
                "source_bank_account_id": source_acct_id,
                "execution_date": f"{YEAR}-03-25",
                "require_two_person_approval": False,
                "payroll_run_id": run_id,
                "include_forskuddstrekk": True,
            },
        )
        assert batch_resp.status_code == 201, batch_resp.text
        batch = batch_resp.json()
        assert batch["batch_kind"] == "lonn"
        kinds = {item["item_kind"]: item for item in batch["items"]}
        assert "nettolonn" in kinds
        assert "forskuddstrekk" in kinds
        assert kinds["nettolonn"]["creditor_account"] == CREDITOR_ACCOUNT_B
        assert kinds["nettolonn"]["amount"] == "35000.00"
        assert (
            kinds["forskuddstrekk"]["creditor_account"]
            == pain001.SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT
        )
        assert kinds["forskuddstrekk"]["amount"] == "15000.00"

        # Approve (single-person allowed since require_two_person_approval=False) & export XML.
        app_resp = write(
            payments_client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/remittering/{batch['id']}/godkjenn",
        )
        assert app_resp.status_code == 200, app_resp.text

        xml_resp = payments_client.get(
            f"/api/v1/companies/{cid}/betalinger/remittering/{batch['id']}/pain001.xml"
        )
        assert xml_resp.status_code == 200, xml_resp.text
        text = xml_resp.text
        assert "<Cd>SALA</Cd>" in text
        assert "<Cd>TAXS</Cd>" in text
        assert pain001.SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT in text
    finally:
        get_settings.cache_clear()


def test_pain002_dtd_bomb_is_refused() -> None:
    xxe = (
        b'<?xml version="1.0"?>'
        b'<!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        b"<Document>&x;</Document>"
    )
    with pytest.raises(InvalidPain002Error, match="DTD"):
        pain001.parse_pain002(xxe)


# --- 7. Open Banking / PSD2 framework (#9) --------------------------------------


def test_open_banking_unconfigured_graceful_status_and_503(
    payments_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in (
        "ZTL_CLIENT_ID",
        "ZTL_CLIENT_SECRET",
        "ARITMA_CLIENT_ID",
        "ARITMA_CLIENT_SECRET",
        "NEONOMICS_CLIENT_ID",
        "NEONOMICS_CLIENT_SECRET",
    ):
        monkeypatch.delenv(var, raising=False)

    company, _ = _create_company(payments_client)
    cid = company["id"]

    status_resp = payments_client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling")
    assert status_resp.status_code == 200, status_resp.text
    body = status_resp.json()
    assert body["any_configured"] is False
    codes = [p["code"] for p in body["providers"]]
    assert codes == ["ztl", "aritma", "neonomics"]
    assert "ZTL_CLIENT_ID" in body["providers"][0]["status_message"]

    init_resp = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke",
        json={
            "provider": "ztl",
            "redirect_uri": "https://myntos.no/betalinger/",
            "valid_days": 180,
        },
    )
    assert init_resp.status_code == 503, init_resp.text
    assert init_resp.json()["code"] == "open_banking_not_configured"


def test_open_banking_configured_provider_consent_and_adapter(
    payments_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZTL_CLIENT_ID", "demo-client-id")
    monkeypatch.setenv("ZTL_CLIENT_SECRET", "demo-client-secret")

    def fake_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/consents"
        return httpx.Response(
            200,
            json={
                "consentId": "ztl-consent-999",
                "consentUrl": "https://auth.ztlpayment.com/consent/ztl-consent-999",
                "expiresAt": (utc_now() + timedelta(days=180)).isoformat(),
            },
        )

    ztl = open_banking.get_provider("ztl")
    monkeypatch.setattr(
        ztl,
        "_client",
        lambda: httpx.AsyncClient(
            base_url="https://api.ztlpayment.com",
            transport=httpx.MockTransport(fake_handler),
        ),
    )

    company, _ = _create_company(payments_client)
    cid = company["id"]
    ba_id = company["bank_accounts"][0]["id"]

    resp = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke",
        json={
            "provider": "ztl",
            "bank_account_id": ba_id,
            "redirect_uri": "https://myntos.no/betalinger/",
            "valid_days": 180,
        },
    )
    assert resp.status_code == 201, resp.text
    consent_body = resp.json()
    assert consent_body["external_consent_id"] == "ztl-consent-999"
    assert consent_body["valid_days"] == 180
    assert consent_body["needs_renewal_reminder"] is False

    # Consent expiry reminder tests (90/180-day RTS window).
    now = utc_now()
    soon_consent = BankConsent(
        company_id=cid,
        provider="ztl",
        status=BankConsentStatus.AKTIV.value,
        valid_days=90,
        expires_at=now + timedelta(days=7),
    )
    soon_health = open_banking.evaluate_consent_health(soon_consent, now=now)
    assert soon_health.effective_status == "utlop_snart"
    assert soon_health.needs_renewal_reminder is True
    assert soon_health.days_until_expiry == 7

    expired_consent = BankConsent(
        company_id=cid,
        provider="aritma",
        status=BankConsentStatus.AKTIV.value,
        valid_days=180,
        expires_at=now - timedelta(days=1),
    )
    expired_health = open_banking.evaluate_consent_health(expired_consent, now=now)
    assert expired_health.effective_status == "utlopt"
    assert expired_health.needs_renewal_reminder is True

    # ProviderTransaction -> ParsedEntry adapter (NOK & EUR)
    entries = open_banking.provider_transactions_to_parsed_entries(
        [
            open_banking.ProviderTransaction(
                booking_date=date(2026, 3, 20),
                value_date=date(2026, 3, 20),
                amount=Decimal("250.00"),
                direction=CashFlowDirection.INN,
                currency="EUR",
                counterparty_name="EU Customer GmbH",
                kid="2026032018",
                provider_reference="ZTL-TX-001",
            )
        ]
    )
    assert len(entries) == 1
    assert entries[0].bank_reference == "ZTL-TX-001"
    assert entries[0].original_currency == "EUR"
    assert entries[0].original_amount == Decimal("250.00")
    assert camt.dedup_keys(entries) == ["ref:ZTL-TX-001"]


def test_pain001_supplier_item_can_override_kid_with_plain_message(
    payments_client: TestClient,
) -> None:
    """Supplier invoices whose recipient lacks an OCR agreement can emit Ustrd instead of KID."""
    company, _ = _create_company(payments_client)
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]

    sup = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Uten OCR AS", "country": "NO"},
    )
    assert sup.status_code == 201, sup.text
    inv = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup.json()["id"],
            "invoice_number": "5",
            "invoice_date": f"{YEAR}-03-01",
            "due_date": f"{YEAR}-03-15",
            "gross_amount": "61.25",
            "type_code": "kontorrekvisita",
            "tax_code": "0",
            "description": "Abonnement",
            "supplier_bank_account": CREDITOR_ACCOUNT_A,
            "payment_reference": "2026113056",
        },
    )
    assert inv.status_code == 201, inv.text
    inv_id = inv.json()["id"]

    batch = write(
        payments_client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{YEAR}-03-15",
            "require_two_person_approval": False,
            "supplier_items": [
                {
                    "supplier_invoice_id": inv_id,
                    "use_message": True,
                    "remittance_info": "Faktura 5",
                }
            ],
        },
    )
    assert batch.status_code == 201, batch.text
    item = batch.json()["items"][0]
    assert item["kid"] is None
    assert item["remittance_info"] == "Faktura 5"
