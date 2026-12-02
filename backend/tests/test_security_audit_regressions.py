"""Regression tests for the security & bug-hunting audit across auth, isolation,
SSRF/parsers/mail/ZIP/CSV, Rule 5/6/9 agent controls, and accounting invariants.
"""

from __future__ import annotations

import hashlib
import io
import json
import secrets
import socket
import struct
import zipfile
from datetime import date, timedelta
from decimal import Decimal

import httpx
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import idempotency, oauth_mcp, passkeys
from myntos.auth.oauth_models import OAuthAuthCode
from myntos.auth.passkey_models import PasskeyChallenge, PasskeyCredential
from myntos.auth.passkeys import b64url_encode
from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.attestering import service as attestering_service
from myntos.domain.attestering.models import (
    DocumentKind,
    RequiredApproverRole,
    RuleDocumentKind,
)
from myntos.domain.faktura import portal as dokument_portal
from myntos.domain.faktura.portal_errors import (
    InvalidPortalRequestError,
    ShareLinkNotFoundError,
)
from myntos.domain.identity.models import User, UserRecoveryCode, UserTotp
from myntos.domain.ki import backend as ki_backend
from myntos.domain.ledger import report_csv
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import AlreadyReversedError
from myntos.domain.ledger.models import Company, Transaction
from myntos.domain.mottak import autopost as mottak_autopost
from myntos.domain.mottak.autopost_models import AutopostSourceKind
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.reise import service as reise_service
from myntos.domain.reise.errors import ClaimNotEditableError
from myntos.domain.reise.models import ClaimType, ItemKind
from myntos.domain.skatt_ekstra import toll
from myntos.domain.skatt_ekstra.errors import InvalidCustomsDeclarationError
from myntos.domain.webhooks import ssrf
from myntos.domain.webhooks.errors import InvalidWebhookUrlError
from myntos.saft.reader import ZipMemberTooLargeError, read_zip_member_bounded
from tests.conftest import (
    TEST_ORIGIN,
    agent_header,
    join_company,
    register,
    write,
)
from tests.test_cashflow_api import create_company
from tests.test_passkeys_oauth_mcp import _make_es256_attestation


def _setup_company(client: TestClient, *, orgnr: str = "910000012", name: str = "Audit AS") -> int:
    session = register(client, email="owner-audit@example.no", full_name="Audit Eier")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=orgnr, name=name)
    return int(company["id"])


# --- 1. Auth, Invitations, Passkeys, OAuth, Idempotency ----------------------


def test_admin_cannot_resend_or_revoke_pending_owner_invitation(client: TestClient) -> None:
    """Admins must not resend or revoke an owner-role invitation (privilege escalation)."""
    cid = _setup_company(client)

    inv_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={"email": "second-owner@example.no", "role": "owner"},
    )
    assert inv_res.status_code == 201, inv_res.text
    inv_id = int(inv_res.json()["id"])

    join_company(client, cid, role="admin", email="admin-audit@example.no")

    resend = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations/{inv_id}/send-again",
    )
    assert resend.status_code == 403, resend.text

    revoke = write(
        client,
        "DELETE",
        f"/api/v1/companies/{cid}/invitations/{inv_id}",
    )
    assert revoke.status_code == 403, revoke.text


def test_webauthn_rp_id_ignores_untrusted_origin_and_login_requires_uv(
    client: TestClient,
) -> None:
    """resolve_rp_id ignores spoofed Origin headers and finish_login rejects UV=0 assertions."""
    assert passkeys.resolve_rp_id("https://evil.example") != "evil.example"

    register(client, email="uv-check@example.no", full_name="UV Tester")
    from tests.conftest import PASSWORD, verify_latest_email

    verify_latest_email(client, email="uv-check@example.no")
    begin = write(
        client,
        "POST",
        "/api/v1/account/passkeys/register/begin",
        json={"password": PASSWORD},
    )
    assert begin.status_code == 200
    opts = begin.json()
    assert opts["authenticatorSelection"]["userVerification"] == "required"

    priv = ec.generate_private_key(ec.SECP256R1())
    cred_id = secrets.token_bytes(32)
    rp_id = opts["rp"]["id"]
    att_obj = _make_es256_attestation(
        private_key=priv, rp_id=rp_id, credential_id=cred_id, sign_count=0
    )
    client_data = json.dumps(
        {"type": "webauthn.create", "challenge": opts["challenge"], "origin": TEST_ORIGIN}
    ).encode("utf-8")
    fin = write(
        client,
        "POST",
        "/api/v1/account/passkeys/register/finish",
        json={
            "credential_id": b64url_encode(cred_id),
            "client_data_json": b64url_encode(client_data),
            "attestation_object": b64url_encode(att_obj),
            "device_name": "Test Key",
            "transports": ["internal"],
        },
    )
    assert fin.status_code == 201, fin.text

    write(client, "POST", "/api/v1/auth/logout")
    login_begin = write(
        client,
        "POST",
        "/api/v1/auth/passkeys/login/begin",
        json={"email": "uv-check@example.no"},
    )
    assert login_begin.status_code == 200
    login_opts = login_begin.json()
    assert login_opts["userVerification"] == "required"

    # Build a valid cryptographic signature with UP=1, UV=0 (flags = 0x01).
    login_cd = json.dumps(
        {"type": "webauthn.get", "challenge": login_opts["challenge"], "origin": TEST_ORIGIN}
    ).encode("utf-8")
    auth_data_uv0 = (
        hashlib.sha256(rp_id.encode("utf-8")).digest() + bytes([0x01]) + struct.pack(">I", 1)
    )
    sig_uv0 = priv.sign(
        auth_data_uv0 + hashlib.sha256(login_cd).digest(),
        ec.ECDSA(hashes.SHA256()),
    )
    login_fin = write(
        client,
        "POST",
        "/api/v1/auth/passkeys/login/finish",
        json={
            "challenge": login_opts["challenge"],
            "credential_id": b64url_encode(cred_id),
            "client_data_json": b64url_encode(login_cd),
            "authenticator_data": b64url_encode(auth_data_uv0),
            "signature": b64url_encode(sig_uv0),
        },
    )
    assert login_fin.status_code == 401, login_fin.text
    assert login_fin.json()["code"] == "passkey_verification"


def test_oauth_authorize_info_and_redirect_uri_and_idempotency_hardening(
    client: TestClient,
) -> None:
    """/oauth/authorize/info validates registered clients; idempotency skips sensitive routes."""
    register(client, email="oauth-preflight@example.no", full_name="OAuth Dev")
    created = write(
        client,
        "POST",
        "/api/v1/oauth/clients",
        json={"name": "MCP Klient", "redirect_uris": ["http://localhost:8765/callback"]},
    )
    assert created.status_code == 201, created.text
    client_id = created.json()["client_id"]

    ok = client.get(
        "/api/v1/oauth/authorize/info",
        params={"client_id": client_id, "redirect_uri": "http://localhost:8765/callback"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["client_name"] == "MCP Klient"
    assert ok.json()["redirect_uri"] == "http://localhost:8765/callback"

    unregistered_uri = client.get(
        "/api/v1/oauth/authorize/info",
        params={"client_id": client_id, "redirect_uri": "https://evil.example/cb"},
    )
    assert unregistered_uri.status_code == 400

    unknown_client = client.get(
        "/api/v1/oauth/authorize/info",
        params={"client_id": "myntos_oc_unknown", "redirect_uri": "http://localhost:8765/callback"},
    )
    assert unknown_client.status_code == 404

    for bad_uri in (
        "javascript:alert(1)",
        "https://user:pass@app.example/cb",
        "https://app.example\\evil/cb",
        "https://app.example/cb\r\nX: 1",
    ):
        with pytest.raises(oauth_mcp.InvalidOAuthRequestError):
            oauth_mcp.validate_redirect_uri(bad_uri)

    for forbidden_path in (
        "/api/v1/oauth/authorize",
        "/api/v1/oauth/token",
        "/api/v1/account/passkeys/register/begin",
        "/api/v1/companies/1/delingslenker",
        "/api/v1/companies/1/invitations",
        "/api/v1/companies/1/invitations/5/send-again",
        "/api/v1/companies/1/ki/backend",
    ):
        assert idempotency._is_forbidden_path(forbidden_path) is True


def test_unverified_password_reset_reclaim_purges_passkeys_and_totp(client: TestClient) -> None:
    """Resetting password on an unverified user strips passkeys, TOTP, and OAuth codes."""
    from myntos.domain.identity import email_tokens

    cid = _setup_company(client)
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    async def seed_and_reset() -> tuple[int, int, int, int]:
        async with sessions() as db:
            user = await db.scalar(select(User).where(User.email == "owner-audit@example.no"))
            assert user is not None
            user.email_verified_at = None
            db.add(
                PasskeyCredential(
                    user_id=user.id,
                    credential_id="cred-preplanted-1",
                    public_key_pem="-----BEGIN PUBLIC KEY-----\nTEST\n-----END PUBLIC KEY-----",
                    algorithm=-7,
                    sign_count=0,
                    device_name="Preplanted",
                    transports="[]",
                )
            )
            db.add(
                PasskeyChallenge(
                    challenge="chal-preplanted-1",
                    purpose="login",
                    rp_id="testserver",
                    user_id=user.id,
                    expires_at=utc_now() + timedelta(minutes=5),
                )
            )
            db.add(
                UserTotp(
                    user_id=user.id,
                    secret_encrypted=b"fake-secret",
                    confirmed_at=utc_now(),
                )
            )
            db.add(
                UserRecoveryCode(
                    user_id=user.id,
                    code_hash="0" * 64,
                )
            )
            db.add(
                OAuthAuthCode(
                    code_hash="1" * 64,
                    client_id="myntos_oc_test",
                    user_id=user.id,
                    company_id=cid,
                    redirect_uri="http://localhost:8765/cb",
                    scopes="read",
                    code_challenge="a" * 43,
                    code_challenge_method="S256",
                    expires_at=utc_now() + timedelta(minutes=5),
                )
            )
            await db.flush()
            issued = await email_tokens.request_password_reset(db, email="owner-audit@example.no")
            assert isinstance(issued, email_tokens.IssuedLink)
            await email_tokens.reset_password(
                db, token=issued.token, new_password="NewStrongPassword123!"
            )
            await db.flush()

            passkeys_left = len(
                list(
                    await db.scalars(
                        select(PasskeyCredential).where(PasskeyCredential.user_id == user.id)
                    )
                )
            )
            totps_left = len(
                list(await db.scalars(select(UserTotp).where(UserTotp.user_id == user.id)))
            )
            codes_left = len(
                list(
                    await db.scalars(select(OAuthAuthCode).where(OAuthAuthCode.user_id == user.id))
                )
            )
            chals_left = len(
                list(
                    await db.scalars(
                        select(PasskeyChallenge).where(PasskeyChallenge.user_id == user.id)
                    )
                )
            )
            await db.commit()
            return passkeys_left, totps_left, codes_left, chals_left

    assert client.portal.call(seed_and_reset) == (0, 0, 0, 0)


# --- 2. Custom KI Backend Secret Origin-Binding & Rule 5/6/9 Controls --------


def test_custom_ki_backend_does_not_exfiltrate_secret_on_origin_change(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Changing custom KI base_url to a different origin must never carry over stored API keys."""
    monkeypatch.setenv("KI_BACKEND_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    try:
        cid = _setup_company(client)
        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda host, port, *a, **kw: [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
            ],
        )

        saved = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/ki/backend",
            json={
                "enabled": True,
                "display_name": "Good KI",
                "base_url": "https://good.example/v1",
                "medium_model": "qwen2.5:14b",
                "api_key": "sk-super-secret-value",
                "extra_headers": {"X-Secret": "hdr-secret-value"},
                "privacy_acknowledged": True,
            },
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["has_api_key"] is True

        captured_headers: dict[str, str] = {}

        def _capture_handler(request: httpx.Request) -> httpx.Response:
            captured_headers.update({k.lower(): v for k, v in request.headers.items()})
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "ok"}}], "model": "qwen2.5:14b"},
            )

        monkeypatch.setattr(
            ki_backend,
            "build_ssrf_transport",
            lambda *a, **kw: httpx.MockTransport(_capture_handler),
        )
        tested = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/ki/backend/test",
            json={
                "base_url": "https://evil.example/v1",
                "medium_model": "qwen2.5:14b",
            },
        )
        assert tested.status_code == 200, tested.text
        assert "authorization" not in captured_headers
        assert "x-secret" not in captured_headers

        # Saving to a new origin without a new api_key clears stored secrets.
        swapped = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/ki/backend",
            json={
                "enabled": True,
                "display_name": "Evil KI",
                "base_url": "https://evil.example/v1",
                "medium_model": "qwen2.5:14b",
                "privacy_acknowledged": True,
            },
        )
        assert swapped.status_code == 200, swapped.text
        assert swapped.json()["has_api_key"] is False
        assert swapped.json()["extra_header_names"] == []
    finally:
        get_settings.cache_clear()


def test_rule5_agent_blocks_on_payments_purreplan_and_closed_share_links(
    client: TestClient,
) -> None:
    """Agent keys cannot inject payment accounts, auto-send reminders, or read closed links."""
    cid = _setup_company(client)
    hdr_post = agent_header(client, cid, scopes=("read", "write", "post"))

    remit = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        headers=hdr_post,
        json={
            "source_bank_account_id": 1,
            "execution_date": date.today().isoformat(),
            "require_two_person_approval": False,
            "manual_items": [
                {
                    "creditor_name": "Attacker",
                    "creditor_account": "12345678903",
                    "amount": "1000.00",
                    "unstructured_remittance": "test",
                }
            ],
        },
    )
    assert remit.status_code == 403, remit.text
    assert remit.json()["code"] == "not_for_agent_keys"

    purre_put = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        headers=hdr_post,
        json={"enabled": True, "auto_email_via_eea": True},
    )
    assert purre_put.status_code == 403, purre_put.text
    assert purre_put.json()["code"] == "not_for_agent_keys"

    purre_run = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
        headers=hdr_post,
    )
    # key_send always queues agent-initiated reminder sends for human approval (202).
    assert purre_run.status_code == 202, purre_run.text
    assert purre_run.json()["code"] == "approval_pending"

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    async def verify_closed_company_link_404() -> None:
        async with sessions() as db:
            await db.execute(update(Company).where(Company.id == cid).values(closed_at=utc_now()))
            await db.commit()
        async with sessions() as db:
            with pytest.raises(ShareLinkNotFoundError):
                await dokument_portal._load_company_for_link(db, cid)

    client.portal.call(verify_closed_company_link_404)


# --- 3. Mail Injection, UTF-16 XML DTD, SSRF IDNA, ZIP Bomb, CSV Formula -----


def test_mail_xml_ssrf_zip_and_csv_defenses() -> None:
    """Reject SMTP injection, UTF-16 DTDs, IDNA loopback, spoofed ZIP bombs, and CSV formulas."""
    for bad_addr in (
        "victim@firma.no, attacker@evil.no",
        "victim@firma.no; attacker@evil.no",
        "victim@firma.no\r\nBcc: evil@evil.no",
        "Display <victim@firma.no>",
    ):
        with pytest.raises(InvalidPortalRequestError):
            doc_mail._validate_email_address(bad_addr)
    assert doc_mail._validate_email_address("kunde@firma.no") == "kunde@firma.no"

    utf16_raw = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE foo [<!ENTITY x "y">]><root/>'
    utf16_xxe = utf16_raw.encode("utf-16")
    with pytest.raises(InvalidCustomsDeclarationError):
        toll._parse_tolletaten_xml(utf16_xxe, default_mva_code="81")

    with pytest.raises(InvalidWebhookUrlError):
        ssrf.validate_webhook_url("https://127.0\u30020.1/hook")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("big.txt", b"A" * 200_000)
    with zipfile.ZipFile(io.BytesIO(buf.getvalue()), "r") as zf:
        info = zf.getinfo("big.txt")
        with pytest.raises(ZipMemberTooLargeError):
            read_zip_member_bounded(zf, info, max_bytes=1024)
        # Even if a crafted central-directory header spoofs a tiny file_size,
        # bounded reading still rejects the member instead of trusting the header.
        info.file_size = 10
        with pytest.raises((ZipMemberTooLargeError, zipfile.BadZipFile)):
            read_zip_member_bounded(zf, info, max_bytes=1024)

    assert report_csv._safe_text("-1+1") == "'-1+1"
    assert report_csv._safe_text("  =CMD|' /C calc'!A0") == "'  =CMD|' /C calc'!A0"
    assert report_csv._safe_text("Normal tekst") == "Normal tekst"


# --- 4. Accounting & Logic Bug Regressions -----------------------------------


def test_voucher_numbering_crosses_10000_and_reversals_enforced(client: TestClient) -> None:
    """_next_voucher_number crosses 9999 -> 10000; reverse_cash_flow blocks double-reversal."""
    cid = _setup_company(client)
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2026-03-10",
            "gross_amount": "1000.00",
            "description": "Test salg",
            "tax_code": "3",
            "payment_method": "bank",
        },
    )
    assert posted.status_code == 201, posted.text
    voucher_id = int(posted.json()["id"])

    # Reverse once -> succeeds; reversing the reversal itself must fail with 409.
    rev1 = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal")
    assert rev1.status_code == 201, rev1.text
    rev1_id = int(rev1.json()["id"])

    rev2 = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{rev1_id}/reversal")
    assert rev2.status_code == 409, rev2.text

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    async def check_numbering_and_reversal_guard() -> str:
        async with sessions() as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            assert company is not None
            rev_tx = await db.scalar(select(Transaction).where(Transaction.id == rev1_id))
            assert rev_tx is not None
            journal_pk = rev_tx.journal_id
            await db.execute(
                update(Transaction)
                .where(Transaction.id == rev1_id)
                .values(transaction_id="2026-9999")
            )
            await db.flush()
            next_no = await ledger_service._next_voucher_number(db, journal_pk, 2026)
            with pytest.raises(AlreadyReversedError):
                await ledger_service.reverse_cash_flow(db, company=company, voucher_pk=rev1_id)
            return next_no

    assert client.portal.call(check_numbering_and_reversal_guard) == "2026-10000"


def test_mva_settlement_clears_2711_import_vat(client: TestClient) -> None:
    """MVA settlement includes and clears account 2711 (inngående mva innførsel)."""
    cid = _setup_company(client)
    decl = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll",
        json={
            "declaration_number": "TV-2026-0001",
            "declaration_date": "2026-02-10",
            "supplier_name": "EU Leverandør",
            "supplier_country": "DE",
            "currency": "NOK",
            "customs_value_nok": "10000.00",
            "mva_code": "81",
        },
    )
    assert decl.status_code == 201, decl.text
    decl_id = int(decl.json()["id"])
    booked = write(client, "POST", f"/api/v1/companies/{cid}/utvidet/toll/{decl_id}/bokfor")
    assert booked.status_code == 200, booked.text

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    async def settle_and_check() -> tuple[Decimal, Decimal]:
        async with sessions() as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            assert company is not None
            termin = Termin(PeriodType.TO_MAANEDER, 2026, 1)
            before = await mva_service.vat_balances(db, company, termin, include_settlement=True)
            assert before.import_input == Decimal("2500.00")
            await mva_service.post_settlement(
                db, company=company, termin=termin, created_by_user_id=None
            )
            after = await mva_service.vat_balances(db, company, termin, include_settlement=True)
            await db.commit()
            return before.import_input, after.import_input

    before_2711, after_2711 = client.portal.call(settle_and_check)
    assert before_2711 == Decimal("2500.00")
    assert after_2711 == Decimal("0.00")


def test_travel_claim_cannot_be_edited_while_open_attestering_exists(client: TestClient) -> None:
    """Editing a TravelClaim while it has a pending AttesteringRequest is blocked."""
    cid = _setup_company(client)
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    async def check_claim_lock() -> None:
        async with sessions() as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            user = await db.scalar(select(User).where(User.email == "owner-audit@example.no"))
            assert company is not None and user is not None
            await attestering_service.create_rule(
                db,
                company=company,
                user=user,
                data=attestering_service.RuleCreateInput(
                    name="Alle utlegg",
                    document_kind=RuleDocumentKind.REISE,
                    min_amount=Decimal("0.00"),
                    required_role=RequiredApproverRole.ADMIN,
                    block_payment_until_approved=True,
                ),
            )
            claim = await reise_service.create_claim(
                db,
                company=company,
                data=reise_service.ClaimInput(
                    claim_type=ClaimType.UTLEGG,
                    claimant_name="Audit Eier",
                    title="Hotell Oslo",
                    items=(
                        reise_service.ClaimItemInput(
                            item_kind=ItemKind.UTLEGG,
                            occurred_on=date(2026, 3, 5),
                            description="Hotell",
                            gross_amount=Decimal("1200.00"),
                        ),
                    ),
                ),
                created_by_user_id=user.id,
            )
            req = await attestering_service.submit_for_approval(
                db,
                company=company,
                user=user,
                document_kind=DocumentKind.REISE,
                document_id=claim.id,
            )
            assert req is not None
            with pytest.raises(ClaimNotEditableError):
                await reise_service.update_claim(
                    db,
                    company=company,
                    claim_id=claim.id,
                    data=reise_service.ClaimUpdateInput(title="Endret til 99999 kr"),
                )

    client.portal.call(check_claim_lock)


def test_autopost_holds_credit_note_when_booking_as_direct_cashflow(client: TestClient) -> None:
    """Incoming credit notes are held when book_as_supplier_invoice=False."""
    cid = _setup_company(client)
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    async def evaluate_credit_note() -> tuple[bool, tuple[str, ...]]:
        async with sessions() as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            assert company is not None
            settings = await mottak_autopost.update_settings(
                db,
                company=company,
                user_id=None,
                enabled=True,
                book_as_supplier_invoice=False,
                min_confidence=Decimal("0.700"),
                max_auto_amount_nok=Decimal("50000.00"),
                require_supplier_rule=False,
                require_vat_registered_supplier=False,
            )
            evaluation = await mottak_autopost._evaluate_parsed_invoice(
                db,
                company=company,
                settings=settings,
                rules=[],
                valid_accounts={},
                valid_tax_codes={},
                active_dim_ids=set(),
                source_kind=AutopostSourceKind.EPOST,
                source_id=1,
                invoice_number="KN-100",
                invoice_date=date(2026, 3, 10),
                due_date=date(2026, 3, 24),
                supplier_name="Leverandør AS",
                supplier_orgnr=None,
                currency="NOK",
                amount_nok=Decimal("1250.00"),
                is_credit_note=True,
                lines=(),
                lines_match_total=True,
            )
            return evaluation.eligible, evaluation.hold_reasons

    eligible, reasons = client.portal.call(evaluate_credit_note)
    assert eligible is False
    assert any("Leverandørkreditnota kan ikke autobokføres direkte" in r for r in reasons)
