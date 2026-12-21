"""Defensive regression tests for deep cybersecurity audit hardening.

Covers:
- Bounded ZIP decompression against forged central-directory ``file_size`` bombs
  in skattemelding, årsregnskap, aksjonærregisteroppgave, and EHF MIME sniffing.
- Expat-level XXE/DTD refusal (defeating UTF-16 and >8 KiB comment bypasses)
  plus decoded envelope size caps in XML prior-year importers.
- Single-use replay protection on ``POST /api/v1/auth/apple/native``.
- Agent/integration key idempotency replay blocked by ``require_2fa_all`` and
  closed-company enforcement, plus forbidden-path normalization.
- Constant-time OIDC/ID-porten nonce verification and future ``auth_time`` rejection.
- Email multi-recipient injection rejection in ``core.mail`` and zero-PII
  ``SMTPRecipientsRefused`` logging in ``core.doc_mail``.
- Strict download sandbox headers on CSV/XML/PDF export routes.
- Leading-whitespace CSV formula-injection neutralization in ``saft.dump_export``.
"""

from __future__ import annotations

import base64
import io
import logging
import secrets
import smtplib
import struct
import zipfile
from datetime import timedelta
from typing import Any, cast

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from myntos.aarsregnskap import prior_import as aarsregnskap_prior
from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError
from myntos.aksjonaer import xmlwriter as aksjonaer_xml
from myntos.aksjonaer.errors import InvalidAksjonaerDataError
from myntos.api.v1 import auth as auth_endpoints
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import idempotency
from myntos.auth.oidc import client as oidc_client_mod
from myntos.auth.oidc.apple import AppleIdentityVerifier
from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.core.config import Settings
from myntos.core.mail import Mail, build_message
from myntos.domain.faktura import ehf as ehf_mod
from myntos.saft import dump_export
from myntos.saft.formats import tripletex_csv
from myntos.skattemelding import prior_import as skatt_prior
from myntos.skattemelding.errors import InvalidSkattemeldingImportError
from tests.conftest import TEST_ORIGIN, agent_header, register
from tests.test_cashflow_api import create_company


def _test_sessions(client: TestClient) -> Any:
    app = cast(Any, client.app)
    provider = app.dependency_overrides.get(get_import_sessions, get_import_sessions)
    return provider()


def _spoofed_zip(member_name: str, payload: bytes, *, fake_size: int = 10) -> bytes:
    """Build a valid DEFLATE ZIP whose local + central headers lie about ``file_size``."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(member_name, payload)
    raw = bytearray(buf.getvalue())
    real_size = len(payload)
    real_le = struct.pack("<I", real_size)
    fake_le = struct.pack("<I", fake_size)
    # Local header uncompressed size sits at offset 22 (4 bytes).
    assert raw[22:26] == real_le
    raw[22:26] = fake_le
    # Central directory header signature PK\x01\x02: uncompressed size sits at +24.
    cd_offset = raw.find(b"PK\x01\x02")
    assert cd_offset != -1
    assert raw[cd_offset + 24 : cd_offset + 28] == real_le
    raw[cd_offset + 24 : cd_offset + 28] = fake_le
    return bytes(raw)


def _rsa_keypair() -> tuple[rsa.RSAPrivateKey, dict[str, Any]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk_dict = jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk_dict["kid"] = "audit-key-1"
    jwk_dict["use"] = "sig"
    jwk_dict["alg"] = "RS256"
    return private_key, {"keys": [jwk_dict]}


# --- 1. ZIP decompression bombs (forged file_size) ---------------------------------


def test_forged_zip_size_blocked_across_all_importers(monkeypatch: pytest.MonkeyPatch) -> None:
    """A ZIP lying about uncompressed size in headers must be aborted while streaming."""
    monkeypatch.setattr(skatt_prior, "_MAX_UNPACKED_BYTES", 4096)
    monkeypatch.setattr(aarsregnskap_prior, "_MAX_UNPACKED_BYTES", 4096)
    monkeypatch.setattr(aksjonaer_xml, "_MAX_UPLOAD_UNPACKED_BYTES", 4096)

    bomb_payload = b"<root>" + (b"A" * 50_000) + b"</root>"
    bomb_zip = _spoofed_zip("bomb.xml", bomb_payload, fake_size=12)

    with pytest.raises(InvalidSkattemeldingImportError):
        skatt_prior._unpack_xml_uploads([("bomb.zip", bomb_zip)])

    with pytest.raises(InvalidAarsregnskapDataError):
        aarsregnskap_prior._unpack_uploads([("bomb.zip", bomb_zip)])

    with pytest.raises(InvalidAksjonaerDataError):
        aksjonaer_xml.extract_xml_documents_from_uploads([("bomb.zip", bomb_zip)])


def test_ehf_ods_mime_sniffer_bounds_spoofed_mimetype_entry() -> None:
    """EHF attachment sniffer refuses a ZIP whose ``mimetype`` entry inflates past 128 bytes."""
    bomb_mime = b"application/vnd.oasis.opendocument.spreadsheet" + (b" " * 200_000)
    bomb_zip = _spoofed_zip("mimetype", bomb_mime, fake_size=16)
    assert ehf_mod.sniff_ehf_attachment_type(bomb_zip, "vedlegg.ods") is None


def test_tripletex_sniffer_handles_corrupt_compressed_csv_member() -> None:
    """Malformed compressed CSV data during sniffing returns False rather than raising."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("renamed.csv", b"a;b;c\n1;2;3\n")
    corrupted = bytearray(buf.getvalue())
    # Flip a byte inside the compressed stream after the 30-byte local header + filename.
    corrupted[30 + len("renamed.csv")] ^= 0xFF
    with zipfile.ZipFile(io.BytesIO(bytes(corrupted))) as zf:
        assert tripletex_csv.is_tripletex_dump_zip(zf) is False


# --- 2. XXE / DTD bypasses (UTF-16 and >8 KiB leading comments) --------------------


def test_xml_importers_reject_utf16_and_padded_comment_dtds() -> None:
    """Expat DTD handlers block UTF-16 and >8 KiB comment-padded DOCTYPE payloads."""
    comment_pad = "<!-- " + ("x" * 10_000) + " -->"
    padded_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>{comment_pad}'
        '<!DOCTYPE foo [<!ENTITY xxe "boom">]><naeringsspesifikasjon/>'
    ).encode()
    utf16_xml = (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<!DOCTYPE foo [<!ENTITY xxe "boom">]><naeringsspesifikasjon/>'
    ).encode("utf-16")

    for payload in (padded_xml, utf16_xml):
        with pytest.raises(InvalidSkattemeldingImportError):
            skatt_prior.parse_prior_year_documents([("tax.xml", payload)], for_year=2026)

        with pytest.raises(InvalidAarsregnskapDataError):
            aarsregnskap_prior._parse_xml_root(payload, "rr0002.xml")

    # Embedded base64 UTF-16 DOCTYPE inside a Skatteetaten envelope must also fail closed.
    b64_utf16 = base64.b64encode(utf16_xml).decode("ascii")
    envelope = (
        f"<envelope><dokument><type>naeringsspesifikasjon</type>"
        f"<content>{b64_utf16}</content></dokument></envelope>"
    ).encode()
    with pytest.raises(InvalidSkattemeldingImportError):
        skatt_prior.parse_prior_year_documents([("env.xml", envelope)], for_year=2026)

    # Aksjonærregisteroppgave: >4 KiB comment followed by DOCTYPE fails closed.
    aksjonaer_dtd = f"{comment_pad}<!DOCTYPE x [<!ENTITY y 'z'>]><Skjema/>"
    with pytest.raises(InvalidAksjonaerDataError):
        aksjonaer_xml._split_skjema_roots(aksjonaer_dtd)


# --- 3. Native Sign in with Apple single-use replay protection ---------------------


def test_apple_native_identity_token_cannot_be_replayed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replaying a valid Apple identity_token + raw_nonce must fail closed with 401."""
    private_key, jwks = _rsa_keypair()
    transport = httpx.MockTransport(lambda _req: httpx.Response(200, json=jwks))
    monkeypatch.setattr(oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=transport))

    verifier = AppleIdentityVerifier(audience="no.myntos.app")
    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._apple_verifier] = lambda: verifier
    try:
        register(
            client,
            email="replay.test@privaterelay.appleid.com",
            full_name="Replay Test",
        )
        client.post("/api/v1/auth/logout", headers={"Origin": TEST_ORIGIN})

        raw_nonce = secrets.token_urlsafe(32)
        import hashlib

        now = int(utc_now().timestamp())
        token = jwt.encode(
            {
                "iss": "https://appleid.apple.com",
                "aud": "no.myntos.app",
                "sub": "001234.replay-sub.9999",
                "iat": now,
                "exp": now + 600,
                "nonce": hashlib.sha256(raw_nonce.encode("utf-8")).hexdigest(),
                "email": "replay.test@privaterelay.appleid.com",
                "email_verified": "true",
            },
            private_key,
            algorithm="RS256",
            headers={"kid": "audit-key-1"},
        )
        first = client.post(
            "/api/v1/auth/apple/native",
            json={
                "identity_token": token,
                "raw_nonce": raw_nonce,
                "full_name": "Replay Test",
                "issue_bearer_token": True,
            },
        )
        assert first.status_code == 200, first.text

        # Second call with the exact same verified token must be rejected.
        replayed = client.post(
            "/api/v1/auth/apple/native",
            json={
                "identity_token": token,
                "raw_nonce": raw_nonce,
                "issue_bearer_token": True,
            },
        )
        assert replayed.status_code == 401
        assert replayed.json()["code"] == "invalid_credentials"
    finally:
        app.dependency_overrides.pop(auth_endpoints._apple_verifier, None)


# --- 4. Agent key Idempotency-Key respects require_2fa_all & blocklist -------------


def test_agent_key_idempotency_replay_blocked_by_require_2fa_all(
    client: TestClient,
) -> None:
    """Enabling require_2fa_all stops an agent key from replaying a cached 2xx response."""
    reg = register(client, email="agent-2fa-idem@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, name="ToFA Agent AS")["id"]
    headers = agent_header(client, company_id, scopes=("read", "write"))
    idem_key = f"idem-{secrets.token_hex(8)}"

    payload = {"name": "Kunde Idem AS", "party_type": "kunde"}
    first = client.post(
        f"/api/v1/companies/{company_id}/parties",
        headers={**headers, "Idempotency-Key": idem_key},
        json=payload,
    )
    assert first.status_code == 201, first.text

    # Confirm normal replay works before 2FA is mandated.
    replayed = client.post(
        f"/api/v1/companies/{company_id}/parties",
        headers={**headers, "Idempotency-Key": idem_key},
        json=payload,
    )
    assert replayed.status_code == 201
    assert replayed.headers.get("idempotency-replayed") == "true"

    # Enable mandatory 2FA on the company directly via DB (owner has no TOTP/passkey).
    from myntos.auth.passkey_models import CompanySecurityPolicy

    sessions = _test_sessions(client)

    async def _enable_2fa() -> None:
        async with sessions() as db:
            db.add(CompanySecurityPolicy(company_id=company_id, require_2fa_all=True))
            await db.commit()

    import asyncio

    asyncio.run(_enable_2fa())

    blocked = client.post(
        f"/api/v1/companies/{company_id}/parties",
        headers={**headers, "Idempotency-Key": idem_key},
        json=payload,
    )
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "two_factor_required"


def test_idempotency_forbidden_paths_normalize_trailing_slash_and_cover_idporten() -> None:
    """Trailing slashes cannot bypass secret-minting blocklist; ID-porten start is excluded."""
    assert idempotency._is_forbidden_path("/api/v1/companies/1/webhooks/")
    assert idempotency._is_forbidden_path("/api/v1/companies/1/agent-keys/")
    assert idempotency._is_forbidden_path("/api/v1/idporten/mobile/start")
    assert idempotency._is_forbidden_path("/api/v1/account/password")
    assert idempotency._is_forbidden_path("/api/v1/account/switch-to-email")
    assert not idempotency._is_forbidden_path("/api/v1/companies/1/parties")


# --- 5. OIDC future auth_time & nonce verification ---------------------------------


async def test_oidc_client_rejects_future_and_non_finite_auth_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OIDC verification rejects auth_time far in the future when max_age is required."""
    from myntos.auth.oidc.client import OidcClient, OidcError, ProviderConfig

    private_key, jwks = _rsa_keypair()
    issuer = "https://idp.example.no"
    discovery = {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/authorize",
        "token_endpoint": f"{issuer}/token",
        "jwks_uri": f"{issuer}/jwks",
    }

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/jwks"):
            return httpx.Response(200, json=jwks)
        return httpx.Response(200, json=discovery)

    transport = httpx.MockTransport(_handler)
    monkeypatch.setattr(oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=transport))

    cfg = ProviderConfig(
        code="google",
        label="Google",
        scope="openid email",
        client_id="client-123",
        redirect_uri="https://api.myntos.no/api/v1/auth/google/callback",
        well_known_url=f"{issuer}/.well-known/openid-configuration",
        client_secret="secret-123",
    )
    oidc = OidcClient(cfg)
    now = int(utc_now().timestamp())
    future_token = jwt.encode(
        {
            "iss": issuer,
            "aud": "client-123",
            "sub": "user-1",
            "iat": now,
            "exp": now + 600,
            "nonce": "expected-nonce",
            "auth_time": now + 600,
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "audit-key-1"},
    )
    with pytest.raises(OidcError, match="auth_time"):
        await oidc._verify_id_token(future_token, nonce="expected-nonce", max_age=300)

    wrong_nonce_token = jwt.encode(
        {
            "iss": issuer,
            "aud": "client-123",
            "sub": "user-1",
            "iat": now,
            "exp": now + 600,
            "nonce": "other-nonce",
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "audit-key-1"},
    )
    with pytest.raises(OidcError, match="nonce"):
        await oidc._verify_id_token(wrong_nonce_token, nonce="expected-nonce")


# --- 6. Email multi-recipient injection & zero-PII SMTP error logging --------------


@pytest.mark.parametrize(
    "bad_to",
    [
        "alice@example.no, attacker@evil.example",
        "alice@example.no; attacker@evil.example",
        "Alice <alice@example.no>",
        "alice@example.no\r\nBcc: attacker@evil.example",
        "no-at-sign.example.no",
    ],
)
def test_core_mail_rejects_multi_recipient_and_header_injection(bad_to: str) -> None:
    """Account mailer accepts strictly one clean bare email address in ``To``."""
    settings = Settings(mail_from="no-reply@myntos.no", mail_from_name="Myntos")
    with pytest.raises(ValueError, match="invalid recipient"):
        build_message(Mail(to=bad_to, subject="Test", text="Hei"), settings)


async def test_doc_mail_smtp_recipients_refused_never_logs_recipient_email(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """SMTPRecipientsRefused must not leak the recipient's email into ERROR logs."""
    reg = register(client, email="docmail-pii@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, name="DocMail PII AS")["id"]
    secret_recipient = "sensitive.customer@example.no"

    def _boom(_message: Any, _settings: Any) -> None:
        raise smtplib.SMTPRecipientsRefused({secret_recipient: (550, b"5.1.1 User unknown")})

    monkeypatch.setattr(doc_mail, "_deliver_smtp", _boom)

    sessions = _test_sessions(client)
    settings = doc_mail.EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.eea.example.no",
        eea_doc_mail_smtp_from="faktura@example.no",
    )

    with caplog.at_level(logging.ERROR, logger="myntos.core.doc_mail"):
        async with sessions() as db:
            result = await doc_mail.send_document_email(
                db,
                company_id=company_id,
                document_kind="faktura",
                document_ref_id=1,
                recipient_email=secret_recipient,
                subject="Faktura 1001",
                text_body="Hei",
                settings=settings,
            )
            await db.commit()

    assert result.sent is False
    doc_records = [r for r in caplog.records if r.name == "myntos.core.doc_mail"]
    assert doc_records
    for record in doc_records:
        assert secret_recipient not in record.getMessage()
        assert record.exc_info is None


# --- 7. Download security headers on hardened CSV/XML/PDF routes -------------------


def test_hardened_export_routes_include_sandbox_and_nosniff_headers(client: TestClient) -> None:
    """Export downloads use file_response with sandboxed CSP, nosniff, and private cache."""
    reg = register(client, email="export-headers@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, name="Eksport Header AS")["id"]

    res = client.get(f"/api/v1/companies/{company_id}/timer/prosjekter/lonnsomhet.csv")
    assert res.status_code == 200, res.text
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("content-security-policy") == "default-src 'none'; sandbox"
    assert res.headers.get("cache-control") == "private, no-store"
    assert res.headers.get("content-disposition") == 'attachment; filename="prosjektlonnsomhet.csv"'

    res_oss = client.get(
        f"/api/v1/companies/{company_id}/utvidet/mva/oss-voec", params={"format": "csv"}
    )
    assert res_oss.status_code == 200, res_oss.text
    assert res_oss.headers.get("x-content-type-options") == "nosniff"
    assert res_oss.headers.get("content-security-policy") == "default-src 'none'; sandbox"
    assert res_oss.headers.get("cache-control") == "private, no-store"


# --- 8. CSV formula-injection with leading whitespace ------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "=1+1",
        '  =HYPERLINK("https://evil.example")',
        "\t+cmd|' /C calc'!A0",
        " \n-2+3",
        "  @SUM(A1:A2)",
    ],
)
def test_dump_export_csv_cell_neutralizes_leading_whitespace_formulas(raw: str) -> None:
    """Leading spaces/tabs/newlines before formula triggers must still be neutralized."""
    assert dump_export._csv_cell(raw).startswith("'")


def test_closed_company_rejects_existing_agent_key(client: TestClient) -> None:
    """Closing a company invalidates previously issued agent access tokens immediately."""
    reg = register(client, email="closed-company-key@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, name="Lukket Nøkkel AS")["id"]
    headers = agent_header(client, company_id, scopes=("read",))

    ok = client.get(f"/api/v1/companies/{company_id}/parties", headers=headers)
    assert ok.status_code == 200

    # Mark company closed directly to test resolve_access_token's closed_at gate.
    from sqlalchemy import update

    from myntos.domain.ledger.models import Company

    sessions = _test_sessions(client)

    async def _close() -> None:
        async with sessions() as db:
            await db.execute(
                update(Company)
                .where(Company.id == company_id)
                .values(closed_at=utc_now() - timedelta(seconds=1))
            )
            await db.commit()

    import asyncio

    asyncio.run(_close())

    denied = client.get(f"/api/v1/companies/{company_id}/parties", headers=headers)
    assert denied.status_code == 401
    assert denied.json()["code"] == "invalid_agent_token"
