"""Pass-1 audit regression tests for be-faktura-portal-recurring.

Covers:
- Domain-layer monetary ceiling and finiteness guards (payments, refunds, reminders, recurring)
- PostgreSQL FOR NO KEY UPDATE (key_share=True) on Company locks in auto-purring paths
- FX partial credit-note refund 1-øre reservation on 1500 Kundefordringer
- Foreign-currency reminder PDF & email currency + IBAN/BIC formatting
- Public portal closed-company 404 isolation, English quote subtitles, and revocation re-check
- Extra attachment filename/description control-char sanitization and email URL scheme guard
- Manual batch purring post-rollback company refresh and per-email rate-limit enforcement
- Missing archived reminder PDF -> 404 ReminderNotFoundError
- Recurring schedule date year bounds (2000..2100), overflow-safe schedule, and stale-failure guard
- Customer group IntegrityError race handling
"""

from __future__ import annotations

import asyncio
import inspect
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from myntos.api.v1.dokument_portal import mass_purring as mass_purring_api
from myntos.auth.rate_limit import DocumentEmailRateLimitedError
from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import portal_delivery, portal_email, reminders_pdf
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import reminders as reminder_service
from myntos.domain.faktura.errors import (
    InvalidDiscountError,
    InvalidLineError,
    InvalidRecurringInvoiceError,
    InvalidReminderError,
    ReminderNotFoundError,
)
from myntos.domain.faktura.mass import _auto_purring_sweeper, auto_purring
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    RecurringAutomationMode,
    RecurringInterval,
    RecurringInvoice,
    RecurringRunStatus,
    ReminderKind,
    SalesDocument,
)
from myntos.domain.faktura.portal_errors import (
    DuplicateCustomerGroupError,
    ShareLinkInactiveError,
    ShareLinkNotFoundError,
)
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentShareLink,
)
from myntos.domain.faktura.recurring.placeholders import upcoming_schedule
from myntos.domain.faktura.recurring.sweeper import _record_failed_attempt
from myntos.domain.faktura.service import LineInput
from myntos.domain.ledger.errors import InvalidAmountError
from myntos.domain.ledger.models import Company
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import write
from tests.test_faktura_api import create_draft, issue, signed_in_company

MINIMAL_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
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


# --- 1. Pending Handoff 1: Domain-layer monetary ceiling & finiteness guards ------------


def test_domain_payments_and_refunds_enforce_upper_money_ceiling(
    client: TestClient,
    database_url: str,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    inv = _create_issued_invoice(client, cid)
    pay_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "1000.00"},
    )
    assert pay_res.status_code == 201, pay_res.text

    cn_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={"note": "Full credit"},
    )
    assert cn_res.status_code == 201, cn_res.text
    cn = cn_res.json()

    inv2 = _create_issued_invoice(client, cid)

    async def _check(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        for bad in (Decimal("1e30"), Decimal("NaN"), Decimal("Infinity")):
            with pytest.raises(InvalidAmountError):
                await payment_service.register_payment(
                    db,
                    company=co,
                    document_pk=inv2["id"],
                    paid_on=TODAY,
                    amount=bad,
                )
            with pytest.raises(InvalidAmountError):
                await payment_service.register_credit_note_refund(
                    db,
                    company=co,
                    credit_note_pk=cn["id"],
                    refunded_on=TODAY,
                    amount=bad,
                )

    _run_in_db(database_url, _check)


def test_reminder_extreme_fee_and_nan_interest_override_refused_cleanly(
    client: TestClient,
    database_url: str,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    past = TODAY - timedelta(days=30)
    inv = _create_issued_invoice(
        client,
        cid,
        issue_date=past.isoformat(),
        delivery_date=past.isoformat(),
        due_date=(TODAY - timedelta(days=16)).isoformat(),
    )

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer/forhandsvis",
        json={"kind": "purring", "fee_amount": "1000000000000000000000000000"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "invalid_reminder"

    async def _check_nan(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        with pytest.raises(InvalidReminderError):
            await reminder_service.preview_reminder(
                db,
                company=co,
                document_pk=inv["id"],
                kind=ReminderKind.PURRING,
                include_interest=True,
                interest_rate_override=Decimal("NaN"),
            )

    _run_in_db(database_url, _check_nan)


def test_recurring_lines_and_discounts_enforce_money_bounds_and_date_range(
    client: TestClient,
    database_url: str,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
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
    assert setup.status_code == 200
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Test Kunde"},
    ).json()

    async def _check(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        await db.refresh(co, attribute_names=["bank_accounts"])

        # Extreme quantity / price / line total refused before saving lines_json.
        with pytest.raises(InvalidLineError):
            await recurring_service.create_recurring(
                db,
                company=co,
                party_id=party["id"],
                title="Overflow line",
                interval=RecurringInterval.MAANEDLIG,
                next_issue_date=TODAY,
                lines=[
                    LineInput(
                        description="Huge",
                        quantity=Decimal("100000000000"),
                        unit_price=Decimal("100000000000"),
                        tax_code="3",
                    )
                ],
            )
        # NaN or extreme document discount refused cleanly.
        with pytest.raises(InvalidDiscountError):
            await recurring_service.create_recurring(
                db,
                company=co,
                party_id=party["id"],
                title="Overflow discount",
                interval=RecurringInterval.MAANEDLIG,
                next_issue_date=TODAY,
                document_discount_amount=Decimal("1e25"),
                lines=[
                    LineInput(
                        description="Ok",
                        quantity=Decimal("1"),
                        unit_price=Decimal("100.00"),
                        tax_code="3",
                    )
                ],
            )
        # Out-of-range year 9999 refused with 422 instead of OverflowError 500.
        with pytest.raises(InvalidRecurringInvoiceError):
            await recurring_service.create_recurring(
                db,
                company=co,
                party_id=party["id"],
                title="Far future",
                interval=RecurringInterval.MAANEDLIG,
                next_issue_date=date(9999, 12, 31),
                lines=[
                    LineInput(
                        description="Ok",
                        quantity=Decimal("1"),
                        unit_price=Decimal("100.00"),
                        tax_code="3",
                    )
                ],
            )

    _run_in_db(database_url, _check)

    # Defensive guard in upcoming_schedule never raises OverflowError near date.max.
    runs = upcoming_schedule(
        start_date=date(9999, 12, 25),
        interval=RecurringInterval.MAANEDLIG,
        payment_terms_days=14,
        count=4,
    )
    assert len(runs) >= 1
    assert runs[0].due_date == date.max


# --- 2. Pending Handoff 2: FOR NO KEY UPDATE (key_share=True) on Company locks ----------


def test_auto_purring_company_locks_use_for_no_key_update() -> None:
    for fn in (
        auto_purring.upsert_auto_purring_plan,
        _auto_purring_sweeper._run_manual_auto_purring,
        mass_purring_api.update_purreplan,
    ):
        src = inspect.getsource(fn)
        assert "Company.id" in src
        assert "with_for_update(key_share=True)" in src
        assert "Company.id == " in src
        # Ensure no bare Company.id ... with_for_update() remains in these functions.
        assert "select(Company.id).where(Company.id == company.id).with_for_update()" not in src
        assert (
            "select(Company.id).where(Company.id == context.company.id).with_for_update()"
            not in src
        )


# --- 3. FX partial credit-note refund 1-øre reservation ---------------------------------


def test_fx_partial_credit_note_refund_reserves_one_ore_and_completes_cleanly(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    # Low unit exchange rate (e.g. JPY at 0.07 NOK/JPY): 100 JPY = 7.00 NOK.
    inv = _create_issued_invoice(
        client,
        cid,
        buyer_name="Tokyo Corp",
        buyer_is_business=False,
        currency_code="JPY",
        exchange_rate="0.070000",
        exchange_rate_date=TODAY.isoformat(),
        lines=[
            {
                "description": "Export",
                "quantity": "1",
                "unit_price": "100.00",
                "tax_code": "5",
            }
        ],
    )
    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "paid_nok": "7.00", "settled_foreign_amount": "100.00"},
    )
    assert pay.status_code == 201, pay.text

    cn_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={"note": "Refund"},
    )
    assert cn_resp.status_code == 201, cn_resp.text
    cn = cn_resp.json()

    # First partial refund of 0.05 JPY: 0.05 * 0.07 = 0.0035 -> rounds to 0.00 NOK without floor.
    # With 1-øre floor, settled_credit_nok becomes 0.01 NOK instead of raising InvalidAmountError.
    ref1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn['id']}/refusjon",
        json={
            "refunded_on": TODAY.isoformat(),
            "paid_nok": "0.05",
            "settled_foreign_amount": "0.05",
        },
    )
    assert ref1.status_code == 201, ref1.text

    # Second partial refund of 99.90 JPY: 99.90 * 0.07 = 6.993 -> 6.99 NOK == remaining 6.99 NOK.
    # Must reserve 0.01 NOK so final 0.05 JPY refund is not stranded with settled_credit_nok == 0.
    ref2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn['id']}/refusjon",
        json={
            "refunded_on": TODAY.isoformat(),
            "paid_nok": "6.90",
            "settled_foreign_amount": "99.90",
        },
    )
    assert ref2.status_code == 201, ref2.text

    # Final refund of remaining 0.05 JPY succeeds and clears remaining_refundable cleanly to 0.
    ref3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{cn['id']}/refusjon",
        json={
            "refunded_on": TODAY.isoformat(),
            "paid_nok": "0.05",
            "settled_foreign_amount": "0.05",
        },
    )
    assert ref3.status_code == 201, ref3.text
    assert Decimal(str(ref3.json()["remaining_refundable"])) == Decimal("0.00")


# --- 4. Foreign-currency reminder PDF & email currency + IBAN/BIC -----------------------


def test_foreign_currency_reminder_pdf_and_email_use_invoice_currency() -> None:
    company = Company(name="Nordic Export AS", email="billing@nordic.no")
    doc = SalesDocument(
        id=42,
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0042",
        currency_code="EUR",
        language="nb",
        issue_date=date(2026, 3, 1),
        due_date=date(2026, 3, 15),
        seller_name="Nordic Export AS",
        seller_bank_account="12345678903",
        seller_iban="NO9386011117947",
        seller_bic="DNBANOKKXXX",
        buyer_name="Berlin GmbH",
    )

    pdf_nb = reminders_pdf.render_reminder(
        document=doc,
        kind=ReminderKind.BETALINGSPAMINNELSE,
        sequence_no=1,
        sent_date=date(2026, 3, 25),
        new_due_date=date(2026, 4, 1),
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
    assert b"EUR 1 000,00" in pdf_nb
    assert b"Bel\xf8p EUR" in pdf_nb
    assert b"Bel\xf8p NOK" not in pdf_nb
    assert b"1 000,00 kr" not in pdf_nb

    lang_nb, _subj_nb, _head_nb, lines_nb = portal_delivery._purring_email_metadata(
        company,
        doc,
        kind=ReminderKind.BETALINGSPAMINNELSE,
        sequence_no=1,
        total_amount=Decimal("1000.00"),
        new_due_date=date(2026, 4, 1),
    )
    assert lang_nb == "nb"
    assert any("EUR 1 000,00" in line for line in lines_nb)
    assert any("IBAN:" in line for line in lines_nb)
    assert any("BIC/SWIFT: DNBANOKKXXX" in line for line in lines_nb)

    doc.language = "en"
    lang_en, _subj_en, _head_en, lines_en = portal_delivery._purring_email_metadata(
        company,
        doc,
        kind=ReminderKind.BETALINGSPAMINNELSE,
        sequence_no=1,
        total_amount=Decimal("1000.00"),
        new_due_date=date(2026, 4, 1),
    )
    assert lang_en == "en"
    assert any("Total due: EUR 1 000,00" in line for line in lines_en)


# --- 5. Public portal closed-company 404, English quote subtitle, revocation race -------


def test_public_portal_closed_company_404_and_english_quote_subtitle(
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
            "buyer_name": "Acme London Ltd",
            "language": "en",
            "lines": [
                {
                    "description": "Consulting",
                    "quantity": "1",
                    "unit_price": "5000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert quote.status_code == 201, quote.text
    qid = quote.json()["id"]

    link_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "tilbud", "quote_id": qid},
    )
    assert link_resp.status_code == 201, link_resp.text
    link_id = link_resp.json()["id"]
    token = link_resp.json()["token"]

    pub = client.get(f"/api/v1/vis-dokument/{token}")
    assert pub.status_code == 200, pub.text
    assert pub.json()["document_subtitle"] == "Quote"
    assert pub.json()["view_count"] == 1

    # Revoke the link, then close the company -> closed company MUST return 404 (never 400).
    rev = write(client, "DELETE", f"/api/v1/companies/{cid}/utsendelse/delingslenker/{link_id}")
    assert rev.status_code == 204
    assert client.get(f"/api/v1/vis-dokument/{token}").status_code == 400

    async def _close_company(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        co.closed_at = utc_now()

    _run_in_db(database_url, _close_company)

    closed_resp = client.get(f"/api/v1/vis-dokument/{token}")
    assert closed_resp.status_code == 404
    assert closed_resp.json()["code"] == "share_link_not_found"

    # Active link on a closed company also returns 404 and never increments view_count.
    async def _unrevoke_and_check(db: AsyncSession) -> int:
        row = await db.get(DocumentShareLink, link_id)
        assert row is not None
        row.revoked_at = None
        await db.flush()
        with pytest.raises(ShareLinkNotFoundError):
            await portal_service.get_public_document(db, token, record_view=True)
        await db.refresh(row)
        return row.view_count

    views_after = _run_in_db(database_url, _unrevoke_and_check)
    assert views_after == 1


def test_respond_to_public_quote_rejects_revoked_link(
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
            "buyer_name": "Kunde AS",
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
    write(client, "DELETE", f"/api/v1/companies/{cid}/utsendelse/delingslenker/{link['id']}")

    async def _try_accept(db: AsyncSession) -> None:
        with pytest.raises(ShareLinkInactiveError):
            await portal_service.respond_to_public_quote(
                db,
                link["token"],
                action="aksepter",
                signer_name="Kari",
                expected_fingerprint=fp,
            )

    _run_in_db(database_url, _try_accept)


# --- 6. Attachment control-char sanitization & email URL scheme guard -------------------


def test_extra_attachment_sanitizes_control_chars_and_dot_segments(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(client, cid)

    up1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{draft['id']}/vedlegg",
        files={"file": ("faktura\r\nBcc: evil@evil.com.pdf", MINIMAL_PDF, "application/pdf")},
        data={"description": "Linje1\r\nBcc: evil\x00test"},
    )
    assert up1.status_code == 201, up1.text
    body1 = up1.json()
    assert "\r" not in body1["filename"]
    assert "\n" not in body1["filename"]
    assert "\r" not in (body1["description"] or "")
    assert "\n" not in (body1["description"] or "")
    assert "\x00" not in (body1["description"] or "")

    up2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/faktura/{draft['id']}/vedlegg",
        files={"file": ("..", MINIMAL_PDF, "application/pdf")},
    )
    assert up2.status_code == 201, up2.text
    assert up2.json()["filename"] == "vedlegg.pdf"


def test_compose_email_bodies_blocks_non_http_portal_url_schemes() -> None:
    text_bad, html_bad = portal_email.compose_email_bodies(
        heading="Faktura 1",
        seller_name="Test AS",
        summary_lines=["Beløp: 100,00 kr"],
        custom_message=None,
        portal_url="javascript:alert(1)",
    )
    assert "javascript:" not in html_bad
    assert "javascript:" not in text_bad
    assert "<a href=" not in html_bad

    _text_ok, html_ok = portal_email.compose_email_bodies(
        heading="Faktura 1",
        seller_name="Test AS",
        summary_lines=["Beløp: 100,00 kr"],
        custom_message=None,
        portal_url="https://myntos.no/vis-dokument/#token=abc",
    )
    assert 'href="https://myntos.no/vis-dokument/#token=abc"' in html_ok


# --- 7. Manual batch purring post-rollback company refresh & per-email rate limit -------


def test_manual_purring_phase2_refreshes_company_after_rollback_and_honors_rate_limit(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    past = TODAY - timedelta(days=30)
    due = TODAY - timedelta(days=20)
    inv1 = _create_issued_invoice(
        client,
        cid,
        buyer_name="Kunde 1 AS",
        issue_date=past.isoformat(),
        delivery_date=past.isoformat(),
        due_date=due.isoformat(),
    )
    inv2 = _create_issued_invoice(
        client,
        cid,
        buyer_name="Kunde 2 AS",
        issue_date=past.isoformat(),
        delivery_date=past.isoformat(),
        due_date=due.isoformat(),
    )
    inv3 = _create_issued_invoice(
        client,
        cid,
        buyer_name="Kunde 3 AS",
        issue_date=past.isoformat(),
        delivery_date=past.isoformat(),
        due_date=due.isoformat(),
    )

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.tem.scaleway.com")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@post.myntos.no")
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda _msg, _s: None)

    storage = LocalDocumentStorage(tmp_path / "bilag")
    call_count = 0
    orig_send = portal_service.send_company_document_email

    async def _flaky_send(db: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise RuntimeError("transient smtp client boom")
        return await orig_send(db, *args, **kwargs)

    monkeypatch.setattr(portal_service, "send_company_document_email", _flaky_send)

    # Allow the 2nd email (enum_idx=1) and rate-limit the 3rd email (enum_idx=2).
    rate_calls = 0

    def _rate_limit() -> None:
        nonlocal rate_calls
        rate_calls += 1
        if rate_calls >= 2:
            raise DocumentEmailRateLimitedError("for mange dokument-e-poster")

    async def _run(db: AsyncSession) -> mass_service.AutoPurringRunResult:
        co = await db.get(Company, cid)
        assert co is not None
        return await mass_service.run_due_auto_purring(
            db,
            storage,
            company=co,
            document_ids=[inv1["id"], inv2["id"], inv3["id"]],
            recipient_emails={
                inv1["id"]: "a@kunde.no",
                inv2["id"]: "b@kunde.no",
                inv3["id"]: "c@kunde.no",
            },
            send_emails=True,
            manual=True,
            email_rate_limit_check=_rate_limit,
        )

    result = _run_in_db(database_url, _run)
    assert len(result.created) == 3
    # Item 1 failed & rolled back; Item 2 STILL succeeded (company refreshed, no MissingGreenlet);
    # Item 3 was stopped by per-email rate limit without calling transport.
    assert result.created[0].email_sent is False
    assert result.created[1].email_sent is True
    assert result.created[2].email_sent is False
    assert result.created[2].email_error == "for mange dokument-e-poster"
    assert call_count == 2


# --- 8. Missing archived reminder PDF -> 404 ReminderNotFoundError ----------------------


def test_missing_reminder_pdf_blob_returns_404_not_500(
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
        issue_date=past.isoformat(),
        delivery_date=past.isoformat(),
        due_date=(TODAY - timedelta(days=20)).isoformat(),
    )
    rem = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer",
        json={"kind": "betalingspaminnelse"},
    )
    assert rem.status_code == 201, rem.text
    rem_id = rem.json()["id"]

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.tem.scaleway.com")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@post.myntos.no")
    empty_storage = LocalDocumentStorage(tmp_path / "empty-storage")

    async def _check(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        with pytest.raises(ReminderNotFoundError):
            await reminder_service.get_reminder_pdf(
                db, empty_storage, company=co, document_pk=inv["id"], reminder_id=rem_id
            )
        with pytest.raises(ReminderNotFoundError):
            await portal_service.send_company_document_email(
                db,
                empty_storage,
                company=co,
                document_kind=DocumentEmailKind.PURRING,
                document_ref_id=rem_id,
                recipient_email="kunde@kunde.no",
                include_pdf=True,
            )

    _run_in_db(database_url, _check)


# --- 9. Recurring sweeper stale-failure guard & CustomerGroup duplicate race ------------


def test_recurring_record_failed_attempt_does_not_clobber_advanced_template(
    client: TestClient,
    database_url: str,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@selger.no",
            "recurring_default_channel": "auto",
            "complete_recurring_setup": True,
        },
    )
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Abonnent AS"},
    ).json()
    tpl = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": party["id"],
            "title": "Drift",
            "interval": "maanedlig",
            "next_issue_date": (TODAY + timedelta(days=30)).isoformat(),
            "automation_mode": RecurringAutomationMode.AUTO_UTKAST.value,
            "lines": [
                {"description": "A", "quantity": "1", "unit_price": "100.00", "tax_code": "3"}
            ],
        },
    ).json()

    async def _verify() -> None:
        engine, sessions = _session_factory(database_url)
        try:
            async with sessions() as db:
                row = await db.get(RecurringInvoice, tpl["id"])
                assert row is not None
                row.last_run_status = RecurringRunStatus.SENDT.value
                await db.commit()

            # Simulate stale failure for an older scheduled_for date.
            await _record_failed_attempt(
                sessions,
                company_id=cid,
                template_id=tpl["id"],
                scheduled_for=TODAY,
                as_of=TODAY,
                stamp=utc_now(),
                error_message="stale failure",
            )
            async with sessions() as db:
                row = await db.get(RecurringInvoice, tpl["id"])
                assert row is not None
                assert row.last_run_status == RecurringRunStatus.SENDT.value
                assert row.last_attempt_on is None
        finally:
            await engine.dispose()

    asyncio.run(_verify())


def test_customer_group_duplicate_and_member_idempotency(
    client: TestClient,
    database_url: str,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Medlem AS"},
    ).json()

    async def _check(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        g = await mass_service.create_customer_group(db, company=co, name="VIP")
        with pytest.raises(DuplicateCustomerGroupError):
            await mass_service.create_customer_group(db, company=co, name="vip")
        updated = await mass_service.add_group_members(
            db, company=co, group_id=g.id, party_ids=[party["id"], party["id"]]
        )
        assert len(updated.members) == 1

    _run_in_db(database_url, _check)
