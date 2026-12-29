"""Pass 7 regression tests for ``be-faktura-core`` audit fixes.

Covers:
1. Redating a fixed-price project a-konto milestone invoice re-points
   ``ProjectMilestoneInvoice.sales_document_id`` to the replacement invoice so
   billed contract value stays accurate and cannot be double-billed.
2. Deleting a draft invoice clears both ``invoiced_document_id`` and
   ``invoiced_at`` on linked ``TimeEntry`` and ``ProjectRebillExpense`` rows.
3. Full credit note requests without ``lines`` reject non-zero or invalid
   document discounts instead of silently issuing an irreversible full reversal.
4. Pure-Python PDF WinAnsi encoding preserves Norwegian letters (``å``, ``Å``,
   ``æ``, ``ø``, ``é``) alongside non-cp1252 symbols and normalises macOS NFD
   combining marks to NFC consistently across metrics and rendering.
5. EHF CSV attachment sniffing accepts legitimate Norwegian headers starting
   with ``Pkt`` / ``Pk`` while still rejecting ZIP and executable signatures.
"""

from __future__ import annotations

import contextlib
from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.db.session import get_session
from myntos.domain.faktura import ehf, pdf
from myntos.domain.faktura.pdf.metrics import _encode, text_width
from myntos.domain.timer.models import ProjectMilestoneInvoice, ProjectRebillExpense, TimeEntry
from tests.conftest import write
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_faktura_domain import make_document, make_line
from tests.test_faktura_pdf import content_streams


def _make_customer(client: TestClient, company_id: int) -> dict[str, object]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "party_type": "kunde",
            "name": "Fjord Prosjekt AS",
            "orgnr": "915933149",
            "address_line": "Brygga 10",
            "postal_code": "5003",
            "city": "Bergen",
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, object] = res.json()
    return body


def test_redate_reassigns_project_milestone_invoice_and_preserves_contract_billing(
    client: TestClient,
) -> None:
    """Redating an issued a-konto milestone invoice keeps contract billing locked to replacement."""
    company = signed_in_company(client)
    cid = company["id"]
    customer = _make_customer(client, cid)

    proj_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "name": "Nettbutikk Fastpris",
            "party_id": customer["id"],
            "billing_type": "fastpris",
            "fixed_price_amount": "100000.00",
        },
    )
    assert proj_res.status_code == 201, proj_res.text
    project_id = proj_res.json()["id"]

    ms_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{project_id}/akonto-faktura",
        json={
            "percent": "50",
            "description": "Første a-konto 50 %",
            "delivery_date": date.today().isoformat(),
        },
    )
    assert ms_res.status_code == 201, ms_res.text
    orig_doc_id = ms_res.json()["document_id"]

    issued = issue(client, cid, orig_doc_id)
    assert issued.status_code == 201, issued.text
    orig_issue_date = date.fromisoformat(issued.json()["issue_date"])
    new_issue_date = (orig_issue_date - timedelta(days=1)).isoformat()

    redate = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{orig_doc_id}/endre-dato",
        json={"issue_date": new_issue_date},
    )
    assert redate.status_code == 201, redate.text
    replacement_id = redate.json()["replacement"]["id"]

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def _milestone_doc_ids() -> list[int]:
        gen = override()
        session = await gen.__anext__()
        try:
            rows = await session.scalars(
                select(ProjectMilestoneInvoice.sales_document_id).where(
                    ProjectMilestoneInvoice.company_id == cid,
                    ProjectMilestoneInvoice.project_id == project_id,
                )
            )
            return list(rows)
        finally:
            with contextlib.suppress(StopAsyncIteration):
                await gen.__anext__()

    assert client.portal is not None
    assert client.portal.call(_milestone_doc_ids) == [replacement_id]

    prof_res = client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{project_id}/lonnsomhet")
    assert prof_res.status_code == 200, prof_res.text
    prof = prof_res.json()
    assert Decimal(prof["billed_revenue_nok"]) == Decimal("50000.00")
    assert Decimal(prof["remaining_contract_value_nok"]) == Decimal("50000.00")
    assert len(prof["milestone_invoices"]) == 1
    assert prof["milestone_invoices"][0]["sales_document_id"] == replacement_id
    assert Decimal(prof["milestone_invoices"][0]["amount_nok"]) == Decimal("50000.00")

    # Attempting to bill 60 000 kr against the 50 000 kr remaining contract must still be refused.
    overbill = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{project_id}/akonto-faktura",
        json={"amount_nok": "60000.00"},
    )
    assert overbill.status_code == 422, overbill.text
    assert overbill.json()["code"] == "milestone_exceeds_contract"


def test_delete_draft_clears_time_entry_and_rebill_expense_invoiced_at(
    client: TestClient,
) -> None:
    """Discarding a draft created from hours/outlays clears both FK and invoiced_at in DB."""
    company = signed_in_company(client)
    cid = company["id"]
    customer = _make_customer(client, cid)

    proj_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "name": "Rådgivning Timepris",
            "party_id": customer["id"],
            "default_hourly_rate": "1250.00",
        },
    )
    assert proj_res.status_code == 201, proj_res.text
    project_id = proj_res.json()["id"]

    entry_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/registreringer",
        json={
            "project_id": project_id,
            "worked_on": date.today().isoformat(),
            "hours": "4.00",
            "activity": "Utvikling",
            "description": "Arkitektur",
        },
    )
    assert entry_res.status_code == 201, entry_res.text
    entry_id = entry_res.json()["id"]

    exp_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/viderefakturering",
        json={
            "project_id": project_id,
            "description": "Togbillett til kundemøte",
            "cost_amount": "800.00",
        },
    )
    assert exp_res.status_code == 201, exp_res.text
    expense_id = exp_res.json()["id"]

    bill_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter/{project_id}/fakturer",
        json={},
    )
    assert bill_res.status_code == 201, bill_res.text
    draft_id = bill_res.json()["document_id"]

    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def _read_links() -> tuple[tuple[int | None, object], tuple[int | None, object]]:
        gen = override()
        session = await gen.__anext__()
        try:
            te = await session.scalar(
                select(TimeEntry).where(TimeEntry.company_id == cid, TimeEntry.id == entry_id)
            )
            re_row = await session.scalar(
                select(ProjectRebillExpense).where(
                    ProjectRebillExpense.company_id == cid, ProjectRebillExpense.id == expense_id
                )
            )
            assert te is not None and re_row is not None
            return (te.invoiced_document_id, te.invoiced_at), (
                re_row.invoiced_document_id,
                re_row.invoiced_at,
            )
        finally:
            with contextlib.suppress(StopAsyncIteration):
                await gen.__anext__()

    assert client.portal is not None
    (te_doc, te_at), (exp_doc, exp_at) = client.portal.call(_read_links)
    assert te_doc == draft_id and te_at is not None
    assert exp_doc == draft_id and exp_at is not None

    del_res = write(client, "DELETE", f"/api/v1/companies/{cid}/faktura/{draft_id}")
    assert del_res.status_code == 204, del_res.text

    (te_doc_after, te_at_after), (exp_doc_after, exp_at_after) = client.portal.call(_read_links)
    assert te_doc_after is None
    assert te_at_after is None
    assert exp_doc_after is None
    assert exp_at_after is None


def test_full_credit_note_refuses_non_zero_or_invalid_document_discount_without_lines(
    client: TestClient,
) -> None:
    """Credit note requests without lines refuse discounts instead of silently reversing 100 %."""
    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(client, cid)
    issued = issue(client, cid, draft["id"]).json()
    doc_id = issued["id"]

    next_before = client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer").json()[
        "document_number"
    ]

    for payload in (
        {"document_discount_amount": "500.00"},
        {"document_discount_percent": "20"},
        {"document_discount_amount": "-10.00"},
        {"document_discount_percent": "150"},
    ):
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/faktura/{doc_id}/kreditnota",
            json=payload,
        )
        assert res.status_code == 422, f"{payload} -> {res.status_code}: {res.text}"
        assert res.json()["code"] == "invalid_discount"

    # Refusals must not credit the invoice or consume a document number from the series.
    after_refusal = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}").json()
    assert after_refusal["credited_by_document_id"] is None
    assert (
        client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer").json()["document_number"]
        == next_before
    )

    # Explicit zero discount fields stay backward-compatible and issue a full credit note.
    zero_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{doc_id}/kreditnota",
        json={"document_discount_amount": "0.00", "document_discount_percent": "0"},
    )
    assert zero_res.status_code == 201, zero_res.text
    assert zero_res.json()["document_type"] == "kreditnota"


def test_pdf_encoding_preserves_norwegian_letters_alongside_non_cp1252_and_nfd() -> None:
    """A single symbol outside cp1252 must not strip Norwegian å/Å or accented letters."""
    mixed = "Rådgivning i Ålesund → Kråkerøy, Łódź (10 m²)"
    encoded = _encode(mixed)
    assert "Rådgivning i Ålesund".encode("cp1252") in encoded
    assert "Kråkerøy, Lódz (10 m²)".encode("cp1252") in encoded
    assert b"Alesund" not in encoded
    assert b"Radgivning" not in encoded

    # macOS-style NFD decomposed text measures and encodes identically to NFC.
    nfd = "A\u030alesund ra\u030adgivning"
    nfc = "Ålesund rådgivning"
    assert text_width(nfd, 10.0) == text_width(nfc, 10.0)
    assert _encode(nfd) == nfc.encode("cp1252")

    doc = make_document(
        buyer_name="Ålesund Łódź AS",
        note="Levering Ås → Oslo ✓",
        lines=[make_line(1, description="Rådgivning i Ålesund → Bergen")],
    )
    streams = content_streams(pdf.render(doc))
    assert "Ålesund Lódz AS".encode("cp1252") in streams
    assert "Rådgivning i Ålesund".encode("cp1252") in streams
    assert "Levering Ås".encode("cp1252") in streams


def test_ehf_csv_sniffer_accepts_norwegian_pkt_headers_while_rejecting_zip_signatures() -> None:
    """Common Norwegian CSV headers starting with Pkt/Pk must pass while ZIP/PE headers fail."""
    pkt_csv = "Pkt;Beskrivelse;Timer\n1;Rådgivning;7.5\n".encode()
    pk_csv = b"Pk-nr,Antall,Pris\n10,2,500.00\n"
    assert ehf.sniff_ehf_attachment_type(pkt_csv, "timeliste.csv") == ehf.CSV_CONTENT_TYPE
    assert ehf.sniff_ehf_attachment_type(pk_csv, "pakkseddel.csv") == ehf.CSV_CONTENT_TYPE

    # All ZIP archive signatures and PE/EXE binaries disguised as .csv stay rejected.
    assert ehf.sniff_ehf_attachment_type(b"PK\x03\x04\x14\x00fakezip", "evil.csv") is None
    assert ehf.sniff_ehf_attachment_type(b"PK\x05\x06emptyzip", "evil.csv") is None
    assert ehf.sniff_ehf_attachment_type(b"PK\x07\x08spannedzip", "evil.csv") is None
    assert ehf.sniff_ehf_attachment_type(b"MZ\x90\x00\x03\x00exe", "evil.csv") is None
