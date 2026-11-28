"""Background GDPR pruning for expired login attempts, pending BankID signups, and tombstones.

Every rule here is tested both ways: expired rows are removed, and active rows
(or tombstones still named by a retained bookkeeping record) are never touched.
See myntos.domain.identity.pruning and docs/gdpr.md.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.data_sharing.models import DataSharingChoice, DataSharingLevel
from myntos.domain.identity import closure, erasure, pruning
from myntos.domain.identity.models import (
    GovernmentLoginAttempt,
    IdentityProvider,
    OAuthIntent,
    OAuthLoginAttempt,
    PendingProviderSignup,
    TotpLoginChallenge,
    User,
)
from tests.conftest import PASSWORD, insert_mva_filing, join_company, register, write
from tests.test_cashflow_api import PDF_BYTES, create_company, record, upload


def _sessions(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]


def _storage(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]


def _run_on_portal(client: TestClient, coro_factory: Any) -> Any:
    portal = client.portal
    assert portal is not None
    return portal.call(coro_factory)


def test_pruning_deletes_expired_oauth_and_keeps_active(client: TestClient) -> None:
    now = utc_now()
    sessions = _sessions(client)

    async def exercise() -> tuple[int, list[str]]:
        async with sessions() as db:
            db.add_all(
                [
                    OAuthLoginAttempt(
                        provider=IdentityProvider.GOOGLE,
                        state="expired-state",
                        nonce="n1",
                        code_verifier="v" * 48,
                        created_at=now - timedelta(minutes=30),
                        expires_at=now - timedelta(minutes=15),
                        intent=OAuthIntent.LOGIN,
                    ),
                    OAuthLoginAttempt(
                        provider=IdentityProvider.MICROSOFT,
                        state="active-state",
                        nonce="n2",
                        code_verifier="w" * 48,
                        created_at=now - timedelta(minutes=1),
                        expires_at=now + timedelta(minutes=10),
                        intent=OAuthIntent.LOGIN,
                    ),
                ]
            )
            await db.commit()

        async with sessions() as db:
            removed = await pruning.prune_oauth_login_attempts(db, now=now)
            await db.commit()
            remaining = list(await db.scalars(select(OAuthLoginAttempt.state)))
            return removed, remaining

    removed, remaining = _run_on_portal(client, exercise)
    assert removed == 1
    assert remaining == ["active-state"]


def test_pruning_government_attempts_preserves_live_tokens_and_in_flight(
    client: TestClient,
) -> None:
    user_id = int(register(client)["user"]["id"])
    now = utc_now()
    sessions = _sessions(client)

    async def exercise() -> tuple[int, set[str]]:
        async with sessions() as db:
            db.add_all(
                [
                    # 1. Expired, never completed callback -> prune.
                    GovernmentLoginAttempt(
                        user_id=user_id,
                        state="gov-expired-uncompleted",
                        nonce="n1",
                        code_verifier="v" * 48,
                        created_at=now - timedelta(minutes=30),
                        expires_at=now - timedelta(minutes=15),
                    ),
                    # 2. Completed, both callback and token expired -> prune.
                    GovernmentLoginAttempt(
                        user_id=user_id,
                        state="gov-expired-token",
                        nonce="n2",
                        code_verifier="v" * 48,
                        created_at=now - timedelta(hours=2),
                        expires_at=now - timedelta(hours=1, minutes=50),
                        consumed_at=now - timedelta(hours=1, minutes=55),
                        sealed_token=b"ciphertext",
                        token_expires_at=now - timedelta(minutes=30),
                        pid="01015450301",
                    ),
                    # 3. Completed, token spent (used_at set), attempt expired -> prune.
                    GovernmentLoginAttempt(
                        user_id=user_id,
                        state="gov-spent-token",
                        nonce="n3",
                        code_verifier="v" * 48,
                        created_at=now - timedelta(minutes=20),
                        expires_at=now - timedelta(minutes=10),
                        consumed_at=now - timedelta(minutes=18),
                        sealed_token=b"ciphertext",
                        token_expires_at=now + timedelta(minutes=20),
                        used_at=now - timedelta(minutes=5),
                        pid="01015450301",
                    ),
                    # 4. In-flight callback (expires_at in future) -> KEEP.
                    GovernmentLoginAttempt(
                        user_id=user_id,
                        state="gov-active-inflight",
                        nonce="n4",
                        code_verifier="v" * 48,
                        created_at=now - timedelta(minutes=1),
                        expires_at=now + timedelta(minutes=9),
                    ),
                    # 5. Callback window passed, sealed token still valid and unspent -> KEEP.
                    GovernmentLoginAttempt(
                        user_id=user_id,
                        state="gov-active-token",
                        nonce="n5",
                        code_verifier="v" * 48,
                        created_at=now - timedelta(minutes=20),
                        expires_at=now - timedelta(minutes=10),
                        consumed_at=now - timedelta(minutes=18),
                        sealed_token=b"ciphertext",
                        token_expires_at=now + timedelta(minutes=25),
                        pid="01015450301",
                    ),
                ]
            )
            await db.commit()

        async with sessions() as db:
            removed = await pruning.prune_government_login_attempts(db, now=now)
            await db.commit()
            remaining = set(await db.scalars(select(GovernmentLoginAttempt.state)))
            return removed, remaining

    removed, remaining = _run_on_portal(client, exercise)
    assert removed == 3
    assert remaining == {"gov-active-inflight", "gov-active-token"}


def test_pruning_deletes_expired_pending_bankid_signups_and_keeps_live(
    client: TestClient,
) -> None:
    now = utc_now()
    sessions = _sessions(client)

    async def exercise() -> tuple[int, list[str]]:
        async with sessions() as db:
            db.add_all(
                [
                    PendingProviderSignup(
                        provider=IdentityProvider.BANKID,
                        subject="sub-abandoned",
                        full_name="Ola Forlatt",
                        token_hash="a" * 64,
                        created_at=now - timedelta(hours=2),
                        expires_at=now - timedelta(hours=1, minutes=30),
                    ),
                    PendingProviderSignup(
                        provider=IdentityProvider.BANKID,
                        subject="sub-live",
                        full_name="Kari Aktiv",
                        token_hash="b" * 64,
                        created_at=now - timedelta(minutes=5),
                        expires_at=now + timedelta(minutes=25),
                    ),
                ]
            )
            await db.commit()

        async with sessions() as db:
            removed = await pruning.prune_pending_provider_signups(db, now=now)
            await db.commit()
            remaining = list(await db.scalars(select(PendingProviderSignup.subject)))
            return removed, remaining

    removed, remaining = _run_on_portal(client, exercise)
    assert removed == 1
    assert remaining == ["sub-live"]


def test_pruning_deletes_expired_totp_login_challenges_and_keeps_active(
    client: TestClient,
) -> None:
    user_id = int(register(client, "totp-prune@example.no")["user"]["id"])
    now = utc_now()
    sessions = _sessions(client)

    async def exercise() -> tuple[int, list[str]]:
        async with sessions() as db:
            db.add_all(
                [
                    TotpLoginChallenge(
                        user_id=user_id,
                        token_hash="1" * 64,
                        created_at=now - timedelta(minutes=15),
                        expires_at=now - timedelta(minutes=10),
                    ),
                    TotpLoginChallenge(
                        user_id=user_id,
                        token_hash="2" * 64,
                        created_at=now - timedelta(minutes=1),
                        expires_at=now + timedelta(minutes=4),
                    ),
                ]
            )
            await db.commit()

        async with sessions() as db:
            removed = await pruning.prune_totp_login_challenges(db, now=now)
            await db.commit()
            remaining = list(await db.scalars(select(TotpLoginChallenge.token_hash)))
            return removed, remaining

    removed, remaining = _run_on_portal(client, exercise)
    assert removed == 1
    assert remaining == ["2" * 64]


def test_tombstone_survives_while_retained_records_name_it_and_expires_after_company_purge(
    client: TestClient,
) -> None:
    """A tombstone stays while any voucher, bilag, filing, or sharing choice names it.

    Once the company holding those records is purged past its five-year
    retention period, the same daily pruning pass removes the tombstone too.
    Active users are never touched.
    """
    owner = register(client, "eier@example.no", full_name="Eier Nordmann")
    owner_id = int(owner["user"]["id"])
    org_id = owner["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000012", name="Slettbar AS")
    company_id = company["id"]

    # Second person joins as member, books a voucher with a bilag, and then erases their account.
    member = join_company(client, company_id, email="bokforer@example.no", full_name="Per Bokfører")
    member_id = int(member["user"]["id"])
    voucher = record(client, company_id, type_code="varekjop", gross_amount="250.00")
    assert voucher.status_code == 201, voucher.text
    att = upload(client, company_id, voucher.json()["id"], PDF_BYTES, "kvittering.pdf")
    assert att.status_code == 201, att.text

    # Per erases his account -> stays as a tombstone because his voucher + bilag name him.
    erased = write(client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD})
    assert erased.status_code == 204, erased.text

    sessions = _sessions(client)
    storage = _storage(client)

    async def prune_while_referenced() -> tuple[pruning.PruneResult, bool, bool]:
        async with sessions() as db:
            result = await pruning.prune_expired(db)
            await db.commit()
            tombstone = await db.scalar(select(User).where(User.id == member_id))
            assert tombstone is not None and tombstone.deleted_at is not None
            active = await db.scalar(select(User).where(User.id == owner_id))
            return result, True, active is not None

    before, tombstone_exists, owner_exists = _run_on_portal(client, prune_while_referenced)
    assert before.tombstones == 0
    assert tombstone_exists is True
    assert owner_exists is True

    # Owner signs back in, closes the company, and five years later the purge runs.
    write(client, "POST", "/api/v1/auth/logout")
    login = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "eier@example.no", "password": PASSWORD},
    )
    assert login.status_code == 200, login.text
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/sletting",
        json={"password": PASSWORD, "company_name": "Slettbar AS"},
    )
    assert closed.status_code == 200, closed.text
    retain_until = date.fromisoformat(closed.json()["retain_until"])
    day_after = retain_until + timedelta(days=1)

    async def purge_company_then_prune() -> tuple[list[int], pruning.PruneResult, bool, bool]:
        async with sessions() as db:
            purged = await closure.purge_expired(db, storage, today=day_after)
        async with sessions() as db:
            result = await pruning.prune_expired(db)
            await db.commit()
            tombstone = await db.scalar(select(User).where(User.id == member_id))
            active = await db.scalar(select(User).where(User.id == owner_id))
            return purged, result, tombstone is not None, active is not None

    purged, after, tombstone_exists, owner_exists = _run_on_portal(client, purge_company_then_prune)
    assert purged == [company_id]
    assert after.tombstones == 1
    assert tombstone_exists is False
    assert owner_exists is True


def test_tombstone_is_preserved_for_filing_and_data_sharing_choice(client: TestClient) -> None:
    """Tombstones named only by a retained filing or sharing choice must never be pruned."""
    owner = register(client, "eier2@example.no", full_name="Eier To")
    org_id = owner["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000012", name="Arkiv AS")
    company_id = company["id"]

    # User A is only named by an MVA filing.
    user_a = join_company(client, company_id, email="mva@example.no", full_name="Mva Melder")
    user_a_id = int(user_a["user"]["id"])
    filing_id = insert_mva_filing(client, company_id, year=utc_now().year, index=1)

    # User B is only named by a non-NONE data-sharing choice.
    write(client, "POST", "/api/v1/auth/logout")
    write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "eier2@example.no", "password": PASSWORD},
    )
    user_b = join_company(
        client, company_id, email="deler@example.no", full_name="Data Deler", role="admin"
    )
    user_b_id = int(user_b["user"]["id"])

    sessions = _sessions(client)

    async def attach_and_tombstone() -> tuple[int, set[int]]:
        from myntos.domain.mva.models import MvaFiling

        async with sessions() as db:
            await db.execute(
                sa.update(MvaFiling)
                .where(MvaFiling.id == filing_id)
                .values(created_by_user_id=user_a_id)
            )
            db.add(
                DataSharingChoice(
                    company_id=company_id,
                    level=DataSharingLevel.USAGE.value,
                    chosen_by_user_id=user_b_id,
                )
            )
            # Also create an unreferenced tombstone C that MUST be deleted.
            unreferenced = User(
                email="deleted-9999@erased.invalid",
                full_name="Ingen Referanser",
                password_hash=None,
                is_active=False,
                deleted_at=utc_now() - timedelta(days=1),
            )
            db.add(unreferenced)
            await db.flush()
            unreferenced_id = unreferenced.id

            # Turn A and B into tombstones directly through erasure.
            for uid in (user_a_id, user_b_id):
                row = await db.scalar(select(User).where(User.id == uid))
                assert row is not None
                plan = await erasure.erase_account(db, row)
                assert plan.keeps_name is True
            await db.commit()

        async with sessions() as db:
            removed = await pruning.prune_expired_tombstones(db)
            await db.commit()
            remaining_tombstones = set(
                await db.scalars(select(User.id).where(User.deleted_at.is_not(None)))
            )
            assert unreferenced_id not in remaining_tombstones
            return removed, remaining_tombstones

    removed, remaining_tombstones = _run_on_portal(client, attach_and_tombstone)
    assert removed == 1
    assert remaining_tombstones == {user_a_id, user_b_id}
