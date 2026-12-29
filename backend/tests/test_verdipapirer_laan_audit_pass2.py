"""Pass 2 audit regression tests for verdipapirer, formue, CSV import, laan, and utbytte."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from myntos.db.session import get_session
from myntos.domain.laan import service as laan_service
from myntos.domain.laan.errors import (
    DividendNotFoundError,
    DividendPayoutNotFoundError,
    LoanEventNotFoundError,
    LoanNotFoundError,
)
from myntos.domain.laan.models import (
    DividendKind,
    LoanType,
    RepaymentType,
)
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.verdipapirer import csv_import
from myntos.domain.verdipapirer import service as vp_service
from myntos.domain.verdipapirer._csv_parser import MAX_CSV_COLUMNS, MAX_CSV_PHYSICAL_ROWS
from myntos.domain.verdipapirer.errors import (
    FormueValuationNotFoundError,
    InvalidOwnedSecurityError,
    OwnedSecurityNotFoundError,
    SecurityTransactionNotFoundError,
)
from tests.conftest import register, write

ORGNR = "910000004"
DRIFT = "15062033158"
THIS_YEAR = utc_now().year
PREV_YEAR = THIS_YEAR - 1
OVER_INT32 = 2_147_483_648


def _make_as_company(
    client: TestClient, *, email: str = "audit2@example.no", first_year: int = PREV_YEAR
) -> dict[str, Any]:
    session = register(client, email)
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": ORGNR,
            "name": "Audit Pass2 Invest AS",
            "organisation_form": "AS",
            "first_financial_year": first_year,
            "bank_account": DRIFT,
        },
    )
    assert res.status_code == 201, res.text
    return cast(dict[str, Any], res.json())


def test_csv_rule12_fritaksmetoden_defaults_false_and_coalesces_missing_isin(
    client: TestClient,
) -> None:
    """Rule 12: CSV preview & import default fritaksmetoden=False; mixed ISIN/name rows coalesce."""
    company = _make_as_company(client)
    cid = company["id"]

    # Norwegian share WITH ISIN + same share sale WITHOUT ISIN + US share WITHOUT ISIN.
    raw = (
        "Dato;Type;Verdipapir;ISIN;Antall;Kurs;Kurtasje;Beløp;Valuta\n"
        f"{THIS_YEAR}-01-10;Kjøp;Equinor ASA;NO0010096985;20;300,00;29,00;-6 029,00;NOK\n"
        f"{THIS_YEAR}-02-10;Salg;Equinor ASA;;10;320,00;29,00;3 171,00;NOK\n"
        f"{THIS_YEAR}-01-15;Kjøp;Apple Inc;;5;2000,00;29,00;-10 029,00;NOK\n"
    ).encode()

    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/csv/forhandsvis",
        files={"file": ("mixed.csv", raw, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    pdata = prev.json()
    # Mixed ISIN + name-only Equinor rows coalesce into 1 new security, not 2.
    assert len(pdata["new_securities"]) == 2
    for ns in pdata["new_securities"]:
        assert ns["suggested_fritaksmetoden_eligible"] is False
    for r in pdata["rows"]:
        assert r["suggested_fritaksmetoden_eligible"] is False

    # Direct API import omitting fritaksmetoden_eligible (None) must stay False (Rule 12),
    # and the second Equinor row (no ISIN) must match the first newly created Equinor row.
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/csv/importer",
        json={
            "create_missing_securities": True,
            "rows": [
                {
                    "row_index": 1,
                    "event_kind": "kjop",
                    "event_date": f"{THIS_YEAR}-01-10",
                    "security_name": "Equinor ASA",
                    "isin": "NO0010096985",
                    "quantity": "20",
                    "gross_amount": "6000.00",
                    "fee_amount": "29.00",
                },
                {
                    "row_index": 2,
                    "event_kind": "salg",
                    "event_date": f"{THIS_YEAR}-02-10",
                    "security_name": "Equinor ASA",
                    "quantity": "10",
                    "gross_amount": "3200.00",
                    "fee_amount": "29.00",
                },
                {
                    "row_index": 3,
                    "event_kind": "kjop",
                    "event_date": f"{THIS_YEAR}-01-15",
                    "security_name": "Apple Inc",
                    "security_type": "aksje_utenlandsk",
                    "country_code": "US",
                    "quantity": "5",
                    "gross_amount": "10000.00",
                    "fee_amount": "29.00",
                },
            ],
        },
    )
    assert imp.status_code == 201, imp.text
    idata = imp.json()
    assert len(idata["created_securities"]) == 2
    assert all(s["fritaksmetoden_eligible"] is False for s in idata["created_securities"])
    assert idata["imported_count"] == 3


def test_csv_parser_rejects_blank_line_and_wide_column_dos() -> None:
    """Parser rejects excessive blank lines, overly wide columns, and oversized header lines."""
    blank_bomb = ("Dato;Type;Verdipapir\n" + "\n" * (MAX_CSV_PHYSICAL_ROWS + 5)).encode()
    with pytest.raises(InvalidOwnedSecurityError, match="rader"):
        csv_import.parse_broker_csv(blank_bomb)

    wide_header = ("Dato;Type;Verdipapir" + ";col" * MAX_CSV_COLUMNS + "\n").encode()
    with pytest.raises(InvalidOwnedSecurityError):
        csv_import.parse_broker_csv(wide_header)

    wide_body = (
        "Dato;Type;Verdipapir;Antall;Beløp\n"
        f"{THIS_YEAR}-01-10;Kjøp;Equinor;1;100" + ";x" * MAX_CSV_COLUMNS + "\n"
    ).encode()
    with pytest.raises(InvalidOwnedSecurityError, match="kolonner"):
        csv_import.parse_broker_csv(wide_body)


def test_int32_bounds_and_control_char_guards_on_verdipapirer_and_laan(
    client: TestClient,
) -> None:
    """Out-of-range int32 IDs and NUL/control characters fail cleanly with 422 (never 500)."""
    company = _make_as_company(client)
    cid = company["id"]

    # Out-of-range int32 path IDs -> 422 across verdipapirer, formue, laan, utbytte.
    assert (
        write(
            client, "PATCH", f"/api/v1/companies/{cid}/verdipapirer/{OVER_INT32}", json={}
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{cid}/verdipapirer/formue/{OVER_INT32}",
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/hendelser/{OVER_INT32}/reverser",
            json={"explanation": "Gyldig lang begrunnelse for reversering"},
        ).status_code
        == 422
    )
    assert client.get(f"/api/v1/companies/{cid}/laan/{OVER_INT32}").status_code == 422
    assert client.get(f"/api/v1/companies/{cid}/utbytte/{OVER_INT32}").status_code == 422
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/laan/{OVER_INT32}/hendelser/{OVER_INT32}/reverser",
            json={"explanation": "Gyldig lang begrunnelse for reversering"},
        ).status_code
        == 422
    )

    # Out-of-range int32 body FK IDs -> 422.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/formue",
            json={
                "tax_year": THIS_YEAR,
                "asset_kind": "verdipapir",
                "security_id": OVER_INT32,
                "label": "Test",
                "formue_value": "100.00",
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
                "name": "Banklån",
                "lender_name": "DNB",
                "loan_type": "banklan",
                "repayment_type": "fleksibelt",
                "start_date": f"{THIS_YEAR}-01-01",
                "party_id": OVER_INT32,
            },
        ).status_code
        == 422
    )

    # NUL byte / control char guards -> 422 (never DB 500).
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer",
            json={"security_type": "aksje_norsk", "name": "Equinor\x00ASA", "account_code": "1350"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/verdipapirer/formue",
            json={
                "tax_year": THIS_YEAR,
                "asset_kind": "annet",
                "label": "Eiendom\x00",
                "formue_value": "100.00",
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
                "name": "Lån\x00",
                "lender_name": "Bank",
                "loan_type": "banklan",
                "repayment_type": "fleksibelt",
                "start_date": f"{THIS_YEAR}-01-01",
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
                "fiscal_year": THIS_YEAR,
                "decision_date": f"{THIS_YEAR}-05-01",
                "total_amount": "1000.00",
                "notes": "Notat\x00tekst",
            },
        ).status_code
        == 422
    )

    # Blank from_account on transfer must refuse with 422 (not silently default to 1920).
    blank_tr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/overforing",
        json={
            "occurred_on": f"{THIS_YEAR}-01-10",
            "from_account": "   ",
            "to_account": "1920",
            "amount": "100.00",
        },
    )
    assert blank_tr.status_code == 422


def test_overview_excludes_future_opening_balance_from_prior_year(client: TestClient) -> None:
    """A holding acquired in THIS_YEAR with a THIS_YEAR buy must show 0 book value in PREV_YEAR."""
    company = _make_as_company(client)
    cid = company["id"]

    sec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "Framtid AS",
            "account_code": "1350",
            "quantity": "10",
            "acquisition_cost": "10000.00",
            "acquired_on": f"{THIS_YEAR}-01-05",
        },
    )
    assert sec.status_code == 201, sec.text
    sid = sec.json()["id"]

    buy = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/{sid}/kjop",
        json={
            "event_date": f"{THIS_YEAR}-02-01",
            "quantity": "5",
            "gross_amount": "5000.00",
        },
    )
    assert buy.status_code == 201, buy.text

    ov_prev = client.get(
        f"/api/v1/companies/{cid}/verdipapirer/oversikt", params={"aar": PREV_YEAR}
    )
    assert ov_prev.status_code == 200, ov_prev.text
    recon = next(r for r in ov_prev.json()["gl_reconciliation"] if r["account_number"] == "1350")
    assert Decimal(recon["register_book_value"]) == Decimal("0.00")


def test_loan_whitespace_description_fallback_and_cumulative_overflow_guard(
    client: TestClient,
) -> None:
    """Whitespace-only descriptions fall back to default text; cumulative principal is bounded."""
    company = _make_as_company(client)
    cid = company["id"]

    loan = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan",
        json={
            "name": "Eierlån",
            "lender_name": "Eier AS",
            "loan_type": "aksjonaerlan",
            "repayment_type": "fleksibelt",
            "principal_amount": "900000000000.00",
            "start_date": f"{THIS_YEAR}-01-01",
        },
    )
    assert loan.status_code == 201, loan.text
    lid = loan.json()["id"]

    # Whitespace-only description falls back to default voucher text instead of "".
    dd = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{lid}/utbetaling",
        json={"event_date": f"{THIS_YEAR}-01-02", "description": "   "},
    )
    assert dd.status_code == 201, dd.text

    # Expanding past MAX_MONEY (999_999_999_999.99) is rejected cleanly with 422.
    over_exp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{lid}/utvidelse",
        json={"event_date": f"{THIS_YEAR}-01-03", "amount": "200000000000.00"},
    )
    assert over_exp.status_code == 422

    # Capitalizing interest past MAX_MONEY is rejected cleanly with 422.
    over_int = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/laan/{lid}/renter",
        json={
            "event_date": f"{THIS_YEAR}-01-04",
            "interest_amount": "200000000000.00",
            "settlement_mode": "kapitalisert",
        },
    )
    assert over_int.status_code == 422


def test_domain_closed_company_and_int32_guards(client: TestClient) -> None:
    """Domain mutations refuse closed companies and domain lookups guard out-of-range int32 IDs."""
    company_data = _make_as_company(client)
    cid = company_data["id"]
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def _run() -> None:
        sessions = override()
        db = await sessions.__anext__()
        try:
            company = await db.get(Company, cid)
            assert company is not None

            # Out-of-range int32 IDs raise typed NotFound without hitting Postgres int4 bounds.
            with pytest.raises(OwnedSecurityNotFoundError):
                await vp_service.get_security(db, company=company, security_id=OVER_INT32)
            with pytest.raises(FormueValuationNotFoundError):
                await vp_service.get_formue_valuation(db, company=company, valuation_id=OVER_INT32)
            with pytest.raises(SecurityTransactionNotFoundError):
                await vp_service.reverse_security_transaction(
                    db, company=company, event_id=OVER_INT32, explanation="Gyldig begrunnelse 123"
                )
            with pytest.raises(SecurityTransactionNotFoundError):
                await vp_service.reverse_account_transfer(
                    db, company=company, voucher_id=OVER_INT32, explanation="Gyldig begrunnelse 123"
                )
            with pytest.raises(LoanNotFoundError):
                await laan_service.get_loan_row(db, company=company, loan_id=OVER_INT32)
            with pytest.raises(LoanEventNotFoundError):
                await laan_service.get_loan_event_row(db, company=company, loan_event_id=OVER_INT32)
            with pytest.raises(DividendNotFoundError):
                await laan_service.get_dividend_row(db, company=company, dividend_id=OVER_INT32)
            with pytest.raises(DividendPayoutNotFoundError):
                await laan_service.get_dividend_payout_row(
                    db, company=company, dividend_payout_id=OVER_INT32
                )

            # Sale reversal quantity overflow guard (> MAX_QTY).
            sec = await vp_service.create_security(
                db,
                company=company,
                data=vp_service.SecurityInput(
                    security_type="aksje_norsk", name="BigQty AS", account_code="1350"
                ),
            )
            await vp_service.record_security_purchase(
                db,
                company=company,
                security_id=sec.id,
                data=vp_service.SecurityPurchaseInput(
                    event_date=date(THIS_YEAR, 1, 10),
                    quantity=Decimal("600000000000"),
                    gross_amount=Decimal("1000.00"),
                ),
            )
            _, sale_ev, _ = await vp_service.record_security_sale(
                db,
                company=company,
                security_id=sec.id,
                data=vp_service.SecuritySaleInput(
                    event_date=date(THIS_YEAR, 1, 15),
                    quantity=Decimal("600000000000"),
                    gross_amount=Decimal("1000.00"),
                ),
            )
            await vp_service.record_security_purchase(
                db,
                company=company,
                security_id=sec.id,
                data=vp_service.SecurityPurchaseInput(
                    event_date=date(THIS_YEAR, 1, 20),
                    quantity=Decimal("600000000000"),
                    gross_amount=Decimal("1000.00"),
                ),
            )
            with pytest.raises(InvalidOwnedSecurityError, match="antallet er for stort"):
                await vp_service.reverse_security_transaction(
                    db,
                    company=company,
                    event_id=sale_ev.id,
                    explanation="Forsøk på å reversere salg som ville gitt overflow",
                )

            # Soft-close company -> all domain mutations refuse with CompanyNotFoundError.
            company.closed_at = utc_now()
            await db.flush()

            with pytest.raises(CompanyNotFoundError):
                await vp_service.create_security(
                    db,
                    company=company,
                    data=vp_service.SecurityInput(
                        security_type="aksje_norsk", name="Closed AS", account_code="1350"
                    ),
                )
            with pytest.raises(CompanyNotFoundError):
                await csv_import.import_broker_csv(
                    db,
                    company=company,
                    create_missing_securities=True,
                    rows=[
                        csv_import.BrokerCsvImportRowInput(
                            row_index=1,
                            event_kind="kjop",
                            event_date=date(THIS_YEAR, 1, 10),
                            security_name="Closed AS",
                            quantity=Decimal("1"),
                            gross_amount=Decimal("100.00"),
                        )
                    ],
                )
            with pytest.raises(CompanyNotFoundError):
                await laan_service.create_loan(
                    db,
                    company=company,
                    data=laan_service.LoanCreateInput(
                        name="Stengt lån",
                        lender_name="Bank",
                        loan_type=LoanType.BANKLAN,
                        repayment_type=RepaymentType.FLEKSIBELT,
                        start_date=date(THIS_YEAR, 1, 1),
                    ),
                    created_by_user_id=None,
                )
            with pytest.raises(CompanyNotFoundError):
                await laan_service.create_dividend(
                    db,
                    company=company,
                    data=laan_service.DividendCreateInput(
                        fiscal_year=THIS_YEAR,
                        decision_date=date(THIS_YEAR, 5, 1),
                        kind=DividendKind.ORDINAERT,
                        total_amount=Decimal("1000.00"),
                    ),
                    created_by_user_id=None,
                )
            await db.rollback()
        finally:
            await sessions.aclose()

    assert client.portal is not None
    client.portal.call(_run)
