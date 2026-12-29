"""Regression tests for be-ledger-core deep audit (pass 2).

Covers:
1. Handoff from ``be-ledger-cashflow`` pass 2: explicit handling of
   ``TAX_SETTLEMENT_VOUCHER_TYPE`` (``skatteoppgjor``) and
   ``ADVANCE_TAX_VOUCHER_TYPE`` (``forskuddsskatt``) in ``recording.py``
   (``reverse_cash_flow`` including ``replacing=True``) and ``views.py``
   (``describe``), plus clean 1920 <-> 1900 transfer description.
2. Handoffs from ``be-ledger-chart-dims`` pass 5 & pass 6: syncing and
   validating ``utenlandsk_bank`` IBAN updates consistently on both
   ``account``-only and ``iban``-only patches in ``bank_accounts.py``.
3. Handoff from ``be-ledger-cashflow`` pass 3: auto-seeding farm accounts
   in ``LANDBRUK_ACCOUNTS_BY_NUMBER`` on general categories whenever
   ``landbruk.is_enabled(company)`` in ``allocation.py::_accounts_for``.
4. Blocking self-offsetting cashflow payments (``basis == payment_account``).
5. Upper-bound financial year guard (``year > 2100``) across
   ``ensure_financial_year``, ``period_locks.check_date_postable_readonly``,
   and ``manuelt_bilag``.
6. Manual vouchers: blocking direct postings to ``2711`` (import input VAT),
   filtering unposted drafts from ``MANUELT`` views/reversals, preserving
   accurate refusal detail on new vouchers missing an explanation, and
   enforcing ``MAX_EXPLANATION`` on ``reverse_voucher``.
7. Bilag, vouchers, posting, settlements, and ``first_year_change`` hardening:
   ignoring unposted drafts in ``find_duplicate_attachments``, preserving
   ``ki_level`` in ``upsert_sales_document_context``, hardened PDF extraction
   in ``bilag/text.py``, inverted ``fra_dato > til_dato`` validation on
   ``GET /bilag``, rate/description bounds in ``posting``/``settlements``,
   and ``StockCount``/``CustomsDeclaration`` blockers in
   ``change_first_financial_year``.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import zlib
from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.avstemming import skatt_booking
from myntos.domain.bilag import context as bilag_context
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag import text as bilag_text
from myntos.domain.bilag.context_models import EntryContextSource
from myntos.domain.bilag.models import Attachment
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.identity.models import Organization, User
from myntos.domain.lager.models import StockCount
from myntos.domain.ledger import period_locks, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    ADVANCE_TAX_VOUCHER_TYPE,
    CASH_JOURNAL_ID,
    MANUAL_JOURNAL_ID,
    TAX_SETTLEMENT_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import (
    CannotReverseHereError,
    FirstFinancialYearEntriesExistError,
    InvalidBankAccountError,
    PeriodOutsideBooksError,
)
from myntos.domain.ledger.models import (
    Account,
    CompanyBankAccount,
    FinancialYear,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.service import settlements
from myntos.domain.ledger.service.views import describe
from myntos.domain.manuelt_bilag import service as manual_service
from myntos.domain.manuelt_bilag.errors import (
    InvalidManualVoucherError,
    ManualVoucherNotFoundError,
)
from myntos.domain.skatt_ekstra.models import CustomsDeclaration
from tests.conftest import register, write

ORGNR = "910000004"
DE_IBAN = "DE89370400440532013000"
SE_IBAN = "SE4550000000058398257466"
FR_IBAN = "FR7630006000011234567890189"


@pytest.fixture
async def session_factory(database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    install_sqlite_savepoint_support(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _seed_org_user(db: AsyncSession, slug: str) -> tuple[Organization, User]:
    org = Organization(slug=slug, name=f"Org {slug}")
    db.add(org)
    await db.flush()
    user = User(email=f"{slug}@example.no", full_name=f"User {slug}", password_hash="x")
    db.add(user)
    await db.flush()
    return org, user


def _setup_company(
    client: TestClient,
    *,
    email: str = "pass2@example.no",
    year: int = 2026,
    organisation_form: str = "AS",
    vat_registered: bool = True,
) -> dict[str, Any]:
    session = register(client, email=email, full_name="Kari Nordmann")
    org_id = session["memberships"][0]["organization_id"]
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Revisjon Pass 2 AS",
            "first_financial_year": year,
            "organisation_form": organisation_form,
            "vat_registered": vat_registered,
            "in_foretaksregisteret": organisation_form == "AS",
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "bank_account": "15062033158",
        },
    )
    assert resp.status_code == 201, resp.text
    result: dict[str, Any] = resp.json()
    return result


# --- 1. Handoff #1: skatteoppgjor & forskuddsskatt in recording.py & views.py -


async def test_non_bank_skatteoppgjor_refused_before_flush_in_reverse_cash_flow(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Direct reverse_cash_flow refuses non-bank skatteoppgjor BEFORE flushing any reversal."""
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "tax-nobank")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Skatt AS",
            first_financial_year=2026,
            organisation_form="AS",
        )
        booked = await skatt_booking.book_skatteoppgjor(
            db,
            company=company,
            income_year=2025,
            settlement_date=date(2026, 10, 15),
            assessed_tax=Decimal("5000.00"),
            advance_tax_paid=Decimal("0.00"),
            provision_booked=Decimal("0.00"),
            book_bank_settlement=False,
            created_by_user_id=user.id,
        )
        assert booked.voucher_id is not None
        tx = await ledger_service.get_voucher(db, company=company, voucher_pk=booked.voucher_id)
        assert describe(tx) is None

        with pytest.raises(CannotReverseHereError):
            await ledger_service.reverse_cash_flow(
                db, company=company, voucher_pk=booked.voucher_id, created_by_user_id=user.id
            )
        with pytest.raises(CannotReverseHereError):
            await ledger_service.reverse_cash_flow(
                db,
                company=company,
                voucher_pk=booked.voucher_id,
                created_by_user_id=user.id,
                replacing=True,
            )

        # Crucially, no reversal row was flushed inside this still-open session.
        reversals = list(
            await db.scalars(
                select(Transaction.id).where(
                    Transaction.reverses_transaction_pk == booked.voucher_id
                )
            )
        )
        assert reversals == []


def test_bank_settled_skatteoppgjor_and_guided_forskuddsskatt_reversal_and_replace(
    client: TestClient,
) -> None:
    """Bank-settled skatteoppgjor has 0 VAT and blocks PUT; KONTANT forskuddsskatt edits cleanly."""
    cid = _setup_company(client, email="tax-bank@example.no")["id"]

    # Seed opening balances on 1920 and 2500 so bank-settled skatteoppgjor is multi-line.
    ib = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "year": 2026,
            "lines": [
                {"account_number": "1920", "debit": "100000.00", "credit": "0.00"},
                {"account_number": "2000", "debit": "0.00", "credit": "50000.00"},
                {"account_number": "2500", "debit": "0.00", "credit": "50000.00"},
            ],
        },
    )
    assert ib.status_code == 201, ib.text

    # Guided forskuddsskatt (BILAG journal): cannot be replaced via PUT /cashflow/{id},
    # but CAN be cleanly reversed via POST /cashflow/{id}/reversal.
    adv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avstemming/forskuddsskatt",
        json={
            "income_year": 2025,
            "payment_date": "2026-02-15",
            "amount": "45000.00",
        },
    )
    assert adv.status_code == 201, adv.text
    adv_voucher_id = adv.json()["voucher_id"]

    replace_adv = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/{adv_voucher_id}",
        json={
            "type_code": "forskuddsskatt",
            "occurred_on": "2026-02-15",
            "gross_amount": "45000.00",
            "description": "Forsøk på å erstatte styrt forskuddsskatt",
        },
    )
    assert replace_adv.status_code == 409, replace_adv.text
    assert replace_adv.json()["code"] == "cannot_reverse_here"

    # Multi-line bank-settled skatteoppgjor (refund of 7 320.25 with 50 000 on 2500).
    settle = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avstemming/skatteoppgjor",
        json={
            "income_year": 2025,
            "settlement_date": "2026-10-20",
            "assessed_tax": "38000.00",
            "interest_amount": "320.25",
            "settlement_direction": "tilgode",
            "book_bank_settlement": True,
        },
    )
    assert settle.status_code == 201, settle.text
    settle_voucher_id = settle.json()["voucher_id"]

    # PUT /cashflow/{id} (replacing=True) refuses skatteoppgjor.
    replace_settle = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/{settle_voucher_id}",
        json={
            "type_code": "forskuddsskatt",
            "occurred_on": "2026-10-20",
            "gross_amount": "7320.25",
            "description": "Forsøk på å erstatte skatteoppgjør",
        },
    )
    assert replace_settle.status_code == 409, replace_settle.text
    assert replace_settle.json()["code"] == "cannot_reverse_here"

    # Reversing bank-settled skatteoppgjor succeeds with exact 0.00 VAT (never negative VAT!).
    rev_settle = write(
        client, "POST", f"/api/v1/companies/{cid}/cashflow/{settle_voucher_id}/reversal"
    )
    assert rev_settle.status_code == 201, rev_settle.text
    body = rev_settle.json()
    assert body["type_code"] == TAX_SETTLEMENT_VOUCHER_TYPE
    assert body["gross_amount"] == "7320.25"
    assert body["net_amount"] == "7320.25"
    assert body["vat_amount"] == "0.00"
    assert body["direction"] == "ut"
    assert body["account_number"] == "2500"

    # Guided forskuddsskatt can also be cleanly reversed.
    rev_adv = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{adv_voucher_id}/reversal")
    assert rev_adv.status_code == 201, rev_adv.text
    assert rev_adv.json()["type_code"] == ADVANCE_TAX_VOUCHER_TYPE
    assert rev_adv.json()["vat_amount"] == "0.00"

    # Ordinary KONTANT forskuddsskatt entry remains editable via PUT /cashflow/{id}.
    cf_adv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "forskuddsskatt",
            "occurred_on": "2026-04-15",
            "gross_amount": "12000.00",
            "description": "Forskuddsskatt via register",
        },
    )
    assert cf_adv.status_code == 201, cf_adv.text
    edit_cf = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/{cf_adv.json()['id']}",
        json={
            "type_code": "forskuddsskatt",
            "occurred_on": "2026-04-16",
            "gross_amount": "12500.00",
            "description": "Rettet forskuddsskatt",
        },
    )
    assert edit_cf.status_code == 201, edit_cf.text
    assert edit_cf.json()["gross_amount"] == "12500.00"


def test_describe_handles_bank_to_cash_1920_1900_transfer() -> None:
    """A transfer between 1920 and 1900 (both in PAYMENT_ACCOUNTS) describes cleanly."""
    acc_1920 = Account(account_number="1920", description="Bankinnskudd")
    acc_1900 = Account(account_number="1900", description="Kontanter")
    tx = Transaction(
        id=99,
        transaction_id="2026-0099",
        financial_year=2026,
        period=4,
        transaction_date=date(2026, 4, 1),
        gl_posting_date=date(2026, 4, 1),
        description="Kontantinnskudd i bank",
        voucher_type="kontooverforing",
    )
    tx.lines = [
        TransactionLine(
            record_id="1",
            account=acc_1920,
            description="Innskudd fra 1900",
            debit=Decimal("500.00"),
            credit=Decimal("0.00"),
        ),
        TransactionLine(
            record_id="2",
            account=acc_1900,
            description="Overført til 1920",
            debit=Decimal("0.00"),
            credit=Decimal("500.00"),
        ),
    ]
    view = describe(tx)
    assert view is not None
    assert view.direction is CashFlowDirection.INN
    assert view.payment_account == "1920"
    assert view.account_number == "1900"
    assert view.gross_amount == Decimal("500.00")
    assert view.net_amount == Decimal("500.00")
    assert view.vat_amount == Decimal("0.00")


# --- 2. Handoff #2 + pass 6: utenlandsk_bank IBAN sync & validation ----------


def test_update_foreign_bank_account_syncs_and_validates_iban_consistently(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="iban-sync@example.no")["id"]

    # Create foreign bank from IBAN alone -> account == iban == DE_IBAN.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": DE_IBAN,
            "account_kind": "utenlandsk_bank",
            "currency": "EUR",
            "label": "EU-konto",
        },
    )
    assert created.status_code == 201, created.text
    row = next(a for a in created.json()["bank_accounts"] if a["label"] == "EU-konto")
    assert row["account"] == DE_IBAN
    assert row["iban"] == DE_IBAN
    bank_id = row["id"]

    # 1. Account-only PATCH with a new IBAN syncs both account and iban cleanly.
    p_acct = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_id}",
        json={"account": SE_IBAN},
    )
    assert p_acct.status_code == 200, p_acct.text
    after_acct = next(a for a in p_acct.json()["bank_accounts"] if a["id"] == bank_id)
    assert after_acct["account"] == SE_IBAN
    assert after_acct["iban"] == SE_IBAN

    # 2. IBAN-only PATCH when account == iban also syncs both cleanly (no divergence).
    p_iban = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_id}",
        json={"iban": FR_IBAN},
    )
    assert p_iban.status_code == 200, p_iban.text
    after_iban = next(a for a in p_iban.json()["bank_accounts"] if a["id"] == bank_id)
    assert after_iban["account"] == FR_IBAN
    assert after_iban["iban"] == FR_IBAN

    # 3. Explicit conflicting account + iban is still refused with 422.
    p_conflict = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_id}",
        json={"account": DE_IBAN, "iban": SE_IBAN},
    )
    assert p_conflict.status_code == 422, p_conflict.text
    assert p_conflict.json()["code"] == "invalid_bank_account"

    # 4. Changing account to a non-IBAN reference preserves the existing IBAN.
    p_ref = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_id}",
        json={"account": "FOREIGN-ACCT-42"},
    )
    assert p_ref.status_code == 200, p_ref.text
    after_ref = next(a for a in p_ref.json()["bank_accounts"] if a["id"] == bank_id)
    assert after_ref["account"] == "FOREIGN-ACCT-42"
    assert after_ref["iban"] == FR_IBAN

    # 5. Now held.account != held.iban: setting account to a DIFFERENT IBAN while
    #    omitting iban refuses against the separately stored FR_IBAN.
    p_mismatch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_id}",
        json={"account": DE_IBAN},
    )
    assert p_mismatch.status_code == 422, p_mismatch.text
    assert p_mismatch.json()["code"] == "invalid_bank_account"


async def test_update_foreign_bank_iban_only_refuses_divergent_legacy_iban_account(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """When a legacy row holds an IBAN in account with iban=None, iban-only PATCH cannot diverge."""
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "iban-legacy")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Legacy Foreign AS",
            first_financial_year=2026,
        )
        legacy = CompanyBankAccount(
            company_id=company.id,
            account=DE_IBAN,
            account_kind="utenlandsk_bank",
            iban=None,
            currency="EUR",
            is_primary=False,
        )
        db.add(legacy)
        await db.flush()

        with pytest.raises(InvalidBankAccountError):
            await ledger_service.update_bank_account(
                db, company=company, bank_account_pk=legacy.id, iban=SE_IBAN
            )


# --- 3. Live handoff: farm secondary accounts auto-seeded on general types ---


async def test_general_category_auto_seeds_farm_secondary_account_when_landbruk_enabled(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """General cashflow & composite entries auto-seed LANDBRUK accounts when farm add-on is on."""
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "farm-auto")
        farm = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Nordigard Drift AS",
            first_financial_year=2026,
            vat_registered=True,
        )
        # Enable landbruk via industry_code without calling ensure_accounts().
        farm.industry_code = "01.410"
        await db.flush()

        tx_single = await ledger_service.record_cash_flow(
            db,
            company=farm,
            type_code="varekjop",
            occurred_on=date(2026, 5, 10),
            gross_amount=Decimal("1250.00"),
            description="Kraftfôr på 4457",
            account_number="4457",
            created_by_user_id=user.id,
        )
        assert any(ln.account.account_number == "4457" for ln in tx_single.lines)

        tx_comp = await ledger_service.record_composite(
            db,
            company=farm,
            occurred_on=date(2026, 5, 12),
            description="Sammensatt gård",
            parts=[
                ledger_service.CompositePart(
                    type_code="salg_hoy_sats",
                    gross_amount=Decimal("5000.00"),
                    tax_code="0",
                    account_number="3430",
                ),
                ledger_service.CompositePart(
                    type_code="salg_hoy_sats",
                    gross_amount=Decimal("2500.00"),
                    account_number="3021",
                ),
            ],
            created_by_user_id=user.id,
        )
        posted_accounts = {ln.account.account_number for ln in tx_comp.lines}
        assert {"3430", "3021"} <= posted_accounts


def test_non_farm_company_still_rejects_unseeded_farm_secondary_account(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="nonfarm-sec@example.no")["id"]
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": "2026-05-10",
            "gross_amount": "1000.00",
            "description": "Ikke gård",
            "account_number": "4457",
        },
    )
    assert resp.status_code == 404, resp.text
    assert resp.json()["code"] == "account_not_found"


# --- 4. Self-offsetting cashflow payment refusal -----------------------------


def test_cashflow_refuses_same_account_as_payment_and_basis(client: TestClient) -> None:
    """Cannot post Dr 1960 / Cr 1960 via payment_account_number == account_number."""
    cid = _setup_company(client, email="self-offset@example.no")["id"]
    broker = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": "NORDNET-123",
            "account_kind": "aksjemegler",
            "label": "Nordnet",
        },
    )
    assert broker.status_code == 201, broker.text
    gl_acct = next(
        a["ledger_account_number"]
        for a in broker.json()["bank_accounts"]
        if a["label"] == "Nordnet"
    )
    assert gl_acct == "1960"

    single = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "driftsmiddel",
            "occurred_on": "2026-05-15",
            "gross_amount": "1000.00",
            "description": "Selvmotregning",
            "payment_method": "bank",
            "payment_account_number": "1960",
            "account_number": "1960",
        },
    )
    assert single.status_code == 422, single.text
    assert single.json()["code"] == "invalid_account_number"

    comp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/sammensatt",
        json={
            "occurred_on": "2026-05-15",
            "description": "Sammensatt selvmotregning",
            "payment_method": "bank",
            "payment_account_number": "1960",
            "lines": [
                {"type_code": "driftsmiddel", "gross_amount": "1000.00", "account_number": "1960"},
                {"type_code": "kontorrekvisita", "gross_amount": "200.00"},
            ],
        },
    )
    assert comp.status_code == 422, comp.text
    assert comp.json()["code"] == "invalid_account_number"


# --- 5. Upper-bound financial year (> 2100) ----------------------------------


def test_year_above_2100_rejected_across_cashflow_and_manual_voucher(client: TestClient) -> None:
    cid = _setup_company(client, email="year-cap@example.no")["id"]

    cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": "9999-12-31",
            "gross_amount": "100.00",
            "description": "Fremtidsbilag",
        },
    )
    assert cf.status_code == 422, cf.text
    assert cf.json()["code"] == "period_outside_books"

    manual_payload = {
        "occurred_on": "9999-12-31",
        "description": "Fremtidsbilag manuelt",
        "explanation": "Tester at regnskapsår over 2100 avvises uten å opprette regnskapsår.",
        "lines": [
            {"account_number": "6800", "debit": "100.00", "credit": "0.00"},
            {"account_number": "6300", "debit": "0.00", "credit": "100.00"},
        ],
    }
    rev = write(
        client, "POST", f"/api/v1/companies/{cid}/manuelt-bilag/kontroll", json=manual_payload
    )
    assert rev.status_code == 200, rev.text
    assert rev.json()["postable"] is False
    assert any(f["code"] == "ugyldig_aar" for f in rev.json()["findings"])

    post = write(client, "POST", f"/api/v1/companies/{cid}/manuelt-bilag", json=manual_payload)
    assert post.status_code == 422, post.text
    assert post.json()["code"] == "invalid_manual_voucher"


async def test_period_locks_readonly_and_ensure_financial_year_reject_year_over_2100(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "year-cap-db")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="YearCap AS",
            first_financial_year=2026,
        )
        msg = await period_locks.check_date_postable_readonly(db, company, date(9999, 12, 31))
        assert msg is not None and "2100" in msg
        with pytest.raises(PeriodOutsideBooksError):
            await ledger_service.ensure_financial_year(db, company, 9999, on=date(9999, 12, 31))
        years = list(
            await db.scalars(
                select(FinancialYear.year).where(FinancialYear.company_id == company.id)
            )
        )
        assert 9999 not in years


# --- 6. Manual vouchers: 2711 block, unposted drafts, _refused, MAX_EXPLANATION


def test_manual_voucher_blocks_direct_2711_and_refused_detail_is_accurate(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="man-2711@example.no")["id"]
    added = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "2711", "description": "Inngående mva, innførsel"},
    )
    assert added.status_code == 201, added.text

    # 1. Direct manual line on 2711 is blocked with mva_konto.
    payload_2711 = {
        "occurred_on": "2026-04-01",
        "description": "Direkte på 2711",
        "explanation": "Forsøk på direkte manuell føring på innførselsmva-konto 2711.",
        "lines": [
            {"account_number": "2711", "debit": "500.00", "credit": "0.00"},
            {"account_number": "6800", "debit": "0.00", "credit": "500.00"},
        ],
    }
    checked = write(
        client, "POST", f"/api/v1/companies/{cid}/manuelt-bilag/kontroll", json=payload_2711
    )
    assert checked.status_code == 200, checked.text
    assert checked.json()["postable"] is False
    assert any(f["code"] == "mva_konto" for f in checked.json()["findings"])

    # 2. New voucher missing explanation must NOT say "reverseringen må ha en begrunnelse".
    short_reason = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": "2026-04-01",
            "description": "Kort begrunnelse",
            "explanation": "kort",
            "lines": [
                {"account_number": "6800", "debit": "100.00", "credit": "0.00"},
                {"account_number": "6300", "debit": "0.00", "credit": "100.00"},
            ],
        },
    )
    assert short_reason.status_code == 422, short_reason.text
    assert "reverseringen" not in short_reason.json()["detail"].lower()
    assert "manuelle bilaget" in short_reason.json()["detail"].lower()


async def test_manual_voucher_hides_unposted_drafts_and_bounds_reverse_explanation(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "man-draft")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="ManDraft AS",
            first_financial_year=2026,
        )
        journal = Journal(
            company_id=company.id,
            journal_id=MANUAL_JOURNAL_ID,
            description="Manuelle bilag",
            journal_type="diverse",
        )
        db.add(journal)
        await db.flush()
        draft = Transaction(
            journal_id=journal.id,
            transaction_id="2026-0001",
            financial_year=2026,
            period=4,
            transaction_date=date(2026, 4, 1),
            gl_posting_date=date(2026, 4, 1),
            description="Upublisert manuelt utkast",
            posted_at=None,
        )
        db.add(draft)
        await db.flush()

        # Draft is invisible in list_vouchers, get, and reverse_voucher (404, never 500).
        assert await manual_service.list_vouchers(db, company=company, year=2026) == []
        with pytest.raises(ManualVoucherNotFoundError):
            await manual_service.get(db, company=company, voucher_pk=draft.id)
        with pytest.raises(ManualVoucherNotFoundError):
            await manual_service.reverse_voucher(
                db,
                company=company,
                voucher_pk=draft.id,
                explanation="Forsøk på å reversere utkast som ikke er bokført.",
                created_by_user_id=user.id,
            )

        # Post a real manual voucher and verify reverse_voucher enforces MAX_EXPLANATION.
        posted = await manual_service.post_voucher(
            db,
            company=company,
            entry=manual_service.VoucherInput(
                occurred_on=date(2026, 4, 2),
                description="Ompostering",
                explanation="Gyldig ompostering mellom to driftskostnadskontoer.",
                lines=[
                    manual_service.LineInput(account_number="6800", debit=Decimal("100.00")),
                    manual_service.LineInput(account_number="6300", credit=Decimal("100.00")),
                ],
            ),
            today=date(2026, 4, 2),
            created_by_user_id=user.id,
        )
        with pytest.raises(InvalidManualVoucherError) as exc_info:
            await manual_service.reverse_voucher(
                db,
                company=company,
                voucher_pk=posted.id,
                explanation="x" * (manual_service.MAX_EXPLANATION + 1),
                created_by_user_id=user.id,
            )
        assert [f.code for f in exc_info.value.findings] == ["begrunnelse_for_lang"]


# --- 7. Bilag, vouchers, posting, settlements, and first_year_change ---------


async def test_duplicate_attachments_ignores_unposted_drafts_and_draft_reversals(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "dup-draft")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="DupDraft AS",
            first_financial_year=2026,
        )
        journal = await db.scalar(
            select(Journal).where(
                Journal.company_id == company.id, Journal.journal_id == CASH_JOURNAL_ID
            )
        )
        assert journal is not None

        # 1. Attachment on an unposted draft voucher must NOT trigger duplicate warning.
        draft_tx = Transaction(
            journal_id=journal.id,
            transaction_id="2026-9001",
            financial_year=2026,
            period=4,
            transaction_date=date(2026, 4, 1),
            gl_posting_date=date(2026, 4, 1),
            description="Utkast",
            posted_at=None,
        )
        db.add(draft_tx)
        await db.flush()
        digest_draft = hashlib.sha256(b"draft-file").hexdigest()
        db.add(
            Attachment(
                company_id=company.id,
                transaction_pk=draft_tx.id,
                filename="draft.pdf",
                content_type="application/pdf",
                byte_size=10,
                sha256=digest_draft,
                storage_key="k-draft-1",
            )
        )

        # 2. Posted voucher with an unposted draft reversal must STILL be detected as duplicate.
        posted_tx = await ledger_service.record_cash_flow(
            db,
            company=company,
            type_code="varekjop",
            occurred_on=date(2026, 4, 2),
            gross_amount=Decimal("200.00"),
            description="Bokført kjøp",
            created_by_user_id=user.id,
        )
        digest_posted = hashlib.sha256(b"posted-file").hexdigest()
        db.add(
            Attachment(
                company_id=company.id,
                transaction_pk=posted_tx.id,
                filename="posted.pdf",
                content_type="application/pdf",
                byte_size=11,
                sha256=digest_posted,
                storage_key="k-posted-1",
            )
        )
        db.add(
            Transaction(
                journal_id=journal.id,
                transaction_id="2026-9999",
                financial_year=2026,
                period=4,
                transaction_date=date(2026, 4, 2),
                gl_posting_date=date(2026, 4, 2),
                description="Upublisert reversering",
                reverses_transaction_pk=posted_tx.id,
                posted_at=None,
            )
        )
        await db.flush()

        matches = await bilag_service.find_duplicate_attachments(
            db, company=company, digests=[digest_draft, digest_posted]
        )
        assert [m.sha256 for m in matches] == [digest_posted]
        assert matches[0].voucher_id == posted_tx.id


async def test_upsert_sales_document_context_preserves_ki_level_on_note_update(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "ctx-kilevel")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Ctx AS",
            first_financial_year=2026,
        )
        doc = SalesDocument(
            company_id=company.id,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTKAST,
            currency_code="NOK",
            buyer_name="Kunde AS",
            seller_name=company.name,
        )
        db.add(doc)
        await db.flush()

        await bilag_context.upsert_sales_document_context(
            db,
            company=company,
            document=doc,
            context_input=bilag_context.EntryContextInput(
                entry_source=EntryContextSource.FAKTURA_AI,
                ki_level="medium",
                ki_model="loynd-medium",
                ki_note="Foreslått av KI",
            ),
        )
        updated = await bilag_context.upsert_sales_document_context(
            db,
            company=company,
            document=doc,
            context_input=bilag_context.EntryContextInput(
                entry_source=EntryContextSource.FAKTURA_AI,
                human_note="Oppdatert internt notat",
            ),
            internal_note="Oppdatert internt notat",
            internal_note_sent=True,
        )
        assert updated is not None
        assert updated.ki_level == "medium"
        assert updated.ki_model == "loynd-medium"
        assert updated.human_note == "Oppdatert internt notat"


async def test_bilag_text_catches_pypdf_internal_errors_and_fast_rejects_empty_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom_reader(*_args: Any, **_kwargs: Any) -> Any:
        raise zlib.error("corrupt flate stream")

    monkeypatch.setattr(bilag_text, "PdfReader", _boom_reader)
    res = bilag_text.extract_text_stream(io.BytesIO(b"%PDF-1.4\n"))
    assert res.unreadable is True
    assert res.text == ""

    # Empty or oversized content must return unreadable without spawning a subprocess.
    async def _forbid_spawn(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("subprocess should not be spawned for empty/oversized PDF")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _forbid_spawn)
    empty_res = await bilag_text.extract_text_isolated(b"")
    assert empty_res.unreadable is True


def test_bilag_endpoint_rejects_inverted_date_range(client: TestClient) -> None:
    cid = _setup_company(client, email="bilag-range@example.no")["id"]
    resp = client.get(
        f"/api/v1/companies/{cid}/bilag",
        params={"aar": 2026, "fra_dato": "2026-06-01", "til_dato": "2026-03-01"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "invalid_report_period"


async def test_posting_and_settlements_guard_rate_and_truncate_long_descriptions(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    acc = Account(account_number="6800", description="Kontor")
    line = TransactionLine(record_id="1", account=acc, description="x", debit=Decimal("100.00"))
    tax = TaxCode(code="1", description="25%", standard_tax_code="1")
    with pytest.raises(posting.PostingError):
        posting.set_tax_information(
            line,
            tax_code=tax,
            rate=Decimal("NaN"),
            basis=Decimal("100.00"),
            amount=Decimal("25.00"),
        )

    tx = Transaction(
        journal_id=1,
        transaction_id="2026-0001",
        financial_year=2026,
        period=4,
        transaction_date=date(2026, 4, 1),
        gl_posting_date=date(2026, 4, 1),
        description="Original",
    )
    tx.lines = [
        TransactionLine(record_id="1", account_id=1, description="a", debit=Decimal("100.00")),
        TransactionLine(record_id="2", account_id=2, description="b", credit=Decimal("100.00")),
    ]
    posting.post(tx)
    rev = posting.build_reversal(
        tx,
        transaction_id="2026-0002",
        gl_posting_date=date(2026, 4, 1),
        period=4,
        financial_year=2026,
        description="A" * 400,
    )
    assert len(rev.description) == 255

    async with session_factory() as db:
        org, user = await _seed_org_user(db, "settle-trunc")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Trunc AS",
            first_financial_year=2026,
        )
        doc = SalesDocument(
            company_id=company.id,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTKAST,
            currency_code="NOK",
            buyer_name="Kunde AS",
            seller_name=company.name,
        )
        db.add(doc)
        await db.flush()
        paid_tx = await settlements.record_invoice_payment(
            db,
            company=company,
            document_pk=doc.id,
            party_pk=None,
            occurred_on=date(2026, 4, 5),
            amount=Decimal("100.00"),
            description="B" * 400,
            created_by_user_id=user.id,
        )
        assert len(paid_tx.description) == 255
        assert all(len(ln.description) <= 255 for ln in paid_tx.lines)


async def test_change_first_financial_year_blocked_by_stock_count_and_customs_declaration(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "fy-blockers")
        company_stock = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="LagerBlocker AS",
            first_financial_year=2025,
        )
        db.add(
            StockCount(
                company_id=company_stock.id,
                warehouse_name="Hovedlager",
                counted_on=date(2025, 12, 31),
                reference="VT-2025",
                lines=[],
                book_value_nok=Decimal("1000.00"),
                counted_value_nok=Decimal("1000.00"),
            )
        )
        await db.flush()

        with pytest.raises(FirstFinancialYearEntriesExistError, match="varetellinger"):
            await ledger_service.change_first_financial_year(
                db, company=company_stock, new_year=2026
            )

        company_toll = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr="910000012",
            name="TollBlocker AS",
            first_financial_year=2025,
        )
        db.add(
            CustomsDeclaration(
                company_id=company_toll.id,
                declaration_number="DECL-2025-1",
                declaration_date=date(2025, 11, 20),
                supplier_name="EU Supplier GmbH",
                customs_value_nok=Decimal("10000.00"),
                mva_code="81",
                vat_amount_nok=Decimal("2500.00"),
            )
        )
        await db.flush()

        with pytest.raises(FirstFinancialYearEntriesExistError, match="tolldeklarasjoner"):
            await ledger_service.change_first_financial_year(
                db, company=company_toll, new_year=2026
            )
