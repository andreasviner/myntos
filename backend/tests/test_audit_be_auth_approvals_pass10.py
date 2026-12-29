"""Pass-10 deep-audit regression tests for ``be-auth-approvals``.

Covers every security, TOCTOU, and approval-card target fix from Pass 10:
- Finding 1: ``PATCH .../autopost/regler/{rule_id}`` (``always_approve=True``)
  renders patched account and dimension targets on ``/godkjenning/`` (zero em
  dashes) and detects post-hold ``Account``, ``DimensionValue``, and
  ``AutopostSettings`` mutations with HTTP 409 ``approval_target_changed`` while
  avoiding false positives on unrelated accounts; ``DELETE`` also tracks
  ``dimension_value_id`` drift on the rule.
- Finding 2: Core immutable voucher booking routes (``POST/PUT /cashflow``,
  ``POST /cashflow/sammensatt``, ``POST /manuelt-bilag``,
  ``POST /manuelt-bilag/batch``, ``POST /bank/linjer/{id}/bilag-med-vedlegg``,
  and ``POST /mottak/epost/{id}/bokfor``) resolve opaque ``party_id``,
  ``project_id``, ``dimension_value_ids``, and ``account_number`` references
  into Norwegian Bokmål «Gjelder» targets, block post-hold master-data or VAT
  mutations with HTTP 409 ``approval_target_changed``, avoid false positives on
  unrelated entities, and preserve Mottatt e-mail target redaction for
  unapproved agent keys.
- Finding 3: The remaining 9 standalone ``key_post`` body routes
  (``/mva/spesifikasjoner``, ``/mva/terminflytting``, ``/mva/omsetning-kode6``,
  ``/utvidet/mva/forholdsmessig/bokfor``, ``/utvidet/fiskeri/oppgjor/bokfor``,
  ``/verdipapirer/overforing``, ``/oppgjor/betaling/bokfor``,
  ``/oppgjor/dagsoppgjor``, and ``/avstemming/forskuddsskatt``) render clear
  Norwegian Bokmål «Gjelder» targets (zero em dashes) and detect post-hold
  target, account, or duplicate-settlement mutations with HTTP 409
  ``approval_target_changed``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from tests.conftest import write
from tests.test_agent_approvals import PDF_BYTES, _approve, _books
from tests.test_bank_api import ACCOUNT

THIS_YEAR = utc_now().year


def _camt_xml(account: str, *, tx_date: str, amount: str, counterparty: str, rem: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt>'
        "<GrpHdr><MsgId>P10-MSG-1</MsgId>"
        f"<CreDtTm>{THIS_YEAR}-04-01T06:00:00+02:00</CreDtTm></GrpHdr>"
        "<Stmt><Id>P10-STMT-1</Id>"
        f"<CreDtTm>{THIS_YEAR}-04-01T06:00:00+02:00</CreDtTm>"
        f"<FrToDt><FrDtTm>{THIS_YEAR}-03-01T00:00:00+01:00</FrDtTm>"
        f"<ToDtTm>{THIS_YEAR}-03-31T23:59:59+02:00</ToDtTm></FrToDt>"
        f"<Acct><Id><Othr><Id>{account}</Id></Othr></Id><Ccy>NOK</Ccy></Acct>"
        "<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp>"
        '<Amt Ccy="NOK">5000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd>'
        f"<Dt><Dt>{THIS_YEAR}-03-01</Dt></Dt></Bal>"
        "<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp>"
        '<Amt Ccy="NOK">3750.00</Amt><CdtDbtInd>CRDT</CdtDbtInd>'
        f"<Dt><Dt>{THIS_YEAR}-03-31</Dt></Dt></Bal>"
        f'<Ntry><NtryRef>1</NtryRef><Amt Ccy="NOK">{amount}</Amt><CdtDbtInd>DBIT</CdtDbtInd>'
        f"<Sts>BOOK</Sts><BookgDt><Dt>{tx_date}</Dt></BookgDt>"
        f"<ValDt><Dt>{tx_date}</Dt></ValDt><AcctSvcrRef>P10-REF-1</AcctSvcrRef>"
        f"<NtryDtls><TxDtls><RltdPties><Cdtr><Nm>{counterparty}</Nm></Cdtr></RltdPties>"
        f"<RmtInf><Ustrd>{rem}</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>"
        "</Stmt></BkToCstmrStmt></Document>"
    ).encode()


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


def _account_id(client: TestClient, cid: int, number: str) -> int:
    kp = client.get(f"/api/v1/companies/{cid}/kontoplan")
    assert kp.status_code == 200, kp.text
    return int(next(a["id"] for a in kp.json()["accounts"] if a["number"] == number))


def _create_dimension_value(
    client: TestClient, cid: int, *, dim_name: str = "Avdeling", val_desc: str = "Oslo"
) -> int:
    dim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVD", "description": dim_name},
    )
    assert dim.status_code == 201, dim.text
    dim_id = int(next(d["id"] for d in dim.json() if d["code"] == "AVD"))
    val = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "OSL", "description": val_desc},
    )
    assert val.status_code == 201, val.text
    dim_after = next(d for d in val.json() if d["id"] == dim_id)
    return int(next(v["id"] for v in dim_after["values"] if v["value"] == "OSL"))


def _assert_no_em_dash(lines: list[str]) -> None:
    assert lines, "expected non-empty target list"
    assert all("\u2014" not in line for line in lines), lines


# --- Finding 1: PATCH /autopost/regler/{rule_id} ------------------------------


def test_autopost_rule_patch_target_toctou_and_unrelated_account_ok(client: TestClient) -> None:
    cid = _books_enabled(client)
    dim_val_id = _create_dimension_value(client, cid, val_desc="Drift Vest")
    rule_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/regler",
        json={
            "supplier_name_contains": "Telenor",
            "account_number": "6800",
            "tax_code": "1",
        },
    )
    assert rule_res.status_code == 201, rule_res.text
    rule_id = int(rule_res.json()["id"])

    hdr = _issue_agent_header(
        client, cid, name="Autopost-patch-agent", scopes=["read", "write"], approval_scopes=[]
    )

    # 1. Hold PATCH changing account_number + dimension_value_id; verify card + Account TOCTOU.
    aid1 = _aid(
        client.patch(
            f"/api/v1/companies/{cid}/autopost/regler/{rule_id}",
            headers=hdr,
            json={"account_number": "6810", "dimension_value_id": dim_val_id},
        )
    )
    card1 = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid1}").json()
    _assert_no_em_dash(card1["target"])
    assert any("Oppdatert kontering: konto 6810" in ln for ln in card1["target"]), card1["target"]
    assert any("dimensjon «Drift Vest»" in ln for ln in card1["target"]), card1["target"]

    acct_6810 = _account_id(client, cid, "6810")
    mut_acct = client.patch(
        f"/api/v1/companies/{cid}/kontoplan/{acct_6810}",
        headers=hdr,
        json={"description": "Endret 6810"},
    )
    assert mut_acct.status_code == 200, mut_acct.text
    refused1 = _approve(client, cid, aid1)
    assert refused1.status_code == 409, refused1.text
    assert refused1.json()["code"] == "approval_target_changed"

    # 2. Re-hold PATCH; mutate DimensionValue via direct key_write -> 409.
    aid2 = _aid(
        client.patch(
            f"/api/v1/companies/{cid}/autopost/regler/{rule_id}",
            headers=hdr,
            json={"account_number": "6810", "dimension_value_id": dim_val_id},
        )
    )
    mut_dim = client.patch(
        f"/api/v1/companies/{cid}/dimensjonsverdier/{dim_val_id}",
        headers=hdr,
        json={"description": "Omdøpt Avdeling"},
    )
    assert mut_dim.status_code == 200, mut_dim.text
    refused2 = _approve(client, cid, aid2)
    assert refused2.status_code == 409, refused2.text
    assert refused2.json()["code"] == "approval_target_changed"

    # 3. Re-hold PATCH; human updates AutopostSettings -> 409.
    aid3 = _aid(
        client.patch(
            f"/api/v1/companies/{cid}/autopost/regler/{rule_id}",
            headers=hdr,
            json={"account_number": "6810", "dimension_value_id": dim_val_id},
        )
    )
    mut_cfg = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/autopost/innstillinger",
        json={"enabled": True, "max_auto_amount_nok": "99999.00"},
    )
    assert mut_cfg.status_code == 200, mut_cfg.text
    refused3 = _approve(client, cid, aid3)
    assert refused3.status_code == 409, refused3.text
    assert refused3.json()["code"] == "approval_target_changed"

    # 4. Negative check: mutating an unrelated account does NOT invalidate the held PATCH.
    aid4 = _aid(
        client.patch(
            f"/api/v1/companies/{cid}/autopost/regler/{rule_id}",
            headers=hdr,
            json={"account_number": "6810", "dimension_value_id": dim_val_id},
        )
    )
    acct_6800 = _account_id(client, cid, "6800")
    mut_other = client.patch(
        f"/api/v1/companies/{cid}/kontoplan/{acct_6800}",
        headers=hdr,
        json={"description": "Urelatert konto"},
    )
    assert mut_other.status_code == 200, mut_other.text
    ok = _approve(client, cid, aid4)
    assert ok.status_code == 200, ok.text
    assert ok.json()["result_status"] == 200

    # 5. DELETE /autopost/regler/{rule_id} tracks dimension_value_id drift on the rule itself.
    aid_del = _aid(client.delete(f"/api/v1/companies/{cid}/autopost/regler/{rule_id}", headers=hdr))
    patch_dim_human = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/autopost/regler/{rule_id}",
        json={"dimension_value_id": None},
    )
    assert patch_dim_human.status_code == 200, patch_dim_human.text
    refused_del = _approve(client, cid, aid_del)
    assert refused_del.status_code == 409, refused_del.text
    assert refused_del.json()["code"] == "approval_target_changed"


# --- Finding 2: Core voucher booking endpoints --------------------------------


def test_cashflow_sammensatt_manuelt_and_put_targets_and_toctou(client: TestClient) -> None:
    cid = _books_enabled(client)
    dim_val_id = _create_dimension_value(client, cid, val_desc="Salg Nord")
    party_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Kontorpartner AS"},
    )
    assert party_res.status_code == 201, party_res.text
    party_id = int(party_res.json()["id"])

    other_party_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Urelatert Leverandør AS"},
    )
    assert other_party_res.status_code == 201, other_party_res.text
    other_party_id = int(other_party_res.json()["id"])

    proj_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"code": "P-100", "name": "Nettside"},
    )
    assert proj_res.status_code == 201, proj_res.text
    project_id = int(proj_res.json()["id"])

    hdr = _issue_agent_header(
        client, cid, name="Bokfor-agent", scopes=["read", "write"], approval_scopes=["post"]
    )

    cf_payload = {
        "type_code": "varekjop",
        "occurred_on": f"{THIS_YEAR}-03-10",
        "gross_amount": "1250.00",
        "description": "Kontormateriell",
        "tax_code": "1",
        "party_id": party_id,
        "project_id": project_id,
        "dimension_value_ids": [dim_val_id],
        "account_number": "6800",
    }

    # 1. POST /cashflow resolves party, project, dimension, and account; detects Party TOCTOU.
    aid1 = _aid(client.post(f"/api/v1/companies/{cid}/cashflow", headers=hdr, json=cf_payload))
    card1 = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid1}").json()
    _assert_no_em_dash(card1["target"])
    joined1 = "\n".join(card1["target"])
    assert "Kontormateriell" in joined1 and "1 250,00 kr" in joined1
    assert "Motpart: Kontorpartner AS" in joined1
    assert "Prosjekt: P-100 «Nettside»" in joined1
    assert "Dimensjon: «Salg Nord»" in joined1
    assert "Konto: 6800" in joined1

    assert (
        client.patch(
            f"/api/v1/companies/{cid}/parties/{party_id}",
            headers=hdr,
            json={"name": "Omdirigert Skall AS"},
        ).status_code
        == 200
    )
    r1 = _approve(client, cid, aid1)
    assert r1.status_code == 409 and r1.json()["code"] == "approval_target_changed"

    # 2. POST /cashflow detects Project mutation via direct key_write.
    aid2 = _aid(client.post(f"/api/v1/companies/{cid}/cashflow", headers=hdr, json=cf_payload))
    assert (
        client.patch(
            f"/api/v1/companies/{cid}/timer/prosjekter/{project_id}",
            headers=hdr,
            json={"name": "Endret Prosjekt"},
        ).status_code
        == 200
    )
    r2 = _approve(client, cid, aid2)
    assert r2.status_code == 409 and r2.json()["code"] == "approval_target_changed"

    # 3. POST /cashflow: mutating an UNRELATED party causes ZERO false positives!
    aid3 = _aid(client.post(f"/api/v1/companies/{cid}/cashflow", headers=hdr, json=cf_payload))
    assert (
        client.patch(
            f"/api/v1/companies/{cid}/parties/{other_party_id}",
            headers=hdr,
            json={"name": "Annen Leverandør AS"},
        ).status_code
        == 200
    )
    ok3 = _approve(client, cid, aid3)
    assert ok3.status_code == 200, ok3.text
    assert ok3.json()["result_status"] == 201
    voucher_id = int(ok3.json()["result"]["id"])

    # 4. PUT /cashflow/{voucher_id} shows voucher + body party and catches body Party mutation.
    aid_put = _aid(
        client.put(
            f"/api/v1/companies/{cid}/cashflow/{voucher_id}",
            headers=hdr,
            json={**cf_payload, "party_id": other_party_id},
        )
    )
    card_put = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_put}").json()
    _assert_no_em_dash(card_put["target"])
    assert any("Bilag " in ln for ln in card_put["target"])
    assert any("Motpart: Annen Leverandør AS" in ln for ln in card_put["target"])

    assert (
        client.patch(
            f"/api/v1/companies/{cid}/parties/{other_party_id}",
            headers=hdr,
            json={"name": "Endret Motpart AS"},
        ).status_code
        == 200
    )
    r_put = _approve(client, cid, aid_put)
    assert r_put.status_code == 409 and r_put.json()["code"] == "approval_target_changed"

    # 5. POST /cashflow/sammensatt resolves party & dimensions and catches DimensionValue drift.
    aid_comp = _aid(
        client.post(
            f"/api/v1/companies/{cid}/cashflow/sammensatt",
            headers=hdr,
            json={
                "occurred_on": f"{THIS_YEAR}-03-11",
                "description": "Kvittering delt",
                "party_id": party_id,
                "lines": [
                    {
                        "type_code": "kontor",
                        "gross_amount": "500.00",
                        "tax_code": "1",
                        "dimension_value_ids": [dim_val_id],
                    },
                    {"type_code": "programvare", "gross_amount": "300.00", "tax_code": "1"},
                ],
            },
        )
    )
    card_comp = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_comp}").json()
    _assert_no_em_dash(card_comp["target"])
    assert any("Sammensatt bilag" in ln and "2 linjer" in ln for ln in card_comp["target"])
    assert any("Dimensjon: «Salg Nord»" in ln for ln in card_comp["target"])
    assert (
        client.patch(
            f"/api/v1/companies/{cid}/dimensjonsverdier/{dim_val_id}",
            headers=hdr,
            json={"description": "Salg Sør"},
        ).status_code
        == 200
    )
    r_comp = _approve(client, cid, aid_comp)
    assert r_comp.status_code == 409 and r_comp.json()["code"] == "approval_target_changed"

    # 6. POST /manuelt-bilag & POST /manuelt-bilag/batch resolve accounts/party & detect drift.
    man_voucher = {
        "occurred_on": f"{THIS_YEAR}-03-12",
        "description": "Manuell ompostering",
        "explanation": "Korreksjon mellom konti",
        "lines": [
            {"account_number": "6800", "debit": "1000.00", "credit": "0.00", "party_id": party_id},
            {"account_number": "1920", "debit": "0.00", "credit": "1000.00"},
        ],
    }
    aid_man = _aid(
        client.post(f"/api/v1/companies/{cid}/manuelt-bilag", headers=hdr, json=man_voucher)
    )
    card_man = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_man}").json()
    _assert_no_em_dash(card_man["target"])
    assert any("Manuelt bilag" in ln and "1 000,00 kr" in ln for ln in card_man["target"])
    assert any("Konto: 1920" in ln and "6800" in ln for ln in card_man["target"])

    aid_batch = _aid(
        client.post(
            f"/api/v1/companies/{cid}/manuelt-bilag/batch",
            headers=hdr,
            json={"vouchers": [man_voucher, man_voucher]},
        )
    )
    card_batch = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_batch}").json()
    _assert_no_em_dash(card_batch["target"])
    assert any(
        "Masseføring av 2 manuelle bilag (totalt 2 000,00 kr)" in ln for ln in card_batch["target"]
    )

    acct_6800 = _account_id(client, cid, "6800")
    assert (
        client.patch(
            f"/api/v1/companies/{cid}/kontoplan/{acct_6800}",
            headers=hdr,
            json={"description": "Endret Kontorkostnad"},
        ).status_code
        == 200
    )
    assert _approve(client, cid, aid_man).json()["code"] == "approval_target_changed"
    assert _approve(client, cid, aid_batch).json()["code"] == "approval_target_changed"


def test_bank_line_multipart_and_mottak_epost_booking_party_toctou_and_redaction(
    client: TestClient,
) -> None:
    cid = _books_enabled(client)
    dim_val_id = _create_dimension_value(client, cid, val_desc="Produksjon")
    party_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "leverandor", "name": "Bankleverandør AS"},
    )
    assert party_res.status_code == 201, party_res.text
    party_id = int(party_res.json()["id"])

    # Import one bank line via camt.053.
    camt_xml = _camt_xml(
        ACCOUNT,
        tx_date=f"{THIS_YEAR}-03-14",
        amount="1250.00",
        counterparty="Bankleverandør AS",
        rem="Faktura 55",
    )
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": ("utskrift.xml", camt_xml, "application/xml")},
    )
    assert imp.status_code == 201, imp.text
    lines_res = client.get(f"/api/v1/companies/{cid}/bank/linjer")
    assert lines_res.status_code == 200, lines_res.text
    line_id = int(lines_res.json()[0]["id"])

    hdr = _issue_agent_header(
        client, cid, name="Bank-mottak-agent", scopes=["read", "write"], approval_scopes=["post"]
    )

    # 1. Multipart POST /bank/linjer/{line_id}/bilag-med-vedlegg parses form party_id & dims.
    aid_bank = _aid(
        client.post(
            f"/api/v1/companies/{cid}/bank/linjer/{line_id}/bilag-med-vedlegg",
            headers=hdr,
            data={
                "description": "Kvittering fra bank",
                "type_code": "kontor",
                "tax_code": "1",
                "party_id": str(party_id),
                "dimension_value_ids": f"[{dim_val_id}]",
            },
            files={"files": ("kvittering.pdf", PDF_BYTES, "application/pdf")},
        )
    )
    card_bank = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_bank}").json()
    _assert_no_em_dash(card_bank["target"])
    assert any("Banklinjen " in ln for ln in card_bank["target"])
    assert any("Motpart: Bankleverandør AS" in ln for ln in card_bank["target"])
    assert any("Dimensjon: «Produksjon»" in ln for ln in card_bank["target"])

    assert (
        client.patch(
            f"/api/v1/companies/{cid}/parties/{party_id}",
            headers=hdr,
            json={"name": "Omdøpt Bankleverandør AS"},
        ).status_code
        == 200
    )
    r_bank = _approve(client, cid, aid_bank)
    assert r_bank.status_code == 409 and r_bank.json()["code"] == "approval_target_changed"

    # 2. POST /mottak/epost/{mail_id}/bokfor: human sees party, unapproved agent sees [],
    #    and post-hold Party mutation triggers 409 approval_target_changed.
    async def _seed_mail(db: AsyncSession) -> int:
        doc = IncomingMailDocument(
            company_id=cid,
            message_id="<p10-mail-99@bankleverandor.no>",
            attachment_index=0,
            sender_email="faktura@bankleverandor.no",
            envelope_from="faktura@bankleverandor.no",
            recipient_address="bilag@myntos.no",
            subject="Hemmelig faktura 99",
            filename="faktura99.pdf",
            content_type="application/pdf",
            byte_size=len(PDF_BYTES),
            sha256="a" * 64,
            storage_key=f"test/{cid}/faktura99.pdf",
            status=MailDocumentStatus.NY,
            received_at=utc_now(),
        )
        db.add(doc)
        await db.flush()
        return int(doc.id)

    mail_id = _run_db(client, _seed_mail)
    aid_mail = _aid(
        client.post(
            f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/bokfor",
            headers=hdr,
            json={
                "type_code": "kontor",
                "occurred_on": f"{THIS_YEAR}-03-14",
                "gross_amount": "1250.00",
                "description": "Kontor",
                "party_id": party_id,
            },
        )
    )
    # Agent without mottak_mail_read_allowed still sees empty target (no leak).
    agent_mail = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_mail}", headers=hdr).json()
    assert agent_mail["target"] == []

    # Human reviewer sees both mail target and resolved party name.
    human_mail = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_mail}").json()
    _assert_no_em_dash(human_mail["target"])
    assert any("Motpart: Omdøpt Bankleverandør AS" in ln for ln in human_mail["target"])

    assert (
        client.patch(
            f"/api/v1/companies/{cid}/parties/{party_id}",
            headers=hdr,
            json={"name": "Enda En Endring AS"},
        ).status_code
        == 200
    )
    r_mail = _approve(client, cid, aid_mail)
    assert r_mail.status_code == 409 and r_mail.json()["code"] == "approval_target_changed"


# --- Finding 3: Remaining 9 standalone key_post body routes -------------------


def test_mva_adjustments_proportional_and_fishing_targets_and_toctou(client: TestClient) -> None:
    cid = _books_enabled(client)
    dim_val_id = _create_dimension_value(client, cid, val_desc="Båt 1")
    party_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "Kunde Tap AS"},
    )
    assert party_res.status_code == 201, party_res.text
    party_id = int(party_res.json()["id"])

    hdr = _issue_agent_header(
        client, cid, name="Mva-spes-agent", scopes=["read", "write"], approval_scopes=["post"]
    )

    # 1. POST /mva/spesifikasjoner (tapPåKrav + party_id)
    aid_sp = _aid(
        client.post(
            f"/api/v1/companies/{cid}/mva/spesifikasjoner",
            headers=hdr,
            json={
                "spesifikasjon": "tapPåKrav",
                "occurred_on": f"{THIS_YEAR}-03-10",
                "tax_code": "1",
                "amount": "1250.00",
                "description": "Tapsført krav",
                "party_id": party_id,
            },
        )
    )
    card_sp = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_sp}").json()
    _assert_no_em_dash(card_sp["target"])
    assert any("MVA-justering (tap på krav)" in ln for ln in card_sp["target"])
    assert any("Motpart: Kunde Tap AS" in ln for ln in card_sp["target"])

    # 2. POST /utvidet/mva/forholdsmessig/bokfor
    aid_prop = _aid(
        client.post(
            f"/api/v1/companies/{cid}/utvidet/mva/forholdsmessig/bokfor",
            headers=hdr,
            json={
                "occurred_on": f"{THIS_YEAR}-03-10",
                "gross_amount": "10000.00",
                "vat_rate_percent": "25",
                "deductible_percent": "50",
                "cost_account_number": "6800",
                "contra_account_number": "1920",
                "description": "Delt kostnad",
                "party_id": party_id,
            },
        )
    )
    card_prop = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_prop}").json()
    _assert_no_em_dash(card_prop["target"])
    assert any(
        "Forholdsmessig mva-fradrag" in ln and "50 % fradrag" in ln for ln in card_prop["target"]
    )
    assert any("Motpart: Kunde Tap AS" in ln for ln in card_prop["target"])

    # 3. POST /utvidet/fiskeri/oppgjor/bokfor
    aid_fish = _aid(
        client.post(
            f"/api/v1/companies/{cid}/utvidet/fiskeri/oppgjor/bokfor",
            headers=hdr,
            json={
                "settlement_date": f"{THIS_YEAR}-03-10",
                "sales_org_name": "Norges Råfisklag",
                "gross_catch_ex_vat": "50000.00",
                "vat_code": "32",
                "income_account_number": "3000",
                "bank_account_number": "1920",
                "party_id": party_id,
                "dimension_value_id": dim_val_id,
            },
        )
    )
    card_fish = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_fish}").json()
    _assert_no_em_dash(card_fish["target"])
    assert any("Fiskerioppgjør fra Norges Råfisklag" in ln for ln in card_fish["target"])
    assert any("Dimensjon: «Båt 1»" in ln for ln in card_fish["target"])

    # Mutate Party -> blocks all three held requests with 409 approval_target_changed!
    assert (
        client.patch(
            f"/api/v1/companies/{cid}/parties/{party_id}",
            headers=hdr,
            json={"name": "Endret Kunde AS"},
        ).status_code
        == 200
    )
    assert _approve(client, cid, aid_sp).json()["code"] == "approval_target_changed"
    assert _approve(client, cid, aid_prop).json()["code"] == "approval_target_changed"
    assert _approve(client, cid, aid_fish).json()["code"] == "approval_target_changed"

    # 4. POST /mva/terminflytting & POST /mva/omsetning-kode6 detect Account mutation.
    aid_tf = _aid(
        client.post(
            f"/api/v1/companies/{cid}/mva/terminflytting",
            headers=hdr,
            json={
                "from_date": f"{THIS_YEAR}-02-15",
                "to_date": f"{THIS_YEAR}-03-15",
                "tax_code": "3",
                "basis": "10000.00",
                "description": "Flytting av etterfakturert mva",
                "account_number": "3000",
            },
        )
    )
    card_tf = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_tf}").json()
    _assert_no_em_dash(card_tf["target"])
    assert any("Terminflytting av mva" in ln and "mva-kode 3" in ln for ln in card_tf["target"])

    aid_k6 = _aid(
        client.post(
            f"/api/v1/companies/{cid}/mva/omsetning-kode6",
            headers=hdr,
            json={
                "occurred_on": f"{THIS_YEAR}-03-15",
                "amount": "5000.00",
                "description": "Omklassifisering til kode 6",
                "account_number": "3000",
            },
        )
    )
    card_k6 = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_k6}").json()
    _assert_no_em_dash(card_k6["target"])
    assert any("Omklassifisering av omsetning til mva-kode 6" in ln for ln in card_k6["target"])

    acct_3000 = _account_id(client, cid, "3000")
    assert (
        client.patch(
            f"/api/v1/companies/{cid}/kontoplan/{acct_3000}",
            headers=hdr,
            json={"description": "Endret salgsinntekt"},
        ).status_code
        == 200
    )
    assert _approve(client, cid, aid_tf).json()["code"] == "approval_target_changed"
    assert _approve(client, cid, aid_k6).json()["code"] == "approval_target_changed"


def test_overforing_oppgjor_and_forskuddsskatt_targets_and_toctou(client: TestClient) -> None:
    cid = _books_enabled(client)
    hdr = _issue_agent_header(
        client, cid, name="Oppgjor-skatt-agent", scopes=["read", "write"], approval_scopes=["post"]
    )

    # 1. POST /verdipapirer/overforing resolves accounts & catches Account mutation.
    mk_1960 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={"number": "1960", "description": "Nordnet klientkonto", "is_bank_account": True},
    )
    assert mk_1960.status_code == 201, mk_1960.text
    acct_1960_id = _account_id(client, cid, "1960")

    aid_tr = _aid(
        client.post(
            f"/api/v1/companies/{cid}/verdipapirer/overforing",
            headers=hdr,
            json={
                "occurred_on": f"{THIS_YEAR}-03-10",
                "from_account": "1920",
                "to_account": "1960",
                "amount": "25000.00",
                "description": "Innskudd meglerkonto",
            },
        )
    )
    card_tr = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_tr}").json()
    _assert_no_em_dash(card_tr["target"])
    assert any(
        "Kontooverføring" in ln and "1960 (Nordnet klientkonto)" in ln and "25 000,00 kr" in ln
        for ln in card_tr["target"]
    )
    assert (
        client.patch(
            f"/api/v1/companies/{cid}/kontoplan/{acct_1960_id}",
            headers=hdr,
            json={"description": "Annen klientkonto"},
        ).status_code
        == 200
    )
    assert _approve(client, cid, aid_tr).json()["code"] == "approval_target_changed"

    # 2. POST /oppgjor/betaling/bokfor renders provider/ref & detects duplicate settlement booking.
    sett_payload = {
        "provider": "vipps",
        "settlement_reference": "VIPPS-2026-01",
        "settlement_date": f"{THIS_YEAR}-03-10",
        "gross_sales": "5000.00",
        "refunds": "0.00",
        "fees": "100.00",
        "tax_code": "3",
        "income_account": "3000",
        "payout_account": "1920",
        "fee_account": "7770",
    }
    aid_sett = _aid(
        client.post(
            f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor", headers=hdr, json=sett_payload
        )
    )
    card_sett = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_sett}").json()
    _assert_no_em_dash(card_sett["target"])
    assert any(
        "Betalingsoppgjør (Vipps, ref. VIPPS-2026-01)" in ln and "5 000,00 kr" in ln
        for ln in card_sett["target"]
    )
    direct_sett = write(
        client, "POST", f"/api/v1/companies/{cid}/oppgjor/betaling/bokfor", json=sett_payload
    )
    assert direct_sett.status_code == 201, direct_sett.text
    assert _approve(client, cid, aid_sett).json()["code"] == "approval_target_changed"

    # 3. POST /oppgjor/dagsoppgjor renders Z-report & detects duplicate Z-report booking.
    z_payload = {
        "settlement_date": f"{THIS_YEAR}-03-11",
        "z_number": "Z-0042",
        "description": "Kasseoppgjør tirsdag",
        "sales_lines": [{"tax_code": "3", "gross_amount": "2500.00"}],
        "payment_lines": [{"method": "bankkort", "amount": "2500.00"}],
    }
    aid_z = _aid(
        client.post(f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor", headers=hdr, json=z_payload)
    )
    card_z = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_z}").json()
    _assert_no_em_dash(card_z["target"])
    assert any(
        "Dagsoppgjør (Z-rapport Z-0042)" in ln and "2 500,00 kr" in ln for ln in card_z["target"]
    )
    direct_z = write(client, "POST", f"/api/v1/companies/{cid}/oppgjor/dagsoppgjor", json=z_payload)
    assert direct_z.status_code == 201, direct_z.text
    assert _approve(client, cid, aid_z).json()["code"] == "approval_target_changed"

    # 4. POST /avstemming/forskuddsskatt renders target, catches account drift, & succeeds cleanly.
    fs_payload = {
        "income_year": THIS_YEAR,
        "payment_date": date(THIS_YEAR, 3, 15).isoformat(),
        "amount": "15000.00",
        "term": 1,
        "preview_only": False,
    }
    aid_fs = _aid(
        client.post(
            f"/api/v1/companies/{cid}/avstemming/forskuddsskatt", headers=hdr, json=fs_payload
        )
    )
    card_fs = client.get(f"/api/v1/companies/{cid}/godkjenninger/{aid_fs}").json()
    _assert_no_em_dash(card_fs["target"])
    assert card_fs["target"] == [
        f"Forskuddsskatt for inntektsåret {THIS_YEAR} per 15.03.{THIS_YEAR} (15 000,00 kr)"
    ]

    acct_2540 = _account_id(client, cid, "2540")
    assert (
        client.patch(
            f"/api/v1/companies/{cid}/kontoplan/{acct_2540}",
            headers=hdr,
            json={"description": "Endret forskuddsskattkonto"},
        ).status_code
        == 200
    )
    assert _approve(client, cid, aid_fs).json()["code"] == "approval_target_changed"

    aid_fs_ok = _aid(
        client.post(
            f"/api/v1/companies/{cid}/avstemming/forskuddsskatt", headers=hdr, json=fs_payload
        )
    )
    ok_fs = _approve(client, cid, aid_fs_ok)
    assert ok_fs.status_code == 200, ok_fs.text
    assert ok_fs.json()["result_status"] == 201
