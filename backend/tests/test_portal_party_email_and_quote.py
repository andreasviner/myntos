"""Focused regression tests for quote email delivery, Party.email auto-fill,
and auto-purring Party.email fallback (Items 2, 4, and 8)."""

from __future__ import annotations

import re
from datetime import timedelta
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from myntos.core import doc_mail
from tests.conftest import write
from tests.test_dokument_portal import (
    CUSTOMER_ORGNR_1,
    TODAY,
    _setup_company,
    portal_client,  # noqa: F401
)
from tests.test_faktura_api import create_draft, issue
from tests.test_faktura_pdf import content_streams


def test_quote_email_omits_utkast_autofills_party_email_and_auto_purring_fallback(
    portal_client: TestClient,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Items 2, 4 & 8: first quote email PDF omits Utkast, autofills Party.email,
    formats dates per language, and auto-purring falls back to Party.email."""
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea-relay.eu")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USERNAME", "u")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PASSWORD", "p")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos-eea.no")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USE_TLS", "true")

    captured: list[EmailMessage] = []
    fail_once = {"fail": True}

    def fake_smtp(message: EmailMessage, _settings: doc_mail.EeaDocMailSettings) -> None:
        if fail_once["fail"]:
            fail_once["fail"] = False
            raise OSError("temporary relay error")
        captured.append(message)

    monkeypatch.setattr(doc_mail, "_deliver_smtp", fake_smtp)

    _, cid = _setup_company(portal_client, email="quote-email@example.no")
    customer = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Tilbudskunde AS",
            "orgnr": CUSTOMER_ORGNR_1,
            "address_line": "Storgata 5",
            "postal_code": "0155",
            "city": "Oslo",
        },
    ).json()
    assert customer["email"] is None

    valid_until = TODAY + timedelta(days=20)
    quote = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "party_id": customer["id"],
            "issue_date": TODAY.isoformat(),
            "valid_until": valid_until.isoformat(),
            "lines": [
                {
                    "description": "Prosjekt",
                    "quantity": "1",
                    "unit_price": "5000.00",
                    "tax_code": "3",
                }
            ],
        },
    ).json()
    assert quote["status"] == "utkast"

    # 1. Failed first send keeps quote as utkast and leaves party.email empty.
    failed = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "tilbud",
            "document_ref_id": quote["id"],
            "recipient_email": "tilbud@kunde.no",
        },
    )
    assert failed.status_code == 201
    assert failed.json()["log"]["status"] == "feilet"
    assert (
        portal_client.get(f"/api/v1/companies/{cid}/tilbud/{quote['id']}").json()["status"]
        == "utkast"
    )
    assert (
        portal_client.get(f"/api/v1/companies/{cid}/parties/{customer['id']}").json()["email"]
        is None
    )

    # 2. Successful first send: PDF omits "Utkast", status becomes sendt, party.email auto-fills.
    sent = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "tilbud",
            "document_ref_id": quote["id"],
            "recipient_email": "tilbud@kunde.no",
        },
    )
    assert sent.status_code == 201, sent.text
    assert sent.json()["log"]["status"] == "sendt"
    assert (
        portal_client.get(f"/api/v1/companies/{cid}/tilbud/{quote['id']}").json()["status"]
        == "sendt"
    )
    assert (
        portal_client.get(f"/api/v1/companies/{cid}/parties/{customer['id']}").json()["email"]
        == "tilbud@kunde.no"
    )
    msg = captured[0]
    plain = msg.get_body(preferencelist=("plain",))
    assert plain is not None
    plain_text = plain.get_content()
    assert valid_until.strftime("%d.%m.%Y") in plain_text
    assert valid_until.isoformat() not in plain_text
    pdf_bytes = next(msg.iter_attachments()).get_content()
    pdf_streams = content_streams(pdf_bytes)
    assert b"(Status)" not in pdf_streams
    assert b"Utkast" not in pdf_streams

    # 3. Second send to another address does NOT overwrite existing party.email.
    sent2 = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "tilbud",
            "document_ref_id": quote["id"],
            "recipient_email": "annen@kunde.no",
        },
    )
    assert sent2.status_code == 201
    assert (
        portal_client.get(f"/api/v1/companies/{cid}/parties/{customer['id']}").json()["email"]
        == "tilbud@kunde.no"
    )

    # 4. English quote email prints English date (e.g. "23 December 2026"), not ISO.
    en_quote = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "party_id": customer["id"],
            "language": "en",
            "issue_date": TODAY.isoformat(),
            "valid_until": valid_until.isoformat(),
            "lines": [
                {
                    "description": "Consulting",
                    "quantity": "1",
                    "unit_price": "2000.00",
                    "tax_code": "3",
                }
            ],
        },
    ).json()
    sent_en = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "tilbud",
            "document_ref_id": en_quote["id"],
            "recipient_email": "tilbud@kunde.no",
        },
    )
    assert sent_en.status_code == 201, sent_en.text
    en_plain = captured[-1].get_body(preferencelist=("plain",))
    assert en_plain is not None
    assert valid_until.isoformat() not in en_plain.get_content()
    en_pdf_streams = content_streams(next(captured[-1].iter_attachments()).get_content())
    assert b"(Status)" not in en_pdf_streams
    assert b"Draft" not in en_pdf_streams

    # 5. Auto-purring falls back to Party.email even when invoice was never emailed before.
    overdue_due = TODAY - timedelta(days=10)
    draft_inv = create_draft(
        portal_client,
        cid,
        party_id=customer["id"],
        delivery_date=(overdue_due - timedelta(days=14)).isoformat(),
        due_date=overdue_due.isoformat(),
    )
    inv = issue(portal_client, cid, draft_inv["id"]).json()
    plan_put = write(
        portal_client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={
            "enabled": True,
            "reminder_days_after_due": 7,
            "purring_days_after_due": 15,
            "inkassovarsel_days_after_due": 30,
            "include_default_interest": True,
            "auto_email_via_eea": True,
        },
    )
    assert plan_put.status_code == 200, plan_put.text

    preview = portal_client.get(f"/api/v1/companies/{cid}/utsendelse/purreplan/forfalte").json()
    row = next(r for r in preview["items"] if r["document_id"] == inv["id"])
    assert row["recipient_email"] == "tilbud@kunde.no"

    run = write(
        portal_client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
        json={"document_ids": [inv["id"]], "send_emails": True},
    )
    assert run.status_code == 201, run.text
    assert run.json()["created_count"] == 1
    assert run.json()["created"][0]["email_sent"] is True
    rem_msg = captured[-1]
    assert rem_msg["To"] == "tilbud@kunde.no"
    rem_plain = rem_msg.get_body(preferencelist=("plain",))
    assert rem_plain is not None
    # Reminder email prints localized Norwegian date, not ISO YYYY-MM-DD.
    assert re.search(r"\b\d{4}-\d{2}-\d{2}\b", rem_plain.get_content()) is None
