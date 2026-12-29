"""Regression tests for be-ledger-core deep audit (pass 3).

Covers:
1. PostgreSQL ``int4`` / ``BIGINT`` overflow guards across company, voucher,
   bank-account, bilag attachment, manual-voucher, dokumentarkiv, and audit-log
   lookups and pagination offsets.
2. Deterministic ``record_id`` ordering and basis selection in ``views.py``
   (``describe``, ``_describe_composite``, ``_describe_receivable_adjustment``)
   plus accurate ``forholdsmessig_mva`` and ``fiskerioppgjor`` reversal/describe
   handling (including non-bank 2400/1500 contra accounts).
3. Blocking ``PUT /cashflow/{id}`` (``replacing=True``) on ``kontooverforing``
   and ``firmakort_oppgjor`` while still allowing ``POST .../reversal``.
4. ``vouchers.py::list_vouchers`` rejecting disjoint ``fra_dato``/``til_dato``
   outside ``aar``/``maaned`` and normalizing whitespace-only ``konto``/``journal``.
5. ``bank_accounts.py`` auto-provisioning a ``1960``-series GL account (with
   ``created_date``) when converting ``norsk_bank`` to an external account kind,
   and catching ``IntegrityError`` before ``_make_primary`` flushes.
6. ``first_year_change.py`` blocking year shifts when ``CardTransaction``,
   ``StockMovement``, ``DonorGift``, ``ShareEvent``, ``CompanyLoanEvent``,
   ``SecurityTransaction``, ``EmployeeTaxCard``, or ``DocumentYearSeries`` exist.
7. ``manuelt_bilag/views.py::_lines`` preserving ``vat_only`` (code 14/15)
   basis lines on ``2710`` without dropping or doubling them.
8. ``settlements.py::record_liability_payout`` stripping ``debit_account_number``
   and refusing self-offsetting payouts.
9. ``bilag/context.py::upsert_sales_document_context`` preserving non-manual
   ``entry_source`` on follow-up manual edits, and ``companies.create_company``
   stripping whitespace on ``organisation_form``.
10. ``allocation.py::_trade`` enforcing border-VAT invariants for
    ``mva_innforsel`` and ``refusjon_mva_innforsel`` (refusing non-``vat_only``
    tax codes and ``account_number`` overrides across ``/cashflow`` and
    ``/cashflow/sammensatt``).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from myntos.aksjonaer.models import ShareClass, ShareEvent
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.bilag import context as bilag_context
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.context_models import EntryContextSource
from myntos.domain.bilag.errors import AttachmentNotFoundError
from myntos.domain.faktura.models import (
    DocumentType,
    DocumentYearSeries,
    InvoiceStatus,
    SalesDocument,
)
from myntos.domain.firmakort.models import CardTransaction, CorporateCard
from myntos.domain.forening.models import DonorGift
from myntos.domain.identity.models import Organization, User
from myntos.domain.laan.models import CompanyLoan, CompanyLoanEvent
from myntos.domain.lager.models import StockMovement, Warehouse
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    CASH_JOURNAL_ID,
    INPUT_VAT_ACCOUNT,
    TAX_JOURNAL_ID,
    VERDIPAPIR_TRANSFER_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import (
    BankAccountNotFoundError,
    DuplicateBankAccountError,
    DuplicateCompanyError,
    FirstFinancialYearEntriesExistError,
    InvalidAccountNumberError,
    VoucherNotFoundError,
)
from myntos.domain.ledger.models import (
    Account,
    DimensionType,
    DimensionValue,
    Journal,
    Party,
    PartyType,
    TaxCode,
    Transaction,
    TransactionLine,
    TransactionLineAnalysis,
)
from myntos.domain.ledger.service import bank_accounts, settlements
from myntos.domain.ledger.service.views import describe
from myntos.domain.lonn.models import Employee
from myntos.domain.lonn.tax_card_models import EmployeeTaxCard
from myntos.domain.manuelt_bilag import views as manual_views
from myntos.domain.produkter.models import Product
from myntos.domain.verdipapirer.models import OwnedSecurity, SecurityTransaction
from tests.conftest import register, write

ORGNR = "910000004"
HUGE_ID = 99_999_999_999_999_999_999
PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<< /Title (Test) >>\nendobj\ntrailer\n<<>>\n%%EOF\n"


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
    email: str = "pass3@example.no",
    year: int = 2026,
    organisation_form: str = "AS",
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
            "name": "Revisjon Pass 3 AS",
            "first_financial_year": year,
            "organisation_form": organisation_form,
            "vat_registered": True,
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


# --- 1. PostgreSQL int4 / BIGINT overflow guards -----------------------------


def test_huge_int32_ids_and_offsets_never_cause_500_across_owned_routes(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="int32@example.no")["id"]

    # Company path id > int32 -> 404 (not Postgres int4 DataError 500).
    assert client.get(f"/api/v1/companies/{HUGE_ID}").status_code == 404
    assert client.get("/api/v1/companies/0").status_code == 404

    # Bilag voucher id & offset bounds.
    assert client.get(f"/api/v1/companies/{cid}/bilag/{HUGE_ID}").status_code == 404
    assert client.get(f"/api/v1/companies/{cid}/bilag/0").status_code == 404
    assert (
        client.get(
            f"/api/v1/companies/{cid}/bilag", params={"aar": 2026, "fra": HUGE_ID}
        ).status_code
        == 422
    )

    # Audit log offset bound prevents Postgres BIGINT overflow in limit(offset + limit).
    assert (
        client.get(f"/api/v1/companies/{cid}/hendelseslogg", params={"offset": HUGE_ID}).status_code
        == 422
    )

    # Manual voucher id & huge party_id / corrects_id bounds.
    assert client.get(f"/api/v1/companies/{cid}/manuelt-bilag/{HUGE_ID}").status_code == 404
    review = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag/kontroll",
        json={
            "occurred_on": "2026-04-01",
            "description": "Test stor party id",
            "explanation": "Tester at altfor stor party_id gir funn og ikke databasefeil.",
            "lines": [
                {
                    "account_number": "1500",
                    "debit": "100.00",
                    "credit": "0.00",
                    "party_id": HUGE_ID,
                },
                {"account_number": "3000", "debit": "0.00", "credit": "100.00"},
            ],
        },
    )
    assert review.status_code == 200, review.text
    assert review.json()["postable"] is False
    assert any(f["code"] == "ukjent_part" for f in review.json()["findings"])

    review_bad_corrects = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag/kontroll",
        json={
            "occurred_on": "2026-04-01",
            "description": "Test stor corrects_id",
            "explanation": "Tester at altfor stor corrects_id gir 404.",
            "corrects_id": HUGE_ID,
            "lines": [
                {"account_number": "6800", "debit": "100.00", "credit": "0.00"},
                {"account_number": "6300", "debit": "0.00", "credit": "100.00"},
            ],
        },
    )
    assert review_bad_corrects.status_code == 404, review_bad_corrects.text

    # Dokumentarkiv id, filter ids, link ids, and offset bounds.
    assert client.get(f"/api/v1/companies/{cid}/dokumentarkiv/{HUGE_ID}").status_code == 404
    assert client.get(f"/api/v1/companies/{cid}/dokumentarkiv/{HUGE_ID}/fil").status_code == 404
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/dokumentarkiv/{HUGE_ID}",
            json={"title": "Ny tittel"},
        ).status_code
        == 404
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/dokumentarkiv/{HUGE_ID}").status_code
        == 404
    )
    listed = client.get(f"/api/v1/companies/{cid}/dokumentarkiv", params={"party_id": HUGE_ID})
    assert listed.status_code == 200 and listed.json() == []
    assert (
        client.get(f"/api/v1/companies/{cid}/dokumentarkiv", params={"offset": HUGE_ID}).status_code
        == 422
    )
    for field in ("party_id", "loan_id", "contract_id"):
        up = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/dokumentarkiv",
            files={"file": ("avtale.pdf", PDF_BYTES, "application/pdf")},
            data={field: str(HUGE_ID)},
        )
        assert up.status_code == 404, f"{field}: {up.text}"


async def test_domain_lookups_short_circuit_out_of_int32_ids(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "int32-dom")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="Int32 Domain AS",
            first_financial_year=2026,
        )
        for bad_id in (0, -5, HUGE_ID):
            with pytest.raises(VoucherNotFoundError):
                await ledger_service.get_voucher(db, company=company, voucher_pk=bad_id)
            with pytest.raises(BankAccountNotFoundError):
                await ledger_service.get_bank_account(db, company=company, bank_account_pk=bad_id)
            with pytest.raises(AttachmentNotFoundError):
                await bilag_service.get_attachment(db, company=company, attachment_id=bad_id)
            with pytest.raises(VoucherNotFoundError):
                await ledger_service.record_cash_flow(
                    db,
                    company=company,
                    type_code="varekjop",
                    occurred_on=date(2026, 4, 1),
                    gross_amount=Decimal("100.00"),
                    description="Test",
                    corrects_pk=bad_id,
                )


# --- 2. views.py deterministic ordering & forholdsmessig_mva / fiskerioppgjor


def test_describe_is_deterministic_on_unsorted_non_deductible_reverse_charge_and_transfer() -> None:
    acc_1920 = Account(account_number="1920", description="Bankinnskudd")
    acc_1900 = Account(account_number="1900", description="Kontanter")
    acc_6810 = Account(account_number="6810", description="Datakostnad")
    acc_2700 = Account(account_number="2700", description="Utgående mva")
    tax_87 = TaxCode(
        code="87", description="Innførsel tjenester uten fradrag", standard_tax_code="87"
    )
    party = Party(id=7, party_type=PartyType.LEVERANDOR, party_id="L1", name="Foreign SaaS Inc")
    dim_type = DimensionType(id=1, code="AVD", description="Avdeling")
    dim_val = DimensionValue(id=42, dimension_type_id=1, value="10", description="Drift")
    dim_val.dimension_type = dim_type

    basis_line = TransactionLine(
        record_id="2",
        account=acc_6810,
        party=party,
        description="SaaS-lisens",
        debit=Decimal("1000.00"),
        credit=Decimal("0.00"),
        tax_code=tax_87,
        tax_rate=Decimal("0.250000"),
        tax_base=Decimal("1000.00"),
        debit_tax_amount=Decimal("250.00"),
        credit_tax_amount=Decimal("0.00"),
        entry_type="datakostnad",
        analysis=[
            TransactionLineAnalysis(
                dimension_value_id=42, amount=Decimal("1000.00"), dimension_value=dim_val
            )
        ],
    )
    nondeductible_vat_cost_line = TransactionLine(
        record_id="4",
        account=acc_6810,
        description="Ikke fradragsberettiget innførselsmva, kode 87",
        debit=Decimal("250.00"),
        credit=Decimal("0.00"),
    )
    vat_line = TransactionLine(
        record_id="3",
        account=acc_2700,
        description="Beregnet mva ved innførsel, kode 87",
        debit=Decimal("0.00"),
        credit=Decimal("250.00"),
    )
    payment_line = TransactionLine(
        record_id="1",
        account=acc_1920,
        description="SaaS-lisens",
        debit=Decimal("0.00"),
        credit=Decimal("1000.00"),
    )

    tx = Transaction(
        id=10,
        transaction_id="2026-0010",
        financial_year=2026,
        period=4,
        transaction_date=date(2026, 4, 1),
        gl_posting_date=date(2026, 4, 1),
        description="SaaS-lisens",
        voucher_type="datakostnad",
    )
    # Put secondary non-deductible cost line BEFORE the true basis line to simulate
    # arbitrary PostgreSQL selectinload heap order.
    tx.lines = [nondeductible_vat_cost_line, vat_line, basis_line, payment_line]

    view = describe(tx)
    assert view is not None
    assert view.gross_amount == Decimal("1000.00")
    assert view.net_amount == Decimal("1000.00")
    assert view.vat_amount == Decimal("250.00")
    assert view.tax_code == "87"
    assert view.party_id == 7
    assert view.party_name == "Foreign SaaS Inc"
    assert view.dimension_value_ids == (42,)

    # Transfer 1920 <-> 1900 stays deterministic even when lines arrive reversed.
    tx_transfer = Transaction(
        id=11,
        transaction_id="2026-0011",
        financial_year=2026,
        period=4,
        transaction_date=date(2026, 4, 2),
        gl_posting_date=date(2026, 4, 2),
        description="Kontantinnskudd",
        voucher_type="kontooverforing",
    )
    tx_transfer.lines = [
        TransactionLine(
            record_id="2",
            account=acc_1900,
            description="Overført til 1920",
            debit=Decimal("0.00"),
            credit=Decimal("500.00"),
        ),
        TransactionLine(
            record_id="1",
            account=acc_1920,
            description="Innskudd fra 1900",
            debit=Decimal("500.00"),
            credit=Decimal("0.00"),
        ),
    ]
    t_view = describe(tx_transfer)
    assert t_view is not None
    assert t_view.direction is CashFlowDirection.INN
    assert t_view.payment_account == "1920"
    assert t_view.account_number == "1900"


async def test_forholdsmessig_mva_and_fiskerioppgjor_reverse_cleanly_including_non_bank_contra(
    client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    cid = _setup_company(client, email="skatt-ekstra-rev@example.no")["id"]

    async with session_factory() as db:
        from myntos.domain.ledger.models import Company

        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        accounts = await ledger_service._accounts_by_number(db, comp)
        journal = Journal(
            company_id=comp.id,
            journal_id=TAX_JOURNAL_ID,
            description="Diverse regnskapsbilag",
            journal_type="diverse",
        )
        db.add(journal)
        await db.flush()

        # 1. forholdsmessig_mva booked against 2400 (non-bank contra) with split 6800 + 2710.
        prop_tx = Transaction(
            journal_id=journal.id,
            transaction_id="2026-0001",
            financial_year=2026,
            period=4,
            transaction_date=date(2026, 4, 10),
            gl_posting_date=date(2026, 4, 10),
            description="Forholdsmessig mva 50 %",
            voucher_type="forholdsmessig_mva",
        )
        prop_tx.lines = [
            TransactionLine(
                record_id="1",
                account=accounts["6800"],
                description="Fradragsberettiget del",
                debit=Decimal("500.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="2",
                account=accounts["2710"],
                description="Inngående mva",
                debit=Decimal("125.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="3",
                account=accounts["6800"],
                description="Ikke-fradragsberettiget del",
                debit=Decimal("625.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="4",
                account=accounts["2400"],
                description="Motkonto 2400",
                debit=Decimal("0.00"),
                credit=Decimal("1250.00"),
            ),
        ]
        from myntos.domain.ledger import posting

        posting.post(prop_tx)
        db.add(prop_tx)

        # 2. fiskerioppgjor with sales + VAT + deduction + 1920 payout.
        fish_tx = Transaction(
            journal_id=journal.id,
            transaction_id="2026-0002",
            financial_year=2026,
            period=4,
            transaction_date=date(2026, 4, 11),
            gl_posting_date=date(2026, 4, 11),
            description="Fiskerioppgjør Norges Råfisklag",
            voucher_type="fiskerioppgjor",
        )
        fish_tx.lines = [
            TransactionLine(
                record_id="1",
                account=accounts["3000"],
                description="Fangstsalg",
                debit=Decimal("0.00"),
                credit=Decimal("50000.00"),
            ),
            TransactionLine(
                record_id="2",
                account=accounts["2700"],
                description="Utgående mva 11,11 %",
                debit=Decimal("0.00"),
                credit=Decimal("5555.00"),
            ),
            TransactionLine(
                record_id="3",
                account=accounts["4000"],
                description="Lagsavgift",
                debit=Decimal("5000.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="4",
                account=accounts["1920"],
                description="Netto utbetaling",
                debit=Decimal("50555.00"),
                credit=Decimal("0.00"),
            ),
        ]
        posting.post(fish_tx)
        db.add(fish_tx)
        await db.commit()
        prop_id = prop_tx.id
        fish_id = fish_tx.id

    rev_prop = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{prop_id}/reversal")
    assert rev_prop.status_code == 201, rev_prop.text
    p_body = rev_prop.json()
    assert p_body["gross_amount"] == "1250.00"
    assert p_body["vat_amount"] == "125.00"
    assert p_body["net_amount"] == "1125.00"
    assert p_body["payment_account"] == "2400"

    rev_fish = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{fish_id}/reversal")
    assert rev_fish.status_code == 201, rev_fish.text
    f_body = rev_fish.json()
    assert Decimal(f_body["vat_amount"]) == Decimal("5555.00")
    assert Decimal(f_body["net_amount"]) + Decimal(f_body["vat_amount"]) == Decimal(
        f_body["gross_amount"]
    )
    assert f_body["payment_account"] == "1920"


# --- 3. Block PUT /cashflow/{id} on kontooverforing and firmakort_oppgjor ----


async def test_replacing_kontooverforing_and_firmakort_oppgjor_is_refused(
    client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    cid = _setup_company(client, email="block-replace@example.no")["id"]
    from myntos.domain.ledger import posting
    from myntos.domain.ledger.models import Company

    async with session_factory() as db:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        accounts = await ledger_service._accounts_by_number(db, comp)
        journal = await db.scalar(
            select(Journal).where(
                Journal.company_id == comp.id, Journal.journal_id == CASH_JOURNAL_ID
            )
        )
        assert journal is not None

        transfer_tx = Transaction(
            journal_id=journal.id,
            transaction_id="2026-0001",
            financial_year=2026,
            period=4,
            transaction_date=date(2026, 4, 5),
            gl_posting_date=date(2026, 4, 5),
            description="Overføring mellom egne kontoer",
            voucher_type=VERDIPAPIR_TRANSFER_VOUCHER_TYPE,
        )
        transfer_tx.lines = [
            TransactionLine(
                record_id="1", account=accounts["1900"], description="Inn", debit=Decimal("1000.00")
            ),
            TransactionLine(
                record_id="2",
                account=accounts["1920"],
                description="Ut",
                credit=Decimal("1000.00"),
            ),
        ]
        posting.post(transfer_tx)
        db.add(transfer_tx)

        card_tx = Transaction(
            journal_id=journal.id,
            transaction_id="2026-0002",
            financial_year=2026,
            period=4,
            transaction_date=date(2026, 4, 6),
            gl_posting_date=date(2026, 4, 6),
            description="Kortoppgjør firmakort",
            voucher_type="firmakort_oppgjor",
        )
        card_tx.lines = [
            TransactionLine(
                record_id="1",
                account=accounts["2385"],
                description="Kortoppgjør",
                debit=Decimal("2500.00"),
            ),
            TransactionLine(
                record_id="2",
                account=accounts["1920"],
                description="Kortoppgjør",
                credit=Decimal("2500.00"),
            ),
        ]
        posting.post(card_tx)
        db.add(card_tx)
        await db.commit()
        transfer_id, card_id = transfer_tx.id, card_tx.id

    for vid in (transfer_id, card_id):
        put_resp = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/cashflow/{vid}",
            json={
                "type_code": "varekjop",
                "occurred_on": "2026-04-06",
                "gross_amount": "1000.00",
                "description": "Forsøk på erstatning",
            },
        )
        assert put_resp.status_code == 409, put_resp.text
        assert put_resp.json()["code"] == "cannot_reverse_here"

        # Plain reversal via POST .../reversal remains allowed.
        rev_resp = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{vid}/reversal")
        assert rev_resp.status_code == 201, rev_resp.text


# --- 4. vouchers.py disjoint date range & whitespace konto/journal -----------


def test_bilag_endpoint_rejects_disjoint_dates_and_ignores_blank_konto_and_journal(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="bilag-disjoint@example.no")["id"]
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2026-03-10",
            "gross_amount": "1250.00",
            "description": "Salg mars",
        },
    )
    assert posted.status_code == 201, posted.text

    # Disjoint fra_dato after maaned=3 -> 422 invalid_report_period.
    disjoint_month = client.get(
        f"/api/v1/companies/{cid}/bilag",
        params={"aar": 2026, "maaned": 3, "fra_dato": "2026-05-01"},
    )
    assert disjoint_month.status_code == 422, disjoint_month.text
    assert disjoint_month.json()["code"] == "invalid_report_period"

    # Disjoint fra_dato in next year -> 422 (never leaks 2027 P&L balance as 2026!).
    disjoint_year = client.get(
        f"/api/v1/companies/{cid}/bilag",
        params={"aar": 2026, "konto": "3000", "fra_dato": "2027-01-15"},
    )
    assert disjoint_year.status_code == 422, disjoint_year.text
    assert disjoint_year.json()["code"] == "invalid_report_period"

    # Whitespace-only konto and journal are treated as unfiltered.
    blank_filters = client.get(
        f"/api/v1/companies/{cid}/bilag",
        params={"aar": 2026, "konto": "   ", "journal": "   "},
    )
    assert blank_filters.status_code == 200, blank_filters.text
    assert blank_filters.json()["total_count"] == 1
    assert blank_filters.json()["account_number"] is None


# --- 5. bank_accounts.py kind switch 1960 auto-provision & IntegrityError ----


def test_patch_bank_account_kind_to_broker_auto_provisions_1960_gl_account(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="bank-kind-switch@example.no")["id"]
    # Add a second Norwegian account (non-primary, ledger_account_number=None -> 1920).
    added = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "12345678903", "label": "Konto 2"},
    )
    assert added.status_code == 201, added.text
    sec = next(a for a in added.json()["bank_accounts"] if a["label"] == "Konto 2")
    assert sec["ledger_account_number"] is None

    # Convert it to aksjemegler without specifying ledger_account_number -> auto 1960!
    switched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{sec['id']}",
        json={
            "account_kind": "aksjemegler",
            "account": "NORDNET-99",
            "label": "Nordnet Depot",
        },
    )
    assert switched.status_code == 200, switched.text
    updated = next(a for a in switched.json()["bank_accounts"] if a["id"] == sec["id"])
    assert updated["account_kind"] == "aksjemegler"
    assert updated["ledger_account_number"] == "1960"

    # The auto-created 1960 account is marked is_bank_account=True with created_date set.
    chart = client.get(f"/api/v1/companies/{cid}/kontoplan", params={"aar": 2026})
    assert chart.status_code == 200, chart.text
    acc_1960 = next(a for a in chart.json()["accounts"] if a["number"] == "1960")
    assert acc_1960["is_bank_account"] is True
    assert acc_1960["created_date"] is not None


async def test_update_bank_account_catches_integrity_error_before_make_primary(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "bank-race")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="BankRace AS",
            first_financial_year=2026,
            bank_account="15062033158",
        )
        second = await bank_accounts.add_bank_account(
            db, company=company, account="12345678903", label="Nr 2"
        )
        second_id = second.id
        await db.commit()

        # Simulate a stale in-memory duplicate check so the DB unique index fires
        # during combined account + is_primary=True update AND during add_bank_account.
        # Both savepoints must roll back cleanly without poisoning the outer session.
        monkeypatch.setattr(bank_accounts, "_held_by", lambda *_args, **_kwargs: False)
        with pytest.raises(DuplicateBankAccountError):
            await bank_accounts.update_bank_account(
                db,
                company=company,
                bank_account_pk=second_id,
                account="15062033158",
                is_primary=True,
            )
        # Outer session must still be healthy (no PendingRollbackError).
        still_there = await bank_accounts.get_bank_account(
            db, company=company, bank_account_pk=second_id
        )
        assert still_there.account == "12345678903"

        with pytest.raises(DuplicateBankAccountError):
            await bank_accounts.add_bank_account(
                db, company=company, account="15062033158", label="Duplikat"
            )
        # Outer session remains healthy and no stale duplicate was appended.
        await db.refresh(company, attribute_names=["bank_accounts"])
        assert len(company.bank_accounts) == 2

        # Same savepoint integrity guarantee for update_company_profile on duplicate orgnr.
        other = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr="910000012",
            name="OtherRace AS",
            first_financial_year=2026,
        )
        other_id = other.id
        await db.commit()
        with pytest.raises(DuplicateCompanyError):
            await ledger_service.update_company_profile(db, company=other, orgnr=ORGNR)
        # Outer session must remain usable after the savepoint rollback.
        checked, _role = await ledger_service.get_company_for_user(
            db, company_id=other_id, user_id=user.id
        )
        assert checked.orgnr == "910000012"


# --- 6. first_year_change.py additional year/date blockers -------------------


async def test_change_first_financial_year_blocked_by_all_additional_year_models(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "fy-extra-blockers")
        orgnrs = [
            "910000004",
            "910000012",
            "910000020",
            "910000039",
            "910000047",
            "910000055",
            "910000063",
            "910000071",
        ]

        async def _make(idx: int, name: str) -> Any:
            return await ledger_service.create_company(
                db,
                organization=org,
                created_by_user_id=user.id,
                orgnr=orgnrs[idx],
                name=name,
                first_financial_year=2025,
            )

        # 1. CardTransaction
        c0 = await _make(0, "CardBlocker AS")
        card = CorporateCard(
            company_id=c0.id, card_name="Firmakort", holder_name="Kari", last_four="1234"
        )
        db.add(card)
        await db.flush()
        db.add(
            CardTransaction(
                company_id=c0.id,
                card_id=card.id,
                tx_date=date(2025, 11, 10),
                merchant="SAS",
                description="Fly",
                amount=Decimal("1500.00"),
                dedup_hash="a" * 64,
            )
        )
        await db.flush()
        with pytest.raises(FirstFinancialYearEntriesExistError, match="firmakorttransaksjoner"):
            await ledger_service.change_first_financial_year(db, company=c0, new_year=2026)

        # 2. StockMovement
        c1 = await _make(1, "MoveBlocker AS")
        wh = Warehouse(company_id=c1.id, code="HOVED", name="Hovedlager")
        prod = Product(
            company_id=c1.id,
            product_number="P-1",
            name="Vare A",
            unit_price=Decimal("100.00"),
        )
        db.add_all([wh, prod])
        await db.flush()
        db.add(
            StockMovement(
                company_id=c1.id,
                warehouse_id=wh.id,
                product_id=prod.id,
                movement_kind="mottak",
                quantity_delta=Decimal("5.000"),
                unit_cost=Decimal("50.00"),
                moved_on=date(2025, 10, 1),
            )
        )
        await db.flush()
        with pytest.raises(FirstFinancialYearEntriesExistError, match="lagerbevegelser"):
            await ledger_service.change_first_financial_year(db, company=c1, new_year=2026)

        # 3. DonorGift
        c2 = await _make(2, "GiftBlocker Forening")
        db.add(
            DonorGift(
                company_id=c2.id,
                donor_name="Ola Nordmann",
                gift_date=date(2025, 12, 1),
                amount_nok=Decimal("1000.00"),
            )
        )
        await db.flush()
        with pytest.raises(FirstFinancialYearEntriesExistError, match="gaver"):
            await ledger_service.change_first_financial_year(db, company=c2, new_year=2026)

        # 4. ShareEvent
        c3 = await _make(3, "ShareBlocker AS")
        sclass = ShareClass(
            company_id=c3.id,
            name="A-aksjer",
            opening_year=2025,
            opening_par_value=Decimal("10.00"),
        )
        db.add(sclass)
        await db.flush()
        db.add(
            ShareEvent(
                company_id=c3.id,
                share_class_id=sclass.id,
                event_type="stiftelse",
                event_date=date(2025, 1, 15),
                total_shares=100,
            )
        )
        await db.flush()
        with pytest.raises(FirstFinancialYearEntriesExistError, match="aksjonærhendelser"):
            await ledger_service.change_first_financial_year(db, company=c3, new_year=2026)

        # 5. CompanyLoanEvent
        c4 = await _make(4, "LoanBlocker AS")
        loan = CompanyLoan(
            company_id=c4.id,
            name="Banklån",
            lender_name="DNB",
            loan_type="banklaan",
            principal_amount=Decimal("100000.00"),
            annual_interest_rate=Decimal("5.00"),
            repayment_type="fleksibelt",
            start_date=date(2025, 6, 1),
            liability_account_number="2220",
            interest_account_number="8150",
        )
        db.add(loan)
        await db.flush()
        db.add(
            CompanyLoanEvent(
                company_id=c4.id,
                loan_id=loan.id,
                event_type="utbetaling",
                event_date=date(2025, 6, 1),
                principal_amount=Decimal("100000.00"),
                interest_amount=Decimal("0.00"),
                fee_amount=Decimal("0.00"),
                total_amount=Decimal("100000.00"),
            )
        )
        await db.flush()
        with pytest.raises(FirstFinancialYearEntriesExistError, match="lånehendelser"):
            await ledger_service.change_first_financial_year(db, company=c4, new_year=2026)

        # 6. SecurityTransaction
        c5 = await _make(5, "SecBlocker AS")
        sec = OwnedSecurity(
            company_id=c5.id,
            name="Equinor ASA",
            security_type="norsk_aksje",
            account_code="1810",
            quantity=Decimal("10"),
            acquisition_cost=Decimal("2500.00"),
        )
        db.add(sec)
        await db.flush()
        db.add(
            SecurityTransaction(
                company_id=c5.id,
                security_id=sec.id,
                event_type="kjop",
                event_date=date(2025, 8, 1),
                quantity=Decimal("10"),
                price_per_unit=Decimal("250.00"),
                gross_amount=Decimal("2500.00"),
            )
        )
        await db.flush()
        with pytest.raises(FirstFinancialYearEntriesExistError, match="verdipapirtransaksjoner"):
            await ledger_service.change_first_financial_year(db, company=c5, new_year=2026)

        # 7. EmployeeTaxCard
        c6 = await _make(6, "TaxCardBlocker AS")
        emp = Employee(
            company_id=c6.id,
            full_name="Per Ansatt",
            fnr_encrypted=b"enc",
            fnr_hmac="f" * 64,
            fnr_masked="010190*****",
        )
        db.add(emp)
        await db.flush()
        db.add(EmployeeTaxCard(company_id=c6.id, employee_id=emp.id, year=2025))
        await db.flush()
        with pytest.raises(FirstFinancialYearEntriesExistError, match="skattekort"):
            await ledger_service.change_first_financial_year(db, company=c6, new_year=2026)

        # 8. DocumentYearSeries
        c7 = await _make(7, "SeriesBlocker AS")
        db.add(DocumentYearSeries(company_id=c7.id, year=2025, next_number=2))
        await db.flush()
        with pytest.raises(FirstFinancialYearEntriesExistError, match="fakturanummerserier"):
            await ledger_service.change_first_financial_year(db, company=c7, new_year=2026)


# --- 7. manuelt_bilag/views.py vat_only (code 14) preservation ---------------


def test_manual_views_lines_preserves_vat_only_basis_line_without_doubling() -> None:
    acc_2710 = Account(account_number=INPUT_VAT_ACCOUNT, description="Inngående mva")
    acc_2910 = Account(account_number="2910", description="Gjeld til ansatte")
    tax_14 = TaxCode(code="14", description="Innførselsmva 25 %", standard_tax_code="14")

    tx = Transaction(
        id=55,
        transaction_id="2026-0055",
        financial_year=2026,
        period=4,
        transaction_date=date(2026, 4, 15),
        gl_posting_date=date(2026, 4, 15),
        description="Tollpass privat utlegg",
        voucher_type="manuelt",
    )
    tx.lines = [
        TransactionLine(
            record_id="1",
            account=acc_2710,
            description="Tollpass",
            debit=Decimal("500.00"),
            credit=Decimal("0.00"),
            tax_code=tax_14,
            tax_rate=Decimal("0.250000"),
            tax_base=Decimal("2000.00"),
            debit_tax_amount=Decimal("500.00"),
            credit_tax_amount=Decimal("0.00"),
        ),
        TransactionLine(
            record_id="2",
            account=acc_2910,
            description="Privat utlegg",
            debit=Decimal("0.00"),
            credit=Decimal("500.00"),
        ),
    ]
    posted, typed = manual_views._lines(tx)
    assert len(posted) == 2
    assert posted[0].generated is False
    assert len(typed) == 2
    assert typed[0].account_number == INPUT_VAT_ACCOUNT
    assert typed[0].debit == Decimal("500.00")
    assert typed[0].tax_code == "14"
    assert typed[1].account_number == "2910"
    assert typed[1].credit == Decimal("500.00")


# --- 8. settlements.py record_liability_payout self-offset & stripping -------


async def test_record_liability_payout_strips_account_and_refuses_self_offset(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "liab-payout")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="LiabPayout AS",
            first_financial_year=2026,
        )
        with pytest.raises(InvalidAccountNumberError):
            await settlements.record_liability_payout(
                db,
                company=company,
                debit_account_number=" 1920 ",
                payment_account_number="1920",
                occurred_on=date(2026, 4, 10),
                amount=Decimal("1000.00"),
                description="Selvmotregning",
                created_by_user_id=user.id,
            )
        tx = await settlements.record_liability_payout(
            db,
            company=company,
            debit_account_number=" 2930 ",
            occurred_on=date(2026, 4, 10),
            amount=Decimal("1000.00"),
            description="Nettolønn",
            created_by_user_id=user.id,
        )
        assert any(ln.account.account_number == "2930" for ln in tx.lines)


# --- 9. bilag/context.py entry_source preservation & companies.py stripping --


async def test_upsert_sales_document_context_preserves_ai_source_and_create_company_strips_form(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as db:
        org, user = await _seed_org_user(db, "ctx-src")
        company = await ledger_service.create_company(
            db,
            organization=org,
            created_by_user_id=user.id,
            orgnr=ORGNR,
            name="CtxSource AS",
            first_financial_year=2026,
            organisation_form="  AS  ",
        )
        assert company.organisation_form == "AS"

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
                ki_note="Foreslått av KI",
            ),
        )
        updated = await bilag_context.upsert_sales_document_context(
            db,
            company=company,
            document=doc,
            context_input=bilag_context.EntryContextInput(
                entry_source=EntryContextSource.MANUAL,
                was_manually_edited=True,
                edited_fields=["note"],
            ),
        )
        assert updated is not None
        assert updated.entry_source == EntryContextSource.FAKTURA_AI.value
        assert updated.was_manually_edited is True
        assert updated.edited_fields_json == ["note"]


# --- 10. allocation.py::_trade border-VAT guard (be-ledger-cashflow handoff) --


def test_border_vat_categories_enforce_vat_only_codes_and_account_2710(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="border-vat-guard@example.no")["id"]

    # Non-vat-only tax codes on mva_innforsel and refusjon_mva_innforsel MUST fail.
    for type_code in ("mva_innforsel", "refusjon_mva_innforsel"):
        for bad_code in ("0", "1", "86"):
            res = write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/cashflow",
                json={
                    "type_code": type_code,
                    "occurred_on": "2026-04-10",
                    "gross_amount": "2500.00",
                    "description": f"Feil kode {bad_code}",
                    "tax_code": bad_code,
                },
            )
            assert res.status_code == 422, f"{type_code} code={bad_code}: {res.text}"
            assert res.json()["code"] == "tax_code_not_allowed"

        # Account override away from 2710 MUST fail on direct cashflow.
        acct_res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow",
            json={
                "type_code": type_code,
                "occurred_on": "2026-04-10",
                "gross_amount": "2500.00",
                "description": "Feil konto",
                "tax_code": "14",
                "account_number": "1250",
            },
        )
        assert acct_res.status_code == 422, f"{type_code} acct=1250: {acct_res.text}"
        assert acct_res.json()["code"] == "invalid_account_number"

    # Same guard must enforce inside POST /cashflow/sammensatt.
    comp_bad_code = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/sammensatt",
        json={
            "occurred_on": "2026-04-10",
            "description": "Sammensatt tollpass feil kode",
            "lines": [
                {
                    "type_code": "mva_innforsel",
                    "gross_amount": "2500.00",
                    "description": "Tollpass",
                    "tax_code": "0",
                },
                {
                    "type_code": "varekjop",
                    "gross_amount": "500.00",
                    "description": "Spedisjon",
                    "tax_code": "0",
                },
            ],
        },
    )
    assert comp_bad_code.status_code == 422, comp_bad_code.text
    assert comp_bad_code.json()["code"] == "tax_code_not_allowed"

    comp_bad_acct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/sammensatt",
        json={
            "occurred_on": "2026-04-10",
            "description": "Sammensatt tollpass feil konto",
            "lines": [
                {
                    "type_code": "mva_innforsel",
                    "gross_amount": "2500.00",
                    "description": "Tollpass",
                    "tax_code": "14",
                    "account_number": "1250",
                },
                {
                    "type_code": "varekjop",
                    "gross_amount": "500.00",
                    "description": "Spedisjon",
                    "tax_code": "0",
                },
            ],
        },
    )
    assert comp_bad_acct.status_code == 422, comp_bad_acct.text
    assert comp_bad_acct.json()["code"] == "invalid_account_number"

    # Valid vat_only codes (14, 15) and explicit account_number="2710" succeed.
    ok_14 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "mva_innforsel",
            "occurred_on": "2026-04-10",
            "gross_amount": "2500.00",
            "description": "Tollpass 25 %",
            "tax_code": "14",
            "account_number": "2710",
        },
    )
    assert ok_14.status_code == 201, ok_14.text
    assert ok_14.json()["tax_code"] == "14"
    assert ok_14.json()["account_number"] == "2710"

    ok_15 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "refusjon_mva_innforsel",
            "occurred_on": "2026-04-11",
            "gross_amount": "1500.00",
            "description": "Refusjon tollpass 15 %",
            "tax_code": "15",
        },
    )
    assert ok_15.status_code == 201, ok_15.text
    assert ok_15.json()["tax_code"] == "15"
    assert ok_15.json()["account_number"] == "2710"
