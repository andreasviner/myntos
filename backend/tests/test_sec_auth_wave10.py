"""Wave 10 security regression tests for auth commits, db lock tracking, approvals & EN i18n.

Covers `#298` (`#297` items #1, #7, #14, #16, #39 + `#301` EN parity):
- Item 1 (`#297` #1): ``agent_keys.note_use`` returns ``bool``; ``get_caller``,
  ``resolve_access_token(..., record_use=True)``, and
  ``resolve_integration_key(..., record_use=True)`` commit ``last_used_at``
  immediately so subsequent ``release_db_before_io`` releases cleanly instead
  of holding a dirty ``agent_key`` row lock across slow external I/O.
- Item 2 (`#297` #7): ``_snap_filing`` for ``/skattemelding/innsendinger/{id}/send``
  hashes queued ``SkattemeldingAttachment`` rows for ``(company_id, year)``, and
  ``/godkjenning/`` renders the attachment count and filenames.
- Item 3 (`#297` #14): ``db/session.py`` tracks active ``FOR UPDATE`` / ``FOR SHARE``
  / ``pg_advisory_xact_lock`` locks separately via ``has_active_tx_locks``, unwraps
  ``TextualSelect`` and ``FromStatement`` wrappers, detects ``setval``/``nextval``/
  ``EXPLAIN ANALYZE``, pins advisory xact locks to the root tx, and cleans up
  tracking sets via ``after_transaction_end`` on outer-savepoint rollback and
  ``db.close()``.
- Item 4 (`#297` #16): TOCTOU snapshotters and ``/godkjenning/`` target cards for
  ``faktura/{id}/{innbetalinger,purringer,tapsfor,refusjon}``,
  ``bank/linjer/{id}/flere-fakturaer``, ``leverandorfakturaer/{id}/avregn``,
  ``leverandorfakturaer/forskudd/{id}/avregn``, ``betalinger/ocr/{id}/bokfor``,
  and ``mottak/epost/{id}/bokfor`` (``extra_mail_ids``).
- Item 5 (`#297` #39): ``approval_targets.describe`` accepts ``form`` so
  ``POST .../inngaende-balanse/csv`` only renders ``(erstatter bilag ...)`` when
  ``korriger=true`` in the multipart form payload.
- Item 6 (`#301`): EN localization parity for Wave 10 Altinn in-flight recovery and
  skattemelding submission guard messages.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Integer, String, event, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from myntos.auth import (
    _approval_fingerprints_ops_settlement,
    agent_keys,
    approval_fingerprints,
    approval_targets,
    integration_keys,
)
from myntos.core import error_messages_en
from myntos.core.clock import as_utc, utc_now
from myntos.core.i18n_audit import looks_like_untranslated_norwegian
from myntos.db.session import (
    _raw_sql_acquires_lock,
    _raw_sql_is_write,
    has_active_tx_locks,
    has_uncommitted_writes,
    release_db_before_io,
)
from myntos.domain.arsoppgjor import opening as arsoppgjor_opening
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import OcrImportFile
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceReminder,
    InvoiceStatus,
    ReminderKind,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    CompanyMembership,
    IntegrationPurpose,
    OrganizationRole,
    User,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import CREDIT_NOTE_REFUND_VOUCHER_TYPE
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    CompanyBankAccount,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.leverandor.models import (
    SupplierInvoice,
    SupplierPrepayment,
    SupplierPrepaymentApplication,
)
from myntos.domain.mottak.models import (
    IncomingMailDocument,
    MailDocumentSource,
    MailDocumentStatus,
)
from myntos.skattemelding.models import (
    SkattemeldingAttachment,
    SkattemeldingFiling,
    SkattemeldingStatus,
)
from tests.conftest import register, write


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000012",
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email, full_name="Wave10 Test")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": orgnr, "name": f"Wave10 {email}"},
    )
    assert resp.status_code == 201, resp.text
    return session, resp.json()


async def _make_db_session(database_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _ensure_account(
    db: AsyncSession, company_id: int, number: str, account_type: AccountType
) -> Account:
    acc = await db.scalar(
        select(Account).where(Account.company_id == company_id, Account.account_number == number)
    )
    if acc is None:
        acc = Account(
            company_id=company_id,
            account_number=number,
            description=f"Konto {number}",
            account_type=account_type,
        )
        db.add(acc)
        await db.flush()
    return acc


async def _ensure_journal(db: AsyncSession, company_id: int, code: str) -> Journal:
    journal = await db.scalar(
        select(Journal).where(Journal.company_id == company_id, Journal.journal_id == code)
    )
    if journal is None:
        journal = Journal(
            company_id=company_id,
            journal_id=code,
            description=f"Journal {code}",
            journal_type="diverse",
        )
        db.add(journal)
        await db.flush()
    return journal


async def _post_voucher(
    db: AsyncSession,
    company_id: int,
    *,
    tx_date: date,
    tx_id: str,
    debit_acc: str,
    credit_acc: str,
    amount: Decimal,
    journal_code: str = "BILAG",
    voucher_type: str = "bilag",
    settles_document_pk: int | None = None,
    settles_supplier_invoice_pk: int | None = None,
    settles_on_debit: bool = False,
) -> Transaction:
    journal = await _ensure_journal(db, company_id, journal_code)
    d_acc = await _ensure_account(
        db,
        company_id,
        debit_acc,
        AccountType.EIENDEL if debit_acc.startswith("1") else AccountType.KOSTNAD,
    )
    c_acc = await _ensure_account(
        db,
        company_id,
        credit_acc,
        AccountType.GJELD if credit_acc.startswith("2") else AccountType.INNTEKT,
    )
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=tx_id,
        financial_year=tx_date.year,
        period=tx_date.month,
        transaction_date=tx_date,
        gl_posting_date=tx_date,
        voucher_type=voucher_type,
        description=f"Test {tx_id}",
        posted_at=utc_now(),
    )
    db.add(tx)
    await db.flush()
    db.add_all(
        [
            TransactionLine(
                transaction_pk=tx.id,
                record_id="1",
                account_id=d_acc.id,
                debit=amount,
                credit=Decimal("0.00"),
                description="Debet",
                settles_document_pk=settles_document_pk if settles_on_debit else None,
                settles_supplier_invoice_pk=(
                    settles_supplier_invoice_pk if settles_on_debit else None
                ),
            ),
            TransactionLine(
                transaction_pk=tx.id,
                record_id="2",
                account_id=c_acc.id,
                debit=Decimal("0.00"),
                credit=amount,
                description="Kredit",
                settles_document_pk=None if settles_on_debit else settles_document_pk,
                settles_supplier_invoice_pk=(
                    None if settles_on_debit else settles_supplier_invoice_pk
                ),
            ),
        ]
    )
    await db.flush()
    return tx


async def _create_party(
    db: AsyncSession,
    company_id: int,
    *,
    party_type: PartyType,
    party_id: str,
    name: str,
) -> Party:
    acc_no = "1500" if party_type is PartyType.KUNDE else "2400"
    acc_type = AccountType.EIENDEL if party_type is PartyType.KUNDE else AccountType.GJELD
    bal_acc = await _ensure_account(db, company_id, acc_no, acc_type)
    party = Party(
        company_id=company_id,
        party_type=party_type,
        party_id=party_id,
        name=name,
        balance_account_id=bal_acc.id,
    )
    db.add(party)
    await db.flush()
    return party


async def _seed_issued_invoice(
    db: AsyncSession,
    company: Company,
    party: Party,
    *,
    doc_number: str,
    amount: Decimal,
    tx_id: str,
    kid: str | None = None,
    doc_type: DocumentType = DocumentType.FAKTURA,
    credits_document_pk: int | None = None,
) -> SalesDocument:
    if doc_type is DocumentType.FAKTURA:
        tx = await _post_voucher(
            db,
            company.id,
            tx_date=date(2025, 5, 1),
            tx_id=tx_id,
            debit_acc="1500",
            credit_acc="3000",
            amount=amount,
            journal_code="SALG",
            voucher_type="faktura",
        )
    else:
        tx = await _post_voucher(
            db,
            company.id,
            tx_date=date(2025, 5, 2),
            tx_id=tx_id,
            debit_acc="3000",
            credit_acc="1500",
            amount=amount,
            journal_code="SALG",
            voucher_type="kreditnota",
        )
    doc = SalesDocument(
        company_id=company.id,
        document_type=doc_type,
        status=InvoiceStatus.UTSTEDT,
        document_number=doc_number,
        party_id=party.id,
        buyer_name=party.name,
        seller_name=company.name,
        seller_orgnr=company.orgnr,
        issue_date=date(2025, 5, 1),
        delivery_date=date(2025, 5, 1),
        due_date=date(2025, 5, 15),
        payment_reference=kid,
        transaction_pk=tx.id,
        credits_document_pk=credits_document_pk,
        issued_at=utc_now(),
    )
    db.add(doc)
    await db.flush()
    db.add(
        SalesDocumentLine(
            document_pk=doc.id,
            line_no=1,
            description="Konsulenttjenester",
            quantity=Decimal("1"),
            unit_price=amount,
            tax_code="0",
            tax_rate=Decimal("0.000000"),
            income_account_number="3000",
            net_amount=amount,
            vat_amount=Decimal("0.00"),
        )
    )
    await db.flush()
    return doc


# ---------------------------------------------------------------------------
# Item 1 (#297 #1): Immediate commit of agent/integration key last_used_at
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_wave10_agent_and_integration_key_note_use_commits_immediately(
    client: TestClient, database_url: str
) -> None:
    """#297 #1: note_use commits immediately across deps, agent_keys, and integration_keys."""
    session_data, company_data = _setup_company(client, email="w10-noteuse@example.com")
    cid = int(company_data["id"])
    uid = int(session_data["user"]["id"])

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            company = await db.get(Company, cid)
            user = await db.get(User, uid)
            assert company is not None and user is not None
            company.agent_access_enabled = True
            membership = await db.scalar(
                select(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == uid,
                )
            )
            assert membership is not None

            issued = await agent_keys.issue_key(
                db,
                company=company,
                membership=membership,
                user=user,
                name="Wave10 Key",
                scopes=frozenset({AgentKeyScope.READ}),
            )
            now = utc_now()
            assert agent_keys.note_use(issued.key, "test-agent", now) is True
            assert (
                agent_keys.note_use(issued.key, "test-agent", now + timedelta(seconds=30)) is False
            )
            assert agent_keys.note_use(issued.key, "test-agent", now + timedelta(minutes=2)) is True

            pair = await agent_keys.exchange_connection_key(
                db, issued.connection_key, client="pytest-agent"
            )
            agent_key_id = pair.key.id
            access_token = pair.access_token

            ik = await integration_keys.issue_integration_key(
                db,
                company=company,
                membership=membership,
                user=user,
                name="Wave10 Integration",
                addresses=("203.0.113.10/32",),
                purpose=IntegrationPurpose.FAKTURA,
            )
            ik_id = ik.key.id
            ik_secret = ik.secret

            stale = utc_now() - timedelta(minutes=10)
            pair.key.last_used_at = stale
            ik.key.last_used_at = stale
            await db.commit()

        # resolve_access_token(..., record_use=True) commits last_used_at immediately.
        async with sm() as db:
            access = await agent_keys.resolve_access_token(db, access_token, record_use=True)
            assert access.key.last_used_at is not None
            assert access.key.last_used_at > stale
            assert has_uncommitted_writes(db) is False
            assert has_active_tx_locks(db) is False
            assert await release_db_before_io(db) is True

        # resolve_integration_key(..., record_use=True) commits last_used_at immediately.
        async with sm() as db:
            ik_access = await integration_keys.resolve_integration_key(
                db, ik_secret, record_use=True
            )
            assert ik_access.key.last_used_at is not None
            assert ik_access.key.last_used_at > stale
            assert has_uncommitted_writes(db) is False
            assert has_active_tx_locks(db) is False
            assert await release_db_before_io(db) is True

        # Backdate again and call a read-only route via HTTP (api/deps.py:get_caller).
        async with sm() as db:
            key_row = await db.get(AgentKey, agent_key_id)
            assert key_row is not None
            key_row.last_used_at = stale
            await db.commit()

        resp = client.get(
            f"/api/v1/companies/{cid}",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert resp.status_code == 200, resp.text

        async with sm() as db:
            refreshed = await db.get(AgentKey, agent_key_id)
            assert refreshed is not None and refreshed.last_used_at is not None
            assert as_utc(refreshed.last_used_at) > stale
            ik_row = await db.get(AgentKey, ik_id)
            assert ik_row is not None and ik_row.last_used_at is not None
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# Item 2 (#297 #7): Skattemelding attachments in TOCTOU fingerprint & target card
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_wave10_skattemelding_filing_snapshot_and_target_include_attachments(
    client: TestClient, database_url: str
) -> None:
    """#297 #7: Adding, mutating, or deleting SkattemeldingAttachment invalidates /send."""
    _, company_data = _setup_company(client, email="w10-skatt@example.com")
    cid = int(company_data["id"])
    app = client.app

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            company = await db.get(Company, cid)
            assert company is not None
            filing = SkattemeldingFiling(
                company_id=cid,
                year=2025,
                status=SkattemeldingStatus.VALIDERT.value,
                melding_id="SKI:755:99001",
                partsnummer=3001570199,
                request_xml="<envelope/>",
                content_hash="a" * 64,
                answers={},
                has_auditor=False,
                aarsresultat=Decimal("100000.00"),
                skattemessig_resultat=Decimal("100000.00"),
                beregnet_skatt=Decimal("22000.00"),
                findings=[],
                validation_status="validertOK",
                validation_xml="<ok/>",
            )
            db.add(filing)
            await db.flush()
            filing_id = filing.id
            path = f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing_id}/send"

            fp0 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", path, body=None, role=OrganizationRole.OWNER
            )
            t0 = await approval_targets.describe(
                db, app, company, "POST", path, role=OrganizationRole.OWNER, body=None
            )
            assert t0 == ["Skattemeldingen for 2025"]

            att1 = SkattemeldingAttachment(
                company_id=cid,
                year=2025,
                filename="spesifikasjon.pdf",
                content_type="application/pdf",
                byte_size=1024,
                sha256="1" * 64,
                storage_key=f"c/{cid}/skatt/2025/att1.pdf",
            )
            db.add(att1)
            await db.flush()

            fp1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", path, body=None, role=OrganizationRole.OWNER
            )
            t1 = await approval_targets.describe(
                db, app, company, "POST", path, role=OrganizationRole.OWNER, body=None
            )
            assert fp1 != fp0
            assert t1 == ["Skattemeldingen for 2025 (med 1 vedlegg: spesifikasjon.pdf)"]

            # Replacing content (sha256) must change fingerprint.
            att1.sha256 = "2" * 64
            await db.flush()
            fp2 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", path, body=None, role=OrganizationRole.OWNER
            )
            assert fp2 != fp1

            # 4 attachments renders first 3 names + "og 1 flere" without em dashes.
            for idx in range(2, 5):
                db.add(
                    SkattemeldingAttachment(
                        company_id=cid,
                        year=2025,
                        filename=f"vedlegg-{idx}.pdf",
                        content_type="application/pdf",
                        byte_size=512 * idx,
                        sha256=str(idx) * 64,
                        storage_key=f"c/{cid}/skatt/2025/att{idx}.pdf",
                    )
                )
            await db.flush()
            t4 = await approval_targets.describe(
                db, app, company, "POST", path, role=OrganizationRole.OWNER, body=None
            )
            assert len(t4) == 1
            assert (
                "med 4 vedlegg: spesifikasjon.pdf, vedlegg-2.pdf, vedlegg-3.pdf og 1 flere" in t4[0]
            )
            assert "\u2014" not in t4[0]

            # Deleting an attachment must invalidate fingerprint again.
            await db.delete(att1)
            await db.flush()
            fp3 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", path, body=None, role=OrganizationRole.OWNER
            )
            assert fp3 not in {fp0, fp1, fp2}
            await db.rollback()
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# Item 3 (#297 #14): Lock tracking, TextualSelect/FromStatement, cleanup
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_wave10_db_session_lock_and_wrapper_tracking() -> None:
    """#297 #14: FOR UPDATE, wrappers, raw SQL locks/writes, savepoint & close cleanup."""

    class _Base(DeclarativeBase):
        pass

    class _Row(_Base):
        __tablename__ = "_w10_row"
        id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
        name: Mapped[str] = mapped_column(String(64), nullable=False)

    assert _raw_sql_is_write("SELECT 1") is False
    assert _raw_sql_is_write("EXPLAIN SELECT 1") is False
    assert _raw_sql_is_write("EXPLAIN (ANALYZE, BUFFERS) SELECT 1") is True
    assert _raw_sql_is_write("SELECT nextval('invoice_seq')") is True
    assert _raw_sql_is_write("SELECT setval('invoice_seq', 42)") is True
    assert _raw_sql_acquires_lock("SELECT 1") is False
    assert _raw_sql_acquires_lock("SELECT id FROM company WHERE id = 1 FOR UPDATE") is True
    assert _raw_sql_acquires_lock("SELECT id FROM company WHERE id = 1 FOR NO KEY UPDATE") is True
    assert _raw_sql_acquires_lock("SELECT id FROM company WHERE id = 1 FOR SHARE") is True
    assert _raw_sql_acquires_lock("SELECT id FROM company WHERE id = 1 FOR KEY SHARE") is True
    assert _raw_sql_acquires_lock("SELECT pg_advisory_xact_lock(12345)") is True
    assert _raw_sql_acquires_lock("SELECT pg_try_advisory_xact_lock_shared(1, 2)") is True

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def _set_pysqlite_isolation(dbapi_conn: Any, _rec: Any) -> None:
        dbapi_conn.isolation_level = None

    @event.listens_for(engine.sync_engine, "begin")
    def _emit_begin(conn: Any) -> None:
        conn.exec_driver_sql("BEGIN")

    try:
        async with engine.begin() as conn:
            await conn.run_sync(_Base.metadata.create_all)
        sm = async_sessionmaker(engine, expire_on_commit=False)

        async with sm() as db:
            db.add(_Row(name="seed"))
            await db.commit()

        # 1. select(...).with_for_update() sets has_active_tx_locks (not dirty) and blocks release.
        async with sm() as db:
            await db.scalars(select(_Row).with_for_update())
            assert has_uncommitted_writes(db) is False
            assert has_active_tx_locks(db) is True
            assert await release_db_before_io(db) is False
            assert db.in_transaction() is True
            await db.rollback()
            assert has_active_tx_locks(db) is False

        # 2. TextualSelect wrapper (text(...).columns(...)) distinguishes read vs INSERT RETURNING.
        async with sm() as db:
            read_ts = text("SELECT id, name FROM _w10_row").columns(_Row.id, _Row.name)
            await db.execute(read_ts)
            assert has_uncommitted_writes(db) is False
            assert await release_db_before_io(db) is True

            write_ts = text(
                "INSERT INTO _w10_row (name) VALUES ('txsel') RETURNING id, name"
            ).columns(_Row.id, _Row.name)
            await db.execute(write_ts)
            assert has_uncommitted_writes(db) is True
            assert await release_db_before_io(db) is False
            await db.rollback()

        # 3. FromStatement wrapper (select(M).from_statement(text(...))) unwraps writes properly.
        async with sm() as db:
            from_read = select(_Row).from_statement(text("SELECT id, name FROM _w10_row"))
            await db.scalars(from_read)
            assert has_uncommitted_writes(db) is False
            assert await release_db_before_io(db) is True

            from_write = select(_Row).from_statement(
                text("INSERT INTO _w10_row (name) VALUES ('fromstmt') RETURNING id, name")
            )
            await db.scalars(from_write)
            assert has_uncommitted_writes(db) is True
            assert await release_db_before_io(db) is False
            await db.rollback()

        # 4. Outer savepoint rollback directly past an active inner savepoint cleans both sets.
        async with sm() as db:
            await db.scalar(select(_Row.id).limit(1))
            sp_outer = await db.begin_nested()
            await db.begin_nested()
            db.add(_Row(name="inner_sp"))
            await db.flush()
            await db.scalars(select(_Row).with_for_update())
            assert has_uncommitted_writes(db) is True
            assert has_active_tx_locks(db) is True
            await sp_outer.rollback()
            assert has_uncommitted_writes(db) is False
            assert has_active_tx_locks(db) is False
            assert await release_db_before_io(db) is True

        # 5. db.close() clears dirty/locked tx IDs cleanly.
        async with sm() as db:
            db.add(_Row(name="before_close"))
            await db.flush()
            await db.scalars(select(_Row).with_for_update())
            assert has_uncommitted_writes(db) is True
            assert has_active_tx_locks(db) is True
            await db.close()
            await db.scalar(select(_Row.id).limit(1))
            assert has_uncommitted_writes(db) is False
            assert has_active_tx_locks(db) is False
            assert await release_db_before_io(db) is True
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# Item 4 (#297 #16): Settlement, OCR, multi-match, avregn, extra_mail_ids
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_wave10_sales_document_settlement_and_reminder_fingerprints(
    client: TestClient, database_url: str
) -> None:
    """#297 #16: Faktura payment/reminder/write-off/refund paths track live settlement state."""
    _, company_data = _setup_company(client, email="w10-faktura@example.com")
    cid = int(company_data["id"])
    app = client.app

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            company = await db.get(Company, cid)
            assert company is not None
            customer = await _create_party(
                db, cid, party_type=PartyType.KUNDE, party_id="K-W10-1", name="Kunde Nord AS"
            )

            inv = await _seed_issued_invoice(
                db,
                company,
                customer,
                doc_number="2025-0001",
                amount=Decimal("1000.00"),
                tx_id="S-2025-1",
            )
            inv_id = inv.id
            paths = [
                f"/api/v1/companies/{cid}/faktura/{inv_id}/innbetalinger",
                f"/api/v1/companies/{cid}/faktura/{inv_id}/purringer",
                f"/api/v1/companies/{cid}/faktura/{inv_id}/tapsfor",
            ]
            before_fps = [
                await approval_fingerprints.compute_target_fingerprint(
                    db, app, company, "POST", p, body=None, role=OrganizationRole.OWNER
                )
                for p in paths
            ]

            await _post_voucher(
                db,
                cid,
                tx_date=date(2025, 5, 10),
                tx_id="B-2025-1",
                debit_acc="1920",
                credit_acc="1500",
                amount=Decimal("400.00"),
                settles_document_pk=inv_id,
            )
            after_pay_fps = [
                await approval_fingerprints.compute_target_fingerprint(
                    db, app, company, "POST", p, body=None, role=OrganizationRole.OWNER
                )
                for p in paths
            ]
            for before, after in zip(before_fps, after_pay_fps, strict=True):
                assert after != before

            db.add(
                InvoiceReminder(
                    company_id=cid,
                    sales_document_id=inv_id,
                    kind=ReminderKind.BETALINGSPAMINNELSE,
                    sequence_no=1,
                    sent_date=date(2025, 5, 20),
                    new_due_date=date(2025, 6, 3),
                    principal_amount=Decimal("600.00"),
                    fee_amount=Decimal("0.00"),
                    interest_amount=Decimal("0.00"),
                    interest_rate=Decimal("0.000000"),
                    total_amount=Decimal("600.00"),
                    pdf_storage_key=f"c/{cid}/rem/1.pdf",
                    pdf_sha256="9" * 64,
                )
            )
            await db.flush()
            after_rem_fps = [
                await approval_fingerprints.compute_target_fingerprint(
                    db, app, company, "POST", p, body=None, role=OrganizationRole.OWNER
                )
                for p in paths
            ]
            for pay_fp, rem_fp in zip(after_pay_fps, after_rem_fps, strict=True):
                assert rem_fp != pay_fp

            cn = await _seed_issued_invoice(
                db,
                company,
                customer,
                doc_number="2025-0002",
                amount=Decimal("250.00"),
                tx_id="S-2025-2",
                doc_type=DocumentType.KREDITNOTA,
                credits_document_pk=inv_id,
            )
            cn_path = f"/api/v1/companies/{cid}/faktura/{cn.id}/refusjon"
            fp_cn0 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", cn_path, body=None, role=OrganizationRole.OWNER
            )
            await _post_voucher(
                db,
                cid,
                tx_date=date(2025, 5, 25),
                tx_id="B-2025-2",
                debit_acc="1500",
                credit_acc="1920",
                amount=Decimal("100.00"),
                voucher_type=CREDIT_NOTE_REFUND_VOUCHER_TYPE,
                settles_document_pk=cn.id,
                settles_on_debit=True,
            )
            fp_cn1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", cn_path, body=None, role=OrganizationRole.OWNER
            )
            assert fp_cn1 != fp_cn0
            await db.rollback()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_wave10_bank_flere_fakturaer_and_ocr_file_fingerprints(
    client: TestClient, database_url: str
) -> None:
    """#297 #16: Bank flere-fakturaer hashes body targets; OCR bokfor hashes live KID matches."""
    _, company_data = _setup_company(client, email="w10-bank-ocr@example.com")
    cid = int(company_data["id"])
    app = client.app

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            company = await db.get(Company, cid)
            assert company is not None
            customer = await _create_party(
                db, cid, party_type=PartyType.KUNDE, party_id="K-W10-2", name="Kunde Sør AS"
            )
            supplier = await _create_party(
                db,
                cid,
                party_type=PartyType.LEVERANDOR,
                party_id="L-W10-1",
                name="Leverandør Vest AS",
            )

            cust_inv = await _seed_issued_invoice(
                db,
                company,
                customer,
                doc_number="2025-0010",
                amount=Decimal("1200.00"),
                tx_id="S-OCR-1",
                kid="0000100104",
            )
            sup_tx = await _post_voucher(
                db,
                cid,
                tx_date=date(2025, 5, 1),
                tx_id="K-1",
                debit_acc="6800",
                credit_acc="2400",
                amount=Decimal("500.00"),
                journal_code="KJOP",
            )
            sup_inv = SupplierInvoice(
                company_id=cid,
                party_id=supplier.id,
                invoice_number="LEV-500",
                invoice_date=date(2025, 5, 1),
                due_date=date(2025, 5, 15),
                gross_amount=Decimal("500.00"),
                nok_net_total=Decimal("500.00"),
                nok_gross_total=Decimal("500.00"),
                description="Kontorrekvisita",
                transaction_pk=sup_tx.id,
            )
            db.add(sup_inv)

            bank_acc = CompanyBankAccount(company_id=cid, account="12345678903", is_primary=True)
            db.add(bank_acc)
            await db.flush()
            stmt_file = BankStatementFile(
                company_id=cid,
                filename="bank.xml",
                content_type="application/xml",
                byte_size=128,
                sha256="c" * 64,
                storage_key=f"c/{cid}/bank/1.xml",
                camt_version="001.02",
            )
            db.add(stmt_file)
            await db.flush()
            stmt = BankStatement(
                company_id=cid,
                file_id=stmt_file.id,
                bank_account_id=bank_acc.id,
                statement_ref="STMT-1",
                from_date=date(2025, 5, 1),
                to_date=date(2025, 5, 31),
                opening_balance=Decimal("0.00"),
                closing_balance=Decimal("1200.00"),
            )
            db.add(stmt)
            await db.flush()
            line = BankStatementLine(
                company_id=cid,
                statement_id=stmt.id,
                bank_account_id=bank_acc.id,
                dedup_key="w10-line-1",
                booking_date=date(2025, 5, 12),
                amount=Decimal("1200.00"),
                direction=CashFlowDirection.INN,
            )
            db.add(line)

            ocr_file = OcrImportFile(
                company_id=cid,
                filename="ocr.txt",
                file_format="nets_ocr",
                byte_size=256,
                sha256="d" * 64,
                storage_key=f"c/{cid}/ocr/1.txt",
                status="importert",
                total_count=1,
                matched_count=1,
                settled_count=0,
                total_amount=Decimal("1200.00"),
                items_json=[
                    {
                        "index": 1,
                        "payment_date": "2025-05-12",
                        "amount": "1200.00",
                        "currency": "NOK",
                        "direction": "inn",
                        "kid": "0000100104",
                    }
                ],
            )
            db.add(ocr_file)
            await db.flush()

            multi_path = f"/api/v1/companies/{cid}/bank/linjer/{line.id}/flere-fakturaer"
            multi_body = json.dumps(
                {
                    "allocations": [{"document_id": cust_inv.id, "amount": "1200.00"}],
                    "supplier_allocations": [
                        {"supplier_invoice_id": sup_inv.id, "amount": "500.00"}
                    ],
                }
            ).encode()
            ocr_path = f"/api/v1/companies/{cid}/betalinger/ocr/{ocr_file.id}/bokfor"

            targets = await approval_targets.describe(
                db, app, company, "POST", multi_path, role=OrganizationRole.OWNER, body=multi_body
            )
            joined = " | ".join(targets)
            assert "2025-0010" in joined
            assert "LEV-500" in joined
            assert "\u2014" not in joined

            fp_multi0 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", multi_path, body=multi_body, role=OrganizationRole.OWNER
            )
            fp_ocr0 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", ocr_path, body=None, role=OrganizationRole.OWNER
            )

            await _post_voucher(
                db,
                cid,
                tx_date=date(2025, 5, 13),
                tx_id="B-OCR-PAY",
                debit_acc="1920",
                credit_acc="1500",
                amount=Decimal("600.00"),
                settles_document_pk=cust_inv.id,
            )
            fp_multi1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", multi_path, body=multi_body, role=OrganizationRole.OWNER
            )
            fp_ocr1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", ocr_path, body=None, role=OrganizationRole.OWNER
            )
            assert fp_multi1 != fp_multi0
            assert fp_ocr1 != fp_ocr0

            await _post_voucher(
                db,
                cid,
                tx_date=date(2025, 5, 14),
                tx_id="B-SUP-PAY",
                debit_acc="2400",
                credit_acc="1920",
                amount=Decimal("200.00"),
                settles_supplier_invoice_pk=sup_inv.id,
                settles_on_debit=True,
            )
            fp_multi2 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", multi_path, body=multi_body, role=OrganizationRole.OWNER
            )
            assert fp_multi2 != fp_multi1
            await db.rollback()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_wave10_supplier_avregn_and_mottak_extra_mails_fingerprints(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#297 #16: Supplier avregn (credit note + prepayment) and mottak extra_mail_ids."""
    _, company_data = _setup_company(client, email="w10-avregn-mottak@example.com")
    cid = int(company_data["id"])
    app = client.app

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            company = await db.get(Company, cid)
            assert company is not None
            supplier = await _create_party(
                db,
                cid,
                party_type=PartyType.LEVERANDOR,
                party_id="L-W10-2",
                name="Leverandør Øst AS",
            )

            bill_tx = await _post_voucher(
                db,
                cid,
                tx_date=date(2025, 6, 1),
                tx_id="K-BILL-1",
                debit_acc="6800",
                credit_acc="2400",
                amount=Decimal("1000.00"),
                journal_code="KJOP",
            )
            bill = SupplierInvoice(
                company_id=cid,
                party_id=supplier.id,
                invoice_number="F-1000",
                invoice_date=date(2025, 6, 1),
                due_date=date(2025, 6, 15),
                gross_amount=Decimal("1000.00"),
                nok_net_total=Decimal("1000.00"),
                nok_gross_total=Decimal("1000.00"),
                description="Varekjøp",
                transaction_pk=bill_tx.id,
            )
            cn_tx = await _post_voucher(
                db,
                cid,
                tx_date=date(2025, 6, 2),
                tx_id="K-CN-1",
                debit_acc="2400",
                credit_acc="6800",
                amount=Decimal("400.00"),
                journal_code="KJOP",
            )
            credit_note = SupplierInvoice(
                company_id=cid,
                party_id=supplier.id,
                invoice_number="KN-400",
                invoice_date=date(2025, 6, 2),
                due_date=date(2025, 6, 2),
                gross_amount=Decimal("400.00"),
                nok_net_total=Decimal("400.00"),
                nok_gross_total=Decimal("400.00"),
                is_credit_note=True,
                description="Retur",
                transaction_pk=cn_tx.id,
            )
            prep_tx = await _post_voucher(
                db,
                cid,
                tx_date=date(2025, 6, 3),
                tx_id="B-PREP-1",
                debit_acc="1480",
                credit_acc="1920",
                amount=Decimal("300.00"),
            )
            prepayment = SupplierPrepayment(
                company_id=cid,
                party_id=supplier.id,
                prepayment_account_code="1480",
                payment_account_code="1920",
                payment_date=date(2025, 6, 3),
                amount=Decimal("300.00"),
                description="Forskudd",
                voucher_id=prep_tx.id,
            )
            db.add_all([bill, credit_note, prepayment])
            await db.flush()

            cn_path = f"/api/v1/companies/{cid}/leverandorfakturaer/{credit_note.id}/avregn"
            prep_path = f"/api/v1/companies/{cid}/leverandorfaktura/forskudd/{prepayment.id}/avregn"
            auto_body = json.dumps({"supplier_invoice_id": bill.id}).encode()
            dated_body = json.dumps(
                {"supplier_invoice_id": bill.id, "applied_date": "2025-06-10"}
            ).encode()

            cn_targets = await approval_targets.describe(
                db, app, company, "POST", cn_path, role=OrganizationRole.OWNER, body=auto_body
            )
            assert any(t.startswith("Avregnes mot:") and "F-1000" in t for t in cn_targets)
            prep_targets = await approval_targets.describe(
                db, app, company, "POST", prep_path, role=OrganizationRole.OWNER, body=auto_body
            )
            assert any(t.startswith("Avregnes mot:") and "F-1000" in t for t in prep_targets)

            monkeypatch.setattr(
                _approval_fingerprints_ops_settlement, "oslo_today", lambda: date(2025, 6, 10)
            )
            fp_auto_d1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", cn_path, body=auto_body, role=OrganizationRole.OWNER
            )
            fp_dated_d1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", cn_path, body=dated_body, role=OrganizationRole.OWNER
            )
            monkeypatch.setattr(
                _approval_fingerprints_ops_settlement, "oslo_today", lambda: date(2025, 6, 11)
            )
            fp_auto_d2 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", cn_path, body=auto_body, role=OrganizationRole.OWNER
            )
            fp_dated_d2 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", cn_path, body=dated_body, role=OrganizationRole.OWNER
            )
            assert fp_auto_d2 != fp_auto_d1
            assert fp_dated_d2 == fp_dated_d1

            await _post_voucher(
                db,
                cid,
                tx_date=date(2025, 6, 11),
                tx_id="B-BILL-PART",
                debit_acc="2400",
                credit_acc="1920",
                amount=Decimal("250.00"),
                settles_supplier_invoice_pk=bill.id,
                settles_on_debit=True,
            )
            fp_auto_after_pay = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", cn_path, body=auto_body, role=OrganizationRole.OWNER
            )
            assert fp_auto_after_pay != fp_auto_d2

            fp_prep0 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", prep_path, body=dated_body, role=OrganizationRole.OWNER
            )
            app_tx = await _post_voucher(
                db,
                cid,
                tx_date=date(2025, 6, 11),
                tx_id="B-PREP-APP",
                debit_acc="2400",
                credit_acc="1480",
                amount=Decimal("100.00"),
            )
            db.add(
                SupplierPrepaymentApplication(
                    company_id=cid,
                    prepayment_id=prepayment.id,
                    supplier_invoice_id=bill.id,
                    applied_amount=Decimal("100.00"),
                    applied_date=date(2025, 6, 11),
                    voucher_id=app_tx.id,
                )
            )
            await db.flush()
            db.expire(prepayment, ["applications"])
            fp_prep1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", prep_path, body=dated_body, role=OrganizationRole.OWNER
            )
            assert fp_prep1 != fp_prep0

            now = utc_now()
            m1 = IncomingMailDocument(
                company_id=cid,
                source_kind=MailDocumentSource.EPOST.value,
                message_id="<w10-m1@example.com>",
                attachment_index=0,
                sender_email="faktura@leverandor.no",
                envelope_from="faktura@leverandor.no",
                recipient_address="bilag@example.com",
                subject="Faktura 1",
                filename="faktura-hoved.pdf",
                content_type="application/pdf",
                byte_size=1024,
                sha256="e" * 64,
                storage_key=f"c/{cid}/mail/m1.pdf",
                status=MailDocumentStatus.NY,
                received_at=now,
            )
            m2 = IncomingMailDocument(
                company_id=cid,
                source_kind=MailDocumentSource.EPOST.value,
                message_id="<w10-m2@example.com>",
                attachment_index=0,
                sender_email="faktura@leverandor.no",
                envelope_from="faktura@leverandor.no",
                recipient_address="bilag@example.com",
                subject="Vedlegg 2",
                filename="timeliste-vedlegg.pdf",
                content_type="application/pdf",
                byte_size=2048,
                sha256="f" * 64,
                storage_key=f"c/{cid}/mail/m2.pdf",
                status=MailDocumentStatus.NY,
                received_at=now,
            )
            db.add_all([m1, m2])
            await db.flush()

            mail_path = f"/api/v1/companies/{cid}/mottak/epost/{m1.id}/bokfor"
            mail_body = json.dumps({"extra_mail_ids": [m2.id]}).encode()
            mail_targets = await approval_targets.describe(
                db, app, company, "POST", mail_path, role=OrganizationRole.OWNER, body=mail_body
            )
            assert any(
                t.startswith("Tilleggsvedlegg:") and "timeliste-vedlegg.pdf" in t
                for t in mail_targets
            )
            fp_mail0 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", mail_path, body=mail_body, role=OrganizationRole.OWNER
            )
            m2.status = MailDocumentStatus.AVVIST
            await db.flush()
            fp_mail1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, company, "POST", mail_path, body=mail_body, role=OrganizationRole.OWNER
            )
            assert fp_mail1 != fp_mail0
            await db.rollback()
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# Item 5 (#297 #39): CSV opening-balance target card checks form.korriger
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_wave10_opening_balance_csv_target_respects_korriger_form_field(
    client: TestClient, database_url: str
) -> None:
    """#297 #39: CSV opening-balance target only says '(erstatter bilag ...)' on korriger=true."""
    session_data, company_data = _setup_company(client, email="w10-ib-csv@example.com")
    cid = int(company_data["id"])
    uid = int(session_data["user"]["id"])
    app = client.app

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            company = await db.get(Company, cid)
            assert company is not None
            await arsoppgjor_opening.post_opening(
                db,
                company=company,
                lines=[
                    arsoppgjor_opening.OpeningLineInput(
                        account_number="1920", debit=Decimal("50000.00")
                    ),
                    arsoppgjor_opening.OpeningLineInput(
                        account_number="2050", credit=Decimal("50000.00")
                    ),
                ],
                created_by_user_id=uid,
            )
            await db.flush()

            path = f"/api/v1/companies/{cid}/inngaende-balanse/csv"
            t_none = await approval_targets.describe(
                db, app, company, "POST", path, role=OrganizationRole.OWNER, body=None, form=None
            )
            t_false = await approval_targets.describe(
                db,
                app,
                company,
                "POST",
                path,
                role=OrganizationRole.OWNER,
                body=None,
                form=json.dumps({"korriger": ["false"]}),
            )
            t_true = await approval_targets.describe(
                db,
                app,
                company,
                "POST",
                path,
                role=OrganizationRole.OWNER,
                body=None,
                form=json.dumps({"korriger": ["true"]}),
            )

            assert len(t_none) == 1 and "erstatter bilag" not in t_none[0]
            assert len(t_false) == 1 and "erstatter bilag" not in t_false[0]
            assert len(t_true) == 1 and "erstatter bilag" in t_true[0]
            assert "\u2014" not in t_true[0]
            await db.rollback()
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# Item 6 (#301): Wave 10 EN error message localization parity
# ---------------------------------------------------------------------------


def test_wave10_en_error_messages_parity() -> None:
    """#301: All 5 Wave 10 Altinn/skattemelding NB error strings translate cleanly to EN."""
    cases = [
        (
            "Tidligere innsendingsforsøk ble avbrutt før Altinn-instans ble opprettet.",
            "A previous submission attempt was interrupted before an Altinn instance was created.",
        ),
        (
            "Altinn-instansen ble opprettet, men aldri sendt inn.",
            "The Altinn instance was created, but never submitted.",
        ),
        (
            "Tidligere klargjøring ble avbrutt før Altinn-instans ble opprettet.",
            "A previous preparation attempt was interrupted before an Altinn instance was created.",
        ),
        (
            "Signering av denne innsendingen pågår allerede. Vent litt eller oppdater status "
            "fra Altinn.",
            "Signing of this filing is already in progress. Please wait a moment or refresh "
            "status from Altinn.",
        ),
        (
            "det pågår allerede en innsending av skattemelding for dette året; kontroller "
            "status i Altinn før du prøver igjen",
            "a tax return submission for this year is already in progress; check status in "
            "Altinn before trying again",
        ),
    ]
    for nb, expected_en in cases:
        translated = error_messages_en.translate_error_detail("test", nb, language="en")
        assert translated == expected_en
        assert not looks_like_untranslated_norwegian(translated)
        assert "\u2014" not in nb and "\u2014" not in translated
