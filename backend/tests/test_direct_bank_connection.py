"""A bank that is connected directly works everywhere, whichever bank it is.

«Testbanken» exists only in these tests: one adapter and its place in the registry. It
goes the whole way, from the catalogue to every page that reads bank data. The last tests
keep connectors out of the rest of the code, so the next real bank needs nothing more.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import myntos
from myntos import ext
from myntos.api.v1 import companies as companies_api
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import oslo_today
from myntos.domain.bank.service import BankAccountSource, BankDataLevel, bank_account_sources
from myntos.domain.bank.smart_suggestions import _is_norwegian_bank
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.koblinger.adapters import BankConnectorAdapter, list_adapters
from myntos.domain.koblinger.canonical import ConnectorCategory
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.setup import SetupDeploymentCapabilities
from tests._connector_names import connector_names_in
from tests._fake_bank import FAKE_BANK, register_fake_bank
from tests.conftest import register, write

ACCOUNT = "15062033158"
OTHER_ACCOUNT = "86011117947"
SECRET = "testbanken_secret_key"
NAME = FAKE_BANK.manifest.name


def _bank_api(
    *,
    account: str = ACCOUNT,
    booked: Callable[[], list[dict[str, Any]]] = list,
    balance: str = "9250.00",
    answers_only_for: date | None = None,
) -> Callable[[httpx.Request], httpx.Response]:
    """The made-up bank. It gives the balance of the day asked for, or of one day only."""

    def answer(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1")
        if path == "/accounts":
            return httpx.Response(200, json=[{"number": account}])
        if path == f"/{account}/booked":
            return httpx.Response(200, json=booked())
        day = answers_only_for.isoformat() if answers_only_for else path.rpartition("/")[2]
        return httpx.Response(200, json={"date": day, "booked": balance})

    return answer


def _movements(day: date) -> list[dict[str, Any]]:
    return [
        {"id": "T-1", "date": day.isoformat(), "amount": "9500.00", "text": "Betaling fra kunde"},
        {"id": "T-2", "date": day.isoformat(), "amount": "-250.00", "text": "Kontorrekvisita"},
    ]


@pytest.fixture
def bank(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Registers the bank, and lets a test decide what it answers."""
    register_fake_bank(monkeypatch)

    def answers(handler: Callable[[httpx.Request], httpx.Response]) -> None:
        monkeypatch.setattr(
            koblinger_sync,
            "build_connector_http_client",
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    return answers


def _company(client: TestClient) -> int:
    session = register(client, email="eier@example.no", organization_name="Testkontoen")
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": "910000004",
            "name": "Testselskapet AS",
            "first_financial_year": oslo_today().year,
            "address_line": "Bankgata 4",
            "postal_code": "0150",
            "city": "Oslo",
            "organisation_form": "AS",
            "bank_account": ACCOUNT,
        },
    )
    assert created.status_code == 201, created.text
    return int(created.json()["id"])


def _connect(client: TestClient, company_id: int, **body: Any) -> httpx.Response:
    response: httpx.Response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/koblinger",
        json={"provider": FAKE_BANK.manifest.slug, "credentials": {"api_key": SECRET}, **body},
    )
    return response


def _sync(
    client: TestClient, company_id: int, connection_id: int, *, until: date, language: str = "nb"
) -> httpx.Response:
    response: httpx.Response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/koblinger/{connection_id}/synkroniser",
        json={"since": (until - timedelta(days=10)).isoformat(), "until": until.isoformat()},
        headers={"Accept-Language": language},
    )
    return response


def _sources(client: TestClient, company_id: int) -> tuple[BankAccountSource, ...]:
    async def read() -> tuple[BankAccountSource, ...]:
        sessions: async_sessionmaker[AsyncSession] = client.app.dependency_overrides[  # type: ignore[attr-defined]
            get_import_sessions
        ]()
        async with sessions() as db:
            company = await db.get(Company, company_id)
            assert company is not None
            return await bank_account_sources(db, company=company)

    return asyncio.run(read())


def test_a_new_bank_works_everywhere_bank_data_is_read(
    client: TestClient, bank: Callable[..., None], monkeypatch: pytest.MonkeyPatch
) -> None:
    today = oslo_today()
    company_id = _company(client)
    base = f"/api/v1/companies/{company_id}"

    providers = client.get(f"{base}/koblinger/katalog").json()["providers"]
    listed = next(p for p in providers if p["name"] == NAME)
    assert (listed["slug"], listed["category"]) == (FAKE_BANK.manifest.slug, "bank")

    bank(_bank_api(booked=lambda: _movements(today)))
    connected = _connect(client, company_id, verify_connection=True)
    assert connected.status_code == 201, connected.text
    assert connected.json()["test_result"]["ok"] is True
    connection_id = connected.json()["connection"]["id"]

    synced = _sync(client, company_id, connection_id, until=today)
    assert synced.status_code == 200, synced.text
    assert (synced.json()["created_count"], synced.json()["warnings"]) == (2, [])
    assert SECRET not in connected.text + synced.text

    # /bank/: the lines, the balance, and the archived answer as a file that can be opened.
    statement = client.get(f"{base}/bank/kontoutskrifter").json()[0]
    assert statement["camt_version"] == FAKE_BANK.statement_format
    assert statement["has_verified_balance"] is True
    assert Decimal(statement["closing_balance"]) == Decimal("9250.00")
    lines = client.get(f"{base}/bank/linjer").json()
    assert {line["remittance"] for line in lines} == {"Betaling fra kunde", "Kontorrekvisita"}
    archived = client.get(f"{base}/bank/kontoutskrifter/{statement['id']}/fil")
    assert ".json" in archived.headers["content-disposition"]
    assert archived.json()["provider"] == FAKE_BANK.manifest.slug

    (source,) = _sources(client, company_id)
    assert source.level is BankDataLevel.TILKOBLET
    assert (source.balance, source.balance_date) == (Decimal("9250.00"), today)
    assert (source.source_name, source.lines_through) == (NAME, today)

    # The forecast can start from the balance in the bank.
    forecast = client.get(f"{base}/likviditet", params={"bruk_banksaldo": "true"}).json()
    assert forecast["opening_balance_source"] == "live_bank"
    assert Decimal(forecast["opening_balance"]) == Decimal("9250.00")
    (account,) = forecast["live_bank_accounts"]
    assert account["connected_account_id"] is None
    assert (account["name"], account["balance_date"]) == (NAME, today.isoformat())

    # The reconciliation compares the ledger with the bank's own figure.
    report = client.get(f"{base}/avstemming").json()
    check = next(item for item in report["checks"] if item["code"] == "bank")
    assert Decimal(check["reference_balance"]) == Decimal("9250.00")

    # The client overview counts the account without calling it PSD2.
    client_row = client.get("/api/v1/klienter").json()["clients"][0]
    assert (client_row["direct_bank_accounts"], client_row["psd2_connected_accounts"]) == (1, 0)
    assert client_row["direct_bank_last_synced_at"] is not None

    # The setup list says the bank is connected, also on a plan without PSD2.
    monkeypatch.setattr(
        companies_api,
        "_setup_capabilities",
        lambda: SetupDeploymentCapabilities(
            idporten_available=False,
            peppol_available=False,
            systemuser_available=False,
            open_banking_available=True,
        ),
    )
    for psd2_allowed in (False, True):

        async def policy(*_: Any, allowed: bool = psd2_allowed, **__: Any) -> Any:
            return ext.OpenBankingPlanPolicy(allowed=allowed, plan_code="start")

        monkeypatch.setattr(ext, "open_banking_plan_policy", policy)
        steps = client.get(f"{base}/oppsett").json()["steps"]
        step = next(item for item in steps if item["code"] == "bankintegrasjon")
        assert (step["status"], step["status_note"]) == ("ferdig", f"Tilkoblet: {NAME}")
        assert step["href"] == "/organisasjon/#tilkoblinger"
        pending = client.get("/api/v1/companies").json()[0]["setup_pending_steps"]
        assert "bankintegrasjon" not in pending


def test_a_new_bank_is_recognised_on_a_bank_line(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not _is_norwegian_bank(f"{NAME} AS")
    register_fake_bank(monkeypatch)
    assert _is_norwegian_bank(f"{NAME} AS")


def test_errors_carry_the_name_of_the_bank_in_both_languages(
    client: TestClient, bank: Callable[..., None]
) -> None:
    today = oslo_today()
    company_id = _company(client)
    bank(_bank_api(account=OTHER_ACCOUNT))
    connected = _connect(client, company_id, config={"account_number": ACCOUNT})
    connection_id = connected.json()["connection"]["id"]

    expected = {
        "nb": f"Fant ikke kontonummer 1506.20.33158 i {NAME} (fant: 8601.11.17947)",
        "en": f"Account number 1506.20.33158 was not found in {NAME} (found: 8601.11.17947).",
    }
    for language, text in expected.items():
        refused = _sync(client, company_id, connection_id, until=today, language=language)
        assert refused.status_code == 400, refused.text
        assert refused.json()["detail"] == text

    bank(lambda _: httpx.Response(500))
    failed = _sync(client, company_id, connection_id, until=today, language="en")
    assert failed.json()["detail"] == f"{NAME} responded with HTTP 500 while fetching accounts."


def test_a_past_end_date_never_gets_the_balance_of_today(
    client: TestClient, bank: Callable[..., None]
) -> None:
    today = oslo_today()
    past = today - timedelta(days=30)
    company_id = _company(client)

    # A bank that only knows the balance of today says nothing about an earlier day.
    bank(_bank_api(booked=lambda: _movements(past), answers_only_for=today))
    connection_id = _connect(client, company_id).json()["connection"]["id"]
    synced = _sync(client, company_id, connection_id, until=past)
    assert synced.status_code == 200, synced.text
    statements = client.get(f"/api/v1/companies/{company_id}/bank/kontoutskrifter").json()
    assert [row["has_verified_balance"] for row in statements] == [False]
    (source,) = _sources(client, company_id)
    assert (source.balance, source.balance_date, source.lines_through) == (None, None, past)


def test_every_bank_in_the_registry_follows_the_general_bank_adapter() -> None:
    for adapter in list_adapters():
        is_bank = adapter.manifest.category is ConnectorCategory.BANK
        assert isinstance(adapter, BankConnectorAdapter) is is_bank, adapter.manifest.slug


# Where a provider's name is knowledge about a file or a text, not about a connection:
# reading an exported file, recognising words on a bank line, and the help catalogue.
_NAMES_ALLOWED_IN = (
    "domain/koblinger/adapters/",
    "domain/oppgjor/parsers/",
    "domain/oppgjor/zreport.py",
    "domain/bank/csv_import.py",
    "domain/bank/pdf_import.py",
    "domain/bank/smart_suggestions.py",
    "domain/kontohjelp/",
    "domain/ledger/cashflow_import/",
    "domain/skatt_ekstra/regneark_import/",
)


def test_no_other_code_singles_out_a_connector() -> None:
    root = Path(myntos.__file__).parent
    assert connector_names_in(root, allowed=_NAMES_ALLOWED_IN) == [], (
        "Ask the connector's manifest or adapter instead of comparing with its slug, "
        "see docs/integrations/bank.md"
    )


def test_the_test_bank_is_known_only_to_the_tests() -> None:
    root = Path(myntos.__file__).parent
    assert [
        path
        for path in root.rglob("*.py")
        if FAKE_BANK.manifest.slug in path.read_text(encoding="utf-8").casefold()
    ] == []
