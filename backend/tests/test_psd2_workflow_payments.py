"""Tests for Workstream 4: Human-only PSD2 workflow payment endpoints.

Covers all 4 workflow endpoints:
- ``POST /api/v1/companies/{company_id}/betalinger/bankkobling/leverandorfakturaer``
- ``POST /api/v1/companies/{company_id}/betalinger/bankkobling/lonnskjoringer/{payroll_run_id}``
- ``POST /api/v1/companies/{company_id}/betalinger/bankkobling/mva/{filing_id}``
- ``POST /api/v1/companies/{company_id}/betalinger/bankkobling/skattekrav``

Verifies NOK + cross-border FX supplier invoices, attestering approval blocks,
partial/over-outstanding guards, credit note & already-paid refusals, posted
payroll runs with international split + 2026 Fremtidens innkreving forskuddstrekk
business-day due date (skipping weekends and Norwegian public holidays), draft
payroll refusal, missing employee account naming, filed MVA payment + refund
refusal, Skatteetaten claim payments (TAXS/VATX with KID or message), strict
cross-company 404 isolation, role checks, human-only API key refusal (403
``not_for_agent_keys``), and English error i18n.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.bank import pain001 as pain001_module
from myntos.domain.bank.payment_models import BankPaymentInstruction
from myntos.domain.lonn.models import Employee, PayrollRun, PayrollRunLine, PayrollRunStatus
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.integrations import ztl_service
from tests.conftest import TEST_ORIGIN, agent_header, register, write
from tests.test_bank_api import YEAR
from tests.test_ztl_psd2 import (
    BROWSER_UA,
    CREDITOR_DE_IBAN,
    CREDITOR_NO,
    CREDITOR_NO_2,
    ORGNR_A,
    ORGNR_B,
    VALID_KID,
    FakeZtlServer,
    _create_company,
    _setup_ready_account,
    fake_ztl,
)

# Re-export fixture for pytest collection.
__all__ = ["fake_ztl"]

SWEDISH_IBAN = "SE4550000000058398257466"
SKATTEETATEN_MVA_ACCOUNT = "76940524802"
# Wednesday 2026-05-13 07:30 UTC == 09:30 Oslo time (before 11:00 salary cutoff,
# and the day before Kristi himmelfartsdag 2026-05-14).
FIXED_UTC_NOW = datetime(2026, 5, 13, 7, 30, tzinfo=UTC)


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    return cast(async_sessionmaker[AsyncSession], app.dependency_overrides[get_import_sessions]())


def _create_supplier(
    client: TestClient,
    cid: int,
    *,
    name: str = "Leverandør AS",
    country: str = "NO",
    address_line: str | None = "Storgata 12",
    postal_code: str | None = "0155",
    city: str | None = "Oslo",
) -> int:
    payload: dict[str, Any] = {
        "party_type": "leverandor",
        "name": name,
        "country": country,
    }
    if address_line is not None:
        payload["address_line"] = address_line
    if postal_code is not None:
        payload["postal_code"] = postal_code
    if city is not None:
        payload["city"] = city
    resp = write(client, "POST", f"/api/v1/companies/{cid}/parties", json=payload)
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def _create_supplier_invoice(
    client: TestClient,
    cid: int,
    *,
    party_id: int,
    invoice_number: str,
    gross_amount: str,
    supplier_bank_account: str | None = CREDITOR_NO,
    payment_reference: str | None = None,
    currency: str = "NOK",
    exchange_rate: str | None = None,
    invoice_date: str = f"{YEAR}-05-01",
    due_date: str = f"{YEAR}-05-20",
    is_credit_note: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "party_id": party_id,
        "invoice_number": invoice_number,
        "invoice_date": invoice_date,
        "due_date": due_date,
        "gross_amount": gross_amount,
        "type_code": "kontorrekvisita",
        "tax_code": "0",
        "description": f"Faktura {invoice_number}",
        "currency": currency,
        "is_credit_note": is_credit_note,
    }
    if supplier_bank_account is not None:
        payload["supplier_bank_account"] = supplier_bank_account
    if payment_reference is not None:
        payload["payment_reference"] = payment_reference
    if exchange_rate is not None:
        payload["exchange_rate"] = exchange_rate
    resp = write(client, "POST", f"/api/v1/companies/{cid}/leverandorfakturaer", json=payload)
    assert resp.status_code == 201, resp.text
    return cast(dict[str, Any], resp.json())


def _seed_payroll_run(
    client: TestClient,
    *,
    company_id: int,
    status: str = PayrollRunStatus.BOKFORT.value,
    year: int = 2026,
    month: int = 5,
    payday: date = date(2026, 5, 13),
    total_forskuddstrekk: Decimal = Decimal("14500.00"),
    employees: list[dict[str, Any]] | None = None,
) -> int:
    emp_specs = employees or [
        {
            "name": "Ola Nordmann",
            "bank_account": CREDITOR_NO,
            "country_code": "NO",
            "net_pay": Decimal("32000.00"),
            "fnr_hmac": "a" * 64,
        },
        {
            "name": "Sven Svensson",
            "bank_account": SWEDISH_IBAN,
            "country_code": "SE",
            "net_pay": Decimal("18000.00"),
            "address_line": "Kungsgatan 10",
            "postal_code": "11143",
            "city": "Stockholm",
            "fnr_hmac": "b" * 64,
        },
    ]

    async def _run() -> int:
        async with _sessions(client)() as db:
            run = PayrollRun(
                company_id=company_id,
                year=year,
                month=month,
                period=f"{year}-{month:02d}",
                payday=payday,
                status=status,
                total_gross=sum((e["net_pay"] for e in emp_specs), Decimal("0.00"))
                + total_forskuddstrekk,
                total_forskuddstrekk=total_forskuddstrekk,
                total_net=sum((e["net_pay"] for e in emp_specs), Decimal("0.00")),
            )
            db.add(run)
            await db.flush()
            for idx, spec in enumerate(emp_specs, start=1):
                emp = Employee(
                    company_id=company_id,
                    full_name=spec["name"],
                    bank_account=spec.get("bank_account"),
                    fnr_encrypted=b"encrypted-fnr-test",
                    fnr_hmac=f"{company_id}-{run.id}-{idx}-{spec.get('fnr_hmac', 'x')[:40]}",
                    fnr_masked="010190 *****",
                    country_code=spec.get("country_code", "NO"),
                    address_line=spec.get("address_line"),
                    postal_code=spec.get("postal_code"),
                    city=spec.get("city"),
                )
                db.add(emp)
                await db.flush()
                line = PayrollRunLine(
                    company_id=company_id,
                    payroll_run_id=run.id,
                    employee_id=emp.id,
                    employee_name=emp.full_name,
                    skattekort_type="tabellkort",
                    gross_salary=spec["net_pay"],
                    forskuddstrekk=Decimal("0.00"),
                    net_pay=spec["net_pay"],
                )
                db.add(line)
            await db.commit()
            return int(run.id)

    return asyncio.run(_run())


def _seed_mva_filing(
    client: TestClient,
    *,
    company_id: int,
    year: int = YEAR,
    termin: int = 1,
    payment_account: str | None = SKATTEETATEN_MVA_ACCOUNT,
    payment_kid: str | None = VALID_KID,
    payment_amount: Decimal | None = Decimal("18500.00"),
    payment_due: date | None = date(2026, 6, 10),
) -> int:
    async def _run() -> int:
        async with _sessions(client)() as db:
            filing = MvaFiling(
                company_id=company_id,
                year=year,
                period_type="to_mnd",
                period_index=termin,
                category="alminnelig",
                status=FilingStatus.MOTTATT.value,
                reference=str(uuid.uuid4()),
                melding_xml="<mvaMeldingDto/>",
                content_hash=uuid.uuid4().hex + uuid.uuid4().hex,
                fastsatt_merverdiavgift=payment_amount or Decimal("0.00"),
                lines=[],
                validation_status="OK",
                validation_xml="<validering/>",
                validated_at=utc_now(),
                submitted_at=utc_now(),
                payment_account=payment_account,
                payment_kid=payment_kid,
                payment_amount=payment_amount,
                payment_due=payment_due,
            )
            db.add(filing)
            await db.commit()
            return int(filing.id)

    return asyncio.run(_run())


def test_supplier_invoice_payments_nok_fx_attestering_and_guards(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ztl_service, "utc_now", lambda: FIXED_UTC_NOW)

    comp, sess = _create_company(client, orgnr=ORGNR_A, name="Leverandør PSD2 AS")
    cid = comp["id"]
    _setup_ready_account(client, fake_ztl, company_id=cid)
    headers = {"User-Agent": BROWSER_UA}

    # 1. Single overdue NOK invoice with valid KID -> due_date defaults to today, remittance ocr
    sup_no = _create_supplier(client, cid, name="Norsk Leverandør AS")
    inv_kid = _create_supplier_invoice(
        client,
        cid,
        party_id=sup_no,
        invoice_number="INV-1001",
        gross_amount="2500.00",
        supplier_bank_account=CREDITOR_NO,
        payment_reference=VALID_KID,
        invoice_date=f"{YEAR}-04-01",
        due_date=f"{YEAR}-04-20",
    )
    resp1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"supplier_invoice_ids": [inv_kid["id"], inv_kid["id"]]},
        headers=headers,
    )
    assert resp1.status_code == 201, resp1.text
    data1 = resp1.json()
    assert data1["succeeded_count"] == 1
    assert data1["failed_count"] == 0
    assert len(data1["instructions"]) == 1
    instr1 = data1["instructions"][0]
    assert instr1["supplier_invoice_id"] == inv_kid["id"]
    assert instr1["kind"] == "domestic"
    assert instr1["kid"] == VALID_KID
    assert instr1["remittance_type"] == "ocr"
    assert instr1["purpose_code"] == "SUPP"
    assert instr1["amount"] == "2500.00"
    assert instr1["due_date"] == FIXED_UTC_NOW.date().isoformat()

    # 2. Multi-invoice basket: partial override + FX cross-border supplier invoice
    sup_de = _create_supplier(
        client,
        cid,
        name="Berlin Cloud GmbH",
        country="DE",
        address_line="Friedrichstrasse 99",
        postal_code="10117",
        city="Berlin",
    )
    inv_msg = _create_supplier_invoice(
        client,
        cid,
        party_id=sup_no,
        invoice_number="INV-1002",
        gross_amount="4000.00",
        supplier_bank_account=CREDITOR_NO_2,
        payment_reference=None,
        due_date="2026-05-20",
    )
    inv_fx = _create_supplier_invoice(
        client,
        cid,
        party_id=sup_de,
        invoice_number="EU-500",
        gross_amount="150.00",
        supplier_bank_account=None,
        currency="EUR",
        exchange_rate="11.500000",
        due_date="2026-05-21",
    )
    resp2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={
            "supplier_invoice_ids": [inv_msg["id"], inv_fx["id"]],
            "amounts": {str(inv_msg["id"]): "1500.00"},
            "creditor_accounts": {str(inv_fx["id"]): CREDITOR_DE_IBAN},
        },
        headers=headers,
    )
    assert resp2.status_code == 201, resp2.text
    data2 = resp2.json()
    assert data2["basket_group_id"] is not None
    assert data2["succeeded_count"] == 2
    by_inv = {i["supplier_invoice_id"]: i for i in data2["instructions"]}
    assert by_inv[inv_msg["id"]]["amount"] == "1500.00"
    assert by_inv[inv_msg["id"]]["message"] == "Faktura INV-1002"
    assert by_inv[inv_msg["id"]]["kind"] == "domestic"
    assert by_inv[inv_fx["id"]]["kind"] == "cross_border"
    assert by_inv[inv_fx["id"]]["currency"] == "EUR"
    assert by_inv[inv_fx["id"]]["amount"] == "150.00"
    assert by_inv[inv_fx["id"]]["creditor_country"] == "DE"
    assert by_inv[inv_fx["id"]]["exchange_rate"] == "11.6500"

    # 3. Over-outstanding refusal (422)
    over = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={
            "supplier_invoice_ids": [inv_msg["id"]],
            "amounts": {str(inv_msg["id"]): "9999.00"},
        },
        headers=headers,
    )
    assert over.status_code == 422
    assert over.json()["code"] == "invalid_open_banking_request"

    # 4. Credit note refusal (422) + English translation check
    credit = _create_supplier_invoice(
        client,
        cid,
        party_id=sup_no,
        invoice_number="KN-1",
        gross_amount="500.00",
        is_credit_note=True,
    )
    cn_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"supplier_invoice_ids": [credit["id"]]},
        headers={**headers, "Accept-Language": "en"},
    )
    assert cn_resp.status_code == 422
    assert "cannot be paid as an outgoing transfer" in cn_resp.json()["detail"]

    # 5. Missing supplier bank account refusal (422)
    inv_no_acct = _create_supplier_invoice(
        client,
        cid,
        party_id=sup_no,
        invoice_number="NO-ACCT-1",
        gross_amount="800.00",
        supplier_bank_account=None,
    )
    no_acct_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"supplier_invoice_ids": [inv_no_acct["id"]]},
        headers=headers,
    )
    assert no_acct_resp.status_code == 422
    assert "mangler leverandørens kontonummer" in no_acct_resp.json()["detail"]

    # 6. Already-paid invoice refusal (409)
    pay_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_kid['id']}/betalinger",
        json={"paid_on": f"{YEAR}-05-10", "amount": "2500.00", "payment_method": "bank"},
    )
    assert pay_res.status_code == 201, pay_res.text
    paid_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"supplier_invoice_ids": [inv_kid["id"]]},
        headers=headers,
    )
    assert paid_resp.status_code == 409
    assert paid_resp.json()["code"] == "open_banking_conflict"

    # 7. Attestering purchase-approval blocking rule -> 409 before approval, 201 after approval
    rule_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={
            "name": "Større innkjøp",
            "document_kind": "leverandorfaktura",
            "min_amount": "10000.00",
            "required_role": "owner",
            "block_payment_until_approved": True,
        },
    )
    assert rule_resp.status_code == 201, rule_resp.text
    big_inv = _create_supplier_invoice(
        client,
        cid,
        party_id=sup_no,
        invoice_number="BIG-9000",
        gross_amount="15000.00",
        supplier_bank_account=CREDITOR_NO,
    )
    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"supplier_invoice_ids": [big_inv["id"]]},
        headers={**headers, "Accept-Language": "en"},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "open_banking_conflict"
    assert "requires purchase approval before payment" in blocked.json()["detail"]

    # Submit and approve, then PSD2 payment succeeds.
    req_sub = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": big_inv["id"]},
    )
    assert req_sub.status_code == 201, req_sub.text
    req_id = req_sub.json()["id"]
    req_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={"comment": "OK"},
    )
    assert req_ok.status_code == 200, req_ok.text
    unblocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"supplier_invoice_ids": [big_inv["id"]]},
        headers=headers,
    )
    assert unblocked.status_code == 201, unblocked.text

    # 8. Cross-company 404 isolation
    comp_b, _ = _create_company(client, orgnr=ORGNR_B, name="Annet Selskap AS", session=sess)
    _setup_ready_account(client, fake_ztl, company_id=comp_b["id"])
    foreign = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_b['id']}/betalinger/bankkobling/leverandorfakturaer",
        json={"supplier_invoice_ids": [big_inv["id"]]},
        headers=headers,
    )
    assert foreign.status_code == 404


def test_payroll_run_split_forskuddstrekk_business_day_and_guards(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Wednesday 2026-05-13 09:30 Oslo time -> next day 2026-05-14 is Kristi himmelfartsdag,
    # so next Norwegian business day is Friday 2026-05-15!
    monkeypatch.setattr(ztl_service, "utc_now", lambda: FIXED_UTC_NOW)

    comp, sess = _create_company(client, orgnr=ORGNR_A, name="Lønn PSD2 AS")
    cid = comp["id"]
    _setup_ready_account(client, fake_ztl, company_id=cid)
    headers = {"User-Agent": BROWSER_UA}

    # 1. Posted payroll run with NO + SE employee + forskuddstrekk
    run_id = _seed_payroll_run(
        client,
        company_id=cid,
        status=PayrollRunStatus.BOKFORT.value,
        year=2026,
        month=5,
        payday=date(2026, 5, 13),
        total_forskuddstrekk=Decimal("16200.00"),
    )
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/{run_id}",
        json={"include_forskuddstrekk": True},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["requires_separate_sca"] is True
    assert body["timing_note"] is not None
    assert body["payroll_instruction"] is not None
    assert body["payroll_instruction"]["kind"] == "payroll"
    assert body["payroll_instruction"]["purpose_code"] == "SALA"
    assert body["payroll_instruction"]["payroll_run_id"] == run_id
    assert body["payroll_instruction"]["amount"] == "32000.00"
    assert body["payroll_instruction"]["due_date"] == "2026-05-13"

    assert len(body["international_instructions"]) == 1
    intl = body["international_instructions"][0]
    assert intl["kind"] == "cross_border"
    assert intl["creditor_country"] == "SE"
    assert intl["payroll_run_id"] == run_id
    assert intl["amount"] == "18000.00"

    tax = body["forskuddstrekk_instruction"]
    assert tax is not None
    assert tax["kind"] == "domestic"
    assert tax["purpose_code"] == "TAXS"
    assert tax["creditor_name"] == pain001_module.SKATTEETATEN_NAME
    assert tax["creditor_account"] == pain001_module.SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT
    assert tax["amount"] == "16200.00"
    assert tax["payroll_run_id"] == run_id
    assert tax["message"] == "Forskuddstrekk 2026-05"
    # 2026-05-14 is Ascension Day (Kristi himmelfartsdag), so next business day is 2026-05-15.
    assert tax["due_date"] == "2026-05-15"

    # 2. Sending the same payroll run again while instructions are active -> 409 duplicate guard
    dup_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/{run_id}",
        json={
            "due_date": "2026-05-15",
            "include_forskuddstrekk": True,
            "forskuddstrekk_kid": VALID_KID,
        },
        headers=headers,
    )
    assert dup_resp.status_code == 409, dup_resp.text
    assert dup_resp.json()["code"] == "open_banking_conflict"

    # 2b. Once prior instructions are Rejected/Cancelled, retrying succeeds and Friday payout
    #     still skips Saturday 16 + Sunday 17 (Grunnlovsdagen) -> Monday 2026-05-18 with KID.
    async def _mark_run_instructions_inactive() -> None:
        async with _sessions(client)() as db:
            rows = list(
                await db.scalars(
                    select(BankPaymentInstruction).where(
                        BankPaymentInstruction.company_id == cid,
                        BankPaymentInstruction.payroll_run_id == run_id,
                    )
                )
            )
            assert len(rows) == 3
            rows[0].status = "Rejected"
            rows[1].status = "Cancelled"
            rows[2].status = "Cancelled"
            await db.commit()

    asyncio.run(_mark_run_instructions_inactive())
    resp_kid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/{run_id}",
        json={
            "due_date": "2026-05-15",
            "include_forskuddstrekk": True,
            "forskuddstrekk_kid": VALID_KID,
        },
        headers=headers,
    )
    assert resp_kid.status_code == 201, resp_kid.text
    tax_kid = resp_kid.json()["forskuddstrekk_instruction"]
    assert tax_kid["due_date"] == "2026-05-18"
    assert tax_kid["kid"] == VALID_KID
    assert tax_kid["message"] is None

    # 3. Draft / unposted payroll run -> 409 open_banking_conflict
    draft_id = _seed_payroll_run(
        client,
        company_id=cid,
        status=PayrollRunStatus.UTKAST.value,
        year=2026,
        month=6,
        payday=date(2026, 6, 25),
    )
    draft_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/{draft_id}",
        json={},
        headers={**headers, "Accept-Language": "en"},
    )
    assert draft_resp.status_code == 409
    assert draft_resp.json()["code"] == "open_banking_conflict"
    assert "payroll run must be posted" in draft_resp.json()["detail"].lower()

    # 4. Missing employee bank account -> 422 naming the employee
    missing_acct_run = _seed_payroll_run(
        client,
        company_id=cid,
        status=PayrollRunStatus.BOKFORT.value,
        year=2026,
        month=7,
        payday=date(2026, 7, 25),
        employees=[
            {
                "name": "Kari Kontoløs",
                "bank_account": None,
                "country_code": "NO",
                "net_pay": Decimal("29000.00"),
                "fnr_hmac": "c" * 64,
            }
        ],
    )
    missing_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/{missing_acct_run}",
        json={},
        headers=headers,
    )
    assert missing_resp.status_code == 422
    assert "Kari Kontoløs" in missing_resp.json()["detail"]

    # 5. Cross-company 404 isolation
    comp_b, _ = _create_company(client, orgnr=ORGNR_B, name="Lønn Annet AS", session=sess)
    foreign = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_b['id']}/betalinger/bankkobling/lonnskjoringer/{run_id}",
        json={},
        headers=headers,
    )
    assert foreign.status_code == 404


def test_mva_filing_and_skattekrav_payments(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ztl_service, "utc_now", lambda: FIXED_UTC_NOW)

    comp, sess = _create_company(client, orgnr=ORGNR_A, name="MVA Skatt PSD2 AS")
    cid = comp["id"]
    _setup_ready_account(client, fake_ztl, company_id=cid)
    headers = {"User-Agent": BROWSER_UA}

    # 1. Filed MVA return with payable betalingsinformasjon -> 201 VATX with mva_filing_id
    filing_ok = _seed_mva_filing(
        client,
        company_id=cid,
        termin=1,
        payment_account=SKATTEETATEN_MVA_ACCOUNT,
        payment_kid=VALID_KID,
        payment_amount=Decimal("22400.00"),
        payment_due=date(2026, 6, 10),
    )
    mva_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/mva/{filing_ok}",
        json={},
        headers=headers,
    )
    assert mva_resp.status_code == 201, mva_resp.text
    mva_instr = mva_resp.json()["instructions"][0]
    assert mva_instr["purpose_code"] == "VATX"
    assert mva_instr["mva_filing_id"] == filing_ok
    assert mva_instr["creditor_name"] == "Skatteetaten"
    assert mva_instr["creditor_account"] == SKATTEETATEN_MVA_ACCOUNT
    assert mva_instr["kid"] == VALID_KID
    assert mva_instr["amount"] == "22400.00"
    assert mva_instr["due_date"] == "2026-06-10"

    # 1b. Duplicate MVA filing payment while active -> 409 open_banking_conflict
    mva_dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/mva/{filing_ok}",
        json={},
        headers=headers,
    )
    assert mva_dup.status_code == 409, mva_dup.text
    assert mva_dup.json()["code"] == "open_banking_conflict"

    # 2. Refund MVA return (amount <= 0) -> 422 refusal
    filing_refund = _seed_mva_filing(
        client,
        company_id=cid,
        termin=2,
        payment_amount=Decimal("-4500.00"),
    )
    refund_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/mva/{filing_refund}",
        json={},
        headers={**headers, "Accept-Language": "en"},
    )
    assert refund_resp.status_code == 422
    assert "refund or zero balance due" in refund_resp.json()["detail"]

    # 3. Missing payment details -> 409 refusal
    filing_empty = _seed_mva_filing(
        client,
        company_id=cid,
        termin=3,
        payment_account=None,
        payment_kid=None,
        payment_amount=None,
        payment_due=None,
    )
    empty_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/mva/{filing_empty}",
        json={},
        headers=headers,
    )
    assert empty_resp.status_code == 409

    # 4. Cross-company MVA filing -> 404
    comp_b, _ = _create_company(client, orgnr=ORGNR_B, name="MVA Annet AS", session=sess)
    foreign_mva = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_b['id']}/betalinger/bankkobling/mva/{filing_ok}",
        json={},
        headers=headers,
    )
    assert foreign_mva.status_code == 404

    # 5. Skatteetaten claim payment with KID (TAXS) & without KID (VATX description fallback)
    claim_kid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/skattekrav",
        json={
            "creditor_account": SKATTEETATEN_MVA_ACCOUNT,
            "amount": "9100.00",
            "due_date": "2026-05-20",
            "kid": VALID_KID,
            "description": "Arbeidsgiveravgift 2. termin",
            "purpose_code": "TAXS",
        },
        headers=headers,
    )
    assert claim_kid.status_code == 201, claim_kid.text
    ck = claim_kid.json()["instructions"][0]
    assert ck["purpose_code"] == "TAXS"
    assert ck["kid"] == VALID_KID
    assert ck["message"] is None
    assert ck["amount"] == "9100.00"

    claim_msg = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/skattekrav",
        json={
            "creditor_account": SKATTEETATEN_MVA_ACCOUNT,
            "amount": "3200.50",
            "due_date": "2026-05-22",
            "description": "Restskatt merverdiavgift",
            "purpose_code": "VATX",
        },
        headers=headers,
    )
    assert claim_msg.status_code == 201, claim_msg.text
    cm = claim_msg.json()["instructions"][0]
    assert cm["purpose_code"] == "VATX"
    assert cm["kid"] is None
    assert cm["message"] == "Restskatt merverdiavgift"

    # 6. Invalid Norwegian account / invalid KID -> 422
    bad_acct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/skattekrav",
        json={
            "creditor_account": "12345678900",
            "amount": "500.00",
            "due_date": "2026-05-20",
        },
        headers=headers,
    )
    assert bad_acct.status_code == 422

    bad_kid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/skattekrav",
        json={
            "creditor_account": SKATTEETATEN_MVA_ACCOUNT,
            "amount": "500.00",
            "due_date": "2026-05-20",
            "kid": "1234567890",
        },
        headers=headers,
    )
    assert bad_kid.status_code == 422


def test_all_four_workflow_endpoints_are_human_only_and_require_manage_role(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ztl_service, "utc_now", lambda: FIXED_UTC_NOW)

    comp, _ = _create_company(client, orgnr=ORGNR_A, name="Sikkerhet PSD2 AS")
    cid = comp["id"]
    _setup_ready_account(client, fake_ztl, company_id=cid)

    sup = _create_supplier(client, cid, name="Test Lev AS")
    inv = _create_supplier_invoice(
        client, cid, party_id=sup, invoice_number="SEC-1", gross_amount="1000.00"
    )
    run_id = _seed_payroll_run(client, company_id=cid, year=2026, month=5)
    filing_id = _seed_mva_filing(client, company_id=cid, termin=1)

    endpoints: list[tuple[str, dict[str, Any]]] = [
        (
            f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
            {"supplier_invoice_ids": [inv["id"]]},
        ),
        (
            f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/{run_id}",
            {},
        ),
        (
            f"/api/v1/companies/{cid}/betalinger/bankkobling/mva/{filing_id}",
            {},
        ),
        (
            f"/api/v1/companies/{cid}/betalinger/bankkobling/skattekrav",
            {
                "creditor_account": SKATTEETATEN_MVA_ACCOUNT,
                "amount": "500.00",
                "due_date": "2026-05-20",
            },
        ),
    ]

    # 1. API keys with full scopes (read+write+post) are strictly refused (403 not_for_agent_keys).
    ak_headers = {
        **agent_header(client, cid, scopes=["read", "write", "post"]),
        "User-Agent": BROWSER_UA,
    }
    for path, payload in endpoints:
        resp = client.post(path, json=payload, headers=ak_headers)
        assert resp.status_code == 403, f"{path}: {resp.status_code} {resp.text}"
        assert resp.json()["code"] == "not_for_agent_keys", f"{path}: {resp.text}"

    # 2. A member without organization:manage (member) gets 403 permission_denied.
    inv_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "bokforer-psd2@example.com", "role": "member"},
    )
    assert inv_resp.status_code == 201, inv_resp.text
    token = inv_resp.json()["invite_url"].split("token=", maxsplit=1)[1]

    colleague = TestClient(client.app, base_url=TEST_ORIGIN)
    register(colleague, "bokforer-psd2@example.com")
    accept = write(colleague, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert accept.status_code == 200, accept.text

    for path, payload in endpoints:
        resp = write(colleague, "POST", path, json=payload, headers={"User-Agent": BROWSER_UA})
        assert resp.status_code == 403, f"{path}: {resp.status_code} {resp.text}"
        assert resp.json()["code"] == "permission_denied", f"{path}: {resp.text}"


def test_supplier_invoice_missing_ocr_agreement_falls_back_to_message_and_explicit_overrides(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reproduce production INVALID_OCR ('No valid OCR agreement was found') and verify all paths.

    1. When ZTL explicitly reports 'No valid OCR agreement was found' on a supplier invoice,
       Myntos retries with a plain invoice-number message and returns an explicit warning
       before BankID signing (localized in both Norwegian and English).
    2. When ZTL returns a generic INVALID_KID without proving missing OCR agreement, Myntos
       does NOT silently drop KID; it returns 422 ``open_banking_ocr_not_supported``.
    3. Explicit ``messages`` / ``use_message_instead_of_kid`` overrides send a plain message
       immediately without attempting OCR.
    4. MVA filings to Skatteetaten NEVER fall back away from KID.
    """
    monkeypatch.setattr(ztl_service, "utc_now", lambda: FIXED_UTC_NOW)

    comp, _ = _create_company(client, orgnr=ORGNR_A, name="DIALGA Test AS")
    cid = comp["id"]
    _setup_ready_account(client, fake_ztl, company_id=cid)
    headers = {"User-Agent": BROWSER_UA}

    sup_id = _create_supplier(client, cid, name="Nordisk Programvare AS")
    inv = _create_supplier_invoice(
        client,
        cid,
        party_id=sup_id,
        invoice_number="5",
        gross_amount="61.25",
        supplier_bank_account=CREDITOR_NO,
        payment_reference="2026113056",
        invoice_date=f"{YEAR}-05-01",
        due_date=f"{YEAR}-05-20",
    )

    # 1. Exact production failure: INVALID_OCR + "No valid OCR agreement was found" -> auto-fallback
    fake_ztl.reject_ocr_for_account = (
        CREDITOR_NO,
        "INVALID_OCR",
        "No valid OCR agreement was found",
    )
    resp_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"supplier_invoice_ids": [inv["id"]]},
        headers=headers,
    )
    assert resp_nb.status_code == 201, resp_nb.text
    data_nb = resp_nb.json()
    assert data_nb["succeeded_count"] == 1
    assert data_nb["failed_count"] == 0
    instr_nb = data_nb["instructions"][0]
    assert instr_nb["remittance_type"] == "message"
    assert instr_nb["kid"] is None
    assert instr_nb["message"] == "Faktura 5"
    assert any("mangler OCR-avtale for KID (2026113056)" in w for w in data_nb["warnings"])
    assert any("Faktura 5" in w for w in data_nb["warnings"])

    # Verify ZTL actually received OCR first and then plain message on retry
    dom_calls = [
        body for m, p, body in fake_ztl.recorded_requests if m == "POST" and p == "/api/v2/payments"
    ]
    assert len(dom_calls) == 2
    assert dom_calls[0]["remittanceInformation"] == {"type": "ocr", "value": "2026113056"}
    assert dom_calls[1]["remittanceInformation"] == {"type": "message", "value": "Faktura 5"}

    # English warning localization check (use a fresh invoice so duplicate-payment guard passes)
    inv_en = _create_supplier_invoice(
        client,
        cid,
        party_id=sup_id,
        invoice_number="6",
        gross_amount="61.25",
        supplier_bank_account=CREDITOR_NO,
        payment_reference="2026113056",
        invoice_date=f"{YEAR}-05-01",
        due_date=f"{YEAR}-05-20",
    )
    resp_en = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"supplier_invoice_ids": [inv_en["id"]]},
        headers={**headers, "Accept-Language": "en"},
    )
    assert resp_en.status_code == 201, resp_en.text
    assert any(
        "does not have an OCR agreement for KID (2026113056)" in w
        for w in resp_en.json()["warnings"]
    )

    # 2. Ambiguous INVALID_KID (no missing-OCR reason) -> NO silent fallback -> 422 code
    inv_bad = _create_supplier_invoice(
        client,
        cid,
        party_id=sup_id,
        invoice_number="7",
        gross_amount="61.25",
        supplier_bank_account=CREDITOR_NO,
        payment_reference="2026113056",
        invoice_date=f"{YEAR}-05-01",
        due_date=f"{YEAR}-05-20",
    )
    fake_ztl.reject_ocr_for_account = (
        CREDITOR_NO,
        "INVALID_KID",
        "KID length mismatch",
    )
    resp_err = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"supplier_invoice_ids": [inv_bad["id"]]},
        headers=headers,
    )
    assert resp_err.status_code == 422, resp_err.text
    assert resp_err.json()["code"] == "open_banking_ocr_not_supported"

    # 3. Explicit override via messages / use_message_instead_of_kid succeeds on the first ZTL call
    inv_ov = _create_supplier_invoice(
        client,
        cid,
        party_id=sup_id,
        invoice_number="8",
        gross_amount="61.25",
        supplier_bank_account=CREDITOR_NO,
        payment_reference="2026113056",
        invoice_date=f"{YEAR}-05-01",
        due_date=f"{YEAR}-05-20",
    )
    before_count = len(
        [1 for m, p, _ in fake_ztl.recorded_requests if m == "POST" and p == "/api/v2/payments"]
    )
    resp_override = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={
            "supplier_invoice_ids": [inv_ov["id"]],
            "use_message_instead_of_kid": [inv_ov["id"]],
            "messages": {str(inv_ov["id"]): "Faktura 5 abonnement"},
        },
        headers=headers,
    )
    assert resp_override.status_code == 201, resp_override.text
    instr_ov = resp_override.json()["instructions"][0]
    assert instr_ov["remittance_type"] == "message"
    assert instr_ov["kid"] is None
    assert instr_ov["message"] == "Faktura 5 abonnement"
    assert resp_override.json()["warnings"] == []
    after_calls = [
        body for m, p, body in fake_ztl.recorded_requests if m == "POST" and p == "/api/v2/payments"
    ]
    assert len(after_calls) == before_count + 1
    assert after_calls[-1]["remittanceInformation"] == {
        "type": "message",
        "value": "Faktura 5 abonnement",
    }

    # 4. MVA filings NEVER silently fall back away from KID
    filing_id = _seed_mva_filing(
        client,
        company_id=cid,
        payment_account=SKATTEETATEN_MVA_ACCOUNT,
        payment_kid=VALID_KID,
        payment_amount=Decimal("12500.00"),
        payment_due=date(YEAR, 6, 10),
    )
    fake_ztl.reject_ocr_for_account = (
        SKATTEETATEN_MVA_ACCOUNT,
        "INVALID_OCR",
        "No valid OCR agreement was found",
    )
    resp_mva = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/mva/{filing_id}",
        json={},
        headers=headers,
    )
    assert resp_mva.status_code == 422, resp_mva.text
    assert resp_mva.json()["code"] == "open_banking_ocr_not_supported"
