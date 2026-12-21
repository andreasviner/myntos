"""Tests for HTML/text email receipt PDF rendering, 30-day Søppelpost, and sender approval."""

from __future__ import annotations

import base64
import io
from datetime import timedelta
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select, update

from myntos.api.deps import get_document_storage
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.db.session import get_session
from myntos.domain.bilag import service as bilag_service
from myntos.domain.mottak import email_pdf
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak import spam as mottak_spam
from myntos.domain.mottak.models import IncomingMailDocument
from myntos.storage.base import ObjectNotFoundError
from tests.conftest import (
    PASSWORD,
    agent_header,
    agent_tokens,
    insert_incoming_ehf,
    join_company,
    register,
    write,
)
from tests.test_mottak_email import (
    ORG_A,
    ORG_B,
    PDF_BYTES,
    PNG_BYTES,
    THIS_YEAR,
    _build_email,
    _mark_user_verified,
    _post_webhook,
    create_company,
    inbound_configured,
)

# Re-export pytest fixture so pytest discovers it cleanly in this module.
__all__ = ["inbound_configured"]

_STRIPE_HTML_RECEIPT = """<!doctype html>
<html>
  <head>
    <title>Receipt from CloudHost AS</title>
    <style>body { color: #111; } .hidden { display: none; }</style>
    <script>alert('xss')</script>
  </head>
  <body>
    <div style="display:none">Hidden preheader tracking text</div>
    <h1>Kvittering fra CloudHost AS</h1>
    <p>Org.nr. 999 888 777 MVA</p>
    <p>Dato: 16.12.2026</p>
    <table>
      <tr><th>Beskrivelse</th><th>Beløp</th></tr>
      <tr><td>Skyserver desember (æøå)</td><td>1 000,00 kr</td></tr>
      <tr><td>MVA 25 %</td><td>250,00 kr</td></tr>
      <tr><td>Totalt å betale</td><td>1 250,00 kr</td></tr>
    </table>
    <p>Betalt med bedriftskort.</p>
  </body>
</html>
"""


def test_render_email_body_pdf_strips_scripts_hidden_text_and_keeps_readable_text() -> None:
    now = utc_now()
    pdf_bytes = email_pdf.render_email_body_pdf(
        sender_email="receipts@cloudhost.no",
        sender_name="CloudHost AS",
        envelope_from="bounce@mail.cloudhost.no",
        reply_to=None,
        recipient_address="test@myntos.no",
        subject="Fwd: Kvittering for betaling #4201",
        sent_at=now,
        received_at=now,
        spf_result="pass",
        dkim_result="pass",
        dmarc_result="pass",
        raw_sha256="abcdef0123456789" * 4,
        body_text="Fallback plain text",
        body_html=_STRIPE_HTML_RECEIPT,
    )

    assert bilag_service.validate_document(pdf_bytes) == "application/pdf"
    reader = PdfReader(io.BytesIO(pdf_bytes))
    extracted = "\n".join(page.extract_text() or "" for page in reader.pages)

    assert "E-postkvittering" in extracted
    assert "CloudHost AS <receipts@cloudhost.no>" in extracted
    assert "test@myntos.no" in extracted
    assert "Skyserver desember (æøå)" in extracted
    assert "1 250,00 kr" in extracted
    assert "SPF: pass" in extracted
    assert "abcdef0123456789" in extracted
    assert "alert('xss')" not in extracted
    assert "Hidden preheader" not in extracted
    assert email_pdf.filename_for_email_body("Fwd: Re: Kvittering #4201") == (
        "epost-Kvittering-4201.pdf"
    )


def test_html_receipt_routing_member_vs_unknown_spam_and_inline_logo_fix(
    client: TestClient, inbound_configured: None
) -> None:
    session = register(client, email="eier@firma.no")
    _mark_user_verified(client, "eier@firma.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=ORG_A, name="Test AS")
    cid = company["id"]

    # 1) Verified company member forwarding an HTML-only receipt (with a 12 KiB
    # inline brand logo) -> renders HTML to PDF and lands directly in Mottatt (ny)!
    inline_logo = PNG_BYTES + b"\x00" * 12_000
    member_html = _build_email(
        from_header="Eier <eier@firma.no>",
        subject="Fwd: Kvittering CloudHost AS",
        body_text="Se HTML-kvittering.",
        body_html=_STRIPE_HTML_RECEIPT,
        message_id="<html-member@firma.no>",
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
        attachments=[("brand-logo.png", inline_logo, "image", "png", "<logo@cloudhost.no>")],
    )
    res_member = _post_webhook(client, member_html, envelope_from="eier@firma.no")
    assert res_member.status_code == 200, res_member.text
    assert res_member.json()["status"] == "accepted"
    assert res_member.json()["stored"] == 1
    assert res_member.json()["reason"] == "rendered_from_body"

    inbox_items = client.get(f"/api/v1/companies/{cid}/mottak/epost?status=ny").json()
    assert len(inbox_items) == 1
    member_doc = inbox_items[0]
    assert member_doc["content_type"] == "application/pdf"
    assert member_doc["rendered_from_body"] is True
    assert member_doc["spam_expires_at"] is None
    assert member_doc["sender_trust"] == "egen_bruker"
    assert member_doc["hint_gross_amount"] == "1250.00"

    # 2) Unknown sender HTML-only receipt -> quarantined in Søppelpost (status=spam)
    # with 30-day expiry, excluded from /mottak/antall and default listing!
    unknown_html = _build_email(
        from_header="Stripe Receipts <receipts@stripe.com>",
        subject="Your receipt from Stripe",
        body_text="Receipt total 499,00 kr",
        body_html=_STRIPE_HTML_RECEIPT,
        message_id="<html-unknown@stripe.com>",
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
    )
    res_spam = _post_webhook(client, unknown_html, envelope_from="receipts@stripe.com")
    assert res_spam.status_code == 200, res_spam.text
    assert res_spam.json()["status"] == "accepted"
    assert res_spam.json()["stored"] == 1
    assert res_spam.json()["reason"] == "quarantined_as_spam"

    # Unbooked total excludes spam, while spam count is exposed explicitly
    assert client.get(f"/api/v1/companies/{cid}/mottak/antall").json() == {
        "total": 1,
        "ehf": 0,
        "epost": 1,
        "spam": 1,
        "epost_totalt": 1,
        "epost_bokfort": 0,
        "epost_avvist": 0,
        "epost_mulige_duplikater": 0,
    }
    settings = client.get(f"/api/v1/companies/{cid}/mottak/epost-innstillinger").json()
    assert settings["spam_count"] == 1

    # Default list (status omitted) excludes spam; ?status=spam returns it
    all_non_spam = client.get(f"/api/v1/companies/{cid}/mottak/epost").json()
    assert len(all_non_spam) == 1
    spam_items = client.get(f"/api/v1/companies/{cid}/mottak/epost?status=spam").json()
    assert len(spam_items) == 1
    spam_doc = spam_items[0]
    assert spam_doc["status"] == "spam"
    assert spam_doc["rendered_from_body"] is True
    assert spam_doc["spam_expires_at"] is not None
    assert spam_doc["sender_email"] == "receipts@stripe.com"

    # Booking or dismissing directly from spam is refused with 409 mail_document_in_spam
    book_spam = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{spam_doc['id']}/bokfor",
        json={
            "type_code": "datakostnad",
            "occurred_on": f"{THIS_YEAR}-12-16",
            "gross_amount": "1250.00",
        },
    )
    assert book_spam.status_code == 409
    assert book_spam.json()["code"] == "mail_document_in_spam"

    dismiss_spam = write(
        client, "POST", f"/api/v1/companies/{cid}/mottak/epost/{spam_doc['id']}/avvis"
    )
    assert dismiss_spam.status_code == 409
    assert dismiss_spam.json()["code"] == "mail_document_in_spam"

    # 3) Even under strict kun_godkjente, unconfirmed HTML-only emails still land in Søppelpost
    # (so Spam stays useful), while unapproved PDF attachments stay strictly rejected!
    strict = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/mottak/epost-innstillinger",
        json={"sender_policy": "kun_godkjente"},
    )
    assert strict.status_code == 200

    strict_html = _build_email(
        from_header="Paddle <help@paddle.com>",
        subject="Your Paddle receipt",
        body_text="Paid 200,00 kr",
        body_html="<p>Your receipt for Software Pro: Totalt 200,00 kr</p>",
        message_id="<strict-html@paddle.com>",
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
    )
    res_strict_html = _post_webhook(client, strict_html, envelope_from="help@paddle.com")
    assert res_strict_html.status_code == 200
    assert res_strict_html.json()["reason"] == "quarantined_as_spam"
    assert res_strict_html.json()["stored"] == 1

    strict_pdf = _build_email(
        from_header="Stranger <evil@stranger.example>",
        subject="Fake invoice",
        message_id="<strict-pdf@stranger.example>",
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
        attachments=[("fake.pdf", PDF_BYTES, "application", "pdf", None)],
    )
    res_strict_pdf = _post_webhook(client, strict_pdf, envelope_from="evil@stranger.example")
    assert res_strict_pdf.status_code == 200
    assert res_strict_pdf.json()["status"] == "rejected"
    assert res_strict_pdf.json()["reason"] == "sender_not_allowed"

    # 4) Automated OOO auto-reply and empty email are ignored without filling Spam
    ooo = EmailMessage()
    ooo["From"] = "someone@example.no"
    ooo["To"] = "test@myntos.no"
    ooo["Subject"] = "Automatic reply: Out of office"
    ooo["Message-ID"] = "<ooo@example.no>"
    ooo["Auto-Submitted"] = "auto-replied"
    ooo.set_content("I am out of office until Monday.")
    res_ooo = _post_webhook(client, ooo.as_bytes(), envelope_from="someone@example.no")
    assert res_ooo.status_code == 200
    assert res_ooo.json()["status"] == "ignored"
    assert res_ooo.json()["reason"] == "no_supported_attachments"


def test_agent_key_approve_sender_always_requires_godkjenning_and_rescues_spam(
    client: TestClient, inbound_configured: None
) -> None:
    session = register(client, email="eier@firma.no")
    _mark_user_verified(client, "eier@firma.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=ORG_A, name="Test AS")
    cid = company["id"]

    # Send an HTML-only receipt from an unapproved vendor -> lands in Søppelpost
    raw_first = _build_email(
        from_header="Stripe <receipts@stripe.com>",
        subject="Receipt #1",
        body_text="Paid 300,00 kr",
        body_html=_STRIPE_HTML_RECEIPT,
        message_id="<stripe-1@stripe.com>",
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
    )
    assert (
        _post_webhook(client, raw_first, envelope_from="receipts@stripe.com").json()["reason"]
        == "quarantined_as_spam"
    )

    # Agent key with FULL direct write+post scopes (no approval_scopes!) STILL gets
    # held with 202 approval_pending on POST .../mottak/godkjente-avsendere.
    full_key_headers = agent_header(client, cid, scopes=("read", "write", "post"))
    held = client.post(
        f"/api/v1/companies/{cid}/mottak/godkjente-avsendere",
        json={"sender": "receipts@stripe.com", "move_spam_to_inbox": True},
        headers={**full_key_headers, "Myntos-Note": "Approve Stripe receipts for future mail"},
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]

    # Verify /godkjenning/ card details
    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}").json()
    assert card["always_approve"] is True
    assert card["sends_out"] is False
    assert card["label"] == "godkjenne en e-postavsender for Innboks"
    assert card["body"]["sender"] == "receipts@stripe.com"

    # Nothing changed before human approval
    assert (
        client.get(f"/api/v1/companies/{cid}/mottak/epost-innstillinger").json()["allowed_senders"]
        == []
    )
    assert len(client.get(f"/api/v1/companies/{cid}/mottak/epost?status=spam").json()) == 1

    # Human approves on /godkjenning/ -> adds sender AND rescues the waiting spam receipt!
    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": []},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "done"
    assert approved.json()["result"]["sender"] == "receipts@stripe.com"
    assert approved.json()["result"]["rescued_from_spam"] == 1

    settings = client.get(f"/api/v1/companies/{cid}/mottak/epost-innstillinger").json()
    assert "receipts@stripe.com" in settings["allowed_senders"]
    assert settings["spam_count"] == 0

    rescued = client.get(f"/api/v1/companies/{cid}/mottak/epost?status=ny").json()
    assert len(rescued) == 1
    assert rescued[0]["sender_trust"] == "godkjent"
    assert rescued[0]["spam_expires_at"] is None

    # Next HTML-only receipt from receipts@stripe.com lands directly in Mottatt (ny)!
    raw_second = _build_email(
        from_header="Stripe <receipts@stripe.com>",
        subject="Receipt #2",
        body_text="Paid 400,00 kr",
        body_html=_STRIPE_HTML_RECEIPT,
        message_id="<stripe-2@stripe.com>",
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
    )
    second = _post_webhook(client, raw_second, envelope_from="receipts@stripe.com")
    assert second.status_code == 200
    assert second.json()["reason"] == "rendered_from_body"
    assert len(client.get(f"/api/v1/companies/{cid}/mottak/epost?status=ny").json()) == 2


def test_spam_auto_purge_after_30_days_and_empty_company_deletion(
    client: TestClient, inbound_configured: None
) -> None:
    session = register(client, email="eier@firma.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=ORG_A, name="Test AS")
    cid = company["id"]

    # Insert two spam emails + rescue one of them to Mottatt
    for idx in (1, 2):
        raw = _build_email(
            from_header=f"vendor{idx}@unknown.example",
            subject=f"Order {idx}",
            body_text=f"Total {idx}00,00 kr",
            body_html=f"<p>Order {idx}: Totalt {idx}00,00 kr</p>",
            message_id=f"<purge-{idx}@unknown.example>",
            auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
        )
        assert (
            _post_webhook(client, raw, envelope_from=f"vendor{idx}@unknown.example").json()[
                "reason"
            ]
            == "quarantined_as_spam"
        )

    spam_rows = client.get(f"/api/v1/companies/{cid}/mottak/epost?status=spam").json()
    assert len(spam_rows) == 2
    keep_id = spam_rows[0]["id"]
    expire_id = spam_rows[1]["id"]

    # Rescue one via /gjenapne so it becomes permanently retained (ny, spam_expires_at=None)
    rescued = write(client, "POST", f"/api/v1/companies/{cid}/mottak/epost/{keep_id}/gjenapne")
    assert rescued.status_code == 200
    assert rescued.json()["status"] == "ny"
    assert rescued.json()["spam_expires_at"] is None

    # Age the remaining spam row past 30 days and run daily purge
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]

    async def age_and_purge() -> None:
        sessions = override()
        db = await sessions.__anext__()
        expired_key = await db.scalar(
            select(IncomingMailDocument.storage_key).where(IncomingMailDocument.id == expire_id)
        )
        kept_key = await db.scalar(
            select(IncomingMailDocument.storage_key).where(IncomingMailDocument.id == keep_id)
        )
        assert expired_key is not None and kept_key is not None
        # Not due yet
        assert await mottak_spam.due_for_spam_purge(db) is False
        # Backdate expiry
        await db.execute(
            update(IncomingMailDocument)
            .where(IncomingMailDocument.id == expire_id)
            .values(spam_expires_at=utc_now() - timedelta(days=1))
        )
        await db.flush()
        assert await mottak_spam.due_for_spam_purge(db) is True
        purged = await mottak_spam.purge_expired_spam(db, storage)
        await db.commit()
        assert purged == 1
        with pytest.raises(ObjectNotFoundError):
            await storage.load(expired_key)
        # Rescued item's PDF is still intact
        assert (await storage.load(kept_key)).startswith(b"%PDF-")

    assert client.portal is not None
    client.portal.call(age_and_purge)

    assert client.get(f"/api/v1/companies/{cid}/mottak/epost?status=spam").json() == []
    assert len(client.get(f"/api/v1/companies/{cid}/mottak/epost?status=ny").json()) == 1

    # An empty company that received ONLY unconfirmed spam still deletes immediately
    # (random spam must not lock an empty company into 5-year statutory retention).
    empty_co = create_company(client, org_id, orgnr=ORG_B, name="Tomt Spam AS")
    spam_only = _build_email(
        from_header="promo@spammer.example",
        to_header="tomtspam@myntos.no",
        subject="Newsletter",
        body_text="Buy now!",
        body_html="<p>Buy now!</p>",
        message_id="<spam-only@spammer.example>",
    )
    assert (
        _post_webhook(
            client,
            spam_only,
            envelope_from="promo@spammer.example",
            envelope_to="tomtspam@myntos.no",
        ).json()["reason"]
        == "quarantined_as_spam"
    )
    deleted = write(
        client,
        "POST",
        f"/api/v1/companies/{empty_co['id']}/sletting",
        json={"company_name": "Tomt Spam AS", "password": PASSWORD},
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["outcome"] == "deleted"


def test_duplicate_detection_flags_double_forwards_booked_vouchers_and_uploads(
    client: TestClient, inbound_configured: None
) -> None:
    session = register(client, email="eier@firma.no")
    _mark_user_verified(client, "eier@firma.no")
    org_id = session["memberships"][0]["organization_id"]
    comp_a = create_company(client, org_id, orgnr=ORG_A, name="Test AS")
    comp_b = create_company(client, org_id, orgnr=ORG_B, name="Andre AS")
    cid_a = comp_a["id"]
    cid_b = comp_b["id"]

    # 1) Double-forwarded PDF (different Message-ID, identical attachment) -> both stored,
    #    second copy flagged possible_duplicate_reason="same_file" pointing at the first.
    pdf_one = _build_email(
        from_header="Eier <eier@firma.no>",
        subject="Faktura fra Leverandor",
        message_id="<dup-pdf-1@firma.no>",
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
        attachments=[("faktura.pdf", PDF_BYTES, "application", "pdf", None)],
    )
    pdf_two = _build_email(
        from_header="Eier <eier@firma.no>",
        subject="Fwd: Faktura fra Leverandor",
        message_id="<dup-pdf-2@firma.no>",
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
        attachments=[("faktura-kopi.pdf", PDF_BYTES, "application", "pdf", None)],
    )
    assert _post_webhook(client, pdf_one, envelope_from="eier@firma.no").json()["stored"] == 1
    assert _post_webhook(client, pdf_two, envelope_from="eier@firma.no").json()["stored"] == 1

    items_a = client.get(f"/api/v1/companies/{cid_a}/mottak/epost?status=ny").json()
    assert len(items_a) == 2
    newer, older = items_a[0], items_a[1]
    assert older["possible_duplicate_reason"] is None
    assert newer["possible_duplicate_reason"] == "same_file"
    assert newer["possible_duplicate_of_mail_id"] == older["id"]

    # Company isolation: emailing the exact same PDF to Company B must NOT flag as duplicate.
    pdf_b = _build_email(
        from_header="Eier <eier@firma.no>",
        to_header="andre@myntos.no",
        subject="Faktura i selskap B",
        message_id="<dup-pdf-b@firma.no>",
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
        attachments=[("faktura.pdf", PDF_BYTES, "application", "pdf", None)],
    )
    assert (
        _post_webhook(
            client, pdf_b, envelope_from="eier@firma.no", envelope_to="andre@myntos.no"
        ).json()["stored"]
        == 1
    )
    items_b = client.get(f"/api/v1/companies/{cid_b}/mottak/epost?status=ny").json()
    assert len(items_b) == 1
    assert items_b[0]["possible_duplicate_reason"] is None

    # 2) Double-forwarded HTML email receipt with Fwd: prefix & Gmail forwarding header block ->
    #    rendered PDF timestamps differ, yet body_fingerprint flags same_email_body!
    html_one = _build_email(
        from_header="Eier <eier@firma.no>",
        subject="Kvittering fra CloudHost AS",
        body_text="Kvittering fra CloudHost AS",
        body_html=_STRIPE_HTML_RECEIPT,
        message_id="<dup-html-1@firma.no>",
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
    )
    forwarded_html = (
        "<html><body>"
        "<p>---------- Forwarded message ---------</p>"
        "<p>From: CloudHost AS &lt;billing@cloudhost.no&gt;</p>"
        "<p>Date: Wed, 16 Dec 2026 15:22:01 +0100</p>"
        "<p>Subject: Kvittering fra CloudHost AS</p>"
        "<p>To: eier@firma.no</p>" + _STRIPE_HTML_RECEIPT.split("<body>", 1)[1]
    )
    html_two = _build_email(
        from_header="Eier <eier@firma.no>",
        subject="Fwd: Kvittering fra CloudHost AS",
        body_text="Forwarded receipt",
        body_html=forwarded_html,
        message_id="<dup-html-2@firma.no>",
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
    )
    assert _post_webhook(client, html_one, envelope_from="eier@firma.no").json()["stored"] == 1
    assert _post_webhook(client, html_two, envelope_from="eier@firma.no").json()["stored"] == 1

    html_docs = [
        item
        for item in client.get(f"/api/v1/companies/{cid_a}/mottak/epost?status=ny").json()
        if item["rendered_from_body"]
    ]
    assert len(html_docs) == 2
    assert html_docs[1]["possible_duplicate_reason"] is None
    assert html_docs[0]["possible_duplicate_reason"] == "same_email_body"
    assert html_docs[0]["possible_duplicate_of_mail_id"] == html_docs[1]["id"]

    # 3) Direct upload of an already-existing PDF flags same_file too.
    uploaded = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/mottak/last-opp",
        files=[("files", ("duplikat.pdf", PDF_BYTES, "application/pdf"))],
    )
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()[0]["possible_duplicate_reason"] == "same_file"
    assert uploaded.json()[0]["possible_duplicate_of_mail_id"] is not None

    # 4) Emailing a PDF already attached to a posted voucher flags possible_duplicate_of_voucher_id!
    voucher_pdf = PDF_BYTES + b"\n%unique-voucher-receipt"
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/cashflow",
        json={
            "type_code": "datakostnad",
            "occurred_on": f"{THIS_YEAR}-12-10",
            "gross_amount": "500.00",
            "description": "Allerede bokfort kvittering",
        },
    )
    assert posted.status_code == 201, posted.text
    voucher_id = posted.json()["id"]
    att = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/cashflow/{voucher_id}/dokument",
        files={"file": ("bokfort.pdf", voucher_pdf, "application/pdf")},
    )
    assert att.status_code == 201, att.text

    mail_booked = _build_email(
        from_header="Eier <eier@firma.no>",
        subject="Allerede bokfort kvittering",
        message_id="<dup-booked-voucher@firma.no>",
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
        attachments=[("bokfort.pdf", voucher_pdf, "application", "pdf", None)],
    )
    assert _post_webhook(client, mail_booked, envelope_from="eier@firma.no").json()["stored"] == 1
    latest = client.get(f"/api/v1/companies/{cid_a}/mottak/epost?status=ny").json()[0]
    assert latest["possible_duplicate_reason"] == "same_file"
    assert latest["possible_duplicate_of_mail_id"] is None
    assert latest["possible_duplicate_of_voucher_id"] == voucher_id


def test_trust_tier_anti_spam_isolation_collapse_clusters_spoof_cap_and_fifo(
    client: TestClient,
    inbound_configured: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INBOUND_EMAIL_MAX_PER_HOUR", "2")
    get_settings.cache_clear()

    session = register(client, email="eier@firma.no")
    _mark_user_verified(client, "eier@firma.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=ORG_A, name="Test AS")
    cid = company["id"]

    # 1) Exact duplicate spam blast inside Søppelpost collapses silently before storing a 2nd row.
    spam_body = "<p>Cheap SEO offer: click here to rank #1 today on every search engine!</p>"
    for idx in (1, 2):
        raw = _build_email(
            from_header="promo@seo-bot.example",
            subject="Rank #1 today",
            body_text="Cheap SEO offer: click here to rank #1 today on every search engine!",
            body_html=spam_body,
            message_id=f"<spam-dup-{idx}@seo-bot.example>",
            auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
        )
        res = _post_webhook(client, raw, envelope_from="promo@seo-bot.example").json()
        if idx == 1:
            assert res["reason"] == "quarantined_as_spam"
            assert res["stored"] == 1
        else:
            assert res["status"] == "ignored"
            assert res["reason"] == "duplicate_spam"
            assert res["stored"] == 0

    # 2) Three distinct emails from one unknown sender trigger spam_sender_clusters AND
    #    must NEVER consume the confirmed-sender hourly budget (limit=2)!
    for idx in range(1, 4):
        raw = _build_email(
            from_header="kvitteringer@leverandor-ny.example",
            subject=f"Kvittering nr {idx}",
            body_text=f"Kvittering nr {idx} for skytjenester totalt {idx}50,00 kr",
            body_html=f"<p>Kvittering nr {idx} for skytjenester totalt {idx}50,00 kr</p>",
            message_id=f"<cluster-{idx}@leverandor-ny.example>",
            auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
        )
        res = _post_webhook(client, raw, envelope_from="kvitteringer@leverandor-ny.example")
        assert res.status_code == 200
        assert res.json()["reason"] == "quarantined_as_spam"

    settings = client.get(f"/api/v1/companies/{cid}/mottak/epost-innstillinger").json()
    assert settings["spam_count"] == 4  # 1 seo-bot + 3 cluster
    assert settings["hourly_limit"] == 2
    assert settings["spam_max_items"] == 300
    assert len(settings["spam_sender_clusters"]) == 1
    cluster = settings["spam_sender_clusters"][0]
    assert cluster["sender_email"] == "kvitteringer@leverandor-ny.example"
    assert cluster["count"] == 3

    # Confirmed company member STILL has their full 2/hour budget untouched by the 4 spam emails!
    for idx in (1, 2):
        body = f"Egen bekreftet kvittering nummer {idx} på {idx}00,00 kr betalt med kort."
        raw = _build_email(
            from_header="Eier <eier@firma.no>",
            subject=f"Egen kvittering {idx}",
            body_text=body,
            body_html=f"<p>{body}</p>",
            message_id=f"<member-ok-{idx}@firma.no>",
            auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
        )
        res = _post_webhook(client, raw, envelope_from="eier@firma.no")
        assert res.status_code == 200, res.text
        assert res.json()["reason"] == "rendered_from_body"

    # Approving the clustered sender rescues all 3 and clears spam_sender_clusters.
    approve_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/godkjente-avsendere",
        json={"sender": "kvitteringer@leverandor-ny.example", "move_spam_to_inbox": True},
    )
    assert approve_res.status_code == 200, approve_res.text
    assert approve_res.json()["rescued_from_spam"] == 3
    assert approve_res.json()["settings"]["spam_sender_clusters"] == []
    assert approve_res.json()["settings"]["spam_count"] == 1

    # 3) Direct service tests for hard-spoof per-sender cap and FIFO ring-buffer eviction.
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]

    async def check_spoof_and_fifo() -> None:
        sessions = override()
        db = await sessions.__anext__()

        # Spoofed unknown sender (dmarc=fail) capped at spoof_max_per_hour=2 -> 3rd returns rejected
        for idx in (1, 2, 3):
            spoof_text = f"Unique spoof message body number {idx} requesting urgent wire transfer."
            raw_spoof = _build_email(
                from_header="spoof@evil.example",
                subject=f"Fake payment {idx}",
                body_text=spoof_text,
                body_html=f"<p>{spoof_text}</p>",
                message_id=f"<spoof-{idx}@evil.example>",
                auth_headers=["mx.cloudflare.net; spf=fail; dkim=fail; dmarc=fail"],
            )
            outcome = await mottak_service.ingest_inbound_email(
                db,
                storage,
                raw_mime=raw_spoof,
                envelope_from="spoof@evil.example",
                envelope_to="test@myntos.no",
                domain="myntos.no",
                max_per_hour=500,
                spoof_max_per_hour=2,
                spam_max_items=10,
            )
            if idx <= 2:
                assert outcome.outcome == "accepted"
                assert outcome.reason == "quarantined_as_spam"
            else:
                assert outcome.outcome == "rejected"
                assert outcome.reason == "spoof_rate_limited"
                assert outcome.stored == 0

        # Currently 3 active spam rows (1 seo-bot + 2 spoof). Ingest 1 more with spam_max_items=2
        # -> oldest 2 spam rows + their blobs are evicted FIFO, leaving exactly 2 active spam rows!
        oldest_rows = list(
            (
                await db.execute(
                    select(IncomingMailDocument.id, IncomingMailDocument.storage_key)
                    .where(
                        IncomingMailDocument.company_id == cid,
                        IncomingMailDocument.status == "spam",
                    )
                    .order_by(IncomingMailDocument.received_at.asc(), IncomingMailDocument.id.asc())
                )
            ).all()
        )
        assert len(oldest_rows) == 3
        evicted_key_1 = oldest_rows[0][1]

        newest_spam = _build_email(
            from_header="fresh@unknown.example",
            subject="Newest receipt",
            body_text="Brand new unique receipt content in spam ring buffer test.",
            body_html="<p>Brand new unique receipt content in spam ring buffer test.</p>",
            message_id="<fifo-newest@unknown.example>",
            auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
        )
        res_fifo = await mottak_service.ingest_inbound_email(
            db,
            storage,
            raw_mime=newest_spam,
            envelope_from="fresh@unknown.example",
            envelope_to="test@myntos.no",
            domain="myntos.no",
            max_per_hour=500,
            spam_max_items=2,
        )
        await db.commit()
        assert res_fifo.outcome == "accepted"
        assert await mottak_spam.count_spam_documents(db, company_id=cid) == 2
        with pytest.raises(ObjectNotFoundError):
            await storage.load(evicted_key_1)

    assert client.portal is not None
    client.portal.call(check_spoof_and_fifo)


def test_bulk_import_override_requires_godkjenning_and_lifts_hourly_limit(
    client: TestClient,
    inbound_configured: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INBOUND_EMAIL_MAX_PER_HOUR", "2")
    get_settings.cache_clear()

    session = register(client, email="eier@firma.no")
    _mark_user_verified(client, "eier@firma.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=ORG_A, name="Test AS")
    cid = company["id"]

    # Send 2 confirmed emails (hits the 2/hr limit); 3rd returns retryable HTTP 429.
    for idx in (1, 2):
        raw = _build_email(
            from_header="Eier <eier@firma.no>",
            subject=f"Kvittering {idx}",
            message_id=f"<bulk-pre-{idx}@firma.no>",
            auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
            attachments=[(f"inv-{idx}.pdf", PDF_BYTES, "application", "pdf", None)],
        )
        assert _post_webhook(client, raw, envelope_from="eier@firma.no").status_code == 200

    blocked = _post_webhook(
        client,
        _build_email(
            from_header="Eier <eier@firma.no>",
            subject="Kvittering 3",
            message_id="<bulk-pre-3@firma.no>",
            auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
            attachments=[("inv-3.pdf", PDF_BYTES, "application", "pdf", None)],
        ),
        envelope_from="eier@firma.no",
    )
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "inbound_email_rate_limited"

    # AI agent key with full direct write+post STILL waits on /godkjenning/ for /mottak/masseimport!
    key_headers = agent_header(client, cid, scopes=("read", "write", "post"))
    held = client.post(
        f"/api/v1/companies/{cid}/mottak/masseimport",
        json={"enabled": True, "hours": 24},
        headers={
            **key_headers,
            "Myntos-Note": "Lifting email cap for year-end bulk receipt import",
        },
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]
    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}").json()
    assert card["always_approve"] is True
    assert card["body"] == {"enabled": True, "hours": 24}

    # Human approves on /godkjenning/ -> bulk_import_until is now active!
    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": []},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "done"
    assert approved.json()["result"]["enabled"] is True
    assert approved.json()["result"]["bulk_import_until"] is not None

    # Now the 3rd and 4th emails pass straight through without 429!
    for idx in (3, 4):
        raw = _build_email(
            from_header="Eier <eier@firma.no>",
            subject=f"Kvittering {idx}",
            message_id=f"<bulk-post-{idx}@firma.no>",
            auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
            attachments=[(f"inv-{idx}.pdf", PDF_BYTES, "application", "pdf", None)],
        )
        ok = _post_webhook(client, raw, envelope_from="eier@firma.no")
        assert ok.status_code == 200, ok.text
        assert ok.json()["stored"] == 1

    # Admin turns bulk-import mode back off immediately -> hourly limit applies again!
    disabled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/masseimport",
        json={"enabled": False},
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["enabled"] is False
    assert disabled.json()["bulk_import_until"] is None

    blocked_again = _post_webhook(
        client,
        _build_email(
            from_header="Eier <eier@firma.no>",
            subject="Kvittering 5",
            message_id="<bulk-post-5@firma.no>",
            auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
            attachments=[("inv-5.pdf", PDF_BYTES, "application", "pdf", None)],
        ),
        envelope_from="eier@firma.no",
    )
    assert blocked_again.status_code == 429


def test_agent_key_counts_without_approval_and_mottak_mail_read_approval_lifecycle(
    client: TestClient, inbound_configured: None
) -> None:
    session = register(client, email="eier@firma.no")
    _mark_user_verified(client, "eier@firma.no")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=ORG_A, name="Test AS")
    cid = company["id"]

    # Seed: 1 unhandled EHF, 2 unhandled Mottatt emails (1 normal + 1 duplicate),
    # 1 booked Mottatt email, 1 dismissed Mottatt email, and 3 Søppelpost items from one sender.
    insert_incoming_ehf(client, cid)

    normal_pdf = PDF_BYTES + b"\n%normal-invoice"
    book_pdf = PDF_BYTES + b"\n%to-book"
    dismiss_pdf = PDF_BYTES + b"\n%to-dismiss"

    for idx, (msg_id, pdf_data) in enumerate(
        [
            ("<m-ny-1@firma.no>", normal_pdf),
            ("<m-ny-2-dup@firma.no>", normal_pdf),
            ("<m-book@firma.no>", book_pdf),
            ("<m-dismiss@firma.no>", dismiss_pdf),
        ],
        start=1,
    ):
        raw = _build_email(
            from_header="Eier <eier@firma.no>",
            subject=f"Faktura #{idx}",
            message_id=msg_id,
            auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
            attachments=[(f"inv-{idx}.pdf", pdf_data, "application", "pdf", None)],
        )
        assert _post_webhook(client, raw, envelope_from="eier@firma.no").json()["stored"] == 1

    ny_rows = client.get(f"/api/v1/companies/{cid}/mottak/epost?status=ny").json()
    by_subject = {row["subject"]: row for row in ny_rows}
    ny_mail_id = by_subject["Faktura #1"]["id"]

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{by_subject['Faktura #3']['id']}/bokfor",
        json={
            "type_code": "datakostnad",
            "occurred_on": f"{THIS_YEAR}-12-10",
            "gross_amount": "500.00",
        },
    )
    assert booked.status_code == 201, booked.text

    dismissed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{by_subject['Faktura #4']['id']}/avvis",
    )
    assert dismissed.status_code == 200, dismissed.text

    for idx in range(1, 4):
        spam_raw = _build_email(
            from_header="Stripe Receipts <receipts@stripe.com>",
            subject=f"Stripe receipt #{idx}",
            body_text=f"Payment #{idx} total {idx}00,00 kr",
            body_html=f"<p>Stripe receipt #{idx}: Totalt {idx}00,00 kr</p>",
            message_id=f"<spam-cluster-{idx}@stripe.com>",
            auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
        )
        assert (
            _post_webhook(client, spam_raw, envelope_from="receipts@stripe.com").json()["reason"]
            == "quarantined_as_spam"
        )

    # Issue a read-only external agent key (mottak_mail_read_allowed defaults to False).
    assert (
        write(
            client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True}
        ).status_code
        == 200
    )
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Ekstern KI", "scopes": ["read"], "approval_scopes": ["write"]},
    )
    assert made.status_code == 201, made.text
    key_id = int(made.json()["key"]["id"])
    assert made.json()["key"]["mottak_mail_read_allowed"] is False
    tokens = agent_tokens(client, made.json()["connection_key"])
    key_headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    me = client.get("/api/v1/agent/me", headers=key_headers)
    assert me.status_code == 200, me.text
    assert me.json()["mottak_mail_read_allowed"] is False

    # 1) Counts and inbox settings are readable with zero approval (spam sender clusters redacted).
    counts = client.get(f"/api/v1/companies/{cid}/mottak/antall", headers=key_headers)
    assert counts.status_code == 200, counts.text
    assert counts.json() == {
        "total": 3,
        "ehf": 1,
        "epost": 2,
        "spam": 3,
        "epost_totalt": 4,
        "epost_bokfort": 1,
        "epost_avvist": 1,
        "epost_mulige_duplikater": 1,
    }

    settings_before = client.get(
        f"/api/v1/companies/{cid}/mottak/epost-innstillinger", headers=key_headers
    )
    assert settings_before.status_code == 200, settings_before.text
    assert settings_before.json()["spam_count"] == 3
    assert settings_before.json()["spam_cluster_count"] == 1
    assert settings_before.json()["spam_sender_clusters"] == []
    assert settings_before.json()["member_emails"] == []

    # 2) Reading Mottatt / Søppelpost contents holds with 202 approval_pending
    #    (is_mottak_mail=True).
    for url in (
        f"/api/v1/companies/{cid}/mottak/epost",
        f"/api/v1/companies/{cid}/mottak/epost?status=spam",
        f"/api/v1/companies/{cid}/mottak/epost/{ny_mail_id}",
        f"/api/v1/companies/{cid}/mottak/epost/{ny_mail_id}/fil",
    ):
        held = client.get(url, headers=key_headers)
        assert held.status_code == 202, f"{url} -> {held.status_code}: {held.text}"
        assert held.json()["code"] == "approval_pending"
        card = client.get(
            f"/api/v1/companies/{cid}/godkjenninger/{held.json()['approval_id']}"
        ).json()
        assert card["is_mottak_mail"] is True
        assert card["key_mottak_mail_read_allowed"] is False

    # 3) Single approval WITHOUT allow_mottak_mail_future replays ?status=spam once, keeps flag off.
    held_spam = client.get(f"/api/v1/companies/{cid}/mottak/epost?status=spam", headers=key_headers)
    assert held_spam.status_code == 202
    spam_approval_id = held_spam.json()["approval_id"]
    approved_once = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{spam_approval_id}/godkjenn",
        json={"files": []},
    )
    assert approved_once.status_code == 200, approved_once.text
    assert approved_once.json()["status"] == "done"
    assert approved_once.json()["result_status"] == 200
    assert len(approved_once.json()["result"]) == 3
    assert (
        client.get(
            f"/api/v1/companies/{cid}/mottak/epost?status=spam", headers=key_headers
        ).status_code
        == 202
    )

    # 4) Single approval on /fil replays cleanly with base64 PDF payload.
    held_file = client.get(
        f"/api/v1/companies/{cid}/mottak/epost/{ny_mail_id}/fil", headers=key_headers
    )
    assert held_file.status_code == 202
    approved_file = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{held_file.json()['approval_id']}/godkjenn",
        json={"files": []},
    )
    assert approved_file.status_code == 200, approved_file.text
    file_result = approved_file.json()["result"]
    assert file_result["encoding"] == "base64"
    assert file_result["content_type"] == "application/pdf"
    assert base64.b64decode(file_result["data"]).startswith(b"%PDF-")

    # 5) allow_mottak_mail_future=True is rejected on non-mottak-mail approvals (422).
    held_sender = client.post(
        f"/api/v1/companies/{cid}/mottak/godkjente-avsendere",
        json={"sender": "billing@example.no"},
        headers={**key_headers, "Myntos-Note": "Add billing sender"},
    )
    assert held_sender.status_code == 202, held_sender.text
    bad_future = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{held_sender.json()['approval_id']}/godkjenn",
        json={"files": [], "allow_mottak_mail_future": True},
    )
    assert bad_future.status_code == 422, bad_future.text
    assert bad_future.json()["code"] == "invalid_agent_scope"

    # 6) Approving with allow_mottak_mail_future=True grants ongoing direct reading on this key.
    held_list = client.get(f"/api/v1/companies/{cid}/mottak/epost", headers=key_headers)
    assert held_list.status_code == 202
    approved_future = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{held_list.json()['approval_id']}/godkjenn",
        json={"files": [], "allow_mottak_mail_future": True},
    )
    assert approved_future.status_code == 200, approved_future.text
    assert approved_future.json()["status"] == "done"
    assert client.get("/api/v1/agent/me", headers=key_headers).json()["mottak_mail_read_allowed"]

    direct_list = client.get(f"/api/v1/companies/{cid}/mottak/epost", headers=key_headers)
    assert direct_list.status_code == 200, direct_list.text
    assert len(direct_list.json()) == 4

    direct_spam = client.get(
        f"/api/v1/companies/{cid}/mottak/epost?status=spam", headers=key_headers
    )
    assert direct_spam.status_code == 200, direct_spam.text
    assert len(direct_spam.json()) == 3

    direct_file = client.get(
        f"/api/v1/companies/{cid}/mottak/epost/{ny_mail_id}/fil", headers=key_headers
    )
    assert direct_file.status_code == 200
    assert direct_file.content.startswith(b"%PDF-")

    settings_after = client.get(
        f"/api/v1/companies/{cid}/mottak/epost-innstillinger", headers=key_headers
    ).json()
    assert len(settings_after["spam_sender_clusters"]) == 1
    assert settings_after["spam_sender_clusters"][0]["sender_email"] == "receipts@stripe.com"
    assert settings_after["member_emails"] == []

    # 7) Revoking ongoing access via PUT /agent-keys/{key_id}/mottak-epost re-engages 202 holds
    #    and hides spam_sender_clusters again; agent keys themselves get 403 not_for_agent_keys.
    agent_toggle = client.put(
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/mottak-epost",
        json={"allowed": False},
        headers=key_headers,
    )
    assert agent_toggle.status_code == 403, agent_toggle.text
    assert agent_toggle.json()["code"] == "not_for_agent_keys"

    revoked = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/mottak-epost",
        json={"allowed": False},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["mottak_mail_read_allowed"] is False

    assert (
        client.get(f"/api/v1/companies/{cid}/mottak/epost", headers=key_headers).status_code == 202
    )
    settings_revoked = client.get(
        f"/api/v1/companies/{cid}/mottak/epost-innstillinger", headers=key_headers
    ).json()
    assert settings_revoked["spam_cluster_count"] == 1
    assert settings_revoked["spam_sender_clusters"] == []
    assert settings_revoked["member_emails"] == []

    # 8) Employee (ansatt) key stays strictly blocked with 403 permission_denied, never 202.
    join_company(client, cid, email="ansatt-mottak@firma.no", role="ansatt")
    emp_made = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Ansatt KI", "scopes": ["read"]},
    )
    assert emp_made.status_code == 201, emp_made.text
    emp_tokens = agent_tokens(client, emp_made.json()["connection_key"])
    emp_headers = {"Authorization": f"Bearer {emp_tokens['access_token']}"}
    emp_resp = client.get(f"/api/v1/companies/{cid}/mottak/epost", headers=emp_headers)
    assert emp_resp.status_code == 403, emp_resp.text
    assert emp_resp.json()["code"] == "permission_denied"


def test_render_email_body_pdf_includes_full_sha256_sent_date_tables_and_inline_cid_qr() -> None:
    """Auditor PDF: full 64-char SHA-256, Sendt header, tables, and inline CID image."""
    from datetime import UTC, datetime

    from PIL import Image

    # Build a valid 32x32 PNG QR-like graphic (above 16x16 tracking-pixel floor).
    qr_buf = io.BytesIO()
    img = Image.new("RGB", (32, 32), (255, 255, 255))
    for x in range(6, 26):
        img.putpixel((x, 6), (0, 0, 0))
        img.putpixel((x, 25), (0, 0, 0))
    img.save(qr_buf, format="PNG")
    qr_png = qr_buf.getvalue()

    full_sha = "0123456789abcdef" * 4
    sent_at = datetime(2026, 11, 11, 18, 54, tzinfo=UTC)
    received_at = datetime(2026, 12, 16, 19, 15, tzinfo=UTC)
    html_body = """<!doctype html>
    <html><body>
      <h2>Order summary</h2>
      <table>
        <tr><th>Beskrivelse</th><th>Beløp</th></tr>
        <tr><td>Item subtotal</td><td>USD 100.20</td></tr>
        <tr><td>Shipping fee</td><td>USD 45.80</td></tr>
        <tr><td>Sales tax</td><td>USD 36.50</td></tr>
        <tr><td>Total</td><td>USD 182.50</td></tr>
      </table>
      <p>Scan QR code for receipt:</p>
      <img src="cid:qr-receipt@vendor.example" width="120" height="120" alt="QR" />
      <img src="https://tracker.evil.example/pixel.png" width="1" height="1" />
    </body></html>
    """
    pdf_bytes = email_pdf.render_email_body_pdf(
        sender_email="andreas@firma.no",
        sender_name="Andreas Lindeman",
        envelope_from="andreas@firma.no",
        reply_to=None,
        recipient_address="dialga@myntos.no",
        subject="Fwd: Payment received (36027672501041854)",
        sent_at=sent_at,
        received_at=received_at,
        spf_result="none",
        dkim_result="pass",
        dmarc_result="pass",
        raw_sha256=full_sha,
        body_text=None,
        body_html=html_body,
        inline_images=(("qr-receipt@vendor.example", qr_png),),
    )

    assert pdf_bytes.startswith(b"%PDF-")
    # Inline CID PNG was normalised to JPEG and embedded as a PDF Image XObject.
    assert b"/Subtype /Image" in pdf_bytes
    assert b"/Im1" in pdf_bytes

    extracted = "\n".join(
        page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_bytes)).pages
    )
    # Full 64-character SHA-256 hash is printed untruncated in the footer.
    assert full_sha in extracted
    assert f"{full_sha[:16]}..." not in extracted
    # Both original Sendt (Date:) and Mottatt timestamps appear in the top metadata box.
    assert "Sendt:" in extracted
    assert "11.11.2026 19:54" in extracted
    assert "Mottatt:" in extracted
    assert "16.12.2026 20:15" in extracted
    # Table contents remain readable and intact.
    assert "Item subtotal" in extracted
    assert "USD 182.50" in extracted


@pytest.mark.asyncio
async def test_raw_eml_stored_verifiable_approval_gated_and_purged_with_spam(
    client: TestClient, inbound_configured: None
) -> None:
    """Rendered emails archive verifiable .eml matching PDF SHA-256 and purge with spam."""
    del inbound_configured
    import hashlib

    session = register(client, email="eml-owner@firma.no", full_name="Eml Eier")
    org_id = session["memberships"][0]["organization_id"]
    _mark_user_verified(client, "eml-owner@firma.no")
    cid = create_company(client, org_id, orgnr=ORG_A, name="Eml Test AS")["id"]
    settings = client.get(f"/api/v1/companies/{cid}/mottak/epost-innstillinger").json()
    inbox_addr = settings["address"]

    # 1) Confirmed member forwards HTML receipt -> stored in Mottatt with raw .eml archive.
    raw_confirmed = b"Date: Wed, 11 Nov 2026 18:54:23 +0000\r\n" + _build_email(
        from_header="Eml Eier <eml-owner@firma.no>",
        to_header=inbox_addr,
        subject="Kvittering Sky AS",
        body_html=_STRIPE_HTML_RECEIPT,
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass header.d=firma.no; dmarc=pass"],
        message_id="<eml-confirmed-1@firma.no>",
    )
    expected_sha = hashlib.sha256(raw_confirmed).hexdigest()
    resp = _post_webhook(
        client,
        envelope_to=inbox_addr,
        envelope_from="eml-owner@firma.no",
        raw_email=raw_confirmed,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["stored"] == 1

    items = client.get(f"/api/v1/companies/{cid}/mottak/epost?status=ny").json()
    assert len(items) == 1
    mail_id = items[0]["id"]
    detail = client.get(f"/api/v1/companies/{cid}/mottak/epost/{mail_id}").json()
    assert detail["has_raw_eml"] is True
    assert detail["raw_eml_sha256"] == expected_sha
    assert detail["sent_at"] is not None

    # Download raw .eml and verify its SHA-256 matches both API metadata and PDF footer.
    eml_resp = client.get(f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/eml")
    assert eml_resp.status_code == 200, eml_resp.text
    assert eml_resp.headers["content-type"].startswith("message/rfc822")
    assert hashlib.sha256(eml_resp.content).hexdigest() == expected_sha
    pdf_resp = client.get(f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/fil")
    pdf_text = "\n".join(
        page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_resp.content)).pages
    )
    assert expected_sha in pdf_text

    # Unapproved external agent key is held with 202 approval_pending on /eml.
    assert (
        write(
            client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True}
        ).status_code
        == 200
    )
    key_made = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Eml Agent", "scopes": ["read"]},
    )
    assert key_made.status_code == 201, key_made.text
    tokens = agent_tokens(client, key_made.json()["connection_key"])
    key_headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    held = client.get(f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/eml", headers=key_headers)
    assert held.status_code == 202, held.text
    assert held.json()["code"] == "approval_pending"

    # 2) Unconfirmed spam also archives raw .eml; 30-day purge deletes BOTH PDF + .eml blobs.
    raw_spam = _build_email(
        from_header="Ukjent <promo@unknown-shop.example>",
        to_header=inbox_addr,
        subject="Tilbud uten PDF",
        body_html="<p>Hei, her er et reklamebrev med mer enn tyve lesbare tegn i kroppen.</p>",
        auth_headers=["mx.cloudflare.net; spf=pass; dkim=pass; dmarc=pass"],
        message_id="<eml-spam-1@unknown-shop.example>",
    )
    spam_resp = _post_webhook(
        client,
        envelope_to=inbox_addr,
        envelope_from="promo@unknown-shop.example",
        raw_email=raw_spam,
    )
    assert spam_resp.status_code == 200, spam_resp.text
    spam_items = client.get(f"/api/v1/companies/{cid}/mottak/epost?status=spam").json()
    assert len(spam_items) == 1
    spam_id = spam_items[0]["id"]

    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]
    get_db = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
    async for db in get_db():
        spam_doc = await db.get(IncomingMailDocument, spam_id)
        assert spam_doc is not None
        pdf_key = spam_doc.storage_key
        eml_key = spam_doc.raw_eml_storage_key
        assert eml_key is not None
        await db.execute(
            update(IncomingMailDocument)
            .where(IncomingMailDocument.id == spam_id)
            .values(spam_expires_at=utc_now() - timedelta(days=1))
        )
        purged = await mottak_spam.purge_expired_spam(db, storage)
        await db.commit()
        assert purged == 1
        with pytest.raises(ObjectNotFoundError):
            await storage.load(pdf_key)
        with pytest.raises(ObjectNotFoundError):
            await storage.load(eml_key)


def test_inbox_auto_analyze_settings_default_on_and_configurable(
    client: TestClient, inbound_configured: None
) -> None:
    """Automatic Mottatt KI analysis defaults to on at Lite (free) and is configurable."""
    del inbound_configured
    session = register(client, email="autoki-owner@firma.no", full_name="Auto KI Eier")
    org_id = session["memberships"][0]["organization_id"]
    _mark_user_verified(client, "autoki-owner@firma.no")
    cid = create_company(client, org_id, orgnr=ORG_B, name="Auto KI AS")["id"]

    initial = client.get(f"/api/v1/companies/{cid}/mottak/epost-innstillinger").json()
    assert initial["auto_analyze_enabled"] is True
    assert initial["auto_analyze_level"] == "free"

    updated = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/mottak/epost-innstillinger",
        json={"auto_analyze_enabled": False, "auto_analyze_level": "thinking"},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["auto_analyze_enabled"] is False
    assert body["auto_analyze_level"] == "thinking"

    bad = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/mottak/epost-innstillinger",
        json={"auto_analyze_level": "invalid_tier"},
    )
    assert bad.status_code == 422, bad.text
