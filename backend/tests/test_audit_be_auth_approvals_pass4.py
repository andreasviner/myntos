"""Pass-4 deep-audit regression tests for ``be-auth-approvals``.

Covers every security, reliability, concurrency, and TOCTOU fix from Pass 4:
- External agent keys lacking ``psd2_read_allowed`` or ``mottak_mail_read_allowed``
  cannot bypass those gates by holding a request and reading live bank accounts,
  bank transaction counterparties, or Mottatt email subjects/senders from
  ``ApprovalResponse.target`` on ``GET /godkjenninger`` or ``GET /godkjenninger/{id}``
  (including after ongoing access is revoked post-hold), while human reviewers
  still see full ``target`` details on ``/godkjenning/``.
- ``approvals.hold`` bounds ``path`` (<= 512), ``query`` (<= 2048), and
  ``content_type`` (<= 255) to the ``AgentApproval`` column limits and rejects
  oversized values cleanly with HTTP 413 ``approval_too_large`` rather than
  crashing PostgreSQL with ``StringDataRightTruncationError``.
- ``approvals_filing.settle_filings`` uses an atomic conditional ``UPDATE``
  (``WHERE status = 'pending'``) and ``set_committed_value`` so a concurrent
  ``DECLINED`` / ``WITHDRAWN`` decision is never overwritten back to ``DONE``.
- ``_snap_sales_document`` includes ``project_id`` and ``dimension_value_ids``
  so post-hold ``PATCH /faktura/{document_id}`` mutations to GL dimension or
  project allocation trigger 409 ``approval_target_changed`` before issuing.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from decimal import Decimal

import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.approvals_filing import settle_filings
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import approvals
from myntos.core.clock import utc_now
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    OpenBankingProviderCode,
)
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalKind,
    AgentApprovalStatus,
    AgentKey,
    FilingType,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import CompanyBankAccount
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus
from tests.conftest import agent_header, write
from tests.test_agent_approvals import _approve, _asking, _books, _pay
from tests.test_agent_psd2_gate import _issue_agent_with_id

THIS_YEAR = utc_now().year
PRIOR_YEAR = THIS_YEAR - 1


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _run_db[T](client: TestClient, coro_fn: Callable[[AsyncSession], Awaitable[T]]) -> T:
    factory = _sessions(client)

    async def _go() -> T:
        async with factory() as db:
            res = await coro_fn(db)
            await db.commit()
            return res

    return asyncio.run(_go())


def _seed_psd2_and_mail(client: TestClient, *, company_id: int) -> dict[str, int]:
    async def _seed(db: AsyncSession) -> dict[str, int]:
        ba = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company_id)
        )
        if ba is None:
            ba = CompanyBankAccount(
                company_id=company_id,
                account="12345678903",
                label="Driftskonto",
                is_primary=True,
            )
            db.add(ba)
            await db.flush()

        now = utc_now()
        consent = BankConsent(
            company_id=company_id,
            provider=OpenBankingProviderCode.ZTL.value,
            external_consent_id=f"ext-consent-p4-{company_id}",
            bic="DNBANOKK",
            bank_name="DNB Bank ASA",
            bank_account_id=ba.id,
            status=BankConsentStatus.AKTIV.value,
            expires_at=now + timedelta(days=90),
        )
        db.add(consent)
        await db.flush()

        acct = BankConnectedAccount(
            company_id=company_id,
            consent_id=consent.id,
            company_bank_account_id=ba.id,
            provider=OpenBankingProviderCode.ZTL.value,
            external_account_id=f"ext-acct-p4-{company_id}",
            name="Hemmelig Driftskonto DNB",
            bic="DNBANOKK",
            bban="12345678903",
            currency="NOK",
            booked_balance=Decimal("88000.00"),
            available_balance=Decimal("88000.00"),
            balance_currency="NOK",
            balance_fetched_at=now,
            last_synced_at=now,
        )
        db.add(acct)
        await db.flush()

        stmt_file = BankStatementFile(
            company_id=company_id,
            filename="ztl-p4.json",
            content_type="application/json",
            byte_size=2,
            sha256="b" * 64,
            storage_key=f"test/ztl-p4-{company_id}-{now.timestamp()}.json",
            camt_version="ztl-v2",
        )
        db.add(stmt_file)
        await db.flush()

        stmt = BankStatement(
            company_id=company_id,
            file_id=stmt_file.id,
            bank_account_id=ba.id,
            statement_ref=f"ztl-stmt-p4-{company_id}",
            from_date=date(THIS_YEAR, 3, 1),
            to_date=date(THIS_YEAR, 3, 15),
            opening_balance=Decimal("10000.00"),
            closing_balance=Decimal("88000.00"),
            lines_new=1,
            lines_known=0,
        )
        db.add(stmt)
        await db.flush()

        line = BankStatementLine(
            company_id=company_id,
            statement_id=stmt.id,
            bank_account_id=ba.id,
            dedup_key=f"ztl-p4-dedup-{company_id}-1",
            booking_date=date(THIS_YEAR, 3, 10),
            value_date=date(THIS_YEAR, 3, 10),
            direction=CashFlowDirection.INN,
            amount=Decimal("78000.00"),
            counterparty_name="Hemmelig Bankkunde AS",
            remittance="Konfidensiell PSD2-overforing",
            bank_reference="ztl-p4-ref-1",
        )
        db.add(line)

        mail = IncomingMailDocument(
            company_id=company_id,
            status=MailDocumentStatus.NY,
            source_kind="epost",
            message_id=f"<p4-{company_id}@konfidensielt.no>",
            attachment_index=0,
            sender_email="advokat@konfidensielt.no",
            envelope_from="advokat@konfidensielt.no",
            recipient_address="bilag@myntos.no",
            subject="Konfidensiell forliksavtale",
            filename="forlik.pdf",
            content_type="application/pdf",
            byte_size=128,
            sha256="c" * 64,
            storage_key=f"test/mail-p4-{company_id}.pdf",
            received_at=now,
        )
        db.add(mail)
        await db.flush()
        return {
            "consent_id": consent.id,
            "account_id": acct.id,
            "line_id": line.id,
            "mail_id": mail.id,
        }

    return _run_db(client, _seed)


# --- 1. Unapproved agent keys must not leak PSD2 / Mottatt mail via target ---


def test_unapproved_agent_key_cannot_exfiltrate_psd2_or_mottak_mail_via_approval_target(
    client: TestClient,
) -> None:
    """Held PSD2 & Mottatt-mail approvals must redact ``target`` from unapproved keys."""
    books = _books(client)
    cid = int(books["id"])
    ids = _seed_psd2_and_mail(client, company_id=cid)

    # Read-only key with BOTH psd2_read_allowed=False and mottak_mail_read_allowed=False.
    read_hdr = agent_header(client, cid, scopes=("read",))

    # 1a. Mottatt email read holds with 202.
    held_mail = client.get(
        f"/api/v1/companies/{cid}/mottak/epost/{ids['mail_id']}",
        headers=read_hdr,
    )
    assert held_mail.status_code == 202, held_mail.text
    mail_approval_id = int(held_mail.json()["approval_id"])

    # Agent key polling GET /godkjenninger/{id} and GET /godkjenninger MUST NOT see email details.
    agent_mail_card = client.get(
        f"/api/v1/companies/{cid}/godkjenninger/{mail_approval_id}",
        headers=read_hdr,
    )
    assert agent_mail_card.status_code == 200, agent_mail_card.text
    assert agent_mail_card.json()["target"] == []

    agent_list = client.get(f"/api/v1/companies/{cid}/godkjenninger", headers=read_hdr)
    assert agent_list.status_code == 200
    listed_mail = next(item for item in agent_list.json() if item["id"] == mail_approval_id)
    assert listed_mail["target"] == []

    # Human reviewer on /godkjenning/ MUST still see the full email target.
    human_mail_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{mail_approval_id}")
    assert human_mail_card.status_code == 200
    assert any(
        "Konfidensiell forliksavtale" in line and "advokat@konfidensielt.no" in line
        for line in human_mail_card.json()["target"]
    ), human_mail_card.json()["target"]

    # 1b. Direct PSD2 consent & connected-account reads hold with 202.
    held_consent = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke/{ids['consent_id']}?oppdater=false",
        headers=read_hdr,
    )
    assert held_consent.status_code == 202, held_consent.text
    consent_approval_id = int(held_consent.json()["approval_id"])

    held_acct = client.get(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/{ids['account_id']}/saldo",
        headers=read_hdr,
    )
    assert held_acct.status_code == 202, held_acct.text
    acct_approval_id = int(held_acct.json()["approval_id"])

    for aid in (consent_approval_id, acct_approval_id):
        agent_card = client.get(
            f"/api/v1/companies/{cid}/godkjenninger/{aid}",
            headers=read_hdr,
        )
        assert agent_card.status_code == 200
        assert agent_card.json()["target"] == []

    human_consent_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{consent_approval_id}")
    assert any("DNB" in line for line in human_consent_card.json()["target"])
    human_acct_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{acct_approval_id}")
    assert any("Hemmelig Driftskonto DNB" in line for line in human_acct_card.json()["target"])

    # 1c. Dynamic PSD2 route held WHILE psd2_read_allowed=True (is_psd2=False on row),
    # then PSD2 access is revoked before the agent polls GET /godkjenninger/{id}.
    key_id, post_ask_hdr = _issue_agent_with_id(
        client, cid, scopes=("read", "write"), approval_scopes=("post",)
    )
    enable = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
        json={"allowed": True},
    )
    assert enable.status_code == 200, enable.text

    held_smart = client.post(
        f"/api/v1/companies/{cid}/bank/smartforslag/bokfor",
        headers=post_ask_hdr,
        json={"line_ids": [ids["line_id"]]},
    )
    assert held_smart.status_code == 202, held_smart.text
    smart_approval_id = int(held_smart.json()["approval_id"])

    # Revoke ongoing PSD2 access on the key.
    disable = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
        json={"allowed": False},
    )
    assert disable.status_code == 200, disable.text

    # Agent key MUST NOT see PSD2 counterparty in target after revocation.
    agent_smart_card = client.get(
        f"/api/v1/companies/{cid}/godkjenninger/{smart_approval_id}",
        headers=post_ask_hdr,
    )
    assert agent_smart_card.status_code == 200
    assert agent_smart_card.json()["target"] == []

    # Human reviewer MUST still see the bank line target.
    human_smart_card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{smart_approval_id}")
    assert any("Hemmelig Bankkunde AS" in line for line in human_smart_card.json()["target"])

    # 1d. Non-sensitive approval still shows target to the agent key as before.
    voucher = _pay(client, cid, agent_header(client, cid)).json()
    held_rev = client.post(
        f"/api/v1/companies/{cid}/cashflow/{voucher['id']}/reversal",
        headers=post_ask_hdr,
    )
    assert held_rev.status_code == 202, held_rev.text
    agent_rev_card = client.get(
        f"/api/v1/companies/{cid}/godkjenninger/{held_rev.json()['approval_id']}",
        headers=post_ask_hdr,
    )
    assert agent_rev_card.status_code == 200
    assert any(voucher["voucher_no"] in line for line in agent_rev_card.json()["target"])


# --- 2. approvals.hold rejects oversized path / query / content_type (413) ---


def test_hold_rejects_oversized_query_path_and_content_type_with_413(
    client: TestClient,
) -> None:
    """Oversized request metadata must fail cleanly with 413 instead of truncating/500 on PG."""
    books = _books(client)
    cid = int(books["id"])
    ask_hdr = agent_header(client, cid, scopes=("read",), approval_scopes=("write", "post"))

    # 2a. Oversized query string (> 2048 chars).
    long_query = "x=" + ("a" * (approvals._MAX_QUERY_LENGTH + 10))
    resp_q = client.post(
        f"/api/v1/companies/{cid}/cashflow?{long_query}",
        headers=ask_hdr,
        json={
            "direction": "ut",
            "occurred_on": f"{THIS_YEAR}-03-14",
            "type_code": "kontor",
            "gross_amount": "100.00",
            "description": "Test",
        },
    )
    assert resp_q.status_code == 413, resp_q.text
    assert resp_q.json()["code"] == "approval_too_large"

    # 2b. Oversized Content-Type header (> 255 chars).
    long_ct = "application/json; padding=" + ("z" * (approvals._MAX_CONTENT_TYPE_LENGTH + 10))
    resp_ct = client.post(
        f"/api/v1/companies/{cid}/cashflow",
        headers={**ask_hdr, "Content-Type": long_ct},
        content=b'{"direction":"ut","occurred_on":"2026-03-14","type_code":"kontor","gross_amount":"100.00","description":"Test"}',
    )
    assert resp_ct.status_code == 413, resp_ct.text
    assert resp_ct.json()["code"] == "approval_too_large"

    # 2c. Oversized path (> 512 chars) via string path param on a held route.
    long_segment = "a" * (approvals._MAX_PATH_LENGTH + 10)
    resp_path = client.post(
        f"/api/v1/companies/{cid}/skattemelding/{PRIOR_YEAR}/validering-jobb/{long_segment}/oppdater",
        headers=ask_hdr,
    )
    assert resp_path.status_code == 413, resp_path.text
    assert resp_path.json()["code"] == "approval_too_large"

    # Confirm zero approval rows were persisted for any of the three rejected calls.
    listed = client.get(f"/api/v1/companies/{cid}/godkjenninger")
    assert listed.status_code == 200
    assert listed.json() == []


# --- 3. settle_filings uses atomic conditional UPDATE ------------------------


def test_settle_filings_does_not_overwrite_concurrent_decline(
    client: TestClient,
    database_url: str,
) -> None:
    """A concurrent ``DECLINED`` transition must not be overwritten back to ``DONE``."""
    books = _books(client)
    cid = int(books["id"])
    _asking(client, cid)

    async def _seed_and_load(db: AsyncSession) -> tuple[int, int]:
        key = await db.scalar(select(AgentKey).where(AgentKey.company_id == cid).limit(1))
        assert key is not None
        now = utc_now()
        approval = AgentApproval(
            company_id=cid,
            key_id=key.id,
            kind=AgentApprovalKind.FILING,
            status=AgentApprovalStatus.PENDING,
            scope="",
            label=f"at du sender skattemeldingen for {PRIOR_YEAR}",
            method="",
            path="",
            query="",
            filing_type=FilingType.SKATTEMELDING.value,
            filing_year=PRIOR_YEAR,
            created_at=now,
            expires_at=now + timedelta(days=14),
            files=[],
        )
        filing = SkattemeldingFiling(
            company_id=cid,
            year=PRIOR_YEAR,
            status=SkattemeldingStatus.SENDT.value,
            melding_id="MELD-P4-RACE",
            partsnummer="910000004",
            request_xml="<xml/>",
            content_hash="d" * 64,
            answers="{}",
            has_auditor=False,
            aarsresultat=Decimal("0.00"),
            skattemessig_resultat=Decimal("0.00"),
            findings="[]",
            validation_status="ok",
            validation_xml="<ok/>",
            validated_at=now,
            submitted_at=now,
            submitted_by_user_id=key.user_id,
            created_by_user_id=key.user_id,
        )
        db.add_all([approval, filing])
        await db.flush()
        return approval.id, filing.id

    approval_id, _ = _run_db(client, _seed_and_load)

    async def _race_settle_against_decline() -> tuple[str, str | None, bool]:
        factory = _sessions(client)
        async with factory() as db:
            loaded = await approvals.get_approval(db, company_id=cid, approval_id=approval_id)
            assert loaded.status is AgentApprovalStatus.PENDING

            # Simulate a concurrent human decline committing in another connection.
            engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
            try:
                with engine.begin() as conn:
                    conn.execute(
                        sa.text(
                            "UPDATE agent_approval "
                            "SET status = 'declined', decision_note = 'Avvist samtidig' "
                            "WHERE id = :id"
                        ),
                        {"id": approval_id},
                    )
            finally:
                engine.dispose()

            await settle_filings(db, [loaded])
            await db.flush()
            await db.commit()
            return loaded.status.value, loaded.decision_note, db.is_modified(loaded)

    final_status, note, is_dirty = asyncio.run(_race_settle_against_decline())
    assert final_status == "declined"
    assert note == "Avvist samtidig"
    assert is_dirty is False

    # Re-read from DB to ensure DECLINED survived commit.
    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}")
    assert card.status_code == 200
    assert card.json()["status"] == "declined"
    assert card.json()["decision_note"] == "Avvist samtidig"


def test_settle_filings_marks_pending_done_cleanly_without_dirtying_orm(
    client: TestClient,
) -> None:
    """Normal pending filing approval settles to ``DONE`` and leaves the ORM row clean."""
    books = _books(client)
    cid = int(books["id"])
    _asking(client, cid)

    async def _seed_and_settle(db: AsyncSession) -> tuple[str, str | None, bool]:
        key = await db.scalar(select(AgentKey).where(AgentKey.company_id == cid).limit(1))
        assert key is not None
        now = utc_now()
        approval = AgentApproval(
            company_id=cid,
            key_id=key.id,
            kind=AgentApprovalKind.FILING,
            status=AgentApprovalStatus.PENDING,
            scope="",
            label=f"at du sender skattemeldingen for {PRIOR_YEAR}",
            method="",
            path="",
            query="",
            filing_type=FilingType.SKATTEMELDING.value,
            filing_year=PRIOR_YEAR,
            created_at=now,
            expires_at=now + timedelta(days=14),
            files=[],
        )
        filing = SkattemeldingFiling(
            company_id=cid,
            year=PRIOR_YEAR,
            status=SkattemeldingStatus.SENDT.value,
            melding_id="MELD-P4-CLEAN",
            partsnummer="910000004",
            request_xml="<xml/>",
            content_hash="e" * 64,
            answers="{}",
            has_auditor=False,
            aarsresultat=Decimal("0.00"),
            skattemessig_resultat=Decimal("0.00"),
            findings="[]",
            validation_status="ok",
            validation_xml="<ok/>",
            validated_at=now,
            submitted_at=now,
            submitted_by_user_id=key.user_id,
            created_by_user_id=key.user_id,
        )
        db.add_all([approval, filing])
        await db.flush()
        loaded = await approvals.get_approval(db, company_id=cid, approval_id=approval.id)
        await settle_filings(db, [loaded])
        dirty_after = db.is_modified(loaded)
        await db.flush()
        return loaded.status.value, loaded.result, dirty_after

    status_val, result_val, dirty_after = _run_db(client, _seed_and_settle)
    assert status_val == "done"
    assert result_val is not None and "filing_id" in result_val
    assert dirty_after is False


# --- 4. SalesDocument fingerprint covers project_id and dimension_value_ids --


def test_sales_document_fingerprint_detects_project_and_dimension_edits(
    client: TestClient,
) -> None:
    """Post-hold ``PATCH /faktura/{id}`` edits to ``project_id`` or ``dimension_value_ids``
    must trigger 409 ``approval_target_changed`` before ``POST /faktura/{id}/utsted``."""
    books = _books(client)
    cid = int(books["id"])

    # Create a customer, a project, and a department dimension value.
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde Dimensjon AS", "orgnr": "987654325"},
    )
    assert party.status_code == 201, party.text
    party_id = int(party.json()["id"])

    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"code": "P-404", "name": "Prosjekt Fire", "party_id": party_id},
    )
    assert proj.status_code == 201, proj.text
    project_id = int(proj.json()["id"])

    dim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVD", "description": "Avdeling"},
    )
    assert dim.status_code == 201, dim.text
    avd_dim = next(item for item in dim.json() if item["code"] == "AVD")
    dim_val = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{avd_dim['id']}/verdier",
        json={"value": "NORD", "description": "Nord"},
    )
    assert dim_val.status_code == 201, dim_val.text
    avd_after = next(item for item in dim_val.json() if item["code"] == "AVD")
    dim_value_id = int(next(v["id"] for v in avd_after["values"] if v["value"] == "NORD"))

    # Agent key with direct ``write`` and ask-first ``post`` (exact TOCTOU attacker model).
    hdr = agent_header(client, cid, scopes=("read", "write"), approval_scopes=("post",))

    def _make_draft() -> int:
        res = client.post(
            f"/api/v1/companies/{cid}/faktura",
            headers=hdr,
            json={
                "party_id": party_id,
                "buyer_is_business": True,
                "delivery_date": f"{THIS_YEAR}-03-14",
                "due_date": f"{THIS_YEAR}-03-28",
                "lines": [
                    {
                        "description": "Konsulentbistand",
                        "quantity": "1",
                        "unit_price": "10000.00",
                        "tax_code": "3",
                    }
                ],
            },
        )
        assert res.status_code == 201, res.text
        return int(res.json()["id"])

    # 4a. Hold utsted, then mutate project_id via direct write PATCH.
    draft_a = _make_draft()
    held_a = client.post(f"/api/v1/companies/{cid}/faktura/{draft_a}/utsted", headers=hdr)
    assert held_a.status_code == 202, held_a.text
    approval_a = int(held_a.json()["approval_id"])

    patched_a = client.patch(
        f"/api/v1/companies/{cid}/faktura/{draft_a}",
        headers=hdr,
        json={"project_id": project_id},
    )
    assert patched_a.status_code == 200, patched_a.text

    approved_a = _approve(client, cid, approval_a)
    assert approved_a.status_code == 409, approved_a.text
    assert approved_a.json()["code"] == "approval_target_changed"

    # 4b. Hold utsted, then mutate dimension_value_ids via direct write PATCH.
    draft_b = _make_draft()
    held_b = client.post(f"/api/v1/companies/{cid}/faktura/{draft_b}/utsted", headers=hdr)
    assert held_b.status_code == 202, held_b.text
    approval_b = int(held_b.json()["approval_id"])

    patched_b = client.patch(
        f"/api/v1/companies/{cid}/faktura/{draft_b}",
        headers=hdr,
        json={"dimension_value_ids": [dim_value_id]},
    )
    assert patched_b.status_code == 200, patched_b.text

    approved_b = _approve(client, cid, approval_b)
    assert approved_b.status_code == 409, approved_b.text
    assert approved_b.json()["code"] == "approval_target_changed"
