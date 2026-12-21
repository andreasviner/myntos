"""Regression tests for pre-commit security hardening fixes.

Covers:
1. Disk-backed streaming PDF detection and cumulative per-request PDF budget
   on ``POST /companies/{id}/import/gjenkjenn``.
2. Fail-closed positive sender auth on Mottatt spam cluster prompts and spam
   allowlist rescue (blocking spoofed / domain-unaligned mail from Auto-KI).
3. Releasing DB connections before image normalization / storage I/O on
   unauthenticated ``PUT /api/v1/tilbakemeldinger/{reference}/skjermbilde``.
4. Redacting books & banking metadata in ``GET /api/v1/companies`` for
   companies whose mandatory 2FA policy is not satisfied (SEC-02).
5. Omitting synced PSD2 ``bank_name`` in ``GET /companies/{id}`` for agent keys
   without ``psd2_read_allowed``.
6. Enforcing the test-company external wall on ``koblinger`` routes and inbound
   commerce webhooks.
"""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Awaitable, Callable
from typing import Any, BinaryIO, cast

import pytest
from fastapi.testclient import TestClient

from myntos.api.v1 import import_detect as import_detect_api
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.db.session import get_session
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
)
from myntos.domain.feedback import attachments as feedback_attachments
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.koblinger.errors import ConnectionNotFoundError
from myntos.domain.koblinger.models import CommerceConnection
from myntos.saft.detect import archives as detect_archives
from tests.conftest import agent_header, register, write
from tests.test_import_detect import _tripletex_printout_pdf
from tests.test_mottak_email import (
    ORG_A,
    PNG_BYTES,
    _build_email,
    _mark_user_verified,
    _post_webhook,
    create_company,
    inbound_configured,
)

__all__ = ["inbound_configured"]


def test_detect_pdf_streams_disk_backed_file_and_enforces_cumulative_budget(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Disk-backed PDFs stream without bulk RAM read and obey the cumulative batch cap."""
    pdf_bytes = _tripletex_printout_pdf(2025, ORG_A)
    with tempfile.SpooledTemporaryFile(max_size=1) as spooled:
        spooled.write(pdf_bytes)
        spooled.seek(0)
        assert getattr(spooled, "_rolled", False) is True
        result = detect_archives._detect_pdf(
            "Bilag.pdf", cast(BinaryIO, spooled), len(pdf_bytes), ORG_A
        )
    assert result.export_type == "tripletex_printout_pdf"
    assert result.orgnr == ORG_A

    # Lower the cumulative per-request PDF budget to just over one tiny PDF so
    # the second PDF in the batch is rejected without invoking another child.
    monkeypatch.setattr(import_detect_api, "_MAX_TOTAL_PDF_DETECT_BYTES", len(pdf_bytes) + 10)
    session = register(client, email="pdf-budget@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=ORG_A, name="Budget AS")

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/import/gjenkjenn",
        files=[
            ("files", ("first.pdf", pdf_bytes, "application/pdf")),
            ("files", ("second.pdf", pdf_bytes, "application/pdf")),
        ],
    )
    assert resp.status_code == 200, resp.text
    files = resp.json()["files"]
    assert len(files) == 2
    assert files[0]["export_type"] == "tripletex_printout_pdf"
    assert files[1]["export_type"] == "unsupported"
    assert "250 MB" in files[1]["summary"]


def test_mottak_spam_clusters_and_rescue_require_positive_sender_auth(
    client: TestClient,
    inbound_configured: None,
) -> None:
    """Unauthenticated or domain-unaligned spam never clusters or auto-rescues into Mottatt."""
    session = register(client, email="mottak-auth@firma.no")
    _mark_user_verified(client, "mottak-auth@firma.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=ORG_A, name="Test AS")
    cid = company["id"]

    # Send 3 domain-unaligned emails claiming faktura@vendor.no (SPF passed only for evil.com,
    # DMARC none, DKIM none) — must NOT show up as a cluster or be rescued on approval.
    for idx in range(1, 4):
        raw = _build_email(
            from_header="Vendor Billing <faktura@vendor.no>",
            subject=f"Unaligned invoice #{idx}",
            body_text=f"Invoice #{idx} for 999,00 kr",
            body_html=f"<p>Invoice #{idx} for 999,00 kr</p>",
            message_id=f"<unaligned-{idx}@evil.example>",
            auth_headers=["mx.cloudflare.net; spf=pass; dkim=none; dmarc=none"],
        )
        res = _post_webhook(client, raw, envelope_from="bounce@evil.example")
        assert res.status_code == 200
        assert res.json()["reason"] == "quarantined_as_spam"

    # Also send 1 genuinely DMARC-authenticated email from the same sender.
    legit_raw = _build_email(
        from_header="Vendor Billing <faktura@vendor.no>",
        subject="Genuine invoice",
        body_text="Real invoice for 125,00 kr",
        body_html="<p>Real invoice for 125,00 kr</p>",
        message_id="<legit-1@vendor.no>",
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
    )
    assert (
        _post_webhook(client, legit_raw, envelope_from="faktura@vendor.no").json()["reason"]
        == "quarantined_as_spam"
    )

    # Only 1 authenticated message exists (< 3), so spam_sender_clusters must stay empty.
    settings = client.get(f"/api/v1/companies/{cid}/mottak/epost-innstillinger").json()
    assert settings["spam_count"] == 4
    assert settings["spam_sender_clusters"] == []

    # Approving faktura@vendor.no rescues ONLY the 1 authenticated email, leaving the 3
    # domain-unaligned spoofs quarantined in Søppelpost.
    approve = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/godkjente-avsendere",
        json={"sender": "faktura@vendor.no", "move_spam_to_inbox": True},
    )
    assert approve.status_code == 200, approve.text
    assert approve.json()["rescued_from_spam"] == 1
    assert approve.json()["settings"]["spam_count"] == 3


def test_feedback_screenshot_upload_releases_db_before_io(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Screenshot normalization and R2 upload must never hold an open DB transaction."""
    created = client.post(
        "/api/v1/tilbakemeldinger",
        json={"kind": "bug", "text": "Skjermbilde-test for tilkoblingspool."},
    )
    assert created.status_code == 201, created.text
    reference = created.json()["reference"]

    observed_in_tx: list[bool] = []
    real_attach = feedback_attachments.attach_screenshot

    async def spy_attach(
        db: Any,
        storage: Any,
        item: Any,
        raw: bytes,
    ) -> Any:
        observed_in_tx.append(bool(db.in_transaction()))
        return await real_attach(db, storage, item, raw)

    monkeypatch.setattr(feedback_attachments, "attach_screenshot", spy_attach)

    uploaded = client.put(
        f"/api/v1/tilbakemeldinger/{reference}/skjermbilde",
        files={"file": ("shot.png", PNG_BYTES, "image/png")},
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["has_screenshot"] is True
    assert observed_in_tx == [False]


def test_list_companies_redacts_books_metadata_when_mandatory_2fa_unmet(
    client: TestClient,
) -> None:
    """GET /api/v1/companies redacts bank/books fields when require_2fa_all is unmet."""
    session = register(client, email="twofa-list@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=ORG_A, name="Lockdown AS")
    cid = company["id"]

    # Add a bank account and invoice BCC email before enabling mandatory 2FA.
    bank_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "12345678903", "label": "Driftskonto"},
    )
    assert bank_res.status_code == 201, bank_res.text
    patch_res = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}",
        json={"invoice_bcc_email": "arkiv@example.no"},
    )
    assert patch_res.status_code == 200, patch_res.text

    # Before 2FA lock: full metadata is returned.
    before = client.get("/api/v1/companies").json()
    assert len(before) == 1
    assert len(before[0]["bank_accounts"]) >= 1
    assert before[0]["invoice_bcc_email"] == "arkiv@example.no"
    assert before[0]["first_financial_year"] is not None

    # Enable mandatory 2FA for all members (caller is password-only, non-compliant).
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def enable_2fa() -> None:
        sessions = override()
        db = await sessions.__anext__()
        db.add(CompanySecurityPolicy(company_id=cid, require_2fa_all=True))
        await db.commit()

    asyncio.run(enable_2fa())

    after = client.get("/api/v1/companies").json()
    assert len(after) == 1
    item = after[0]
    assert item["id"] == cid
    assert item["name"] == "Lockdown AS"
    assert item["orgnr"] == ORG_A
    assert item["bank_accounts"] == []
    assert item["invoice_bcc_email"] is None
    assert item["first_financial_year"] is None
    assert item["unbooked_incoming_count"] == 0
    assert item["setup_pending_steps"] == []
    assert item["data_sharing"] == "none"


def test_get_company_omits_psd2_bank_name_without_psd2_read_allowed(
    client: TestClient,
) -> None:
    """Agent keys without psd2_read_allowed must not see PSD2-synced bank account names."""
    session = register(client, email="psd2-hide@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=ORG_A, name="Bank Mask AS")
    cid = company["id"]

    bank_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "12345678903", "label": "Driftskonto"},
    )
    assert bank_res.status_code == 201, bank_res.text
    bank_account_id = bank_res.json()["id"]

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def seed_psd2_account() -> None:
        sessions = override()
        db = await sessions.__anext__()
        consent = BankConsent(
            company_id=cid,
            provider="ztl",
            bank_account_id=bank_account_id,
            status=BankConsentStatus.AKTIV.value,
            valid_days=180,
            bank_name="Hemmelig Bedriftsbank",
        )
        db.add(consent)
        await db.flush()
        db.add(
            BankConnectedAccount(
                company_id=cid,
                consent_id=consent.id,
                company_bank_account_id=bank_account_id,
                provider="ztl",
                external_account_id="ext-acct-1",
                name="Hemmelig Driftskonto PSD2",
            )
        )
        await db.commit()

    asyncio.run(seed_psd2_account())

    # Browser session sees the synced PSD2 bank name.
    browser_view = client.get(f"/api/v1/companies/{cid}").json()
    assert browser_view["bank_accounts"][0]["bank_name"] == "Hemmelig Driftskonto PSD2"

    # External agent key (default psd2_read_allowed=False) must NOT see it.
    key_headers = agent_header(client, cid, scopes=("read",))
    agent_view = client.get(f"/api/v1/companies/{cid}", headers=key_headers)
    assert agent_view.status_code == 200, agent_view.text
    assert agent_view.json()["bank_accounts"][0]["bank_name"] is None


def test_test_company_blocks_commerce_connectors_and_webhooks(
    client: TestClient,
) -> None:
    """Test companies (is_test=True) enforce the external wall on koblinger routes & webhooks."""
    session = register(client, email="test-kobling@example.no")
    org_id = session["memberships"][0]["organization_id"]
    made = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "is_test": True},
    )
    assert made.status_code == 201, made.text
    cid = made.json()["id"]

    create_conn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "webhook",
            "auth_mode": "webhook",
            "display_name": "Test webhook",
            "verify_connection": False,
        },
    )
    assert create_conn.status_code == 409, create_conn.text
    assert create_conn.json()["code"] == "test_company_forbidden"

    start_oauth = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/oauth/shopify/start",
        json={"config": {"shop_domain": "demo.myshopify.com"}},
    )
    assert start_oauth.status_code == 409, start_oauth.text
    assert start_oauth.json()["code"] == "test_company_forbidden"

    # Even if a connection row somehow existed in DB on a test company, inbound
    # webhooks must refuse it as not found.
    override: Callable[[], Awaitable[Any]] = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def verify_webhook_blocked() -> None:
        sessions = override()
        db = await sessions.__anext__()  # type: ignore[attr-defined]
        db.add(
            CommerceConnection(
                company_id=cid,
                provider="webhook",
                display_name="Seeded test conn",
                status="active",
                auth_mode="webhook",
                public_id="test-conn-public-id-001",
                webhook_secret_encrypted="whsec_test_1234567890",
            )
        )
        await db.commit()
        with pytest.raises(ConnectionNotFoundError):
            await koblinger_sync.process_inbound_webhook(
                db,
                public_id="test-conn-public-id-001",
                headers={},
                raw_body=b"{}",
            )

    asyncio.run(verify_webhook_blocked())
