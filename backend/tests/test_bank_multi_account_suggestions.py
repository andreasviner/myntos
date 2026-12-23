"""Multi-bank-account GL voucher suggestions and reconciliation end to end.

Verifies that ``bank_service.suggest`` matches each unmatched statement line
strictly against standing vouchers on that bank account's mapped GL account
(``CompanyBankAccount.effective_ledger_account``):

- A statement line on a ``1921``-mapped bank account suggests matching ``1921``
  vouchers and confirms cleanly via ``POST .../avstemming``.
- ``1921`` and ``1920`` lines never cross-suggest each other's same-amount
  vouchers.
- Cash (``1900``) vouchers are never suggested for any bank account.
- A ``2390`` driftskreditt bank account suggests matching ``2390`` vouchers
  (including manual vouchers) and confirms cleanly.
- A ``1960`` deposit/brokerage bank account suggests matching ``1960`` vouchers
  and isolates them from ``1920``.
- PSD2 ``EndToEndId`` voucher boosting (score 100, outside the normal date
  window) works on non-1920 accounts without cross-boosting onto ``1920``.
- Inter-account bank transfers (``1920`` <-> ``1921``) surface on each side
  with the right direction and disappear once matched.
- Sibling companies' ``1921`` accounts and vouchers never leak across the
  company boundary.
"""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from myntos.domain.ledger.cashflow import CashFlowDirection
from tests.conftest import register, write
from tests.test_bank_api import ACCOUNT, YEAR
from tests.test_bank_rules_and_multi import _camt053
from tests.test_psd2_reconciliation import _seed_bank_line, _seed_instruction

ACCOUNT_1921 = "98765432103"
ACCOUNT_2390 = "12345678903"
ORGNR_A = "910000004"
ORGNR_B = "910000012"


def _create_company(
    client: TestClient,
    *,
    orgnr: str = ORGNR_A,
    name: str = "Flerkonto AS",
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


def _add_mapped_bank_account(
    client: TestClient,
    company_id: int,
    *,
    account_number: str,
    label: str,
    gl_number: str,
    gl_description: str,
    account_type: str | None = None,
) -> int:
    added_ba = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={"account": account_number, "label": label},
    )
    assert added_ba.status_code == 201, added_ba.text
    bank_account_id: int = next(
        row["id"] for row in added_ba.json()["bank_accounts"] if row["account"] == account_number
    )

    gl_payload: dict[str, Any] = {"number": gl_number, "description": gl_description}
    if account_type is not None:
        gl_payload["account_type"] = account_type
    added_gl = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/kontoplan",
        json=gl_payload,
        params={"aar": YEAR},
    )
    assert added_gl.status_code == 201, added_gl.text

    mapped = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company_id}/betalinger/bankkonto/{bank_account_id}/hovedbokskonto",
        json={"ledger_account_number": gl_number},
    )
    assert mapped.status_code == 200, mapped.text
    assert mapped.json()["effective_ledger_account"] == gl_number
    return bank_account_id


def _import_statement(
    client: TestClient,
    company_id: int,
    entries: list[dict[str, Any]],
    *,
    account: str,
    stmt_id: str,
    filename: str,
) -> None:
    xml = _camt053(entries, account=account, stmt_id=stmt_id)
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bank/kontoutskrifter",
        files={"file": (filename, xml, "application/xml")},
    )
    assert resp.status_code == 201, resp.text


def _post_cashflow(client: TestClient, company_id: int, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "type_code": "kontorrekvisita",
        "occurred_on": f"{YEAR}-03-14",
        "gross_amount": "1250.00",
        "description": "Kontorland AS ordre 4711",
        **overrides,
    }
    resp = write(client, "POST", f"/api/v1/companies/{company_id}/cashflow", json=payload)
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _lines(
    client: TestClient,
    company_id: int,
    *,
    status: str = "uavstemt",
    bank_account_id: int | None = None,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"status": status}
    if bank_account_id is not None:
        params["bank_account_id"] = bank_account_id
    resp = client.get(f"/api/v1/companies/{company_id}/bank/linjer", params=params)
    assert resp.status_code == 200, resp.text
    body: list[dict[str, Any]] = resp.json()
    return body


def test_1921_and_1920_suggestions_are_strictly_isolated_and_confirm_end_to_end(
    client: TestClient,
) -> None:
    """1921 suggests only 1921 vouchers, 1920 suggests only 1920, cash 1900 is never suggested."""
    company, _ = _create_company(client)
    cid = company["id"]
    ba_1920_id = company["bank_accounts"][0]["id"]
    ba_1921_id = _add_mapped_bank_account(
        client,
        cid,
        account_number=ACCOUNT_1921,
        label="DNB Driftskonto 2",
        gl_number="1921",
        gl_description="Bankinnskudd DNB",
        account_type="eiendel",
    )

    # Three vouchers with the exact same date, direction, amount, and text: one on
    # 1920, one on 1921, and one in cash (1900).
    v_1920 = _post_cashflow(client, cid, description="Kontorland Nordea 1920")
    v_1921 = _post_cashflow(
        client,
        cid,
        payment_account_number="1921",
        description="Kontorland DNB 1921",
    )
    v_cash = _post_cashflow(
        client,
        cid,
        payment_method="kontant",
        description="Kontorland Kontant 1900",
    )

    _import_statement(
        client,
        cid,
        [
            {
                "amount": "1250.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-14",
                "ref": "NORDEA-1920-1",
                "counterparty": "Kontorland AS",
            }
        ],
        account=ACCOUNT,
        stmt_id="STMT-1920",
        filename="nordea_1920.xml",
    )
    _import_statement(
        client,
        cid,
        [
            {
                "amount": "1250.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-14",
                "ref": "DNB-1921-1",
                "counterparty": "Kontorland AS",
            }
        ],
        account=ACCOUNT_1921,
        stmt_id="STMT-1921",
        filename="dnb_1921.xml",
    )

    # Fetch all open lines in one request (exercises batched CompanyBankAccount lookup).
    all_lines = _lines(client, cid, status="uavstemt")
    by_ref = {row["bank_reference"]: row for row in all_lines}

    line_1920 = by_ref["NORDEA-1920-1"]
    line_1921 = by_ref["DNB-1921-1"]
    assert line_1920["bank_account_id"] == ba_1920_id
    assert line_1921["bank_account_id"] == ba_1921_id

    # 1921 line suggests ONLY v_1921: never v_1920 and never cash v_cash.
    assert [s["voucher_id"] for s in line_1921["suggestions"]] == [v_1921["id"]]
    assert line_1921["suggestions"][0]["confidence"] == "sterk"

    # 1920 line suggests ONLY v_1920: never v_1921 and never cash v_cash.
    assert [s["voucher_id"] for s in line_1920["suggestions"]] == [v_1920["id"]]
    assert all(s["voucher_id"] != v_cash["id"] for row in all_lines for s in row["suggestions"])

    # Confirming the suggested 1921 voucher via POST .../avstemming succeeds end-to-end.
    confirmed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_1921['id']}/avstemming",
        json={"voucher_id": v_1921["id"]},
    )
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["voucher_id"] == v_1921["id"]
    assert body["voucher_no"] == v_1921["voucher_no"]
    assert body["match_kind"] == "bekreftet"

    # After matching, the 1920 line remains open with only v_1920 suggested.
    remaining = _lines(client, cid, status="uavstemt")
    assert len(remaining) == 1
    assert remaining[0]["id"] == line_1920["id"]
    assert [s["voucher_id"] for s in remaining[0]["suggestions"]] == [v_1920["id"]]


def test_cash_voucher_is_never_suggested_on_1921_or_1920(client: TestClient) -> None:
    """With only a 1900 cash voucher in the window, neither 1920 nor 1921 gets a suggestion."""
    company, _ = _create_company(client)
    cid = company["id"]
    _add_mapped_bank_account(
        client,
        cid,
        account_number=ACCOUNT_1921,
        label="SpareBank 1921",
        gl_number="1921",
        gl_description="Bankinnskudd 2",
        account_type="eiendel",
    )

    _post_cashflow(client, cid, payment_method="kontant", description="Kontorland kontantkjøp")

    _import_statement(
        client,
        cid,
        [
            {
                "amount": "1250.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-14",
                "ref": "CASH-CHECK-1920",
                "counterparty": "Kontorland AS",
            }
        ],
        account=ACCOUNT,
        stmt_id="CASH-1920",
        filename="cash_1920.xml",
    )
    _import_statement(
        client,
        cid,
        [
            {
                "amount": "1250.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-14",
                "ref": "CASH-CHECK-1921",
                "counterparty": "Kontorland AS",
            }
        ],
        account=ACCOUNT_1921,
        stmt_id="CASH-1921",
        filename="cash_1921.xml",
    )

    lines = _lines(client, cid, status="uavstemt")
    assert len(lines) == 2
    assert all(line["suggestions"] == [] for line in lines)


def test_2390_driftskreditt_statement_suggests_and_confirms_2390_voucher(
    client: TestClient,
) -> None:
    """Driftskreditt (2390, is_bank_account=True) suggests matching 2390 vouchers cleanly."""
    company, _ = _create_company(client)
    cid = company["id"]
    ba_2390_id = _add_mapped_bank_account(
        client,
        cid,
        account_number=ACCOUNT_2390,
        label="Driftskreditt",
        gl_number="2390",
        gl_description="Kassekreditt / driftskreditt",
    )

    # Same-amount voucher on 1920 must NOT be offered on the 2390 driftskreditt line.
    v_1920 = _post_cashflow(
        client,
        cid,
        gross_amount="310.00",
        occurred_on=f"{YEAR}-03-15",
        description="Felleskjøpet betalt fra 1920",
    )
    # Manual voucher moving 2390 driftskreditt directly.
    manual_2390 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": f"{YEAR}-03-15",
            "description": "Felleskjøpet over driftskreditt",
            "explanation": "Utbetaling ført direkte mot driftskredittkonto 2390.",
            "lines": [
                {"account_number": "6800", "debit": "310.00", "credit": "0.00"},
                {"account_number": "2390", "debit": "0.00", "credit": "310.00"},
            ],
        },
    )
    assert manual_2390.status_code == 201, manual_2390.text
    v_2390 = manual_2390.json()

    _import_statement(
        client,
        cid,
        [
            {
                "amount": "310.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-15",
                "ref": "KREDITT-2390-1",
                "counterparty": "Felleskjøpet",
            }
        ],
        account=ACCOUNT_2390,
        stmt_id="STMT-2390",
        filename="driftskreditt_2390.xml",
    )

    (line_2390,) = _lines(client, cid, status="uavstemt", bank_account_id=ba_2390_id)
    assert [s["voucher_id"] for s in line_2390["suggestions"]] == [v_2390["id"]]
    assert line_2390["suggestions"][0]["voucher_id"] != v_1920["id"]
    assert line_2390["suggestions"][0]["confidence"] == "sterk"

    confirmed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_2390['id']}/avstemming",
        json={"voucher_id": v_2390["id"]},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["voucher_id"] == v_2390["id"]
    assert confirmed.json()["match_kind"] == "bekreftet"


def test_1960_brokerage_account_suggests_1960_voucher_only(client: TestClient) -> None:
    """An external/brokerage account auto-provisioned on 1960 matches 1960 vouchers only."""
    company, _ = _create_company(client)
    cid = company["id"]
    added_broker = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": "NORDNET-12345",
            "account_kind": "aksjemegler",
            "label": "Nordnet Aksjekonto",
        },
    )
    assert added_broker.status_code == 201, added_broker.text
    broker_row = next(
        row for row in added_broker.json()["bank_accounts"] if row["account"] == "NORDNET-12345"
    )
    assert broker_row["ledger_account_number"] == "1960"
    ba_1960_id = broker_row["id"]

    v_1920 = _post_cashflow(
        client,
        cid,
        type_code="bankgebyr",
        gross_amount="99.00",
        occurred_on=f"{YEAR}-03-18",
        description="Gebyr driftskonto",
    )
    v_1960 = _post_cashflow(
        client,
        cid,
        type_code="bankgebyr",
        gross_amount="99.00",
        occurred_on=f"{YEAR}-03-18",
        payment_account_number="1960",
        description="Nordnet kurtasje",
    )

    line_1960_id = _seed_bank_line(
        client,
        company_id=cid,
        bank_account_id=ba_1960_id,
        booking_date=date(YEAR, 3, 18),
        amount=Decimal("99.00"),
        direction=CashFlowDirection.UT,
        counterparty_name="Nordnet",
        remittance="Nordnet kurtasje",
    )

    (line_1960,) = _lines(client, cid, status="uavstemt", bank_account_id=ba_1960_id)
    assert line_1960["id"] == line_1960_id
    assert [s["voucher_id"] for s in line_1960["suggestions"]] == [v_1960["id"]]
    assert v_1920["id"] not in [s["voucher_id"] for s in line_1960["suggestions"]]


def test_psd2_preferred_voucher_boost_works_on_1921_without_crossing_to_1920(
    client: TestClient,
) -> None:
    """PSD2 settled_transaction_pk outside the date window boosts to score 100 on 1921."""
    company, _ = _create_company(client)
    cid = company["id"]
    ba_1920_id = company["bank_accounts"][0]["id"]
    ba_1921_id = _add_mapped_bank_account(
        client,
        cid,
        account_number=ACCOUNT_1921,
        label="DNB 1921",
        gl_number="1921",
        gl_description="Bankinnskudd DNB",
        account_type="eiendel",
    )

    # Older 1921 voucher outside the [-14, +7] day window, referenced by a PSD2 instruction.
    v_psd2_1921 = _post_cashflow(
        client,
        cid,
        occurred_on=f"{YEAR}-01-05",
        gross_amount="800.00",
        tax_code="0",
        payment_account_number="1921",
        description="Eldre PSD2-bilag 1921",
    )
    # Same-day distractor also on 1921.
    v_same_day_1921 = _post_cashflow(
        client,
        cid,
        occurred_on=f"{YEAR}-03-29",
        gross_amount="800.00",
        tax_code="0",
        payment_account_number="1921",
        description="Samme dag 1921",
    )

    _seed_instruction(
        client,
        company_id=cid,
        end_to_end_id="MYN-1921-BOOST-1",
        source_account=ACCOUNT_1921,
        creditor_name="Elektro AS",
        amount=Decimal("800.00"),
        settled_transaction_pk=v_psd2_1921["id"],
    )
    line_1921_id = _seed_bank_line(
        client,
        company_id=cid,
        bank_account_id=ba_1921_id,
        booking_date=date(YEAR, 3, 29),
        amount=Decimal("800.00"),
        direction=CashFlowDirection.UT,
        end_to_end_id="MYN-1921-BOOST-1",
        counterparty_name="Samme dag 1921",
    )
    # A 1920 line on the same day with the same amount must never see the 1921 vouchers.
    line_1920_id = _seed_bank_line(
        client,
        company_id=cid,
        bank_account_id=ba_1920_id,
        booking_date=date(YEAR, 3, 29),
        amount=Decimal("800.00"),
        direction=CashFlowDirection.UT,
        counterparty_name="Samme dag 1921",
    )

    all_lines = {row["id"]: row for row in _lines(client, cid, status="uavstemt")}
    sugs_1921 = all_lines[line_1921_id]["suggestions"]
    assert sugs_1921[0]["voucher_id"] == v_psd2_1921["id"]
    assert sugs_1921[0]["score"] == 100
    assert sugs_1921[0]["reasons"] == ["Matcher utført PSD2-betaling i Myntos"]
    assert any(s["voucher_id"] == v_same_day_1921["id"] for s in sugs_1921)

    assert all_lines[line_1920_id]["suggestions"] == []


def test_inter_account_transfer_suggests_matching_direction_on_each_bank_account(
    client: TestClient,
) -> None:
    """A manual transfer Dr 1921 / Cr 1920 suggests inn on 1921 and ut on 1920."""
    company, _ = _create_company(client)
    cid = company["id"]
    _add_mapped_bank_account(
        client,
        cid,
        account_number=ACCOUNT_1921,
        label="Sparekonto 1921",
        gl_number="1921",
        gl_description="Sparekonto",
        account_type="eiendel",
    )

    transfer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": f"{YEAR}-03-20",
            "description": "Overføring til sparekonto",
            "explanation": "Intern bankoverføring fra driftskonto 1920 til sparekonto 1921.",
            "lines": [
                {"account_number": "1921", "debit": "5000.00", "credit": "0.00"},
                {"account_number": "1920", "debit": "0.00", "credit": "5000.00"},
            ],
        },
    )
    assert transfer.status_code == 201, transfer.text
    transfer_id = transfer.json()["id"]

    _import_statement(
        client,
        cid,
        [
            {
                "amount": "5000.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-20",
                "ref": "XFER-OUT-1920",
                "remittance": "Overføring til sparekonto",
            }
        ],
        account=ACCOUNT,
        stmt_id="XFER-1920",
        filename="xfer_1920.xml",
    )
    _import_statement(
        client,
        cid,
        [
            {
                "amount": "5000.00",
                "direction": "CRDT",
                "booking_date": f"{YEAR}-03-20",
                "ref": "XFER-IN-1921",
                "remittance": "Overføring til sparekonto",
            }
        ],
        account=ACCOUNT_1921,
        stmt_id="XFER-1921",
        filename="xfer_1921.xml",
    )

    by_ref = {row["bank_reference"]: row for row in _lines(client, cid, status="uavstemt")}
    assert [s["voucher_id"] for s in by_ref["XFER-OUT-1920"]["suggestions"]] == [transfer_id]
    assert [s["voucher_id"] for s in by_ref["XFER-IN-1921"]["suggestions"]] == [transfer_id]

    # Confirming the transfer on the 1921 side claims the voucher cleanly.
    confirmed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{by_ref['XFER-IN-1921']['id']}/avstemming",
        json={"voucher_id": transfer_id},
    )
    assert confirmed.status_code == 200, confirmed.text

    # Now the 1920 line no longer suggests the already-claimed transfer voucher.
    (open_1920,) = _lines(client, cid, status="uavstemt")
    assert open_1920["bank_reference"] == "XFER-OUT-1920"
    assert open_1920["suggestions"] == []


def test_sibling_company_1921_vouchers_do_not_leak_into_suggestions(client: TestClient) -> None:
    """Two companies under the same account with 1921 accounts stay strictly isolated."""
    company_a, sess = _create_company(client, orgnr=ORGNR_A, name="Selskap A AS")
    company_b, _ = _create_company(client, orgnr=ORGNR_B, name="Selskap B AS", session=sess)
    cid_a = company_a["id"]
    cid_b = company_b["id"]

    _add_mapped_bank_account(
        client,
        cid_a,
        account_number=ACCOUNT_1921,
        label="A 1921",
        gl_number="1921",
        gl_description="Bank A 1921",
        account_type="eiendel",
    )
    _add_mapped_bank_account(
        client,
        cid_b,
        account_number=ACCOUNT_1921,
        label="B 1921",
        gl_number="1921",
        gl_description="Bank B 1921",
        account_type="eiendel",
    )

    # Voucher exists ONLY in company B on 1921.
    v_b = _post_cashflow(
        client,
        cid_b,
        payment_account_number="1921",
        description="Kun i selskap B",
    )

    _import_statement(
        client,
        cid_a,
        [
            {
                "amount": "1250.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-14",
                "ref": "COMP-A-1921",
                "counterparty": "Kontorland AS",
            }
        ],
        account=ACCOUNT_1921,
        stmt_id="COMP-A-STMT",
        filename="comp_a_1921.xml",
    )

    (line_a,) = _lines(client, cid_a, status="uavstemt")
    assert line_a["suggestions"] == []

    # Nor can company B's 1921 voucher be confirmed against company A's 1921 line (404).
    cross = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/bank/linjer/{line_a['id']}/avstemming",
        json={"voucher_id": v_b["id"]},
    )
    assert cross.status_code == 404


def test_suggest_defaults_to_1920_when_line_bank_account_id_is_none(client: TestClient) -> None:
    """Direct service call with bank_account_id=None falls back to 1920 without error."""
    from types import SimpleNamespace

    from sqlalchemy import select

    from myntos.domain.bank import service as bank_service
    from myntos.domain.ledger.models import Company
    from tests.test_psd2_reconciliation import _sessions

    company, _ = _create_company(client)
    cid = company["id"]
    _add_mapped_bank_account(
        client,
        cid,
        account_number=ACCOUNT_1921,
        label="DNB 1921",
        gl_number="1921",
        gl_description="Bank 1921",
        account_type="eiendel",
    )
    v_1920 = _post_cashflow(client, cid, description="Default 1920 bilag")
    _post_cashflow(client, cid, payment_account_number="1921", description="1921 bilag")

    synthetic_line: Any = SimpleNamespace(
        id=999,
        company_id=cid,
        bank_account_id=None,
        booking_date=date(YEAR, 3, 14),
        amount=Decimal("1250.00"),
        direction=CashFlowDirection.UT,
        counterparty_name="Kontorland AS",
        remittance="Default 1920 bilag",
        kid=None,
        end_to_end_id=None,
        additional_info=None,
        is_matched=False,
    )

    async def _run() -> dict[int, list[Any]]:
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            return await bank_service.suggest(db, company=comp, lines=[synthetic_line])

    result = asyncio.run(_run())
    assert [s.candidate.voucher_id for s in result[999]] == [v_1920["id"]]
