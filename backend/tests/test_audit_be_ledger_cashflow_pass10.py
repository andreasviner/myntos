"""Regression tests for be-ledger-cashflow pass 10 audit fixes.

Covers:
- Bulk cash-flow import party matching never silently merging distinct legal
  entities that share a name but carry different ``orgnr`` values (both against
  existing DB parties and within the same import batch, across preview and
  booking, and for subledger 2400 checks), while still matching orgnr-less
  existing parties and omitted-orgnr follow-up rows.
- Strict 422 rejection of NUL bytes (``\\x00``) on cash-flow, composite, and
  autopost rule request schemas (preventing empty stripped voucher descriptions,
  bogus NUL-only rule matchers, and PostgreSQL ``CharacterNotInRepertoireError``
  500s on ``WHERE``/``INSERT`` binds), plus NUL sanitization on ``GET /cashflow``
  ``sok`` search queries.
- ``_prelock_edit_financial_years`` including ``Transaction.transaction_date``
  alongside ``Transaction.gl_posting_date`` so editing a voucher whose
  transaction and posting dates span years locks all ``FinancialYear`` rows in
  strict ascending order before ``Journal FOR UPDATE``.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session as SyncSession

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.domain.ledger.models import FinancialYear, Journal, Transaction
from tests.conftest import register, write
from tests.test_cashflow_api import THIS_YEAR

ORGNR_A = "910000004"
ORGNR_B = "910000012"
ORGNR_C = "910000020"


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORGNR_A,
    name: str = "Audit Pass10 AS",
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


# --- 1. Bulk import party matching with conflicting orgnr ----------------------------


def test_cashflow_import_does_not_merge_distinct_orgnrs_with_same_name(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p10-orgnr-existing@example.no")["id"]

    # Existing supplier "Nordic Consulting AS" registered under ORGNR_A.
    created_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Nordic Consulting AS", "orgnr": ORGNR_A},
    )
    assert created_a.status_code == 201, created_a.text
    party_a_id = created_a.json()["id"]

    csv_data = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Motpart;Orgnr;Betalt via\n"
        f"{THIS_YEAR}-05-10;Ut;Programvare;Faktura ny enhet;1250,00;1;"
        f"Nordic Consulting AS;{ORGNR_B};Bankkonto\n"
        f"{THIS_YEAR}-05-11;Ut;leverandorgjeld_oppgjor;Oppgjør ny enhet;500,00;0;"
        f"Nordic Consulting AS;{ORGNR_B};Bankkonto\n"
    ).encode()

    # 1a. create_missing_parties=False must NOT match ORGNR_A (and must refuse 2400 row).
    prev_no_create = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll?create_missing_parties=false",
        files={"file": ("conflict.csv", csv_data, "text/csv")},
    )
    assert prev_no_create.status_code == 200, prev_no_create.text
    nc_body = prev_no_create.json()
    assert nc_body["valid_count"] == 1
    assert nc_body["error_count"] == 1
    assert nc_body["rows"][0]["party_action"] == "none"
    assert nc_body["rows"][1]["status"] == "error"
    assert "2400" in nc_body["rows"][1]["message"]

    # 1b. create_missing_parties=True previews creation of the distinct ORGNR_B entity.
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("conflict.csv", csv_data, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    pbody = prev.json()
    assert pbody["valid_count"] == 2
    assert pbody["error_count"] == 0
    assert pbody["rows"][0]["party_action"] == "will_create"
    assert pbody["rows"][1]["party_action"] == "existing"

    # 1c. Commit creates a separate Party with ORGNR_B and links BOTH vouchers to it.
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import",
        files={"file": ("conflict.csv", csv_data, "text/csv")},
    )
    assert booked.status_code == 200, booked.text
    bbody = booked.json()
    assert bbody["booked_count"] == 2
    assert bbody["rows"][0]["party_action"] == "created"
    assert bbody["rows"][1]["party_action"] == "existing"

    parties = client.get(f"/api/v1/companies/{cid}/parties").json()
    suppliers = [p for p in parties if p["party_type"] == "leverandor"]
    assert len(suppliers) == 2
    party_b = next(p for p in suppliers if p["orgnr"] == ORGNR_B)
    assert party_b["id"] != party_a_id
    assert party_b["name"] == "Nordic Consulting AS"

    entries = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    assert len(entries) == 2
    assert all(entry["party_id"] == party_b["id"] for entry in entries)


def test_cashflow_import_same_batch_conflicting_orgnrs_and_orgnrless_fallback(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p10-orgnr-batch@example.no")["id"]

    # Existing orgnr-less supplier should still match when a row supplies an orgnr.
    legacy = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Legacy Leverandør AS"},
    )
    assert legacy.status_code == 201, legacy.text
    legacy_id = legacy.json()["id"]

    rows_payload = {
        "create_missing_parties": True,
        "rows": [
            {
                "row_number": 1,
                "occurred_on": f"{THIS_YEAR}-05-01",
                "direction": "ut",
                "type_code": "datakostnad",
                "tax_code": "1",
                "description": "Enhet A",
                "party_name": "Same Name AS",
                "orgnr": ORGNR_A,
                "payment_method": "bank",
                "gross_amount": "1000.00",
            },
            {
                "row_number": 2,
                "occurred_on": f"{THIS_YEAR}-05-02",
                "direction": "ut",
                "type_code": "datakostnad",
                "tax_code": "1",
                "description": "Enhet B",
                "party_name": "Same Name AS",
                "orgnr": ORGNR_B,
                "payment_method": "bank",
                "gross_amount": "2000.00",
            },
            {
                "row_number": 3,
                "occurred_on": f"{THIS_YEAR}-05-03",
                "direction": "ut",
                "type_code": "datakostnad",
                "tax_code": "1",
                "description": "Enhet B oppfølging",
                "party_name": "Same Name AS",
                "orgnr": ORGNR_B,
                "payment_method": "bank",
                "gross_amount": "500.00",
            },
            {
                "row_number": 4,
                "occurred_on": f"{THIS_YEAR}-05-04",
                "direction": "ut",
                "type_code": "datakostnad",
                "tax_code": "1",
                "description": "Legacy med orgnr",
                "party_name": "Legacy Leverandør AS",
                "orgnr": ORGNR_C,
                "payment_method": "bank",
                "gross_amount": "300.00",
            },
        ],
    }

    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/rader/kontroll",
        json=rows_payload,
    )
    assert prev.status_code == 200, prev.text
    assert [r["party_action"] for r in prev.json()["rows"]] == [
        "will_create",
        "will_create",
        "existing",
        "existing",
    ]

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/rader",
        json=rows_payload,
    )
    assert booked.status_code == 200, booked.text
    assert [r["party_action"] for r in booked.json()["rows"]] == [
        "created",
        "created",
        "existing",
        "existing",
    ]

    parties = client.get(f"/api/v1/companies/{cid}/parties").json()
    by_orgnr = {p["orgnr"]: p["id"] for p in parties if p["orgnr"]}
    assert set(by_orgnr) == {ORGNR_A, ORGNR_B}

    entries_by_desc = {
        e["description"]: e for e in client.get(f"/api/v1/companies/{cid}/cashflow").json()
    }
    assert entries_by_desc["Enhet A"]["party_id"] == by_orgnr[ORGNR_A]
    assert entries_by_desc["Enhet B"]["party_id"] == by_orgnr[ORGNR_B]
    assert entries_by_desc["Enhet B oppfølging"]["party_id"] == by_orgnr[ORGNR_B]
    assert entries_by_desc["Legacy med orgnr"]["party_id"] == legacy_id


# --- 2. NUL-byte rejection & search sanitization -------------------------------------


def test_cashflow_and_composite_reject_nul_bytes_and_search_sanitizes_nul(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p10-cashflow-nul@example.no")["id"]

    # Seed one clean entry for GET /cashflow?sok=...
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-05-10",
            "gross_amount": "250.00",
            "description": "Kontorrekvisita mai",
        },
    )
    assert ok.status_code == 201, ok.text

    # Single-entry NUL payloads must fail 422 before hitting SQL or creating empty descriptions.
    bad_single_payloads = [
        {"description": "\x00"},
        {"description": "abc\x00def"},
        {"tax_code": "1\x00"},
        {"type_code": "kontorrekvisita\x00"},
        {"account_number": "6800\x00"},
        {"payment_account_number": "1920\x00"},
    ]
    for override in bad_single_payloads:
        payload = {
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-05-11",
            "gross_amount": "100.00",
            "description": "Gyldig tekst",
            **override,
        }
        res = write(client, "POST", f"/api/v1/companies/{cid}/cashflow", json=payload)
        assert res.status_code == 422, (override, res.status_code, res.text)

    # Composite NUL payloads (voucher-level and line-level) must fail 422.
    base_lines = [
        {"type_code": "kontorrekvisita", "gross_amount": "100.00", "description": "Linje 1"},
        {"type_code": "datakostnad", "gross_amount": "200.00", "description": "Linje 2"},
    ]
    bad_composite_payloads = [
        {"occurred_on": f"{THIS_YEAR}-05-12", "description": "\x00", "lines": base_lines},
        {
            "occurred_on": f"{THIS_YEAR}-05-12",
            "description": "Sammensatt",
            "payment_account_number": "1920\x00",
            "lines": base_lines,
        },
        {
            "occurred_on": f"{THIS_YEAR}-05-12",
            "description": "Sammensatt",
            "lines": [
                {**base_lines[0], "tax_code": "1\x00"},
                base_lines[1],
            ],
        },
        {
            "occurred_on": f"{THIS_YEAR}-05-12",
            "description": "Sammensatt",
            "lines": [
                {**base_lines[0], "description": "Linje\x001"},
                base_lines[1],
            ],
        },
    ]
    for comp in bad_composite_payloads:
        res = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/sammensatt", json=comp)
        assert res.status_code == 422, (comp, res.status_code, res.text)

    # Search parameter with NUL bytes is sanitized instead of passing \x00 to PostgreSQL ILIKE.
    res_search = client.get(
        f"/api/v1/companies/{cid}/cashflow",
        params={"sok": "Kontor\x00rekvisita"},
    )
    assert res_search.status_code == 200, res_search.text
    assert len(res_search.json()) == 1

    res_nul_only = client.get(f"/api/v1/companies/{cid}/cashflow", params={"sok": "\x00"})
    assert res_nul_only.status_code == 200, res_nul_only.text
    assert len(res_nul_only.json()) == 1


def test_autopost_rules_reject_nul_bytes_on_create_and_patch(client: TestClient) -> None:
    cid = _setup_company(client, email="p10-autopost-nul@example.no")["id"]

    # Create a clean rule to test PATCH afterwards.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/regler",
        json={
            "supplier_name_contains": "Skyhost",
            "account_number": "6810",
            "tax_code": "1",
        },
    )
    assert created.status_code == 201, created.text
    rule_id = created.json()["id"]

    bad_creates = [
        {"supplier_name_contains": "\x00", "account_number": "6810", "tax_code": "1"},
        {"supplier_name_contains": "Sky\x00host", "account_number": "6810", "tax_code": "1"},
        {"line_keyword": "lisens\x00", "account_number": "6810", "tax_code": "1"},
        {"supplier_orgnr": f"{ORGNR_A}\x00", "account_number": "6810", "tax_code": "1"},
        {"supplier_name_contains": "Skyhost", "account_number": "6810\x00", "tax_code": "1"},
        {"supplier_name_contains": "Skyhost", "account_number": "6810", "tax_code": "1\x00"},
    ]
    for payload in bad_creates:
        res = write(client, "POST", f"/api/v1/companies/{cid}/autopost/regler", json=payload)
        assert res.status_code == 422, (payload, res.status_code, res.text)

    bad_patches = [
        {"supplier_name_contains": "Sky\x00host"},
        {"line_keyword": "frakt\x00"},
        {"supplier_orgnr": f"{ORGNR_A}\x00"},
        {"account_number": "6810\x00"},
        {"tax_code": "1\x00"},
    ]
    for payload in bad_patches:
        res = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/autopost/regler/{rule_id}",
            json=payload,
        )
        assert res.status_code == 422, (payload, res.status_code, res.text)


# --- 3. _prelock_edit_financial_years covers Transaction.transaction_date ------------


def test_prelock_edit_financial_years_includes_original_transaction_date(
    client: TestClient,
) -> None:
    prior_year = THIS_YEAR - 1
    next_year = THIS_YEAR + 1
    cid = _setup_company(
        client,
        email="p10-lock-txdate@example.no",
        first_financial_year=prior_year,
    )["id"]

    # Seed a posted entry in THIS_YEAR, then set its transaction_date to prior_year
    # while keeping gl_posting_date in THIS_YEAR so reverse_cash_flow guards both years.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-01-05",
            "gross_amount": "250.00",
            "description": "Årsskiftebilag",
        },
    )
    assert created.status_code == 201, created.text
    voucher_id = created.json()["id"]

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _set_prior_transaction_date() -> None:
        async with sessions() as db:
            tx = await db.scalar(select(Transaction).where(Transaction.id == voucher_id))
            assert tx is not None
            tx.transaction_date = date(prior_year, 12, 31)
            await db.commit()

    assert client.portal is not None
    client.portal.call(_set_prior_transaction_date)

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
        edited = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/cashflow/{voucher_id}",
            json={
                "type_code": "kontorrekvisita",
                "occurred_on": f"{next_year}-01-10",
                "gross_amount": "250.00",
                "description": "Rettet til neste år",
            },
        )
        assert edited.status_code == 201, edited.text
    finally:
        event.remove(SyncSession, "do_orm_execute", _track_locks)

    first_journal_idx = next(i for i, item in enumerate(captured_locks) if item[0] == "JOURNAL")
    pre_journal_years: list[int] = []
    for kind, year in captured_locks[:first_journal_idx]:
        if kind == "FY" and year is not None and year not in pre_journal_years:
            pre_journal_years.append(year)
    assert pre_journal_years[:3] == [prior_year, THIS_YEAR, next_year]
