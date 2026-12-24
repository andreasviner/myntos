"""Regression tests for bank & reconciliation fixes.

Covers:
- Item 18: Shared GL account balance aggregation when two or more bank accounts
  map to the same general ledger account (e.g. Driftskonto + Sparekonto on 1920).
- Item 19: Customer overpayment remainder booking on 1-to-many invoice settlement
  (``flere-fakturaer``) defaulting to ``2900`` Forskudd fra kunder (auto-seeded
  on demand, with customer ``party_id``) or custom eligible remainder accounts.
- Item 20: Enforcing monthly period locks and closed financial years on
  ``DELETE .../bank/linjer/{line_id}/avstemming`` (including split-voucher and
  internal-transfer sibling lines).
- Item 21: Bank rules with ``tax_code=None`` default safely to VAT code ``"0"``
  instead of inheriting a VAT-deducting category default (such as code ``"1"``).
- S12: ``GET .../bank/regler/forslag`` excludes internal transfers between own
  bank accounts.
- S13(a): Direct bank posting to ``2400`` / ``1500`` without ``party_id`` (when
  no unallocated opening balance covers it) and subledger bank rules without
  ``party_id`` are refused cleanly.
- S13(b): Saving duplicate identical bank rules for the same company is refused
  with 409 ``duplicate_bank_rule`` on both create and update.
"""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import arsoppgjor as arsoppgjor_api
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
)
from tests.conftest import register, write
from tests.test_bank_api import ACCOUNT, YEAR
from tests.test_bank_rules_and_multi import _camt053
from tests.test_faktura_api import create_draft, issue

ACCOUNT_SECOND = "98765432103"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _company(
    client: TestClient,
    *,
    orgnr: str = "910000004",
    name: str = "Bankfiks AS",
    vat_registered: bool = True,
) -> dict[str, Any]:
    session = register(client)
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": YEAR,
            "organisation_form": "AS",
            "vat_registered": vat_registered,
            "in_foretaksregisteret": True,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "bank_account": ACCOUNT,
        },
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


def _add_bank_account(
    client: TestClient,
    cid: int,
    *,
    account: str = ACCOUNT_SECOND,
    label: str = "Sparekonto",
    ledger_account_number: str | None = None,
) -> int:
    payload: dict[str, Any] = {"account": account, "label": label}
    if ledger_account_number is not None:
        payload["ledger_account_number"] = ledger_account_number
    res = write(client, "POST", f"/api/v1/companies/{cid}/bankkontoer", json=payload)
    assert res.status_code == 201, res.text
    return int(next(a["id"] for a in res.json()["bank_accounts"] if a["account"] == account))


def _import(client: TestClient, cid: int, xml: bytes, filename: str = "stmt.xml") -> dict[str, Any]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": (filename, xml, "application/xml")},
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


def _lines(client: TestClient, cid: int, status: str = "alle") -> list[dict[str, Any]]:
    res = client.get(f"/api/v1/companies/{cid}/bank/linjer", params={"status": status})
    assert res.status_code == 200, res.text
    return list(res.json())


def _party(
    client: TestClient,
    cid: int,
    *,
    name: str,
    party_type: str = "kunde",
    orgnr: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": name,
        "party_type": party_type,
        "address_line": "Kundegata 1",
        "postal_code": "0155",
        "city": "Oslo",
    }
    if orgnr:
        body["orgnr"] = orgnr
    res = write(client, "POST", f"/api/v1/companies/{cid}/parties", json=body)
    assert res.status_code == 201, res.text
    return dict(res.json())


def _issued_customer_invoice(
    client: TestClient,
    cid: int,
    *,
    buyer_name: str,
    party_id: int,
    net_amount: str,
    tax_code: str = "0",
) -> dict[str, Any]:
    draft = create_draft(
        client,
        cid,
        buyer_name=buyer_name,
        party_id=party_id,
        buyer_is_business=False,
        buyer_address_line="Kundegata 1",
        buyer_postal_code="0155",
        buyer_city="Oslo",
        issue_date=f"{YEAR}-03-01",
        delivery_date=f"{YEAR}-03-01",
        due_date=f"{YEAR}-03-31",
        lines=[
            {
                "description": "Konsulentbistand",
                "quantity": "1",
                "unit": "stk",
                "unit_price": net_amount,
                "tax_code": tax_code,
            }
        ],
    )
    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    return dict(issued.json())


def _seed_gl_bank_balance(
    client: TestClient,
    cid: int,
    amount: str,
    *,
    occurred_on: str = f"{YEAR}-03-01",
    description: str = "Egenkapitalinnskudd",
) -> dict[str, Any]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": occurred_on,
            "gross_amount": amount,
            "tax_code": "0",
            "description": description,
        },
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


# --- Item 18: Shared GL account balance aggregation --------------------------------------


def test_shared_gl_account_aggregates_bank_balances_without_false_discrepancy(
    client: TestClient,
) -> None:
    company = _company(client)
    cid = company["id"]
    _add_bank_account(client, cid, account=ACCOUNT_SECOND, label="Sparekonto")

    # GL 1920 holds 15 000.00 kr (Driftskonto 10 000 + Sparekonto 5 000).
    _seed_gl_bank_balance(client, cid, "15000.00")

    _import(
        client,
        cid,
        _camt053(
            [
                {
                    "amount": "1000.00",
                    "direction": "CRDT",
                    "booking_date": f"{YEAR}-03-10",
                    "remittance": "Innbetaling drift",
                }
            ],
            account=ACCOUNT,
            opening="9000.00",
            stmt_id="2026-03-DRIFT",
        ),
        filename="drift.xml",
    )
    _import(
        client,
        cid,
        _camt053(
            [
                {
                    "amount": "500.00",
                    "direction": "CRDT",
                    "booking_date": f"{YEAR}-03-10",
                    "remittance": "Overføring spare",
                }
            ],
            account=ACCOUNT_SECOND,
            opening="4500.00",
            stmt_id="2026-03-SPARE",
        ),
        filename="spare.xml",
    )

    res = client.get(f"/api/v1/companies/{cid}/betalinger/kontoavstemming")
    assert res.status_code == 200, res.text
    rows = res.json()
    assert len(rows) == 2

    by_acc = {row["account"]: row for row in rows}
    assert by_acc[ACCOUNT]["statement_closing_balance"] == "10000.00"
    assert by_acc[ACCOUNT_SECOND]["statement_closing_balance"] == "5000.00"

    for row in rows:
        assert row["ledger_account_number"] == "1920"
        assert row["shared_ledger_account"] is True
        assert row["shared_bank_account_count"] == 2
        assert row["gl_balance"] == "15000.00"
        assert row["combined_bank_balance"] == "15000.00"
        assert row["combined_difference"] == "0.00"
        assert row["difference"] == "0.00"
        assert row["status"] == "avstemt"

    # Now add 250.00 kr to GL 1920 so there is a real combined discrepancy of 250.00 kr.
    _seed_gl_bank_balance(client, cid, "250.00", occurred_on=f"{YEAR}-03-15", description="Ekstra")
    res2 = client.get(f"/api/v1/companies/{cid}/betalinger/kontoavstemming")
    assert res2.status_code == 200, res2.text
    for row in res2.json():
        assert row["gl_balance"] == "15250.00"
        assert row["combined_bank_balance"] == "15000.00"
        assert row["combined_difference"] == "250.00"
        assert row["difference"] == "250.00"
        assert row["status"] == "avvik"


def test_shared_gl_account_handles_partial_missing_statement_and_single_account_flags(
    client: TestClient,
) -> None:
    company = _company(client)
    cid = company["id"]
    _seed_gl_bank_balance(client, cid, "10000.00")

    _import(
        client,
        cid,
        _camt053(
            [
                {
                    "amount": "1000.00",
                    "direction": "CRDT",
                    "booking_date": f"{YEAR}-03-10",
                    "remittance": "Innbetaling",
                }
            ],
            account=ACCOUNT,
            opening="9000.00",
            stmt_id="2026-03-SINGLE",
        ),
    )

    # With a single account on 1920: shared_ledger_account is False.
    single = client.get(f"/api/v1/companies/{cid}/betalinger/kontoavstemming").json()
    assert len(single) == 1
    assert single[0]["shared_ledger_account"] is False
    assert single[0]["shared_bank_account_count"] == 1
    assert single[0]["combined_bank_balance"] == "10000.00"
    assert single[0]["combined_difference"] == "0.00"

    # Add a second bank account on 1920 WITHOUT any imported statement yet.
    _add_bank_account(client, cid, account=ACCOUNT_SECOND, label="Sparekonto")
    rows = client.get(f"/api/v1/companies/{cid}/betalinger/kontoavstemming").json()
    by_acc = {row["account"]: row for row in rows}
    assert by_acc[ACCOUNT]["shared_ledger_account"] is True
    assert by_acc[ACCOUNT]["status"] == "avstemt"
    assert by_acc[ACCOUNT]["combined_bank_balance"] == "10000.00"
    assert by_acc[ACCOUNT_SECOND]["shared_ledger_account"] is True
    assert by_acc[ACCOUNT_SECOND]["statement_closing_balance"] is None
    assert by_acc[ACCOUNT_SECOND]["status"] == "mangler_utskrift"
    assert by_acc[ACCOUNT_SECOND]["difference"] is None
    assert by_acc[ACCOUNT_SECOND]["combined_bank_balance"] == "10000.00"
    assert by_acc[ACCOUNT_SECOND]["combined_difference"] == "0.00"


def test_shared_gl_account_aggregates_nok_psd2_live_gl_difference(
    client: TestClient,
) -> None:
    company = _company(client)
    cid = company["id"]
    first_id = int(company["bank_accounts"][0]["id"])
    second_id = _add_bank_account(client, cid, account=ACCOUNT_SECOND, label="Sparekonto")
    _seed_gl_bank_balance(client, cid, "25000.00")

    async def _seed_psd2() -> None:
        async with _sessions(client)() as db:
            consent = BankConsent(
                company_id=cid,
                provider="ztl",
                bic="DNBANOKK",
                external_consent_id="consent-shared-1",
                status=BankConsentStatus.AKTIV.value,
                valid_days=180,
            )
            db.add(consent)
            await db.flush()
            db.add_all(
                [
                    BankConnectedAccount(
                        company_id=cid,
                        consent_id=consent.id,
                        company_bank_account_id=first_id,
                        provider="ztl",
                        external_account_id="ext-1",
                        bban=ACCOUNT,
                        currency="NOK",
                        booked_balance=Decimal("15000.00"),
                        balance_currency="NOK",
                    ),
                    BankConnectedAccount(
                        company_id=cid,
                        consent_id=consent.id,
                        company_bank_account_id=second_id,
                        provider="ztl",
                        external_account_id="ext-2",
                        bban=ACCOUNT_SECOND,
                        currency="NOK",
                        booked_balance=Decimal("10000.00"),
                        balance_currency="NOK",
                    ),
                ]
            )
            await db.commit()

    asyncio.run(_seed_psd2())

    rows = client.get(f"/api/v1/companies/{cid}/betalinger/kontoavstemming").json()
    assert len(rows) == 2
    for row in rows:
        assert row["shared_ledger_account"] is True
        assert row["live_gl_difference"] == "0.00"


# --- Item 19: Customer overpayment on multi-match (flere-fakturaer) ----------------------


def test_customer_overpayment_defaults_to_2900_with_party_and_reverses_cleanly(
    client: TestClient,
) -> None:
    company = _company(client)
    cid = company["id"]
    cust = _party(client, cid, name="Overbetaler AS", party_type="kunde")
    inv = _issued_customer_invoice(
        client, cid, buyer_name="Overbetaler AS", party_id=cust["id"], net_amount="5000.00"
    )

    _import(
        client,
        cid,
        _camt053(
            [
                {
                    "amount": "5010.00",
                    "direction": "CRDT",
                    "booking_date": f"{YEAR}-03-20",
                    "counterparty": "Overbetaler AS",
                    "remittance": "Faktura med 10 kr for mye",
                }
            ],
            stmt_id="2026-03-OVERPAY",
        ),
    )
    line = _lines(client, cid, status="uavstemt")[0]

    # Without allow_overpayment -> refused 422 bank_match_mismatch.
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line['id']}/flere-fakturaer",
        json={"allocations": [{"document_id": inv["id"], "amount": "5000.00"}]},
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "bank_match_mismatch"

    # Ineligible overpayment account (1500, 2400, 1920, 2700) -> refused 422.
    for blocked in ("1500", "2400", "1920", "2700"):
        bad_acc = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/linjer/{line['id']}/flere-fakturaer",
            json={
                "allocations": [{"document_id": inv["id"], "amount": "5000.00"}],
                "allow_overpayment": True,
                "overpayment_account_number": blocked,
            },
        )
        assert bad_acc.status_code == 422, f"Expected 422 for {blocked}, got {bad_acc.text}"
        assert bad_acc.json()["code"] == "invalid_account_number"

    # With allow_overpayment=True and default account -> auto-seeds 2900 and posts balanced voucher.
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line['id']}/flere-fakturaer",
        json={
            "allocations": [{"document_id": inv["id"], "amount": "5000.00"}],
            "allow_overpayment": True,
        },
    )
    assert ok.status_code == 201, ok.text
    matched = ok.json()
    assert matched["match_kind"] == "opprettet"
    voucher_id = matched["voucher_id"]
    assert voucher_id is not None

    # Invoice is now fully paid (0.00 outstanding).
    inv_after = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}").json()
    assert inv_after["payment_state"] == "betalt"
    assert inv_after["outstanding"] == "0.00"

    # Verify voucher lines in general ledger: Dr 1920 5010, Cr 1500 5000, Cr 2900 10 (with party).
    hb = client.get(
        f"/api/v1/companies/{cid}/regnskap/hovedbok",
        params={"fra": f"{YEAR}-03-20", "til": f"{YEAR}-03-20"},
    ).json()
    by_acc = {a["account_number"]: a for a in hb["accounts"]}
    assert by_acc["1920"]["closing_balance"] == "5010.00"
    assert by_acc["1500"]["closing_balance"] == "0.00"
    assert by_acc["2900"]["closing_balance"] == "-10.00"
    adv_entry = by_acc["2900"]["lines"][0]
    assert adv_entry["credit"] == "10.00"
    assert adv_entry["party_name"] == "Overbetaler AS"

    # Reversing the voucher reopens the invoice to 5000.00 and zeros 2900 cleanly.
    rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal")
    assert rev.status_code == 201, rev.text
    inv_reopened = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}").json()
    assert inv_reopened["payment_state"] == "ubetalt"
    assert inv_reopened["outstanding"] == "5000.00"
    hb_after = client.get(
        f"/api/v1/companies/{cid}/regnskap/hovedbok",
        params={"fra": f"{YEAR}-03-01", "til": f"{YEAR}-03-31"},
    ).json()
    by_acc_after = {a["account_number"]: a for a in hb_after["accounts"]}
    assert by_acc_after["2900"]["closing_balance"] == "0.00"


def test_customer_overpayment_custom_account_and_supplier_overpayment_refused(
    client: TestClient,
) -> None:
    company = _company(client)
    cid = company["id"]
    cust = _party(client, cid, name="Kunde Rund AS", party_type="kunde")
    inv = _issued_customer_invoice(
        client, cid, buyer_name="Kunde Rund AS", party_id=cust["id"], net_amount="1000.00"
    )
    sup = _party(client, cid, name="Lev AS", party_type="leverandor", orgnr="915933149")
    sup_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "SUP-1",
            "invoice_date": f"{YEAR}-03-02",
            "due_date": f"{YEAR}-03-30",
            "description": "Kontor",
            "type_code": "kontorrekvisita",
            "gross_amount": "500.00",
            "tax_code": "0",
        },
    )
    assert sup_inv.status_code == 201, sup_inv.text
    sup_inv_id = sup_inv.json()["id"]

    _import(
        client,
        cid,
        _camt053(
            [
                {
                    "amount": "1000.50",
                    "direction": "CRDT",
                    "booking_date": f"{YEAR}-03-21",
                    "remittance": "Med øreavrunding",
                },
                {
                    "amount": "510.00",
                    "direction": "DBIT",
                    "booking_date": f"{YEAR}-03-21",
                    "remittance": "Lev betaling",
                },
            ],
            stmt_id="2026-03-OVERPAY-CUSTOM",
        ),
    )
    lines = _lines(client, cid, status="uavstemt")
    in_line = next(ln for ln in lines if ln["direction"] == "inn")
    out_line = next(ln for ln in lines if ln["direction"] == "ut")

    # Custom overpayment_account_number ("7740" Øreavrunding) works cleanly.
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{in_line['id']}/flere-fakturaer",
        json={
            "allocations": [{"document_id": inv["id"], "amount": "1000.00"}],
            "allow_overpayment": True,
            "overpayment_account_number": "7740",
        },
    )
    assert ok.status_code == 201, ok.text
    hb = client.get(
        f"/api/v1/companies/{cid}/regnskap/hovedbok",
        params={"fra": f"{YEAR}-03-21", "til": f"{YEAR}-03-21"},
    ).json()
    by_acc = {a["account_number"]: a for a in hb["accounts"]}
    assert by_acc["7740"]["closing_balance"] == "-0.50"

    # Overpayment flags on supplier_allocations are refused with 422 bank_match_mismatch.
    sup_refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{out_line['id']}/flere-fakturaer",
        json={
            "supplier_allocations": [{"supplier_invoice_id": sup_inv_id, "amount": "500.00"}],
            "allow_overpayment": True,
        },
    )
    assert sup_refused.status_code == 422, sup_refused.text
    assert sup_refused.json()["code"] == "bank_match_mismatch"


# --- Item 20: Removing a bank match refused in locked period / closed year ---------------


def test_remove_match_refused_in_locked_period_and_closed_year(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = _company(client)
    cid = company["id"]

    _import(
        client,
        cid,
        _camt053(
            [
                {
                    "amount": "125.00",
                    "direction": "DBIT",
                    "booking_date": f"{YEAR}-03-14",
                    "remittance": "Månedsgebyr",
                }
            ],
            stmt_id="2026-03-RM-LOCK",
        ),
    )
    line = _lines(client, cid, status="uavstemt")[0]

    # Book & reconcile the line while March is open.
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line['id']}/bilag",
        json={"type_code": "bankgebyr", "description": "Gebyr mars"},
    )
    assert booked.status_code == 201, booked.text

    # Lock March 2026 -> DELETE .../avstemming must return 409 period_locked.
    lock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": YEAR, "maaned": 3, "notat": "Lukket mars"},
    )
    assert lock.status_code == 200, lock.text

    refused_lock = write(
        client, "DELETE", f"/api/v1/companies/{cid}/bank/linjer/{line['id']}/avstemming"
    )
    assert refused_lock.status_code == 409, refused_lock.text
    assert refused_lock.json()["code"] == "period_locked"

    # Unlock March, then close the 2026 financial year -> 409 closed_financial_year.
    unlock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-opp",
        json={"aar": YEAR, "maaned": 3, "begrunnelse": "Åpner mars for årsavslutning"},
    )
    assert unlock.status_code == 200, unlock.text

    monkeypatch.setattr(arsoppgjor_api, "_today", lambda: date(YEAR + 1, 2, 1))
    close_year = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning",
        json={"aar": YEAR, "skattekostnad": "0.00", "bekreftet": True},
    )
    assert close_year.status_code == 201, close_year.text

    refused_closed = write(
        client, "DELETE", f"/api/v1/companies/{cid}/bank/linjer/{line['id']}/avstemming"
    )
    assert refused_closed.status_code == 409, refused_closed.text
    assert refused_closed.json()["code"] == "closed_financial_year"


def test_remove_match_blocks_unlinking_transfer_when_sibling_line_is_in_locked_period(
    client: TestClient,
) -> None:
    company = _company(client)
    cid = company["id"]
    _add_bank_account(client, cid, account=ACCOUNT_SECOND, label="Sparekonto")

    # Outgoing line on March 31, incoming line on April 1 (same 1920 transfer pair).
    _import(
        client,
        cid,
        _camt053(
            [
                {
                    "amount": "2500.00",
                    "direction": "DBIT",
                    "booking_date": f"{YEAR}-03-31",
                    "remittance": "Overføring til sparekonto",
                }
            ],
            account=ACCOUNT,
            stmt_id="2026-03-XFER-OUT",
            from_date=f"{YEAR}-03-01",
            to_date=f"{YEAR}-03-31",
        ),
        filename="out.xml",
    )
    _import(
        client,
        cid,
        _camt053(
            [
                {
                    "amount": "2500.00",
                    "direction": "CRDT",
                    "booking_date": f"{YEAR}-04-01",
                    "remittance": "Overføring fra driftskonto",
                }
            ],
            account=ACCOUNT_SECOND,
            stmt_id="2026-04-XFER-IN",
            from_date=f"{YEAR}-04-01",
            to_date=f"{YEAR}-04-30",
        ),
        filename="in.xml",
    )
    lines = _lines(client, cid, status="uavstemt")
    out_line = next(ln for ln in lines if ln["direction"] == "ut")
    in_line = next(ln for ln in lines if ln["direction"] == "inn")

    reconcile = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/overforinger",
        json={"from_line_id": out_line["id"], "to_line_id": in_line["id"]},
    )
    assert reconcile.status_code == 201, reconcile.text

    # Lock March only (April is still open). Removing match on April's line would unlink March's!
    lock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": YEAR, "maaned": 3, "notat": "Lukket mars"},
    )
    assert lock.status_code == 200, lock.text

    refused = write(
        client, "DELETE", f"/api/v1/companies/{cid}/bank/linjer/{in_line['id']}/avstemming"
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "period_locked"


# --- Item 21: Bank rule without VAT code defaults to VAT code "0" ------------------------


def test_bank_rule_without_tax_code_books_vat_code_zero_never_category_default(
    client: TestClient,
) -> None:
    company = _company(client, vat_registered=True)
    cid = company["id"]

    # Create a rule on 'kontorrekvisita' (whose category default on a VAT-registered
    # company is tax_code="1" = 25% input VAT) WITHOUT specifying tax_code.
    rule_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Kontor uten kvittering",
            "direction": "ut",
            "match_text": "kontorland",
            "type_code": "kontorrekvisita",
            "tax_code": None,
        },
    )
    assert rule_res.status_code == 201, rule_res.text
    rule = rule_res.json()
    assert rule["tax_code"] is None

    _import(
        client,
        cid,
        _camt053(
            [
                {
                    "amount": "1250.00",
                    "direction": "DBIT",
                    "booking_date": f"{YEAR}-03-18",
                    "counterparty": "Kontorland AS",
                    "remittance": "Kortkjøp Kontorland",
                },
                {
                    "amount": "500.00",
                    "direction": "DBIT",
                    "booking_date": f"{YEAR}-03-19",
                    "counterparty": "Kontorland AS",
                    "remittance": "Kontorland med kvittering",
                },
            ],
            stmt_id="2026-03-RULE-VAT0",
        ),
    )

    unmatched = _lines(client, cid, status="uavstemt")
    line_default = next(ln for ln in unmatched if ln["amount"] == "1250.00")
    line_override = next(ln for ln in unmatched if ln["amount"] == "500.00")

    # Suggestion itself must explicitly show VAT code "0", never null or "1".
    assert line_default["rule_suggestion"] is not None
    assert line_default["rule_suggestion"]["tax_code"] == "0"

    # Applying the rule with no tax_code override must post with tax_code="0" and 0.00 kr VAT.
    applied = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_default['id']}/bokfor-regel",
        json={"rule_id": rule["id"]},
    )
    assert applied.status_code == 201, applied.text
    voucher_id = applied.json()["voucher_id"]
    cf = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    entry = next(e for e in cf if e["id"] == voucher_id)
    assert entry["tax_code"] == "0"
    assert entry["vat_amount"] == "0.00"
    assert entry["net_amount"] == "1250.00"

    # Explicit tax_code="1" override on apply still allows input VAT when user has a receipt.
    applied_vat = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_override['id']}/bokfor-regel",
        json={"rule_id": rule["id"], "tax_code": "1"},
    )
    assert applied_vat.status_code == 201, applied_vat.text
    cf2 = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    entry_vat = next(e for e in cf2 if e["id"] == applied_vat.json()["voucher_id"])
    assert entry_vat["tax_code"] == "1"
    assert entry_vat["vat_amount"] == "100.00"


# --- S12: Bank rule proposals exclude internal transfers between own accounts ------------


def test_rule_proposals_exclude_internal_transfers_between_own_accounts(
    client: TestClient,
) -> None:
    company = _company(client)
    cid = company["id"]
    _add_bank_account(
        client, cid, account=ACCOUNT_SECOND, label="Sparekonto", ledger_account_number="1921"
    )

    # Create a broad bank rule whose keyword appears in the internal transfer text.
    rule_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Overføring fangst",
            "direction": "begge",
            "match_text": "overføring",
            "type_code": "bankgebyr",
        },
    )
    # Broad rule matching 'overføring' must not trigger on internal transfers.
    assert rule_res.status_code == 201, rule_res.text

    _import(
        client,
        cid,
        _camt053(
            [
                {
                    "amount": "10000.00",
                    "direction": "DBIT",
                    "booking_date": f"{YEAR}-03-12",
                    "remittance": "Overføring til sparekonto",
                },
                {
                    "amount": "99.00",
                    "direction": "DBIT",
                    "booking_date": f"{YEAR}-03-13",
                    "remittance": "Overføring gebyr utland",
                },
            ],
            account=ACCOUNT,
            stmt_id="2026-03-S12-A",
        ),
        filename="a.xml",
    )
    _import(
        client,
        cid,
        _camt053(
            [
                {
                    "amount": "10000.00",
                    "direction": "CRDT",
                    "booking_date": f"{YEAR}-03-12",
                    "remittance": "Overføring fra driftskonto",
                }
            ],
            account=ACCOUNT_SECOND,
            stmt_id="2026-03-S12-B",
        ),
        filename="b.xml",
    )

    proposals_res = client.get(f"/api/v1/companies/{cid}/bank/regler/forslag")
    assert proposals_res.status_code == 200, proposals_res.text
    proposals = proposals_res.json()

    # Only the 99.00 kr fee line should appear in rule proposals; the 10 000.00 kr
    # internal transfer pair must be excluded from both proposals and line rule_suggestion.
    assert [p["amount"] for p in proposals] == ["99.00"]

    all_lines = _lines(client, cid, status="uavstemt")
    transfer_lines = [ln for ln in all_lines if ln["amount"] == "10000.00"]
    assert len(transfer_lines) == 2
    for ln in transfer_lines:
        assert ln["internal_transfer_suggestion"] is not None
        assert ln["rule_suggestion"] is None


# --- S13(a): Direct posting & bank rules to 2400/1500 require party_id -------------------


def test_direct_bank_posting_to_2400_and_1500_without_party_refused(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]
    sup = _party(client, cid, name="Nord Leverandør AS", party_type="leverandor")
    cust = _party(client, cid, name="Sør Kunde AS", party_type="kunde")

    _import(
        client,
        cid,
        _camt053(
            [
                {
                    "amount": "800.00",
                    "direction": "DBIT",
                    "booking_date": f"{YEAR}-03-22",
                    "remittance": "Utbetaling uten leverandør",
                },
                {
                    "amount": "900.00",
                    "direction": "CRDT",
                    "booking_date": f"{YEAR}-03-22",
                    "remittance": "Innbetaling uten kunde",
                },
            ],
            stmt_id="2026-03-S13A",
        ),
    )
    lines = _lines(client, cid, status="uavstemt")
    out_line = next(ln for ln in lines if ln["direction"] == "ut")
    in_line = next(ln for ln in lines if ln["direction"] == "inn")

    # Posting to 2400 directly via account_number without party_id -> 422.
    r_2400_acc = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{out_line['id']}/bilag",
        json={"account_number": "2400", "tax_code": "0", "description": "Uten leverandør"},
    )
    assert r_2400_acc.status_code == 422, r_2400_acc.text
    assert r_2400_acc.json()["code"] == "invalid_account_number"

    # Posting via type_code='leverandorgjeld_oppgjor' without party_id -> 422.
    r_2400_type = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{out_line['id']}/bilag",
        json={
            "type_code": "leverandorgjeld_oppgjor",
            "tax_code": "0",
            "description": "Uten leverandør",
        },
    )
    assert r_2400_type.status_code == 422, r_2400_type.text
    assert r_2400_type.json()["code"] == "invalid_account_number"

    # Posting to 1500 without party_id -> 422.
    r_1500 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{in_line['id']}/bilag",
        json={"account_number": "1500", "tax_code": "0", "description": "Uten kunde"},
    )
    assert r_1500.status_code == 422, r_1500.text
    assert r_1500.json()["code"] == "invalid_account_number"

    # Bank rules on 2400/1500 without party_id are also refused -> 422 invalid_bank_rule.
    rule_2400 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Lev uten part",
            "direction": "ut",
            "match_text": "leverandør",
            "type_code": "leverandorgjeld_oppgjor",
        },
    )
    assert rule_2400.status_code == 422, rule_2400.text
    assert rule_2400.json()["code"] == "invalid_bank_rule"

    rule_1500 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Kunde uten part",
            "direction": "inn",
            "match_text": "kunde",
            "type_code": "kundefordring_oppgjor",
        },
    )
    assert rule_1500.status_code == 422, rule_1500.text
    assert rule_1500.json()["code"] == "invalid_bank_rule"

    # With a valid supplier / customer party_id, both post cleanly.
    ok_2400 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{out_line['id']}/bilag",
        json={
            "account_number": "2400",
            "tax_code": "0",
            "party_id": sup["id"],
            "description": "Betaling Nord Leverandør",
        },
    )
    assert ok_2400.status_code == 201, ok_2400.text

    ok_1500 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{in_line['id']}/bilag",
        json={
            "account_number": "1500",
            "tax_code": "0",
            "party_id": cust["id"],
            "description": "Innbetaling Sør Kunde",
        },
    )
    assert ok_1500.status_code == 201, ok_1500.text


# --- S13(b): Duplicate identical bank rules refused with 409 -----------------------------


def test_duplicate_bank_rule_refused_on_create_and_update(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]

    first = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "DNB gebyr",
            "direction": "ut",
            "match_text": "Månedsgebyr",
            "match_counterparty": "DNB",
            "min_amount": "10.00",
            "max_amount": "200.00",
            "type_code": "bankgebyr",
        },
    )
    assert first.status_code == 201, first.text

    # Exact duplicate (case-insensitive whitespace-normalised) -> 409 duplicate_bank_rule.
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Annet navn men samme kriterier",
            "direction": "ut",
            "match_text": "  månedsgebyr ",
            "match_counterparty": "dnb",
            "min_amount": "10.00",
            "max_amount": "200.00",
            "type_code": "bankgebyr",
        },
    )
    assert dup.status_code == 409, dup.text
    assert dup.json()["code"] == "duplicate_bank_rule"

    # Different direction or criteria succeeds.
    second = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "DNB kortgebyr",
            "direction": "ut",
            "match_text": "kortgebyr",
            "match_counterparty": "DNB",
            "min_amount": "10.00",
            "max_amount": "200.00",
            "type_code": "bankgebyr",
        },
    )
    assert second.status_code == 201, second.text
    second_id = second.json()["id"]

    # Updating the second rule so its criteria collide with the first -> 409 duplicate_bank_rule.
    patch_dup = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bank/regler/{second_id}",
        json={"match_text": "månedsgebyr"},
    )
    assert patch_dup.status_code == 409, patch_dup.text
    assert patch_dup.json()["code"] == "duplicate_bank_rule"

    # Updating the first rule itself (e.g. changing its name) must NOT trigger self-conflict.
    patch_self = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bank/regler/{first.json()['id']}",
        json={"name": "DNB månedsgebyr"},
    )
    assert patch_self.status_code == 200, patch_self.text
