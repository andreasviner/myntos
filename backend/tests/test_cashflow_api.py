"""End-to-end tests for companies, the cash-flow register and the bilag archive.

The whole stack runs: HTTP, the service layer, the posting engine and SQLite.
That is the point: the arithmetic is already covered by
``test_cashflow_domain``, so what these check is that a payment survives the
round trip as a balanced, immutable, correctly-scoped voucher.
"""

import hashlib
from datetime import date
from typing import Any

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from myntos.domain.ledger import landbruk
from myntos.domain.ledger.cashflow import CashFlowDirection, types_for
from myntos.domain.mva.codes import CodeKind, kind_of
from tests.conftest import PASSWORD, join_company, register, write

ORGNR = "910000004"
OTHER_ORGNR = "910000012"
INVALID_ORGNR = "910000005"

# The smallest thing that is unambiguously a PDF. Validation reads the magic
# number, not the extension or the declared content type.
PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def png_bytes() -> bytes:
    """The smallest thing that sniffs as a PNG (valid header is enough)."""
    return b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


THIS_YEAR = utc_now().year

# Shared Norwegian invoice lines and minimal PDF builder (also used by SAF-T
# attachment tests and the private KI plugin test suite).
INVOICE_LINES = [
    "Telenor Norge AS",
    "Snarøyveien 30",
    "1360 Fornebu",
    f"Org.nr. {OTHER_ORGNR} MVA",
    "FAKTURA",
    "Fakturanummer: 104588",
    f"Fakturadato: 14.03.{THIS_YEAR}",
    f"Forfallsdato: 28.03.{THIS_YEAR}",
    "Kunde: Nordmann Consulting AS",
    "Mobilabonnement mars              798,00",
    "Sum eks. mva                   1 447,00",
    "Mva 25 %                         361,75",
    "Å betale                       1 808,75",
]


def create_company(
    client: TestClient,
    organization_id: int,
    *,
    orgnr: str = ORGNR,
    name: str = "Nordmann Consulting AS",
    vat_registered: bool = True,
) -> dict[str, Any]:
    # Registered by default, because most of what this file tests is how VAT
    # is split. An unregistered company gets no split at all
    # (myntos.domain.ledger.vatstatus), and the tests about that say so.
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": organization_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": THIS_YEAR,
            "vat_registered": vat_registered,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def signed_in_company(client: TestClient, **kwargs: Any) -> dict[str, Any]:
    """Register an account and give it a company to book into."""
    session = register(client, **kwargs)
    organization_id = session["memberships"][0]["organization_id"]
    return create_company(client, organization_id)


def record(
    client: TestClient,
    company_id: int,
    *,
    type_code: str,
    gross_amount: str,
    description: str = "Test",
    occurred_on: str | None = None,
    tax_code: str | None = None,
    payment_method: str = "bank",
    party_id: int | None = None,
) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/cashflow",
        json={
            "type_code": type_code,
            "occurred_on": occurred_on or date(THIS_YEAR, 3, 14).isoformat(),
            "gross_amount": gross_amount,
            "description": description,
            "tax_code": tax_code,
            "payment_method": payment_method,
            "party_id": party_id,
        },
    )


# --- Companies ------------------------------------------------------------------


def test_creating_a_company_seeds_it_ready_to_book_into(client: TestClient) -> None:
    company = signed_in_company(client)
    assert company["orgnr"] == ORGNR
    # A payment posts immediately, which is only possible if the kontoplan, the
    # VAT codes and the financial year were all created with the company.
    assert (
        record(client, company["id"], type_code="varekjop", gross_amount="100.00").status_code
        == 201
    )


def test_orgnr_check_digit_is_verified(client: TestClient) -> None:
    session = register(client)
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": INVALID_ORGNR,
            "name": "Feil AS",
        },
    )
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_orgnr"


def test_the_same_orgnr_twice_in_one_organization_is_rejected(client: TestClient) -> None:
    session = register(client)
    organization_id = session["memberships"][0]["organization_id"]
    create_company(client, organization_id)
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": organization_id, "orgnr": ORGNR, "name": "Igjen AS"},
    )
    assert response.status_code == 409


def test_two_organizations_may_keep_books_for_the_same_orgnr(client: TestClient) -> None:
    """A client can change accountant without the old one blocking the new one."""
    first = register(client, "kari@example.no")
    create_company(client, first["memberships"][0]["organization_id"])
    write(client, "POST", "/api/v1/auth/logout")

    second = register(client, "ola@example.no", full_name="Ola Nordmann")
    company = create_company(client, second["memberships"][0]["organization_id"])
    assert company["orgnr"] == ORGNR


def test_another_organizations_company_is_not_found(client: TestClient) -> None:
    owner = register(client, "kari@example.no")
    company = create_company(client, owner["memberships"][0]["organization_id"])
    write(client, "POST", "/api/v1/auth/logout")

    register(client, "fremmed@example.no", full_name="Fremmed Person")
    assert client.get(f"/api/v1/companies/{company['id']}").status_code == 404
    assert client.get(f"/api/v1/companies/{company['id']}/cashflow").status_code == 404


def test_one_account_lists_every_company_it_keeps_books_for(client: TestClient) -> None:
    """The regnskapsfører case, and what the company picker in the UI is drawn from."""
    session = register(client, "kari@example.no", organization_name="Fjord Regnskap AS")
    organization_id = session["memberships"][0]["organization_id"]
    first = create_company(client, organization_id, orgnr=ORGNR, name="Klient En AS")
    second = create_company(client, organization_id, orgnr=OTHER_ORGNR, name="Klient To AS")

    listed = client.get("/api/v1/companies").json()
    assert {company["orgnr"] for company in listed} == {ORGNR, OTHER_ORGNR}
    # Both reachable on their own, and each with its own set of books: an entry
    # booked in one must not turn up in the other.
    for company in (first, second):
        assert client.get(f"/api/v1/companies/{company['id']}").status_code == 200

    record(client, first["id"], type_code="salg_hoy_sats", gross_amount="1250.00")
    assert client.get(f"/api/v1/companies/{first['id']}/cashflow").json() != []
    assert client.get(f"/api/v1/companies/{second['id']}/cashflow").json() == []


def test_listing_companies_only_shows_your_own(client: TestClient) -> None:
    owner = register(client, "kari@example.no")
    create_company(client, owner["memberships"][0]["organization_id"])
    write(client, "POST", "/api/v1/auth/logout")

    other = register(client, "ola@example.no", full_name="Ola Nordmann")
    create_company(client, other["memberships"][0]["organization_id"], orgnr=OTHER_ORGNR)

    listed = client.get("/api/v1/companies").json()
    assert [company["orgnr"] for company in listed] == [OTHER_ORGNR]


# --- Recording payments ---------------------------------------------------------


def test_money_in_splits_the_gross_amount_into_net_and_vat(client: TestClient) -> None:
    company = signed_in_company(client)
    response = record(
        client,
        company["id"],
        type_code="salg_hoy_sats",
        gross_amount="1250.00",
        description="Faktura 1",
    )
    assert response.status_code == 201, response.text
    entry = response.json()

    assert entry["direction"] == "inn"
    assert entry["gross_amount"] == "1250.00"
    assert entry["net_amount"] == "1000.00"
    assert entry["vat_amount"] == "250.00"
    assert entry["account_number"] == "3000"
    assert entry["tax_code"] == "3"
    assert entry["voucher_no"] == f"{THIS_YEAR}-0001"


def test_money_out_books_to_the_cost_account(client: TestClient) -> None:
    company = signed_in_company(client)
    entry = record(client, company["id"], type_code="kontorrekvisita", gross_amount="625.00").json()

    assert entry["direction"] == "ut"
    assert entry["net_amount"] == "500.00"
    assert entry["vat_amount"] == "125.00"
    assert entry["account_number"] == "6800"
    assert entry["tax_code"] == "1"


def test_a_refund_reduces_the_cost_and_takes_the_deduction_back(client: TestClient) -> None:
    """Money in that is not income, which the account number alone cannot say.

    A refund goes back to the account the purchase came from, so the cost goes
    down rather than turnover going up, and the VAT on it is the deduction
    returning rather than tax owed on a sale. Booked as "Salg med 25 % mva" the
    eBay refund would have reported 5 253 kroner of output VAT on a purchase
    that was cancelled.
    """
    company = signed_in_company(client)
    purchase = record(client, company["id"], type_code="varekjop", gross_amount="1250.00").json()
    assert purchase["vat_amount"] == "250.00"

    refund = record(
        client,
        company["id"],
        type_code="refusjon_varekjop",
        gross_amount="1250.00",
        description="Refundert av leverandøren",
    ).json()

    # Money in, and on the same account as the purchase it undoes.
    assert refund["direction"] == "inn"
    assert refund["account_number"] == "4000"
    assert refund["net_amount"] == "1000.00"
    assert refund["vat_amount"] == "250.00"
    assert refund["tax_code"] == "1"

    # The deduction is gone, and nothing is owed: 2710 was credited, not 2700.
    summary = client.get(f"/api/v1/companies/{company['id']}/cashflow/summary").json()
    assert summary["input_vat"] == "0.00"
    assert summary["output_vat"] == "0.00"


def test_a_kreditnota_reduces_the_sale_and_gives_the_output_vat_back(
    client: TestClient,
) -> None:
    """Money out that is not a cost, which is the refund case in reverse.

    A cancelled sale has to leave turnover and take its output VAT with it. The
    old rule picked the VAT account off the bank's direction (money out meant
    2710), so a kreditnota claimed a deduction on goods the company had sold
    while leaving the 250 kroner it charged the customer standing as tax owed.
    Both halves are wrong by the same amount, so the summary is the test.
    """
    company = signed_in_company(client)
    sale = record(client, company["id"], type_code="salg_hoy_sats", gross_amount="1250.00").json()
    assert sale["vat_amount"] == "250.00"

    note = record(
        client,
        company["id"],
        type_code="kreditnota_salg_hoy_sats",
        gross_amount="1250.00",
        description="Kreditnota 1, kunden returnerte varen",
    ).json()

    # Money out, and on the same account as the sale it undoes.
    assert note["direction"] == "ut"
    assert note["account_number"] == "3000"
    assert note["net_amount"] == "1000.00"
    assert note["vat_amount"] == "250.00"
    assert note["tax_code"] == "3"

    # Nothing owed and no deduction invented: 2700 was debited, not 2710.
    summary = client.get(f"/api/v1/companies/{company['id']}/cashflow/summary").json()
    assert summary["output_vat"] == "0.00"
    assert summary["input_vat"] == "0.00"


def test_every_sales_category_has_a_kreditnota_that_matches_it(client: TestClient) -> None:
    """The mirror of the refund catalogue, and derived for the same reason."""
    register(client)
    catalogue = client.get("/api/v1/cashflow/types").json()
    by_code = {entry["code"]: entry for entry in catalogue["types"]}

    notes = {code: entry for code, entry in by_code.items() if code.startswith("kreditnota_")}
    assert len(notes) == 7
    for code, entry in notes.items():
        sale = by_code[code.removeprefix("kreditnota_")]
        assert entry["direction"] == "ut"
        assert sale["direction"] == "inn"
        assert entry["account_number"] == sale["account_number"]
        assert entry["default_tax_code"] == sale["default_tax_code"]
        assert entry["reverses"] == sale["code"]


def test_settling_a_filed_mva_melding_is_not_a_new_cost(client: TestClient) -> None:
    """Paying the MVA-melding moves the debt, not the result or a new deduction.

    Before 2740 existed the only categories that fitted were a cost, which
    deducts VAT already deducted, or a private withdrawal, which turns the
    company's tax into the owner's spending money.
    """
    company = signed_in_company(client)
    entry = record(
        client,
        company["id"],
        type_code="mva_oppgjor",
        gross_amount="12500.00",
        description="Mva-melding 3. termin",
    ).json()

    assert entry["account_number"] == "2740"
    assert entry["net_amount"] == "12500.00"
    assert entry["vat_amount"] == "0.00"

    summary = client.get(f"/api/v1/companies/{company['id']}/cashflow/summary").json()
    assert summary["input_vat"] == "0.00"
    assert summary["output_vat"] == "0.00"


def test_a_loan_and_its_instalments_never_reach_the_result(client: TestClient) -> None:
    """Borrowed money is not income and repaying it is not a cost.

    Both legs land on 2220, so drawing 50 000 and repaying 5 000 of it leaves
    45 000 of debt and nothing at all in the income statement. Booked as income
    and cost the same 5 000 would be deducted twice: once when the loan bought
    something and again when it was paid back.
    """
    company = signed_in_company(client)
    drawn = record(client, company["id"], type_code="laneopptak", gross_amount="50000.00").json()
    repaid = record(client, company["id"], type_code="avdrag_lan", gross_amount="5000.00").json()

    assert drawn["account_number"] == "2220"
    assert repaid["account_number"] == "2220"
    assert (drawn["vat_amount"], repaid["vat_amount"]) == ("0.00", "0.00")


def test_every_cost_category_has_a_refund_that_matches_it(client: TestClient) -> None:
    """Derived, not written out, so the two cannot drift apart.

    A refund booked to a different account than its purchase leaves both the
    cost and the deduction overstated, and nothing in the books says so.
    """
    register(client)
    catalogue = client.get("/api/v1/cashflow/types").json()
    by_code = {entry["code"]: entry for entry in catalogue["types"]}

    refunds = {code: entry for code, entry in by_code.items() if code.startswith("refusjon_")}
    # Seventeen since border VAT got a category of its own: Tolletaten does pay
    # import VAT back, on goods returned or over-declared, and that refund
    # reduces the deduction exactly like any other.
    assert len(refunds) == 17
    for code, entry in refunds.items():
        cost = by_code[code.removeprefix("refusjon_")]
        assert entry["direction"] == "inn"
        assert cost["direction"] == "ut"
        assert entry["account_number"] == cost["account_number"]
        assert entry["default_tax_code"] == cost["default_tax_code"]
        # Sent so the form can group them apart from the ways of earning money.
        assert entry["reverses"] == cost["code"]
        assert cost["reverses"] is None

    # Payroll is left out on purpose: money back on wages is refusjon av
    # sykepenger, which belongs on its own income account and not as a credit
    # to 5000. Equity already has its own money-in twin.
    assert "refusjon_lonn" not in by_code
    assert "refusjon_arbeidsgiveravgift" not in by_code
    assert "refusjon_privatuttak" not in by_code


def test_a_type_without_vat_books_the_whole_amount(client: TestClient) -> None:
    company = signed_in_company(client)
    entry = record(client, company["id"], type_code="lonn", gross_amount="30000.00").json()

    assert entry["net_amount"] == "30000.00"
    assert entry["vat_amount"] == "0.00"
    assert entry["tax_code"] == "0"


def test_the_default_vat_code_can_be_overridden(client: TestClient) -> None:
    """Rented premises without VAT: the note on the type says to expect this."""
    company = signed_in_company(client)
    entry = record(
        client, company["id"], type_code="husleie", gross_amount="10000.00", tax_code="0"
    ).json()

    assert entry["tax_code"] == "0"
    assert entry["vat_amount"] == "0.00"


def test_cash_payments_use_the_cash_account(client: TestClient) -> None:
    company = signed_in_company(client)
    entry = record(
        client,
        company["id"],
        type_code="reise",
        gross_amount="450.00",
        payment_method="kontant",
    ).json()
    assert entry["payment_account"] == "1900"


def test_voucher_numbers_are_sequential(client: TestClient) -> None:
    company = signed_in_company(client)
    numbers = [
        record(client, company["id"], type_code="varekjop", gross_amount="100.00").json()[
            "voucher_no"
        ]
        for _ in range(3)
    ]
    assert numbers == [f"{THIS_YEAR}-000{n}" for n in (1, 2, 3)]


def test_an_unknown_type_is_refused(client: TestClient) -> None:
    company = signed_in_company(client)
    response = record(client, company["id"], type_code="pengevask", gross_amount="100.00")
    assert response.status_code == 422
    assert response.json()["code"] == "unknown_cash_flow_type"


def test_an_unknown_vat_code_is_refused(client: TestClient) -> None:
    company = signed_in_company(client)
    response = record(
        client, company["id"], type_code="varekjop", gross_amount="100.00", tax_code="99"
    )
    assert response.status_code == 422
    assert response.json()["code"] == "unknown_tax_code"


def test_a_date_before_the_first_financial_year_is_refused(client: TestClient) -> None:
    """The seeded VAT rates are not claimed to hold before the books start."""
    company = signed_in_company(client)
    response = record(
        client,
        company["id"],
        type_code="varekjop",
        gross_amount="100.00",
        occurred_on=date(THIS_YEAR - 3, 6, 1).isoformat(),
    )
    assert response.status_code == 422
    assert response.json()["code"] == "period_outside_books"


def test_a_later_year_opens_itself(client: TestClient) -> None:
    company = signed_in_company(client)
    response = record(
        client,
        company["id"],
        type_code="varekjop",
        gross_amount="100.00",
        occurred_on=date(THIS_YEAR + 1, 2, 1).isoformat(),
    )
    assert response.status_code == 201
    assert response.json()["voucher_no"] == f"{THIS_YEAR + 1}-0001"


def test_a_zero_amount_is_refused(client: TestClient) -> None:
    company = signed_in_company(client)
    assert (
        record(client, company["id"], type_code="varekjop", gross_amount="0.00").status_code == 422
    )


# --- Listing and summary --------------------------------------------------------


def test_the_register_lists_what_was_recorded(client: TestClient) -> None:
    company = signed_in_company(client)
    record(client, company["id"], type_code="salg_hoy_sats", gross_amount="1250.00")
    record(client, company["id"], type_code="varekjop", gross_amount="500.00")

    entries = client.get(f"/api/v1/companies/{company['id']}/cashflow").json()
    assert len(entries) == 2
    assert {entry["direction"] for entry in entries} == {"inn", "ut"}
    assert all(entry["type_label"] for entry in entries)


def test_the_summary_adds_up(client: TestClient) -> None:
    company = signed_in_company(client)
    record(client, company["id"], type_code="salg_hoy_sats", gross_amount="1250.00")
    record(client, company["id"], type_code="salg_hoy_sats", gross_amount="2500.00")
    record(client, company["id"], type_code="kontorrekvisita", gross_amount="625.00")

    summary = client.get(f"/api/v1/companies/{company['id']}/cashflow/summary").json()
    assert summary["total_in"] == "3750.00"
    assert summary["total_out"] == "625.00"
    assert summary["net"] == "3125.00"
    assert summary["entry_count"] == 3
    assert summary["output_vat"] == "750.00"
    assert summary["input_vat"] == "125.00"
    # What would be owed to Skatteetaten for the period.
    assert summary["vat_position"] == "625.00"
    assert summary["cash_position"] == "3125.00"


def test_the_summary_breaks_down_by_type(client: TestClient) -> None:
    company = signed_in_company(client)
    record(client, company["id"], type_code="salg_hoy_sats", gross_amount="1000.00")
    record(client, company["id"], type_code="lonn", gross_amount="4000.00")

    summary = client.get(f"/api/v1/companies/{company['id']}/cashflow/summary").json()
    by_type = {item["type_code"]: item for item in summary["by_type"]}
    assert by_type["lonn"]["total"] == "4000.00"
    assert by_type["lonn"]["direction"] == "ut"
    assert by_type["salg_hoy_sats"]["type_label"] == "Salg med 25 % mva"


def test_the_summary_is_scoped_to_the_financial_year(client: TestClient) -> None:
    company = signed_in_company(client)
    record(client, company["id"], type_code="salg_hoy_sats", gross_amount="1000.00")
    record(
        client,
        company["id"],
        type_code="salg_hoy_sats",
        gross_amount="8000.00",
        occurred_on=date(THIS_YEAR + 1, 1, 5).isoformat(),
    )

    this_year = client.get(
        f"/api/v1/companies/{company['id']}/cashflow/summary?financial_year={THIS_YEAR}"
    ).json()
    assert this_year["total_in"] == "1000.00"
    # The bank balance is a position, not a movement: it spans both years.
    assert this_year["cash_position"] == "9000.00"


# --- Corrections ----------------------------------------------------------------


def test_a_reversal_nets_the_entry_out(client: TestClient) -> None:
    company = signed_in_company(client)
    entry = record(client, company["id"], type_code="salg_hoy_sats", gross_amount="1250.00").json()

    response = write(
        client, "POST", f"/api/v1/companies/{company['id']}/cashflow/{entry['id']}/reversal"
    )
    assert response.status_code == 201, response.text
    reversal = response.json()
    assert reversal["is_reversal"] is True
    assert reversal["direction"] == "ut"
    assert reversal["gross_amount"] == "1250.00"

    summary = client.get(f"/api/v1/companies/{company['id']}/cashflow/summary").json()
    assert summary["net"] == "0.00"
    assert summary["output_vat"] == "0.00"


def test_an_entry_cannot_be_reversed_twice(client: TestClient) -> None:
    company = signed_in_company(client)
    entry = record(client, company["id"], type_code="varekjop", gross_amount="100.00").json()
    url = f"/api/v1/companies/{company['id']}/cashflow/{entry['id']}/reversal"

    assert write(client, "POST", url).status_code == 201
    second = write(client, "POST", url)
    assert second.status_code == 409
    assert second.json()["code"] == "already_reversed"


def test_a_reversed_entry_says_so_in_the_listing(client: TestClient) -> None:
    company = signed_in_company(client)
    entry = record(client, company["id"], type_code="varekjop", gross_amount="100.00").json()
    write(client, "POST", f"/api/v1/companies/{company['id']}/cashflow/{entry['id']}/reversal")

    entries = {e["id"]: e for e in client.get(f"/api/v1/companies/{company['id']}/cashflow").json()}
    assert entries[entry["id"]]["reversed_by_id"] is not None


def test_reversing_a_voucher_from_another_company_is_not_found(client: TestClient) -> None:
    session = register(client)
    organization_id = session["memberships"][0]["organization_id"]
    first = create_company(client, organization_id)
    second = create_company(client, organization_id, orgnr=OTHER_ORGNR, name="Andre AS")
    entry = record(client, first["id"], type_code="varekjop", gross_amount="100.00").json()

    response = write(
        client, "POST", f"/api/v1/companies/{second['id']}/cashflow/{entry['id']}/reversal"
    )
    assert response.status_code == 404


# --- Who entered it -------------------------------------------------------------


def sign_in(client: TestClient, email: str) -> None:
    """Become an account that already exists: ``join_company`` left us as the
    invitee, and some of these tests have to read the register as the owner."""
    write(client, "POST", "/api/v1/auth/logout")
    response = write(
        client, "POST", "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text


def listing(client: TestClient, company_id: int) -> dict[int, Any]:
    """The register keyed by voucher id, which is how these tests read it."""
    response = client.get(f"/api/v1/companies/{company_id}/cashflow")
    assert response.status_code == 200, response.text
    return {entry["id"]: entry for entry in response.json()}


def test_an_entry_names_the_person_who_recorded_it(client: TestClient) -> None:
    company = signed_in_company(client, email="kari@example.no", full_name="Kari Nordmann")
    entry = record(client, company["id"], type_code="varekjop", gross_amount="100.00").json()

    assert entry["created_by_name"] == "Kari Nordmann"
    assert entry["created_by_id"] is not None
    # And the same answer when read back, not only in the echo of the write.
    assert listing(client, company["id"])[entry["id"]]["created_by_name"] == "Kari Nordmann"


def test_two_colleagues_entries_are_told_apart(client: TestClient) -> None:
    """The whole reason the column exists: one journal, two people writing in it."""
    owner = register(client, "kari@example.no", full_name="Kari Nordmann")
    company = create_company(client, owner["memberships"][0]["organization_id"])
    mine = record(client, company["id"], type_code="varekjop", gross_amount="100.00").json()

    join_company(client, company["id"], email="ola@example.no", full_name="Ola Nordmann")
    theirs = record(client, company["id"], type_code="varekjop", gross_amount="200.00").json()

    entries = listing(client, company["id"])
    assert entries[mine["id"]]["created_by_name"] == "Kari Nordmann"
    assert entries[theirs["id"]]["created_by_name"] == "Ola Nordmann"
    assert entries[mine["id"]]["created_by_id"] != entries[theirs["id"]]["created_by_id"]


def test_a_reversal_names_whoever_undid_it_not_whoever_booked_it(client: TestClient) -> None:
    """The two are different people often enough that copying would misattribute."""
    owner = register(client, "kari@example.no", full_name="Kari Nordmann")
    company = create_company(client, owner["memberships"][0]["organization_id"])
    entry = record(client, company["id"], type_code="varekjop", gross_amount="100.00").json()

    join_company(client, company["id"], email="ola@example.no", full_name="Ola Nordmann")
    reversal = write(
        client, "POST", f"/api/v1/companies/{company['id']}/cashflow/{entry['id']}/reversal"
    ).json()

    assert reversal["created_by_name"] == "Ola Nordmann"
    entries = listing(client, company["id"])
    assert entries[entry["id"]]["created_by_name"] == "Kari Nordmann"


def test_a_correction_names_whoever_corrected_it(client: TestClient) -> None:
    """All three vouchers are attributed, and the two new ones to the corrector."""
    owner = register(client, "kari@example.no", full_name="Kari Nordmann")
    company = create_company(client, owner["memberships"][0]["organization_id"])
    entry = record(client, company["id"], type_code="varekjop", gross_amount="100.00").json()

    join_company(client, company["id"], email="ola@example.no", full_name="Ola Nordmann")
    corrected = write(
        client,
        "PUT",
        f"/api/v1/companies/{company['id']}/cashflow/{entry['id']}",
        json={
            "type_code": "varekjop",
            "occurred_on": date(THIS_YEAR, 3, 14).isoformat(),
            "gross_amount": "125.00",
            "description": "Rettet",
            "tax_code": None,
            "payment_method": "bank",
            "party_id": None,
        },
    ).json()

    assert corrected["created_by_name"] == "Ola Nordmann"
    entries = listing(client, company["id"])
    assert entries[entry["id"]]["created_by_name"] == "Kari Nordmann"
    # The reversal the correction posted is Ola's too, so a reader can see that
    # one person made the entry and another decided it was wrong.
    reversal_id = entries[entry["id"]]["reversed_by_id"]
    assert entries[reversal_id]["created_by_name"] == "Ola Nordmann"


def test_an_entry_still_names_a_colleague_who_has_since_left(client: TestClient) -> None:
    """Removing somebody's access does not unsay what they did.

    The membership is what decides who may open the books; the entry records who
    wrote in them. Dropping the name along with the access would leave the
    register unable to answer "who booked this" for exactly the person somebody
    is asking about.
    """
    owner = register(client, "kari@example.no", full_name="Kari Nordmann")
    company = create_company(client, owner["memberships"][0]["organization_id"])
    colleague = join_company(
        client, company["id"], email="ola@example.no", full_name="Ola Nordmann"
    )
    entry = record(client, company["id"], type_code="varekjop", gross_amount="100.00").json()

    sign_in(client, "kari@example.no")
    removed = write(
        client,
        "DELETE",
        f"/api/v1/companies/{company['id']}/members/{colleague['user']['id']}",
    )
    assert removed.status_code == 204, removed.text

    assert listing(client, company["id"])[entry["id"]]["created_by_name"] == "Ola Nordmann"


# --- Bilag documents ------------------------------------------------------------


def upload(client: TestClient, company_id: int, voucher_id: int, content: bytes, name: str) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/cashflow/{voucher_id}/dokument",
        files={"file": (name, content, "application/pdf")},
    )


def test_the_register_is_told_what_each_attachment_actually_is(client: TestClient) -> None:
    """The badge beside a filed document names its kind, and it has to be true.

    Nine screenshots of an AliExpress order came back labelled "PDF 394 kB" and
    so on, because the badge was a constant and the response carried no type at
    all. The archive is the part of this that has to be right in five years.
    """
    company = signed_in_company(client)
    entry = record(client, company["id"], type_code="varekjop", gross_amount="100.00").json()

    upload(client, company["id"], entry["id"], PDF_BYTES, "kvittering.pdf")
    upload(client, company["id"], entry["id"], png_bytes(), "skjermbilde.png")

    listed = client.get(f"/api/v1/companies/{company['id']}/cashflow").json()
    kinds = {row["filename"]: row["content_type"] for row in listed[0]["attachments"]}
    assert kinds == {"kvittering.pdf": "application/pdf", "skjermbilde.png": "image/png"}


def test_a_pdf_can_be_attached_and_read_back(client: TestClient) -> None:
    company = signed_in_company(client)
    entry = record(client, company["id"], type_code="varekjop", gross_amount="100.00").json()

    response = upload(client, company["id"], entry["id"], PDF_BYTES, "kvittering.pdf")
    assert response.status_code == 201, response.text
    attachment = response.json()
    assert attachment["filename"] == "kvittering.pdf"
    assert attachment["content_type"] == "application/pdf"
    assert attachment["byte_size"] == len(PDF_BYTES)

    download = client.get(f"/api/v1/companies/{company['id']}/dokument/{attachment['id']}")
    assert download.status_code == 200
    assert download.content == PDF_BYTES
    # Never inline: the bytes came from a user.
    assert download.headers["content-disposition"].startswith("attachment;")


def test_an_attached_document_shows_up_on_the_entry(client: TestClient) -> None:
    company = signed_in_company(client)
    entry = record(client, company["id"], type_code="varekjop", gross_amount="100.00").json()
    upload(client, company["id"], entry["id"], PDF_BYTES, "bilag.pdf")

    listed = client.get(f"/api/v1/companies/{company['id']}/cashflow").json()
    assert len(listed[0]["attachments"]) == 1


def test_a_file_that_is_not_a_pdf_is_refused(client: TestClient) -> None:
    """The magic number decides, not the declared content type."""
    company = signed_in_company(client)
    entry = record(client, company["id"], type_code="varekjop", gross_amount="100.00").json()

    response = upload(client, company["id"], entry["id"], b"MZ\x90\x00 not a pdf", "faktura.pdf")
    assert response.status_code == 415
    assert response.json()["code"] == "unsupported_document"


def test_a_dangerous_filename_is_neutralised(client: TestClient) -> None:
    company = signed_in_company(client)
    entry = record(client, company["id"], type_code="varekjop", gross_amount="100.00").json()

    attachment = upload(
        client, company["id"], entry["id"], PDF_BYTES, '../../etc/pas"swd.pdf'
    ).json()
    assert "/" not in attachment["filename"]
    assert '"' not in attachment["filename"]


def test_another_organizations_document_is_not_reachable(client: TestClient) -> None:
    owner = register(client, "kari@example.no")
    company = create_company(client, owner["memberships"][0]["organization_id"])
    entry = record(client, company["id"], type_code="varekjop", gross_amount="100.00").json()
    attachment = upload(client, company["id"], entry["id"], PDF_BYTES, "bilag.pdf").json()
    write(client, "POST", "/api/v1/auth/logout")

    stranger = register(client, "fremmed@example.no", full_name="Fremmed Person")
    own = create_company(client, stranger["memberships"][0]["organization_id"], orgnr=OTHER_ORGNR)
    # Both the stranger's own company id and the real one must fail.
    assert (
        client.get(f"/api/v1/companies/{own['id']}/dokument/{attachment['id']}").status_code == 404
    )
    assert (
        client.get(f"/api/v1/companies/{company['id']}/dokument/{attachment['id']}").status_code
        == 404
    )


# --- Reading a faktura ----------------------------------------------------------


def text_pdf(lines: list[str]) -> bytes:
    """A one-page PDF whose text layer holds ``lines``.

    Written out by hand rather than with a PDF library: the point of these tests
    is that an ordinary invoice survives the round trip through pypdf, and a
    generator from the same ecosystem would prove less than it appears to.
    WinAnsi encoding, so ``Å`` and ``ø`` come back as themselves.
    """
    drawn = ["BT", "/F1 11 Tf", "14 TL", "40 800 Td"]
    for line in lines:
        escaped = line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        drawn.append(f"({escaped}) Tj T*")
    drawn.append("ET")
    stream = "\n".join(drawn).encode("cp1252")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"

    start_xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start_xref}\n%%EOF\n"
    ).encode()
    return bytes(out)


# --- Permissions ----------------------------------------------------------------


def test_a_viewer_may_read_the_register_but_not_add_to_it(client: TestClient) -> None:
    owner = register(client, "kari@example.no")
    organization_id = owner["memberships"][0]["organization_id"]
    company = create_company(client, organization_id)

    join_company(client, company["id"], email="viewer@example.no", role="viewer")

    assert client.get(f"/api/v1/companies/{company['id']}/cashflow").status_code == 200
    denied = record(client, company["id"], type_code="varekjop", gross_amount="100.00")
    assert denied.status_code == 403
    assert denied.json()["code"] == "permission_denied"


def test_an_invited_colleague_cannot_add_books_to_the_account(client: TestClient) -> None:
    """Being asked to help with one company is not a key to the account.

    Setting up a set of books is an administrative act on an *account*, and an
    invitation grants access to one company and nothing else: no membership of
    the sender's account, so no way to add a second company to it. 404 rather
    than 403, because a non-member is told nothing about whether the account
    exists.
    """
    owner = register(client, "kari@example.no")
    organization_id = owner["memberships"][0]["organization_id"]
    company = create_company(client, organization_id)

    join_company(client, company["id"], email="medlem@example.no", role="member")

    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": organization_id, "orgnr": ORGNR, "name": "Snik AS"},
    )
    assert response.status_code == 404


def test_the_register_needs_a_session(client: TestClient) -> None:
    assert client.get("/api/v1/companies").status_code == 401
    assert client.get("/api/v1/cashflow/types").status_code == 401


def test_the_catalogue_lists_types_with_their_notes(client: TestClient) -> None:
    register(client)
    catalogue = client.get("/api/v1/cashflow/types").json()

    assert catalogue["max_attachment_bytes"] == 25 * 1024 * 1024
    assert {entry["direction"] for entry in catalogue["types"]} == {"inn", "ut"}
    assert all(entry["note"] for entry in catalogue["types"])
    assert any(code["code"] == "3" for code in catalogue["tax_codes"])


def test_every_category_proposes_a_vat_code_from_its_own_side(client: TestClient) -> None:
    """The form shows a category only its own side's codes, so its default must be one.

    Once a category is chosen, «Mva-kode» on /kontantstrom/ hides the codes for
    the other side of the trade: a purchase sees input VAT and reverse charge,
    a sale output VAT, and 0 is in both. The list was 27 codes long, which is
    the reason. A category whose default sat on the other side would be
    proposed a code its own list does not show. Checked over the farm's
    categories too, since the company catalogue below has none of them.
    """
    company = signed_in_company(client)
    catalogue = client.get(f"/api/v1/companies/{company['id']}/cashflow/types").json()
    kinds = {code["code"]: code["kind"] for code in catalogue["tax_codes"]}
    assert kinds["0"] is None
    assert (kinds["3"], kinds["1"], kinds["86"]) == ("utgaaende", "inngaaende", "omvendt")
    by_code = {entry["code"]: entry for entry in catalogue["types"]}
    # A refund is money in on a purchase: its codes are the purchase's.
    assert by_code["refusjon_husleie"]["direction"] == "inn"
    assert by_code["refusjon_husleie"]["books_as"] == "ut"

    for entry in types_for(segments=frozenset({landbruk.SEGMENT})):
        kind = kind_of(entry.default_tax_code)
        if kind is None:
            continue
        sale = entry.books_as is CashFlowDirection.INN
        assert (kind is CodeKind.UTGAAENDE) == sale, entry.code


def test_the_switch_is_on_by_default_and_survives_a_round_trip(client: TestClient) -> None:
    company = signed_in_company(client)
    assert company["ki_enabled"] is True

    off = write(
        client, "PATCH", f"/api/v1/companies/{company['id']}", json={"ki_enabled": False}
    ).json()
    assert off["ki_enabled"] is False

    # An unrelated edit leaves it alone, which is the whole contract of PATCH
    # here: a field nobody mentioned is a field nobody changed.
    renamed = write(
        client, "PATCH", f"/api/v1/companies/{company['id']}", json={"name": "Nytt navn AS"}
    ).json()
    assert renamed["ki_enabled"] is False


# --- Editing a posted entry ------------------------------------------------------


def test_editing_an_entry_reverses_it_and_posts_the_correction(client: TestClient) -> None:
    """What the user sees as an edit, and what the ledger keeps.

    The case this exists for: a purchase booked with 25 % inngående mva that
    carried none, because it came from a foreign seller in a foreign currency.
    That is not a payment to undo, it is a payment to record correctly, and
    "25 %" is not a field to overwrite: it decides whether the entry has a line
    on 2710 at all, and 2710 is what the MVA-melding aggregates.
    """
    company = signed_in_company(client)
    original = record(
        client,
        company["id"],
        type_code="inventar",
        gross_amount="27108.49",
        description="Ordre 10-15068-44333, Apple Mac Studio",
    ).json()
    assert original["vat_amount"] == "5421.70"
    assert original["net_amount"] == "21686.79"

    corrected = write(
        client,
        "PUT",
        f"/api/v1/companies/{company['id']}/cashflow/{original['id']}",
        json={
            "type_code": "inventar",
            "occurred_on": original["occurred_on"],
            "gross_amount": "27108.49",
            "description": "Ordre 10-15068-44333, Apple Mac Studio",
            # "0: Ingen merverdiavgiftsbehandling". Not None, which means
            # "use the type default" and would put the 25 % straight back.
            "tax_code": "0",
            "payment_method": "bank",
            "party_id": None,
        },
    )
    assert corrected.status_code == 201, corrected.text
    fixed = corrected.json()
    assert fixed["vat_amount"] == "0.00"
    assert fixed["net_amount"] == "27108.49"

    entries = client.get(f"/api/v1/companies/{company['id']}/cashflow").json()
    by_voucher = {entry["voucher_no"]: entry for entry in entries}
    # All three, which is the point: the original, the proof it was undone, and
    # the right one. An auditor can follow the correction rather than find a
    # number that quietly changed.
    assert len(by_voucher) == 3
    assert by_voucher[original["voucher_no"]]["reversed_by_id"] is not None
    assert sum(entry["is_reversal"] for entry in entries) == 1
    # And the third link, which is what lets the three be read back as one
    # correction. Without it the replacement is indistinguishable from an
    # unrelated payment posted the same day, and the register can only pair
    # them by guessing from dates and amounts.
    assert fixed["corrects_id"] == original["id"]
    assert by_voucher[original["voucher_no"]]["corrects_id"] is None
    assert [e["corrects_id"] for e in entries if e["is_reversal"]] == [None]
    # The VAT the books claim is now zero: the reversal cancels the 5 421,70 the
    # first posting put on 2710, and the correction adds none back.
    summary = client.get(f"/api/v1/companies/{company['id']}/cashflow/summary").json()
    assert summary["input_vat"] == "0.00"


def test_an_entry_cannot_be_edited_twice(client: TestClient) -> None:
    """The second attempt finds an entry that is already reversed.

    Worth pinning because the form offers "Rediger" per row and a stale page is
    one back-button away from sending the same edit again. The guard is the
    unique index on the reversal link, not the interface.
    """
    company = signed_in_company(client)
    original = record(client, company["id"], type_code="varekjop", gross_amount="500.00").json()
    payload = {
        "type_code": "varekjop",
        "occurred_on": original["occurred_on"],
        "gross_amount": "600.00",
        "description": "Rettet",
        "tax_code": None,
        "payment_method": "bank",
        "party_id": None,
    }
    path = f"/api/v1/companies/{company['id']}/cashflow/{original['id']}"
    assert write(client, "PUT", path, json=payload).status_code == 201
    assert write(client, "PUT", path, json=payload).status_code == 409


def test_correcting_a_correction_chains_back_to_the_first_entry(client: TestClient) -> None:
    """Rettings can be rettet, and the trail has to survive it.

    The entry that is already reversed cannot be edited again, but the
    replacement can: it is an ordinary posted voucher. Each correction points
    at the one before it, so the register can walk the chain back and show five
    vouchers as one line rather than as three separate payments plus a pair.

    No unique index on the correction link, unlike the reversal one, and this is
    why: the same chain would violate it at the second step if there were.
    """
    company = signed_in_company(client)
    first = record(client, company["id"], type_code="varekjop", gross_amount="500.00").json()

    def correct(voucher_id: int, amount: str) -> dict[str, Any]:
        response = write(
            client,
            "PUT",
            f"/api/v1/companies/{company['id']}/cashflow/{voucher_id}",
            json={
                "type_code": "varekjop",
                "occurred_on": first["occurred_on"],
                "gross_amount": amount,
                "description": f"Rettet til {amount}",
                "tax_code": None,
                "payment_method": "bank",
                "party_id": None,
            },
        )
        assert response.status_code == 201, response.text
        return dict(response.json())

    second = correct(int(first["id"]), "600.00")
    third = correct(int(second["id"]), "700.00")

    assert second["corrects_id"] == first["id"]
    assert third["corrects_id"] == second["id"]

    entries = client.get(f"/api/v1/companies/{company['id']}/cashflow").json()
    # Five vouchers: three postings and the two reversals between them.
    assert len(entries) == 5
    assert sum(entry["is_reversal"] for entry in entries) == 2
    # Only the last one is still standing, and it is the only one the register
    # shows without being asked.
    live = [
        entry for entry in entries if not entry["is_reversal"] and entry["reversed_by_id"] is None
    ]
    assert [entry["id"] for entry in live] == [third["id"]]


def test_a_correction_is_not_counted_three_times_in_the_years_figures(
    client: TestClient,
) -> None:
    """The overview after an edit, which is where this went wrong in the wild.

    Reproduces the reported case exactly: a 27 108,49 kroner import booked with
    25 % inngående mva it never carried, corrected to innførsel uten
    fradragsrett, plus one small unrelated purchase.

    Before the fix the front page read *inn i år 27 108,49* for a company that
    had been paid nothing all year. Reversing a purchase debits the bank, so
    the reversal looked exactly like income, and the same purchase appeared in
    *ut i år* twice. Only the net was right, because the pair does genuinely
    cancel, which is precisely what makes the error easy to miss.
    """
    company = signed_in_company(client)
    original = record(
        client,
        company["id"],
        type_code="inventar",
        gross_amount="27108.49",
        description="Apple Mac Studio",
    ).json()
    record(client, company["id"], type_code="varekjop", gross_amount="48.86").json()

    corrected = write(
        client,
        "PUT",
        f"/api/v1/companies/{company['id']}/cashflow/{original['id']}",
        json={
            "type_code": "driftsmiddel",
            "occurred_on": original["occurred_on"],
            "gross_amount": "27108.49",
            "description": "Apple Mac Studio",
            "tax_code": "82",
            "payment_method": "bank",
            "party_id": None,
        },
    )
    assert corrected.status_code == 201, corrected.text

    # Four vouchers in the ledger; two payments actually happened.
    assert len(client.get(f"/api/v1/companies/{company['id']}/cashflow").json()) == 4

    summary = client.get(f"/api/v1/companies/{company['id']}/cashflow/summary").json()
    assert summary["total_in"] == "0.00"
    assert summary["total_out"] == "27157.35"
    assert summary["net"] == "-27157.35"
    assert summary["entry_count"] == 2
    assert summary["cash_position"] == "-27157.35"
    # The purchase is one line under one type, not two lines that disagree.
    assert [(t["type_code"], t["total"]) for t in summary["by_type"]] == [
        ("driftsmiddel", "27108.49"),
        ("varekjop", "48.86"),
    ]
    # 6 777,12 owed on the import with no deduction against it, less the 9,77
    # inngående mva on the small purchase. The reversal cancelled the 5 421,70
    # the first posting had wrongly claimed on 2710.
    assert summary["output_vat"] == "6777.12"
    assert summary["input_vat"] == "9.77"
    assert summary["vat_position"] == "6767.35"


def test_a_failed_correction_leaves_the_original_alone(client: TestClient) -> None:
    """The reason the reversal and the replacement are one request.

    Two calls from the browser can be interrupted between them, and the state
    that leaves behind (reversed, with no replacement) is worse than the
    mistake being corrected. Here the replacement is rejected, and the original
    has to come back untouched rather than reversed.
    """
    company = signed_in_company(client)
    original = record(client, company["id"], type_code="varekjop", gross_amount="500.00").json()

    refused = write(
        client,
        "PUT",
        f"/api/v1/companies/{company['id']}/cashflow/{original['id']}",
        json={
            "type_code": "finnes_ikke",
            "occurred_on": original["occurred_on"],
            "gross_amount": "600.00",
            "description": "Rettet",
            "tax_code": None,
            "payment_method": "bank",
            "party_id": None,
        },
    )
    assert refused.status_code == 422, refused.text

    entries = client.get(f"/api/v1/companies/{company['id']}/cashflow").json()
    assert len(entries) == 1
    assert entries[0]["reversed_by_id"] is None


# --- Innførselsmva and capitalised purchases -------------------------------------


def test_an_import_computes_vat_on_top_and_posts_both_sides(client: TestClient) -> None:
    """The eBay Mac Studio, booked the way merverdiavgiftsloven wants it.

    A foreign seller charged no Norwegian VAT, so nothing is carved out of the
    27 108,49: the whole sum is the cost of the machine. The import VAT is
    computed on top, and it goes on *both* sides (owed on 2700, reclaimed on
    2710), because the MVA-melding reports it twice and a single net-zero line
    would report it nowhere.
    """
    company = signed_in_company(client)
    entry = record(
        client,
        company["id"],
        type_code="driftsmiddel",
        gross_amount="27108.49",
        tax_code="81",
        description="Ordre 10-15068-44333, Apple Mac Studio",
    ).json()

    # Not 21 686,79: the cost is the whole amount that left the account.
    assert entry["net_amount"] == "27108.49"
    assert entry["gross_amount"] == "27108.49"
    assert entry["vat_amount"] == "6777.12"
    # A balance-sheet account, because nothing was consumed.
    assert entry["account_number"] == "1250"

    summary = client.get(f"/api/v1/companies/{company['id']}/cashflow/summary").json()
    # Both sides reported, and they cancel: the import costs the business
    # nothing in VAT but is still on the return twice.
    assert summary["input_vat"] == "6777.12"
    assert summary["output_vat"] == "6777.12"
    assert summary["vat_position"] == "0.00"


def test_an_ordinary_purchase_still_carves_the_vat_out(client: TestClient) -> None:
    """The contrast that makes the case above worth a flag rather than a rate."""
    company = signed_in_company(client)
    entry = record(
        client,
        company["id"],
        type_code="kontorrekvisita",
        gross_amount="27108.49",
        tax_code="1",
    ).json()

    assert entry["net_amount"] == "21686.79"
    assert entry["vat_amount"] == "5421.70"


def test_a_non_deductible_import_is_a_real_cost(client: TestClient) -> None:
    """Code 82: owed and not reclaimed, so it lands on the purchase's account."""
    company = signed_in_company(client)
    entry = record(
        client,
        company["id"],
        type_code="driftsmiddel",
        gross_amount="10000.00",
        tax_code="82",
    ).json()

    summary = client.get(f"/api/v1/companies/{company['id']}/cashflow/summary").json()
    assert entry["vat_amount"] == "2500.00"
    assert summary["output_vat"] == "2500.00"
    # Nothing to reclaim, so it is owed rather than a wash.
    assert summary["input_vat"] == "0.00"
    assert summary["vat_position"] == "2500.00"


def test_the_catalogue_offers_the_import_codes_and_the_asset_category(
    client: TestClient,
) -> None:
    """The options exist on the website, not only in the posting engine."""
    signed_in_company(client)
    catalogue = client.get("/api/v1/cashflow/types").json()

    codes = {code["code"] for code in catalogue["tax_codes"]}
    assert {"81", "82", "83", "86", "87"} <= codes
    types = {entry["code"]: entry for entry in catalogue["types"]}
    assert types["driftsmiddel"]["account_number"] == "1250"
    assert types["driftsmiddel"]["direction"] == "ut"


def test_duplicate_document_check_finds_existing_attachment_and_isolates_companies(
    client: TestClient,
) -> None:
    """Re-uploading the exact same PDF digest warns with the existing voucher, per company."""
    company_a = signed_in_company(client)
    entry = record(
        client,
        company_a["id"],
        type_code="kontorrekvisita",
        gross_amount="1250.00",
        description="Strømregning mars",
    ).json()
    attach = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a['id']}/cashflow/{entry['id']}/dokument",
        files={"file": ("strom-mars.pdf", PDF_BYTES, "application/pdf")},
    )
    assert attach.status_code == 201, attach.text
    digest = hashlib.sha256(PDF_BYTES).hexdigest()

    # Exact match (uppercase accepted and normalised).
    check = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a['id']}/dokument/duplikatsjekk",
        json={"sha256": [digest.upper()]},
    )
    assert check.status_code == 200, check.text
    matches = check.json()["matches"]
    assert len(matches) == 1
    assert matches[0]["sha256"] == digest
    assert matches[0]["voucher_id"] == entry["id"]
    assert matches[0]["voucher_no"] == entry["voucher_no"]
    assert matches[0]["description"] == "Strømregning mars"
    assert matches[0]["filename"] == "strom-mars.pdf"
    assert matches[0]["financial_year"] == THIS_YEAR

    # Different digest has no match.
    other_digest = hashlib.sha256(PDF_BYTES + b"\n%other").hexdigest()
    empty = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a['id']}/dokument/duplikatsjekk",
        json={"sha256": [other_digest]},
    )
    assert empty.status_code == 200
    assert empty.json()["matches"] == []

    # Company isolation: another company checking the identical bytes sees nothing.
    company_b = signed_in_company(client, email="other-dup@example.com")
    isolated = write(
        client,
        "POST",
        f"/api/v1/companies/{company_b['id']}/dokument/duplikatsjekk",
        json={"sha256": [digest]},
    )
    assert isolated.status_code == 200
    assert isolated.json()["matches"] == []


def test_duplicate_document_check_follows_corrections_and_skips_pure_reversals(
    client: TestClient,
) -> None:
    """Edited entries still warn under the live replacement; purely reversed ones do not."""
    company = signed_in_company(client)
    corrected_pdf = PDF_BYTES + b"\n%corrected"
    reversed_pdf = PDF_BYTES + b"\n%reversed"

    # 1. Post, attach, then edit («Rediger»): attachment stays on original,
    # match points to live replacement.
    orig = record(
        client,
        company["id"],
        type_code="kontorrekvisita",
        gross_amount="500.00",
        description="Feil beløp",
    ).json()
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{company['id']}/cashflow/{orig['id']}/dokument",
            files={"file": ("kvittering.pdf", corrected_pdf, "application/pdf")},
        ).status_code
        == 201
    )
    edited = write(
        client,
        "PUT",
        f"/api/v1/companies/{company['id']}/cashflow/{orig['id']}",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": date(THIS_YEAR, 3, 14).isoformat(),
            "gross_amount": "650.00",
            "description": "Riktig beløp",
            "payment_method": "bank",
        },
    )
    assert edited.status_code == 201, edited.text
    replacement = edited.json()

    # 2. Post, attach, then purely reverse («Reverser»): no longer active -> omitted.
    undone = record(
        client,
        company["id"],
        type_code="kontorrekvisita",
        gross_amount="200.00",
        description="Skulle ikke vært ført",
    ).json()
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{company['id']}/cashflow/{undone['id']}/dokument",
            files={"file": ("angret.pdf", reversed_pdf, "application/pdf")},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{company['id']}/cashflow/{undone['id']}/reversal",
        ).status_code
        == 201
    )

    check = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/dokument/duplikatsjekk",
        json={
            "sha256": [
                hashlib.sha256(corrected_pdf).hexdigest(),
                hashlib.sha256(reversed_pdf).hexdigest(),
            ]
        },
    )
    assert check.status_code == 200, check.text
    matches = check.json()["matches"]
    assert len(matches) == 1
    assert matches[0]["voucher_id"] == replacement["id"]
    assert matches[0]["voucher_no"] == replacement["voucher_no"]
    assert matches[0]["description"] == "Riktig beløp"


def test_duplicate_document_check_validates_digests_and_permissions(client: TestClient) -> None:
    company = signed_in_company(client)

    bad = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/dokument/duplikatsjekk",
        json={"sha256": ["not-a-sha256"]},
    )
    assert bad.status_code == 422

    empty = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/dokument/duplikatsjekk",
        json={"sha256": []},
    )
    assert empty.status_code == 422

    # A read-only member (Leser / viewer) cannot call the upload preflight check.
    join_company(client, company["id"], email="leser-dup@example.com", role="viewer")
    forbidden = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/dokument/duplikatsjekk",
        json={"sha256": [hashlib.sha256(PDF_BYTES).hexdigest()]},
    )
    assert forbidden.status_code == 403
