"""Regression tests for pass-7 audit of be-ledger-chart-dims."""

from __future__ import annotations

import secrets
from typing import Any, cast

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.koblinger.models import CommerceConnection
from tests.conftest import agent_header, write
from tests.test_cashflow_api import signed_in_company
from tests.test_kontoplan import add as add_account
from tests.test_kontoplan import in_app


def test_kontoplan_delete_guards_commerce_connection_config_accounts(client: TestClient) -> None:
    """Deleting a custom GL account referenced by a CommerceConnection is refused (409)."""
    company = signed_in_company(client)
    cid = int(company["id"])

    # Create a second company to verify the guard is strictly tenant-scoped.
    other_resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": int(company["organization_id"]),
            "orgnr": "910000012",
            "name": "Annet Selskap AS",
        },
    )
    assert other_resp.status_code == 201, other_resp.text
    other_cid = int(other_resp.json()["id"])

    # Add 4 custom accounts (one per GL account config key supported by CommerceConnection).
    cases = (
        ("default_income_account", "3055", "Nettbutikksalg"),
        ("default_payout_account", "1585", "Oppgjørskonto nettbutikk"),
        ("default_fee_account", "7775", "Gebyr nettbutikk"),
        ("bank_account_code", "1925", "Direktekoblet bank"),
    )
    account_ids: dict[str, int] = {}
    for _key, number, label in cases:
        resp = add_account(client, cid, number=number, description=label)
        assert resp.status_code == 201, resp.text
        acc = next(a for a in resp.json()["accounts"] if a["number"] == number)
        account_ids[number] = int(acc["id"])

    # Create the same custom account 3055 on the sibling company (should stay deletable).
    other_add = add_account(client, other_cid, number="3055", description="Annen 3055")
    assert other_add.status_code == 201, other_add.text
    other_acc_id = int(next(a for a in other_add.json()["accounts"] if a["number"] == "3055")["id"])

    async def _attach_connections(session: AsyncSession) -> None:
        session.add_all(
            [
                CommerceConnection(
                    company_id=cid,
                    public_id=secrets.token_urlsafe(16),
                    provider="shopify",
                    display_name="Min nettbutikk",
                    status="active",
                    auth_mode="api_key",
                    config_json={
                        "default_income_account": "3055",
                        "default_payout_account": "1585",
                        "default_fee_account": "7775",
                    },
                ),
                CommerceConnection(
                    company_id=cid,
                    public_id=secrets.token_urlsafe(16),
                    provider="bank_feed",
                    display_name="Min bankfeed",
                    status="paused",
                    auth_mode="api_key",
                    config_json={"bank_account_code": "1925"},
                ),
            ]
        )
        await session.flush()

    in_app(client, _attach_connections)

    # Every referenced account on company 1 is blocked with 409 account_in_use.
    for key, number, _label in cases:
        blocked = write(
            client, "DELETE", f"/api/v1/companies/{cid}/kontoplan/{account_ids[number]}"
        )
        assert blocked.status_code == 409, f"{key}/{number}: {blocked.status_code} {blocked.text}"
        assert blocked.json()["code"] == "account_in_use"
        assert "tredjepartstilkobling" in blocked.json()["detail"]

    # Sibling company's 3055 is unaffected and deletes cleanly.
    sibling_del = write(client, "DELETE", f"/api/v1/companies/{other_cid}/kontoplan/{other_acc_id}")
    assert sibling_del.status_code == 204, sibling_del.text

    # Once the connections are removed, all 4 accounts can be deleted cleanly.
    async def _remove_connections(session: AsyncSession) -> None:
        rows = list(
            await session.scalars(
                select(CommerceConnection).where(CommerceConnection.company_id == cid)
            )
        )
        for row in rows:
            await session.delete(row)
        await session.flush()

    in_app(client, _remove_connections)

    for _key, number, _label in cases:
        deleted = write(
            client, "DELETE", f"/api/v1/companies/{cid}/kontoplan/{account_ids[number]}"
        )
        assert deleted.status_code == 204, deleted.text


def test_agent_party_update_locks_company_with_for_no_key_update(
    client: TestClient, monkeypatch: Any
) -> None:
    """Agent PATCH /parties/{id} locks Company FOR NO KEY UPDATE (no FK FOR KEY SHARE deadlock)."""
    company = signed_in_company(client)
    cid = int(company["id"])

    # Issue an agent write key (enables agent access on the company automatically).
    agent_headers = agent_header(client, cid, scopes=("read", "write"))

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde AS", "email": "faktura@kunde.example"},
    )
    assert created.status_code == 201, created.text
    party_id = int(created.json()["id"])

    # Capture compiled PostgreSQL SQL for Company row-lock SELECTs issued during PATCH /parties.
    company_lock_sql: list[str] = []
    orig_scalar = AsyncSession.scalar

    pg_dialect = cast(Any, postgresql.dialect)()

    async def _recording_scalar(
        self: AsyncSession, statement: Any, *args: Any, **kwargs: Any
    ) -> Any:
        for_update_arg = getattr(statement, "_for_update_arg", None)
        if for_update_arg is not None:
            compiled = str(statement.compile(dialect=pg_dialect))
            if "FROM company" in compiled:
                company_lock_sql.append(compiled)
        return await orig_scalar(self, statement, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "scalar", _recording_scalar)

    resp = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde Oppdatert AS", "email": "ny@kunde.example"},
        headers=agent_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["name"] == "Kunde Oppdatert AS"
    assert company_lock_sql, "expected Company row lock during agent PATCH /parties"
    assert all("FOR NO KEY UPDATE" in sql for sql in company_lock_sql), company_lock_sql
    assert all("FOR UPDATE" not in sql for sql in company_lock_sql), company_lock_sql
