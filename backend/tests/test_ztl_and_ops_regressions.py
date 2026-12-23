"""Regression tests for ZTL payments/payroll booking and operational resilience.

Covers:
- Consecutive monthly fixed salary (35,000 kr on 13 May and 12 June, 30 days apart),
  withholding tax, and VAT payments are never falsely refused as already booked,
  while double-booking the same payroll run or VAT term is still blocked.
- Employees living abroad (e.g. country_code="SE") with a Norwegian bank account
  or NO IBAN route cleanly through domestic Norwegian payroll; invalid lines fail
  before any payment is created at ZTL.
- Partial mid-batch payment error commits earlier ZTL payments so no bank payment
  is lost on rollback.
- Cross-border debtor/creditor address parses real street + building number and
  refuses missing company addresses instead of fabricating "Storgata 1, 0150 Oslo".
- Queued webhooks stranded across restart are recovered by `sweep_queued_deliveries`.
- Push notification transient failures release the dedupe claim for retry while
  permanent invalid-token failures do not.
- Multi-attachment mottak email ingest cleans up uploaded storage blobs on error.
- Server error recorder survives > 3 transient DB outages without dropping entries
  while still dropping deterministic poison-pill errors after 3 attempts.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from email.message import EmailMessage
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankPaymentInstruction,
    BankPaymentKind,
    OpenBankingProviderCode,
)
from myntos.domain.mottak import ingest as mottak_ingest
from myntos.domain.mottak.models import CompanyInboxAddress
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType
from myntos.domain.notifications import transport as notifications_transport
from myntos.domain.notifications.models import (
    DeliveryStatus,
    NotificationCategory,
    NotificationDeliveryLog,
    PushDevice,
    PushPlatform,
)
from myntos.domain.notifications.service import dispatch as notifications_dispatch
from myntos.domain.notifications.transport import DeliveryOutcome, PushPayload
from myntos.domain.server_errors import recorder as err_recorder
from myntos.domain.server_errors import service as err_service
from myntos.domain.webhooks import service as webhook_service
from myntos.domain.webhooks.models import WebhookDelivery, WebhookEndpoint
from myntos.integrations import ztl, ztl_service
from myntos.integrations.ztl_service._payloads import _split_street_and_building
from myntos.storage.local import LocalDocumentStorage
from tests._ztl_test_helpers import (
    BROWSER_UA,
    CREDITOR_DE_IBAN,
    CREDITOR_NO,
    CREDITOR_NO_2,
    FakeZtlServer,
    _create_company,
    _setup_ready_account,
)
from tests._ztl_test_helpers import (
    fake_ztl as fake_ztl,
)
from tests.conftest import write
from tests.test_bank_api import ACCOUNT
from tests.test_lonn import (
    TENOR_FNR_1,
    TENOR_FNR_2,
)
from tests.test_lonn import (
    payroll_pii_key as payroll_pii_key,
)

OSLO = ZoneInfo("Europe/Oslo")
YEAR = utc_now().year
PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _run_db(client: TestClient, coro_fn: Any) -> Any:
    factory = _sessions(client)

    async def _go() -> Any:
        async with factory() as db:
            res = await coro_fn(db)
            await db.commit()
            return res

    return asyncio.run(_go())


def _add_employee_with_salary(
    client: TestClient,
    cid: int,
    *,
    full_name: str,
    fnr: str,
    bank_account: str,
    monthly_salary: str = "50000.00",
    country_code: str = "NO",
    tax_percent: str = "30.00",
) -> int:
    emp_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={
            "full_name": full_name,
            "fnr": fnr,
            "bank_account": bank_account,
            "country_code": country_code,
        },
    )
    assert emp_res.status_code == 201, emp_res.text
    emp_id = int(emp_res.json()["id"])
    tc_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
        json={"skattekort_type": "prosentkort", "year": YEAR, "prosent": tax_percent},
    )
    assert tc_res.status_code == 200, tc_res.text
    af_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={
            "start_date": f"{YEAR}-01-01",
            "monthly_salary": monthly_salary,
            "occupation_code": "2512101",
            "fte_percent": "100.00",
            "hours_per_week": "37.50",
        },
    )
    assert af_res.status_code == 201, af_res.text
    return emp_id


def _create_finalized_payroll_run(
    client: TestClient,
    cid: int,
    *,
    year: int,
    month: int,
    payday: date,
) -> int:
    run_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": year,
            "month": month,
            "payday": payday.isoformat(),
        },
    )
    assert run_res.status_code == 201, run_res.text
    run_id = int(run_res.json()["id"])
    post_res = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert post_res.status_code == 200, post_res.text
    return run_id


# --- 1. #2 Consecutive monthly salary, withholding tax & VAT payments ----------


def test_consecutive_monthly_salary_tax_and_vat_payments_not_blocked_as_duplicates(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    payroll_pii_key: str,
) -> None:
    """Identical salary (35,000 kr on 13 May and 12 June), tax (15,000 kr), and
    consecutive VAT terms (15,000 kr) must book cleanly while same-run replays 409.
    """
    del payroll_pii_key
    company, _ = _create_company(client)
    cid = int(company["id"])
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)

    # Create employee with 50,000 gross - 30% (15,000) tax = 35,000 net salary.
    _add_employee_with_salary(
        client,
        cid,
        full_name="Ola Fastlonn",
        fnr=TENOR_FNR_1,
        bank_account=CREDITOR_NO,
        monthly_salary="50000.00",
        tax_percent="30.00",
    )

    may_run = _create_finalized_payroll_run(
        client, cid, year=YEAR, month=5, payday=date(YEAR, 5, 13)
    )
    june_run = _create_finalized_payroll_run(
        client, cid, year=YEAR, month=6, payday=date(YEAR, 6, 12)
    )

    async def _seed_instructions(db: AsyncSession) -> tuple[int, int, int, int, int, int, int]:
        acct = await db.get(BankConnectedAccount, acct_id)
        assert acct is not None

        sal_may = BankPaymentInstruction(
            company_id=cid,
            connected_account_id=acct.id,
            provider=OpenBankingProviderCode.ZTL,
            kind=BankPaymentKind.PAYROLL,
            external_payment_id="ztl-sal-may",
            end_to_end_id="E2E-SAL-MAY",
            status="Completed",
            source_account=ACCOUNT,
            creditor_name="Ola Fastlonn",
            creditor_account=CREDITOR_NO,
            amount=Decimal("35000.00"),
            currency="NOK",
            due_date=date(YEAR, 5, 13),
            purpose_code="SALA",
            payroll_run_id=may_run,
        )
        sal_june = BankPaymentInstruction(
            company_id=cid,
            connected_account_id=acct.id,
            provider=OpenBankingProviderCode.ZTL,
            kind=BankPaymentKind.PAYROLL,
            external_payment_id="ztl-sal-june",
            end_to_end_id="E2E-SAL-JUNE",
            status="Completed",
            source_account=ACCOUNT,
            creditor_name="Ola Fastlonn",
            creditor_account=CREDITOR_NO,
            amount=Decimal("35000.00"),
            currency="NOK",
            due_date=date(YEAR, 6, 12),
            purpose_code="SALA",
            payroll_run_id=june_run,
        )
        sal_june_dup = BankPaymentInstruction(
            company_id=cid,
            connected_account_id=acct.id,
            provider=OpenBankingProviderCode.ZTL,
            kind=BankPaymentKind.PAYROLL,
            external_payment_id="ztl-sal-june-dup",
            end_to_end_id="E2E-SAL-JUNE-DUP",
            status="Completed",
            source_account=ACCOUNT,
            creditor_name="Ola Fastlonn",
            creditor_account=CREDITOR_NO,
            amount=Decimal("35000.00"),
            currency="NOK",
            due_date=date(YEAR, 6, 12),
            purpose_code="SALA",
            payroll_run_id=june_run,
        )
        tax_may = BankPaymentInstruction(
            company_id=cid,
            connected_account_id=acct.id,
            provider=OpenBankingProviderCode.ZTL,
            kind=BankPaymentKind.DOMESTIC,
            external_payment_id="ztl-tax-may",
            end_to_end_id="E2E-TAX-MAY",
            status="Completed",
            source_account=ACCOUNT,
            creditor_name="Skatteetaten",
            creditor_account="76940512345",
            amount=Decimal("15000.00"),
            currency="NOK",
            due_date=date(YEAR, 5, 15),
            purpose_code="TAXS",
            payroll_run_id=may_run,
        )
        tax_june = BankPaymentInstruction(
            company_id=cid,
            connected_account_id=acct.id,
            provider=OpenBankingProviderCode.ZTL,
            kind=BankPaymentKind.DOMESTIC,
            external_payment_id="ztl-tax-june",
            end_to_end_id="E2E-TAX-JUNE",
            status="Completed",
            source_account=ACCOUNT,
            creditor_name="Skatteetaten",
            creditor_account="76940512345",
            amount=Decimal("15000.00"),
            currency="NOK",
            due_date=date(YEAR, 6, 12),
            purpose_code="TAXS",
            payroll_run_id=june_run,
        )

        # Two consecutive VAT filings with identical 15,000 kr payable VAT.
        f1 = MvaFiling(
            company_id=cid,
            year=YEAR,
            period_type=PeriodType.TO_MAANEDER.value,
            period_index=1,
            category="alminnelig",
            status=FilingStatus.MOTTATT.value,
            reference="11111111-1111-1111-1111-111111111111",
            melding_xml="<mva/>",
            content_hash="a" * 64,
            fastsatt_merverdiavgift=Decimal("15000.00"),
            lines=[],
            validation_status="GYLDIG",
            validation_xml="<ok/>",
            payment_amount=Decimal("15000.00"),
        )
        f2 = MvaFiling(
            company_id=cid,
            year=YEAR,
            period_type=PeriodType.TO_MAANEDER.value,
            period_index=2,
            category="alminnelig",
            status=FilingStatus.MOTTATT.value,
            reference="22222222-2222-2222-2222-222222222222",
            melding_xml="<mva/>",
            content_hash="b" * 64,
            fastsatt_merverdiavgift=Decimal("15000.00"),
            lines=[],
            validation_status="GYLDIG",
            validation_xml="<ok/>",
            payment_amount=Decimal("15000.00"),
        )
        db.add_all([f1, f2])
        await db.flush()

        mva_t1 = BankPaymentInstruction(
            company_id=cid,
            connected_account_id=acct.id,
            provider=OpenBankingProviderCode.ZTL,
            kind=BankPaymentKind.DOMESTIC,
            external_payment_id="ztl-mva-t1",
            end_to_end_id="E2E-MVA-T1",
            status="Completed",
            source_account=ACCOUNT,
            creditor_name="Skatteetaten MVA",
            creditor_account="76940519999",
            amount=Decimal("15000.00"),
            currency="NOK",
            due_date=date(YEAR, 5, 25),
            mva_filing_id=f1.id,
        )
        mva_t2 = BankPaymentInstruction(
            company_id=cid,
            connected_account_id=acct.id,
            provider=OpenBankingProviderCode.ZTL,
            kind=BankPaymentKind.DOMESTIC,
            external_payment_id="ztl-mva-t2",
            end_to_end_id="E2E-MVA-T2",
            status="Completed",
            source_account=ACCOUNT,
            creditor_name="Skatteetaten MVA",
            creditor_account="76940519999",
            amount=Decimal("15000.00"),
            currency="NOK",
            due_date=date(YEAR, 6, 10),
            mva_filing_id=f2.id,
        )
        db.add_all([sal_may, sal_june, sal_june_dup, tax_may, tax_june, mva_t1, mva_t2])
        await db.flush()
        return (
            sal_may.id,
            sal_june.id,
            sal_june_dup.id,
            tax_may.id,
            tax_june.id,
            mva_t1.id,
            mva_t2.id,
        )

    sal_may_id, sal_june_id, sal_june_dup_id, tax_may_id, tax_june_id, mva_t1_id, mva_t2_id = (
        _run_db(client, _seed_instructions)
    )

    # May salary books cleanly.
    r_may = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{sal_may_id}/bokfor",
        json={"payment_date": date(YEAR, 5, 13).isoformat()},
    )
    assert r_may.status_code == 201, r_may.text

    # June salary (exact 30 days later, identical 35,000 kr!) MUST ALSO book cleanly!
    r_june = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{sal_june_id}/bokfor",
        json={"payment_date": date(YEAR, 6, 12).isoformat()},
    )
    assert r_june.status_code == 201, r_june.text

    # Booking the SAME June payroll run a second time MUST still be blocked with 409!
    r_june_dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{sal_june_dup_id}/bokfor",
        json={"payment_date": date(YEAR, 6, 12).isoformat()},
    )
    assert r_june_dup.status_code == 409, r_june_dup.text

    # Consecutive withholding tax payments (15,000 kr on May 15 and June 12) both succeed!
    rt1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{tax_may_id}/bokfor",
        json={"payment_date": date(YEAR, 5, 15).isoformat()},
    )
    assert rt1.status_code == 201, rt1.text
    rt2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{tax_june_id}/bokfor",
        json={"payment_date": date(YEAR, 6, 12).isoformat()},
    )
    assert rt2.status_code == 201, rt2.text

    # Consecutive VAT terms (15,000 kr 16 days apart) both succeed!
    rm1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{mva_t1_id}/bokfor",
        json={"payment_date": date(YEAR, 5, 25).isoformat()},
    )
    assert rm1.status_code == 201, rm1.text
    rm2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{mva_t2_id}/bokfor",
        json={"payment_date": date(YEAR, 6, 10).isoformat()},
    )
    assert rm2.status_code == 201, rm2.text


# --- 2. #24 Employee living abroad with NO account & payroll pre-validation ----


def test_employee_living_abroad_with_norwegian_account_uses_domestic_payroll_and_prevalidates(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
    payroll_pii_key: str,
) -> None:
    """Bank country comes from account number (not home country_code), and bad lines
    abort before creating any partial payroll at ZTL.
    """
    del payroll_pii_key
    company, _ = _create_company(client)
    cid = int(company["id"])
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    wed_morning = datetime(YEAR, 6, 10, 10, 15, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: wed_morning)

    # Employee 1: lives in Sweden (SE), holds Norwegian 11-digit BBAN.
    _add_employee_with_salary(
        client,
        cid,
        full_name="Sven Pendler",
        fnr=TENOR_FNR_1,
        bank_account=CREDITOR_NO,
        monthly_salary="40000.00",
        country_code="SE",
    )

    # Employee 2: lives in Denmark (DK), holds Norwegian NO IBAN.
    _add_employee_with_salary(
        client,
        cid,
        full_name="Mette Grense",
        fnr=TENOR_FNR_2,
        bank_account=f"NO65{CREDITOR_NO_2}",
        monthly_salary="42000.00",
        country_code="DK",
    )

    run1_id = _create_finalized_payroll_run(
        client, cid, year=YEAR, month=6, payday=date(YEAR, 6, 15)
    )

    pay_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/{run1_id}",
        json={
            "connected_account_id": acct_id,
            "due_date": date(YEAR, 6, 15).isoformat(),
            "include_forskuddstrekk": False,
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert pay_ok.status_code == 201, pay_ok.text
    body_ok = pay_ok.json()
    assert body_ok["payroll_instruction"] is not None
    assert body_ok["international_instructions"] == []
    assert body_ok["requires_separate_sca"] is False

    # Now send a mixed payroll where recipient #1 is valid domestic NO and recipient #2
    # is a German IBAN missing BIC/address: pre-validation MUST reject BEFORE calling
    # POST /api/v2/payroll at ZTL so zero partial payroll is created at the bank!
    before_payroll_calls = fake_ztl.payroll_counter
    before_payment_calls = fake_ztl.payment_counter

    wed_july = datetime(YEAR, 7, 15, 10, 15, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: wed_july)
    pay_bad = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonn",
        json={
            "connected_account_id": acct_id,
            "due_date": date(YEAR, 7, 15).isoformat(),
            "recipients": [
                {"name": "Sven Pendler", "account": CREDITOR_NO, "amount": "28000.00"},
                {
                    "name": "Klaus UtenBic",
                    "account": CREDITOR_DE_IBAN,
                    "amount": "2500.00",
                    "currency": "EUR",
                    "country": "DE",
                },
            ],
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert pay_bad.status_code == 422, pay_bad.text
    assert fake_ztl.payroll_counter == before_payroll_calls
    assert fake_ztl.payment_counter == before_payment_calls


# --- 3. #25 ZTL mid-batch commit & cross-border address validation -------------


def test_ztl_mid_batch_unexpected_error_preserves_committed_earlier_payments(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When item #3 raises an unexpected error, items #1 and #2 remain committed in DB."""
    company, _ = _create_company(client)
    cid = int(company["id"])
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)

    real_create = ztl.ZTL_CLIENT.create_domestic_payment
    call_count = 0

    async def _explode_on_third(*args: Any, **kwargs: Any) -> Any:
        nonlocal call_count
        call_count += 1
        if call_count == 3:
            raise RuntimeError("Simulated mid-batch crash on item 3")
        return await real_create(*args, **kwargs)

    monkeypatch.setattr(ztl.ZTL_CLIENT, "create_domestic_payment", _explode_on_third)

    due = date.today() + timedelta(days=3)
    while due.weekday() >= 5:
        due += timedelta(days=1)

    crash_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "Leverandør 1",
                    "creditor_account": CREDITOR_NO,
                    "amount": "100.00",
                    "due_date": due.isoformat(),
                    "message": "Batch 1",
                },
                {
                    "creditor_name": "Leverandør 2",
                    "creditor_account": CREDITOR_NO_2,
                    "amount": "200.00",
                    "due_date": due.isoformat(),
                    "message": "Batch 2",
                },
                {
                    "creditor_name": "Leverandør 3",
                    "creditor_account": CREDITOR_NO,
                    "amount": "300.00",
                    "due_date": due.isoformat(),
                    "message": "Batch 3",
                },
            ],
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert crash_res.status_code == 500

    # Items #1 and #2 were already created at ZTL and MUST still be stored in DB!
    async def _saved_ids(db: AsyncSession) -> list[str | None]:
        rows = list(
            await db.scalars(
                select(BankPaymentInstruction)
                .where(BankPaymentInstruction.company_id == cid)
                .order_by(BankPaymentInstruction.id.asc())
            )
        )
        return [r.external_payment_id for r in rows]

    saved = _run_db(client, _saved_ids)
    assert saved == ["ztl-pay-1", "ztl-pay-2"]


def test_cross_border_address_parsing_and_missing_company_address_refusal(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real street + building number is parsed; missing company address refuses instead of
    fabricating "Storgata 1, 0150 Oslo".
    """
    assert _split_street_and_building("Karl Johans gate 22", None) == ("Karl Johans gate", "22")
    assert _split_street_and_building("Storgata 14B", None) == ("Storgata", "14B")
    assert _split_street_and_building("Bygdøy Allé", None) == ("Bygdøy Allé", None)

    wed = datetime(YEAR, 6, 10, 10, 15, tzinfo=OSLO)
    monkeypatch.setattr(ztl_service, "oslo_now", lambda _now=None: wed)

    # 1) Company WITH real address sends real streetName & buildingNumber (never "1").
    comp_ok, sess = _create_company(
        client,
        orgnr="910000004",
        address_line="Karl Johans gate 22",
        postal_code="0159",
        city="Oslo",
    )
    _, acct_ok = _setup_ready_account(client, fake_ztl, company_id=comp_ok["id"])
    fx_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_ok['id']}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_ok,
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
                    "amount": "200.00",
                    "due_date": date(YEAR, 6, 15).isoformat(),
                    "message": "INV-1",
                }
            ],
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert fx_ok.status_code == 201, fx_ok.text
    cb_calls = [b for m, p, b in fake_ztl.recorded_requests if p == "/api/v2/payments/cross-border"]
    assert len(cb_calls) == 1
    from_addr = cb_calls[0]["from"]["contactInformation"]["address"]
    to_addr = cb_calls[0]["to"]["contactInformation"]["address"]
    assert from_addr["streetName"] == "Karl Johans gate"
    assert from_addr["buildingNumber"] == "22"
    assert from_addr["postCode"] == "0159"
    assert from_addr["city"] == "Oslo"
    assert to_addr["streetName"] == "Friedrichstrasse"
    assert to_addr["buildingNumber"] == "12"

    # 2) Company WITHOUT address is refused with 422 (both payment initiation and preflight).
    comp_no_addr, _ = _create_company(
        client,
        orgnr="910000012",
        name="Uten Adresse AS",
        address_line=None,
        postal_code=None,
        city=None,
        session=sess,
    )
    _, acct_no_addr = _setup_ready_account(client, fake_ztl, company_id=comp_no_addr["id"])
    fx_item = {
        "creditor_name": "Berlin GmbH",
        "creditor_account": CREDITOR_DE_IBAN,
        "creditor_bic": "COBADEFFXXX",
        "creditor_country": "DE",
        "creditor_street": "Friedrichstrasse 12",
        "creditor_post_code": "10117",
        "creditor_city": "Berlin",
        "currency": "EUR",
        "amount": "200.00",
        "due_date": date(YEAR, 6, 15).isoformat(),
        "message": "INV-2",
    }
    fx_refused = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_no_addr['id']}/betalinger/bankkobling/betalinger",
        json={"connected_account_id": acct_no_addr, "items": [fx_item]},
        headers={"User-Agent": BROWSER_UA},
    )
    assert fx_refused.status_code == 422, fx_refused.text
    assert "Innstillinger" in fx_refused.json()["detail"]

    preflight = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_no_addr['id']}/betalinger/bankkobling/valuta/valider",
        json={"connected_account_id": acct_no_addr, "item": fx_item},
        headers={"User-Agent": BROWSER_UA},
    )
    assert preflight.status_code == 200, preflight.text
    assert preflight.json()["valid"] is False
    assert any("Innstillinger" in e for e in preflight.json()["errors"])


# --- 4. #25 Webhooks surviving restart ----------------------------------------


def test_webhook_sweep_queued_deliveries_recovers_stale_rows_and_skips_fresh(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Queued deliveries older than min_age_seconds are delivered after restart;
    fresh in-flight rows (< 30s) are left alone.
    """
    monkeypatch.setenv("WEBHOOK_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    company, _ = _create_company(client)
    cid = int(company["id"])

    # Create endpoint via API so secret is sealed with Fernet.
    async def _fake_resolve(host: str, resolver: Any = None) -> list[str]:
        del host, resolver
        return ["93.184.216.34"]

    monkeypatch.setattr("myntos.domain.webhooks.service.verify_host_addresses_async", _fake_resolve)
    ep_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "Restart recovery hook",
            "url": "https://hooks.example.com/myntos",
            "events": ["bilag.bokfort"],
        },
    )
    assert ep_res.status_code == 201, ep_res.text
    ep_id = int(ep_res.json()["endpoint"]["id"])

    now = utc_now()

    async def _seed_deliveries(db: AsyncSession) -> tuple[int, int]:
        stale = WebhookDelivery(
            company_id=cid,
            endpoint_id=ep_id,
            event_type="bilag.bokfort",
            event_id="evt-stale-1",
            payload_json='{"id": 1}',
            status="queued",
            created_at=now - timedelta(seconds=90),
        )
        fresh = WebhookDelivery(
            company_id=cid,
            endpoint_id=ep_id,
            event_type="bilag.bokfort",
            event_id="evt-fresh-2",
            payload_json='{"id": 2}',
            status="queued",
            created_at=now - timedelta(seconds=5),
        )
        db.add_all([stale, fresh])
        await db.flush()
        return stale.id, fresh.id

    stale_id, fresh_id = _run_db(client, _seed_deliveries)

    delivered_event_ids: list[str] = []

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        delivered_event_ids.append(request.headers.get("X-Myntos-Delivery", ""))
        return httpx.Response(200, text="ok")

    transport = httpx.MockTransport(_mock_handler)
    swept = asyncio.run(
        webhook_service.sweep_queued_deliveries(
            _sessions(client),
            min_age_seconds=30,
            transport=transport,
        )
    )
    assert swept == 1
    assert delivered_event_ids == ["evt-stale-1"]

    async def _statuses(db: AsyncSession) -> tuple[str, str]:
        s = await db.get(WebhookDelivery, stale_id)
        f = await db.get(WebhookDelivery, fresh_id)
        assert s is not None and f is not None
        return s.status, f.status

    stale_st, fresh_st = _run_db(client, _statuses)
    assert stale_st == "delivered"
    assert fresh_st == "queued"

    # Also verify inactive endpoint's queued row is marked failed/endpoint_inactive.
    async def _deactivate(db: AsyncSession) -> None:
        ep = await db.get(WebhookEndpoint, ep_id)
        f = await db.get(WebhookDelivery, fresh_id)
        assert ep is not None and f is not None
        ep.active = False
        f.created_at = now - timedelta(seconds=120)

    _run_db(client, _deactivate)
    asyncio.run(
        webhook_service.sweep_queued_deliveries(
            _sessions(client), min_age_seconds=30, transport=transport
        )
    )

    async def _fresh_after(db: AsyncSession) -> tuple[str, str | None]:
        f = await db.get(WebhookDelivery, fresh_id)
        assert f is not None
        return f.status, f.error_code

    assert _run_db(client, _fresh_after) == ("failed", "endpoint_inactive")


# --- 5. #25 Push notification transient retry ----------------------------------


def test_push_notification_transient_failure_retries_while_invalid_token_stops(
    client: TestClient,
) -> None:
    """Transient Expo errors must release the dedupe log row so the next sweep retries."""
    company, sess = _create_company(client)
    cid = int(company["id"])
    uid = int(sess["user"]["id"])

    async def _seed_device(db: AsyncSession) -> int:
        dev = PushDevice(
            user_id=uid,
            installation_id="install-retry-1",
            platform=PushPlatform.IOS.value,
            expo_push_token="ExponentPushToken[retry-test-token]",
            is_active=True,
        )
        db.add(dev)
        await db.flush()
        return dev.id

    dev_id = _run_db(client, _seed_device)

    call_no = 0

    async def _flaky_send(
        _device: PushDevice, _payload: PushPayload, _settings: Settings
    ) -> DeliveryOutcome:
        nonlocal call_no
        call_no += 1
        if call_no == 1:
            return DeliveryOutcome(sent=False, provider="expo", error="http_503")
        return DeliveryOutcome(sent=True, provider="expo")

    settings = Settings(push_notifications_enabled=True)
    payload = PushPayload(
        title="Frist",
        body="MVA-frist nærmer seg",
        category=NotificationCategory.DEADLINES.value,
        event_type="mva_deadline",
    )

    async def _dispatch_once(db: AsyncSession, key: str) -> DeliveryStatus | None:
        dev = await db.get(PushDevice, dev_id)
        assert dev is not None
        return await notifications_dispatch.dispatch_to_recipient(
            db,
            user_id=uid,
            company_id=cid,
            devices=[dev],
            payload=payload,
            category=NotificationCategory.DEADLINES,
            dedupe_key=key,
            settings=settings,
        )

    async def _log_count(db: AsyncSession, key: str) -> int:
        rows = list(
            await db.scalars(
                select(NotificationDeliveryLog).where(NotificationDeliveryLog.dedupe_key == key)
            )
        )
        return len(rows)

    try:
        notifications_transport.set_sender_override(_flaky_send)

        # First attempt fails transiently (503) -> FAILED AND dedupe row released!
        st1 = _run_db(client, lambda db: _dispatch_once(db, "deadline:mva:2026:1:transient"))
        assert st1 is DeliveryStatus.FAILED
        assert _run_db(client, lambda db: _log_count(db, "deadline:mva:2026:1:transient")) == 0

        # Second attempt retries with the exact same dedupe key and SUCCEEDS!
        st2 = _run_db(client, lambda db: _dispatch_once(db, "deadline:mva:2026:1:transient"))
        assert st2 is DeliveryStatus.SENT
        assert _run_db(client, lambda db: _log_count(db, "deadline:mva:2026:1:transient")) == 1

        # Permanent invalid_token disables the device and keeps the failed log row.
        async def _invalid_token_send(
            _device: PushDevice, _payload: PushPayload, _settings: Settings
        ) -> DeliveryOutcome:
            return DeliveryOutcome(
                sent=False,
                invalid_token=True,
                provider="expo",
                error="DeviceNotRegistered",
            )

        notifications_transport.set_sender_override(_invalid_token_send)
        st3 = _run_db(client, lambda db: _dispatch_once(db, "deadline:mva:2026:2:permanent"))
        assert st3 is DeliveryStatus.FAILED
        assert _run_db(client, lambda db: _log_count(db, "deadline:mva:2026:2:permanent")) == 1
    finally:
        notifications_transport.set_sender_override(None)


# --- 6. #25 Mottak multi-attachment orphan storage cleanup ---------------------


def test_mottak_ingest_cleans_up_uploaded_blobs_on_mid_email_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If attachment #2 fails during ingest_raw_email, attachment #1's blob is deleted."""
    company, _ = _create_company(client)
    cid = int(company["id"])

    async def _get_local_part(db: AsyncSession) -> str:
        inbox = await db.scalar(
            select(CompanyInboxAddress).where(CompanyInboxAddress.company_id == cid)
        )
        assert inbox is not None
        return inbox.local_part

    local_part = _run_db(client, _get_local_part)
    inbox_addr = f"{local_part}@myntos.no"

    app = client.app
    assert isinstance(app, FastAPI)
    storage: LocalDocumentStorage = app.dependency_overrides[get_document_storage]()

    msg = EmailMessage()
    msg["From"] = "faktura@leverandor.no"
    msg["To"] = inbox_addr
    msg["Subject"] = "To vedlegg"
    msg["Message-ID"] = "<orphan-test-1@leverandor.no>"
    msg.set_content("Se vedlagte fakturaer.")
    msg.add_attachment(PDF_BYTES, maintype="application", subtype="pdf", filename="faktura1.pdf")
    msg.add_attachment(
        PDF_BYTES + b"%2", maintype="application", subtype="pdf", filename="faktura2.pdf"
    )
    raw_bytes = msg.as_bytes()

    real_save = storage.save
    saved_keys: list[str] = []
    deleted_keys: list[str] = []

    async def _flaky_save(*, content: bytes, filename: str, content_type: str) -> str:
        if len(saved_keys) == 1:
            raise OSError("Simulated R2 failure on 2nd attachment")
        key = await real_save(content=content, filename=filename, content_type=content_type)
        saved_keys.append(key)
        return key

    real_delete = storage.delete

    async def _spy_delete(key: str) -> None:
        deleted_keys.append(key)
        await real_delete(key)

    monkeypatch.setattr(storage, "save", _flaky_save)
    monkeypatch.setattr(storage, "delete", _spy_delete)

    async def _ingest(db: AsyncSession) -> None:
        await mottak_ingest.ingest_inbound_email(
            db,
            storage,
            raw_mime=raw_bytes,
            envelope_to=inbox_addr,
            envelope_from="faktura@leverandor.no",
            domain="myntos.no",
            max_per_hour=60,
        )

    with pytest.raises(OSError, match="Simulated R2 failure"):
        _run_db(client, _ingest)

    assert len(saved_keys) == 1
    assert deleted_keys == saved_keys


# --- 7. #25 Server error recorder DB outage resilience -------------------------


def test_server_error_recorder_survives_transient_db_outages_and_drops_poison_pills(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transient DB OperationalErrors must NOT drop buffered occurrences after 3 attempts,
    while deterministic non-transient errors still drop after MAX_FLUSH_ATTEMPTS.
    """
    err_recorder.RECORDER.take()
    err_recorder.RECORDER._failed_attempts.clear()
    err_recorder.RECORDER._transient_attempts.clear()

    def _make_occ(name: str, template: str, err: BaseException) -> err_recorder.Occurrence:
        rec = logging.getLogger(name).makeRecord(
            name, logging.ERROR, __file__, 1, template, (), (type(err), err, err.__traceback__)
        )
        return err_recorder.boil_down(rec)

    async def _run() -> None:
        engine = create_async_engine(database_url)
        real_sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            # 1) Simulate 5 consecutive transient DB OperationalErrors, then recover.
            outage_calls = 0
            real_store = err_service.store

            async def _flaky_store(db: AsyncSession, occurrences: Any) -> Any:
                nonlocal outage_calls
                outage_calls += 1
                if outage_calls <= 5:
                    raise OperationalError("SELECT 1", {}, Exception("connection refused"))
                return await real_store(db, occurrences)

            monkeypatch.setattr(err_service, "store", _flaky_store)

            occ = _make_occ("myntos.tests.outage", "transient outage test", RuntimeError("boom"))
            err_recorder.RECORDER.record(occ)

            for _ in range(5):
                stored = await err_recorder.store_pending(real_sessions, None)
                assert stored == 0
                assert len(err_recorder.RECORDER._pending) == 1

            # 6th attempt recovers and persists the buffered occurrence!
            stored_ok = await err_recorder.store_pending(real_sessions, None)
            assert stored_ok == 1
            assert len(err_recorder.RECORDER._pending) == 0

            # 2) Deterministic non-transient error still drops after MAX_POISON_PILL_ATTEMPTS (3).
            async def _poison_store(db: AsyncSession, occurrences: Any) -> Any:
                raise ValueError("deterministic schema violation")

            monkeypatch.setattr(err_service, "store", _poison_store)
            poison = _make_occ("myntos.tests.poison", "poison pill test", KeyError("bad"))
            err_recorder.RECORDER.record(poison)

            for attempt in range(err_recorder.MAX_POISON_PILL_ATTEMPTS):
                stored = await err_recorder.store_pending(real_sessions, None)
                assert stored == 0
                if attempt < err_recorder.MAX_POISON_PILL_ATTEMPTS - 1:
                    assert len(err_recorder.RECORDER._pending) == 1
                else:
                    assert len(err_recorder.RECORDER._pending) == 0
        finally:
            await engine.dispose()
            err_recorder.RECORDER.take()
            err_recorder.RECORDER._failed_attempts.clear()
            err_recorder.RECORDER._transient_attempts.clear()

    asyncio.run(_run())
