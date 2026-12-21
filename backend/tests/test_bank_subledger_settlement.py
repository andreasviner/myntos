"""End-to-end API tests for settling 1500/2400 subledger items from bank and cashflow.

Verifies the full accounting flow requested by bookkeepers transitioning into a
new year with an opening balance (IB):
- Incoming bank payment posted with ``kundefordring_oppgjor`` + customer zeroes
  the customer's open 1500 receivable in ``GET .../regnskap/reskontro`` without
  double-counting income or VAT, and reversing it restores the open item.
- Outgoing bank payment posted with ``leverandorgjeld_oppgjor`` + supplier zeroes
  the supplier's open 2400 payable.
- All invariants hold across bank lines, cashflow, composite entries, and bank
  rules: VAT must be code ``0``, account cannot be overridden away from 1500/2400,
  party type must match the control account, cross-company parties are 404, and
  ``kredittkort`` is rejected for 1500 receivables.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import register, write

FIXTURES = Path(__file__).parent / "fixtures" / "bank"
MARCH = (FIXTURES / "camt053_v02_mars.xml").read_bytes()

ACCOUNT = "15062033158"
YEAR = 2026


def _company(
    client: TestClient,
    *,
    orgnr: str = "910000004",
    session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    session = session or register(client)
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": "Klubb og Handel AS",
            "first_financial_year": YEAR,
            "vat_registered": True,
            "bank_account": ACCOUNT,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _party(
    client: TestClient,
    company_id: int,
    *,
    party_type: str,
    name: str,
) -> dict[str, Any]:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": party_type, "name": name},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _post_opening_balance(
    client: TestClient,
    company_id: int,
    lines: list[dict[str, Any]],
) -> dict[str, Any]:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/inngaende-balanse",
        json={"lines": lines, "korriger": False},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _import_march(client: TestClient, company_id: int) -> list[dict[str, Any]]:
    imported = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bank/kontoutskrifter",
        files={"file": ("mars.xml", MARCH, "application/xml")},
    )
    assert imported.status_code == 201, imported.text
    listed = client.get(f"/api/v1/companies/{company_id}/bank/linjer", params={"status": "alle"})
    assert listed.status_code == 200, listed.text
    rows: list[dict[str, Any]] = listed.json()
    return rows


def _reskontro(client: TestClient, company_id: int, party_type: str) -> dict[str, Any]:
    response = client.get(
        f"/api/v1/companies/{company_id}/regnskap/reskontro",
        params={"type": party_type, "per": f"{YEAR}-12-31", "inkluder_null": "true"},
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_bank_line_settles_opening_balance_receivable_and_payable_to_zero(
    client: TestClient,
) -> None:
    """Clearing IB 1500/2400 open items from /bank/ zeroes reskontro and reverses cleanly."""
    company = _company(client)
    cid = company["id"]
    customer = _party(client, cid, party_type="kunde", name="Fjordkunde AS")
    supplier = _party(client, cid, party_type="leverandor", name="Kontorland AS")

    _post_opening_balance(
        client,
        cid,
        [
            {
                "account_number": "1920",
                "debit": "10000.00",
                "credit": "0.00",
                "description": "Bank",
            },
            {
                "account_number": "1500",
                "debit": "12500.00",
                "credit": "0.00",
                "party_id": customer["id"],
                "description": "Faktura 2025-99",
            },
            {
                "account_number": "2400",
                "debit": "0.00",
                "credit": "1250.00",
                "party_id": supplier["id"],
                "description": "Lev.faktura 4711",
            },
            {
                "account_number": "2050",
                "debit": "0.00",
                "credit": "21250.00",
                "description": "Annen egenkapital",
            },
        ],
    )

    # Before bank settlement, both subledgers show the exact IB open balance.
    kunde_before = _reskontro(client, cid, "kunde")
    assert kunde_before["reconciles"] is True
    assert kunde_before["control_account_balance"] == "12500.00"
    assert len(kunde_before["parties"]) == 1
    assert kunde_before["parties"][0]["closing_balance"] == "12500.00"
    assert len(kunde_before["parties"][0]["open_items"]) == 1

    lev_before = _reskontro(client, cid, "leverandor")
    assert lev_before["reconciles"] is True
    assert lev_before["control_account_balance"] == "1250.00"
    assert lev_before["parties"][0]["closing_balance"] == "1250.00"

    lines = _import_march(client, cid)
    incoming = next(line for line in lines if line["amount"] == "12500.00")
    outgoing = next(line for line in lines if line["amount"] == "1250.00")

    # Settle incoming 12 500 kr against 1500 + Fjordkunde AS.
    posted_in = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{incoming['id']}/bilag",
        json={
            "type_code": "kundefordring_oppgjor",
            "description": "Innbetaling kundefordring fra IB",
            "party_id": customer["id"],
            "tax_code": "0",
        },
    )
    assert posted_in.status_code == 201, posted_in.text
    line_in = posted_in.json()
    assert line_in["match_kind"] == "opprettet"
    voucher_in_id = line_in["voucher_id"]
    assert voucher_in_id is not None

    # Settle outgoing 1 250 kr against 2400 + Kontorland AS.
    posted_out = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{outgoing['id']}/bilag",
        json={
            "type_code": "leverandorgjeld_oppgjor",
            "description": "Betaling leverandørgjeld fra IB",
            "party_id": supplier["id"],
            "tax_code": "0",
        },
    )
    assert posted_out.status_code == 201, posted_out.text
    assert posted_out.json()["match_kind"] == "opprettet"

    # Both subledgers are now zeroed out with zero open items and full reconciliation.
    kunde_after = _reskontro(client, cid, "kunde")
    assert kunde_after["reconciles"] is True
    assert kunde_after["control_account_balance"] == "0.00"
    assert kunde_after["unallocated_balance"] == "0.00"
    assert kunde_after["parties"][0]["closing_balance"] == "0.00"
    assert kunde_after["parties"][0]["open_items"] == []

    lev_after = _reskontro(client, cid, "leverandor")
    assert lev_after["reconciles"] is True
    assert lev_after["control_account_balance"] == "0.00"
    assert lev_after["unallocated_balance"] == "0.00"
    assert lev_after["parties"][0]["closing_balance"] == "0.00"
    assert lev_after["parties"][0]["open_items"] == []

    # Verify voucher metadata: no VAT, correct account and party.
    entries = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    entry_in = next(e for e in entries if e["id"] == voucher_in_id)
    assert entry_in["type_code"] == "kundefordring_oppgjor"
    assert entry_in["account_number"] == "1500"
    assert entry_in["tax_code"] == "0"
    assert entry_in["vat_amount"] == "0.00"
    assert entry_in["net_amount"] == "12500.00"
    assert entry_in["party_id"] == customer["id"]

    # Zero VAT reported in cashflow summary (balance-sheet settlement only).
    summary = client.get(
        f"/api/v1/companies/{cid}/cashflow/summary",
        params={"financial_year": YEAR},
    ).json()
    assert summary["output_vat"] == "0.00"
    assert summary["input_vat"] == "0.00"

    # Reversing the settlement voucher restores Fjordkunde AS's 12 500 kr open receivable.
    rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{voucher_in_id}/reversal")
    assert rev.status_code == 201, rev.text
    kunde_reverted = _reskontro(client, cid, "kunde")
    assert kunde_reverted["control_account_balance"] == "12500.00"
    assert kunde_reverted["parties"][0]["closing_balance"] == "12500.00"
    assert len(kunde_reverted["parties"][0]["open_items"]) == 1


def test_subledger_settlement_allows_unallocated_ib_and_explicit_same_account(
    client: TestClient,
) -> None:
    """Unallocated 1500 IB can still post without party_id, and explicit 1500 works."""
    company = _company(client)
    cid = company["id"]
    _post_opening_balance(
        client,
        cid,
        [
            {
                "account_number": "1500",
                "debit": "12500.00",
                "credit": "0.00",
                "description": "IB 1500",
            },
            {"account_number": "2050", "debit": "0.00", "credit": "12500.00", "description": "EK"},
        ],
    )
    lines = _import_march(client, cid)
    incoming = next(line for line in lines if line["amount"] == "12500.00")

    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{incoming['id']}/bilag",
        json={
            "type_code": "kundefordring_oppgjor",
            "description": "Innbetaling ufordelt IB",
            "account_number": "1500",
        },
    )
    assert posted.status_code == 201, posted.text

    res = _reskontro(client, cid, "kunde")
    assert res["control_account_balance"] == "0.00"
    assert res["unallocated_balance"] == "0.00"
    assert res["reconciles"] is True


def test_subledger_settlement_guards_reject_vat_wrong_party_wrong_account_and_card(
    client: TestClient,
) -> None:
    """All accounting invariants are enforced with translated Norwegian and English messages."""
    company = _company(client)
    cid = company["id"]
    customer = _party(client, cid, party_type="kunde", name="Kunde En AS")
    supplier = _party(client, cid, party_type="leverandor", name="Leverandør En AS")

    # Separate company to verify tenant isolation on party_id.
    other_session = register(client, "other-subledger@example.no")
    other_company = _company(client, orgnr="910000012", session=other_session)
    other_customer = _party(client, other_company["id"], party_type="kunde", name="Fremmed Kunde")

    # Re-register / reuse first user session by logging back in on client.
    # Instead, test with company 1 by creating other_company with a separate TestClient or
    # simpler: test other_company directly with other_session and customer from company 1!
    other_cid = other_company["id"]

    # 1. Cross-company party_id returns 404 party_not_found.
    cross = write(
        client,
        "POST",
        f"/api/v1/companies/{other_cid}/cashflow",
        json={
            "type_code": "kundefordring_oppgjor",
            "occurred_on": f"{YEAR}-03-02",
            "gross_amount": "1000.00",
            "description": "Kryss-selskap test",
            "party_id": customer["id"],
        },
    )
    assert cross.status_code == 404, cross.text
    assert cross.json()["code"] == "party_not_found"

    # Now create supplier in other_company and test all 422 guards on other_company.
    other_supplier = _party(client, other_cid, party_type="leverandor", name="Fremmed Lev")

    # 2. Non-zero VAT code refused on both 1500 and 2400 (NB and EN).
    vat_1500_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{other_cid}/cashflow",
        json={
            "type_code": "kundefordring_oppgjor",
            "occurred_on": f"{YEAR}-03-02",
            "gross_amount": "1000.00",
            "description": "Med mva",
            "tax_code": "3",
            "party_id": other_customer["id"],
        },
    )
    assert vat_1500_nb.status_code == 422, vat_1500_nb.text
    assert vat_1500_nb.json()["code"] == "tax_code_not_allowed"
    assert "1500" in vat_1500_nb.json()["detail"]

    vat_1500_en = write(
        client,
        "POST",
        f"/api/v1/companies/{other_cid}/cashflow",
        headers={"Accept-Language": "en"},
        json={
            "type_code": "kundefordring_oppgjor",
            "occurred_on": f"{YEAR}-03-02",
            "gross_amount": "1000.00",
            "description": "With VAT",
            "tax_code": "3",
            "party_id": other_customer["id"],
        },
    )
    assert vat_1500_en.status_code == 422
    assert "without VAT (code 0)" in vat_1500_en.json()["detail"]

    vat_2400 = write(
        client,
        "POST",
        f"/api/v1/companies/{other_cid}/cashflow",
        json={
            "type_code": "leverandorgjeld_oppgjor",
            "occurred_on": f"{YEAR}-03-02",
            "gross_amount": "1000.00",
            "description": "Med mva",
            "tax_code": "1",
            "party_id": other_supplier["id"],
        },
    )
    assert vat_2400.status_code == 422
    assert vat_2400.json()["code"] == "tax_code_not_allowed"

    # 3. Mismatched party type refused (supplier on 1500, customer on 2400), NB & EN.
    wrong_party_1500 = write(
        client,
        "POST",
        f"/api/v1/companies/{other_cid}/cashflow",
        headers={"Accept-Language": "en"},
        json={
            "type_code": "kundefordring_oppgjor",
            "occurred_on": f"{YEAR}-03-02",
            "gross_amount": "1000.00",
            "description": "Feil motpart",
            "party_id": other_supplier["id"],
        },
    )
    assert wrong_party_1500.status_code == 422
    assert wrong_party_1500.json()["code"] == "invalid_account_number"
    assert "not a customer on account 1500" in wrong_party_1500.json()["detail"]

    wrong_party_2400 = write(
        client,
        "POST",
        f"/api/v1/companies/{other_cid}/cashflow",
        headers={"Accept-Language": "en"},
        json={
            "type_code": "leverandorgjeld_oppgjor",
            "occurred_on": f"{YEAR}-03-02",
            "gross_amount": "1000.00",
            "description": "Feil motpart",
            "party_id": other_customer["id"],
        },
    )
    assert wrong_party_2400.status_code == 422
    assert wrong_party_2400.json()["code"] == "invalid_account_number"
    assert "not a supplier on account 2400" in wrong_party_2400.json()["detail"]

    # 4. Overriding account away from 1500/2400 is refused.
    wrong_acct = write(
        client,
        "POST",
        f"/api/v1/companies/{other_cid}/cashflow",
        headers={"Accept-Language": "en"},
        json={
            "type_code": "kundefordring_oppgjor",
            "occurred_on": f"{YEAR}-03-02",
            "gross_amount": "1000.00",
            "description": "Annen konto",
            "account_number": "1250",
        },
    )
    assert wrong_acct.status_code == 422
    assert wrong_acct.json()["code"] == "invalid_account_number"
    assert "always posted to account 1500" in wrong_acct.json()["detail"]

    # 5. Credit card payment method refused on 1500 receivable.
    card_1500 = write(
        client,
        "POST",
        f"/api/v1/companies/{other_cid}/cashflow",
        headers={"Accept-Language": "en"},
        json={
            "type_code": "kundefordring_oppgjor",
            "occurred_on": f"{YEAR}-03-02",
            "gross_amount": "1000.00",
            "description": "Med kort",
            "payment_method": "kredittkort",
            "party_id": other_customer["id"],
        },
    )
    assert card_1500.status_code == 422
    assert card_1500.json()["code"] == "invalid_account_number"
    assert "not credit card" in card_1500.json()["detail"]

    # Silence unused variable lint for supplier from company 1.
    assert supplier["id"] > 0


def test_bank_rules_validate_subledger_settlement_and_composite_works(client: TestClient) -> None:
    """Bank rules enforce VAT=0 & party type; composite entry clears 1500 minus bank fee."""
    company = _company(client)
    cid = company["id"]
    customer = _party(client, cid, party_type="kunde", name="Fjordkunde AS")
    supplier = _party(client, cid, party_type="leverandor", name="Kontorland AS")

    # Bank rule rejecting VAT code 3 on kundefordring_oppgjor.
    bad_vat_rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        headers={"Accept-Language": "en"},
        json={
            "name": "Ugyldig mva",
            "direction": "inn",
            "match_counterparty": "Fjordkunde",
            "type_code": "kundefordring_oppgjor",
            "tax_code": "3",
            "party_id": customer["id"],
        },
    )
    assert bad_vat_rule.status_code == 422
    assert bad_vat_rule.json()["code"] == "invalid_bank_rule"
    assert "without VAT (code 0)" in bad_vat_rule.json()["detail"]

    # Bank rule rejecting supplier on kundefordring_oppgjor.
    bad_party_rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        headers={"Accept-Language": "en"},
        json={
            "name": "Feil motpartstype",
            "direction": "inn",
            "match_counterparty": "Fjordkunde",
            "type_code": "kundefordring_oppgjor",
            "party_id": supplier["id"],
        },
    )
    assert bad_party_rule.status_code == 422
    assert bad_party_rule.json()["code"] == "invalid_bank_rule"
    assert "not a customer on account 1500" in bad_party_rule.json()["detail"]

    # Bank rule rejecting customer on leverandorgjeld_oppgjor.
    bad_supplier_rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        headers={"Accept-Language": "en"},
        json={
            "name": "Feil motpartstype 2400",
            "direction": "ut",
            "match_counterparty": "Kontorland",
            "type_code": "leverandorgjeld_oppgjor",
            "party_id": customer["id"],
        },
    )
    assert bad_supplier_rule.status_code == 422
    assert bad_supplier_rule.json()["code"] == "invalid_bank_rule"
    assert "not a supplier on account 2400" in bad_supplier_rule.json()["detail"]

    # Valid bank rule for kundefordring_oppgjor + customer succeeds.
    good_rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Fjordkunde IB-oppgjør",
            "direction": "inn",
            "match_counterparty": "Fjordkunde",
            "type_code": "kundefordring_oppgjor",
            "party_id": customer["id"],
        },
    )
    assert good_rule.status_code == 201, good_rule.text

    # Composite entry: customer paid 12 500 kr less 49 kr bank fee -> net 12 451 kr in.
    _post_opening_balance(
        client,
        cid,
        [
            {
                "account_number": "1500",
                "debit": "12500.00",
                "credit": "0.00",
                "party_id": customer["id"],
                "description": "IB faktura",
            },
            {"account_number": "2050", "debit": "0.00", "credit": "12500.00", "description": "EK"},
        ],
    )
    comp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/sammensatt",
        json={
            "occurred_on": f"{YEAR}-03-02",
            "description": "Innbetaling fra Fjordkunde minus bankgebyr",
            "party_id": customer["id"],
            "lines": [
                {"type_code": "kundefordring_oppgjor", "gross_amount": "12500.00", "tax_code": "0"},
                {"type_code": "bankgebyr", "gross_amount": "49.00", "tax_code": "0"},
            ],
        },
    )
    assert comp.status_code == 201, comp.text
    assert comp.json()["gross_amount"] == "12451.00"

    res = _reskontro(client, cid, "kunde")
    assert res["control_account_balance"] == "0.00"
    assert res["parties"][0]["closing_balance"] == "0.00"
    assert res["parties"][0]["open_items"] == []
