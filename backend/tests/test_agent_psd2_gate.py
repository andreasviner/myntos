"""End-to-end tests for the external-AI PSD2 approval gate and invite-warning preference.

Covers:
1. Direct PSD2 routes hold with 202 ``approval_pending`` (``is_psd2=True``) by default
   even on keys holding ``read``, ``write``, or ``post`` in ``scopes``.
2. Single approval (``allow_psd2_future=False``) replays once and returns the PSD2 data
   while leaving ``psd2_read_allowed=False`` so the next request waits again.
3. Future approval (``allow_psd2_future=True``) atomically sets ``psd2_read_allowed=True``
   on the key so subsequent PSD2 requests return 200 directly.
4. Human-only ``PUT /api/v1/companies/{company_id}/agent-keys/{key_id}/psd2`` disables
   ongoing PSD2 access (owner or ``member:manage``) and immediately re-engages 202 holds;
   enabling is restricted to the key's owner on a live key; agent keys get 403
   ``not_for_agent_keys``.
5. ``allow_psd2_future=True`` is rejected on non-PSD2 approvals and on ``key_send``
   (``POST .../bankkobling/samtykke``), and ``key_send`` still waits even when
   ``psd2_read_allowed=True``.
6. Indirect PSD2 protection:
   - Companies with ``ztl-v2`` synced statements hold ``GET .../bank/kontoutskrifter``,
     ``GET .../bank/linjer``, ``GET .../bank/regler/forslag``, and
     ``GET .../bank/kontoutskrifter/{id}/fil`` with 202 ``is_psd2=True`` while companies
     with only manual ``camt.053`` statements pass directly with 200.
   - ``GET .../likviditet?bruk_banksaldo=true`` and ``/likviditet/csv?bruk_banksaldo=true``
     hold with 202 ``is_psd2=True``.
   - ``GET .../likviditet``, ``GET .../betalinger/kontoavstemming``, and
     ``GET .../avstemming`` (+ ``dokumentasjon.zip``) strip PSD2 balances, accounts,
     synced statements, and ``psd2-bankstatus.csv`` for unapproved agent keys, while
     preserving full PSD2 visibility for humans and PSD2-allowed keys.
7. Structural zero-books wall for ``ansatt`` (employee) keys is preserved (immediate 403
   ``permission_denied``, never 202).
8. Account preference ``hide_agent_invite_warning`` persists across ``PATCH
   /api/v1/account/preferences`` and ``GET /api/v1/auth/me`` without clobbering
   ``preferred_language``, and NEVER bypasses the PSD2 approval gate.
"""

from __future__ import annotations

import asyncio
import io
import zipfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    OpenBankingProviderCode,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import CompanyBankAccount
from tests.conftest import PASSWORD, agent_header, agent_tokens, join_company, register, write
from tests.test_bank_api import ACCOUNT, YEAR

FIXTURES_BANK = Path(__file__).parent / "fixtures" / "bank"
CAMT_MARCH = (FIXTURES_BANK / "camt053_v02_mars.xml").read_bytes()
ORGNR = "910000004"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _create_company(
    client: TestClient, *, email: str = "psd2-gate@example.no"
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email)
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": ORGNR,
            "name": "Bankvakt AS",
            "first_financial_year": YEAR,
            "vat_registered": True,
            "bank_account": ACCOUNT,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json(), session


def _seed_psd2_data(client: TestClient, *, company_id: int) -> dict[str, int]:
    async def _run() -> dict[str, int]:
        async with _sessions(client)() as db:
            from sqlalchemy import select

            ba = await db.scalar(
                select(CompanyBankAccount).where(CompanyBankAccount.company_id == company_id)
            )
            assert ba is not None

            now = utc_now()
            onb = BankOnboarding(
                company_id=company_id,
                provider=OpenBankingProviderCode.ZTL.value,
                country_code="NO",
                organization_number=ORGNR,
                external_onboarding_id=f"onb-gate-{company_id}",
                status="Accepted",
            )
            db.add(onb)
            await db.flush()

            consent = BankConsent(
                company_id=company_id,
                bank_account_id=ba.id,
                provider=OpenBankingProviderCode.ZTL.value,
                bic="DNBANOKK",
                bank_name="DNB",
                usage="BUSINESS",
                external_consent_id=f"cons-gate-{company_id}",
                status=BankConsentStatus.AKTIV.value,
                valid_days=90,
                granted_at=now - timedelta(days=1),
                expires_at=now + timedelta(days=89),
                last_synced_at=now,
            )
            db.add(consent)
            await db.flush()

            acct = BankConnectedAccount(
                company_id=company_id,
                consent_id=consent.id,
                company_bank_account_id=ba.id,
                provider=OpenBankingProviderCode.ZTL.value,
                external_account_id=f"ext-acct-{company_id}",
                name="Driftskonto DNB",
                bic="DNBANOKK",
                bban=ACCOUNT,
                currency="NOK",
                booked_balance=Decimal("54321.50"),
                available_balance=Decimal("51000.00"),
                balance_currency="NOK",
                balance_fetched_at=now,
                last_synced_at=now,
            )
            db.add(acct)
            await db.flush()
            await db.commit()
            return {"consent_id": consent.id, "account_id": acct.id}

    return asyncio.run(_run())


def _seed_ztl_statement(client: TestClient, *, company_id: int) -> int:
    async def _run() -> int:
        async with _sessions(client)() as db:
            from sqlalchemy import select

            ba = await db.scalar(
                select(CompanyBankAccount).where(CompanyBankAccount.company_id == company_id)
            )
            assert ba is not None

            now = utc_now()
            stmt_file = BankStatementFile(
                company_id=company_id,
                filename="ztl-sync-2026-03.json",
                content_type="application/json",
                byte_size=2,
                sha256="a" * 64,
                storage_key=f"test/ztl-sync-{company_id}-{now.timestamp()}.json",
                camt_version="ztl-v2",
            )
            db.add(stmt_file)
            await db.flush()
            stmt = BankStatement(
                company_id=company_id,
                file_id=stmt_file.id,
                bank_account_id=ba.id,
                statement_ref=f"ztl-stmt-{company_id}",
                from_date=date(YEAR, 3, 1),
                to_date=date(YEAR, 3, 15),
                opening_balance=Decimal("40000.00"),
                closing_balance=Decimal("54321.50"),
                lines_new=1,
                lines_known=0,
            )
            db.add(stmt)
            await db.flush()
            db.add(
                BankStatementLine(
                    company_id=company_id,
                    statement_id=stmt.id,
                    bank_account_id=ba.id,
                    dedup_key=f"ztl-dedup-{company_id}-1",
                    booking_date=date(YEAR, 3, 10),
                    value_date=date(YEAR, 3, 10),
                    direction=CashFlowDirection.INN,
                    amount=Decimal("14321.50"),
                    counterparty_name="Hemmelig Bankkunde AS",
                    remittance="PSD2 bankinnbetaling",
                    bank_reference="ztl-ref-1",
                )
            )
            await db.commit()
            return stmt.id

    return asyncio.run(_run())


def _issue_agent_with_id(
    client: TestClient,
    company_id: int,
    *,
    scopes: tuple[str, ...] = ("read", "write", "post"),
    approval_scopes: tuple[str, ...] = (),
    name: str = "Ekstern KI",
) -> tuple[int, dict[str, str]]:
    switched = write(
        client, "PUT", f"/api/v1/companies/{company_id}/agent-access", json={"enabled": True}
    )
    assert switched.status_code == 200, switched.text
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": name, "scopes": list(scopes), "approval_scopes": list(approval_scopes)},
    )
    assert made.status_code == 201, made.text
    key_id = int(made.json()["key"]["id"])
    tokens = agent_tokens(client, made.json()["connection_key"])
    return key_id, {"Authorization": f"Bearer {tokens['access_token']}"}


def test_direct_psd2_gate_single_approval_future_opt_in_and_disable(client: TestClient) -> None:
    company, _ = _create_company(client)
    cid = company["id"]
    ids = _seed_psd2_data(client, company_id=cid)
    key_id, headers = _issue_agent_with_id(client, cid, scopes=("read", "write", "post"))

    # Default agent state reports psd2_read_allowed=False.
    me = client.get("/api/v1/agent/me", headers=headers)
    assert me.status_code == 200, me.text
    assert me.json()["psd2_read_allowed"] is False

    # Direct PSD2 routes wait on /godkjenning/ by default with is_psd2=True.
    oversikt_url = f"/api/v1/companies/{cid}/betalinger/bankkobling/oversikt"
    held = client.get(oversikt_url, headers=headers)
    assert held.status_code == 202, held.text
    assert held.json()["code"] == "approval_pending"
    approval_id = held.json()["approval_id"]

    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}")
    assert card.status_code == 200, card.text
    assert card.json()["is_psd2"] is True
    assert card.json()["key_psd2_read_allowed"] is False
    assert card.json()["sends_out"] is False

    # Approving once (allow_psd2_future=False) replays and returns PSD2 data ONCE.
    approved_once = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": [], "allow_psd2_future": False},
    )
    assert approved_once.status_code == 200, approved_once.text
    assert approved_once.json()["status"] == "done"
    assert approved_once.json()["key_psd2_read_allowed"] is False
    assert approved_once.json()["result"]["total_booked_nok"] == "54321.50"

    # Next call STILL holds with 202 because ongoing access was not granted.
    held_again = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer",
        headers=headers,
    )
    assert held_again.status_code == 202, held_again.text
    approval_id_2 = held_again.json()["approval_id"]

    # Approving with allow_psd2_future=True grants ongoing direct PSD2 access.
    approved_future = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id_2}/godkjenn",
        json={"files": [], "allow_psd2_future": True},
    )
    assert approved_future.status_code == 200, approved_future.text
    assert approved_future.json()["status"] == "done"
    assert approved_future.json()["key_psd2_read_allowed"] is True
    assert len(approved_future.json()["result"]) == 1

    me_after = client.get("/api/v1/agent/me", headers=headers)
    assert me_after.status_code == 200
    assert me_after.json()["psd2_read_allowed"] is True

    # Subsequent PSD2 calls now succeed directly with 200.
    direct = client.get(oversikt_url, headers=headers)
    assert direct.status_code == 200, direct.text
    assert direct.json()["total_booked_nok"] == "54321.50"

    # Target descriptions populate cleanly on consent and connected account paths.
    # Disable ongoing PSD2 access first so the next call holds and shows target info.
    off = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
        json={"allowed": False},
    )
    assert off.status_code == 200, off.text
    assert off.json()["psd2_read_allowed"] is False

    # Immediately held again after turning off bank access.
    held_consent = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke/{ids['consent_id']}?oppdater=false",
        headers=headers,
    )
    assert held_consent.status_code == 202, held_consent.text
    consent_card = client.get(
        f"/api/v1/companies/{cid}/godkjenninger/{held_consent.json()['approval_id']}"
    )
    assert consent_card.status_code == 200
    assert any("DNB" in line for line in consent_card.json()["target"])

    # Agent key cannot toggle its own PSD2 flag (closed to agent keys).
    agent_toggle = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
        json={"allowed": True},
        headers=headers,
    )
    assert agent_toggle.status_code == 403
    assert agent_toggle.json()["code"] == "not_for_agent_keys"


def test_psd2_toggle_permissions_and_stopped_key_reset(client: TestClient) -> None:
    company, _ = _create_company(client, email="owner-psd2@example.no")
    cid = company["id"]
    _seed_psd2_data(client, company_id=cid)
    key_id, headers = _issue_agent_with_id(client, cid, scopes=("read",))

    # Enable via owner.
    on = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
        json={"allowed": True},
    )
    assert on.status_code == 200, on.text
    assert on.json()["psd2_read_allowed"] is True

    # Colleague with admin (member:manage) can disable, but cannot enable another's key.
    join_company(client, cid, email="admin-psd2@example.no", role="admin")
    admin_disable = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
        json={"allowed": False},
    )
    assert admin_disable.status_code == 200, admin_disable.text
    assert admin_disable.json()["psd2_read_allowed"] is False

    admin_enable = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
        json={"allowed": True},
    )
    assert admin_enable.status_code == 403, admin_enable.text
    assert admin_enable.json()["code"] == "not_your_agent"

    # Non-manager colleague cannot see or modify someone else's key (404).
    join_company(client, cid, email="member-psd2@example.no", role="member")
    member_try = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
        json={"allowed": False},
    )
    assert member_try.status_code == 404, member_try.text

    # Re-login as owner, enable PSD2, then stop the key and verify psd2_read_allowed resets.
    login = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "owner-psd2@example.no", "password": PASSWORD},
    )
    assert login.status_code == 200, login.text
    re_on = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
        json={"allowed": True},
    )
    assert re_on.status_code == 200

    stopped = write(client, "DELETE", f"/api/v1/companies/{cid}/agent-keys/{key_id}")
    assert stopped.status_code == 204
    listed = client.get(f"/api/v1/companies/{cid}/agent-keys").json()
    row = next(item for item in listed if item["id"] == key_id)
    assert row["state"] == "stopped"
    assert row["psd2_read_allowed"] is False

    # Cannot re-enable PSD2 on a stopped key.
    dead_enable = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
        json={"allowed": True},
    )
    assert dead_enable.status_code == 400
    assert dead_enable.json()["code"] == "agent_key_stopped"

    # Stopped key is still rejected on API calls.
    assert (
        client.get(
            f"/api/v1/companies/{cid}/betalinger/bankkobling/oversikt",
            headers=headers,
        ).status_code
        == 401
    )


def test_allow_psd2_future_rejected_on_non_psd2_and_key_send_still_waits(
    client: TestClient,
) -> None:
    company, _ = _create_company(client, email="send-psd2@example.no")
    cid = company["id"]

    # 1. Non-PSD2 approval refuses allow_psd2_future=True.
    ask_hdr = agent_header(client, cid, scopes=("read",), approval_scopes=("write",))
    held_party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Testkunde AS"},
        headers=ask_hdr,
    )
    assert held_party.status_code == 202, held_party.text
    party_approval_id = held_party.json()["approval_id"]
    bad_approve = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{party_approval_id}/godkjenn",
        json={"files": [], "allow_psd2_future": True},
    )
    assert bad_approve.status_code == 422, bad_approve.text
    assert bad_approve.json()["code"] == "invalid_agent_scope"

    # 2. key_send (POST .../bankkobling/samtykke) ALWAYS waits even if psd2_read_allowed=True,
    #    and refuses allow_psd2_future=True.
    psd2_hdr = agent_header(client, cid, scopes=("read", "write", "post"), psd2_read_allowed=True)
    held_consent = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke",
        json={"provider": "ztl", "redirect_uri": "https://myntos.no/betalinger/"},
        headers=psd2_hdr,
    )
    assert held_consent.status_code == 202, held_consent.text
    consent_approval_id = held_consent.json()["approval_id"]
    consent_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{consent_approval_id}").json()
    assert consent_card["is_psd2"] is True
    assert consent_card["sends_out"] is True

    bad_send_future = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{consent_approval_id}/godkjenn",
        json={"files": [], "allow_psd2_future": True},
    )
    assert bad_send_future.status_code == 422, bad_send_future.text
    assert bad_send_future.json()["code"] == "invalid_agent_scope"


def test_indirect_psd2_channels_gated_or_redacted_while_manual_camt_passes(
    client: TestClient,
) -> None:
    company, _ = _create_company(client, email="indirect-psd2@example.no")
    cid = company["id"]

    # Step A: Import a manual camt.053 statement ONLY (no ztl-v2 statements yet).
    uploaded = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": ("camt053_mars.xml", CAMT_MARCH, "application/xml")},
    )
    assert uploaded.status_code == 201, uploaded.text

    # Seed connected PSD2 account (without ztl-v2 statements yet).
    _seed_psd2_data(client, company_id=cid)
    key_id, headers = _issue_agent_with_id(client, cid, scopes=("read",))

    # Manual camt.053 bank routes return 200 directly, with PSD2 overlay fields omitted.
    stmts = client.get(f"/api/v1/companies/{cid}/bank/kontoutskrifter", headers=headers)
    assert stmts.status_code == 200, stmts.text
    lines = client.get(f"/api/v1/companies/{cid}/bank/linjer", headers=headers)
    assert lines.status_code == 200, lines.text
    assert all(item["connected_account_id"] is None for item in lines.json())
    assert all(item["psd2_payment"] is None for item in lines.json())

    # Indirect reports strip PSD2 live fields for an unapproved agent key...
    ka_agent = client.get(f"/api/v1/companies/{cid}/betalinger/kontoavstemming", headers=headers)
    assert ka_agent.status_code == 200, ka_agent.text
    assert all(row["psd2_booked_balance"] is None for row in ka_agent.json())
    assert all(row["connected_account_id"] is None for row in ka_agent.json())

    lik_agent = client.get(f"/api/v1/companies/{cid}/likviditet", headers=headers)
    assert lik_agent.status_code == 200, lik_agent.text
    assert lik_agent.json()["live_bank_accounts"] == []
    assert lik_agent.json()["live_booked_total"] is None

    avs_agent = client.get(f"/api/v1/companies/{cid}/avstemming?aar={YEAR}", headers=headers)
    assert avs_agent.status_code == 200, avs_agent.text
    assert avs_agent.json()["bank"]["psd2_connected_count"] == 0
    assert avs_agent.json()["bank"]["psd2_accounts"] == []

    zip_agent = client.get(
        f"/api/v1/companies/{cid}/avstemming/dokumentasjon.zip?aar={YEAR}", headers=headers
    )
    assert zip_agent.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_agent.content)) as zf:
        assert "psd2-bankstatus.csv" not in zf.namelist()

    # ...while likviditet?bruk_banksaldo=true and /csv?bruk_banksaldo=true hold with 202!
    lik_live_held = client.get(
        f"/api/v1/companies/{cid}/likviditet?bruk_banksaldo=true", headers=headers
    )
    assert lik_live_held.status_code == 202, lik_live_held.text
    lik_card = client.get(
        f"/api/v1/companies/{cid}/godkjenninger/{lik_live_held.json()['approval_id']}"
    ).json()
    assert lik_card["is_psd2"] is True

    lik_csv_held = client.get(
        f"/api/v1/companies/{cid}/likviditet/csv?bruk_banksaldo=true", headers=headers
    )
    assert lik_csv_held.status_code == 202, lik_csv_held.text

    # Humans still see full PSD2 data in all three reports.
    assert (
        client.get(f"/api/v1/companies/{cid}/likviditet").json()["live_booked_total"] == "54321.50"
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/avstemming?aar={YEAR}").json()["bank"][
            "psd2_connected_count"
        ]
        == 1
    )

    # Step B: Now add a PSD2-synced (ztl-v2) statement; bank listings & statement download hold 202!
    ztl_stmt_id = _seed_ztl_statement(client, company_id=cid)
    for url in (
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        f"/api/v1/companies/{cid}/bank/linjer",
        f"/api/v1/companies/{cid}/bank/regler/forslag",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter/{ztl_stmt_id}/fil",
    ):
        resp = client.get(url, headers=headers)
        assert resp.status_code == 202, f"{url} returned {resp.status_code}: {resp.text}"
        card = client.get(
            f"/api/v1/companies/{cid}/godkjenninger/{resp.json()['approval_id']}"
        ).json()
        assert card["is_psd2"] is True

    # Once ongoing PSD2 access is turned on, all bank & indirect routes include full PSD2 data.
    enabled = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
        json={"allowed": True},
    )
    assert enabled.status_code == 200
    assert client.get(f"/api/v1/companies/{cid}/bank/linjer", headers=headers).status_code == 200
    lik_ok = client.get(f"/api/v1/companies/{cid}/likviditet?bruk_banksaldo=true", headers=headers)
    assert lik_ok.status_code == 200
    assert lik_ok.json()["live_booked_total"] == "54321.50"
    avs_ok = client.get(f"/api/v1/companies/{cid}/avstemming?aar={YEAR}", headers=headers)
    assert avs_ok.status_code == 200
    assert avs_ok.json()["bank"]["psd2_connected_count"] == 1
    zip_ok = client.get(
        f"/api/v1/companies/{cid}/avstemming/dokumentasjon.zip?aar={YEAR}", headers=headers
    )
    assert zip_ok.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_ok.content)) as zf:
        assert "psd2-bankstatus.csv" in zf.namelist()


def test_employee_zero_books_wall_stays_403_on_psd2_routes(client: TestClient) -> None:
    company, _ = _create_company(client, email="owner-emp-psd2@example.no")
    cid = company["id"]
    switched = write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    assert switched.status_code == 200, switched.text
    join_company(client, cid, email="ansatt-psd2@example.no", role="ansatt")
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Ansatt KI", "scopes": ["read"]},
    )
    assert made.status_code == 201, made.text
    tokens = agent_tokens(client, made.json()["connection_key"])
    emp_headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    # Employee key must hit immediate 403 permission_denied, never 202 approval_pending.
    resp = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/oversikt",
        headers=emp_headers,
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "permission_denied"


def test_invite_warning_preference_persists_independently_of_psd2_gate(
    client: TestClient,
) -> None:
    company, _ = _create_company(client, email="prefs-psd2@example.no")
    cid = company["id"]
    _seed_psd2_data(client, company_id=cid)

    me0 = client.get("/api/v1/auth/me")
    assert me0.status_code == 200
    assert me0.json()["user"]["hide_agent_invite_warning"] is False
    assert me0.json()["user"]["preferred_language"] == "nb"

    # Toggle hide_agent_invite_warning without changing preferred_language.
    upd1 = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"hide_agent_invite_warning": True},
    )
    assert upd1.status_code == 200, upd1.text
    assert upd1.json() == {
        "preferred_language": "nb",
        "hide_agent_invite_warning": True,
        "hide_psd2_payment_fee_confirm": False,
        "mottak_direct_account": False,
        "favorite_nav_paths": [],
    }

    # Updating preferred_language later preserves hide_agent_invite_warning=True.
    upd2 = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"preferred_language": "en"},
    )
    assert upd2.status_code == 200, upd2.text
    assert upd2.json() == {
        "preferred_language": "en",
        "hide_agent_invite_warning": True,
        "hide_psd2_payment_fee_confirm": False,
        "mottak_direct_account": False,
        "favorite_nav_paths": [],
    }

    me1 = client.get("/api/v1/auth/me")
    assert me1.status_code == 200
    assert me1.json()["user"]["hide_agent_invite_warning"] is True
    assert me1.json()["user"]["preferred_language"] == "en"

    # Dismissing the Invite AI warning does NOT bypass PSD2 approval holding on /godkjenning/.
    headers = agent_header(client, cid, scopes=("read",))
    held = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/oversikt",
        headers=headers,
    )
    assert held.status_code == 202, held.text
    assert held.json()["code"] == "approval_pending"

    # Agent key cannot touch /account/preferences.
    refused = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"hide_agent_invite_warning": False},
        headers=headers,
    )
    assert refused.status_code == 403
    assert refused.json()["code"] == "not_for_agent_keys"


def test_psd2_gate_hardening_numeric_path_mutation_fee_and_fx_preflight(
    client: TestClient,
) -> None:
    """H-1 & M-1: Non-canonical int path params, mutating PSD2 bank-line ops, fee PII, FX."""
    company, _ = _create_company(client, email="hardened-psd2@example.no")
    cid = company["id"]
    _seed_psd2_data(client, company_id=cid)
    ztl_stmt_id = _seed_ztl_statement(client, company_id=cid)

    # Fetch the seeded PSD2 statement line ID as the signed-in owner.
    owner_lines = client.get(f"/api/v1/companies/{cid}/bank/linjer")
    assert owner_lines.status_code == 200, owner_lines.text
    ztl_line_id = owner_lines.json()[0]["id"]

    # Issue a full-scope agent key WITHOUT psd2_read_allowed.
    headers = agent_header(client, cid, scopes=("read", "write", "post"))

    # H-1: Non-canonical integer path formats MUST NOT bypass PSD2 gate (422 or 202, never 200).
    for variant in (f"+{ztl_stmt_id}", f"%20{ztl_stmt_id}%20"):
        resp = client.get(
            f"/api/v1/companies/{cid}/bank/kontoutskrifter/{variant}/fil",
            headers=headers,
        )
        assert resp.status_code in (202, 422), f"{variant} -> {resp.status_code}: {resp.text}"
    leading_zero = client.get(
        f"/api/v1/companies/{cid}/bank/kontoutskrifter/0{ztl_stmt_id}/fil",
        headers=headers,
    )
    assert leading_zero.status_code == 202, leading_zero.text
    assert leading_zero.json()["code"] == "approval_pending"

    # H-1: Mutating routes targeting a PSD2 bank statement line MUST hold with 202 (is_psd2=True).
    mut = client.delete(
        f"/api/v1/companies/{cid}/bank/linjer/{ztl_line_id}/avstemming",
        headers=headers,
    )
    assert mut.status_code == 202, mut.text
    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{mut.json()['approval_id']}").json()
    assert card["is_psd2"] is True

    # M-1: GET /betalinger/bankkobling/gebyr redacts billing_email & recent_entries when no PSD2.
    fee_res = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/gebyr",
        headers=headers,
    )
    assert fee_res.status_code == 200, fee_res.text
    fee_body = fee_res.json()
    assert fee_body["billing_email"] is None
    assert fee_body["recent_entries"] == []

    # M-1 / Wave 2 item 8(a): POST /betalinger/bankkobling/valuta/valider is key_send(psd2=True),
    # so an agent key always holds with 202 approval_pending (is_psd2=True) before contacting ZTL.
    fx_res = client.post(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/valuta/valider",
        json={
            "connected_account_id": 1,
            "item": {
                "creditor_name": "Test AB",
                "creditor_account": "SE4550000000058398257466",
                "creditor_bic": "ESSESESS",
                "creditor_country": "SE",
                "currency": "SEK",
                "amount": "100.00",
                "due_date": f"{YEAR}-05-01",
                "message": "Invoice 1",
            },
        },
        headers=headers,
    )
    assert fx_res.status_code == 202, fx_res.text
    assert fx_res.json()["code"] == "approval_pending"
    fx_card = client.get(
        f"/api/v1/companies/{cid}/godkjenninger/{fx_res.json()['approval_id']}"
    ).json()
    assert fx_card["is_psd2"] is True
