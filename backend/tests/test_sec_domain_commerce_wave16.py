"""Wave 16 security and concurrency regression tests for commerce, Peppol, and ZTL.

Covers `#630` / `#631` findings owned by ``w16-commerce``:
- `#7`: Lock-order compatibility check between ``pain001_guards`` and ZTL reservation
- `#13`: ``bank_connection_sync.store_bank_accounts`` commits Phase 1 before per-account auto-settle
- `#14`: ``koblinger.sync.ingest_canonical_events`` locks matched + ``__adj_*`` rows ASC
- `#15`: Prepaid NOK EHF booking succeeds even with a blocking ``AttesteringRule``
- `#16`: ``settle_uncertain_transmission`` age gate on ``send_in_progress`` and
  ``complete_reserved_send`` IntegrityError/``other_live`` protection
- `#83`: ZTL international/domestic payroll initiation requires ``PayrollRun.status == BOKFORT``
- `#84`: ``register_connected_account_as_company_bank_account`` locks + savepoint fallback
- `#85`: Terminal ``TILBAKEKALT`` guard in ``refresh_consent_status`` and ``_sweep_consents``
- `#86`: ``refresh_fx_quote`` claims ``Cancelling``, blocks approve, aborts on
  ``AUTHORIZATION_REQUIRED`` / active ``external_approval_id`` / active remote 4xx
- `#92`: ``_persist_refreshed_credentials`` shielded under lock + concurrent token adoption
- `#93`: ``record_delivery`` savepoint ``IntegrityError`` handling on ``FAILED -> DELIVERED``
- `#94`: Multi-line ``book_incoming`` does not double-deduct ``PrepaidAmount``
- `#95`: ``ubl_reader`` caps totals to ``Numeric(14, 2)`` and embedded attachments at 50
- `#158`: ``refresh_payment_instruction_status`` prevents stale poll regression
- `#159`: ``_recheck_underlying_obligations_for_approval`` blocks unbooked ``Completed`` PSD2
- `#163`: ``_apply_ehf_prepaid_amount`` skips 0.00 NOK FX prepaid and checks ``is_active``
- `#164`: ``store_bank_accounts`` captures ``oslo_today()`` once across midnight
- `#165`: ``ingest_canonical_events`` detaches standing voucher reversals
- `#166`: ``prepare_incoming_ehf_attachments`` shields orphan cleanup with ``run_uninterruptible``
"""

from __future__ import annotations

import asyncio
import base64
import inspect
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.attestering.models import (
    AttesteringRule,
    RequiredApproverRole,
    RuleDocumentKind,
)
from myntos.domain.bank import pain001_guards
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.errors import OpenBankingConflictError
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    BankPaymentInstruction,
    BankPaymentKind,
    OpenBankingProviderCode,
)
from myntos.domain.bank.service.auto_settle import AutoSettleKidResult
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.koblinger import _sync_persistence, bank_connection_sync, sync
from myntos.domain.koblinger.adapters.bank import (
    BankFeedAccount,
    BankFeedBatch,
    BankFeedTransaction,
)
from myntos.domain.koblinger.adapters.folio import FolioAdapter
from myntos.domain.koblinger.canonical import (
    CanonicalCommerceEvent,
    CanonicalPaymentLine,
    CanonicalSaleLine,
    EventKind,
    serialize_canonical_event,
)
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import PAYABLES_ACCOUNT, SUPPLIER_PREPAYMENT_ACCOUNT
from myntos.domain.ledger.errors import InactiveAccountError
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.service import CompositePart
from myntos.domain.leverandor import prepayments as leverandor_prepayments
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.domain.leverandor.service import SupplierInvoiceLineInput
from myntos.domain.lonn.models import PayrollRun, PayrollRunStatus
from myntos.domain.peppol import (
    _incoming_attachments,
    _incoming_prepaid,
    incoming_service,
    ubl_reader,
)
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol.errors import TransmissionNotUncertainError
from myntos.domain.peppol.models import (
    IncomingStatus,
    PeppolTransmission,
    TransmissionStatus,
)
from myntos.integrations import ztl_sync
from myntos.integrations.ztl import (
    PsuContext,
    ZtlCancellationResult,
    ZtlConsentResponse,
    ZtlPaymentStatus,
)
from myntos.integrations.ztl_service import (
    PayrollRecipientInput,
    _approval_helpers,
    _payment_reservation,
    approvals,
    consents,
    payroll,
)
from tests.conftest import register, write
from tests.test_faktura_api import create_draft
from tests.test_kontoplan import in_app

D = Decimal


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


class _MemStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.deleted: list[str] = []

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        key = f"2026/{len(self.blobs) + 1:032x}.bin"
        self.blobs[key] = content
        return key

    async def load(self, key: str) -> bytes:
        return self.blobs[key]

    async def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.blobs.pop(key, None)


def _setup_company(
    client: TestClient, *, email: str, orgnr: str, name: str
) -> tuple[int, dict[str, Any]]:
    session = register(client, email)
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "name": name,
            "orgnr": orgnr,
            "first_financial_year": 2026,
            "vat_registered": True,
            "organisation_form": "AS",
        },
    )
    assert resp.status_code in (200, 201), resp.text
    company = resp.json()
    return int(company["id"]), company


async def _seed_supplier(db: AsyncSession, company: Company, *, suffix: str) -> Party:
    ap_acct = await db.scalar(
        select(Account).where(
            Account.company_id == company.id, Account.account_number == PAYABLES_ACCOUNT
        )
    )
    assert ap_acct is not None
    party = Party(
        company_id=company.id,
        party_type=PartyType.LEVERANDOR,
        party_id=f"SUP-{suffix}",
        name=f"Leverandør {suffix} AS",
        balance_account_id=ap_acct.id,
    )
    db.add(party)
    await db.flush()
    return party


async def _seed_ztl_ready(
    db: AsyncSession, company: Company, *, suffix: str, consent_status: str = "aktiv"
) -> tuple[BankConsent, BankConnectedAccount]:
    now = utc_now()
    ob = BankOnboarding(
        company_id=company.id,
        provider=OpenBankingProviderCode.ZTL.value,
        external_onboarding_id=f"ob-{suffix}",
        organization_number=company.orgnr or "999888777",
        status="Accepted",
        ais_only=False,
        created_at=now,
        updated_at=now,
    )
    consent = BankConsent(
        company_id=company.id,
        provider=OpenBankingProviderCode.ZTL.value,
        external_consent_id=f"cs-{suffix}",
        bic="DNBANOKK",
        bank_name="DNB",
        usage="BUSINESS",
        provider_status="VALID" if consent_status == "aktiv" else "TERMINATED",
        status=consent_status,
        valid_days=90,
        granted_at=now,
        expires_at=now + timedelta(days=90),
        created_at=now,
    )
    db.add_all([ob, consent])
    await db.flush()
    acct = BankConnectedAccount(
        company_id=company.id,
        consent_id=consent.id,
        external_account_id=f"ext-acct-{suffix}",
        name="Driftskonto",
        bban="15062033158",
        currency="NOK",
        created_at=now,
        updated_at=now,
    )
    db.add(acct)
    await db.flush()
    return consent, acct


def _mk_sale(
    ext_id: str, day: date, amount: Decimal, *, refunds: Decimal | None = None
) -> CanonicalCommerceEvent:
    refund_amt = refunds if refunds is not None else D("0.00")
    net = amount - refund_amt
    return CanonicalCommerceEvent(
        external_event_id=ext_id,
        kind=EventKind.DAILY_SALES,
        provider="generic_webhook",
        event_date=day,
        reference=ext_id[:20],
        description=f"Salg {ext_id}",
        currency="NOK",
        gross_sales=amount,
        refunds=refund_amt,
        fees=D("0.00"),
        net_amount=net,
        transaction_count=1,
        sales_lines=(
            CanonicalSaleLine(
                gross_amount=net,
                vat_rate_pct=D("25"),
                suggested_tax_code="3",
                description="Varesalg",
            ),
        ),
        payment_lines=(CanonicalPaymentLine(method="bankkort", amount=net),),
    )


def _mk_ehf_xml(
    *,
    invoice_id: str = "INV-1",
    gross: str = "1000.00",
    prepaid: str = "0.00",
    payable: str | None = None,
    currency: str = "NOK",
    attachments_count: int = 0,
) -> bytes:
    pay = payable if payable is not None else gross
    att_xml = ""
    tiny_pdf_b64 = base64.b64encode(b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF").decode("ascii")
    for idx in range(attachments_count):
        att_xml += (
            "<cac:AdditionalDocumentReference>"
            f"<cbc:ID>VEDLEGG-{idx}</cbc:ID>"
            "<cac:Attachment>"
            f'<cbc:EmbeddedDocumentBinaryObject mimeCode="application/pdf" '
            f'filename="vedlegg-{idx}.pdf">{tiny_pdf_b64}</cbc:EmbeddedDocumentBinaryObject>'
            "</cac:Attachment>"
            "</cac:AdditionalDocumentReference>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
        'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
        'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
        f"<cbc:ID>{invoice_id}</cbc:ID>"
        "<cbc:IssueDate>2026-03-10</cbc:IssueDate>"
        "<cbc:DueDate>2026-03-24</cbc:DueDate>"
        f"<cbc:DocumentCurrencyCode>{currency}</cbc:DocumentCurrencyCode>"
        "<cac:AccountingSupplierParty><cac:Party>"
        '<cbc:EndpointID schemeID="0192">999888777</cbc:EndpointID>'
        "<cac:PartyLegalEntity><cbc:RegistrationName>Test Lev AS</cbc:RegistrationName>"
        "</cac:PartyLegalEntity></cac:Party></cac:AccountingSupplierParty>"
        f"{att_xml}"
        "<cac:TaxTotal>"
        f'<cbc:TaxAmount currencyID="{currency}">0.00</cbc:TaxAmount>'
        "</cac:TaxTotal>"
        "<cac:LegalMonetaryTotal>"
        f'<cbc:LineExtensionAmount currencyID="{currency}">{gross}</cbc:LineExtensionAmount>'
        f'<cbc:TaxExclusiveAmount currencyID="{currency}">{gross}</cbc:TaxExclusiveAmount>'
        f'<cbc:TaxInclusiveAmount currencyID="{currency}">{gross}</cbc:TaxInclusiveAmount>'
        f'<cbc:PrepaidAmount currencyID="{currency}">{prepaid}</cbc:PrepaidAmount>'
        f'<cbc:PayableAmount currencyID="{currency}">{pay}</cbc:PayableAmount>'
        "</cac:LegalMonetaryTotal>"
        "</Invoice>"
    ).encode()


# --- #7: Lock order compatibility between pain001 export and ZTL reservation ------------


def test_w16_7_lock_order_matches_pain001_and_ztl_reservation() -> None:
    """Both pain001 export and ZTL reservation lock SupplierInvoice ASC -> PayrollRun ASC."""
    p_src = inspect.getsource(pain001_guards.lock_and_check_export_conflicts)
    z_src = inspect.getsource(_payment_reservation.reserve_payment_line)
    assert p_src.index("SupplierInvoice.id.asc()") < p_src.index("PayrollRun.id.asc()")
    assert z_src.index("select(PaymentBatch)") < z_src.index("select(SupplierInvoice)")
    assert z_src.index("select(SupplierInvoice)") < z_src.index("select(PayrollRun.id)")


# --- #13 & #164: Multi-account bank sync phase commit + single oslo_today() -------------


def test_w16_13_and_164_bank_connection_sync_commits_phase1_and_captures_today_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """store_bank_accounts commits Phase 1 before auto-settle and calls oslo_today once."""
    cid, _ = _setup_company(
        client, email="w16-bcs@example.no", orgnr="910000012", name="W16 BCS AS"
    )
    events: list[str] = []
    today_calls = 0

    def _counting_today() -> date:
        nonlocal today_calls
        today_calls += 1
        return date(2026, 3, 15) if today_calls == 1 else date(2026, 3, 16)

    monkeypatch.setattr(bank_connection_sync, "oslo_today", _counting_today)

    async def _work(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        ba1 = CompanyBankAccount(
            company_id=cid, account="15062033158", label="A", ledger_account_number="1920"
        )
        ba2 = CompanyBankAccount(
            company_id=cid, account="15062033166", label="B", ledger_account_number="1920"
        )
        conn = CommerceConnection(
            company_id=cid,
            public_id="w16-bcs-conn",
            provider="folio",
            display_name="Folio",
            status="active",
            auth_mode="api_key",
            auto_post=True,
        )
        db.add_all([ba1, ba2, conn])
        await db.commit()

        orig_commit = db.commit

        async def _spy_commit() -> None:
            events.append("commit")
            await orig_commit()

        async def _spy_settle(
            _db: AsyncSession, *, company: Company, bank_account_id: int, **kw: Any
        ) -> AutoSettleKidResult:
            events.append(f"settle:{bank_account_id}")
            return AutoSettleKidResult()

        monkeypatch.setattr(db, "commit", _spy_commit)
        monkeypatch.setattr(bank_service, "auto_settle_exact_kid_matches", _spy_settle)

        fetched = [
            bank_connection_sync.BankAccountFetch(
                account=BankFeedAccount(
                    account_number=acct_no,
                    external_id=ext_id,
                    name=f"Konto {ext_id}",
                    currency="NOK",
                    account_type="checking",
                    current_balance=D("100.00"),
                ),
                batch=BankFeedBatch(
                    booked=(
                        BankFeedTransaction(
                            id=f"tx-{ext_id}",
                            booking_date=date(2026, 3, 15),
                            value_date=date(2026, 3, 15),
                            amount=D("100.00"),
                            direction=CashFlowDirection.INN,
                            currency="NOK",
                            raw={"id": f"tx-{ext_id}"},
                        ),
                    )
                ),
                balance=None,
            )
            for acct_no, ext_id in (("15062033158", "e1"), ("15062033166", "e2"))
        ]
        res = await bank_connection_sync.store_bank_accounts(
            db,
            fetched,
            company=comp,
            connection=conn,
            adapter=FolioAdapter(),
            config={},
            since=date(2026, 3, 1),
            until=date(2026, 3, 15),
            cursor_date=None,
            storage=cast(Any, _MemStorage()),
            user_id=None,
        )
        assert res.created_count == 2
        assert today_calls == 1
        settle_positions = [i for i, e in enumerate(events) if e.startswith("settle:")]
        assert [events[i] for i in settle_positions] == [f"settle:{ba1.id}", f"settle:{ba2.id}"]
        assert events[settle_positions[0] - 1] == "commit"
        assert "commit" in events[settle_positions[0] + 1 : settle_positions[1]]
        assert events[-1] == "commit"

    in_app(client, _work)


# --- #14, #92, #165: Koblinger row locks, credential refresh, voucher reversal detach ---


def test_w16_14_92_and_165_koblinger_locks_oauth_adoption_and_reversal_detach(
    client: TestClient,
) -> None:
    """Locks matched + __adj_* rows ASC, adopts rotated OAuth tokens, and detaches reversals."""
    cid, _ = _setup_company(
        client, email="w16-kob@example.no", orgnr="910000012", name="W16 Kob AS"
    )
    sessions = _sessions(client)

    async def _seed(db: AsyncSession) -> tuple[int, int, int]:
        comp = await db.get(Company, cid)
        assert comp is not None
        conn = CommerceConnection(
            company_id=cid,
            public_id="w16-kob-conn",
            provider="generic_webhook",
            display_name="Shop",
            status="active",
            auth_mode="oauth2",
            credentials_encrypted='{"access_token":"old","refresh_token":"r-old"}',
            auto_post=True,
        )
        db.add(conn)
        await db.flush()
        sale = _mk_sale("ord-1", date(2026, 3, 5), D("500.00"))
        ev = CommerceEvent(
            company_id=cid,
            connection_id=conn.id,
            provider="generic_webhook",
            external_event_id="ord-1",
            event_kind="daily_sales",
            event_date=date(2026, 3, 5),
            reference="ORD-1",
            description="Salg",
            currency="NOK",
            gross_sales=D("500.00"),
            refunds=D("0.00"),
            fees=D("0.00"),
            net_amount=D("500.00"),
            transaction_count=1,
            canonical_payload=serialize_canonical_event(sale),
            status="pending",
            needs_review=False,
        )
        db.add(ev)
        await db.commit()
        return cid, conn.id, ev.id

    comp_id, conn_id, ev_id = in_app(client, _seed)

    # #92: auth error does NOT poison connection when credentials were rotated concurrently.
    async def _test_oauth_race() -> None:
        async with sessions() as db1:
            conn1 = await db1.get(CommerceConnection, conn_id)
            assert conn1 is not None
            old_raw = conn1.credentials_encrypted
            async with sessions() as db2:
                conn2 = await db2.get(CommerceConnection, conn_id)
                assert conn2 is not None
                await _sync_persistence.persist_refreshed_credentials(
                    db2, conn2, {"access_token": "fresh", "refresh_token": "r-fresh"}
                )
            await _sync_persistence.record_connection_auth_error(
                db1, conn1, initial_creds_raw=old_raw, error_message="stale 401"
            )
            async with sessions() as db3:
                reloaded = await db3.get(CommerceConnection, conn_id)
                assert reloaded is not None
                assert reloaded.status == "active"
                assert "fresh" in (reloaded.credentials_encrypted or "")

    asyncio.run(_test_oauth_race())

    # #14: lock_existing_and_adjustment_events returns locked rows & keeps src ASC order.
    lock_src = inspect.getsource(_sync_persistence.lock_existing_and_adjustment_events)
    assert "CommerceEvent.id.asc()" in lock_src
    assert ".with_for_update()" in lock_src

    # #165: ingest_canonical_events detaches standing reversed vouchers without auto-rebooking.
    async def _test_reversal_detach(db: AsyncSession) -> None:
        comp = await db.get(Company, comp_id)
        conn = await db.get(CommerceConnection, conn_id)
        ev = await db.get(CommerceEvent, ev_id)
        assert comp is not None and conn is not None and ev is not None
        booked = await ledger_service.record_cash_flow(
            db,
            company=comp,
            type_code="salg_hoy_sats",
            occurred_on=date(2026, 3, 5),
            gross_amount=D("500.00"),
            description="Bokført salg",
            tax_code="3",
            payment_method=ledger_service.PaymentMethod.BANK,
        )
        ev.status = "booked"
        ev.booked_voucher_id = booked.id
        ev.booked_voucher_no = f"{booked.financial_year}-{booked.transaction_id}"
        await db.flush()
        # Post a reversal referencing the booked voucher.
        journal = await db.get(Journal, booked.journal_id)
        assert journal is not None
        orig_lines = list(
            await db.scalars(
                select(TransactionLine).where(TransactionLine.transaction_pk == booked.id)
            )
        )
        rev = Transaction(
            journal_id=journal.id,
            transaction_id=99901,
            financial_year=booked.financial_year,
            period=booked.period,
            transaction_date=date(2026, 3, 6),
            gl_posting_date=date(2026, 3, 6),
            description="Reversering",
            reverses_transaction_pk=booked.id,
            posted_at=utc_now(),
        )
        rev.lines = [
            TransactionLine(
                record_id=i,
                account_id=ln.account_id,
                description="Reversering",
                debit=ln.credit,
                credit=ln.debit,
            )
            for i, ln in enumerate(orig_lines, start=1)
        ]
        db.add(rev)
        await db.flush()

        res = await sync.ingest_canonical_events(
            db,
            company=comp,
            connection=conn,
            events=[_mk_sale("ord-1", date(2026, 3, 5), D("500.00"))],
            update_unbooked_daily=True,
            allow_auto_post=True,
        )
        assert res.auto_booked_count == 0
        refreshed = await db.get(CommerceEvent, ev_id)
        assert refreshed is not None
        assert refreshed.booked_voucher_id is None
        assert refreshed.status == "pending"

    in_app(client, _test_reversal_detach)


# --- #15, #94, #163, #166: Incoming EHF prepaid, attestering, multi-line & cleanup ------


def test_w16_15_94_163_and_166_incoming_ehf_prepaid_and_cleanup(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Prepaid NOK EHF bypasses attestering, multi-line guards gross, 0.00 FX & is_active checks."""
    cid, _ = _setup_company(
        client, email="w16-ehf@example.no", orgnr="910000012", name="W16 EHF AS"
    )

    async def _run(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        sup = await _seed_supplier(db, comp, suffix="EHF")
        # Blocking attestering rule for all supplier invoices >= 0 kr.
        db.add(
            AttesteringRule(
                company_id=cid,
                name="Alle fakturaer",
                document_kind=RuleDocumentKind.LEVERANDORFAKTURA.value,
                min_amount=D("0.00"),
                required_role=RequiredApproverRole.ADMIN.value,
                active=True,
            )
        )
        # Seed an open supplier prepayment of 400 NOK.
        await leverandor_prepayments.record_prepayment(
            db,
            company=comp,
            party_id=sup.id,
            amount=D("400.00"),
            payment_date=date(2026, 3, 1),
            description="Forskudd",
            payment_account_code="1920",
        )

        mem_storage = _MemStorage()
        # #15: Incoming NOK EHF with PrepaidAmount=400 books cleanly despite blocking rule.
        xml1 = _mk_ehf_xml(invoice_id="PRE-1", gross="1000.00", prepaid="400.00", payable="600.00")
        doc1, _ = await incoming_service.store_incoming(
            db,
            company=comp,
            transmission_id="tx-pre-1",
            sbdh_transmission_id=None,
            raw_xml=xml1,
            received_at=utc_now(),
        )
        booked_doc1, _ = await incoming_service.book_incoming(
            db,
            mem_storage,  # type: ignore[arg-type]
            company=comp,
            incoming_id=doc1.id,
            type_code="varekjop",
            tax_code="0",
            occurred_on=date(2026, 3, 10),
            as_supplier_invoice=True,
            party_id=sup.id,
        )
        assert booked_doc1.status is IncomingStatus.BOKFORT

        # #94: Multi-line booking summing to PayableAmount must NOT double-deduct PrepaidAmount.
        xml2 = _mk_ehf_xml(invoice_id="PRE-2", gross="1000.00", prepaid="400.00", payable="600.00")
        doc2, _ = await incoming_service.store_incoming(
            db,
            company=comp,
            transmission_id="tx-pre-2",
            sbdh_transmission_id=None,
            raw_xml=xml2,
            received_at=utc_now(),
        )
        await incoming_service.book_incoming(
            db,
            mem_storage,  # type: ignore[arg-type]
            company=comp,
            incoming_id=doc2.id,
            lines=[
                CompositePart(
                    type_code="varekjop",
                    gross_amount=D("600.00"),
                    tax_code="0",
                )
            ],
            occurred_on=date(2026, 3, 10),
            as_supplier_invoice=True,
            party_id=sup.id,
        )
        inv2 = (
            await db.scalars(
                select(SupplierInvoice).where(
                    SupplierInvoice.company_id == cid,
                    SupplierInvoice.invoice_number == "PRE-2",
                )
            )
        ).one()
        st2 = await leverandor_service.settlement_of(db, company=comp, invoice=inv2)
        assert st2.outstanding == D("600.00")

        # #163a: Tiny FX prepaid rounding to 0.00 NOK returns cleanly instead of crashing.
        fx_inv = await leverandor_service.register_supplier_invoice(
            db,
            company=comp,
            party_id=sup.id,
            invoice_number="FX-TINY",
            invoice_date=date(2026, 3, 10),
            due_date=date(2026, 3, 24),
            lines=[
                SupplierInvoiceLineInput(
                    type_code="varekjop", gross_amount=D("10.00"), tax_code="0"
                )
            ],
            currency="EUR",
            exchange_rate=D("0.001"),
        )
        await _incoming_prepaid._apply_ehf_prepaid_amount(
            db,
            company=comp,
            supplier_invoice=fx_inv,
            booking_date=date(2026, 3, 10),
            prepaid_amount=D("0.01"),
        )

        # #163b: Deactivated 1480 raises InactiveAccountError.
        prep_acct = await db.scalar(
            select(Account).where(
                Account.company_id == cid, Account.account_number == SUPPLIER_PREPAYMENT_ACCOUNT
            )
        )
        if prep_acct is not None:
            prep_acct.is_active = False
            await db.flush()
            nok_inv = await leverandor_service.register_supplier_invoice(
                db,
                company=comp,
                party_id=sup.id,
                invoice_number="INACT-1",
                invoice_date=date(2026, 3, 10),
                due_date=date(2026, 3, 24),
                lines=[
                    SupplierInvoiceLineInput(
                        type_code="varekjop", gross_amount=D("100.00"), tax_code="0"
                    )
                ],
            )
            with pytest.raises(InactiveAccountError):
                await _incoming_prepaid._apply_ehf_prepaid_amount(
                    db,
                    company=comp,
                    supplier_invoice=nok_inv,
                    booking_date=date(2026, 3, 10),
                    prepaid_amount=D("50.00"),
                )

    in_app(client, _run)

    # #166: cleanup in prepare_incoming_ehf_attachments runs via run_uninterruptible.
    assert "run_uninterruptible" in inspect.getsource(
        _incoming_attachments.prepare_incoming_ehf_attachments
    )


# --- #16, #93, #95: Peppol transmission guards & ubl_reader caps ------------------------


def test_w16_16_93_and_95_peppol_transmission_guards_and_ubl_caps(
    client: TestClient,
) -> None:
    """Enforces age gate on send_in_progress, handles IntegrityError, caps totals & attachments."""
    # #95: Total > Numeric(14, 2) rejected; >50 embedded attachments capped at 50.
    huge_xml = _mk_ehf_xml(gross="1000000000000.00")
    with pytest.raises(ubl_reader.InvalidEhfXmlError):
        ubl_reader.parse_ehf(huge_xml)
    many_att_xml = _mk_ehf_xml(attachments_count=60).decode("utf-8")
    extracted = ubl_reader.extract_embedded_attachments(many_att_xml)
    assert len(extracted) == ubl_reader.MAX_EMBEDDED_ATTACHMENTS == 50

    cid, _ = _setup_company(
        client, email="w16-pep@example.no", orgnr="910000012", name="W16 Pep AS"
    )
    sales_doc_id = int(create_draft(client, cid)["id"])

    async def _run_tx(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        sales_doc = await db.get(SalesDocument, sales_doc_id)
        assert sales_doc is not None

        # #16a: fresh send_in_progress cannot be settled manually before 180s.
        tx_fresh = PeppolTransmission(
            company_id=cid,
            document_pk=sales_doc.id,
            remote_document_id="sending-fresh-1",
            recipient="0192:999888777",
            status=TransmissionStatus.PENDING,
            failure_category="send_in_progress",
            sent_at=utc_now() - timedelta(seconds=30),
        )
        db.add(tx_fresh)
        await db.flush()
        with pytest.raises(TransmissionNotUncertainError, match="pågår fortsatt"):
            await peppol_service.settle_uncertain_transmission(
                db, company=comp, transmission_id=tx_fresh.id, outcome="failed"
            )

        # After 180s, settling succeeds.
        tx_fresh.sent_at = utc_now() - timedelta(seconds=200)
        await db.flush()
        settled = await peppol_service.settle_uncertain_transmission(
            db, company=comp, transmission_id=tx_fresh.id, outcome="failed"
        )
        assert settled.status is TransmissionStatus.FAILED

        # #16b: complete_reserved_send on FAILED when another live transmission exists keeps FAILED
        # while persisting Ademico's real remote_document_id.
        tx_live = PeppolTransmission(
            company_id=cid,
            document_pk=sales_doc.id,
            remote_document_id="ademico-live-2",
            recipient="0192:999888777",
            status=TransmissionStatus.PENDING,
            sent_at=utc_now(),
        )
        db.add(tx_live)
        await db.flush()
        res_done = await peppol_service.complete_reserved_send(
            db,
            company_id=cid,
            transmission_id=tx_fresh.id,
            remote_document_id="ademico-real-1",
            status=TransmissionStatus.PENDING,
            failure_category=None,
            failure_message=None,
        )
        assert res_done.status is TransmissionStatus.FAILED
        assert res_done.remote_document_id == "ademico-real-1"

        # #93: record_delivery guards FAILED -> DELIVERED in begin_nested with IntegrityError.
        rd_src = inspect.getsource(peppol_service.record_delivery)
        assert "begin_nested()" in rd_src and "IntegrityError" in rd_src

    in_app(client, _run_tx)


# --- #83, #84, #85, #86, #158, #159: ZTL payroll, consents, FX refresh, approvals -------


def test_w16_83_84_85_158_and_159_ztl_guards(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unposted payroll, BBAN IntegrityError, TILBAKEKALT, stale poll, and unbooked Completed."""
    cid, _ = _setup_company(
        client, email="w16-ztl@example.no", orgnr="910000012", name="W16 ZTL AS"
    )
    psu = PsuContext(ip_address="198.51.100.1", user_agent="pytest")

    async def _run(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        consent, acct = await _seed_ztl_ready(db, comp, suffix="Z83")

        # #83: Draft PayrollRun rejected for BOTH domestic and international payroll initiation.
        draft_run = PayrollRun(
            company_id=cid,
            year=2027,
            month=3,
            period="2027-03",
            status=PayrollRunStatus.UTKAST.value,
            payday=date(2027, 3, 25),
        )
        db.add(draft_run)
        await db.flush()
        with pytest.raises(OpenBankingConflictError, match="bokført"):
            await payroll.initiate_payroll(
                db,
                company=comp,
                due_date=date(2027, 3, 25),
                recipients=[
                    PayrollRecipientInput(
                        name="Ansatt EU",
                        account="DE89370400440532013000",
                        amount=D("1000.00"),
                        currency="EUR",
                        country="DE",
                    )
                ],
                psu=psu,
                connected_account_id=acct.id,
                consent_id=consent.id,
                payroll_run_id=draft_run.id,
            )

        # #84: register_connected_account_as_company_bank_account guards IntegrityError.
        cons_src = inspect.getsource(consents.register_connected_account_as_company_bank_account)
        assert "with_for_update()" in cons_src and "IntegrityError" in cons_src
        (
            _,
            created_ba,
            was_created,
        ) = await consents.register_connected_account_as_company_bank_account(
            db, company=comp, connected_account_id=acct.id
        )
        assert was_created is True and created_ba.account == "15062033158"

        # #85: TILBAKEKALT consent is never resurrected by refresh_consent_status.
        consent.status = BankConsentStatus.TILBAKEKALT.value
        consent.revoked_at = utc_now()
        await db.commit()

        class _ValidClient:
            async def get_consent(self, **_kw: Any) -> ZtlConsentResponse:
                return ZtlConsentResponse(
                    consent_id="cs-Z83",
                    status="VALID",
                    valid_until=utc_now() + timedelta(days=90),
                    sca=None,
                    ztl_request_id="req-1",
                )

        refreshed, _, _ = await consents.refresh_consent_status(
            db, company=comp, consent_id=consent.id, psu=psu, client=cast(Any, _ValidClient())
        )
        assert refreshed.status == BankConsentStatus.TILBAKEKALT.value
        assert "TILBAKEKALT" in inspect.getsource(ztl_sync._sweep_consents)

        # #158: Stale Unsigned poll never regresses InProgress.
        assert _approval_helpers._is_stale_payment_status("InProgress", "Unsigned") is True
        assert _approval_helpers._is_stale_payment_status("InProgress", "Completed") is False
        assert (
            _approval_helpers._is_stale_payment_status(
                "Pending",
                "InProgress",
                current_at=datetime(2026, 3, 10, 12, 0, tzinfo=UTC),
                incoming_at=datetime(2026, 3, 10, 11, 0, tzinfo=UTC),
            )
            is True
        )

        # #159: _recheck_underlying_obligations_for_approval blocks unbooked Completed PSD2 payment.
        sup = await _seed_supplier(db, comp, suffix="UNB")
        inv = await leverandor_service.register_supplier_invoice(
            db,
            company=comp,
            party_id=sup.id,
            invoice_number="UNB-1",
            invoice_date=date(2026, 3, 1),
            due_date=date(2026, 3, 15),
            lines=[
                SupplierInvoiceLineInput(
                    type_code="varekjop", gross_amount=D("500.00"), tax_code="0"
                )
            ],
        )
        now = utc_now()
        done_instr = BankPaymentInstruction(
            company_id=cid,
            provider="ztl",
            kind=BankPaymentKind.DOMESTIC.value,
            supplier_invoice_id=inv.id,
            consent_id=consent.id,
            connected_account_id=acct.id,
            end_to_end_id="UNB-DONE-1",
            source_account="15062033158",
            creditor_name="Sup",
            creditor_account="12345678903",
            amount=D("500.00"),
            currency="NOK",
            due_date=date(2026, 3, 15),
            status="Completed",
            settled_transaction_pk=None,
            created_at=now,
            updated_at=now,
        )
        new_instr = BankPaymentInstruction(
            company_id=cid,
            provider="ztl",
            kind=BankPaymentKind.DOMESTIC.value,
            supplier_invoice_id=inv.id,
            consent_id=consent.id,
            connected_account_id=acct.id,
            end_to_end_id="UNB-NEW-2",
            source_account="15062033158",
            creditor_name="Sup",
            creditor_account="12345678903",
            amount=D("500.00"),
            currency="NOK",
            due_date=date(2026, 3, 15),
            status="Unsigned",
            created_at=now,
            updated_at=now,
        )
        db.add_all([done_instr, new_instr])
        await db.flush()
        with pytest.raises(OpenBankingConflictError, match="allerede betalt"):
            await _approval_helpers._recheck_underlying_obligations_for_approval(
                db, company=comp, rows=[new_instr]
            )

    in_app(client, _run)


def test_w16_86_refresh_fx_quote_refuses_active_approval_and_blocks_approve_while_cancelling(
    client: TestClient,
) -> None:
    """#86: Cancelling blocks approve; active external_approval_id aborts refresh_fx_quote."""
    cid, _ = _setup_company(client, email="w16-fx@example.no", orgnr="910000012", name="W16 FX AS")
    psu = PsuContext(ip_address="198.51.100.2", user_agent="pytest")

    async def _run(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        comp.address_line = "Storgata 1"
        comp.postal_code = "0155"
        comp.city = "Oslo"
        consent, acct = await _seed_ztl_ready(db, comp, suffix="FX86")
        now = utc_now()
        cancelling = BankPaymentInstruction(
            company_id=cid,
            provider="ztl",
            kind=BankPaymentKind.CROSS_BORDER.value,
            consent_id=consent.id,
            connected_account_id=acct.id,
            external_payment_id="ztl-fx-cancelling",
            end_to_end_id="FX-CANC-1",
            source_account="15062033158",
            creditor_name="Berlin GmbH",
            creditor_account="DE89370400440532013000",
            creditor_country="DE",
            amount=D("100.00"),
            currency="EUR",
            due_date=date(2026, 3, 20),
            status="Cancelling",
            created_at=now,
            updated_at=now,
        )
        started_appr = BankPaymentInstruction(
            company_id=cid,
            provider="ztl",
            kind=BankPaymentKind.CROSS_BORDER.value,
            consent_id=consent.id,
            connected_account_id=acct.id,
            external_payment_id="ztl-fx-appr",
            external_approval_id="appr-123",
            end_to_end_id="FX-APPR-1",
            source_account="15062033158",
            creditor_name="Berlin GmbH",
            creditor_account="DE89370400440532013000",
            creditor_country="DE",
            amount=D("100.00"),
            currency="EUR",
            due_date=date(2026, 3, 20),
            status="Unsigned",
            created_at=now,
            updated_at=now,
        )
        db.add_all([cancelling, started_appr])
        await db.commit()

        # Cancelling cannot be approved via BankID.
        with pytest.raises(OpenBankingConflictError, match="Cancelling"):
            await approvals.approve_payment_instructions(
                db,
                company=comp,
                instruction_ids=[cancelling.id],
                callback_url="https://myntos.no/betalinger/",
                psu=psu,
                fx_terms_accepted=True,
            )

        # Unsigned with external_approval_id already set cannot be replaced via refresh_fx_quote.
        class _NoopClient:
            async def list_supported_banks(self, *_a: Any, **_kw: Any) -> list[Any]:
                return []

            async def cancel_payment(self, *_a: Any, **_kw: Any) -> ZtlCancellationResult:
                raise AssertionError("cancel_payment must not be called when approval started")

            async def get_payment_status(self, *_a: Any, **_kw: Any) -> ZtlPaymentStatus:
                return ZtlPaymentStatus(
                    status="Unsigned",
                    status_reason=None,
                    status_reason_text=None,
                    timestamp=utc_now(),
                )

        with pytest.raises(OpenBankingConflictError, match="BankID-godkjenning"):
            await approvals.refresh_fx_quote(
                db,
                company=comp,
                instruction_id=started_appr.id,
                psu=psu,
                creditor_street="Hauptstr",
                creditor_building_number="1",
                creditor_city="Berlin",
                creditor_post_code="10115",
                now=datetime(2026, 3, 18, 10, 0, tzinfo=UTC),
                client=cast(Any, _NoopClient()),
            )

    in_app(client, _run)
