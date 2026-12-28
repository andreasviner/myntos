"""Regression tests for stocktake 1460 guard & reversal (#3), FX revaluation
correction modes (#6), reversed accrual instalment (#7), late MVA settlement (#32),
filtered voucher closing balance (#32), legacy firmakort settlements (#25), and
loan duplicate-month instalment guard (Part 7).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.firmakort import service as firmakort_service
from myntos.domain.firmakort.models import CardTransaction, CardTxStatus
from myntos.domain.ledger.chart import (
    OUTPUT_VAT_ACCOUNT,
    SETTLEMENT_VOUCHER_TYPE,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.models import Account, Company, Journal, Transaction, TransactionLine
from myntos.domain.mva import settlement as mva_settlement
from myntos.domain.mva.periods import PeriodType, Termin
from tests.conftest import register, write
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_kontoplan import in_app
from tests.test_lager import _create_product
from tests.test_leverandor_fx import _create_party, _setup_company, _stub_norges_bank


def _trial_balance(client: TestClient, cid: int, year: int) -> dict[str, dict[str, str]]:
    res = client.get(
        f"/api/v1/companies/{cid}/regnskap/saldobalanse",
        params={"fra": f"{year}-01-01", "til": f"{year}-12-31"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["totals"]["balanced"] is True
    return {row["account_number"]: row for row in res.json()["rows"]}


# --- #3: Stocktake 1460 reconciliation confirmation + stocktake reversal ----------


def test_stocktake_blocks_unconfirmed_1460_writeoff_and_supports_full_reversal(
    client: TestClient,
) -> None:
    session = register(client, "stocktake-guard@firma.no", full_name="Lager Ansvarlig")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, name="Varelager Guard AS")["id"]
    prod = _create_product(client, cid, name="Skrueeske", unit_price="200.00", cost_price="100.00")
    wh = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/lagre",
        json={"code": "H", "name": "Hovedlager"},
    ).json()

    # Seed 500 000 kr opening balance on account 1460 (stock not yet tracked in lager module).
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/kontoplan?aar={THIS_YEAR}",
            json={"number": "1460", "description": "Varelager", "account_type": "eiendel"},
        ).status_code
        == 201
    )
    ib = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "lines": [
                {"account_number": "1460", "debit": "500000.00", "credit": "0.00"},
                {"account_number": "2050", "debit": "0.00", "credit": "500000.00"},
            ]
        },
    )
    assert ib.status_code == 201, ib.text

    # Counting 10 units @ 100 kr (+1 000 kr variance) with post_to_ledger=True and
    # confirm_ledger_reconciliation=False MUST refuse (would have written off 499 000 kr!).
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh["id"],
            "counted_on": f"{THIS_YEAR}-12-31",
            "reference": "Delvis telling",
            "post_to_ledger": True,
            "items": [{"product_id": prod["id"], "counted_qty": "10.000"}],
        },
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "stocktake_reconciliation_confirmation_required"
    assert "500 000,00 kr" in refused.json()["detail"]
    assert "-499 000,00 kr" in refused.json()["detail"]

    # Neither GL 1460 nor stock movements were mutated by the refused call!
    assert _trial_balance(client, cid, THIS_YEAR)["1460"]["closing_balance"] == "500000.00"
    assert client.get(f"/api/v1/companies/{cid}/lager/bevegelser").json() == []

    # Previewing / counting without ledger posting returns all 4 reconciliation fields.
    # (Use a second product or confirm directly so movements stay clean.)
    confirmed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh["id"],
            "counted_on": f"{THIS_YEAR}-12-31",
            "reference": "Bekreftet telling",
            "post_to_ledger": True,
            "confirm_ledger_reconciliation": True,
            "items": [{"product_id": prod["id"], "counted_qty": "10.000"}],
        },
    )
    assert confirmed.status_code == 201, confirmed.text
    body = confirmed.json()
    assert body["posted_to_ledger"] is True
    assert body["total_variance_value_nok"] == "1000.00"
    assert body["current_1460_balance"] == "500000.00"
    assert body["target_1460_balance"] == "1000.00"
    assert body["ledger_delta"] == "-499000.00"
    assert body["ledger_reconciliation_diff"] == "-500000.00"
    voucher_id = body["voucher_id"]
    assert voucher_id is not None

    # Cashflow register refuses reversing LAGER directly.
    cf_rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal")
    assert cf_rev.status_code == 409
    assert cf_rev.json()["code"] == "cannot_reverse_here"

    # Dedicated stocktake reversal reverses BOTH the 1460/4300 voucher AND the stock movements!
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling/{voucher_id}/reverser",
        json={"reason": "Feil telling, glemte øvrige varer på lageret"},
    )
    assert rev.status_code == 201, rev.text
    rev_body = rev.json()
    assert rev_body["original_voucher_id"] == voucher_id
    assert rev_body["journal_id"] == "LAGER"
    assert len(rev_body["compensating_movement_ids"]) == 1

    # Account 1460 is restored to 500 000.00 kr and live stock qty/value are back to 0!
    assert _trial_balance(client, cid, THIS_YEAR)["1460"]["closing_balance"] == "500000.00"
    ov = client.get(f"/api/v1/companies/{cid}/lager/oversikt").json()
    assert ov["total_inventory_value_nok"] == "0.00"

    # Reversing the same stocktake voucher a second time returns 409 already_reversed.
    rev_again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling/{voucher_id}/reverser",
        json={"reason": "Forsøker å reversere på nytt"},
    )
    assert rev_again.status_code == 409
    assert rev_again.json()["code"] == "already_reversed"


# --- #6: Wrong year-end currency revaluation corrected via mode="rett" ------------


def test_fx_revaluation_rett_mode_allows_same_day_correction_and_nytt_aar_rolls_forward(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_norges_bank(monkeypatch, {"EUR": (date(2025, 12, 30), Decimal("12.0000"))})
    company = _setup_company(client, email="fx-rett@example.no", year=2025)
    cid = company["id"]
    supplier = _create_party(client, cid, party_type="leverandor", name="Berlin Supply GmbH")

    bill = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "EUR-FIX-1",
            "invoice_date": "2025-12-01",
            "due_date": "2026-01-15",
            "currency": "EUR",
            "exchange_rate": "11.00",
            "type_code": "datakostnad",
            "gross_amount": "1000.00",
            "tax_code": "0",
        },
    )
    assert bill.status_code == 201, bill.text

    # 1. Book a WRONG revaluation on 2025-12-31 with rate 13.00 (loss 2 000 kr instead of 1 000 kr).
    wrong = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        json={"as_of_date": "2025-12-31", "rates": {"EUR": "13.00"}},
    )
    assert wrong.status_code == 201, wrong.text
    assert wrong.json()["total_unrealized_loss"] == "2000.00"
    wrong_vid = wrong.json()["voucher_id"]

    # 2. Reverse with mode="rett" -> lands on 2025-12-31 (same year!).
    rev_rett = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering/{wrong_vid}/reverser",
        params={"mode": "rett"},
    )
    assert rev_rett.status_code == 201, rev_rett.text
    assert rev_rett.json()["mode"] == "rett"
    assert rev_rett.json()["reversal_date"] == "2025-12-31"

    # 3. Re-post corrected 2025-12-31 revaluation at 12.00 -> succeeds with exact 1 000 kr loss!
    corrected = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        json={"as_of_date": "2025-12-31", "rates": {"EUR": "12.00"}},
    )
    assert corrected.status_code == 201, corrected.text
    assert corrected.json()["total_unrealized_loss"] == "1000.00"
    corrected_vid = corrected.json()["voucher_id"]

    # 4. Reverse the valid year-end revaluation in default mode="nytt_aar" -> 2026-01-01.
    rev_new_year = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering/{corrected_vid}/reverser",
    )
    assert rev_new_year.status_code == 201, rev_new_year.text
    assert rev_new_year.json()["mode"] == "nytt_aar"
    assert rev_new_year.json()["reversal_date"] == "2026-01-01"

    # 5. Attempting a second reversal explains clearly that it was reversed on 01.01.2026.
    second_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering/{corrected_vid}/reverser",
        params={"mode": "rett"},
    )
    assert second_rev.status_code == 409
    assert "01.01.2026" in second_rev.json()["detail"]

    # 6. Attempting to re-post on 2025-12-31 explains clearly why it still stands on 31.12.2025.
    repost = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        json={"as_of_date": "2025-12-31", "rates": {"EUR": "12.50"}},
    )
    assert repost.status_code == 422
    assert "01.01.2026" in repost.json()["detail"]


# --- #7: Reversed accrual instalment not re-booked on next ordinary run -----------


def test_reversed_accrual_installment_skipped_by_ordinary_due_run_but_explicit_repost_works(
    client: TestClient,
) -> None:
    session = register(client, "accrual-rev@firma.no", full_name="Periodisering Eier")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, name="Periodisering Fix AS")["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Årsforsikring",
            "total_amount": "6000.00",
            "result_account_number": "7500",
            "balance_account_number": "1700",
            "start_month": f"{THIS_YEAR}-01",
            "months": 6,
            "for_omklassifisering": False,
            "bokfor_forfalte": False,
        },
    )
    assert created.status_code == 201, created.text
    schedule_id = created.json()["id"]

    # 1. Book Jan-Mar (installments 1, 2, 3).
    q1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{schedule_id}/bokfor",
        json={"up_to_date": f"{THIS_YEAR}-03-31"},
    )
    assert q1.status_code == 200, q1.text
    assert len(q1.json()["posted_voucher_ids"]) == 3
    installments = {it["installment_no"]: it for it in q1.json()["schedule"]["installments"]}
    feb_id = installments[2]["id"]

    # 2. Reverse February (installment 2) with a reason.
    rev_feb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{schedule_id}/reverser",
        json={
            "explanation": "Februar skulle ikke kostnadsføres i denne planen",
            "installment_ids": [feb_id],
        },
    )
    assert rev_feb.status_code == 200, rev_feb.text
    assert len(rev_feb.json()["reversal_voucher_ids"]) == 1

    # 3. Ordinary "book due by 30 April" run MUST book ONLY April (installment 4), NOT Feb!
    apr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{schedule_id}/bokfor",
        json={"up_to_date": f"{THIS_YEAR}-04-30"},
    )
    assert apr.status_code == 200, apr.text
    assert len(apr.json()["posted_voucher_ids"]) == 1
    after_apr = {it["installment_no"]: it for it in apr.json()["schedule"]["installments"]}
    assert after_apr[2]["status"] == "reversert"
    assert after_apr[4]["status"] == "bokfort"

    # 4. Explicitly selecting Feb by installment_ids DOES allow re-posting Feb.
    repost_feb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{schedule_id}/bokfor",
        json={"installment_ids": [feb_id]},
    )
    assert repost_feb.status_code == 200, repost_feb.text
    assert len(repost_feb.json()["posted_voucher_ids"]) == 1
    after_feb = {it["installment_no"]: it for it in repost_feb.json()["schedule"]["installments"]}
    assert after_feb[2]["status"] == "bokfort"


# --- #32: Late-posted VAT settlement closes own term AND spares next term ---------


@pytest.mark.parametrize(
    "late_desc",
    [
        "MVA-oppgjør 1. termin (postert på forfallsdato)",
        "MVA-oppgjør",  # generic description matched by date window / exact amount
    ],
)
def test_late_posted_vat_settlement_closes_jan_feb_and_does_not_pollute_mar_apr(
    client: TestClient, late_desc: str
) -> None:
    session = register(client, f"mva-late-{hash(late_desc) & 0xFFFF}@firma.no", full_name="MVA")
    org_id = session["memberships"][0]["organization_id"]
    co_res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000004",
            "name": "MVA Late AS",
            "vat_registered": True,
            "first_financial_year": 2025,
        },
    )
    assert co_res.status_code == 201, co_res.text
    cid = co_res.json()["id"]

    # Sale in Jan-Feb (1 000 + 250 MVA) and sale in Mar-Apr (2 000 + 500 MVA).
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow",
            json={
                "type_code": "salg_hoy_sats",
                "occurred_on": "2025-01-15",
                "gross_amount": "1250.00",
                "description": "Januar-salg",
            },
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow",
            json={
                "type_code": "salg_hoy_sats",
                "occurred_on": "2025-03-15",
                "gross_amount": "2500.00",
                "description": "Mars-salg",
            },
        ).status_code
        == 201
    )

    # Unlinked settlement for Jan-Feb posted late on 10 April 2025.
    async def _post_late(db: AsyncSession) -> None:
        journal = await db.scalar(
            select(Journal).where(Journal.company_id == cid, Journal.journal_id == "KONTANT")
        )
        acc_2700 = await db.scalar(
            select(Account).where(
                Account.company_id == cid, Account.account_number == OUTPUT_VAT_ACCOUNT
            )
        )
        acc_2740 = await db.scalar(
            select(Account).where(
                Account.company_id == cid, Account.account_number == VAT_SETTLEMENT_ACCOUNT
            )
        )
        assert journal is not None and acc_2700 is not None and acc_2740 is not None
        tx = Transaction(
            journal_id=journal.id,
            transaction_id="2025-LATE-1",
            financial_year=2025,
            period=4,
            transaction_date=date(2025, 4, 10),
            gl_posting_date=date(2025, 4, 10),
            description=late_desc,
            voucher_type=SETTLEMENT_VOUCHER_TYPE,
            posted_at=utc_now(),
        )
        tx.lines = [
            TransactionLine(
                record_id="1",
                account_id=acc_2700.id,
                description="MVA-oppgjør 2700",
                debit=Decimal("250.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="2",
                account_id=acc_2740.id,
                description="MVA-oppgjør 2740",
                debit=Decimal("0.00"),
                credit=Decimal("250.00"),
            ),
        ]
        db.add(tx)
        await db.flush()

    in_app(client, _post_late)

    out: dict[str, Any] = {}

    async def _verify(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        term1 = Termin(PeriodType.TO_MAANEDER, 2025, 1)
        term2 = Termin(PeriodType.TO_MAANEDER, 2025, 2)
        out["t1_to_settle"] = await mva_settlement.to_settle(db, co, term1)
        out["t1_double_post"] = await mva_settlement.post_settlement(
            db, company=co, termin=term1, created_by_user_id=None
        )
        out["unsettled_before"] = await mva_settlement.unsettled_terms(db, co, 2025)
        out["t2_to_settle"] = await mva_settlement.to_settle(db, co, term2)
        t2_tx = await mva_settlement.post_settlement(
            db, company=co, termin=term2, created_by_user_id=None
        )
        assert t2_tx is not None
        out["t2_2700_debit"] = sum(
            (ln.debit for ln in t2_tx.lines if ln.account.account_number == OUTPUT_VAT_ACCOUNT),
            Decimal("0.00"),
        )
        out["unsettled_after"] = await mva_settlement.unsettled_terms(db, co, 2025)

    in_app(client, _verify)
    # (a) Jan-Feb is closed by its late 10 April settlement and CANNOT be double-posted!
    assert out["t1_to_settle"].output == Decimal("0.00")
    assert out["t1_double_post"] is None
    assert not any("januar" in lbl.lower() for lbl in out["unsettled_before"])
    # (b) Mar-Apr is untouched and settles cleanly for its full 500 kr!
    assert out["t2_to_settle"].output == Decimal("500.00")
    assert out["t2_2700_debit"] == Decimal("500.00")
    assert any("mars" in lbl.lower() for lbl in out["unsettled_before"])
    assert not any("mars" in lbl.lower() for lbl in out["unsettled_after"])


# --- #32: Vouchers closing balance must NOT double-count when filter is active ----


def test_vouchers_closing_balance_stays_true_when_journal_or_search_filter_is_active(
    client: TestClient,
) -> None:
    session = register(client, "voucher-bal@firma.no", full_name="Bilag Eier")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, name="Bilag Saldo AS")["id"]

    # Voucher 1 (MANUELT): +18 750.00 on 1920
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/manuelt-bilag",
            json={
                "occurred_on": f"{THIS_YEAR}-02-01",
                "description": "Innskudd A",
                "explanation": "Første innskudd 18750 kr",
                "lines": [
                    {"account_number": "1920", "debit": "18750.00"},
                    {"account_number": "2050", "credit": "18750.00"},
                ],
            },
        ).status_code
        == 201
    )
    # Voucher 2 (KONTANT): -18 750.00 on 1920
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow",
            json={
                "type_code": "kontorrekvisita",
                "occurred_on": f"{THIS_YEAR}-02-10",
                "gross_amount": "18750.00",
                "tax_code": "0",
                "description": "Utbetaling B",
            },
        ).status_code
        == 201
    )
    # Voucher 3 (MANUELT): +18 750.00 on 1920 -> true closing balance is 18 750.00!
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/manuelt-bilag",
            json={
                "occurred_on": f"{THIS_YEAR}-02-20",
                "description": "Innskudd C",
                "explanation": "Andre innskudd 18750 kr",
                "lines": [
                    {"account_number": "1920", "debit": "18750.00"},
                    {"account_number": "2050", "credit": "18750.00"},
                ],
            },
        ).status_code
        == 201
    )

    # Filter to MANUELT only (hiding the -18 750 KONTANT voucher): closing_balance MUST
    # remain 18 750.00 (never 37 500.00!), and Voucher 3's running balance is 18 750.00!
    filtered = client.get(
        f"/api/v1/companies/{cid}/bilag",
        params={"aar": THIS_YEAR, "konto": "1920", "journal": "MANUELT"},
    )
    assert filtered.status_code == 200, filtered.text
    body = filtered.json()
    assert body["total_count"] == 2
    assert body["opening_balance"] == "0.00"
    assert body["closing_balance"] == "18750.00"
    assert [v["balance"] for v in body["vouchers"]] == ["18750.00", "18750.00"]

    # Search filter matching only "Innskudd" also preserves true 18 750.00 closing balance!
    searched = client.get(
        f"/api/v1/companies/{cid}/bilag",
        params={"aar": THIS_YEAR, "konto": "1920", "sok": "Innskudd"},
    )
    assert searched.status_code == 200, searched.text
    assert searched.json()["closing_balance"] == "18750.00"


# --- Part 7 (#25): Legacy untagged KORT settlements can be reversed ---------------


def test_legacy_untagged_kort_settlement_can_be_reversed_while_card_tx_blocked(
    client: TestClient,
) -> None:
    session = register(client, "kort-legacy@firma.no", full_name="Kort Eier")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, name="Kort Legacy AS")["id"]

    ids: dict[str, int] = {}

    async def _seed_kort_vouchers(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        card = await firmakort_service.create_card(
            db,
            company=co,
            card_name="Eurocard",
            last_four="1234",
            holder_name="Kari Kort",
        )
        # 1. Book a regular corporate card transaction (linked to CardTransaction).
        imported = CardTransaction(
            company_id=co.id,
            card_id=card.id,
            tx_date=date(THIS_YEAR, 3, 5),
            merchant="Rema 1000",
            description="Kaffe til kontoret",
            amount=Decimal("250.00"),
            currency="NOK",
            dedup_hash="legacy-test-hash-001",
            status=CardTxStatus.UAVSTEMT.value,
        )
        db.add(imported)
        await db.flush()
        booked = await firmakort_service.book_transaction(
            db,
            company=co,
            tx_id=imported.id,
            expense_account="6800",
            tax_code="0",
        )
        ids["card_tx_voucher_id"] = booked.voucher_id

        # 2. Seed a legacy untagged card settlement directly in journal KORT (voucher_type=None,
        #    not linked to any CardTransaction row).
        kort_j = await db.scalar(
            select(Journal).where(Journal.company_id == cid, Journal.journal_id == "KORT")
        )
        acc_2385 = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "2385")
        )
        acc_1920 = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "1920")
        )
        assert kort_j is not None and acc_2385 is not None and acc_1920 is not None
        legacy = Transaction(
            journal_id=kort_j.id,
            transaction_id=f"{THIS_YEAR}-KORT-OLD",
            financial_year=THIS_YEAR,
            period=3,
            transaction_date=date(THIS_YEAR, 3, 25),
            gl_posting_date=date(THIS_YEAR, 3, 25),
            description="Gammelt kortoppgjør uten voucher_type",
            voucher_type=None,
            posted_at=utc_now(),
        )
        legacy.lines = [
            TransactionLine(
                record_id="1",
                account_id=acc_2385.id,
                description="Kortoppgjør",
                debit=Decimal("250.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="2",
                account_id=acc_1920.id,
                description="Bankbetaling kort",
                debit=Decimal("0.00"),
                credit=Decimal("250.00"),
            ),
        ]
        db.add(legacy)
        await db.flush()
        ids["legacy_settlement_id"] = legacy.id

    in_app(client, _seed_kort_vouchers)

    # Individual card purchase is still protected and directs user to Firmakort.
    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{ids['card_tx_voucher_id']}/reversal",
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "cannot_reverse_here"

    # Legacy untagged KORT settlement reverses cleanly!
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{ids['legacy_settlement_id']}/reversal",
    )
    assert rev.status_code == 201, rev.text
    assert rev.json()["is_reversal"] is True


# --- Part 7: Loans duplicate instalment guard by month ----------------------------


def test_loan_blocks_duplicate_termin_in_same_month_across_different_dates(
    client: TestClient,
) -> None:
    session = register(client, "loan-dup-month@firma.no", full_name="Lån Eier")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, name="Lån Termin AS")["id"]

    loan = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan",
        json={
            "name": "Driftslån",
            "lender_name": "DNB",
            "loan_type": "banklan",
            "principal_amount": "120000.00",
            "annual_interest_rate": "6.0000",
            "term_months": 12,
            "repayment_type": "serie",
            "start_date": f"{THIS_YEAR}-01-15",
            "first_payment_date": f"{THIS_YEAR}-02-15",
            "monthly_fee": "50.00",
        },
    )
    assert loan.status_code == 201, loan.text
    loan_id = loan.json()["id"]

    # Book March instalment on 2026-03-15.
    t1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/termin",
        json={
            "event_date": f"{THIS_YEAR}-03-15",
            "event_type": "termin",
            "principal_amount": "10000.00",
            "interest_amount": "600.00",
            "fee_amount": "50.00",
        },
    )
    assert t1.status_code == 201, t1.text
    t1_event_id = t1.json()["event"]["id"]

    # Booking another ordinary termin in the SAME month on a different day (16 March) is refused!
    dup_month = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/termin",
        json={
            "event_date": f"{THIS_YEAR}-03-16",
            "event_type": "termin",
            "principal_amount": "10000.00",
            "interest_amount": "600.00",
            "fee_amount": "50.00",
        },
    )
    assert dup_month.status_code == 409, dup_month.text
    assert dup_month.json()["code"] == "loan_state"

    # Extra repayment in the same month IS allowed.
    extra = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/termin",
        json={
            "event_date": f"{THIS_YEAR}-03-18",
            "event_type": "ekstra_avdrag",
            "principal_amount": "5000.00",
            "interest_amount": "0.00",
            "fee_amount": "0.00",
        },
    )
    assert extra.status_code == 201, extra.text

    # Explicit allow_duplicate=True overrides the monthly guard when intentional.
    override = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/termin",
        json={
            "event_date": f"{THIS_YEAR}-03-20",
            "event_type": "termin",
            "principal_amount": "5000.00",
            "interest_amount": "100.00",
            "fee_amount": "0.00",
            "allow_duplicate": True,
        },
    )
    assert override.status_code == 201, override.text

    # Reversing both March termins allows re-booking March normally without allow_duplicate.
    for ev_id in (t1_event_id, override.json()["event"]["id"]):
        rev = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/laan/{loan_id}/hendelser/{ev_id}/reverser",
            json={"explanation": "Reverserer feilførte marsterminer"},
        )
        assert rev.status_code == 200, rev.text

    rebook = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{loan_id}/termin",
        json={
            "event_date": f"{THIS_YEAR}-03-16",
            "event_type": "termin",
            "principal_amount": "10000.00",
            "interest_amount": "600.00",
            "fee_amount": "50.00",
        },
    )
    assert rebook.status_code == 201, rebook.text
