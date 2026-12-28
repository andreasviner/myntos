"""Tests for MVA excluded-income diagnostics and external prior-turnover attestation.

Covers:
- Unit tests of :mod:`myntos.domain.mva.registration_diagnostics`:
  - Classification of ``IMPORT`` vouchers on ``3200``/``3220``/``3900``
    (``imported_non_taxable_account``), SAF-T code ``6`` (``tax_code_6``), and
    regular vouchers on ``3200``-``3999`` (``non_taxable_account``).
  - Sample cap (5 vouchers per bucket), deterministic sorting, NB/EN
    ``reclassify_hint`` copy (no em dashes or stress accents), and netting of
    cross-journal manual reclassifications (``Dr 3200 / Cr 3100``).
  - External prior-turnover rolling 12-month window boundaries, expiration, and
    historical ``?dato=`` queries.
- End-to-end API tests of ``GET /api/v1/companies/{id}/mva/registrering`` and
  ``PUT /api/v1/companies/{id}/mva/registrering/ekstern-omsetning``:
  - ``IMPORT`` vouchers on ``3200``/``3220`` and code ``6`` surfacing exact
    ``excluded_income_breakdown`` without ever silently reclassifying, plus
    clearing the bucket once explicitly reclassified via manual voucher.
  - Setting and clearing external prior turnover (via ``"0.00"`` and ``null``),
    keeping ``booked_taxable_turnover_12m`` separate from
    ``total_taxable_turnover_12m``, crossing 50 000 kr via ``booked + external``
    (including draft threshold warnings and crossing invoice attribution).
  - Automatic rolling 12-month expiration (``external_prior_turnover_expired``).
  - Validation rejections (negative amount, >2 decimals, missing/future/old
    ``as_of``, private person without orgnr, note >255 chars).
  - Statutory isolation: external prior turnover never enters ``/mva/termin``
    or ``/regnskap/saldobalanse``.
  - Role permissions, agent-key scope gating, and cross-company isolation.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.core.clock import oslo_today, utc_now
from myntos.domain.ledger.chart import (
    IMPORT_JOURNAL_DESCRIPTION,
    IMPORT_JOURNAL_ID,
    IMPORT_JOURNAL_TYPE,
)
from myntos.domain.ledger.models import (
    PRIVATE_ORG_FORM,
    Account,
    AccountType,
    Company,
    Journal,
    TaxCode,
    Transaction,
    TransactionLine,
)
from myntos.domain.mva.registration_diagnostics import (
    ExcludedIncomeReason,
    ExternalPriorTurnoverState,
    RevenueLineRow,
    build_excluded_income_breakdown,
    compute_turnover_and_crossing,
    evaluate_external_prior_turnover,
)
from tests.conftest import join_company, register, write
from tests.test_faktura_api import create_draft, issue, make_company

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


def _seed_posted_revenue_vouchers(
    database_url: str,
    *,
    company_id: int,
    entries: list[dict[str, Any]],
) -> list[tuple[int, str]]:
    """Seed posted GL vouchers (including ``IMPORT`` journal and custom accounts like ``3220``)."""

    async def _run() -> list[tuple[int, str]]:
        engine = create_async_engine(database_url)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        created: list[tuple[int, str]] = []
        try:
            async with factory() as db:
                bank_acc = await db.scalar(
                    select(Account).where(
                        Account.company_id == company_id,
                        Account.account_number == "1920",
                    )
                )
                assert bank_acc is not None

                for idx, entry in enumerate(entries, start=1):
                    j_code = str(entry["journal_code"])
                    journal = await db.scalar(
                        select(Journal).where(
                            Journal.company_id == company_id,
                            Journal.journal_id == j_code,
                        )
                    )
                    if journal is None:
                        journal = Journal(
                            company_id=company_id,
                            journal_id=j_code,
                            description=(
                                IMPORT_JOURNAL_DESCRIPTION
                                if j_code == IMPORT_JOURNAL_ID
                                else f"Journal {j_code}"
                            ),
                            journal_type=(
                                IMPORT_JOURNAL_TYPE if j_code == IMPORT_JOURNAL_ID else "diverse"
                            ),
                        )
                        db.add(journal)
                        await db.flush()

                    acc_num = str(entry["account_number"])
                    rev_acc = await db.scalar(
                        select(Account).where(
                            Account.company_id == company_id,
                            Account.account_number == acc_num,
                        )
                    )
                    if rev_acc is None:
                        rev_acc = Account(
                            company_id=company_id,
                            account_number=acc_num,
                            description=str(entry.get("account_name", f"Konto {acc_num}")),
                            account_type=AccountType.INNTEKT,
                        )
                        db.add(rev_acc)
                        await db.flush()

                    tax_code_id: int | None = None
                    raw_code = entry.get("tax_code")
                    if raw_code is not None:
                        tc = await db.scalar(
                            select(TaxCode).where(
                                TaxCode.company_id == company_id,
                                TaxCode.code == str(raw_code),
                            )
                        )
                        assert tc is not None, f"Missing tax code {raw_code}"
                        tax_code_id = tc.id

                    posting_date: date = entry["posting_date"]
                    amount = Decimal(str(entry["amount"]))
                    vno = str(entry.get("voucher_number", f"{j_code}-{idx:04d}"))
                    tx = Transaction(
                        journal_id=journal.id,
                        transaction_id=vno,
                        financial_year=posting_date.year,
                        period=posting_date.month,
                        transaction_date=posting_date,
                        gl_posting_date=posting_date,
                        description=str(entry.get("description", "Importert salg")),
                        posted_at=utc_now(),
                    )
                    db.add(tx)
                    await db.flush()
                    db.add_all(
                        [
                            TransactionLine(
                                transaction_pk=tx.id,
                                record_id="1",
                                account_id=bank_acc.id,
                                description="Bankinnskudd",
                                debit=amount,
                                credit=Decimal("0.00"),
                            ),
                            TransactionLine(
                                transaction_pk=tx.id,
                                record_id="2",
                                account_id=rev_acc.id,
                                description=str(entry.get("description", "Salg")),
                                debit=Decimal("0.00"),
                                credit=amount,
                                tax_code_id=tax_code_id,
                            ),
                        ]
                    )
                    created.append((tx.id, vno))

                await db.commit()
                return created
        finally:
            await engine.dispose()

    return asyncio.run(_run())


def _issue_agent_access_token(
    client: TestClient,
    company_id: int,
    *,
    scopes: list[str],
    name: str,
) -> str:
    """Enable agent access on ``company_id``, create a key, and exchange for a bearer token."""
    enable = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/agent-access",
        json={"enabled": True, "acknowledged": True},
    )
    assert enable.status_code == 200, enable.text
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": name, "scopes": scopes},
    )
    assert created.status_code == 201, created.text
    conn_key = created.json()["connection_key"]
    exchanged = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": conn_key},
    )
    assert exchanged.status_code == 200, exchanged.text
    token: str = exchanged.json()["access_token"]
    return token


# --- Unit tests: diagnostic breakdown & external prior-turnover logic -------------


def test_excluded_income_breakdown_classifies_import_code_6_and_regular_buckets() -> None:
    """Breakdown classifies IMPORT 3200/3220, code 6, and regular 3200-3999 accurately."""
    day = date(2026, 4, 15)
    rows = [
        RevenueLineRow(
            transaction_id=101,
            voucher_number="IMP-1",
            posting_date=day,
            account_number="3220",
            account_name="Salgsinntekt, avgiftsfri",
            journal_code=IMPORT_JOURNAL_ID,
            credit=Decimal("22000.00"),
            debit=Decimal("0.00"),
            tax_code=None,
        ),
        RevenueLineRow(
            transaction_id=102,
            voucher_number="IMP-2",
            posting_date=day,
            account_number="3220",
            account_name="Salgsinntekt, avgiftsfri",
            journal_code=IMPORT_JOURNAL_ID,
            credit=Decimal("18000.00"),
            debit=Decimal("0.00"),
            tax_code=None,
        ),
        RevenueLineRow(
            transaction_id=103,
            voucher_number="IMP-3",
            posting_date=day,
            account_number="3200",
            account_name="Salgsinntekt, unntatt avgiftsplikt",
            journal_code=IMPORT_JOURNAL_ID,
            credit=Decimal("15000.00"),
            debit=Decimal("0.00"),
            tax_code="0",
            standard_tax_code="0",
        ),
        RevenueLineRow(
            transaction_id=104,
            voucher_number="DIV-1",
            posting_date=day,
            account_number="3000",
            account_name="Salgsinntekt, avgiftspliktig",
            journal_code="DIV",
            credit=Decimal("12000.00"),
            debit=Decimal("0.00"),
            tax_code="6",
            standard_tax_code="6",
        ),
        RevenueLineRow(
            transaction_id=105,
            voucher_number="DIV-2",
            posting_date=day,
            account_number="3900",
            account_name="Annen driftsinntekt",
            journal_code="DIV",
            credit=Decimal("5000.00"),
            debit=Decimal("0.00"),
            tax_code=None,
        ),
    ]
    no_ext = ExternalPriorTurnoverState(
        amount=None,
        as_of=None,
        note=None,
        applied_amount=Decimal("0.00"),
        included=False,
        expired=False,
        disclaimer=None,
    )

    comp_nb = compute_turnover_and_crossing(
        rows, threshold=Decimal("50000.00"), external_state=no_ext, en=False
    )
    assert comp_nb.booked_taxable_turnover_12m == Decimal("0.00")
    assert comp_nb.total_taxable_turnover_12m == Decimal("0.00")
    assert comp_nb.excluded_income_12m == Decimal("72000.00")
    assert len(comp_nb.excluded_income_breakdown) == 4

    b0, b1, b2, b3 = comp_nb.excluded_income_breakdown
    assert b0.reason_code is ExcludedIncomeReason.IMPORTED_NON_TAXABLE_ACCOUNT
    assert b0.account_number == "3220"
    assert b0.journal_code == IMPORT_JOURNAL_ID
    assert b0.entry_count == 2
    assert b0.amount == Decimal("40000.00")
    assert b0.voucher_ids == (101, 102)
    assert b0.voucher_numbers == ("IMP-1", "IMP-2")
    assert "3220" in b0.reclassify_hint and "omposteres" in b0.reclassify_hint

    assert b1.reason_code is ExcludedIncomeReason.IMPORTED_NON_TAXABLE_ACCOUNT
    assert b1.account_number == "3200"
    assert b1.tax_code == "0"
    assert b1.amount == Decimal("15000.00")

    assert b2.reason_code is ExcludedIncomeReason.TAX_CODE_6
    assert b2.account_number == "3000"
    assert b2.tax_code == "6"
    assert b2.amount == Decimal("12000.00")

    assert b3.reason_code is ExcludedIncomeReason.NON_TAXABLE_ACCOUNT
    assert b3.account_number == "3900"
    assert b3.amount == Decimal("5000.00")

    # Norwegian copy invariant: no em dashes or stress accents.
    for bucket in comp_nb.excluded_income_breakdown:
        assert "\u2014" not in bucket.reclassify_hint
        assert "én" not in bucket.reclassify_hint.lower()
        assert "étt" not in bucket.reclassify_hint.lower()

    # English localization renders full English hints.
    comp_en = compute_turnover_and_crossing(
        rows, threshold=Decimal("50000.00"), external_state=no_ext, en=True
    )
    assert "reclassify" in comp_en.excluded_income_breakdown[0].reclassify_hint.lower()
    assert "VAT code 6" in comp_en.excluded_income_breakdown[2].reclassify_hint


def test_excluded_income_breakdown_caps_samples_and_nets_reclassifications() -> None:
    """Breakdown caps sample vouchers at 5 and drops buckets fully reclassified via DIV."""
    day = date(2026, 5, 1)
    many_imports = [
        RevenueLineRow(
            transaction_id=200 + i,
            voucher_number=f"IMP-{i}",
            posting_date=day,
            account_number="3220",
            account_name="Salgsinntekt, avgiftsfri",
            journal_code=IMPORT_JOURNAL_ID,
            credit=Decimal("3000.00"),
            debit=Decimal("0.00"),
            tax_code=None,
        )
        for i in range(1, 9)
    ]
    buckets = build_excluded_income_breakdown(many_imports)
    assert len(buckets) == 1
    assert buckets[0].entry_count == 8
    assert buckets[0].amount == Decimal("24000.00")
    assert len(buckets[0].voucher_ids) == 5
    assert len(buckets[0].voucher_numbers) == 5
    assert buckets[0].voucher_ids == (201, 202, 203, 204, 205)

    # Manual reclassification Dr 3220 24 000 / Cr 3100 24 000 nets the IMPORT bucket to 0.
    with_reclass = [
        *many_imports,
        RevenueLineRow(
            transaction_id=900,
            voucher_number="MAN-1",
            posting_date=day,
            account_number="3220",
            account_name="Salgsinntekt, avgiftsfri",
            journal_code="DIV",
            credit=Decimal("0.00"),
            debit=Decimal("24000.00"),
            tax_code=None,
        ),
        RevenueLineRow(
            transaction_id=900,
            voucher_number="MAN-1",
            posting_date=day,
            account_number="3100",
            account_name="Salgsinntekt, avgiftsfri",
            journal_code="DIV",
            credit=Decimal("24000.00"),
            debit=Decimal("0.00"),
            tax_code=None,
        ),
    ]
    no_ext = ExternalPriorTurnoverState(
        amount=None,
        as_of=None,
        note=None,
        applied_amount=Decimal("0.00"),
        included=False,
        expired=False,
        disclaimer=None,
    )
    comp = compute_turnover_and_crossing(
        with_reclass, threshold=Decimal("50000.00"), external_state=no_ext
    )
    assert comp.booked_taxable_turnover_12m == Decimal("24000.00")
    assert comp.excluded_income_12m == Decimal("0.00")
    assert comp.excluded_income_breakdown == ()


def test_evaluate_external_prior_turnover_window_edges() -> None:
    """Active inside [window_start, window_end], expired before start, 0 after end."""
    company = Company(
        organization_id=1,
        orgnr="912345678",
        name="Test AS",
        external_prior_turnover_amount=Decimal("32500.50"),
        external_prior_turnover_as_of=date(2025, 6, 1),
        external_prior_turnover_note="Tidligere regnskap jan-mai 2025",
    )

    # Exact oldest day inside rolling window -> active!
    active = evaluate_external_prior_turnover(
        company,
        window_start=date(2025, 6, 1),
        window_end=date(2026, 5, 31),
        threshold_amount=Decimal("50000.00"),
    )
    assert active.included is True
    assert active.expired is False
    assert active.applied_amount == Decimal("32500.50")
    assert active.disclaimer is not None
    assert "\u2014" not in active.disclaimer
    assert "MVA-meldingen" in active.disclaimer

    # One day after -> rolled outside 12m window -> expired & contributes 0.00!
    expired = evaluate_external_prior_turnover(
        company,
        window_start=date(2025, 6, 2),
        window_end=date(2026, 6, 1),
        threshold_amount=Decimal("50000.00"),
    )
    assert expired.included is False
    assert expired.expired is True
    assert expired.applied_amount == Decimal("0.00")
    assert expired.amount == Decimal("32500.50")
    assert expired.disclaimer is not None
    assert "\u2014" not in expired.disclaimer

    # Historical query whose window ends before external_prior_turnover_as_of -> 0.00, not expired.
    earlier = evaluate_external_prior_turnover(
        company,
        window_start=date(2024, 5, 2),
        window_end=date(2025, 5, 1),
        threshold_amount=Decimal("50000.00"),
        en=True,
    )
    assert earlier.included is False
    assert earlier.expired is False
    assert earlier.applied_amount == Decimal("0.00")
    assert earlier.disclaimer is not None
    assert "Skattemelding" in earlier.disclaimer


# --- API & DB end-to-end tests ----------------------------------------------------


def test_api_excluded_income_breakdown_import_3200_3220_code_6_and_manual_reclassification(
    client: TestClient,
    database_url: str,
) -> None:
    """IMPORT 3200/3220 and code 6 surface in breakdown and clear after explicit ompostering."""
    company = _unregistered_company(client)
    cid = company["id"]

    seeded = _seed_posted_revenue_vouchers(
        database_url,
        company_id=cid,
        entries=[
            {
                "journal_code": IMPORT_JOURNAL_ID,
                "account_number": "3220",
                "account_name": "Salgsinntekt, avgiftsfri",
                "amount": "20000.00",
                "posting_date": TODAY,
                "voucher_number": "IMP-3220-1",
            },
            {
                "journal_code": IMPORT_JOURNAL_ID,
                "account_number": "3220",
                "account_name": "Salgsinntekt, avgiftsfri",
                "amount": "15000.00",
                "posting_date": TODAY,
                "voucher_number": "IMP-3220-2",
            },
            {
                "journal_code": IMPORT_JOURNAL_ID,
                "account_number": "3200",
                "account_name": "Salgsinntekt, unntatt avgiftsplikt",
                "amount": "12000.00",
                "tax_code": "0",
                "posting_date": TODAY,
                "voucher_number": "IMP-3200-1",
            },
            {
                "journal_code": "DIV",
                "account_number": "3000",
                "amount": "8000.00",
                "tax_code": "6",
                "posting_date": TODAY,
                "voucher_number": "DIV-K6-1",
            },
            {
                "journal_code": "DIV",
                "account_number": "3900",
                "amount": "4000.00",
                "posting_date": TODAY,
                "voucher_number": "DIV-3900-1",
            },
        ],
    )

    resp_nb = client.get(f"/api/v1/companies/{cid}/mva/registrering")
    assert resp_nb.status_code == 200, resp_nb.text
    ov = resp_nb.json()
    assert ov["booked_taxable_turnover_12m"] == "0.00"
    assert ov["total_taxable_turnover_12m"] == "0.00"
    assert ov["rolling_12m_turnover"] == "0.00"
    assert ov["excluded_income_12m"] == "59000.00"
    assert ov["includes_external_prior_turnover"] is False

    breakdown = ov["excluded_income_breakdown"]
    assert len(breakdown) == 4
    assert breakdown[0]["reason_code"] == "imported_non_taxable_account"
    assert breakdown[0]["account_number"] == "3220"
    assert breakdown[0]["journal_code"] == "IMPORT"
    assert breakdown[0]["entry_count"] == 2
    assert breakdown[0]["amount"] == "35000.00"
    assert breakdown[0]["voucher_ids"] == [seeded[0][0], seeded[1][0]]
    assert breakdown[0]["voucher_numbers"] == ["IMP-3220-1", "IMP-3220-2"]
    assert "\u2014" not in breakdown[0]["reclassify_hint"]

    assert breakdown[1]["reason_code"] == "imported_non_taxable_account"
    assert breakdown[1]["account_number"] == "3200"
    assert breakdown[1]["amount"] == "12000.00"

    assert breakdown[2]["reason_code"] == "tax_code_6"
    assert breakdown[2]["account_number"] == "3000"
    assert breakdown[2]["tax_code"] == "6"
    assert breakdown[2]["amount"] == "8000.00"

    assert breakdown[3]["reason_code"] == "non_taxable_account"
    assert breakdown[3]["account_number"] == "3900"
    assert breakdown[3]["amount"] == "4000.00"

    # English Accept-Language returns English reclassify hints.
    resp_en = client.get(
        f"/api/v1/companies/{cid}/mva/registrering",
        headers={"Accept-Language": "en"},
    )
    assert resp_en.status_code == 200
    assert "reclassify" in resp_en.json()["excluded_income_breakdown"][0]["reclassify_hint"].lower()

    # Explicitly reclassify the imported 3220 sales (Dr 3220 / Cr 3100) via manual voucher.
    reclass = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": TODAY.isoformat(),
            "description": "Ompostering av importert avgiftspliktig omsetning",
            "explanation": "Flytter tidligere importerte salg fra 3220 til 3100",
            "lines": [
                {"account_number": "3220", "debit": "35000.00", "credit": "0.00"},
                {"account_number": "3100", "debit": "0.00", "credit": "35000.00"},
            ],
        },
    )
    assert reclass.status_code == 201, reclass.text

    after = client.get(f"/api/v1/companies/{cid}/mva/registrering").json()
    assert after["booked_taxable_turnover_12m"] == "35000.00"
    assert after["total_taxable_turnover_12m"] == "35000.00"
    assert after["excluded_income_12m"] == "24000.00"
    assert all(b["account_number"] != "3220" for b in after["excluded_income_breakdown"])
    assert sum(Decimal(b["amount"]) for b in after["excluded_income_breakdown"]) == Decimal(
        "24000.00"
    )


def test_api_external_prior_turnover_set_cross_50000_and_clear(client: TestClient) -> None:
    """External turnover combines with booked sales to cross 50 000 kr and clears cleanly."""
    company = _unregistered_company(client)
    cid = company["id"]
    as_of_prior = TODAY - timedelta(days=20)

    # 1. Record 35 000 kr external prior turnover from previous system.
    put_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/mva/registrering/ekstern-omsetning",
        json={
            "amount": "35000.00",
            "as_of": as_of_prior.isoformat(),
            "note": "Omsetning i tidligere regnskapsprogram jan-mai",
        },
    )
    assert put_res.status_code == 200, put_res.text
    ov1 = put_res.json()
    assert ov1["booked_taxable_turnover_12m"] == "0.00"
    assert ov1["external_prior_turnover_amount"] == "35000.00"
    assert ov1["external_prior_turnover_as_of"] == as_of_prior.isoformat()
    assert ov1["external_prior_turnover_note"] == "Omsetning i tidligere regnskapsprogram jan-mai"
    assert ov1["external_prior_turnover_applied"] == "35000.00"
    assert ov1["total_taxable_turnover_12m"] == "35000.00"
    assert ov1["rolling_12m_turnover"] == "35000.00"
    assert ov1["includes_external_prior_turnover"] is True
    assert ov1["external_prior_turnover_expired"] is False
    assert ov1["external_prior_turnover_disclaimer"] is not None
    assert "MVA-meldingen" in ov1["external_prior_turnover_disclaimer"]
    assert "Skattemeldingen" in ov1["external_prior_turnover_disclaimer"]
    assert "\u2014" not in ov1["external_prior_turnover_disclaimer"]
    assert ov1["remaining_amount"] == "15000.00"
    assert ov1["progress_percent"] == 70
    assert ov1["status"] == "under_grense"

    # 2. Book 15 000 kr in Myntos -> booked 15k + external 35k = exact 50 000 kr (not crossed yet!).
    _issue_zero_invoice(client, cid, amount="15000.00", delivery_date=TODAY)
    ov2 = client.get(f"/api/v1/companies/{cid}/mva/registrering").json()
    assert ov2["booked_taxable_turnover_12m"] == "15000.00"
    assert ov2["total_taxable_turnover_12m"] == "50000.00"
    assert ov2["rolling_12m_turnover"] == "50000.00"
    assert ov2["status"] == "naermer_seg"
    assert ov2["crossed_on"] is None

    # 3. Draft of 5 000 kr triggers draft_would_cross + /kontroll warning via booked + external.
    draft = create_draft(
        client,
        cid,
        delivery_date=TODAY.isoformat(),
        due_date=(TODAY + timedelta(days=14)).isoformat(),
        lines=[
            {
                "description": "Ekstra oppdrag",
                "quantity": "1",
                "unit_price": "5000.00",
                "tax_code": "0",
            }
        ],
    )
    ov_draft = client.get(f"/api/v1/companies/{cid}/mva/registrering").json()
    assert ov_draft["projected_with_drafts"] == "55000.00"
    assert ov_draft["draft_would_cross"] is True
    kontroll = client.get(f"/api/v1/companies/{cid}/faktura/{draft['id']}/kontroll").json()
    assert any(v["field"] == "vat_threshold" for v in kontroll)

    # 4. Issuing that 5 000 kr invoice crosses 50 000 kr and identifies it as crossing invoice!
    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    inv_body = issued.json()

    ov3 = client.get(f"/api/v1/companies/{cid}/mva/registrering").json()
    assert ov3["booked_taxable_turnover_12m"] == "20000.00"
    assert ov3["total_taxable_turnover_12m"] == "55000.00"
    assert ov3["rolling_12m_turnover"] == "55000.00"
    assert ov3["status"] == "passert"
    assert ov3["crossed_on"] == TODAY.isoformat()
    assert ov3["crossing_invoice_id"] == inv_body["id"]
    assert ov3["crossing_invoice_number"] == inv_body["document_number"]
    assert any(
        c["document_id"] == inv_body["id"] and c["is_crossing_invoice"]
        for c in ov3["etterfakturering_candidates"]
    )

    # 5. Clearing via amount="0.00" resets all external fields cleanly.
    clr_zero = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/mva/registrering/ekstern-omsetning",
        json={"amount": "0.00"},
    )
    assert clr_zero.status_code == 200, clr_zero.text
    ov4 = clr_zero.json()
    assert ov4["external_prior_turnover_amount"] is None
    assert ov4["external_prior_turnover_as_of"] is None
    assert ov4["external_prior_turnover_note"] is None
    assert ov4["external_prior_turnover_applied"] == "0.00"
    assert ov4["includes_external_prior_turnover"] is False
    assert ov4["external_prior_turnover_expired"] is False
    assert ov4["external_prior_turnover_disclaimer"] is None
    assert ov4["booked_taxable_turnover_12m"] == "20000.00"
    assert ov4["total_taxable_turnover_12m"] == "20000.00"
    assert ov4["status"] == "under_grense"
    assert ov4["crossed_on"] is None

    # 6. Set again and clear via amount=None (null).
    res_set = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/mva/registrering/ekstern-omsetning",
        json={"amount": "12000.00", "as_of": as_of_prior.isoformat()},
    )
    assert res_set.status_code == 200
    assert res_set.json()["includes_external_prior_turnover"] is True

    clr_null = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/mva/registrering/ekstern-omsetning",
        json={"amount": None},
    )
    assert clr_null.status_code == 200
    assert clr_null.json()["external_prior_turnover_amount"] is None
    assert clr_null.json()["includes_external_prior_turnover"] is False


def test_api_external_prior_turnover_rolling_12m_expiration(client: TestClient) -> None:
    """External prior turnover rolls off to 0.00 automatically once as_of < window_start."""
    prior_year = THIS_YEAR - 1
    company = _unregistered_company(client, first_financial_year=prior_year)
    cid = company["id"]
    ext_date = date(prior_year, 6, 1)

    res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/mva/registrering/ekstern-omsetning",
        json={
            "amount": "45000.00",
            "as_of": ext_date.isoformat(),
            "note": "Omsetning før bytte til Myntos",
        },
    )
    assert res.status_code == 200, res.text

    # Book 10 000 kr on May 15 of THIS_YEAR.
    r_sale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": date(THIS_YEAR, 5, 15).isoformat(),
            "description": "Salg i Myntos",
            "explanation": "Avgiftspliktig omsetning",
            "lines": [
                {"account_number": "1920", "debit": "10000.00", "credit": "0.00"},
                {"account_number": "3100", "debit": "0.00", "credit": "10000.00"},
            ],
        },
    )
    assert r_sale.status_code == 201, r_sale.text

    # Evaluated on May 31: window is [prior_year-06-01, THIS_YEAR-05-31] -> ACTIVE (55 000 kr).
    active_ov = client.get(
        f"/api/v1/companies/{cid}/mva/registrering",
        params={"dato": date(THIS_YEAR, 5, 31).isoformat()},
    ).json()
    assert active_ov["includes_external_prior_turnover"] is True
    assert active_ov["external_prior_turnover_expired"] is False
    assert active_ov["external_prior_turnover_applied"] == "45000.00"
    assert active_ov["booked_taxable_turnover_12m"] == "10000.00"
    assert active_ov["total_taxable_turnover_12m"] == "55000.00"
    assert active_ov["status"] == "passert"

    # Evaluated on June 1: window is [prior_year-06-02, THIS_YEAR-06-01] -> EXPIRED (10 000 kr).
    expired_ov = client.get(
        f"/api/v1/companies/{cid}/mva/registrering",
        params={"dato": date(THIS_YEAR, 6, 1).isoformat()},
    ).json()
    assert expired_ov["includes_external_prior_turnover"] is False
    assert expired_ov["external_prior_turnover_expired"] is True
    assert expired_ov["external_prior_turnover_amount"] == "45000.00"
    assert expired_ov["external_prior_turnover_applied"] == "0.00"
    assert expired_ov["booked_taxable_turnover_12m"] == "10000.00"
    assert expired_ov["total_taxable_turnover_12m"] == "10000.00"
    assert expired_ov["rolling_12m_turnover"] == "10000.00"
    assert expired_ov["status"] == "under_grense"
    assert expired_ov["crossed_on"] is None


def test_api_external_prior_turnover_validation_rejections(client: TestClient) -> None:
    """Negative amounts, >2 decimals, missing/future/old dates, long notes, and private fail."""
    company = _unregistered_company(client)
    cid = company["id"]
    url = f"/api/v1/companies/{cid}/mva/registrering/ekstern-omsetning"

    # Negative amount
    r_neg = write(client, "PUT", url, json={"amount": "-100.00", "as_of": TODAY.isoformat()})
    assert r_neg.status_code == 422
    assert r_neg.json()["code"] == "invalid_adjustment"

    # More than 2 decimal places
    r_scale = write(client, "PUT", url, json={"amount": "100.123", "as_of": TODAY.isoformat()})
    assert r_scale.status_code == 422
    assert r_scale.json()["code"] == "invalid_adjustment"

    # Missing as_of when amount > 0
    r_no_date = write(client, "PUT", url, json={"amount": "10000.00"})
    assert r_no_date.status_code == 422
    assert r_no_date.json()["code"] == "invalid_adjustment"

    # Future as_of beyond today
    future_day = (TODAY + timedelta(days=1)).isoformat()
    r_future = write(client, "PUT", url, json={"amount": "10000.00", "as_of": future_day})
    assert r_future.status_code == 422
    assert r_future.json()["code"] == "invalid_adjustment"

    # Implausibly old date (< 2000)
    r_old = write(client, "PUT", url, json={"amount": "10000.00", "as_of": "1999-12-31"})
    assert r_old.status_code == 422
    assert r_old.json()["code"] == "invalid_adjustment"

    # Note longer than 255 characters
    r_note = write(
        client,
        "PUT",
        url,
        json={"amount": "10000.00", "as_of": TODAY.isoformat(), "note": "a" * 256},
    )
    assert r_note.status_code == 422

    # Private individual without orgnr is rejected.
    priv_session = register(client, "privat-mva-ext@example.no")
    priv_org_id = priv_session["memberships"][0]["organization_id"]
    priv_res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": priv_org_id,
            "orgnr": None,
            "is_private": True,
            "name": "Kari Privat",
            "address_line": "Fjordveien 12",
            "postal_code": "0150",
            "city": "Oslo",
            "vat_registered": False,
            "in_foretaksregisteret": False,
            "organisation_form": PRIVATE_ORG_FORM,
            "first_financial_year": THIS_YEAR,
        },
    )
    assert priv_res.status_code == 201, priv_res.text
    priv_cid = priv_res.json()["id"]
    r_priv = write(
        client,
        "PUT",
        f"/api/v1/companies/{priv_cid}/mva/registrering/ekstern-omsetning",
        json={"amount": "15000.00", "as_of": TODAY.isoformat()},
    )
    assert r_priv.status_code == 422
    assert r_priv.json()["code"] == "invalid_adjustment"


def test_external_prior_turnover_never_enters_statutory_mva_melding_or_gl(
    client: TestClient,
) -> None:
    """User-attested external turnover must never contaminate MVA-melding or trial balance."""
    company = _unregistered_company(client)
    cid = company["id"]

    # Record 48 000 kr external prior turnover, then activate VAT registration.
    put_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/mva/registrering/ekstern-omsetning",
        json={
            "amount": "48000.00",
            "as_of": TODAY.isoformat(),
            "note": "Fra tidligere system",
        },
    )
    assert put_res.status_code == 200, put_res.text

    act = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/aktiver",
        json={"vat_registered_from": date(THIS_YEAR, 1, 1).isoformat()},
    )
    assert act.status_code == 200, act.text

    # Statutory MVA-melding must report 0.00 kr across every line and 0.00 diff!
    termin = ((TODAY.month - 1) // 2) + 1
    mva_res = client.get(
        f"/api/v1/companies/{cid}/mva/termin",
        params={"aar": THIS_YEAR, "termin": termin},
    )
    assert mva_res.status_code == 200, mva_res.text
    mva_body = mva_res.json()
    assert mva_body["lines"] == []
    assert Decimal(mva_body["fastsatt_merverdiavgift"]) == Decimal("0.00")
    assert Decimal(mva_body["reconciliation"]["difference"]) == Decimal("0.00")

    # Trial balance (saldobalanse) must contain zero revenue from external prior turnover!
    tb_res = client.get(
        f"/api/v1/companies/{cid}/regnskap/saldobalanse",
        params={"aar": THIS_YEAR},
    )
    assert tb_res.status_code == 200, tb_res.text
    tb_body = tb_res.json()
    rev_rows = [
        row
        for row in tb_body.get("rows", tb_body.get("accounts", []))
        if str(row.get("account_number", "")).startswith("3")
    ]
    for row in rev_rows:
        assert Decimal(str(row.get("closing_credit", "0.00"))) == Decimal("0.00")
        assert Decimal(str(row.get("closing_debit", "0.00"))) == Decimal("0.00")


def test_external_prior_turnover_permissions_agent_keys_and_company_isolation(
    client: TestClient,
) -> None:
    """Enforces LEDGER_WRITE, agent-key write scope, and strict cross-company isolation."""
    company_a = _unregistered_company(client, user_kwargs={"email": "owner-a@example.no"})
    cid_a = company_a["id"]
    url_a = f"/api/v1/companies/{cid_a}/mva/registrering/ekstern-omsetning"

    # Agent key with read-only scope is denied (403); agent key with write scope succeeds (200).
    read_token = _issue_agent_access_token(client, cid_a, scopes=["read"], name="ReadOnly")
    r_key_read = client.put(
        url_a,
        json={"amount": "10000.00", "as_of": TODAY.isoformat()},
        headers={"Authorization": f"Bearer {read_token}"},
    )
    assert r_key_read.status_code == 403

    write_token = _issue_agent_access_token(
        client, cid_a, scopes=["read", "write"], name="BookkeeperKey"
    )
    r_key_write = client.put(
        url_a,
        json={"amount": "18000.00", "as_of": TODAY.isoformat()},
        headers={"Authorization": f"Bearer {write_token}"},
    )
    assert r_key_write.status_code == 200, r_key_write.text
    assert r_key_write.json()["external_prior_turnover_amount"] == "18000.00"

    # Member (bokfører, has ledger:write) succeeds; viewer and ansatt get 403.
    join_company(client, cid_a, role="member", email="member-ext@example.no")
    r_member = write(
        client,
        "PUT",
        url_a,
        json={"amount": "22000.00", "as_of": TODAY.isoformat()},
    )
    assert r_member.status_code == 200, r_member.text
    assert r_member.json()["external_prior_turnover_amount"] == "22000.00"

    # Register a second company B under a different owner -> cannot reach A (404),
    # and A's external turnover never leaks into B.
    company_b = _unregistered_company(
        client, orgnr="910000012", user_kwargs={"email": "owner-b@example.no"}
    )
    cid_b = company_b["id"]

    r_cross = write(
        client,
        "PUT",
        url_a,
        json={"amount": "99999.00", "as_of": TODAY.isoformat()},
    )
    assert r_cross.status_code == 404

    ov_b = client.get(f"/api/v1/companies/{cid_b}/mva/registrering").json()
    assert ov_b["external_prior_turnover_amount"] is None
    assert ov_b["includes_external_prior_turnover"] is False
    assert ov_b["total_taxable_turnover_12m"] == "0.00"

    # Viewer and employee on company B are denied with 403.
    join_company(client, cid_b, role="viewer", email="viewer-ext@example.no")
    r_viewer = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid_b}/mva/registrering/ekstern-omsetning",
        json={"amount": "5000.00", "as_of": TODAY.isoformat()},
    )
    assert r_viewer.status_code == 403

    company_c = _unregistered_company(client, user_kwargs={"email": "owner-c@example.no"})
    cid_c = company_c["id"]
    join_company(client, cid_c, role="ansatt", email="ansatt-ext@example.no")
    r_emp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid_c}/mva/registrering/ekstern-omsetning",
        json={"amount": "5000.00", "as_of": TODAY.isoformat()},
    )
    assert r_emp.status_code == 403
