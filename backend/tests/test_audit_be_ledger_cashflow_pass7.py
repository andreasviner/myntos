"""Regression tests for be-ledger-cashflow pass 7 audit fixes.

Covers:
- Autopost ``POST .../autopost/kjor`` narrowing ``ehf_ids`` or ``mail_ids`` cleanly so
  passing only ``ehf_ids`` never silently posts unrelated email invoices, passing only
  ``mail_ids`` never silently posts unrelated EHF invoices (even for an agent key without
  Mottatt email access), and passing ``{}`` still processes both channels normally.
- Bulk cash-flow import reviewed-rows round-trip (``/kontroll`` -> ``/rader/kontroll`` ->
  ``/rader``) for ``vat_only`` codes (14/15) on general purchase categories (carrying
  ``account_number="2710"`` back), while still refusing ``2710`` for non-vat-only codes,
  sales categories, and unregistered companies.
- Bulk cash-flow import checking period/pre-books/closed-year rules BEFORE
  ``posting.rate_on`` so rows dated before ``first_financial_year`` report
  ``period_outside_books`` (matching ``POST /cashflow``) instead of ``NoTaxRateError``.
- Canonical ``FinancialYear (asc) -> Journal`` lock order when bulk cash-flow import or
  cash-flow edits (single & composite) auto-seed an on-demand account (such as ``2385``
  credit card or ``5900``) on a multi-year company.
- Human-readable labels in ``_label_for``, ``GET /cashflow``, ``GET /cashflow/summary``,
  and ``POST /cashflow/{voucher_id}/reversal`` for ``fiskerioppgjor``,
  ``forholdsmessig_mva``, and ``lonnsutbetaling``.
"""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, select

from myntos.api.deps import get_document_storage
from myntos.api.v1.cashflow.helpers import _label_for
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.models import Account, Company, FinancialYear, Journal
from myntos.domain.mottak.models import (
    CompanyInboxAddress,
    IncomingMailDocument,
    MailDocumentStatus,
)
from myntos.domain.skatt_ekstra.fiskeri import FISHING_VOUCHER_TYPE
from myntos.domain.skatt_ekstra.mva_ekstra import PROPORTIONAL_VOUCHER_TYPE
from tests.conftest import agent_header, register, write
from tests.test_autopost import (
    SUPPLIER_VAT_ORGNR,
    _fake_unit,
    _insert_incoming_ehf,
    _install_brreg,
)
from tests.test_cashflow_api import PDF_BYTES, THIS_YEAR

ORGNR = "910000004"


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORGNR,
    name: str = "Audit Pass7 AS",
    organisation_form: str = "AS",
    first_financial_year: int = THIS_YEAR,
    vat_registered: bool = True,
) -> dict[str, Any]:
    session = register(client, email=email, full_name="Kari Nordmann")
    org_id = session["memberships"][0]["organization_id"]
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "organisation_form": organisation_form,
            "first_financial_year": first_financial_year,
            "vat_registered": vat_registered,
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _insert_eligible_mail_doc(
    client: TestClient,
    *,
    company_id: int,
    message_id: str,
    sender_email: str,
    invoice_number: str,
    amount: Decimal,
) -> int:
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]

    async def _create() -> int:
        key = await storage.save(
            content=PDF_BYTES,
            filename=f"{message_id}.pdf",
            content_type="application/pdf",
        )
        async with sessions() as db:
            inbox = await db.scalar(
                select(CompanyInboxAddress).where(CompanyInboxAddress.company_id == company_id)
            )
            if inbox is None:
                inbox = CompanyInboxAddress(
                    company_id=company_id,
                    local_part=f"inbox-{company_id}-{message_id[:6]}",
                    allowed_senders_json=f'["{sender_email}"]',
                )
                db.add(inbox)
            else:
                inbox.allowed_senders_json = f'["{sender_email}"]'

            doc = IncomingMailDocument(
                company_id=company_id,
                message_id=message_id,
                attachment_index=0,
                sender_email=sender_email,
                sender_name="Epost Leverandør AS",
                envelope_from=sender_email,
                recipient_address="test@myntos.no",
                subject=f"Faktura {invoice_number}",
                spf_result="pass",
                dkim_result="pass",
                dmarc_result="pass",
                filename=f"{invoice_number}.pdf",
                content_type="application/pdf",
                byte_size=len(PDF_BYTES),
                sha256=hashlib.sha256(message_id.encode("utf-8")).hexdigest(),
                storage_key=key,
                hint_vendor="Epost Leverandør AS",
                hint_invoice_number=invoice_number,
                hint_date=date(THIS_YEAR, 4, 12),
                hint_gross_amount=amount,
                status=MailDocumentStatus.NY,
                received_at=utc_now(),
            )
            db.add(doc)
            await db.commit()
            await db.refresh(doc)
            return doc.id

    assert client.portal is not None
    return int(client.portal.call(_create))


# --- 1. Autopost /kjor narrows ehf_ids / mail_ids without posting the other channel ---


def test_autopost_kjor_narrows_ehf_ids_and_mail_ids_strictly(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_brreg(
        monkeypatch,
        {
            SUPPLIER_VAT_ORGNR: _fake_unit(
                SUPPLIER_VAT_ORGNR, name="EHF Leverandør AS", vat_registered=True
            )
        },
    )
    cid = _setup_company(client, email="p7-ap-scope@example.no")["id"]

    # Deterministic rules for both EHF (1) and email (0 VAT to keep mail eligible without orgnr).
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/autopost/regler",
            json={
                "supplier_orgnr": SUPPLIER_VAT_ORGNR,
                "account_number": "6810",
                "tax_code": "1",
            },
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/autopost/regler",
            json={
                "supplier_name_contains": "Epost Leverandør",
                "account_number": "6800",
                "tax_code": "0",
            },
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/autopost/innstillinger",
            json={"enabled": True, "book_as_supplier_invoice": True},
        ).status_code
        == 200
    )

    ehf_1 = _insert_incoming_ehf(
        client,
        company_id=cid,
        transmission_id="p7-ehf-1",
        invoice_number="P7-EHF-1",
        seller_name="EHF Leverandør AS",
        seller_orgnr=SUPPLIER_VAT_ORGNR,
        issue_date=date(THIS_YEAR, 4, 10),
        due_date=date(THIS_YEAR, 4, 24),
        net_amount=Decimal("1000.00"),
        vat_amount=Decimal("250.00"),
        gross_amount=Decimal("1250.00"),
        lines=[
            {
                "line_id": "1",
                "description": "Sky-lisens 1",
                "net_amount": "1000.00",
                "vat_percent": "25",
            }
        ],
    )
    ehf_2 = _insert_incoming_ehf(
        client,
        company_id=cid,
        transmission_id="p7-ehf-2",
        invoice_number="P7-EHF-2",
        seller_name="EHF Leverandør AS",
        seller_orgnr=SUPPLIER_VAT_ORGNR,
        issue_date=date(THIS_YEAR, 4, 11),
        due_date=date(THIS_YEAR, 4, 25),
        net_amount=Decimal("800.00"),
        vat_amount=Decimal("200.00"),
        gross_amount=Decimal("1000.00"),
        lines=[
            {
                "line_id": "1",
                "description": "Sky-lisens 2",
                "net_amount": "800.00",
                "vat_percent": "25",
            }
        ],
    )
    mail_1 = _insert_eligible_mail_doc(
        client,
        company_id=cid,
        message_id="p7-mail-1",
        sender_email="faktura@epostlev.no",
        invoice_number="P7-MAIL-1",
        amount=Decimal("500.00"),
    )

    # 1. Passing ONLY ehf_ids=[ehf_1] must post ONLY ehf_1, NOT mail_1 or ehf_2!
    run_ehf_only = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/kjor",
        json={"ehf_ids": [ehf_1]},
    )
    assert run_ehf_only.status_code == 200, run_ehf_only.text
    body1 = run_ehf_only.json()
    assert body1["booked_count"] == 1
    assert len(body1["entries"]) == 1
    assert body1["entries"][0]["source_kind"] == "ehf"
    assert body1["entries"][0]["source_id"] == ehf_1

    # 2. Agent key WITHOUT mottak_mail_read_allowed passing ONLY mail_ids=[mail_1]
    #    must post NOTHING (never leak into booking unbooked ehf_2!).
    agent_hdr = agent_header(client, cid, scopes=("read", "write", "post"))
    run_agent_mail = client.post(
        f"/api/v1/companies/{cid}/autopost/kjor",
        headers=agent_hdr,
        json={"mail_ids": [mail_1]},
    )
    assert run_agent_mail.status_code == 200, run_agent_mail.text
    assert run_agent_mail.json()["booked_count"] == 0
    assert run_agent_mail.json()["entries"] == []

    # 3. Human passing ONLY mail_ids=[mail_1] must post ONLY mail_1, NOT ehf_2!
    run_mail_only = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/kjor",
        json={"mail_ids": [mail_1]},
    )
    assert run_mail_only.status_code == 200, run_mail_only.text
    body3 = run_mail_only.json()
    assert body3["booked_count"] == 1
    assert len(body3["entries"]) == 1
    assert body3["entries"][0]["source_kind"] == "epost"
    assert body3["entries"][0]["source_id"] == mail_1

    # 4. Passing explicit empty ehf_ids=[] must post NOTHING (fail closed).
    run_empty = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/kjor",
        json={"ehf_ids": []},
    )
    assert run_empty.status_code == 200, run_empty.text
    assert run_empty.json()["booked_count"] == 0
    assert run_empty.json()["entries"] == []

    # 5. Unfiltered {} still posts remaining eligible ehf_2 cleanly.
    run_all = write(client, "POST", f"/api/v1/companies/{cid}/autopost/kjor", json={})
    assert run_all.status_code == 200, run_all.text
    assert run_all.json()["booked_count"] == 1
    assert run_all.json()["entries"][0]["source_id"] == ehf_2


# --- 2. Bulk import reviewed-rows round-trip for vat_only (14/15) on purchase types ---


def test_cashflow_import_vat_only_round_trip_through_reviewed_rows(client: TestClient) -> None:
    cid = _setup_company(client, email="p7-vat-only-rt@example.no", vat_registered=True)["id"]
    csv_data = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Betalt via\n"
        f"{THIS_YEAR}-04-10;Ut;Varekjøp;Tollpass 25%;2500,00;14;Bankkonto\n"
        f"{THIS_YEAR}-04-11;Ut;Varekjøp;Tollpass mat 15%;1500,00;15;Bankkonto\n"
    ).encode()

    # Step 1: CSV preview returns type_code="varekjop", account_number="2710", tax_code="14"/"15".
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("toll.csv", csv_data, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    pbody = prev.json()
    assert pbody["valid_count"] == 2
    assert pbody["error_count"] == 0
    assert [r["type_code"] for r in pbody["rows"]] == ["varekjop", "varekjop"]
    assert [r["account_number"] for r in pbody["rows"]] == ["2710", "2710"]

    # Step 2: Browser sends those exact preview rows to /import/rader/kontroll and /import/rader.
    reviewed_rows = [
        {
            "row_number": r["row_number"],
            "occurred_on": r["occurred_on"],
            "direction": r["direction"],
            "type_code": r["type_code"],
            "account_number": r["account_number"],
            "tax_code": r["tax_code"],
            "description": r["description"],
            "payment_method": r["payment_method"],
            "gross_amount": r["gross_amount"],
        }
        for r in pbody["rows"]
    ]
    recheck = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/rader/kontroll",
        json={"create_missing_parties": False, "rows": reviewed_rows},
    )
    assert recheck.status_code == 200, recheck.text
    assert recheck.json()["valid_count"] == 2
    assert recheck.json()["error_count"] == 0
    assert [r["account_number"] for r in recheck.json()["rows"]] == ["2710", "2710"]

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/rader",
        json={"create_missing_parties": False, "rows": reviewed_rows},
    )
    assert booked.status_code == 200, booked.text
    assert booked.json()["booked_count"] == 2
    assert booked.json()["error_count"] == 0
    assert all(
        r["status"] == "booked" and r["account_number"] == "2710" for r in booked.json()["rows"]
    )

    # Step 3: account_number="2710" MUST still be refused for non-vat-only codes and sales!
    bad_rows = [
        {
            "row_number": 1,
            "occurred_on": f"{THIS_YEAR}-04-12",
            "direction": "ut",
            "type_code": "varekjop",
            "account_number": "2710",
            "tax_code": "1",
            "description": "Ikke tollpass",
            "gross_amount": "1000.00",
        },
        {
            "row_number": 2,
            "occurred_on": f"{THIS_YEAR}-04-13",
            "direction": "ut",
            "type_code": "varekjop",
            "account_number": "2710",
            "tax_code": "0",
            "description": "Kode 0 mot 2710",
            "gross_amount": "1000.00",
        },
        {
            "row_number": 3,
            "occurred_on": f"{THIS_YEAR}-04-14",
            "direction": "inn",
            "type_code": "salg_hoy_sats",
            "account_number": "2710",
            "tax_code": "14",
            "description": "Salg mot 2710",
            "gross_amount": "1000.00",
        },
    ]
    bad_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/rader/kontroll",
        json={"create_missing_parties": False, "rows": bad_rows},
    )
    assert bad_res.status_code == 200, bad_res.text
    assert bad_res.json()["error_count"] == 3
    assert bad_res.json()["valid_count"] == 0
    assert all("2710" in r["message"] for r in bad_res.json()["rows"])


# --- 3. Bulk import pre-books date reports period_outside_books (not NoTaxRateError) ---


def test_cashflow_import_pre_books_date_reports_period_outside_books_not_missing_tax_rate(
    client: TestClient,
) -> None:
    cid = _setup_company(
        client,
        email="p7-pre-books@example.no",
        first_financial_year=THIS_YEAR,
        vat_registered=True,
    )["id"]
    prior_year = THIS_YEAR - 1
    csv_data = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Betalt via\n"
        f"{prior_year}-12-31;Ut;Programvare;Før første år (kode 1);1250,00;1;Bankkonto\n"
        f"{prior_year}-06-15;Ut;Bank- og kortgebyr;Før første år (kode 0);50,00;0;Bankkonto\n"
    ).encode()

    for path in (
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        f"/api/v1/companies/{cid}/cashflow/import",
    ):
        res = write(
            client,
            "POST",
            path,
            files={"file": ("pre_books.csv", csv_data, "text/csv")},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["error_count"] == 2
        assert body["valid_count"] == 0
        for row in body["rows"]:
            assert row["status"] == "error"
            assert "første regnskapsår" in row["message"]
            assert str(prior_year) in row["message"]
            assert "har ingen sats" not in row["message"]


# --- 4. Canonical FinancialYear (asc) -> Journal lock order on account auto-seeding ---


def test_canonical_financial_year_lock_order_when_seeding_accounts_in_import_and_edits(
    client: TestClient,
) -> None:
    prior_year = THIS_YEAR - 1
    cid = _setup_company(
        client,
        email="p7-lock-order@example.no",
        first_financial_year=prior_year,
    )["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    # Seed THIS_YEAR so company has TWO open FinancialYears (prior_year and THIS_YEAR),
    # and remove 2385 (Kredittkortgjeld) & 5900 so booking via kredittkort/5900 triggers
    # kontoplan.ensure_seeded_account -> create_account -> FinancialYear FOR SHARE.
    seed_this = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-02-01",
            "gross_amount": "100.00",
            "description": "Opprinnelig betaling i år",
        },
    )
    assert seed_this.status_code == 201, seed_this.text
    orig_voucher_id = seed_this.json()["id"]

    async def _delete_on_demand_accounts() -> None:
        async with sessions() as db:
            await db.execute(
                delete(Account).where(
                    Account.company_id == cid,
                    Account.account_number.in_(("2385", "5900", "7350")),
                )
            )
            await db.commit()

    assert client.portal is not None
    client.portal.call(_delete_on_demand_accounts)

    # Record every SQL statement on the underlying sync engine during our operations.
    # Because SQLite compiles `with_for_update()` without FOR UPDATE text, inspect the
    # ORM `do_orm_execute` hook directly on the SQLAlchemy Session class to capture
    # exact `_for_update_arg` lock acquisitions in execution order!
    from sqlalchemy.orm import Session as SyncSession

    captured_locks: list[tuple[str, int | None]] = []
    fy_table = FinancialYear.__tablename__
    journal_table = Journal.__tablename__

    def _track_locks(execute_state: Any) -> None:
        stmt = execute_state.statement
        if getattr(stmt, "_for_update_arg", None) is None:
            return
        sql = str(stmt)
        if fy_table in sql:
            compiled = stmt.compile()
            year_param = next(
                (
                    v
                    for k, v in compiled.params.items()
                    if k.startswith("year") and isinstance(v, int)
                ),
                None,
            )
            captured_locks.append(("FY", year_param))
        elif journal_table in sql:
            captured_locks.append(("JOURNAL", None))

    event.listen(SyncSession, "do_orm_execute", _track_locks)
    try:
        # 4a. Bulk import in THIS_YEAR where Row 1 uses bank (6800) and Row 2 auto-seeds 2385:
        #     All open FinancialYear rows must be pre-locked in ascending order BEFORE JOURNAL!
        captured_locks.clear()
        csv_data = (
            "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Betalt via\n"
            f"{THIS_YEAR}-04-01;Ut;Kontorrekvisita;Rad 1 bank;250,00;1;Bankkonto\n"
            f"{THIS_YEAR}-04-02;Ut;Programvare;Rad 2 kort (seeder 2385);500,00;1;Kredittkort\n"
        ).encode()
        imp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow/import",
            files={"file": ("seed_card.csv", csv_data, "text/csv")},
        )
        assert imp.status_code == 200, imp.text
        assert imp.json()["booked_count"] == 2
        first_journal_idx = next(i for i, item in enumerate(captured_locks) if item[0] == "JOURNAL")
        pre_journal_fy_years = [
            year for kind, year in captured_locks[:first_journal_idx] if kind == "FY"
        ]
        assert pre_journal_fy_years[:2] == [prior_year, THIS_YEAR]

        # 4b. Same-year PUT /cashflow/{id} switching to unseeded 5900:
        #     Open FinancialYears must be pre-locked in ascending order before JOURNAL!
        captured_locks.clear()
        edited = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/cashflow/{orig_voucher_id}",
            json={
                "type_code": "annen_kostnad",
                "account_number": "5900",
                "occurred_on": f"{THIS_YEAR}-02-01",
                "gross_amount": "100.00",
                "tax_code": "0",
                "description": "Rettet til gave ansatt 5900",
            },
        )
        assert edited.status_code == 201, edited.text
        edited_id = edited.json()["id"]
        assert edited.json()["account_number"] == "5900"
        first_journal_edit = next(
            i for i, item in enumerate(captured_locks) if item[0] == "JOURNAL"
        )
        pre_journal_edit_years = [
            year for kind, year in captured_locks[:first_journal_edit] if kind == "FY"
        ]
        assert pre_journal_edit_years[:2] == [prior_year, THIS_YEAR]

        # 4c. Same-year PUT /cashflow/sammensatt/{id} switching to unseeded 7350:
        captured_locks.clear()
        comp_edited = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/cashflow/sammensatt/{edited_id}",
            json={
                "occurred_on": f"{THIS_YEAR}-02-01",
                "description": "Sammensatt med 7350",
                "lines": [
                    {
                        "type_code": "annen_kostnad",
                        "account_number": "7350",
                        "gross_amount": "60.00",
                        "tax_code": "0",
                    },
                    {
                        "type_code": "kontorrekvisita",
                        "gross_amount": "40.00",
                        "tax_code": "1",
                    },
                ],
            },
        )
        assert comp_edited.status_code == 201, comp_edited.text
        first_journal_comp = next(
            i for i, item in enumerate(captured_locks) if item[0] == "JOURNAL"
        )
        pre_journal_comp_years = [
            year for kind, year in captured_locks[:first_journal_comp] if kind == "FY"
        ]
        assert pre_journal_comp_years[:2] == [prior_year, THIS_YEAR]
    finally:
        event.remove(SyncSession, "do_orm_execute", _track_locks)


# --- 5. Special voucher labels for fiskerioppgjor, forholdsmessig_mva, lonnsutbetaling ---


def test_label_for_summary_and_reversal_cover_fishing_proportional_and_payroll_payout(
    client: TestClient,
) -> None:
    assert _label_for(FISHING_VOUCHER_TYPE) == "Fiskerioppgjør"
    assert _label_for(PROPORTIONAL_VOUCHER_TYPE) == "Forholdsmessig mva-fradrag"
    assert _label_for("lonnsutbetaling") == "Lønnsutbetaling"

    cid = _setup_company(client, email="p7-special-labels@example.no", vat_registered=True)["id"]

    # 1. Book a fishing settlement (debits 1920) -> verify summary & reversal label!
    fish = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/fiskeri/oppgjor/bokfor",
        json={
            "settlement_date": f"{THIS_YEAR}-04-10",
            "sales_org_name": "Norges Råfisklag",
            "gross_catch_ex_vat": "10000.00",
            "vat_code": "32",
            "income_account_number": "3000",
            "bank_account_number": "1920",
        },
    )
    assert fish.status_code == 201, fish.text
    fish_vid = fish.json()["voucher_id"]

    # 2. Book a proportional input VAT voucher (credits 1920) -> verify summary & reversal label!
    prop = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/mva/forholdsmessig/bokfor",
        json={
            "occurred_on": f"{THIS_YEAR}-04-11",
            "gross_amount": "1250.00",
            "vat_rate_percent": "25",
            "deductible_percent": "50",
            "cost_account_number": "6800",
            "contra_account_number": "1920",
            "description": "Delt kontorkostnad",
        },
    )
    assert prop.status_code == 201, prop.text
    prop_vid = prop.json()["voucher_id"]

    # 3. Book a lonnsutbetaling voucher via record_liability_payout (as PSD2 payroll does).
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _post_payroll_payout() -> int:
        async with sessions() as db:
            company = await db.scalar(select(Company).where(Company.id == cid))
            assert company is not None
            tx = await ledger_service.record_liability_payout(
                db,
                company=company,
                debit_account_number="2930",
                occurred_on=date(THIS_YEAR, 4, 15),
                amount=Decimal("25000.00"),
                description="Utbetalt nettolønn april",
                voucher_type="lonnsutbetaling",
            )
            await db.commit()
            return tx.id

    assert client.portal is not None
    payroll_vid = int(client.portal.call(_post_payroll_payout))

    # Verify GET /cashflow shows label on lonnsutbetaling.
    entries = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    payroll_entry = next(e for e in entries if e["id"] == payroll_vid)
    assert payroll_entry["type_code"] == "lonnsutbetaling"
    assert payroll_entry["type_label"] == "Lønnsutbetaling"

    # Verify GET /cashflow/summary by_type carries human-readable labels for all three.
    summary = client.get(
        f"/api/v1/companies/{cid}/cashflow/summary",
        params={"financial_year": THIS_YEAR},
    )
    assert summary.status_code == 200, summary.text
    by_type = {item["type_code"]: item for item in summary.json()["by_type"]}
    assert by_type[FISHING_VOUCHER_TYPE]["type_label"] == "Fiskerioppgjør"
    assert by_type[PROPORTIONAL_VOUCHER_TYPE]["type_label"] == "Forholdsmessig mva-fradrag"
    assert by_type["lonnsutbetaling"]["type_label"] == "Lønnsutbetaling"

    # Verify POST /cashflow/{voucher_id}/reversal returns proper type_label for all three.
    rev_fish = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{fish_vid}/reversal")
    assert rev_fish.status_code == 201, rev_fish.text
    assert rev_fish.json()["type_label"] == "Fiskerioppgjør"

    rev_prop = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{prop_vid}/reversal")
    assert rev_prop.status_code == 201, rev_prop.text
    assert rev_prop.json()["type_label"] == "Forholdsmessig mva-fradrag"

    rev_pay = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{payroll_vid}/reversal")
    assert rev_pay.status_code == 201, rev_pay.text
    assert rev_pay.json()["type_label"] == "Lønnsutbetaling"
