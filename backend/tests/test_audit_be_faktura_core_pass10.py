"""Pass 10 regression tests for ``be-faktura-core`` audit fixes.

Covers:
1. Live cross-part handoff from ``be-faktura-portal-recurring`` pass 8:
   ``POST /faste-fakturaer``, ``PATCH /faste-fakturaer/{id}``,
   ``PUT /faste-fakturaer/{id}/automatisering``, and
   ``POST /faste-fakturaer/{id}/kjor`` enforce ``post.configured`` +
   ``user.email_verified_at`` (403 ``email_verification_required``) for
   email-capable ``auto_send`` channels (``auto``, ``epost``, ``ehf_og_epost``),
   and ``POST /faste-fakturaer/{id}/kjor`` enforces
   ``rate_limit.check_document_email_rate_limit`` (429
   ``document_email_rate_limited``) before issuing an invoice.
2. Active PDF content sanitization in ``domain/faktura/merged_pdf.py``:
   untrusted PDF attachments merged into invoice PDFs have page ``/AA``,
   ``/JavaScript``/``/Launch``/``/SubmitForm``/``javascript:`` URI links,
   chained ``/Next`` actions, active annotation subtypes (``/Widget``,
   ``/RichMedia``, ``/FileAttachment``, ``/Screen``), and catalog-level
   ``/OpenAction``/``/Names`` stripped while preserving static content and safe
   ``https://`` / ``/GoTo`` links.
3. PostgreSQL signed 32-bit integer (``_MAX_PG_INT32``) guards on document,
   payment voucher, recurring template, project, party filter, and pagination
   offset parameters across ``domain/faktura/service`` and ``api/v1/faktura``.
4. Live cross-part handoff from ``be-ledger-chart-dims`` pass 9:
   ``PATCH /faktura/{document_id}/forfallsdato`` filters
   ``Company.closed_at.is_(None)`` when locking ``Company`` with
   ``with_for_update(key_share=True)`` and raises ``CompanyNotFoundError``
   (HTTP 404) if the company was concurrently closed.
"""

from __future__ import annotations

import asyncio
import io
from datetime import date, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, TextStringObject
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.api.deps import CompanyContext
from myntos.api.v1.faktura.lifecycle import change_faktura_due_date
from myntos.api.v1.faktura.schemas import ChangeDueDateRequest
from myntos.auth import rate_limit
from myntos.core import doc_mail
from myntos.core.clock import oslo_today, utc_now
from myntos.domain.faktura import merged_pdf
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.identity.models import AgentKey, CompanyMembership
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from tests.conftest import RecordingMailer, register, verify_latest_email, write
from tests.test_faktura_api import (
    create_draft,
    issue,
    make_company,
    signed_in_company,
)

OVER_INT32 = 2_147_483_648
HUGE_INT = 9_999_999_999_999


def _complete_recurring_setup(client: TestClient, company_id: int) -> None:
    res = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/faste-fakturaer/oppsett",
        json={"email": "faktura@selger.no", "recurring_default_channel": "epost"},
    )
    assert res.status_code == 200, res.text


def _make_customer(
    client: TestClient,
    company_id: int,
    *,
    name: str = "Fjord Kunde AS",
    email: str = "kunde@eksempel.no",
) -> dict[str, Any]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "party_type": "kunde",
            "name": name,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "email": email,
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _recurring_payload(
    party_id: int,
    *,
    next_issue_date: str | None = None,
    automation_mode: str = "manuell",
    delivery_channel: str = "epost",
    recipient_email: str = "kunde@eksempel.no",
) -> dict[str, Any]:
    return {
        "party_id": party_id,
        "title": "Månedlig drift",
        "interval": "maanedlig",
        "next_issue_date": next_issue_date or oslo_today().isoformat(),
        "payment_terms_days": 14,
        "buyer_is_business": False,
        "delivery_place": "Oslo",
        "automation_mode": automation_mode,
        "delivery_channel": delivery_channel,
        "recipient_email": recipient_email,
        "lines": [
            {
                "description": "Driftsavtale {periode}",
                "quantity": "1",
                "unit_price": "1500.00",
                "tax_code": "3",
            }
        ],
    }


def _enable_fake_eea_doc_mail(monkeypatch: pytest.MonkeyPatch, sent: list[Any]) -> None:
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea.local")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@selger.no")
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda msg, _settings: sent.append(msg))


# ---------------------------------------------------------------------------
# 1. Recurring invoice email verification & rate-limit guards
# ---------------------------------------------------------------------------


def test_recurring_routes_enforce_email_verification_when_mailer_configured(
    client: TestClient,
    outbox: RecordingMailer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unverified users cannot enable, edit, or run email-capable auto_send templates."""
    assert outbox.configured is True
    sent_emails: list[Any] = []
    _enable_fake_eea_doc_mail(monkeypatch, sent_emails)
    reg = register(client, "unverified-rec@example.no", full_name="Kari Ubekreftet")
    org_id = int(reg["memberships"][0]["organization_id"])
    company = make_company(client, org_id, orgnr="987654325", name="Ubekreftet AS")
    cid = int(company["id"])
    _complete_recurring_setup(client, cid)
    customer = _make_customer(client, cid)
    pid = int(customer["id"])
    today_iso = oslo_today().isoformat()
    future_iso = (oslo_today() + timedelta(days=30)).isoformat()

    # 1a. POST /faste-fakturaer blocks all email-capable auto_send channels.
    for channel in ("auto", "epost", "ehf_og_epost"):
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faste-fakturaer",
            json=_recurring_payload(
                pid,
                next_issue_date=today_iso,
                automation_mode="auto_send",
                delivery_channel=channel,
            ),
        )
        assert res.status_code == 403, f"channel={channel}: {res.text}"
        assert res.json()["code"] == "email_verification_required"

    # Non-email auto_send (ingen / ehf) and draft-only modes stay allowed.
    for mode, channel in (
        ("auto_send", "ingen"),
        ("auto_send", "ehf"),
        ("manuell", "epost"),
        ("auto_utkast", "epost"),
    ):
        ok = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faste-fakturaer",
            json=_recurring_payload(
                pid,
                next_issue_date=today_iso,
                automation_mode=mode,
                delivery_channel=channel,
            ),
        )
        assert ok.status_code == 201, f"mode={mode} channel={channel}: {ok.text}"

    # Create a manual template and an auto_send+ehf template for PATCH / PUT tests.
    manual_tpl = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json=_recurring_payload(
            pid,
            next_issue_date=today_iso,
            automation_mode="manuell",
            delivery_channel="epost",
        ),
    ).json()
    manual_id = int(manual_tpl["id"])

    ehf_tpl = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json=_recurring_payload(
            pid,
            next_issue_date=today_iso,
            automation_mode="auto_send",
            delivery_channel="ehf",
        ),
    ).json()
    ehf_id = int(ehf_tpl["id"])

    # 1b. PATCH blocks manuell+epost -> auto_send and auto_send+ehf -> epost/auto/ehf_og_epost.
    patch_enable = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faste-fakturaer/{manual_id}",
        json={"automation_mode": "auto_send"},
    )
    assert patch_enable.status_code == 403, patch_enable.text
    assert patch_enable.json()["code"] == "email_verification_required"

    for channel in ("auto", "epost", "ehf_og_epost"):
        patch_ch = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faste-fakturaer/{ehf_id}",
            json={"delivery_channel": channel},
        )
        assert patch_ch.status_code == 403, f"channel={channel}: {patch_ch.text}"
        assert patch_ch.json()["code"] == "email_verification_required"

    # 1c. PUT /automatisering blocks email-capable auto_send, allows ingen/manuell,
    # and returns 404 (not 403) for unknown template IDs.
    for channel in ("auto", "epost", "ehf_og_epost"):
        put_res = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/faste-fakturaer/{manual_id}/automatisering",
            json={
                "automation_mode": "auto_send",
                "delivery_channel": channel,
                "recipient_email": "kunde@eksempel.no",
            },
        )
        assert put_res.status_code == 403, f"channel={channel}: {put_res.text}"
        assert put_res.json()["code"] == "email_verification_required"

    put_missing = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/999999/automatisering",
        json={
            "automation_mode": "auto_send",
            "delivery_channel": "epost",
            "recipient_email": "kunde@eksempel.no",
        },
    )
    assert put_missing.status_code == 404
    assert put_missing.json()["code"] == "recurring_invoice_not_found"

    patch_missing = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faste-fakturaer/999999",
        json={"automation_mode": "auto_send"},
    )
    assert patch_missing.status_code == 404
    assert patch_missing.json()["code"] == "recurring_invoice_not_found"

    put_ingen = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/{manual_id}/automatisering",
        json={"automation_mode": "auto_send", "delivery_channel": "ingen"},
    )
    assert put_ingen.status_code == 200, put_ingen.text

    # Verify email now, enable auto_send+epost, then confirm execution works.
    verify_latest_email(client, email="unverified-rec@example.no")
    due_tpl_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json=_recurring_payload(
            pid,
            next_issue_date=today_iso,
            automation_mode="auto_send",
            delivery_channel="epost",
        ),
    )
    assert due_tpl_res.status_code == 201, due_tpl_res.text
    due_tpl_id = int(due_tpl_res.json()["id"])

    future_tpl_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json=_recurring_payload(
            pid,
            next_issue_date=future_iso,
            automation_mode="auto_send",
            delivery_channel="epost",
        ),
    )
    assert future_tpl_res.status_code == 201, future_tpl_res.text
    future_tpl_id = int(future_tpl_res.json()["id"])

    run_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer/{due_tpl_id}/kjor",
    )
    assert run_ok.status_code == 201, run_ok.text
    assert run_ok.json()["document"]["status"] == "utstedt"
    assert len(sent_emails) == 1

    # Future-dated auto_send+epost template creates a draft only (no email sent).
    future_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer/{future_tpl_id}/kjor",
    )
    assert future_ok.status_code == 201, future_ok.text
    assert future_ok.json()["document"]["status"] == "utkast"
    assert len(sent_emails) == 1


def test_recurring_execute_enforces_email_verification_and_rate_limit_before_issuing(
    client: TestClient,
    outbox: RecordingMailer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``POST /faste-fakturaer/{id}/kjor`` checks email verification and rate limits pre-issue."""
    sent_emails: list[Any] = []
    _enable_fake_eea_doc_mail(monkeypatch, sent_emails)
    try:
        # Register while outbox is configured so a verification email is queued,
        # but do NOT verify it yet.
        reg = register(client, "rec-kjor@example.no", full_name="Ola Kjører")
        org_id = int(reg["memberships"][0]["organization_id"])
        company = make_company(client, org_id, orgnr="987654325", name="Kjører AS")
        cid = int(company["id"])
        _complete_recurring_setup(client, cid)
        customer = _make_customer(client, cid)
        pid = int(customer["id"])
        today_iso = oslo_today().isoformat()
        future_iso = (oslo_today() + timedelta(days=30)).isoformat()

        # Step 1: Temporarily flip outbox.configured = False to seed legacy
        # auto_send+epost templates (simulating templates created before verification
        # was turned on or created by another verified colleague).
        outbox.configured = False
        due_tpl = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faste-fakturaer",
            json=_recurring_payload(
                pid,
                next_issue_date=today_iso,
                automation_mode="auto_send",
                delivery_channel="epost",
            ),
        ).json()
        due_id = int(due_tpl["id"])

        future_tpl = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faste-fakturaer",
            json=_recurring_payload(
                pid,
                next_issue_date=future_iso,
                automation_mode="auto_send",
                delivery_channel="epost",
            ),
        ).json()
        future_id = int(future_tpl["id"])

        ingen_tpl = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faste-fakturaer",
            json=_recurring_payload(
                pid,
                next_issue_date=today_iso,
                automation_mode="auto_send",
                delivery_channel="ingen",
            ),
        ).json()
        ingen_id = int(ingen_tpl["id"])

        # Step 2: Turn on configured mailer while user is STILL unverified.
        outbox.configured = True

        # Editing recipient on active auto_send+epost is blocked for unverified user...
        patch_recipient = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faste-fakturaer/{due_id}",
            json={"recipient_email": "annen@eksempel.no"},
        )
        assert patch_recipient.status_code == 403
        assert patch_recipient.json()["code"] == "email_verification_required"

        # ...while pausing is still allowed!
        pause_ok = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faste-fakturaer/{due_id}",
            json={"active": False},
        )
        assert pause_ok.status_code == 200, pause_ok.text
        assert pause_ok.json()["active"] is False

        # Re-enabling an auto_send+epost template is blocked while unverified.
        unpause_blocked = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faste-fakturaer/{due_id}",
            json={"active": True},
        )
        assert unpause_blocked.status_code == 403
        assert unpause_blocked.json()["code"] == "email_verification_required"

        # Reactivate template while unconfigured, then re-enable mailer.
        outbox.configured = False
        assert (
            write(
                client,
                "PATCH",
                f"/api/v1/companies/{cid}/faste-fakturaer/{due_id}",
                json={"active": True},
            ).status_code
            == 200
        )
        outbox.configured = True

        # Manual execute on due auto_send+epost fails 403 BEFORE issuing any invoice!
        kjor_unverified = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faste-fakturaer/{due_id}/kjor",
        )
        assert kjor_unverified.status_code == 403, kjor_unverified.text
        assert kjor_unverified.json()["code"] == "email_verification_required"
        assert client.get(f"/api/v1/companies/{cid}/faktura").json() == []
        assert sent_emails == []

        # Future-dated auto_send+epost still creates a draft only without requiring email verify.
        kjor_future = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faste-fakturaer/{future_id}/kjor",
        )
        assert kjor_future.status_code == 201, kjor_future.text
        assert kjor_future.json()["document"]["status"] == "utkast"

        # Step 3: Verify email now and test document-email rate limiting on kjor!
        verify_latest_email(client, email="rec-kjor@example.no")
        rate_limit.reset_auth_rate_limits()
        monkeypatch.setattr(rate_limit, "_DOC_MAIL_MAX_PER_USER", 1)

        # First due auto_send+epost run consumes the 1 allowed email slot and succeeds.
        first_run = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faste-fakturaer/{due_id}/kjor",
        )
        assert first_run.status_code == 201, first_run.text
        assert first_run.json()["document"]["status"] == "utstedt"
        assert len(sent_emails) == 1

        # Create a second due auto_send+epost template and execute it -> 429 BEFORE issuing!
        due_tpl_2 = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faste-fakturaer",
            json=_recurring_payload(
                pid,
                next_issue_date=today_iso,
                automation_mode="auto_send",
                delivery_channel="epost",
            ),
        ).json()
        invoices_before = len(client.get(f"/api/v1/companies/{cid}/faktura").json())
        limited = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faste-fakturaer/{due_tpl_2['id']}/kjor",
        )
        assert limited.status_code == 429, limited.text
        assert limited.json()["code"] == "document_email_rate_limited"
        # No invoice was issued and no email was dispatched on 429.
        assert len(client.get(f"/api/v1/companies/{cid}/faktura").json()) == invoices_before
        assert len(sent_emails) == 1

        # Non-email channel (ingen) is NOT blocked by the document email rate limit.
        ingen_run = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faste-fakturaer/{ingen_id}/kjor",
        )
        assert ingen_run.status_code == 201, ingen_run.text
        assert ingen_run.json()["document"]["status"] == "utstedt"
    finally:
        outbox.configured = True


# ---------------------------------------------------------------------------
# 2. Merged PDF active-content sanitization
# ---------------------------------------------------------------------------


def _build_hostile_attachment_pdf() -> bytes:
    """Build a valid PDF containing catalog /OpenAction, page /AA, unsafe and safe annotations."""
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    # Page-level /AA (automatic JS on page open)
    page[NameObject("/AA")] = DictionaryObject(
        {
            NameObject("/O"): DictionaryObject(
                {
                    NameObject("/S"): NameObject("/JavaScript"),
                    NameObject("/JS"): TextStringObject("app.alert('page-aa')"),
                }
            )
        }
    )
    js_link = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Link"),
            NameObject("/Rect"): ArrayObject([]),
            NameObject("/A"): DictionaryObject(
                {
                    NameObject("/S"): NameObject("/JavaScript"),
                    NameObject("/JS"): TextStringObject("app.alert('js-link')"),
                }
            ),
        }
    )
    js_uri_link = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Link"),
            NameObject("/Rect"): ArrayObject([]),
            NameObject("/A"): DictionaryObject(
                {
                    NameObject("/S"): NameObject("/URI"),
                    NameObject("/URI"): TextStringObject("javascript:alert(1)"),
                }
            ),
        }
    )
    launch_link = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Link"),
            NameObject("/Rect"): ArrayObject([]),
            NameObject("/A"): DictionaryObject(
                {
                    NameObject("/S"): NameObject("/Launch"),
                    NameObject("/F"): TextStringObject("cmd.exe"),
                }
            ),
        }
    )
    widget_annot = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Widget"),
            NameObject("/Rect"): ArrayObject([]),
        }
    )
    safe_https_with_chained_js = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Link"),
            NameObject("/Rect"): ArrayObject([]),
            NameObject("/AA"): DictionaryObject(
                {
                    NameObject("/E"): DictionaryObject(
                        {
                            NameObject("/S"): NameObject("/JavaScript"),
                            NameObject("/JS"): TextStringObject("app.alert('hover')"),
                        }
                    )
                }
            ),
            NameObject("/A"): DictionaryObject(
                {
                    NameObject("/S"): NameObject("/URI"),
                    NameObject("/URI"): TextStringObject("https://myntos.no"),
                    NameObject("/Next"): DictionaryObject(
                        {
                            NameObject("/S"): NameObject("/JavaScript"),
                            NameObject("/JS"): TextStringObject("app.alert('chained')"),
                        }
                    ),
                }
            ),
        }
    )
    visual_highlight = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Highlight"),
            NameObject("/Rect"): ArrayObject([]),
        }
    )
    page[NameObject("/Annots")] = ArrayObject(
        [
            writer._add_object(js_link),
            writer._add_object(js_uri_link),
            writer._add_object(launch_link),
            writer._add_object(widget_annot),
            writer._add_object(safe_https_with_chained_js),
            writer._add_object(visual_highlight),
        ]
    )
    # Catalog-level /OpenAction
    writer._root_object[NameObject("/OpenAction")] = DictionaryObject(
        {
            NameObject("/S"): NameObject("/JavaScript"),
            NameObject("/JS"): TextStringObject("app.alert('open-action')"),
        }
    )
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_merged_pdf_sanitizes_active_scripts_and_actions_from_pdf_attachments() -> None:
    """Staging and concatenating untrusted PDFs strips /AA, /JavaScript, /Launch, /OpenAction."""
    hostile = _build_hostile_attachment_pdf()
    staged = merged_pdf._validate_and_stage_pdf(hostile, remaining_pages=10)
    assert staged is not None
    staged_bytes, page_count = staged
    assert page_count == 1

    reader = PdfReader(io.BytesIO(staged_bytes))
    root = reader.trailer["/Root"].get_object()
    assert isinstance(root, DictionaryObject)
    assert NameObject("/OpenAction") not in root
    page = reader.pages[0]
    assert NameObject("/AA") not in page
    annots_obj = page[NameObject("/Annots")].get_object()
    assert isinstance(annots_obj, ArrayObject)
    annots = [a.get_object() for a in annots_obj]
    # Only the sanitized https:// link and the visual /Highlight survive.
    assert len(annots) == 2
    subtypes = {str(a[NameObject("/Subtype")]) for a in annots}
    assert subtypes == {"/Link", "/Highlight"}
    link_annot = next(a for a in annots if str(a[NameObject("/Subtype")]) == "/Link")
    assert NameObject("/AA") not in link_annot
    action = link_annot[NameObject("/A")].get_object()
    assert str(action[NameObject("/S")]) == "/URI"
    assert str(action[NameObject("/URI")]) == "https://myntos.no"
    assert NameObject("/Next") not in action
    assert b"/JavaScript" not in staged_bytes
    assert b"/Launch" not in staged_bytes

    # Concatenating via _concat_pdf_frames also strips catalog-level /OpenAction.
    concat_bytes = merged_pdf._concat_pdf_frames(merged_pdf._pack_pdf_frames([hostile]))
    concat_reader = PdfReader(io.BytesIO(concat_bytes))
    concat_root = concat_reader.trailer["/Root"].get_object()
    assert isinstance(concat_root, DictionaryObject)
    assert NameObject("/OpenAction") not in concat_root


def test_merged_pdf_endpoint_strips_active_scripts_from_uploaded_attachment(
    client: TestClient,
    tmp_path: Path,
) -> None:
    """End-to-end GET .../pdf-med-vedlegg delivers sanitized pages with zero PDF scripts."""
    del tmp_path
    company = signed_in_company(client)
    cid = int(company["id"])
    draft = create_draft(client, cid)
    doc_id = int(draft["id"])

    hostile = _build_hostile_attachment_pdf()
    upload = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{doc_id}/vedlegg",
        files={"file": ("timeliste.pdf", hostile, "application/pdf")},
    )
    assert upload.status_code == 201, upload.text

    res = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}/pdf-med-vedlegg")
    assert res.status_code == 200, res.text
    assert res.headers["x-merged-attachments-count"] == "1"
    reader = PdfReader(io.BytesIO(res.content))
    assert len(reader.pages) == 2
    root = reader.trailer["/Root"].get_object()
    assert isinstance(root, DictionaryObject)
    assert NameObject("/OpenAction") not in root
    attached_page = reader.pages[1]
    assert NameObject("/AA") not in attached_page
    assert b"/JavaScript" not in res.content
    assert b"/Launch" not in res.content


# ---------------------------------------------------------------------------
# 3. PostgreSQL signed 32-bit integer (int32) bounds across faktura API
# ---------------------------------------------------------------------------


def test_faktura_routes_reject_out_of_int32_ids_and_offsets_cleanly(client: TestClient) -> None:
    """Out-of-range int32 IDs return clean 404/200/422 instead of asyncpg DataError 500."""
    company = signed_in_company(client)
    cid = int(company["id"])
    draft = create_draft(client, cid)
    issued = issue(client, cid, int(draft["id"]))
    assert issued.status_code == 201, issued.text
    doc_id = int(issued.json()["id"])
    today_iso = oslo_today().isoformat()

    # Document PK routes return 404 invoice_not_found for > int32 and <= 0 IDs.
    for bad_id in (0, -5, OVER_INT32, HUGE_INT):
        assert client.get(f"/api/v1/companies/{cid}/faktura/{bad_id}").status_code == 404
        assert client.get(f"/api/v1/companies/{cid}/faktura/{bad_id}/kontroll").status_code == 404
        assert client.get(f"/api/v1/companies/{cid}/faktura/{bad_id}/pdf").status_code == 404
        assert (
            write(client, "PATCH", f"/api/v1/companies/{cid}/faktura/{bad_id}", json={}).status_code
            == 404
        )
        assert (
            write(client, "DELETE", f"/api/v1/companies/{cid}/faktura/{bad_id}").status_code == 404
        )
        assert (
            write(
                client, "POST", f"/api/v1/companies/{cid}/faktura/{bad_id}/utsted", json={}
            ).status_code
            == 404
        )
        assert (
            write(
                client, "POST", f"/api/v1/companies/{cid}/faktura/{bad_id}/kreditnota", json={}
            ).status_code
            == 404
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/faktura/{bad_id}/endre-dato/forhandsvis",
                json={"issue_date": today_iso},
            ).status_code
            == 404
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/faktura/{bad_id}/endre-dato",
                json={"issue_date": today_iso},
            ).status_code
            == 404
        )
        assert (
            write(
                client,
                "PATCH",
                f"/api/v1/companies/{cid}/faktura/{bad_id}/forfallsdato",
                json={"due_date": today_iso},
            ).status_code
            == 404
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/faktura/{bad_id}/innbetalinger",
                json={"paid_on": today_iso, "amount": "100.00"},
            ).status_code
            == 404
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/faktura/{bad_id}/innbetalinger/reverser",
            ).status_code
            == 404
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/faktura/{bad_id}/refusjon",
                json={"refunded_on": today_iso, "amount": "100.00"},
            ).status_code
            == 404
        )

    # Voucher PK on payment reversal returns 404 payment_not_found.
    for bad_vid in (0, -1, OVER_INT32, HUGE_INT):
        rev = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{doc_id}/innbetalinger/{bad_vid}/reverser",
        )
        assert rev.status_code == 404, rev.text
        assert rev.json()["code"] == "payment_not_found"

    # Recurring PK routes return 404 recurring_invoice_not_found.
    for bad_rid in (0, -1, OVER_INT32, HUGE_INT):
        assert (
            client.get(f"/api/v1/companies/{cid}/faste-fakturaer/{bad_rid}/forhandsvis").status_code
            == 404
        )
        assert (
            client.get(f"/api/v1/companies/{cid}/faste-fakturaer/{bad_rid}/historikk").status_code
            == 404
        )
        assert (
            write(
                client,
                "PATCH",
                f"/api/v1/companies/{cid}/faste-fakturaer/{bad_rid}",
                json={"title": "Test"},
            ).status_code
            == 404
        )
        assert (
            write(
                client,
                "PUT",
                f"/api/v1/companies/{cid}/faste-fakturaer/{bad_rid}/automatisering",
                json={"automation_mode": "manuell", "delivery_channel": "ingen"},
            ).status_code
            == 404
        )
        del_res = write(client, "DELETE", f"/api/v1/companies/{cid}/faste-fakturaer/{bad_rid}")
        assert del_res.status_code == 404
        assert (
            write(
                client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/{bad_rid}/generer"
            ).status_code
            == 404
        )
        assert (
            write(
                client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/{bad_rid}/kjor"
            ).status_code
            == 404
        )

    # List endpoint: out-of-range party_id returns [] cleanly; > int32 offset returns 422.
    by_party = client.get(f"/api/v1/companies/{cid}/faktura?party_id={HUGE_INT}")
    assert by_party.status_code == 200
    assert by_party.json() == []

    bad_offset = client.get(f"/api/v1/companies/{cid}/faktura?offset={OVER_INT32}")
    assert bad_offset.status_code == 422

    # Out-of-range project_id on draft create/update and recurring create/update returns 404.
    bad_proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={"buyer_name": "Kunde AS", "project_id": HUGE_INT, "lines": []},
    )
    assert bad_proj.status_code == 404, bad_proj.text
    assert bad_proj.json()["code"] == "project_not_found"

    draft2 = create_draft(client, cid)
    bad_proj_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft2['id']}",
        json={"project_id": OVER_INT32},
    )
    assert bad_proj_patch.status_code == 404, bad_proj_patch.text
    assert bad_proj_patch.json()["code"] == "project_not_found"

    _complete_recurring_setup(client, cid)
    customer = _make_customer(client, cid)
    bad_rec_proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            **_recurring_payload(int(customer["id"]), next_issue_date=today_iso),
            "project_id": HUGE_INT,
        },
    )
    assert bad_rec_proj.status_code == 404, bad_rec_proj.text
    assert bad_rec_proj.json()["code"] == "project_not_found"

    good_rec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json=_recurring_payload(int(customer["id"]), next_issue_date=today_iso),
    )
    assert good_rec.status_code == 201, good_rec.text
    bad_rec_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faste-fakturaer/{good_rec.json()['id']}",
        json={"project_id": OVER_INT32},
    )
    assert bad_rec_patch.status_code == 404, bad_rec_patch.text
    assert bad_rec_patch.json()["code"] == "project_not_found"


# ---------------------------------------------------------------------------
# 4. Closed-company guard on Company FOR NO KEY UPDATE lock in lifecycle.py
# ---------------------------------------------------------------------------


def test_change_due_date_agent_key_rejects_concurrently_closed_company(
    client: TestClient,
    database_url: str,
) -> None:
    """Agent-key due-date edits must raise CompanyNotFoundError when company closes mid-flight."""
    company_data = signed_in_company(client)
    cid = int(company_data["id"])
    draft = create_draft(client, cid)
    issued = issue(client, cid, int(draft["id"]))
    assert issued.status_code == 201, issued.text
    doc_id = int(issued.json()["id"])
    original_due = date.fromisoformat(issued.json()["due_date"])
    new_due = date.fromisoformat(issued.json()["issue_date"]) + timedelta(days=45)
    assert new_due != original_due

    async def _exercise() -> None:
        engine = create_async_engine(database_url)
        sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        try:
            async with sessions() as db:
                company = await db.scalar(select(Company).where(Company.id == cid))
                membership = await db.scalar(
                    select(CompanyMembership).where(CompanyMembership.company_id == cid)
                )
                assert company is not None
                assert membership is not None
                # Simulate concurrent closure committed after CurrentCompany resolved context.
                await db.execute(
                    update(Company).where(Company.id == cid).values(closed_at=utc_now())
                )
                await db.commit()

            async with sessions() as db:
                fake_agent_key = cast(AgentKey, object())
                ctx = CompanyContext(
                    company=company,
                    membership=membership,
                    agent_key=fake_agent_key,
                )
                with pytest.raises(CompanyNotFoundError):
                    await change_faktura_due_date(
                        document_id=doc_id,
                        payload=ChangeDueDateRequest(due_date=new_due),
                        context=ctx,
                        db=db,
                    )

            async with sessions() as db:
                doc = await db.scalar(select(SalesDocument).where(SalesDocument.id == doc_id))
                assert doc is not None
                assert doc.due_date == original_due
        finally:
            await engine.dispose()

    asyncio.run(_exercise())
