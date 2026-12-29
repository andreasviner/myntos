"""End-to-end tests for customizable recurring invoices, live previews, and automated sending."""

from __future__ import annotations

import asyncio
import io
from datetime import date, timedelta
from email.message import EmailMessage
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura.models import (
    PdfStyle,
    RecurringInterval,
)
from myntos.domain.faktura.portal_email import (
    compose_email_bodies,
    format_email_date,
    format_norwegian_account,
)
from myntos.domain.faktura.recurring.placeholders import render_placeholders, upcoming_schedule
from myntos.domain.peppol.models import PeppolRegistration
from myntos.integrations import ademico, peppol_smp
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import agent_header, register, verify_latest_email, write
from tests.test_faktura_api import make_company, signed_in_company


def _session_factory(database_url: str) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _complete_recurring_setup(
    client: TestClient,
    company_id: int,
    *,
    email: str = "faktura@selger.no",
    channel: str = "auto",
) -> None:
    resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/faste-fakturaer/oppsett",
        json={
            "email": email,
            "recurring_default_channel": channel,
            "complete_recurring_setup": True,
        },
    )
    assert resp.status_code == 200, resp.text


def _customer(
    client: TestClient,
    company_id: int,
    *,
    name: str = "Kunde Bedrift AS",
    orgnr: str | None = "915933149",
    invoice_language: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "party_type": "kunde",
        "name": name,
        "address_line": "Storgata 10",
        "postal_code": "0155",
        "city": "Oslo",
    }
    if orgnr is not None:
        payload["orgnr"] = orgnr
    if invoice_language is not None:
        payload["invoice_language"] = invoice_language
    resp = write(client, "POST", f"/api/v1/companies/{company_id}/parties", json=payload)
    assert resp.status_code == 201, resp.text
    result: dict[str, Any] = resp.json()
    return result


def _configure_fake_eea_smtp(
    monkeypatch: pytest.MonkeyPatch,
) -> list[EmailMessage]:
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.tem.scaleway.com")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USERNAME", "project-id")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PASSWORD", "secret")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@post.myntos.no")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USE_TLS", "true")
    captured: list[EmailMessage] = []
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda msg, _s: captured.append(msg))
    return captured


def test_placeholders_and_upcoming_schedule() -> None:
    issue_on = date(2026, 12, 1)
    due_on = date(2026, 12, 15)
    rendered_nb = render_placeholders(
        "Driftsavtale for {periode} ({måned} {år}, {kvartal}) - forfall {forfall} og {ukjent}",
        issue_date=issue_on,
        due_date=due_on,
        interval=RecurringInterval.MAANEDLIG,
        language="nb",
    )
    assert (
        rendered_nb
        == "Driftsavtale for desember 2026 (desember 2026, Q4) - forfall 15.12.2026 og {ukjent}"
    )

    rendered_en = render_placeholders(
        "Retainer {period} ({month} {year}, {quarter}) due {due_date}",
        issue_date=date(2026, 4, 1),
        due_date=date(2026, 4, 15),
        interval=RecurringInterval.KVARTALSVIS,
        language="en",
    )
    assert rendered_en == "Retainer Q2 2026 (April 2026, Q2) due 2026-04-15"

    # Month-end clamping with anchor_day (Jan 31 -> Feb 28 -> Mar 31) and final run marker.
    runs = upcoming_schedule(
        start_date=date(2026, 1, 31),
        interval=RecurringInterval.MAANEDLIG,
        payment_terms_days=14,
        end_date=date(2026, 3, 31),
        language="nb",
        count=4,
    )
    assert [r.issue_date for r in runs] == [
        date(2026, 1, 31),
        date(2026, 2, 28),
        date(2026, 3, 31),
    ]
    assert [r.is_final for r in runs] == [False, False, True]


def test_live_preview_and_pdf_render_without_side_effects(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_fake_eea_smtp(monkeypatch)
    company = make_company(
        client, register(client)["memberships"][0]["organization_id"], first_financial_year=2026
    )
    cid = company["id"]
    customer = _customer(client, cid, name="Kvam Tech AS", orgnr="915933149")

    payload = {
        "party_id": customer["id"],
        "title": "Månedlig driftsavtale",
        "interval": "maanedlig",
        "next_issue_date": "2026-12-01",
        "end_date": "2027-02-01",
        "payment_terms_days": 14,
        "language": "nb",
        "pdf_style": "moderne",
        "currency_code": "NOK",
        "buyer_reference": "Leif ({måned})",
        "note": "Fast driftsavtale for {periode}.",
        "document_discount_percent": "10",
        "automation_mode": "auto_send",
        "delivery_channel": "epost",
        "recipient_email": "leif@kvamtech.com",
        "email_subject": "Faktura for {periode}",
        "email_message": "Hei! Vedlagt ligger faktura for {periode}.",
        "include_share_link": True,
        "lines": [
            {
                "description": "Driftsavtale - {periode}",
                "quantity": "1",
                "unit_price": "2000.00",
                "tax_code": "3",
            }
        ],
    }

    preview_resp = write(
        client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis", json=payload
    )
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()
    assert preview["buyer_name"] == "Kvam Tech AS"
    assert preview["pdf_style"] == "moderne"
    assert preview["lines"][0]["description"] == "Driftsavtale - desember 2026"
    assert preview["note"] == "Fast driftsavtale for desember 2026."
    assert preview["buyer_reference"] == "Leif (desember)"
    assert preview["net_total"] == "1800.00"
    assert preview["vat_total"] == "450.00"
    assert preview["gross_total"] == "2250.00"
    assert preview["delivery"]["will_send_email"] is True
    assert preview["delivery"]["from_email"] == "faktura@post.myntos.no"
    assert preview["delivery"]["recipient_email"] == "leif@kvamtech.com"
    assert preview["delivery"]["email_subject"] == "Faktura for desember 2026"
    assert "Vedlagt ligger faktura for desember 2026." in preview["delivery"]["email_text_body"]
    assert len(preview["upcoming"]) == 3
    assert preview["upcoming"][-1]["is_final"] is True
    assert preview["can_auto_send"] is True

    # Live PDF preview renders real readable PDF bytes without saving any draft or taking a number.
    pdf_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis-pdf",
        json=payload,
    )
    assert pdf_resp.status_code == 200, pdf_resp.text
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.content.startswith(b"%PDF-")
    extracted = "\n".join(
        page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_resp.content)).pages
    )
    assert "Kvam Tech AS" in extracted
    assert "desember 2026" in extracted

    # Zero invoices or drafts created in the books.
    docs = client.get(f"/api/v1/companies/{cid}/faktura").json()
    assert docs == []


def test_execute_auto_send_email_issues_and_sends_and_logs_history(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = _configure_fake_eea_smtp(monkeypatch)
    company = signed_in_company(client)
    verify_latest_email(client)
    cid = company["id"]
    _complete_recurring_setup(client, cid)
    customer = _customer(client, cid, name="Privat Kunde", orgnr=None)

    today = date.today()
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Medlemskap",
            "interval": "maanedlig",
            "next_issue_date": today.isoformat(),
            "payment_terms_days": 14,
            "pdf_style": "kontrast",
            "buyer_is_business": False,
            "automation_mode": "auto_send",
            "delivery_channel": "epost",
            "recipient_email": "medlem@kunde.no",
            "email_subject": "Faktura for {periode}",
            "email_message": "Takk for medlemskapet i {periode}!",
            "include_share_link": True,
            "lines": [
                {
                    "description": "Medlemskontingent {periode}",
                    "quantity": "1",
                    "unit_price": "500.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    tpl = created.json()
    assert tpl["automation_mode"] == "auto_send"
    assert tpl["delivery_channel"] == "epost"
    assert tpl["pdf_style"] == "kontrast"

    # Saved template preview endpoints work too.
    saved_preview = client.get(f"/api/v1/companies/{cid}/faste-fakturaer/{tpl['id']}/forhandsvis")
    assert saved_preview.status_code == 200
    assert saved_preview.json()["can_auto_send"] is True

    saved_pdf = client.get(
        f"/api/v1/companies/{cid}/faste-fakturaer/{tpl['id']}/forhandsvis-pdf?inline=1"
    )
    assert saved_pdf.status_code == 200
    assert saved_pdf.content.startswith(b"%PDF-")

    # Run now via POST .../kjor.
    run_resp = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/{tpl['id']}/kjor")
    assert run_resp.status_code == 201, run_resp.text
    body = run_resp.json()
    assert body["document"]["status"] == "utstedt"
    assert body["document"]["document_number"] is not None
    assert body["document"]["pdf_style"] == "kontrast"
    assert body["run"]["status"] == "sendt"
    assert "medlem@kunde.no" in (body["run"]["delivery_summary"] or "")
    assert body["template"]["last_run_status"] == "sendt"
    assert body["template"]["last_sent_at"] is not None
    assert body["template"]["next_issue_date"] > today.isoformat()

    # Exactly one EEA email sent with PDF attachment and portal link.
    assert len(captured) == 1
    msg = captured[0]
    assert "medlem@kunde.no" in str(msg["To"])
    attachments = list(msg.iter_attachments())
    assert len(attachments) == 1
    assert (attachments[0].get_filename() or "").endswith(".pdf")

    # History endpoint lists the completed run.
    hist = client.get(f"/api/v1/companies/{cid}/faste-fakturaer/{tpl['id']}/historikk")
    assert hist.status_code == 200
    runs = hist.json()
    assert len(runs) == 1
    assert runs[0]["status"] == "sendt"
    assert runs[0]["sales_document_id"] == body["document"]["id"]
    assert runs[0]["document_number"] == body["document"]["document_number"]


def test_execute_auto_send_ehf_and_email_together(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_mail = _configure_fake_eea_smtp(monkeypatch)
    company = signed_in_company(client)
    verify_latest_email(client)
    cid = company["id"]
    _complete_recurring_setup(client, cid)
    customer = _customer(client, cid, name="Peppol Bedrift AS", orgnr="915933149")

    # Register company as Peppol-verified in DB and stub Ademico + SMP.
    async def _seed_peppol() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                db.add(
                    PeppolRegistration(
                        company_id=cid,
                        remote_company_id="ent-1",
                        orgnr=company["orgnr"],
                        verified_at=utc_now(),
                        receiving_enabled=False,
                    )
                )
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(_seed_peppol())

    ehf_sent_calls: list[str] = []

    async def _fake_can_receive(_orgnr: str, *, credit_note: bool = False) -> bool:
        return True

    async def _fake_send(*, xml: str, filename: str) -> ademico.Sent:
        ehf_sent_calls.append(filename)
        return ademico.Sent(
            id="ademico-tx-42",
            delivery=ademico.Delivery(
                status="delivered",
                failure_category=None,
                failure_message=None,
            ),
        )

    monkeypatch.setattr(ademico, "is_configured", lambda: True)
    monkeypatch.setattr(peppol_smp, "can_receive", _fake_can_receive)
    monkeypatch.setattr(ademico, "send", _fake_send)

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "B2B-avtale med kopi",
            "interval": "maanedlig",
            "next_issue_date": date.today().isoformat(),
            "automation_mode": "auto_send",
            "delivery_channel": "ehf_og_epost",
            "recipient_email": "regnskap@peppolbedrift.no",
            "lines": [
                {
                    "description": "Fast bistand {periode}",
                    "quantity": "1",
                    "unit_price": "4000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    tpl_id = created.json()["id"]

    res = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/{tpl_id}/kjor")
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["run"]["status"] == "sendt"
    assert "EHF over Peppol" in (data["run"]["delivery_summary"] or "")
    assert "regnskap@peppolbedrift.no" in (data["run"]["delivery_summary"] or "")
    assert len(ehf_sent_calls) == 1
    assert len(captured_mail) == 1


def test_precheck_failure_never_consumes_invoice_number(
    client: TestClient,
) -> None:
    # EEA email is NOT configured in test env by default.
    company = signed_in_company(client)
    verify_latest_email(client)
    cid = company["id"]
    _complete_recurring_setup(client, cid)
    customer = _customer(client, cid, name="Privatperson", orgnr=None)

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Uten e-postleverandør",
            "interval": "maanedlig",
            "next_issue_date": date.today().isoformat(),
            "buyer_is_business": False,
            "automation_mode": "auto_send",
            "delivery_channel": "epost",
            "recipient_email": "kunde@eksempel.no",
            "lines": [
                {
                    "description": "Tjeneste",
                    "quantity": "1",
                    "unit_price": "300.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    tpl_id = created.json()["id"]

    res = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/{tpl_id}/kjor")
    assert res.status_code == 422
    assert res.json()["code"] == "invalid_recurring_invoice"
    # Zero drafts or issued invoices left behind.
    assert client.get(f"/api/v1/companies/{cid}/faktura").json() == []


def test_background_sweep_processes_due_and_backs_off_failures(
    client: TestClient,
    database_url: str,
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = _configure_fake_eea_smtp(monkeypatch)
    company = signed_in_company(client)
    verify_latest_email(client)
    cid = company["id"]
    _complete_recurring_setup(client, cid)
    customer = _customer(client, cid, name="Abonnent", orgnr=None)
    today = date.today()

    # 1. Manual template due today -> sweep must skip.
    r_man = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Manuell",
            "interval": "maanedlig",
            "next_issue_date": today.isoformat(),
            "buyer_is_business": False,
            "automation_mode": "manuell",
            "lines": [
                {"description": "A", "quantity": "1", "unit_price": "100.00", "tax_code": "3"}
            ],
        },
    )
    assert r_man.status_code == 201

    # 2. Auto-draft template due today -> sweep creates 1 draft.
    r_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Auto utkast",
            "interval": "maanedlig",
            "next_issue_date": today.isoformat(),
            "buyer_is_business": False,
            "automation_mode": "auto_utkast",
            "lines": [
                {"description": "B", "quantity": "1", "unit_price": "200.00", "tax_code": "3"}
            ],
        },
    )
    assert r_draft.status_code == 201

    # 3. Auto-send email template due today -> sweep issues & sends.
    r_send = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Auto send",
            "interval": "maanedlig",
            "next_issue_date": today.isoformat(),
            "buyer_is_business": False,
            "automation_mode": "auto_send",
            "delivery_channel": "epost",
            "recipient_email": "auto@kunde.no",
            "lines": [
                {"description": "C", "quantity": "1", "unit_price": "300.00", "tax_code": "3"}
            ],
        },
    )
    assert r_send.status_code == 201

    # 4. Auto-send EHF-only template for private customer (no orgnr) -> fails cleanly & backs off.
    r_fail = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Feilende EHF",
            "interval": "maanedlig",
            "next_issue_date": today.isoformat(),
            "buyer_is_business": False,
            "automation_mode": "auto_send",
            "delivery_channel": "ehf",
            "lines": [
                {"description": "D", "quantity": "1", "unit_price": "400.00", "tax_code": "3"}
            ],
        },
    )
    assert r_fail.status_code == 201
    fail_id = r_fail.json()["id"]

    # 5. Future auto-send template -> sweep skips.
    r_future = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Fremtidig",
            "interval": "maanedlig",
            "next_issue_date": (today + timedelta(days=5)).isoformat(),
            "buyer_is_business": False,
            "automation_mode": "auto_send",
            "delivery_channel": "epost",
            "recipient_email": "future@kunde.no",
            "lines": [
                {"description": "E", "quantity": "1", "unit_price": "500.00", "tax_code": "3"}
            ],
        },
    )
    assert r_future.status_code == 201

    storage = LocalDocumentStorage(tmp_path / "bilag")

    async def _run_sweeps() -> tuple[
        recurring_service.RecurringSweepSummary, recurring_service.RecurringSweepSummary
    ]:
        engine, sessions = _session_factory(database_url)
        try:
            one = await recurring_service.sweep_due_automated(
                sessions, lambda: storage, today=today
            )
            two = await recurring_service.sweep_due_automated(
                sessions, lambda: storage, today=today
            )
            return one, two
        finally:
            await engine.dispose()

    first, second = asyncio.run(_run_sweeps())
    assert first.drafts_created == 1
    assert first.invoices_sent == 1
    assert first.failed == 1
    assert len(captured) == 1

    # Running a second sweep the same day skips failed templates and does not duplicate sent ones.
    assert second == recurring_service.RecurringSweepSummary()

    # Failed template shows error and failure_count=1.
    templates = {
        item["id"]: item for item in client.get(f"/api/v1/companies/{cid}/faste-fakturaer").json()
    }
    assert templates[fail_id]["last_run_status"] == "feilet"
    assert templates[fail_id]["failure_count"] == 1
    assert templates[fail_id]["last_run_error"]


def test_agent_key_cannot_bypass_human_approval_for_auto_send(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    _complete_recurring_setup(client, cid)
    customer = _customer(client, cid, name="Agent Kunde AS", orgnr="915933149")

    headers = agent_header(client, cid, scopes=("read", "write", "post"))

    # Agent key CANNOT create a template directly in auto_send mode.
    blocked_create = client.post(
        f"/api/v1/companies/{cid}/faste-fakturaer",
        headers=headers,
        json={
            "party_id": customer["id"],
            "title": "Agent auto-send forsøk",
            "interval": "maanedlig",
            "next_issue_date": date.today().isoformat(),
            "automation_mode": "auto_send",
            "delivery_channel": "epost",
            "recipient_email": "a@b.no",
            "lines": [
                {"description": "X", "quantity": "1", "unit_price": "100.00", "tax_code": "3"}
            ],
        },
    )
    assert blocked_create.status_code == 422

    # Agent key CAN create a manual draft template.
    ok_create = client.post(
        f"/api/v1/companies/{cid}/faste-fakturaer",
        headers=headers,
        json={
            "party_id": customer["id"],
            "title": "Agent mal",
            "interval": "maanedlig",
            "next_issue_date": date.today().isoformat(),
            "lines": [
                {"description": "X", "quantity": "1", "unit_price": "100.00", "tax_code": "3"}
            ],
        },
    )
    assert ok_create.status_code == 201, ok_create.text
    tpl_id = ok_create.json()["id"]

    # Agent key calling PUT .../automatisering or POST .../kjor MUST be held (202 approval_pending).
    held_auto = client.put(
        f"/api/v1/companies/{cid}/faste-fakturaer/{tpl_id}/automatisering",
        headers=headers,
        json={
            "automation_mode": "auto_send",
            "delivery_channel": "epost",
            "recipient_email": "kunde@eksempel.no",
        },
    )
    assert held_auto.status_code == 202, held_auto.text
    assert held_auto.json()["code"] == "approval_pending"
    seen_auto = client.get(held_auto.headers["Location"], headers=headers).json()
    assert seen_auto["sends_out"] is True

    held_run = client.post(
        f"/api/v1/companies/{cid}/faste-fakturaer/{tpl_id}/kjor",
        headers=headers,
    )
    assert held_run.status_code == 202, held_run.text
    assert held_run.json()["code"] == "approval_pending"
    seen_run = client.get(held_run.headers["Location"], headers=headers).json()
    assert seen_run["sends_out"] is True


def test_company_email_patch_validation_and_clear(client: TestClient) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    bad = write(client, "PATCH", f"/api/v1/companies/{cid}", json={"email": "ikke-epost"})
    assert bad.status_code == 422

    saved = write(client, "PATCH", f"/api/v1/companies/{cid}", json={"email": "Post@Firma.no"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["email"] == "post@firma.no"

    cleared = write(client, "PATCH", f"/api/v1/companies/{cid}", json={"email": ""})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["email"] is None


def test_compose_email_bodies_five_styles_and_reply_to_footer() -> None:
    from html.parser import HTMLParser

    class _AttrAuditor(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.tags: list[tuple[str, dict[str, str | None]]] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            self.tags.append((tag, dict(attrs)))

    assert format_email_date(date(2027, 1, 15), language="nb") == "15. jan. 2027"
    assert format_email_date(date(2027, 1, 15), language="en") == "15 Jan 2027"
    assert format_norwegian_account("15203491244") == "1520.34.91244"

    style_markers: dict[PdfStyle, str] = {
        PdfStyle.STANDARD: "background:#f8faf9",
        PdfStyle.MODERNE: "height:4px;background:#0b7a61",
        PdfStyle.KLASSISK: "Georgia,'Times New Roman'",
        PdfStyle.MINIMALISTISK: "text-transform:uppercase",
        PdfStyle.KONTRAST: "background:#1b2e4b",
    }
    for style, marker in style_markers.items():
        text_no_reply, html_no_reply = compose_email_bodies(
            heading="Faktura 42",
            seller_name="Selger AS",
            summary_lines=[
                "Beløp: 1 250,00 kr",
                "Forfallsdato: 15. jan. 2027",
                "Kontonummer: 1520.34.91244",
                "KID: 9013260337",
            ],
            custom_message="Hei! Her er fakturaen for januar.",
            portal_url="https://myntos.no/vis-dokument/#token=abc",
            language="nb",
            reply_to=None,
            style=style,
        )
        assert marker in html_no_reply
        assert "kan ikke besvares direkte" in text_no_reply
        assert "kan ikke besvares direkte" in html_no_reply
        assert html_no_reply.index("Hei! Her er fakturaen for januar.") < html_no_reply.index(
            "1 250,00 kr"
        )

        # Ensure double-quoted style attributes never truncate on quoted font names
        # (e.g. 'Segoe UI', 'Helvetica Neue', 'Times New Roman') and numeric cells
        # always receive clean sans-serif tabular numerals.
        auditor = _AttrAuditor()
        auditor.feed(html_no_reply)
        body_attrs = next(attrs for tag, attrs in auditor.tags if tag == "body")
        body_style = body_attrs.get("style") or ""
        assert "font-family:" in body_style
        assert "sans-serif" in body_style or "serif" in body_style
        assert "color:" in body_style
        assert set(body_attrs.keys()) == {"style"}

        h1_attrs = next(attrs for tag, attrs in auditor.tags if tag == "h1")
        h1_style = h1_attrs.get("style") or ""
        assert "font-family:" in h1_style
        assert "sans-serif" in h1_style or "serif" in h1_style
        assert set(h1_attrs.keys()) == {"style"}

        cta_attrs = next(attrs for tag, attrs in auditor.tags if tag == "a")
        cta_style = cta_attrs.get("style") or ""
        assert "font-family:" in cta_style
        assert "sans-serif" in cta_style or "serif" in cta_style
        assert set(cta_attrs.keys()) == {"href", "style"}

        value_cells = [
            attrs.get("style") or ""
            for tag, attrs in auditor.tags
            if tag == "td" and attrs.get("align") == "right"
        ]
        assert len(value_cells) == 4
        for cell_style in value_cells:
            assert "sans-serif" in cell_style
            assert "lining-nums tabular-nums" in cell_style

        text_with_reply, html_with_reply = compose_email_bodies(
            heading="Invoice 42",
            seller_name="Selger AS",
            summary_lines=["Amount: 1 250.00 NOK", "Due date: 15 Jan 2027"],
            custom_message=None,
            portal_url="https://myntos.no/vis-dokument/#token=abc",
            language="en",
            reply_to="hello@selger.no",
            style=style,
        )
        assert marker in html_with_reply
        assert "cannot be replied to directly" not in text_with_reply
        assert "Reply directly to this email." in html_with_reply


def test_recurring_preview_reply_to_warning_and_html_design_switch(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_fake_eea_smtp(monkeypatch)
    company = make_company(
        client, register(client)["memberships"][0]["organization_id"], first_financial_year=2026
    )
    cid = company["id"]
    customer = _customer(client, cid, name="Design Kunde AS", orgnr="915933149")

    base_payload: dict[str, Any] = {
        "party_id": customer["id"],
        "title": "Designavtale",
        "interval": "maanedlig",
        "next_issue_date": "2026-12-01",
        "payment_terms_days": 14,
        "language": "nb",
        "pdf_style": "moderne",
        "automation_mode": "auto_send",
        "delivery_channel": "epost",
        "recipient_email": "kunde@design.no",
        "lines": [
            {
                "description": "Driftsavtale {periode}",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
            }
        ],
    }

    # Without company.email, preview warns about missing Reply-To and adds no-reply footer.
    first = write(
        client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis", json=base_payload
    )
    assert first.status_code == 200, first.text
    d1 = first.json()["delivery"]
    assert d1["reply_to"] is None
    assert any("Svar til" in w for w in d1["warnings"])
    assert d1["email_html_body"] is not None
    assert "height:4px;background:#0b7a61" in d1["email_html_body"]
    assert "kan ikke besvares direkte" in d1["email_html_body"]
    assert "15. des. 2026" in d1["email_html_body"]

    # After saving company.email and switching style to kontrast, warning clears and design updates.
    patched = write(client, "PATCH", f"/api/v1/companies/{cid}", json={"email": "post@selger.no"})
    assert patched.status_code == 200, patched.text

    second = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis",
        json={**base_payload, "pdf_style": "kontrast"},
    )
    assert second.status_code == 200, second.text
    d2 = second.json()["delivery"]
    assert d2["reply_to"] == "post@selger.no"
    assert not any("Svar til" in w for w in d2["warnings"])
    assert "background:#1b2e4b" in (d2["email_html_body"] or "")
    assert "Svar direkte på denne e-posten." in (d2["email_html_body"] or "")


def test_bcc_email_preview_execute_portal_and_wire_privacy(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json as _json
    import smtplib

    import httpx

    captured = _configure_fake_eea_smtp(monkeypatch)
    company = signed_in_company(client)
    verify_latest_email(client)
    cid = company["id"]
    _complete_recurring_setup(client, cid)
    customer = _customer(client, cid, name="BCC Kunde AS", orgnr=None)

    base_payload: dict[str, Any] = {
        "party_id": customer["id"],
        "title": "Månedlig avtale med blindkopi",
        "interval": "maanedlig",
        "next_issue_date": date.today().isoformat(),
        "payment_terms_days": 14,
        "buyer_is_business": False,
        "automation_mode": "auto_send",
        "delivery_channel": "epost",
        "recipient_email": "kunde@mottaker.no",
        "bcc_email": "kopi@selger.no",
        "lines": [
            {
                "description": "Fast tjeneste {periode}",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
            }
        ],
    }

    # Invalid BCC email rejected cleanly with 422.
    bad_preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis",
        json={**base_payload, "bcc_email": "ugyldig-epost"},
    )
    assert bad_preview.status_code == 422

    # Valid BCC appears in preview delivery & summary.
    preview_resp = write(
        client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis", json=base_payload
    )
    assert preview_resp.status_code == 200, preview_resp.text
    preview_delivery = preview_resp.json()["delivery"]
    assert preview_delivery["bcc_email"] == "kopi@selger.no"
    assert "blindkopi til kopi@selger.no" in preview_delivery["summary"]

    # Create, update, and execute recurring template with BCC.
    created = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer", json=base_payload)
    assert created.status_code == 201, created.text
    tpl = created.json()
    assert tpl["bcc_email"] == "kopi@selger.no"

    run_resp = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/{tpl['id']}/kjor")
    assert run_resp.status_code == 201, run_resp.text
    run_body = run_resp.json()
    assert "blindkopi til kopi@selger.no" in (run_body["run"]["delivery_summary"] or "")
    assert len(captured) == 1
    sent_msg = captured[0]
    assert str(sent_msg["To"]) == "kunde@mottaker.no"
    assert str(sent_msg["Bcc"]) == "kopi@selger.no"

    # Verify smtplib.SMTP.send_message sends envelope to BOTH addresses while
    # stripping the Bcc header from wire bytes so the customer never sees it.
    wire_calls: list[tuple[str, list[str], bytes]] = []

    class _FakeSmtp(smtplib.SMTP):
        def __init__(self) -> None:
            pass

        def ehlo_or_helo_if_needed(self) -> None:
            pass

        def has_extn(self, opt: str) -> bool:
            return opt.lower() == "smtputf8"

        def sendmail(  # type: ignore[override]
            self,
            from_addr: str,
            to_addrs: str | list[str],
            msg: bytes | str,
            mail_options: tuple[str, ...] = (),
            rcpt_options: tuple[str, ...] = (),
        ) -> dict[str, tuple[int, bytes]]:
            wire_calls.append(
                (
                    from_addr,
                    [to_addrs] if isinstance(to_addrs, str) else list(to_addrs),
                    msg if isinstance(msg, bytes) else msg.encode("utf-8"),
                )
            )
            return {}

    _FakeSmtp().send_message(sent_msg)
    assert len(wire_calls) == 1
    _, envelope_rcpts, wire_bytes = wire_calls[0]
    assert envelope_rcpts == ["kunde@mottaker.no", "kopi@selger.no"]
    assert b"kopi@selger.no" not in wire_bytes
    assert b"\nBcc:" not in wire_bytes and not wire_bytes.startswith(b"Bcc:")

    # Deduplicates BCC when identical to recipient email.
    dedup_msg = doc_mail.build_document_mime_message(
        sender_email="faktura@post.myntos.no",
        sender_name="Selger AS",
        recipient_email="kunde@mottaker.no",
        bcc_email="KUNDE@mottaker.no",
        subject="Faktura 1",
        text_body="Hei",
    )
    assert dedup_msg["Bcc"] is None

    # HTTP relay transport strips Bcc from mime_message and passes top-level bcc list.
    http_payloads: list[dict[str, Any]] = []

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        http_payloads.append(_json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(
        doc_mail,
        "_http_client",
        lambda _timeout: httpx.AsyncClient(transport=httpx.MockTransport(_mock_handler)),
    )
    http_settings = doc_mail.EeaDocMailSettings(
        eea_doc_mail_http_url="https://relay.example.eu/send",
        eea_doc_mail_http_api_key="tok",
        eea_doc_mail_http_from="faktura@post.myntos.no",
    )
    asyncio.run(
        doc_mail._deliver_http(
            message=sent_msg,
            sender_email="faktura@post.myntos.no",
            recipient_email="kunde@mottaker.no",
            bcc_email="kopi@selger.no",
            subject="Faktura",
            text_body="Hei",
            html_body="<p>Hei</p>",
            attachments=(),
            settings=http_settings,
        )
    )
    assert len(http_payloads) == 1
    assert http_payloads[0]["bcc"] == ["kopi@selger.no"]
    assert "kopi@selger.no" not in str(http_payloads[0]["mime_message"])

    # Manual portal send endpoint also accepts optional bcc_email.
    doc_id = run_body["document"]["id"]
    manual_send = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": doc_id,
            "recipient_email": "kunde@mottaker.no",
            "bcc_email": "arkiv@selger.no",
        },
    )
    assert manual_send.status_code == 201, manual_send.text
    assert len(captured) == 2
    assert str(captured[1]["Bcc"]) == "arkiv@selger.no"

    # PATCH can clear bcc_email back to None.
    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faste-fakturaer/{tpl['id']}",
        json={"bcc_email": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["bcc_email"] is None


def test_recurring_inherits_company_default_bcc_and_allows_template_override(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = make_company(
        client, register(client)["memberships"][0]["organization_id"], first_financial_year=2026
    )
    verify_latest_email(client)
    cid = company["id"]
    buyer = _customer(client, cid, name="Default BCC Kunde AS", orgnr=None)
    captured = _configure_fake_eea_smtp(monkeypatch)
    monkeypatch.setattr(ademico, "is_configured", lambda: False)

    # Configure company-level reply-to and default BCC via PATCH /companies/{id}.
    cfg = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}",
        json={
            "email": "faktura@selger.no",
            "invoice_bcc_email": "regnskap@selger.no",
            "recurring_default_channel": "epost",
            "complete_recurring_setup": True,
        },
    )
    assert cfg.status_code == 200, cfg.text
    assert cfg.json()["recurring_setup_completed"] is True

    base_payload: dict[str, Any] = {
        "title": "Standard BCC-mal",
        "party_id": buyer["id"],
        "interval": "maanedlig",
        "next_issue_date": "2026-12-01",
        "automation_mode": "auto_send",
        "delivery_channel": "epost",
        "recipient_email": "kunde@mottaker.no",
        "lines": [
            {
                "description": "Driftsavtale {periode}",
                "quantity": "1",
                "unit_price": "1500.00",
                "tax_code": "3",
            }
        ],
    }

    # Preview without template bcc_email inherits company.invoice_bcc_email.
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis",
        json=base_payload,
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["delivery"]["bcc_email"] == "regnskap@selger.no"
    assert "regnskap@selger.no" in prev.json()["delivery"]["summary"]

    # Create & execute without template bcc_email -> sends BCC to company default.
    created = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer", json=base_payload)
    assert created.status_code == 201, created.text
    tpl_id = created.json()["id"]
    assert created.json()["bcc_email"] is None

    run = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer/{tpl_id}/kjor",
        json={},
    )
    assert run.status_code == 201, run.text
    assert len(captured) == 1
    assert str(captured[0]["Bcc"]) == "regnskap@selger.no"

    # Per-template override takes precedence over company default.
    override_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis",
        json={**base_payload, "bcc_email": "spesial@selger.no"},
    )
    assert override_prev.status_code == 200, override_prev.text
    assert override_prev.json()["delivery"]["bcc_email"] == "spesial@selger.no"


def test_manual_run_on_future_auto_send_creates_draft_and_preserves_schedule(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Item 6: 'Run now' on a future-dated auto_send recurring invoice creates an
    editable draft dated today instead of posting a future-dated invoice."""
    from myntos.domain.faktura.payments import today_in_norway

    captured = _configure_fake_eea_smtp(monkeypatch)
    company = signed_in_company(client)
    verify_latest_email(client)
    cid = company["id"]
    _complete_recurring_setup(client, cid, channel="epost")
    customer = _customer(client, cid, name="Fremtid Kunde AS", orgnr=None)

    today = today_in_norway()
    future_date = today + timedelta(days=20)
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Fremtidig abonnement",
            "interval": "maanedlig",
            "next_issue_date": future_date.isoformat(),
            "payment_terms_days": 14,
            "buyer_is_business": False,
            "automation_mode": "auto_send",
            "delivery_channel": "epost",
            "recipient_email": "fremtid@kunde.no",
            "lines": [
                {
                    "description": "Abonnement {periode}",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    tpl = created.json()

    run_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer/{tpl['id']}/kjor",
    )
    assert run_resp.status_code == 201, run_resp.text
    body = run_resp.json()
    assert body["document"]["status"] == "utkast"
    assert body["document"]["document_number"] is None
    assert body["document"]["issue_date"] == today.isoformat()
    assert body["run"]["status"] == "utkast"
    assert "frem i tid" in (body["run"]["delivery_summary"] or "")
    assert body["template"]["next_issue_date"] == future_date.isoformat()
    assert captured == []


def test_recurring_patch_preserves_anchor_day_31_and_defaults_party_email(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Items S1, 4 & S3: unchanged Feb 28 keeps anchor_day=31, Party.email defaults
    recipient_email, and preview blockers never leak installation internals."""
    company = signed_in_company(client)
    cid = company["id"]
    _complete_recurring_setup(client, cid, channel="epost")

    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Ankerdag Kunde AS",
            "orgnr": "915933149",
            "email": "abo@ankerdag.no",
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
        },
    ).json()

    # Omit recipient_email -> defaults from Party.email.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": party["id"],
            "title": "Månedlig 31.",
            "interval": "maanedlig",
            "next_issue_date": "2026-01-31",
            "payment_terms_days": 14,
            "automation_mode": "auto_utkast",
            "delivery_channel": "epost",
            "lines": [
                {
                    "description": "Leie {periode}",
                    "quantity": "1",
                    "unit_price": "2000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    tpl = created.json()
    assert tpl["recipient_email"] == "abo@ankerdag.no"

    # Generate Jan -> next_issue_date advances to 2026-02-28 (anchor_day remains 31).
    gen1 = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/{tpl['id']}/generer")
    assert gen1.status_code == 201, gen1.text
    assert gen1.json()["template"]["next_issue_date"] == "2026-02-28"

    # PATCH saving the unchanged 2026-02-28 date alongside another edit preserves anchor_day=31.
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faste-fakturaer/{tpl['id']}",
        json={"title": "Månedlig 31. oppdatert", "next_issue_date": "2026-02-28"},
    )
    assert patched.status_code == 200, patched.text

    gen2 = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/{tpl['id']}/generer")
    assert gen2.status_code == 201, gen2.text
    assert gen2.json()["template"]["next_issue_date"] == "2026-03-31"

    # Item S3: preview blockers when mail is unconfigured never mention installation/env vars.
    monkeypatch.delenv("EEA_DOC_MAIL_SMTP_HOST", raising=False)
    monkeypatch.delenv("EEA_DOC_MAIL_HTTP_URL", raising=False)
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis",
        json={
            "party_id": party["id"],
            "title": "Test S3",
            "interval": "maanedlig",
            "next_issue_date": "2026-04-01",
            "automation_mode": "auto_send",
            "delivery_channel": "epost",
            "recipient_email": "abo@ankerdag.no",
            "lines": [
                {
                    "description": "Tjeneste",
                    "quantity": "1",
                    "unit_price": "100.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert prev.status_code == 200, prev.text
    blockers_text = " ".join(prev.json()["delivery"]["blockers"])
    assert "installasjonen" not in blockers_text
    assert "EEA_DOC_MAIL" not in blockers_text
    assert ".env" not in blockers_text
