"""Guided company setup checklist (``GET /api/v1/companies/{company_id}/oppsett``)
and ``CompanyResponse.setup_pending_steps`` for the company-menu setup badge.

Covers:
1. Core steps (``bankkonto``, ``adresse``) flip from ``mangler`` to ``ferdig`` as
   soon as the user adds a bank account and address, updating both ``/oppsett``
   and ``GET /companies`` ``setup_pending_steps``.
2. Optional integration steps (``bekreft_selskap``, ``efaktura``,
   ``altinn_systembruker``) only appear when the deployment enables them and
   reflect pending vs. approved states accurately.
3. Live PSD2 ``bankintegrasjon`` only appears when Open Banking is configured
   AND ``ext.open_banking_plan_policy`` grants live access (active paid tier),
   staying hidden on free tiers/trials and tracking onboarding, pending consent,
   active consent, and expired consent states.
4. Permission & tenancy hygiene: ``setup_pending_steps`` is empty for roles
   without ``organization:manage`` (``member``, ``viewer``, ``ansatt``);
   ``ansatt`` receives 403 on ``/oppsett``; synthetic ``999xxxxxx`` sandboxes
   and private individuals without orgnr only see applicable steps; external AI
   agent keys without ``psd2_read_allowed`` never see ``bankintegrasjon``.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos import ext
from myntos.api.v1 import companies as companies_api
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.bank.payment_models import (
    BankConsent,
    BankConsentStatus,
    BankOnboarding,
    OpenBankingProviderCode,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.setup import SetupDeploymentCapabilities
from myntos.domain.peppol.models import PeppolRegistration
from tests.conftest import agent_header, join_company, register, write
from tests.test_bank_api import ACCOUNT, YEAR

ORGNR = "910000004"
SANDBOX_ORGNR = "999000002"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _create_company(
    client: TestClient,
    *,
    email: str = "oppsett@example.no",
    orgnr: str | None = ORGNR,
    is_private: bool = False,
    name: str = "Oppsett Test AS",
    address_line: str | None = None,
    postal_code: str | None = None,
    city: str | None = None,
    bank_account: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    session = register(client, email)
    payload: dict[str, Any] = {
        "organization_id": session["memberships"][0]["organization_id"],
        "name": name,
        "first_financial_year": YEAR,
        "is_private": is_private,
    }
    if orgnr is not None:
        payload["orgnr"] = orgnr
    if address_line is not None:
        payload["address_line"] = address_line
    if postal_code is not None:
        payload["postal_code"] = postal_code
    if city is not None:
        payload["city"] = city
    if bank_account is not None:
        payload["bank_account"] = bank_account
    resp = write(client, "POST", "/api/v1/companies", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json(), session


def test_core_setup_steps_clear_as_bank_account_and_address_are_added(client: TestClient) -> None:
    company, _ = _create_company(client, email="core-setup@example.no")
    cid = company["id"]

    # Unconfigured test deployment: bankkonto, adresse, and firmalogo apply to businesses.
    assert company["setup_pending_steps"] == ["bankkonto", "adresse", "firmalogo"]

    res = client.get(f"/api/v1/companies/{cid}/oppsett")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["company_id"] == cid
    assert body["remaining_count"] == 3
    assert body["actionable_remaining_count"] == 3
    assert body["all_done"] is False
    assert [step["code"] for step in body["steps"]] == ["bankkonto", "adresse", "firmalogo"]
    logo_step = next(step for step in body["steps"] if step["code"] == "firmalogo")
    assert logo_step["href"] == "/organisasjon/#selskap-logo"
    assert logo_step["completed"] is False

    # Add bank account -> bankkonto clears immediately on the returned CompanyResponse.
    add_ba = write(
        client, "POST", f"/api/v1/companies/{cid}/bankkontoer", json={"account": ACCOUNT}
    )
    assert add_ba.status_code == 201, add_ba.text
    assert add_ba.json()["setup_pending_steps"] == ["adresse", "firmalogo"]

    # Add full address -> only firmalogo remains.
    patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}",
        json={
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
        },
    )
    assert patch.status_code == 200, patch.text
    assert patch.json()["setup_pending_steps"] == ["firmalogo"]

    # Add company logo -> everything is done and setup_pending_steps becomes empty.
    async def _set_logo() -> None:
        async with _sessions(client)() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            comp.logo_storage_key = f"companies/{cid}/logo.jpg"
            await db.commit()

    asyncio.run(_set_logo())

    listed = client.get("/api/v1/companies")
    assert listed.status_code == 200
    assert listed.json()[0]["setup_pending_steps"] == []

    final = client.get(f"/api/v1/companies/{cid}/oppsett").json()
    assert final["all_done"] is True
    assert final["remaining_count"] == 0
    assert final["completed_count"] == 3
    assert next(s for s in final["steps"] if s["code"] == "firmalogo")["completed"] is True


def test_paid_tier_unlocks_bankintegrasjon_and_tracks_ztl_lifecycle(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company, _ = _create_company(
        client,
        email="paid-bank@example.no",
        address_line="Fjordgata 10",
        postal_code="7010",
        city="Trondheim",
        bank_account=ACCOUNT,
    )
    cid = company["id"]

    async def _set_logo() -> None:
        async with _sessions(client)() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            comp.logo_storage_key = f"companies/{cid}/logo.jpg"
            await db.commit()

    asyncio.run(_set_logo())

    monkeypatch.setattr(
        companies_api,
        "_setup_capabilities",
        lambda: SetupDeploymentCapabilities(
            idporten_available=False,
            peppol_available=False,
            systemuser_available=False,
            open_banking_available=True,
        ),
    )

    # 1. Free tier: plugin denies live PSD2 -> bankintegrasjon appears locked
    #    (krever_plan, linking to /planer/) and NEVER counts toward setup_pending_steps.
    async def _free_policy(
        db: AsyncSession, company_id: int, *, now: datetime
    ) -> ext.OpenBankingPlanPolicy:
        del db, company_id, now
        return ext.OpenBankingPlanPolicy(
            allowed=False,
            plan_code="free",
            plan_label="Gratis",
            reason="Krever betalt plan",
        )

    monkeypatch.setattr(ext, "open_banking_plan_policy", _free_policy)
    free_list = client.get("/api/v1/companies").json()
    assert free_list[0]["setup_pending_steps"] == []
    free_setup = client.get(f"/api/v1/companies/{cid}/oppsett").json()
    assert free_setup["paid_plan_active"] is False
    assert free_setup["bank_integration_available"] is False
    assert free_setup["total_count"] == 3
    assert free_setup["completed_count"] == 3
    assert free_setup["remaining_count"] == 0
    assert free_setup["all_done"] is True
    assert [s["code"] for s in free_setup["steps"]] == [
        "bankkonto",
        "adresse",
        "firmalogo",
        "bankintegrasjon",
    ]
    locked_bank = next(s for s in free_setup["steps"] if s["code"] == "bankintegrasjon")
    assert locked_bank["status"] == "krever_plan"
    assert locked_bank["completed"] is False
    assert locked_bank["can_complete"] is False
    assert locked_bank["href"] == "/planer/"
    assert locked_bank["action_label"] == "Se planer"
    assert locked_bank["info_href"] == "/betalte-tillegg/#bankintegrasjon"
    assert locked_bank["info_label"] == "Les mer her"
    assert locked_bank["status_note"] is None

    # 2. Active paid tier: bankintegrasjon appears in both /companies and /oppsett!
    async def _paid_policy(
        db: AsyncSession, company_id: int, *, now: datetime
    ) -> ext.OpenBankingPlanPolicy:
        del db, company_id, now
        return ext.OpenBankingPlanPolicy(
            allowed=True,
            plan_code="start",
            plan_label="KI Start",
            reason=None,
        )

    monkeypatch.setattr(ext, "open_banking_plan_policy", _paid_policy)
    paid_list = client.get("/api/v1/companies").json()
    assert paid_list[0]["setup_pending_steps"] == ["bankintegrasjon"]

    paid_setup = client.get(f"/api/v1/companies/{cid}/oppsett").json()
    assert paid_setup["paid_plan_active"] is True
    assert paid_setup["paid_plan_label"] == "KI Start"
    assert paid_setup["bank_integration_available"] is True
    bank_step = next(s for s in paid_setup["steps"] if s["code"] == "bankintegrasjon")
    assert bank_step["title"] == "Bankintegrasjon"
    assert bank_step["status"] == "mangler"
    assert bank_step["completed"] is False
    assert bank_step["href"] == "/organisasjon/#bankintegrasjon"
    assert "KI Start" in bank_step["description"]

    # 3. ZTL onboarding started -> status becomes pagaar with helpful note.
    async def _seed_onboarding(status_val: str) -> None:
        async with _sessions(client)() as db:
            db.add(
                BankOnboarding(
                    company_id=cid,
                    provider=OpenBankingProviderCode.ZTL.value,
                    country_code="NO",
                    organization_number=ORGNR,
                    external_onboarding_id=f"onb-{status_val}-{cid}",
                    status=status_val,
                )
            )
            await db.commit()

    asyncio.run(_seed_onboarding("AwaitingCustomerAction"))
    step_in_prog = next(
        s
        for s in client.get(f"/api/v1/companies/{cid}/oppsett").json()["steps"]
        if s["code"] == "bankintegrasjon"
    )
    assert step_in_prog["status"] == "pagaar"
    assert step_in_prog["completed"] is False
    assert "påbegynt" in (step_in_prog["status_note"] or "")

    # 4. Onboarding accepted, still needs BankID consent -> still pagaar.
    asyncio.run(_seed_onboarding("Accepted"))
    step_accepted = next(
        s
        for s in client.get(f"/api/v1/companies/{cid}/oppsett").json()["steps"]
        if s["code"] == "bankintegrasjon"
    )
    assert step_accepted["status"] == "pagaar"
    assert "banksamtykke" in (step_accepted["status_note"] or "").lower()

    # 5. Active BankID consent -> bankintegrasjon becomes ferdig and red badge clears!
    async def _seed_consent(status_val: str, expires_delta: timedelta) -> None:
        async with _sessions(client)() as db:
            db.add(
                BankConsent(
                    company_id=cid,
                    provider=OpenBankingProviderCode.ZTL.value,
                    external_consent_id=f"consent-{status_val}-{expires_delta.days}",
                    bic="DNBANOKK",
                    bank_name="DNB",
                    status=status_val,
                    valid_days=180,
                    expires_at=utc_now() + expires_delta,
                )
            )
            await db.commit()

    asyncio.run(_seed_consent(BankConsentStatus.AKTIV.value, timedelta(days=120)))
    assert client.get("/api/v1/companies").json()[0]["setup_pending_steps"] == []
    done_setup = client.get(f"/api/v1/companies/{cid}/oppsett").json()
    assert done_setup["all_done"] is True
    bank_done = next(s for s in done_setup["steps"] if s["code"] == "bankintegrasjon")
    assert bank_done["status"] == "ferdig"
    assert bank_done["completed"] is True


def test_optional_integrations_peppol_and_altinn_systembruker(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company, _ = _create_company(
        client,
        email="integrations-setup@example.no",
        address_line="Kongens gate 5",
        postal_code="7011",
        city="Trondheim",
        bank_account=ACCOUNT,
    )
    cid = company["id"]

    monkeypatch.setattr(
        companies_api,
        "_setup_capabilities",
        lambda: SetupDeploymentCapabilities(
            idporten_available=True,
            peppol_available=True,
            systemuser_available=True,
            open_banking_available=False,
        ),
    )

    before = client.get(f"/api/v1/companies/{cid}/oppsett").json()
    assert [s["code"] for s in before["steps"]] == [
        "bankkonto",
        "adresse",
        "firmalogo",
        "bekreft_selskap",
        "efaktura",
        "altinn_systembruker",
    ]
    assert client.get("/api/v1/companies").json()[0]["setup_pending_steps"] == [
        "firmalogo",
        "bekreft_selskap",
        "efaktura",
        "altinn_systembruker",
    ]

    async def _mark_peppol_and_pending_altinn() -> None:
        async with _sessions(client)() as db:
            db.add(
                PeppolRegistration(
                    company_id=cid,
                    remote_company_id="12345",
                    orgnr=ORGNR,
                    verified_at=utc_now(),
                    receiving_enabled=False,
                )
            )
            db.add(
                CompanySystemUser(
                    company_id=cid,
                    system_id="938193045_myntos",
                    external_ref=f"myntos-{cid}-pending",
                    altinn_request_id=f"req-pending-{cid}",
                    status="new",
                    resources=[],
                    access_packages=[],
                )
            )
            await db.commit()

    asyncio.run(_mark_peppol_and_pending_altinn())
    mid = client.get(f"/api/v1/companies/{cid}/oppsett").json()
    by_code = {s["code"]: s for s in mid["steps"]}
    assert by_code["efaktura"]["completed"] is True
    assert by_code["altinn_systembruker"]["status"] == "pagaar"
    assert by_code["altinn_systembruker"]["completed"] is False


def test_roles_sandbox_private_and_agent_psd2_gate(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company, _ = _create_company(client, email="owner-roles@example.no")
    cid = company["id"]

    # Member without organization:manage gets empty setup_pending_steps & can_complete=False.
    join_company(client, cid, email="member-roles@example.no", role="member")
    member_companies = client.get("/api/v1/companies").json()
    assert member_companies[0]["setup_pending_steps"] == []
    member_setup = client.get(f"/api/v1/companies/{cid}/oppsett").json()
    assert member_setup["actionable_remaining_count"] == 0
    assert all(step["can_complete"] is False for step in member_setup["steps"])

    # Employee (ansatt) gets 403 on /oppsett and [] on /companies.
    emp_company, _ = _create_company(client, email="owner-emp-roles@example.no", orgnr="910000020")
    join_company(client, emp_company["id"], email="ansatt-roles@example.no", role="ansatt")
    assert client.get("/api/v1/companies").json()[0]["setup_pending_steps"] == []
    assert client.get(f"/api/v1/companies/{emp_company['id']}/oppsett").status_code == 403

    # Synthetic 999xxxxxx sandbox returns zero setup steps even when integrations are on.
    monkeypatch.setattr(
        companies_api,
        "_setup_capabilities",
        lambda: SetupDeploymentCapabilities(
            idporten_available=True,
            peppol_available=True,
            systemuser_available=True,
            open_banking_available=True,
        ),
    )
    sandbox_company, _ = _create_company(
        client,
        email="sandbox-setup@example.no",
        orgnr=SANDBOX_ORGNR,
        name="Sandkasse Test AS",
    )
    assert sandbox_company["setup_pending_steps"] == []
    assert client.get(f"/api/v1/companies/{sandbox_company['id']}/oppsett").json()["steps"] == []

    # Private individual without orgnr only gets bankkonto + adresse, never Altinn/Peppol/PSD2.
    private_company, _ = _create_company(
        client,
        email="privat-setup@example.no",
        orgnr=None,
        is_private=True,
        name="Kari Nordmann",
        address_line="Bakkeveien 3",
    )
    priv_setup = client.get(f"/api/v1/companies/{private_company['id']}/oppsett").json()
    assert [s["code"] for s in priv_setup["steps"]] == ["bankkonto", "adresse"]

    # External AI agent key without psd2_read_allowed must not receive bankintegrasjon.
    agent_company, _ = _create_company(
        client,
        email="agent-psd2-setup@example.no",
        orgnr="910000012",
        address_line="Gate 1",
        postal_code="0155",
        city="Oslo",
        bank_account=ACCOUNT,
    )
    acid = agent_company["id"]
    agent_res = client.get(
        f"/api/v1/companies/{acid}/oppsett",
        headers=agent_header(client, acid),
    )
    assert agent_res.status_code == 200, agent_res.text
    assert agent_res.json()["bank_integration_available"] is False
    assert all(step["code"] != "bankintegrasjon" for step in agent_res.json()["steps"])


def test_advanced_setup_recurring_invoices_independent_of_basic_checklist(
    client: TestClient,
) -> None:
    company, _ = _create_company(
        client,
        email="advanced-oppsett@example.no",
        orgnr="910000039",
        address_line="Storgata 5",
        postal_code="0155",
        city="Oslo",
        bank_account=ACCOUNT,
    )
    cid = company["id"]

    async def _set_logo() -> None:
        async with _sessions(client)() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            comp.logo_storage_key = f"companies/{cid}/logo.jpg"
            await db.commit()

    asyncio.run(_set_logo())

    # Basic setup is 100% done, while advanced_steps shows faste_fakturaer as incomplete.
    before = client.get(f"/api/v1/companies/{cid}/oppsett").json()
    assert before["all_done"] is True
    assert before["remaining_count"] == 0
    assert client.get("/api/v1/companies").json()[0]["setup_pending_steps"] == []
    assert [step["code"] for step in before["advanced_steps"]] == ["faste_fakturaer"]
    rec_step = before["advanced_steps"][0]
    assert rec_step["completed"] is False
    assert rec_step["status"] == "mangler"
    assert rec_step["href"] == "/faktura/#innstillinger-faste"

    # Completing recurring setup without a company reply-to email is rejected (422).
    missing_email = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}",
        json={"complete_recurring_setup": True},
    )
    assert missing_email.status_code == 422, missing_email.text
    assert missing_email.json()["code"] == "invalid_recurring_setup"

    # Saving reply-to email, default BCC, default channel, and completing setup succeeds.
    saved = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}",
        json={
            "email": "faktura@firma.no",
            "invoice_bcc_email": "arkiv@firma.no",
            "recurring_default_channel": "ehf_og_epost",
            "complete_recurring_setup": True,
        },
    )
    assert saved.status_code == 200, saved.text
    saved_body = saved.json()
    assert saved_body["email"] == "faktura@firma.no"
    assert saved_body["invoice_bcc_email"] == "arkiv@firma.no"
    assert saved_body["recurring_default_channel"] == "ehf_og_epost"
    assert saved_body["recurring_setup_completed"] is True
    assert saved_body["recurring_setup_completed_at"] is not None

    after = client.get(f"/api/v1/companies/{cid}/oppsett").json()
    rec_done = after["advanced_steps"][0]
    assert rec_done["completed"] is True
    assert rec_done["status"] == "ferdig"
    assert "faktura@firma.no" in (rec_done["status_note"] or "")
    assert "arkiv@firma.no" in (rec_done["status_note"] or "")

    # English locale localizes advanced_steps cleanly.
    after_en = client.get(
        f"/api/v1/companies/{cid}/oppsett",
        headers={"Accept-Language": "en"},
    ).json()
    rec_en = after_en["advanced_steps"][0]
    assert rec_en["title"] == "Recurring invoice setup"
    assert "Reply-To: faktura@firma.no" in (rec_en["status_note"] or "")

    # Clearing company email later immediately flips recurring_setup_completed back to False.
    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}",
        json={"email": ""},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["recurring_setup_completed"] is False
    reopened = client.get(f"/api/v1/companies/{cid}/oppsett").json()["advanced_steps"][0]
    assert reopened["completed"] is False
    assert reopened["status"] == "mangler"
    assert "svaradresse" in (reopened["status_note"] or "").lower()
