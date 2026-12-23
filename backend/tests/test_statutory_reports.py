"""Statutory accounting reports and PDF/CSV exports (bokføringsloven § 5).

End-to-end tests through the real FastAPI routes on SQLite covering:

1. Period-filtered Resultatregnskap og balanse (and backwards compatibility of
   the existing year-by-year response).
2. Saldobalanse (trial balance) with IB opening balance semantics, closed and
   unclosed prior years, AVS closing semantics, mid-year periods, and
   debit == credit invariants.
3. Hovedbok (general ledger / kontospesifikasjon) for all accounts and single
   account filters, running balance invariants, and 404 on unknown accounts.
4. Kunde- og leverandørspesifikasjon (reskontro) with all 5 aging buckets,
   linked invoice due dates, partial/full/historical payments, credit notes,
   supplier bills + reversals, unallocated control-account detection, and exact
   reconciliation to 1500/2400.
5. MVA-spesifikasjon (VAT report) with multiple SAF-T codes, reversals,
   non-reportable codes, and reconciliation to booked output/input VAT.
6. Pure-Python PDF (magic bytes, pypdf parseability, Norwegian formatting,
   multi-page pagination, zero em dashes) and Norwegian Excel CSV (UTF-8 BOM,
   semicolon delimiter, comma decimals, formula-injection escaping).
7. Cross-company, sibling-company, and agent-key isolation across all endpoints.
"""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from pypdf import PdfReader

from myntos.domain.faktura.payments import today_in_norway
from tests.conftest import agent_header, register, write
from tests.test_arsoppgjor_api import (
    LAST_YEAR,
    _a_profitable_year,
    _books,
    _close,
    _line,
    _post_opening,
)
from tests.test_cashflow_api import THIS_YEAR, record
from tests.test_faktura_api import (
    create_draft,
    issue,
    make_company,
    signed_in_company,
)

EM_DASH = "\u2014"
REASON = "Dokumentert leverandørfaktura og avsetning i henhold til avtale."


def _parse_pdf_text(content: bytes) -> tuple[int, str]:
    assert content.startswith(b"%PDF-1.4\n")
    reader = PdfReader(io.BytesIO(content))
    assert len(reader.pages) >= 1
    full_text = "\n".join((page.extract_text() or "") for page in reader.pages)
    assert EM_DASH not in full_text
    return len(reader.pages), full_text


def _parse_norwegian_csv(content: bytes) -> list[list[str]]:
    assert content.startswith(b"\xef\xbb\xbf"), "CSV must start with UTF-8 BOM for Excel"
    decoded = content.decode("utf-8-sig")
    assert EM_DASH not in decoded
    assert "\r\n" in decoded
    return list(csv.reader(io.StringIO(decoded), delimiter=";"))


def _create_party(
    client: TestClient,
    company_id: int,
    *,
    party_type: str,
    name: str,
    orgnr: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "party_type": party_type,
        "name": name,
        "address_line": "Storgata 1",
        "postal_code": "0155",
        "city": "Oslo",
    }
    if orgnr is not None:
        payload["orgnr"] = orgnr
    response = write(client, "POST", f"/api/v1/companies/{company_id}/parties", json=payload)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _post_manual(
    client: TestClient,
    company_id: int,
    *,
    on: date,
    description: str,
    lines: list[dict[str, Any]],
) -> dict[str, Any]:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/manuelt-bilag",
        json={
            "occurred_on": on.isoformat(),
            "description": description,
            "explanation": REASON,
            "lines": lines,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _pay_invoice(
    client: TestClient,
    company_id: int,
    document_id: int,
    *,
    paid_on: date,
    amount: str,
) -> None:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/faktura/{document_id}/innbetalinger",
        json={"paid_on": paid_on.isoformat(), "amount": amount, "payment_method": "bank"},
    )
    assert response.status_code == 201, response.text


# --- 1. Period-filtered Resultatregnskap & Balanse --------------------------------


def test_period_filtered_resultat_and_balanse_preserves_yearly_backwards_compat(
    client: TestClient,
) -> None:
    company = _books(client)
    _post_opening(
        client, company["id"], [_line("1920", debit="20000.00"), _line("2000", credit="20000.00")]
    )
    # Q1 sale (10 000 net) and Q2 sale (4 000 net) + Q2 cost (1 000 net).
    assert (
        record(
            client,
            company["id"],
            type_code="salg_hoy_sats",
            occurred_on=f"{LAST_YEAR}-02-15",
            gross_amount="12500.00",
        ).status_code
        == 201
    )
    assert (
        record(
            client,
            company["id"],
            type_code="salg_hoy_sats",
            occurred_on=f"{LAST_YEAR}-05-10",
            gross_amount="5000.00",
        ).status_code
        == 201
    )
    assert (
        record(
            client,
            company["id"],
            type_code="kontorrekvisita",
            occurred_on=f"{LAST_YEAR}-05-20",
            gross_amount="1250.00",
        ).status_code
        == 201
    )

    # Without fra/til: backwards compatible shape, period is None.
    plain = client.get(f"/api/v1/companies/{company['id']}/regnskap")
    assert plain.status_code == 200, plain.text
    plain_json = plain.json()
    assert plain_json["company_id"] == company["id"]
    assert plain_json["period"] is None
    assert len(plain_json["years"]) >= 1

    # Q1 custom period: only February sale is in resultat; balanse per March 31 balances.
    q1 = client.get(
        f"/api/v1/companies/{company['id']}/regnskap",
        params={"fra": f"{LAST_YEAR}-01-01", "til": f"{LAST_YEAR}-03-31"},
    )
    assert q1.status_code == 200, q1.text
    q1_data = q1.json()
    assert q1_data["period"] is not None
    assert q1_data["years"], "yearly figures stay populated for backwards compatibility"
    q1_res = {line["key"]: Decimal(line["amount"]) for line in q1_data["period"]["resultat"]}
    q1_bal = {line["key"]: Decimal(line["amount"]) for line in q1_data["period"]["balanse"]}
    assert q1_res["salgsinntekter"] == Decimal("10000.00")
    assert q1_res["arsresultat"] == Decimal("10000.00")
    assert q1_bal["bankinnskudd"] == Decimal("32500.00")
    assert q1_bal["udisponert_resultat"] == Decimal("10000.00")
    assert q1_bal["eiendeler"] == q1_bal["egenkapital_og_gjeld"] == Decimal("32500.00")

    # Q2 custom period: only May entries in resultat; balanse per June 30 carries IB+Q1+Q2.
    q2 = client.get(
        f"/api/v1/companies/{company['id']}/regnskap",
        params={"fra": f"{LAST_YEAR}-04-01", "til": f"{LAST_YEAR}-06-30"},
    )
    assert q2.status_code == 200, q2.text
    q2_res = {line["key"]: Decimal(line["amount"]) for line in q2.json()["period"]["resultat"]}
    q2_bal = {line["key"]: Decimal(line["amount"]) for line in q2.json()["period"]["balanse"]}
    assert q2_res["salgsinntekter"] == Decimal("4000.00")
    assert q2_res["driftskostnader"] == Decimal("1000.00")
    assert q2_res["arsresultat"] == Decimal("3000.00")
    assert q2_bal["udisponert_resultat"] == Decimal("13000.00")
    assert q2_bal["eiendeler"] == q2_bal["egenkapital_og_gjeld"]

    # Validation refusals: half range and inverted range.
    bad1 = client.get(
        f"/api/v1/companies/{company['id']}/regnskap", params={"fra": f"{LAST_YEAR}-01-01"}
    )
    assert bad1.status_code == 422
    assert bad1.json()["code"] == "invalid_report_period"

    bad2 = client.get(
        f"/api/v1/companies/{company['id']}/regnskap",
        params={"fra": f"{LAST_YEAR}-06-30", "til": f"{LAST_YEAR}-04-01"},
    )
    assert bad2.status_code == 422
    assert bad2.json()["code"] == "invalid_report_period"

    # Exports: both yearly and period PDF + CSV.
    for params in ({}, {"fra": f"{LAST_YEAR}-04-01", "til": f"{LAST_YEAR}-06-30"}):
        pdf = client.get(f"/api/v1/companies/{company['id']}/regnskap/pdf", params=params)
        assert pdf.status_code == 200
        assert pdf.headers["content-type"] == "application/pdf"
        _, text = _parse_pdf_text(pdf.content)
        assert "Resultatregnskap" in text
        assert "Side 1 av" in text

        csv_resp = client.get(f"/api/v1/companies/{company['id']}/regnskap/csv", params=params)
        assert csv_resp.status_code == 200
        assert "text/csv" in csv_resp.headers["content-type"]
        rows = _parse_norwegian_csv(csv_resp.content)
        assert any("Resultatregnskap" in cell for row in rows for cell in row)


# --- 2. Saldobalanse (Trial Balance) ----------------------------------------------


def test_saldobalanse_respects_ib_avs_closed_and_unclosed_years_and_balances(
    client: TestClient,
) -> None:
    company = _books(client)
    _post_opening(
        client, company["id"], [_line("1920", debit="30000.00"), _line("2000", credit="30000.00")]
    )
    # Profitable LAST_YEAR (10 000 sales net, 1 000 cost net), still OPEN first.
    _a_profitable_year(client, company["id"])

    # Full LAST_YEAR: IB voucher on Jan 1 lands in opening_balance, NOT period_debit/credit.
    tb_last = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/saldobalanse",
        params={"fra": f"{LAST_YEAR}-01-01", "til": f"{LAST_YEAR}-12-31"},
    )
    assert tb_last.status_code == 200, tb_last.text
    tb_data = tb_last.json()
    by_no = {r["account_number"]: r for r in tb_data["rows"]}
    assert Decimal(by_no["1920"]["opening_balance"]) == Decimal("30000.00")
    assert Decimal(by_no["2000"]["opening_balance"]) == Decimal("-30000.00")
    assert Decimal(by_no["2000"]["period_credit"]) == Decimal("0.00")
    assert Decimal(by_no["3000"]["opening_balance"]) == Decimal("0.00")
    assert Decimal(by_no["3000"]["period_credit"]) == Decimal("10000.00")
    assert Decimal(by_no["3000"]["closing_balance"]) == Decimal("-10000.00")
    totals = tb_data["totals"]
    assert totals["balanced"] is True
    assert (
        Decimal(totals["opening_debit"]) == Decimal(totals["opening_credit"]) == Decimal("30000.00")
    )
    assert Decimal(totals["period_debit"]) == Decimal(totals["period_credit"])
    assert Decimal(totals["closing_debit"]) == Decimal(totals["closing_credit"])

    # THIS_YEAR while LAST_YEAR is STILL OPEN: derived equity row preserves debit == credit.
    tb_open_next = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/saldobalanse",
        params={"fra": f"{THIS_YEAR}-01-01", "til": f"{THIS_YEAR}-12-31"},
    ).json()
    assert tb_open_next["totals"]["balanced"] is True
    assert Decimal(tb_open_next["undisposed_prior_result"]) == Decimal("9000.00")
    derived_rows = [r for r in tb_open_next["rows"] if r["is_derived"]]
    assert len(derived_rows) == 1
    assert Decimal(derived_rows[0]["opening_balance"]) == Decimal("-9000.00")

    # Now close LAST_YEAR (AVS with 1 980 tax -> 7 020 to equity 2050).
    assert _close(client, company["id"], skattekostnad="1980.00").status_code == 201
    assert (
        record(
            client,
            company["id"],
            type_code="salg_hoy_sats",
            occurred_on=f"{THIS_YEAR}-02-10",
            gross_amount="2500.00",
        ).status_code
        == 201
    )

    # THIS_YEAR after closing LAST_YEAR: zero undisposed prior result, no derived row,
    # 2050 carries 7 020 credit into IB, P&L starts at 0.
    tb_closed_next = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/saldobalanse",
        params={"fra": f"{THIS_YEAR}-01-01", "til": f"{THIS_YEAR}-12-31"},
    ).json()
    assert tb_closed_next["totals"]["balanced"] is True
    assert Decimal(tb_closed_next["undisposed_prior_result"]) == Decimal("0.00")
    assert all(not r["is_derived"] for r in tb_closed_next["rows"])
    next_by_no = {r["account_number"]: r for r in tb_closed_next["rows"]}
    assert Decimal(next_by_no["2050"]["opening_balance"]) == Decimal("-7020.00")
    assert Decimal(next_by_no["3000"]["opening_balance"]) == Decimal("0.00")
    assert Decimal(next_by_no["3000"]["period_credit"]) == Decimal("2000.00")

    # Mid-year Q2 period: 3000 carries Feb sale (-2 000) as IB into April 1!
    tb_q2 = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/saldobalanse",
        params={"fra": f"{THIS_YEAR}-04-01", "til": f"{THIS_YEAR}-06-30"},
    ).json()
    assert tb_q2["totals"]["balanced"] is True
    q2_by_no = {r["account_number"]: r for r in tb_q2["rows"]}
    assert Decimal(q2_by_no["3000"]["opening_balance"]) == Decimal("-2000.00")
    assert Decimal(q2_by_no["3000"]["period_credit"]) == Decimal("0.00")
    assert Decimal(q2_by_no["3000"]["closing_balance"]) == Decimal("-2000.00")

    # Multi-page PDF export with inkluder_null=true to verify pagination & headers/footers.
    pdf = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/saldobalanse/pdf",
        params={"fra": f"{THIS_YEAR}-01-01", "til": f"{THIS_YEAR}-12-31", "inkluder_null": "true"},
    )
    assert pdf.status_code == 200
    page_count, pdf_text = _parse_pdf_text(pdf.content)
    assert page_count >= 2, "full chart of accounts with inkluder_null=true should paginate"
    assert f"Side 1 av {page_count}" in pdf_text
    assert f"Side {page_count} av {page_count}" in pdf_text
    assert "Saldobalanse" in pdf_text

    # CSV export check.
    csv_resp = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/saldobalanse/csv",
        params={"fra": f"{THIS_YEAR}-01-01", "til": f"{THIS_YEAR}-12-31"},
    )
    assert csv_resp.status_code == 200
    csv_rows = _parse_norwegian_csv(csv_resp.content)
    row_3000 = next(r for r in csv_rows if r and r[0] == "3000")
    assert row_3000[5] == "2000,00"
    assert row_3000[7] == "-2000,00"


# --- 3. Hovedbok (General Ledger specification) -----------------------------------


def test_hovedbok_chronological_lines_running_balance_and_exports(client: TestClient) -> None:
    company = _books(client)
    _post_opening(
        client, company["id"], [_line("1920", debit="10000.00"), _line("2000", credit="10000.00")]
    )
    assert (
        record(
            client,
            company["id"],
            type_code="salg_hoy_sats",
            occurred_on=f"{LAST_YEAR}-02-01",
            gross_amount="2500.00",
            description="Salg februar",
        ).status_code
        == 201
    )
    assert (
        record(
            client,
            company["id"],
            type_code="kontorrekvisita",
            occurred_on=f"{LAST_YEAR}-02-15",
            gross_amount="625.00",
            description="Penn og papir",
        ).status_code
        == 201
    )

    # Full general ledger proves total_debit == total_credit.
    gl_all = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/hovedbok",
        params={"fra": f"{LAST_YEAR}-01-01", "til": f"{LAST_YEAR}-12-31"},
    )
    assert gl_all.status_code == 200, gl_all.text
    gl_data = gl_all.json()
    assert Decimal(gl_data["total_debit"]) == Decimal(gl_data["total_credit"])
    assert gl_data["line_count"] > 0

    # Filtered to 1920: IB 10 000 -> +2 500 = 12 500 -> -625 = 11 875.
    gl_1920 = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/hovedbok",
        params={"fra": f"{LAST_YEAR}-01-01", "til": f"{LAST_YEAR}-12-31", "konto": "1920"},
    )
    assert gl_1920.status_code == 200, gl_1920.text
    acc = gl_1920.json()["accounts"][0]
    assert acc["account_number"] == "1920"
    assert Decimal(acc["opening_balance"]) == Decimal("10000.00")
    assert len(acc["lines"]) == 2
    assert Decimal(acc["lines"][0]["running_balance"]) == Decimal("12500.00")
    assert Decimal(acc["lines"][1]["running_balance"]) == Decimal("11875.00")
    assert Decimal(acc["closing_balance"]) == Decimal("11875.00")

    # Unknown account -> 404 account_not_found.
    missing = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/hovedbok",
        params={"fra": f"{LAST_YEAR}-01-01", "til": f"{LAST_YEAR}-12-31", "konto": "9999"},
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "account_not_found"

    # PDF & CSV exports.
    pdf = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/hovedbok/pdf",
        params={"fra": f"{LAST_YEAR}-01-01", "til": f"{LAST_YEAR}-12-31", "konto": "1920"},
    )
    assert pdf.status_code == 200
    _, text = _parse_pdf_text(pdf.content)
    assert "1920" in text
    assert "11 875,00" in text

    csv_resp = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/hovedbok/csv",
        params={"fra": f"{LAST_YEAR}-01-01", "til": f"{LAST_YEAR}-12-31", "konto": "1920"},
    )
    assert csv_resp.status_code == 200
    rows = _parse_norwegian_csv(csv_resp.content)
    assert any(r and r[0] == "1920" and r[4] == "UB" and r[10] == "11875,00" for r in rows)


# --- 4. Kunde- og leverandørspesifikasjon (Reskontro & Aging) ---------------------


def test_kundespesifikasjon_aging_buckets_payments_credit_notes_and_reconciliation(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    today = today_in_norway()
    cutoff = today + timedelta(days=120)

    customer_a = _create_party(
        client, company["id"], party_type="kunde", name="Alfa Kunde AS", orgnr="910000020"
    )
    customer_b = _create_party(
        client, company["id"], party_type="kunde", name="=Beta Formel AS", orgnr="915933149"
    )

    # Issue an invoice with a specific due_date and net unit price (25% VAT -> gross 1.25x).
    def _issue_for(party_id: int, name: str, due: date, net: str) -> dict[str, Any]:
        draft = create_draft(
            client,
            company["id"],
            party_id=party_id,
            buyer_name=name,
            due_date=due.isoformat(),
            lines=[
                {
                    "description": f"Leveranse forfall {due.isoformat()}",
                    "quantity": "1",
                    "unit_price": net,
                    "tax_code": "3",
                }
            ],
        )
        res = issue(client, company["id"], draft["id"])
        assert res.status_code == 201, res.text
        return dict(res.json())

    # 5 invoices for customer_a spanning all 5 aging buckets relative to `cutoff`:
    # - Ikke forfalt: due = cutoff + 10 days -> gross 1 000.00
    # - 1-30 dager: due = cutoff - 15 days -> gross 2 000.00, partially paid 500 -> open 1 500.00
    # - 31-60 dager: due = cutoff - 45 days -> gross 3 000.00
    # - 61-90 dager: due = cutoff - 75 days -> gross 4 000.00
    # - Over 90 dager: due = cutoff - 105 days -> gross 5 000.00
    # Plus a 6th invoice credited in full (must net to 0.00!).
    _issue_for(customer_a["id"], "Alfa Kunde AS", cutoff + timedelta(days=10), "800.00")
    inv_partial = _issue_for(
        customer_a["id"], "Alfa Kunde AS", cutoff - timedelta(days=15), "1600.00"
    )
    _issue_for(customer_a["id"], "Alfa Kunde AS", cutoff - timedelta(days=45), "2400.00")
    _issue_for(customer_a["id"], "Alfa Kunde AS", cutoff - timedelta(days=75), "3200.00")
    _issue_for(customer_a["id"], "Alfa Kunde AS", cutoff - timedelta(days=105), "4000.00")
    inv_credited = _issue_for(
        customer_a["id"], "Alfa Kunde AS", cutoff - timedelta(days=20), "1000.00"
    )

    # Partial payment of 500.00 on inv_partial (paid today, which is <= cutoff).
    _pay_invoice(client, company["id"], inv_partial["id"], paid_on=today, amount="500.00")

    # Credit inv_credited in full.
    cred = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/faktura/{inv_credited['id']}/kreditnota",
        json={},
    )
    assert cred.status_code == 201, cred.text

    # Customer B: one invoice gross 1 250.00 paid in full today.
    inv_b = _issue_for(customer_b["id"], "=Beta Formel AS", cutoff - timedelta(days=5), "1000.00")
    _pay_invoice(client, company["id"], inv_b["id"], paid_on=today, amount="1250.00")

    res = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/reskontro",
        params={"type": "kunde", "fra": today.isoformat(), "per": cutoff.isoformat()},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["reconciles"] is True
    assert Decimal(data["unallocated_balance"]) == Decimal("0.00")
    assert Decimal(data["totals"]["closing_balance"]) == Decimal(data["control_account_balance"])
    assert Decimal(data["control_account_balance"]) == Decimal("14500.00")

    by_name = {p["name"]: p for p in data["parties"]}
    alfa = by_name["Alfa Kunde AS"]
    assert Decimal(alfa["closing_balance"]) == Decimal("14500.00")
    aging = alfa["aging"]
    assert Decimal(aging["ikke_forfalt"]) == Decimal("1000.00")
    assert Decimal(aging["dager_1_30"]) == Decimal("1500.00")
    assert Decimal(aging["dager_31_60"]) == Decimal("3000.00")
    assert Decimal(aging["dager_61_90"]) == Decimal("4000.00")
    assert Decimal(aging["over_90"]) == Decimal("5000.00")
    assert (
        Decimal(aging["ikke_forfalt"])
        + Decimal(aging["dager_1_30"])
        + Decimal(aging["dager_31_60"])
        + Decimal(aging["dager_61_90"])
        + Decimal(aging["over_90"])
    ) == Decimal(alfa["closing_balance"])

    # Customer B had movements in the period and closed to 0.00.
    beta = by_name["=Beta Formel AS"]
    assert Decimal(beta["closing_balance"]) == Decimal("0.00")
    assert beta["open_items"] == []

    # Historical as-of accuracy: before the invoice was issued (yesterday), nothing is owed yet.
    before_issue = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/reskontro",
        params={"type": "kunde", "per": (today - timedelta(days=1)).isoformat()},
    ).json()
    assert Decimal(before_issue["control_account_balance"]) == Decimal("0.00")
    assert before_issue["parties"] == []

    # Verify CSV formula-injection escaping on "=Beta Formel AS" and PDF rendering.
    csv_resp = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/reskontro/csv",
        params={"type": "kunde", "fra": today.isoformat(), "per": cutoff.isoformat()},
    )
    assert csv_resp.status_code == 200
    csv_rows = _parse_norwegian_csv(csv_resp.content)
    assert any(r and len(r) > 1 and r[1] == "'=Beta Formel AS" for r in csv_rows)

    pdf_resp = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/reskontro/pdf",
        params={"type": "kunde", "fra": today.isoformat(), "per": cutoff.isoformat()},
    )
    assert pdf_resp.status_code == 200
    _, pdf_text = _parse_pdf_text(pdf_resp.content)
    assert "Kundespesifikasjon" in pdf_text
    assert "14 500,00" in pdf_text

    # Now book an unallocated manual posting on 1500 (party_id=None) -> reconciles becomes False
    # while totals.closing_balance + unallocated_balance STILL equals control_account_balance!
    _post_manual(
        client,
        company["id"],
        on=today,
        description="Ufordelt kundefordring",
        lines=[
            {"account_number": "1500", "debit": "250.00", "credit": "0.00"},
            {"account_number": "1920", "debit": "0.00", "credit": "250.00"},
        ],
    )
    res_unalloc = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/reskontro",
        params={"type": "kunde", "fra": today.isoformat(), "per": cutoff.isoformat()},
    ).json()
    assert res_unalloc["reconciles"] is False
    assert Decimal(res_unalloc["unallocated_balance"]) == Decimal("250.00")
    assert Decimal(res_unalloc["totals"]["closing_balance"]) + Decimal(
        res_unalloc["unallocated_balance"]
    ) == Decimal(res_unalloc["control_account_balance"])


def test_leverandorspesifikasjon_fifo_reversals_and_reconciliation_to_2400(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    supplier = _create_party(
        client, company["id"], party_type="leverandor", name="Fjord Grossist AS"
    )

    # Older payable on Jan 10 (5 000 kr) + newer payable on Mar 10 (3 000 kr) -> reverse newer!
    _post_manual(
        client,
        company["id"],
        on=date(THIS_YEAR, 1, 10),
        description="Varekjøp januar",
        lines=[
            {"account_number": "4000", "debit": "5000.00", "credit": "0.00"},
            {
                "account_number": "2400",
                "debit": "0.00",
                "credit": "5000.00",
                "party_id": supplier["id"],
            },
        ],
    )
    newer = _post_manual(
        client,
        company["id"],
        on=date(THIS_YEAR, 3, 10),
        description="Feilført kjøp mars",
        lines=[
            {"account_number": "4000", "debit": "3000.00", "credit": "0.00"},
            {
                "account_number": "2400",
                "debit": "0.00",
                "credit": "3000.00",
                "party_id": supplier["id"],
            },
        ],
    )
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/manuelt-bilag/{newer['id']}/reversering",
        json={"explanation": "Dobbeltføring som reverseres i mars."},
    )
    assert rev.status_code == 201, rev.text

    # Partial payment of 2 000 kr on Mar 20 -> leaves 3 000 kr open from Jan 10!
    _post_manual(
        client,
        company["id"],
        on=date(THIS_YEAR, 3, 20),
        description="Delbetaling leverandør",
        lines=[
            {
                "account_number": "2400",
                "debit": "2000.00",
                "credit": "0.00",
                "party_id": supplier["id"],
            },
            {"account_number": "1920", "debit": "0.00", "credit": "2000.00"},
        ],
    )

    # As of April 25 (105 days after Jan 10 -> Over 90 dager!):
    # Verifies reversing the March bill cancelled the March bill, NOT the January bill!
    res = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/reskontro",
        params={"type": "leverandor", "per": f"{THIS_YEAR}-04-25"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["party_type"] == "leverandor"
    assert data["reconciles"] is True
    assert Decimal(data["control_account_balance"]) == Decimal("3000.00")
    assert Decimal(data["totals"]["closing_balance"]) == Decimal("3000.00")
    row = data["parties"][0]
    assert row["name"] == "Fjord Grossist AS"
    assert Decimal(row["closing_balance"]) == Decimal("3000.00")
    assert Decimal(row["aging"]["over_90"]) == Decimal("3000.00")
    assert Decimal(row["aging"]["ikke_forfalt"]) == Decimal("0.00")

    pdf = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/reskontro/pdf",
        params={"type": "leverandor", "per": f"{THIS_YEAR}-04-25"},
    )
    assert pdf.status_code == 200
    assert pdf.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in pdf.headers["content-security-policy"]
    _, text = _parse_pdf_text(pdf.content)
    assert "Leverandørspesifikasjon" in text
    assert "Fjord Grossist AS" in text


def test_leverandorspesifikasjon_uses_supplier_invoice_due_dates_and_settlements(
    client: TestClient,
) -> None:
    """Registered supplier invoices age by exact due_date and net linked payments/reversals."""
    company = signed_in_company(client)
    today = today_in_norway()
    cutoff = today + timedelta(days=80)
    supplier = _create_party(
        client, company["id"], party_type="leverandor", name="Nordic Leverandør AS"
    )

    def _register_bill(
        invoice_number: str,
        *,
        invoice_date: date,
        due_date: date,
        gross_amount: str,
        is_credit_note: bool = False,
    ) -> dict[str, Any]:
        resp = write(
            client,
            "POST",
            f"/api/v1/companies/{company['id']}/leverandorfakturaer",
            json={
                "party_id": supplier["id"],
                "invoice_number": invoice_number,
                "invoice_date": invoice_date.isoformat(),
                "due_date": due_date.isoformat(),
                "type_code": "kontorrekvisita",
                "gross_amount": gross_amount,
                "is_credit_note": is_credit_note,
            },
        )
        assert resp.status_code == 201, resp.text
        return dict(resp.json())

    # 1. Not due yet as of cutoff (due cutoff + 5): 1 000.00
    _register_bill(
        "LF-100", invoice_date=today, due_date=cutoff + timedelta(days=5), gross_amount="1000.00"
    )
    # 2. 20 days overdue as of cutoff (due cutoff - 20): 2 500.00, partially paid 500.00 -> 2 000.00
    bill_partial = _register_bill(
        "LF-200", invoice_date=today, due_date=cutoff - timedelta(days=20), gross_amount="2500.00"
    )
    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{bill_partial['id']}/betalinger",
        json={"paid_on": today.isoformat(), "amount": "500.00", "payment_method": "bank"},
    )
    assert pay.status_code == 201, pay.text
    # 3. 70 days overdue as of cutoff (due cutoff - 70): 4 000.00
    _register_bill(
        "LF-300", invoice_date=today, due_date=cutoff - timedelta(days=70), gross_amount="4000.00"
    )
    # 4. Reversed bill: 3 000.00 -> must net to 0.00 and not appear in open items!
    bill_rev = _register_bill(
        "LF-400", invoice_date=today, due_date=cutoff - timedelta(days=40), gross_amount="3000.00"
    )
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/leverandorfakturaer/{bill_rev['id']}/reversering",
    )
    assert rev.status_code == 201, rev.text

    res = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/reskontro",
        params={"type": "leverandor", "fra": today.isoformat(), "per": cutoff.isoformat()},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["reconciles"] is True
    assert Decimal(data["control_account_balance"]) == Decimal("7000.00")
    row = data["parties"][0]
    assert Decimal(row["closing_balance"]) == Decimal("7000.00")
    assert Decimal(row["aging"]["ikke_forfalt"]) == Decimal("1000.00")
    assert Decimal(row["aging"]["dager_1_30"]) == Decimal("2000.00")
    assert Decimal(row["aging"]["dager_31_60"]) == Decimal("0.00")
    assert Decimal(row["aging"]["dager_61_90"]) == Decimal("4000.00")
    assert Decimal(row["aging"]["over_90"]) == Decimal("0.00")
    refs = {item["reference"] for item in row["open_items"]}
    assert refs == {
        "Leverandørfaktura LF-100",
        "Leverandørfaktura LF-200",
        "Leverandørfaktura LF-300",
    }


# --- 5. MVA-spesifikasjon (VAT report) --------------------------------------------


def test_mva_spesifikasjon_reconciles_booked_vat_handles_reversals_and_exports(
    client: TestClient,
) -> None:
    company = signed_in_company(client)

    # 1. Sale 25% (code 3): gross 12 500 -> basis 10 000, output VAT 2 500.
    assert (
        record(
            client,
            company["id"],
            type_code="salg_hoy_sats",
            occurred_on=f"{THIS_YEAR}-01-15",
            gross_amount="12500.00",
            description="Konsulenttimer januar",
        ).status_code
        == 201
    )
    # 2. Purchase 25% (code 1): gross 2 500 -> basis 2 000, input VAT 500.
    assert (
        record(
            client,
            company["id"],
            type_code="kontorrekvisita",
            occurred_on=f"{THIS_YEAR}-01-20",
            gross_amount="2500.00",
            description="Skriverpapir",
        ).status_code
        == 201
    )
    # 3. Reversed purchase (gross 1 250 -> nets to 0).
    wrong = record(
        client,
        company["id"],
        type_code="kontorrekvisita",
        occurred_on=f"{THIS_YEAR}-02-05",
        gross_amount="1250.00",
        description="Feil bilag",
    )
    assert wrong.status_code == 201
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{company['id']}/cashflow/{wrong.json()['id']}/reversal",
    )
    assert rev.status_code == 201, rev.text

    # 4. Non-reportable code 0 expense (gross 500 -> basis 500, VAT 0).
    assert (
        record(
            client,
            company["id"],
            type_code="kontorrekvisita",
            occurred_on=f"{THIS_YEAR}-02-10",
            gross_amount="500.00",
            tax_code="0",
            description="Uten mva",
        ).status_code
        == 201
    )

    resp = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/mva-spesifikasjon",
        params={"fra": f"{THIS_YEAR}-01-01", "til": f"{THIS_YEAR}-02-28"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert Decimal(data["total_output_vat"]) == Decimal("2500.00")
    assert Decimal(data["total_input_vat"]) == Decimal("500.00")
    assert Decimal(data["net_vat"]) == Decimal("2000.00")

    by_code = {(s["standard_tax_code"], s["side"]): s for s in data["summary"]}
    assert Decimal(by_code[("3", "utgaaende")]["basis"]) == Decimal("10000.00")
    assert Decimal(by_code[("3", "utgaaende")]["vat_amount"]) == Decimal("2500.00")
    assert Decimal(by_code[("1", "inngaaende")]["basis"]) == Decimal("2000.00")
    assert Decimal(by_code[("1", "inngaaende")]["vat_amount"]) == Decimal("-500.00")
    assert by_code[("0", "ikke_rapporterbar")]["is_reportable"] is False
    assert Decimal(by_code[("0", "ikke_rapporterbar")]["vat_amount"]) == Decimal("0.00")
    # 1 sale + 1 purchase + 1 reversed purchase + 1 reversal + 1 code-0 purchase = 5 taxed lines.
    assert len(data["lines"]) == 5

    # Compare directly with /mva/termin for Termin 1!
    termin = client.get(
        f"/api/v1/companies/{company['id']}/mva/termin",
        params={"aar": THIS_YEAR, "termin": 1},
    )
    assert termin.status_code == 200, termin.text
    assert Decimal(termin.json()["fastsatt_merverdiavgift"]) == Decimal(data["net_vat"])

    # PDF & CSV exports.
    pdf = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/mva-spesifikasjon/pdf",
        params={"fra": f"{THIS_YEAR}-01-01", "til": f"{THIS_YEAR}-02-28"},
    )
    assert pdf.status_code == 200
    _, text = _parse_pdf_text(pdf.content)
    assert "MVA-spesifikasjon" in text
    assert "2 000,00" in text

    csv_resp = client.get(
        f"/api/v1/companies/{company['id']}/regnskap/mva-spesifikasjon/csv",
        params={"fra": f"{THIS_YEAR}-01-01", "til": f"{THIS_YEAR}-02-28"},
    )
    assert csv_resp.status_code == 200
    csv_rows = _parse_norwegian_csv(csv_resp.content)
    assert any(r and r[0] == "3" and r[7] == "2500,00" for r in csv_rows)


# --- 6. Cross-company, sibling-company & agent-key isolation ----------------------


def test_statutory_reports_isolate_sibling_companies_and_allow_read_agent_key(
    client: TestClient,
) -> None:
    session = register(client, "revisor@example.no", full_name="Kari Revisor")
    org_id = session["memberships"][0]["organization_id"]
    company_a = make_company(client, org_id, orgnr="910000004", name="Selskap Alpha AS")
    company_b = make_company(client, org_id, orgnr="910000012", name="Hemmelig Beta AS")

    # Post exclusively into Company B (sibling in same organization!).
    party_b = _create_party(
        client, company_b["id"], party_type="kunde", name="Hemmelig Kunde B", orgnr="915933149"
    )
    draft_b = create_draft(
        client,
        company_b["id"],
        party_id=party_b["id"],
        buyer_name="Hemmelig Kunde B",
        lines=[
            {
                "description": "Konfidensiell leveranse",
                "quantity": "1",
                "unit_price": "9999.00",
                "tax_code": "3",
            }
        ],
    )
    assert issue(client, company_b["id"], draft_b["id"]).status_code == 201

    # Company A must see ZERO figures and ZERO text from Company B across every JSON/PDF/CSV route.
    date_params = {"fra": f"{THIS_YEAR}-01-01", "til": f"{THIS_YEAR}-12-31"}
    for suffix, params in (
        ("/regnskap", date_params),
        ("/regnskap/saldobalanse", date_params),
        ("/regnskap/hovedbok", date_params),
        ("/regnskap/reskontro", {"type": "kunde", "per": f"{THIS_YEAR}-12-31"}),
        ("/regnskap/mva-spesifikasjon", date_params),
    ):
        resp_a = client.get(f"/api/v1/companies/{company_a['id']}{suffix}", params=params)
        assert resp_a.status_code == 200, resp_a.text
        assert "Hemmelig" not in resp_a.text
        assert "9999" not in resp_a.text

        pdf_a = client.get(f"/api/v1/companies/{company_a['id']}{suffix}/pdf", params=params)
        assert pdf_a.status_code == 200
        _, pdf_text = _parse_pdf_text(pdf_a.content)
        assert "Hemmelig" not in pdf_text
        assert "9 999" not in pdf_text

        csv_a = client.get(f"/api/v1/companies/{company_a['id']}{suffix}/csv", params=params)
        assert csv_a.status_code == 200
        assert b"Hemmelig" not in csv_a.content

    # Read-only agent key for Company B can call all 15 routes for Company B,
    # and is refused with 404 on Company A (sibling pin wall).
    key_headers = agent_header(client, company_b["id"], scopes=("read",))
    all_routes = [
        ("/regnskap", date_params),
        ("/regnskap/pdf", date_params),
        ("/regnskap/csv", date_params),
        ("/regnskap/saldobalanse", date_params),
        ("/regnskap/saldobalanse/pdf", date_params),
        ("/regnskap/saldobalanse/csv", date_params),
        ("/regnskap/hovedbok", date_params),
        ("/regnskap/hovedbok/pdf", date_params),
        ("/regnskap/hovedbok/csv", date_params),
        ("/regnskap/reskontro", {"type": "kunde", "per": f"{THIS_YEAR}-12-31"}),
        ("/regnskap/reskontro/pdf", {"type": "kunde", "per": f"{THIS_YEAR}-12-31"}),
        ("/regnskap/reskontro/csv", {"type": "kunde", "per": f"{THIS_YEAR}-12-31"}),
        ("/regnskap/mva-spesifikasjon", date_params),
        ("/regnskap/mva-spesifikasjon/pdf", date_params),
        ("/regnskap/mva-spesifikasjon/csv", date_params),
    ]
    for suffix, params in all_routes:
        ok = client.get(
            f"/api/v1/companies/{company_b['id']}{suffix}", params=params, headers=key_headers
        )
        assert ok.status_code == 200, (
            f"{suffix} failed for own key: {ok.status_code} {ok.text[:200]}"
        )
        denied = client.get(
            f"/api/v1/companies/{company_a['id']}{suffix}", params=params, headers=key_headers
        )
        assert denied.status_code == 404, (
            f"{suffix} leaked to sibling company key: {denied.status_code}"
        )
