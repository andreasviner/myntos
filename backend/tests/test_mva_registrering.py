"""End-to-end tests for the 50 000 kr MVA registration workflow.

Covers:
- Rolling 12-month taxable turnover against 50 000 kr (and 140 000 kr charitable)
  under mval § 2-1, strict ``> threshold`` crossing detection, exclusions
  (3200-3999 and tax code 6), draft projection, and ``/faktura/{id}/kontroll``
  threshold warnings (both Norwegian and English).
- Goal card preferences (hide/show, charitable toggle) and 1-click MVA
  registration activation (switching away from ``omvendtAvgiftsplikt`` /
  ``treMaaneder``).
- Atomic ``etterfakturering av mva`` (preview + execute), including automatic
  customer payment reallocation on account 1500 so already-paid customers only
  owe the VAT difference, plus full OASIS UBL 2.1 XSD + CEN EN 16931 + Peppol
  BIS Billing 3.0 Schematron validation on the generated replacement invoice.
- ``Tilbakegående avgiftsoppgjør`` (mval § 8-6): 3-year purchase scan (excluding
  non-VAT accounts like 7500/7770), consolidated ``MVAJ`` voucher posting,
  MVA-melding aggregation and 2710 reconciliation (0.00 kr diff), double-claim
  guard, reversal unlocking source vouchers, and suggested MVA-melding merknad.
- Zero-PII mobile push notifications at 80 % approaching and >100 % crossed,
  deduplication, and preference/dismissal gating.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.core.clock import oslo_today
from myntos.domain.ledger.models import Company
from myntos.domain.notifications import mva_threshold as mva_push
from myntos.domain.notifications import service as notifications_service
from myntos.domain.notifications import transport
from myntos.domain.notifications.models import PushPlatform
from myntos.domain.notifications.transport import DeliveryOutcome, PushPayload
from tests.conftest import join_company, register, write
from tests.test_faktura_api import create_draft, issue, make_company
from tests.test_faktura_ehf_validation import validator

TODAY = oslo_today()
THIS_YEAR = TODAY.year


def _unregistered_company(client: TestClient, **overrides: Any) -> dict[str, Any]:
    session = register(client, **overrides.pop("user_kwargs", {}))
    org_id = session["memberships"][0]["organization_id"]
    return make_company(
        client,
        org_id,
        vat_registered=False,
        vat_category="omvendtAvgiftsplikt",
        vat_period_type="treMaaneder",
        **overrides,
    )


def _issue_zero_invoice(
    client: TestClient,
    company_id: int,
    *,
    amount: str,
    delivery_date: date,
    description: str = "Konsulenttjenester",
) -> dict[str, Any]:
    draft = create_draft(
        client,
        company_id,
        delivery_date=delivery_date.isoformat(),
        due_date=(delivery_date + timedelta(days=14)).isoformat(),
        lines=[
            {
                "description": description,
                "quantity": "1",
                "unit_price": amount,
                "tax_code": "0",
            }
        ],
    )
    res = issue(client, company_id, draft["id"])
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _post_purchase(
    client: TestClient,
    company_id: int,
    *,
    occurred_on: date,
    account: str,
    amount: str,
    description: str,
) -> dict[str, Any]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/manuelt-bilag",
        json={
            "occurred_on": occurred_on.isoformat(),
            "description": description,
            "explanation": f"Kjøp før mva-registrering ({account})",
            "lines": [
                {"account_number": account, "debit": amount, "credit": "0.00"},
                {"account_number": "1920", "debit": "0.00", "credit": amount},
            ],
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


# --- Threshold tracking, crossing, drafts, and settings ---------------------------


def test_threshold_tracks_exact_50000_boundary_exclusions_and_draft_warning(
    client: TestClient,
) -> None:
    """mval § 2-1 triggers strictly above 50 000 kr, not at exactly 50 000.00 kr."""
    company = _unregistered_company(client)
    cid = company["id"]

    # Exempt/other income on 3900 must NOT count toward the 50 000 kr threshold.
    r_other = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": TODAY.isoformat(),
            "description": "Tilskudd utenfor avgiftsområdet",
            "explanation": "Offentlig tilskudd på konto 3900",
            "lines": [
                {"account_number": "1920", "debit": "45000.00", "credit": "0.00"},
                {"account_number": "3900", "debit": "0.00", "credit": "45000.00"},
            ],
        },
    )
    assert r_other.status_code == 201, r_other.text

    # Issue a 50 000.00 kr invoice: exactly on the boundary, NOT crossed yet.
    _issue_zero_invoice(client, cid, amount="50000.00", delivery_date=TODAY)

    overview = client.get(f"/api/v1/companies/{cid}/mva/registrering").json()
    assert overview["status"] == "naermer_seg"
    assert overview["rolling_12m_turnover"] == "50000.00"
    assert overview["excluded_income_12m"] == "45000.00"
    assert overview["remaining_amount"] == "0.00"
    assert overview["progress_percent"] == 100
    assert overview["crossed_on"] is None
    assert overview["show_on_home"] is True

    # A 1.00 kr open draft would cross the threshold -> draft projection + kontroll warning.
    draft = create_draft(
        client,
        cid,
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
        lines=[
            {
                "description": "Liten ekstra oppgave",
                "quantity": "1",
                "unit_price": "1.00",
                "tax_code": "0",
            }
        ],
    )
    overview_with_draft = client.get(f"/api/v1/companies/{cid}/mva/registrering").json()
    assert overview_with_draft["draft_invoices_count"] == 1
    assert overview_with_draft["draft_invoices_total"] == "1.00"
    assert overview_with_draft["projected_with_drafts"] == "50001.00"
    assert overview_with_draft["draft_would_cross"] is True

    # Check /faktura/{id}/kontroll warning in both Norwegian and English.
    kontroll_nb = client.get(f"/api/v1/companies/{cid}/faktura/{draft['id']}/kontroll").json()
    vat_warnings_nb = [v for v in kontroll_nb if v["field"] == "vat_threshold"]
    assert len(vat_warnings_nb) == 1
    assert vat_warnings_nb[0]["severity"] == "advarsel"
    assert "50 000 kr" in vat_warnings_nb[0]["message"]

    kontroll_en = client.get(
        f"/api/v1/companies/{cid}/faktura/{draft['id']}/kontroll",
        headers={"Accept-Language": "en"},
    ).json()
    vat_warnings_en = [v for v in kontroll_en if v["field"] == "vat_threshold"]
    assert len(vat_warnings_en) == 1
    assert "VAT registration threshold" in vat_warnings_en[0]["message"]

    # Issuing that 1.00 kr draft crosses 50 000 kr and identifies the exact crossing invoice.
    issued_crossing = issue(client, cid, draft["id"])
    assert issued_crossing.status_code == 201, issued_crossing.text
    crossed_doc = issued_crossing.json()

    after = client.get(f"/api/v1/companies/{cid}/mva/registrering").json()
    assert after["status"] == "passert"
    assert after["rolling_12m_turnover"] == "50001.00"
    assert after["crossed_on"] == TODAY.isoformat()
    assert after["crossing_invoice_id"] == crossed_doc["id"]
    assert after["crossing_invoice_number"] == crossed_doc["document_number"]
    assert len(after["etterfakturering_candidates"]) >= 1
    assert any(c["is_crossing_invoice"] for c in after["etterfakturering_candidates"])

    # Switching to charitable 140 000 kr threshold puts 50 001 kr back under limit.
    res_charitable = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/mva/registrering/maal",
        json={"charitable_threshold": True},
    )
    assert res_charitable.status_code == 200, res_charitable.text
    body_c = res_charitable.json()
    assert body_c["charitable_threshold"] is True
    assert body_c["threshold_amount"] == "140000.00"
    assert body_c["status"] == "under_grense"
    assert body_c["crossed_on"] is None

    # Hiding the homescreen goal card sets show_on_home=False.
    res_hide = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/mva/registrering/maal",
        json={"goal_hidden": True, "charitable_threshold": False},
    )
    assert res_hide.status_code == 200
    assert res_hide.json()["goal_hidden"] is True
    assert res_hide.json()["show_on_home"] is False


def test_role_permissions_for_mva_registration_endpoints(client: TestClient) -> None:
    """Owner/admin manage settings and activation; bokfører reads; employee is denied."""
    company = _unregistered_company(client)
    cid = company["id"]

    # Join a member (has ledger:read/write, NOT organization:manage).
    join_company(client, cid, role="member", email="member@example.no")
    assert client.get(f"/api/v1/companies/{cid}/mva/registrering").status_code == 200
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/mva/registrering/maal",
            json={"goal_hidden": True},
        ).status_code
        == 403
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/registrering/aktiver",
            json={"vat_registered_from": TODAY.isoformat()},
        ).status_code
        == 403
    )

    # Employee is denied all MVA registration routes (register a fresh company so owner invites).
    company2 = _unregistered_company(
        client,
        orgnr="910000012",
        user_kwargs={"email": "owner2@example.no"},
    )
    cid2 = company2["id"]
    join_company(client, cid2, role="ansatt", email="ansatt@example.no")
    assert client.get(f"/api/v1/companies/{cid2}/mva/registrering").status_code == 403


# --- Activation + Etterfakturering + Payment Reallocation + EHF Schematron --------


def test_activate_and_etterfakturer_paid_invoice_transfers_payment_and_validates_ehf(
    client: TestClient,
) -> None:
    """Full crossing -> activation -> etterfakturering flow on an already-paid invoice."""
    company = _unregistered_company(client)
    cid = company["id"]

    # Issue a 60 000 kr 0 % invoice that crosses 50 000 kr.
    orig = _issue_zero_invoice(
        client,
        cid,
        amount="60000.00",
        delivery_date=TODAY,
        description="Utvikling av nettside",
    )
    # Customer pays the 60 000 kr before VAT registration is approved.
    pay_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{orig['id']}/innbetalinger",
        json={
            "paid_on": TODAY.isoformat(),
            "amount": "60000.00",
            "payment_account": "1920",
        },
    )
    assert pay_res.status_code == 201, pay_res.text

    # Attempting etterfakturering before activating VAT registration returns 409.
    res_before = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/etterfakturer",
        json={"document_id": orig["id"], "tax_code": "3"},
    )
    assert res_before.status_code == 409
    assert res_before.json()["code"] == "not_vat_registered"

    # Activate VAT registration from TODAY -> switches omvendt/treMaaneder to alminnelig/toMaaneder.
    act = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/aktiver",
        json={"vat_registered_from": TODAY.isoformat()},
    )
    assert act.status_code == 200, act.text
    act_body = act.json()
    assert act_body["vat_registered"] is True
    assert act_body["vat_registered_from"] == TODAY.isoformat()
    assert act_body["status"] == "registrert"
    # Once VAT-registered, the «Mål: Bli mva-registrert» card stays hidden on the
    # homescreen even when etterfakturering candidates are still open.
    assert act_body["show_on_home"] is False

    mva_overview = client.get(f"/api/v1/companies/{cid}/mva").json()
    assert mva_overview["settings"]["category"] == "alminnelig"
    assert mva_overview["settings"]["period_type"] == "toMaaneder"

    # Read-only preview shows 15 000 kr VAT, 60 000 kr already paid, 15 000 kr remaining.
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/etterfakturer/forhandsvis",
        json={"document_id": orig["id"], "tax_code": "3"},
    )
    assert prev.status_code == 200, prev.text
    pb = prev.json()
    assert pb["can_proceed"] is True
    assert pb["blocking"] == []
    assert pb["new_net_total"] == "60000.00"
    assert pb["new_vat_total"] == "15000.00"
    assert pb["new_gross_total"] == "75000.00"
    assert pb["already_paid_amount"] == "60000.00"
    assert pb["remaining_to_pay"] == "15000.00"
    assert pb["payments_to_transfer_count"] == 1

    # Execute etterfakturering atomically.
    exec_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/etterfakturer",
        json={"document_id": orig["id"], "tax_code": "3"},
    )
    assert exec_res.status_code == 201, exec_res.text
    eb = exec_res.json()
    assert eb["transferred_payment_amount"] == "60000.00"
    assert eb["payment_transfer_voucher_id"] is not None

    # Fetch replacement invoice: gross 75 000, paid 60 000, outstanding 15 000 (the VAT only!).
    repl = client.get(f"/api/v1/companies/{cid}/faktura/{eb['replacement_document_id']}").json()
    assert repl["seller_vat_registered"] is True
    assert repl["net_total"] == "60000.00"
    assert repl["vat_total"] == "15000.00"
    assert repl["gross_total"] == "75000.00"
    assert repl["paid_amount"] == "60000.00"
    assert repl["outstanding"] == "15000.00"

    # Both credit note and replacement invoice EHF XML must pass UBL 2.1 XSD + CEN + Peppol!
    ehf_repl = client.get(f"/api/v1/companies/{cid}/faktura/{eb['replacement_document_id']}/ehf")
    assert ehf_repl.status_code == 200
    findings_repl = [f for f in validator().validate(ehf_repl.text) if f.fatal]
    assert findings_repl == [], findings_repl

    ehf_credit = client.get(f"/api/v1/companies/{cid}/faktura/{eb['credit_note_id']}/ehf")
    assert ehf_credit.status_code == 200
    findings_credit = [f for f in validator().validate(ehf_credit.text) if f.fatal]
    assert findings_credit == [], findings_credit

    # Trying to etterfakturere the same invoice a second time is refused.
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/etterfakturer",
        json={"document_id": orig["id"], "tax_code": "3"},
    )
    assert again.status_code == 422

    # Completed list records the pair and removes original from candidates.
    final_overview = client.get(f"/api/v1/companies/{cid}/mva/registrering").json()
    assert all(
        c["document_id"] != orig["id"] for c in final_overview["etterfakturering_candidates"]
    )
    assert len(final_overview["completed_etterfakturaer"]) == 1
    assert (
        final_overview["completed_etterfakturaer"][0]["replacement_document_id"]
        == eb["replacement_document_id"]
    )


# --- Tilbakegående avgiftsoppgjør (mval § 8-6) ------------------------------------


def test_tilbakegaaende_avgiftsoppgjor_scans_posts_reconciles_and_reverses(
    client: TestClient,
) -> None:
    """§ 8-6 claim lands in MVA-melding, reconciles 2710 to 0.00, guards double-claim, reverses."""
    company = _unregistered_company(client)
    cid = company["id"]

    reg_date = date(THIS_YEAR, 5, 1)
    # Pre-registration purchases:
    # 1) Eligible 25 % office laptop on 6500 (12 500 kr gross -> 2 500 kr VAT)
    laptop = _post_purchase(
        client,
        cid,
        occurred_on=date(THIS_YEAR, 2, 15),
        account="6500",
        amount="12500.00",
        description="Bærbar PC til drift",
    )
    # 2) Eligible 25 % software on 6810 (2 500 kr gross -> 500 kr VAT)
    software = _post_purchase(
        client,
        cid,
        occurred_on=date(THIS_YEAR, 3, 20),
        account="6810",
        amount="2500.00",
        description="Designverktøy årsabonnement",
    )
    # 3) Excluded: insurance on 7500 (no VAT in Norway) and bank fees on 7770
    _post_purchase(
        client,
        cid,
        occurred_on=date(THIS_YEAR, 3, 22),
        account="7500",
        amount="3000.00",
        description="Ansvarsforsikring",
    )
    _post_purchase(
        client,
        cid,
        occurred_on=date(THIS_YEAR, 3, 23),
        account="7770",
        amount="250.00",
        description="Bankgebyr",
    )

    # Activate VAT registration from May 1 (3. termin: May-June).
    act = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/aktiver",
        json={"vat_registered_from": reg_date.isoformat()},
    )
    assert act.status_code == 200, act.text

    overview = client.get(
        f"/api/v1/companies/{cid}/mva/registrering",
        params={"dato": date(THIS_YEAR, 5, 15).isoformat()},
    ).json()
    cand_ids = {c["source_transaction_id"] for c in overview["retroactive_candidates"]}
    assert laptop["id"] in cand_ids
    assert software["id"] in cand_ids
    # Insurance (7500) and bank fees (7770) are automatically excluded from suggestions.
    assert all(
        c["account_number"] not in {"7500", "7770"} for c in overview["retroactive_candidates"]
    )
    assert overview["estimated_recoverable_vat"] == "3000.00"
    # Even with eligible § 8-6 purchases right after registration, an already
    # VAT-registered company does not show the «Mål: Bli mva-registrert» card on home.
    assert overview["show_on_home"] is False

    # Post the consolidated § 8-6 voucher on May 10 (3. termin).
    post_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/tilbakegaaende",
        json={
            "occurred_on": date(THIS_YEAR, 5, 10).isoformat(),
            "description": "Tilbakegående avgiftsoppgjør for oppstartskjøp",
            "items": [
                {
                    "source_transaction_id": laptop["id"],
                    "account_number": "6500",
                    "tax_code": "1",
                    "vat_amount": "2500.00",
                    "original_gross_amount": "12500.00",
                    "description": "MVA på bærbar PC",
                },
                {
                    "source_transaction_id": software["id"],
                    "account_number": "6810",
                    "tax_code": "1",
                    "vat_amount": "500.00",
                    "original_gross_amount": "2500.00",
                    "description": "MVA på designverktøy",
                },
            ],
        },
    )
    assert post_res.status_code == 201, post_res.text
    claim = post_res.json()
    assert claim["total_vat"] == "3000.00"
    assert claim["item_count"] == 2
    assert claim["voucher_no"].startswith(f"{THIS_YEAR}-")

    # Double-claiming the same source voucher must be refused.
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/tilbakegaaende",
        json={
            "occurred_on": date(THIS_YEAR, 5, 11).isoformat(),
            "items": [
                {
                    "source_transaction_id": laptop["id"],
                    "account_number": "6500",
                    "tax_code": "1",
                    "vat_amount": "2500.00",
                }
            ],
        },
    )
    assert dup.status_code == 422

    # MVA-melding for 3. termin (May-June) must include -3 000.00 kr on code 1
    # AND reconcile account 2710 to 0.00 kr!
    preview_mva = client.get(
        f"/api/v1/companies/{cid}/mva/termin",
        params={"aar": THIS_YEAR, "termin": 3},
    )
    assert preview_mva.status_code == 200, preview_mva.text
    pm = preview_mva.json()
    code_1_lines = [ln for ln in pm["lines"] if ln["mva_kode"] == "1"]
    assert len(code_1_lines) == 1
    assert Decimal(code_1_lines[0]["merverdiavgift"]) == Decimal("-3000.00")
    assert Decimal(pm["fastsatt_merverdiavgift"]) == Decimal("-3000.00")
    assert Decimal(pm["reconciliation"]["difference"]) == Decimal("0.00")

    # Overview reports total_claimed_vat == 3000.00, suggested merknad, and 0 candidates.
    after_claim = client.get(
        f"/api/v1/companies/{cid}/mva/registrering",
        params={"dato": date(THIS_YEAR, 5, 15).isoformat()},
    ).json()
    assert after_claim["total_claimed_vat"] == "3000.00"
    assert after_claim["retroactive_candidates"] == []
    assert after_claim["suggested_melding_merknad"] is not None
    assert "§ 8-6" in after_claim["suggested_melding_merknad"]

    # Reversing the claim nets the MVA-melding back to 0 and unlocks both purchases!
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/tilbakegaaende/{claim['id']}/reversering",
    )
    assert rev.status_code == 201, rev.text
    assert rev.json()["is_reversal"] is True

    after_rev = client.get(
        f"/api/v1/companies/{cid}/mva/registrering",
        params={"dato": date(THIS_YEAR, 5, 15).isoformat()},
    ).json()
    assert after_rev["total_claimed_vat"] == "0.00"
    unlocked_ids = {c["source_transaction_id"] for c in after_rev["retroactive_candidates"]}
    assert laptop["id"] in unlocked_ids
    assert software["id"] in unlocked_ids

    preview_after_rev = client.get(
        f"/api/v1/companies/{cid}/mva/termin",
        params={"aar": THIS_YEAR, "termin": 3},
    ).json()
    assert Decimal(preview_after_rev["fastsatt_merverdiavgift"]) == Decimal("0.00")
    assert Decimal(preview_after_rev["reconciliation"]["difference"]) == Decimal("0.00")


# --- Mobile push notifications at 80 % and >100 % ---------------------------------


def test_mva_threshold_push_notifications_dedupe_and_zero_pii(
    client: TestClient, database_url: str
) -> None:
    """Push triggers at 80 % (approaching) and >100 % (crossed), deduplicates, leaks zero PII."""
    company = _unregistered_company(client)
    cid = company["id"]

    # Register a mobile push device and confirm mva_threshold preference defaults to True.
    prefs = client.get("/api/v1/account/notifications/preferences").json()
    assert prefs["mva_threshold"] is True

    reg_dev = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "11111111-2222-4333-8444-555555555555",
            "platform": PushPlatform.IOS.value,
            "expo_push_token": "ExponentPushToken[testMvaGoalToken123456]",
            "device_name": "iPhone test",
        },
    )
    assert reg_dev.status_code in {200, 201}, reg_dev.text

    sent: list[PushPayload] = []

    async def fake_send(_device: Any, payload: PushPayload, _settings: Any) -> DeliveryOutcome:
        sent.append(payload)
        return DeliveryOutcome(sent=True, provider="test")

    async def _run_notify() -> int:
        engine = create_async_engine(database_url)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as session:
                comp = await session.scalar(select(Company).where(Company.id == cid))
                assert comp is not None
                count = await mva_push.notify_mva_threshold_for_company(
                    session, company=comp, as_of=TODAY
                )
                await session.commit()
                return count
        finally:
            await engine.dispose()

    transport.set_sender_override(fake_send)
    try:
        # 1) Issue a 42 000 kr invoice (84 % of 50 000 kr) -> approaching push fires automatically.
        _issue_zero_invoice(client, cid, amount="42000.00", delivery_date=TODAY)
        assert len(sent) == 1
        # Running notification sweep again is deduplicated.
        assert asyncio.run(_run_notify()) == 0
        first = sent[0]
        assert first.data["route"] == "/frister/mva-registrering"
        assert first.data["type"] == "mva_threshold"
        assert first.data["milestone"] == "approaching"
        assert first.time_sensitive is False
        # Zero PII / zero amounts in push title and body.
        assert "42" not in first.title and "42" not in first.body
        assert company["name"] not in first.title and company["name"] not in first.body

        # 2) Issue another 10 000 kr invoice (total 52 000 kr > 50 000 kr) -> crossed push fires.
        _issue_zero_invoice(client, cid, amount="10000.00", delivery_date=TODAY)
        assert len(sent) == 2
        assert asyncio.run(_run_notify()) == 0
        second = sent[1]
        assert second.data["milestone"] == "crossed"
        assert second.time_sensitive is True
        assert "52" not in second.title and "52" not in second.body
    finally:
        transport.set_sender_override(None)

    # 3) Preference toggle disables mva_threshold cleanly.
    patched = write(
        client,
        "PATCH",
        "/api/v1/account/notifications/preferences",
        json={"mva_threshold": False},
    )
    assert patched.status_code == 200
    assert patched.json()["mva_threshold"] is False
    assert notifications_service is not None


def test_mva_threshold_cold_imports_have_no_cycle() -> None:
    """Cold-importing ``mva_threshold`` or its routers before ``notifications.service`` must work.

    Plugin entry points (and ``verify_schema``) can import ``api.v1.cashflow`` before
    ``notifications.service``; if ``notifications.service.__init__`` eagerly re-exports
    ``mva_threshold``, Python raises a circular ``ImportError`` at startup.
    """
    for mod in (
        "myntos.domain.notifications.mva_threshold",
        "myntos.api.v1.cashflow",
        "myntos.api.v1.manuelt_bilag",
    ):
        proc = subprocess.run(  # noqa: S603
            [sys.executable, "-c", f"import {mod}"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Cold import of {mod} failed:\n{proc.stderr}"


def test_mixed_activity_exempt_3200_drafts_crossing_and_etterfakturering(
    client: TestClient,
) -> None:
    """Mixed-activity ENK: kap. 3 exempt sales (3200) never trigger 50 000 kr or get 25 % VAT."""
    company = _unregistered_company(client)
    cid = company["id"]

    # 1. Standard chart includes 3200 mapped to næringsspesifikasjon post 3200.
    chart_res = client.get(f"/api/v1/companies/{cid}/kontoplan")
    assert chart_res.status_code == 200
    acct_3200 = next(
        (a for a in chart_res.json()["accounts"] if a["number"] == "3200"),
        None,
    )
    assert acct_3200 is not None
    assert acct_3200["grouping_code"] == "3200"

    # 2. Cashflow category salg_unntatt_mva posts to 3200 with code 0 when unregistered
    #    and stays excluded from the 50 000 kr rolling threshold.
    cf_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_unntatt_mva",
            "occurred_on": TODAY.isoformat(),
            "gross_amount": "40000.00",
            "description": "Undervisning utenfor mva-loven",
        },
    )
    assert cf_res.status_code == 201, cf_res.text
    assert cf_res.json()["tax_code"] == "0"

    # 3. Pure exempt (3200) invoice draft of 60 000 kr: NO draft warning, 0 kr draft projection,
    #    and when issued it stays excluded from turnover and etterfakturering candidates.
    exempt_draft = create_draft(
        client,
        cid,
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
        lines=[
            {
                "description": "Helsetjenester (unntatt kap. 3)",
                "quantity": "1",
                "unit_price": "60000.00",
                "tax_code": "0",
                "income_account_number": "3200",
            }
        ],
    )
    kontroll_exempt = client.get(f"/api/v1/companies/{cid}/faktura/{exempt_draft['id']}/kontroll")
    assert kontroll_exempt.status_code == 200
    assert not any(v["field"] == "vat_threshold" for v in kontroll_exempt.json())

    ov_before_issue = client.get(f"/api/v1/companies/{cid}/mva/registrering").json()
    assert Decimal(ov_before_issue["rolling_12m_turnover"]) == Decimal("0.00")
    assert Decimal(ov_before_issue["excluded_income_12m"]) == Decimal("40000.00")
    assert ov_before_issue["draft_invoices_count"] == 0
    assert Decimal(ov_before_issue["draft_invoices_total"]) == Decimal("0.00")
    assert ov_before_issue["draft_would_cross"] is False

    exempt_issued = issue(client, cid, exempt_draft["id"])
    assert exempt_issued.status_code == 201, exempt_issued.text
    exempt_doc_id = exempt_issued.json()["id"]

    # 4. Mixed draft: 30 000 kr taxable consulting (3100) + 40 000 kr exempt teaching (3200).
    #    Only the 30 000 kr taxable part counts in draft projection -> no crossing warning yet.
    mixed_draft = create_draft(
        client,
        cid,
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
        lines=[
            {
                "description": "Rådgivning",
                "quantity": "1",
                "unit_price": "30000.00",
                "tax_code": "0",
            },
            {
                "description": "Kurs og undervisning",
                "quantity": "1",
                "unit_price": "40000.00",
                "tax_code": "0",
                "income_account_number": "3200",
            },
        ],
    )
    kontroll_mixed_under = client.get(
        f"/api/v1/companies/{cid}/faktura/{mixed_draft['id']}/kontroll"
    )
    assert kontroll_mixed_under.status_code == 200
    assert not any(v["field"] == "vat_threshold" for v in kontroll_mixed_under.json())

    ov_mixed_draft = client.get(f"/api/v1/companies/{cid}/mva/registrering").json()
    assert ov_mixed_draft["draft_invoices_count"] == 1
    assert Decimal(ov_mixed_draft["draft_invoices_total"]) == Decimal("30000.00")
    assert ov_mixed_draft["draft_would_cross"] is False

    # Issue the mixed draft (30 000 kr taxable + 40 000 kr exempt) -> still under 50 000 kr.
    assert issue(client, cid, mixed_draft["id"]).status_code == 201
    ov_after_30k = client.get(f"/api/v1/companies/{cid}/mva/registrering").json()
    assert Decimal(ov_after_30k["rolling_12m_turnover"]) == Decimal("30000.00")
    assert Decimal(ov_after_30k["excluded_income_12m"]) == Decimal("140000.00")
    assert ov_after_30k["status"] == "under_grense"

    # 5. Crossing mixed invoice: 35 000 kr consulting (3100) + 20 000 kr exempt (3200).
    #    Brings taxable turnover to 65 000 kr (> 50 000 kr) while keeping 20 000 kr exempt.
    crossing_draft = create_draft(
        client,
        cid,
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
        lines=[
            {
                "description": "Utviklingstjenester",
                "quantity": "1",
                "unit_price": "35000.00",
                "tax_code": "0",
            },
            {
                "description": "Foredrag og undervisning",
                "quantity": "1",
                "unit_price": "20000.00",
                "tax_code": "0",
                "income_account_number": "3200",
            },
        ],
    )
    kontroll_cross = client.get(f"/api/v1/companies/{cid}/faktura/{crossing_draft['id']}/kontroll")
    assert any(v["field"] == "vat_threshold" for v in kontroll_cross.json())

    crossing_res = issue(client, cid, crossing_draft["id"])
    assert crossing_res.status_code == 201, crossing_res.text
    crossing_id = crossing_res.json()["id"]

    # Activate VAT registration from TODAY.
    act = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/aktiver",
        json={"vat_registered_from": TODAY.isoformat()},
    )
    assert act.status_code == 200, act.text
    ov_reg = act.json()
    assert Decimal(ov_reg["rolling_12m_turnover"]) == Decimal("65000.00")
    assert Decimal(ov_reg["excluded_income_12m"]) == Decimal("160000.00")

    # Pure exempt 3200 invoice must NOT be offered for etterfakturering;
    # mixed crossing invoice estimates 25 % VAT on the 35 000 kr taxable portion only (8 750 kr).
    cand_by_id = {c["document_id"]: c for c in ov_reg["etterfakturering_candidates"]}
    assert exempt_doc_id not in cand_by_id
    assert crossing_id in cand_by_id
    assert Decimal(cand_by_id[crossing_id]["estimated_vat_25"]) == Decimal("8750.00")

    # 6. Etterfakturering preview automatically keeps line 2 (3200) at code 6 (0 % VAT)
    #    and applies 25 % VAT (code 3) only to line 1 (3100).
    prev_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/etterfakturer/forhandsvis",
        json={"document_id": crossing_id, "tax_code": "3"},
    )
    assert prev_res.status_code == 200, prev_res.text
    prev = prev_res.json()
    assert prev["can_proceed"] is True
    assert Decimal(prev["new_net_total"]) == Decimal("55000.00")
    assert Decimal(prev["new_vat_total"]) == Decimal("8750.00")
    assert Decimal(prev["new_gross_total"]) == Decimal("63750.00")
    assert prev["lines"][0]["tax_code"] == "3"
    assert Decimal(prev["lines"][0]["vat_amount"]) == Decimal("8750.00")
    assert prev["lines"][1]["tax_code"] == "6"
    assert Decimal(prev["lines"][1]["vat_amount"]) == Decimal("0.00")

    # Overriding ALL lines to code 6 must block proceeding.
    all_exempt_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/etterfakturer/forhandsvis",
        json={"document_id": crossing_id, "tax_code": "3", "line_tax_codes": {1: "6", 2: "6"}},
    )
    assert all_exempt_prev.status_code == 200, all_exempt_prev.text
    assert all_exempt_prev.json()["can_proceed"] is False
    assert all_exempt_prev.json()["blocking"]

    # Executing mixed etterfakturering succeeds and emits valid Peppol BIS 3.0 EHF XML.
    exec_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/etterfakturer",
        json={"document_id": crossing_id, "tax_code": "3"},
    )
    assert exec_res.status_code == 201, exec_res.text
    repl_id = exec_res.json()["replacement_document_id"]
    repl_doc = client.get(f"/api/v1/companies/{cid}/faktura/{repl_id}").json()
    assert repl_doc["lines"][0]["tax_code"] == "3"
    assert repl_doc["lines"][0]["income_account_number"] == "3000"
    assert repl_doc["lines"][1]["tax_code"] == "6"
    assert repl_doc["lines"][1]["income_account_number"] == "3200"
    assert Decimal(repl_doc["vat_total"]) == Decimal("8750.00")

    ehf_res = client.get(f"/api/v1/companies/{cid}/faktura/{repl_id}/ehf")
    assert ehf_res.status_code == 200
    assert [f for f in validator().validate(ehf_res.text) if f.flag == "fatal"] == []


def test_account_3200_auto_seeds_on_demand_for_existing_companies(
    client: TestClient,
    database_url: str,
) -> None:
    """Older companies seeded before 3200 joined STANDARD_ACCOUNTS get 3200 on first use."""
    from sqlalchemy import delete

    from myntos.domain.ledger.models import Account

    company = _unregistered_company(client)
    cid = company["id"]

    async def _drop_3200() -> None:
        engine = create_async_engine(database_url)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as session:
                await session.execute(
                    delete(Account).where(
                        Account.company_id == cid, Account.account_number == "3200"
                    )
                )
                await session.commit()
        finally:
            await engine.dispose()

    asyncio.run(_drop_3200())

    # Creating and issuing an exempt invoice on 3200 auto-seeds 3200 cleanly.
    draft = create_draft(
        client,
        cid,
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
        lines=[
            {
                "description": "Undervisning",
                "quantity": "1",
                "unit_price": "15000.00",
                "tax_code": "0",
                "income_account_number": "3200",
            }
        ],
    )
    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    assert issued.json()["lines"][0]["income_account_number"] == "3200"


def test_already_vat_registered_company_hides_goal_on_home(client: TestClient) -> None:
    """Already VAT-registered companies never show the homescreen «Bli mva-registrert» goal."""
    session = register(client)
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(
        client,
        org_id,
        vat_registered=True,
        first_financial_year=(TODAY - timedelta(days=10)).year,
    )
    cid = company["id"]

    # Even with an uncoded purchase on 4000 that surfaces as a retroactive candidate,
    # an already VAT-registered company must keep show_on_home=False.
    _post_purchase(
        client,
        cid,
        occurred_on=TODAY - timedelta(days=10),
        account="4000",
        amount="12500.00",
        description="Varekjøp uten mva-kode",
    )

    overview = client.get(f"/api/v1/companies/{cid}/mva/registrering").json()
    assert overview["vat_registered"] is True
    assert overview["status"] == "registrert"
    assert overview["goal_hidden"] is False
    assert len(overview["retroactive_candidates"]) == 1
    assert overview["show_on_home"] is False

    # Explicitly setting goal_hidden=False still keeps show_on_home=False while registered.
    unhide = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/mva/registrering/maal",
        json={"goal_hidden": False},
    )
    assert unhide.status_code == 200, unhide.text
    assert unhide.json()["show_on_home"] is False


def test_mva_threshold_crossed_alert_does_not_repeat_when_sliding_window_shifts(
    client: TestClient, database_url: str
) -> None:
    """Once the VAT limit passed alert has fired, sliding window rollover must NOT re-fire it."""
    from myntos.domain.mva.registration import compute_threshold_snapshot
    from myntos.domain.notifications import mva_threshold as mva_push
    from myntos.domain.notifications import transport
    from myntos.domain.notifications.models import PushPlatform
    from myntos.domain.notifications.transport import DeliveryOutcome

    session = register(client, "sliding-mva@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(
        client,
        org_id,
        vat_registered=False,
        first_financial_year=2025,
    )
    cid = company["id"]

    reg_dev = write(
        client,
        "PUT",
        "/api/v1/account/notifications/devices",
        json={
            "installation_id": "22222222-3333-4444-8555-666666666666",
            "platform": PushPlatform.IOS.value,
            "expo_push_token": "ExponentPushToken[slidingMvaToken12345]",
            "device_name": "iPhone sliding",
        },
    )
    assert reg_dev.status_code in {200, 201}, reg_dev.text

    sent: list[PushPayload] = []

    async def fake_send(_device: Any, payload: PushPayload, _settings: Any) -> DeliveryOutcome:
        sent.append(payload)
        return DeliveryOutcome(sent=True, provider="test")

    async def _run_at(as_of: date) -> tuple[int, date | None]:
        engine = create_async_engine(database_url)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as db_session:
                comp = await db_session.scalar(select(Company).where(Company.id == cid))
                assert comp is not None
                snap = await compute_threshold_snapshot(
                    db_session, company=comp, as_of=as_of, include_drafts=False
                )
                count = await mva_push.notify_mva_threshold_for_company(
                    db_session, company=comp, as_of=as_of
                )
                await db_session.commit()
                return count, snap.crossed_on
        finally:
            await engine.dispose()

    # Post 3 sales spanning 2025 so that when the 2025-02-01 sale ages out of the
    # 12-month window on 2026-02-05, rolling turnover stays > 50 000 kr and
    # snap.crossed_on shifts from 2025-06-01 to 2025-08-01!
    for day, amount in (
        (date(2025, 2, 1), "25000.00"),
        (date(2025, 6, 1), "30000.00"),
        (date(2025, 8, 1), "25000.00"),
    ):
        r = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/manuelt-bilag",
            json={
                "occurred_on": day.isoformat(),
                "description": f"Salg {day.isoformat()}",
                "explanation": "Avgiftspliktig salg før mva-registrering",
                "lines": [
                    {"account_number": "1920", "debit": amount, "credit": "0.00"},
                    {"account_number": "3000", "debit": "0.00", "credit": amount},
                ],
            },
        )
        assert r.status_code == 201, r.text

    transport.set_sender_override(fake_send)
    try:
        # Day 1 (2026-01-15): crossed_on = 2025-06-01 -> fires once.
        c1, crossed1 = asyncio.run(_run_at(date(2026, 1, 15)))
        assert crossed1 == date(2025, 6, 1)
        assert c1 == 1
        assert len(sent) == 1
        assert sent[0].data["milestone"] == "crossed"

        # Day 2 (2026-02-05): 2025-02-01 drops out -> crossed_on shifts to 2025-08-01!
        # Deduplication key must remain stable and send ZERO duplicate notifications.
        c2, crossed2 = asyncio.run(_run_at(date(2026, 2, 5)))
        assert crossed2 == date(2025, 8, 1)
        assert c2 == 0
        assert len(sent) == 1
    finally:
        transport.set_sender_override(None)
