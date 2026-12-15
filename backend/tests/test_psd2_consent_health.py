"""Regression tests for PSD2 consent health, never-granted timeouts, and renewal supersession.

Covers both unit-level evaluation in :mod:`myntos.integrations.open_banking` and
end-to-end API consistency across:

- ``GET /api/v1/companies/{id}/betalinger/bankkobling/oversikt`` (dashboard)
- ``GET /api/v1/companies/{id}/betalinger/bankkobling`` (bank integration settings)
- ``GET /api/v1/companies/{id}/avstemming`` (reconciliation centre)
- ``GET /api/v1/klienter`` (multi-client overview)
- ``GET /api/v1/companies/{id}/oppsett`` (company setup checklist)
- ``ztl_sync.sync_once`` outbound ``bank.samtykke_utloper`` webhook suppression
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.deps import get_document_storage
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    OpenBankingProviderCode,
)
from myntos.integrations import open_banking, ztl_sync
from tests.conftest import register, write

YEAR = 2026
ORGNR = "938193045"
ACCOUNT_A = "15203491244"
ACCOUNT_B = "15062033158"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _make_consent(
    *,
    consent_id: int,
    company_id: int = 1,
    provider: str = OpenBankingProviderCode.ZTL.value,
    bic: str | None = "DNBANOKK",
    bank_branch: str | None = None,
    usage: str = "BUSINESS",
    bank_account_id: int | None = None,
    status: str = BankConsentStatus.AKTIV.value,
    provider_status: str | None = "VALID",
    valid_days: int = 180,
    granted_at: datetime | None = None,
    expires_at: datetime | None = None,
    last_synced_at: datetime | None = None,
    created_at: datetime | None = None,
) -> BankConsent:
    now = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
    return BankConsent(
        id=consent_id,
        company_id=company_id,
        provider=provider,
        bic=bic,
        bank_name="DNB" if bic == "DNBANOKK" else bic,
        bank_branch=bank_branch,
        usage=usage,
        bank_account_id=bank_account_id,
        status=status,
        provider_status=provider_status,
        valid_days=valid_days,
        granted_at=granted_at,
        expires_at=expires_at,
        last_synced_at=last_synced_at,
        created_at=created_at or now,
    )


def _make_account(
    *,
    consent_id: int,
    company_id: int = 1,
    bban: str | None = ACCOUNT_A,
    iban: str | None = None,
    company_bank_account_id: int | None = None,
    external_account_id: str = "ext-1",
) -> BankConnectedAccount:
    return BankConnectedAccount(
        company_id=company_id,
        consent_id=consent_id,
        company_bank_account_id=company_bank_account_id,
        provider=OpenBankingProviderCode.ZTL.value,
        external_account_id=external_account_id,
        bban=bban,
        iban=iban,
        currency="NOK",
    )


# ---------------------------------------------------------------------------
# 1. Pure unit tests: evaluate_consent_health & evaluate_company_consents
# ---------------------------------------------------------------------------


def test_abandoned_never_granted_expired_attempt_never_needs_renewal() -> None:
    """An uncompleted BankID attempt timed out by ZTL (EXPIRED) is not a renewal warning."""
    now = datetime(2026, 12, 13, 15, 0, tzinfo=UTC)
    abandoned = _make_consent(
        consent_id=1,
        status=BankConsentStatus.UTLOPT.value,
        provider_status="EXPIRED",
        granted_at=None,
        last_synced_at=None,
        expires_at=now + timedelta(days=179),
        created_at=now - timedelta(hours=11),
    )

    h_now = open_banking.evaluate_consent_health(abandoned, now=now)
    assert h_now.effective_status == BankConsentStatus.UTLOPT.value
    assert h_now.days_until_expiry is None
    assert h_now.needs_renewal_reminder is False
    assert h_now.renewal_message is None

    # Must stay False even after the initial 180-day fallback timestamp elapses (no time bomb).
    h_later = open_banking.evaluate_consent_health(abandoned, now=now + timedelta(days=200))
    assert h_later.effective_status == BankConsentStatus.UTLOPT.value
    assert h_later.days_until_expiry is None
    assert h_later.needs_renewal_reminder is False
    assert h_later.renewal_message is None


def test_pending_venter_consent_never_triggers_renewal_even_after_fallback_expiry() -> None:
    """A ``venter`` consent has no remaining-days count and never asks for renewal."""
    now = datetime(2026, 12, 13, 15, 0, tzinfo=UTC)
    pending = _make_consent(
        consent_id=1,
        status=BankConsentStatus.VENTER.value,
        provider_status="AWAITING_AUTHORIZATION",
        granted_at=None,
        expires_at=now + timedelta(days=180),
    )
    h_pending = open_banking.evaluate_consent_health(pending, now=now)
    assert h_pending.effective_status == BankConsentStatus.VENTER.value
    assert h_pending.days_until_expiry is None
    assert h_pending.needs_renewal_reminder is False

    h_timed_out = open_banking.evaluate_consent_health(pending, now=now + timedelta(days=181))
    assert h_timed_out.effective_status == BankConsentStatus.UTLOPT.value
    assert h_timed_out.days_until_expiry is None
    assert h_timed_out.needs_renewal_reminder is False
    assert h_timed_out.renewal_message is None


def test_granted_consent_expired_early_by_bank_still_warns_with_zero_days() -> None:
    """If the bank expires a previously granted consent early, it must still warn."""
    now = datetime(2026, 12, 13, 15, 0, tzinfo=UTC)
    revoked_early = _make_consent(
        consent_id=10,
        status=BankConsentStatus.UTLOPT.value,
        provider_status="EXPIRED",
        granted_at=now - timedelta(days=30),
        expires_at=now + timedelta(days=150),
    )
    h = open_banking.evaluate_consent_health(revoked_early, now=now)
    assert h.effective_status == BankConsentStatus.UTLOPT.value
    assert h.days_until_expiry == 0
    assert h.needs_renewal_reminder is True
    assert h.renewal_message is not None


def test_renewal_after_expiry_and_proactive_renewal_suppress_stale_warnings() -> None:
    """Renewing the same bank/account clears both expired and expiring-soon warnings."""
    now = datetime(2027, 6, 1, 12, 0, tzinfo=UTC)

    # 1. Expired granted consent superseded by active consent covering the same BBAN (via IBAN).
    c_old_exp = _make_consent(
        consent_id=1,
        status=BankConsentStatus.UTLOPT.value,
        provider_status="EXPIRED",
        granted_at=now - timedelta(days=185),
        expires_at=now - timedelta(days=5),
    )
    c_new_active = _make_consent(
        consent_id=2,
        status=BankConsentStatus.AKTIV.value,
        provider_status="VALID",
        granted_at=now - timedelta(days=1),
        expires_at=now + timedelta(days=179),
    )
    accts = [
        _make_account(consent_id=1, bban=ACCOUNT_A, external_account_id="old-ext"),
        _make_account(
            consent_id=2, bban=None, iban=f"NO93{ACCOUNT_A}", external_account_id="new-ext"
        ),
    ]
    res = dict(
        open_banking.evaluate_company_consents(
            [c_old_exp, c_new_active], connected_accounts=accts, now=now
        )
    )
    assert res[c_old_exp].effective_status == BankConsentStatus.UTLOPT.value
    assert res[c_old_exp].needs_renewal_reminder is False
    assert res[c_old_exp].renewal_message is None
    assert res[c_new_active].effective_status == BankConsentStatus.AKTIV.value
    assert res[c_new_active].needs_renewal_reminder is False

    # 2. Proactive renewal while old consent has 5 days left -> clears immediately.
    c_soon = _make_consent(
        consent_id=3,
        status=BankConsentStatus.AKTIV.value,
        granted_at=now - timedelta(days=175),
        expires_at=now + timedelta(days=5),
    )
    c_renewed = _make_consent(
        consent_id=4,
        status=BankConsentStatus.AKTIV.value,
        granted_at=now,
        expires_at=now + timedelta(days=180),
    )
    accts_proactive = [
        _make_account(consent_id=3, bban=ACCOUNT_A, external_account_id="soon-ext"),
        _make_account(consent_id=4, bban=ACCOUNT_A, external_account_id="renewed-ext"),
    ]
    res2 = dict(
        open_banking.evaluate_company_consents(
            [c_soon, c_renewed], connected_accounts=accts_proactive, now=now
        )
    )
    assert res2[c_soon].effective_status == BankConsentStatus.UTLOP_SNART.value
    assert res2[c_soon].needs_renewal_reminder is False
    assert res2[c_soon].renewal_message is None
    assert res2[c_renewed].effective_status == BankConsentStatus.AKTIV.value
    assert res2[c_renewed].needs_renewal_reminder is False


def test_supersession_never_hides_warnings_for_mismatched_scope_or_uncovered_account() -> None:
    """Every scope mismatch or uncovered account must keep its renewal reminder."""
    now = datetime(2027, 6, 1, 12, 0, tzinfo=UTC)
    active_dnb = _make_consent(
        consent_id=100,
        bic="DNBANOKK",
        bank_branch=None,
        usage="BUSINESS",
        status=BankConsentStatus.AKTIV.value,
        granted_at=now - timedelta(days=1),
        expires_at=now + timedelta(days=179),
    )

    # Different bank (BIC)
    exp_other_bank = _make_consent(
        consent_id=101,
        bic="SPTRNO22",
        status=BankConsentStatus.UTLOPT.value,
        granted_at=now - timedelta(days=185),
        expires_at=now - timedelta(days=5),
    )
    # Same BIC, different usage (PRIVATE vs BUSINESS)
    exp_private = _make_consent(
        consent_id=102,
        bic="DNBANOKK",
        usage="PRIVATE",
        status=BankConsentStatus.UTLOPT.value,
        granted_at=now - timedelta(days=185),
        expires_at=now - timedelta(days=5),
    )
    # Same BIC, different bank_branch (Danske Bank EBANKING vs DISTRICT)
    active_danske_eb = _make_consent(
        consent_id=103,
        bic="DABANO22",
        bank_branch="EBANKING",
        status=BankConsentStatus.AKTIV.value,
        granted_at=now - timedelta(days=1),
        expires_at=now + timedelta(days=179),
    )
    exp_danske_dist = _make_consent(
        consent_id=104,
        bic="DABANO22",
        bank_branch="DISTRICT",
        status=BankConsentStatus.UTLOPT.value,
        granted_at=now - timedelta(days=185),
        expires_at=now - timedelta(days=5),
    )
    # Same BIC/branch/usage, but old consent covered Account A + B and new active only covers A
    exp_two_accts = _make_consent(
        consent_id=105,
        bic="DNBANOKK",
        usage="BUSINESS",
        status=BankConsentStatus.UTLOPT.value,
        granted_at=now - timedelta(days=185),
        expires_at=now - timedelta(days=5),
    )
    # Same BIC/branch/usage, narrower bank_account_id replacement cannot hide bank-wide consent
    active_narrow = _make_consent(
        consent_id=106,
        bic="NDEANOKK",
        bank_account_id=7,
        status=BankConsentStatus.AKTIV.value,
        granted_at=now - timedelta(days=1),
        expires_at=now + timedelta(days=179),
    )
    exp_wide = _make_consent(
        consent_id=107,
        bic="NDEANOKK",
        bank_account_id=None,
        status=BankConsentStatus.UTLOPT.value,
        granted_at=now - timedelta(days=185),
        expires_at=now - timedelta(days=5),
    )
    # Different company_id must never suppress (company isolation defense-in-depth)
    exp_other_company = _make_consent(
        consent_id=108,
        company_id=2,
        bic="DNBANOKK",
        usage="BUSINESS",
        status=BankConsentStatus.UTLOPT.value,
        granted_at=now - timedelta(days=185),
        expires_at=now - timedelta(days=5),
    )

    accts = [
        _make_account(consent_id=100, bban=ACCOUNT_A, external_account_id="dnb-a-new"),
        _make_account(consent_id=105, bban=ACCOUNT_A, external_account_id="dnb-a-old"),
        _make_account(consent_id=105, bban=ACCOUNT_B, external_account_id="dnb-b-old"),
    ]
    all_consents = [
        active_dnb,
        exp_other_bank,
        exp_private,
        active_danske_eb,
        exp_danske_dist,
        exp_two_accts,
        active_narrow,
        exp_wide,
        exp_other_company,
    ]
    res = dict(
        open_banking.evaluate_company_consents(all_consents, connected_accounts=accts, now=now)
    )
    for must_warn in (
        exp_other_bank,
        exp_private,
        exp_danske_dist,
        exp_two_accts,
        exp_wide,
        exp_other_company,
    ):
        assert res[must_warn].needs_renewal_reminder is True, f"consent {must_warn.id} should warn"


def test_multi_year_expired_chain_collapses_to_single_latest_warning() -> None:
    """Multiple historical expired consents for the same bank emit only one reminder."""
    now = datetime(2027, 12, 20, 12, 0, tzinfo=UTC)
    c1 = _make_consent(
        consent_id=1,
        status=BankConsentStatus.UTLOPT.value,
        granted_at=now - timedelta(days=540),
        expires_at=now - timedelta(days=360),
        created_at=now - timedelta(days=540),
    )
    c2 = _make_consent(
        consent_id=2,
        status=BankConsentStatus.UTLOPT.value,
        granted_at=now - timedelta(days=360),
        expires_at=now - timedelta(days=180),
        created_at=now - timedelta(days=360),
    )
    c3 = _make_consent(
        consent_id=3,
        status=BankConsentStatus.UTLOPT.value,
        granted_at=now - timedelta(days=180),
        expires_at=now - timedelta(days=2),
        created_at=now - timedelta(days=180),
    )
    accts = [
        _make_account(consent_id=1, bban=ACCOUNT_A, external_account_id="e1"),
        _make_account(consent_id=2, bban=ACCOUNT_A, external_account_id="e2"),
        _make_account(consent_id=3, bban=ACCOUNT_A, external_account_id="e3"),
    ]
    res = dict(
        open_banking.evaluate_company_consents([c1, c2, c3], connected_accounts=accts, now=now)
    )
    assert res[c1].needs_renewal_reminder is False
    assert res[c2].needs_renewal_reminder is False
    assert res[c3].needs_renewal_reminder is True


# ---------------------------------------------------------------------------
# 2. End-to-end API regression tests across every surface
# ---------------------------------------------------------------------------


def _setup_company_with_bank(
    client: TestClient, *, email: str, name: str, orgnr: str
) -> tuple[int, int]:
    session = register(client, email, full_name="Eier Test")
    org_id: int = session["memberships"][0]["organization_id"]
    co_resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "organisation_form": "AS",
            "vat_registered": True,
            "first_financial_year": YEAR,
            "bank_account": ACCOUNT_A,
        },
    )
    assert co_resp.status_code == 201, co_resp.text
    body = co_resp.json()
    cid: int = body["id"]
    ba_id: int = body["bank_accounts"][0]["id"]
    return cid, ba_id


def test_abandoned_bankid_attempt_does_not_trigger_expiry_warning_anywhere(
    client: TestClient,
) -> None:
    """Reproduces the real production scenario: abandoned EXPIRED attempt + active 180d consent."""
    cid, ba_id = _setup_company_with_bank(
        client, email="abandoned-consent@example.no", name="Lindeman Test AS", orgnr=ORGNR
    )
    now = utc_now()

    async def _seed() -> tuple[int, int]:
        async with _sessions(client)() as db:
            db.add(
                BankOnboarding(
                    company_id=cid,
                    provider=OpenBankingProviderCode.ZTL.value,
                    ais_only=True,
                    country_code="NO",
                    organization_number=ORGNR,
                    external_onboarding_id="onb-ais-1",
                    status="Accepted",
                    signers_json=[],
                )
            )
            # Consent #1: abandoned 19 seconds before #2, timed out by ZTL as EXPIRED.
            c_abandoned = BankConsent(
                company_id=cid,
                provider=OpenBankingProviderCode.ZTL.value,
                external_consent_id="ztl-abandoned-1",
                bic="DNBANOKK",
                bank_name="DNB",
                usage="BUSINESS",
                status=BankConsentStatus.UTLOPT.value,
                provider_status="EXPIRED",
                valid_days=180,
                granted_at=None,
                expires_at=now + timedelta(days=179),
                created_at=now - timedelta(hours=12, seconds=19),
            )
            # Consent #2: granted 19 seconds later, active with 1 connected account.
            c_active = BankConsent(
                company_id=cid,
                provider=OpenBankingProviderCode.ZTL.value,
                external_consent_id="ztl-active-2",
                bic="DNBANOKK",
                bank_name="DNB",
                usage="BUSINESS",
                status=BankConsentStatus.AKTIV.value,
                provider_status="VALID",
                valid_days=180,
                granted_at=now - timedelta(hours=12),
                expires_at=now + timedelta(days=179),
                created_at=now - timedelta(hours=12),
            )
            db.add_all([c_abandoned, c_active])
            await db.flush()
            db.add(
                BankConnectedAccount(
                    company_id=cid,
                    consent_id=c_active.id,
                    company_bank_account_id=ba_id,
                    provider=OpenBankingProviderCode.ZTL.value,
                    external_account_id="ztl-acct-dnb-1",
                    name="BEDRIFTSKTO DIGITAL",
                    bic="DNBANOKK",
                    bban=ACCOUNT_A,
                    currency="NOK",
                    booked_balance=Decimal("101458.67"),
                    available_balance=Decimal("101407.41"),
                    balance_currency="NOK",
                    last_synced_at=now,
                )
            )
            await db.commit()
            return c_abandoned.id, c_active.id

    abandoned_id, active_id = asyncio.run(_seed())

    # 1. Dashboard overview: zero expiring consents!
    ov = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/oversikt")
    assert ov.status_code == 200, ov.text
    ov_data = ov.json()
    assert ov_data["active_consents_count"] == 1
    assert ov_data["expiring_consents"] == []

    # 2. Settings status: abandoned consent has no bogus "179 dager igjen" or renewal flag.
    st = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling")
    assert st.status_code == 200, st.text
    by_id = {c["id"]: c for c in st.json()["consents"]}
    assert by_id[abandoned_id]["effective_status"] == "utlopt"
    assert by_id[abandoned_id]["days_until_expiry"] is None
    assert by_id[abandoned_id]["needs_renewal_reminder"] is False
    assert by_id[abandoned_id]["renewal_message"] is None
    assert by_id[active_id]["effective_status"] == "aktiv"
    assert by_id[active_id]["needs_renewal_reminder"] is False

    # 3. Reconciliation centre (/avstemming/): zero expiring consents and no renewal issue.
    avst = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"aar": YEAR, "dato": date(YEAR, 12, 13).isoformat()},
    )
    assert avst.status_code == 200, avst.text
    avst_data = avst.json()
    assert avst_data["bank"]["psd2_expiring_consents"] == 0
    bank_check = next(c for c in avst_data["checks"] if c["code"] == "bank")
    assert not any("Forny samtykket med BankID" in issue for issue in bank_check["issues"])

    # 4. Multi-client overview (/klienter/): healthy "aktiv", never poisoned by abandoned attempt.
    kl = client.get("/api/v1/klienter")
    assert kl.status_code == 200, kl.text
    row = next(r for r in kl.json()["clients"] if r["company_id"] == cid)
    assert row["psd2_consent_status"] == "aktiv"
    assert row["psd2_connected_accounts"] == 1


def test_proactive_renewal_clears_warnings_across_dashboard_avstemming_and_klienter(
    client: TestClient,
) -> None:
    """Renewing before expiry clears expiring_consents, avstemming, and klienter immediately."""
    cid, ba_id = _setup_company_with_bank(
        client, email="proactive-renew@example.no", name="Fornyet Bank AS", orgnr="987654325"
    )
    now = utc_now()
    old_expiry = now + timedelta(days=4)
    new_expiry = now + timedelta(days=179)

    async def _seed() -> tuple[int, int]:
        async with _sessions(client)() as db:
            c_old = BankConsent(
                company_id=cid,
                provider=OpenBankingProviderCode.ZTL.value,
                external_consent_id="ztl-old-soon",
                bic="DNBANOKK",
                bank_name="DNB",
                usage="BUSINESS",
                status=BankConsentStatus.UTLOP_SNART.value,
                provider_status="VALID",
                valid_days=180,
                granted_at=now - timedelta(days=176),
                expires_at=old_expiry,
            )
            c_new = BankConsent(
                company_id=cid,
                provider=OpenBankingProviderCode.ZTL.value,
                external_consent_id="ztl-new-active",
                bic="DNBANOKK",
                bank_name="DNB",
                usage="BUSINESS",
                status=BankConsentStatus.AKTIV.value,
                provider_status="VALID",
                valid_days=180,
                granted_at=now,
                expires_at=new_expiry,
            )
            db.add_all([c_old, c_new])
            await db.flush()
            db.add_all(
                [
                    BankConnectedAccount(
                        company_id=cid,
                        consent_id=c_old.id,
                        company_bank_account_id=ba_id,
                        provider=OpenBankingProviderCode.ZTL.value,
                        external_account_id="ext-old-1",
                        bic="DNBANOKK",
                        bban=ACCOUNT_A,
                        currency="NOK",
                    ),
                    BankConnectedAccount(
                        company_id=cid,
                        consent_id=c_new.id,
                        company_bank_account_id=ba_id,
                        provider=OpenBankingProviderCode.ZTL.value,
                        external_account_id="ext-new-1",
                        bic="DNBANOKK",
                        bban=ACCOUNT_A,
                        currency="NOK",
                    ),
                ]
            )
            await db.commit()
            return c_old.id, c_new.id

    old_id, _new_id = asyncio.run(_seed())

    ov = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/oversikt")
    assert ov.status_code == 200, ov.text
    assert ov.json()["expiring_consents"] == []

    st = client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling")
    assert st.status_code == 200, st.text
    by_id = {c["id"]: c for c in st.json()["consents"]}
    assert by_id[old_id]["effective_status"] == "utlop_snart"
    assert by_id[old_id]["needs_renewal_reminder"] is False
    assert by_id[old_id]["renewal_message"] is None

    avst = client.get(
        f"/api/v1/companies/{cid}/avstemming",
        params={"aar": YEAR, "dato": date(YEAR, 12, 13).isoformat()},
    )
    assert avst.status_code == 200, avst.text
    assert avst.json()["bank"]["psd2_expiring_consents"] == 0

    kl = client.get("/api/v1/klienter")
    assert kl.status_code == 200, kl.text
    row = next(r for r in kl.json()["clients"] if r["company_id"] == cid)
    assert row["psd2_consent_status"] == "aktiv"
    assert (
        abs(datetime.fromisoformat(row["psd2_consent_expires_at"]) - new_expiry).total_seconds() < 2
    )


def test_sweep_abandoned_venter_timeout_does_not_emit_samtykke_utloper_webhook(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When ZTL expires an uncompleted ``venter`` attempt, sweep updates DB without alerting."""
    monkeypatch.setenv("ZTL_ENVIRONMENT", "sandbox")
    monkeypatch.setenv("ZTL_TEST_PARTNER_ID", "partner-test")
    monkeypatch.setenv("ZTL_TEST_CLIENT_ID", "client-test")
    monkeypatch.setenv("ZTL_TEST_SECRET", "secret-test")
    monkeypatch.setenv("ZTL_TEST_SECRET_KEY_ID", "key-test")
    monkeypatch.setenv("WEBHOOK_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()

    cid, _ = _setup_company_with_bank(
        client, email="sweep-abandoned@example.no", name="Sweep Abandoned AS", orgnr="987654325"
    )
    wh_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "Bankvarsel",
            "url": "https://hooks.example.no/myntos",
            "events": ["bank.samtykke_utloper"],
        },
    )
    assert wh_resp.status_code == 201, wh_resp.text
    now = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)

    async def _seed() -> int:
        async with _sessions(client)() as db:
            pending = BankConsent(
                company_id=cid,
                provider=OpenBankingProviderCode.ZTL.value,
                external_consent_id="ztl-venter-timeout",
                bic="DNBANOKK",
                bank_name="DNB",
                usage="BUSINESS",
                status=BankConsentStatus.VENTER.value,
                provider_status="AWAITING_AUTHORIZATION",
                valid_days=180,
                granted_at=None,
                expires_at=now + timedelta(days=180),
                created_at=now - timedelta(hours=1),
            )
            db.add(pending)
            await db.commit()
            return pending.id

    pending_id = asyncio.run(_seed())

    class _ExpiredConsentClient:
        async def get_consent(self, *, consent_id: str, psu: Any = None) -> Any:
            from myntos.integrations.ztl import ZtlConsentResponse

            return ZtlConsentResponse(
                consent_id=consent_id,
                status="EXPIRED",
                sca=None,
                valid_until=None,
                ztl_request_id="req-expired-1",
            )

    captured: list[httpx.Request] = []

    def _webhook_handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"ok": True})

    app: Any = client.app
    storage = app.dependency_overrides[get_document_storage]()
    sessions = _sessions(client)

    report = asyncio.run(
        ztl_sync.sync_once(
            sessions,
            storage,
            client=_ExpiredConsentClient(),  # type: ignore[arg-type]
            sync_ais=False,
            now=now,
            deliver_webhooks=True,
            webhook_transport=httpx.MockTransport(_webhook_handler),
        )
    )
    assert report.errors == 0
    assert report.consents_updated == 1
    assert captured == []

    async def _check_db() -> None:
        async with sessions() as db:
            row = await db.scalar(select(BankConsent).where(BankConsent.id == pending_id))
            assert row is not None
            assert row.status == BankConsentStatus.UTLOPT.value
            assert row.provider_status == "EXPIRED"
            assert row.granted_at is None

    asyncio.run(_check_db())

    # Lone abandoned attempt must not surface as an expired bank connection anywhere.
    assert (
        client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling/oversikt").json()[
            "expiring_consents"
        ]
        == []
    )
    kl_row = next(
        r for r in client.get("/api/v1/klienter").json()["clients"] if r["company_id"] == cid
    )
    assert kl_row["psd2_consent_status"] is None

    get_settings.cache_clear()


def test_setup_checklist_ignores_abandoned_expired_attempt_and_superseded_soon_consent() -> None:
    """Setup checklist step uses the same never-granted and supersession rules."""
    from myntos.domain.ledger.setup import _evaluate_bank_integration_step

    now = datetime(2026, 12, 13, 15, 0, tzinfo=UTC)
    onboarding_ok = BankOnboarding(
        company_id=1,
        provider=OpenBankingProviderCode.ZTL.value,
        country_code="NO",
        organization_number=ORGNR,
        external_onboarding_id="onb-1",
        status="Accepted",
        signers_json=[],
    )
    abandoned = _make_consent(
        consent_id=1,
        status=BankConsentStatus.UTLOPT.value,
        provider_status="EXPIRED",
        granted_at=None,
        expires_at=now + timedelta(days=179),
    )

    # Lone abandoned attempt with accepted onboarding -> asks to create first consent, not renew.
    step_lone = _evaluate_bank_integration_step(
        consents=[abandoned],
        latest_onboarding=onboarding_ok,
        paid_plan_label="KI Pro",
        can_complete=True,
        now=now,
    )
    assert step_lone.completed is False
    assert step_lone.action_label != "Forny bankintegrasjon"
    assert "utløpt" not in (step_lone.status_note or "").lower()

    # Proactive renewal (utlop_snart + newer aktiv same bank) -> ferdig with no expiry note.
    c_soon = _make_consent(
        consent_id=2,
        status=BankConsentStatus.UTLOP_SNART.value,
        granted_at=now - timedelta(days=175),
        expires_at=now + timedelta(days=5),
    )
    c_renewed = _make_consent(
        consent_id=3,
        status=BankConsentStatus.AKTIV.value,
        granted_at=now,
        expires_at=now + timedelta(days=180),
    )
    step_renewed = _evaluate_bank_integration_step(
        consents=[c_soon, c_renewed],
        latest_onboarding=onboarding_ok,
        paid_plan_label="KI Pro",
        can_complete=True,
        now=now,
    )
    assert step_renewed.completed is True
    assert step_renewed.status == "ferdig"
    assert step_renewed.status_note is None


def test_multiple_active_consents_collectively_cover_expired_multi_account_consent() -> None:
    """An expired consent with accounts A+B is superseded when active consents cover A and B."""
    now = datetime(2027, 6, 1, 12, 0, tzinfo=UTC)
    c_old = _make_consent(
        consent_id=1,
        status=BankConsentStatus.UTLOPT.value,
        granted_at=now - timedelta(days=185),
        expires_at=now - timedelta(days=5),
    )
    c_a = _make_consent(
        consent_id=2,
        status=BankConsentStatus.AKTIV.value,
        granted_at=now - timedelta(days=1),
        expires_at=now + timedelta(days=179),
    )
    c_b = _make_consent(
        consent_id=3,
        status=BankConsentStatus.AKTIV.value,
        granted_at=now - timedelta(days=1),
        expires_at=now + timedelta(days=179),
    )
    accts = [
        _make_account(consent_id=1, bban=ACCOUNT_A, external_account_id="old-a"),
        _make_account(consent_id=1, bban=ACCOUNT_B, external_account_id="old-b"),
        _make_account(consent_id=2, bban=ACCOUNT_A, external_account_id="new-a"),
        _make_account(consent_id=3, bban=ACCOUNT_B, external_account_id="new-b"),
    ]
    res = dict(
        open_banking.evaluate_company_consents([c_old, c_a, c_b], connected_accounts=accts, now=now)
    )
    assert res[c_old].needs_renewal_reminder is False
    assert res[c_a].needs_renewal_reminder is False
    assert res[c_b].needs_renewal_reminder is False
