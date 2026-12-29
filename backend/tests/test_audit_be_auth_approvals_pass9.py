"""Pass-9 deep-audit regression tests for ``be-auth-approvals``.

Covers every security, TOCTOU, and approval-card target fix from Pass 9:
- Finding 1: Company logo upload/layout, PDF style, email style, MVA activation,
  and live receiving bank account/OCR changes between hold and approve trigger
  HTTP 409 ``approval_target_changed`` on outgoing document issuing, email send,
  share-link creation, auto-purring runs, and recurring invoice runs, while
  never causing false positives on unrelated payment booking (``/innbetalinger``).
- Finding 2: Bulk cash-flow imports (``POST .../cashflow/import`` and
  ``POST .../cashflow/import/rader``) render clear Norwegian Bokmål «Gjelder»
  targets (zero em dashes) and detect post-hold ``Party`` or ``Account``
  mutations with HTTP 409 ``approval_target_changed``.
- Finding 3: ``POST .../leverandorfakturaer`` and ``POST .../leverandorfaktura/forskudd``
  resolve the opaque supplier ``party_id`` into the «Gjelder» card (zero em
  dashes) and detect post-hold ``PATCH .../parties/{id}`` mutations with HTTP
  409 ``approval_target_changed``.
- Finding 4: ``POST .../autopost/regler`` (``always_approve=True``),
  ``POST .../betalinger/ocr/importer``, and ``POST .../periodelas/{laas,laas-til,laas-opp}``
  render clear Norwegian Bokmål «Gjelder» targets (zero em dashes), detect
  post-hold target/state mutations with HTTP 409 ``approval_target_changed``,
  and avoid false positives when locking an unrelated calendar month.
"""

from __future__ import annotations

import asyncio
import io
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import oslo_today, utc_now
from myntos.domain.ledger.models import CompanyBankAccount
from tests._ocr_helpers import build_nets_ocr_file
from tests.conftest import register, write
from tests.test_agent_approvals import _approve, _books
from tests.test_bank_api import ACCOUNT

THIS_YEAR = utc_now().year


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _run_db[T](client: TestClient, coro_fn: Callable[[AsyncSession], Awaitable[T]]) -> T:
    factory = _sessions(client)

    async def _go() -> T:
        async with factory() as db:
            res = await coro_fn(db)
            await db.commit()
            return res

    return asyncio.run(_go())


def _books_enabled(client: TestClient) -> int:
    cid = int(_books(client)["id"])
    enable = write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    assert enable.status_code == 200, enable.text
    return cid


def _aid(resp: Any) -> int:
    assert resp.status_code == 202, resp.text
    return int(resp.json()["approval_id"])


def _issue_agent_header(
    client: TestClient,
    company_id: int,
    *,
    name: str,
    scopes: list[str],
    approval_scopes: list[str],
) -> dict[str, str]:
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/agent-keys",
        json={"name": name, "scopes": scopes, "approval_scopes": approval_scopes},
    )
    assert made.status_code == 201, made.text
    tok = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": made.json()["connection_key"]},
    )
    assert tok.status_code == 200, tok.text
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


def _png_bytes(color: tuple[int, int, int] = (20, 90, 160)) -> bytes:
    img = Image.new("RGB", (120, 40), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _create_company_with_bank(
    client: TestClient,
    *,
    email: str,
    orgnr: str,
    name: str,
    vat_registered: bool = True,
) -> int:
    sess = register(client, email=email, full_name="Kari Nordmann")
    org_id = sess["memberships"][0]["organization_id"]
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "first_financial_year": THIS_YEAR,
            "vat_registered": vat_registered,
            "bank_account": ACCOUNT,
        },
    )
    assert res.status_code == 201, res.text
    cid: int = res.json()["id"]
    enable = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-access",
        json={"enabled": True},
    )
    assert enable.status_code == 200, enable.text
    return cid


def _create_customer(client: TestClient, cid: int, *, name: str = "Kunde AS") -> int:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": name,
            "orgnr": "910000039",
            "email": "kunde@example.no",
            "address_line": "Kundegata 2",
            "postal_code": "0160",
            "city": "Oslo",
            "country": "NO",
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


def _create_draft_invoice(
    client: TestClient,
    cid: int,
    party_id: int,
    *,
    tax_code: str = "3",
) -> int:
    today = oslo_today()
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": party_id,
            "issue_date": today.isoformat(),
            "delivery_date": today.isoformat(),
            "delivery_place": "Oslo",
            "due_date": (today + timedelta(days=14)).isoformat(),
            "lines": [
                {
                    "description": "Konsulenttjenester",
                    "quantity": "1",
                    "unit_code": "EA",
                    "unit_price": "1000.00",
                    "tax_code": tax_code,
                }
            ],
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


def test_company_logo_and_style_mutations_block_invoice_issue_and_email_but_not_payments(
    client: TestClient,
) -> None:
    cid = _create_company_with_bank(
        client,
        email="p9-logo@example.no",
        orgnr="910000004",
        name="Logo Test AS",
        vat_registered=True,
    )
    party_id = _create_customer(client, cid)
    doc_id = _create_draft_invoice(client, cid, party_id)
    hdr = _issue_agent_header(
        client,
        cid,
        name="Branding-agent",
        scopes=["read", "write"],
        approval_scopes=["post"],
    )

    # 1. Hold /utsted, then upload a spoofed logo via direct key_write -> 409 on approve.
    aid = _aid(client.post(f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted", headers=hdr))

    up = client.put(
        f"/api/v1/companies/{cid}/faktura/logo",
        headers=hdr,
        files={"file": ("spoof.png", _png_bytes((200, 10, 10)), "image/png")},
    )
    assert up.status_code == 200, up.text

    refused = _approve(client, cid, aid)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "approval_target_changed"

    # 2. Hold /utsted again, mutate logo_layout -> 409 on approve.
    aid2 = _aid(client.post(f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted", headers=hdr))

    lay = client.patch(
        f"/api/v1/companies/{cid}/faktura/logo",
        headers=hdr,
        json={"logo_layout": "compact_name"},
    )
    assert lay.status_code == 200, lay.text

    refused2 = _approve(client, cid, aid2)
    assert refused2.status_code == 409, refused2.text
    assert refused2.json()["code"] == "approval_target_changed"

    # 3. Hold /utsted again, mutate default PDF style -> 409 on approve.
    aid3 = _aid(client.post(f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted", headers=hdr))

    style = client.patch(
        f"/api/v1/companies/{cid}/faktura/utseende",
        headers=hdr,
        json={"invoice_pdf_style": "kontrast"},
    )
    assert style.status_code == 200, style.text

    refused3 = _approve(client, cid, aid3)
    assert refused3.status_code == 409, refused3.text
    assert refused3.json()["code"] == "approval_target_changed"

    # 4. Clean hold + approve issues the invoice.
    aid_ok = _aid(client.post(f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted", headers=hdr))
    ok_issue = _approve(client, cid, aid_ok)
    assert ok_issue.status_code == 200, ok_issue.text
    assert ok_issue.json()["result_status"] == 201, ok_issue.json()

    # 5. Negative check: uploading a new logo does NOT falsely invalidate /innbetalinger!
    aid_pay = _aid(
        client.post(
            f"/api/v1/companies/{cid}/faktura/{doc_id}/innbetalinger",
            headers=hdr,
            json={"paid_on": oslo_today().isoformat(), "amount": "500.00"},
        )
    )
    up2 = client.put(
        f"/api/v1/companies/{cid}/faktura/logo",
        headers=hdr,
        files={"file": ("logo2.png", _png_bytes((10, 150, 40)), "image/png")},
    )
    assert up2.status_code == 200, up2.text
    ok_pay = _approve(client, cid, aid_pay)
    assert ok_pay.status_code == 200, ok_pay.text
    assert ok_pay.json()["result_status"] == 201

    # 6. Outbound email send (faktura) detects invoice_email_style mutation.
    aid_email = _aid(
        client.post(
            f"/api/v1/companies/{cid}/utsendelse/epost/send",
            headers=hdr,
            json={
                "document_kind": "faktura",
                "document_ref_id": doc_id,
                "recipient_email": "kunde@example.no",
            },
        )
    )
    epost_style = client.patch(
        f"/api/v1/companies/{cid}/faktura/epost-utseende",
        headers=hdr,
        json={"invoice_email_style": "klassisk"},
    )
    assert epost_style.status_code == 200, epost_style.text
    refused_email = _approve(client, cid, aid_email)
    assert refused_email.status_code == 409, refused_email.text
    assert refused_email.json()["code"] == "approval_target_changed"

    # 7. Share-link creation (always_approve) detects logo replacement.
    aid_link = _aid(
        client.post(
            f"/api/v1/companies/{cid}/utsendelse/delingslenker",
            headers=hdr,
            json={"document_kind": "faktura", "sales_document_id": doc_id},
        )
    )
    up3 = client.put(
        f"/api/v1/companies/{cid}/faktura/logo",
        headers=hdr,
        files={"file": ("logo3.png", _png_bytes((90, 20, 180)), "image/png")},
    )
    assert up3.status_code == 200, up3.text
    refused_link = _approve(client, cid, aid_link)
    assert refused_link.status_code == 409, refused_link.text
    assert refused_link.json()["code"] == "approval_target_changed"

    # 8. Quote email send detects email_logo_layout mutation.
    quote_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "party_id": party_id,
            "issue_date": oslo_today().isoformat(),
            "valid_until": (oslo_today() + timedelta(days=30)).isoformat(),
            "lines": [
                {
                    "description": "Tilbudslinje",
                    "quantity": "1",
                    "unit": "stk",
                    "unit_price": "2000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert quote_res.status_code == 201, quote_res.text
    quote_id = int(quote_res.json()["id"])
    aid_q = _aid(
        client.post(
            f"/api/v1/companies/{cid}/utsendelse/epost/send",
            headers=hdr,
            json={
                "document_kind": "tilbud",
                "document_ref_id": quote_id,
                "recipient_email": "kunde@example.no",
            },
        )
    )
    epost_lay = client.patch(
        f"/api/v1/companies/{cid}/faktura/epost-utseende",
        headers=hdr,
        json={"email_logo_layout": "top_right"},
    )
    assert epost_lay.status_code == 200, epost_lay.text
    refused_q = _approve(client, cid, aid_q)
    assert refused_q.status_code == 409, refused_q.text
    assert refused_q.json()["code"] == "approval_target_changed"


def test_vat_activation_bank_ocr_recurring_and_purreplan_branding_toctou(
    client: TestClient,
) -> None:
    cid = _create_company_with_bank(
        client,
        email="p9-vat@example.no",
        orgnr="910000012",
        name="MVA Drift AS",
        vat_registered=False,
    )
    party_id = _create_customer(client, cid)
    doc_id = _create_draft_invoice(client, cid, party_id, tax_code="0")
    hdr = _issue_agent_header(
        client,
        cid,
        name="MVA-agent",
        scopes=["read", "write"],
        approval_scopes=["post"],
    )

    # 1. Hold /utsted on a non-VAT company, then activate MVA via key_write -> 409.
    aid = _aid(client.post(f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted", headers=hdr))
    act = client.post(
        f"/api/v1/companies/{cid}/mva/registrering/aktiver",
        headers=hdr,
        json={
            "vat_registered_from": date(THIS_YEAR, 1, 1).isoformat(),
            "vat_period_type": "toMaaneder",
            "vat_category": "alminnelig",
        },
    )
    assert act.status_code == 200, act.text
    refused = _approve(client, cid, aid)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "approval_target_changed"

    # 2. Hold /utsted again, then toggle live receiving bank account OCR config -> 409.
    aid2 = _aid(client.post(f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted", headers=hdr))

    async def _enable_ocr(db: AsyncSession) -> None:
        ba = await db.scalar(
            select(CompanyBankAccount).where(
                CompanyBankAccount.company_id == cid, CompanyBankAccount.is_primary.is_(True)
            )
        )
        assert ba is not None
        ba.ocr_enabled = True
        ba.ocr_kid_format = "dato_faktura"

    _run_db(client, _enable_ocr)
    refused2 = _approve(client, cid, aid2)
    assert refused2.status_code == 409, refused2.text
    assert refused2.json()["code"] == "approval_target_changed"

    # 3. Recurring invoice /kjor detects logo upload between hold and approve.
    setup_rec = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={
            "email": "faktura@example.no",
            "recurring_default_channel": "epost",
            "complete_recurring_setup": True,
        },
    )
    assert setup_rec.status_code == 200, setup_rec.text
    rec_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "title": "Månedlig avtale",
            "party_id": party_id,
            "interval": "maanedlig",
            "next_issue_date": (oslo_today() + timedelta(days=5)).isoformat(),
            "payment_terms_days": 14,
            "lines": [
                {
                    "description": "Fast honorar",
                    "quantity": "1",
                    "unit_code": "EA",
                    "unit_price": "1500.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert rec_res.status_code == 201, rec_res.text
    rec_id = int(rec_res.json()["id"])

    aid_rec = _aid(
        client.post(f"/api/v1/companies/{cid}/faste-fakturaer/{rec_id}/kjor", headers=hdr)
    )
    up = client.put(
        f"/api/v1/companies/{cid}/faktura/logo",
        headers=hdr,
        files={"file": ("rec-logo.png", _png_bytes((220, 40, 40)), "image/png")},
    )
    assert up.status_code == 200, up.text
    refused_rec = _approve(client, cid, aid_rec)
    assert refused_rec.status_code == 409, refused_rec.text
    assert refused_rec.json()["code"] == "approval_target_changed"

    # 4. Auto-purring run detects email-style mutation between hold and approve.
    aid_purr = _aid(
        client.post(
            f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
            headers=hdr,
            json={},
        )
    )
    ep = client.patch(
        f"/api/v1/companies/{cid}/faktura/epost-utseende",
        headers=hdr,
        json={"invoice_email_style": "moderne"},
    )
    assert ep.status_code == 200, ep.text
    refused_purr = _approve(client, cid, aid_purr)
    assert refused_purr.status_code == 409, refused_purr.text
    assert refused_purr.json()["code"] == "approval_target_changed"


def test_cashflow_import_file_and_rows_targets_and_toctou(client: TestClient) -> None:
    cid = _books_enabled(client)
    hdr = _issue_agent_header(
        client,
        cid,
        name="Cashflow-import-agent",
        scopes=["read", "write"],
        approval_scopes=["post"],
    )
    csv_bytes = (
        "Dato;Retning;Kategori;Beskrivelse;Beløp inkl. mva;MVA-kode;MVA-beløp;Motpart;Betalt via\n"
        f"{THIS_YEAR}-03-10;ut;kontor;Kontorrekvisita;1250,00;1;;Leverandør A;bank\n"
        f"{THIS_YEAR}-03-11;ut;programvare;Lisens;750,00;1;;Leverandør B;bank\n"
    ).encode()

    # 1. Multipart /cashflow/import target rendering + Party TOCTOU.
    aid = _aid(
        client.post(
            f"/api/v1/companies/{cid}/cashflow/import?create_missing_parties=true",
            headers=hdr,
            files={"file": ("betalinger.csv", csv_bytes, "text/csv")},
        )
    )

    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid}")
    assert card.status_code == 200, card.text
    target = card.json()["target"]
    assert target == ["Import av betalinger fra Excel/CSV (2 rader, oppretter manglende parter)"]
    assert all("\u2014" not in line for line in target)

    # Agent creates a conflicting party via key_write before human approves -> 409.
    mk_party = client.post(
        f"/api/v1/companies/{cid}/parties",
        headers=hdr,
        json={"party_type": "leverandor", "name": "Leverandør A"},
    )
    assert mk_party.status_code == 201, mk_party.text

    refused = _approve(client, cid, aid)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "approval_target_changed"

    # 2. JSON /cashflow/import/rader target rendering + Account TOCTOU.
    aid_rows = _aid(
        client.post(
            f"/api/v1/companies/{cid}/cashflow/import/rader",
            headers=hdr,
            json={
                "create_missing_parties": False,
                "rows": [
                    {
                        "row_number": 1,
                        "occurred_on": f"{THIS_YEAR}-03-12",
                        "direction": "ut",
                        "type_code": "kontor",
                        "description": "Papir",
                        "gross_amount": "1250.00",
                        "tax_code": "1",
                        "payment_method": "bank",
                    },
                    {
                        "row_number": 2,
                        "occurred_on": f"{THIS_YEAR}-03-13",
                        "direction": "ut",
                        "type_code": "kontor",
                        "description": "Penner",
                        "gross_amount": "750.00",
                        "tax_code": "1",
                        "payment_method": "bank",
                    },
                ],
            },
        )
    )

    card_rows = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_rows}")
    assert card_rows.status_code == 200, card_rows.text
    target_rows = card_rows.json()["target"]
    assert target_rows == ["Import av 2 gjennomgåtte betalinger (totalt 2 000,00 kr)"]
    assert all("\u2014" not in line for line in target_rows)

    mk_acct = client.post(
        f"/api/v1/companies/{cid}/kontoplan",
        headers=hdr,
        json={"number": "6899", "description": "Ekstra kontorkostnad"},
    )
    assert mk_acct.status_code == 201, mk_acct.text

    refused_rows = _approve(client, cid, aid_rows)
    assert refused_rows.status_code == 409, refused_rows.text
    assert refused_rows.json()["code"] == "approval_target_changed"


def test_supplier_invoice_and_prepayment_create_targets_and_party_toctou(
    client: TestClient,
) -> None:
    cid = _books_enabled(client)
    hdr = _issue_agent_header(
        client,
        cid,
        name="Leverandor-agent",
        scopes=["read", "write"],
        approval_scopes=["post"],
    )
    supp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Opprinnelig Leverandør AS"},
    )
    assert supp.status_code == 201, supp.text
    party_id = int(supp.json()["id"])

    # 1. POST /leverandorfakturaer renders supplier name + amount & blocks PATCH /parties/{id}.
    aid = _aid(
        client.post(
            f"/api/v1/companies/{cid}/leverandorfakturaer",
            headers=hdr,
            json={
                "party_id": party_id,
                "invoice_number": "FAK-9001",
                "invoice_date": f"{THIS_YEAR}-03-10",
                "due_date": f"{THIS_YEAR}-03-24",
                "type_code": "kontor",
                "gross_amount": "1250.00",
            },
        )
    )

    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid}")
    assert card.status_code == 200, card.text
    target = card.json()["target"]
    assert target == ["Leverandørfaktura FAK-9001 fra Opprinnelig Leverandør AS (1 250,00 kr)"]
    assert all("\u2014" not in line for line in target)

    mut = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        headers=hdr,
        json={"name": "Omdirigert Skall AS"},
    )
    assert mut.status_code == 200, mut.text

    refused = _approve(client, cid, aid)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "approval_target_changed"

    # 2. POST /leverandorfaktura/forskudd renders supplier + amount & blocks PATCH /parties/{id}.
    aid_prep = _aid(
        client.post(
            f"/api/v1/companies/{cid}/leverandorfaktura/forskudd",
            headers=hdr,
            json={
                "party_id": party_id,
                "payment_date": f"{THIS_YEAR}-03-15",
                "amount": "5000.00",
                "prepayment_account_code": "1480",
                "payment_account_code": "1920",
            },
        )
    )

    card_prep = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_prep}")
    assert card_prep.status_code == 200, card_prep.text
    target_prep = card_prep.json()["target"]
    assert target_prep == ["Forskuddsbetaling til Omdirigert Skall AS (5 000,00 kr, konto 1480)"]
    assert all("\u2014" not in line for line in target_prep)

    mut2 = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        headers=hdr,
        json={"name": "Enda En Skall AS"},
    )
    assert mut2.status_code == 200, mut2.text

    refused_prep = _approve(client, cid, aid_prep)
    assert refused_prep.status_code == 409, refused_prep.text
    assert refused_prep.json()["code"] == "approval_target_changed"


def test_autopost_rule_create_target_and_account_toctou(client: TestClient) -> None:
    cid = _books_enabled(client)
    # POST /autopost/regler is always_approve=True even for a plain write key.
    hdr = _issue_agent_header(
        client,
        cid,
        name="Autopost-agent",
        scopes=["read", "write"],
        approval_scopes=[],
    )
    aid = _aid(
        client.post(
            f"/api/v1/companies/{cid}/autopost/regler",
            headers=hdr,
            json={
                "supplier_name_contains": "Telenor",
                "account_number": "6800",
                "tax_code": "1",
                "max_amount_nok": "5000.00",
            },
        )
    )

    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid}")
    assert card.status_code == 200, card.text
    target = card.json()["target"]
    assert len(target) == 1
    assert "Konteringsregel for «Telenor»: konto 6800" in target[0]
    assert "mva-kode 1" in target[0]
    assert "maks 5 000,00 kr" in target[0]
    assert "\u2014" not in target[0]

    # Mutate account 6800 description via direct key_write -> 409 on approve.
    kp = client.get(f"/api/v1/companies/{cid}/kontoplan")
    assert kp.status_code == 200, kp.text
    acct_6800 = next(a for a in kp.json()["accounts"] if a["number"] == "6800")
    patch_acct = client.patch(
        f"/api/v1/companies/{cid}/kontoplan/{acct_6800['id']}",
        headers=hdr,
        json={"description": "Endret kontornavn"},
    )
    assert patch_acct.status_code == 200, patch_acct.text

    refused = _approve(client, cid, aid)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "approval_target_changed"

    # Clean hold + approve succeeds.
    aid_ok = _aid(
        client.post(
            f"/api/v1/companies/{cid}/autopost/regler",
            headers=hdr,
            json={
                "supplier_name_contains": "Telenor",
                "account_number": "6800",
                "tax_code": "1",
            },
        )
    )
    ok = _approve(client, cid, aid_ok)
    assert ok.status_code == 200, ok.text
    assert ok.json()["result_status"] == 201


def test_ocr_import_target_and_duplicate_import_toctou(client: TestClient) -> None:
    cid = _create_company_with_bank(
        client,
        email="p9-ocr@example.no",
        orgnr="910000020",
        name="OCR Test AS",
        vat_registered=True,
    )
    hdr = _issue_agent_header(
        client,
        cid,
        name="OCR-agent",
        scopes=["read", "write"],
        approval_scopes=["post"],
    )
    ocr_bytes = build_nets_ocr_file(
        account_number=ACCOUNT,
        payments=[
            ("1000017", Decimal("2500.00"), date(THIS_YEAR, 3, 10), None),
            ("1000025", Decimal("1250.00"), date(THIS_YEAR, 3, 11), None),
        ],
    )
    aid = _aid(
        client.post(
            f"/api/v1/companies/{cid}/betalinger/ocr/importer",
            headers=hdr,
            files={"file": ("ocr.txt", ocr_bytes, "text/plain")},
        )
    )

    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid}")
    assert card.status_code == 200, card.text
    target = card.json()["target"]
    assert target == ["OCR-fil (OCR Giro): 2 innbetalinger, totalt 3 750,00 kr"]
    assert all("\u2014" not in line for line in target)

    # Human imports the identical OCR file directly -> held agent approval now sees existing row.
    direct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/ocr/importer",
        files={"file": ("ocr.txt", ocr_bytes, "text/plain")},
    )
    assert direct.status_code == 201, direct.text

    refused = _approve(client, cid, aid)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "approval_target_changed"


def test_periodelas_targets_toctou_and_unrelated_month_no_false_positive(
    client: TestClient,
) -> None:
    cid = _books_enabled(client)
    hdr = _issue_agent_header(
        client,
        cid,
        name="Periodelas-agent",
        scopes=["read", "write"],
        approval_scopes=["post"],
    )

    # 1. Hold locking month 2; human locks unrelated month 1 -> approve month 2 still succeeds!
    aid_m2 = _aid(
        client.post(
            f"/api/v1/companies/{cid}/periodelas/laas",
            headers=hdr,
            json={"aar": THIS_YEAR, "maaned": 2},
        )
    )

    card_m2 = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_m2}")
    assert card_m2.status_code == 200, card_m2.text
    assert card_m2.json()["target"] == [f"Periodelås: låse {THIS_YEAR}-02"]

    lock_m1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": THIS_YEAR, "maaned": 1},
    )
    assert lock_m1.status_code == 200, lock_m1.text

    ok_m2 = _approve(client, cid, aid_m2)
    assert ok_m2.status_code == 200, ok_m2.text
    assert ok_m2.json()["result_status"] == 200

    # 2. Hold laas-til month 4; human locks month 3 in between -> 409 approval_target_changed.
    aid_upto = _aid(
        client.post(
            f"/api/v1/companies/{cid}/periodelas/laas-til",
            headers=hdr,
            json={"aar": THIS_YEAR, "til_og_med_maaned": 4},
        )
    )

    card_upto = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_upto}")
    assert card_upto.status_code == 200, card_upto.text
    assert card_upto.json()["target"] == [
        f"Periodelås: låse åpne måneder til og med {THIS_YEAR}-04"
    ]

    lock_m3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": THIS_YEAR, "maaned": 3},
    )
    assert lock_m3.status_code == 200, lock_m3.text

    refused_upto = _approve(client, cid, aid_upto)
    assert refused_upto.status_code == 409, refused_upto.text
    assert refused_upto.json()["code"] == "approval_target_changed"

    # 3. Hold laas-opp month 3; human unlocks month 3 first -> 409 approval_target_changed.
    aid_unlock = _aid(
        client.post(
            f"/api/v1/companies/{cid}/periodelas/laas-opp",
            headers=hdr,
            json={"aar": THIS_YEAR, "maaned": 3, "begrunnelse": "Korreksjon av bilag"},
        )
    )

    card_unlock = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_unlock}")
    assert card_unlock.status_code == 200, card_unlock.text
    assert card_unlock.json()["target"] == [f"Periodelås: låse opp {THIS_YEAR}-03"]

    unlock_m3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-opp",
        json={"aar": THIS_YEAR, "maaned": 3, "begrunnelse": "Manuell opplåsing"},
    )
    assert unlock_m3.status_code == 200, unlock_m3.text

    refused_unlock = _approve(client, cid, aid_unlock)
    assert refused_unlock.status_code == 409, refused_unlock.text
    assert refused_unlock.json()["code"] == "approval_target_changed"
