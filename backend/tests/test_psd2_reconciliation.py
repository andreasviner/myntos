"""Tests for Workstream 3: PSD2 EndToEndId reconciliation, 1-click booking & live kontoavstemming.

Covers:
- EndToEndId PSD2 provenance on ``GET .../bank/linjer`` (``psd2_payment`` &
  ``connected_account_id``), voucher match boosting (score 100), and open supplier
  invoice prioritization (score 100) while preserving amount & direction invariants.
- Double-book prevention when settling a supplier invoice from ``/bank/`` sets
  ``BankPaymentInstruction.settled_transaction_pk``.
- 1-click ``POST .../betalinger/bankkobling/betalinger/{instruction_id}/bokfor``:
  - NOK supplier invoice settlement + atomic bank-line reconciliation.
  - FX supplier invoice settlement with exact realized agio (``8060``) and
    disagio (``8160``) from ZTL's settled NOK ``cost_amount``.
  - MVA filing settlement (``Dr 2740 / Cr <mapped bank GL>`` including custom ``1921``).
  - Payroll net-pay (``Dr 2930``) and forskuddstrekk (``Dr 2600``) settlement.
  - Unlinked payment with ``cashflow_type_code`` vs missing/wrong-direction refusal (422).
  - Refusal on already-booked (409), non-Completed status (409 + English i18n check),
    and foreign company (404).
  - Agent-key scopes (read-only 403, write-only with approval 202 + approval target,
    direct ``post`` 201).
- Live PSD2 balance enrichment on ``GET .../betalinger/kontoavstemming`` (NOK live
  GL difference, non-NOK suppression, unlinked null fields, existing ``status`` intact).
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, cast

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankPaymentInstruction,
    BankPaymentKind,
    OpenBankingProviderCode,
    PaymentBatch,
    PaymentBatchItem,
    PaymentBatchKind,
    PaymentBatchStatus,
    PaymentItemKind,
    PaymentItemStatus,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import CompanyBankAccount, Journal, Transaction, TransactionLine
from myntos.domain.mva.models import FilingStatus, MvaFiling
from tests.conftest import agent_header, register, write
from tests.test_bank_api import ACCOUNT, YEAR
from tests.test_ztl_partner_apis import ACCOUNT_SECOND, PartnerFakeZtlServer, partner_ztl
from tests.test_ztl_psd2 import ORGNR_A, ORGNR_B, _create_company, _setup_ready_account

# Re-export fixture so pytest collects it cleanly.
__all__ = ["partner_ztl"]


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _make_company(
    client: TestClient,
    name: str,
    orgnr: str,
    bank_account: str = ACCOUNT,
    session: dict[str, Any] | None = None,
) -> tuple[int, int, dict[str, Any]]:
    comp, sess = _create_company(
        client,
        orgnr=orgnr,
        name=name,
        bank_account=bank_account,
        session=session,
    )
    return comp["id"], comp["bank_accounts"][0]["id"], sess


def _create_supplier(client: TestClient, cid: int, name: str = "Leverandør AS") -> int:
    resp = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": name},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def _create_supplier_invoice(
    client: TestClient,
    cid: int,
    *,
    party_id: int,
    invoice_number: str,
    gross_amount: str,
    currency: str = "NOK",
    exchange_rate: str | None = None,
    invoice_date: str = f"{YEAR}-03-10",
    due_date: str = f"{YEAR}-03-25",
    payment_reference: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, object] = {
        "party_id": party_id,
        "invoice_number": invoice_number,
        "invoice_date": invoice_date,
        "due_date": due_date,
        "gross_amount": gross_amount,
        "type_code": "kontorrekvisita",
        "tax_code": "0",
        "description": f"Faktura {invoice_number}",
        "currency": currency,
    }
    if exchange_rate is not None:
        payload["exchange_rate"] = exchange_rate
    if payment_reference is not None:
        payload["payment_reference"] = payment_reference
    resp = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json=payload,
    )
    assert resp.status_code == 201, resp.text
    return cast(dict[str, Any], resp.json())


def _seed_bank_line(
    client: TestClient,
    *,
    company_id: int,
    bank_account_id: int,
    booking_date: date,
    amount: Decimal,
    direction: CashFlowDirection = CashFlowDirection.UT,
    end_to_end_id: str | None = None,
    bank_reference: str | None = None,
    counterparty_name: str = "Leverandør AS",
    remittance: str = "Betaling",
    closing_balance: Decimal = Decimal("50000.00"),
) -> int:
    async def _run() -> int:
        token = uuid.uuid4().hex
        async with _sessions(client)() as db:
            st_file = BankStatementFile(
                company_id=company_id,
                filename=f"sync-{booking_date.isoformat()}-{token[:8]}.json",
                content_type="application/json",
                byte_size=12,
                sha256=(token + token)[:64],
                storage_key=f"test/{company_id}/{booking_date.isoformat()}/{token}",
                camt_version="ztl-ais-v2",
            )
            db.add(st_file)
            await db.flush()
            stmt = BankStatement(
                company_id=company_id,
                file_id=st_file.id,
                bank_account_id=bank_account_id,
                statement_ref=f"STMT-{st_file.id}",
                from_date=booking_date,
                to_date=booking_date,
                opening_balance=closing_balance + amount
                if direction is CashFlowDirection.UT
                else closing_balance - amount,
                closing_balance=closing_balance,
                lines_new=1,
                lines_known=0,
            )
            db.add(stmt)
            await db.flush()
            line = BankStatementLine(
                company_id=company_id,
                statement_id=stmt.id,
                bank_account_id=bank_account_id,
                booking_date=booking_date,
                value_date=booking_date,
                amount=amount,
                direction=direction,
                counterparty_name=counterparty_name,
                remittance=remittance,
                bank_reference=bank_reference,
                end_to_end_id=end_to_end_id,
                dedup_key=f"dk-{st_file.id}-{token[:16]}",
            )
            db.add(line)
            await db.commit()
            return line.id

    return asyncio.run(_run())


def _seed_instruction(
    client: TestClient,
    *,
    company_id: int,
    consent_id: int | None = None,
    connected_account_id: int | None = None,
    kind: str = BankPaymentKind.DOMESTIC.value,
    status: str = "Completed",
    end_to_end_id: str = "MYN-TEST-E2E-1",
    source_account: str = ACCOUNT,
    creditor_name: str = "Leverandør AS",
    creditor_account: str = "98765432103",
    amount: Decimal = Decimal("1250.00"),
    currency: str = "NOK",
    due_date: date = date(YEAR, 3, 20),
    purpose_code: str = "SUPP",
    cost_amount: Decimal | None = None,
    cost_currency: str | None = None,
    exchange_rate: str | None = None,
    supplier_invoice_id: int | None = None,
    mva_filing_id: int | None = None,
    payroll_run_id: int | None = None,
    payment_batch_id: int | None = None,
    payment_batch_item_id: int | None = None,
    settled_transaction_pk: int | None = None,
) -> int:
    async def _run() -> int:
        async with _sessions(client)() as db:
            row = BankPaymentInstruction(
                company_id=company_id,
                provider=OpenBankingProviderCode.ZTL.value,
                kind=kind,
                consent_id=consent_id,
                connected_account_id=connected_account_id,
                external_payment_id=f"ztl-pay-{end_to_end_id}",
                end_to_end_id=end_to_end_id,
                source_account=source_account,
                source_currency="NOK",
                creditor_name=creditor_name,
                creditor_account=creditor_account,
                creditor_country="NO" if currency == "NOK" else "DE",
                amount=amount,
                currency=currency,
                due_date=due_date,
                purpose_code=purpose_code,
                cost_amount=cost_amount,
                cost_currency=cost_currency,
                exchange_rate=exchange_rate,
                supplier_invoice_id=supplier_invoice_id,
                mva_filing_id=mva_filing_id,
                payroll_run_id=payroll_run_id,
                payment_batch_id=payment_batch_id,
                payment_batch_item_id=payment_batch_item_id,
                settled_transaction_pk=settled_transaction_pk,
                status=status,
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            db.add(row)
            await db.commit()
            return row.id

    return asyncio.run(_run())


def _voucher_lines(
    client: TestClient, company_id: int, voucher_id: int
) -> list[tuple[str, Decimal, Decimal]]:
    async def _run() -> list[tuple[str, Decimal, Decimal]]:
        async with _sessions(client)() as db:
            tx = await db.scalar(
                select(Transaction)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(Transaction.id == voucher_id, Journal.company_id == company_id)
                .options(selectinload(Transaction.lines).selectinload(TransactionLine.account))
            )
            assert tx is not None
            return [
                (ln.account.account_number, ln.debit, ln.credit)
                for ln in sorted(tx.lines, key=lambda x: int(x.record_id))
            ]

    return asyncio.run(_run())


def test_nok_supplier_invoice_1click_booking_provenance_and_double_book_guard(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
) -> None:
    sess = register(client, "ws3-nok@example.com")
    cid, bank_acct_id, _ = _make_company(client, "WS3 NOK AS", ORGNR_A, ACCOUNT, session=sess)
    consent_id, conn_acct_id = _setup_ready_account(client, partner_ztl, company_id=cid)

    supplier_id = _create_supplier(client, cid, "Nordic Kontor AS")
    inv = _create_supplier_invoice(
        client,
        cid,
        party_id=supplier_id,
        invoice_number="INV-3001",
        gross_amount="1250.00",
    )
    inv_id = inv["id"]

    instr_id = _seed_instruction(
        client,
        company_id=cid,
        consent_id=consent_id,
        connected_account_id=conn_acct_id,
        end_to_end_id="MYN-NOK-SUPP-3001",
        creditor_name="Nordic Kontor AS",
        amount=Decimal("1250.00"),
        due_date=date(YEAR, 3, 20),
        supplier_invoice_id=inv_id,
    )
    line_id = _seed_bank_line(
        client,
        company_id=cid,
        bank_account_id=bank_acct_id,
        booking_date=date(YEAR, 3, 21),
        amount=Decimal("1250.00"),
        end_to_end_id="myn-nok-supp-3001",  # verify case-insensitive EndToEndId matching
        bank_reference="tx-ztl-3001",
        counterparty_name="Ukjent Banktekst",
        remittance="Ref 999",
    )

    # 1. GET .../bank/linjer returns psd2_payment, connected_account_id, and boosted suggestion.
    lines_resp = client.get(f"/api/v1/companies/{cid}/bank/linjer")
    assert lines_resp.status_code == 200, lines_resp.text
    line_json = next(row for row in lines_resp.json() if row["id"] == line_id)
    assert line_json["connected_account_id"] == conn_acct_id
    assert line_json["psd2_payment"] is not None
    assert line_json["psd2_payment"]["instruction_id"] == instr_id
    assert line_json["psd2_payment"]["supplier_invoice_id"] == inv_id
    assert line_json["psd2_payment"]["can_book"] is True
    assert line_json["psd2_payment"]["settled_transaction_pk"] is None

    supp_sugs = line_json["supplier_invoice_suggestions"]
    assert supp_sugs, "Expected boosted supplier invoice suggestion"
    assert supp_sugs[0]["supplier_invoice_id"] == inv_id
    assert supp_sugs[0]["score"] == 100
    assert supp_sugs[0]["reasons"] == ["Betalt direkte via PSD2 i Myntos"]

    # 2. 1-click booking settles supplier invoice, posts Dr 2400 / Cr 1920, and links bank line.
    book_resp = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr_id}/bokfor",
        json={},
    )
    assert book_resp.status_code == 201, book_resp.text
    booked = book_resp.json()
    assert booked["company_id"] == cid
    assert booked["booked_on"] == f"{YEAR}-03-21"  # picked up from synced BankStatementLine
    assert booked["linked_bank_line_id"] == line_id
    assert booked["instruction"]["settled_transaction_pk"] == booked["voucher_id"]

    gl_lines = _voucher_lines(client, cid, booked["voucher_id"])
    assert ("2400", Decimal("1250.00"), Decimal("0.00")) in gl_lines
    assert ("1920", Decimal("0.00"), Decimal("1250.00")) in gl_lines

    # Verify supplier invoice is fully settled and bank line is matched.
    inv_after = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{inv_id}").json()
    assert inv_after["payment_state"] == "betalt"
    assert inv_after["outstanding"] == "0.00"

    lines_after = client.get(f"/api/v1/companies/{cid}/bank/linjer").json()
    line_after = next(row for row in lines_after if row["id"] == line_id)
    assert line_after["voucher_id"] == booked["voucher_id"]
    assert line_after["match_kind"] == "opprettet"
    assert line_after["psd2_payment"]["can_book"] is False
    assert line_after["psd2_payment"]["settled_transaction_pk"] == booked["voucher_id"]

    # 3. Double-booking attempt is refused with 409 open_banking_conflict.
    again = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr_id}/bokfor",
        json={},
    )
    assert again.status_code == 409
    assert again.json()["code"] == "open_banking_conflict"


def test_fx_supplier_invoice_1click_booking_realized_agio_and_disagio(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
) -> None:
    sess = register(client, "ws3-fx@example.com")
    cid, bank_acct_id, _ = _make_company(client, "WS3 FX AS", ORGNR_A, ACCOUNT, session=sess)
    consent_id, conn_acct_id = _setup_ready_account(client, partner_ztl, company_id=cid)
    supplier_id = _create_supplier(client, cid, "Deutsche GmbH")

    # Case A: Realized FX GAIN (8060 Cr): EUR 100 at 11.50 (1150 NOK), settled at 1120 NOK.
    inv_gain = _create_supplier_invoice(
        client,
        cid,
        party_id=supplier_id,
        invoice_number="FX-GAIN-1",
        gross_amount="100.00",
        currency="EUR",
        exchange_rate="11.500000",
    )
    instr_gain = _seed_instruction(
        client,
        company_id=cid,
        consent_id=consent_id,
        connected_account_id=conn_acct_id,
        kind=BankPaymentKind.CROSS_BORDER.value,
        end_to_end_id="MYN-FX-GAIN-1",
        creditor_name="Deutsche GmbH",
        creditor_account="DE89370400440532013000",
        amount=Decimal("100.00"),
        currency="EUR",
        cost_amount=Decimal("1120.00"),
        cost_currency="NOK",
        exchange_rate="11.2000",
        supplier_invoice_id=inv_gain["id"],
    )
    line_gain = _seed_bank_line(
        client,
        company_id=cid,
        bank_account_id=bank_acct_id,
        booking_date=date(YEAR, 3, 22),
        amount=Decimal("1120.00"),
        end_to_end_id="MYN-FX-GAIN-1",
        bank_reference="tx-fx-gain",
        counterparty_name="Deutsche GmbH",
    )

    resp_gain = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr_gain}/bokfor",
        json={},
    )
    assert resp_gain.status_code == 201, resp_gain.text
    gain_data = resp_gain.json()
    assert gain_data["linked_bank_line_id"] == line_gain
    gain_lines = _voucher_lines(client, cid, gain_data["voucher_id"])
    assert ("2400", Decimal("1150.00"), Decimal("0.00")) in gain_lines
    assert ("1920", Decimal("0.00"), Decimal("1120.00")) in gain_lines
    assert ("8060", Decimal("0.00"), Decimal("30.00")) in gain_lines

    # Case B: Realized FX LOSS (8160 Dr): EUR 100 at 11.50 (1150 NOK), settled at 1185.50 NOK.
    inv_loss = _create_supplier_invoice(
        client,
        cid,
        party_id=supplier_id,
        invoice_number="FX-LOSS-1",
        gross_amount="100.00",
        currency="EUR",
        exchange_rate="11.500000",
    )
    instr_loss = _seed_instruction(
        client,
        company_id=cid,
        consent_id=consent_id,
        connected_account_id=conn_acct_id,
        kind=BankPaymentKind.CROSS_BORDER.value,
        end_to_end_id="MYN-FX-LOSS-1",
        creditor_name="Deutsche GmbH",
        creditor_account="DE89370400440532013000",
        amount=Decimal("100.00"),
        currency="EUR",
        cost_amount=Decimal("1185.50"),
        cost_currency="NOK",
        exchange_rate="11.8550",
        supplier_invoice_id=inv_loss["id"],
    )
    line_loss = _seed_bank_line(
        client,
        company_id=cid,
        bank_account_id=bank_acct_id,
        booking_date=date(YEAR, 3, 23),
        amount=Decimal("1185.50"),
        end_to_end_id="MYN-FX-LOSS-1",
        bank_reference="tx-fx-loss",
        counterparty_name="Deutsche GmbH",
    )

    resp_loss = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr_loss}/bokfor",
        json={},
    )
    assert resp_loss.status_code == 201, resp_loss.text
    loss_data = resp_loss.json()
    assert loss_data["linked_bank_line_id"] == line_loss
    loss_lines = _voucher_lines(client, cid, loss_data["voucher_id"])
    assert ("2400", Decimal("1150.00"), Decimal("0.00")) in loss_lines
    assert ("8160", Decimal("35.50"), Decimal("0.00")) in loss_lines
    assert ("1920", Decimal("0.00"), Decimal("1185.50")) in loss_lines


def test_mva_and_payroll_1click_booking_with_custom_bank_gl(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
) -> None:
    sess = register(client, "ws3-mva-pay@example.com")
    cid, bank_acct_id, _ = _make_company(
        client, "WS3 MVA Payroll AS", ORGNR_A, ACCOUNT, session=sess
    )
    consent_id, conn_acct_id = _setup_ready_account(client, partner_ztl, company_id=cid)

    # Create custom bank GL 1921 and map the company bank account to 1921.
    acc_resp = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "1921", "description": "Driftskonto 2"},
        params={"aar": YEAR},
    )
    assert acc_resp.status_code == 201, acc_resp.text
    map_resp = write(
        client,
        "patch",
        f"/api/v1/companies/{cid}/betalinger/bankkonto/{bank_acct_id}/hovedbokskonto",
        json={"ledger_account_number": "1921", "currency": "NOK"},
    )
    assert map_resp.status_code == 200, map_resp.text

    # Seed an MVA filing and a Completed PSD2 instruction pointing to it.
    async def _seed_mva_filing() -> int:
        async with _sessions(client)() as db:
            filing = MvaFiling(
                company_id=cid,
                year=YEAR,
                period_type="to_mnd",
                period_index=1,
                category="alminnelig",
                status=FilingStatus.SENDT.value,
                reference="ref-mva-t1-0001",
                melding_xml="<mvaMeldingDto/>",
                content_hash="a" * 64,
                fastsatt_merverdiavgift=Decimal("14500.00"),
                lines=[],
                validation_status="OK",
                validation_xml="<validering/>",
                validated_at=utc_now(),
                submitted_at=utc_now(),
            )
            db.add(filing)
            await db.commit()
            return filing.id

    mva_id = asyncio.run(_seed_mva_filing())
    mva_instr = _seed_instruction(
        client,
        company_id=cid,
        consent_id=consent_id,
        connected_account_id=conn_acct_id,
        end_to_end_id="MYN-MVA-T1",
        creditor_name="Skatteetaten",
        creditor_account="76940524802",
        amount=Decimal("14500.00"),
        purpose_code="VATX",
        mva_filing_id=mva_id,
    )
    mva_line = _seed_bank_line(
        client,
        company_id=cid,
        bank_account_id=bank_acct_id,
        booking_date=date(YEAR, 4, 10),
        amount=Decimal("14500.00"),
        end_to_end_id="MYN-MVA-T1",
        bank_reference="tx-mva-1",
        counterparty_name="Skatteetaten",
    )

    mva_book = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{mva_instr}/bokfor",
        json={},
    )
    assert mva_book.status_code == 201, mva_book.text
    mva_json = mva_book.json()
    assert mva_json["linked_bank_line_id"] == mva_line
    mva_gl = _voucher_lines(client, cid, mva_json["voucher_id"])
    assert ("2740", Decimal("14500.00"), Decimal("0.00")) in mva_gl
    assert ("1921", Decimal("0.00"), Decimal("14500.00")) in mva_gl

    # Payroll net-pay instruction (Dr 2930 / Cr 1921).
    payroll_instr = _seed_instruction(
        client,
        company_id=cid,
        consent_id=consent_id,
        connected_account_id=conn_acct_id,
        kind=BankPaymentKind.PAYROLL.value,
        end_to_end_id="PAYROLL-2026-03",
        creditor_name="Lønn 2026-03",
        creditor_account=ACCOUNT,
        amount=Decimal("42000.00"),
        purpose_code="SALA",
        due_date=date(YEAR, 3, 25),
    )
    payroll_book = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{payroll_instr}/bokfor",
        json={"paid_on": f"{YEAR}-03-25"},
    )
    assert payroll_book.status_code == 201, payroll_book.text
    payroll_gl = _voucher_lines(client, cid, payroll_book.json()["voucher_id"])
    assert ("2930", Decimal("42000.00"), Decimal("0.00")) in payroll_gl
    assert ("1921", Decimal("0.00"), Decimal("42000.00")) in payroll_gl

    # Forskuddstrekk via PaymentBatchItem (item_kind == "forskuddstrekk") -> Dr 2600 / Cr 1921.
    async def _seed_tax_batch_item() -> tuple[int, int]:
        async with _sessions(client)() as db:
            batch = PaymentBatch(
                company_id=cid,
                source_bank_account_id=bank_acct_id,
                batch_reference="PAY-TEST-TAXS-1",
                batch_kind=PaymentBatchKind.LONN.value,
                execution_date=date(YEAR, 3, 26),
                status=PaymentBatchStatus.SENDT.value,
                total_amount=Decimal("12000.00"),
                item_count=1,
            )
            db.add(batch)
            await db.flush()
            item = PaymentBatchItem(
                company_id=cid,
                batch_id=batch.id,
                item_kind=PaymentItemKind.FORSKUDDSTREKK.value,
                end_to_end_id="MYN-TAXS-03",
                creditor_name="Skatteetaten",
                creditor_account="76940524802",
                amount=Decimal("12000.00"),
                currency="NOK",
                status=PaymentItemStatus.BETALT.value,
            )
            db.add(item)
            await db.commit()
            return batch.id, item.id

    batch_id, batch_item_id = asyncio.run(_seed_tax_batch_item())
    tax_instr = _seed_instruction(
        client,
        company_id=cid,
        consent_id=consent_id,
        connected_account_id=conn_acct_id,
        end_to_end_id="MYN-TAXS-03",
        creditor_name="Skatteetaten",
        creditor_account="76940524802",
        amount=Decimal("12000.00"),
        purpose_code="TAXS",
        payment_batch_id=batch_id,
        payment_batch_item_id=batch_item_id,
    )
    tax_book = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{tax_instr}/bokfor",
        json={"paid_on": f"{YEAR}-03-26"},
    )
    assert tax_book.status_code == 201, tax_book.text
    tax_gl = _voucher_lines(client, cid, tax_book.json()["voucher_id"])
    assert ("2600", Decimal("12000.00"), Decimal("0.00")) in tax_gl
    assert ("1921", Decimal("0.00"), Decimal("12000.00")) in tax_gl


def test_unlinked_booking_guards_isolation_and_english_errors(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
) -> None:
    sess = register(client, "ws3-guards@example.com")
    cid_a, bank_a, _ = _make_company(client, "WS3 Guards A AS", ORGNR_A, ACCOUNT, session=sess)
    cid_b, _, _ = _make_company(client, "WS3 Guards B AS", ORGNR_B, ACCOUNT_SECOND, session=sess)

    # Non-Completed status refuses 409 (with English error translation when Accept-Language: en).
    unsigned_id = _seed_instruction(
        client,
        company_id=cid_a,
        status="InProgress",
        end_to_end_id="MYN-INPROG-1",
        amount=Decimal("500.00"),
    )
    not_done = write(
        client,
        "post",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/betalinger/{unsigned_id}/bokfor",
        json={},
        headers={"Accept-Language": "en"},
    )
    assert not_done.status_code == 409
    assert not_done.json()["code"] == "open_banking_conflict"
    assert "Only completed PSD2 payments can be posted" in not_done.json()["detail"]

    # Cross-company instruction_id refuses 404.
    foreign = write(
        client,
        "post",
        f"/api/v1/companies/{cid_b}/betalinger/bankkobling/betalinger/{unsigned_id}/bokfor",
        json={},
    )
    assert foreign.status_code == 404
    assert foreign.json()["code"] == "open_banking_not_found"

    # Unlinked Completed payment: refuses missing type, refuses INN type, succeeds with UT type.
    unlinked_id = _seed_instruction(
        client,
        company_id=cid_a,
        status="Completed",
        end_to_end_id="MYN-UNLINKED-1",
        creditor_name="DNB Bank ASA",
        amount=Decimal("195.00"),
        due_date=date(YEAR, 3, 28),
    )
    missing_type = write(
        client,
        "post",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/betalinger/{unlinked_id}/bokfor",
        json={},
    )
    assert missing_type.status_code == 422
    assert missing_type.json()["code"] == "invalid_open_banking_request"

    wrong_dir = write(
        client,
        "post",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/betalinger/{unlinked_id}/bokfor",
        json={"cashflow_type_code": "salg_hoy_sats"},
    )
    assert wrong_dir.status_code == 422
    assert wrong_dir.json()["code"] == "invalid_open_banking_request"

    line_id = _seed_bank_line(
        client,
        company_id=cid_a,
        bank_account_id=bank_a,
        booking_date=date(YEAR, 3, 28),
        amount=Decimal("195.00"),
        end_to_end_id="MYN-UNLINKED-1",
        counterparty_name="DNB Bank ASA",
    )
    ok = write(
        client,
        "post",
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/betalinger/{unlinked_id}/bokfor",
        json={"cashflow_type_code": "bankgebyr", "note": "Månedlig gebyr"},
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["linked_bank_line_id"] == line_id
    gl = _voucher_lines(client, cid_a, ok.json()["voucher_id"])
    assert ("7770", Decimal("195.00"), Decimal("0.00")) in gl
    assert ("1920", Decimal("0.00"), Decimal("195.00")) in gl


def test_bank_settle_prevents_psd2_double_book_and_voucher_match_boosting(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
) -> None:
    sess = register(client, "ws3-match@example.com")
    cid, bank_acct_id, _ = _make_company(client, "WS3 Match AS", ORGNR_A, ACCOUNT, session=sess)
    supplier_id = _create_supplier(client, cid, "Elektro AS")

    # Part A: Settling a supplier invoice from /bank/ sets instruction.settled_transaction_pk.
    inv = _create_supplier_invoice(
        client,
        cid,
        party_id=supplier_id,
        invoice_number="INV-BANK-55",
        gross_amount="2400.00",
    )
    instr_bank = _seed_instruction(
        client,
        company_id=cid,
        end_to_end_id="MYN-SETTLE-VIA-BANK",
        creditor_name="Elektro AS",
        amount=Decimal("2400.00"),
        supplier_invoice_id=inv["id"],
    )
    line_bank = _seed_bank_line(
        client,
        company_id=cid,
        bank_account_id=bank_acct_id,
        booking_date=date(YEAR, 3, 24),
        amount=Decimal("2400.00"),
        end_to_end_id="MYN-SETTLE-VIA-BANK",
        counterparty_name="Elektro AS",
    )
    settle_resp = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/bank/linjer/{line_bank}/leverandorfaktura/{inv['id']}",
    )
    assert settle_resp.status_code == 201, settle_resp.text
    settle_json = settle_resp.json()
    assert settle_json["psd2_payment"]["settled_transaction_pk"] == settle_json["voucher_id"]
    assert settle_json["psd2_payment"]["can_book"] is False

    # Trying to 1-click book from /betalinger/ afterwards must be refused (409).
    dup = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr_bank}/bokfor",
        json={},
    )
    assert dup.status_code == 409

    # Part B: Voucher match boost when settled_transaction_pk points to a standing voucher.
    # Two vouchers share amount 800.00; the PSD2-linked one is older (outside the 14-day window)
    # yet must be boosted to score 100 and ranked #1.
    v_psd2 = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{YEAR}-01-05",
            "gross_amount": "800.00",
            "tax_code": "0",
            "description": "Eldre bilag fra PSD2",
        },
    )
    assert v_psd2.status_code == 201, v_psd2.text
    v_psd2_id = v_psd2.json()["id"]

    v_same_day = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{YEAR}-03-29",
            "gross_amount": "800.00",
            "tax_code": "0",
            "description": "Tilfeldig samme dag",
        },
    )
    assert v_same_day.status_code == 201, v_same_day.text

    _seed_instruction(
        client,
        company_id=cid,
        end_to_end_id="MYN-BOOST-VOUCHER-1",
        creditor_name="Elektro AS",
        amount=Decimal("800.00"),
        settled_transaction_pk=v_psd2_id,
    )
    line_boost = _seed_bank_line(
        client,
        company_id=cid,
        bank_account_id=bank_acct_id,
        booking_date=date(YEAR, 3, 29),
        amount=Decimal("800.00"),
        end_to_end_id="MYN-BOOST-VOUCHER-1",
        counterparty_name="Tilfeldig samme dag",
    )
    # Wrong-amount line with same EndToEndId: amount invariant must prevent boost!
    line_wrong_amt = _seed_bank_line(
        client,
        company_id=cid,
        bank_account_id=bank_acct_id,
        booking_date=date(YEAR, 3, 29),
        amount=Decimal("801.00"),
        end_to_end_id="MYN-BOOST-VOUCHER-1",
        counterparty_name="Elektro AS",
    )

    lines = client.get(f"/api/v1/companies/{cid}/bank/linjer?status=uavstemt").json()
    boosted = next(r for r in lines if r["id"] == line_boost)
    assert boosted["suggestions"][0]["voucher_id"] == v_psd2_id
    assert boosted["suggestions"][0]["score"] == 100
    assert boosted["suggestions"][0]["reasons"] == ["Matcher utført PSD2-betaling i Myntos"]

    wrong = next(r for r in lines if r["id"] == line_wrong_amt)
    assert all(s["voucher_id"] != v_psd2_id for s in wrong["suggestions"])


def test_agent_key_scopes_and_approval_target_for_psd2_booking(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
) -> None:
    sess = register(client, "ws3-agent@example.com")
    cid, _, _ = _make_company(client, "WS3 Agent AS", ORGNR_A, ACCOUNT, session=sess)
    supplier_id = _create_supplier(client, cid, "Agent Leverandør AS")
    inv = _create_supplier_invoice(
        client,
        cid,
        party_id=supplier_id,
        invoice_number="AG-100",
        gross_amount="650.00",
    )
    instr_id = _seed_instruction(
        client,
        company_id=cid,
        end_to_end_id="MYN-AGENT-BOOK-1",
        creditor_name="Agent Leverandør AS",
        amount=Decimal("650.00"),
        due_date=date(YEAR, 3, 20),
        supplier_invoice_id=inv["id"],
    )

    # 1. Read-only key -> 403 missing_scope.
    read_hdr = agent_header(client, cid, scopes=["read"])
    r_read = client.post(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr_id}/bokfor",
        json={},
        headers=read_hdr,
    )
    assert r_read.status_code == 403
    assert r_read.json()["code"] == "missing_scope"

    # 2. Key with post in approval_scopes -> 202 approval_pending with target description.
    approval_hdr = agent_header(client, cid, scopes=["read"], approval_scopes=["write", "post"])
    r_hold = client.post(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr_id}/bokfor",
        json={},
        headers={**approval_hdr, "Myntos-Note": "Bokforer%20betaling%20til%20Agent%20Leverandor"},
    )
    assert r_hold.status_code == 202, r_hold.text
    approval_id = r_hold.json()["approval_id"]
    pending = client.get(f"/api/v1/companies/{cid}/godkjenninger").json()
    held_card = next(item for item in pending if item["id"] == approval_id)
    assert any("Agent Leverandør AS" in target for target in held_card["target"])

    # 3. Direct post-scoped key (with PSD2 access enabled) -> 201 Created.
    post_hdr = agent_header(client, cid, scopes=["read", "write", "post"], psd2_read_allowed=True)
    r_post = client.post(
        f"/api/v1/companies/{cid}/betalinger/bankkobling/betalinger/{instr_id}/bokfor",
        json={"paid_on": f"{YEAR}-03-20"},
        headers={**post_hdr, "Myntos-Note": "Bokforer%20fullfort%20PSD2-betaling"},
    )
    assert r_post.status_code == 201, r_post.text
    assert r_post.json()["voucher_id"] > 0


def test_kontoavstemming_enriches_live_psd2_balances_and_preserves_status(
    client: TestClient,
    partner_ztl: PartnerFakeZtlServer,
) -> None:
    sess = register(client, "ws3-konto@example.com")
    cid, bank_nok_id, _ = _make_company(
        client, "WS3 Kontoavstemming AS", ORGNR_A, ACCOUNT, session=sess
    )
    consent_id, conn_nok_id = _setup_ready_account(client, partner_ztl, company_id=cid)

    # Register a second EUR bank account (linked to PSD2) and a third unlinked bank account.
    add_eur = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": ACCOUNT_SECOND, "label": "EUR-konto"},
    )
    assert add_eur.status_code == 201, add_eur.text
    eur_bank_id = next(
        a["id"] for a in add_eur.json()["bank_accounts"] if a["account"] == ACCOUNT_SECOND
    )
    add_unlinked = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "86011117947", "label": "Manuell konto"},
    )
    assert add_unlinked.status_code == 201, add_unlinked.text
    unlinked_bank_id = next(
        a["id"] for a in add_unlinked.json()["bank_accounts"] if a["account"] == "86011117947"
    )

    # Post +10 000 NOK to 1920 so GL balance is 10000.00.
    sale = write(
        client,
        "post",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": f"{YEAR}-03-15",
            "gross_amount": "10000.00",
            "tax_code": "0",
            "description": "Innbetaling på 1920",
        },
    )
    assert sale.status_code == 201, sale.text

    # Seed live PSD2 balance on NOK connected account (booked 9500.00, available 9000.00)
    # and a connected EUR account (booked 500.00 EUR -> live_gl_difference must stay None!).
    fetched_at = utc_now() - timedelta(minutes=10)
    synced_at = utc_now() - timedelta(minutes=5)

    async def _update_connected() -> int:
        async with _sessions(client)() as db:
            nok_conn = await db.scalar(
                select(BankConnectedAccount).where(BankConnectedAccount.id == conn_nok_id)
            )
            assert nok_conn is not None
            nok_conn.booked_balance = Decimal("9500.00")
            nok_conn.available_balance = Decimal("9000.00")
            nok_conn.balance_currency = "NOK"
            nok_conn.balance_fetched_at = fetched_at
            nok_conn.last_synced_at = synced_at

            # Seed an older expired consent on the same NOK account to verify active wins!
            expired_consent = BankConsent(
                company_id=cid,
                provider=OpenBankingProviderCode.ZTL.value,
                status=BankConsentStatus.UTLOPT.value,
                external_consent_id="expired-consent-1",
                valid_days=90,
            )
            db.add(expired_consent)
            await db.flush()
            db.add(
                BankConnectedAccount(
                    company_id=cid,
                    consent_id=expired_consent.id,
                    company_bank_account_id=bank_nok_id,
                    provider=OpenBankingProviderCode.ZTL.value,
                    external_account_id="old-expired-acct",
                    bban=ACCOUNT,
                    currency="NOK",
                    booked_balance=Decimal("1.00"),
                )
            )

            eur_ba = await db.scalar(
                select(CompanyBankAccount).where(CompanyBankAccount.id == eur_bank_id)
            )
            assert eur_ba is not None
            eur_ba.currency = "EUR"
            eur_conn = BankConnectedAccount(
                company_id=cid,
                consent_id=consent_id,
                company_bank_account_id=eur_bank_id,
                provider=OpenBankingProviderCode.ZTL.value,
                external_account_id="ztl-eur-acct",
                bban=ACCOUNT_SECOND,
                currency="EUR",
                booked_balance=Decimal("500.00"),
                available_balance=Decimal("450.00"),
                balance_currency="EUR",
                balance_fetched_at=fetched_at,
                last_synced_at=synced_at,
            )
            db.add(eur_conn)
            await db.commit()
            return eur_conn.id

    eur_conn_id = asyncio.run(_update_connected())

    resp = client.get(f"/api/v1/companies/{cid}/betalinger/kontoavstemming")
    assert resp.status_code == 200, resp.text
    by_id = {row["bank_account_id"]: row for row in resp.json()}

    # Active NOK PSD2 account: live balances + exact live_gl_difference (10000 - 9500 = 500.00),
    # while existing status stays "mangler_utskrift" since no statement was uploaded.
    nok_row = by_id[bank_nok_id]
    assert nok_row["status"] == "mangler_utskrift"
    assert nok_row["connected_account_id"] == conn_nok_id
    assert nok_row["psd2_booked_balance"] == "9500.00"
    assert nok_row["psd2_available_balance"] == "9000.00"
    assert nok_row["psd2_balance_currency"] == "NOK"
    assert nok_row["psd2_balance_fetched_at"] is not None
    assert nok_row["psd2_last_synced_at"] is not None
    assert nok_row["psd2_consent_status"] == "aktiv"
    assert nok_row["live_gl_difference"] == "500.00"

    # EUR PSD2 account: live balances populated, live_gl_difference is None for non-NOK currency.
    eur_row = by_id[eur_bank_id]
    assert eur_row["connected_account_id"] == eur_conn_id
    assert eur_row["psd2_booked_balance"] == "500.00"
    assert eur_row["psd2_available_balance"] == "450.00"
    assert eur_row["psd2_balance_currency"] == "EUR"
    assert eur_row["live_gl_difference"] is None

    # Unlinked bank account: all live PSD2 fields are None.
    unlinked_row = by_id[unlinked_bank_id]
    assert unlinked_row["connected_account_id"] is None
    assert unlinked_row["psd2_booked_balance"] is None
    assert unlinked_row["psd2_available_balance"] is None
    assert unlinked_row["psd2_balance_currency"] is None
    assert unlinked_row["psd2_balance_fetched_at"] is None
    assert unlinked_row["psd2_last_synced_at"] is None
    assert unlinked_row["psd2_consent_status"] is None
    assert unlinked_row["live_gl_difference"] is None
