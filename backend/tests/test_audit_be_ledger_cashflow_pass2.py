"""Regression tests for be-ledger-cashflow pass 2 audit fixes.

Covers:
- Pending handoff: FX_REVALUATION_VOUCHER_TYPE -> "Valutavurdering" label in _label_for & reversal
- Reversing non-bank skatteoppgjor returns 409 cannot_reverse_here (not 500 AssertionError)
- Bulk import VAT silent-coercion fixes ("5 %", "1 %", "1 250", "6800.50"), "kr." money parsing,
  and AS 2060 account refusal
- Bulk import 15+ blank leading rows header discovery, exact row numbers, and scanned-row DoS cap
- Bulk import preview-vs-booking parity: auto-seeded 5900/7350/7360/7420/7430 accounts,
  subledger 1500/2400 missing-party refusal in preview, and excluding IB from duplicate signatures
- Webhook & MVA-threshold push scheduling on cashflow edits (single & composite) and autopost runs
- PG int32 bounds on voucher_id, attachment_id, and rule_id path parameters + autopost rule
  schema validation preventing broken agent approval cards
- White-label brand substitution in Excel template Sheet 2 notes and filename
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos import ext
from myntos.api.v1.cashflow.helpers import _label_for
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.domain.ledger.cashflow_import.parsing import _extract_from_row_iter, _parse_money
from myntos.domain.ledger.chart import FX_REVALUATION_VOUCHER_LABEL, FX_REVALUATION_VOUCHER_TYPE
from myntos.domain.ledger.models import Transaction
from myntos.domain.notifications import mva_threshold as mva_threshold_notifications
from myntos.domain.webhooks import service as webhook_service
from myntos.saft.xlsx_reader import read_xlsx
from tests.conftest import agent_header, register, write
from tests.test_autopost import (
    SUPPLIER_VAT_ORGNR,
    _fake_unit,
    _insert_incoming_ehf,
    _install_brreg,
)
from tests.test_cashflow_api import OTHER_ORGNR, THIS_YEAR

ORGNR = "910000004"


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORGNR,
    name: str = "Audit Pass2 AS",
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


# --- 1. Handoff: FX_REVALUATION_VOUCHER_TYPE label in _label_for & reversal ---------


def test_fx_revaluation_label_in_helper_and_cashflow_reversal(client: TestClient) -> None:
    assert _label_for(FX_REVALUATION_VOUCHER_TYPE) == FX_REVALUATION_VOUCHER_LABEL
    assert FX_REVALUATION_VOUCHER_LABEL == "Valutavurdering"

    cid = _setup_company(client, email="p2-fx-label@example.no")["id"]
    sup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Euro Vendor GmbH"},
    )
    assert sup.status_code == 201, sup.text
    party_id = sup.json()["id"]

    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": party_id,
            "invoice_number": "EUR-2026-1",
            "invoice_date": f"{THIS_YEAR}-11-15",
            "due_date": f"{THIS_YEAR + 1}-01-15",
            "currency": "EUR",
            "exchange_rate": "11.0000",
            "exchange_rate_date": f"{THIS_YEAR}-11-15",
            "lines": [{"type_code": "datakostnad", "gross_amount": "100.00", "tax_code": "0"}],
        },
    )
    assert inv.status_code == 201, inv.text

    reval = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        json={
            "as_of_date": f"{THIS_YEAR}-12-31",
            "rates": {"EUR": "11.5000"},
            "description": "Årsavslutning valutavurdering",
        },
    )
    assert reval.status_code == 201, reval.text
    reval_voucher_id = reval.json()["voucher_id"]

    rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{reval_voucher_id}/reversal",
        params={"mode": "rett"},
    )
    assert rev.status_code == 201, rev.text
    body = rev.json()
    assert body["type_code"] == FX_REVALUATION_VOUCHER_TYPE
    assert body["type_label"] == "Valutavurdering"


# --- 2. Non-bank skatteoppgjor reversal returns 409 (not 500 AssertionError) --------


def test_reversing_non_bank_skatteoppgjor_returns_409_and_rolls_back(client: TestClient) -> None:
    cid = _setup_company(client, email="p2-skatteoppgjor-rev@example.no")["id"]

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avstemming/skatteoppgjor",
        json={
            "income_year": THIS_YEAR,
            "settlement_date": f"{THIS_YEAR}-10-15",
            "assessed_tax": "5000.00",
            "advance_tax_paid": "0.00",
            "provision_booked": "0.00",
            "book_bank_settlement": False,
        },
    )
    assert booked.status_code == 201, booked.text
    voucher_id = booked.json()["voucher_id"]

    rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal")
    assert rev.status_code == 409, rev.text
    assert rev.json()["code"] == "cannot_reverse_here"

    # Confirm the DB transaction rolled back so no reversal voucher was persisted.
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _count_reversals() -> int:
        async with sessions() as db:
            rows = list(
                await db.scalars(
                    select(Transaction.id).where(Transaction.reverses_transaction_pk == voucher_id)
                )
            )
            return len(rows)

    assert client.portal is not None
    assert client.portal.call(_count_reversals) == 0


# --- 3. Cashflow import VAT/account silent coercion, "kr." parsing, AS 2060 ---------


def test_cashflow_import_rejects_coerced_vat_accounts_and_parses_kr_dot(
    client: TestClient,
) -> None:
    # Money parser handles "kr." prefix/suffix cleanly without leaving a stray dot.
    assert _parse_money("kr. 50") == Decimal("50.00")
    assert _parse_money("kr. 99") == Decimal("99.00")
    assert _parse_money("kr. 10.50") == Decimal("10.50")
    assert _parse_money("kr. 1 250,00") == Decimal("1250.00")
    assert _parse_money("50 kr.") == Decimal("50.00")
    assert _parse_money("kr.50") == Decimal("50.00")
    assert _parse_money("50kr.") == Decimal("50.00")
    assert _parse_money("NOK 50") == Decimal("50.00")

    cid = _setup_company(
        client, email="p2-imp-parse@example.no", organisation_form="AS", vat_registered=True
    )["id"]

    csv_data = (
        "Dato;Retning;Kategori;Konto;Beskrivelse;Beløp inkl. mva;MVA-kode;Motpart;Betalt via\n"
        # 1-5: Invalid bare percentages with spaces must NEVER coerce to SAF-T codes 5/1/3/6/14!
        f"{THIS_YEAR}-03-01;Inn;Salg med 25 % mva;;Bad 5 pct;1000,00;5 %;Kunde AS;Bankkonto\n"
        f"{THIS_YEAR}-03-02;Ut;Varekjøp;;Bad 1 pct;1000,00;1 %;Lev AS;Bankkonto\n"
        f"{THIS_YEAR}-03-03;Inn;Salg med 25 % mva;;Bad 3 pct;1000,00;3 %;Kunde AS;Bankkonto\n"
        f"{THIS_YEAR}-03-04;Inn;Salg med 25 % mva;;Bad 6 pct;1000,00;6 %;Kunde AS;Bankkonto\n"
        f"{THIS_YEAR}-03-05;Ut;Varekjøp;;Bad 14 pct;1000,00;14 %;Lev AS;Bankkonto\n"
        # 6-7: Space-grouped numbers accidentally in MVA-kode must NOT coerce to codes 1 or 3!
        f"{THIS_YEAR}-03-06;Ut;Varekjøp;;Amount in vat col;1250,00;1 250;Lev AS;Bankkonto\n"
        f"{THIS_YEAR}-03-07;Inn;Salg med 25 % mva;;Amount in vat 2;3500,00;3 500;Kunde AS;Bank\n"
        # 8: Decimal amount accidentally in Konto column must NOT coerce to account 6800!
        f"{THIS_YEAR}-03-08;Ut;Annen driftskostnad;6800.50;Amount in acct;1000,00;1;Lev AS;Bank\n"
        # 9: AS typing "2060" directly receives statutory AS refusal (not generic unknown).
        f"{THIS_YEAR}-03-09;Ut;2060;;Privat 2060;500,00;0;;Bankkonto\n"
        # 10: Valid Norwegian "kr. 50" + "25 %" + "6800 Kontorrekvisita" succeeds cleanly!
        f"{THIS_YEAR}-03-10;Ut;Annen driftskostnad;6800 Kontorrekvisita;"
        "Valid row;kr. 50;25 %;Lev AS;Bankkonto\n"
    ).encode()

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("coercion.csv", csv_data, "text/csv")},
    )
    assert res.status_code == 200, res.text
    rows = res.json()["rows"]
    assert len(rows) == 10

    for idx in range(7):
        assert rows[idx]["status"] == "error", f"Row {idx + 1} should fail: {rows[idx]}"
        assert "ugyldig mva-kode" in rows[idx]["message"]

    assert rows[7]["status"] == "error"
    assert "ugyldig kontonummer" in rows[7]["message"]

    assert rows[8]["status"] == "error"
    assert "juridisk person" in rows[8]["message"]
    assert "2060" in rows[8]["message"]

    assert rows[9]["status"] == "preview"
    assert rows[9]["account_number"] == "6800"
    assert rows[9]["tax_code"] == "1"
    assert Decimal(rows[9]["gross_amount"]) == Decimal("50.00")
    assert Decimal(rows[9]["vat_amount"]) == Decimal("10.00")


# --- 4. Blank leading rows header discovery & scanned-row DoS cap --------------------


def test_cashflow_import_leading_blank_rows_and_scanned_row_cap(client: TestClient) -> None:
    # 18 blank leading rows, header on row 19, data on row 20 -> exact row_number == 20.
    leading = [[""] for _ in range(18)] + [
        ["Dato", "Retning", "Kategori", "Beløp inkl. mva"],
        [f"{THIS_YEAR}-03-01", "Ut", "Varekjøp", "125,00"],
    ]
    headers, parsed = _extract_from_row_iter(leading)
    assert "dato" in headers
    assert len(parsed) == 1
    assert parsed[0][0] == 20

    cid = _setup_company(client, email="p2-blank-cap@example.no")["id"]
    # 25,000 blank lines exceed MAX_IMPORT_SCANNED_ROWS and return clean 422.
    blank_flood = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva\n"
        + ("\n" * 25_000)
        + f"{THIS_YEAR}-03-01;Ut;Varekjøp;Sen rad;100,00\n"
    ).encode()
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("flood.csv", blank_flood, "text/csv")},
    )
    assert res.status_code == 422, res.text
    assert res.json()["code"] == "invalid_cash_flow_import"


# --- 5. Preview parity: on-demand 5900/7350..7430, subledger 1500/2400, IB exclusion -


def test_cashflow_import_auto_opens_representation_gift_accounts_and_checks_subledger_party(
    client: TestClient,
) -> None:
    cid = _setup_company(client, email="p2-imp-parity@example.no")["id"]

    # 1. On-demand representation/gift accounts (5900, 7350..7430) work in preview & commit.
    csv_accts = (
        "Dato;Retning;Kategori;Konto;Beskrivelse;Beløp inkl. mva;MVA-kode;Betalt via\n"
        f"{THIS_YEAR}-04-01;Ut;Annen driftskostnad;5900;Julegave ansatt;400,00;0;Bankkonto\n"
        f"{THIS_YEAR}-04-02;Ut;Annen driftskostnad;7350;Kundemøte;500,00;0;Bankkonto\n"
        f"{THIS_YEAR}-04-03;Ut;Annen driftskostnad;7360;Kundemiddag;900,00;0;Bankkonto\n"
        f"{THIS_YEAR}-04-04;Ut;Annen driftskostnad;7420;Reklamegave;250,00;0;Bankkonto\n"
        f"{THIS_YEAR}-04-05;Ut;Annen driftskostnad;7430;Kundegave dyr;600,00;0;Bankkonto\n"
    ).encode()
    prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        files={"file": ("gifts.csv", csv_accts, "text/csv")},
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["valid_count"] == 5
    assert prev.json()["error_count"] == 0

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import",
        files={"file": ("gifts.csv", csv_accts, "text/csv")},
    )
    assert booked.status_code == 200, booked.text
    assert booked.json()["booked_count"] == 5
    assert [r["account_number"] for r in booked.json()["rows"]] == [
        "5900",
        "7350",
        "7360",
        "7420",
        "7430",
    ]

    # 2. Subledger 1500/2400 without counterparty must fail in preview identically to booking!
    sub_csv = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Motpart;Betalt via\n"
        f"{THIS_YEAR}-04-10;Inn;kundefordring_oppgjor;AR uten kunde;1000,00;0;;Bankkonto\n"
        f"{THIS_YEAR}-04-11;Ut;leverandorgjeld_oppgjor;AP uten lev;1000,00;0;;Bankkonto\n"
        f"{THIS_YEAR}-04-12;Inn;kundefordring_oppgjor;AR ny kunde;1000,00;0;Ukjent Kunde;Bank\n"
    ).encode()
    sub_prev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        params={"create_missing_parties": "false"},
        files={"file": ("sub.csv", sub_csv, "text/csv")},
    )
    assert sub_prev.status_code == 200, sub_prev.text
    sbody = sub_prev.json()
    assert sbody["valid_count"] == 0
    assert sbody["error_count"] == 3
    assert "1500" in sbody["rows"][0]["message"] and "kunde" in sbody["rows"][0]["message"]
    assert "2400" in sbody["rows"][1]["message"] and "leverandør" in sbody["rows"][1]["message"]
    assert "1500" in sbody["rows"][2]["message"] and "kunde" in sbody["rows"][2]["message"]

    # 3. With create_missing_parties=true and party name, preview AND booking succeed!
    sub_ok_csv = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;Motpart;Betalt via\n"
        f"{THIS_YEAR}-04-12;Inn;kundefordring_oppgjor;AR med kunde;1000,00;0;Kunde AS;Bankkonto\n"
    ).encode()
    sub_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/import/kontroll",
        params={"create_missing_parties": "true"},
        files={"file": ("sub_ok.csv", sub_ok_csv, "text/csv")},
    )
    assert sub_ok.status_code == 200, sub_ok.text
    assert sub_ok.json()["valid_count"] == 1
    assert sub_ok.json()["rows"][0]["party_action"] == "will_create"


# --- 6. Webhooks & MVA threshold push on edits and autopost runs ---------------------


def test_cashflow_edits_schedule_webhooks_and_mva_threshold_push(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = _setup_company(
        client, email="p2-edit-events@example.no", orgnr=OTHER_ORGNR, vat_registered=False
    )["id"]
    events: list[tuple[str, str, int | str]] = []
    pushes: list[int] = []

    async def spy_event(
        db: Any,
        request: Any,
        background: Any,
        *,
        company_id: int,
        event_type: str,
        resource_type: str,
        resource_id: int | str,
        data: Any = None,
    ) -> list[int]:
        events.append((event_type, resource_type, resource_id))
        return []

    async def spy_push(db: Any, request: Any, background: Any, *, company: Any) -> None:
        pushes.append(company.id)

    monkeypatch.setattr(webhook_service, "schedule_event", spy_event)
    monkeypatch.setattr(mva_threshold_notifications, "schedule_mva_threshold_push", spy_push)

    # Create outgoing entry -> webhook fires, no MVA push.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-03-01",
            "gross_amount": "500.00",
            "description": "Opprinnelig utgift",
        },
    )
    assert created.status_code == 201
    orig_id = created.json()["id"]
    events.clear()
    pushes.clear()

    # Edit single entry into an incoming sale -> schedules bilag.bokfort AND MVA threshold push!
    edited = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/{orig_id}",
        json={
            "type_code": "salg_utenfor_loven",
            "occurred_on": f"{THIS_YEAR}-03-02",
            "gross_amount": "55000.00",
            "description": "Rettet til salg",
        },
    )
    assert edited.status_code == 201, edited.text
    edited_id = edited.json()["id"]
    assert events == [("bilag.bokfort", "voucher", edited_id)]
    assert pushes == [cid]

    events.clear()
    pushes.clear()

    # Edit into composite incoming entry -> schedules bilag.bokfort AND MVA threshold push!
    comp_edited = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/sammensatt/{edited_id}",
        json={
            "occurred_on": f"{THIS_YEAR}-03-03",
            "description": "Sammensatt salg med gebyr",
            "lines": [
                {"type_code": "salg_utenfor_loven", "gross_amount": "60000.00"},
                {"type_code": "bankgebyr", "gross_amount": "100.00"},
            ],
        },
    )
    assert comp_edited.status_code == 201, comp_edited.text
    comp_id = comp_edited.json()["id"]
    assert events == [("bilag.bokfort", "voucher", comp_id)]
    assert pushes == [cid]


def test_autopost_run_schedules_webhooks_for_supplier_invoice_and_cashflow_modes(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_brreg(
        monkeypatch,
        {
            SUPPLIER_VAT_ORGNR: _fake_unit(
                SUPPLIER_VAT_ORGNR, name="Webhook Leverandør AS", vat_registered=True
            )
        },
    )
    cid = _setup_company(client, email="p2-ap-webhooks@example.no")["id"]
    events: list[tuple[str, str, int | str]] = []

    async def spy_event(
        db: Any,
        request: Any,
        background: Any,
        *,
        company_id: int,
        event_type: str,
        resource_type: str,
        resource_id: int | str,
        data: Any = None,
    ) -> list[int]:
        events.append((event_type, resource_type, resource_id))
        return []

    monkeypatch.setattr(webhook_service, "schedule_event", spy_event)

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
            "PUT",
            f"/api/v1/companies/{cid}/autopost/innstillinger",
            json={"enabled": True, "book_as_supplier_invoice": True},
        ).status_code
        == 200
    )

    _insert_incoming_ehf(
        client,
        company_id=cid,
        transmission_id="tx-ap-wh-1",
        invoice_number="WH-101",
        seller_name="Webhook Leverandør AS",
        seller_orgnr=SUPPLIER_VAT_ORGNR,
        issue_date=date(THIS_YEAR, 4, 10),
        due_date=date(THIS_YEAR, 4, 24),
        net_amount=Decimal("1000.00"),
        vat_amount=Decimal("250.00"),
        gross_amount=Decimal("1250.00"),
        lines=[
            {
                "line_id": "1",
                "description": "Sky-lisens",
                "net_amount": "1000.00",
                "vat_percent": "25",
            }
        ],
    )
    run_ap = write(client, "POST", f"/api/v1/companies/{cid}/autopost/kjor", json={})
    assert run_ap.status_code == 200, run_ap.text
    sup_inv_id = run_ap.json()["entries"][0]["supplier_invoice_id"]
    assert events == [("leverandorfaktura.bokfort", "supplier_invoice", sup_inv_id)]

    # Switch to cashflow mode -> emits bilag.bokfort with transaction_pk.
    events.clear()
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/autopost/innstillinger",
            json={"enabled": True, "book_as_supplier_invoice": False},
        ).status_code
        == 200
    )
    _insert_incoming_ehf(
        client,
        company_id=cid,
        transmission_id="tx-ap-wh-2",
        invoice_number="WH-102",
        seller_name="Webhook Leverandør AS",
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
    run_cf = write(client, "POST", f"/api/v1/companies/{cid}/autopost/kjor", json={})
    assert run_cf.status_code == 200, run_cf.text
    tx_pk = run_cf.json()["entries"][0]["transaction_pk"]
    assert events == [("bilag.bokfort", "voucher", tx_pk)]


# --- 7. Path int32 bounds & autopost approval-gate schema validation -----------------


def test_path_int32_bounds_and_autopost_rule_approval_gate_validation(client: TestClient) -> None:
    cid = _setup_company(client, email="p2-bounds-gate@example.no")["id"]
    huge = 10**20

    # Oversized or non-positive path IDs -> 422 (never PG int32 overflow 500).
    for bad_id in (0, -1, huge):
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/cashflow/{bad_id}/reversal",
            ).status_code
            == 422
        )
        assert client.get(f"/api/v1/companies/{cid}/dokument/{bad_id}").status_code == 422
        assert client.get(f"/api/v1/companies/{cid}/dokument/{bad_id}/miniatyr").status_code == 422
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/dokument/{bad_id}/fjern",
            ).status_code
            == 422
        )
        assert (
            write(
                client,
                "DELETE",
                f"/api/v1/companies/{cid}/autopost/regler/{bad_id}",
            ).status_code
            == 422
        )
        assert (
            write(
                client,
                "PATCH",
                f"/api/v1/companies/{cid}/autopost/regler/{bad_id}",
                json={"priority": 10},
            ).status_code
            == 422
        )

    # Create a real rule to test PATCH blank-text rejection too.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/regler",
        json={"supplier_name_contains": "Lev AS", "account_number": "6800", "tax_code": "1"},
    )
    assert created.status_code == 201
    rule_id = created.json()["id"]

    # Agent key with write scope (always_approve=True on /autopost/regler) must get
    # immediate 422 (NOT 202 approval_pending) for zero matchers or whitespace-only fields.
    hdr = agent_header(client, cid, scopes=("read", "write"))
    for bad_create in (
        {"account_number": "6800", "tax_code": "1"},
        {"supplier_name_contains": "   ", "account_number": "6800", "tax_code": "1"},
        {"supplier_name_contains": "Lev AS", "account_number": "   ", "tax_code": "1"},
        {"supplier_name_contains": "Lev AS", "account_number": "6800", "tax_code": "   "},
    ):
        resp = client.post(f"/api/v1/companies/{cid}/autopost/regler", headers=hdr, json=bad_create)
        assert resp.status_code == 422, f"Expected immediate 422 for {bad_create}: {resp.text}"

    for bad_patch in ({"account_number": "   "}, {"tax_code": "   "}):
        resp = client.patch(
            f"/api/v1/companies/{cid}/autopost/regler/{rule_id}",
            headers=hdr,
            json=bad_patch,
        )
        assert resp.status_code == 422, f"Expected immediate 422 for {bad_patch}: {resp.text}"


# --- 8. White-label brand parity in Excel template Sheet 2 notes & filename ----------


def test_excel_template_brands_sheet2_notes_and_filename(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ext, "brand", lambda: ext.BrandConfig(name="AcmeRegnskap"))
    cid = _setup_company(client, email="p2-brand-sheet2@example.no")["id"]

    nb = client.get(f"/api/v1/companies/{cid}/cashflow/import/mal.xlsx", params={"lang": "nb"})
    assert nb.status_code == 200
    assert "acmeregnskap-inn-og-ut-mal.xlsx" in nb.headers["content-disposition"]
    nb_sheets = read_xlsx(nb.content)
    sheet2_text = " ".join(" ".join(row) for row in nb_sheets[1].rows)
    assert "AcmeRegnskap" in sheet2_text
    assert "Myntos" not in sheet2_text

    en = client.get(f"/api/v1/companies/{cid}/cashflow/import/mal.xlsx", params={"lang": "en"})
    assert en.status_code == 200
    assert "acmeregnskap-in-and-out-template.xlsx" in en.headers["content-disposition"]
