"""Regression tests for Inventory (#19), Travel Payout (#26), and SAF-T Reader (#47)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from myntos.core.config import get_settings
from myntos.saft import reader
from myntos.saft.errors import InvalidSaftFileError
from tests.conftest import register, write
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_lager import _create_product, _create_supplier
from tests.test_saft_import import saft_file

YEAR = date.today().year
NS = "urn:StandardAuditFile-Taxation-Financial:NO"


def _trial_balance_by_account(client: TestClient, cid: int, year: int) -> dict[str, dict[str, str]]:
    res = client.get(
        f"/api/v1/companies/{cid}/regnskap/saldobalanse",
        params={"fra": f"{year}-01-01", "til": f"{year}-12-31"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["totals"]["balanced"] is True
    return {row["account_number"]: row for row in body["rows"]}


# --- Bug #19: Stocktaking reconciles GL 1460 to true counted inventory value --------


def test_stocktake_reconciles_ledger_1460_after_goods_receipt_and_shrinkage(
    client: TestClient,
) -> None:
    session = register(client, "lager_fix19@firma.no", full_name="Lager Eier")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, name="Varelager AS")["id"]
    sup = _create_supplier(client, cid)
    prod = _create_product(client, cid, name="Kaffekvern", unit_price="200.00", cost_price="100.00")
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
            "order_date": f"{YEAR}-02-01",
            "lines": [
                {
                    "product_id": prod["id"],
                    "description": "Kaffekvern",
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
    rec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/innkjopsordrer/{po['id']}/mottak",
        json={
            "received_on": f"{YEAR}-02-05",
            "lines": [{"line_id": po["lines"][0]["id"], "receive_qty": "100.000"}],
        },
    )
    assert rec.status_code == 201, rec.text

    # Before stocktaking, goods receipt lives in lager module (10 000 kr) while GL 1460 is 0.
    tb_before = _trial_balance_by_account(client, cid, YEAR)
    assert "1460" not in tb_before

    # 1. Counting 100 units with post_to_ledger=True must bring GL 1460 to +10 000.00
    #    (Dr 1460 / Cr 4300) once explicitly confirmed (since ledger_delta +10 000 != variance 0).
    st_100_unconfirmed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh["id"],
            "counted_on": f"{YEAR}-12-31",
            "reference": "count_100",
            "post_to_ledger": True,
            "items": [{"product_id": prod["id"], "counted_qty": "100.000"}],
        },
    )
    assert st_100_unconfirmed.status_code == 409, st_100_unconfirmed.text
    assert st_100_unconfirmed.json()["code"] == "stocktake_reconciliation_confirmation_required"

    st_100 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh["id"],
            "counted_on": f"{YEAR}-12-31",
            "reference": "count_100",
            "post_to_ledger": True,
            "confirm_ledger_reconciliation": True,
            "items": [{"product_id": prod["id"], "counted_qty": "100.000"}],
        },
    )
    assert st_100.status_code == 201, st_100.text
    assert st_100.json()["posted_to_ledger"] is True
    assert st_100.json()["voucher_id"] is not None
    tb_100 = _trial_balance_by_account(client, cid, YEAR)
    assert tb_100["1460"]["closing_balance"] == "10000.00"
    assert tb_100["4300"]["closing_balance"] == "-10000.00"

    # 2. Counting 90 units posts Dr 4300 1000 / Cr 1460 1000 -> GL 1460 == +9 000.00
    #    (matching lager module's stock value, never -1 000.00!).
    st_90 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh["id"],
            "counted_on": f"{YEAR}-12-31",
            "reference": "count_90",
            "post_to_ledger": True,
            "items": [{"product_id": prod["id"], "counted_qty": "90.000"}],
        },
    )
    assert st_90.status_code == 201, st_90.text
    assert st_90.json()["posted_to_ledger"] is True
    assert st_90.json()["total_variance_value_nok"] == "-1000.00"
    tb_90 = _trial_balance_by_account(client, cid, YEAR)
    ov = client.get(f"/api/v1/companies/{cid}/lager/oversikt").json()
    assert ov["total_inventory_value_nok"] == "9000.00"
    assert tb_90["1460"]["closing_balance"] == "9000.00"
    assert tb_90["4300"]["closing_balance"] == "-9000.00"

    # 3. Repeating the exact same 90-unit count is idempotent (no zero-kroner voucher).
    st_repeat = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh["id"],
            "counted_on": f"{YEAR}-12-31",
            "reference": "count_90_again",
            "post_to_ledger": True,
            "items": [{"product_id": prod["id"], "counted_qty": "90.000"}],
        },
    )
    assert st_repeat.status_code == 201, st_repeat.text
    assert st_repeat.json()["posted_to_ledger"] is False
    assert st_repeat.json()["voucher_id"] is None

    # 4. Write-down via unit_cost_override (90 @ 80 kr = 7 200 kr) reduces 1460 by 1 800 kr.
    st_writedown = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh["id"],
            "counted_on": f"{YEAR}-12-31",
            "reference": "nedskrivning",
            "post_to_ledger": True,
            "items": [
                {
                    "product_id": prod["id"],
                    "counted_qty": "90.000",
                    "unit_cost_override": "80.00",
                }
            ],
        },
    )
    assert st_writedown.status_code == 201, st_writedown.text
    assert st_writedown.json()["posted_to_ledger"] is True
    tb_wd = _trial_balance_by_account(client, cid, YEAR)
    assert tb_wd["1460"]["closing_balance"] == "7200.00"


def test_stocktake_reconciles_against_existing_opening_1460_balance(
    client: TestClient,
) -> None:
    """When 1460 already carries an IB balance (e.g. 12 000 kr), stocktaking posts the net delta."""
    session = register(client, "lager_ib@firma.no", full_name="Lager IB")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, name="Lager IB AS")["id"]
    prod = _create_product(client, cid, name="Stålplate", unit_price="300.00", cost_price="100.00")
    wh = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/lagre",
        json={"code": "H", "name": "Hoved"},
    ).json()

    # Seed 1460 opening balance of 12 000.00 kr (against 2050 equity).
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/kontoplan?aar={YEAR}",
            json={
                "number": "1460",
                "description": "Varelager",
                "account_type": "eiendel",
            },
        ).status_code
        == 201
    )
    ib = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "lines": [
                {"account_number": "1460", "debit": "12000.00", "credit": "0.00"},
                {"account_number": "2050", "debit": "0.00", "credit": "12000.00"},
            ]
        },
    )
    assert ib.status_code == 201, ib.text

    # Physical count at year-end finds 90 units @ 100 kr = 9 000 kr -> net change -3 000 kr
    # (differs from module variance +9 000 kr, so explicit reconciliation confirmation is required).
    st_unconfirmed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh["id"],
            "counted_on": f"{YEAR}-12-31",
            "reference": "Årstelling",
            "post_to_ledger": True,
            "items": [{"product_id": prod["id"], "counted_qty": "90.000"}],
        },
    )
    assert st_unconfirmed.status_code == 409, st_unconfirmed.text
    assert st_unconfirmed.json()["code"] == "stocktake_reconciliation_confirmation_required"

    st = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh["id"],
            "counted_on": f"{YEAR}-12-31",
            "reference": "Årstelling",
            "post_to_ledger": True,
            "confirm_ledger_reconciliation": True,
            "items": [{"product_id": prod["id"], "counted_qty": "90.000"}],
        },
    )
    assert st.status_code == 201, st.text
    tb = _trial_balance_by_account(client, cid, YEAR)
    assert tb["1460"]["closing_balance"] == "9000.00"
    assert tb["4300"]["period_debit"] == "3000.00"


# --- Bug #26: Taxable travel allowance cannot bypass payroll via direct payout ------


@pytest.fixture
def _pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def test_taxable_travel_claim_refuses_direct_payout_and_settles_via_payroll(
    client: TestClient, _pii_key: str
) -> None:
    del _pii_key
    session = register(client, "reise_fix26@firma.no", full_name="Reise Leder")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, orgnr="910000012", name="Reise Lønn AS")["id"]

    # Configure payroll with one employee so we verify the lawful payroll route works.
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            json={
                "underenhet_orgnr": "910000047",
                "aga_zone": "1",
                "aga_beregningsregel": "generelleNaeringer",
                "default_feriepenger_rate": "0.1200",
                "otp_rate": "0.0200",
                "default_payday_day": 25,
            },
        ).status_code
        == 200
    )
    emp_id = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Per Ansatt", "fnr": "26829398612", "employee_number": "1"},
    ).json()["id"]
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/skattekort",
            json={"skattekort_type": "prosentkort", "year": THIS_YEAR, "prosent": "30.00"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
            json={
                "start_date": f"{THIS_YEAR}-01-01",
                "monthly_salary": "40000.00",
                "occupation_code": "1120105",
            },
        ).status_code
        == 201
    )

    # Create a Statens sats mileage claim: 100 km -> 350 tax-free + 180 taxable excess.
    claim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "employee_id": emp_id,
            "claimant_name": "Per Ansatt",
            "title": "Kjøring statens sats",
            "rate_scheme": "statens_sats",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": f"{THIS_YEAR}-04-10",
                    "from_place": "Oslo",
                    "to_place": "Moss",
                    "km": "100",
                }
            ],
        },
    ).json()
    claim_id = claim["id"]
    assert Decimal(claim["taxable_amount"]) > Decimal("0.00")

    # Approve and book to 7100/2910 (accrual is legal before payroll settlement).
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn").status_code
        == 200
    )

    # Direct payout is refused both before and after booking!
    refused_pre = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/utbetal",
        json={"paid_on": f"{THIS_YEAR}-04-15"},
    )
    assert refused_pre.status_code == 409
    assert refused_pre.json()["code"] == "claim_not_payable"
    assert "lønnskjøring" in refused_pre.json()["detail"].lower()

    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor",
            json={"posting_date": f"{THIS_YEAR}-04-11"},
        ).status_code
        == 200
    )

    refused_post = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/utbetal",
        json={"paid_on": f"{THIS_YEAR}-04-15", "payment_method": "bank"},
    )
    assert refused_post.status_code == 409, refused_post.text
    assert refused_post.json()["code"] == "claim_not_payable"
    assert "forskuddstrekk" in refused_post.json()["detail"].lower()
    assert "arbeidsgiveravgift" in refused_post.json()["detail"].lower()

    # Status remains bokfort and no cash left 1920.
    after_refusal = client.get(f"/api/v1/companies/{cid}/reise/{claim_id}").json()
    assert after_refusal["status"] == "bokfort"
    assert after_refusal["payout_voucher_no"] is None
    tb_before_payroll = _trial_balance_by_account(client, cid, THIS_YEAR)
    assert "1920" not in tb_before_payroll

    # Lawful path: pull into payroll run -> computes forskuddstrekk + AGA and marks utbetalt.
    run_id = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": THIS_YEAR,
            "month": 4,
            "payday": f"{THIS_YEAR}-04-25",
            "travel_claim_ids": [claim_id],
        },
    ).json()["id"]
    posted = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert posted.status_code == 200, posted.text
    pay_line = posted.json()["lines"][0]
    assert Decimal(pay_line["travel_taxable"]) == Decimal(claim["taxable_amount"])
    assert Decimal(pay_line["forskuddstrekk"]) > Decimal("0.00")
    assert Decimal(pay_line["aga_amount"]) > Decimal("0.00")
    assert client.get(f"/api/v1/companies/{cid}/reise/{claim_id}").json()["status"] == "utbetalt"


# --- Bug #47: SAF-T reader accepts negative debit, credit, tax, and analysis amounts -


def _entries_xml(vouchers: str, *, count: int, total_debit: str, total_credit: str) -> str:
    return (
        "<GeneralLedgerEntries>"
        f"<NumberOfEntries>{count}</NumberOfEntries>"
        f"<TotalDebit>{total_debit}</TotalDebit>"
        f"<TotalCredit>{total_credit}</TotalCredit>"
        "<Journal><JournalID>G</JournalID><Description>Hovedbok</Description>"
        f"{vouchers}"
        "</Journal>"
        "</GeneralLedgerEntries>"
    )


def test_saft_reader_accepts_negative_amounts_with_raw_or_normalized_total_debit() -> None:
    tx_sale = (
        "<Transaction><TransactionID>1</TransactionID>"
        f"<PeriodYear>{YEAR}</PeriodYear><TransactionDate>{YEAR}-02-10</TransactionDate>"
        "<Description>Innkjøp</Description>"
        "<Line><RecordID>1</RecordID><AccountID>4000</AccountID>"
        "<DebitAmount><Amount>1000.00</Amount></DebitAmount>"
        "<TaxInformation><TaxType>MVA</TaxType><TaxCode>1</TaxCode>"
        "<TaxPercentage>25</TaxPercentage><TaxBase>1000.00</TaxBase>"
        "<DebitTaxAmount><Amount>250.00</Amount></DebitTaxAmount></TaxInformation></Line>"
        "<Line><RecordID>2</RecordID><AccountID>2710</AccountID>"
        "<DebitAmount><Amount>250.00</Amount></DebitAmount></Line>"
        "<Line><RecordID>3</RecordID><AccountID>1920</AccountID>"
        "<CreditAmount><Amount>1250.00</Amount></CreditAmount></Line>"
        "</Transaction>"
    )
    tx_neg_reversal = (
        "<Transaction><TransactionID>2</TransactionID>"
        f"<PeriodYear>{YEAR}</PeriodYear><TransactionDate>{YEAR}-02-11</TransactionDate>"
        "<Description>Reversering med negative beløp</Description>"
        "<Line><RecordID>4</RecordID><AccountID>4000</AccountID>"
        "<DebitAmount><Amount>-1000.00</Amount></DebitAmount>"
        "<TaxInformation><TaxType>MVA</TaxType><TaxCode>1</TaxCode>"
        "<TaxPercentage>25</TaxPercentage><TaxBase>-1000.00</TaxBase>"
        "<DebitTaxAmount><Amount>-250.00</Amount></DebitTaxAmount></TaxInformation>"
        "<Analysis><AnalysisType>A</AnalysisType><AnalysisID>10</AnalysisID>"
        "<DebitAnalysisAmount><Amount>-1000.00</Amount></DebitAnalysisAmount></Analysis></Line>"
        "<Line><RecordID>5</RecordID><AccountID>2710</AccountID>"
        "<DebitAmount><Amount>-250.00</Amount></DebitAmount></Line>"
        "<Line><RecordID>6</RecordID><AccountID>1920</AccountID>"
        "<CreditAmount><Amount>-1250.00</Amount></CreditAmount></Line>"
        "</Transaction>"
    )

    # 1. Raw DebitAmount sum (1250 + (-1250) = 0.00) as emitted by Tripletex/Visma/PowerOffice.
    xml_raw_total = saft_file(
        year=YEAR,
        accounts=[
            ("1920", "Bank", None, None, "0.00", "0.00"),
            ("2710", "Inngående mva", None, None, "0.00", "0.00"),
            ("4000", "Varekjøp", None, None, "0.00", "0.00"),
        ],
        customers=[],
        suppliers=[],
        after_master=_entries_xml(
            tx_sale + tx_neg_reversal, count=2, total_debit="0.00", total_credit="0.00"
        ),
    )
    parsed_raw = reader.read_entries_bytes(xml_raw_total)
    assert len(parsed_raw.transactions) == 2
    rev = parsed_raw.transactions[1]
    assert [ln.amount for ln in rev.lines] == [
        Decimal("-1000.00"),
        Decimal("-250.00"),
        Decimal("1250.00"),
    ]
    # Negative DebitTaxAmount normalized to positive credit_tax; TaxBase & Analysis unsigned.
    rev_tax = rev.lines[0].taxes[0]
    assert rev_tax.base == Decimal("1000.00")
    assert rev_tax.debit_tax == Decimal("0.00")
    assert rev_tax.credit_tax == Decimal("250.00")
    assert rev.lines[0].analysis[0].amount == Decimal("1000.00")

    # 2. Normalized positive-debit sum (1250 + 1250 = 2500.00) is also accepted.
    xml_norm_total = saft_file(
        year=YEAR,
        accounts=[
            ("1920", "Bank", None, None, "0.00", "0.00"),
            ("2710", "Inngående mva", None, None, "0.00", "0.00"),
            ("4000", "Varekjøp", None, None, "0.00", "0.00"),
        ],
        customers=[],
        suppliers=[],
        after_master=_entries_xml(
            tx_sale + tx_neg_reversal, count=2, total_debit="2500.00", total_credit="2500.00"
        ),
    )
    assert len(reader.read_entries_bytes(xml_norm_total).transactions) == 2

    # 3. Standalone negative-amount voucher with negative TotalDebit (-1250.00) is accepted.
    xml_only_neg = saft_file(
        year=YEAR,
        accounts=[
            ("1920", "Bank", None, None, "0.00", "0.00"),
            ("2710", "Inngående mva", None, None, "0.00", "0.00"),
            ("4000", "Varekjøp", None, None, "0.00", "0.00"),
        ],
        customers=[],
        suppliers=[],
        after_master=_entries_xml(
            tx_neg_reversal, count=1, total_debit="-1250.00", total_credit="-1250.00"
        ),
    )
    assert len(reader.read_entries_bytes(xml_only_neg).transactions) == 1

    # 4. SAF-T 1.10 single <TaxAmount> with negative value on negative <CreditAmount> line.
    tx_110 = (
        "<Transaction><TransactionID>3</TransactionID>"
        f"<PeriodYear>{YEAR}</PeriodYear><TransactionDate>{YEAR}-02-12</TransactionDate>"
        "<Description>Kreditnota 1.10</Description>"
        "<Line><RecordID>1</RecordID><AccountID>1920</AccountID>"
        "<DebitAmount><Amount>-1250.00</Amount></DebitAmount></Line>"
        "<Line><RecordID>2</RecordID><AccountID>3000</AccountID>"
        "<CreditAmount><Amount>-1000.00</Amount></CreditAmount>"
        "<TaxInformation><TaxType>MVA</TaxType><TaxCode>3</TaxCode>"
        "<TaxPercentage>25</TaxPercentage><TaxBase>-1000.00</TaxBase>"
        "<TaxAmount><Amount>-250.00</Amount></TaxAmount></TaxInformation></Line>"
        "<Line><RecordID>3</RecordID><AccountID>2700</AccountID>"
        "<CreditAmount><Amount>-250.00</Amount></CreditAmount></Line>"
        "</Transaction>"
    )
    xml_110 = saft_file(
        year=YEAR,
        accounts=[
            ("1920", "Bank", None, None, "0.00", "0.00"),
            ("2700", "Utgående mva", None, None, "0.00", "0.00"),
            ("3000", "Salgsinntekt", None, None, "0.00", "0.00"),
        ],
        customers=[],
        suppliers=[],
        after_master=_entries_xml(tx_110, count=1, total_debit="-1250.00", total_credit="-1250.00"),
    )
    parsed_110 = reader.read_entries_bytes(xml_110)
    sale_rev_line = parsed_110.transactions[0].lines[1]
    assert sale_rev_line.amount == Decimal("1000.00")
    assert sale_rev_line.taxes[0].debit_tax == Decimal("250.00")
    assert sale_rev_line.taxes[0].credit_tax == Decimal("0.00")

    # 5. Genuinely truncated file (TotalDebit matches neither raw nor normalized) is still refused.
    xml_truncated = saft_file(
        year=YEAR,
        accounts=[
            ("1920", "Bank", None, None, "0.00", "0.00"),
            ("2710", "Inngående mva", None, None, "0.00", "0.00"),
            ("4000", "Varekjøp", None, None, "0.00", "0.00"),
        ],
        customers=[],
        suppliers=[],
        after_master=_entries_xml(tx_sale, count=1, total_debit="0.00", total_credit="0.00"),
    )
    with pytest.raises(InvalidSaftFileError, match="avkortet"):
        reader.read_entries_bytes(xml_truncated)


def test_saft_voucher_import_posts_negative_amount_reversal_cleanly(client: TestClient) -> None:
    """End-to-end API import of SAF-T XML with negative debit/credit and tax amounts."""
    session = register(client, "saft_neg@firma.no", full_name="SAF-T Bruker")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, orgnr="910000004", name="Negativ SAF-T AS")["id"]

    tx_orig = (
        "<Transaction><TransactionID>10</TransactionID>"
        f"<PeriodYear>{THIS_YEAR}</PeriodYear><TransactionDate>{THIS_YEAR}-01-15</TransactionDate>"
        "<Description>Varekjøp</Description>"
        "<Line><RecordID>1</RecordID><AccountID>4000</AccountID>"
        "<DebitAmount><Amount>1000.00</Amount></DebitAmount>"
        "<TaxInformation><TaxType>MVA</TaxType><TaxCode>1</TaxCode>"
        "<TaxPercentage>25</TaxPercentage><TaxBase>1000.00</TaxBase>"
        "<DebitTaxAmount><Amount>250.00</Amount></DebitTaxAmount></TaxInformation></Line>"
        "<Line><RecordID>2</RecordID><AccountID>2710</AccountID>"
        "<DebitAmount><Amount>250.00</Amount></DebitAmount></Line>"
        "<Line><RecordID>3</RecordID><AccountID>1920</AccountID>"
        "<CreditAmount><Amount>1250.00</Amount></CreditAmount></Line>"
        "</Transaction>"
    )
    tx_rev = (
        "<Transaction><TransactionID>11</TransactionID>"
        f"<PeriodYear>{THIS_YEAR}</PeriodYear><TransactionDate>{THIS_YEAR}-01-16</TransactionDate>"
        "<Description>Kreditering med negative beløp</Description>"
        "<Line><RecordID>1</RecordID><AccountID>4000</AccountID>"
        "<DebitAmount><Amount>-1000.00</Amount></DebitAmount>"
        "<TaxInformation><TaxType>MVA</TaxType><TaxCode>1</TaxCode>"
        "<TaxPercentage>25</TaxPercentage><TaxBase>-1000.00</TaxBase>"
        "<DebitTaxAmount><Amount>-250.00</Amount></DebitTaxAmount></TaxInformation></Line>"
        "<Line><RecordID>2</RecordID><AccountID>2710</AccountID>"
        "<DebitAmount><Amount>-250.00</Amount></DebitAmount></Line>"
        "<Line><RecordID>3</RecordID><AccountID>1920</AccountID>"
        "<CreditAmount><Amount>-1250.00</Amount></CreditAmount></Line>"
        "</Transaction>"
    )
    content = saft_file(
        year=THIS_YEAR,
        accounts=[
            ("1920", "Bank", "balanseverdiForOmloepsmiddel", "1920", "5000.00", "5000.00"),
            ("2050", "Annen egenkapital", "egenkapital", "2050", "-5000.00", "-5000.00"),
            ("2710", "Inngående mva", "kortsiktigGjeld", "2740", "0.00", "0.00"),
            ("4000", "Varekjøp", "varekostnad", "4005", "0.00", "0.00"),
        ],
        customers=[],
        suppliers=[],
        after_master=_entries_xml(
            tx_orig + tx_rev, count=2, total_debit="0.00", total_credit="0.00"
        ),
    )

    # Post opening balance first so the voucher importer builds on it.
    ib_post = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "lines": [
                {"account_number": "1920", "debit": "5000.00", "credit": "0.00"},
                {"account_number": "2050", "debit": "0.00", "credit": "5000.00"},
            ]
        },
    )
    assert ib_post.status_code == 201, ib_post.text

    # Review & post vouchers via SAF-T: must succeed without negative-amount PostingErrors!
    review = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/bilag/kontroll",
        files={"file": ("saft.xml", content, "application/xml")},
    )
    assert review.status_code == 200, review.text
    assert review.json()["postable"] is True, review.json()

    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/bilag",
        files={"file": ("saft.xml", content, "application/xml")},
    )
    assert posted.status_code == 201, posted.text
    assert posted.json()["posted"] == 2

    # Trial balance balances and original + negative reversal net to 0.00 on 4000 and 2710.
    tb = _trial_balance_by_account(client, cid, THIS_YEAR)
    assert tb["4000"]["closing_balance"] == "0.00"
    assert tb["2710"]["closing_balance"] == "0.00"
    assert tb["1920"]["closing_balance"] == "5000.00"

    # MVA-melding for termin 1 nets input VAT to 0.00 with 0.00 reconciliation diff!
    mva = client.get(f"/api/v1/companies/{cid}/mva/termin", params={"aar": THIS_YEAR, "termin": 1})
    assert mva.status_code == 200, mva.text
    assert Decimal(mva.json()["input_vat"]) == Decimal("0.00")
    assert Decimal(mva.json()["reconciliation"]["difference"]) == Decimal("0.00")
