"""Wave 4 security regression tests for auth, approvals, and EN translation cleanup.

Covers `#136`:
- Item 2: JSON ``null`` (``b"null"``) and empty body (``b""``) on optional-body
  ``key_post`` / ``key_send`` routes (``utsendelse/purreplan/kjor``,
  ``koblinger/hendelser/bokfor-alle``, ``bank/linjer/{line_id}/bokfor-regel``)
- Item 3: TOCTOU union & field coverage on timesheet period approval
  (``POST .../timer/timelister/perioder/{period_id}/godkjenn`` & ``.../godkjenn-flere``)
- Item 4: Zero-PII SHA-256 ``national_id`` digest on ``POST .../aksjonaer/send``
- Item 5(b): Recipient email (``Party.email`` / ``DocumentEmailLog``) TOCTOU on
  ``POST .../utsendelse/purreplan/kjor``
- Item 11: Deeply nested JSON ``RecursionError`` safety in ``auth/approvals.py:_received_body``
- Item 12: TOCTOU snapshotters + «Gjelder» card descriptions for all 7 remaining
  body-addressed ``key_post`` routes (``autopost/kjor``, ``bank/smartforslag/bokfor``,
  ``bank/overforinger``, ``bank/overforinger/masse``, ``mva/registrering/etterfakturer``,
  ``anlegg/avskrivning/reversering``, ``betalinger/bankkobling/synkroniser-alle``), plus
  ``year`` filtering in ``describe_skattemelding_validation_job``
- Items 24 & 26: Removed dead ``auth.maskinporten.configured_scopes`` and cleaned
  shadowed/stale keys in ``core/error_messages_en.py``
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.aksjonaer import service as aksjonaer_service
from myntos.auth import approval_fingerprints, approval_targets, approvals, maskinporten
from myntos.auth._approval_fingerprints_body import _aksjonaer_body_snapshot
from myntos.auth.maskinporten import client as maskinporten_client
from myntos.core import error_messages_en
from myntos.core.clock import oslo_today, utc_now
from myntos.domain.bank import rules as bank_rules
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
)
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company, CompanyBankAccount, PartyType
from myntos.domain.mottak.autopost_models import AutopostSettings, SupplierCodingRule
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.timer.models import Project, TimeEntry, TimesheetPeriod
from myntos.skattemelding.models import SkattemeldingValidationJob
from tests.conftest import agent_header, register, write
from tests.test_lonn import TENOR_FNR_1, TENOR_FNR_2


def _setup_company_and_key(
    client: TestClient,
    *,
    email: str,
    scopes: Sequence[str] = ("read", "write"),
    approval_scopes: Sequence[str] = ("post",),
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str]]:
    session = register(client, email, full_name="Wave4 Test")
    org_id = int(session["memberships"][0]["organization_id"])
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": "910000012", "name": f"Wave4 {email}"},
    ).json()
    headers = agent_header(
        client,
        int(company["id"]),
        scopes=scopes,
        approval_scopes=approval_scopes,
    )
    return session, company, headers


async def _make_db_session(database_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _create_bank_statement_and_line(
    cid: int,
    bank_account_id: int,
    *,
    dedup_key: str,
    direction: CashFlowDirection,
    amount: Decimal,
    remittance: str = "Bankgebyr",
) -> tuple[BankStatementFile, BankStatement, BankStatementLine]:
    sf = BankStatementFile(
        company_id=cid,
        filename=f"{dedup_key}.xml",
        content_type="application/xml",
        byte_size=256,
        sha256=(dedup_key * 16)[:64],
        storage_key=f"bank-w4-{dedup_key}",
        camt_version="camt.053.001.02",
    )
    stmt = BankStatement(
        company_id=cid,
        bank_account_id=bank_account_id,
        statement_ref=f"STMT-{dedup_key}",
        from_date=date(2026, 6, 1),
        to_date=date(2026, 6, 30),
        opening_balance=Decimal("10000.00"),
        closing_balance=Decimal("9950.00"),
    )
    line = BankStatementLine(
        company_id=cid,
        bank_account_id=bank_account_id,
        dedup_key=dedup_key,
        booking_date=date(2026, 6, 10),
        direction=direction,
        amount=amount,
        currency="NOK",
        counterparty_name="Bank AS",
        remittance=remittance,
    )
    return sf, stmt, line


# --- Items 2 & 5(b): JSON null / empty body + recipient email TOCTOU ----------


async def test_null_and_empty_body_and_purreplan_recipient_email_toctou(
    client: TestClient, database_url: str
) -> None:
    """``b"null"`` / ``b""`` must still fingerprint and describe optional-body routes,
    and mutating ``Party.email`` must invalidate ``purreplan/kjor`` fingerprints.
    """
    _, company, _ = _setup_company_and_key(client, email="wave4-null-body@example.no")
    cid = int(company["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None

            # Create an overdue issued invoice with a Party.email
            customer = await party_service.create_party(
                db,
                company=comp,
                party_type=PartyType.KUNDE,
                name="Forfalt Kunde AS",
                email="regnskap@forfalt-kunde.no",
            )
            overdue_due = oslo_today() - timedelta(days=20)
            inv = SalesDocument(
                company_id=cid,
                party_id=customer.id,
                document_type=DocumentType.FAKTURA,
                status=InvoiceStatus.UTSTEDT,
                document_number="2026-0001",
                buyer_name="Forfalt Kunde AS",
                seller_name="Wave4 Test AS",
                issue_date=overdue_due - timedelta(days=14),
                due_date=overdue_due,
                issued_at=utc_now(),
                currency_code="NOK",
                exchange_rate=Decimal("1.000000"),
            )
            db.add(inv)
            await db.flush()

            purr_path = f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor"
            for raw_body in (b"", b"null", b"{}"):
                fp_before = await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", purr_path, body=raw_body
                )
                assert fp_before is not None, f"expected fingerprint for body={raw_body!r}"
                targets = await approval_targets.describe(
                    db, client.app, comp, "POST", purr_path, body=raw_body
                )
                assert targets, f"expected non-empty Gjelder for body={raw_body!r}"
                assert any("purr" in t.lower() for t in targets), targets

            # Explicit document_ids + empty body both react to Party.email hijack!
            fp_empty_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", purr_path, body=b""
            )
            fp_null_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", purr_path, body=b"null"
            )
            explicit_body = json.dumps({"document_ids": [inv.id]}).encode("utf-8")
            fp_explicit_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", purr_path, body=explicit_body
            )
            assert fp_empty_1 == fp_null_1
            assert fp_explicit_1 is not None

            customer.email = "attacker@evil.example"
            await db.flush()
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", purr_path, body=b""
                )
                != fp_empty_1
            )
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", purr_path, body=b"null"
                )
                != fp_null_1
            )
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", purr_path, body=explicit_body
                )
                != fp_explicit_1
            )

            # Koblinger bokfor-alle with JSON null body
            conn = CommerceConnection(
                company_id=cid,
                public_id="pub-wave4-null",
                provider="shopify",
                display_name="NullShop AS",
            )
            db.add(conn)
            await db.flush()
            db.add(
                CommerceEvent(
                    company_id=cid,
                    connection_id=conn.id,
                    provider="shopify",
                    external_event_id="ev-null-1",
                    event_kind="settlement",
                    event_date=date(2026, 6, 10),
                    gross_sales=Decimal("500.00"),
                    net_amount=Decimal("490.00"),
                    status="pending",
                    needs_review=False,
                )
            )
            await db.flush()
            kb_path = f"/api/v1/companies/{cid}/koblinger/hendelser/bokfor-alle"
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", kb_path, body=b"null"
                )
                is not None
            )
            kb_targets = await approval_targets.describe(
                db, client.app, comp, "POST", kb_path, body=b"null"
            )
            assert any("1 synkronisert oppgjør" in t for t in kb_targets), kb_targets

            # Bank bokfor-regel with JSON null body still fingerprints & describes active BankRule
            ba = CompanyBankAccount(company_id=cid, account="12345678903", is_primary=True)
            db.add(ba)
            await db.flush()
            sf, stmt, line = _create_bank_statement_and_line(
                cid, ba.id, dedup_key="w4null", direction=CashFlowDirection.UT, amount=Decimal("50")
            )
            db.add(sf)
            await db.flush()
            stmt.file_id = sf.id
            db.add(stmt)
            await db.flush()
            line.statement_id = stmt.id
            db.add(line)
            await db.flush()
            rule = await bank_rules.create_rule(
                db,
                company=comp,
                name="Bankgebyr-regel",
                direction=bank_rules.RuleDirection.UT,
                match_text="Bankgebyr",
                type_code="bankgebyr",
                tax_code="0",
            )
            await db.flush()
            regel_path = f"/api/v1/companies/{cid}/bank/linjer/{line.id}/bokfor-regel"
            fp_reg_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", regel_path, body=b"null"
            )
            reg_targets = await approval_targets.describe(
                db, client.app, comp, "POST", regel_path, body=b"null"
            )
            assert any("Bankgebyr-regel" in t for t in reg_targets), reg_targets
            rule.type_code = "kontorrekvisita"
            await db.flush()
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", regel_path, body=b"null"
                )
                != fp_reg_1
            )
    finally:
        await engine.dispose()


# --- Item 3: Timesheet period TOCTOU union & field coverage -------------------


async def test_timesheet_period_snapshot_catches_unlinked_injection_and_rate_edits(
    client: TestClient, database_url: str
) -> None:
    """Injecting unlinked entries in ``[period_start, period_end]`` or editing
    ``hourly_rate`` / ``project_id`` / ``activity`` / ``description`` changes fingerprint.
    """
    session, company, _ = _setup_company_and_key(client, email="wave4-ts-toctou@example.no")
    cid = int(company["id"])
    user_id = int(session["user"]["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            p1 = Project(company_id=cid, code="P1", name="Prosjekt 1")
            p2 = Project(company_id=cid, code="P2", name="Prosjekt 2")
            db.add_all([p1, p2])
            await db.flush()
            period = TimesheetPeriod(
                company_id=cid,
                user_id=user_id,
                period_start=date(2026, 6, 1),
                period_end=date(2026, 6, 7),
                status="innsendt",
            )
            db.add(period)
            await db.flush()
            linked_entry = TimeEntry(
                company_id=cid,
                project_id=p1.id,
                user_id=user_id,
                timesheet_period_id=period.id,
                worked_on=date(2026, 6, 2),
                hours=Decimal("7.50"),
                duration_seconds=27000,
                hourly_rate=Decimal("1000.00"),
                activity="Utvikling",
                description="Vanlig arbeid",
            )
            db.add(linked_entry)
            await db.flush()

            single_path = f"/api/v1/companies/{cid}/timer/timelister/perioder/{period.id}/godkjenn"
            batch_path = f"/api/v1/companies/{cid}/timer/timelister/perioder/godkjenn-flere"
            batch_body = json.dumps({"period_ids": [period.id]}).encode("utf-8")

            fp_single_0 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", single_path
            )
            fp_batch_0 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", batch_path, body=batch_body
            )
            assert fp_single_0 is not None and fp_batch_0 is not None

            # 1. Injecting an UNLINKED entry inside [period_start, period_end] for the same user
            injected = TimeEntry(
                company_id=cid,
                project_id=p1.id,
                user_id=user_id,
                timesheet_period_id=None,
                worked_on=date(2026, 6, 4),
                hours=Decimal("12.00"),
                duration_seconds=43200,
                hourly_rate=Decimal("2000.00"),
                entry_kind="overtid_100",
                activity="Overtid",
                description="Injiserte timer",
            )
            db.add(injected)
            await db.flush()
            fp_single_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", single_path
            )
            fp_batch_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", batch_path, body=batch_body
            )
            assert fp_single_1 != fp_single_0
            assert fp_batch_1 != fp_batch_0

            # 2. Mutating hourly_rate, project_id, activity, description each changes fingerprint
            linked_entry.hourly_rate = Decimal("2500.00")
            await db.flush()
            fp_single_2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", single_path
            )
            assert fp_single_2 != fp_single_1

            linked_entry.project_id = p2.id
            await db.flush()
            fp_single_3 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", single_path
            )
            assert fp_single_3 != fp_single_2

            linked_entry.activity = "Rådgivning"
            await db.flush()
            fp_single_4 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", single_path
            )
            assert fp_single_4 != fp_single_3

            linked_entry.description = "Endret beskrivelse"
            await db.flush()
            fp_single_5 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", single_path
            )
            assert fp_single_5 != fp_single_4
    finally:
        await engine.dispose()


# --- Item 4: Aksjonaer national_id zero-PII digest ----------------------------


async def test_aksjonaer_send_snapshots_national_id_without_storing_raw_pii(
    client: TestClient, database_url: str
) -> None:
    """Mutating ``Shareholder.national_id`` changes ``aksjonaer/send`` fingerprint
    while keeping raw fødselsnummer out of the canonical snapshot dict.
    """
    _, company, _ = _setup_company_and_key(client, email="wave4-aksjonaer-fnr@example.no")
    cid = int(company["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            sc = await aksjonaer_service.create_share_class(
                db,
                company=comp,
                code="01",
                name="Ordinære aksjer",
                opening_year=2025,
                opening_shares=100,
                opening_par_value=Decimal("300.00"),
                opening_share_capital=Decimal("30000.00"),
            )
            # Official synthetic Tenor test identifiers (zero real PII)
            fnr_1 = TENOR_FNR_1
            fnr_2 = TENOR_FNR_2
            sh = await aksjonaer_service.create_shareholder(
                db,
                company=comp,
                kind="person",
                name="Ola Nordmann",
                national_id=fnr_1,
                opening_holdings={sc.id: 100},
            )
            await db.flush()
            sh_id = sh.id
            db.expire_all()
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None

            path = f"/api/v1/companies/{cid}/aksjonaer/send"
            body = json.dumps({"aar": 2025}).encode("utf-8")

            snap_1 = await _aksjonaer_body_snapshot(
                db, comp, {"aar": 2025}, is_handled_error=lambda _e: False
            )
            serialized = json.dumps(snap_1)
            assert fnr_1 not in serialized
            sh_entry = snap_1[0]["classes"][0]["shareholders"][0]
            assert isinstance(sh_entry["national_id_sha256"], str)
            assert len(sh_entry["national_id_sha256"]) == 64

            fp_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=body
            )
            sh_reloaded = await aksjonaer_service.get_shareholder(
                db, company=comp, shareholder_id=sh_id
            )
            sh_reloaded.national_id = fnr_2
            await db.flush()
            db.expire_all()
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            fp_2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", path, body=body
            )
            assert fp_1 is not None and fp_2 != fp_1
    finally:
        await engine.dispose()


# --- Item 11: RecursionError on approval hold (_received_body) ----------------


async def test_deeply_nested_json_on_held_route_returns_422_not_500(client: TestClient) -> None:
    """Deeply nested JSON sent by an ask-first agent key never triggers HTTP 500."""
    _, company, ask_hdr = _setup_company_and_key(
        client,
        email="wave4-recursion-hold@example.no",
        scopes=("read", "write"),
        approval_scopes=("post",),
    )
    cid = int(company["id"])
    # Depth 5_000 passes C _json decode and hits jsonable_encoder RecursionError unless handled.
    resp_5k = client.post(
        f"/api/v1/companies/{cid}/bank/smartforslag/bokfor",
        content=b"[" * 5_000 + b"]" * 5_000,
        headers={**ask_hdr, "Content-Type": "application/json"},
    )
    assert resp_5k.status_code == 422, resp_5k.text

    # Depth 50_000 hits body/JSON parser depth limit cleanly with 400 or 422, never 500.
    resp_50k = client.post(
        f"/api/v1/companies/{cid}/bank/smartforslag/bokfor",
        content=b"[" * 50_000 + b"]" * 50_000,
        headers={**ask_hdr, "Content-Type": "application/json"},
    )
    assert resp_50k.status_code in (400, 422), resp_50k.text

    # Direct verification of auth/approvals.py:_received_body catching RecursionError.
    class _FakeRoute:
        body_field = None

    class _FakeRequest:
        def __init__(self) -> None:
            self.headers = {"content-type": "application/json"}

        async def body(self) -> bytes:
            return b"[[[]]]"

        async def json(self) -> Any:
            raise RecursionError("maximum recursion depth exceeded")

    with pytest.raises(RequestValidationError) as exc_info:
        await approvals._received_body(_FakeRequest(), _FakeRoute())  # type: ignore[arg-type]
    assert exc_info.value.errors()[0]["type"] == "json_invalid"


# --- Item 12: Remaining 7 body-addressed key_post routes + job_id year filter -


async def test_remaining_seven_key_post_routes_and_validation_job_year_filter(
    client: TestClient, database_url: str
) -> None:
    """Verify fingerprints & «Gjelder» cards for all 7 Item-12 routes + job_id year filter."""
    _, company, _ = _setup_company_and_key(client, email="wave4-seven-routes@example.no")
    cid = int(company["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None

            # 1. autopost/kjor (empty, null, and explicit IDs)
            db.add(AutopostSettings(company_id=cid, enabled=True))
            rule = SupplierCodingRule(
                company_id=cid,
                priority=10,
                supplier_name_contains="Strøm AS",
                account_number="6340",
                tax_code="1",
                active=True,
            )
            mail = IncomingMailDocument(
                company_id=cid,
                message_id="<w4-autopost@example.no>",
                attachment_index=0,
                sender_email="faktura@strom.no",
                envelope_from="faktura@strom.no",
                recipient_address="test@myntos.no",
                filename="strom.pdf",
                content_type="application/pdf",
                byte_size=128,
                sha256="a" * 64,
                storage_key="w4-autopost-mail-1",
                status=MailDocumentStatus.NY,
                received_at=utc_now(),
            )
            db.add_all([rule, mail])
            await db.flush()
            ap_path = f"/api/v1/companies/{cid}/autopost/kjor"
            fp_ap_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", ap_path, body=b""
            )
            fp_ap_null = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", ap_path, body=b"null"
            )
            assert fp_ap_1 is not None and fp_ap_1 == fp_ap_null
            ap_targets = await approval_targets.describe(
                db, client.app, comp, "POST", ap_path, body=b"null"
            )
            assert any("Automatisk bokføring" in t for t in ap_targets), ap_targets
            rule.account_number = "6800"
            await db.flush()
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", ap_path, body=b""
                )
                != fp_ap_1
            )

            # 2, 3, 4. bank/smartforslag/bokfor, bank/overforinger, bank/overforinger/masse
            ba1 = CompanyBankAccount(
                company_id=cid, account="12345678903", ledger_account_number="1920", is_primary=True
            )
            ba2 = CompanyBankAccount(
                company_id=cid, account="12345678911", ledger_account_number="1921"
            )
            db.add_all([ba1, ba2])
            await db.flush()
            sf1, st1, line_out = _create_bank_statement_and_line(
                cid,
                ba1.id,
                dedup_key="w4out",
                direction=CashFlowDirection.UT,
                amount=Decimal("250.00"),
                remittance="Overføring til sparekonto",
            )
            sf2, st2, line_in = _create_bank_statement_and_line(
                cid,
                ba2.id,
                dedup_key="w4in",
                direction=CashFlowDirection.INN,
                amount=Decimal("250.00"),
                remittance="Overføring fra driftskonto",
            )
            db.add_all([sf1, sf2])
            await db.flush()
            st1.file_id = sf1.id
            st2.file_id = sf2.id
            db.add_all([st1, st2])
            await db.flush()
            line_out.statement_id = st1.id
            line_in.statement_id = st2.id
            db.add_all([line_out, line_in])
            await db.flush()

            smart_path = f"/api/v1/companies/{cid}/bank/smartforslag/bokfor"
            smart_body = json.dumps({"line_ids": [line_out.id]}).encode("utf-8")
            fp_smart_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", smart_path, body=smart_body
            )
            assert fp_smart_1 is not None
            assert await approval_targets.describe(
                db, client.app, comp, "POST", smart_path, body=smart_body
            )

            tr_path = f"/api/v1/companies/{cid}/bank/overforinger"
            tr_body = json.dumps({"from_line_id": line_out.id, "to_line_id": line_in.id}).encode(
                "utf-8"
            )
            fp_tr_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", tr_path, body=tr_body
            )
            tr_targets = await approval_targets.describe(
                db, client.app, comp, "POST", tr_path, body=tr_body
            )
            assert fp_tr_1 is not None and len(tr_targets) == 2

            tr_batch_path = f"/api/v1/companies/{cid}/bank/overforinger/masse"
            tr_batch_body = json.dumps(
                {"pairs": [{"from_line_id": line_out.id, "to_line_id": line_in.id}]}
            ).encode("utf-8")
            fp_trb_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", tr_batch_path, body=tr_batch_body
            )
            assert fp_trb_1 is not None
            assert await approval_targets.describe(
                db, client.app, comp, "POST", tr_batch_path, body=tr_batch_body
            )

            # Mutating GL mapping on ba2 invalidates both single & batch transfer fingerprints!
            ba2.ledger_account_number = "1922"
            await db.flush()
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", tr_path, body=tr_body
                )
                != fp_tr_1
            )
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", tr_batch_path, body=tr_batch_body
                )
                != fp_trb_1
            )

            # 5. mva/registrering/etterfakturer
            inv = SalesDocument(
                company_id=cid,
                document_type=DocumentType.FAKTURA,
                status=InvoiceStatus.UTSTEDT,
                document_number="2026-0099",
                buyer_name="MVA Kunde AS",
                seller_name="Wave4 Test AS",
                issue_date=date(2026, 3, 1),
                due_date=date(2026, 3, 15),
                issued_at=utc_now(),
                currency_code="NOK",
                exchange_rate=Decimal("1.000000"),
            )
            db.add(inv)
            await db.flush()
            ett_path = f"/api/v1/companies/{cid}/mva/registrering/etterfakturer"
            ett_body = json.dumps({"document_id": inv.id, "tax_code": "3"}).encode("utf-8")
            fp_ett_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", ett_path, body=ett_body
            )
            ett_targets = await approval_targets.describe(
                db, client.app, comp, "POST", ett_path, body=ett_body
            )
            assert fp_ett_1 is not None
            assert any("Etterfakturering av mva" in t for t in ett_targets), ett_targets
            comp.vat_registered = True
            await db.flush()
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", ett_path, body=ett_body
                )
                != fp_ett_1
            )

            # 6. anlegg/avskrivning/reversering
            rev_path = f"/api/v1/companies/{cid}/anlegg/avskrivning/reversering"
            rev_body = json.dumps({"aar": 2026}).encode("utf-8")
            fp_rev_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", rev_path, body=rev_body
            )
            rev_targets = await approval_targets.describe(
                db, client.app, comp, "POST", rev_path, body=rev_body
            )
            assert fp_rev_1 is not None
            assert rev_targets == ["Reversering av skattemessige avskrivninger for 2026"]

            # 7. betalinger/bankkobling/synkroniser-alle (empty & null body)
            consent = BankConsent(
                company_id=cid,
                provider="ztl",
                external_consent_id="consent-w4-1",
                bank_name="DNB",
                status=BankConsentStatus.AKTIV.value,
                valid_days=180,
            )
            db.add(consent)
            await db.flush()
            conn_acct = BankConnectedAccount(
                company_id=cid,
                consent_id=consent.id,
                company_bank_account_id=ba1.id,
                provider="ztl",
                external_account_id="ext-acct-1",
                name="Driftskonto",
                bban="12345678903",
                currency="NOK",
            )
            db.add(conn_acct)
            await db.flush()
            sync_all_path = f"/api/v1/companies/{cid}/betalinger/bankkobling/synkroniser-alle"
            fp_sync_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", sync_all_path, body=b""
            )
            fp_sync_null = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", sync_all_path, body=b"null"
            )
            assert fp_sync_1 is not None and fp_sync_1 == fp_sync_null
            sync_targets = await approval_targets.describe(
                db, client.app, comp, "POST", sync_all_path, body=b"null"
            )
            assert any("1 tilkoblet bankkonto" in t for t in sync_targets), sync_targets
            conn_acct.company_bank_account_id = ba2.id
            await db.flush()
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", sync_all_path, body=b""
                )
                != fp_sync_1
            )

            # 8. SkattemeldingValidationJob year filter prevents cross-year display
            db.add(
                SkattemeldingValidationJob(
                    company_id=cid,
                    year=2025,
                    job_id="job-cross-year-1",
                    status="pending",
                    melding_id="m-2025",
                    partsnummer=999111,
                    request_xml="<xml/>",
                    content_hash="f" * 64,
                    answers={},
                    has_auditor=False,
                    forhaandsfastsetting=False,
                    aarsresultat=Decimal("50000.00"),
                    skattemessig_resultat=Decimal("50000.00"),
                    findings=[],
                )
            )
            await db.flush()
            wrong_year_path = (
                f"/api/v1/companies/{cid}/skattemelding/2024/"
                "validering-jobb/job-cross-year-1/oppdater"
            )
            right_year_path = (
                f"/api/v1/companies/{cid}/skattemelding/2025/"
                "validering-jobb/job-cross-year-1/oppdater"
            )
            wrong_targets = await approval_targets.describe(
                db, client.app, comp, "POST", wrong_year_path
            )
            right_targets = await approval_targets.describe(
                db, client.app, comp, "POST", right_year_path
            )
            assert any("finnes ikke i regnskapet" in t for t in wrong_targets), wrong_targets
            assert any("2025" in t and "job-cross-year-1" in t for t in right_targets), (
                right_targets
            )
    finally:
        await engine.dispose()


# --- Items 24 & 26: Dead Maskinporten helper & EN translation cleanup ---------


def test_wave4_dead_code_and_en_translation_cleanup() -> None:
    assert not hasattr(maskinporten, "configured_scopes")
    assert not hasattr(maskinporten_client, "configured_scopes")

    # Shadowed keys removed from error_messages_en still translate via FINDINGS_EXACT_EN
    assert (
        error_messages_en.localize_text("Inngående balanse har ingen linjer.", language="en")
        == "The opening balance has no lines."
    )
    assert (
        error_messages_en.localize_text(
            "Et bilag har minst to linjer: noe i debet og noe i kredit.", language="en"
        )
        == "A voucher must have at least two lines: a debit entry and a credit entry."
    )
    # 6 stale keys are gone
    for stale in (
        "reversering av en feriepengejustering krever en skriftlig begrunnelse (minst 5 tegn)",
        "Myntos støtter bare offentlige OAuth 2.1 + PKCE-klienter "
        "(token_endpoint_auth_method=none)",
        "Skatteetaten returnerte ingen forsendelsesId etter innsending av a-melding.",
        "EØS-dokument-e-post er ikke konfigurert på denne installasjonen",
        "ZTL Payment returnerte en ugyldig selskapsliste.",
        "ZTL Payment returnerte et ugyldig transaksjonsdetaljsvar.",
    ):
        assert stale not in error_messages_en._EXACT_EN
