"""Tests for audit-trailed soft-removal of bilag attachments (bokføringsloven § 13).

Verifies:
- ``POST /api/v1/companies/{company_id}/dokument/{attachment_id}/fjern`` marks
  an attachment removed while keeping the DB row and stored bytes untouched and
  downloadable for five-year audit verification.
- Active voucher listings (``/bilag``, ``/bilag/{id}``, ``/cashflow``,
  ``/manuelt-bilag``, ``/leverandorfakturaer``) exclude removed attachments and
  surface them in ``removed_documents`` / ``removed_attachments``.
- ``GET /bilag?med_dokument=true`` and ``POST /dokument/duplikatsjekk`` ignore
  removed attachments so re-attaching the file onto the right voucher produces
  no false duplicate warning.
- Double-removal returns 409 ``attachment_already_removed`` (localized in EN too).
- Skattemelding attachment linking rejects removed ``bilag_attachment_id`` with 404.
- Permissions (Leser 403), company isolation (stranger/sibling 404), and agent
  key approval flow (202 with ``target`` naming the file and voucher number).
- Repatriation ZIP export keeps removed files under ``bilag/fjernet/`` while
  the migration dump export omits them from active voucher attachments.
- GDPR account erasure keeps a tombstone for a user who only marked an
  attachment removed (``removed_by_user_id``).
"""

from __future__ import annotations

import hashlib
import zipfile
from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.bilag.models import Attachment
from myntos.domain.identity import erasure
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company
from myntos.saft import dump_export, repatriation
from tests.conftest import PASSWORD, agent_header, join_company, register, write
from tests.test_cashflow_api import (
    ORGNR,
    OTHER_ORGNR,
    PDF_BYTES,
    create_company,
    record,
    signed_in_company,
    upload,
)

THIS_YEAR = utc_now().year
OTHER_PDF = b"%PDF-1.7\n1 0 obj\n<< /Title (Riktig) >>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def test_remove_attachment_preserves_bytes_and_updates_active_and_audit_views(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    entry = record(client, cid, type_code="varekjop", gross_amount="250.00").json()
    att = upload(client, cid, entry["id"], PDF_BYTES, "feil-fil.pdf").json()

    removed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dokument/{att['id']}/fjern",
        json={"reason": "Lastet opp feil PDF"},
    )
    assert removed.status_code == 200, removed.text
    body = removed.json()
    assert body["id"] == att["id"]
    assert body["filename"] == "feil-fil.pdf"
    assert body["sha256"] == att["sha256"]
    assert body["removed_at"] is not None
    assert body["removed_by_name"] == "Kari Nordmann"
    assert body["removed_reason"] == "Lastet opp feil PDF"

    # Original bytes stay intact and downloadable for § 13 audit verification.
    dl = client.get(f"/api/v1/companies/{cid}/dokument/{att['id']}")
    assert dl.status_code == 200
    assert dl.content == PDF_BYTES

    # /cashflow hides it from active attachments and exposes it in removed_attachments.
    [cf_entry] = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    assert cf_entry["attachments"] == []
    assert len(cf_entry["removed_attachments"]) == 1
    assert cf_entry["removed_attachments"][0]["id"] == att["id"]
    assert cf_entry["removed_attachments"][0]["removed_reason"] == "Lastet opp feil PDF"

    # /bilag and /bilag/{id} do the same, and med_dokument=true excludes the voucher.
    voucher = client.get(f"/api/v1/companies/{cid}/bilag/{entry['id']}").json()
    assert voucher["documents"] == []
    assert [d["id"] for d in voucher["removed_documents"]] == [att["id"]]
    assert voucher["removed_documents"][0]["removed_by_name"] == "Kari Nordmann"

    with_docs = client.get(
        f"/api/v1/companies/{cid}/bilag", params={"aar": THIS_YEAR, "med_dokument": True}
    ).json()
    assert with_docs["total_count"] == 0

    # Duplicate check ignores removed attachments so uploading the same PDF to
    # the right voucher produces no false warning.
    digest = hashlib.sha256(PDF_BYTES).hexdigest()
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dokument/duplikatsjekk",
        json={"sha256": [digest]},
    )
    assert dup.status_code == 200
    assert dup.json()["matches"] == []

    # Re-attaching the right file makes the voucher count as documented again.
    right = upload(client, cid, entry["id"], OTHER_PDF, "riktig-kvittering.pdf").json()
    with_docs_after = client.get(
        f"/api/v1/companies/{cid}/bilag", params={"aar": THIS_YEAR, "med_dokument": True}
    ).json()
    assert with_docs_after["total_count"] == 1
    assert [d["id"] for d in with_docs_after["vouchers"][0]["documents"]] == [right["id"]]
    assert [d["id"] for d in with_docs_after["vouchers"][0]["removed_documents"]] == [att["id"]]


def test_remove_attachment_empty_body_and_double_remove_refusal_in_nb_and_en(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    entry = record(client, cid, type_code="varekjop", gross_amount="100.00").json()
    att = upload(client, cid, entry["id"], PDF_BYTES, "bilag.pdf").json()

    first = write(client, "POST", f"/api/v1/companies/{cid}/dokument/{att['id']}/fjern")
    assert first.status_code == 200, first.text
    assert first.json()["removed_reason"] is None

    second_nb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dokument/{att['id']}/fjern",
        headers={"Accept-Language": "nb"},
    )
    assert second_nb.status_code == 409
    assert second_nb.json()["code"] == "attachment_already_removed"
    assert "allerede fjernet" in second_nb.json()["detail"]

    second_en = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dokument/{att['id']}/fjern",
        headers={"Accept-Language": "en"},
    )
    assert second_en.status_code == 409
    assert second_en.json()["code"] == "attachment_already_removed"
    assert "already been removed" in second_en.json()["detail"]


def test_removed_attachment_reflected_on_manual_voucher_and_supplier_invoice(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]

    # Supplier (used on both manual voucher and supplier invoice)
    supplier_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"name": "Leverandør AS", "party_type": "leverandor"},
    )
    assert supplier_res.status_code == 201, supplier_res.text
    supplier = supplier_res.json()

    # Manual voucher
    manual_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": date(THIS_YEAR, 4, 10).isoformat(),
            "description": "Periodisering kontor",
            "explanation": "Påløpt kostnad for kontorrekvisita i april etter leverandørens tilbud.",
            "lines": [
                {"account_number": "6800", "debit": "500.00", "credit": "0.00"},
                {
                    "account_number": "2400",
                    "debit": "0.00",
                    "credit": "500.00",
                    "party_id": supplier["id"],
                },
            ],
        },
    )
    assert manual_res.status_code == 201, manual_res.text
    manual = manual_res.json()
    m_att = upload(client, cid, manual["id"], PDF_BYTES, "feil-manuelt.pdf").json()
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/dokument/{m_att['id']}/fjern").status_code
        == 200
    )
    listed_manual = client.get(
        f"/api/v1/companies/{cid}/manuelt-bilag", params={"aar": THIS_YEAR}
    ).json()
    assert listed_manual["entries"][0]["attachments"] == []
    assert [a["id"] for a in listed_manual["entries"][0]["removed_attachments"]] == [m_att["id"]]

    # Supplier invoice
    inv_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "LF-100",
            "invoice_date": date(THIS_YEAR, 4, 10).isoformat(),
            "due_date": date(THIS_YEAR, 4, 24).isoformat(),
            "type_code": "varekjop",
            "gross_amount": "1250.00",
        },
    )
    assert inv_res.status_code == 201, inv_res.text
    inv = inv_res.json()
    s_att_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{inv['id']}/dokument",
        files={"file": ("feil-lf.pdf", PDF_BYTES, "application/pdf")},
    )
    assert s_att_res.status_code == 201, s_att_res.text
    s_att = s_att_res.json()
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/dokument/{s_att['id']}/fjern").status_code
        == 200
    )
    fetched_inv = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{inv['id']}").json()
    assert fetched_inv["attachments"] == []
    assert [a["id"] for a in fetched_inv["removed_attachments"]] == [s_att["id"]]


def test_removed_attachment_cannot_be_linked_to_skattemelding(client: TestClient) -> None:
    from myntos.skattemelding import service as skattemelding_service
    from tests.test_faktura_api import make_company

    supported_year = max(skattemelding_service.supported_years())
    session = register(client)
    company = make_company(
        client,
        session["memberships"][0]["organization_id"],
        first_financial_year=supported_year,
    )
    cid = company["id"]
    entry = record(
        client,
        cid,
        type_code="varekjop",
        gross_amount="100.00",
        occurred_on=f"{supported_year}-03-14",
    ).json()
    att = upload(client, cid, entry["id"], PDF_BYTES, "feil.pdf").json()
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/dokument/{att['id']}/fjern").status_code
        == 200
    )

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/{supported_year}/vedlegg",
        data={"bilag_attachment_id": str(att["id"])},
    )
    assert res.status_code == 404
    assert res.json()["code"] == "attachment_not_found"


def test_remove_attachment_enforces_role_and_company_isolation(client: TestClient) -> None:
    owner = register(client, "eier@example.no", full_name="Eier Person")
    cid = create_company(client, owner["memberships"][0]["organization_id"], orgnr=ORGNR)["id"]
    entry = record(client, cid, type_code="varekjop", gross_amount="100.00").json()
    att = upload(client, cid, entry["id"], PDF_BYTES, "hemmelig.pdf").json()

    # Viewer (Leser) in same company gets 403 permission_denied.
    join_company(client, cid, email="leser@example.no", full_name="Leser Person", role="viewer")
    viewer_try = write(client, "POST", f"/api/v1/companies/{cid}/dokument/{att['id']}/fjern")
    assert viewer_try.status_code == 403
    assert viewer_try.json()["code"] == "permission_denied"

    # Stranger with their own company gets 404 on both URLs.
    write(client, "POST", "/api/v1/auth/logout")
    stranger = register(client, "fremmed@example.no", full_name="Fremmed Person")
    other_cid = create_company(
        client, stranger["memberships"][0]["organization_id"], orgnr=OTHER_ORGNR
    )["id"]
    assert (
        write(
            client, "POST", f"/api/v1/companies/{other_cid}/dokument/{att['id']}/fjern"
        ).status_code
        == 404
    )
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/dokument/{att['id']}/fjern").status_code
        == 404
    )


def test_agent_key_remove_attachment_requires_post_and_supports_approval_target(
    client: TestClient,
) -> None:
    company = signed_in_company(client)
    cid = company["id"]
    entry = record(client, cid, type_code="varekjop", gross_amount="300.00").json()
    att = upload(client, cid, entry["id"], PDF_BYTES, "feil-kvittering.pdf").json()

    # Write-only key cannot remove (needs post scope).
    write_only_headers = agent_header(client, cid, scopes=("read", "write"))
    refused = client.post(
        f"/api/v1/companies/{cid}/dokument/{att['id']}/fjern",
        json={"reason": "Feil"},
        headers=write_only_headers,
    )
    assert refused.status_code == 403
    assert refused.json()["code"] == "missing_scope"

    # Key that asks to post holds 202 approval_pending with target naming filename & voucher.
    asking_headers = agent_header(client, cid, scopes=("read",), approval_scopes=("write", "post"))
    held = client.post(
        f"/api/v1/companies/{cid}/dokument/{att['id']}/fjern",
        json={"reason": "Feil PDF"},
        headers=asking_headers,
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]
    detail = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}").json()
    assert any(
        "feil-kvittering.pdf" in line and entry["voucher_no"] in line for line in detail["target"]
    )

    # Approving executes the removal.
    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": []},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "done"

    # Direct post-scope key still works cleanly (here 409 because approval already removed it).
    direct = agent_header(client, cid)
    again = client.post(f"/api/v1/companies/{cid}/dokument/{att['id']}/fjern", headers=direct)
    assert again.status_code == 409
    assert again.json()["code"] == "attachment_already_removed"


def test_repatriation_preserves_removed_file_and_erasure_keeps_remover_tombstone(
    client: TestClient,
) -> None:
    owner = register(client, "eier-exp@example.no", full_name="Eier Eksport")
    cid = create_company(client, owner["memberships"][0]["organization_id"], orgnr=ORGNR)["id"]
    entry = record(client, cid, type_code="varekjop", gross_amount="400.00").json()
    wrong = upload(client, cid, entry["id"], PDF_BYTES, "feil-export.pdf").json()
    right = upload(client, cid, entry["id"], OTHER_PDF, "riktig-export.pdf").json()

    # Member removes the wrong attachment (has not authored any voucher or upload).
    member = join_company(
        client, cid, email="kollega@example.no", full_name="Kollega Fjerner", role="member"
    )
    member_id = int(member["user"]["id"])
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dokument/{wrong['id']}/fjern",
        json={"reason": "Feil fil"},
    )
    assert res.status_code == 200, res.text

    # Member deletes their account -> must be kept as a tombstone because
    # removed_by_user_id names them.
    erase_res = write(
        client,
        "POST",
        "/api/v1/account/erasure",
        json={"password": PASSWORD},
    )
    assert erase_res.status_code == 204, erase_res.text

    # Re-login as owner and verify exports + tombstone preservation.
    write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "eier-exp@example.no", "password": PASSWORD},
    )
    voucher = client.get(f"/api/v1/companies/{cid}/bilag/{entry['id']}").json()
    assert [d["id"] for d in voucher["documents"]] == [right["id"]]
    assert [d["id"] for d in voucher["removed_documents"]] == [wrong["id"]]
    assert voucher["removed_documents"][0]["removed_by_name"] == "Kollega Fjerner"

    # Verify DB-level tombstone + repatriation & dump_export behavior.
    import asyncio

    from fastapi import FastAPI

    from myntos.api.deps import get_document_storage
    from myntos.db.session import get_session

    assert isinstance(client.app, FastAPI)
    app = client.app

    async def _check_exports_and_tombstone() -> None:
        db_gen = app.dependency_overrides[get_session]()
        db: AsyncSession = await anext(db_gen)
        storage = app.dependency_overrides[get_document_storage]()
        try:
            assert await erasure.is_named_by_records(db, member_id) is True
            company_row = await db.scalar(select(Company).where(Company.id == cid))
            owner_row = await db.scalar(select(User).where(User.id == int(owner["user"]["id"])))
            assert company_row is not None and owner_row is not None
            att_row = await db.scalar(select(Attachment).where(Attachment.id == wrong["id"]))
            assert att_row is not None and att_row.removed_by_user_id == member_id

            rep = await repatriation.build_complete_export(
                db, storage, company=company_row, exported_by=owner_row
            )
            try:
                with zipfile.ZipFile(rep.spool) as zf:
                    names = zf.namelist()
            finally:
                rep.spool.close()
            assert any(
                n.startswith(f"bilag/fjernet/{THIS_YEAR}/") and "feil-export.pdf" in n
                for n in names
            )
            assert any(
                n.startswith(f"bilag/{THIS_YEAR}/") and "riktig-export.pdf" in n for n in names
            )

            dump = await dump_export.build_regnskap_dump(db, storage, company=company_row)
            try:
                with zipfile.ZipFile(dump.spool) as zf:
                    dump_names = zf.namelist()
            finally:
                dump.spool.close()
            assert not any("feil-export.pdf" in n for n in dump_names)
            assert any("riktig-export.pdf" in n for n in dump_names)
        finally:
            await db_gen.aclose()

    asyncio.run(_check_exports_and_tombstone())
