"""Wave 8 security regression tests for auth, approvals, and EN localization.

Covers `#244` (`#243` items 8 & 9) and `#248`:
- Item 1 (`#243` #8): ``parse_body_date`` strips string inputs before
  ``TypeAdapter(date)`` validation so whitespace-padded ``entry_date`` on
  ``POST .../lonn/feriepenger-justering`` computes the canonical TOCTOU
  fingerprint and renders the full NOK/AGA ``/godkjenning/`` summary.
- Item 2 (`#243` #9): Dedicated TOCTOU snapshotters + ``/godkjenning/`` target
  cards for:
  - ``connection_id`` (``POST .../koblinger/{connection_id}/synkroniser``)
  - ``POST .../mva/hent-fra-altinn``
  - ``POST .../mva/importer-xml`` (wiring ``query`` + ``files`` through
    ``approvals.hold`` / ``compute_target_fingerprint`` / ``describe``)
  - ``POST .../arsavslutning`` & ``POST .../arsavslutning/gjenapning``
  - ``POST .../leverandorfaktura/valutavurdering`` (strictly local DB, zero
    external Norges Bank HTTP)
  - ``POST .../avstemming/skatteoppgjor``
  - ``POST .../inngaende-balanse/reversering``
  - ``POST .../landbruk/telling/reversering`` &
    ``POST .../landbruk/uttak/reversering``
- Item 3 (`#248`): English translations for all 7 new Wave 8 domain NB strings.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.auth import approval_fingerprints, approval_targets
from myntos.core import error_messages_en
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.arsoppgjor import opening as arsoppgjor_opening
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.identity.models import AgentApprovalFile, OrganizationRole
from myntos.domain.koblinger.models import CommerceConnection
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    FinancialYear,
    Journal,
    Party,
    PartyType,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.models import Employment, PayrollSettings
from myntos.domain.mva import melding as melding_module
from myntos.storage.local import LocalDocumentStorage
from tests._agent_helpers import agent_header
from tests.conftest import register, write
from tests.test_lonn import TENOR_FNR_1


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000012",
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email, full_name="Wave8 Test")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": orgnr, "name": f"Wave8 {email}"},
    )
    assert resp.status_code == 201, resp.text
    return session, resp.json()


async def _make_db_session(database_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _sample_mva_xml(*, orgnr: str, year: int = 2025, fastsatt: str = "5000") -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<mvaMeldingDto xmlns="{melding_module.MELDING_NAMESPACE}">'
        "<innsending><regnskapssystemsreferanse>WAVE8-REF-1</regnskapssystemsreferanse></innsending>"
        "<skattegrunnlagOgBeregnetSkatt>"
        "<skattleggingsperiode><periode>"
        "<skattleggingsperiodeToMaaneder>januar-februar</skattleggingsperiodeToMaaneder>"
        f"</periode><aar>{year}</aar></skattleggingsperiode>"
        f"<fastsattMerverdiavgift>{fastsatt}</fastsattMerverdiavgift>"
        "<mvaSpesifikasjonslinje><mvaKode>3</mvaKode><grunnlag>20000</grunnlag>"
        "<sats>25</sats><merverdiavgift>5000</merverdiavgift></mvaSpesifikasjonslinje>"
        "</skattegrunnlagOgBeregnetSkatt>"
        f"<skattepliktig><organisasjonsnummer>{orgnr}</organisasjonsnummer></skattepliktig>"
        "<meldingskategori>alminnelig</meldingskategori>"
        "</mvaMeldingDto>"
    )
    return xml.encode("utf-8")


async def _post_simple_voucher(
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
    c_acc = await db.scalar(
        select(Account).where(
            Account.company_id == company_id, Account.account_number == credit_acc
        )
    )
    assert d_acc is not None and c_acc is not None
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
        description=f"Wave8 {tx_id}",
        posted_at=utc_now(),
    )
    db.add(tx)
    await db.flush()
    lines: list[TransactionLine] = []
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


@pytest.mark.asyncio
async def test_wave8_feriepenger_whitespace_entry_date(
    client: TestClient, database_url: str, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#243 #8: whitespace-padded entry_date parses identically to canonical ISO date."""
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    session, company = _setup_company(client, email="w8-ferie@example.no")
    cid = int(company["id"])
    uid = int(session["user"]["id"])
    app = client.app

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            emp = await lonn_service.create_employee(
                db, company=comp, full_name="Kari Nordmann", fnr=TENOR_FNR_1
            )
            db.add(
                Employment(
                    company_id=cid,
                    employee_id=emp.id,
                    arbeidsforhold_id="AF-W8-1",
                    start_date=date(2026, 1, 1),
                    salary_type="fastloenn",
                    monthly_salary=Decimal("50000.00"),
                    hours_per_week=Decimal("37.50"),
                    is_primary=True,
                )
            )
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None
            draft = await lonn_service.create_payroll_run_draft(
                db, company=comp, user_id=uid, year=2026, month=1
            )
            await lonn_service.post_payroll_run(
                db,
                LocalDocumentStorage(tmp_path / "payslips"),
                company=comp,
                payroll_run_id=draft.id,
                user_id=uid,
            )
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None
            path = f"/api/v1/companies/{cid}/lonn/feriepenger-justering"
            clean_body = json.dumps(
                {"year": 2026, "entry_date": "2026-06-15", "target_rate": "0.1020"}
            ).encode()
            padded_body = json.dumps(
                {"year": 2026, "entry_date": " 2026-06-15 ", "target_rate": "0.1020"}
            ).encode()

            fp_clean = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                path,
                body=clean_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            fp_padded = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                path,
                body=padded_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_clean is not None
            assert fp_padded == fp_clean

            desc_padded = await approval_targets.describe(
                db,
                app,
                comp,
                "POST",
                path,
                role=OrganizationRole.OWNER,
                user_id=uid,
                body=padded_body,
            )
            assert desc_padded
            assert "feriepenger" in desc_padded[0] and "AGA" in desc_padded[0]
            assert "\u2014" not in desc_padded[0]

            # Mutating AGA zone in PayrollSettings must invalidate the padded-date fingerprint.
            settings_row = await db.scalar(
                select(PayrollSettings).where(PayrollSettings.company_id == cid)
            )
            if settings_row is None:
                settings_row = PayrollSettings(company_id=cid, aga_zone="5")
                db.add(settings_row)
            else:
                settings_row.aga_zone = "5"
            await db.commit()
            db.expire_all()

            comp = await db.get(Company, cid)
            assert comp is not None
            fp_after = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                path,
                body=padded_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_after is not None and fp_after != fp_padded
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_wave8_commerce_connection_snapshot(client: TestClient, database_url: str) -> None:
    """#243 #9: connection_id snapshot hashes status, auto_post, config_json, and bank accounts."""
    session, company = _setup_company(client, email="w8-conn@example.no")
    cid = int(company["id"])
    uid = int(session["user"]["id"])
    app = client.app

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            conn = CommerceConnection(
                company_id=cid,
                public_id="w8-conn-pub-1",
                provider="stripe",
                display_name="Stripe Butikk",
                status="active",
                auth_mode="api_key",
                auto_post=False,
                config_json={"bank_account": "1920", "fee_account": "7770"},
            )
            bank_acct = CompanyBankAccount(
                company_id=cid,
                account="12345678903",
                ledger_account_number="1920",
                is_primary=True,
            )
            db.add_all([conn, bank_acct])
            await db.commit()
            conn_id = conn.id
            bank_id = bank_acct.id

            path = f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser"
            fp_initial = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", path, body=b"{}", role=OrganizationRole.OWNER, user_id=uid
            )
            assert fp_initial is not None

            # 1. Toggling auto_post must change the fingerprint.
            conn.auto_post = True
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None
            fp_autopost = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", path, body=b"{}", role=OrganizationRole.OWNER, user_id=uid
            )
            assert fp_autopost is not None and fp_autopost != fp_initial

            # 2. Changing config_json must change the fingerprint.
            conn_reloaded = await db.get(CommerceConnection, conn_id)
            assert conn_reloaded is not None
            conn_reloaded.config_json = {"bank_account": "1921", "fee_account": "7770"}
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None
            fp_cfg = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", path, body=b"{}", role=OrganizationRole.OWNER, user_id=uid
            )
            assert fp_cfg is not None and fp_cfg != fp_autopost

            # 3. Changing CompanyBankAccount.ledger_account_number must change the fingerprint.
            ba = await db.get(CompanyBankAccount, bank_id)
            assert ba is not None
            ba.ledger_account_number = "1921"
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None
            fp_bank = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", path, body=b"{}", role=OrganizationRole.OWNER, user_id=uid
            )
            assert fp_bank is not None and fp_bank != fp_cfg
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_wave8_mva_altinn_sync_and_importer_xml(
    client: TestClient, database_url: str
) -> None:
    """#243 #9: hent-fra-altinn + importer-xml snapshots, target cards, and E2E hold/reject."""
    orgnr = "910000012"
    session, company = _setup_company(client, email="w8-mva@example.no", orgnr=orgnr)
    cid = int(company["id"])
    uid = int(session["user"]["id"])
    app = client.app
    xml_bytes = _sample_mva_xml(orgnr=orgnr, year=2025, fastsatt="5000")

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            comp.vat_registered = True
            await db.commit()
            sync_path = f"/api/v1/companies/{cid}/mva/hent-fra-altinn"

            # dry_run=true -> None; dry_run=false -> non-None hash invalidated by VAT voucher.
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db,
                    app,
                    comp,
                    "POST",
                    sync_path,
                    body=json.dumps({"year": 2025, "dry_run": True}).encode(),
                    role=OrganizationRole.OWNER,
                    user_id=uid,
                )
                is None
            )
            apply_body = json.dumps(
                {"year": 2025, "dry_run": False, "book_settlement": True}
            ).encode()
            fp_sync_before = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                sync_path,
                body=apply_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_sync_before is not None

            sync_desc = await approval_targets.describe(
                db,
                app,
                comp,
                "POST",
                sync_path,
                role=OrganizationRole.OWNER,
                user_id=uid,
                body=apply_body,
            )
            assert sync_desc == [
                "Henting av MVA-meldinger fra Altinn for 2025 "
                "(merker leverte terminer og bokfører mva-oppgjør)"
            ]

            # importer-xml: dry_run=true -> None; dry_run=false&book_settlement=true -> non-None.
            imp_path = f"/api/v1/companies/{cid}/mva/importer-xml"
            fake_file = AgentApprovalFile(
                field="file",
                attach=False,
                filename="mva-2025-t1.xml",
                content_type="application/xml",
                size=len(xml_bytes),
                content=xml_bytes,
            )
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db,
                    app,
                    comp,
                    "POST",
                    imp_path,
                    body=None,
                    query="dry_run=true",
                    files=[fake_file],
                    role=OrganizationRole.OWNER,
                    user_id=uid,
                )
                is None
            )
            fp_imp_before = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                imp_path,
                body=None,
                query="dry_run=false&book_settlement=true",
                files=[fake_file],
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_imp_before is not None

            # Missing or malformed XML fails closed with sentinel hash (never None).
            fp_missing = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                imp_path,
                body=None,
                query="dry_run=false&book_settlement=true",
                files=[],
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_missing is not None and fp_missing != fp_imp_before

            imp_desc = await approval_targets.describe(
                db,
                app,
                comp,
                "POST",
                imp_path,
                role=OrganizationRole.OWNER,
                user_id=uid,
                body=None,
                query="dry_run=false&book_settlement=true",
                files=[fake_file],
            )
            assert imp_desc == [
                "Import av MVA-melding (XML) for termin 1 i 2025 (bokfører mva-oppgjør)"
            ]

            # Post a VAT-bearing voucher in 2025 T1 -> BOTH fingerprints must change.
            await _post_simple_voucher(
                db,
                cid,
                tx_date=date(2025, 1, 20),
                tx_id="W8-MVA-1",
                debit_acc="1920",
                credit_acc="3000",
                amount=Decimal("10000.00"),
                tax_code_val="3",
            )
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            fp_sync_after = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                sync_path,
                body=apply_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            fp_imp_after = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                imp_path,
                body=None,
                query="dry_run=false&book_settlement=true",
                files=[fake_file],
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_sync_after is not None and fp_sync_after != fp_sync_before
            assert fp_imp_after is not None and fp_imp_after != fp_imp_before
    finally:
        await engine.dispose()

    # End-to-end hold -> mutate ledger -> approve must reject with 409 approval_target_changed!
    hdr = agent_header(client, cid, scopes=("read", "write"), approval_scopes=("post",))
    held = client.post(
        f"/api/v1/companies/{cid}/mva/importer-xml?dry_run=false&book_settlement=true",
        headers=hdr,
        files={"file": ("mva-2025-t1.xml", xml_bytes, "application/xml")},
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]

    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}")
    assert card.status_code == 200, card.text
    card_data = card.json()
    assert card_data["target"] == [
        "Import av MVA-melding (XML) for termin 1 i 2025 (bokfører mva-oppgjør)"
    ]
    file_ids = [item["id"] for item in card_data["files"]]
    assert len(file_ids) == 1

    # Mutate termin 1 VAT ledger while approval is waiting.
    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            await _post_simple_voucher(
                db,
                cid,
                tx_date=date(2025, 2, 10),
                tx_id="W8-MVA-2",
                debit_acc="1920",
                credit_acc="3000",
                amount=Decimal("2500.00"),
                tax_code_val="3",
            )
            await db.commit()
    finally:
        await engine.dispose()

    card_stale = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}")
    assert card_stale.status_code == 200
    assert any("Grunnlaget er endret" in line for line in card_stale.json()["target"])

    approve = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": file_ids},
    )
    assert approve.status_code == 409, approve.text
    assert approve.json()["code"] == "approval_target_changed"


@pytest.mark.asyncio
async def test_wave8_arsavslutning_close_and_reopen(client: TestClient, database_url: str) -> None:
    """#243 #9: arsavslutning close & reopen snapshot live ledger/FY/AVS state."""
    session, company = _setup_company(client, email="w8-avs@example.no")
    cid = int(company["id"])
    uid = int(session["user"]["id"])
    app = client.app

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            comp.organisation_form = "AS"
            fy2025 = await db.scalar(
                select(FinancialYear).where(
                    FinancialYear.company_id == cid, FinancialYear.year == 2025
                )
            )
            if fy2025 is None:
                fy2025 = FinancialYear(
                    company_id=cid,
                    year=2025,
                    start_date=date(2025, 1, 1),
                    end_date=date(2025, 12, 31),
                )
                db.add(fy2025)
            await db.commit()

            close_path = f"/api/v1/companies/{cid}/arsavslutning"
            reopen_path = f"/api/v1/companies/{cid}/arsavslutning/gjenapning"
            close_body = json.dumps(
                {"aar": 2025, "skattekostnad": "0.00", "bekreftet": True}
            ).encode()
            reopen_body = json.dumps({"aar": 2025}).encode()

            fp_close_1 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                close_path,
                body=close_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            fp_reopen_1 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                reopen_path,
                body=reopen_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_close_1 is not None and fp_reopen_1 is not None

            assert await approval_targets.describe(
                db,
                app,
                comp,
                "POST",
                close_path,
                role=OrganizationRole.OWNER,
                user_id=uid,
                body=close_body,
            ) == ["Årsavslutning for regnskapsåret 2025"]
            assert await approval_targets.describe(
                db,
                app,
                comp,
                "POST",
                reopen_path,
                role=OrganizationRole.OWNER,
                user_id=uid,
                body=reopen_body,
            ) == ["Gjenåpning av regnskapsåret 2025"]

            # Posting revenue in 2025 invalidates close fingerprint.
            await _post_simple_voucher(
                db,
                cid,
                tx_date=date(2025, 6, 15),
                tx_id="W8-AVS-REV",
                debit_acc="1920",
                credit_acc="3000",
                amount=Decimal("25000.00"),
            )
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            fp_close_2 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                close_path,
                body=close_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_close_2 is not None and fp_close_2 != fp_close_1

            # Closing FY 2025 + adding an AVS voucher invalidates reopen fingerprint.
            fy2025 = await db.scalar(
                select(FinancialYear).where(
                    FinancialYear.company_id == cid, FinancialYear.year == 2025
                )
            )
            assert fy2025 is not None
            fy2025.closed_at = datetime(2026, 2, 1, 12, 0, tzinfo=UTC)
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            fp_reopen_2 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                reopen_path,
                body=reopen_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_reopen_2 is not None and fp_reopen_2 != fp_reopen_1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_wave8_fx_revaluation_local_only(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#243 #9: valutavurdering snapshots open FX positions with zero external HTTP calls."""
    session, company = _setup_company(client, email="w8-fx@example.no")
    cid = int(company["id"])
    uid = int(session["user"]["id"])
    app = client.app

    def _forbid_http(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("FX revaluation snapshot must never perform external HTTP calls")

    monkeypatch.setattr(httpx.AsyncClient, "get", _forbid_http)
    monkeypatch.setattr(httpx.AsyncClient, "request", _forbid_http)

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            path = f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering"
            body = json.dumps({"as_of_date": "2025-12-31"}).encode()

            fp_before = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", path, body=body, role=OrganizationRole.OWNER, user_id=uid
            )
            assert fp_before is not None

            assert await approval_targets.describe(
                db, app, comp, "POST", path, role=OrganizationRole.OWNER, user_id=uid, body=body
            ) == ["Valutavurdering per 31.12.2025"]

            # Add an open EUR customer invoice -> must invalidate local FX snapshot.
            ar_acc = await db.scalar(
                select(Account).where(Account.company_id == cid, Account.account_number == "1500")
            )
            assert ar_acc is not None
            party = Party(
                company_id=cid,
                party_type=PartyType.KUNDE,
                party_id="K-EUR-1",
                name="Euro Kunde GmbH",
                balance_account_id=ar_acc.id,
            )
            db.add(party)
            await db.flush()
            doc = SalesDocument(
                company_id=cid,
                party_id=party.id,
                document_type=DocumentType.FAKTURA,
                status=InvoiceStatus.UTSTEDT,
                document_number=1001,
                seller_name=comp.name,
                buyer_name=party.name,
                issue_date=date(2025, 11, 15),
                due_date=date(2025, 12, 15),
                currency_code="EUR",
                exchange_rate=Decimal("11.50"),
                exchange_rate_date=date(2025, 11, 15),
                issued_at=utc_now(),
            )
            db.add(doc)
            await db.flush()
            db.add(
                SalesDocumentLine(
                    document_pk=doc.id,
                    line_no=1,
                    description="Konsulenttimer",
                    quantity=Decimal("10"),
                    unit_code="HUR",
                    unit_price=Decimal("100.00"),
                    tax_code="0",
                    tax_rate=Decimal("0"),
                    income_account_number="3100",
                    net_amount=Decimal("1000.00"),
                    vat_amount=Decimal("0.00"),
                )
            )
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            fp_after = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", path, body=body, role=OrganizationRole.OWNER, user_id=uid
            )
            assert fp_after is not None and fp_after != fp_before
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_wave8_skatteoppgjor_snapshot(client: TestClient, database_url: str) -> None:
    """#243 #9: skatteoppgjor skips preview_only=true and hashes 2500/2540 balances when booking."""
    session, company = _setup_company(client, email="w8-skatt@example.no")
    cid = int(company["id"])
    uid = int(session["user"]["id"])
    app = client.app

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            comp.organisation_form = "AS"
            await db.commit()
            path = f"/api/v1/companies/{cid}/avstemming/skatteoppgjor"

            preview_body = json.dumps(
                {
                    "income_year": 2025,
                    "settlement_date": "2026-10-15",
                    "assessed_tax": "50000.00",
                    "preview_only": True,
                }
            ).encode()
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db,
                    app,
                    comp,
                    "POST",
                    path,
                    body=preview_body,
                    role=OrganizationRole.OWNER,
                    user_id=uid,
                )
                is None
            )

            book_body = json.dumps(
                {
                    "income_year": 2025,
                    "settlement_date": "2026-10-15",
                    "assessed_tax": "50000.00",
                    "preview_only": False,
                }
            ).encode()
            fp_before = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                path,
                body=book_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_before is not None

            assert await approval_targets.describe(
                db,
                app,
                comp,
                "POST",
                path,
                role=OrganizationRole.OWNER,
                user_id=uid,
                body=book_body,
            ) == ["Skatteoppgjør for inntektsåret 2025 per 15.10.2026"]

            # Post a tax provision on 2500 -> preview_skatteoppgjor lines change -> hash changes.
            await _post_simple_voucher(
                db,
                cid,
                tx_date=date(2025, 12, 31),
                tx_id="W8-SKATT-PROV",
                debit_acc="8300",
                credit_acc="2500",
                amount=Decimal("40000.00"),
            )
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            fp_after = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                path,
                body=book_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_after is not None and fp_after != fp_before
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_wave8_opening_and_landbruk_reversering(
    client: TestClient, database_url: str
) -> None:
    """#243 #9: inngaende-balanse/reversering & landbruk/{telling,uttak}/reversering snapshots."""
    session, company = _setup_company(client, email="w8-rev@example.no")
    cid = int(company["id"])
    uid = int(session["user"]["id"])
    app = client.app

    engine, sm = await _make_db_session(database_url)
    try:
        async with sm() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            comp.organisation_form = "ENK"
            comp.landbruk = True
            await db.commit()
            fy2025 = await db.scalar(
                select(FinancialYear).where(
                    FinancialYear.company_id == cid, FinancialYear.year == 2025
                )
            )
            if fy2025 is None:
                fy2025 = FinancialYear(
                    company_id=cid,
                    year=2025,
                    start_date=date(2025, 1, 1),
                    end_date=date(2025, 12, 31),
                )
                db.add(fy2025)
                await db.commit()

            # 1. inngaende-balanse/reversering (empty body!)
            ib_path = f"/api/v1/companies/{cid}/inngaende-balanse/reversering"
            fp_ib_empty = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", ib_path, body=None, role=OrganizationRole.OWNER, user_id=uid
            )
            assert fp_ib_empty is not None
            assert await approval_targets.describe(
                db, app, comp, "POST", ib_path, role=OrganizationRole.OWNER, user_id=uid, body=None
            ) == ["Reversering av inngående balanse"]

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

            fp_ib_posted = await approval_fingerprints.compute_target_fingerprint(
                db, app, comp, "POST", ib_path, body=None, role=OrganizationRole.OWNER, user_id=uid
            )
            assert fp_ib_posted is not None and fp_ib_posted != fp_ib_empty

            ib_desc = await approval_targets.describe(
                db, app, comp, "POST", ib_path, role=OrganizationRole.OWNER, user_id=uid, body=None
            )
            assert len(ib_desc) == 1 and "Reversering av inngående balanse (bilag " in ib_desc[0]

            # 2. landbruk/{telling,uttak}/reversering
            telling_path = f"/api/v1/companies/{cid}/landbruk/telling/reversering"
            uttak_path = f"/api/v1/companies/{cid}/landbruk/uttak/reversering"
            year_body = json.dumps({"aar": 2025}).encode()

            fp_tell_1 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                telling_path,
                body=year_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            fp_uttak_1 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                uttak_path,
                body=year_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_tell_1 is not None and fp_uttak_1 is not None
            assert await approval_targets.describe(
                db,
                app,
                comp,
                "POST",
                telling_path,
                role=OrganizationRole.OWNER,
                user_id=uid,
                body=year_body,
            ) == ["Tilbaketrekking av buskap- og varelagerstelling for 2025"]
            assert await approval_targets.describe(
                db,
                app,
                comp,
                "POST",
                uttak_path,
                role=OrganizationRole.OWNER,
                user_id=uid,
                body=year_body,
            ) == ["Tilbaketrekking av private uttak for 2025"]

            # Closing FY 2025 invalidates both farm-reversal snapshots.
            fy2025 = await db.scalar(
                select(FinancialYear).where(
                    FinancialYear.company_id == cid, FinancialYear.year == 2025
                )
            )
            assert fy2025 is not None
            fy2025.closed_at = datetime(2026, 2, 1, 12, 0, tzinfo=UTC)
            await db.commit()
            db.expire_all()
            comp = await db.get(Company, cid)
            assert comp is not None

            fp_tell_2 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                telling_path,
                body=year_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            fp_uttak_2 = await approval_fingerprints.compute_target_fingerprint(
                db,
                app,
                comp,
                "POST",
                uttak_path,
                body=year_body,
                role=OrganizationRole.OWNER,
                user_id=uid,
            )
            assert fp_tell_2 is not None and fp_tell_2 != fp_tell_1
            assert fp_uttak_2 is not None and fp_uttak_2 != fp_uttak_1
    finally:
        await engine.dispose()


def test_wave8_domain_en_translations() -> None:
    """#248: all 7 new Wave 8 domain NB strings translate cleanly to English."""
    cases = [
        (
            "Betalingen har ukjent eller uavklart status hos banken (mangler ekstern "
            "betalings-ID). Kontroller nettbanken først, og bekreft med "
            "confirm_dismiss_unconfirmed=true hvis betalingen ikke ble opprettet i banken.",
            "confirm_dismiss_unconfirmed=true",
        ),
        (
            "Betalingen er fortsatt under opprettelse mot banken. Vent noen minutter og prøv "
            "igjen hvis nettverksforespørselen ble avbrutt.",
            "still being initiated",
        ),
        (
            "Avklart manuelt etter kontroll i nettbanken",
            "Resolved manually",
        ),
        (
            "inntektsmeldingen er under innsending eller har usikker status hos NAV og kan ikke "
            "redigeres; oppdater status fra NAV først",
            "uncertain status at NAV",
        ),
        (
            "inntektsmeldingen er allerede sendt til NAV og kan ikke endres uten "
            "aarsak_innsending='Endring'",
            "aarsak_innsending='Endring'",
        ),
        (
            "inntektsmeldingen er fortsatt under innsending til NAV; vent et par minutter før du "
            "oppdaterer status på nytt",
            "still being submitted to NAV",
        ),
        (
            "oppbevaringsfristen for dette selskapet er utløpt, og selskapet kan ikke lenger "
            "gjenåpnes",
            "retention period",
        ),
        (
            "en automatisk purring ble sendt på e-post, men purringsposten ble ikke lagret; "
            "opprett purringen manuelt for å fullføre og koble e-postloggen",
            "automatic reminder email",
        ),
    ]
    for nb, expected_en_fragment in cases:
        assert error_messages_en.localize_text(nb, language="nb") == nb
        en = error_messages_en.localize_text(nb, language="en")
        assert en != nb
        assert expected_en_fragment in en
        assert "\u2014" not in en
