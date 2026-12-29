"""Pass 8 regression tests for ``be-faktura-core`` audit fixes.

Covers:
1. Cross-part handoff from ``be-faktura-portal-recurring`` Pass 6:
   ``GET /api/v1/companies/{company_id}/faktura/epost-utseende/eksempel`` passes
   ``iban`` and ``bic`` from the company's primary bank account into
   ``portal_email.build_sample_email_preview(...)`` so English-mode IBAN/BIC
   and foreign-bank BIC/SWIFT render in the sample email preview.
2. Negative-zero normalisation across ``ehf._plain``, ``totals.line_net``,
   ``validation._check_decimal``, and ``schemas.discount_percent_to_rate`` so
   ``unit_price="-0.0000"`` / ``"-0.00"`` never emits ``-0.0000`` in EHF
   ``PriceAmount`` (fatal CEN EN 16931 BR-27) or drops decimals in ``_money``.
3. Linked-customer buyer snapshot refresh in ``update_draft`` and ``issue``:
   editing a customer's orgnr, name, or address in ``/parter/`` refreshes
   existing ``party_id``-linked drafts on save and at issue (matching
   ``_snapshot_seller``), while issued documents remain immutable afterwards.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

from myntos.api.v1.faktura.schemas import discount_percent_to_rate
from myntos.domain.faktura import ehf, totals
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocumentLine
from myntos.domain.faktura.service.validation import _check_decimal
from tests.conftest import write
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_faktura_domain import make_document, make_line
from tests.test_faktura_ehf_validation import Validator


def test_email_style_preview_includes_iban_and_bic_for_norwegian_and_foreign_primary_accounts(
    client: TestClient,
) -> None:
    """Handoff: sample email preview passes primary bank account iban & bic to portal_email."""
    company = signed_in_company(client)
    cid = company["id"]
    bank_id = company["bank_accounts"][0]["id"]

    # 1. Norwegian primary bank account with optional IBAN + BIC -> English preview shows both.
    patch_no = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_id}",
        json={"iban": "NO93 8601 1117 947", "bic": "DNBANOKK"},
    )
    assert patch_no.status_code == 200, patch_no.text

    preview_en = client.get(
        f"/api/v1/companies/{cid}/faktura/epost-utseende/eksempel",
        params={"spraak": "en"},
    )
    assert preview_en.status_code == 200, preview_en.text
    en_body = preview_en.json()
    assert "IBAN: NO93 8601 1117 947" in en_body["text_body"]
    assert "BIC/SWIFT: DNBANOKK" in en_body["text_body"]
    assert "NO93 8601 1117 947" in en_body["html_body"]
    assert "DNBANOKK" in en_body["html_body"]

    # 2. Foreign primary bank account (utenlandsk_bank) -> both nb & en previews render IBAN & BIC.
    add_fx = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": "BE68539007547034",
            "label": "Wise EUR",
            "account_kind": "utenlandsk_bank",
            "currency": "EUR",
            "iban": "BE68 5390 0754 7034",
            "bic": "TRWIBEB1",
        },
    )
    assert add_fx.status_code == 201, add_fx.text
    fx_acct = next(a for a in add_fx.json()["bank_accounts"] if a["label"] == "Wise EUR")
    promote = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{fx_acct['id']}",
        json={"is_primary": True},
    )
    assert promote.status_code == 200, promote.text

    for lang in ("nb", "en"):
        res = client.get(
            f"/api/v1/companies/{cid}/faktura/epost-utseende/eksempel",
            params={"spraak": lang},
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert "BE68 5390 0754 7034" in data["text_body"]
        assert "BIC/SWIFT: TRWIBEB1" in data["text_body"]
        assert "BE68 5390 0754 7034" in data["html_body"]
        assert "TRWIBEB1" in data["html_body"]


def test_negative_zero_normalised_across_ehf_totals_validation_and_schemas(
    client: TestClient,
) -> None:
    """Negative-zero decimals never emit -0.0000 (fatal CEN BR-27) or collapse _money scale."""
    # 1. Pure unit invariants
    assert ehf._plain(Decimal("-0")) == "0"
    assert ehf._plain(Decimal("-0.00")) == "0.00"
    assert ehf._plain(Decimal("-0.0000")) == "0.0000"
    assert ehf._money(Decimal("-0.00")) == "0.00"

    net = totals.line_net(quantity=Decimal("1"), unit_price=Decimal("-0.0000"))
    assert net == Decimal("0.00")
    assert not net.is_signed()

    checked = _check_decimal(Decimal("-0.0000"), field="pris", min_exponent=-4)
    assert checked == Decimal("0")
    assert not checked.is_signed()

    disc_rate = discount_percent_to_rate(Decimal("-0.00"))
    assert disc_rate == Decimal("0")
    assert not disc_rate.is_signed()

    # 2. Direct EHF render with raw negative-zero line fields still passes XSD + CEN + Peppol.
    validator = Validator()
    direct_doc = make_document(
        document_type=DocumentType.FAKTURA,
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0001",
        issue_date=date(2026, 6, 1),
        delivery_date=date(2026, 6, 1),
        due_date=date(2026, 6, 15),
        seller_orgnr="984851006",
        seller_in_foretaksregisteret=True,
        seller_organisation_form="AS",
        buyer_orgnr="984851006",
        buyer_reference="Ref 1",
    )
    direct_doc.lines = [
        make_line(line_no=1, description="Betalt tjeneste", unit_price="100.00"),
        SalesDocumentLine(
            line_no=2,
            description="Gratis tilleggslinje",
            quantity=Decimal("1"),
            unit_code="EA",
            unit_price=Decimal("-0.0000"),
            discount_rate=Decimal("-0.000000"),
            tax_code="3",
            tax_rate=Decimal("0.250000"),
            income_account_number="3000",
            net_amount=Decimal("-0.00"),
            vat_amount=Decimal("-0.00"),
        ),
    ]
    direct_xml = ehf.render(direct_doc)
    assert "-0.0000" not in direct_xml
    assert "-0.00" not in direct_xml
    assert '<cbc:PriceAmount currencyID="NOK">0.0000</cbc:PriceAmount>' in direct_xml
    direct_findings = [f for f in validator.validate(direct_xml) if f.flag == "fatal"]
    assert direct_findings == []

    # 3. End-to-end HTTP draft -> issue -> EHF download with negative-zero inputs.
    company = signed_in_company(client)
    cid = company["id"]
    draft = create_draft(
        client,
        cid,
        buyer_orgnr="984851006",
        buyer_reference="Ref 2",
        document_discount_percent="-0.00",
        document_discount_amount="-0.00",
        lines=[
            {
                "description": "Konsulentarbeid",
                "quantity": "1",
                "unit_price": "1000.00",
                "discount_percent": "-0.00",
                "tax_code": "3",
            },
            {
                "description": "Gratis prøve",
                "quantity": "1",
                "unit_price": "-0.0000",
                "discount_percent": "-0",
                "tax_code": "3",
            },
        ],
    )
    assert draft["lines"][1]["unit_price"] == "0"
    assert draft["lines"][1]["net_amount"] == "0.00"
    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    ehf_resp = client.get(f"/api/v1/companies/{cid}/faktura/{draft['id']}/ehf")
    assert ehf_resp.status_code == 200, ehf_resp.text
    xml = ehf_resp.text
    assert "-0.0000" not in xml
    assert "-0.00" not in xml
    fatal = [f for f in validator.validate(xml) if f.flag == "fatal"]
    assert fatal == []


def test_party_updates_refresh_buyer_snapshot_on_draft_save_and_issue_not_after_issue(
    client: TestClient,
) -> None:
    """Correcting a linked customer in /parter/ reaches existing drafts on PATCH and issue()."""
    company = signed_in_company(client)
    cid = company["id"]

    # Create a customer initially missing both orgnr and address (violates § 5-1-2).
    party_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Gammelt Kundenavn AS",
            "orgnr": None,
            "address_line": None,
            "postal_code": None,
            "city": None,
            "country": "NO",
        },
    )
    assert party_res.status_code == 201, party_res.text
    party_id = party_res.json()["id"]

    # Draft 1: verify saving (PATCH without re-sending party_id) picks up the edited customer.
    draft1 = create_draft(
        client,
        cid,
        party_id=party_id,
        buyer_name=None,
        buyer_orgnr=None,
        buyer_address_line=None,
        buyer_postal_code=None,
        buyer_city=None,
    )
    assert any(
        v["field"] == "buyer_address_line" and v["severity"] == "blokkerende"
        for v in draft1["violations"]
    )

    # Draft 2: will be issued directly without any intermediate PATCH on the draft.
    draft2 = create_draft(
        client,
        cid,
        party_id=party_id,
        buyer_name=None,
        buyer_orgnr=None,
        buyer_address_line=None,
        buyer_postal_code=None,
        buyer_city=None,
    )

    # Fix the customer in /parter/.
    fixed_party = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={
            "name": "Nytt Kundenavn AS",
            "orgnr": "910000012",
            "address_line": "Storgata 42",
            "postal_code": "0182",
            "city": "Oslo",
            "country": "NO",
        },
    )
    assert fixed_party.status_code == 200, fixed_party.text

    # Saving Draft 1 (updating an unrelated field) refreshes the linked buyer snapshot.
    saved1 = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft1['id']}",
        json={"note": "Oppdatert merknad"},
    )
    assert saved1.status_code == 200, saved1.text
    saved1_body = saved1.json()
    assert saved1_body["buyer_name"] == "Nytt Kundenavn AS"
    assert saved1_body["buyer_orgnr"] == "910000012"
    assert saved1_body["buyer_address_line"] == "Storgata 42"
    assert [v for v in saved1_body["violations"] if v["severity"] == "blokkerende"] == []

    # Issuing Draft 2 directly refreshes buyer details from Party and freezes them in EHF.
    issued2 = issue(client, cid, draft2["id"])
    assert issued2.status_code == 201, issued2.text
    issued2_body = issued2.json()
    assert issued2_body["buyer_name"] == "Nytt Kundenavn AS"
    assert issued2_body["buyer_orgnr"] == "910000012"
    assert issued2_body["buyer_address_line"] == "Storgata 42"

    ehf2 = client.get(f"/api/v1/companies/{cid}/faktura/{draft2['id']}/ehf")
    assert ehf2.status_code == 200, ehf2.text
    assert "Nytt Kundenavn AS" in ehf2.text
    assert "910000012" in ehf2.text
    assert "Storgata 42" in ehf2.text

    # Editing the customer again AFTER issue must NOT alter the already-issued invoice.
    later_party = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={
            "name": "Senere Kundenavn AS",
            "orgnr": "984851006",
            "address_line": "Karl Johans gate 1",
            "postal_code": "0154",
            "city": "Oslo",
            "country": "NO",
        },
    )
    assert later_party.status_code == 200, later_party.text

    fetched2 = client.get(f"/api/v1/companies/{cid}/faktura/{draft2['id']}")
    assert fetched2.status_code == 200
    assert fetched2.json()["buyer_name"] == "Nytt Kundenavn AS"
    assert fetched2.json()["buyer_orgnr"] == "910000012"
    assert fetched2.json()["buyer_address_line"] == "Storgata 42"
