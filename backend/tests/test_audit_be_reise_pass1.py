"""Regression tests for ``be-reise`` audit pass 1 findings.

Covers:
1. Segregation-of-duties self-approval fix in ``approve_claim`` (unlinked
   ``Employee.user_id IS NULL`` bypass, 2-manager no-deadlock, 3-manager
   four-eyes enforcement).
2. Open manual ``attestering`` workflow guards in ``approve_claim``,
   ``book_claim``, and ``payout_claim`` even when no automatic rule exists.
3. Finite & bounded ``Decimal`` validation across ``km``, money amounts,
   ``exchange_rate`` (explicit & derived), ``odometer``, and ``toll_amount``
   so extreme exponents never raise uncaught ``decimal.InvalidOperation`` or
   overflow PostgreSQL ``Numeric`` columns (HTTP 500).
4. Booking-time VAT registration check on both ``book_date`` and
   ``item.occurred_on`` (prevents unlawful deduction of pre-registration VAT).
5. Europe/Oslo timezone conversion in ``_default_posting_date`` for UTC-aware
   ``return_at`` values around midnight.
6. ``append_kjoring_trip`` whitespace rejection, ENK no-silent-override for
   ``statens_sats`` / ``employee_id``, and atomic in-session item updates.
7. AutoPASS CSV column cap, streaming header lookup, and XML/SAF-T control-char
   sanitization.
8. Printable PDF exact 2-decimal km and 1-decimal odometer formatting.
"""

from __future__ import annotations

import io
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.config import get_settings
from myntos.db.session import get_session
from myntos.domain.ledger.errors import InvalidAmountError
from myntos.domain.ledger.models import Company
from myntos.domain.reise import autopass, pdf, rates, service
from myntos.domain.reise.errors import InvalidTravelClaimError
from myntos.domain.reise.models import (
    ClaimStatus,
    ClaimType,
    ItemKind,
    TravelClaim,
)
from myntos.domain.reise.rates import RateScheme
from myntos.domain.reise.service.posting import _default_posting_date
from tests.conftest import register, verify_latest_email, write
from tests.test_reise import AS_ORGNR, ENK_ORGNR, _setup_company


def _add_member(
    owner_client: TestClient,
    company_id: int,
    *,
    email: str,
    role: str = "admin",
    full_name: str = "Leder To",
) -> tuple[TestClient, int]:
    """Invite and accept a new member on ``company_id``, returning (client, user_id)."""
    inv = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={"email": email, "role": role},
    )
    assert inv.status_code == 201, inv.text
    token = inv.json()["invite_url"].split("token=", maxsplit=1)[1]

    member_client = TestClient(owner_client.app, base_url=str(owner_client.base_url))
    reg = register(member_client, email=email, full_name=full_name)
    verify_latest_email(member_client, email=email)
    user_id = int(reg["user"]["id"])
    acc = write(member_client, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert acc.status_code == 200, acc.text
    return member_client, user_id


def _create_employee(
    client: TestClient,
    company_id: int,
    *,
    full_name: str,
    fnr: str,
    employee_number: str,
) -> int:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/ansatte",
        json={"full_name": full_name, "fnr": fnr, "employee_number": employee_number},
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


@pytest.fixture
def _pii_key(monkeypatch: pytest.MonkeyPatch) -> Any:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


# --- 1. Segregation of Duties in approve_claim ----------------------------------


def test_approve_claim_blocks_unlinked_employee_self_approval_and_avoids_2_manager_deadlock(
    client: TestClient, _pii_key: str
) -> None:
    del _pii_key
    company = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)
    cid = company["id"]
    admin2, admin2_uid = _add_member(
        client, cid, email="admin2-reise@fjord.no", role="admin", full_name="Admin To"
    )

    # Employee with NO linked user_id (default on POST /lonn/ansatte)
    unlinked_emp_id = _create_employee(
        client,
        cid,
        full_name="Eier Uten Kobling",
        fnr="26829398612",
        employee_number="1",
    )

    # Owner creates a claim linked to the unlinked employee row.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "employee_id": unlinked_emp_id,
            "claimant_name": "Eier Uten Kobling",
            "title": "Utlegg med ukoblet ansatt",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-10",
                    "description": "Hotell",
                    "gross_amount": "1500.00",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    claim_id = created.json()["id"]

    # Owner MUST NOT self-approve when another manager (admin2) exists!
    self_app = write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn")
    assert self_app.status_code == 403, self_app.text

    # Second manager CAN approve cleanly.
    other_app = write(admin2, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn")
    assert other_app.status_code == 200, other_app.text
    assert other_app.json()["status"] == "godkjent"

    # Now create an employee linked to admin2's user account (2-manager company).
    admin2_emp_id = _create_employee(
        client,
        cid,
        full_name="Admin To",
        fnr="08866995401",
        employee_number="2",
    )
    linked = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/lonn/ansatte/{admin2_emp_id}/bruker",
        json={"user_id": admin2_uid},
    )
    assert linked.status_code == 200, linked.text

    # Owner creates a claim on behalf of admin2 -> admin2 cannot self-approve,
    # and owner MUST NOT deadlock approving admin2's claim in a 2-manager company.
    claim_for_admin2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "employee_id": admin2_emp_id,
            "claimant_name": "Admin To",
            "title": "Reise for Admin To",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-11",
                    "description": "Tog",
                    "gross_amount": "450.00",
                }
            ],
        },
    )
    assert claim_for_admin2.status_code == 201, claim_for_admin2.text
    c2_id = claim_for_admin2.json()["id"]

    assert (
        write(admin2, "POST", f"/api/v1/companies/{cid}/reise/{c2_id}/godkjenn").status_code == 403
    )
    owner_ok = write(client, "POST", f"/api/v1/companies/{cid}/reise/{c2_id}/godkjenn")
    assert owner_ok.status_code == 200, owner_ok.text

    # With a 3rd manager (admin3), neither creator (owner) nor claimant (admin2)
    # may approve a new claim for admin2; independent admin3 approves it.
    admin3, _ = _add_member(
        client, cid, email="admin3-reise@fjord.no", role="admin", full_name="Admin Tre"
    )
    claim_3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "employee_id": admin2_emp_id,
            "claimant_name": "Admin To",
            "title": "Reise 3-leder",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-12",
                    "description": "Fly",
                    "gross_amount": "900.00",
                }
            ],
        },
    )
    assert claim_3.status_code == 201
    c3_id = claim_3.json()["id"]
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{c3_id}/godkjenn").status_code == 403
    )
    assert (
        write(admin2, "POST", f"/api/v1/companies/{cid}/reise/{c3_id}/godkjenn").status_code == 403
    )
    assert (
        write(admin3, "POST", f"/api/v1/companies/{cid}/reise/{c3_id}/godkjenn").status_code == 200
    )


# --- 2. Open manual attestering workflow guards ---------------------------------


def test_open_manual_attestering_blocks_direct_approve_book_and_payout(
    client: TestClient,
) -> None:
    # AS company with NO automatic attestering rules
    as_co = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)
    as_cid = as_co["id"]

    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{as_cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "Manuell attestering",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-10",
                    "description": "Kontorrekvisita",
                    "gross_amount": "350.00",
                }
            ],
        },
    )
    assert draft.status_code == 201
    claim_id = draft.json()["id"]

    sub = write(
        client,
        "POST",
        f"/api/v1/companies/{as_cid}/attestering/foresporsler",
        json={"document_kind": "reise", "document_id": claim_id},
    )
    assert sub.status_code == 201, sub.text
    req_id = sub.json()["id"]

    # Direct /godkjenn MUST be refused while attestering is open.
    direct_app = write(client, "POST", f"/api/v1/companies/{as_cid}/reise/{claim_id}/godkjenn")
    assert direct_app.status_code == 409, direct_app.text
    assert direct_app.json()["code"] == "claim_not_approvable"

    # Approving through attestering succeeds and marks claim godkjent.
    att_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{as_cid}/attestering/foresporsler/{req_id}/godkjenn",
        json={},
    )
    assert att_ok.status_code == 200, att_ok.text

    # Book claim, then verify a booked claim submitted to attestering blocks direct /utbetal.
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{as_cid}/reise/{claim_id}/bokfor",
        json={"posting_date": "2026-04-12"},
    )
    assert booked.status_code == 200, booked.text

    draft2 = write(
        client,
        "POST",
        f"/api/v1/companies/{as_cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "Bokført krav til attestering før utbetaling",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-11",
                    "description": "Parkering",
                    "gross_amount": "200.00",
                }
            ],
        },
    )
    assert draft2.status_code == 201
    c2_id = draft2.json()["id"]
    assert (
        write(client, "POST", f"/api/v1/companies/{as_cid}/reise/{c2_id}/godkjenn").status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{as_cid}/reise/{c2_id}/bokfor",
            json={"posting_date": "2026-04-12"},
        ).status_code
        == 200
    )
    sub2 = write(
        client,
        "POST",
        f"/api/v1/companies/{as_cid}/attestering/foresporsler",
        json={"document_kind": "reise", "document_id": c2_id},
    )
    assert sub2.status_code == 201, sub2.text
    payout_blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{as_cid}/reise/{c2_id}/utbetal",
        json={"paid_on": "2026-04-15"},
    )
    assert payout_blocked.status_code == 409, payout_blocked.text
    assert payout_blocked.json()["code"] == "claim_not_payable"

    # ENK company: manually submit draft kjorebok to attestering -> direct /bokfor blocked.
    enk_co = _setup_company(
        client,
        organisation_form="ENK",
        orgnr=ENK_ORGNR,
        email="enk-att@solheim.no",
    )
    enk_cid = enk_co["id"]
    kb = write(
        client,
        "POST",
        f"/api/v1/companies/{enk_cid}/reise",
        json={
            "claim_type": "kjorebok",
            "claimant_name": "Ola",
            "title": "Kjørebok april",
            "items": [
                {
                    "item_kind": "kjoring",
                    "occurred_on": "2026-04-10",
                    "description": "Befaring",
                    "from_place": "Oslo",
                    "to_place": "Moss",
                    "km": "60",
                }
            ],
        },
    )
    assert kb.status_code == 201
    kb_id = kb.json()["id"]
    sub_kb = write(
        client,
        "POST",
        f"/api/v1/companies/{enk_cid}/attestering/foresporsler",
        json={"document_kind": "reise", "document_id": kb_id},
    )
    assert sub_kb.status_code == 201, sub_kb.text

    book_blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{enk_cid}/reise/{kb_id}/bokfor",
        json={"posting_date": "2026-04-12"},
    )
    assert book_blocked.status_code == 409, book_blocked.text
    assert book_blocked.json()["code"] == "claim_not_bookable"


# --- 3. Decimal overflow & non-finite guards (zero 500s) ------------------------


@pytest.mark.parametrize(
    "item_payload",
    [
        {"item_kind": "kjoring", "occurred_on": "2026-04-10", "km": "1E+30"},
        {"item_kind": "kjoring", "occurred_on": "2026-04-10", "km": "10000000000.00"},
        {"item_kind": "kjoring", "occurred_on": "2026-04-10", "km": "Infinity"},
        {"item_kind": "kjoring", "occurred_on": "2026-04-10", "km": "NaN"},
        {
            "item_kind": "kjoring",
            "occurred_on": "2026-04-10",
            "km": "10",
            "odometer_start": "1E+30",
        },
        {
            "item_kind": "kjoring",
            "occurred_on": "2026-04-10",
            "km": "10",
            "odometer_start": "100000000000.0",
        },
        {
            "item_kind": "utlegg",
            "occurred_on": "2026-04-10",
            "description": "Huge",
            "gross_amount": "1E+30",
        },
        {
            "item_kind": "utlegg",
            "occurred_on": "2026-04-10",
            "description": "Too big for ledger",
            "gross_amount": "1E+16",
        },
        {
            "item_kind": "utlegg",
            "occurred_on": "2026-04-10",
            "description": "FX huge rate",
            "currency": "EUR",
            "foreign_amount": "10.00",
            "exchange_rate": "1E+30",
        },
        {
            "item_kind": "utlegg",
            "occurred_on": "2026-04-10",
            "description": "FX column overflow rate",
            "currency": "EUR",
            "foreign_amount": "10.00",
            "exchange_rate": "100000000",
        },
        {
            "item_kind": "utlegg",
            "occurred_on": "2026-04-10",
            "description": "FX derived rate overflow",
            "currency": "EUR",
            "foreign_amount": "0.01",
            "gross_amount": "999999999999.99",
        },
        {
            "item_kind": "utlegg",
            "occurred_on": "2026-04-10",
            "description": "FX derived nok overflow",
            "currency": "EUR",
            "foreign_amount": "999999999999.99",
            "exchange_rate": "1000.00",
        },
    ],
)
def test_extreme_and_non_finite_decimals_return_422_never_500(
    client: TestClient, item_payload: dict[str, Any]
) -> None:
    company = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)
    cid = company["id"]
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "reiseregning",
            "claimant_name": "Kari",
            "title": "Ekstremverdi",
            "items": [item_payload],
        },
    )
    assert res.status_code == 422, res.text


def test_calculate_kjoring_rejects_non_finite_and_out_of_range_km() -> None:
    table = rates.rates_for_year(2026)
    for bad in (Decimal("1E+30"), Decimal("10000000000.00"), Decimal("Infinity"), Decimal("NaN")):
        with pytest.raises(InvalidTravelClaimError):
            rates.calculate_kjoring(table, km=bad, scheme=RateScheme.SKATTEETATEN_TREKKFRI)


# --- 4. Booking-time VAT registration check on item.occurred_on -----------------


def test_book_claim_refuses_vat_deduction_when_item_predates_vat_registration(
    client: TestClient,
) -> None:
    company = _setup_company(client, organisation_form="AS", vat_registered=True, orgnr=AS_ORGNR)
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "Tidlig utlegg",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-03-01",
                    "description": "Utstyr kjøpt før mva-registrering",
                    "gross_amount": "1250.00",
                    "tax_code": "1",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    claim_id = created.json()["id"]
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn").status_code
        == 200
    )

    # Update company's VAT registration start date to AFTER item.occurred_on (2026-03-01)
    # but BEFORE book_date (2026-03-20).
    upd = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}",
        json={"vat_registered": True, "vat_registered_from": "2026-03-15"},
    )
    assert upd.status_code == 200, upd.text

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise/{claim_id}/bokfor",
        json={"posting_date": "2026-03-20"},
    )
    assert booked.status_code == 422, booked.text
    assert booked.json()["code"] == "tax_code_not_allowed"


# --- 5. Europe/Oslo timezone in _default_posting_date ---------------------------


def test_default_posting_date_converts_utc_return_at_to_oslo_date() -> None:
    # 2026-03-31 22:30 UTC is 2026-04-01 00:30 CEST (Europe/Oslo).
    claim = TravelClaim(
        company_id=1,
        claim_number=1,
        claim_type=ClaimType.REISEREGNING.value,
        status=ClaimStatus.GODKJENT.value,
        claimant_name="Kari",
        title="Midnattstur",
        return_at=datetime(2026, 3, 31, 22, 30, tzinfo=UTC),
    )
    assert _default_posting_date(claim, date(2026, 4, 2)) == date(2026, 4, 1)


# --- 6. append_kjoring_trip validation, ENK guards & atomic update_claim --------


def test_append_kjoring_trip_rejects_blank_fields_and_enk_statens_or_employee(
    client: TestClient, _pii_key: str
) -> None:
    del _pii_key
    enk = _setup_company(client, organisation_form="ENK", orgnr=ENK_ORGNR)
    enk_cid = enk["id"]

    # Blank whitespace strings must be rejected (422), never producing "Kjøring:  - ".
    blank = write(
        client,
        "POST",
        f"/api/v1/companies/{enk_cid}/reise/kjorebok/tur",
        json={
            "occurred_on": "2026-04-10",
            "from_place": "   ",
            "to_place": "Oslo",
            "km": "20.0",
            "purpose": "Kundemøte",
        },
    )
    assert blank.status_code == 422, blank.text

    # ENK must refuse statens_sats rather than silently overwriting it.
    bad_scheme = write(
        client,
        "POST",
        f"/api/v1/companies/{enk_cid}/reise/kjorebok/tur",
        json={
            "occurred_on": "2026-04-10",
            "from_place": "Oslo",
            "to_place": "Drammen",
            "km": "40.0",
            "purpose": "Befaring",
            "rate_scheme": "statens_sats",
        },
    )
    assert bad_scheme.status_code == 422, bad_scheme.text
    assert bad_scheme.json()["code"] == "invalid_travel_claim"

    # ENK must refuse employee_id on auto-kjørebok rather than silently dropping it.
    emp_id = _create_employee(
        client, enk_cid, full_name="Ansatt I ENK", fnr="26829398612", employee_number="1"
    )
    bad_emp = write(
        client,
        "POST",
        f"/api/v1/companies/{enk_cid}/reise/kjorebok/tur",
        json={
            "occurred_on": "2026-04-10",
            "from_place": "Oslo",
            "to_place": "Drammen",
            "km": "40.0",
            "purpose": "Befaring",
            "employee_id": emp_id,
        },
    )
    assert bad_emp.status_code == 422, bad_emp.text
    assert bad_emp.json()["code"] == "invalid_travel_claim"

    # Non-finite / huge toll_amount returns 422, never 500.
    as_co = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR, email="as-trip@fjord.no")
    bad_toll = write(
        client,
        "POST",
        f"/api/v1/companies/{as_co['id']}/reise/kjorebok/tur",
        json={
            "occurred_on": "2026-04-10",
            "from_place": "Oslo",
            "to_place": "Drammen",
            "km": "40.0",
            "purpose": "Befaring",
            "toll_amount": "1E+30",
        },
    )
    assert bad_toll.status_code == 422, bad_toll.text


@pytest.mark.anyio
async def test_failed_update_claim_does_not_clear_existing_items_in_session(
    client: TestClient,
) -> None:
    company_data = _setup_company(client, organisation_form="AS", orgnr=AS_ORGNR)
    cid = company_data["id"]
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "claimant_name": "Kari",
            "title": "Bevar linjer ved feil",
            "items": [
                {
                    "item_kind": "utlegg",
                    "occurred_on": "2026-04-10",
                    "description": "Original kvittering",
                    "gross_amount": "250.00",
                }
            ],
        },
    )
    assert created.status_code == 201
    claim_id = created.json()["id"]

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
    sessions = override()
    db: AsyncSession = await sessions.__anext__()
    try:
        company = await db.scalar(select(Company).where(Company.id == cid))
        assert company is not None
        with pytest.raises((InvalidTravelClaimError, InvalidAmountError)):
            await service.update_claim(
                db,
                company=company,
                claim_id=claim_id,
                data=service.ClaimUpdateInput(
                    items=(
                        service.ClaimItemInput(
                            item_kind=ItemKind.UTLEGG,
                            occurred_on=date(2026, 4, 10),
                            description="Ugyldig beløp",
                            gross_amount=Decimal("1E+30"),
                        ),
                    )
                ),
            )
        still_there = await service.get_claim_row(db, company=company, claim_id=claim_id)
        assert len(still_there.items) == 1
        assert still_there.items[0].description == "Original kvittering"
    finally:
        await sessions.aclose()


# --- 7. AutoPASS CSV hardening & control-char sanitization ----------------------


def test_autopass_csv_sanitizes_control_chars_and_enforces_column_cap() -> None:
    dirty_csv = (
        'Metadata line with "unbalanced quote\n'
        "Passeringstidspunkt;Bomstasjon;Operatør;Registreringsnummer;Beløp\n"
        '14.03.2026 08:15;"Oslo\x07\x1b\u202e\nRing 3";Fjellinjen\x08;EV\t12345;42,50\n'
    ).encode()
    parsed = autopass.parse_autopass_csv(dirty_csv)
    assert len(parsed.rows) == 1
    row = parsed.rows[0]
    assert "\x07" not in row.description
    assert "\x1b" not in row.description
    assert "\u202e" not in row.description
    assert "\n" not in row.description
    assert "Oslo Ring 3" in row.description
    assert row.amount == Decimal("42.50")

    too_wide = (
        ";".join(f"c{i}" for i in range(autopass.MAX_AUTOPASS_CSV_COLUMNS + 5)) + "\n"
    ).encode()
    with pytest.raises(InvalidTravelClaimError, match="kolonner"):
        autopass.parse_autopass_csv(too_wide + b"1;2\n")


# --- 8. PDF exact km and odometer decimal formatting ----------------------------


def test_pdf_preserves_two_decimal_km_and_one_decimal_odometer() -> None:
    company = Company(name="Presisjon ENK", orgnr=ENK_ORGNR)
    view = service.ClaimView(
        id=1,
        company_id=1,
        claim_number=1,
        claim_type=ClaimType.KJOREBOK,
        status=ClaimStatus.UTKAST,
        journal="REISE",
        employee_id=None,
        payroll_run_id=None,
        claimant_name="Ola",
        title="Kjørebok april",
        purpose="Befaring",
        departure_at=None,
        return_at=None,
        destination=None,
        rate_scheme=RateScheme.SKATTEETATEN_TREKKFRI,
        total_amount=Decimal("147.88"),
        tax_free_amount=Decimal("147.88"),
        taxable_amount=Decimal("0.00"),
        transaction_id=None,
        voucher_no=None,
        payout_transaction_id=None,
        payout_voucher_no=None,
        reversal_transaction_id=None,
        reversal_voucher_no=None,
        payout_reversal_transaction_id=None,
        payout_reversal_voucher_no=None,
        approved_by_id=None,
        approved_by_name=None,
        approved_at=None,
        created_by_id=None,
        created_by_name=None,
        created_at=datetime(2026, 4, 10, 12, 0, tzinfo=UTC),
        items=[
            service.ClaimItemView(
                id=1,
                line_no=1,
                item_kind=ItemKind.KJORING,
                occurred_on=date(2026, 4, 10),
                description="Befaring",
                from_place="Oslo",
                to_place="Drammen",
                vehicle_reg="EV12345",
                km=Decimal("42.25"),
                odometer_start=Decimal("45120.0"),
                odometer_end=Decimal("45162.5"),
                passengers=0,
                trailer=False,
                off_road=False,
                diett_type=None,
                country_code=None,
                quantity=1,
                breakfast_covered=False,
                lunch_covered=False,
                dinner_covered=False,
                gross_amount=Decimal("147.88"),
                currency="NOK",
                foreign_amount=None,
                exchange_rate=None,
                tax_code="0",
                account_number="7080",
                tax_free_amount=Decimal("147.88"),
                taxable_amount=Decimal("0.00"),
            )
        ],
        attachments=[],
    )
    rendered = pdf.render(company, view)
    text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(rendered)).pages)
    assert "42,25 km" in text
    assert "45120-45162,5" in text
