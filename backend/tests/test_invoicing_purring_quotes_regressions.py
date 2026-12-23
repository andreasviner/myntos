"""Regression tests for Dec 23 review items covering invoicing, auto-purring,
mass invoicing, recurring invoices, quotes, prepaid EHF, hours, leases, and dues.

Items covered:
- #1: Auto-purring email-delivery gate, progressive notice sequence, missing-email
      reporting, and O(1) batch reminder loading (eliminating N+1 queries).
- #6: Party.is_business exposure and per-customer buyer_is_business resolution +
      persistence in mass invoicing.
- #7 & Sec. 7: Recurring e-invoice Peppol SMP failure deferral, EHF timeout
      classification (preventing blind double-send), and EHF monthly quota accounting.
- #9b: Inkassosats 2027+ provisional flag and warning.
- #20: Prepaid EHF applies PrepaidAmount onto 2400 while preserving full TaxInclusiveAmount
       cost/VAT and exposes prepaid_amount / payable_amount on inbox and AP responses.
- #21: Resuming paused recurring template advances next_issue_date forward (with opt-in
       catch_up_missed) and background sweeps never blast multiple back-dated periods.
- #22b: Reverse-charge sales invoices book under SAF-T/MVA VAT code 51 (not code 3 rate 0).
- #28: Quote content_fingerprint / expected_fingerprint TOCTOU guard, post-acceptance
       immutability, and resetting quote state when a converted draft invoice is deleted.
- Sec. 7: Full credit note unlocks billed TimeEntry rows and reverses booked reminder
          fees/interest on 1500; lease rent generator blocks duplicates and ended leases;
          association dues generator blocks duplicate member+year drafts.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from email.message import EmailMessage
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core import doc_mail
from myntos.domain.faktura import compliance
from myntos.domain.faktura import mass as mass_service
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura import reminders as reminder_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import (
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    RecurringRunStatus,
    RecurringRunTrigger,
    ReminderKind,
)
from myntos.domain.faktura.payments import today_in_norway
from myntos.domain.faktura.recurring import runner as recurring_runner
from myntos.domain.faktura.service import LineInput
from myntos.domain.ledger.models import Company
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.errors import AlreadySentError, EhfMonthlyLimitError
from myntos.domain.peppol.models import PeppolRegistration, TransmissionStatus
from myntos.integrations import ademico, peppol_smp
from tests.conftest import (
    _SAMPLE_INCOMING_EHF,
    insert_incoming_ehf,
    verify_latest_email,
    write,
)
from tests.test_faktura_api import create_draft, issue, signed_in_company

TODAY = today_in_norway()
THIS_YEAR = TODAY.year
CUSTOMER_ORG_1 = "915933149"
CUSTOMER_ORG_2 = "982463718"


def _trial_balance(client: TestClient, company_id: int, year: int) -> dict[str, Decimal]:
    res = client.get(
        f"/api/v1/companies/{company_id}/regnskap/saldobalanse",
        params={"aar": year},
    )
    assert res.status_code == 200, res.text
    return {row["account_number"]: Decimal(row["closing_balance"]) for row in res.json()["rows"]}


def _create_party(
    client: TestClient,
    company_id: int,
    *,
    party_type: str = "kunde",
    name: str,
    orgnr: str | None = None,
    is_business: bool | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "party_type": party_type,
        "name": name,
        "address_line": "Storgata 1",
        "postal_code": "0155",
        "city": "Oslo",
    }
    if orgnr is not None:
        payload["orgnr"] = orgnr
    if is_business is not None:
        payload["is_business"] = is_business
    res = write(client, "POST", f"/api/v1/companies/{company_id}/parties", json=payload)
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _enable_eea_smtp(monkeypatch: pytest.MonkeyPatch, *, fail: bool = False) -> list[EmailMessage]:
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea-test.eu")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos-eea.no")
    captured: list[EmailMessage] = []

    def _deliver(message: EmailMessage, _settings: doc_mail.EeaDocMailSettings) -> None:
        if fail:
            raise OSError("EEA relay rejected delivery")
        captured.append(message)

    monkeypatch.setattr(doc_mail, "_deliver_smtp", _deliver)
    return captured


# --- #1: Auto-purring delivery gate, progressive sequence & N+1 elimination -------------


def test_auto_purring_sweep_refuses_unsent_reminders_and_reports_missing_emails(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    # Create two overdue invoices (20 days overdue so formal purring with fee is due).
    due_date = date(THIS_YEAR, 1, 2)
    issue_date = date(THIS_YEAR, 1, 1)
    sweep_today = date(THIS_YEAR, 1, 22)

    inv_with_email = issue(
        client,
        cid,
        create_draft(
            client,
            cid,
            buyer_name="Kunde Med Epost AS",
            buyer_is_business=False,
            issue_date=issue_date.isoformat(),
            delivery_date=issue_date.isoformat(),
            due_date=due_date.isoformat(),
        )["id"],
    ).json()
    inv_no_email = issue(
        client,
        cid,
        create_draft(
            client,
            cid,
            buyer_name="Kunde Uten Epost AS",
            buyer_is_business=False,
            issue_date=issue_date.isoformat(),
            delivery_date=issue_date.isoformat(),
            due_date=due_date.isoformat(),
        )["id"],
    ).json()

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage_factory = client.app.dependency_overrides[get_document_storage]  # type: ignore[attr-defined]

    # 1. Plan enabled with auto_email_via_eea=False -> sweep must create 0 reminders and 0 fees!
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/utsendelse/purreplan",
            json={
                "enabled": True,
                "reminder_days_after_due": 7,
                "purring_days_after_due": 15,
                "inkassovarsel_days_after_due": 30,
                "include_default_interest": True,
                "auto_email_via_eea": False,
            },
        ).status_code
        == 200
    )
    res_off = asyncio.run(
        mass_service.sweep_due_auto_purring(sessions, storage_factory, today=sweep_today)
    )
    assert res_off.reminders_created == 0
    assert res_off.skipped_email_disabled == 1
    assert (
        client.get(f"/api/v1/companies/{cid}/faktura/{inv_with_email['id']}/purringer").json()[
            "reminders"
        ]
        == []
    )

    # 2. Enable auto_email_via_eea=True, but EEA mail NOT configured -> still 0 reminders!
    assert (
        write(
            client,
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
        ).status_code
        == 200
    )
    res_unconf = asyncio.run(
        mass_service.sweep_due_auto_purring(sessions, storage_factory, today=sweep_today)
    )
    assert res_unconf.reminders_created == 0
    assert res_unconf.skipped_email_disabled == 1

    # 3. Configure EEA mail and send the original invoice email ONLY for inv_with_email.
    verify_latest_email(client)
    sent_mails = _enable_eea_smtp(monkeypatch, fail=False)
    mail_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": inv_with_email["id"],
            "recipient_email": "faktura@kundemed.no",
        },
    )
    assert mail_resp.status_code == 201, mail_resp.text
    sent_mails.clear()

    # 4. If SMTP fails during sweep -> savepoint rolls back: 0 reminders, 0 fee vouchers!
    _enable_eea_smtp(monkeypatch, fail=True)
    res_fail = asyncio.run(
        mass_service.sweep_due_auto_purring(sessions, storage_factory, today=sweep_today)
    )
    assert res_fail.reminders_created == 0
    assert res_fail.emails_sent == 0
    assert res_fail.skipped_missing_email == 1
    assert (
        client.get(f"/api/v1/companies/{cid}/faktura/{inv_with_email['id']}/purringer").json()[
            "reminders"
        ]
        == []
    )
    tb_after_fail = _trial_balance(client, cid, THIS_YEAR)
    assert tb_after_fail.get("3900", Decimal("0.00")) == Decimal("0.00")
    assert tb_after_fail.get("8050", Decimal("0.00")) == Decimal("0.00")

    # 5. With working SMTP -> ONLY inv_with_email gets reminder & fee; inv_no_email is skipped!
    sent_mails = _enable_eea_smtp(monkeypatch, fail=False)
    res_ok = asyncio.run(
        mass_service.sweep_due_auto_purring(sessions, storage_factory, today=sweep_today)
    )
    assert res_ok.reminders_created == 1
    assert res_ok.emails_sent == 1
    assert res_ok.skipped_missing_email == 1
    assert len(sent_mails) == 1
    assert sent_mails[0]["To"] == "faktura@kundemed.no"

    rem_emailed = client.get(
        f"/api/v1/companies/{cid}/faktura/{inv_with_email['id']}/purringer"
    ).json()["reminders"]
    rem_missing = client.get(
        f"/api/v1/companies/{cid}/faktura/{inv_no_email['id']}/purringer"
    ).json()["reminders"]
    assert len(rem_emailed) == 1
    assert rem_emailed[0]["kind"] == "purring"
    assert len(rem_missing) == 0


def test_auto_purring_progressive_sequence_and_batch_preview_query_count(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    issue_date = date(THIS_YEAR, 1, 1)
    due_date = date(THIS_YEAR, 1, 2)

    # Create 6 invoices that are 40 days overdue with 0 prior reminders.
    doc_ids = []
    for idx in range(6):
        inv = issue(
            client,
            cid,
            create_draft(
                client,
                cid,
                buyer_name=f"Kunde {idx} AS",
                buyer_is_business=False,
                issue_date=issue_date.isoformat(),
                delivery_date=issue_date.isoformat(),
                due_date=due_date.isoformat(),
            )["id"],
        ).json()
        doc_ids.append(inv["id"])

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]
    day_40 = due_date + timedelta(days=40)

    async def _run_check() -> tuple[int, list[ReminderKind], ReminderKind]:
        async with sessions() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            sync_engine = db.get_bind()
            reminder_selects = 0

            def _count_sql(
                _conn: Any,
                _cursor: Any,
                statement: str,
                _params: Any,
                _ctx: Any,
                _execmany: Any,
            ) -> None:
                nonlocal reminder_selects
                if "FROM invoice_reminder" in statement:
                    reminder_selects += 1

            sa.event.listen(sync_engine, "before_cursor_execute", _count_sql)
            try:
                preview = await mass_service.preview_due_auto_purring(
                    db, company=comp, today=day_40
                )
            finally:
                sa.event.remove(sync_engine, "before_cursor_execute", _count_sql)

            first_kinds = [item.recommended_kind for item in preview.items]

            # Issue the first purring on doc_ids[0], then 14 days later inkassovarsel is due.
            await reminder_service.create_reminder(
                db,
                storage,
                company=comp,
                document_pk=doc_ids[0],
                kind=ReminderKind.PURRING,
                sent_date=day_40,
                today=day_40,
            )
            later_preview = await mass_service.preview_due_auto_purring(
                db, company=comp, today=day_40 + timedelta(days=14)
            )
            next_for_first = next(
                item.recommended_kind
                for item in later_preview.items
                if item.document_id == doc_ids[0]
            )
            return reminder_selects, first_kinds, next_for_first

    reminder_selects, first_kinds, next_for_first = asyncio.run(_run_check())
    # Single batched SQL query regardless of having 6 overdue invoices!
    assert reminder_selects == 1
    # Zero prior reminders NEVER jumps directly to inkassovarsel; starts at purring!
    assert len(first_kinds) == 6
    assert all(k is ReminderKind.PURRING for k in first_kinds)
    # After formal purring + 14 days, inkassovarsel becomes recommended.
    assert next_for_first is ReminderKind.INKASSOVARSEL


# --- #6: Party.is_business and per-customer mass invoicing resolution -------------------


def test_party_is_business_and_mass_invoicing_private_customer_resolution(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    c_org = _create_party(client, cid, name="Bedrift Med Orgnr AS", orgnr=CUSTOMER_ORG_1)
    assert c_org["is_business"] is True

    c_priv_saved = _create_party(client, cid, name="Ola Privat", orgnr=None, is_business=False)
    assert c_priv_saved["is_business"] is False

    c_priv_override = _create_party(client, cid, name="Kari Medlem", orgnr=None)
    assert c_priv_override["is_business"] is None

    c_unknown = _create_party(client, cid, name="Uklassifisert Konsulent", orgnr=None)
    assert c_unknown["is_business"] is None

    # PATCH party without is_business preserves stored False; explicit PATCH updates it.
    patched_keep = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{c_priv_saved['id']}",
        json={
            "name": "Ola Privatperson",
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
        },
    )
    assert patched_keep.status_code == 200
    assert patched_keep.json()["is_business"] is False

    group = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper",
        json={"name": "Blandet gruppe", "default_payment_terms_days": 14},
    ).json()
    add = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper/{group['id']}/medlemmer",
        json={
            "party_ids": [
                c_org["id"],
                c_priv_saved["id"],
                c_priv_override["id"],
                c_unknown["id"],
            ]
        },
    )
    assert add.status_code == 200

    # Mass invoice with per-customer override for c_priv_override (and attempted False for c_org).
    mass = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper/{group['id']}/massefakturer",
        json={
            "customer_buyer_is_business": {
                str(c_priv_override["id"]): False,
                str(c_org["id"]): False,
            },
            "lines": [
                {
                    "description": "Medlemsavgift",
                    "quantity": "1",
                    "unit_price": "500.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert mass.status_code == 201, mass.text
    drafts_by_party = {item["party_id"]: item for item in mass.json()["drafts"]}

    # Precedence verification:
    assert drafts_by_party[c_org["id"]]["buyer_is_business"] is True  # orgnr always wins
    assert drafts_by_party[c_priv_saved["id"]]["buyer_is_business"] is False  # stored False
    assert drafts_by_party[c_priv_override["id"]]["buyer_is_business"] is False  # per-cust map
    assert drafts_by_party[c_unknown["id"]]["buyer_is_business"] is True  # safe default B2B

    # Per-customer answer was remembered onto Party.is_business!
    reloaded = client.get(f"/api/v1/companies/{cid}/parties/{c_priv_override['id']}").json()
    assert reloaded["is_business"] is False

    # Private drafts pass 2027 compliance with zero blocking buyer_orgnr errors!
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _check_2027(doc_id: int) -> list[str]:
        async with sessions() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            doc = await faktura_service.get_document(db, company=comp, document_pk=doc_id)
            return [
                v.field
                for v in compliance.check(doc, today=date(2027, 1, 15))
                if v.severity is compliance.Severity.BLOKKERENDE
            ]

    assert "buyer_orgnr" not in asyncio.run(
        _check_2027(drafts_by_party[c_priv_saved["id"]]["document_id"])
    )
    assert "buyer_orgnr" not in asyncio.run(
        _check_2027(drafts_by_party[c_priv_override["id"]]["document_id"])
    )
    assert "buyer_orgnr" in asyncio.run(
        _check_2027(drafts_by_party[c_unknown["id"]]["document_id"])
    )


# --- #7 & Sec. 7: Recurring Peppol SMP outage deferral, timeout & EHF quota -------------


def _setup_recurring_peppol_company(
    client: TestClient, *, channel: RecurringDeliveryChannel
) -> tuple[int, int]:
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
    party = _create_party(client, cid, name="Bedriftskunde AS", orgnr=CUSTOMER_ORG_1)
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _seed() -> int:
        async with sessions() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            db.add(
                PeppolRegistration(
                    company_id=comp.id,
                    remote_company_id="remote-123",
                    orgnr=comp.orgnr,
                    verified_at=datetime(THIS_YEAR, 1, 1, tzinfo=UTC),
                )
            )
            tpl = await recurring_service.create_recurring(
                db,
                company=comp,
                party_id=party["id"],
                title="Fast avtale",
                interval=RecurringInterval.MAANEDLIG,
                next_issue_date=date(2027, 2, 1),
                lines=[
                    LineInput(
                        description="Abonnement {periode}",
                        quantity=Decimal("1"),
                        unit_code="MON",
                        unit_price=Decimal("2000.00"),
                        tax_code="3",
                    )
                ],
                automation_mode=RecurringAutomationMode.AUTO_SEND,
                delivery_channel=channel,
                recipient_email="regnskap@bedriftskunde.no",
                buyer_is_business=True,
            )
            await db.commit()
            return tpl.id

    return cid, asyncio.run(_seed())


def test_recurring_auto_channel_defers_on_peppol_smp_failure_instead_of_pdf_fallback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid, tpl_id = _setup_recurring_peppol_company(client, channel=RecurringDeliveryChannel.AUTO)
    captured_emails = _enable_eea_smtp(monkeypatch, fail=False)
    monkeypatch.setattr(ademico, "is_configured", lambda: True)

    async def _smp_down(_orgnr: str, *, credit_note: bool = False) -> bool:
        raise peppol_smp.SmpLookupError("ELMA timeout")

    monkeypatch.setattr(peppol_smp, "can_receive", _smp_down)

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage_factory = client.app.dependency_overrides[get_document_storage]  # type: ignore[attr-defined]
    summary = asyncio.run(
        recurring_runner.sweep_due_automated(sessions, storage_factory, today=date(2027, 2, 1))
    )
    # Must NOT fall back to emailing a PDF and must NOT consume an invoice number!
    assert summary.invoices_sent == 0
    assert summary.failed == 1
    assert captured_emails == []
    assert client.get(f"/api/v1/companies/{cid}/faktura").json() == []
    tpl_resp = client.get(f"/api/v1/companies/{cid}/faste-fakturaer").json()
    tpl = next(t for t in tpl_resp if t["id"] == tpl_id)
    assert tpl["next_issue_date"] == "2027-02-01"


def test_recurring_ehf_timeout_classified_uncertain_blocks_double_send_and_records_quota(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid, tpl_id = _setup_recurring_peppol_company(client, channel=RecurringDeliveryChannel.EHF)
    monkeypatch.setattr(ademico, "is_configured", lambda: True)

    async def _smp_yes(_orgnr: str, *, credit_note: bool = False) -> bool:
        return True

    async def _send_timeout(*_args: object, **_kwargs: object) -> object:
        raise ademico.SendTimedOutError("access point read timeout")

    usage_recorded: list[int] = []

    async def _track_usage(_db: AsyncSession, *, company_id: int) -> None:
        usage_recorded.append(company_id)

    monkeypatch.setattr(peppol_smp, "can_receive", _smp_yes)
    monkeypatch.setattr(ademico, "send", _send_timeout)
    monkeypatch.setattr(ext, "record_peppol_ehf_usage", _track_usage)

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]

    async def _exec() -> tuple[int, str, str | None, str | None]:
        async with sessions() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            res = await recurring_runner.execute_template(
                db,
                storage,
                company=comp,
                recurring_id=tpl_id,
                trigger=RecurringRunTrigger.AUTOMATISK,
                commit_before_delivery=True,
                due_on_or_before=date(2027, 2, 1),
                require_automated=True,
            )
            # Attempting a second Peppol send on the timed-out invoice must be blocked!
            with pytest.raises(AlreadySentError):
                await peppol_service.prepare_send(db, company=comp, document_pk=res.document.id)
            return res.document.id, res.run.status, res.run.delivery_summary, res.run.error_message

    doc_id, run_status, delivery_summary, err_msg = asyncio.run(_exec())
    assert run_status == RecurringRunStatus.UTSTEDT.value
    assert delivery_summary is not None and "tidsavbrudd" in delivery_summary.lower()
    assert err_msg is not None and "usikker" in err_msg.lower()
    assert usage_recorded == [cid]

    # Transmission row reflects pending/send_timeout rather than "not sent".
    tx = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}/forsendelse").json()
    assert tx["status"] == TransmissionStatus.PENDING.value
    assert tx["failure_category"] == "send_timeout"


def test_recurring_ehf_enforces_monthly_quota_before_issuing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid, _tpl_id = _setup_recurring_peppol_company(client, channel=RecurringDeliveryChannel.EHF)
    monkeypatch.setattr(ademico, "is_configured", lambda: True)

    async def _smp_yes(_orgnr: str, *, credit_note: bool = False) -> bool:
        return True

    async def _quota_exceeded(*_args: object, **_kwargs: object) -> None:
        raise EhfMonthlyLimitError("månedlig EHF-kvote er nådd")

    monkeypatch.setattr(peppol_smp, "can_receive", _smp_yes)
    monkeypatch.setattr(peppol_service, "require_ehf_monthly_quota", _quota_exceeded)

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage_factory = client.app.dependency_overrides[get_document_storage]  # type: ignore[attr-defined]
    summary = asyncio.run(
        recurring_runner.sweep_due_automated(sessions, storage_factory, today=date(2027, 2, 1))
    )
    assert summary.failed == 1
    assert summary.invoices_sent == 0
    assert client.get(f"/api/v1/companies/{cid}/faktura").json() == []


# --- #9b: Inkassosats 2027+ provisional flag & warning ----------------------------------


def test_inkassosats_2027_provisional_flag_and_preview_warning(client: TestClient) -> None:
    sats_2026, prov_2026 = reminder_service.inkassosats_status_on(date(2026, 6, 15))
    assert sats_2026 == Decimal("750.00")
    assert prov_2026 is False

    sats_2027, prov_2027 = reminder_service.inkassosats_status_on(date(2027, 2, 1))
    assert sats_2027 == Decimal("750.00")
    assert prov_2027 is True

    company = signed_in_company(client)
    cid = company["id"]
    inv = issue(
        client,
        cid,
        create_draft(
            client,
            cid,
            buyer_name="Kunde AS",
            buyer_is_business=False,
            issue_date=date(THIS_YEAR, 1, 1).isoformat(),
            delivery_date=date(THIS_YEAR, 1, 1).isoformat(),
            due_date=date(THIS_YEAR, 1, 2).isoformat(),
        )["id"],
    ).json()

    # Eligibility on 2027-02-01 flags inkassosats_is_provisional=True.
    elig = client.get(
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer",
        params={"dato": "2027-02-01"},
    )
    assert elig.status_code == 200, elig.text
    assert elig.json()["eligibility"]["inkassosats_is_provisional"] is True

    # Preview on 2027-02-01 flags provisional and warns the user.
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _preview_2027() -> reminder_service.ReminderPreview:
        async with sessions() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            return await reminder_service.preview_reminder(
                db,
                company=comp,
                document_pk=inv["id"],
                kind=ReminderKind.PURRING,
                sent_date=date(2027, 2, 1),
                today=date(2027, 2, 1),
            )

    prev = asyncio.run(_preview_2027())
    assert prev.inkassosats_is_provisional is True
    assert any("2027" in w and "midlertidig" in w.lower() for w in prev.warnings)


# --- #20: Prepaid EHF shows remaining payable (not full gross) --------------------------


def test_prepaid_ehf_reduces_outstanding_and_exposes_prepaid_and_payable(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    inv_dt = TODAY
    due_dt = inv_dt + timedelta(days=14)
    prepaid_xml = (
        _SAMPLE_INCOMING_EHF.replace(
            b'<cbc:PayableAmount currencyID="NOK">1250.00</cbc:PayableAmount>',
            b'<cbc:PrepaidAmount currencyID="NOK">500.00</cbc:PrepaidAmount>'
            b'<cbc:PayableAmount currencyID="NOK">750.00</cbc:PayableAmount>',
        )
        .replace(b"2026-03-14", inv_dt.isoformat().encode())
        .replace(b"2026-03-28", due_dt.isoformat().encode())
    )

    doc_id = insert_incoming_ehf(client, cid, raw_xml=prepaid_xml)

    # Inbox list endpoint (not just detail) must expose prepaid_amount and payable_amount!
    inbox = client.get(f"/api/v1/companies/{cid}/peppol/innkommende").json()
    row = next(item for item in inbox if item["id"] == doc_id)
    assert Decimal(row["gross_amount"]) == Decimal("1250.00")
    assert Decimal(row["prepaid_amount"]) == Decimal("500.00")
    assert Decimal(row["payable_amount"]) == Decimal("750.00")

    # Book onto 2400: cost & VAT stay on 1 250 kr, while AP outstanding is 750 kr!
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{doc_id}/bokfor",
        json={"type_code": "kontorrekvisita", "as_supplier_invoice": True},
    )
    assert booked.status_code == 201, booked.text
    ap_id = booked.json()["supplier_invoice_id"]
    assert ap_id is not None

    ap = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{ap_id}").json()
    assert Decimal(ap["gross_amount"]) == Decimal("1250.00")
    assert Decimal(ap["prepaid_amount"]) == Decimal("500.00")
    assert Decimal(ap["payable_amount"]) == Decimal("750.00")
    assert Decimal(ap["paid_amount"]) == Decimal("500.00")
    assert Decimal(ap["outstanding"]) == Decimal("750.00")
    assert ap["payment_state"] == "delvis_betalt"

    # Full cost (1 000) and input VAT (250) remain booked; 2400 net liability is -750!
    tb = _trial_balance(client, cid, THIS_YEAR)
    assert tb["6800"] == Decimal("1000.00")
    assert tb["2710"] == Decimal("250.00")
    assert tb["2400"] == Decimal("-750.00")
    assert tb["1480"] == Decimal("-500.00")

    # Attempting to pay the full 1 250 kr must be refused (overpayment guard!).
    overpay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{ap_id}/betalinger",
        json={"paid_on": inv_dt.isoformat(), "amount": "1250.00"},
    )
    assert overpay.status_code == 422
    assert overpay.json()["code"] == "payment_exceeds_outstanding"

    # Paying the remaining 750 kr settles the invoice cleanly.
    settled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{ap_id}/betalinger",
        json={"paid_on": inv_dt.isoformat(), "amount": "750.00"},
    )
    assert settled.status_code == 201, settled.text
    assert Decimal(settled.json()["outstanding"]) == Decimal("0.00")
    assert settled.json()["payment_state"] == "betalt"


# --- #21: Resuming paused recurring invoice advances next_issue_date --------------------


def test_resuming_paused_recurring_advances_schedule_and_sweep_does_not_blast(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@selger.no",
            "recurring_default_channel": "epost",
            "complete_recurring_setup": True,
        },
    )
    party = _create_party(client, cid, name="Abonnent Privat", orgnr=None, is_business=False)
    old_date = date(THIS_YEAR, 1, 15)
    resume_today = date(THIS_YEAR, 7, 20)

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": party["id"],
            "title": "Månedlig service",
            "interval": "maanedlig",
            "next_issue_date": old_date.isoformat(),
            "buyer_is_business": False,
            "automation_mode": "auto_utkast",
            "active": False,
            "lines": [
                {
                    "description": "Service {periode}",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    tpl_id = created.json()["id"]

    # Resuming without catch_up_missed advances next_issue_date past resume_today!
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage_factory = client.app.dependency_overrides[get_document_storage]  # type: ignore[attr-defined]

    async def _resume(catch_up: bool) -> date:
        async with sessions() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            updated = await recurring_service.update_recurring(
                db,
                company=comp,
                recurring_id=tpl_id,
                active=True,
                catch_up_missed=catch_up,
                today=resume_today,
            )
            await db.commit()
            return updated.next_issue_date

    advanced = asyncio.run(_resume(False))
    assert advanced == date(THIS_YEAR, 8, 15)

    # Pause again with an old date, opt into catch_up_missed=True -> keeps old_date.
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/faste-fakturaer/{tpl_id}",
            json={"active": False, "next_issue_date": old_date.isoformat()},
        ).status_code
        == 200
    )
    kept = asyncio.run(_resume(True))
    assert kept == old_date

    # Even with an active stale template 6 months behind, automated sweeps NEVER blast 6 drafts!
    first_sweep = asyncio.run(
        recurring_runner.sweep_due_automated(sessions, storage_factory, today=resume_today)
    )
    second_sweep = asyncio.run(
        recurring_runner.sweep_due_automated(sessions, storage_factory, today=resume_today)
    )
    next_day_sweep = asyncio.run(
        recurring_runner.sweep_due_automated(
            sessions, storage_factory, today=resume_today + timedelta(days=1)
        )
    )
    assert first_sweep.drafts_created == 1
    assert second_sweep.drafts_created == 0
    assert next_day_sweep.drafts_created == 0


# --- #22b: Reverse-charge sales reported under VAT code 51 ------------------------------


def test_reverse_charge_sales_invoice_books_under_vat_code_51_not_code_3(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(
        client,
        cid,
        buyer_name="Gullhandel AS",
        buyer_orgnr=CUSTOMER_ORG_1,
        buyer_is_business=True,
        reverse_charge=True,
        lines=[
            {
                "description": "Investeringsgull (omvendt avgiftsplikt)",
                "quantity": "1",
                "unit_price": "10000.00",
                "tax_code": "3",
            }
        ],
    )
    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    inv = issued.json()
    assert Decimal(inv["vat_total"]) == Decimal("0.00")

    vouchers = client.get(f"/api/v1/companies/{cid}/bilag", params={"aar": THIS_YEAR}).json()[
        "vouchers"
    ]
    tx = next(v for v in vouchers if v["id"] == inv["voucher_id"])
    revenue_line = next(ln for ln in tx["lines"] if ln["account_number"] == "3000")
    assert revenue_line["tax_code"] == "51"
    assert Decimal(revenue_line["credit"]) == Decimal("10000.00")
    assert all(ln["account_number"] != "2700" for ln in tx["lines"])


# --- #28: Quote TOCTOU fingerprint, post-acceptance immutability & draft delete reset ---


def test_quote_toctou_fingerprint_post_acceptance_lock_and_deleted_draft_reset(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    # Create quote for 15 000 kr ex VAT.
    q = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "buyer_name": "Kjøper AS",
            "buyer_orgnr": CUSTOMER_ORG_1,
            "issue_date": TODAY.isoformat(),
            "valid_until": (TODAY + timedelta(days=14)).isoformat(),
            "lines": [
                {
                    "description": "Konsulentpakke",
                    "quantity": "1",
                    "unit_price": "15000.00",
                    "tax_code": "3",
                }
            ],
        },
    ).json()
    fp1 = q["content_fingerprint"]
    assert len(fp1) == 64

    link = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "tilbud", "quote_id": q["id"]},
    ).json()

    # Customer loads public quote and captures fp1.
    pub1 = client.get(f"/api/v1/vis-dokument/{link['token']}").json()
    assert pub1["content_fingerprint"] == fp1

    # Seller mutates quote to 1 125 000 kr before customer clicks accept!
    edited = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/tilbud/{q['id']}",
        json={
            "lines": [
                {
                    "description": "Konsulentpakke",
                    "quantity": "1",
                    "unit_price": "1125000.00",
                    "tax_code": "3",
                }
            ]
        },
    )
    assert edited.status_code == 200, edited.text
    fp2 = edited.json()["content_fingerprint"]
    assert fp2 != fp1

    # Customer accept with stale fp1 MUST fail with 409 Conflict!
    stale_accept = client.post(
        f"/api/v1/vis-dokument/{link['token']}/svar",
        json={
            "action": "aksepter",
            "signer_name": "Ola Kjøper",
            "expected_fingerprint": fp1,
        },
    )
    assert stale_accept.status_code == 409
    assert stale_accept.json()["code"] == "quote_response_not_allowed"

    # Customer reloads (sees fp2) and accepts with current fp2 -> 200 OK & stored!
    ok_accept = client.post(
        f"/api/v1/vis-dokument/{link['token']}/svar",
        json={
            "action": "aksepter",
            "signer_name": "Ola Kjøper",
            "expected_fingerprint": fp2,
        },
    )
    assert ok_accept.status_code == 200, ok_accept.text
    after_accept = client.get(f"/api/v1/companies/{cid}/tilbud/{q['id']}").json()
    assert after_accept["status"] == "akseptert"
    assert after_accept["accepted_fingerprint"] == fp2

    # Post-acceptance edit must be refused with 409 quote_not_editable!
    tamper = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/tilbud/{q['id']}",
        json={
            "lines": [
                {
                    "description": "Konsulentpakke",
                    "quantity": "1",
                    "unit_price": "6250000.00",
                    "tax_code": "3",
                }
            ]
        },
    )
    assert tamper.status_code == 409
    assert tamper.json()["code"] == "quote_not_editable"

    # Convert accepted quote to draft invoice, then delete the draft -> quote resets!
    conv = write(client, "POST", f"/api/v1/companies/{cid}/tilbud/{q['id']}/til-faktura")
    assert conv.status_code == 201, conv.text
    draft_id = conv.json()["invoice_id"]
    assert conv.json()["quote"]["status"] == "fakturert"

    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/faktura/{draft_id}")
    assert deleted.status_code == 204, deleted.text

    restored = client.get(f"/api/v1/companies/{cid}/tilbud/{q['id']}").json()
    assert restored["status"] == "akseptert"
    assert restored["converted_invoice_id"] is None

    # Quote can be converted again without being stuck!
    conv2 = write(client, "POST", f"/api/v1/companies/{cid}/tilbud/{q['id']}/til-faktura")
    assert conv2.status_code == 201, conv2.text

    # Unaccepted quote converted to draft -> deleting draft restores status to 'sendt'.
    q2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "buyer_name": "Kunde To AS",
            "issue_date": TODAY.isoformat(),
            "lines": [
                {
                    "description": "Design",
                    "quantity": "1",
                    "unit_price": "5000.00",
                    "tax_code": "3",
                }
            ],
        },
    ).json()
    conv_q2 = write(client, "POST", f"/api/v1/companies/{cid}/tilbud/{q2['id']}/til-faktura")
    assert conv_q2.status_code == 201
    assert (
        write(
            client, "DELETE", f"/api/v1/companies/{cid}/faktura/{conv_q2.json()['invoice_id']}"
        ).status_code
        == 204
    )
    q2_after = client.get(f"/api/v1/companies/{cid}/tilbud/{q2['id']}").json()
    assert q2_after["status"] == "sendt"
    assert q2_after["converted_invoice_id"] is None


# --- Sec. 7: Credited invoice unlocks hours & reverses reminder fees/interest -----------


def test_full_credit_note_unlocks_billed_time_entries_for_rebilling(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    customer = _create_party(client, cid, name="Timekunde AS", orgnr=CUSTOMER_ORG_1)
    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "P-100",
            "name": "Rådgivning",
            "party_id": customer["id"],
            "default_hourly_rate": "1200.00",
            "default_tax_code": "3",
        },
    )
    assert proj.status_code == 201, proj.text
    project_id = proj.json()["id"]

    entry = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": project_id,
            "worked_on": TODAY.isoformat(),
            "hours": "5.00",
            "activity": "Utvikling",
        },
    )
    assert entry.status_code == 201, entry.text
    entry_id = entry.json()["id"]

    billed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{project_id}/fakturer",
        json={"group_by": "aktivitet"},
    )
    assert billed.status_code == 201, billed.text
    draft_id = billed.json()["document_id"]
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft_id}",
        json={"delivery_date": TODAY.isoformat(), "delivery_place": "Oslo"},
    )
    assert patched.status_code == 200, patched.text
    inv_resp = issue(client, cid, draft_id)
    assert inv_resp.status_code in (200, 201), inv_resp.text
    inv = inv_resp.json()

    # While invoiced, entry cannot be edited.
    locked = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/timer/registreringer/{entry_id}",
        json={"hours": "6.00"},
    )
    assert locked.status_code == 409

    # Issue a full credit note -> entry is unlocked and can be edited and re-billed!
    cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={"note": "Feil timeantall"},
    )
    assert cn.status_code == 201, cn.text

    unlocked_edit = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/timer/registreringer/{entry_id}",
        json={"hours": "6.00"},
    )
    assert unlocked_edit.status_code == 200, unlocked_edit.text
    assert unlocked_edit.json()["invoiced_document_id"] is None

    rebilled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{project_id}/fakturer",
        json={"group_by": "aktivitet"},
    )
    assert rebilled.status_code == 201, rebilled.text
    assert Decimal(rebilled.json()["net_total"]) == Decimal("7200.00")


def test_full_credit_note_reverses_booked_reminder_fees_and_interest(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from myntos.core import clock as clock_mod

    # Freeze Oslo clock to mid-year so the test never skips during Jan 1-22.
    fixed_today = date(THIS_YEAR, 6, 15)
    fixed_utc = datetime(THIS_YEAR, 6, 15, 10, 0, tzinfo=UTC)
    monkeypatch.setattr(clock_mod, "utc_now", lambda: fixed_utc)
    monkeypatch.setattr(reminder_service, "today_in_norway", lambda: fixed_today)

    company = signed_in_company(client)
    cid = company["id"]
    issue_date = date(THIS_YEAR, 1, 1)
    due_date = date(THIS_YEAR, 1, 2)
    rem_date = due_date + timedelta(days=20)

    inv = issue(
        client,
        cid,
        create_draft(
            client,
            cid,
            buyer_name="Purrekunde AS",
            buyer_is_business=False,
            issue_date=issue_date.isoformat(),
            delivery_date=issue_date.isoformat(),
            due_date=due_date.isoformat(),
        )["id"],
    ).json()

    rem = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer",
        json={
            "kind": "purring",
            "sent_date": rem_date.isoformat(),
            "include_interest": True,
        },
    )
    assert rem.status_code == 201, rem.text
    assert Decimal(rem.json()["fee_amount"]) > Decimal("0.00")
    assert Decimal(rem.json()["interest_amount"]) > Decimal("0.00")

    tb_before = _trial_balance(client, cid, THIS_YEAR)
    assert tb_before["3900"] < Decimal("0.00")
    assert tb_before["8050"] < Decimal("0.00")
    assert tb_before["1500"] > Decimal("18750.00")

    # Full credit note reverses both the original invoice AND the reminder fee/interest voucher!
    cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv['id']}/kreditnota",
        json={"note": "Avtalt annullering inkl. purregebyr"},
    )
    assert cn.status_code == 201, cn.text

    tb_after = _trial_balance(client, cid, THIS_YEAR)
    assert tb_after["1500"] == Decimal("0.00")
    assert tb_after["3000"] == Decimal("0.00")
    assert tb_after["2700"] == Decimal("0.00")
    assert tb_after["3900"] == Decimal("0.00")
    assert tb_after["8050"] == Decimal("0.00")

    overview = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}/purringer").json()
    assert Decimal(overview["eligibility"]["reminder_charges"]) == Decimal("0.00")
    assert Decimal(overview["eligibility"]["outstanding"]) == Decimal("0.00")
    assert overview["reminders"][0]["voucher_reversed"] is True


# --- Sec. 7: Duplicate & ended lease guard + duplicate dues guard -----------------------


def test_lease_rent_generator_blocks_duplicates_and_ended_leases(client: TestClient) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    tenant = _create_party(client, cid, name="Leietaker AS", orgnr=CUSTOMER_ORG_1)
    lease = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie",
        json={
            "property_name": "Fjordveien 1",
            "unit_label": "Kontor 2A",
            "tenant_party_id": tenant["id"],
            "start_date": date(THIS_YEAR, 1, 1).isoformat(),
            "end_date": date(THIS_YEAR, 4, 30).isoformat(),
            "monthly_rent_nok": "15000.00",
            "vat_applicable": True,
        },
    )
    assert lease.status_code == 201, lease.text

    # Month AFTER end_date (May) must be refused and create 0 drafts!
    after_end = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie/fakturer",
        json={"year": THIS_YEAR, "month": 5},
    )
    assert after_end.status_code == 422
    assert client.get(f"/api/v1/companies/{cid}/faktura").json() == []

    # Month within lease (April) creates 1 draft.
    april1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie/fakturer",
        json={"year": THIS_YEAR, "month": 4},
    )
    assert april1.status_code == 201, april1.text
    assert april1.json()["created_count"] == 1
    draft_id = april1.json()["items"][0]["document_id"]

    # Calling again for April must refuse duplicate and create 0 new drafts!
    april2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie/fakturer",
        json={"year": THIS_YEAR, "month": 4},
    )
    assert april2.status_code == 422
    assert len(client.get(f"/api/v1/companies/{cid}/faktura").json()) == 1

    # Deleting the draft lets April be generated again cleanly.
    assert write(client, "DELETE", f"/api/v1/companies/{cid}/faktura/{draft_id}").status_code == 204
    april3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie/fakturer",
        json={"year": THIS_YEAR, "month": 4},
    )
    assert april3.status_code == 201, april3.text


def test_association_dues_generator_blocks_duplicates_per_member_and_year(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    m1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/forening/medlemmer",
        json={"full_name": "Medlem En", "annual_dues_nok": "400.00"},
    )
    assert m1.status_code == 201, m1.text

    first = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/forening/kontingent/fakturer",
        json={"year": THIS_YEAR},
    )
    assert first.status_code == 201, first.text
    assert first.json()["created_count"] == 1

    # Second run for the same year must block duplicate creation!
    second = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/forening/kontingent/fakturer",
        json={"year": THIS_YEAR},
    )
    assert second.status_code == 422
    assert len(client.get(f"/api/v1/companies/{cid}/faktura").json()) == 1

    # Adding a second member and running again creates ONLY the new member's draft.
    m2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/forening/medlemmer",
        json={"full_name": "Medlem To", "annual_dues_nok": "500.00"},
    )
    assert m2.status_code == 201
    third = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/forening/kontingent/fakturer",
        json={"year": THIS_YEAR},
    )
    assert third.status_code == 201, third.text
    assert third.json()["created_count"] == 1
    assert third.json()["skipped_count"] == 1
    assert len(client.get(f"/api/v1/companies/{cid}/faktura").json()) == 2
