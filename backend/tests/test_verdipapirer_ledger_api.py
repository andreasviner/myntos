"""End-to-end API tests for the ledger-backed Verdipapirer & 1960 brokerage module.

Covers:
- Inter-account bank <-> brokerage (`1920 <-> 1960`) transfers with optional fee (`7770`)
  and audit-trail reversal.
- Purchase (`kjop`) with brokerage fee (kurtasje) capitalised into acquisition cost.
- Partial and full sales (`salg`) using both FIFO (skatteloven § 10-36) and weighted
  average (`snitt`), automatic gain (`8074`) and loss (`8174`) posting, and `disposed_on`.
- Received dividends (`utbytte`) with and without foreign withholding tax (`8179`).
- Year-end valuation adjustments (`verdiendring`) on `1350` (`8115`/`8080`, historical
  cost ceiling enforced) and `1810` (`8100`/`8080`, fair value above cost allowed).
- Audit-trail reversal rules: purchase reversal refused while dependent sale is live,
  delete-security refused once posted vouchers exist (`409 security_state`), and
  `/cashflow/{id}/reverser` refused on `VERD` vouchers.
- Live GL balances (`1960`, `1920`), GL-vs-register reconciliation (`avstemt` / `avvik`),
  and multi-year `skattemelding` fritaksmetoden isolation (2025 vs 2026).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from tests.conftest import register, write

ORGNR = "910000004"
DRIFT = "15062033158"
THIS_YEAR = utc_now().year
PREV_YEAR = THIS_YEAR - 1


def _make_as_company(client: TestClient, *, first_year: int = PREV_YEAR) -> dict[str, Any]:
    session = register(client)
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": ORGNR,
            "name": "Nordmann Invest AS",
            "organisation_form": "AS",
            "first_financial_year": first_year,
            "bank_account": DRIFT,
        },
    )
    assert created.status_code == 201, created.text
    return cast(dict[str, Any], created.json())


def _add_nordnet(client: TestClient, company_id: int) -> str:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={
            "account": "Nordnet-11223344",
            "label": "Nordnet AF-konto",
            "account_kind": "aksjemegler",
            "currency": "NOK",
        },
    )
    assert res.status_code == 201, res.text
    broker = next(a for a in res.json()["bank_accounts"] if a["account_kind"] == "aksjemegler")
    return str(broker["ledger_account_number"])


def test_nordnet_transfer_fifo_buy_sell_dividend_reconciliation_and_reversals(
    client: TestClient,
) -> None:
    """Full 1960 Nordnet flow: transfer, buys, FIFO sale, dividend, reconciliation, reversals."""
    company = _make_as_company(client)
    cid = company["id"]
    broker_gl = _add_nordnet(client, cid)
    assert broker_gl == "1960"

    # 1. Transfer 100 000 kr from 1920 -> 1960 with 25 kr fee (7770).
    tr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/overforing",
        json={
            "occurred_on": f"{THIS_YEAR}-01-10",
            "from_account": "1920",
            "to_account": "1960",
            "amount": "100000.00",
            "fee_amount": "25.00",
            "description": "Innskudd Nordnet",
        },
    )
    assert tr.status_code == 201, tr.text
    tr_voucher_id = tr.json()["voucher_id"]
    assert tr.json()["journal"] == "VERD"

    # Cannot reverse a VERD voucher via /cashflow/{id}/reverser.
    bad_cf_rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{tr_voucher_id}/reverser")
    assert bad_cf_rev.status_code in (404, 409, 422)

    # 2. Register Equinor ASA (opening 0) linked to 1960.
    sec_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "Equinor ASA",
            "isin": "NO0010096985",
            "account_code": "1350",
            "broker_account_number": "1960",
            "fritaksmetoden_eligible": True,
        },
    )
    assert sec_res.status_code == 201, sec_res.text
    sec_id = sec_res.json()["id"]

    # 3. Tranche 1 buy: 100 shares for 20 000 + 50 kurtasje = 20 050 kr (200.50/share).
    buy1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{sec_id}/kjop",
        json={
            "event_date": f"{THIS_YEAR}-01-15",
            "quantity": "100",
            "gross_amount": "20000.00",
            "fee_amount": "50.00",
        },
    )
    assert buy1.status_code == 201, buy1.text
    buy1_id = buy1.json()["event"]["id"]
    assert Decimal(buy1.json()["security"]["quantity"]) == Decimal("100")
    assert Decimal(buy1.json()["security"]["acquisition_cost"]) == Decimal("20050.00")

    # 4. Tranche 2 buy: 100 shares for 30 000 + 50 kurtasje = 30 050 kr (300.50/share).
    buy2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{sec_id}/kjop",
        json={
            "event_date": f"{THIS_YEAR}-02-01",
            "quantity": "100",
            "gross_amount": "30000.00",
            "fee_amount": "50.00",
        },
    )
    assert buy2.status_code == 201, buy2.text
    assert Decimal(buy2.json()["security"]["quantity"]) == Decimal("200")
    assert Decimal(buy2.json()["security"]["acquisition_cost"]) == Decimal("50100.00")

    # Cannot delete a security once it has posted VERD vouchers.
    bad_del = write(client, "DELETE", f"/api/v1/companies/{cid}/verdipapirer/{sec_id}")
    assert bad_del.status_code == 409
    assert bad_del.json()["code"] == "security_state"

    # 5. Partial FIFO sale: sell 120 shares for 36 000 - 40 kurtasje = 35 960 net.
    # FIFO cost: 100 * 200.50 (20 050) + 20 * 300.50 (6 010) = 26 060.00.
    # Gain: 35 960.00 - 26 060.00 = 9 900.00. Remaining: 80 shares, cost 24 040.00.
    sale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{sec_id}/salg",
        json={
            "event_date": f"{THIS_YEAR}-04-10",
            "quantity": "120",
            "gross_amount": "36000.00",
            "fee_amount": "40.00",
            "cost_method": "fifo",
        },
    )
    assert sale.status_code == 201, sale.text
    sale_id = sale.json()["event"]["id"]
    assert Decimal(sale.json()["event"]["cost_basis_delta"]) == Decimal("-26060.00")
    assert Decimal(sale.json()["event"]["realized_gain_loss"]) == Decimal("9900.00")
    assert Decimal(sale.json()["security"]["quantity"]) == Decimal("80")
    assert Decimal(sale.json()["security"]["acquisition_cost"]) == Decimal("24040.00")
    assert sale.json()["security"]["disposed_on"] is None

    # 6. Dividend: 4 000 kr gross with 600 kr foreign withholding tax -> 3 400 kr net to 1960.
    div = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{sec_id}/utbytte",
        json={
            "event_date": f"{THIS_YEAR}-05-20",
            "gross_amount": "4000.00",
            "withholding_tax": "600.00",
        },
    )
    assert div.status_code == 201, div.text
    assert Decimal(div.json()["security"]["dividends_received"]) == Decimal("4000.00")

    # 7. Check overview: 1960 balance = 100 000 - 20 050 - 30 050 + 35 960 + 3 400 = 89 260.00.
    # And 1350 reconciliation MUST be exact (`avstemt`, diff 0.00, 24 040.00 == 24 040.00).
    ov = client.get(f"/api/v1/companies/{cid}/verdipapirer/oversikt", params={"aar": THIS_YEAR})
    assert ov.status_code == 200, ov.text
    ov_data = ov.json()
    nordnet_bal = next(
        b for b in ov_data["broker_accounts"] if b["ledger_account_number"] == "1960"
    )
    assert Decimal(nordnet_bal["gl_balance"]) == Decimal("89260.00")
    recon_1350 = next(r for r in ov_data["gl_reconciliation"] if r["account_number"] == "1350")
    assert recon_1350["status"] == "avstemt"
    assert Decimal(recon_1350["register_book_value"]) == Decimal("24040.00")
    assert Decimal(recon_1350["gl_balance"]) == Decimal("24040.00")
    assert Decimal(recon_1350["difference"]) == Decimal("0.00")

    # 8. Cannot reverse buy1 while sale depends on those shares (`409 security_state`).
    blocked_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/hendelser/{buy1_id}/reverser",
        json={"explanation": "Forsøker å reversere kjøpet før salget er reversert"},
    )
    assert blocked_rev.status_code == 409
    assert blocked_rev.json()["code"] == "security_state"

    # 9. Reverse the sale -> quantity returns to 200, cost basis 50 100.00, gain 0.00.
    rev_sale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/hendelser/{sale_id}/reverser",
        json={"explanation": "Salget ble bokført på feil verdipapir, reverseres"},
    )
    assert rev_sale.status_code == 201, rev_sale.text
    assert rev_sale.json()["event"]["reversed"] is True
    assert Decimal(rev_sale.json()["security"]["quantity"]) == Decimal("200")
    assert Decimal(rev_sale.json()["security"]["acquisition_cost"]) == Decimal("50100.00")
    assert Decimal(rev_sale.json()["security"]["realized_gain_loss"]) == Decimal("0.00")

    # 10. Now reversing buy1 succeeds -> quantity 100, cost basis 30 050.00!
    rev_buy1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/hendelser/{buy1_id}/reverser",
        json={"explanation": "Kjøp 1 hadde feil dato og føres inn på nytt"},
    )
    assert rev_buy1.status_code == 201, rev_buy1.text
    assert Decimal(rev_buy1.json()["security"]["quantity"]) == Decimal("100")
    assert Decimal(rev_buy1.json()["security"]["acquisition_cost"]) == Decimal("30050.00")

    # 11. Reverse the initial 1920 -> 1960 transfer -> 1960 drops by 100 000.00.
    rev_tr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/overforinger/{tr_voucher_id}/reverser",
        json={"explanation": "Overføring ble registrert to ganger, reverseres"},
    )
    assert rev_tr.status_code == 201, rev_tr.text

    ov_after = client.get(
        f"/api/v1/companies/{cid}/verdipapirer/oversikt", params={"aar": THIS_YEAR}
    )
    assert ov_after.status_code == 200
    assert ov_after.json()["recent_transfers"][0]["reversed"] is True
    recon_after = next(
        r for r in ov_after.json()["gl_reconciliation"] if r["account_number"] == "1350"
    )
    assert recon_after["status"] == "avstemt"
    assert Decimal(recon_after["gl_balance"]) == Decimal("30050.00")


def test_average_cost_full_sale_loss_and_valuation_cost_ceiling(client: TestClient) -> None:
    """Verify snitt full sale at a loss + 1350 historical-cost ceiling vs 1810 fair value."""
    company = _make_as_company(client)
    cid = company["id"]

    # 1350 long-term share: cost ceiling applies (regnskapsloven § 5-3).
    fixed_sec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "Langsiktig Holding AS",
            "account_code": "1350",
        },
    ).json()
    fid = fixed_sec["id"]
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{fid}/kjop",
            json={"event_date": f"{THIS_YEAR}-03-01", "quantity": "10", "gross_amount": "10000.00"},
        ).status_code
        == 201
    )

    # Write-up above historical cost (12 000 > 10 000) is refused for 1350.
    bad_up = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{fid}/verdiendring",
        json={"event_date": f"{THIS_YEAR}-12-31", "new_book_value": "12000.00"},
    )
    assert bad_up.status_code == 422
    assert bad_up.json()["code"] == "invalid_owned_security"

    # Write-down to 7 500 (-2 500 to 8115), then recovery up to 9 000 (+1 500 to 8080).
    down = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{fid}/verdiendring",
        json={"event_date": f"{THIS_YEAR}-12-31", "new_book_value": "7500.00"},
    )
    assert down.status_code == 201, down.text
    assert Decimal(down.json()["security"]["book_value"]) == Decimal("7500.00")
    assert Decimal(down.json()["security"]["acquisition_cost"]) == Decimal("10000.00")
    assert Decimal(down.json()["security"]["book_value_adjustment"]) == Decimal("-2500.00")

    up = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{fid}/verdiendring",
        json={"event_date": f"{THIS_YEAR}-12-31", "new_book_value": "9000.00"},
    )
    assert up.status_code == 201, up.text
    assert Decimal(up.json()["security"]["book_value"]) == Decimal("9000.00")
    assert Decimal(up.json()["security"]["book_value_adjustment"]) == Decimal("-1000.00")

    # 1810 market-based current share: fair value above cost is permitted (regnskapsloven § 5-8).
    mkt_sec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksjefond",
            "name": "KLP AksjeGlobal Indeks",
            "account_code": "1810",
        },
    ).json()
    mid = mkt_sec["id"]
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{mid}/kjop",
            json={"event_date": f"{THIS_YEAR}-02-01", "quantity": "50", "gross_amount": "5000.00"},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{mid}/kjop",
            json={"event_date": f"{THIS_YEAR}-03-01", "quantity": "50", "gross_amount": "7000.00"},
        ).status_code
        == 201
    )
    fv_up = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{mid}/verdiendring",
        json={"event_date": f"{THIS_YEAR}-06-30", "new_book_value": "14000.00"},
    )
    assert fv_up.status_code == 201, fv_up.text
    assert Decimal(fv_up.json()["security"]["book_value"]) == Decimal("14000.00")

    # Weighted-average partial sale of 50 units for 5 000 -> avg cost 6 000 -> loss -1 000.
    snitt_sale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{mid}/salg",
        json={
            "event_date": f"{THIS_YEAR}-07-15",
            "quantity": "50",
            "gross_amount": "5000.00",
            "cost_method": "snitt",
        },
    )
    assert snitt_sale.status_code == 201, snitt_sale.text
    assert Decimal(snitt_sale.json()["event"]["cost_basis_delta"]) == Decimal("-6000.00")
    assert Decimal(snitt_sale.json()["event"]["realized_gain_loss"]) == Decimal("-1000.00")

    # Full disposal of remaining 50 units sets disposed_on and zeroes cost basis.
    final_sale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{mid}/salg",
        json={
            "event_date": f"{THIS_YEAR}-08-20",
            "quantity": "50",
            "gross_amount": "5500.00",
            "cost_method": "snitt",
        },
    )
    assert final_sale.status_code == 201, final_sale.text
    assert Decimal(final_sale.json()["security"]["quantity"]) == Decimal("0")
    assert Decimal(final_sale.json()["security"]["acquisition_cost"]) == Decimal("0.00")
    assert final_sale.json()["security"]["disposed_on"] == f"{THIS_YEAR}-08-20"


def test_multi_year_fritaksmetoden_isolates_posted_events_by_tax_year(client: TestClient) -> None:
    """Dividends and gains posted in consecutive supported tax years stay isolated per year."""
    from myntos.skattemelding import service as skattemelding_service

    year_prev, year_curr = sorted(skattemelding_service.supported_years())[-2:]
    company = _make_as_company(client, first_year=year_prev)
    cid = company["id"]

    sec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "Orkla ASA",
            "account_code": "1350",
            "fritaksmetoden_eligible": True,
        },
    ).json()
    sid = sec["id"]

    # Buy in year_prev, receive 10 000 kr dividend in year_prev, 20 000 kr dividend in year_curr.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{sid}/kjop",
            json={"event_date": f"{year_prev}-01-20", "quantity": "100", "gross_amount": "8000.00"},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{sid}/utbytte",
            json={"event_date": f"{year_prev}-05-10", "gross_amount": "10000.00"},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{sid}/utbytte",
            json={"event_date": f"{year_curr}-05-10", "gross_amount": "20000.00"},
        ).status_code
        == 201
    )

    ov_prev = client.get(
        f"/api/v1/companies/{cid}/verdipapirer/oversikt", params={"aar": year_prev}
    ).json()
    ov_this = client.get(
        f"/api/v1/companies/{cid}/verdipapirer/oversikt", params={"aar": year_curr}
    ).json()
    assert Decimal(ov_prev["year_fritaksmetoden"]["exempt_dividends"]) == Decimal("10000.00")
    assert Decimal(ov_prev["year_fritaksmetoden"]["taxable_three_percent"]) == Decimal("300.00")
    assert Decimal(ov_this["year_fritaksmetoden"]["exempt_dividends"]) == Decimal("20000.00")
    assert Decimal(ov_this["year_fritaksmetoden"]["taxable_three_percent"]) == Decimal("600.00")

    # Verify skattemelding endpoint picks up the exact same year-isolated permanent differences.
    sm_prev = client.get(f"/api/v1/companies/{cid}/skattemelding", params={"aar": year_prev})
    sm_this = client.get(f"/api/v1/companies/{cid}/skattemelding", params={"aar": year_curr})
    assert sm_prev.status_code == 200, sm_prev.text
    assert sm_this.status_code == 200, sm_this.text
    assert Decimal(sm_prev.json()["fritaksmetoden"]["exempt_dividends"]) == Decimal("10000.00")
    assert Decimal(sm_this.json()["fritaksmetoden"]["exempt_dividends"]) == Decimal("20000.00")
