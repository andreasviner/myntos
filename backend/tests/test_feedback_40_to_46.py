"""End-to-end tests for Myntos feedback items #40 through #46.

Covers:
- #40 + #44: Unified `time_project` <-> SAF-T `PROSJEKT` dimension sync, sales
  invoices, cashflow, inbox, bank, and travel/kjorebok cost allocation into
  per-account Project P&L (`accounts`, `available_years`, `aar` filter,
  no double counting, deactivation resilience, and `project_in_use` guard).
- #41: Automatic 1-click `subledger_suggestions` for unlinked/IB 1500/2400
  balances on unmatched bank lines + direct `account_number="1500"` / `"2400"`
  booking bridge without `type_code`.
- #42: Standard NS 4102 accounts (`standard_accounts`, e.g. `8079`) surfaced in
  `/cashflow/types` and auto-seeded on direct bank & inbox booking, with VAT `0`
  defaults and locked/deactivated account refusals.
- #45: Multi-document Innboks bundling (`extra_mail_ids` on mail & EHF booking)
  and attaching unhandled inbox docs onto an existing posted voucher via
  `POST /api/v1/companies/{company_id}/mottak/koble-bilag` with tenant isolation.
- #46: Account-level `favorite_nav_paths` allowlist/dedup/max-12 validation,
  persistence in `GET /api/v1/auth/me`, portal origin refusal, and GDPR erasure.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from myntos.domain.identity.erasure import _leave_tombstone
from myntos.domain.identity.models import User
from tests.conftest import insert_incoming_ehf, register, write
from tests.test_mottak_email import PDF_BYTES
from tests.test_peppol import build_incoming_ubl

FIXTURES = Path(__file__).parent / "fixtures" / "bank"
MARCH_CAMT = (FIXTURES / "camt053_v02_mars.xml").read_bytes()

ACCOUNT_NO = "15062033158"
YEAR = 2026
ORGNR_A = "910000004"
ORGNR_B = "910000012"


def _create_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORGNR_A,
    name: str = "Fjord Prosjekt AS",
    vat_registered: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email, full_name="Kari Test")
    org_id = session["memberships"][0]["organization_id"]
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": YEAR,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": vat_registered,
            "bank_account": ACCOUNT_NO,
        },
    )
    assert resp.status_code == 201, resp.text
    return session, resp.json()


def _create_party(
    client: TestClient,
    company_id: int,
    *,
    party_type: str,
    name: str,
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "party_type": party_type,
            "name": name,
            "address_line": "Kundegata 5",
            "postal_code": "0150",
            "city": "Oslo",
        },
    )
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


def _upload_mail(
    client: TestClient, company_id: int, filename: str, content: bytes = PDF_BYTES
) -> int:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/mottak/last-opp",
        files=[("files", (filename, content, "application/pdf"))],
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()[0]["id"])


def _voucher_by_id(client: TestClient, company_id: int, voucher_id: int) -> dict[str, Any]:
    resp = client.get(f"/api/v1/companies/{company_id}/bilag", params={"aar": YEAR})
    assert resp.status_code == 200, resp.text
    for row in resp.json()["vouchers"]:
        if row["id"] == voucher_id:
            return dict(row)
    raise AssertionError(f"voucher {voucher_id} not found")


def _import_march_bank(client: TestClient, company_id: int) -> list[dict[str, Any]]:
    imported = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bank/kontoutskrifter",
        files={"file": ("mars.xml", MARCH_CAMT, "application/xml")},
    )
    assert imported.status_code == 201, imported.text
    listed = client.get(f"/api/v1/companies/{company_id}/bank/linjer", params={"status": "alle"})
    assert listed.status_code == 200, listed.text
    return list(listed.json())


def test_project_auto_dimension_unification_and_full_project_pnl(client: TestClient) -> None:
    """#40 + #44: unified PROSJEKT dimension across invoices, cashflow, inbox, travel, and P&L."""
    _, company = _create_company(client, email="proj-pnl@example.com")
    cid = company["id"]
    customer = _create_party(client, cid, party_type="kunde", name="Ola Privat")
    supplier = _create_party(client, cid, party_type="leverandor", name="Materialer AS")

    # 1. Create a project -> auto-provisions SAF-T PROSJEKT dimension value.
    created_proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "P-100",
            "name": "Hyttebygging Vest",
            "party_id": customer["id"],
            "default_hourly_rate": "1000.00",
        },
    )
    assert created_proj.status_code == 201, created_proj.text
    proj = created_proj.json()
    pid = proj["id"]
    dim_val_id = proj["dimension_value_id"]
    assert dim_val_id is not None

    dims = client.get(f"/api/v1/companies/{cid}/dimensjoner")
    assert dims.status_code == 200, dims.text
    prosjekt_dim = next(d for d in dims.json() if d["code"] == "PROSJEKT")
    dim_val = next(v for v in prosjekt_dim["values"] if v["id"] == dim_val_id)
    assert dim_val["value"] == "P-100"
    assert dim_val["description"] == "Hyttebygging Vest"
    assert dim_val["is_active"] is True

    # 2. Rename project -> dimension value stays synced.
    renamed = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}",
        json={"name": "Hyttebygging Vest trinn 1"},
    )
    assert renamed.status_code == 200, renamed.text
    dims_after = client.get(f"/api/v1/companies/{cid}/dimensjoner").json()
    prosjekt_dim_after = next(d for d in dims_after if d["code"] == "PROSJEKT")
    dim_val_after = next(v for v in prosjekt_dim_after["values"] if v["id"] == dim_val_id)
    assert dim_val_after["description"] == "Hyttebygging Vest trinn 1"

    # 3. Issue a sales invoice linked to project_id -> tags 3xxx GL lines with PROSJEKT dim.
    draft_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "buyer_name": "Ola Privat",
            "buyer_address_line": "Fjordveien 2",
            "buyer_postal_code": "0150",
            "buyer_city": "Oslo",
            "buyer_is_business": False,
            "delivery_date": f"{YEAR}-03-10",
            "delivery_place": "Oslo",
            "due_date": f"{YEAR}-03-24",
            "project_id": pid,
            "lines": [
                {
                    "description": "Tømrerarbeid",
                    "quantity": "10",
                    "unit_code": "HUR",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft_inv.status_code == 201, draft_inv.text
    inv_id = draft_inv.json()["id"]
    assert draft_inv.json()["project_id"] == pid
    assert draft_inv.json()["project_reference"] == "P-100"

    issued = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_id}/utsted",
        json={"issue_date": f"{YEAR}-03-10"},
    )
    assert issued.status_code == 201, issued.text
    inv_voucher = _voucher_by_id(client, cid, issued.json()["voucher_id"])
    rev_lines = [ln for ln in inv_voucher["lines"] if ln["account_number"].startswith("3")]
    assert len(rev_lines) == 1
    assert any("P-100" in label for label in rev_lines[0]["dimensions"])

    # 4. Book separate non-invoice project income (e.g. cashflow sale / grant) with project_id.
    cf_grant = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_utenfor_loven",
            "occurred_on": f"{YEAR}-03-15",
            "gross_amount": "5000.00",
            "tax_code": "6",
            "payment_method": "bank",
            "description": "Prosjekttilskudd",
            "project_id": pid,
        },
    )
    assert cf_grant.status_code == 201, cf_grant.text

    # 5. Book an inbox receipt onto project_id (net 1 600 kr cost on 6800/4000).
    mail_id = _upload_mail(client, cid, "materialer.pdf")
    booked_mail = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/bokfor",
        json={
            "type_code": "varekjop",
            "occurred_on": f"{YEAR}-03-16",
            "gross_amount": "2000.00",
            "tax_code": "1",
            "payment_method": "bank",
            "party_id": supplier["id"],
            "description": "Materialer til prosjekt",
            "project_id": pid,
        },
    )
    assert booked_mail.status_code == 201, booked_mail.text

    # 6. Create, approve, and book a travel claim (kjorebok drive) with project_id -> tags 7100.
    travel_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "claimant_name": "Kari Test",
            "title": "Befaring hytte",
            "purpose": "Prosjektbefaring",
            "destination": "Geilo",
            "departure_at": f"{YEAR}-03-18T08:00:00",
            "return_at": f"{YEAR}-03-18T16:00:00",
            "rate_scheme": "skatteetaten_trekkfri",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": f"{YEAR}-03-18",
                    "from_place": "Oslo",
                    "to_place": "Geilo",
                    "vehicle_reg": "EL12345",
                    "km": "200",
                    "project_id": pid,
                }
            ],
        },
    )
    assert travel_draft.status_code == 201, travel_draft.text
    claim_id = travel_draft.json()["id"]
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn").status_code
        == 200
    )
    booked_travel = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor",
        json={"posting_date": f"{YEAR}-03-19"},
    )
    assert booked_travel.status_code == 200, booked_travel.text
    travel_voucher = _voucher_by_id(client, cid, booked_travel.json()["voucher_ids"][0])
    km_line = next(ln for ln in travel_voucher["lines"] if ln["account_number"] == "7100")
    assert Decimal(km_line["debit"]) == Decimal("700.00")
    assert any("P-100" in label for label in km_line["dimensions"])

    # 7. Inspect unified per-account Project P&L (all years and filtered by YEAR).
    pnl_resp = client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/lonnsomhet")
    assert pnl_resp.status_code == 200, pnl_resp.text
    pnl = pnl_resp.json()
    assert Decimal(pnl["billed_revenue_nok"]) == Decimal("10000.00")
    # Separate cashflow 3xxx entry counted WITHOUT double-counting the 10 000 kr invoice!
    assert Decimal(pnl["gl_dimension_revenue_nok"]) == Decimal("5000.00")
    assert Decimal(pnl["total_revenue_nok"]) == Decimal("15000.00")
    # Direct GL costs: 1 600 kr inbox varekjop + 700 kr travel mileage = 2 300 kr.
    assert Decimal(pnl["gl_dimension_expenses_nok"]) == Decimal("2300.00")
    assert Decimal(pnl["gross_margin_nok"]) == Decimal("12700.00")
    assert pnl["available_years"] == [YEAR]
    acc_by_num = {row["account_number"]: row for row in pnl["accounts"]}
    assert "7100" in acc_by_num
    assert Decimal(acc_by_num["7100"]["amount_nok"]) == Decimal("700.00")
    # Total posted 3xxx income across accounts equals 15 000 kr (10k invoice + 5k cashflow).
    income_sum = sum(
        Decimal(row["amount_nok"]) for row in pnl["accounts"] if row["account_type"] == "inntekt"
    )
    cost_sum = sum(
        Decimal(row["amount_nok"]) for row in pnl["accounts"] if row["account_type"] == "kostnad"
    )
    assert income_sum == Decimal("15000.00")
    assert cost_sum == Decimal("2300.00")

    # Year filter works cleanly (empty year returns zeros while keeping available_years).
    pnl_empty_year = client.get(
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}/lonnsomhet",
        params={"aar": YEAR - 1},
    )
    assert pnl_empty_year.status_code == 200, pnl_empty_year.text
    assert Decimal(pnl_empty_year.json()["total_revenue_nok"]) == Decimal("0.00")
    assert Decimal(pnl_empty_year.json()["total_cost_nok"]) == Decimal("0.00")
    assert pnl_empty_year.json()["accounts"] == []
    assert pnl_empty_year.json()["available_years"] == [YEAR]

    # 8. Deleting a project referenced by invoices/GL lines is refused with 409 project_in_use.
    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/timer/prosjekter/{pid}")
    assert deleted.status_code == 409
    assert deleted.json()["code"] == "project_in_use"

    # 9. Deactivating the project syncs dimension inactive, yet credit-noting the invoice
    #    and posting an already-drafted travel claim STILL succeed cleanly!
    draft_claim_2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "claimant_name": "Kari Test",
            "title": "Etterbefaring",
            "purpose": "Sluttkontroll",
            "destination": "Geilo",
            "departure_at": f"{YEAR}-03-20T08:00:00",
            "return_at": f"{YEAR}-03-20T12:00:00",
            "rate_scheme": "skatteetaten_trekkfri",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": f"{YEAR}-03-20",
                    "from_place": "Oslo",
                    "to_place": "Geilo",
                    "vehicle_reg": "EL12345",
                    "km": "50",
                    "project_id": pid,
                }
            ],
        },
    )
    assert draft_claim_2.status_code == 201, draft_claim_2.text
    claim_2_id = draft_claim_2.json()["id"]
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_2_id}/godkjenn").status_code
        == 200
    )

    deactivated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/timer/prosjekter/{pid}",
        json={"active": False},
    )
    assert deactivated.status_code == 200, deactivated.text
    assert deactivated.json()["active"] is False

    # Credit note on issued invoice with deactivated project still succeeds.
    credited = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_id}/kreditnota",
        json={"note": "Retting"},
    )
    assert credited.status_code == 201, credited.text

    # Booking the already-drafted travel claim on the deactivated project still succeeds.
    booked_2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_2_id}/bokfor",
        json={"posting_date": f"{YEAR}-03-21"},
    )
    assert booked_2.status_code == 200, booked_2.text


def test_bank_subledger_suggestions_and_direct_1500_2400_bridge(client: TestClient) -> None:
    """#41: IB 1500/2400 open balances show subledger suggestions & settle via account_number."""
    _, company = _create_company(client, email="bank-subledger@example.com")
    cid = company["id"]
    customer = _create_party(client, cid, party_type="kunde", name="Fjordkunde AS")
    supplier = _create_party(client, cid, party_type="leverandor", name="Kontorland AS")

    ib = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "korriger": False,
            "lines": [
                {
                    "account_number": "1920",
                    "debit": "10000.00",
                    "credit": "0.00",
                    "description": "Bank",
                },
                {
                    "account_number": "1500",
                    "debit": "12500.00",
                    "credit": "0.00",
                    "party_id": customer["id"],
                    "description": "IB kundefordring",
                },
                {
                    "account_number": "2400",
                    "debit": "0.00",
                    "credit": "1250.00",
                    "party_id": supplier["id"],
                    "description": "IB leverandørgjeld",
                },
                {
                    "account_number": "2050",
                    "debit": "0.00",
                    "credit": "21250.00",
                    "description": "EK",
                },
            ],
        },
    )
    assert ib.status_code == 201, ib.text

    lines = _import_march_bank(client, cid)
    incoming = next(ln for ln in lines if ln["amount"] == "12500.00" and ln["direction"] == "inn")
    outgoing = next(ln for ln in lines if ln["amount"] == "1250.00" and ln["direction"] == "ut")

    # Automatic subledger_suggestions surface both IB open balances cleanly.
    assert len(incoming["subledger_suggestions"]) >= 1
    sug_in = incoming["subledger_suggestions"][0]
    assert sug_in["account_number"] == "1500"
    assert sug_in["type_code"] == "kundefordring_oppgjor"
    assert sug_in["party_id"] == customer["id"]
    assert Decimal(sug_in["open_balance"]) == Decimal("12500.00")

    assert len(outgoing["subledger_suggestions"]) >= 1
    sug_out = outgoing["subledger_suggestions"][0]
    assert sug_out["account_number"] == "2400"
    assert sug_out["type_code"] == "leverandorgjeld_oppgjor"
    assert sug_out["party_id"] == supplier["id"]
    assert Decimal(sug_out["open_balance"]) == Decimal("1250.00")

    # Wrong direction is refused with 422 bank_match_mismatch.
    wrong_in = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{incoming['id']}/bilag",
        json={
            "account_number": "2400",
            "party_id": supplier["id"],
            "description": "Feil retning 2400 på inn",
        },
    )
    assert wrong_in.status_code == 422, wrong_in.text
    assert wrong_in.json()["code"] == "bank_match_mismatch"

    wrong_out = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{outgoing['id']}/bilag",
        json={
            "account_number": "1500",
            "party_id": customer["id"],
            "description": "Feil retning 1500 på ut",
        },
    )
    assert wrong_out.status_code == 422, wrong_out.text
    assert wrong_out.json()["code"] == "bank_match_mismatch"

    # Direct account_number="1500" (no type_code) bridges to kundefordring_oppgjor with VAT 0.
    settled_in = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{incoming['id']}/bilag",
        json={
            "account_number": "1500",
            "party_id": customer["id"],
            "description": "Oppgjør IB kundefordring",
        },
    )
    assert settled_in.status_code == 201, settled_in.text
    assert settled_in.json()["match_kind"] == "opprettet"

    # Direct account_number="2400" (no type_code) bridges to leverandorgjeld_oppgjor with VAT 0.
    settled_out = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{outgoing['id']}/bilag",
        json={
            "account_number": "2400",
            "party_id": supplier["id"],
            "description": "Oppgjør IB leverandørgjeld",
        },
    )
    assert settled_out.status_code == 201, settled_out.text
    assert settled_out.json()["match_kind"] == "opprettet"

    # Both reskontro balances are now zeroed cleanly.
    kunde_res = client.get(
        f"/api/v1/companies/{cid}/regnskap/reskontro",
        params={"type": "kunde", "per": f"{YEAR}-12-31", "inkluder_null": "true"},
    ).json()
    lev_res = client.get(
        f"/api/v1/companies/{cid}/regnskap/reskontro",
        params={"type": "leverandor", "per": f"{YEAR}-12-31", "inkluder_null": "true"},
    ).json()
    assert Decimal(kunde_res["control_account_balance"]) == Decimal("0.00")
    assert Decimal(lev_res["control_account_balance"]) == Decimal("0.00")


def test_bank_and_mottak_direct_ns4102_account_8079_auto_seed_and_guards(
    client: TestClient,
) -> None:
    """#42: standard_accounts includes 8079, auto-seeds on booking, refuses locked/inactive."""
    _, company = _create_company(client, email="bank-8079@example.com")
    cid = company["id"]

    # 1. Catalogue lists 8079 in standard_accounts (not yet active in accounts).
    cat = client.get(f"/api/v1/companies/{cid}/cashflow/types")
    assert cat.status_code == 200, cat.text
    cat_body = cat.json()
    active_nums = {a["number"] for a in cat_body["accounts"]}
    std_nums = {a["number"] for a in cat_body["standard_accounts"]}
    assert "8079" not in active_nums
    assert "8079" in std_nums

    lines = _import_march_bank(client, cid)
    incoming = next(ln for ln in lines if ln["amount"] == "12500.00" and ln["direction"] == "inn")
    outgoing = next(ln for ln in lines if ln["amount"] == "1250.00" and ln["direction"] == "ut")

    # 2. Locked accounts (1920, 2700) are refused.
    for locked in ("1920", "2700"):
        bad = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/linjer/{incoming['id']}/bilag",
            json={"account_number": locked, "description": f"Prøver låst {locked}"},
        )
        assert bad.status_code in (409, 422), bad.text

    # 3. Deactivated account is refused.
    created_acc = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "7799", "description": "Midlertidig kostnad"},
    )
    assert created_acc.status_code == 201, created_acc.text
    acc_id = next(a["id"] for a in created_acc.json()["accounts"] if a["number"] == "7799")
    deact = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/kontoplan/{acc_id}",
        json={"is_active": False},
    )
    assert deact.status_code == 200, deact.text

    bad_inactive = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{outgoing['id']}/bilag",
        json={"account_number": "7799", "description": "Deaktivert konto"},
    )
    assert bad_inactive.status_code == 409, bad_inactive.text

    # 4. Direct booking to standard NS 4102 account 8079 auto-seeds 8079 and defaults VAT to 0.
    booked_8079 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{incoming['id']}/bilag",
        json={"account_number": "8079", "description": "Annen finansinntekt"},
    )
    assert booked_8079.status_code == 201, booked_8079.text
    v_8079 = _voucher_by_id(client, cid, booked_8079.json()["voucher_id"])
    by_acc = {ln["account_number"]: ln for ln in v_8079["lines"]}
    assert Decimal(by_acc["1920"]["debit"]) == Decimal("12500.00")
    assert Decimal(by_acc["8079"]["credit"]) == Decimal("12500.00")
    assert "2700" not in by_acc

    # 8079 is now active in the company's chart of accounts.
    cat_after = client.get(f"/api/v1/companies/{cid}/cashflow/types").json()
    assert "8079" in {a["number"] for a in cat_after["accounts"]}

    # 5. Mottatt direct booking also auto-seeds a standard NS 4102 account (e.g. 6600).
    assert "6600" in std_nums
    mail_id = _upload_mail(client, cid, "vedlikehold.pdf")
    booked_mail = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/bokfor",
        json={
            "account_number": "6600",
            "occurred_on": f"{YEAR}-03-15",
            "gross_amount": "1000.00",
            "tax_code": "1",
            "payment_method": "bank",
            "description": "Reparasjon bygg",
        },
    )
    assert booked_mail.status_code == 201, booked_mail.text
    v_mail = _voucher_by_id(client, cid, booked_mail.json()["voucher_id"])
    by_acc_mail = {ln["account_number"]: ln for ln in v_mail["lines"]}
    assert Decimal(by_acc_mail["6600"]["debit"]) == Decimal("800.00")
    assert Decimal(by_acc_mail["2710"]["debit"]) == Decimal("200.00")


def test_inbox_multi_doc_bundle_and_attach_to_existing_voucher(client: TestClient) -> None:
    """#45: bundle extra_mail_ids on mail/EHF booking, attach to existing voucher, tenant guard."""
    _, company_a = _create_company(client, email="inbox-multi-a@example.com", orgnr=ORGNR_A)
    cid_a = company_a["id"]
    supplier_a = _create_party(client, cid_a, party_type="leverandor", name="Frakt AS")

    pdf_1 = PDF_BYTES + b"%doc1\n"
    pdf_2 = PDF_BYTES + b"%doc2\n"
    pdf_3 = PDF_BYTES + b"%doc3\n"
    pdf_4 = PDF_BYTES + b"%doc4\n"
    pdf_5 = PDF_BYTES + b"%doc5\n"

    m1 = _upload_mail(client, cid_a, "faktura.pdf", pdf_1)
    m2 = _upload_mail(client, cid_a, "tollpapir.pdf", pdf_2)
    m3 = _upload_mail(client, cid_a, "pakkseddel.pdf", pdf_3)
    m4 = _upload_mail(client, cid_a, "kvittering.pdf", pdf_4)

    # 1. Book m1 with extra_mail_ids=[m2] -> both become bokfort on the same voucher.
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/mottak/epost/{m1}/bokfor",
        json={
            "type_code": "varekjop",
            "occurred_on": f"{YEAR}-04-05",
            "gross_amount": "2500.00",
            "tax_code": "1",
            "payment_method": "bank",
            "party_id": supplier_a["id"],
            "description": "Import med vedlegg",
            "extra_mail_ids": [m2],
        },
    )
    assert booked.status_code == 201, booked.text
    voucher_id = booked.json()["voucher_id"]
    assert voucher_id is not None

    m2_detail = client.get(f"/api/v1/companies/{cid_a}/mottak/epost/{m2}").json()
    assert m2_detail["status"] == "bokfort"
    assert m2_detail["voucher_id"] == voucher_id

    v_after_bundle = _voucher_by_id(client, cid_a, voucher_id)
    assert len(v_after_bundle["documents"]) == 2

    # 2. Attach m3 and m4 onto the already-posted voucher via POST .../mottak/koble-bilag.
    attached = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/mottak/koble-bilag",
        json={"voucher_id": voucher_id, "mail_ids": [m3, m4]},
    )
    assert attached.status_code == 201, attached.text
    att_body = attached.json()
    assert att_body["voucher_id"] == voucher_id
    assert att_body["attached_count"] == 2
    assert {item["id"] for item in att_body["items"]} == {m3, m4}
    assert all(
        item["status"] == "bokfort" and item["voucher_id"] == voucher_id
        for item in att_body["items"]
    )

    v_after_attach = _voucher_by_id(client, cid_a, voucher_id)
    assert len(v_after_attach["documents"]) == 4

    # 3. Booking incoming EHF with extra_mail_ids archives extra attachments on the EHF voucher.
    m5 = _upload_mail(client, cid_a, "ehf-vedlegg.pdf", pdf_5)
    ubl = build_incoming_ubl(
        seller_orgnr="915933149",
        seller_name="EHF Leverandør AS",
        invoice_number="INV-9001",
        issue_date=f"{YEAR}-04-10",
        due_date=f"{YEAR}-04-24",
        net="1000.00",
        vat="250.00",
        gross="1250.00",
    )
    ehf_id = insert_incoming_ehf(client, company_id=cid_a, raw_xml=ubl)
    ehf_booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_a}/peppol/innkommende/{ehf_id}/bokfor",
        json={
            "type_code": "varekjop",
            "tax_code": "1",
            "payment_method": "bank",
            "create_supplier": True,
            "description": "EHF med ekstra vedlegg",
            "extra_mail_ids": [m5],
        },
    )
    assert ehf_booked.status_code == 201, ehf_booked.text
    ehf_voucher_id = ehf_booked.json()["voucher_id"]
    m5_detail = client.get(f"/api/v1/companies/{cid_a}/mottak/epost/{m5}").json()
    assert m5_detail["status"] == "bokfort"
    assert m5_detail["voucher_id"] == ehf_voucher_id
    v_ehf = _voucher_by_id(client, cid_a, ehf_voucher_id)
    assert len(v_ehf["documents"]) >= 2

    # 4. Tenant isolation: another company cannot attach company A's voucher or mail items.
    _, company_b = _create_company(
        client, email="inbox-multi-b@example.com", orgnr=ORGNR_B, name="Annet AS"
    )
    cid_b = company_b["id"]
    mb = _upload_mail(client, cid_b, "b-doc.pdf", PDF_BYTES + b"%b\n")

    cross_voucher = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/mottak/koble-bilag",
        json={"voucher_id": voucher_id, "mail_ids": [mb]},
    )
    assert cross_voucher.status_code == 404, cross_voucher.text

    cross_mail = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_b}/mottak/koble-bilag",
        json={"voucher_id": 999999, "mail_ids": [m1]},
    )
    assert cross_mail.status_code == 404, cross_mail.text


def test_account_favorite_nav_paths_persistence_portal_guard_and_erasure(
    client: TestClient,
) -> None:
    """#46: favorite_nav_paths validates allowlist/dedup/max-12, blocks portals, clears erasure."""
    register(client, "fav-user@example.com", full_name="Favoritt Bruker")

    me_initial = client.get("/api/v1/auth/me")
    assert me_initial.status_code == 200, me_initial.text
    assert me_initial.json()["user"]["favorite_nav_paths"] == []

    # Valid paths are deduplicated while preserving order and persisted in /auth/me.
    saved = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"favorite_nav_paths": ["/bank/", "/mva/", "/bank/", "/timer/"]},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["favorite_nav_paths"] == ["/bank/", "/mva/", "/timer/"]

    me_after = client.get("/api/v1/auth/me")
    assert me_after.status_code == 200, me_after.text
    assert me_after.json()["user"]["favorite_nav_paths"] == ["/bank/", "/mva/", "/timer/"]

    # Invalid / external paths are rejected with 422.
    bad_path = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"favorite_nav_paths": ["https://evil.example/"]},
    )
    assert bad_path.status_code == 422, bad_path.text

    # Exceeding max 12 unique paths is rejected with 422.
    thirteen = [
        "/bank/",
        "/betalinger/",
        "/firmakort/",
        "/leverandorfaktura/",
        "/tilbud/",
        "/parter/",
        "/produkter/",
        "/timer/",
        "/reise/",
        "/bilag/",
        "/regnskap/",
        "/kontoplan/",
        "/mva/",
    ]
    too_many = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"favorite_nav_paths": thirteen},
    )
    assert too_many.status_code == 422, too_many.text

    # Portal origins (ansatt.myntos.no) are rejected with 403.
    portal_blocked = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"favorite_nav_paths": ["/bank/"]},
        headers={"Origin": "https://ansatt.myntos.no"},
    )
    assert portal_blocked.status_code == 403, portal_blocked.text

    # Clearing to [] works cleanly.
    cleared = write(
        client,
        "PATCH",
        "/api/v1/account/preferences",
        json={"favorite_nav_paths": []},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["favorite_nav_paths"] == []

    # GDPR tombstone erasure clears favorite_nav_paths on User.
    dummy_user = User(
        email="erase@example.com",
        full_name="Erase Me",
        favorite_nav_paths='["/bank/", "/mva/"]',
    )
    _leave_tombstone(dummy_user)
    assert dummy_user.favorite_nav_paths is None
