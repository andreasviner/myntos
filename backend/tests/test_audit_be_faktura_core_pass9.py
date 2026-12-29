"""Pass 9 regression tests for ``be-faktura-core`` audit fixes.

Covers:
1. ``totals.nok_restatement`` never absorbs FX rounding øre onto a zero-basis
   VAT bucket (such as a 0.00-price free line or 100 %-discounted bucket), so
   issuing low-unit-value FX invoices produces a balanced ``SALG`` voucher.
2. Deactivated class-3 income accounts are rejected with 409 ``inactive_account``
   on draft creation/update, issue, and redate (and surfaced as blocking on
   redate preview), while partial credit notes on historical invoices keep
   working after an account is deactivated.
3. Canonical lock order before ``FinancialYear`` locks: ``issue()``, partial
   ``credit_note()``, and ``change_issue_date()`` pre-seed optional chart
   accounts (``3200``, plus ``8060``/``8160`` for paid FX redates; handoff
   from ``be-faktura-portal-recurring`` pass 7) strictly before locking
   ``FinancialYear`` rows.
4. Redating an issued invoice created from a quote re-points
   ``Quote.converted_invoice_id`` from the credited original to the replacement.
"""

from __future__ import annotations

import contextlib
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from myntos.db.session import get_session
from myntos.domain.faktura import totals
from myntos.domain.faktura.models import InvoiceStatus, SalesDocumentLine
from myntos.domain.faktura.vat import VatCategory
from myntos.domain.ledger import kontoplan
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import EXEMPT_SALES_ACCOUNT, FX_GAIN_ACCOUNT, FX_LOSS_ACCOUNT
from myntos.domain.ledger.models import Account, AccountGrouping
from myntos.integrations import norgesbank
from tests.conftest import write
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_faktura_domain import make_document


def _delete_accounts(client: TestClient, company_id: int, numbers: tuple[str, ...]) -> None:
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def _drop() -> None:
        gen = override()
        session = await gen.__anext__()
        try:
            acc_ids = list(
                await session.scalars(
                    select(Account.id).where(
                        Account.company_id == company_id,
                        Account.account_number.in_(numbers),
                    )
                )
            )
            if acc_ids:
                await session.execute(
                    delete(AccountGrouping).where(AccountGrouping.account_id.in_(acc_ids))
                )
                await session.execute(delete(Account).where(Account.id.in_(acc_ids)))
                await session.commit()
        finally:
            with contextlib.suppress(StopAsyncIteration):
                await gen.__anext__()

    assert client.portal is not None
    client.portal.call(_drop)


def _create_income_account(client: TestClient, company_id: int, number: str = "3050") -> int:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/kontoplan",
        json={
            "number": number,
            "description": "Konsulentinntekter spesial",
            "account_type": "inntekt",
        },
    )
    assert res.status_code == 201, res.text
    created = next(acc for acc in res.json()["accounts"] if acc["number"] == number)
    return int(created["id"])


def _set_account_active(
    client: TestClient, company_id: int, account_id: int, *, active: bool
) -> None:
    res = write(
        client,
        "PATCH",
        f"/api/v1/companies/{company_id}/kontoplan/{account_id}",
        json={"is_active": active},
    )
    assert res.status_code == 200, res.text


def test_fx_nok_restatement_never_absorbs_rounding_ore_into_zero_basis_bucket(
    client: TestClient,
) -> None:
    """Zero-basis buckets never absorb FX rounding øre and issue posts a balanced voucher."""
    doc = make_document(
        status=InvoiceStatus.UTSTEDT,
        currency_code="KRW",
        exchange_rate=Decimal("0.00800000"),
        lines=[
            SalesDocumentLine(
                line_no=1,
                description="Gratis tillegg",
                quantity=Decimal("1"),
                unit_code="EA",
                unit_price=Decimal("0.00"),
                discount_rate=Decimal("0"),
                tax_code="6",
                tax_rate=Decimal("0.00"),
                income_account_number="3200",
                net_amount=Decimal("0.00"),
                vat_amount=Decimal("0.00"),
            ),
            SalesDocumentLine(
                line_no=2,
                description="Liten avgiftspliktig vare",
                quantity=Decimal("1"),
                unit_code="EA",
                unit_price=Decimal("0.50"),
                discount_rate=Decimal("0"),
                tax_code="3",
                tax_rate=Decimal("0.25"),
                income_account_number="3000",
                net_amount=Decimal("0.50"),
                vat_amount=Decimal("0.13"),
            ),
        ],
    )
    restated = totals.nok_restatement(doc)
    assert restated is not None
    assert restated.payable_nok == Decimal("0.01")
    by_cat = {sub.category: sub for sub in restated.subtotals}
    assert by_cat[VatCategory.EXEMPT].taxable_amount_nok == Decimal("0.00")
    assert by_cat[VatCategory.STANDARD].taxable_amount_nok == Decimal("0.01")

    # End-to-end API issue must succeed and post a balanced 0.01 NOK voucher on 3000.
    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(
        client,
        cid,
        buyer_country="KR",
        buyer_orgnr=None,
        currency_code="KRW",
        exchange_rate="0.008",
        lines=[
            {
                "description": "Gratis tillegg",
                "quantity": "1",
                "unit_price": "0.00",
                "tax_code": "6",
            },
            {
                "description": "Liten avgiftspliktig vare",
                "quantity": "1",
                "unit_price": "0.50",
                "tax_code": "3",
            },
        ],
    )
    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    body = issued.json()
    assert Decimal(body["gross_total_nok"]) == Decimal("0.01")
    assert body["voucher_id"] is not None


def test_deactivated_income_account_blocked_on_draft_issue_and_redate_but_credit_note_allowed(
    client: TestClient,
) -> None:
    """Deactivated income accounts cannot receive new invoice postings; partial credits work."""
    company = signed_in_company(client)
    cid = company["id"]
    acc_id = _create_income_account(client, cid, "3050")
    _set_account_active(client, cid, acc_id, active=False)

    # 1. Creating a draft explicitly targeting a deactivated revenue account is refused (409).
    bad_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        headers={"Accept-Language": "en"},
        json={
            "buyer_name": "Kunde AS",
            "buyer_orgnr": "915933149",
            "buyer_address_line": "Storgata 1",
            "buyer_postal_code": "0155",
            "buyer_city": "Oslo",
            "delivery_date": date.today().isoformat(),
            "delivery_place": "Oslo",
            "lines": [
                {
                    "description": "Tjeneste",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                    "income_account_number": "3050",
                }
            ],
        },
    )
    assert bad_draft.status_code == 409, bad_draft.text
    assert bad_draft.json()["code"] == "inactive_account"
    assert "3050" in bad_draft.json()["detail"]
    assert "deactivated" in bad_draft.json()["detail"].lower()

    # 2. Create draft while active, deactivate before issue -> issue refuses cleanly.
    _set_account_active(client, cid, acc_id, active=True)
    draft = create_draft(
        client,
        cid,
        lines=[
            {
                "description": "Tjeneste",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
                "income_account_number": "3050",
            }
        ],
    )
    next_before = client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer").json()[
        "document_number"
    ]
    _set_account_active(client, cid, acc_id, active=False)

    refused_issue = issue(client, cid, draft["id"])
    assert refused_issue.status_code == 409, refused_issue.text
    assert refused_issue.json()["code"] == "inactive_account"
    assert (
        client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer").json()["document_number"]
        == next_before
    )

    # 3. Reactivate, issue, deactivate: redate blocks, partial credit still succeeds.
    _set_account_active(client, cid, acc_id, active=True)
    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    doc_id = issued.json()["id"]
    orig_issue_date = date.fromisoformat(issued.json()["issue_date"])
    new_issue_date = (orig_issue_date - timedelta(days=1)).isoformat()

    _set_account_active(client, cid, acc_id, active=False)

    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{doc_id}/endre-dato/forhandsvis",
        json={"issue_date": new_issue_date},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["can_proceed"] is False
    assert any(
        "3050" in item["message"] and item["severity"] == "blokkerende"
        for item in preview.json()["blocking"]
    )

    redate = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{doc_id}/endre-dato",
        json={"issue_date": new_issue_date},
    )
    assert redate.status_code == 409, redate.text
    assert redate.json()["code"] == "inactive_account"

    # Partial credit note on the historical invoice must still succeed.
    partial_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{doc_id}/kreditnota",
        json={
            "note": "Delkreditering etter deaktivering av 3050",
            "lines": [
                {
                    "description": "Prisavslag",
                    "quantity": "1",
                    "unit_price": "400.00",
                    "tax_code": "3",
                    "income_account_number": "3050",
                }
            ],
        },
    )
    assert partial_cn.status_code == 201, partial_cn.text
    assert partial_cn.json()["document_type"] == "kreditnota"
    assert partial_cn.json()["lines"][0]["income_account_number"] == "3050"


def test_optional_accounts_seeded_strictly_before_financial_year_locks(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """issue(), partial credit_note(), and paid FX redate seed 3200/8060/8160 before FY locks."""
    company = signed_in_company(client)
    cid = company["id"]
    today = date.today()
    yesterday = today - timedelta(days=1)

    events: list[tuple[str, Any]] = []
    real_create = kontoplan.create_account
    real_ensure_fy = ledger_service.ensure_financial_year

    async def _tracked_create(db: Any, *, company: Any, number: str, **kwargs: Any) -> Any:
        events.append(("create_account", number))
        return await real_create(db, company=company, number=number, **kwargs)

    async def _tracked_fy(db: Any, company: Any, year: int, *, on: date | None = None) -> Any:
        events.append(("fy", year))
        return await real_ensure_fy(db, company, year, on=on)

    monkeypatch.setattr(kontoplan, "create_account", _tracked_create)
    monkeypatch.setattr(ledger_service, "ensure_financial_year", _tracked_fy)

    # 1. issue() with tax_code="6" (default account 3200) on legacy company missing 3200.
    _delete_accounts(client, cid, (EXEMPT_SALES_ACCOUNT,))
    exempt_draft = create_draft(
        client,
        cid,
        lines=[
            {
                "description": "Undervisning unntatt mva",
                "quantity": "1",
                "unit_price": "2000.00",
                "tax_code": "6",
            }
        ],
    )
    events.clear()
    exempt_issued = issue(client, cid, exempt_draft["id"])
    assert exempt_issued.status_code == 201, exempt_issued.text
    first_fy_idx = next(i for i, (kind, _) in enumerate(events) if kind == "fy")
    seed_indices = [
        i for i, (kind, num) in enumerate(events) if kind == "create_account" and num == "3200"
    ]
    assert seed_indices and max(seed_indices) < first_fy_idx, events

    # 2. Paid FX invoice redate on a legacy company missing 8060 & 8160 (handoff).
    fx_draft = create_draft(
        client,
        cid,
        buyer_country="DE",
        buyer_orgnr=None,
        currency_code="EUR",
        exchange_rate="11.5000",
        exchange_rate_date=today.isoformat(),
        lines=[
            {
                "description": "Eksporttjeneste",
                "quantity": "1",
                "unit_price": "100.00",
                "tax_code": "52",
            }
        ],
    )
    fx_issued = issue(client, cid, fx_draft["id"])
    assert fx_issued.status_code == 201, fx_issued.text
    fx_doc_id = fx_issued.json()["id"]

    # Register a EUR payment so redate executes transfer_payments_between_invoices.
    pay_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{fx_doc_id}/innbetalinger",
        json={
            "paid_on": today.isoformat(),
            "paid_nok": "1150.00",
            "settled_foreign_amount": "100.00",
        },
    )
    assert pay_res.status_code == 201, pay_res.text

    # Remove 8060 & 8160 (legacy company simulation) and return a different FX rate on redate.
    _delete_accounts(client, cid, (FX_GAIN_ACCOUNT, FX_LOSS_ACCOUNT))

    async def _fake_nb_rate(currency: str, *, on: date) -> norgesbank.Rate:
        return norgesbank.Rate(
            currency_code=currency,
            quoted_on=on,
            kroner_per_unit=Decimal("11.8000"),
        )

    monkeypatch.setattr(norgesbank, "rate_for", _fake_nb_rate)

    events.clear()
    redate_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{fx_doc_id}/endre-dato",
        json={"issue_date": yesterday.isoformat()},
    )
    assert redate_res.status_code == 201, redate_res.text
    assert redate_res.json()["payment_transfer_voucher_id"] is not None
    first_fy_idx = next(i for i, (kind, _) in enumerate(events) if kind == "fy")
    fx_seeds = [
        (i, num)
        for i, (kind, num) in enumerate(events)
        if kind == "create_account" and num in (FX_GAIN_ACCOUNT, FX_LOSS_ACCOUNT)
    ]
    assert {num for _, num in fx_seeds} == {FX_GAIN_ACCOUNT, FX_LOSS_ACCOUNT}, events
    assert all(i < first_fy_idx for i, _ in fx_seeds), events

    # 3. Partial credit_note() using tax_code="6" (default 3200) on a company missing 3200
    #    (using an invoice originally issued on 3100 with tax_code="6" so 3200 can be absent).
    company2 = signed_in_company(client, email="kari2@example.no")
    cid2 = company2["id"]
    mixed_draft = create_draft(
        client,
        cid2,
        lines=[
            {
                "description": "Unntatt omsetning",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "6",
                "income_account_number": "3100",
            }
        ],
    )
    mixed_issued = issue(client, cid2, mixed_draft["id"])
    assert mixed_issued.status_code == 201, mixed_issued.text
    _delete_accounts(client, cid2, (EXEMPT_SALES_ACCOUNT,))
    events.clear()
    partial_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid2}/faktura/{mixed_issued.json()['id']}/kreditnota",
        json={
            "lines": [
                {
                    "description": "Delvis kreditering unntatt omsetning",
                    "quantity": "1",
                    "unit_price": "500.00",
                    "tax_code": "6",
                }
            ]
        },
    )
    assert partial_cn.status_code == 201, partial_cn.text
    first_fy_idx = next(i for i, (kind, _) in enumerate(events) if kind == "fy")
    cn_seeds = [
        i for i, (kind, num) in enumerate(events) if kind == "create_account" and num == "3200"
    ]
    assert cn_seeds and max(cn_seeds) < first_fy_idx, events


def test_redate_repoints_quote_converted_invoice_id_to_replacement(client: TestClient) -> None:
    """Redating an invoice converted from a quote updates Quote.converted_invoice_id."""
    company = signed_in_company(client)
    cid = company["id"]
    today = date.today()
    yesterday = today - timedelta(days=1)

    party_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Tilbudskunde AS",
            "orgnr": "915933149",
            "address_line": "Strandgata 5",
            "postal_code": "5013",
            "city": "Bergen",
        },
    )
    assert party_res.status_code == 201, party_res.text
    party_id = party_res.json()["id"]

    quote_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "party_id": party_id,
            "title": "Årsavtale rådgivning",
            "issue_date": today.isoformat(),
            "valid_until": (today + timedelta(days=14)).isoformat(),
            "lines": [
                {
                    "description": "Rådgivning",
                    "quantity": "10",
                    "unit_price": "1200.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert quote_res.status_code == 201, quote_res.text
    quote_id = quote_res.json()["id"]

    convert_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud/{quote_id}/til-faktura",
        json={
            "delivery_date": today.isoformat(),
            "delivery_place": "Bergen",
        },
    )
    assert convert_res.status_code == 201, convert_res.text
    orig_doc_id = convert_res.json()["invoice_id"]

    patch_res = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{orig_doc_id}",
        json={"delivery_date": today.isoformat(), "delivery_place": "Bergen"},
    )
    assert patch_res.status_code == 200, patch_res.text

    issued = issue(client, cid, orig_doc_id)
    assert issued.status_code == 201, issued.text

    before_quote = client.get(f"/api/v1/companies/{cid}/tilbud/{quote_id}")
    assert before_quote.status_code == 200, before_quote.text
    assert before_quote.json()["converted_invoice_id"] == orig_doc_id

    redate = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{orig_doc_id}/endre-dato",
        json={"issue_date": yesterday.isoformat()},
    )
    assert redate.status_code == 201, redate.text
    replacement_id = redate.json()["replacement"]["id"]
    assert replacement_id != orig_doc_id

    after_quote = client.get(f"/api/v1/companies/{cid}/tilbud/{quote_id}")
    assert after_quote.status_code == 200, after_quote.text
    assert after_quote.json()["converted_invoice_id"] == replacement_id
