"""Regression tests for pass-4 audit of be-ledger-chart-dims."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.anlegg.models import FixedAssetOpening
from myntos.domain.arsoppgjor.landbruk_models import (
    FarmCount,
    FarmCountLine,
    FarmWithdrawal,
    FarmWithdrawalLine,
)
from myntos.domain.firmakort.models import CorporateCard
from myntos.domain.konsern.models import CompanyGroup, IntercompanyElimination
from myntos.domain.ledger.models import (
    Account,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.test_company import generate_test_company_name
from myntos.domain.lonn.models import CustomPayCode
from myntos.domain.parter import warnings as parter_warnings
from myntos.domain.reise.models import TravelClaim, TravelClaimItem
from myntos.integrations import brreg
from tests.conftest import register, write
from tests.test_cashflow_api import THIS_YEAR, signed_in_company
from tests.test_kontoplan import add as add_account
from tests.test_kontoplan import in_app


def test_registerkontroll_detects_manual_and_saft_voucher_supplier_vat_and_avoids_multiparty_bleed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Voucher-level supplier input VAT detection handles manual/SAF-T lines safely."""
    parter_warnings.clear_cache()
    company = signed_in_company(client)
    cid = int(company["id"])

    supplier_single = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Manuell Lev AS", "orgnr": "971526920"},
    ).json()
    supplier_multi_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Multi Lev A AS", "orgnr": "974761394"},
    ).json()
    supplier_multi_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Multi Lev B AS", "orgnr": "910000012"},
    ).json()
    supplier_border = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Toll Sped AS", "orgnr": "999000029"},
    ).json()

    async def fake_lookup(orgnr: str) -> brreg.RegisteredUnit:
        return brreg.RegisteredUnit(
            orgnr=orgnr,
            name="UREGISTRERT LEV AS",
            organisation_form="AS",
            organisation_form_description="Aksjeselskap",
            address_line="Storgata 1",
            postal_code="0150",
            city="Oslo",
            registered_in_vat_register=False,
            registered_in_foretaksregisteret=True,
            bankrupt=False,
            under_liquidation=False,
            under_forced_liquidation=False,
        )

    monkeypatch.setattr(brreg, "lookup_unit", fake_lookup)

    async def _seed_vouchers(session: AsyncSession) -> int:
        journal = await session.scalar(select(Journal).where(Journal.company_id == cid))
        cost = await session.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "6800")
        )
        vat_in = await session.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "2710")
        )
        payables = await session.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "2400")
        )
        code_1 = await session.scalar(
            select(TaxCode).where(TaxCode.company_id == cid, TaxCode.code == "1")
        )
        code_14 = await session.scalar(
            select(TaxCode).where(TaxCode.company_id == cid, TaxCode.code == "14")
        )
        assert (
            journal is not None
            and cost is not None
            and vat_in is not None
            and payables is not None
            and code_1 is not None
            and code_14 is not None
        )

        # 1. Single-supplier SAF-T/manual-style voucher: party on 2400, tax_code on 6800.
        tx_single = Transaction(
            journal_id=journal.id,
            transaction_id="9501",
            financial_year=THIS_YEAR,
            period=4,
            transaction_date=date(THIS_YEAR, 4, 10),
            gl_posting_date=date(THIS_YEAR, 4, 10),
            description="Manuell leverandørfaktura",
            posted_at=utc_now(),
        )
        tx_single.lines = [
            TransactionLine(
                record_id="1",
                account_id=cost.id,
                description="Kontorrekvisita",
                debit=Decimal("1000.00"),
                credit=Decimal("0.00"),
                tax_code_id=code_1.id,
                tax_rate=Decimal("0.250000"),
                debit_tax_amount=Decimal("250.00"),
                tax_base=Decimal("1000.00"),
            ),
            TransactionLine(
                record_id="2",
                account_id=vat_in.id,
                description="Mva 1",
                debit=Decimal("250.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="3",
                account_id=payables.id,
                party_id=int(supplier_single["id"]),
                description="Leverandørgjeld",
                debit=Decimal("0.00"),
                credit=Decimal("1250.00"),
            ),
        ]

        # 2. Multi-supplier voucher: two suppliers on 2400, one unattributed VAT line ->
        #    must NOT misattribute VAT to either supplier.
        tx_multi = Transaction(
            journal_id=journal.id,
            transaction_id="9502",
            financial_year=THIS_YEAR,
            period=4,
            transaction_date=date(THIS_YEAR, 4, 11),
            gl_posting_date=date(THIS_YEAR, 4, 11),
            description="Fellesbilag to leverandører",
            posted_at=utc_now(),
        )
        tx_multi.lines = [
            TransactionLine(
                record_id="1",
                account_id=cost.id,
                description="Felles kostnad",
                debit=Decimal("1000.00"),
                credit=Decimal("0.00"),
                tax_code_id=code_1.id,
                tax_rate=Decimal("0.250000"),
                debit_tax_amount=Decimal("250.00"),
                tax_base=Decimal("1000.00"),
            ),
            TransactionLine(
                record_id="2",
                account_id=vat_in.id,
                description="Mva 1",
                debit=Decimal("250.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="3",
                account_id=payables.id,
                party_id=int(supplier_multi_a["id"]),
                description="Lev A",
                debit=Decimal("0.00"),
                credit=Decimal("625.00"),
            ),
            TransactionLine(
                record_id="4",
                account_id=payables.id,
                party_id=int(supplier_multi_b["id"]),
                description="Lev B",
                debit=Decimal("0.00"),
                credit=Decimal("625.00"),
            ),
        ]

        # 3. Single-supplier border import VAT (code 14) on unattributed line -> must NOT warn.
        tx_border = Transaction(
            journal_id=journal.id,
            transaction_id="9503",
            financial_year=THIS_YEAR,
            period=4,
            transaction_date=date(THIS_YEAR, 4, 12),
            gl_posting_date=date(THIS_YEAR, 4, 12),
            description="Innførselsmva tollpass",
            posted_at=utc_now(),
        )
        tx_border.lines = [
            TransactionLine(
                record_id="1",
                account_id=vat_in.id,
                description="Innførselsmva kode 14",
                debit=Decimal("500.00"),
                credit=Decimal("0.00"),
                tax_code_id=code_14.id,
                tax_rate=Decimal("0.250000"),
                debit_tax_amount=Decimal("500.00"),
                tax_base=Decimal("2000.00"),
            ),
            TransactionLine(
                record_id="2",
                account_id=payables.id,
                party_id=int(supplier_border["id"]),
                description="Speditør",
                debit=Decimal("0.00"),
                credit=Decimal("500.00"),
            ),
        ]

        session.add_all([tx_single, tx_multi, tx_border])
        await session.flush()
        return tx_single.id

    single_tx_id = in_app(client, _seed_vouchers)

    # Single-supplier manual/SAF-T invoice fires ikke_mva_registrert in both single & batch.
    single_resp = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"party_pk": supplier_single["id"]},
    )
    assert single_resp.status_code == 200, single_resp.text
    assert any(w["code"] == "ikke_mva_registrert" for w in single_resp.json()["warnings"])

    batch_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        json={
            "party_ids": [
                supplier_single["id"],
                supplier_multi_a["id"],
                supplier_multi_b["id"],
                supplier_border["id"],
            ],
            "med_mva": False,
        },
    )
    assert batch_resp.status_code == 200, batch_resp.text
    by_pk = {row["party_pk"]: row for row in batch_resp.json()["results"]}
    assert any(w["code"] == "ikke_mva_registrert" for w in by_pk[supplier_single["id"]]["warnings"])
    assert by_pk[supplier_multi_a["id"]]["warnings"] == []
    assert by_pk[supplier_multi_b["id"]]["warnings"] == []
    assert by_pk[supplier_border["id"]]["warnings"] == []

    # Reversing tx_single clears the warning cleanly.
    async def _reverse_single(session: AsyncSession) -> None:
        orig = await session.scalar(select(Transaction).where(Transaction.id == single_tx_id))
        assert orig is not None
        rev = Transaction(
            journal_id=orig.journal_id,
            transaction_id="9504",
            financial_year=THIS_YEAR,
            period=4,
            transaction_date=date(THIS_YEAR, 4, 15),
            gl_posting_date=date(THIS_YEAR, 4, 15),
            description="Reversering",
            reverses_transaction_pk=orig.id,
            posted_at=utc_now(),
        )
        session.add(rev)

    in_app(client, _reverse_single)
    after_rev = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"party_pk": supplier_single["id"]},
    )
    assert after_rev.status_code == 200
    assert after_rev.json()["warnings"] == []


def test_kontoplan_delete_guards_firmakort_lonn_reise_anlegg_opening_konsern_and_farm(
    client: TestClient,
) -> None:
    """Deleting an account referenced by non-FK operational/domain tables returns 409."""
    company = signed_in_company(client)
    cid = int(company["id"])

    created = add_account(client, cid, number="7195", description="Egen testkonto")
    assert created.status_code == 201, created.text
    acc = next(a for a in created.json()["accounts"] if a["number"] == "7195")
    acc_id = int(acc["id"])

    async def _attach_card(session: AsyncSession) -> int:
        row = CorporateCard(
            company_id=cid,
            card_name="Firmakort 1",
            last_four="1234",
            issuer="visa",
            holder_name="Kari Nordmann",
            liability_account="7195",
        )
        session.add(row)
        await session.flush()
        return row.id

    async def _attach_pay_code(session: AsyncSession) -> int:
        row = CustomPayCode(
            company_id=cid,
            code="BONUS1",
            name="Egen bonus",
            category="tillegg",
            gl_account="7195",
            amelding_beskrivelse="bonus",
        )
        session.add(row)
        await session.flush()
        return row.id

    async def _attach_travel_claim(session: AsyncSession) -> int:
        claim = TravelClaim(
            company_id=cid,
            claim_number=1,
            claim_type="utlegg",
            claimant_name="Kari Nordmann",
            title="Testutlegg",
            items=[
                TravelClaimItem(
                    company_id=cid,
                    line_no=1,
                    item_kind="utlegg",
                    occurred_on=date(THIS_YEAR, 3, 10),
                    description="Kvittering",
                    gross_amount=Decimal("250.00"),
                    account_number="7195",
                )
            ],
        )
        session.add(claim)
        await session.flush()
        return claim.id

    async def _attach_asset_opening(session: AsyncSession) -> int:
        row = FixedAssetOpening(
            company_id=cid,
            year=THIS_YEAR,
            saldogruppe="d",
            account_number="7195",
            amount=Decimal("50000.00"),
        )
        session.add(row)
        await session.flush()
        return row.id

    async def _attach_elimination(session: AsyncSession) -> int:
        grp = CompanyGroup(company_id=cid, name="Konsern AS")
        grp.eliminations = [
            IntercompanyElimination(
                company_id=cid,
                financial_year=THIS_YEAR,
                account_number="7195",
                description="Eliminering",
                debit=Decimal("1000.00"),
                credit=Decimal("0.00"),
            )
        ]
        session.add(grp)
        await session.flush()
        return grp.id

    async def _attach_farm_count(session: AsyncSession) -> int:
        fc = FarmCount(
            company_id=cid,
            financial_year=THIS_YEAR,
            counted_on=date(THIS_YEAR, 12, 31),
            opening_source="oppgitt",
            lines=[
                FarmCountLine(
                    position=1,
                    side="utgaende",
                    kind="buskap",
                    category="storfe_melkeku",
                    description="Melkeku",
                    quantity=Decimal("10"),
                    unit="stk",
                    valuation="normalverdi",
                    unit_value=Decimal("10000.00"),
                    value=Decimal("100000.00"),
                    account_number="7195",
                )
            ],
        )
        session.add(fc)
        await session.flush()
        return fc.id

    async def _attach_farm_withdrawal(session: AsyncSession) -> int:
        fw = FarmWithdrawal(
            company_id=cid,
            financial_year=THIS_YEAR,
            occurred_on=date(THIS_YEAR, 12, 31),
            lines=[
                FarmWithdrawalLine(
                    position=1,
                    product="melk",
                    description="Melk privat",
                    quantity=Decimal("100"),
                    unit="liter",
                    unit_value=Decimal("6.00"),
                    value=Decimal("600.00"),
                    tax_code=None,
                    vat_rate=None,
                    vat=Decimal("0.00"),
                    account_number="7195",
                )
            ],
        )
        session.add(fw)
        await session.flush()
        return fw.id

    scenarios: list[tuple[Any, type[Any], str]] = [
        (_attach_card, CorporateCard, "firmakort"),
        (_attach_pay_code, CustomPayCode, "lønnsoppsett eller lønnskjøring"),
        (_attach_travel_claim, TravelClaim, "reiseregning eller et utlegg"),
        (_attach_asset_opening, FixedAssetOpening, "driftsmiddel i anleggsregisteret"),
        (_attach_elimination, CompanyGroup, "konserneliminering"),
        (_attach_farm_count, FarmCount, "landbruksoppgave"),
        (_attach_farm_withdrawal, FarmWithdrawal, "landbruksoppgave"),
    ]

    for attach_fn, model_cls, expected_phrase in scenarios:
        row_id = in_app(client, attach_fn)
        refused = write(client, "DELETE", f"/api/v1/companies/{cid}/kontoplan/{acc_id}")
        assert refused.status_code == 409, f"{model_cls.__name__}: {refused.text}"
        assert refused.json()["code"] == "account_in_use"
        assert expected_phrase in refused.json()["detail"]

        async def _drop(
            session: AsyncSession, cls: type[Any] = model_cls, pk: int = row_id
        ) -> None:
            row = await session.scalar(select(cls).where(cls.id == pk))
            assert row is not None
            await session.delete(row)

        in_app(client, _drop)

    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/kontoplan/{acc_id}")
    assert deleted.status_code == 204, deleted.text


def test_party_auto_numbering_never_overflows_varchar64_after_64_digit_party_id(
    client: TestClient,
) -> None:
    """A 64-digit numeric party_id does not break or overflow subsequent auto-generated IDs."""
    company = signed_in_company(client)
    cid = int(company["id"])

    huge_id = "9" * 64
    explicit = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Importert Lang ID AS", "party_id": huge_id},
    )
    assert explicit.status_code == 201, explicit.text
    assert explicit.json()["party_id"] == huge_id

    auto1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Auto Kunde 1 AS"},
    )
    assert auto1.status_code == 201, auto1.text
    assert auto1.json()["party_id"] == "10000"

    # Normal high sequence numbers still increment numerically across digit boundaries.
    crossing = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde 99999 AS", "party_id": "99999"},
    )
    assert crossing.status_code == 201, crossing.text
    auto2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Auto Kunde 2 AS"},
    )
    assert auto2.status_code == 201, auto2.text
    assert auto2.json()["party_id"] == "100000"
    assert len(auto2.json()["party_id"]) <= 64


def test_demo_company_seed_supports_future_year_pre_2022_year_and_private_test_profile(
    client: TestClient,
) -> None:
    """Seeding test companies works for future years, pre-2022 years, and PRIVAT profiles."""
    session = register(client, "pass4-demo-seed@example.no", full_name="Demo Tester")
    org_id: int = session["memberships"][0]["organization_id"]

    # 1. Future financial year with VAT registered -> 201 with sample vouchers & drafts.
    future = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "is_test": True,
            "seed_sample_data": True,
            "first_financial_year": THIS_YEAR + 1,
            "vat_registered": True,
        },
    )
    assert future.status_code == 201, future.text
    future_cid = int(future.json()["id"])
    future_drafts = client.get(f"/api/v1/companies/{future_cid}/faktura").json()
    assert len(future_drafts) == 2

    # 2. Pre-2022 historical year with VAT registered -> 201 without tax_rate_not_found.
    historical = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "is_test": True,
            "seed_sample_data": True,
            "first_financial_year": 2021,
            "vat_registered": True,
        },
    )
    assert historical.status_code == 201, historical.text
    hist_cid = int(historical.json()["id"])
    hist_drafts = client.get(f"/api/v1/companies/{hist_cid}/faktura").json()
    assert len(hist_drafts) == 2

    # 3. Private test profile -> named "(privat)" (never "AS") and no "aksjekapital" deposit.
    private = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "is_test": True,
            "is_private": True,
            "seed_sample_data": True,
        },
    )
    assert private.status_code == 201, private.text
    priv_body = private.json()
    assert priv_body["organisation_form"] == "PRIVAT"
    assert priv_body["name"].endswith("(privat)")
    assert " AS" not in priv_body["name"]

    priv_cid = int(priv_body["id"])
    vouchers = client.get(f"/api/v1/companies/{priv_cid}/bilag?aar={THIS_YEAR}").json()["vouchers"]
    descriptions = [v["description"] for v in vouchers]
    assert any("Privat innskudd" in d for d in descriptions)
    assert all("aksjekapital" not in d.lower() for d in descriptions)

    # Unit check on generate_test_company_name for PRIVAT.
    generated = generate_test_company_name(organisation_form="PRIVAT")
    assert generated.endswith("(privat)")
    assert " AS" not in generated
