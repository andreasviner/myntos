"""Regression tests for pass-3 audit of be-ledger-chart-dims."""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.anlegg.models import FixedAsset
from myntos.domain.bank.models import BankRule
from myntos.domain.budsjett.models import Budget, BudgetLine
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    RecurringInterval,
    RecurringInvoice,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.kontohjelp import search as kontohjelp_search
from myntos.domain.laan.models import CompanyLoan
from myntos.domain.ledger import dimensions
from myntos.domain.ledger.dimensions import DimensionNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.mottak.autopost_models import SupplierCodingRule
from myntos.domain.parter import warnings as parter_warnings
from myntos.domain.periodisering.models import AccrualSchedule
from myntos.domain.produkter.models import Product
from myntos.domain.tilbud.models import Quote, QuoteKind, QuoteLine
from myntos.domain.verdipapirer.models import OwnedSecurity
from myntos.integrations import brreg
from tests.conftest import write
from tests.test_cashflow_api import THIS_YEAR, signed_in_company
from tests.test_kontoplan import add as add_account
from tests.test_kontoplan import in_app


def test_deleting_dimension_or_value_referenced_by_json_columns_is_refused(
    client: TestClient,
) -> None:
    """BankRule, SalesDocument, RecurringInvoice, and active AccrualSchedule guard deletion."""
    company = signed_in_company(client)
    cid = int(company["id"])

    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Testkunde AS",
            "orgnr": "910000012",
            "address_line": "Storgata 1",
            "postal_code": "0150",
            "city": "Oslo",
        },
    )
    assert customer.status_code == 201, customer.text
    customer_id = int(customer.json()["id"])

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
        json={"value": "10", "description": "Oslo"},
    )
    assert val_resp.status_code == 201, val_resp.text
    val_id = int(val_resp.json()[0]["values"][0]["id"])

    cases: list[tuple[type[Any], dict[str, Any], str]] = [
        (
            BankRule,
            {
                "company_id": cid,
                "name": "Kontorregel",
                "priority": 10,
                "direction": "ut",
                "match_text": "kontor",
                "type_code": "kontorrekvisita",
                "dimension_value_ids": [val_id],
            },
            "bankregler",
        ),
        (
            SalesDocument,
            {
                "company_id": cid,
                "document_type": DocumentType.FAKTURA,
                "status": InvoiceStatus.UTKAST,
                "party_id": customer_id,
                "buyer_name": "Testkunde AS",
                "buyer_orgnr": "910000012",
                "seller_name": str(company["name"]),
                "due_date": date(THIS_YEAR, 6, 30),
                "dimension_value_ids_json": json.dumps([val_id]),
            },
            "fakturaer eller fakturautkast",
        ),
        (
            RecurringInvoice,
            {
                "company_id": cid,
                "party_id": customer_id,
                "title": "Fast avtale",
                "interval": RecurringInterval.MAANEDLIG,
                "next_issue_date": date(THIS_YEAR, 5, 1),
                "payment_terms_days": 14,
                "lines_json": json.dumps(
                    [
                        {
                            "description": "Konsulent",
                            "quantity": "1",
                            "unit_price": "1000.00",
                            "tax_code": "3",
                        }
                    ]
                ),
                "dimension_value_ids_json": json.dumps([val_id]),
            },
            "faste fakturaer",
        ),
        (
            AccrualSchedule,
            {
                "company_id": cid,
                "kind": "forskuddsbetalt_kostnad",
                "description": "Årslisens",
                "total_amount": Decimal("12000.00"),
                "result_account_number": "6810",
                "balance_account_number": "1700",
                "start_year": THIS_YEAR,
                "start_month": 1,
                "months": 12,
                "for_omklassifisering": False,
                "dimension_value_ids": [val_id],
            },
            "aktive periodiseringsplaner",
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

        if model_cls is AccrualSchedule:
            # Cancelling the accrual schedule unblocks deletion instead of trapping the user.
            async def _cancel(session: AsyncSession, pk: int = row_id) -> None:
                row = await session.scalar(select(AccrualSchedule).where(AccrualSchedule.id == pk))
                assert row is not None
                row.cancelled_at = utc_now()
                row.cancel_reason = "Avbrutt i test"

            in_app(client, _cancel)
        else:

            async def _drop(
                session: AsyncSession, cls: type[Any] = model_cls, pk: int = row_id
            ) -> None:
                row = await session.scalar(select(cls).where(cls.id == pk))
                assert row is not None
                await session.delete(row)

            in_app(client, _drop)

    # With all active references removed (and only a cancelled AccrualSchedule left), delete works.
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/dimensjonsverdier/{val_id}").status_code
        == 204
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/dimensjoner/{dim_id}").status_code == 204
    )


def test_kontoplan_delete_guards_active_non_fk_account_references(client: TestClient) -> None:
    """Deleting an account referenced by operational/accounting models returns 409."""
    company = signed_in_company(client)
    cid = int(company["id"])

    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Fakturakunde AS",
            "orgnr": "910000012",
            "address_line": "Storgata 2",
            "postal_code": "0150",
            "city": "Oslo",
        },
    ).json()

    created = add_account(client, cid, number="3095", description="Egen salgskonto")
    assert created.status_code == 201, created.text
    acc = next(a for a in created.json()["accounts"] if a["number"] == "3095")
    acc_id = int(acc["id"])

    async def _attach_accrual(session: AsyncSession) -> int:
        row = AccrualSchedule(
            company_id=cid,
            kind="uopptjent_inntekt",
            description="Forskuddsinntekt",
            total_amount=Decimal("6000.00"),
            result_account_number="3095",
            balance_account_number="2970",
            start_year=THIS_YEAR,
            start_month=1,
            months=6,
            for_omklassifisering=False,
        )
        session.add(row)
        await session.flush()
        return row.id

    async def _attach_coding_rule(session: AsyncSession) -> int:
        row = SupplierCodingRule(
            company_id=cid,
            priority=5,
            supplier_name_contains="Test",
            account_number="3095",
            tax_code="3",
        )
        session.add(row)
        await session.flush()
        return row.id

    async def _attach_loan(session: AsyncSession) -> int:
        row = CompanyLoan(
            company_id=cid,
            name="Testlån",
            lender_name="Banken",
            loan_type="banklan",
            repayment_type="annuitet",
            principal_amount=Decimal("50000.00"),
            annual_interest_rate=Decimal("0.050000"),
            start_date=date(THIS_YEAR, 1, 1),
            first_payment_date=date(THIS_YEAR, 2, 1),
            term_months=12,
            liability_account_number="3095",
            interest_account_number="8150",
        )
        session.add(row)
        await session.flush()
        return row.id

    async def _attach_asset(session: AsyncSession) -> int:
        row = FixedAsset(
            company_id=cid,
            description="Testmaskin",
            saldogruppe="d",
            acquired_on=date(THIS_YEAR, 1, 15),
            cost=Decimal("40000.00"),
            account_number="3095",
        )
        session.add(row)
        await session.flush()
        return row.id

    async def _attach_draft_invoice(session: AsyncSession) -> int:
        doc = SalesDocument(
            company_id=cid,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTKAST,
            party_id=int(customer["id"]),
            buyer_name="Fakturakunde AS",
            buyer_orgnr="910000012",
            seller_name=str(company["name"]),
            due_date=date(THIS_YEAR, 6, 30),
            lines=[
                SalesDocumentLine(
                    line_no=1,
                    description="Tjeneste",
                    quantity=Decimal("1"),
                    unit_price=Decimal("1000.00"),
                    tax_code="3",
                    tax_rate=Decimal("0.250000"),
                    income_account_number="3095",
                    net_amount=Decimal("1000.00"),
                    vat_amount=Decimal("250.00"),
                )
            ],
        )
        session.add(doc)
        await session.flush()
        return doc.id

    async def _attach_recurring(session: AsyncSession) -> int:
        row = RecurringInvoice(
            company_id=cid,
            party_id=int(customer["id"]),
            title="Fast faktura",
            interval=RecurringInterval.MAANEDLIG,
            next_issue_date=date(THIS_YEAR, 4, 1),
            payment_terms_days=14,
            lines_json=json.dumps(
                [
                    {
                        "description": "Abonnement",
                        "quantity": "1",
                        "unit_price": "1000.00",
                        "tax_code": "3",
                        "income_account_number": "3095",
                    }
                ]
            ),
        )
        session.add(row)
        await session.flush()
        return row.id

    async def _attach_product(session: AsyncSession) -> int:
        row = Product(
            company_id=cid,
            product_number="P-001",
            name="Konsulenttime",
            unit_price=Decimal("1000.00"),
            tax_code="3",
            sales_account_number="3095",
        )
        session.add(row)
        await session.flush()
        return row.id

    async def _attach_quote(session: AsyncSession) -> int:
        quote = Quote(
            company_id=cid,
            quote_number="T-2026-0001",
            kind=QuoteKind.TILBUD,
            buyer_name="Fakturakunde AS",
            issue_date=date(THIS_YEAR, 2, 1),
            valid_until=date(THIS_YEAR, 2, 1) + timedelta(days=14),
            lines=[
                QuoteLine(
                    company_id=cid,
                    line_no=1,
                    description="Tilbudslinje",
                    quantity=Decimal("1"),
                    unit_price=Decimal("1000.00"),
                    tax_code="3",
                    tax_rate=Decimal("0.250000"),
                    income_account_number="3095",
                    net_amount=Decimal("1000.00"),
                    vat_amount=Decimal("250.00"),
                )
            ],
        )
        session.add(quote)
        await session.flush()
        return quote.id

    async def _attach_budget(session: AsyncSession) -> int:
        budget = Budget(
            company_id=cid,
            financial_year=THIS_YEAR,
            scope_key="company",
            name="Driftsbudsjett",
            lines=[
                BudgetLine(
                    company_id=cid,
                    account_number="3095",
                    month=1,
                    amount=Decimal("10000.00"),
                )
            ],
        )
        session.add(budget)
        await session.flush()
        return budget.id

    async def _attach_security(session: AsyncSession) -> int:
        row = OwnedSecurity(
            company_id=cid,
            security_type="aksje",
            name="Testaksje AS",
            quantity=Decimal("10"),
            acquisition_cost=Decimal("1000.00"),
            account_code="3095",
        )
        session.add(row)
        await session.flush()
        return row.id

    scenarios: list[tuple[Any, type[Any], str]] = [
        (_attach_accrual, AccrualSchedule, "aktiv periodiseringsplan"),
        (_attach_coding_rule, SupplierCodingRule, "bokføringsregel"),
        (_attach_loan, CompanyLoan, "registrert lån"),
        (_attach_asset, FixedAsset, "driftsmiddel i anleggsregisteret"),
        (_attach_draft_invoice, SalesDocument, "faktura eller et fakturautkast"),
        (_attach_recurring, RecurringInvoice, "fast faktura"),
        (_attach_product, Product, "salgskonto på et produkt"),
        (_attach_quote, Quote, "tilbud"),
        (_attach_budget, Budget, "budsjett"),
        (_attach_security, OwnedSecurity, "verdipapir"),
    ]

    for attach_fn, model_cls, expected_phrase in scenarios:
        row_id = in_app(client, attach_fn)
        refused = write(client, "DELETE", f"/api/v1/companies/{cid}/kontoplan/{acc_id}")
        assert refused.status_code == 409, f"{model_cls.__name__}: {refused.text}"
        assert refused.json()["code"] == "account_in_use"
        assert expected_phrase in refused.json()["detail"]

        if model_cls is AccrualSchedule:

            async def _cancel_accrual(session: AsyncSession, pk: int = row_id) -> None:
                row = await session.scalar(select(AccrualSchedule).where(AccrualSchedule.id == pk))
                assert row is not None
                row.cancelled_at = utc_now()
                row.cancel_reason = "Avbrutt"

            in_app(client, _cancel_accrual)
        else:

            async def _drop_row(
                session: AsyncSession, cls: type[Any] = model_cls, pk: int = row_id
            ) -> None:
                row = await session.scalar(select(cls).where(cls.id == pk))
                assert row is not None
                await session.delete(row)

            in_app(client, _drop_row)

    # Once every active reference is gone, the unused account deletes cleanly.
    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/kontoplan/{acc_id}")
    assert deleted.status_code == 204, deleted.text


def test_out_of_range_integers_never_trigger_500_on_chart_dims_or_parties(
    client: TestClient,
) -> None:
    """Huge integer IDs, years, and offsets return clean 404/422 instead of int32/int64 500s."""
    company = signed_in_company(client)
    cid = int(company["id"])
    huge = 99_999_999_999_999_999_999  # Exceeds both PostgreSQL int32 and SQLite int64

    # Kontoplan year & account_id bounds
    for path in (
        f"/api/v1/companies/{cid}/kontoplan?aar={huge}",
        f"/api/v1/companies/{cid}/kontoplan/csv?aar={huge}",
    ):
        resp = client.get(path)
        assert resp.status_code == 422, f"{path}: {resp.text}"
        assert resp.json()["code"] == "period_outside_books"

    suggest_zero = client.get(
        f"/api/v1/companies/{cid}/kontoplan/forslag", params={"nummer": "6940", "aar": 0}
    )
    assert suggest_zero.status_code == 422

    for method, path, body in (
        ("PATCH", f"/api/v1/companies/{cid}/kontoplan/{huge}", {"description": "X"}),
        (
            "PUT",
            f"/api/v1/companies/{cid}/kontoplan/{huge}/gruppering",
            {"year": THIS_YEAR, "grouping_category": "NA", "grouping_code": "NA"},
        ),
        ("DELETE", f"/api/v1/companies/{cid}/kontoplan/{huge}", None),
    ):
        resp = write(client, method, path, json=body)
        assert resp.status_code == 404, f"{method} {path}: {resp.text}"
        assert resp.json()["code"] == "account_not_found"

    # Dimensions ID bounds
    for method, path, body in (
        ("PATCH", f"/api/v1/companies/{cid}/dimensjoner/{huge}", {"description": "X"}),
        ("DELETE", f"/api/v1/companies/{cid}/dimensjoner/{huge}", None),
        (
            "POST",
            f"/api/v1/companies/{cid}/dimensjoner/{huge}/verdier",
            {"value": "10", "description": "X"},
        ),
        ("PATCH", f"/api/v1/companies/{cid}/dimensjonsverdier/{huge}", {"description": "X"}),
        ("DELETE", f"/api/v1/companies/{cid}/dimensjonsverdier/{huge}", None),
    ):
        resp = write(client, method, path, json=body)
        assert resp.status_code == 404, f"{method} {path}: {resp.text}"
        assert resp.json()["code"] == "dimension_not_found"

    res_huge = client.get(f"/api/v1/companies/{cid}/dimensjoner/{huge}/resultat")
    assert res_huge.status_code == 404
    assert res_huge.json()["code"] == "dimension_not_found"

    async def _check_resolve_huge(session: AsyncSession) -> None:
        comp = await session.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        with pytest.raises(DimensionNotFoundError):
            await dimensions.resolve(session, company=comp, value_ids=[huge])

    in_app(client, _check_resolve_huge)

    # Parties offset, party_pk, and batch registerkontroll bounds
    bad_offset = client.get(f"/api/v1/companies/{cid}/parties", params={"offset": huge})
    assert bad_offset.status_code == 422

    for path in (
        f"/api/v1/companies/{cid}/parties/{huge}",
        f"/api/v1/companies/{cid}/parter/registerkontroll?party_pk={huge}",
    ):
        resp = client.get(path)
        assert resp.status_code == 404, f"{path}: {resp.text}"
        assert resp.json()["code"] == "party_not_found"

    patch_huge = write(
        client, "PATCH", f"/api/v1/companies/{cid}/parties/{huge}", json={"name": "X"}
    )
    assert patch_huge.status_code == 404
    assert patch_huge.json()["code"] == "party_not_found"

    batch_huge = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        json={"party_ids": [huge], "med_mva": False},
    )
    assert batch_huge.status_code == 200, batch_huge.text
    assert batch_huge.json()["results"] == []


def test_registerkontroll_customer_with_med_mva_does_not_emit_supplier_vat_warning(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Single and batch registerkontroll never raise supplier mval. § 8-1 warnings on customers."""
    parter_warnings.clear_cache()
    company = signed_in_company(client)
    cid = int(company["id"])

    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Liten Kunde AS", "orgnr": "971526920"},
    ).json()
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Liten Leverandør AS", "orgnr": "971526920"},
    ).json()

    async def fake_lookup(orgnr: str) -> brreg.RegisteredUnit:
        return brreg.RegisteredUnit(
            orgnr=orgnr,
            name="IKKE MVA-REGISTRERT AS",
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

    # Single check on customer with med_mva=true -> clean (matches batch check).
    single_cust = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"party_pk": customer["id"], "med_mva": "true"},
    )
    assert single_cust.status_code == 200, single_cust.text
    assert single_cust.json()["warnings"] == []
    assert single_cust.json()["register_status"] == "ok"

    # Single check on supplier with med_mva=true -> warns under mval. § 8-1.
    single_supp = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"party_pk": supplier["id"], "med_mva": "true"},
    )
    assert single_supp.status_code == 200, single_supp.text
    assert any(w["code"] == "ikke_mva_registrert" for w in single_supp.json()["warnings"])

    # Direct orgnr lookup without party_pk + med_mva=true still warns (prospective supplier check).
    direct = client.get(
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        params={"orgnr": "971526920", "med_mva": "true"},
    )
    assert direct.status_code == 200, direct.text
    assert any(w["code"] == "ikke_mva_registrert" for w in direct.json()["warnings"])

    # Batch check agrees on both customer (clean) and supplier (warning).
    batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parter/registerkontroll",
        json={"party_ids": [customer["id"], supplier["id"]], "med_mva": True},
    )
    assert batch.status_code == 200, batch.text
    by_pk = {row["party_pk"]: row for row in batch.json()["results"]}
    assert by_pk[customer["id"]]["warnings"] == []
    assert any(w["code"] == "ikke_mva_registrert" for w in by_pk[supplier["id"]]["warnings"])


def test_dead_kontohjelp_search_helpers_removed() -> None:
    """Unused pre-refactor helpers are gone from myntos.domain.kontohjelp.search."""
    for name in ("_field_forms", "_phrase_in_words", "_match_token_in_forms"):
        assert not hasattr(kontohjelp_search, name)
