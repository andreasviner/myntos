"""Wave 14 behavioral regression tests for domain-ops (all 26 findings across 8 packages).

Covers `#431` findings:
- attestering: `#8`, `#117`
- verdipapirer: `#18`, `#19`, `#118`, `#119`
- periodisering: `#20`, `#154`
- lager: `#21`, `#22`
- koblinger: `#28`, `#29`, `#57`, `#58`, `#80`, `#127`
- avtaler: `#120`
- anlegg: `#32`, `#33`, `#34`, `#131`, `#132`
- arsoppgjor: `#35`, `#67`, `#133`, `#158`
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.anlegg import avskrivning as anlegg_avskrivning
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg import regnskapsmessig as anlegg_regnskapsmessig
from myntos.domain.anlegg import saldo as anlegg_saldo
from myntos.domain.anlegg.errors import (
    DepreciationNotPostableError,
    InvalidFixedAssetError,
    RegisterYearClosedError,
)
from myntos.domain.arsoppgjor import buskap, closing, skattekort, winding_up
from myntos.domain.arsoppgjor.errors import (
    FarmListConflictError,
    WindingUpConflictError,
    YearNotClosableError,
)
from myntos.domain.arsoppgjor.findings import blocking
from myntos.domain.arsoppgjor.landbruk_models import FarmTaxCard
from myntos.domain.attestering import service as attestering_service
from myntos.domain.attestering.errors import (
    ApprovalConflictError,
    ApprovalForbiddenError,
    ApprovalRequiredBeforePaymentError,
)
from myntos.domain.attestering.models import (
    AttesteringRule,
    DocumentKind,
    RequiredApproverRole,
    RuleDocumentKind,
)
from myntos.domain.avtaler import service as avtaler_service
from myntos.domain.avtaler.errors import InvalidAvtalerDataError
from myntos.domain.avtaler.models import PropertyLease
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.service.auto_settle import AutoSettleKidResult
from myntos.domain.identity.models import OrganizationRole, User
from myntos.domain.koblinger import bank_connection_sync, booking, sync
from myntos.domain.koblinger import service as koblinger_service
from myntos.domain.koblinger.adapters.bank import (
    BankFeedAccount,
    BankFeedBatch,
    BankFeedTransaction,
)
from myntos.domain.koblinger.adapters.folio import FolioAdapter
from myntos.domain.koblinger.adapters.sumup import SumUpAdapter
from myntos.domain.koblinger.adapters.vipps import VippsAdapter
from myntos.domain.koblinger.adapters.woocommerce import WooCommerceAdapter
from myntos.domain.koblinger.adapters.zettle import ZettleAdapter
from myntos.domain.koblinger.canonical import (
    CanonicalCommerceEvent,
    CanonicalPaymentLine,
    CanonicalSaleLine,
    EventKind,
    serialize_canonical_event,
)
from myntos.domain.koblinger.errors import ConnectorSyncError
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.lager import service as lager_service
from myntos.domain.lager.models import MovementKind, StockMovement, ValuationMethod
from myntos.domain.ledger import period_locks, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    FinancialYear,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.periodisering import service as periodisering_service
from myntos.domain.periodisering.errors import InvalidAccrualError
from myntos.domain.periodisering.models import AccrualKind
from myntos.domain.periodisering.service.posting import _schedule_is_fully_reversed
from myntos.domain.produkter.models import Product
from myntos.domain.reise import service as reise_service
from myntos.domain.reise.models import ClaimStatus, ClaimType, ItemKind, TravelClaim
from myntos.domain.verdipapirer import csv_import as vp_csv_import
from myntos.domain.verdipapirer import service as vp_service
from myntos.domain.verdipapirer.errors import SecurityStateError
from myntos.domain.verdipapirer.service.tax import summarize_fritaksmetoden
from tests.conftest import join_company, register, write
from tests.test_kontoplan import in_app

D = Decimal


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000012",
    vat_registered: bool = True,
    first_financial_year: int = 2025,
    organisation_form: str = "AS",
    landbruk: bool | None = None,
) -> tuple[dict[str, Any], int]:
    session = register(client, email, full_name="Wave14 Tester")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": f"Wave14 {email}",
            "first_financial_year": first_financial_year,
            "vat_registered": vat_registered,
            "organisation_form": organisation_form,
            "bank_account": "15062033158",
        },
    )
    assert resp.status_code == 201, resp.text
    cid = int(resp.json()["id"])
    if landbruk is not None:

        async def _set_farm(db: AsyncSession) -> None:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            comp.landbruk = landbruk
            await db.flush()

        in_app(client, _set_farm)
    return session, cid


async def _load_company_and_user(db: AsyncSession, cid: int, email: str) -> tuple[Company, User]:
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


def _first_idx(queries: list[str], needle: str) -> int:
    return next(i for i, q in enumerate(queries) if needle in q)


async def _raw_update(db: AsyncSession, model: Any, row_id: int, **values: Any) -> None:
    await db.execute(
        update(model)
        .where(model.id == row_id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )


async def _mk_party(db: AsyncSession, comp: Company, kind: PartyType, pid: str, name: str) -> Party:
    acc_no = "2400" if kind is PartyType.LEVERANDOR else "1500"
    acc = await db.scalar(
        select(Account).where(Account.company_id == comp.id, Account.account_number == acc_no)
    )
    assert acc is not None
    p = Party(
        company_id=comp.id, party_type=kind, party_id=pid, name=name, balance_account_id=acc.id
    )
    db.add(p)
    await db.flush()
    return p


def _mk_canonical_sale(
    ext_id: str,
    day: date,
    amount: Decimal,
    *,
    kind: EventKind = EventKind.DAILY_SALES,
    vat_rate_pct: Decimal | None = None,
    suggested_tax_code: str | None = None,
) -> CanonicalCommerceEvent:
    line = CanonicalSaleLine(
        gross_amount=amount,
        vat_rate_pct=vat_rate_pct,
        suggested_tax_code=suggested_tax_code,
        description=f"Linje {ext_id}",
    )
    return CanonicalCommerceEvent(
        external_event_id=ext_id,
        kind=kind,
        provider="generic_webhook",
        event_date=day,
        reference=ext_id.upper()[:20],
        description=f"Salg {ext_id}",
        currency="NOK",
        gross_sales=amount,
        refunds=D("0.00"),
        fees=D("0.00"),
        net_amount=amount,
        sales_lines=(line,),
        payment_lines=(CanonicalPaymentLine(method="bankkort", amount=amount),),
    )


def _mk_bank_fetch(
    acct_no: str, ext_id: str, tx_id: str, day: date, amount: Decimal
) -> bank_connection_sync.BankAccountFetch:
    tx = BankFeedTransaction(
        id=tx_id,
        booking_date=day,
        value_date=day,
        amount=amount,
        direction=CashFlowDirection.INN,
        currency="NOK",
        raw={"id": tx_id},
    )
    acct = BankFeedAccount(
        account_number=acct_no,
        external_id=ext_id,
        name=f"Konto {ext_id}",
        currency="NOK",
        account_type="checking",
        current_balance=amount,
    )
    return bank_connection_sync.BankAccountFetch(
        account=acct, batch=BankFeedBatch(booked=(tx,)), balance=None
    )


async def _vp_buy(db: AsyncSession, comp: Company, sid: int, day: date, q: str, g: str) -> Any:
    data = vp_service.SecurityPurchaseInput(event_date=day, quantity=D(q), gross_amount=D(g))
    return await vp_service.record_security_purchase(db, company=comp, security_id=sid, data=data)


async def _vp_sell(db: AsyncSession, comp: Company, sid: int, day: date, q: str, g: str) -> Any:
    data = vp_service.SecuritySaleInput(
        event_date=day, quantity=D(q), gross_amount=D(g), cost_method="fifo"
    )
    return await vp_service.record_security_sale(db, company=comp, security_id=sid, data=data)


async def _vp_val(db: AsyncSession, comp: Company, sid: int, day: date, val: str) -> Any:
    data = vp_service.SecurityValuationInput(event_date=day, new_book_value=D(val))
    return await vp_service.record_security_valuation(db, company=comp, security_id=sid, data=data)


async def _mk_asset(
    db: AsyncSession, comp: Company, uid: int, desc: str, grp: str, day: date, cost: str, **kw: Any
) -> Any:
    data = anlegg_register.AssetInput(
        description=desc,
        saldogruppe=grp,
        account_number=kw.pop("account_number", "1250"),
        acquired_on=day,
        cost=D(cost),
        **kw,
    )
    return await anlegg_register.create_asset(db, company=comp, data=data, created_by_user_id=uid)


def test_attestering_rule_shadowing_and_strictest_union_wave14(client: TestClient) -> None:
    """#8: Non-owners cannot outrank OWNER rules, and evaluation enforces strictest union."""
    _, cid = _setup_company(client, email="att8-owner@example.no")
    join_company(client, cid, email="att8-admin@example.no", role="admin")

    async def work(db: AsyncSession) -> None:
        comp, owner = await _load_company_and_user(db, cid, "att8-owner@example.no")
        _, admin = await _load_company_and_user(db, cid, "att8-admin@example.no")

        owner_rule = await attestering_service.create_rule(
            db,
            comp,
            owner,
            attestering_service.RuleCreateInput(
                name="Eier-regel betaling",
                priority=50,
                document_kind=RuleDocumentKind.LEVERANDORFAKTURA,
                min_amount=D("1000.00"),
                required_role=RequiredApproverRole.OWNER,
                require_two_approvers=True,
                block_payment_until_approved=True,
            ),
            actor_role=OrganizationRole.OWNER,
        )
        shadow = attestering_service.RuleCreateInput(
            name="Skyggeregel",
            priority=0,
            document_kind=RuleDocumentKind.ALLE,
            required_role=RequiredApproverRole.ADMIN,
            block_payment_until_approved=False,
        )
        with pytest.raises(ApprovalForbiddenError):
            await attestering_service.create_rule(
                db, comp, admin, shadow, actor_role=OrganizationRole.ADMIN
            )

        low_in = attestering_service.RuleCreateInput(
            name="Lavere admin-regel",
            priority=80,
            document_kind=RuleDocumentKind.LEVERANDORFAKTURA,
            required_role=RequiredApproverRole.ADMIN,
            block_payment_until_approved=False,
        )
        low_rule = await attestering_service.create_rule(
            db, comp, admin, low_in, actor_role=OrganizationRole.ADMIN
        )
        with pytest.raises(ApprovalForbiddenError):
            await attestering_service.update_rule(
                db,
                comp,
                low_rule.id,
                attestering_service.RuleUpdateInput(priority=50),
                actor_role=OrganizationRole.ADMIN,
            )

        db.add(
            AttesteringRule(
                company_id=comp.id,
                name="Lenient P0",
                priority=0,
                active=True,
                document_kind=RuleDocumentKind.ALLE.value,
                required_role=RequiredApproverRole.ADMIN.value,
                require_two_approvers=False,
                block_payment_until_approved=False,
                created_by_user_id=owner.id,
            )
        )
        await db.flush()

        eff = await attestering_service.evaluate_effective_rules(
            db, comp, document_kind=DocumentKind.LEVERANDORFAKTURA, amount=D("5000.00")
        )
        assert eff is not None and eff.primary_rule.id == owner_rule.id
        assert eff.required_role is RequiredApproverRole.OWNER
        assert eff.require_two_approvers and eff.block_payment_until_approved

        sup = await _mk_party(db, comp, PartyType.LEVERANDOR, "LEV-1", "Lev AS")
        inv_line = leverandor_service.SupplierInvoiceLineInput(
            type_code="varekjop", gross_amount=D("5000.00"), tax_code="1"
        )
        inv = await leverandor_service.register_supplier_invoice(
            db,
            company=comp,
            party_id=sup.id,
            invoice_number="INV-W14-8",
            invoice_date=date(2025, 3, 10),
            due_date=date(2025, 4, 10),
            description="Testfaktura",
            lines=[inv_line],
            created_by_user_id=owner.id,
        )
        with pytest.raises(ApprovalRequiredBeforePaymentError):
            await attestering_service.assert_supplier_invoice_approved_for_payment(db, comp, inv)

    in_app(client, work)


def test_attestering_approve_request_locks_reloads_and_blocks_reversed_wave14(
    client: TestClient,
) -> None:
    """#117: approve_request locks parent doc before request, reloads fresh, blocks REVERSERT."""
    _, cid = _setup_company(client, email="att117-owner@example.no")
    join_company(client, cid, email="att117-admin@example.no", role="admin")

    async def work(db: AsyncSession) -> None:
        comp, owner = await _load_company_and_user(db, cid, "att117-owner@example.no")
        _, admin = await _load_company_and_user(db, cid, "att117-admin@example.no")
        item = reise_service.ClaimItemInput(
            item_kind=ItemKind.UTLEGG,
            description="Togbillett",
            occurred_on=date(2026, 4, 1),
            gross_amount=D("450.00"),
        )
        claim = await reise_service.create_claim(
            db,
            company=comp,
            data=reise_service.ClaimInput(
                claim_type=ClaimType.UTLEGG,
                title="Reiseutlegg",
                claimant_name="Ansatt",
                items=(item,),
            ),
            created_by_user_id=owner.id,
        )
        req = await attestering_service.submit_for_approval(
            db,
            comp,
            owner,
            document_kind=DocumentKind.REISE,
            document_id=claim.id,
            role=OrganizationRole.OWNER,
        )
        assert claim.status == ClaimStatus.UTKAST.value
        await _raw_update(db, TravelClaim, claim.id, status=ClaimStatus.REVERSERT.value)
        assert claim.status == ClaimStatus.UTKAST.value
        with pytest.raises(ApprovalConflictError, match="reversert"):
            await attestering_service.approve_request(
                db, comp, admin, req.id, role=OrganizationRole.ADMIN
            )

    in_app(client, work)


def test_verdipapirer_fifo_writedown_sale_and_fritaksmetoden_wave14(client: TestClient) -> None:
    """#18 & #19: Clamp adj_released to prevent GL 1810 drift; keep prior-year fritaksmetoden."""
    _, cid = _setup_company(client, email="vp18@example.no")

    async def work(db: AsyncSession) -> None:
        comp, user = await _load_company_and_user(db, cid, "vp18@example.no")
        sec = await vp_service.create_security(
            db,
            company=comp,
            created_by_user_id=user.id,
            data=vp_service.SecurityInput(
                security_type="aksje_norsk", name="DriftTest ASA", account_code="1810"
            ),
        )
        await _vp_buy(db, comp, sec.id, date(2025, 1, 10), "10", "1000.00")
        await _vp_buy(db, comp, sec.id, date(2025, 2, 10), "10", "3000.00")
        await _vp_val(db, comp, sec.id, date(2025, 3, 1), "1500.00")
        sec_after_1, sale_ev1, _ = await _vp_sell(
            db, comp, sec.id, date(2025, 4, 1), "10", "1200.00"
        )
        assert sale_ev1.book_value_adjustment_delta == D("1000.00")
        assert sec_after_1.book_value == D("1500.00")

        sec_final, _, _ = await _vp_sell(db, comp, sec.id, date(2025, 5, 1), "10", "1800.00")
        assert sec_final.book_value == D("0.00")
        gl_rows = await db.execute(
            select(TransactionLine.debit, TransactionLine.credit)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(Account.company_id == comp.id, Account.account_number == "1810")
        )
        assert sum((d - c for d, c in gl_rows.all()), D("0.00")) == D("0.00")

        # #19: Opening holding acquired_on=None + 2025 dividend + 2026 purchase.
        opening_sec = await vp_service.create_security(
            db,
            company=comp,
            created_by_user_id=user.id,
            data=vp_service.SecurityInput(
                security_type="aksje_norsk",
                name="Opening Holding AS",
                account_code="1350",
                quantity=D("100"),
                acquisition_cost=D("10000.00"),
                acquired_on=None,
                fritaksmetoden_eligible=True,
            ),
        )
        await vp_service.record_security_dividend(
            db,
            company=comp,
            security_id=opening_sec.id,
            data=vp_service.SecurityDividendInput(
                event_date=date(2025, 6, 15), gross_amount=D("500.00")
            ),
        )
        bought_2026, _, _ = await _vp_buy(
            db, comp, opening_sec.id, date(2026, 2, 1), "10", "1500.00"
        )
        assert bought_2026.acquired_on is None
        s2025 = summarize_fritaksmetoden([bought_2026], year=2025)
        assert s2025.exempt_dividends == D("500.00") and s2025.security_count == 1
        bought_2026.acquired_on = date(2026, 2, 1)
        s_legacy = summarize_fritaksmetoden([bought_2026], year=2025)
        assert s_legacy.exempt_dividends == D("500.00") and s_legacy.security_count == 1

    in_app(client, work)


def test_verdipapirer_csv_import_lock_and_reversal_guards_wave14(client: TestClient) -> None:
    """#118 & #119: csv_import locks Company FOR UPDATE; reversal guards block invalid undos."""
    _, cid = _setup_company(client, email="vp119@example.no")

    async def work(db: AsyncSession) -> None:
        comp, user = await _load_company_and_user(db, cid, "vp119@example.no")
        queries, listener = _capture_sql(db)
        try:
            row_in = vp_csv_import.BrokerCsvImportRowInput(
                row_index=1,
                event_kind="kjop",
                event_date=date(2025, 3, 1),
                gross_amount=D("1000.00"),
                quantity=D("10"),
                security_name="CSV Aksje ASA",
                isin="NO0010096985",
                external_id="EXT-1",
            )
            res = await vp_csv_import.import_broker_csv(
                db,
                company=comp,
                rows=[row_in],
                create_missing_securities=True,
                created_by_user_id=user.id,
            )
            assert len(res.imported_rows) == 1
        finally:
            _detach_sql(db, listener)
        assert any("FROM company" in q for q in queries)

        # #119a: FIFO-consumed KJOP #1 cannot be reversed after SALG #1 + KJOP #2.
        sec_in = vp_service.SecurityInput(
            security_type="aksje_norsk", name="FIFO Guard ASA", account_code="1350"
        )
        sec = await vp_service.create_security(
            db, company=comp, created_by_user_id=user.id, data=sec_in
        )
        _, buy1, _ = await _vp_buy(db, comp, sec.id, date(2025, 1, 5), "10", "1000.00")
        await _vp_sell(db, comp, sec.id, date(2025, 2, 5), "10", "1200.00")
        _, buy2, _ = await _vp_buy(db, comp, sec.id, date(2025, 3, 5), "10", "2000.00")
        with pytest.raises(SecurityStateError, match="salg som bruker"):
            await vp_service.reverse_security_transaction(
                db, company=comp, event_id=buy1.id, explanation="Feilføring av første kjøp"
            )
        await vp_service.reverse_security_transaction(
            db, company=comp, event_id=buy2.id, explanation="Feilføring av andre kjøp"
        )

        # #119b: Reversing VERDIENDRING exceeding 13xx cost or on 0 shares is refused.
        s13_in = vp_service.SecurityInput(
            security_type="aksje_norsk", name="Anleggsaksje AS", account_code="1350"
        )
        sec_13 = await vp_service.create_security(
            db, company=comp, created_by_user_id=user.id, data=s13_in
        )
        await _vp_buy(db, comp, sec_13.id, date(2025, 1, 10), "10", "1000.00")
        _, wd_ev, _ = await _vp_val(db, comp, sec_13.id, date(2025, 2, 10), "600.00")
        await _vp_val(db, comp, sec_13.id, date(2025, 3, 10), "1000.00")
        with pytest.raises(SecurityStateError, match="13xx"):
            await vp_service.reverse_security_transaction(
                db, company=comp, event_id=wd_ev.id, explanation="Ulovlig oppskrivning"
            )
        await _vp_sell(db, comp, sec_13.id, date(2025, 4, 10), "10", "1000.00")
        with pytest.raises(SecurityStateError, match="0 andeler"):
            await vp_service.reverse_security_transaction(
                db, company=comp, event_id=wd_ev.id, explanation="Reversering etter fullt salg"
            )

    in_app(client, work)


def test_periodisering_reversal_guards_and_preview_locks_wave14(client: TestClient) -> None:
    """#20 & #154: Block partial+reclass reversal, post after reclass reversal, preview locks."""
    _, cid = _setup_company(client, email="per20@example.no")

    async def work(db: AsyncSession) -> None:
        comp, user = await _load_company_and_user(db, cid, "per20@example.no")
        accrual_in = periodisering_service.AccrualInput(
            kind=AccrualKind.FORSKUDDSBETALT_KOSTNAD,
            description="Årsforsikring",
            total_amount=D("3000.00"),
            result_account_number="7500",
            start_month="2025-01",
            months=3,
            for_omklassifisering=True,
            reclassification_date=date(2025, 1, 5),
        )
        sched = await periodisering_service.create_schedule(
            db,
            company=comp,
            data=accrual_in,
            today=date(2025, 1, 31),
            bokfor_forfalte=True,
            created_by_user_id=user.id,
        )
        first_inst, second_inst = sched.installments[0], sched.installments[1]

        with pytest.raises(InvalidAccrualError, match="delvis reversering"):
            await periodisering_service.reverse_schedule(
                db,
                company=comp,
                schedule_id=sched.id,
                explanation="Delvis reversering med avsetning",
                installment_ids=[first_inst.id],
                include_reclassification=True,
                created_by_user_id=user.id,
            )

        sched.reclassification_reversal_transaction_pk = first_inst.transaction_pk
        await db.flush()
        with pytest.raises(InvalidAccrualError, match="tilbakeført"):
            await periodisering_service.post_installments(
                db,
                company=comp,
                schedule_id=sched.id,
                today=date(2025, 3, 31),
                installment_ids=[second_inst.id],
            )
        sched.reclassification_reversal_transaction_pk = None
        await db.flush()

        cancelled = await periodisering_service.cancel_schedule(
            db,
            company=comp,
            schedule_id=sched.id,
            reason="Avsluttet tidlig",
            settlement_date=date(2025, 2, 15),
            settle_remaining=True,
            created_by_user_id=user.id,
        )
        assert not _schedule_is_fully_reversed(cancelled)
        fully_rev, _ = await periodisering_service.reverse_schedule(
            db,
            company=comp,
            schedule_id=sched.id,
            explanation="Full reversering inkludert restoppgjøret",
            created_by_user_id=user.id,
        )
        assert _schedule_is_fully_reversed(fully_rev)

        await period_locks.lock_month(db, company=comp, year=2025, month=4, user_id=user.id)
        comp.wound_up_on = date(2025, 4, 25)
        await db.flush()
        prev_in = periodisering_service.AccrualInput(
            kind=AccrualKind.FORSKUDDSBETALT_KOSTNAD,
            description="Låst og etter oppløsning",
            total_amount=D("2000.00"),
            result_account_number="7500",
            start_month="2025-04",
            months=2,
            for_omklassifisering=True,
            reclassification_date=date(2025, 4, 10),
        )
        prev = await periodisering_service.preview(db, company=comp, data=prev_in)
        by_code = {w.code: w for w in prev.warnings}
        assert by_code["periode_laast"].blocking and by_code["etter_opplosning"].blocking

    in_app(client, work)


def test_lager_fifo_transfer_and_stocktake_reversals_wave14(client: TestClient) -> None:
    """#21 & #22: FIFO transfers/stocktakes keep exact popped layer costs and 0 kr write-downs."""
    _, cid = _setup_company(client, email="lager21@example.no")

    async def work(db: AsyncSession) -> None:
        comp, user = await _load_company_and_user(db, cid, "lager21@example.no")
        wh1 = await lager_service.create_warehouse(
            db, company=comp, code="WH1", name="Lager 1", is_default=True
        )
        wh2 = await lager_service.create_warehouse(db, company=comp, code="WH2", name="Lager 2")
        prod = Product(
            company_id=comp.id,
            product_number="P-FIFO",
            name="FIFO Vare",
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

        await lager_service.transfer_stock(
            db,
            company=comp,
            from_warehouse_id=wh1.id,
            to_warehouse_id=wh2.id,
            product_id=prod.id,
            quantity=D("15"),
            moved_on=date(2025, 2, 1),
            created_by_user_id=user.id,
        )
        ov = await lager_service.get_stock_overview(db, company=comp)
        by_wh = {r.warehouse_id: r.inventory_value_nok for r in ov.rows}
        assert ov.total_inventory_value_nok == D("3000.00")
        assert by_wh[wh1.id] == D("1000.00") and by_wh[wh2.id] == D("2000.00")

        st = await lager_service.perform_stocktake(
            db,
            company=comp,
            warehouse_id=wh2.id,
            counted_on=date(2025, 2, 28),
            items=[lager_service.StocktakeItemInput(product_id=prod.id, counted_qty=D("5"))],
            post_to_ledger=True,
            confirm_ledger_reconciliation=True,
            created_by_user_id=user.id,
        )
        assert st.voucher_id is not None and st.total_variance_value_nok == D("-1000.00")
        await lager_service.reverse_stocktake_voucher(
            db,
            company=comp,
            voucher_id=st.voucher_id,
            reason="Talt feil hylle i WH2",
            created_by_user_id=user.id,
        )
        assert (
            await lager_service.get_stock_overview(db, company=comp)
        ).total_inventory_value_nok == D("3000.00")

        for kind, batch, method, day in (
            (MovementKind.TELLING.value, None, ValuationMethod.FIFO.value, date(2025, 3, 1)),
            (
                MovementKind.JUSTERING.value,
                "REV-VARETELLING-99",
                ValuationMethod.VEKTET_SNITT.value,
                date(2025, 3, 2),
            ),
        ):
            mov = StockMovement(
                company_id=comp.id,
                warehouse_id=wh1.id,
                product_id=prod.id,
                movement_kind=kind,
                quantity_delta=D("5"),
                unit_cost=D("0.00"),
                batch_number=batch,
                moved_on=day,
            )
            val = lager_service.valuation_from_movements(
                [mov], method=method, fallback_unit_cost=D("100.00")
            )
            assert val.inventory_value_nok == D("0.00")

    in_app(client, work)


def test_koblinger_rule12_booking_and_prelock_ordering_wave14(client: TestClient) -> None:
    """#28 & #57: VAT-registered 0-code requires review; bulk/sync pre-lock CommerceEvent ASC."""
    _, cid = _setup_company(client, email="kob28@example.no", vat_registered=True)

    async def work(db: AsyncSession) -> None:
        comp, user = await _load_company_and_user(db, cid, "kob28@example.no")
        conn = CommerceConnection(
            company_id=comp.id,
            public_id="pub-wh-28",
            provider="generic_webhook",
            display_name="Webhook",
            status="active",
            auto_post=True,
            config_json={"default_tax_code": "0"},
        )
        db.add(conn)
        await db.flush()

        for ext_id, day, suggested, cfg in (
            ("wh-zero-1", date(2025, 3, 10), "0", {}),
            ("wh-zero-2", date(2025, 3, 11), None, {"default_tax_code": "0"}),
        ):
            ev = _mk_canonical_sale(ext_id, day, D("500.00"), suggested_tax_code=suggested)
            row = CommerceEvent(
                company_id=comp.id,
                connection_id=conn.id,
                provider="generic_webhook",
                external_event_id=ext_id,
                event_kind=EventKind.DAILY_SALES.value,
                event_date=day,
                reference=ev.reference,
                description=ev.description,
                currency="NOK",
                gross_sales=D("500.00"),
                refunds=D("0.00"),
                fees=D("0.00"),
                net_amount=D("500.00"),
                canonical_payload=serialize_canonical_event(ev),
                status="pending",
                needs_review=False,
            )
            db.add(row)
            await db.flush()
            prev, _, _ = await booking.plan_canonical_voucher(
                db, comp, row, config=cfg, for_booking=False
            )
            assert prev.needs_review is True and prev.can_book is False

        conn.config_json = {"default_tax_code": "3"}
        await db.flush()
        clean_events = [
            _mk_canonical_sale(
                f"clean-{i}",
                date(2025, 3, 1 + i),
                D("250.00"),
                kind=EventKind.SETTLEMENT,
                vat_rate_pct=D("25"),
            )
            for i in (2, 1)
        ]
        q1, l1 = _capture_sql(db)
        try:
            res = await sync.ingest_canonical_events(
                db, company=comp, connection=conn, events=clean_events, allow_auto_post=True
            )
            assert res.auto_booked_count == 2
        finally:
            _detach_sql(db, l1)
        assert _first_idx(q1, "ORDER BY commerce_event.id ASC") < _first_idx(
            q1, "INSERT INTO gl_transaction"
        )

        conn.auto_post = False
        await db.flush()
        pending_events = [
            _mk_canonical_sale(
                f"bulk-{i}",
                date(2025, 3, 15 + i),
                D("125.00"),
                kind=EventKind.SETTLEMENT,
                vat_rate_pct=D("25"),
            )
            for i in (1, 2)
        ]
        await sync.ingest_canonical_events(
            db, company=comp, connection=conn, events=pending_events, allow_auto_post=False
        )
        q2, l2 = _capture_sql(db)
        try:
            outcome = await koblinger_service.book_all_ready_events(
                db, company=comp, user=user, connection_id=conn.id
            )
            assert outcome.booked_count == 3 and outcome.skipped_count == 1
        finally:
            _detach_sql(db, l2)
        assert _first_idx(q2, "ORDER BY commerce_event.id ASC") < _first_idx(
            q2, "INSERT INTO gl_transaction"
        )

    in_app(client, work)


async def _fetch_adapter(
    adapter: Any, handler: Any, creds: dict[str, Any], cfg: dict[str, Any], s: date, u: date
) -> list[CanonicalCommerceEvent]:
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
        return list(
            await adapter.fetch_events(
                credentials=creds, config=cfg, since=s, until=u, http_client=hc
            )
        )


@pytest.mark.asyncio
async def test_koblinger_adapters_woo_vipps_sumup_zettle_wave14() -> None:
    """#29 & #127: WooCommerce multi-VAT refund; Vipps/SumUp fee refunds; Zettle refund & parse."""
    woo_order = {
        "id": 901,
        "status": "completed",
        "currency": "NOK",
        "date_created": "2025-04-10T10:00:00Z",
        "billing": {"country": "NO"},
        "payment_method": "stripe",
        "line_items": [
            {"total": "800.00", "total_tax": "200.00"},
            {"total": "100.00", "total_tax": "15.00"},
        ],
        "shipping_lines": [],
        "refunds": [
            {
                "id": 77,
                "date_created": "2025-04-11T10:00:00Z",
                "total": "-300.00",
                "line_items": [],
            }
        ],
    }
    woo_events = await _fetch_adapter(
        WooCommerceAdapter(),
        lambda _r: httpx.Response(200, json=[woo_order]),
        {"consumer_key": "ck", "consumer_secret": "cs"},
        {"store_url": "https://shop.example.no"},
        date(2025, 4, 1),
        date(2025, 4, 30),
    )
    ref_ev = next(e for e in woo_events if e.external_event_id == "woo_refund_901_77")
    assert ref_ev.needs_review is True and ref_ev.sales_lines[0].vat_rate_pct is None
    assert ref_ev.sales_lines[0].gross_amount == D("-300.00")

    vipps_map: dict[str, Any] = {
        "/accesstoken/get": {"access_token": "tok"},
        "/settlement/v1/ledgers": {"items": [{"ledgerId": "L1"}]},
        "/report/v2/ledgers/L1/funds/dates/2025-04-15": {
            "ledgerDate": "2025-04-15",
            "hasMore": False,
            "tryLater": False,
            "items": [
                {"entryType": "capture", "amount": 100000, "currency": "NOK"},
                {"entryType": "transaction_fee", "amount": -2000, "currency": "NOK"},
                {"entryType": "fee_refund", "amount": 500, "currency": "NOK"},
                {"entryType": "chargeback", "amount": -10000, "currency": "NOK"},
            ],
        },
    }
    v_events = await _fetch_adapter(
        VippsAdapter(),
        lambda r: (
            httpx.Response(200, json=vipps_map[r.url.path])
            if r.url.path in vipps_map
            else httpx.Response(404)
        ),
        {"client_id": "c", "client_secret": "s", "subscription_key": "k"},
        {"msn": "123456", "environment": "production"},
        date(2025, 4, 15),
        date(2025, 4, 15),
    )
    assert len(v_events) == 1 and v_events[0].fees == D("15.00") and v_events[0].needs_review
    assert any("chargeback" in w for w in v_events[0].warnings)

    sumup_items = [
        {
            "id": "t1",
            "status": "SUCCESSFUL",
            "type": "PAYMENT",
            "timestamp": "2025-04-15T10:00:00Z",
            "currency": "NOK",
            "amount": "1000.00",
            "fee_amount": "20.00",
        },
        {
            "id": "t2",
            "status": "REFUNDED",
            "type": "REFUND",
            "timestamp": "2025-04-15T11:00:00Z",
            "currency": "NOK",
            "amount": "-500.00",
            "fee_amount": "-10.00",
        },
    ]
    s_events = await _fetch_adapter(
        SumUpAdapter(),
        lambda _r: httpx.Response(200, json={"items": sumup_items}),
        {"api_key": "sup_key"},
        {},
        date(2025, 4, 15),
        date(2025, 4, 15),
    )
    assert len(s_events) == 1 and s_events[0].fees == D("10.00")
    assert s_events[0].net_amount == D("490.00")

    def _zh(purchases: list[dict[str, Any]]) -> Any:
        return lambda r: httpx.Response(
            200,
            json={"access_token": "ztok"}
            if r.url.host == "oauth.zettle.com"
            else {"purchases": purchases},
        )

    day_apr15 = date(2025, 4, 15)
    zt_creds = {"client_id": "zc", "api_key": "zkey"}
    zt_ref = {
        "timestamp": "2025-04-15T12:00:00Z",
        "currency": "NOK",
        "refund": True,
        "products": [{"quantity": "2", "unitPrice": 10000, "vatPercentage": "25"}],
        "payments": [{"type": "IZETTLE_CARD", "amount": 20000}],
    }
    zt_events = await _fetch_adapter(
        ZettleAdapter(), _zh([zt_ref]), zt_creds, {}, day_apr15, day_apr15
    )
    assert zt_events[0].sales_lines[0].gross_amount == D("-200.00")
    assert zt_events[0].payment_lines[0].amount == D("-200.00")

    zt_bad = {
        "timestamp": "2025-04-15T12:00:00Z",
        "currency": "NOK",
        "refund": False,
        "products": [{"quantity": "bad", "unitPrice": 10000, "vatPercentage": "25"}],
        "payments": [],
    }
    with pytest.raises(ConnectorSyncError, match="ugyldig antall"):
        await _fetch_adapter(ZettleAdapter(), _zh([zt_bad]), zt_creds, {}, day_apr15, day_apr15)


def test_koblinger_bank_sync_order_and_cancellation_cleanup_wave14(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#58 & #80: Bank sync sorts bank_account.id ASC, separates phases, cleans R2 on cancel."""
    _, cid = _setup_company(client, email="kob58@example.no")

    class _MemStorage:
        def __init__(self) -> None:
            self.saved: list[str] = []
            self.deleted: list[str] = []

        async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
            key = f"blob/{len(self.saved)}/{filename}"
            self.saved.append(key)
            return key

        async def delete(self, key: str) -> None:
            self.deleted.append(key)

    async def work(db: AsyncSession) -> None:
        comp, user = await _load_company_and_user(db, cid, "kob58@example.no")
        ba1 = await db.scalar(
            select(CompanyBankAccount).where(CompanyBankAccount.company_id == comp.id)
        )
        assert ba1 is not None
        ba2 = CompanyBankAccount(
            company_id=comp.id,
            account="15062033166",
            label="Konto 2",
            ledger_account_number="1921",
            is_primary=False,
        )
        conn = CommerceConnection(
            company_id=comp.id,
            public_id="pub-folio-58",
            provider="folio",
            display_name="Bank",
            status="active",
            auto_post=True,
            config_json={},
        )
        db.add_all([ba2, conn])
        await db.flush()
        assert ba1.id < ba2.id

        # Deliver accounts in REVERSE order (ba2 before ba1).
        fetched = [
            _mk_bank_fetch("15062033166", "ext-2", "tx-ba2", date(2025, 3, 10), D("200.00")),
            _mk_bank_fetch("15062033158", "ext-1", "tx-ba1", date(2025, 3, 10), D("100.00")),
        ]
        call_log: list[tuple[str, int]] = []
        orig_store = bank_connection_sync._store_account

        async def _spy_store(*args: Any, **kwargs: Any) -> Any:
            call_log.append(("store", kwargs["bank_account"].id))
            return await orig_store(*args, **kwargs)

        async def _spy_settle(
            _db: AsyncSession, *, company: Company, bank_account_id: int, **kw: Any
        ) -> AutoSettleKidResult:
            call_log.append(("settle", bank_account_id))
            return AutoSettleKidResult()

        monkeypatch.setattr(bank_connection_sync, "_store_account", _spy_store)
        monkeypatch.setattr(bank_service, "auto_settle_exact_kid_matches", _spy_settle)

        async def _run_store(
            rows: list[bank_connection_sync.BankAccountFetch], st: _MemStorage, since_d: date
        ) -> None:
            await bank_connection_sync.store_bank_accounts(
                db,
                rows,
                company=comp,
                connection=conn,
                adapter=FolioAdapter(),
                config={},
                since=since_d,
                until=date(2025, 3, 31),
                cursor_date=None,
                storage=st,  # type: ignore[arg-type]
                user_id=user.id,
            )

        storage = _MemStorage()
        await _run_store(fetched, storage, date(2025, 3, 1))
        assert call_log == [
            ("store", ba1.id),
            ("store", ba2.id),
            ("settle", ba1.id),
            ("settle", ba2.id),
        ]

        # #80: CancelledError during last_synced_at flush triggers orphan R2 blob deletion.
        storage2 = _MemStorage()
        fetched_cancel = [
            _mk_bank_fetch("15062033158", "ext-1", "tx-cancel", date(2025, 3, 12), D("400.00"))
        ]
        orig_flush = db.flush

        async def _cancel_flush(*args: Any, **kwargs: Any) -> None:
            if conn.last_sync_status == "ok" and storage2.saved:
                raise asyncio.CancelledError("simulated cancel during last_synced_at flush")
            await orig_flush(*args, **kwargs)

        monkeypatch.setattr(db, "flush", _cancel_flush)
        try:
            with pytest.raises(asyncio.CancelledError):
                await _run_store(fetched_cancel, storage2, date(2025, 3, 11))
        finally:
            monkeypatch.setattr(db, "flush", orig_flush)
        assert len(storage2.saved) == 1 and storage2.deleted == storage2.saved

    in_app(client, work)


def test_avtaler_rent_invoices_reloads_and_rechecks_active_wave14(client: TestClient) -> None:
    """#120: generate_monthly_rent_invoices refreshes locked leases and skips deactivated ones."""
    _, cid = _setup_company(client, email="avt120@example.no")

    async def work(db: AsyncSession) -> None:
        comp, _ = await _load_company_and_user(db, cid, "avt120@example.no")
        tenant = await _mk_party(db, comp, PartyType.KUNDE, "KND-1", "Leietaker AS")
        view = await avtaler_service.create_lease(
            db,
            company=comp,
            property_name="Storgata 1",
            unit_label="2. etg",
            tenant_party_id=tenant.id,
            start_date=date(2025, 1, 1),
            monthly_rent_nok=D("10000.00"),
        )
        orig_list = avtaler_service.list_leases

        async def _deactivating_list(*args: Any, **kwargs: Any) -> Any:
            rows = await orig_list(*args, **kwargs)
            await _raw_update(db, PropertyLease, view.lease.id, active=False)
            return rows

        avtaler_service.list_leases = _deactivating_list
        try:
            with pytest.raises(InvalidAvtalerDataError, match="ingen aktive leieforhold"):
                await avtaler_service.generate_monthly_rent_invoices(
                    db, company=comp, year=2025, month=4
                )
        finally:
            avtaler_service.list_leases = orig_list

    in_app(client, work)


def test_anlegg_dispose_saldob_writedown_avskrivning_tempdiff_wave14(client: TestClient) -> None:
    """#32, #33, #34, #131, #132b across anlegg register, saldo, regnskapsmessig, avskrivning."""
    _, cid = _setup_company(client, email="anl32@example.no", first_financial_year=2024)

    async def work(db: AsyncSession) -> None:
        comp, user = await _load_company_and_user(db, cid, "anl32@example.no")
        fy2024 = await ledger_service.ensure_financial_year(db, comp, 2024)
        await ledger_service.ensure_financial_year(db, comp, 2025)
        await ledger_service.ensure_financial_year(db, comp, 2026)

        asset_2024 = await _mk_asset(
            db, comp, user.id, "Maskin 2024", "d", date(2024, 6, 1), "50000.00"
        )
        fy2024.closed_at = datetime.now(UTC)
        await db.flush()

        # #32: Dispose & undo_disposal succeed in OPEN 2025 even though 2024 is closed.
        disposed = await anlegg_register.dispose(
            db,
            company=comp,
            asset_id=asset_2024.id,
            disposed_on=date(2025, 5, 1),
            proceeds=D("20000.00"),
        )
        assert disposed.disposed_on == date(2025, 5, 1)
        undone = await anlegg_register.undo_disposal(db, company=comp, asset_id=asset_2024.id)
        assert undone.disposed_on is None
        with pytest.raises(RegisterYearClosedError):
            await anlegg_register.dispose(
                db,
                company=comp,
                asset_id=asset_2024.id,
                disposed_on=date(2024, 12, 1),
                proceeds=D("10000.00"),
            )

        # #33: Collective Saldogruppe B negative saldo stays open for future goodwill.
        gw1 = await _mk_asset(db, comp, user.id, "Goodwill 1", "b", date(2025, 1, 10), "40000.00")
        await anlegg_register.dispose(
            db, company=comp, asset_id=gw1.id, disposed_on=date(2025, 8, 1), proceeds=D("60000.00")
        )
        await _mk_asset(db, comp, user.id, "Goodwill 2", "b", date(2026, 2, 1), "80000.00")
        spec_25 = await anlegg_saldo.specification(db, company=comp, year=2025)
        b_2025 = next(s for s in spec_25.saldi if s.key == "b")
        assert b_2025.to_gain_loss_account == D("20000.00") and b_2025.closing == D("0.00")
        spec_26 = await anlegg_saldo.specification(db, company=comp, year=2026)
        b_2026 = next(s for s in spec_26.saldi if s.key == "b")
        assert b_2026.additions == D("80000.00") and b_2026.max_depreciation == D("16000.00")

        # #132b: _linear_share Jan 15 acquisition finishes in year 3 (no 1 kr stranded in year 4).
        lin = await _mk_asset(
            db,
            comp,
            user.id,
            "Rettighet Jan 15",
            "lineaer",
            date(2025, 1, 15),
            "100000.00",
            useful_life_years=3,
        )
        for yr in (2025, 2026):
            await anlegg_avskrivning.post(
                db, company=comp, year=yr, today=date(yr + 1, 1, 10), created_by_user_id=user.id
            )
        spec_27 = await anlegg_saldo.specification(db, company=comp, year=2027)
        lin_2027 = next(s for s in spec_27.saldi if s.asset_id == lin.id)
        assert lin_2027.max_depreciation == D("33334.00") and lin_2027.closing == D("0.00")

        # #34: Out-of-order monthly dep & back-dated writedown cap vs date.max + Company lock.
        monthly_asset = await _mk_asset(
            db,
            comp,
            user.id,
            "Linjær bil",
            "c",
            date(2025, 1, 1),
            "12000.00",
            accounting_depreciation_method="linear_monthly",
            useful_life_months=12,
            residual_value=D("0.00"),
        )
        await anlegg_regnskapsmessig.post_writedown(
            db,
            company=comp,
            asset_id=monthly_asset.id,
            event_date=date(2025, 6, 15),
            amount=D("11500.00"),
            reason="Skade i juni",
            created_by_user_id=user.id,
        )
        with pytest.raises(InvalidFixedAssetError, match="overstiger"):
            await anlegg_regnskapsmessig.post_writedown(
                db,
                company=comp,
                asset_id=monthly_asset.id,
                event_date=date(2025, 3, 15),
                amount=D("600.00"),
                reason="Tilbakedatert nedskrivning",
                created_by_user_id=user.id,
            )
        prev_jan = await anlegg_regnskapsmessig.preview_monthly(
            db, company=comp, year=2025, month=1
        )
        assert next(i for i in prev_jan.items if i.asset_id == monthly_asset.id).amount == D(
            "500.00"
        )

        queries, listener = _capture_sql(db)
        try:
            await anlegg_regnskapsmessig.post_writedown(
                db,
                company=comp,
                asset_id=asset_2024.id,
                event_date=date(2025, 6, 1),
                amount=D("1000.00"),
                reason="Verdifall",
                created_by_user_id=user.id,
            )
        finally:
            _detach_sql(db, listener)
        assert next(i for i, q in enumerate(queries) if "FROM company" in q) < next(
            i for i, q in enumerate(queries) if "FROM fixed_asset" in q
        )

        # #131: avskrivning.post refreshes stale FinancialYear with populate_existing=True.
        fy2027 = await ledger_service.ensure_financial_year(db, comp, 2027)
        await _raw_update(db, FinancialYear, fy2027.id, closed_at=datetime.now(UTC))
        with pytest.raises(DepreciationNotPostableError):
            await anlegg_avskrivning.post(
                db, company=comp, year=2027, today=date(2028, 1, 10), created_by_user_id=user.id
            )

    in_app(client, work)


def test_anlegg_temp_differences_zero_basis_unallocated_saldo_wave14(client: TestClient) -> None:
    """#132a: Zero-basis active assets in a group route opening tax saldo to unallocated_saldi."""
    _, cid = _setup_company(client, email="anl132@example.no", first_financial_year=2025)

    async def work(db: AsyncSession) -> None:
        comp, user = await _load_company_and_user(db, cid, "anl132@example.no")
        await anlegg_register.set_openings(
            db,
            company=comp,
            year=2025,
            rows=[anlegg_register.OpeningInput("a", D("50000.00"), account_number="1250")],
            created_by_user_id=user.id,
        )
        await _mk_asset(
            db,
            comp,
            user.id,
            "Fullfinansiert tilskudds-PC",
            "a",
            date(2025, 2, 1),
            "30000.00",
            grant=D("30000.00"),
            grant_reduces_cost=True,
        )
        report = await anlegg_regnskapsmessig.temporary_differences(db, company=comp, year=2025)
        # Opening 50 000 on group "a" (30 %): 15 000 tax depreciation -> 35 000 closing tax value.
        assert report.total_tax_value == D("35000.00")
        assert report.total_tax_depreciation_year == D("15000.00")
        assert any(it.asset_id is None and it.saldo_key == "a" for it in report.items)

    in_app(client, work)


def test_arsoppgjor_buskap_closing_skattekort_wave14(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#35, #133, #158 across buskap, closing, and skattekort."""
    _, cid = _setup_company(
        client,
        email="ars35@example.no",
        first_financial_year=2025,
        organisation_form="ENK",
        landbruk=True,
    )

    async def work(db: AsyncSession) -> None:
        comp, user = await _load_company_and_user(db, cid, "ars35@example.no")
        await ledger_service.ensure_financial_year(db, comp, 2025)
        await ledger_service.ensure_financial_year(db, comp, 2026)

        line = [
            buskap.CountLineInput(
                side="utgaende",
                category="annet",
                kind="innkjopt",
                description="Kraftfôr",
                quantity=D("100"),
                unit="kg",
                valuation="kostpris",
                unit_value=D("10.00"),
            )
        ]
        await buskap.post_count(db, company=comp, year=2025, lines=line, created_by_user_id=user.id)
        await buskap.post_count(db, company=comp, year=2026, lines=line, created_by_user_id=user.id)
        with pytest.raises(FarmListConflictError, match="2026"):
            await buskap.post_count(
                db, company=comp, year=2025, lines=line, correct=True, created_by_user_id=user.id
            )
        with pytest.raises(FarmListConflictError, match="2026"):
            await buskap.withdraw_count(db, company=comp, year=2025, created_by_user_id=user.id)
        await buskap.withdraw_count(db, company=comp, year=2026, created_by_user_id=user.id)
        await buskap.withdraw_count(db, company=comp, year=2025, created_by_user_id=user.id)

        # #158: skattekort.upsert recovers from IntegrityError via begin_nested() savepoint.
        card = FarmTaxCard(
            company_id=comp.id,
            financial_year=2025,
            driftsenhet="RaceRow",
            jordbrukskonto_aktiv=False,
        )
        db.add(card)
        await db.flush()
        orig_load = skattekort._load_card
        calls = {"n": 0}

        async def _stale_once(
            session: AsyncSession, *, company: Company, year: int, for_update: bool = False
        ) -> FarmTaxCard | None:
            calls["n"] += 1
            return (
                None
                if calls["n"] == 1
                else await orig_load(session, company=company, year=year, for_update=for_update)
            )

        monkeypatch.setattr(skattekort, "_load_card", _stale_once)
        card_in = skattekort.FarmTaxCardInput(
            driftsenhet="Testgård", jordbrukskonto_aktiv=True, jordbruk_sats=D("85")
        )
        saved_card = await skattekort.upsert(
            db, company=comp, year=2025, data=card_in, updated_by_user_id=user.id
        )
        assert saved_card.driftsenhet == "Testgård" and saved_card.jordbrukskonto.aktiv is True
        monkeypatch.setattr(skattekort, "_load_card", orig_load)

        # #133a: Offsetting Dr 8800 / Cr 8960 sums to 0 yet triggers blocking allerede_disponert.
        accs = {
            a.account_number: a
            for a in (
                await db.scalars(
                    select(Account).where(
                        Account.company_id == comp.id, Account.account_number.in_(("8800", "8960"))
                    )
                )
            ).all()
        }
        journal = await db.scalar(
            select(Journal).where(Journal.company_id == comp.id, Journal.journal_id == "BILAG")
        )
        if journal is None:
            journal = Journal(
                company_id=comp.id, journal_id="BILAG", description="Bilag", journal_type="bilag"
            )
            db.add(journal)
            await db.flush()
        tx = Transaction(
            journal_id=journal.id,
            transaction_id=await ledger_service._next_voucher_number(db, journal.id, 2025),
            financial_year=2025,
            period=12,
            transaction_date=date(2025, 12, 31),
            gl_posting_date=date(2025, 12, 31),
            description="Motregnet disponering",
            created_by_user_id=user.id,
        )
        tx.lines = [
            TransactionLine(
                record_id="1",
                account=accs["8800"],
                description="D",
                debit=D("5000.00"),
                credit=D("0"),
            ),
            TransactionLine(
                record_id="2",
                account=accs["8960"],
                description="K",
                debit=D("0"),
                credit=D("5000.00"),
            ),
        ]
        posting.post(tx)
        db.add(tx)
        await db.flush()
        plan_offset = await closing.plan_closing(
            db, company=comp, year=2025, today=date(2026, 2, 1)
        )
        assert any(f.code == "allerede_disponert" for f in blocking(plan_offset.findings))

        # #133b: close_year refreshes stale closed_at under FOR UPDATE + populate_existing.
        fy2025 = await ledger_service.ensure_financial_year(db, comp, 2025)
        await _raw_update(db, FinancialYear, fy2025.id, closed_at=datetime.now(UTC))
        with pytest.raises(YearNotClosableError) as exc_info:
            await closing.close_year(
                db, company=comp, year=2025, today=date(2026, 2, 1), created_by_user_id=user.id
            )
        assert any(f.code == "allerede_avsluttet" for f in exc_info.value.findings)

    in_app(client, work)


def test_arsoppgjor_winding_up_locks_and_reloads_wave14(client: TestClient) -> None:
    """#67: winding_up.end_books and undo lock Company (populate_existing) -> FinancialYear."""
    _, cid = _setup_company(client, email="wind67@example.no", first_financial_year=2025)

    async def work(db: AsyncSession) -> None:
        comp, user = await _load_company_and_user(db, cid, "wind67@example.no")
        await _raw_update(db, Company, comp.id, wound_up_on=date(2025, 6, 30))
        assert comp.wound_up_on is None  # stale identity map
        with pytest.raises(WindingUpConflictError, match="slutter allerede"):
            await winding_up.end_books(
                db,
                company=comp,
                last_day=date(2025, 7, 15),
                today=date(2025, 8, 1),
                created_by_user_id=user.id,
            )

        fy2025 = await ledger_service.ensure_financial_year(db, comp, 2025)
        await _raw_update(db, FinancialYear, fy2025.id, closed_at=datetime.now(UTC))
        with pytest.raises(WindingUpConflictError, match="avsluttet"):
            await winding_up.undo(db, company=comp, created_by_user_id=user.id)

    in_app(client, work)
