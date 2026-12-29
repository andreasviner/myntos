"""Regression tests for payment safety, PSD2 batch retries, payroll recovery, and VAT defaults.

Covers:
1. Cross-channel duplicate payment blocking between ISO 20022 ``pain.001`` batches
   and live PSD2 payments, explicit ``confirm_channel_switch`` override, and
   duplicate supplier invoice blocking across open batches.
2. Safe retry of PSD2 batches after a mid-batch ZTL timeout (persisting
   ``Unknown`` without duplicating VAT/manual or invoice lines and resuming
   remaining unsent lines cleanly).
3. Non-ASCII safe ``compare_digest`` in ZTL webhook and transport verification.
4. Recovery from ``PartiallyFailed`` salary payouts by retrying only failed
   recipients without double-paying succeeded employees or forskuddstrekk.
5. Defaulting non-fixed-asset ``AccountType.EIENDEL`` accounts (``13xx``-``19xx``,
   including ``1570``) to ``NO_VAT_CODE`` when ``tax_code`` is omitted.
6. Re-checking underlying supplier invoices before BankID SCA approval, and
   attempting to cancel the superseded FX payment at ZTL when refreshing a quote.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import get_settings
from myntos.domain.bank.account_booking import resolve_bank_booking_target
from myntos.domain.bank.payment_models import BankPaymentInstruction
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import NO_VAT_CODE
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import Employee, PayrollRun, PayrollRunLine, PayrollRunStatus
from myntos.integrations import ztl, ztl_service
from tests._ztl_test_helpers import (
    BROWSER_UA,
    CREDITOR_DE_IBAN,
    CREDITOR_NO,
    CREDITOR_NO_2,
    ORGNR_A,
    OSLO,
    FakeZtlServer,
    _create_company,
    _setup_ready_account,
)
from tests._ztl_test_helpers import (
    fake_ztl as fake_ztl,
)
from tests.conftest import agent_header, register, write
from tests.test_bank_api import YEAR

CREDITOR_NO_3 = "86011117947"
SKATT_ACCOUNT = "76940524802"
FIXTURES = Path(__file__).parent / "fixtures" / "bank"
MARCH_CAMT = (FIXTURES / "camt053_v02_mars.xml").read_bytes()


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _next_weekday(offset_days: int = 1) -> date:
    day = date.today() + timedelta(days=offset_days)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def _create_supplier(client: TestClient, cid: int, *, name: str) -> int:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": name, "country": "NO"},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def _create_bill(
    client: TestClient,
    cid: int,
    *,
    party_id: int,
    invoice_number: str,
    gross_amount: str,
    due_date: date,
    supplier_bank_account: str = CREDITOR_NO,
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": party_id,
            "invoice_number": invoice_number,
            "invoice_date": f"{YEAR}-05-01",
            "due_date": due_date.isoformat(),
            "gross_amount": gross_amount,
            "type_code": "kontorrekvisita",
            "tax_code": "0",
            "description": f"Faktura {invoice_number}",
            "supplier_bank_account": supplier_bank_account,
        },
    )
    assert resp.status_code == 201, resp.text
    return cast(dict[str, Any], resp.json())


def _seed_posted_payroll_run(
    client: TestClient,
    *,
    company_id: int,
    month: int,
    payday: date,
    total_forskuddstrekk: Decimal,
    employees: list[dict[str, Any]],
) -> tuple[int, list[int]]:
    async def _run() -> tuple[int, list[int]]:
        async with _sessions(client)() as db:
            run = PayrollRun(
                company_id=company_id,
                year=YEAR,
                month=month,
                period=f"{YEAR}-{month:02d}",
                payday=payday,
                status=PayrollRunStatus.BOKFORT.value,
                total_gross=sum((e["net_pay"] for e in employees), Decimal("0.00"))
                + total_forskuddstrekk,
                total_forskuddstrekk=total_forskuddstrekk,
                total_net=sum((e["net_pay"] for e in employees), Decimal("0.00")),
            )
            db.add(run)
            await db.flush()
            emp_ids: list[int] = []
            for idx, spec in enumerate(employees, start=1):
                emp = Employee(
                    company_id=company_id,
                    full_name=spec["name"],
                    bank_account=spec["bank_account"],
                    fnr_encrypted=b"encrypted-fnr-test",
                    fnr_hmac=f"safety-{company_id}-{run.id}-{idx}",
                    fnr_masked="010190 *****",
                    country_code=spec.get("country_code", "NO"),
                )
                db.add(emp)
                await db.flush()
                emp_ids.append(emp.id)
                db.add(
                    PayrollRunLine(
                        company_id=company_id,
                        payroll_run_id=run.id,
                        employee_id=emp.id,
                        employee_name=emp.full_name,
                        skattekort_type="tabellkort",
                        gross_salary=spec["net_pay"],
                        forskuddstrekk=Decimal("0.00"),
                        net_pay=spec["net_pay"],
                    )
                )
            await db.commit()
            return run.id, emp_ids

    return asyncio.run(_run())


# --- 1. Cross-channel pain.001 <-> PSD2 blocking & duplicate open batches ----


def test_cross_channel_pain001_and_psd2_blocking_and_confirm_channel_switch(
    client: TestClient,
    fake_ztl: FakeZtlServer,
) -> None:
    """Exported pain.001 batches block PSD2 and PSD2-sent batches block pain.001."""
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="Kanalbytte AS",
        session=register(client, "channel-switch@example.no"),
    )
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    hdr = {"User-Agent": BROWSER_UA}
    due = _next_weekday(3)

    sup_id = _create_supplier(client, cid, name="Leverandør Kanal AS")
    bill_a = _create_bill(
        client, cid, party_id=sup_id, invoice_number="KANAL-1", gross_amount="2500.00", due_date=due
    )
    bill_b = _create_bill(
        client, cid, party_id=sup_id, invoice_number="KANAL-2", gross_amount="3500.00", due_date=due
    )

    # Batch A: create -> approve -> export pain.001.xml.
    batch_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": due.isoformat(),
            "require_two_person_approval": False,
            "supplier_invoice_ids": [bill_a["id"]],
        },
    )
    assert batch_a.status_code == 201, batch_a.text
    batch_a_id = batch_a.json()["id"]

    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/remittering/{batch_a_id}/godkjenn",
        ).status_code
        == 200
    )
    exp_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_a_id}/eksporter-pain001",
    )
    assert exp_a.status_code == 200, exp_a.text

    # Re-downloading the same pain.001 file for audit still works without channel switch.
    re_exp_a = client.get(
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_a_id}/pain001.xml"
    )
    assert re_exp_a.status_code == 200

    # Trying to send exported Batch A via PSD2 without confirm_channel_switch is blocked (409).
    ztl_before = fake_ztl.payment_counter
    psd2_blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={"connected_account_id": acct_id, "payment_batch_id": batch_a_id},
        headers=hdr,
    )
    assert psd2_blocked.status_code == 409, psd2_blocked.text
    assert "confirm_channel_switch" in psd2_blocked.json()["detail"]
    assert fake_ztl.payment_counter == ztl_before

    # Direct PSD2 payment for bill_a is also blocked because bill_a is in exported Batch A.
    direct_blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"connected_account_id": acct_id, "supplier_invoice_ids": [bill_a["id"]]},
        headers=hdr,
    )
    assert direct_blocked.status_code == 409, direct_blocked.text
    assert batch_a.json()["batch_reference"] in direct_blocked.json()["detail"]
    assert fake_ztl.payment_counter == ztl_before

    # Explicit confirm_channel_switch=True overrides the block on Batch A.
    psd2_confirmed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "payment_batch_id": batch_a_id,
            "confirm_channel_switch": True,
        },
        headers=hdr,
    )
    assert psd2_confirmed.status_code == 201, psd2_confirmed.text
    assert psd2_confirmed.json()["succeeded_count"] == 1
    assert fake_ztl.payment_counter == ztl_before + 1

    # Batch B: create -> approve -> send via PSD2 first.
    batch_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": due.isoformat(),
            "require_two_person_approval": False,
            "supplier_invoice_ids": [bill_b["id"]],
        },
    )
    assert batch_b.status_code == 201, batch_b.text
    batch_b_id = batch_b.json()["id"]
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/remittering/{batch_b_id}/godkjenn",
        ).status_code
        == 200
    )
    sent_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={"connected_account_id": acct_id, "payment_batch_id": batch_b_id},
        headers=hdr,
    )
    assert sent_b.status_code == 201, sent_b.text

    # Downloading pain.001 for PSD2-sent Batch B is blocked without confirm_channel_switch (409).
    xml_blocked = client.get(
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_b_id}/pain001.xml"
    )
    assert xml_blocked.status_code == 409, xml_blocked.text
    assert xml_blocked.json()["code"] == "payment_batch_state"
    assert "confirm_channel_switch" in xml_blocked.json()["detail"]

    # An agent key cannot call human-only POST eksporter-pain001 (403 not_for_agent_keys).
    key_hdr = agent_header(client, cid, scopes=("read", "write"))
    anon = TestClient(client.app, base_url=str(client.base_url))
    key_switch = anon.post(
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_b_id}/eksporter-pain001"
        "?confirm_channel_switch=true",
        headers=key_hdr,
    )
    assert key_switch.status_code == 403, key_switch.text
    assert key_switch.json()["code"] == "not_for_agent_keys"

    # Human with explicit confirm_channel_switch=true can export pain.001 and audit is recorded.
    xml_confirmed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_b_id}/eksporter-pain001"
        "?confirm_channel_switch=true",
    )
    assert xml_confirmed.status_code == 200, xml_confirmed.text
    assert b"CstmrCdtTrfInitn" in xml_confirmed.content
    refreshed_b = client.get(f"/api/v1/companies/{cid}/betalinger/remittering/{batch_b_id}")
    assert refreshed_b.status_code == 200
    assert refreshed_b.json()["exported_at"] is not None
    assert refreshed_b.json()["pain001_sha256"] is not None


def test_duplicate_supplier_invoice_and_payroll_blocked_across_open_batches_and_psd2(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Same invoice cannot sit in two open batches, and PSD2 <-> pain.001 block each other."""
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="DobbelBunt AS",
        session=register(client, "dup-open-batch@example.no"),
    )
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    hdr = {"User-Agent": BROWSER_UA}
    due = _next_weekday(3)
    monkeypatch.setattr(
        ztl_service,
        "oslo_now",
        lambda _now=None: datetime(due.year, due.month, due.day, 9, 0, tzinfo=OSLO),
    )

    sup_id = _create_supplier(client, cid, name="Leverandør Duplikat AS")
    bill_x = _create_bill(
        client, cid, party_id=sup_id, invoice_number="DUP-1", gross_amount="1800.00", due_date=due
    )
    bill_y = _create_bill(
        client, cid, party_id=sup_id, invoice_number="DUP-2", gross_amount="2200.00", due_date=due
    )

    # Duplicate supplier_invoice_id inside the same supplier_items list is rejected (422).
    dup_same = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": due.isoformat(),
            "require_two_person_approval": False,
            "supplier_items": [
                {"supplier_invoice_id": bill_x["id"]},
                {"supplier_invoice_id": bill_x["id"]},
            ],
        },
    )
    assert dup_same.status_code == 422, dup_same.text

    # Draft batch 1 takes bill_x -> creating draft batch 2 with bill_x is blocked (409).
    b1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": due.isoformat(),
            "require_two_person_approval": False,
            "supplier_invoice_ids": [bill_x["id"]],
        },
    )
    assert b1.status_code == 201, b1.text
    b2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": due.isoformat(),
            "require_two_person_approval": False,
            "supplier_invoice_ids": [bill_x["id"]],
        },
    )
    assert b2.status_code == 409, b2.text
    assert b1.json()["batch_reference"] in b2.json()["detail"]

    # Direct PSD2 payment on bill_y blocks creating a pain.001 batch for bill_y (409).
    psd2_y = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"connected_account_id": acct_id, "supplier_invoice_ids": [bill_y["id"]]},
        headers=hdr,
    )
    assert psd2_y.status_code == 201, psd2_y.text
    instr_y_id = psd2_y.json()["instructions"][0]["id"]

    batch_y_blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": due.isoformat(),
            "require_two_person_approval": False,
            "supplier_invoice_ids": [bill_y["id"]],
        },
    )
    assert batch_y_blocked.status_code == 409, batch_y_blocked.text
    assert "psd2" in batch_y_blocked.json()["detail"].lower()

    # Cancelling the PSD2 payment reopens bill_y for a pain.001 batch.
    cancelled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr_y_id}/avbryt",
        json={"callback_url": "https://myntos.no/betalinger/"},
        headers=hdr,
    )
    assert cancelled.status_code == 200, cancelled.text
    batch_y_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": due.isoformat(),
            "require_two_person_approval": False,
            "supplier_invoice_ids": [bill_y["id"]],
        },
    )
    assert batch_y_ok.status_code == 201, batch_y_ok.text

    # Payroll run exported in pain.001 blocks PSD2 payroll initiation for that same run.
    run_id, _ = _seed_posted_payroll_run(
        client,
        company_id=cid,
        month=5,
        payday=due,
        total_forskuddstrekk=Decimal("8000.00"),
        employees=[
            {"name": "Per Ansatt", "bank_account": CREDITOR_NO, "net_pay": Decimal("25000")}
        ],
    )
    pr_batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": due.isoformat(),
            "require_two_person_approval": False,
            "payroll_run_id": run_id,
            "include_forskuddstrekk": True,
        },
    )
    assert pr_batch.status_code == 201, pr_batch.text
    pr_bid = pr_batch.json()["id"]
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/betalinger/remittering/{pr_bid}/godkjenn"
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/remittering/{pr_bid}/eksporter-pain001",
        ).status_code
        == 200
    )
    psd2_pr_blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/{run_id}",
        json={"due_date": due.isoformat(), "include_forskuddstrekk": True},
        headers=hdr,
    )
    assert psd2_pr_blocked.status_code == 409, psd2_pr_blocked.text
    assert pr_batch.json()["batch_reference"] in psd2_pr_blocked.json()["detail"]


# --- 2. Safe PSD2 batch retry after mid-batch timeout ------------------------


def test_psd2_batch_timeout_mid_batch_persists_unknown_and_retry_resumes_safely(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mid-batch timeout persists Unknown, never duplicates VAT/manual lines, and resumes safely."""
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="TryggRetry AS",
        session=register(client, "batch-retry@example.no"),
    )
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]
    fake_ztl.supported_banks_no[0]["constraints"]["maxBasketSize"] = 10
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    hdr = {"User-Agent": BROWSER_UA}
    due = _next_weekday(3)

    sup_id = _create_supplier(client, cid, name="Leverandør Retry AS")
    inv_1 = _create_bill(
        client, cid, party_id=sup_id, invoice_number="RET-1", gross_amount="1500.00", due_date=due
    )
    inv_2 = _create_bill(
        client,
        cid,
        party_id=sup_id,
        invoice_number="RET-2",
        gross_amount="2600.00",
        due_date=due,
        supplier_bank_account=CREDITOR_NO_2,
    )

    batch_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": due.isoformat(),
            "require_two_person_approval": False,
            "supplier_invoice_ids": [inv_1["id"], inv_2["id"]],
            "manual_items": [
                {
                    "item_kind": "mva",
                    "creditor_name": "Skatteetaten MVA",
                    "creditor_account": SKATT_ACCOUNT,
                    "amount": "4200.00",
                    "remittance_info": "MVA 2. termin",
                },
                {
                    "item_kind": "manuell",
                    "creditor_name": "Kantine Drift AS",
                    "creditor_account": CREDITOR_NO_3,
                    "amount": "900.00",
                    "remittance_info": "Kantine juni",
                },
            ],
        },
    )
    assert batch_resp.status_code == 201, batch_resp.text
    batch_id = batch_resp.json()["id"]
    assert batch_resp.json()["item_count"] == 4
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/godkjenn"
        ).status_code
        == 200
    )

    # Simulate a network ReadTimeout on the 3rd payment creation (the VAT line).
    orig_create = ztl.ZTL_CLIENT.create_domestic_payment
    calls = 0

    async def _timeout_on_third(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise httpx.ReadTimeout("Simulated ZTL network timeout")
        return await orig_create(*args, **kwargs)

    monkeypatch.setattr(ztl.ZTL_CLIENT, "create_domestic_payment", _timeout_on_third)

    attempt1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={"connected_account_id": acct_id, "payment_batch_id": batch_id},
        headers=hdr,
    )
    assert attempt1.status_code == 502, attempt1.text
    assert calls == 3

    # Verify DB persisted items 1 & 2 as Unsigned and item 3 (VAT) as Unknown; item 4 unsent.
    async def _load_batch_instrs() -> list[BankPaymentInstruction]:
        async with _sessions(client)() as db:
            return list(
                await db.scalars(
                    select(BankPaymentInstruction)
                    .where(
                        BankPaymentInstruction.company_id == cid,
                        BankPaymentInstruction.payment_batch_id == batch_id,
                    )
                    .order_by(BankPaymentInstruction.id.asc())
                )
            )

    after_1 = asyncio.run(_load_batch_instrs())
    assert len(after_1) == 3
    assert [r.status for r in after_1] == ["Unsigned", "Unsigned", "Unknown"]
    assert after_1[2].external_payment_id is None
    assert after_1[2].status_reason == "NetworkTimeout"
    assert after_1[2].payment_batch_item_id is not None

    # Even while partially sent (batch still godkjent), pain.001 download is blocked!
    xml_mid = client.get(f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain001.xml")
    assert xml_mid.status_code == 409, xml_mid.text

    # Restore network and retry sending the batch: only line 4 should be sent!
    monkeypatch.setattr(ztl.ZTL_CLIENT, "create_domestic_payment", orig_create)
    ztl_before_retry = fake_ztl.payment_counter

    attempt2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={"connected_account_id": acct_id, "payment_batch_id": batch_id},
        headers=hdr,
    )
    assert attempt2.status_code == 201, attempt2.text
    body2 = attempt2.json()
    assert body2["succeeded_count"] == 1
    assert len(body2["instructions"]) == 1
    assert body2["instructions"][0]["creditor_name"] == "Kantine Drift AS"
    assert fake_ztl.payment_counter == ztl_before_retry + 1
    assert any("ukjent status" in w.lower() for w in body2["warnings"])
    assert any("allerede sendt" in w.lower() for w in body2["warnings"])

    after_2 = asyncio.run(_load_batch_instrs())
    assert len(after_2) == 4
    assert [r.status for r in after_2] == ["Unsigned", "Unsigned", "Unknown", "Unsigned"]

    # Batch is now marked sendt, and a 3rd retry is refused with 409 and 0 ZTL calls.
    batch_after = client.get(f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}")
    assert batch_after.json()["status"] == "sendt"
    attempt3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={"connected_account_id": acct_id, "payment_batch_id": batch_id},
        headers=hdr,
    )
    assert attempt3.status_code == 409, attempt3.text
    assert fake_ztl.payment_counter == ztl_before_retry + 1


# --- 3. Non-ASCII compare_digest safety in ZTL webhook & transport -----------


def test_ztl_webhook_and_transport_reject_non_ascii_without_500(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-ASCII signature/bearer headers return 401 / False instead of TypeError 500."""
    now_ts = int(time.time())

    # Direct transport verification checks.
    ok_sig, reason_sig = ztl.verify_webhook_signature(
        raw_body=b'{"id":"evt-1"}',
        timestamp_header=str(now_ts),
        signature_header="v1=æøå-ikke-ascii",
        signing_secret="test-signing-secret",
        now_epoch=float(now_ts),
    )
    assert ok_sig is False
    assert reason_sig == "signature_mismatch"

    ok_bearer, reason_bearer = ztl.verify_webhook_signature(
        raw_body=b'{"id":"evt-1"}',
        timestamp_header=str(now_ts),
        signature_header="v1=deadbeef",
        signing_secret="test-signing-secret",
        authorization_header="Bearer hemmelig-æøå",
        expected_bearer_token="ascii-bearer-secret",
        now_epoch=float(now_ts),
    )
    assert ok_bearer is False
    assert reason_bearer == "invalid_bearer_token"

    ok_ts, reason_ts = ztl.verify_webhook_signature(
        raw_body=b'{"id":"evt-1"}',
        timestamp_header="٢٠٢٦١٢٢٣",
        signature_header="v1=deadbeef",
        signing_secret="test-signing-secret",
        now_epoch=float(now_ts),
    )
    assert ok_ts is False
    assert reason_ts == "invalid_timestamp"

    ok_surrogate, reason_surrogate = ztl.verify_webhook_signature(
        raw_body=b'{"id":"evt-1"}',
        timestamp_header=str(now_ts),
        signature_header="v1=\ud800",
        signing_secret="test-signing-secret",
        now_epoch=float(now_ts),
    )
    assert ok_surrogate is False
    assert reason_surrogate == "signature_mismatch"

    # Full HTTP webhook endpoint test with raw Latin-1 non-ASCII header bytes
    # matching what ASGI/uvicorn delivers from external HTTP clients.
    monkeypatch.setenv("ZTL_WEBHOOK_SIGNING_SECRET", "webhook-secret-123")
    monkeypatch.setenv("ZTL_WEBHOOK_BEARER_TOKEN", "bearer-secret-456")
    get_settings.cache_clear()
    try:

        async def _send_raw_headers() -> tuple[int, int]:
            assert isinstance(client.app, FastAPI)
            transport = httpx.ASGITransport(app=client.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as async_client:
                bad_bearer_resp = await async_client.post(
                    "/api/v1/webhooks/ztl",
                    content=b'{"id":"evt-nonascii-1","type":"webhook.test"}',
                    headers=[
                        (b"authorization", "Bearer æøå-feil".encode("latin-1")),
                        (b"x-ztl-webhook-timestamp", str(now_ts).encode("ascii")),
                        (b"x-ztl-webhook-signature", b"v1=deadbeef"),
                    ],
                )
                bad_sig_resp = await async_client.post(
                    "/api/v1/webhooks/ztl",
                    content=b'{"id":"evt-nonascii-2","type":"webhook.test"}',
                    headers=[
                        (b"authorization", b"Bearer bearer-secret-456"),
                        (b"x-ztl-webhook-timestamp", str(now_ts).encode("ascii")),
                        (b"x-ztl-webhook-signature", "v1=æøå-ugyldig".encode("latin-1")),
                    ],
                )
                return bad_bearer_resp.status_code, bad_sig_resp.status_code

        bearer_status, sig_status = asyncio.run(_send_raw_headers())
        assert bearer_status == 401
        assert sig_status == 401
    finally:
        get_settings.cache_clear()


# --- 4. Partly failed salary payout recovery ---------------------------------


def test_partly_failed_salary_payout_retries_only_failed_recipients(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When one employee fails in a payroll run, retrying pays ONLY the failed employee."""
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="DelvisLonn AS",
        session=register(client, "partial-salary-retry@example.no"),
    )
    cid = company["id"]
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    hdr = {"User-Agent": BROWSER_UA}

    payday = _next_weekday(2)
    monkeypatch.setattr(
        ztl_service,
        "oslo_now",
        lambda _now=None: datetime(payday.year, payday.month, payday.day, 9, 0, tzinfo=OSLO),
    )

    run_id, emp_ids = _seed_posted_payroll_run(
        client,
        company_id=cid,
        month=6,
        payday=payday,
        total_forskuddstrekk=Decimal("12000.00"),
        employees=[
            {"name": "Ola Nordmann", "bank_account": CREDITOR_NO, "net_pay": Decimal("30000.00")},
            {
                "name": "Kari Nordmann",
                "bank_account": CREDITOR_NO_2,
                "net_pay": Decimal("28000.00"),
            },
        ],
    )
    kari_emp_id = emp_ids[1]

    # Attempt 1: pays both Ola and Kari + forskuddstrekk.
    first = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/{run_id}",
        json={"due_date": payday.isoformat(), "include_forskuddstrekk": True},
        headers=hdr,
    )
    assert first.status_code == 201, first.text
    first_body = first.json()
    pr1 = first_body["payroll_instruction"]
    assert pr1 is not None
    assert first_body["forskuddstrekk_instruction"] is not None
    ext_pr1 = pr1["external_payment_id"]

    # Bank completes Ola and rejects Kari's bank account -> PartiallyFailed.
    pr1_txs = fake_ztl.payroll_statuses[ext_pr1]
    assert len(pr1_txs) == 2
    pr1_txs[0]["payrollStatus"] = "Completed"
    pr1_txs[1]["payrollStatus"] = "Rejected"
    pr1_txs[1]["payrollStatusReason"] = "InvalidAccount"

    polled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{pr1['id']}/oppdater",
        headers=hdr,
    )
    assert polled.status_code == 200
    assert polled.json()["status"] == "PartiallyFailed"

    # Trying to pay Ola again directly via /lonn with payroll_run_id MUST still be blocked (409).
    ola_dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonn",
        json={
            "connected_account_id": acct_id,
            "payroll_run_id": run_id,
            "due_date": payday.isoformat(),
            "recipients": [{"name": "Ola Nordmann", "account": CREDITOR_NO, "amount": "30000.00"}],
        },
        headers=hdr,
    )
    assert ola_dup.status_code == 409, ola_dup.text

    # Employer updates Kari's bank account to a valid account and retries the payroll run.
    async def _fix_kari_account() -> None:
        async with _sessions(client)() as db:
            emp = await db.scalar(
                select(Employee).where(Employee.id == kari_emp_id, Employee.company_id == cid)
            )
            assert emp is not None
            emp.bank_account = CREDITOR_NO_3
            await db.commit()

    asyncio.run(_fix_kari_account())

    retry = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/{run_id}",
        json={"due_date": payday.isoformat(), "include_forskuddstrekk": True},
        headers=hdr,
    )
    assert retry.status_code == 201, retry.text
    retry_body = retry.json()
    pr2 = retry_body["payroll_instruction"]
    assert pr2 is not None
    assert pr2["id"] != pr1["id"]
    # Only Kari (28 000 kr) was sent; Ola was skipped and forskuddstrekk was not duplicated.
    assert pr2["amount"] == "28000.00"
    assert len(pr2["payroll_transactions"]) == 1
    assert pr2["payroll_transactions"][0]["name"] == "Kari Nordmann"
    assert pr2["payroll_transactions"][0]["account"] == CREDITOR_NO_3
    assert retry_body["forskuddstrekk_instruction"] is None
    assert any("hoppet over 1 ansatt" in w.lower() for w in retry_body["warnings"])
    assert any("forskuddstrekk" in w.lower() for w in retry_body["warnings"])

    # Once Kari's retry is also active/completed, a 3rd retry is blocked (409) with 0 ZTL calls.
    pr_count_before = fake_ztl.payroll_counter
    third = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/{run_id}",
        json={"due_date": payday.isoformat(), "include_forskuddstrekk": True},
        headers=hdr,
    )
    assert third.status_code == 409, third.text
    assert fake_ztl.payroll_counter == pr_count_before


# --- 5. Non-fixed asset accounts (13xx-19xx) default to NO_VAT_CODE ----------


def test_bank_account_booking_defaults_non_fixed_assets_to_no_vat(
    client: TestClient,
) -> None:
    """13xx-19xx balance-sheet assets (e.g. 1570) default to VAT code 0 when tax_code is omitted."""
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="EiendelMva AS",
        session=register(client, "asset-vat-default@example.no"),
    )
    cid = company["id"]

    # Create a custom 1390 deposit account and 1921 savings account too.
    for num, desc in (("1390", "Depositum kontor"), ("1921", "Sparekonto")):
        acct_resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/kontoplan",
            json={"number": num, "description": desc, "account_type": "eiendel"},
        )
        assert acct_resp.status_code == 201, acct_resp.text

    async def _check_targets() -> None:
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            on_date = date(YEAR, 3, 15)

            # Non-fixed assets 13xx-19xx default to NO_VAT_CODE for both UT and INN.
            for acct_no in (
                "1350",
                "1390",
                "1480",
                "1570",
                "1579",
                "1580",
                "1700",
                "1810",
                "1921",
                "1960",
            ):
                for direction in (CashFlowDirection.UT, CashFlowDirection.INN):
                    res = await resolve_bank_booking_target(
                        db,
                        company=comp,
                        direction=direction,
                        type_code=None,
                        account_number=acct_no,
                        tax_code=None,
                        occurred_on=on_date,
                    )
                    assert res.tax_code == NO_VAT_CODE, (
                        f"Expected NO_VAT_CODE for {acct_no} ({direction.value}), got {res}"
                    )

            # Fixed assets 10xx-12xx still inherit driftsmiddel's default when tax_code omitted.
            fixed = await resolve_bank_booking_target(
                db,
                company=comp,
                direction=CashFlowDirection.UT,
                type_code=None,
                account_number="1280",
                tax_code=None,
                occurred_on=on_date,
            )
            assert fixed.type_code == "driftsmiddel"
            assert fixed.tax_code is None

            # Explicit tax_code on a 13xx-19xx account is still honored when caller asks for it.
            explicit = await resolve_bank_booking_target(
                db,
                company=comp,
                direction=CashFlowDirection.UT,
                type_code=None,
                account_number="1480",
                tax_code="1",
                occurred_on=on_date,
            )
            assert explicit.tax_code == "1"

    asyncio.run(_check_targets())

    # End-to-end API test: book an outgoing bank line to 1570 without tax_code -> 0.00 VAT!
    imported = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": ("mars.xml", MARCH_CAMT, "application/xml")},
    )
    assert imported.status_code == 201, imported.text
    lines = client.get(f"/api/v1/companies/{cid}/bank/linjer", params={"status": "alle"}).json()
    outgoing = next(ln for ln in lines if ln["direction"] == "ut")

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{outgoing['id']}/bilag",
        json={"account_number": "1570", "description": "Forskudd til leverandør"},
    )
    assert booked.status_code == 201, booked.text
    voucher_id = booked.json()["voucher_id"]
    entries = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    entry = next(e for e in entries if e["id"] == voucher_id)
    assert entry["account_number"] == "1570"
    assert entry["tax_code"] == "0"
    assert entry["vat_amount"] == "0.00"
    assert entry["net_amount"] == outgoing["amount"]


# --- 6. BankID re-check on paid bill & ZTL cancel on FX quote refresh --------


def test_bankid_approval_rechecks_if_supplier_invoice_was_since_paid_or_reversed(
    client: TestClient,
    fake_ztl: FakeZtlServer,
) -> None:
    """BankID approval refuses if the linked supplier invoice has since been paid or reversed."""
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="BankIdSjekk AS",
        session=register(client, "bankid-recheck@example.no"),
    )
    cid = company["id"]
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    hdr = {"User-Agent": BROWSER_UA}
    due = _next_weekday(3)

    sup_id = _create_supplier(client, cid, name="Leverandør Sjekk AS")
    bill_paid = _create_bill(
        client, cid, party_id=sup_id, invoice_number="CHK-1", gross_amount="1500.00", due_date=due
    )
    bill_rev = _create_bill(
        client, cid, party_id=sup_id, invoice_number="CHK-2", gross_amount="1900.00", due_date=due
    )

    init_paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"connected_account_id": acct_id, "supplier_invoice_ids": [bill_paid["id"]]},
        headers=hdr,
    )
    assert init_paid.status_code == 201, init_paid.text
    instr_paid_id = init_paid.json()["instructions"][0]["id"]

    # Meanwhile, someone pays the bill manually in the ledger!
    settled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{bill_paid['id']}/betalinger",
        json={"paid_on": f"{YEAR}-05-10", "amount": "1500.00", "payment_method": "bank"},
    )
    assert settled.status_code == 201, settled.text

    approvals_before = fake_ztl.approval_counter
    blocked_paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [instr_paid_id],
            "callback_url": "https://myntos.no/betalinger/",
        },
        headers=hdr,
    )
    assert blocked_paid.status_code == 409, blocked_paid.text
    assert "allerede betalt" in blocked_paid.json()["detail"].lower()
    assert fake_ztl.approval_counter == approvals_before

    # Second bill: initiate PSD2, then reverse the bill's voucher -> BankID approval blocked!
    init_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"connected_account_id": acct_id, "supplier_invoice_ids": [bill_rev["id"]]},
        headers=hdr,
    )
    assert init_rev.status_code == 201, init_rev.text
    instr_rev_id = init_rev.json()["instructions"][0]["id"]

    reversed_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{bill_rev['id']}/reversering",
        json={"reason": "Feilført leverandørfaktura"},
    )
    assert reversed_resp.status_code == 201, reversed_resp.text

    blocked_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [instr_rev_id],
            "callback_url": "https://myntos.no/betalinger/",
        },
        headers=hdr,
    )
    assert blocked_rev.status_code == 409, blocked_rev.text
    assert "reversert" in blocked_rev.json()["detail"].lower()
    assert fake_ztl.approval_counter == approvals_before


def test_refresh_fx_quote_cancels_old_payment_at_ztl_and_handles_cancel_refusal(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refreshing an FX quote cancels the old payment at ZTL first, or records LOCAL_ONLY."""
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="ValutaKanseller AS",
        session=register(client, "fx-cancel-refresh@example.no"),
    )
    cid = company["id"]
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    hdr = {"User-Agent": BROWSER_UA}

    wed = datetime(YEAR, 6, 10, 10, 0, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: wed)

    # 1) Create an FX payment with an already-expired quote.
    fake_ztl.quote_ttl_seconds = -10
    created_1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "Berlin GmbH",
                    "creditor_account": CREDITOR_DE_IBAN,
                    "creditor_bic": "COBADEFFXXX",
                    "creditor_country": "DE",
                    "creditor_street": "Friedrichstrasse 12",
                    "creditor_post_code": "10117",
                    "creditor_city": "Berlin",
                    "currency": "EUR",
                    "amount": "250.00",
                    "due_date": f"{YEAR}-06-11",
                    "message": "FX-1",
                }
            ],
        },
        headers=hdr,
    )
    assert created_1.status_code == 201, created_1.text
    old_1 = created_1.json()["instructions"][0]

    # Refresh quote -> ZTL must receive POST /api/v2/payments/cancel BEFORE creating the new FX!
    fake_ztl.quote_ttl_seconds = 180
    req_start = len(fake_ztl.recorded_requests)
    refreshed_1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{old_1['id']}/oppdater-kurs",
        json={
            "creditor_street": "Friedrichstrasse 12",
            "creditor_post_code": "10117",
            "creditor_city": "Berlin",
        },
        headers=hdr,
    )
    assert refreshed_1.status_code == 201, refreshed_1.text
    new_reqs = fake_ztl.recorded_requests[req_start:]
    cancel_idx = next(
        i
        for i, (m, p, b) in enumerate(new_reqs)
        if m == "POST"
        and p == "/api/v2/payments/cancel"
        and (b or {}).get("paymentId") == old_1["external_payment_id"]
    )
    create_idx = next(
        i
        for i, (m, p, _) in enumerate(new_reqs)
        if m == "POST" and p == "/api/v2/payments/cross-border"
    )
    assert cancel_idx < create_idx

    old_1_after = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{old_1['id']}?oppdater=false",
        headers=hdr,
    ).json()
    assert old_1_after["status"] == "Cancelled"
    assert old_1_after["cancellation_status"] == "ACCEPTED"
    assert "kansellert hos ztl" in (old_1_after["error_detail"] or "").lower()

    # 2) When ZTL refuses to cancel a STILL-ACTIVE (non-expired) Unsigned FX quote,
    #    refresh MUST fail closed (409) so we never create a duplicate live FX payment.
    #    Once the quote is expired (and no BankID approval was started), LOCAL_ONLY succeeds.
    old_2_id = refreshed_1.json()["id"]
    orig_cancel = ztl.ZTL_CLIENT.cancel_payment

    async def _refuse_cancel(*args: Any, **kwargs: Any) -> Any:
        from myntos.domain.bank.errors import OpenBankingConflictError

        raise OpenBankingConflictError("ZTL cannot cancel unsigned quote")

    monkeypatch.setattr(ztl.ZTL_CLIENT, "cancel_payment", _refuse_cancel)
    try:
        refused_active = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{old_2_id}/oppdater-kurs",
            json={
                "creditor_street": "Friedrichstrasse 12",
                "creditor_post_code": "10117",
                "creditor_city": "Berlin",
            },
            headers=hdr,
        )
        assert refused_active.status_code == 409, refused_active.text

        # Expire old_2's FX quote (confirmed Unsigned at ZTL, no external_approval_id).
        assert client.portal is not None

        async def _expire_quote() -> None:
            async with _sessions(client)() as db:
                row = await db.get(BankPaymentInstruction, old_2_id)
                assert row is not None
                row.quote_expires_at = datetime.now(UTC) - timedelta(seconds=30)
                await db.commit()

        client.portal.call(_expire_quote)

        refreshed_2 = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{old_2_id}/oppdater-kurs",
            json={
                "creditor_street": "Friedrichstrasse 12",
                "creditor_post_code": "10117",
                "creditor_city": "Berlin",
            },
            headers=hdr,
        )
        assert refreshed_2.status_code == 201, refreshed_2.text
    finally:
        monkeypatch.setattr(ztl.ZTL_CLIENT, "cancel_payment", orig_cancel)

    old_2_after = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{old_2_id}?oppdater=false",
        headers=hdr,
    ).json()
    assert old_2_after["status"] == "Cancelled"
    assert old_2_after["cancellation_status"] == "LOCAL_ONLY"
    assert "kun kansellert lokalt" in (old_2_after["error_detail"] or "").lower()
