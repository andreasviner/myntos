"""End-to-end regression tests for accounting, ledger, inventory, inbox, and CRM fixes.

Covers:
1. Reversing a moved invoice payment from the cash-flow register after single
   and chained ``endre-dato`` redates unwinds the whole settlement chain.
2. Customer payment booked to bank sub-account ``1921`` displays the real
   account and NOK amount on the invoice instead of empty account and 0.00 kr.
3. Inventory written down to 0 kr stays 0 kr in both stock overview and
   warehouse transfers (weighted average and FIFO).
4. Mottak e-mail/uploaded documents and Peppol incoming EHFs can be viewed,
   reopened, and booked again after their voucher (cash-flow or supplier
   invoice) is reversed, while edited-and-standing cash-flow vouchers stay booked.
5. Period locking (``lock_month``, ``lock_up_to``, ``unlock_month``) acquires
   ``SELECT ... FOR UPDATE`` on ``FinancialYear`` to serialize with postings.
6. Quote-to-invoice conversion locks ``Quote`` with ``SELECT ... FOR UPDATE``.
7. Corporate card transaction (firmakort) matched to a voucher immediately
   returns to ``uavstemt`` when that voucher is reversed, and can be re-matched
   or 1-click booked.
8. Reopening a won/lost CRM deal resets ``probability_percent`` to the target
   open stage's default instead of keeping 100 % or 0 %.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import ORMExecuteState, Session

from myntos.core.clock import oslo_today
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import PAYMENT_REALLOCATION_VOUCHER_TYPE, RECEIVABLES_ACCOUNT
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    FinancialYear,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO
from myntos.domain.tilbud.models import Quote
from tests.conftest import insert_incoming_ehf, register, write
from tests.test_cashflow_api import create_company, record
from tests.test_faktura_api import create_draft, issue, signed_in_company
from tests.test_kontoplan import in_app
from tests.test_lager import _create_product

THIS_YEAR = oslo_today().year
TODAY = oslo_today()
PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"

_SAMPLE_EHF_XML = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"'
    b' xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"'
    b' xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
    b"<cbc:ID>EHF-REBOOK-1</cbc:ID>"
    b"<cbc:IssueDate>__DATE__</cbc:IssueDate>"
    b"<cbc:DueDate>__DATE__</cbc:DueDate>"
    b"<cbc:DocumentCurrencyCode>NOK</cbc:DocumentCurrencyCode>"
    b"<cac:AccountingSupplierParty><cac:Party>"
    b'<cbc:EndpointID schemeID="0192">915933149</cbc:EndpointID>'
    b"<cac:PartyLegalEntity>"
    b"<cbc:RegistrationName>Rebook Leverandor AS</cbc:RegistrationName>"
    b'<cbc:CompanyID schemeID="0192">915933149</cbc:CompanyID>'
    b"</cac:PartyLegalEntity>"
    b"</cac:Party></cac:AccountingSupplierParty>"
    b'<cac:TaxTotal><cbc:TaxAmount currencyID="NOK">250.00</cbc:TaxAmount>'
    b"<cac:TaxSubtotal>"
    b'<cbc:TaxableAmount currencyID="NOK">1000.00</cbc:TaxableAmount>'
    b'<cbc:TaxAmount currencyID="NOK">250.00</cbc:TaxAmount>'
    b"<cac:TaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>25</cbc:Percent>"
    b"<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:TaxCategory>"
    b"</cac:TaxSubtotal></cac:TaxTotal>"
    b"<cac:LegalMonetaryTotal>"
    b'<cbc:LineExtensionAmount currencyID="NOK">1000.00</cbc:LineExtensionAmount>'
    b'<cbc:TaxExclusiveAmount currencyID="NOK">1000.00</cbc:TaxExclusiveAmount>'
    b'<cbc:TaxInclusiveAmount currencyID="NOK">1250.00</cbc:TaxInclusiveAmount>'
    b'<cbc:PayableAmount currencyID="NOK">1250.00</cbc:PayableAmount>'
    b"</cac:LegalMonetaryTotal>"
    b"<cac:InvoiceLine><cbc:ID>1</cbc:ID>"
    b'<cbc:InvoicedQuantity unitCode="EA">1</cbc:InvoicedQuantity>'
    b'<cbc:LineExtensionAmount currencyID="NOK">1000.00</cbc:LineExtensionAmount>'
    b"<cac:Item><cbc:Name>Kontorutstyr</cbc:Name>"
    b"<cac:ClassifiedTaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>25</cbc:Percent>"
    b"<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:ClassifiedTaxCategory></cac:Item>"
    b'<cac:Price><cbc:PriceAmount currencyID="NOK">1000.00</cbc:PriceAmount></cac:Price>'
    b"</cac:InvoiceLine></Invoice>"
)


def _trial_balance(client: TestClient, cid: int, year: int) -> dict[str, Decimal]:
    resp = client.get(
        f"/api/v1/companies/{cid}/regnskap/saldobalanse",
        params={"fra": f"{year}-01-01", "til": f"{year}-12-31"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["totals"]["balanced"] is True
    return {row["account_number"]: Decimal(row["closing_balance"]) for row in body["rows"]}


def _company_with_customer(client: TestClient, *, email: str) -> tuple[int, int]:
    co = signed_in_company(client, email=email)
    cid = int(co["id"])
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Kunde AS",
            "orgnr": "915933149",
            "address_line": "Storgata 1",
            "postal_code": "0150",
            "city": "Oslo",
            "is_business": True,
        },
    )
    assert party.status_code == 201, party.text
    return cid, int(party.json()["id"])


# --- 1. Cash-flow register reversal of a moved invoice payment -------------------------


def test_cashflow_reversal_of_moved_invoice_payment_unwinds_whole_chain(
    client: TestClient,
) -> None:
    """Reversing a moved payment from the register reopens the replacement invoice cleanly."""
    cid, party_id = _company_with_customer(client, email="cf-redate-rev@firma.no")

    # 1. Issue Invoice A and pay it in full.
    draft_a = create_draft(client, cid, party_id=party_id)
    inv_a = issue(client, cid, draft_a["id"]).json()
    payable = Decimal(inv_a["outstanding"])
    paid_on = TODAY.isoformat()
    pay = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_a['id']}/innbetalinger",
        json={"paid_on": paid_on, "amount": str(payable), "payment_method": "bank"},
    )
    assert pay.status_code == 201, pay.text
    orig_payment_voucher_id = pay.json()["payments"][0]["voucher_id"]

    # 2. Redate Invoice A -> Credit Note + Replacement Invoice B, then redate B -> C.
    d1 = date(THIS_YEAR, 3, 10)
    if d1.isoformat() == inv_a["issue_date"]:
        d1 = d1 - timedelta(days=5)
    d2 = d1 + timedelta(days=2)
    redate_1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_a['id']}/endre-dato",
        json={"issue_date": d1.isoformat()},
    )
    assert redate_1.status_code == 201, redate_1.text
    inv_b_id = redate_1.json()["replacement"]["id"]

    redate_2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_b_id}/endre-dato",
        json={"issue_date": d2.isoformat()},
    )
    assert redate_2.status_code == 201, redate_2.text
    inv_c_id = redate_2.json()["replacement"]["id"]

    # Sanity: C is currently paid via the reallocated payment chain.
    inv_c_before = client.get(f"/api/v1/companies/{cid}/faktura/{inv_c_id}").json()
    assert inv_c_before["payment_state"] == "betalt"
    assert inv_c_before["outstanding"] == "0.00"

    # 3. Reverse the original bank payment from the cash-flow register!
    cf_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{orig_payment_voucher_id}/reversal",
    )
    assert cf_rev.status_code == 201, cf_rev.text
    assert cf_rev.json()["is_reversal"] is True
    cf_entries = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    orig_entry = next(e for e in cf_entries if e["id"] == orig_payment_voucher_id)
    assert orig_entry["reversed_by_id"] == cf_rev.json()["id"]

    # 4. Replacement Invoice C must now be completely open (unpaid), and old invoices
    #    A and B must remain cleanly credited with 0.00 paid and 0.00 outstanding!
    inv_c_after = client.get(f"/api/v1/companies/{cid}/faktura/{inv_c_id}").json()
    assert inv_c_after["payment_state"] == "ubetalt"
    assert inv_c_after["paid_amount"] == "0.00"
    assert Decimal(inv_c_after["outstanding"]) == payable
    assert inv_c_after["payments"] == []

    for old_id in (inv_a["id"], inv_b_id):
        old_doc = client.get(f"/api/v1/companies/{cid}/faktura/{old_id}").json()
        assert old_doc["payment_state"] == "kreditert"
        assert old_doc["paid_amount"] == "0.00"
        assert old_doc["outstanding"] == "0.00"

    # 5. Trial balance must show 1920 == 0.00 and 1500 == Invoice C's payable.
    tb = _trial_balance(client, cid, THIS_YEAR)
    assert tb.get("1920", ZERO) == ZERO
    assert tb["1500"] == payable

    # 6. Verify both reallocation vouchers were reversed alongside the bank payment.
    async def _count_unreversed_reallocs(db: AsyncSession) -> int:
        rows = list(
            await db.scalars(
                select(Transaction).where(
                    Transaction.voucher_type == PAYMENT_REALLOCATION_VOUCHER_TYPE,
                    Transaction.reverses_transaction_pk.is_(None),
                )
            )
        )
        rev_targets = set(
            await db.scalars(
                select(Transaction.reverses_transaction_pk).where(
                    Transaction.reverses_transaction_pk.is_not(None)
                )
            )
        )
        return sum(1 for row in rows if row.id not in rev_targets)

    assert in_app(client, _count_unreversed_reallocs) == 0

    # 7. Reversing the original cash-flow payment again returns 409 already_reversed.
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow/{orig_payment_voucher_id}/reversal",
    )
    assert again.status_code == 409
    assert again.json()["code"] == "already_reversed"


# --- 2. Customer payment into bank sub-account 1921 display ----------------------------


def test_customer_payment_into_1921_displays_account_and_amount_on_invoice(
    client: TestClient,
) -> None:
    """Customer payment settled into 1921 shows payment_account='1921' and real paid_nok."""
    cid, party_id = _company_with_customer(client, email="bank1921@firma.no")
    draft = create_draft(client, cid, party_id=party_id)
    inv = issue(client, cid, draft["id"]).json()
    payable = Decimal(inv["outstanding"])

    async def _book_1921_payment(db: AsyncSession) -> None:
        company = await db.scalar(select(Company).where(Company.id == cid))
        assert company is not None
        acct_1921 = await kontoplan.create_account(
            db,
            company=company,
            number="1921",
            description="Driftskonto 2",
            account_type=AccountType.EIENDEL,
        )
        acct_1921.is_bank_account = True
        acct_1500 = await db.scalar(
            select(Account).where(
                Account.company_id == cid, Account.account_number == RECEIVABLES_ACCOUNT
            )
        )
        assert acct_1500 is not None
        fy = await ledger_service.ensure_financial_year(db, company, THIS_YEAR, on=TODAY)
        journal = await ledger_service._cash_journal(db, company)
        tx = Transaction(
            journal_id=journal.id,
            transaction_id=await ledger_service._next_voucher_number(db, journal.id, fy.year),
            financial_year=fy.year,
            period=TODAY.month,
            transaction_date=TODAY,
            gl_posting_date=TODAY,
            description="Kundeinnbetaling til 1921",
            voucher_type="innbetaling_faktura",
        )
        tx.lines = ledger_service._numbered(
            [
                TransactionLine(
                    account=acct_1921,
                    description="Innbetaling 1921",
                    debit=payable,
                    credit=ZERO,
                ),
                TransactionLine(
                    account=acct_1500,
                    party_id=party_id,
                    description="Oppgjør faktura",
                    debit=ZERO,
                    credit=payable,
                    settles_document_pk=inv["id"],
                ),
            ]
        )
        posting.post(tx)
        db.add(tx)

    in_app(client, _book_1921_payment)

    detail = client.get(f"/api/v1/companies/{cid}/faktura/{inv['id']}").json()
    assert detail["payment_state"] == "betalt"
    assert len(detail["payments"]) == 1
    payment = detail["payments"][0]
    assert payment["payment_account"] == "1921"
    assert Decimal(payment["paid_nok"]) == payable
    assert Decimal(payment["amount"]) == payable


# --- 3. Stock written down to 0 kr stays 0 kr in overview and transfers ----------------


@pytest.mark.parametrize("method", ["vektet_snitt", "fifo"])
def test_lager_zero_kr_writedown_persists_in_overview_and_transfers(
    client: TestClient, method: str
) -> None:
    """10 units @ 100 kr written down to 0 kr stay 0 kr in overview and after transfer."""
    session = register(client, f"lager-zero-{method}@firma.no", full_name="Lager Sjef")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, name=f"Nullverdi {method} AS")["id"]
    prod = _create_product(
        client, cid, name="Utgått vare", unit_price="200.00", cost_price="100.00"
    )

    wh_a = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/lagre",
        json={"code": "A", "name": "Hovedlager"},
    ).json()
    wh_b = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/lagre",
        json={"code": "B", "name": "Filial B"},
    ).json()
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lager/innstillinger/{prod['id']}",
            json={"track_stock": True, "valuation_method": method},
        ).status_code
        == 200
    )

    # Receive 10 units @ 100 kr on Warehouse A (= 1 000 kr).
    m_in = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/bevegelser",
        json={
            "warehouse_id": wh_a["id"],
            "product_id": prod["id"],
            "movement_kind": "mottak",
            "quantity_delta": "10.000",
            "unit_cost": "100.00",
            "moved_on": f"{THIS_YEAR}-03-01",
            "reference": "Inngang 10 stk",
        },
    )
    assert m_in.status_code == 201, m_in.text

    # Write down all 10 units to 0.00 kr via stocktake unit_cost_override.
    st = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/varetelling",
        json={
            "warehouse_id": wh_a["id"],
            "counted_on": f"{THIS_YEAR}-03-10",
            "reference": "Ukurans nedskrivning til 0",
            "post_to_ledger": False,
            "items": [
                {
                    "product_id": prod["id"],
                    "counted_qty": "10.000",
                    "unit_cost_override": "0.00",
                }
            ],
        },
    )
    assert st.status_code == 201, st.text
    assert st.json()["total_counted_value_nok"] == "0.00"

    # Live stock overview must show 0.00 kr (NOT revert to 1 000.00 kr!).
    ov1 = client.get(f"/api/v1/companies/{cid}/lager/oversikt").json()
    assert ov1["total_inventory_value_nok"] == "0.00"
    assert ov1["rows"][0]["on_hand_qty"] == "10.000"
    assert ov1["rows"][0]["unit_cost"] == "0.00"
    assert ov1["rows"][0]["inventory_value_nok"] == "0.00"

    # Transfer 4 written-down units from Warehouse A to empty Warehouse B.
    tr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lager/overforing",
        json={
            "from_warehouse_id": wh_a["id"],
            "to_warehouse_id": wh_b["id"],
            "product_id": prod["id"],
            "quantity": "4.000",
            "moved_on": f"{THIS_YEAR}-03-15",
            "reference": "Flytt ukurante varer",
        },
    )
    assert tr.status_code == 201, tr.text
    tr_body = tr.json()
    assert tr_body["outgoing"]["unit_cost"] == "0.00"
    assert tr_body["incoming"]["unit_cost"] == "0.00"

    # Overview across BOTH warehouses must remain 0.00 kr (6 on A, 4 on B).
    ov2 = client.get(f"/api/v1/companies/{cid}/lager/oversikt").json()
    assert ov2["total_inventory_value_nok"] == "0.00"
    by_wh = {row["warehouse_id"]: row for row in ov2["rows"]}
    assert by_wh[wh_a["id"]]["on_hand_qty"] == "6.000"
    assert by_wh[wh_a["id"]]["inventory_value_nok"] == "0.00"
    assert by_wh[wh_b["id"]]["on_hand_qty"] == "4.000"
    assert by_wh[wh_b["id"]]["unit_cost"] == "0.00"
    assert by_wh[wh_b["id"]]["inventory_value_nok"] == "0.00"


# --- 4. Inbox invoices (Mottak + Peppol) reopen & re-book after voucher reversal -------


def test_mottak_and_peppol_inbox_items_can_be_rebooked_after_voucher_reversal(
    client: TestClient,
) -> None:
    """Reversing a booked Mottak or Peppol voucher allows reopening and booking again."""
    session = register(client, "inbox-rebook@firma.no", full_name="Innboks Ansvarlig")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, name="Innboks Rebook AS", vat_registered=True)["id"]
    today_iso = TODAY.isoformat()

    # --- A. Mottak uploaded receipt booked as cash-flow, edited (stays booked), then reversed ---
    up = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/last-opp",
        files=[("files", ("kvittering.pdf", PDF_BYTES, "application/pdf"))],
    )
    assert up.status_code == 201, up.text
    mail_id = up.json()[0]["id"]

    booked_mail = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/bokfor",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": today_iso,
            "gross_amount": "500.00",
            "description": "Kontorpapir første forsøk",
        },
    )
    assert booked_mail.status_code == 201, booked_mail.text
    mail_v1 = booked_mail.json()["voucher_id"]
    assert booked_mail.json()["status"] == "bokfort"

    # Editing via PUT /cashflow/{id} creates reversal + standing replacement -> stays bokfort!
    edited = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/cashflow/{mail_v1}",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": today_iso,
            "gross_amount": "550.00",
            "description": "Kontorpapir korrigert",
        },
    )
    assert edited.status_code == 201, edited.text
    mail_v2 = edited.json()["id"]
    still_booked = client.get(f"/api/v1/companies/{cid}/mottak/epost/{mail_id}").json()
    assert still_booked["status"] == "bokfort"
    rebook_blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/bokfor",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": today_iso,
            "gross_amount": "550.00",
        },
    )
    assert rebook_blocked.status_code == 409

    # Now reverse the standing replacement V2 -> Mottak doc becomes unbooked & re-bookable!
    rev_v2 = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{mail_v2}/reversal")
    assert rev_v2.status_code == 201, rev_v2.text

    detail_unbooked = client.get(f"/api/v1/companies/{cid}/mottak/epost/{mail_id}").json()
    assert detail_unbooked["status"] == "ny"
    assert detail_unbooked["voucher_id"] is None

    ny_list = client.get(f"/api/v1/companies/{cid}/mottak/epost", params={"status": "ny"}).json()
    assert any(item["id"] == mail_id and item["status"] == "ny" for item in ny_list)
    bokfort_list = client.get(
        f"/api/v1/companies/{cid}/mottak/epost", params={"status": "bokfort"}
    ).json()
    assert all(item["id"] != mail_id for item in bokfort_list)

    counts = client.get(f"/api/v1/companies/{cid}/mottak/antall").json()
    assert counts["epost"] == 1
    assert counts["epost_bokfort"] == 0

    # Explicit reopen also succeeds and clears the persisted link.
    reopened = write(client, "POST", f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/gjenapne")
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["status"] == "ny"

    # Re-booking succeeds with a brand-new voucher!
    rebooked_mail = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mottak/epost/{mail_id}/bokfor",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": today_iso,
            "gross_amount": "600.00",
            "description": "Kontorpapir bokført på nytt",
        },
    )
    assert rebooked_mail.status_code == 201, rebooked_mail.text
    assert rebooked_mail.json()["status"] == "bokfort"
    assert rebooked_mail.json()["voucher_id"] not in (mail_v1, mail_v2)

    # --- B. Peppol incoming EHF booked as supplier invoice (2400) -> reversed -> re-booked ---
    ehf_xml = _SAMPLE_EHF_XML.replace(b"__DATE__", today_iso.encode("ascii"))
    ehf_id = insert_incoming_ehf(
        client,
        cid,
        raw_xml=ehf_xml,
        transmission_id="rebook-ehf-001",
    )

    booked_ehf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{ehf_id}/bokfor",
        json={
            "type_code": "kontorrekvisita",
            "as_supplier_invoice": True,
            "create_supplier": True,
        },
    )
    assert booked_ehf.status_code == 201, booked_ehf.text
    ap_id = booked_ehf.json()["supplier_invoice_id"]
    ehf_v1 = booked_ehf.json()["voucher_id"]
    assert ap_id is not None

    # Reverse the supplier invoice via leverandorfakturaer reversal endpoint.
    rev_ap = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{ap_id}/reversering",
    )
    assert rev_ap.status_code == 201, rev_ap.text

    # Incoming EHF is now visible as unbooked (`ny`) in detail, list, and counts.
    ehf_detail = client.get(f"/api/v1/companies/{cid}/peppol/innkommende/{ehf_id}").json()
    assert ehf_detail["status"] == "ny"
    assert ehf_detail["voucher_id"] is None

    ehf_ny = client.get(
        f"/api/v1/companies/{cid}/peppol/innkommende", params={"status": "ny"}
    ).json()
    assert any(item["id"] == ehf_id and item["status"] == "ny" for item in ehf_ny)
    ehf_bokfort = client.get(
        f"/api/v1/companies/{cid}/peppol/innkommende", params={"status": "bokfort"}
    ).json()
    assert all(item["id"] != ehf_id for item in ehf_bokfort)

    counts_ehf = client.get(f"/api/v1/companies/{cid}/mottak/antall").json()
    assert counts_ehf["ehf"] == 1

    # Direct re-booking (without even needing to call /gjenapne first) succeeds!
    rebooked_ehf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/peppol/innkommende/{ehf_id}/bokfor",
        json={
            "type_code": "kontorrekvisita",
            "as_supplier_invoice": True,
            "create_supplier": True,
        },
    )
    assert rebooked_ehf.status_code == 201, rebooked_ehf.text
    assert rebooked_ehf.json()["status"] == "bokfort"
    assert rebooked_ehf.json()["voucher_id"] != ehf_v1


# --- 5. Period lock acquires FinancialYear FOR UPDATE ----------------------------------


def test_period_lock_operations_acquire_financial_year_for_update(client: TestClient) -> None:
    """lock_month, lock_up_to, and unlock_month lock FinancialYear FOR UPDATE."""
    session = register(client, "period-lock-forupd@firma.no", full_name="Lås Admin")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, name="Periodelås Lås AS")["id"]

    fy_for_update_hits: list[bool] = []

    def _spy(state: ORMExecuteState) -> None:
        stmt = state.statement
        for_update = getattr(stmt, "_for_update_arg", None)
        if for_update is None:
            return
        entity_classes = {
            getattr(mapper, "class_", None) for mapper in getattr(state, "all_mappers", ())
        }
        if FinancialYear in entity_classes and not for_update.read:
            fy_for_update_hits.append(True)

    event.listen(Session, "do_orm_execute", _spy)
    try:
        # lock_month -> must acquire exclusive FOR UPDATE on FinancialYear.
        res_lock = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas",
            json={"aar": THIS_YEAR, "maaned": 1, "notat": "MVA ferdig"},
        )
        assert res_lock.status_code == 200, res_lock.text
        assert len(fy_for_update_hits) == 1

        # Posting into locked month 1 is rejected with 409 period_locked.
        blocked = record(
            client,
            cid,
            type_code="kontorrekvisita",
            gross_amount="100.00",
            occurred_on=f"{THIS_YEAR}-01-15",
        )
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "period_locked"

        # lock_up_to -> must acquire exclusive FOR UPDATE on FinancialYear.
        res_up_to = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas-til",
            json={"aar": THIS_YEAR, "til_og_med_maaned": 2, "notat": "Termin 1 låst"},
        )
        assert res_up_to.status_code == 200, res_up_to.text
        assert len(fy_for_update_hits) == 2

        # unlock_month -> must acquire exclusive FOR UPDATE on FinancialYear.
        res_unlock = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/periodelas/laas-opp",
            json={"aar": THIS_YEAR, "maaned": 1, "begrunnelse": "Må korrigere bilag"},
        )
        assert res_unlock.status_code == 200, res_unlock.text
        assert len(fy_for_update_hits) == 3
    finally:
        event.remove(Session, "do_orm_execute", _spy)


# --- 6. Quote-to-invoice locks Quote FOR UPDATE ----------------------------------------


def test_quote_convert_to_invoice_locks_quote_for_update(client: TestClient) -> None:
    """convert_to_invoice acquires FOR UPDATE on Quote and refuses double conversion."""
    cid, party_id = _company_with_customer(client, email="quote-lock@firma.no")

    q_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/tilbud",
        json={
            "party_id": party_id,
            "issue_date": TODAY.isoformat(),
            "lines": [
                {
                    "description": "Rådgivning",
                    "quantity": "2",
                    "unit_price": "1500.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert q_resp.status_code == 201, q_resp.text
    quote_id = q_resp.json()["id"]

    quote_for_update_hits: list[bool] = []

    def _spy(state: ORMExecuteState) -> None:
        stmt = state.statement
        for_update = getattr(stmt, "_for_update_arg", None)
        if for_update is None:
            return
        entity_classes = {
            getattr(mapper, "class_", None) for mapper in getattr(state, "all_mappers", ())
        }
        if Quote in entity_classes and not for_update.read:
            quote_for_update_hits.append(True)

    event.listen(Session, "do_orm_execute", _spy)
    try:
        first = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/tilbud/{quote_id}/til-faktura",
            json={},
        )
        assert first.status_code == 201, first.text
        assert len(quote_for_update_hits) == 1

        second = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/tilbud/{quote_id}/til-faktura",
            json={},
        )
        assert second.status_code == 409
        assert second.json()["code"] == "quote_already_invoiced"
        assert len(quote_for_update_hits) == 2
    finally:
        event.remove(Session, "do_orm_execute", _spy)

    # Exactly one draft invoice exists.
    drafts = client.get(f"/api/v1/companies/{cid}/faktura").json()
    assert len(drafts) == 1


# --- 7. Firmakort matched card tx unmatches when its voucher is reversed ---------------


def test_firmakort_card_tx_returns_to_uavstemt_when_matched_voucher_is_reversed(
    client: TestClient,
) -> None:
    """Reversing a voucher matched to a card tx restores the card tx to uavstemt."""
    session = register(client, "kort-rev-match@firma.no", full_name="Kort Ansvarlig")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, name="Kort Revers AS", vat_registered=True)["id"]

    card = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort",
        json={
            "card_name": "Eurocard Drift",
            "last_four": "4321",
            "issuer": "eurocard",
            "holder_name": "Kari Kort",
        },
    )
    assert card.status_code == 201, card.text
    card_id = card.json()["id"]

    csv_text = (
        "Eurocard Bedrift - Kontoutskrift\r\n"
        "Kjøpsdato;Brukersted;Spesifikasjon;Utenlandsk beløp;Valuta;Beløp NOK\r\n"
        f"12.02.{THIS_YEAR};Posten;Porto pakke;;NOK;250,00\r\n"
    )
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/importer",
        files={"file": ("utskrift.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    assert imp.status_code == 201, imp.text
    card_tx_id = imp.json()["transactions"][0]["id"]

    # Book a cash-flow voucher and match the card transaction to it.
    v1 = record(
        client,
        cid,
        type_code="kontorrekvisita",
        gross_amount="250.00",
        occurred_on=f"{THIS_YEAR}-02-12",
        description="Porto pakke",
    )
    assert v1.status_code == 201, v1.text
    v1_id = v1.json()["id"]

    matched = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{card_tx_id}/match",
        json={"voucher_id": v1_id, "receipt_received": True},
    )
    assert matched.status_code == 200, matched.text
    assert matched.json()["status"] == "matchet"
    assert matched.json()["matched_transaction_pk"] == v1_id

    # Reverse the matched voucher from the cash-flow register!
    rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{v1_id}/reversal")
    assert rev.status_code == 201, rev.text

    # Card transaction must now show as uavstemt across listing, filters, cards, and summary!
    all_txs = client.get(f"/api/v1/companies/{cid}/firmakort/transaksjoner").json()["transactions"]
    assert len(all_txs) == 1
    assert all_txs[0]["status"] == "uavstemt"
    assert all_txs[0]["matched_transaction_pk"] is None
    assert all_txs[0]["voucher_no"] is None

    unrec_txs = client.get(
        f"/api/v1/companies/{cid}/firmakort/transaksjoner", params={"status": "uavstemt"}
    ).json()["transactions"]
    assert [t["id"] for t in unrec_txs] == [card_tx_id]

    matched_txs = client.get(
        f"/api/v1/companies/{cid}/firmakort/transaksjoner", params={"status": "matchet"}
    ).json()["transactions"]
    assert matched_txs == []

    summary = client.get(f"/api/v1/companies/{cid}/firmakort/sammendrag").json()
    assert summary["unreconciled_count"] == 1
    assert summary["matched_count"] == 0

    cards_list = client.get(f"/api/v1/companies/{cid}/firmakort/kort").json()["cards"]
    assert cards_list[0]["unreconciled_count"] == 1

    # Card transaction can now be re-matched to a replacement voucher cleanly!
    v2 = record(
        client,
        cid,
        type_code="kontorrekvisita",
        gross_amount="250.00",
        occurred_on=f"{THIS_YEAR}-02-12",
        description="Porto pakke riktig bilag",
    )
    assert v2.status_code == 201, v2.text
    rematched = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{card_tx_id}/match",
        json={"voucher_id": v2.json()["id"], "receipt_received": True},
    )
    assert rematched.status_code == 200, rematched.text
    assert rematched.json()["status"] == "matchet"
    assert rematched.json()["matched_transaction_pk"] == v2.json()["id"]


# --- 8. Reopened CRM deals reset probability_percent to stage default ------------------


def test_crm_reopened_deals_reset_probability_to_target_stage_default(
    client: TestClient,
) -> None:
    """Reopening a won (100%) or lost (0%) CRM deal resets probability to stage default."""
    session = register(client, "crm-reopen@firma.no", full_name="Salgssjef")
    org_id = session["memberships"][0]["organization_id"]
    cid = create_company(client, org_id, name="Salg Pipeline AS")["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/crm/muligheter",
        json={"title": "Stor avtale", "stage": "ny", "value_nok": "100000.00"},
    )
    assert created.status_code == 201, created.text
    deal_id = created.json()["id"]
    assert created.json()["probability_percent"] == 20

    # Win deal -> 100 %, then reopen to forhandling -> 75 % (not 100 %!).
    won = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/crm/muligheter/{deal_id}",
        json={"stage": "vunnet"},
    )
    assert won.status_code == 200
    assert won.json()["probability_percent"] == 100

    reopened_won = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/crm/muligheter/{deal_id}",
        json={"stage": "forhandling"},
    )
    assert reopened_won.status_code == 200
    assert reopened_won.json()["probability_percent"] == 75
    assert reopened_won.json()["weighted_value_nok"] == "75000.00"

    # Lose deal -> 0 %, then reopen to tilbud_sendt -> 50 % (not 0 %!).
    lost = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/crm/muligheter/{deal_id}",
        json={"stage": "tapt"},
    )
    assert lost.status_code == 200
    assert lost.json()["probability_percent"] == 0

    reopened_lost = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/crm/muligheter/{deal_id}",
        json={"stage": "tilbud_sendt"},
    )
    assert reopened_lost.status_code == 200
    assert reopened_lost.json()["probability_percent"] == 50
    assert reopened_lost.json()["weighted_value_nok"] == "50000.00"

    # Explicit probability_percent supplied while reopening is still respected.
    lost_again = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/crm/muligheter/{deal_id}",
        json={"stage": "tapt"},
    )
    assert lost_again.status_code == 200
    reopened_explicit = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/crm/muligheter/{deal_id}",
        json={"stage": "kontaktet", "probability_percent": 42},
    )
    assert reopened_explicit.status_code == 200
    assert reopened_explicit.json()["probability_percent"] == 42
