"""Pass 10 audit regression tests for chart of accounts, dimensions, and parties."""

from __future__ import annotations

from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.ledger import dimensions, kontoplan, parties
from myntos.domain.ledger.errors import AccountNotFoundError, CompanyNotFoundError
from myntos.domain.ledger.models import (
    Account,
    AccountGrouping,
    Company,
    DimensionType,
    Party,
    PartyType,
)
from tests.conftest import write
from tests.test_cashflow_api import signed_in_company
from tests.test_kontoplan import in_app


def _make_integrity_error() -> IntegrityError:
    return IntegrityError("INSERT", {}, Exception("simulated constraint violation"))


async def _load_company(db: AsyncSession, company_id: int) -> Company:
    company = await db.scalar(select(Company).where(Company.id == company_id))
    assert company is not None
    return company


def test_create_dimension_api_locks_open_company_while_default_skips_company_lock(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /dimensjoner locks open Company FOR UPDATE; default lock_company=False skips it."""
    company = signed_in_company(client)
    cid = int(company["id"])

    pg_dialect = cast(Any, postgresql.dialect)()
    lock_sqls: list[str] = []
    orig_scalar = AsyncSession.scalar

    async def _recording_scalar(
        self: AsyncSession, statement: Any, *args: Any, **kwargs: Any
    ) -> Any:
        if getattr(statement, "_for_update_arg", None) is not None:
            lock_sqls.append(str(statement.compile(dialect=pg_dialect)))
        return await orig_scalar(self, statement, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "scalar", _recording_scalar)

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVDELING", "description": "Avdeling"},
    )
    assert resp.status_code == 201, resp.text
    assert any(
        "FROM company" in sql and "FOR UPDATE" in sql and "closed_at IS NULL" in sql
        for sql in lock_sqls
    ), lock_sqls

    # Internal callers (e.g. project_dimension under RecurringInvoice FOR UPDATE) use
    # default lock_company=False and must NOT acquire a Company lock.
    lock_sqls.clear()

    async def _create_internal(db: AsyncSession) -> None:
        comp = await _load_company(db, cid)
        created = await dimensions.create_dimension(
            db, company=comp, code="PROSJEKT", description="Prosjekt"
        )
        assert created.code == "PROSJEKT"

    in_app(client, _create_internal)
    assert not any("FROM company" in sql for sql in lock_sqls), lock_sqls

    # Concurrent company closure refuses lock_company=True with CompanyNotFoundError (404).
    async def _create_on_closed(db: AsyncSession) -> None:
        comp = await _load_company(db, cid)
        await db.execute(update(Company).where(Company.id == cid).values(closed_at=utc_now()))
        with pytest.raises(CompanyNotFoundError):
            await dimensions.create_dimension(
                db, company=comp, code="STED", description="Sted", lock_company=True
            )
        assert (
            await db.scalar(
                select(DimensionType.id).where(
                    DimensionType.company_id == cid, DimensionType.code == "STED"
                )
            )
            is None
        )

    in_app(client, _create_on_closed)


def test_dimension_value_mutations_lock_row_without_locking_company(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """create_value locks DimensionType FOR UPDATE; update_value locks DimensionValue only."""
    company = signed_in_company(client)
    cid = int(company["id"])
    dim_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVDELING", "description": "Avdeling"},
    )
    assert dim_resp.status_code == 201, dim_resp.text
    dim_id = int(dim_resp.json()[0]["id"])

    pg_dialect = cast(Any, postgresql.dialect)()
    lock_sqls: list[str] = []
    orig_scalar = AsyncSession.scalar

    async def _recording_scalar(
        self: AsyncSession, statement: Any, *args: Any, **kwargs: Any
    ) -> Any:
        if getattr(statement, "_for_update_arg", None) is not None:
            lock_sqls.append(str(statement.compile(dialect=pg_dialect)))
        return await orig_scalar(self, statement, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "scalar", _recording_scalar)

    val_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "P-104", "description": "Prosjekt 104"},
    )
    assert val_resp.status_code == 201, val_resp.text
    val_id = int(val_resp.json()[0]["values"][0]["id"])
    assert any("FROM dimension_type" in sql and "FOR UPDATE" in sql for sql in lock_sqls), lock_sqls
    assert not any("FROM company" in sql for sql in lock_sqls), lock_sqls

    lock_sqls.clear()
    upd_resp = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/dimensjonsverdier/{val_id}",
        json={"description": "Prosjekt 104 Oppdatert", "is_active": False},
    )
    assert upd_resp.status_code == 200, upd_resp.text
    assert any(
        "FROM dimension_value" in sql and "FOR UPDATE OF dimension_value" in sql
        for sql in lock_sqls
    ), lock_sqls
    assert not any("FROM company" in sql for sql in lock_sqls), lock_sqls


def test_set_grouping_integrity_error_after_concurrent_account_delete_returns_404(
    client: TestClient,
) -> None:
    """FK IntegrityError in set_grouping after concurrent delete_account raises 404 cleanly."""
    company = signed_in_company(client)
    cid = int(company["id"])
    added = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "6824", "description": "Midlertidig grupperingskonto"},
    )
    assert added.status_code == 201, added.text
    year = int(added.json()["year"])
    account_pk = int(next(a["id"] for a in added.json()["accounts"] if a["number"] == "6824"))

    async def work(db: AsyncSession) -> None:
        comp = await _load_company(db, cid)
        # Remove the seeded grouping row so set_grouping takes the INSERT path.
        await db.execute(
            delete(AccountGrouping).where(
                AccountGrouping.account_id == account_pk,
                AccountGrouping.financial_year == year,
            )
        )
        await db.flush()

        real_flush = db.flush
        orig_scalar = db.scalar
        deleted_account = False

        async def simulate_concurrent_delete_on_insert(*args: Any, **kwargs: Any) -> None:
            if db.in_nested_transaction():
                db.expire_all()
                raise _make_integrity_error()
            await real_flush(*args, **kwargs)

        # Delete the Account row in the outer transaction right before set_grouping
        # enters its savepoint (simulating a committed concurrent delete_account).
        async def _scalar_deleting_account(statement: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal deleted_account
            res = await orig_scalar(statement, *args, **kwargs)
            if not deleted_account and res is None and "FROM account_grouping" in str(statement):
                deleted_account = True
                await db.execute(delete(Account).where(Account.id == account_pk))
            return res

        db.scalar = _scalar_deleting_account  # type: ignore[method-assign]
        db.flush = simulate_concurrent_delete_on_insert  # type: ignore[method-assign]
        try:
            with pytest.raises(AccountNotFoundError):
                await kontoplan.set_grouping(
                    db,
                    company=comp,
                    account_pk=account_pk,
                    year=year,
                    category="annenDriftskostnad",
                    code="6350",
                    chosen_by_user_id=None,
                )
        finally:
            db.scalar = orig_scalar  # type: ignore[method-assign]
            db.flush = real_flush  # type: ignore[method-assign]
        assert deleted_account is True

    in_app(client, work)


def test_create_party_retry_handles_expired_orm_state_after_savepoint_rollback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Auto party_id retry survives savepoint rollback expiring company and balance_account."""
    company = signed_in_company(client)
    cid = int(company["id"])

    async def work(db: AsyncSession) -> str:
        comp = await _load_company(db, cid)
        first = await parties.create_party(
            db, company=comp, party_type=PartyType.KUNDE, name="Første Kunde AS"
        )
        assert first.party_id == "10000"

        real_next = parties._next_party_id
        real_flush = db.flush
        calls = {"next": 0, "failed_once": False}

        async def _flaky_next(session: AsyncSession, c: Company, pt: PartyType) -> str:
            calls["next"] += 1
            if calls["next"] == 1:
                return "10000"
            return await real_next(session, c, pt)

        async def _expire_on_first_nested_flush(*args: Any, **kwargs: Any) -> None:
            if db.in_nested_transaction() and not calls["failed_once"]:
                calls["failed_once"] = True
                db.expire_all()
                raise _make_integrity_error()
            await real_flush(*args, **kwargs)

        monkeypatch.setattr(parties, "_next_party_id", _flaky_next)
        db.flush = _expire_on_first_nested_flush  # type: ignore[method-assign]
        try:
            created = await parties.create_party(
                db, company=comp, party_type=PartyType.KUNDE, name="Andre Kunde AS"
            )
        finally:
            db.flush = real_flush  # type: ignore[method-assign]

        assert calls["next"] == 2
        persisted = await db.scalar(
            select(Party).where(Party.id == created.id, Party.company_id == cid)
        )
        assert persisted is not None
        assert persisted.name == "Andre Kunde AS"
        return created.party_id

    assert in_app(client, work) == "10001"
