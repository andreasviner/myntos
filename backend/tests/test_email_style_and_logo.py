"""Tests for outbound email appearance (`epost-utseende`) and company logo embedding."""

from __future__ import annotations

import io
from datetime import date
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from myntos.core import doc_mail
from myntos.core.doc_mail import (
    DocumentAttachment,
    InlineImage,
    build_document_mime_message,
)
from myntos.domain.faktura.logo import EmailLogoImage, EmailLogoLayout
from myntos.domain.faktura.models import PdfStyle
from myntos.domain.faktura.portal_email import (
    build_sample_email_preview,
    compose_email_bodies,
    email_logo_content_id,
    email_logo_data_url,
)
from tests.conftest import join_company, register, verify_latest_email, write
from tests.test_faktura_api import create_draft, issue, make_company


def _make_png_bytes(width: int = 160, height: int = 48) -> bytes:
    image = Image.new("RGBA", (width, height), (20, 90, 160, 220))
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(width: int = 160, height: int = 48) -> bytes:
    image = Image.new("RGB", (width, height), (20, 90, 160))
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _configure_fake_eea_smtp(monkeypatch: pytest.MonkeyPatch) -> list[EmailMessage]:
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea-relay.eu")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USERNAME", "faktura-user")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PASSWORD", "hemmelig")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos-eea.no")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USE_TLS", "true")

    captured: list[EmailMessage] = []

    def fake_smtp(message: EmailMessage, _settings: doc_mail.EeaDocMailSettings) -> None:
        captured.append(message)

    monkeypatch.setattr(doc_mail, "_deliver_smtp", fake_smtp)
    return captured


def _html_body_of(msg: EmailMessage) -> str:
    for part in msg.walk():
        if part.get_content_type() == "text/html":
            payload = part.get_content()
            assert isinstance(payload, str)
            return payload
    raise AssertionError("No text/html part found in EmailMessage")


def _inline_images_of(msg: EmailMessage) -> list[tuple[str | None, str, bytes]]:
    found: list[tuple[str | None, str, bytes]] = []
    for part in msg.walk():
        if part.get_content_maintype() == "image":
            raw = part.get_payload(decode=True)
            assert isinstance(raw, bytes)
            found.append((part.get("Content-ID"), part.get_content_type(), raw))
    return found


def test_compose_email_bodies_supports_all_styles_and_logo_layouts() -> None:
    """Every style + logo placement renders valid HTML and respects Kontrast framing and `none`."""
    fake_src = f"cid:{email_logo_content_id()}"
    for style in PdfStyle:
        for layout in EmailLogoLayout:
            _text, html = compose_email_bodies(
                heading="Faktura 2026-0042",
                seller_name="Nordlys Konsult AS",
                summary_lines=[
                    "Beløp: 12 500,00 kr",
                    "Forfallsdato: 29.05.2026",
                    "Kontonummer: 1503.12.34567",
                    "KID: 4499479667",
                ],
                custom_message="Takk for oppdraget.",
                portal_url="https://myntos.no/vis-dokument/#token=demo",
                language="nb",
                reply_to="post@nordlys.no",
                style=style,
                logo_src=fake_src,
                logo_layout=layout,
                logo_width_px=180,
                logo_height_px=60,
            )
            if layout == EmailLogoLayout.NONE:
                assert "<img " not in html
                assert "Nordlys Konsult AS" in html
            else:
                assert f'src="{fake_src}"' in html
                if layout == EmailLogoLayout.COMPACT_NAME:
                    assert 'alt="Nordlys Konsult AS"' in html
                else:
                    assert "Nordlys Konsult AS" in html
                if layout == EmailLogoLayout.TOP_RIGHT:
                    assert 'align="right" valign="top"' in html
                    assert "Faktura 2026-0042" in html
                if style == PdfStyle.KONTRAST:
                    assert "background:#ffffff;" in html


def test_build_sample_email_preview_nb_and_en() -> None:
    """Sample email preview embeds a data URL logo and localises subject/body cleanly."""
    logo = EmailLogoImage(jpeg_bytes=_make_jpeg_bytes(), width_px=160, height_px=48)
    preview_nb = build_sample_email_preview(
        seller_name="Eksempel Selskap AS",
        reply_to="post@eksempel.no",
        document_number="2026-0001",
        issue_date=date(2026, 5, 15),
        bank_account="15031234567",
        payment_reference="4499479667",
        style=PdfStyle.MODERNE,
        logo_layout=EmailLogoLayout.TOP_RIGHT,
        logo=logo,
        portal_base_url="https://myntos.no",
        language="nb",
    )
    assert "Eksempel Selskap AS" in preview_nb.subject
    assert "data:image/jpeg;base64," in preview_nb.html_body
    assert 'align="right" valign="top"' in preview_nb.html_body
    assert preview_nb.has_logo is True
    assert preview_nb.style is PdfStyle.MODERNE
    assert preview_nb.logo_layout is EmailLogoLayout.TOP_RIGHT
    assert email_logo_data_url(logo).startswith("data:image/jpeg;base64,")

    preview_en = build_sample_email_preview(
        seller_name="Eksempel Selskap AS",
        reply_to=None,
        document_number="2026-0001",
        issue_date=date(2026, 5, 15),
        bank_account="15031234567",
        payment_reference=None,
        style=PdfStyle.KLASSISK,
        logo_layout=EmailLogoLayout.NONE,
        logo=logo,
        portal_base_url="https://myntos.no",
        language="en",
    )
    assert "Invoice" in preview_en.subject
    assert "<img " not in preview_en.html_body
    assert preview_en.has_logo is True


def test_build_document_mime_message_embeds_cid_inline_image_with_pdf() -> None:
    """Inline images produce multipart/related under HTML while preserving PDF attachments."""
    logo_bytes = _make_jpeg_bytes()
    msg = build_document_mime_message(
        sender_email="faktura@myntos-eea.no",
        sender_name="Nordlys AS",
        recipient_email="kunde@example.no",
        reply_to="post@nordlys.no",
        subject="Faktura 2026-0001 fra Nordlys AS",
        text_body="Hei, her er fakturaen.",
        html_body=(
            f'<html><body><img src="cid:{email_logo_content_id()}" '
            'alt="Nordlys AS" /></body></html>'
        ),
        attachments=(
            DocumentAttachment(
                filename="faktura-2026-0001.pdf",
                data=b"%PDF-1.4\n%%EOF\n",
                content_type="application/pdf",
            ),
        ),
        inline_images=(
            InlineImage(
                content_id=email_logo_content_id(),
                filename="firmalogo.jpg",
                data=logo_bytes,
                content_type="image/jpeg",
            ),
        ),
    )

    inline_imgs = _inline_images_of(msg)
    assert len(inline_imgs) == 1
    cid, content_type, raw = inline_imgs[0]
    assert cid == f"<{email_logo_content_id()}>"
    assert content_type == "image/jpeg"
    assert raw == logo_bytes

    attachments = list(msg.iter_attachments())
    assert [part.get_filename() for part in attachments] == ["faktura-2026-0001.pdf"]

    related_parts = [p for p in msg.walk() if p.get_content_type() == "multipart/related"]
    assert len(related_parts) == 1


def test_email_style_api_roundtrip_permissions_and_isolation(client: TestClient) -> None:
    """Companies can configure email style & logo layout independently of PDF settings."""
    session = register(client, "email-style@example.no", full_name="Epost Eier")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(client, org_id, orgnr="910000047", name="Epost Stil AS")
    cid = company["id"]
    assert company["invoice_pdf_style"] == "standard"
    assert company["logo_layout"] == "side_by_side"
    assert company["invoice_email_style"] == "standard"
    assert company["email_logo_layout"] == "side_by_side"

    # Before an explicit email override is set, changing PDF defaults propagates to email defaults.
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faktura/utseende",
            json={"invoice_pdf_style": "moderne"},
        ).status_code
        == 200
    )
    inherited = client.get(f"/api/v1/companies/{cid}").json()
    assert inherited["invoice_pdf_style"] == "moderne"
    assert inherited["invoice_email_style"] == "moderne"

    # Update email style independently of PDF style.
    updated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/epost-utseende",
        json={"invoice_email_style": "kontrast", "email_logo_layout": "stacked"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json() == {
        "invoice_email_style": "kontrast",
        "email_logo_layout": "stacked",
    }

    fetched = client.get(f"/api/v1/companies/{cid}").json()
    assert fetched["invoice_pdf_style"] == "moderne"
    assert fetched["logo_layout"] == "side_by_side"
    assert fetched["invoice_email_style"] == "kontrast"
    assert fetched["email_logo_layout"] == "stacked"

    # Partial update supports `top_right` (email-only corner layout) while PDF logo rejects it.
    partial = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/epost-utseende",
        json={"email_logo_layout": "top_right"},
    )
    assert partial.status_code == 200, partial.text
    assert partial.json() == {
        "invoice_email_style": "kontrast",
        "email_logo_layout": "top_right",
    }
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faktura/logo",
            json={"logo_layout": "top_right"},
        ).status_code
        == 422
    )

    # Empty body or invalid values are rejected with 422.
    empty_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/epost-utseende",
        json={},
    )
    assert empty_patch.status_code == 422
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faktura/epost-utseende",
            json={"invoice_email_style": "neon"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faktura/epost-utseende",
            json={"email_logo_layout": "diagonal"},
        ).status_code
        == 422
    )

    # Preview before logo upload returns has_logo=False and no <img>.
    preview_no_logo = client.get(
        f"/api/v1/companies/{cid}/faktura/epost-utseende/eksempel"
        "?stil=moderne&logo_utforming=side_by_side"
    )
    assert preview_no_logo.status_code == 200, preview_no_logo.text
    data_no_logo = preview_no_logo.json()
    assert data_no_logo["has_logo"] is False
    assert data_no_logo["style"] == "moderne"
    assert data_no_logo["logo_layout"] == "side_by_side"
    assert "<img " not in data_no_logo["html_body"]

    # Upload a logo and verify preview embeds data URL for visual layouts and omits for `none`.
    up = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/logo",
        files={"file": ("logo.png", _make_png_bytes(), "image/png")},
    )
    assert up.status_code == 200, up.text

    for style_name in ("standard", "moderne", "klassisk", "minimalistisk", "kontrast"):
        for layout_name in ("side_by_side", "stacked", "compact_name", "top_right", "none"):
            resp = client.get(
                f"/api/v1/companies/{cid}/faktura/epost-utseende/eksempel"
                f"?stil={style_name}&logo_utforming={layout_name}&spraak=nb"
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["has_logo"] is True
            assert body["style"] == style_name
            assert body["logo_layout"] == layout_name
            if layout_name == "none":
                assert "<img " not in body["html_body"]
            else:
                assert "data:image/jpeg;base64," in body["html_body"]
                if layout_name == "top_right":
                    assert 'align="right" valign="top"' in body["html_body"]

    en_resp = client.get(
        f"/api/v1/companies/{cid}/faktura/epost-utseende/eksempel?stil=standard&spraak=en"
    )
    assert en_resp.status_code == 200
    assert "Invoice" in en_resp.json()["subject"]

    # Viewer cannot PATCH, but can GET preview.
    join_company(client, cid, email="email-style-viewer@example.no", role="viewer")
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faktura/epost-utseende",
            json={"invoice_email_style": "klassisk"},
        ).status_code
        == 403
    )
    assert client.get(f"/api/v1/companies/{cid}/faktura/epost-utseende/eksempel").status_code == 200

    # Unrelated user in another company cannot access this company's email settings.
    register(client, "stranger-email@example.no", full_name="Fremmed")
    assert write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/epost-utseende",
        json={"invoice_email_style": "moderne"},
    ).status_code in (403, 404)
    assert client.get(f"/api/v1/companies/{cid}/faktura/epost-utseende/eksempel").status_code in (
        403,
        404,
    )


def test_outbound_document_email_embeds_cid_logo_and_honours_email_style(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real outbound invoice emails use `invoice_email_style` and attach CID logo unless `none`."""
    captured = _configure_fake_eea_smtp(monkeypatch)

    session = register(client, "cid-mail@example.no", full_name="CID Eier")
    verify_latest_email(client, email="cid-mail@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(client, org_id, orgnr="910000047", name="CID Selskap AS")
    cid = company["id"]

    # Upload logo, keep PDF style as `standard`, set email style to `kontrast` + `top_right`.
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/faktura/logo",
            files={"file": ("logo.png", _make_png_bytes(), "image/png")},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faktura/epost-utseende",
            json={"invoice_email_style": "kontrast", "email_logo_layout": "top_right"},
        ).status_code
        == 200
    )

    draft = create_draft(client, cid, buyer_is_business=False, buyer_orgnr=None)
    inv = issue(client, cid, draft["id"]).json()

    # Send #1: Kontrast email theme + top-right CID inline logo.
    sent1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": inv["id"],
            "recipient_email": "kunde1@example.no",
        },
    )
    assert sent1.status_code == 201, sent1.text
    assert len(captured) == 1
    html1 = _html_body_of(captured[0])
    assert f'src="cid:{email_logo_content_id()}"' in html1
    assert 'align="right" valign="top"' in html1
    assert "#1b2e4b" in html1  # Kontrast dark navy header
    assert "background:#ffffff;" in html1  # White badge around logo on dark header
    inline1 = _inline_images_of(captured[0])
    assert len(inline1) == 1
    assert inline1[0][0] == f"<{email_logo_content_id()}>"
    assert inline1[0][1] == "image/jpeg"
    assert len(list(captured[0].iter_attachments())) == 1  # Invoice PDF only

    # Switch email logo layout to `none` and send #2: zero inline image, zero <img> tag.
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faktura/epost-utseende",
            json={"email_logo_layout": "none"},
        ).status_code
        == 200
    )
    sent2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": inv["id"],
            "recipient_email": "kunde2@example.no",
        },
    )
    assert sent2.status_code == 201, sent2.text
    assert len(captured) == 2
    html2 = _html_body_of(captured[1])
    assert "<img " not in html2
    assert _inline_images_of(captured[1]) == []


def test_recurring_preview_uses_company_email_style_and_embeds_logo(
    client: TestClient,
) -> None:
    """Recurring invoice preview renders HTML email with company email style and data-URL logo."""
    session = register(client, "rec-logo@example.no", full_name="Fast Logo")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(client, org_id, orgnr="910000047", name="Abonnement Logo AS")
    cid = company["id"]

    # Configure reply-to, upload logo, set email style to `klassisk` + `side_by_side`.
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}",
            json={"email": "faktura@abonnementlogo.no"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/faktura/logo",
            files={"file": ("logo.png", _make_png_bytes(), "image/png")},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faktura/epost-utseende",
            json={"invoice_email_style": "klassisk", "email_logo_layout": "side_by_side"},
        ).status_code
        == 200
    )

    cust = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Fast Kunde AS",
            "orgnr": "915933149",
            "address_line": "Storgata 5",
            "postal_code": "0155",
            "city": "Oslo",
        },
    )
    assert cust.status_code == 201, cust.text
    party_id = cust.json()["id"]

    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis",
        json={
            "name": "Månedlig drift",
            "party_id": party_id,
            "interval": "maanedlig",
            "next_issue_date": date.today().isoformat(),
            "payment_terms_days": 14,
            "automation_mode": "auto_send",
            "delivery_channel": "epost",
            "recipient_email": "regnskap@fastkunde.no",
            "lines": [
                {
                    "description": "Driftsavtale {periode}",
                    "quantity": "1",
                    "unit_price": "2500.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    email_html = body["delivery"]["email_html_body"]
    assert email_html is not None
    assert "data:image/jpeg;base64," in email_html
    assert "Georgia" in email_html  # Klassisk serif email theme
