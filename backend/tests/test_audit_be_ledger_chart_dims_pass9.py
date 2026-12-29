"""Pass 9 audit regression tests for chart of accounts, dimensions, and parties."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.db.session import get_session
from myntos.domain.identity.models import AgentKey, CompanyMembership, OrganizationRole, User
from myntos.domain.ledger import dimensions, kontoplan, parties
from myntos.domain.ledger.errors import (
    AccountInUseError,
    CompanyNotFoundError,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    DimensionType,
    DimensionValue,
    Party,
    PartyType,
)
from myntos.domain.parter import warnings as party_warnings
from myntos.integrations.brreg import RegisteredUnit
from tests.conftest import write
from tests.test_cashflow_api import signed_in_company
from tests.test_kontoplan import in_app


def _make_integrity_error() -> IntegrityError:
    return IntegrityError("UPDATE/DELETE", {}, Exception("simulated constraint violation"))


async def _load_company(db: AsyncSession, company_id: int) -> Company:
    company = await db.scalar(select(Company).where(Company.id == company_id))
    assert company is not None
    return company


def test_update_dimension_savepoint_integrity_error_keeps_outer_session_clean(
    client: TestClient,
) -> None:
    """IntegrityError inside update_dimension must not poison the outer session or lazy-load."""
    company = signed_in_company(client)
    cid = company["id"]
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVDELING", "description": "Avdeling"},
    )
    assert created.status_code == 201, created.text
    dim_id = created.json()[0]["id"]

    async def work(db: AsyncSession) -> None:
        comp = await _load_company(db, cid)
        real_flush = db.flush
        called_inside_nested = False

        async def fail_flush(*args: Any, **kwargs: Any) -> None:
            nonlocal called_inside_nested
            # Verify flush happens strictly inside the savepoint, never before.
            called_inside_nested = bool(db.in_nested_transaction())
            # Expire ORM state like a real failed savepoint rollback does.
            db.expire_all()
            raise _make_integrity_error()

        db.flush = fail_flush  # type: ignore[method-assign]
        try:
            with pytest.raises(dimensions.DuplicateDimensionError) as exc_info:
                await dimensions.update_dimension(
                    db,
                    company=comp,
                    dimension_pk=dim_id,
                    description="Ny beskrivelse",
                    is_active=False,
                )
        finally:
            db.flush = real_flush  # type: ignore[method-assign]

        assert called_inside_nested is True
        assert "Ny beskrivelse" in str(exc_info.value)

        # Outer session must remain healthy and persisted row unchanged.
        still = await db.scalar(
            select(DimensionType)
            .where(DimensionType.id == dim_id)
            .execution_options(populate_existing=True)
        )
        assert still is not None
        assert still.description == "Avdeling"
        assert still.is_active is True

    in_app(client, work)


def test_closed_company_refuses_locked_kontoplan_and_dimension_mutations(
    client: TestClient,
) -> None:
    """Company FOR UPDATE locks must filter closed_at IS NULL and raise CompanyNotFoundError."""
    company = signed_in_company(client)
    cid = company["id"]
    added_acc = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "6822", "description": "Midlertidig konto"},
    )
    assert added_acc.status_code == 201, added_acc.text
    account_pk = next(a["id"] for a in added_acc.json()["accounts"] if a["number"] == "6822")

    added_dim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVDELING", "description": "Avdeling"},
    )
    assert added_dim.status_code == 201, added_dim.text
    dim_pk = added_dim.json()[0]["id"]
    added_val = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_pk}/verdier",
        json={"value": "10", "description": "Butikk"},
    )
    assert added_val.status_code == 201, added_val.text
    val_pk = added_val.json()[0]["values"][0]["id"]

    async def work(db: AsyncSession) -> None:
        comp = await _load_company(db, cid)
        # Enable landbruk add-on so add_suggested reaches its Company lock.
        comp.landbruk = True
        await db.flush()

        # Simulate a concurrent closure committing closed_at on the company row
        # while the stale in-memory Company handle still looks open.
        closed_at: datetime = utc_now()
        await db.execute(update(Company).where(Company.id == cid).values(closed_at=closed_at))

        with pytest.raises(CompanyNotFoundError):
            await kontoplan.delete_account(db, company=comp, account_pk=account_pk)
        with pytest.raises(CompanyNotFoundError):
            await dimensions.update_dimension(
                db, company=comp, dimension_pk=dim_pk, description="Endret"
            )
        with pytest.raises(CompanyNotFoundError):
            await dimensions.delete_dimension(db, company=comp, dimension_pk=dim_pk)
        with pytest.raises(CompanyNotFoundError):
            await dimensions.delete_value(db, company=comp, value_pk=val_pk)
        with pytest.raises(CompanyNotFoundError):
            await dimensions.add_suggested(db, company=comp, kind="DRIFTSGR", codes=["6110"])

        # None of the rows should have been deleted or mutated.
        assert await db.scalar(select(Account.id).where(Account.id == account_pk)) == account_pk
        dim_row = await db.scalar(select(DimensionType).where(DimensionType.id == dim_pk))
        assert dim_row is not None and dim_row.description == "Avdeling"
        assert await db.scalar(select(DimensionValue.id).where(DimensionValue.id == val_pk)) == (
            val_pk
        )

    in_app(client, work)


def test_agent_party_patch_refuses_concurrently_closed_company(client: TestClient) -> None:
    """PATCH /parties/{id} agent-key lock checks Company.closed_at IS NULL."""
    from myntos.api.deps import CompanyContext
    from myntos.api.v1 import parties as parties_api

    company = signed_in_company(client)
    cid = company["id"]
    cust_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde AS", "orgnr": "910000039"},
    )
    assert cust_resp.status_code == 201, cust_resp.text
    party_pk = cust_resp.json()["id"]

    async def work(db: AsyncSession) -> None:
        comp = await _load_company(db, cid)
        membership = await db.scalar(
            select(CompanyMembership).where(CompanyMembership.company_id == cid)
        )
        assert membership is not None
        user = await db.scalar(select(User).where(User.id == membership.user_id))
        assert user is not None
        fake_key = AgentKey(
            company_id=cid,
            user_id=user.id,
            name="Test Agent",
            scopes="read,write",
            approval_scopes="",
        )
        ctx = CompanyContext(company=comp, membership=membership, agent_key=fake_key)
        assert membership.role in {OrganizationRole.OWNER, OrganizationRole.ADMIN}

        await db.execute(update(Company).where(Company.id == cid).values(closed_at=utc_now()))

        with pytest.raises(CompanyNotFoundError):
            await parties_api.update_party(
                party_pk=party_pk,
                payload=parties_api.UpdatePartyRequest(name="Endret AS"),
                context=ctx,
                db=db,
            )

        still = await db.scalar(select(Party).where(Party.id == party_pk))
        assert still is not None and still.name == "Kunde AS"

    in_app(client, work)


def test_savepoint_integrity_errors_do_not_read_expired_orm_attributes(
    client: TestClient,
) -> None:
    """Savepoint IntegrityError handlers snapshot labels before rollback (no lazy-load)."""
    company = signed_in_company(client)
    cid = company["id"]
    added_acc = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "6823", "description": "Konto for IntegrityError"},
    )
    assert added_acc.status_code == 201, added_acc.text
    account_pk = next(a["id"] for a in added_acc.json()["accounts"] if a["number"] == "6823")

    added_dim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "PROSJEKT", "description": "Prosjekt"},
    )
    assert added_dim.status_code == 201, added_dim.text
    dim_pk = added_dim.json()[0]["id"]
    added_val = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_pk}/verdier",
        json={"value": "P1", "description": "Første"},
    )
    assert added_val.status_code == 201, added_val.text
    val_pk = added_val.json()[0]["values"][0]["id"]

    async def _run_with_failing_nested_flush(
        db: AsyncSession,
        fn: Callable[[], Awaitable[Any]],
        expected_exc: type[Exception],
        expected_substring: str,
    ) -> None:
        real_flush = db.flush

        async def fail_nested_flush(*args: Any, **kwargs: Any) -> None:
            if db.in_nested_transaction():
                db.expire_all()
                raise _make_integrity_error()
            await real_flush(*args, **kwargs)

        db.flush = fail_nested_flush  # type: ignore[method-assign]
        try:
            with pytest.raises(expected_exc) as exc_info:
                await fn()
        finally:
            db.flush = real_flush  # type: ignore[method-assign]
        assert expected_substring in str(exc_info.value)

    async def work(db: AsyncSession) -> None:
        comp = await _load_company(db, cid)
        await _run_with_failing_nested_flush(
            db,
            lambda: kontoplan.delete_account(db, company=comp, account_pk=account_pk),
            AccountInUseError,
            "6823",
        )
        comp = await _load_company(db, cid)
        await _run_with_failing_nested_flush(
            db,
            lambda: dimensions.delete_dimension(db, company=comp, dimension_pk=dim_pk),
            dimensions.DimensionInUseError,
            "Prosjekt",
        )
        comp = await _load_company(db, cid)
        await _run_with_failing_nested_flush(
            db,
            lambda: dimensions.delete_value(db, company=comp, value_pk=val_pk),
            dimensions.DimensionInUseError,
            "P1 Første",
        )
        comp = await _load_company(db, cid)
        await _run_with_failing_nested_flush(
            db,
            lambda: dimensions.create_value(
                db, company=comp, dimension_pk=dim_pk, value="P2", description="Andre"
            ),
            dimensions.DuplicateDimensionError,
            "Prosjekt",
        )

    in_app(client, work)


def test_check_parties_batch_handles_expired_orm_state_after_release_db_before_io(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """check_parties_batch must not touch ORM Party attributes after releasing the DB connection."""
    company = signed_in_company(client)
    cid = company["id"]

    async def work(db: AsyncSession) -> None:
        comp = await _load_company(db, cid)
        valid_party = await parties.create_party(
            db, company=comp, party_type=PartyType.LEVERANDOR, name="Gyldig AS", orgnr="910000039"
        )
        no_orgnr_party = await parties.create_party(
            db, company=comp, party_type=PartyType.KUNDE, name="Privatperson"
        )
        # Stored invalid orgnr (e.g. legacy imported row) must also avoid ORM access post-IO.
        bad_orgnr_party = await parties.create_party(
            db, company=comp, party_type=PartyType.KUNDE, name="Ugyldig Orgnr AS"
        )
        bad_orgnr_party.orgnr = "910000005"
        await db.flush()

        async def expire_on_release(session: AsyncSession, *, commit_dirty: bool = False) -> bool:
            session.expire_all()
            return True

        monkeypatch.setattr(party_warnings, "release_db_before_io", expire_on_release)

        lookup = AsyncMock(
            return_value=RegisteredUnit(
                orgnr="910000039",
                name="Gyldig AS",
                organisation_form="AS",
                organisation_form_description="Aksjeselskap",
                address_line="Storgata 1",
                postal_code="0155",
                city="Oslo",
                registered_in_vat_register=True,
                registered_in_foretaksregisteret=True,
                bankrupt=False,
                under_liquidation=False,
                under_forced_liquidation=False,
            )
        )

        summary = await party_warnings.check_parties_batch(
            db,
            company=comp,
            party_ids=[valid_party.id, no_orgnr_party.id, bad_orgnr_party.id],
            lookup_fn=lookup,
        )
        assert summary.checked_count == 1
        assert [r.register_status for r in summary.results] == [
            "ok",
            "mangler_orgnr",
            "ikke_funnet",
        ]
        assert [r.party_name for r in summary.results] == [
            "Gyldig AS",
            "Privatperson",
            "Ugyldig Orgnr AS",
        ]

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
    assert override is not None
    in_app(client, work)
