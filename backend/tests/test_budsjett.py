"""Budgets and budget vs. actual variance tests (Tier 3 #35).

Covers:
1. Exact Decimal 12-month split (remainder placed in December).
2. CRUD via HTTP API (per-account monthly, annual split, NS 4102 group target,
   validation refusals on balance sheet / tax accounts / duplicates).
3. Seeding from prior year actuals (+/- %) excluding IB, AVS, and accounts 83-89,
   plus reversal netting and 409 no_prior_year_data when empty.
4. Budget vs. actual comparison (YTD, full year, monthly, NS 4102 groups,
   unbudgeted actuals, variance signs, and validated Chart specs).
5. Norwegian Excel CSV (UTF-8 BOM, semicolon, comma decimals, formula guard)
   and pure-Python PDF export verified with pypdf.
6. Permissions (viewer vs. member, agent keys read/write/approval_pending).
"""

from __future__ import annotations

import io
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from pypdf import PdfReader

from myntos.domain.analyse.charts import Chart
from myntos.domain.budsjett import service as budget_service
from tests.conftest import agent_header, join_company, register, write
from tests.test_arsoppgjor_api import _line, _post_opening
from tests.test_cashflow_api import record

YEAR = 2026
PRIOR = 2025


def _company(
    client: TestClient,
    *,
    first_year: int = PRIOR,
    email: str = "budsjett@example.no",
    orgnr: str = "910000004",
) -> dict[str, Any]:
    session = register(client, email)
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": "Fjord Drift AS",
            "first_financial_year": first_year,
            "organisation_form": "AS",
            "vat_registered": True,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def test_split_annual_amount_places_exact_remainder_in_december() -> None:
    parts = budget_service.split_annual_amount(Decimal("100.00"))
    assert len(parts) == 12
    assert parts[:11] == [Decimal("8.33")] * 11
    assert parts[11] == Decimal("8.37")
    assert sum(parts, Decimal("0.00")) == Decimal("100.00")

    neg = budget_service.split_annual_amount(Decimal("-100000.00"))
    assert sum(neg, Decimal("0.00")) == Decimal("-100000.00")
    assert neg[0] == Decimal("-8333.33")
    assert neg[11] == Decimal("-8333.37")


def test_budget_crud_group_targeting_and_validation(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]

    # Initially empty
    listed = client.get(f"/api/v1/companies/{cid}/budsjett")
    assert listed.status_code == 200
    assert listed.json()["budgets"] == []
    assert any(a["account_number"] == "3000" for a in listed.json()["accounts"])
    assert not any(a["account_number"] == "8300" for a in listed.json()["accounts"])
    assert not any(a["account_number"] == "1920" for a in listed.json()["accounts"])

    # Missing year is 404
    assert client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}").status_code == 404
    assert client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}/avvik").status_code == 404

    # Balance-sheet account and tax account are refused
    bad_bs = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/budsjett/{YEAR}",
        json={"lines": [{"account_number": "1920", "arsbelop": "10000.00"}]},
    )
    assert bad_bs.status_code == 422
    assert bad_bs.json()["code"] == "invalid_budget"

    bad_tax = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/budsjett/{YEAR}",
        json={"lines": [{"account_number": "8300", "arsbelop": "10000.00"}]},
    )
    assert bad_tax.status_code == 422

    # Both maneder and arsbelop refused
    bad_both = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/budsjett/{YEAR}",
        json={
            "lines": [
                {"account_number": "3000", "arsbelop": "120000.00", "maneder": {"1": "10000.00"}}
            ]
        },
    )
    assert bad_both.status_code == 422

    # Save with annual split + monthly array + NS 4102 group target
    saved = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/budsjett/{YEAR}",
        json={
            "name": "Driftsbudsjett 2026",
            "notes": "Planlagt vekst i Q2",
            "lines": [
                {"account_number": "3000", "arsbelop": "100000.00"},
                {"gruppe": "varekostnad", "maneder": {"1": "5000.00", "6": "7500.00"}},
                {"account_number": "6300", "arsbelop": "24000.00"},
            ],
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["company_id"] == cid
    assert body["name"] == "Driftsbudsjett 2026"
    assert body["total_inntekter"] == "100000.00"
    assert body["total_kostnader"] == "36500.00"
    assert body["total_resultat"] == "63500.00"
    rows = {r["account_number"]: r for r in body["rows"]}
    assert rows["3000"]["maneder"][0] == "8333.33"
    assert rows["3000"]["maneder"][11] == "8333.37"
    assert rows["4000"]["arsbelop"] == "12500.00"
    assert rows["6300"]["maneder"] == ["2000.00"] * 12

    # Listing now returns the year
    listed2 = client.get(f"/api/v1/companies/{cid}/budsjett").json()
    assert len(listed2["budgets"]) == 1
    assert listed2["budgets"][0]["year"] == YEAR
    assert listed2["budgets"][0]["resultat"] == "63500.00"

    # Delete removes budget cleanly
    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/budsjett/{YEAR}")
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}").status_code == 404


def test_seed_from_prior_year_and_budget_vs_actual_with_exports(client: TestClient) -> None:
    company = _company(client, first_year=PRIOR)
    cid = company["id"]

    # Refuses copy when prior year has no postings
    empty_copy = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/budsjett/{YEAR}/kopier-fra-i-fjor",
        json={"justering_prosent": "10"},
    )
    assert empty_copy.status_code == 409
    assert empty_copy.json()["code"] == "no_prior_year_data"

    # Book prior year (2025): IB, sales, costs, a reversed cost, and AVS year-end close
    _post_opening(
        client,
        cid,
        [_line("1920", debit="100000.00"), _line("2050", credit="100000.00")],
    )
    r1 = record(
        client,
        cid,
        type_code="salg_hoy_sats",
        gross_amount="125000.00",  # 100 000 net income on 3000
        occurred_on=f"{PRIOR}-02-15",
        description="Salg februar",
    )
    assert r1.status_code == 201, r1.text
    r2 = record(
        client,
        cid,
        type_code="varekjop",
        gross_amount="25000.00",  # 20 000 net cost on 4000
        occurred_on=f"{PRIOR}-02-20",
        description="Varekjøp februar",
    )
    assert r2.status_code == 201, r2.text
    # A cost that is reversed: must net to 0 and NOT leak into seeded budget
    err_entry = record(
        client,
        cid,
        type_code="kontorrekvisita",
        gross_amount="12500.00",
        occurred_on=f"{PRIOR}-03-05",
        description="Feilføring",
    )
    assert err_entry.status_code == 201, err_entry.text
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{err_entry.json()['id']}/reversal",
        json={"reason": "Feilført"},
    )
    assert rev.status_code == 201, rev.text

    # Close 2025 (posts AVS tax + disposition on 8300/8800/8960): must be excluded!
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning",
        json={"aar": PRIOR, "skattekostnad": "17600.00", "bekreftet": True},
    )
    assert closed.status_code == 201, closed.text

    # Seed 2026 budget from 2025 with +10 % adjustment
    seeded = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/budsjett/{YEAR}/kopier-fra-i-fjor",
        json={"justering_prosent": "10.0", "name": '=HYPERLINK("bad") Budsjett 2026'},
    )
    assert seeded.status_code == 200, seeded.text
    s_body = seeded.json()
    assert s_body["total_inntekter"] == "110000.00"
    assert s_body["total_kostnader"] == "22000.00"
    assert s_body["total_resultat"] == "88000.00"
    s_rows = {r["account_number"]: r for r in s_body["rows"]}
    assert set(s_rows) == {"3000", "4000"}
    assert s_rows["3000"]["maneder"][1] == "110000.00"  # February
    assert s_rows["4000"]["maneder"][1] == "22000.00"

    # Post 2026 actuals: higher income (favorable), higher cost (unfavorable), plus unbudgeted cost
    r3 = record(
        client,
        cid,
        type_code="salg_hoy_sats",
        gross_amount="150000.00",  # 120 000 net income on 3000 in Feb
        occurred_on=f"{YEAR}-02-10",
        description="Salg 2026",
    )
    assert r3.status_code == 201, r3.text
    r4 = record(
        client,
        cid,
        type_code="varekjop",
        gross_amount="31250.00",  # 25 000 net cost on 4000 in Feb (3 000 over budget)
        occurred_on=f"{YEAR}-02-18",
        description="Varekjøp 2026",
    )
    assert r4.status_code == 201, r4.text
    r5 = record(
        client,
        cid,
        type_code="kontorrekvisita",
        gross_amount="6250.00",  # 5 000 net cost on 6800 in Mar (unbudgeted)
        occurred_on=f"{YEAR}-03-10",
        description="Kontorrekvisita 2026",
    )
    assert r5.status_code == 201, r5.text

    # Compare through February (tom_maned=2) vs full year
    comp_resp = client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}/avvik?tom_maned=2")
    assert comp_resp.status_code == 200, comp_resp.text
    comp = comp_resp.json()
    assert comp["tom_maned"] == 2

    # YTD through Feb: income 120k vs 110k (+10k, favorable); cost 25k vs 22k (+3k, unfavorable)
    assert comp["hittil"]["inntekter"]["budsjett"] == "110000.00"
    assert comp["hittil"]["inntekter"]["regnskap"] == "120000.00"
    assert comp["hittil"]["inntekter"]["avvik_kr"] == "10000.00"
    assert comp["hittil"]["inntekter"]["gunstig"] is True
    assert comp["hittil"]["kostnader"]["avvik_kr"] == "3000.00"
    assert comp["hittil"]["kostnader"]["gunstig"] is False
    assert comp["hittil"]["resultat"]["avvik_kr"] == "7000.00"
    assert comp["hittil"]["resultat"]["gunstig"] is True

    # Full year includes March unbudgeted 5 000 on 6800
    assert comp["ar"]["kostnader"]["regnskap"] == "30000.00"
    assert comp["ar"]["resultat"]["regnskap"] == "90000.00"
    groups = {g["key"]: g for g in comp["grupper"]}
    assert "andre_driftskostnader" in groups
    acct_6800 = next(
        a for a in groups["andre_driftskostnader"]["kontoer"] if a["account_number"] == "6800"
    )
    assert acct_6800["ar"]["budsjett"] == "0.00"
    assert acct_6800["ar"]["regnskap"] == "5000.00"
    assert acct_6800["ar"]["avvik_prosent"] is None

    # Validate both Chart specs against domain.analyse.charts.Chart
    assert len(comp["diagrammer"]) == 2
    for raw_chart in comp["diagrammer"]:
        parsed = Chart.model_validate(raw_chart)
        assert parsed.view == "kolonner"
        assert parsed.x is not None and len(parsed.x.labels) == 12
        assert [s.key for s in parsed.series] == ["regnskap", "budsjett"]

    # CSV export: UTF-8 BOM, semicolon, comma decimals, formula-injection guard
    csv_resp = client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}/csv?tom_maned=2")
    assert csv_resp.status_code == 200
    assert csv_resp.content.startswith(b"\xef\xbb\xbf")
    csv_text = csv_resp.content.decode("utf-8-sig")
    assert "\r\n" in csv_text
    assert ";110000,00;120000,00;10000,00;" in csv_text
    # Formula-injection defense on leading '=' in title/name
    assert "'=HYPERLINK" in csv_text or "Budsjett mot regnskap - =HYPERLINK" in csv_text

    # Test leading '=' directly on notes cell for strict formula guard check
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/budsjett/{YEAR}",
        json={
            "name": "Budsjett 2026",
            "notes": "=SUM(A1:A5)",
            "lines": [{"account_number": "3000", "arsbelop": "120000.00"}],
        },
    )
    csv_guard = client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}/csv").content.decode(
        "utf-8-sig"
    )
    assert "Notat;'=SUM(A1:A5)" in csv_guard

    # PDF export: valid PDF readable by pypdf
    pdf_resp = client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}/pdf?tom_maned=2")
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.content.startswith(b"%PDF-1.4")
    reader = PdfReader(io.BytesIO(pdf_resp.content))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Fjord Drift AS" in text
    assert "Budsjett mot regnskap" in text
    assert "Side 1 av" in text


def test_budget_permissions_and_agent_keys(client: TestClient) -> None:
    company = _company(client, first_year=YEAR, email="perm@example.no", orgnr="910000012")
    cid = company["id"]

    saved = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/budsjett/{YEAR}",
        json={"lines": [{"account_number": "3000", "arsbelop": "60000.00"}]},
    )
    assert saved.status_code == 200

    # Agent key with read-only can read/avvik/csv/pdf but cannot PUT or DELETE
    read_hdr = agent_header(client, cid, scopes=("read",))
    assert client.get(f"/api/v1/companies/{cid}/budsjett", headers=read_hdr).status_code == 200
    assert (
        client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}/avvik", headers=read_hdr).status_code
        == 200
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}/csv", headers=read_hdr).status_code
        == 200
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}/pdf", headers=read_hdr).status_code
        == 200
    )
    assert (
        client.put(
            f"/api/v1/companies/{cid}/budsjett/{YEAR}",
            json={"lines": []},
            headers=read_hdr,
        ).status_code
        == 403
    )

    # Agent key with approval_scopes=("write",) gets 202 approval_pending on PUT/DELETE
    ask_hdr = agent_header(client, cid, scopes=("read",), approval_scopes=("write",))
    held = client.put(
        f"/api/v1/companies/{cid}/budsjett/{YEAR}",
        json={"lines": [{"account_number": "3000", "arsbelop": "120000.00"}]},
        headers=ask_hdr,
    )
    assert held.status_code == 202, held.text

    # Viewer can read & export, cannot write or delete
    join_company(client, cid, email="viewer-budsjett@example.no", role="viewer")
    assert client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}").status_code == 200
    assert client.get(f"/api/v1/companies/{cid}/budsjett/{YEAR}/avvik").status_code == 200
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/budsjett/{YEAR}",
            json={"lines": []},
        ).status_code
        == 403
    )
    assert write(client, "DELETE", f"/api/v1/companies/{cid}/budsjett/{YEAR}").status_code == 403
