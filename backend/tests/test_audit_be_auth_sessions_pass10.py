"""Pass 10 security & reliability regression tests for ``be-auth-sessions``.

Covers:
1. ``POST /api/v1/auth/bankid/link`` and ``POST /api/v1/auth/{provider}/link``
   releasing the ``User FOR UPDATE`` row lock and DB transaction acquired by
   ``totp_service.verify_second_factor`` BEFORE calling external OIDC
   ``client.authorization_url(...)`` HTTP I/O, even when TOTP is disabled.
2. Pre-DB NUL-byte (``\\x00``) / control-char / column-length guards on unhashed
   SQL lookups and inserts (``oidc_callback`` ``state``, ``passkeys``
   ``clientDataJSON.challenge`` + C1/Unicode line-break stripping on
   ``device_name``, ``idempotency`` request ``path``, and signup
   ``organization_name`` on ``/register`` and ``/provider-signup``).
3. OIDC ``email`` (strict RFC/``EmailStr`` parity) and ``full_name`` (C0/C1/DEL
   and Unicode line-break stripping + 255-char cap + BankID fallback) across
   Google, Microsoft, BankID, and Apple.
"""

from __future__ import annotations

import json
import secrets
from typing import Any, cast
from urllib.parse import quote

import pytest
import sqlalchemy as sa
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.v1 import auth as auth_api
from myntos.auth import idempotency
from myntos.auth.oidc import OidcError, OidcProfile
from myntos.auth.oidc import client as oidc_client_mod
from myntos.auth.oidc.apple import apple_profile, parse_apple_form_user
from myntos.auth.oidc.providers import bankid_profile, microsoft_profile
from myntos.auth.passkeys import b64url_encode
from myntos.db.session import get_session, has_active_tx_locks
from myntos.domain.identity.errors import IdempotencyNotSupportedError
from myntos.domain.identity.models import Organization, OrganizationMembership
from tests.conftest import PASSWORD, TEST_ORIGIN, register, write
from tests.test_auth_oidc import StubProvider
from tests.test_passkeys_oauth_mcp import _make_es256_attestation, _verify_email

# --- 1. OIDC link routes release User FOR UPDATE lock before external HTTP ---


@pytest.mark.parametrize(
    ("endpoint", "provider_code", "dep"),
    [
        ("/api/v1/auth/bankid/link", "bankid", auth_api._bankid_client),
        ("/api/v1/auth/google/link", "google", auth_api._client_for),
    ],
)
def test_oidc_link_releases_user_lock_and_db_tx_before_external_discovery_io(
    client: TestClient,
    endpoint: str,
    provider_code: str,
    dep: Any,
) -> None:
    """Link routes must release the DB tx & FOR UPDATE lock before authorization_url I/O."""
    register(client, email=f"link-lock-{provider_code}@example.no", full_name="Lock Test")

    active_sessions: list[AsyncSession] = []
    observed_tx_state: dict[str, bool] = {}

    app = cast(Any, client.app)
    orig_get_session = app.dependency_overrides.get(get_session, get_session)

    async def _tracking_get_session() -> Any:
        async for sess in orig_get_session():
            active_sessions.append(sess)
            yield sess

    class _CheckingProvider(StubProvider):
        async def authorization_url(
            self,
            *,
            state: str,
            nonce: str,
            code_challenge: str,
        ) -> str:
            sess = active_sessions[-1]
            observed_tx_state["in_transaction"] = sess.in_transaction()
            observed_tx_state["has_active_tx_locks"] = has_active_tx_locks(sess)
            return await super().authorization_url(
                state=state,
                nonce=nonce,
                code_challenge=code_challenge,
            )

    stub = _CheckingProvider(code=provider_code)
    stub.asserts_email = provider_code != "bankid"
    prev_dep = app.dependency_overrides.get(dep)
    prev_sess = app.dependency_overrides.get(get_session)
    app.dependency_overrides[get_session] = _tracking_get_session
    app.dependency_overrides[dep] = lambda: stub
    try:
        res = write(
            client,
            "POST",
            endpoint,
            json={"password": PASSWORD, "redirect_to": "/konto/"},
        )
        assert res.status_code == 200, res.text
        assert observed_tx_state == {
            "in_transaction": False,
            "has_active_tx_locks": False,
        }
    finally:
        if prev_dep is None:
            app.dependency_overrides.pop(dep, None)
        else:
            app.dependency_overrides[dep] = prev_dep
        if prev_sess is None:
            app.dependency_overrides.pop(get_session, None)
        else:
            app.dependency_overrides[get_session] = prev_sess


# --- 2. Pre-DB NUL-byte / control-char guards on SQL WHERE & INSERT paths -----


def _record_nul_sql_params() -> tuple[list[tuple[str, Any]], Any]:
    """Attach a SQLAlchemy listener on the test async engine catching any NUL param."""
    seen_nul: list[tuple[str, Any]] = []

    def _before_cursor_execute(
        _conn: Any,
        _cursor: Any,
        statement: str,
        parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        values: list[Any]
        if isinstance(parameters, dict):
            values = list(parameters.values())
        elif isinstance(parameters, (list, tuple)):
            values = list(parameters)
        else:
            values = [parameters]
        for val in values:
            if isinstance(val, str) and "\x00" in val:
                seen_nul.append((statement, val))

    event.listen(sa.engine.Engine, "before_cursor_execute", _before_cursor_execute)
    return seen_nul, _before_cursor_execute


def test_oidc_callbacks_reject_nul_and_overlong_state_without_querying_db(
    client: TestClient,
) -> None:
    """Crafted OAuth callback states with NUL bytes or > 64 chars must never hit SQL."""
    app = cast(Any, client.app)
    google_stub = StubProvider(code="google")
    apple_stub = StubProvider(code="apple")
    prev_prov = app.dependency_overrides.get(auth_api._client_for)
    prev_apple = app.dependency_overrides.get(auth_api._apple_web_client)
    app.dependency_overrides[auth_api._client_for] = lambda: google_stub
    app.dependency_overrides[auth_api._apple_web_client] = lambda: apple_stub
    seen_nul, listener = _record_nul_sql_params()
    try:
        for bad_state in ("bad\x00state", "bad\x85state", "s" * 65):
            encoded_state = quote(bad_state, safe="")
            r1 = client.get(
                f"/api/v1/auth/google/callback?state={encoded_state}&code=xyz",
                follow_redirects=False,
            )
            assert r1.status_code == 303
            assert "error=innlogging_utlopt" in r1.headers["location"]

            r2 = client.get(
                f"/api/v1/auth/google/callback?state={encoded_state}&error=access_denied",
                follow_redirects=False,
            )
            assert r2.status_code == 303
            assert "error=innlogging_avbrutt" in r2.headers["location"]

            r3 = client.post(
                "/api/v1/auth/apple/callback",
                data={"state": bad_state, "code": "xyz"},
                follow_redirects=False,
            )
            assert r3.status_code == 303
            assert "error=innlogging_utlopt" in r3.headers["location"]

        assert seen_nul == []
    finally:
        event.remove(sa.engine.Engine, "before_cursor_execute", listener)
        if prev_prov is None:
            app.dependency_overrides.pop(auth_api._client_for, None)
        else:
            app.dependency_overrides[auth_api._client_for] = prev_prov
        if prev_apple is None:
            app.dependency_overrides.pop(auth_api._apple_web_client, None)
        else:
            app.dependency_overrides[auth_api._apple_web_client] = prev_apple


def test_passkey_challenges_reject_nul_control_and_overlong_before_sql_and_clean_device_name(
    client: TestClient,
) -> None:
    """Passkey login/register must reject NUL/control/overlong challenges before SQL."""
    register(client, email="pk-nul@example.no", full_name="Passkey Nul")
    _verify_email(client, email="pk-nul@example.no")
    seen_nul, listener = _record_nul_sql_params()
    try:
        for bad_challenge in ("bad\x00chal", "bad\x85chal", "c" * 129):
            login_cd = b64url_encode(
                json.dumps(
                    {
                        "type": "webauthn.get",
                        "challenge": bad_challenge,
                        "origin": TEST_ORIGIN,
                    }
                ).encode("utf-8")
            )
            r_login = client.post(
                "/api/v1/auth/passkeys/login/finish",
                json={
                    "credential_id": b64url_encode(b"fake-cred-id"),
                    "client_data_json": login_cd,
                    "authenticator_data": b64url_encode(b"\x00" * 37),
                    "signature": b64url_encode(b"\x01" * 64),
                },
                headers={"Origin": TEST_ORIGIN},
            )
            assert r_login.status_code == 400, r_login.text
            assert r_login.json()["code"] == "passkey_challenge"

            reg_cd = b64url_encode(
                json.dumps(
                    {
                        "type": "webauthn.create",
                        "challenge": bad_challenge,
                        "origin": TEST_ORIGIN,
                    }
                ).encode("utf-8")
            )
            r_reg = write(
                client,
                "POST",
                "/api/v1/account/passkeys/register/finish",
                json={
                    "credential_id": b64url_encode(b"fake-cred-id"),
                    "client_data_json": reg_cd,
                    "attestation_object": b64url_encode(b"\xa0"),
                    "device_name": "My Key",
                },
            )
            assert r_reg.status_code == 400, r_reg.text
            assert r_reg.json()["code"] == "passkey_challenge"

        # Real registration with C1 and Unicode line breaks in device_name strips them cleanly.
        begin = write(
            client,
            "POST",
            "/api/v1/account/passkeys/register/begin",
            json={"password": PASSWORD},
        )
        assert begin.status_code == 200, begin.text
        opts = begin.json()
        priv = ec.generate_private_key(ec.SECP256R1())
        cred_id = secrets.token_bytes(24)
        att_obj = _make_es256_attestation(
            private_key=priv, rp_id=opts["rp"]["id"], credential_id=cred_id, sign_count=0
        )
        cd = json.dumps(
            {"type": "webauthn.create", "challenge": opts["challenge"], "origin": TEST_ORIGIN}
        ).encode("utf-8")
        fin = write(
            client,
            "POST",
            "/api/v1/account/passkeys/register/finish",
            json={
                "credential_id": b64url_encode(cred_id),
                "client_data_json": b64url_encode(cd),
                "attestation_object": b64url_encode(att_obj),
                "device_name": "MacBook\x00Pro\x85\u2028\x9b[31mTest",
            },
        )
        assert fin.status_code == 201, fin.text
        assert fin.json()["device_name"] == "MacBook Pro [31mTest"
        assert seen_nul == []
    finally:
        event.remove(sa.engine.Engine, "before_cursor_execute", listener)


@pytest.mark.asyncio
async def test_idempotency_claim_rejects_control_char_paths_before_sql() -> None:
    """Paths carrying NUL or control characters fail cleanly without querying idempotency_record."""
    for bad_path in ("/api/v1/companies/1/parties/\x00", "/api/v1/companies/1/parties/\x85"):
        scope = {
            "type": "http",
            "method": "POST",
            "path": bad_path,
            "query_string": b"",
            "headers": [(b"idempotency-key", b"pass10-nul-path-key")],
        }

        async def _receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"{}", "more_body": False}

        req = Request(scope, _receive)
        with pytest.raises(IdempotencyNotSupportedError):
            await idempotency.claim_or_replay(req, actor_key="user:1", company_scope=1)


def test_register_and_provider_signup_sanitize_control_chars_in_organization_name(
    client: TestClient,
    database_url: str,
) -> None:
    """Optional signup organization_name must strip NUL/C1/line-break chars before DB INSERT."""
    seen_nul, listener = _record_nul_sql_params()
    try:
        # 1. Password signup with NUL, C1, and Unicode line breaks in organization_name.
        r1 = client.post(
            "/api/v1/auth/register",
            json={
                "email": "org-clean@example.no",
                "password": PASSWORD,
                "full_name": "Kari Nordmann",
                "organization_name": "Nord\x00Vind\r\nAS\x85\u2028Hold",
            },
        )
        assert r1.status_code == 201, r1.text
        user1_id = int(r1.json()["user"]["id"])

        # 2. Password signup with control-chars-only organization_name falls back to placeholder.
        r2 = client.post(
            "/api/v1/auth/register",
            json={
                "email": "org-only-ctrl@example.no",
                "password": PASSWORD,
                "full_name": "Ola Nordmann",
                "organization_name": "\x00\x01\x85\u2028",
            },
        )
        assert r2.status_code == 201, r2.text
        user2_id = int(r2.json()["user"]["id"])

        # 3. BankID provider-signup completion with NUL/control chars in organization_name.
        bankid_stub = StubProvider(code="bankid")
        bankid_stub.asserts_email = False
        bankid_stub.profile = OidcProfile(
            subject="bankid-org-clean-1",
            email=None,
            email_verified=False,
            full_name="Per Hansen",
        )
        app = cast(Any, client.app)
        prev_prov = app.dependency_overrides.get(auth_api._client_for)
        app.dependency_overrides[auth_api._client_for] = lambda: bankid_stub
        try:
            start = client.get(
                "/api/v1/auth/bankid/start?intent=signup",
                follow_redirects=False,
            )
            assert start.status_code == 303
            state = start.headers["location"].split("state=", 1)[1].split("&", 1)[0]
            cb = client.get(
                f"/api/v1/auth/bankid/callback?state={state}&code=ok",
                follow_redirects=False,
            )
            assert cb.status_code == 303
            signup_token = cb.headers["location"].split("#token=", 1)[1]
            fin = client.post(
                "/api/v1/auth/provider-signup",
                json={
                    "token": signup_token,
                    "email": "bankid-org-clean@example.no",
                    "organization_name": "Bank\x00Org\u2029AS",
                },
            )
            assert fin.status_code == 201, fin.text
            user3_id = int(fin.json()["user"]["id"])
        finally:
            if prev_prov is None:
                app.dependency_overrides.pop(auth_api._client_for, None)
            else:
                app.dependency_overrides[auth_api._client_for] = prev_prov

        assert seen_nul == []

        sync_engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
        try:
            with sync_engine.connect() as conn:
                org1 = conn.execute(
                    select(Organization.name)
                    .join(OrganizationMembership)
                    .where(OrganizationMembership.user_id == user1_id)
                ).scalar_one()
                org2 = conn.execute(
                    select(Organization.name)
                    .join(OrganizationMembership)
                    .where(OrganizationMembership.user_id == user2_id)
                ).scalar_one()
                org3 = conn.execute(
                    select(Organization.name)
                    .join(OrganizationMembership)
                    .where(OrganizationMembership.user_id == user3_id)
                ).scalar_one()
                assert org1 == "Nord Vind AS Hold"
                assert org2 == "Ola Nordmann (privat)"
                assert org3 == "Bank Org AS"
        finally:
            sync_engine.dispose()
    finally:
        event.remove(sa.engine.Engine, "before_cursor_execute", listener)


# --- 3. OIDC email (RFC / EmailStr parity) & full_name sanitization -----------


@pytest.mark.parametrize(
    "bad_email",
    [
        "foo<bar>@example.no",
        "a,b@example.no",
        "user@bad_domain.no",
        "user@-example.no",
        "user@example-.no",
        "user@ex!ample.no",
        "user@example.no;bcc:x",
        "user@example.test",
        "user@firma.local",
        "user@released.invalid",
    ],
)
def test_oidc_email_validation_matches_rfc_emailstr_across_all_providers(bad_email: str) -> None:
    """Multi-tenant OIDC claims must reject addresses that violate Myntos's EmailStr validator."""
    assert oidc_client_mod.clean_oidc_email(bad_email) is None
    with pytest.raises(OidcError):
        oidc_client_mod.default_profile({"sub": "sub-1", "email": bad_email})
    with pytest.raises(OidcError):
        microsoft_profile({"sub": "sub-1", "email": bad_email})
    apple = apple_profile({"sub": "apple-1", "email": bad_email, "email_verified": True})
    assert apple.email is None
    assert apple.email_verified is False


def test_oidc_email_accepts_valid_international_and_plus_addresses() -> None:
    for good in ("kari@example.no", "kari+regnskap@firma.co.uk", "øystein@sør.no"):
        assert oidc_client_mod.clean_oidc_email(f"  {good}  ") == good


def test_oidc_full_name_sanitization_parity_across_google_microsoft_bankid_apple() -> None:
    """All four OIDC providers strip C0/C1/DEL & Unicode line breaks and cap at 255 chars."""
    dirty_name = "Kari\x00\x01Nordmann\x85\u2028\x9b[1m" + ("x" * 300)

    g = oidc_client_mod.default_profile(
        {"sub": "g-1", "email": "kari@example.no", "email_verified": True, "name": dirty_name}
    )
    m = microsoft_profile(
        {"sub": "m-1", "email": "kari@example.no", "xms_edov": True, "name": dirty_name}
    )
    b = bankid_profile({"sub": "b-1", "name": dirty_name})
    a_name = parse_apple_form_user(json.dumps({"name": {"firstName": dirty_name, "lastName": ""}}))

    for cleaned in (g.full_name, m.full_name, b.full_name, a_name):
        assert cleaned is not None
        assert len(cleaned) == 255
        assert cleaned.startswith("Kari Nordmann [1m")
        assert "\x00" not in cleaned
        assert "\x85" not in cleaned
        assert "\u2028" not in cleaned
        assert "\x9b" not in cleaned

    # Control-char-only name collapses to None for Google/Microsoft, falls back
    # to given_name/family_name for BankID, and raises OidcError if BankID has no clean name.
    assert (
        oidc_client_mod.default_profile(
            {"sub": "g-2", "email": "kari@example.no", "name": "\x00\x85\u2028"}
        ).full_name
        is None
    )
    assert (
        microsoft_profile(
            {"sub": "m-2", "email": "kari@example.no", "name": "\x00\x85\u2028"}
        ).full_name
        is None
    )
    b_fallback = bankid_profile(
        {
            "sub": "b-2",
            "name": "\x00\x01\x85",
            "given_name": "Kari\u2028",
            "family_name": "Nordmann\x00",
        }
    )
    assert b_fallback.full_name == "Kari Nordmann"
    with pytest.raises(OidcError, match="carries no name"):
        bankid_profile({"sub": "b-3", "name": "\x00\x01\x85\u2028"})
