"""Regression tests for Pass 2 audit of ``be-bank-payments-pain``.

Covers:
1. PostgreSQL ``int32`` overflow bounds across payment batch routes, domain services,
   and request schemas (clean 404/422/empty-list instead of PG INT4 DataError 500),
   plus control-character rejection on Open Banking consent initiation strings.
2. Channel-switch ``pain.001`` export hardening: refuses PSD2-only ``DELVIS_BETALT``
   batches that already contain settled ``BETALT`` items even with
   ``confirm_channel_switch=True``, and re-checks reversed/settled supplier bills and
   reversed payroll runs on first-time channel-switch export.
3. ``pain.002`` status hardening: refuses PSD2-only (never-exported) batches, refuses
   uncorrelated group-level-only reports lacking ``OrgnlMsgId``, prevents stale
   ``ACCP`` replays from clobbering ``DELVIS_BETALT`` ``pain002_status`` / reason,
   caps XML block/transaction counts against DoS, and sanitizes ``AddtlInf``.
4. Canonical ``User -> Company`` locking, closed-company enforcement, and live
   session/membership/2FA/agent-key re-verification on payment-batch mutations.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.deps import CompanyContext
from myntos.api.v1.bank_payments_helpers import lock_and_verify_payment_actor
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.core.clock import utc_now
from myntos.domain.bank import pain001, pain001_guards, pain001_xml
from myntos.domain.bank.errors import (
    InvalidPain002Error,
    PaymentBatchNotFoundError,
    PaymentBatchStateError,
)
from myntos.domain.bank.payment_models import (
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchKind,
    PaymentBatchStatus,
    PaymentItemKind,
    PaymentItemStatus,
)
from myntos.domain.identity.access import Permission
from myntos.domain.identity.errors import (
    AgentAccessDisabledError,
    AgentKeyStoppedError,
    PermissionDeniedError,
    TwoFactorRequiredError,
)
from myntos.domain.identity.models import (
    AgentKey,
    CompanyMembership,
    OrganizationRole,
    User,
    UserSession,
)
from myntos.domain.ledger.errors import BankAccountNotFoundError, CompanyNotFoundError
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.leverandor.errors import SupplierInvoiceNotFoundError
from myntos.domain.lonn.errors import PayrollRunNotFoundError
from myntos.domain.lonn.models import PayrollRun, PayrollRunStatus
from tests.conftest import register, write
from tests.test_bank_api import YEAR
from tests.test_bank_payments import (
    CREDITOR_ACCOUNT_A,
    ORGNR_A,
    _build_pain002,
    _create_company,
)

OVER_INT32 = pain001_guards.MAX_PG_INT32 + 1


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


# --- 1. PG int32 bounds & NUL/control-byte validation -------------------------------


def test_payment_batch_endpoints_reject_int32_overflow_cleanly(client: TestClient) -> None:
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="Int32 Guard AS",
        session=register(client, "int32-guard@example.no"),
    )
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]

    # Path batch_id > int32 -> 404 payment_batch_not_found across all 5 routes.
    assert (
        client.get(f"/api/v1/companies/{cid}/betalinger/remittering/{OVER_INT32}").status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/remittering/{OVER_INT32}/godkjenn",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/remittering/{OVER_INT32}/eksporter-pain001",
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/betalinger/remittering/{OVER_INT32}/pain001.xml"
        ).status_code
        == 404
    )
    p002 = _build_pain002(original_msg_id="MYNTOS-20260401-ABCD", group_status="ACSC")
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/remittering/{OVER_INT32}/pain002",
            files={"file": ("p002.xml", p002, "application/xml")},
        ).status_code
        == 404
    )

    # Huge offset -> 200 empty list (never overflows PG BIGINT OFFSET).
    huge_offset = client.get(f"/api/v1/companies/{cid}/betalinger/remittering?offset={10**22}")
    assert huge_offset.status_code == 200
    assert huge_offset.json() == []

    # Oversized IDs in create batch / split voucher / consent schemas -> 422.
    bad_source = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": OVER_INT32,
            "execution_date": f"{YEAR}-04-10",
            "supplier_invoice_ids": [1],
        },
    )
    assert bad_source.status_code == 422

    bad_supp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{YEAR}-04-10",
            "supplier_invoice_ids": [OVER_INT32],
        },
    )
    assert bad_supp.status_code == 422

    bad_payroll = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{YEAR}-04-10",
            "payroll_run_id": OVER_INT32,
        },
    )
    assert bad_payroll.status_code == 422

    bad_split = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/splitt-bilag",
        json={"voucher_id": OVER_INT32, "line_ids": [1, 2]},
    )
    assert bad_split.status_code == 422

    bad_consent_acct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke",
        json={
            "bank_account_id": OVER_INT32,
            "redirect_uri": "https://myntos.no/bank/callback",
        },
    )
    assert bad_consent_acct.status_code == 422

    # NUL/control characters in consent strings -> 422 before touching PG.
    bad_consent_nul = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke",
        json={
            "redirect_uri": "https://myntos.no/bank/callback",
            "bank_branch": "OSLO\x00BRANCH",
        },
    )
    assert bad_consent_nul.status_code == 422

    # Direct domain-service int32 guards also raise typed NotFound errors.
    async def _check_domain() -> None:
        async with _sessions(client)() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            with pytest.raises(BankAccountNotFoundError):
                await pain001.create_payment_batch(
                    db,
                    company=comp,
                    source_bank_account_id=OVER_INT32,
                    execution_date=date(YEAR, 4, 10),
                    created_by_user_id=None,
                    supplier_invoice_ids=[1],
                )
            with pytest.raises(SupplierInvoiceNotFoundError):
                await pain001.create_payment_batch(
                    db,
                    company=comp,
                    source_bank_account_id=source_acct_id,
                    execution_date=date(YEAR, 4, 10),
                    created_by_user_id=None,
                    supplier_invoice_ids=[OVER_INT32],
                )
            with pytest.raises(PayrollRunNotFoundError):
                await pain001.create_payment_batch(
                    db,
                    company=comp,
                    source_bank_account_id=source_acct_id,
                    execution_date=date(YEAR, 4, 10),
                    created_by_user_id=None,
                    payroll_run_id=OVER_INT32,
                )
            with pytest.raises(PaymentBatchNotFoundError):
                await pain001.get_payment_batch(db, company=comp, batch_id=OVER_INT32)
            assert await pain001.list_payment_batches(db, company=comp, offset=OVER_INT32) == []

    asyncio.run(_check_domain())


# --- 2. Channel-switch pain.001 export hardening ------------------------------------


def test_channel_switch_export_refuses_partial_psd2_paid_and_reversed_payroll(
    client: TestClient,
) -> None:
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="Channel Switch Guard AS",
        session=register(client, "cs-guard@example.no"),
    )
    cid = company["id"]

    async def _run() -> None:
        async with _sessions(client)() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            ba = await db.scalar(
                select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid).limit(1)
            )
            assert ba is not None

            # Case A: PSD2-only DELVIS_BETALT batch with one item already BETALT ->
            # exporting a full pain.001 would double-pay the settled item, so refuse
            # even when confirm_channel_switch=True.
            partial_psd2 = PaymentBatch(
                company_id=cid,
                source_bank_account_id=ba.id,
                batch_reference="MYNTOS-20260410-PARTPSD2",
                batch_kind=PaymentBatchKind.SKATT_MVA.value,
                execution_date=date(YEAR, 4, 10),
                currency="NOK",
                status=PaymentBatchStatus.DELVIS_BETALT.value,
                require_two_person_approval=False,
                total_amount=pain001_xml.validate_payment_amount(Decimal("1500.00")),
                item_count=2,
            )
            partial_psd2.items = [
                PaymentBatchItem(
                    company_id=cid,
                    end_to_end_id="MAN-0001",
                    item_kind=PaymentItemKind.MVA.value,
                    creditor_name="Skatteetaten",
                    creditor_account=pain001.SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT,
                    creditor_country="NO",
                    amount=Decimal("1000.00"),
                    currency="NOK",
                    status=PaymentItemStatus.BETALT.value,
                ),
                PaymentBatchItem(
                    company_id=cid,
                    end_to_end_id="MAN-0002",
                    item_kind=PaymentItemKind.MANUELL.value,
                    creditor_name="Leverandør AS",
                    creditor_account=CREDITOR_ACCOUNT_A,
                    creditor_country="NO",
                    amount=Decimal("500.00"),
                    currency="NOK",
                    status=PaymentItemStatus.VENTER.value,
                ),
            ]
            db.add(partial_psd2)

            # Case B: PSD2-only SENDT batch whose linked PayrollRun was reversed ->
            # first-time channel-switch export MUST still run lock_and_check_export_conflicts
            # and refuse exporting the reversed payroll run.
            rev_run = PayrollRun(
                company_id=cid,
                year=YEAR,
                month=4,
                period=f"{YEAR}-04",
                payday=date(YEAR, 4, 25),
                status=PayrollRunStatus.REVERSERT.value,
                total_gross=Decimal("10000.00"),
                total_forskuddstrekk=Decimal("3000.00"),
                total_net=Decimal("7000.00"),
            )
            db.add(rev_run)
            await db.flush()

            sent_psd2_rev = PaymentBatch(
                company_id=cid,
                source_bank_account_id=ba.id,
                batch_reference="MYNTOS-20260425-SENDREV",
                batch_kind=PaymentBatchKind.LONN.value,
                execution_date=date(YEAR, 4, 25),
                currency="NOK",
                status=PaymentBatchStatus.SENDT.value,
                require_two_person_approval=False,
                total_amount=Decimal("3000.00"),
                item_count=1,
                approved_at=utc_now(),
            )
            sent_psd2_rev.items = [
                PaymentBatchItem(
                    company_id=cid,
                    end_to_end_id="SKATT-2026-04-0001",
                    item_kind=PaymentItemKind.FORSKUDDSTREKK.value,
                    creditor_name="Skatteetaten",
                    creditor_account=pain001.SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT,
                    creditor_country="NO",
                    amount=Decimal("3000.00"),
                    currency="NOK",
                    payroll_run_id=rev_run.id,
                    status=PaymentItemStatus.VENTER.value,
                )
            ]
            db.add(sent_psd2_rev)
            await db.commit()

            with pytest.raises(PaymentBatchStateError, match="allerede betalt via PSD2"):
                await pain001.export_payment_batch_pain001(
                    db,
                    company=comp,
                    batch_id=partial_psd2.id,
                    user_id=None,
                    mark_exported=True,
                    confirm_channel_switch=True,
                )

            with pytest.raises(PaymentBatchStateError, match="reversert"):
                await pain001.export_payment_batch_pain001(
                    db,
                    company=comp,
                    batch_id=sent_psd2_rev.id,
                    user_id=None,
                    mark_exported=True,
                    confirm_channel_switch=True,
                )

            # Case C: Uploading pain.002 to a PSD2-only SENDT batch (never exported
            # as pain.001) is strictly refused with 409 payment_batch_state.
            p002 = _build_pain002(
                original_msg_id=sent_psd2_rev.batch_reference,
                group_status="RJCT",
            )
            with pytest.raises(PaymentBatchStateError, match="godkjent og eksportert"):
                await pain001.apply_pain002_status_report(
                    db, company=comp, batch_id=sent_psd2_rev.id, content=p002
                )

    asyncio.run(_run())


# --- 3. pain.002 correlation, replay preservation, DoS cap & AddtlInf cleanup --------


def test_pain002_rejects_uncorrelated_group_only_and_preserves_partial_on_stale_replay(
    client: TestClient,
) -> None:
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="Pain002 Hardening AS",
        session=register(client, "p002-hard@example.no"),
    )
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{YEAR}-04-15",
            "require_two_person_approval": False,
            "manual_items": [
                {
                    "item_kind": "manuell",
                    "creditor_name": "Leverandør 1 AS",
                    "creditor_account": CREDITOR_ACCOUNT_A,
                    "amount": "1000.00",
                },
                {
                    "item_kind": "mva",
                    "creditor_name": "Skatteetaten",
                    "creditor_account": pain001.SKATTEETATEN_FORSKUDDSTREKK_ACCOUNT,
                    "amount": "2000.00",
                },
            ],
        },
    )
    assert created.status_code == 201, created.text
    batch = created.json()
    batch_id = batch["id"]
    e2e_1 = batch["items"][0]["end_to_end_id"]
    e2e_2 = batch["items"][1]["end_to_end_id"]

    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/godkjenn",
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/eksporter-pain001",
        ).status_code
        == 200
    )

    # 1. Group-only RJCT report with NO OrgnlMsgId and NO TxInfAndSts -> 422!
    uncorrelated = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.002.001.03">'
        b"<CstmrPmtStsRpt>"
        b"<OrgnlGrpInfAndSts><GrpSts>RJCT</GrpSts></OrgnlGrpInfAndSts>"
        b"</CstmrPmtStsRpt></Document>"
    )
    uncorr_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain002",
        files={"file": ("uncorr.xml", uncorrelated, "application/xml")},
    )
    assert uncorr_resp.status_code == 422, uncorr_resp.text
    assert uncorr_resp.json()["code"] == "invalid_pain002"
    still = client.get(f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}").json()
    assert still["status"] == "eksportert"

    # 2. Partial settlement: item 1 BETALT (ACSC), item 2 AKSEPTERT (ACCP), PART + reason.
    part_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.002.001.03">'
        b"<CstmrPmtStsRpt>"
        b"<OrgnlGrpInfAndSts>"
        + f"<OrgnlMsgId>{batch['batch_reference']}</OrgnlMsgId>".encode()
        + b"<GrpSts>PART</GrpSts>"
        b"<StsRsnInf><Rsn><Cd>AM04</Cd></Rsn>"
        b"<AddtlInf>Delvis\r\nbehandling\x7f</AddtlInf></StsRsnInf>"
        b"</OrgnlGrpInfAndSts>"
        b"<OrgnlPmtInfAndSts>"
        b"<TxInfAndSts>"
        + f"<OrgnlEndToEndId>{e2e_1}</OrgnlEndToEndId><TxSts>ACSC</TxSts>".encode()
        + b"</TxInfAndSts>"
        b"<TxInfAndSts>"
        + f"<OrgnlEndToEndId>{e2e_2}</OrgnlEndToEndId><TxSts>ACCP</TxSts>".encode()
        + b"</TxInfAndSts>"
        b"</OrgnlPmtInfAndSts></CstmrPmtStsRpt></Document>"
    )
    part_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain002",
        files={"file": ("part.xml", part_xml, "application/xml")},
    )
    assert part_resp.status_code == 200, part_resp.text
    assert part_resp.json()["status"] == "delvis_betalt"
    assert part_resp.json()["pain002_status"] == "PART"
    assert part_resp.json()["pain002_reason"] == "AM04: Delvis behandling"

    # 3. Stale ACCP replay must NOT overwrite PART status or wipe pain002_reason.
    stale_accp = _build_pain002(
        original_msg_id=batch["batch_reference"],
        group_status="ACCP",
        tx_statuses=[(e2e_1, "ACCP", None, None), (e2e_2, "ACCP", None, None)],
    )
    after_stale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering/{batch_id}/pain002",
        files={"file": ("stale.xml", stale_accp, "application/xml")},
    )
    assert after_stale.status_code == 200, after_stale.text
    assert after_stale.json()["status"] == "delvis_betalt"
    assert after_stale.json()["pain002_status"] == "PART"
    assert after_stale.json()["pain002_reason"] == "AM04: Delvis behandling"


def test_parse_pain002_enforces_block_count_cap() -> None:
    blocks = b"<OrgnlPmtInfAndSts><PmtInfSts>ACCP</PmtInfSts></OrgnlPmtInfAndSts>" * (
        pain001_xml.MAX_PAIN002_BLOCKS + 1
    )
    xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.002.001.03">'
        b"<CstmrPmtStsRpt>"
        b"<OrgnlGrpInfAndSts><OrgnlMsgId>BATCH-DOS</OrgnlMsgId></OrgnlGrpInfAndSts>"
        + blocks
        + b"</CstmrPmtStsRpt></Document>"
    )
    with pytest.raises(InvalidPain002Error, match="for stor"):
        pain001_xml.parse_pain002(xml)


# --- 4. Closed-company & live-auth guards under canonical User -> Company lock -------


def test_payment_batch_mutations_refuse_closed_company_and_stale_actor(
    client: TestClient,
) -> None:
    owner_session = register(client, "lock-actor@example.no")
    company, _ = _create_company(
        client,
        orgnr=ORGNR_A,
        name="Lock Guard AS",
        session=owner_session,
    )
    cid = company["id"]
    source_acct_id = company["bank_accounts"][0]["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/remittering",
        json={
            "source_bank_account_id": source_acct_id,
            "execution_date": f"{YEAR}-04-20",
            "require_two_person_approval": False,
            "manual_items": [
                {
                    "item_kind": "manuell",
                    "creditor_name": "Leverandør AS",
                    "creditor_account": CREDITOR_ACCOUNT_A,
                    "amount": "500.00",
                }
            ],
        },
    )
    assert created.status_code == 201
    batch_id = created.json()["id"]

    async def _verify_guards() -> None:
        async with _sessions(client)() as db:
            comp = await db.get(Company, cid)
            user = await db.get(User, owner_session["user"]["id"])
            assert comp is not None and user is not None
            membership = await db.scalar(
                select(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == user.id,
                )
            )
            live_sess = await db.scalar(
                select(UserSession).where(UserSession.user_id == user.id).limit(1)
            )
            assert membership is not None and live_sess is not None
            ctx = CompanyContext(company=comp, membership=membership, session=live_sess)

            # 1. Revoked session -> 401 before any payment mutation runs.
            live_sess.revoked_at = utc_now()
            await db.flush()
            with pytest.raises(HTTPException) as exc_info:
                await lock_and_verify_payment_actor(
                    db, context=ctx, user=user, permission=Permission.ORGANIZATION_MANAGE
                )
            assert exc_info.value.status_code == 401
            live_sess.revoked_at = None
            await db.flush()

            # 2. Demoted membership -> 403 PermissionDeniedError.
            membership.role = OrganizationRole.VIEWER
            await db.flush()
            with pytest.raises(PermissionDeniedError):
                await lock_and_verify_payment_actor(
                    db, context=ctx, user=user, permission=Permission.ORGANIZATION_MANAGE
                )
            membership.role = OrganizationRole.OWNER
            await db.flush()

            # 3. Newly enabled mandatory 2FA -> TwoFactorRequiredError.
            policy = CompanySecurityPolicy(
                company_id=cid,
                require_2fa_all=True,
            )
            db.add(policy)
            await db.flush()
            with pytest.raises(TwoFactorRequiredError):
                await lock_and_verify_payment_actor(
                    db, context=ctx, user=user, permission=Permission.ORGANIZATION_MANAGE
                )
            await db.delete(policy)
            await db.flush()

            # 4. Disabled company agent access -> AgentAccessDisabledError;
            #    enabled access with revoked agent key -> AgentKeyStoppedError.
            now = utc_now()
            revoked_key = AgentKey(
                company_id=cid,
                user_id=user.id,
                name="Revoked Test Key",
                scopes="read write",
                connection_key_hash="a" * 64,
                connection_key_expires_at=now + timedelta(days=1),
                created_at=now,
                expires_at=now + timedelta(days=30),
                revoked_at=now,
            )
            db.add(revoked_key)
            await db.flush()
            key_ctx = CompanyContext(
                company=comp, membership=membership, agent_key=revoked_key, session=None
            )
            with pytest.raises(AgentAccessDisabledError):
                await lock_and_verify_payment_actor(
                    db, context=key_ctx, user=user, permission=Permission.LEDGER_WRITE
                )
            comp.agent_access_enabled = True
            await db.flush()
            with pytest.raises(AgentKeyStoppedError):
                await lock_and_verify_payment_actor(
                    db, context=key_ctx, user=user, permission=Permission.LEDGER_WRITE
                )

            # 5. Closed company -> CompanyNotFoundError across lock helper & domain services.
            comp.closed_at = utc_now()
            await db.flush()
            with pytest.raises(CompanyNotFoundError):
                await lock_and_verify_payment_actor(
                    db, context=ctx, user=user, permission=Permission.ORGANIZATION_MANAGE
                )
            with pytest.raises(CompanyNotFoundError):
                await pain001.approve_payment_batch(
                    db, company=comp, batch_id=batch_id, approver_user_id=user.id
                )
            with pytest.raises(CompanyNotFoundError):
                await pain001.export_payment_batch_pain001(
                    db, company=comp, batch_id=batch_id, user_id=user.id, mark_exported=True
                )
            with pytest.raises(CompanyNotFoundError):
                await pain001.apply_pain002_status_report(
                    db,
                    company=comp,
                    batch_id=batch_id,
                    content=_build_pain002(original_msg_id="ANY", group_status="ACSC"),
                )
            await db.rollback()

    asyncio.run(_verify_guards())
