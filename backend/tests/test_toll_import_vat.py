"""What import VAT is calculated from: value plus duty and charges, never freight.

Merverdiavgiftsloven § 4-11 first paragraph. Skatteetaten's own example is a value of
3 000 and charges of 1 700, which gives a basis of 4 700 and 1 175 in VAT.
"""

from __future__ import annotations

import contextlib
import xml.etree.ElementTree as ET
from decimal import Decimal
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from myntos.db.session import get_session
from tests.conftest import TEST_ORIGIN, agent_header, write
from tests.test_toll import importer_company

UNCLEAR = (
    "oppgi hvor mye av 450,00 kr i frakt og toll som er toll og andre avgifter. "
    "De skal med i mva-grunnlaget, og frakt skal ikke"
)


def _declare(client: TestClient, cid: int, number: str, **amounts: str) -> dict[str, Any]:
    response = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll",
        json={
            "declaration_number": number,
            "declaration_date": "2026-01-15",
            "supplier_name": "Hamburg Parts GmbH",
            "currency": "EUR",
            "mva_code": "81",
            **amounts,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _basis(client: TestClient, cid: int, declaration_id: int, **body: str) -> Any:
    return write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/utvidet/toll/{declaration_id}/grunnlag",
        json=body,
    )


def _book(client: TestClient, cid: int, declaration_id: int, **body: Any) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utvidet/toll/{declaration_id}/bokfor",
        json=body,
    )


def _upload(
    client: TestClient, cid: int, content: bytes, *, name: str = "oversikt.xml", dry_run: bool
) -> dict[str, Any]:
    response = client.post(
        f"/api/v1/companies/{cid}/utvidet/toll/importer?dry_run={str(dry_run).lower()}",
        headers={"Origin": TEST_ORIGIN},
        files={"file": (name, content, "application/octet-stream")},
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _voucher(client: TestClient, cid: int, voucher_id: int) -> list[tuple[str, str, Decimal]]:
    """The voucher as ``(account, D or K, amount)``, in the order it was posted."""
    response = client.get(f"/api/v1/companies/{cid}/bilag/{voucher_id}")
    assert response.status_code == 200, response.text
    return [
        (line["account_number"], "D", Decimal(line["debit"]))
        if Decimal(line["debit"])
        else (line["account_number"], "K", Decimal(line["credit"]))
        for line in response.json()["lines"]
    ]


def _return_lines(client: TestClient, cid: int) -> dict[str, list[tuple[Decimal | None, Decimal]]]:
    """The first VAT return of 2026, as ``code -> [(basis, vat), ...]``.

    A deduction is reported without a basis.
    """
    response = client.get(f"/api/v1/companies/{cid}/mva/termin?aar=2026&termin=1")
    assert response.status_code == 200, response.text
    found: dict[str, list[tuple[Decimal | None, Decimal]]] = {}
    for line in response.json()["lines"]:
        found.setdefault(line["mva_kode"], []).append(
            (
                None if line["grunnlag"] is None else Decimal(line["grunnlag"]),
                Decimal(line["merverdiavgift"]),
            )
        )
    return found


def _execute(client: TestClient, statement: str, **values: Any) -> None:
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def run() -> None:
        sessions = override()
        session = await sessions.__anext__()
        await session.execute(sa.text(statement), values)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()

    assert client.portal is not None
    client.portal.call(run)


# --- The rule -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("amounts", "charges", "freight", "basis", "vat"),
    [
        ({"customs_value_nok": "3000"}, "0.00", "0.00", "3000.00", "750.00"),
        # Skatteetaten's own example.
        (
            {"customs_value_nok": "3000", "import_charges_nok": "1700"},
            "1700.00",
            "0.00",
            "4700.00",
            "1175.00",
        ),
        (
            {"customs_value_nok": "3000", "import_charges_nok": "1700", "freight_nok": "600"},
            "1700.00",
            "600.00",
            "4700.00",
            "1175.00",
        ),
        (
            {"customs_value_nok": "3000", "freight_nok": "600"},
            "0.00",
            "600.00",
            "3000.00",
            "750.00",
        ),
        # The total and one of its parts is enough to know the other.
        (
            {"customs_value_nok": "3000", "freight_duty_nok": "2300", "freight_nok": "600"},
            "1700.00",
            "600.00",
            "4700.00",
            "1175.00",
        ),
        # Food at 15 %, rounded to whole øre.
        (
            {"customs_value_nok": "1234.56", "import_charges_nok": "65.43", "mva_code": "83"},
            "65.43",
            "0.00",
            "1299.99",
            "195.00",
        ),
        (
            {"customs_value_nok": "3000", "import_charges_nok": "1700", "mva_code": "85"},
            "1700.00",
            "0.00",
            "4700.00",
            "0.00",
        ),
    ],
)
def test_duty_is_in_the_basis_and_freight_is_not(
    client: TestClient,
    amounts: dict[str, str],
    charges: str,
    freight: str,
    basis: str,
    vat: str,
) -> None:
    cid = importer_company(client, email="grunnlag@example.no")["id"]

    declaration = _declare(client, cid, "G-1", **amounts)

    assert declaration["import_charges_nok"] == charges
    assert declaration["freight_nok"] == freight
    assert Decimal(declaration["freight_duty_nok"]) == Decimal(charges) + Decimal(freight)
    assert declaration["vat_basis_nok"] == basis
    assert declaration["vat_basis_source"] == "beregnet"
    assert declaration["vat_amount_nok"] == vat


def test_a_complete_basis_is_used_as_it_is(client: TestClient) -> None:
    """For the exceptions in § 4-11, such as VAT on the repair alone when goods return."""
    cid = importer_company(client, email="unntak@example.no")["id"]

    declaration = _declare(
        client,
        cid,
        "REP-1",
        customs_value_nok="40000",
        import_charges_nok="500",
        vat_basis_nok="6000",
    )

    assert declaration["vat_basis_source"] == "oppgitt"
    assert declaration["vat_basis_nok"] == "6000.00"
    assert declaration["vat_amount_nok"] == "1500.00"


@pytest.mark.parametrize(
    ("amounts", "detail"),
    [
        (
            {"freight_duty_nok": "500", "import_charges_nok": "300", "freight_nok": "300"},
            "toll og andre avgifter og frakt må til sammen være lik frakt og toll",
        ),
        (
            {"freight_duty_nok": "500", "import_charges_nok": "600"},
            "toll og andre avgifter og frakt må til sammen være lik frakt og toll",
        ),
        ({"vat_basis_nok": "0"}, "er mva-grunnlaget null, er det ingen innførselsmva å føre"),
        ({"import_charges_nok": "1.234"}, "toll og andre avgifter kan ha maks to desimaler (øre)"),
    ],
)
def test_amounts_that_do_not_add_up_are_refused(
    client: TestClient, amounts: dict[str, str], detail: str
) -> None:
    cid = importer_company(client, email="feil@example.no")["id"]
    body = {
        "declaration_number": "F-1",
        "declaration_date": "2026-01-15",
        "supplier_name": "Hamburg Parts GmbH",
        "customs_value_nok": "1000",
        "mva_code": "81",
        **amounts,
    }
    url = f"/api/v1/companies/{cid}/utvidet/toll"

    norwegian = write(client, "POST", url, json=body)
    english = client.post(url, json=body, headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"})

    assert norwegian.status_code == 422, norwegian.text
    assert norwegian.json()["detail"] == detail
    assert english.status_code == 422
    assert english.json()["detail"] != detail
    assert client.get(url).json() == []


# --- Booking, the VAT return and SAF-T --------------------------------------------


def test_voucher_vat_return_and_saft_carry_the_same_basis(client: TestClient) -> None:
    cid = importer_company(client, email="melding@example.no")["id"]
    deductible = _declare(
        client,
        cid,
        "M-81",
        customs_value_nok="10000",
        import_charges_nok="460",
        freight_nok="300",
    )
    own_cost = _declare(
        client,
        cid,
        "M-82",
        customs_value_nok="4000",
        import_charges_nok="200",
        mva_code="82",
    )
    food = _declare(
        client, cid, "M-83", customs_value_nok="2000", import_charges_nok="100", mva_code="83"
    )

    vouchers = {}
    for declaration in (deductible, own_cost, food):
        booked = _book(client, cid, declaration["id"])
        assert booked.status_code == 200, booked.text
        vouchers[declaration["declaration_number"]] = booked.json()["voucher_id"]

    # Code 81: 25 % of 10 460, deducted, and duty and freight as a cost.
    assert _voucher(client, cid, vouchers["M-81"]) == [
        ("4000", "D", Decimal("10460.00")),
        ("4000", "K", Decimal("10460.00")),
        ("2711", "D", Decimal("2615.00")),
        ("2700", "K", Decimal("2615.00")),
        ("4000", "D", Decimal("760.00")),
        ("2990", "K", Decimal("760.00")),
    ]
    # Code 82: 25 % of 4 200, a cost because it cannot be deducted.
    assert _voucher(client, cid, vouchers["M-82"]) == [
        ("4000", "D", Decimal("4200.00")),
        ("4000", "K", Decimal("4200.00")),
        ("4000", "D", Decimal("1050.00")),
        ("2700", "K", Decimal("1050.00")),
        ("4000", "D", Decimal("200.00")),
        ("2990", "K", Decimal("200.00")),
    ]

    lines = _return_lines(client, cid)
    assert lines["81"] == [
        (Decimal("10460.00"), Decimal("2615.00")),
        (None, Decimal("-2615.00")),
    ]
    assert lines["82"] == [(Decimal("4200.00"), Decimal("1050.00"))]
    assert lines["83"] == [(Decimal("2100.00"), Decimal("315.00")), (None, Decimal("-315.00"))]

    saft = client.get(f"/api/v1/companies/{cid}/saft/fil", params={"aar": 2026, "versjon": "1.40"})
    assert saft.status_code == 200, saft.text
    exported = {
        info.findtext("{*}TaxCode"): (
            Decimal(info.findtext("{*}TaxBase") or "0"),
            Decimal(info.findtext("{*}CreditTaxAmount/{*}Amount") or "0"),
        )
        for info in ET.fromstring(saft.content).iter()  # noqa: S314
        if info.tag.endswith("}TaxInformation")
    }
    # The amount is what is owed after the deduction, so it is zero for 81 and 83.
    assert exported["81"] == (Decimal("10460.00"), Decimal(0))
    assert exported["82"] == (Decimal("4200.00"), Decimal("1050.00"))
    assert exported["83"] == (Decimal("2100.00"), Decimal(0))


def test_the_voucher_says_how_the_basis_was_made_up(client: TestClient) -> None:
    cid = importer_company(client, email="forklaring@example.no")["id"]
    declaration = _declare(
        client, cid, "FORK-1", customs_value_nok="10000", import_charges_nok="450"
    )

    voucher_id = _book(client, cid, declaration["id"]).json()["voucher_id"]

    lines = client.get(f"/api/v1/companies/{cid}/bilag/{voucher_id}").json()["lines"]
    assert lines[0]["description"] == (
        "Mva-grunnlag kode 81: FORK-1 (verdi 10 000,00 + toll og avgifter 450,00)"
    )


def test_duty_on_the_forwarders_invoice_is_not_a_cost_twice(client: TestClient) -> None:
    cid = importer_company(client, email="speditor@example.no")["id"]
    declaration = _declare(
        client,
        cid,
        "SPED-1",
        customs_value_nok="10000",
        import_charges_nok="450",
        freight_nok="300",
    )

    booked = _book(client, cid, declaration["id"], book_freight_duty=False)

    assert booked.status_code == 200, booked.text
    # The duty is still in the VAT basis; only the cost lines are left out.
    assert _voucher(client, cid, booked.json()["voucher_id"]) == [
        ("4000", "D", Decimal("10450.00")),
        ("4000", "K", Decimal("10450.00")),
        ("2711", "D", Decimal("2612.50")),
        ("2700", "K", Decimal("2612.50")),
    ]


# --- One mixed amount: ask, never guess -------------------------------------------


def test_a_mixed_amount_waits_for_the_duty_share(client: TestClient) -> None:
    """A declaration from before the two were kept apart looks exactly like this one."""
    cid = importer_company(client, email="blandet@example.no")["id"]
    declaration = _declare(client, cid, "MIX-1", customs_value_nok="10000", freight_duty_nok="450")
    assert declaration["vat_basis_source"] == "uavklart"
    assert declaration["vat_basis_nok"] is None
    assert declaration["import_charges_nok"] is None
    assert declaration["freight_nok"] is None

    refused = _book(client, cid, declaration["id"])
    assert refused.status_code == 409
    assert refused.json()["code"] == "customs_basis_unclear"
    assert refused.json()["detail"].replace("\xa0", " ") == UNCLEAR
    assert _return_lines(client, cid).get("81") is None

    too_much = _basis(client, cid, declaration["id"], import_charges_nok="451")
    assert too_much.status_code == 422
    assert too_much.json()["detail"] == (
        "toll og andre avgifter kan ikke være mer enn frakt og toll til sammen"
    )

    answered = _basis(client, cid, declaration["id"], import_charges_nok="150")
    assert answered.status_code == 200, answered.text
    split = answered.json()
    assert split["freight_duty_nok"] == "450.00"
    assert split["freight_nok"] == "300.00"
    assert split["vat_basis_nok"] == "10150.00"
    assert split["vat_amount_nok"] == "2537.50"
    assert _book(client, cid, declaration["id"]).status_code == 200


@pytest.mark.parametrize(
    ("answer", "basis", "vat", "source"),
    [
        ({"import_charges_nok": "450"}, "10450.00", "2612.50", "beregnet"),
        ({"import_charges_nok": "0"}, "10000.00", "2500.00", "beregnet"),
        ({"vat_basis_nok": "10000"}, "10000.00", "2500.00", "oppgitt"),
    ],
)
def test_every_one_tap_answer_to_the_question(
    client: TestClient, answer: dict[str, str], basis: str, vat: str, source: str
) -> None:
    cid = importer_company(client, email="svar@example.no")["id"]
    declaration = _declare(client, cid, "SVAR-1", customs_value_nok="10000", freight_duty_nok="450")

    body = _basis(client, cid, declaration["id"], **answer).json()

    assert (body["vat_basis_nok"], body["vat_amount_nok"]) == (basis, vat)
    assert body["vat_basis_source"] == source


def test_the_basis_can_be_corrected_until_it_is_booked(client: TestClient) -> None:
    cid = importer_company(client, email="rett@example.no")["id"]
    declaration = _declare(
        client,
        cid,
        "RETT-1",
        customs_value_nok="10000",
        import_charges_nok="450",
        freight_nok="300",
    )
    decl_id = declaration["id"]

    # Freight stays, and the total follows the corrected duty.
    corrected = _basis(client, cid, decl_id, import_charges_nok="500").json()
    assert corrected["freight_nok"] == "300.00"
    assert corrected["freight_duty_nok"] == "800.00"
    assert corrected["vat_basis_nok"] == "10500.00"

    # A changed code keeps the basis, and a complete basis replaces the sum.
    assert _basis(client, cid, decl_id, mva_code="83").json()["vat_amount_nok"] == "1575.00"
    given = _basis(client, cid, decl_id, vat_basis_nok="6000").json()
    assert (given["vat_basis_source"], given["vat_amount_nok"]) == ("oppgitt", "900.00")
    assert _basis(client, cid, decl_id, mva_code="81").json()["vat_basis_nok"] == "6000.00"
    # Naming the duty again goes back to value plus duty.
    back = _basis(client, cid, decl_id, import_charges_nok="450").json()
    assert (back["vat_basis_source"], back["vat_basis_nok"]) == ("beregnet", "10450.00")

    nothing = _basis(client, cid, decl_id)
    assert nothing.status_code == 422
    assert nothing.json()["detail"] == "oppgi toll og andre avgifter, mva-grunnlag eller mva-kode"


def test_a_booked_voucher_is_never_changed(client: TestClient) -> None:
    cid = importer_company(client, email="historie@example.no")["id"]
    declaration = _declare(
        client, cid, "HIST-1", customs_value_nok="10000", import_charges_nok="0", freight_nok="450"
    )
    booked = _book(client, cid, declaration["id"]).json()
    # What the migration leaves on a declaration booked before duty was kept apart.
    _execute(
        client,
        "UPDATE customs_declaration SET import_charges_nok = NULL WHERE id = :id",
        id=declaration["id"],
    )
    before = _voucher(client, cid, booked["voucher_id"])

    for answer in ({"import_charges_nok": "450"}, {"vat_basis_nok": "9000"}, {"mva_code": "83"}):
        refused = _basis(client, cid, declaration["id"], **answer)
        assert refused.status_code == 409
        assert refused.json()["code"] == "customs_declaration_state"

    [listed] = client.get(f"/api/v1/companies/{cid}/utvidet/toll").json()
    assert listed["vat_basis_source"] == "uten_avgifter"
    assert listed["vat_basis_nok"] == "10000.00"
    assert listed["vat_amount_nok"] == "2500.00"
    assert _voucher(client, cid, booked["voucher_id"]) == before
    assert _return_lines(client, cid)["81"][0][0] == Decimal("10000.00")


def test_an_agents_change_of_basis_is_undoable_and_booking_waits(client: TestClient) -> None:
    cid = importer_company(client, email="agent@example.no")["id"]
    declaration = _declare(client, cid, "AG-1", customs_value_nok="10000", freight_duty_nok="450")
    header = agent_header(client, cid, scopes=("read", "write"), approval_scopes=("post",))
    url = f"/api/v1/companies/{cid}/utvidet/toll/{declaration['id']}"

    changed = client.put(f"{url}/grunnlag", json={"import_charges_nok": "450"}, headers=header)
    assert changed.status_code == 200, changed.text

    waiting = client.post(f"{url}/bokfor", json={}, headers=header)
    assert waiting.status_code == 202, waiting.text
    shown = client.get(waiting.headers["Location"], headers=header).json()
    assert "mva 2 612,50 kr av 10 450,00 kr" in str(shown).replace("\xa0", " ")


# --- Files ------------------------------------------------------------------------


def _overview(*declarations: str, orgnr: str = "987654325") -> bytes:
    """Tolletaten's own XML format for the overview, with invented content."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Deklarasjonsoversikt><Vareeier>'
        "<Kundenummer>912345678</Kundenummer><Kundenavn>PRØVE AS</Kundenavn>"
        f"<Organisasjonsnr>{orgnr}</Organisasjonsnr></Vareeier>"
        f"<Deklarasjoner>{''.join(declarations)}</Deklarasjoner></Deklarasjonsoversikt>"
    ).encode()


def _overview_row(number: str, *, kind: str = "4", charges: str = "0", extra: str = "") -> str:
    invoices = "".join(
        f"<Fakturareferanse><Fakturadato>2026-01-10</Fakturadato>"
        f"<Fakturanummer>{invoice}</Fakturanummer></Fakturareferanse>"
        for invoice in ("A-1", "A-2")
    )
    return (
        f"<Deklarasjon><Ekspedisjon><EkspType><EkspTypeNr>{kind}</EkspTypeNr></EkspType>"
        "<Kategori><KategoriType>FU</KategoriType></Kategori><EkspDato>2026-01-20</EkspDato>"
        f"<EkspedisjonsId><EkspNr>11111</EkspNr><LopeNr>{number}</LopeNr></EkspedisjonsId>"
        f"</Ekspedisjon>{extra}<Avgift>{charges}</Avgift><StatistiskVerdi>10000</StatistiskVerdi>"
        "<Justering>0</Justering><AvsenderMottaker>Hamburg Parts GmbH</AvsenderMottaker>"
        "<FakturaValutaBelop><Fakturavaluta>EUR</Fakturavaluta><Fakturasum>900</Fakturasum>"
        f"</FakturaValutaBelop><Fakturareferanser>{invoices}</Fakturareferanser></Deklarasjon>"
    )


CORRECTION = (
    "<Omberegning><OpprinneligEkspId><OpprEkspNr>11111</OpprEkspNr><OpprLopeNr>1</OpprLopeNr>"
    "<OpprDato>2026-01-05</OpprDato></OpprinneligEkspId></Omberegning>"
)


def test_tolletatens_own_overview_is_read(client: TestClient) -> None:
    cid = importer_company(client, email="oversikt@example.no")["id"]
    content = _overview(
        _overview_row("1", charges="450"),
        _overview_row("5", kind="5"),
        _overview_row("6", charges="-100", extra=CORRECTION),
        _overview_row("7", kind="7"),
        _overview_row("8", kind="8"),
    )

    result = _upload(client, cid, content, dry_run=False)

    status = {row["declaration_number"]: row["status"] for row in result["rows"]}
    assert status == {
        "11111-1": "imported",
        "11111-5": "imported",
        "11111-6": "skipped_correction",
        "11111-7": "skipped_other",
        "11111-8": "skipped_export",
    }
    stored = {
        row["declaration_number"]: row
        for row in client.get(f"/api/v1/companies/{cid}/utvidet/toll").json()
    }
    ordinary = stored["11111-1"]
    assert ordinary["supplier_name"] == "Hamburg Parts GmbH"
    assert ordinary["import_charges_nok"] == "450.00"
    assert ordinary["vat_basis_nok"] == "10450.00"
    assert ordinary["vat_amount_nok"] == "2612.50"
    # Temporary import: usually no VAT, and the row says that the code was chosen for you.
    assert stored["11111-5"]["mva_code"] == "85"
    [note] = [row["message"] for row in result["rows"] if row["declaration_number"] == "11111-5"]
    assert "kode 85" in note


def test_an_overview_for_another_company_is_refused(client: TestClient) -> None:
    cid = importer_company(client, email="annen@example.no")["id"]

    refused = client.post(
        f"/api/v1/companies/{cid}/utvidet/toll/importer?dry_run=false",
        headers={"Origin": TEST_ORIGIN},
        files={"file": ("oversikt.xml", _overview(_overview_row("1"), orgnr="915933149"))},
    )

    assert refused.status_code == 422
    assert "et annet organisasjonsnummer" in refused.json()["detail"]
    assert client.get(f"/api/v1/companies/{cid}/utvidet/toll").json() == []


def test_an_overview_without_vat_registration_is_not_used(client: TestClient) -> None:
    """Tolletaten has then collected the VAT, and «Avgift» has it inside."""
    cid = importer_company(client, email="uregistrert@example.no", vat_registered=False)["id"]

    result = _upload(client, cid, _overview(_overview_row("1", charges="2950")), dry_run=False)

    assert result["imported_count"] == 0
    assert result["skipped_count"] == 1


def test_a_file_can_say_the_whole_basis_or_a_mixed_amount(client: TestClient) -> None:
    cid = importer_company(client, email="fil@example.no")["id"]
    content = (
        "Deklarasjonsnummer;Dato;Leverandør;Tollverdi;Mva-grunnlag;Tollavgift;Frakt og toll\n"
        "HEL-1;15.01.2026;Hamburg Parts;10 000,00;10 450,00;450,00;\n"
        "TOLL-1;15.01.2026;Hamburg Parts;10 000,00;;450,00;\n"
        "MIX-1;15.01.2026;Hamburg Parts;10 000,00;;;750,00\n"
    ).encode()

    preview = _upload(client, cid, content, name="toll.csv", dry_run=True)
    assert [(row["vat_basis_nok"], row["vat_amount_nok"]) for row in preview["rows"]] == [
        ("10450.00", "2612.50"),
        ("10450.00", "2612.50"),
        (None, "2500.00"),
    ]

    _upload(client, cid, content, name="toll.csv", dry_run=False)
    source = {
        row["declaration_number"]: row["vat_basis_source"]
        for row in client.get(f"/api/v1/companies/{cid}/utvidet/toll").json()
    }
    assert source == {"HEL-1": "oppgitt", "TOLL-1": "beregnet", "MIX-1": "uavklart"}


def test_lines_repeated_per_invoice_are_not_added_together(client: TestClient) -> None:
    """Tolletaten's file has one line per invoice reference, each with the declaration's total."""
    cid = importer_company(client, email="gjentatt@example.no")["id"]
    header = "Deklarasjonsnummer;Dato;Leverandør;Tollverdi;Tollavgift;Fakturareferanse\n"
    line = "GJ-1;15.01.2026;Hamburg Parts;10000,00;450,00;"
    content = f"{header}{line}A-1\n{line}A-2\n{line}A-3\n".encode()

    for dry_run in (True, False):
        result = _upload(client, cid, content, name="toll.csv", dry_run=dry_run)
        assert result["skipped_count"] == 2

    [stored] = client.get(f"/api/v1/companies/{cid}/utvidet/toll").json()
    assert stored["vat_basis_nok"] == "10450.00"
    assert stored["vat_amount_nok"] == "2612.50"
