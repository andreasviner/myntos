"""Regression tests for Bank GL routing, ZTL duplicate/FX/payroll payments, and settlements."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.bank.models import BankStatementLine
from myntos.domain.bank.payment_models import (
    BankPaymentInstruction,
    BankPaymentKind,
    OpenBankingProviderCode,
)
from myntos.domain.mva.models import MvaFiling
from myntos.integrations import ztl_service
from tests.conftest import register, write
from tests.test_ztl_psd2 import (
    BROWSER_UA,
    CREDITOR_DE_IBAN,
    CREDITOR_NO,
    CREDITOR_NO_2,
    FakeZtlServer,
    _setup_ready_account,
)
from tests.test_ztl_psd2 import (
    fake_ztl as fake_ztl,
)

OSLO = ZoneInfo("Europe/Oslo")
ACCOUNT_1 = "15062033158"
ACCOUNT_2 = "15062033166"  # valid mod-11 BBAN


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _today() -> date:
    return date.today()


def _recent_weekday(days_back: int = 5) -> date:
    d = _today() - timedelta(days=days_back)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _next_weekday(days_ahead: int = 2) -> date:
    d = _today() + timedelta(days=days_ahead)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _make_company(
    client: TestClient,
    *,
    email: str,
    name: str = "BankFix AS",
    orgnr: str = "910000004",
) -> dict[str, Any]:
    sess = register(client, email=email)
    org_id = sess["memberships"][0]["organization_id"]
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": _today().year - 1,
            "address_line": "Storgata 10",
            "postal_code": "0150",
            "city": "Oslo",
            "vat_registered": True,
            "organisation_form": "AS",
            "in_foretaksregisteret": True,
            "bank_account": ACCOUNT_1,
        },
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


def _create_party(
    client: TestClient,
    company_id: int,
    *,
    name: str,
    party_type: str = "leverandor",
    orgnr: str | None = "910000403",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": name,
        "party_type": party_type,
        "address_line": "Industrigata 5",
        "postal_code": "0150",
        "city": "Oslo",
    }
    if orgnr:
        payload["orgnr"] = orgnr
    res = write(client, "POST", f"/api/v1/companies/{company_id}/parties", json=payload)
    assert res.status_code == 201, res.text
    return dict(res.json())


def _create_supplier_invoice(
    client: TestClient,
    company_id: int,
    *,
    party_id: int,
    invoice_number: str,
    gross_amount: str = "1250.00",
    invoice_date: date | None = None,
    due_date: date | None = None,
) -> dict[str, Any]:
    inv_d = invoice_date or _recent_weekday(6)
    due_d = due_date or _next_weekday(3)
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer",
        json={
            "party_id": party_id,
            "invoice_number": invoice_number,
            "invoice_date": inv_d.isoformat(),
            "due_date": due_d.isoformat(),
            "currency": "NOK",
            "lines": [
                {
                    "type_code": "kontorrekvisita",
                    "description": "Kontorrekvisita",
                    "gross_amount": gross_amount,
                    "tax_code": "1",
                }
            ],
        },
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


def _create_customer_invoice(
    client: TestClient,
    company_id: int,
    *,
    party_id: int,
    net_amount: str = "1000.00",
    issue_date: date | None = None,
) -> dict[str, Any]:
    d = issue_date or _recent_weekday(6)
    due = d + timedelta(days=14)
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/faktura",
        json={
            "party_id": party_id,
            "buyer_name": "Kunde Nord AS",
            "buyer_orgnr": "910000411",
            "buyer_address_line": "Industrigata 5",
            "buyer_postal_code": "0150",
            "buyer_city": "Oslo",
            "delivery_date": d.isoformat(),
            "delivery_place": "Oslo",
            "due_date": due.isoformat(),
            "lines": [
                {
                    "description": "Konsulenttjenester",
                    "quantity": "1",
                    "unit_price": net_amount,
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft.status_code == 201, draft.text
    doc_id = draft.json()["id"]
    issued = write(client, "POST", f"/api/v1/companies/{company_id}/faktura/{doc_id}/utsted")
    assert issued.status_code == 201, issued.text
    return dict(issued.json())


def _add_bank_account(
    client: TestClient,
    company_id: int,
    *,
    account: str = ACCOUNT_2,
    label: str = "Driftskonto 2",
    ledger_account_number: str = "1921",
) -> int:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={
            "account": account,
            "label": label,
            "ledger_account_number": ledger_account_number,
        },
    )
    assert res.status_code == 201, res.text
    found = next(a for a in res.json()["bank_accounts"] if a["account"] == account)
    return int(found["id"])


def _import_bank_csv(
    client: TestClient,
    company_id: int,
    bank_account_id: int,
    rows: list[tuple[date, str, str, str]],
) -> list[dict[str, Any]]:
    csv_lines = ["Dato;Beskrivelse;Motpart;Beløp"]
    for dt, desc, cp, signed_amt in rows:
        csv_lines.append(f"{dt:%d.%m.%Y};{desc};{cp};{signed_amt}")
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bank/kontoutskrifter/csv",
        data={"bank_account_id": str(bank_account_id)},
        files={"file": ("utskrift.csv", ("\n".join(csv_lines) + "\n").encode("utf-8"), "text/csv")},
    )
    assert res.status_code == 201, res.text
    listing = client.get(
        f"/api/v1/companies/{company_id}/bank/linjer",
        params={"bank_account_id": bank_account_id, "status": "uavstemt"},
    )
    assert listing.status_code == 200, listing.text
    return list(listing.json())


def _trial_balance_map(client: TestClient, company_id: int, year: int) -> dict[str, Decimal]:
    res = client.get(
        f"/api/v1/companies/{company_id}/regnskap/saldobalanse",
        params={"fra": f"{year}-01-01", "til": f"{year}-12-31"},
    )
    assert res.status_code == 200, res.text
    return {
        row["account_number"]: Decimal(str(row["closing_balance"])) for row in res.json()["rows"]
    }


def _seed_psd2_instruction(
    client: TestClient,
    *,
    company_id: int,
    consent_id: int,
    connected_account_id: int,
    amount: str,
    due_date: date,
    kind: str = BankPaymentKind.DOMESTIC.value,
    status: str = "Completed",
    end_to_end_id: str = "MYN-TEST-E2E-1",
    purpose_code: str = "VATX",
    mva_filing_id: int | None = None,
    payroll_run_id: int | None = None,
    creditor_name: str = "Skatteetaten",
) -> int:
    async def _go() -> int:
        async with _sessions(client)() as db:
            row = BankPaymentInstruction(
                company_id=company_id,
                provider=OpenBankingProviderCode.ZTL.value,
                kind=kind,
                consent_id=consent_id,
                connected_account_id=connected_account_id,
                external_payment_id=f"ext-{end_to_end_id}",
                end_to_end_id=end_to_end_id,
                source_account=ACCOUNT_1,
                source_currency="NOK",
                creditor_name=creditor_name,
                creditor_account=CREDITOR_NO,
                creditor_country="NO",
                amount=Decimal(amount),
                currency="NOK",
                due_date=due_date,
                remittance_type="payroll" if kind == BankPaymentKind.PAYROLL.value else "message",
                message="Testbetaling",
                purpose_code=purpose_code,
                mva_filing_id=mva_filing_id,
                payroll_run_id=payroll_run_id,
                status=status,
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            db.add(row)
            await db.commit()
            await db.refresh(row)
            return int(row.id)

    return asyncio.run(_go())


# --- Bug #7: Duplicate supplier invoice bank initiation -------------------------


def test_supplier_invoice_cannot_be_sent_to_bank_twice_until_cancelled(
    client: TestClient,
    fake_ztl: FakeZtlServer,
) -> None:
    company = _make_company(client, email="dup-pay@example.no")
    cid = company["id"]
    hdr = {"User-Agent": BROWSER_UA}
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    supplier = _create_party(client, cid, name="Leverandør AS")
    inv = _create_supplier_invoice(
        client,
        cid,
        party_id=supplier["id"],
        invoice_number="INV-DUP-7",
        gross_amount="1250.00",
        due_date=_next_weekday(2),
    )

    body = {
        "supplier_invoice_ids": [inv["id"]],
        "creditor_accounts": {str(inv["id"]): CREDITOR_NO},
        "connected_account_id": acct_id,
    }
    first = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json=body,
        headers=hdr,
    )
    assert first.status_code == 201, first.text
    first_instr_id = first.json()["instructions"][0]["id"]

    # Second attempt for the same invoice must be blocked with 409 Conflict.
    second = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json=body,
        headers=hdr,
    )
    assert second.status_code == 409, second.text
    assert second.json()["code"] == "open_banking_conflict"
    assert "INV-DUP-7" in second.json()["detail"]

    # Direct /betalinger initiation with the same supplier_invoice_id is also blocked.
    direct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "Leverandør AS",
                    "creditor_account": CREDITOR_NO,
                    "amount": "1250.00",
                    "due_date": _next_weekday(2).isoformat(),
                    "message": "INV-DUP-7",
                    "supplier_invoice_id": inv["id"],
                }
            ],
        },
        headers=hdr,
    )
    assert direct.status_code == 409, direct.text

    # Once the first instruction is Cancelled, re-initiating payment succeeds cleanly.
    async def _mark_cancelled() -> None:
        async with _sessions(client)() as db:
            row = await db.scalar(
                select(BankPaymentInstruction).where(BankPaymentInstruction.id == first_instr_id)
            )
            assert row is not None
            row.status = "Cancelled"
            await db.commit()

    asyncio.run(_mark_cancelled())
    retry = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json=body,
        headers=hdr,
    )
    assert retry.status_code == 201, retry.text


# --- Bug #9: Duplicate settlement booking prevented; reversal unlocks re-book ---


def test_settlement_dedup_blocks_duplicate_and_allows_after_reversal(
    client: TestClient,
) -> None:
    company = _make_company(client, email="dup-oppgjor@example.no")
    cid = company["id"]
    settle_day = _recent_weekday(4)
    payload = {
        "provider": "vipps",
        "settlement_reference": "VIPPS-42",
        "settlement_date": settle_day.isoformat(),
        "gross_sales": "2500.00",
        "refunds": "250.00",
        "fees": "43.75",
        "tax_code": "3",
        "income_account": "3000",
        "payout_account": "1920",
        "fee_account": "7770",
    }

    first = write(client, "POST", f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor", json=payload)
    assert first.status_code == 201, first.text
    first_voucher_id = first.json()["voucher_id"]

    # Booking the exact same provider + settlement_reference again returns 409 Conflict.
    dup = write(client, "POST", f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor", json=payload)
    assert dup.status_code == 409, dup.text
    assert dup.json()["code"] == "duplicate_settlement"
    assert "VIPPS-42" in dup.json()["detail"]

    # Different provider with the same reference is allowed.
    other_provider = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor",
        json={**payload, "provider": "stripe"},
    )
    assert other_provider.status_code == 201, other_provider.text

    # Reversing the first voucher allows re-booking vipps + VIPPS-42 cleanly.
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{first_voucher_id}/reversal",
        json={"explanation": "Reverserer feilført Vipps-oppgjør for ny bokføring"},
    )
    assert rev.status_code in (200, 201), rev.text

    rebooked = write(
        client, "POST", f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor", json=payload
    )
    assert rebooked.status_code == 201, rebooked.text


# --- Bug #14: «Bokfør betaling» vs bank-line booking duplicate protection -----


def test_bokfor_betaling_blocked_when_mva_or_salary_already_booked_from_bank_line(
    client: TestClient,
    fake_ztl: FakeZtlServer,
) -> None:
    company = _make_company(client, email="dup-mva-lonn@example.no")
    cid = company["id"]
    consent_id, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    pay_day = _recent_weekday(3)

    ba_res = client.get(f"/api/v1/companies/{cid}")
    assert ba_res.status_code == 200
    primary_ba_id = int(ba_res.json()["bank_accounts"][0]["id"])

    lines = _import_bank_csv(
        client,
        cid,
        primary_ba_id,
        [
            (pay_day, "Mva oppgjør termin", "Skatteetaten", "-10000,00"),
            (pay_day, "Lønn utbetaling", "Ola Nordmann", "-25000,00"),
        ],
    )
    mva_line = next(ln for ln in lines if Decimal(str(ln["amount"])) == Decimal("10000.00"))
    sal_line = next(ln for ln in lines if Decimal(str(ln["amount"])) == Decimal("25000.00"))

    book_mva_line = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{mva_line['id']}/bilag",
        json={"type_code": "mva_oppgjor", "description": "Mva-oppgjør fra bank"},
    )
    assert book_mva_line.status_code == 201, book_mva_line.text

    book_sal_line = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{sal_line['id']}/bilag",
        json={"type_code": "lonn_utbetaling", "description": "Utbetalt lønn fra bank"},
    )
    assert book_sal_line.status_code == 201, book_sal_line.text

    mva_instr_id = _seed_psd2_instruction(
        client,
        company_id=cid,
        consent_id=consent_id,
        connected_account_id=acct_id,
        amount="10000.00",
        due_date=pay_day,
        kind=BankPaymentKind.DOMESTIC.value,
        end_to_end_id="MYN-MVA-NO-E2E",
        purpose_code="VATX",
    )
    payroll_instr_id = _seed_psd2_instruction(
        client,
        company_id=cid,
        consent_id=consent_id,
        connected_account_id=acct_id,
        amount="25000.00",
        due_date=pay_day,
        kind=BankPaymentKind.PAYROLL.value,
        end_to_end_id="MYN-SAL-NO-E2E",
        purpose_code="SALA",
        creditor_name="Ola Nordmann",
    )
    sal_psd2_book = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{payroll_instr_id}/bokfor",
        json={"paid_on": pay_day.isoformat()},
    )
    assert sal_psd2_book.status_code == 409, sal_psd2_book.text
    assert sal_psd2_book.json()["code"] == "open_banking_conflict"

    async def _attach_mva_filing() -> None:
        async with _sessions(client)() as db:
            filing = MvaFiling(
                company_id=cid,
                year=pay_day.year,
                period_type="tomnd",
                period_index=1,
                category="alminnelig",
                status="sendt",
                reference="MVA-REF-14",
                melding_xml="<mva/>",
                content_hash="a" * 64,
                fastsatt_merverdiavgift=Decimal("10000.00"),
                lines=[],
                validation_status="GYLDIG",
                validation_xml="<ok/>",
            )
            db.add(filing)
            await db.flush()
            instr = await db.scalar(
                select(BankPaymentInstruction).where(BankPaymentInstruction.id == mva_instr_id)
            )
            assert instr is not None
            instr.mva_filing_id = filing.id
            await db.commit()

    asyncio.run(_attach_mva_filing())
    mva_psd2_book = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{mva_instr_id}/bokfor",
        json={"paid_on": pay_day.isoformat()},
    )
    assert mva_psd2_book.status_code == 409, mva_psd2_book.text
    assert mva_psd2_book.json()["code"] == "open_banking_conflict"

    # Reverse direction: unmatched forskuddstrekk voucher blocks bank-line duplicate,
    # while two identical matched employee salary lines both succeed.
    cf_tax = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "forskuddstrekk",
            "occurred_on": pay_day.isoformat(),
            "gross_amount": "8000.00",
            "description": "Forskuddstrekk direkte",
        },
    )
    assert cf_tax.status_code == 201, cf_tax.text

    extra_lines = _import_bank_csv(
        client,
        cid,
        primary_ba_id,
        [
            (pay_day, "Skattetrekk", "Skatteetaten", "-8000,00"),
            (pay_day, "Lønn Ansatt A", "Ansatt A", "-18000,00"),
            (pay_day, "Lønn Ansatt B", "Ansatt B", "-18000,00"),
        ],
    )
    tax_line = next(ln for ln in extra_lines if Decimal(str(ln["amount"])) == Decimal("8000.00"))
    dup_tax_bank = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{tax_line['id']}/bilag",
        json={"type_code": "forskuddstrekk", "description": "Forskuddstrekk fra bank"},
    )
    assert dup_tax_bank.status_code == 409, dup_tax_bank.text

    emp_lines = [ln for ln in extra_lines if Decimal(str(ln["amount"])) == Decimal("18000.00")]
    assert len(emp_lines) == 2
    for idx, emp_ln in enumerate(emp_lines, start=1):
        ok_emp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/linjer/{emp_ln['id']}/bilag",
            json={"type_code": "lonn_utbetaling", "description": f"Lønn ansatt {idx}"},
        )
        assert ok_emp.status_code == 201, ok_emp.text

    # Booking a bank line with an instruction's EndToEndId marks settled_transaction_pk.
    e2e_code = "MYN-E2E-SYNC-14"
    synced_instr_id = _seed_psd2_instruction(
        client,
        company_id=cid,
        consent_id=consent_id,
        connected_account_id=acct_id,
        amount="3333.00",
        due_date=pay_day,
        kind=BankPaymentKind.DOMESTIC.value,
        end_to_end_id=e2e_code,
        purpose_code="SUPP",
    )
    e2e_lines = _import_bank_csv(
        client,
        cid,
        primary_ba_id,
        [(pay_day, "Leverandørutgift", "Leverandør", "-3333,00")],
    )
    e2e_line = next(ln for ln in e2e_lines if Decimal(str(ln["amount"])) == Decimal("3333.00"))

    async def _stamp_e2e() -> None:
        async with _sessions(client)() as db:
            ln = await db.scalar(
                select(BankStatementLine).where(BankStatementLine.id == e2e_line["id"])
            )
            assert ln is not None
            ln.end_to_end_id = e2e_code
            await db.commit()

    asyncio.run(_stamp_e2e())
    booked_e2e = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{e2e_line['id']}/bilag",
        json={"type_code": "kontorrekvisita", "description": "Kontorutstyr", "tax_code": "1"},
    )
    assert booked_e2e.status_code == 201, booked_e2e.text
    rebook_e2e = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{synced_instr_id}/bokfor",
        json={"paid_on": pay_day.isoformat(), "cashflow_type_code": "kontorrekvisita"},
    )
    assert rebook_e2e.status_code == 409, rebook_e2e.text


# --- Bug #20: Second bank account books to 1921 across all booking paths -------


def test_second_bank_account_books_on_1921_across_all_booking_paths(
    client: TestClient,
) -> None:
    company = _make_company(client, email="bank1921@example.no")
    cid = company["id"]
    acc2_id = _add_bank_account(client, cid, account=ACCOUNT_2, ledger_account_number="1921")
    d = _recent_weekday(3)

    supplier = _create_party(client, cid, name="Kontorland AS", party_type="leverandor")
    customer = _create_party(
        client, cid, name="Kunde Nord AS", party_type="kunde", orgnr="910000411"
    )
    sup_inv1 = _create_supplier_invoice(
        client, cid, party_id=supplier["id"], invoice_number="F-20A", gross_amount="1250.00"
    )
    sup_inv2 = _create_supplier_invoice(
        client, cid, party_id=supplier["id"], invoice_number="F-20B", gross_amount="500.00"
    )
    sup_inv3 = _create_supplier_invoice(
        client, cid, party_id=supplier["id"], invoice_number="F-20C", gross_amount="300.00"
    )
    cust_inv1 = _create_customer_invoice(client, cid, party_id=customer["id"], net_amount="1000.00")
    cust_inv2 = _create_customer_invoice(client, cid, party_id=customer["id"], net_amount="400.00")
    cust_inv3 = _create_customer_invoice(client, cid, party_id=customer["id"], net_amount="200.00")

    lines = _import_bank_csv(
        client,
        cid,
        acc2_id,
        [
            (d, "Betaling F-20A", "Kontorland AS", "-1250,00"),
            (d, "Innbetaling faktura 1", "Kunde Nord AS", "1250,00"),
            (d, "Samleutbetaling lev", "Kontorland AS", "-800,00"),
            (d, "Samleinnbetaling kunde", "Kunde Nord AS", "750,00"),
            (d, "Sammensatt oppgjør", "Tine", "450,00"),
        ],
    )
    by_desc = {ln["remittance"]: ln for ln in lines}

    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{by_desc['Betaling F-20A']['id']}"
        f"/leverandorfaktura/{sup_inv1['id']}",
    )
    assert r1.status_code == 201, r1.text

    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{by_desc['Innbetaling faktura 1']['id']}"
        f"/faktura/{cust_inv1['id']}",
    )
    assert r2.status_code == 201, r2.text

    r3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{by_desc['Samleutbetaling lev']['id']}"
        "/flere-fakturaer",
        json={
            "supplier_allocations": [
                {"supplier_invoice_id": sup_inv2["id"], "amount": "500.00"},
                {"supplier_invoice_id": sup_inv3["id"], "amount": "300.00"},
            ]
        },
    )
    assert r3.status_code == 201, r3.text

    r4 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{by_desc['Samleinnbetaling kunde']['id']}"
        "/flere-fakturaer",
        json={
            "allocations": [
                {"document_id": cust_inv2["id"], "amount": "500.00"},
                {"document_id": cust_inv3["id"], "amount": "250.00"},
            ]
        },
    )
    assert r4.status_code == 201, r4.text

    r5 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{by_desc['Sammensatt oppgjør']['id']}/sammensatt",
        json={
            "description": "Sammensatt innbetaling",
            "lines": [
                {"type_code": "salg_hoy_sats", "gross_amount": "500.00", "tax_code": "3"},
                {"type_code": "bankgebyr", "gross_amount": "50.00", "tax_code": "0"},
            ],
        },
    )
    assert r5.status_code == 201, r5.text

    # 1920 untouched; 1921 holds exact net movement (-1250 + 1250 - 800 + 750 + 450 = +400.00).
    tb = _trial_balance_map(client, cid, d.year)
    assert tb.get("1920", Decimal("0.00")) == Decimal("0.00")
    assert tb.get("1921") == Decimal("400.00")


# --- Bug #43: Foreign payments refuse missing address (never fake Main Street) -


def test_cross_border_payment_refuses_missing_address_no_fake_placeholder(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = _make_company(client, email="fx-addr@example.no")
    cid = company["id"]
    hdr = {"User-Agent": BROWSER_UA}
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)

    d_day = _next_weekday(2)
    pinned = datetime(d_day.year, d_day.month, d_day.day, 10, 0, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: pinned)

    base_item = {
        "creditor_name": "Munich GmbH",
        "creditor_account": CREDITOR_DE_IBAN,
        "creditor_bic": "COBADEFFXXX",
        "creditor_country": "DE",
        "currency": "EUR",
        "amount": "500.00",
        "due_date": d_day.isoformat(),
        "message": "INV-43",
    }

    missing = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={"connected_account_id": acct_id, "items": [base_item]},
        headers=hdr,
    )
    assert missing.status_code == 422, missing.text
    detail_lower = missing.json()["detail"].lower()
    assert "gateadresse" in detail_lower
    assert "postnummer" in detail_lower
    assert "poststed" in detail_lower
    assert not any(
        path == "/api/v2/payments/cross-border" for _, path, _ in fake_ztl.recorded_requests
    )

    preflight = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/valuta/valider",
        json={"connected_account_id": acct_id, "item": base_item},
        headers=hdr,
    )
    assert preflight.status_code == 200, preflight.text
    assert preflight.json()["valid"] is False
    assert any("gateadresse" in err.lower() for err in preflight.json()["errors"])

    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    **base_item,
                    "creditor_street": "Maximilianstrasse 18",
                    "creditor_post_code": "80539",
                    "creditor_city": "Munich",
                }
            ],
        },
        headers=hdr,
    )
    assert ok.status_code == 201, ok.text
    cb_payload = next(
        body
        for _, path, body in fake_ztl.recorded_requests
        if path == "/api/v2/payments/cross-border"
    )
    sent_addr = cb_payload["to"]["contactInformation"]["address"]
    assert sent_addr["streetName"] == "Maximilianstrasse"
    assert sent_addr["buildingNumber"] == "18"
    assert sent_addr["postCode"] == "80539"
    assert sent_addr["city"] == "Munich"
    assert sent_addr["country"] == "DE"


# --- Bug #46: Partly rejected salary payout is PartiallyFailed, not Completed --


def test_partly_rejected_salary_payout_is_partially_failed_not_completed(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = _make_company(client, email="partial-payroll@example.no")
    cid = company["id"]
    hdr = {"User-Agent": BROWSER_UA}
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)

    payday = _next_weekday(1)
    pinned = datetime(payday.year, payday.month, payday.day, 9, 0, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: pinned)

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonn",
        json={
            "connected_account_id": acct_id,
            "due_date": payday.isoformat(),
            "recipients": [
                {"name": "Ola Nordmann", "account": CREDITOR_NO, "amount": "30000.00"},
                {"name": "Kari Nordmann", "account": CREDITOR_NO_2, "amount": "28000.00"},
            ],
        },
        headers=hdr,
    )
    assert created.status_code == 201, created.text
    pr_instr = created.json()["payroll_instruction"]
    ext_pr_id = pr_instr["external_payment_id"]

    items = fake_ztl.payroll_statuses[ext_pr_id]
    assert len(items) == 2
    items[0]["payrollStatus"] = "Completed"
    items[1]["payrollStatus"] = "Rejected"
    items[1]["statusReason"] = "InvalidAccount"

    polled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{pr_instr['id']}/oppdater",
        headers=hdr,
    )
    assert polled.status_code == 200, polled.text
    assert polled.json()["status"] == "PartiallyFailed"
    assert polled.json()["status"] != "Completed"

    book_partial = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{pr_instr['id']}/bokfor",
        json={"paid_on": payday.isoformat()},
    )
    assert book_partial.status_code == 409, book_partial.text
    assert "delvis avvist" in book_partial.json()["detail"].lower()

    async def _check_webhook_partial() -> str:
        async with _sessions(client)() as db:
            row = await db.scalar(
                select(BankPaymentInstruction).where(BankPaymentInstruction.id == pr_instr["id"])
            )
            assert row is not None
            row.status = "InProgress"
            row.payroll_transactions_json = [
                {**entry, "status": "InProgress"} for entry in (row.payroll_transactions_json or [])
            ]
            await db.flush()
            e2e_0 = str((row.payroll_transactions_json or [])[0]["endToEndId"])
            e2e_1 = str((row.payroll_transactions_json or [])[1]["endToEndId"])
            await ztl_service.process_ztl_webhook_event(
                db,
                payload={
                    "id": "wh-pr-partial-1",
                    "type": "PAYROLL_STATUS",
                    "occurredAt": utc_now().isoformat(),
                    "data": {"payrollId": ext_pr_id, "endToEndId": e2e_0, "status": "Completed"},
                },
            )
            await ztl_service.process_ztl_webhook_event(
                db,
                payload={
                    "id": "wh-pr-partial-2",
                    "type": "PAYROLL_STATUS",
                    "occurredAt": utc_now().isoformat(),
                    "data": {"payrollId": ext_pr_id, "endToEndId": e2e_1, "status": "Rejected"},
                },
            )
            await db.refresh(row)
            return row.status

    assert asyncio.run(_check_webhook_partial()) == "PartiallyFailed"
