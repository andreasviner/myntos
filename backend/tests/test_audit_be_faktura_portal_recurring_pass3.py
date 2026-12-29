"""Pass-3 audit regression tests for be-faktura-portal-recurring.

Covers:
- Recurring runner SMP-retry path reloading company.bank_accounts (no MissingGreenlet)
  and re-checking automation_mode and future next_issue_date after re-locking
- Recurring EHF dispatch reporting failure (not SENDT) when complete_reserved_send
  completes with TransmissionStatus.FAILED
- Foreign-currency partial payment reallocation preserving the 1-øre floor and
  1-øre carrying-NOK reservation on 1500 Kundefordringer
- Recurring preview blocking auto_send and disabling eea_email_configured on test
  companies even when EEA mail is configured on the server
- Norwegian invoice/reminder emails and recurring email preview including IBAN and
  BIC/SWIFT when a NOK invoice uses a foreign IBAN account (seller_bank_account is None)
- Reminder PDF breakdown table showing Tidligere kreditert / Previously credited
  and Remaining principal for partially credited invoices
- Domain-layer test-company guard on upsert_auto_purring_plan(auto_email_via_eea=True)
  and English localization for purreplan & inkasso UI warnings (keeping CSV Norwegian)
- NUL-byte / illegal control-char sanitization in customer groups, recurring templates,
  and bad-debt write-offs
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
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
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import portal_delivery, reminders_pdf
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.errors import InvalidRecurringInvoiceError
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    RecurringInvoice,
    RecurringRunStatus,
    RecurringRunTrigger,
    ReminderKind,
    SalesDocument,
)
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
)
from myntos.domain.faktura.recurring import delivery as recurring_delivery
from myntos.domain.faktura.recurring import preview as recurring_preview
from myntos.domain.faktura.service import LineInput
from myntos.domain.identity.models import User
from myntos.domain.ledger.errors import TestCompanyForbiddenError as _TestCompanyForbiddenError
from myntos.domain.ledger.models import Company, Transaction
from myntos.domain.peppol.models import (
    PeppolRegistration,
    TransmissionStatus,
)
from myntos.integrations import ademico, peppol_smp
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


def _setup_recurring_company(client: TestClient, cid: int) -> None:
    setup = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@selger.no",
            "recurring_default_channel": "auto",
            "complete_recurring_setup": True,
        },
    )
    assert setup.status_code == 200, setup.text


# --- 1. Recurring runner SMP-retry bank_accounts reload + mode/future-date recheck ------


def test_recurring_runner_smp_retry_reloads_bank_accounts_and_rechecks_mode_and_future_date(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    _setup_recurring_company(client, cid)

    party_no_org = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Privat Kunde", "email": "privat@kunde.no"},
    ).json()
    party_with_org = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Bedrift AS",
            "orgnr": "912345688",
            "email": "faktura@bedrift.no",
        },
    ).json()

    async def _seed_verified_peppol(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        co.orgnr = "987654325"
        db.add(
            PeppolRegistration(
                company_id=cid,
                remote_company_id="le-pass3-1",
                orgnr="987654325",
                verified_at=utc_now(),
            )
        )

    _run_in_db(database_url, _seed_verified_peppol)

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.tem.scaleway.com")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@post.myntos.no")
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda _msg, _s: None)
    monkeypatch.setattr(ademico, "is_configured", lambda: True)

    async def _create_tpl(title: str) -> int:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                co = await db.get(Company, cid)
                assert co is not None
                await db.refresh(co, attribute_names=["bank_accounts"])
                tpl = await recurring_service.create_recurring(
                    db,
                    company=co,
                    party_id=party_no_org["id"],
                    title=title,
                    interval=RecurringInterval.MAANEDLIG,
                    next_issue_date=TODAY,
                    automation_mode=RecurringAutomationMode.AUTO_SEND,
                    delivery_channel=RecurringDeliveryChannel.AUTO,
                    recipient_email="privat@kunde.no",
                    lines=[
                        LineInput(
                            description="Drift",
                            quantity=Decimal("1"),
                            unit_price=Decimal("500.00"),
                            tax_code="3",
                        )
                    ],
                )
                await db.commit()
                return tpl.id
        finally:
            await engine.dispose()

    storage = LocalDocumentStorage(tmp_path / "bilag")

    # Sub-case A: party changes from no-orgnr to orgnr between pre_row and FOR UPDATE ->
    # triggers rollback + SMP retry -> must reload company.bank_accounts (no MissingGreenlet)
    # and succeed issuing + sending via email (SMP returns False).
    tpl_a_id = asyncio.run(_create_tpl("Race A"))
    orig_load_logo = logo_service.load_logo
    flipped_a = False

    async def _flip_party_on_logo(st: Any, *, company: Company) -> Any:
        nonlocal flipped_a
        if not flipped_a:
            flipped_a = True
            engine, sessions = _session_factory(database_url)
            try:
                async with sessions() as other_db:
                    row = await other_db.get(RecurringInvoice, tpl_a_id)
                    assert row is not None
                    row.party_id = party_with_org["id"]
                    await other_db.commit()
            finally:
                await engine.dispose()
        return await orig_load_logo(st, company=company)

    async def _smp_false(_orgnr: str, *, credit_note: bool = False) -> bool:
        return False

    monkeypatch.setattr(logo_service, "load_logo", _flip_party_on_logo)
    monkeypatch.setattr(peppol_smp, "can_receive", _smp_false)

    async def _run_a(db: AsyncSession) -> Any:
        co = await db.get(Company, cid)
        assert co is not None
        await db.refresh(co, attribute_names=["bank_accounts"])
        return await recurring_service.execute_template(
            db,
            storage,
            company=co,
            recurring_id=tpl_a_id,
            trigger=RecurringRunTrigger.MANUELL,
            commit_before_delivery=True,
        )

    res_a = _run_in_db(database_url, _run_a)
    assert res_a.document.is_issued is True
    assert res_a.run.status == RecurringRunStatus.SENDT.value

    # Sub-case B: during the SMP retry window (while unlocked), another request flips
    # automation_mode from auto_send to manuell -> execute_template MUST re-check and
    # create a draft (NOT auto-issue).
    tpl_b_id = asyncio.run(_create_tpl("Race B"))
    flipped_b_party = False
    flipped_b_mode = False

    async def _flip_party_b(st: Any, *, company: Company) -> Any:
        nonlocal flipped_b_party
        if not flipped_b_party:
            flipped_b_party = True
            engine, sessions = _session_factory(database_url)
            try:
                async with sessions() as other_db:
                    row = await other_db.get(RecurringInvoice, tpl_b_id)
                    assert row is not None
                    row.party_id = party_with_org["id"]
                    await other_db.commit()
            finally:
                await engine.dispose()
        return await orig_load_logo(st, company=company)

    async def _smp_flip_to_manuell(_orgnr: str, *, credit_note: bool = False) -> bool:
        nonlocal flipped_b_mode
        if not flipped_b_mode:
            flipped_b_mode = True
            engine, sessions = _session_factory(database_url)
            try:
                async with sessions() as other_db:
                    row = await other_db.get(RecurringInvoice, tpl_b_id)
                    assert row is not None
                    row.automation_mode = RecurringAutomationMode.MANUELL.value
                    await other_db.commit()
            finally:
                await engine.dispose()
        return False

    monkeypatch.setattr(logo_service, "load_logo", _flip_party_b)
    monkeypatch.setattr(peppol_smp, "can_receive", _smp_flip_to_manuell)

    async def _run_b(db: AsyncSession) -> Any:
        co = await db.get(Company, cid)
        assert co is not None
        await db.refresh(co, attribute_names=["bank_accounts"])
        return await recurring_service.execute_template(
            db,
            storage,
            company=co,
            recurring_id=tpl_b_id,
            trigger=RecurringRunTrigger.MANUELL,
            commit_before_delivery=True,
        )

    res_b = _run_in_db(database_url, _run_b)
    assert res_b.document.status is InvoiceStatus.UTKAST
    assert res_b.run.status == RecurringRunStatus.UTKAST.value

    # Sub-case C: during the SMP retry window (while unlocked), another request pushes
    # next_issue_date into the future -> manual run MUST create a draft dated today and
    # preserve future next_issue_date (NOT auto-issue future-dated invoice).
    tpl_c_id = asyncio.run(_create_tpl("Race C"))
    future_date = TODAY + timedelta(days=10)
    flipped_c_party = False
    flipped_c_date = False

    async def _flip_party_c(st: Any, *, company: Company) -> Any:
        nonlocal flipped_c_party
        if not flipped_c_party:
            flipped_c_party = True
            engine, sessions = _session_factory(database_url)
            try:
                async with sessions() as other_db:
                    row = await other_db.get(RecurringInvoice, tpl_c_id)
                    assert row is not None
                    row.party_id = party_with_org["id"]
                    await other_db.commit()
            finally:
                await engine.dispose()
        return await orig_load_logo(st, company=company)

    async def _smp_push_future_date(_orgnr: str, *, credit_note: bool = False) -> bool:
        nonlocal flipped_c_date
        if not flipped_c_date:
            flipped_c_date = True
            engine, sessions = _session_factory(database_url)
            try:
                async with sessions() as other_db:
                    row = await other_db.get(RecurringInvoice, tpl_c_id)
                    assert row is not None
                    row.next_issue_date = future_date
                    await other_db.commit()
            finally:
                await engine.dispose()
        return False

    monkeypatch.setattr(logo_service, "load_logo", _flip_party_c)
    monkeypatch.setattr(peppol_smp, "can_receive", _smp_push_future_date)

    async def _run_c(db: AsyncSession) -> Any:
        co = await db.get(Company, cid)
        assert co is not None
        await db.refresh(co, attribute_names=["bank_accounts"])
        return await recurring_service.execute_template(
            db,
            storage,
            company=co,
            recurring_id=tpl_c_id,
            trigger=RecurringRunTrigger.MANUELL,
            commit_before_delivery=True,
        )

    res_c = _run_in_db(database_url, _run_c)
    assert res_c.document.status is InvoiceStatus.UTKAST
    assert res_c.template.next_issue_date == future_date


# --- 2. Recurring EHF dispatch returning FAILED status ----------------------------------


def test_dispatch_recurring_ehf_reports_failure_when_completed_transmission_is_failed(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    inv = _create_issued_invoice(
        client,
        cid,
        buyer_name="Peppol Kunde AS",
        buyer_orgnr="912345688",
    )

    async def _seed_peppol(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        co.orgnr = "987654325"
        db.add(
            PeppolRegistration(
                company_id=cid,
                remote_company_id="le-pass3-1",
                orgnr="987654325",
                verified_at=utc_now(),
            )
        )

    _run_in_db(database_url, _seed_peppol)

    async def _fake_send(*, xml: str, filename: str) -> ademico.Sent:
        return ademico.Sent(
            id="tx-rejected-1",
            delivery=ademico.Delivery(
                status=TransmissionStatus.FAILED.value,
                failure_category="recipient_rejected",
                failure_message="Mottaker avviste fakturaen",
            ),
        )

    monkeypatch.setattr(ademico, "is_configured", lambda: True)
    monkeypatch.setattr(ademico, "send", _fake_send)

    async def _dispatch(db: AsyncSession) -> tuple[bool, bool, str | None]:
        co = await db.get(Company, cid)
        assert co is not None
        return await recurring_delivery.dispatch_recurring_ehf(
            db,
            company=co,
            template_id=1,
            document_id=inv["id"],
            run_id=1,
            trigger_value="manuell",
            commit_before_delivery=True,
        )

    delivered, uncertain, err = _run_in_db(database_url, _dispatch)
    assert delivered is False
    assert uncertain is False
    assert err == "EHF feilet: Mottaker avviste fakturaen"


# --- 3. FX partial payment reallocation 1-øre floor and reservation ---------------------


def test_fx_partial_payment_transfer_preserves_one_ore_floor_and_reservation(
    client: TestClient,
    database_url: str,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    # Sub-case A: tiny partial payment (0.05 JPY at 0.07 -> 0.0035 -> floor 0.01 NOK)
    inv_a1 = _create_issued_invoice(
        client,
        cid,
        buyer_name="Osaka Corp",
        buyer_is_business=False,
        currency_code="JPY",
        exchange_rate="0.070000",
        exchange_rate_date=TODAY.isoformat(),
        lines=[{"description": "Export", "quantity": "1", "unit_price": "100.00", "tax_code": "5"}],
    )
    pay_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_a1['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "paid_nok": "0.05", "settled_foreign_amount": "0.05"},
    )
    assert pay_a.status_code == 201, pay_a.text
    inv_a2 = _create_issued_invoice(
        client,
        cid,
        buyer_name="Osaka Corp",
        buyer_is_business=False,
        currency_code="JPY",
        exchange_rate="0.070000",
        exchange_rate_date=TODAY.isoformat(),
        lines=[{"description": "Export", "quantity": "1", "unit_price": "100.00", "tax_code": "5"}],
    )

    async def _transfer(db: AsyncSession, orig_id: int, repl_id: int) -> tuple[Decimal, Decimal]:
        co = await db.get(Company, cid)
        assert co is not None
        orig = await faktura_service.get_document(db, company=co, document_pk=orig_id)
        repl = await faktura_service.get_document(db, company=co, document_pk=repl_id)
        sett = await payment_service.settlement_of(db, company=co, document=orig)
        assert sett is not None
        _, amt, nok = await payment_service.transfer_payments_between_invoices(
            db,
            company=co,
            original=orig,
            replacement=repl,
            settlement=sett,
            transfer_date=TODAY,
        )
        return amt, nok

    amt_a, nok_a = _run_in_db(database_url, lambda db: _transfer(db, inv_a1["id"], inv_a2["id"]))
    assert amt_a == Decimal("0.05")
    assert nok_a == Decimal("0.01")

    # Sub-case B: large partial payment (99.95 JPY at 0.07 -> 6.9965 -> must cap at 6.99 NOK
    # reserving 0.01 NOK on 1500 so the final 0.05 JPY payment settles cleanly).
    inv_b1 = _create_issued_invoice(
        client,
        cid,
        buyer_name="Kyoto Corp",
        buyer_is_business=False,
        currency_code="JPY",
        exchange_rate="0.070000",
        exchange_rate_date=TODAY.isoformat(),
        lines=[{"description": "Export", "quantity": "1", "unit_price": "100.00", "tax_code": "5"}],
    )
    pay_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_b1['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "paid_nok": "6.99", "settled_foreign_amount": "99.95"},
    )
    assert pay_b.status_code == 201, pay_b.text
    inv_b2 = _create_issued_invoice(
        client,
        cid,
        buyer_name="Kyoto Corp",
        buyer_is_business=False,
        currency_code="JPY",
        exchange_rate="0.070000",
        exchange_rate_date=TODAY.isoformat(),
        lines=[{"description": "Export", "quantity": "1", "unit_price": "100.00", "tax_code": "5"}],
    )

    amt_b, nok_b = _run_in_db(database_url, lambda db: _transfer(db, inv_b1["id"], inv_b2["id"]))
    assert amt_b == Decimal("99.95")
    assert nok_b == Decimal("6.99")

    # Final 0.05 JPY payment on replacement invoice succeeds and settles to betalt.
    final_pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_b2['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "paid_nok": "0.05", "settled_foreign_amount": "0.05"},
    )
    assert final_pay.status_code == 201, final_pay.text
    assert final_pay.json()["payment_state"] == "betalt"
    assert Decimal(str(final_pay.json()["outstanding"])) == Decimal("0.00")


# --- 4. Recurring preview blocks auto_send on test companies ----------------------------


def test_recurring_preview_blocks_auto_send_on_test_company_even_when_mail_configured(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Testkunde AS", "email": "test@kunde.no"},
    ).json()

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.tem.scaleway.com")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@post.myntos.no")

    async def _mark_test(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        co.is_test = True

    _run_in_db(database_url, _mark_test)

    payload = {
        "party_id": party["id"],
        "title": "Test abonnement",
        "interval": "maanedlig",
        "next_issue_date": TODAY.isoformat(),
        "automation_mode": "auto_send",
        "delivery_channel": "auto",
        "recipient_email": "test@kunde.no",
        "lines": [
            {
                "description": "Tjeneste",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
            }
        ],
    }

    resp_nb = write(
        client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis", json=payload
    )
    assert resp_nb.status_code == 200, resp_nb.text
    body_nb = resp_nb.json()
    assert body_nb["can_auto_send"] is False
    assert body_nb["delivery"]["eea_email_configured"] is False
    assert body_nb["delivery"]["will_send_email"] is False
    assert body_nb["delivery"]["will_send_ehf"] is False
    assert any("Testforetak" in b for b in body_nb["delivery"]["blockers"])

    resp_en = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis",
        json=payload,
        headers={"Accept-Language": "en"},
    )
    assert resp_en.status_code == 200, resp_en.text
    body_en = resp_en.json()
    assert body_en["can_auto_send"] is False
    assert any("Test companies" in b for b in body_en["delivery"]["blockers"])


# --- 5. Foreign IBAN on NOK invoices in Norwegian emails and recurring preview ----------


def test_norwegian_document_emails_and_recurring_preview_include_foreign_iban_for_nok_invoices(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company_obj = Company(name="Nordic IBAN AS", email="billing@nordic.no")
    doc = SalesDocument(
        id=77,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0077",
        currency_code="NOK",
        language="nb",
        issue_date=date(2026, 3, 1),
        due_date=date(2026, 3, 15),
        seller_name="Nordic IBAN AS",
        seller_bank_account=None,
        seller_iban="DE89370400440532013000",
        seller_bic="COBADEFFXXX",
        buyer_name="Oslo Kunde AS",
    )

    # 1) Reminder email metadata (NB, NOK, foreign IBAN only)
    lang, _subj, _head, lines = portal_delivery._purring_email_metadata(
        company_obj,
        doc,
        kind=ReminderKind.BETALINGSPAMINNELSE,
        sequence_no=1,
        total_amount=Decimal("1000.00"),
        new_due_date=date(2026, 4, 1),
    )
    assert lang == "nb"
    assert any("IBAN: DE89 3704 0044 0532 0130 00" in line for line in lines)
    assert any("BIC/SWIFT: COBADEFFXXX" in line for line in lines)

    # 2) Recurring invoice email preview (NB, NOK, foreign IBAN only)
    from myntos.domain.faktura.totals import DocumentTotals

    _, text_prev, html_prev = recurring_preview._compose_invoice_email_preview(
        company_obj,
        doc,
        DocumentTotals(
            line_total=Decimal("1000.00"),
            tax_exclusive=Decimal("1000.00"),
            tax_total=Decimal("0.00"),
            tax_inclusive=Decimal("1000.00"),
            payable=Decimal("1000.00"),
            subtotals=[],
        ),
        custom_subject=None,
        custom_message=None,
        include_share_link=False,
    )
    assert "IBAN: DE89 3704 0044 0532 0130 00" in text_prev
    assert "BIC/SWIFT: COBADEFFXXX" in text_prev
    assert "DE89 3704 0044 0532 0130 00" in html_prev

    # 3) Real send_company_document_email for a NOK invoice with foreign IBAN only
    company = signed_in_company(client)
    cid = company["id"]
    inv = _create_issued_invoice(client, cid)
    captured_msgs: list[Any] = []
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.tem.scaleway.com")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@post.myntos.no")
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda msg, _s: captured_msgs.append(msg))
    storage = LocalDocumentStorage(tmp_path / "bilag")

    async def _send_nok_iban(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        sd = await db.get(SalesDocument, inv["id"])
        assert sd is not None
        sd.seller_bank_account = None
        sd.seller_iban = "DE89370400440532013000"
        sd.seller_bic = "COBADEFFXXX"
        await db.flush()
        await portal_service.send_company_document_email(
            db,
            storage,
            company=co,
            document_kind=DocumentEmailKind.FAKTURA,
            document_ref_id=inv["id"],
            recipient_email="kunde@oslo.no",
            include_pdf=False,
            include_share_link=False,
        )

    _run_in_db(database_url, _send_nok_iban)
    assert len(captured_msgs) == 1
    body_text = captured_msgs[0].get_body(preferencelist=("plain",)).get_content()
    assert "IBAN: DE89 3704 0044 0532 0130 00" in body_text
    assert "BIC/SWIFT: COBADEFFXXX" in body_text


# --- 6. Reminder PDF partial credit note breakdown row ----------------------------------


def test_reminder_pdf_shows_partial_credit_note_deduction_in_breakdown_table(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    past = TODAY - timedelta(days=30)
    due = TODAY - timedelta(days=20)
    inv = _create_issued_invoice(
        client,
        cid,
        issue_date=past.isoformat(),
        delivery_date=past.isoformat(),
        due_date=due.isoformat(),
        lines=[
            {
                "description": "Konsulenttimer",
                "quantity": "10",
                "unit_price": "100.00",
                "tax_code": "0",
            }
        ],
    )
    cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={
            "note": "Delkreditering",
            "lines": [
                {
                    "description": "Korreksjon",
                    "quantity": "4",
                    "unit_price": "100.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert cn.status_code == 201, cn.text

    rem = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer",
        json={"kind": "purring", "include_interest": False},
    )
    assert rem.status_code == 201, rem.text
    rem_data = rem.json()
    assert Decimal(rem_data["principal_amount"]) == Decimal("600.00")

    pdf_resp = client.get(
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer/{rem_data['id']}/pdf"
    )
    assert pdf_resp.status_code == 200, pdf_resp.text
    assert b"Tidligere kreditert" in pdf_resp.content
    assert b"-400,00" in pdf_resp.content
    assert b"Gjenst\xe5ende hovedstol" in pdf_resp.content
    assert b"600,00" in pdf_resp.content

    # Also verify English label directly on render_reminder.
    doc_en = SalesDocument(
        id=1,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0001",
        currency_code="NOK",
        language="en",
        issue_date=past,
        due_date=due,
        seller_name="Seller AS",
        buyer_name="Buyer Ltd",
    )
    pdf_en = reminders_pdf.render_reminder(
        document=doc_en,
        kind=ReminderKind.BETALINGSPAMINNELSE,
        sequence_no=1,
        sent_date=TODAY,
        new_due_date=TODAY + timedelta(days=7),
        invoice_total=Decimal("1000.00"),
        previously_paid=Decimal("0.00"),
        previously_credited=Decimal("400.00"),
        prior_charges=Decimal("0.00"),
        principal_amount=Decimal("600.00"),
        fee_amount=Decimal("0.00"),
        interest_amount=Decimal("0.00"),
        interest_rate=Decimal("0"),
        interest_days=0,
        total_amount=Decimal("600.00"),
    )
    assert b"Previously credited" in pdf_en
    assert b"Remaining principal" in pdf_en


# --- 7. Auto-purring test-company domain guard & EN localization ------------------------


def test_auto_purring_test_company_domain_guard_and_english_localization(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    past = TODAY - timedelta(days=30)
    due = TODAY - timedelta(days=20)
    inv = _create_issued_invoice(
        client,
        cid,
        buyer_name="English Kunde AS",
        issue_date=past.isoformat(),
        delivery_date=past.isoformat(),
        due_date=due.isoformat(),
    )

    # 1) Inkasso export with Accept-Language: en returns English UI warnings while
    # keeping CSV Merknad column in Norwegian for Norwegian debt-collection portals.
    ink_en = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/inkasso/eksport",
        json={"document_ids": [inv["id"]]},
        headers={"Accept-Language": "en"},
    )
    assert ink_en.status_code == 200, ink_en.text
    ink_body = ink_en.json()
    assert len(ink_body["cases"]) == 1
    assert any("Missing sent debt collection notice" in w for w in ink_body["cases"][0]["warnings"])
    assert "Mangler sendt inkassovarsel" in ink_body["csv_content"]

    # 2) Manual purreplan run with Accept-Language: en and missing customer email
    # returns localized English email_error.
    async def _verify_users(db: AsyncSession) -> None:
        for usr in await db.scalars(select(User)):
            usr.email_verified_at = utc_now()

    _run_in_db(database_url, _verify_users)
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.tem.scaleway.com")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@post.myntos.no")
    run_en = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
        json={"document_ids": [inv["id"]], "send_emails": True},
        headers={"Accept-Language": "en"},
    )
    assert run_en.status_code == 201, run_en.text
    assert (
        run_en.json()["created"][0]["email_error"] == "The customer has no recorded email address"
    )

    # 3) Orphaned staged SENDT purring log shows English blocking_reason on Accept-Language: en.
    inv2 = _create_issued_invoice(
        client,
        cid,
        buyer_name="Orphan Kunde AS",
        issue_date=past.isoformat(),
        delivery_date=past.isoformat(),
        due_date=due.isoformat(),
    )

    async def _seed_orphan_log(db: AsyncSession) -> None:
        db.add(
            DocumentEmailLog(
                company_id=cid,
                document_kind=DocumentEmailKind.PURRING,
                document_ref_id=portal_delivery.staged_purring_ref_id(inv2["id"], 1),
                recipient_email="kunde@orphan.no",
                subject="Purring",
                status=DocumentEmailStatus.SENDT,
            )
        )

    _run_in_db(database_url, _seed_orphan_log)
    prev_en = client.get(
        f"/api/v1/companies/{cid}/utsendelse/purreplan/forfalte",
        headers={"Accept-Language": "en"},
    )
    assert prev_en.status_code == 200, prev_en.text
    item2 = next(it for it in prev_en.json()["items"] if it["document_id"] == inv2["id"])
    assert item2["allowed"] is False
    assert "automatic reminder was emailed" in (item2["blocking_reason"] or "").lower()

    # 4) Domain-level upsert_auto_purring_plan rejects auto_email_via_eea=True on test company.
    async def _check_test_domain_guard(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        co.is_test = True
        await db.flush()
        with pytest.raises(_TestCompanyForbiddenError):
            await mass_service.upsert_auto_purring_plan(
                db,
                company=co,
                enabled=True,
                reminder_days_after_due=7,
                purring_days_after_due=15,
                inkassovarsel_days_after_due=30,
                include_default_interest=True,
                auto_email_via_eea=True,
            )

    _run_in_db(database_url, _check_test_domain_guard)


# --- 8. NUL-byte sanitization in customer groups, recurring, and write-offs -------------


def test_nul_bytes_sanitized_in_customer_groups_recurring_and_write_off(
    client: TestClient,
    database_url: str,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    _setup_recurring_company(client, cid)

    # Customer group: NUL-only name -> 422; embedded NUL -> stripped cleanly.
    bad_grp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper",
        json={"name": "\x00\x01"},
    )
    assert bad_grp.status_code == 422, bad_grp.text
    assert bad_grp.json()["code"] == "invalid_customer_group"

    ok_grp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper",
        json={"name": "VIP\x00Kunder", "description": "Fast\x00gruppe"},
    )
    assert ok_grp.status_code == 201, ok_grp.text
    assert "\x00" not in ok_grp.json()["name"]
    assert "\x00" not in (ok_grp.json()["description"] or "")

    # Recurring template: NUL-only title -> 422; embedded NUL in title/note/line -> stripped.
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde AS"},
    ).json()

    async def _check_recurring_nul(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        await db.refresh(co, attribute_names=["bank_accounts"])
        with pytest.raises(InvalidRecurringInvoiceError):
            await recurring_service.create_recurring(
                db,
                company=co,
                party_id=party["id"],
                title="\x00\x01",
                interval=RecurringInterval.MAANEDLIG,
                next_issue_date=TODAY,
                lines=[
                    LineInput(
                        description="Ok",
                        quantity=Decimal("1"),
                        unit_price=Decimal("100.00"),
                        tax_code="3",
                    )
                ],
            )
        tpl = await recurring_service.create_recurring(
            db,
            company=co,
            party_id=party["id"],
            title="Abo\x00Test",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=TODAY,
            note="Merknad\x00tekst",
            lines=[
                LineInput(
                    description="Linje\x00beskrivelse",
                    quantity=Decimal("1"),
                    unit_price=Decimal("100.00"),
                    tax_code="3",
                )
            ],
        )
        assert "\x00" not in tpl.title
        assert "\x00" not in (tpl.note or "")
        assert "\x00" not in tpl.lines_json

    _run_in_db(database_url, _check_recurring_nul)

    # Write-off reason: embedded NUL stripped cleanly before persisting voucher/explanation.
    inv = _create_issued_invoice(client, cid)
    wo = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/tapsfor",
        json={"reason": "Konkurs\x00bo"},
    )
    assert wo.status_code == 201, wo.text
    voucher_id = wo.json()["voucher_id"]

    async def _check_wo(db: AsyncSession) -> str:
        tx = await db.scalar(select(Transaction).where(Transaction.id == voucher_id))
        assert tx is not None
        return tx.description or ""

    desc = _run_in_db(database_url, _check_wo)
    assert "\x00" not in desc
    assert "Konkursbo" in desc
