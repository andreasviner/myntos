"""Regression tests for be-core-infra pass 3 security and key-rotation audit."""

from __future__ import annotations

import logging
import re
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos import ext
from myntos.core import field_crypto, security
from myntos.core.config import Settings, get_settings
from myntos.main import create_app

pytestmark = pytest.mark.usefixtures("test_settings")

_PRIMARY_ORIGIN = "https://myntos.no"
_ANSATT_ORIGIN = "https://ansatt.myntos.no"
_TIMELISTER_ORIGIN = "https://timelister.myntos.no"


# --- 1. security.py: PortalScopedCorsMiddleware preflight method narrowing ----


def test_portal_cors_preflight_narrows_allow_methods_on_read_only_routes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET preflight on a read-only portal path must not advertise write methods."""
    monkeypatch.setenv("CORS_ORIGINS", f'["{_PRIMARY_ORIGIN}"]')
    monkeypatch.setenv("FRONTEND_BASE_URL", _PRIMARY_ORIGIN)
    monkeypatch.setenv("ANSATT_BASE_URL", _ANSATT_ORIGIN)
    monkeypatch.setenv("TIMELISTER_BASE_URL", _TIMELISTER_ORIGIN)
    get_settings.cache_clear()
    try:
        cors_client = TestClient(create_app())

        # Read-only portal endpoints: GET preflight must only advertise GET,
        # never POST/PUT/PATCH/DELETE.
        for portal, path in (
            (_ANSATT_ORIGIN, "/api/v1/companies"),
            (_TIMELISTER_ORIGIN, "/api/v1/companies"),
            (_TIMELISTER_ORIGIN, "/api/v1/companies/1/members"),
            (_TIMELISTER_ORIGIN, "/api/v1/companies/1/lonn/ansatte"),
            (_TIMELISTER_ORIGIN, "/api/v1/companies/1/timer/prosjekter"),
        ):
            res = cors_client.options(
                path,
                headers={
                    "Origin": portal,
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert res.status_code in (200, 204), f"{portal} {path}: {res.text}"
            assert res.headers.get("access-control-allow-origin") == portal
            advertised = {
                m.strip().upper()
                for m in (res.headers.get("access-control-allow-methods") or "").split(",")
                if m.strip()
            }
            assert advertised == {"GET"}, f"Unexpected methods for {portal} {path}: {advertised}"

        # Writable portal endpoint keeps write methods in preflight.
        writable_res = cors_client.options(
            "/api/v1/companies/1/ansatt/utlegg",
            headers={
                "Origin": _ANSATT_ORIGIN,
                "Access-Control-Request-Method": "POST",
            },
        )
        assert writable_res.status_code in (200, 204)
        writable_methods = {
            m.strip().upper()
            for m in (writable_res.headers.get("access-control-allow-methods") or "").split(",")
            if m.strip()
        }
        assert "POST" in writable_methods

        # Primary origin preflight on /api/v1/companies still advertises write methods.
        primary_res = cors_client.options(
            "/api/v1/companies",
            headers={
                "Origin": _PRIMARY_ORIGIN,
                "Access-Control-Request-Method": "GET",
            },
        )
        assert primary_res.status_code in (200, 204)
        primary_methods = {
            m.strip().upper()
            for m in (primary_res.headers.get("access-control-allow-methods") or "").split(",")
            if m.strip()
        }
        assert {"GET", "POST"}.issubset(primary_methods)
    finally:
        get_settings.cache_clear()


# --- 2. security.py: dot-segment / backslash traversal & small_bodies slash ---


@pytest.mark.parametrize(
    "traversal_path",
    [
        "/api/v1/auth/../account/erasure",
        "/api/v1/auth/./password",
        "/api/v1/auth/foo/../password",
        "/api/v1/companies/1/ansatt/../faktura",
        "/api/v1/companies/1/timelister/../bank/betalinger",
        "/api/v1/companies/1/timelister\\../faktura",
        "/api/v1/tilbakemeldinger/../drift/feil",
    ],
)
def test_origin_allowed_for_path_rejects_dot_segments_and_backslashes_for_portals(
    traversal_path: str,
) -> None:
    cfg = Settings(
        cors_origins=[_PRIMARY_ORIGIN],
        frontend_base_url=_PRIMARY_ORIGIN,
        ansatt_base_url=_ANSATT_ORIGIN,
        timelister_base_url=_TIMELISTER_ORIGIN,
    )
    for portal in (_ANSATT_ORIGIN, _TIMELISTER_ORIGIN):
        assert not security.origin_allowed_for_path(portal, traversal_path, cfg, method="POST")
        assert not security.origin_allowed_for_path(portal, traversal_path, cfg, method="GET")


def test_body_size_limit_handles_trailing_slash_small_bodies_and_rejects_traversal_elevation() -> (
    None
):
    async def _noop(scope: Any, receive: Any, send: Any) -> None:
        del scope, receive, send

    mw = security.BodySizeLimitMiddleware(
        _noop,
        body=2 * 1024 * 1024,
        upload=64 * 1024 * 1024,
        large_uploads=((re.compile(r"^/api/v1/companies/\d+/saft/"), 200 * 1024 * 1024),),
        large_bodies=((re.compile(r"^/api/v1/mcp\Z"), 35 * 1024 * 1024),),
        upload_paths=(re.compile(r"^/api/v1/companies/\d+/"),),
        small_bodies=((re.compile(r"^/api/v1/webhooks/ademico\Z"), 256 * 1024),),
    )

    # Trailing slash on small_bodies webhook still receives the 256 KB cap.
    limit, named = mw._limit({"path": "/api/v1/webhooks/ademico/", "headers": []})
    assert limit == 256 * 1024
    assert named == 256 * 1024

    # Dot-segment / backslash paths must NEVER receive elevated upload ceilings.
    multipart_headers = [(b"content-type", b"multipart/form-data; boundary=abc")]
    for bad_path in (
        "/api/v1/companies/1/../auth/login",
        "/api/v1/companies/1/saft/../../auth/login",
        "/api/v1/companies/1/./bilag",
        "/api/v1/companies/1\\bilag",
    ):
        lim, _ = mw._limit({"path": bad_path, "headers": multipart_headers})
        assert lim == 2 * 1024 * 1024, f"Expected default body limit for {bad_path}, got {lim}"

    # Legitimate company upload and SAF-T upload paths keep their elevated limits.
    ok_upload, _ = mw._limit({"path": "/api/v1/companies/1/bilag", "headers": multipart_headers})
    assert ok_upload == 64 * 1024 * 1024
    ok_saft, _ = mw._limit(
        {"path": "/api/v1/companies/1/saft/vedlegg", "headers": multipart_headers}
    )
    assert ok_saft == 200 * 1024 * 1024 + security._MULTIPART_ROOM


# --- 3. field_crypto.py: legacy-key precedence & fallback KDF rotation --------


def test_field_crypto_never_promotes_retired_legacy_key_to_primary() -> None:
    retired = Fernet.generate_key().decode("ascii")
    active_storage = Fernet.generate_key().decode("ascii")
    active_gov = Fernet.generate_key().decode("ascii")

    # Encrypt an old row while `retired` was the dedicated DATA_ENCRYPTION_KEY.
    old_cipher = field_crypto.resolve_field_cipher(Settings(data_encryption_key=retired))
    assert old_cipher is not None
    ct_from_retired = old_cipher.encrypt("12345678903", aad="employee.bank_account")

    # Now DATA_ENCRYPTION_KEY is unset, retired key is in DATA_ENCRYPTION_LEGACY_KEYS,
    # and STORAGE_ENCRYPTION_KEY is the active fallback key.
    cfg_storage_active = Settings(
        data_encryption_key="",
        data_encryption_legacy_keys=retired,
        storage_encryption_key=active_storage,
        storage_encryption_legacy_keys="",
        payroll_pii_encryption_key="",
        government_token_key="",
    )
    cipher = field_crypto.resolve_field_cipher(cfg_storage_active)
    assert cipher is not None
    # Active storage key must be primary, NOT the retired legacy key!
    expected_primary = field_crypto.resolve_field_cipher(
        Settings(storage_encryption_key=active_storage)
    )
    assert expected_primary is not None
    assert cipher.primary_kid == expected_primary.primary_kid
    assert cipher.primary_kid != old_cipher.primary_kid
    # Existing row encrypted under retired key still decrypts and is flagged for re-encryption.
    assert cipher.decrypt(ct_from_retired, aad="employee.bank_account") == "12345678903"
    assert cipher.needs_reencrypt(ct_from_retired) is True

    # Same invariant when STORAGE_ENCRYPTION_LEGACY_KEYS is set alongside GOVERNMENT_TOKEN_KEY.
    cfg_gov_active = Settings(
        data_encryption_key="",
        data_encryption_legacy_keys="",
        storage_encryption_key="",
        storage_encryption_legacy_keys=retired,
        payroll_pii_encryption_key="",
        government_token_key=active_gov,
    )
    gov_cipher = field_crypto.resolve_field_cipher(cfg_gov_active)
    expected_gov = field_crypto.resolve_field_cipher(Settings(government_token_key=active_gov))
    assert gov_cipher is not None and expected_gov is not None
    assert gov_cipher.primary_kid == expected_gov.primary_kid

    # Legacy keys alone with ZERO active keys must not encrypt new rows.
    only_legacy = Settings(
        data_encryption_key="",
        data_encryption_legacy_keys=retired,
        storage_encryption_key="",
        storage_encryption_legacy_keys="",
        payroll_pii_encryption_key="",
        government_token_key="",
    )
    assert field_crypto.resolve_field_cipher(only_legacy) is None

    only_legacy_required = Settings(
        data_encryption_key="",
        data_encryption_legacy_keys=retired,
        data_encryption_required=True,
        storage_encryption_key="",
        storage_encryption_legacy_keys="",
        payroll_pii_encryption_key="",
        government_token_key="",
    )
    with pytest.raises(field_crypto.FieldEncryptionError):
        field_crypto.resolve_field_cipher(only_legacy_required)


@pytest.mark.parametrize(
    "initial_setting",
    ["government_token_key", "payroll_pii_encryption_key", "storage_encryption_key"],
)
def test_field_crypto_rotates_fallback_key_via_data_encryption_legacy_keys(
    initial_setting: str,
) -> None:
    """Moving a retired fallback key into DATA_ENCRYPTION_LEGACY_KEYS keeps rows readable."""
    old_key = Fernet.generate_key().decode("ascii")
    new_key = Fernet.generate_key().decode("ascii")

    before_kwargs: dict[str, Any] = {
        "data_encryption_key": "",
        "data_encryption_legacy_keys": "",
        "storage_encryption_key": "",
        "storage_encryption_legacy_keys": "",
        "payroll_pii_encryption_key": "",
        "government_token_key": "",
    }
    before_kwargs[initial_setting] = old_key
    before_cipher = field_crypto.resolve_field_cipher(Settings(**before_kwargs))
    assert before_cipher is not None
    ciphertext = before_cipher.encrypt("sensitive-note", aad="absence_record.notes")

    # Rotate to dedicated DATA_ENCRYPTION_KEY and retire the old fallback key into
    # DATA_ENCRYPTION_LEGACY_KEYS (old fallback env var is replaced with a fresh key or cleared).
    rotated_cipher = field_crypto.resolve_field_cipher(
        Settings(
            data_encryption_key=new_key,
            data_encryption_legacy_keys=old_key,
            storage_encryption_key="",
            storage_encryption_legacy_keys="",
            payroll_pii_encryption_key="",
            government_token_key="",
        )
    )
    assert rotated_cipher is not None
    assert rotated_cipher.decrypt(ciphertext, aad="absence_record.notes") == "sensitive-note"
    assert rotated_cipher.needs_reencrypt(ciphertext) is True


def test_field_crypto_rotates_gov_fallback_via_storage_encryption_legacy_keys_and_ignores_bad_entry(
    caplog: pytest.LogCaptureFixture,
) -> None:
    old_gov = Fernet.generate_key().decode("ascii")
    new_storage = Fernet.generate_key().decode("ascii")

    before = field_crypto.resolve_field_cipher(Settings(government_token_key=old_gov))
    assert before is not None
    ciphertext = before.encrypt("bank-123", aad="employee.bank_account")

    with caplog.at_level(logging.WARNING, logger="myntos.core.field_crypto"):
        rotated = field_crypto.resolve_field_cipher(
            Settings(
                storage_encryption_key=new_storage,
                storage_encryption_legacy_keys=f"malformed-entry,{old_gov}",
            )
        )
    assert rotated is not None
    assert rotated.decrypt(ciphertext, aad="employee.bank_account") == "bank-123"
    assert rotated.needs_reencrypt(ciphertext) is True
    assert any("STORAGE_ENCRYPTION_LEGACY_KEYS" in r.getMessage() for r in caplog.records)
    assert all("malformed-entry" not in r.getMessage() for r in caplog.records)


# --- 4. config.py: effective_altinn_system_redirect_url brand fallback --------


def test_effective_altinn_system_redirect_url_uses_active_brand_on_non_https_dev(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    custom_brand = ext.BrandConfig(
        name="NordRegnskap",
        website_url="https://nordregnskap.example.no",
        public_api_url="https://api.nordregnskap.example.no",
    )
    monkeypatch.setattr(ext, "brand", lambda: custom_brand)

    dev_cfg = Settings(
        environment="development",
        frontend_base_url="http://localhost:8080",
        altinn_system_redirect_url=None,
    )
    assert (
        dev_cfg.effective_altinn_system_redirect_url
        == "https://nordregnskap.example.no/organisasjon/"
    )
