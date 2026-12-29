"""Regression tests for be-ledger-cashflow pass 1 audit fixes.

Covers:
- Autopost schema upper/lower bounds (max_amount_nok / max_auto_amount_nok / IDs / offset)
- Cashflow schema huge-exponent & blank-description rejection (including agent approval gate)
- Cashflow import Decimal huge-exponent 500 prevention & >28-digit sub-øre bypass prevention
- Cashflow import VAT code silent-coercion rejection ("0.25", "1.5"), dropdown parsing,
  subledger 1500/2400 preview-vs-commit parity, AS privatuttak label refusal, and net+VAT
- Cashflow import phantom FinancialYear prevention & CSV streaming row/column caps
- Cross-year cashflow edit (single & composite) FinancialYear pre-locking
- Bilag upload sniffed-format fallback filename, Cache-Control: private, no-store download
  header, and orphan R2 blob cleanup on failed DB commit
- Legacy company catalogue exposure of auto-seeded 2500/2540 accounts
- Bulk import MVA threshold push scheduling and custom brand_name() in Excel templates
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from myntos import ext
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.domain.bilag import service as bilag_service
from myntos.domain.ledger.cashflow_import.parsing import _candidate_from_input, _parse_money
from myntos.domain.ledger.cashflow_import.types import CashFlowImportRowInput
from myntos.domain.ledger.models import Account, FinancialYear
from myntos.domain.notifications import mva_threshold as mva_threshold_notifications
from myntos.saft.xlsx_reader import read_xlsx
from tests.conftest import agent_header, register, write
from tests.test_cashflow_api import OTHER_ORGNR, PDF_BYTES, THIS_YEAR, png_bytes

ORGNR = "910000004"


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORGNR,
    name: str = "Audit Cashflow AS",
    organisation_form: str = "AS",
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
            "first_financial_year": THIS_YEAR,
            "vat_registered": vat_registered,
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


# --- 1. Autopost schema bounds & agent approval gate ---------------------------------


def test_autopost_schema_bounds_reject_over_cap_sub_ore_and_bad_ids(client: TestClient) -> None:
    cid = _setup_company(client, email="ap-bounds@example.no")["id"]

    # Create rule: > 10 000 000 kr, huge exponent, and sub-øre values that quantize to 0.00 -> 422.
    for bad_max in ("10000000.01", "1e50", "1e1000000", "0.001", "1e-1000000", "0.00", "-5.00"):
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/autopost/regler",
            json={
                "supplier_name_contains": "Leverandør",
                "account_number": "6800",
                "tax_code": "1",
                "max_amount_nok": bad_max,
            },
        )
        assert res.status_code == 422, f"Expected 422 for max_amount_nok={bad_max!r}: {res.text}"

    # Settings: sub-øre and over-cap max_auto_amount_nok -> 422.
    for bad_cap in ("0.001", "1e-1000000", "10000000.01", "1e1000000"):
        res = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/autopost/innstillinger",
            json={"max_auto_amount_nok": bad_cap},
        )
        assert res.status_code == 422, f"Expected 422 for max_auto_amount_nok={bad_cap!r}"

    # Valid rule created at exact boundary values (0.01 and 10000000.00).
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/regler",
        json={
            "supplier_name_contains": "Leverandør",
            "account_number": "6800",
            "tax_code": "1",
            "max_amount_nok": "10000000.00",
        },
    )
    assert created.status_code == 201, created.text
    rule_id = created.json()["id"]

    # Patch rule: > 10 000 000 kr and sub-øre 0.001 -> 422.
    for bad_max in ("10000000.01", "0.001", "1e1000000"):
        patched = write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/autopost/regler/{rule_id}",
            json={"max_amount_nok": bad_max},
        )
        assert patched.status_code == 422, f"Expected 422 on PATCH max_amount_nok={bad_max!r}"

    # Agent key with approval_scopes must get immediate 422 (NOT 202 approval_pending).
    headers = agent_header(client, cid, scopes=("read",), approval_scopes=("write", "post"))
    held_bad = client.post(
        f"/api/v1/companies/{cid}/autopost/regler",
        headers=headers,
        json={
            "supplier_name_contains": "Leverandør",
            "account_number": "6800",
            "tax_code": "1",
            "max_amount_nok": "10000000.01",
        },
    )
    assert held_bad.status_code == 422, held_bad.text

    # RunAutopostRequest & audit log offset reject negative / >int32 integers.
    bad_run = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/kjor",
        json={"ehf_ids": [-1]},
    )
    assert bad_run.status_code == 422
    bad_run_overflow = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/kjor",
        json={"mail_ids": [10**20]},
    )
    assert bad_run_overflow.status_code == 422
    bad_offset = client.get(
        f"/api/v1/companies/{cid}/autopost/logg",
        params={"offset": 10**20},
    )
    assert bad_offset.status_code == 422


# --- 2. Cashflow schema bounds & agent approval gate ---------------------------------


def test_cashflow_schemas_reject_huge_exponents_blank_desc_and_bad_query_ints(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="cf-schemas@example.no")["id"]
    headers = agent_header(client, cid, scopes=("read",), approval_scopes=("write", "post"))

    bad_payloads = [
        {
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-10",
            "gross_amount": "1e1000000",
            "description": "Huge gross",
        },
        {
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-10",
            "gross_amount": "100.00",
            "vat_amount": "0e1000000",
            "description": "Huge zero exponent VAT",
        },
        {
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-10",
            "gross_amount": "1e-1000000",
            "description": "Tiny negative exponent gross",
        },
        {
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-10",
            "gross_amount": "100.00",
            "description": "   ",
        },
    ]
    for payload in bad_payloads:
        # Direct session request -> 422.
        direct = write(client, "POST", f"/api/v1/companies/{cid}/cashflow", json=payload)
        assert direct.status_code == 422, f"Expected 422 for {payload}: {direct.text}"
        # Agent approval gate must also reject immediately with 422 (never 202 approval_pending).
        via_agent = client.post(
            f"/api/v1/companies/{cid}/cashflow",
            headers=headers,
            json=payload,
        )
        assert via_agent.status_code == 422, f"Expected 422 for agent {payload}: {via_agent.text}"

    # Composite blank description and huge line gross -> 422.
    bad_comp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/sammensatt",
        json={
            "occurred_on": f"{THIS_YEAR}-03-10",
            "description": "   ",
            "lines": [
                {"type_code": "varekjop", "gross_amount": "100.00"},
                {"type_code": "bankgebyr", "gross_amount": "10.00"},
            ],
        },
    )
    assert bad_comp.status_code == 422

    # Unbounded integer query params -> 422 (never DB int32 overflow 500).
    bad_fy = client.get(
        f"/api/v1/companies/{cid}/cashflow",
        params={"financial_year": 10**20},
    )
    assert bad_fy.status_code == 422
    assert (
        client.get(f"/api/v1/companies/{cid}/cashflow", params={"party_id": 0}).status_code == 422
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/cashflow/summary", params={"financial_year": 10**20}
        ).status_code
        == 422
    )


# --- 3. Cashflow import Decimal 500 & 28-digit sub-øre truncation --------------------


def test_cashflow_import_decimal_huge_exponents_and_long_sub_ore_do_not_500_or_truncate(
    client: TestClient,
) -> None:
    # Unit-level verification on parsing helpers.
    assert _parse_money("100.0000000000000000000000000001") is None
    assert _parse_money("12.500") == Decimal("12.50")

    for bad in (
        Decimal("1e1000000"),
        Decimal("0e1000000"),
        Decimal("1e-1000000"),
        Decimal("100.0000000000000000000000000001"),
        Decimal("NaN"),
        Decimal("sNaN"),
        Decimal("Infinity"),
    ):
        cand_gross = _candidate_from_input(CashFlowImportRowInput(row_number=1, gross_amount=bad))
        assert cand_gross.gross_input is None
        assert cand_gross.amount_error is not None

        cand_vat = _candidate_from_input(
            CashFlowImportRowInput(
                row_number=1, gross_amount=Decimal("100.00"), explicit_vat_amount=bad
            )
        )
        assert cand_vat.explicit_vat_input is None
        assert cand_vat.explicit_vat_error is not None

    # End-to-end HTTP on reviewed JSON rows (/import/rader/kontroll and /import/rader).
    cid = _setup_company(client, email="cf-imp-dec@example.no")["id"]
    payload = {
        "create_missing_parties": False,
        "rows": [
            {
                "row_number": 1,
                "occurred_on": f"{THIS_YEAR}-03-01",
                "direction": "ut",
                "type_code": "datakostnad",
                "tax_code": "1",
                "description": "Overflow gross",
                "gross_amount": "1e1000000",
            },
            {
                "row_number": 2,
                "occurred_on": f"{THIS_YEAR}-03-01",
                "direction": "ut",
                "type_code": "datakostnad",
                "tax_code": "1",
                "description": "Overflow VAT",
                "gross_amount": "1000.00",
                "explicit_vat_amount": "1e1000000",
            },
            {
                "row_number": 3,
                "occurred_on": f"{THIS_YEAR}-03-01",
                "direction": "ut",
                "type_code": "datakostnad",
                "tax_code": "1",
                "description": "Huge zero exp VAT",
                "gross_amount": "1000.00",
                "explicit_vat_amount": "0e1000000",
            },
            {
                "row_number": 4,
                "occurred_on": f"{THIS_YEAR}-03-01",
                "direction": "ut",
                "type_code": "datakostnad",
                "tax_code": "1",
                "description": "31-digit sub-ore bypass attempt",
                "gross_amount": "100.0000000000000000000000000001",
            },
        ],
    }
    for path in (
        f"/api/v1/companies/{cid}/cashflow/import/rader/kontroll",
        f"/api/v1/companies/{cid}/cashflow/import/rader",
    ):
        res = write(client, "POST", path, json=payload)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["error_count"] == 4
        assert body["booked_count"] == 0
        assert all(row["status"] == "error" for row in body["rows"])


# --- 4. VAT code coercion, dropdowns, subledger parity, AS label, net+VAT ------------


def test_cashflow_import_vat_coercion_subledger_parity_as_label_and_net_vat(
    client: TestClient,
) -> None:
    cid = _setup_company(
        client, email="cf-imp-rules@example.no", organisation_form="AS", vat_registered=True
    )["id"]

    csv_data = (
        "Dato;Retning;Kategori;Konto;Beskrivelse;Beløp inkl. mva;Beløp eks. mva;"
        "MVA-kode;MVA-beløp;Motpart;Betalt via\n"
        # 1. Decimal VAT rate "0.25" must NOT silently coerce to code 0 (NO VAT)!
        f"{THIS_YEAR}-03-01;Ut;Programvare;;Decimal rate trap;1250,00;;0.25;;Skyhost;Bankkonto\n"
        # 2. Malformed "1.5" must NOT silently coerce to code 1!
        f"{THIS_YEAR}-03-02;Ut;Programvare;;Malformed code;1250,00;;1.5;;Skyhost;Bankkonto\n"
        # 3. Dropdown text starting with code AND ending with % must resolve cleanly to code 1!
        f"{THIS_YEAR}-03-03;Ut;Programvare;;Dropdown mva;1250,00;;"
        "1 - Inngående mva 25%;;Skyhost;Bankkonto\n"
        # 4. AS company using Norwegian label "Uttak til eier" must get statutory AS refusal!
        f"{THIS_YEAR}-03-04;Ut;Uttak til eier;;Privat uttak;500,00;;0;;;Bankkonto\n"
        # 5. Subledger 1500 with non-zero VAT code must fail in preview (parity with booking)!
        f"{THIS_YEAR}-03-05;Inn;kundefordring_oppgjor;;AR med mva;1000,00;;3;;Kunde AS;Bankkonto\n"
        # 6. Subledger 1500 with credit card must fail in preview (parity with booking)!
        f"{THIS_YEAR}-03-06;Inn;kundefordring_oppgjor;;AR med kort;"
        "1000,00;;0;;Kunde AS;Kredittkort\n"
        # 7. Subledger 1500 with account override must fail in preview (parity with booking)!
        f"{THIS_YEAR}-03-07;Inn;kundefordring_oppgjor;1250;AR feil konto;"
        "1000,00;;0;;Kunde AS;Bankkonto\n"
        # 8. Net amount + explicit partial VAT derives gross = net + explicit_vat (1100.00)!
        f"{THIS_YEAR}-03-08;Ut;Telefon og internett;;Netto pluss delvis mva;"
        ";1000,00;1;100,00;Telenor;Bankkonto\n"
    ).encode()

    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("rules.csv", csv_data, "text/csv")},
    )
    assert preview.status_code == 200, preview.text
    rows = preview.json()["rows"]
    assert len(rows) == 8

    # Row 1 & 2: rejected as invalid VAT code (never silently coerced to 0 or 1).
    assert rows[0]["status"] == "error"
    assert "ugyldig mva-kode" in rows[0]["message"]
    assert rows[1]["status"] == "error"
    assert "ugyldig mva-kode" in rows[1]["message"]

    # Row 3: "1 - Inngående mva 25%" parsed cleanly as code 1.
    assert rows[2]["status"] == "preview"
    assert rows[2]["tax_code"] == "1"
    assert Decimal(rows[2]["vat_amount"]) == Decimal("250.00")

    # Row 4: AS label "Uttak til eier" yields statutory AS refusal (not generic unknown category).
    assert rows[3]["status"] == "error"
    assert "juridisk person" in rows[3]["message"]
    assert "2060" in rows[3]["message"]

    # Row 5, 6, 7: subledger 1500 rules enforced identically in preview!
    assert rows[4]["status"] == "error"
    assert "1500" in rows[4]["message"] and "kode 0" in rows[4]["message"]
    assert rows[5]["status"] == "error"
    assert "ikke kredittkort" in rows[5]["message"]
    assert rows[6]["status"] == "error"
    assert "1500" in rows[6]["message"]

    # Row 8: net 1000 + explicit VAT 100 -> gross 1100, taxable net 400 + VAT-free 600 = 1000.
    assert rows[7]["status"] == "preview"
    assert Decimal(rows[7]["gross_amount"]) == Decimal("1100.00")
    assert Decimal(rows[7]["vat_amount"]) == Decimal("100.00")
    assert Decimal(rows[7]["net_amount"]) == Decimal("1000.00")
    assert Decimal(rows[7]["vat_free_amount"]) == Decimal("600.00")


# --- 5. No phantom FinancialYear on invalid import rows & CSV row/col caps -----------


def test_cashflow_import_invalid_future_row_creates_no_phantom_financial_year(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="cf-phantom-fy@example.no")["id"]
    phantom_year = THIS_YEAR + 5

    csv_data = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva\n"
        f"{phantom_year}-06-15;Ut;UKJENT_KATEGORI;Feil rad;500,00\n"
    ).encode()
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import",
        files={"file": ("invalid.csv", csv_data, "text/csv")},
    )
    assert res.status_code == 200, res.text
    assert res.json()["booked_count"] == 0
    assert res.json()["error_count"] == 1

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _list_years() -> list[int]:
        async with sessions() as db:
            return list(
                await db.scalars(select(FinancialYear.year).where(FinancialYear.company_id == cid))
            )

    assert client.portal is not None
    years = client.portal.call(_list_years)
    assert phantom_year not in years


def test_cashflow_import_streaming_caps_excessive_rows_and_columns(client: TestClient) -> None:
    cid = _setup_company(client, email="cf-csv-caps@example.no")["id"]

    # 10,000 rows rejected cleanly via streaming cap.
    huge_rows = (
        "Date,Direction,Category,Description,Amount incl. VAT\n"
        + f"{THIS_YEAR}-01-10,Out,Software,Sub,100.00\n" * 10_000
    ).encode()
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("huge.csv", huge_rows, "text/csv")},
    )
    assert res.status_code == 422
    assert res.json()["code"] == "invalid_cash_flow_import"

    # 600 trailing empty columns are trimmed cleanly at MAX_IMPORT_COLS.
    wide_csv = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva" + (";" * 600) + "\n"
        f"{THIS_YEAR}-01-10;Ut;Programvare;Wide;125,00" + (";" * 600) + "\n"
    ).encode()
    wide_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("wide.csv", wide_csv, "text/csv")},
    )
    assert wide_res.status_code == 200, wide_res.text
    assert wide_res.json()["valid_count"] == 1


# --- 6. Cross-year single & composite edits ------------------------------------------


def test_cross_year_single_and_composite_edits_succeed(client: TestClient) -> None:
    cid = _setup_company(client, email="cf-cross-year@example.no")["id"]
    next_year = THIS_YEAR + 1

    # Seed next_year so both FinancialYear rows exist before the cross-year edit.
    seed_next = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "bankgebyr",
            "occurred_on": f"{next_year}-01-05",
            "gross_amount": "10.00",
            "description": "Seed next year",
        },
    )
    assert seed_next.status_code == 201, seed_next.text

    # Single payment in THIS_YEAR moved to next_year via PUT /cashflow/{id}.
    orig = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-12-30",
            "gross_amount": "500.00",
            "description": "Feil dato årsskifte",
        },
    )
    assert orig.status_code == 201, orig.text
    orig_id = orig.json()["id"]

    moved = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/{orig_id}",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{next_year}-01-02",
            "gross_amount": "500.00",
            "description": "Rettet til nytt år",
        },
    )
    assert moved.status_code == 201, moved.text
    assert moved.json()["occurred_on"] == f"{next_year}-01-02"
    assert moved.json()["corrects_id"] == orig_id

    # Composite payment moved back from next_year to THIS_YEAR via PUT /cashflow/sammensatt/{id}.
    moved_back = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/sammensatt/{moved.json()['id']}",
        json={
            "occurred_on": f"{THIS_YEAR}-12-31",
            "description": "Sammensatt tilbake til opprinnelig år",
            "lines": [
                {"type_code": "kontorrekvisita", "gross_amount": "300.00"},
                {"type_code": "datakostnad", "gross_amount": "200.00"},
            ],
        },
    )
    assert moved_back.status_code == 201, moved_back.text
    assert moved_back.json()["occurred_on"] == f"{THIS_YEAR}-12-31"
    assert moved_back.json()["corrects_id"] == moved.json()["id"]


# --- 7. Bilag fallback filename, Cache-Control, and orphan R2 cleanup ----------------


def test_bilag_upload_blank_filename_uses_sniffed_extension_and_download_is_no_store(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="cf-docs@example.no")["id"]
    entry = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-10",
            "gross_amount": "250.00",
            "description": "Kvittering uten filnavn",
        },
    )
    assert entry.status_code == 201
    voucher_id = entry.json()["id"]

    # Upload a PNG with whitespace-only filename -> must store as bilag.png, NOT bilag.pdf!
    uploaded = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{voucher_id}/dokument",
        files={"file": ("   ", png_bytes(), "application/octet-stream")},
        data={"filename": "   "},
    )
    assert uploaded.status_code == 201, uploaded.text
    att = uploaded.json()
    assert att["content_type"] == "image/png"
    assert att["filename"] == "bilag.png"

    # Download must carry Cache-Control: private, no-store and nosniff.
    dl = client.get(f"/api/v1/companies/{cid}/dokument/{att['id']}")
    assert dl.status_code == 200
    assert dl.headers["cache-control"] == "private, no-store"
    assert dl.headers["x-content-type-options"] == "nosniff"
    assert dl.headers["content-disposition"].startswith("attachment;")


def test_bilag_upload_cleans_up_orphan_blob_on_link_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = _setup_company(client, email="cf-orphan@example.no")["id"]
    entry = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-03-11",
            "gross_amount": "100.00",
            "description": "Orphan cleanup check",
        },
    )
    voucher_id = entry.json()["id"]

    cleaned_keys: list[str] = []
    real_cleanup = bilag_service.cleanup_orphan_blobs

    async def spy_cleanup(db: Any, storage: Any, keys: Any) -> None:
        cleaned_keys.extend(keys)
        await real_cleanup(db, storage, keys)

    async def boom_link(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("simulated db link failure")

    monkeypatch.setattr(bilag_service, "cleanup_orphan_blobs", spy_cleanup)
    monkeypatch.setattr(bilag_service, "link_prepared_attachment", boom_link)

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{voucher_id}/dokument",
        files={"file": ("receipt.pdf", PDF_BYTES, "application/pdf")},
    )
    assert resp.status_code == 500
    assert len(cleaned_keys) == 1


# --- 8. Legacy company catalogue parity for 2500/2540 --------------------------------


def test_company_catalogue_exposes_auto_seeded_tax_accounts_for_legacy_companies(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="cf-legacy-cat@example.no")["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _delete_tax_accounts() -> None:
        async with sessions() as db:
            await db.execute(
                delete(Account).where(
                    Account.company_id == cid,
                    Account.account_number.in_(("2500", "2540")),
                )
            )
            await db.commit()

    assert client.portal is not None
    client.portal.call(_delete_tax_accounts)

    cat = client.get(f"/api/v1/companies/{cid}/cashflow/types")
    assert cat.status_code == 200, cat.text
    codes = {t["code"] for t in cat.json()["types"]}
    assert "forskuddsskatt" in codes
    assert "skatt_oppgjor" in codes


# --- 9. Bulk import MVA threshold push & custom brand in Excel template --------------


def test_bulk_import_schedules_mva_threshold_push_only_for_incoming_rows(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = _setup_company(
        client,
        email="cf-mva-push@example.no",
        orgnr=OTHER_ORGNR,
        vat_registered=False,
    )["id"]
    push_calls: list[int] = []

    async def spy_push(db: Any, request: Any, background: Any, *, company: Any) -> None:
        push_calls.append(company.id)

    monkeypatch.setattr(mva_threshold_notifications, "schedule_mva_threshold_push", spy_push)

    # Outgoing-only CSV import -> should NOT schedule MVA threshold push.
    out_csv = (
        "Date,Direction,Category,Description,Amount incl. VAT,VAT code\n"
        f"{THIS_YEAR}-03-01,Out,Office supplies,Paper,200.00,0\n"
    ).encode()
    res_out = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import",
        files={"file": ("out.csv", out_csv, "text/csv")},
    )
    assert res_out.status_code == 200, res_out.text
    assert push_calls == []

    # Incoming CSV import -> schedules MVA threshold push once.
    in_csv = (
        "Date,Direction,Category,Description,Amount incl. VAT,VAT code\n"
        f"{THIS_YEAR}-03-02,In,Sales without VAT,Consulting 1,30000.00,0\n"
        f"{THIS_YEAR}-03-03,In,Sales without VAT,Consulting 2,25000.00,0\n"
    ).encode()
    res_in = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import",
        files={"file": ("in.csv", in_csv, "text/csv")},
    )
    assert res_in.status_code == 200, res_in.text
    assert push_calls == [cid]

    # Incoming JSON reviewed rows import -> schedules MVA threshold push once.
    res_json = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/rader",
        json={
            "create_missing_parties": False,
            "rows": [
                {
                    "row_number": 1,
                    "occurred_on": date(THIS_YEAR, 3, 4).isoformat(),
                    "direction": "inn",
                    "type_code": "salg_utenfor_loven",
                    "tax_code": "0",
                    "description": "Consulting 3",
                    "gross_amount": "5000.00",
                }
            ],
        },
    )
    assert res_json.status_code == 200, res_json.text
    assert push_calls == [cid, cid]


def test_import_template_uses_active_brand_name(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ext, "brand", lambda: ext.BrandConfig(name="AcmeRegnskap"))
    cid = _setup_company(client, email="cf-brand-tpl@example.no")["id"]

    for lang in ("nb", "en"):
        res = client.get(f"/api/v1/companies/{cid}/cashflow/import/mal.xlsx", params={"lang": lang})
        assert res.status_code == 200
        sheets = read_xlsx(res.content)
        banner = sheets[0].rows[0][0]
        assert "AcmeRegnskap" in banner
        assert "Myntos" not in banner
