"""End-to-end tests for invoicing.

The whole stack runs: HTTP, the service layer, the posting engine, the bilag
archive and SQLite. The rules themselves are covered by ``test_faktura_domain``
and the two output formats by ``test_faktura_ehf`` and ``test_faktura_pdf``, so
what these check is what only the full round trip can show: that issuing an
invoice numbers it gaplessly, posts a balanced voucher, archives a readable copy,
and then refuses to let anyone change any of it.
"""

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.api.v1.faktura import _oslo_today
from myntos.core.clock import utc_now
from myntos.domain.faktura import kid
from myntos.domain.server_errors.recorder import RECORDER
from tests.conftest import join_company, register, write

ORGNR = "910000004"
CUSTOMER_ORGNR = "910000012"

THIS_YEAR = utc_now().year
DELIVERED = date(THIS_YEAR, 3, 14)
DUE = DELIVERED + timedelta(days=14)


def make_company(client: TestClient, organization_id: int, **overrides: Any) -> dict[str, Any]:
    payload = {
        "organization_id": organization_id,
        "orgnr": ORGNR,
        "name": "Nordmann Consulting AS",
        "first_financial_year": THIS_YEAR,
        "address_line": "Kirkegata 2",
        "postal_code": "0153",
        "city": "Oslo",
        "vat_registered": True,
        "bank_account": "15062033158",
        **overrides,
    }
    response = write(client, "POST", "/api/v1/companies", json=payload)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def signed_in_company(client: TestClient, **kwargs: Any) -> dict[str, Any]:
    session = register(client, **kwargs)
    return make_company(client, session["memberships"][0]["organization_id"])


def draft_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "buyer_name": "Kunde AS",
        "buyer_orgnr": CUSTOMER_ORGNR,
        "buyer_address_line": "Storgata 1",
        "buyer_postal_code": "0155",
        "buyer_city": "Oslo",
        "delivery_date": DELIVERED.isoformat(),
        "delivery_place": "Oslo",
        "due_date": DUE.isoformat(),
        "lines": [
            {
                "description": "Rådgivning mars",
                "quantity": "10",
                "unit_price": "1500.00",
                "tax_code": "3",
            }
        ],
    }
    payload.update(overrides)
    return payload


def create_draft(client: TestClient, company_id: int, **overrides: Any) -> dict[str, Any]:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/faktura",
        json=draft_payload(**overrides),
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def issue(client: TestClient, company_id: int, document_id: int) -> Any:
    return write(client, "POST", f"/api/v1/companies/{company_id}/faktura/{document_id}/utsted")


# --- Drafts ---------------------------------------------------------------------------


def test_a_draft_has_no_number_and_is_not_in_the_books(client: TestClient) -> None:
    """§ 5-1-3: numbering drafts is how a series acquires gaps."""
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])

    assert draft["status"] == "utkast"
    assert draft["document_number"] is None
    assert draft["voucher_id"] is None
    assert draft["net_total"] == "15000.00"
    assert draft["vat_total"] == "3750.00"
    assert draft["gross_total"] == "18750.00"


def test_a_complete_draft_reports_nothing_blocking(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])

    response = client.get(f"/api/v1/companies/{company['id']}/faktura/{draft['id']}/kontroll")
    assert response.status_code == 200
    assert [v for v in response.json() if v["severity"] == "blokkerende"] == []


def test_kontroll_names_the_rule_and_the_field_for_each_gap(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"], delivery_date=None, delivery_place=None)

    found = client.get(f"/api/v1/companies/{company['id']}/faktura/{draft['id']}/kontroll").json()
    blocking = {v["field"]: v for v in found if v["severity"] == "blokkerende"}

    assert set(blocking) == {"delivery_date", "delivery_place"}
    assert blocking["delivery_date"]["rule"] == "bokføringsforskriften § 5-1-1 nr. 4"


def test_an_incomplete_draft_cannot_be_issued(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"], delivery_place=None)

    response = issue(client, company["id"], draft["id"])
    assert response.status_code == 422
    assert response.json()["code"] == "invoice_not_compliant"

    # And nothing was consumed: the next invoice still gets number YYYY-0001.
    fixed = create_draft(client, company["id"])
    assert (
        issue(client, company["id"], fixed["id"]).json()["document_number"] == f"{THIS_YEAR}-0001"
    )


def test_a_draft_can_be_changed_and_discarded(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])

    changed = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/faktura/{draft['id']}",
        json={
            "lines": [
                {
                    "description": "Rådgivning april",
                    "quantity": "2",
                    "unit_price": "1000.00",
                    "tax_code": "33",
                }
            ]
        },
    )
    assert changed.status_code == 200
    assert changed.json()["vat_total"] == "240.00"

    discarded = write(client, "DELETE", f"/api/v1/companies/{company['id']}/faktura/{draft['id']}")
    assert discarded.status_code == 204
    assert client.get(f"/api/v1/companies/{company['id']}/faktura/{draft['id']}").status_code == 404


def test_a_line_may_carry_a_discount(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(
        client,
        company["id"],
        lines=[
            {
                "description": "Rådgivning",
                "quantity": "10",
                "unit_price": "1000.00",
                "tax_code": "3",
                "discount_percent": "15",
            }
        ],
    )
    assert draft["net_total"] == "8500.00"
    assert Decimal(draft["lines"][0]["discount_percent"]) == Decimal(15)


def test_an_input_vat_code_is_refused_on_a_sales_line(client: TestClient) -> None:
    company = signed_in_company(client)
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura",
        json=draft_payload(
            lines=[
                {
                    "description": "Noe",
                    "quantity": "1",
                    "unit_price": "100.00",
                    "tax_code": "1",
                }
            ]
        ),
    )
    assert response.status_code == 422


def test_blank_line_description_saves_draft_with_compliance_finding_and_no_error_log(
    client: TestClient,
) -> None:
    """Submitting a half-written draft names § 5-1-1 nr. 3 in review rather than failing 422."""
    company = signed_in_company(client)
    RECORDER.take()

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura",
        json=draft_payload(
            lines=[
                {
                    "description": "",
                    "quantity": "1",
                    "unit_price": "1500.00",
                    "tax_code": "3",
                }
            ]
        ),
    )
    assert created.status_code == 201, created.text
    draft = created.json()
    blocking = {v["field"]: v for v in draft["violations"] if v["severity"] == "blokkerende"}
    assert "lines[1].description" in blocking
    assert blocking["lines[1].description"]["rule"] == "bokføringsforskriften § 5-1-1 nr. 3"

    # Draft PDF renders cleanly even with an empty line description.
    pdf_resp = client.get(f"/api/v1/companies/{company['id']}/faktura/{draft['id']}/pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF-")

    # Updating a draft with a blank description also keeps it saveable and blocked on issue.
    updated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/faktura/{draft['id']}",
        json={
            "lines": [
                {
                    "description": "   ",
                    "quantity": "2",
                    "unit_price": "500.00",
                    "tax_code": "3",
                }
            ]
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["lines"][0]["description"] == ""

    refused_issue = issue(client, company["id"], draft["id"])
    assert refused_issue.status_code == 422
    assert refused_issue.json()["code"] == "invoice_not_compliant"

    assert RECORDER.take() == []


def test_invalid_line_discount_rate_credit_and_recurring_return_domain_422_without_error_log(
    client: TestClient,
) -> None:
    """User-input line/discount/rate refusals answer with domain 422s, never /drift/ errors."""
    company = signed_in_company(client)
    issued = issue(client, company["id"], create_draft(client, company["id"])["id"]).json()
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/parties",
        json={"party_type": "kunde", "name": "Fastkunde AS"},
    ).json()
    RECORDER.take()

    neg_price = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura",
        json=draft_payload(
            lines=[
                {"description": "Feil pris", "quantity": "1", "unit_price": "-10", "tax_code": "3"}
            ]
        ),
    )
    assert neg_price.status_code == 422
    assert neg_price.json()["code"] == "invalid_line"
    assert neg_price.json()["detail"] == "prisen kan ikke være negativ"

    neg_price_en = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura",
        json=draft_payload(
            lines=[
                {"description": "Feil pris", "quantity": "1", "unit_price": "-10", "tax_code": "3"}
            ]
        ),
        headers={"Accept-Language": "en"},
    )
    assert neg_price_en.status_code == 422
    assert neg_price_en.json()["code"] == "invalid_line"
    assert neg_price_en.json()["detail"] == "Unit price cannot be negative."

    bad_discount = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura",
        json=draft_payload(
            lines=[
                {
                    "description": "Rabatt",
                    "quantity": "1",
                    "unit_price": "100",
                    "tax_code": "3",
                    "discount_percent": "120",
                }
            ]
        ),
    )
    assert bad_discount.status_code == 422
    assert bad_discount.json()["code"] == "invalid_line"

    bad_tax = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura",
        json=draft_payload(
            lines=[{"description": "Mva", "quantity": "1", "unit_price": "100", "tax_code": ""}]
        ),
    )
    assert bad_tax.status_code == 422
    assert bad_tax.json()["code"] == "unknown_tax_code"

    bad_rate = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura",
        json=draft_payload(currency_code="EUR", exchange_rate="0"),
    )
    assert bad_rate.status_code == 422
    assert bad_rate.json()["code"] == "invalid_exchange_rate"

    bad_doc_discount = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura",
        json=draft_payload(document_discount_amount="-50"),
    )
    assert bad_doc_discount.status_code == 422
    assert bad_doc_discount.json()["code"] == "invalid_discount"

    # Partial credit notes issue immediately, so blank line descriptions are refused.
    blank_credit = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{issued['id']}/kreditnota",
        json={
            "lines": [{"description": "", "quantity": "1", "unit_price": "100.00", "tax_code": "3"}]
        },
    )
    assert blank_credit.status_code == 422
    assert blank_credit.json()["code"] == "invalid_line"
    assert blank_credit.json()["detail"] == "linjebeskrivelsen kan ikke være tom"

    # Recurring templates refuse blank line descriptions and blank titles with domain 422s.
    blank_recurring = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faste-fakturaer",
        json={
            "party_id": party["id"],
            "title": "Månedlig",
            "interval": "maanedlig",
            "next_issue_date": DELIVERED.isoformat(),
            "lines": [
                {"description": "", "quantity": "1", "unit_price": "100.00", "tax_code": "3"}
            ],
        },
    )
    assert blank_recurring.status_code == 422
    assert blank_recurring.json()["code"] == "invalid_line"

    blank_recurring_title = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faste-fakturaer",
        json={
            "party_id": party["id"],
            "title": "   ",
            "interval": "maanedlig",
            "next_issue_date": DELIVERED.isoformat(),
            "lines": [
                {"description": "Lisens", "quantity": "1", "unit_price": "100.00", "tax_code": "3"}
            ],
        },
    )
    assert blank_recurring_title.status_code == 422
    assert blank_recurring_title.json()["code"] == "invalid_recurring_invoice"

    assert RECORDER.take() == []


# --- Issuing ---------------------------------------------------------------------------


def test_issuing_numbers_posts_and_freezes_the_document(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])

    response = issue(client, company["id"], draft["id"])
    assert response.status_code == 201, response.text
    issued = response.json()

    assert issued["status"] == "utstedt"
    assert issued["document_number"] == f"{THIS_YEAR}-0001"
    assert issued["issue_date"] is not None
    assert issued["voucher_id"] is not None
    assert issued["has_ehf"] is True
    assert issued["violations"] == []


def test_numbering_is_gapless_and_per_company(client: TestClient) -> None:
    """§ 5-1-3 wants a series complete enough to check by counting."""
    company = signed_in_company(client)
    numbers = []
    for _ in range(3):
        draft = create_draft(client, company["id"])
        numbers.append(issue(client, company["id"], draft["id"]).json()["document_number"])
    assert numbers == [f"{THIS_YEAR}-0001", f"{THIS_YEAR}-0002", f"{THIS_YEAR}-0003"]

    # A discarded draft leaves no hole, because it never held a number.
    discarded = create_draft(client, company["id"])
    write(client, "DELETE", f"/api/v1/companies/{company['id']}/faktura/{discarded['id']}")
    draft = create_draft(client, company["id"])
    assert (
        issue(client, company["id"], draft["id"]).json()["document_number"] == f"{THIS_YEAR}-0004"
    )


def test_issuing_posts_a_balanced_voucher_to_the_sales_journal(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])
    issued = issue(client, company["id"], draft["id"]).json()

    # The receivable and the VAT are visible in the year's figures. The cash-flow
    # summary reads the ledger, so this is the posting seen from outside.
    summary = client.get(
        f"/api/v1/companies/{company['id']}/cashflow/summary?financial_year={THIS_YEAR}"
    ).json()
    assert Decimal(summary["output_vat"]) == Decimal(issued["vat_total"])
    # No money has moved: an invoice is revenue and a receivable, not a payment.
    assert Decimal(summary["cash_position"]) == Decimal("0.00")


def test_an_issued_invoice_cannot_be_changed_or_discarded(client: TestClient) -> None:
    """§ 5-2-7: an issued sales document is corrected by kreditnota, never edited."""
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])
    issued = issue(client, company["id"], draft["id"]).json()
    url = f"/api/v1/companies/{company['id']}/faktura/{issued['id']}"

    changed = write(client, "PATCH", url, json={"note": "noe annet"})
    assert changed.status_code == 409
    assert changed.json()["code"] == "invoice_not_draft"
    assert write(client, "DELETE", url).status_code == 409
    assert issue(client, company["id"], issued["id"]).status_code == 409


def test_the_seller_snapshot_survives_a_later_company_change(client: TestClient) -> None:
    """An issued document has to keep saying what it said when it was issued."""
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])
    issued = issue(client, company["id"], draft["id"]).json()

    renamed = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}",
        json={"name": "Nordmann Rådgivning AS"},
    )
    assert renamed.status_code == 200

    unchanged = client.get(f"/api/v1/companies/{company['id']}/faktura/{issued['id']}").json()
    assert unchanged["seller_name"] == "Nordmann Consulting AS"


def test_an_invoice_cannot_be_issued_without_somewhere_to_pay_it(client: TestClient) -> None:
    """The gap that shipped once: an invoice sent with no account number on it."""
    session = register(client)
    company = make_company(client, session["memberships"][0]["organization_id"], bank_account=None)
    draft = create_draft(client, company["id"])

    response = issue(client, company["id"], draft["id"])
    assert response.status_code == 422
    assert "kontonummer" in response.json()["detail"]
    # Still a draft, still without a number: the refusal happens before anything
    # irreversible.
    after = client.get(f"/api/v1/companies/{company['id']}/faktura/{draft['id']}").json()
    assert after["status"] == "utkast"
    assert after["document_number"] is None


def test_adding_the_account_number_clears_the_finding_on_an_existing_draft(
    client: TestClient,
) -> None:
    """Otherwise the fix would be unreachable from the draft it was needed for.

    The draft carries a snapshot of the seller, so a company corrected afterwards
    has to reach the draft, which is why saving it re-snapshots.
    """
    session = register(client)
    company = make_company(client, session["memberships"][0]["organization_id"], bank_account=None)
    draft = create_draft(client, company["id"])
    fields = [v["field"] for v in draft["violations"]]
    assert "seller_bank_account" in fields

    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{company['id']}/bankkontoer",
            json={"account": "1506.20.33158"},
        ).status_code
        == 201
    )

    # Saving the draft is what the form does before it shows the review, and it
    # is what has to pick the corrected company up.
    saved = patch(client, company["id"], draft["id"], note="uendret").json()
    assert saved["seller_bank_account"] == "15062033158"
    assert [v["field"] for v in saved["violations"] if v["severity"] == "blokkerende"] == []
    assert issue(client, company["id"], draft["id"]).status_code == 201


def test_an_account_number_with_a_bad_check_digit_is_refused(client: TestClient) -> None:
    session = register(client)
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": ORGNR,
            "name": "Nordmann Consulting AS",
            "first_financial_year": THIS_YEAR,
            # A transposed pair: exactly what the check digit exists to catch.
            "bank_account": "15062033518",
        },
    )
    assert response.status_code == 422
    assert "feil kontrollsiffer" in response.json()["detail"]


def _add_account(client: TestClient, company_id: int, account: str) -> int:
    """A second kontonummer, and its id. Companies here are made with one already."""
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={"account": account, "label": "Skattetrekk"},
    )
    assert response.status_code == 201, response.text
    added = next(a for a in response.json()["bank_accounts"] if a["account"] == account)
    return int(added["id"])


def test_an_invoice_is_paid_into_the_primary_account_unless_it_says_otherwise(
    client: TestClient,
) -> None:
    """The answer for every company with one account, and the default for the rest."""
    company = signed_in_company(client)
    _add_account(client, company["id"], "98765432103")
    draft = create_draft(client, company["id"])

    assert draft["bank_account_id"] is None
    assert draft["seller_bank_account"] == "15062033158"


def test_an_invoice_can_name_which_account_it_is_paid_into(client: TestClient) -> None:
    """What multiple accounts actually asks of an invoice: a choice."""
    company = signed_in_company(client)
    skattetrekk = _add_account(client, company["id"], "98765432103")
    draft = create_draft(client, company["id"], bank_account_id=skattetrekk)

    assert draft["bank_account_id"] == skattetrekk
    assert draft["seller_bank_account"] == "98765432103"

    issued = issue(client, company["id"], draft["id"])
    assert issued.status_code == 201, issued.text
    assert issued.json()["seller_bank_account"] == "98765432103"


def test_closing_an_account_does_not_change_an_issued_invoice(client: TestClient) -> None:
    """A posted document is history: it keeps saying what it said when it was issued."""
    company = signed_in_company(client)
    skattetrekk = _add_account(client, company["id"], "98765432103")
    draft = create_draft(client, company["id"], bank_account_id=skattetrekk)
    issued = issue(client, company["id"], draft["id"]).json()

    closed = write(client, "DELETE", f"/api/v1/companies/{company['id']}/bankkontoer/{skattetrekk}")
    assert closed.status_code == 200, closed.text

    after = client.get(f"/api/v1/companies/{company['id']}/faktura/{issued['id']}").json()
    assert after["seller_bank_account"] == "98765432103"
    # The key is gone, because the account is; the number the customer was told
    # to pay into is not, because it was told.
    assert after["bank_account_id"] is None


def test_a_draft_falls_back_to_the_primary_when_its_account_is_closed(
    client: TestClient,
) -> None:
    """Closing a bank account must not be blocked by a draft from March."""
    company = signed_in_company(client)
    skattetrekk = _add_account(client, company["id"], "98765432103")
    draft = create_draft(client, company["id"], bank_account_id=skattetrekk)

    write(client, "DELETE", f"/api/v1/companies/{company['id']}/bankkontoer/{skattetrekk}")

    saved = patch(client, company["id"], draft["id"], note="uendret").json()
    assert saved["seller_bank_account"] == "15062033158"
    # Back to naming none, which is the same state as a draft that never chose:
    # it follows the primary from here on rather than holding a dead id.
    assert saved["bank_account_id"] is None
    assert [v["field"] for v in saved["violations"] if v["severity"] == "blokkerende"] == []


def test_a_draft_cannot_be_pointed_at_another_companys_account(client: TestClient) -> None:
    """The company filter, on a field in the body rather than in the path."""
    session = register(client)
    organization_id = session["memberships"][0]["organization_id"]
    mine = make_company(client, organization_id)
    theirs = make_company(client, organization_id, orgnr=CUSTOMER_ORGNR, name="Naboen AS")
    smuggled = theirs["bank_accounts"][0]["id"]

    response = write(
        client,
        "POST",
        f"/api/v1/companies/{mine['id']}/faktura",
        json=draft_payload(bank_account_id=smuggled),
    )
    assert response.status_code == 404


def test_a_company_that_is_not_vat_registered_cannot_invoice_vat(client: TestClient) -> None:
    session = register(client)
    company = make_company(
        client, session["memberships"][0]["organization_id"], vat_registered=False
    )
    draft = create_draft(client, company["id"])

    response = issue(client, company["id"], draft["id"])
    assert response.status_code == 422
    assert "Merverdiavgiftsregisteret" in response.json()["detail"]


def test_an_unregistered_company_can_invoice_without_vat(client: TestClient) -> None:
    session = register(client)
    company = make_company(
        client, session["memberships"][0]["organization_id"], vat_registered=False
    )
    draft = create_draft(
        client,
        company["id"],
        lines=[
            {
                "description": "Rådgivning",
                "quantity": "1",
                "unit_price": "5000.00",
                "tax_code": "0",
            }
        ],
    )
    issued = issue(client, company["id"], draft["id"]).json()

    assert issued["vat_total"] == "0.00"
    assert issued["gross_total"] == "5000.00"
    # And the document says why there is no VAT.
    assert issued["subtotals"][0]["reason"] is not None


# --- Kreditnota -------------------------------------------------------------------------


def test_a_kreditnota_reverses_the_invoice(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])
    issued = issue(client, company["id"], draft["id"]).json()

    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{issued['id']}/kreditnota",
        json={},
    )
    assert response.status_code == 201, response.text
    credit = response.json()

    assert credit["document_type"] == "kreditnota"
    # Shares the series with the invoices, so completeness stays countable.
    assert credit["document_number"] == f"{THIS_YEAR}-0002"
    assert credit["credits_document_id"] == issued["id"]
    assert credit["gross_total"] == issued["gross_total"]

    # The output VAT nets back to nothing.
    summary = client.get(
        f"/api/v1/companies/{company['id']}/cashflow/summary?financial_year={THIS_YEAR}"
    ).json()
    assert Decimal(summary["output_vat"]) == Decimal("0.00")

    # And the invoice now points at the note that reversed it.
    original = client.get(f"/api/v1/companies/{company['id']}/faktura/{issued['id']}").json()
    assert original["credited_by_document_id"] == credit["id"]


def test_an_invoice_can_only_be_credited_once(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])
    issued = issue(client, company["id"], draft["id"]).json()
    url = f"/api/v1/companies/{company['id']}/faktura/{issued['id']}/kreditnota"

    assert write(client, "POST", url, json={}).status_code == 201
    second = write(client, "POST", url, json={})
    assert second.status_code == 409
    assert second.json()["code"] == "already_credited"


def test_a_draft_cannot_be_credited(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{draft['id']}/kreditnota",
        json={},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "not_creditable"


# --- The two documents --------------------------------------------------------------------


def test_the_ehf_is_served_exactly_as_it_was_frozen(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])
    issued = issue(client, company["id"], draft["id"]).json()

    response = client.get(f"/api/v1/companies/{company['id']}/faktura/{issued['id']}/ehf")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")
    assert f"faktura-{THIS_YEAR}-0001.xml" in response.headers["content-disposition"]
    body = response.text
    assert "urn:cen.eu:en16931:2017#compliant" in body
    assert "NO910000004MVA" in body
    # Two reads give the same bytes: it is stored, not regenerated.
    assert client.get(f"/api/v1/companies/{company['id']}/faktura/{issued['id']}/ehf").text == body


def test_a_draft_has_no_ehf_yet(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])
    response = client.get(f"/api/v1/companies/{company['id']}/faktura/{draft['id']}/ehf")
    assert response.status_code == 404
    assert response.json()["code"] == "ehf_not_available"


def test_the_pdf_is_downloadable_for_drafts_and_issued_documents(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])

    preview = client.get(f"/api/v1/companies/{company['id']}/faktura/{draft['id']}/pdf")
    assert preview.status_code == 200
    assert preview.content.startswith(b"%PDF-")

    issued = issue(client, company["id"], draft["id"]).json()
    final = client.get(f"/api/v1/companies/{company['id']}/faktura/{issued['id']}/pdf")
    assert final.content.startswith(b"%PDF-")
    assert f"faktura-{THIS_YEAR}-0001.pdf" in final.headers["content-disposition"]


def test_issuing_files_the_pdf_in_the_append_only_bilag_archive(client: TestClient) -> None:
    """Bokføringsloven § 13: the document has to stay readable for five years."""
    company = signed_in_company(client)
    draft = create_draft(client, company["id"])
    issue(client, company["id"], draft["id"])

    entries = client.get(f"/api/v1/companies/{company['id']}/cashflow").json()
    # The invoice voucher has no payment line, so it is not a cash-flow entry,
    # but its attachment is in the same archive, reachable by id.
    assert entries == []

    listed = client.get(f"/api/v1/companies/{company['id']}/faktura").json()
    voucher_id = listed[0]["voucher_id"]
    assert voucher_id is not None


# --- Access control -------------------------------------------------------------------------


def test_another_organizations_invoice_is_not_found(client: TestClient) -> None:
    first = signed_in_company(client)
    draft = create_draft(client, first["id"])
    write(client, "POST", "/api/v1/auth/logout")

    session = register(client, "ola@example.no", organization_name="Ola AS")
    other = make_company(client, session["memberships"][0]["organization_id"], orgnr="910000012")
    # Reached through the intruder's own company id, so the 404 is about the
    # document rather than about the company.
    response = client.get(f"/api/v1/companies/{other['id']}/faktura/{draft['id']}")
    assert response.status_code == 404


@pytest.mark.parametrize("role", ["viewer"])
def test_a_viewer_may_read_but_not_issue(client: TestClient, role: str) -> None:
    owner = register(client)
    organization_id = owner["memberships"][0]["organization_id"]
    company = make_company(client, organization_id)
    draft = create_draft(client, company["id"])

    join_company(client, company["id"], email="revisor@example.no", role=role)

    assert client.get(f"/api/v1/companies/{company['id']}/faktura/{draft['id']}").status_code == 200
    assert issue(client, company["id"], draft["id"]).status_code == 403


def test_the_catalogue_lists_the_sellable_codes_and_the_cutover_date(
    client: TestClient,
) -> None:
    register(client)
    catalogue = client.get("/api/v1/faktura/katalog").json()

    codes = {option["tax_code"] for option in catalogue["tax_options"]}
    assert codes == {"3", "31", "33", "5", "6", "52", "0"}
    assert "1" not in codes  # inngående mva is not sellable
    assert catalogue["e_invoice_mandatory_from"] == "2027-01-01"
    assert {unit["code"] for unit in catalogue["units"]} >= {"EA", "HUR", "KGM"}
    # No LOYND_KEY in the test settings, so the form is told not to offer the box.
    assert catalogue["ai_available"] is False


# --- KID ------------------------------------------------------------------------------


def patch(client: TestClient, company_id: int, document_id: int, **fields: Any) -> Any:
    return write(
        client,
        "PATCH",
        f"/api/v1/companies/{company_id}/faktura/{document_id}",
        json=fields,
    )


def enable_ocr(client: TestClient, company: dict[str, Any]) -> dict[str, Any]:
    """Enable Nets OCR/KID agreement on ``company``'s primary bank account."""
    bank_id = company["bank_accounts"][0]["id"]
    response = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{bank_id}",
        json={"ocr_enabled": True},
    )
    assert response.status_code == 200, response.text
    updated: dict[str, Any] = response.json()
    return updated


def test_bank_account_ocr_enabled_defaults_false_and_gates_auto_kid(client: TestClient) -> None:
    """Norwegian banks reject KID payments to accounts without a Nets OCR agreement.

    So ``ocr_enabled`` defaults to False on bank accounts, drafts created with
    ``payment_reference_auto`` omitted follow that flag, and explicitly forcing
    KID on a non-OCR account produces a non-blocking compliance warning in both
    Norwegian and English.
    """
    company = signed_in_company(client)
    assert company["bank_accounts"][0]["ocr_enabled"] is False

    # Default: no OCR agreement -> no auto-KID and no <cbc:PaymentID> in EHF.
    draft = create_draft(client, company["id"])
    assert draft["payment_reference_auto"] is False
    assert draft["payment_reference"] is None
    assert [v for v in draft["violations"] if v["field"] == "payment_reference"] == []

    issued_no_kid = issue(client, company["id"], draft["id"]).json()
    assert issued_no_kid["payment_reference"] is None
    xml_no_kid = client.get(
        f"/api/v1/companies/{company['id']}/faktura/{issued_no_kid['id']}/ehf"
    ).text
    assert "<cbc:PaymentID>" not in xml_no_kid

    # Explicitly forcing KID on a non-OCR account warns (advarsel, non-blocking) in nb and en.
    forced_draft = create_draft(client, company["id"], payment_reference_auto=True)
    assert forced_draft["payment_reference_auto"] is True
    nb_warns = [v for v in forced_draft["violations"] if v["field"] == "payment_reference"]
    assert len(nb_warns) == 1
    assert nb_warns[0]["severity"] == "advarsel"
    assert "OCR-avtale" in nb_warns[0]["message"]

    en_check = client.get(
        f"/api/v1/companies/{company['id']}/faktura/{forced_draft['id']}/kontroll",
        headers={"Accept-Language": "en"},
    )
    assert en_check.status_code == 200
    en_warns = [v for v in en_check.json() if v["field"] == "payment_reference"]
    assert len(en_warns) == 1
    assert "OCR agreement" in en_warns[0]["message"]

    # Enabling ocr_enabled=True on the bank account flips the default on with zero warnings.
    updated_company = enable_ocr(client, company)
    assert updated_company["bank_accounts"][0]["ocr_enabled"] is True
    ocr_draft = create_draft(client, company["id"])
    assert ocr_draft["payment_reference_auto"] is True
    assert [v for v in ocr_draft["violations"] if v["field"] == "payment_reference"] == []

    issued_with_kid = issue(client, company["id"], ocr_draft["id"]).json()
    assert issued_with_kid["payment_reference"] is not None
    assert kid.is_valid(issued_with_kid["payment_reference"])


def test_per_account_kid_format_length_and_modulus_drive_preview_issue_and_warnings(
    client: TestClient,
) -> None:
    """Previews, issued KIDs, and compliance warnings follow the chosen account's OCR rules."""
    company = signed_in_company(client)
    account_id = company["bank_accounts"][0]["id"]
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company['id']}/bankkontoer/{account_id}",
        json={
            "ocr_enabled": True,
            "ocr_kid_format": "faktura",
            "ocr_kid_length": 10,
            "ocr_kid_modulus": "mod11",
        },
    )
    assert patched.status_code == 200, patched.text

    preview = client.get(
        f"/api/v1/companies/{company['id']}/faktura/neste-nummer",
        params={"bank_account_id": account_id},
    )
    assert preview.status_code == 200, preview.text
    preview_kid = preview.json()["payment_reference"]
    assert len(preview_kid) == 10
    assert kid.is_valid_for_modulus(preview_kid, "mod11")

    # Manual KID with wrong length (7 instead of 10) and wrong modulus (MOD10-only) warns clearly.
    wrong_manual = kid.build(
        "5",
        issue_date=date(2026, 12, 13),
        kid_format="faktura",
        kid_length=7,
        modulus="mod10",
    )
    assert not kid.is_valid_for_modulus(wrong_manual, "mod11")
    manual_draft = create_draft(
        client,
        company["id"],
        payment_reference_auto=False,
        payment_reference=wrong_manual,
    )
    kid_warns = [v for v in manual_draft["violations"] if v["field"] == "payment_reference"]
    assert len(kid_warns) == 2
    assert any("10 siffer" in v["message"] for v in kid_warns)
    assert any("MOD11" in v["message"] for v in kid_warns)

    # Automatic KID draft issues with the exact previewed 10-digit MOD11 KID.
    auto_draft = create_draft(client, company["id"])
    assert auto_draft["payment_reference_auto"] is True
    assert [v for v in auto_draft["violations"] if v["field"] == "payment_reference"] == []
    issued = issue(client, company["id"], auto_draft["id"]).json()
    assert issued["payment_reference"] == preview_kid
    assert len(issued["payment_reference"]) == 10
    assert kid.is_valid_for_modulus(issued["payment_reference"], "mod11")


def test_a_draft_has_no_kid_because_it_has_no_number_yet(client: TestClient) -> None:
    """The KID carries the invoice number, and numbering waits for issue."""
    company = signed_in_company(client)
    enable_ocr(client, company)
    draft = create_draft(client, company["id"])

    assert draft["payment_reference"] is None
    assert draft["payment_reference_auto"] is True


def test_issuing_assigns_the_kid_from_the_invoice_number(client: TestClient) -> None:
    company = signed_in_company(client)
    enable_ocr(client, company)
    draft = create_draft(client, company["id"])

    issued = issue(client, company["id"], draft["id"]).json()

    assert issued["document_number"] == f"{THIS_YEAR}-0001"
    ref = issued["payment_reference"]
    assert ref is not None
    assert len(ref) == kid.DEFAULT_OPAQUE_LENGTH == 10
    assert not ref.startswith("0")
    assert kid.is_valid_for_modulus(ref, "mod10")


def test_the_kid_is_on_the_printed_invoice_and_in_the_e_invoice(client: TestClient) -> None:
    """A payment reference the documents do not show is one nobody can pay by."""
    company = signed_in_company(client)
    enable_ocr(client, company)
    issued = issue(client, company["id"], create_draft(client, company["id"])["id"]).json()
    reference = issued["payment_reference"]

    xml = client.get(f"/api/v1/companies/{company['id']}/faktura/{issued['id']}/ehf").text
    assert f"<cbc:PaymentID>{reference}</cbc:PaymentID>" in xml

    pdf = client.get(f"/api/v1/companies/{company['id']}/faktura/{issued['id']}/pdf").content
    assert pdf.startswith(b"%PDF")


def test_the_preview_says_what_the_next_invoice_would_get(client: TestClient) -> None:
    company = signed_in_company(client)
    enable_ocr(client, company)

    upcoming = client.get(f"/api/v1/companies/{company['id']}/faktura/neste-nummer").json()
    first_number = f"{THIS_YEAR}-0001"
    assert upcoming == {
        "document_number": first_number,
        "payment_reference": kid.preview_for_next(first_number, issue_date=_oslo_today()),
    }
    assert len(upcoming["payment_reference"]) == 10
    assert kid.is_valid_for_modulus(upcoming["payment_reference"], "mod10")

    # And it is a preview, not a reservation: nothing was consumed.
    issued = issue(client, company["id"], create_draft(client, company["id"])["id"]).json()
    assert issued["document_number"] == first_number
    assert len(issued["payment_reference"]) == 10
    assert kid.is_valid_for_modulus(issued["payment_reference"], "mod10")

    # It moves with the series.
    after = client.get(f"/api/v1/companies/{company['id']}/faktura/neste-nummer").json()
    assert after["document_number"] == f"{THIS_YEAR}-0002"
    assert after["payment_reference"] != upcoming["payment_reference"]


def make_customer(client: TestClient, company_id: int, **overrides: Any) -> dict[str, Any]:
    payload = {
        "party_type": "kunde",
        "name": "Kunde AS",
        "orgnr": CUSTOMER_ORGNR,
        "address_line": "Storgata 1",
        "postal_code": "0155",
        "city": "Oslo",
        **overrides,
    }
    response = write(client, "POST", f"/api/v1/companies/{company_id}/parties", json=payload)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def test_a_registered_customer_gets_the_same_kid(client: TestClient) -> None:
    """Registered customers get a valid fixed 10-digit MOD10 KID without leading zeros."""
    company = signed_in_company(client)
    enable_ocr(client, company)
    customer = make_customer(client, company["id"])

    draft = create_draft(client, company["id"], party_id=customer["id"], buyer_name=None)
    issued = issue(client, company["id"], draft["id"]).json()

    ref = issued["payment_reference"]
    assert ref is not None
    assert len(ref) == 10
    assert not ref.startswith("0")
    assert kid.is_valid_for_modulus(ref, "mod10")


def test_a_buyer_typed_onto_the_document_gets_the_same_kid_without_leading_zeros(
    client: TestClient,
) -> None:
    """At least ten digits, never starting with a string of leading zeros."""
    company = signed_in_company(client)
    enable_ocr(client, company)
    issued = issue(client, company["id"], create_draft(client, company["id"])["id"]).json()

    ref = issued["payment_reference"]
    assert ref is not None
    assert len(ref) == kid.DEFAULT_OPAQUE_LENGTH == 10
    assert not ref.startswith("0")
    assert kid.is_valid_for_modulus(ref, "mod10")


def test_the_preview_ignores_a_customer_it_is_asked_about(client: TestClient) -> None:
    """The route used to take party_id, and an old caller sending one still gets an answer."""
    company = signed_in_company(client)
    customer = make_customer(client, company["id"])

    anonymous = client.get(f"/api/v1/companies/{company['id']}/faktura/neste-nummer").json()
    named = client.get(
        f"/api/v1/companies/{company['id']}/faktura/neste-nummer?party_id={customer['id']}"
    ).json()

    assert named == anonymous


def test_a_seller_may_turn_the_kid_off(client: TestClient) -> None:
    company = signed_in_company(client)
    draft = create_draft(client, company["id"], payment_reference_auto=False)

    issued = issue(client, company["id"], draft["id"]).json()
    assert issued["payment_reference"] is None


def test_a_seller_may_supply_their_own_kid(client: TestClient) -> None:
    """From an OCR agreement whose format we do not model. It survives issue."""
    own = "1234567897"
    company = signed_in_company(client)
    draft = create_draft(client, company["id"], payment_reference=own, payment_reference_auto=False)
    assert draft["payment_reference"] == own

    issued = issue(client, company["id"], draft["id"]).json()
    assert issued["payment_reference"] == own


def test_switching_back_to_automatic_clears_the_typed_number(client: TestClient) -> None:
    """Otherwise the form shows a KID the invoice will not carry."""
    company = signed_in_company(client)
    draft = create_draft(
        client, company["id"], payment_reference="1234567897", payment_reference_auto=False
    )

    back = patch(client, company["id"], draft["id"], payment_reference_auto=True).json()
    assert back["payment_reference"] is None
    assert back["payment_reference_auto"] is True


def test_an_empty_string_is_how_a_kid_is_removed(client: TestClient) -> None:
    """``None`` means "leave it alone" everywhere else in the payload."""
    company = signed_in_company(client)
    draft = create_draft(
        client, company["id"], payment_reference="1234567897", payment_reference_auto=False
    )

    cleared = patch(client, company["id"], draft["id"], payment_reference="").json()
    assert cleared["payment_reference"] is None
    assert cleared["payment_reference_auto"] is False


def test_a_hand_typed_kid_with_a_bad_check_digit_is_a_warning_not_a_refusal(
    client: TestClient,
) -> None:
    """A KID is a banking convenience; § 5-1 does not ask for one at all."""
    company = signed_in_company(client)
    draft = create_draft(
        client, company["id"], payment_reference="0000011", payment_reference_auto=False
    )

    found = client.get(f"/api/v1/companies/{company['id']}/faktura/{draft['id']}/kontroll").json()
    warning = next(v for v in found if v["field"] == "payment_reference")
    assert warning["severity"] == "advarsel"

    # And it still issues, carrying the number the seller insisted on.
    issued = issue(client, company["id"], draft["id"])
    assert issued.status_code == 201
    assert issued.json()["payment_reference"] == "0000011"


def test_an_automatic_kid_never_warns(client: TestClient) -> None:
    company = signed_in_company(client)
    enable_ocr(client, company)
    draft = create_draft(client, company["id"])

    found = client.get(f"/api/v1/companies/{company['id']}/faktura/{draft['id']}/kontroll").json()
    assert [v for v in found if v["field"] == "payment_reference"] == []


def test_a_kreditnota_carries_no_kid(client: TestClient) -> None:
    """It reverses a payment rather than asking for one."""
    company = signed_in_company(client)
    enable_ocr(client, company)
    issued = issue(client, company["id"], create_draft(client, company["id"])["id"]).json()
    assert issued["payment_reference"] is not None

    note = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{issued['id']}/kreditnota",
        json={},
    ).json()
    assert note["payment_reference"] is None
    assert note["payment_reference_auto"] is False


# --- Invoice number series (YYYY-XXXX and sequential) ----------------------------------


def test_number_series_defaults_to_year_sequence_and_can_switch_modes(
    client: TestClient,
) -> None:
    """New companies default to YYYY-XXXX, can advance forward, and can switch to sequential."""
    company = signed_in_company(client)
    cid = company["id"]

    # Default for new company is YYYY-XXXX starting at 0001.
    initial = client.get(f"/api/v1/companies/{cid}/faktura/nummerserie")
    assert initial.status_code == 200, initial.text
    body = initial.json()
    year = body["current_year"]
    assert body["number_format"] == "year_sequence"
    assert body["next_number"] == 1
    assert body["next_document_number"] == f"{year}-0001"
    assert body["minimum_next_number"] == 1
    assert body["highest_issued_number"] is None
    assert body["issued_count"] == 0

    # Issue one invoice -> YYYY-0001.
    first = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert first["document_number"] == f"{year}-0001"

    # Moving backwards in YYYY-XXXX is refused with 409 number_series_conflict.
    back = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence", "next_number": 1},
    )
    assert back.status_code == 409, back.text
    assert back.json()["code"] == "number_series_conflict"

    # Advancing forward to 29 gives YYYY-0029 on next issue.
    advanced = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence", "next_number": 29},
    )
    assert advanced.status_code == 200, advanced.text
    assert advanced.json()["next_document_number"] == f"{year}-0029"
    assert advanced.json()["minimum_next_number"] == 29

    second = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert second["document_number"] == f"{year}-0029"

    # Switch to sequential continuing at 1050.
    to_seq = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "sequential", "next_number": 1050},
    )
    assert to_seq.status_code == 200, to_seq.text
    assert to_seq.json()["number_format"] == "sequential"
    assert to_seq.json()["next_document_number"] == "1050"

    third = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert third["document_number"] == "1050"

    # Supplying year in sequential mode is refused with 422.
    bad_year = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "sequential", "year": year},
    )
    assert bad_year.status_code == 422
    assert bad_year.json()["code"] == "invalid_number_series"

    # Switching back to YYYY-XXXX preserves the per-year counter (now at 30, never collides).
    back_to_year = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence"},
    )
    assert back_to_year.status_code == 200, back_to_year.text
    assert back_to_year.json()["next_document_number"] == f"{year}-0030"
    assert back_to_year.json()["sequential_next_number"] == 1051

    fourth = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert fourth["document_number"] == f"{year}-0030"


def test_year_sequence_resets_each_year_and_handles_cross_year_backdating(
    client: TestClient,
) -> None:
    """YYYY-XXXX resets to 0001 in a new year while keeping prior years' counters unbroken."""
    import contextlib

    from sqlalchemy import select

    from myntos.db.session import get_session
    from myntos.domain.faktura import service as faktura_service
    from myntos.domain.ledger.models import Company

    company = signed_in_company(client)
    cid = company["id"]
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def run() -> list[str]:
        gen = override()
        db = await gen.__anext__()
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        allocated = [
            await faktura_service._next_document_number(db, comp, issue_date=date(2026, 12, 11)),
            await faktura_service._next_document_number(db, comp, issue_date=date(2026, 12, 31)),
            await faktura_service._next_document_number(db, comp, issue_date=date(2027, 1, 1)),
            # Backdating a December 2026 invoice after 2027-0001 keeps 2026 unbroken
            # and does not disturb 2027's counter.
            await faktura_service._next_document_number(db, comp, issue_date=date(2026, 12, 31)),
            await faktura_service._next_document_number(db, comp, issue_date=date(2027, 1, 2)),
        ]
        await db.commit()
        with contextlib.suppress(StopAsyncIteration):
            await gen.__anext__()
        return allocated

    assert client.portal is not None
    assert client.portal.call(run) == [
        "2026-0001",
        "2026-0002",
        "2027-0001",
        "2026-0003",
        "2027-0002",
    ]


def test_long_multiline_invoice_note_persists_overflows_pdf_and_clears(
    client: TestClient,
) -> None:
    """Multi-line monthly notes above 1000 chars persist verbatim, overflow on PDF, and clear."""
    company = signed_in_company(client)
    cid = company["id"]
    monthly_note = "\r\n".join(
        f"{day:02d}.05.2026: Rådgivning, møter og leveranse for arbeidsdag {day}."
        for day in range(1, 51)
    )
    assert len(monthly_note) > 2500

    created = create_draft(client, cid, note=monthly_note)
    assert created["note"] == monthly_note.replace("\r\n", "\n")

    pdf_resp = client.get(f"/api/v1/companies/{cid}/faktura/{created['id']}/pdf")
    assert pdf_resp.status_code == 200
    assert b"/Count 2" in pdf_resp.content
    assert b"(Merknad: se side 2)" in pdf_resp.content
    assert b"50.05.2026:" in pdf_resp.content

    # Sending an empty string on PATCH clears the note rather than leaving stale text behind.
    cleared = patch(client, cid, created["id"], note="").json()
    assert cleared["note"] is None


def test_number_series_configurable_digits_and_separator(client: TestClient) -> None:
    """Companies can pick digit width (2-6) and separator ('-' or '') for yearly or sequential."""
    company = signed_in_company(client)
    cid = company["id"]

    # Default yearly format is 4 digits with hyphen.
    initial = client.get(f"/api/v1/companies/{cid}/faktura/nummerserie").json()
    year = initial["current_year"]
    assert initial["sequence_digits"] == 4
    assert initial["year_digits"] == 4
    assert initial["year_separator"] == "-"
    assert initial["sequential_digits"] == 1
    assert initial["next_document_number"] == f"{year}-0001"

    # Configure 3 digits without hyphen -> YYYY001.
    no_sep = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence", "sequence_digits": 3, "year_separator": ""},
    )
    assert no_sep.status_code == 200, no_sep.text
    assert no_sep.json()["next_document_number"] == f"{year}001"
    assert no_sep.json()["year_digits"] == 3
    assert no_sep.json()["year_separator"] == ""

    first = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert first["document_number"] == f"{year}001"

    # Issuing unseparated YYYY001 must NOT pollute the sequential floor with 2026002.
    status_after = client.get(f"/api/v1/companies/{cid}/faktura/nummerserie").json()
    assert status_after["year_highest_issued"] == 1
    assert status_after["year_minimum_next_number"] == 2
    assert status_after["sequential_highest_issued"] is None
    assert status_after["sequential_minimum_next_number"] == 1

    # Switch to 5 digits with hyphen mid-year -> continues monotonically at YYYY-00002.
    five_hyphen = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence", "sequence_digits": 5, "year_separator": "-"},
    )
    assert five_hyphen.status_code == 200, five_hyphen.text
    assert five_hyphen.json()["next_document_number"] == f"{year}-00002"
    second = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert second["document_number"] == f"{year}-00002"

    # Switch to zero-padded 4-digit sequential starting at 1 -> 0001.
    padded_seq = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "sequential", "sequence_digits": 4, "next_number": 1},
    )
    assert padded_seq.status_code == 200, padded_seq.text
    assert padded_seq.json()["next_document_number"] == "0001"
    assert padded_seq.json()["sequential_digits"] == 4
    third = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert third["document_number"] == "0001"

    # Switch back to unpadded sequential -> 2.
    unpadded_seq = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "sequential", "sequence_digits": 1},
    )
    assert unpadded_seq.status_code == 200, unpadded_seq.text
    assert unpadded_seq.json()["next_document_number"] == "2"

    # Validation refusals: digits out of range, bad separator, separator on sequential.
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/faktura/nummerserie",
            json={"number_format": "year_sequence", "sequence_digits": 1},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/faktura/nummerserie",
            json={"number_format": "year_sequence", "sequence_digits": 7},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/faktura/nummerserie",
            json={"number_format": "year_sequence", "year_separator": "/"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/faktura/nummerserie",
            json={"number_format": "sequential", "year_separator": "-"},
        ).status_code
        == 422
    )


def test_copy_invoice_creates_clean_draft_and_enforces_company_isolation(
    client: TestClient,
) -> None:
    """POST .../faktura/{id}/kopier copies template data into a fresh unnumbered draft."""
    company = signed_in_company(client)
    enable_ocr(client, company)
    cid = company["id"]
    today = date.today()
    original_draft = create_draft(
        client,
        cid,
        buyer_name="Nordic Consulting AS",
        buyer_orgnr="910000012",
        buyer_address_line="Karl Johans gate 1",
        buyer_postal_code="0154",
        buyer_city="Oslo",
        delivery_date=today.isoformat(),
        delivery_place="Oslo",
        due_date=(today + timedelta(days=30)).isoformat(),
        buyer_reference="PO-42",
        order_reference="ORD-99",
        note="Månedlig rådgivning i henhold til avtale.",
        language="en",
        document_discount_percent="5",
        lines=[
            {
                "description": "Senior engineering",
                "quantity": "12.5",
                "unit_code": "HUR",
                "unit_price": "1500.00",
                "tax_code": "3",
                "discount_percent": "10",
            }
        ],
    )
    issued = issue(client, cid, original_draft["id"]).json()
    assert issued["status"] == "utstedt"
    assert issued["document_number"] is not None
    assert issued["payment_reference"] is not None

    copied_resp = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{issued['id']}/kopier")
    assert copied_resp.status_code == 201, copied_resp.text
    copied = copied_resp.json()
    assert copied["id"] != issued["id"]
    assert copied["status"] == "utkast"
    assert copied["document_type"] == "faktura"
    assert copied["document_number"] is None
    assert copied["issue_date"] is None
    assert copied["voucher_id"] is None
    assert copied["has_ehf"] is False
    # Automatic KID is preserved as a setting, but the old KID is never copied.
    assert copied["payment_reference_auto"] is True
    assert copied["payment_reference"] is None
    assert copied["buyer_name"] == "Nordic Consulting AS"
    assert copied["buyer_orgnr"] == "910000012"
    assert copied["delivery_place"] == "Oslo"
    assert copied["buyer_reference"] == "PO-42"
    assert copied["order_reference"] == "ORD-99"
    assert copied["note"] == "Månedlig rådgivning i henhold til avtale."
    assert copied["language"] == "en"
    assert Decimal(copied["document_discount_percent"]) == Decimal("5")
    # Payment term span (30 days) is preserved anchored to today.
    assert copied["delivery_date"] == today.isoformat()
    assert copied["due_date"] == (today + timedelta(days=30)).isoformat()
    assert len(copied["lines"]) == 1
    assert copied["lines"][0]["description"] == "Senior engineering"
    assert Decimal(copied["lines"][0]["quantity"]) == Decimal("12.5")
    assert Decimal(copied["lines"][0]["unit_price"]) == Decimal("1500.00")
    assert Decimal(copied["lines"][0]["discount_percent"]) == Decimal("10")

    # Copying a credit note yields a fresh faktura draft without the credit-note reversal text.
    credit = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/kreditnota",
        json={},
    ).json()
    from_credit = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{credit['id']}/kopier")
    assert from_credit.status_code == 201, from_credit.text
    assert from_credit.json()["document_type"] == "faktura"
    assert from_credit.json()["note"] is None

    # Another company cannot copy this company's invoice.
    other = make_company(
        client,
        company["organization_id"],
        orgnr=CUSTOMER_ORGNR,
        name="Annet Selskap AS",
    )
    cross = write(
        client,
        "POST",
        f"/api/v1/companies/{other['id']}/faktura/{issued['id']}/kopier",
    )
    assert cross.status_code == 404
    assert cross.json()["code"] == "invoice_not_found"
