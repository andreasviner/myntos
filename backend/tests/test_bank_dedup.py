"""Comprehensive regression tests for bank-line deduplication and PSD2 self-healing.

Covers:
1. Rotating opaque ZTL ``enc!!`` / changing ``transactionId`` across syncs without
   duplicating lines, refreshing ``bank_reference`` and ``dedup_key``, and hitting
   exact Pass 1 on subsequent syncs.
2. ``transactionId=None`` (``fp:``) -> enriched metadata (changed ``fp:``) -> assigned
   ``transactionId`` (``ref:``) lifecycle without duplicating lines.
3. Genuinely identical same-day bookings (e.g. two 25 kr fees) preserved 1-to-1
   even when IDs rotate (1 fee -> 2 fees -> 2 fees).
4. Same-day same-amount movements with distinct non-empty KIDs never collapse.
5. ±1-2 day booking-date shift with identical KID or strong ``EndToEndId`` does not
   duplicate.
6. Single ZTL response containing two rows with different ``transactionId``s and
   identical strong ``EndToEndId`` deduplicates to one line.
7. Self-healing pre-existing excess duplicate lines on re-sync (including on
   identical-snapshot early returns): matched line is ALWAYS preserved while the
   unmatched duplicate is pruned and fresher ZTL ``bank_reference`` / ``dedup_key``
   migrates onto the matched keeper; both-unmatched self-heal also works; archived
   ``BankStatementFile`` records and posted vouchers stay intact.
8. Self-healing safety guards: never deletes when both duplicate lines are matched
   to vouchers, and never deletes two identical lines from one ``camt.053`` statement.
9. Cross-source orderings: CSV -> PSD2, ``camt.053`` -> PSD2, PSD2 -> ``camt.053``,
   and CSV -> ``camt.053`` produce zero duplicates while keeping ``409
   bank_statement_conflict`` intact on altered ``camt.053`` references.
10. Superseded active consents on the same ``CompanyBankAccount``:
    ``POST .../synkroniser-alle`` syncs only the newest active consent once,
    skips the older consent with ``superseded_connected_account`` (with English
    localization under ``Accept-Language: en``), and background ``ztl_sync.sync_once``
    also syncs the physical account only once.
11. List-valued ZTL ``remittanceInformation.unstructured`` joins cleanly with spaces.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import get_settings
from myntos.domain.bank.models import (
    BankStatement,
    BankStatementFile,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.integrations import ztl, ztl_sync
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write
from tests.test_bank_api import ACCOUNT
from tests.test_ztl_partner_apis import PartnerFakeZtlServer
from tests.test_ztl_psd2 import (
    BROWSER_UA,
    ORGNR_A,
    _create_company,
    _setup_ready_account,
)

FIXTURES = Path(__file__).parent / "fixtures" / "bank"
MARCH_CAMT = (FIXTURES / "camt053_v02_mars.xml").read_bytes()
APRIL_CAMT = (FIXTURES / "camt053_v08_april.xml").read_bytes()


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


@pytest.fixture
def dedup_ztl(monkeypatch: pytest.MonkeyPatch) -> Iterator[PartnerFakeZtlServer]:
    """Configure sandbox ZTL credentials backed by :class:`PartnerFakeZtlServer`."""
    monkeypatch.setenv("ZTL_ENVIRONMENT", "sandbox")
    monkeypatch.setenv("ZTL_TEST_PARTNER_ID", "partner-test-id")
    monkeypatch.setenv("ZTL_TEST_CLIENT_ID", "client-test-id")
    monkeypatch.setenv("ZTL_TEST_SECRET", "super-secret-value-never-logged")
    monkeypatch.setenv("ZTL_TEST_SECRET_KEY_ID", "key-test-id")
    monkeypatch.delenv("ZTL_REQUIRE_PAID_PLAN", raising=False)
    get_settings.cache_clear()
    ztl.ZTL_CLIENT.clear_caches()

    server = PartnerFakeZtlServer()
    oidc_transport = httpx.MockTransport(server.handle_oidc)
    api_transport = httpx.MockTransport(server.handle_api)

    monkeypatch.setattr(
        ztl.ZTL_CLIENT,
        "_oidc_client",
        lambda base_url: httpx.AsyncClient(base_url=base_url, transport=oidc_transport),
    )
    monkeypatch.setattr(
        ztl.ZTL_CLIENT,
        "_api_client",
        lambda base_url: httpx.AsyncClient(base_url=base_url, transport=api_transport),
    )

    yield server

    ztl.ZTL_CLIENT.clear_caches()
    get_settings.cache_clear()


def _sync_account(
    client: TestClient,
    company_id: int,
    connected_account_id: int,
    *,
    from_date: str = "2026-03-01",
    to_date: str = "2026-03-31",
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/betalinger/bankkobling/kontoer/{connected_account_id}/synkroniser",
        json={"from_date": from_date, "to_date": to_date},
        headers={"User-Agent": BROWSER_UA},
    )
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _lines(client: TestClient, company_id: int, status: str = "alle") -> list[dict[str, Any]]:
    resp = client.get(f"/api/v1/companies/{company_id}/bank/linjer", params={"status": status})
    assert resp.status_code == 200, resp.text
    body: list[dict[str, Any]] = resp.json()
    return body


def _import_camt(
    client: TestClient, company_id: int, content: bytes, name: str = "mars.xml"
) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bank/kontoutskrifter",
        files={"file": (name, content, "application/xml")},
    )


def _import_csv(
    client: TestClient,
    company_id: int,
    bank_account_id: int,
    content: bytes,
    name: str = "bank.csv",
) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bank/kontoutskrifter/csv",
        data={"bank_account_id": str(bank_account_id)},
        files={"file": (name, content, "text/csv")},
    )


def _ztl_entry(
    *,
    tx_id: str | None,
    amount: str,
    entry_type: str = "Credit",
    booking_date: str = "2026-03-02",
    value_date: str | None = None,
    counterparty: str | None = "Fjordkunde AS",
    purpose: str | None = None,
    kid: str | None = None,
    unstructured: str | list[str] | None = None,
    end_to_end_id: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "postedAmount": {"amount": amount, "currency": "NOK"},
        "type": entry_type,
        "status": "Booked",
        "bookingDateTime": f"{booking_date}T08:00:00Z",
        "valueDateTime": f"{(value_date or booking_date)}T08:00:00Z",
    }
    if tx_id is not None:
        payload["transactionId"] = tx_id
    if counterparty is not None:
        party_key = "debtor" if entry_type.lower() == "credit" else "creditor"
        payload[party_key] = {"name": counterparty}
    if purpose is not None:
        payload["purposeText"] = purpose
    if kid is not None or unstructured is not None:
        rmt: dict[str, Any] = {}
        if kid is not None:
            rmt["reference"] = kid
        if unstructured is not None:
            rmt["unstructured"] = unstructured
        payload["remittanceInformation"] = rmt
    if end_to_end_id is not None:
        payload["endToEndId"] = end_to_end_id
    return payload


def _post_income_voucher(
    client: TestClient,
    company_id: int,
    *,
    occurred_on: str = "2026-03-02",
    gross_amount: str = "12500.00",
    description: str = "Fjordkunde AS betaling",
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": occurred_on,
            "gross_amount": gross_amount,
            "description": description,
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


# --- 1. Rotating ZTL transactionId / enc!! tokens -------------------------------------


def test_rotating_ztl_transaction_id_deduplicates_refreshes_ref_and_hits_pass1(
    client: TestClient, dedup_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "rotate@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="Rotate AS", session=session)
    _, acct_id = _setup_ready_account(client, dedup_ztl, company_id=comp["id"])

    tx_v1 = "enc!!FIRST_TOKEN_" + ("A" * 150)
    tx_v2 = "enc!!ROTATED_TOKEN_" + ("B" * 150)

    dedup_ztl.entries = [
        _ztl_entry(
            tx_id=tx_v1,
            amount="4500.00",
            booking_date="2026-03-10",
            counterparty=None,
            unstructured="Faktura 104",
            end_to_end_id="E2E-ROTATE-001",
        )
    ]
    r1 = _sync_account(client, comp["id"], acct_id)
    assert r1["lines_new"] == 1
    assert r1["lines_known"] == 0

    # Bank rotates enc!! token and enriches counterparty name + KID on Sync 2.
    dedup_ztl.entries = [
        _ztl_entry(
            tx_id=tx_v2,
            amount="4500.00",
            booking_date="2026-03-10",
            counterparty="Fjordkunde AS",
            kid="000100000100234",
            unstructured="Faktura 104",
            end_to_end_id="E2E-ROTATE-001",
        )
    ]
    r2 = _sync_account(client, comp["id"], acct_id)
    assert r2["lines_new"] == 0
    assert r2["lines_known"] == 1

    rows = _lines(client, comp["id"])
    assert len(rows) == 1
    assert rows[0]["bank_reference"] == tx_v2
    assert rows[0]["counterparty_name"] == "Fjordkunde AS"
    assert rows[0]["kid"] == "000100000100234"

    # Sync 3 with tx_v2 matches Pass 1 cleanly (exact dedup_key) and stays at 1 line.
    dedup_ztl.booked_balance = "154500.00"  # change snapshot hash so Pass 1 executes fresh
    r3 = _sync_account(client, comp["id"], acct_id)
    assert r3["lines_new"] == 0
    assert r3["lines_known"] == 1
    assert len(_lines(client, comp["id"])) == 1


# --- 2. None (fp:) -> enriched fp: -> assigned transactionId (ref:) -------------------


def test_none_tx_id_to_enriched_fp_to_assigned_ref_produces_single_line(
    client: TestClient, dedup_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "fpref@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="FpRef AS", session=session)
    _, acct_id = _setup_ready_account(client, dedup_ztl, company_id=comp["id"])

    # Sync 1: missing transactionId and sparse metadata -> stored with fp:... key.
    dedup_ztl.entries = [
        _ztl_entry(
            tx_id=None,
            amount="3200.00",
            booking_date="2026-03-11",
            counterparty=None,
            unstructured=None,
        )
    ]
    r1 = _sync_account(client, comp["id"], acct_id)
    assert r1["lines_new"] == 1

    # Sync 2: still no transactionId, but counterparty & remittance arrive (different fp: hash).
    dedup_ztl.entries = [
        _ztl_entry(
            tx_id=None,
            amount="3200.00",
            booking_date="2026-03-11",
            counterparty="Nordlys Kunde AS",
            unstructured="Faktura 2026-55",
        )
    ]
    r2 = _sync_account(client, comp["id"], acct_id)
    assert r2["lines_new"] == 0
    assert r2["lines_known"] == 1

    # Sync 3: bank finally assigns a permanent transactionId (ref:...).
    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="SETTLED-TX-20260311-99",
            amount="3200.00",
            booking_date="2026-03-11",
            counterparty="Nordlys Kunde AS",
            unstructured="Faktura 2026-55",
        )
    ]
    r3 = _sync_account(client, comp["id"], acct_id)
    assert r3["lines_new"] == 0
    assert r3["lines_known"] == 1

    rows = _lines(client, comp["id"])
    assert len(rows) == 1
    assert rows[0]["bank_reference"] == "SETTLED-TX-20260311-99"
    assert rows[0]["counterparty_name"] == "Nordlys Kunde AS"
    assert rows[0]["remittance"] == "Faktura 2026-55"


# --- 3. Two genuinely identical same-day bookings stay distinct -----------------------


def test_two_identical_same_day_fees_both_preserved_across_id_rotation(
    client: TestClient, dedup_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "twofees@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="Two Fees AS", session=session)
    _, acct_id = _setup_ready_account(client, dedup_ztl, company_id=comp["id"])

    # Sync 1: one 25 kr bank fee posted so far.
    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="FEE-1A",
            amount="25.00",
            entry_type="Debit",
            booking_date="2026-03-15",
            counterparty="DNB Bank",
            purpose="Kortgebyr",
        )
    ]
    r1 = _sync_account(client, comp["id"], acct_id)
    assert r1["lines_new"] == 1
    assert len(_lines(client, comp["id"])) == 1

    # Sync 2: second identical 25 kr fee posts on the same day AND first ID rotates!
    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="FEE-1B",
            amount="25.00",
            entry_type="Debit",
            booking_date="2026-03-15",
            counterparty="DNB Bank",
            purpose="Kortgebyr",
        ),
        _ztl_entry(
            tx_id="FEE-2B",
            amount="25.00",
            entry_type="Debit",
            booking_date="2026-03-15",
            counterparty="DNB Bank",
            purpose="Kortgebyr",
        ),
    ]
    r2 = _sync_account(client, comp["id"], acct_id)
    assert r2["lines_new"] == 1
    assert r2["lines_known"] == 1
    assert len(_lines(client, comp["id"])) == 2

    # Sync 3: both IDs rotate again; still exactly 2 lines (not 1, not 4).
    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="FEE-1C",
            amount="25.00",
            entry_type="Debit",
            booking_date="2026-03-15",
            counterparty="DNB Bank",
            purpose="Kortgebyr",
        ),
        _ztl_entry(
            tx_id="FEE-2C",
            amount="25.00",
            entry_type="Debit",
            booking_date="2026-03-15",
            counterparty="DNB Bank",
            purpose="Kortgebyr",
        ),
    ]
    r3 = _sync_account(client, comp["id"], acct_id)
    assert r3["lines_new"] == 0
    assert r3["lines_known"] == 2
    assert len(_lines(client, comp["id"])) == 2


# --- 4. Distinct non-empty KIDs on same day/amount never collapse ---------------------


def test_same_day_same_amount_with_distinct_kids_never_collapse(
    client: TestClient, dedup_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "kids@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="Distinct KID AS", session=session)
    _, acct_id = _setup_ready_account(client, dedup_ztl, company_id=comp["id"])

    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="KID-TX-1",
            amount="1500.00",
            booking_date="2026-03-12",
            kid="00010000111",
        )
    ]
    assert _sync_account(client, comp["id"], acct_id)["lines_new"] == 1

    # Different KID with the exact same date, direction, and amount MUST be imported as new.
    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="KID-TX-2",
            amount="1500.00",
            booking_date="2026-03-12",
            kid="00010000222",
        )
    ]
    r2 = _sync_account(client, comp["id"], acct_id)
    assert r2["lines_new"] == 1
    rows = _lines(client, comp["id"])
    assert len(rows) == 2
    assert {r["kid"] for r in rows} == {"00010000111", "00010000222"}


# --- 5. ±1-2 day booking-date shift with identical strong E2E or KID ------------------


def test_booking_date_shift_within_two_days_with_same_kid_or_e2e_deduplicates(
    client: TestClient, dedup_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "shift@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="Shift AS", session=session)
    _, acct_id = _setup_ready_account(client, dedup_ztl, company_id=comp["id"])

    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="INTRADAY-E2E-1",
            amount="8900.00",
            booking_date="2026-03-18",
            end_to_end_id="E2E-SETTLE-8900",
        ),
        _ztl_entry(
            tx_id="INTRADAY-KID-1",
            amount="6400.00",
            booking_date="2026-03-18",
            kid="20260318001",
        ),
    ]
    assert _sync_account(client, comp["id"], acct_id)["lines_new"] == 2

    # Next day, bank finalizes booking_date (+1 day and +2 days) with new transactionIds.
    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="FINAL-E2E-1",
            amount="8900.00",
            booking_date="2026-03-19",
            end_to_end_id="E2E-SETTLE-8900",
        ),
        _ztl_entry(
            tx_id="FINAL-KID-1",
            amount="6400.00",
            booking_date="2026-03-20",
            kid="20260318001",
        ),
    ]
    r2 = _sync_account(client, comp["id"], acct_id)
    assert r2["lines_new"] == 0
    assert r2["lines_known"] == 2
    assert len(_lines(client, comp["id"])) == 2


# --- 6. Intra-response duplicate strong EndToEndId ------------------------------------


def test_single_ztl_response_duplicate_strong_e2e_imports_once(
    client: TestClient, dedup_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "intradup@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="IntraDup AS", session=session)
    _, acct_id = _setup_ready_account(client, dedup_ztl, company_id=comp["id"])

    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="DUP-IN-ONE-A",
            amount="7700.00",
            booking_date="2026-03-20",
            end_to_end_id="E2E-UNIQUE-7700",
        ),
        _ztl_entry(
            tx_id="DUP-IN-ONE-B",
            amount="7700.00",
            booking_date="2026-03-20",
            end_to_end_id="E2E-UNIQUE-7700",
        ),
    ]
    r1 = _sync_account(client, comp["id"], acct_id)
    assert r1["lines_new"] == 1
    assert r1["lines_known"] == 1
    assert len(_lines(client, comp["id"])) == 1


# --- 7. Self-healing pre-existing excess duplicates (matched & unmatched) -------------


def _seed_duplicate_ztl_line(
    client: TestClient,
    *,
    company_id: int,
    bank_account_id: int,
    tx_id: str,
    amount: Decimal,
    booking_date: date,
    counterparty: str | None = "Fjordkunde AS",
    kid: str | None = None,
    end_to_end_id: str | None = None,
) -> int:
    """Insert a second archived ``ztl-v2`` statement + line simulating a pre-fix duplicate."""

    async def _insert() -> int:
        async with _sessions(client)() as db:
            raw = f"seed-ztl-{tx_id}".encode()
            archived = BankStatementFile(
                company_id=company_id,
                filename=f"ztl-seed-{tx_id}.json",
                content_type="application/json",
                byte_size=len(raw),
                sha256=hashlib.sha256(raw).hexdigest(),
                storage_key=f"seed/{tx_id}.json",
                camt_version="ztl-v2",
            )
            db.add(archived)
            await db.flush()
            stmt = BankStatement(
                company_id=company_id,
                file_id=archived.id,
                bank_account_id=bank_account_id,
                statement_ref=f"ZTL-SEED-{tx_id}",
                from_date=date(2026, 3, 1),
                to_date=date(2026, 3, 31),
                opening_balance=Decimal("0.00"),
                closing_balance=amount,
                has_verified_balance=True,
                lines_new=1,
                lines_known=0,
            )
            db.add(stmt)
            await db.flush()
            line = BankStatementLine(
                company_id=company_id,
                statement_id=stmt.id,
                bank_account_id=bank_account_id,
                dedup_key=f"ref:{tx_id}",
                booking_date=booking_date,
                value_date=booking_date,
                amount=amount,
                direction=CashFlowDirection.INN,
                currency="NOK",
                counterparty_name=counterparty,
                kid=kid,
                end_to_end_id=end_to_end_id,
                bank_reference=tx_id,
            )
            db.add(line)
            await db.commit()
            return line.id

    return asyncio.run(_insert())


def test_self_heal_preserves_matched_line_prunes_unmatched_and_migrates_ref(
    client: TestClient, dedup_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "heal-matched@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="Heal Matched AS", session=session)
    ba_id = comp["bank_accounts"][0]["id"]
    _, acct_id = _setup_ready_account(client, dedup_ztl, company_id=comp["id"])

    # Seed pre-existing Line 1 (OLD-TX-1) and reconcile it to a posted voucher.
    old_line_id = _seed_duplicate_ztl_line(
        client,
        company_id=comp["id"],
        bank_account_id=ba_id,
        tx_id="OLD-TX-1",
        amount=Decimal("12500.00"),
        booking_date=date(2026, 3, 2),
        counterparty=None,
    )
    voucher = _post_income_voucher(
        client,
        comp["id"],
        occurred_on="2026-03-02",
        gross_amount="12500.00",
    )
    confirm = write(
        client,
        "POST",
        f"/api/v1/companies/{comp['id']}/bank/linjer/{old_line_id}/avstemming",
        json={"voucher_id": voucher["id"]},
    )
    assert confirm.status_code == 200, confirm.text

    # Seed pre-existing duplicate Line 2 (NEW-TX-2) left unmatched in a second statement,
    # AND first archive a snapshot containing NEW-TX-2 so the next sync ALSO tests the
    # identical-snapshot (existing_file) early-return path!
    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="NEW-TX-2",
            amount="12500.00",
            booking_date="2026-03-02",
            counterparty="Fjordkunde AS",
            kid="000100000100234",
        )
    ]
    new_line_id = _seed_duplicate_ztl_line(
        client,
        company_id=comp["id"],
        bank_account_id=ba_id,
        tx_id="NEW-TX-2",
        amount=Decimal("12500.00"),
        booking_date=date(2026, 3, 2),
        counterparty="Fjordkunde AS",
        kid="000100000100234",
    )
    assert len(_lines(client, comp["id"])) == 2

    # First live sync sees only NEW-TX-2: deletes unmatched Line 2, keeps matched Line 1,
    # migrates NEW-TX-2 + ref:NEW-TX-2 + metadata onto Line 1.
    r_heal = _sync_account(client, comp["id"], acct_id)
    assert r_heal["lines_new"] == 0

    rows = _lines(client, comp["id"])
    assert len(rows) == 1
    keeper = rows[0]
    assert keeper["id"] == old_line_id
    assert keeper["id"] != new_line_id
    assert keeper["voucher_id"] == voucher["id"]
    assert keeper["match_kind"] == "bekreftet"
    assert keeper["bank_reference"] == "NEW-TX-2"
    assert keeper["counterparty_name"] == "Fjordkunde AS"
    assert keeper["kid"] == "000100000100234"

    # Both archived statements plus the new sync snapshot remain untouched in the archive.
    async def _check_archive_and_key() -> tuple[int, str]:
        async with _sessions(client)() as db:
            files = list(
                await db.scalars(
                    select(BankStatementFile).where(BankStatementFile.company_id == comp["id"])
                )
            )
            kept_row = await db.get(BankStatementLine, old_line_id)
            assert kept_row is not None
            return len(files), kept_row.dedup_key

    file_count, kept_key = asyncio.run(_check_archive_and_key())
    assert file_count == 3
    assert kept_key == "ref:NEW-TX-2"

    # Now seed ANOTHER unmatched duplicate and trigger an identical-snapshot re-sync
    # (existing_file early-return path) to verify self-healing runs there too.
    _seed_duplicate_ztl_line(
        client,
        company_id=comp["id"],
        bank_account_id=ba_id,
        tx_id="STRAY-TX-3",
        amount=Decimal("12500.00"),
        booking_date=date(2026, 3, 2),
    )
    assert len(_lines(client, comp["id"])) == 2

    r_same_snap = _sync_account(client, comp["id"], acct_id)
    assert r_same_snap["lines_new"] == 0
    rows_after = _lines(client, comp["id"])
    assert len(rows_after) == 1
    assert rows_after[0]["id"] == old_line_id
    assert rows_after[0]["voucher_id"] == voucher["id"]


def test_self_heal_prunes_excess_duplicate_when_both_lines_unmatched(
    client: TestClient, dedup_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "heal-unmatched@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="Heal Unmatched AS", session=session)
    ba_id = comp["bank_accounts"][0]["id"]
    _, acct_id = _setup_ready_account(client, dedup_ztl, company_id=comp["id"])

    _seed_duplicate_ztl_line(
        client,
        company_id=comp["id"],
        bank_account_id=ba_id,
        tx_id="UNMATCHED-OLD-1",
        amount=Decimal("2500.00"),
        booking_date=date(2026, 3, 5),
        counterparty="Kunde Unmatched AS",
    )
    _seed_duplicate_ztl_line(
        client,
        company_id=comp["id"],
        bank_account_id=ba_id,
        tx_id="UNMATCHED-NEW-2",
        amount=Decimal("2500.00"),
        booking_date=date(2026, 3, 5),
        counterparty=None,
    )
    assert len(_lines(client, comp["id"])) == 2

    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="UNMATCHED-NEW-2",
            amount="2500.00",
            booking_date="2026-03-05",
            counterparty=None,
        )
    ]
    _sync_account(client, comp["id"], acct_id)

    rows = _lines(client, comp["id"])
    assert len(rows) == 1
    assert rows[0]["bank_reference"] == "UNMATCHED-NEW-2"
    # Metadata from the pruned sibling was preserved on the surviving line.
    assert rows[0]["counterparty_name"] == "Kunde Unmatched AS"


# --- 8. Self-healing safety guards ----------------------------------------------------


def test_self_heal_never_deletes_when_both_duplicates_are_reconciled(
    client: TestClient, dedup_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "both-matched@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="Both Matched AS", session=session)
    ba_id = comp["bank_accounts"][0]["id"]
    _, acct_id = _setup_ready_account(client, dedup_ztl, company_id=comp["id"])

    line1 = _seed_duplicate_ztl_line(
        client,
        company_id=comp["id"],
        bank_account_id=ba_id,
        tx_id="MATCHED-A",
        amount=Decimal("1000.00"),
        booking_date=date(2026, 3, 8),
    )
    line2 = _seed_duplicate_ztl_line(
        client,
        company_id=comp["id"],
        bank_account_id=ba_id,
        tx_id="MATCHED-B",
        amount=Decimal("1000.00"),
        booking_date=date(2026, 3, 8),
    )
    v1 = _post_income_voucher(client, comp["id"], occurred_on="2026-03-08", gross_amount="1000.00")
    v2 = _post_income_voucher(client, comp["id"], occurred_on="2026-03-08", gross_amount="1000.00")
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{comp['id']}/bank/linjer/{line1}/avstemming",
            json={"voucher_id": v1["id"]},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{comp['id']}/bank/linjer/{line2}/avstemming",
            json={"voucher_id": v2["id"]},
        ).status_code
        == 200
    )

    dedup_ztl.entries = [_ztl_entry(tx_id="MATCHED-B", amount="1000.00", booking_date="2026-03-08")]
    _sync_account(client, comp["id"], acct_id)

    rows = _lines(client, comp["id"])
    assert len(rows) == 2
    assert {r["voucher_id"] for r in rows} == {v1["id"], v2["id"]}


def test_self_heal_never_deletes_two_identical_lines_from_same_camt053_statement(
    client: TestClient, dedup_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "camt-same@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="Camt Same AS", session=session)
    _, acct_id = _setup_ready_account(client, dedup_ztl, company_id=comp["id"])

    # Build a valid camt.053 statement with two genuinely identical 49.00 DBIT fees on 2026-03-31.
    two_fee_camt = (
        MARCH_CAMT.replace(b'<Amt Ccy="NOK">21201.00</Amt>', b'<Amt Ccy="NOK">21152.00</Amt>')
        .replace(b"<NbOfNtries>3</NbOfNtries>", b"<NbOfNtries>4</NbOfNtries>")
        .replace(
            b"<TtlDbtNtries><NbOfNtries>2</NbOfNtries><Sum>1299.00</Sum></TtlDbtNtries>",
            b"<TtlDbtNtries><NbOfNtries>3</NbOfNtries><Sum>1348.00</Sum></TtlDbtNtries>",
        )
        .replace(
            b"</Stmt>",
            b"""      <Ntry>
        <NtryRef>4</NtryRef>
        <Amt Ccy="NOK">49.00</Amt>
        <CdtDbtInd>DBIT</CdtDbtInd>
        <Sts>BOOK</Sts>
        <BookgDt><Dt>2026-03-31</Dt></BookgDt>
        <ValDt><Dt>2026-03-31</Dt></ValDt>
        <AcctSvcrRef>9926033100004</AcctSvcrRef>
        <AddtlNtryInf>Kontohold mars</AddtlNtryInf>
      </Ntry>
    </Stmt>""",
        )
    )
    r_imp = _import_camt(client, comp["id"], two_fee_camt, "two-fees.xml")
    assert r_imp.status_code == 201, r_imp.text
    assert len(_lines(client, comp["id"])) == 4

    # Even if ZTL returns only one of the 49 kr fees, neither camt.053 line is pruned.
    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="ZTL-FEE-ONLY-ONE",
            amount="49.00",
            entry_type="Debit",
            booking_date="2026-03-31",
            counterparty=None,
            purpose="Kontohold mars",
        )
    ]
    _sync_account(client, comp["id"], acct_id)
    assert len(_lines(client, comp["id"])) == 4


# --- 9. Cross-source orderings & 409 conflict preservation ----------------------------


def test_cross_source_csv_to_psd2_and_camt_to_psd2_produce_zero_duplicates(
    client: TestClient, dedup_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "cross1@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="Cross1 AS", session=session)
    ba_id = comp["bank_accounts"][0]["id"]
    _, acct_id = _setup_ready_account(client, dedup_ztl, company_id=comp["id"])

    # 1. Import camt.053 (3 lines: 12500 INN 2026-03-02, 1250 UT 2026-03-16, 49 UT 2026-03-31).
    assert _import_camt(client, comp["id"], MARCH_CAMT).status_code == 201
    assert len(_lines(client, comp["id"])) == 3

    # 2. Import CSV with one extra movement on 2026-03-20 (no bank reference).
    csv_bytes = (
        "Dato;Forklaring;Rentedato;Ut fra konto;Inn på konto\n"
        "20.03.2026;Vipps oppgjør;20.03.2026;;3 000,00\n"
    ).encode()
    assert _import_csv(client, comp["id"], ba_id, csv_bytes).status_code == 201
    assert len(_lines(client, comp["id"])) == 4

    # 3. Live PSD2 sync returns ALL four movements with opaque ZTL IDs completely
    #    different from camt.053 AcctSvcrRef and CSV fp: keys.
    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="ZTL-OPAQUE-1",
            amount="12500.00",
            entry_type="Credit",
            booking_date="2026-03-02",
            counterparty="Fjordkunde AS",
            kid="000100000100234",
            end_to_end_id="E2E-KUNDE-0001",
        ),
        _ztl_entry(
            tx_id="ZTL-OPAQUE-2",
            amount="1250.00",
            entry_type="Debit",
            booking_date="2026-03-16",
            counterparty="KONTORLAND AS",
            unstructured="Ordre 4711",
        ),
        _ztl_entry(
            tx_id="ZTL-OPAQUE-3",
            amount="49.00",
            entry_type="Debit",
            booking_date="2026-03-31",
            counterparty=None,
            purpose="Kontohold mars",
        ),
        _ztl_entry(
            tx_id="ZTL-OPAQUE-4",
            amount="3000.00",
            entry_type="Credit",
            booking_date="2026-03-20",
            counterparty="Vipps AS",
            unstructured="Vipps oppgjør",
        ),
    ]
    r_sync = _sync_account(client, comp["id"], acct_id)
    assert r_sync["lines_new"] == 0
    assert r_sync["lines_known"] == 4
    assert len(_lines(client, comp["id"])) == 4


def test_cross_source_psd2_and_csv_to_camt053_deduplicate_while_preserving_409_conflict(
    client: TestClient, dedup_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "cross2@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="Cross2 AS", session=session)
    ba_id = comp["bank_accounts"][0]["id"]
    _, acct_id = _setup_ready_account(client, dedup_ztl, company_id=comp["id"])

    # 1. PSD2 sync imports the 12500.00 incoming payment with an opaque ZTL ID.
    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="ZTL-PRE-CAMT-1",
            amount="12500.00",
            entry_type="Credit",
            booking_date="2026-03-02",
            counterparty="Fjordkunde AS",
            kid="000100000100234",
            end_to_end_id="E2E-KUNDE-0001",
        )
    ]
    assert _sync_account(client, comp["id"], acct_id)["lines_new"] == 1

    # 2. CSV imports the 1250.00 Kontorland debit (without AcctSvcrRef).
    csv_bytes = (
        "Dato;Forklaring;Rentedato;Ut fra konto;Inn på konto\n"
        "16.03.2026;KONTORLAND AS Ordre 4711;16.03.2026;1 250,00;\n"
    ).encode()
    assert _import_csv(client, comp["id"], ba_id, csv_bytes).status_code == 201
    assert len(_lines(client, comp["id"])) == 2

    # 3. Upload March camt.053 (3 entries: 12500, 1250, 49) -> only the 49 kr fee is new!
    r_camt = _import_camt(client, comp["id"], MARCH_CAMT)
    assert r_camt.status_code == 201, r_camt.text
    stmt = r_camt.json()["statements"][0]
    assert stmt["lines_new"] == 1
    assert stmt["lines_known"] == 2
    assert len(_lines(client, comp["id"])) == 3

    # 4. Importing an altered camt.053 reusing a known AcctSvcrRef still raises 409 conflict.
    #    Here 9926033100003 (49.00) is stored with ref:9926033100003; mutate its amount in XML.
    altered_camt = (
        MARCH_CAMT.replace(b">49.00<", b">59.00<")
        .replace(b'<Amt Ccy="NOK">21201.00</Amt>', b'<Amt Ccy="NOK">21191.00</Amt>')
        .replace(b"<Sum>1299.00</Sum>", b"<Sum>1309.00</Sum>")
        .replace(
            b"<MsgId>TESTBANK-20260401-000001</MsgId>", b"<MsgId>TESTBANK-20260401-000002</MsgId>"
        )
    )
    r_conflict = _import_camt(client, comp["id"], altered_camt, "mars-changed.xml")
    assert r_conflict.status_code == 409, r_conflict.text
    assert r_conflict.json()["code"] == "bank_statement_conflict"
    assert len(_lines(client, comp["id"])) == 3


# --- 10. Superseded active consents on the same physical account ----------------------


def test_superseded_active_consents_sync_only_newest_in_bulk_route_and_background_sweep(
    client: TestClient, dedup_ztl: PartnerFakeZtlServer, tmp_path: Path
) -> None:
    session = register(client, "superseded@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="Superseded AS", session=session)
    ba_id = comp["bank_accounts"][0]["id"]
    consent1_id, acct1_id = _setup_ready_account(client, dedup_ztl, company_id=comp["id"])

    # Create a second newer active consent + connected account covering the SAME physical account.
    async def _add_newer_consent() -> tuple[int, int]:
        async with _sessions(client)() as db:
            now = datetime.now(UTC)
            c2 = BankConsent(
                company_id=comp["id"],
                provider="ztl",
                bic="DNBANOKK",
                bank_name="DNB",
                external_consent_id="ztl-consent-newer",
                status=BankConsentStatus.AKTIV,
                granted_at=now,
                expires_at=now + timedelta(days=180),
                auto_sync_enabled=True,
            )
            db.add(c2)
            await db.flush()
            a2 = BankConnectedAccount(
                company_id=comp["id"],
                consent_id=c2.id,
                company_bank_account_id=ba_id,
                provider="ztl",
                external_account_id="ztl-acct-newer",
                bban=ACCOUNT,
                iban=f"NO65{ACCOUNT}",
                currency="NOK",
                name="Driftskonto",
            )
            db.add(a2)
            # Also enable auto_sync on the older consent so background sweep sees both.
            c1 = await db.get(BankConsent, consent1_id)
            assert c1 is not None
            c1.auto_sync_enabled = True
            await db.commit()
            return c2.id, a2.id

    _, acct2_id = asyncio.run(_add_newer_consent())

    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="SINGLE-SYNC-TX-1",
            amount="9900.00",
            booking_date="2026-03-22",
        )
    ]
    dedup_ztl.recorded_requests.clear()

    # Bulk route syncs ONLY the newest active consent and reports the older as superseded (nb).
    r_all_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{comp['id']}/betalinger/bankkobling/synkroniser-alle",
        json={"from_date": "2026-03-01", "to_date": "2026-03-31"},
        headers={"User-Agent": BROWSER_UA},
    )
    assert r_all_nb.status_code == 200, r_all_nb.text
    body_nb = r_all_nb.json()
    assert body_nb["accounts_synced"] == 1
    assert body_nb["accounts_skipped"] == 1
    assert body_nb["accounts_failed"] == 0
    by_id = {row["connected_account_id"]: row for row in body_nb["results"]}
    assert by_id[acct2_id]["status"] == "synced"
    assert by_id[acct2_id]["lines_new"] == 1
    assert by_id[acct1_id]["status"] == "skipped"
    assert by_id[acct1_id]["error_code"] == "superseded_connected_account"
    assert "nyere aktivt banksamtykke" in (by_id[acct1_id]["error_detail"] or "")

    # Only ztl-acct-newer was fetched from ZTL (never ztl-acct-1).
    entry_paths = [p for m, p, _ in dedup_ztl.recorded_requests if m == "GET" and "/entries" in p]
    assert len(entry_paths) == 1
    assert "ztl-acct-newer" in entry_paths[0]
    assert len(_lines(client, comp["id"])) == 1

    # Verify English localization of the superseded message under Accept-Language: en.
    r_all_en = write(
        client,
        "POST",
        f"/api/v1/companies/{comp['id']}/betalinger/bankkobling/synkroniser-alle",
        json={"from_date": "2026-03-01", "to_date": "2026-03-31"},
        headers={"User-Agent": BROWSER_UA, "Accept-Language": "en"},
    )
    assert r_all_en.status_code == 200, r_all_en.text
    by_id_en = {row["connected_account_id"]: row for row in r_all_en.json()["results"]}
    assert by_id_en[acct1_id]["error_code"] == "superseded_connected_account"
    assert "newer active bank consent" in (by_id_en[acct1_id]["error_detail"] or "")

    # Background unattended sweep also calls ZTL only once (for the newest active consent).
    # Pass ``now`` one day ahead at midday Oslo time so the earlier manual sync does not
    # fall into the same Oslo pacing slot.
    dedup_ztl.recorded_requests.clear()
    storage = LocalDocumentStorage(tmp_path / "sweep-storage")
    next_midday = (datetime.now(UTC) + timedelta(days=1)).replace(
        hour=12, minute=0, second=0, microsecond=0
    )
    stats = asyncio.run(
        ztl_sync.sync_once(
            _sessions(client),
            storage=storage,
            client=ztl.ZTL_CLIENT,
            sync_ais=True,
            now=next_midday,
        )
    )
    assert stats.accounts_synced == 1
    assert stats.errors == 0
    sweep_entry_paths = [
        p for m, p, _ in dedup_ztl.recorded_requests if m == "GET" and "/entries" in p
    ]
    assert len(sweep_entry_paths) == 1
    assert "ztl-acct-newer" in sweep_entry_paths[0]


# --- 11. List-valued remittanceInformation.unstructured -------------------------------


def test_list_valued_unstructured_remittance_joins_cleanly(
    client: TestClient, dedup_ztl: PartnerFakeZtlServer
) -> None:
    session = register(client, "list-rmt@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="List Rmt AS", session=session)
    _, acct_id = _setup_ready_account(client, dedup_ztl, company_id=comp["id"])

    dedup_ztl.entries = [
        _ztl_entry(
            tx_id="LIST-RMT-1",
            amount="1850.00",
            booking_date="2026-03-25",
            unstructured=["Faktura 2026-104", "  Kunde AS  ", ""],
        )
    ]
    r1 = _sync_account(client, comp["id"], acct_id)
    assert r1["lines_new"] == 1
    rows = _lines(client, comp["id"])
    assert len(rows) == 1
    assert rows[0]["remittance"] == "Faktura 2026-104 Kunde AS"


def test_direct_api_source_supports_shift_match_and_intra_batch_e2e_dedup(
    client: TestClient,
) -> None:
    """Direct bank API connectors (``direct-api``) get ±2-day E2E/KID shift & intra-batch dedup."""
    from myntos.domain.bank import camt
    from myntos.domain.bank.service.dedup import plan_bank_lines
    from myntos.domain.ledger.cashflow import CashFlowDirection

    session = register(client, "direct-dedup@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="Direct Bank AS", session=session)
    ba_id = comp["bank_accounts"][0]["id"]

    # Seed one existing line dated 2026-03-10 with strong EndToEndId.
    _seed_duplicate_ztl_line(
        client,
        company_id=comp["id"],
        bank_account_id=ba_id,
        tx_id="PRIOR-REF-1",
        amount=Decimal("4200.00"),
        booking_date=date(2026, 3, 10),
        counterparty="Leverandor AS",
        end_to_end_id="E2E-DIRECT-987654",
    )

    async def _run() -> list[str]:
        async with _sessions(client)() as db:
            entries = [
                # Shifted by +1 day with same strong EndToEndId -> matched via Tier 2!
                camt.ParsedEntry(
                    booking_date=date(2026, 3, 11),
                    value_date=date(2026, 3, 11),
                    amount=Decimal("4200.00"),
                    direction=CashFlowDirection.INN,
                    currency="NOK",
                    counterparty_name="Leverandor AS",
                    remittance="Faktura 1",
                    kid=None,
                    end_to_end_id="E2E-DIRECT-987654",
                    bank_reference="DIRECT-SHIFT-1",
                    additional_info=None,
                ),
                # Two intra-batch duplicates with distinct refs but identical strong EndToEndId.
                camt.ParsedEntry(
                    booking_date=date(2026, 3, 12),
                    value_date=date(2026, 3, 12),
                    amount=Decimal("990.00"),
                    direction=CashFlowDirection.UT,
                    currency="NOK",
                    counterparty_name="Sky AS",
                    remittance="Abonnement",
                    kid=None,
                    end_to_end_id="E2E-INTRA-555555",
                    bank_reference="DIRECT-NEW-A",
                    additional_info=None,
                ),
                camt.ParsedEntry(
                    booking_date=date(2026, 3, 12),
                    value_date=date(2026, 3, 12),
                    amount=Decimal("990.00"),
                    direction=CashFlowDirection.UT,
                    currency="NOK",
                    counterparty_name="Sky AS",
                    remittance="Abonnement",
                    kid=None,
                    end_to_end_id="E2E-INTRA-555555",
                    bank_reference="DIRECT-NEW-B",
                    additional_info=None,
                ),
            ]
            plan = await plan_bank_lines(
                db,
                company_id=comp["id"],
                bank_account_id=ba_id,
                entries=entries,
                source="direct-api",
                skip_semantic_matches=True,
                mutate_existing=False,
            )
            return [row.status for row in plan.rows]

    assert asyncio.run(_run()) == ["overlapp", "ny", "overlapp"]
