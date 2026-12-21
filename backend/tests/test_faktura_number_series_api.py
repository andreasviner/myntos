"""End-to-end API tests for invoice number series, multiline notes, and copy-to-draft.

Extracted from ``tests/test_faktura_api.py`` so each invoicing API test module
stays modular and focused.
"""

from __future__ import annotations

import contextlib
from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.core.clock import oslo_today
from myntos.db.session import get_session
from myntos.domain.faktura import service as faktura_service
from myntos.domain.ledger.models import Company
from tests.conftest import write
from tests.test_faktura_api import (
    CUSTOMER_ORGNR,
    create_draft,
    enable_ocr,
    issue,
    make_company,
    patch,
    signed_in_company,
)


def test_number_series_defaults_to_year_sequence_and_can_switch_modes(
    client: TestClient,
) -> None:
    """New companies default to YYYY-XXXX, can advance forward, and can switch to sequential."""
    company = signed_in_company(client)
    cid = company["id"]

    # Default for new company is YYYY-XXXX starting at 0001.
    initial = client.get(f"/api/v1/companies/{cid}/faktura/nummerserie")
    assert initial.status_code == 200, initial.text
    body = initial.json()
    year = body["current_year"]
    assert body["number_format"] == "year_sequence"
    assert body["next_number"] == 1
    assert body["next_document_number"] == f"{year}-0001"
    assert body["minimum_next_number"] == 1
    assert body["highest_issued_number"] is None
    assert body["issued_count"] == 0

    # Issue one invoice -> YYYY-0001.
    first = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert first["document_number"] == f"{year}-0001"

    # Moving backwards in YYYY-XXXX is refused with 409 number_series_conflict.
    back = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence", "next_number": 1},
    )
    assert back.status_code == 409, back.text
    assert back.json()["code"] == "number_series_conflict"

    # Advancing forward to 29 gives YYYY-0029 on next issue.
    advanced = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence", "next_number": 29},
    )
    assert advanced.status_code == 200, advanced.text
    assert advanced.json()["next_document_number"] == f"{year}-0029"
    assert advanced.json()["minimum_next_number"] == 29

    second = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert second["document_number"] == f"{year}-0029"

    # Switch to sequential continuing at 1050.
    to_seq = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "sequential", "next_number": 1050},
    )
    assert to_seq.status_code == 200, to_seq.text
    assert to_seq.json()["number_format"] == "sequential"
    assert to_seq.json()["next_document_number"] == "1050"

    third = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert third["document_number"] == "1050"

    # Supplying year in sequential mode is refused with 422.
    bad_year = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "sequential", "year": year},
    )
    assert bad_year.status_code == 422
    assert bad_year.json()["code"] == "invalid_number_series"

    # Switching back to YYYY-XXXX preserves the per-year counter (now at 30, never collides).
    back_to_year = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence"},
    )
    assert back_to_year.status_code == 200, back_to_year.text
    assert back_to_year.json()["next_document_number"] == f"{year}-0030"
    assert back_to_year.json()["sequential_next_number"] == 1051

    fourth = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert fourth["document_number"] == f"{year}-0030"


def test_year_sequence_resets_each_year_and_handles_cross_year_backdating(
    client: TestClient,
) -> None:
    """YYYY-XXXX resets to 0001 in a new year while keeping prior years' counters unbroken."""
    company = signed_in_company(client)
    cid = company["id"]
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def run() -> list[str]:
        gen = override()
        db = await gen.__anext__()
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        allocated = [
            await faktura_service._next_document_number(db, comp, issue_date=date(2026, 12, 11)),
            await faktura_service._next_document_number(db, comp, issue_date=date(2026, 12, 31)),
            await faktura_service._next_document_number(db, comp, issue_date=date(2027, 1, 1)),
            # Backdating a December 2026 invoice after 2027-0001 keeps 2026 unbroken
            # and does not disturb 2027's counter.
            await faktura_service._next_document_number(db, comp, issue_date=date(2026, 12, 31)),
            await faktura_service._next_document_number(db, comp, issue_date=date(2027, 1, 2)),
        ]
        await db.commit()
        with contextlib.suppress(StopAsyncIteration):
            await gen.__anext__()
        return allocated

    assert client.portal is not None
    assert client.portal.call(run) == [
        "2026-0001",
        "2026-0002",
        "2027-0001",
        "2026-0003",
        "2027-0002",
    ]


def test_long_multiline_invoice_note_persists_overflows_pdf_and_clears(
    client: TestClient,
) -> None:
    """Multi-line monthly notes above 1000 chars persist verbatim, overflow on PDF, and clear."""
    company = signed_in_company(client)
    cid = company["id"]
    monthly_note = "\r\n".join(
        f"{day:02d}.05.2026: Rådgivning, møter og leveranse for arbeidsdag {day}."
        for day in range(1, 51)
    )
    assert len(monthly_note) > 2500

    created = create_draft(client, cid, note=monthly_note)
    assert created["note"] == monthly_note.replace("\r\n", "\n")

    pdf_resp = client.get(f"/api/v1/companies/{cid}/faktura/{created['id']}/pdf")
    assert pdf_resp.status_code == 200
    assert b"/Count 2" in pdf_resp.content
    assert b"(Merknad: se side 2)" in pdf_resp.content
    assert b"50.05.2026:" in pdf_resp.content

    # Sending an empty string on PATCH clears the note rather than leaving stale text behind.
    cleared = patch(client, cid, created["id"], note="").json()
    assert cleared["note"] is None


def test_number_series_configurable_digits_and_separator(client: TestClient) -> None:
    """Companies can pick digit width (2-6) and separator ('-' or '') for yearly or sequential."""
    company = signed_in_company(client)
    cid = company["id"]

    # Default yearly format is 4 digits with hyphen.
    initial = client.get(f"/api/v1/companies/{cid}/faktura/nummerserie").json()
    year = initial["current_year"]
    assert initial["sequence_digits"] == 4
    assert initial["year_digits"] == 4
    assert initial["year_separator"] == "-"
    assert initial["sequential_digits"] == 1
    assert initial["next_document_number"] == f"{year}-0001"

    # Configure 3 digits without hyphen -> YYYY001.
    no_sep = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence", "sequence_digits": 3, "year_separator": ""},
    )
    assert no_sep.status_code == 200, no_sep.text
    assert no_sep.json()["next_document_number"] == f"{year}001"
    assert no_sep.json()["year_digits"] == 3
    assert no_sep.json()["year_separator"] == ""

    first = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert first["document_number"] == f"{year}001"

    # Issuing unseparated YYYY001 must NOT pollute the sequential floor with 2026002.
    status_after = client.get(f"/api/v1/companies/{cid}/faktura/nummerserie").json()
    assert status_after["year_highest_issued"] == 1
    assert status_after["year_minimum_next_number"] == 2
    assert status_after["sequential_highest_issued"] is None
    assert status_after["sequential_minimum_next_number"] == 1

    # Switch to 5 digits with hyphen mid-year -> continues monotonically at YYYY-00002.
    five_hyphen = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence", "sequence_digits": 5, "year_separator": "-"},
    )
    assert five_hyphen.status_code == 200, five_hyphen.text
    assert five_hyphen.json()["next_document_number"] == f"{year}-00002"
    second = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert second["document_number"] == f"{year}-00002"

    # Switch to zero-padded 4-digit sequential starting at 1 -> 0001.
    padded_seq = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "sequential", "sequence_digits": 4, "next_number": 1},
    )
    assert padded_seq.status_code == 200, padded_seq.text
    assert padded_seq.json()["next_document_number"] == "0001"
    assert padded_seq.json()["sequential_digits"] == 4
    third = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert third["document_number"] == "0001"

    # Switch back to unpadded sequential -> 2.
    unpadded_seq = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "sequential", "sequence_digits": 1},
    )
    assert unpadded_seq.status_code == 200, unpadded_seq.text
    assert unpadded_seq.json()["next_document_number"] == "2"

    # Validation refusals: digits out of range, bad separator, separator on sequential.
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/faktura/nummerserie",
            json={"number_format": "year_sequence", "sequence_digits": 1},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/faktura/nummerserie",
            json={"number_format": "year_sequence", "sequence_digits": 7},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/faktura/nummerserie",
            json={"number_format": "year_sequence", "year_separator": "/"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/faktura/nummerserie",
            json={"number_format": "sequential", "year_separator": "-"},
        ).status_code
        == 422
    )


def test_copy_invoice_creates_clean_draft_and_enforces_company_isolation(
    client: TestClient,
) -> None:
    """POST .../faktura/{id}/kopier copies template data into a fresh unnumbered draft."""
    company = signed_in_company(client)
    enable_ocr(client, company)
    cid = company["id"]
    today = oslo_today()
    original_draft = create_draft(
        client,
        cid,
        buyer_name="Nordic Consulting AS",
        buyer_orgnr="910000012",
        buyer_address_line="Karl Johans gate 1",
        buyer_postal_code="0154",
        buyer_city="Oslo",
        delivery_date=today.isoformat(),
        delivery_place="Oslo",
        due_date=(today + timedelta(days=30)).isoformat(),
        buyer_reference="PO-42",
        order_reference="ORD-99",
        note="Månedlig rådgivning i henhold til avtale.",
        language="en",
        document_discount_percent="5",
        lines=[
            {
                "description": "Senior engineering",
                "quantity": "12.5",
                "unit_code": "HUR",
                "unit_price": "1500.00",
                "tax_code": "3",
                "discount_percent": "10",
            }
        ],
    )
    issued = issue(client, cid, original_draft["id"]).json()
    assert issued["status"] == "utstedt"
    assert issued["document_number"] is not None
    assert issued["payment_reference"] is not None

    copied_resp = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{issued['id']}/kopier")
    assert copied_resp.status_code == 201, copied_resp.text
    copied = copied_resp.json()
    assert copied["id"] != issued["id"]
    assert copied["status"] == "utkast"
    assert copied["document_type"] == "faktura"
    assert copied["document_number"] is None
    assert copied["issue_date"] is None
    assert copied["voucher_id"] is None
    assert copied["has_ehf"] is False
    # Automatic KID is preserved as a setting, but the old KID is never copied.
    assert copied["payment_reference_auto"] is True
    assert copied["payment_reference"] is None
    assert copied["buyer_name"] == "Nordic Consulting AS"
    assert copied["buyer_orgnr"] == "910000012"
    assert copied["delivery_place"] == "Oslo"
    assert copied["buyer_reference"] == "PO-42"
    assert copied["order_reference"] == "ORD-99"
    assert copied["note"] == "Månedlig rådgivning i henhold til avtale."
    assert copied["language"] == "en"
    assert Decimal(copied["document_discount_percent"]) == Decimal("5")
    # Payment term span (30 days) is preserved anchored to today.
    assert copied["delivery_date"] == today.isoformat()
    assert copied["due_date"] == (today + timedelta(days=30)).isoformat()
    assert len(copied["lines"]) == 1
    assert copied["lines"][0]["description"] == "Senior engineering"
    assert Decimal(copied["lines"][0]["quantity"]) == Decimal("12.5")
    assert Decimal(copied["lines"][0]["unit_price"]) == Decimal("1500.00")
    assert Decimal(copied["lines"][0]["discount_percent"]) == Decimal("10")

    # Copying a credit note yields a fresh faktura draft without the credit-note reversal text.
    credit = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/kreditnota",
        json={},
    ).json()
    from_credit = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{credit['id']}/kopier")
    assert from_credit.status_code == 201, from_credit.text
    assert from_credit.json()["document_type"] == "faktura"
    assert from_credit.json()["note"] is None

    # Another company cannot copy this company's invoice.
    other = make_company(
        client,
        company["organization_id"],
        orgnr=CUSTOMER_ORGNR,
        name="Annet Selskap AS",
    )
    cross = write(
        client,
        "POST",
        f"/api/v1/companies/{other['id']}/faktura/{issued['id']}/kopier",
    )
    assert cross.status_code == 404
    assert cross.json()["code"] == "invoice_not_found"
