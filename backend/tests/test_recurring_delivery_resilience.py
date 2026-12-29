"""Resilience, Phase-2 isolation, logging, and E2E email tests for recurring invoice delivery.

Split from :mod:`tests.test_doc_mail_and_delivery` to keep both test modules focused
and comfortably below the per-file size cap.
"""

from __future__ import annotations

import logging
import smtplib
from datetime import date
from decimal import Decimal
from email.message import EmailMessage
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.core.doc_mail import EeaDocMailSettings
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura.logo import EmailLogoLayout
from myntos.domain.faktura.models import (
    PdfStyle,
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    RecurringInvoice,
    RecurringInvoiceRun,
    RecurringRunStatus,
    RecurringRunTrigger,
)
from myntos.domain.faktura.portal_email import email_logo_content_id
from myntos.domain.faktura.portal_models import DocumentEmailLog, DocumentEmailStatus
from myntos.domain.faktura.recurring import runner as recurring_runner
from myntos.domain.faktura.service import LineInput
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.models import Company, Party, PartyType
from myntos.domain.ledger.service import financial_years as fy_service
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.models import PeppolRegistration
from myntos.integrations import ademico, peppol_smp
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write
from tests.test_cashflow_api import create_company
from tests.test_doc_mail_and_delivery import _FakeSmtpClient, _make_png, _sessions_of


async def _seed_company_and_customer(
    db: AsyncSession,
    *,
    company_id: int,
    customer_name: str,
    customer_orgnr: str,
    company_email: str | None = "post@lindemantechnologies.no",
    company_bcc: str | None = "arkiv@lindemantechnologies.no",
    company_peppol_verified: bool = False,
) -> tuple[Company, Party]:
    company = await db.scalar(select(Company).where(Company.id == company_id))
    assert company is not None
    company.email = company_email
    company.invoice_bcc_email = company_bcc
    company.recurring_setup_completed_at = utc_now()
    company.address_line = "Storgata 1"
    company.postal_code = "0155"
    company.city = "Oslo"
    await fy_service.ensure_financial_year(db, company, 2027)
    party = await party_service.create_party(
        db,
        company=company,
        party_type=PartyType.KUNDE,
        name=customer_name,
        orgnr=customer_orgnr,
        address_line="Bergshaven 13",
        postal_code="4790",
        city="Lillesand",
    )
    if company_peppol_verified and company.orgnr:
        db.add(
            PeppolRegistration(
                company_id=company.id,
                remote_company_id=f"le-{company.id}",
                orgnr=company.orgnr,
                verified_at=utc_now(),
            )
        )
    await db.flush()
    return company, party


async def test_recurring_auto_send_phase2_smtp_failure_preserves_detail_and_never_duplicates(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An SMTP 535 failure after Phase-1 commit records exact reason on run & template."""
    reg = register(client, email="phase2-smtp-fail@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, name="Phase2 Fail AS")["id"]
    bank = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={"account": "1520.34.91244", "label": "Driftskonto"},
    )
    assert bank.status_code == 201, bank.text

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.tem.scw.cloud")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_USERNAME", "bad-user")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PASSWORD", "bad-pass")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@post.myntos.no")
    monkeypatch.setattr(
        smtplib,
        "SMTP",
        lambda host, port, timeout=15.0: _FakeSmtpClient(
            host,
            port,
            timeout=timeout,
            fail_at="auth",
            fail_exc=smtplib.SMTPAuthenticationError(535, b"5.7.8 Invalid credentials"),
        ),
    )

    sessions = _sessions_of(client)
    storage = LocalDocumentStorage(tmp_path / "phase2_storage")

    async with sessions() as db:
        company, party = await _seed_company_and_customer(
            db, company_id=company_id, customer_name="SØRVINDU AS", customer_orgnr="995856751"
        )
        tpl = await recurring_service.create_recurring(
            db,
            company=company,
            party_id=party.id,
            title="Kvartalsvis drift",
            interval=RecurringInterval.KVARTALSVIS,
            next_issue_date=date(2027, 1, 1),
            lines=[
                LineInput(
                    description="Hosting {kvartal}",
                    quantity=Decimal("3"),
                    unit_code="MON",
                    unit_price=Decimal("159.00"),
                    tax_code="3",
                )
            ],
            automation_mode=RecurringAutomationMode.AUTO_SEND,
            delivery_channel=RecurringDeliveryChannel.EPOST,
            recipient_email="kunde@sorvindu.no",
        )
        tpl_id = tpl.id
        await db.commit()

    with caplog.at_level(logging.WARNING):
        summary = await recurring_runner.sweep_due_automated(
            sessions, lambda: storage, today=date(2027, 1, 1)
        )

    assert summary.failed == 1
    assert summary.invoices_sent == 0

    async with sessions() as db:
        runs = list(
            await db.scalars(
                select(RecurringInvoiceRun).where(
                    RecurringInvoiceRun.recurring_invoice_id == tpl_id
                )
            )
        )
        assert len(runs) == 1
        assert runs[0].status == RecurringRunStatus.FEILET.value
        assert runs[0].sales_document_id is not None
        assert "SMTP 535 authentication failed" in (runs[0].error_message or "")

        email_logs = list(
            await db.scalars(
                select(DocumentEmailLog).where(DocumentEmailLog.company_id == company_id)
            )
        )
        assert len(email_logs) == 1
        assert email_logs[0].status is DocumentEmailStatus.FEILET
        assert email_logs[0].error_message == "SMTP 535 authentication failed"

    # Re-running the sweep on the same day must NOT issue a duplicate invoice!
    second = await recurring_runner.sweep_due_automated(
        sessions, lambda: storage, today=date(2027, 1, 1)
    )
    assert second.invoices_sent == 0
    assert second.failed == 0

    runner_warns = [
        r.getMessage()
        for r in caplog.records
        if r.name == "myntos.domain.faktura.recurring.runner" and r.levelno == logging.WARNING
    ]
    assert any("email_log_id=" in m and f"template_id={tpl_id}" in m for m in runner_warns)


async def test_phase2_unexpected_exception_in_one_channel_never_blocks_the_other_channel(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """In ehf_og_epost mode, an unexpected crash in EHF still sends Email (delvis_sendt)."""
    reg = register(client, email="phase2-dual-channel@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, name="Dual Channel AS")["id"]
    bank = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={"account": "1520.34.91244", "label": "Driftskonto"},
    )
    assert bank.status_code == 201, bank.text

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.tem.scw.cloud")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@post.myntos.no")
    captured: list[EmailMessage] = []

    def _capture_smtp(msg: EmailMessage, _s: EeaDocMailSettings) -> None:
        captured.append(msg)

    monkeypatch.setattr(doc_mail, "_deliver_smtp", _capture_smtp)
    monkeypatch.setattr(ademico, "is_configured", lambda: True)

    async def _smp_yes(*_args: object, **_kwargs: object) -> bool:
        return True

    async def _ehf_unexpected_boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("unexpected XML serialization fault")

    monkeypatch.setattr(peppol_smp, "can_receive", _smp_yes)
    monkeypatch.setattr(peppol_service, "prepare_send", _ehf_unexpected_boom)

    sessions = _sessions_of(client)
    storage = LocalDocumentStorage(tmp_path / "dual_storage")

    async with sessions() as db:
        company, party = await _seed_company_and_customer(
            db,
            company_id=company_id,
            customer_name="SØRVINDU AS",
            customer_orgnr="995856751",
            company_peppol_verified=True,
        )
        tpl = await recurring_service.create_recurring(
            db,
            company=company,
            party_id=party.id,
            title="Dual levering",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=date(2027, 2, 1),
            lines=[
                LineInput(
                    description="Driftsavtale {måned} {år}",
                    quantity=Decimal("1"),
                    unit_code="MON",
                    unit_price=Decimal("2500.00"),
                    tax_code="3",
                )
            ],
            automation_mode=RecurringAutomationMode.AUTO_SEND,
            delivery_channel=RecurringDeliveryChannel.EHF_OG_EPOST,
            recipient_email="kunde@sorvindu.no",
        )
        tpl_id = tpl.id
        await db.commit()

    with caplog.at_level(logging.ERROR, logger="myntos.domain.faktura.recurring.runner"):
        summary = await recurring_runner.sweep_due_automated(
            sessions, lambda: storage, today=date(2027, 2, 1)
        )

    assert summary.invoices_sent == 1
    assert summary.failed == 0
    assert len(captured) == 1

    async with sessions() as db:
        runs = list(
            await db.scalars(
                select(RecurringInvoiceRun).where(
                    RecurringInvoiceRun.recurring_invoice_id == tpl_id
                )
            )
        )
        assert len(runs) == 1
        assert runs[0].status == RecurringRunStatus.DELVIS_SENDT.value
        assert "E-post (kunde@sorvindu.no" in (runs[0].delivery_summary or "")
        assert "uventet årsak" in (runs[0].error_message or "")

    assert any(
        "Unexpected error sending recurring invoice EHF" in r.getMessage()
        and r.exc_info is not None
        for r in caplog.records
    )


async def test_sweep_isolates_failing_company_and_delivers_full_branded_invoice_email(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    """One company failing preconditions never blocks another company's full automatic email."""
    reg = register(client, email="sweep-isolation@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    broken_cid = create_company(client, org_id, orgnr="910000004", name="No Bank AS")["id"]
    healthy_cid = create_company(client, org_id, orgnr="910000012", name="Lindeman Tech Test AS")[
        "id"
    ]
    broken_bank = write(
        client,
        "POST",
        f"/api/v1/companies/{broken_cid}/bankkontoer",
        json={"account": "1520.34.91244", "label": "Midlertidig"},
    )
    assert broken_bank.status_code == 201, broken_bank.text
    broken_bank_id = broken_bank.json()["id"]
    bank = write(
        client,
        "POST",
        f"/api/v1/companies/{healthy_cid}/bankkontoer",
        json={"account": "1520.34.91244", "label": "Driftskonto"},
    )
    assert bank.status_code == 201, bank.text

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.tem.scw.cloud")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@post.myntos.no")
    captured: list[EmailMessage] = []

    def _capture_smtp(msg: EmailMessage, _s: EeaDocMailSettings) -> None:
        captured.append(msg)

    monkeypatch.setattr(doc_mail, "_deliver_smtp", _capture_smtp)

    sessions = _sessions_of(client)
    storage = LocalDocumentStorage(tmp_path / "iso_storage")

    async with sessions() as db:
        # Company A has NO bank account -> issuing fails on § 5-1 compliance!
        broken_co, broken_party = await _seed_company_and_customer(
            db, company_id=broken_cid, customer_name="Kunde A AS", customer_orgnr="915933149"
        )
        broken_tpl = await recurring_service.create_recurring(
            db,
            company=broken_co,
            party_id=broken_party.id,
            title="Skal feile",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=date(2027, 1, 1),
            lines=[
                LineInput(
                    description="Drift",
                    quantity=Decimal("1"),
                    unit_code="EA",
                    unit_price=Decimal("1000.00"),
                    tax_code="3",
                )
            ],
            automation_mode=RecurringAutomationMode.AUTO_SEND,
            delivery_channel=RecurringDeliveryChannel.EPOST,
            recipient_email="a@sorvindu.no",
        )

        # Company B has logo, bank account, BCC, custom subject/message with placeholders.
        healthy_co, healthy_party = await _seed_company_and_customer(
            db,
            company_id=healthy_cid,
            customer_name="SØRVINDU AS",
            customer_orgnr="995856751",
            company_email="post@lindemantechnologies.no",
            company_bcc="bss@lindemantechnologies.no",
        )
        await logo_service.upload_logo(db, storage, company=healthy_co, content=_make_png())
        healthy_co.email_logo_layout = EmailLogoLayout.SIDE_BY_SIDE
        await recurring_service.create_recurring(
            db,
            company=healthy_co,
            party_id=healthy_party.id,
            title="Kvartalsvis Hosting og SEO",
            interval=RecurringInterval.KVARTALSVIS,
            next_issue_date=date(2027, 1, 1),
            payment_terms_days=14,
            pdf_style=PdfStyle.STANDARD,
            lines=[
                LineInput(
                    description="Hosting/Drift ({kvartal})",
                    quantity=Decimal("3"),
                    unit_code="MON",
                    unit_price=Decimal("159.00"),
                    tax_code="3",
                ),
                LineInput(
                    description="Løpende SEO ({kvartal})",
                    quantity=Decimal("3"),
                    unit_code="MON",
                    unit_price=Decimal("900.00"),
                    tax_code="3",
                ),
                LineInput(
                    description="GEO Løpende vedlikehold ({kvartal})",
                    quantity=Decimal("3"),
                    unit_code="MON",
                    unit_price=Decimal("1500.00"),
                    tax_code="3",
                ),
            ],
            automation_mode=RecurringAutomationMode.AUTO_SEND,
            delivery_channel=RecurringDeliveryChannel.EPOST,
            recipient_email="roger@sorvindu.no",
            email_subject="Faktura for {periode} fra Lindeman Tech Test AS",
            email_message="Vedlagt ligger faktura for {periode}. Forfall er {forfall}.",
        )
        broken_tpl_id = broken_tpl.id
        await db.commit()

    # Remove Company A's bank account after template creation so issuing fails on § 5-1 compliance!
    rm_bank = write(
        client,
        "DELETE",
        f"/api/v1/companies/{broken_cid}/bankkontoer/{broken_bank_id}",
    )
    assert rm_bank.status_code == 200, rm_bank.text

    summary = await recurring_runner.sweep_due_automated(
        sessions, lambda: storage, today=date(2027, 1, 1)
    )
    assert summary.failed == 1
    assert summary.invoices_sent == 1
    assert len(captured) == 1

    sent_msg = captured[0]
    assert str(sent_msg["To"]) == "roger@sorvindu.no"
    assert str(sent_msg["Bcc"]) == "bss@lindemantechnologies.no"
    assert str(sent_msg["Reply-To"]) == "post@lindemantechnologies.no"
    assert "Q1 2027" in str(sent_msg["Subject"])

    html_part = next(p for p in sent_msg.walk() if p.get_content_type() == "text/html")
    html_text = html_part.get_content()
    assert "9 596,25 kr" in html_text
    assert "1520.34.91244" in html_text
    assert f'src="cid:{email_logo_content_id()}"' in html_text
    assert "Q1 2027" in html_text

    # Both the inline JPEG logo and the rendered invoice PDF must be attached.
    pdf_parts = [p for p in sent_msg.walk() if p.get_content_type() == "application/pdf"]
    assert len(pdf_parts) == 1
    pdf_payload = pdf_parts[0].get_payload(decode=True)
    assert isinstance(pdf_payload, bytes) and pdf_payload.startswith(b"%PDF-")
    img_parts = [p for p in sent_msg.walk() if p.get_content_maintype() == "image"]
    assert len(img_parts) == 1
    assert img_parts[0].get("Content-ID") == f"<{email_logo_content_id()}>"

    # Broken template records daily backoff so a second sweep today skips it cleanly.
    async with sessions() as db:
        reloaded = await db.scalar(
            select(RecurringInvoice).where(RecurringInvoice.id == broken_tpl_id)
        )
        assert reloaded is not None
        assert reloaded.last_attempt_on == date(2027, 1, 1)
        assert reloaded.failure_count == 1
    second = await recurring_runner.sweep_due_automated(
        sessions, lambda: storage, today=date(2027, 1, 1)
    )
    assert second == recurring_runner.RecurringSweepSummary()


async def test_sweep_records_clean_domain_error_when_eea_mail_unconfigured(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    """Missing EEA mail env produces a clear domain error, never generic 'Uventet feil'."""
    reg = register(client, email="sweep-unconf-mail@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, name="Unconf Sweep AS")["id"]
    bank = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={"account": "1520.34.91244", "label": "Driftskonto"},
    )
    assert bank.status_code == 201, bank.text

    monkeypatch.delenv("EEA_DOC_MAIL_SMTP_HOST", raising=False)
    monkeypatch.delenv("EEA_DOC_MAIL_HTTP_URL", raising=False)

    sessions = _sessions_of(client)
    storage = LocalDocumentStorage(tmp_path / "unconf_storage")

    async with sessions() as db:
        company, party = await _seed_company_and_customer(
            db, company_id=company_id, customer_name="Kunde AS", customer_orgnr="995856751"
        )
        tpl = await recurring_service.create_recurring(
            db,
            company=company,
            party_id=party.id,
            title="E-post uten konfig",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=date(2027, 1, 1),
            lines=[
                LineInput(
                    description="Drift",
                    quantity=Decimal("1"),
                    unit_code="EA",
                    unit_price=Decimal("500.00"),
                    tax_code="3",
                )
            ],
            automation_mode=RecurringAutomationMode.AUTO_SEND,
            delivery_channel=RecurringDeliveryChannel.EPOST,
            recipient_email="kunde@sorvindu.no",
        )
        tpl_id = tpl.id
        await db.commit()

    summary = await recurring_runner.sweep_due_automated(
        sessions, lambda: storage, today=date(2027, 1, 1)
    )
    assert summary.failed == 1

    async with sessions() as db:
        runs = list(
            await db.scalars(
                select(RecurringInvoiceRun).where(
                    RecurringInvoiceRun.recurring_invoice_id == tpl_id
                )
            )
        )
        assert len(runs) == 1
        assert runs[0].status == RecurringRunStatus.FEILET.value
        err = runs[0].error_message or ""
        assert "E-postutsending av dokumenter er midlertidig utilgjengelig" in err
        assert "installasjonen" not in err
        assert "EEA_DOC_MAIL" not in err
        assert ".env" not in err
        assert "Uventet feil" not in err


async def test_phase2_unexpected_email_exception_still_updates_run_and_logs(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An unexpected storage/runtime crash in Phase-2 email updates run to feilet cleanly."""
    reg = register(client, email="phase2-unexpected-email@example.no")
    org_id = reg["memberships"][0]["organization_id"]
    company_id = create_company(client, org_id, name="Email Crash AS")["id"]
    bank = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={"account": "1520.34.91244", "label": "Driftskonto"},
    )
    assert bank.status_code == 201, bank.text

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.tem.scw.cloud")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@post.myntos.no")

    async def _email_boom(*_args: object, **_kwargs: object) -> None:
        raise OSError("temporary R2 object storage outage")

    monkeypatch.setattr(portal_service, "send_company_document_email", _email_boom)

    sessions = _sessions_of(client)
    storage = LocalDocumentStorage(tmp_path / "crash_storage")

    async with sessions() as db:
        company, party = await _seed_company_and_customer(
            db, company_id=company_id, customer_name="Kunde AS", customer_orgnr="995856751"
        )
        tpl = await recurring_service.create_recurring(
            db,
            company=company,
            party_id=party.id,
            title="Lagring krasjer",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=date(2027, 3, 1),
            lines=[
                LineInput(
                    description="Drift",
                    quantity=Decimal("1"),
                    unit_code="EA",
                    unit_price=Decimal("500.00"),
                    tax_code="3",
                )
            ],
            automation_mode=RecurringAutomationMode.AUTO_SEND,
            delivery_channel=RecurringDeliveryChannel.EPOST,
            recipient_email="kunde@sorvindu.no",
        )
        tpl_id = tpl.id
        await db.commit()

    with caplog.at_level(logging.ERROR, logger="myntos.domain.faktura.recurring.runner"):
        result = None
        async with sessions() as db:
            co = await db.scalar(select(Company).where(Company.id == company_id))
            assert co is not None
            result = await recurring_runner.execute_template(
                db,
                storage,
                company=co,
                recurring_id=tpl_id,
                trigger=RecurringRunTrigger.AUTOMATISK,
                commit_before_delivery=True,
            )

    assert result is not None
    assert result.run.status == RecurringRunStatus.FEILET.value
    assert "uventet årsak" in (result.run.error_message or "")
    assert any(
        "Unexpected error sending recurring invoice email" in r.getMessage()
        and r.exc_info is not None
        for r in caplog.records
    )
