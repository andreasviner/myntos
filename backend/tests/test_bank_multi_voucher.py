"""Multi-voucher bank matching: matching one bank line against 2+ existing vouchers.

End-to-end API tests covering:
- Matching one incoming or outgoing bank line to 2 or 3 standing bank vouchers
  whose exact Decimal bank-account movements sum to the bank line to the øre.
- Supporting vouchers booked against both 1920 and custom bank-marked accounts
  (``account.is_bank_account = True``).
- Listing unmatched vouchers (``GET .../bank/uavstemte-bilag``) and matched
  lines (``GET .../bank/linjer`` with ``match_kind == "flere_bilag"`` and
  ``matched_vouchers``).
- Bank reconciliation (``GET .../avstemming``) recognizing multi-voucher-matched
  lines as matched.
- Unmatching (``DELETE .../bank/linjer/{line_id}/avstemming``) restoring the
  line and freeing all linked vouchers.
- All refusal cases: sum mismatch, direction mismatch, < 2 vouchers, duplicate
  voucher, cash-only voucher, reversed/reversal voucher, already-matched voucher,
  already-matched line, sibling-company voucher (404), locked period (409), and
  insufficient permission (403).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import join_company, register, write
from tests.test_bank_api import ACCOUNT, YEAR
from tests.test_bank_rules_and_multi import _camt053


def _company_with_bank(
    client: TestClient, *, orgnr: str = "910000004", name: str = "Flerbilag AS"
) -> tuple[dict[str, Any], int]:
    session = register(client)
    org_id = int(session["memberships"][0]["organization_id"])
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": YEAR,
            "vat_registered": True,
            "bank_account": ACCOUNT,
        },
    )
    assert created.status_code == 201, created.text
    return created.json(), org_id


def _post_cashflow(
    client: TestClient,
    company_id: int,
    *,
    type_code: str,
    gross_amount: str,
    occurred_on: str = f"{YEAR}-03-14",
    description: str = "Postering",
    payment_method: str = "bank",
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/cashflow",
        json={
            "type_code": type_code,
            "occurred_on": occurred_on,
            "gross_amount": gross_amount,
            "description": description,
            "payment_method": payment_method,
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _import_lines(
    client: TestClient, company_id: int, entries: list[dict[str, Any]], *, stmt_id: str = "STMT-1"
) -> list[dict[str, Any]]:
    xml = _camt053(entries, stmt_id=stmt_id)
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bank/kontoutskrifter",
        files={"file": ("kontoutskrift.xml", xml, "application/xml")},
    )
    assert imp.status_code == 201, imp.text
    listed = client.get(f"/api/v1/companies/{company_id}/bank/linjer", params={"status": "alle"})
    assert listed.status_code == 200, listed.text
    body: list[dict[str, Any]] = listed.json()
    return body


def test_match_incoming_line_to_multiple_vouchers_and_unmatch(client: TestClient) -> None:
    company, _ = _company_with_bank(client)
    cid = company["id"]

    v1 = _post_cashflow(
        client, cid, type_code="salg_hoy_sats", gross_amount="1000.10", description="Salg A"
    )
    v2 = _post_cashflow(
        client, cid, type_code="salg_hoy_sats", gross_amount="1500.20", description="Salg B"
    )
    v_other = _post_cashflow(
        client, cid, type_code="kontorrekvisita", gross_amount="500.00", description="Utgift"
    )

    lines = _import_lines(
        client,
        cid,
        [
            {
                "amount": "2500.30",
                "direction": "CRDT",
                "booking_date": f"{YEAR}-03-15",
                "counterparty": "Samleoppgjør AS",
                "remittance": "Samlet innbetaling",
            }
        ],
    )
    line_id = lines[0]["id"]

    # Unmatched bank vouchers filtered by direction lists v1 and v2 (not v_other).
    unmatched = client.get(
        f"/api/v1/companies/{cid}/bank/uavstemte-bilag", params={"retning": "inn"}
    )
    assert unmatched.status_code == 200, unmatched.text
    ids = {item["voucher_id"] for item in unmatched.json()}
    assert {v1["id"], v2["id"]} <= ids
    assert v_other["id"] not in ids

    # Match the bank line to both vouchers.
    matched = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_id}/flere-bilag",
        json={"voucher_ids": [v1["id"], v2["id"]]},
    )
    assert matched.status_code == 200, matched.text
    body = matched.json()
    assert body["match_kind"] == "flere_bilag"
    assert body["voucher_id"] is None
    assert body["voucher_reversed"] is False
    assert len(body["matched_vouchers"]) == 2
    assert {m["voucher_id"] for m in body["matched_vouchers"]} == {v1["id"], v2["id"]}
    assert sum(Decimal(m["amount"]) for m in body["matched_vouchers"]) == Decimal("2500.30")

    # GET /bank/linjer?status=avstemt includes it; status=uavstemt excludes it.
    avstemt = client.get(f"/api/v1/companies/{cid}/bank/linjer", params={"status": "avstemt"})
    assert [row["id"] for row in avstemt.json()] == [line_id]
    assert len(avstemt.json()[0]["matched_vouchers"]) == 2

    uavstemt = client.get(f"/api/v1/companies/{cid}/bank/linjer", params={"status": "uavstemt"})
    assert uavstemt.json() == []

    # Both vouchers disappear from uavstemte-bilag.
    unmatched_after = client.get(
        f"/api/v1/companies/{cid}/bank/uavstemte-bilag", params={"retning": "inn"}
    ).json()
    assert {v1["id"], v2["id"]}.isdisjoint({item["voucher_id"] for item in unmatched_after})

    # Avstemming recognizes the multi-voucher-matched line as matched (0 unmatched lines).
    recon = client.get(f"/api/v1/companies/{cid}/avstemming", params={"dato": f"{YEAR}-03-31"})
    assert recon.status_code == 200, recon.text
    bank_check = next(c for c in recon.json()["checks"] if c["code"] == "bank")
    unmatched_metric = next(
        m for m in bank_check["metrics"] if m["label"] == "Uavstemte banklinjer"
    )
    assert unmatched_metric["value"] == "0"

    # Reversing one linked voucher flags voucher_reversed=True on the bank line.
    rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{v1['id']}/reversal")
    assert rev.status_code == 201, rev.text
    after_rev = client.get(
        f"/api/v1/companies/{cid}/bank/linjer", params={"status": "avstemt"}
    ).json()[0]
    assert after_rev["voucher_reversed"] is True
    rev_flags = {m["voucher_id"]: m["reversed"] for m in after_rev["matched_vouchers"]}
    assert rev_flags == {v1["id"]: True, v2["id"]: False}

    # Unmatching clears all multi-voucher links and frees v2 again.
    unmatched_resp = write(
        client, "DELETE", f"/api/v1/companies/{cid}/bank/linjer/{line_id}/avstemming"
    )
    assert unmatched_resp.status_code == 200, unmatched_resp.text
    unmatched_line = unmatched_resp.json()
    assert unmatched_line["match_kind"] is None
    assert unmatched_line["matched_vouchers"] == []
    assert unmatched_line["voucher_reversed"] is False

    freed = client.get(
        f"/api/v1/companies/{cid}/bank/uavstemte-bilag", params={"retning": "inn"}
    ).json()
    assert v2["id"] in {item["voucher_id"] for item in freed}
    assert v1["id"] not in {item["voucher_id"] for item in freed}


def test_match_outgoing_line_including_bank_marked_account(client: TestClient) -> None:
    company, _ = _company_with_bank(client)
    cid = company["id"]

    # Create a custom bank-marked account (e.g. 1925 Driftskonto 2) and mark is_bank_account=True.
    created_acc = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "1925", "description": "Driftskonto 2"},
        params={"aar": YEAR},
    )
    assert created_acc.status_code == 201, created_acc.text
    acc_id = next(a["id"] for a in created_acc.json()["accounts"] if a["number"] == "1925")
    marked = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/kontoplan/{acc_id}",
        json={"is_bank_account": True},
        params={"aar": YEAR},
    )
    assert marked.status_code == 200, marked.text

    # Voucher 1 via cashflow on 1920 (ut 400.00).
    v1 = _post_cashflow(
        client, cid, type_code="bankgebyr", gross_amount="400.00", description="Gebyr 1"
    )
    # Voucher 2 via manual voucher crediting bank-marked account 1925 (ut 600.00).
    v2_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": f"{YEAR}-03-14",
            "description": "Manuell utbetaling fra 1925",
            "explanation": "Utbetaling fra driftskonto 2",
            "lines": [
                {"account_number": "7770", "debit": "600.00", "credit": "0.00"},
                {"account_number": "1925", "debit": "0.00", "credit": "600.00"},
            ],
        },
    )
    assert v2_resp.status_code == 201, v2_resp.text
    v2_id = v2_resp.json()["id"]

    lines = _import_lines(
        client,
        cid,
        [
            {
                "amount": "1000.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-15",
                "counterparty": "Banken",
                "remittance": "Samlet trekk",
            }
        ],
    )
    line_id = lines[0]["id"]

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_id}/flere-bilag",
        json={"voucher_ids": [v1["id"], v2_id]},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["match_kind"] == "flere_bilag"
    assert len(resp.json()["matched_vouchers"]) == 2


def test_multi_voucher_refusals_and_tenant_isolation(client: TestClient) -> None:
    company, org_id = _company_with_bank(client)
    cid = company["id"]

    # Second company in the same organization for sibling-company 404 verification.
    sibling_resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000012",
            "name": "Søster AS",
            "first_financial_year": YEAR,
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert sibling_resp.status_code == 201, sibling_resp.text
    sibling_id = sibling_resp.json()["id"]
    sibling_voucher = _post_cashflow(
        client, sibling_id, type_code="salg_hoy_sats", gross_amount="500.00", description="Søster"
    )

    v1 = _post_cashflow(
        client, cid, type_code="salg_hoy_sats", gross_amount="500.00", description="Inn 1"
    )
    v2 = _post_cashflow(
        client, cid, type_code="salg_hoy_sats", gross_amount="500.00", description="Inn 2"
    )
    v_ut = _post_cashflow(
        client, cid, type_code="bankgebyr", gross_amount="500.00", description="Ut 1"
    )
    v_cash = _post_cashflow(
        client,
        cid,
        type_code="salg_hoy_sats",
        gross_amount="500.00",
        description="Kontant",
        payment_method="kontant",
    )
    v_rev = _post_cashflow(
        client, cid, type_code="salg_hoy_sats", gross_amount="500.00", description="Reverseres"
    )
    rev_res = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{v_rev['id']}/reversal")
    assert rev_res.status_code == 201, rev_res.text

    lines = _import_lines(
        client,
        cid,
        [
            {
                "amount": "1000.00",
                "direction": "CRDT",
                "booking_date": f"{YEAR}-03-15",
                "ref": "R1",
            },
            {
                "amount": "1000.01",
                "direction": "CRDT",
                "booking_date": f"{YEAR}-03-16",
                "ref": "R2",
            },
            {"amount": "500.00", "direction": "CRDT", "booking_date": f"{YEAR}-03-17", "ref": "R3"},
        ],
    )
    by_ref = {line["bank_reference"]: line["id"] for line in lines}
    line_1000 = by_ref["R1"]
    line_1000_01 = by_ref["R2"]
    line_500 = by_ref["R3"]

    # Foreign / sibling voucher always yields 404.
    foreign = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_1000}/flere-bilag",
        json={"voucher_ids": [v1["id"], sibling_voucher["id"]]},
    )
    assert foreign.status_code == 404
    assert foreign.json()["code"] == "voucher_not_found"

    # Single voucher -> 422.
    one = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_500}/flere-bilag",
        json={"voucher_ids": [v1["id"]]},
    )
    assert one.status_code == 422
    assert one.json()["code"] == "bank_match_mismatch"

    # Duplicate voucher -> 422.
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_1000}/flere-bilag",
        json={"voucher_ids": [v1["id"], v1["id"]]},
    )
    assert dup.status_code == 422
    assert dup.json()["code"] == "bank_match_mismatch"

    # Wrong direction -> 422.
    wrong_dir = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_1000}/flere-bilag",
        json={"voucher_ids": [v1["id"], v_ut["id"]]},
    )
    assert wrong_dir.status_code == 422
    assert wrong_dir.json()["code"] == "bank_match_mismatch"

    # Cash-only voucher (1900) -> 422.
    cash_only = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_1000}/flere-bilag",
        json={"voucher_ids": [v1["id"], v_cash["id"]]},
    )
    assert cash_only.status_code == 422
    assert cash_only.json()["code"] == "bank_match_mismatch"

    # Reversed voucher -> 422.
    reversed_err = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_1000}/flere-bilag",
        json={"voucher_ids": [v1["id"], v_rev["id"]]},
    )
    assert reversed_err.status_code == 422
    assert reversed_err.json()["code"] == "bank_match_mismatch"

    # Sum off by 1 øre -> 422.
    off_by_ore = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_1000_01}/flere-bilag",
        json={"voucher_ids": [v1["id"], v2["id"]]},
    )
    assert off_by_ore.status_code == 422
    assert off_by_ore.json()["code"] == "bank_match_mismatch"

    # Locked period -> 409 period_locked.
    lock_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": YEAR, "maaned": 3, "notat": "Avstemt"},
    )
    assert lock_resp.status_code == 200, lock_resp.text
    locked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_1000}/flere-bilag",
        json={"voucher_ids": [v1["id"], v2["id"]]},
    )
    assert locked.status_code == 409
    assert locked.json()["code"] == "period_locked"

    # Unlock period, match line_1000, then verify already-matched conflicts.
    unlock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-opp",
        json={"aar": YEAR, "maaned": 3, "begrunnelse": "Må avstemme"},
    )
    assert unlock.status_code == 200, unlock.text

    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_1000}/flere-bilag",
        json={"voucher_ids": [v1["id"], v2["id"]]},
    )
    assert ok.status_code == 200, ok.text

    # Re-matching the already-matched line -> 409 bank_line_already_matched.
    already_line = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_1000}/flere-bilag",
        json={"voucher_ids": [v1["id"], v2["id"]]},
    )
    assert already_line.status_code == 409
    assert already_line.json()["code"] == "bank_line_already_matched"

    # Trying to reuse v1 in a 1:1 match on line_500 -> 409 voucher_already_matched.
    reuse_single = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_500}/avstemming",
        json={"voucher_id": v1["id"]},
    )
    assert reuse_single.status_code == 409
    assert reuse_single.json()["code"] == "voucher_already_matched"

    # Viewer role is refused with 403.
    join_company(client, cid, email="leser@example.no", role="viewer")
    forbidden = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line_500}/flere-bilag",
        json={"voucher_ids": [v1["id"], v2["id"]]},
    )
    assert forbidden.status_code == 403


def test_match_single_voucher_with_different_date_and_manual_voucher_and_search(
    client: TestClient,
) -> None:
    """1:1 matching works outside the suggestion date window, on manual vouchers, and via sok."""
    company, _ = _company_with_bank(client, orgnr="910000012", name="Datoavvik AS")
    cid = company["id"]

    # 1. Ordinary bank voucher dated 45 days before the bank line (outside -14..+7 window).
    old_voucher = _post_cashflow(
        client,
        cid,
        type_code="kontorrekvisita",
        gross_amount="875.50",
        occurred_on=f"{YEAR}-01-20",
        description="Kontorstoler fra gammelt bilag",
    )

    # 2. Manual voucher against 2400 leverandørgjeld and 1920 bank (also dated far away).
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Leverandør Test AS"},
    )
    assert supplier.status_code == 201, supplier.text
    supplier_id = supplier.json()["id"]
    manual_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": f"{YEAR}-01-15",
            "description": "Utligning leverandørgjeld",
            "explanation": "Avregning av åpen leverandørgjeld mot bankbevegelse i mars.",
            "lines": [
                {
                    "account_number": "2400",
                    "debit": "420.00",
                    "credit": "0.00",
                    "party_id": supplier_id,
                },
                {"account_number": "1920", "debit": "0.00", "credit": "420.00"},
            ],
        },
    )
    assert manual_resp.status_code == 201, manual_resp.text
    manual_voucher = manual_resp.json()

    # 3. Voucher on a secondary bank-marked account (2390 driftskreditt).
    add_2390 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "2390", "description": "Driftskreditt"},
        params={"aar": YEAR},
    )
    assert add_2390.status_code == 201, add_2390.text
    account_2390_id = next(
        acc["id"] for acc in add_2390.json()["accounts"] if acc["number"] == "2390"
    )
    mark_2390 = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/kontoplan/{account_2390_id}",
        json={"is_bank_account": True},
        params={"aar": YEAR},
    )
    assert mark_2390.status_code == 200, mark_2390.text
    credit_line_voucher = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": f"{YEAR}-02-01",
            "description": "Betalt over driftskreditt",
            "explanation": "Utbetaling ført direkte mot driftskredittkonto 2390.",
            "lines": [
                {"account_number": "6800", "debit": "310.00", "credit": "0.00"},
                {"account_number": "2390", "debit": "0.00", "credit": "310.00"},
            ],
        },
    )
    assert credit_line_voucher.status_code == 201, credit_line_voucher.text
    bank_marked_voucher = credit_line_voucher.json()

    lines = _import_lines(
        client,
        cid,
        [
            {
                "amount": "875.50",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-10",
                "ref": "OLD-DATE",
            },
            {
                "amount": "420.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-12",
                "ref": "MANUAL-2400",
            },
            {
                "amount": "310.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-14",
                "ref": "BANK-MARKED",
            },
        ],
    )
    by_ref = {line["bank_reference"]: line for line in lines}

    # Automatic suggestions are empty because all three vouchers are outside [-14, +7] days.
    assert by_ref["OLD-DATE"]["suggestions"] == []
    assert by_ref["MANUAL-2400"]["suggestions"] == []

    # GET /bank/uavstemte-bilag lists all three and filters cleanly with sok.
    found_by_text = client.get(
        f"/api/v1/companies/{cid}/bank/uavstemte-bilag",
        params={"retning": "ut", "sok": "Kontorstoler"},
    )
    assert found_by_text.status_code == 200, found_by_text.text
    assert [v["voucher_id"] for v in found_by_text.json()] == [old_voucher["id"]]

    found_by_amount = client.get(
        f"/api/v1/companies/{cid}/bank/uavstemte-bilag",
        params={"retning": "ut", "sok": "420,00"},
    )
    assert found_by_amount.status_code == 200, found_by_amount.text
    assert [v["voucher_id"] for v in found_by_amount.json()] == [manual_voucher["id"]]

    # All three confirm 1:1 via POST .../avstemming with match_kind == "bekreftet".
    for ref, voucher_id in (
        ("OLD-DATE", old_voucher["id"]),
        ("MANUAL-2400", manual_voucher["id"]),
        ("BANK-MARKED", bank_marked_voucher["id"]),
    ):
        confirmed = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/linjer/{by_ref[ref]['id']}/avstemming",
            json={"voucher_id": voucher_id},
        )
        assert confirmed.status_code == 200, confirmed.text
        body = confirmed.json()
        assert body["match_kind"] == "bekreftet"
        assert body["voucher_id"] == voucher_id
