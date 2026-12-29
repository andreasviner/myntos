"""Regression tests for be-faktura-core Pass 5 audit fixes."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi.testclient import TestClient

from myntos.core.clock import oslo_today
from myntos.domain.faktura import compliance, ehf, pdf, totals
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
from tests.test_faktura_pdf import content_streams


def test_redate_preserves_supplements_document_pk_for_etterfakturering_invoice(
    client: TestClient,
) -> None:
    """Redating a supplemental VAT invoice keeps supplements_document_pk and VAT eligibility."""
    today = oslo_today()
    # Place pre-registration delivery and registration date in the current year.
    reg_date = date(today.year, 3, 1)
    delivery_date = date(today.year, 2, 10)
    supp_issue_date = date(today.year, 3, 5)
    redate_target = date(today.year, 3, 12)
    if supp_issue_date > today:
        reg_date = today - timedelta(days=5)
        delivery_date = today - timedelta(days=10)
        supp_issue_date = today - timedelta(days=2)
        redate_target = today - timedelta(days=1)

    session = register(client, email="redate-supp-pass5@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = make_company(
        client,
        org_id,
        vat_registered=False,
        first_financial_year=min(delivery_date.year, today.year),
    )
    cid = company["id"]

    # 1. Issue a pre-registration 0% invoice above 50 000 kr.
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

    # 2. Activate VAT registration from reg_date (strictly after delivery_date).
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

    # 3. Issue supplemental 25% VAT invoice via etterfakturering (delivery < reg_date <= issue).
    ef_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/etterfakturer",
        json={
            "document_id": orig_inv["id"],
            "tax_code": "3",
            "issue_date": supp_issue_date.isoformat(),
        },
    )
    assert ef_res.status_code == 201, ef_res.text
    supp_id = ef_res.json()["replacement_document_id"]

    # 4. Preview redating the supplemental invoice to another post-registration date:
    # must NOT falsely block on merverdiavgiftsloven § 15-14 despite delivery_date < reg_date.
    preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{supp_id}/endre-dato/forhandsvis",
        json={"issue_date": redate_target.isoformat()},
    )
    assert preview.status_code == 200, preview.text
    prev_body = preview.json()
    assert prev_body["can_proceed"] is True, prev_body["blocking"]
    assert not any(v["field"] == "seller_vat_registered" for v in prev_body["blocking"])

    # 5. Execute redate -> replacement invoice succeeds with VAT intact and keeps
    # supplements_document_pk persisted (verified by previewing a second redate).
    redated = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{supp_id}/endre-dato",
        json={"issue_date": redate_target.isoformat()},
    )
    assert redated.status_code == 201, redated.text
    repl = redated.json()["replacement"]
    assert repl["issue_date"] == redate_target.isoformat()
    assert repl["seller_vat_registered"] is True
    assert repl["vat_total"] == "15000.00"

    second_preview = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{repl['id']}/endre-dato/forhandsvis",
        json={"issue_date": (redate_target + timedelta(days=1)).isoformat()},
    )
    assert second_preview.status_code == 200, second_preview.text
    assert second_preview.json()["can_proceed"] is True, second_preview.json()["blocking"]


def test_outside_books_dates_blocked_in_kontroll_and_redate_preview(client: TestClient) -> None:
    """Dates before earliest financial year or after wound_up_on block kontroll & redate preview."""
    today = oslo_today()
    company = signed_in_company(client)
    cid = company["id"]
    prior_year_date = date(today.year - 1, 12, 31)

    # 1. Draft dated before company's first financial year -> blocked in kontroll (NB and EN).
    draft = create_draft(
        client,
        cid,
        issue_date=prior_year_date.isoformat(),
        delivery_date=today.isoformat(),
    )
    assert any(
        v["field"] == "issue_date" and v["rule"] == "Regnskapsår" and v["severity"] == "blokkerende"
        for v in draft["violations"]
    )
    kontroll_en = client.get(
        f"/api/v1/companies/{cid}/faktura/{draft['id']}/kontroll",
        headers={"Accept-Language": "en"},
    )
    assert kontroll_en.status_code == 200
    yr_v = [v for v in kontroll_en.json() if v["rule"] == "Regnskapsår"]
    assert len(yr_v) == 1
    assert "first financial year" in yr_v[0]["message"].lower()

    # 2. Issued invoice dated before wound_up -> redate preview to prior year blocks.
    wound_up = today - timedelta(days=2)
    issued_day = wound_up - timedelta(days=2)
    if issued_day.year < today.year:
        wound_up = date(today.year, 1, 3)
        issued_day = date(today.year, 1, 2)
    ok_draft = create_draft(
        client,
        cid,
        issue_date=issued_day.isoformat(),
        delivery_date=issued_day.isoformat(),
        due_date=(issued_day + timedelta(days=14)).isoformat(),
    )
    issued = issue(client, cid, ok_draft["id"]).json()
    prev_prior = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato/forhandsvis",
        json={"issue_date": prior_year_date.isoformat()},
    )
    assert prev_prior.status_code == 200, prev_prior.text
    assert prev_prior.json()["can_proceed"] is False
    assert any(v["rule"] == "Regnskapsår" for v in prev_prior.json()["blocking"])

    # 3. Wound-up company: dates after wound_up_on block in kontroll and redate preview.
    upd = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning/opplosning",
        json={"siste_dag": wound_up.isoformat(), "bekreftet": True},
    )
    assert upd.status_code == 200, upd.text

    post_wound_draft = create_draft(client, cid, issue_date=today.isoformat())
    assert any(
        v["field"] == "issue_date"
        and v["rule"] == "Oppløst selskap"
        and v["severity"] == "blokkerende"
        for v in post_wound_draft["violations"]
    )
    kontroll_wound_en = client.get(
        f"/api/v1/companies/{cid}/faktura/{post_wound_draft['id']}/kontroll",
        headers={"Accept-Language": "en"},
    )
    assert kontroll_wound_en.status_code == 200
    assert any(
        v["rule"] == "Oppløst selskap" and "dissolved" in v["message"].lower()
        for v in kontroll_wound_en.json()
    )

    prev_wound = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{issued['id']}/endre-dato/forhandsvis",
        json={"issue_date": (wound_up - timedelta(days=1)).isoformat()},
    )
    assert prev_wound.status_code == 200, prev_wound.text
    # credit_note_date is today (> wound_up), so preview must block cleanly.
    assert prev_wound.json()["can_proceed"] is False
    assert any(
        v["field"] == "credit_note_date" and v["rule"] == "Oppløst selskap"
        for v in prev_wound.json()["blocking"]
    )


def test_number_series_unseparated_year_sequence_blocks_other_year_collision(
    client: TestClient,
) -> None:
    """Switching to unseparated YYYYNNNN refuses when another year has a colliding sequential no."""
    company = signed_in_company(client)
    cid = company["id"]
    today = oslo_today()
    next_year = today.year + 1
    colliding_seq = next_year * 10_000 + 2  # e.g. 20270002

    set_seq = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "sequential", "next_number": colliding_seq},
    )
    assert set_seq.status_code == 200, set_seq.text
    inv = issue(client, cid, create_draft(client, cid)["id"]).json()
    assert inv["document_number"] == str(colliding_seq)

    # Switching in `today.year` to unseparated year_sequence (4 digits) would later
    # collide on `next_year`'s 2nd invoice -> must refuse with 409 number_series_conflict.
    bad_switch = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={
            "number_format": "year_sequence",
            "year_separator": "",
            "sequence_digits": 4,
        },
    )
    assert bad_switch.status_code == 409, bad_switch.text
    assert bad_switch.json()["code"] == "number_series_conflict"

    # With a hyphen separator (YYYY-NNNN), no collision is possible -> succeeds.
    hyphen_switch = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={
            "number_format": "year_sequence",
            "year_separator": "-",
            "sequence_digits": 4,
        },
    )
    assert hyphen_switch.status_code == 200, hyphen_switch.text

    # Advancing next_year's counter past the colliding sequence (to 3) resolves the
    # collision so switching to unseparated format succeeds cleanly.
    advance_next = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={"number_format": "year_sequence", "year": next_year, "next_number": 3},
    )
    assert advance_next.status_code == 200, advance_next.text
    unsep_ok = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={
            "number_format": "year_sequence",
            "year_separator": "",
            "sequence_digits": 4,
        },
    )
    assert unsep_ok.status_code == 200, unsep_ok.text


def test_mixed_exempt_reasons_order_independent_pdf_wrap_en_i18n_and_vat_code_0_warning(
    client: TestClient,
) -> None:
    """Mixed code 0 + 6 keeps both reasons in canonical order; VAT-reg code 0 warns cleanly."""
    doc_0_6 = make_document(
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0001",
        issue_date=TODAY,
        vat_registered=False,
        lines=[
            make_line(line_no=1, quantity="1", unit_price="100.00", tax_code="0"),
            make_line(line_no=2, quantity="1", unit_price="200.00", tax_code="6"),
        ],
    )
    doc_6_0 = make_document(
        status=InvoiceStatus.UTSTEDT,
        document_number="2026-0002",
        issue_date=TODAY,
        vat_registered=False,
        lines=[
            make_line(line_no=1, quantity="1", unit_price="200.00", tax_code="6"),
            make_line(line_no=2, quantity="1", unit_price="100.00", tax_code="0"),
        ],
    )
    reason_a = totals.totals(doc_0_6).subtotals[0].reason
    reason_b = totals.totals(doc_6_0).subtotals[0].reason
    assert reason_a == reason_b
    assert reason_a is not None
    assert "kapittel 3" in reason_a
    assert "ikke registrert i Merverdiavgiftsregisteret" in reason_a

    # Combined TaxExemptionReason passes XSD + CEN EN 16931 + Peppol BIS 3.0 cleanly.
    validator = Validator()
    assert [f for f in validator.validate(ehf.render(doc_0_6)) if f.fatal] == []

    # PDF wraps the combined exemption reason across lines instead of overflowing.
    rendered_pdf = pdf.render(doc_0_6)
    stream_text = content_streams(rendered_pdf).decode("cp1252")
    assert "kapittel 3" in stream_text
    assert "Merverdiavgiftsregisteret" in stream_text

    # VAT-registered seller using code 0 gets a non-blocking ADVARSEL (skipped on reverse_charge).
    vat_reg_code0 = make_document(
        vat_registered=True,
        reverse_charge=False,
        lines=[make_line(line_no=1, quantity="1", unit_price="500.00", tax_code="0")],
    )
    findings = compliance.check(vat_reg_code0, today=TODAY)
    assert compliance.blocking(findings) == []
    assert any(
        v.field == "lines"
        and v.severity is compliance.Severity.ADVARSEL
        and "mva-kode 0" in v.message
        for v in findings
    )
    vat_reg_rc = make_document(
        vat_registered=True,
        reverse_charge=True,
        lines=[make_line(line_no=1, quantity="1", unit_price="500.00", tax_code="0")],
    )
    assert not any("mva-kode 0" in v.message for v in compliance.check(vat_reg_rc, today=TODAY))

    # Cleaned KID (without raw whitespace/control chars) is echoed in invalid-KID warnings.
    dirty_kid_doc = make_document(payment_reference="  12345\x00  ", payment_reference_auto=False)
    kid_warns = [
        v for v in compliance.check(dirty_kid_doc, today=TODAY) if v.field == "payment_reference"
    ]
    assert len(kid_warns) == 1
    assert "\x00" not in kid_warns[0].message
    assert "12345" in kid_warns[0].message

    # API English localization translates BOTH sentences of the combined exemption reason
    # and the VAT-registered code 0 warning cleanly.
    session = register(client, email="exempt-en-pass5@example.no")
    org_id = session["memberships"][0]["organization_id"]
    unreg = make_company(client, org_id, vat_registered=False)
    mix_draft = create_draft(
        client,
        unreg["id"],
        lines=[
            {
                "description": "Under grense",
                "quantity": "1",
                "unit_price": "100.00",
                "tax_code": "0",
            },
            {
                "description": "Helsetjeneste",
                "quantity": "1",
                "unit_price": "200.00",
                "tax_code": "6",
            },
        ],
    )
    en_doc = client.get(
        f"/api/v1/companies/{unreg['id']}/faktura/{mix_draft['id']}",
        headers={"Accept-Language": "en"},
    )
    assert en_doc.status_code == 200
    en_reason = en_doc.json()["subtotals"][0]["reason"]
    assert "exempt" in en_reason.lower()
    assert "not registered" in en_reason.lower()
    assert "Merverdiavgiftsregisteret" not in en_reason or "VAT" in en_reason

    reg = make_company(client, org_id, orgnr="910000012", name="MVA Reg AS", vat_registered=True)
    warn_draft = create_draft(
        client,
        reg["id"],
        lines=[
            {"description": "Feil kode", "quantity": "1", "unit_price": "500.00", "tax_code": "0"}
        ],
    )
    en_check = client.get(
        f"/api/v1/companies/{reg['id']}/faktura/{warn_draft['id']}/kontroll",
        headers={"Accept-Language": "en"},
    )
    assert en_check.status_code == 200
    assert any(
        v["field"] == "lines" and v["severity"] == "advarsel" and "VAT code 0" in v["message"]
        for v in en_check.json()
    )


def test_update_draft_dimensions_with_inactive_project_and_orphan_fx_date(
    client: TestClient,
) -> None:
    """Editing dimensions on a draft with an inactive project preserves it; FX date stays clean."""
    company = signed_in_company(client)
    cid = company["id"]

    # Create a project (auto-links a PROSJEKT dimension value) and two AVDELING values.
    proj_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"code": "P-INACT", "name": "Prosjekt som arkiveres"},
    )
    assert proj_res.status_code == 201, proj_res.text
    proj_id = proj_res.json()["id"]

    dims = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVD", "description": "Avdeling"},
    ).json()
    avd_dim = next(d for d in dims if d["code"] == "AVD")
    v1_dims = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{avd_dim['id']}/verdier",
        json={"value": "A1", "description": "Avdeling 1"},
    ).json()
    a1_id = next(d for d in v1_dims if d["id"] == avd_dim["id"])["values"][0]["id"]
    v2_dims = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{avd_dim['id']}/verdier",
        json={"value": "A2", "description": "Avdeling 2"},
    ).json()
    a2_id = next(
        v["id"]
        for d in v2_dims
        if d["id"] == avd_dim["id"]
        for v in d["values"]
        if v["value"] == "A2"
    )

    # Second active project so we can also test rejecting a second PROSJEKT dimension value.
    proj2_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"code": "P-AKTIV", "name": "Annet aktivt prosjekt"},
    )
    assert proj2_res.status_code == 201, proj2_res.text
    proj2_dim_id = proj2_res.json()["dimension_value_id"]
    assert proj2_dim_id is not None

    draft = create_draft(client, cid, project_id=proj_id, dimension_value_ids=[a1_id])
    proj_dim_id = next(vid for vid in draft["dimension_value_ids"] if vid != a1_id)

    # Deactivate the linked project (which also deactivates its PROSJEKT dimension value).
    deact = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/timer/prosjekter/{proj_id}",
        json={"active": False},
    )
    assert deact.status_code == 200, deact.text

    # Updating AVDELING from A1 -> A2 on the draft must succeed and keep the inactive project link.
    upd = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        json={"dimension_value_ids": [a2_id]},
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["project_id"] == proj_id
    assert set(upd.json()["dimension_value_ids"]) == {a2_id, proj_dim_id}

    # A second PROSJEKT dimension alongside the preserved inactive project must fail.
    dup_type = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        json={"dimension_value_ids": [a2_id, proj2_dim_id]},
    )
    assert dup_type.status_code == 422, dup_type.text
    assert dup_type.json()["code"] == "invalid_dimension"

    # Supplying duplicate preserved project dim ID must still fail cleanly with 422.
    dup_id = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{draft['id']}",
        json={"dimension_value_ids": [proj_dim_id, proj_dim_id]},
    )
    assert dup_id.status_code == 422, dup_id.text
    assert dup_id.json()["code"] == "invalid_dimension"

    # Orphan exchange_rate_date without exchange_rate on an FX draft is ignored (never persisted).
    fx_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json=draft_payload(currency_code="EUR", exchange_rate=None),
    )
    assert fx_draft.status_code == 201, fx_draft.text
    orphan_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faktura/{fx_draft.json()['id']}",
        json={"exchange_rate_date": TODAY.isoformat()},
    )
    assert orphan_patch.status_code == 200, orphan_patch.text
    assert orphan_patch.json()["exchange_rate"] is None
    assert orphan_patch.json()["exchange_rate_date"] is None


def test_recurring_generated_drafts_include_period_lock_and_test_draft_pdf_hides_kid(
    client: TestClient,
) -> None:
    """Recurring draft generation includes book violations; test-company draft PDF omits KID."""
    company = signed_in_company(client)
    cid = company["id"]
    today = oslo_today()

    # Complete recurring setup and create a customer + recurring template.
    setup = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@nordmann.no",
            "recurring_default_channel": "auto",
            "complete_recurring_setup": True,
        },
    )
    assert setup.status_code == 200, setup.text

    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Abonnementskunde AS",
            "orgnr": "910000012",
            "address_line": "Storgata 5",
            "postal_code": "0155",
            "city": "Oslo",
        },
    ).json()

    tpl_payload = {
        "party_id": party["id"],
        "title": "Månedlig drift",
        "interval": "maanedlig",
        "next_issue_date": today.isoformat(),
        "lines": [
            {
                "description": "Drift {periode}",
                "quantity": "1",
                "unit_price": "1500.00",
                "tax_code": "3",
            }
        ],
    }
    tpl1 = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer", json=tpl_payload)
    assert tpl1.status_code == 201, tpl1.text
    tpl2 = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer", json=tpl_payload)
    assert tpl2.status_code == 201, tpl2.text
    tpl3 = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer", json=tpl_payload)
    assert tpl3.status_code == 201, tpl3.text

    # Lock current month so any draft generated today carries a blocking Periodelås violation.
    lock_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": today.year, "maaned": today.month},
    )
    assert lock_res.status_code == 200, lock_res.text

    # 1. POST .../faste-fakturaer/{id}/generer
    gen_one = write(
        client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/{tpl1.json()['id']}/generer"
    )
    assert gen_one.status_code == 201, gen_one.text
    assert any(
        v["field"] == "issue_date" and v["rule"] == "Periodelås" and v["severity"] == "blokkerende"
        for v in gen_one.json()["draft"]["violations"]
    )

    # 2. POST .../faste-fakturaer/{id}/kjor (manuell mode -> creates draft)
    run_one = write(
        client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/{tpl2.json()['id']}/kjor"
    )
    assert run_one.status_code == 201, run_one.text
    assert any(
        v["field"] == "issue_date" and v["rule"] == "Periodelås" and v["severity"] == "blokkerende"
        for v in run_one.json()["document"]["violations"]
    )

    # 3. POST .../faste-fakturaer/generer-forfalte
    gen_due = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/generer-forfalte")
    assert gen_due.status_code == 201, gen_due.text
    assert len(gen_due.json()) == 1
    assert any(
        v["field"] == "issue_date" and v["rule"] == "Periodelås" and v["severity"] == "blokkerende"
        for v in gen_due.json()[0]["draft"]["violations"]
    )

    # 4. Test-company draft PDF with payment_reference_auto=True hides KID in both header & footer.
    test_draft = make_document(
        status=InvoiceStatus.UTKAST,
        payment_reference=None,
        payment_reference_auto=True,
        lines=[make_line()],
    )
    test_stream = content_streams(pdf.render(test_draft, is_test=True)).decode("cp1252")
    assert "KID" not in test_stream
