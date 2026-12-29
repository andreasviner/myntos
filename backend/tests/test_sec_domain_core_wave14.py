"""Wave 14 domain-core Group A tests: oppgjor & ledger.

Covers Wave 14 ``@domain-core`` Group A items from ``#437`` (sourced from ``#431``):
- `#23`: oppgjor/settlement.py bounded provider matching (custom desc & cross-provider isolation)
- `#24` & `#124`: cashflow_import SAF-T codes 15/12, DB TaxRate via rate_on, 3200 seed, UT error
- `#25`: subledger credit-note refund follows credits_document_pk (0 phantom open items)
- `#26`: list_cash_flows SQL Journal(KONTANT) + reversal filter before LIMIT/OFFSET
- `#27`: cashflow_import party lookup keyed by (party_type, ...)
- `#66`: ensure_financial_year IntegrityError recovery with FOR SHARE + populate_existing
- `#121` & `#122`: bank_accounts closed-year skip, foreign IBAN guard, invoice-eligible setup
- `#123`: summary cross-year reversal & posted_at IS NOT NULL guard
- `#125`: settlements is_active check on 2900/8060/8160 & counts_as_bank check
- `#126`: ASCII-only isdigit() guards (no Unicode superscript crash) & blank party_id auto-numbering
- `#155`: posting NaN/Inf & tax_rate/dual-tax guards, __dict__ reverse, EN template notes, races
"""

from __future__ import annotations

import inspect
import io
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.service import issuing as faktura_issuing
from myntos.domain.identity.models import CompanyMembership, User
from myntos.domain.ledger import (
    bankkonto,
    cashflow,
    dimensions,
    kontoplan,
    parties,
    posting,
)
from myntos.domain.ledger import setup as ledger_setup
from myntos.domain.ledger.cashflow_import import (
    catalogue as cf_catalogue,
)
from myntos.domain.ledger.cashflow_import import (
    importer as cf_importer,
)
from myntos.domain.ledger.cashflow_import import (
    parsing as cf_parsing,
)
from myntos.domain.ledger.cashflow_import import (
    template as cf_template,
)
from myntos.domain.ledger.cashflow_import.types import CashFlowImportRowInput
from myntos.domain.ledger.chart import (
    CASH_JOURNAL_ID,
    EXEMPT_SALES_ACCOUNT,
    SALES_JOURNAL_ID,
)
from myntos.domain.ledger.company_submodels import BankAccountKind
from myntos.domain.ledger.errors import (
    ClosedFinancialYearError,
    InactiveAccountError,
    InvalidAccountNumberError,
    InvalidBankAccountError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountGrouping,
    AccountType,
    Company,
    CompanyBankAccount,
    Journal,
    PartyType,
    TaxCode,
    TaxRate,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.service import (
    allocation as ledger_allocation,
)
from myntos.domain.ledger.service import (
    bank_accounts as bank_account_service,
)
from myntos.domain.ledger.service import (
    companies as company_service,
)
from myntos.domain.ledger.service import (
    financial_years as fy_service,
)
from myntos.domain.ledger.service import (
    recording as ledger_recording,
)
from myntos.domain.ledger.service import (
    settlements as ledger_settlements,
)
from myntos.domain.ledger.service import (
    summary as ledger_summary,
)
from myntos.domain.ledger.service import (
    views as ledger_views,
)
from myntos.domain.ledger.service._common import PaymentMethod
from myntos.domain.ledger.statutory import common as statutory_common
from myntos.domain.ledger.statutory import subledger as ledger_subledger
from myntos.domain.oppgjor import settlement as oppgjor_settlement
from myntos.domain.oppgjor.errors import DuplicateSettlementError
from myntos.domain.oppgjor.parsers import PaymentProvider
from myntos.domain.oppgjor.settlement import SettlementInput
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_kontoplan import in_app


def test_oppgjor_voucher_matches_provider_custom_desc_and_no_cross_provider_bleed(
    client: TestClient,
) -> None:
    """#23: Custom description still triggers duplicate check; other provider in ref does not."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        user = await db.scalar(select(User).limit(1))
        assert user is not None

        booked = await oppgjor_settlement.book_settlement(
            db,
            company,
            user,
            SettlementInput(
                provider=PaymentProvider.VIPPS,
                settlement_reference="REF-STRIPE-001",
                settlement_date=date(2026, 3, 15),
                gross_sales=Decimal("1000.00"),
                fees=Decimal("25.00"),
            ),
            description="Manuell tekst om Stripe overføring",
        )
        tx = await db.scalar(
            select(Transaction)
            .where(Transaction.id == booked.voucher_id)
            .options(selectinload(Transaction.lines))
        )
        assert tx is not None
        assert oppgjor_settlement._voucher_matches_provider(tx, PaymentProvider.VIPPS) is True
        assert oppgjor_settlement._voucher_matches_provider(tx, PaymentProvider.STRIPE) is False

        with pytest.raises(DuplicateSettlementError):
            await oppgjor_settlement.book_settlement(
                db,
                company,
                user,
                SettlementInput(
                    provider=PaymentProvider.VIPPS,
                    settlement_reference="REF-STRIPE-001",
                    settlement_date=date(2026, 3, 15),
                    gross_sales=Decimal("1000.00"),
                    fees=Decimal("25.00"),
                ),
                description="Helt ny egendefinert beskrivelse",
            )

        stripe_booked = await oppgjor_settlement.book_settlement(
            db,
            company,
            user,
            SettlementInput(
                provider=PaymentProvider.STRIPE,
                settlement_reference="REF-STRIPE-001",
                settlement_date=date(2026, 3, 15),
                gross_sales=Decimal("500.00"),
                fees=Decimal("10.00"),
            ),
        )
        assert stripe_booked.voucher_id != booked.voucher_id

    in_app(client, _run)


def test_cashflow_import_saft_15_12_db_rate_3200_seed_and_unregistered_ut(
    client: TestClient,
) -> None:
    """#24 & #124: Plain '15'/'12' keep SAF-T codes; DB historical rates; 3200 seed; UT error."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        company.vat_registered = True
        company.vat_registered_from = date(2020, 1, 1)
        await db.flush()

        buy_entry = cashflow.get_type("varekjop")
        sale_entry = cashflow.get_type("salg_hoy_sats")
        assert cf_parsing._resolve_tax_code(
            "15", company=company, occurred_on=date(2026, 2, 10), entry_type=buy_entry
        ) == ("15", None)
        assert cf_parsing._resolve_tax_code(
            "12", company=company, occurred_on=date(2026, 2, 10), entry_type=buy_entry
        ) == ("12", None)
        assert cf_parsing._resolve_tax_code(
            "15%", company=company, occurred_on=date(2026, 2, 10), entry_type=sale_entry
        ) == ("31", None)
        assert cf_parsing._resolve_tax_code(
            "12%", company=company, occurred_on=date(2026, 2, 10), entry_type=sale_entry
        ) == ("33", None)
        assert cf_parsing._resolve_tax_code(
            "25", company=company, occurred_on=date(2026, 2, 10), entry_type=sale_entry
        ) == ("3", None)

        company.vat_registered = False
        await db.flush()

        res_unreg = await cf_importer.import_cashflow_rows(
            db,
            company=company,
            rows=[
                CashFlowImportRowInput(
                    row_number=2,
                    occurred_on=date(2026, 2, 10),
                    direction=cashflow.CashFlowDirection.UT,
                    type_code="mva_innforsel",
                    gross_amount=Decimal("1000.00"),
                    description="Innførsel fra utland",
                )
            ],
            dry_run=True,
            today=date(2026, 2, 15),
        )
        assert res_unreg.error_count == 1
        err_msg = res_unreg.rows[0].message or ""
        assert "Salg uten mva" not in err_msg
        assert "mva-kode 0" in err_msg

        await db.execute(
            delete(Account).where(
                Account.company_id == company.id,
                Account.account_number == EXEMPT_SALES_ACCOUNT,
            )
        )
        await db.flush()
        (
            _vat_reg,
            known_accounts,
            acc_types,
            entries,
            _taxes,
        ) = await cf_catalogue._company_active_catalogue(
            db, company=company, on_date=date(2026, 2, 15)
        )
        assert EXEMPT_SALES_ACCOUNT in known_accounts
        assert acc_types[EXEMPT_SALES_ACCOUNT] is AccountType.INNTEKT
        assert any(e.account_number == EXEMPT_SALES_ACCOUNT for e in entries)

        company.vat_registered = True
        company.vat_registered_from = date(2020, 1, 1)
        tax_3 = await db.scalar(
            select(TaxCode)
            .where(TaxCode.company_id == company.id, TaxCode.code == "3")
            .options(selectinload(TaxCode.rates))
        )
        assert tax_3 is not None
        for existing_rate in tax_3.rates:
            if existing_rate.valid_to is None:
                existing_rate.valid_to = date(2026, 1, 9)
        tax_3.rates.append(
            TaxRate(
                valid_from=date(2026, 1, 10), valid_to=date(2026, 1, 31), rate=Decimal("0.2000")
            )
        )
        tax_3.rates.append(
            TaxRate(valid_from=date(2026, 2, 1), valid_to=None, rate=Decimal("0.2500"))
        )
        await db.flush()

        dry = await cf_importer.import_cashflow_rows(
            db,
            company=company,
            rows=[
                CashFlowImportRowInput(
                    row_number=2,
                    occurred_on=date(2026, 1, 15),
                    direction=cashflow.CashFlowDirection.INN,
                    type_code="salg_hoy_sats",
                    gross_amount=Decimal("1200.00"),
                    description="Historisk sats dry run",
                    tax_code="3",
                )
            ],
            dry_run=True,
            today=date(2026, 2, 15),
        )
        assert dry.error_count == 0
        assert dry.rows[0].net_amount == Decimal("1000.00")
        assert dry.rows[0].vat_amount == Decimal("200.00")

        live = await cf_importer.import_cashflow_rows(
            db,
            company=company,
            rows=[
                CashFlowImportRowInput(
                    row_number=2,
                    occurred_on=date(2026, 1, 15),
                    direction=cashflow.CashFlowDirection.INN,
                    type_code="salg_hoy_sats",
                    gross_amount=Decimal("1200.00"),
                    description="Historisk sats live",
                    tax_code="3",
                )
            ],
            dry_run=False,
            today=date(2026, 2, 15),
        )
        assert live.booked_count == 1
        assert live.rows[0].vat_amount == Decimal("200.00")

    in_app(client, _run)


def test_cashflow_import_party_lookup_keyed_by_party_type(client: TestClient) -> None:
    """#27: Same orgnr/name as KUNDE and LEVERANDOR never cross-attaches wrong party type."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        kunde = await parties.create_party(
            db,
            company=company,
            party_type=PartyType.KUNDE,
            name="Dual Partner AS",
            orgnr="980000001",
        )
        lev = await parties.create_party(
            db,
            company=company,
            party_type=PartyType.LEVERANDOR,
            name="Dual Partner AS",
            orgnr="980000001",
        )
        res = await cf_importer.import_cashflow_rows(
            db,
            company=company,
            rows=[
                CashFlowImportRowInput(
                    row_number=2,
                    occurred_on=date(2026, 3, 1),
                    direction=cashflow.CashFlowDirection.INN,
                    type_code="salg_unntatt_mva",
                    gross_amount=Decimal("500.00"),
                    description="Salg til dual partner",
                    party_name="Dual Partner AS",
                    orgnr="980000001",
                ),
                CashFlowImportRowInput(
                    row_number=3,
                    occurred_on=date(2026, 3, 2),
                    direction=cashflow.CashFlowDirection.UT,
                    type_code="kontorrekvisita",
                    gross_amount=Decimal("200.00"),
                    description="Kjøp fra dual partner",
                    party_name="Dual Partner AS",
                    orgnr="980000001",
                ),
            ],
            dry_run=False,
            today=date(2026, 3, 10),
        )
        assert res.booked_count == 2
        tx_inn = await db.scalar(
            select(Transaction)
            .where(Transaction.id == res.rows[0].voucher_id)
            .options(selectinload(Transaction.lines))
        )
        tx_ut = await db.scalar(
            select(Transaction)
            .where(Transaction.id == res.rows[1].voucher_id)
            .options(selectinload(Transaction.lines))
        )
        assert tx_inn is not None and tx_ut is not None
        assert {line.party_id for line in tx_inn.lines if line.party_id is not None} == {kunde.id}
        assert {line.party_id for line in tx_ut.lines if line.party_id is not None} == {lev.id}

    in_app(client, _run)


def test_subledger_credit_note_refund_nets_against_parent_invoice(client: TestClient) -> None:
    """#25: Refund settling a credit note maps to parent invoice -> 0 phantom open items."""
    from myntos.storage.base import ObjectNotFoundError

    class _MemStore:
        def __init__(self) -> None:
            self._blobs: dict[str, bytes] = {}
            self._n = 0

        async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
            _ = content_type
            self._n += 1
            key = f"subledger-w14/{self._n}/{filename}"
            self._blobs[key] = content
            return key

        async def save_derived(self, key: str, *, content: bytes, content_type: str) -> None:
            _ = content_type
            self._blobs[key] = content

        async def load(self, key: str) -> bytes:
            if key not in self._blobs:
                raise ObjectNotFoundError(key)
            return self._blobs[key]

        async def delete(self, key: str) -> None:
            self._blobs.pop(key, None)

    cid: int = signed_in_company(client)["id"]
    draft = create_draft(client, cid, unit_price="1000.00", issue_date="2026-02-01")
    inv_resp = issue(client, cid, draft["id"]).json()
    inv_id: int = inv_resp["id"]
    gross_amount = Decimal(str(inv_resp["gross_total"]))

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        inv_doc = await db.get(SalesDocument, inv_id)
        assert inv_doc is not None
        await ledger_settlements.record_invoice_payment(
            db,
            company=company,
            document_pk=inv_doc.id,
            party_pk=inv_doc.party_id,
            occurred_on=date(2026, 2, 5),
            amount=gross_amount,
            description="Innbetaling faktura",
        )
        cn_doc = await faktura_issuing.credit_note(
            db,
            _MemStore(),
            company=company,
            document_pk=inv_doc.id,
            today=date(2026, 2, 10),
        )
        assert cn_doc.credits_document_pk == inv_id
        await ledger_settlements.record_credit_note_refund(
            db,
            company=company,
            credit_note_pk=cn_doc.id,
            party_pk=cn_doc.party_id,
            occurred_on=date(2026, 2, 12),
            paid_nok=gross_amount,
            description="Refusjon kreditnota",
        )
        await db.flush()
        report = await ledger_subledger(
            db, company=company, party_type=PartyType.KUNDE, as_of=date(2026, 2, 28)
        )
        for entry in report.parties:
            assert entry.open_items == (), f"Phantom open items remained: {entry.open_items}"
            assert entry.closing_balance == Decimal("0.00")

    in_app(client, _run)


def test_list_cash_flows_filters_cash_journal_and_reversals_before_limit(
    client: TestClient,
) -> None:
    """#26: list_cash_flows filters Journal(KONTANT) & reversed vouchers in SQL before LIMIT."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        vouchers = []
        for idx in range(4):
            tx = await ledger_recording.record_cash_flow(
                db,
                company=company,
                type_code="kontorrekvisita",
                occurred_on=date(2026, 4, 1 + idx),
                gross_amount=Decimal(f"{100 + idx}.00"),
                description=f"CF-{idx}",
                payment_method=PaymentMethod.BANK,
            )
            vouchers.append(tx)
        for rev_target in vouchers[2:]:
            await ledger_recording.reverse_cash_flow(db, company=company, voucher_pk=rev_target.id)

        salg = await db.scalar(
            select(Journal).where(
                Journal.company_id == company.id, Journal.journal_id == SALES_JOURNAL_ID
            )
        )
        if salg is None:
            salg = Journal(
                company_id=company.id,
                journal_id=SALES_JOURNAL_ID,
                description="Salg",
                journal_type="S",
            )
            db.add(salg)
            await db.flush()
        acc_1500 = await db.scalar(
            select(Account).where(
                Account.company_id == company.id, Account.account_number == "1500"
            )
        )
        acc_3200 = await db.scalar(
            select(Account).where(
                Account.company_id == company.id, Account.account_number == "3200"
            )
        )
        assert acc_1500 is not None and acc_3200 is not None
        salg_tx = Transaction(
            journal_id=salg.id,
            transaction_id="SALG-LEAK-1",
            financial_year=2026,
            period=4,
            transaction_date=date(2026, 4, 20),
            gl_posting_date=date(2026, 4, 20),
            description="Salg bilag som ikke skal lekke",
            voucher_type="purring",
            posted_at=datetime.now(UTC),
        )
        salg_tx.lines = [
            TransactionLine(
                record_id="1", account=acc_1500, description="D", debit=Decimal("50.00")
            ),
            TransactionLine(
                record_id="2", account=acc_3200, description="K", credit=Decimal("50.00")
            ),
        ]
        db.add(salg_tx)
        await db.flush()

        rows = await ledger_views.list_cash_flows(
            db, company=company, financial_year=2026, include_reversed=False, limit=2
        )
        assert len(rows) == 2
        assert {r.description for r in rows} == {"CF-0", "CF-1"}
        assert all(r.voucher_no != "SALG-LEAK-1" for r in rows)

        all_rows = await ledger_views.list_cash_flows(
            db, company=company, financial_year=2026, include_reversed=True, limit=50
        )
        assert all(r.voucher_no != "SALG-LEAK-1" for r in all_rows)
        cash_journal = await db.scalar(
            select(Journal).where(
                Journal.company_id == company.id, Journal.journal_id == CASH_JOURNAL_ID
            )
        )
        assert cash_journal is not None

    in_app(client, _run)


def test_ensure_financial_year_integrity_error_recovery_and_closed_check(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#66: Concurrent FinancialYear insert IntegrityError re-queries FOR SHARE & checks closed."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        fy_2028 = await fy_service.ensure_financial_year(db, company, 2028)
        fy_2028.closed_at = datetime.now(UTC)
        await db.flush()

        # Simulate initial select missing the racing insert so ensure_financial_year hits
        # _open_financial_year -> IntegrityError -> FOR SHARE + populate_existing recovery.
        orig_scalar = db.scalar
        miss_first = [True]

        async def _racing_scalar(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            if miss_first[0] and "financial_year" in str(stmt) and "min(" not in str(stmt).lower():
                miss_first[0] = False
                return None
            return await orig_scalar(stmt, *args, **kwargs)

        monkeypatch.setattr(db, "scalar", _racing_scalar)
        with pytest.raises(ClosedFinancialYearError):
            await fy_service.ensure_financial_year(db, company, 2028, on=date(2028, 3, 1))

        fy_2028.closed_at = None
        await db.flush()
        miss_first[0] = True
        recovered = await fy_service.ensure_financial_year(db, company, 2028, on=date(2028, 3, 1))
        assert recovered.id == fy_2028.id
        monkeypatch.setattr(db, "scalar", orig_scalar)

    in_app(client, _run)


def test_bank_accounts_closed_year_skip_foreign_iban_and_setup_eligibility(
    client: TestClient,
) -> None:
    """#121 & #122: No AccountGrouping in closed years; primary foreign IBAN guard; setup check."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        membership = await db.scalar(
            select(CompanyMembership).where(CompanyMembership.company_id == company.id).limit(1)
        )
        assert membership is not None
        caps = ledger_setup.SetupDeploymentCapabilities(
            idporten_available=False,
            peppol_available=False,
            systemuser_available=False,
            open_banking_available=False,
        )

        existing = list(
            await db.scalars(
                select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id)
            )
        )
        for row in existing:
            await db.delete(row)
        await db.flush()

        fy_2026 = await fy_service.ensure_financial_year(db, company, 2026)
        fy_2026.closed_at = datetime.now(UTC)
        await fy_service.ensure_financial_year(db, company, 2027)
        await db.flush()

        broker = await bank_account_service.add_bank_account(
            db,
            company=company,
            account="NORDNET-01",
            account_kind=BankAccountKind.AKSJEMEGLER.value,
            label="Nordnet",
        )
        assert broker.ledger_account_number is not None
        gl_1960 = await db.scalar(
            select(Account).where(
                Account.company_id == company.id,
                Account.account_number == broker.ledger_account_number,
            )
        )
        assert gl_1960 is not None
        groupings = list(
            await db.scalars(
                select(AccountGrouping).where(AccountGrouping.account_id == gl_1960.id)
            )
        )
        grouping_years = {g.financial_year for g in groupings}
        assert 2027 in grouping_years
        assert 2026 not in grouping_years

        await db.refresh(company, attribute_names=["bank_accounts"])
        assert company.is_recurring_setup_complete is False
        status = await ledger_setup.get_company_setup_status(
            db, company=company, membership=membership, capabilities=caps, include_psd2=False
        )
        bank_step = next(s for s in status.steps if s.code == ledger_setup.SetupStepCode.BANKKONTO)
        assert bank_step.completed is False

        foreign = await bank_account_service.add_bank_account(
            db,
            company=company,
            account="DE-MAIN-001",
            account_kind=BankAccountKind.UTENLANDSK_BANK.value,
            label="Eurobank",
            iban="DE89370400440532013000",
            currency="EUR",
            is_primary=True,
        )
        await db.refresh(company, attribute_names=["bank_accounts"])
        status_after = await ledger_setup.get_company_setup_status(
            db, company=company, membership=membership, capabilities=caps, include_psd2=False
        )
        bank_step_after = next(
            s for s in status_after.steps if s.code == ledger_setup.SetupStepCode.BANKKONTO
        )
        assert bank_step_after.completed is True

        with pytest.raises(InvalidBankAccountError):
            await bank_account_service.update_bank_account(
                db,
                company=company,
                bank_account_pk=foreign.id,
                iban="",
            )

    in_app(client, _run)


def test_summary_cross_year_reversal_and_draft_reversal_handling(client: TestClient) -> None:
    """#123: Cross-year reversal counts in each year; unposted draft reversal does not hide."""
    cid: int = signed_in_company(client)["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        await fy_service.ensure_financial_year(db, company, 2026)
        await fy_service.ensure_financial_year(db, company, 2027)

        orig = await ledger_recording.record_cash_flow(
            db,
            company=company,
            type_code="salg_unntatt_mva",
            occurred_on=date(2026, 12, 20),
            gross_amount=Decimal("1000.00"),
            description="2026 salg",
            payment_method=PaymentMethod.BANK,
        )
        draft_rev = Transaction(
            journal_id=orig.journal_id,
            transaction_id="DRAFT-REV-1",
            financial_year=2026,
            period=12,
            transaction_date=date(2026, 12, 21),
            gl_posting_date=date(2026, 12, 21),
            description="Utkast reversering",
            reverses_transaction_pk=orig.id,
            posted_at=None,
        )
        db.add(draft_rev)
        await db.flush()

        s_2026_with_draft = await ledger_summary.summarise(db, company=company, financial_year=2026)
        assert s_2026_with_draft.total_in == Decimal("1000.00")

        await db.delete(draft_rev)
        await db.flush()

        await ledger_recording.reverse_cash_flow(
            db,
            company=company,
            voucher_pk=orig.id,
            reversal_date_override=date(2027, 1, 5),
        )
        s_2026 = await ledger_summary.summarise(db, company=company, financial_year=2026)
        s_2027 = await ledger_summary.summarise(db, company=company, financial_year=2027)
        assert s_2026.total_in == Decimal("1000.00")
        assert s_2027.total_out == Decimal("1000.00")
        assert s_2027.net == Decimal("-1000.00")
        assert s_2027.cash_position == Decimal("0.00")

    in_app(client, _run)


def test_settlements_active_account_and_bank_account_enforcement(client: TestClient) -> None:
    """#125: Settlements enforce is_active on 2900/8060/8160 and counts_as_bank on payouts."""
    cid: int = signed_in_company(client)["id"]
    draft = create_draft(client, cid, unit_price="1000.00", issue_date="2026-03-01")
    inv_resp = issue(client, cid, draft["id"]).json()
    inv_id: int = inv_resp["id"]

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        doc = await db.get(SalesDocument, inv_id)
        assert doc is not None

        acc_2900 = await kontoplan.ensure_seeded_account(db, company=company, number="2900")
        acc_2900.is_active = False
        await db.flush()
        with pytest.raises(InactiveAccountError):
            await ledger_settlements.record_invoice_payment(
                db,
                company=company,
                document_pk=doc.id,
                party_pk=doc.party_id,
                occurred_on=date(2026, 3, 5),
                amount=Decimal("1500.00"),
                settled_receivable_nok=Decimal("1000.00"),
                overpayment_nok=Decimal("500.00"),
                description="Overbetaling",
            )
        acc_2900.is_active = True

        acc_8060 = await kontoplan.ensure_seeded_account(db, company=company, number="8060")
        acc_8060.is_active = False
        await db.flush()
        with pytest.raises(InactiveAccountError):
            await ledger_settlements.record_invoice_payment(
                db,
                company=company,
                document_pk=doc.id,
                party_pk=doc.party_id,
                occurred_on=date(2026, 3, 5),
                amount=Decimal("1050.00"),
                settled_receivable_nok=Decimal("1000.00"),
                fx_gain_loss_nok=Decimal("50.00"),
                description="Valutagevinst",
            )
        acc_8060.is_active = True
        await db.flush()

        with pytest.raises(InvalidAccountNumberError):
            await ledger_settlements.record_liability_payout(
                db,
                company=company,
                debit_account_number="2930",
                occurred_on=date(2026, 3, 10),
                amount=Decimal("500.00"),
                description="Lønn mot feil konto",
                payment_account_number="4000",
            )

        sup = await parties.create_party(
            db, company=company, party_type=PartyType.LEVERANDOR, name="Lev AS"
        )
        with pytest.raises(InvalidAccountNumberError):
            await ledger_settlements.record_supplier_invoice_payment(
                db,
                company=company,
                supplier_invoice_pk=999999,
                party_pk=sup.id,
                occurred_on=date(2026, 3, 10),
                amount=Decimal("500.00"),
                description="Feil betalingskonto",
                payment_account_number="4000",
            )

    in_app(client, _run)


def test_ledger_unicode_superscript_isdigit_and_whitespace_party_id(client: TestClient) -> None:
    """#126: Unicode digits ('²', '٢') never crash int(); blank party_id auto-numbers."""
    cid: int = signed_in_company(client)["id"]

    assert dimensions._sort_key("²")[0] == 1
    assert dimensions._sort_key("10")[0] == 0
    assert statutory_common._record_sort_key("²") == (0, "00000000000000000²")
    with pytest.raises(InvalidBankAccountError):
        bankkonto.validate_bank_account("1234567890²")
    with pytest.raises(InvalidAccountNumberError):
        kontoplan.validate_number("192²")

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        party = await parties.create_party(
            db,
            company=company,
            party_type=PartyType.KUNDE,
            name="Blank ID Kunde AS",
            party_id="   ",
        )
        assert party.party_id.isascii() and party.party_id.isdigit()

    in_app(client, _run)


def test_ledger_low_wave14_posting_validation_reverse_and_en_template(client: TestClient) -> None:
    """#155: NaN/Inf rejected, tax_rate/dual-tax guarded, _reverse_line safe, EN XLSX notes."""
    cid: int = signed_in_company(client)["id"]

    assert posting.validate_debit_credit_line(Decimal("NaN"), Decimal("0")) == (
        "beløpet må være et gyldig tall"
    )
    assert posting.validate_debit_credit_line(Decimal("0"), Decimal("Infinity")) == (
        "beløpet må være et gyldig tall"
    )

    acc = Account(account_number="3000", description="Salg", account_type="inntekt")
    tc = TaxCode(code="3", description="Utg mva")
    bad_rate = TransactionLine(
        account=acc,
        credit=Decimal("100.00"),
        tax_code=tc,
        tax_rate=Decimal("-0.25"),
        tax_base=Decimal("100.00"),
        debit_tax_amount=Decimal("0.00"),
        credit_tax_amount=Decimal("25.00"),
    )
    with pytest.raises(posting.PostingError, match="tax_rate"):
        posting._validate_line_tax(bad_rate, "line 1")

    dual_tax = TransactionLine(
        account=acc,
        credit=Decimal("100.00"),
        tax_code=tc,
        tax_rate=Decimal("0.25"),
        tax_base=Decimal("100.00"),
        debit_tax_amount=Decimal("10.00"),
        credit_tax_amount=Decimal("25.00"),
    )
    with pytest.raises(posting.PostingError, match="both debit and credit"):
        posting._validate_line_tax(dual_tax, "line 1")

    assert "__dict__.get" in inspect.getsource(posting._reverse_line)

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        xlsx_bytes = await cf_template.build_cashflow_template_xlsx(db, company=company, lang="en")
        with zipfile.ZipFile(io.BytesIO(xlsx_bytes)) as zf:
            xml_text = "".join(
                zf.read(name).decode("utf-8", errors="ignore")
                for name in zf.namelist()
                if name.endswith(".xml")
            )
        assert "Categories" in xml_text
        assert "Ordinary taxable sales" in xml_text
        assert "skattefri" not in xml_text.lower()
        assert "hovedboka" not in xml_text.lower()

        sg_src = inspect.getsource(kontoplan.set_grouping)
        assert "with_for_update(read=True)" in sg_src
        assert "populate_existing=True" in sg_src
        assert "IntegrityError" in inspect.getsource(ledger_allocation._cash_journal)
        assert "IntegrityError" in inspect.getsource(ledger_allocation.purchase_journal)
        assert "IntegrityError" in inspect.getsource(company_service.store_register_snapshot)

    in_app(client, _run)
