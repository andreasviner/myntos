"""Regression tests for pass-1 audit of be-ledger-chart-dims."""

from __future__ import annotations

import inspect
import time
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.attestering.models import AttesteringRule
from myntos.domain.identity.models import CompanyMembership
from myntos.domain.kontohjelp import search_kontohjelp
from myntos.domain.ledger import (
    country,
    dimensions,
    kontoplan,
    parties,
    setup,
    vatstatus,
)
from myntos.domain.ledger.errors import DuplicatePartyError, InvalidCountryCodeError
from myntos.domain.ledger.models import (
    Account,
    Company,
    CompanyBankAccount,
    DimensionValue,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
    TransactionLineAnalysis,
)
from myntos.domain.mva.models import MvaSecondNaeringAccount
from tests.conftest import join_company, write
from tests.test_cashflow_api import THIS_YEAR, signed_in_company
from tests.test_kontoplan import add as add_account
from tests.test_kontoplan import close_year, in_app


def test_deleting_dimension_or_value_referenced_by_attestering_rule_is_refused(
    client: TestClient,
) -> None:
    """Deleting a dimension/value used by AttesteringRule fails 409 instead of SET NULL widening."""
    company = signed_in_company(client)
    cid = int(company["id"])

    created_dim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVDELING", "description": "Avdeling"},
    )
    assert created_dim.status_code == 201, created_dim.text
    dim_id = int(created_dim.json()[0]["id"])

    created_val = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "10", "description": "Nord"},
    )
    assert created_val.status_code == 201, created_val.text
    val_id = int(created_val.json()[0]["values"][0]["id"])

    async def _attach_rule(session: AsyncSession) -> int:
        rule = AttesteringRule(
            company_id=cid,
            name="Eiergodkjenning Nord",
            active=True,
            priority=10,
            dimension_value_id=val_id,
            required_role="owner",
            block_payment_until_approved=True,
        )
        session.add(rule)
        await session.flush()
        return rule.id

    rule_id = in_app(client, _attach_rule)

    # Even a regnskapsforer holding ledger:chart must not be able to mutate the owner's rule.
    join_company(client, cid, email="regnskapsforer-att@example.no", role="regnskapsforer")
    for url in (
        f"/api/v1/companies/{cid}/dimensjonsverdier/{val_id}",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}",
    ):
        refused = write(client, "DELETE", url)
        assert refused.status_code == 409, refused.text
        assert refused.json()["code"] == "dimension_in_use"

    # Rule remains strictly scoped to val_id (never broadened to NULL).
    async def _get_rule_dim(session: AsyncSession) -> int | None:
        return await session.scalar(
            select(AttesteringRule.dimension_value_id).where(AttesteringRule.id == rule_id)
        )

    assert in_app(client, _get_rule_dim) == val_id

    # Once the rule is removed, unused value and dimension can be deleted cleanly.
    async def _drop_rule(session: AsyncSession) -> None:
        rule = await session.scalar(select(AttesteringRule).where(AttesteringRule.id == rule_id))
        assert rule is not None
        await session.delete(rule)

    in_app(client, _drop_rule)
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/dimensjonsverdier/{val_id}").status_code
        == 204
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/dimensjoner/{dim_id}").status_code == 204
    )


def test_dimension_result_partly_allocated_excludes_fully_split_lines(client: TestClient) -> None:
    """Multi-split lines totaling 100% of line amount are NOT counted as partly_allocated."""
    company = signed_in_company(client)
    cid = int(company["id"])

    dim_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVDELING", "description": "Avdeling"},
    )
    dim_id = int(dim_resp.json()[0]["id"])
    v1_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "10", "description": "Avd 10"},
    )
    v1_id = int(v1_resp.json()[0]["values"][0]["id"])
    v2_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "20", "description": "Avd 20"},
    )
    v2_id = next(int(v["id"]) for v in v2_resp.json()[0]["values"] if v["value"] == "20")

    async def _seed_split_voucher(session: AsyncSession) -> None:
        from myntos.core.clock import utc_now

        journal = await session.scalar(select(Journal).where(Journal.company_id == cid))
        assert journal is not None
        bank = await session.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "1920")
        )
        cost = await session.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "6800")
        )
        v1 = await session.scalar(select(DimensionValue).where(DimensionValue.id == v1_id))
        v2 = await session.scalar(select(DimensionValue).where(DimensionValue.id == v2_id))
        assert bank is not None and cost is not None and v1 is not None and v2 is not None

        tx = Transaction(
            journal_id=journal.id,
            transaction_id="9001",
            financial_year=THIS_YEAR,
            period=3,
            transaction_date=date(THIS_YEAR, 3, 10),
            gl_posting_date=date(THIS_YEAR, 3, 10),
            description="Splittede linjer",
            posted_at=utc_now(),
        )
        # Line 1: 1000.00 split 600 + 400 = 1000 -> FULLY allocated (0 partly).
        line_full_split = TransactionLine(
            record_id="1",
            account_id=cost.id,
            description="Full splitt",
            debit=Decimal("1000.00"),
            credit=Decimal("0.00"),
            analysis=[
                TransactionLineAnalysis(dimension_value=v1, amount=Decimal("600.00")),
                TransactionLineAnalysis(dimension_value=v2, amount=Decimal("400.00")),
            ],
        )
        # Line 2: 500.00 allocated only 200 -> PARTLY allocated (1 line).
        line_partly_single = TransactionLine(
            record_id="2",
            account_id=cost.id,
            description="Delvis én fordeling",
            debit=Decimal("500.00"),
            credit=Decimal("0.00"),
            analysis=[
                TransactionLineAnalysis(dimension_value=v1, amount=Decimal("200.00")),
            ],
        )
        # Line 3: 800.00 split 300 + 200 = 500 -> PARTLY allocated (1 line, not 2!).
        line_partly_multi = TransactionLine(
            record_id="3",
            account_id=cost.id,
            description="Delvis to fordelinger",
            debit=Decimal("800.00"),
            credit=Decimal("0.00"),
            analysis=[
                TransactionLineAnalysis(dimension_value=v1, amount=Decimal("300.00")),
                TransactionLineAnalysis(dimension_value=v2, amount=Decimal("200.00")),
            ],
        )
        bank_line = TransactionLine(
            record_id="4",
            account_id=bank.id,
            description="Bank",
            debit=Decimal("0.00"),
            credit=Decimal("2300.00"),
        )
        tx.lines = [line_full_split, line_partly_single, line_partly_multi, bank_line]
        session.add(tx)

    in_app(client, _seed_split_voucher)

    res = client.get(f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/resultat?aar={THIS_YEAR}")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["partly_allocated"] == 2
    assert body["unallocated"]["total"]["costs"] == "600.00"
    assert body["total"]["total"]["costs"] == "2300.00"


def test_add_suggested_serializes_with_company_lock() -> None:
    """add_suggested locks Company FOR UPDATE and refreshes dimensions with populate_existing."""
    src = inspect.getsource(dimensions.add_suggested)
    lock_src = inspect.getsource(dimensions._lock_open_company)
    assert "_lock_open_company(" in src
    assert "with_for_update()" in lock_src
    assert "closed_at.is_(None)" in lock_src
    assert "populate_existing=True" in src


def test_country_validation_rejects_non_iso_codes_and_resolves_uk_to_gb(
    client: TestClient,
) -> None:
    """validate_country_code enforces ISO 3166-1 alpha-2 and resolve_country_code maps UK -> GB."""
    assert country.validate_country_code("no") == "NO"
    assert country.validate_country_code("xk") == "XK"
    for invalid in ("ZZ", "XX", "UK", "12", "NOR"):
        with pytest.raises(InvalidCountryCodeError):
            country.validate_country_code(invalid)

    assert country.resolve_country_code(code="UK") == "GB"
    assert country.resolve_country_code(name="UK") == "GB"
    assert country.resolve_country_code(code="gb") == "GB"
    assert country.resolve_country_code(code="ZZ") is None
    assert country.resolve_country_code(name="ZZ") is None

    company = signed_in_company(client)
    cid = int(company["id"])
    bad_zz = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Fake Country AS", "country": "ZZ"},
    )
    assert bad_zz.status_code == 422, bad_zz.text
    assert bad_zz.json()["code"] == "invalid_country_code"

    bad_uk = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "UK Alias Ltd", "country": "UK"},
    )
    assert bad_uk.status_code == 422, bad_uk.text
    assert bad_uk.json()["code"] == "invalid_country_code"


def test_kontoplan_delete_guards_second_naering_bank_link_and_closed_year_grouping(
    client: TestClient,
) -> None:
    """delete_account guards MvaSecondNaeringAccount & bank link; create validates closed."""
    company = signed_in_company(client)
    cid = int(company["id"])

    # 1. Account assigned to MvaSecondNaeringAccount cannot be deleted.
    created_mva = add_account(client, cid, number="3199", description="Andre næring salg")
    assert created_mva.status_code == 201, created_mva.text
    acc_3199 = next(a for a in created_mva.json()["accounts"] if a["number"] == "3199")

    async def _assign_second_naering(session: AsyncSession) -> None:
        session.add(MvaSecondNaeringAccount(company_id=cid, account_id=int(acc_3199["id"])))

    in_app(client, _assign_second_naering)
    del_mva = write(client, "DELETE", f"/api/v1/companies/{cid}/kontoplan/{acc_3199['id']}")
    assert del_mva.status_code == 409, del_mva.text
    assert del_mva.json()["code"] == "account_in_use"

    # 2. Account linked to CompanyBankAccount.ledger_account_number cannot be deleted.
    created_bank = add_account(client, cid, number="1961", description="Meglerkonto")
    assert created_bank.status_code == 201, created_bank.text
    acc_1961 = next(a for a in created_bank.json()["accounts"] if a["number"] == "1961")

    async def _link_bank(session: AsyncSession) -> None:
        session.add(
            CompanyBankAccount(
                company_id=cid,
                account="1961",
                account_kind="aksjemegler",
                label="Nordnet",
                ledger_account_number="1961",
                currency="NOK",
                is_primary=False,
            )
        )

    in_app(client, _link_bank)
    del_bank = write(client, "DELETE", f"/api/v1/companies/{cid}/kontoplan/{acc_1961['id']}")
    assert del_bank.status_code == 409, del_bank.text
    assert del_bank.json()["code"] == "account_in_use"

    # 3. With all financial years closed, create_account still rejects invalid grouping pairs.
    close_year(client, cid, THIS_YEAR)
    bad_grouping = add_account(
        client,
        cid,
        number="6829",
        description="Test lukket",
        grouping_category="ugyldigKategori",
        grouping_code="9999",
    )
    assert bad_grouping.status_code == 422, bad_grouping.text
    assert bad_grouping.json()["code"] == "invalid_grouping"

    # 4. Lock ordering checks on create_account and delete_account.
    assert "with_for_update(read=True)" in inspect.getsource(kontoplan.create_account)
    assert "with_for_update()" in inspect.getsource(kontoplan.delete_account)


def test_party_blank_name_refused_orgnr_query_widened_and_savepoint_retry(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Blank party names are rejected; duplicate/auto party_id uses nested savepoints safely."""
    company = signed_in_company(client)
    cid = int(company["id"])

    # Whitespace-only name rejected on POST and PATCH.
    blank_create = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "   "},
    )
    assert blank_create.status_code == 422, blank_create.text

    valid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "  Gyldig Kunde AS  ", "orgnr": "910000012"},
    )
    assert valid.status_code == 201, valid.text
    party_id_pk = int(valid.json()["id"])
    assert valid.json()["name"] == "Gyldig Kunde AS"

    blank_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party_id_pk}",
        json={"name": " \t\n "},
    )
    assert blank_patch.status_code == 422, blank_patch.text

    # Widened orgnr filter accepts pasted Norwegian VAT format ("NO 910 000 012 MVA").
    by_vat_orgnr = client.get(
        f"/api/v1/companies/{cid}/parties",
        params={"orgnr": "NO 910 000 012 MVA"},
    )
    assert by_vat_orgnr.status_code == 200, by_vat_orgnr.text
    assert [p["id"] for p in by_vat_orgnr.json()] == [party_id_pk]

    # Overlong orgnr query param on registerkontroll is bounded.
    too_long = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"orgnr": "9" * 65},
    )
    assert too_long.status_code == 422

    # Savepoint keeps outer session usable after DuplicatePartyError, and auto party_id retries.
    async def _check_savepoint_and_retry(session: AsyncSession) -> str:
        comp = await session.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        with pytest.raises(ValueError):
            await parties.create_party(
                session, company=comp, party_type=PartyType.KUNDE, name="   "
            )
        with pytest.raises(ValueError):
            await parties.update_party(session, company=comp, party_pk=party_id_pk, name="   ")

        # Duplicate explicit party_id must not poison the outer session.
        with pytest.raises(DuplicatePartyError):
            await parties.create_party(
                session,
                company=comp,
                party_type=PartyType.KUNDE,
                name="Duplikat",
                party_id="10000",
            )
        count_after = await session.scalar(select(Party.id).where(Party.id == party_id_pk))
        assert count_after == party_id_pk

        # Simulate concurrent auto-number collision on attempt 1, succeeding on attempt 2.
        real_next = parties._next_party_id
        calls = {"n": 0}

        async def _flaky_next(db: AsyncSession, c: Company, pt: PartyType) -> str:
            calls["n"] += 1
            if calls["n"] == 1:
                return "10000"  # Collides with existing customer
            return await real_next(db, c, pt)

        monkeypatch.setattr(parties, "_next_party_id", _flaky_next)
        created = await parties.create_party(
            session, company=comp, party_type=PartyType.KUNDE, name="Konkurranse AS"
        )
        assert calls["n"] == 2
        return created.party_id

    assert in_app(client, _check_savepoint_and_retry) == "10001"


def test_setup_pending_steps_matches_systemuser_case_insensitively(client: TestClient) -> None:
    """pending_setup_steps_by_company matches CompanySystemUser.is_approved case-insensitively."""
    company = signed_in_company(client)
    cid = int(company["id"])

    async def _check(session: AsyncSession) -> tuple[bool, list[str]]:
        comp = await session.scalar(select(Company).where(Company.id == cid))
        membership = await session.scalar(
            select(CompanyMembership).where(CompanyMembership.company_id == cid)
        )
        assert comp is not None and membership is not None
        session.add(
            CompanySystemUser(
                company_id=cid,
                system_id="938193045_myntos",
                external_ref="ext-ref",
                altinn_request_id="req-capital-accepted",
                status="Accepted",
                resources=[],
                access_packages=[],
            )
        )
        await session.flush()

        caps = setup.SetupDeploymentCapabilities(
            idporten_available=False,
            peppol_available=False,
            systemuser_available=True,
            open_banking_available=False,
        )
        full = await setup.get_company_setup_status(
            session, company=comp, membership=membership, capabilities=caps
        )
        sys_step = next(s for s in full.steps if s.code == setup.SetupStepCode.ALTINN_SYSTEMBRUKER)
        pending = await setup.pending_setup_steps_by_company(
            session, [(comp, membership)], capabilities=caps
        )
        return sys_step.completed, pending[cid]

    completed, pending_codes = in_app(client, _check)
    assert completed is True
    assert setup.SetupStepCode.ALTINN_SYSTEMBRUKER.value not in pending_codes


def test_vatstatus_inverted_window_stays_consistent() -> None:
    """An inverted [vat_registered_from > vat_registered_until] window returns False everywhere."""
    fake: Any = type(
        "FakeCompany",
        (),
        {
            "orgnr": "910000012",
            "vat_registered": False,
            "vat_registered_from": date(2026, 6, 1),
            "vat_registered_until": date(2026, 5, 1),
            "vat_period_type": "toMaaneder",
            "vat_category": "alminnelig",
        },
    )()
    assert vatstatus.registered_on(fake, date(2026, 5, 15)) is False
    assert vatstatus.was_registered_during(fake, date(2026, 5, 1), date(2026, 6, 30)) is False
    assert vatstatus.is_pre_registration_in_first_termin(fake, date(2026, 5, 15)) is False


def test_kontohjelp_prepared_search_latency_and_ranking() -> None:
    """Worst-case 40-token Kontohjelp search stays fast on the event loop and preserves ranking."""
    worst_q = " ".join(
        f"unknownword{i} consultant invoice foreign currency software travel hotel"
        for i in range(10)
    )[:500]
    # Prime static caches once, then verify warm worst-case query latency stays well bounded.
    search_kontohjelp(worst_q)
    t0 = time.perf_counter()
    res = search_kontohjelp(worst_q)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert elapsed_ms < 250.0, f"search_kontohjelp took {elapsed_ms:.1f} ms on worst-case query"
    assert res.scenarios
    assert search_kontohjelp("programvare utland").scenarios[0].id == "programvare-utland"
    assert search_kontohjelp("UK freelance consultant").scenarios[0].id == "konsulent-utland"
