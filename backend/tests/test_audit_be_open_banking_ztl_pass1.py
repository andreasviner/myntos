"""Regression tests for Pass 1 audit of ``be-open-banking-ztl``.

Covers:
1. ``refresh_consent_status`` concurrent revocation lock release (no ``MissingGreenlet`` 500).
2. Post-I/O revocation TOCTOU guards in ``refresh_consent_accounts``,
   ``fetch_connected_account_balance``, and ``sync_connected_account_transactions``.
3. Active-consent and paid-plan enforcement ahead of 60-second cooldown caches on
   ``POST .../saldo/oppdater`` and ``POST .../detaljer/oppdater``.
4. BankID approval gate hardening:
   - refuses already-submitted ``InProgress`` / ``Pending`` / ``Scheduled`` instructions,
   - re-checks purchase approval (``attestering``) rules & bank account match before SCA,
   - blocks already-booked payroll runs (ledger ``2930``/``2600`` and booked ``Completed``
     instructions) and completed recipients inside ``PartiallyFailed`` payrolls while still
     allowing retries for genuinely failed recipients.
5. ``cancel_payment_instruction`` refuses ``Cancelling``, never overwrites a known status with
   ``Unknown`` when ZTL omits status fields, and records fees if cancel reveals ``Completed``.
6. ``refresh_fx_quote`` probes live ZTL status and fails closed when ``consent_id`` is missing
   instead of bypassing cancellation and creating duplicate live FX payments.
7. Monotonic inbound webhook & onboarding refresh guards (no ``InProgress``/``Cancelling`` ->
   ``Unsigned`` regression, no ``Accepted`` onboarding regression, no resurrecting
   ``Cancelled`` onboarding, and ``refresh_onboarding_status`` returning ``None`` cleanly when
   no onboarding exists even if ZTL is unconfigured).
8. Monetary upper bounds on ZTL Pydantic request schemas (no ``1e50`` ``InvalidOperation`` 500).
9. Transport, URL, PSU header, ``cost_amount``, and CLI secret-file security hardening.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos import ext
from myntos.api.v1.open_banking_ztl.consents_accounts import reset_entry_details_cooldown
from myntos.api.v1.open_banking_ztl.helpers import extract_psu, optional_psu
from myntos.api.v1.open_banking_ztl.schemas import (
    InitiatePsd2MvaFilingRequest,
    InitiatePsd2SupplierInvoicesRequest,
    InitiatePsd2TaxClaimRequest,
    PaymentLinePayload,
    PayrollRecipientPayload,
)
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.attestering.models import AttesteringRule, RuleDocumentKind
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
    OpenBankingConsentRequiredError,
    OpenBankingRemoteError,
)
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    BankPaymentFeeEntry,
    BankPaymentInstruction,
    BankPaymentKind,
    OpenBankingProviderCode,
)
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.lonn.models import Employee, PayrollRun, PayrollRunLine, PayrollRunStatus
from myntos.integrations import ztl, ztl_service, ztl_sync_cli
from myntos.integrations.ztl.errors import _parse_error_detail, _validate_https_url
from myntos.integrations.ztl.types import (
    PsuContext,
    ZtlAccount,
    ZtlAccountBalance,
    ZtlCancellationResult,
    ZtlConsentResponse,
    ZtlOnboardingStatus,
    ZtlPaymentCreation,
    ZtlPaymentStatus,
    ZtlPayrollCancellationResult,
)
from myntos.integrations.ztl_service.booking import _resolve_bank_nok_amount
from tests._ztl_test_helpers import (
    BROWSER_UA,
    CREDITOR_DE_IBAN,
    CREDITOR_NO,
    FakeZtlServer,
    _create_company,
    _setup_ready_account,
    fake_ztl,  # noqa: F401 - pytest fixture
)
from tests.conftest import insert_bank_connected_account, insert_bank_consent, write

_PSU = PsuContext(ip_address="203.0.113.10", user_agent=BROWSER_UA)


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _make_instr(
    cid: int,
    consent_id: int | None,
    acct_id: int,
    *,
    external_payment_id: str,
    end_to_end_id: str,
    status: str = "Unsigned",
    kind: str = BankPaymentKind.DOMESTIC.value,
    amount: Decimal = Decimal("500.00"),
    currency: str = "NOK",
    creditor_name: str = "Mottaker AS",
    creditor_account: str = CREDITOR_NO,
    creditor_country: str = "NO",
    remittance_type: str = "message",
    **extra: Any,
) -> BankPaymentInstruction:
    return BankPaymentInstruction(
        company_id=cid,
        provider=OpenBankingProviderCode.ZTL.value,
        kind=kind,
        consent_id=consent_id,
        connected_account_id=acct_id,
        external_payment_id=external_payment_id,
        end_to_end_id=end_to_end_id,
        source_account="12345678903",
        source_currency="NOK",
        creditor_name=creditor_name,
        creditor_account=creditor_account,
        creditor_country=creditor_country,
        amount=amount,
        currency=currency,
        due_date=extra.pop("due_date", date.today() + timedelta(days=1)),
        remittance_type=remittance_type,
        status=status,
        **extra,
    )


# --- 1. Concurrent revocation in refresh_consent_status (no MissingGreenlet) ---------


async def test_refresh_consent_status_concurrent_revocation_no_missing_greenlet(
    client: TestClient,
) -> None:
    """Revoking a consent during ZTL get_consent HTTP returns cleanly without 500."""
    company, _ = _create_company(client)
    cid = company["id"]
    consent_id = insert_bank_consent(client, cid, status="venter")
    insert_bank_connected_account(client, cid, consent_id=consent_id)
    sessions = _sessions(client)

    class _RaceClient(ztl.ZtlClient):
        async def get_consent(
            self, *, consent_id: str, psu: PsuContext | None = None
        ) -> ZtlConsentResponse:
            # Simulate a concurrent DELETE /samtykke/{id} committing revocation mid-HTTP.
            async with sessions() as other_db:
                await other_db.execute(
                    update(BankConsent)
                    .where(BankConsent.external_consent_id == consent_id)
                    .values(
                        status=BankConsentStatus.TILBAKEKALT.value,
                        provider_status="REVOKED",
                        revoked_at=utc_now(),
                    )
                )
                await other_db.commit()
            return ZtlConsentResponse(consent_id=consent_id, status="VALID")

    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        refreshed, health, sca = await ztl_service.refresh_consent_status(
            db,
            company=comp,
            consent_id=consent_id,
            psu=_PSU,
            client=_RaceClient(),
        )
        # Accessing relationships & attributes synchronously must never raise MissingGreenlet.
        assert refreshed.status == BankConsentStatus.TILBAKEKALT.value
        assert len(refreshed.connected_accounts) == 1
        assert health.effective_status == BankConsentStatus.TILBAKEKALT.value
        assert sca is None


# --- 2. Post-I/O revocation TOCTOU guards in consents & sync -------------------------


async def test_post_io_revocation_blocks_accounts_balance_and_sync(
    client: TestClient,
) -> None:
    """A consent revoked while ZTL HTTP is in flight blocks writes in all 3 AIS services."""
    company, _ = _create_company(client)
    cid = company["id"]
    ba_num = company["bank_accounts"][0]["account"]
    sessions = _sessions(client)

    async def _revoke_in_other_tx(c_id: int) -> None:
        async with sessions() as other_db:
            await other_db.execute(
                update(BankConsent)
                .where(BankConsent.id == c_id)
                .values(status=BankConsentStatus.TILBAKEKALT.value, revoked_at=utc_now())
            )
            await other_db.commit()

    # 2a. refresh_consent_accounts refuses to insert accounts on a concurrently revoked consent.
    consent_a = insert_bank_consent(client, cid, status="aktiv")

    class _RevokeOnListAccounts(ztl.ZtlClient):
        async def list_accounts(
            self, *, consent_id: str, psu: PsuContext | None = None
        ) -> tuple[list[ZtlAccount], str | None]:
            await _revoke_in_other_tx(consent_a)
            return (
                [
                    ZtlAccount(
                        account_id="ext-acct-new",
                        name="Driftskonto",
                        bic="DNBANOKK",
                        bban=ba_num,
                        iban=None,
                        country="NO",
                        account_type="Current",
                        currency="NOK",
                        owner_name="Test AS",
                    )
                ],
                "req-list",
            )

    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        consent_row = await db.scalar(select(BankConsent).where(BankConsent.id == consent_a))
        assert comp is not None and consent_row is not None
        with pytest.raises(OpenBankingConsentRequiredError):
            await ztl_service.refresh_consent_accounts(
                db, company=comp, consent=consent_row, psu=_PSU, client=_RevokeOnListAccounts()
            )
        await db.rollback()
        discovered = list(
            await db.scalars(
                select(BankConnectedAccount).where(BankConnectedAccount.consent_id == consent_a)
            )
        )
        assert discovered == []

    # 2b. fetch_connected_account_balance refuses to persist balance on revoked consent.
    consent_b = insert_bank_consent(client, cid, status="aktiv")
    acct_b = insert_bank_connected_account(client, cid, consent_id=consent_b, bban=ba_num)

    class _RevokeOnBalance(ztl.ZtlClient):
        async def get_account_balance(
            self, *, consent_id: str, account_id: str, psu: PsuContext | None = None
        ) -> ZtlAccountBalance:
            await _revoke_in_other_tx(consent_b)
            return ZtlAccountBalance(
                account_id=account_id,
                booked_amount=Decimal("9999.00"),
                booked_currency="NOK",
                available_amount=Decimal("9999.00"),
                available_currency="NOK",
                ztl_request_id="req-bal",
            )

    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        with pytest.raises(OpenBankingConsentRequiredError):
            await ztl_service.fetch_connected_account_balance(
                db, company=comp, connected_account_id=acct_b, psu=_PSU, client=_RevokeOnBalance()
            )
        await db.rollback()
        acct_row = await db.scalar(
            select(BankConnectedAccount).where(BankConnectedAccount.id == acct_b)
        )
        assert acct_row is not None
        assert acct_row.booked_balance != Decimal("9999.00")

    # 2c. sync_connected_account_transactions refuses to persist statements on revoked consent.
    consent_c = insert_bank_consent(client, cid, status="aktiv")
    acct_c = insert_bank_connected_account(client, cid, consent_id=consent_c, bban=ba_num)

    class _RevokeOnEntries(ztl.ZtlClient):
        async def list_supported_banks(
            self, country_code: str = "NO", *, force_refresh: bool = False
        ) -> tuple[ztl.ZtlSupportedBank, ...]:
            return ()

        async def get_account_entries(
            self,
            *,
            consent_id: str,
            account_id: str,
            from_date: date | None = None,
            to_date: date | None = None,
            extended: bool = True,
            psu: PsuContext | None = None,
        ) -> tuple[list[ztl.ZtlAccountEntry], str | None]:
            await _revoke_in_other_tx(consent_c)
            return [], "req-ent"

        async def get_account_balance(
            self, *, consent_id: str, account_id: str, psu: PsuContext | None = None
        ) -> ZtlAccountBalance:
            return ZtlAccountBalance(
                account_id=account_id,
                booked_amount=Decimal("100.00"),
                booked_currency="NOK",
                available_amount=Decimal("100.00"),
                available_currency="NOK",
            )

    class _MemStorage:
        def __init__(self) -> None:
            self.blobs: dict[str, bytes] = {}

        async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
            key = f"mem/{len(self.blobs)}-{filename}"
            self.blobs[key] = content
            return key

        async def load(self, key: str) -> bytes:
            return self.blobs[key]

        async def save_derived(self, key: str, *, content: bytes, content_type: str) -> None:
            self.blobs[key] = content

        async def delete(self, key: str) -> None:
            self.blobs.pop(key, None)

    storage = _MemStorage()
    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        with pytest.raises(OpenBankingConsentRequiredError):
            await ztl_service.sync_connected_account_transactions(
                db,
                storage,
                company=comp,
                connected_account_id=acct_c,
                psu=_PSU,
                client=_RevokeOnEntries(),
            )
        await db.rollback()
        assert list(storage.blobs) == []


# --- 3. 60s cooldown caches enforce active consent & paid plan -----------------------


def test_cooldown_caches_enforce_active_consent_and_paid_plan(
    client: TestClient,
    fake_ztl: FakeZtlServer,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revoked consent or unpaid production plan is never bypassed by 60s cooldown caches."""
    reset_entry_details_cooldown()
    company, _ = _create_company(client)
    cid = company["id"]
    consent_id, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    hdr = {"User-Agent": BROWSER_UA}

    async def _fake_entry_details(
        *,
        consent_id: str,
        account_id: str,
        transaction_id: str,
        psu: PsuContext | None = None,
    ) -> dict[str, Any]:
        return {
            "transactionId": transaction_id,
            "status": "Booked",
            "type": "Debit",
            "postedAmount": {"amount": "150.00", "currency": "NOK"},
        }

    monkeypatch.setattr(ztl.ZTL_CLIENT, "get_account_entry_details", _fake_entry_details)

    # Prime both 60-second cooldown caches while consent is active.
    r_bal = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/saldo/oppdater",
        headers=hdr,
    )
    assert r_bal.status_code == 200, r_bal.text
    r_det = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}"
        "/transaksjoner/tx-prime/detaljer/oppdater",
        headers=hdr,
    )
    assert r_det.status_code == 200, r_det.text

    # Block via production paid-plan policy -> BOTH cached routes must immediately return 403.
    monkeypatch.setenv("ZTL_REQUIRE_PAID_PLAN", "true")
    get_settings.cache_clear()

    async def _deny_plan(db: Any, company_id: int, *, now: Any = None) -> ext.OpenBankingPlanPolicy:
        return ext.OpenBankingPlanPolicy(allowed=False, reason="Krever betalt plan")

    monkeypatch.setattr(ext, "open_banking_plan_policy", _deny_plan)
    try:
        r_bal_403 = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/saldo/oppdater",
            headers=hdr,
        )
        assert r_bal_403.status_code == 403, r_bal_403.text
        r_det_403 = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}"
            "/transaksjoner/tx-prime/detaljer/oppdater",
            headers=hdr,
        )
        assert r_det_403.status_code == 403, r_det_403.text
    finally:
        monkeypatch.delenv("ZTL_REQUIRE_PAID_PLAN", raising=False)
        get_settings.cache_clear()

    # Restore plan access, then revoke consent -> BOTH cached routes must immediately return 409.
    async def _allow_plan(
        db: Any, company_id: int, *, now: Any = None
    ) -> ext.OpenBankingPlanPolicy:
        return ext.OpenBankingPlanPolicy(allowed=True)

    monkeypatch.setattr(ext, "open_banking_plan_policy", _allow_plan)
    rev = write(
        client,
        "DELETE",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke/{consent_id}",
        headers=hdr,
    )
    assert rev.status_code == 200, rev.text

    r_bal_409 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/saldo/oppdater",
        headers=hdr,
    )
    assert r_bal_409.status_code == 409, r_bal_409.text
    r_det_409 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}"
        "/transaksjoner/tx-prime/detaljer/oppdater",
        headers=hdr,
    )
    assert r_det_409.status_code == 409, r_det_409.text
    reset_entry_details_cooldown()


# --- 4. BankID approval gate: status allowlist, attestering, & booked payrolls -------


@pytest.mark.parametrize("bad_status", ["InProgress", "Pending", "Scheduled"])
async def test_approve_rejects_already_submitted_statuses(
    client: TestClient, bad_status: str
) -> None:
    """approve_payment_instructions rejects InProgress, Pending, and Scheduled instructions."""
    company, _ = _create_company(client)
    cid = company["id"]
    consent_id = insert_bank_consent(client, cid, status="aktiv")
    acct_id = insert_bank_connected_account(client, cid, consent_id=consent_id)
    sessions = _sessions(client)

    async with sessions() as db:
        instr = _make_instr(
            cid,
            consent_id,
            acct_id,
            external_payment_id=f"ext-{bad_status}",
            end_to_end_id=f"E2E-{bad_status}",
            message="Test",
            status=bad_status,
        )
        db.add(instr)
        await db.commit()
        instr_id = instr.id

    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        with pytest.raises(OpenBankingConflictError):
            await ztl_service.approve_payment_instructions(
                db,
                company=comp,
                instruction_ids=[instr_id],
                callback_url="https://myntos.no/betalinger/",
                psu=_PSU,
            )


async def test_approve_rechecks_attestering_rule_before_sca(client: TestClient) -> None:
    """A blocking attestering rule added after initiation blocks BankID approval."""
    company, _ = _create_company(client)
    cid = company["id"]
    consent_id = insert_bank_consent(client, cid, status="aktiv")
    acct_id = insert_bank_connected_account(client, cid, consent_id=consent_id)
    sessions = _sessions(client)

    supplier_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "leverandor",
            "name": "Attest Leverandor AS",
            "orgnr": "987654325",
        },
    )
    assert supplier_resp.status_code == 201, supplier_resp.text
    supplier_id = int(supplier_resp.json()["id"])

    inv_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier_id,
            "invoice_number": "ATT-1001",
            "invoice_date": date.today().isoformat(),
            "due_date": (date.today() + timedelta(days=14)).isoformat(),
            "gross_amount": "10000.00",
            "type_code": "kontorrekvisita",
            "tax_code": "0",
            "description": "Kontorleie",
            "currency": "NOK",
            "supplier_bank_account": CREDITOR_NO,
        },
    )
    assert inv_resp.status_code == 201, inv_resp.text
    inv_id = int(inv_resp.json()["id"])

    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        # Create an Unsigned PSD2 instruction before any blocking rule exists.
        instr = _make_instr(
            cid,
            consent_id,
            acct_id,
            supplier_invoice_id=inv_id,
            external_payment_id="ext-att-1",
            end_to_end_id="E2E-ATT-1",
            creditor_name="Attest Leverandor AS",
            amount=Decimal("10000.00"),
            message="ATT-1001",
        )
        db.add(instr)
        # Now activate a blocking purchase approval rule before BankID signing.
        db.add(
            AttesteringRule(
                company_id=cid,
                name="Over 5000 kr",
                priority=10,
                active=True,
                document_kind=RuleDocumentKind.LEVERANDORFAKTURA.value,
                min_amount=Decimal("5000.00"),
                block_payment_until_approved=True,
            )
        )
        await db.commit()
        instr_id = instr.id

    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        with pytest.raises(OpenBankingConflictError, match="attestering"):
            await ztl_service.approve_payment_instructions(
                db,
                company=comp,
                instruction_ids=[instr_id],
                callback_url="https://myntos.no/betalinger/",
                psu=_PSU,
            )


async def test_approve_blocks_booked_payroll_and_partially_failed_completed_recipients(
    client: TestClient,
    fake_ztl: FakeZtlServer,  # noqa: F811
) -> None:
    """BankID approval blocks ledger-paid payroll runs and already-paid partial recipients."""
    company, _ = _create_company(client)
    cid = company["id"]
    consent_id, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    sessions = _sessions(client)

    emp_a_acct = CREDITOR_NO
    emp_b_acct = "86011117947"

    # Post a real GL voucher crediting 2930 (40 000) and 2600 (10 000).
    voucher_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": date.today().isoformat(),
            "description": "Lønnskjøring 2026-12",
            "explanation": "Bokføring av lønn for test av BankID-godkjenning.",
            "lines": [
                {"account_number": "5000", "debit": "50000.00"},
                {"account_number": "2930", "credit": "40000.00"},
                {"account_number": "2600", "credit": "10000.00"},
            ],
        },
    )
    assert voucher_resp.status_code == 201, voucher_resp.text
    payroll_voucher_id = int(voucher_resp.json()["id"])

    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        emp_a = Employee(
            company_id=cid,
            full_name="Ansatt A",
            bank_account=emp_a_acct,
            fnr_encrypted=b"enc-a",
            fnr_hmac="hmac-a",
            fnr_masked="010190*****",
        )
        emp_b = Employee(
            company_id=cid,
            full_name="Ansatt B",
            bank_account=emp_b_acct,
            fnr_encrypted=b"enc-b",
            fnr_hmac="hmac-b",
            fnr_masked="020290*****",
        )
        db.add_all([emp_a, emp_b])
        await db.flush()

        run = PayrollRun(
            company_id=cid,
            year=date.today().year,
            month=date.today().month,
            period=f"{date.today().year}-{date.today().month:02d}",
            payday=date.today(),
            status=PayrollRunStatus.BOKFORT.value,
            total_gross=Decimal("50000.00"),
            total_net=Decimal("40000.00"),
            total_forskuddstrekk=Decimal("10000.00"),
            total_aga=Decimal("0.00"),
            transaction_pk=payroll_voucher_id,
        )
        db.add(run)
        await db.flush()
        db.add_all(
            [
                PayrollRunLine(
                    company_id=cid,
                    payroll_run_id=run.id,
                    employee_id=emp_a.id,
                    employee_name="Ansatt A",
                    skattekort_type="prosentkort",
                    gross_salary=Decimal("25000.00"),
                    forskuddstrekk=Decimal("5000.00"),
                    net_pay=Decimal("20000.00"),
                ),
                PayrollRunLine(
                    company_id=cid,
                    payroll_run_id=run.id,
                    employee_id=emp_b.id,
                    employee_name="Ansatt B",
                    skattekort_type="prosentkort",
                    gross_salary=Decimal("25000.00"),
                    forskuddstrekk=Decimal("5000.00"),
                    net_pay=Decimal("20000.00"),
                ),
            ]
        )

        def _pr_entry(e2e: str, name: str, acct: str, emp_id: int, status: str) -> dict[str, Any]:
            return {
                "endToEndId": e2e,
                "name": name,
                "account": acct,
                "employeeId": emp_id,
                "amount": "20000.00",
                "status": status,
            }

        # PartiallyFailed prior payroll: Employee A Completed, Employee B Failed.
        partial_prior = _make_instr(
            cid,
            consent_id,
            acct_id,
            kind=BankPaymentKind.PAYROLL.value,
            payroll_run_id=run.id,
            external_payment_id="pr-partial-1",
            end_to_end_id="PAYROLL-PART-1",
            creditor_name="2 ansatte",
            creditor_account=emp_a_acct,
            amount=Decimal("40000.00"),
            remittance_type="payroll",
            purpose_code="SALA",
            status="PartiallyFailed",
            payroll_transactions_json=[
                _pr_entry("SAL-A", "Ansatt A", emp_a_acct, emp_a.id, "Completed"),
                _pr_entry("SAL-B", "Ansatt B", emp_b_acct, emp_b.id, "Failed"),
            ],
        )
        retry_emp_a = _make_instr(
            cid,
            consent_id,
            acct_id,
            kind=BankPaymentKind.PAYROLL.value,
            payroll_run_id=run.id,
            external_payment_id="pr-retry-a",
            end_to_end_id="PAYROLL-RETRY-A",
            creditor_name="Ansatt A",
            creditor_account=emp_a_acct,
            amount=Decimal("20000.00"),
            remittance_type="payroll",
            purpose_code="SALA",
            payroll_transactions_json=[
                _pr_entry("SAL-A-2", "Ansatt A", emp_a_acct, emp_a.id, "Unsigned")
            ],
        )
        retry_emp_b = _make_instr(
            cid,
            consent_id,
            acct_id,
            kind=BankPaymentKind.PAYROLL.value,
            payroll_run_id=run.id,
            external_payment_id="pr-retry-b",
            end_to_end_id="PAYROLL-RETRY-B",
            creditor_name="Ansatt B",
            creditor_account=emp_b_acct,
            amount=Decimal("20000.00"),
            remittance_type="payroll",
            purpose_code="SALA",
            payroll_transactions_json=[
                _pr_entry("SAL-B-2", "Ansatt B", emp_b_acct, emp_b.id, "Unsigned")
            ],
        )
        tax_instr = _make_instr(
            cid,
            consent_id,
            acct_id,
            payroll_run_id=run.id,
            external_payment_id="pay-tax-1",
            end_to_end_id="TAX-RUN-1",
            creditor_name="Skatteetaten",
            creditor_account="76940524802",
            amount=Decimal("10000.00"),
            message="Forskuddstrekk",
            purpose_code="TAXS",
        )
        db.add_all([partial_prior, retry_emp_a, retry_emp_b, tax_instr])
        await db.commit()
        retry_a_id = retry_emp_a.id
        retry_b_id = retry_emp_b.id
        tax_id = tax_instr.id

    async def _approve(iid: int) -> Any:
        async with sessions() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            res = await ztl_service.approve_payment_instructions(
                db,
                company=comp,
                instruction_ids=[iid],
                callback_url="https://myntos.no/betalinger/",
                psu=_PSU,
            )
            await db.commit()
            return res

    # Employee A was already Completed inside PartiallyFailed -> refused with 409!
    with pytest.raises(OpenBankingConflictError, match="fullført bankbetaling"):
        await _approve(retry_a_id)

    # Employee B had Failed -> retry approval SUCCEEDS while liability is still open!
    assert (await _approve(retry_b_id)).approval_id

    # Now manually pay off both 2930 (40 000) and 2600 (10 000) in the ledger.
    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        await ledger_service.record_liability_payout(
            db,
            company=comp,
            debit_account_number="2930",
            occurred_on=date.today(),
            amount=Decimal("40000.00"),
            description="Manuell utbetaling lønn",
            voucher_type="lonnsutbetaling",
            payment_account_number="1920",
        )
        await ledger_service.record_cash_flow(
            db,
            company=comp,
            type_code="forskuddstrekk",
            occurred_on=date.today(),
            gross_amount=Decimal("10000.00"),
            description="Manuell betaling forskuddstrekk",
            payment_method=PaymentMethod.BANK,
            payment_account_number="1920",
        )
        await db.commit()

    # Both salary (2930) and forskuddstrekk (2600) are now paid in ledger -> BankID SCA refused!
    with pytest.raises(OpenBankingConflictError, match="allerede betalt i regnskapet"):
        await _approve(retry_b_id)
    with pytest.raises(OpenBankingConflictError, match="allerede betalt i regnskapet"):
        await _approve(tax_id)


# --- 5. cancel_payment_instruction guards & Unknown preservation ---------------------


async def test_cancel_rejects_cancelling_preserves_status_on_unknown_and_records_completed_fee(
    client: TestClient,
) -> None:
    """Cancel blocks Cancelling, never overwrites Scheduled with Unknown, and bills Completed."""
    company, _ = _create_company(client)
    cid = company["id"]
    consent_id = insert_bank_consent(client, cid, status="aktiv")
    acct_id = insert_bank_connected_account(client, cid, consent_id=consent_id)
    sessions = _sessions(client)

    async with sessions() as db:
        cancelling_row = _make_instr(
            cid,
            consent_id,
            acct_id,
            external_payment_id="ext-cancelling-1",
            end_to_end_id="E2E-CANC-1",
            creditor_name="A AS",
            amount=Decimal("200.00"),
            status="Cancelling",
        )
        sched_row = _make_instr(
            cid,
            consent_id,
            acct_id,
            external_payment_id="ext-sched-unknown",
            end_to_end_id="E2E-SCHED-UNK",
            creditor_name="B AS",
            amount=Decimal("300.00"),
            status="Scheduled",
        )
        pr_row = _make_instr(
            cid,
            consent_id,
            acct_id,
            kind=BankPaymentKind.PAYROLL.value,
            external_payment_id="ext-pr-unknown",
            end_to_end_id="E2E-PR-UNK",
            creditor_name="1 ansatt",
            amount=Decimal("1000.00"),
            remittance_type="payroll",
            purpose_code="SALA",
            status="InProgress",
        )
        completed_on_cancel = _make_instr(
            cid,
            consent_id,
            acct_id,
            external_payment_id="ext-already-done",
            end_to_end_id="E2E-DONE-CANC",
            creditor_name="C AS",
            amount=Decimal("400.00"),
            status="InProgress",
        )
        db.add_all([cancelling_row, sched_row, pr_row, completed_on_cancel])
        await db.commit()
        cancelling_id = cancelling_row.id
        sched_id = sched_row.id
        pr_id = pr_row.id
        done_id = completed_on_cancel.id

    class _CancelEdgeClient(ztl.ZtlClient):
        async def cancel_payment(
            self,
            *,
            consent_id: str,
            payment_id: str,
            callback_url: str,
            psu: PsuContext | None = None,
            preferred_sca_method: str = "Redirect",
        ) -> ZtlCancellationResult:
            if payment_id == "ext-already-done":
                return ZtlCancellationResult(
                    cancellation_id="canc-done",
                    cancellation_request_status="REJECTED",
                    current_status=ZtlPaymentStatus(
                        status="Completed",
                        status_reason=None,
                        status_reason_text=None,
                        timestamp=utc_now(),
                    ),
                )
            return ZtlCancellationResult(
                cancellation_id="canc-unk",
                cancellation_request_status="AUTHORIZATION_REQUIRED",
                current_status=ZtlPaymentStatus(
                    status="Unknown",
                    status_reason=None,
                    status_reason_text=None,
                    timestamp=None,
                ),
            )

        async def cancel_payroll(
            self,
            *,
            consent_id: str,
            payroll_id: str,
            callback_url: str,
            psu: PsuContext | None = None,
        ) -> ZtlPayrollCancellationResult:
            return ZtlPayrollCancellationResult(
                cancellation_id="canc-pr-unk",
                cancellation_request_status="AUTHORIZATION_REQUIRED",
                current_payroll_status="Unknown",
            )

    edge_client = _CancelEdgeClient()
    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        with pytest.raises(OpenBankingConflictError, match="allerede under kansellering"):
            await ztl_service.cancel_payment_instruction(
                db,
                company=comp,
                instruction_id=cancelling_id,
                callback_url="https://myntos.no/betalinger/",
                psu=_PSU,
                client=edge_client,
            )

        res_sched = await ztl_service.cancel_payment_instruction(
            db,
            company=comp,
            instruction_id=sched_id,
            callback_url="https://myntos.no/betalinger/",
            psu=_PSU,
            client=edge_client,
        )
        assert res_sched.instruction.status == "Scheduled"

        res_pr = await ztl_service.cancel_payment_instruction(
            db,
            company=comp,
            instruction_id=pr_id,
            callback_url="https://myntos.no/betalinger/",
            psu=_PSU,
            client=edge_client,
        )
        assert res_pr.instruction.status == "InProgress"

        res_done = await ztl_service.cancel_payment_instruction(
            db,
            company=comp,
            instruction_id=done_id,
            callback_url="https://myntos.no/betalinger/",
            psu=_PSU,
            client=edge_client,
        )
        assert res_done.instruction.status == "Completed"
        await db.commit()

        fees = list(
            await db.scalars(
                select(BankPaymentFeeEntry).where(
                    BankPaymentFeeEntry.company_id == cid,
                    BankPaymentFeeEntry.instruction_id == done_id,
                )
            )
        )
        assert len(fees) == 1


# --- 6. refresh_fx_quote with missing consent_id fails closed ------------------------


async def test_refresh_fx_quote_missing_consent_probes_ztl_and_fails_closed(
    client: TestClient,
) -> None:
    """When old FX row has consent_id=None, refresh_fx_quote probes ZTL before replacing."""
    company, _ = _create_company(client)
    cid = company["id"]
    active_consent_id = insert_bank_consent(client, cid, status="aktiv")
    active_acct_id = insert_bank_connected_account(client, cid, consent_id=active_consent_id)
    sessions = _sessions(client)

    weekday_due = date.today() + timedelta(days=2)
    while weekday_due.weekday() >= 5:
        weekday_due += timedelta(days=1)

    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        comp.address_line = "Storgata 10"
        comp.postal_code = "0155"
        comp.city = "Oslo"
        # Old FX instruction whose original consent was deleted (consent_id=None),
        # while a new active consent exists on the company.
        old_fx = _make_instr(
            cid,
            None,
            active_acct_id,
            kind=BankPaymentKind.CROSS_BORDER.value,
            external_payment_id="ext-fx-orphan",
            end_to_end_id="E2E-FX-ORPHAN",
            creditor_name="Berlin GmbH",
            creditor_account=CREDITOR_DE_IBAN,
            creditor_bic="COBADEFFXXX",
            creditor_country="DE",
            amount=Decimal("250.00"),
            currency="EUR",
            due_date=weekday_due,
            remittance_type="cross_border",
            message="Invoice 1",
            quote_expires_at=utc_now() + timedelta(minutes=10),
        )
        db.add(old_fx)
        await db.commit()
        old_fx_id = old_fx.id

    created_calls = 0
    probe_status = "InProgress"

    class _ProbeOnlyClient(ztl.ZtlClient):
        async def list_supported_banks(
            self, country_code: str = "NO", *, force_refresh: bool = False
        ) -> tuple[ztl.ZtlSupportedBank, ...]:
            return ()

        async def get_payment_status(self, payment_id: str) -> ZtlPaymentStatus:
            return ZtlPaymentStatus(
                status=probe_status,
                status_reason=None,
                status_reason_text=None,
                timestamp=utc_now(),
            )

        async def get_account_balance(
            self, *, consent_id: str, account_id: str, psu: PsuContext | None = None
        ) -> ZtlAccountBalance:
            return ZtlAccountBalance(
                account_id=account_id,
                booked_amount=Decimal("50000.00"),
                booked_currency="NOK",
                available_amount=Decimal("50000.00"),
                available_currency="NOK",
            )

        async def create_cross_border_payment(
            self, *, consent_id: str, psu: PsuContext, payload: dict[str, Any]
        ) -> ZtlPaymentCreation:
            nonlocal created_calls
            created_calls += 1
            return ZtlPaymentCreation(
                payment_id="ext-fx-replacement",
                payment_status=ZtlPaymentStatus(
                    status="Unsigned",
                    status_reason=None,
                    status_reason_text=None,
                    timestamp=utc_now(),
                ),
                cost_amount=Decimal("2900.00"),
                cost_currency="NOK",
                exchange_rate="11.60",
                quote_expires_at=utc_now() + timedelta(minutes=10),
            )

    wed_noon = datetime(2026, 12, 30, 11, 0, tzinfo=UTC)
    probe_client = _ProbeOnlyClient()

    # Case 1: ZTL reports the orphaned FX instruction is InProgress -> MUST REFUSE (no duplicate!).
    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        with pytest.raises(OpenBankingConflictError, match="InProgress"):
            await ztl_service.refresh_fx_quote(
                db,
                company=comp,
                instruction_id=old_fx_id,
                psu=_PSU,
                creditor_street="Hauptstrasse 1",
                creditor_city="Berlin",
                creditor_post_code="10115",
                now=wed_noon,
                client=probe_client,
            )
    assert created_calls == 0

    # Reset row to Unsigned with expired quote; ZTL confirms Unsigned (expired) -> replacement OK.
    probe_status = "Unsigned"
    async with sessions() as db:
        await db.execute(
            update(BankPaymentInstruction)
            .where(BankPaymentInstruction.id == old_fx_id)
            .values(status="Unsigned", quote_expires_at=wed_noon - timedelta(minutes=5))
        )
        await db.commit()

    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        replaced = await ztl_service.refresh_fx_quote(
            db,
            company=comp,
            instruction_id=old_fx_id,
            psu=_PSU,
            creditor_street="Hauptstrasse 1",
            creditor_city="Berlin",
            creditor_post_code="10115",
            now=wed_noon,
            client=probe_client,
        )
        assert replaced.external_payment_id == "ext-fx-replacement"
    assert created_calls == 1


# --- 7. Inbound webhooks & refresh_onboarding_status monotonic guards ----------------


async def test_webhooks_block_status_rank_regressions_and_accepted_onboarding_downgrade(
    client: TestClient,
) -> None:
    """Skewed/delayed webhooks never regress InProgress/Cancelling/Accepted rows."""
    company, _ = _create_company(client)
    cid = company["id"]
    consent_id = insert_bank_consent(client, cid, status="aktiv")
    acct_id = insert_bank_connected_account(client, cid, consent_id=consent_id)
    sessions = _sessions(client)
    t0 = utc_now()
    t1 = t0 + timedelta(seconds=10)

    async with sessions() as db:
        ob = BankOnboarding(
            company_id=cid,
            provider=OpenBankingProviderCode.ZTL.value,
            country_code="NO",
            organization_number=company["orgnr"],
            external_onboarding_id="ob-accepted-1",
            status="Accepted",
            last_checked_at=t0,
        )
        pay_in_prog = _make_instr(
            cid,
            consent_id,
            acct_id,
            external_payment_id="pay-inprog-1",
            end_to_end_id="E2E-INPROG-1",
            creditor_name="Mottaker",
            amount=Decimal("100.00"),
            status="InProgress",
            last_status_at=t0,
        )
        pay_cancelling = _make_instr(
            cid,
            consent_id,
            acct_id,
            external_payment_id="pay-cancelling-1",
            end_to_end_id="E2E-CANC-WH-1",
            creditor_name="Mottaker",
            amount=Decimal("100.00"),
            status="Cancelling",
            last_status_at=t0,
        )
        pr_in_prog = _make_instr(
            cid,
            consent_id,
            acct_id,
            kind=BankPaymentKind.PAYROLL.value,
            external_payment_id="pr-inprog-1",
            end_to_end_id="E2E-PR-WH-1",
            creditor_name="1 ansatt",
            amount=Decimal("1000.00"),
            remittance_type="payroll",
            purpose_code="SALA",
            status="InProgress",
            last_status_at=t0,
            payroll_transactions_json=[
                {"endToEndId": "PR-E2E-1", "status": "InProgress", "timestamp": t0.isoformat()}
            ],
        )
        db.add_all([ob, pay_in_prog, pay_cancelling, pr_in_prog])
        await db.commit()

        async def _send(eid: str, etype: str, data: dict[str, Any]) -> bool:
            res = await ztl_service.process_ztl_webhook_event(
                db,
                payload={"id": eid, "type": etype, "occurredAt": t1.isoformat(), "data": data},
            )
            return res.updated

        # 1. Onboarding Accepted must not regress to Processing even with newer occurredAt.
        assert not await _send(
            "evt-ob-regress",
            "ONBOARDING_STATUS_PROCESSING",
            {"onboardingId": "ob-accepted-1", "status": "Processing"},
        )
        # 2. Payment InProgress & Cancelling must not regress to Unsigned.
        assert not await _send(
            "evt-pay-regress-1",
            "PAYMENT_STATUS_UNSIGNED",
            {"paymentId": "pay-inprog-1", "status": "Unsigned"},
        )
        assert not await _send(
            "evt-pay-regress-2",
            "PAYMENT_STATUS_UNSIGNED",
            {"paymentId": "pay-cancelling-1", "status": "Unsigned"},
        )
        # 3. Payroll InProgress must not regress to Unsigned, but valid Rejected stores reason.
        assert not await _send(
            "evt-pr-regress",
            "PAYROLL_STATUS_UNSIGNED",
            {"payrollId": "pr-inprog-1", "endToEndId": "PR-E2E-1", "status": "Unsigned"},
        )
        assert await _send(
            "evt-pr-reject",
            "PAYROLL_STATUS_REJECTED",
            {
                "payrollId": "pr-inprog-1",
                "endToEndId": "PR-E2E-1",
                "status": "Rejected",
                "statusReason": "InsufficientFunds",
            },
        )
        await db.commit()

        assert ob.status == "Accepted"
        assert pay_in_prog.status == "InProgress"
        assert pay_cancelling.status == "Cancelling"
        assert pr_in_prog.status == "Rejected"
        assert pr_in_prog.status_reason == "InsufficientFunds"
        assert pr_in_prog.payroll_transactions_json is not None
        assert pr_in_prog.payroll_transactions_json[0]["statusReason"] == "InsufficientFunds"


async def test_refresh_onboarding_status_none_without_creds_and_never_resurrects_cancelled(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """refresh_onboarding_status returns None unconfigured & never resurrects Cancelled."""
    company, _ = _create_company(client)
    cid = company["id"]
    sessions = _sessions(client)

    for var in (
        "ZTL_CLIENT_ID",
        "ZTL_CLIENT_SECRET",
        "ZTL_SECRET",
        "ZTL_TEST_CLIENT_ID",
        "ZTL_TEST_SECRET",
    ):
        monkeypatch.delenv(var, raising=False)
    get_settings.cache_clear()

    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        # Must return None cleanly instead of raising OpenBankingNotConfiguredError (503).
        assert await ztl_service.refresh_onboarding_status(db, company=comp) is None

    # Create a pending onboarding, then cancel it mid-HTTP during refresh_onboarding_status.
    async with sessions() as db:
        ob = BankOnboarding(
            company_id=cid,
            provider=OpenBankingProviderCode.ZTL.value,
            country_code="NO",
            organization_number=company["orgnr"],
            external_onboarding_id="ob-race-1",
            status="AwaitingCustomerAction",
        )
        db.add(ob)
        await db.commit()
        ob_id = ob.id

    class _CancelMidPollClient(ztl.ZtlClient):
        async def get_onboarding_status(self, onboarding_id: str) -> ZtlOnboardingStatus:
            async with sessions() as other_db:
                await other_db.execute(
                    update(BankOnboarding)
                    .where(BankOnboarding.id == ob_id)
                    .values(status="Cancelled")
                )
                await other_db.commit()
            return ZtlOnboardingStatus(status="Accepted")

        async def get_international_payments_status(
            self, *, country_code: str, organization_number: str
        ) -> tuple[str | None, str | None]:
            return None, None

    async with sessions() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        refreshed = await ztl_service.refresh_onboarding_status(
            db, company=comp, client=_CancelMidPollClient()
        )
        assert refreshed is not None
        assert refreshed.status == "Cancelled"


# --- 8. Monetary upper bounds on ZTL schemas (no 1e50 InvalidOperation 500) ----------


@pytest.mark.parametrize("bad_amount", ["1e50", "1e1000", "1000000000000.00", "NaN", "Infinity"])
def test_ztl_payment_schemas_reject_overflow_amounts_with_validation_error(
    bad_amount: str,
) -> None:
    """Extreme Decimal exponents fail with 422 ValidationError instead of 500 InvalidOperation."""
    due = date.today() + timedelta(days=1)
    with pytest.raises(ValidationError):
        PaymentLinePayload(
            creditor_name="Mottaker AS",
            creditor_account=CREDITOR_NO,
            amount=Decimal(bad_amount),
            due_date=due,
        )
    with pytest.raises(ValidationError):
        PayrollRecipientPayload(
            name="Ansatt",
            account=CREDITOR_NO,
            amount=Decimal(bad_amount),
        )
    with pytest.raises(ValidationError):
        InitiatePsd2SupplierInvoicesRequest(
            supplier_invoice_ids=[1],
            amounts={1: Decimal(bad_amount)},
        )
    with pytest.raises(ValidationError):
        InitiatePsd2MvaFilingRequest(amount=Decimal(bad_amount))
    with pytest.raises(ValidationError):
        InitiatePsd2TaxClaimRequest(
            creditor_account=CREDITOR_NO,
            amount=Decimal(bad_amount),
            due_date=due,
        )


# --- 9. Transport, URL, PSU header, cost_amount, and CLI hardening -------------------


def test_validate_https_url_blocks_backslashes_and_invalid_ports() -> None:
    """_validate_https_url rejects backslash URL smuggling and malformed port numbers."""
    assert _validate_https_url("https://welcome.ztlpay.io/sign/123", label="test") == (
        "https://welcome.ztlpay.io/sign/123"
    )
    for bad in (
        "https://welcome.ztlpay.io\\@evil.com/path",
        "https://evil.com\\foo",
        "https://welcome.ztlpay.io:notaport/path",
        "http://welcome.ztlpay.io/path",
    ):
        with pytest.raises(OpenBankingRemoteError):
            _validate_https_url(bad, label="test")


def test_verify_webhook_signature_accepts_case_insensitive_bearer() -> None:
    """verify_webhook_signature matches webhook.py RFC 9110 case-insensitive Bearer parsing."""
    now_ts = int(time.time())
    body = b'{"id":"evt-case","type":"webhook.test"}'
    secret = "wh-secret-123"
    sig = hmac.new(
        secret.encode(),
        f"{now_ts}.".encode() + body,
        hashlib.sha256,
    ).hexdigest()
    ok, reason = ztl.verify_webhook_signature(
        raw_body=body,
        timestamp_header=str(now_ts),
        signature_header=f"v1={sig}",
        signing_secret=secret,
        authorization_header="bearer   my-bearer-token  ",
        expected_bearer_token="my-bearer-token",
        now_epoch=float(now_ts),
    )
    assert ok is True
    assert reason == "ok"


async def test_oidc_token_tolerates_malformed_expires_in() -> None:
    """Non-numeric or boolean expires_in in OIDC token response falls back safely without 500."""
    transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200, json={"access_token": "tok-abc", "expires_in": "not-a-number"}
        )
    )

    class _MockOidcClient(ztl.ZtlClient):
        def _oidc_client(self, base_url: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(base_url=base_url, transport=transport)

    creds = ztl.ZtlCredentials(
        environment="sandbox",
        client_id="cid",
        client_secret="csec",
        partner_id=None,
        secret_key_id=None,
        api_base_url=ztl.SANDBOX_API_BASE_URL,
        oidc_base_url=ztl.SANDBOX_OIDC_BASE_URL,
        onboarding_base_url=ztl.SANDBOX_ONBOARDING_BASE_URL,
        oauth_scope=ztl.SANDBOX_OAUTH_SCOPE,
    )
    token = await _MockOidcClient()._get_access_token(creds, force_refresh=True)
    assert token == "tok-abc"


def test_parse_error_detail_handles_deeply_nested_json_without_recursion_error() -> None:
    """Deeply nested JSON error responses degrade cleanly without crashing."""
    nested = "[" * 5000 + "]" * 5000
    resp = httpx.Response(400, content=nested.encode("utf-8"))
    detail = _parse_error_detail(resp)
    assert detail.http_status == 400


def test_extract_and_optional_psu_strip_control_characters() -> None:
    """CR/LF/NUL control characters in User-Agent are stripped before forwarding to httpx."""
    fake_req = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.5\r\n"),
        headers={"user-agent": "Mozilla/5.0\r\nX-Injected: bad\x00"},
    )
    psu = extract_psu(fake_req)  # type: ignore[arg-type]
    assert "\r" not in psu.user_agent
    assert "\n" not in psu.user_agent
    assert "\x00" not in psu.user_agent
    assert psu.ip_address == "203.0.113.5"

    only_ctrl_req = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.5"),
        headers={"user-agent": "\r\n\x00"},
    )
    with pytest.raises(InvalidOpenBankingRequestError):
        extract_psu(only_ctrl_req)  # type: ignore[arg-type]
    assert optional_psu(only_ctrl_req) is None  # type: ignore[arg-type]


def test_resolve_bank_nok_amount_ignores_non_positive_cost_amount() -> None:
    """Corrupted zero or negative cost_amount never books a bogus 0.00 NOK bank movement."""
    instr_with_rate = SimpleNamespace(
        currency="EUR",
        amount=Decimal("100.00"),
        cost_amount=Decimal("0.00"),
        cost_currency="NOK",
        source_currency="NOK",
        exchange_rate="11.50",
    )
    assert _resolve_bank_nok_amount(instr_with_rate) == Decimal("1150.00")  # type: ignore[arg-type]

    instr_no_rate = SimpleNamespace(
        currency="EUR",
        amount=Decimal("100.00"),
        cost_amount=Decimal("-5.00"),
        cost_currency="NOK",
        source_currency="NOK",
        exchange_rate=None,
    )
    with pytest.raises(InvalidOpenBankingRequestError):
        _resolve_bank_nok_amount(instr_no_rate)  # type: ignore[arg-type]


def test_cli_write_secret_file_rejects_symlinks_and_control_chars(tmp_path: Path) -> None:
    """_write_secret_file refuses symlinks (O_NOFOLLOW) and newline injection in secrets."""
    target = tmp_path / "real.env"
    target.write_text("KEEP=1\n", encoding="utf-8")
    link = tmp_path / "link.env"
    os.symlink(target, link)

    with pytest.raises(OSError):
        ztl_sync_cli._write_secret_file(link, "valid-secret")
    assert target.read_text(encoding="utf-8") == "KEEP=1\n"

    out = tmp_path / "good.env"
    with pytest.raises(ValueError, match="control characters"):
        ztl_sync_cli._write_secret_file(out, "abc\nINJECTED=1")
    assert not out.exists()

    ztl_sync_cli._write_secret_file(out, "clean-secret-xyz")
    assert out.read_text(encoding="utf-8") == "ZTL_WEBHOOK_SIGNING_SECRET=clean-secret-xyz\n"
    assert (out.stat().st_mode & 0o777) == 0o600
