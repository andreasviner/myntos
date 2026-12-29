"""Regression tests for pass-2 audit of be-ledger-chart-dims."""

from __future__ import annotations

import warnings
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import SAWarning
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.kontohjelp import search as kontohjelp_search
from myntos.domain.kontohjelp import search_kontohjelp
from myntos.domain.ledger import chart, dimensions
from myntos.domain.ledger.dimensions import DuplicateDimensionError
from myntos.domain.ledger.models import (
    Account,
    Company,
    DimensionValue,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.mottak.autopost_models import SupplierCodingRule
from myntos.domain.parter import warnings as parter_warnings
from myntos.domain.server_errors.recorder import RECORDER
from myntos.domain.skatt_ekstra.models import LineQuantity
from myntos.domain.timer.models import Project
from myntos.domain.vaktplan.models import WorkShift
from myntos.integrations import brreg
from tests.conftest import write
from tests.test_cashflow_api import THIS_YEAR, signed_in_company
from tests.test_kontoplan import in_app
from tests.test_landbruk import farm_company


def test_fx_revaluation_voucher_label_defined_and_exported() -> None:
    """FX_REVALUATION_VOUCHER_LABEL is defined alongside FX_REVALUATION_VOUCHER_TYPE."""
    assert chart.FX_REVALUATION_VOUCHER_TYPE == "valutavurdering"
    assert chart.FX_REVALUATION_VOUCHER_LABEL == "Valutavurdering"
    assert "FX_REVALUATION_VOUCHER_LABEL" in chart.__all__


def test_create_value_emits_no_sawarning_and_does_not_leak_on_rollback(
    client: TestClient,
) -> None:
    """create_value emits zero SAWarning and keeps dimension.values clean on conflict."""
    company = signed_in_company(client)
    cid = int(company["id"])

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", SAWarning)
        dim_resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/dimensjoner",
            json={"code": "PROSJEKT", "description": "Prosjekt"},
        )
        assert dim_resp.status_code == 201, dim_resp.text
        dim_id = int(dim_resp.json()[0]["id"])

        val_resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
            json={"value": "P-100", "description": "Første prosjekt"},
        )
        assert val_resp.status_code == 201, val_resp.text
        # Same-session list_dimensions response includes the newly created value.
        assert [v["value"] for v in val_resp.json()[0]["values"]] == ["P-100"]

        async def _verify_conflict_rollback(session: AsyncSession) -> list[tuple[str, str]]:
            comp = await session.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            # Insert a conflicting value directly; create_value locks the parent
            # DimensionType and refreshes values (populate_existing=True), so it
            # sees the persisted "Raced value" and rejects the duplicate cleanly
            # without leaking any transient child into dim.values.
            dim = await dimensions.get_dimension(session, company=comp, dimension_pk=dim_id)
            session.add(
                DimensionValue(
                    dimension_type_id=dim.id,
                    value="P-200",
                    description="Raced value",
                    is_active=True,
                )
            )
            await session.flush()
            with pytest.raises(DuplicateDimensionError):
                await dimensions.create_value(
                    session,
                    company=comp,
                    dimension_pk=dim_id,
                    value="P-200",
                    description="Duplicate attempt",
                )
            # Only persisted values are present; "Duplicate attempt" never lingers.
            return [(v.value, v.description) for v in dim.values]

        in_mem_values = in_app(client, _verify_conflict_rollback)
        assert in_mem_values == [("P-100", "Første prosjekt"), ("P-200", "Raced value")]

    sa_warnings = [str(w.message) for w in caught if issubclass(w.category, SAWarning)]
    assert sa_warnings == [], f"Unexpected SAWarnings: {sa_warnings}"


def test_deleting_dimension_or_value_referenced_by_autopost_project_shift_or_quantity_refused(
    client: TestClient,
) -> None:
    """All ON DELETE SET NULL references refuse dimension/value deletion with 409."""
    company = signed_in_company(client)
    cid = int(company["id"])

    dim_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVDELING", "description": "Avdeling"},
    )
    assert dim_resp.status_code == 201, dim_resp.text
    dim_id = int(dim_resp.json()[0]["id"])
    val_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "10", "description": "Nord"},
    )
    assert val_resp.status_code == 201, val_resp.text
    val_id = int(val_resp.json()[0]["values"][0]["id"])

    async def _seed_tx(session: AsyncSession) -> int:
        from myntos.core.clock import utc_now

        journal = await session.scalar(select(Journal).where(Journal.company_id == cid))
        bank = await session.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "1920")
        )
        cost = await session.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "6800")
        )
        assert journal is not None and bank is not None and cost is not None
        tx = Transaction(
            journal_id=journal.id,
            transaction_id="9901",
            financial_year=THIS_YEAR,
            period=2,
            transaction_date=date(THIS_YEAR, 2, 10),
            gl_posting_date=date(THIS_YEAR, 2, 10),
            description="Mengdebilag",
            posted_at=utc_now(),
        )
        tx.lines = [
            TransactionLine(
                record_id="1",
                account_id=cost.id,
                description="Kost",
                debit=Decimal("100.00"),
                credit=Decimal("0.00"),
            ),
            TransactionLine(
                record_id="2",
                account_id=bank.id,
                description="Bank",
                debit=Decimal("0.00"),
                credit=Decimal("100.00"),
            ),
        ]
        session.add(tx)
        await session.flush()
        return tx.id

    tx_id = in_app(client, _seed_tx)

    cases: list[tuple[type[Any], dict[str, Any], str]] = [
        (
            SupplierCodingRule,
            {
                "company_id": cid,
                "priority": 10,
                "supplier_name_contains": "Leverandør",
                "account_number": "6800",
                "tax_code": "1",
                "dimension_value_id": val_id,
            },
            "bokføringsregler",
        ),
        (
            Project,
            {
                "company_id": cid,
                "code": "P1",
                "name": "Prosjekt Nord",
                "dimension_value_id": val_id,
            },
            "prosjekter",
        ),
        (
            WorkShift,
            {
                "company_id": cid,
                "dimension_value_id": val_id,
                "shift_date": date(THIS_YEAR, 4, 1),
                "start_time": "08:00",
                "end_time": "16:00",
                "break_minutes": 30,
                "planned_hours": Decimal("7.50"),
                "role_label": "Butikk",
                "hourly_cost_estimate": Decimal("250.00"),
            },
            "vakter i vaktplanen",
        ),
        (
            LineQuantity,
            {
                "company_id": cid,
                "transaction_pk": tx_id,
                "dimension_value_id": val_id,
                "quantity": Decimal("500.000"),
                "unit": "liter",
                "item_label": "Melk",
            },
            "mengdelinjer på bokførte bilag",
        ),
    ]

    for model_cls, kwargs, expected_word in cases:

        async def _attach(
            session: AsyncSession, cls: type[Any] = model_cls, kw: dict[str, Any] = kwargs
        ) -> int:
            row = cls(**kw)
            session.add(row)
            await session.flush()
            return int(row.id)

        row_id = in_app(client, _attach)
        for url in (
            f"/api/v1/companies/{cid}/dimensjonsverdier/{val_id}",
            f"/api/v1/companies/{cid}/dimensjoner/{dim_id}",
        ):
            refused = write(client, "DELETE", url)
            assert refused.status_code == 409, f"{model_cls.__name__} {url}: {refused.text}"
            assert refused.json()["code"] == "dimension_in_use"
            assert expected_word in refused.json()["detail"]

        async def _check_and_drop(
            session: AsyncSession, cls: type[Any] = model_cls, pk: int = row_id
        ) -> int | None:
            row = await session.scalar(select(cls).where(cls.id == pk))
            assert row is not None
            kept_dim = int(row.dimension_value_id) if row.dimension_value_id is not None else None
            await session.delete(row)
            return kept_dim

        assert in_app(client, _check_and_drop) == val_id

    # After all referencing rows are removed, deletion succeeds cleanly.
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/dimensjonsverdier/{val_id}").status_code
        == 204
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/dimensjoner/{dim_id}").status_code == 204
    )


def test_dimensjoner_api_invalid_inputs_return_domain_422_without_error_logs(
    client: TestClient,
) -> None:
    """Invalid codes/values/empty descriptions return domain 422 invalid_dimension, not ERROR."""
    company = farm_company(client)
    cid = int(company["id"])
    write(client, "PUT", f"/api/v1/companies/{cid}/landbruk", json={"enabled": True})

    dim_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVDELING", "description": "Avdeling"},
    )
    assert dim_resp.status_code == 201
    dim_id = int(dim_resp.json()[0]["id"])

    RECORDER.take()

    bad_requests = [
        ("POST", f"/api/v1/companies/{cid}/dimensjoner", {"code": "", "description": "Tom"}),
        (
            "POST",
            f"/api/v1/companies/{cid}/dimensjoner",
            {"code": "DRIFTSGREN", "description": "For lang kode"},
        ),
        (
            "PATCH",
            f"/api/v1/companies/{cid}/dimensjoner/{dim_id}",
            {"description": ""},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
            {"value": "", "description": "Tom verdi"},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
            {"value": "X" * 36, "description": "For lang verdi"},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/dimensjoner/forslag",
            {"kind": "DRIFTSGR", "codes": []},
        ),
    ]
    for method, url, payload in bad_requests:
        resp = write(client, method, url, json=payload)
        assert resp.status_code == 422, f"{method} {url} {payload}: {resp.text}"
        assert resp.json()["code"] == "invalid_dimension", resp.text

    assert RECORDER.take() == []


def test_party_whitespace_only_orgnr_treated_as_none_on_create_and_update(
    client: TestClient,
) -> None:
    """Whitespace-only orgnr is normalized to None just like other optional party fields."""
    company = signed_in_company(client)
    cid = int(company["id"])

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Privat Kunde", "orgnr": "   "},
    )
    assert created.status_code == 201, created.text
    party_id = int(created.json()["id"])
    assert created.json()["orgnr"] is None

    with_orgnr = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Bedrift Kunde AS", "orgnr": "910000012"},
    )
    assert with_orgnr.status_code == 200, with_orgnr.text
    assert with_orgnr.json()["orgnr"] == "910000012"

    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Privat Igjen", "orgnr": " \t "},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["orgnr"] is None


def test_registerkontroll_ignores_reversed_vat_and_border_vat_and_handles_invalid_stored_orgnr(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reversed/border VAT (14/15) avoid false warnings; bad stored orgnr stays non-blocking 200."""
    parter_warnings.clear_cache()
    company = signed_in_company(client)
    cid = int(company["id"])

    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Ureg Leverandør AS", "orgnr": "971526920"},
    ).json()
    tolletaten = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Tolletaten", "orgnr": "974761394"},
    ).json()

    async def fake_lookup(orgnr: str) -> brreg.RegisteredUnit:
        return brreg.RegisteredUnit(
            orgnr=orgnr,
            name="UREGISTERED UNIT",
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

    # 1. Post domestic input-VAT purchase -> warning fires.
    cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-03-10",
            "gross_amount": "1250.00",
            "description": "Feilført med mva",
            "party_id": supplier["id"],
        },
    )
    assert cf.status_code == 201, cf.text
    before_rev = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"party_pk": supplier["id"]},
    )
    assert before_rev.status_code == 200
    assert any(w["code"] == "ikke_mva_registrert" for w in before_rev.json()["warnings"])

    # Reverse the mistaken voucher -> warning clears cleanly in both single and batch checks!
    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{cf.json()['id']}/reversal",
    )
    assert rev.status_code == 201, rev.text

    after_rev = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"party_pk": supplier["id"]},
    )
    assert after_rev.status_code == 200
    assert after_rev.json()["warnings"] == []
    assert after_rev.json()["register_status"] == "ok"

    # 2. Import border VAT (code 14) to Tolletaten must NOT flag Tolletaten for domestic VAT.
    border = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "mva_innforsel",
            "occurred_on": f"{THIS_YEAR}-03-12",
            "gross_amount": "2500.00",
            "description": "Tollpass innførselsmva",
            "tax_code": "14",
            "party_id": tolletaten["id"],
        },
    )
    assert border.status_code == 201, border.text
    toll_check = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"party_pk": tolletaten["id"]},
    )
    assert toll_check.status_code == 200
    assert toll_check.json()["warnings"] == []

    # 3. Legacy party with invalid stored orgnr returns non-blocking HTTP 200 warning (not 422).
    async def _seed_legacy_bad_orgnr(session: AsyncSession) -> int:
        acct = await session.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "2400")
        )
        assert acct is not None
        legacy = Party(
            company_id=cid,
            party_type=PartyType.LEVERANDOR,
            party_id="29999",
            name="Legacy Dårlig Orgnr AS",
            orgnr="910000005",
            balance_account_id=acct.id,
        )
        session.add(legacy)
        await session.flush()
        return legacy.id

    bad_party_id = in_app(client, _seed_legacy_bad_orgnr)
    single_bad = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"party_pk": bad_party_id},
    )
    assert single_bad.status_code == 200, single_bad.text
    assert single_bad.json()["checked"] is False
    assert single_bad.json()["register_status"] == "ikke_funnet"
    assert single_bad.json()["warnings"][0]["code"] == "ikke_funnet"


def test_kontohjelp_full_org_form_words_and_query_cache_isolation() -> None:
    """Full legal-form words override form filter, and user queries never pollute _prepare_field."""
    # AS user explicitly searching "enkeltpersonforetak" sees ENK scenarios.
    enk_res = search_kontohjelp("enkeltpersonforetak hjemmekontor", organisation_form="AS")
    assert any(s.id == "hjemmekontor-enk" for s in enk_res.scenarios)

    # ENK user explicitly searching "aksjeselskap" sees AS scenarios.
    as_res = search_kontohjelp("aksjeselskap utbytte", organisation_form="ENK")
    assert any(s.id == "utbytte-as" for s in as_res.scenarios)

    # Prime static caches once, then verify unique dynamic queries do not grow _prepare_field.
    search_kontohjelp("programvare utland")
    before_size = kontohjelp_search._prepare_field.cache_info().currsize
    for idx in range(25):
        search_kontohjelp(f"unik brukerforesporsel nummer {idx} programvare")
    after_size = kontohjelp_search._prepare_field.cache_info().currsize
    assert after_size == before_size
