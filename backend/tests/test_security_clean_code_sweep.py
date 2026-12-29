"""Regression tests for the clean-code and security sweep across core subsystems."""

from __future__ import annotations

import io
import json
import time
import zipfile
from datetime import date, timedelta
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos.core import doc_mail
from myntos.core.clock import oslo_today
from myntos.core.media_subprocess import safe_media_subprocess_env
from myntos.domain.faktura.pdf.metrics import _split_token
from myntos.domain.feedback import _screenshot_worker
from myntos.domain.koblinger.adapters.base import (
    oslo_date_range_to_utc,
    to_oslo_date,
    validate_external_https_url,
)
from myntos.domain.koblinger.adapters.generic_webhook import GenericWebhookAdapter
from myntos.domain.koblinger.adapters.shopify import ShopifyAdapter, normalize_shopify_domain
from myntos.domain.koblinger.adapters.stripe import StripeAdapter
from myntos.domain.koblinger.adapters.woocommerce import WooCommerceAdapter
from myntos.domain.koblinger.booking import BookingOverrides, _resolve_sale_line_tax_code
from myntos.domain.koblinger.canonical import CanonicalSaleLine
from myntos.domain.koblinger.errors import (
    ConnectorAuthError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
)
from myntos.domain.mottak import email_pdf
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.mapping import AccountMappingChoice, validate_account_mappings
from myntos.saft.reader import archives as saft_archives
from myntos.saft.reader import parser as saft_parser
from tests.conftest import agent_header, register, write
from tests.test_cashflow_api import create_company
from tests.test_faktura_api import signed_in_company


def test_email_html_extractor_void_tag_does_not_suppress_receipt_and_is_linear() -> None:
    """Hidden void tags never drop following text, and unclosed tags parse in O(N)."""
    html = (
        '<img style="display:none" src="https://tracker.example/pixel.gif">'
        "<p>Kvittering fra Nordlys AS, totalt 1 250,00 kr inkl. mva.</p>"
    )
    extracted = email_pdf.extract_readable_body_text(body_html=html, body_text=None)
    assert "Nordlys AS" in extracted
    assert "1 250,00" in extracted

    # Adversarial 40,000 unclosed tags must parse in well under a second (O(N), not O(N^2)).
    evil = "<span>" * 40_000 + "Slutttekst"
    t0 = time.monotonic()
    out = email_pdf.extract_readable_body_text(body_html=evil, body_text=None)
    elapsed = time.monotonic() - t0
    assert "Slutttekst" in out
    assert elapsed < 1.5


def test_pdf_split_token_linear_time_on_long_unbroken_token() -> None:
    """Long whitespace-free tokens split in O(L) time instead of O(L^2)."""
    long_token = "A" * 20_000
    t0 = time.monotonic()
    chunks = _split_token(long_token, size=8.5, limit=60.0)
    elapsed = time.monotonic() - t0
    assert "".join(chunks) == long_token
    assert len(chunks) > 500
    assert elapsed < 0.5


def test_media_subprocess_env_strips_secrets_and_screenshot_rejects_extreme_aspect() -> None:
    """Media subprocess env strips secrets, and extreme aspect-ratio images are rejected."""
    env = safe_media_subprocess_env()
    assert set(env.keys()) == {"PATH", "LANG", "LC_ALL"}
    assert "DATABASE_URL" not in env
    assert "R2_SECRET_ACCESS_KEY" not in env

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (5000, 1), (255, 255, 255)).save(buf, format="PNG")
    with pytest.raises(ValueError, match="out of bounds"):
        _screenshot_worker.normalize_screenshot_bytes(buf.getvalue())


def test_feedback_screenshot_response_sets_sandbox_csp(client: TestClient) -> None:
    """Feedback screenshot downloads set Content-Security-Policy: default-src 'none'; sandbox."""
    from PIL import Image

    sent = client.post(
        "/api/v1/tilbakemeldinger",
        json={"kind": "bug", "text": "Skjermbilde-CSP test med nok tekst til å godkjennes."},
    )
    assert sent.status_code == 201, sent.text
    ref = sent.json()["reference"]

    img_buf = io.BytesIO()
    Image.new("RGB", (64, 64), (20, 90, 160)).save(img_buf, format="PNG")
    put = client.put(
        f"/api/v1/tilbakemeldinger/{ref}/skjermbilde",
        files={"file": ("shot.png", img_buf.getvalue(), "image/png")},
    )
    assert put.status_code == 200, put.text

    got = client.get(f"/api/v1/tilbakemeldinger/{ref}/skjermbilde")
    assert got.status_code == 200
    assert got.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert got.headers["cache-control"] == "no-store"


def test_koblinger_default_tax_code_override_preserves_known_multi_vat_lines() -> None:
    """default_tax_code only fills ambiguous lines, never erasing known 25%/15% VAT."""
    overrides = BookingOverrides(default_tax_code="5")
    line_25 = CanonicalSaleLine(gross_amount=Decimal("125.00"), vat_rate_pct=Decimal("25"))
    line_15 = CanonicalSaleLine(gross_amount=Decimal("115.00"), vat_rate_pct=Decimal("15"))
    line_0 = CanonicalSaleLine(gross_amount=Decimal("50.00"), vat_rate_pct=Decimal("0"))
    line_unknown = CanonicalSaleLine(gross_amount=Decimal("80.00"), vat_rate_pct=None)

    assert _resolve_sale_line_tax_code(
        line_25, index=0, vat_registered=True, config={}, overrides=overrides
    ) == ("3", False, None)
    assert _resolve_sale_line_tax_code(
        line_15, index=1, vat_registered=True, config={}, overrides=overrides
    ) == ("31", False, None)
    assert _resolve_sale_line_tax_code(
        line_0, index=2, vat_registered=True, config={}, overrides=overrides
    ) == ("5", False, None)
    assert _resolve_sale_line_tax_code(
        line_unknown, index=3, vat_registered=True, config={}, overrides=overrides
    ) == ("5", False, None)


def test_koblinger_adapters_reject_non_ascii_digits_batch_bombs_and_redirects() -> None:
    """Superscript digits return ConnectorAuthError (not 500) and webhook batches are capped."""
    stripe = StripeAdapter()
    with pytest.raises(ConnectorAuthError):
        stripe.verify_and_parse_webhook(
            headers={"stripe-signature": "t=\u00b2\u00b3,v1=deadbeef"},
            raw_body=b"{}",
            webhook_secret="whsec_test_1234567890",
            credentials={},
            config={},
        )

    generic = GenericWebhookAdapter()
    with pytest.raises(ConnectorAuthError):
        generic.verify_and_parse_webhook(
            headers={"x-myntos-signature": "deadbeef", "x-myntos-timestamp": "\u00b2\u00b3"},
            raw_body=b"{}",
            webhook_secret="test-webhook-secret-12345",
            credentials={},
            config={},
        )

    # Batch size > 50 rejected cleanly with InvalidConnectorConfigError.
    import hashlib
    import hmac

    big_payload = json.dumps({"events": [{"event_id": f"e{i}"} for i in range(51)]}).encode()
    secret = "test-webhook-secret-12345"
    sig = hmac.new(secret.encode(), big_payload, hashlib.sha256).hexdigest()
    with pytest.raises(InvalidConnectorConfigError):
        generic.verify_and_parse_webhook(
            headers={"x-myntos-signature": sig},
            raw_body=big_payload,
            webhook_secret=secret,
            credentials={},
            config={},
        )

    # URL and domain hardening
    with pytest.raises(InvalidConnectorConfigError):
        validate_external_https_url("https://shop.example.no?foo=1", label="Store")
    with pytest.raises(InvalidConnectorConfigError):
        normalize_shopify_domain("bl\u00e5b\u00e6r.myshopify.com")
    with pytest.raises(InvalidConnectorConfigError):
        to_oslo_date(True)

    # Oslo range conversion covers midnight CEST (UTC+2) properly.
    start_utc, end_utc = oslo_date_range_to_utc(date(2026, 7, 10), date(2026, 7, 10))
    assert start_utc.isoformat() == "2026-07-09T22:00:00+00:00"
    assert end_utc.isoformat() == "2026-07-10T22:00:00+00:00"


@pytest.mark.asyncio
async def test_woocommerce_3xx_redirect_raises_sync_error_instead_of_false_positive() -> None:
    """A 301 redirect from a WooCommerce store URL fails with ConnectorSyncError, never ok=True."""
    adapter = WooCommerceAdapter()
    transport = httpx.MockTransport(
        lambda _req: httpx.Response(301, headers={"Location": "https://www.shop.example.no"})
    )
    async with httpx.AsyncClient(transport=transport, follow_redirects=False) as http_client:
        with pytest.raises(ConnectorSyncError, match="omdirigering"):
            await adapter.test_connection(
                credentials={"consumer_key": "ck_1", "consumer_secret": "cs_1"},
                config={"store_url": "https://shop.example.no"},
                http_client=http_client,
            )


def test_shopify_webhook_ignores_unpaid_and_payout_mode() -> None:
    """Shopify webhooks ignore unpaid orders and never double-book in payouts mode."""
    import base64
    import hashlib
    import hmac

    adapter = ShopifyAdapter()
    secret = "shopify_secret_1234567890"
    unpaid_raw = json.dumps(
        {
            "id": 99,
            "created_at": "2026-04-16T09:00:00+02:00",
            "currency": "NOK",
            "financial_status": "pending",
            "total_price": "500.00",
            "line_items": [],
        }
    ).encode()
    sig = base64.b64encode(hmac.new(secret.encode(), unpaid_raw, hashlib.sha256).digest()).decode()
    assert (
        adapter.verify_and_parse_webhook(
            headers={"x-shopify-hmac-sha256": sig, "x-shopify-topic": "orders/create"},
            raw_body=unpaid_raw,
            webhook_secret=secret,
            credentials={},
            config={"shop_domain": "nordlys-test.myshopify.com"},
        )
        == []
    )

    paid_raw = json.dumps(
        {
            "id": 100,
            "created_at": "2026-04-16T09:00:00+02:00",
            "currency": "NOK",
            "financial_status": "paid",
            "total_price": "500.00",
            "line_items": [],
        }
    ).encode()
    sig2 = base64.b64encode(hmac.new(secret.encode(), paid_raw, hashlib.sha256).digest()).decode()
    assert (
        adapter.verify_and_parse_webhook(
            headers={"x-shopify-hmac-sha256": sig2},
            raw_body=paid_raw,
            webhook_secret=secret,
            credentials={},
            config={"shop_domain": "nordlys-test.myshopify.com", "sync_mode": "payouts"},
        )
        == []
    )


def test_saft_parser_caps_voucher_elements_and_bounded_stream_clamps_read_all() -> None:
    """Adversarial SAF-T Transactions are element-capped and _BoundedStream clamps read(-1)."""
    # _BoundedStream with size=-1 never reads more than max_bytes + 1 from inner stream.
    buf = io.BytesIO(b"x" * 1000)
    bounded = saft_archives._BoundedStream(buf, max_bytes=100, display_name="evil.xml")
    with pytest.raises(InvalidSaftFileError):
        bounded.read()
    assert buf.tell() == 101

    # Single Transaction with > 10,000 child elements trips element cap before OOM.
    xml_bytes = (
        b"<AuditFile><GeneralLedgerEntries><Journal><Transaction>"
        + b"<Note/>" * 10_050
        + b"</Transaction></Journal></GeneralLedgerEntries></AuditFile>"
    )
    reader = saft_parser._Reader(on_voucher=lambda _el, _jid: None)
    with pytest.raises(InvalidSaftFileError, match="for stort"):
        saft_parser._parse(io.BytesIO(xml_bytes), reader)


def test_saft_mapping_locks_vat_settlement_account_2720_to_2740() -> None:
    """Accounts locked as 'mva' outside 270x/271x (such as 2720 -> 2740) cannot be remapped away."""
    from myntos.saft.errors import InvalidAccountMappingError

    known = {"2720": ("2720", "mva")}
    with pytest.raises(InvalidAccountMappingError):
        validate_account_mappings(
            [("2720", "2900", None, None)],
            existing_accounts={},
            known_sources=known,
        )
    ok = validate_account_mappings(
        [("2720", "2740", None, None)],
        existing_accounts={},
        known_sources=known,
    )
    assert isinstance(ok["2720"], AccountMappingChoice)
    assert ok["2720"].target_number == "2740"


@pytest.mark.asyncio
async def test_doc_mail_partial_smtp_refusal_of_primary_recipient_marks_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When SMTP rejects To while accepting Bcc, send_document_email must record status=FEILET."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from myntos.core.doc_mail import EeaDocMailSettings
    from myntos.db.base import Base
    from myntos.domain.faktura.portal_models import DocumentEmailKind, DocumentEmailStatus

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    monkeypatch.setattr(
        doc_mail,
        "_deliver_smtp",
        lambda _msg, _cfg: {"kunde@kunde-firma.no": (550, b"User unknown")},
    )
    settings = EeaDocMailSettings(
        eea_doc_mail_smtp_host="smtp.eu.example.no",
        eea_doc_mail_smtp_from="faktura@myntos.no",
    )

    try:
        async with sessions() as db:
            res = await doc_mail.send_document_email(
                db,
                company_id=1,
                document_kind=DocumentEmailKind.FAKTURA,
                document_ref_id=1,
                recipient_email="kunde@kunde-firma.no",
                bcc_email="kopi@selger-firma.no",
                subject="Faktura 1001",
                text_body="Vedlagt faktura.",
                settings=settings,
            )
            assert res.sent is False
            assert res.log.status is DocumentEmailStatus.FEILET
            assert res.error is not None and "550" in res.error
    finally:
        await engine.dispose()


def test_koblinger_api_hardening_oauth_direct_reject_and_weak_webhook_secret(
    client: TestClient,
) -> None:
    """POST /koblinger rejects direct auth_mode=oauth2 and custom webhook secrets < 16 chars."""
    company = signed_in_company(client)
    cid = company["id"]

    bad_oauth = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "shopify",
            "auth_mode": "oauth2",
            "config": {"shop_domain": "demo.myshopify.com"},
        },
    )
    assert bad_oauth.status_code == 400, bad_oauth.text
    assert bad_oauth.json()["code"] == "invalid_connector_config"

    weak_secret = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={"provider": "generic_webhook", "webhook_secret": "short"},
    )
    assert weak_secret.status_code == 400, weak_secret.text
    assert weak_secret.json()["code"] == "invalid_connector_config"


def test_koblinger_approval_target_describes_commerce_event_not_share_event(
    client: TestClient,
) -> None:
    """Approval cards for /koblinger/hendelser/{event_id}/bokfor describe the commerce event."""
    import hashlib
    import hmac

    company = signed_in_company(client)
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={"provider": "generic_webhook", "display_name": "Kasse Test"},
    )
    assert created.status_code == 201, created.text
    public_id = created.json()["connection"]["public_id"]
    secret = created.json()["webhook_secret"]

    yesterday = (oslo_today() - timedelta(days=1)).isoformat()
    ev_body = json.dumps(
        {
            "event_id": "pos-approval-1",
            "event_date": yesterday,
            "kind": "daily_sales",
            "currency": "NOK",
            "reference": "Z-101",
            "sales": [{"gross_amount": "1250.00", "vat_rate_pct": "25", "description": "Salg"}],
            "payments": [{"method": "card", "amount": "1250.00"}],
        }
    ).encode()
    sig = hmac.new(secret.encode(), ev_body, hashlib.sha256).hexdigest()
    hook = client.post(
        f"/api/v1/webhooks/koblinger/{public_id}",
        content=ev_body,
        headers={"x-myntos-signature": sig, "content-type": "application/json"},
    )
    assert hook.status_code == 200, hook.text
    event_id = hook.json()["event_ids"][0]

    # Key with read + write + ask:post triggers approval card on /koblinger/hendelser/{id}/bokfor.
    key_headers = agent_header(client, cid, scopes=("read", "write"), approval_scopes=("post",))
    held = client.post(
        f"/api/v1/companies/{cid}/koblinger/hendelser/{event_id}/bokfor",
        headers=key_headers,
        json={},
    )
    assert held.status_code == 202, held.text

    pending = client.get(f"/api/v1/companies/{cid}/godkjenninger").json()
    card = next(item for item in pending if item["id"] == held.json()["approval_id"])
    summary_text = " ".join(card.get("target") or [])
    assert "Synkronisert oppgjør fra generic_webhook" in summary_text
    assert "Aksjehendelsen" not in summary_text


def test_saft_encrypted_single_xml_zip_returns_domain_error() -> None:
    """Encrypted single-XML ZIP raises InvalidSaftFileError rather than RuntimeError."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("saft.xml", b"<AuditFile/>")
    # Flip bit 0 of the general purpose bit flag in both local and central headers.
    raw = bytearray(buf.getvalue())
    local_sig = raw.index(b"PK\x03\x04")
    raw[local_sig + 6] |= 0x01
    cd_sig = raw.index(b"PK\x01\x02")
    raw[cd_sig + 8] |= 0x01
    with (
        pytest.raises(InvalidSaftFileError, match="kryptert"),
        saft_archives._xml_stream(io.BytesIO(bytes(raw))),
    ):
        pass


def test_mottak_gjenapne_and_avvis_require_mottak_mail_approval(client: TestClient) -> None:
    """External agent keys without mottak_mail_read_allowed cannot call /gjenapne or /avvis."""
    session = register(client, email="mottak-gate@firma.no", full_name="Gate Eier")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, orgnr="984661185", name="Gate Test AS")["id"]

    # Create key with read+write but mottak_mail_read_allowed=False (default).
    key_headers = agent_header(client, cid, scopes=("read", "write"))
    resp_reopen = client.post(
        f"/api/v1/companies/{cid}/mottak/epost/9999/gjenapne",
        headers=key_headers,
    )
    assert resp_reopen.status_code == 202, resp_reopen.text
    assert resp_reopen.json()["code"] == "approval_pending"

    resp_dismiss = client.post(
        f"/api/v1/companies/{cid}/mottak/epost/9999/avvis",
        headers=key_headers,
    )
    assert resp_dismiss.status_code == 202, resp_dismiss.text
    assert resp_dismiss.json()["code"] == "approval_pending"


def test_recurring_patch_blocked_while_auto_send_approval_pending_and_target_shows_amount(
    client: TestClient,
) -> None:
    """Agent keys cannot tamper with a recurring template while a key_send approval waits."""
    company = signed_in_company(client)
    cid = company["id"]
    # Complete recurring setup prerequisites (email + bank account + confirmation).
    setup = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}",
        json={"email": "post@eksempel.no", "complete_recurring_setup": True},
    )
    assert setup.status_code == 200, setup.text

    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Fast Kunde AS", "orgnr": "984661185"},
    )
    assert customer.status_code == 201, customer.text
    party_id = customer.json()["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": party_id,
            "title": "Månedsabonnement",
            "interval": "maanedlig",
            "next_issue_date": (oslo_today() + timedelta(days=5)).isoformat(),
            "lines": [
                {
                    "description": "Fast avtale",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    rec_id = created.json()["id"]

    key_headers = agent_header(client, cid, scopes=("read", "write", "post"))
    held = client.put(
        f"/api/v1/companies/{cid}/faste-fakturaer/{rec_id}/automatisering",
        headers=key_headers,
        json={
            "automation_mode": "auto_send",
            "delivery_channel": "epost",
            "recipient_email": "kunde@eksempel.no",
        },
    )
    assert held.status_code == 202, held.text

    pending = client.get(f"/api/v1/companies/{cid}/godkjenninger").json()
    card = next(item for item in pending if item["id"] == held.json()["approval_id"])
    target_text = " ".join(card.get("target") or [])
    assert "Månedsabonnement" in target_text
    assert "månedlig" in target_text
    assert "1 linje" in target_text
    assert "1 250,00 NOK" in target_text

    # Agent key with direct write scope must not tamper with lines/schedule while pending.
    tamper = client.patch(
        f"/api/v1/companies/{cid}/faste-fakturaer/{rec_id}",
        headers=key_headers,
        json={
            "lines": [
                {
                    "description": "Endret pris",
                    "quantity": "1",
                    "unit_price": "99999.00",
                    "tax_code": "3",
                }
            ]
        },
    )
    assert tamper.status_code == 422, tamper.text
    assert tamper.json()["code"] == "invalid_recurring_invoice"

    # Emergency pause (active=False only) remains allowed.
    pause = client.patch(
        f"/api/v1/companies/{cid}/faste-fakturaer/{rec_id}",
        headers=key_headers,
        json={"active": False},
    )
    assert pause.status_code == 200, pause.text
    assert pause.json()["active"] is False


def test_verdipapirer_approval_targets_describe_security_event_security_and_formue(
    client: TestClient,
) -> None:
    """Approval cards for /verdipapirer/ describe SecurityTransaction, OwnedSecurity, and Formue."""
    company = signed_in_company(client)
    cid = company["id"]
    sec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "Nordlys ASA",
            "account_code": "1810",
            "quantity": "0",
            "acquisition_cost": "0.00",
        },
    )
    assert sec.status_code == 201, sec.text
    sec_id = sec.json()["id"]

    buy = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{sec_id}/kjop",
        json={
            "event_date": oslo_today().isoformat(),
            "quantity": "10",
            "gross_amount": "10000.00",
            "payment_account_number": "1920",
        },
    )
    assert buy.status_code == 201, buy.text
    ev_id = buy.json()["event"]["id"]

    val = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/formue",
        json={
            "tax_year": oslo_today().year,
            "asset_kind": "verdipapir",
            "label": "Nordlys ASA ligningsverdi",
            "book_value": "10000.00",
            "formue_value": "8000.00",
            "security_id": sec_id,
        },
    )
    assert val.status_code == 201, val.text
    val_id = val.json()["id"]

    key_headers = agent_header(client, cid, scopes=("read",), approval_scopes=("write", "post"))

    held_rev = client.post(
        f"/api/v1/companies/{cid}/verdipapirer/hendelser/{ev_id}/reverser",
        headers=key_headers,
        json={"explanation": "Feilført testkjøp"},
    )
    assert held_rev.status_code == 202, held_rev.text

    held_sec = client.patch(
        f"/api/v1/companies/{cid}/verdipapirer/{sec_id}",
        headers=key_headers,
        json={"note": "Oppdatert notat"},
    )
    assert held_sec.status_code == 202, held_sec.text

    held_val = client.delete(
        f"/api/v1/companies/{cid}/verdipapirer/formue/{val_id}",
        headers=key_headers,
    )
    assert held_val.status_code == 202, held_val.text

    approvals_list = client.get(f"/api/v1/companies/{cid}/godkjenninger").json()
    pending = {item["id"]: " ".join(item.get("target") or []) for item in approvals_list}
    rev_target = pending[held_rev.json()["approval_id"]]
    assert "Verdipapirhendelsen (kjøp)" in rev_target
    assert "Nordlys ASA" in rev_target
    assert "Aksjehendelsen" not in rev_target

    sec_target = pending[held_sec.json()["approval_id"]]
    assert "Verdipapiret «Nordlys ASA»" in sec_target
    assert "security_id" not in sec_target

    val_target = pending[held_val.json()["approval_id"]]
    assert "Formuesverdien «Nordlys ASA ligningsverdi»" in val_target
    assert "valuation_id" not in val_target


def test_token_endpoints_enforce_pre_db_rate_limit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Public token exchange and revoke routes shed excess per-IP traffic with HTTP 429."""
    from myntos.auth import rate_limit
    from myntos.core import config as config_mod

    rate_limit.reset_auth_rate_limits()
    settings = config_mod.get_settings()
    monkeypatch.setattr(settings, "token_endpoint_max_per_ip_per_minute", 2)

    r1 = client.post("/api/v1/agent/revoke", json={"token": "not-a-real-token-1"})
    r2 = client.post("/api/v1/oauth/token", json={"grant_type": "refresh_token"})
    r3 = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": "myntos_ck_invalid"},
    )
    assert r1.status_code == 204
    assert r2.status_code == 400
    assert r3.status_code == 429, r3.text
    assert r3.json()["code"] == "auth_rate_limited"
    rate_limit.reset_auth_rate_limits()


@pytest.mark.asyncio
async def test_saft_detect_pdf_and_printout_scrub_subprocess_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PDF detection and SAF-T printout subprocesses receive safe_media_subprocess_env()."""
    import asyncio
    import subprocess

    from myntos.saft import printout as saft_printout
    from myntos.saft.detect import archives as detect_archives

    captured_detect_env: dict[str, str] | None = None

    class _FakePopen:
        stdout = io.BytesIO(b"")
        stderr = io.BytesIO(b"")

        def wait(self, timeout: float | None = None) -> int:
            del timeout
            return 1

        def kill(self) -> None:
            pass

    def _fake_popen(cmd: list[str], **kwargs: object) -> _FakePopen:
        del cmd
        nonlocal captured_detect_env
        captured_detect_env = kwargs.get("env")  # type: ignore[assignment]
        return _FakePopen()

    monkeypatch.setattr(subprocess, "Popen", _fake_popen)
    detect_archives._detect_pdf("sample.pdf", io.BytesIO(b"%PDF-1.4\n"), 9, None)
    assert captured_detect_env == safe_media_subprocess_env()

    captured_printout: dict[str, object] = {}

    class _FakeProc:
        returncode = 0
        stdin = None

        def __init__(self) -> None:
            self.stdout = asyncio.StreamReader()
            self.stdout.feed_data(b'{"pages":1,"loose_pages":0,"vouchers":[]}')
            self.stdout.feed_eof()
            self.stderr = asyncio.StreamReader()
            self.stderr.feed_eof()

        def kill(self) -> None:
            pass

        async def wait(self) -> int:
            return 0

    async def _fake_exec(*args: object, **kwargs: object) -> _FakeProc:
        captured_printout["args"] = args
        captured_printout["env"] = kwargs.get("env")
        return _FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)
    await saft_printout._run_child("read", "bad\x00name.pdf", b"%PDF-1.4")
    assert captured_printout["env"] == safe_media_subprocess_env()
    assert "\x00" not in str(captured_printout["args"][-1])  # type: ignore[index]


def test_generic_webhook_accepts_numeric_json_decimal_amounts() -> None:
    """GenericWebhookAdapter parses JSON numbers as Decimal so valid numeric amounts succeed."""
    import hashlib
    import hmac

    adapter = GenericWebhookAdapter()
    secret = "test-webhook-secret-12345"
    payload = (
        b'{"event_id":"num-1","event_date":"2026-12-19","kind":"daily_sales",'
        b'"currency":"NOK","reference":"Z-NUM","sales_lines":[{"gross_amount":1250.50,'
        b'"vat_rate_pct":25}],"payment_lines":[{"method":"card","amount":1250.50}]}'
    )
    sig = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    events = adapter.verify_and_parse_webhook(
        headers={"x-myntos-signature": sig},
        raw_body=payload,
        webhook_secret=secret,
        credentials={},
        config={},
    )
    assert len(events) == 1
    assert events[0].sales_lines[0].gross_amount == Decimal("1250.50")
    assert events[0].payment_lines[0].amount == Decimal("1250.50")


def test_recurring_template_and_preview_reject_non_invoice_eligible_bank_account(
    client: TestClient,
) -> None:
    """Recurring invoice create, update, and preview reject aksjemegler/non-eligible accounts."""
    company = signed_in_company(client)
    cid = company["id"]
    setup = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}",
        json={"email": "post@eksempel.no", "complete_recurring_setup": True},
    )
    assert setup.status_code == 200, setup.text

    broker = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": "12345678903",
            "label": "Nordnet meglerkonto",
            "account_kind": "aksjemegler",
        },
    )
    assert broker.status_code == 201, broker.text
    broker_acct = next(
        acct for acct in broker.json()["bank_accounts"] if acct["account_kind"] == "aksjemegler"
    )
    broker_id = broker_acct["id"]

    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde Broker Test AS", "orgnr": "984661185"},
    )
    assert customer.status_code == 201, customer.text
    party_id = customer.json()["id"]

    base_body = {
        "party_id": party_id,
        "title": "Avtale",
        "interval": "maanedlig",
        "next_issue_date": (oslo_today() + timedelta(days=5)).isoformat(),
        "lines": [
            {
                "description": "Tjeneste",
                "quantity": "1",
                "unit_price": "500.00",
                "tax_code": "3",
            }
        ],
    }

    bad_create = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={**base_body, "bank_account_id": broker_id},
    )
    assert bad_create.status_code == 422, bad_create.text
    assert bad_create.json()["code"] == "invalid_bank_account"

    bad_preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis",
        json={**base_body, "bank_account_id": broker_id},
    )
    assert bad_preview.status_code == 422, bad_preview.text
    assert bad_preview.json()["code"] == "invalid_bank_account"

    ok_create = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer", json=base_body)
    assert ok_create.status_code == 201, ok_create.text
    rec_id = ok_create.json()["id"]

    bad_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faste-fakturaer/{rec_id}",
        json={"bank_account_id": broker_id},
    )
    assert bad_patch.status_code == 422, bad_patch.text
    assert bad_patch.json()["code"] == "invalid_bank_account"


def test_bank_rule_proposals_respect_mottak_mail_visibility(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET /bank/regler/forslag passes include_email=False for keys without mottak_mail_read."""
    from myntos.domain.bank import service as bank_service

    company = signed_in_company(client)
    cid = company["id"]
    seen_flags: list[bool] = []
    orig = bank_service.suggest_incoming_mails

    async def _spy(*args: object, **kwargs: object) -> object:
        seen_flags.append(bool(kwargs.get("include_email", True)))
        return await orig(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(bank_service, "suggest_incoming_mails", _spy)

    # Human session sees mottak mail suggestions.
    r_user = client.get(f"/api/v1/companies/{cid}/bank/regler/forslag")
    assert r_user.status_code == 200, r_user.text
    assert seen_flags[-1] is True

    # Agent key with default mottak_mail_read_allowed=False does NOT.
    key_headers = agent_header(client, cid, scopes=("read",))
    r_key = client.get(f"/api/v1/companies/{cid}/bank/regler/forslag", headers=key_headers)
    assert r_key.status_code == 200, r_key.text
    assert seen_flags[-1] is False


@pytest.mark.asyncio
async def test_doc_mail_http_delivery_does_not_mutate_caller_bcc_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_deliver_http strips Bcc from the wire MIME without mutating the caller's EmailMessage."""
    from contextlib import asynccontextmanager
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["From"] = "avsender@nordlys-regnskap.no"
    msg["To"] = "kunde@nordlys-regnskap.no"
    msg["Bcc"] = "kopi@nordlys-regnskap.no"
    msg["Subject"] = "Faktura 1"
    msg.set_content("Hei")

    sent_payloads: list[dict[str, object]] = []

    class _FakeResp:
        status_code = 200
        text = "ok"

    class _FakeClient:
        async def post(
            self, _url: str, *, json: dict[str, object], headers: dict[str, str]
        ) -> _FakeResp:
            del headers
            sent_payloads.append(json)
            return _FakeResp()

    @asynccontextmanager
    async def _fake_http_client(_timeout: float):  # type: ignore[no-untyped-def]
        yield _FakeClient()

    monkeypatch.setattr(doc_mail, "_http_client", _fake_http_client)
    settings = doc_mail.EeaDocMailSettings(
        eea_doc_mail_http_url="https://mail.eu.example/send",
        eea_doc_mail_http_api_key="dummy-eu-relay-token",
    )
    await doc_mail._deliver_http(
        message=msg,
        sender_email="avsender@nordlys-regnskap.no",
        recipient_email="kunde@nordlys-regnskap.no",
        bcc_email="kopi@nordlys-regnskap.no",
        reply_to=None,
        subject="Faktura 1",
        text_body="Hei",
        html_body=None,
        attachments=(),
        settings=settings,
    )
    assert msg["Bcc"] == "kopi@nordlys-regnskap.no"
    assert "kopi@nordlys-regnskap.no" not in str(sent_payloads[0]["mime_message"])


def test_dockerignore_excludes_nested_env_and_dockerfile_clears_cloud_vars() -> None:
    """Self-hosted Docker builds never leak nested .env.production or cloud-only vars."""
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]
    dockerignore = (repo_root / ".dockerignore").read_text(encoding="utf-8")
    for required in ("**/.env", "**/.env.*", "!**/.env.example", "**/secrets/"):
        assert required in dockerignore

    dockerfile = (repo_root / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    assert 'PUBLIC_TRUSTPILOT_URL=""' in dockerfile


def test_rfc7009_form_urlencoded_agent_revoke_stops_key(client: TestClient) -> None:
    """RFC 7009 form-urlencoded POST /api/v1/agent/revoke stops the key and rejects empty forms."""
    cid = int(signed_in_company(client, email="revoke-form@example.no")["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "FormRevoke", "scopes": ["read"]},
    )
    assert made.status_code == 201, made.text
    exchanged = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": made.json()["connection_key"]},
    )
    assert exchanged.status_code == 200, exchanged.text
    tokens = exchanged.json()

    # Empty form body must fail validation with 422.
    bad = client.post(
        "/api/v1/agent/revoke",
        content=b"token_type_hint=refresh_token",
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert bad.status_code == 422

    # Valid RFC 7009 form-urlencoded request revokes the key with 204.
    revoked = client.post(
        "/api/v1/agent/revoke",
        content=f"token={tokens['refresh_token']}&token_type_hint=refresh_token".encode(),
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert revoked.status_code == 204

    # Access token is immediately dead.
    me = client.get(
        "/api/v1/agent/me", headers={"authorization": f"Bearer {tokens['access_token']}"}
    )
    assert me.status_code == 401


def test_recurring_non_canonical_path_cannot_bypass_toctou_guard(client: TestClient) -> None:
    """Leading-zero path segments (/faste-fakturaer/042/...) cannot bypass key_send TOCTOU guard."""
    cid = int(signed_in_company(client, email="rec-toctou@example.no")["id"])
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde AS", "email": "kunde@example.no"},
    )
    assert party.status_code == 201, party.text
    rec_setup = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@example.no",
            "recurring_default_channel": "epost",
            "complete_recurring_setup": True,
        },
    )
    assert rec_setup.status_code == 200, rec_setup.text
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": party.json()["id"],
            "title": "Månedlig avtale",
            "interval": "maanedlig",
            "next_issue_date": oslo_today().isoformat(),
            "lines": [
                {
                    "description": "Konsulenttjenester",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    tid = created.json()["id"]

    headers = agent_header(client, cid, scopes=["read", "write", "post"])
    auto_payload = {
        "automation_mode": "auto_send",
        "delivery_channel": "epost",
        "recipient_email": "kunde@example.no",
    }
    # Non-canonical leading-zero path segments are refused upfront with 422 before holding.
    non_canonical = client.put(
        f"/api/v1/companies/{cid}/faste-fakturaer/0{tid}/automatisering",
        json=auto_payload,
        headers=headers,
    )
    assert non_canonical.status_code == 422, non_canonical.text

    # Queue key_send approval on the canonical path and verify pending-approval mutation guards.
    held = client.put(
        f"/api/v1/companies/{cid}/faste-fakturaer/{tid}/automatisering",
        json=auto_payload,
        headers=headers,
    )
    assert held.status_code == 202, held.text

    # Mutating, generating, or deleting the template while send approval waits MUST fail (422).
    patch = client.patch(
        f"/api/v1/companies/{cid}/faste-fakturaer/{tid}",
        json={"title": "Endret før godkjenning"},
        headers=headers,
    )
    assert patch.status_code == 422, patch.text
    gen = client.post(
        f"/api/v1/companies/{cid}/faste-fakturaer/{tid}/generer",
        headers=headers,
    )
    assert gen.status_code == 422, gen.text
    deleted = client.delete(
        f"/api/v1/companies/{cid}/faste-fakturaer/{tid}",
        headers=headers,
    )
    assert deleted.status_code == 422, deleted.text


def test_mottak_parser_rejects_defective_from_and_misaligned_dmarc_and_quoted_dkim() -> None:
    """Parser rejects malformed From:, misaligned DMARC header.from=, and quoted DKIM header.d=."""
    from myntos.domain.mottak import parser as mottak_parser
    from myntos.domain.mottak.errors import InvalidInboundEmailError

    # 1. Malformed double-address From header carrying InvalidHeaderDefect.
    bad_from = (
        b"From: ceo@victim.no <a@attacker.com>\r\nTo: test@myntos.no\r\nSubject: Faktura\r\n\r\nHei"
    )
    with pytest.raises(InvalidInboundEmailError):
        mottak_parser.parse_inbound_email(bad_from, envelope_from="a@attacker.com")

    # 2. Misaligned DMARC header.from= must not be accepted as dmarc=pass.
    misaligned = (
        b"Authentication-Results: mx.cloudflare.net; "
        b"dmarc=pass header.from=attacker.com; "
        b'dkim=pass header.i="x header.d=victim.no"@attacker.com header.d=attacker.com\r\n'
        b"From: billing@victim.no\r\n"
        b"To: test@myntos.no\r\n"
        b"Subject: Faktura\r\n\r\nHei"
    )
    parsed = mottak_parser.parse_inbound_email(misaligned, envelope_from="a@attacker.com")
    assert parsed.dmarc_result is None
    assert parsed.dkim_aligned is False


def test_koblinger_rejects_nan_infinity_non_ascii_and_bad_vipps_msn() -> None:
    """Koblinger rejects JSON NaN/Infinity, float/NaN minor units, non-ASCII keys, and bad MSN."""
    from myntos.domain.koblinger.adapters.base import parse_decimal_json
    from myntos.domain.koblinger.adapters.vipps import VippsAdapter
    from myntos.domain.koblinger.canonical import AuthMode, minor_units_to_decimal

    with pytest.raises(ConnectorSyncError):
        parse_decimal_json(b'{"amount": NaN}', provider_name="Test")
    with pytest.raises(ConnectorSyncError):
        parse_decimal_json(b'{"amount": Infinity}', provider_name="Test")
    with pytest.raises(ValueError, match="float"):
        minor_units_to_decimal(12.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="ugyldig"):
        minor_units_to_decimal(Decimal("NaN"))

    vipps = VippsAdapter()
    with pytest.raises(InvalidConnectorConfigError):
        vipps.validate_inputs(
            auth_mode=AuthMode.API_KEY,
            credentials={
                "client_id": "abc",
                "client_secret": "def",
                "subscription_key": "ghi",
            },
            config={"msn": "123\r\nbad", "environment": "production"},
        )
    with pytest.raises(InvalidConnectorConfigError):
        vipps.validate_inputs(
            auth_mode=AuthMode.API_KEY,
            credentials={
                "client_id": "abc-æøå",
                "client_secret": "def",
                "subscription_key": "ghi",
            },
            config={"msn": "123456", "environment": "production"},
        )


def test_selfhost_caddyfile_and_init_script_invariants() -> None:
    """Self-host Caddyfile keeps HTTPS CSP/404 ordering and init-selfhost emits dedicated keys."""
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]
    caddyfile = (repo_root / "infra" / "docker" / "Caddyfile").read_text(encoding="utf-8")
    active_caddy = "\n".join(
        line for line in caddyfile.splitlines() if not line.lstrip().startswith("#")
    )
    assert "trusted_proxies static private_ranges" in active_caddy
    trusted_https_expr = (
        '{http.request.tls.version} != "" || '
        '(remote_ip("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", '
        '"192.168.0.0/16", "::1/128", "fc00::/7") && {header.X-Forwarded-Proto} == "https")'
    )
    assert f"@http expression `!({trusted_https_expr})`" in active_caddy
    assert f"@https expression `{trusted_https_expr}`" in active_caddy
    assert "header @http {" in active_caddy
    assert "header @https {" in active_caddy
    assert "handle @missingAsset {" in active_caddy
    assert "file_server" in active_caddy
    assert "try_files" not in active_caddy
    expected_csp = (
        "connect-src 'self' {$MYNTOS_API_ORIGIN:} https://challenges.cloudflare.com; "
        "img-src 'self' data: blob:; "
        "font-src 'self'; "
        "frame-src 'self' blob: https://challenges.cloudflare.com; "
        "worker-src 'none'"
    )
    csp_lines = [line for line in active_caddy.splitlines() if "Content-Security-Policy" in line]
    assert len(csp_lines) == 4
    assert all(expected_csp in line for line in csp_lines)
    assert sum("upgrade-insecure-requests" in line for line in csp_lines) == 2

    init_sh = (repo_root / "scripts" / "init-selfhost.sh").read_text(encoding="utf-8")
    assert "STORAGE_ENCRYPTION_KEY=" in init_sh
    assert "DATA_ENCRYPTION_KEY=" in init_sh
    assert "WEBHOOK_ENCRYPTION_KEY=" in init_sh


def test_bankid_link_and_unverified_reclaim_purge_all_non_federated_credentials(
    client: TestClient,
    database_url: str,
) -> None:
    """BankID link and unverified-email OIDC reclaim purge TOTP, biometric, passkey, OAuth."""
    import asyncio

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from myntos.auth.oauth_models import OAuthAuthCode
    from myntos.auth.oidc import OidcProfile
    from myntos.auth.passkey_models import PasskeyChallenge, PasskeyCredential
    from myntos.core.clock import utc_now
    from myntos.domain.identity.models import (
        BiometricDevice,
        BiometricLoginChallenge,
        BiometricPlatform,
        IdentityProvider,
        TotpLoginChallenge,
        User,
        UserRecoveryCode,
        UserTotp,
    )
    from myntos.domain.identity.service import providers as id_providers

    session1 = register(client, "bankid-purge@example.no", full_name="BankID Bruker")
    company_id = int(
        create_company(client, session1["memberships"][0]["organization_id"], name="Purge AS")["id"]
    )
    register(client, "squatter-reclaim@example.no", full_name="Squatter Bruker")

    async def _seed_all_credentials(db: AsyncSession, user: User, tag: str) -> None:
        now = utc_now()
        exp = now + timedelta(minutes=5)
        db.add(UserTotp(user_id=user.id, secret_encrypted=b"enc-totp", confirmed_at=now))
        db.add(UserRecoveryCode(user_id=user.id, code_hash=f"{tag}1".ljust(64, "0")))
        db.add(
            TotpLoginChallenge(
                user_id=user.id,
                token_hash=f"{tag}2".ljust(64, "0"),
                issue_bearer_token=False,
                expires_at=exp,
            )
        )
        device = BiometricDevice(
            user_id=user.id,
            key_id_hash=f"{tag}3".ljust(64, "0"),
            device_name="iPhone",
            platform=BiometricPlatform.IOS,
            public_key_spki="spki-test",
            public_key_fingerprint=f"{tag}4".ljust(64, "0"),
        )
        db.add(device)
        await db.flush()
        db.add(
            BiometricLoginChallenge(
                device_id=device.id,
                user_id=user.id,
                token_hash=f"{tag}5".ljust(64, "0"),
                nonce=f"nonce-{tag}",
                expires_at=exp,
            )
        )
        db.add(
            PasskeyCredential(
                user_id=user.id,
                credential_id=f"cred-{tag}",
                public_key_pem="-----BEGIN PUBLIC KEY-----\nTEST\n-----END PUBLIC KEY-----",
                algorithm=-7,
                sign_count=0,
                device_name="Key",
                transports="[]",
            )
        )
        db.add(
            PasskeyChallenge(
                challenge=f"chal-{tag}",
                purpose="login",
                rp_id="testserver",
                user_id=user.id,
                expires_at=exp,
            )
        )
        db.add(
            OAuthAuthCode(
                code_hash=f"{tag}6".ljust(64, "0"),
                client_id="myntos_oc_test",
                user_id=user.id,
                company_id=company_id,
                redirect_uri="http://localhost:8765/cb",
                scopes="read",
                code_challenge="a" * 43,
                code_challenge_method="S256",
                expires_at=exp,
            )
        )
        await db.flush()

    async def _remaining_counts(db: AsyncSession, user_id: int) -> tuple[int, ...]:
        models = (
            UserTotp,
            UserRecoveryCode,
            TotpLoginChallenge,
            BiometricDevice,
            BiometricLoginChallenge,
            PasskeyCredential,
            PasskeyChallenge,
            OAuthAuthCode,
        )
        return tuple(
            [len(list(await db.scalars(select(m).where(m.user_id == user_id)))) for m in models]
        )

    async def _verify_both_flows() -> tuple[tuple[int, ...], tuple[int, ...]]:
        engine = create_async_engine(database_url)
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                # 1. BankID linking switches to BankID-only and purges all 8 tables.
                user1 = await db.scalar(select(User).where(User.email == "bankid-purge@example.no"))
                assert user1 is not None
                await _seed_all_credentials(db, user1, "a")
                _, became_bankid = await id_providers.link_provider(
                    db,
                    user1,
                    IdentityProvider.BANKID,
                    OidcProfile(
                        subject="bankid-sub-1",
                        email=None,
                        email_verified=False,
                        full_name="BankID Bruker",
                    ),
                )
                assert became_bankid is True
                assert user1.password_hash is None
                counts1 = await _remaining_counts(db, user1.id)

                # 2. Unverified-email OIDC reclaim purges all 8 tables and lifts lockout.
                user2 = await db.scalar(
                    select(User).where(User.email == "squatter-reclaim@example.no")
                )
                assert user2 is not None
                user2.email_verified_at = None
                user2.failed_login_attempts = 5
                user2.locked_until = utc_now() + timedelta(minutes=15)
                await _seed_all_credentials(db, user2, "b")
                result = await id_providers.sign_in_with_provider(
                    db,
                    IdentityProvider.GOOGLE,
                    OidcProfile(
                        subject="google-sub-reclaim",
                        email="squatter-reclaim@example.no",
                        email_verified=True,
                        full_name="Ekte Eier",
                    ),
                )
                assert result.reclaimed is True
                assert user2.password_hash is None
                assert user2.failed_login_attempts == 0
                assert user2.locked_until is None
                counts2 = await _remaining_counts(db, user2.id)
                await db.commit()
                return counts1, counts2
        finally:
            await engine.dispose()

    counts_bankid, counts_reclaim = asyncio.run(_verify_both_flows())
    assert counts_bankid == (0, 0, 0, 0, 0, 0, 0, 0)
    assert counts_reclaim == (0, 0, 0, 0, 0, 0, 0, 0)
