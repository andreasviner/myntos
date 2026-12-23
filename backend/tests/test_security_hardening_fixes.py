"""Regression tests for security hardening fixes #29, #31, #32, #33, and #34.

Covers:
- #29: Approval target money summaries and TOCTOU target-fingerprint enforcement.
- #31: Pending invitation revocation on member removal/demotion and inviter re-check on accept.
- #32: Verified-email requirement and per-user/per-company sliding-window caps on document emails.
- #33: Explicit surfacing of inbound email attachments skipped past the 10-attachment cap.
- #34: Per-IP sliding-window login rate limiting against password spraying across accounts.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from myntos.auth import rate_limit
from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from tests.conftest import (
    PASSWORD,
    RecordingMailer,
    invite_to_company,
    join_company,
    register,
    verify_latest_email,
    write,
)
from tests.test_agent_approvals import _approve, _asking, _books
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_mottak_email import (
    ORG_A,
    PDF_BYTES,
    _build_email,
    _post_webhook,
    create_company,
    inbound_configured,  # noqa: F401
)

TODAY = utc_now().date()


# --- #29: Approval target summaries & TOCTOU amount-swap protection ----------------


def test_approval_card_shows_invoice_amount_and_blocks_toctou_amount_swap(
    client: TestClient,
) -> None:
    """Editing a draft invoice after hold must be refused with 409 approval_target_changed."""
    books = _books(client)
    cid = books["id"]
    header = _asking(client, cid)
    draft = create_draft(client, cid)

    held = client.post(f"/api/v1/companies/{cid}/faktura/{draft['id']}/utsted", headers=header)
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]

    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}").json()
    assert len(card["target"]) == 1
    target_line = card["target"][0]
    assert "Utkast til faktura til" in target_line
    # Draft is 15 000 net + 25 % MVA = 18 750,00 kr (1 line).
    assert "18 750,00 kr" in target_line
    assert "inkl. mva" in target_line
    assert "1 linje" in target_line

    # Agent mutates the draft from 18 750 kr to 1 875 000 kr while approval waits.
    patched = client.patch(
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        headers=header,
        json={
            "lines": [
                {
                    "description": "Rådgivning mars",
                    "quantity": "1000",
                    "unit_price": "1500.00",
                    "tax_code": "3",
                }
            ]
        },
    )
    assert patched.status_code == 200, patched.text

    # Re-reading the waiting card warns the human that the underlying document changed.
    card_after = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}").json()
    assert any(
        "endret etter at forespørselen ble opprettet" in line for line in card_after["target"]
    )

    # Human clicks Approve -> refused with 409 approval_target_changed, invoice stays draft.
    refused = _approve(client, cid, approval_id)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "approval_target_changed"

    doc = client.get(f"/api/v1/companies/{cid}/faktura/{draft['id']}").json()
    assert doc["status"] == "utkast"
    assert doc["document_number"] is None

    # A fresh approval request created AFTER the edit shows the new amount and succeeds.
    fresh_held = client.post(
        f"/api/v1/companies/{cid}/faktura/{draft['id']}/utsted", headers=header
    )
    assert fresh_held.status_code == 202, fresh_held.text
    fresh_id = fresh_held.json()["approval_id"]
    fresh_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{fresh_id}").json()
    assert any("1 875 000,00 kr" in line for line in fresh_card["target"])
    assert not any("Advarsel" in line for line in fresh_card["target"])

    approved = _approve(client, cid, fresh_id)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "done"
    issued_doc = client.get(f"/api/v1/companies/{cid}/faktura/{draft['id']}").json()
    assert issued_doc["status"] == "utstedt"


def test_approval_quote_shows_amount_and_blocks_toctou_mutation(client: TestClient) -> None:
    """Quotes also display total amount on approval cards and block TOCTOU edits before replay."""
    books = _books(client)
    cid = books["id"]
    header = _asking(client, cid)

    quote_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "kind": "tilbud",
            "buyer_name": "Kunde Tilbud AS",
            "buyer_orgnr": "915933149",
            "issue_date": TODAY.isoformat(),
            "valid_until": (TODAY + timedelta(days=14)).isoformat(),
            "lines": [
                {
                    "description": "Oppsett",
                    "quantity": "1",
                    "unit": "stk",
                    "unit_price": "2000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert quote_resp.status_code == 201, quote_resp.text
    quote = quote_resp.json()

    # Hold sending this quote via email (body-referenced document_ref_id) AND check target quote.
    held = client.post(
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        headers=header,
        json={
            "document_kind": "tilbud",
            "document_ref_id": quote["id"],
            "recipient_email": "kunde@tilbud.no",
        },
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]

    # Mutate the quote amount while approval waits.
    patched = client.patch(
        f"/api/v1/companies/{cid}/tilbud/{quote['id']}",
        headers=header,
        json={
            "lines": [
                {
                    "description": "Oppsett",
                    "quantity": "100",
                    "unit": "stk",
                    "unit_price": "2000.00",
                    "tax_code": "3",
                }
            ]
        },
    )
    assert patched.status_code == 200, patched.text

    refused = _approve(client, cid, approval_id)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "approval_target_changed"

    # Quote target description on a path-addressed approval includes amount and line count.
    ask_write = _asking(client, cid, post="all")
    held_convert = client.post(
        f"/api/v1/companies/{cid}/tilbud/{quote['id']}/til-faktura",
        headers=ask_write,
    )
    assert held_convert.status_code == 202, held_convert.text
    q_card = client.get(
        f"/api/v1/companies/{cid}/godkjenninger/{held_convert.json()['approval_id']}"
    ).json()
    assert any("250 000,00 kr" in line and "1 linje" in line for line in q_card["target"])


# --- #31: Removed / demoted admin invitation revocation & acceptance check --------


def test_removed_admin_invitation_is_revoked_and_cannot_be_accepted(client: TestClient) -> None:
    """Removing an admin immediately invalidates every pending invitation they issued."""
    owner_session = register(client, "eier@firma.no", full_name="Eier")
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": owner_session["memberships"][0]["organization_id"],
            "orgnr": "910000012",
            "name": "Firma AS",
            "first_financial_year": TODAY.year,
        },
    ).json()
    cid = company["id"]

    join_company(client, cid, email="admin@firma.no", role="admin", full_name="Admin A")
    backdoor_token = invite_to_company(client, cid, email="bakdor@firma.no", role="admin")

    # Owner signs back in and removes Admin A.
    write(client, "POST", "/api/v1/auth/logout")
    login = write(
        client, "POST", "/api/v1/auth/login", json={"email": "eier@firma.no", "password": PASSWORD}
    )
    assert login.status_code == 200, login.text

    members = client.get(f"/api/v1/companies/{cid}/members").json()
    admin_row = next(m for m in members if m["email"] == "admin@firma.no")
    removed = write(client, "DELETE", f"/api/v1/companies/{cid}/members/{admin_row['user_id']}")
    assert removed.status_code == 204, removed.text

    # Pending invitations created by Admin A are gone immediately.
    assert client.get(f"/api/v1/companies/{cid}/invitations").json() == []

    # Backdoor account cannot look up or accept the old invitation.
    write(client, "POST", "/api/v1/auth/logout")
    lookup = client.post("/api/v1/auth/invitations/lookup", json={"token": backdoor_token})
    assert lookup.status_code == 400
    assert lookup.json()["code"] == "invalid_invitation"

    register(client, "bakdor@firma.no", full_name="Bakdør")
    verify_latest_email(client, email="bakdor@firma.no")
    accepted = write(
        client, "POST", "/api/v1/auth/invitations/accept", json={"token": backdoor_token}
    )
    assert accepted.status_code == 400, accepted.text
    assert accepted.json()["code"] == "invalid_invitation"
    assert client.get(f"/api/v1/companies/{cid}/members").status_code == 404


def test_demoted_admin_and_owner_invitations_are_revoked_scoped_to_company(
    client: TestClient,
) -> None:
    """Demoting an admin or owner revokes pending invitations beyond their new role."""
    owner_session = register(client, "eier2@firma.no", full_name="Eier")
    org_id = owner_session["memberships"][0]["organization_id"]
    c1 = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": "910000012", "name": "Selskap En AS"},
    ).json()
    c2 = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": "910000020", "name": "Selskap To AS"},
    ).json()

    # Add second owner on c1 and admin on c2.
    join_company(client, c1["id"], email="med-eier@firma.no", role="owner", full_name="Medeier")
    owner_invite_tok = invite_to_company(client, c1["id"], email="ny-eier@firma.no", role="owner")
    member_invite_tok = invite_to_company(
        client, c1["id"], email="ny-medlem@firma.no", role="member"
    )

    # Original owner also adds med-eier as admin on c2, where med-eier invites someone.
    write(client, "POST", "/api/v1/auth/logout")
    write(
        client, "POST", "/api/v1/auth/login", json={"email": "eier2@firma.no", "password": PASSWORD}
    )
    c2_join_tok = invite_to_company(client, c2["id"], email="med-eier@firma.no", role="admin")
    write(client, "POST", "/api/v1/auth/logout")
    write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "med-eier@firma.no", "password": PASSWORD},
    )
    assert (
        write(
            client, "POST", "/api/v1/auth/invitations/accept", json={"token": c2_join_tok}
        ).status_code
        == 200
    )
    c2_invite_tok = invite_to_company(client, c2["id"], email="c2-kollega@firma.no", role="member")

    # Original owner demotes med-eier from owner -> admin on c1:
    # pending OWNER invite on c1 must be revoked; MEMBER invite on c1 and c2 invite survive.
    write(client, "POST", "/api/v1/auth/logout")
    write(
        client, "POST", "/api/v1/auth/login", json={"email": "eier2@firma.no", "password": PASSWORD}
    )
    members_c1 = client.get(f"/api/v1/companies/{c1['id']}/members").json()
    med_id = next(m["user_id"] for m in members_c1 if m["email"] == "med-eier@firma.no")

    demote_admin = write(
        client,
        "PATCH",
        f"/api/v1/companies/{c1['id']}/members/{med_id}",
        json={"role": "admin"},
    )
    assert demote_admin.status_code == 200, demote_admin.text
    assert (
        client.post("/api/v1/auth/invitations/lookup", json={"token": owner_invite_tok}).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/auth/invitations/lookup", json={"token": member_invite_tok}
        ).status_code
        == 200
    )

    # Demote further to member on c1: remaining c1 invite is revoked, c2 invite stays valid!
    demote_member = write(
        client,
        "PATCH",
        f"/api/v1/companies/{c1['id']}/members/{med_id}",
        json={"role": "member"},
    )
    assert demote_member.status_code == 200, demote_member.text
    assert (
        client.post(
            "/api/v1/auth/invitations/lookup", json={"token": member_invite_tok}
        ).status_code
        == 400
    )
    assert (
        client.post("/api/v1/auth/invitations/lookup", json={"token": c2_invite_tok}).status_code
        == 200
    )


def test_accept_invitation_verifies_inviter_role_even_if_row_survived(
    client: TestClient, database_url: str
) -> None:
    """Defense-in-depth: even if an invitation row survived, accept_invitation refuses it."""
    owner_session = register(client, "eier3@firma.no", full_name="Eier")
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": owner_session["memberships"][0]["organization_id"],
            "orgnr": "910000012",
            "name": "Defense AS",
        },
    ).json()
    cid = company["id"]
    admin_session = join_company(
        client, cid, email="admin3@firma.no", role="admin", full_name="Admin"
    )
    admin_uid = admin_session["user"]["id"]
    token = invite_to_company(client, cid, email="ghost@firma.no", role="admin")

    # Simulate a legacy or out-of-band membership deletion where the invitation row stayed in DB.
    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    with engine.begin() as conn:
        conn.execute(
            sa.text("DELETE FROM company_membership WHERE company_id = :cid AND user_id = :uid"),
            {"cid": cid, "uid": admin_uid},
        )
    engine.dispose()

    write(client, "POST", "/api/v1/auth/logout")
    register(client, "ghost@firma.no", full_name="Ghost")
    verify_latest_email(client, email="ghost@firma.no")
    refused = write(client, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert refused.status_code == 400, refused.text
    assert refused.json()["code"] == "invalid_invitation"
    assert "avsenderen" in refused.json()["detail"]


# --- #32: Unverified account & rate limit on document emails ----------------------


def test_unverified_account_cannot_send_document_email_and_verified_is_capped(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    outbox: RecordingMailer,
) -> None:
    """Unconfirmed accounts get 403; confirmed accounts hit 429 after the per-user cap."""
    del outbox
    sent: list[Any] = []
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.test.example")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@post.test.example")
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda msg, _s: sent.append(msg))
    get_settings.cache_clear()

    try:
        company = signed_in_company(client)
        cid = company["id"]
        inv = issue(client, cid, create_draft(client, cid)["id"]).json()

        # Unconfirmed account cannot send even a single document email.
        unverified = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/utsendelse/epost/send",
            json={
                "document_kind": "faktura",
                "document_ref_id": inv["id"],
                "recipient_email": "mottaker0@eksempel0.no",
            },
        )
        assert unverified.status_code == 403, unverified.text
        assert unverified.json()["code"] == "email_verification_required"
        assert sent == []

        # Confirm email -> sending works up to the per-user sliding-window cap (20), then 429.
        verify_latest_email(client)
        codes: dict[int, int] = {}
        last_429 = None
        for i in range(25):
            resp = write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/utsendelse/epost/send",
                json={
                    "document_kind": "faktura",
                    "document_ref_id": inv["id"],
                    "recipient_email": f"mottaker{i}@eksempel{i}.no",
                },
            )
            codes[resp.status_code] = codes.get(resp.status_code, 0) + 1
            if resp.status_code == 429:
                last_429 = resp
        assert codes == {201: 20, 429: 5}
        assert len(sent) == 20
        assert last_429 is not None
        assert last_429.json()["code"] == "document_email_rate_limited"
        assert "Retry-After" in last_429.headers
    finally:
        get_settings.cache_clear()


# --- #33: Inbound email > 10 attachments surfaced clearly -------------------------


def test_inbound_email_with_14_pdfs_surfaces_dropped_attachments_notice(
    client: TestClient,
    inbound_configured: None,  # noqa: F811
) -> None:
    """Attachments past the 10-file cap are surfaced on intake items and webhook response."""
    session = register(client)
    company = create_company(
        client, session["memberships"][0]["organization_id"], orgnr=ORG_A, name="Test AS"
    )
    cid = company["id"]
    raw = _build_email(
        attachments=[
            (f"kvittering-{i:02d}.pdf", PDF_BYTES + f"%{i}\n".encode(), "application", "pdf", None)
            for i in range(1, 15)
        ]
    )

    hook = _post_webhook(client, raw)
    assert hook.status_code == 200, hook.text
    hook_body = hook.json()
    assert hook_body["stored"] == 10
    assert hook_body["skipped_attachments"] == 4
    assert hook_body["dropped_attachments"] == 4
    assert hook_body["dropped_attachment_names"] == [
        "kvittering-11.pdf",
        "kvittering-12.pdf",
        "kvittering-13.pdf",
        "kvittering-14.pdf",
    ]
    assert hook_body["warning"] is not None
    assert "4 vedlegg ble utelatt" in hook_body["warning"]
    assert "kvittering-14.pdf" in hook_body["warning"]

    items = client.get(f"/api/v1/companies/{cid}/mottak/epost").json()
    assert len(items) == 10
    for item in items:
        assert len(item["intake_warnings"]) == 1
        notice = item["intake_warnings"][0]
        assert "for mange vedlegg" in notice.lower()
        assert "utelatt" in notice.lower()
        assert "kvittering-11.pdf" in notice
        assert "kvittering-14.pdf" in notice

    # Detail view also exposes readable notice without internal marker tags.
    detail = client.get(f"/api/v1/companies/{cid}/mottak/epost/{items[0]['id']}").json()
    assert "[Myntos-varsel]" not in (detail["body_excerpt"] or "")
    assert "kvittering-11.pdf" in (detail["body_excerpt"] or "")

    # Replaying the exact same email remains idempotent and still surfaces dropped count.
    again = _post_webhook(client, raw)
    assert again.status_code == 200
    assert again.json()["stored"] == 0
    assert again.json()["dropped_attachments"] == 4


def test_inbound_email_body_cannot_spoof_intake_warning_marker(
    client: TestClient,
    inbound_configured: None,  # noqa: F811
) -> None:
    """An untrusted sender embedding our internal marker text cannot forge an intake warning."""
    session = register(client)
    company = create_company(
        client, session["memberships"][0]["organization_id"], orgnr=ORG_A, name="Test AS"
    )
    cid = company["id"]
    raw = _build_email(
        body_text="Hei!\n[Myntos-varsel] Falskt varsel fra avsender.",
        attachments=[("ekte.pdf", PDF_BYTES, "application", "pdf", None)],
    )
    hook = _post_webhook(client, raw)
    assert hook.status_code == 200, hook.text
    assert hook.json()["dropped_attachments"] == 0
    assert hook.json()["warning"] is None

    items = client.get(f"/api/v1/companies/{cid}/mottak/epost").json()
    assert len(items) == 1
    assert items[0]["intake_warnings"] == []


# --- #34: Per-IP login rate limiting ----------------------------------------------


def test_login_password_spraying_across_accounts_is_throttled_per_ip(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """20 failed logins across distinct emails throttle the IP with 429 auth_rate_limited."""
    register(client, "valid@example.no", full_name="Gyldig Bruker")
    client.cookies.clear()

    # Spray 20 distinct non-existent addresses from the same client IP:
    # per-account lockout never triggers, yet the per-IP limiter stops attempt #21.
    for i in range(rate_limit._LOGIN_FAILED_MAX_PER_IP):
        resp = write(
            client,
            "POST",
            "/api/v1/auth/login",
            json={"email": f"spray-{i}@example.no", "password": "feil-passord-her"},
        )
        assert resp.status_code == 401, f"attempt {i}: {resp.status_code} {resp.text}"

    throttled = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "valid@example.no", "password": PASSWORD},
    )
    assert throttled.status_code == 429, throttled.text
    assert throttled.json()["code"] == "auth_rate_limited"
    assert "Retry-After" in throttled.headers

    # A different client IP is completely unaffected and can still sign in normally.
    monkeypatch.setattr(rate_limit, "client_ip", lambda _req: "198.51.100.42")
    other_ip_login = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "valid@example.no", "password": PASSWORD},
    )
    assert other_ip_login.status_code == 200, other_ip_login.text


def test_sliding_window_is_limited_and_record_expire_after_window() -> None:
    """Unit check: SlidingWindowLimiter expires old failed attempts cleanly."""
    limiter = rate_limit.SlidingWindowLimiter(window_seconds=60.0)
    assert limiter.is_limited("10.0.0.1", limit=2, now=100.0) == (False, 0)
    limiter.record("10.0.0.1", now=100.0)
    limiter.record("10.0.0.1", now=110.0)
    limited, retry_after = limiter.is_limited("10.0.0.1", limit=2, now=120.0)
    assert limited is True
    assert retry_after >= 40
    # After first hit expires at t=160.0, key is no longer limited.
    assert limiter.is_limited("10.0.0.1", limit=2, now=161.0) == (False, 0)


def test_login_totp_endpoint_respects_per_ip_rate_limit(client: TestClient) -> None:
    """Repeated invalid TOTP challenge guesses also trigger the per-IP login throttle."""
    for i in range(rate_limit._LOGIN_FAILED_MAX_PER_IP):
        resp = write(
            client,
            "POST",
            "/api/v1/auth/login/totp",
            json={"challenge_token": f"bogus-challenge-{i}", "code": "123456"},
        )
        assert resp.status_code == 401, resp.text

    blocked = write(
        client,
        "POST",
        "/api/v1/auth/login/totp",
        json={"challenge_token": "bogus-challenge-final", "code": "123456"},
    )
    assert blocked.status_code == 429, blocked.text
    assert blocked.json()["code"] == "auth_rate_limited"
    assert "Retry-After" in blocked.headers
