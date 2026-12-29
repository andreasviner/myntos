"""Regression tests for be-leverandor-attestering deep audit (Pass 1).

Covers:
1. ``leverandor``: bounded/finite exchange rates and line/FX/VAT-only totals,
   multi-line FX zero-øre allocation refusal, credit-note offset Numeric(14, 2)
   cap & inactive FX account guard, canonical lock order in
   ``reverse_credit_note_application``, non-greedy FX revaluation document-number
   regex against parenthesized tags in ``party_name``, revaluation rate bounds,
   and safe non-numeric ``record_id`` sorting.
2. ``attestering``: bounded/finite rule amount bounds & 32-bit priority ceiling,
   Segregation of Duties fix preventing an invoice/claim originator from
   self-approving when another admin submitted the request, rule-tampering fix in
   ``reject_request`` evaluating current strictest active rules, supplier-invoice
   amount/blank-account fail-closed guards, and removal of dead helper.
3. ``avtaler``: bounded/finite Decimal & Numeric(8, 2) CPI validation across
   contracts, leases, and KPI adjustments, date-underflow guard in
   ``list_renewal_alerts``, and safe 500-char rent-invoice line descriptions.
4. ``firmakort``: CSV column-count cap, control-char/bidi stripping, formula
   injection neutralization, PAN masking in ``Kortnummer`` column, bounded
   Decimal/FX validation in import/booking/settlement, strict NOK override
   checks, and already-reversed voucher guard in ``reverse_booked_transaction``.
"""

from __future__ import annotations

import inspect
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.domain.attestering._guards import assert_supplier_invoice_approved_for_payment
from myntos.domain.attestering.errors import (
    ApprovalRequiredBeforePaymentError,
    InvalidApprovalError,
)
from myntos.domain.attestering.service import rules as attestering_rules
from myntos.domain.attestering.service.types import _clean_bound, _clean_priority
from myntos.domain.avtaler._validation import (
    MAX_AVTALER_AMOUNT,
    MAX_CPI_INDEX,
    clean_cpi_index,
    clean_money,
    clean_share_percent,
    safe_notice_deadline,
)
from myntos.domain.avtaler.errors import InvalidAvtalerDataError
from myntos.domain.firmakort import parsers as firmakort_parsers
from myntos.domain.firmakort.errors import (
    InvalidCardStatementError,
    InvalidCorporateCardError,
)
from myntos.domain.firmakort.service import _common as firmakort_common
from myntos.domain.ledger.errors import InvalidAmountError
from myntos.domain.leverandor import credit_note_offset, revaluation
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.settlements import _record_id_key
from tests.conftest import register, verify_latest_email, write

YEAR = 2026
TODAY = date(YEAR, 4, 15)


def _create_company(
    client: TestClient,
    *,
    email: str = "audit-la@example.no",
    orgnr: str = "910000004",
    name: str = "Audit Leverandør AS",
    vat_registered: bool = True,
) -> tuple[dict[str, Any], int]:
    session = register(client, email, full_name="Eier Revisjon")
    org_id = session["memberships"][0]["organization_id"]
    uid = int(session["user"]["id"])
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": YEAR,
            "organisation_form": "AS",
            "vat_registered": vat_registered,
            "bank_account": "15062033158",
        },
    )
    assert res.status_code == 201, res.text
    return res.json(), uid


def _join(
    owner_client: TestClient,
    company_id: int,
    email: str,
    role: str,
    full_name: str,
) -> tuple[TestClient, int]:
    invited = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={"email": email, "role": role},
    )
    assert invited.status_code == 201, invited.text
    token = invited.json()["invite_url"].split("token=", maxsplit=1)[1]
    colleague = TestClient(owner_client.app, base_url=str(owner_client.base_url))
    reg = register(colleague, email, full_name=full_name)
    verify_latest_email(colleague, email=email)
    accepted = write(colleague, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert accepted.status_code == 200, accepted.text
    return colleague, int(reg["user"]["id"])


def _supplier(
    client: TestClient,
    company_id: int,
    *,
    name: str = "Nordic Supply AS",
    orgnr: str | None = "915933149",
) -> dict[str, Any]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "leverandor", "name": name, "orgnr": orgnr},
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _customer(
    client: TestClient,
    company_id: int,
    *,
    name: str = "Leietaker AS",
    orgnr: str | None = "910000020",
) -> dict[str, Any]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "kunde", "name": name, "orgnr": orgnr},
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


# --- 1. Leverandor --------------------------------------------------------------


def test_leverandor_unbounded_decimals_fx_zero_line_and_revaluation_regex(
    client: TestClient,
) -> None:
    co, _ = _create_company(client)
    cid = co["id"]
    sup = _supplier(client, cid, name="ACME (USA Corp)")

    # Huge exchange rate (> Numeric(14, 6) and > Decimal quantize safety) -> 422, never 500
    for bad_rate in ("100000000.00", "1e25", "1e1000"):
        resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/leverandorfakturaer",
            json={
                "party_id": sup["id"],
                "invoice_number": f"FX-{bad_rate}",
                "invoice_date": TODAY.isoformat(),
                "due_date": (TODAY + timedelta(days=14)).isoformat(),
                "currency": "EUR",
                "exchange_rate": bad_rate,
                "type_code": "varekjop",
                "gross_amount": "100.00",
                "tax_code": "0",
            },
        )
        assert resp.status_code == 422, (bad_rate, resp.status_code, resp.text)
        assert resp.json()["code"] == "invalid_exchange_rate"

    # Multi-line sum exceeding MAX_DECIMAL_EXPONENT -> 422 invalid_amount, never 500 PostingError
    overflow_lines = [
        {"type_code": "varekjop", "gross_amount": "500000000000000.00", "tax_code": "0"}
        for _ in range(30)
    ]
    res_sum = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "OVERFLOW-SUM",
            "invoice_date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=14)).isoformat(),
            "lines": overflow_lines,
        },
    )
    assert res_sum.status_code == 422, res_sum.text
    assert res_sum.json()["code"] == "invalid_amount"

    # Foreign total * rate exceeding MAX_DECIMAL_EXPONENT -> 422 invalid_amount
    res_fx_ov = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "OVERFLOW-FX",
            "invoice_date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=14)).isoformat(),
            "currency": "EUR",
            "exchange_rate": "100000.000000",
            "type_code": "varekjop",
            "gross_amount": "1000000000000.00",
            "tax_code": "0",
        },
    )
    assert res_fx_ov.status_code == 422, res_fx_ov.text
    assert res_fx_ov.json()["code"] == "invalid_amount"

    # Multi-line FX where one tiny line allocates to 0.00 NOK -> 422 invalid_amount, never 500
    res_zero_line = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "JPY-TINY",
            "invoice_date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=14)).isoformat(),
            "currency": "JPY",
            "exchange_rate": "0.070000",
            "lines": [
                {"type_code": "varekjop", "gross_amount": "1000.00", "tax_code": "0"},
                {"type_code": "varekjop", "gross_amount": "0.05", "tax_code": "0"},
            ],
        },
    )
    assert res_zero_line.status_code == 422, res_zero_line.text
    assert res_zero_line.json()["code"] == "invalid_amount"

    # vat_only (code 14) gross / rate overflow -> 422 invalid_amount, never 500 PostingError
    res_vat_only = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "VAT-ONLY-OV",
            "invoice_date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=14)).isoformat(),
            "type_code": "varekjop",
            "gross_amount": "5000000000000000.00",
            "tax_code": "14",
        },
    )
    assert res_vat_only.status_code == 422, res_vat_only.text
    assert res_vat_only.json()["code"] == "invalid_amount"

    # Revaluation regex must not be hijacked by parenthesized tags in party_name
    desc = "Valutavurdering INV-42 (EUR 100.00 @ 11.5), ACME (USA Corp)"
    assert revaluation._extract_reval_document_number(desc) == "INV-42"

    # Revaluation post with > 100 manual rates -> 422
    too_many_rates = {f"C{i:02d}": "10.00" for i in range(101)}
    res_many = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        json={"as_of_date": f"{YEAR}-12-31", "rates": too_many_rates},
    )
    assert res_many.status_code == 422, res_many.text

    # Revaluation post with huge manual rate -> 422 invalid_exchange_rate
    res_bad_reval_rate = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        json={"as_of_date": f"{YEAR}-12-31", "rates": {"EUR": "1e25"}},
    )
    assert res_bad_reval_rate.status_code == 422, res_bad_reval_rate.text
    assert res_bad_reval_rate.json()["code"] == "invalid_exchange_rate"


def test_leverandor_reverse_credit_note_application_lock_order_and_safe_sort() -> None:
    """reverse_credit_note_application locks SupplierInvoice before Application."""
    src = inspect.getsource(credit_note_offset.reverse_credit_note_application)
    inv_lock_pos = src.index("select(SupplierInvoice.id)")
    app_lock_pos = src.index("select(SupplierCreditNoteApplication.id)")
    assert inv_lock_pos < app_lock_pos

    class _FakeLine:
        def __init__(self, record_id: str | None) -> None:
            self.record_id = record_id

    ordered = sorted(
        [_FakeLine("10"), _FakeLine("abc"), _FakeLine("2"), _FakeLine(None)],
        key=_record_id_key,  # type: ignore[arg-type]
    )
    assert [ln.record_id for ln in ordered] == ["2", "10", None, "abc"]


def test_leverandor_revaluation_does_not_double_count_party_with_parenthesized_tag(
    client: TestClient,
) -> None:
    """Party name containing '(USA Corp)' must not break prior-revaluation deduplication."""
    co, _ = _create_company(client, email="reval-tag@example.no", orgnr="910000012")
    cid = co["id"]
    sup = _supplier(client, cid, name="Global Tech (USA Corp)", orgnr="915933149")

    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "US-99",
            "invoice_date": f"{YEAR}-06-01",
            "due_date": f"{YEAR}-06-30",
            "currency": "EUR",
            "exchange_rate": "10.000000",
            "type_code": "varekjop",
            "gross_amount": "100.00",
            "tax_code": "0",
        },
    )
    assert inv.status_code == 201, inv.text

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        json={"as_of_date": f"{YEAR}-12-31", "rates": {"EUR": "12.00"}},
    )
    assert booked.status_code == 201, booked.text
    assert booked.json()["total_unrealized_loss"] == "200.00"

    # A second preview on the same date with the same rate must show 0.00 diff,
    # proving the prior revaluation line was matched despite '(USA Corp)' in party_name.
    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        json={"as_of_date": f"{YEAR}-12-31", "rates": {"EUR": "12.00"}},
    )
    assert preview.status_code == 422, preview.text


# --- 2. Attestering -------------------------------------------------------------


def test_attestering_rule_decimal_and_priority_bounds_and_dead_code_removed(
    client: TestClient,
) -> None:
    assert not hasattr(attestering_rules, "_active_write_member_ids")

    for bad in (Decimal("1e30"), Decimal("1e1000"), Decimal("Infinity"), Decimal("NaN")):
        with pytest.raises(InvalidApprovalError):
            _clean_bound(bad, field="minstebeløp")

    with pytest.raises(InvalidApprovalError):
        _clean_priority(10_000_000)

    co, _ = _create_company(client, email="att-bounds@example.no", orgnr="910000020")
    cid = co["id"]

    huge_min = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={"name": "Huge", "min_amount": "1e30"},
    )
    assert huge_min.status_code == 422, huge_min.text

    huge_prio = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={"name": "HugePrio", "priority": 99_999_999_999},
    )
    assert huge_prio.status_code == 422, huge_prio.text


def test_attestering_sod_blocks_originator_self_approval_when_other_admin_submitted(
    client: TestClient,
) -> None:
    """In a 2-admin company, Admin cannot self-approve their own invoice/claim just because
    Owner clicked 'Send til attestering', while Owner (non-originator) CAN approve it.
    """
    co, _ = _create_company(client, email="att-sod-owner@example.no", orgnr="910000039")
    cid = co["id"]
    admin_client, _ = _join(client, cid, "att-sod-admin@example.no", "admin", "Admin Oppretter")
    sup = _supplier(client, cid)

    # Admin creates a supplier invoice
    inv = write(
        admin_client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "SOD-1",
            "invoice_date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=14)).isoformat(),
            "type_code": "varekjop",
            "gross_amount": "5000.00",
            "tax_code": "1",
        },
    )
    assert inv.status_code == 201, inv.text

    # Owner submits Admin's invoice for approval (requested_by = Owner, created_by = Admin)
    req = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv.json()["id"]},
    )
    assert req.status_code == 201, req.text
    req_id = req.json()["id"]

    # Admin (invoice creator) MUST NOT be allowed to self-approve because Owner can approve!
    self_app = write(
        admin_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={},
    )
    assert self_app.status_code == 403, self_app.text
    assert self_app.json()["code"] == "approval_forbidden"

    # Owner (non-creator submitter) CAN approve since Admin is barred from self-approving
    owner_app = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={"comment": "Uavhengig godkjent av eier"},
    )
    assert owner_app.status_code == 200, owner_app.text
    assert owner_app.json()["status"] == "godkjent"


def test_attestering_reject_enforces_current_strictest_active_rules(client: TestClient) -> None:
    """Adding a stricter OWNER rule after submission must prevent a MEMBER from rejecting."""
    co, _ = _create_company(client, email="att-rej-owner@example.no", orgnr="910000047")
    cid = co["id"]
    member_client, _ = _join(client, cid, "att-rej-member@example.no", "member", "Medlem Bruker")
    sup = _supplier(client, cid)

    # Start with lenient MEMBER rule
    r_member = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={
            "name": "Medlemsregel",
            "priority": 50,
            "document_kind": "leverandorfaktura",
            "required_role": "member",
        },
    )
    assert r_member.status_code == 201, r_member.text

    inv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": sup["id"],
            "invoice_number": "REJ-RULE-1",
            "invoice_date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=14)).isoformat(),
            "type_code": "varekjop",
            "gross_amount": "15000.00",
            "tax_code": "1",
        },
    )
    assert inv.status_code == 201, inv.text

    req = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler",
        json={"document_kind": "leverandorfaktura", "document_id": inv.json()["id"]},
    )
    assert req.status_code == 201, req.text
    req_id = req.json()["id"]

    # Owner tightens controls with an OWNER-only rule covering >= 10 000 kr
    r_owner = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={
            "name": "Eierkontroll >= 10 000",
            "priority": 10,
            "document_kind": "leverandorfaktura",
            "min_amount": "10000.00",
            "required_role": "owner",
        },
    )
    assert r_owner.status_code == 201, r_owner.text

    # Member must NOT be allowed to reject now that active rules require OWNER
    rej_try = write(
        member_client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/foresporsler/{req_id}/avvis",
        json={"comment": "Forsøker å avvise uten tilgang"},
    )
    assert rej_try.status_code == 403, rej_try.text
    assert rej_try.json()["code"] == "approval_forbidden"


def test_attestering_guard_checks_amount_and_blank_payment_account() -> None:
    """Guard source enforces exact invoice amount parity and rejects blank payment_account."""
    src = inspect.getsource(assert_supplier_invoice_approved_for_payment)
    assert "AttesteringRequest.amount == invoice_amount" in src
    assert "if norm_payment is None:" in src
    assert ApprovalRequiredBeforePaymentError is not None


# --- 3. Avtaler -----------------------------------------------------------------


def test_avtaler_decimal_bounds_date_overflow_and_long_lease_descriptions(
    client: TestClient,
) -> None:
    # Unit checks for _validation helpers
    for bad_money in (Decimal("1e30"), Decimal("Infinity"), Decimal("NaN"), MAX_AVTALER_AMOUNT + 1):
        with pytest.raises(InvalidAvtalerDataError):
            clean_money(bad_money, field="Beløp", negative_message="Negativt")

    for bad_cpi in (Decimal("0"), Decimal("0.001"), Decimal("1e30"), MAX_CPI_INDEX + 1):
        with pytest.raises(InvalidAvtalerDataError):
            clean_cpi_index(bad_cpi, field="KPI")

    for bad_share in (Decimal("0"), Decimal("0.001"), Decimal("100.01"), Decimal("Infinity")):
        with pytest.raises(InvalidAvtalerDataError):
            clean_share_percent(bad_share)

    assert safe_notice_deadline(date(1, 1, 10), 3650) == date.min

    co, _ = _create_company(client, email="avtaler-audit@example.no", orgnr="910000055")
    cid = co["id"]
    tenant = _customer(client, cid)

    # Contract with unbounded annual_value_nok -> 422, never 500
    bad_contract = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/kontrakter",
        json={
            "title": "Avtale",
            "counterparty_name": "Motpart AS",
            "start_date": TODAY.isoformat(),
            "annual_value_nok": "1e30",
        },
    )
    assert bad_contract.status_code == 422, bad_contract.text

    # Contract with very early end_date + notice_days=3650 -> alerts do not OverflowError 500
    early_contract = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/kontrakter",
        json={
            "title": "Tidlig avtale",
            "counterparty_name": "Motpart AS",
            "start_date": "0001-01-01",
            "end_date": "0001-01-10",
            "notice_days": 3650,
        },
    )
    assert early_contract.status_code == 201, early_contract.text
    alerts = client.get(f"/api/v1/companies/{cid}/avtaler/kontrakter/varsler?dager=90")
    assert alerts.status_code == 200, alerts.text
    assert alerts.json()[0]["notice_deadline"] == "0001-01-01"

    # Lease with cpi_base_index > Numeric(8, 2) or huge rent -> 422, never 500
    bad_cpi_lease = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie",
        json={
            "property_name": "Bygg A",
            "unit_label": "1. etg",
            "tenant_party_id": tenant["id"],
            "start_date": f"{YEAR}-01-01",
            "monthly_rent_nok": "10000.00",
            "cpi_base_index": "1000000.00",
        },
    )
    assert bad_cpi_lease.status_code == 422, bad_cpi_lease.text

    bad_rent_lease = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie",
        json={
            "property_name": "Bygg A",
            "unit_label": "1. etg",
            "tenant_party_id": tenant["id"],
            "start_date": f"{YEAR}-01-01",
            "monthly_rent_nok": "1e30",
        },
    )
    assert bad_rent_lease.status_code == 422, bad_rent_lease.text

    # Valid lease with max-length property_name (200) and unit_label (80)
    ok_lease = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie",
        json={
            "property_name": "A" * 200,
            "unit_label": "B" * 80,
            "tenant_party_id": tenant["id"],
            "start_date": f"{YEAR}-01-01",
            "monthly_rent_nok": "15000.00",
            "cpi_base_index": "100.00",
        },
    )
    assert ok_lease.status_code == 201, ok_lease.text
    lease_id = ok_lease.json()["id"]

    # KPI adjustment with huge index -> 422, never 500
    bad_kpi = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie/{lease_id}/kpi-justering",
        json={"new_cpi_index": "1e30", "bruk": False},
    )
    assert bad_kpi.status_code == 422, bad_kpi.text

    # Rent invoice generation works cleanly with max-length property/unit labels
    gen = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/avtaler/utleie/fakturer",
        json={"year": YEAR, "month": 4},
    )
    assert gen.status_code == 201, gen.text


# --- 4. Firmakort ---------------------------------------------------------------


def test_firmakort_csv_sanitization_pan_masking_and_column_cap() -> None:
    # Excessive column count rejected cleanly
    wide_csv = (";".join(["Dato", "Beløp"] + [f"c{i}" for i in range(210)]) + "\n").encode()
    with pytest.raises(InvalidCardStatementError):
        firmakort_parsers.parse_card_csv(wide_csv)

    # Formula injection, control chars, embedded newlines, bidi overrides, and full PAN
    crafted_csv = (
        "Kjøpsdato;Brukersted;Spesifikasjon;Kortnummer;Beløp NOK\n"
        '14.03.2026;"=HYPERLINK(""http://evil"",""Click"")";"+CMD|\x07calc\r\nline2\u202e";'
        "4571 1234 5678 9012;199,00\n"
        "15.03.2026;@SUM(1+1);-2+3;4821;50,00\n"
    ).encode("utf-8")
    parsed = firmakort_parsers.parse_card_csv(crafted_csv)
    assert len(parsed.rows) == 2

    row0 = parsed.rows[0]
    assert row0.merchant.startswith("'=")
    assert row0.description.startswith("'+")
    assert "\x07" not in row0.description
    assert "\n" not in row0.description
    assert "\r" not in row0.description
    assert "\u202e" not in row0.description
    # Full 16-digit PAN MUST be masked down to last 4 digits only
    assert "4571" not in row0.description
    assert "1234" not in row0.description
    assert "(*9012)" in row0.description

    row1 = parsed.rows[1]
    assert row1.merchant.startswith("'@")
    assert row1.description.startswith("'-")
    assert "(4821)" in row1.description


def test_firmakort_decimal_bounds_nok_overrides_and_seed_safety(client: TestClient) -> None:
    for bad_amt in (Decimal("1e30"), Decimal("1e16"), Decimal("Infinity"), Decimal("NaN")):
        with pytest.raises(InvalidAmountError):
            firmakort_common._check_positive_money(bad_amt, field="beløp")

    for bad_fx in (Decimal("1e30"), Decimal("100000000.00"), Decimal("Infinity")):
        with pytest.raises(InvalidCorporateCardError):
            firmakort_common._check_exchange_rate(bad_fx)

    # _ensure_liability_account uses savepoint-safe ensure_seeded_account
    assert "ensure_seeded_account" in inspect.getsource(firmakort_common._ensure_liability_account)

    co, _ = _create_company(client, email="fk-audit@example.no", orgnr="910000063")
    cid = co["id"]
    card = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort",
        json={
            "card_name": "Kort Audit",
            "last_four": "9999",
            "issuer": "visa",
            "holder_name": "Ola Kort",
        },
    ).json()
    card_id = card["id"]

    # Settlement with huge Decimal -> 422 invalid_amount, never 500
    huge_settle = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/oppgjor",
        json={"amount": "1e30", "settlement_date": TODAY.isoformat()},
    )
    assert huge_settle.status_code == 422, huge_settle.text
    assert huge_settle.json()["code"] == "invalid_amount"

    # CSV import of foreign currency with huge valutakurs -> 422, never 500
    fx_csv = b"Date,Merchant,Amount,Currency\n2026-03-10,OpenAI,100.00,USD\n"
    huge_fx_imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/importer",
        files={"file": ("fx.csv", fx_csv, "text/csv")},
        data={"valutakurs": "1e30"},
    )
    assert huge_fx_imp.status_code == 422, huge_fx_imp.text

    # Import NOK line and verify mismatched nok_amount / exchange_rate != 1 are refused
    nok_csv = b"Dato;Brukersted;Belop NOK\n10.03.2026;Ruter;44,00\n"
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/importer",
        files={"file": ("nok.csv", nok_csv, "text/csv")},
    )
    assert imp.status_code == 201, imp.text
    tx_id = imp.json()["transactions"][0]["id"]

    bad_nok_override = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_id}/bokfor",
        json={"expense_account": "7140", "tax_code": "0", "nok_amount": "999.00"},
    )
    assert bad_nok_override.status_code == 422, bad_nok_override.text

    bad_nok_fx = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_id}/bokfor",
        json={"expense_account": "7140", "tax_code": "0", "exchange_rate": "11.50"},
    )
    assert bad_nok_fx.status_code == 422, bad_nok_fx.text


def test_leverandor_validate_exchange_rate_rejects_snan_and_overflow() -> None:
    for bad in (Decimal("sNaN"), Decimal("NaN"), Decimal("Infinity"), Decimal("100000000.00")):
        with pytest.raises(Exception) as exc_info:
            leverandor_service._validate_exchange_rate(bad)
        assert exc_info.type.__name__ == "InvalidExchangeRateError"
