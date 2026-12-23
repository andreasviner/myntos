"""Comprehensive tests for private individuals without an orgnr («Privatperson uten org.nr.»).

Covers:
1. Reversible Alembic migration ``o3c4d5e6f703`` (upgrade -> downgrade -> upgrade, plus
   downgrade refusal when NULL orgnr rows exist).
2. Private-person entity creation, address requirement, multiple private profiles alongside
   normal companies in the same organisation, strict CompanyMembership isolation, and upgrading
   a private profile to a real 9-digit orgnr later.
3. Full invoicing workflow without orgnr or VAT: draft, issue with KID, clean PDF without
   Org.nr/MVA/None artifacts, shareable portal link, payment matching, overdue purring + PDF,
   credit note, recurring invoice templates, and mass-invoicing 50 annual ground-lease
   (grunnleie) invoices with 0 % VAT & KID (bypassing mandatory EHF gate).
4. Strict server-side VAT & Foretaksregisteret rejection on private profiles.
5. Graceful 409/422 guards on every orgnr-only feature (Peppol/EHF, Brreg, Altinn, MVA,
   skattemelding, RF-1086, årsregnskap, A-melding, SAF-T Financial XML while Excel/ZIP succeed).
6. Portable ``regnskap-dump`` v1.0 ZIP round-trip for private profiles and mismatch blocking.
"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient

from myntos.db.base import Base
from myntos.domain.ledger.models import PRIVATE_ORG_FORM
from myntos.integrations import ademico
from tests.conftest import register, write
from tests.test_cashflow_api import ORGNR, THIS_YEAR, create_company
from tests.test_faktura_pdf import content_streams

BACKEND_ROOT = Path(__file__).resolve().parents[1]
VALID_BANK = "15062033158"
UPGRADE_ORGNR = "910000047"


def _org_id(session: dict[str, Any]) -> int:
    return int(session["memberships"][0]["organization_id"])


def _create_private_profile(
    client: TestClient,
    org_id: int,
    *,
    name: str = "Ola Nordmann",
    address_line: str = "Fjordveien 12",
    postal_code: str = "0150",
    city: str = "Oslo",
    bank_account: str | None = VALID_BANK,
    first_financial_year: int = THIS_YEAR,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "organization_id": org_id,
        "orgnr": None,
        "is_private": True,
        "name": name,
        "address_line": address_line,
        "postal_code": postal_code,
        "city": city,
        "vat_registered": False,
        "in_foretaksregisteret": False,
        "organisation_form": PRIVATE_ORG_FORM,
        "first_financial_year": first_financial_year,
    }
    if bank_account is not None:
        body["bank_account"] = bank_account
    resp = write(client, "POST", "/api/v1/companies", json=body)
    assert resp.status_code == 201, resp.text
    data: dict[str, Any] = resp.json()
    return data


def _add_customer(
    client: TestClient,
    company_id: int,
    *,
    name: str,
    address_line: str = "Hyttestien 1",
    postal_code: str = "3580",
    city: str = "Geilo",
    orgnr: str | None = None,
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={
            "party_type": "kunde",
            "name": name,
            "orgnr": orgnr,
            "address_line": address_line,
            "postal_code": postal_code,
            "city": city,
        },
    )
    assert resp.status_code == 201, resp.text
    party: dict[str, Any] = resp.json()
    return party


# ---------------------------------------------------------------------------
# 1. Reversible Alembic migration
# ---------------------------------------------------------------------------


def test_private_person_migration_reversible_and_guards_null_downgrade(tmp_path: Path) -> None:
    """Upgrade -> downgrade -> upgrade works on SQLite; downgrade refuses if NULL orgnr exists."""
    db_file = tmp_path / "mig_test.db"
    engine = sa.create_engine(f"sqlite:///{db_file}")

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    script = ScriptDirectory.from_config(config)
    revisions = list(reversed(list(script.walk_revisions())))

    # Run all migrations up to and including o3c4d5e6f703
    target_idx = next(i for i, r in enumerate(revisions) if r.revision == "o3c4d5e6f703")
    up_to_target = revisions[: target_idx + 1]
    target_rev = revisions[target_idx]

    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn, opts={"target_metadata": Base.metadata})
        with Operations.context(ctx):
            for rev in up_to_target:
                rev.module.upgrade()

        insp = sa.inspect(conn)
        comp_cols = {c["name"]: c for c in insp.get_columns("company")}
        doc_cols = {c["name"]: c for c in insp.get_columns("sales_document")}
        assert comp_cols["orgnr"]["nullable"] is True
        assert doc_cols["seller_orgnr"]["nullable"] is True

        # Clean downgrade when no NULL orgnr rows exist, then re-upgrade
        with Operations.context(ctx):
            target_rev.module.downgrade()
        insp_down = sa.inspect(conn)
        comp_cols_down = {c["name"]: c for c in insp_down.get_columns("company")}
        assert comp_cols_down["orgnr"]["nullable"] is False

        with Operations.context(ctx):
            target_rev.module.upgrade()

        # Insert an organization and a private company (orgnr=NULL) -> downgrade MUST refuse
        conn.execute(
            sa.text(
                "INSERT INTO organization (id, name, slug, name_is_placeholder, created_at) "
                "VALUES (1, 'Privat Test', 'privat-test', 0, '2026-01-01 00:00:00')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO company (id, organization_id, orgnr, name, country, currency_code, "
                "organisation_form, vat_registered, vat_period_type, vat_category, "
                "in_foretaksregisteret, plan, ki_enabled, agent_access_enabled, "
                "data_sharing, created_at) "
                "VALUES (1, 1, NULL, 'Ola Privat', 'NO', 'NOK', 'PRIVAT', 0, "
                "'toMaaneder', 'alminnelig', 0, 'free', 1, 0, 'none', '2026-01-01 00:00:00')"
            )
        )
        with pytest.raises(RuntimeError, match="NULL orgnr"), Operations.context(ctx):
            target_rev.module.downgrade()

    engine.dispose()


# ---------------------------------------------------------------------------
# 2. Creation, multi-company coexistence, isolation, and upgrade to 9-digit orgnr
# ---------------------------------------------------------------------------


def test_private_profile_creation_coexistence_isolation_and_upgrade(client: TestClient) -> None:
    session = register(client, "grunneier@example.no")
    org_id = _org_id(session)

    # Missing address is refused cleanly
    no_addr = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": None,
            "is_private": True,
            "name": "Ola Uten Adresse",
            "first_financial_year": THIS_YEAR,
        },
    )
    assert no_addr.status_code == 422
    assert no_addr.json()["code"] == "private_address_required"

    # VAT registration is refused server-side on create
    bad_vat = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": None,
            "is_private": True,
            "name": "Ola MVA",
            "address_line": "Gate 1",
            "vat_registered": True,
            "first_financial_year": THIS_YEAR,
        },
    )
    assert bad_vat.status_code == 409
    assert bad_vat.json()["code"] == "company_orgnr_required"

    # Can hold multiple private profiles alongside a normal AS in the same organisation
    priv1 = _create_private_profile(client, org_id, name="Ola Nordmann (Hyttetomt)")
    priv2 = _create_private_profile(client, org_id, name="Ola Nordmann (Utleie)")
    biz = create_company(client, org_id, orgnr=ORGNR, name="Nordmann AS")

    assert priv1["orgnr"] is None
    assert priv1["is_private"] is True
    assert priv1["organisation_form"] == PRIVATE_ORG_FORM
    assert priv1["vat_registered"] is False
    assert priv2["orgnr"] is None
    assert priv2["id"] != priv1["id"]
    assert biz["orgnr"] == ORGNR
    assert biz["is_private"] is False

    # Server-side PATCH blocks enabling VAT or Foretaksregisteret while orgnr is None
    patch_vat = write(
        client,
        "PATCH",
        f"/api/v1/companies/{priv1['id']}",
        json={"vat_registered": True},
    )
    assert patch_vat.status_code == 409
    assert patch_vat.json()["code"] == "company_orgnr_required"

    patch_foretak = write(
        client,
        "PATCH",
        f"/api/v1/companies/{priv1['id']}",
        json={"in_foretaksregisteret": True},
    )
    assert patch_foretak.status_code == 409
    assert patch_foretak.json()["code"] == "company_orgnr_required"

    # Strict CompanyMembership isolation: another user cannot read private profile
    other_client = TestClient(client.app, base_url="https://testserver")
    register(other_client, "nabo@example.no")
    isolated = other_client.get(f"/api/v1/companies/{priv1['id']}")
    assert isolated.status_code == 404

    # Upgrade priv2 later by adding a real 9-digit orgnr (registering an ENK/AS)
    upgraded = write(
        client,
        "PATCH",
        f"/api/v1/companies/{priv2['id']}",
        json={"orgnr": UPGRADE_ORGNR, "organisation_form": "ENK"},
    )
    assert upgraded.status_code == 200, upgraded.text
    up_body = upgraded.json()
    assert up_body["orgnr"] == UPGRADE_ORGNR
    assert up_body["is_private"] is False
    assert up_body["organisation_form"] == "ENK"


# ---------------------------------------------------------------------------
# 3. Invoicing, clean PDF, portal, payment, purring, recurring, and 50x mass invoicing
# ---------------------------------------------------------------------------


def test_private_invoicing_pdf_portal_payment_purring_and_vat_blocking(
    client: TestClient,
) -> None:
    session = register(client, "utleier@example.no")
    priv = _create_private_profile(
        client,
        _org_id(session),
        name="Kari Grunneier",
        address_line="Strandveien 7",
        postal_code="3208",
        city="Sandefjord",
        first_financial_year=(date.today() - timedelta(days=40)).year,
    )
    cid = priv["id"]
    cust = _add_customer(client, cid, name="Per Hytteeier", address_line="Knausen 3")

    # Server-side VAT rejection on invoice draft (tax_code="3" = 25 % MVA)
    vat_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": cust["id"],
            "buyer_is_business": False,
            "delivery_date": f"{THIS_YEAR}-01-10",
            "delivery_place": "Sandefjord",
            "due_date": f"{THIS_YEAR}-01-24",
            "lines": [
                {
                    "description": "Grunnleie 2026",
                    "quantity": "1",
                    "unit_code": "ANN",
                    "unit_price": "4500.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert vat_draft.status_code in {409, 422}

    # Valid 0 % VAT draft with auto KID
    past_due = (date.today() - timedelta(days=25)).isoformat()
    past_delivery = (date.today() - timedelta(days=40)).isoformat()
    draft_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": cust["id"],
            "buyer_is_business": False,
            "delivery_date": past_delivery,
            "delivery_place": "Sandefjord",
            "due_date": past_due,
            "payment_reference_auto": True,
            "lines": [
                {
                    "description": "Festeavgift tomt 14",
                    "quantity": "1",
                    "unit_code": "ANN",
                    "unit_price": "4500.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert draft_resp.status_code == 201, draft_resp.text
    doc_id = draft_resp.json()["id"]

    # Compliance check has zero blocking errors without orgnr
    check_resp = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}/kontroll")
    assert check_resp.status_code == 200
    assert [f for f in check_resp.json() if f["severity"] == "feil"] == []

    # Issue invoice
    issue_resp = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted")
    assert issue_resp.status_code == 201, issue_resp.text
    issued = issue_resp.json()
    assert issued["status"] == "utstedt"
    assert issued["document_number"] is not None
    assert issued["payment_reference"] is not None
    assert issued["seller_orgnr"] is None
    assert issued["has_ehf"] is False
    assert issued["vat_total"] == "0.00"
    assert issued["gross_total"] == "4500.00"

    # PDF downloads cleanly with seller name & address, KID, and ZERO Org.nr / MVA / None / null
    pdf_resp = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}/pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF-1.4")
    stream_text = content_streams(pdf_resp.content).decode("cp1252", errors="ignore")
    assert "Kari Grunneier" in stream_text
    assert "Strandveien 7" in stream_text
    assert issued["payment_reference"] in stream_text
    assert "Org.nr" not in stream_text
    assert "MVA" not in stream_text
    assert "Mva" not in stream_text
    assert "None" not in stream_text
    assert "null" not in stream_text

    # Shareable customer portal link renders cleanly with seller.orgnr = None
    link_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "faktura", "sales_document_id": doc_id},
    )
    assert link_resp.status_code == 201, link_resp.text
    token = link_resp.json()["token"]
    portal_resp = client.get(f"/api/v1/vis-dokument/{token}")
    assert portal_resp.status_code == 200, portal_resp.text
    portal = portal_resp.json()
    assert portal["seller"]["name"] == "Kari Grunneier"
    assert portal["seller"]["orgnr"] is None
    assert portal["seller"]["vat_registered"] is False

    # Overdue reminder (purring) + reminder PDF without Org.nr
    today_iso = date.today().isoformat()
    new_due = (date.today() + timedelta(days=14)).isoformat()
    rem_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{doc_id}/purringer",
        json={
            "kind": "purring",
            "sent_date": today_iso,
            "new_due_date": new_due,
            "fee_amount": "0.00",
            "include_interest": False,
        },
    )
    assert rem_resp.status_code == 201, rem_resp.text
    rem_id = rem_resp.json()["id"]
    rem_pdf = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}/purringer/{rem_id}/pdf")
    assert rem_pdf.status_code == 200
    rem_stream = content_streams(rem_pdf.content).decode("cp1252", errors="ignore")
    assert "Kari Grunneier" in rem_stream
    assert "Org.nr" not in rem_stream
    assert "None" not in rem_stream

    # Payment tracking (full settlement)
    pay_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{doc_id}/innbetalinger",
        json={"paid_on": today_iso, "amount": "4500.00", "payment_method": "bank"},
    )
    assert pay_resp.status_code == 201, pay_resp.text
    assert pay_resp.json()["payment_state"] == "betalt"

    # Credit note works without EHF
    cn_resp = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{doc_id}/kreditnota", json={})
    assert cn_resp.status_code == 201, cn_resp.text
    assert cn_resp.json()["document_type"] == "kreditnota"


def test_private_recurring_and_mass_invoicing_50_ground_leases_bypasses_ehf_gate(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """50 annual ground-lease invoices with 0 % VAT & KID work even when Peppol is configured."""
    # Simulate Peppol configured globally so the mandatory-EHF gate would fire for businesses
    monkeypatch.setattr(ademico, "is_configured", lambda: True)

    session = register(client, "grunnleie50@example.no")
    priv = _create_private_profile(
        client,
        _org_id(session),
        name="Anne Festeier",
        address_line="Gårdsveien 1",
        postal_code="2636",
        city="Øyer",
    )
    cid = priv["id"]
    bank_id = priv["bank_accounts"][0]["id"]
    ocr_on = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{bank_id}",
        json={"ocr_enabled": True},
    )
    assert ocr_on.status_code == 200, ocr_on.text

    # Create customer group and 50 cabin-lease customers
    grp_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper",
        json={"name": "Festetomter 2026", "default_payment_terms_days": 30},
    )
    assert grp_resp.status_code == 201, grp_resp.text
    group_id = grp_resp.json()["id"]

    party_ids: list[int] = []
    for idx in range(1, 51):
        p = _add_customer(
            client,
            cid,
            name=f"Hytteeier {idx:02d}",
            address_line=f"Fjellet {idx}",
            postal_code="2636",
            city="Øyer",
        )
        party_ids.append(p["id"])
    add_m = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper/{group_id}/medlemmer",
        json={"party_ids": party_ids},
    )
    assert add_m.status_code in {200, 201}, add_m.text

    # Mass-invoice all 50 customers in one call (0 % VAT)
    mass_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/kundegrupper/{group_id}/massefakturer",
        json={
            "due_days": 30,
            "delivery_date": f"{THIS_YEAR}-05-01",
            "delivery_place": "Øyer",
            "lines": [
                {
                    "description": "Årlig grunnleie / festeavgift 2026",
                    "quantity": "1",
                    "unit_code": "ANN",
                    "unit_price": "3200.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert mass_resp.status_code == 201, mass_resp.text
    mass_data = mass_resp.json()
    assert mass_data["draft_count"] == 50
    assert mass_data["total_gross"] == "160000.00"

    # Issue the first 3 drafts and verify distinct KIDs and EHF gate bypass
    kids: set[str] = set()
    for draft in mass_data["drafts"][:3]:
        did = draft["document_id"]
        iss = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{did}/utsted")
        assert iss.status_code == 201, iss.text
        body = iss.json()
        assert body["payment_reference"]
        assert body["vat_total"] == "0.00"
        kids.add(body["payment_reference"])
    assert len(kids) == 3

    # Recurring invoice template: complete recurring setup, then VAT > 0 % blocked and 0 % succeeds
    rec_setup = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={"email": "grunneier@example.no", "recurring_default_channel": "epost"},
    )
    assert rec_setup.status_code == 200, rec_setup.text
    bad_rec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": party_ids[0],
            "title": "Feil MVA-mal",
            "interval": "aarlig",
            "next_issue_date": date.today().isoformat(),
            "lines": [
                {
                    "description": "Grunnleie",
                    "quantity": "1",
                    "unit_code": "ANN",
                    "unit_price": "3200.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert bad_rec.status_code in {409, 422}

    good_rec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": party_ids[0],
            "title": "Årlig festeavgift tomt 1",
            "interval": "aarlig",
            "next_issue_date": date.today().isoformat(),
            "lines": [
                {
                    "description": "Årlig festeavgift",
                    "quantity": "1",
                    "unit_code": "ANN",
                    "unit_price": "3200.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert good_rec.status_code == 201, good_rec.text
    gen_resp = write(client, "POST", f"/api/v1/companies/{cid}/faste-fakturaer/generer-forfalte")
    assert gen_resp.status_code == 201, gen_resp.text
    assert len(gen_resp.json()) == 1


# ---------------------------------------------------------------------------
# 4. Clean guards on all orgnr-only features (no 500s, no 0192:None)
# ---------------------------------------------------------------------------


def test_orgnr_only_features_gracefully_blocked_for_private_profile(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ademico, "is_configured", lambda: True)
    session = register(client, "guards@example.no")
    priv = _create_private_profile(client, _org_id(session), name="Per Privat")
    cid = priv["id"]
    cust = _add_customer(client, cid, name="Bedrift Kunde AS", orgnr=ORGNR)

    # Issue one invoice so EHF download & send endpoints can be tested against an issued doc
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": cust["id"],
            "buyer_is_business": True,
            "delivery_date": f"{THIS_YEAR}-03-01",
            "delivery_place": "Oslo",
            "due_date": f"{THIS_YEAR}-03-15",
            "lines": [
                {
                    "description": "Privat leie",
                    "quantity": "1",
                    "unit_code": "EA",
                    "unit_price": "1000.00",
                    "tax_code": "0",
                }
            ],
        },
    ).json()
    iss = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{draft['id']}/utsted")
    assert iss.status_code == 201, iss.text

    # Peppol standing says unavailable, and Peppol/EHF actions return 409 company_orgnr_required
    peppol_st = client.get(f"/api/v1/companies/{cid}/peppol")
    assert peppol_st.status_code == 200
    assert peppol_st.json()["can_send"] is False

    for method, url, body in [
        ("POST", f"/api/v1/companies/{cid}/peppol", {}),
        ("PUT", f"/api/v1/companies/{cid}/peppol/mottak", {"enabled": True}),
        ("GET", f"/api/v1/companies/{cid}/faktura/{draft['id']}/ehf", None),
        ("POST", f"/api/v1/companies/{cid}/faktura/{draft['id']}/send", {}),
        ("POST", f"/api/v1/companies/{cid}/hent", None),
        ("POST", f"/api/v1/companies/{cid}/altinn/systembruker/oppdater", None),
        ("GET", f"/api/v1/companies/{cid}/mva/termin/xml?aar={THIS_YEAR}&termin=1", None),
        ("GET", f"/api/v1/companies/{cid}/aksjonaer/xml?aar={THIS_YEAR}", None),
        ("GET", f"/api/v1/companies/{cid}/aarsregnskap/xml?aar={THIS_YEAR}", None),
        ("GET", f"/api/v1/companies/{cid}/amelding/xml?year={THIS_YEAR}&month=1", None),
    ]:
        if method == "GET":
            resp = client.get(url)
        elif method == "PUT":
            resp = write(client, "PUT", url, json=body)
        else:
            resp = (
                write(client, "POST", url, json=body)
                if body is not None
                else write(client, "POST", url)
            )
        assert resp.status_code == 409, f"{method} {url} -> {resp.status_code} {resp.text}"
        assert resp.json()["code"] == "company_orgnr_required"

    # SAF-T check clearly flags ugyldig_orgnr and points to Excel / ZIP, while Excel succeeds
    saft_chk = client.get(f"/api/v1/companies/{cid}/saft/kontroll?aar={THIS_YEAR}")
    assert saft_chk.status_code == 200, saft_chk.text
    chk_body = saft_chk.json()
    assert chk_body["exportable"] is False
    codes = {f["code"] for f in chk_body["findings"]}
    assert "ugyldig_orgnr" in codes

    saft_xml = client.get(f"/api/v1/companies/{cid}/saft/fil?aar={THIS_YEAR}")
    assert saft_xml.status_code == 422

    xlsx = client.get(f"/api/v1/companies/{cid}/eksport/excel?year={THIS_YEAR}")
    assert xlsx.status_code == 200
    assert xlsx.content[:2] == b"PK"

    komplett = client.get(f"/api/v1/companies/{cid}/eksport/komplett")
    assert komplett.status_code == 200
    with zipfile.ZipFile(io.BytesIO(komplett.content)) as zf:
        names = set(zf.namelist())
        assert "README.txt" in names
        assert f"saft/{THIS_YEAR}/feil.txt" in names


# ---------------------------------------------------------------------------
# 5. Portable regnskap-dump v1.0 ZIP round-trip for private profiles
# ---------------------------------------------------------------------------


def test_private_regnskap_dump_round_trip_and_mismatch_guard(client: TestClient) -> None:
    session = register(client, "dumpprivat@example.no")
    org_id = _org_id(session)
    src = _create_private_profile(client, org_id, name="Kilde Privat")
    dst_priv = _create_private_profile(client, org_id, name="Mål Privat")
    dst_biz = create_company(client, org_id, orgnr=ORGNR, name="Mål Bedrift AS")

    # Issue one invoice in src so there are accounts, parties, invoice PDF, and a voucher
    cust = _add_customer(client, src["id"], name="Leietaker Hansen")
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{src['id']}/faktura",
        json={
            "party_id": cust["id"],
            "buyer_is_business": False,
            "delivery_date": f"{THIS_YEAR}-04-01",
            "delivery_place": "Oslo",
            "due_date": f"{THIS_YEAR}-04-15",
            "lines": [
                {
                    "description": "Grunnleie",
                    "quantity": "1",
                    "unit_code": "ANN",
                    "unit_price": "2500.00",
                    "tax_code": "0",
                }
            ],
        },
    ).json()
    iss_src = write(client, "POST", f"/api/v1/companies/{src['id']}/faktura/{draft['id']}/utsted")
    assert iss_src.status_code == 201, iss_src.text

    # Export portable regnskap-dump ZIP
    dump_resp = client.get(f"/api/v1/companies/{src['id']}/eksport/dump")
    assert dump_resp.status_code == 200, dump_resp.text
    assert "privat" in dump_resp.headers["content-disposition"].lower()
    dump_bytes = dump_resp.content

    with zipfile.ZipFile(io.BytesIO(dump_bytes)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        selskap = json.loads(zf.read("data/selskap.json"))
        assert manifest["format"] == "regnskap-dump"
        assert manifest["company"]["orgnr"] is None
        assert manifest["company"]["org_form"] == PRIVATE_ORG_FORM
        assert selskap["orgnr"] is None
        assert selskap["org_form"] == PRIVATE_ORG_FORM

    # Import into another private-person profile succeeds cleanly and posts vouchers
    imp_priv = write(
        client,
        "POST",
        f"/api/v1/companies/{dst_priv['id']}/saft/innlesing",
        files=[("files", ("myntos-dump-privat.zip", dump_bytes, "application/zip"))],
        data={"format": "myntos_dump", "program": "myntos-dump"},
    )
    assert imp_priv.status_code == 202, imp_priv.text
    job_id = int(imp_priv.json()["id"])
    reviewed = client.get(f"/api/v1/companies/{dst_priv['id']}/saft/innlesing/{job_id}").json()
    assert reviewed["status"] == "ready", reviewed
    assert reviewed["review"]["postable"] is True
    assert reviewed["review"]["vouchers"] >= 1
    post_resp = write(
        client, "POST", f"/api/v1/companies/{dst_priv['id']}/saft/innlesing/{job_id}/foring"
    )
    assert post_resp.status_code == 202, post_resp.text

    # Importing a private dump into a registered business flags orgnr mismatch cleanly
    imp_biz = write(
        client,
        "POST",
        f"/api/v1/companies/{dst_biz['id']}/saft/innlesing",
        files=[("files", ("myntos-dump-privat.zip", dump_bytes, "application/zip"))],
        data={"format": "myntos_dump", "program": "myntos-dump"},
    )
    assert imp_biz.status_code == 202, imp_biz.text
    biz_job_id = int(imp_biz.json()["id"])
    biz_reviewed = client.get(
        f"/api/v1/companies/{dst_biz['id']}/saft/innlesing/{biz_job_id}"
    ).json()
    assert biz_reviewed["status"] == "failed", biz_reviewed
    assert biz_reviewed["error_code"] == "saft_wrong_company"
