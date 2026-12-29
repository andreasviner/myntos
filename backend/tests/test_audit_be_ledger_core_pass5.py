"""Regression tests for be-ledger-core deep audit (pass 5).

Covers:
1. ``allocation._trade`` VAT-code side parity (``entry_type.books_as`` vs
   ``CodeKind``): refuses purchase/reverse-charge/border-VAT codes on sales
   categories (including kreditnota) and sales VAT codes on purchase categories
   (including purchase refunds), for both standard and custom internal codes,
   in both ``record_cash_flow`` and ``record_composite``, keeping GL 2700/2710
   strictly reconciled with the MVA-melding.
2. ``summary.summarise`` excludes ``IB`` (``OPENING_JOURNAL_ID``) vouchers from
   annual ``output_vat`` and ``input_vat`` movements while continuing to count
   ``IB`` in cumulative ``vat_position``.
3. ``first_year_change.change_first_financial_year`` Case C opens ``new_year``
   before deleting trimmed ``< new_year`` rows so user-chosen SAF-T
   ``AccountGrouping`` overrides and custom accounts carry forward cleanly.
4. ``first_year_change._find_year_record_blocker`` detects ``OwnedSecurity``,
   ``NavRefundClaim``, ``SupplierPrepayment``, ``SupplierPrepaymentApplication``,
   ``SupplierCreditNoteApplication``, ``DividendPayout``, and ``CommerceEvent``
   records so moving ``first_financial_year`` never orphans them.
5. ``bank_accounts.update_bank_account`` defers synthetic fallback-reference
   deduplication until after 196x GL provisioning (avoiding false duplicate
   errors and mismatched ``account``/``ledger_account_number``) and provisions
   a 196x GL account when converting ``norsk_bank`` to an external kind with
   explicit ``ledger_account_number=None``.
6. NUL-byte (``\\x00``) sanitization across owned text write paths
   (``dokumentarkiv``, ``period_locks``, ``bilag``, ``bilag.context``,
   ``manuelt_bilag``, ``recording``, ``settlements``) and int32 short-circuiting
   for ``views.list_cash_flows(party_pk=...)``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from myntos.core.clock import utc_now
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.bilag import context as bilag_context
from myntos.domain.bilag import service as bilag_service
from myntos.domain.budsjett.models import Budget
from myntos.domain.dokumentarkiv import service as dokumentarkiv_service
from myntos.domain.dokumentarkiv.errors import InvalidArchiveDocumentError
from myntos.domain.identity.models import Organization, User
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.laan.models import DividendDecision, DividendPayout
from myntos.domain.ledger import period_locks, posting
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CASH_JOURNAL_ID,
    INPUT_VAT_ACCOUNT,
    OPENING_JOURNAL_DESCRIPTION,
    OPENING_JOURNAL_ID,
    OPENING_JOURNAL_TYPE,
    OUTPUT_VAT_ACCOUNT,
)
from myntos.domain.ledger.company_submodels import BankAccountKind
from myntos.domain.ledger.errors import (
    FirstFinancialYearEntriesExistError,
    TaxCodeNotAllowedError,
    UnlockReasonRequiredError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountGrouping,
    Journal,
    Party,
    PartyType,
    TaxCode,
    TaxRate,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.service import (
    CompositePart,
    bank_accounts,
    companies,
    first_year_change,
    recording,
    settlements,
    summary,
    views,
)
from myntos.domain.leverandor.models import (
    SupplierCreditNoteApplication,
    SupplierInvoice,
    SupplierPrepayment,
    SupplierPrepaymentApplication,
)
from myntos.domain.lonn.models import Employee, NavRefundClaim
from myntos.domain.manuelt_bilag import service as manual_service
from myntos.domain.manuelt_bilag.errors import InvalidManualVoucherError
from myntos.domain.manuelt_bilag.views import LineInput, VoucherInput
from myntos.domain.verdipapirer.models import OwnedSecurity
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write

ORGNR = "910000004"
PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<< /Title (Pass5) >>\nendobj\ntrailer\n<<>>\n%%EOF\n"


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


def _signed_in_company(client: TestClient, *, vat_registered: bool = True) -> dict[str, Any]:
    user = register(client, email="pass5@example.no", full_name="Pass Fem")
    response = write(
        client,
        "post",
        "/api/v1/companies",
        json={
            "organization_id": user["memberships"][0]["organization_id"],
            "orgnr": ORGNR,
            "name": "Pass5 Test AS",
            "first_financial_year": 2026,
            "vat_registered": vat_registered,
        },
    )
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


# ---------------------------------------------------------------------------
# 1. allocation._trade: VAT-code side parity (books_as vs CodeKind)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("type_code", "bad_tax_code", "expected_fragment"),
    [
        ("salg_hoy_sats", "1", "gjelder kjøp, ikke salg"),
        ("salg_hoy_sats", "81", "gjelder kjøp, ikke salg"),
        ("salg_hoy_sats", "82", "gjelder kjøp, ikke salg"),
        ("salg_hoy_sats", "14", "gjelder kjøp, ikke salg"),
        ("kreditnota_salg_hoy_sats", "1", "gjelder kjøp, ikke salg"),
        ("kreditnota_salg_hoy_sats", "81", "gjelder kjøp, ikke salg"),
        ("varekjop", "3", "gjelder salg, ikke kjøp"),
        ("varekjop", "31", "gjelder salg, ikke kjøp"),
        ("varekjop", "5", "gjelder salg, ikke kjøp"),
        ("varekjop", "6", "gjelder salg, ikke kjøp"),
        ("varekjop", "52", "gjelder salg, ikke kjøp"),
        ("refusjon_varekjop", "3", "gjelder salg, ikke kjøp"),
    ],
)
def test_cashflow_rejects_mismatched_vat_code_direction(
    client: TestClient,
    type_code: str,
    bad_tax_code: str,
    expected_fragment: str,
) -> None:
    company = _signed_in_company(client, vat_registered=True)
    resp = write(
        client,
        "post",
        f"/api/v1/companies/{company['id']}/cashflow",
        json={
            "type_code": type_code,
            "occurred_on": "2026-03-10",
            "gross_amount": "1250.00",
            "description": "Feil mva-kode side",
            "tax_code": bad_tax_code,
        },
    )
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == "tax_code_not_allowed"
    assert expected_fragment in body["detail"]

    # English error localization uses the pre-existing error_messages_en pattern.
    resp_en = write(
        client,
        "post",
        f"/api/v1/companies/{company['id']}/cashflow",
        headers={"Accept-Language": "en"},
        json={
            "type_code": type_code,
            "occurred_on": "2026-03-10",
            "gross_amount": "1250.00",
            "description": "Wrong VAT code side",
            "tax_code": bad_tax_code,
        },
    )
    assert resp_en.status_code == 422
    assert resp_en.json()["code"] == "tax_code_not_allowed"
    assert "gjelder" not in resp_en.json()["detail"]


async def test_composite_and_custom_tax_code_enforce_vat_side_parity(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "pass5-vat-side")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="MvaSide AS",
            first_financial_year=2026,
            vat_registered=True,
        )
        # Custom internal code mapped to standard purchase code "1".
        custom_in = TaxCode(
            company_id=company.id,
            code="K1",
            description="Egendefinert inngående 25 %",
            standard_tax_code="1",
            is_reportable=True,
        )
        db.add(custom_in)
        await db.flush()
        db.add(TaxRate(tax_code_id=custom_in.id, valid_from=date(2026, 1, 1), rate=Decimal("0.25")))
        await db.flush()

        with pytest.raises(TaxCodeNotAllowedError, match="gjelder kjøp, ikke salg"):
            await recording.record_cash_flow(
                db,
                company=company,
                type_code="salg_hoy_sats",
                occurred_on=date(2026, 4, 1),
                gross_amount=Decimal("1000.00"),
                description="Salg med egendefinert kjøpskode",
                tax_code="K1",
                created_by_user_id=user.id,
            )

        with pytest.raises(TaxCodeNotAllowedError, match="gjelder salg, ikke kjøp"):
            await recording.record_composite(
                db,
                company=company,
                occurred_on=date(2026, 4, 1),
                description="Sammensatt med feil mva-kode",
                parts=[
                    CompositePart(
                        type_code="salg_hoy_sats", gross_amount=Decimal("1000.00"), tax_code="3"
                    ),
                    CompositePart(
                        type_code="varekjop", gross_amount=Decimal("250.00"), tax_code="3"
                    ),
                ],
                created_by_user_id=user.id,
            )

        # Valid same-side custom purchase code succeeds on a purchase.
        ok = await recording.record_cash_flow(
            db,
            company=company,
            type_code="varekjop",
            occurred_on=date(2026, 4, 2),
            gross_amount=Decimal("1250.00"),
            description="Varekjøp med egendefinert kjøpskode",
            tax_code="K1",
            created_by_user_id=user.id,
        )
        assert ok.is_posted


# ---------------------------------------------------------------------------
# 2. summary.summarise: IB excluded from annual output_vat / input_vat
# ---------------------------------------------------------------------------


async def test_summary_excludes_opening_balance_from_annual_vat_but_keeps_vat_position(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "pass5-summary-ib")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Summary IB AS",
            first_financial_year=2026,
            vat_registered=True,
        )
        accounts = {
            a.account_number: a
            for a in await db.scalars(select(Account).where(Account.company_id == company.id))
        }
        ib_journal = Journal(
            company_id=company.id,
            journal_id=OPENING_JOURNAL_ID,
            description=OPENING_JOURNAL_DESCRIPTION,
            journal_type=OPENING_JOURNAL_TYPE,
        )
        db.add(ib_journal)
        await db.flush()

        # Opening balance carrying prior-year VAT balances on 2700 and 2710.
        ib_tx = Transaction(
            journal_id=ib_journal.id,
            transaction_id="2026-0001",
            financial_year=2026,
            period=1,
            transaction_date=date(2026, 1, 1),
            gl_posting_date=date(2026, 1, 1),
            description="Inngående balanse 2026",
            voucher_type="inngaende_balanse",
            created_by_user_id=user.id,
        )
        ib_tx.lines = [
            TransactionLine(
                record_id="1",
                account=accounts[BANK_ACCOUNT],
                description="IB bank",
                debit=Decimal("3000.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="2",
                account=accounts[INPUT_VAT_ACCOUNT],
                description="IB inngående mva",
                debit=Decimal("1000.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="3",
                account=accounts[OUTPUT_VAT_ACCOUNT],
                description="IB utgående mva",
                debit=Decimal("0.00"),
                credit=Decimal("4000.00"),
            ),
        ]
        posting.post(ib_tx)
        db.add(ib_tx)
        await db.flush()

        # Ordinary 2026 sale with 250 kr output VAT.
        await recording.record_cash_flow(
            db,
            company=company,
            type_code="salg_hoy_sats",
            occurred_on=date(2026, 2, 10),
            gross_amount=Decimal("1250.00"),
            description="Salg i februar",
            created_by_user_id=user.id,
        )

        result = await summary.summarise(db, company=company, financial_year=2026)
        # Annual VAT reflects only 2026 movements (250 output, 0 input), NOT IB.
        assert result.output_vat == Decimal("250.00")
        assert result.input_vat == Decimal("0.00")
        # Cumulative vat_position includes IB (4000 - 1000 = 3000) + 250 = 3250.
        assert result.vat_position == Decimal("3250.00")


# ---------------------------------------------------------------------------
# 3. first_year_change Case C: preserves user-chosen AccountGrouping overrides
# ---------------------------------------------------------------------------


async def test_change_first_financial_year_case_c_preserves_user_chosen_groupings(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "pass5-fy-grouping")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Grouping Case C AS",
            first_financial_year=2025,
            vat_registered=True,
        )
        # Customize 3000's grouping in 2025 with explicit user choice.
        acc_3000 = await db.scalar(
            select(Account).where(
                Account.company_id == company.id, Account.account_number == "3000"
            )
        )
        assert acc_3000 is not None
        grp_2025 = await db.scalar(
            select(AccountGrouping).where(
                AccountGrouping.account_id == acc_3000.id, AccountGrouping.financial_year == 2025
            )
        )
        assert grp_2025 is not None
        chosen_ts = utc_now()
        grp_2025.grouping_category = "annenDriftsinntekt"
        grp_2025.grouping_code = "3900"
        grp_2025.chosen_at = chosen_ts
        grp_2025.chosen_by_user_id = user.id

        # Add a 2026 budget (no FinancialYear(2026) exists yet) so books are
        # non-empty and Case C runs instead of Case A.
        db.add(Budget(company_id=company.id, financial_year=2026, name="Driftsbudsjett 2026"))
        await db.flush()

        moved = await first_year_change.change_first_financial_year(
            db, company=company, new_year=2026
        )
        assert moved == 2026

        grp_2026 = await db.scalar(
            select(AccountGrouping).where(
                AccountGrouping.account_id == acc_3000.id, AccountGrouping.financial_year == 2026
            )
        )
        assert grp_2026 is not None
        assert grp_2026.grouping_category == "annenDriftsinntekt"
        assert grp_2026.grouping_code == "3900"
        assert grp_2026.chosen_at is not None
        assert grp_2026.chosen_by_user_id == user.id


# ---------------------------------------------------------------------------
# 4. first_year_change._find_year_record_blocker: additional year/date models
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "expected_label"),
    [
        ("owned_security_acquired", "verdipapirer"),
        ("owned_security_disposed", "verdipapirer"),
        ("nav_refund_claim", "NAV-refusjoner"),
        ("supplier_prepayment", "leverandørforskudd"),
        ("supplier_prepayment_app", "leverandørforskudd"),
        ("supplier_cn_app", "leverandørfakturaer"),
        ("dividend_payout", "utbytteutbetalinger"),
        ("commerce_event", "handelshendelser"),
    ],
)
async def test_change_first_financial_year_blocked_by_additional_accounting_models(
    session_factory: async_sessionmaker[AsyncSession],
    kind: str,
    expected_label: str,
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, f"pass5-blk-{kind}")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name=f"Blocker {kind} AS",
            first_financial_year=2025,
            vat_registered=True,
        )
        # Ensure books are non-empty in 2026 so Case C triggers.
        db.add(Budget(company_id=company.id, financial_year=2026, name="2026"))
        await db.flush()

        accounts = {
            a.account_number: a
            for a in await db.scalars(select(Account).where(Account.company_id == company.id))
        }

        async def _make_2026_tx(ref: str) -> Transaction:
            journal = await db.scalar(
                select(Journal).where(
                    Journal.company_id == company.id, Journal.journal_id == CASH_JOURNAL_ID
                )
            )
            assert journal is not None
            tx = Transaction(
                journal_id=journal.id,
                transaction_id=f"2026-{ref}",
                financial_year=2026,
                period=1,
                transaction_date=date(2026, 1, 15),
                gl_posting_date=date(2026, 1, 15),
                description=f"Ref {ref}",
            )
            tx.lines = [
                TransactionLine(
                    record_id="1",
                    account=accounts[BANK_ACCOUNT],
                    description="Dr",
                    debit=Decimal("100.00"),
                    credit=Decimal("0.00"),
                ),
                TransactionLine(
                    record_id="2",
                    account=accounts["2050"],
                    description="Cr",
                    debit=Decimal("0.00"),
                    credit=Decimal("100.00"),
                ),
            ]
            posting.post(tx)
            db.add(tx)
            await db.flush()
            return tx

        if kind == "owned_security_acquired":
            db.add(
                OwnedSecurity(
                    company_id=company.id,
                    security_type="aksje",
                    name="Test Aksje AS",
                    quantity=Decimal("10"),
                    acquisition_cost=Decimal("10000.00"),
                    acquired_on=date(2025, 6, 1),
                )
            )
        elif kind == "owned_security_disposed":
            db.add(
                OwnedSecurity(
                    company_id=company.id,
                    security_type="aksje",
                    name="Solgt Aksje AS",
                    quantity=Decimal("0"),
                    acquisition_cost=Decimal("10000.00"),
                    acquired_on=date(2020, 1, 1),
                    disposed_on=date(2025, 11, 15),
                )
            )
        elif kind == "nav_refund_claim":
            emp = Employee(
                company_id=company.id,
                full_name="Ansatt Test",
                email="ansatt@example.no",
                fnr_encrypted=b"enc",
                fnr_hmac="0" * 64,
                fnr_masked="010190*****",
            )
            db.add(emp)
            await db.flush()
            db.add(
                NavRefundClaim(
                    company_id=company.id,
                    employee_id=emp.id,
                    kind="sykepenger",
                    period_from=date(2025, 10, 1),
                    period_to=date(2025, 10, 31),
                    booked_date=date(2026, 1, 5),
                    refund_amount=Decimal("25000.00"),
                    status="registrert",
                )
            )
        elif kind in ("supplier_prepayment", "supplier_prepayment_app", "supplier_cn_app"):
            supplier = Party(
                company_id=company.id,
                party_type=PartyType.LEVERANDOR,
                party_id="L-1",
                name="Lev AS",
                balance_account_id=accounts["2400"].id,
            )
            db.add(supplier)
            await db.flush()
            tx = await _make_2026_tx("0099")
            if kind == "supplier_prepayment":
                db.add(
                    SupplierPrepayment(
                        company_id=company.id,
                        party_id=supplier.id,
                        payment_date=date(2025, 12, 10),
                        amount=Decimal("500.00"),
                        description="Forskudd 2025",
                        voucher_id=tx.id,
                    )
                )
            elif kind == "supplier_prepayment_app":
                tx_inv = await _make_2026_tx("0100")
                prep = SupplierPrepayment(
                    company_id=company.id,
                    party_id=supplier.id,
                    payment_date=date(2026, 1, 2),
                    amount=Decimal("500.00"),
                    description="Forskudd 2026",
                    voucher_id=tx.id,
                )
                inv = SupplierInvoice(
                    company_id=company.id,
                    party_id=supplier.id,
                    invoice_number="INV-2026",
                    invoice_date=date(2026, 1, 5),
                    due_date=date(2026, 2, 5),
                    gross_amount=Decimal("500.00"),
                    description="Faktura",
                    transaction_pk=tx_inv.id,
                )
                db.add_all([prep, inv])
                await db.flush()
                db.add(
                    SupplierPrepaymentApplication(
                        company_id=company.id,
                        prepayment_id=prep.id,
                        supplier_invoice_id=inv.id,
                        applied_amount=Decimal("500.00"),
                        applied_date=date(2025, 12, 20),
                        voucher_id=tx.id,
                    )
                )
            else:
                tx_inv = await _make_2026_tx("0101")
                tx_cn = await _make_2026_tx("0102")
                inv = SupplierInvoice(
                    company_id=company.id,
                    party_id=supplier.id,
                    invoice_number="INV-1",
                    invoice_date=date(2026, 1, 5),
                    due_date=date(2026, 2, 5),
                    gross_amount=Decimal("500.00"),
                    description="Faktura",
                    transaction_pk=tx_inv.id,
                )
                cn = SupplierInvoice(
                    company_id=company.id,
                    party_id=supplier.id,
                    invoice_number="CN-1",
                    invoice_date=date(2026, 1, 6),
                    due_date=date(2026, 2, 6),
                    gross_amount=Decimal("500.00"),
                    description="Kreditnota",
                    is_credit_note=True,
                    transaction_pk=tx_cn.id,
                )
                db.add_all([inv, cn])
                await db.flush()
                db.add(
                    SupplierCreditNoteApplication(
                        company_id=company.id,
                        credit_note_id=cn.id,
                        supplier_invoice_id=inv.id,
                        applied_amount=Decimal("500.00"),
                        applied_date=date(2025, 12, 22),
                        voucher_id=tx.id,
                    )
                )
        elif kind == "dividend_payout":
            decision = DividendDecision(
                company_id=company.id,
                fiscal_year=2026,
                decision_date=date(2026, 5, 1),
                kind="ordinaert",
                total_amount=Decimal("10000.00"),
            )
            db.add(decision)
            await db.flush()
            db.add(
                DividendPayout(
                    company_id=company.id,
                    decision_id=decision.id,
                    paid_on=date(2025, 12, 15),
                    amount=Decimal("10000.00"),
                )
            )
        elif kind == "commerce_event":
            conn = CommerceConnection(
                company_id=company.id,
                public_id="pub-pass5-1",
                provider="test_pos",
                display_name="Test POS",
            )
            db.add(conn)
            await db.flush()
            db.add(
                CommerceEvent(
                    company_id=company.id,
                    connection_id=conn.id,
                    provider="test_pos",
                    external_event_id="evt-2025-1",
                    event_kind="daily_sales",
                    event_date=date(2025, 11, 20),
                )
            )
        await db.flush()

        with pytest.raises(FirstFinancialYearEntriesExistError, match=expected_label):
            await first_year_change.change_first_financial_year(db, company=company, new_year=2026)


async def test_owned_security_acquired_before_old_first_year_does_not_block_trimming(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Historical holdings acquired prior to old_first_year do not falsely block Case C."""
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "pass5-hist-sec")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Historical Sec AS",
            first_financial_year=2025,
            vat_registered=True,
        )
        db.add(Budget(company_id=company.id, financial_year=2026, name="2026"))
        db.add(
            OwnedSecurity(
                company_id=company.id,
                security_type="aksje",
                name="Gammel Aksje AS",
                quantity=Decimal("5"),
                acquisition_cost=Decimal("5000.00"),
                acquired_on=date(2020, 3, 1),
            )
        )
        await db.flush()

        moved = await first_year_change.change_first_financial_year(
            db, company=company, new_year=2026
        )
        assert moved == 2026


# ---------------------------------------------------------------------------
# 5. bank_accounts.update_bank_account: deferred GL fallback + null GL mapping
# ---------------------------------------------------------------------------


async def test_update_bank_account_to_broker_uses_provisioned_1961_fallback_and_handles_null_gl(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "pass5-bank-fallback")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Megler Test AS",
            first_financial_year=2026,
            bank_account="15062033158",
        )
        # First broker account occupies account="1960" and GL "1960".
        broker1 = await bank_accounts.add_bank_account(
            db,
            company=company,
            account="",
            account_kind=BankAccountKind.AKSJEMEGLER.value,
            label="Nordnet",
        )
        assert broker1.account == "1960"
        assert broker1.ledger_account_number == "1960"

        # Add a second Norwegian account (non-primary, default GL None -> 1920).
        second_no = await bank_accounts.add_bank_account(
            db,
            company=company,
            account="12345678903",
            account_kind=BankAccountKind.NORSK_BANK.value,
            label="Sekundær",
        )
        assert second_no.ledger_account_number is None

        # Converting second_no to aksjemegler with blank account="" and explicit
        # ledger_account_number=None must provision 1961 and set account="1961"
        # instead of colliding with "1960" or leaving ledger_account_number=None.
        updated = await bank_accounts.update_bank_account(
            db,
            company=company,
            bank_account_pk=second_no.id,
            account="",
            account_kind=BankAccountKind.AKSJEMEGLER.value,
            label="DNB Markets",
            ledger_account_number=None,
        )
        assert updated.ledger_account_number == "1961"
        assert updated.account == "1961"


# ---------------------------------------------------------------------------
# 6. NUL-byte sanitization across owned write paths & list_cash_flows int32
# ---------------------------------------------------------------------------


async def test_nul_bytes_sanitized_across_owned_domains_and_list_cash_flows_int32_guard(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    storage = LocalDocumentStorage(tmp_path / "blobs")
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "pass5-nul")
        company = await companies.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Nul Test AS",
            first_financial_year=2026,
            vat_registered=True,
        )

        # 6a. dokumentarkiv: NUL-only title on upload falls back cleanly; PATCH rejects.
        doc = await dokumentarkiv_service.upload_document(
            db,
            storage,
            company=company,
            content=PDF_BYTES,
            filename="avtale.pdf",
            title="\x00   ",
            party_id=None,
            loan_id=None,
            contract_id=None,
            uploaded_by_user_id=user.id,
        )
        assert doc.title == "avtale"
        assert "\x00" not in doc.title

        with pytest.raises(InvalidArchiveDocumentError):
            await dokumentarkiv_service.update_document(
                db, company=company, document_id=doc.id, title="\x00\x00"
            )
        renamed = await dokumentarkiv_service.update_document(
            db, company=company, document_id=doc.id, title="Leie\x00avtale 2026"
        )
        assert renamed.title == "Leieavtale 2026"

        # 6b. period_locks: lock note strips NUL; NUL-only unlock reason rejected.
        locked = await period_locks.lock_month(
            db, company=company, year=2026, month=1, user_id=user.id, note="MVA\x00 levert"
        )
        assert locked.reason == "MVA levert"
        with pytest.raises(UnlockReasonRequiredError):
            await period_locks.unlock_month(
                db, company=company, year=2026, month=1, reason="\x00   \x00", user_id=user.id
            )
        unlocked = await period_locks.unlock_month(
            db, company=company, year=2026, month=1, reason="Rette\x00 bilag", user_id=user.id
        )
        assert unlocked.reason == "Rette bilag"

        # 6c. recording + bilag attachment removal + bilag.context strip NUL.
        tx = await recording.record_cash_flow(
            db,
            company=company,
            type_code="varekjop",
            occurred_on=date(2026, 2, 1),
            gross_amount=Decimal("250.00"),
            description="Kjøp\x00 av varer",
            created_by_user_id=user.id,
        )
        assert tx.description == "Kjøp av varer"
        assert all("\x00" not in ln.description for ln in tx.lines)

        att = await bilag_service.attach_document(
            db,
            storage,
            company=company,
            transaction=tx,
            content=PDF_BYTES,
            filename="kvittering.pdf",
            uploaded_by_user_id=user.id,
        )
        removed = await bilag_service.remove_attachment(
            db,
            company=company,
            attachment_id=att.id,
            removed_by_user_id=user.id,
            reason="Feil\x00 kvittering",
        )
        assert removed.removed_reason == "Feil kvittering"

        ctx = await bilag_context.save_voucher_context(
            db,
            company=company,
            transaction=tx,
            internal_note="Internt\x00 notat",
        )
        assert ctx is not None
        assert ctx.human_note == "Internt notat"

        # 6d. settlements strips NUL.
        payout = await settlements.record_liability_payout(
            db,
            company=company,
            debit_account_number="2930",
            occurred_on=date(2026, 2, 2),
            amount=Decimal("100.00"),
            description="Lønns\x00utbetaling",
            created_by_user_id=user.id,
        )
        assert payout.description == "Lønnsutbetaling"

        # 6e. manuelt_bilag rejects NUL-only explanation and strips NUL on post/reverse.
        nul_review = await manual_service.review(
            db,
            company=company,
            entry=VoucherInput(
                occurred_on=date(2026, 2, 3),
                description="\x00",
                explanation="\x00" * 20,
                lines=[
                    LineInput(account_number="6800", debit=Decimal("100.00")),
                    LineInput(account_number="2050", credit=Decimal("100.00")),
                ],
            ),
            today=date(2026, 2, 3),
        )
        codes = {f.code for f in nul_review.findings}
        assert "mangler_tekst" in codes
        assert "mangler_begrunnelse" in codes

        man_tx = await manual_service.post_voucher(
            db,
            company=company,
            entry=VoucherInput(
                occurred_on=date(2026, 2, 3),
                description="Ompost\x00ering",
                explanation="Korreksjon\x00 av kontobruk i februar",
                lines=[
                    LineInput(
                        account_number="6800",
                        debit=Decimal("100.00"),
                        description="Linje\x00 tekst",
                    ),
                    LineInput(account_number="2050", credit=Decimal("100.00")),
                ],
            ),
            today=date(2026, 2, 3),
            created_by_user_id=user.id,
        )
        assert man_tx.description == "Ompostering"
        assert all("\x00" not in ln.description for ln in man_tx.lines)

        with pytest.raises(InvalidManualVoucherError):
            await manual_service.reverse_voucher(
                db,
                company=company,
                voucher_pk=man_tx.id,
                explanation="\x00" * 20,
                created_by_user_id=user.id,
            )

        # 6f. views.list_cash_flows short-circuits out-of-int32 party_pk.
        for bad_party_pk in (0, -5, 10**12):
            assert await views.list_cash_flows(db, company=company, party_pk=bad_party_pk) == []
