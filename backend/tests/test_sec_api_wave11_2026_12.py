"""Wave 11 security, cancellation-safety, lock-free I/O, and cleanup tests for api/v1."""

from __future__ import annotations

import asyncio
import inspect
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.requests import Request

from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aarsregnskap.errors import AarsregnskapNotSubmittableError
from myntos.aarsregnskap.models import AarsregnskapFilingStatus
from myntos.aksjonaer import service as aksjonaer_service
from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingStatus
from myntos.api.deps import get_document_storage
from myntos.api.deps_cookies import _flow_cookie
from myntos.api.v1 import (
    _altinn_inflight,
    approvals,
    mva,
    mva_feedback,
    mva_filing,
    mva_helpers,
    mva_lookups,
    skatt,
)
from myntos.api.v1.aarsregnskap import drafts_docs as aarsregnskap_drafts_docs
from myntos.api.v1.aarsregnskap import helpers as aarsregnskap_helpers
from myntos.api.v1.aarsregnskap import prepare_submit as aarsregnskap_prepare_submit
from myntos.api.v1.aksjonaer import filing as aksjonaer_filing
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.api.v1.skattemelding import overview as skattemelding_overview
from myntos.api.v1.skattemelding import submission as skattemelding_submission
from myntos.api.v1.skattemelding import validation as skattemelding_validation
from myntos.auth.idporten.client import IdPortenError
from myntos.auth.tokens import hash_token
from myntos.core.clock import utc_now
from myntos.db.session import has_uncommitted_writes, release_db_before_io
from myntos.domain.identity.models import GovernmentLoginAttempt, User, UserSession
from myntos.domain.ledger.models import Company
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType
from myntos.integrations.altinn.instances import (
    AltinnInstanceError,
    DataElement,
    Instance,
    InstanceRef,
)
from myntos.integrations.skatteetaten import mva as mva_integration
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write
from tests.test_cashflow_api import create_company

ORG_WAVE11 = "910000101"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _setup_company(client: TestClient, *, email: str) -> int:
    session = register(client, email=email, full_name="Wave11 Sikkerhet")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORG_WAVE11, name="Wave11 Sikkerhet AS")
    return int(company["id"])


# --- #1: run_uninterruptible completes commit before session teardown ---


def test_run_uninterruptible_finishes_db_commit_before_teardown_on_cancel(
    client: TestClient,
) -> None:
    """#1: Cancelling caller waits for run_uninterruptible commit before AsyncSession closes."""
    cid = _setup_company(client, email="wave11-uninterruptible@example.no")
    sessions = _sessions(client)

    async def _run() -> None:
        async with sessions() as db:
            filing = MvaFiling(
                company_id=cid,
                year=2025,
                period_type=PeriodType.TO_MAANEDER.value,
                period_index=1,
                category="alminnelig",
                status=FilingStatus.VALIDERT.value,
                reference="ref-wave11-unint",
                content_hash="hash-unint",
                fastsatt_merverdiavgift=Decimal("0.00"),
                lines=[],
                melding_xml="<mvaMelding/>",
                validation_xml="<valideringsresultat/>",
                validation_status="ingen avvik",
                altinn_instance_id="50012345/22222222-2222-3333-4444-555555555551",
            )
            db.add(filing)
            await db.commit()
            filing_id = filing.id

        entered = asyncio.Event()
        events: list[str] = []

        async def _request_handler() -> None:
            async with sessions() as db:
                try:

                    async def _critical_commit() -> None:
                        entered.set()
                        await asyncio.sleep(0.05)
                        row = await db.get(MvaFiling, filing_id)
                        assert row is not None
                        row.status = FilingStatus.SENDT.value
                        await db.commit()
                        events.append("committed")

                    await _altinn_inflight.run_uninterruptible(_critical_commit())
                finally:
                    events.append("teardown")

        task = asyncio.create_task(_request_handler())
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        # Commit MUST finish strictly BEFORE AsyncSession teardown runs.
        assert events == ["committed", "teardown"], events
        async with sessions() as verify_db:
            reloaded = await verify_db.get(MvaFiling, filing_id)
            assert reloaded is not None
            assert reloaded.status == FilingStatus.SENDT.value

    asyncio.run(_run())


# --- #3: Aksjonær pre-HTTP recover=False leaves session clean for release_db_before_io ---


def test_aksjonaer_preflight_recover_false_leaves_db_clean_for_release(
    client: TestClient,
) -> None:
    """#3: Pre-HTTP latest_inflight_filing(recover=False) does not dirty db before HTTP."""
    cid = _setup_company(client, email="wave11-aksj-rec@example.no")
    sessions = _sessions(client)

    async def _run() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            sc = await aksjonaer_service.create_share_class(
                db,
                company=company,
                code="01",
                name="Ordinære aksjer",
                opening_par_value=Decimal("100.00"),
                isin=None,
            )
            filing = await aksjonaer_service.create_filing(
                db,
                company=company,
                share_class_id=sc.id,
                share_class_code=sc.code,
                year=2025,
                status=AksjonaerFilingStatus.SENDT.value,
                hovedskjema_xml="<h/>",
                underskjema_count=0,
                content_hash="hash-aksj-1",
                idempotency_key="idem-aksj-1",
                contact_email="a@example.no",
                contact_name="Ola",
                findings=[],
                submitted_by_user_id=None,
            )
            filing.submitted_at = utc_now() - timedelta(minutes=20)
            await db.commit()
            filing_id = filing.id
            sc_id = sc.id

        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            # Unlocked read-only pre-check: recover=False ignores stale row without flushing.
            active = await aksjonaer_service.latest_inflight_filing(
                db,
                company,
                share_class_id=sc_id,
                share_class_code="01",
                year=2025,
                allow_recover=False,
                recover=False,
            )
            assert active is None
            assert not has_uncommitted_writes(db)
            assert await release_db_before_io(db) is True

            # Under lock: recover=True transitions stale SENDT row to FEILET.
            active_locked = await aksjonaer_service.latest_inflight_filing(
                db,
                company,
                share_class_id=sc_id,
                share_class_code="01",
                year=2025,
                allow_recover=False,
                recover=True,
            )
            assert active_locked is None
            await db.commit()

        async with sessions() as verify_db:
            reloaded = await verify_db.get(AksjonaerFiling, filing_id)
            assert reloaded is not None
            assert reloaded.status == AksjonaerFilingStatus.FEILET.value

    asyncio.run(_run())


# --- #4: _guard_active_filing blocks uncertain-signing and stale-marker LAAST rows ---


def test_aarsregnskap_guard_blocks_uncertain_signing_and_stale_marker_laast(
    client: TestClient,
) -> None:
    """#4: _guard_active_filing never fails open on LAAST uncertain-sign or stale-marker rows."""
    cid = _setup_company(client, email="wave11-aars-guard@example.no")
    sessions = _sessions(client)

    async def _run() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            user = await db.scalar(select(User).where(User.email == "wave11-aars-guard@example.no"))
            assert user is not None

            # Case A: LAAST with uncertain signing error blocks even a different content_hash.
            f_uncertain = await aarsregnskap_service.create_filing(
                db,
                company=company,
                year=2024,
                status=AarsregnskapFilingStatus.LAAST.value,
                auth_method="id_porten",
                altinn_instance_id="50012345/22222222-2222-3333-4444-555555555552",
                hovedskjema_data_id="h1",
                underskjema_data_id="u1",
                altinn_portal_url="https://brg.apps.tt02.altinn.no/brg/app",
                content_hash="old-hash",
                aarsresultat=Decimal("100.00"),
                sum_eiendeler=Decimal("500.00"),
                sum_egenkapital=Decimal("400.00"),
                fastsettelsedato=date(2025, 4, 1),
                bekreftende_representant="Ola",
                hovedskjema_xml="<h/>",
                underskjema_xml="<u/>",
                validation_issues=[],
                findings=[],
                created_by_user_id=user.id,
                error=f"{aarsregnskap_helpers._UNCERTAIN_SIGN_DETAIL} (timeout)",
            )
            await db.commit()
            with pytest.raises(AarsregnskapNotSubmittableError):
                await aarsregnskap_prepare_submit._guard_active_filing(
                    db, company=company, year=2024, content_hash="new-hash", lock=True
                )
            await db.rollback()
            await db.refresh(company)
            await db.refresh(f_uncertain)

            # Case B: LAAST with expired (>10 min) __signing_inflight__ marker still blocks
            # duplicate prepares with the same content_hash.
            f_uncertain.error = _altinn_inflight.make_signing_inflight_marker(
                now=utc_now() - timedelta(minutes=15)
            )
            await db.commit()
            with pytest.raises(AarsregnskapNotSubmittableError):
                await aarsregnskap_prepare_submit._guard_active_filing(
                    db, company=company, year=2024, content_hash="old-hash", lock=True
                )
            await db.rollback()
            await db.refresh(company)
            await db.refresh(user)

            # Case C: Stale KLARGJORT(altinn_instance_id=None) > 10m auto-expires to FEILET.
            stale_prep = await aarsregnskap_service.create_filing(
                db,
                company=company,
                year=2025,
                status=AarsregnskapFilingStatus.KLARGJORT.value,
                auth_method="systembruker",
                altinn_instance_id=None,
                hovedskjema_data_id=None,
                underskjema_data_id=None,
                altinn_portal_url=None,
                content_hash="prep-hash",
                aarsresultat=Decimal("100.00"),
                sum_eiendeler=Decimal("500.00"),
                sum_egenkapital=Decimal("400.00"),
                fastsettelsedato=date(2026, 4, 1),
                bekreftende_representant="Ola",
                hovedskjema_xml="<h/>",
                underskjema_xml="<u/>",
                validation_issues=[],
                findings=[],
                created_by_user_id=user.id,
            )
            stale_prep.created_at = utc_now() - timedelta(minutes=15)
            await db.commit()
            await aarsregnskap_prepare_submit._guard_active_filing(
                db, company=company, year=2025, content_hash="prep-hash", lock=True
            )
            await db.commit()
            reloaded = await aarsregnskap_service.get_filing(db, company, stale_prep.id)
            assert reloaded.status == AarsregnskapFilingStatus.FEILET.value
            assert reloaded.error == _altinn_inflight.STALE_PREPARE_ERROR_NB

    asyncio.run(_run())


# --- #15: R2 delete_orphan_blobs runs AFTER db.rollback() on MOTTATT race ---


def test_mva_fetch_feedback_rolls_back_lock_before_deleting_orphan_blob(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """#15: When locked row is already MOTTATT, db.rollback() runs strictly before R2 delete."""
    cid = _setup_company(client, email="wave11-mva-orphan-order@example.no")
    sessions = _sessions(client)

    async def _seed() -> int:
        async with sessions() as db:
            row = MvaFiling(
                company_id=cid,
                year=2025,
                period_type=PeriodType.TO_MAANEDER.value,
                period_index=3,
                category="alminnelig",
                status=FilingStatus.SENDT.value,
                reference="ref-wave11-mottatt-race",
                content_hash="hash-race",
                fastsatt_merverdiavgift=Decimal("0.00"),
                lines=[],
                melding_xml="<mvaMelding/>",
                validation_xml=(
                    "<valideringsresultat><status>ingen avvik</status></valideringsresultat>"
                ),
                validation_status="ingen avvik",
                altinn_instance_id="50012345/22222222-2222-3333-4444-555555555553",
            )
            db.add(row)
            await db.commit()
            return row.id

    filing_id = asyncio.run(_seed())
    events: list[str] = []
    storage = LocalDocumentStorage(tmp_path / "orphan-order")
    real_delete = storage.delete

    async def _traced_delete(key: str) -> None:
        events.append("storage.delete")
        await real_delete(key)

    monkeypatch.setattr(storage, "delete", _traced_delete)

    real_lock = mva_helpers.lock_company_and_mva_filing

    async def _racing_lock(db: AsyncSession, company: Company, fid: int) -> MvaFiling:
        # Simulate another worker marking MOTTATT right before we acquire the lock,
        # and trace db.rollback to prove it runs before storage.delete.
        async with sessions() as other:
            other_row = await other.get(MvaFiling, fid)
            assert other_row is not None
            other_row.status = FilingStatus.MOTTATT.value
            await other.commit()
        real_rollback = db.rollback

        async def _traced_rollback() -> None:
            events.append("db.rollback")
            await real_rollback()

        monkeypatch.setattr(db, "rollback", _traced_rollback)
        return await real_lock(db, company, fid)

    monkeypatch.setattr(mva_filing, "lock_company_and_mva_filing", _racing_lock)

    async def _fake_login(*_a: Any, **_kw: Any) -> tuple[None, str]:
        return None, "idp"

    class _Tok:
        value = "altinn"

    async def _fake_exchange(_t: str) -> _Tok:
        return _Tok()

    class _Client:
        async def feedback(
            self, ref: InstanceRef, *, altinn_token: str
        ) -> mva_integration.MvaFeedback:
            el = DataElement(
                id="e1",
                data_type="kvittering",
                content_type="application/pdf",
                size=15,
                filename="kvittering.pdf",
            )
            return mva_integration.MvaFeedback(
                instance=Instance(
                    ref=ref, data=(el,), current_task=None, process_ended=True, raw={}
                ),
                documents={"kvittering": b"%PDF-1.4\n%%EOF\n"},
            )

    monkeypatch.setattr("myntos.api.v1.mva.government_login_for", _fake_login)
    monkeypatch.setattr("myntos.api.v1.mva.exchange_id_porten_token", _fake_exchange)
    monkeypatch.setattr("myntos.api.v1.mva._client", _Client)

    app: Any = client.app
    prev_override = app.dependency_overrides.get(get_document_storage)
    app.dependency_overrides[get_document_storage] = lambda: storage
    try:
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/innsendinger/{filing_id}/tilbakemelding",
        )
    finally:
        if prev_override is not None:
            app.dependency_overrides[get_document_storage] = prev_override
        else:
            app.dependency_overrides.pop(get_document_storage, None)

    assert res.status_code == 200, res.text
    assert res.json()["status"] == FilingStatus.MOTTATT.value
    assert events == ["db.rollback", "storage.delete"], events


# --- #16: Failed/cancelled confirm keeps KLARGJORT without uncertain-sign text ---


def test_aarsregnskap_confirm_failure_keeps_klargjort_without_uncertain_sign_copy(
    client: TestClient,
) -> None:
    """#16: Uncertain error or cancel during action=confirm never promotes KLARGJORT -> LAAST."""
    cid = _setup_company(client, email="wave11-aars-confirm@example.no")
    sessions = _sessions(client)

    async def _run() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            user = await db.scalar(
                select(User).where(User.email == "wave11-aars-confirm@example.no")
            )
            assert user is not None
            inst_id = "50012345/22222222-2222-3333-4444-555555555554"
            filing = await aarsregnskap_service.create_filing(
                db,
                company=company,
                year=2025,
                status=AarsregnskapFilingStatus.KLARGJORT.value,
                auth_method="systembruker",
                altinn_instance_id=inst_id,
                hovedskjema_data_id="h1",
                underskjema_data_id="u1",
                altinn_portal_url="https://brg.apps.tt02.altinn.no/brg/app",
                content_hash="hash-confirm",
                aarsresultat=Decimal("100.00"),
                sum_eiendeler=Decimal("500.00"),
                sum_egenkapital=Decimal("400.00"),
                fastsettelsedato=date(2026, 4, 1),
                bekreftende_representant="Ola",
                hovedskjema_xml="<h/>",
                underskjema_xml="<u/>",
                validation_issues=[],
                findings=[],
                created_by_user_id=user.id,
            )
            await db.commit()

            class _FailingConfirmApps:
                async def process_next(self, *_a: Any, **_kw: Any) -> Any:
                    raise AltinnInstanceError("confirm timeout (503)", status_code=503)

            class _FailingConfirmClient:
                _apps = _FailingConfirmApps()

                async def sign_and_submit(self, *_a: Any, **_kw: Any) -> Any:
                    raise AssertionError("sign_and_submit must not be called")

            out = await aarsregnskap_helpers.execute_locked_sign_and_submit(
                db,
                company=company,
                user=user,
                filing_id=filing.id,
                altinn_instance_id=inst_id,
                ref=InstanceRef.parse(inst_id),
                client=_FailingConfirmClient(),  # type: ignore[arg-type]
                altinn_token="tok",
                expected_content_hash=None,
                failure_detail_nb="Signeringen feilet.",
            )
            assert getattr(out, "status_code", None) == 502
            reloaded = await aarsregnskap_service.get_filing(db, company, filing.id)
            assert reloaded.status == AarsregnskapFilingStatus.KLARGJORT.value
            assert aarsregnskap_helpers._UNCERTAIN_SIGN_DETAIL not in (reloaded.error or "")

            class _CancelConfirmApps:
                async def process_next(self, *_a: Any, **_kw: Any) -> Any:
                    raise asyncio.CancelledError

            class _CancelConfirmClient:
                _apps = _CancelConfirmApps()

                async def sign_and_submit(self, *_a: Any, **_kw: Any) -> Any:
                    raise AssertionError("sign_and_submit must not be called")

            with pytest.raises(asyncio.CancelledError):
                await aarsregnskap_helpers.execute_locked_sign_and_submit(
                    db,
                    company=company,
                    user=user,
                    filing_id=filing.id,
                    altinn_instance_id=inst_id,
                    ref=InstanceRef.parse(inst_id),
                    client=_CancelConfirmClient(),  # type: ignore[arg-type]
                    altinn_token="tok",
                    expected_content_hash=None,
                    failure_detail_nb="Signeringen feilet.",
                )
            reloaded2 = await aarsregnskap_service.get_filing(db, company, filing.id)
            assert reloaded2.status == AarsregnskapFilingStatus.KLARGJORT.value
            assert reloaded2.error is None

    asyncio.run(_run())


# --- #17: idporten_callback commits consumed_at & idporten_start handles IdPortenError ---


def test_idporten_start_catches_error_and_callback_commits_consumed_at(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#17: idporten_start redirects cleanly on IdPortenError; callback commits before HTTP."""
    _setup_company(client, email="wave11-idporten@example.no")
    sessions = _sessions(client)

    class _BrokenStartClient:
        async def authorization_url(self, **_kw: Any) -> str:
            raise IdPortenError("digdir metadata unreachable")

    monkeypatch.setattr(skatt, "is_configured", lambda: True)
    monkeypatch.setattr(skatt, "vault_is_configured", lambda: True)
    monkeypatch.setattr(skatt, "get_client", _BrokenStartClient)

    start_res = client.get(
        "/api/v1/skatt/idporten/start?redirect_to=/mva/",
        follow_redirects=False,
    )
    assert start_res.status_code == 303, start_res.text
    assert "innlogging_ikke_mulig" in start_res.headers["location"]

    async def _verify_no_orphan_and_test_callback() -> None:
        async with sessions() as db:
            rows = list(await db.scalars(select(GovernmentLoginAttempt)))
            assert rows == []
            user = await db.scalar(select(User).where(User.email == "wave11-idporten@example.no"))
            assert user is not None
            now = utc_now()
            state = "wave11-idporten-state"
            db.add(
                GovernmentLoginAttempt(
                    user_id=user.id,
                    state=state,
                    nonce="wave11-nonce",
                    code_verifier="wave11-verifier",
                    redirect_to="/mva/",
                    requested_scope="openid",
                    created_at=now,
                    expires_at=now + timedelta(minutes=10),
                )
            )
            await db.commit()

        class _CancellingExchangeClient:
            async def exchange_code(self, **_kw: Any) -> Any:
                raise asyncio.CancelledError

        monkeypatch.setattr(skatt, "get_client", _CancellingExchangeClient)
        digest = hash_token(state)
        cookie_header = f"{_flow_cookie(digest)}={digest}"
        req = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/skatt/idporten/callback",
                "headers": [(b"cookie", cookie_header.encode("ascii"))],
                "query_string": b"",
            }
        )

        async with sessions() as db:
            signed_in = await db.scalar(
                select(User).where(User.email == "wave11-idporten@example.no")
            )
            assert signed_in is not None
            signed_in_session = await db.scalar(
                select(UserSession).where(UserSession.user_id == signed_in.id)
            )
            assert signed_in_session is not None
            with pytest.raises(asyncio.CancelledError):
                await skatt.idporten_callback(
                    request=req,
                    db=db,
                    signed_in=signed_in,
                    signed_in_session=signed_in_session,
                    code="idp-code",
                    state=state,
                    error=None,
                    error_description=None,
                )

        async with sessions() as verify_db:
            attempt = await verify_db.scalar(
                select(GovernmentLoginAttempt).where(GovernmentLoginAttempt.state == state)
            )
            assert attempt is not None
            assert attempt.consumed_at is not None

    asyncio.run(_verify_no_orphan_and_test_callback())


# --- #1, #2, #18, #39 structural & cleanup guards ---


def test_wave11_structural_and_cleanup_invariants() -> None:
    # #1: Zero bare asyncio.shield outside _altinn_inflight.run_uninterruptible.
    for fn in (
        mva_filing._submit_validated_filing,
        skattemelding_submission.submit_filing,
        aarsregnskap_helpers.execute_locked_sign_and_submit,
        aarsregnskap_prepare_submit._prepare_instance_durably,
        aksjonaer_filing.send_aksjonaer,
        approvals.approve,
    ):
        src = inspect.getsource(fn)
        assert "asyncio.shield" not in src
        assert "run_uninterruptible" in src

    # #2: poll_validation_job locks canonical User -> Company -> SkattemeldingValidationJob.
    poll_src = inspect.getsource(skattemelding_validation.poll_validation_job)
    assert poll_src.index("lock_company_for_skattemelding_write") < poll_src.index(
        "select(SkattemeldingValidationJob)"
    )

    # #18: release_db_before_io precedes external HTTP in all 4 sibling routes.
    prior_src = inspect.getsource(skattemelding_overview.fetch_prior_year_from_skatteetaten)
    assert prior_src.index("release_db_before_io") < prior_src.index("client.fetch")

    reg_src = inspect.getsource(mva_lookups.get_mva_register_status)
    assert reg_src.index("release_db_before_io") < reg_src.index("fetch_mva_register_status")
    sub_src = inspect.getsource(mva_lookups.get_mva_submission_status)
    assert sub_src.index("release_db_before_io") < sub_src.index("fetch_mva_submission_status")

    brreg_src = inspect.getsource(aarsregnskap_drafts_docs.fetch_aarsregnskap_from_brreg)
    assert brreg_src.index("release_db_before_io") < brreg_src.index("_call_fetch_brreg_regnskap")

    parties_src = inspect.getsource(skatt.authorized_parties_for)
    assert parties_src.index("release_db_before_io") < parties_src.index("exchange_id_porten_token")
    clients_src = inspect.getsource(skatt.delegated_clients_for)
    assert clients_src.index("release_db_before_io") < clients_src.index("exchange_id_porten_token")

    # #39: Wave 10 dead code removed.
    assert not hasattr(mva_helpers, "__all_inflight__")
    assert not hasattr(mva_feedback, "store_feedback")
    assert not hasattr(mva_filing, "_store_feedback")
    assert not hasattr(mva, "_store_feedback")
