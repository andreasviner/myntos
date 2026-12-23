"""Monthly period locking (periodelås): lock/unlock workflow, posting enforcement, RBAC, GDPR."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from myntos.api.v1 import arsoppgjor as arsoppgjor_api
from myntos.core.clock import utc_now
from tests.conftest import PASSWORD, agent_header, join_company, register, write

ORGNR_A = "910000004"
ORGNR_B = "910000012"
COUNTERPARTY_ORGNR = "915933149"


def _company(
    client: TestClient,
    org_id: int,
    *,
    orgnr: str = ORGNR_A,
    name: str = "Fjord Verksted AS",
    year: int = 2026,
) -> dict[str, Any]:
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": year,
            "organisation_form": "AS",
            "vat_registered": True,
            "in_foretaksregisteret": True,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "bank_account": "15062033158",
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _post_cashflow(
    client: TestClient,
    company_id: int,
    *,
    on: str = "2026-02-15",
    amount: str = "1250.00",
    description: str = "Kontorrekvisita",
) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": on,
            "gross_amount": amount,
            "description": description,
            "payment_method": "bank",
        },
    )


def test_lock_lock_up_to_and_unlock_with_reason_lifecycle(client: TestClient) -> None:
    session = register(client, full_name="Kari Nordmann")
    company = _company(client, session["memberships"][0]["organization_id"])
    cid = company["id"]

    # Seed one voucher in February so voucher_count shows up in the overview.
    posted = _post_cashflow(client, cid, on="2026-02-10")
    assert posted.status_code == 201, posted.text

    initial = client.get(f"/api/v1/companies/{cid}/periodelas?aar=2026")
    assert initial.status_code == 200, initial.text
    body = initial.json()
    assert body["year"] == 2026
    assert body["year_closed"] is False
    assert len(body["months"]) == 12
    assert all(not m["locked"] for m in body["months"])
    assert body["months"][1]["voucher_count"] == 1

    # Lock February directly.
    locked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 2, "notat": "Avstemt mot bank"},
    )
    assert locked.status_code == 200, locked.text
    assert locked.json()["locked_periods"] == ["2026-02"]
    feb = locked.json()["overview"]["months"][1]
    assert feb["locked"] is True
    assert feb["locked_by_name"] == "Kari Nordmann"
    assert feb["last_reason"] == "Avstemt mot bank"

    # Locking February twice is refused with 409 period_lock_conflict.
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 2},
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == "period_lock_conflict"

    # Convenience lock up to April locks Jan, Mar, Apr without duplicating Feb.
    bulk = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-til",
        json={"aar": 2026, "til_og_med_maaned": 4, "notat": "Etter 2. mva-termin"},
    )
    assert bulk.status_code == 200, bulk.text
    assert bulk.json()["locked_periods"] == ["2026-01", "2026-03", "2026-04"]
    months = bulk.json()["overview"]["months"]
    assert [m["locked"] for m in months[:5]] == [True, True, True, True, False]

    # Calling lock-up-to again when all months 1..4 are locked returns 409.
    bulk_again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-til",
        json={"aar": 2026, "til_og_med_maaned": 4},
    )
    assert bulk_again.status_code == 409
    assert bulk_again.json()["code"] == "period_lock_conflict"

    # Unlocking requires a non-empty written reason (whitespace fails).
    blank_unlock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-opp",
        json={"aar": 2026, "maaned": 2, "begrunnelse": "   "},
    )
    assert blank_unlock.status_code == 422
    assert blank_unlock.json()["code"] == "unlock_reason_required"

    # Unlocking an open month fails with 409 period_lock_conflict.
    open_unlock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-opp",
        json={"aar": 2026, "maaned": 5, "begrunnelse": "Ikke låst"},
    )
    assert open_unlock.status_code == 409
    assert open_unlock.json()["code"] == "period_lock_conflict"

    # Valid unlock succeeds and writes immutable audit event with reason.
    unlocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-opp",
        json={
            "aar": 2026,
            "maaned": 2,
            "begrunnelse": "Mangler forsinket strømfaktura fra februar",
        },
    )
    assert unlocked.status_code == 200, unlocked.text
    assert unlocked.json()["unlocked_period"] == "2026-02"
    feb_after = unlocked.json()["overview"]["months"][1]
    assert feb_after["locked"] is False
    assert feb_after["unlocked_by_name"] == "Kari Nordmann"
    assert feb_after["last_reason"] == "Mangler forsinket strømfaktura fra februar"

    events = unlocked.json()["overview"]["events"]
    # 1 (Feb lock) + 3 (Jan/Mar/Apr bulk) + 1 (Feb unlock) = 5 permanent events.
    assert len(events) == 5
    assert events[0]["action"] == "laast_opp"
    assert events[0]["period"] == "2026-02"
    assert events[0]["reason"] == "Mangler forsinket strømfaktura fra februar"


def test_locked_month_blocks_every_posting_and_reversal_path(client: TestClient) -> None:
    session = register(client)
    company = _company(client, session["memberships"][0]["organization_id"])
    cid = company["id"]

    # Create a voucher in March before locking so we can test reversing it once locked.
    march_cf = _post_cashflow(client, cid, on="2026-03-10", description="Mars-salg")
    assert march_cf.status_code == 201, march_cf.text
    voucher_id = march_cf.json()["id"]

    # Create a draft sales invoice dated in March.
    draft_inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "buyer_name": "Kunde AS",
            "buyer_orgnr": COUNTERPARTY_ORGNR,
            "buyer_address_line": "Torget 2",
            "buyer_postal_code": "0150",
            "buyer_city": "Oslo",
            "issue_date": "2026-03-18",
            "delivery_date": "2026-03-18",
            "delivery_place": "Oslo",
            "due_date": "2026-04-01",
            "lines": [
                {
                    "description": "Rådgivning",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft_inv.status_code == 201, draft_inv.text
    invoice_id = draft_inv.json()["id"]

    # Create a supplier party so we can test supplier invoice posting in a locked month.
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Leverandør AS"},
    )
    assert supplier.status_code == 201, supplier.text
    supplier_id = supplier.json()["id"]

    # Lock January through March.
    lock_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-til",
        json={"aar": 2026, "til_og_med_maaned": 3},
    )
    assert lock_resp.status_code == 200, lock_resp.text

    def assert_locked(resp: Any, expected_period: str) -> None:
        assert resp.status_code == 409, resp.text
        data = resp.json()
        assert data["code"] == "period_locked"
        assert expected_period in data["detail"]

    # 1. Cashflow posting in locked month -> 409 period_locked.
    assert_locked(_post_cashflow(client, cid, on="2026-03-20"), "2026-03")

    # 2. Cashflow reversal of voucher in locked month -> 409 period_locked.
    rev_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal",
    )
    assert_locked(rev_resp, "2026-03")

    # 3a. Issuing a sales invoice whose draft issue_date is in a locked month (2026-03-18) -> 409.
    issue_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{invoice_id}/utsted",
    )
    assert_locked(issue_resp, "2026-03")

    # 3b. Issuing a draft without an explicit issue_date stamps today's Oslo date:
    # lock today's month and verify 409 naming today's period.
    today = utc_now().astimezone(ZoneInfo("Europe/Oslo")).date()
    today_period = f"{today.year:04d}-{today.month:02d}"
    draft_today = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "buyer_name": "Kunde AS",
            "buyer_orgnr": COUNTERPARTY_ORGNR,
            "buyer_address_line": "Torget 2",
            "buyer_postal_code": "0150",
            "buyer_city": "Oslo",
            "delivery_date": today.isoformat(),
            "delivery_place": "Oslo",
            "due_date": (today + timedelta(days=14)).isoformat(),
            "lines": [
                {
                    "description": "Rådgivning",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft_today.status_code == 201, draft_today.text
    if (today.year, today.month) > (2026, 3):
        if today.year > 2026:
            open_year = _post_cashflow(
                client, cid, on=today.isoformat(), description="Åpner inneværende regnskapsår"
            )
            assert open_year.status_code == 201, open_year.text
        lock_today = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas",
            json={"aar": today.year, "maaned": today.month},
        )
        assert lock_today.status_code == 200, lock_today.text
    issue_today_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{draft_today.json()['id']}/utsted",
    )
    assert_locked(issue_today_resp, today_period)

    # 4. Supplier invoice dated in locked month -> 409 period_locked.
    supp_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier_id,
            "invoice_number": "INV-100",
            "invoice_date": "2026-02-14",
            "due_date": "2026-03-14",
            "type_code": "kontorrekvisita",
            "gross_amount": "500.00",
            "description": "Papir",
        },
    )
    assert_locked(supp_resp, "2026-02")

    # 5. Manual voucher dated in locked month -> 409 period_locked.
    manual_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": "2026-03-31",
            "description": "Ompostering av kostnad",
            "explanation": "Manuell føring i låst måned for test av periodelås",
            "lines": [
                {"account_number": "6800", "debit": "500.00", "credit": "0.00"},
                {"account_number": "6300", "debit": "0.00", "credit": "500.00"},
            ],
        },
    )
    assert_locked(manual_resp, "2026-03")

    # 6. Opening balance (dated 2026-01-01, January locked) -> 409 period_locked.
    ib_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "lines": [
                {"account_number": "1920", "debit": "30000.00", "credit": "0.00"},
                {"account_number": "2000", "debit": "0.00", "credit": "30000.00"},
            ]
        },
    )
    assert_locked(ib_resp, "2026-01")

    # 7. Posting in an OPEN month still succeeds!
    open_month = 5 if today.month == 4 else 4
    open_resp = _post_cashflow(
        client, cid, on=f"2026-{open_month:02d}-02", description="Åpen måned"
    )
    assert open_resp.status_code == 201, open_resp.text

    # 8. After unlocking March with a reason, posting and reversing in March work again.
    unlock_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-opp",
        json={"aar": 2026, "maaned": 3, "begrunnelse": "Skal reversere feilført mars-bilag"},
    )
    assert unlock_resp.status_code == 200, unlock_resp.text
    rev_after = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal",
    )
    assert rev_after.status_code == 201, rev_after.text


def test_rbac_and_company_isolation_for_period_locks(client: TestClient) -> None:
    session = register(client, email="owner@example.no", full_name="Eier")
    org_id = session["memberships"][0]["organization_id"]
    comp_a = _company(client, org_id, orgnr=ORGNR_A, name="Selskap A AS")
    comp_b = _company(client, org_id, orgnr=ORGNR_B, name="Selskap B AS")

    # Lock January in Company A: Company B must remain completely open.
    lock_a = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/periodelas/laas",
        json={"aar": 2026, "maaned": 1},
    )
    assert lock_a.status_code == 200
    assert _post_cashflow(client, comp_b["id"], on="2026-01-15").status_code == 201

    # Member can read period locks, but cannot lock or unlock.
    join_company(client, comp_a["id"], email="medlem@example.no", role="member")
    assert client.get(f"/api/v1/companies/{comp_a['id']}/periodelas").status_code == 200
    member_lock = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/periodelas/laas",
        json={"aar": 2026, "maaned": 2},
    )
    assert member_lock.status_code == 403
    assert member_lock.json()["code"] == "permission_denied"

    member_unlock = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/periodelas/laas-opp",
        json={"aar": 2026, "maaned": 1, "begrunnelse": "Forsøk fra medlem"},
    )
    assert member_unlock.status_code == 403

    # Admin CAN lock and unlock.
    write(client, "POST", "/api/v1/auth/logout")
    write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "owner@example.no", "password": PASSWORD},
    )
    join_company(client, comp_a["id"], email="admin@example.no", role="admin")
    admin_lock = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/periodelas/laas",
        json={"aar": 2026, "maaned": 2},
    )
    assert admin_lock.status_code == 200

    # Agent key with read can read overview; without post scope cannot lock.
    write(client, "POST", "/api/v1/auth/logout")
    write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "owner@example.no", "password": PASSWORD},
    )
    read_hdr = agent_header(client, comp_a["id"], scopes=("read",))
    assert (
        client.get(f"/api/v1/companies/{comp_a['id']}/periodelas", headers=read_hdr).status_code
        == 200
    )
    denied_key = write(
        client,
        "POST",
        f"/api/v1/companies/{comp_a['id']}/periodelas/laas",
        json={"aar": 2026, "maaned": 3},
        headers=read_hdr,
    )
    assert denied_key.status_code == 403
    assert denied_key.json()["code"] == "missing_scope"


def test_closed_year_refuses_monthly_lock_changes(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(arsoppgjor_api, "_today", lambda: date(2027, 2, 1))
    session = register(client)
    company = _company(client, session["memberships"][0]["organization_id"], year=2026)
    cid = company["id"]

    # Close 2026.
    close_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning",
        json={"aar": 2026, "skattekostnad": "0.00", "bekreftet": True},
    )
    assert close_resp.status_code == 201, close_resp.text

    # Monthly lock attempt on closed 2026 is refused with 409 closed_financial_year.
    lock_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 12},
    )
    assert lock_resp.status_code == 409
    assert lock_resp.json()["code"] == "closed_financial_year"


def test_gdpr_erasure_preserves_tombstone_for_period_lock_actor(client: TestClient) -> None:
    session = register(client, email="owner@example.no", full_name="Eier")
    company = _company(client, session["memberships"][0]["organization_id"])
    cid = company["id"]

    # Add an admin who locks January and then deletes their own account.
    join_company(
        client,
        cid,
        email="revisor-admin@example.no",
        full_name="Ingrid Kontroll",
        role="admin",
    )
    lock_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 1, "notat": "Kontrollert"},
    )
    assert lock_resp.status_code == 200

    # Check erasure plan: keeps_name must be True because of PeriodLock / PeriodLockEvent.
    plan = client.get("/api/v1/account/erasure")
    assert plan.status_code == 200
    assert plan.json()["keeps_name"] is True
    assert plan.json()["blocked"] is False

    erase = write(
        client,
        "POST",
        "/api/v1/account/erasure",
        json={"password": PASSWORD},
    )
    assert erase.status_code == 204, erase.text

    # Sign back in as owner: Ingrid Kontroll's name must stay on the lock & history.
    login_resp = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "owner@example.no", "password": PASSWORD},
    )
    assert login_resp.status_code == 200, login_resp.text
    overview = client.get(f"/api/v1/companies/{cid}/periodelas?aar=2026").json()
    assert overview["months"][0]["locked_by_name"] == "Ingrid Kontroll"
    assert overview["events"][0]["actor_name"] == "Ingrid Kontroll"


def test_locked_month_blocks_periodisering_purring_and_bad_debt_write_off(
    client: TestClient,
) -> None:
    """Monthly locks also protect the new accrual, reminder-fee, and write-off posting paths."""
    from datetime import timedelta

    from myntos.domain.faktura.payments import today_in_norway

    today = today_in_norway()
    due = today - timedelta(days=20)
    delivery = due - timedelta(days=14)
    first_year = min(delivery.year, today.year)

    session = register(client)
    company = _company(client, session["memberships"][0]["organization_id"], year=first_year)
    cid = company["id"]

    # Create and issue an overdue sales invoice before locking the current month.
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "buyer_name": "Kunde Nord",
            "buyer_is_business": False,
            "buyer_address_line": "Fjordveien 2",
            "buyer_postal_code": "5003",
            "buyer_city": "Bergen",
            "delivery_date": delivery.isoformat(),
            "delivery_place": "Oslo",
            "due_date": due.isoformat(),
            "lines": [
                {
                    "description": "Konsulenttimer",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft.status_code == 201, draft.text
    issued = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{draft.json()['id']}/utsted")
    assert issued.status_code == 201, issued.text
    doc_id = issued.json()["id"]

    # Lock today's month.
    lock_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": today.year, "maaned": today.month, "notat": "Avstemt"},
    )
    assert lock_resp.status_code == 200, lock_resp.text

    # 1. Periodisering reclassification dated in the locked month is blocked.
    accrual_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Forsikring tre maaneder",
            "total_amount": "3000.00",
            "result_account_number": "7500",
            "start_month": f"{today:%Y-%m}",
            "months": 3,
            "for_omklassifisering": True,
            "reclassification_date": today.isoformat(),
            "bokfor_forfalte": False,
        },
    )
    assert accrual_resp.status_code == 409, accrual_resp.text
    assert accrual_resp.json()["code"] == "period_locked"

    # 2. Fee-bearing purring dated in the locked month is blocked.
    purring_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{doc_id}/purringer",
        json={
            "kind": "purring",
            "sent_date": today.isoformat(),
            "new_due_date": (today + timedelta(days=14)).isoformat(),
            "fee_amount": "38.00",
        },
    )
    assert purring_resp.status_code == 409, purring_resp.text
    assert purring_resp.json()["code"] == "period_locked"

    # 3. Bad-debt write-off dated in the locked month is blocked.
    write_off_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{doc_id}/tapsfor",
        json={
            "written_off_on": today.isoformat(),
            "reclaim_vat": True,
            "reason": "Kunden er konkurs og fordringen er endelig tapt",
        },
    )
    assert write_off_resp.status_code == 409, write_off_resp.text
    assert write_off_resp.json()["code"] == "period_locked"
