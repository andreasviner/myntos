"""Unit and API tests for the Folio API v2 bank connector (#tilkoblinger -> /bank/)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.koblinger.adapters.bank import normalize_account_number
from myntos.domain.koblinger.adapters.folio import (
    FolioAdapter,
    _build_folio_url,
    _parse_decimal,
)
from myntos.domain.koblinger.canonical import AuthMode, ConnectorCategory
from myntos.domain.koblinger.errors import (
    ConnectorAuthError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from tests.conftest import register, write

ORGNR_A = "910000004"
ORGNR_B = "910000012"
ORGNR_C = "910000101"
# Valid mod-11 Norwegian bank account numbers for company setup.
ACCOUNT_A = "15062033158"
ACCOUNT_B = "86011117947"


def _create_company(
    client: TestClient,
    *,
    orgnr: str = ORGNR_A,
    email: str = "folio-owner@example.no",
    name: str = "Folio Test AS",
    bank_account: str = ACCOUNT_A,
) -> dict[str, Any]:
    session = register(client, email=email, organization_name=f"{name} konto")
    org_id = session["memberships"][0]["organization_id"]
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2026,
            "address_line": "Bankgata 4",
            "postal_code": "0150",
            "city": "Oslo",
            "vat_registered": True,
            "organisation_form": "AS",
            "bank_account": bank_account,
        },
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


def _sample_folio_accounts(account_number: str = ACCOUNT_A) -> dict[str, Any]:
    return {
        "accounts": [
            {
                "accountNumber": account_number,
                "balance": "45000.00",
                "balanceUpdatedAt": "2026-04-20T12:00:00Z",
                "matchingTransactionsAt": "2026-04-20T12:00:00Z",
                "completeTransactionsAt": "2026-04-20T12:00:00Z",
                "name": "Driftskonto",
                "type": "Operational",
            }
        ]
    }


def _sample_folio_transactions(
    account_number: str = ACCOUNT_A,
    *,
    extra_booked: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    booked: list[dict[str, Any]] = [
        # 1. Incoming customer payment with KID (unsigned positive per folio_api.yml)
        {
            "id": "457f0b7c-e3d6-44bf-9364-638b3d39dc7a",
            "eventId": "11111111-1111-4111-8111-111111111111",
            "description": "Innbetaling faktura 1042",
            "bookingDate": "2026-04-15",
            "kid": "1248103",
            "message": "Faktura 1042",
            "creditor": {"name": "Folio Test AS", "accountNumber": account_number},
            "debtor": {"name": "Kunde AS", "accountNumber": "98765432100"},
            "transactionAmount": {"amount": "12500.50", "currency": "NOK"},
            "currencyAmount": {"amount": "12500.50", "currency": "NOK"},
            "attachments": [],
            "complete": True,
        },
        # 2. Outgoing supplier payment (unsigned positive; debtor == our account; IBAN creditor)
        {
            "id": "8f1fc8d3-7900-4c05-8d67-f513ef760111",
            "eventId": "22222222-2222-4222-8222-222222222222",
            "paymentId": "33333333-3333-4333-8333-333333333333",
            "description": "Leverandørbetaling",
            "bookingDate": "2026-04-16",
            "message": "Kontorrekvisita april",
            "creditor": {"name": "Leverandør AS", "accountNumber": "NO9386011117947"},
            "debtor": {"name": "Folio Test AS", "accountNumber": account_number},
            "transactionAmount": {"amount": "3450.25", "currency": "NOK"},
            "currencyAmount": {"amount": "3450.25", "currency": "NOK"},
            "attachments": [],
            "purpose": "Kontorutstyr",
            "complete": True,
        },
        # 3. Outgoing card purchase with foreign currencyAmount (EUR -> NOK)
        {
            "id": "9a2bc4d5-1111-4222-8333-444455556666",
            "eventId": "44444444-4444-4444-8444-444444444444",
            "description": "Kortkjøp KAFFEBRENNERIET",
            "bookingDate": "2026-04-17",
            "cardAuthorization": {
                "cardId": "55555555-5555-4555-8555-555555555555",
                "merchantId": "66666666-6666-4666-8666-666666666666",
                "merchantName": "KAFFEBRENNERIET",
                "mcc": 5814,
                "terminalId": "14655964",
                "physicalTerminal": True,
                "currencyAmount": {"amount": "85.50", "currency": "EUR"},
            },
            "creditor": {},
            "debtor": {"name": "Folio Test AS", "accountNumber": account_number},
            "transactionAmount": {"amount": "987.65", "currency": "NOK"},
            "currencyAmount": {"amount": "85.50", "currency": "EUR"},
            "attachments": [],
            "purpose": "Kundemøte",
            "complete": False,
        },
        # 4. Outgoing fee with signed negative amount (defensive signed-amount handling)
        {
            "id": "c7e8f9a0-aaaa-4bbb-8ccc-ddddeeeeffff",
            "eventId": "77777777-7777-4777-8777-777777777777",
            "description": "Kontohold april",
            "bookingDate": "2026-04-18",
            "creditor": {"name": "Folio"},
            "debtor": {},
            "transactionAmount": {"amount": "-199.00", "currency": "NOK"},
            "currencyAmount": {"amount": "-199.00", "currency": "NOK"},
            "attachments": [],
            "complete": True,
        },
        # 5. Defensive unbooked entry inside booked array (missing bookingDate) -> skipped
        {
            "id": "deadbeef-0000-4000-8000-000000000001",
            "eventId": "88888888-8888-4888-8888-888888888888",
            "description": "Reservert kortkjøp",
            "creditor": {"name": "Hotell AS"},
            "debtor": {"accountNumber": account_number},
            "transactionAmount": {"amount": "2500.00", "currency": "NOK"},
            "currencyAmount": {"amount": "2500.00", "currency": "NOK"},
            "attachments": [],
            "complete": False,
        },
        # 6. Defensive pending status entry inside booked array -> skipped
        {
            "id": "deadbeef-0000-4000-8000-000000000002",
            "eventId": "99999999-9999-4999-8999-999999999999",
            "status": "pending",
            "description": "Ubokført reservasjon",
            "bookingDate": "2026-04-19",
            "creditor": {"name": "Flyselskap"},
            "debtor": {"accountNumber": account_number},
            "transactionAmount": {"amount": "1800.00", "currency": "NOK"},
            "currencyAmount": {"amount": "1800.00", "currency": "NOK"},
            "attachments": [],
            "complete": False,
        },
    ]
    if extra_booked:
        booked.extend(extra_booked)

    return {
        "transactions": {
            "booked": booked,
            # Pending reservation list must be skipped cleanly and counted
            "pending": [
                {
                    "id": "pending-1111-4111-8111-111111111111",
                    "description": "Reservert beløp",
                    "transactionAmount": {"amount": "500.00", "currency": "NOK"},
                }
            ],
        },
        "includes": {
            "merchants": [
                {
                    "id": "66666666-6666-4666-8666-666666666666",
                    "name": "Kaffebrenneriet Oslo",
                }
            ]
        },
    }


def _mock_folio_client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# --- Unit tests for FolioAdapter ---------------------------------------------


def test_folio_adapter_validation_and_host_pinning() -> None:
    adapter = FolioAdapter()
    assert adapter.manifest.slug == "folio"
    assert adapter.manifest.category is ConnectorCategory.BANK
    assert adapter.manifest.monogram == "FO"
    assert adapter.manifest.auth_modes == (AuthMode.API_KEY,)
    assert adapter.manifest.supports_polling is True
    assert adapter.manifest.supports_webhooks is False

    # Normalizes formatted BBAN and Norwegian IBAN
    assert normalize_account_number("1506.20.33158") == ACCOUNT_A
    assert normalize_account_number("NO93 1506 2033 158") == ACCOUNT_A
    creds, cfg = adapter.validate_inputs(
        auth_mode=AuthMode.API_KEY,
        credentials={"api_key": "folio_live_key_123"},
        config={"account_number": "1506.20.33158", "bank_account_code": "1921"},
    )
    assert creds == {"api_key": "folio_live_key_123"}
    assert cfg == {"account_number": ACCOUNT_A, "bank_account_code": "1921"}

    # Blank account_number allowed; bank_account_code defaults to 1920
    _, default_cfg = adapter.validate_inputs(
        auth_mode=AuthMode.API_KEY,
        credentials={"api_key": "folio_live_key_123"},
        config={},
    )
    assert "account_number" not in default_cfg
    assert default_cfg["bank_account_code"] == "1920"

    # Rejects invalid account_number & bank_account_code
    with pytest.raises(InvalidConnectorConfigError):
        adapter.validate_inputs(
            auth_mode=AuthMode.API_KEY,
            credentials={"api_key": "folio_live_key_123"},
            config={"account_number": "12345"},
        )
    with pytest.raises(InvalidConnectorConfigError):
        adapter.validate_inputs(
            auth_mode=AuthMode.API_KEY,
            credentials={"api_key": "folio_live_key_123"},
            config={"bank_account_code": "192"},
        )

    # Host pinning rejects traversal or non-relative paths
    assert _build_folio_url("/accounts") == "https://api.folio.no/v2/accounts"
    with pytest.raises(ConnectorSyncError):
        _build_folio_url("https://evil.example/accounts")
    with pytest.raises(ConnectorSyncError):
        _build_folio_url("/../admin")

    # Decimal parser strictly rejects floats and booleans
    assert _parse_decimal("1234.56", field_name="amount") == Decimal("1234.56")
    with pytest.raises(ConnectorSyncError):
        _parse_decimal(12.34, field_name="amount")
    with pytest.raises(ConnectorSyncError):
        _parse_decimal(True, field_name="amount")


@pytest.mark.asyncio
async def test_folio_adapter_fetch_methods_and_error_mapping() -> None:
    adapter = FolioAdapter()
    seen_auth: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.scheme == "https"
        assert req.url.host == "api.folio.no"
        seen_auth.append(req.headers.get("authorization", ""))
        if req.url.path == "/v2/accounts":
            return httpx.Response(200, json=_sample_folio_accounts(ACCOUNT_A))
        if req.url.path == f"/v2/accounts/{ACCOUNT_A}/transactions":
            assert req.url.params["startDate"] == "2026-04-01"
            assert req.url.params["endDate"] == "2026-04-20"
            return httpx.Response(200, json=_sample_folio_transactions(ACCOUNT_A))
        if req.url.path == f"/v2/accounts/{ACCOUNT_A}/balance/2026-04-20":
            return httpx.Response(
                200, json={"incomingBalance": "37136.40", "outgoingBalance": "45000.00"}
            )
        return httpx.Response(404)

    async with _mock_folio_client(handler) as http_client:
        test_res = await adapter.test_connection(
            credentials={"api_key": "folio_secret_token"},
            config={},
            http_client=http_client,
        )
        assert test_res.ok is True
        assert "1 konto funnet" in test_res.message_nb
        assert "1 account found" in test_res.message_en
        assert "1506.20.33158" in test_res.message_nb

        [account] = await adapter.fetch_accounts(
            credentials={"api_key": "folio_secret_token"}, http_client=http_client
        )
        assert account.account_number == ACCOUNT_A
        batch = await adapter.fetch_account_transactions(
            credentials={"api_key": "folio_secret_token"},
            account=account,
            start_date=date(2026, 4, 1),
            end_date=date(2026, 4, 20),
            http_client=http_client,
        )
        assert len(batch.booked) == 4
        assert batch.skipped_unbooked == 3
        assert batch.booked[0].direction is CashFlowDirection.INN
        assert batch.booked[0].amount == Decimal("12500.50")
        assert batch.booked[0].kid == "1248103"
        assert batch.booked[1].direction is CashFlowDirection.UT
        assert batch.booked[1].amount == Decimal("3450.25")
        assert batch.booked[2].direction is CashFlowDirection.UT
        assert batch.booked[2].amount == Decimal("987.65")
        assert batch.booked[2].original_currency == "EUR"
        assert batch.booked[2].original_amount == Decimal("85.50")
        assert batch.booked[2].counterparty_name == "Kaffebrenneriet Oslo"
        assert batch.booked[3].direction is CashFlowDirection.UT
        assert batch.booked[3].amount == Decimal("199.00")

        bal = await adapter.fetch_account_balance(
            credentials={"api_key": "folio_secret_token"},
            account=account,
            as_of_date=date(2026, 4, 20),
            http_client=http_client,
        )
        assert bal is not None
        assert bal.opening == Decimal("37136.40")
        assert bal.closing == Decimal("45000.00")

    assert all(hdr == "Bearer folio_secret_token" for hdr in seen_auth)

    # 401 -> ConnectorAuthError; 503 -> ConnectorSyncError
    async with _mock_folio_client(lambda _: httpx.Response(401)) as auth_fail_client:
        with pytest.raises(ConnectorAuthError):
            await adapter.test_connection(
                credentials={"api_key": "bad_key"},
                config={},
                http_client=auth_fail_client,
            )

    async with _mock_folio_client(lambda _: httpx.Response(503)) as server_err_client:
        with pytest.raises(ConnectorSyncError):
            await adapter.test_connection(
                credentials={"api_key": "valid_key"},
                config={},
                http_client=server_err_client,
            )


# --- API & end-to-end bank sync tests ----------------------------------------


def test_folio_catalog_connection_test_and_secret_redaction(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _create_company(client, email="folio-cat@example.no")
    cid = company["id"]

    # Catalog includes Folio under category "bank" (NB and EN)
    cat_nb = client.get(f"/api/v1/companies/{cid}/koblinger/katalog")
    assert cat_nb.status_code == 200, cat_nb.text
    folio_nb = next((p for p in cat_nb.json()["providers"] if p["slug"] == "folio"), None)
    assert folio_nb is not None
    assert folio_nb["name"] == "Folio"
    assert folio_nb["category"] == "bank"
    assert folio_nb["monogram"] == "FO"
    assert folio_nb["auth_modes"] == ["api_key"]
    assert folio_nb["supports_polling"] is True
    assert folio_nb["supports_webhooks"] is False
    assert [f["key"] for f in folio_nb["credential_fields"]] == ["api_key"]
    assert [f["key"] for f in folio_nb["config_fields"]] == [
        "account_number",
        "bank_account_code",
    ]

    cat_en = client.get(
        f"/api/v1/companies/{cid}/koblinger/katalog",
        headers={"Accept-Language": "en"},
    )
    assert cat_en.status_code == 200
    folio_en = next(p for p in cat_en.json()["providers"] if p["slug"] == "folio")
    assert folio_en["credential_fields"][0]["label"] == "Folio API key"

    # Mock live connection test: 401 fails cleanly
    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: _mock_folio_client(lambda _: httpx.Response(401)),
    )
    failed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "folio",
            "credentials": {"api_key": "folio_invalid_secret"},
            "verify_connection": True,
        },
    )
    assert failed.status_code == 400, failed.text
    assert failed.json()["code"] == "connector_auth"
    assert "folio_invalid_secret" not in failed.text

    # Mock live connection test: 200 succeeds and NEVER leaks api_key
    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: _mock_folio_client(
            lambda req: (
                httpx.Response(200, json=_sample_folio_accounts(ACCOUNT_A))
                if req.url.path == "/v2/accounts"
                else httpx.Response(404)
            )
        ),
    )
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "folio",
            "display_name": "Folio Bedrift",
            "credentials": {"api_key": "folio_super_secret_abc"},
            "config": {"account_number": "1506.20.33158", "bank_account_code": "1920"},
            "verify_connection": True,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["connection"]["provider"] == "folio"
    assert body["connection"]["category"] == "bank"
    assert body["connection"]["has_credentials"] is True
    assert body["connection"]["config"]["account_number"] == ACCOUNT_A
    assert body["webhook_secret"] is None
    assert body["test_result"]["ok"] is True
    assert "folio_super_secret_abc" not in created.text

    listed = client.get(f"/api/v1/companies/{cid}/koblinger")
    assert listed.status_code == 200
    assert "folio_super_secret_abc" not in listed.text


def test_folio_sync_creates_bank_lines_deduplicates_skips_pending_and_isolates_companies(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company_a = _create_company(
        client, orgnr=ORGNR_A, email="folio-sync-a@example.no", name="Folio Alpha AS"
    )
    cid_a = company_a["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/koblinger",
        json={
            "provider": "folio",
            "display_name": "Folio Driftskonto",
            "credentials": {"api_key": "folio_live_secret_xyz"},
            "verify_connection": False,
        },
    )
    assert created.status_code == 201, created.text
    conn_id = created.json()["connection"]["id"]

    tx_payload = _sample_folio_transactions(ACCOUNT_A)
    closing_bal = "45000.00"

    def folio_handler(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "api.folio.no"
        assert req.headers.get("authorization") == "Bearer folio_live_secret_xyz"
        if req.url.path == "/v2/accounts":
            return httpx.Response(200, json=_sample_folio_accounts(ACCOUNT_A))
        if req.url.path == f"/v2/accounts/{ACCOUNT_A}/transactions":
            return httpx.Response(200, json=tx_payload)
        if req.url.path.startswith(f"/v2/accounts/{ACCOUNT_A}/balance/"):
            return httpx.Response(
                200,
                json={"incomingBalance": "37136.40", "outgoingBalance": closing_bal},
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: _mock_folio_client(folio_handler),
    )

    # First sync writes booked transactions directly into /bank/
    sync_1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/koblinger/{conn_id}/synkroniser",
        json={"since": "2026-04-01", "until": "2026-04-20"},
    )
    assert sync_1.status_code == 200, sync_1.text
    s1 = sync_1.json()
    assert s1["fetched_count"] == 4
    assert s1["created_count"] == 4
    assert s1["duplicate_count"] == 0
    assert s1["auto_booked_count"] == 0
    assert s1["needs_review_count"] == 0
    assert s1["skipped_unbooked_count"] == 3
    assert len(s1["statement_ids"]) == 1
    assert s1["warnings"] == []
    assert "folio_live_secret_xyz" not in sync_1.text

    # Zero CommerceEvent rows staged on /oppgjor/
    events_resp = client.get(f"/api/v1/companies/{cid_a}/koblinger/hendelser?status=all")
    assert events_resp.status_code == 200
    assert events_resp.json()["events"] == []

    # Statement appears on /bank/kontoutskrifter with verified Decimal balances
    stmts_resp = client.get(f"/api/v1/companies/{cid_a}/bank/kontoutskrifter")
    assert stmts_resp.status_code == 200, stmts_resp.text
    stmts = stmts_resp.json()
    assert len(stmts) == 1
    stmt = stmts[0]
    assert stmt["camt_version"] == "folio-v2"
    assert stmt["account"] == ACCOUNT_A
    assert stmt["has_verified_balance"] is True
    assert Decimal(stmt["closing_balance"]) == Decimal("45000.00")
    # net = +12500.50 - 3450.25 - 987.65 - 199.00 = +7863.60 -> opening = 37136.40
    assert Decimal(stmt["opening_balance"]) == Decimal("37136.40")
    assert stmt["lines_new"] == 4
    assert stmt["lines_known"] == 0

    # All 4 booked lines appear on /bank/linjer with exact Decimal amounts, KID & counterparty
    lines_resp = client.get(f"/api/v1/companies/{cid_a}/bank/linjer")
    assert lines_resp.status_code == 200, lines_resp.text
    lines = lines_resp.json()
    assert len(lines) == 4
    by_ref = {line["bank_reference"]: line for line in lines}
    assert set(by_ref) == {
        "457f0b7c-e3d6-44bf-9364-638b3d39dc7a",
        "8f1fc8d3-7900-4c05-8d67-f513ef760111",
        "9a2bc4d5-1111-4222-8333-444455556666",
        "c7e8f9a0-aaaa-4bbb-8ccc-ddddeeeeffff",
    }

    in_line = by_ref["457f0b7c-e3d6-44bf-9364-638b3d39dc7a"]
    assert in_line["direction"] == "inn"
    assert Decimal(in_line["amount"]) == Decimal("12500.50")
    assert in_line["kid"] == "1248103"
    assert in_line["counterparty_name"] == "Kunde AS"
    assert in_line["remittance"] == "Faktura 1042"

    out_line = by_ref["8f1fc8d3-7900-4c05-8d67-f513ef760111"]
    assert out_line["direction"] == "ut"
    assert Decimal(out_line["amount"]) == Decimal("3450.25")
    assert out_line["counterparty_name"] == "Leverandør AS"
    assert out_line["remittance"] == "Kontorrekvisita april"

    card_line = by_ref["9a2bc4d5-1111-4222-8333-444455556666"]
    assert card_line["direction"] == "ut"
    assert Decimal(card_line["amount"]) == Decimal("987.65")
    assert card_line["counterparty_name"] == "Kaffebrenneriet Oslo"
    assert "(EUR 85.50)" in (card_line["additional_info"] or "")

    fee_line = by_ref["c7e8f9a0-aaaa-4bbb-8ccc-ddddeeeeffff"]
    assert fee_line["direction"] == "ut"
    assert Decimal(fee_line["amount"]) == Decimal("199.00")
    assert fee_line["counterparty_name"] == "Folio"

    # Archived Folio JSON snapshot is downloadable byte-for-byte via /bank/kontoutskrifter/{id}/fil
    dl_resp = client.get(f"/api/v1/companies/{cid_a}/bank/kontoutskrifter/{stmt['id']}/fil")
    assert dl_resp.status_code == 200, dl_resp.text
    archived_payload = json.loads(dl_resp.content)
    assert archived_payload["provider"] == "folio"
    assert archived_payload["api_version"] == "v2"
    assert len(archived_payload["booked_transactions"]) == 4

    # Bank-to-GL balance comparison sees Folio's verified closing balance
    saldo_resp = client.get(f"/api/v1/companies/{cid_a}/betalinger/kontoavstemming")
    assert saldo_resp.status_code == 200, saldo_resp.text
    saldo_accounts = saldo_resp.json()
    assert len(saldo_accounts) == 1
    assert Decimal(saldo_accounts[0]["statement_closing_balance"]) == Decimal("45000.00")

    # Connection health updated cleanly
    conn_list = client.get(f"/api/v1/companies/{cid_a}/koblinger").json()["connections"]
    assert conn_list[0]["last_sync_status"] == "ok"
    assert conn_list[0]["last_synced_at"] is not None
    assert conn_list[0]["last_error_code"] is None

    # Idempotent re-sync over exact same window creates 0 duplicates and 0 extra statements
    sync_2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/koblinger/{conn_id}/synkroniser",
        json={"since": "2026-04-01", "until": "2026-04-20"},
    )
    assert sync_2.status_code == 200, sync_2.text
    s2 = sync_2.json()
    assert s2["fetched_count"] == 4
    assert s2["created_count"] == 0
    assert s2["duplicate_count"] == 4
    assert len(client.get(f"/api/v1/companies/{cid_a}/bank/linjer").json()) == 4
    assert len(client.get(f"/api/v1/companies/{cid_a}/bank/kontoutskrifter").json()) == 1

    # Overlapping re-sync with 1 brand new transaction inserts ONLY the 1 new line
    tx_payload = _sample_folio_transactions(
        ACCOUNT_A,
        extra_booked=[
            {
                "id": "e1f2a3b4-1234-4567-8901-abcdef123456",
                "eventId": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                "description": "Ny betaling",
                "bookingDate": "2026-04-21",
                "creditor": {"name": "Folio Test AS", "accountNumber": ACCOUNT_A},
                "debtor": {"name": "Ny Kunde AS", "accountNumber": "12345678901"},
                "transactionAmount": {"amount": "500.00", "currency": "NOK"},
                "currencyAmount": {"amount": "500.00", "currency": "NOK"},
                "attachments": [],
                "complete": True,
            }
        ],
    )
    closing_bal = "45500.00"
    sync_3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/koblinger/{conn_id}/synkroniser",
        json={"since": "2026-04-15", "until": "2026-04-21"},
    )
    assert sync_3.status_code == 200, sync_3.text
    s3 = sync_3.json()
    assert s3["fetched_count"] == 5
    assert s3["created_count"] == 1
    assert s3["duplicate_count"] == 4
    assert len(client.get(f"/api/v1/companies/{cid_a}/bank/linjer").json()) == 5

    # Company isolation: Company B cannot access Company A's connection or synced bank lines
    other = TestClient(client.app, base_url=str(client.base_url))
    company_b = _create_company(
        other,
        orgnr=ORGNR_B,
        email="folio-sync-b@example.no",
        name="Folio Beta AS",
        bank_account=ACCOUNT_B,
    )
    cid_b = company_b["id"]
    assert other.get(f"/api/v1/companies/{cid_a}/koblinger").status_code == 404
    assert (
        write(
            other,
            "POST",
            f"/api/v1/companies/{cid_a}/koblinger/{conn_id}/synkroniser",
            json={},
        ).status_code
        == 404
    )
    assert other.get(f"/api/v1/companies/{cid_b}/bank/linjer").json() == []
    assert other.get(f"/api/v1/companies/{cid_b}/bank/kontoutskrifter").json() == []


def test_folio_fallback_matching_ambiguous_warning_and_sync_auth_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _create_company(
        client,
        orgnr=ORGNR_C,
        email="folio-fallback@example.no",
        name="Folio Fallback AS",
        bank_account=ACCOUNT_A,
    )
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "folio",
            "credentials": {"api_key": "folio_key_fallback"},
            "config": {"bank_account_code": "1920"},
            "verify_connection": False,
        },
    )
    assert created.status_code == 201, created.text
    conn_id = created.json()["connection"]["id"]

    # Case 1: Single Folio account with a different BBAN falls back cleanly to single 1920 account
    other_folio_acc = "36060000000"

    def single_fallback_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v2/accounts":
            return httpx.Response(200, json=_sample_folio_accounts(other_folio_acc))
        if req.url.path == f"/v2/accounts/{other_folio_acc}/transactions":
            return httpx.Response(
                200,
                json={
                    "transactions": {
                        "booked": [
                            {
                                "id": "fb-1111-4111-8111-111111111111",
                                "eventId": "fb-2222-4222-8222-222222222222",
                                "description": "Fallback innbetaling",
                                "bookingDate": "2026-04-10",
                                "creditor": {"accountNumber": other_folio_acc},
                                "debtor": {"name": "Betaler AS"},
                                "transactionAmount": {"amount": "750.00", "currency": "NOK"},
                                "currencyAmount": {"amount": "750.00", "currency": "NOK"},
                                "attachments": [],
                                "complete": True,
                            }
                        ]
                    }
                },
            )
        if req.url.path.startswith(f"/v2/accounts/{other_folio_acc}/balance/"):
            return httpx.Response(404)
        return httpx.Response(404)

    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: _mock_folio_client(single_fallback_handler),
    )
    fb_sync = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser",
        json={"since": "2026-04-01", "until": "2026-04-15"},
    )
    assert fb_sync.status_code == 200, fb_sync.text
    assert fb_sync.json()["created_count"] == 1
    assert fb_sync.json()["warnings"] == []
    stmts = client.get(f"/api/v1/companies/{cid}/bank/kontoutskrifter").json()
    # 404 on balance endpoint for historical date -> has_verified_balance=False (never fabricated!)
    assert stmts[0]["has_verified_balance"] is False

    # Case 2: Multiple unmatched Folio accounts -> skipped cleanly with warning (Rule 12)
    def ambiguous_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v2/accounts":
            return httpx.Response(
                200,
                json={
                    "accounts": [
                        {
                            "accountNumber": "36060000001",
                            "balance": "1000.00",
                            "balanceUpdatedAt": "2026-04-20T12:00:00Z",
                            "matchingTransactionsAt": "2026-04-20T12:00:00Z",
                            "completeTransactionsAt": "2026-04-20T12:00:00Z",
                            "name": "Drift 1",
                            "type": "Operational",
                        },
                        {
                            "accountNumber": "36060000002",
                            "balance": "2000.00",
                            "balanceUpdatedAt": "2026-04-20T12:00:00Z",
                            "matchingTransactionsAt": "2026-04-20T12:00:00Z",
                            "completeTransactionsAt": "2026-04-20T12:00:00Z",
                            "name": "Skattetrekk",
                            "type": "Tax",
                        },
                    ]
                },
            )
        if req.url.path.endswith("/transactions"):
            return httpx.Response(200, json={"transactions": {"booked": []}})
        return httpx.Response(404)

    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: _mock_folio_client(ambiguous_handler),
    )
    amb_sync = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser",
        json={"since": "2026-04-15", "until": "2026-04-20"},
    )
    assert amb_sync.status_code == 200, amb_sync.text
    amb_body = amb_sync.json()
    assert amb_body["created_count"] == 0
    assert amb_body["needs_review_count"] == 2
    assert len(amb_body["warnings"]) == 2
    conn_row = client.get(f"/api/v1/companies/{cid}/koblinger").json()["connections"][0]
    assert conn_row["last_sync_status"] == "partial"
    assert conn_row["last_error_code"] == "unmatched_bank_account"

    # Case 3: 401 during sync persists connection status="error"
    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: _mock_folio_client(lambda _: httpx.Response(401)),
    )
    err_sync = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser",
        json={"since": "2026-04-15", "until": "2026-04-20"},
    )
    assert err_sync.status_code == 400
    assert err_sync.json()["code"] == "connector_auth"
    conn_after = client.get(f"/api/v1/companies/{cid}/koblinger").json()["connections"][0]
    assert conn_after["status"] == "error"
    assert conn_after["last_sync_status"] == "error"
    assert conn_after["last_error_code"] == "connector_auth"
    assert json.dumps(conn_after).find("folio_key_fallback") == -1
