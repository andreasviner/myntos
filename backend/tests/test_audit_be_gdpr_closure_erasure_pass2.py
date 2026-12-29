"""Regression tests for be-gdpr-closure-erasure Pass 2 audit fixes.

Covers:
1. Pending cross-part handoff from ``be-identity-accounts`` (pass 7):
   ``erasure._fate`` filters active owners by ``User.is_active == True`` and
   ``User.deleted_at.is_(None)`` so erasing the last active owner is blocked
   when only a deactivated or soft-deleted owner remains, while erasing a
   deactivated owner still succeeds when an active co-owner remains.
2. ``closure.close_company`` active-user re-verification under ``FOR UPDATE``,
   ``CompanyInboxAddress.bulk_import_until`` clearing, and unlinking
   ``Employee.user_id`` for removed non-owner members in canonical lock order
   (``DELETE company_membership`` before ``UPDATE employee``) so reopening
   allows clean re-invitation.
3. ``erasure._leave_tombstone`` resetting ``preferred_language`` to ``"nb"``
   and ``strip_personal_data`` clearing ``AgentKey`` read flags across even
   previously revoked keys.
4. ``pitr_scrub`` full remnant parity with ``erasure._DETACHED_USER_FKS``,
   ``preferred_language`` dirty-tombstone detection, frozen in-flight
   ``SaftImport`` resilience during ``--apply``, tombstone pruning after
   erased test-company purge, and R2 storage client cleanup in ``_run_cli``.
5. ``pitr_ledger`` fail-closed ``StorageError`` on truncated R2 listing without
   continuation token and symlink refusal in ``LocalErasureLedgerStore``.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.identity import closure, erasure, pitr_ledger, pitr_scrub
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    AgentKeyStop,
    CompanyMembership,
    OrganizationRole,
    User,
    UserSession,
)
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import Employee
from myntos.domain.mottak.models import CompanyInboxAddress
from myntos.domain.tilbud.models import Quote
from myntos.domain.timer.models import ActiveClockIn, Project
from myntos.saft.models import ImportStatus, SaftImport
from myntos.storage.base import StorageError
from myntos.storage.r2 import R2DocumentStorage
from tests.conftest import PASSWORD, join_company, login_with_password, register, write
from tests.test_cashflow_api import create_company, record

KARI = "kari.audit2@example.no"
OLA = "ola.audit2@example.no"
PER = "per.audit2@example.no"


def _sessions(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]


def _storage(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]


def _run(client: TestClient, coro_factory: Any) -> Any:
    portal = client.portal
    assert portal is not None
    return portal.call(coro_factory)


def _sign_in(client: TestClient, email: str) -> None:
    write(client, "POST", "/api/v1/auth/logout")
    resp = login_with_password(client, email, PASSWORD)
    assert resp.status_code == 200, resp.text


# --- 1. Pending handoff: _fate active/non-deleted owner filtering -------------


def test_erasure_blocks_last_active_owner_when_only_deactivated_or_deleted_owner_remains(
    client: TestClient,
) -> None:
    reg = register(client, KARI, full_name="Kari Aktiv Eier")
    kari_id = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    company_books = create_company(client, org_id, orgnr="984851006", name="Bokfort AS")
    company_empty = create_company(client, org_id, orgnr="923609016", name="Tomt AS")
    cid_books = int(company_books["id"])
    cid_empty = int(company_empty["id"])

    assert record(client, cid_books, type_code="varekjop", gross_amount="250.00").status_code == 201

    ola = join_company(client, cid_books, email=OLA, role="owner", full_name="Ola Deaktivert")
    ola_id = int(ola["user"]["id"])
    _sign_in(client, KARI)

    sessions = _sessions(client)

    async def _attach_and_deactivate() -> None:
        async with sessions() as db:
            db.add(
                CompanyMembership(
                    company_id=cid_empty,
                    user_id=ola_id,
                    role=OrganizationRole.OWNER,
                )
            )
            ola_row = await db.get(User, ola_id)
            assert ola_row is not None
            ola_row.is_active = False
            await db.commit()

    _run(client, _attach_and_deactivate)

    # Kari is the ONLY active owner of both companies:
    # - company_books has entries -> BLOCKS_BOOKS
    # - company_empty has deactivated non-deleted Ola -> BLOCKS_MEMBERS (never silently deleted)
    plan_resp = client.get("/api/v1/account/erasure")
    assert plan_resp.status_code == 200, plan_resp.text
    plan = plan_resp.json()
    assert plan["blocked"] is True
    fates = {c["company_id"]: c["fate"] for c in plan["companies"]}
    assert fates == {
        cid_books: erasure.CompanyFate.BLOCKS_BOOKS.value,
        cid_empty: erasure.CompanyFate.BLOCKS_MEMBERS.value,
    }

    refused = write(client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD})
    assert refused.status_code == 409
    assert refused.json()["code"] == "erasure_blocked"

    # Conversely, erasing deactivated Ola DOES succeed (leaves both companies)
    # because active owner Kari remains!
    async def _check_deactivated_and_soft_deleted() -> None:
        async with sessions() as db:
            ola_row = await db.get(User, ola_id)
            assert ola_row is not None
            ola_plan = await erasure.plan_erasure(db, ola_row)
            assert ola_plan.blocked is False
            assert {o.company_id: o.fate for o in ola_plan.companies} == {
                cid_books: erasure.CompanyFate.LEAVES,
                cid_empty: erasure.CompanyFate.LEAVES,
            }

            # If Ola is soft-deleted (stale tombstone membership):
            # - company_books still blocks Kari with BLOCKS_BOOKS
            # - company_empty has zero living other members -> DELETED
            ola_row.deleted_at = utc_now()
            await db.flush()
            kari_row = await db.get(User, kari_id)
            assert kari_row is not None
            kari_plan = await erasure.plan_erasure(db, kari_row)
            assert kari_plan.blocked is True
            assert {o.company_id: o.fate for o in kari_plan.companies} == {
                cid_books: erasure.CompanyFate.BLOCKS_BOOKS,
                cid_empty: erasure.CompanyFate.DELETED,
            }

            # Adding an active non-owner member Per to company_books makes
            # company_books BLOCKS_MEMBERS (promote Per to owner first).
            await db.rollback()

    _run(client, _check_deactivated_and_soft_deleted)

    join_company(client, cid_books, email=PER, role="member", full_name="Per Aktiv")
    _sign_in(client, KARI)
    plan_with_per = client.get("/api/v1/account/erasure").json()
    fates_with_per = {c["company_id"]: c["fate"] for c in plan_with_per["companies"]}
    assert fates_with_per[cid_books] == erasure.CompanyFate.BLOCKS_MEMBERS.value


# --- 2. closure.close_company active check, Employee unlink & lock order -----


def test_close_company_rejects_deactivated_owner_and_unlinks_non_owner_employees_in_order(
    client: TestClient,
) -> None:
    reg = register(client, KARI, full_name="Kari Eier")
    kari_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"])
    cid = int(company["id"])
    assert record(client, cid, type_code="varekjop", gross_amount="300.00").status_code == 201

    ola = join_company(client, cid, email=OLA, role="ansatt", full_name="Ola Ansatt")
    ola_id = int(ola["user"]["id"])
    _sign_in(client, KARI)

    sessions = _sessions(client)
    storage = _storage(client)

    async def _seed_and_test_deactivated() -> tuple[int, int]:
        async with sessions() as db:
            emp_owner = Employee(
                company_id=cid,
                full_name="Kari Eier",
                email=KARI,
                user_id=kari_id,
                fnr_encrypted=b"enc-k",
                fnr_hmac="1" * 64,
                fnr_masked="010190 *****",
            )
            emp_non_owner = Employee(
                company_id=cid,
                full_name="Ola Ansatt",
                email=OLA,
                user_id=ola_id,
                fnr_encrypted=b"enc-o",
                fnr_hmac="2" * 64,
                fnr_masked="020290 *****",
            )
            db.add_all([emp_owner, emp_non_owner])
            # Ensure inbox exists with active bulk_import_until bypass.
            inbox = await db.scalar(
                select(CompanyInboxAddress).where(CompanyInboxAddress.company_id == cid)
            )
            if inbox is None:
                inbox = CompanyInboxAddress(
                    company_id=cid,
                    local_part=f"audit2-{cid}",
                    enabled=True,
                    bulk_import_until=utc_now() + timedelta(hours=24),
                )
                db.add(inbox)
            else:
                inbox.enabled = True
                inbox.bulk_import_until = utc_now() + timedelta(hours=24)
            await db.commit()
            emp_owner_id = emp_owner.id
            emp_non_owner_id = emp_non_owner.id

        # Deactivating Kari blocks close_company under FOR UPDATE.
        async with sessions() as db:
            kari_row = await db.get(User, kari_id)
            assert kari_row is not None
            kari_row.is_active = False
            await db.flush()
            comp = await db.get(Company, cid)
            assert comp is not None
            with pytest.raises(CompanyNotFoundError):
                await closure.close_company(db, comp, user_id=kari_id, storage=storage)
            await db.rollback()

        # Verify company remained open after deactivated attempt.
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None and comp.closed_at is None

        # Active Kari closes company: verify canonical lock order
        # (DELETE company_membership BEFORE UPDATE employee).
        async with sessions() as db:
            executed: list[str] = []
            sync_engine = db.get_bind()

            def _record_sql(
                _conn: Any, _cursor: Any, statement: str, *_args: Any, **_kwargs: Any
            ) -> None:
                executed.append(" ".join(statement.split()))

            sa.event.listen(sync_engine, "before_cursor_execute", _record_sql)
            try:
                comp = await db.get(Company, cid)
                assert comp is not None
                plan = await closure.close_company(db, comp, user_id=kari_id, storage=storage)
                assert plan.outcome is closure.ClosureOutcome.KEPT
            finally:
                sa.event.remove(sync_engine, "before_cursor_execute", _record_sql)
            await db.commit()

            del_mem_idx = next(
                i for i, sql in enumerate(executed) if "DELETE FROM company_membership" in sql
            )
            upd_emp_idx = next(i for i, sql in enumerate(executed) if "UPDATE employee" in sql)
            assert del_mem_idx < upd_emp_idx

        return emp_owner_id, emp_non_owner_id

    emp_owner_id, emp_non_owner_id = _run(client, _seed_and_test_deactivated)

    async def _verify_closed_state() -> None:
        async with sessions() as db:
            emp_o = await db.get(Employee, emp_owner_id)
            emp_n = await db.get(Employee, emp_non_owner_id)
            assert emp_o is not None and emp_o.user_id == kari_id
            assert emp_n is not None and emp_n.user_id is None
            inbox = await db.scalar(
                select(CompanyInboxAddress).where(CompanyInboxAddress.company_id == cid)
            )
            assert inbox is not None
            assert inbox.enabled is False
            assert inbox.bulk_import_until is None

    _run(client, _verify_closed_state)

    # Reopen company and verify the unlinked Employee profile can be re-invited cleanly.
    reopened = write(client, "POST", f"/api/v1/companies/slettede/{cid}/gjenapne")
    assert reopened.status_code == 200, reopened.text
    reinvite = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": PER, "role": "ansatt", "employee_id": emp_non_owner_id},
    )
    assert reinvite.status_code == 201, reinvite.text
    assert reinvite.json()["employee_id"] == emp_non_owner_id


# --- 3. Tombstone preferred_language & revoked AgentKey read-flag hygiene ----


def test_erasure_resets_preferred_language_and_clears_flags_on_already_revoked_keys(
    client: TestClient,
) -> None:
    reg = register(client, KARI, full_name="Kari Engelsk")
    kari_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"])
    cid = int(company["id"])
    assert (
        write(
            client, "PATCH", "/api/v1/account/preferences", json={"preferred_language": "en"}
        ).status_code
        == 200
    )
    assert record(client, cid, type_code="varekjop", gross_amount="150.00").status_code == 201
    join_company(client, cid, email=OLA, role="owner", full_name="Ola Medeier")
    _sign_in(client, KARI)

    now = utc_now()
    sessions = _sessions(client)

    async def _seed_revoked_key() -> None:
        async with sessions() as db:
            db.add(
                AgentKey(
                    company_id=cid,
                    user_id=kari_id,
                    name="OldRevokedKey",
                    scopes=AgentKeyScope.READ.value,
                    connection_key_hash="a" * 64,
                    connection_key_expires_at=now + timedelta(hours=24),
                    created_at=now - timedelta(days=2),
                    expires_at=now + timedelta(days=360),
                    revoked_at=now - timedelta(hours=1),
                    revoked_reason=AgentKeyStop.PERSON,
                    last_used_client="OldClient/1.0",
                    psd2_read_allowed=True,
                    mottak_mail_read_allowed=True,
                )
            )
            await db.commit()

    _run(client, _seed_revoked_key)

    erased = write(client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD})
    assert erased.status_code == 204, erased.text

    async def _verify() -> None:
        async with sessions() as db:
            kari = await db.get(User, kari_id)
            assert kari is not None and kari.deleted_at is not None
            assert kari.preferred_language == "nb"
            key = await db.scalar(select(AgentKey).where(AgentKey.user_id == kari_id))
            assert key is not None
            assert key.last_used_client is None
            assert key.psd2_read_allowed is False
            assert key.mottak_mail_read_allowed is False

    _run(client, _verify)


# --- 4. pitr_scrub remnant parity, frozen SAF-T fallback & tombstone prune ---


def test_pitr_scrub_detects_detached_fk_remnants_and_preferred_language_and_handles_frozen_saft(
    client: TestClient, tmp_path: Path
) -> None:
    # User 1 (Kari): tombstone with subtle remnants (preferred_language="en",
    # ActiveClockIn, Quote.created_by_user_id, and AgentKey.psd2_read_allowed).
    reg1 = register(client, KARI, full_name="Kari Remnant")
    kari_id = int(reg1["user"]["id"])
    comp1 = create_company(client, reg1["memberships"][0]["organization_id"], orgnr="984851006")
    cid1 = int(comp1["id"])
    assert record(client, cid1, type_code="varekjop", gross_amount="100.00").status_code == 201
    join_company(client, cid1, email=OLA, role="owner", full_name="Ola Medeier")

    # User 2 (Per): active user sole-owning an empty company with a frozen
    # in-flight SaftImport(status="posting") from the PITR snapshot.
    write(client, "POST", "/api/v1/auth/logout")
    reg2 = register(client, PER, full_name="Per Saft")
    per_id = int(reg2["user"]["id"])
    comp2 = create_company(client, reg2["memberships"][0]["organization_id"], orgnr="923609016")
    cid2 = int(comp2["id"])

    now = utc_now()
    sessions = _sessions(client)
    store = pitr_ledger.LocalErasureLedgerStore(tmp_path / "ledger", include_prefix=False)

    async def _exercise() -> None:
        async with sessions() as db:
            kari = await db.get(User, kari_id)
            assert kari is not None
            await erasure.erase_account(db, kari, record_ledger=False)
            await db.commit()

        async with sessions() as db:
            kari = await db.get(User, kari_id)
            assert kari is not None
            kari.preferred_language = "en"
            proj = Project(company_id=cid1, code="PR1", name="Prosjekt")
            db.add(proj)
            await db.flush()
            db.add(
                ActiveClockIn(
                    company_id=cid1,
                    project_id=proj.id,
                    user_id=kari_id,
                    activity="Konsulent",
                    started_at=now - timedelta(minutes=5),
                )
            )
            db.add(
                Quote(
                    company_id=cid1,
                    quote_number="T-1",
                    buyer_name="Kunde AS",
                    issue_date=date(2026, 3, 1),
                    created_by_user_id=kari_id,
                )
            )
            db.add(
                AgentKey(
                    company_id=cid1,
                    user_id=kari_id,
                    name="RevokedFlagKey",
                    scopes=AgentKeyScope.READ.value,
                    connection_key_hash="b" * 64,
                    connection_key_expires_at=now + timedelta(hours=24),
                    created_at=now - timedelta(days=2),
                    expires_at=now + timedelta(days=360),
                    revoked_at=now - timedelta(hours=1),
                    revoked_reason=AgentKeyStop.ACCOUNT_DELETED,
                    psd2_read_allowed=True,
                )
            )
            # Freeze an in-flight SAF-T import on Per's empty company.
            db.add(
                SaftImport(
                    company_id=cid2,
                    created_by_user_id=per_id,
                    status=ImportStatus.POSTING.value,
                )
            )
            await db.commit()

        await pitr_ledger.record_user_erasure(user_id=kari_id, keeps_name=True, ledger_store=store)
        await pitr_ledger.record_user_erasure(user_id=per_id, keeps_name=False, ledger_store=store)

        dry = await pitr_scrub.scrub_database(sessions, ledger_store=store, apply=False)
        assert {(a.target_id, a.action) for a in dry.actions} == {
            (kari_id, "would_strip_tombstone"),
            (per_id, "would_erase_user"),
        }

        # Apply must NOT crash on Per's frozen SaftImport; both Kari and Per are scrubbed.
        applied = await pitr_scrub.scrub_database(sessions, ledger_store=store, apply=True)
        assert {(a.target_id, a.action) for a in applied.actions} == {
            (kari_id, "stripped_tombstone"),
            (per_id, "tombstoned_blocked_user"),
        }

        async with sessions() as db:
            kari = await db.get(User, kari_id)
            assert kari is not None and kari.preferred_language == "nb"
            clock = await db.scalar(select(ActiveClockIn).where(ActiveClockIn.company_id == cid1))
            assert clock is not None and clock.user_id is None
            quote = await db.scalar(select(Quote).where(Quote.company_id == cid1))
            assert quote is not None and quote.created_by_user_id is None
            key = await db.scalar(select(AgentKey).where(AgentKey.user_id == kari_id))
            assert key is not None and key.psd2_read_allowed is False

            # Per's personal credentials, sessions, and memberships were stripped cleanly!
            per = await db.get(User, per_id)
            assert per is not None
            assert per.deleted_at is not None
            assert per.email == erasure.TOMBSTONE_EMAIL.format(id=per_id)
            assert per.password_hash is None
            assert per.is_active is False
            assert (
                await db.scalar(select(UserSession.id).where(UserSession.user_id == per_id)) is None
            )
            assert (
                await db.scalar(
                    select(CompanyMembership.id).where(CompanyMembership.user_id == per_id)
                )
                is None
            )

        # Strictly idempotent on second pass.
        second = await pitr_scrub.scrub_database(sessions, ledger_store=store, apply=False)
        assert second.resurrected_count == 0

    _run(client, _exercise)


def test_pitr_scrub_prunes_tombstone_freed_by_erased_user_test_company_and_closes_r2_client(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Kari sole-owns a test company containing a voucher authored by an already-tombstoned
    # user Ola; when pitr_scrub erases Kari, the test company is purged and Ola's tombstone
    # becomes unreferenced and is pruned in the same pass.
    reg = register(client, KARI, full_name="Kari Test")
    kari_id = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    test_comp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "name": "Testforetak AS", "is_test": True},
    )
    assert test_comp.status_code == 201, test_comp.text
    cid = int(test_comp.json()["id"])
    tx_resp = record(client, cid, type_code="varekjop", gross_amount="120.00")
    assert tx_resp.status_code == 201, tx_resp.text
    tx_id = int(tx_resp.json()["id"])

    sessions = _sessions(client)
    store = pitr_ledger.LocalErasureLedgerStore(tmp_path / "ledger-test", include_prefix=False)

    async def _exercise() -> None:
        from myntos.domain.ledger.models import Transaction

        async with sessions() as db:
            tombstone = User(
                email="deleted-8888@erased.invalid",
                full_name="Ola Gravstein",
                password_hash=None,
                is_active=False,
                deleted_at=utc_now() - timedelta(days=5),
            )
            db.add(tombstone)
            await db.flush()
            ola_id = tombstone.id
            tx = await db.get(Transaction, tx_id)
            assert tx is not None
            tx.created_by_user_id = ola_id
            await db.commit()

        await pitr_ledger.record_user_erasure(user_id=kari_id, keeps_name=False, ledger_store=store)
        report = await pitr_scrub.scrub_database(sessions, ledger_store=store, apply=True)
        assert [(a.target_id, a.action) for a in report.actions] == [(kari_id, "erased_user")]
        assert report.pruned_tombstones == 1

        async with sessions() as db:
            assert await db.get(Company, cid) is None
            assert await db.get(User, kari_id) is None
            assert await db.get(User, ola_id) is None

    _run(client, _exercise)

    # Verify _run_cli closes R2DocumentStorage in finally even on uppercase SQLITE URL.
    closed_flag: list[bool] = []
    fake_r2 = R2DocumentStorage(
        access_key_id="AKIA",
        secret_access_key="SECRET",
        bucket="myntos-eu",
        endpoint_url="https://acct.eu.r2.cloudflarestorage.com",
        client=httpx.AsyncClient(transport=httpx.MockTransport(lambda _req: httpx.Response(200))),
    )
    orig_aclose = fake_r2.aclose

    async def _tracked_aclose() -> None:
        closed_flag.append(True)
        await orig_aclose()

    monkeypatch.setattr(fake_r2, "aclose", _tracked_aclose)
    monkeypatch.setattr(pitr_scrub, "get_storage", lambda: fake_r2)

    empty_ledger = tmp_path / "empty-ledger"
    empty_ledger.mkdir()
    rc = pitr_scrub.main(
        ["--dry-run", "--database-url", database_url, "--ledger-dir", str(empty_ledger)]
    )
    assert rc == 0
    assert closed_flag == [True]


# --- 5. pitr_ledger truncated R2 listing fail-closed & local symlink guard ---


def test_r2_ledger_list_keys_fails_closed_when_truncated_without_token() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            "<IsTruncated>true</IsTruncated>"
            "<Contents><Key>_erasure_ledger/user-1-20261223T120000000000Z-abcdef.json</Key></Contents>"
            "</ListBucketResult>"
        )
        return httpx.Response(200, content=xml.encode("utf-8"))

    store = pitr_ledger.R2ErasureLedgerStore(
        access_key_id="AKIA",
        secret_access_key="SECRET",
        bucket="myntos-eu",
        endpoint_url="https://acct.eu.r2.cloudflarestorage.com",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    async def _exercise() -> None:
        try:
            with pytest.raises(StorageError, match="truncated without continuation token"):
                await store.list_keys()
        finally:
            await store.aclose()

    asyncio.run(_exercise())


def test_local_ledger_store_ignores_symlinks(tmp_path: Path) -> None:
    ledger_dir = tmp_path / "ledger"
    ledger_dir.mkdir()
    outside = tmp_path / "outside.json"
    entry = pitr_ledger.ErasureLedgerEntry(
        kind="user_erasure",
        user_id=77,
        keeps_name=False,
        erased_at=datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC),
    )
    outside.write_bytes(entry.to_bytes())
    symlink_name = entry.build_key()[len(pitr_ledger.LEDGER_PREFIX) :]
    (ledger_dir / symlink_name).symlink_to(outside)

    store = pitr_ledger.LocalErasureLedgerStore(ledger_dir, include_prefix=False)
    assert asyncio.run(store.list_keys()) == []
