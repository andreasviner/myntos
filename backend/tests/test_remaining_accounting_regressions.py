"""Regression tests for the remaining Dec 23 audit sub-items.

Covers:
- reencrypt_data CLI rotating payroll PII and legacy webhook secrets
- row locks in prepayment reversal & bank voucher splitting
- part-paid supplier bills when the bank omits EndToEndId
- 1 January reversal date on standard cashflow reversal of FX revaluation + endpoint
- legacy KORT firmakort_oppgjor settlement reversal via standard cashflow reversal
"""

from __future__ import annotations

import inspect
from datetime import date
from decimal import Decimal
from typing import Any, cast

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core import config as config_mod
from myntos.core import reencrypt_data
from myntos.core.config import Settings
from myntos.core.field_crypto import resolve_field_cipher
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import BankPaymentInstruction, BankPaymentKind
from myntos.domain.firmakort import service as firmakort_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company, CompanyBankAccount, Journal, Transaction
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor import prepayments as prepayments_service
from myntos.domain.leverandor import revaluation as revaluation_service
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.lonn import pii as payroll_pii
from myntos.domain.lonn.models import Employee
from myntos.domain.lonn.service import employees as emp_service
from myntos.domain.webhooks import crypto as webhook_crypto
from myntos.domain.webhooks.models import WebhookEndpoint
from myntos.integrations.ztl_service._guards import find_active_supplier_invoice_payment
from tests.conftest import register, write
from tests.test_amelding import TENOR_FNR_1
from tests.test_psd2_workflow_payments import _create_supplier, _create_supplier_invoice


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    return cast(async_sessionmaker[AsyncSession], app.dependency_overrides[get_import_sessions]())


def _new_company(client: TestClient, *, email: str, name: str, first_year: int = 2025) -> int:
    user = register(client, email)
    res = write(
        client,
        "post",
        "/api/v1/companies",
        json={
            "organization_id": user["memberships"][0]["organization_id"],
            "name": name,
            "orgnr": "987654325",
            "first_financial_year": first_year,
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


@pytest.mark.asyncio
async def test_reencrypt_data_covers_payroll_pii_and_webhook_secrets(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``reencrypt_fields`` rotates payroll fødselsnummer and legacy webhook secrets."""
    key_old = Fernet.generate_key().decode()
    key_new_pii = Fernet.generate_key().decode()
    key_new_wh = Fernet.generate_key().decode()
    key_field = Fernet.generate_key().decode()

    company_id = _new_company(client, email="reencrypt@example.no", name="Reencrypt Test AS")
    sessions = _sessions(client)

    old_settings = Settings(
        government_token_key=key_old,
        payroll_pii_encryption_key="",
        webhook_encryption_key="",
        data_encryption_key=key_field,
    )
    monkeypatch.setattr(config_mod, "get_settings", lambda: old_settings)
    monkeypatch.setattr(reencrypt_data, "get_settings", lambda: old_settings)
    monkeypatch.setattr(payroll_pii, "get_settings", lambda: old_settings)

    async with sessions() as db:
        company = await db.get(Company, company_id)
        assert company is not None
        emp = await emp_service.create_employee(
            db,
            company=company,
            full_name="Kari Rotasjon",
            fnr=TENOR_FNR_1,
            email="kari@reencrypt.test",
        )
        wh = WebhookEndpoint(
            company_id=company.id,
            name="Test Hook",
            url="https://hooks.example.no/myntos",
            secret_encrypted=b"whsec_legacy_plaintext_secret_123456",
            secret_prefix="whsec_lega",
            events=["faktura.utstedt"],
        )
        db.add(wh)
        await db.commit()
        emp_id = emp.id
        wh_id = wh.id

    new_settings = Settings(
        government_token_key=key_old,
        payroll_pii_encryption_key=key_new_pii,
        webhook_encryption_key=key_new_wh,
        data_encryption_key=key_field,
    )
    monkeypatch.setattr(config_mod, "get_settings", lambda: new_settings)
    monkeypatch.setattr(reencrypt_data, "get_settings", lambda: new_settings)
    monkeypatch.setattr(payroll_pii, "get_settings", lambda: new_settings)
    monkeypatch.setattr(webhook_crypto, "get_settings", lambda: new_settings)

    cipher = resolve_field_cipher(new_settings)
    async with sessions() as db:
        dry = await reencrypt_data.reencrypt_fields(db, cipher=cipher, apply=False)
        assert dry.payroll_pii_reencrypted == 1
        assert dry.webhooks_reencrypted == 1

        applied = await reencrypt_data.reencrypt_fields(db, cipher=cipher, apply=True)
        assert applied.payroll_pii_reencrypted == 1
        assert applied.webhooks_reencrypted == 1

    async with sessions() as db:
        emp_reloaded = await db.get(Employee, emp_id)
        wh_reloaded = await db.get(WebhookEndpoint, wh_id)
        assert emp_reloaded is not None and wh_reloaded is not None
        assert payroll_pii.open_fnr(emp_reloaded.fnr_encrypted, settings=new_settings) == (
            TENOR_FNR_1
        )
        assert not payroll_pii.needs_fnr_reencrypt(
            emp_reloaded.fnr_encrypted, settings=new_settings
        )
        assert webhook_crypto.open_secret(wh_reloaded.secret_encrypted, settings=new_settings) == (
            "whsec_legacy_plaintext_secret_123456"
        )
        assert not wh_reloaded.secret_encrypted.startswith(b"whsec_")


def test_prepayment_reversal_and_voucher_split_acquire_row_locks() -> None:
    """Verify FOR UPDATE locking on prepayment reversals and bank voucher split."""
    rev_app_src = inspect.getsource(prepayments_service.reverse_application)
    rev_prep_src = inspect.getsource(prepayments_service.reverse_prepayment)
    split_src = inspect.getsource(bank_service.split_voucher_across_lines)

    assert "with_for_update()" in rev_app_src
    assert "with_for_update()" in rev_prep_src
    assert "with_for_update()" in split_src
    assert "for_update=True" in split_src
    assert "sorted(unique_line_pks)" in split_src


@pytest.mark.asyncio
async def test_part_paid_supplier_bill_not_stuck_when_bank_omits_end_to_end_id(
    client: TestClient,
) -> None:
    """Part-paid bill settles PSD2 payment without EndToEndId and allows paying remainder."""
    company_id = _new_company(client, email="partpaid-ztl@example.no", name="Delbetaling AS")
    supplier_id = _create_supplier(client, company_id, name="Leverandør Del AS")
    inv_resp = _create_supplier_invoice(
        client,
        company_id,
        party_id=supplier_id,
        invoice_number="INV-PART-1",
        gross_amount="10000.00",
        invoice_date="2026-05-01",
        due_date="2026-05-31",
    )
    inv_id = int(inv_resp["id"])
    sessions = _sessions(client)

    async with sessions() as db:
        company = await db.get(Company, company_id)
        assert company is not None
        inv = await leverandor_service.get_supplier_invoice(
            db, company=company, supplier_invoice_id=inv_id
        )

        instr1 = BankPaymentInstruction(
            company_id=company.id,
            provider="ztl",
            kind=BankPaymentKind.DOMESTIC.value,
            supplier_invoice_id=inv.id,
            external_payment_id="ztl-part-1",
            end_to_end_id="SUP-PART-1",
            source_account="12345678903",
            source_currency="NOK",
            creditor_name="Leverandør Del AS",
            creditor_account="98765432100",
            creditor_country="NO",
            amount=Decimal("4000.00"),
            currency="NOK",
            due_date=date(2026, 5, 10),
            status="Completed",
        )
        db.add(instr1)

        bank_acct = CompanyBankAccount(
            company_id=company.id,
            account="12345678903",
            is_primary=True,
        )
        db.add(bank_acct)
        stmt_file = BankStatementFile(
            company_id=company.id,
            filename="part.xml",
            content_type="application/xml",
            byte_size=128,
            sha256="a" * 64,
            storage_key=f"bank/{company.id}/part-test.xml",
            camt_version="001.08",
        )
        db.add(stmt_file)
        await db.flush()

        stmt = BankStatement(
            company_id=company.id,
            file_id=stmt_file.id,
            bank_account_id=bank_acct.id,
            statement_ref="STMT-PART-1",
            from_date=date(2026, 5, 1),
            to_date=date(2026, 5, 31),
            opening_balance=Decimal("10000.00"),
            closing_balance=Decimal("6000.00"),
        )
        db.add(stmt)
        await db.flush()

        line = BankStatementLine(
            statement_id=stmt.id,
            company_id=company.id,
            bank_account_id=bank_acct.id,
            dedup_key="part-line-1",
            booking_date=date(2026, 5, 10),
            direction=CashFlowDirection.UT,
            amount=Decimal("4000.00"),
            currency="NOK",
            counterparty_name="Leverandør Del AS",
            end_to_end_id=None,
        )
        db.add(line)
        await db.flush()

        _, _, tx = await bank_service.settle_supplier_invoice_from_line(
            db,
            company=company,
            line_pk=line.id,
            supplier_invoice_pk=inv.id,
            created_by_user_id=None,
        )
        await db.refresh(instr1)
        assert instr1.settled_transaction_pk == tx.id

        allow_rem = await find_active_supplier_invoice_payment(
            db,
            company_id=company.id,
            supplier_invoice_id=inv.id,
            invoice_total=inv.gross_amount,
            requested_amount=Decimal("6000.00"),
        )
        assert allow_rem is None

        block_over = await find_active_supplier_invoice_payment(
            db,
            company_id=company.id,
            supplier_invoice_id=inv.id,
            invoice_total=inv.gross_amount,
            requested_amount=Decimal("7000.00"),
        )
        assert block_over is not None


@pytest.mark.asyncio
async def test_fx_revaluation_reverses_on_jan1_and_legacy_kort_settlement_reversible(
    client: TestClient,
) -> None:
    """Standard FX revaluation reversal posts on 1 Jan; legacy KORT settlement reverses."""
    company_id = _new_company(client, email="fxrev-kort@example.no", name="Valuta Kort AS")
    supplier_id = _create_supplier(client, company_id, name="Euro GmbH", country="DE")
    _create_supplier_invoice(
        client,
        company_id,
        party_id=supplier_id,
        invoice_number="EUR-2025-1",
        gross_amount="1000.00",
        currency="EUR",
        exchange_rate="11.000000",
        invoice_date="2025-11-15",
        due_date="2026-01-15",
    )
    sessions = _sessions(client)

    async with sessions() as db:
        company = await db.get(Company, company_id)
        assert company is not None
        booked = await revaluation_service.post_fx_revaluation(
            db,
            company=company,
            as_of_date=date(2025, 12, 31),
            rates={"EUR": Decimal("12.000000")},
        )
        await db.commit()
        booked_voucher_id = booked.voucher_id

    async with sessions() as db:
        company = await db.get(Company, company_id)
        assert company is not None
        rev = await ledger_service.reverse_cash_flow(
            db, company=company, voucher_pk=booked_voucher_id
        )
        assert rev.gl_posting_date == date(2026, 1, 1)
        assert rev.transaction_date == date(2026, 1, 1)
        assert rev.financial_year == 2026

        # Post a 2026 year-end FX revaluation and reverse via dedicated HTTP endpoint
        booked2 = await revaluation_service.post_fx_revaluation(
            db,
            company=company,
            as_of_date=date(2026, 12, 31),
            rates={"EUR": Decimal("12.500000")},
        )
        await db.commit()
        booked2_voucher_id = booked2.voucher_id

    resp = write(
        client,
        "post",
        f"/api/v1/companies/{company_id}/leverandorfaktura/valutavurdering/"
        f"{booked2_voucher_id}/reverser",
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["reversal_date"] == "2027-01-01"

    async with sessions() as db:
        company = await db.get(Company, company_id)
        assert company is not None
        card = await firmakort_service.create_card(
            db,
            company=company,
            card_name="Firmakort Legacy",
            last_four="4242",
            holder_name="Kari Kort",
        )
        settled = await firmakort_service.settle_card(
            db,
            company=company,
            card_id=card.id,
            amount=Decimal("500.00"),
            settlement_date=date(2026, 6, 10),
            payment_method=PaymentMethod.BANK,
        )
        kort_journal = await db.scalar(
            select(Journal).where(Journal.company_id == company.id, Journal.journal_id == "KORT")
        )
        if kort_journal is None:
            kort_journal = Journal(
                company_id=company.id,
                journal_id="KORT",
                description="Firmakort",
                journal_type="diverse",
            )
            db.add(kort_journal)
            await db.flush()
        settled_tx = await db.get(Transaction, settled.voucher_id)
        assert settled_tx is not None
        settled_tx.journal_id = kort_journal.id
        await db.flush()

        rev_kort = await ledger_service.reverse_cash_flow(
            db, company=company, voucher_pk=settled_tx.id
        )
        assert rev_kort.reverses_transaction_pk == settled_tx.id
