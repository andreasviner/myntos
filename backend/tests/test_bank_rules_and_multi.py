"""Bank rules, 1-to-many invoice matching, and bank-line-to-composite splits.

End-to-end API tests against real SQLite verifying:
1. Per-company bank rules (bankregler): CRUD, starter templates, priority and
   regex-free literal matching, precedence under existing voucher/KID/supplier
   matches, one-click and atomic batch confirmation, never auto-posting on import.
2. 1-to-many bank line settlement (flere-fakturaer): one incoming bank line
   settling multiple open customer invoices on 1500 across customers, and one
   outgoing bank line settling multiple open supplier invoices on 2400 across
   suppliers, each in one balanced multi-line voucher whose subledger reconciles
   to the exact øre and whose reversal reopens every settled invoice cleanly.
3. Bank-line-to-composite split (sammensatt): booking a Tine farm milk
   settlement and a Vipps payout less fee directly from bank statement lines
   with exact øre verification, dimensions, party, and VAT splits.
4. Period lock enforcement, agent key approvals, sibling-company isolation,
   RBAC, and GDPR erasure detachment for ``bank_rule.created_by_user_id``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from xml.sax.saxutils import escape

from fastapi.testclient import TestClient

from tests.conftest import PASSWORD, agent_header, join_company, register, write
from tests.test_bank_api import ACCOUNT, APRIL, MARCH, YEAR
from tests.test_faktura_api import THIS_YEAR, create_draft, issue

SUPPLIER_ORGNR_A = "915933149"
SUPPLIER_ORGNR_B = "910000020"


def _camt053(
    entries: list[dict[str, Any]],
    *,
    account: str = ACCOUNT,
    opening: str = "10000.00",
    stmt_id: str = "2026-03-CUSTOM",
    from_date: str = "2026-03-01",
    to_date: str = "2026-03-31",
) -> bytes:
    """Build a balanced camt.053.001.02 XML statement for arbitrary test movements."""
    opening_dec = Decimal(opening)
    closing_dec = opening_dec
    crdt_count = 0
    crdt_sum = Decimal("0.00")
    dbit_count = 0
    dbit_sum = Decimal("0.00")
    ntry_blocks: list[str] = []

    for idx, entry in enumerate(entries, start=1):
        amt = Decimal(str(entry["amount"])).quantize(Decimal("0.01"))
        ind = entry["direction"]
        assert ind in ("CRDT", "DBIT")
        if ind == "CRDT":
            closing_dec += amt
            crdt_count += 1
            crdt_sum += amt
        else:
            closing_dec -= amt
            dbit_count += 1
            dbit_sum += amt

        booking = entry.get("booking_date", f"{YEAR}-03-15")
        ref = escape(entry.get("ref", f"REF-{stmt_id}-{idx}"))
        counterparty = entry.get("counterparty")
        remittance = entry.get("remittance")
        kid_ref = entry.get("kid")
        addtl = entry.get("additional_info")

        tx_parts: list[str] = [f"<Refs><EndToEndId>E2E-{idx}</EndToEndId></Refs>"]
        if counterparty:
            tag = "Dbtr" if ind == "CRDT" else "Cdtr"
            tx_parts.append(
                f"<RltdPties><{tag}><Nm>{escape(counterparty)}</Nm></{tag}></RltdPties>"
            )
        if kid_ref:
            tx_parts.append(
                "<RmtInf><Strd><CdtrRefInf>"
                "<Tp><CdOrPrtry><Cd>SCOR</Cd></CdOrPrtry></Tp>"
                f"<Ref>{escape(kid_ref)}</Ref>"
                "</CdtrRefInf></Strd></RmtInf>"
            )
        elif remittance:
            tx_parts.append(f"<RmtInf><Ustrd>{escape(remittance)}</Ustrd></RmtInf>")

        details_xml = f"<NtryDtls><TxDtls>{''.join(tx_parts)}</TxDtls></NtryDtls>"
        addtl_xml = f"<AddtlNtryInf>{escape(addtl)}</AddtlNtryInf>" if addtl else ""
        ntry_blocks.append(
            f"<Ntry>"
            f"<NtryRef>{idx}</NtryRef>"
            f'<Amt Ccy="NOK">{amt:.2f}</Amt>'
            f"<CdtDbtInd>{ind}</CdtDbtInd>"
            f"<Sts>BOOK</Sts>"
            f"<BookgDt><Dt>{booking}</Dt></BookgDt>"
            f"<ValDt><Dt>{booking}</Dt></ValDt>"
            f"<AcctSvcrRef>{ref}</AcctSvcrRef>"
            f"{details_xml}"
            f"{addtl_xml}"
            f"</Ntry>"
        )

    closing_ind = "CRDT" if closing_dec >= 0 else "DBIT"
    closing_abs = abs(closing_dec)
    iban = f"NO65{account}"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02">'
        "<BkToCstmrStmt>"
        f"<GrpHdr><MsgId>MSG-{escape(stmt_id)}</MsgId>"
        f"<CreDtTm>{to_date}T06:00:00+02:00</CreDtTm></GrpHdr>"
        "<Stmt>"
        f"<Id>{escape(stmt_id)}</Id>"
        "<ElctrncSeqNb>1</ElctrncSeqNb>"
        f"<CreDtTm>{to_date}T06:00:00+02:00</CreDtTm>"
        f"<FrToDt><FrDtTm>{from_date}T00:00:00+01:00</FrDtTm>"
        f"<ToDtTm>{to_date}T23:59:59+02:00</ToDtTm></FrToDt>"
        f"<Acct><Id><IBAN>{iban}</IBAN></Id><Ccy>NOK</Ccy></Acct>"
        "<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp>"
        f'<Amt Ccy="NOK">{opening_dec:.2f}</Amt><CdtDbtInd>CRDT</CdtDbtInd>'
        f"<Dt><Dt>{from_date}</Dt></Dt></Bal>"
        "<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp>"
        f'<Amt Ccy="NOK">{closing_abs:.2f}</Amt><CdtDbtInd>{closing_ind}</CdtDbtInd>'
        f"<Dt><Dt>{to_date}</Dt></Dt></Bal>"
        f"<TxsSummry><TtlNtries><NbOfNtries>{len(entries)}</NbOfNtries></TtlNtries>"
        f"<TtlCdtNtries><NbOfNtries>{crdt_count}</NbOfNtries><Sum>{crdt_sum:.2f}</Sum></TtlCdtNtries>"
        f"<TtlDbtNtries><NbOfNtries>{dbit_count}</NbOfNtries><Sum>{dbit_sum:.2f}</Sum></TtlDbtNtries>"
        "</TxsSummry>"
        f"{''.join(ntry_blocks)}"
        "</Stmt></BkToCstmrStmt></Document>"
    )
    return xml.encode("utf-8")


def _company(
    client: TestClient,
    *,
    orgnr: str = "910000004",
    name: str = "Fjord Drift AS",
    session: dict[str, Any] | None = None,
    vat_registered: bool = True,
) -> dict[str, Any]:
    session = session or register(client)
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": YEAR,
            "organisation_form": "AS",
            "vat_registered": vat_registered,
            "in_foretaksregisteret": True,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "bank_account": ACCOUNT,
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _import(client: TestClient, cid: int, xml: bytes, filename: str = "stmt.xml") -> dict[str, Any]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/kontoutskrifter",
        files={"file": (filename, xml, "application/xml")},
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _lines(client: TestClient, cid: int, status: str = "alle") -> list[dict[str, Any]]:
    res = client.get(f"/api/v1/companies/{cid}/bank/linjer", params={"status": status})
    assert res.status_code == 200, res.text
    body: list[dict[str, Any]] = res.json()
    return body


def _party(
    client: TestClient,
    cid: int,
    *,
    name: str,
    party_type: str = "leverandor",
    orgnr: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": name,
        "party_type": party_type,
        "address_line": "Kundegata 1",
        "postal_code": "0155",
        "city": "Oslo",
    }
    if orgnr is not None:
        payload["orgnr"] = orgnr
    res = write(client, "POST", f"/api/v1/companies/{cid}/parties", json=payload)
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _dimension_value(
    client: TestClient,
    cid: int,
    *,
    code: str = "AVD",
    desc: str = "Avdeling",
    val_code: str = "10",
    val_desc: str = "Melk",
) -> int:
    dim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": code, "description": desc},
    )
    assert dim.status_code == 201, dim.text
    created_dim = next(d for d in dim.json() if d["code"] == code)
    val = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{created_dim['id']}/verdier",
        json={"value": val_code, "description": val_desc},
    )
    assert val.status_code == 201, val.text
    updated_dim = next(d for d in val.json() if d["id"] == created_dim["id"])
    created_val = next(v for v in updated_dim["values"] if v["value"] == val_code)
    return int(created_val["id"])


def _issued_customer_invoice(
    client: TestClient,
    cid: int,
    *,
    buyer_name: str,
    party_id: int,
    net_amount: str,
    tax_code: str = "0",
    issue_date: str = f"{YEAR}-03-01",
    due_date: str = f"{YEAR}-03-15",
    payment_reference_auto: bool | None = None,
) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    if payment_reference_auto is not None:
        extra["payment_reference_auto"] = payment_reference_auto
    draft = create_draft(
        client,
        cid,
        buyer_name=buyer_name,
        party_id=party_id,
        buyer_is_business=False,
        buyer_address_line="Kundegata 1",
        buyer_postal_code="0155",
        buyer_city="Oslo",
        issue_date=issue_date,
        delivery_date=issue_date,
        due_date=due_date,
        lines=[
            {
                "description": "Konsulenttjeneste",
                "quantity": "1",
                "unit": "stk",
                "unit_price": net_amount,
                "tax_code": tax_code,
            }
        ],
        **extra,
    )
    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    body: dict[str, Any] = issued.json()
    return body


def _supplier_invoice(
    client: TestClient,
    cid: int,
    *,
    party_id: int,
    invoice_number: str,
    gross_amount: str,
    invoice_date: str = f"{YEAR}-03-02",
    due_date: str = f"{max(YEAR, THIS_YEAR) + 1}-12-31",
    payment_reference: str | None = None,
    is_credit_note: bool = False,
) -> dict[str, Any]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": party_id,
            "invoice_number": invoice_number,
            "invoice_date": invoice_date,
            "due_date": due_date,
            "payment_reference": payment_reference,
            "is_credit_note": is_credit_note,
            "lines": [
                {
                    "type_code": "kontorrekvisita",
                    "gross_amount": gross_amount,
                    "tax_code": "1",
                }
            ],
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


# --- 1. Bank rules CRUD, validation, starter templates, priority & precedence ---------


def test_bank_rules_crud_validation_and_rbac(client: TestClient) -> None:
    session = register(client)
    mine = _company(client, session=session)
    sibling = _company(client, orgnr="910000012", name="Søster AS", session=session)
    cid = mine["id"]

    my_party = _party(client, cid, name="DNB Bank ASA", party_type="leverandor")
    other_party = _party(client, sibling["id"], name="Annen Leverandør AS", party_type="leverandor")
    my_dim_val = _dimension_value(client, cid)
    other_dim_val = _dimension_value(client, sibling["id"])

    # Empty filters refused.
    empty = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={"name": "Tom", "direction": "ut", "type_code": "bankgebyr"},
    )
    assert empty.status_code == 422
    assert empty.json()["code"] == "invalid_bank_rule"

    # Inverted min/max refused.
    inverted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Omvendt",
            "direction": "ut",
            "match_text": "gebyr",
            "min_amount": "500.00",
            "max_amount": "100.00",
            "type_code": "bankgebyr",
        },
    )
    assert inverted.status_code == 422
    assert inverted.json()["code"] == "invalid_bank_rule"

    # Direction disagreeing with category refused.
    wrong_dir = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Feil retning",
            "direction": "inn",
            "match_text": "gebyr",
            "type_code": "bankgebyr",
        },
    )
    assert wrong_dir.status_code == 422
    assert wrong_dir.json()["code"] == "invalid_bank_rule"

    # Disabled farm segment category refused with 409.
    farm_rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Melk",
            "direction": "inn",
            "match_text": "tine",
            "type_code": "landbruk_melk",
        },
    )
    assert farm_rule.status_code == 409

    # Sibling company party / dimension value rejected with 404.
    bad_party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Feil part",
            "direction": "ut",
            "match_text": "gebyr",
            "type_code": "bankgebyr",
            "party_id": other_party["id"],
        },
    )
    assert bad_party.status_code == 404

    bad_dim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Feil dimensjon",
            "direction": "ut",
            "match_text": "gebyr",
            "type_code": "bankgebyr",
            "dimension_value_ids": [other_dim_val],
        },
    )
    assert bad_dim.status_code == 404

    # Create two rules with different priorities and verify ordering.
    r_high = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Generelt gebyr",
            "priority": 50,
            "direction": "ut",
            "match_text": "gebyr",
            "type_code": "bankgebyr",
            "party_id": my_party["id"],
            "dimension_value_ids": [my_dim_val],
            "description_template": "Gebyr {motpart}",
        },
    )
    assert r_high.status_code == 201, r_high.text
    r_low = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Spesifikt kortgebyr",
            "priority": 10,
            "direction": "ut",
            "match_text": "kortgebyr",
            "type_code": "bankgebyr",
        },
    )
    assert r_low.status_code == 201, r_low.text

    listed = client.get(f"/api/v1/companies/{cid}/bank/regler").json()
    assert [r["name"] for r in listed] == ["Spesifikt kortgebyr", "Generelt gebyr"]
    assert listed[1]["party_name"] == "DNB Bank ASA"
    assert listed[1]["dimension_value_ids"] == [my_dim_val]

    # Partial PATCH updates fields and can clear nullable fields explicitly.
    rule_id = r_high.json()["id"]
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bank/regler/{rule_id}",
        json={"priority": 5, "party_id": None, "active": False},
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["priority"] == 5
    assert body["party_id"] is None
    assert body["active"] is False
    assert body["match_text"] == "gebyr"

    # Sibling company cannot edit or delete this rule.
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{sibling['id']}/bank/regler/{rule_id}",
            json={"name": "Stjålet"},
        ).status_code
        == 404
    )
    assert (
        write(
            client, "DELETE", f"/api/v1/companies/{sibling['id']}/bank/regler/{rule_id}"
        ).status_code
        == 404
    )

    # Viewer can read rules & proposals, cannot mutate.
    join_company(client, cid, email="viewer-bank@example.no", role="viewer")
    assert client.get(f"/api/v1/companies/{cid}/bank/regler").status_code == 200
    assert client.get(f"/api/v1/companies/{cid}/bank/regler/forslag").status_code == 200
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/regler/standard",
        ).status_code
        == 403
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/bank/regler/{rule_id}").status_code == 403
    )

    # Switch back to owner and delete cleanly.
    write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "kari@example.no", "password": PASSWORD},
    )
    deleted = write(client, "DELETE", f"/api/v1/companies/{cid}/bank/regler/{rule_id}")
    assert deleted.status_code == 204
    remaining = client.get(f"/api/v1/companies/{cid}/bank/regler").json()
    assert [r["id"] for r in remaining] == [r_low.json()["id"]]


def test_starter_rules_are_idempotent_and_match_bank_fees_and_interest(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]

    first = write(client, "POST", f"/api/v1/companies/{cid}/bank/regler/standard")
    assert first.status_code == 201, first.text
    body = first.json()
    assert len(body["created"]) == 4
    assert body["skipped"] == 0
    assert [r["name"] for r in body["rules"]] == [
        "Bankgebyr",
        "Kontohold",
        "Renteinntekt",
        "Rentekostnad",
    ]

    # Second click adds nothing and skips all 4 cleanly.
    second = write(client, "POST", f"/api/v1/companies/{cid}/bank/regler/standard")
    assert second.status_code == 201
    assert second.json()["created"] == []
    assert second.json()["skipped"] == 4

    xml = _camt053(
        [
            {"amount": "49.00", "direction": "DBIT", "additional_info": "Kontohold mars"},
            {"amount": "25.00", "direction": "DBIT", "additional_info": "Kortgebyr Visa"},
            {"amount": "112.40", "direction": "CRDT", "remittance": "Kreditrente Q1"},
            {"amount": "18.50", "direction": "DBIT", "remittance": "Debetrente overtrekk"},
        ],
        stmt_id="2026-03-STARTER",
    )
    _import(client, cid, xml)

    # Importing never auto-posts anything!
    assert client.get(f"/api/v1/companies/{cid}/cashflow").json() == []

    lines = _lines(client, cid, status="uavstemt")
    by_amount = {line["amount"]: line["rule_suggestion"] for line in lines}
    assert by_amount["49.00"]["rule_name"] == "Kontohold"
    assert by_amount["49.00"]["type_code"] == "bankgebyr"
    assert by_amount["25.00"]["rule_name"] == "Bankgebyr"
    assert by_amount["25.00"]["type_code"] == "bankgebyr"
    assert by_amount["112.40"]["rule_name"] == "Renteinntekt"
    assert by_amount["112.40"]["type_code"] == "renteinntekt"
    assert by_amount["18.50"]["rule_name"] == "Rentekostnad"
    assert by_amount["18.50"]["type_code"] == "rentekostnad"

    proposals = client.get(f"/api/v1/companies/{cid}/bank/regler/forslag").json()
    assert len(proposals) == 4


def test_rule_priority_amount_bounds_and_regex_safe_literal_matching(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]

    # Inactive rule with highest priority (1) must be ignored.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/regler",
            json={
                "name": "Pauset regel",
                "priority": 1,
                "direction": "ut",
                "match_text": "abonn",
                "type_code": "bankgebyr",
                "active": False,
            },
        ).status_code
        == 201
    )
    # Regex metacharacters must be treated as literal substrings (no ReDoS, no wildcard).
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/regler",
            json={
                "name": "Literal regex-tegn",
                "priority": 5,
                "direction": "ut",
                "match_text": "foo.*(bar)+",
                "type_code": "datakostnad",
            },
        ).status_code
        == 201
    )
    # Narrow amount band wins at priority 10 over catch-all at priority 50.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/regler",
            json={
                "name": "Liten skytjeneste",
                "priority": 10,
                "direction": "ut",
                "match_text": "abonn",
                "match_counterparty": "Sky",
                "min_amount": "50.00",
                "max_amount": "200.00",
                "type_code": "datakostnad",
            },
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bank/regler",
            json={
                "name": "Stor kontorutgift",
                "priority": 50,
                "direction": "ut",
                "match_text": "abonn",
                "type_code": "kontorrekvisita",
            },
        ).status_code
        == 201
    )

    xml = _camt053(
        [
            {
                "amount": "149.00",
                "direction": "DBIT",
                "counterparty": "SkyDrift AS",
                "remittance": "Månedlig abonnement",
            },
            {
                "amount": "890.00",
                "direction": "DBIT",
                "counterparty": "SkyDrift AS",
                "remittance": "Årsabonnement",
            },
            {
                "amount": "75.00",
                "direction": "DBIT",
                "remittance": "fooxxxbar",
            },
            {
                "amount": "80.00",
                "direction": "DBIT",
                "remittance": "Betaling foo.*(bar)+ mars",
            },
        ],
        stmt_id="2026-03-PRIORITY",
    )
    _import(client, cid, xml)
    by_amount = {line["amount"]: line["rule_suggestion"] for line in _lines(client, cid)}

    assert by_amount["149.00"]["rule_name"] == "Liten skytjeneste"
    assert by_amount["890.00"]["rule_name"] == "Stor kontorutgift"
    assert by_amount["75.00"] is None  # Did NOT match regex wildcard!
    assert by_amount["80.00"]["rule_name"] == "Literal regex-tegn"


def test_rule_suggestion_yields_to_voucher_kid_invoice_and_supplier_matches(
    client: TestClient,
) -> None:
    company = _company(client)
    cid = company["id"]
    customer = _party(client, cid, name="Fjordkunde AS", party_type="kunde")
    supplier = _party(
        client, cid, name="Kontorland AS", party_type="leverandor", orgnr=SUPPLIER_ORGNR_A
    )

    # 1. Existing voucher matching Kontorland 1250.00.
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{YEAR}-03-14",
            "gross_amount": "1250.00",
            "description": "Kontorland, ordre 4711",
        },
    )
    # 2. Issued customer invoice with KID matching incoming 5000.00.
    inv = _issued_customer_invoice(
        client,
        cid,
        buyer_name="Fjordkunde AS",
        party_id=customer["id"],
        net_amount="5000.00",
        payment_reference_auto=True,
    )
    # 3. Open supplier invoice matching outgoing 2200.00.
    _supplier_invoice(
        client,
        cid,
        party_id=supplier["id"],
        invoice_number="LEV-77",
        gross_amount="2200.00",
        payment_reference="99887766",
    )

    # Broad rules that would match all 4 lines if not suppressed by real matches.
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Bred inn-regel",
            "direction": "inn",
            "match_text": "betaling",
            "type_code": "salg_fritatt",
        },
    )
    write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Bred ut-regel",
            "direction": "ut",
            "match_text": "faktura",
            "type_code": "bankgebyr",
        },
    )

    xml = _camt053(
        [
            {
                "amount": "1250.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-15",
                "counterparty": "Kontorland AS",
                "remittance": "Faktura ordre 4711",
            },
            {
                "amount": "5000.00",
                "direction": "CRDT",
                "booking_date": f"{YEAR}-03-16",
                "counterparty": "Fjordkunde AS",
                "kid": inv["payment_reference"],
                "additional_info": "Innbetaling",
            },
            {
                "amount": "2200.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-17",
                "counterparty": "Kontorland AS",
                "kid": "99887766",
                "additional_info": "Faktura LEV-77",
            },
            {
                "amount": "49.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-31",
                "remittance": "Fakturagebyr bank",
            },
        ],
        stmt_id="2026-03-PREC",
    )
    _import(client, cid, xml)
    by_amount = {line["amount"]: line for line in _lines(client, cid)}

    assert len(by_amount["1250.00"]["suggestions"]) > 0
    assert by_amount["1250.00"]["rule_suggestion"] is None

    assert by_amount["5000.00"]["invoice"] is not None
    assert by_amount["5000.00"]["rule_suggestion"] is None

    assert len(by_amount["2200.00"]["supplier_invoice_suggestions"]) > 0
    assert by_amount["2200.00"]["rule_suggestion"] is None

    assert by_amount["49.00"]["rule_suggestion"] is not None
    assert by_amount["49.00"]["rule_suggestion"]["rule_name"] == "Bred ut-regel"


def test_apply_bank_rule_and_atomic_batch_confirm(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]
    bank_party = _party(client, cid, name="Testbanken ASA", party_type="leverandor")
    dim_val_id = _dimension_value(
        client, cid, code="PRO", desc="Prosjekt", val_code="P1", val_desc="Drift"
    )

    rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Kontohold med mal",
            "priority": 10,
            "direction": "ut",
            "match_text": "kontohold",
            "type_code": "bankgebyr",
            "tax_code": "0",
            "party_id": bank_party["id"],
            "dimension_value_ids": [dim_val_id],
            "description_template": "Bankgebyr {tekst} ({dato}) {belop}",
        },
    ).json()
    fee_rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Kortgebyr",
            "priority": 20,
            "direction": "ut",
            "match_text": "kortgebyr",
            "type_code": "bankgebyr",
        },
    ).json()

    _import(client, cid, MARCH, "mars.xml")
    _import(client, cid, APRIL, "april.xml")
    lines = _lines(client, cid, status="uavstemt")

    kontohold = next(ln for ln in lines if ln["amount"] == "49.00")
    assert kontohold["rule_suggestion"]["rule_id"] == rule["id"]
    assert (
        kontohold["rule_suggestion"]["description"]
        == f"Bankgebyr Kontohold mars (31.03.{YEAR}) 49,00"
    )

    # Explicit non-matching rule is refused with 422.
    wrong = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{kontohold['id']}/bokfor-regel",
        json={"rule_id": fee_rule["id"]},
    )
    assert wrong.status_code == 422
    assert wrong.json()["code"] == "bank_rule_not_matched"

    # Apply the matching rule cleanly.
    applied = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{kontohold['id']}/bokfor-regel",
        json={},
    )
    assert applied.status_code == 201, applied.text
    assert applied.json()["match_kind"] == "opprettet"
    assert applied.json()["rule_suggestion"] is None
    voucher_id = applied.json()["voucher_id"]

    entries = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    booked = next(e for e in entries if e["id"] == voucher_id)
    assert booked["description"] == f"Bankgebyr Kontohold mars (31.03.{YEAR}) 49,00"
    assert booked["party_id"] == bank_party["id"]
    assert booked["gross_amount"] == "49.00"
    assert booked["occurred_on"] == f"{YEAR}-03-31"
    assert booked["dimension_value_ids"] == [dim_val_id]

    # Applying again to an already-matched line -> 409.
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{kontohold['id']}/bokfor-regel",
        json={"rule_id": rule["id"]},
    )
    assert again.status_code == 409

    # Batch apply: two 25.00 kortgebyr lines + one invalid line must roll back atomically!
    card_fees = [ln for ln in _lines(client, cid, status="uavstemt") if ln["amount"] == "25.00"]
    assert len(card_fees) == 2
    broken_batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler/bokfor-forslag",
        json={
            "items": [
                {"line_id": card_fees[0]["id"], "rule_id": fee_rule["id"]},
                {"line_id": kontohold["id"], "rule_id": rule["id"]},  # already matched!
            ]
        },
    )
    assert broken_batch.status_code == 409
    # Rollback confirmed: neither card fee was booked!
    still_open = [ln for ln in _lines(client, cid, status="uavstemt") if ln["amount"] == "25.00"]
    assert len(still_open) == 2

    # Valid batch posts both atomically.
    ok_batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler/bokfor-forslag",
        json={
            "items": [
                {"line_id": card_fees[0]["id"], "rule_id": fee_rule["id"]},
                {"line_id": card_fees[1]["id"], "rule_id": fee_rule["id"]},
            ]
        },
    )
    assert ok_batch.status_code == 201, ok_batch.text
    assert len(ok_batch.json()) == 2
    assert all(item["match_kind"] == "opprettet" for item in ok_batch.json())
    assert [ln for ln in _lines(client, cid, status="uavstemt") if ln["amount"] == "25.00"] == []


# --- 2. 1-to-Many Bank Line Matching (customer 1500 & supplier 2400) ------------------


def test_one_bank_line_settles_multiple_customer_invoices_and_reconciles_subledger(
    client: TestClient,
) -> None:
    company = _company(client)
    cid = company["id"]
    cust_a = _party(client, cid, name="Kunde Alfa AS", party_type="kunde")
    cust_b = _party(client, cid, name="Kunde Beta AS", party_type="kunde")

    inv1 = _issued_customer_invoice(
        client, cid, buyer_name="Kunde Alfa AS", party_id=cust_a["id"], net_amount="1000.10"
    )
    inv2 = _issued_customer_invoice(
        client, cid, buyer_name="Kunde Alfa AS", party_id=cust_a["id"], net_amount="1500.20"
    )
    inv3 = _issued_customer_invoice(
        client, cid, buyer_name="Kunde Beta AS", party_id=cust_b["id"], net_amount="2000.00"
    )

    xml = _camt053(
        [
            {
                "amount": "3000.30",
                "direction": "CRDT",
                "booking_date": f"{YEAR}-03-18",
                "counterparty": "Samlet innbetaling",
                "remittance": "Faktura 1, 2 og delbetaling 3",
            }
        ],
        stmt_id="2026-03-MULTI-CUST",
    )
    _import(client, cid, xml)
    (bank_line,) = _lines(client, cid, status="uavstemt")

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{bank_line['id']}/flere-fakturaer",
        json={
            "allocations": [
                {"document_id": inv1["id"], "amount": "1000.10"},
                {"document_id": inv2["id"], "amount": "1500.20"},
                {"document_id": inv3["id"], "amount": "500.00"},
            ]
        },
    )
    assert res.status_code == 201, res.text
    matched = res.json()
    assert matched["match_kind"] == "opprettet"
    voucher_id = matched["voucher_id"]
    assert voucher_id is not None

    # Every customer invoice reflects its exact settlement state and øre balance.
    f1 = client.get(f"/api/v1/companies/{cid}/faktura/{inv1['id']}").json()
    f2 = client.get(f"/api/v1/companies/{cid}/faktura/{inv2['id']}").json()
    f3 = client.get(f"/api/v1/companies/{cid}/faktura/{inv3['id']}").json()
    assert f1["payment_state"] == "betalt"
    assert f1["outstanding"] == "0.00"
    assert f2["payment_state"] == "betalt"
    assert f2["outstanding"] == "0.00"
    assert f3["payment_state"] == "delvis_betalt"
    assert f3["paid_amount"] == "500.00"
    assert f3["outstanding"] == "1500.00"

    # Cashflow register lists ONE voucher with ZERO VAT (multi-line 1500 lines
    # must NOT be mistaken for VAT!).
    entries = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    pay_voucher = next(e for e in entries if e["id"] == voucher_id)
    assert pay_voucher["gross_amount"] == "3000.30"
    assert pay_voucher["net_amount"] == "3000.30"
    assert pay_voucher["vat_amount"] == "0.00"
    assert pay_voucher["direction"] == "inn"
    assert pay_voucher["party_id"] is None  # spans two customers

    # Statutory customer subledger (1500) reconciles to the exact øre!
    sub = client.get(
        f"/api/v1/companies/{cid}/regnskap/reskontro",
        params={"type": "kunde", "per": f"{YEAR}-12-31"},
    ).json()
    assert sub["reconciles"] is True
    assert sub["unallocated_balance"] == "0.00"
    assert sub["control_account_balance"] == "1500.00"
    assert sub["totals"]["closing_balance"] == "1500.00"
    by_party = {p["name"]: p["closing_balance"] for p in sub["parties"]}
    assert by_party == {"Kunde Alfa AS": "0.00", "Kunde Beta AS": "1500.00"}

    # Reversing that ONE voucher cleanly reopens all three invoices!
    rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal")
    assert rev.status_code == 201, rev.text
    for doc_id, expected in [
        (inv1["id"], "1000.10"),
        (inv2["id"], "1500.20"),
        (inv3["id"], "2000.00"),
    ]:
        reopened = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}").json()
        assert reopened["payment_state"] == "ubetalt"
        assert reopened["outstanding"] == expected

    sub_after = client.get(
        f"/api/v1/companies/{cid}/regnskap/reskontro",
        params={"type": "kunde", "per": f"{YEAR}-12-31"},
    ).json()
    assert sub_after["reconciles"] is True
    assert sub_after["control_account_balance"] == "4500.30"


def test_multi_match_customer_refusals(client: TestClient) -> None:
    session = register(client)
    mine = _company(client, session=session)
    sibling = _company(client, orgnr="910000012", name="Søster AS", session=session)
    cid = mine["id"]

    cust = _party(client, cid, name="Kunde AS", party_type="kunde")
    sib_cust = _party(client, sibling["id"], name="Søsterkunde AS", party_type="kunde")

    inv1 = _issued_customer_invoice(
        client, cid, buyer_name="Kunde AS", party_id=cust["id"], net_amount="600.00"
    )
    inv2 = _issued_customer_invoice(
        client, cid, buyer_name="Kunde AS", party_id=cust["id"], net_amount="400.00"
    )
    draft = create_draft(
        client,
        cid,
        buyer_name="Kunde AS",
        party_id=cust["id"],
        buyer_is_business=False,
        issue_date=f"{YEAR}-03-01",
        delivery_date=f"{YEAR}-03-01",
        due_date=f"{YEAR}-03-15",
    )
    sib_inv = _issued_customer_invoice(
        client,
        sibling["id"],
        buyer_name="Søsterkunde AS",
        party_id=sib_cust["id"],
        net_amount="1000.00",
    )

    xml = _camt053(
        [
            {"amount": "1000.00", "direction": "CRDT", "booking_date": f"{YEAR}-03-20"},
            {"amount": "1000.00", "direction": "DBIT", "booking_date": f"{YEAR}-03-21"},
        ],
        stmt_id="2026-03-REFUSALS",
    )
    _import(client, cid, xml)
    lines = _lines(client, cid)
    in_line = next(ln for ln in lines if ln["direction"] == "inn")
    out_line = next(ln for ln in lines if ln["direction"] == "ut")

    # 1 øre mismatch refused.
    off_by_one = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{in_line['id']}/flere-fakturaer",
        json={
            "allocations": [
                {"document_id": inv1["id"], "amount": "600.00"},
                {"document_id": inv2["id"], "amount": "399.99"},
            ]
        },
    )
    assert off_by_one.status_code == 422
    assert off_by_one.json()["code"] == "bank_match_mismatch"

    # Overpaying one invoice even when total equals 1000.00 is refused.
    overpay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{in_line['id']}/flere-fakturaer",
        json={
            "allocations": [
                {"document_id": inv1["id"], "amount": "700.00"},
                {"document_id": inv2["id"], "amount": "300.00"},
            ]
        },
    )
    assert overpay.status_code == 422

    # Duplicate invoice id refused.
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{in_line['id']}/flere-fakturaer",
        json={
            "allocations": [
                {"document_id": inv1["id"], "amount": "500.00"},
                {"document_id": inv1["id"], "amount": "500.00"},
            ]
        },
    )
    assert dup.status_code == 422

    # Draft invoice refused (409).
    on_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{in_line['id']}/flere-fakturaer",
        json={"allocations": [{"document_id": draft["id"], "amount": "1000.00"}]},
    )
    assert on_draft.status_code == 409

    # Outgoing bank line cannot settle customer invoices (422).
    wrong_side = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{out_line['id']}/flere-fakturaer",
        json={
            "allocations": [
                {"document_id": inv1["id"], "amount": "600.00"},
                {"document_id": inv2["id"], "amount": "400.00"},
            ]
        },
    )
    assert wrong_side.status_code == 422

    # Sibling company invoice -> 404.
    sib_try = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{in_line['id']}/flere-fakturaer",
        json={"allocations": [{"document_id": sib_inv["id"], "amount": "1000.00"}]},
    )
    assert sib_try.status_code == 404


def test_one_bank_line_settles_multiple_supplier_invoices_and_reconciles_subledger(
    client: TestClient,
) -> None:
    company = _company(client)
    cid = company["id"]
    sup_a = _party(
        client, cid, name="Leverandør Nord AS", party_type="leverandor", orgnr=SUPPLIER_ORGNR_A
    )
    sup_b = _party(
        client, cid, name="Leverandør Sør AS", party_type="leverandor", orgnr=SUPPLIER_ORGNR_B
    )

    bill1 = _supplier_invoice(
        client, cid, party_id=sup_a["id"], invoice_number="F-101", gross_amount="1250.00"
    )
    bill2 = _supplier_invoice(
        client, cid, party_id=sup_b["id"], invoice_number="F-202", gross_amount="3000.00"
    )

    xml = _camt053(
        [
            {
                "amount": "3250.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-19",
                "counterparty": "Samlebetaling leverandører",
                "remittance": "F-101 og del av F-202",
            }
        ],
        stmt_id="2026-03-MULTI-SUP",
    )
    _import(client, cid, xml)
    (bank_line,) = _lines(client, cid, status="uavstemt")

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{bank_line['id']}/flere-fakturaer",
        json={
            "supplier_allocations": [
                {"supplier_invoice_id": bill1["id"], "amount": "1250.00"},
                {"supplier_invoice_id": bill2["id"], "amount": "2000.00"},
            ]
        },
    )
    assert res.status_code == 201, res.text
    voucher_id = res.json()["voucher_id"]
    assert res.json()["match_kind"] == "opprettet"

    # Both supplier invoices reflect their exact state.
    s1 = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{bill1['id']}").json()
    s2 = client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{bill2['id']}").json()
    assert s1["payment_state"] == "betalt"
    assert s1["outstanding"] == "0.00"
    assert s2["payment_state"] == "delvis_betalt"
    assert s2["paid_amount"] == "2000.00"
    assert s2["outstanding"] == "1000.00"

    # Cashflow summary describes the payment voucher with zero VAT.
    entries = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    pay_voucher = next(e for e in entries if e["id"] == voucher_id)
    assert pay_voucher["gross_amount"] == "3250.00"
    assert pay_voucher["net_amount"] == "3250.00"
    assert pay_voucher["vat_amount"] == "0.00"
    assert pay_voucher["direction"] == "ut"

    # Supplier subledger (2400) reconciles to the exact øre!
    sub = client.get(
        f"/api/v1/companies/{cid}/regnskap/reskontro",
        params={"type": "leverandor", "per": f"{YEAR}-03-31"},
    ).json()
    assert sub["reconciles"] is True
    assert sub["unallocated_balance"] == "0.00"
    assert sub["control_account_balance"] == "1000.00"
    by_supplier = {p["name"]: p["closing_balance"] for p in sub["parties"]}
    assert by_supplier == {"Leverandør Nord AS": "0.00", "Leverandør Sør AS": "1000.00"}

    # Reversing the single voucher reopens both bills cleanly.
    rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{voucher_id}/reversal")
    assert rev.status_code == 201, rev.text
    assert (
        client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{bill1['id']}").json()[
            "outstanding"
        ]
        == "1250.00"
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/leverandorfakturaer/{bill2['id']}").json()[
            "outstanding"
        ]
        == "3000.00"
    )


# --- 3. Bank-line-to-composite split (farm settlements & payout fees) -----------------


def test_split_bank_line_into_farm_milk_settlement_composite_entry(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]
    enable = write(client, "PUT", f"/api/v1/companies/{cid}/landbruk", json={"enabled": True})
    assert enable.status_code == 200, enable.text

    tine = _party(client, cid, name="Tine SA", party_type="kunde")
    milk_dim = _dimension_value(
        client, cid, code="DRIFT", desc="Driftsgren", val_code="6110", val_desc="Melkeproduksjon"
    )

    xml = _camt053(
        [
            {
                "amount": "6800.00",
                "direction": "CRDT",
                "booking_date": f"{YEAR}-03-20",
                "counterparty": "Tine SA",
                "remittance": "Melkeoppgjør mars",
            }
        ],
        stmt_id="2026-03-TINE",
    )
    _import(client, cid, xml)
    (bank_line,) = _lines(client, cid, status="uavstemt")

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{bank_line['id']}/sammensatt",
        json={
            "description": "Tine melkeoppgjør mars",
            "party_id": tine["id"],
            "lines": [
                {
                    "type_code": "landbruk_melk",
                    "direction": "inn",
                    "gross_amount": "12500.00",
                    "dimension_value_ids": [milk_dim],
                },
                {
                    "type_code": "landbruk_trekk_avgift",
                    "direction": "ut",
                    "gross_amount": "100.00",
                    "dimension_value_ids": [milk_dim],
                },
                {
                    "type_code": "landbruk_trekk_andel",
                    "direction": "ut",
                    "gross_amount": "600.00",
                },
                {
                    "type_code": "landbruk_kraftfor",
                    "direction": "ut",
                    "gross_amount": "5000.00",
                    "dimension_value_ids": [milk_dim],
                },
            ],
        },
    )
    assert res.status_code == 201, res.text
    matched = res.json()
    assert matched["match_kind"] == "opprettet"
    voucher_id = matched["voucher_id"]

    entries = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    entry = next(e for e in entries if e["id"] == voucher_id)
    assert entry["type_code"] == "sammensatt"
    assert entry["occurred_on"] == f"{YEAR}-03-20"
    assert entry["direction"] == "inn"
    assert entry["gross_amount"] == "6800.00"
    assert entry["vat_amount"] == "1480.00"
    assert entry["net_amount"] == "5320.00"
    assert entry["party_id"] == tine["id"]
    assert len(entry["parts"]) == 4
    assert entry["parts"][0]["dimension_value_ids"] == [milk_dim]


def test_split_bank_line_into_vipps_payout_less_fee_and_refusals(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]

    xml = _camt053(
        [
            {
                "amount": "1228.12",
                "direction": "CRDT",
                "booking_date": f"{YEAR}-03-22",
                "counterparty": "Vipps AS",
                "remittance": "Oppgjør #9941",
            }
        ],
        stmt_id="2026-03-VIPPS",
    )
    _import(client, cid, xml)
    (line,) = _lines(client, cid, status="uavstemt")

    # Off by 1 øre -> 422 bank_match_mismatch.
    off = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line['id']}/sammensatt",
        json={
            "description": "Vipps oppgjør",
            "lines": [
                {"type_code": "salg_hoy_sats", "gross_amount": "1250.00"},
                {"type_code": "bankgebyr", "gross_amount": "21.87"},
            ],
        },
    )
    assert off.status_code == 422
    assert off.json()["code"] == "bank_match_mismatch"

    # Line direction contradicting category direction -> 422.
    bad_dir = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line['id']}/sammensatt",
        json={
            "description": "Vipps oppgjør",
            "lines": [
                {"type_code": "salg_hoy_sats", "direction": "ut", "gross_amount": "1250.00"},
                {"type_code": "bankgebyr", "direction": "ut", "gross_amount": "21.88"},
            ],
        },
    )
    assert bad_dir.status_code == 422

    # Disabled farm segment -> 409.
    no_farm = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line['id']}/sammensatt",
        json={
            "description": "Melk uten landbruk",
            "lines": [
                {"type_code": "landbruk_melk", "gross_amount": "1250.00"},
                {"type_code": "bankgebyr", "gross_amount": "21.88"},
            ],
        },
    )
    assert no_farm.status_code == 409

    # Valid Vipps payout less fee posts and reconciles atomically.
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line['id']}/sammensatt",
        json={
            "description": "Vipps oppgjør #9941",
            "lines": [
                {"type_code": "salg_hoy_sats", "direction": "inn", "gross_amount": "1250.00"},
                {"type_code": "bankgebyr", "direction": "ut", "gross_amount": "21.88"},
            ],
        },
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["match_kind"] == "opprettet"

    # Splitting an already-matched line -> 409.
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{line['id']}/sammensatt",
        json={
            "description": "Vipps igjen",
            "lines": [
                {"type_code": "salg_hoy_sats", "gross_amount": "1250.00"},
                {"type_code": "bankgebyr", "gross_amount": "21.88"},
            ],
        },
    )
    assert again.status_code == 409


# --- 4. Period locks, agent key approvals, and GDPR erasure ---------------------------


def test_period_lock_blocks_bank_rule_multi_match_and_composite_posting(
    client: TestClient,
) -> None:
    company = _company(client)
    cid = company["id"]
    cust = _party(client, cid, name="Kunde AS", party_type="kunde")
    inv = _issued_customer_invoice(
        client, cid, buyer_name="Kunde AS", party_id=cust["id"], net_amount="1000.00"
    )
    rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Gebyr",
            "direction": "ut",
            "match_text": "gebyr",
            "type_code": "bankgebyr",
        },
    ).json()

    xml = _camt053(
        [
            {
                "amount": "49.00",
                "direction": "DBIT",
                "booking_date": f"{YEAR}-03-10",
                "remittance": "Månedsgebyr",
            },
            {
                "amount": "1000.00",
                "direction": "CRDT",
                "booking_date": f"{YEAR}-03-12",
                "remittance": "Innbetaling",
            },
        ],
        stmt_id="2026-03-LOCKED",
    )
    _import(client, cid, xml)
    lines = _lines(client, cid)
    fee_line = next(ln for ln in lines if ln["amount"] == "49.00")
    in_line = next(ln for ln in lines if ln["amount"] == "1000.00")

    # Lock March 2026.
    lock = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": YEAR, "maaned": 3, "notat": "Lukket mars"},
    )
    assert lock.status_code == 200, lock.text

    # 1. Single bank rule apply -> 409 period_locked.
    r1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{fee_line['id']}/bokfor-regel",
        json={"rule_id": rule["id"]},
    )
    assert r1.status_code == 409
    assert r1.json()["code"] == "period_locked"

    # 2. Batch rule apply -> 409 period_locked.
    r2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler/bokfor-forslag",
        json={"items": [{"line_id": fee_line["id"], "rule_id": rule["id"]}]},
    )
    assert r2.status_code == 409
    assert r2.json()["code"] == "period_locked"

    # 3. 1-to-many invoice settlement -> 409 period_locked.
    r3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{in_line['id']}/flere-fakturaer",
        json={"allocations": [{"document_id": inv["id"], "amount": "1000.00"}]},
    )
    assert r3.status_code == 409
    assert r3.json()["code"] == "period_locked"

    # 4. Bank-line-to-composite split -> 409 period_locked.
    r4 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{in_line['id']}/sammensatt",
        json={
            "description": "Oppgjør i låst måned",
            "lines": [
                {"type_code": "salg_hoy_sats", "gross_amount": "1020.00"},
                {"type_code": "bankgebyr", "gross_amount": "20.00"},
            ],
        },
    )
    assert r4.status_code == 409
    assert r4.json()["code"] == "period_locked"


def test_agent_key_approval_and_gdpr_erasure_for_bank_rules(client: TestClient) -> None:
    company = _company(client)
    cid = company["id"]
    _import(client, cid, MARCH)
    fee_line = next(ln for ln in _lines(client, cid) if ln["amount"] == "49.00")

    rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Kontohold test",
            "direction": "ut",
            "match_text": "kontohold",
            "type_code": "bankgebyr",
        },
    ).json()

    # Agent key requiring approval on write and post gets 202 approval_pending
    # with a clear Norwegian summary describing the rule or bank line.
    ask_hdr = agent_header(client, cid, scopes=("read",), approval_scopes=("write", "post"))

    held_patch = client.patch(
        f"/api/v1/companies/{cid}/bank/regler/{rule['id']}",
        json={"name": "Nytt navn"},
        headers=ask_hdr,
    )
    assert held_patch.status_code == 202, held_patch.text
    assert held_patch.json()["code"] == "approval_pending"
    shown = client.get(
        f"/api/v1/companies/{cid}/godkjenninger/{held_patch.json()['approval_id']}"
    ).json()
    assert any("Kontohold test" in target for target in shown["target"])

    held_apply = client.post(
        f"/api/v1/companies/{cid}/bank/linjer/{fee_line['id']}/bokfor-regel",
        json={"rule_id": rule["id"]},
        headers=ask_hdr,
    )
    assert held_apply.status_code == 202
    assert held_apply.json()["code"] == "approval_pending"

    held_multi = client.post(
        f"/api/v1/companies/{cid}/bank/linjer/{fee_line['id']}/flere-fakturaer",
        json={"supplier_allocations": [{"supplier_invoice_id": 1, "amount": "49.00"}]},
        headers=ask_hdr,
    )
    assert held_multi.status_code == 202

    held_comp = client.post(
        f"/api/v1/companies/{cid}/bank/linjer/{fee_line['id']}/sammensatt",
        json={
            "description": "Oppgjør",
            "lines": [
                {"type_code": "bankgebyr", "gross_amount": "25.00"},
                {"type_code": "bankgebyr", "gross_amount": "24.00"},
            ],
        },
        headers=ask_hdr,
    )
    assert held_comp.status_code == 202

    # GDPR erasure: a second member who created a BankRule (and posted no books)
    # can erase their account cleanly without triggering a tombstone.
    join_company(client, cid, email="regelmaker@example.no", role="member")
    member_rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/regler",
        json={
            "name": "Medlemsregel",
            "direction": "ut",
            "match_text": "gebyr",
            "type_code": "bankgebyr",
        },
    )
    assert member_rule.status_code == 201, member_rule.text

    plan = client.get("/api/v1/account/erasure").json()
    assert plan["blocked"] is False
    assert plan["keeps_name"] is False

    erased = write(client, "POST", "/api/v1/account/erasure", json={"password": PASSWORD})
    assert erased.status_code == 204, erased.text

    # Owner still sees the bank rule intact with created_by detached.
    write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "kari@example.no", "password": PASSWORD},
    )
    rules_after = client.get(f"/api/v1/companies/{cid}/bank/regler").json()
    assert any(r["name"] == "Medlemsregel" for r in rules_after)
