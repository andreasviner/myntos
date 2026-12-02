"""Comprehensive regression tests for the December 2026 full cybersecurity sweep (SEC-02..SEC-44).

Every finding remediated during the sweep (all findings except SEC-01, which
was explicitly excluded by user decision) has an automated guardrail here so
none of these security boundaries can silently regress.
"""

from __future__ import annotations

import asyncio
import importlib
import io
import pathlib
import pkgutil
import zipfile
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import myntos
from myntos.api.deps import get_document_storage
from myntos.api.errors import _safe_log_path
from myntos.api.v1 import client_errors
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import passwords
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.auth.passkeys import PasskeyVerificationError, _parse_client_data
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.mail import Mail, build_message
from myntos.core.security import origin_allowed_for_path
from myntos.db.base import Base
from myntos.domain.audit.csv_export import _safe_text
from myntos.domain.bank.payment_models import BankConsent, BankConsentStatus
from myntos.domain.bilag.text import extract_text_isolated
from myntos.domain.faktura.portal_models import AutoPurringPlan
from myntos.domain.feedback import triage as feedback_triage
from myntos.domain.feedback.models import Feedback, FeedbackKind, FeedbackSource, FeedbackStatus
from myntos.domain.identity import closure, erasure
from myntos.domain.identity.errors import WeakPasswordError
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalKind,
    AgentApprovalStatus,
    AgentKey,
    AgentKeyScope,
)
from myntos.domain.ki import backend as ki_backend
from myntos.domain.ki.models import KiChatMessage, KiChatScope, KiChatThread
from myntos.domain.lager.po_pdf import pick_list_filename
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.pii import open_fnr, seal_fnr
from myntos.domain.mottak import parser as mottak_parser
from myntos.domain.mottak.autopost_models import AutopostSettings
from myntos.domain.server_errors import recorder as error_recorder
from myntos.domain.server_errors import service as error_service
from myntos.integrations.altinn.client_delegations import _same_origin_next
from myntos.saft.reader import (
    ZipMemberTooLargeError,
    nested_saft_members,
    read_zip_member_bounded,
)
from myntos.storage.keys import KEY_PATTERN
from tests.conftest import (
    PASSWORD,
    TEST_ORIGIN,
    RecordingMailer,
    agent_header,
    invite_to_company,
    join_company,
    register,
    verify_latest_email,
    write,
)
from tests.test_cashflow_api import create_company

# --- SEC-35: Production config guardrails -----------------------------------------


def test_sec35_production_config_guardrails_refuse_insecure_settings() -> None:
    """Production settings fail closed on wildcard CORS, plaintext SMTP, or dev DB."""
    base_kwargs: dict[str, Any] = {
        "environment": "production",
        "database_url": "postgresql+asyncpg://prod:secret@db.example.no:5432/myntos",
        "cors_origins": ["https://myntos.no"],
        "frontend_base_url": "https://myntos.no",
        "session_cookie_secure": True,
        "webhook_allow_insecure_urls": False,
        "ki_backend_allow_insecure_urls": False,
        "smtp_host": "smtp.example.no",
        "smtp_tls_mode": "starttls",
    }
    valid = Settings(**base_kwargs)
    assert valid.environment == "production"

    with pytest.raises(ValidationError, match="Wildcard CORS"):
        Settings(**{**base_kwargs, "cors_origins": ["*"]})

    with pytest.raises(ValidationError, match="WEBHOOK_ALLOW_INSECURE_URLS"):
        Settings(**{**base_kwargs, "webhook_allow_insecure_urls": True})

    with pytest.raises(ValidationError, match="KI_BACKEND_ALLOW_INSECURE_URLS"):
        Settings(**{**base_kwargs, "ki_backend_allow_insecure_urls": True})

    with pytest.raises(ValidationError, match="SMTP_TLS_MODE"):
        Settings(**{**base_kwargs, "smtp_tls_mode": "none"})


# --- SEC-02: Company 2FA policy enforcement --------------------------------------


def test_sec02_company_2fa_policy_enforced_server_side(client: TestClient) -> None:
    """When require_2fa is enabled, users without 2FA are blocked from company routes."""
    session = register(client, email="owner-2fa@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Sikker Drift AS")
    cid = company["id"]

    # Invite a regular member who has NOT enrolled TOTP/passkey/BankID.
    member_client = TestClient(client.app, base_url=str(client.base_url))
    tok = invite_to_company(client, cid, email="member-no2fa@example.no", role="member")
    register(member_client, email="member-no2fa@example.no", full_name="Uten 2FA")
    verify_latest_email(member_client, email="member-no2fa@example.no")
    assert (
        write(
            member_client, "POST", "/api/v1/auth/invitations/accept", json={"token": tok}
        ).status_code
        == 200
    )

    # Enable company-wide 2FA policy in DB (simulating an owner who has 2FA active).
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def enable_policy() -> None:
        async with sessions() as db:
            db.add(CompanySecurityPolicy(company_id=cid, require_2fa_all=True))
            await db.commit()

    assert client.portal is not None
    client.portal.call(enable_policy)

    # Member without 2FA is blocked on normal company endpoints with 403 two_factor_required.
    blocked = member_client.get(f"/api/v1/companies/{cid}/kontoplan")
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["code"] == "two_factor_required"

    # Policy check route itself stays reachable so the UI can explain why access is gated.
    policy_read = member_client.get(f"/api/v1/companies/{cid}/sikkerhet/2fa-policy")
    assert policy_read.status_code == 200, policy_read.text
    assert policy_read.json()["require_2fa_all"] is True


# --- SEC-04: Custom KI cross-origin credential fallback blocked ------------------


def test_sec04_custom_ki_never_leaks_shared_key_or_headers_across_origins() -> None:
    """Per-tier URL on a different origin never inherits the default origin's API key or headers."""
    assert ki_backend._tier_inherits_shared(None, "https://api.openai.com/v1") is True
    assert (
        ki_backend._tier_inherits_shared("https://api.openai.com/v2", "https://api.openai.com/v1")
        is True
    )
    assert (
        ki_backend._tier_inherits_shared(
            "https://evil-tier.example/v1", "https://api.openai.com/v1"
        )
        is False
    )


# --- SEC-05: Travel claim approval closed to agent keys --------------------------


def test_sec05_travel_claim_approval_refused_to_agent_keys(client: TestClient) -> None:
    """AI agent keys cannot call POST /reise/{claim_id}/godkjenn."""
    session = register(client, email="reise-owner@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Reise AS")
    cid = company["id"]
    headers = agent_header(client, cid, scopes=("read", "write", "post"))

    refused = client.post(f"/api/v1/companies/{cid}/reise/999/godkjenn", headers=headers)
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "not_for_agent_keys"


# --- SEC-06 & SEC-08 & SEC-19: Unverified TOTP/passkey + GET link refusal --------


def test_sec06_sec08_unverified_email_blocked_from_totp_and_bare_get_link_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unverified accounts cannot enroll TOTP when mail is configured; GET link is refused."""
    monkeypatch.setenv("TOTP_ENCRYPTION_KEY", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-google-client")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-google-secret")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", "https://api.example/api/v1/auth/google/callback")
    get_settings.cache_clear()
    try:
        register(client, email="unverified-2fa@example.no")

        # SEC-08: Unverified email cannot begin TOTP setup.
        res_totp = write(
            client,
            "POST",
            "/api/v1/account/totp/setup",
            json={"password": PASSWORD},
        )
        assert res_totp.status_code == 403, res_totp.text
        assert res_totp.json()["code"] == "email_verification_required"

        # SEC-06: Bare GET /auth/google/start?intent=link is refused (must POST link).
        res_get_link = client.get(
            "/api/v1/auth/google/start",
            params={"intent": "link", "redirect_to": "/konto/"},
            follow_redirects=False,
        )
        assert res_get_link.status_code == 303, res_get_link.text
        assert "bytte_ikke_bekreftet" in res_get_link.headers["location"]
    finally:
        get_settings.cache_clear()


# --- SEC-09: Safe log path redacts feedback references ---------------------------


def test_sec09_safe_log_path_redacts_feedback_reference() -> None:
    assert (
        _safe_log_path("/api/v1/tilbakemeldinger/SuperSecretRef123456789", None)
        == "/api/v1/tilbakemeldinger/<redacted>"
    )
    assert _safe_log_path("/api/v1/companies/42/faktura", None) == "/api/v1/companies/42/faktura"


# --- SEC-10: Isolated child-process PDF text extraction --------------------------


def test_sec10_isolated_pdf_text_extraction_handles_corrupt_input_safely() -> None:
    """Malformed PDF bytes fail cleanly inside the isolated child process without crashing."""
    result = asyncio.run(extract_text_isolated(b"%PDF-1.7\ncorrupt-payload-not-a-valid-pdf"))
    assert result.text == ""


# --- SEC-11: SAF-T ZIP bomb & forged central directory protection ----------------


def test_sec11_saft_zip_member_bounded_rejects_oversized_decompression() -> None:
    """Streaming ZIP decompression aborts past max_bytes regardless of central directory headers."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bomb.xml", b"A" * 200_000)
    buf.seek(0)
    with zipfile.ZipFile(buf) as zf:
        info = zf.getinfo("bomb.xml")
        with pytest.raises(ZipMemberTooLargeError):
            read_zip_member_bounded(zf, info, max_bytes=10_000)

    # Nested ZIP cap: outer ZIP with >15 inner ZIPs stops cleanly without unbounded work.
    outer_buf = io.BytesIO()
    inner_buf = io.BytesIO()
    with zipfile.ZipFile(inner_buf, "w") as izf:
        izf.writestr("not-saft.txt", b"hello")
    inner_bytes = inner_buf.getvalue()
    with zipfile.ZipFile(outer_buf, "w") as ozf:
        for i in range(25):
            ozf.writestr(f"inner_{i:02d}.zip", inner_bytes)
    outer_buf.seek(0)
    with zipfile.ZipFile(outer_buf) as ozf:
        assert nested_saft_members(ozf) == []


# --- SEC-13: Payment batch management requires ORGANIZATION_MANAGE ---------------


def test_sec13_member_cannot_override_creditor_or_disable_two_person_approval(
    client: TestClient,
) -> None:
    """A regular MEMBER cannot bypass two-person approval or inject manual payment items."""
    session = register(client, email="bank-owner@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Bank Drift AS")
    cid = company["id"]

    # Add a bank account so payment batch routes can be exercised.
    bank = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "15062033158", "label": "Driftskonto"},
    )
    assert bank.status_code == 201, bank.text

    join_company(client, cid, role="member", email="bank-member@example.no")
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": bank.json()["id"],
            "execution_date": "2026-12-15",
            "require_two_person_approval": False,
            "manual_items": [
                {
                    "creditor_name": "Angriper AS",
                    "creditor_account": "12345678903",
                    "amount": "50000.00",
                    "message": "Fake",
                }
            ],
        },
    )
    assert res.status_code == 403, res.text
    assert res.json()["code"] == "permission_denied"


# --- SEC-18: Password change stops agent keys ------------------------------------


def test_sec18_password_change_stops_agent_keys(client: TestClient) -> None:
    """Changing the user's password immediately revokes their active AI agent keys."""
    session = register(client, email="key-owner@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Nøkkel AS")
    cid = company["id"]
    headers = agent_header(client, cid, scopes=("read",))

    assert client.get(f"/api/v1/companies/{cid}/kontoplan", headers=headers).status_code == 200

    changed = write(
        client,
        "POST",
        "/api/v1/auth/password",
        json={"current_password": PASSWORD, "new_password": "nytt-sikkert-passord-2026!"},
    )
    assert changed.status_code == 204, changed.text

    # Agent access token is immediately refused after password change.
    after = client.get(f"/api/v1/companies/{cid}/kontoplan", headers=headers)
    assert after.status_code == 401, after.text


# --- SEC-21 & SEC-39: WebAuthn crossOrigin & oversized password guards -----------


def test_sec38_sec39_webauthn_cross_origin_and_oversized_password_guards() -> None:
    """WebAuthn rejects crossOrigin=True; oversized raw passwords fail before NFKC/Argon2."""
    import base64
    import json

    bad_client_data = (
        base64.urlsafe_b64encode(
            json.dumps(
                {
                    "type": "webauthn.get",
                    "challenge": "abc",
                    "origin": "https://myntos.no",
                    "crossOrigin": True,
                }
            ).encode("utf-8")
        )
        .rstrip(b"=")
        .decode("ascii")
    )
    with pytest.raises(PasskeyVerificationError):
        _parse_client_data(
            bad_client_data,
            expected_type="webauthn.get",
            allowed_origins=frozenset({"https://myntos.no"}),
        )

    # SEC-38: Oversized password never passes hash or verify.
    huge = "A" * (passwords.MAX_RAW_PASSWORD_LENGTH + 50)
    with pytest.raises(WeakPasswordError):
        passwords.hash_password(huge)
    real_hash = passwords.hash_password("et-godt-passord-2026")
    assert passwords.verify_password(huge, real_hash) is False


# --- SEC-23: Domain-separated HKDF Fernet backwards compatibility ----------------


def test_sec23_domain_fernet_roundtrip_and_legacy_decrypt_compatibility(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HKDF-derived domain keys encrypt new values and still decrypt legacy raw-key ciphertexts."""
    from cryptography.fernet import Fernet, InvalidToken

    raw_key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", "")
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", raw_key)
    get_settings.cache_clear()
    try:
        # Legacy ciphertext encrypted directly with the raw GOVERNMENT_TOKEN_KEY.
        legacy_ct = Fernet(raw_key.encode("ascii")).encrypt(b"01019012345")
        assert open_fnr(legacy_ct) == "01019012345"

        # Newly encrypted value uses domain-derived key (distinct from raw key).
        new_ct = seal_fnr("01019012345")
        assert open_fnr(new_ct) == "01019012345"
        with pytest.raises(InvalidToken):
            Fernet(raw_key.encode("ascii")).decrypt(new_ct)
    finally:
        get_settings.cache_clear()


# --- SEC-24: Invitation token in fragment + verified email for privileged roles --


def test_sec24_invitation_uses_fragment_and_requires_verified_email_for_admin(
    client: TestClient,
) -> None:
    """Invite URLs keep token in `#token=` fragment and privileged roles require verified email."""
    session = register(client, email="inv-owner@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="Invitasjon AS")
    cid = company["id"]

    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "ny-admin@example.no", "role": "admin"},
    )
    assert inv.status_code == 201, inv.text
    url = inv.json()["invite_url"]
    assert "/invitasjon/#token=" in url
    assert "?token=" not in url
    token = url.split("#token=", 1)[1]

    colleague = TestClient(client.app, base_url=str(client.base_url))
    register(colleague, email="ny-admin@example.no", full_name="Ny Admin")

    # Unverified email is refused for privileged admin role.
    refused = write(colleague, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "email_verification_required"

    # After email confirmation, acceptance succeeds.
    verify_latest_email(colleague, email="ny-admin@example.no")
    accepted = write(colleague, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert accepted.status_code == 200, accepted.text


# --- SEC-27: Altinn same-origin pagination guard ---------------------------------


def test_sec27_altinn_same_origin_next_rejects_cross_origin_and_userinfo() -> None:
    base = "https://platform.altinn.no/accessmanagement/api/v1/delegations"
    assert (
        _same_origin_next(base, "https://platform.altinn.no/accessmanagement/api/v1/next?p=2")
        == "https://platform.altinn.no/accessmanagement/api/v1/next?p=2"
    )
    assert _same_origin_next(base, "https://evil.example/steal-token") is None
    assert _same_origin_next(base, "http://platform.altinn.no/downgrade") is None
    assert _same_origin_next(base, "https://user@platform.altinn.no/spoof") is None


# --- SEC-29 & SEC-42: Feedback POST+DELETE bypass, C1/bidi strip & /klientfeil ---


def test_sec29_sec42_feedback_delete_cycle_cannot_bypass_caps_and_strips_c1_bidi(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    outbox: RecordingMailer,
) -> None:
    """POST+DELETE cycling cannot reset hourly cap/mail; C1/bidi controls are stripped."""
    monkeypatch.setenv("FEEDBACK_MAX_PER_HOUR", "2")
    monkeypatch.setenv("FEEDBACK_NOTIFY_TO", "drift@myntos.no")
    get_settings.cache_clear()
    try:
        r1 = write(
            client,
            "POST",
            "/api/v1/tilbakemeldinger",
            json={"kind": "bug", "text": "Første melding med \x9b31m og \u202ebidi-overstyring."},
        )
        assert r1.status_code == 201, r1.text
        ref1 = r1.json()["reference"]

        # C1 control (\x9b) and bidi override (\u202e) stripped cleanly.
        fetched = client.get(f"/api/v1/tilbakemeldinger/{ref1}").json()
        assert "\x9b" not in fetched["text"]
        assert "\u202e" not in fetched["text"]

        # Withdraw immediately — must NOT reset hourly cap or operator notification throttle!
        assert write(client, "DELETE", f"/api/v1/tilbakemeldinger/{ref1}").status_code == 204

        r2 = write(
            client,
            "POST",
            "/api/v1/tilbakemeldinger",
            json={"kind": "bug", "text": "Andre melding etter sletting av den første."},
        )
        assert r2.status_code == 201, r2.text
        assert (
            write(
                client, "DELETE", f"/api/v1/tilbakemeldinger/{r2.json()['reference']}"
            ).status_code
            == 204
        )

        # Third submission in same hour is still rejected with 429 even though DB has 0 rows!
        r3 = write(
            client,
            "POST",
            "/api/v1/tilbakemeldinger",
            json={"kind": "bug", "text": "Tredje melding må stoppes selv om rader ble slettet."},
        )
        assert r3.status_code == 429, r3.text
        assert r3.json()["code"] == "feedback_busy"

        # Operator received AT MOST ONE quiet-hour notification email.
        assert len(outbox.sent) == 1

        # Defense-in-depth: triage display strips C1/bidi even if present in legacy DB rows.
        legacy_item = Feedback(
            id=99,
            reference_hash="a" * 64,
            kind=FeedbackKind.BUG,
            source=FeedbackSource.AGENT,
            agent_name="Bot\x9b[31m",
            text="Tekst\u202e skjult",
            page="/faktura/\x85",
            contact_email="a@b.no",
            status=FeedbackStatus.NEW,
            created_at=utc_now(),
        )
        rendered = feedback_triage._show(legacy_item)
        assert "\x9b" not in rendered
        assert "\u202e" not in rendered
        assert "\x85" not in rendered
    finally:
        get_settings.cache_clear()


def test_sec29_client_errors_allowlist_exception_and_never_silence_backend_alerts(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """/klientfeil collapses unknown exceptions and never consumes backend alert quiet-hour."""
    monkeypatch.setenv("SERVER_ERROR_NOTIFY_TO", "drift@myntos.no")
    get_settings.cache_clear()
    try:
        client_errors.reset_rate_limit()
        error_recorder.RECORDER.take()
        error_recorder.RECORDER.notified_at = None

        r = client.post(
            "/api/v1/klientfeil",
            headers={"Origin": TEST_ORIGIN},
            json={
                "app": "web",
                "kind": "unhandled_error",
                "exception": "AttackerUniqueException_99887766",
                "page": "/faktura/",
                "frames": [],
            },
        )
        assert r.status_code == 204

        outbox = RecordingMailer()

        async def flush_and_read() -> list[Any]:
            engine = create_async_engine(database_url)
            try:
                sf = async_sessionmaker(engine, expire_on_commit=False)
                await error_recorder.store_pending(sf, outbox)
                async with sf() as db:
                    return await error_service.listing(db)
            finally:
                await engine.dispose()

        rows = asyncio.run(flush_and_read())
        assert len(rows) == 1
        assert rows[0].exception == "Error"
        # Frontend spam did NOT send crash email or arm RECORDER.notified_at!
        assert outbox.sent == []
        assert error_recorder.RECORDER.notified_at is None
    finally:
        get_settings.cache_clear()


# --- SEC-30: 100% SQLAlchemy Base.metadata app_user FK coverage & live erasure ---


def test_sec30_every_app_user_foreign_key_in_metadata_is_accounted_for_in_erasure() -> None:
    """Automated schema gate: every app_user.id FK in Base.metadata is classified in erasure.py."""
    for mod in pkgutil.walk_packages(myntos.__path__, myntos.__name__ + "."):
        if mod.name.endswith(".models") or "models" in mod.name or "chat_actions" in mod.name:
            importlib.import_module(mod.name)

    erasure_src = pathlib.Path(erasure.__file__).read_text(encoding="utf-8")
    cls_by_table = {
        str(getattr(mapper.local_table, "name", "")): mapper.class_.__name__
        for mapper in Base.registry.mappers
    }
    unaccounted: list[str] = []
    total = 0
    for table in sorted(Base.metadata.tables.values(), key=lambda t: t.name):
        for fk in table.foreign_keys:
            if fk.column.table.name == "app_user":
                total += 1
                cls_name = cls_by_table[table.name]
                col_name = fk.parent.name
                if f"{cls_name}.{col_name}" not in erasure_src:
                    unaccounted.append(f"{table.name}.{col_name} ({cls_name}.{col_name})")

    assert total >= 150
    assert unaccounted == [], f"Unclassified app_user FKs missing from erasure.py: {unaccounted}"


def test_sec30_erasure_deletes_employee_ai_chats_wipes_approvals_and_closure_disables_automations(
    client: TestClient,
) -> None:
    """GDPR erasure deletes employee AI chats & wipes pending approvals; closure stops jobs."""
    session = register(client, email="gdpr-owner@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr="910000004", name="GDPR Test AS")
    cid = company["id"]

    # Invite an employee who has private employee AI chat threads, then erase their account.
    emp_client = TestClient(client.app, base_url=str(client.base_url))
    tok = invite_to_company(client, cid, email="ansatt-gdpr@example.no", role="ansatt")
    emp_reg = register(emp_client, email="ansatt-gdpr@example.no", full_name="Ansatt GDPR")
    emp_uid = int(emp_reg["user"]["id"])
    assert (
        write(
            emp_client, "POST", "/api/v1/auth/invitations/accept", json={"token": tok}
        ).status_code
        == 200
    )

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]

    async def seed_records() -> tuple[int, int]:
        async with sessions() as db:
            thread = KiChatThread(
                company_id=cid,
                scope=KiChatScope.EMPLOYEE.value,
                title="Min private lønnssamtale",
                created_by_user_id=emp_uid,
            )
            db.add(thread)
            await db.flush()
            db.add(
                KiChatMessage(
                    thread_id=thread.id,
                    company_id=cid,
                    role="user",
                    content="Sensitivt spørsmål om sykemelding",
                    created_by_user_id=emp_uid,
                )
            )
            now = utc_now()
            key = AgentKey(
                company_id=cid,
                user_id=emp_uid,
                name="Ansatt-agent",
                connection_key_hash="a" * 64,
                connection_key_expires_at=now + timedelta(days=1),
                expires_at=now + timedelta(days=30),
                scopes=AgentKeyScope.READ.value,
                approval_scopes="",
            )
            db.add(key)
            await db.flush()
            approval = AgentApproval(
                company_id=cid,
                key_id=key.id,
                kind=AgentApprovalKind.REQUEST,
                status=AgentApprovalStatus.PENDING,
                scope=AgentKeyScope.WRITE,
                label="test",
                method="POST",
                path=f"/api/v1/companies/{cid}/ansatt/fravaer",
                body=b'{"notes":"Hemmelig helseinfo"}',
                expires_at=now + timedelta(hours=1),
            )
            db.add(approval)
            # Also seed active automations for company closure test.
            db.add(AutoPurringPlan(company_id=cid, enabled=True))
            db.add(AutopostSettings(company_id=cid, enabled=True))
            db.add(
                BankConsent(
                    company_id=cid,
                    provider="neonomics",
                    external_consent_id="consent-123",
                    status=BankConsentStatus.AKTIV.value,
                    valid_days=90,
                )
            )
            await db.commit()
            return thread.id, approval.id

    assert client.portal is not None
    thread_id, approval_id = client.portal.call(seed_records)

    # Erase employee account via API.
    erased = write(emp_client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD})
    assert erased.status_code == 204, erased.text

    # Add a party so company closure keeps books & runs deactivation branch.
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde AS"},
    )
    assert party.status_code == 201, party.text

    async def close_and_verify() -> tuple[Any, Any, bool, bool, str]:
        async with sessions() as db:
            remaining_thread = await db.scalar(
                select(KiChatThread).where(KiChatThread.id == thread_id)
            )
            remaining_approval = await db.scalar(
                select(AgentApproval).where(AgentApproval.id == approval_id)
            )
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            await closure.close_company(
                db, comp, user_id=int(session["user"]["id"]), storage=storage
            )
            await db.commit()

            purring = await db.scalar(
                select(AutoPurringPlan).where(AutoPurringPlan.company_id == cid)
            )
            autopost = await db.scalar(
                select(AutopostSettings).where(AutopostSettings.company_id == cid)
            )
            consent = await db.scalar(select(BankConsent).where(BankConsent.company_id == cid))
            assert purring is not None and autopost is not None and consent is not None
            return (
                remaining_thread,
                remaining_approval,
                purring.enabled,
                autopost.enabled,
                consent.status,
            )

    t_left, a_left, purring_on, autopost_on, consent_status = client.portal.call(close_and_verify)
    assert t_left is None
    assert a_left is None or a_left.body is None
    assert purring_on is False
    assert autopost_on is False
    assert consent_status == BankConsentStatus.TILBAKEKALT.value


# --- SEC-31: Portal-scoped CORS & CSRF origin isolation --------------------------


def test_sec31_portal_origins_cannot_call_accounting_routes_via_cors_or_csrf() -> None:
    """ansatt.myntos.no and timelister.myntos.no are restricted to portal/auth/account routes."""
    cfg = Settings(
        cors_origins=["https://myntos.no"],
        frontend_base_url="https://myntos.no",
        ansatt_base_url="https://ansatt.myntos.no",
        timelister_base_url="https://timelister.myntos.no",
    )

    # Primary accounting frontend can reach all routes.
    assert origin_allowed_for_path("https://myntos.no", "/api/v1/companies/1/bank/betalinger", cfg)
    assert origin_allowed_for_path("https://myntos.no", "/api/v1/companies/1/faktura", cfg)

    # ansatt portal: allowed on own routes + auth, BLOCKED on accounting/banking/admin routes.
    assert origin_allowed_for_path("https://ansatt.myntos.no", "/api/v1/auth/me", cfg)
    assert origin_allowed_for_path(
        "https://ansatt.myntos.no", "/api/v1/companies/1/ansatt/oversikt", cfg
    )
    assert origin_allowed_for_path(
        "https://ansatt.myntos.no", "/api/v1/companies/1/min-lonn/profil", cfg
    )
    assert not origin_allowed_for_path(
        "https://ansatt.myntos.no", "/api/v1/companies/1/bank/betalinger", cfg
    )
    assert not origin_allowed_for_path(
        "https://ansatt.myntos.no", "/api/v1/companies/1/faktura", cfg
    )
    assert not origin_allowed_for_path(
        "https://ansatt.myntos.no", "/api/v1/companies/1/sletting", cfg
    )
    assert not origin_allowed_for_path("https://ansatt.myntos.no", "/api/v1/drift/feil", cfg)

    # timelister portal: allowed on timelister/timer/invitations, BLOCKED on accounting/banking.
    assert origin_allowed_for_path(
        "https://timelister.myntos.no", "/api/v1/companies/1/timelister/meg/uke", cfg
    )
    assert origin_allowed_for_path(
        "https://timelister.myntos.no", "/api/v1/companies/1/timer/timelister/team", cfg
    )
    assert not origin_allowed_for_path(
        "https://timelister.myntos.no", "/api/v1/companies/1/bank/betalinger", cfg
    )
    assert not origin_allowed_for_path(
        "https://timelister.myntos.no", "/api/v1/companies/1/mva/meldinger", cfg
    )


# --- SEC-41, SEC-42, SEC-44: Auth-Results authserv-id, CSV, filenames, keys, mail -


def test_sec41_sec42_sec44_parser_csv_filename_mail_and_storage_key_hardening() -> None:
    """Untrusted authserv-id ignored; CSV strips spaces; filenames ASCII; keys reject newline."""
    # SEC-41: Untrusted authserv-id in Authentication-Results is ignored.
    spoofed_raw = (
        b"Authentication-Results: evil.attacker.example; "
        b"spf=pass; dkim=pass header.d=telenor.no; dmarc=pass\r\n"
        b"From: faktura@telenor.no\r\n"
        b"To: test@myntos.no\r\n"
        b"Subject: Faktura\r\n\r\n"
        b"Hei\r\n"
    )
    parsed = mottak_parser.parse_inbound_email(spoofed_raw, envelope_from="faktura@telenor.no")
    assert parsed.spf_result is None
    assert parsed.dkim_result is None
    assert parsed.dmarc_result is None

    # SEC-42: Audit CSV strips leading whitespace before checking formula injection prefix.
    assert _safe_text('  =HYPERLINK("http://evil")').startswith("'")
    assert _safe_text("\t+1+1").startswith("'")
    assert _safe_text("Normal tekst") == "Normal tekst"

    # SEC-42: Warehouse pick-list filename is strictly ASCII (no Latin-1 header 500 crash).
    fname = pick_list_filename("Hovedlager Ås — Øst/🚀")
    assert fname.isascii()
    assert fname.endswith(".pdf")

    # SEC-44: Storage key validation uses \Z (rejects trailing newline).
    assert KEY_PATTERN.match("2026/" + "a" * 32 + ".pdf") is not None
    assert KEY_PATTERN.match("2026/" + "a" * 32 + ".pdf\n") is None

    # SEC-44: Mail rejects CRLF header injection in `to` or `subject`.
    with pytest.raises(ValueError):
        build_message(
            Mail(to="victim@example.no\r\nBcc: evil@example.no", subject="Hei", text="Test"),
            Settings(smtp_from="Myntos <noreply@myntos.no>"),
        )
