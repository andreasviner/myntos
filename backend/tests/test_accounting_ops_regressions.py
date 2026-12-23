"""Regression tests for Dec 23 operational accounting items:
SAF-T planner journal collision dedup (#18), stocktake write-downs (#22a),
Z-report duplicate guard (#22c), and Section 7 (loans duplicate installment,
periodisering duplicate/repost/cancel-clearing, klienter O(1) batched SQL & 2FA).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.core.clock import utc_now
from myntos.domain.identity.models import User, UserTotp
from myntos.domain.klienter import service as klienter_service
from myntos.domain.ledger.chart import INPUT_VAT_ACCOUNT, OUTPUT_VAT_ACCOUNT
from myntos.domain.ledger.models import Company
from myntos.domain.oppgjor.errors import DuplicateSettlementError
from myntos.domain.oppgjor.zreport import (
    ZReportPayload,
    ZReportPaymentLine,
    ZReportPaymentMethod,
    ZReportSaleLine,
    book_z_report,
)
from tests.conftest import register, write
from tests.test_cashflow_api import create_company
from tests.test_filings_accounting_regressions import _trial_balance_map, _valid_orgnr
from tests.test_kontoplan import in_app
from tests.test_laan import _sample_loan_payload
from tests.test_laan import _setup_company as _laan_company
from tests.test_lager import _create_product, _create_supplier
from tests.test_mva_api import LAST_YEAR
from tests.test_oppgjor import _setup_company as _oppgjor_company
from tests.test_saft_import import ACCOUNTS as SAFT_ACCOUNTS
from tests.test_saft_import import saft_file
from tests.test_saft_voucher_import import _bilag as _saft_plan
from tests.test_saft_voucher_import import _line as _saft_line
from tests.test_saft_voucher_import import _opening as _saft_opening
from tests.test_saft_voucher_import import _post as _saft_post
from tests.test_saft_voucher_import import _voucher as _saft_voucher

# --- #18: SAF-T planner dedup when newer export adds colliding journal -------------


def test_saft_planner_skips_already_imported_voucher_when_second_journal_collides(
    client: TestClient,
) -> None:
    """Export 1 imports journal K tx 1 as '{Y}-1'; Export 2 adds journal L tx 1.

    Planner must recognise K-1 as already imported (zero duplicate postings) and
    import only L-1 as '{Y}-L-1'.
    """
    session = register(client, "saft-dedup@example.no")
    org_id = session["memberships"][0]["organization_id"]
    co_res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": _valid_orgnr(3),
            "name": "SAFT Dedup AS",
            "first_financial_year": LAST_YEAR,
            "organisation_form": "AS",
            "vat_registered": True,
        },
    )
    assert co_res.status_code == 201, co_res.text
    cid = co_res.json()["id"]

    tx_k1 = _saft_voucher(
        "1",
        "01-15",
        "Salg kontant januar",
        "Salg",
        [
            _saft_line("1", "1920", "1250.00", "01-15"),
            _saft_line("2", "3000", "-1000.00", "01-15", tax=("3", "1000.00", "250.00")),
            _saft_line("3", "2700", "-250.00", "01-15"),
        ],
    )
    tx_l1 = _saft_voucher(
        "1",
        "02-10",
        "Kontorutstyr februar",
        "Leverandør",
        [
            _saft_line("4", "6800", "400.00", "02-10", tax=("1", "400.00", "100.00")),
            _saft_line("5", "2710", "100.00", "02-10"),
            _saft_line("6", "1920", "-500.00", "02-10"),
        ],
    )
    journal_k = (
        f"<Journal><JournalID>K</JournalID><Description>Kasse</Description>"
        f"<Type>GL</Type>{tx_k1}</Journal>"
    )
    journal_l = (
        f"<Journal><JournalID>L</JournalID><Description>Leverandør</Description>"
        f"<Type>GL</Type>{tx_l1}</Journal>"
    )

    def _entries(journals: list[str], count: int, total: str) -> str:
        return (
            f"<GeneralLedgerEntries><NumberOfEntries>{count}</NumberOfEntries>"
            f"<TotalDebit>{total}</TotalDebit><TotalCredit>{total}</TotalCredit>"
            f"{''.join(journals)}</GeneralLedgerEntries>"
        )

    saft_accounts = [
        *SAFT_ACCOUNTS,
        ("2700", "Utgående merverdiavgift", "kortsiktigGjeld", "2740", "0", "0"),
        ("3000", "Salgsinntekt", "salgsinntekt", "3000", "0", "0"),
        ("6800", "Kontorrekvisita", "driftskostnad", "6800", "0", "0"),
    ]

    # Export 1: post opening balance first, then import single journal K -> '{Y}-1'.
    export1 = saft_file(
        orgnr=co_res.json()["orgnr"],
        year=LAST_YEAR,
        accounts=saft_accounts,
        after_master=_entries([journal_k], 1, "1250.00"),
    )
    _saft_opening(client, cid, export1)
    p1 = _saft_post(client, cid, export1)
    assert p1.status_code == 201, p1.text
    assert p1.json()["posted"] == 1

    # Export 2: adds journal L with colliding TransactionID=1 alongside K's TransactionID=1.
    export2 = saft_file(
        orgnr=co_res.json()["orgnr"],
        year=LAST_YEAR,
        accounts=saft_accounts,
        after_master=_entries([journal_k, journal_l], 2, "1750.00"),
    )
    plan2 = _saft_plan(client, cid, export2)
    assert plan2.status_code == 200, plan2.text
    plan_body = plan2.json()
    assert plan_body["already_imported"] == 1
    assert plan_body["vouchers"] == 1

    p2 = _saft_post(client, cid, export2)
    assert p2.status_code == 201, p2.text
    assert p2.json()["posted"] == 1

    # Output VAT on 2700 is still exactly 250.00 (K-1 was NOT double-posted!).
    tb = _trial_balance_map(client, cid, start=date(LAST_YEAR, 1, 1), end=date(LAST_YEAR, 12, 31))
    assert Decimal(tb[OUTPUT_VAT_ACCOUNT]["period_credit"]) == Decimal("250.00")
    assert Decimal(tb[INPUT_VAT_ACCOUNT]["period_debit"]) == Decimal("100.00")


# --- #22a: Stocktake write-downs persist across subsequent counts ------------------


def test_stocktake_preserves_inventory_write_downs_across_counts(client: TestClient) -> None:
    """Written-down inventory (10,000 -> 7,000 and -> 0) stays written down on later counts."""
    year = date.today().year
    session = register(client, "lager-writedown@example.no", full_name="Lager Eier")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, name="Nedskrivning Lager AS")["id"]
    sup = _create_supplier(client, cid)
    prod = _create_product(
        client, cid, name="Vinterjakke", unit_price="500.00", cost_price="100.00"
    )
    wh = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/lagre",
        json={"code": "H", "name": "Hovedlager"},
    ).json()
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lager/innstillinger/{prod['id']}",
            json={"track_stock": True, "valuation_method": "vektet_snitt"},
        ).status_code
        == 200
    )

    po = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/innkjopsordrer",
        json={
            "supplier_id": sup["id"],
            "warehouse_id": wh["id"],
            "order_date": f"{year}-02-01",
            "lines": [
                {
                    "product_id": prod["id"],
                    "description": "Vinterjakke",
                    "ordered_qty": "100.000",
                    "unit_price": "100.00",
                    "tax_code": "1",
                }
            ],
        },
    ).json()
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/innkjopsordrer/{po['id']}/status",
            json={"status": "sendt"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/innkjopsordrer/{po['id']}/mottak",
            json={
                "received_on": f"{year}-02-05",
                "lines": [{"line_id": po["lines"][0]["id"], "receive_qty": "100.000"}],
            },
        ).status_code
        == 201
    )

    def _stocktake(
        ref: str, on: str, override: str | None = None, *, confirm: bool = False
    ) -> dict[str, Any]:
        item: dict[str, Any] = {"product_id": prod["id"], "counted_qty": "100.000"}
        if override is not None:
            item["unit_cost_override"] = override
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lager/varetelling",
            json={
                "warehouse_id": wh["id"],
                "counted_on": on,
                "reference": ref,
                "post_to_ledger": True,
                "confirm_ledger_reconciliation": confirm,
                "items": [item],
            },
        )
        assert res.status_code == 201, res.text
        return dict(res.json())

    # 1. Baseline count: 100 units @ 100 kr -> GL 1460 = 10,000.00 (initial reconciliation).
    _stocktake("Q2", f"{year}-06-30", confirm=True)
    tb1 = _trial_balance_map(client, cid, start=date(year, 1, 1), end=date(year, 12, 31))
    assert tb1["1460"]["closing_balance"] == "10000.00"

    # 2. Write down obsolescence to 70 kr/unit (total 7,000 kr) with qty still 100.
    _stocktake("NEDSKRIV-70", f"{year}-11-30", override="70.00")
    tb2 = _trial_balance_map(client, cid, start=date(year, 1, 1), end=date(year, 12, 31))
    assert tb2["1460"]["closing_balance"] == "7000.00"

    # 3. Subsequent year-end stocktake of 100 units WITHOUT override MUST keep 7,000 kr!
    st3 = _stocktake("YE-COUNT", f"{year}-12-31")
    assert st3["posted_to_ledger"] is False
    tb3 = _trial_balance_map(client, cid, start=date(year, 1, 1), end=date(year, 12, 31))
    assert tb3["1460"]["closing_balance"] == "7000.00"

    overview = client.get(f"/api/v1/companies/{cid}/lager/oversikt")
    assert overview.status_code == 200, overview.text
    assert overview.json()["total_inventory_value_nok"] == "7000.00"

    # 4. Full 100% write-down (unit_cost_override = 0.00) also persists cleanly.
    _stocktake("NEDSKRIV-0", f"{year}-12-31", override="0.00")
    tb4 = _trial_balance_map(client, cid, start=date(year, 1, 1), end=date(year, 12, 31))
    assert tb4["1460"]["closing_balance"] == "0.00"

    st5 = _stocktake("YE-CHECK-ZERO", f"{year}-12-31")
    assert st5["posted_to_ledger"] is False


# --- #22c: Duplicate Z-report guard ------------------------------------------------


def test_z_report_blocks_duplicate_unless_reversed_or_explicitly_allowed(
    client: TestClient,
) -> None:
    """Duplicate Z-report fails with 409; reversal or allow_duplicate=True allows it."""
    company = _oppgjor_company(client, email="zrep-dup@example.no")
    cid = company["id"]
    payload = {
        "settlement_date": "2026-03-10",
        "z_number": "Z-042",
        "sales_lines": [{"tax_code": "3", "gross_amount": "1250.00"}],
        "payment_lines": [{"method": "bankkort", "amount": "1250.00"}],
    }

    first = write(client, "POST", f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor", json=payload)
    assert first.status_code == 201, first.text
    first_voucher_id = first.json()["voucher_id"]

    # Preview warns about existing standing Z-report.
    prev = write(
        client, "POST", f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor/forhandsvis", json=payload
    )
    assert prev.status_code == 200, prev.text
    assert any("Z-042" in w for w in prev.json()["warnings"])
    assert all("\u2014" not in w for w in prev.json()["warnings"])

    # Second booking is blocked with 409 duplicate_settlement.
    second = write(client, "POST", f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor", json=payload)
    assert second.status_code == 409, second.text
    assert second.json()["code"] == "duplicate_settlement"

    # Explicit allow_duplicate=True on the domain call succeeds when genuinely intended.
    async def _book_explicit_duplicate(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        u = await db.scalar(select(User).limit(1))
        assert co is not None and u is not None
        z = ZReportPayload(
            settlement_date=date(2026, 3, 10),
            z_number="Z-042",
            sales_lines=(ZReportSaleLine(tax_code="3", gross_amount=Decimal("1250.00")),),
            payment_lines=(
                ZReportPaymentLine(method=ZReportPaymentMethod.BANKKORT, amount=Decimal("1250.00")),
            ),
            allow_duplicate=True,
        )
        booked = await book_z_report(db, company=co, user=u, payload=z)
        assert booked.voucher_id != first_voucher_id
        # Without allow_duplicate, domain service raises DuplicateSettlementError directly.
        with pytest.raises(DuplicateSettlementError):
            await book_z_report(
                db,
                company=co,
                user=u,
                payload=ZReportPayload(
                    settlement_date=date(2026, 3, 10),
                    z_number="Z-042",
                    sales_lines=(ZReportSaleLine(tax_code="3", gross_amount=Decimal("1250.00")),),
                    payment_lines=(
                        ZReportPaymentLine(
                            method=ZReportPaymentMethod.BANKKORT, amount=Decimal("1250.00")
                        ),
                    ),
                ),
            )

    in_app(client, _book_explicit_duplicate)

    # Without z_number: identical (date, total_debit) is blocked until reversed.
    no_ref = {
        "settlement_date": "2026-03-11",
        "sales_lines": [{"tax_code": "3", "gross_amount": "500.00"}],
        "payment_lines": [{"method": "kontant", "amount": "500.00"}],
    }
    r1 = write(client, "POST", f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor", json=no_ref)
    assert r1.status_code == 201, r1.text
    r2 = write(client, "POST", f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor", json=no_ref)
    assert r2.status_code == 409, r2.text
    assert r2.json()["code"] == "duplicate_settlement"

    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{r1.json()['voucher_id']}/reversal",
        json={"reason": "Feilført beløp på dagsoppgjør"},
    )
    assert rev.status_code == 201, rev.text
    r3 = write(client, "POST", f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor", json=no_ref)
    assert r3.status_code == 201, r3.text


# --- Section 7: Loan duplicate installment guard -----------------------------------


def test_loan_duplicate_installment_blocked_and_allowed_after_reversal(
    client: TestClient,
) -> None:
    """Booking the same loan installment twice fails with 409; succeeds after reversing."""
    company = _laan_company(client, email="laan-dup@example.no")
    cid = company["id"]
    loan = write(client, "POST", f"/api/v1/companies/{cid}/laan", json=_sample_loan_payload())
    assert loan.status_code == 201, loan.text
    loan_id = loan.json()["id"]

    draw = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/utbetaling",
        json={"event_date": "2026-01-15"},
    )
    assert draw.status_code == 201, draw.text

    inst_payload = {
        "event_date": "2026-02-15",
        "principal_amount": "9727.97",
        "interest_amount": "600.00",
        "fee_amount": "50.00",
    }
    first = write(
        client, "POST", f"/api/v1/companies/{cid}/laan/{loan_id}/termin", json=inst_payload
    )
    assert first.status_code == 201, first.text
    first_event_id = first.json()["event"]["id"]

    # Second booking for the same installment date fails with 409 loan_state.
    dup = write(client, "POST", f"/api/v1/companies/{cid}/laan/{loan_id}/termin", json=inst_payload)
    assert dup.status_code == 409, dup.text
    assert dup.json()["code"] == "loan_state"

    # Reversing the first installment allows re-booking 2026-02-15 cleanly.
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/hendelser/{first_event_id}/reverser",
        json={"explanation": "Feil fordeling mellom avdrag og renter på februartermin"},
    )
    assert rev.status_code == 200, rev.text

    rebooked = write(
        client, "POST", f"/api/v1/companies/{cid}/laan/{loan_id}/termin", json=inst_payload
    )
    assert rebooked.status_code == 201, rebooked.text


# --- Section 7: Periodisering duplicate source, re-post reversed & cancel clear ----


def test_periodisering_duplicate_source_repost_reversed_and_cancel_clears_balance(
    client: TestClient,
) -> None:
    """Accruals block duplicate source schedules, allow re-posting reversed items, and clear
    remaining balance on 1700 when cancelled.
    """
    session = register(client, "period-sec7@example.no")
    org_id = session["memberships"][0]["organization_id"]
    co_res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": _valid_orgnr(6),
            "name": "Periodisering Test AS",
            "first_financial_year": 2026,
            "organisation_form": "AS",
            "vat_registered": False,
        },
    )
    assert co_res.status_code == 201, co_res.text
    cid = co_res.json()["id"]

    # Book source voucher on 6800 for 6,000 kr.
    cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": "2026-01-05",
            "gross_amount": "6000.00",
            "description": "Årslisens programvare",
            "payment_method": "bank",
        },
    )
    assert cf.status_code == 201, cf.text
    src_tx_id = cf.json()["id"]
    src_account = cf.json()["account_number"]

    sched_payload = {
        "kind": "forskuddsbetalt_kostnad",
        "description": "Programvarelisens H1",
        "total_amount": "6000.00",
        "result_account_number": src_account,
        "start_month": "2026-01",
        "months": 6,
        "for_omklassifisering": True,
        "source_transaction_id": src_tx_id,
    }
    s1 = write(client, "POST", f"/api/v1/companies/{cid}/periodisering", json=sched_payload)
    assert s1.status_code == 201, s1.text
    sched_id = s1.json()["id"]

    # 1. Duplicate accrual on the same source voucher + result account is blocked (422).
    dup = write(client, "POST", f"/api/v1/companies/{cid}/periodisering", json=sched_payload)
    assert dup.status_code == 422, dup.text
    assert dup.json()["code"] == "invalid_accrual"

    # 2. Post Jan & Feb, reverse Feb, then re-post Feb -> succeeds!
    p_feb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/bokfor",
        json={"up_to_date": "2026-02-28"},
    )
    assert p_feb.status_code == 200, p_feb.text
    feb_inst = next(i for i in p_feb.json()["schedule"]["installments"] if i["installment_no"] == 2)

    rev_feb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/reverser",
        json={
            "explanation": "Tilbakefører februartermin for å kontrollere bokføringsdato.",
            "installment_ids": [feb_inst["id"]],
        },
    )
    assert rev_feb.status_code == 200, rev_feb.text
    assert (
        next(i for i in rev_feb.json()["schedule"]["installments"] if i["id"] == feb_inst["id"])[
            "status"
        ]
        == "reversert"
    )

    repost_feb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/bokfor",
        json={"installment_ids": [feb_inst["id"]]},
    )
    assert repost_feb.status_code == 200, repost_feb.text
    reposted = next(
        i for i in repost_feb.json()["schedule"]["installments"] if i["id"] == feb_inst["id"]
    )
    assert reposted["status"] == "bokfort"
    assert reposted["reversal_voucher_no"] is None

    # Before cancellation: 6,000 deferred on 1700 - 2,000 released = 4,000 on 1700.
    tb_mid = _trial_balance_map(client, cid, start=date(2026, 1, 1), end=date(2026, 12, 31))
    assert tb_mid["1700"]["closing_balance"] == "4000.00"

    # 3. Cancel remaining 4 months -> clearing voucher settles 4,000 off 1700 -> 0.00!
    cancelled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/avbryt",
        json={"reason": "Lisensen ble avsluttet etter februar."},
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "avbrutt"
    assert cancelled.json()["cancelled_count"] == 4

    tb_after = _trial_balance_map(client, cid, start=date(2026, 1, 1), end=date(2026, 12, 31))
    assert Decimal(tb_after.get("1700", {}).get("closing_balance", "0.00")) == Decimal("0.00")

    # Full reversal of the cancelled schedule cleanly reverses the clearing voucher too!
    full_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/reverser",
        json={"explanation": "Tilbakefører hele periodiseringsplanen inkludert restoppgjør."},
    )
    assert full_rev.status_code == 200, full_rev.text
    tb_rev = _trial_balance_map(client, cid, start=date(2026, 1, 1), end=date(2026, 12, 31))
    assert Decimal(tb_rev.get("1700", {}).get("closing_balance", "0.00")) == Decimal("0.00")


# --- Section 7: Klienter overview O(1) SQL queries & batched 2FA policy ------------


def test_klienter_overview_batched_o1_queries_and_2fa_filtering(client: TestClient) -> None:
    """15 client companies run O(1) SQL queries (not 5 queries/company) and enforce 2FA."""
    session = register(client, "klienter-batch@example.no", full_name="Regnskapsfører")
    org_id = session["memberships"][0]["organization_id"]
    user_id = session["user"]["id"]

    def _add_client(idx: int) -> int:
        res = write(
            client,
            "POST",
            "/api/v1/companies",
            json={
                "organization_id": org_id,
                "orgnr": _valid_orgnr(20 + idx),
                "name": f"Klient {idx:02d} AS",
                "first_financial_year": 2026,
                "organisation_form": "AS",
                "vat_registered": True,
            },
        )
        assert res.status_code == 201, res.text
        return int(res.json()["id"])

    first_cid = _add_client(1)

    def _measure_queries() -> tuple[int, list[int]]:
        result: dict[str, Any] = {}

        async def _run(db: AsyncSession) -> None:
            bind = db.get_bind()
            sync_engine = getattr(bind, "sync_engine", bind)
            count = 0

            def _on_exec(*args: Any, **kwargs: Any) -> None:
                nonlocal count
                count += 1

            event.listen(sync_engine, "before_cursor_execute", _on_exec)
            try:
                ov = await klienter_service.overview_for_user(
                    db, user_id=user_id, today=date(2026, 6, 15)
                )
            finally:
                event.remove(sync_engine, "before_cursor_execute", _on_exec)
            result["count"] = count
            result["cids"] = [c.company_id for c in ov.clients]

        in_app(client, _run)
        return int(result["count"]), list(result["cids"])

    q_1, cids_1 = _measure_queries()
    assert cids_1 == [first_cid]

    all_cids = [first_cid] + [_add_client(i) for i in range(2, 16)]
    assert len(all_cids) == 15

    q_15, cids_15 = _measure_queries()
    assert len(cids_15) == 15
    # Must be O(1): same query count as 1 company (never +5*14 = +70 queries!).
    assert q_15 <= q_1 + 2, f"Expected O(1) queries for 15 clients, got {q_15} vs {q_1}"

    # Enable mandatory 2FA on client #1: user lacks 2FA -> client #1 hidden, still O(1) queries.
    async def _require_2fa(db: AsyncSession) -> None:
        db.add(
            CompanySecurityPolicy(
                company_id=first_cid,
                require_2fa_accountants=True,
                require_2fa_all=False,
            )
        )
        await db.flush()

    in_app(client, _require_2fa)
    q_15_2fa, cids_filtered = _measure_queries()
    assert len(cids_filtered) == 14
    assert first_cid not in cids_filtered
    assert q_15_2fa <= q_1 + 5

    # Confirm TOTP for user -> client #1 reappears!
    async def _confirm_totp(db: AsyncSession) -> None:
        u = await db.get(User, user_id)
        assert u is not None
        db.add(
            UserTotp(
                user_id=u.id,
                secret_encrypted=b"test-enc-secret",
                confirmed_at=utc_now(),
            )
        )
        await db.flush()

    in_app(client, _confirm_totp)
    _, cids_restored = _measure_queries()
    assert len(cids_restored) == 15
    assert first_cid in cids_restored
