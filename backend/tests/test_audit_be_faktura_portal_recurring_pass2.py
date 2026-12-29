"""Pass-2 audit regression tests for be-faktura-portal-recurring.

Covers:
- Domain-layer sub-øre & extreme-negative amount rejection in register_payment and
  register_credit_note_refund (NOK and FX)
- Recurring setup invoice-eligible bank account check (excluding brokerage/annet accounts),
  preview bank-account filtering, party.email fallback, and test-company preview watermark
- Test-company TEST banner/watermark on draft invoice pakkseddel PDF and reminder PDFs
- Recurring runner LOGO_UNSET sentinel so concurrent automation_mode flips never drop logos
- Foreign-currency (non-NOK) reminder eligibility, preview, write-off flag, auto-purring
  preview, and IBAN/BIC payment details on reminder PDFs
- Inkasso empty document_ids=[] behavior, control-char CSV formula-injection defense, and
  invoice-eligible creditor bank account selection
- Public portal NUL/control-char sanitization on quote responses, revoke_share_link locking,
  email URL control-char / empty-netloc blocking, and purreplan/kjor respect_plan_auto_email
"""

from __future__ import annotations

import asyncio
import inspect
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

from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import portal_email, reminders_pdf
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura.mass import inkasso as inkasso_mod
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    ReminderKind,
    SalesDocument,
)
from myntos.domain.faktura.portal_models import AutoPurringPlan
from myntos.domain.faktura.recurring import runner as recurring_runner
from myntos.domain.faktura.service import LineInput
from myntos.domain.faktura.service._assets import LOGO_UNSET
from myntos.domain.ledger.company_submodels import BankAccountKind, CompanyBankAccount
from myntos.domain.ledger.errors import InvalidAmountError, InvalidRecurringSetupError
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


# --- 1. Handoff: Sub-øre and non-positive payment/refund rejection at domain layer ------


def test_domain_register_payment_and_refund_reject_sub_ore_amounts(
    client: TestClient,
    database_url: str,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    # NOK invoice + paid/credited NOK credit note
    nok_open = _create_issued_invoice(client, cid)
    nok_paid_inv = _create_issued_invoice(client, cid)
    pay_nok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{nok_paid_inv['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "1000.00"},
    )
    assert pay_nok.status_code == 201, pay_nok.text
    nok_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{nok_paid_inv['id']}/kreditnota",
        json={"note": "Full credit NOK"},
    ).json()

    # FX (EUR) invoice + paid/credited EUR credit note
    fx_open = _create_issued_invoice(
        client,
        cid,
        buyer_name="Hamburg GmbH",
        buyer_is_business=False,
        currency_code="EUR",
        exchange_rate="11.500000",
        exchange_rate_date=TODAY.isoformat(),
        lines=[{"description": "Export", "quantity": "1", "unit_price": "100.00", "tax_code": "5"}],
    )
    fx_paid_inv = _create_issued_invoice(
        client,
        cid,
        buyer_name="Berlin GmbH",
        buyer_is_business=False,
        currency_code="EUR",
        exchange_rate="11.500000",
        exchange_rate_date=TODAY.isoformat(),
        lines=[{"description": "Export", "quantity": "1", "unit_price": "100.00", "tax_code": "5"}],
    )
    pay_fx = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{fx_paid_inv['id']}/innbetalinger",
        json={
            "paid_on": TODAY.isoformat(),
            "paid_nok": "1150.00",
            "settled_foreign_amount": "100.00",
        },
    )
    assert pay_fx.status_code == 201, pay_fx.text
    fx_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{fx_paid_inv['id']}/kreditnota",
        json={"note": "Full credit EUR"},
    ).json()

    async def _check(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None

        for sub_ore in (Decimal("0.001"), Decimal("0.004"), Decimal("-1e30"), Decimal("0")):
            # NOK register_payment
            with pytest.raises(InvalidAmountError):
                await payment_service.register_payment(
                    db, company=co, document_pk=nok_open["id"], paid_on=TODAY, amount=sub_ore
                )
            with pytest.raises(InvalidAmountError):
                await payment_service.register_payment(
                    db, company=co, document_pk=nok_open["id"], paid_on=TODAY, paid_nok=sub_ore
                )
            # FX register_payment (both paid_nok and settled_foreign_amount)
            with pytest.raises(InvalidAmountError):
                await payment_service.register_payment(
                    db,
                    company=co,
                    document_pk=fx_open["id"],
                    paid_on=TODAY,
                    paid_nok=sub_ore,
                    settled_foreign_amount=Decimal("10.00"),
                )
            with pytest.raises(InvalidAmountError):
                await payment_service.register_payment(
                    db,
                    company=co,
                    document_pk=fx_open["id"],
                    paid_on=TODAY,
                    paid_nok=Decimal("115.00"),
                    settled_foreign_amount=sub_ore,
                )
            # NOK register_credit_note_refund
            with pytest.raises(InvalidAmountError):
                await payment_service.register_credit_note_refund(
                    db, company=co, credit_note_pk=nok_cn["id"], refunded_on=TODAY, amount=sub_ore
                )
            with pytest.raises(InvalidAmountError):
                await payment_service.register_credit_note_refund(
                    db, company=co, credit_note_pk=nok_cn["id"], refunded_on=TODAY, paid_nok=sub_ore
                )
            # FX register_credit_note_refund
            with pytest.raises(InvalidAmountError):
                await payment_service.register_credit_note_refund(
                    db,
                    company=co,
                    credit_note_pk=fx_cn["id"],
                    refunded_on=TODAY,
                    paid_nok=sub_ore,
                    settled_foreign_amount=Decimal("10.00"),
                )
            with pytest.raises(InvalidAmountError):
                await payment_service.register_credit_note_refund(
                    db,
                    company=co,
                    credit_note_pk=fx_cn["id"],
                    refunded_on=TODAY,
                    paid_nok=Decimal("115.00"),
                    settled_foreign_amount=sub_ore,
                )

    _run_in_db(database_url, _check)


# --- 2. Handoff: Recurring setup bank eligibility & preview parity ----------------------


def test_recurring_setup_and_preview_reject_non_invoice_eligible_bank_accounts(
    client: TestClient,
    database_url: str,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde Med Epost AS", "email": "post@kunde.no"},
    ).json()

    async def _check(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        await db.refresh(co, attribute_names=["bank_accounts"])
        # Convert all company bank accounts to brokerage (non-invoice-eligible).
        for acct in co.bank_accounts:
            acct.account_kind = BankAccountKind.AKSJEMEGLER.value
        co.email = "faktura@selger.no"
        co.recurring_setup_completed_at = utc_now()
        await db.flush()

        # Must agree with Company.is_recurring_setup_complete (False) and require bank_account.
        assert co.is_recurring_setup_complete is False
        assert recurring_service.recurring_setup_missing_requirements(co) == ["bank_account"]
        with pytest.raises(InvalidRecurringSetupError):
            recurring_service.require_recurring_setup_complete(co)

        # Preview must NOT use the brokerage account as effective bank and MUST fall back
        # to party.email when spec.recipient_email is None.
        spec = recurring_service.RecurringPreviewSpec(
            party_id=party["id"],
            title="Abonnement",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=TODAY,
            lines=(
                LineInput(
                    description="Drift",
                    quantity=Decimal("1"),
                    unit_price=Decimal("1000.00"),
                    tax_code="3",
                ),
            ),
            automation_mode=RecurringAutomationMode.AUTO_SEND.value,
            delivery_channel=RecurringDeliveryChannel.EPOST.value,
            recipient_email=None,
        )
        preview = await recurring_service.preview_recurring(
            db, company=co, spec=spec, check_peppol_smp=False
        )
        assert preview.document.bank_account_id is None
        assert preview.document.seller_bank_account is None
        assert preview.delivery.recipient_email == "post@kunde.no"

    _run_in_db(database_url, _check)


# --- 3. Handoff: Test-company TEST watermark on draft pakkseddel & preview PDFs ---------


def test_test_company_draft_pakkseddel_and_recurring_preview_pdf_carry_test_watermark(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(client, cid)
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Testkunde AS"},
    ).json()

    async def _mark_test(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        co.is_test = True

    _run_in_db(database_url, _mark_test)

    # Draft packing slip has document_number=None; is_test must come from context.company.is_test.
    resp = client.get(f"/api/v1/companies/{cid}/utsendelse/faktura/{draft['id']}/pakkseddel.pdf")
    assert resp.status_code == 200, resp.text
    assert b"TEST" in resp.content
    assert b"TESTFORETAK" in resp.content

    # Recurring render_preview_pdf on a test company must also carry the test watermark.
    storage = LocalDocumentStorage(tmp_path / "bilag")

    async def _render_preview(db: AsyncSession) -> bytes:
        co = await db.get(Company, cid)
        assert co is not None
        await db.refresh(co, attribute_names=["bank_accounts"])
        spec = recurring_service.RecurringPreviewSpec(
            party_id=party["id"],
            title="Test",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=TODAY,
            lines=(
                LineInput(
                    description="Testlinje",
                    quantity=Decimal("1"),
                    unit_price=Decimal("500.00"),
                    tax_code="3",
                ),
            ),
        )
        pdf_bytes, _ = await recurring_service.render_preview_pdf(
            db, storage, company=co, spec=spec
        )
        return pdf_bytes

    preview_pdf = _run_in_db(database_url, _render_preview)
    assert b"TESTFAKTURA" in preview_pdf


# --- 4. Recurring runner LOGO_UNSET sentinel --------------------------------------------


def test_recurring_runner_uses_logo_unset_sentinel() -> None:
    src = inspect.getsource(recurring_runner.execute_template)
    assert "LOGO_UNSET" in src
    assert "prefetched_logo: logo_service.LogoImage | object | None = LOGO_UNSET" in src
    assert LOGO_UNSET is not None


# --- 5. Foreign-currency reminders: eligibility, preview, auto-purring, IBAN/BIC PDF ----


def test_foreign_currency_reminder_eligibility_preview_autopurring_and_iban_pdf(
    client: TestClient,
    database_url: str,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    past = TODAY - timedelta(days=30)
    due = TODAY - timedelta(days=20)
    eur_inv = _create_issued_invoice(
        client,
        cid,
        buyer_name="Munich GmbH",
        buyer_is_business=False,
        currency_code="EUR",
        exchange_rate="11.500000",
        exchange_rate_date=past.isoformat(),
        issue_date=past.isoformat(),
        delivery_date=past.isoformat(),
        due_date=due.isoformat(),
        lines=[
            {"description": "Export", "quantity": "1", "unit_price": "1000.00", "tax_code": "5"}
        ],
    )

    # Eligibility must NOT claim fees, interest, or write-off are supported for EUR invoices.
    overview = client.get(f"/api/v1/companies/{cid}/faktura/{eur_inv['id']}/purringer")
    assert overview.status_code == 200, overview.text
    elig = overview.json()["eligibility"]
    assert elig["can_remind"] is True
    assert elig["fee_allowed"] is False
    assert Decimal(elig["max_legal_fee"]) == Decimal("0.00")
    assert Decimal(elig["suggested_interest"]) == Decimal("0.00")
    assert elig["interest_days"] == 0
    assert elig["can_write_off"] is False

    # Preview without fee/interest defaults fee to 0.00 (never adds 38 NOK onto EUR!).
    prev_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{eur_inv['id']}/purringer/forhandsvis",
        json={"kind": "purring", "include_interest": False},
    )
    assert prev_ok.status_code == 200, prev_ok.text
    body_ok = prev_ok.json()
    assert body_ok["allowed"] is True
    assert Decimal(body_ok["fee_amount"]) == Decimal("0.00")
    assert Decimal(body_ok["total_amount"]) == Decimal("1000.00")
    assert body_ok["will_post_voucher"] is False

    # Preview with explicit fee or include_interest=True reports allowed=False cleanly.
    prev_fee = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{eur_inv['id']}/purringer/forhandsvis",
        json={"kind": "purring", "fee_amount": "38.00"},
    )
    assert prev_fee.status_code == 200, prev_fee.text
    assert prev_fee.json()["allowed"] is False
    assert "NOK" in (prev_fee.json()["blocking_reason"] or "")

    prev_int = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{eur_inv['id']}/purringer/forhandsvis",
        json={"kind": "purring", "include_interest": True},
    )
    assert prev_int.status_code == 200, prev_int.text
    assert prev_int.json()["allowed"] is False

    # Auto-purring preview (default plan has include_default_interest=True) marks EUR invoice
    # blocked so background sweeps do not spin hourly or mix NOK fees into EUR totals.
    auto_prev = client.get(f"/api/v1/companies/{cid}/utsendelse/purreplan/forfalte")
    assert auto_prev.status_code == 200, auto_prev.text
    eur_item = next(
        item for item in auto_prev.json()["items"] if item["document_id"] == eur_inv["id"]
    )
    assert eur_item["allowed"] is False
    assert Decimal(eur_item["fee_amount"]) == Decimal("0.00")

    # Reminder PDF for foreign-currency / foreign-bank invoice prints IBAN and BIC/SWIFT.
    doc = SalesDocument(
        id=99,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0099",
        currency_code="EUR",
        language="nb",
        issue_date=past,
        due_date=due,
        seller_name="Nordic Export AS",
        seller_bank_account=None,
        seller_iban="DE89370400440532013000",
        seller_bic="COBADEFFXXX",
        buyer_name="Munich GmbH",
    )
    pdf_bytes = reminders_pdf.render_reminder(
        document=doc,
        kind=ReminderKind.BETALINGSPAMINNELSE,
        sequence_no=1,
        sent_date=TODAY,
        new_due_date=TODAY + timedelta(days=7),
        invoice_total=Decimal("1000.00"),
        previously_paid=Decimal("0.00"),
        prior_charges=Decimal("0.00"),
        principal_amount=Decimal("1000.00"),
        fee_amount=Decimal("0.00"),
        interest_amount=Decimal("0.00"),
        interest_rate=Decimal("0"),
        interest_days=0,
        total_amount=Decimal("1000.00"),
    )
    assert b"IBAN DE89 3704 0044 0532 0130 00" in pdf_bytes
    assert b"BIC/SWIFT COBADEFFXXX" in pdf_bytes


# --- 6. Inkasso: empty document_ids=[], control-char CSV defense, eligible bank ---------


def test_inkasso_empty_document_ids_csv_control_chars_and_eligible_bank(
    client: TestClient,
    database_url: str,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    past = TODAY - timedelta(days=40)
    _create_issued_invoice(
        client,
        cid,
        buyer_name="Overdue Kunde AS",
        issue_date=past.isoformat(),
        delivery_date=past.isoformat(),
        due_date=(TODAY - timedelta(days=20)).isoformat(),
    )

    # Explicit empty list [] must export 0 cases, NEVER fall back to all overdue invoices.
    empty_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/inkasso/eksport",
        json={"document_ids": []},
    )
    assert empty_resp.status_code == 200, empty_resp.text
    assert empty_resp.json()["case_count"] == 0
    assert empty_resp.json()["cases"] == []

    # Control-char prefix before '=' must be stripped and formula neutralized.
    assert inkasso_mod._csv_safe("\x00=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert inkasso_mod._csv_safe("\x1f+1+1") == "'+1+1"

    # Creditor bank account skips brokerage primary account and picks invoice-eligible account.
    async def _check_bank(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        await db.refresh(co, attribute_names=["bank_accounts"])
        for acct in co.bank_accounts:
            acct.account_kind = BankAccountKind.AKSJEMEGLER.value
            acct.is_primary = True
        eligible = CompanyBankAccount(
            company_id=co.id,
            account="12345678903",
            label="Driftskonto",
            account_kind=BankAccountKind.NORSK_BANK.value,
            is_primary=False,
        )
        db.add(eligible)
        await db.flush()
        await db.refresh(co, attribute_names=["bank_accounts"])
        bundle = await mass_service.build_inkasso_export_bundle(db, company=co)
        assert bundle.creditor_bank_account == "12345678903"

    _run_in_db(database_url, _check_bank)


# --- 7. Portal NUL/control-char hardening, URL scheme/CRLF check, purreplan TOCTOU ------


def test_public_quote_response_sanitizes_control_chars_and_email_url_blocks_crlf(
    client: TestClient,
    database_url: str,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    quote = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "kind": "tilbud",
            "buyer_name": "Portal Kunde AS",
            "lines": [
                {"description": "A", "quantity": "1", "unit_price": "100.00", "tax_code": "3"}
            ],
        },
    ).json()
    link = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "tilbud", "quote_id": quote["id"]},
    ).json()
    fp = client.get(f"/api/v1/vis-dokument/{link['token']}").json()["content_fingerprint"]

    # NUL-only signer_name rejected cleanly with 422 instead of Postgres 500.
    bad = write(
        client,
        "POST",
        f"/api/v1/vis-dokument/{link['token']}/svar",
        json={"action": "aksepter", "signer_name": "\x00\x01", "expected_fingerprint": fp},
    )
    assert bad.status_code == 422

    # Valid signer_name with embedded control chars is sanitized cleanly.
    ok = write(
        client,
        "POST",
        f"/api/v1/vis-dokument/{link['token']}/svar",
        json={
            "action": "avsla",
            "signer_name": "Kari\r\nNordmann\x00",
            "comment": "For dyrt\x00",
        },
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["accepted_by_name"] == "Kari Nordmann"
    assert ok.json()["declined_reason"] == "For dyrt"

    # revoke_share_link acquires FOR UPDATE lock.
    assert "with_for_update" in inspect.getsource(portal_service.revoke_share_link)

    # _safe_http_url rejects CRLF injection and empty-netloc URLs.
    assert portal_email._safe_http_url("https://myntos.no/vis\r\nX-Injected: 1") is None
    assert portal_email._safe_http_url("https://") is None
    assert portal_email._safe_http_url("https://myntos.no/vis-dokument/#token=ok") is not None


def test_manual_auto_purring_respect_plan_auto_email_false_blocks_concurrent_toggle(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    past = TODAY - timedelta(days=30)
    inv = _create_issued_invoice(
        client,
        cid,
        buyer_name="Kunde AS",
        issue_date=past.isoformat(),
        delivery_date=past.isoformat(),
        due_date=(TODAY - timedelta(days=20)).isoformat(),
    )

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.tem.scaleway.com")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@post.myntos.no")
    sent_calls: list[Any] = []
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda msg, _s: sent_calls.append(msg))
    storage = LocalDocumentStorage(tmp_path / "bilag")

    async def _run(db: AsyncSession) -> mass_service.AutoPurringRunResult:
        co = await db.get(Company, cid)
        assert co is not None
        # Simulate plan.auto_email_via_eea flipped to True concurrently after API preflight.
        plan = await db.scalar(select(AutoPurringPlan).where(AutoPurringPlan.company_id == cid))
        if plan is None:
            plan = AutoPurringPlan(
                company_id=cid,
                enabled=True,
                reminder_days_after_due=7,
                purring_days_after_due=15,
                inkassovarsel_days_after_due=30,
                include_default_interest=True,
                auto_email_via_eea=True,
            )
            db.add(plan)
        else:
            plan.auto_email_via_eea = True
        await db.flush()
        return await mass_service.run_due_auto_purring(
            db,
            storage,
            company=co,
            document_ids=[inv["id"]],
            recipient_emails={inv["id"]: "kunde@kunde.no"},
            send_emails=False,
            manual=True,
            respect_plan_auto_email=False,
        )

    result = _run_in_db(database_url, _run)
    assert len(result.created) == 1
    assert result.created[0].email_sent is False
    assert sent_calls == []
