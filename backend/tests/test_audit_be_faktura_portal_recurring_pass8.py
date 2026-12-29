"""Pass-8 audit regression tests for be-faktura-portal-recurring.

Covers:
- Refusing deactivated revenue accounts in recurring template line validation
  (cross-part handoff from be-faktura-core pass 9)
- Safe B2B buyer_is_business resolution on recurring create, update, and preview
  (honoring party.orgnr, party.is_business, and safe B2B default)
- Truncating placeholder-expanded recurring invoice notes to MAX_INVOICE_NOTE_LENGTH
  in both preview and draft creation
- Preserving committed DocumentEmailLog + DocumentShareLink and avoiding StaleDataError
  or 404 when a recurring template is deleted concurrently during Phase 2 EHF/email I/O
- Rolling back cleanly without poisoning the session or failing an uncommitted reservation
  when dispatch_recurring_ehf encounters an unexpected error before send starts
- Restricting compose_email_bodies logo_src to safe cid: / base64 data:image/* URIs
- Enforcing PostgreSQL signed 32-bit integer bounds on dokument_portal, public_portal,
  and purring path/query/body IDs
"""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import selectinload

from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.domain.faktura import portal as portal_service
from myntos.domain.faktura import portal_email
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura.models import (
    MAX_INVOICE_NOTE_LENGTH,
    DocumentType,
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    RecurringInvoice,
    RecurringRunStatus,
    RecurringRunTrigger,
)
from myntos.domain.faktura.portal_models import (
    DocumentEmailKind,
    DocumentEmailLog,
    DocumentEmailStatus,
    DocumentShareLink,
    ShareDocumentKind,
)
from myntos.domain.faktura.recurring import delivery as recurring_delivery
from myntos.domain.faktura.recurring import preview as recurring_preview
from myntos.domain.faktura.service import LineInput
from myntos.domain.ledger.errors import InactiveAccountError
from myntos.domain.ledger.models import Account, Company
from myntos.domain.peppol import service as peppol_service
from myntos.integrations import ademico, peppol_smp
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import write
from tests.test_faktura_api import create_draft, issue, signed_in_company


def _async_engine_and_sessions(
    database_url: str,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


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
    name: str,
    orgnr: str | None = None,
    is_business: bool | None = None,
    email: str | None = "kunde@eksempel.no",
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": name,
        "party_type": "kunde",
        "address_line": "Storgata 1",
        "postal_code": "0150",
        "city": "Oslo",
        "country": "NO",
        "email": email,
    }
    if orgnr is not None:
        body["orgnr"] = orgnr
    if is_business is not None:
        body["is_business"] = is_business
    res = write(client, "POST", f"/api/v1/companies/{company_id}/parties", json=body)
    assert res.status_code == 201, res.text
    data: dict[str, Any] = res.json()
    return data


def test_recurring_template_rejects_deactivated_income_account(
    client: TestClient,
    database_url: str,
) -> None:
    """Deactivated revenue accounts must be refused at recurring template create & update."""
    company_data = signed_in_company(client)
    cid = company_data["id"]
    _complete_recurring_setup(client, cid)
    customer = _make_customer(client, cid, name="Kunde AS", orgnr="987654325")

    async def _exercise() -> None:
        engine, sessions = _async_engine_and_sessions(database_url)
        try:
            async with sessions() as db:
                company = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert company is not None

                # Create a valid template on active revenue account 3000 first.
                tpl = await recurring_service.create_recurring(
                    db,
                    company=company,
                    party_id=customer["id"],
                    title="Fast avtale",
                    interval=RecurringInterval.MAANEDLIG,
                    next_issue_date=date(2026, 6, 1),
                    lines=[
                        LineInput(
                            description="Drift",
                            quantity=Decimal("1"),
                            unit_price=Decimal("1000.00"),
                            tax_code="3",
                            income_account_number="3000",
                        )
                    ],
                )
                await db.commit()

                # Deactivate revenue account 3000.
                acct = await db.scalar(
                    select(Account).where(
                        Account.company_id == cid, Account.account_number == "3000"
                    )
                )
                assert acct is not None
                acct.is_active = False
                await db.commit()

                with pytest.raises(InactiveAccountError):
                    await recurring_service.create_recurring(
                        db,
                        company=company,
                        party_id=customer["id"],
                        title="Skal feile",
                        interval=RecurringInterval.MAANEDLIG,
                        next_issue_date=date(2026, 6, 1),
                        lines=[
                            LineInput(
                                description="Drift",
                                quantity=Decimal("1"),
                                unit_price=Decimal("1000.00"),
                                tax_code="3",
                                income_account_number="3000",
                            )
                        ],
                    )

                with pytest.raises(InactiveAccountError):
                    await recurring_service.update_recurring(
                        db,
                        company=company,
                        recurring_id=tpl.id,
                        lines=[
                            LineInput(
                                description="Oppdatert drift",
                                quantity=Decimal("1"),
                                unit_price=Decimal("1200.00"),
                                tax_code="3",
                                income_account_number="3000",
                            )
                        ],
                    )
        finally:
            await engine.dispose()

    asyncio.run(_exercise())


def test_recurring_buyer_is_business_inherits_party_classification_and_orgnr(
    client: TestClient,
    database_url: str,
) -> None:
    """Recurring templates and previews honor orgnr, party.is_business, and safe B2B default."""
    company_data = signed_in_company(client)
    cid = company_data["id"]
    _complete_recurring_setup(client, cid)

    biz_no_orgnr = _make_customer(client, cid, name="Bedrift Uten Orgnr", is_business=True)
    private_cust = _make_customer(client, cid, name="Ola Privat", is_business=False)
    unclassified = _make_customer(client, cid, name="Ukjent Kunde")
    biz_with_orgnr = _make_customer(client, cid, name="Registrert AS", orgnr="987654325")

    line = LineInput(
        description="Abonnement",
        quantity=Decimal("1"),
        unit_price=Decimal("500.00"),
        tax_code="3",
    )

    async def _exercise() -> None:
        engine, sessions = _async_engine_and_sessions(database_url)
        try:
            async with sessions() as db:
                company = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert company is not None

                # 1. party.is_business=True (no orgnr) + buyer_is_business=None -> True
                tpl_biz = await recurring_service.create_recurring(
                    db,
                    company=company,
                    party_id=biz_no_orgnr["id"],
                    title="Bedrift uten orgnr",
                    interval=RecurringInterval.MAANEDLIG,
                    next_issue_date=date(2026, 6, 1),
                    lines=[line],
                )
                assert tpl_biz.buyer_is_business is True
                prev_biz = await recurring_preview.preview_recurring(
                    db,
                    company=company,
                    spec=recurring_preview.RecurringPreviewSpec(
                        party_id=biz_no_orgnr["id"],
                        title="Preview",
                        interval=RecurringInterval.MAANEDLIG,
                        next_issue_date=date(2026, 6, 1),
                        lines=(line,),
                    ),
                    check_peppol_smp=False,
                )
                assert prev_biz.document.buyer_is_business is True

                # 2. party.is_business=False + buyer_is_business=None -> False
                tpl_priv = await recurring_service.create_recurring(
                    db,
                    company=company,
                    party_id=private_cust["id"],
                    title="Privatkunde",
                    interval=RecurringInterval.MAANEDLIG,
                    next_issue_date=date(2026, 6, 1),
                    lines=[line],
                )
                assert tpl_priv.buyer_is_business is False

                # 3. Unclassified party (no orgnr, is_business=None) -> safe default True
                tpl_unclassified = await recurring_service.create_recurring(
                    db,
                    company=company,
                    party_id=unclassified["id"],
                    title="Uklassifisert",
                    interval=RecurringInterval.MAANEDLIG,
                    next_issue_date=date(2026, 6, 1),
                    lines=[line],
                )
                assert tpl_unclassified.buyer_is_business is True

                # 4. Party with orgnr is always True even if buyer_is_business=False is passed,
                #    and switching party_id from private to business updates buyer_is_business.
                tpl_orgnr = await recurring_service.create_recurring(
                    db,
                    company=company,
                    party_id=biz_with_orgnr["id"],
                    title="Orgnr alltid bedrift",
                    interval=RecurringInterval.MAANEDLIG,
                    next_issue_date=date(2026, 6, 1),
                    buyer_is_business=False,
                    lines=[line],
                )
                assert tpl_orgnr.buyer_is_business is True

                updated = await recurring_service.update_recurring(
                    db,
                    company=company,
                    recurring_id=tpl_priv.id,
                    party_id=biz_with_orgnr["id"],
                )
                assert updated.buyer_is_business is True
        finally:
            await engine.dispose()

    asyncio.run(_exercise())


def test_recurring_placeholder_expansion_truncates_note_to_max_length(
    client: TestClient,
    database_url: str,
) -> None:
    """Expanding {periode} in a near-limit template note must not fail draft generation."""
    company_data = signed_in_company(client)
    cid = company_data["id"]
    _complete_recurring_setup(client, cid)
    customer = _make_customer(client, cid, name="Privat Kunde", is_business=False)

    # "{periode}" (9 chars) expands to "september 2026" (14 chars) -> +5 chars past limit.
    near_limit_note = ("N" * (MAX_INVOICE_NOTE_LENGTH - 9)) + "{periode}"
    assert len(near_limit_note) == MAX_INVOICE_NOTE_LENGTH

    async def _exercise() -> None:
        engine, sessions = _async_engine_and_sessions(database_url)
        try:
            async with sessions() as db:
                company = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert company is not None
                tpl = await recurring_service.create_recurring(
                    db,
                    company=company,
                    party_id=customer["id"],
                    title="Lang merknad",
                    interval=RecurringInterval.MAANEDLIG,
                    next_issue_date=date(2026, 9, 1),
                    note=near_limit_note,
                    lines=[
                        LineInput(
                            description="Drift {periode}",
                            quantity=Decimal("1"),
                            unit_price=Decimal("400.00"),
                            tax_code="3",
                        )
                    ],
                )
                await db.commit()

                prev_doc, *_ = await recurring_preview.build_preview_document(
                    db,
                    company=company,
                    spec=recurring_preview.RecurringPreviewSpec.from_template(tpl),
                )
                assert prev_doc.note is not None
                assert len(prev_doc.note) == MAX_INVOICE_NOTE_LENGTH

                draft, _ = await recurring_service.generate_draft(
                    db, company=company, recurring_id=tpl.id
                )
                assert draft.note is not None
                assert len(draft.note) == MAX_INVOICE_NOTE_LENGTH
        finally:
            await engine.dispose()

    asyncio.run(_exercise())


def test_recurring_phase2_survives_concurrent_template_delete_without_losing_email_or_share_link(
    client: TestClient,
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deleting a template during Phase 2 email/EHF I/O must not lose share link or crash."""
    company_data = signed_in_company(client)
    cid = company_data["id"]
    _complete_recurring_setup(client, cid)
    customer = _make_customer(
        client, cid, name="Privat Abonnent", is_business=False, email="abonnent@kunde.no"
    )
    biz_customer = _make_customer(
        client, cid, name="EHF Kunde AS", orgnr="987654325", email="ehf@kunde.no"
    )

    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea.local")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@selger.no")

    storage = LocalDocumentStorage(tmp_path / "bilag")

    async def _exercise() -> None:
        engine, sessions = _async_engine_and_sessions(database_url)
        try:
            # --- Case A: Template deleted during SMTP email delivery ---
            async with sessions() as db:
                company = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert company is not None
                tpl = await recurring_service.create_recurring(
                    db,
                    company=company,
                    party_id=customer["id"],
                    title="Slettes under e-post",
                    interval=RecurringInterval.MAANEDLIG,
                    next_issue_date=date(2026, 6, 1),
                    buyer_is_business=False,
                    automation_mode=RecurringAutomationMode.AUTO_SEND,
                    delivery_channel=RecurringDeliveryChannel.EPOST,
                    recipient_email="abonnent@kunde.no",
                    include_share_link=True,
                    lines=[
                        LineInput(
                            description="Medlemskap",
                            quantity=Decimal("1"),
                            unit_price=Decimal("300.00"),
                            tax_code="3",
                        )
                    ],
                )
                await db.commit()
                tpl_id = tpl.id

            sent_urls: list[str] = []
            orig_send = portal_service.send_company_document_email

            async def _send_while_deleting_template(*args: Any, **kwargs: Any) -> Any:
                # Delete the template from a separate session mid-delivery.
                async with sessions() as other_db:
                    await other_db.execute(
                        delete(RecurringInvoice).where(RecurringInvoice.id == tpl_id)
                    )
                    await other_db.commit()
                log, url = await orig_send(*args, **kwargs)
                if url:
                    sent_urls.append(url)
                return log, url

            monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda msg, settings: None)
            monkeypatch.setattr(
                portal_service, "send_company_document_email", _send_while_deleting_template
            )

            async with sessions() as db:
                company = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert company is not None
                result = await recurring_service.execute_template(
                    db,
                    storage,
                    company=company,
                    recurring_id=tpl_id,
                    trigger=RecurringRunTrigger.MANUELL,
                    commit_before_delivery=True,
                )
                assert result.run.status == RecurringRunStatus.SENDT.value
                assert result.template.last_run_status == RecurringRunStatus.SENDT.value
                issued_doc_id = result.document.id

            # Verify both DocumentEmailLog(SENDT) and DocumentShareLink survived commit!
            assert len(sent_urls) == 1
            raw_token = sent_urls[0].split("#token=", 1)[1]
            async with sessions() as verify_db:
                email_log = await verify_db.scalar(
                    select(DocumentEmailLog).where(
                        DocumentEmailLog.company_id == cid,
                        DocumentEmailLog.document_kind == DocumentEmailKind.FAKTURA,
                        DocumentEmailLog.document_ref_id == issued_doc_id,
                    )
                )
                assert email_log is not None
                assert email_log.status is DocumentEmailStatus.SENDT
                link = await verify_db.scalar(
                    select(DocumentShareLink).where(
                        DocumentShareLink.company_id == cid,
                        DocumentShareLink.document_kind == ShareDocumentKind.FAKTURA,
                        DocumentShareLink.sales_document_id == issued_doc_id,
                    )
                )
                assert link is not None
                public_view = await portal_service.get_public_document(
                    verify_db, raw_token, record_view=False
                )
                assert public_view.document_kind is ShareDocumentKind.FAKTURA

            # --- Case B: Template deleted during EHF upload on ehf_og_epost ---
            monkeypatch.setattr(portal_service, "send_company_document_email", orig_send)
            monkeypatch.setattr(ademico, "is_configured", lambda: True)

            async def _can_receive(orgnr: str, *, credit_note: bool = False) -> bool:
                return True

            monkeypatch.setattr(peppol_smp, "can_receive", _can_receive)

            async with sessions() as db:
                company = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert company is not None
                # Mark company Peppol registration as verified.
                from myntos.domain.peppol.models import PeppolRegistration

                db.add(
                    PeppolRegistration(
                        company_id=cid,
                        orgnr=company.orgnr or "910000004",
                        remote_company_id="le-pass8",
                        verified_at=utc_now(),
                    )
                )
                tpl2 = await recurring_service.create_recurring(
                    db,
                    company=company,
                    party_id=biz_customer["id"],
                    title="Slettes under EHF",
                    interval=RecurringInterval.MAANEDLIG,
                    next_issue_date=date(2026, 6, 1),
                    automation_mode=RecurringAutomationMode.AUTO_SEND,
                    delivery_channel=RecurringDeliveryChannel.EHF_OG_EPOST,
                    recipient_email="ehf@kunde.no",
                    include_share_link=True,
                    lines=[
                        LineInput(
                            description="Bedriftsavtale",
                            quantity=Decimal("1"),
                            unit_price=Decimal("800.00"),
                            tax_code="3",
                        )
                    ],
                )
                await db.commit()
                tpl2_id = tpl2.id

            async def _fake_ademico_send(*, xml: str, filename: str) -> Any:
                async with sessions() as other_db:
                    await other_db.execute(
                        delete(RecurringInvoice).where(RecurringInvoice.id == tpl2_id)
                    )
                    await other_db.commit()
                return ademico.Sent(
                    id="tx-pass8-1",
                    delivery=ademico.Delivery(
                        status="delivered", failure_category=None, failure_message=None
                    ),
                )

            monkeypatch.setattr(ademico, "send", _fake_ademico_send)

            async with sessions() as db:
                company = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert company is not None
                result2 = await recurring_service.execute_template(
                    db,
                    storage,
                    company=company,
                    recurring_id=tpl2_id,
                    trigger=RecurringRunTrigger.MANUELL,
                    commit_before_delivery=True,
                )
                assert result2.run.status == RecurringRunStatus.SENDT.value
                assert "EHF over Peppol" in (result2.run.delivery_summary or "")
                assert "E-post" in (result2.run.delivery_summary or "")
                issued2_id = result2.document.id

            async with sessions() as verify_db:
                email_log2 = await verify_db.scalar(
                    select(DocumentEmailLog).where(
                        DocumentEmailLog.company_id == cid,
                        DocumentEmailLog.document_kind == DocumentEmailKind.FAKTURA,
                        DocumentEmailLog.document_ref_id == issued2_id,
                    )
                )
                assert email_log2 is not None
                assert email_log2.status is DocumentEmailStatus.SENDT
        finally:
            await engine.dispose()

    asyncio.run(_exercise())


def test_dispatch_recurring_ehf_handles_pre_commit_reservation_failure_without_poisoning_session(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unexpected DB failure before reservation commits must roll back cleanly."""
    company_data = signed_in_company(client)
    cid = company_data["id"]

    async def _exercise() -> None:
        engine, sessions = _async_engine_and_sessions(database_url)
        try:
            async with sessions() as db:
                company = await db.scalar(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
                assert company is not None

                fail_called: list[int] = []

                async def _fake_reserve_send(*args: Any, **kwargs: Any) -> Any:
                    return peppol_service.ReservedSend(
                        transmission_id=999999,
                        document_id=1,
                        document_number="2026-0001",
                        document_type=DocumentType.FAKTURA,
                        xml="<Invoice/>",
                        buyer_orgnr="987654325",
                        recipient="0192:987654325",
                    )

                async def _unexpected_fail_call(*args: Any, **kwargs: Any) -> Any:
                    fail_called.append(1)
                    return None

                monkeypatch.setattr(peppol_service, "reserve_send", _fake_reserve_send)
                monkeypatch.setattr(peppol_service, "fail_reserved_send", _unexpected_fail_call)

                # Fail db.commit() right after reserve_send (reserve_committed remains False).
                orig_commit = db.commit
                fail_once = {"armed": True}

                async def _failing_commit() -> None:
                    if fail_once["armed"]:
                        fail_once["armed"] = False
                        raise RuntimeError("simulated DB commit drop")
                    await orig_commit()

                monkeypatch.setattr(db, "commit", _failing_commit)

                ok, uncertain, err = await recurring_delivery.dispatch_recurring_ehf(
                    db,
                    company=company,
                    template_id=1,
                    document_id=1,
                    run_id=1,
                    trigger_value="manuell",
                    commit_before_delivery=True,
                )
                assert ok is False
                assert uncertain is False
                assert err is not None
                # Must NOT attempt fail_reserved_send on an uncommitted reservation.
                assert fail_called == []
                # Company ORM attributes and session must remain usable after rollback.
                assert company.id == cid
                assert isinstance(company.bank_accounts, list)
                assert await db.scalar(select(Company.id).where(Company.id == cid)) == cid
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(_exercise())


def test_compose_email_bodies_rejects_unsafe_logo_src_schemes() -> None:
    """compose_email_bodies only emits inline cid: or base64 data:image/* logo sources."""
    for bad_src in (
        "javascript:alert(1)",
        "https://evil.example/tracker.png",
        "data:image/svg+xml;base64,PHN2Zy8+",
        "cid:logo@myntos.no\r\nX-Injected: 1",
    ):
        _, html_bad = portal_email.compose_email_bodies(
            heading="Faktura 1",
            seller_name="Test AS",
            summary_lines=["Beløp: 100,00 kr"],
            custom_message=None,
            portal_url="https://myntos.no/vis-dokument/#token=abc",
            logo_src=bad_src,
            logo_layout="side_by_side",
        )
        assert "<img " not in html_bad

    for good_src in (
        "cid:company-logo@myntos.no",
        "data:image/jpeg;base64,/9j/4AAQSkZJRg==",
    ):
        _, html_good = portal_email.compose_email_bodies(
            heading="Faktura 1",
            seller_name="Test AS",
            summary_lines=["Beløp: 100,00 kr"],
            custom_message=None,
            portal_url="https://myntos.no/vis-dokument/#token=abc",
            logo_src=good_src,
            logo_layout="side_by_side",
        )
        assert f'src="{good_src}"' in html_good


def test_portal_and_purring_reject_out_of_int32_ids_with_422(
    client: TestClient,
) -> None:
    """Oversized (> int32) path, query, and body IDs return 422 rather than PG DataError 500."""
    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(client, cid, buyer_is_business=False, buyer_orgnr=None)
    issued_res = issue(client, cid, draft["id"])
    assert issued_res.status_code == 201, issued_res.text
    issued = issued_res.json()

    link_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "faktura", "sales_document_id": issued["id"]},
    )
    assert link_res.status_code == 201, link_res.text
    token = link_res.json()["token"]
    huge = 99_999_999_999_999

    assert client.get(f"/api/v1/vis-dokument/{token}/vedlegg/{huge}").status_code == 422
    assert (
        client.get(
            f"/api/v1/companies/{cid}/utsendelse/delingslenker",
            params={"sales_document_id": huge},
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/utsendelse/delingslenker",
            params={"offset": huge},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{cid}/utsendelse/delingslenker/{huge}",
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/utsendelse/inkasso/eksport",
            json={"document_ids": [huge]},
        ).status_code
        == 422
    )
    assert client.get(f"/api/v1/companies/{cid}/faktura/{huge}/purringer").status_code == 422
    assert (
        client.get(
            f"/api/v1/companies/{cid}/faktura/{issued['id']}/purringer/{huge}/pdf"
        ).status_code
        == 422
    )
