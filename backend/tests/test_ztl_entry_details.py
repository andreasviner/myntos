"""Regression tests for long opaque ZTL ``enc!!`` transaction IDs and legacy self-healing.

Covers:
- Preserving >128-character and >160-character encrypted ZTL ``transactionId``
  values verbatim in ``bank_statement_line.bank_reference`` (stored as ``Text``)
  while keeping ``dedup_key`` stable at 160 characters for overlapping re-syncs.
- Live ``GET .../kontoer/{connected_account_id}/transaksjoner/{transaction_id}/detaljer``
  calls passing the full untruncated ``enc!!`` token to ZTL (which rejects a
  128-character truncated token with HTTP 400 ``Failed to get transaction details``).
- Automatic repair of legacy 128-character truncated ``bank_reference`` rows on
  re-sync (both identical-snapshot early returns and new-entry syncs) without
  creating duplicate lines.
- On-demand recovery of legacy 128-character truncated ``bank_reference`` rows
  from the archived ``ztl-v2`` statement snapshot during live ``/detaljer``
  lookups, including company isolation (404 cross-company).
- Alembic migration ``o5e6f7a8b935`` widening ``bank_statement_line.bank_reference``
  to ``Text`` and refusing lossy downgrade when a row exceeds 128 characters.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import httpx
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.open_banking_ztl import reset_entry_details_cooldown
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import get_settings
from myntos.domain.bank.models import LEGACY_BANK_REFERENCE_LENGTH, BankStatementLine
from myntos.integrations import ztl
from tests.conftest import register, write
from tests.test_ztl_partner_apis import PartnerFakeZtlServer
from tests.test_ztl_psd2 import (
    ORGNR_A,
    ORGNR_B,
    _create_company,
    _setup_ready_account,
)

# Realistic 184-character ZTL encrypted transaction ID (SpareBank 1 / Eika style),
# strictly longer than both the legacy 128-char bank_reference column and the
# 160-char dedup_key ceiling.
LONG_ENC_TX_ID = (
    "enc!!xj8ttB36wYoNlno1vyeLd-Z_Ti1Rpk3RtJvdBDuXrUGvWncBTbghM-Tx3GdcV2M4HYGpBd1sFasFBxWlYDCLx5hi"
    "ZXwhXCL5IPVPpnampqjSFpxfcf3a18H3FeZ_TAIL_SEGMENT_9876543210ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"
)
assert len(LONG_ENC_TX_ID) > 160


@dataclass
class StrictEncryptedEntryZtlServer(PartnerFakeZtlServer):
    """Rejects truncated ``enc!!`` transaction IDs on ``/details`` like live ZTL V2."""

    seen_detail_tx_ids: list[str] = field(default_factory=list)

    def handle_api(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method.upper()
        if (
            method == "GET"
            and path.startswith("/api/v2/accounts/")
            and "/entries/" in path
            and path.endswith("/details")
        ):
            tx_id = unquote(path.split("/")[-2])
            self.seen_detail_tx_ids.append(tx_id)
            if tx_id.startswith("enc!!") and tx_id != LONG_ENC_TX_ID:
                return httpx.Response(
                    400,
                    json={"message": "Failed to get transaction details"},
                    headers={"ztl-request-id": "ztl-trunc-400"},
                )
            return httpx.Response(
                200,
                json={
                    "transactionId": tx_id,
                    "status": "BOOKED",
                    "type": "CREDIT",
                    "postedAmount": {"amount": "4500.00", "currency": "NOK"},
                    "bookingDateTime": "2026-06-10T08:15:00Z",
                    "valueDateTime": "2026-06-10T08:15:00Z",
                    "purposeText": "Faktura 2026-104",
                    "remittanceInformation": {
                        "reference": "2026112512",
                        "unstructured": ["Innbetaling kunde AS"],
                    },
                    "debtor": {"name": "Kunde AS", "account": {"bban": "12345678903"}},
                    "endToEndId": "E2E-LONG-ENC-1",
                },
                headers={"ztl-request-id": "ztl-ok-200"},
            )
        return super().handle_api(request)


@pytest.fixture
def strict_ztl(monkeypatch: pytest.MonkeyPatch) -> Iterator[StrictEncryptedEntryZtlServer]:
    """Configure sandbox ZTL credentials backed by :class:`StrictEncryptedEntryZtlServer`."""
    monkeypatch.setenv("ZTL_ENVIRONMENT", "sandbox")
    monkeypatch.setenv("ZTL_TEST_PARTNER_ID", "partner-test-id")
    monkeypatch.setenv("ZTL_TEST_CLIENT_ID", "client-test-id")
    monkeypatch.setenv("ZTL_TEST_SECRET", "super-secret-value-never-logged")
    monkeypatch.setenv("ZTL_TEST_SECRET_KEY_ID", "key-test-id")
    monkeypatch.delenv("ZTL_REQUIRE_PAID_PLAN", raising=False)
    get_settings.cache_clear()
    ztl.ZTL_CLIENT.clear_caches()

    server = StrictEncryptedEntryZtlServer()
    server.entries = [
        {
            "transactionId": LONG_ENC_TX_ID,
            "postedAmount": {"amount": "4500.00", "currency": "NOK"},
            "type": "Credit",
            "status": "Booked",
            "bookingDateTime": "2026-06-10T08:15:00Z",
            "valueDateTime": "2026-06-10T08:15:00Z",
            "purposeText": "Faktura 2026-104",
            "remittanceInformation": {
                "reference": "2026112512",
                "unstructured": "Innbetaling kunde AS",
            },
            "debtor": {"name": "Kunde AS", "bban": "12345678903"},
            "endToEndId": "E2E-LONG-ENC-1",
        }
    ]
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


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def test_long_encrypted_ztl_transaction_id_preserved_and_details_succeed(
    client: TestClient, strict_ztl: StrictEncryptedEntryZtlServer
) -> None:
    session = register(client, "longenc@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="SpareBank Test AS", session=session)
    _, acct_id = _setup_ready_account(client, strict_ztl, company_id=comp["id"])

    r_sync = write(
        client,
        "POST",
        f"/api/v1/companies/{comp['id']}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={},
    )
    assert r_sync.status_code == 200, r_sync.text
    assert r_sync.json()["lines_new"] == 1

    # Stored bank_reference keeps the entire 184-char token while dedup_key stays 160 chars.
    r_lines = client.get(f"/api/v1/companies/{comp['id']}/bank/linjer")
    assert r_lines.status_code == 200, r_lines.text
    items = r_lines.json()
    assert len(items) == 1
    assert items[0]["bank_reference"] == LONG_ENC_TX_ID
    assert items[0]["connected_account_id"] == acct_id

    # Live entry details round-trip succeeds with the untruncated token.
    reset_entry_details_cooldown()
    r_det = write(
        client,
        "POST",
        f"/api/v1/companies/{comp['id']}/betalinger/bankkobling/kontoer/{acct_id}"
        f"/transaksjoner/{quote(LONG_ENC_TX_ID, safe='')}/detaljer/oppdater",
    )
    assert r_det.status_code == 200, r_det.text
    assert r_det.json()["transaction_id"] == LONG_ENC_TX_ID
    assert strict_ztl.seen_detail_tx_ids == [LONG_ENC_TX_ID]

    # Re-syncing the exact same entry stays idempotent (zero duplicates).
    r_resync = write(
        client,
        "POST",
        f"/api/v1/companies/{comp['id']}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={},
    )
    assert r_resync.status_code == 200, r_resync.text
    assert r_resync.json()["lines_new"] == 0


def test_legacy_truncated_bank_reference_heals_on_resync_without_duplicates(
    client: TestClient, strict_ztl: StrictEncryptedEntryZtlServer
) -> None:
    session = register(client, "heal-resync@example.no")
    comp, _ = _create_company(client, orgnr=ORGNR_A, name="Heal Sync AS", session=session)
    _, acct_id = _setup_ready_account(client, strict_ztl, company_id=comp["id"])

    r_sync = write(
        client,
        "POST",
        f"/api/v1/companies/{comp['id']}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={},
    )
    assert r_sync.status_code == 200, r_sync.text

    # Simulate a pre-migration row truncated to 128 characters.
    truncated = LONG_ENC_TX_ID[:LEGACY_BANK_REFERENCE_LENGTH]

    async def _truncate_row() -> None:
        async with _sessions(client)() as db:
            row = await db.scalar(
                select(BankStatementLine).where(BankStatementLine.company_id == comp["id"])
            )
            assert row is not None
            row.bank_reference = truncated
            await db.commit()

    asyncio.run(_truncate_row())

    # Identical re-sync (hitting existing_file early return) must heal bank_reference in place.
    r_resync = write(
        client,
        "POST",
        f"/api/v1/companies/{comp['id']}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={},
    )
    assert r_resync.status_code == 200, r_resync.text
    assert r_resync.json()["lines_new"] == 0

    r_lines = client.get(f"/api/v1/companies/{comp['id']}/bank/linjer")
    assert r_lines.status_code == 200, r_lines.text
    items = r_lines.json()
    assert len(items) == 1
    assert items[0]["bank_reference"] == LONG_ENC_TX_ID


def test_legacy_truncated_bank_reference_recovers_on_demand_from_archived_snapshot(
    client: TestClient, strict_ztl: StrictEncryptedEntryZtlServer
) -> None:
    session = register(client, "heal-ondemand@example.no")
    comp_a, _ = _create_company(client, orgnr=ORGNR_A, name="Heal Detalj A AS", session=session)
    comp_b, _ = _create_company(client, orgnr=ORGNR_B, name="Heal Detalj B AS", session=session)
    _, acct_id = _setup_ready_account(client, strict_ztl, company_id=comp_a["id"])

    r_sync = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/kontoer/{acct_id}/synkroniser",
        json={},
    )
    assert r_sync.status_code == 200, r_sync.text

    truncated = LONG_ENC_TX_ID[:LEGACY_BANK_REFERENCE_LENGTH]

    async def _truncate_row() -> None:
        async with _sessions(client)() as db:
            row = await db.scalar(
                select(BankStatementLine).where(BankStatementLine.company_id == comp_a["id"])
            )
            assert row is not None
            row.bank_reference = truncated
            await db.commit()

    asyncio.run(_truncate_row())

    # Cross-company caller must still receive 404 without touching comp_a's snapshot.
    reset_entry_details_cooldown()
    r_other = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_b['id']}/betalinger/bankkobling/kontoer/{acct_id}"
        f"/transaksjoner/{quote(truncated, safe='')}/detaljer/oppdater",
    )
    assert r_other.status_code == 404

    # POST /detaljer/oppdater with legacy 128-char ID recovers full token from snapshot.
    r_det = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/betalinger/bankkobling/kontoer/{acct_id}"
        f"/transaksjoner/{quote(truncated, safe='')}/detaljer/oppdater",
    )
    assert r_det.status_code == 200, r_det.text
    assert r_det.json()["transaction_id"] == LONG_ENC_TX_ID
    assert strict_ztl.seen_detail_tx_ids == [LONG_ENC_TX_ID]

    # And the stored BankStatementLine row is healed for all subsequent reads.
    r_lines = client.get(f"/api/v1/companies/{comp_a['id']}/bank/linjer")
    assert r_lines.status_code == 200, r_lines.text
    assert r_lines.json()[0]["bank_reference"] == LONG_ENC_TX_ID


def test_alembic_migration_widens_bank_reference_and_guards_downgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    db_file = tmp_path / "mig_bank_ref.db"
    url = f"sqlite+aiosqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()

    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)

    command.upgrade(cfg, "o5e6f7a8b935")

    sync_engine = sa.create_engine(f"sqlite:///{db_file}")
    try:
        cols = {c["name"]: c for c in sa.inspect(sync_engine).get_columns("bank_statement_line")}
        assert isinstance(cols["bank_reference"]["type"], sa.Text)

        # Seed an oversized (>128 char) bank_reference row directly.
        with sync_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO bank_statement_line (id, company_id, statement_id, "
                    "bank_account_id, dedup_key, booking_date, amount, direction, currency, "
                    "bank_reference) "
                    "VALUES (1, 1, 1, 1, :dk, '2026-06-10', 100, 'inn', 'NOK', :ref)"
                ),
                {"dk": f"ref:{LONG_ENC_TX_ID}"[:160], "ref": LONG_ENC_TX_ID},
            )

        with pytest.raises(
            RuntimeError, match=r"Cannot narrow bank_statement_line\.bank_reference"
        ):
            command.downgrade(cfg, "n4d5e6f7a834")

        with sync_engine.begin() as conn:
            conn.execute(sa.text("UPDATE bank_statement_line SET bank_reference = 'short-ref'"))

        command.downgrade(cfg, "n4d5e6f7a834")
        cols_after = {
            c["name"]: c for c in sa.inspect(sync_engine).get_columns("bank_statement_line")
        }
        assert isinstance(cols_after["bank_reference"]["type"], sa.String)
    finally:
        sync_engine.dispose()
        get_settings.cache_clear()
