"""Pass 1 audit regression tests for verdipapirer and laan."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.laan import service as laan_service
from myntos.domain.laan.errors import DividendStateError, LoanStateError
from myntos.domain.laan.models import DividendKind, LoanType, RepaymentType
from myntos.domain.ledger.models import Account, AccountType, Company, Transaction
from myntos.domain.verdipapirer import _csv_parser as csv_parser
from myntos.domain.verdipapirer import service as vp_service
from myntos.domain.verdipapirer.models import OwnedSecurity
from myntos.domain.verdipapirer.service.tax import summarize_fritaksmetoden
from tests.conftest import register, write
from tests.test_kontoplan import in_app

D = Decimal


def _make_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000004",
    organisation_form: str = "AS",
    first_year: int = 2024,
) -> int:
    session = register(client, email=email, organization_name="Audit Test Konto")
    org_id = session["memberships"][0]["organization_id"]
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "name": f"Audit Test {organisation_form}",
            "orgnr": orgnr,
            "organisation_form": organisation_form,
            "first_financial_year": first_year,
        },
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def test_fifo_cost_basis_falls_back_cleanly_after_snitt_or_backdated_buy(
    client: TestClient,
) -> None:
    """Mixed snitt->fifo or backdated buys must not wipe out remaining share cost basis."""
    cid = _make_company(client, email="fifo-audit@example.no", first_year=2025)

    # Scenario 1: Buy 100 @ 100 + Buy 100 @ 200 -> sell 100 via snitt (cost=15k, rem=15k)
    # -> sell 80 via fifo must release 12k (not 15k leaving 20 shares at 0 kr).
    sec1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={"security_type": "aksje_norsk", "name": "SnittFifo ASA", "account_code": "1810"},
    ).json()
    s1 = sec1["id"]
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{s1}/kjop",
            json={"event_date": "2025-01-10", "quantity": "100", "gross_amount": "10000.00"},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{s1}/kjop",
            json={"event_date": "2025-02-10", "quantity": "100", "gross_amount": "20000.00"},
        ).status_code
        == 201
    )
    sale_snitt = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{s1}/salg",
        json={
            "event_date": "2025-03-10",
            "quantity": "100",
            "gross_amount": "18000.00",
            "cost_method": "snitt",
        },
    )
    assert sale_snitt.status_code == 201
    assert D(sale_snitt.json()["security"]["acquisition_cost"]) == D("15000.00")

    sale_fifo = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{s1}/salg",
        json={
            "event_date": "2025-04-10",
            "quantity": "80",
            "gross_amount": "16000.00",
            "cost_method": "fifo",
        },
    )
    assert sale_fifo.status_code == 201
    assert D(sale_fifo.json()["event"]["cost_basis_delta"]) == D("-12000.00")
    assert D(sale_fifo.json()["security"]["acquisition_cost"]) == D("3000.00")
    assert D(sale_fifo.json()["security"]["quantity"]) == D("20")

    # Scenario 2: Backdated buy before an already-settled FIFO sale.
    sec2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={"security_type": "aksje_norsk", "name": "Backdate ASA", "account_code": "1810"},
    ).json()
    s2 = sec2["id"]
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{s2}/kjop",
            json={"event_date": "2025-01-10", "quantity": "100", "gross_amount": "20000.00"},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{s2}/salg",
            json={"event_date": "2025-02-10", "quantity": "100", "gross_amount": "22000.00"},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{s2}/kjop",
            json={"event_date": "2025-01-05", "quantity": "100", "gross_amount": "10000.00"},
        ).status_code
        == 201
    )
    sale_after = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{s2}/salg",
        json={"event_date": "2025-04-10", "quantity": "50", "gross_amount": "7500.00"},
    )
    assert sale_after.status_code == 201
    assert D(sale_after.json()["event"]["cost_basis_delta"]) == D("-5000.00")
    assert D(sale_after.json()["security"]["acquisition_cost"]) == D("5000.00")


def test_security_create_api_defaults_fritaksmetoden_false(client: TestClient) -> None:
    """Rule 12: POST /verdipapirer never grants fritaksmetoden implicitly."""
    cid = _make_company(client, email="rule12-vp@example.no", first_year=2025)

    us_stock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksje_utenlandsk",
            "name": "Apple Inc",
            "country_code": "US",
        },
    )
    assert us_stock.status_code == 201, us_stock.text
    assert us_stock.json()["fritaksmetoden_eligible"] is False

    for fixed_income in ("rentefond", "obligasjon"):
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer",
            json={"security_type": fixed_income, "name": f"KLP {fixed_income}"},
        )
        assert res.status_code == 201, res.text
        assert res.json()["fritaksmetoden_eligible"] is False


def test_extreme_decimal_and_date_bounds_return_422_never_500(client: TestClient) -> None:
    """Extreme Decimals, extreme unit prices, and out-of-range dates return 422 cleanly."""
    cid = _make_company(client, email="bounds-audit@example.no", first_year=2025)

    # Verdipapirer CRUD / posting / formue / transfer bounds
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer",
            json={
                "security_type": "aksje_norsk",
                "name": "Huge Cost",
                "acquisition_cost": "1e27",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer",
            json={"security_type": "aksje_norsk", "name": "Huge Qty", "quantity": "1e22"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/formue",
            json={
                "tax_year": 2025,
                "asset_kind": "eiendom",
                "label": "Slott",
                "formue_value": "1e27",
            },
        ).status_code
        == 422
    )

    sec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={"security_type": "aksje_norsk", "name": "Bounds ASA", "account_code": "1810"},
    ).json()
    sid = sec["id"]

    # Extreme gross_amount -> 422
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{sid}/kjop",
            json={"event_date": "2025-05-01", "quantity": "1", "gross_amount": "1e27"},
        ).status_code
        == 422
    )
    # Tiny quantity with huge gross -> ppu = 1e14 overflows Numeric(18,6) -> 422
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{sid}/kjop",
            json={
                "event_date": "2025-05-01",
                "quantity": "0.000001",
                "gross_amount": "100000000.00",
            },
        ).status_code
        == 422
    )
    # Transfer amount + fee > MAX_MONEY -> 422
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/overforing",
            json={
                "occurred_on": "2025-05-01",
                "from_account": "1920",
                "to_account": "1900",
                "amount": "999999999999.99",
                "fee_amount": "10.00",
            },
        ).status_code
        == 422
    )
    # CSV importer extreme/sub-øre amounts must reject 422 before duplicate quantize()
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/csv/importer",
            json={
                "skip_duplicates": True,
                "rows": [
                    {
                        "row_index": 1,
                        "event_kind": "kjop",
                        "event_date": "2025-05-01",
                        "security_id": sid,
                        "quantity": "10",
                        "gross_amount": "1e27",
                    }
                ],
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/csv/importer",
            json={
                "skip_duplicates": True,
                "rows": [
                    {
                        "row_index": 1,
                        "event_kind": "kjop",
                        "event_date": "2025-05-01",
                        "security_id": sid,
                        "quantity": "10",
                        "gross_amount": "100.005",
                    }
                ],
            },
        ).status_code
        == 422
    )

    # Laan & utbytte bounds (1e27, 1e16, and year > 9999 overflow in add_months)
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/laan",
            json={
                "name": "Overflow Loan",
                "lender_name": "Bank",
                "loan_type": "banklan",
                "repayment_type": "fleksibelt",
                "start_date": "2025-01-01",
                "principal_amount": "1e27",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/laan",
            json={
                "name": "Posting Overflow Loan",
                "lender_name": "Bank",
                "loan_type": "banklan",
                "repayment_type": "fleksibelt",
                "start_date": "2025-01-01",
                "principal_amount": "1e16",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/laan",
            json={
                "name": "Year 10000 Loan",
                "lender_name": "Bank",
                "loan_type": "banklan",
                "repayment_type": "annuitet",
                "start_date": "9999-01-01",
                "first_payment_date": "9999-01-01",
                "term_months": 24,
                "principal_amount": "10000.00",
                "annual_interest_rate": "5.00",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/utbytte",
            json={
                "fiscal_year": 2025,
                "decision_date": "2026-04-01",
                "kind": "ordinaert",
                "total_amount": "1e27",
            },
        ).status_code
        == 422
    )


def test_csv_parser_preamble_ambiguous_wht_missing_sale_and_dedup(client: TestClient) -> None:
    """Verify CSV preamble detection, ambiguous WHT guard, missing sale review, and ext_id dedup."""
    # 1. Preamble with 3+ columns before actual header row must be skipped cleanly.
    preamble_csv = (
        "Konto;123456;Periode;2025-01-01 - 2025-12-31\n"
        "Id;Bokføringsdag;Handelsdag;Transaksjonstype;Verdipapir;ISIN;Antall;Kurs;Kurtasje;Beløp;Valuta\n"
        "1001;2025-02-01;2025-02-01;KJØPT;Equinor ASA;NO0010096985;10;250,00;29,00;-2529,00;NOK\n"
        "1002;2025-03-01;2025-03-01;SOLGT;Equinor ASA;NO0010096985;5;;;;NOK\n"
        "1003;2025-04-01;2025-04-01;UTBYTTE;Apple Inc;US0378331005;;;;1000,00;NOK\n"
        "1004;2025-04-01;2025-04-01;UTBYTTE;Apple Inc;US0378331005;;;;500,00;NOK\n"
        "1005;2025-04-01;2025-04-01;UTENLANDSK KILDESKATT;Apple Inc;US0378331005;;;;-150,00;NOK\n"
    ).encode()
    parsed = csv_parser.parse_broker_csv(preamble_csv)
    assert parsed.detected_broker == "nordnet"
    by_ext = {r.external_id: r for r in parsed.rows}
    assert by_ext["1001"].status == "ready"
    assert by_ext["1001"].gross_amount == D("2500.00")
    # Missing-amount sale must require review rather than silently booking 0 kr proceeds.
    assert by_ext["1002"].status == "needs_review"
    assert any("salgssum" in w for w in by_ext["1002"].warnings)
    # Two same-day dividends on same security must NOT auto-attach ambiguous WHT to dividend #1.
    assert by_ext["1003"].withholding_tax == D("0.00")
    assert by_ext["1004"].withholding_tax == D("0.00")
    assert by_ext["1005"].status == "skipped"

    # 2. Preview in-file duplicate external_id + re-import external_id dedup after rename
    # + unmarked 1960 account is not suggested as default cash account.
    cid = _make_company(client, email="csv-audit@example.no", first_year=2025)

    async def add_unmarked_1960(db: AsyncSession) -> None:
        db.add(
            Account(
                company_id=cid,
                account_number="1960",
                description="Ikke-merket 1960",
                account_type=AccountType.EIENDEL,
                is_active=True,
                is_bank_account=False,
            )
        )
        await db.commit()

    in_app(client, add_unmarked_1960)

    dup_csv = (
        "Id;Handelsdag;Transaksjonstype;Verdipapir;ISIN;Antall;Kurtasje;Beløp;Valuta\n"
        "EXT-DUP-1;2025-05-01;KJØPT;Orkla ASA;NO0003733800;10;0,00;-1000,00;NOK\n"
        "EXT-DUP-1;2025-05-01;KJØPT;Orkla ASA;NO0003733800;10;0,00;-1000,00;NOK\n"
    ).encode()
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/csv/forhandsvis",
        files={"file": ("trades.csv", dup_csv, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    pdata = prev.json()
    # Unmarked 1960 (is_bank_account=False) must NOT be suggested; falls back to 1920.
    assert pdata["default_cash_account_code"] == "1920"
    assert pdata["ready_count"] == 1
    assert pdata["duplicate_count"] == 1

    # Import row 1 creating Orkla ASA, then rename Orkla & clear ISIN, then re-import with
    # same external_id & create_missing_securities=True: must skip duplicate, NOT create a 2nd sec.
    imp1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/csv/importer",
        json={
            "create_missing_securities": True,
            "skip_duplicates": True,
            "rows": [
                {
                    "row_index": 1,
                    "event_kind": "kjop",
                    "event_date": "2025-05-01",
                    "security_name": "Orkla ASA",
                    "isin": "NO0003733800",
                    "quantity": "10",
                    "gross_amount": "1000.00",
                    "external_id": "EXT-DUP-1",
                }
            ],
        },
    )
    assert imp1.status_code == 201, imp1.text
    sec_id = imp1.json()["created_securities"][0]["id"]
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/verdipapirer/{sec_id}",
            json={"name": "Omdøpt Orkla", "isin": None},
        ).status_code
        == 200
    )
    imp2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/csv/importer",
        json={
            "create_missing_securities": True,
            "skip_duplicates": True,
            "rows": [
                {
                    "row_index": 1,
                    "event_kind": "kjop",
                    "event_date": "2025-05-01",
                    "security_name": "Orkla ASA",
                    "isin": "NO0003733800",
                    "quantity": "10",
                    "gross_amount": "1000.00",
                    "external_id": "EXT-DUP-1",
                }
            ],
        },
    )
    assert imp2.status_code == 201, imp2.text
    assert imp2.json()["imported_count"] == 0
    assert imp2.json()["skipped_duplicates"] == 1
    assert imp2.json()["created_securities"] == []


def test_fritaksmetoden_multiyear_held_count_and_reversed_shell_exclusion(
    client: TestClient,
) -> None:
    """Held-through-year securities sold in a later year count; reversed 0-qty shells do not."""
    cid = _make_company(client, email="fritak-audit@example.no", first_year=2024)

    # Buy in 2024, hold all 2025, fully sell in 2026 -> 2025 summary must still count it.
    s1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "HoldThrough AS",
            "account_code": "1350",
            "fritaksmetoden_eligible": True,
        },
    ).json()["id"]
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{s1}/kjop",
            json={"event_date": "2024-06-01", "quantity": "10", "gross_amount": "1000.00"},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{s1}/salg",
            json={"event_date": "2026-02-01", "quantity": "10", "gross_amount": "1500.00"},
        ).status_code
        == 201
    )

    # Buy and immediately reverse -> empty 0-qty shell must NOT count in 2025.
    s2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "ReversedShell AS",
            "account_code": "1350",
            "fritaksmetoden_eligible": True,
        },
    ).json()["id"]
    buy_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{s2}/kjop",
        json={"event_date": "2025-03-01", "quantity": "10", "gross_amount": "1000.00"},
    )
    assert buy_res.status_code == 201
    ev_id = buy_res.json()["event"]["id"]
    rev_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/hendelser/{ev_id}/reverser",
        json={"explanation": "Registrert på feil selskap i verdipapirregisteret"},
    )
    assert rev_res.status_code == 201, rev_res.text

    # Also verify dividend-only future-acquired holding is excluded from 2025 reconciliation,
    # and pure summarize_fritaksmetoden agrees on detached ORM rows.
    s3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "FutureDivOnly AS",
            "account_code": "1350",
            "quantity": "10",
            "acquisition_cost": "5000.00",
            "acquired_on": "2026-01-15",
            "fritaksmetoden_eligible": False,
        },
    ).json()["id"]
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/{s3}/utbytte",
            json={"event_date": "2026-06-01", "gross_amount": "300.00"},
        ).status_code
        == 201
    )

    ov_2025 = client.get(f"/api/v1/companies/{cid}/verdipapirer/oversikt", params={"aar": 2025})
    assert ov_2025.status_code == 200
    assert ov_2025.json()["year_fritaksmetoden"]["security_count"] == 1
    recon_1350 = next(
        (r for r in ov_2025.json()["gl_reconciliation"] if r["account_number"] == "1350"), None
    )
    assert recon_1350 is not None
    assert D(recon_1350["register_book_value"]) == D("1000.00")

    async def check_direct(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        secs: list[OwnedSecurity] = await vp_service.list_securities(db, company=comp)
        assert summarize_fritaksmetoden(secs, year=2025).security_count == 1

    in_app(client, check_direct)


def test_laan_and_dividend_duplicate_voucher_reversal_returns_409_not_500(
    client: TestClient,
) -> None:
    """Already-reversed underlying voucher raises LoanStateError / DividendStateError (not 500)."""
    cid = _make_company(client, email="laan-rev-audit@example.no", first_year=2025)

    async def work(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None

        # Loan whose drawdown voucher was externally/concurrently reversed in gl_transaction:
        loan = await laan_service.create_loan(
            db,
            company=comp,
            data=laan_service.LoanCreateInput(
                name="Race Loan",
                lender_name="Bank",
                loan_type=LoanType.BANKLAN,
                repayment_type=RepaymentType.FLEKSIBELT,
                start_date=date(2025, 1, 10),
                principal_amount=D("10000.00"),
            ),
            created_by_user_id=None,
        )
        loan, ev, tx = await laan_service.book_drawdown(
            db, company=comp, loan_id=loan.id, event_date=date(2025, 1, 10)
        )
        # Simulate an existing reversal row pointing at tx.id (e.g. concurrent reversal):
        dup_rev = Transaction(
            journal_id=tx.journal_id,
            transaction_id="LAAN-2025-9999",
            financial_year=tx.financial_year,
            period=tx.period,
            transaction_date=tx.transaction_date,
            gl_posting_date=tx.gl_posting_date,
            description="Simulert parallell reversering",
            voucher_type=tx.voucher_type,
            reverses_transaction_pk=tx.id,
        )
        db.add(dup_rev)
        await db.flush()

        with pytest.raises(LoanStateError, match="allerede reversert"):
            await laan_service.reverse_and_delete_loan(
                db,
                company=comp,
                loan_id=loan.id,
                explanation="Forsøker å reversere allerede reversert bilag",
            )
        async with db.begin_nested():
            with pytest.raises(LoanStateError, match="allerede reversert"):
                await laan_service.reverse_loan_event(
                    db,
                    company=comp,
                    loan_id=loan.id,
                    loan_event_id=ev.id,
                    explanation="Forsøker å reversere allerede reversert hendelse",
                )

        # Dividend whose provision voucher already has a reversal row in gl_transaction:
        div = await laan_service.create_dividend(
            db,
            company=comp,
            data=laan_service.DividendCreateInput(
                fiscal_year=2025,
                decision_date=date(2025, 5, 1),
                kind=DividendKind.TILLEGGSUTBYTTE,
                total_amount=D("5000.00"),
            ),
            created_by_user_id=None,
        )
        div, prov_tx = await laan_service.book_dividend_provision(
            db, company=comp, dividend_id=div.id, posting_date=date(2025, 5, 1)
        )
        dup_div_rev = Transaction(
            journal_id=prov_tx.journal_id,
            transaction_id="LAAN-2025-9998",
            financial_year=prov_tx.financial_year,
            period=prov_tx.period,
            transaction_date=prov_tx.transaction_date,
            gl_posting_date=prov_tx.gl_posting_date,
            description="Simulert parallell utbyttereversering",
            voucher_type=prov_tx.voucher_type,
            reverses_transaction_pk=prov_tx.id,
        )
        db.add(dup_div_rev)
        await db.flush()

        async with db.begin_nested():
            with pytest.raises(DividendStateError, match="allerede reversert"):
                await laan_service.reverse_dividend_provision(
                    db,
                    company=comp,
                    dividend_id=div.id,
                    explanation="Forsøker å reversere allerede reversert avsetning",
                )

    in_app(client, work)
