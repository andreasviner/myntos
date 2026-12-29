"""Pass 2 audit regression tests for ``be-open-banking-ztl``.

Covers:
1. PostgreSQL ``int32`` (``1..2_147_483_647``) guards in ``api/psd2_gate.py``
   (never issuing out-of-range integer queries) and on all ZTL Open Banking
   path parameters and Pydantic request schemas.
2. Decimal ``NaN`` / ``-Infinity`` / huge-exponent guards across request
   schemas, ``ztl_service`` payment/payroll/FX/booking helpers, and
   ``open_banking.provider_transaction_to_parsed_entry``.
3. NUL (``\\x00``) and C0 control-byte guards across ZTL Pydantic schemas,
   billing email validation, entry-detail transaction IDs, inbound webhooks,
   and PSU header sanitization (printable ASCII only).
4. Post-I/O live authorization re-verification (canonical ``User -> Company``
   with ``populate_existing``): mid-I/O session revocation blocks live payment
   initiation before ZTL is called, mid-I/O company closure blocks AIS sync
   persistence, mid-I/O membership demotion and agent-key ``psd2_read_allowed``
   revocation block consent/balance refresh writeback (and are never swallowed).
5. Cross-tenant orgnr claim race guard in ``start_or_resume_onboarding(..., ais_only=True)``.
6. Terminal-row approval overwrite guard in ``approve_payment_instructions``.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api import psd2_gate
from myntos.api.v1.open_banking_ztl import helpers as ztl_api_helpers
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.bank.errors import (
    InvalidOpenBankingRequestError,
    OpenBankingConflictError,
)
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankOnboarding,
    BankPaymentInstruction,
    BankPaymentKind,
    OpenBankingProviderCode,
)
from myntos.domain.identity.models import (
    AgentKey,
    CompanyMembership,
    OrganizationRole,
    UserSession,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import BankAccountNotFoundError, CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.integrations import open_banking, ztl, ztl_service
from myntos.integrations.ztl import (
    PsuContext,
    ZtlApprovalResult,
    ZtlErrorDetail,
    ZtlScaChallenge,
)
from myntos.integrations.ztl_service import booking as ztl_booking
from myntos.integrations.ztl_service import gating as ztl_gating
from tests.conftest import TEST_ORIGIN, register, write
from tests.test_agent_psd2_gate import _issue_agent_with_id
from tests.test_ztl_psd2 import (
    BROWSER_UA,
    CREDITOR_NO,
    ORGNR_A,
    FakeZtlServer,
    _create_company,
    _setup_ready_account,
    fake_ztl,
)

__all__ = ["fake_ztl"]

OVERFLOW_INT32 = 2_147_483_648


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    return cast(async_sessionmaker[AsyncSession], app.dependency_overrides[get_import_sessions]())


class _ForbiddenDb:
    """Stub AsyncSession that fails the test if an out-of-range int32 hits SQL."""

    async def scalar(self, *_args: object, **_kwargs: object) -> object:
        raise AssertionError("DB query must not run for out-of-range PostgreSQL int32 IDs")


# --- 1. psd2_gate.py & ZTL route/schema PostgreSQL int32 bounds -----------------


@pytest.mark.asyncio
async def test_psd2_gate_rejects_out_of_int32_bounds_without_querying_db() -> None:
    db = cast(AsyncSession, _ForbiddenDb())
    for bad_id in (0, -1, -999, OVERFLOW_INT32, 99_999_999_999_999, str(OVERFLOW_INT32), "+0"):
        assert await psd2_gate.statement_is_psd2(db, 1, bad_id) is False
        assert await psd2_gate.line_is_psd2(db, 1, bad_id) is False
    for bad_cid in (0, -5, OVERFLOW_INT32):
        assert await psd2_gate.company_has_psd2_statements(db, bad_cid) is False
        assert await psd2_gate.statement_is_psd2(db, bad_cid, 1) is False
        assert await psd2_gate.line_is_psd2(db, bad_cid, 1) is False


def test_ztl_routes_and_schemas_enforce_pg_int32_bounds(
    client: TestClient, fake_ztl: FakeZtlServer
) -> None:
    del fake_ztl
    company, _ = _create_company(client, name="INT32 AS", orgnr=ORGNR_A)
    cid = int(company["id"])
    headers = {"User-Agent": BROWSER_UA}

    for path in (
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke/{OVERFLOW_INT32}",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{OVERFLOW_INT32}/saldo",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{OVERFLOW_INT32}",
    ):
        resp = client.get(path, headers=headers)
        assert resp.status_code == 422, f"{path} -> {resp.status_code}: {resp.text}"

    approve_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/godkjenn",
        json={
            "instruction_ids": [OVERFLOW_INT32],
            "callback_url": "https://myntos.no/betalinger/",
        },
        headers=headers,
    )
    assert approve_resp.status_code == 422

    supp_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"supplier_invoice_ids": [OVERFLOW_INT32]},
        headers=headers,
    )
    assert supp_resp.status_code == 422


# --- 2. Decimal NaN / -Infinity / huge-exponent guards --------------------------


def test_decimal_overflow_nan_inf_guards_prevent_500(
    client: TestClient, fake_ztl: FakeZtlServer
) -> None:
    del fake_ztl
    company, _ = _create_company(client, name="Decimal Guard AS", orgnr=ORGNR_A)
    cid = int(company["id"])
    headers = {"User-Agent": BROWSER_UA}

    for bad_amount in ("-Infinity", "Infinity", "NaN", "-1e50", "1e50"):
        resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
            json={"supplier_invoice_ids": [1], "amounts": {"1": bad_amount}},
            headers=headers,
        )
        assert resp.status_code == 422, f"amounts={bad_amount} -> {resp.status_code}"

    # Direct service-level Decimal guards (open_banking + booking FX overflow).
    for bad_dec in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity"), Decimal("1e50")):
        with pytest.raises(InvalidOpenBankingRequestError):
            open_banking.provider_transaction_to_parsed_entry(
                open_banking.ProviderTransaction(
                    booking_date=date(2026, 5, 1),
                    value_date=date(2026, 5, 1),
                    amount=bad_dec,
                    direction=CashFlowDirection.UT,
                    currency="NOK",
                )
            )

    extreme_instr = BankPaymentInstruction(
        company_id=cid,
        provider=OpenBankingProviderCode.ZTL.value,
        kind=BankPaymentKind.CROSS_BORDER.value,
        end_to_end_id="E2E-EXTREME",
        source_account="12345678903",
        source_currency="NOK",
        creditor_name="Foreign Supplier",
        creditor_account="DE89370400440532013000",
        creditor_country="DE",
        amount=Decimal("99999999999.99"),
        currency="EUR",
        due_date=date(2026, 5, 15),
        remittance_type="cross_border",
        exchange_rate="1e15",
        status="Completed",
    )
    with pytest.raises(InvalidOpenBankingRequestError):
        ztl_booking._resolve_bank_nok_amount(extreme_instr)


# --- 3. NUL (\x00) and C0 control-byte guards & PSU header ASCII ----------------


def test_nul_and_control_bytes_rejected_across_schemas_email_entry_details_and_webhooks(
    client: TestClient, fake_ztl: FakeZtlServer
) -> None:
    del fake_ztl
    company, _ = _create_company(client, name="Nul Guard AS", orgnr=ORGNR_A)
    cid = int(company["id"])
    headers = {"User-Agent": BROWSER_UA}

    # Pydantic schemas reject NUL and C0 control characters.
    fee_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/gebyravtale",
        json={
            "accepted": True,
            "terms_version": ztl_service.PSD2_FEE_TERMS_VERSION,
            "billing_email": "billing\x00@example.com",
        },
        headers=headers,
    )
    assert fee_resp.status_code == 422

    tax_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/skattekrav",
        json={
            "creditor_account": CREDITOR_NO,
            "amount": "100.00",
            "due_date": "2026-06-01",
            "creditor_name": "Skatte\x00etaten",
        },
        headers=headers,
    )
    assert tax_resp.status_code == 422

    # Service-level billing email validator rejects NUL/C0 directly.
    with pytest.raises(InvalidOpenBankingRequestError):
        ztl_gating._normalise_billing_email("billing\x00@example.com")
    with pytest.raises(InvalidOpenBankingRequestError):
        ztl_gating._normalise_billing_email("billing\x07@example.com")

    # PSU header sanitization strips non-ASCII and control bytes.
    assert ztl_api_helpers._sanitise_psu_header("Mozilla/5.0 🚀\r\nX-Evil: 1") == (
        "Mozilla/5.0 X-Evil: 1"
    )

    # Entry details service rejects NUL bytes before hitting SQL.
    async def _check_entry_and_webhook() -> None:
        async with _sessions(client)() as db:
            co = await db.scalar(select(Company).where(Company.id == cid))
            assert co is not None
            with pytest.raises(InvalidOpenBankingRequestError):
                await ztl_service.get_stored_connected_account_entry_details(
                    db,
                    company=co,
                    connected_account_id=1,
                    transaction_id="tx-\x00-bad",
                )
            with pytest.raises(InvalidOpenBankingRequestError):
                await ztl_service.fetch_connected_account_entry_details(
                    db,
                    company=co,
                    connected_account_id=1,
                    transaction_id="tx-\x07-bad",
                )
            res = await ztl_service.process_ztl_webhook_event(
                db,
                payload={
                    "id": "evt-\x00-1",
                    "type": "PAYMENT_STATUS_CHANGED",
                    "occurredAt": "2026-05-13T10:00:00Z",
                    "data": {
                        "paymentId": "pay-\x00-missing",
                        "status": "Completed\x00",
                        "statusReason": "OK\x00",
                        "statusReasonText": "Done\x00",
                    },
                },
                delivery_id="del-\x00-1",
            )
            assert res.duplicate is False
            assert res.event_type == "PAYMENT_STATUS_CHANGED"
            await db.commit()

    asyncio.run(_check_entry_and_webhook())


# --- 4. Post-I/O live authorization re-verification (TOCTOU closed) -------------


def test_session_revoked_mid_io_blocks_live_payment_initiation_before_ztl(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company, _ = _create_company(client, name="Revoked Pay AS", orgnr=ORGNR_A)
    cid = int(company["id"])
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)

    sessions = _sessions(client)
    orig_get_balance = ztl.ZTL_CLIENT.get_account_balance

    async def _revoke_session_during_balance_io(*args: Any, **kwargs: Any) -> Any:
        result = await orig_get_balance(*args, **kwargs)
        async with sessions() as bg_db:
            await bg_db.execute(
                update(UserSession).values(revoked_at=utc_now() - timedelta(seconds=1))
            )
            await bg_db.commit()
        return result

    monkeypatch.setattr(ztl.ZTL_CLIENT, "get_account_balance", _revoke_session_during_balance_io)
    payment_posts_before = sum(
        1
        for method, path, _ in fake_ztl.recorded_requests
        if method == "POST" and "/payments" in path
    )

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger",
        json={
            "connected_account_id": acct_id,
            "items": [
                {
                    "creditor_name": "Leverandør AS",
                    "creditor_account": CREDITOR_NO,
                    "amount": "250.00",
                    "due_date": (date.today() + timedelta(days=2)).isoformat(),
                    "message": "Faktura 100",
                }
            ],
        },
        headers={"User-Agent": BROWSER_UA},
    )
    assert resp.status_code == 401, resp.text
    payment_posts_after = sum(
        1
        for method, path, _ in fake_ztl.recorded_requests
        if method == "POST" and "/payments" in path
    )
    assert payment_posts_after == payment_posts_before


def test_company_closed_mid_io_blocks_ais_sync_persistence(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company, _ = _create_company(client, name="Closing Sync AS", orgnr=ORGNR_A)
    cid = int(company["id"])
    _, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)

    sessions = _sessions(client)
    orig_entries = ztl.ZTL_CLIENT.get_account_entries

    async def _close_company_during_entries_io(*args: Any, **kwargs: Any) -> Any:
        result = await orig_entries(*args, **kwargs)
        async with sessions() as bg_db:
            await bg_db.execute(
                update(Company).where(Company.id == cid).values(closed_at=utc_now())
            )
            await bg_db.commit()
        return result

    monkeypatch.setattr(ztl.ZTL_CLIENT, "get_account_entries", _close_company_during_entries_io)
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={},
        headers={"User-Agent": BROWSER_UA},
    )
    assert resp.status_code == 404, resp.text


def test_role_demotion_and_agent_psd2_revoke_mid_io_block_consent_and_balance_refresh(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company, _ = _create_company(client, name="Demote Guard AS", orgnr=ORGNR_A)
    cid = int(company["id"])
    consent_id, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    sessions = _sessions(client)

    # 1. Agent key has psd2_read_allowed toggled OFF mid-I/O on balance refresh -> 403.
    key_id, auth_headers = _issue_agent_with_id(client, cid, scopes=("read", "write"))

    async def _enable_psd2_and_clear_cooldown() -> None:
        async with sessions() as bg_db:
            await bg_db.execute(
                update(AgentKey).where(AgentKey.id == key_id).values(psd2_read_allowed=True)
            )
            await bg_db.execute(
                update(BankConnectedAccount)
                .where(BankConnectedAccount.id == acct_id)
                .values(balance_fetched_at=None)
            )
            await bg_db.commit()

    asyncio.run(_enable_psd2_and_clear_cooldown())

    orig_balance = ztl.ZTL_CLIENT.get_account_balance

    async def _disable_psd2_during_balance_io(*args: Any, **kwargs: Any) -> Any:
        result = await orig_balance(*args, **kwargs)
        async with sessions() as bg_db:
            await bg_db.execute(
                update(AgentKey).where(AgentKey.id == key_id).values(psd2_read_allowed=False)
            )
            await bg_db.commit()
        return result

    monkeypatch.setattr(ztl.ZTL_CLIENT, "get_account_balance", _disable_psd2_during_balance_io)
    bal_resp = client.post(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{acct_id}/saldo/oppdater",
        headers={**auth_headers, "Origin": TEST_ORIGIN, "User-Agent": BROWSER_UA},
    )
    assert bal_resp.status_code == 403, bal_resp.text

    # 2. Human demoted from owner to viewer mid-I/O during refresh_consent_status's
    #    list_accounts call -> 403 (must NOT be swallowed by refresh_consent_status!).
    orig_list_accounts = ztl.ZTL_CLIENT.list_accounts

    async def _demote_user_during_list_accounts(*args: Any, **kwargs: Any) -> Any:
        result = await orig_list_accounts(*args, **kwargs)
        async with sessions() as bg_db:
            await bg_db.execute(
                update(CompanyMembership)
                .where(CompanyMembership.company_id == cid)
                .values(role=OrganizationRole.VIEWER)
            )
            await bg_db.commit()
        return result

    monkeypatch.setattr(ztl.ZTL_CLIENT, "list_accounts", _demote_user_during_list_accounts)
    consent_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke/{consent_id}/oppdater",
        headers={"User-Agent": BROWSER_UA},
    )
    assert consent_resp.status_code == 403, consent_resp.text


# --- 5. Cross-tenant orgnr claim race in ais_only onboarding --------------------


def test_ais_only_onboarding_rechecks_cross_tenant_orgnr_claim_after_io(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del fake_ztl
    company_a, _ = _create_company(client, name="Tenant A AS", orgnr=ORGNR_A)
    write(client, "POST", "/api/v1/auth/logout")
    sess_b = register(client, email="tenant-b@example.no", full_name="Tenant B")
    company_b, _ = _create_company(client, name="Tenant B AS", orgnr=ORGNR_A, session=sess_b)
    cid_a = int(company_a["id"])
    cid_b = int(company_b["id"])
    sessions = _sessions(client)

    async def _run_race() -> None:
        async def _racing_register(*, country_code: str, organization_number: str) -> str:
            # Tenant A wins the DB insert while Tenant B's ZTL HTTP call is in flight.
            async with sessions() as bg_db:
                now = utc_now()
                bg_db.add(
                    BankOnboarding(
                        company_id=cid_a,
                        provider=OpenBankingProviderCode.ZTL.value,
                        ais_only=True,
                        country_code=country_code,
                        organization_number=organization_number,
                        status="Accepted",
                        signers_json=[],
                        created_at=now,
                        updated_at=now,
                    )
                )
                await bg_db.commit()
            err = OpenBankingConflictError("Selskapet er allerede onboardet hos ZTL.")
            err.ztl_detail = ZtlErrorDetail(  # type: ignore[attr-defined]
                http_status=409,
                failure_code="COMPANY_ALREADY_EXISTS",
                ztl_request_id="req-race",
                message="Company already exists",
            )
            raise err

        monkeypatch.setattr(ztl.ZTL_CLIENT, "register_company_ais_only", _racing_register)
        async with sessions() as db:
            co_b = await db.scalar(select(Company).where(Company.id == cid_b))
            assert co_b is not None
            with pytest.raises(OpenBankingConflictError):
                await ztl_service.start_or_resume_onboarding(
                    db,
                    company=co_b,
                    ais_only=True,
                    country_code="NO",
                )

    asyncio.run(_run_race())


# --- 6. Approval writeback must never clobber concurrently terminal rows --------


def test_approve_payment_instructions_refuses_clobber_when_cancelled_mid_io(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company, _ = _create_company(client, name="Approve Race AS", orgnr=ORGNR_A)
    cid = int(company["id"])
    consent_id, acct_id = _setup_ready_account(client, fake_ztl, company_id=cid)
    sessions = _sessions(client)

    async def _run_race() -> None:
        async with sessions() as db:
            now = utc_now()
            instr = BankPaymentInstruction(
                company_id=cid,
                provider=OpenBankingProviderCode.ZTL.value,
                kind=BankPaymentKind.DOMESTIC.value,
                consent_id=consent_id,
                connected_account_id=acct_id,
                external_payment_id="ztl-pay-race-1",
                end_to_end_id="E2E-RACE-1",
                source_account="12345678903",
                source_currency="NOK",
                creditor_name="Leverandør AS",
                creditor_account=CREDITOR_NO,
                creditor_country="NO",
                amount=Decimal("500.00"),
                currency="NOK",
                due_date=date.today() + timedelta(days=2),
                remittance_type="message",
                message="Test",
                purpose_code="SUPP",
                status="Unsigned",
                created_at=now,
                updated_at=now,
            )
            db.add(instr)
            await db.commit()
            instr_id = instr.id

        async def _cancel_mid_approval(**_kwargs: Any) -> ZtlApprovalResult:
            async with sessions() as bg_db:
                await bg_db.execute(
                    update(BankPaymentInstruction)
                    .where(BankPaymentInstruction.id == instr_id)
                    .values(status="Cancelled", status_reason="CancelledInNettbank")
                )
                await bg_db.commit()
            return ZtlApprovalResult(
                approval_id="appr-race-1",
                status="STARTED",
                sca=ZtlScaChallenge(sca_type="redirect", url="https://bankid.example.no/sign"),
                ztl_request_id="req-appr-race",
            )

        monkeypatch.setattr(ztl.ZTL_CLIENT, "approve_payments", _cancel_mid_approval)

        async with sessions() as db:
            co = await db.scalar(select(Company).where(Company.id == cid))
            assert co is not None
            with pytest.raises(OpenBankingConflictError):
                await ztl_service.approve_payment_instructions(
                    db,
                    company=co,
                    instruction_ids=[instr_id],
                    callback_url="https://myntos.no/betalinger/",
                    psu=PsuContext(ip_address="127.0.0.1", user_agent=BROWSER_UA),
                )
            await db.rollback()

        async with sessions() as db:
            reloaded = await db.scalar(
                select(BankPaymentInstruction).where(BankPaymentInstruction.id == instr_id)
            )
            assert reloaded is not None
            assert reloaded.status == "Cancelled"
            assert reloaded.external_approval_id is None
            assert reloaded.approval_status is None

    asyncio.run(_run_race())


# --- 7. Consent initiation post-IO TOCTOU & domain-level bank_account_id int32 --


def test_consent_creation_checks_bank_account_id_int32_and_post_io_live_auth(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company, sess = _create_company(client, name="Consent Guard AS", orgnr=ORGNR_A)
    cid = int(company["id"])
    uid = int(sess["user"]["id"])
    sessions = _sessions(client)

    # 1. Domain-level int32 check on bank_account_id blocks out-of-range values before SQL.
    async def _check_int32_and_post_io() -> None:
        async with sessions() as db:
            co = await db.scalar(select(Company).where(Company.id == cid))
            assert co is not None
            for bad_ba_id in (0, -5, OVERFLOW_INT32):
                with pytest.raises(BankAccountNotFoundError):
                    await ztl_service.create_ztl_consent(
                        db,
                        company=co,
                        bic="DNBANOKK",
                        bank_user_id="TX12345",
                        redirect_uri="https://myntos.no/betalinger/",
                        psu=PsuContext(ip_address="127.0.0.1", user_agent=BROWSER_UA),
                        bank_account_id=bad_ba_id,
                        user_id=uid,
                    )
                with pytest.raises(BankAccountNotFoundError):
                    await open_banking.initiate_company_consent(
                        db,
                        company=co,
                        provider_code="aritma",
                        redirect_uri="https://myntos.no/betalinger/",
                        bank_account_id=bad_ba_id,
                        user_id=uid,
                    )

        # 2. Closing the company mid-I/O during client.create_consent blocks persisting BankConsent
        #    even when called without an explicit route-level post_io_verify callback.
        orig_create_consent = ztl.ZTL_CLIENT.create_consent

        async def _close_company_during_consent(*args: Any, **kwargs: Any) -> Any:
            res = await orig_create_consent(*args, **kwargs)
            async with sessions() as bg_db:
                await bg_db.execute(
                    update(Company).where(Company.id == cid).values(closed_at=utc_now())
                )
                await bg_db.commit()
            return res

        monkeypatch.setattr(ztl.ZTL_CLIENT, "create_consent", _close_company_during_consent)
        async with sessions() as db:
            co = await db.scalar(select(Company).where(Company.id == cid))
            assert co is not None
            with pytest.raises(CompanyNotFoundError):
                await ztl_service.create_ztl_consent(
                    db,
                    company=co,
                    bic="DNBANOKK",
                    bank_user_id="TX12345",
                    redirect_uri="https://myntos.no/betalinger/",
                    psu=PsuContext(ip_address="127.0.0.1", user_agent=BROWSER_UA),
                    user_id=uid,
                )
            await db.rollback()

    asyncio.run(_check_int32_and_post_io())
