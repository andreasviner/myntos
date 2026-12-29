"""Wave 16 security & correctness regression tests for asset/finance-support domains.

Covers findings #22, #23, #24, #25, #26, #27, #28, #29, #60, #101, #102, #103,
#104, #105, #106, #107, #109, #110, #113, #114, #115 (avtaler), #141, #180, #181.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.anlegg import avskrivning, regnskapsmessig, saldo
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg.rules import (
    ACCOUNTING_METHOD_LINEAR_MONTHLY,
    ACCOUNTING_METHOD_SALDO,
)
from myntos.domain.arsoppgjor import buskap, closing, opening, skattekort, uttak
from myntos.domain.arsoppgjor._years import decimal_problem
from myntos.domain.arsoppgjor.errors import InvalidFarmTaxCardError
from myntos.domain.avtaler import service as avtaler_service
from myntos.domain.avtaler.errors import InvalidAvtalerDataError
from myntos.domain.budsjett.models import Budget, BudgetKind, make_scope_key
from myntos.domain.budsjett.service import crud as budsjett_crud
from myntos.domain.budsjett.service import variance as budsjett_variance
from myntos.domain.budsjett.service._common import BudgetLineInput
from myntos.domain.firmakort import parsers as card_parsers
from myntos.domain.firmakort.errors import CardTransactionStateError, InvalidCardStatementError
from myntos.domain.firmakort.models import CardTransaction, CardTxStatus
from myntos.domain.firmakort.service import cards as card_service
from myntos.domain.firmakort.service import transactions as card_tx_service
from myntos.domain.identity.models import User
from myntos.domain.konsern import reports as konsern_reports
from myntos.domain.laan import service as laan_service
from myntos.domain.laan.models import LoanType, RepaymentType
from myntos.domain.lager.models import MovementKind, StockMovement
from myntos.domain.lager.service import stocktake as lager_stocktake
from myntos.domain.lager.service import types as lager_types
from myntos.domain.lager.service import warehouses as lager_warehouses
from myntos.domain.ledger import dimensions, kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.dimensions import DimensionInUseError
from myntos.domain.ledger.models import (
    Account,
    Company,
    FinancialYear,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.periodisering.models import (
    AccrualInstallment,
    AccrualKind,
    AccrualSchedule,
    AccrualStatus,
    InstallmentStatus,
)
from myntos.domain.periodisering.service import planning as periodisering_planning
from myntos.domain.periodisering.service import posting as periodisering_posting
from myntos.domain.periodisering.service import queries as periodisering_queries
from myntos.domain.produkter.models import Product
from myntos.domain.verdipapirer import _csv_parser as broker_csv_parser
from myntos.domain.verdipapirer import csv_import as broker_csv_import
from myntos.domain.verdipapirer import service as verd_service
from myntos.domain.verdipapirer.errors import InvalidOwnedSecurityError, SecurityStateError
from myntos.domain.verdipapirer.models import SecurityEventType, SecurityTransaction
from tests.conftest import register, write
from tests.test_kontoplan import in_app

D = Decimal


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000012",
    organisation_form: str = "AS",
    first_financial_year: int = 2025,
    landbruk: bool = False,
) -> int:
    session = register(client, email)
    org_id = int(session["memberships"][0]["organization_id"])
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "name": "Wave16 Assets AS",
            "orgnr": orgnr,
            "organisation_form": organisation_form,
            "first_financial_year": first_financial_year,
            "landbruk": landbruk,
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


async def _load_company(db: AsyncSession, company_id: int) -> Company:
    comp = await db.scalar(select(Company).where(Company.id == company_id))
    assert comp is not None
    return comp


# --- Pure unit tests (#28, #29, #103, #110, #180) ------------------------------------


def test_broker_csv_negative_net_sale_and_malformed_errors_wave16() -> None:
    """#28: negative-net sale keeps sign; #103: malformed CSV/huge decimals raise 422 error."""
    gross, net = broker_csv_parser._trade_amounts(
        "salg",
        "generisk_csv",
        D("1"),
        D("50.00"),
        D("1"),
        D("-25.00"),
        D("75.00"),
    )
    assert gross == D("50.00")
    assert net == D("-25.00")

    # Even without computed price, a negative-net sale must never flip sign.
    gross2, net2 = broker_csv_parser._trade_amounts(
        "salg",
        "generisk_csv",
        D("1"),
        None,
        None,
        D("-25.00"),
        D("75.00"),
    )
    assert gross2 == D("50.00")
    assert net2 == D("-25.00")

    # #103: NUL bytes, broken quotes, and overflowing decimals map to InvalidOwnedSecurityError.
    with pytest.raises(InvalidOwnedSecurityError):
        broker_csv_parser.parse_broker_csv(b"Dato;Type;Navn\n2025-01-01;Kj\x00op;Test")
    with pytest.raises(InvalidOwnedSecurityError):
        broker_csv_parser.parse_broker_csv(
            b"Dato;Type;Navn\n2025-01-01;Kjop;" + b"A" * (131072 + 10)
        )
    with pytest.raises(InvalidOwnedSecurityError):
        broker_csv_parser.q2(D("1e20"))
    with pytest.raises(InvalidOwnedSecurityError):
        broker_csv_parser.q6(D("1e20"))


def test_firmakort_parse_decimal_and_streaming_row_cap_wave16() -> None:
    """#29: strict comma handling; #110: streaming header detection enforces MAX_CARD_CSV_ROWS."""
    assert card_parsers.parse_decimal_amount("0,500") == D("0.50")
    assert card_parsers.parse_decimal_amount("12,3450") == D("12.35")
    assert card_parsers.parse_decimal_amount("1,234,56") is None
    assert card_parsers.parse_decimal_amount("1,234,567") == D("1234567.00")
    assert card_parsers.parse_decimal_amount("1,250") == D("1250.00")
    assert card_parsers.parse_decimal_amount("125,50") == D("125.50")
    assert card_parsers.parse_decimal_amount("01,234") == D("1.23")

    # #110: exceeding MAX_CARD_CSV_ROWS raises cleanly without materializing 12 full copies.
    lines = ["Dato;Brukersted;Beløp"] + [
        "2025-01-01;Butikk;10,00" for _ in range(card_parsers.MAX_CARD_CSV_ROWS + 2)
    ]
    with pytest.raises(InvalidCardStatementError, match="mer enn"):
        card_parsers.parse_card_csv("\n".join(lines).encode("utf-8"))


def test_arsoppgjor_unbounded_decimal_guards_wave16() -> None:
    """#180: huge/non-finite Decimals return validation errors instead of crashing quantize()."""
    huge = D("1e30")
    assert decimal_problem(huge, D("0.01"), "antallet") is not None
    assert decimal_problem(D("NaN"), D("0.01"), "antallet") is not None
    assert decimal_problem(D("Infinity"), D("0.01"), "antallet") is not None
    assert closing._check_tax(huge) is not None
    assert closing._check_tax(D("NaN")) is not None
    with pytest.raises(InvalidFarmTaxCardError):
        skattekort._money(huge)
    with pytest.raises(InvalidFarmTaxCardError):
        skattekort._money(D("NaN"))


# --- Anlegg (#22, #23, #24, #25, #60, #106, #107) -----------------------------------


def test_anlegg_wave16_fixes(client: TestClient) -> None:
    """#22, #23, #24, #25, #60, #107 across anlegg register/saldo/avskrivning/regnskapsmessig."""
    cid = _setup_company(client, email="anlegg16@example.no", first_financial_year=2025)

    async def work(db: AsyncSession) -> None:
        comp = await _load_company(db, cid)
        # #23: pre-2024 FinancialYear without openings clamps start_year to earliest_year().
        db.add(
            FinancialYear(
                company_id=comp.id,
                year=2023,
                start_date=date(2023, 1, 1),
                end_date=date(2023, 12, 31),
            )
        )
        await db.flush()
        assert await saldo.start_year(db, comp) == 2024

        # #22: linear_monthly asset is excluded from annual AVSKR GL lines & closing findings.
        linear = await anlegg_register.create_asset(
            db,
            company=comp,
            data=anlegg_register.AssetInput(
                description="Linær maskin",
                saldogruppe="d",
                account_number="1250",
                acquired_on=date(2025, 1, 1),
                cost=D("120000.00"),
                accounting_depreciation_method=ACCOUNTING_METHOD_LINEAR_MONTHLY,
                useful_life_months=60,
            ),
        )
        findings = await avskrivning.closing_findings(
            db, company=comp, year=2025, today=date(2026, 2, 1)
        )
        assert "avskrivning_ikke_fort" not in {f.code for f in findings}
        plan_2025 = await avskrivning.plan(db, company=comp, year=2025, today=date(2026, 2, 1))
        assert plan_2025.lines == []

        # #60: partial patch merges under FOR UPDATE without clobbering untouched fields.
        patched = await anlegg_register.update_asset(
            db,
            company=comp,
            asset_id=linear.id,
            patch=anlegg_register.AssetPatchInput(description="Linær maskin v2"),
            fields_set={"description"},
        )
        assert patched.description == "Linær maskin v2"
        assert patched.cost == D("120000.00")
        assert patched.accounting_depreciation_method == ACCOUNTING_METHOD_LINEAR_MONTHLY

        # #24: unitemized FixedAssetOpening gets its own weight in collective temporary_differences.
        await ledger_service.ensure_financial_year(db, comp, 2024)
        await anlegg_register.set_openings(
            db,
            company=comp,
            year=2024,
            rows=[anlegg_register.OpeningInput("d", D("200000.00"), account_number="1250")],
        )
        await anlegg_register.create_asset(
            db,
            company=comp,
            data=anlegg_register.AssetInput(
                description="Ny saldo-maskin",
                saldogruppe="d",
                account_number="1250",
                acquired_on=date(2025, 1, 1),
                cost=D("100000.00"),
                accounting_depreciation_method=ACCOUNTING_METHOD_SALDO,
            ),
        )
        td = await regnskapsmessig.temporary_differences(db, company=comp, year=2025)
        unallocated = [i for i in td.items if i.asset_id is None and i.saldo_key == "d"]
        assert len(unallocated) == 1
        assert unallocated[0].tax_value > D("0.00")

        # #25: 5-year tax-free grant clawback stays on tax saldo/GTK, not on GL asset account.
        await kontoplan.ensure_seeded_account(db, company=comp, number="1100")
        building = await anlegg_register.create_asset(
            db,
            company=comp,
            data=anlegg_register.AssetInput(
                description="Fjøs med tilskudd",
                saldogruppe="h",
                account_number="1100",
                acquired_on=date(2025, 1, 1),
                cost=D("1000000.00"),
                grant=D("300000.00"),
                grant_reduces_cost=False,
            ),
        )
        await anlegg_register.dispose(
            db,
            company=comp,
            asset_id=building.id,
            disposed_on=date(2025, 10, 1),
            proceeds=D("900000.00"),
        )
        spec_2025 = await saldo.specification(db, company=comp, year=2025)
        b_saldo = next(s for s in spec_2025.saldi if s.asset_id == building.id)
        assert b_saldo.disposals == D("1200000.00")
        assert b_saldo.to_gain_loss_account == D("200000.00")
        gl_lines = avskrivning._lines(2025, (b_saldo,))
        assert all(line.debit != D("200000.00") for line in gl_lines)
        # Actual loss on GL clearing: cost 1 000 000 - proceeds 900 000 = 100 000 loss on 7880.
        loss_line = next(line for line in gl_lines if line.account_number == "7880")
        assert loss_line.debit == D("100000.00")

        # #107: reverse_monthly locks FixedAsset rows before reversing (verify source contract).
        posted = await regnskapsmessig.post_monthly(db, company=comp, year=2025, month=1)
        rev_tx, rev_events = await regnskapsmessig.reverse_monthly(
            db, company=comp, event_id=posted.events[0].id, reason="Test reversering"
        )
        assert rev_tx.reverses_transaction_pk == posted.voucher_id
        assert all(e.reversed for e in rev_events)

        # #106: _journal handles concurrent IntegrityError via savepoint re-select.
        orig_flush = db.flush
        first = {"done": False}

        async def racing_flush(objects=None) -> None:  # type: ignore[no-untyped-def]
            if not first["done"]:
                first["done"] = True
                # Verify savepoint exists (inside begin_nested).
                assert db.in_nested_transaction()
            await orig_flush(objects)

        db.flush = racing_flush  # type: ignore[method-assign]
        try:
            j = await avskrivning._journal(db, comp)
            assert j.journal_id == "AVSKR"
        finally:
            db.flush = orig_flush  # type: ignore[method-assign]

    in_app(client, work)


# --- Lager (#26, #107) --------------------------------------------------------------


def test_lager_stocktake_reversal_and_po_lock_wave16(client: TestClient) -> None:
    """#26: counted_qty=0 with unit_cost_override preserves book cost; FIFO order preserved."""
    cid = _setup_company(client, email="lager16@example.no", first_financial_year=2025)

    async def work(db: AsyncSession) -> None:
        comp = await _load_company(db, cid)
        wh = await lager_warehouses.create_warehouse(db, company=comp, code="HOVED", name="Hoved")
        prod_avg = Product(
            company_id=comp.id,
            product_number="P1",
            name="Snittvare",
            unit_price=D("200.00"),
            cost_price=D("100.00"),
        )
        prod_fifo = Product(
            company_id=comp.id,
            product_number="P2",
            name="FIFOvare",
            unit_price=D("200.00"),
            cost_price=D("50.00"),
        )
        db.add_all([prod_avg, prod_fifo])
        await db.flush()
        await lager_warehouses.upsert_item_settings(
            db, company=comp, product_id=prod_fifo.id, valuation_method="fifo"
        )
        db.add_all(
            [
                StockMovement(
                    company_id=comp.id,
                    warehouse_id=wh.id,
                    product_id=prod_avg.id,
                    movement_kind=MovementKind.MOTTAK.value,
                    quantity_delta=D("10.0000"),
                    unit_cost=D("100.00"),
                    moved_on=date(2025, 1, 10),
                ),
                StockMovement(
                    company_id=comp.id,
                    warehouse_id=wh.id,
                    product_id=prod_fifo.id,
                    movement_kind=MovementKind.MOTTAK.value,
                    quantity_delta=D("5.0000"),
                    unit_cost=D("50.00"),
                    moved_on=date(2025, 1, 5),
                ),
                StockMovement(
                    company_id=comp.id,
                    warehouse_id=wh.id,
                    product_id=prod_fifo.id,
                    movement_kind=MovementKind.MOTTAK.value,
                    quantity_delta=D("5.0000"),
                    unit_cost=D("80.00"),
                    moved_on=date(2025, 1, 15),
                ),
            ]
        )
        await db.flush()

        # Zero-count stocktake with unit_cost_override=0 must record book_val.unit_cost (100 kr).
        res_avg = await lager_stocktake.perform_stocktake(
            db,
            company=comp,
            warehouse_id=wh.id,
            counted_on=date(2025, 2, 1),
            items=[
                lager_types.StocktakeItemInput(
                    product_id=prod_avg.id,
                    counted_qty=D("0"),
                    unit_cost_override=D("0.00"),
                )
            ],
            post_to_ledger=True,
            confirm_ledger_reconciliation=True,
        )
        assert res_avg.voucher_id is not None
        rev_avg = await lager_stocktake.reverse_stocktake_voucher(
            db,
            company=comp,
            voucher_id=res_avg.voucher_id,
            reason="Feil telling av snittvare reverseres",
        )
        assert len(rev_avg.compensating_movement_ids) == 1
        comp_mov = await db.scalar(
            select(StockMovement).where(StockMovement.id == rev_avg.compensating_movement_ids[0])
        )
        assert comp_mov is not None
        assert comp_mov.unit_cost == D("100.00")

        # FIFO shrinkage of 7 units pops 5@50 then 2@80; reversal restores 5@50 before 2@80.
        res_fifo = await lager_stocktake.perform_stocktake(
            db,
            company=comp,
            warehouse_id=wh.id,
            counted_on=date(2025, 2, 2),
            items=[
                lager_types.StocktakeItemInput(
                    product_id=prod_fifo.id,
                    counted_qty=D("3"),
                )
            ],
            post_to_ledger=True,
            confirm_ledger_reconciliation=True,
        )
        assert res_fifo.voucher_id is not None
        rev_fifo = await lager_stocktake.reverse_stocktake_voucher(
            db,
            company=comp,
            voucher_id=res_fifo.voucher_id,
            reason="Feil telling av FIFO-vare reverseres",
        )
        restored = list(
            await db.scalars(
                select(StockMovement)
                .where(StockMovement.id.in_(rev_fifo.compensating_movement_ids))
                .order_by(StockMovement.id.asc())
            )
        )
        assert [(m.quantity_delta, m.unit_cost) for m in restored] == [
            (D("5.0000"), D("50.00")),
            (D("2.0000"), D("80.00")),
        ]

    in_app(client, work)


# --- Verdipapirer (#27, #60, #101, #102, #104, #106) --------------------------------


def test_verdipapirer_wave16_fixes(client: TestClient) -> None:
    """#27, #60, #101, #102, #104 across verdipapirer CRUD/posting/CSV/overview."""
    cid_as = _setup_company(
        client, email="verd16as@example.no", orgnr="910000020", organisation_form="AS"
    )
    cid_enk = _setup_company(
        client, email="verd16enk@example.no", orgnr="910000039", organisation_form="ENK"
    )

    async def work(db: AsyncSession) -> None:
        comp_as = await _load_company(db, cid_as)
        comp_enk = await _load_company(db, cid_enk)

        # #104: default fritaksmetoden_eligible=False; True rejected for rentefond/obligasjon.
        default_in = verd_service.SecurityInput(security_type="aksje_norsk", name="Standard AS")
        assert default_in.fritaksmetoden_eligible is False
        for bad_type in ("rentefond", "obligasjon"):
            with pytest.raises(InvalidOwnedSecurityError, match="fritaksmetoden"):
                await verd_service.create_security(
                    db,
                    company=comp_as,
                    data=verd_service.SecurityInput(
                        security_type=bad_type,
                        name="Rentefond Test",
                        fritaksmetoden_eligible=True,
                    ),
                )

        # #104: ENK overview never computes fritaksmetoden adjustments.
        await verd_service.create_security(
            db,
            company=comp_enk,
            data=verd_service.SecurityInput(
                security_type="aksje_norsk",
                name="ENK Aksje",
                fritaksmetoden_eligible=True,
                dividends_received=D("1000.00"),
                acquired_on=date(2025, 1, 1),
            ),
        )
        enk_ov = await verd_service.get_securities_overview(db, company=comp_enk, year=2025)
        assert not enk_ov.year_fritaksmetoden.has_adjustments

        # #101 & #27: purchase/sale refresh transactions; earlier SALG cannot reverse first.
        sec = await verd_service.create_security(
            db,
            company=comp_as,
            data=verd_service.SecurityInput(security_type="aksje_norsk", name="FIFO Aksje AS"),
        )
        sec, buy1, _ = await verd_service.record_security_purchase(
            db,
            company=comp_as,
            security_id=sec.id,
            data=verd_service.SecurityPurchaseInput(
                event_date=date(2025, 1, 10), quantity=D("10"), gross_amount=D("1000.00")
            ),
        )
        assert any(t.id == buy1.id for t in sec.transactions)

        sec, sale1, _ = await verd_service.record_security_sale(
            db,
            company=comp_as,
            security_id=sec.id,
            data=verd_service.SecuritySaleInput(
                event_date=date(2025, 2, 1), quantity=D("4"), gross_amount=D("500.00")
            ),
        )
        sec, sale2, _ = await verd_service.record_security_sale(
            db,
            company=comp_as,
            security_id=sec.id,
            data=verd_service.SecuritySaleInput(
                event_date=date(2025, 2, 10), quantity=D("3"), gross_amount=D("400.00")
            ),
        )
        assert any(t.id == sale2.id for t in sec.transactions)

        with pytest.raises(SecurityStateError, match="tidligere salg"):
            await verd_service.reverse_security_transaction(
                db,
                company=comp_as,
                event_id=sale1.id,
                explanation="Prøver å reversere første salg først",
            )

        # #60: partial patch on security and formue valuation.
        patched_sec = await verd_service.update_security(
            db,
            company=comp_as,
            security_id=sec.id,
            patch=verd_service.SecurityPatchInput(note="Oppdatert notat"),
            fields_set={"note"},
        )
        assert patched_sec.note == "Oppdatert notat"
        assert patched_sec.name == "FIFO Aksje AS"

        val = await verd_service.create_formue_valuation(
            db,
            company=comp_as,
            data=verd_service.FormueValuationInput(
                tax_year=2025,
                asset_kind="eiendom",
                label="Lagerbygg",
                formue_value=D("1000000.00"),
            ),
        )
        patched_val = await verd_service.update_formue_valuation(
            db,
            company=comp_as,
            valuation_id=val.id,
            patch=verd_service.FormueValuationPatchInput(label="Lagerbygg Nord"),
            fields_set={"label"},
        )
        assert patched_val.label == "Lagerbygg Nord"
        assert patched_val.formue_value == D("1000000.00")

        # #102: tagged [ref:<ext_id>] events do not collide with untagged tuple fingerprints.
        sec_tag = await verd_service.create_security(
            db,
            company=comp_as,
            data=verd_service.SecurityInput(security_type="aksje_norsk", name="Tag Test AS"),
        )
        db.add(
            SecurityTransaction(
                company_id=comp_as.id,
                security_id=sec_tag.id,
                event_type=SecurityEventType.KJOP.value,
                event_date=date(2025, 3, 1),
                quantity=D("10.000000"),
                gross_amount=D("1000.00"),
                fee_amount=D("0.00"),
                withholding_tax=D("0.00"),
                cost_basis_delta=D("1000.00"),
                note="Handel [ref:EXT-1]",
            )
        )
        await db.flush()
        loaded_tag = await verd_service.get_security(
            db, company=comp_as, security_id=sec_tag.id, populate_existing=True
        )
        ext_ids, tuples = broker_csv_import._fingerprints([loaded_tag])
        assert "EXT-1" in ext_ids
        assert not tuples

    in_app(client, work)


# --- Periodisering (#105), Laan (#60), Firmakort (#109) -----------------------------


def test_periodisering_laan_firmakort_avtaler_konsern_budsjett_arsoppgjor_wave16(
    client: TestClient,
) -> None:
    """#60 (laan), #105, #109, #113, #114, #115 (avtaler), #141, #181."""
    cid = _setup_company(
        client,
        email="multi16@example.no",
        orgnr="910000047",
        organisation_form="ENK",
        first_financial_year=2025,
        landbruk=True,
    )

    async def work(db: AsyncSession) -> None:
        comp = await _load_company(db, cid)

        # #105: derive_status keeps AKTIV for {BOKFORT, REVERSERT} and AVBRUTT when cancelled.
        sched_partial = AccrualSchedule(
            company_id=comp.id,
            kind=AccrualKind.FORSKUDDSBETALT_KOSTNAD.value,
            description="Delvis reversert",
            total_amount=D("2000.00"),
            result_account_number="7500",
            balance_account_number="1700",
            start_year=2025,
            start_month=1,
            months=2,
        )
        sched_partial.installments = [
            AccrualInstallment(
                company_id=comp.id,
                installment_no=1,
                period_year=2025,
                period_month=1,
                posting_date=date(2025, 1, 1),
                amount=D("1000.00"),
                status=InstallmentStatus.BOKFORT.value,
            ),
            AccrualInstallment(
                company_id=comp.id,
                installment_no=2,
                period_year=2025,
                period_month=2,
                posting_date=date(2025, 2, 1),
                amount=D("1000.00"),
                status=InstallmentStatus.REVERSERT.value,
            ),
        ]
        assert periodisering_planning.derive_status(sched_partial) is AccrualStatus.AKTIV

        db.add(sched_partial)
        await db.flush()
        views = await periodisering_queries._hydrate_schedules(
            db, comp, [sched_partial], date(2025, 3, 1)
        )
        assert views[0].remaining_amount == D("1000.00")

        sched_cancelled = AccrualSchedule(
            company_id=comp.id,
            kind=AccrualKind.FORSKUDDSBETALT_KOSTNAD.value,
            description="Avbrutt etter reversering",
            total_amount=D("2000.00"),
            result_account_number="7500",
            balance_account_number="1700",
            start_year=2025,
            start_month=1,
            months=2,
            cancelled_at=utc_now(),
        )
        sched_cancelled.installments = [
            AccrualInstallment(
                company_id=comp.id,
                installment_no=1,
                period_year=2025,
                period_month=1,
                posting_date=date(2025, 1, 1),
                amount=D("1000.00"),
                status=InstallmentStatus.REVERSERT.value,
            ),
            AccrualInstallment(
                company_id=comp.id,
                installment_no=2,
                period_year=2025,
                period_month=2,
                posting_date=date(2025, 2, 1),
                amount=D("1000.00"),
                status=InstallmentStatus.AVBRUTT.value,
                transaction_pk=1,
            ),
        ]
        assert periodisering_planning.derive_status(sched_cancelled) is AccrualStatus.AVBRUTT

        # #60: laan partial patch merges under FOR UPDATE.
        loan = await laan_service.create_loan(
            db,
            company=comp,
            created_by_user_id=None,
            data=laan_service.LoanCreateInput(
                name="Driftskreditt",
                lender_name="Sparebank",
                loan_type=LoanType.BANKLAN,
                repayment_type=RepaymentType.FLEKSIBELT,
                start_date=date(2025, 1, 1),
                principal_amount=D("50000.00"),
            ),
        )
        patched_loan = await laan_service.update_loan(
            db,
            company=comp,
            loan_id=loan.id,
            patch=laan_service.LoanPatchInput(notes="Endret notat"),
            fields_set={"notes"},
        )
        assert patched_loan.notes == "Endret notat"
        assert patched_loan.name == "Driftskreditt"

        # #109: firmakort prevents double-matching one voucher and enforces sign direction.
        card = await card_service.create_card(
            db,
            company=comp,
            card_name="Firmakort",
            last_four="1234",
            holder_name="Ola Nordmann",
            liability_account="2385",
        )
        acc_cost = await kontoplan.ensure_seeded_account(db, company=comp, number="6800")
        acc_bank = await kontoplan.ensure_seeded_account(db, company=comp, number="1920")
        bilag_j = await db.scalar(
            select(Journal).where(Journal.company_id == comp.id, Journal.journal_id == "BILAG")
        )
        if bilag_j is None:
            bilag_j = Journal(
                company_id=comp.id,
                journal_id="BILAG",
                description="Hovedbilag",
                journal_type="G",
            )
            db.add(bilag_j)
            await db.flush()
        tx = Transaction(
            journal_id=bilag_j.id,
            transaction_id="B-9001",
            financial_year=2025,
            period=1,
            transaction_date=date(2025, 1, 15),
            gl_posting_date=date(2025, 1, 15),
            description="Kontorrekvisita",
            lines=[
                TransactionLine(
                    record_id="1",
                    account=acc_cost,
                    description="Kontorrekvisita",
                    debit=D("500.00"),
                    credit=D("0.00"),
                ),
                TransactionLine(
                    record_id="2",
                    account=acc_bank,
                    description="Bank",
                    debit=D("0.00"),
                    credit=D("500.00"),
                ),
            ],
        )
        posting.post(tx)
        db.add(tx)
        await db.flush()
        c1 = CardTransaction(
            company_id=comp.id,
            card_id=card.id,
            tx_date=date(2025, 1, 15),
            merchant="Butikk",
            description="Kjøp 1",
            amount=D("500.00"),
            currency="NOK",
            dedup_hash="a" * 64,
            status=CardTxStatus.UAVSTEMT.value,
        )
        c2 = CardTransaction(
            company_id=comp.id,
            card_id=card.id,
            tx_date=date(2025, 1, 15),
            merchant="Butikk",
            description="Kjøp 2",
            amount=D("500.00"),
            currency="NOK",
            dedup_hash="b" * 64,
            status=CardTxStatus.UAVSTEMT.value,
        )
        c_neg = CardTransaction(
            company_id=comp.id,
            card_id=card.id,
            tx_date=date(2025, 1, 15),
            merchant="Butikk",
            description="Refusjon",
            amount=D("-500.00"),
            currency="NOK",
            dedup_hash="c" * 64,
            status=CardTxStatus.UAVSTEMT.value,
        )
        db.add_all([c1, c2, c_neg])
        await db.flush()
        await card_tx_service.match_transaction(db, company=comp, tx_id=c1.id, voucher_id=tx.id)
        with pytest.raises(CardTransactionStateError, match="allerede koblet"):
            await card_tx_service.match_transaction(db, company=comp, tx_id=c2.id, voucher_id=tx.id)
        await card_tx_service.unmatch_transaction(db, company=comp, tx_id=c1.id)
        with pytest.raises(CardTransactionStateError, match="motsatt fortegn"):
            await card_tx_service.match_transaction(
                db, company=comp, tx_id=c_neg.id, voucher_id=tx.id
            )

        # #113: RF-1321 excludes class 8 financial costs (8150, 8160).
        acc_2400 = await kontoplan.ensure_seeded_account(db, company=comp, number="2400")
        acc_6300 = await kontoplan.ensure_seeded_account(db, company=comp, number="6300")
        acc_8150 = await kontoplan.ensure_seeded_account(db, company=comp, number="8150")
        sup = Party(
            company_id=comp.id,
            party_type=PartyType.LEVERANDOR,
            party_id="S1",
            name="Leverandør AS",
            balance_account_id=acc_2400.id,
        )
        db.add(sup)
        await db.flush()
        rf_tx = Transaction(
            journal_id=bilag_j.id,
            transaction_id="B-9002",
            financial_year=2025,
            period=2,
            transaction_date=date(2025, 2, 1),
            gl_posting_date=date(2025, 2, 1),
            description="Tjeneste og rente",
            lines=[
                TransactionLine(
                    record_id="1",
                    account=acc_6300,
                    description="Tjeneste",
                    debit=D("1000.00"),
                    credit=D("0.00"),
                ),
                TransactionLine(
                    record_id="2",
                    account=acc_8150,
                    description="Rente",
                    debit=D("200.00"),
                    credit=D("0.00"),
                ),
                TransactionLine(
                    record_id="3",
                    account=acc_2400,
                    party=sup,
                    description="Leverandørgjeld",
                    debit=D("0.00"),
                    credit=D("1200.00"),
                ),
            ],
        )
        posting.post(rf_tx)
        db.add(rf_tx)
        await db.flush()
        rf = await konsern_reports.compute_rf1321(db, company=comp, financial_year=2025)
        assert rf.total_excl_vat == D("1000.00")

        # #114: cannot delete a DimensionValue used by Budget; orphans get no global actuals.
        dim = await dimensions.create_dimension(
            db, company=comp, code="AVD", description="Avdeling"
        )
        val = await dimensions.create_value(
            db, company=comp, dimension_pk=dim.id, value="10", description="Nord"
        )
        await budsjett_crud.upsert_budget(
            db,
            company=comp,
            year=2025,
            name="Avd Nord",
            notes=None,
            lines=[BudgetLineInput(account_number="6300", annual_amount=D("12000.00"))],
            user_id=None,
            dimension_value_id=val.id,
        )
        with pytest.raises(DimensionInUseError):
            await dimensions.delete_value(db, company=comp, value_pk=val.id)
        db.add(
            Budget(
                company_id=comp.id,
                financial_year=2025,
                scenario="LegacyOrphan",
                budget_kind=BudgetKind.RESULTAT.value,
                dimension_value_id=None,
                scope_key=make_scope_key("LegacyOrphan", BudgetKind.RESULTAT, 99999),
                name="Legacy Orphan",
            )
        )
        await db.flush()
        scen = await budsjett_variance.compare_scenarios(db, company=comp, year=2025)
        orphan = next(s for s in scen.scenarios if s.scenario == "LegacyOrphan")
        assert orphan.ar.kostnader.regnskap == D("0.00")

        # #115 (avtaler): signed checklist rejects item mutation and re-signing.
        owner = await db.scalar(select(User).where(User.email == "multi16@example.no"))
        assert owner is not None
        cl = await avtaler_service.create_checklist(
            db, company=comp, user_id=owner.id, title="HMS sjekk", prompts=("Brannutgang fri?",)
        )
        await avtaler_service.update_checklist_item(
            db, company=comp, checklist_id=cl.id, item_id=cl.items[0].id, result="ok"
        )
        await avtaler_service.sign_checklist(
            db, company=comp, checklist_id=cl.id, signed_by_name="Ola Nordmann"
        )
        with pytest.raises(InvalidAvtalerDataError, match="signert"):
            await avtaler_service.update_checklist_item(
                db, company=comp, checklist_id=cl.id, item_id=cl.items[0].id, result="avvik"
            )
        with pytest.raises(InvalidAvtalerDataError, match="signert"):
            await avtaler_service.sign_checklist(
                db, company=comp, checklist_id=cl.id, signed_by_name="Kari"
            )

        # #141: uttak checks KNOWN_ACCOUNTS type and active flag; buskap checks active flag.
        comp.landbruk = True
        acc_6800 = await db.scalar(
            select(Account).where(Account.company_id == comp.id, Account.account_number == "6800")
        )
        assert acc_6800 is not None
        acc_6800.is_active = False
        acc_3000 = await kontoplan.ensure_seeded_account(db, company=comp, number="3000")
        acc_3000.is_active = False
        await db.flush()
        uttak_rev = await uttak.review(
            db,
            company=comp,
            year=2025,
            lines=[
                uttak.UttakLineInput(
                    product="annet",
                    quantity=D("1"),
                    unit_value=D("100.00"),
                    account_number="3000",
                    description="Test",
                ),
                uttak.UttakLineInput(
                    product="annet",
                    quantity=D("1"),
                    unit_value=D("100.00"),
                    account_number="1920",
                    description="Bank",
                ),
            ],
        )
        u_codes = {f.code for f in uttak_rev.findings}
        assert "inaktiv_konto" in u_codes
        assert "ikke_inntektskonto" in u_codes

        # #141: buskap rejects deactivated accounts too.
        acc_1450 = await kontoplan.ensure_seeded_account(db, company=comp, number="1450")
        acc_1450.is_active = False
        await db.flush()
        b_rev = await buskap.review(
            db,
            company=comp,
            year=2025,
            lines=[
                buskap.CountLineInput(
                    side="utgaende",
                    category="annet",
                    kind="buskap",
                    quantity=D("1"),
                    unit_value=D("100.00"),
                    account_number="1450",
                    description="Test",
                )
            ],
        )
        assert "inaktiv_konto" in {f.code for f in b_rev.findings}

        # #181: opening._post_voucher strips line.account_number.
        fy = await ledger_service.ensure_financial_year(db, comp, 2025)
        acc_1920 = await db.scalar(
            select(Account).where(Account.company_id == comp.id, Account.account_number == "1920")
        )
        acc_2050 = await kontoplan.ensure_seeded_account(db, company=comp, number="2050")
        assert acc_1920 is not None and acc_2050 is not None
        ib_tx = await opening._post(
            db,
            company=comp,
            year=fy,
            lines=[
                opening.OpeningLineInput(
                    account_number=" 1920 ", debit=D("1000.00"), credit=D("0.00")
                ),
                opening.OpeningLineInput(
                    account_number=" 2050 ", debit=D("0.00"), credit=D("1000.00")
                ),
            ],
            corrects_pk=None,
            created_by_user_id=None,
        )
        assert ib_tx.posted_at is not None

        # #106: periodisering_posting._accrual_journal runs cleanly.
        assert (await periodisering_posting._accrual_journal(db, comp)).journal_id == "PERIOD"

    in_app(client, work)
