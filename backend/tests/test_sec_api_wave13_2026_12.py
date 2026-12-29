"""Wave 13 regression tests for api/v1 lock releases, races, lock-free I/O, and dead re-exports."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aarsregnskap.errors import AarsregnskapNotSubmittableError
from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingStatus
from myntos.api.deps import CompanyContext, get_document_storage, get_mailer
from myntos.api.v1 import (
    _altinn_inflight,
    companies,
    lonn,
    mva,
    operator,
    parties,
    peppol,
    peppol_helpers,
)
from myntos.api.v1.aarsregnskap import archive_helpers as aarsregnskap_archive_helpers
from myntos.api.v1.aarsregnskap import helpers as aarsregnskap_helpers
from myntos.api.v1.aarsregnskap import signing_archive as aarsregnskap_signing_archive
from myntos.api.v1.faktura import documents as faktura_documents
from myntos.api.v1.faktura import settings as faktura_settings
from myntos.api.v1.open_banking_ztl import discovery_onboarding
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.core.mail import Delivery
from myntos.db import session as db_session
from myntos.db.session import release_db_before_io
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.identity.models import CompanyMembership, TotpLoginChallenge, User
from myntos.domain.ledger.models import Company
from myntos.domain.parter import warnings as party_warnings
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.errors import ReceivingAlreadyClaimedError
from myntos.domain.peppol.models import (
    PeppolRegistration,
    PeppolTransmission,
    TransmissionStatus,
)
from myntos.integrations import ademico, norgesbank, ztl
from myntos.integrations.aarsregnskap import InstanceStatusResult
from myntos.integrations.altinn.attachments import SKATTEMELDING_ATTACHMENT_RULES
from myntos.integrations.altinn.instances import InstanceRef
from myntos.integrations.altinn.tokens import AltinnToken
from myntos.skattemelding.models import SkattemeldingAttachment
from myntos.storage.base import ObjectNotFoundError
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write
from tests.test_cashflow_api import create_company

ORG_WAVE13 = "910000101"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _storage(client: TestClient) -> LocalDocumentStorage:
    app: Any = client.app
    storage: LocalDocumentStorage = app.dependency_overrides[get_document_storage]()
    return storage


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORG_WAVE13,
    name: str = "Wave13 Sikkerhet AS",
) -> int:
    session = register(client, email=email, full_name="Wave13 Sikkerhet")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=orgnr, name=name)
    return int(company["id"])


# --- #1: _persist_confirmed_lock releases tx & skips sign_and_submit if status moved ---


def test_aarsregnskap_persist_confirmed_lock_releases_tx_and_refuses_moved_status(
    client: TestClient,
) -> None:
    """#1: Moving KLARGJORT -> SIGNERT during confirm releases locks & skips sign_and_submit."""
    cid = _setup_company(client, email="wave13-aars-lock@example.no")
    sessions = _sessions(client)

    async def _exercise() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            user = await db.scalar(select(User).where(User.email == "wave13-aars-lock@example.no"))
            assert company is not None and user is not None
            row = await aarsregnskap_service.create_filing(
                db,
                company=company,
                year=2025,
                status=AarsregnskapFilingStatus.KLARGJORT.value,
                auth_method="systembruker",
                altinn_instance_id="50012345/aaaaaaaa-bbbb-4ccc-dddd-eeeeeeeeee13",
                hovedskjema_data_id="h-13",
                underskjema_data_id="u-13",
                altinn_portal_url="https://brg.apps.altinn.no/instance/13",
                content_hash="hash-13",
                aarsresultat=Decimal("1000"),
                sum_eiendeler=Decimal("5000"),
                sum_egenkapital=Decimal("4000"),
                fastsettelsedato=date(2026, 5, 1),
                bekreftende_representant="Ola Nordmann",
                hovedskjema_xml="<hoved/>",
                underskjema_xml="<under/>",
                validation_issues=[],
                findings=[],
                created_by_user_id=user.id,
            )
            await db.commit()
            filing_id = row.id

        sign_calls = 0

        class _FakeApps:
            async def process_next(
                self, _ref: Any, *, token: str, action: str
            ) -> dict[str, object]:
                del token, action
                # Simulate concurrent /status marking the filing SIGNERT while confirm runs.
                async with sessions() as other:
                    await other.execute(
                        update(AarsregnskapFiling)
                        .where(AarsregnskapFiling.id == filing_id)
                        .values(status=AarsregnskapFilingStatus.SIGNERT.value, error=None)
                    )
                    await other.commit()
                return {}

        class _FakeClient:
            _apps = _FakeApps()

            async def sign_and_submit(self, *_args: Any, **_kwargs: Any) -> Any:
                nonlocal sign_calls
                sign_calls += 1
                raise AssertionError("sign_and_submit must not be called when already SIGNERT")

        async with sessions() as db:
            company = await db.get(Company, cid)
            user = await db.scalar(select(User).where(User.email == "wave13-aars-lock@example.no"))
            assert company is not None and user is not None
            with pytest.raises(AarsregnskapNotSubmittableError):
                await aarsregnskap_helpers.execute_locked_sign_and_submit(
                    db,
                    company=company,
                    user=user,
                    filing_id=filing_id,
                    altinn_instance_id="50012345/aaaaaaaa-bbbb-4ccc-dddd-eeeeeeeeee13",
                    ref=InstanceRef.parse("50012345/aaaaaaaa-bbbb-4ccc-dddd-eeeeeeeeee13"),
                    client=_FakeClient(),  # type: ignore[arg-type]
                    altinn_token="altinn-tok",
                    expected_content_hash=None,
                    failure_detail_nb="Signering feilet.",
                )
            assert sign_calls == 0
            assert not db.in_transaction()

    asyncio.run(_exercise())


# --- #2: refresh_aarsregnskap_status never wipes concurrent /signer uncertain error ---


def test_aarsregnskap_refresh_status_does_not_wipe_concurrent_uncertain_sign_error(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#2: Stale pre-sign process_ended=False poll preserves concurrent _UNCERTAIN_SIGN_DETAIL."""
    cid = _setup_company(client, email="wave13-aars-race@example.no")
    sessions = _sessions(client)

    async def _seed() -> int:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            row = await aarsregnskap_service.create_filing(
                db,
                company=company,
                year=2025,
                status=AarsregnskapFilingStatus.LAAST.value,
                auth_method="systembruker",
                altinn_instance_id="50012345/aaaaaaaa-bbbb-4ccc-dddd-eeeeeeeeee22",
                hovedskjema_data_id="h-22",
                underskjema_data_id="u-22",
                altinn_portal_url="https://brg.apps.altinn.no/instance/22",
                content_hash="hash-22",
                aarsresultat=Decimal("1000"),
                sum_eiendeler=Decimal("5000"),
                sum_egenkapital=Decimal("4000"),
                fastsettelsedato=date(2026, 5, 1),
                bekreftende_representant="Ola Nordmann",
                hovedskjema_xml="<hoved/>",
                underskjema_xml="<under/>",
                validation_issues=[],
                findings=[],
                created_by_user_id=None,
                locked_at=utc_now(),
                error=None,
            )
            await db.commit()
            return row.id

    filing_id = asyncio.run(_seed())
    uncertain_err = f"{aarsregnskap_helpers._UNCERTAIN_SIGN_DETAIL} (ReadTimeout)"

    class _FakeClient:
        async def fetch_status(self, ref: Any, *, token: str) -> InstanceStatusResult:
            del token
            # Concurrent /signer timed out while /status was awaiting Altinn.
            async with sessions() as other:
                await other.execute(
                    update(AarsregnskapFiling)
                    .where(AarsregnskapFiling.id == filing_id)
                    .values(error=uncertain_err)
                )
                await other.commit()
            return InstanceStatusResult(
                ref=ref, process_ended=False, current_task="Task_Sign", artifacts=()
            )

    async def _fake_login(*_args: Any, **_kwargs: Any) -> tuple[Any, str]:
        return (None, "idporten-token")

    async def _fake_exchange(_token: str) -> AltinnToken:
        return AltinnToken(value="altinn-token", usable_until=utc_now() + timedelta(minutes=5))

    monkeypatch.setattr(
        aarsregnskap_signing_archive, "_require_app_url", lambda: "https://brg.test"
    )
    monkeypatch.setattr(aarsregnskap_signing_archive, "_call_government_login_for", _fake_login)
    monkeypatch.setattr(
        aarsregnskap_signing_archive, "_call_exchange_id_porten_token", _fake_exchange
    )
    monkeypatch.setattr(
        aarsregnskap_signing_archive, "_call_client_for", lambda _url: _FakeClient()
    )

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{filing_id}/status",
    )
    assert resp.status_code == 200, resp.text

    async def _read_err() -> str | None:
        async with sessions() as db:
            row = await db.get(AarsregnskapFiling, filing_id)
            assert row is not None
            return row.error

    assert asyncio.run(_read_err()) == uncertain_err


# --- #4: _altinn_inflight re-exports canonical db.session.run_uninterruptible ---


def test_altinn_inflight_reexports_canonical_run_uninterruptible() -> None:
    """#4: Single canonical run_uninterruptible in myntos.db.session."""
    assert _altinn_inflight.run_uninterruptible is db_session.run_uninterruptible


# --- #7: delete_orphan_blobs runs before db.refresh(company) & skips refresh on cancel ---


def test_aarsregnskap_archive_deletes_orphans_before_refresh_and_on_cancel(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#7: R2 orphan cleanup runs with zero open DB tx BEFORE db.refresh(company)."""
    cid = _setup_company(client, email="wave13-archive-order@example.no")
    sessions = _sessions(client)
    storage = _storage(client)

    async def _seed() -> int:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            row = await aarsregnskap_service.create_filing(
                db,
                company=company,
                year=2025,
                status=AarsregnskapFilingStatus.SIGNERT.value,
                auth_method="id_porten",
                altinn_instance_id="50012345/aaaaaaaa-bbbb-4ccc-dddd-eeeeeeeeee77",
                hovedskjema_data_id="h-77",
                underskjema_data_id="u-77",
                altinn_portal_url="https://brg.apps.altinn.no/instance/77",
                content_hash="hash-77",
                aarsresultat=Decimal("1000"),
                sum_eiendeler=Decimal("5000"),
                sum_egenkapital=Decimal("4000"),
                fastsettelsedato=date(2026, 5, 1),
                bekreftende_representant="Ola Nordmann",
                hovedskjema_xml="<hoved/>",
                underskjema_xml="<under/>",
                validation_issues=[],
                findings=[],
                created_by_user_id=None,
            )
            await db.commit()
            return row.id

    filing_id = asyncio.run(_seed())
    events: list[str] = []
    tx_during_delete: list[bool] = []
    orig_delete = storage.delete
    orig_refresh = AsyncSession.refresh

    async def _run() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None

            async def _spy_delete(key: str) -> None:
                events.append("storage.delete")
                tx_during_delete.append(db.in_transaction())
                await orig_delete(key)

            async def _spy_refresh(self: AsyncSession, instance: object, *a: Any, **kw: Any) -> Any:
                if isinstance(instance, Company):
                    events.append("db.refresh")
                return await orig_refresh(self, instance, *a, **kw)

            async def _boom_archive(*_a: Any, **_kw: Any) -> Any:
                raise RuntimeError("db error during archive")

            monkeypatch.setattr(storage, "delete", _spy_delete)
            monkeypatch.setattr(AsyncSession, "refresh", _spy_refresh)
            monkeypatch.setattr(aarsregnskap_service, "archive_document", _boom_archive)

            specs = [
                aarsregnskap_archive_helpers.AarsregnskapArchiveSpec(
                    document_type="hovedskjema",
                    filename="hoved.xml",
                    content_type="application/xml",
                    content=b"<hoved/>",
                )
            ]
            await aarsregnskap_archive_helpers.archive_aarsregnskap_documents(
                db, storage, company=company, filing_id=filing_id, specs=specs
            )
            assert tx_during_delete == [False]
            assert events == ["storage.delete", "db.refresh"]

            # On CancelledError, delete_orphan_blobs runs with zero tx and db.refresh is skipped.
            events.clear()
            tx_during_delete.clear()

            async def _cancel_archive(*_a: Any, **_kw: Any) -> Any:
                raise asyncio.CancelledError

            monkeypatch.setattr(aarsregnskap_service, "archive_document", _cancel_archive)
            with pytest.raises(asyncio.CancelledError):
                await aarsregnskap_archive_helpers.archive_aarsregnskap_documents(
                    db, storage, company=company, filing_id=filing_id, specs=specs
                )
            assert tx_during_delete == [False]
            assert events == ["storage.delete"]

    asyncio.run(_run())


# --- #8: refresh_faktura_transmission never resurrects FAILED -> PENDING ---


def test_peppol_refresh_transmission_never_resurrects_failed_send(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#8: Stale pending poll must not overwrite concurrently FAILED transmission."""
    cid = _setup_company(client, email="wave13-peppol-fail@example.no")
    sessions = _sessions(client)
    monkeypatch.setattr(ademico, "is_configured", lambda: True)

    async def _seed() -> tuple[int, int]:
        async with sessions() as db:
            await db.execute(
                update(Company)
                .where(Company.id == cid)
                .values(
                    verified_at=utc_now(),
                    address_line="Storgata 1",
                    postal_code="0155",
                    city="OSLO",
                )
            )
            company = await db.get(Company, cid)
            assert company is not None
            await peppol_service.record_registration(
                db,
                company=company,
                registration=None,
                remote_company_id="ademico-le-w13",
                remote_registration_id="ademico-reg-w13",
                verified=True,
                receiving_enabled=False,
            )
            await db.commit()
        ba = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bankkontoer",
            json={"account": "12345678903", "label": "Driftskonto"},
        )
        assert ba.status_code == 201, ba.text
        party = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/parties",
            json={"name": "Kunde AS", "party_type": "kunde", "orgnr": "910000128"},
        )
        assert party.status_code == 201, party.text
        inv = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura",
            json={
                "party_id": int(party.json()["id"]),
                "issue_date": "2026-03-10",
                "due_date": "2026-03-24",
                "delivery_date": "2026-03-10",
                "delivery_place": "Oslo",
                "lines": [
                    {
                        "description": "Konsulenttjenester",
                        "quantity": "1",
                        "unit_price": "1000.00",
                        "tax_code": "0",
                    }
                ],
            },
        )
        assert inv.status_code == 201, inv.text
        inv_id = int(inv.json()["id"])
        issued = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{inv_id}/utsted")
        assert issued.status_code in (200, 201), issued.text
        async with sessions() as db:
            tx = PeppolTransmission(
                company_id=cid,
                document_pk=inv_id,
                remote_document_id="ademico-tx-fail-race",
                recipient="0192:910000128",
                status=TransmissionStatus.PENDING,
                sent_at=utc_now(),
            )
            db.add(tx)
            await db.commit()
            return inv_id, tx.id

    inv_id, tx_id = asyncio.run(_seed())

    async def _exercise() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert company is not None and membership is not None
            context = CompanyContext(company=company, membership=membership, agent_key=None)

            async def _fake_delivery(_remote_id: str) -> ademico.Delivery:
                async with sessions() as other:
                    await other.execute(
                        update(PeppolTransmission)
                        .where(PeppolTransmission.id == tx_id)
                        .values(
                            status=TransmissionStatus.FAILED,
                            failure_category="rejected",
                            failure_message="Rejected by receiver AP",
                        )
                    )
                    await other.commit()
                return ademico.Delivery(
                    status="pending", failure_category=None, failure_message=None
                )

            monkeypatch.setattr(ademico, "delivery", _fake_delivery)
            resp = await peppol.refresh_faktura_transmission(
                document_id=inv_id, context=context, db=db
            )
            assert resp.status == TransmissionStatus.FAILED
            assert not db.in_transaction()

        async with sessions() as check_db:
            persisted = await check_db.get(PeppolTransmission, tx_id)
            assert persisted is not None
            assert persisted.status == TransmissionStatus.FAILED

    asyncio.run(_exercise())


# --- #12: Login email-OTP commits before SMTP & retires on failure; read-only I/O releases DB ---


def test_login_email_otp_commits_before_send_and_retires_on_failure(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#12: Email-OTP login commits challenge before post.send and deletes it if send fails."""
    email = "wave13-otp@example.no"
    password = "StrongWave13Password!42"
    register(client, email=email, full_name="Wave13 OTP", password=password)
    sessions = _sessions(client)

    async def _verify_email() -> int:
        async with sessions() as db:
            user = await db.scalar(select(User).where(User.email == email))
            assert user is not None
            user.email_verified_at = utc_now()
            await db.commit()
            return user.id

    user_id = asyncio.run(_verify_email())
    client.cookies.clear()

    committed_before_send: list[bool] = []

    class _FailingMail:
        configured = True

        async def send(self, _message: Any) -> Delivery:
            async with sessions() as check_db:
                row = await check_db.scalar(
                    select(TotpLoginChallenge).where(TotpLoginChallenge.user_id == user_id)
                )
                committed_before_send.append(row is not None)
            return Delivery(sent=False, error="smtp down")

    app: Any = client.app
    prev_override = app.dependency_overrides.get(get_mailer)
    app.dependency_overrides[get_mailer] = _FailingMail
    monkeypatch.setattr(get_settings(), "email_login_2fa_enabled", True)
    try:
        res = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
        )
    finally:
        if prev_override is None:
            app.dependency_overrides.pop(get_mailer, None)
        else:
            app.dependency_overrides[get_mailer] = prev_override

    assert res.status_code == 503, res.text
    assert res.json()["code"] == "email_delivery_unavailable"
    assert committed_before_send == [True]

    async def _remaining_challenges() -> int:
        async with sessions() as check_db:
            rows = list(
                await check_db.scalars(
                    select(TotpLoginChallenge).where(TotpLoginChallenge.user_id == user_id)
                )
            )
            return len(rows)

    assert asyncio.run(_remaining_challenges()) == 0


def test_wave13_read_only_io_routes_release_db_before_external_io(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#12: ZTL discovery, FX lookup, direct party register check, logos, and PDF release DB."""
    cid = _setup_company(client, email="wave13-read-io@example.no")
    events: list[str] = []
    orig_release = release_db_before_io

    def _spy_release(tag: str) -> Any:
        async def _wrapped(db: AsyncSession, *, commit_dirty: bool = False) -> bool:
            events.append(f"release:{tag}")
            return await orig_release(db, commit_dirty=commit_dirty)

        return _wrapped

    # 1) ZTL bank discovery
    monkeypatch.setattr(discovery_onboarding, "release_db_before_io", _spy_release("ztl"))

    async def _fake_banks(_country: str) -> list[Any]:
        events.append("ztl.list_supported_banks")
        return []

    monkeypatch.setattr(ztl.ZTL_CLIENT, "list_supported_banks", _fake_banks)
    r_banks = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/banker")
    assert r_banks.status_code == 200, r_banks.text
    assert events == ["release:ztl", "ztl.list_supported_banks"]

    # 2) Faktura FX rate lookup
    events.clear()
    monkeypatch.setattr(faktura_settings, "release_db_before_io", _spy_release("fx"))

    async def _fake_fx(_ccy: str, *, on: date) -> norgesbank.Rate:
        events.append("fx.lookup")
        return norgesbank.Rate(currency_code="EUR", quoted_on=on, kroner_per_unit=Decimal("11.50"))

    monkeypatch.setattr(faktura_service, "lookup_exchange_rate", _fake_fx)
    r_fx = client.get(f"/api/v1/companies/{cid}/faktura/valutakurs?valuta=EUR")
    assert r_fx.status_code == 200, r_fx.text
    assert events == ["release:fx", "fx.lookup"]

    # 3) Direct orgnr register check
    events.clear()
    monkeypatch.setattr(parties, "release_db_before_io", _spy_release("parties"))

    async def _fake_orgnr(orgnr: str, **_kwargs: Any) -> party_warnings.CounterpartyCheckResult:
        events.append("parties.check_orgnr")
        return party_warnings.CounterpartyCheckResult(
            party_pk=None,
            party_name="Test AS",
            party_type=None,
            orgnr=orgnr,
            checked=True,
            register_status="ok",
        )

    monkeypatch.setattr(party_warnings, "check_orgnr", _fake_orgnr)
    r_party = client.get(f"/api/v1/companies/{cid}/parter/registerkontroll?orgnr={ORG_WAVE13}")
    assert r_party.status_code == 200, r_party.text
    assert events == ["release:parties", "parties.check_orgnr"]

    # 4) Company logos batch
    events.clear()
    monkeypatch.setattr(companies, "release_db_before_io", _spy_release("logos"))

    async def _fake_logos(*_a: Any, **_kw: Any) -> list[Any]:
        events.append("logos.load_batch")
        return []

    monkeypatch.setattr(logo_service, "load_company_logos_batch", _fake_logos)
    r_logos = client.get("/api/v1/companies/logos")
    assert r_logos.status_code == 200, r_logos.text
    assert events == ["release:logos", "logos.load_batch"]

    # 5) Invoice PDF: list_extra_attachments runs BEFORE release_db_before_io + load_logo
    events.clear()
    monkeypatch.setattr(faktura_documents, "release_db_before_io", _spy_release("faktura_pdf"))
    orig_extras = portal_service.list_extra_attachments

    async def _spy_extras(*args: Any, **kwargs: Any) -> Any:
        events.append("list_extra_attachments")
        return await orig_extras(*args, **kwargs)

    async def _spy_load_logo(*_args: Any, **_kwargs: Any) -> None:
        events.append("load_logo")
        return None

    monkeypatch.setattr(portal_service, "list_extra_attachments", _spy_extras)
    monkeypatch.setattr(logo_service, "load_logo", _spy_load_logo)

    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"name": "PDF Kunde AS", "party_type": "kunde", "orgnr": "910000128"},
    )
    assert party.status_code == 201, party.text
    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": int(party.json()["id"]),
            "issue_date": "2026-03-10",
            "due_date": "2026-03-24",
            "lines": [
                {
                    "description": "Tjeneste",
                    "quantity": "1",
                    "unit_price": "100.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert inv.status_code == 201, inv.text
    r_pdf = client.get(f"/api/v1/companies/{cid}/faktura/{inv.json()['id']}/pdf")
    assert r_pdf.status_code == 200, r_pdf.text
    assert events == ["list_extra_attachments", "release:faktura_pdf", "load_logo"]
    assert hasattr(operator, "release_db_before_io")


# --- #16 & #17: Peppol IntegrityError -> 409; Skattemelding max_count locked re-check ---


def test_peppol_commit_receiving_state_translates_integrity_error_to_409(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#16: Concurrent unique-inbox IntegrityError maps to ReceivingAlreadyClaimedError (409)."""
    cid = _setup_company(client, email="wave13-peppol-409@example.no")
    sessions = _sessions(client)

    async def _exercise() -> None:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            reg = await peppol_service.record_registration(
                db,
                company=company,
                registration=None,
                remote_company_id="le-409",
                remote_registration_id="reg-409",
                verified=True,
                receiving_enabled=False,
            )
            await db.commit()

            async def _boom_commit() -> None:
                raise IntegrityError(
                    "UPDATE peppol_registration", {}, Exception("uq_peppol_registration_receiving")
                )

            monkeypatch.setattr(db, "commit", _boom_commit)
            with pytest.raises(ReceivingAlreadyClaimedError):
                await peppol_helpers.commit_receiving_state(db, reg, enabled=True)
            assert not db.in_transaction()

        # Verify reg stayed receiving_enabled=False after rollback.
        async with sessions() as verify_db:
            persisted = await verify_db.scalar(
                select(PeppolRegistration).where(PeppolRegistration.company_id == cid)
            )
            assert persisted is not None
            assert persisted.receiving_enabled is False

    asyncio.run(_exercise())


def test_skattemelding_attachment_rechecks_max_count_under_lock_and_deletes_orphan(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#17: Concurrent upload hitting max_count during R2 save fails 422 and deletes orphan blob."""
    cid = _setup_company(client, email="wave13-skatt-cap@example.no")
    sessions = _sessions(client)
    storage = _storage(client)
    max_count = SKATTEMELDING_ATTACHMENT_RULES.max_count

    async def _seed_almost_full() -> None:
        async with sessions() as db:
            for idx in range(max_count - 1):
                db.add(
                    SkattemeldingAttachment(
                        company_id=cid,
                        year=2025,
                        filename=f"doc-{idx}.pdf",
                        content_type="application/pdf",
                        byte_size=16,
                        sha256=f"{idx:064x}",
                        storage_key=f"seed-key-{idx}",
                    )
                )
            await db.commit()

    asyncio.run(_seed_almost_full())

    orig_save = storage.save
    saved_keys: list[str] = []

    async def _racy_save(*, content: bytes, filename: str, content_type: str) -> str:
        key = await orig_save(content=content, filename=filename, content_type=content_type)
        saved_keys.append(key)
        # Concurrent request fills the last slot while this upload is hitting R2.
        async with sessions() as other:
            other.add(
                SkattemeldingAttachment(
                    company_id=cid,
                    year=2025,
                    filename="racy-last.pdf",
                    content_type="application/pdf",
                    byte_size=16,
                    sha256="f" * 64,
                    storage_key="seed-key-last",
                )
            )
            await other.commit()
        return key

    monkeypatch.setattr(storage, "save", _racy_save)
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/2025/vedlegg",
        files={"file": ("overflow.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "skattemelding_attachment_invalid"
    assert len(saved_keys) == 1
    with pytest.raises(ObjectNotFoundError):
        asyncio.run(storage.load(saved_keys[0]))


# --- #22: Dead private re-exports removed from lonn.py & mva.py while preserving live seams ---


def test_lonn_and_mva_dead_private_reexports_removed_and_live_seams_kept() -> None:
    """#22: 20 dead lonn & 26 dead mva private re-exports gone; live seams preserved."""
    for dead_lonn in (
        "_benefit_response",
        "_deduction_response",
        "_pay_code_response",
        "_employee_response",
        "_parse_employment_date",
        "_run_response",
        "_fp_adj_line_response",
        "_nav_refund_response",
    ):
        assert not hasattr(lonn, dead_lonn)

    for dead_mva in (
        "_submit_validated_filing",
        "_NO_LOGIN",
        "_blockers",
        "_filing_response",
        "_local_register_fallback",
        "_apply_settings_update",
    ):
        assert not hasattr(mva, dead_mva)

    for live_mva in (
        "government_login_for",
        "exchange_id_porten_token",
        "_client",
        "_lookup_token",
        "_failed",
        "logger",
    ):
        assert hasattr(mva, live_mva)
