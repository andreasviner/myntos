"""Wave 15 behavioral regression tests for domain-ops (all 16 `#523` findings).

Covers `#26`, `#27`, `#28`, `#29`, `#30`, `#56`, `#57`, `#58`, `#59`, `#60`,
`#61`, `#62`, `#89`, `#90`, `#101`, and `#102`.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.amelding.models import AmeldingStatus, AmeldingSubmission
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg import regnskapsmessig as anlegg_regnskapsmessig
from myntos.domain.anlegg.errors import InvalidFixedAssetError
from myntos.domain.attestering import service as attestering_service
from myntos.domain.attestering.models import DocumentKind, RequiredApproverRole, RuleDocumentKind
from myntos.domain.avstemming import service as avstemming_service
from myntos.domain.avstemming.service.bank import _load_psd2_bank_snapshot
from myntos.domain.avtaler import service as avtaler_service
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
)
from myntos.domain.budsjett import service as budsjett_service
from myntos.domain.crm import service as crm_service
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.firmakort import service as firmakort_service
from myntos.domain.firmakort.errors import CardTransactionStateError
from myntos.domain.firmakort.models import CardIssuer, CardTransaction, CardTxStatus
from myntos.domain.forening import service as forening_service
from myntos.domain.frister import calendar_feed
from myntos.domain.frister import service as frister_service
from myntos.domain.frister.rules import Kind
from myntos.domain.frister.types import DoneBy
from myntos.domain.identity.models import OrganizationRole, User
from myntos.domain.klienter import service as klienter_service
from myntos.domain.koblinger import booking as koblinger_booking
from myntos.domain.koblinger import service as koblinger_service
from myntos.domain.koblinger.adapters._shopify_parsing import build_refund_event
from myntos.domain.koblinger.adapters.woocommerce import WooCommerceAdapter
from myntos.domain.koblinger.canonical import (
    CanonicalCommerceEvent,
    CanonicalPaymentLine,
    CanonicalSaleLine,
    EventKind,
    SaleLineCategory,
    serialize_canonical_event,
)
from myntos.domain.koblinger.errors import ConnectorEventAlreadyBookedError
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.konsern import reports as konsern_reports
from myntos.domain.laan import service as laan_service
from myntos.domain.laan.errors import LoanStateError
from myntos.domain.laan.models import (
    LoanEventType,
    LoanInterestSettlement,
    LoanType,
    RepaymentType,
)
from myntos.domain.lager import service as lager_service
from myntos.domain.lager.errors import InsufficientStockError
from myntos.domain.lager.models import MovementKind, ValuationMethod
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    CREDIT_NOTE_REFUND_VOUCHER_TYPE,
    PAYROLL_JOURNAL_ID,
    RECEIVABLES_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    CompanyBankAccount,
    Journal,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.likviditet import service as likviditet_service
from myntos.domain.likviditet.service.balances import _live_psd2_context
from myntos.domain.lonn.models import (
    Employee,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollVariableLine,
)
from myntos.domain.produkter import service as produkter_service
from myntos.domain.produkter.models import Product
from myntos.domain.verdipapirer import service as vp_service
from myntos.domain.verdipapirer.errors import InvalidOwnedSecurityError, SecurityStateError
from tests.conftest import register, write
from tests.test_kontoplan import in_app

D = Decimal


def _setup_company(
    client: TestClient, *, email: str, orgnr: str = "910000012", vat_registered: bool = True
) -> int:
    session = register(client, email, full_name="Wave15 Tester")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": f"Wave15 {email}",
            "first_financial_year": 2025,
            "vat_registered": vat_registered,
            "organisation_form": "AS",
            "bank_account": "15062033158",
        },
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


async def _load(db: AsyncSession, cid: int, email: str) -> tuple[Company, User]:
    comp = await db.scalar(select(Company).where(Company.id == cid))
    user = await db.scalar(select(User).where(User.email == email))
    assert comp is not None and user is not None
    return comp, user


def _capture_sql(db: AsyncSession) -> tuple[list[str], Any]:
    queries: list[str] = []

    def _on_exec(_c: Any, _cur: Any, stmt: str, _p: Any, _ctx: Any, _em: Any) -> None:
        queries.append(" ".join(stmt.split()))

    event.listen(db.get_bind(), "before_cursor_execute", _on_exec)
    return queries, _on_exec


def _detach_sql(db: AsyncSession, listener: Any) -> None:
    event.remove(db.get_bind(), "before_cursor_execute", listener)


async def _post_voucher(
    db: AsyncSession,
    comp: Company,
    journal_id: str,
    tx_date: date,
    dr: Account,
    cr: Account,
    amount: Decimal,
    *,
    voucher_type: str = "bilag",
    settles_doc: int | None = None,
    party_id: int | None = None,
) -> Transaction:
    fy = await ledger_service.ensure_financial_year(db, comp, tx_date.year, on=tx_date)
    j = await db.scalar(
        select(Journal).where(Journal.company_id == comp.id, Journal.journal_id == journal_id)
    )
    if j is None:
        j = Journal(
            company_id=comp.id,
            journal_id=journal_id,
            description=journal_id,
            journal_type="diverse",
        )
        db.add(j)
        await db.flush()
    tx = Transaction(
        journal_id=j.id,
        transaction_id=await ledger_service._next_voucher_number(db, j.id, fy.year),
        financial_year=fy.year,
        period=tx_date.month,
        transaction_date=tx_date,
        gl_posting_date=tx_date,
        description="Testbilag",
        voucher_type=voucher_type,
        lines=[
            TransactionLine(
                record_id="1", account=dr, description="D", debit=amount, credit=D("0.00")
            ),
            TransactionLine(
                record_id="2",
                account=cr,
                description="C",
                debit=D("0.00"),
                credit=amount,
                settles_document_pk=settles_doc,
                party_id=party_id,
            ),
        ],
    )
    posting.post(tx)
    db.add(tx)
    await db.flush()
    return tx


def test_koblinger_ignore_restore_book_voucher_guard_wave15(client: TestClient) -> None:
    """#26: Guard ignore_event, restore_event, and book_commerce_event on booked_voucher_id."""
    cid = _setup_company(client, email="kob26@example.no")

    async def work(db: AsyncSession) -> None:
        comp, user = await _load(db, cid, "kob26@example.no")
        conn = CommerceConnection(
            company_id=comp.id,
            public_id="conn-26",
            provider="shopify",
            display_name="Shop",
            auth_mode="api_key",
            status="active",
            config_json={},
        )
        db.add(conn)
        await db.flush()
        canonical = CanonicalCommerceEvent(
            external_event_id="ev-26",
            kind=EventKind.DAILY_SALES,
            provider="shopify",
            event_date=date(2025, 2, 10),
            reference="SH-26",
            description="Dagssalg",
            currency="NOK",
            gross_sales=D("1250.00"),
            refunds=D("0.00"),
            fees=D("0.00"),
            net_amount=D("1250.00"),
            transaction_count=1,
            sales_lines=(
                CanonicalSaleLine(
                    gross_amount=D("1250.00"),
                    vat_rate_pct=D("25"),
                    category=SaleLineCategory.PRODUCT,
                ),
            ),
            fee_lines=(),
            payment_lines=(CanonicalPaymentLine(method="card", amount=D("1250.00")),),
        )
        ev = CommerceEvent(
            company_id=comp.id,
            connection_id=conn.id,
            provider="shopify",
            external_event_id="ev-26",
            event_kind=EventKind.DAILY_SALES.value,
            event_date=date(2025, 2, 10),
            reference="SH-26",
            description="Dagssalg",
            currency="NOK",
            gross_sales=D("1250.00"),
            refunds=D("0.00"),
            fees=D("0.00"),
            net_amount=D("1250.00"),
            transaction_count=1,
            status="pending",
            needs_review=False,
            canonical_payload=serialize_canonical_event(canonical),
        )
        db.add(ev)
        await db.flush()

        booked = await koblinger_booking.book_commerce_event(
            db, company=comp, connection=conn, event_row=ev, user=user
        )
        assert ev.status == "booked" and ev.booked_voucher_id == booked.voucher_id

        with pytest.raises(ConnectorEventAlreadyBookedError):
            await koblinger_service.ignore_event(db, company=comp, event_id=ev.id)
        with pytest.raises(ConnectorEventAlreadyBookedError):
            await koblinger_service.restore_event(db, company=comp, event_id=ev.id)

        # Simulate stale status="pending" with active booked_voucher_id -> all three refuse!
        ev.status = "pending"
        await db.flush()
        for coro in (
            koblinger_service.ignore_event(db, company=comp, event_id=ev.id),
            koblinger_service.restore_event(db, company=comp, event_id=ev.id),
            koblinger_booking.book_commerce_event(
                db, company=comp, connection=conn, event_row=ev, user=user
            ),
        ):
            with pytest.raises(ConnectorEventAlreadyBookedError):
                await coro

        await ledger_service.reverse_cash_flow(
            db,
            company=comp,
            voucher_pk=booked.voucher_id,
            created_by_user_id=user.id,
        )
        ignored = await koblinger_service.ignore_event(db, company=comp, event_id=ev.id)
        assert ignored.status == "ignored" and ignored.booked_voucher_id is None
        assert (
            await koblinger_service.restore_event(db, company=comp, event_id=ev.id)
        ).status == "pending"

    in_app(client, work)


def test_firmakort_locking_and_liability_account_guard_wave15(client: TestClient) -> None:
    """#27: Reject liability_account edits when BOKFORT rows exist & lock Card -> Tx ASC."""
    cid = _setup_company(client, email="kort27@example.no")

    async def work(db: AsyncSession) -> None:
        comp, user = await _load(db, cid, "kort27@example.no")
        await kontoplan.create_account(
            db,
            company=comp,
            number="2389",
            description="Annen kortgjeld",
            account_type=AccountType.GJELD,
        )
        card = await firmakort_service.create_card(
            db,
            company=comp,
            card_name="Eurocard",
            last_four="4321",
            issuer=CardIssuer.EUROCARD,
            holder_name="Kari",
            created_by_user_id=user.id,
        )
        tx = CardTransaction(
            company_id=comp.id,
            card_id=card.id,
            tx_date=date(2025, 3, 1),
            merchant="Kontor AS",
            description="Papir",
            amount=D("500.00"),
            currency="NOK",
            dedup_hash="h" * 64,
            status=CardTxStatus.UAVSTEMT.value,
            receipt_missing=False,
        )
        db.add(tx)
        await db.flush()

        queries, listener = _capture_sql(db)
        try:
            await firmakort_service.book_transaction(
                db, company=comp, tx_id=tx.id, expense_account="6800", tax_code="1", user_id=user.id
            )
        finally:
            _detach_sql(db, listener)
        c_idx = next(i for i, q in enumerate(queries) if "FROM corporate_card " in q)
        assert any("FROM corporate_card_tx" in q for q in queries[c_idx + 1 :])

        with pytest.raises(CardTransactionStateError, match="gjeldskonto"):
            await firmakort_service.update_card(
                db, company=comp, card_id=card.id, liability_account="2389"
            )
        with pytest.raises(CardTransactionStateError, match="slettes"):
            await firmakort_service.delete_card(db, company=comp, card_id=card.id)

        await firmakort_service.reverse_booked_transaction(
            db,
            company=comp,
            tx_id=tx.id,
            explanation="Feil bilag på firmakort, reverseres",
            user_id=user.id,
        )
        updated = await firmakort_service.update_card(
            db, company=comp, card_id=card.id, liability_account="2389"
        )
        assert updated.liability_account == "2389"
        await firmakort_service.delete_card(db, company=comp, card_id=card.id)

    in_app(client, work)


def test_klienter_receivables_draft_partial_credit_and_fx_wave15(client: TestClient) -> None:
    """#28: Draft/partial credit notes & partial NOK payments on FX invoices stay open."""
    cid = _setup_company(client, email="kli28@example.no")

    async def work(db: AsyncSession) -> None:
        comp, _ = await _load(db, cid, "kli28@example.no")
        cust = await party_service.create_party(
            db, company=comp, party_type=PartyType.KUNDE, name="Kunde 28 AS"
        )
        bank = await kontoplan.ensure_seeded_account(db, company=comp, number="1920")
        ar = await kontoplan.ensure_seeded_account(db, company=comp, number=RECEIVABLES_ACCOUNT)

        def _doc(
            dtype: DocumentType,
            st: InvoiceStatus,
            no: int | None,
            amt: Decimal,
            *,
            ccy: str = "NOK",
            fx: Decimal | None = None,
            credits: int | None = None,
        ) -> SalesDocument:
            d = SalesDocument(
                company_id=comp.id,
                party_id=cust.id,
                buyer_name=cust.name,
                seller_name=comp.name,
                document_type=dtype,
                status=st,
                document_number=no,
                issue_date=date(2025, 1, 10) if st is InvoiceStatus.UTSTEDT else None,
                issued_at=datetime(2025, 1, 10, tzinfo=UTC)
                if st is InvoiceStatus.UTSTEDT
                else None,
                delivery_date=date(2025, 1, 10),
                due_date=date(2025, 1, 20),
                currency_code=ccy,
                exchange_rate=fx,
                credits_document_pk=credits,
                lines=[
                    SalesDocumentLine(
                        line_no=1,
                        description="Tjeneste",
                        quantity=D("1"),
                        unit_price=amt,
                        tax_code="0",
                        tax_rate=D("0"),
                        income_account_number="3000",
                        net_amount=amt,
                        vat_amount=D("0.00"),
                    )
                ],
            )
            db.add(d)
            return d

        inv1 = _doc(DocumentType.FAKTURA, InvoiceStatus.UTSTEDT, 1, D("1000.00"))
        inv2 = _doc(DocumentType.FAKTURA, InvoiceStatus.UTSTEDT, 2, D("1000.00"))
        inv3 = _doc(DocumentType.FAKTURA, InvoiceStatus.UTSTEDT, 3, D("1000.00"))
        inv4 = _doc(
            DocumentType.FAKTURA,
            InvoiceStatus.UTSTEDT,
            4,
            D("1000.00"),
            ccy="EUR",
            fx=D("11.500000"),
        )
        await db.flush()
        _doc(DocumentType.KREDITNOTA, InvoiceStatus.UTKAST, None, D("1000.00"), credits=inv1.id)
        _doc(DocumentType.KREDITNOTA, InvoiceStatus.UTSTEDT, 5, D("400.00"), credits=inv2.id)
        _doc(DocumentType.KREDITNOTA, InvoiceStatus.UTSTEDT, 6, D("1000.00"), credits=inv3.id)
        await db.flush()

        await _post_voucher(
            db,
            comp,
            "BANK",
            date(2025, 1, 15),
            bank,
            ar,
            D("1500.00"),
            voucher_type="innbetaling",
            settles_doc=inv4.id,
            party_id=cust.id,
        )
        await _post_voucher(
            db,
            comp,
            "BANK",
            date(2025, 1, 16),
            bank,
            ar,
            D("10000.00"),
            voucher_type=CREDIT_NOTE_REFUND_VOUCHER_TYPE,
            settles_doc=inv4.id,
            party_id=cust.id,
        )
        open_c, overdue_c = await klienter_service._open_receivables_counts(
            db, [comp.id], date(2025, 2, 1)
        )
        assert open_c.get(comp.id) == 3 and overdue_c.get(comp.id) == 3

    in_app(client, work)


def test_psd2_overlapping_consents_deduplicated_wave15(client: TestClient) -> None:
    """#29: Overlapping UTLOP_SNART + renewed AKTIV consents never double balances or counts."""
    cid = _setup_company(client, email="psd29@example.no")

    async def work(db: AsyncSession) -> None:
        comp, _ = await _load(db, cid, "psd29@example.no")
        ba = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == comp.id)
        )
        assert ba is not None
        now = datetime.now(UTC)
        old_c = BankConsent(
            company_id=comp.id,
            provider="ztl",
            external_consent_id="old-29",
            status=BankConsentStatus.UTLOP_SNART.value,
            granted_at=now - timedelta(days=85),
            expires_at=now + timedelta(days=5),
            created_at=now - timedelta(days=85),
        )
        new_c = BankConsent(
            company_id=comp.id,
            provider="ztl",
            external_consent_id="new-29",
            status=BankConsentStatus.AKTIV.value,
            granted_at=now - timedelta(days=1),
            expires_at=now + timedelta(days=89),
            created_at=now - timedelta(days=1),
        )
        db.add_all([old_c, new_c])
        await db.flush()

        def _acct(
            c: BankConsent,
            ext: str,
            booked: str,
            avail: str,
            *,
            ba_id: int | None = None,
            bban: str | None = None,
            iban: str | None = None,
        ) -> BankConnectedAccount:
            return BankConnectedAccount(
                company_id=comp.id,
                consent_id=c.id,
                company_bank_account_id=ba_id,
                external_account_id=ext,
                name="Konto",
                bban=bban,
                iban=iban,
                currency="NOK",
                booked_balance=D(booked),
                available_balance=D(avail),
                created_at=c.created_at,
            )

        db.add_all(
            [
                _acct(old_c, "o1", "50000.00", "45000.00", ba_id=ba.id, bban="15062033158"),
                _acct(new_c, "n1", "60000.00", "55000.00", ba_id=ba.id, bban="15062033158"),
                _acct(old_c, "o2", "10000.00", "10000.00", bban="1234.56.78901"),
                _acct(new_c, "n2", "12000.00", "12000.00", iban="NO93 1234 5678 901"),
                _acct(old_c, "shared-3", "3000.00", "3000.00"),
                _acct(new_c, "shared-3", "4000.00", "4000.00"),
            ]
        )
        await db.flush()

        liq_snaps, _, _ = await _live_psd2_context(db, comp)
        assert len(liq_snaps) == 3
        assert sum((s.booked_balance or D("0") for s in liq_snaps), D("0")) == D("76000.00")
        assert all(s.consent_status == BankConsentStatus.AKTIV.value for s in liq_snaps)

        av_snaps, booked_tot, avail_tot, _, _ = await _load_psd2_bank_snapshot(db, comp)
        assert len(av_snaps) == 3 and booked_tot == D("76000.00") and avail_tot == D("71000.00")

        psd2_map = await klienter_service._psd2_status_by_company(db, [comp.id], now=now)
        assert psd2_map[comp.id].connected_accounts == 3

    in_app(client, work)


def test_verdipapirer_valuation_backdated_sale_snitt_acquired_on_wave15(client: TestClient) -> None:
    """#30: Reject 0-share valuation; guard backdated sales, snitt KJOP, & recompute acquired_on."""
    cid = _setup_company(client, email="vp30@example.no")

    async def work(db: AsyncSession) -> None:
        comp, user = await _load(db, cid, "vp30@example.no")
        sec = await vp_service.create_security(
            db,
            company=comp,
            created_by_user_id=user.id,
            data=vp_service.SecurityInput(
                security_type="aksje_norsk", name="Aksje ASA", account_code="1810"
            ),
        )
        with pytest.raises(InvalidOwnedSecurityError, match="0 andeler"):
            await vp_service.record_security_valuation(
                db,
                company=comp,
                security_id=sec.id,
                created_by_user_id=user.id,
                data=vp_service.SecurityValuationInput(
                    event_date=date(2025, 12, 31), new_book_value=D("500.00")
                ),
            )

        _, buy1, _ = await vp_service.record_security_purchase(
            db,
            company=comp,
            security_id=sec.id,
            created_by_user_id=user.id,
            data=vp_service.SecurityPurchaseInput(
                event_date=date(2025, 1, 10), quantity=D("10"), gross_amount=D("1000.00")
            ),
        )
        _, buy2, _ = await vp_service.record_security_purchase(
            db,
            company=comp,
            security_id=sec.id,
            created_by_user_id=user.id,
            data=vp_service.SecurityPurchaseInput(
                event_date=date(2025, 1, 20), quantity=D("10"), gross_amount=D("2000.00")
            ),
        )
        _, val_ev, _ = await vp_service.record_security_valuation(
            db,
            company=comp,
            security_id=sec.id,
            created_by_user_id=user.id,
            data=vp_service.SecurityValuationInput(
                event_date=date(2025, 12, 31), new_book_value=D("4000.00")
            ),
        )
        _, back_sale, _ = await vp_service.record_security_sale(
            db,
            company=comp,
            security_id=sec.id,
            created_by_user_id=user.id,
            data=vp_service.SecuritySaleInput(
                event_date=date(2025, 6, 1),
                quantity=D("5"),
                gross_amount=D("1000.00"),
                cost_method="fifo",
            ),
        )
        with pytest.raises(SecurityStateError, match="etterfølgende salg"):
            await vp_service.reverse_security_transaction(
                db, company=comp, event_id=val_ev.id, explanation="Reverserer verdiendring"
            )
        await vp_service.reverse_security_transaction(
            db, company=comp, event_id=back_sale.id, explanation="Reverserer tilbakedatert salg"
        )
        await vp_service.reverse_security_transaction(
            db, company=comp, event_id=val_ev.id, explanation="Reverserer verdiendring etter salg"
        )

        # Snitt sale after buy2 blocks reversing buy2 (even when FIFO wouldn't touch buy2).
        _, snitt_sale, _ = await vp_service.record_security_sale(
            db,
            company=comp,
            security_id=sec.id,
            created_by_user_id=user.id,
            data=vp_service.SecuritySaleInput(
                event_date=date(2025, 2, 1),
                quantity=D("5"),
                gross_amount=D("900.00"),
                cost_method="snitt",
            ),
        )
        with pytest.raises(SecurityStateError, match="salg som bruker"):
            await vp_service.reverse_security_transaction(
                db, company=comp, event_id=buy2.id, explanation="Forsøk på å reversere kjøp 2"
            )
        await vp_service.reverse_security_transaction(
            db, company=comp, event_id=snitt_sale.id, explanation="Reverserer snitt-salg"
        )
        sec1, _, _ = await vp_service.reverse_security_transaction(
            db, company=comp, event_id=buy1.id, explanation="Reverserer første kjøp"
        )
        assert sec1.acquired_on == date(2025, 1, 20)
        sec2, _, _ = await vp_service.reverse_security_transaction(
            db, company=comp, event_id=buy2.id, explanation="Reverserer andre kjøp"
        )
        assert sec2.acquired_on is None

    in_app(client, work)


def test_avstemming_payroll_5300_custom_account_midmonth_wave15(client: TestClient) -> None:
    """#56: 5300/custom wage accounts and mid-month future payday produce avstemt, not avvik."""
    cid = _setup_company(client, email="avs56@example.no")

    async def work(db: AsyncSession) -> None:
        comp, _ = await _load(db, cid, "avs56@example.no")
        a5000 = await kontoplan.ensure_seeded_account(db, company=comp, number="5000")
        a5300 = await kontoplan.create_account(
            db,
            company=comp,
            number="5300",
            description="Styrehonorar",
            account_type=AccountType.KOSTNAD,
        )
        a5090 = await kontoplan.create_account(
            db, company=comp, number="5090", description="Bonus", account_type=AccountType.KOSTNAD
        )
        a2930 = await kontoplan.ensure_seeded_account(db, company=comp, number="2930")
        emp = Employee(
            company_id=comp.id,
            full_name="Ola Ansatt",
            fnr_encrypted=b"enc56",
            fnr_hmac="a" * 64,
            fnr_masked="010190*****",
            is_active=True,
        )
        db.add(emp)
        await db.flush()
        run = PayrollRun(
            company_id=comp.id,
            year=2025,
            month=1,
            period="2025-01",
            payday=date(2025, 1, 25),
            status=PayrollRunStatus.BOKFORT.value,
            total_gross=D("35000.00"),
            total_net=D("35000.00"),
        )
        db.add(run)
        await db.flush()
        rl = PayrollRunLine(
            payroll_run_id=run.id,
            company_id=comp.id,
            employee_id=emp.id,
            employee_name="Ola Ansatt",
            skattekort_type="prosent",
            gross_salary=D("35000.00"),
            net_pay=D("35000.00"),
        )
        db.add(rl)
        await db.flush()
        db.add(
            PayrollVariableLine(
                company_id=comp.id,
                payroll_run_id=run.id,
                payroll_run_line_id=rl.id,
                employee_id=emp.id,
                kind="bonus",
                description="Bonus",
                amount=D("5000.00"),
                gl_account="5090",
                is_net_deduction=False,
            )
        )
        for acc, amt in ((a5000, D("20000.00")), (a5300, D("10000.00")), (a5090, D("5000.00"))):
            await _post_voucher(
                db,
                comp,
                PAYROLL_JOURNAL_ID,
                date(2025, 1, 25),
                acc,
                a2930,
                amt,
                voucher_type="lonn",
            )
        db.add(
            AmeldingSubmission(
                company_id=comp.id,
                year=2025,
                month=1,
                period="2025-01",
                status=AmeldingStatus.GODKJENT.value,
                idempotency_key="am-56-1",
                opplysningspliktig_orgnr="910000012",
                virksomhet_orgnr="910000012",
                total_gross=D("35000.00"),
                total_aga_basis=D("35000.00"),
                employee_count=1,
            )
        )
        await db.flush()

        rep = await avstemming_service.build_reconciliation(
            db, comp, year=2025, as_of=date(2025, 1, 15), include_psd2=False
        )
        chk = next(c for c in rep.checks if c.code == "lonn")
        assert (
            chk.status == "avstemt"
            and chk.gl_balance == D("35000.00")
            and chk.difference == D("0.00")
        )

        await _post_voucher(db, comp, "BILAG", date(2025, 1, 12), a5000, a2930, D("1200.00"))
        rep2 = await avstemming_service.build_reconciliation(
            db, comp, year=2025, as_of=date(2025, 1, 15), include_psd2=False
        )
        chk2 = next(c for c in rep2.checks if c.code == "lonn")
        assert chk2.status == "avvik" and any("utenfor LONN-journalen" in m for m in chk2.issues)

    in_app(client, work)


def test_lager_fifo_stocktake_unit_cost_and_transfer_cutoff_wave15(client: TestClient) -> None:
    """#57: Persist post_val.unit_cost on FIFO shrinkage; return all layers; enforce moved_on."""
    cid = _setup_company(client, email="lag57@example.no")

    async def work(db: AsyncSession) -> None:
        comp, user = await _load(db, cid, "lag57@example.no")
        wh1 = await lager_service.create_warehouse(
            db, company=comp, code="W1", name="Lager 1", is_default=True
        )
        wh2 = await lager_service.create_warehouse(db, company=comp, code="W2", name="Lager 2")
        prod = Product(
            company_id=comp.id,
            product_number="P57",
            name="FIFO Del",
            unit_price=D("500.00"),
            cost_price=D("100.00"),
        )
        db.add(prod)
        await db.flush()
        await lager_service.upsert_item_settings(
            db, company=comp, product_id=prod.id, valuation_method=ValuationMethod.FIFO.value
        )
        for day, cost in ((date(2025, 1, 10), D("100.00")), (date(2025, 1, 20), D("200.00"))):
            await lager_service.record_movement(
                db,
                company=comp,
                warehouse_id=wh1.id,
                product_id=prod.id,
                movement_kind=MovementKind.MOTTAK.value,
                quantity_delta=D("10"),
                unit_cost=cost,
                moved_on=day,
                created_by_user_id=user.id,
            )

        with pytest.raises(InsufficientStockError):
            await lager_service.transfer_stock(
                db,
                company=comp,
                from_warehouse_id=wh1.id,
                to_warehouse_id=wh2.id,
                product_id=prod.id,
                quantity=D("15"),
                moved_on=date(2025, 1, 15),
            )
        out_mov, in_movs = await lager_service.transfer_stock(
            db,
            company=comp,
            from_warehouse_id=wh1.id,
            to_warehouse_id=wh2.id,
            product_id=prod.id,
            quantity=D("15"),
            moved_on=date(2025, 2, 1),
        )
        assert out_mov.quantity_delta == D("-15.000") and len(in_movs) == 2
        assert [(m.quantity_delta, m.unit_cost) for m in in_movs] == [
            (D("10.000"), D("100.00")),
            (D("5.000"), D("200.00")),
        ]
        with pytest.raises(InsufficientStockError, match="negativ fremtidig"):
            await lager_service.transfer_stock(
                db,
                company=comp,
                from_warehouse_id=wh1.id,
                to_warehouse_id=wh2.id,
                product_id=prod.id,
                quantity=D("6"),
                moved_on=date(2025, 1, 25),
            )

        st = await lager_service.perform_stocktake(
            db,
            company=comp,
            warehouse_id=wh2.id,
            counted_on=date(2025, 2, 28),
            items=[lager_service.StocktakeItemInput(product_id=prod.id, counted_qty=D("4"))],
            created_by_user_id=user.id,
        )
        assert st.lines[0].unit_cost == D("200.00") and st.lines[0].counted_value_nok == D("800.00")
        counts = await lager_service.list_counts(db, company=comp)
        assert counts[0].lines[0].unit_cost == D("200.00")
        assert counts[0].lines[0].valuation == ValuationMethod.FIFO.value

    in_app(client, work)


def test_forening_dues_tax_code_vat_vs_non_vat_wave15(client: TestClient) -> None:
    """#58: VAT-registered associations get tax_code '6'; unregistered get '0'."""
    cid_vat = _setup_company(
        client, email="for58a@example.no", orgnr="910000012", vat_registered=True
    )
    cid_non = _setup_company(
        client, email="for58b@example.no", orgnr="910000020", vat_registered=False
    )

    async def work(db: AsyncSession) -> None:
        for cid, expected in ((cid_vat, "6"), (cid_non, "0")):
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            await forening_service.create_member(
                db, company=comp, full_name="Medlem", annual_dues_nok=D("500.00")
            )
            batch = await forening_service.generate_dues_draft_invoices(db, company=comp, year=2025)
            doc = await faktura_service.get_document(
                db, company=comp, document_pk=batch.items[0].document_id
            )
            assert doc.lines[0].tax_code == expected

    in_app(client, work)


def test_likviditet_mva_2740_as_of_cutoff_wave15(client: TestClient) -> None:
    """#59: Future MVA payment on 2740 does not erase unpaid 2740 balance before payment date."""
    cid = _setup_company(client, email="lik59@example.no")

    async def work(db: AsyncSession) -> None:
        comp, _ = await _load(db, cid, "lik59@example.no")
        a2700 = await kontoplan.ensure_seeded_account(db, company=comp, number="2700")
        a2740 = await kontoplan.ensure_seeded_account(
            db, company=comp, number=VAT_SETTLEMENT_ACCOUNT
        )
        a1920 = await kontoplan.ensure_seeded_account(db, company=comp, number="1920")
        await _post_voucher(
            db,
            comp,
            "MVA",
            date(2025, 2, 28),
            a2700,
            a2740,
            D("10000.00"),
            voucher_type="mva_oppgjor",
        )
        await _post_voucher(
            db,
            comp,
            "BANK",
            date(2025, 4, 10),
            a2740,
            a1920,
            D("10000.00"),
            voucher_type="utbetaling",
        )
        fc = await likviditet_service.build_cash_forecast(
            db, comp, today=date(2025, 3, 31), horizon_days=60, include_psd2=False
        )
        mva = [e for e in (*fc.overdue_items, *fc.events) if e.reference == "Konto 2740"]
        assert len(mva) == 1 and mva[0].amount == D("-10000.00")

    in_app(client, work)


def test_anlegg_update_asset_standing_accounting_events_wave15(client: TestClient) -> None:
    """#60: Block mutating account, method, or lowering cost below posted accounting events."""
    cid = _setup_company(client, email="anl60@example.no")

    async def work(db: AsyncSession) -> None:
        comp, user = await _load(db, cid, "anl60@example.no")
        await kontoplan.ensure_seeded_account(db, company=comp, number="1250")
        await kontoplan.create_account(
            db,
            company=comp,
            number="1280",
            description="Kontormaskiner",
            account_type=AccountType.EIENDEL,
        )
        base = anlegg_register.AssetInput(
            description="Maskin 60",
            saldogruppe="d",
            account_number="1250",
            acquired_on=date(2025, 1, 1),
            cost=D("120000.00"),
            accounting_depreciation_method="linear_monthly",
            useful_life_months=12,
        )
        asset = await anlegg_register.create_asset(
            db, company=comp, data=base, created_by_user_id=user.id
        )
        posted = await anlegg_regnskapsmessig.post_monthly(
            db, company=comp, year=2025, month=1, created_by_user_id=user.id
        )
        assert len(posted.events) == 1 and posted.events[0].amount == D("10000.00")

        for patch, err_re in (
            ({"account_number": "1280"}, "balansekonto"),
            (
                {"accounting_depreciation_method": "saldo", "useful_life_months": None},
                "avskrivningsmetode",
            ),
            ({"cost": D("5000.00")}, "kostpris"),
            ({"grant": D("115000.00"), "grant_reduces_cost": True}, "kostpris"),
        ):
            with pytest.raises(InvalidFixedAssetError, match=err_re):
                await anlegg_register.update_asset(
                    db,
                    company=comp,
                    asset_id=asset.id,
                    data=anlegg_register.AssetInput(**(base.__dict__ | patch)),
                )

        ok = await anlegg_register.update_asset(
            db,
            company=comp,
            asset_id=asset.id,
            data=replace(base, cost=D("60000.00")),
        )
        assert ok.cost == D("60000.00")

        await anlegg_regnskapsmessig.reverse_monthly(
            db,
            company=comp,
            event_id=posted.events[0].id,
            reason="Reverserer avskrivning for å endre konto",
            created_by_user_id=user.id,
        )
        changed = await anlegg_register.update_asset(
            db,
            company=comp,
            asset_id=asset.id,
            data=replace(
                base,
                account_number="1280",
                accounting_depreciation_method="saldo",
                useful_life_months=None,
            ),
        )
        assert (
            changed.account_number == "1280" and changed.accounting_depreciation_method == "saldo"
        )

    in_app(client, work)


def test_laan_refuse_reverse_utbetaling_with_active_events_wave15(client: TestClient) -> None:
    """#61: Refuse reversing UTBETALING while any TERMIN/EKSTRA_AVDRAG/UTVIDELSE/RENTER stands."""
    cid = _setup_company(client, email="laan61@example.no")

    async def work(db: AsyncSession) -> None:
        comp, user = await _load(db, cid, "laan61@example.no")
        loan_v = await laan_service.create_loan(
            db,
            company=comp,
            data=laan_service.LoanCreateInput(
                name="Banklån",
                lender_name="Bank",
                loan_type=LoanType.BANKLAN,
                repayment_type=RepaymentType.ANNUITET,
                principal_amount=D("100000.00"),
                annual_interest_rate=D("5.00"),
                start_date=date(2025, 1, 1),
                first_payment_date=date(2025, 2, 5),
                term_months=12,
            ),
            created_by_user_id=user.id,
        )
        _, dd_ev, _ = await laan_service.book_drawdown(
            db,
            company=comp,
            loan_id=loan_v.id,
            event_date=date(2025, 1, 5),
            booked_by_user_id=user.id,
        )
        _, t_ev, _ = await laan_service.book_instalment(
            db,
            company=comp,
            loan_id=loan_v.id,
            event_date=date(2025, 2, 5),
            principal_amount=D("8000.00"),
            interest_amount=D("400.00"),
            event_type=LoanEventType.TERMIN,
            booked_by_user_id=user.id,
        )
        with pytest.raises(LoanStateError, match="aktive avdrag"):
            await laan_service.reverse_loan_event(
                db,
                company=comp,
                loan_id=loan_v.id,
                loan_event_id=dd_ev.id,
                explanation="Reverserer utbetaling mens termin står",
                reversed_by_user_id=user.id,
            )
        await laan_service.reverse_loan_event(
            db,
            company=comp,
            loan_id=loan_v.id,
            loan_event_id=t_ev.id,
            explanation="Reverserer termin først",
            reversed_by_user_id=user.id,
        )

        _, r_ev, _ = await laan_service.book_interest(
            db,
            company=comp,
            loan_id=loan_v.id,
            event_date=date(2025, 2, 10),
            interest_amount=D("300.00"),
            settlement_mode=LoanInterestSettlement.BANK,
            booked_by_user_id=user.id,
        )
        with pytest.raises(LoanStateError, match="aktive avdrag"):
            await laan_service.reverse_loan_event(
                db,
                company=comp,
                loan_id=loan_v.id,
                loan_event_id=dd_ev.id,
                explanation="Reverserer utbetaling mens rente står",
                reversed_by_user_id=user.id,
            )
        await laan_service.reverse_loan_event(
            db,
            company=comp,
            loan_id=loan_v.id,
            loan_event_id=r_ev.id,
            explanation="Reverserer rente først",
            reversed_by_user_id=user.id,
        )
        after, _, _ = await laan_service.reverse_loan_event(
            db,
            company=comp,
            loan_id=loan_v.id,
            loan_event_id=dd_ev.id,
            explanation="Reverserer utbetaling trygt",
            reversed_by_user_id=user.id,
        )
        assert after.drawdown_transaction_pk is None

    in_app(client, work)


def test_attestering_hydrate_block_payment_or_semantics_wave15(client: TestClient) -> None:
    """#62: RequestView.block_payment_until_approved uses evaluate_effective_rules OR-semantics."""
    cid = _setup_company(client, email="att62@example.no")

    async def work(db: AsyncSession) -> None:
        comp, user = await _load(db, cid, "att62@example.no")
        supplier = await party_service.create_party(
            db, company=comp, party_type=PartyType.LEVERANDOR, name="Lev 62 AS"
        )
        r_owner = await attestering_service.create_rule(
            db,
            comp,
            user,
            attestering_service.RuleCreateInput(
                name="Eier uten sperre",
                priority=10,
                document_kind=RuleDocumentKind.LEVERANDORFAKTURA,
                min_amount=D("10000.00"),
                required_role=RequiredApproverRole.OWNER,
                block_payment_until_approved=False,
            ),
            actor_role=OrganizationRole.OWNER,
        )
        await attestering_service.create_rule(
            db,
            comp,
            user,
            attestering_service.RuleCreateInput(
                name="Sperre fra 1000",
                priority=20,
                document_kind=RuleDocumentKind.LEVERANDORFAKTURA,
                min_amount=D("1000.00"),
                required_role=RequiredApproverRole.MEMBER,
                block_payment_until_approved=True,
            ),
            actor_role=OrganizationRole.OWNER,
        )
        inv = await leverandor_service.register_supplier_invoice(
            db,
            company=comp,
            party_id=supplier.id,
            invoice_number="INV-62",
            invoice_date=date(2025, 3, 1),
            due_date=date(2025, 3, 31),
            description="Konsulent",
            lines=[
                leverandor_service.SupplierInvoiceLineInput(
                    type_code="kontorrekvisita",
                    gross_amount=D("25000.00"),
                    tax_code="1",
                )
            ],
            created_by_user_id=user.id,
        )
        req = await attestering_service.submit_for_approval(
            db,
            comp,
            user,
            role=OrganizationRole.OWNER,
            document_kind=DocumentKind.LEVERANDORFAKTURA,
            document_id=inv.id,
        )
        assert req.matched_rule_id == r_owner.id and req.block_payment_until_approved is True

    in_app(client, work)


def test_produkter_next_number_unicode_digit_safe_wave15(client: TestClient) -> None:
    """#89: Non-ASCII superscript digits in existing product_number never crash auto-numbering."""
    cid = _setup_company(client, email="prod89@example.no")

    async def work(db: AsyncSession) -> None:
        comp, _ = await _load(db, cid, "prod89@example.no")
        db.add_all(
            [
                Product(
                    company_id=comp.id, product_number="²", name="Super", unit_price=D("100.00")
                ),
                Product(
                    company_id=comp.id, product_number="1005", name="Normal", unit_price=D("100.00")
                ),
            ]
        )
        await db.flush()
        created = await produkter_service.create_product(
            db, company=comp, name="Neste", unit_price=D("250.00")
        )
        assert created.product_number == "1006"

    in_app(client, work)


def test_upsert_integrity_recovery_budsjett_konsern_frister_wave15(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#90: Simulated concurrent IntegrityError on initial insert recovers cleanly."""
    cid = _setup_company(client, email="up90@example.no")

    async def work(db: AsyncSession) -> None:
        comp, user = await _load(db, cid, "up90@example.no")

        await budsjett_service.upsert_budget(
            db,
            company=comp,
            year=2025,
            name="B1",
            notes=None,
            lines=[
                budsjett_service.BudgetLineInput(account_number="3000", months={1: D("1000.00")})
            ],
            user_id=user.id,
        )
        orig_load = budsjett_service.crud._load_budget
        b_calls = {"n": 0}

        async def _stale_b(*a: Any, **kw: Any) -> Any:
            b_calls["n"] += 1
            return None if b_calls["n"] == 1 else await orig_load(*a, **kw)

        monkeypatch.setattr(budsjett_service.crud, "_load_budget", _stale_b)
        rec_b = await budsjett_service.upsert_budget(
            db,
            company=comp,
            year=2025,
            name="B2",
            notes=None,
            lines=[
                budsjett_service.BudgetLineInput(account_number="3000", months={1: D("2000.00")})
            ],
            user_id=user.id,
        )
        assert rec_b.name == "B2" and b_calls["n"] == 2
        monkeypatch.undo()

        await konsern_reports.upsert_schedule(
            db,
            company=comp,
            user_id=user.id,
            financial_year=2025,
            schedule_kind="skattefunn",
            payload={"project_number": "P1", "project_name": "FoU", "internal_hours": "10"},
        )
        real_scalar = db.scalar
        k_calls = {"n": 0}

        async def _stale_k(*a: Any, **kw: Any) -> Any:
            k_calls["n"] += 1
            return None if k_calls["n"] == 1 else await real_scalar(*a, **kw)

        monkeypatch.setattr(db, "scalar", _stale_k)
        sched, out = await konsern_reports.upsert_schedule(
            db,
            company=comp,
            user_id=user.id,
            financial_year=2025,
            schedule_kind="skattefunn",
            payload={"project_number": "P1", "project_name": "FoU v2", "internal_hours": "20"},
        )
        assert (
            sched.id is not None and out["input"]["project_name"] == "FoU v2" and k_calls["n"] == 2
        )
        monkeypatch.undo()

        f1 = await calendar_feed.create_or_rotate(db, comp, user_id=user.id)
        f_calls = {"n": 0}

        async def _stale_f(*a: Any, **kw: Any) -> Any:
            f_calls["n"] += 1
            return None if f_calls["n"] == 1 else await real_scalar(*a, **kw)

        monkeypatch.setattr(db, "scalar", _stale_f)
        f2 = await calendar_feed.create_or_rotate(db, comp, user_id=user.id)
        assert (
            f2.status.active
            and f2.status.rotated_at is not None
            and f2.raw_token != f1.raw_token
            and f_calls["n"] == 2
        )
        monkeypatch.undo()
        assert not isinstance(f2, IntegrityError)

    in_app(client, work)


def test_koblinger_shopify_and_woocommerce_refund_adjustments_wave15() -> None:
    """#101: Keep sales_lines balanced with payment_lines on adjusted/shipping refunds."""
    ev_s = build_refund_event(
        shop_domain="test.myshopify.com",
        refund={
            "id": "901",
            "order_id": "5001",
            "created_at": "2025-04-05T10:00:00Z",
            "refund_line_items": [
                {
                    "subtotal": "100.00",
                    "total_tax": "25.00",
                    "line_item": {"tax_lines": [{"rate": 0.25}]},
                }
            ],
            "order_adjustments": [
                {"kind": "refund_discrepancy", "amount": "25.00", "tax_amount": "0.00"}
            ],
            "transactions": [{"amount": "100.00", "status": "success", "gateway": "vipps"}],
        },
        order={"id": "5001", "currency": "NOK", "billing_address": {"country_code": "NO"}},
    )
    assert ev_s is not None and ev_s.refunds == D("100.00")
    assert (
        sum((s.gross_amount for s in ev_s.sales_lines), D("0.00"))
        == D("-100.00")
        == ev_s.payment_lines[0].amount
    )
    assert ev_s.needs_review and any("manuell justering" in w for w in ev_s.warnings)

    ev_st = build_refund_event(
        shop_domain="test.myshopify.com",
        refund={
            "id": "902",
            "order_id": "5002",
            "created_at": "2025-04-05T11:00:00Z",
            "refund_line_items": [
                {
                    "subtotal": "100.00",
                    "total_tax": "25.00",
                    "line_item": {"tax_lines": [{"rate": 0.25}]},
                }
            ],
            "order_adjustments": [
                {"kind": "refund_discrepancy", "amount": "-20.00", "tax_amount": "-5.00"}
            ],
            "transactions": [{"amount": "150.00", "status": "success"}],
        },
        order={"id": "5002", "currency": "NOK", "billing_address": {"country_code": "NO"}},
    )
    assert ev_st is not None and ev_st.refunds == D("150.00") and not ev_st.needs_review
    assert sum((s.gross_amount for s in ev_st.sales_lines), D("0.00")) == D("-150.00")

    woo = WooCommerceAdapter()
    orders = [
        {
            "id": 7001,
            "status": "refunded",
            "currency": "NOK",
            "date_created": "2025-04-01T10:00:00Z",
            "payment_method": "vipps",
            "billing": {"country": "NO"},
            "line_items": [{"total": "200.00", "total_tax": "50.00"}],
            "shipping_lines": [{"total": "80.00", "total_tax": "20.00"}],
            "refunds": [
                {
                    "id": 8001,
                    "date_created": "2025-04-06T12:00:00Z",
                    "total": "-300.00",
                    "line_items": [{"total": "-200.00", "total_tax": "-50.00"}],
                    "shipping_lines": [{"total": "-80.00", "total_tax": "-20.00"}],
                }
            ],
        }
    ]
    [ev_w] = woo._extract_standalone_refund_events(orders, store_url="https://shop.example.no")
    assert ev_w.refunds == D("300.00") and ev_w.needs_review
    assert (
        sum((s.gross_amount for s in ev_w.sales_lines), D("0.00"))
        == D("-300.00")
        == ev_w.payment_lines[0].amount
    )
    assert any(s.category is SaleLineCategory.SHIPPING for s in ev_w.sales_lines)
    assert any("retur- eller håndteringsgebyr" in w for w in ev_w.warnings)


def test_avtaler_crm_frister_wave15(client: TestClient) -> None:
    """#102: Lease CPI lock, CRM cross-party contact cleanup, newest ANNET_PROGRAM source."""
    cid = _setup_company(client, email="misc102@example.no")

    async def work(db: AsyncSession) -> None:
        comp, _ = await _load(db, cid, "misc102@example.no")
        p1 = await party_service.create_party(
            db, company=comp, party_type=PartyType.KUNDE, name="Kunde A AS"
        )
        p2 = await party_service.create_party(
            db, company=comp, party_type=PartyType.KUNDE, name="Kunde B AS"
        )

        lease_v = await avtaler_service.create_lease(
            db,
            company=comp,
            property_name="Bygg 1",
            unit_label="2. etg",
            tenant_party_id=p1.id,
            start_date=date(2025, 1, 1),
            monthly_rent_nok=D("10000.00"),
            cpi_base_index=D("100.00"),
        )
        queries, listener = _capture_sql(db)
        try:
            res = await avtaler_service.adjust_lease_cpi(
                db, company=comp, lease_id=lease_v.lease.id, new_cpi_index=D("105.00"), apply=True
            )
        finally:
            _detach_sql(db, listener)
        assert res.applied and res.new_monthly_rent_nok == D("10500.00")
        assert any("FROM property_lease" in q and "JOIN party" not in q for q in queries)

        ca = await crm_service.create_contact(
            db, company=comp, party_id=p1.id, full_name="Kontakt A"
        )
        deal = await crm_service.create_deal(
            db, company=comp, title="Avtale", party_id=p1.id, contact_id=ca.id
        )
        assert (
            await crm_service.update_deal(db, company=comp, deal_id=deal.id, party_id=p1.id)
        ).contact_id == ca.id
        sw = await crm_service.update_deal(db, company=comp, deal_id=deal.id, party_id=p2.id)
        assert sw.party_id == p2.id and sw.contact_id is None
        cb = await crm_service.create_contact(
            db, company=comp, party_id=p2.id, full_name="Kontakt B"
        )
        await crm_service.update_deal(db, company=comp, deal_id=deal.id, contact_id=cb.id)
        cl = await crm_service.update_deal(db, company=comp, deal_id=deal.id, party_id=None)
        assert cl.party_id is None and cl.contact_id is None

        db.add(
            Employee(
                company_id=comp.id,
                full_name="Ansatt 102",
                fnr_encrypted=b"enc102",
                fnr_hmac="b" * 64,
                fnr_masked="020290*****",
                is_active=True,
                created_at=datetime(2025, 1, 1, tzinfo=UTC),
            )
        )
        for src in ("manuell", "a07"):
            db.add(
                AmeldingSubmission(
                    company_id=comp.id,
                    year=2025,
                    month=2,
                    period="2025-02",
                    status=AmeldingStatus.ANNET_PROGRAM.value,
                    idempotency_key=f"am-102-{src}",
                    opplysningspliktig_orgnr="910000012",
                    virksomhet_orgnr="910000012",
                    filed_elsewhere_source=src,
                    employee_count=1,
                )
            )
            await db.flush()
        frister_map = await frister_service.for_companies(db, [comp], today=date(2025, 2, 15))
        feb = [
            f
            for f in frister_map[comp.id].frister
            if f.kind is Kind.A_MELDING and f.year == 2025 and f.termin == 2
        ]
        assert feb and feb[0].done is True and feb[0].done_by == DoneBy.SKATTEETATEN

    in_app(client, work)
