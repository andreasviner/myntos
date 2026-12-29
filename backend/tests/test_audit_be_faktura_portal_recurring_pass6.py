"""Pass-6 audit regression tests for be-faktura-portal-recurring.

Covers:
- Preserving non-Norwegian/foreign account identifiers and non-ASCII digits in
  format_norwegian_account, and formatting foreign IBANs (with optional BIC/SWIFT)
  under IBAN rather than Kontonummer/Account number in build_sample_email_preview
- Respecting active reminder new_due_date deadlines in auto-purring escalation
  (both betalingspaminnelse -> purring/inkassovarsel and extended purring -> inkassovarsel)
- Releasing read-only DB row locks before deleting unused pre-uploaded PDF blobs
  when all manual auto-purring candidates are skipped concurrently
- Capping proportional tapPåKrav VAT reclamation on partially paid + partially
  credited invoices at remaining uncredited output VAT (merverdiavgiftsloven § 4-7)
- Guarding get_public_document view_count UPDATE against concurrent share-link
  revocation and scoping settlements() credit_summaries lookup by company_id
"""

from __future__ import annotations

import asyncio
import importlib
from datetime import timedelta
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

from myntos.db.session import has_active_tx_locks
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import portal_email
from myntos.domain.faktura import reminders as reminder_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.logo import EmailLogoLayout
from myntos.domain.faktura.models import PdfStyle, ReminderKind
from myntos.domain.faktura.portal_errors import ShareLinkInactiveError
from myntos.domain.faktura.portal_models import DocumentShareLink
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


# --- 1. format_norwegian_account & build_sample_email_preview IBAN handling -------------


def test_format_norwegian_account_does_not_mangle_foreign_or_non_ascii_accounts() -> None:
    """Only genuine 11-digit ASCII Norwegian BBANs are formatted as XXXX.XX.XXXXX."""
    assert portal_email.format_norwegian_account("12345678903") == "1234.56.78903"
    assert portal_email.format_norwegian_account(" 1234.56.78903 ") == "1234.56.78903"
    assert portal_email.format_norwegian_account("1234 56 78903") == "1234.56.78903"
    # Foreign/alphanumeric accounts containing 11 digits must stay intact.
    assert portal_email.format_norwegian_account("SE12 ABCD 3456 7890 1") == "SE12 ABCD 3456 7890 1"
    assert portal_email.format_norwegian_account("ACC-12345678901") == "ACC-12345678901"
    assert (
        portal_email.format_norwegian_account("DE89370400440532013000") == "DE89370400440532013000"
    )
    assert portal_email.format_norwegian_account("١٢٣٤٥٦٧٨٩٠٣") == "١٢٣٤٥٦٧٨٩٠٣"


def test_build_sample_email_preview_formats_foreign_iban_instead_of_kontonummer() -> None:
    """Sample email preview renders foreign IBANs under IBAN (and BIC) in both nb and en."""
    preview_nb = portal_email.build_sample_email_preview(
        seller_name="Nordic Consulting AS",
        reply_to="faktura@nordic.no",
        document_number="2026-0042",
        issue_date=TODAY,
        bank_account="DE89370400440532013000",
        payment_reference=None,
        style=PdfStyle.STANDARD,
        logo_layout=EmailLogoLayout.NONE,
        logo=None,
        portal_base_url="https://myntos.no",
        language="nb",
        bic="COBADEFFXXX",
    )
    assert "IBAN: DE89 3704 0044 0532 0130 00" in preview_nb.text_body
    assert "BIC/SWIFT: COBADEFFXXX" in preview_nb.text_body
    assert "Kontonummer:" not in preview_nb.text_body

    preview_en = portal_email.build_sample_email_preview(
        seller_name="Nordic Consulting AS",
        reply_to="faktura@nordic.no",
        document_number="2026-0042",
        issue_date=TODAY,
        bank_account="DE89370400440532013000",
        payment_reference=None,
        style=PdfStyle.STANDARD,
        logo_layout=EmailLogoLayout.NONE,
        logo=None,
        portal_base_url="https://myntos.no",
        language="en",
        bic="COBADEFFXXX",
    )
    assert "IBAN: DE89 3704 0044 0532 0130 00" in preview_en.text_body
    assert "BIC/SWIFT: COBADEFFXXX" in preview_en.text_body
    assert "Account number:" not in preview_en.text_body

    # Domestic 11-digit Norwegian BBAN still uses Kontonummer / Account number.
    domestic_nb = portal_email.build_sample_email_preview(
        seller_name="Nordic Consulting AS",
        reply_to="faktura@nordic.no",
        document_number="2026-0043",
        issue_date=TODAY,
        bank_account="12345678903",
        payment_reference="123456789",
        style=PdfStyle.STANDARD,
        logo_layout=EmailLogoLayout.NONE,
        logo=None,
        portal_base_url="https://myntos.no",
        language="nb",
        iban="NO9312345678903",
        bic="DNBANOKKXXX",
    )
    assert "Kontonummer: 1234.56.78903" in domestic_nb.text_body
    assert "IBAN:" not in domestic_nb.text_body


# --- 2. Auto-purring respects active reminder payment deadlines -------------------------


def test_auto_purring_respects_active_reminder_new_due_date_before_escalating(
    client: TestClient,
    database_url: str,
) -> None:
    """Auto-purring must not escalate while a standing reminder's new_due_date is still open."""
    company = signed_in_company(client)
    cid = company["id"]

    # Case A: betalingspaminnelse sent 2 days ago with 7-day deadline (new_due_date = TODAY + 5)
    # on a 35-day overdue invoice -> must wait until TODAY + 5 before escalating to inkassovarsel.
    due_a = TODAY - timedelta(days=35)
    inv_a = _create_issued_invoice(
        client,
        cid,
        issue_date=(due_a - timedelta(days=14)).isoformat(),
        delivery_date=(due_a - timedelta(days=14)).isoformat(),
        due_date=due_a.isoformat(),
    )
    rem_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_a['id']}/purringer",
        json={
            "kind": "betalingspaminnelse",
            "sent_date": (TODAY - timedelta(days=2)).isoformat(),
            "new_due_date": (TODAY + timedelta(days=5)).isoformat(),
        },
    )
    assert rem_a.status_code == 201, rem_a.text

    # Case B: formal purring sent 16 days ago with a generous 25-day deadline
    # (new_due_date = TODAY + 9) on a 40-day overdue invoice -> even though 16 >= 14 days
    # passed since sent_date, auto-purring must wait until TODAY + 9 before inkassovarsel.
    due_b = TODAY - timedelta(days=40)
    inv_b = _create_issued_invoice(
        client,
        cid,
        issue_date=(due_b - timedelta(days=14)).isoformat(),
        delivery_date=(due_b - timedelta(days=14)).isoformat(),
        due_date=due_b.isoformat(),
    )
    rem_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_b['id']}/purringer",
        json={
            "kind": "purring",
            "sent_date": (TODAY - timedelta(days=16)).isoformat(),
            "new_due_date": (TODAY + timedelta(days=9)).isoformat(),
            "fee_amount": "38.00",
        },
    )
    assert rem_b.status_code == 201, rem_b.text

    async def _check(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        prev_today = await mass_service.preview_due_auto_purring(db, company=co, today=TODAY)
        ids_today = {item.document_id for item in prev_today.items}
        assert inv_a["id"] not in ids_today
        assert inv_b["id"] not in ids_today

        # Once inv_a's deadline arrives (TODAY + 5), inv_a escalates while inv_b still waits.
        prev_day5 = await mass_service.preview_due_auto_purring(
            db, company=co, today=TODAY + timedelta(days=5)
        )
        by_id_day5 = {item.document_id: item for item in prev_day5.items}
        assert inv_a["id"] in by_id_day5
        assert by_id_day5[inv_a["id"]].recommended_kind is ReminderKind.INKASSOVARSEL
        assert inv_b["id"] not in by_id_day5

        # Once inv_b's extended deadline arrives (TODAY + 9), inv_b escalates to inkassovarsel.
        prev_day9 = await mass_service.preview_due_auto_purring(
            db, company=co, today=TODAY + timedelta(days=9)
        )
        by_id_day9 = {item.document_id: item for item in prev_day9.items}
        assert inv_b["id"] in by_id_day9
        assert by_id_day9[inv_b["id"]].recommended_kind is ReminderKind.INKASSOVARSEL

    _run_in_db(database_url, _check)


# --- 3. Manual auto-purring releases DB locks before deleting unused PDF blobs ----------


def test_manual_auto_purring_releases_db_locks_before_deleting_unused_blobs_when_all_skipped(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When all manual purring candidates are skipped, unused blobs delete without DB locks."""
    company = signed_in_company(client)
    cid = company["id"]
    due = TODAY - timedelta(days=20)
    inv = _create_issued_invoice(
        client,
        cid,
        issue_date=(due - timedelta(days=14)).isoformat(),
        delivery_date=(due - timedelta(days=14)).isoformat(),
        due_date=due.isoformat(),
    )

    storage = LocalDocumentStorage(tmp_path / "purring-lock-free-cleanup")
    deleted_while_locked: list[bool] = []
    deleted_keys: list[str] = []
    engine, sessions = _session_factory(database_url)

    async def _run() -> None:
        try:
            async with sessions() as db:
                co = await db.get(Company, cid)
                assert co is not None

                orig_create_reminder = reminder_service.create_reminder
                orig_delete = storage.delete

                async def _pay_before_create(*args: Any, **kwargs: Any) -> Any:
                    # Simulate a concurrent payment that makes the invoice ineligible
                    # right after Phase 0 pre-uploaded the PDF blob.
                    async with sessions() as other_db:
                        other_co = await other_db.get(Company, cid)
                        assert other_co is not None
                        await payment_service.register_payment(
                            other_db,
                            company=other_co,
                            document_pk=inv["id"],
                            paid_on=TODAY,
                            amount=Decimal(inv["gross_total"]),
                            today=TODAY,
                        )
                        await other_db.commit()
                    return await orig_create_reminder(*args, **kwargs)

                async def _spy_delete(key: str) -> None:
                    deleted_while_locked.append(has_active_tx_locks(db))
                    deleted_keys.append(key)
                    await orig_delete(key)

                monkeypatch.setattr(reminder_service, "create_reminder", _pay_before_create)
                monkeypatch.setattr(storage, "delete", _spy_delete)

                result = await mass_service.run_due_auto_purring(
                    db,
                    storage,
                    company=co,
                    document_ids=[inv["id"]],
                    send_emails=False,
                    today=TODAY,
                    manual=True,
                )
                assert result.created == ()
                assert result.skipped_document_ids == (inv["id"],)
        finally:
            await engine.dispose()

    asyncio.run(_run())
    assert len(deleted_keys) == 1
    assert deleted_while_locked == [False]


# --- 4. Bad-debt write-off never reclaims more VAT than uncredited output VAT -----------


def test_write_off_caps_vat_reclamation_at_uncredited_output_vat_after_partial_credits_and_payment(
    client: TestClient,
) -> None:
    """Partial credit notes + partial payment cannot cause tapPåKrav to over-reclaim VAT."""
    company = signed_in_company(client)
    cid = company["id"]

    # Case A: 3.00 net + 0.75 VAT = 3.75 gross (25% VAT).
    # 3 partial credit notes of 0.98 net each -> 0.25 VAT each -> total credited 2.94 net,
    # 0.75 VAT (100% of invoiced VAT already refunded!), 3.69 gross; remaining 0.06 net, 0.00 VAT.
    inv_zero_rem_vat = _create_issued_invoice(
        client,
        cid,
        lines=[
            {
                "description": "Mva-tak test A",
                "quantity": "1",
                "unit_price": "3.00",
                "tax_code": "3",
            }
        ],
    )
    for idx in range(3):
        cn = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{inv_zero_rem_vat['id']}/kreditnota",
            json={
                "lines": [
                    {
                        "description": f"Delkredit {idx + 1}",
                        "quantity": "1",
                        "unit_price": "0.98",
                        "tax_code": "3",
                    }
                ]
            },
        )
        assert cn.status_code == 201, cn.text

    # Customer pays 0.01 kr so principal_loss = 0.05 (< uncredited_total 0.06).
    pay_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_zero_rem_vat['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "0.01"},
    )
    assert pay_a.status_code == 201, pay_a.text

    wo_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_zero_rem_vat['id']}/tapsfor",
        json={"written_off_on": TODAY.isoformat(), "reclaim_vat": True},
    )
    assert wo_a.status_code == 201, wo_a.text
    body_a = wo_a.json()
    assert Decimal(body_a["gross_written_off"]) == Decimal("0.05")
    assert Decimal(body_a["vat_reclaimed"]) == Decimal("0.00")
    assert Decimal(body_a["net_loss"]) == Decimal("0.05")
    assert body_a["vat_lines"] == []

    # Case B: 4.00 net + 1.00 VAT = 5.00 gross (25% VAT).
    # 3 partial credit notes of 0.98 net (0.25 VAT each) + 1 of 0.96 net (0.24 VAT)
    # -> credited 3.90 net, 0.99 VAT, 4.89 gross; remaining 0.10 net, 0.01 VAT (0.11 gross).
    # Partial payment 0.01 -> principal_loss = 0.10.
    # split_gross(0.10, 0.25) would reclaim 0.02 VAT, exceeding remaining uncredited 0.01 VAT!
    # Write-off must cap VAT at 0.01 (with 0.04 taxable basis) and route 0.05 to non-VAT 7830.
    inv_partial_cap = _create_issued_invoice(
        client,
        cid,
        lines=[
            {
                "description": "Mva-tak test B",
                "quantity": "1",
                "unit_price": "4.00",
                "tax_code": "3",
            }
        ],
    )
    for unit_price in ("0.98", "0.98", "0.98", "0.96"):
        cn = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{inv_partial_cap['id']}/kreditnota",
            json={
                "lines": [
                    {
                        "description": "Delkredit",
                        "quantity": "1",
                        "unit_price": unit_price,
                        "tax_code": "3",
                    }
                ]
            },
        )
        assert cn.status_code == 201, cn.text

    pay_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_partial_cap['id']}/innbetalinger",
        json={"paid_on": TODAY.isoformat(), "amount": "0.01"},
    )
    assert pay_b.status_code == 201, pay_b.text

    wo_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_partial_cap['id']}/tapsfor",
        json={"written_off_on": TODAY.isoformat(), "reclaim_vat": True},
    )
    assert wo_b.status_code == 201, wo_b.text
    body_b = wo_b.json()
    assert Decimal(body_b["gross_written_off"]) == Decimal("0.10")
    assert Decimal(body_b["vat_reclaimed"]) == Decimal("0.01")
    assert Decimal(body_b["net_loss"]) == Decimal("0.09")
    assert len(body_b["vat_lines"]) == 1
    assert Decimal(body_b["vat_lines"][0]["net_amount"]) == Decimal("0.04")
    assert Decimal(body_b["vat_lines"][0]["vat_amount"]) == Decimal("0.01")


# --- 5. Concurrent share-link revocation & company-scoped credit_summaries --------------


def test_get_public_document_refuses_concurrently_revoked_link_without_incrementing_views(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A link revoked concurrently before the view UPDATE fails 400 and keeps view_count == 0."""
    company = signed_in_company(client)
    cid = company["id"]
    inv = _create_issued_invoice(client, cid)

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "faktura", "sales_document_id": inv["id"]},
    )
    assert created.status_code == 201, created.text
    link_id = created.json()["id"]
    raw_token = created.json()["token"]

    engine, sessions = _session_factory(database_url)

    async def _run() -> int:
        try:
            async with sessions() as db:
                orig_load_company = portal_service._load_company_for_link

                async def _revoke_after_resolve(session: AsyncSession, company_id: int) -> Company:
                    co = await orig_load_company(session, company_id)
                    async with sessions() as other_db:
                        other_co = await other_db.get(Company, cid)
                        assert other_co is not None
                        await portal_service.revoke_share_link(
                            other_db, company=other_co, link_id=link_id
                        )
                        await other_db.commit()
                    return co

                monkeypatch.setattr(portal_service, "_load_company_for_link", _revoke_after_resolve)

                with pytest.raises(ShareLinkInactiveError):
                    await portal_service.get_public_document(db, raw_token, record_view=True)

            async with sessions() as verify_db:
                link_row = await verify_db.get(DocumentShareLink, link_id)
                assert link_row is not None
                assert link_row.revoked_at is not None
                return link_row.view_count
        finally:
            await engine.dispose()

    view_count = asyncio.run(_run())
    assert view_count == 0


def test_settlements_passes_company_id_to_credit_summaries(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """settlements() always scopes credit_summaries() explicitly by company.id."""
    company = signed_in_company(client)
    cid = company["id"]
    inv = _create_issued_invoice(client, cid)

    settlements_mod = importlib.import_module("myntos.domain.faktura.payments.settlements")
    seen_company_ids: list[int | None] = []
    orig_credit_summaries = settlements_mod.credit_summaries

    async def _spy_credit_summaries(
        db: AsyncSession, document_pks: Any, *, company_id: int | None = None
    ) -> Any:
        seen_company_ids.append(company_id)
        return await orig_credit_summaries(db, document_pks, company_id=company_id)

    monkeypatch.setattr(settlements_mod, "credit_summaries", _spy_credit_summaries)

    async def _check(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        doc = await faktura_service.get_document(db, company=co, document_pk=inv["id"])
        res = await payment_service.settlement_of(db, company=co, document=doc)
        assert res is not None

    _run_in_db(database_url, _check)
    assert seen_company_ids == [cid]
