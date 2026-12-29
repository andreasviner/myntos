"""Wave 9 security regression tests for db session release, approvals, EN i18n, and cleanup.

Covers `#272` (`#271` items #1, #6, #7, #8, #10, #27, #39 + `#274` #4/#9 + proactive sweep):
- Item 1 (`#271` #1): ``release_db_before_io`` tracks flushed ORM writes and Core/raw
  DML writes per ``SessionTransaction``, never commits inside ``begin_nested()``,
  preserves dirty state across committed savepoints, clears rolled-back savepoints
  without tainting clean outer transactions, and returns ``bool``.
- Item 2 (`#271` #6): ``_snap_accrual_schedule`` hashes mutable schedule fields,
  sorted ``installments`` (status/voucher links), reclassification/cancellation
  links, and ``as_of_date`` on ``/bokfor``.
- Item 3 (`#271` #7): ``snap_mva_importer_xml`` resolves ``setup.get(parsed.category)``
  and validates ``period_type`` on dual-melding farms, includes ``elsewhere.proposals``
  ``proposal_voucher_pk``, and ignores ``attach=True`` bilag attachments in
  ``_extract_uploaded_file_bytes``.
- Item 4 (`#271` #8 + proactive sweep): TOCTOU snapshotters + ``/godkjenning/`` target
  cards for ``landbruk/{telling,uttak}``, ``inngaende-balanse{,/csv}``,
  ``arsavslutning/opplosning{,/angre}``, ``periodisering`` create,
  ``lonn/nav-refusjon``, and ``mva/registrering/tilbakegaaende``.
- Item 5 (`#271` #10, #27 + `#274` #4/#9): EN localization parity for ZTL payroll
  timeout ``Unknown`` warning, approval target-drift warning, live ZTL cancel
  ``callback_url`` error, and manual auto-purring sweep-lock conflict.
- Item 6 (`#271` #39): ``opt_str`` deduplicated across all 7
  ``auth/*approval_fingerprints*.py`` modules.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Integer, String, event, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from myntos.auth import (
    _approval_fingerprints_body,
    _approval_fingerprints_extra,
    _approval_fingerprints_ops,
    _approval_fingerprints_ops_ledger,
    _approval_fingerprints_ops_payroll,
    _approval_fingerprints_ops_year,
    approval_fingerprints,
    approval_targets,
)
from myntos.core import error_messages_en
from myntos.core.clock import utc_now
from myntos.db.session import has_uncommitted_writes, release_db_before_io
from myntos.domain.arsoppgjor import opening as arsoppgjor_opening
from myntos.domain.identity.models import AgentApprovalFile, OrganizationRole
from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID, SETTLEMENT_VOUCHER_TYPE
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    FinancialYear,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.lonn.models import PayrollSettings
from myntos.domain.mva import melding as melding_module
from myntos.domain.mva.models import MvaSecondNaering, MvaSecondNaeringAccount
from myntos.domain.periodisering.models import (
    AccrualInstallment,
    AccrualKind,
    AccrualSchedule,
    InstallmentStatus,
)
from tests.conftest import register, write


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000012",
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email, full_name="Wave9 Test")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": orgnr, "name": f"Wave9 {email}"},
    )
    assert resp.status_code == 201, resp.text
    return session, resp.json()


async def _make_db_session(database_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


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
    tax_code_val: str | None = None,
) -> Transaction:
    journal = await db.scalar(
        select(Journal).where(Journal.company_id == company_id, Journal.journal_id == journal_code)
    )
    if journal is None:
        journal = Journal(
            company_id=company_id,
            journal_id=journal_code,
            description=f"Journal {journal_code}",
            journal_type="diverse",
        )
        db.add(journal)
        await db.flush()
    d_acc = await db.scalar(
        select(Account).where(Account.company_id == company_id, Account.account_number == debit_acc)
    )
    if d_acc is None:
        d_acc = Account(
            company_id=company_id,
            account_number=debit_acc,
            description=f"Konto {debit_acc}",
            account_type=(
                AccountType.EIENDEL if debit_acc.startswith("1") else AccountType.KOSTNAD
            ),
        )
        db.add(d_acc)
        await db.flush()
    c_acc = await db.scalar(
        select(Account).where(
            Account.company_id == company_id, Account.account_number == credit_acc
        )
    )
    if c_acc is None:
        c_acc = Account(
            company_id=company_id,
            account_number=credit_acc,
            description=f"Konto {credit_acc}",
            account_type=(AccountType.GJELD if credit_acc.startswith("2") else AccountType.INNTEKT),
        )
        db.add(c_acc)
        await db.flush()
    tc = (
        await db.scalar(
            select(TaxCode).where(TaxCode.company_id == company_id, TaxCode.code == tax_code_val)
        )
        if tax_code_val is not None
        else None
    )
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=tx_id,
        financial_year=tx_date.year,
        period=tx_date.month,
        transaction_date=tx_date,
        gl_posting_date=tx_date,
        voucher_type=voucher_type,
        description=f"Wave9 {tx_id}",
        posted_at=utc_now(),
    )
    db.add(tx)
    await db.flush()
    if tc is not None:
        vat_amt = (amount * Decimal("0.25")).quantize(Decimal("0.01"))
        vat_acc = await db.scalar(
            select(Account).where(
                Account.company_id == company_id, Account.account_number == "2700"
            )
        )
        assert vat_acc is not None
        lines = [
            TransactionLine(
                transaction_pk=tx.id,
                record_id="1",
                account_id=d_acc.id,
                debit=amount + vat_amt,
                credit=Decimal("0.00"),
                description=f"D {tx_id}",
            ),
            TransactionLine(
                transaction_pk=tx.id,
                record_id="2",
                account_id=c_acc.id,
                debit=Decimal("0.00"),
                credit=amount,
                tax_code_id=tc.id,
                tax_rate=Decimal("0.25"),
                tax_base=amount,
                credit_tax_amount=vat_amt,
                description=f"C {tx_id}",
            ),
            TransactionLine(
                transaction_pk=tx.id,
                record_id="3",
                account_id=vat_acc.id,
                debit=Decimal("0.00"),
                credit=vat_amt,
                description=f"MVA {tx_id}",
            ),
        ]
    else:
        lines = [
            TransactionLine(
                transaction_pk=tx.id,
                record_id="1",
                account_id=d_acc.id,
                debit=amount,
                credit=Decimal("0.00"),
                description=f"D {tx_id}",
            ),
            TransactionLine(
                transaction_pk=tx.id,
                record_id="2",
                account_id=c_acc.id,
                debit=Decimal("0.00"),
                credit=amount,
                description=f"C {tx_id}",
            ),
        ]
    db.add_all(lines)
    await db.flush()
    return tx


def _sample_mva_xml(
    *,
    orgnr: str,
    year: int = 2025,
    period_tag: str = "skattleggingsperiodeToMaaneder",
    period_value: str = "mars-april",
    category: str = "alminnelig",
    fastsatt: str = "5000",
) -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<mvaMeldingDto xmlns="{melding_module.MELDING_NAMESPACE}">'
        "<innsending><regnskapssystemsreferanse>WAVE9-REF-1</regnskapssystemsreferanse></innsending>"
        "<skattegrunnlagOgBeregnetSkatt>"
        f"<skattleggingsperiode><periode><{period_tag}>{period_value}</{period_tag}></periode>"
        f"<aar>{year}</aar></skattleggingsperiode>"
        f"<fastsattMerverdiavgift>{fastsatt}</fastsattMerverdiavgift>"
        "<mvaSpesifikasjonslinje><mvaKode>3</mvaKode><grunnlag>20000</grunnlag>"
        "<sats>25</sats><merverdiavgift>5000</merverdiavgift></mvaSpesifikasjonslinje>"
        "</skattegrunnlagOgBeregnetSkatt>"
        f"<skattepliktig><organisasjonsnummer>{orgnr}</organisasjonsnummer></skattepliktig>"
        f"<meldingskategori>{category}</meldingskategori>"
        "</mvaMeldingDto>"
    )
    return xml.encode("utf-8")


@pytest.mark.asyncio
async def test_wave9_release_db_before_io_write_tracking() -> None:
    """#271 #1: release_db_before_io refuses early commit on flushed/Core writes or savepoints."""

    class _Base(DeclarativeBase):
        pass

    class _Item(_Base):
        __tablename__ = "w9_release_item"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        val: Mapped[str] = mapped_column(String(32))

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_disable_pysqlite_tx(dbapi_conn: Any, _rec: Any) -> None:
        dbapi_conn.isolation_level = None

    @event.listens_for(engine.sync_engine, "begin")
    def _sqlite_explicit_begin(conn: Any) -> None:
        conn.exec_driver_sql("BEGIN")

    try:
        async with engine.begin() as conn:
            await conn.run_sync(_Base.metadata.create_all)
        sm = async_sessionmaker(engine, expire_on_commit=False)

        # 1. Clean read-only transaction releases and returns True.
        async with sm() as db:
            await db.scalar(select(_Item))
            assert db.in_transaction()
            assert has_uncommitted_writes(db) is False
            assert await release_db_before_io(db) is True
            assert not db.in_transaction()

        # 2. Flushed ORM write keeps transaction open and rollback discards it.
        async with sm() as db:
            db.add(_Item(id=1, val="flushed"))
            await db.flush()
            assert not (db.new or db.dirty or db.deleted)
            assert has_uncommitted_writes(db) is True
            assert await release_db_before_io(db) is False
            assert db.in_transaction()
            await db.rollback()
            assert has_uncommitted_writes(db) is False
        async with sm() as db:
            assert await db.get(_Item, 1) is None

        # 3. First-statement Core UPDATE & raw text UPDATE mark transaction dirty.
        async with sm() as db:
            await db.execute(update(_Item).where(_Item.id == 1).values(val="core"))
            assert has_uncommitted_writes(db) is True
            assert await release_db_before_io(db) is False
            await db.rollback()
            assert has_uncommitted_writes(db) is False

        async with sm() as db:
            await db.execute(text("UPDATE w9_release_item SET val = :v WHERE id = 1"), {"v": "raw"})
            assert has_uncommitted_writes(db) is True
            assert await release_db_before_io(db) is False
            await db.rollback()
            assert has_uncommitted_writes(db) is False

        # 4. Savepoint: never commits inside begin_nested(); committed savepoint keeps outer dirty.
        async with sm() as db:
            await db.scalar(select(_Item))
            async with db.begin_nested():
                db.add(_Item(id=2, val="nested"))
                assert await release_db_before_io(db) is False
                assert await release_db_before_io(db, commit_dirty=True) is False
            assert has_uncommitted_writes(db) is True
            assert await release_db_before_io(db) is False
            await db.rollback()
        async with sm() as db:
            assert await db.get(_Item, 2) is None

        # 5. Rolled-back savepoint inside clean outer tx leaves outer tx releasable.
        async with sm() as db:
            await db.scalar(select(_Item))
            with pytest.raises(RuntimeError, match="abort-nested"):
                async with db.begin_nested():
                    db.add(_Item(id=3, val="rolled-back"))
                    await db.flush()
                    raise RuntimeError("abort-nested")
            assert has_uncommitted_writes(db) is False
            assert await release_db_before_io(db) is True
            assert not db.in_transaction()

        # 6. Dirty outer tx + rolled-back savepoint keeps outer tx dirty.
        async with sm() as db:
            db.add(_Item(id=4, val="outer"))
            await db.flush()
            with pytest.raises(RuntimeError, match="abort-inner"):
                async with db.begin_nested():
                    db.add(_Item(id=5, val="inner"))
                    await db.flush()
                    raise RuntimeError("abort-inner")
            assert has_uncommitted_writes(db) is True
            assert await release_db_before_io(db) is False
            await db.rollback()

        # 7. commit_dirty=True outside a savepoint commits and clears dirty flag.
        async with sm() as db:
            db.add(_Item(id=6, val="persisted"))
            await db.flush()
            assert await release_db_before_io(db, commit_dirty=True) is True
            assert not db.in_transaction()
            assert has_uncommitted_writes(db) is False
        async with sm() as db:
            saved = await db.get(_Item, 6)
            assert saved is not None and saved.val == "persisted"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_wave9_accrual_schedule_snapshot(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#271 #6: _snap_accrual_schedule tracks installments, deferral links, and bokfor date."""
    session, company = _setup_company(client, email="w9-accrual@example.no")
    cid = int(company["id"])
    uid = int(session["user"]["id"])
    app = client.app

    monkeypatch.setattr(approval_fingerprints, "oslo_today", lambda: date(2026, 2, 15))

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            reclass_tx = await _post_voucher(
                db,
                cid,
                tx_date=date(2026, 1, 1),
                tx_id="W9-PER-RECLASS",
                debit_acc="1700",
                credit_acc="6300",
                amount=Decimal("12000.00"),
                journal_code="PERIOD",
            )
            sched = AccrualSchedule(
                company_id=cid,
                kind=AccrualKind.FORSKUDDSBETALT_KOSTNAD.value,
                description="Forsikring 2026",
                total_amount=Decimal("12000.00"),
                result_account_number="6300",
                balance_account_number="1700",
                start_year=2026,
                start_month=1,
                months=3,
                for_omklassifisering=True,
                reclassification_date=date(2026, 1, 1),
                reclassification_transaction_pk=reclass_tx.id,
            )
            db.add(sched)
            await db.flush()
            inst1 = AccrualInstallment(
                company_id=cid,
                schedule_id=sched.id,
                installment_no=1,
                period_year=2026,
                period_month=1,
                posting_date=date(2026, 1, 31),
                amount=Decimal("4000.00"),
                status=InstallmentStatus.PLANLAGT.value,
            )
            inst2 = AccrualInstallment(
                company_id=cid,
                schedule_id=sched.id,
                installment_no=2,
                period_year=2026,
                period_month=2,
                posting_date=date(2026, 2, 28),
                amount=Decimal("4000.00"),
                status=InstallmentStatus.PLANLAGT.value,
            )
            inst3 = AccrualInstallment(
                company_id=cid,
                schedule_id=sched.id,
                installment_no=3,
                period_year=2026,
                period_month=3,
                posting_date=date(2026, 3, 31),
                amount=Decimal("4000.00"),
                status=InstallmentStatus.PLANLAGT.value,
            )
            db.add_all([inst1, inst2, inst3])
            await db.commit()
            sched_id = sched.id
            inst1_id = inst1.id
            reclass_tx_id = reclass_tx.id

            p_avbryt = f"/api/v1/companies/{cid}/periodisering/{sched_id}/avbryt"
            p_bokfor = f"/api/v1/companies/{cid}/periodisering/{sched_id}/bokfor"
            p_reverser = f"/api/v1/companies/{cid}/periodisering/{sched_id}/reverser"

            fp_avbryt_1 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                p_avbryt,
                body=b"{}",
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            fp_bokfor_1 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                p_bokfor,
                body=b"{}",
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            fp_rev_1 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                p_reverser,
                body=b'{"reason":"feil"}',
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_avbryt_1 and fp_bokfor_1 and fp_rev_1

            # Crossing month boundary invalidates /bokfor (implicit up_to_date=today), not /avbryt.
            monkeypatch.setattr(approval_fingerprints, "oslo_today", lambda: date(2026, 3, 1))
            fp_bokfor_date = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                p_bokfor,
                body=b"{}",
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            fp_avbryt_date = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                p_avbryt,
                body=b"{}",
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_bokfor_date != fp_bokfor_1
            assert fp_avbryt_date == fp_avbryt_1

            # Posting installment #1 invalidates /avbryt, /bokfor, and /reverser.
            i1 = await db.get(AccrualInstallment, inst1_id)
            assert i1 is not None
            i1.status = InstallmentStatus.BOKFORT.value
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            fp_avbryt_2 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                p_avbryt,
                body=b"{}",
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            fp_bokfor_2 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                p_bokfor,
                body=b"{}",
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            fp_rev_2 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                p_reverser,
                body=b'{"reason":"feil"}',
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_avbryt_2 != fp_avbryt_1
            assert fp_bokfor_2 != fp_bokfor_date
            assert fp_rev_2 != fp_rev_1

            # Recording deferral reversal link invalidates /avbryt.
            sched_row = await db.get(AccrualSchedule, sched_id)
            assert sched_row is not None
            sched_row.reclassification_reversal_transaction_pk = reclass_tx_id
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            fp_avbryt_3 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                p_avbryt,
                body=b"{}",
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_avbryt_3 != fp_avbryt_2
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_wave9_mva_importer_xml_dual_melding_and_proposals(
    client: TestClient, database_url: str
) -> None:
    """#271 #7: dual-melding farm resolves second melding, tracks proposals, ignores attach=True."""
    orgnr = "910000012"
    session, company = _setup_company(client, email="w9-dual-mva@example.no", orgnr=orgnr)
    cid = int(company["id"])
    uid = int(session["user"]["id"])
    app = client.app

    # Alminnelig termin 2 (mars-april) XML uploaded to a primaernaering-main dual-melding farm.
    xml_bytes = _sample_mva_xml(
        orgnr=orgnr,
        year=2025,
        period_tag="skattleggingsperiodeToMaaneder",
        period_value="mars-april",
        category="alminnelig",
        fastsatt="5000",
    )

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            comp.vat_registered = True
            comp.landbruk = True
            comp.vat_category = "primaernaering"
            comp.vat_period_type = "aar"
            acc_3000 = await db.scalar(
                select(Account).where(Account.company_id == cid, Account.account_number == "3000")
            )
            assert acc_3000 is not None
            db.add(
                MvaSecondNaering(
                    company_id=cid, period_type="to_maaneder", valid_from=date(2025, 1, 1)
                )
            )
            db.add(MvaSecondNaeringAccount(company_id=cid, account_id=acc_3000.id))
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            imp_path = f"/api/v1/companies/{cid}/mva/importer-xml"
            # Put an attach=True bilag row BEFORE the XML upload to verify attach=True is ignored.
            bilag_file = AgentApprovalFile(
                field="file",
                attach=True,
                filename="receipt.pdf",
                content_type="application/pdf",
                size=5,
                content=b"%PDF-",
            )
            xml_file = AgentApprovalFile(
                field="file",
                attach=False,
                filename="mva-2025-t2.xml",
                content_type="application/xml",
                size=len(xml_bytes),
                content=xml_bytes,
            )

            fp_before = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                imp_path,
                body=None,
                query="dry_run=false&book_settlement=true",
                files=[bilag_file, xml_file],
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_before is not None

            # Posting an alminnelig (account 3000) VAT voucher in termin 2 MUST change fingerprint.
            await _post_voucher(
                db,
                cid,
                tx_date=date(2025, 3, 20),
                tx_id="W9-DUAL-SALE",
                debit_acc="1920",
                credit_acc="3000",
                amount=Decimal("20000.00"),
                tax_code_val="3",
            )
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            fp_after_sale = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                imp_path,
                body=None,
                query="dry_run=false&book_settlement=true",
                files=[bilag_file, xml_file],
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_after_sale is not None and fp_after_sale != fp_before

            # Adding an imported SAF-T MVA settlement voucher on 2740 (5 000 kr) creates a
            # proposal in mva_elsewhere.proposals() -> MUST invalidate fingerprint.
            await _post_voucher(
                db,
                cid,
                tx_date=date(2025, 4, 30),
                tx_id="W9-SAFT-MVA-OPP",
                debit_acc="2700",
                credit_acc="2740",
                amount=Decimal("5000.00"),
                journal_code=IMPORT_JOURNAL_ID,
                voucher_type=SETTLEMENT_VOUCHER_TYPE,
            )
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            fp_after_proposal = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                imp_path,
                body=None,
                query="dry_run=false&book_settlement=true",
                files=[bilag_file, xml_file],
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_after_proposal is not None and fp_after_proposal != fp_after_sale
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_wave9_state_dependent_ops_snapshots(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#271 #8 + proactive sweep: farm, IB, opplosning, periodisering, nav-refusjon, retro VAT."""
    session, company = _setup_company(client, email="w9-ops@example.no")
    cid = int(company["id"])
    uid = int(session["user"]["id"])
    app = client.app

    monkeypatch.setattr(_approval_fingerprints_ops_year, "oslo_today", lambda: date(2026, 2, 15))

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            comp.organisation_form = "ENK"
            comp.landbruk = True
            comp.vat_registered = False
            fy2025 = await db.scalar(
                select(FinancialYear).where(
                    FinancialYear.company_id == cid, FinancialYear.year == 2025
                )
            )
            if fy2025 is None:
                db.add(
                    FinancialYear(
                        company_id=cid,
                        year=2025,
                        start_date=date(2025, 1, 1),
                        end_date=date(2025, 12, 31),
                    )
                )
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            # 1. POST .../landbruk/telling & .../landbruk/uttak
            telling_path = f"/api/v1/companies/{cid}/landbruk/telling"
            uttak_path = f"/api/v1/companies/{cid}/landbruk/uttak"
            farm_body = json.dumps({"aar": 2025, "korriger": False, "lines": []}).encode()

            fp_tell_1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", telling_path, body=farm_body, role=OrganizationRole.OWNER
            )
            fp_uttak_1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", uttak_path, body=farm_body, role=OrganizationRole.OWNER
            )
            assert fp_tell_1 and fp_uttak_1
            assert await approval_targets.describe(
                db, app, comp, "POST", telling_path, role=OrganizationRole.OWNER, body=farm_body
            ) == ["Telling av buskap og varelager for 2025"]
            assert await approval_targets.describe(
                db, app, comp, "POST", uttak_path, role=OrganizationRole.OWNER, body=farm_body
            ) == ["Private uttak for 2025"]

            # Post balance on 1400 (varelager) -> invalidates /landbruk/telling.
            await _post_voucher(
                db,
                cid,
                tx_date=date(2025, 10, 1),
                tx_id="W9-FARM-1400",
                debit_acc="1400",
                credit_acc="1920",
                amount=Decimal("15000.00"),
            )
            comp.vat_registered = True
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            fp_tell_2 = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", telling_path, body=farm_body, role=OrganizationRole.OWNER
            )
            fp_uttak_2 = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", uttak_path, body=farm_body, role=OrganizationRole.OWNER
            )
            assert fp_tell_2 != fp_tell_1
            assert fp_uttak_2 != fp_uttak_1

            # 2. POST .../inngaende-balanse & .../inngaende-balanse/csv
            ib_path = f"/api/v1/companies/{cid}/inngaende-balanse"
            ib_csv_path = f"/api/v1/companies/{cid}/inngaende-balanse/csv"
            ib_body = json.dumps({"korriger": True, "lines": []}).encode()
            csv_file = AgentApprovalFile(
                field="file",
                attach=False,
                filename="sb.csv",
                content_type="text/csv",
                size=10,
                content=b"1920;1000\n",
            )
            fp_ib_1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", ib_path, body=ib_body, role=OrganizationRole.OWNER
            )
            fp_ib_csv_1 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                ib_csv_path,
                body=None,
                files=[csv_file],
                role=OrganizationRole.OWNER,
            )
            assert fp_ib_1 and fp_ib_csv_1

            await arsoppgjor_opening.post_opening(
                db,
                company=comp,
                lines=[
                    arsoppgjor_opening.OpeningLineInput(
                        account_number="1920", debit=Decimal("10000.00")
                    ),
                    arsoppgjor_opening.OpeningLineInput(
                        account_number="2050", credit=Decimal("10000.00")
                    ),
                ],
                created_by_user_id=uid,
            )
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            fp_ib_2 = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", ib_path, body=ib_body, role=OrganizationRole.OWNER
            )
            fp_ib_csv_2 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                ib_csv_path,
                body=None,
                files=[csv_file],
                role=OrganizationRole.OWNER,
            )
            assert fp_ib_2 != fp_ib_1
            assert fp_ib_csv_2 != fp_ib_csv_1
            ib_desc = await approval_targets.describe(
                db, app, comp, "POST", ib_path, role=OrganizationRole.OWNER, body=ib_body
            )
            assert len(ib_desc) == 1 and "Inngående balanse (erstatter bilag " in ib_desc[0]

            # 3. POST .../arsavslutning/opplosning & .../opplosning/angre
            opp_path = f"/api/v1/companies/{cid}/arsavslutning/opplosning"
            undo_path = f"/api/v1/companies/{cid}/arsavslutning/opplosning/angre"
            opp_body = json.dumps({"siste_dag": "2025-11-30", "bekreftet": True}).encode()
            fp_opp_1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", opp_path, body=opp_body, role=OrganizationRole.OWNER
            )
            fp_undo_1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", undo_path, body=None, role=OrganizationRole.OWNER
            )
            assert fp_opp_1 and fp_undo_1
            assert await approval_targets.describe(
                db, app, comp, "POST", opp_path, role=OrganizationRole.OWNER, body=opp_body
            ) == ["Avslutning av regnskapet ved oppløsning per 30.11.2025"]

            comp.wound_up_on = date(2025, 11, 30)
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, app, comp, "POST", opp_path, body=opp_body, role=OrganizationRole.OWNER
                )
                != fp_opp_1
            )
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, app, comp, "POST", undo_path, body=None, role=OrganizationRole.OWNER
                )
                != fp_undo_1
            )
            assert await approval_targets.describe(
                db, app, comp, "POST", undo_path, role=OrganizationRole.OWNER, body=None
            ) == ["Angring av oppløsningsdato (30.11.2025)"]

            # 4. POST .../periodisering create (bokfor_forfalte + source_transaction_id)
            per_path = f"/api/v1/companies/{cid}/periodisering"
            plain_body = json.dumps(
                {
                    "kind": "forskuddsbetalt_kostnad",
                    "description": "Husleie",
                    "total_amount": "6000.00",
                    "result_account_number": "6300",
                    "start_month": "2026-01",
                    "months": 3,
                    "bokfor_forfalte": False,
                }
            ).encode()
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, app, comp, "POST", per_path, body=plain_body, role=OrganizationRole.OWNER
                )
                is None
            )
            due_body = json.dumps(
                {
                    "kind": "forskuddsbetalt_kostnad",
                    "description": "Husleie",
                    "total_amount": "6000.00",
                    "result_account_number": "6300",
                    "start_month": "2026-01",
                    "months": 3,
                    "bokfor_forfalte": True,
                }
            ).encode()
            fp_per_1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", per_path, body=due_body, role=OrganizationRole.OWNER
            )
            assert fp_per_1 is not None
            per_desc = await approval_targets.describe(
                db, app, comp, "POST", per_path, role=OrganizationRole.OWNER, body=due_body
            )
            assert len(per_desc) == 1 and "Periodiseringsplan «Husleie»" in per_desc[0]
            assert "bokfører forfalte" in per_desc[0]

            monkeypatch.setattr(
                _approval_fingerprints_ops_year, "oslo_today", lambda: date(2026, 3, 1)
            )
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, app, comp, "POST", per_path, body=due_body, role=OrganizationRole.OWNER
                )
                != fp_per_1
            )

            # 5. Proactive: POST .../lonn/nav-refusjon & .../mva/registrering/tilbakegaaende
            nav_path = f"/api/v1/companies/{cid}/lonn/nav-refusjon"
            nav_body = json.dumps(
                {
                    "employee_id": 1,
                    "kind": "sykepenger",
                    "period_from": "2026-01-01",
                    "period_to": "2026-01-31",
                    "refund_amount": "10000.00",
                }
            ).encode()
            fp_nav_1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", nav_path, body=nav_body, role=OrganizationRole.OWNER
            )
            assert fp_nav_1 is not None
            db.add(PayrollSettings(company_id=cid, aga_zone="5"))
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, app, comp, "POST", nav_path, body=nav_body, role=OrganizationRole.OWNER
                )
                != fp_nav_1
            )

            src_tx = await _post_voucher(
                db,
                cid,
                tx_date=date(2025, 5, 10),
                tx_id="W9-RETRO-SRC",
                debit_acc="6300",
                credit_acc="1920",
                amount=Decimal("5000.00"),
            )
            await db.commit()
            retro_path = f"/api/v1/companies/{cid}/mva/registrering/tilbakegaaende"
            retro_body = json.dumps(
                {
                    "occurred_on": "2025-07-01",
                    "items": [
                        {
                            "account_number": "6300",
                            "tax_code": "1",
                            "vat_amount": "1000.00",
                            "source_transaction_id": src_tx.id,
                        }
                    ],
                }
            ).encode()
            fp_retro_1 = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", retro_path, body=retro_body, role=OrganizationRole.OWNER
            )
            assert fp_retro_1 is not None
            assert await approval_targets.describe(
                db, app, comp, "POST", retro_path, role=OrganizationRole.OWNER, body=retro_body
            ) == ["Tilbakegående avgiftsoppgjør per 01.07.2025 (1 post)"]

            comp.vat_registered_from = date(2025, 7, 1)
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, app, comp, "POST", retro_path, body=retro_body, role=OrganizationRole.OWNER
                )
                != fp_retro_1
            )
    finally:
        await engine.dispose()


def test_wave9_en_translations() -> None:
    """#271 #10 & #27 + #274 #4/#9: all 4 new NB strings translate cleanly in EN."""
    ztl_payroll_nb = (
        "Fikk ikke kontakt med ZTL Payment under opprettelse av lønnsutbetaling. "
        "Utbetalingen er lagret med ukjent status; kontroller nettbanken før du "
        "prøver igjen."
    )
    ztl_en = error_messages_en.translate_error_detail(
        "open_banking_remote", ztl_payroll_nb, language="en"
    )
    assert "unknown status" in ztl_en and "online banking" in ztl_en
    assert "\u2014" not in ztl_en

    cases = [
        (
            "Advarsel: Grunnlaget er endret etter at forespørselen ble opprettet og kan ikke "
            "godkjennes.",
            "underlying record changed",
        ),
        (
            "callback_url må oppgis for å kansellere betalingen i banken.",
            "callback_url must be provided",
        ),
        (
            "en automatisk purringskjøring pågår allerede for dette selskapet; prøv igjen "
            "om et øyeblikk",
            "already in progress",
        ),
    ]
    for nb, expected_fragment in cases:
        assert error_messages_en.localize_text(nb, language="nb") == nb
        en = error_messages_en.localize_text(nb, language="en")
        assert en != nb and expected_fragment in en and "\u2014" not in en


def test_wave9_opt_str_deduplicated() -> None:
    """#271 #39: all 7 approval_fingerprints modules share one canonical opt_str helper."""
    canonical = _approval_fingerprints_ops_payroll.opt_str
    for mod in (
        approval_fingerprints,
        _approval_fingerprints_body,
        _approval_fingerprints_extra,
        _approval_fingerprints_ops,
        _approval_fingerprints_ops_ledger,
        _approval_fingerprints_ops_payroll,
        _approval_fingerprints_ops_year,
    ):
        assert mod._str is canonical
        assert canonical(None) is None
        assert canonical(Decimal("12.50")) == "12.50"
