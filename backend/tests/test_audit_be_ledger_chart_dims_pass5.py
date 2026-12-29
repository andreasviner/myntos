"""Regression tests for pass-5 audit of be-ledger-chart-dims."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.core.clock import utc_now
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
)
from myntos.domain.identity.models import CompanyMembership
from myntos.domain.kontohjelp import search_kontohjelp
from myntos.domain.ledger import bankkonto, chart, kontoplan, setup
from myntos.domain.ledger.errors import InvalidBankAccountError
from myntos.domain.ledger.models import AccountType, Company
from tests.conftest import write
from tests.test_cashflow_api import THIS_YEAR, signed_in_company
from tests.test_kontoplan import add as add_account
from tests.test_kontoplan import in_app
from tests.test_kontoplan import record as record_with_account


def test_import_input_vat_account_2711_is_known_eiendel_and_locked(client: TestClient) -> None:
    """2711 is in KNOWN_ACCOUNTS + LOCKED_ACCOUNTS, defaults to EIENDEL, and cannot be misused."""
    # 1. Pure chart / default_type invariants (not seeded on signup, known on demand).
    assert chart.IMPORT_INPUT_VAT_ACCOUNT == "2711"
    assert "2711" not in chart.ACCOUNTS_BY_NUMBER
    assert "2711" in chart.KNOWN_ACCOUNTS
    assert chart.KNOWN_ACCOUNTS["2711"].account_type is AccountType.EIENDEL
    assert (
        chart.KNOWN_ACCOUNTS["2711"].grouping_category,
        chart.KNOWN_ACCOUNTS["2711"].grouping_code,
    ) == ("kortsiktigGjeld", "2740")
    assert "2711" in kontoplan.LOCKED_ACCOUNTS
    assert kontoplan.default_type("2710") is AccountType.EIENDEL
    assert kontoplan.default_type("2711") is AccountType.EIENDEL

    company = signed_in_company(client)
    cid = int(company["id"])

    # 2. /kontoplan/forslag proposes EIENDEL + kortsiktigGjeld/2740 for 2711.
    forslag = client.get(
        f"/api/v1/companies/{cid}/kontoplan/forslag",
        params={"nummer": "2711", "aar": THIS_YEAR},
    )
    assert forslag.status_code == 200, forslag.text
    assert forslag.json() == {
        "account_type": "eiendel",
        "grouping_category": "kortsiktigGjeld",
        "grouping_code": "2740",
    }

    # 3. Creating 2711 produces an EIENDEL account marked is_locked=True.
    created = add_account(client, cid, number="2711", description="Inngående mva, innførsel")
    assert created.status_code == 201, created.text
    acc_2711 = next(a for a in created.json()["accounts"] if a["number"] == "2711")
    assert acc_2711["account_type"] == "eiendel"
    assert acc_2711["is_locked"] is True
    assert acc_2711["is_bank_account"] is False
    acc_id = int(acc_2711["id"])

    # 4. Cannot be marked as bank account, deactivated, or deleted.
    mark_bank = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/kontoplan/{acc_id}",
        json={"is_bank_account": True},
    )
    assert mark_bank.status_code == 409, mark_bank.text
    assert mark_bank.json()["code"] == "account_in_use"

    deactivate = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/kontoplan/{acc_id}",
        json={"is_active": False},
    )
    assert deactivate.status_code == 409, deactivate.text
    assert deactivate.json()["code"] == "account_in_use"

    delete_resp = write(client, "DELETE", f"/api/v1/companies/{cid}/kontoplan/{acc_id}")
    assert delete_resp.status_code == 409, delete_resp.text
    assert delete_resp.json()["code"] == "account_in_use"

    # 5. Cashflow category override (even an EIENDEL category like driftsmiddel)
    #    cannot post arbitrary payments onto locked VAT control account 2711.
    override = record_with_account(client, cid, type_code="driftsmiddel", account_number="2711")
    assert override.status_code == 422, override.text
    assert override.json()["code"] == "invalid_account_number"

    # 6. Kontohjelp recognizes 2711 as a known (non-custom) account.
    kh = search_kontohjelp("2711", category="konto")
    assert any(a.number == "2711" and not a.is_custom for a in kh.accounts)


def test_validate_external_account_rejects_conflicting_ibans_on_foreign_bank(
    client: TestClient,
) -> None:
    """Foreign bank validation refuses two differing IBANs on create and stale-IBAN updates."""
    de_iban = "DE89370400440532013000"
    se_iban = "SE4550000000058398257466"

    # Same IBAN with different whitespace/casing succeeds cleanly.
    ref, norm_iban = bankkonto.validate_external_account(
        "de89 3704 0044 0532 0130 00",
        account_kind="utenlandsk_bank",
        iban=de_iban,
    )
    assert (ref, norm_iban) == (de_iban, de_iban)

    # Non-IBAN foreign account reference paired with a valid IBAN still succeeds.
    ref2, norm_iban2 = bankkonto.validate_external_account(
        "ACCT-987654",
        account_kind="utenlandsk_bank",
        iban=de_iban,
    )
    assert (ref2, norm_iban2) == ("ACCT-987654", de_iban)

    # Two distinct valid IBANs in account vs iban must be refused.
    with pytest.raises(InvalidBankAccountError):
        bankkonto.validate_external_account(
            de_iban,
            account_kind="utenlandsk_bank",
            iban=se_iban,
        )

    company = signed_in_company(client)
    cid = int(company["id"])

    # API POST with conflicting IBANs -> 422 invalid_bank_account.
    bad_post = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": de_iban,
            "iban": se_iban,
            "account_kind": "utenlandsk_bank",
            "currency": "EUR",
            "label": "Konfliktbank",
        },
    )
    assert bad_post.status_code == 422, bad_post.text
    assert bad_post.json()["code"] == "invalid_bank_account"

    # Create valid foreign bank account from IBAN alone -> both account and iban store de_iban.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": de_iban,
            "account_kind": "utenlandsk_bank",
            "currency": "EUR",
            "label": "Tysk bank",
        },
    )
    assert created.status_code == 201, created.text
    bank_row = next(a for a in created.json()["bank_accounts"] if a["label"] == "Tysk bank")
    assert bank_row["account"] == de_iban
    assert bank_row["iban"] == de_iban

    # When account == iban (created from IBAN alone), updating only account to a
    # new IBAN keeps account and iban synced atomically (no split).
    synced_acct_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_row['id']}",
        json={"account": se_iban},
    )
    assert synced_acct_patch.status_code == 200, synced_acct_patch.text
    synced_row = next(
        a for a in synced_acct_patch.json()["bank_accounts"] if a["id"] == bank_row["id"]
    )
    assert synced_row["account"] == se_iban
    assert synced_row["iban"] == se_iban

    # Explicit conflicting account + iban on PATCH must be refused with 422.
    conflict_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_row['id']}",
        json={"account": de_iban, "iban": se_iban},
    )
    assert conflict_patch.status_code == 422, conflict_patch.text
    assert conflict_patch.json()["code"] == "invalid_bank_account"

    # When account is a separate non-IBAN reference (held.account != held.iban),
    # updating only account to a differing IBAN must still refuse against stored iban.
    ref_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_row['id']}",
        json={"account": "ACCT-987654"},
    )
    assert ref_patch.status_code == 200, ref_patch.text
    stale_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_row['id']}",
        json={"account": de_iban},
    )
    assert stale_patch.status_code == 422, stale_patch.text
    assert stale_patch.json()["code"] == "invalid_bank_account"

    # Updating both account and iban together succeeds cleanly.
    synced_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_row['id']}",
        json={"account": de_iban, "iban": de_iban},
    )
    assert synced_patch.status_code == 200, synced_patch.text
    updated_row = next(a for a in synced_patch.json()["bank_accounts"] if a["id"] == bank_row["id"])
    assert updated_row["account"] == de_iban
    assert updated_row["iban"] == de_iban


def test_setup_bank_integration_step_uses_connected_accounts_for_supersession_and_legacy_expiry(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Setup checklist passes BankConnectedAccount rows to evaluate_company_consents."""
    company = signed_in_company(client)
    cid = int(company["id"])

    async def _allow_paid(
        _db: AsyncSession, _cid: int, *, now: object = None
    ) -> ext.OpenBankingPlanPolicy:
        del now
        return ext.OpenBankingPlanPolicy(allowed=True, plan_code="pro", plan_label="KI Pro")

    monkeypatch.setattr(ext, "open_banking_plan_policy", _allow_paid)

    caps = setup.SetupDeploymentCapabilities(
        idporten_available=False,
        peppol_available=False,
        systemuser_available=False,
        open_banking_available=True,
    )
    now = utc_now()

    # 1. Partial multi-account renewal on the same BIC:
    #    - Consent 1 (expiring in 5 days) covers accounts A and B
    #    - Consent 2 (active, 170 days) covers ONLY account A
    #    Setup must keep the expiring-soon renewal status_note for uncovered account B.
    async def _check_partial_renewal(session: AsyncSession) -> setup.CompanySetupStep:
        comp = await session.scalar(select(Company).where(Company.id == cid))
        membership = await session.scalar(
            select(CompanyMembership).where(CompanyMembership.company_id == cid)
        )
        assert comp is not None and membership is not None

        c_old = BankConsent(
            company_id=cid,
            provider="ztl",
            bic="DNBANOKK",
            status=BankConsentStatus.AKTIV.value,
            valid_days=180,
            granted_at=now - timedelta(days=175),
            expires_at=now + timedelta(days=5),
        )
        c_new = BankConsent(
            company_id=cid,
            provider="ztl",
            bic="DNBANOKK",
            status=BankConsentStatus.AKTIV.value,
            valid_days=180,
            granted_at=now - timedelta(days=10),
            expires_at=now + timedelta(days=170),
        )
        session.add_all([c_old, c_new])
        await session.flush()
        session.add_all(
            [
                BankConnectedAccount(
                    company_id=cid,
                    consent_id=c_old.id,
                    provider="ztl",
                    external_account_id="ext-old-a",
                    bban="15062033158",
                ),
                BankConnectedAccount(
                    company_id=cid,
                    consent_id=c_old.id,
                    provider="ztl",
                    external_account_id="ext-old-b",
                    bban="12345678903",
                ),
                BankConnectedAccount(
                    company_id=cid,
                    consent_id=c_new.id,
                    provider="ztl",
                    external_account_id="ext-new-a",
                    bban="15062033158",
                ),
            ]
        )
        await session.flush()

        status_res = await setup.get_company_setup_status(
            session, company=comp, membership=membership, capabilities=caps, now=now
        )
        return next(s for s in status_res.steps if s.code == setup.SetupStepCode.BANKINTEGRASJON)

    partial_step = in_app(client, _check_partial_renewal)
    assert partial_step.completed is True
    assert partial_step.status == "ferdig"
    assert partial_step.status_note is not None
    assert "utløper snart" in partial_step.status_note

    # 2. Legacy expired consent with granted_at=None / last_synced_at=None, whose only
    #    proof of prior grant is a BankConnectedAccount row -> status must be "pagaar"
    #    (renewal), not "mangler".
    async def _check_legacy_expired(session: AsyncSession) -> setup.CompanySetupStep:
        comp = await session.scalar(select(Company).where(Company.id == cid))
        membership = await session.scalar(
            select(CompanyMembership).where(CompanyMembership.company_id == cid)
        )
        assert comp is not None and membership is not None
        for existing in await session.scalars(
            select(BankConsent).where(BankConsent.company_id == cid)
        ):
            await session.delete(existing)
        await session.flush()

        legacy_exp = BankConsent(
            company_id=cid,
            provider="ztl",
            bic="DNBANOKK",
            status=BankConsentStatus.UTLOPT.value,
            valid_days=180,
            granted_at=None,
            last_synced_at=None,
            expires_at=now - timedelta(days=1),
        )
        session.add(legacy_exp)
        await session.flush()
        session.add(
            BankConnectedAccount(
                company_id=cid,
                consent_id=legacy_exp.id,
                provider="ztl",
                external_account_id="ext-legacy-1",
                bban="15062033158",
            )
        )
        await session.flush()

        status_res = await setup.get_company_setup_status(
            session, company=comp, membership=membership, capabilities=caps, now=now
        )
        return next(s for s in status_res.steps if s.code == setup.SetupStepCode.BANKINTEGRASJON)

    legacy_step = in_app(client, _check_legacy_expired)
    assert legacy_step.completed is False
    assert legacy_step.status == "pagaar"
    assert legacy_step.status_note is not None
    assert "utløpt" in legacy_step.status_note
