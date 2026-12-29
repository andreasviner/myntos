"""Focused regression tests for sec-auth Phase 2 security & clarity hardening.

Covers:
- P0: Full ZIP exports (``/eksport/komplett``, ``/eksport/dump``) closed to API
  keys and filtering unmasked-fnr statutory filings for non-writer roles.
- P0: ENK ``GET .../skattemelding/innsendinger/{id}/dokument`` closed to API
  keys and non-writer roles (while AS remains readable with ``KEY_READ``).
- P1: Idempotency forbidden paths (bulk API keys, erasure, company deletion,
  ZTL onboarding/consent/payment-approval).
- P1: Portal-scoped CORS/CSRF HTTP method & subpath narrowing plus
  ``GET``/``DELETE .../agent-keys`` portal origin checks.
- P1: 60-second monotonic cooldown on forced JWKS refetches across Apple,
  OIDC, and ID-porten clients.
- P1: Per-IP rate limiting across the 7 public unauthenticated auth/launch/
  unsubscribe routes.
- P2: IPv6 ``/64`` bucketing on passkey & connector webhook limiters, BankID
  ``auth_time`` finiteness & future-skew rejection, ``became_bankid``
  idempotency purge, ZTL ``bic`` enforcement, ``xml_safe`` ``max_depth``,
  ``read_upload_capped`` streaming cap, unified mail header/address guards +
  EEA document mail bounce suppression, and ``MemberResponse.permissions``.
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import UploadFile
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from myntos.api.files import read_upload_capped
from myntos.api.v1 import auth as auth_endpoints
from myntos.api.v1 import passkeys as passkeys_api
from myntos.api.v1.koblinger import webhook as koblinger_webhook
from myntos.auth import idempotency, rate_limit
from myntos.auth.idporten.client import IdPortenClient
from myntos.auth.oidc import AppleIdentityVerifier, OidcClient, OidcError, OidcProfile
from myntos.auth.oidc import client as oidc_client_mod
from myntos.auth.oidc.client import ProviderConfig
from myntos.auth.oidc.providers import bankid_profile
from myntos.core import doc_mail, mail, mail_guard, xml_safe
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.security import origin_allowed_for_path
from myntos.domain.faktura.portal_models import DocumentEmailKind, DocumentEmailStatus
from myntos.domain.identity.access import Permission, permissions_for
from myntos.domain.identity.models import IdempotencyRecord, OrganizationRole
from myntos.domain.ledger.models import Company
from myntos.main import create_app
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus
from tests.conftest import (
    PASSWORD,
    agent_header,
    invite_to_company,
    join_company,
    register,
    write,
)
from tests.test_cashflow_api import create_company

ANSATT_ORIGIN = "https://ansatt.myntos.no"
TIMELISTER_ORIGIN = "https://timelister.myntos.no"


def _make_request(client_host: str, *, origin: str | None = None) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if origin is not None:
        headers.append((b"origin", origin.encode("latin-1")))
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/test",
            "headers": headers,
            "client": (client_host, 12345),
        }
    )


async def _seed_skattemelding_filing(
    database_url: str,
    *,
    company_id: int,
    year: int,
    is_enk: bool,
) -> int:
    engine = create_async_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            if is_enk:
                company = await db.get(Company, company_id)
                assert company is not None
                company.organisation_form = "ENK"
            filing = SkattemeldingFiling(
                company_id=company_id,
                year=year,
                status=SkattemeldingStatus.MOTTATT.value,
                melding_id="SKI:755:1",
                partsnummer=3001570199,
                content_hash="a" * 64,
                answers={},
                has_auditor=False,
                aarsresultat=Decimal("0.00"),
                skattemessig_resultat=Decimal("0.00"),
                beregnet_skatt=None,
                findings=[],
                validation_status="validertOK",
                request_xml=(
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    "<skattemeldingOgNaeringsspesifikasjonRequest>"
                    "<dokumenter>"
                    "<skattemelding><innhold>SECRETFNR12345678901</innhold></skattemelding>"
                    "</dokumenter>"
                    "</skattemeldingOgNaeringsspesifikasjonRequest>"
                ),
                validation_xml="<validering><resultat>godkjent</resultat></validering>",
                altinn_instance_id="50000001/11111111-2222-3333-4444-555555555555",
            )
            db.add(filing)
            await db.commit()
            return int(filing.id)
    finally:
        await engine.dispose()


# --- P0: ENK skattemelding XML & full ZIP exports --------------------------------


@pytest.mark.asyncio
async def test_p0_enk_skattemelding_document_blocked_for_agent_keys_and_viewers(
    client: TestClient, database_url: str
) -> None:
    session = register(client, email="enk-owner@example.no")
    org_id = int(session["memberships"][0]["organization_id"])
    enk = create_company(client, org_id, orgnr="910000012", name="Ola Enkeltpersonforetak")
    enk_id = int(enk["id"])
    filing_id = await _seed_skattemelding_filing(
        database_url, company_id=enk_id, year=2025, is_enk=True
    )

    # Human owner (LEDGER_WRITE) can download ENK XML.
    owner_resp = client.get(
        f"/api/v1/companies/{enk_id}/skattemelding/innsendinger/{filing_id}/dokument",
        params={"type": "forespoersel"},
    )
    assert owner_resp.status_code == 200, owner_resp.text
    assert b"SECRETFNR12345678901" in owner_resp.content

    # Agent key (read scope) is refused with 403 not_for_agent_keys (including EN localization).
    key_hdr = agent_header(client, enk_id, scopes=("read",))
    key_resp = client.get(
        f"/api/v1/companies/{enk_id}/skattemelding/innsendinger/{filing_id}/dokument",
        params={"type": "forespoersel"},
        headers={**key_hdr, "Accept-Language": "en"},
    )
    assert key_resp.status_code == 403, key_resp.text
    assert key_resp.json()["code"] == "not_for_agent_keys"
    assert "sole proprietorships" in key_resp.json()["detail"].lower()

    # Human viewer (LEDGER_READ only) is refused with 403 permission_denied.
    join_company(client, enk_id, email="enk-viewer@example.no", role="viewer")
    viewer_resp = client.get(
        f"/api/v1/companies/{enk_id}/skattemelding/innsendinger/{filing_id}/dokument",
        params={"type": "forespoersel"},
    )
    assert viewer_resp.status_code == 403, viewer_resp.text
    assert viewer_resp.json()["code"] == "permission_denied"


@pytest.mark.asyncio
async def test_p0_as_skattemelding_document_remains_readable_by_agent_key_and_viewer(
    client: TestClient, database_url: str
) -> None:
    session = register(client, email="as-owner@example.no")
    org_id = int(session["memberships"][0]["organization_id"])
    as_co = create_company(client, org_id, orgnr="910000012", name="Nordic Drift AS")
    as_id = int(as_co["id"])
    filing_id = await _seed_skattemelding_filing(
        database_url, company_id=as_id, year=2025, is_enk=False
    )

    key_hdr = agent_header(client, as_id, scopes=("read",))
    key_resp = client.get(
        f"/api/v1/companies/{as_id}/skattemelding/innsendinger/{filing_id}/dokument",
        params={"type": "forespoersel"},
        headers=key_hdr,
    )
    assert key_resp.status_code == 200, key_resp.text

    join_company(client, as_id, email="as-viewer@example.no", role="viewer")
    viewer_resp = client.get(
        f"/api/v1/companies/{as_id}/skattemelding/innsendinger/{filing_id}/dokument",
        params={"type": "forespoersel"},
    )
    assert viewer_resp.status_code == 200, viewer_resp.text


@pytest.mark.asyncio
async def test_p0_zip_exports_omit_unmasked_enk_filings_for_viewer_and_include_for_owner(
    client: TestClient, database_url: str
) -> None:
    session = register(client, email="zip-enk-owner@example.no")
    org_id = int(session["memberships"][0]["organization_id"])
    enk = create_company(client, org_id, orgnr="910000012", name="Eksport ENK")
    enk_id = int(enk["id"])
    await _seed_skattemelding_filing(database_url, company_id=enk_id, year=2025, is_enk=True)

    # Owner receives the ENK skattemelding XML inside both ZIPs.
    for path in ("eksport/komplett", "eksport/dump"):
        resp = client.get(f"/api/v1/companies/{enk_id}/{path}")
        assert resp.status_code == 200, resp.text
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            payloads = b"".join(zf.read(name) for name in zf.namelist())
            assert b"SECRETFNR12345678901" in payloads, f"owner missing ENK XML in {path}"

    # Viewer downloads both ZIPs cleanly but never receives unmasked ENK filing XMLs.
    join_company(client, enk_id, email="zip-enk-viewer@example.no", role="viewer")
    for path in ("eksport/komplett", "eksport/dump"):
        resp = client.get(f"/api/v1/companies/{enk_id}/{path}")
        assert resp.status_code == 200, resp.text
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            for name in zf.namelist():
                assert b"SECRETFNR12345678901" not in zf.read(name), (
                    f"viewer leaked unmasked ENK filing XML in {path}:{name}"
                )


# --- P1: Idempotency forbidden paths ---------------------------------------------


def test_p1_idempotency_forbids_secret_issuing_destructive_and_ztl_routes() -> None:
    for path in (
        "/api/v1/klienter/api-nokler/opprett",
        "/api/v1/klienter/api-nokler/stopp",
        "/api/v1/account/erasure",
        "/api/v1/account/email-change/request",
        "/api/v1/companies/42/sletting",
        "/api/v1/companies/42/betalinger/bankkobling/onboarding",
        "/api/v1/companies/42/betalinger/bankkobling/onboarding/avbryt",
        "/api/v1/companies/42/betalinger/bankkobling/onboarding/utland",
        "/api/v1/companies/42/betalinger/bankkobling/samtykke",
        "/api/v1/companies/42/betalinger/bankkobling/betalinger/godkjenn",
    ):
        assert idempotency.is_forbidden_path(path), f"expected forbidden: {path}"


def _parse_ts_string_array(source: str, const_name: str) -> tuple[str, ...]:
    pattern = rf"const\s+{re.escape(const_name)}\s*=\s*\[(.*?)\]\s*as\s+const"
    match = re.search(pattern, source, re.S)
    assert match is not None, f"Could not find `const {const_name} = [...] as const`"
    return tuple(re.findall(r"'([^']+)'", match.group(1)))


def _parse_ts_regex_array(source: str, const_name: str) -> tuple[str, ...]:
    pattern = rf"const\s+{re.escape(const_name)}\s*=\s*\[(.*?)\]\s*as\s+const"
    match = re.search(pattern, source, re.S)
    assert match is not None, f"Could not find `const {const_name} = [...] as const`"
    # Extract JS regex literals (/.../), preserving unescaped '/' inside [...] classes,
    # and unescape forward slashes to match Python patterns.
    literals = re.findall(r"/((?:\\.|\[(?:\\.|[^\]\r\n])*\]|[^/\\\r\n])+)/[a-z]*", match.group(1))
    return tuple(raw.replace(r"\/", "/") for raw in literals)


def test_p1_frontend_idempotency_forbidden_lists_match_backend() -> None:
    """Every web client must mirror backend idempotency exclusions exactly.

    If the backend forbids ``Idempotency-Key`` on a route (e.g. ``/sletting``
    or ``/account/erasure``) and a frontend omits it, the browser automatically
    attaches an ``Idempotency-Key`` header and every submission fails with HTTP
    422 ``idempotency_not_supported``.
    """
    repo_root = Path(__file__).resolve().parents[2]
    frontend_impl = repo_root / "frontend" / "src" / "lib" / "api" / "idempotency.ts"
    implementations = (
        frontend_impl,
        repo_root / "portal-shared" / "idempotency.ts",
    )
    expected = (
        ("FORBIDDEN_PREFIXES", idempotency._FORBIDDEN_PREFIXES),
        ("FORBIDDEN_SUFFIXES", idempotency._FORBIDDEN_SUFFIXES),
        ("FORBIDDEN_SEGMENTS", idempotency._FORBIDDEN_SEGMENTS),
    )
    for impl_path in implementations:
        text = impl_path.read_text(encoding="utf-8")
        rel = impl_path.relative_to(repo_root)
        for const_name, backend_values in expected:
            assert _parse_ts_string_array(text, const_name) == backend_values, (
                f"{const_name} out of sync in {rel}"
            )

    expected_patterns = tuple(p.pattern for p in idempotency._FORBIDDEN_PATTERNS)
    for impl_path in implementations:
        rel = impl_path.relative_to(repo_root)
        impl_patterns = _parse_ts_regex_array(
            impl_path.read_text(encoding="utf-8"), "FORBIDDEN_PATTERNS"
        )
        assert impl_patterns == expected_patterns, f"FORBIDDEN_PATTERNS out of sync in {rel}"

    # Standalone portals delegate directly to ``portal-shared/idempotency`` with
    # no local forbidden-list overrides.
    portal_wrappers = (
        repo_root / "ansatt" / "src" / "lib" / "idempotency.ts",
        repo_root / "timelister" / "src" / "lib" / "idempotency.ts",
    )
    for wrapper_path in portal_wrappers:
        text = wrapper_path.read_text(encoding="utf-8")
        rel = wrapper_path.relative_to(repo_root)
        assert "portal-shared/idempotency" in text, f"{rel} must import portal-shared/idempotency"
        assert "createIdempotencyStore" in text, f"{rel} must delegate via createIdempotencyStore"
        for const_name, _ in expected:
            assert const_name not in text, f"{rel} must not override {const_name}"


# --- P1: Portal CORS/CSRF method & subpath hardening + agent-keys ----------------


def test_p1_portal_origin_method_and_subpath_isolation() -> None:
    cfg = Settings(
        cors_origins=["https://myntos.no"],
        frontend_base_url="https://myntos.no",
        ansatt_base_url=ANSATT_ORIGIN,
        timelister_base_url=TIMELISTER_ORIGIN,
    )

    for portal in (ANSATT_ORIGIN, TIMELISTER_ORIGIN):
        # GET /companies allowed; POST /companies blocked.
        assert origin_allowed_for_path(portal, "/api/v1/companies", cfg, method="GET")
        assert not origin_allowed_for_path(portal, "/api/v1/companies", cfg, method="POST")
        assert origin_allowed_for_path(portal, "/api/v1/companies/logos", cfg, method="GET")
        assert not origin_allowed_for_path(portal, "/api/v1/companies/logos", cfg, method="POST")

        # Sensitive credential/identity-linking auth routes blocked from portals.
        for blocked_auth in (
            "/api/v1/auth/password",
            "/api/v1/auth/bankid/link",
            "/api/v1/auth/google/link",
            "/api/v1/auth/microsoft/link",
        ):
            assert not origin_allowed_for_path(portal, blocked_auth, cfg, method="POST")
            assert not origin_allowed_for_path(portal, blocked_auth, cfg)

        # Normal auth routes remain allowed.
        assert origin_allowed_for_path(portal, "/api/v1/auth/me", cfg, method="GET")
        assert origin_allowed_for_path(portal, "/api/v1/auth/login", cfg, method="POST")

    # Timelister read-only routes block writes; accounting/invoicing subpaths blocked.
    assert origin_allowed_for_path(
        TIMELISTER_ORIGIN, "/api/v1/companies/1/lonn/ansatte", cfg, method="GET"
    )
    assert not origin_allowed_for_path(
        TIMELISTER_ORIGIN, "/api/v1/companies/1/lonn/ansatte", cfg, method="POST"
    )
    assert origin_allowed_for_path(
        TIMELISTER_ORIGIN, "/api/v1/companies/1/timer/prosjekter", cfg, method="GET"
    )
    assert not origin_allowed_for_path(
        TIMELISTER_ORIGIN, "/api/v1/companies/1/timer/prosjekter", cfg, method="POST"
    )
    assert origin_allowed_for_path(
        TIMELISTER_ORIGIN, "/api/v1/companies/1/members", cfg, method="GET"
    )
    assert not origin_allowed_for_path(
        TIMELISTER_ORIGIN, "/api/v1/companies/1/members", cfg, method="POST"
    )
    for blocked_timer in (
        "/api/v1/companies/1/timer/prosjekter/5/fakturer",
        "/api/v1/companies/1/timer/prosjekter/5/akonto-faktura",
        "/api/v1/companies/1/timer/prosjekter/5/lonnsomhet",
        "/api/v1/companies/1/timer/prosjekter/5",
    ):
        assert not origin_allowed_for_path(TIMELISTER_ORIGIN, blocked_timer, cfg, method="GET")
        assert not origin_allowed_for_path(TIMELISTER_ORIGIN, blocked_timer, cfg, method="POST")

    # Exact timelister UI routes stay allowed.
    for allowed_timer in (
        ("/api/v1/companies/1/timer/timelister/team", "GET"),
        ("/api/v1/companies/1/timer/timelister/perioder", "GET"),
        ("/api/v1/companies/1/timer/timelister/perioder/9/godkjenn", "POST"),
        ("/api/v1/companies/1/timer/timelister/perioder/9/avvis", "POST"),
        ("/api/v1/companies/1/timer/timelister/perioder/9/overfor-lonn", "POST"),
        ("/api/v1/companies/1/timer/timelister/perioder/godkjenn-flere", "POST"),
        ("/api/v1/companies/1/timer/prosjekter/5/medlemmer", "PUT"),
        ("/api/v1/companies/1/timer/aktiviteter", "POST"),
        ("/api/v1/companies/1/timer/aktiviteter/3", "DELETE"),
    ):
        assert origin_allowed_for_path(
            TIMELISTER_ORIGIN, allowed_timer[0], cfg, method=allowed_timer[1]
        )


def test_p1_portal_cors_preflight_blocks_write_on_read_only_routes_and_agent_keys(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANSATT_BASE_URL", ANSATT_ORIGIN)
    monkeypatch.setenv("TIMELISTER_BASE_URL", TIMELISTER_ORIGIN)
    get_settings.cache_clear()

    # Build a fresh app after setting portal env vars so CORSMiddleware's
    # allow_origins includes the portal origins alongside PortalScopedCorsMiddleware.
    cors_client = TestClient(create_app())
    bad_preflight = cors_client.options(
        "/api/v1/companies",
        headers={
            "Origin": TIMELISTER_ORIGIN,
            "Access-Control-Request-Method": "POST",
        },
    )
    assert bad_preflight.status_code == 403

    ok_preflight = cors_client.options(
        "/api/v1/companies",
        headers={
            "Origin": TIMELISTER_ORIGIN,
            "Access-Control-Request-Method": "GET",
        },
    )
    assert ok_preflight.status_code in (200, 204)
    assert ok_preflight.headers.get("access-control-allow-origin") == TIMELISTER_ORIGIN

    # Owner cannot list or delete accounting agent keys from a portal origin.
    session = register(client, email="portal-owner@example.no")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr="910000012", name="Portal Keys AS")
    cid = int(company["id"])
    # Enable agent access before creating keys.
    enabled = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-access",
        json={"enabled": True},
    )
    assert enabled.status_code == 200, enabled.text
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Owner key", "scopes": ["read"]},
    )
    assert created.status_code == 201, created.text
    owner_key_id = int(created.json()["key"]["id"])

    portal_list = client.get(
        f"/api/v1/companies/{cid}/agent-keys",
        headers={"Origin": ANSATT_ORIGIN},
    )
    assert portal_list.status_code == 403, portal_list.text
    assert portal_list.json()["code"] == "permission_denied"

    portal_del = client.delete(
        f"/api/v1/companies/{cid}/agent-keys/{owner_key_id}",
        headers={"Origin": ANSATT_ORIGIN},
    )
    assert portal_del.status_code == 403, portal_del.text
    assert portal_del.json()["code"] == "permission_denied"

    # EMPLOYEE can list, create, and delete their own key from portal, never owner's key.
    join_company(client, cid, email="portal-emp@example.no", role="ansatt")
    emp_create = client.post(
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Emp key", "scopes": ["read"]},
        headers={"Origin": ANSATT_ORIGIN},
    )
    assert emp_create.status_code == 201, emp_create.text
    emp_key_id = int(emp_create.json()["key"]["id"])

    emp_list = client.get(
        f"/api/v1/companies/{cid}/agent-keys",
        headers={"Origin": ANSATT_ORIGIN},
    )
    assert emp_list.status_code == 200, emp_list.text
    assert [k["id"] for k in emp_list.json()] == [emp_key_id]

    emp_del_other = client.delete(
        f"/api/v1/companies/{cid}/agent-keys/{owner_key_id}",
        headers={"Origin": ANSATT_ORIGIN},
    )
    assert emp_del_other.status_code == 404

    emp_del_own = client.delete(
        f"/api/v1/companies/{cid}/agent-keys/{emp_key_id}",
        headers={"Origin": ANSATT_ORIGIN},
    )
    assert emp_del_own.status_code == 204


# --- P1: JWKS 60 s forced-refresh cooldown ---------------------------------------


@pytest.mark.asyncio
async def test_p1_jwks_forced_refresh_cooldown_apple_oidc_and_idporten(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [1000.0]
    jwks_hits = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal jwks_hits
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": "https://idp.test",
                    "authorization_endpoint": "https://idp.test/auth",
                    "token_endpoint": "https://idp.test/token",
                    "jwks_uri": "https://idp.test/jwks",
                },
            )
        jwks_hits += 1
        return httpx.Response(200, json={"keys": [{"kid": f"k{jwks_hits}"}]})

    def make_http() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(oidc_client_mod, "_http", make_http)
    monkeypatch.setattr("myntos.auth.idporten.client._client", make_http)
    monkeypatch.setattr("myntos.auth.oidc.apple.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("myntos.auth.oidc.client.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("myntos.auth.idporten.client.time.monotonic", lambda: clock[0])

    # 1. AppleIdentityVerifier
    jwks_hits = 0
    apple_v = AppleIdentityVerifier(audience="no.myntos.app", jwks_url="https://idp.test/jwks")
    await apple_v._get_jwks()
    assert jwks_hits == 1
    await apple_v._get_jwks(refresh=True)  # 1st rotation refetch allowed immediately
    assert jwks_hits == 2
    await apple_v._get_jwks(refresh=True)  # within 60s cooldown -> cached, 0 network calls
    assert jwks_hits == 2
    clock[0] += 61.0
    await apple_v._get_jwks(refresh=True)  # past 60s -> refetches
    assert jwks_hits == 3

    # 2. OidcClient
    jwks_hits = 0
    oidc_c = OidcClient(
        ProviderConfig(
            code="google",
            label="Google",
            scope="openid email",
            client_id="cid",
            client_secret="csec",
            redirect_uri="https://app.example/cb",
            well_known_url="https://idp.test/.well-known/openid-configuration",
        )
    )
    await oidc_c._get_jwks()
    assert jwks_hits == 1
    await oidc_c._get_jwks(refresh=True)
    assert jwks_hits == 2
    await oidc_c._get_jwks(refresh=True)
    assert jwks_hits == 2
    clock[0] += 61.0
    await oidc_c._get_jwks(refresh=True)
    assert jwks_hits == 3

    # 3. IdPortenClient
    jwks_hits = 0
    idp_c = IdPortenClient(
        client_id="cid",
        client_secret="csec",
        redirect_uri="https://app.example/cb",
        well_known_url="https://idp.test/.well-known/openid-configuration",
        scope="openid",
        acr_values="idporten-loa-high",
    )
    await idp_c._get_jwks()
    assert jwks_hits == 1
    await idp_c._get_jwks(refresh=True)
    assert jwks_hits == 2
    await idp_c._get_jwks(refresh=True)
    assert jwks_hits == 2
    clock[0] += 61.0
    await idp_c._get_jwks(refresh=True)
    assert jwks_hits == 3


# --- P1: IP rate limits on 7 public unauthenticated endpoints --------------------


def test_p1_public_endpoints_enforce_ip_rate_limits(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Shrink windows/limits locally so each route hits 429 on the 2nd request cleanly.
    monkeypatch.setattr(rate_limit, "_LOGIN_TOTAL_MAX_PER_IP", 1)
    monkeypatch.setattr(rate_limit, "_PUBLIC_TOKEN_MAX_PER_IP_PER_MINUTE", 1)

    login_limited_routes = [
        (
            "POST",
            "/api/v1/auth/biometric/challenge",
            {"device_key_id": "missing-key-id"},
        ),
        (
            "POST",
            "/api/v1/auth/biometric/verify",
            {
                "device_key_id": "missing-key-id",
                "challenge_token": "tok",
                "signature": "sig",
            },
        ),
        (
            "POST",
            "/api/v1/auth/apple/native",
            {"identity_token": "a.b.c", "raw_nonce": "nonce-1234567890"},
        ),
    ]
    for method, path, body in login_limited_routes:
        rate_limit.reset_auth_rate_limits()
        first = client.request(method, path, json=body)
        assert first.status_code != 429, f"{path} failed on first hit: {first.text}"
        second = client.request(method, path, json=body)
        assert second.status_code == 429, (
            f"{path} not rate-limited on 2nd hit: {second.status_code}"
        )

    token_limited_routes: list[tuple[str, str, dict[str, Any] | None]] = [
        (
            "POST",
            "/api/v1/auth/mobile/exchange",
            {"code": "bad-code", "code_verifier": "A" * 43},
        ),
        (
            "POST",
            "/api/v1/auth/provider-signup/lookup",
            {"token": "bad-signup-token"},
        ),
        (
            "GET",
            "/api/v1/skatt/idporten/mobile/launch?t=bad",
            None,
        ),
        (
            "GET",
            "/api/v1/account/notifications/deadline-email/unsubscribe?token=bad",
            None,
        ),
        (
            "POST",
            "/api/v1/account/notifications/deadline-email/unsubscribe?token=bad",
            None,
        ),
    ]
    for method, path, opt_body in token_limited_routes:
        rate_limit.reset_auth_rate_limits()
        kwargs: dict[str, Any] = {"follow_redirects": False}
        if opt_body is not None:
            kwargs["json"] = opt_body
        first = client.request(method, path, **kwargs)
        assert first.status_code != 429, f"{method} {path} failed on first hit"
        second = client.request(method, path, **kwargs)
        assert second.status_code == 429, (
            f"{method} {path} not rate-limited on 2nd hit: {second.status_code}"
        )


# --- P2: IPv6 /64 passkey & connector webhook rate limiting ----------------------


def test_p2_passkey_and_connector_webhook_share_ipv6_slash64_bucket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    passkeys_api.reset_passkey_login_rate_limits()
    monkeypatch.setattr(passkeys_api, "_PASSKEY_LOGIN_RATE_LIMIT", 2)

    passkeys_api._check_passkey_login_rate_limit(_make_request("2001:db8:abcd:1::1"))
    passkeys_api._check_passkey_login_rate_limit(_make_request("2001:db8:abcd:1::2"))
    with pytest.raises(Exception) as exc_info:
        passkeys_api._check_passkey_login_rate_limit(_make_request("2001:db8:abcd:1::9999"))
    assert getattr(exc_info.value, "status_code", None) == 429
    passkeys_api.reset_passkey_login_rate_limits()

    # Connector webhook buckets IPv6 /64 peers together (rate_limit_ip, not raw host).
    koblinger_webhook._WEBHOOK_IP_LIMITER.reset()
    koblinger_webhook._WEBHOOK_CONN_LIMITER.reset()
    monkeypatch.setattr(koblinger_webhook, "_WEBHOOK_MAX_PER_IP_PER_MINUTE", 2)
    key1 = rate_limit.rate_limit_ip(_make_request("2001:db8:cafe:1::a"))
    key2 = rate_limit.rate_limit_ip(_make_request("2001:db8:cafe:1::ffff"))
    assert key1 == key2
    assert koblinger_webhook._WEBHOOK_IP_LIMITER.allow(key1, limit=2)[0] is True
    assert koblinger_webhook._WEBHOOK_IP_LIMITER.allow(key2, limit=2)[0] is True
    assert koblinger_webhook._WEBHOOK_IP_LIMITER.allow(key2, limit=2)[0] is False
    koblinger_webhook._WEBHOOK_IP_LIMITER.reset()


# --- P2: BankID auth_time finiteness & future-skew guard -------------------------


def test_p2_bankid_auth_time_rejects_nan_inf_future_and_stale() -> None:
    now = utc_now().timestamp()
    base = {"sub": "bankid-sub-1", "name": "Ola Nordmann"}

    assert bankid_profile({**base, "auth_time": now - 60}).subject == "bankid-sub-1"
    assert bankid_profile({**base, "auth_time": now + 120}).subject == "bankid-sub-1"

    for bad_ts in (float("nan"), float("inf"), float("-inf"), now + 600, now - 700):
        with pytest.raises(OidcError, match="auth_time"):
            bankid_profile({**base, "auth_time": bad_ts})


# --- P2: became_bankid purges cached idempotency records -------------------------


@pytest.mark.asyncio
async def test_p2_became_bankid_purges_user_idempotency_records(
    client: TestClient, database_url: str
) -> None:
    class _StubBankid:
        asserts_email = False

        async def authorization_url(
            self, *, state: str, nonce: str, code_challenge: str, ui_locales: str = "nb"
        ) -> str:
            return f"https://bankid.test/authorize?state={state}"

        async def exchange_code(self, *, code: str, code_verifier: str, nonce: str) -> OidcProfile:
            return OidcProfile(
                subject="bankid-purge-sub",
                email=None,
                email_verified=False,
                full_name="BankID Bruker",
            )

    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._bankid_client] = _StubBankid
    app.dependency_overrides[auth_endpoints._client_for] = _StubBankid
    try:
        sess = register(client, email="bankid-idem@example.no")
        user_id = int(sess["user"]["id"])

        # Seed a cached IdempotencyRecord owned by this user.
        engine = create_async_engine(database_url)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessions() as db:
                now = utc_now()
                db.add(
                    IdempotencyRecord(
                        actor_key=f"user:{user_id}",
                        company_scope=1,
                        idempotency_key="idem-before-bankid",
                        method="POST",
                        path="/api/v1/companies/1/cashflow",
                        request_hash="0" * 64,
                        state="completed",
                        status_code=201,
                        content_type="application/json",
                        response_body=b'{"ok":true}',
                        created_at=now,
                        expires_at=now + timedelta(hours=24),
                    )
                )
                await db.commit()
        finally:
            await engine.dispose()

        start = write(
            client,
            "POST",
            "/api/v1/auth/bankid/link",
            json={"password": PASSWORD},
        )
        assert start.status_code == 200, start.text
        auth_url = start.json()["authorization_url"]
        state = auth_url.split("state=", 1)[1]

        cb = client.get(
            "/api/v1/auth/bankid/callback",
            params={"code": "ok-code", "state": state},
            follow_redirects=False,
        )
        assert cb.status_code == 303, cb.text

        engine = create_async_engine(database_url)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessions() as db:
                remaining = list(
                    await db.scalars(
                        select(IdempotencyRecord).where(
                            IdempotencyRecord.actor_key == f"user:{user_id}"
                        )
                    )
                )
                assert remaining == []
        finally:
            await engine.dispose()
    finally:
        app.dependency_overrides.pop(auth_endpoints._bankid_client, None)
        app.dependency_overrides.pop(auth_endpoints._client_for, None)


# --- P2: ZTL consent requires bic ------------------------------------------------


def test_p2_ztl_consent_without_bic_refused_with_422(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZTL_CLIENT_ID", "demo-client-id")
    monkeypatch.setenv("ZTL_CLIENT_SECRET", "demo-client-secret")

    session = register(client, email="ztl-bic@example.no")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr="910000012", name="ZTL BIC AS")
    cid = int(company["id"])

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke",
        json={
            "provider": "ztl",
            "redirect_uri": "https://myntos.no/betalinger/",
            "valid_days": 180,
        },
        headers={"Accept-Language": "en"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "invalid_open_banking_request"
    assert "bic" in resp.json()["detail"].lower()


# --- P2: xml_safe max_depth ------------------------------------------------------


def test_p2_xml_safe_enforces_max_depth() -> None:
    ok_xml = b"<a>" * 10 + b"ok" + b"</a>" * 10
    assert xml_safe.parse_xml_bytes(ok_xml, max_depth=10).tag == "a"
    assert xml_safe.parse_xml_clark(ok_xml, max_depth=10).tag == "a"

    deep_xml = b"<a>" * 129 + b"x" + b"</a>" * 129
    with pytest.raises(xml_safe.XmlDepthExceededError):
        xml_safe.parse_xml_bytes(deep_xml)
    with pytest.raises(xml_safe.DeclarationRefusedError):
        xml_safe.parse_xml_clark(deep_xml)


# --- P2: read_upload_capped ------------------------------------------------------


@pytest.mark.asyncio
async def test_p2_read_upload_capped_stops_at_limit_plus_one() -> None:
    stream = io.BytesIO(b"X" * (2 * 1024 * 1024))
    upload = UploadFile(file=stream, filename="oversized.bin")
    data = await read_upload_capped(upload, max_bytes=1024)
    assert len(data) == 1025
    # Underlying stream was NOT drained to EOF.
    assert stream.tell() == 1025


# --- P2: unified mail sanitization & doc_mail bounce suppression -----------------


@pytest.mark.asyncio
async def test_p2_mail_header_sanitization_and_doc_mail_bounce_suppression(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Unified header sanitization strips C0 controls + Unicode line separators.
    cleaned = mail._header_safe("Faktura\x00\x07\u0085\u2028\u2029Nr 1")
    assert cleaned == "Faktura     Nr 1"
    for bad_addr in ("\r\na@b.no", "a@b.no\x00", ".a@b.no", "a..b@c.no", "a@.b.no"):
        with pytest.raises(ValueError):
            mail._validate_address(bad_addr)

    mail_guard.reset_mail_guard()
    cfg = doc_mail.EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.eea.test",
        eea_doc_mail_smtp_port=587,
        eea_doc_mail_smtp_from="faktura@firma.no",
    )
    calls = 0

    def fake_deliver(message: Any, settings: Any) -> dict[str, tuple[int, bytes]] | None:
        nonlocal calls
        calls += 1
        to_hdr = str(message["To"])
        if "bounced@" in to_hdr:
            return {"bounced@kunde.no": (550, b"5.1.1 User unknown")}
        return None

    monkeypatch.setattr(doc_mail, "_deliver_smtp", fake_deliver)

    engine = create_async_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            # First send to dead address triggers 550 bounce -> recorded in mail_guard.
            first = await doc_mail.send_document_email(
                db,
                company_id=1,
                document_kind=DocumentEmailKind.FAKTURA,
                document_ref_id=10,
                recipient_email="bounced@kunde.no",
                subject="Faktura 10",
                text_body="Hei",
                settings=cfg,
            )
            assert first.sent is False
            assert first.log.status is DocumentEmailStatus.FEILET
            assert calls == 1
            assert mail_guard.is_recipient_suppressed("bounced@kunde.no")

            # Second send to bounced address is suppressed before touching SMTP.
            second = await doc_mail.send_document_email(
                db,
                company_id=1,
                document_kind=DocumentEmailKind.FAKTURA,
                document_ref_id=11,
                recipient_email="bounced@kunde.no",
                subject="Faktura 11",
                text_body="Hei",
                settings=cfg,
            )
            assert second.sent is False
            assert second.log.status is DocumentEmailStatus.FEILET
            assert calls == 1  # SMTP was not contacted again!

            # Healthy recipient can receive back-to-back invoices without burst throttling.
            for ref_id in (20, 21):
                ok = await doc_mail.send_document_email(
                    db,
                    company_id=1,
                    document_kind=DocumentEmailKind.FAKTURA,
                    document_ref_id=ref_id,
                    recipient_email="ok@kunde.no",
                    subject=f"Faktura {ref_id}",
                    text_body="Hei",
                    settings=cfg,
                )
                assert ok.sent is True
            assert calls == 3
    finally:
        await engine.dispose()
        mail_guard.reset_mail_guard()


# --- P2: MemberResponse exposes canonical permissions ----------------------------


def test_p2_member_response_exposes_permissions(client: TestClient) -> None:
    session = register(client, email="perms-owner@example.no")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr="910000012", name="Perms AS")
    cid = int(company["id"])

    invite_to_company(client, cid, email="perms-viewer@example.no", role="viewer")
    join_company(client, cid, email="perms-viewer@example.no", role="viewer")

    resp = client.get(f"/api/v1/companies/{cid}/members")
    assert resp.status_code == 200, resp.text
    by_email = {m["email"]: m for m in resp.json()}

    assert by_email["perms-owner@example.no"]["permissions"] == sorted(
        p.value for p in permissions_for(OrganizationRole.OWNER)
    )
    assert by_email["perms-viewer@example.no"]["permissions"] == sorted(
        p.value for p in permissions_for(OrganizationRole.VIEWER)
    )
    assert Permission.LEDGER_WRITE.value in by_email["perms-owner@example.no"]["permissions"]
    assert Permission.LEDGER_WRITE.value not in by_email["perms-viewer@example.no"]["permissions"]
