"""Tests for Workstream 5: Live PSD2 cash visibility across Overview, Likviditet & Avstemming.

Covers:
1. ``GET /api/v1/companies/{company_id}/betalinger/bankkobling/oversikt``:
   - Single-round-trip DB-only snapshot (zero external ZTL HTTP calls).
   - Exact NOK Decimal totals (excluding non-NOK accounts from NOK sums).
   - Active vs expiring-soon vs expired vs revoked consent filtering.
   - Payment counts: ``Unsigned``, four-eyes ``PartlySigned``, in-flight, and
     ``Completed`` bookable-unbooked vs already-settled / non-bookable.
   - Unmatched ``BankStatementLine`` count scoped to linked active accounts.
   - Sibling-company isolation and ``KEY_READ`` agent-key access.
2. ``GET /api/v1/companies/{company_id}/likviditet`` (+ ``/csv``):
   - Live PSD2 balances, GL-vs-bank difference warning, and pending PSD2
     payment totals + warning.
   - ``bruk_banksaldo=true`` recalculating opening, ending, lowest balance,
     ``goes_negative``, weekly/monthly buckets, and CSV export from live bank
     balance while preserving ``gl_opening_balance``.
   - Clean fallback to GL with a Bokmål warning when ``bruk_banksaldo=true``
     without any live NOK PSD2 balance.
3. ``GET /api/v1/companies/{company_id}/avstemming`` (+ ``/dokumentasjon.zip``):
   - Additive PSD2 bank summary (``bank.psd2_*``) and Bank card metrics while
     preserving existing check ``status`` invariants.
   - Today-only live GL-vs-PSD2 difference issue and expiring-consent BankID
     renewal issue.
   - ``psd2-bankstatus.csv`` included in the auditor ZIP + ``manifest.json``
     SHA-256 checksum when PSD2 accounts are connected (and omitted otherwise).
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import zipfile
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    BankPaymentKind,
    OpenBankingProviderCode,
)
from myntos.domain.ledger import statutory
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.likviditet import service as likviditet_service
from tests.conftest import agent_header
from tests.test_bank_api import ACCOUNT, YEAR
from tests.test_cashflow_api import record
from tests.test_psd2_reconciliation import (
    _create_supplier,
    _create_supplier_invoice,
    _make_company,
    _seed_bank_line,
    _seed_instruction,
)
from tests.test_ztl_psd2 import ORGNR_A, ORGNR_B

FIXTURES_BANK = Path(__file__).parent / "fixtures" / "bank"
CAMT_MARCH = (FIXTURES_BANK / "camt053_v02_mars.xml").read_bytes()


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _seed_onboarding(
    client: TestClient,
    *,
    company_id: int,
    orgnr: str,
    status: str = "Accepted",
) -> int:
    async def _run() -> int:
        async with _sessions(client)() as db:
            row = BankOnboarding(
                company_id=company_id,
                provider=OpenBankingProviderCode.ZTL.value,
                country_code="NO",
                organization_number=orgnr,
                external_onboarding_id=f"onb-{company_id}-{status.lower()}",
                status=status,
                signers_json=[],
            )
            db.add(row)
            await db.commit()
            return row.id

    return asyncio.run(_run())


def _seed_consent_and_account(
    client: TestClient,
    *,
    company_id: int,
    company_bank_account_id: int | None,
    status: str = BankConsentStatus.AKTIV.value,
    expires_at: datetime | None = None,
    bic: str = "DNBANOKK",
    bank_name: str = "DNB Bedrift",
    external_account_id: str = "ztl-acct-1",
    account_name: str = "Driftskonto",
    bban: str = ACCOUNT,
    currency: str = "NOK",
    booked_balance: Decimal | None = Decimal("100000.00"),
    available_balance: Decimal | None = Decimal("95000.00"),
    balance_fetched_at: datetime | None = None,
    last_synced_at: datetime | None = None,
    create_account: bool = True,
) -> tuple[int, int | None]:
    async def _run() -> tuple[int, int | None]:
        now = utc_now()
        async with _sessions(client)() as db:
            consent = BankConsent(
                company_id=company_id,
                provider=OpenBankingProviderCode.ZTL.value,
                bank_account_id=company_bank_account_id,
                external_consent_id=f"cons-{company_id}-{external_account_id}",
                bic=bic,
                bank_name=bank_name,
                usage="BUSINESS",
                provider_status="VALID" if status == BankConsentStatus.AKTIV.value else status,
                status=status,
                valid_days=180,
                granted_at=now - timedelta(days=30),
                expires_at=expires_at,
                revoked_at=now if status == BankConsentStatus.TILBAKEKALT.value else None,
            )
            db.add(consent)
            await db.flush()

            acct_id: int | None = None
            if create_account:
                acct = BankConnectedAccount(
                    company_id=company_id,
                    consent_id=consent.id,
                    company_bank_account_id=company_bank_account_id,
                    provider=OpenBankingProviderCode.ZTL.value,
                    external_account_id=external_account_id,
                    name=account_name,
                    bic=bic,
                    bban=bban,
                    country="NO",
                    currency=currency,
                    booked_balance=booked_balance,
                    available_balance=available_balance,
                    balance_currency=currency,
                    balance_fetched_at=balance_fetched_at or now,
                    last_synced_at=last_synced_at,
                )
                db.add(acct)
                await db.flush()
                acct_id = acct.id

            await db.commit()
            return consent.id, acct_id

    return asyncio.run(_run())


# ---------------------------------------------------------------------------
# 1. Single-round-trip Live PSD2 Overview Endpoint
# ---------------------------------------------------------------------------


def test_open_banking_overview_aggregates_balances_consents_payments_and_isolates_companies(
    client: TestClient,
) -> None:
    cid_a, ba_a, sess = _make_company(client, "Oversikt Alfa AS", ORGNR_A)
    cid_b, ba_b, _ = _make_company(client, "Oversikt Beta AS", ORGNR_B, session=sess)

    # Empty baseline on company B.
    empty_resp = client.get(f"/api/v1/companies/{cid_b}/betalinger/bankkobling/oversikt")
    assert empty_resp.status_code == 200, empty_resp.text
    empty_data = empty_resp.json()
    assert empty_data["company_id"] == cid_b
    assert empty_data["onboarding_status"] is None
    assert empty_data["active_consents_count"] == 0
    assert empty_data["expiring_consents"] == []
    assert empty_data["connected_accounts"] == []
    assert empty_data["total_booked_nok"] is None
    assert empty_data["total_available_nok"] is None
    assert empty_data["pending_approvals_count"] == 0
    assert empty_data["partly_signed_count"] == 0
    assert empty_data["in_progress_count"] == 0
    assert empty_data["completed_unbooked_count"] == 0
    assert empty_data["unmatched_bank_lines_count"] == 0

    now = utc_now()
    _seed_onboarding(client, company_id=cid_a, orgnr=ORGNR_A, status="Accepted")

    # 1) Active consent with NOK account (far expiry).
    cons_ok, acct_nok1 = _seed_consent_and_account(
        client,
        company_id=cid_a,
        company_bank_account_id=ba_a,
        status=BankConsentStatus.AKTIV.value,
        expires_at=now + timedelta(days=90),
        external_account_id="acct-nok-1",
        account_name="Driftskonto NOK",
        booked_balance=Decimal("120000.50"),
        available_balance=Decimal("115000.25"),
        last_synced_at=now - timedelta(hours=2),
    )
    # 2) Active consent expiring in 5 days -> counts as active AND expiring!
    cons_soon, _ = _seed_consent_and_account(
        client,
        company_id=cid_a,
        company_bank_account_id=None,
        status=BankConsentStatus.AKTIV.value,
        expires_at=now + timedelta(days=5),
        bic="NDEANOKK",
        bank_name="Nordea",
        external_account_id="acct-nok-2",
        account_name="Sparekonto NOK",
        bban="12345678903",
        booked_balance=Decimal("30000.25"),
        available_balance=Decimal("30000.25"),
    )
    # 3) Active consent with EUR account: in connected_accounts, excluded from NOK totals.
    _seed_consent_and_account(
        client,
        company_id=cid_a,
        company_bank_account_id=None,
        status=BankConsentStatus.AKTIV.value,
        expires_at=now + timedelta(days=120),
        bic="HANDNOKK",
        bank_name="Handelsbanken",
        external_account_id="acct-eur-1",
        account_name="Valutakonto EUR",
        bban="NO9386011117947",
        currency="EUR",
        booked_balance=Decimal("5000.00"),
        available_balance=Decimal("4500.00"),
    )
    # 4) Expired consent: in expiring_consents, not in active_consents_count or connected_accounts.
    cons_expired, _ = _seed_consent_and_account(
        client,
        company_id=cid_a,
        company_bank_account_id=None,
        status=BankConsentStatus.AKTIV.value,
        expires_at=now - timedelta(days=2),
        bic="SPTRNO22",
        bank_name="SpareBank 1",
        external_account_id="acct-expired",
        account_name="Utløpt konto",
        booked_balance=Decimal("999999.00"),
        available_balance=Decimal("999999.00"),
    )
    # 5) Revoked consent -> excluded from both active and expiring.
    _seed_consent_and_account(
        client,
        company_id=cid_a,
        company_bank_account_id=None,
        status=BankConsentStatus.TILBAKEKALT.value,
        expires_at=now - timedelta(days=1),
        bic="DABANO22",
        bank_name="Danske Bank",
        external_account_id="acct-revoked",
        account_name="Tilbakekalt konto",
        booked_balance=Decimal("888888.00"),
        available_balance=Decimal("888888.00"),
    )

    # Seed payment instructions in every relevant state.
    supplier_id = _create_supplier(client, cid_a, "Leverandør Oversikt AS")
    inv = _create_supplier_invoice(
        client,
        cid_a,
        party_id=supplier_id,
        invoice_number="INV-OV-1",
        gross_amount="2500.00",
    )
    _seed_instruction(
        client,
        company_id=cid_a,
        consent_id=cons_ok,
        connected_account_id=acct_nok1,
        status="Unsigned",
        end_to_end_id="OV-UNSIGNED-1",
        amount=Decimal("1000.00"),
    )
    _seed_instruction(
        client,
        company_id=cid_a,
        consent_id=cons_ok,
        connected_account_id=acct_nok1,
        status="PartlySigned",
        end_to_end_id="OV-PARTLY-1",
        amount=Decimal("2000.00"),
    )
    _seed_instruction(
        client,
        company_id=cid_a,
        consent_id=cons_ok,
        connected_account_id=acct_nok1,
        status="PartlySigned",
        end_to_end_id="OV-PARTLY-2",
        amount=Decimal("3000.00"),
    )
    _seed_instruction(
        client,
        company_id=cid_a,
        consent_id=cons_ok,
        connected_account_id=acct_nok1,
        status="InProgress",
        end_to_end_id="OV-INPROG-1",
        amount=Decimal("4000.00"),
    )
    # Completed & bookable (linked to supplier invoice, unsettled).
    _seed_instruction(
        client,
        company_id=cid_a,
        consent_id=cons_ok,
        connected_account_id=acct_nok1,
        status="Completed",
        end_to_end_id="OV-COMP-BOOKABLE",
        amount=Decimal("2500.00"),
        supplier_invoice_id=inv["id"],
    )
    # Completed & payroll kind (also 1-click bookable).
    _seed_instruction(
        client,
        company_id=cid_a,
        consent_id=cons_ok,
        connected_account_id=acct_nok1,
        kind=BankPaymentKind.PAYROLL.value,
        status="Completed",
        end_to_end_id="OV-COMP-PAYROLL",
        amount=Decimal("18000.00"),
    )
    # Completed & unlinked domestic (not 1-click bookable without cashflow_type_code).
    _seed_instruction(
        client,
        company_id=cid_a,
        consent_id=cons_ok,
        connected_account_id=acct_nok1,
        status="Completed",
        end_to_end_id="OV-COMP-UNLINKED",
        amount=Decimal("500.00"),
    )
    # Rejected final instruction -> ignored by all counters.
    _seed_instruction(
        client,
        company_id=cid_a,
        consent_id=cons_ok,
        connected_account_id=acct_nok1,
        status="Rejected",
        end_to_end_id="OV-REJECTED",
        amount=Decimal("750.00"),
    )

    # Seed 2 unmatched bank lines on company A's linked bank account and 1 on company B.
    _seed_bank_line(
        client,
        company_id=cid_a,
        bank_account_id=ba_a,
        booking_date=date(YEAR, 3, 21),
        amount=Decimal("1250.00"),
        direction=CashFlowDirection.UT,
    )
    _seed_bank_line(
        client,
        company_id=cid_a,
        bank_account_id=ba_a,
        booking_date=date(YEAR, 3, 22),
        amount=Decimal("3400.00"),
        direction=CashFlowDirection.INN,
    )
    _seed_bank_line(
        client,
        company_id=cid_b,
        bank_account_id=ba_b,
        booking_date=date(YEAR, 3, 22),
        amount=Decimal("999.00"),
        direction=CashFlowDirection.UT,
    )

    # Query overview for company A.
    resp_a = client.get(f"/api/v1/companies/{cid_a}/betalinger/bankkobling/oversikt")
    assert resp_a.status_code == 200, resp_a.text
    ov = resp_a.json()

    assert ov["company_id"] == cid_a
    assert ov["onboarding_status"] == "Accepted"
    assert ov["active_consents_count"] == 3
    assert len(ov["connected_accounts"]) == 3
    assert Decimal(ov["total_booked_nok"]) == Decimal("150000.75")
    assert Decimal(ov["total_available_nok"]) == Decimal("145000.50")

    expiring_ids = {item["consent_id"] for item in ov["expiring_consents"]}
    assert expiring_ids == {cons_soon, cons_expired}
    by_cid = {item["consent_id"]: item for item in ov["expiring_consents"]}
    assert by_cid[cons_soon]["effective_status"] == "utlop_snart"
    assert by_cid[cons_soon]["days_until_expiry"] is not None
    assert by_cid[cons_expired]["effective_status"] == "utlopt"
    assert by_cid[cons_expired]["renewal_message"] is not None

    assert ov["pending_approvals_count"] == 1
    assert ov["partly_signed_count"] == 2
    assert ov["in_progress_count"] == 1
    assert ov["completed_unbooked_count"] == 2
    assert ov["unmatched_bank_lines_count"] == 2

    # Sibling company B remains completely isolated.
    resp_b = client.get(f"/api/v1/companies/{cid_b}/betalinger/bankkobling/oversikt")
    assert resp_b.status_code == 200
    assert resp_b.json()["active_consents_count"] == 0
    assert resp_b.json()["unmatched_bank_lines_count"] == 0

    # KEY_READ agent key for company A (PSD2 access enabled) reads A, 404 on sibling B.
    key_a = agent_header(client, cid_a, scopes=("read",), psd2_read_allowed=True)
    r_key_a = client.get(
        f"/api/v1/companies/{cid_a}/betalinger/bankkobling/oversikt",
        headers=key_a,
    )
    assert r_key_a.status_code == 200, r_key_a.text
    assert Decimal(r_key_a.json()["total_booked_nok"]) == Decimal("150000.75")

    r_key_b = client.get(
        f"/api/v1/companies/{cid_b}/betalinger/bankkobling/oversikt",
        headers=key_a,
    )
    assert r_key_b.status_code == 404


# ---------------------------------------------------------------------------
# 2. Real-Time PSD2 Context in Likviditetsprognose
# ---------------------------------------------------------------------------


def test_likviditet_live_psd2_context_warnings_and_bruk_banksaldo_recalculation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    as_of = date(YEAR, 4, 15)
    monkeypatch.setattr(likviditet_service, "today_in_norway", lambda: as_of)

    cid, ba_id, _ = _make_company(client, "Likviditet PSD2 AS", ORGNR_A)

    # Book 50 000 NOK into 1920 Bankinnskudd.
    r_dep = record(
        client,
        cid,
        type_code="egenkapitalinnskudd",
        gross_amount="50000.00",
        description="Innskudd bank",
        occurred_on=f"{YEAR}-03-01",
        payment_method="bank",
    )
    assert r_dep.status_code == 201, r_dep.text

    # Add an upcoming supplier invoice of 40 000 NOK due in 10 days.
    supplier_id = _create_supplier(client, cid, "Leverandør Likviditet AS")
    _create_supplier_invoice(
        client,
        cid,
        party_id=supplier_id,
        invoice_number="LIK-1",
        gross_amount="40000.00",
        invoice_date=f"{YEAR}-04-10",
        due_date=(as_of + timedelta(days=10)).isoformat(),
    )

    # Fallback check BEFORE any PSD2 account exists: bruk_banksaldo=true keeps GL + warns.
    r_fallback = client.get(
        f"/api/v1/companies/{cid}/likviditet",
        params={"dager": 30, "bruk_banksaldo": "true"},
    )
    assert r_fallback.status_code == 200, r_fallback.text
    fb = r_fallback.json()
    assert fb["opening_balance_source"] == "gl"
    assert Decimal(fb["opening_balance"]) == Decimal("50000.00")
    assert Decimal(fb["gl_opening_balance"]) == Decimal("50000.00")
    assert fb["live_bank_accounts"] == []
    assert fb["live_booked_total"] is None
    assert fb["live_available_total"] is None
    assert fb["gl_vs_live_bank_diff"] is None
    assert any("sanntidssaldo" in w.lower() for w in fb["warnings"])

    r_fallback_en = client.get(
        f"/api/v1/companies/{cid}/likviditet",
        params={"dager": 30, "bruk_banksaldo": "true"},
        headers={"Accept-Language": "en"},
    )
    assert r_fallback_en.status_code == 200, r_fallback_en.text
    assert any(
        "No real-time NOK balance from bank connection (PSD2) is available yet." in w
        for w in r_fallback_en.json()["warnings"]
    )

    # Now connect an active PSD2 account with booked=35 000, available=30 000 (diff = -15 000 vs GL)
    # and two pending outgoing PSD2 payments (5 000 + 2 500 = 7 500 NOK) + 1 Completed (excluded).
    now = utc_now()
    cons_id, acct_id = _seed_consent_and_account(
        client,
        company_id=cid,
        company_bank_account_id=ba_id,
        status=BankConsentStatus.AKTIV.value,
        expires_at=now + timedelta(days=60),
        external_account_id="lik-acct-1",
        account_name="Driftskonto",
        booked_balance=Decimal("35000.00"),
        available_balance=Decimal("30000.00"),
        last_synced_at=now - timedelta(hours=1),
    )
    _seed_instruction(
        client,
        company_id=cid,
        consent_id=cons_id,
        connected_account_id=acct_id,
        status="Unsigned",
        end_to_end_id="LIK-PEND-1",
        amount=Decimal("5000.00"),
    )
    _seed_instruction(
        client,
        company_id=cid,
        consent_id=cons_id,
        connected_account_id=acct_id,
        status="InProgress",
        end_to_end_id="LIK-PEND-2",
        amount=Decimal("2500.00"),
    )
    _seed_instruction(
        client,
        company_id=cid,
        consent_id=cons_id,
        connected_account_id=acct_id,
        status="Completed",
        end_to_end_id="LIK-DONE-1",
        amount=Decimal("9000.00"),
    )

    # Default (bruk_banksaldo=false): starts from GL (50 000), ends at +10 000 (not negative),
    # while surfacing live bank balances, GL-vs-bank warning, and pending PSD2 warning.
    r_gl = client.get(f"/api/v1/companies/{cid}/likviditet", params={"dager": 30})
    assert r_gl.status_code == 200, r_gl.text
    d_gl = r_gl.json()
    assert d_gl["opening_balance_source"] == "gl"
    assert Decimal(d_gl["opening_balance"]) == Decimal("50000.00")
    assert Decimal(d_gl["gl_opening_balance"]) == Decimal("50000.00")
    assert Decimal(d_gl["ending_balance"]) == Decimal("10000.00")
    assert Decimal(d_gl["lowest_balance"]) == Decimal("10000.00")
    assert d_gl["goes_negative"] is False
    assert len(d_gl["live_bank_accounts"]) == 1
    assert Decimal(d_gl["live_booked_total"]) == Decimal("35000.00")
    assert Decimal(d_gl["live_available_total"]) == Decimal("30000.00")
    assert Decimal(d_gl["gl_vs_live_bank_diff"]) == Decimal("-15000.00")
    assert d_gl["pending_psd2_payments_count"] == 2
    assert Decimal(d_gl["pending_psd2_payments_total"]) == Decimal("7500.00")
    assert any("avviker fra hovedbokens banksaldo" in w for w in d_gl["warnings"])
    assert any("2 ventende PSD2-betalinger" in w and "7 500,00" in w for w in d_gl["warnings"])

    # English request localizes live PSD2 diff and pending-payment warnings cleanly.
    r_gl_en = client.get(
        f"/api/v1/companies/{cid}/likviditet",
        params={"dager": 30},
        headers={"X-Myntos-Language": "en"},
    )
    assert r_gl_en.status_code == 200, r_gl_en.text
    d_gl_en = r_gl_en.json()
    assert any(
        "Booked bank balance (NOK 35,000.00) differs from general ledger bank balance "
        "(NOK 50,000.00) by -NOK 15,000.00." in w
        for w in d_gl_en["warnings"]
    )
    assert any("2 pending PSD2 payments totalling NOK 7,500.00" in w for w in d_gl_en["warnings"])

    # With bruk_banksaldo=true: starts from live_available_total (30 000), so after the
    # 40 000 supplier invoice the forecast drops to -10 000 (goes_negative=True)!
    r_live = client.get(
        f"/api/v1/companies/{cid}/likviditet",
        params={"dager": 30, "bruk_banksaldo": "true"},
    )
    assert r_live.status_code == 200, r_live.text
    d_live = r_live.json()
    assert d_live["opening_balance_source"] == "live_bank"
    assert Decimal(d_live["opening_balance"]) == Decimal("30000.00")
    assert Decimal(d_live["gl_opening_balance"]) == Decimal("50000.00")
    assert Decimal(d_live["ending_balance"]) == Decimal("-10000.00")
    assert Decimal(d_live["lowest_balance"]) == Decimal("-10000.00")
    assert d_live["goes_negative"] is True
    assert Decimal(d_live["weekly_points"][0]["opening_balance"]) == Decimal("30000.00")
    assert Decimal(d_live["weekly_points"][-1]["closing_balance"]) == Decimal("-10000.00")
    assert Decimal(d_live["monthly_points"][0]["opening_balance"]) == Decimal("30000.00")
    assert Decimal(d_live["monthly_points"][-1]["closing_balance"]) == Decimal("-10000.00")

    # CSV export also honors bruk_banksaldo=true and includes live PSD2 balances.
    r_csv = client.get(
        f"/api/v1/companies/{cid}/likviditet/csv",
        params={"dager": 30, "bruk_banksaldo": "true"},
    )
    assert r_csv.status_code == 200
    csv_text = r_csv.content.decode("utf-8-sig")
    assert "30000,00" in csv_text
    assert "sanntidssaldo PSD2" in csv_text
    assert "Sanntidssaldo fra bankkobling (PSD2)" in csv_text


# ---------------------------------------------------------------------------
# 3. Real-Time PSD2 Context in Avstemmingssenter & Auditor ZIP Export
# ---------------------------------------------------------------------------


def test_avstemming_psd2_enrichment_issues_and_zip_csv(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    today = date(YEAR, 4, 20)
    monkeypatch.setattr(statutory, "today_in_norway", lambda: today)

    cid, ba_id, _ = _make_company(client, "Avstemming PSD2 AS", ORGNR_A)

    # Without PSD2: ZIP contains the 6 baseline files + manifest.json (no psd2-bankstatus.csv).
    r_zip_plain = client.get(
        f"/api/v1/companies/{cid}/avstemming/dokumentasjon.zip",
        params={"aar": YEAR, "dato": today.isoformat()},
    )
    assert r_zip_plain.status_code == 200, r_zip_plain.text
    with zipfile.ZipFile(io.BytesIO(r_zip_plain.content)) as zf_plain:
        assert "psd2-bankstatus.csv" not in zf_plain.namelist()
        manifest_plain = json.loads(zf_plain.read("manifest.json").decode("utf-8"))
        assert len(manifest_plain["files"]) == 6

    # Connect an expiring-soon PSD2 account (active, 4 days left) with live balance 25 000 NOK
    # while GL 1920 is 0 NOK (so live diff exists as of today), and no camt.053 imported yet.
    now = utc_now()
    sync_time = datetime(YEAR, 4, 20, 8, 30, tzinfo=UTC)
    _seed_consent_and_account(
        client,
        company_id=cid,
        company_bank_account_id=ba_id,
        status=BankConsentStatus.AKTIV.value,
        expires_at=now + timedelta(days=4),
        external_account_id="avst-acct-1",
        account_name="Driftskonto AS",
        booked_balance=Decimal("25000.00"),
        available_balance=Decimal("24500.00"),
        balance_fetched_at=sync_time,
        last_synced_at=sync_time,
    )

    # Check as of TODAY: Bank card keeps status="mangler_grunnlag" (strictly additive!),
    # carries PSD2 metrics, live GL diff issue, and expiring consent reminder.
    r_today = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"aar": YEAR, "dato": today.isoformat()},
    )
    assert r_today.status_code == 200, r_today.text
    rep_today = r_today.json()

    bank_meta = rep_today["bank"]
    assert bank_meta["psd2_connected_count"] == 1
    assert Decimal(bank_meta["psd2_booked_total"]) == Decimal("25000.00")
    assert Decimal(bank_meta["psd2_available_total"]) == Decimal("24500.00")
    assert bank_meta["psd2_last_synced_at"] is not None
    assert bank_meta["psd2_expiring_consents"] == 1
    assert len(bank_meta["psd2_accounts"]) == 1
    assert bank_meta["psd2_accounts"][0]["account"] == ACCOUNT
    assert bank_meta["psd2_accounts"][0]["consent_status"] == "utlop_snart"

    bank_check = next(c for c in rep_today["checks"] if c["code"] == "bank")
    assert bank_check["status"] == "mangler_grunnlag"
    metric_labels = [m["label"] for m in bank_check["metrics"]]
    assert "Sanntidssaldo i bank (PSD2)" in metric_labels
    assert "Disponibel saldo (PSD2)" in metric_labels
    assert "Sist synkronisert (PSD2)" in metric_labels
    assert any("Sanntidssaldo i banken (PSD2:" in issue for issue in bank_check["issues"])
    assert any("Forny samtykket med BankID" in issue for issue in bank_check["issues"])

    # Check as of a PAST date (< today): live-today GL diff issue must NOT fire,
    # while expiring consent reminder still appears.
    past_date = date(YEAR, 3, 31)
    r_past = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"aar": YEAR, "dato": past_date.isoformat()},
    )
    assert r_past.status_code == 200, r_past.text
    bank_check_past = next(c for c in r_past.json()["checks"] if c["code"] == "bank")
    assert not any("Sanntidssaldo i banken (PSD2:" in issue for issue in bank_check_past["issues"])
    assert any("Forny samtykket med BankID" in issue for issue in bank_check_past["issues"])

    # Auditor ZIP with PSD2 connected MUST include psd2-bankstatus.csv with SHA-256 in manifest!
    r_zip = client.get(
        f"/api/v1/companies/{cid}/avstemming/dokumentasjon.zip",
        params={"aar": YEAR, "dato": today.isoformat()},
    )
    assert r_zip.status_code == 200, r_zip.text
    with zipfile.ZipFile(io.BytesIO(r_zip.content)) as zf:
        names = set(zf.namelist())
        assert "psd2-bankstatus.csv" in names
        psd2_bytes = zf.read("psd2-bankstatus.csv")
        assert psd2_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
        psd2_csv = psd2_bytes.decode("utf-8-sig")
        assert "Kontonummer;Kontonavn;Valuta;Bokført saldo;Disponibel saldo;" in psd2_csv
        assert f"{ACCOUNT};Driftskonto AS;NOK;25000,00;24500,00;" in psd2_csv
        assert "utlop_snart" in psd2_csv

        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert len(manifest["files"]) == 7
        psd2_entry = next(f for f in manifest["files"] if f["filename"] == "psd2-bankstatus.csv")
        assert psd2_entry["sha256"] == hashlib.sha256(psd2_bytes).hexdigest()
        assert psd2_entry["byte_size"] == len(psd2_bytes)
