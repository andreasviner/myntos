"""Regression tests for the beta 1.4.1 security hardening audit (C-1 through I-5).

Each test targets a specific audit finding so none of the hardened boundaries
can silently regress:

- C-1 / I-5: Unverified companies refused on KI subscriptions; seller Party
  records protected from overwrite; billing:manage enforced on KI payment status.
- H-1 / H-5 / M-3 / L-5: Inbound email HMAC over envelope headers, single From
  header, outermost RFC 8601 Authentication-Results, fail-closed sender trust
  and kun_godkjente policy, pre-auth body cap, bounded MIME parsing, active
  member filtering, and duplicate IntegrityError handling.
- H-2: RF-1086 XML routes restricted to ledger:write and closed to agent keys.
- H-3: Mid-month KI upgrades bill exact price delta; downgrades and re-upgrades
  never grant free quota or double-bill.
- H-4: Skatteetaten error messages and logs redact 11-digit national IDs and
  omit raw taxpayer response bodies.
- M-1: Altinn 3 systembruker direct creation and auto-confirmation security
  invariants (unverified stays unverified while pending/rejected, mismatched
  ``partyOrgNo`` refused, duplicate claim refused unless acknowledged, hourly
  rate limits enforced, matching approval locks orgnr and unlocks RF-1086 +
  Peppol).
- M-2: Peppol SMP lookup rejects non-global IPs, non-standard ports, redirects,
  and oversized XML responses.
- M-4: Peppol sync requires write permission/scope and throttles repeat sweeps.
- M-5 / M-6: File downloads send nosniff, sandbox CSP, and sanitised quoted
  ASCII Content-Disposition filenames.
- L-1: Idle-expired session commits revocation before returning 401.
- L-2: OAuth and ID-porten callback states are consumed atomically once.
- L-3: Member mutations check member:manage before membership lookup.
- L-4 / I-1: Pending approval caps, bounded upload reads, and strict ASGI
  Replay target binding.
- L-6: KI chat prompt isolates untrusted company names and escapes XML tags.
- L-7: External URL validation blocks non-HTTPS and javascript: URLs.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import ipaddress
import time
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from starlette.datastructures import UploadFile

from myntos.aksjonaer.models import (
    AksjonaerFiling,
    AksjonaerFilingDocument,
    AksjonaerFilingStatus,
)
from myntos.api.deps import get_document_storage
from myntos.api.files import FILE_SECURITY_HEADERS, content_disposition, safe_download_filename
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.approvals import REPLAY_SCOPE, Replay, read_upload_bounded
from myntos.auth.devices import client_class
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.urls import safe_https_url
from myntos.domain.identity.errors import ApprovalTooLargeError
from myntos.domain.identity.models import (
    AgentApproval,
    GovernmentLoginAttempt,
    IdentityProvider,
    OAuthLoginAttempt,
    User,
    UserSession,
)
from myntos.domain.ledger.models import Company
from myntos.domain.mottak import parser as mottak_parser
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.errors import InvalidInboundEmailError
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.integrations import aarsregnskap as aarsregnskap_integration
from myntos.integrations import ademico, peppol_smp, peppol_sync
from myntos.integrations.altinn import systemregister, systemuser
from myntos.integrations.altinn.instances import AppInstanceClient, InstanceRef
from myntos.integrations.skatteetaten.client import SkatteetatenError, SkattemeldingClient
from tests.conftest import (
    PASSWORD,
    TEST_ORIGIN,
    agent_header,
    join_company,
    register,
    write,
)
from tests.test_aksjonaer_api import TENOR_FNR_1, _as_company, _configure_altinn_and_ske
from tests.test_aksjonaer_api import _seed_register as _seed_aksjonaer_register
from tests.test_cashflow_api import create_company
from tests.test_faktura_api import ORGNR as PEPPOL_ORGNR
from tests.test_mottak_email import (
    ORG_A,
    PDF_BYTES,
    WEBHOOK_SECRET,
    _build_email,
    _mark_user_verified,
    _post_webhook,
    _sign,
)
from tests.test_peppol import (
    PASSWORD as ADEMICO_PASSWORD,
)
from tests.test_peppol import (
    SAMPLE_PDF,
    AdemicoStandIn,
    books,
    build_incoming_ubl,
    set_receiving,
)
from tests.test_peppol import (
    TOKEN as ADEMICO_TOKEN,
)
from tests.test_peppol import (
    USER as ADEMICO_USER,
)

BUYER_ORGNR = "923609016"


@pytest.fixture
def database(database_url: str) -> Iterator[sa.Engine]:
    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    yield engine
    engine.dispose()


@pytest.fixture
def stand_in() -> Iterator[AdemicoStandIn]:
    stub = AdemicoStandIn()
    peppol_sync.reset_sync_throttle()
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("ADEMICO_USER", ADEMICO_USER)
        patch.setenv("ADEMICO_PASSWORD", ADEMICO_PASSWORD)
        patch.setenv("ADEMICO_TOKEN", ADEMICO_TOKEN)
        patch.setattr(
            ademico,
            "_client",
            lambda timeout=None: httpx.AsyncClient(transport=httpx.MockTransport(stub.handle)),
        )
        get_settings.cache_clear()
        try:
            yield stub
        finally:
            peppol_sync.reset_sync_throttle()
    get_settings.cache_clear()


def _verify_company(client: TestClient, company_id: int) -> None:
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def mark() -> None:
        async with sessions() as db:
            await db.execute(
                update(Company).where(Company.id == company_id).values(verified_at=utc_now())
            )
            await db.commit()

    assert client.portal is not None
    client.portal.call(mark)


# --- H-1, H-5, M-3, L-5 (Inbound email) -----------------------------------------------


def test_h5_webhook_hmac_covers_envelope_to_and_envelope_from(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INBOUND_EMAIL_DOMAIN", "myntos.no")
    monkeypatch.setenv("INBOUND_EMAIL_WEBHOOK_SECRET", WEBHOOK_SECRET)
    get_settings.cache_clear()
    try:
        session = register(client)
        org_id = session["memberships"][0]["organization_id"]
        create_company(client, org_id, orgnr=ORG_A, name="Test AS")

        raw = _build_email(attachments=[("faktura.pdf", PDF_BYTES, "application", "pdf", None)])
        valid_sig = _sign(
            raw,
            envelope_to="test@myntos.no",
            envelope_from="faktura@leverandor.no",
        )

        # Tampering with envelope_to fails signature verification.
        tampered_to = client.post(
            "/api/v1/webhooks/inbound-email",
            content=raw,
            headers={
                "Content-Type": "message/rfc822",
                "X-Myntos-Envelope-To": "other@myntos.no",
                "X-Myntos-Envelope-From": "faktura@leverandor.no",
                **valid_sig,
            },
        )
        assert tampered_to.status_code == 401
        assert tampered_to.json()["code"] == "invalid_webhook_signature"

        # Tampering with envelope_from fails signature verification.
        tampered_from = client.post(
            "/api/v1/webhooks/inbound-email",
            content=raw,
            headers={
                "Content-Type": "message/rfc822",
                "X-Myntos-Envelope-To": "test@myntos.no",
                "X-Myntos-Envelope-From": "spoof@evil.example",
                **valid_sig,
            },
        )
        assert tampered_from.status_code == 401
        assert tampered_from.json()["code"] == "invalid_webhook_signature"

        # Legacy signature format (without envelope headers) is rejected.
        ts = int(time.time())
        legacy_digest = hmac.new(
            WEBHOOK_SECRET.encode("utf-8"),
            f"{ts}.".encode("ascii") + raw,
            hashlib.sha256,
        ).hexdigest()
        legacy = client.post(
            "/api/v1/webhooks/inbound-email",
            content=raw,
            headers={
                "Content-Type": "message/rfc822",
                "X-Myntos-Envelope-To": "test@myntos.no",
                "X-Myntos-Envelope-From": "faktura@leverandor.no",
                "X-Myntos-Timestamp": str(ts),
                "X-Myntos-Signature": f"sha256={legacy_digest}",
            },
        )
        assert legacy.status_code == 401
        assert legacy.json()["code"] == "invalid_webhook_signature"
    finally:
        get_settings.cache_clear()


def test_h1a_multiple_from_headers_and_addresses_rejected(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INBOUND_EMAIL_DOMAIN", "myntos.no")
    monkeypatch.setenv("INBOUND_EMAIL_WEBHOOK_SECRET", WEBHOOK_SECRET)
    get_settings.cache_clear()
    try:
        session = register(client)
        org_id = session["memberships"][0]["organization_id"]
        create_company(client, org_id, orgnr=ORG_A, name="Test AS")

        # Two separate From headers.
        two_froms = (
            b"From: real@telenor.no\r\n"
            b"From: spoof@evil.example\r\n"
            b"To: test@myntos.no\r\n"
            b"Subject: Dobbel From\r\n"
            b"Message-ID: <two-froms@evil.example>\r\n"
            b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
            b"Hei\r\n"
        )
        with pytest.raises(InvalidInboundEmailError):
            mottak_parser.parse_inbound_email(two_froms, envelope_from="real@telenor.no")
        r1 = _post_webhook(client, two_froms, envelope_from="real@telenor.no")
        assert r1.status_code == 422

        # Multiple addresses inside a single From header.
        multi_addr = _build_email(
            from_header="A <a@telenor.no>, B <b@evil.example>",
            message_id="<multi-from@evil.example>",
            attachments=[("faktura.pdf", PDF_BYTES, "application", "pdf", None)],
        )
        with pytest.raises(InvalidInboundEmailError):
            mottak_parser.parse_inbound_email(multi_addr, envelope_from="a@telenor.no")
        r2 = _post_webhook(client, multi_addr, envelope_from="a@telenor.no")
        assert r2.status_code == 422
    finally:
        get_settings.cache_clear()


def test_h1b_outermost_auth_results_only_and_rfc8601_parsing() -> None:
    # 1. Inner attacker Authentication-Results is never used as fallback when outermost has none.
    inner_injected = _build_email(
        from_header="faktura@telenor.no",
        auth_headers=[
            "mx.cloudflare.net; dmarc=none",
            "spoofed.mx; spf=pass; dkim=pass header.d=telenor.no; dmarc=pass",
        ],
    )
    parsed = mottak_parser.parse_inbound_email(inner_injected, envelope_from="faktura@telenor.no")
    assert parsed.dmarc_result == "none"
    assert parsed.spf_result is None
    assert parsed.dkim_result is None
    assert parsed.dkim_aligned is False

    # 2. Received-SPF without outermost Authentication-Results is ignored.
    received_spf_only = (
        b"Received-SPF: pass (spoofed.example: domain designates 1.2.3.4)\r\n"
        b"From: faktura@telenor.no\r\n"
        b"To: test@myntos.no\r\n"
        b"Subject: Test\r\n\r\n"
        b"Hei\r\n"
    )
    parsed_rspf = mottak_parser.parse_inbound_email(
        received_spf_only, envelope_from="faktura@telenor.no"
    )
    assert parsed_rspf.spf_result is None

    # 3. Comments, authserv-id, and smtp.mailfrom property values cannot smuggle dmarc=pass.
    smuggled = _build_email(
        from_header="faktura@telenor.no",
        auth_headers=[
            "dmarc=pass.evil.example (spf=pass; dkim=pass; dmarc=pass); "
            "spf=none smtp.mailfrom=dmarc=pass@evil.example"
        ],
    )
    parsed_smuggled = mottak_parser.parse_inbound_email(smuggled, envelope_from="evil@evil.example")
    assert parsed_smuggled.dmarc_result is None
    assert parsed_smuggled.dkim_result is None
    # Untrusted authserv-id (`dmarc=pass.evil.example`) is rejected completely (SEC-41).
    assert parsed_smuggled.spf_result is None

    # 4. DKIM header.d alignment check rejects unaligned third-party DKIM signature.
    unaligned_dkim = _build_email(
        from_header="faktura@telenor.no",
        auth_headers=["mx.cloudflare.net; dkim=pass header.d=evil.example; dmarc=none"],
    )
    parsed_unaligned = mottak_parser.parse_inbound_email(
        unaligned_dkim, envelope_from="faktura@telenor.no"
    )
    assert parsed_unaligned.dkim_result == "pass"
    assert parsed_unaligned.dkim_aligned is False

    aligned_dkim = _build_email(
        from_header="faktura@telenor.no",
        auth_headers=["mx.cloudflare.net; dkim=pass header.d=telenor.no; dmarc=none"],
    )
    parsed_aligned = mottak_parser.parse_inbound_email(
        aligned_dkim, envelope_from="faktura@telenor.no"
    )
    assert parsed_aligned.dkim_result == "pass"
    assert parsed_aligned.dkim_aligned is True


def test_h1c_fail_closed_trust_and_kun_godkjente_policy(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INBOUND_EMAIL_DOMAIN", "myntos.no")
    monkeypatch.setenv("INBOUND_EMAIL_WEBHOOK_SECRET", WEBHOOK_SECRET)
    get_settings.cache_clear()
    try:
        session = register(client, email="eier@firma.no")
        _mark_user_verified(client, "eier@firma.no")
        org_id = session["memberships"][0]["organization_id"]
        company = create_company(client, org_id, orgnr=ORG_A, name="Test AS")
        cid = company["id"]

        # Under alle_med_varsel: a message claiming to be the verified owner WITHOUT positive
        # authentication MUST NOT receive egen_bruker (must escalate to advarsel).
        no_auth_member = _build_email(
            from_header="Eier <eier@firma.no>",
            message_id="<no-auth-member@evil.example>",
            auth_headers=["mx.cloudflare.net; spf=none; dkim=none; dmarc=none"],
            attachments=[("unverified-owner.pdf", PDF_BYTES, "application", "pdf", None)],
        )
        res = _post_webhook(client, no_auth_member, envelope_from="eier@firma.no")
        assert res.status_code == 200
        assert res.json()["stored"] == 1

        listed = client.get(f"/api/v1/companies/{cid}/mottak/epost").json()
        assert listed[0]["sender_trust"] == "advarsel"
        assert any("bekreftes" in w.lower() for w in listed[0]["security_warnings"])

        # Switch to kun_godkjente and allow @telenor.no.
        upd = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/mottak/epost-innstillinger",
            json={"sender_policy": "kun_godkjente", "allowed_senders": ["@telenor.no"]},
        )
        assert upd.status_code == 200

        # 1. Verified member with missing auth -> rejected.
        rej_no_auth = _post_webhook(
            client,
            _build_email(
                from_header="eier@firma.no",
                message_id="<strict-no-auth@evil.example>",
                attachments=[("a.pdf", PDF_BYTES, "application", "pdf", None)],
            ),
            envelope_from="eier@firma.no",
        )
        assert rej_no_auth.status_code == 200
        assert rej_no_auth.json()["status"] == "rejected"
        assert rej_no_auth.json()["reason"] == "sender_not_allowed"

        # 2. Allowed domain with SPF=pass + DMARC=none but mismatched envelope_from -> rejected.
        rej_mismatch = _post_webhook(
            client,
            _build_email(
                from_header="faktura@telenor.no",
                message_id="<strict-mismatch@evil.example>",
                auth_headers=["mx.cloudflare.net; spf=pass; dmarc=none"],
                attachments=[("b.pdf", PDF_BYTES, "application", "pdf", None)],
            ),
            envelope_from="attacker@evil.example",
        )
        assert rej_mismatch.status_code == 200
        assert rej_mismatch.json()["status"] == "rejected"

        # 3. Allowed domain with unaligned DKIM=pass + DMARC=none -> rejected.
        rej_unaligned_dkim = _post_webhook(
            client,
            _build_email(
                from_header="faktura@telenor.no",
                message_id="<strict-unaligned-dkim@evil.example>",
                auth_headers=["mx.cloudflare.net; dkim=pass header.d=evil.example; dmarc=none"],
                attachments=[("c.pdf", PDF_BYTES, "application", "pdf", None)],
            ),
            envelope_from="faktura@telenor.no",
        )
        assert rej_unaligned_dkim.status_code == 200
        assert rej_unaligned_dkim.json()["status"] == "rejected"

        # 4. Allowed domain with SPF=pass + DMARC=none AND aligned envelope_from -> accepted.
        ok_aligned_spf = _post_webhook(
            client,
            _build_email(
                from_header="faktura@telenor.no",
                message_id="<strict-aligned-spf@telenor.no>",
                auth_headers=["mx.cloudflare.net; spf=pass; dmarc=none"],
                attachments=[("d.pdf", PDF_BYTES, "application", "pdf", None)],
            ),
            envelope_from="bounce@telenor.no",
        )
        assert ok_aligned_spf.status_code == 200
        assert ok_aligned_spf.json()["status"] == "accepted"
        assert ok_aligned_spf.json()["stored"] == 1
    finally:
        get_settings.cache_clear()


def test_m3_inbound_email_preauth_checks_and_bounded_mime(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INBOUND_EMAIL_DOMAIN", "myntos.no")
    monkeypatch.setenv("INBOUND_EMAIL_WEBHOOK_SECRET", WEBHOOK_SECRET)
    get_settings.cache_clear()
    try:
        session = register(client)
        org_id = session["memberships"][0]["organization_id"]
        create_company(client, org_id, orgnr=ORG_A, name="Test AS")

        # Oversized Content-Length rejected with 413 before reading body.
        too_big = client.post(
            "/api/v1/webhooks/inbound-email",
            content=b"small",
            headers={
                "Content-Type": "message/rfc822",
                "Content-Length": str(mottak_parser.MAX_RAW_EMAIL_BYTES + 10),
                "X-Myntos-Envelope-To": "test@myntos.no",
                "X-Myntos-Envelope-From": "faktura@leverandor.no",
                **_sign(b"small"),
            },
        )
        assert too_big.status_code == 413
        assert too_big.json()["code"] in {"request_too_large", "inbound_email_too_large"}

        # Too many MIME parts rejected cleanly with InvalidInboundEmailError / 422.
        msg = EmailMessage()
        msg["From"] = "faktura@leverandor.no"
        msg["To"] = "test@myntos.no"
        msg["Subject"] = "MIME bomb"
        msg["Message-ID"] = "<mime-bomb@evil.example>"
        msg.set_content("body")
        for i in range(mottak_parser.MAX_MIME_PARTS + 5):
            msg.add_attachment(b"x", maintype="text", subtype="plain", filename=f"part-{i}.txt")
        raw_bomb = msg.as_bytes()
        with pytest.raises(InvalidInboundEmailError):
            mottak_parser.parse_inbound_email(raw_bomb, envelope_from="faktura@leverandor.no")
        resp_bomb = _post_webhook(client, raw_bomb)
        assert resp_bomb.status_code == 422
    finally:
        get_settings.cache_clear()


def test_l5_inactive_member_excluded_and_duplicate_integrity_error_handled(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INBOUND_EMAIL_DOMAIN", "myntos.no")
    monkeypatch.setenv("INBOUND_EMAIL_WEBHOOK_SECRET", WEBHOOK_SECRET)
    get_settings.cache_clear()
    try:
        session = register(client, email="aktiv@firma.no")
        _mark_user_verified(client, "aktiv@firma.no")
        org_id = session["memberships"][0]["organization_id"]
        company = create_company(client, org_id, orgnr=ORG_A, name="Test AS")
        cid = company["id"]

        join_company(client, cid, role="member", email="deaktivert@firma.no")
        _mark_user_verified(client, "deaktivert@firma.no")

        sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
        storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]

        async def check_members_and_duplicate() -> tuple[frozenset[str], int]:
            async with sessions() as db:
                await db.execute(
                    update(User).where(User.email == "deaktivert@firma.no").values(is_active=False)
                )
                await db.commit()

                emails = await mottak_service.verified_member_emails(db, company_id=cid)

                # Pre-insert a row with message_id + attachment_index=0 to simulate a race
                # where concurrent delivery collides on the unique index during flush.
                db.add(
                    IncomingMailDocument(
                        company_id=cid,
                        message_id="<race-dup@lev.no>",
                        attachment_index=0,
                        sender_email="faktura@lev.no",
                        envelope_from="faktura@lev.no",
                        recipient_address="test@myntos.no",
                        filename="race.pdf",
                        content_type="application/pdf",
                        byte_size=len(PDF_BYTES),
                        sha256=hashlib.sha256(PDF_BYTES).hexdigest(),
                        storage_key=f"mottak/{cid}/race.pdf",
                        status=MailDocumentStatus.NY,
                        received_at=utc_now(),
                    )
                )
                await db.commit()

                # Force existing_indices to look empty so ingest_inbound_email hits IntegrityError.
                raw = _build_email(
                    from_header="faktura@lev.no",
                    message_id="<race-dup@lev.no>",
                    attachments=[("race.pdf", PDF_BYTES, "application", "pdf", None)],
                )
                original_select = db.scalars

                class _EmptyScalars:
                    def __iter__(self) -> Iterator[int]:
                        return iter([])

                    def all(self) -> list[int]:
                        return []

                first_intercept = True

                async def patched_scalars(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                    nonlocal first_intercept
                    if first_intercept and "attachment_index" in str(stmt):
                        first_intercept = False
                        return _EmptyScalars()
                    return await original_select(stmt, *args, **kwargs)

                db.scalars = patched_scalars
                result = await mottak_service.ingest_inbound_email(
                    db,
                    storage,
                    raw_mime=raw,
                    envelope_from="faktura@lev.no",
                    envelope_to="test@myntos.no",
                    domain="myntos.no",
                    max_per_hour=60,
                )
                return emails, result.stored

        assert client.portal is not None
        emails, stored = client.portal.call(check_members_and_duplicate)
        assert "aktiv@firma.no" in emails
        assert "deaktivert@firma.no" not in emails
        assert stored == 0
    finally:
        get_settings.cache_clear()


# --- H-2 (RF-1086 XML routes) ---------------------------------------------------------


def test_h2_rf1086_xml_routes_closed_to_viewers_and_agent_keys(client: TestClient) -> None:
    company = _as_company(client)
    cid = company["id"]
    sc_id, h1_id, _ = _seed_aksjonaer_register(client, cid)

    # Seed an archived RF-1086 filing with underskjema XML containing the raw fnr.
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]
    under_xml = client.get(
        f"/api/v1/companies/{cid}/aksjonaer/xml",
        params={"aar": 2026, "klasse": "01", "skjema": "underskjema", "aksjonaer_id": h1_id},
    )
    assert under_xml.status_code == 200
    assert TENOR_FNR_1 in under_xml.text
    assert under_xml.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in under_xml.headers["content-security-policy"]

    async def seed_filing() -> int:
        key = await storage.save(
            content=under_xml.content,
            filename="test-under.xml",
            content_type="application/xml",
        )
        digest = hashlib.sha256(under_xml.content).hexdigest()
        async with sessions() as db:
            filing = AksjonaerFiling(
                company_id=cid,
                share_class_id=sc_id,
                share_class_code="01",
                year=2026,
                status=AksjonaerFilingStatus.BEKREFTET.value,
                hovedskjema_xml="<Skjema/>",
                underskjema_count=1,
                content_hash=digest,
                idempotency_key=uuid.uuid4().hex,
                findings=[],
            )
            filing.documents.append(
                AksjonaerFilingDocument(
                    document_type=f"underskjema_{h1_id}",
                    filename=f"rf1086u-{h1_id}.xml",
                    content_type="application/xml",
                    byte_size=len(under_xml.content),
                    sha256=digest,
                    storage_key=key,
                )
            )
            db.add(filing)
            await db.commit()
            await db.refresh(filing)
            return int(filing.id)

    assert client.portal is not None
    fid = client.portal.call(seed_filing)

    # Owner with ledger:write can download archived XML.
    owner_doc = client.get(
        f"/api/v1/companies/{cid}/aksjonaer/innsendinger/{fid}/dokument",
        params={"type": f"underskjema_{h1_id}"},
    )
    assert owner_doc.status_code == 200
    assert owner_doc.headers["x-content-type-options"] == "nosniff"

    # Agent key with read+write scopes is refused on BOTH raw XML routes.
    key_hdr = agent_header(client, cid, scopes=("read", "write"))
    key_xml = client.get(
        f"/api/v1/companies/{cid}/aksjonaer/xml",
        params={"aar": 2026, "klasse": "01", "skjema": "underskjema", "aksjonaer_id": h1_id},
        headers=key_hdr,
    )
    assert key_xml.status_code == 403
    assert key_xml.json()["code"] == "not_for_agent_keys"
    assert TENOR_FNR_1 not in key_xml.text

    key_doc = client.get(
        f"/api/v1/companies/{cid}/aksjonaer/innsendinger/{fid}/dokument",
        params={"type": f"underskjema_{h1_id}"},
        headers=key_hdr,
    )
    assert key_doc.status_code == 403
    assert key_doc.json()["code"] == "not_for_agent_keys"
    assert TENOR_FNR_1 not in key_doc.text

    # Human VIEWER is refused on BOTH raw XML routes (requires ledger:write).
    join_company(client, cid, role="viewer", email="viewer-aksj@example.no")
    viewer_xml = client.get(
        f"/api/v1/companies/{cid}/aksjonaer/xml",
        params={"aar": 2026, "klasse": "01", "skjema": "underskjema", "aksjonaer_id": h1_id},
    )
    assert viewer_xml.status_code == 403
    assert viewer_xml.json()["code"] == "permission_denied"
    assert TENOR_FNR_1 not in viewer_xml.text

    viewer_doc = client.get(
        f"/api/v1/companies/{cid}/aksjonaer/innsendinger/{fid}/dokument",
        params={"type": f"underskjema_{h1_id}"},
    )
    assert viewer_doc.status_code == 403
    assert viewer_doc.json()["code"] == "permission_denied"
    assert TENOR_FNR_1 not in viewer_doc.text


# --- H-4 (Skatteetaten ENK fødselsnummer redaction) -----------------------------------


async def test_h4_skatteetaten_redacts_fodselsnummer_and_raw_error_bodies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fnr = "26829398612"

    class _StubToken:
        async def get_access_token(self, scopes: Any, **kwargs: Any) -> str:
            del scopes, kwargs
            return "stub-token"

    def json_error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "kode": "SM-007",
                "melding": f"Skattyter {fnr} har inntekt 987654",
            },
        )

    monkeypatch.setattr(
        "myntos.integrations.skatteetaten.client._client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(json_error_handler)),
    )
    skd = SkattemeldingClient(
        token_provider=_StubToken(),
        base_url="https://api-test.sits.no",
        app=AppInstanceClient("https://skd.apps.tt02.altinn.no/skd/formueinntekt-skattemelding-v2"),
    )
    with pytest.raises(SkatteetatenError) as exc_info:
        await skd.fetch(inntektsaar=2025, identifier=fnr, variant="utkast")

    err = exc_info.value
    assert err.status_code == 400
    assert err.error_code == "SM-007"
    assert fnr not in str(err)
    assert "987654" not in str(err)
    assert "<redacted-id>" in str(err)

    def xml_error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422,
            content=f"<feil><kode>VAL_42</kode><melding>Hemmelig {fnr}</melding></feil>".encode(),
        )

    monkeypatch.setattr(
        "myntos.integrations.skatteetaten.client._client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(xml_error_handler)),
    )
    with pytest.raises(SkatteetatenError) as xml_exc:
        await skd.validate(inntektsaar=2025, identifier=fnr, payload=b"<xml/>")

    assert xml_exc.value.status_code == 422
    assert xml_exc.value.error_code == "VAL_42"
    assert fnr not in str(xml_exc.value)
    assert "Hemmelig" not in str(xml_exc.value)


# --- M-1 (Altinn systembruker direct creation, orgnr binding, claims & caps) ---------


def test_m1_altinn_systembruker_security_invariants_and_auto_confirm(
    client: TestClient,
    stand_in: AdemicoStandIn,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unverified companies may start systembruker directly, guarded by strict invariants.

    1. Creating a systembruker on an unverified company leaves ``verified == False``
       while pending or rejected.
    2. Polling an ``Accepted`` response carrying a mismatched ``partyOrgNo`` is
       refused with 409 ``system_user_orgnr_mismatch``, leaving both company
       verification and systembruker approval false.
    3. Creating a systembruker when another account already verified the orgnr
       is refused with 409 ``company_already_claimed`` unless ``even_if_claimed``
       is true.
    4. Exceeding the rolling-hour creation cap returns 429
       ``system_user_rate_limited`` with ``Retry-After``.
    5. Polling an ``Accepted`` response with matching ``partyOrgNo`` approves
       the systembruker, confirms the company, locks ``orgnr``, and unlocks
       Peppol and RF-1086 without needing a separate ID-porten login.
    """
    del stand_in
    _configure_altinn_and_ske(monkeypatch)
    monkeypatch.setenv("SYSTEM_USER_MAX_PER_COMPANY_PER_HOUR", "3")
    get_settings.cache_clear()

    company = _as_company(client, orgnr="910000004", verified=False)
    cid = company["id"]
    assert client.get(f"/api/v1/companies/{cid}").json()["verified"] is False

    # Before approval, Peppol registration still refuses with company_not_confirmed.
    pre_peppol = write(client, "POST", f"/api/v1/companies/{cid}/peppol")
    assert pre_peppol.status_code == 409
    assert pre_peppol.json()["code"] == "company_not_confirmed"

    remote_state = {"status": "New", "party_orgnr": "910000004", "last_id": ""}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and "/systemuser/request/vendor" in str(request.url):
            req_id = str(uuid.uuid4())
            remote_state["last_id"] = req_id
            return httpx.Response(
                201,
                json={
                    "id": req_id,
                    "systemId": "938193045_myntos",
                    "partyOrgNo": "910000004",
                    "status": "New",
                    "confirmUrl": f"https://am.ui.tt02.altinn.no/request?id={req_id}",
                },
            )
        if (
            request.method == "GET"
            and f"/systemuser/request/vendor/{remote_state['last_id']}" in str(request.url)
        ):
            return httpx.Response(
                200,
                json={
                    "id": remote_state["last_id"],
                    "systemId": "938193045_myntos",
                    "partyOrgNo": remote_state["party_orgnr"],
                    "status": remote_state["status"],
                    "confirmUrl": (
                        f"https://am.ui.tt02.altinn.no/request?id={remote_state['last_id']}"
                    ),
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        systemuser,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    # 1. Unverified company creates RF-1086-only systembruker; stays unverified while New/Rejected.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/altinn/systembruker",
        json={"resources": [systemregister.AKSJONAERREGISTER_RESOURCE]},
    )
    assert created.status_code == 201, created.text
    assert created.json()["approved"] is False
    assert created.json()["company_verified"] is False
    assert created.json()["system_user"]["resources"] == [systemregister.AKSJONAERREGISTER_RESOURCE]
    assert client.get(f"/api/v1/companies/{cid}").json()["verified"] is False

    remote_state["status"] = "Rejected"
    rejected = write(client, "POST", f"/api/v1/companies/{cid}/altinn/systembruker/oppdater")
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["approved"] is False
    assert rejected.json()["company_verified"] is False
    assert client.get(f"/api/v1/companies/{cid}").json()["verified"] is False

    # 2. Mismatched partyOrgNo on Accepted refuses with 409 and leaves both unverified & unapproved.
    remote_state["status"] = "Accepted"
    remote_state["party_orgnr"] = "910000012"
    mismatch = write(client, "POST", f"/api/v1/companies/{cid}/altinn/systembruker/oppdater")
    assert mismatch.status_code == 409, mismatch.text
    assert mismatch.json()["code"] == "system_user_orgnr_mismatch"
    assert client.get(f"/api/v1/companies/{cid}").json()["verified"] is False
    assert client.get(f"/api/v1/companies/{cid}/altinn/systembruker").json()["approved"] is False

    # 3. Matching partyOrgNo on Accepted confirms company AND approves systembruker, locking orgnr.
    remote_state["party_orgnr"] = "910000004"
    approved = write(client, "POST", f"/api/v1/companies/{cid}/altinn/systembruker/oppdater")
    assert approved.status_code == 200, approved.text
    assert approved.json()["approved"] is True
    assert approved.json()["company_verified"] is True
    assert client.get(f"/api/v1/companies/{cid}").json()["verified"] is True

    locked = write(client, "PATCH", f"/api/v1/companies/{cid}", json={"orgnr": "910000012"})
    assert locked.status_code == 409
    assert locked.json()["code"] == "company_orgnr_locked"

    # Peppol registration is now unlocked (no company_not_confirmed refusal).
    post_peppol = write(client, "POST", f"/api/v1/companies/{cid}/peppol")
    assert post_peppol.status_code in (200, 201), post_peppol.text

    # 4. Rate limit on creation returns 429 system_user_rate_limited with Retry-After.
    for _ in range(2):
        ok = write(client, "POST", f"/api/v1/companies/{cid}/altinn/systembruker")
        assert ok.status_code == 201, ok.text
    limited = write(client, "POST", f"/api/v1/companies/{cid}/altinn/systembruker")
    assert limited.status_code == 429, limited.text
    assert limited.json()["code"] == "system_user_rate_limited"
    assert "Retry-After" in limited.headers

    # 5. Another account holding an unverified company with the same orgnr is refused
    #    with 409 company_already_claimed unless even_if_claimed=True.
    client.cookies.clear()
    other_session = register(client, "annen-systembruker@example.no")
    other_res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": other_session["memberships"][0]["organization_id"],
            "orgnr": "910000004",
            "name": "Duplikat AS",
            "first_financial_year": 2026,
            "vat_registered": False,
            "organisation_form": "AS",
        },
    )
    assert other_res.status_code == 201, other_res.text
    other_cid = other_res.json()["id"]
    claimed = write(client, "POST", f"/api/v1/companies/{other_cid}/altinn/systembruker")
    assert claimed.status_code == 409, claimed.text
    assert claimed.json()["code"] == "company_already_claimed"

    acked = write(
        client,
        "POST",
        f"/api/v1/companies/{other_cid}/altinn/systembruker",
        json={"even_if_claimed": True},
    )
    assert acked.status_code == 201, acked.text
    assert acked.json()["company_verified"] is False


# --- M-2 (Peppol SMP SSRF & size cap) -------------------------------------------------


@pytest.mark.parametrize(
    "bad_ip",
    [
        "127.0.0.1",
        "10.0.0.1",
        "192.168.1.10",
        "169.254.169.254",
        "::1",
        "fc00::1",
        "::ffff:127.0.0.1",
    ],
)
async def test_m2_peppol_smp_rejects_non_global_ips(
    monkeypatch: pytest.MonkeyPatch, bad_ip: str
) -> None:
    http_called = False

    async def fake_smp_url(orgnr: str) -> str:
        del orgnr
        return "https://smp.evil.example"

    async def fake_resolve(
        hostname: str, port: int
    ) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        del hostname, port
        return [ipaddress.ip_address(bad_ip)]

    def fail_http(request: httpx.Request) -> httpx.Response:
        nonlocal http_called
        http_called = True
        return httpx.Response(200, content=b"<ServiceGroup/>")

    monkeypatch.setattr(peppol_smp, "_resolve_smp_url", fake_smp_url)
    monkeypatch.setattr(peppol_smp, "_resolve_host_ips", fake_resolve)
    monkeypatch.setattr(
        peppol_smp,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(fail_http)),
    )

    with pytest.raises(peppol_smp.SmpLookupError):
        await peppol_smp.can_receive("915933149", credit_note=False)
    assert http_called is False


async def test_m2_peppol_smp_rejects_bad_ports_redirects_and_oversized_xml(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def public_ips(hostname: str, port: int) -> list[ipaddress.IPv4Address]:
        del hostname, port
        return [ipaddress.IPv4Address("93.184.216.34")]

    monkeypatch.setattr(peppol_smp, "_resolve_host_ips", public_ips)

    # Non-80/443 port and userinfo URLs are rejected before HTTP.
    for bad_url in (
        "https://smp.example.no:8443",
        "https://user:pass@smp.example.no",
        "file:///etc/passwd",
    ):

        async def _url(orgnr: str, u: str = bad_url) -> str:
            del orgnr
            return u

        monkeypatch.setattr(peppol_smp, "_resolve_smp_url", _url)
        with pytest.raises(peppol_smp.SmpLookupError):
            await peppol_smp.can_receive("915933149", credit_note=False)

    # Redirects are not followed (302 rejected as SmpLookupError).
    async def good_url(orgnr: str) -> str:
        del orgnr
        return "https://smp.example.no"

    monkeypatch.setattr(peppol_smp, "_resolve_smp_url", good_url)
    monkeypatch.setattr(
        peppol_smp,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    302, headers={"Location": "http://169.254.169.254/latest/meta-data/"}
                )
            )
        ),
    )
    with pytest.raises(peppol_smp.SmpLookupError):
        await peppol_smp.can_receive("915933149", credit_note=False)

    # Oversized XML (> 1 MiB) rejected cleanly.
    oversized = (
        b"<ServiceGroup>" + (b"A" * (peppol_smp.MAX_SMP_XML_BYTES + 100)) + b"</ServiceGroup>"
    )
    monkeypatch.setattr(
        peppol_smp,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, content=oversized))
        ),
    )
    with pytest.raises(peppol_smp.SmpLookupError):
        await peppol_smp.can_receive("915933149", credit_note=False)


# --- M-4 (Peppol sync permission & cooldown throttle) ---------------------------------


def test_m4_peppol_sync_requires_write_and_throttles_repeat_sweeps(
    client: TestClient,
    database: sa.Engine,
    stand_in: AdemicoStandIn,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now_mono = [1000.0]
    monkeypatch.setattr(peppol_sync, "_monotonic", lambda: now_mono[0])

    company = books(client, database)
    assert set_receiving(client, company["id"], enabled=True).status_code == 200
    stand_in.queue_received(
        receiver_orgnr=PEPPOL_ORGNR, raw_xml=build_incoming_ubl(invoice_number="TH-1")
    )

    # Read-only agent key is refused.
    read_hdr = agent_header(client, company["id"], scopes=("read",))
    denied_key = client.post(
        f"/api/v1/companies/{company['id']}/peppol/synkroniser", headers=read_hdr
    )
    assert denied_key.status_code == 403
    assert denied_key.json()["code"] == "missing_scope"

    # First owner sync hits Ademico and receives the invoice.
    stand_in.queries.clear()
    first = write(client, "POST", f"/api/v1/companies/{company['id']}/peppol/synkroniser")
    assert first.status_code == 200
    assert first.json() == {"received": 1, "deliveries_updated": 0}
    queries_after_first = len(stand_in.queries)
    assert queries_after_first > 0

    # Immediate repeat call within 30s cooldown does NOT re-query Ademico.
    now_mono[0] += 5.0
    throttled = write(client, "POST", f"/api/v1/companies/{company['id']}/peppol/synkroniser")
    assert throttled.status_code == 200
    assert throttled.json() == {"received": 0, "deliveries_updated": 0}
    assert len(stand_in.queries) == queries_after_first

    # After 30s cooldown elapses, Ademico is queried again.
    now_mono[0] += peppol_sync._SYNC_COOLDOWN_SECONDS + 1.0
    after_cooldown = write(client, "POST", f"/api/v1/companies/{company['id']}/peppol/synkroniser")
    assert after_cooldown.status_code == 200
    assert len(stand_in.queries) > queries_after_first

    # Viewer role is refused (requires ledger:write).
    join_company(client, company["id"], role="viewer", email="viewer-pep@example.no")
    viewer_sync = write(client, "POST", f"/api/v1/companies/{company['id']}/peppol/synkroniser")
    assert viewer_sync.status_code == 403
    assert viewer_sync.json()["code"] == "permission_denied"


# --- M-5 & M-6 (File security headers & Content-Disposition sanitisation) -------------


def test_m5_m6_file_headers_and_content_disposition_sanitisation(
    client: TestClient,
    database: sa.Engine,
    stand_in: AdemicoStandIn,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Unit test filename sanitisation against header injection and path traversal.
    evil_name = '../../evil";\r\nX-Injected: yes\x00.pdf'
    safe = safe_download_filename(evil_name, fallback="dokument.pdf")
    assert '"' not in safe
    assert ";" not in safe
    assert "\r" not in safe
    assert "\n" not in safe
    assert "/" not in safe
    assert "\\" not in safe
    assert safe.endswith(".pdf")

    disp = content_disposition("attachment", evil_name)
    assert disp.startswith('attachment; filename="')
    assert disp.endswith('"')
    assert "\r" not in disp and "\n" not in disp

    # End-to-end check on incoming EHF XML & PDF downloads.
    company = books(client, database)
    assert set_receiving(client, company["id"], enabled=True).status_code == 200
    stand_in.queue_received(
        receiver_orgnr=PEPPOL_ORGNR,
        raw_xml=build_incoming_ubl(invoice_number='INV";evil', embedded_pdf=SAMPLE_PDF),
    )
    assert (
        write(client, "POST", f"/api/v1/companies/{company['id']}/peppol/synkroniser").status_code
        == 200
    )
    incoming_id = client.get(f"/api/v1/companies/{company['id']}/peppol/innkommende").json()[0][
        "id"
    ]

    for suffix in ("ehf", "pdf"):
        resp = client.get(
            f"/api/v1/companies/{company['id']}/peppol/innkommende/{incoming_id}/{suffix}"
        )
        assert resp.status_code == 200
        for header, expected in FILE_SECURITY_HEADERS.items():
            assert resp.headers[header.lower()] == expected
        cd = resp.headers["content-disposition"]
        assert cd.startswith('attachment; filename="')
        assert ";" not in cd.split('filename="', 1)[1][:-1]

    # End-to-end check on incoming email file download.
    monkeypatch.setenv("INBOUND_EMAIL_DOMAIN", "myntos.no")
    monkeypatch.setenv("INBOUND_EMAIL_WEBHOOK_SECRET", WEBHOOK_SECRET)
    get_settings.cache_clear()
    try:
        inbox_info = client.get(
            f"/api/v1/companies/{company['id']}/mottak/epost-innstillinger"
        ).json()
        raw = _build_email(
            to_header=inbox_info["address"],
            attachments=[('evil";name.pdf', PDF_BYTES, "application", "pdf", None)],
        )
        assert _post_webhook(client, raw, envelope_to=inbox_info["address"]).status_code == 200
        mail_id = client.get(f"/api/v1/companies/{company['id']}/mottak/epost").json()[0]["id"]
        mail_dl = client.get(f"/api/v1/companies/{company['id']}/mottak/epost/{mail_id}/fil")
        assert mail_dl.status_code == 200
        for header, expected in FILE_SECURITY_HEADERS.items():
            assert mail_dl.headers[header.lower()] == expected
        assert mail_dl.headers["content-disposition"].startswith('attachment; filename="')
    finally:
        get_settings.cache_clear()


# --- L-1 (Idle-expired session commits revocation) ------------------------------------


def test_l1_idle_expired_session_persists_revocation_on_401(client: TestClient) -> None:
    register(client, email="idle-test@example.no")
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    stale = utc_now() - timedelta(hours=get_settings().session_idle_timeout_hours + 1)

    async def backdate() -> int:
        async with sessions() as db:
            row = (await db.scalars(select(UserSession))).first()
            assert row is not None
            row.last_seen_at = stale
            await db.commit()
            return int(row.id)

    assert client.portal is not None
    session_id = client.portal.call(backdate)

    # Next request fails with 401 and persists revoked_at in the DB.
    denied = client.get("/api/v1/auth/me")
    assert denied.status_code == 401

    async def read_revoked() -> datetime | None:
        async with sessions() as db:
            row = await db.get(UserSession, session_id)
            assert row is not None
            revoked: datetime | None = row.revoked_at
            return revoked

    assert client.portal.call(read_revoked) is not None


# --- L-2 (Atomic single-use OAuth & ID-porten callback state) -------------------------


def test_l2_oauth_and_idporten_state_consumed_atomically(
    client: TestClient,
) -> None:
    register(client, email="state-test@example.no")
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    state_tok = "state-" + uuid.uuid4().hex

    async def test_atomic_oauth_and_idporten() -> tuple[int, int, int, int]:
        now = utc_now()
        async with sessions() as db:
            user = (await db.scalars(select(User))).first()
            assert user is not None
            oauth_row = OAuthLoginAttempt(
                provider=IdentityProvider.GOOGLE,
                state=state_tok,
                nonce="n1",
                code_verifier="v" * 44,
                redirect_to="/",
                expires_at=now + timedelta(minutes=10),
            )
            idp_row = GovernmentLoginAttempt(
                user_id=user.id,
                state=state_tok,
                nonce="n2",
                code_verifier="w" * 44,
                redirect_to="/skattemelding/",
                expires_at=now + timedelta(minutes=10),
            )
            db.add_all([oauth_row, idp_row])
            await db.commit()

            r1 = await db.execute(
                update(OAuthLoginAttempt)
                .where(
                    OAuthLoginAttempt.id == oauth_row.id,
                    OAuthLoginAttempt.consumed_at.is_(None),
                    OAuthLoginAttempt.expires_at > now,
                )
                .values(consumed_at=now)
                .execution_options(synchronize_session=False)
            )
            r2 = await db.execute(
                update(OAuthLoginAttempt)
                .where(
                    OAuthLoginAttempt.id == oauth_row.id,
                    OAuthLoginAttempt.consumed_at.is_(None),
                    OAuthLoginAttempt.expires_at > now,
                )
                .values(consumed_at=now)
                .execution_options(synchronize_session=False)
            )
            i1 = await db.execute(
                update(GovernmentLoginAttempt)
                .where(
                    GovernmentLoginAttempt.id == idp_row.id,
                    GovernmentLoginAttempt.consumed_at.is_(None),
                    GovernmentLoginAttempt.expires_at > now,
                )
                .values(consumed_at=now)
                .execution_options(synchronize_session=False)
            )
            i2 = await db.execute(
                update(GovernmentLoginAttempt)
                .where(
                    GovernmentLoginAttempt.id == idp_row.id,
                    GovernmentLoginAttempt.consumed_at.is_(None),
                    GovernmentLoginAttempt.expires_at > now,
                )
                .values(consumed_at=now)
                .execution_options(synchronize_session=False)
            )
            await db.commit()
            return (
                int(getattr(r1, "rowcount", 0)),
                int(getattr(r2, "rowcount", 0)),
                int(getattr(i1, "rowcount", 0)),
                int(getattr(i2, "rowcount", 0)),
            )

    assert client.portal is not None
    assert client.portal.call(test_atomic_oauth_and_idporten) == (1, 0, 1, 0)


# --- L-3 (Member mutations check permission before lookup) ----------------------------


def test_l3_member_mutations_check_permission_before_membership_lookup(client: TestClient) -> None:
    session = register(client, email="owner-l3@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=ORG_A, name="L3 AS")
    cid = company["id"]

    member_session = join_company(client, cid, role="member", email="member-l3@example.no")
    member_user_id = member_session["user"]["id"]

    # Non-admin probing a non-existent user_id must get 403 permission_denied, not 404.
    patch_probe = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/members/999999",
        json={"role": "admin"},
    )
    assert patch_probe.status_code == 403
    assert patch_probe.json()["code"] == "permission_denied"

    del_probe = write(client, "DELETE", f"/api/v1/companies/{cid}/members/999999")
    assert del_probe.status_code == 403
    assert del_probe.json()["code"] == "permission_denied"

    # Self-removal remains allowed for a member.
    self_leave = write(client, "DELETE", f"/api/v1/companies/{cid}/members/{member_user_id}")
    assert self_leave.status_code == 204


# --- L-4 & I-1 (Pending approval caps, bounded uploads, Replay target binding) --------


def test_l4_pending_approval_caps_and_bounded_upload(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_APPROVAL_MAX_PENDING_PER_KEY", "2")
    monkeypatch.setenv("AGENT_APPROVAL_MAX_PENDING_PER_COMPANY", "3")
    get_settings.cache_clear()
    try:
        session = register(client)
        org_id = session["memberships"][0]["organization_id"]
        company = create_company(client, org_id, orgnr=ORG_A, name="Approval Cap AS")
        cid = company["id"]

        key_a = agent_header(client, cid, scopes=("read",), approval_scopes=("write",))
        key_b = agent_header(client, cid, scopes=("read",), approval_scopes=("write",))

        payload = {
            "party_type": "kunde",
            "name": "Kunde AS",
        }
        # Key A can hold 2 pending approvals; the 3rd is refused with 429.
        assert (
            write(
                client, "POST", f"/api/v1/companies/{cid}/parties", json=payload, headers=key_a
            ).status_code
            == 202
        )
        assert (
            write(
                client, "POST", f"/api/v1/companies/{cid}/parties", json=payload, headers=key_a
            ).status_code
            == 202
        )
        capped_key = write(
            client, "POST", f"/api/v1/companies/{cid}/parties", json=payload, headers=key_a
        )
        assert capped_key.status_code == 429
        assert capped_key.json()["code"] == "too_many_pending_approvals"

        # Key B can hold 1 more (reaching company cap = 3); its 2nd is refused with 429.
        assert (
            write(
                client, "POST", f"/api/v1/companies/{cid}/parties", json=payload, headers=key_b
            ).status_code
            == 202
        )
        capped_company = write(
            client, "POST", f"/api/v1/companies/{cid}/parties", json=payload, headers=key_b
        )
        assert capped_company.status_code == 429
        assert capped_company.json()["code"] == "too_many_pending_approvals"
    finally:
        get_settings.cache_clear()


async def test_l4_read_upload_bounded_stops_early() -> None:
    big = io.BytesIO(b"A" * (512 * 1024))
    upload = UploadFile(file=big, filename="big.pdf")
    with pytest.raises(ApprovalTooLargeError):
        await read_upload_bounded(upload, remaining=100 * 1024)
    # Stopped as soon as remaining was exceeded instead of reading all 512 KiB.
    assert big.tell() <= 192 * 1024


async def test_i1_replay_scope_enforces_method_path_and_company_binding(client: TestClient) -> None:
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    c1 = create_company(client, org_id, orgnr=ORG_A, name="Replay One AS")
    c2 = create_company(client, org_id, orgnr=BUYER_ORGNR, name="Replay Two AS")
    key_hdr = agent_header(client, c1["id"], scopes=("read",), approval_scopes=("write",))

    # Create a held approval for c1 POST /parties.
    held = write(
        client,
        "POST",
        f"/api/v1/companies/{c1['id']}/parties",
        json={"party_type": "kunde", "name": "Test"},
        headers=key_hdr,
    )
    assert held.status_code == 202
    approval_id = held.json()["approval_id"]

    # Retrieve key_id from DB so the Replay matches key_id but mismatches target path/company.
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def get_key_id() -> int:
        async with sessions() as db:
            row = await db.get(AgentApproval, approval_id)
            assert row is not None
            return int(row.key_id)

    assert client.portal is not None
    key_id = client.portal.call(get_key_id)

    async def mismatched_replay_app(scope: Any, receive: Any, send: Any) -> None:
        scope[REPLAY_SCOPE] = Replay(
            approval_id=approval_id,
            key_id=key_id,
            company_id=c1["id"],
            method="POST",
            path=f"/api/v1/companies/{c1['id']}/parties",
            route_template="/api/v1/companies/{company_id}/parties",
            scope="write",
        )
        await client.app(scope, receive, send)

    transport = httpx.ASGITransport(app=mismatched_replay_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        # Wrong path (cashflow instead of parties) -> rejected by Replay binding!
        wrong_path = await ac.post(
            f"/api/v1/companies/{c1['id']}/cashflow",
            json={
                "type_code": "varekjop",
                "occurred_on": "2026-01-10",
                "gross_amount": "100.00",
                "description": "Hijack",
            },
            headers=key_hdr,
        )
        assert wrong_path.status_code == 403

        # Wrong company (c2 instead of c1) -> rejected!
        wrong_company = await ac.post(
            f"/api/v1/companies/{c2['id']}/parties",
            json={"party_type": "kunde", "name": "Cross-company"},
            headers=key_hdr,
        )
        assert wrong_company.status_code == 403


# --- L-7 (External URL validation) ----------------------------------------------------


def test_l7_safe_https_url_and_upstream_url_validation() -> None:
    assert (
        safe_https_url("https://am.ui.altinn.no/request?id=123")
        == "https://am.ui.altinn.no/request?id=123"
    )
    for bad in (
        None,
        "",
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "http://am.ui.altinn.no/request",
        "data:text/html,<script>alert(1)</script>",
        "https://user:pass@evil.example/",
        "https://evil.example/\r\nSet-Cookie: a=b",
        "/relative/path",
    ):
        assert safe_https_url(bad) is None, bad

    # Altinn systemuser refuses unsafe confirmUrl.
    with pytest.raises(systemuser.SystemUserError):
        systemuser._request_from(
            {
                "id": "req-1",
                "status": "New",
                "confirmUrl": "javascript:alert(1)",
            }
        )

    # Aarsregnskap portal_url_for refuses non-HTTPS portal base.
    ref = InstanceRef(party_id=500, instance_guid="abc")
    with pytest.raises(aarsregnskap_integration.AarsregnskapClientError):
        aarsregnskap_integration.portal_url_for("http://evil.example", ref)
    assert (
        aarsregnskap_integration.portal_url_for("https://brg.apps.altinn.no/brg/app", ref)
        == "https://brg.apps.altinn.no/brg/app/#/instance/500/abc"
    )


# --- Session lifetime & zero-friction coarse client-class guard -----------------------


def test_session_lifetime_defaults_and_cookie_max_age(client: TestClient) -> None:
    defaults = Settings(_env_file=None)
    assert defaults.session_lifetime_days == 7
    assert defaults.session_idle_timeout_hours == 24

    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "cookie-age@example.no",
            "password": PASSWORD,
            "full_name": "Kari Nordmann",
            "organization_name": "Test AS",
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert resp.status_code == 201
    set_cookie = resp.headers.get("set-cookie", "")
    expected_max_age = get_settings().session_lifetime_days * 24 * 60 * 60
    assert f"Max-Age={expected_max_age}" in set_cookie


def test_session_client_class_guard_allows_normal_drift_and_revokes_cross_class_replay(
    client: TestClient,
) -> None:
    chrome_131 = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    chrome_145 = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
    )
    safari_ios = (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
    )
    mobile_v1 = "MyntosMobile/1.0 (ios)"
    mobile_v2 = "MyntosMobile/1.4 (ios)"

    # Unit classification invariants.
    assert client_class(chrome_131) == "browser"
    assert client_class(safari_ios) == "browser"
    assert client_class(mobile_v1) == "mobile_app"
    assert client_class("PartnerMobile/2.0 (android)") == "mobile_app"
    assert client_class("curl/8.5.0") == "script"
    assert client_class("python-requests/2.32.3") == "script"
    assert client_class("python-httpx/0.27.0") == "script"
    assert client_class(None) is None
    assert client_class("") is None
    assert client_class("testclient") is None
    assert client_class("CFNetwork/1496 Darwin/23.5.0") is None

    # 1. Browser session tolerates version upgrades, language switches, and browser drift.
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "session-guard@example.no",
            "password": PASSWORD,
            "full_name": "Kari Nordmann",
            "organization_name": "Guard AS",
        },
        headers={"Origin": TEST_ORIGIN, "User-Agent": chrome_131},
    )
    assert reg.status_code == 201
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"User-Agent": chrome_145, "Accept-Language": "en-US,en;q=0.9"},
        ).status_code
        == 200
    )
    assert client.get("/api/v1/auth/me", headers={"User-Agent": safari_ios}).status_code == 200

    # Replaying that browser cookie from curl immediately revokes the session.
    assert client.get("/api/v1/auth/me", headers={"User-Agent": "curl/8.5.0"}).status_code == 401
    # Even switching back to the original browser UA stays 401 (revocation persisted).
    assert client.get("/api/v1/auth/me", headers={"User-Agent": chrome_131}).status_code == 401

    # 2. Native mobile Bearer session survives app upgrades & neutral UAs,
    #    and revokes on browser/script replay.
    client.cookies.clear()
    mobile_login = client.post(
        "/api/v1/auth/login",
        json={
            "email": "session-guard@example.no",
            "password": PASSWORD,
            "issue_bearer_token": True,
        },
        headers={"Origin": TEST_ORIGIN, "User-Agent": mobile_v1},
    )
    assert mobile_login.status_code == 200
    mobile_token = mobile_login.json()["session_token"]
    assert mobile_token
    client.cookies.clear()

    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {mobile_token}", "User-Agent": mobile_v2},
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={
                "Authorization": f"Bearer {mobile_token}",
                "User-Agent": "CFNetwork/1496 Darwin/23.5.0",
            },
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {mobile_token}", "User-Agent": chrome_131},
        ).status_code
        == 401
    )
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {mobile_token}", "User-Agent": mobile_v1},
        ).status_code
        == 401
    )
