"""VAT registration as a property of a date, deciding new entries and nothing else.

Before this, an unregistered company booking a 1 250 kroner purchase got 250 of
it carved onto 2710, a deduction no melding would ever claim, and could pick any
code it liked. What these pin down:

- an unregistered company books gross, with code 0, and is refused a deduction
  or output code with a reason;
- the registration date counts, on the entry's own date;
- switching the status moves the defaults for *new* entries and leaves every
  posted line exactly as it was.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger.models import Journal, Transaction, TransactionLine
from myntos.domain.ledger.vatstatus import UNREGISTERED_TAX_CODES
from tests.conftest import register, write
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_kontoplan import in_app


def books(client: TestClient, *, vat_registered: bool) -> dict[str, Any]:
    session = register(client)
    return create_company(
        client, session["memberships"][0]["organization_id"], vat_registered=vat_registered
    )


def pay(
    client: TestClient,
    company_id: int,
    type_code: str,
    *,
    tax_code: str | None = None,
    on: date | None = None,
    gross: str = "1250.00",
) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/cashflow",
        json={
            "type_code": type_code,
            "occurred_on": (on or date(THIS_YEAR, 3, 14)).isoformat(),
            "gross_amount": gross,
            "description": type_code,
            "tax_code": tax_code,
        },
    )


def patch(client: TestClient, company_id: int, **fields: Any) -> Any:
    return write(client, "PATCH", f"/api/v1/companies/{company_id}", json=fields)


def ledger_lines(client: TestClient, company_id: int) -> list[tuple[Any, ...]]:
    """Every posted line, raw, for comparing before and after."""

    async def read(session: AsyncSession) -> list[tuple[Any, ...]]:
        rows = await session.execute(
            select(
                TransactionLine.id,
                TransactionLine.account_id,
                TransactionLine.debit,
                TransactionLine.credit,
                TransactionLine.tax_code_id,
                TransactionLine.tax_rate,
                TransactionLine.tax_base,
                TransactionLine.debit_tax_amount,
                TransactionLine.credit_tax_amount,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Journal.company_id == company_id)
            .order_by(TransactionLine.id)
        )
        return [tuple(row) for row in rows]

    return in_app(client, read)


def test_an_unregistered_purchase_is_booked_gross_to_the_cost(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    response = pay(client, company["id"], "kontorrekvisita")
    assert response.status_code == 201, response.text
    entry = response.json()
    assert entry["tax_code"] == "0"
    assert Decimal(entry["net_amount"]) == Decimal("1250.00")
    assert Decimal(entry["vat_amount"]) == Decimal("0.00")
    summary = client.get(f"/api/v1/companies/{company['id']}/cashflow/summary").json()
    assert Decimal(summary["input_vat"]) == Decimal("0.00")


def test_an_unregistered_sale_carries_no_output_vat(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    entry = pay(client, company["id"], "salg_hoy_sats").json()
    assert entry["tax_code"] == "0"
    assert Decimal(entry["vat_amount"]) == Decimal("0.00")


def test_an_unregistered_company_cannot_claim_a_deduction(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    for code in ("1", "3", "14", "81"):
        response = pay(client, company["id"], "kontorrekvisita", tax_code=code)
        assert response.status_code == 422, code
        assert response.json()["code"] == "tax_code_not_allowed"
    # Border VAT is part of what the goods cost when nothing can be deducted.
    tollpass = pay(client, company["id"], "mva_innforsel")
    assert tollpass.status_code == 422
    # Remote services bought from abroad are still owed without registration.
    owed = pay(client, company["id"], "datakostnad", tax_code="87")
    assert owed.status_code == 201, owed.text


def test_the_companys_catalogue_follows_its_status(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    catalogue = client.get(f"/api/v1/companies/{company['id']}/cashflow/types").json()
    assert catalogue["vat_registered"] is False
    assert {t["default_tax_code"] for t in catalogue["types"]} == {"0"}
    assert {c["code"] for c in catalogue["tax_codes"]} == set(UNREGISTERED_TAX_CODES)
    assert "mva_innforsel" not in {t["code"] for t in catalogue["types"]}
    # Locked accounts are never offered as an alternative.
    assert "2710" not in {a["number"] for a in catalogue["accounts"]}

    assert patch(client, company["id"], vat_registered=True).status_code == 200
    registered = client.get(f"/api/v1/companies/{company['id']}/cashflow/types").json()
    assert registered["vat_registered"] is True
    varekjop = next(t for t in registered["types"] if t["code"] == "varekjop")
    assert varekjop["default_tax_code"] == "1"
    assert varekjop["account_type"] == "kostnad"


def test_switching_status_never_touches_a_posted_entry(client: TestClient) -> None:
    company = books(client, vat_registered=True)
    pay(client, company["id"], "kontorrekvisita")
    pay(client, company["id"], "salg_hoy_sats")
    before = ledger_lines(client, company["id"])
    listed_before = client.get(f"/api/v1/companies/{company['id']}/cashflow").json()

    assert patch(client, company["id"], vat_registered=False).status_code == 200
    after_new = pay(client, company["id"], "kontorrekvisita").json()
    assert after_new["tax_code"] == "0"
    assert patch(client, company["id"], vat_registered=True).status_code == 200

    after = ledger_lines(client, company["id"])
    assert after[: len(before)] == before
    listed_after = client.get(f"/api/v1/companies/{company['id']}/cashflow").json()
    old = {e["id"]: e for e in listed_after if e["id"] in {x["id"] for x in listed_before}}
    for entry in listed_before:
        assert old[entry["id"]] == entry


def test_the_registration_date_decides_by_the_entrys_own_date(client: TestClient) -> None:
    company = books(client, vat_registered=True)
    since = date(THIS_YEAR, 5, 1)
    response = patch(client, company["id"], vat_registered_from=since.isoformat())
    assert response.status_code == 200, response.text
    assert response.json()["vat_registered_from"] == since.isoformat()

    before = pay(client, company["id"], "kontorrekvisita", on=date(THIS_YEAR, 4, 30)).json()
    after = pay(client, company["id"], "kontorrekvisita", on=since).json()
    assert before["tax_code"] == "0"
    assert after["tax_code"] == "1"
    assert (
        pay(
            client, company["id"], "kontorrekvisita", tax_code="1", on=date(THIS_YEAR, 4, 2)
        ).status_code
        == 422
    )

    # Sent as null, the date is cleared and the whole book is registered.
    cleared = patch(client, company["id"], vat_registered_from=None)
    assert cleared.json()["vat_registered_from"] is None
    assert (
        pay(client, company["id"], "kontorrekvisita", on=date(THIS_YEAR, 4, 2)).json()["tax_code"]
        == "1"
    )


def test_a_patch_without_the_date_leaves_it_alone(client: TestClient) -> None:
    company = books(client, vat_registered=True)
    patch(client, company["id"], vat_registered_from=f"{THIS_YEAR}-05-01")
    response = patch(client, company["id"], name="Nytt Navn AS")
    assert response.json()["vat_registered_from"] == f"{THIS_YEAR}-05-01"


def test_vat_registered_until_validation_and_clearing(client: TestClient) -> None:
    company = books(client, vat_registered=True)
    company_id = company["id"]

    # Until before from is refused with 422 invalid_vat_period.
    bad = patch(
        client,
        company_id,
        vat_registered_from=f"{THIS_YEAR}-06-01",
        vat_registered_until=f"{THIS_YEAR}-05-31",
    )
    assert bad.status_code == 422, bad.text
    assert bad.json()["code"] == "invalid_vat_period"

    # Equal bounds (single day) is valid.
    ok = patch(
        client,
        company_id,
        vat_registered_from=f"{THIS_YEAR}-06-01",
        vat_registered_until=f"{THIS_YEAR}-06-30",
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["vat_registered_from"] == f"{THIS_YEAR}-06-01"
    assert ok.json()["vat_registered_until"] == f"{THIS_YEAR}-06-30"

    # Updating from past existing until is also refused.
    bad_from = patch(client, company_id, vat_registered_from=f"{THIS_YEAR}-07-01")
    assert bad_from.status_code == 422
    assert bad_from.json()["code"] == "invalid_vat_period"

    # Omitting vat_registered_until leaves it untouched.
    rename = patch(client, company_id, name="Endret Navn AS")
    assert rename.status_code == 200
    assert rename.json()["vat_registered_until"] == f"{THIS_YEAR}-06-30"

    # Explicit null clears vat_registered_until.
    cleared = patch(client, company_id, vat_registered_until=None)
    assert cleared.status_code == 200
    assert cleared.json()["vat_registered_until"] is None


def test_deregistered_company_retains_vat_up_to_vat_registered_until(client: TestClient) -> None:
    """Late entries, supplier invoices and customer invoices dated <= vat_registered_until
    keep VAT codes even after vat_registered is False, while later dates refuse VAT."""
    company = books(client, vat_registered=True)
    company_id = company["id"]
    until = date(THIS_YEAR, 6, 30)

    # Deregister as of 30 June: vat_registered flips to False, vat_registered_until stays set.
    updated = patch(
        client,
        company_id,
        vat_registered=False,
        vat_registered_from=date(THIS_YEAR, 2, 1).isoformat(),
        vat_registered_until=until.isoformat(),
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["vat_registered"] is False
    assert updated.json()["vat_registered_until"] == until.isoformat()

    # Cashflow entries: before from -> no VAT; inside [from, until] -> VAT; after until -> no VAT.
    before_from = pay(client, company_id, "kontorrekvisita", on=date(THIS_YEAR, 1, 31))
    assert before_from.status_code == 201, before_from.text
    assert before_from.json()["tax_code"] == "0"

    on_last_day = pay(client, company_id, "kontorrekvisita", on=until)
    assert on_last_day.status_code == 201, on_last_day.text
    assert on_last_day.json()["tax_code"] == "1"
    assert Decimal(on_last_day.json()["vat_amount"]) == Decimal("250.00")

    after_until = pay(client, company_id, "kontorrekvisita", on=date(THIS_YEAR, 7, 1))
    assert after_until.status_code == 201, after_until.text
    assert after_until.json()["tax_code"] == "0"
    assert Decimal(after_until.json()["vat_amount"]) == Decimal("0.00")

    refused_after = pay(
        client, company_id, "kontorrekvisita", tax_code="1", on=date(THIS_YEAR, 7, 1)
    )
    assert refused_after.status_code == 422
    assert refused_after.json()["code"] == "tax_code_not_allowed"

    # Cashflow catalogue responds per requested ?dato= date.
    cat_active = client.get(
        f"/api/v1/companies/{company_id}/cashflow/types",
        params={"dato": until.isoformat()},
    ).json()
    assert cat_active["vat_registered"] is True
    assert cat_active["vat_registered_until"] == until.isoformat()
    assert "1" in {c["code"] for c in cat_active["tax_codes"]}

    cat_after = client.get(
        f"/api/v1/companies/{company_id}/cashflow/types",
        params={"dato": date(THIS_YEAR, 7, 1).isoformat()},
    ).json()
    assert cat_after["vat_registered"] is False
    assert {c["code"] for c in cat_after["tax_codes"]} == set(UNREGISTERED_TAX_CODES)

    # Supplier invoices (leverandorfaktura) follow invoice_date against [from, until].
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": "Leverandør AS"},
    )
    assert supplier.status_code == 201, supplier.text
    supplier_id = supplier.json()["id"]

    late_bill = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer",
        json={
            "party_id": supplier_id,
            "invoice_number": "INV-JUN-1",
            "invoice_date": until.isoformat(),
            "due_date": date(THIS_YEAR, 7, 15).isoformat(),
            "lines": [
                {
                    "type_code": "kontorrekvisita",
                    "gross_amount": "1250.00",
                    "tax_code": "1",
                    "description": "Kontorutstyr juni",
                }
            ],
        },
    )
    assert late_bill.status_code == 201, late_bill.text
    assert Decimal(late_bill.json()["lines"][0]["vat_amount"]) == Decimal("250.00")

    post_dereg_bill = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/leverandorfakturaer",
        json={
            "party_id": supplier_id,
            "invoice_number": "INV-JUL-1",
            "invoice_date": date(THIS_YEAR, 7, 1).isoformat(),
            "due_date": date(THIS_YEAR, 7, 31).isoformat(),
            "lines": [
                {
                    "type_code": "kontorrekvisita",
                    "gross_amount": "1250.00",
                    "tax_code": "1",
                    "description": "Kontorutstyr juli",
                }
            ],
        },
    )
    assert post_dereg_bill.status_code == 422
    assert post_dereg_bill.json()["code"] == "tax_code_not_allowed"

    # Customer invoices (faktura) evaluate delivery_date against [from, until].
    write(
        client,
        "PATCH",
        f"/api/v1/companies/{company_id}",
        json={
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
        },
    )
    write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json={"account": "15062033158", "label": "Driftskonto"},
    )
    draft_in_period = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/faktura",
        json={
            "buyer_name": "Privatkunde",
            "buyer_is_business": False,
            "buyer_address_line": "Gate 2",
            "buyer_postal_code": "0155",
            "buyer_city": "Oslo",
            "delivery_date": until.isoformat(),
            "delivery_place": "Oslo",
            "due_date": date(THIS_YEAR, 7, 14).isoformat(),
            "lines": [
                {
                    "description": "Rådgivning juni",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft_in_period.status_code == 201, draft_in_period.text
    assert draft_in_period.json()["seller_vat_registered"] is True
    draft_id = draft_in_period.json()["id"]
    issued = write(client, "POST", f"/api/v1/companies/{company_id}/faktura/{draft_id}/utsted")
    assert issued.status_code == 201, issued.text
    assert Decimal(issued.json()["vat_total"]) == Decimal("250.00")

    draft_after = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/faktura",
        json={
            "buyer_name": "Privatkunde",
            "buyer_is_business": False,
            "buyer_address_line": "Gate 2",
            "buyer_postal_code": "0155",
            "buyer_city": "Oslo",
            "delivery_date": date(THIS_YEAR, 7, 2).isoformat(),
            "delivery_place": "Oslo",
            "due_date": date(THIS_YEAR, 7, 16).isoformat(),
            "lines": [
                {
                    "description": "Rådgivning juli",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft_after.status_code == 201, draft_after.text
    assert draft_after.json()["seller_vat_registered"] is False
    refused_issue = write(
        client, "POST", f"/api/v1/companies/{company_id}/faktura/{draft_after.json()['id']}/utsted"
    )
    assert refused_issue.status_code == 422


def test_code_6_is_allowed_before_registration_date_inside_first_termin(client: TestClient) -> None:
    """Mid-termin VAT registration allows code 6 earlier in the same termin, never before it."""
    company = books(client, vat_registered=True)
    company_id = company["id"]
    # Two-monthly default: 5. termin is Sep 1 - Oct 31. Register mid-termin on Oct 15.
    since = date(THIS_YEAR, 10, 15)
    assert patch(client, company_id, vat_registered_from=since.isoformat()).status_code == 200

    # Inside 5. termin, before vat_registered_from: code 6 is offered and accepted;
    # deduction (1) and output VAT (3) remain refused.
    in_first_termin = date(THIS_YEAR, 9, 20)
    cat = client.get(
        f"/api/v1/companies/{company_id}/cashflow/types",
        params={"dato": in_first_termin.isoformat()},
    ).json()
    assert cat["vat_registered"] is False
    assert "6" in {c["code"] for c in cat["tax_codes"]}
    assert "1" not in {c["code"] for c in cat["tax_codes"]}
    assert "3" not in {c["code"] for c in cat["tax_codes"]}

    sale_code6 = pay(
        client, company_id, "salg_utenfor_loven", tax_code="6", on=in_first_termin, gross="12000.00"
    )
    assert sale_code6.status_code == 201, sale_code6.text
    assert sale_code6.json()["tax_code"] == "6"
    assert Decimal(sale_code6.json()["vat_amount"]) == Decimal("0.00")

    # Manual voucher on 3100 with code 6 inside the first termin works too.
    manual_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/manuelt-bilag",
        json={
            "occurred_on": in_first_termin.isoformat(),
            "description": "Salg før registreringsgrensen",
            "explanation": "Faktura før 50 000 kr-grensen ble passert i 5. termin.",
            "lines": [
                {"account_number": "1920", "debit": "8000.00"},
                {"account_number": "3100", "credit": "8000.00", "tax_code": "6"},
            ],
        },
    )
    assert manual_ok.status_code == 201, manual_ok.text

    # Codes charging or deducting VAT remain refused before vat_registered_from.
    for blocked in ("1", "3"):
        resp = pay(client, company_id, "kontorrekvisita", tax_code=blocked, on=in_first_termin)
        assert resp.status_code == 422, blocked

    # Earlier termin (4. termin, Aug 15): code 6 is still refused with an accurate explanation.
    earlier_termin = date(THIS_YEAR, 8, 15)
    earlier = pay(
        client, company_id, "salg_utenfor_loven", tax_code="6", on=earlier_termin, gross="5000.00"
    )
    assert earlier.status_code == 422
    assert "gir fradrag eller krever inn mva" not in earlier.json()["detail"]
    assert "første mva-termin" in earlier.json()["detail"]

    # Both pre-threshold code 6 entries appear in 5. termin's MVA-melding.
    termin5 = client.get(
        f"/api/v1/companies/{company_id}/mva/termin",
        params={"aar": THIS_YEAR, "termin": 5},
    ).json()
    code6_lines = [ln for ln in termin5["lines"] if ln["mva_kode"] == "6"]
    assert len(code6_lines) == 1
    assert Decimal(code6_lines[0]["grunnlag"]) == Decimal("20000.00")
    assert Decimal(code6_lines[0]["merverdiavgift"]) == Decimal("0.00")

    # Switching to annual termin ("aar") lets code 6 apply across the whole registration year.
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{company_id}/mva/innstillinger",
            json={"period_type": "aar"},
        ).status_code
        == 200
    )
    jan_sale = pay(
        client,
        company_id,
        "salg_utenfor_loven",
        tax_code="6",
        on=date(THIS_YEAR, 1, 15),
        gross="5000.00",
    )
    assert jan_sale.status_code == 201, jan_sale.text
