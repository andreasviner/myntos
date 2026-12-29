"""Wave 16 behavioral regression tests for domain/{klienter,likviditet,avstemming}.

Covers:
- #30: ``klienter._open_payables_counts`` compares NOK ledger payments against
  ``effective_nok_gross(inv)`` instead of foreign-currency ``inv.gross_amount``.
- #31: ``book_forskuddsskatt`` and ``book_skatteoppgjor`` lock
  ``Company -> FinancialYear -> Journal(BILAG)`` before reading 2500/2540 balances,
  stamp deterministic ``source_document_id``, and reject duplicate unreversed postings
  (allowing re-booking after reversal).
- #32: ``likviditet`` supplier-invoice forecast uses ``st.outstanding_nok`` and
  populates ``currency_note`` for foreign-currency bills/credit notes.
- #33: ``likviditet`` recurring-invoice forecast honors ``template.reverse_charge``,
  converts/flags ``template.currency_code`` (excluding with warning when no rate is
  available rather than adding 1:1 as NOK), and preserves ``anchor_day`` across Feb.
- #34: ``likviditet`` VAT forecast caps 4A at ``gl_posting_date <= as_of`` and
  allocates ``owed_2740`` backwards across settled ``MvaFiling`` terms as of ``as_of``.
- #106: ``_tax_journal`` wraps first-time ``Journal`` inserts in ``begin_nested()``
  and recovers cleanly from concurrent ``IntegrityError``.
- #111: ``avstemming._check_mva`` caps open termins at ``min(termin.end, as_of)``,
  aligns VAT GL cutoffs on ``gl_posting_date <= as_of``, includes unsettled prior-year
  termins, and maintains ``gl_balance - reference_balance == difference``.
- #112: ``likviditet`` deduplicates direct vs PSD2 bank accounts by both
  ``bank_account_id`` and normalized account number when ``company_bank_account_id`` is ``None``.
- #169: ``avstemming._check_bank`` marks stale bank statements (``to_date < as_of``)
  as ``"avvik"`` instead of ``"avstemt"`` even when diff and unmatched counts are zero.
- #201: dead helper ``_year_balances`` is removed from ``avstemming/service/balances.py``.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.avstemming import _skatt_booking_db, skatt_booking
from myntos.domain.avstemming import service as avstemming_service
from myntos.domain.avstemming.errors import InvalidTaxBookingError
from myntos.domain.avstemming.service import balances as avstemming_balances
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.models import BankStatement, BankStatementFile
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
)
from myntos.domain.faktura import recurring as recurring_service
from myntos.domain.faktura.models import RecurringInterval
from myntos.domain.faktura.service import LineInput
from myntos.domain.identity.models import Organization
from myntos.domain.klienter import service as klienter_service
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    TAX_JOURNAL_DESCRIPTION,
    TAX_JOURNAL_ID,
    TAX_JOURNAL_TYPE,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.models import (
    Company,
    CompanyBankAccount,
    Journal,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.likviditet import service as likviditet_service
from myntos.domain.likviditet.recurring import _recurring_payable_nok
from myntos.domain.likviditet.service.balances import _direct_bank_accounts
from myntos.domain.likviditet.service.types import ForecastCategory
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.integrations import norgesbank
from tests.conftest import register, write
from tests.test_kontoplan import in_app

D = Decimal


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000012",
    organisation_form: str = "AS",
    vat_registered: bool = True,
    first_financial_year: int = 2025,
) -> tuple[int, int]:
    session = register(client, email, full_name="Wave16 Finance Tester")
    user_id = int(session["user"]["id"])
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "Wave16 Finance AS",
            "organisation_form": organisation_form,
            "first_financial_year": first_financial_year,
            "vat_registered": vat_registered,
            "in_foretaksregisteret": organisation_form == "AS",
            "address_line": "Storgata 1",
            "postal_code": "0150",
            "city": "Oslo",
            "bank_account": "15062033158",
        },
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"]), user_id


async def _load_company(db: AsyncSession, company_id: int) -> Company:
    company = await db.get(Company, company_id)
    assert company is not None
    return company


async def _post_manual(
    db: AsyncSession,
    company: Company,
    *,
    tx_date: date,
    gl_date: date | None = None,
    lines: list[tuple[str, Decimal, Decimal, str | None]],
    description: str = "Manuell postering",
) -> Transaction:
    posting_date = gl_date or tx_date
    year = await ledger_service.ensure_financial_year(
        db, company, posting_date.year, on=posting_date
    )
    journal = await db.scalar(
        select(Journal).where(Journal.company_id == company.id, Journal.journal_id == "BILAG")
    )
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id="BILAG",
            description="Bilagsjournal",
            journal_type="bilag",
        )
        db.add(journal)
        await db.flush()
    tx_lines: list[TransactionLine] = []
    for idx, (acc_no, dr, cr, tax_code_str) in enumerate(lines, start=1):
        account = await kontoplan.ensure_seeded_account(db, company=company, number=acc_no)
        tax_code = (
            await ledger_service._resolve_tax_code(db, company, tax_code_str)
            if tax_code_str is not None
            else None
        )
        if tax_code is not None:
            rate = posting.rate_on(tax_code, posting_date)
            tax_base = cr if cr > D("0.00") else dr
            debit_tax = (dr * rate).quantize(D("0.01"))
            credit_tax = (cr * rate).quantize(D("0.01"))
            tx_lines.append(
                TransactionLine(
                    record_id=str(idx),
                    account=account,
                    tax_code=tax_code,
                    tax_rate=rate,
                    tax_base=tax_base,
                    debit_tax_amount=debit_tax,
                    credit_tax_amount=credit_tax,
                    description=description,
                    debit=dr,
                    credit=cr,
                )
            )
        else:
            tx_lines.append(
                TransactionLine(
                    record_id=str(idx),
                    account=account,
                    description=description,
                    debit=dr,
                    credit=cr,
                )
            )
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(db, journal.id, year.year),
        financial_year=year.year,
        period=posting_date.month,
        transaction_date=tx_date,
        gl_posting_date=posting_date,
        description=description,
        voucher_type="manuelt_bilag",
    )
    tx.lines = tx_lines
    posting.post(tx)
    db.add(tx)
    await db.flush()
    return tx


def test_wave16_30_and_32_fx_supplier_payables_and_liquidity(client: TestClient) -> None:
    """#30 & #32: FX supplier invoices use NOK carrying amounts in klienter and likviditet."""
    cid, uid = _setup_company(client, email="w16-fx-sup@example.no", vat_registered=False)

    async def work(db: AsyncSession) -> None:
        company = await _load_company(db, cid)
        supplier = await party_service.create_party(
            db,
            company=company,
            party_type=PartyType.LEVERANDOR,
            name="FX Leverandør GmbH",
            country="DE",
        )
        # EUR 100 @ 11.50 = NOK 1 150.00 (due 2026-04-01). Partial payment EUR 10 = NOK 115.00
        # leaves NOK 1 035.00 open (EUR 90.00). Prior bug did 100 - 115 = -15 <= 0.
        eur_inv = await leverandor_service.register_supplier_invoice(
            db,
            company=company,
            party_id=supplier.id,
            invoice_number="EUR-W16-1",
            invoice_date=date(2026, 3, 10),
            due_date=date(2026, 4, 1),
            description="EUR bill",
            currency="EUR",
            exchange_rate=D("11.500000"),
            exchange_rate_date=date(2026, 3, 10),
            lines=[
                leverandor_service.SupplierInvoiceLineInput(
                    type_code="kontorrekvisita",
                    gross_amount=D("100.00"),
                    tax_code="0",
                )
            ],
            created_by_user_id=uid,
        )
        await leverandor_service.register_payment(
            db,
            company=company,
            supplier_invoice_id=eur_inv.id,
            paid_on=date(2026, 3, 12),
            amount=D("10.00"),
            nok_paid_amount=D("115.00"),
            payment_method=ledger_service.PaymentMethod.BANK,
            created_by_user_id=uid,
            today=date(2026, 4, 15),
        )

        # SEK 1 000 @ 0.95 = NOK 950.00 (overdue 2026-03-01). Paid in full (NOK 950.00).
        # Prior bug did 1000 - 950 = 50 > 0 (falsely kept paid SEK bill open & overdue).
        sek_inv = await leverandor_service.register_supplier_invoice(
            db,
            company=company,
            party_id=supplier.id,
            invoice_number="SEK-W16-1",
            invoice_date=date(2026, 2, 1),
            due_date=date(2026, 3, 1),
            description="SEK bill",
            currency="SEK",
            exchange_rate=D("0.950000"),
            exchange_rate_date=date(2026, 2, 1),
            lines=[
                leverandor_service.SupplierInvoiceLineInput(
                    type_code="kontorrekvisita",
                    gross_amount=D("1000.00"),
                    tax_code="0",
                )
            ],
            created_by_user_id=uid,
        )
        await leverandor_service.register_payment(
            db,
            company=company,
            supplier_invoice_id=sek_inv.id,
            paid_on=date(2026, 2, 15),
            amount=D("1000.00"),
            nok_paid_amount=D("950.00"),
            payment_method=ledger_service.PaymentMethod.BANK,
            created_by_user_id=uid,
            today=date(2026, 4, 15),
        )

        # #30: klienter counts ONLY the unpaid EUR bill (1 open, 1 overdue as of 2026-04-15).
        open_counts, overdue_counts = await klienter_service._open_payables_counts(
            db, [company.id], date(2026, 4, 15)
        )
        assert open_counts.get(company.id, 0) == 1
        assert overdue_counts.get(company.id, 0) == 1

        # #32: likviditet reports NOK -1 035.00 and currency_note with EUR 90,00 and rate 11,5.
        forecast = await likviditet_service.build_cash_forecast(
            db, company, today=date(2026, 3, 20), horizon_days=30, include_mva=False
        )
        sup_events = [
            ev for ev in forecast.events if ev.category is ForecastCategory.LEVERANDORGJELD
        ]
        assert len(sup_events) == 1
        ev = sup_events[0]
        assert ev.amount == D("-1035.00")
        assert ev.currency_note is not None
        assert "EUR 90,00" in ev.currency_note
        assert "11,5" in ev.currency_note

    in_app(client, work)


def test_wave16_31_and_106_tax_booking_locks_dedup_and_journal_savepoint(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#31 & #106: deterministic source_document_id, dedup, reversal reopen, savepoint."""
    cid, uid = _setup_company(client, email="w16-tax@example.no")

    async def work(db: AsyncSession) -> None:
        company = await _load_company(db, cid)
        # Seed opening provision on 2500.
        await _post_manual(
            db,
            company,
            tx_date=date(2025, 12, 31),
            lines=[
                ("8300", D("40000.00"), D("0.00"), None),
                ("2500", D("0.00"), D("40000.00"), None),
            ],
            description="Skatteavsetning 2025",
        )

        # #31: forskuddsskatt gets deterministic source_document_id and rejects duplicate term.
        b1 = await skatt_booking.book_forskuddsskatt(
            db,
            company=company,
            income_year=2025,
            payment_date=date(2026, 2, 15),
            amount=D("15000.00"),
            term=1,
            created_by_user_id=uid,
        )
        assert b1.voucher_id is not None
        tx1 = await db.get(Transaction, b1.voucher_id)
        assert tx1 is not None
        assert tx1.source_document_id == "FORSKUDDSSKATT-2025-T1"

        prev_dup = await skatt_booking.preview_forskuddsskatt(
            db,
            company=company,
            income_year=2025,
            payment_date=date(2026, 2, 15),
            amount=D("15000.00"),
            term=1,
        )
        assert prev_dup.postable is False
        assert (
            prev_dup.blocking_reason is not None and "allerede bokført" in prev_dup.blocking_reason
        )

        with pytest.raises(InvalidTaxBookingError, match="allerede bokført"):
            await skatt_booking.book_forskuddsskatt(
                db,
                company=company,
                income_year=2025,
                payment_date=date(2026, 2, 16),
                amount=D("15000.00"),
                term=1,
                created_by_user_id=uid,
            )

        # Reversing allows booking term 1 again.
        rev_tx = Transaction(
            journal_id=tx1.journal_id,
            transaction_id=await ledger_service._next_voucher_number(db, tx1.journal_id, 2026),
            financial_year=2026,
            period=2,
            transaction_date=date(2026, 2, 17),
            gl_posting_date=date(2026, 2, 17),
            description="Reversering forskuddsskatt",
            voucher_type=tx1.voucher_type,
            reverses_transaction_pk=tx1.id,
            created_by_user_id=uid,
        )
        rev_tx.lines = [
            TransactionLine(
                record_id=str(idx),
                account_id=ln.account_id,
                description=ln.description,
                debit=ln.credit,
                credit=ln.debit,
            )
            for idx, ln in enumerate(tx1.lines, start=1)
        ]
        posting.post(rev_tx)
        db.add(rev_tx)
        await db.flush()
        b1_rebook = await skatt_booking.book_forskuddsskatt(
            db,
            company=company,
            income_year=2025,
            payment_date=date(2026, 2, 17),
            amount=D("15000.00"),
            term=1,
            created_by_user_id=uid,
        )
        assert b1_rebook.voucher_id is not None

        # #31: skatteoppgjor gets deterministic source_document_id and rejects duplicate.
        s1 = await skatt_booking.book_skatteoppgjor(
            db,
            company=company,
            income_year=2025,
            settlement_date=date(2026, 10, 15),
            assessed_tax=D("40000.00"),
            book_bank_settlement=False,
            created_by_user_id=uid,
        )
        assert s1.voucher_id is not None
        stx = await db.get(Transaction, s1.voucher_id)
        assert stx is not None and stx.source_document_id == "SKATTEOPPGJOR-2025"

        with pytest.raises(InvalidTaxBookingError, match="allerede bokført"):
            await skatt_booking.book_skatteoppgjor(
                db,
                company=company,
                income_year=2025,
                settlement_date=date(2026, 10, 16),
                assessed_tax=D("40000.00"),
                book_bank_settlement=False,
                created_by_user_id=uid,
            )

        # #106: _tax_journal recovers from IntegrityError inside begin_nested().
        org = await db.get(Organization, company.organization_id)
        assert org is not None
        other_cid_resp = await ledger_service.create_company(
            db,
            organization=org,
            orgnr="910000004",
            name="Wave16 Journal Race AS",
            organisation_form="AS",
            first_financial_year=2026,
            vat_registered=False,
            created_by_user_id=uid,
        )
        existing_journal = Journal(
            company_id=other_cid_resp.id,
            journal_id=TAX_JOURNAL_ID,
            description=TAX_JOURNAL_DESCRIPTION,
            journal_type=TAX_JOURNAL_TYPE,
        )
        db.add(existing_journal)
        await db.flush()

        real_scalar = db.scalar
        calls = 0

        async def _raced_scalar(stmt: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal calls
            if "journal" in str(stmt).lower():
                calls += 1
                if calls == 1:
                    return None
            return await real_scalar(stmt, *args, **kwargs)

        monkeypatch.setattr(db, "scalar", _raced_scalar)
        # Flush raises IntegrityError inside savepoint because row already exists.
        recovered = await _skatt_booking_db._tax_journal(db, other_cid_resp, for_update=True)
        assert recovered.id == existing_journal.id

        # Session remains clean and usable after savepoint rollback.
        count = await db.scalar(
            select(func.count(Journal.id)).where(
                Journal.company_id == other_cid_resp.id,
                Journal.journal_id == TAX_JOURNAL_ID,
            )
        )
        assert count == 1

    in_app(client, work)


def test_wave16_33_recurring_reverse_charge_fx_and_anchor_day(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#33: reverse_charge zeroes VAT, FX converts or warns/excludes, anchor_day keeps 31st."""
    cid, uid = _setup_company(client, email="w16-rec@example.no", first_financial_year=2026)
    setup_resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={"email": "faktura@w16.no", "recurring_default_channel": "auto"},
    )
    assert setup_resp.status_code == 200, setup_resp.text

    async def work(db: AsyncSession) -> None:
        company = await _load_company(db, cid)
        await ledger_service.ensure_financial_year(db, company, 2026, on=date(2026, 1, 1))
        customer = await party_service.create_party(
            db,
            company=company,
            party_type=PartyType.KUNDE,
            name="Utland Kunde GmbH",
            country="DE",
        )

        # Reverse-charge NOK template anchored on Jan 31 with 0 payment terms:
        # must emit Jan 31, Feb 28, Mar 31 (NOT Mar 28) at exact net 1 000.00 (no +25% VAT).
        rc_tpl = await recurring_service.create_recurring(
            db,
            company=company,
            party_id=customer.id,
            title="Omvendt avgiftsplikt",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=date(2026, 1, 31),
            payment_terms_days=0,
            reverse_charge=True,
            lines=[
                LineInput(
                    description="Rådgivning",
                    quantity=D("1"),
                    unit_code="EA",
                    unit_price=D("1000.00"),
                    tax_code="3",
                )
            ],
            created_by_user_id=uid,
        )
        assert rc_tpl.anchor_day == 31

        # EUR template with 25% code 3: converted at mocked 11.5000 -> 1 250.00 * 11.50 = 14 375.00.
        await recurring_service.create_recurring(
            db,
            company=company,
            party_id=customer.id,
            title="EUR Lisens",
            interval=RecurringInterval.KVARTALSVIS,
            next_issue_date=date(2026, 2, 15),
            payment_terms_days=0,
            currency_code="EUR",
            lines=[
                LineInput(
                    description="Lisens",
                    quantity=D("1"),
                    unit_code="EA",
                    unit_price=D("1000.00"),
                    tax_code="3",
                )
            ],
            created_by_user_id=uid,
        )

        async def _fake_rate(ccy: str, *, on: date) -> norgesbank.Rate:
            if ccy == "EUR":
                return norgesbank.Rate("EUR", on, D("11.5000"))
            raise norgesbank.RateUnavailableError("no rate")

        await db.commit()
        monkeypatch.setattr(norgesbank, "rate_for", _fake_rate)

        forecast = await likviditet_service.build_cash_forecast(
            db, company, today=date(2026, 1, 15), horizon_days=90, include_mva=False
        )
        rc_events = [
            (ev.event_date, ev.amount)
            for ev in forecast.events
            if ev.reference == "Omvendt avgiftsplikt"
        ]
        assert rc_events == [
            (date(2026, 1, 31), D("1000.00")),
            (date(2026, 2, 28), D("1000.00")),
            (date(2026, 3, 31), D("1000.00")),
        ]
        eur_events = [ev for ev in forecast.events if ev.reference == "EUR Lisens"]
        assert len(eur_events) == 1
        assert eur_events[0].amount == D("14375.00")
        assert (
            eur_events[0].currency_note is not None
            and "EUR 1 250,00" in eur_events[0].currency_note
        )

        # Direct helper check: without FX rate, returns ZERO instead of 1:1 NOK.
        eur_tpl_only = await recurring_service.create_recurring(
            db,
            company=company,
            party_id=customer.id,
            title="USD Ingen Kurs",
            interval=RecurringInterval.AARLIG,
            next_issue_date=date(2026, 2, 20),
            payment_terms_days=0,
            currency_code="USD",
            lines=[
                LineInput(
                    description="SaaS",
                    quantity=D("1"),
                    unit_code="EA",
                    unit_price=D("500.00"),
                    tax_code="5",
                )
            ],
            created_by_user_id=uid,
        )
        assert _recurring_payable_nok(company, eur_tpl_only, [], {}, date(2026, 2, 20)) == D("0.00")
        await db.commit()

        # Forecast with unavailable USD rate excludes it and emits a warning.
        forecast_missing_fx = await likviditet_service.build_cash_forecast(
            db, company, today=date(2026, 1, 15), horizon_days=90, include_mva=False
        )
        assert not any(ev.reference == "USD Ingen Kurs" for ev in forecast_missing_fx.events)
        assert any("USD" in w and "valutakurs" in w for w in forecast_missing_fx.warnings)

    in_app(client, work)


def test_wave16_34_and_111_mva_cutoff_and_2740_backwards_allocation(client: TestClient) -> None:
    """#34 & #111: VAT GL/melding cutoffs match <= as_of and 2740 allocates per settled term."""
    cid, uid = _setup_company(client, email="w16-mva@example.no", first_financial_year=2025)

    async def work(db: AsyncSession) -> None:
        company = await _load_company(db, cid)
        # 2025 Termin 6 (nov-des 2025): sale 10 000 + 2 500 VAT -> due 2026-02-10.
        await _post_manual(
            db,
            company,
            tx_date=date(2025, 11, 20),
            lines=[
                ("1920", D("12500.00"), D("0.00"), None),
                ("3000", D("0.00"), D("10000.00"), "3"),
                ("2700", D("0.00"), D("2500.00"), None),
            ],
            description="2025 T6 salg",
        )
        t6_2025 = Termin(PeriodType.TO_MAANEDER, 2025, 6)
        settle_2025 = await mva_service.post_settlement(
            db, company=company, termin=t6_2025, created_by_user_id=uid
        )
        assert settle_2025 is not None
        db.add(
            MvaFiling(
                company_id=company.id,
                category=Meldingskategori.ALMINNELIG.value,
                period_type=PeriodType.TO_MAANEDER.value,
                year=2025,
                period_index=6,
                status=FilingStatus.SENDT.value,
                reference="ref-2025-t6",
                melding_xml="<mva/>",
                validation_status="ok",
                validation_xml="<val/>",
                content_hash="h-2025-t6",
                fastsatt_merverdiavgift=D("2500.00"),
                lines=[],
                settlement_transaction_pk=settle_2025.id,
                payment_due=date(2026, 2, 10),
            )
        )

        # 2026 Termin 1 (jan-feb 2026): sale 20 000 + 5 000 VAT -> due 2026-04-10.
        await _post_manual(
            db,
            company,
            tx_date=date(2026, 1, 20),
            lines=[
                ("1920", D("25000.00"), D("0.00"), None),
                ("3000", D("0.00"), D("20000.00"), "3"),
                ("2700", D("0.00"), D("5000.00"), None),
            ],
            description="2026 T1 salg",
        )
        t1_2026 = Termin(PeriodType.TO_MAANEDER, 2026, 1)
        settle_2026_t1 = await mva_service.post_settlement(
            db, company=company, termin=t1_2026, created_by_user_id=uid
        )
        assert settle_2026_t1 is not None
        db.add(
            MvaFiling(
                company_id=company.id,
                category=Meldingskategori.ALMINNELIG.value,
                period_type=PeriodType.TO_MAANEDER.value,
                year=2026,
                period_index=1,
                status=FilingStatus.SENDT.value,
                reference="ref-2026-t1",
                melding_xml="<mva/>",
                validation_status="ok",
                validation_xml="<val/>",
                content_hash="h-2026-t1",
                fastsatt_merverdiavgift=D("5000.00"),
                lines=[],
                settlement_transaction_pk=settle_2026_t1.id,
                payment_due=date(2026, 4, 10),
            )
        )

        # 2026 Termin 2 (mar-apr 2026):
        # - 10 000 + 2 500 VAT posted on 2026-03-10 (<= as_of 2026-03-20)
        # - 40 000 + 10 000 VAT posted on 2026-04-15 (> as_of 2026-03-20)
        await _post_manual(
            db,
            company,
            tx_date=date(2026, 3, 10),
            lines=[
                ("1920", D("12500.00"), D("0.00"), None),
                ("3000", D("0.00"), D("10000.00"), "3"),
                ("2700", D("0.00"), D("2500.00"), None),
            ],
            description="2026 T2 mars salg",
        )
        await _post_manual(
            db,
            company,
            tx_date=date(2026, 4, 15),
            lines=[
                ("1920", D("50000.00"), D("0.00"), None),
                ("3000", D("0.00"), D("40000.00"), "3"),
                ("2700", D("0.00"), D("10000.00"), None),
            ],
            description="2026 T2 april salg etter as_of",
        )

        # Partial payment of 1 000 against 2740 -> total owed 2740 = 6 500 (5 000 T1 + 1 500 T6).
        await _post_manual(
            db,
            company,
            tx_date=date(2026, 2, 12),
            lines=[
                (VAT_SETTLEMENT_ACCOUNT, D("1000.00"), D("0.00"), None),
                ("1920", D("0.00"), D("1000.00"), None),
            ],
            description="Delbetaling mva",
        )
        await db.flush()

        as_of = date(2026, 3, 20)
        # #34: Forecast allocates 2740 backwards (5 000 due 2026-04-10, 1 500 overdue 2026-02-10),
        # and caps T2 open VAT at 2 500 (ignoring 2026-04-15 posting).
        forecast = await likviditet_service.build_cash_forecast(
            db,
            company,
            today=as_of,
            horizon_days=90,
            include_recurring=False,
            include_payroll=False,
        )
        mva_overdue = [ev for ev in forecast.overdue_items if ev.category is ForecastCategory.MVA]
        mva_upcoming = [ev for ev in forecast.events if ev.category is ForecastCategory.MVA]
        assert [(ev.event_date, ev.amount) for ev in mva_overdue] == [
            (date(2026, 2, 10), D("-1500.00"))
        ]
        assert [(ev.event_date, ev.amount) for ev in mva_upcoming] == [
            (date(2026, 4, 10), D("-5000.00")),
            (date(2026, 6, 10), D("-2500.00")),
        ]

        # #111: Avstemming as_of 2026-03-20 preserves gl_balance - reference_balance == difference
        # and caps T2 at 2 500.00 (not 12 500.00).
        report = await avstemming_service.build_reconciliation(
            db, company, year=2026, as_of=as_of, today=as_of, include_psd2=False
        )
        mva_check = next(c for c in report.checks if c.code == "mva")
        assert mva_check.gl_balance is not None and mva_check.reference_balance is not None
        assert mva_check.gl_balance - mva_check.reference_balance == mva_check.difference
        assert mva_check.gl_balance == D("9000.00")  # 2500 (T2 <= as_of) + 6500 (2740)
        assert mva_check.reference_balance == D("7500.00")  # 2500 (T2 <= as_of) + 5000 (T1 not due)
        assert mva_check.difference == D("1500.00")  # overdue T6 2025 residual on 2740

        # #111: Check gl_posting_date vs transaction_date alignment when they differ.
        await _post_manual(
            db,
            company,
            tx_date=date(2026, 3, 25),
            gl_date=date(2026, 3, 18),
            lines=[
                ("1920", D("1250.00"), D("0.00"), None),
                ("3000", D("0.00"), D("1000.00"), "3"),
                ("2700", D("0.00"), D("250.00"), None),
            ],
            description="Bokført før as_of, bilagsdato etter",
        )
        report2 = await avstemming_service.build_reconciliation(
            db, company, year=2026, as_of=as_of, today=as_of, include_psd2=False
        )
        mva_check2 = next(c for c in report2.checks if c.code == "mva")
        assert mva_check2.gl_balance == D("9250.00")
        assert mva_check2.reference_balance == D("7750.00")
        assert mva_check2.difference == D("1500.00")

    in_app(client, work)


def test_wave16_112_direct_vs_psd2_dedup_by_account_number(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#112: unlinked PSD2 row dedups direct account by normalized account number."""
    cid, _uid = _setup_company(client, email="w16-dedup@example.no", vat_registered=False)

    async def work(db: AsyncSession) -> None:
        company = await _load_company(db, cid)
        acct = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id)
        )
        assert acct is not None
        now = utc_now()
        consent = BankConsent(
            company_id=company.id,
            provider="ztl",
            external_consent_id="c-w16-112",
            status=BankConsentStatus.AKTIV.value,
            granted_at=now,
            expires_at=now + timedelta(days=90),
        )
        db.add(consent)
        await db.flush()
        # Intentionally leave company_bank_account_id=None and format BBAN with dots/spaces.
        db.add(
            BankConnectedAccount(
                company_id=company.id,
                consent_id=consent.id,
                company_bank_account_id=None,
                external_account_id="ext-112",
                name="Driftskonto PSD2",
                bban="1506.20.33158",
                currency="NOK",
                booked_balance=D("50000.00"),
                available_balance=D("49000.00"),
                balance_fetched_at=now,
            )
        )
        await db.flush()

        acct_id = acct.id

        class _FakeConn:
            last_synced_at: datetime | None = now

        class _FakeSource:
            bank_account_id = acct_id
            source_name = "Direkte bank"
            balance = D("50000.00")
            balance_date = date(2026, 3, 20)

        monkeypatch.setattr(
            bank_service,
            "direct_connections_by_account",
            AsyncMock(return_value={company.id: {acct.id: _FakeConn()}}),
        )
        monkeypatch.setattr(
            bank_service,
            "bank_account_sources",
            AsyncMock(return_value=[_FakeSource()]),
        )

        # Direct helper deduplicates by normalized account number.
        deduped = await _direct_bank_accounts(
            db,
            company,
            already_counted=(),
            already_counted_accounts=("1506.20.33158",),
        )
        assert deduped == ()

        # End-to-end forecast counts 50 000.00 ONCE, not 100 000.00.
        forecast = await likviditet_service.build_cash_forecast(
            db, company, today=date(2026, 3, 20), include_mva=False, include_payroll=False
        )
        assert len(forecast.live_bank_accounts) == 1
        assert forecast.live_booked_total == D("50000.00")

    in_app(client, work)


def test_wave16_169_stale_bank_statement_marks_avvik_and_201_dead_helper_removed(
    client: TestClient,
) -> None:
    """#169 & #201: statement ending before as_of yields avvik; _year_balances is gone."""
    assert not hasattr(avstemming_balances, "_year_balances")
    cid, _uid = _setup_company(client, email="w16-bank@example.no", vat_registered=False)

    async def work(db: AsyncSession) -> None:
        company = await _load_company(db, cid)
        acct = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == company.id)
        )
        assert acct is not None
        stmt_file = BankStatementFile(
            company_id=company.id,
            sha256="a" * 64,
            filename="feb.xml",
            content_type="application/xml",
            byte_size=128,
            storage_key="test/feb.xml",
            camt_version="camt.053.001.02",
        )
        db.add(stmt_file)
        await db.flush()
        db.add(
            BankStatement(
                company_id=company.id,
                file_id=stmt_file.id,
                bank_account_id=acct.id,
                statement_ref="STMT-FEB",
                from_date=date(2026, 2, 1),
                to_date=date(2026, 2, 28),
                opening_balance=D("0.00"),
                closing_balance=D("0.00"),
                has_verified_balance=True,
            )
        )
        await db.flush()

        # Exact match on 2026-02-28 -> avstemt.
        rep_feb = await avstemming_service.build_reconciliation(
            db,
            company,
            year=2026,
            as_of=date(2026, 2, 28),
            today=date(2026, 3, 31),
            include_psd2=False,
        )
        bank_feb = next(c for c in rep_feb.checks if c.code == "bank")
        assert bank_feb.status == "avstemt"

        # Same Feb statement evaluated as of 2026-03-31 -> avvik (stale statement).
        rep_mar = await avstemming_service.build_reconciliation(
            db,
            company,
            year=2026,
            as_of=date(2026, 3, 31),
            today=date(2026, 3, 31),
            include_psd2=False,
        )
        bank_mar = next(c for c in rep_mar.checks if c.code == "bank")
        assert bank_mar.status == "avvik"
        assert any("før avstemmingsdato" in issue for issue in bank_mar.issues)

    in_app(client, work)
