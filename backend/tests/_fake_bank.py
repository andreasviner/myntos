"""«Testbanken», a bank that exists only in the tests.

It shows what the next real bank needs: one adapter and its place in the registry.
Whatever Myntos does with a direct bank connection must work for this one too.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest

from myntos.domain.koblinger import adapters as registry
from myntos.domain.koblinger.adapters.bank import (
    BankConnectorAdapter,
    BankFeedAccount,
    BankFeedBalance,
    BankFeedBatch,
    BankFeedTransaction,
    bank_config_fields,
)
from myntos.domain.koblinger.adapters.base import (
    ConnectorFieldSpec,
    ConnectorManifest,
    fetch_bounded_bytes,
    parse_decimal_json,
)
from myntos.domain.koblinger.canonical import AuthMode, ConnectorCategory, EventKind
from myntos.domain.koblinger.errors import ConnectorAuthError, ConnectorSyncError
from myntos.domain.ledger.cashflow import CashFlowDirection

_NAME = "Testbanken"
_API = "https://api.testbanken.example/v1"


class FakeBankAdapter(BankConnectorAdapter):
    """Reads accounts, movements and balances from a made-up API."""

    api_version = "v1"
    manifest = ConnectorManifest(
        slug="testbanken",
        name=_NAME,
        category=ConnectorCategory.BANK,
        monogram="TB",
        tagline_nb="Banken i testene.",
        tagline_en="The bank in the tests.",
        description_nb="Finnes ikke.",
        description_en="Does not exist.",
        setup_steps_nb=("Lim inn nøkkelen.",),
        setup_steps_en=("Paste the key.",),
        auth_modes=(AuthMode.API_KEY,),
        supports_polling=True,
        supports_webhooks=False,
        default_event_kind=EventKind.SETTLEMENT,
        credential_fields=(
            ConnectorFieldSpec(
                key="api_key", label_nb="API-nøkkel", label_en="API key", kind="secret"
            ),
        ),
        config_fields=bank_config_fields(_NAME),
    )

    async def _get(self, path: str, credentials: dict[str, Any], client: httpx.AsyncClient) -> Any:
        status, body = await fetch_bounded_bytes(
            client,
            "GET",
            f"{_API}{path}",
            provider_name=_NAME,
            headers={"Authorization": f"Bearer {credentials['api_key']}"},
        )
        if status == 401:
            raise ConnectorAuthError(f"{_NAME} avviste API-nøkkelen")
        if status >= 400:
            raise ConnectorSyncError(f"{_NAME} svarte med HTTP {status} ved henting av kontoer")
        return parse_decimal_json(body, provider_name=_NAME)

    async def fetch_accounts(
        self, *, credentials: dict[str, Any], http_client: httpx.AsyncClient
    ) -> list[BankFeedAccount]:
        return [
            BankFeedAccount(
                account_number=row["number"],
                external_id=row["number"],
                name="Driftskonto",
                currency=row.get("currency", "NOK"),
            )
            for row in await self._get("/accounts", credentials, http_client)
        ]

    async def fetch_account_transactions(
        self,
        *,
        credentials: dict[str, Any],
        account: BankFeedAccount,
        start_date: date,
        end_date: date,
        http_client: httpx.AsyncClient,
    ) -> BankFeedBatch:
        rows = await self._get(f"/{account.external_id}/booked", credentials, http_client)
        return BankFeedBatch(
            booked=tuple(
                BankFeedTransaction(
                    id=row["id"],
                    booking_date=date.fromisoformat(row["date"]),
                    direction=(
                        CashFlowDirection.INN
                        if Decimal(row["amount"]) > 0
                        else CashFlowDirection.UT
                    ),
                    amount=abs(Decimal(row["amount"])),
                    message=row["text"],
                    raw=row,
                )
                for row in rows
                if start_date.isoformat() <= row["date"] <= end_date.isoformat()
            )
        )

    async def fetch_account_balance(
        self,
        *,
        credentials: dict[str, Any],
        account: BankFeedAccount,
        as_of_date: date,
        http_client: httpx.AsyncClient,
    ) -> BankFeedBalance | None:
        row = await self._get(
            f"/{account.external_id}/balance/{as_of_date.isoformat()}", credentials, http_client
        )
        return BankFeedBalance(
            as_of_date=date.fromisoformat(row["date"]),
            opening=None,
            closing=Decimal(row["booked"]),
        )


FAKE_BANK = FakeBankAdapter()


def register_fake_bank(monkeypatch: pytest.MonkeyPatch) -> None:
    """Add the bank to the registry for one test, the way its own line there would."""
    monkeypatch.setattr(registry, "_ALL_ADAPTERS", (*registry._ALL_ADAPTERS, FAKE_BANK))
    monkeypatch.setitem(registry.ADAPTERS_BY_SLUG, FAKE_BANK.manifest.slug, FAKE_BANK)
