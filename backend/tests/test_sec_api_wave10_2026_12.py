"""Wave 10 security, concurrency, lock-free I/O, and cleanup regression tests for api/v1."""

from __future__ import annotations

import asyncio
import inspect
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.requests import Request

from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aarsregnskap.errors import AarsregnskapNotSubmittableError
from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingStatus
from myntos.api.deps import get_document_storage
from myntos.api.deps_cookies import _flow_cookie
from myntos.api.v1 import (
    _altinn_inflight,
    agent,
    approvals_render,
    integration_keys,
    klienter_nokler,
    mva_feedback,
    mva_filing,
    mva_helpers,
)
from myntos.api.v1.aarsregnskap import helpers as aarsregnskap_helpers
from myntos.api.v1.aarsregnskap import prepare_submit as aarsregnskap_prepare_submit
from myntos.api.v1.aarsregnskap import signing_archive as aarsregnskap_signing
from myntos.api.v1.aksjonaer import filing as aksjonaer_filing
from myntos.api.v1.ansattportal import helpers as ansattportal_helpers
from myntos.api.v1.auth import helpers as auth_helpers
from myntos.api.v1.auth import oidc_callback, oidc_start
from myntos.api.v1.oauth_mcp import discovery as oauth_discovery
from myntos.api.v1.oauth_mcp import mcp_routes, oauth_routes
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.api.v1.skattemelding import helpers as skattemelding_helpers
from myntos.api.v1.skattemelding import submission as skattemelding_submission
from myntos.api.v1.skattemelding import validation as skattemelding_validation
from myntos.auth.oidc import OidcError
from myntos.auth.tokens import hash_token
from myntos.core.clock import utc_now
from myntos.core.mail import NullMailer
from myntos.domain.identity.models import IdentityProvider, OAuthIntent, OAuthLoginAttempt, User
from myntos.domain.ledger.models import Company
from myntos.domain.mva import naering as naering_module
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.errors import FilingNotSubmittableError
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType
from myntos.integrations.aarsregnskap import AarsregnskapClientError, InstanceStatusResult
from myntos.integrations.altinn.instances import DataElement, Instance, InstanceRef
from myntos.integrations.skatteetaten import client as skattemelding_integration
from myntos.integrations.skatteetaten import mva as mva_integration
from myntos.skattemelding.errors import SkattemeldingNotSubmittableError
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus
from myntos.storage.base import ObjectNotFoundError
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write
from tests.test_cashflow_api import create_company

ORG_WAVE10 = "910000101"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _setup_company(client: TestClient, *, email: str) -> int:
    session = register(client, email=email, full_name="Wave10 Sikkerhet")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORG_WAVE10, name="Wave10 Sikkerhet AS")
    return int(company["id"])


def _instance(
    ref: InstanceRef,
    *,
    data: tuple[DataElement, ...] = (),
    current_task: str | None = None,
    process_ended: bool = False,
) -> Instance:
    return Instance(
        ref=ref,
        data=data,
        current_task=current_task,
        process_ended=process_ended,
        raw={},
    )


# --- #3: Stale pending TTL markers, BaseException shield, unsubmitted feedback ---


def test_altinn_inflight_markers_respect_ttl_and_legacy_fallback() -> None:
    now = utc_now()
    fresh = _altinn_inflight.make_pending_instance_marker(now=now)
    stale = _altinn_inflight.make_pending_instance_marker(
        now=now - _altinn_inflight.STALE_INFLIGHT_ALTINN_TIMEOUT - timedelta(seconds=1)
    )
    assert len(fresh) < 80
    assert _altinn_inflight.is_pending_instance_marker(fresh)
    assert _altinn_inflight.is_pending_instance_marker("pending")
    assert not _altinn_inflight.is_pending_instance_marker("12345/abcd")
    assert not _altinn_inflight.is_stale_pending_instance_marker(fresh, now=now)
    assert _altinn_inflight.is_stale_pending_instance_marker(stale, now=now)
    assert not _altinn_inflight.is_stale_pending_instance_marker(
        "pending", fallback_started_at=now - timedelta(minutes=2), now=now
    )
    assert _altinn_inflight.is_stale_pending_instance_marker(
        "pending", fallback_started_at=now - timedelta(minutes=15), now=now
    )

    sign_fresh = _altinn_inflight.make_signing_inflight_marker(now=now)
    sign_stale = _altinn_inflight.make_signing_inflight_marker(
        now=now - _altinn_inflight.STALE_INFLIGHT_ALTINN_TIMEOUT - timedelta(seconds=1)
    )
    assert _altinn_inflight.is_signing_inflight_marker(sign_fresh)
    assert _altinn_inflight.is_active_signing_inflight_marker(sign_fresh, now=now)
    assert not _altinn_inflight.is_active_signing_inflight_marker(sign_stale, now=now)


def test_mva_and_skattemelding_stale_pending_recovery_unblocks_and_live_blocks() -> None:
    now = utc_now()
    stale_mva = MvaFiling(
        id=1,
        company_id=1,
        year=2025,
        period_type=PeriodType.TO_MAANEDER.value,
        period_index=1,
        category="alminnelig",
        status=FilingStatus.VALIDERT.value,
        altinn_instance_id=_altinn_inflight.make_pending_instance_marker(
            now=now - timedelta(minutes=15)
        ),
        validated_at=now - timedelta(minutes=15),
    )
    mva_feedback.refuse_if_inflight_mva_submission([stale_mva], recover=False)
    assert stale_mva.status == FilingStatus.VALIDERT.value
    mva_feedback.refuse_if_inflight_mva_submission([stale_mva], recover=True)
    assert stale_mva.status == FilingStatus.FEILET.value
    assert stale_mva.altinn_instance_id is None
    assert stale_mva.error == _altinn_inflight.STALE_PENDING_ERROR_NB

    live_mva = MvaFiling(
        id=2,
        company_id=1,
        year=2025,
        period_type=PeriodType.TO_MAANEDER.value,
        period_index=1,
        category="alminnelig",
        status=FilingStatus.VALIDERT.value,
        altinn_instance_id=_altinn_inflight.make_pending_instance_marker(now=now),
        validated_at=now,
    )
    with pytest.raises(FilingNotSubmittableError):
        mva_feedback.refuse_if_inflight_mva_submission([live_mva], recover=True)

    stale_skatt = SkattemeldingFiling(
        id=10,
        company_id=1,
        year=2025,
        status=SkattemeldingStatus.VALIDERT.value,
        altinn_instance_id=_altinn_inflight.make_pending_instance_marker(
            now=now - timedelta(minutes=15)
        ),
        validated_at=now - timedelta(minutes=15),
    )
    skattemelding_helpers.refuse_if_inflight_skattemelding([stale_skatt], recover=True)
    assert stale_skatt.status == SkattemeldingStatus.FEILET.value
    assert stale_skatt.altinn_instance_id is None

    live_skatt = SkattemeldingFiling(
        id=11,
        company_id=1,
        year=2025,
        status=SkattemeldingStatus.VALIDERT.value,
        altinn_instance_id=_altinn_inflight.make_pending_instance_marker(now=now),
        validated_at=now,
    )
    with pytest.raises(SkattemeldingNotSubmittableError):
        skattemelding_helpers.refuse_if_inflight_skattemelding([live_skatt], recover=True)


def test_mva_fetch_feedback_clears_unsubmitted_validert_and_preuploads_r2(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """#3 & #15: Confirmed-unsubmitted VALIDERT transitions to FEILET; R2 upload precedes lock."""
    cid = _setup_company(client, email="wave10-mva-fb@example.no")
    sessions = _sessions(client)

    async def _seed_mva(status_val: str, instance_id: str) -> int:
        async with sessions() as db:
            row = MvaFiling(
                company_id=cid,
                year=2025,
                period_type=PeriodType.TO_MAANEDER.value,
                period_index=1,
                category="alminnelig",
                status=status_val,
                reference=f"ref-wave10-{status_val}",
                content_hash="hash-wave10",
                fastsatt_merverdiavgift=Decimal("0.00"),
                lines=[],
                melding_xml="<mvaMelding/>",
                validation_xml=(
                    "<valideringsresultat><status>ingen avvik</status></valideringsresultat>"
                ),
                validation_status="ingen avvik",
                altinn_instance_id=instance_id,
            )
            db.add(row)
            await db.commit()
            return row.id

    unsub_id = asyncio.run(
        _seed_mva(FilingStatus.VALIDERT.value, "50012345/11111111-2222-3333-4444-555555555551")
    )
    sendt_id = asyncio.run(
        _seed_mva(FilingStatus.SENDT.value, "50012345/11111111-2222-3333-4444-555555555552")
    )

    async def _fake_login(*_args: Any, **_kwargs: Any) -> tuple[None, str]:
        return None, "idp-token"

    class _FakeToken:
        value = "altinn-token"

    async def _fake_exchange(_tok: str) -> _FakeToken:
        return _FakeToken()

    class _UnsubmittedClient:
        async def feedback(
            self, ref: InstanceRef, *, altinn_token: str
        ) -> mva_integration.MvaFeedback:
            return mva_integration.MvaFeedback(
                instance=_instance(ref, process_ended=False),
                documents={},
            )

    monkeypatch.setattr("myntos.api.v1.mva.government_login_for", _fake_login)
    monkeypatch.setattr("myntos.api.v1.mva.exchange_id_porten_token", _fake_exchange)
    monkeypatch.setattr("myntos.api.v1.mva._client", _UnsubmittedClient)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/innsendinger/{unsub_id}/tilbakemelding",
    )
    assert res.status_code == 200, res.text
    assert res.json()["status"] == FilingStatus.FEILET.value
    assert res.json()["error"] == _altinn_inflight.UNSUBMITTED_INSTANCE_ERROR_NB

    events: list[str] = []
    real_lock = mva_helpers.lock_company_and_mva_filing

    async def _traced_lock(*args: Any, **kwargs: Any) -> MvaFiling:
        events.append("lock")
        return await real_lock(*args, **kwargs)

    storage = LocalDocumentStorage(tmp_path / "mva-fb")
    real_save = storage.save

    async def _traced_save(*args: Any, **kwargs: Any) -> str:
        events.append("storage.save")
        return str(await real_save(*args, **kwargs))

    monkeypatch.setattr(mva_filing, "lock_company_and_mva_filing", _traced_lock)
    monkeypatch.setattr(storage, "save", _traced_save)

    class _CompletedClient:
        async def feedback(
            self, ref: InstanceRef, *, altinn_token: str
        ) -> mva_integration.MvaFeedback:
            el = DataElement(
                id="el-1",
                data_type="kvittering",
                content_type="application/pdf",
                size=15,
                filename="kvittering.pdf",
            )
            return mva_integration.MvaFeedback(
                instance=_instance(ref, data=(el,), process_ended=True),
                documents={"kvittering": b"%PDF-1.4\n%%EOF\n"},
            )

    monkeypatch.setattr("myntos.api.v1.mva._client", _CompletedClient)
    app: Any = client.app
    prev_override = app.dependency_overrides.get(get_document_storage)
    app.dependency_overrides[get_document_storage] = lambda: storage
    try:
        res2 = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/innsendinger/{sendt_id}/tilbakemelding",
        )
    finally:
        if prev_override is not None:
            app.dependency_overrides[get_document_storage] = prev_override
        else:
            app.dependency_overrides.pop(get_document_storage, None)

    assert res2.status_code == 200, res2.text
    assert events == ["storage.save", "lock"], events


def test_r2_orphan_cleanup_on_concurrent_feedback_duplicate(
    client: TestClient, tmp_path: Path
) -> None:
    """#15: Duplicate feedback data_type already recorded under lock deletes orphaned blob."""
    cid = _setup_company(client, email="wave10-orphan@example.no")
    sessions = _sessions(client)
    storage = LocalDocumentStorage(tmp_path / "orphan")

    async def _run() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            filing = MvaFiling(
                company_id=cid,
                year=2025,
                period_type=PeriodType.TO_MAANEDER.value,
                period_index=2,
                category="alminnelig",
                status=FilingStatus.SENDT.value,
                reference="ref-dup",
                content_hash="hash-dup",
                fastsatt_merverdiavgift=Decimal("0.00"),
                lines=[],
                melding_xml="<mvaMelding/>",
                validation_xml="<valideringsresultat/>",
                validation_status="ingen avvik",
                altinn_instance_id="50012345/11111111-2222-3333-4444-555555555553",
            )
            db.add(filing)
            await db.commit()
            filing = await mva_helpers.lock_company_and_mva_filing(db, company, filing.id)
            existing_key = await storage.save(
                content=b"%PDF-existing", filename="kvittering.pdf", content_type="application/pdf"
            )
            await mva_service.record_document(
                db,
                filing,
                data_type="kvittering",
                filename="kvittering.pdf",
                content_type="application/pdf",
                content=b"%PDF-existing",
                storage_key=existing_key,
            )
            await db.commit()

            ref = InstanceRef.parse("50012345/11111111-2222-3333-4444-555555555553")
            feedback = mva_integration.MvaFeedback(
                instance=_instance(ref, process_ended=True),
                documents={"kvittering": b"%PDF-race-copy"},
            )
            uploaded = await mva_feedback.upload_feedback_blobs(storage, feedback, skip_types=set())
            assert len(uploaded) == 1
            race_key = uploaded[0].storage_key
            assert await storage.load(race_key) == b"%PDF-race-copy"

            locked = await mva_helpers.lock_company_and_mva_filing(db, company, filing.id)
            orphans = await mva_feedback.record_feedback_documents(db, locked, feedback, uploaded)
            await db.commit()
            assert orphans == [race_key]
            await _altinn_inflight.delete_orphan_blobs(storage, orphans, context="test")
            with pytest.raises(ObjectNotFoundError):
                await storage.load(race_key)
            assert await storage.load(existing_key) == b"%PDF-existing"

    asyncio.run(_run())


# --- #5: Aarsregnskap signing guard + SIGNERT/MOTTATT preservation ---


def test_aarsregnskap_signing_guard_blocks_concurrent_and_preserves_signert(
    client: TestClient,
) -> None:
    """#5: Active signing marker blocks concurrent sign; error never downgrades SIGNERT."""
    cid = _setup_company(client, email="wave10-aars-sign@example.no")
    sessions = _sessions(client)

    async def _run() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            user = await db.scalar(select(User).where(User.email == "wave10-aars-sign@example.no"))
            assert user is not None

            filing = await aarsregnskap_service.create_filing(
                db,
                company=company,
                year=2025,
                status=AarsregnskapFilingStatus.LAAST.value,
                auth_method="systembruker",
                altinn_instance_id="50012345/11111111-2222-3333-4444-555555555554",
                hovedskjema_data_id="h1",
                underskjema_data_id="u1",
                altinn_portal_url="https://brg.apps.tt02.altinn.no/brg/app",
                content_hash="hash-sign",
                aarsresultat=Decimal("1000.00"),
                sum_eiendeler=Decimal("5000.00"),
                sum_egenkapital=Decimal("4000.00"),
                fastsettelsedato=date(2026, 3, 1),
                bekreftende_representant="Ola Nordmann",
                hovedskjema_xml="<h/>",
                underskjema_xml="<u/>",
                validation_issues=[],
                findings=[],
                created_by_user_id=user.id,
                error=_altinn_inflight.make_signing_inflight_marker(),
            )
            await db.commit()

            resp = aarsregnskap_helpers._filing_resp(filing)
            assert resp.error is None

            class _DummyClient:
                async def sign_and_submit(self, *_a: Any, **_kw: Any) -> InstanceStatusResult:
                    raise AssertionError("must not call Altinn while signing marker is active")

            with pytest.raises(AarsregnskapNotSubmittableError):
                await aarsregnskap_helpers.execute_locked_sign_and_submit(
                    db,
                    company=company,
                    user=user,
                    filing_id=filing.id,
                    altinn_instance_id="50012345/11111111-2222-3333-4444-555555555554",
                    ref=InstanceRef.parse("50012345/11111111-2222-3333-4444-555555555554"),
                    client=_DummyClient(),  # type: ignore[arg-type]
                    altinn_token="tok",
                    expected_content_hash=None,
                    failure_detail_nb="feil",
                )

            filing.error = _altinn_inflight.make_signing_inflight_marker(
                now=utc_now() - timedelta(minutes=15)
            )
            await db.commit()

            class _RacingErrorClient:
                async def sign_and_submit(self, *_a: Any, **_kw: Any) -> InstanceStatusResult:
                    async with sessions() as other_db:
                        other = await other_db.get(AarsregnskapFiling, filing.id)
                        assert other is not None
                        other.status = AarsregnskapFilingStatus.SIGNERT.value
                        other.signed_at = utc_now()
                        other.error = None
                        await other_db.commit()
                    raise AarsregnskapClientError("already signed (409)", status_code=409)

            out = await aarsregnskap_helpers.execute_locked_sign_and_submit(
                db,
                company=company,
                user=user,
                filing_id=filing.id,
                altinn_instance_id="50012345/11111111-2222-3333-4444-555555555554",
                ref=InstanceRef.parse("50012345/11111111-2222-3333-4444-555555555554"),
                client=_RacingErrorClient(),  # type: ignore[arg-type]
                altinn_token="tok",
                expected_content_hash=None,
                failure_detail_nb="feil",
            )
            assert getattr(out, "status_code", None) == 502

            reloaded = await aarsregnskap_service.get_filing(db, company, filing.id)
            assert reloaded.status == AarsregnskapFilingStatus.SIGNERT.value

            class _RacingCancelClient:
                async def sign_and_submit(self, *_a: Any, **_kw: Any) -> InstanceStatusResult:
                    async with sessions() as other_db:
                        other = await other_db.get(AarsregnskapFiling, filing.id)
                        assert other is not None
                        other.status = AarsregnskapFilingStatus.MOTTATT.value
                        other.error = None
                        await other_db.commit()
                    raise asyncio.CancelledError

            reloaded.status = AarsregnskapFilingStatus.LAAST.value
            await db.commit()
            with pytest.raises(asyncio.CancelledError):
                await aarsregnskap_helpers.execute_locked_sign_and_submit(
                    db,
                    company=company,
                    user=user,
                    filing_id=filing.id,
                    altinn_instance_id="50012345/11111111-2222-3333-4444-555555555554",
                    ref=InstanceRef.parse("50012345/11111111-2222-3333-4444-555555555554"),
                    client=_RacingCancelClient(),  # type: ignore[arg-type]
                    altinn_token="tok",
                    expected_content_hash=None,
                    failure_detail_nb="feil",
                )
            reloaded2 = await aarsregnskap_service.get_filing(db, company, filing.id)
            assert reloaded2.status == AarsregnskapFilingStatus.MOTTATT.value

    asyncio.run(_run())


# --- #17: OIDC callback commits consumed_at before exchange; oidc_start resolves URL first ---


def test_oidc_start_resolves_authorization_url_before_inserting_attempt(
    client: TestClient,
) -> None:
    """#17: Failed OIDC discovery must not hold a transaction or leave an OAuthLoginAttempt row."""
    sessions = _sessions(client)

    class _FailingOidcClient:
        async def authorization_url(self, **_kwargs: Any) -> str:
            raise OidcError("discovery down")

    async def _run() -> None:
        async with sessions() as db:
            with pytest.raises(OidcError):
                await oidc_start._begin(
                    db,
                    _FailingOidcClient(),  # type: ignore[arg-type]
                    IdentityProvider.GOOGLE,
                    intent=OAuthIntent.LOGIN,
                    owner_id=None,
                    redirect_to="/",
                    ui_locales="nb",
                )
            rows = list(await db.scalars(select(OAuthLoginAttempt)))
            assert rows == []

    asyncio.run(_run())


def test_oidc_callback_commits_consumed_at_before_code_exchange_cancellation(
    client: TestClient,
) -> None:
    """#17: Single-use consumed_at survives CancelledError during exchange_code."""
    sessions = _sessions(client)

    async def _run() -> None:
        now = utc_now()
        state = "wave10-oidc-state-token"
        async with sessions() as db:
            db.add(
                OAuthLoginAttempt(
                    provider=IdentityProvider.GOOGLE,
                    state=state,
                    nonce="wave10-nonce",
                    code_verifier="wave10-verifier",
                    redirect_to="/",
                    created_at=now,
                    expires_at=now + timedelta(minutes=10),
                    intent=OAuthIntent.LOGIN,
                    user_id=None,
                )
            )
            await db.commit()

        class _CancellingOidcClient:
            async def exchange_code(self, **_kwargs: Any) -> Any:
                raise asyncio.CancelledError

        digest = hash_token(state)
        cookie_header = f"{_flow_cookie(digest)}={digest}"
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/auth/google/callback",
            "headers": [(b"cookie", cookie_header.encode("ascii"))],
            "query_string": b"",
        }
        req = Request(scope)

        async with sessions() as db:
            with pytest.raises(asyncio.CancelledError):
                await oidc_callback._complete_provider_callback(
                    identity_provider=IdentityProvider.GOOGLE,
                    client=_CancellingOidcClient(),  # type: ignore[arg-type]
                    request=req,
                    db=db,
                    signed_in=None,
                    current=None,
                    post=NullMailer(),
                    background=BackgroundTasks(),
                    code="auth-code-123",
                    state=state,
                    error=None,
                )

        async with sessions() as verify_db:
            attempt = await verify_db.scalar(
                select(OAuthLoginAttempt).where(OAuthLoginAttempt.state == state)
            )
            assert attempt is not None
            assert attempt.consumed_at is not None

    asyncio.run(_run())


# --- #3, #4, #6, #15, #17, #39, #45 structural & consolidation guards ---


def test_wave10_lock_release_shield_and_cleanup_invariants() -> None:
    mva_src = inspect.getsource(mva_filing._submit_validated_filing)
    assert "except BaseException" in mva_src
    assert "run_uninterruptible" in mva_src
    assert "upload_feedback_blobs" in mva_src
    assert mva_src.index("upload_feedback_blobs") < mva_src.index("record_feedback_documents")

    skatt_sub_src = inspect.getsource(skattemelding_submission.submit_filing)
    assert "except BaseException" in skatt_sub_src
    assert "run_uninterruptible" in skatt_sub_src
    lock_pos = skatt_sub_src.index("filing = await _lock_filing_row()")
    pending_pos = skatt_sub_src.index("make_pending_instance_marker()")
    locked_slice = skatt_sub_src[lock_pos:pending_pos]
    assert "_refuse_if_inflight_submission" in locked_slice
    assert "_refuse_if_already_filed" in locked_slice
    assert "_current_hash_for" in locked_slice
    skatt_fb_src = inspect.getsource(skattemelding_submission.fetch_feedback)
    assert skatt_fb_src.index("_upload_answer_blob") < skatt_fb_src.index(
        "lock_company_for_skattemelding_write"
    )

    prep_sys_src = inspect.getsource(aarsregnskap_prepare_submit.prepare_with_systembruker)
    assert prep_sys_src.index("release_db_before_io") < prep_sys_src.index("get_token")
    prep_idp_src = inspect.getsource(aarsregnskap_prepare_submit.prepare_or_submit_with_idporten)
    assert prep_idp_src.index("release_db_before_io") < prep_idp_src.index(
        "_call_exchange_id_porten_token"
    )
    durable_src = inspect.getsource(aarsregnskap_prepare_submit._prepare_instance_durably)
    assert durable_src.index("await db.commit()") < durable_src.index("create_instance")
    assert "lock_company_and_aarsregnskap_filing" in durable_src
    assert "run_uninterruptible" in durable_src

    aksj_src = inspect.getsource(aksjonaer_filing.send_aksjonaer)
    assert aksj_src.index("release_db_before_io") < aksj_src.index("get_access_token")
    assert aksj_src.index("get_access_token") < aksj_src.index("lock_company_for_aksjonaer_write")
    assert aksj_src.index("lock_company_for_aksjonaer_write") < aksj_src.index("lock_share_class")
    assert "_lock_company_and_aksjonaer_filing" in aksj_src
    assert "run_uninterruptible" in aksj_src

    from myntos.api.v1.skattemelding import validation_enk as skattemelding_validation_enk

    val_src = inspect.getsource(skattemelding_validation.validate_year)
    val_enk_src = inspect.getsource(skattemelding_validation_enk)
    assert val_src.count("release_db_before_io") + val_enk_src.count("release_db_before_io") >= 4
    poll_src = inspect.getsource(skattemelding_validation.poll_validation_job)
    assert poll_src.index("release_db_before_io") < poll_src.index("validate_async_status")

    assert "execute_locked_sign_and_submit" in inspect.getsource(
        aarsregnskap_signing.sign_aarsregnskap_filing
    )

    assert "form=approval.form" in inspect.getsource(approvals_render.build_shown_response)

    assert not hasattr(ansattportal_helpers, "_today_oslo")
    assert not hasattr(oauth_discovery, "_send_quietly")
    mail_helper = "_send_quietly"
    for mod in (agent, integration_keys, klienter_nokler, oauth_routes, mcp_routes, auth_helpers):
        assert getattr(mod, mail_helper) is auth_helpers.send_mail_quietly


def test_skattemelding_answer_upload_orphan_helper(tmp_path: Path) -> None:
    """#15: upload_answer_blob skips when already_stored=True and saves when False."""
    storage = LocalDocumentStorage(tmp_path / "skatt-fb")
    ref = InstanceRef.parse("50012345/11111111-2222-3333-4444-555555555555")
    answer = skattemelding_integration.SkattemeldingAnswer(
        instance=_instance(ref, process_ended=True),
        content=b"<skattemeldingResponse/>",
        element=DataElement(
            id="e1",
            data_type=skattemelding_integration.FEEDBACK_DATA_TYPE,
            content_type="application/xml",
            size=24,
            filename="tilbakemelding.xml",
        ),
    )

    async def _run() -> None:
        skipped = await skattemelding_helpers.upload_answer_blob(
            storage, answer, already_stored=True
        )
        assert skipped is None
        uploaded = await skattemelding_helpers.upload_answer_blob(
            storage, answer, already_stored=False
        )
        assert uploaded is not None
        assert await storage.load(uploaded.storage_key) == b"<skattemeldingResponse/>"
        await _altinn_inflight.delete_orphan_blobs(storage, [uploaded.storage_key], context="test")
        with pytest.raises(ObjectNotFoundError):
            await storage.load(uploaded.storage_key)

    asyncio.run(_run())


def test_mva_submit_cancelled_during_create_instance_clears_pending(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """#3: CancelledError during Altinn create_instance clears pending marker via asyncio.shield."""
    cid = _setup_company(client, email="wave10-mva-cancel@example.no")
    sessions = _sessions(client)

    async def _run() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            user = await db.scalar(select(User).where(User.email == "wave10-mva-cancel@example.no"))
            assert user is not None

            setup = await naering_module.load(db, company)
            chosen = setup.main
            termin = chosen.termin(2025, 1)
            melding = await mva_service.build_melding(db, company, termin, chosen, setup)
            filing = MvaFiling(
                company_id=cid,
                year=termin.year,
                period_type=termin.period_type.value,
                period_index=termin.index,
                category=chosen.category.value,
                status=FilingStatus.VALIDERT.value,
                reference="ref-cancel",
                content_hash=mva_service.content_hash(melding),
                fastsatt_merverdiavgift=melding.fastsatt_merverdiavgift,
                lines=[],
                melding_xml="<mvaMelding/>",
                validation_xml="<valideringsresultat/>",
                validation_status="ingen avvik",
                altinn_instance_id=None,
            )
            db.add(filing)
            await db.commit()

            class _FakeToken:
                value = "altinn-tok"

            monkeypatch.setattr(
                "myntos.api.v1.mva.exchange_id_porten_token",
                AsyncMock(return_value=_FakeToken()),
            )

            class _CancellingClient:
                async def create_instance(self, **_kw: Any) -> Any:
                    raise asyncio.CancelledError

            with pytest.raises(asyncio.CancelledError):
                await mva_filing._submit_validated_filing(
                    db,
                    LocalDocumentStorage(tmp_path / "mva-cancel"),
                    company=company,
                    user=user,
                    filing=filing,
                    current=melding,
                    termin=termin,
                    chosen=chosen,
                    setup=setup,
                    orgnr=ORG_WAVE10,
                    client=_CancellingClient(),  # type: ignore[arg-type]
                    government_token="idp-tok",
                )

        async with sessions() as verify_db:
            reloaded = await verify_db.get(MvaFiling, filing.id)
            assert reloaded is not None
            assert reloaded.altinn_instance_id is None
            assert reloaded.status == FilingStatus.FEILET.value

    asyncio.run(_run())
