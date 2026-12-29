"""Pass-5 audit regression tests for be-faktura-portal-recurring.

Covers:
- Avoiding 500 PostingError in write_off_invoice when partial credit notes leave
  a 1-øre VAT rounding residual with rem_net == 0.00 and rem_vat == 0.01
- Excluding reversed reminder vouchers from InkassoCase.reminders and normalizing
  foreign bank accounts (UTENLANDSK_BANK) to IBAN in InkassoExportBundle.creditor_bank_account
- Preserving formatted IBAN and BIC/SWIFT (and omitting raw IBAN under Kontonummer/
  Account number) for foreign bank accounts on NOK invoices across invoice emails,
  reminder emails, recurring email previews, and reminder PDFs
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import selectinload

from myntos.core import doc_mail
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import portal_delivery, portal_email, reminders_pdf
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    ReminderKind,
    SalesDocument,
)
from myntos.domain.faktura.portal_models import DocumentEmailKind, DocumentEmailStatus
from myntos.domain.faktura.recurring import preview as recurring_preview
from myntos.domain.faktura.service import LineInput
from myntos.domain.ledger.company_submodels import BankAccountKind, CompanyBankAccount
from myntos.domain.ledger.models import Company
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import write
from tests.test_faktura_api import create_draft, issue, signed_in_company

TODAY = payment_service.today_in_norway()


def _session_factory(database_url: str) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _run_in_db(database_url: str, fn: Any) -> Any:
    async def _runner() -> Any:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                result = await fn(db)
                await db.commit()
                return result
        finally:
            await engine.dispose()

    return asyncio.run(_runner())


def _create_issued_invoice(
    client: TestClient,
    company_id: int,
    **overrides: Any,
) -> dict[str, Any]:
    draft = create_draft(client, company_id, **overrides)
    resp = issue(client, company_id, draft["id"])
    assert resp.status_code == 201, resp.text
    result: dict[str, Any] = resp.json()
    return result


# --- 1. Write-off 1-øre VAT rounding residual after partial credit notes ----------------


def test_write_off_handles_zero_net_vat_rounding_residual_after_partial_credit_notes(
    client: TestClient,
) -> None:
    """Writing off an invoice with rem_net == 0.00 and rem_vat == 0.01 must not 500."""
    company = signed_in_company(client)
    cid = company["id"]

    # Case A: single 25% VAT line: net 10.02, VAT 2.505 -> 2.51, gross 12.53.
    # Two partial credit notes of net 5.01 each credit VAT 1.2525 -> 1.25 each (gross 6.26),
    # totaling net 10.02 / VAT 2.50 / gross 12.52 -> leaves rem_net=0.00, rem_vat=0.01!
    inv = _create_issued_invoice(
        client,
        cid,
        lines=[
            {
                "description": "Avrundingstest",
                "quantity": "1",
                "unit_price": "10.02",
                "tax_code": "3",
            }
        ],
    )
    for idx in range(2):
        cn = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
            json={
                "lines": [
                    {
                        "description": f"Delkredit {idx + 1}",
                        "quantity": "1",
                        "unit_price": "5.01",
                        "tax_code": "3",
                    }
                ]
            },
        )
        assert cn.status_code == 201, cn.text

    wo = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/tapsfor",
        json={"written_off_on": TODAY.isoformat(), "reclaim_vat": True},
    )
    assert wo.status_code == 201, wo.text
    body = wo.json()
    assert Decimal(body["gross_written_off"]) == Decimal("0.01")
    assert Decimal(body["net_loss"]) == Decimal("0.01")
    assert Decimal(body["vat_reclaimed"]) == Decimal("0.00")
    assert body["vat_lines"] == []
    assert body["payment_state"] == "tapsfort"

    # Case B: mixed 25% VAT (10.02 -> 12.53) + 0% exempt (100.00), same two partial credit notes
    # leaving rem_net=0.00, rem_vat=0.01 on the 25% bucket plus 100.00 exempt -> 100.01 total.
    inv_mixed = _create_issued_invoice(
        client,
        cid,
        lines=[
            {
                "description": "Mva-pliktig del",
                "quantity": "1",
                "unit_price": "10.02",
                "tax_code": "3",
            },
            {
                "description": "Mva-unntatt del",
                "quantity": "1",
                "unit_price": "100.00",
                "tax_code": "6",
            },
        ],
    )
    for idx in range(2):
        cn = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{inv_mixed['id']}/kreditnota",
            json={
                "lines": [
                    {
                        "description": f"Delkredit {idx + 1}",
                        "quantity": "1",
                        "unit_price": "5.01",
                        "tax_code": "3",
                    }
                ]
            },
        )
        assert cn.status_code == 201, cn.text

    wo_mixed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_mixed['id']}/tapsfor",
        json={"written_off_on": TODAY.isoformat(), "reclaim_vat": True},
    )
    assert wo_mixed.status_code == 201, wo_mixed.text
    mixed_body = wo_mixed.json()
    assert Decimal(mixed_body["gross_written_off"]) == Decimal("100.01")
    assert Decimal(mixed_body["net_loss"]) == Decimal("100.01")
    assert Decimal(mixed_body["vat_reclaimed"]) == Decimal("0.00")
    assert mixed_body["vat_lines"] == []
    assert mixed_body["payment_state"] == "tapsfort"


# --- 2. Inkasso export: exclude reversed reminders & normalize foreign bank account -----


def test_inkasso_export_excludes_reversed_reminders_and_uses_foreign_bank_iban(
    client: TestClient,
    database_url: str,
) -> None:
    """InkassoCase.reminders omits reversed notices and creditor_bank_account uses IBAN."""
    company = signed_in_company(client)
    cid = company["id"]
    due = TODAY - timedelta(days=40)
    inv = _create_issued_invoice(
        client,
        cid,
        issue_date=(due - timedelta(days=14)).isoformat(),
        delivery_date=(due - timedelta(days=14)).isoformat(),
        due_date=due.isoformat(),
    )

    # 1) Issue a standing informal reminder (no voucher) -> must appear in case.reminders.
    rem_info = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer",
        json={
            "kind": "betalingspaminnelse",
            "sent_date": (TODAY - timedelta(days=25)).isoformat(),
        },
    )
    assert rem_info.status_code == 201, rem_info.text

    # 2) Issue a fee-bearing inkassovarsel, then reverse its voucher -> must NOT appear.
    rem_ink = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer",
        json={
            "kind": "inkassovarsel",
            "sent_date": (TODAY - timedelta(days=16)).isoformat(),
            "fee_amount": "38.00",
        },
    )
    assert rem_ink.status_code == 201, rem_ink.text
    ink_voucher_id = rem_ink.json()["voucher_id"]
    assert ink_voucher_id is not None

    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{ink_voucher_id}/reversal",
    )
    assert rev.status_code == 201, rev.text

    async def _check_bundle(db: AsyncSession) -> None:
        co = await db.scalar(
            select(Company).options(selectinload(Company.bank_accounts)).where(Company.id == cid)
        )
        assert co is not None
        # Switch primary invoice-eligible account to a foreign bank account with internal label.
        for acct in co.bank_accounts:
            acct.is_primary = False
            acct.account_kind = BankAccountKind.AKSJEMEGLER.value
        foreign_bank = CompanyBankAccount(
            company_id=co.id,
            label="Tysk EUR-konto",
            account="INTERNAL-EUR-ACCOUNT-LABEL-LONG",
            iban="DE89370400440532013000",
            bic="COBADEFFXXX",
            account_kind=BankAccountKind.UTENLANDSK_BANK.value,
            is_primary=True,
        )
        db.add(foreign_bank)
        await db.flush()
        await db.refresh(co, attribute_names=["bank_accounts"])

        bundle = await mass_service.build_inkasso_export_bundle(
            db, company=co, document_ids=[inv["id"]], today=TODAY
        )
        assert len(bundle.cases) == 1
        case = bundle.cases[0]
        assert case.has_inkassovarsel is False
        assert case.ready_for_inkasso is False
        assert case.booked_fees == Decimal("0.00")
        # Only the standing betalingspåminnelse appears; the reversed inkassovarsel is excluded.
        assert len(case.reminders) == 1
        assert case.reminders[0].kind is ReminderKind.BETALINGSPAMINNELSE
        assert case.reminders[0].fee_amount == Decimal("0.00")
        # Foreign bank account exposes routable IBAN, never the internal label.
        assert bundle.creditor_bank_account == "DE89370400440532013000"
        assert bundle.creditor_iban == "DE89370400440532013000"

    _run_in_db(database_url, _check_bundle)


# --- 3. Foreign bank IBAN/BIC on NOK invoices across emails, previews, and PDFs ---------


def test_is_norwegian_bban_distinguishes_domestic_accounts_from_ibans() -> None:
    """is_norwegian_bban recognizes 11-digit Norwegian BBANs and rejects IBANs."""
    assert portal_email.is_norwegian_bban("12345678903") is True
    assert portal_email.is_norwegian_bban("1234.56.78903") is True
    assert portal_email.is_norwegian_bban("1234 56 78903") is True
    assert portal_email.is_norwegian_bban("DE89370400440532013000") is False
    assert portal_email.is_norwegian_bban("NO9386011117947") is False
    assert portal_email.is_norwegian_bban("") is False
    assert portal_email.is_norwegian_bban(None) is False
    assert portal_email.is_norwegian_bban("١٢٣٤٥٦٧٨٩٠٣") is False


def test_foreign_bank_on_nok_invoice_keeps_iban_and_bic_across_emails_preview_and_pdf(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """NOK invoices using UTENLANDSK_BANK keep IBAN and BIC/SWIFT without raw Kontonummer."""
    company = signed_in_company(client)
    cid = company["id"]
    party_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Norsk Kunde AS",
            "address_line": "Storgata 10",
            "postal_code": "0150",
            "city": "Oslo",
            "email": "kunde@norsk.no",
        },
    )
    assert party_resp.status_code == 201, party_resp.text
    party_id = party_resp.json()["id"]

    storage = LocalDocumentStorage(tmp_path / "foreign-bank-nok")
    captured_emails: list[dict[str, Any]] = []

    async def _run(db: AsyncSession) -> None:
        co = await db.scalar(
            select(Company).options(selectinload(Company.bank_accounts)).where(Company.id == cid)
        )
        assert co is not None
        co.email = "faktura@selskap.no"
        foreign_bank = CompanyBankAccount(
            company_id=co.id,
            label="Tysk NOK-konto",
            account="INTERNAL-DE-NOK-ACCOUNT",
            iban="DE89370400440532013000",
            bic="COBADEFFXXX",
            account_kind=BankAccountKind.UTENLANDSK_BANK.value,
            is_primary=False,
        )
        db.add(foreign_bank)
        await db.flush()
        await db.refresh(co, attribute_names=["bank_accounts"])

        # 1) Recurring preview on NOK + nb with foreign bank account.
        spec = recurring_preview.RecurringPreviewSpec(
            party_id=party_id,
            title="NOK med tysk konto",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=TODAY,
            lines=(
                LineInput(
                    description="Tjeneste {periode}",
                    quantity=Decimal("1"),
                    unit_price=Decimal("1000.00"),
                    tax_code="3",
                ),
            ),
            currency_code="NOK",
            language="nb",
            bank_account_id=foreign_bank.id,
            automation_mode=RecurringAutomationMode.AUTO_SEND.value,
            delivery_channel=RecurringDeliveryChannel.EPOST.value,
            recipient_email="kunde@norsk.no",
        )
        monkeypatch.setattr(doc_mail, "eea_doc_mail_provider", lambda _s=None: "smtp")
        monkeypatch.setattr(doc_mail, "is_eea_doc_mail_configured", lambda _s=None: True)

        preview = await recurring_service.preview_recurring(
            db, company=co, spec=spec, check_peppol_smp=False
        )
        assert preview.document.seller_bank_account == "DE89370400440532013000"
        prev_text = preview.delivery.email_text_body or ""
        assert "IBAN: DE89 3704 0044 0532 0130 00" in prev_text
        assert "BIC/SWIFT: COBADEFFXXX" in prev_text
        assert "Kontonummer:" not in prev_text

        # 2) Invoice email delivery for an issued NOK + nb invoice on that foreign bank account.
        from myntos.domain.faktura import service as faktura_service

        draft = await faktura_service.create_draft(
            db,
            company=co,
            party_pk=party_id,
            buyer_is_business=False,
            currency_code="NOK",
            language="nb",
            delivery_date=TODAY,
            delivery_place="Oslo",
            due_date=TODAY + timedelta(days=14),
            bank_account_pk=foreign_bank.id,
            lines=[
                LineInput(
                    description="Konsulenttimer",
                    quantity=Decimal("1"),
                    unit_price=Decimal("1000.00"),
                    tax_code="3",
                )
            ],
            today=TODAY,
        )
        issued = await faktura_service.issue(db, storage, company=co, document_pk=draft.id)
        assert issued.seller_bank_account == "DE89370400440532013000"
        assert issued.seller_iban == "DE89370400440532013000"
        assert issued.seller_bic == "COBADEFFXXX"

        async def _fake_send_document_email(
            session: AsyncSession, **kwargs: Any
        ) -> doc_mail.DocumentMailResult:
            captured_emails.append(kwargs)
            from myntos.domain.faktura.portal_models import DocumentEmailLog

            log = DocumentEmailLog(
                company_id=kwargs["company_id"],
                document_kind=kwargs["document_kind"],
                document_ref_id=kwargs["document_ref_id"],
                recipient_email=kwargs["recipient_email"],
                subject=kwargs["subject"],
                status=DocumentEmailStatus.SENDT,
            )
            session.add(log)
            await session.flush()
            return doc_mail.DocumentMailResult(sent=True, log=log, provider="smtp")

        monkeypatch.setattr(doc_mail, "send_document_email", _fake_send_document_email)
        monkeypatch.setattr(portal_delivery, "is_eea_doc_mail_configured", lambda _s=None: True)

        await portal_service.send_company_document_email(
            db,
            storage,
            company=co,
            document_kind=DocumentEmailKind.FAKTURA,
            document_ref_id=issued.id,
            recipient_email="kunde@norsk.no",
            include_pdf=False,
            include_share_link=False,
        )
        assert len(captured_emails) == 1
        inv_text = captured_emails[0]["text_body"]
        assert "IBAN: DE89 3704 0044 0532 0130 00" in inv_text
        assert "BIC/SWIFT: COBADEFFXXX" in inv_text
        assert "Kontonummer:" not in inv_text

        # 3) Reminder email metadata (nb and en) for that NOK foreign-bank invoice.
        _, _, _, rem_lines_nb = portal_delivery._purring_email_metadata(
            co,
            issued,
            kind=ReminderKind.PURRING,
            sequence_no=1,
            total_amount=Decimal("1250.00"),
            new_due_date=TODAY + timedelta(days=14),
        )
        assert "IBAN: DE89 3704 0044 0532 0130 00" in rem_lines_nb
        assert "BIC/SWIFT: COBADEFFXXX" in rem_lines_nb
        assert not any(line.startswith("Kontonummer:") for line in rem_lines_nb)

        issued.language = "en"
        _, _, _, rem_lines_en = portal_delivery._purring_email_metadata(
            co,
            issued,
            kind=ReminderKind.PURRING,
            sequence_no=1,
            total_amount=Decimal("1250.00"),
            new_due_date=TODAY + timedelta(days=14),
        )
        assert "IBAN: DE89 3704 0044 0532 0130 00" in rem_lines_en
        assert "BIC/SWIFT: COBADEFFXXX" in rem_lines_en
        assert not any(line.startswith("Account number:") for line in rem_lines_en)

    _run_in_db(database_url, _run)

    # 4) Reminder PDF (nb + NOK with foreign bank account where seller_bank_account == IBAN).
    foreign_nok_doc = SalesDocument(
        id=101,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0101",
        currency_code="NOK",
        language="nb",
        issue_date=TODAY - timedelta(days=30),
        due_date=TODAY - timedelta(days=16),
        seller_name="Nordic Consulting AS",
        seller_bank_account="DE89370400440532013000",
        seller_iban="DE89370400440532013000",
        seller_bic="COBADEFFXXX",
        buyer_name="Norsk Kunde AS",
    )
    pdf_foreign = reminders_pdf.render_reminder(
        document=foreign_nok_doc,
        kind=ReminderKind.PURRING,
        sequence_no=1,
        sent_date=TODAY,
        new_due_date=TODAY + timedelta(days=14),
        invoice_total=Decimal("1250.00"),
        previously_paid=Decimal("0.00"),
        prior_charges=Decimal("0.00"),
        principal_amount=Decimal("1250.00"),
        fee_amount=Decimal("38.00"),
        interest_amount=Decimal("0.00"),
        interest_rate=Decimal("0"),
        interest_days=0,
        total_amount=Decimal("1288.00"),
    )
    assert b"IBAN DE89 3704 0044 0532 0130 00" in pdf_foreign
    assert b"BIC/SWIFT COBADEFFXXX" in pdf_foreign
    assert b"Kontonummer DE89370400440532013000" not in pdf_foreign

    # Sanity check: ordinary Norwegian 11-digit BBAN NOK reminder still renders Kontonummer.
    domestic_nok_doc = SalesDocument(
        id=102,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0102",
        currency_code="NOK",
        language="nb",
        issue_date=TODAY - timedelta(days=30),
        due_date=TODAY - timedelta(days=16),
        seller_name="Nordic Consulting AS",
        seller_bank_account="12345678903",
        seller_iban="NO9312345678903",
        seller_bic="DNBANOKKXXX",
        buyer_name="Norsk Kunde AS",
    )
    pdf_domestic = reminders_pdf.render_reminder(
        document=domestic_nok_doc,
        kind=ReminderKind.PURRING,
        sequence_no=1,
        sent_date=TODAY,
        new_due_date=TODAY + timedelta(days=14),
        invoice_total=Decimal("1250.00"),
        previously_paid=Decimal("0.00"),
        prior_charges=Decimal("0.00"),
        principal_amount=Decimal("1250.00"),
        fee_amount=Decimal("38.00"),
        interest_amount=Decimal("0.00"),
        interest_rate=Decimal("0"),
        interest_days=0,
        total_amount=Decimal("1288.00"),
    )
    assert b"Kontonummer 12345678903" in pdf_domestic
    assert b"BIC/SWIFT" not in pdf_domestic
