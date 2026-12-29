"""Regression tests for be-faktura-core Pass 6 audit fixes."""

from __future__ import annotations

import contextlib
import re
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.api.v1.faktura.payments import _check_payment_bounds
from myntos.core.clock import oslo_today
from myntos.db.session import get_session
from myntos.domain.faktura import pakkseddel, pdf
from myntos.domain.faktura.models import InvoiceStatus, SalesDocument
from myntos.domain.faktura.pdf.render import _NOTE_PAGE_FLOOR
from myntos.domain.faktura.service import validation as faktura_validation
from myntos.domain.ledger.errors import InvalidAmountError
from myntos.domain.ledger.models import Company
from myntos.domain.tilbud.models import Quote, QuoteKind, QuoteLine, QuoteStatus
from tests.conftest import register, write
from tests.test_faktura_api import (
    create_draft,
    issue,
    make_company,
)
from tests.test_faktura_domain import TODAY, make_document, make_line
from tests.test_faktura_pdf import content_streams


def test_snapshot_seller_honors_explicit_on_for_supplemental_vat_invoices(
    client: TestClient,
) -> None:
    """Supplemental VAT drafts must check VAT registration on the actual issue_date override."""
    today = oslo_today()
    reg_date = date(today.year, 3, 1)
    delivery_date = date(today.year, 2, 10)
    pre_reg_issue_date = date(today.year, 2, 20)
    post_reg_issue_date = date(today.year, 3, 5)
    if post_reg_issue_date > today:
        reg_date = today - timedelta(days=4)
        delivery_date = today - timedelta(days=10)
        pre_reg_issue_date = today - timedelta(days=6)
        post_reg_issue_date = today - timedelta(days=2)

    # 1. Pure unit check: _snapshot_seller honors explicit `on` even when
    #    supplements_document_pk is set and document.issue_date differs or is None.
    unit_company = Company(
        name="Mva Test AS",
        orgnr="910000004",
        address_line="Kirkegata 1",
        postal_code="0153",
        city="Oslo",
        vat_registered=True,
        vat_registered_from=reg_date,
    )
    supp_doc = SalesDocument(
        company_id=1,
        buyer_name="Kunde AS",
        seller_name=unit_company.name,
        seller_orgnr=unit_company.orgnr,
        delivery_date=delivery_date,
        issue_date=post_reg_issue_date,
        supplements_document_pk=99,
    )
    faktura_validation._snapshot_seller(supp_doc, unit_company, on=pre_reg_issue_date)
    assert supp_doc.seller_vat_registered is False

    supp_doc_no_date = SalesDocument(
        company_id=1,
        buyer_name="Kunde AS",
        seller_name=unit_company.name,
        seller_orgnr=unit_company.orgnr,
        delivery_date=delivery_date,
        issue_date=None,
        supplements_document_pk=99,
    )
    # Company registered only in a future window (today < reg_date) -> explicit `on`
    # inside the window must still evaluate True rather than falling back to oslo_today().
    future_reg_company = Company(
        name="Fremtid Mva AS",
        orgnr="910000004",
        address_line="Kirkegata 1",
        postal_code="0153",
        city="Oslo",
        vat_registered=True,
        vat_registered_from=today + timedelta(days=10),
    )
    faktura_validation._snapshot_seller(
        supp_doc_no_date, future_reg_company, on=today + timedelta(days=15)
    )
    assert supp_doc_no_date.seller_vat_registered is True

    # 2. End-to-end API path: issuing a supplemental 25% VAT draft with an explicit
    #    pre-registration issue_date override MUST block on merverdiavgiftsloven § 15-14
    #    instead of trusting the draft's old post-registration issue_date.
    session = register(client, email="supp-issue-override-pass6@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(
        client,
        org_id,
        vat_registered=False,
        first_financial_year=min(delivery_date.year, today.year),
    )
    cid = company["id"]

    orig_draft = create_draft(
        client,
        cid,
        issue_date=delivery_date.isoformat(),
        delivery_date=delivery_date.isoformat(),
        due_date=(delivery_date + timedelta(days=14)).isoformat(),
        lines=[
            {
                "description": "Prosjekt før mva-registrering",
                "quantity": "1",
                "unit_price": "60000.00",
                "tax_code": "0",
            }
        ],
    )
    orig_inv = issue(client, cid, orig_draft["id"]).json()

    act = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/aktiver",
        json={
            "vat_registered_from": reg_date.isoformat(),
            "vat_period_type": "toMaaneder",
            "vat_category": "alminnelig",
        },
    )
    assert act.status_code == 200, act.text

    # Create a supplemental draft with delivery_date < reg_date <= draft.issue_date.
    supp_draft = create_draft(
        client,
        cid,
        issue_date=post_reg_issue_date.isoformat(),
        delivery_date=delivery_date.isoformat(),
        due_date=(post_reg_issue_date + timedelta(days=14)).isoformat(),
        lines=[
            {
                "description": "Etterfakturering mva",
                "quantity": "1",
                "unit_price": "60000.00",
                "tax_code": "3",
            }
        ],
    )
    draft_id = supp_draft["id"]

    # Mark the draft as supplementing orig_inv (as etterfakturering does).
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def mark_supplemental() -> None:
        gen = override()
        db = await gen.__anext__()
        row = await db.scalar(select(SalesDocument).where(SalesDocument.id == draft_id))
        assert row is not None
        row.supplements_document_pk = orig_inv["id"]
        await db.commit()
        with contextlib.suppress(StopAsyncIteration):
            await gen.__anext__()

    assert client.portal is not None
    client.portal.call(mark_supplemental)

    # PATCHing the supplemental draft (delivery_date < reg_date) keeps VAT registration.
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft_id}",
        json={"note": "Tilleggsfaktura"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["seller_vat_registered"] is True

    # Overriding issue_date to pre_reg_issue_date (< vat_registered_from) at issue time
    # MUST be refused with 422 invoice_not_compliant (merverdiavgiftsloven § 15-14).
    pre_reg_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{draft_id}/utsted",
        json={"issue_date": pre_reg_issue_date.isoformat()},
    )
    assert pre_reg_res.status_code == 422, pre_reg_res.text
    assert pre_reg_res.json()["code"] == "invoice_not_compliant"
    assert "merverdiavgiftsregisteret" in pre_reg_res.json()["detail"].lower()

    # Issuing on post_reg_issue_date (>= vat_registered_from) succeeds cleanly.
    ok_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{draft_id}/utsted",
        json={"issue_date": post_reg_issue_date.isoformat()},
    )
    assert ok_res.status_code == 201, ok_res.text
    assert ok_res.json()["seller_vat_registered"] is True
    assert ok_res.json()["vat_total"] == "15000.00"


def test_pakkseddel_renders_buyer_country_for_international_shipments() -> None:
    """Packing slips show destination country for foreign buyers and omit it for Norway."""
    se_inv_nb = make_document(
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0101",
        issue_date=TODAY,
        buyer_name="Svenska Kund AB",
        buyer_orgnr=None,
        buyer_address_line="Kungsgatan 5",
        buyer_postal_code="11143",
        buyer_city="Stockholm",
        buyer_country="SE",
        language="nb",
        lines=[make_line()],
    )
    nb_stream = content_streams(pakkseddel.render_for_invoice(se_inv_nb)).decode("cp1252")
    assert "(Sverige)" in nb_stream

    se_inv_en = make_document(
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0102",
        issue_date=TODAY,
        buyer_name="Svenska Kund AB",
        buyer_orgnr=None,
        buyer_address_line="Kungsgatan 5",
        buyer_postal_code="11143",
        buyer_city="Stockholm",
        buyer_country="SE",
        language="en",
        lines=[make_line()],
    )
    en_stream = content_streams(pakkseddel.render_for_invoice(se_inv_en)).decode("cp1252")
    assert "(Sweden)" in en_stream

    no_inv = make_document(
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0103",
        issue_date=TODAY,
        buyer_country="NO",
        language="nb",
        lines=[make_line()],
    )
    no_stream = content_streams(pakkseddel.render_for_invoice(no_inv)).decode("cp1252")
    assert "(Norge)" not in no_stream

    company = Company(
        name="Nordmann Consulting AS",
        orgnr="910000004",
        address_line="Kirkegata 2",
        postal_code="0153",
        city="Oslo",
        vat_registered=True,
    )
    de_quote = Quote(
        company_id=1,
        quote_number="T-22",
        kind=QuoteKind.ORDREBEKREFTELSE,
        status=QuoteStatus.AKSEPTERT,
        buyer_name="Berliner Kunde GmbH",
        buyer_address_line="Unter den Linden 1",
        buyer_postal_code="10117",
        buyer_city="Berlin",
        buyer_country="DE",
        issue_date=TODAY,
        delivery_date=TODAY,
        language="en",
        lines=[
            QuoteLine(
                company_id=1,
                line_no=1,
                description="Hardware kit",
                quantity=Decimal("2"),
                unit="pcs",
                unit_price=Decimal("500.00"),
                discount_percent=Decimal("0"),
                tax_code="52",
                tax_rate=Decimal("0.000000"),
                income_account_number="3120",
                net_amount=Decimal("1000.00"),
                vat_amount=Decimal("0.00"),
            )
        ],
    )
    quote_stream = content_streams(pakkseddel.render_for_quote(de_quote, company)).decode("cp1252")
    assert "(Germany)" in quote_stream


def test_download_ehf_for_issued_private_invoice_after_company_adds_orgnr(
    client: TestClient,
) -> None:
    """An issued private-seller invoice without EHF never claims 'ikke utstedt ennå'."""
    session = register(client, email="priv-to-orgnr-pass6@example.no")
    org_id = session["memberships"][0]["organization_id"]
    priv_res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "name": "Privat Selger",
            "organisation_form": "PRIVAT",
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "bank_account": "15062033158",
            "first_financial_year": oslo_today().year,
        },
    )
    assert priv_res.status_code == 201, priv_res.text
    cid = priv_res.json()["id"]

    draft = create_draft(
        client,
        cid,
        buyer_is_business=False,
        buyer_orgnr=None,
        lines=[
            {
                "description": "Privat oppdrag",
                "quantity": "1",
                "unit_price": "500.00",
                "tax_code": "0",
            }
        ],
    )
    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    doc_id = issued.json()["id"]

    # While still private -> 409 company_orgnr_required.
    still_priv = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}/ehf")
    assert still_priv.status_code == 409, still_priv.text
    assert still_priv.json()["code"] == "company_orgnr_required"

    # Simulate the company later registering an orgnr: the previously issued private
    # invoice still has no frozen EHF XML, and must explain why (never "ikke utstedt ennå").
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def attach_orgnr() -> None:
        gen = override()
        db = await gen.__anext__()
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        comp.orgnr = "910000012"
        comp.organisation_form = "ENK"
        await db.commit()
        with contextlib.suppress(StopAsyncIteration):
            await gen.__anext__()

    assert client.portal is not None
    client.portal.call(attach_orgnr)

    after_orgnr = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}/ehf")
    assert after_orgnr.status_code == 404, after_orgnr.text
    assert after_orgnr.json()["code"] == "ehf_not_available"
    detail = after_orgnr.json()["detail"].lower()
    assert "ikke utstedt" not in detail
    assert "organisasjonsnummer" in detail


def test_check_payment_bounds_rejects_negative_extreme_decimals() -> None:
    """Negative and zero extreme Decimals raise InvalidAmountError, never InvalidOperation."""
    for bad in (Decimal("-1e1000"), Decimal("-100.00"), Decimal("0"), Decimal("-0.001")):
        with pytest.raises(InvalidAmountError):
            _check_payment_bounds(bad)


def test_test_company_continuation_note_pages_respect_bottom_floor() -> None:
    """Continuation note pages on test-company PDFs stay above _NOTE_PAGE_FLOOR."""
    long_note = "\n".join(
        f"Arbeidsdag {i:03d}: Detaljert beskrivelse av utført leveranse og dokumentasjon."
        for i in range(1, 140)
    )
    doc = make_document(
        status=InvoiceStatus.UTSTEDT,
        document_number="TEST-2026-0001",
        issue_date=TODAY,
        note=long_note,
        lines=[make_line()],
    )
    raw_pdf = pdf.render(doc, is_test=True)
    # Extract individual page content streams in order; pages[1:] are continuation note pages.
    streams = re.findall(rb"stream\n(.*?)\nendstream", raw_pdf, flags=re.DOTALL)
    assert len(streams) >= 3
    for page_idx, stream in enumerate(streams[1:], start=2):
        # Match non-rotated text positioning operators: `1 0 0 1 <x> <y> Tm`
        ys = [float(m.group(1)) for m in re.finditer(rb"1 0 0 1 [0-9.]+ ([0-9.]+) Tm", stream)]
        # Exclude the top banner text at y > 800; verify every note line stays >= floor - step.
        body_ys = [y for y in ys if y < 700.0]
        assert body_ys, f"expected note lines on continuation page {page_idx}"
        assert min(body_ys) >= _NOTE_PAGE_FLOOR, (
            f"continuation page {page_idx} dropped below floor: {min(body_ys)} < {_NOTE_PAGE_FLOOR}"
        )
