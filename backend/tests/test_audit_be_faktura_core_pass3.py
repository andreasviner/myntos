"""Regression tests for be-faktura-core Pass 3 audit fixes."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from myntos.api.v1.faktura.schemas import discount_percent_to_rate
from myntos.domain.faktura import compliance, ehf, kid
from myntos.domain.faktura.errors import InvalidDiscountError, InvalidLineError
from myntos.domain.faktura.models import InvoiceStatus
from tests.conftest import register, write
from tests.test_faktura_api import (
    create_draft,
    draft_payload,
    issue,
    make_company,
    signed_in_company,
)
from tests.test_faktura_domain import TODAY, make_document, make_line
from tests.test_faktura_ehf_validation import Validator


def test_patch_inline_buyer_preserves_untouched_fields_and_resets_foreign_party(
    client: TestClient,
) -> None:
    """PATCH buyer_name on inline drafts preserves other buyer fields; party detach resets all."""
    company = signed_in_company(client)
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(
            buyer_name="Ola",
            buyer_orgnr="910000012",
            buyer_address_line="Storgata 1",
            buyer_postal_code="0155",
            buyer_city="Oslo",
            buyer_country="NO",
        ),
    )
    assert created.status_code == 201, created.text
    doc_id = created.json()["id"]

    # Fixing only buyer_name on an inline draft must NOT wipe orgnr/address/postal/city.
    renamed = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{doc_id}",
        json={"buyer_name": "Ola Nordmann"},
    )
    assert renamed.status_code == 200, renamed.text
    r_body = renamed.json()
    assert r_body["buyer_name"] == "Ola Nordmann"
    assert r_body["buyer_orgnr"] == "910000012"
    assert r_body["buyer_address_line"] == "Storgata 1"
    assert r_body["buyer_postal_code"] == "0155"
    assert r_body["buyer_city"] == "Oslo"
    assert r_body["buyer_country"] == "NO"

    # Explicit null on an inline draft clears ONLY those nulled fields.
    cleared = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{doc_id}",
        json={"buyer_orgnr": None, "buyer_city": None},
    )
    assert cleared.status_code == 200, cleared.text
    c_body = cleared.json()
    assert c_body["buyer_name"] == "Ola Nordmann"
    assert c_body["buyer_orgnr"] is None
    assert c_body["buyer_address_line"] == "Storgata 1"
    assert c_body["buyer_postal_code"] == "0155"
    assert c_body["buyer_city"] is None

    # Attach a foreign Swedish customer, then detach to a domestic ad-hoc buyer:
    # stale orgnr/address/country from the detached Swedish party must not leak.
    se_party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Svenska Kund AB",
            "address_line": "Kungsgatan 5",
            "postal_code": "11143",
            "city": "Stockholm",
            "country": "SE",
        },
    )
    assert se_party.status_code == 201, se_party.text
    attached = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{doc_id}",
        json={"party_id": se_party.json()["id"]},
    )
    assert attached.status_code == 200, attached.text
    assert attached.json()["buyer_country"] == "SE"

    detached = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{doc_id}",
        json={"buyer_name": "Ny Norsk Kunde"},
    )
    assert detached.status_code == 200, detached.text
    d_body = detached.json()
    assert d_body["party_id"] is None
    assert d_body["buyer_name"] == "Ny Norsk Kunde"
    assert d_body["buyer_address_line"] is None
    assert d_body["buyer_postal_code"] is None
    assert d_body["buyer_city"] is None
    assert d_body["buyer_country"] == "NO"


def test_bank_account_eligibility_foreign_iban_snapshot_ehf_kid_and_recurring_setup(
    client: TestClient,
) -> None:
    """Broker accounts stay ineligible; foreign IBAN accounts stay <=34 chars & keep BIC."""
    # 1. Company with ONLY an aksjemegler (brokerage) account -> recurring setup must report
    # has_bank_account=False, matching Company.is_recurring_setup_complete.
    session = register(client, email="broker-only@example.no")
    org_id = session["memberships"][0]["organization_id"]
    no_bank_company = make_company(
        client, org_id, orgnr="910000012", name="Broker Only AS", bank_account=None
    )
    broker_cid = no_bank_company["id"]
    broker_res = write(
        client,
        "POST",
        f"/api/v1/companies/{broker_cid}/bankkontoer",
        json={
            "account": "NORDNET-123456",
            "account_kind": "aksjemegler",
            "label": "Nordnet",
        },
    )
    assert broker_res.status_code == 201, broker_res.text

    setup = client.get(f"/api/v1/companies/{broker_cid}/faste-fakturaer/oppsett")
    assert setup.status_code == 200, setup.text
    assert setup.json()["has_bank_account"] is False
    assert setup.json()["ready"] is False

    # 2. Foreign bank account (utenlandsk_bank) with >34-char internal account ref + IBAN + BIC.
    company = signed_in_company(client)
    cid = company["id"]
    long_ref = "DEUTSCHE-BANK-MAIN-EUR-OPERATING-ACCOUNT-000123"
    assert len(long_ref) > 34
    fx_acct_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={
            "account": long_ref,
            "account_kind": "utenlandsk_bank",
            "iban": "DE89370400440532013000",
            "bic": "COBADEFFXXX",
            "currency": "EUR",
            "label": "Deutsche Bank EUR",
        },
    )
    assert fx_acct_res.status_code == 201, fx_acct_res.text
    fx_acct = next(
        a for a in fx_acct_res.json()["bank_accounts"] if a["account_kind"] == "utenlandsk_bank"
    )

    # Domestic NOK invoice paid to a foreign IBAN account:
    # - seller_bank_account snapshots the <=34-char IBAN (never overflowing VARCHAR(34))
    # - compliance warns if KID is turned on for a non-Norwegian account
    # - frozen EHF emits IBAN and keeps BIC instead of classifying as Norwegian BBAN.
    fx_bank_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(
            bank_account_id=fx_acct["id"],
            payment_reference="123456785",
            payment_reference_auto=False,
        ),
    )
    assert fx_bank_draft.status_code == 201, fx_bank_draft.text
    draft_body = fx_bank_draft.json()
    assert draft_body["seller_bank_account"] == "DE89370400440532013000"
    assert len(draft_body["seller_bank_account"]) <= 34
    assert draft_body["seller_iban"] == "DE89370400440532013000"
    assert draft_body["seller_bic"] == "COBADEFFXXX"
    assert any(v["field"] == "payment_reference" for v in draft_body["violations"])

    # Clear KID and issue -> frozen EHF carries IBAN + BIC and validates cleanly.
    cleared_kid = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft_body['id']}",
        json={"payment_reference": "", "payment_reference_auto": False},
    )
    assert cleared_kid.status_code == 200, cleared_kid.text
    issued = issue(client, cid, draft_body["id"])
    assert issued.status_code == 201, issued.text
    ehf_xml = client.get(f"/api/v1/companies/{cid}/faktura/{issued.json()['id']}/ehf").text
    assert "<cbc:ID>DE89370400440532013000</cbc:ID>" in ehf_xml
    assert "<cbc:ID>COBADEFFXXX</cbc:ID>" in ehf_xml
    validator = Validator()
    assert [f for f in validator.validate(ehf_xml) if f.fatal] == []

    # 3. Whitespace-only seller_iban on a foreign-currency invoice still falls back to BBAN.
    ws_iban_doc = make_document(
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0099",
        issue_date=TODAY,
        currency_code="EUR",
        exchange_rate=Decimal("11.50"),
        seller_bank_account="15062033158",
        seller_iban="   ",
        lines=[make_line()],
    )
    ws_xml = ehf.render(ws_iban_doc)
    assert "<cbc:ID>15062033158</cbc:ID>" in ws_xml

    # 4. If a bank account linked to a draft/invoice is later edited to an ineligible kind
    # (removing IBAN on a non-primary utenlandsk_bank), copy_as_draft and redate fall back
    # cleanly to the primary eligible account rather than raising InvalidBankAccountError.
    make_ineligible = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{fx_acct['id']}",
        json={"iban": ""},
    )
    assert make_ineligible.status_code == 200, make_ineligible.text

    copied = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{issued.json()['id']}/kopier")
    assert copied.status_code == 201, copied.text
    assert copied.json()["bank_account_id"] is None
    assert copied.json()["seller_bank_account"] == "15062033158"

    redate_preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued.json()['id']}/endre-dato/forhandsvis",
        json={"issue_date": (TODAY + timedelta(days=1)).isoformat()},
    )
    assert redate_preview.status_code == 200, redate_preview.text
    assert redate_preview.json()["can_proceed"] is True

    redated = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued.json()['id']}/endre-dato",
        json={"issue_date": (TODAY + timedelta(days=1)).isoformat()},
    )
    assert redated.status_code == 201, redated.text
    assert redated.json()["replacement"]["bank_account_id"] is None
    assert redated.json()["replacement"]["seller_bank_account"] == "15062033158"


def test_xml_illegal_control_chars_caught_in_compliance_and_stripped_on_draft_and_credit_note(
    client: TestClient,
) -> None:
    """XML-illegal C0 control chars cannot bypass compliance or produce empty EHF elements."""
    ctrl_doc = make_document(
        buyer_name="\x01\x02",
        buyer_orgnr=None,
        buyer_address_line="\x0b",
        buyer_postal_code="\x0c",
        delivery_place="\x00",
        seller_bank_account="\x00",
        lines=[make_line(description="\x01\x7f")],
    )
    blocking_fields = {
        v.field for v in compliance.blocking(compliance.check(ctrl_doc, today=TODAY))
    }
    assert "buyer_name" in blocking_fields
    assert "buyer_address_line" in blocking_fields
    assert "delivery_place" in blocking_fields
    assert "seller_bank_account" in blocking_fields
    assert "lines[1].description" in blocking_fields

    company = signed_in_company(client)
    cid = company["id"]
    draft_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(
            buyer_name="Kunde\x00 AS",
            delivery_place="Oslo\x01",
            note="Merknad\x00\x0btekst",
            lines=[
                {
                    "description": "Tjeneste\x00\x01 1",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        ),
    )
    assert draft_res.status_code == 201, draft_res.text
    body = draft_res.json()
    assert body["buyer_name"] == "Kunde AS"
    assert body["delivery_place"] == "Oslo"
    assert body["note"] == "Merknadtekst"
    assert body["lines"][0]["description"] == "Tjeneste 1"

    issued = issue(client, cid, body["id"])
    assert issued.status_code == 201, issued.text
    xml = client.get(f"/api/v1/companies/{cid}/faktura/{issued.json()['id']}/ehf").text
    validator = Validator()
    assert [f for f in validator.validate(xml) if f.fatal] == []

    # Credit note with control-char-only line description is refused with 422 invalid_line.
    bad_cn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued.json()['id']}/kreditnota",
        json={
            "lines": [
                {
                    "description": "\x01\x02",
                    "quantity": "1",
                    "unit_price": "100.00",
                    "tax_code": "3",
                }
            ]
        },
    )
    assert bad_cn.status_code == 422, bad_cn.text
    assert bad_cn.json()["code"] == "invalid_line"


def test_number_series_future_year_kid_preview_and_non_finite_discount(
    client: TestClient,
) -> None:
    """PUT /nummerserie previews KID against target year; NaN discount raises domain error."""
    company = signed_in_company(client)
    cid = company["id"]
    primary_id = company["bank_accounts"][0]["id"]
    upd_ocr = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{primary_id}",
        json={"ocr_enabled": True, "ocr_kid_format": "aar_faktura", "ocr_kid_length": 10},
    )
    assert upd_ocr.status_code == 200, upd_ocr.text

    future_year = date.today().year + 2
    res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence", "year": future_year, "next_number": 5},
    )
    assert res.status_code == 200, res.text
    series = res.json()
    assert series["current_year"] == future_year
    assert series["next_document_number"] == f"{future_year}-0005"
    assert series["next_payment_reference"].startswith(f"{future_year}00005")
    assert kid.is_valid(series["next_payment_reference"])

    for non_finite in (Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity"), Decimal("-Infinity")):
        with pytest.raises(InvalidLineError):
            discount_percent_to_rate(non_finite)
        with pytest.raises(InvalidDiscountError):
            discount_percent_to_rate(non_finite, is_document=True)


def test_internal_note_preserved_on_payment_due_date_and_redate_responses(
    client: TestClient,
) -> None:
    """Mutating due date, payments, or invoice date must keep internal_note on the response."""
    company = signed_in_company(client)
    cid = company["id"]
    note_text = "Kun for regnskapsfører: avtalt med daglig leder"

    draft = create_draft(client, cid, internal_note=note_text)
    assert draft["internal_note"] == note_text

    issued = issue(client, cid, draft["id"]).json()
    assert issued["internal_note"] == note_text

    issue_day = date.fromisoformat(issued["issue_date"])
    new_due = (issue_day + timedelta(days=20)).isoformat()
    due_res = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/forfallsdato",
        json={"due_date": new_due},
    )
    assert due_res.status_code == 200, due_res.text
    assert due_res.json()["internal_note"] == note_text

    pay_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/innbetalinger",
        json={"paid_on": issued["issue_date"], "amount": issued["gross_total"]},
    )
    assert pay_res.status_code == 201, pay_res.text
    assert pay_res.json()["internal_note"] == note_text

    rev_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/innbetalinger/reverser",
    )
    assert rev_res.status_code == 201, rev_res.text
    assert rev_res.json()["internal_note"] == note_text

    redate_day = (issue_day - timedelta(days=1)).isoformat()
    redate_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato",
        json={"issue_date": redate_day},
    )
    assert redate_res.status_code == 201, redate_res.text
    assert redate_res.json()["original"]["internal_note"] == note_text
