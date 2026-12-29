"""Regression tests for be-ledger-cashflow pass 6 audit fixes.

Covers:
- Thread-safe OOXML serialization in ``cashflow_import/xlsx_xml.py`` without mutating
  Python's process-global ``ET._namespace_map`` via ``ET.register_namespace``
- Bulk cash-flow import enforcing ``vat_only`` codes (14/15) and account 2710 on
  ``mva_innforsel`` / ``refusjon_mva_innforsel`` (mapping bare ``25%``/``15%`` to
  ``14``/``15`` and refusing ordinary codes like ``1``/``0``/``86`` or account overrides)
- Bulk cash-flow import giving the specific ``landbruk`` add-on hint when a non-farm
  company types a farm category label (``Melkeoppgjør`` / ``Milk settlement``)
- Cross-year single & composite edits pre-opening a missing target ``FinancialYear`` in
  ascending year order before ``Journal FOR UPDATE``, without leaving phantom years on
  rollback
- Immediate 422 rejection of sub-øre ``gross_amount`` / ``vat_amount`` on cash-flow and
  composite schemas (including at the agent approval gate instead of queueing doomed 202
  approval cards)
- Human-readable labels in ``_label_for`` and ``GET /cashflow/summary`` (``by_type``)
  for bank-moving voucher types posted by other modules (supplier prepayments, internal
  transfers, credit-card settlements, loans, dividends, travel/NAV payouts, securities)
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.v1.cashflow.helpers import _label_for
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.domain.firmakort.service import CARD_SETTLEMENT_VOUCHER_TYPE, CARD_TX_VOUCHER_TYPE
from myntos.domain.ledger.cashflow_import.xlsx_xml import (
    _build_worksheet_xml,
    _Cell,
    _content_types_xml,
    _root_rels_xml,
    _styles_xml,
    _workbook_rels_xml,
    _workbook_xml,
)
from myntos.domain.ledger.chart import (
    DIVIDEND_PAYOUT_VOUCHER_TYPE,
    LOAN_DRAWDOWN_VOUCHER_TYPE,
    LOAN_EXPANSION_VOUCHER_TYPE,
    LOAN_EXTRA_REPAYMENT_VOUCHER_TYPE,
    LOAN_INSTALMENT_VOUCHER_TYPE,
    LOAN_INTEREST_VOUCHER_TYPE,
    NAV_REFUND_PAYOUT_VOUCHER_TYPE,
    REISE_PAYOUT_VOUCHER_TYPE,
    SUPPLIER_PREPAYMENT_VOUCHER_TYPE,
    VERDIPAPIR_BUY_VOUCHER_TYPE,
    VERDIPAPIR_DIVIDEND_VOUCHER_TYPE,
    VERDIPAPIR_SELL_VOUCHER_TYPE,
    VERDIPAPIR_TRANSFER_VOUCHER_TYPE,
)
from myntos.domain.ledger.models import FinancialYear
from myntos.saft.xlsx_reader import read_xlsx
from tests.conftest import agent_header, register, write
from tests.test_cashflow_api import THIS_YEAR

ORGNR = "910000004"


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORGNR,
    name: str = "Audit Pass6 AS",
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


# --- 1. Thread-safe OOXML serialization without global ET.register_namespace ---------


def test_xlsx_template_serialization_does_not_mutate_global_et_namespace_map(
    client: TestClient,
) -> None:
    ns_map_before = dict(ET._namespace_map)  # type: ignore[attr-defined]

    # Exercise all XML part builders concurrently across threads to confirm zero races.
    def _build_all() -> tuple[bytes, ...]:
        return (
            _content_types_xml(3),
            _root_rels_xml(),
            _workbook_xml(("Inn og ut", "Kategorier", "MVA-koder")),
            _workbook_rels_xml(3),
            _styles_xml(),
            _build_worksheet_xml(
                [[_Cell("  padded  "), _Cell(Decimal("12.50"))]], col_widths=(12.0, 12.0)
            ),
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: _build_all(), range(8)))

    assert dict(ET._namespace_map) == ns_map_before  # type: ignore[attr-defined]
    for ct, root_rels, wb, wb_rels, styles, ws in results:
        assert b"ns0:" not in ct and b"xmlns=" in ct
        assert b"ns0:" not in root_rels and b"xmlns=" in root_rels
        assert b"ns0:" not in wb and b'xmlns:r="' in wb and b'r:id="rId1"' in wb
        assert b"ns0:" not in wb_rels and b"xmlns=" in wb_rels
        assert b"ns0:" not in styles and b"xmlns=" in styles
        assert b"ns0:" not in ws and b'xml:space="preserve"' in ws

    # Full HTTP template download also leaves global namespace map untouched and parses cleanly.
    cid = _setup_company(client, email="p6-xlsx-ns@example.no")["id"]
    for lang in ("nb", "en"):
        res = client.get(f"/api/v1/companies/{cid}/cashflow/import/mal.xlsx", params={"lang": lang})
        assert res.status_code == 200, res.text
        with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
            for member in zf.namelist():
                raw = zf.read(member)
                assert b"ns0:" not in raw, f"Unexpected ns0 prefix in {member}"
        sheets = read_xlsx(res.content)
        assert len(sheets) == 3
    assert dict(ET._namespace_map) == ns_map_before  # type: ignore[attr-defined]


# --- 2. Bulk import mva_innforsel enforces vat_only codes & account 2710 -------------


def test_cashflow_import_mva_innforsel_enforces_vat_only_codes_and_account_2710(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p6-tollpass@example.no", vat_registered=True)["id"]

    csv_data = (
        "Dato;Retning;Kategori;Konto;Beskrivelse;Beløp inkl. mva;MVA-kode;Betalt via\n"
        # 1-5: Non-vat-only codes on mva_innforsel / refusjon_mva_innforsel MUST fail!
        f"{THIS_YEAR}-04-01;Ut;mva_innforsel;;Kode 1 feil;2500,00;1;Bankkonto\n"
        f"{THIS_YEAR}-04-02;Ut;mva_innforsel;;Kode 0 feil;2500,00;0;Bankkonto\n"
        f"{THIS_YEAR}-04-03;Ut;mva_innforsel;;Kode 86 feil;2500,00;86;Bankkonto\n"
        f"{THIS_YEAR}-04-04;Inn;refusjon_mva_innforsel;;Refusjon kode 1 feil;500,00;1;Bankkonto\n"
        f"{THIS_YEAR}-04-05;Ut;mva_innforsel;;12% ikke tillatt;2500,00;12%;Bankkonto\n"
        # 6: Account override onto another asset account (1250) MUST fail!
        f"{THIS_YEAR}-04-06;Ut;mva_innforsel;1250;Kontooverstyring feil;2500,00;14;Bankkonto\n"
        # 7-9: Bare 25% -> code 14, bare 15% -> code 15, blank on refund -> code 14!
        f"{THIS_YEAR}-04-07;Ut;mva_innforsel;;Tollpass 25%;2500,00;25%;Bankkonto\n"
        f"{THIS_YEAR}-04-08;Ut;mva_innforsel;;Tollpass mat 15%;1500,00;15%;Bankkonto\n"
        f"{THIS_YEAR}-04-09;Inn;refusjon_mva_innforsel;;Refusjon tollpass;500,00;;Bankkonto\n"
    ).encode()

    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("tollpass.csv", csv_data, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    pbody = prev.json()
    assert pbody["error_count"] == 6
    assert pbody["valid_count"] == 3
    rows = pbody["rows"]

    for idx in range(4):
        assert rows[idx]["status"] == "error", f"Row {idx + 1} should fail: {rows[idx]}"
        assert "14" in rows[idx]["message"] and "15" in rows[idx]["message"]
    assert rows[4]["status"] == "error"
    assert rows[5]["status"] == "error"
    assert "2710" in rows[5]["message"]

    assert rows[6]["status"] == "preview"
    assert rows[6]["tax_code"] == "14"
    assert rows[6]["account_number"] == "2710"
    assert Decimal(rows[6]["net_amount"]) == Decimal("0.00")
    assert Decimal(rows[6]["vat_amount"]) == Decimal("2500.00")

    assert rows[7]["status"] == "preview"
    assert rows[7]["tax_code"] == "15"
    assert rows[7]["account_number"] == "2710"
    assert Decimal(rows[7]["vat_amount"]) == Decimal("1500.00")

    assert rows[8]["status"] == "preview"
    assert rows[8]["tax_code"] == "14"
    assert rows[8]["account_number"] == "2710"

    # Booking persists only the 3 valid rows cleanly.
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import",
        files={"file": ("tollpass.csv", csv_data, "text/csv")},
    )
    assert booked.status_code == 200, booked.text
    assert booked.json()["booked_count"] == 3
    assert booked.json()["error_count"] == 6


# --- 3. Non-farm company typing farm category label gets specific add-on hint --------


def test_cashflow_import_non_farm_company_typing_farm_label_gets_addon_message(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p6-farm-hint@example.no", vat_registered=True)["id"]
    csv_data = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Betalt via\n"
        f"{THIS_YEAR}-04-10;Inn;Melkeoppgjør;Tine;10000,00;3;Bankkonto\n"
        f"{THIS_YEAR}-04-11;Inn;Milk settlement;Tine EN;10000,00;3;Bankkonto\n"
    ).encode()

    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("farm_labels.csv", csv_data, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    rows = prev.json()["rows"]
    assert len(rows) == 2
    for row in rows:
        assert row["status"] == "error"
        assert "landbruk" in row["message"]


# --- 4. Cross-year edit into unopened FinancialYear & rollback hygiene ---------------


def test_cross_year_edit_into_unopened_year_preopens_and_rolls_back_on_error(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p6-cross-unopened@example.no")["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _list_years() -> list[int]:
        async with sessions() as db:
            return sorted(
                await db.scalars(select(FinancialYear.year).where(FinancialYear.company_id == cid))
            )

    orig = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-12-28",
            "gross_amount": "500.00",
            "description": "Skal flyttes til neste år",
        },
    )
    assert orig.status_code == 201, orig.text
    orig_id = orig.json()["id"]

    # Move into THIS_YEAR + 2 (unopened!) -> succeeds cleanly and opens THIS_YEAR + 2.
    moved = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/{orig_id}",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR + 2}-01-05",
            "gross_amount": "500.00",
            "description": "Flyttet til år +2",
        },
    )
    assert moved.status_code == 201, moved.text
    moved_id = moved.json()["id"]
    assert client.portal is not None
    assert THIS_YEAR + 2 in client.portal.call(_list_years)
    assert THIS_YEAR + 1 not in client.portal.call(_list_years)

    # Attempting to edit the ALREADY-REVERSED orig_id into unopened THIS_YEAR + 3 must fail
    # with 409 already_reversed AND leave NO phantom FinancialYear(THIS_YEAR + 3).
    failed_edit = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/{orig_id}",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR + 3}-01-05",
            "gross_amount": "500.00",
            "description": "Allerede reversert",
        },
    )
    assert failed_edit.status_code == 409, failed_edit.text
    assert failed_edit.json()["code"] == "already_reversed"
    assert THIS_YEAR + 3 not in client.portal.call(_list_years)

    # Attempting to edit into a year before first_financial_year returns 422 period_outside_books.
    before_first = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/{moved_id}",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR - 1}-12-31",
            "gross_amount": "500.00",
            "description": "Før første regnskapsår",
        },
    )
    assert before_first.status_code == 422, before_first.text
    assert before_first.json()["code"] == "period_outside_books"

    # Reverse-direction gap year: move moved_id (THIS_YEAR + 2) back into unopened THIS_YEAR + 1
    # via composite edit -> succeeds cleanly and opens THIS_YEAR + 1 in ascending lock order!
    gap_edit = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/sammensatt/{moved_id}",
        json={
            "occurred_on": f"{THIS_YEAR + 1}-06-15",
            "description": "Flyttet tilbake til år +1",
            "lines": [
                {"type_code": "kontorrekvisita", "gross_amount": "300.00"},
                {"type_code": "datakostnad", "gross_amount": "200.00"},
            ],
        },
    )
    assert gap_edit.status_code == 201, gap_edit.text
    assert gap_edit.json()["occurred_on"] == f"{THIS_YEAR + 1}-06-15"
    assert THIS_YEAR + 1 in client.portal.call(_list_years)


# --- 5. Sub-øre rejection on cashflow & composite schemas (session + agent gate) -----


def test_cashflow_schemas_reject_sub_ore_immediately_for_session_and_agent_gate(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p6-sub-ore@example.no")["id"]
    hdr = agent_header(client, cid, scopes=("read",), approval_scopes=("write", "post"))

    bad_single_payloads = [
        {
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-04-10",
            "gross_amount": "100.005",
            "description": "Sub-øre brutto",
        },
        {
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-04-10",
            "gross_amount": "100.000",
            "description": "Tre desimaler",
        },
        {
            "type_code": "varekjop",
            "occurred_on": f"{THIS_YEAR}-04-10",
            "gross_amount": "100.00",
            "vat_amount": "10.005",
            "description": "Sub-øre mva",
        },
    ]
    for payload in bad_single_payloads:
        direct = write(client, "POST", f"/api/v1/companies/{cid}/cashflow", json=payload)
        assert direct.status_code == 422, f"Expected 422 for {payload}: {direct.text}"

        via_agent = client.post(
            f"/api/v1/companies/{cid}/cashflow",
            headers=hdr,
            json=payload,
        )
        assert via_agent.status_code == 422, (
            f"Agent gate should refuse sub-øre immediately (not 202): {via_agent.text}"
        )

    bad_comp = {
        "occurred_on": f"{THIS_YEAR}-04-10",
        "description": "Sammensatt sub-øre",
        "lines": [
            {"type_code": "varekjop", "gross_amount": "50.005"},
            {"type_code": "bankgebyr", "gross_amount": "10.00"},
        ],
    }
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/cashflow/sammensatt", json=bad_comp
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/v1/companies/{cid}/cashflow/sammensatt",
            headers=hdr,
            json=bad_comp,
        ).status_code
        == 422
    )


# --- 6. Bank-moving voucher type labels in _label_for & GET /cashflow/summary --------


def test_label_for_and_summary_cover_bank_moving_voucher_types(client: TestClient) -> None:
    expected_labels = {
        SUPPLIER_PREPAYMENT_VOUCHER_TYPE: "Forskuddsbetaling til leverandør",
        VERDIPAPIR_TRANSFER_VOUCHER_TYPE: "Kontooverføring",
        CARD_TX_VOUCHER_TYPE: "Firmakortkjøp",
        CARD_SETTLEMENT_VOUCHER_TYPE: "Firmakortoppgjør",
        REISE_PAYOUT_VOUCHER_TYPE: "Utbetaling av reiseregning og utlegg",
        NAV_REFUND_PAYOUT_VOUCHER_TYPE: "Utbetaling av NAV-refusjon",
        LOAN_DRAWDOWN_VOUCHER_TYPE: "Låneutbetaling",
        LOAN_EXPANSION_VOUCHER_TYPE: "Låneutvidelse",
        LOAN_INSTALMENT_VOUCHER_TYPE: "Terminbeløp på lån",
        LOAN_EXTRA_REPAYMENT_VOUCHER_TYPE: "Ekstraordinært avdrag på lån",
        LOAN_INTEREST_VOUCHER_TYPE: "Renter på lån",
        DIVIDEND_PAYOUT_VOUCHER_TYPE: "Utbytteutbetaling",
        VERDIPAPIR_BUY_VOUCHER_TYPE: "Kjøp av verdipapir",
        VERDIPAPIR_SELL_VOUCHER_TYPE: "Salg av verdipapir",
        VERDIPAPIR_DIVIDEND_VOUCHER_TYPE: "Utbytte fra verdipapir",
    }
    for code, label in expected_labels.items():
        assert _label_for(code) == label

    # End-to-end check: post a supplier prepayment on 1920 and inspect GET /cashflow/summary.
    cid = _setup_company(client, email="p6-summary-labels@example.no")["id"]
    sup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Forskudd Leverandør AS"},
    )
    assert sup.status_code == 201, sup.text
    party_id = sup.json()["id"]

    prep = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/forskudd",
        json={
            "party_id": party_id,
            "payment_date": f"{THIS_YEAR}-04-15",
            "amount": "2500.00",
            "description": "Forskudd på vareleveranse",
        },
    )
    assert prep.status_code == 201, prep.text

    summary = client.get(
        f"/api/v1/companies/{cid}/cashflow/summary",
        params={"financial_year": THIS_YEAR},
    )
    assert summary.status_code == 200, summary.text
    by_type = {item["type_code"]: item for item in summary.json()["by_type"]}
    assert SUPPLIER_PREPAYMENT_VOUCHER_TYPE in by_type
    assert (
        by_type[SUPPLIER_PREPAYMENT_VOUCHER_TYPE]["type_label"]
        == "Forskuddsbetaling til leverandør"
    )
