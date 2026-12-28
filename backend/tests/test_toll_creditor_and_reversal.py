"""Who duty and freight are owed to, and undoing a booked customs declaration.

A debt on 2400 without a supplier is not in the supplier ledger, so the two disagree and
SAF-T shows it. Booking therefore names the supplier, or uses 2990 until somebody knows.
What was booked before that rule is found and put right by reversing and booking again.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from decimal import Decimal
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from myntos.db.session import get_session
from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.ledger.models import Transaction
from tests.conftest import TEST_ORIGIN, agent_header, register, write
from tests.test_faktura_api import make_company
from tests.test_toll import importer_company
from tests.test_toll_import_vat import _basis, _book, _declare, _execute, _return_lines, _voucher

WHY = "Speditøren manglet på bilaget"


def _party(client: TestClient, cid: int, name: str, *, party_type: str = "leverandor") -> int:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": party_type, "name": name},
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


def _reverse(client: TestClient, cid: int, declaration_id: int, reason: str = WHY) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/{declaration_id}/reverser",
        json={"explanation": reason},
    )


def _listed(client: TestClient, cid: int, declaration_id: int) -> dict[str, Any]:
    rows: list[dict[str, Any]] = client.get(f"/api/v1/companies/{cid}/utvidet/toll").json()
    return next(row for row in rows if row["id"] == declaration_id)


def _scalar(client: TestClient, statement: sa.Select[tuple[Any]]) -> Any:
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def read() -> Any:
        sessions = override()
        session = await sessions.__anext__()
        found = await session.scalar(statement)
        await sessions.aclose()
        return found

    assert client.portal is not None
    return client.portal.call(read)


def _supplier_ledger(client: TestClient, cid: int) -> dict[str, Any]:
    response = client.get(
        f"/api/v1/companies/{cid}/regnskap/reskontro",
        params={"type": "leverandor", "per": "2026-12-31"},
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _saft_payables(client: TestClient, cid: int) -> tuple[Decimal, Decimal]:
    """What SAF-T says is owed on account 2400, and on its suppliers together."""
    saft = client.get(f"/api/v1/companies/{cid}/saft/fil", params={"aar": 2026, "versjon": "1.40"})
    assert saft.status_code == 200, saft.text
    root = ET.fromstring(saft.content)  # noqa: S314

    def owed(path: str) -> Decimal:
        return sum(
            (
                Decimal(entry.findtext("{*}ClosingCreditBalance") or "0")
                for entry in root.iterfind(path)
                if entry.findtext("{*}AccountID") == "2400"
            ),
            Decimal(0),
        )

    return owed(".//{*}GeneralLedgerAccounts/{*}Account"), owed(".//{*}Supplier/{*}BalanceAccount")


def _lose_the_supplier(client: TestClient, voucher_id: int) -> None:
    """Leave the voucher as booking made it before it asked who is owed."""
    _execute(
        client,
        "UPDATE gl_transaction_line SET party_id = NULL WHERE transaction_pk = :voucher",
        voucher=voucher_id,
    )


def _booked_without_a_supplier(
    client: TestClient, cid: int, number: str = "GML-1", **amounts: str
) -> dict[str, Any]:
    declaration = _declare(
        client,
        cid,
        number,
        **{"customs_value_nok": "10000", "import_charges_nok": "450", "freight_nok": "300"}
        | amounts,
    )
    booked = _book(
        client, cid, declaration["id"], supplier_party_id=_party(client, cid, f"Speditør {number}")
    )
    assert booked.status_code == 200, booked.text
    _lose_the_supplier(client, booked.json()["voucher_id"])
    return _listed(client, cid, declaration["id"])


# --- Who is owed ------------------------------------------------------------------


def test_the_supplier_who_is_owed_gets_it_in_the_supplier_ledger(client: TestClient) -> None:
    cid = importer_company(client, email="reskontro@example.no")["id"]
    forwarder = _party(client, cid, "Nordfrakt Spedisjon AS")
    declaration = _declare(
        client, cid, "LEV-1", customs_value_nok="10000", import_charges_nok="450", freight_nok="300"
    )

    booked = _book(client, cid, declaration["id"], supplier_party_id=forwarder)

    assert booked.status_code == 200, booked.text
    voucher = client.get(f"/api/v1/companies/{cid}/bilag/{booked.json()['voucher_id']}").json()
    [owed] = [line for line in voucher["lines"] if line["account_number"] == "2400"]
    assert Decimal(owed["credit"]) == Decimal("750.00")
    ledger = _supplier_ledger(client, cid)
    assert ledger["reconciles"] is True
    assert Decimal(ledger["unallocated_balance"]) == 0
    assert [(p["name"], Decimal(p["closing_balance"])) for p in ledger["parties"]] == [
        ("Nordfrakt Spedisjon AS", Decimal("750.00"))
    ]
    assert booked.json()["declaration"]["payable_without_supplier_nok"] is None
    assert _saft_payables(client, cid) == (Decimal("750.00"), Decimal("750.00"))

    # The same voucher without the supplier is the gap this is about.
    _lose_the_supplier(client, booked.json()["voucher_id"])
    assert _saft_payables(client, cid) == (Decimal("750.00"), Decimal(0))


@pytest.mark.parametrize("form", ["AS", "ENK", "NUF", "FLI"])
def test_without_a_supplier_it_waits_on_2990(client: TestClient, form: str) -> None:
    """2990 is not in a new chart of accounts, so booking adds it, whatever the form."""
    org_id = register(client, email="vet-ikke@example.no")["memberships"][0]["organization_id"]
    cid = make_company(
        client, org_id, orgnr="987654325", first_financial_year=2026, organisation_form=form
    )["id"]
    for number in ("VENT-1", "VENT-2"):
        declaration = _declare(
            client, cid, number, customs_value_nok="10000", import_charges_nok="450"
        )
        booked = _book(client, cid, declaration["id"])
        assert booked.status_code == 200, booked.text
        assert _voucher(client, cid, booked.json()["voucher_id"])[-2:] == [
            ("4000", "D", Decimal("450.00")),
            ("2990", "K", Decimal("450.00")),
        ]
        assert booked.json()["declaration"]["payable_without_supplier_nok"] is None

    ledger = _supplier_ledger(client, cid)
    assert ledger["reconciles"] is True
    assert Decimal(ledger["control_account_balance"]) == 0


def test_already_paid_can_be_credited_to_the_bank(client: TestClient) -> None:
    cid = importer_company(client, email="betalt@example.no")["id"]
    declaration = _declare(client, cid, "BET-1", customs_value_nok="10000", freight_nok="300")

    booked = _book(client, cid, declaration["id"], contra_account_number="1920")

    assert booked.status_code == 200, booked.text
    assert ("1920", "K", Decimal("300.00")) in _voucher(client, cid, booked.json()["voucher_id"])


@pytest.mark.parametrize(
    ("body", "code", "detail", "english"),
    [
        (
            {"contra_account_number": "2400"},
            "customs_supplier_required",
            "konto 2400 er leverandørgjeld, så oppgi hvem som skal ha betalt "
            "(supplier_party_id). Vet du det ikke ennå, utelat motkontoen, så føres beløpet på "
            "konto 2990",
            "Account 2400 is what is owed to suppliers, so say who is owed (supplier_party_id). "
            "If you do not know yet, leave out the contra account, and the amount is posted to "
            "account 2990.",
        ),
        (
            {"contra_account_number": "1500"},
            "invalid_customs_declaration",
            "konto 1500 er kundefordringer og kan ikke være motkonto for toll og frakt",
            "Account 1500 is what customers owe and cannot be the contra account for duty and "
            "freight.",
        ),
        (
            {"contra_account_number": "1920", "supplier_party_id": "leverandor"},
            "invalid_customs_declaration",
            "det som skyldes en leverandør, føres på konto 2400, ikke 1920. Utelat enten "
            "motkontoen eller leverandøren",
            "What is owed to a supplier is posted to account 2400, not 1920. Leave out either "
            "the contra account or the supplier.",
        ),
        (
            {"supplier_party_id": "kunde"},
            "not_a_supplier",
            "«Part» er registrert som kunde, ikke leverandør. Opprett eller velg en leverandør",
            "'Part' is registered as a customer, not a supplier. Create or choose a supplier.",
        ),
    ],
)
def test_an_account_is_never_swapped_for_another(
    client: TestClient, body: dict[str, str], code: str, detail: str, english: str
) -> None:
    cid = importer_company(client, email="bytte@example.no")["id"]
    declaration = _declare(client, cid, "BYT-1", customs_value_nok="10000", freight_nok="300")
    request: dict[str, Any] = dict(body)
    if "supplier_party_id" in body:
        request["supplier_party_id"] = _party(
            client, cid, "Part", party_type=body["supplier_party_id"]
        )

    refused = _book(client, cid, declaration["id"], **request)
    in_english = client.post(
        f"/api/v1/companies/{cid}/utvidet/toll/{declaration['id']}/bokfor",
        json=request,
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )

    assert refused.status_code == in_english.status_code == 422, refused.text
    assert refused.json()["code"] == code
    assert refused.json()["detail"] == detail
    assert in_english.json()["detail"] == english
    assert _listed(client, cid, declaration["id"])["status"] == "registrert"


def test_a_supplier_of_another_company_does_not_exist_here(client: TestClient) -> None:
    session = register(client, email="to-selskaper@example.no")
    org_id = session["memberships"][0]["organization_id"]
    mine = make_company(client, org_id, orgnr="987654325", first_financial_year=2026)["id"]
    other = make_company(client, org_id, orgnr="915933149", first_financial_year=2026)["id"]
    theirs = _party(client, other, "Den andres speditør")
    declaration = _declare(client, mine, "ANN-1", customs_value_nok="10000", freight_nok="300")

    # Refused also when nothing would be owed: a wrong id is never quietly left out.
    for extra in ({}, {"book_freight_duty": False}):
        refused = _book(client, mine, declaration["id"], supplier_party_id=theirs, **extra)
        assert refused.status_code == 404
        assert refused.json()["code"] == "party_not_found"
        assert "Den andres" not in refused.text


# --- Reversing --------------------------------------------------------------------


def test_a_reversal_takes_everything_back_and_can_be_booked_again(client: TestClient) -> None:
    cid = importer_company(client, email="reverser@example.no")["id"]
    old = _booked_without_a_supplier(client, cid, mva_code="82")
    before = _voucher(client, cid, old["transaction_pk"])

    reversed_ = _reverse(client, cid, old["id"])

    assert reversed_.status_code == 200, reversed_.text
    body = reversed_.json()
    assert body["declaration"]["status"] == "reversert"
    assert body["declaration"]["transaction_pk"] == old["transaction_pk"]
    assert body["declaration"]["payable_without_supplier_nok"] is None
    assert _voucher(client, cid, old["transaction_pk"]) == before
    opposite = {"D": "K", "K": "D"}
    assert _voucher(client, cid, body["reversal_voucher_id"]) == [
        (account, opposite[side], amount) for account, side, amount in before
    ]
    reason = sa.select(VoucherExplanation.text).where(
        VoucherExplanation.transaction_pk == body["reversal_voucher_id"]
    )
    assert _scalar(client, reason) == WHY
    # The return is back to nothing for the code.
    assert sum(vat for _, vat in _return_lines(client, cid).get("82", [])) == 0
    assert Decimal(_supplier_ledger(client, cid)["control_account_balance"]) == 0

    # The basis can be corrected, and the declaration keeps its number.
    assert _basis(client, cid, old["id"], import_charges_nok="700").status_code == 200
    forwarder = _party(client, cid, "Nordfrakt Spedisjon AS")
    again = _book(client, cid, old["id"], supplier_party_id=forwarder)
    assert again.status_code == 200, again.text
    assert again.json()["declaration"]["status"] == "bokfort"
    assert again.json()["declaration"]["transaction_pk"] == again.json()["voucher_id"]
    assert _return_lines(client, cid)["82"] == [(Decimal("10700.00"), Decimal("2675.00"))]
    replaces = sa.select(Transaction.corrects_transaction_pk).where(
        Transaction.id == again.json()["voucher_id"]
    )
    assert _scalar(client, replaces) == old["transaction_pk"]
    ledger = _supplier_ledger(client, cid)
    assert ledger["reconciles"] is True
    assert Decimal(ledger["unallocated_balance"]) == 0

    # And once more, now against the replacement.
    assert _reverse(client, cid, old["id"]).status_code == 200
    assert _return_lines(client, cid).get("82", []) == []


def test_only_a_booked_declaration_can_be_reversed(client: TestClient) -> None:
    cid = importer_company(client, email="ikke-bokfort@example.no")["id"]
    declaration = _declare(client, cid, "IKKE-1", customs_value_nok="10000")

    for _ in range(2):
        refused = _reverse(client, cid, declaration["id"])
        assert refused.status_code == 409
        assert refused.json()["code"] == "customs_declaration_state"
        assert refused.json()["detail"] == (
            "tolldeklarasjon IKKE-1 er ikke bokført, så det er ikke noe å reversere"
        )
        if _listed(client, cid, declaration["id"])["status"] == "registrert":
            assert _book(client, cid, declaration["id"]).status_code == 200
            assert _book(client, cid, declaration["id"]).json()["detail"] == (
                "tolldeklarasjon IKKE-1 er allerede bokført. Reverser bilaget først hvis den "
                "skal bokføres på nytt"
            )
            assert _reverse(client, cid, declaration["id"]).status_code == 200


def test_a_reversal_needs_a_reason(client: TestClient) -> None:
    cid = importer_company(client, email="grunn@example.no")["id"]
    old = _booked_without_a_supplier(client, cid)

    refused = _reverse(client, cid, old["id"], "  feil    ")

    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        "begrunnelsen for reversering må være minst 10 tegn (bokføringsforskriften § 5-12)"
    )
    assert _listed(client, cid, old["id"])["status"] == "bokfort"


def test_a_locked_month_and_a_closed_year_refuse_and_say_so_first(client: TestClient) -> None:
    cid = importer_company(client, email="laast@example.no")["id"]
    old = _booked_without_a_supplier(client, cid)
    assert old["reversal_blocked_by"] is None
    locked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": 2026, "maaned": 1, "notat": "Avstemt januar"},
    )
    assert locked.status_code in (200, 201), locked.text

    assert _listed(client, cid, old["id"])["reversal_blocked_by"] == "periode_laast"
    refused = _reverse(client, cid, old["id"])
    assert (refused.status_code, refused.json()["code"]) == (409, "period_locked")

    _execute(
        client,
        "UPDATE financial_year SET closed_at = '2027-01-31 12:00:00' WHERE company_id = :cid",
        cid=cid,
    )
    row = _listed(client, cid, old["id"])
    assert row["reversal_blocked_by"] == "aar_avsluttet"
    # The mistake is still there, and only what to do about it differs.
    assert row["payable_without_supplier_nok"] == "750.00"
    refused = _reverse(client, cid, old["id"])
    assert (refused.status_code, refused.json()["code"]) == (409, "closed_financial_year")
    assert _listed(client, cid, old["id"])["status"] == "bokfort"


def test_a_declaration_from_before_duty_counted_is_asked_about_again(client: TestClient) -> None:
    cid = importer_company(client, email="gammel@example.no")["id"]
    old = _booked_without_a_supplier(
        client, cid, import_charges_nok="0", freight_nok="450", mva_code="82"
    )
    # What the migration leaves: one mixed amount, and VAT on the value alone.
    _execute(
        client,
        "UPDATE customs_declaration SET import_charges_nok = NULL WHERE id = :id",
        id=old["id"],
    )
    assert _listed(client, cid, old["id"])["vat_basis_source"] == "uten_avgifter"

    declaration = _reverse(client, cid, old["id"]).json()["declaration"]

    assert declaration["vat_basis_source"] == "uavklart"
    refused = _book(client, cid, old["id"])
    assert (refused.status_code, refused.json()["code"]) == (409, "customs_basis_unclear")
    assert _basis(client, cid, old["id"], import_charges_nok="450").status_code == 200
    assert _book(client, cid, old["id"]).status_code == 200
    assert _return_lines(client, cid)["82"] == [(Decimal("10450.00"), Decimal("2613.00"))]


def test_the_payment_register_still_refuses_the_voucher(client: TestClient) -> None:
    """Reversed there, the declaration would go on saying that it is booked."""
    cid = importer_company(client, email="register@example.no")["id"]
    old = _booked_without_a_supplier(client, cid)

    refused = client.post(
        f"/api/v1/companies/{cid}/cashflow/{old['transaction_pk']}/reversal",
        json={},
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == (
        "Vouchers for customs declarations are reversed under Customs, special VAT & "
        "fisheries, not in the payment register."
    )


def test_an_agents_reversal_waits_for_its_person(client: TestClient) -> None:
    cid = importer_company(client, email="agent-rev@example.no")["id"]
    old = _booked_without_a_supplier(client, cid)
    header = agent_header(client, cid, scopes=("read", "write"), approval_scopes=("post",))

    waiting = client.post(
        f"/api/v1/companies/{cid}/utvidet/toll/{old['id']}/reverser",
        json={"explanation": WHY},
        headers=header,
    )

    assert waiting.status_code == 202, waiting.text
    shown = client.get(waiting.headers["Location"], headers=header).json()
    assert "GML-1" in str(shown)
    assert _listed(client, cid, old["id"])["status"] == "bokfort"


# --- Saying what is wrong, and only for certain -------------------------------------


def test_the_debt_nobody_has_is_pointed_out(client: TestClient) -> None:
    cid = importer_company(client, email="peker@example.no")["id"]
    old = _booked_without_a_supplier(client, cid)

    assert old["payable_without_supplier_nok"] == "750.00"
    assert Decimal(_supplier_ledger(client, cid)["unallocated_balance"]) == Decimal("750.00")


def test_nothing_is_said_after_a_payment_without_a_supplier(client: TestClient) -> None:
    """It may have settled this very amount, and reversing would then leave 2400 in debit."""
    cid = importer_company(client, email="oppgjort@example.no")["id"]
    old = _booked_without_a_supplier(client, cid)
    paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag",
        json={
            "occurred_on": "2026-02-10",
            "description": "Betalt toll og frakt",
            "explanation": "Betalt fra banken uten faktura",
            "lines": [
                {"account_number": "2400", "debit": "750.00"},
                {"account_number": "1920", "credit": "750.00"},
            ],
        },
    )
    assert paid.status_code == 201, paid.text
    assert _listed(client, cid, old["id"])["payable_without_supplier_nok"] is None

    # A reversed payment settled nothing after all.
    undone = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/manuelt-bilag/{paid.json()['id']}/reversering",
        json={"explanation": "Betalingen hørte ikke hit"},
    )
    assert undone.status_code == 201, undone.text
    assert _listed(client, cid, old["id"])["payable_without_supplier_nok"] == "750.00"


def test_a_filed_period_is_said_until_the_statement_is_taken_back(client: TestClient) -> None:
    cid = importer_company(client, email="sendt@example.no")["id"]
    old = _booked_without_a_supplier(client, cid)
    later = _declare(client, cid, "SEN-2", customs_value_nok="100", declaration_date="2026-03-05")
    assert old["vat_return_filed"] is False
    filed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/termin/annet-program",
        json={"aar": 2026, "termin": 1, "filed_on": "2026-04-08"},
    )
    assert filed.status_code in (200, 201), filed.text

    assert _listed(client, cid, old["id"])["vat_return_filed"] is True
    assert _listed(client, cid, later["id"])["vat_return_filed"] is False

    undone = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/innsendinger/{filed.json()['id']}/angre",
        json={"reason": "Den var ikke sendt likevel"},
    )
    assert undone.status_code == 200, undone.text
    assert _listed(client, cid, old["id"])["vat_return_filed"] is False
