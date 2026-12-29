"""Pass 5 deep-audit regression tests for ``be-auth-sessions``.

Covers:
1. Rejected OIDC callbacks (``IdentityError`` / ``ValueError`` caught and
   converted to 303 ``RedirectResponse``) roll back post-claim DB mutations so
   a refused callback can never commit a newly linked ``UserIdentity``,
   reclamation side effects, or ``last_login_at`` updates onto a soft-deleted
   account while still keeping the single-use ``OAuthLoginAttempt`` consumed.
"""

from __future__ import annotations

from typing import Any, cast
from urllib.parse import parse_qs, urlparse

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from myntos.api.v1 import auth as auth_endpoints
from myntos.auth.oidc import OidcClient, OidcProfile
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.identity.models import IdentityProvider
from tests.conftest import PASSWORD, TEST_ORIGIN, register
from tests.test_auth_bankid import (
    KARI_BANKID,
    StubBroker,
    _link,
    broker,  # noqa: F401 - pytest fixture
    keys,  # noqa: F401 - pytest fixture
)
from tests.test_mobile_oauth import StubMobileProvider


def test_oidc_callback_rolls_back_mutations_on_soft_deleted_unverified_user(
    client: TestClient,
    database_url: str,
) -> None:
    """Refused OIDC login on a soft-deleted user must not commit UserIdentity or reclamation."""
    stub = StubMobileProvider(code="google")
    stub.profile = OidcProfile(
        subject="google-softdel-rollback-sub",
        email="softdel-rollback@example.no",
        email_verified=True,
        full_name="Soft Del Rollback",
    )
    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._client_for] = lambda: cast(OidcClient, stub)
    try:
        reg = register(
            client,
            email="softdel-rollback@example.no",
            password=PASSWORD,
            full_name="Soft Del Rollback",
        )
        user_id = int(reg["user"]["id"])

        anon = TestClient(client.app, base_url=TEST_ORIGIN)
        start_res = anon.get("/api/v1/auth/google/start", follow_redirects=False)
        assert start_res.status_code == 303
        state = parse_qs(urlparse(start_res.headers["location"]).query)["state"][0]

        engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
        try:
            with engine.begin() as conn:
                conn.execute(
                    sa.text(
                        "UPDATE app_user SET deleted_at = :now, last_login_at = NULL "
                        "WHERE id = :uid"
                    ),
                    {"now": utc_now(), "uid": user_id},
                )
                before = conn.execute(
                    sa.text(
                        "SELECT password_hash, email_verified_at, last_login_at "
                        "FROM app_user WHERE id = :uid"
                    ),
                    {"uid": user_id},
                ).one()
                assert before.password_hash is not None
                assert before.email_verified_at is None
                assert before.last_login_at is None

            cb_res = anon.get(
                "/api/v1/auth/google/callback",
                params={"code": "ok-code", "state": state},
                follow_redirects=False,
            )
            assert cb_res.status_code == 303
            assert parse_qs(urlparse(cb_res.headers["location"]).query).get("error") == [
                "account_disabled"
            ]
            session_cookie_name = get_settings().session_cookie_name
            assert not any(
                c.startswith(f"{session_cookie_name}=")
                for c in cb_res.headers.get_list("set-cookie")
            )

            with engine.connect() as conn:
                after = conn.execute(
                    sa.text(
                        "SELECT password_hash, email_verified_at, last_login_at "
                        "FROM app_user WHERE id = :uid"
                    ),
                    {"uid": user_id},
                ).one()
                identities = conn.execute(
                    sa.text("SELECT COUNT(*) FROM user_identity WHERE user_id = :uid"),
                    {"uid": user_id},
                ).scalar_one()
                attempt_consumed = conn.execute(
                    sa.text("SELECT consumed_at FROM oauth_login_attempt WHERE state = :state"),
                    {"state": state},
                ).scalar_one()

            # Zero partial mutations committed onto the soft-deleted user:
            assert identities == 0
            assert after.password_hash == before.password_hash
            assert after.email_verified_at is None
            assert after.last_login_at is None
            # Single-use OAuth state remains permanently consumed:
            assert attempt_consumed is not None
        finally:
            engine.dispose()
    finally:
        app.dependency_overrides.pop(auth_endpoints._client_for, None)


def test_oidc_callback_rolls_back_last_login_on_soft_deleted_bankid_user(
    client: TestClient,
    broker: StubBroker,  # noqa: F811
    database_url: str,
) -> None:
    """Refused BankID login on a soft-deleted account must not commit ``last_login_at`` updates."""
    reg = register(
        client,
        email="softdel-bankid@example.no",
        password=PASSWORD,
        full_name="Kari Softdel",
    )
    user_id = int(reg["user"]["id"])
    linked = _link(client, broker, KARI_BANKID)
    assert linked.status_code == 303
    assert "error=" not in linked.headers["location"]

    anon = TestClient(client.app, base_url=TEST_ORIGIN)
    start_res = anon.get("/api/v1/auth/bankid/start", follow_redirects=False)
    assert start_res.status_code == 303
    callback_params = broker.login(start_res.headers["location"], KARI_BANKID)
    state = callback_params["state"]
    code = callback_params["code"]

    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE app_user SET deleted_at = :now, last_login_at = NULL WHERE id = :uid"
                ),
                {"now": utc_now(), "uid": user_id},
            )
            conn.execute(
                sa.text(
                    "UPDATE user_identity SET last_login_at = NULL "
                    "WHERE user_id = :uid AND provider = :provider"
                ),
                {"uid": user_id, "provider": IdentityProvider.BANKID.value},
            )

        cb_res = anon.get(
            "/api/v1/auth/bankid/callback",
            params={"code": code, "state": state},
            follow_redirects=False,
        )
        assert cb_res.status_code == 303
        assert parse_qs(urlparse(cb_res.headers["location"]).query).get("error") == [
            "account_disabled"
        ]

        with engine.connect() as conn:
            user_last_login = conn.execute(
                sa.text("SELECT last_login_at FROM app_user WHERE id = :uid"),
                {"uid": user_id},
            ).scalar_one()
            id_last_login = conn.execute(
                sa.text(
                    "SELECT last_login_at FROM user_identity "
                    "WHERE user_id = :uid AND provider = :provider"
                ),
                {"uid": user_id, "provider": IdentityProvider.BANKID.value},
            ).scalar_one()
            attempt_consumed = conn.execute(
                sa.text("SELECT consumed_at FROM oauth_login_attempt WHERE state = :state"),
                {"state": state},
            ).scalar_one()

        assert user_last_login is None
        assert id_last_login is None
        assert attempt_consumed is not None
    finally:
        engine.dispose()


def test_oidc_callback_rolls_back_partial_writes_on_value_error(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ``ValueError`` after flushing in OIDC callback must roll back without losing state burn."""
    stub = StubMobileProvider(code="google")
    stub.profile = OidcProfile(
        subject="google-valerr-sub",
        email="valerr-oidc@example.no",
        email_verified=True,
        full_name="Val Err",
    )
    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._client_for] = lambda: cast(OidcClient, stub)
    try:
        reg = register(
            client,
            email="valerr-oidc@example.no",
            password=PASSWORD,
            full_name="Val Err",
        )
        user_id = int(reg["user"]["id"])

        anon = TestClient(client.app, base_url=TEST_ORIGIN)
        start_res = anon.get("/api/v1/auth/google/start", follow_redirects=False)
        assert start_res.status_code == 303
        state = parse_qs(urlparse(start_res.headers["location"]).query)["state"][0]

        # Simulate a failure after sign_in_with_provider already flushed a new
        # UserIdentity and reclamation changes (e.g. a downstream ValueError).
        from myntos.domain.identity import service as identity_service

        orig_sign_in = identity_service.sign_in_with_provider

        async def _flushing_then_raising(*args: Any, **kwargs: Any) -> Any:
            await orig_sign_in(*args, **kwargs)
            raise ValueError("simulated post-flush profile error")

        monkeypatch.setattr(identity_service, "sign_in_with_provider", _flushing_then_raising)

        cb_res = anon.get(
            "/api/v1/auth/google/callback",
            params={"code": "ok-code", "state": state},
            follow_redirects=False,
        )
        assert cb_res.status_code == 303
        assert parse_qs(urlparse(cb_res.headers["location"]).query).get("error") == [
            "innlogging_feilet"
        ]

        engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
        try:
            with engine.connect() as conn:
                identities = conn.execute(
                    sa.text("SELECT COUNT(*) FROM user_identity WHERE user_id = :uid"),
                    {"uid": user_id},
                ).scalar_one()
                verified_at = conn.execute(
                    sa.text("SELECT email_verified_at FROM app_user WHERE id = :uid"),
                    {"uid": user_id},
                ).scalar_one()
                attempt_consumed = conn.execute(
                    sa.text("SELECT consumed_at FROM oauth_login_attempt WHERE state = :state"),
                    {"state": state},
                ).scalar_one()
            assert identities == 0
            assert verified_at is None
            assert attempt_consumed is not None
        finally:
            engine.dispose()
    finally:
        app.dependency_overrides.pop(auth_endpoints._client_for, None)
