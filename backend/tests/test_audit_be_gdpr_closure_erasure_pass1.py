"""Regression tests for be-gdpr-closure-erasure Pass 1 audit fixes.

Covers:
1. TOCTOU owner membership re-verification under ``Company FOR UPDATE`` in
   ``closure.close_company`` and ``closure.reopen_company``.
2. Comprehensive lock-closure cleanup (``CommerceOAuthAttempt``, non-terminal
   ``BankOnboarding``, queued ``WebhookDelivery``, ``AgentKey`` read flags,
   non-owner ``ProjectMember`` / ``NotificationCompanyMute``, ``ActiveClockIn``)
   and ``IdempotencyRecord`` cleanup in ``closure.purge_expired``.
3. In-flight ``SaftImport`` (``READING`` / ``POSTING``) guard during immediate
   company deletion in ``erasure.erase_account``.
4. ``erasure._settle_organizations`` clearing ``name_is_placeholder`` so
   subsequent erasures never churn the organization slug.
5. Statutory ``has_books`` coverage for standalone records (``Shareholder``,
   ``NavSykmelding``, ``NavForespoersel``, ``BankPaymentFeeEntry``,
   ``LiquidationCase``, ``IntercompanyElimination``, ``AdvancedTaxSchedule``).
6. ``pitr_scrub`` dirty-tombstone and personal-remnant detection parity with
   ``erasure.strip_personal_data`` / ``_leave_tombstone``.
7. ``pruning`` sweeps for expired ``AgentToken``, expired/revoked
   ``AgentApproval`` payloads/files, and expired ``UserEmailToken`` outside the
   mail rate-limit window.
8. Metadata-wide invariant verifying zero unhandled ``app_user`` FKs or
   uncollected company ``storage_key`` columns.
"""

from __future__ import annotations

import ast
import inspect
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

import myntos.db.models as core_models
from myntos.aksjonaer.models import Shareholder
from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.bank.payment_models import BankOnboarding, BankPaymentFeeEntry
from myntos.domain.fravaer.models import NavForespoersel, NavSykmelding
from myntos.domain.identity import (
    _erasure_checks,
    closure,
    erasure,
    pitr_ledger,
    pitr_scrub,
    pruning,
)
from myntos.domain.identity.errors import PermissionDeniedError
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalFile,
    AgentApprovalKind,
    AgentApprovalStatus,
    AgentKey,
    AgentKeyScope,
    AgentKeyStop,
    AgentToken,
    AgentTokenKind,
    CompanyMembership,
    EmailTokenPurpose,
    IdempotencyRecord,
    Organization,
    OrganizationInvitation,
    OrganizationMembership,
    OrganizationRole,
    User,
    UserEmailToken,
)
from myntos.domain.koblinger.models import CommerceOAuthAttempt
from myntos.domain.konsern.models import (
    AdvancedTaxSchedule,
    CompanyGroup,
    IntercompanyElimination,
)
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import Employee
from myntos.domain.notifications.models import NotificationCompanyMute
from myntos.domain.skatt_ekstra.models import LiquidationCase
from myntos.domain.timer.models import ActiveClockIn, Project, ProjectMember
from myntos.domain.webhooks.models import WebhookDelivery, WebhookEndpoint
from myntos.saft.models import ImportStatus, SaftImport
from tests.conftest import PASSWORD, join_company, register, write
from tests.test_cashflow_api import create_company, record

KARI = "kari.audit1@example.no"
OLA = "ola.audit1@example.no"
PER = "per.audit1@example.no"


def _sessions(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]


def _storage(client: TestClient) -> Any:
    return client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]


def _run(client: TestClient, coro_factory: Any) -> Any:
    portal = client.portal
    assert portal is not None
    return portal.call(coro_factory)


# --- 1. TOCTOU ownership checks under lock in close_company & reopen_company --


def test_close_company_rechecks_owner_role_under_lock(client: TestClient) -> None:
    reg = register(client, KARI, full_name="Kari Eier")
    company = create_company(client, reg["memberships"][0]["organization_id"])
    cid = int(company["id"])
    ola = join_company(client, cid, email=OLA, role="admin", full_name="Ola Admin")
    ola_id = int(ola["user"]["id"])

    sessions = _sessions(client)

    async def _exercise() -> None:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            # Demoted / non-owner user must be refused inside close_company itself.
            with pytest.raises(PermissionDeniedError):
                await closure.close_company(db, comp, user_id=ola_id)
            await db.rollback()

        # Removed ex-owner (no CompanyMembership row) gets CompanyNotFoundError.
        async with sessions() as db:
            await db.execute(
                delete(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == ola_id,
                )
            )
            await db.flush()
            comp = await db.get(Company, cid)
            assert comp is not None
            with pytest.raises(CompanyNotFoundError):
                await closure.close_company(db, comp, user_id=ola_id)
            await db.rollback()

        async with sessions() as db:
            still_open = await db.get(Company, cid)
            assert still_open is not None and still_open.closed_at is None

    _run(client, _exercise)


def test_reopen_company_rechecks_active_owner_under_lock(client: TestClient) -> None:
    reg = register(client, KARI, full_name="Kari Gjenapne")
    kari_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"])
    cid = int(company["id"])
    assert record(client, cid, type_code="varekjop", gross_amount="150.00").status_code == 201
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/sletting",
            json={"password": PASSWORD, "company_name": company["name"]},
        ).status_code
        == 200
    )

    sessions = _sessions(client)

    async def _exercise() -> None:
        # Simulate concurrent account erasure removing Kari's membership & tombstoning User.
        async with sessions() as db:
            kari = await db.get(User, kari_id)
            assert kari is not None
            await erasure.erase_account(db, kari, record_ledger=False)
            await db.commit()

        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None and comp.closed_at is not None
            with pytest.raises(CompanyNotFoundError):
                await closure.reopen_company(db, comp, user_id=kari_id)
            await db.rollback()

        # Company must remain closed (never reopened with zero owners).
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None and comp.closed_at is not None

    _run(client, _exercise)


# --- 2. Comprehensive lock-closure cleanup & purge_expired idempotency --------


def test_close_company_cleans_oauth_onboarding_webhooks_timers_and_key_flags(
    client: TestClient,
) -> None:
    reg = register(client, KARI, full_name="Kari Steng")
    kari_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"])
    cid = int(company["id"])
    ola = join_company(client, cid, email=OLA, role="member", full_name="Ola Medlem")
    ola_id = int(ola["user"]["id"])
    assert record(client, cid, type_code="varekjop", gross_amount="200.00").status_code == 201

    now = utc_now()
    sessions = _sessions(client)
    storage = _storage(client)

    async def _seed_and_close() -> date:
        async with sessions() as db:
            db.add(
                CommerceOAuthAttempt(
                    company_id=cid,
                    user_id=kari_id,
                    provider="shopify",
                    state_hash="a" * 64,
                    created_at=now,
                    expires_at=now + timedelta(minutes=15),
                )
            )
            db.add_all(
                [
                    BankOnboarding(
                        company_id=cid,
                        provider="ztl",
                        country_code="NO",
                        organization_number="987654325",
                        status="AwaitingCustomerAction",
                    ),
                    BankOnboarding(
                        company_id=cid,
                        provider="ztl",
                        country_code="NO",
                        organization_number="987654325",
                        status="Rejected",
                    ),
                ]
            )
            ep = WebhookEndpoint(
                company_id=cid,
                name="ERP",
                url="https://hooks.example.no/myntos",
                secret_encrypted=b"enc",
                secret_prefix="whsec_test",
                events="voucher.posted",
                active=True,
                created_by_user_id=kari_id,
            )
            db.add(ep)
            await db.flush()
            db.add(
                WebhookDelivery(
                    company_id=cid,
                    endpoint_id=ep.id,
                    event_id="evt-1",
                    event_type="voucher.posted",
                    payload_json="{}",
                    status="queued",
                )
            )
            db.add(
                AgentKey(
                    company_id=cid,
                    user_id=kari_id,
                    name="Bot",
                    scopes=AgentKeyScope.READ.value,
                    connection_key_hash="b" * 64,
                    connection_key_expires_at=now + timedelta(hours=24),
                    created_at=now,
                    expires_at=now + timedelta(days=365),
                    psd2_read_allowed=True,
                    mottak_mail_read_allowed=True,
                )
            )
            proj = Project(company_id=cid, code="P1", name="Prosjekt A", created_by_user_id=kari_id)
            db.add(proj)
            await db.flush()
            db.add_all(
                [
                    ProjectMember(company_id=cid, project_id=proj.id, user_id=kari_id),
                    ProjectMember(company_id=cid, project_id=proj.id, user_id=ola_id),
                    ActiveClockIn(
                        company_id=cid,
                        project_id=proj.id,
                        user_id=ola_id,
                        activity="Utvikling",
                        started_at=now - timedelta(minutes=10),
                    ),
                    NotificationCompanyMute(company_id=cid, user_id=kari_id),
                    NotificationCompanyMute(company_id=cid, user_id=ola_id),
                ]
            )
            await db.commit()

        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            plan = await closure.close_company(db, comp, user_id=kari_id, storage=storage)
            await db.commit()
            assert plan.retain_until is not None
            return plan.retain_until

    retain_until = _run(client, _seed_and_close)

    async def _verify_closed_and_purge() -> None:
        async with sessions() as db:
            assert (
                await db.scalar(
                    select(CommerceOAuthAttempt.id).where(CommerceOAuthAttempt.company_id == cid)
                )
                is None
            )
            ob_statuses = sorted(
                await db.scalars(
                    select(BankOnboarding.status).where(BankOnboarding.company_id == cid)
                )
            )
            assert ob_statuses == ["Cancelled", "Rejected"]

            delivery = await db.scalar(
                select(WebhookDelivery).where(WebhookDelivery.company_id == cid)
            )
            assert delivery is not None
            assert delivery.status == "failed"
            assert delivery.error_code == "company_closed"

            key = await db.scalar(select(AgentKey).where(AgentKey.company_id == cid))
            assert key is not None
            assert key.revoked_at is not None
            assert key.revoked_reason == AgentKeyStop.COMPANY_CLOSED
            assert key.psd2_read_allowed is False
            assert key.mottak_mail_read_allowed is False

            # Owner keeps project membership & mute; removed non-owner does not; active clock gone.
            proj_members = list(
                await db.scalars(
                    select(ProjectMember.user_id).where(ProjectMember.company_id == cid)
                )
            )
            assert proj_members == [kari_id]
            mutes = list(
                await db.scalars(
                    select(NotificationCompanyMute.user_id).where(
                        NotificationCompanyMute.company_id == cid
                    )
                )
            )
            assert mutes == [kari_id]
            assert (
                await db.scalar(select(ActiveClockIn.id).where(ActiveClockIn.company_id == cid))
                is None
            )

            # Seed an idempotency record for this company and verify purge_expired clears it.
            db.add(
                IdempotencyRecord(
                    actor_key=f"user:{kari_id}",
                    company_scope=cid,
                    method="POST",
                    path=f"/api/v1/companies/slettede/{cid}/gjenapne",
                    idempotency_key="idem-reopen-1",
                    request_hash="c" * 64,
                    state="completed",
                    status_code=200,
                    created_at=now,
                    expires_at=now + timedelta(hours=24),
                )
            )
            await db.commit()

        async with sessions() as db:
            purged = await closure.purge_expired(
                db, storage, today=retain_until + timedelta(days=1)
            )
            assert purged == [cid]

        async with sessions() as db:
            assert (
                await db.scalar(
                    select(IdempotencyRecord.id).where(IdempotencyRecord.company_scope == cid)
                )
                is None
            )

    _run(client, _verify_closed_and_purge)


# --- 3. In-flight SAF-T import blocks immediate deletion in erase_account -----


def test_erase_account_refuses_when_empty_company_has_running_saft_import(
    client: TestClient,
) -> None:
    reg = register(client, KARI, full_name="Kari Saft")
    kari_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"])
    cid = int(company["id"])

    sessions = _sessions(client)

    async def _seed_import() -> None:
        async with sessions() as db:
            db.add(
                SaftImport(
                    company_id=cid,
                    created_by_user_id=kari_id,
                    status=ImportStatus.POSTING.value,
                )
            )
            await db.commit()

    _run(client, _seed_import)

    resp = write(client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD})
    assert resp.status_code == 409
    assert resp.json()["code"] == "company_closure_blocked"

    async def _verify_untouched() -> None:
        async with sessions() as db:
            assert await db.get(User, kari_id) is not None
            assert await db.get(Company, cid) is not None

    _run(client, _verify_untouched)


# --- 4. _settle_organizations clears name_is_placeholder ----------------------


def test_settle_organizations_clears_placeholder_flag_and_keeps_slug_stable(
    client: TestClient,
) -> None:
    reg = register(client, KARI, full_name="Kari Plassholder")
    kari_id = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    company = create_company(client, org_id)
    cid = int(company["id"])
    ola = join_company(client, cid, email=OLA, role="owner", full_name="Ola Medeier")
    ola_id = int(ola["user"]["id"])
    per = join_company(client, cid, email=PER, role="owner", full_name="Per Tredje")
    _ = per

    sessions = _sessions(client)

    async def _exercise() -> tuple[str, str, bool]:
        async with sessions() as db:
            # Give Ola an OrganizationMembership on the same org too.
            db.add(
                OrganizationMembership(
                    organization_id=org_id,
                    user_id=ola_id,
                    role=OrganizationRole.OWNER,
                )
            )
            await db.commit()

        # Kari erases -> org renamed from placeholder to "Konto <id>", flag cleared.
        async with sessions() as db:
            kari = await db.get(User, kari_id)
            assert kari is not None
            await erasure.erase_account(db, kari, record_ledger=False)
            await db.commit()

        async with sessions() as db:
            org = await db.get(Organization, org_id)
            assert org is not None
            first_slug = org.slug
            assert org.name == f"Konto {org_id}"
            assert org.name_is_placeholder is False

        # Ola also erases -> org still holds company, slug MUST NOT churn to konto-<id>-2.
        async with sessions() as db:
            ola_row = await db.get(User, ola_id)
            assert ola_row is not None
            await erasure.erase_account(db, ola_row, record_ledger=False)
            await db.commit()

        async with sessions() as db:
            org = await db.get(Organization, org_id)
            assert org is not None
            return first_slug, org.slug, org.name_is_placeholder

    first_slug, second_slug, is_placeholder = _run(client, _exercise)
    assert second_slug == first_slug
    assert is_placeholder is False


# --- 5. Statutory has_books checks for standalone records ---------------------


def test_has_books_detects_standalone_statutory_records(client: TestClient) -> None:
    reg = register(client, KARI, full_name="Kari Lovkrav")
    org_id = int(reg["memberships"][0]["organization_id"])
    comp_dict = create_company(client, org_id, name="Sjekk AS")
    cid = int(comp_dict["id"])
    sessions = _sessions(client)

    async def _check_one(seed_fn: Any) -> bool:
        async with sessions() as db:
            assert await erasure.has_books(db, cid) is False
            await seed_fn(db, cid)
            await db.flush()
            result = await erasure.has_books(db, cid)
            await db.rollback()
            return result

    async def _seed_shareholder(db: AsyncSession, cid: int) -> None:
        db.add(Shareholder(company_id=cid, kind="selskap", name="Aksjonær AS"))

    async def _seed_sykmelding(db: AsyncSession, cid: int) -> None:
        db.add(
            NavSykmelding(
                company_id=cid,
                nav_sykmelding_id="syk-1",
                underenhet_orgnr="910000012",
                start_date=date(2026, 2, 1),
                end_date=date(2026, 2, 14),
            )
        )

    async def _seed_forespoersel(db: AsyncSession, cid: int) -> None:
        db.add(
            NavForespoersel(
                company_id=cid,
                api_family="sykepenger",
                nav_forespoersel_id="for-1",
                underenhet_orgnr="910000012",
                ytelse="SYKEPENGER",
                status="ACTIVE",
            )
        )

    async def _seed_fee_entry(db: AsyncSession, cid: int) -> None:
        db.add(
            BankPaymentFeeEntry(
                company_id=cid,
                transaction_ref="tx-fee-1",
                kind="domestic",
                unit_price_excl_vat=Decimal("2.50"),
                occurred_at=utc_now(),
            )
        )

    async def _seed_liquidation(db: AsyncSession, cid: int) -> None:
        db.add(LiquidationCase(company_id=cid, dissolution_decision_date=date(2026, 3, 1)))

    async def _seed_elimination(db: AsyncSession, cid: int) -> None:
        grp = CompanyGroup(company_id=cid, name="Konsern")
        db.add(grp)
        await db.flush()
        db.add(
            IntercompanyElimination(
                company_id=cid,
                group_id=grp.id,
                financial_year=2026,
                account_number="3000",
                debit=Decimal("1000.00"),
                credit=Decimal("0.00"),
                description="Konsernsalg",
            )
        )

    async def _seed_tax_schedule(db: AsyncSession, cid: int) -> None:
        db.add(
            AdvancedTaxSchedule(
                company_id=cid,
                financial_year=2026,
                schedule_kind="konsernbidrag",
                payload_json="{}",
            )
        )

    for seed in (
        _seed_shareholder,
        _seed_sykmelding,
        _seed_forespoersel,
        _seed_fee_entry,
        _seed_liquidation,
        _seed_elimination,
        _seed_tax_schedule,
    ):
        assert _run(client, lambda s=seed: _check_one(s)) is True


# --- 6. pitr_scrub dirty tombstone & remnant detection parity -----------------


def test_pitr_scrub_detects_and_cleans_all_tombstone_remnants(
    client: TestClient, tmp_path: Any
) -> None:
    reg = register(client, KARI, full_name="Kari Gravstein")
    kari_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"])
    cid = int(company["id"])
    # Post voucher as Kari BEFORE join_company (which switches session to Ola),
    # so Kari is named by retained books and becomes a tombstone on erasure.
    assert record(client, cid, type_code="varekjop", gross_amount="100.00").status_code == 201
    join_company(client, cid, email=OLA, role="owner", full_name="Ola Eier")

    now = utc_now()
    original_deleted_at = now - timedelta(days=2)
    sessions = _sessions(client)
    store = pitr_ledger.LocalErasureLedgerStore(tmp_path / "ledger", include_prefix=False)

    async def _exercise() -> None:
        # Erase Kari cleanly first, then inject dirty preference flags + remnants.
        async with sessions() as db:
            kari = await db.get(User, kari_id)
            assert kari is not None
            await erasure.erase_account(db, kari, record_ledger=False)
            await db.commit()

        async with sessions() as db:
            kari = await db.get(User, kari_id)
            assert kari is not None
            kari.deleted_at = original_deleted_at
            kari.hide_agent_invite_warning = True
            kari.mottak_direct_account = True
            key = AgentKey(
                company_id=cid,
                user_id=kari_id,
                name="ResurrectedBot",
                scopes=AgentKeyScope.READ.value,
                connection_key_hash="d" * 64,
                connection_key_expires_at=now + timedelta(hours=24),
                created_at=now,
                expires_at=now + timedelta(days=365),
                revoked_at=now,
                revoked_reason=AgentKeyStop.ACCOUNT_DELETED,
                last_used_client="ClaudeDesktop/1.0",
            )
            db.add(key)
            await db.flush()
            appr = AgentApproval(
                company_id=cid,
                key_id=key.id,
                kind=AgentApprovalKind.REQUEST,
                status=AgentApprovalStatus.PENDING,
                scope="write",
                label="opprette bilag",
                body=b'{"secret": 1}',
                created_at=now,
                expires_at=now + timedelta(days=14),
            )
            db.add(appr)
            await db.flush()
            db.add(
                AgentApprovalFile(
                    approval_id=appr.id,
                    field="file",
                    filename="kvittering.pdf",
                    content_type="application/pdf",
                    size=5,
                    content=b"%PDF-",
                )
            )
            db.add(
                OrganizationInvitation(
                    organization_id=int(company["organization_id"]),
                    company_id=cid,
                    email="ny@example.no",
                    role=OrganizationRole.VIEWER,
                    token_hash="e" * 64,
                    invited_by_user_id=kari_id,
                    created_at=now,
                    expires_at=now + timedelta(days=7),
                )
            )
            db.add(
                IdempotencyRecord(
                    actor_key=f"user:{kari_id}",
                    company_scope=cid,
                    method="POST",
                    path="/api/v1/companies/1/cashflow",
                    idempotency_key="idem-user-1",
                    request_hash="f" * 64,
                    state="completed",
                    status_code=201,
                    created_at=now,
                    expires_at=now + timedelta(hours=24),
                )
            )
            db.add(
                Employee(
                    company_id=cid,
                    full_name="Kari Ansatt",
                    user_id=kari_id,
                    fnr_encrypted=b"enc",
                    fnr_hmac="9" * 64,
                    fnr_masked="010190 *****",
                )
            )
            await db.commit()

        await pitr_ledger.record_user_erasure(user_id=kari_id, keeps_name=True, ledger_store=store)

        dry = await pitr_scrub.scrub_database(sessions, ledger_store=store, apply=False)
        assert [(a.target_id, a.action) for a in dry.actions] == [
            (kari_id, "would_strip_tombstone")
        ]

        applied = await pitr_scrub.scrub_database(sessions, ledger_store=store, apply=True)
        assert [(a.target_id, a.action) for a in applied.actions] == [
            (kari_id, "stripped_tombstone")
        ]

        async with sessions() as db:
            kari = await db.get(User, kari_id)
            assert kari is not None
            assert kari.deleted_at is not None
            assert kari.deleted_at.replace(tzinfo=None) == original_deleted_at.replace(tzinfo=None)
            assert kari.hide_agent_invite_warning is False
            assert kari.mottak_direct_account is False
            key_row = await db.scalar(select(AgentKey).where(AgentKey.user_id == kari_id))
            assert key_row is not None and key_row.last_used_client is None
            appr_row = await db.scalar(select(AgentApproval).where(AgentApproval.company_id == cid))
            assert appr_row is not None and appr_row.body is None
            file_row = await db.scalar(select(AgentApprovalFile))
            assert file_row is not None and file_row.content is None
            inv_row = await db.scalar(
                select(OrganizationInvitation).where(
                    OrganizationInvitation.email == "ny@example.no"
                )
            )
            assert inv_row is not None and inv_row.invited_by_user_id is None
            assert (
                await db.scalar(
                    select(IdempotencyRecord.id).where(
                        IdempotencyRecord.actor_key == f"user:{kari_id}"
                    )
                )
                is None
            )
            emp_row = await db.scalar(select(Employee).where(Employee.company_id == cid))
            assert emp_row is not None and emp_row.user_id is None

        # Second pass must be strictly idempotent (0 actions).
        clean = await pitr_scrub.scrub_database(sessions, ledger_store=store, apply=False)
        assert clean.resurrected_count == 0

    _run(client, _exercise)


# --- 7. pruning sweeps for AgentToken, AgentApproval payloads, UserEmailToken -


def test_pruning_cleans_expired_agent_tokens_approvals_and_email_tokens(
    client: TestClient,
) -> None:
    reg = register(client, KARI, full_name="Kari Rydd")
    kari_id = int(reg["user"]["id"])
    company = create_company(client, reg["memberships"][0]["organization_id"])
    cid = int(company["id"])

    now = utc_now()
    sessions = _sessions(client)

    async def _exercise() -> pruning.PruneResult:
        async with sessions() as db:
            live_key = AgentKey(
                company_id=cid,
                user_id=kari_id,
                name="LiveKey",
                scopes=AgentKeyScope.READ.value,
                connection_key_hash="1" * 64,
                connection_key_expires_at=now + timedelta(hours=24),
                created_at=now - timedelta(days=5),
                expires_at=now + timedelta(days=360),
            )
            revoked_key = AgentKey(
                company_id=cid,
                user_id=kari_id,
                name="RevokedKey",
                scopes=AgentKeyScope.READ.value,
                connection_key_hash="2" * 64,
                connection_key_expires_at=now + timedelta(hours=24),
                created_at=now - timedelta(days=5),
                expires_at=now + timedelta(days=360),
                revoked_at=now - timedelta(hours=1),
                revoked_reason=AgentKeyStop.PERSON,
            )
            db.add_all([live_key, revoked_key])
            await db.flush()

            # 1 expired AgentToken (prune) + 1 live AgentToken (keep).
            db.add_all(
                [
                    AgentToken(
                        key_id=live_key.id,
                        kind=AgentTokenKind.ACCESS,
                        token_hash="3" * 64,
                        created_at=now - timedelta(hours=2),
                        expires_at=now - timedelta(hours=1),
                    ),
                    AgentToken(
                        key_id=live_key.id,
                        kind=AgentTokenKind.REFRESH,
                        token_hash="4" * 64,
                        created_at=now - timedelta(minutes=5),
                        expires_at=now + timedelta(days=30),
                    ),
                ]
            )

            # 4 approvals: expired pending (clear), revoked-key pending (clear),
            # live pending (keep), and DONE (keep body, clear file).
            a_expired = AgentApproval(
                company_id=cid,
                key_id=live_key.id,
                kind=AgentApprovalKind.REQUEST,
                status=AgentApprovalStatus.PENDING,
                scope="write",
                label="utlopt",
                body=b'{"expired": true}',
                created_at=now - timedelta(days=20),
                expires_at=now - timedelta(days=6),
            )
            a_revoked = AgentApproval(
                company_id=cid,
                key_id=revoked_key.id,
                kind=AgentApprovalKind.REQUEST,
                status=AgentApprovalStatus.PENDING,
                scope="write",
                label="stoppet",
                body=b'{"revoked": true}',
                created_at=now - timedelta(days=1),
                expires_at=now + timedelta(days=13),
            )
            a_live = AgentApproval(
                company_id=cid,
                key_id=live_key.id,
                kind=AgentApprovalKind.REQUEST,
                status=AgentApprovalStatus.PENDING,
                scope="write",
                label="aktiv",
                body=b'{"live": true}',
                created_at=now - timedelta(hours=1),
                expires_at=now + timedelta(days=13),
            )
            a_done = AgentApproval(
                company_id=cid,
                key_id=live_key.id,
                kind=AgentApprovalKind.REQUEST,
                status=AgentApprovalStatus.DONE,
                scope="write",
                label="utfort",
                body=b'{"done": true}',
                created_at=now - timedelta(days=10),
                expires_at=now - timedelta(days=1),
            )
            db.add_all([a_expired, a_revoked, a_live, a_done])
            await db.flush()
            db.add_all(
                [
                    AgentApprovalFile(
                        approval_id=a_expired.id,
                        field="file",
                        filename="exp.pdf",
                        content_type="application/pdf",
                        size=4,
                        content=b"exp!",
                    ),
                    AgentApprovalFile(
                        approval_id=a_live.id,
                        field="file",
                        filename="live.pdf",
                        content_type="application/pdf",
                        size=4,
                        content=b"live",
                    ),
                ]
            )

            # 3 UserEmailTokens: old expired (prune), recently expired inside 2h
            # rate-limit window (keep), and live future token (keep).
            db.add_all(
                [
                    UserEmailToken(
                        user_id=kari_id,
                        purpose=EmailTokenPurpose.CHANGE_EMAIL,
                        email=KARI,
                        new_email="abandoned@example.no",
                        token_hash="5" * 64,
                        created_at=now - timedelta(hours=5),
                        expires_at=now - timedelta(hours=4),
                    ),
                    UserEmailToken(
                        user_id=kari_id,
                        purpose=EmailTokenPurpose.RESET_PASSWORD,
                        email=KARI,
                        token_hash="6" * 64,
                        created_at=now - timedelta(minutes=45),
                        expires_at=now - timedelta(minutes=15),
                    ),
                    UserEmailToken(
                        user_id=kari_id,
                        purpose=EmailTokenPurpose.VERIFY_EMAIL,
                        email=KARI,
                        token_hash="7" * 64,
                        created_at=now - timedelta(minutes=5),
                        expires_at=now + timedelta(hours=23),
                    ),
                ]
            )
            await db.commit()

        async with sessions() as db:
            res = await pruning.prune_expired(db, now=now)
            await db.commit()
            assert list(await db.scalars(select(AgentToken.token_hash))) == ["4" * 64]
            assert sorted(
                await db.scalars(
                    select(UserEmailToken.token_hash).where(
                        UserEmailToken.token_hash.in_(["5" * 64, "6" * 64, "7" * 64])
                    )
                )
            ) == [
                "6" * 64,
                "7" * 64,
            ]
            by_label = {a.label: a.body for a in await db.scalars(select(AgentApproval))}
            assert by_label["utlopt"] is None
            assert by_label["stoppet"] is None
            assert by_label["aktiv"] == b'{"live": true}'
            assert by_label["utfort"] == b'{"done": true}'
            files_by_name = {
                f.filename: f.content for f in await db.scalars(select(AgentApprovalFile))
            }
            assert files_by_name["exp.pdf"] is None
            assert files_by_name["live.pdf"] == b"live"
            return res

    res = _run(client, _exercise)
    assert res.agent_tokens == 1
    assert res.approval_payloads == 3  # 1 file + 2 bodies
    assert res.email_tokens == 1


# --- 8. Metadata-wide invariant: zero unhandled app_user FKs or storage keys --


def test_every_app_user_fk_and_company_storage_key_is_accounted_for() -> None:
    core_models.load_all_core_models()

    def _attr_refs(module: Any) -> set[tuple[str, str]]:
        tree = ast.parse(inspect.getsource(module))
        return {
            (node.value.id, node.attr)
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
        }

    erasure_refs = _attr_refs(erasure)
    checks_refs = _attr_refs(_erasure_checks)
    closure_refs = _attr_refs(closure)
    table_to_cls = {
        str(getattr(m.local_table, "name", "")): m.class_.__name__ for m in Base.registry.mappers
    }

    unhandled_user_fks: list[str] = []
    uncollected_storage_keys: list[str] = []
    # Exempt non-company or working-store-only storage keys.
    exempt_storage_cols = {
        ("feedback", "screenshot_storage_key"),
        ("saft_import_file", "storage_key"),
    }

    for tname, table in sorted(Base.metadata.tables.items()):
        cls_name = table_to_cls.get(tname, "")
        for fk in table.foreign_keys:
            if fk.column.table.name == "app_user":
                ref = (cls_name, fk.parent.name)
                if ref not in erasure_refs and ref not in checks_refs:
                    unhandled_user_fks.append(f"{tname}.{fk.parent.name}")
        for col in table.columns:
            if (
                "storage_key" in col.name
                and (tname, col.name) not in exempt_storage_cols
                and (cls_name, col.name) not in closure_refs
            ):
                uncollected_storage_keys.append(f"{tname}.{col.name}")

    assert unhandled_user_fks == []
    assert uncollected_storage_keys == []
