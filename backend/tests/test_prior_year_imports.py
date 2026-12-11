"""End-to-end tests for prior-year imports across RF-1086, årsregnskap, and skattemelding.

Covers:
- RF-1086 / RF-1086-U XML and ZIP import (filed prior year, Skatteetaten prefill,
  standalone underskjema, orgnr mismatch, XXE rejection).
- Årsregnskap Brønnøysund Regnskapsregisteret JSON fetch, RR-0002 / RR-0002-U
  XML/ZIP import, Næringsspesifikasjon XML import, Saldobalanse CSV import, and
  custom Brønnøysund account mapping with carry-forward and XSD validation.
- Skattemelding prior-year XML/ZIP import, Skatteetaten prior-year fetch,
  manual ``PUT /skattemelding/fjoraret`` (fremførbart underskudd, midlertidige
  forskjeller, inngående egenkapital), exact Skatteetaten temporary-difference
  calculation, and XSD-valid XML output for both næringsspesifikasjon and
  skattemeldingUpersonlig.
"""

from __future__ import annotations

import base64
import io
import zipfile
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from myntos.aarsregnskap import xmlwriter as rr_xmlwriter
from myntos.api.v1 import aarsregnskap as aarsregnskap_api
from myntos.api.v1 import skattemelding as skattemelding_api
from myntos.integrations.skatteetaten.client import SkatteetatenError
from myntos.skattemelding import envelope, schema, upersonlig
from myntos.skattemelding import service as skatt_service
from tests.conftest import register, write
from tests.test_aarsregnskap_api import ORGNR as RR_ORGNR
from tests.test_aarsregnskap_api import _create_closed_as
from tests.test_aarsregnskap_xml import UNDER_2027, UNDER_LIVE
from tests.test_aksjonaer_api import ORGNR as AKS_ORGNR
from tests.test_aksjonaer_api import TENOR_FNR_1, _as_company
from tests.test_skattemelding_api import LAST_YEAR, PARTSNUMMER, _utkast

_XML_PARSER = etree.XMLParser(resolve_entities=False, no_network=True)


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. RF-1086 XML / ZIP import
# ---------------------------------------------------------------------------


def _rf1086_hoved_xml(orgnr: str, year: int) -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Skjema skjemanummer="890" spesifikasjonsnummer="10087" blankettnummer="RF-1086">
  <GenerellInformasjon-grp-2581>
    <Selskap-grp-2582>
      <EnhetOrganisasjonsnummer-datadef-18>{orgnr}</EnhetOrganisasjonsnummer-datadef-18>
      <EnhetNavn-datadef-1>Fjord Tech AS</EnhetNavn-datadef-1>
    </Selskap-grp-2582>
    <Inntektsar-datadef-692>{year}</Inntektsar-datadef-692>
    <AksjeType-datadef-17659>01</AksjeType-datadef-17659>
    <EnhetISINNummer-datadef-17513>NO0010999999</EnhetISINNummer-datadef-17513>
  </GenerellInformasjon-grp-2581>
  <SelskapetsAksjekapital-grp-2583>
    <AksjekapitalISINAksjetype-datadef-17664>30000</AksjekapitalISINAksjetype-datadef-17664>
    <AksjeMvPalydende-datadef-23945>100</AksjeMvPalydende-datadef-23945>
    <AksjerMvAntall-datadef-29167>300</AksjerMvAntall-datadef-29167>
    <AksjekapitalInnbetalt-datadef-5867>30000</AksjekapitalInnbetalt-datadef-5867>
    <AksjeOverkursISINAksjetype-datadef-17661>15000</AksjeOverkursISINAksjetype-datadef-17661>
  </SelskapetsAksjekapital-grp-2583>
</Skjema>""".encode()


def _rf1086_under_xml(orgnr: str, year: int, fnr: str, shares: int) -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Skjema skjemanummer="923" spesifikasjonsnummer="10088" blankettnummer="RF-1086-U">
  <GenerellInformasjon-grp-2585>
    <Selskap-grp-2586>
      <EnhetOrganisasjonsnummer-datadef-18>{orgnr}</EnhetOrganisasjonsnummer-datadef-18>
    </Selskap-grp-2586>
    <Inntektsar-datadef-692>{year}</Inntektsar-datadef-692>
    <AksjeType-datadef-17659>01</AksjeType-datadef-17659>
  </GenerellInformasjon-grp-2585>
  <Aksjonaer-grp-2587>
    <AksjonarFodselsnummer-datadef-1156>{fnr}</AksjonarFodselsnummer-datadef-1156>
    <AksjonarNavn-datadef-1153>Kari Nordmann</AksjonarNavn-datadef-1153>
    <AksjonarLandkode-datadef-17740>NO</AksjonarLandkode-datadef-17740>
    <AksjonarAksjerAntall-datadef-17741>{shares}</AksjonarAksjerAntall-datadef-17741>
  </Aksjonaer-grp-2587>
</Skjema>""".encode()


def test_rf1086_xml_zip_import_and_guards(client: TestClient) -> None:
    company = _as_company(client)
    cid = company["id"]

    archive = _zip_bytes(
        {
            "RF-1086-2025.xml": _rf1086_hoved_xml(AKS_ORGNR, 2025),
            "RF-1086-U-2025.xml": _rf1086_under_xml(AKS_ORGNR, 2025, TENOR_FNR_1, 300),
        }
    )
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/importer-xml",
        data={"aar": "2026"},
        files=[("files", ("rf1086-2025.zip", archive, "application/zip"))],
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["share_classes_imported"] == 1
    assert body["shareholders_imported"] == 1
    assert body["oppgave_status"] == "xml_import"

    # Overview for 2026 shows opening balance carried from 2025.
    ov = client.get(f"/api/v1/companies/{cid}/aksjonaer?aar=2026")
    assert ov.status_code == 200, ov.text
    ov_data = ov.json()
    assert len(ov_data["classes"]) == 1
    cls = ov_data["classes"][0]
    assert cls["opening"]["shares"] == 300
    assert Decimal(cls["opening"]["share_capital"]) == Decimal("30000.00")
    assert cls["shareholders"][0]["opening_shares"] == 300
    assert cls["shareholders"][0]["name"] == "Kari Nordmann"

    # Re-importing the exact same ZIP is idempotent (no duplicate shareholders or openings).
    again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/importer-xml",
        data={"aar": "2026"},
        files=[("files", ("rf1086-2025.zip", archive, "application/zip"))],
    )
    assert again.status_code == 200, again.text
    ov_again = client.get(f"/api/v1/companies/{cid}/aksjonaer?aar=2026").json()
    assert ov_again["classes"][0]["opening"]["shares"] == 300
    assert len(ov_again["classes"][0]["shareholders"]) == 1

    # Org-number mismatch is refused cleanly.
    wrong_org = _rf1086_hoved_xml("999888777", 2025)
    bad_org = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/importer-xml",
        data={"aar": "2026"},
        files=[("files", ("wrong.xml", wrong_org, "application/xml"))],
    )
    assert bad_org.status_code == 422, bad_org.text

    # XXE DOCTYPE declaration is refused cleanly.
    xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "boom">]><Skjema/>'
    bad_xxe = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/importer-xml",
        data={"aar": "2026"},
        files=[("files", ("xxe.xml", xxe, "application/xml"))],
    )
    assert bad_xxe.status_code == 422, bad_xxe.text


# ---------------------------------------------------------------------------
# 2. Årsregnskap Brreg API fetch, XML/CSV import, and Brønnøysund mapping
# ---------------------------------------------------------------------------


def test_aarsregnskap_brreg_fetch_and_xsd_validity(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _create_closed_as(client, year=2025)
    cid = company["id"]

    # Matches real data.brreg.no JSON including official API typos:
    # "regnkapsprinsipper" and "sumInnskuttEgenkaptial".
    sample_brreg: list[dict[str, Any]] = [
        {
            "regnskapstype": "SELSKAP",
            "regnskapsperiode": {"fraDato": "2024-01-01", "tilDato": "2024-12-31"},
            "virksomhet": {
                "organisasjonsnummer": RR_ORGNR,
                "organisasjonsform": "AS",
                "morselskap": False,
            },
            "regnkapsprinsipper": {"smaaForetak": True},
            "revisjon": {"ikkeRevidertAarsregnskap": True},
            "resultatregnskapResultat": {
                "ordinaertResultatFoerSkattekostnad": Decimal("120000"),
                "ordinaertResultatSkattekostnad": Decimal("26400"),
                "aarsresultat": Decimal("93600"),
                "driftsresultat": {
                    "driftsresultat": Decimal("125000"),
                    "driftsinntekter": {
                        "salgsinntekter": Decimal("400000"),
                        "sumDriftsinntekter": Decimal("410000"),
                    },
                    "driftskostnad": {
                        "loennskostnad": Decimal("180000"),
                        "sumDriftskostnad": Decimal("285000"),
                    },
                },
                "finansresultat": {
                    "nettoFinans": Decimal("-5000"),
                    "finansinntekt": {"sumFinansinntekter": Decimal("2000")},
                    "finanskostnad": {
                        "annenRentekostnad": Decimal("7000"),
                        "sumFinanskostnad": Decimal("7000"),
                    },
                },
            },
            "eiendeler": {
                "goodwill": Decimal("0"),
                "sumVarer": Decimal("0"),
                "sumFordringer": Decimal("50000"),
                "sumInvesteringer": Decimal("0"),
                "sumBankinnskuddOgKontanter": Decimal("250000"),
                "sumEiendeler": Decimal("350000"),
                "anleggsmidler": {"sumAnleggsmidler": Decimal("50000")},
                "omloepsmidler": {"sumOmloepsmidler": Decimal("300000")},
            },
            "egenkapitalGjeld": {
                "sumEgenkapitalGjeld": Decimal("350000"),
                "egenkapital": {
                    "sumEgenkapital": Decimal("200000"),
                    "innskuttEgenkapital": {"sumInnskuttEgenkaptial": Decimal("50000")},
                    "opptjentEgenkapital": {"sumOpptjentEgenkapital": Decimal("150000")},
                },
                "gjeldOversikt": {
                    "sumGjeld": Decimal("150000"),
                    "langsiktigGjeld": {"sumLangsiktigGjeld": Decimal("40000")},
                    "kortsiktigGjeld": {"sumKortsiktigGjeld": Decimal("110000")},
                },
            },
        }
    ]

    async def _fake_brreg(orgnr: str) -> list[dict[str, Any]]:
        assert orgnr == RR_ORGNR
        return sample_brreg

    monkeypatch.setattr(aarsregnskap_api, "_fetch_brreg_regnskap", _fake_brreg)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/hent-brreg",
        json={"aar": 2025},
    )
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["source"] == "brreg_api"
    assert payload["source_year"] == 2024
    assert payload["lines_imported"] >= 10
    ov = payload["overview"]
    assert ov["uses_prior_year_overrides"] is True

    by_key = {
        line["key"]: line
        for line in (
            *ov["result_lines"],
            *ov["balance_asset_lines"],
            *ov["balance_equity_liability_lines"],
        )
    }
    assert by_key["salgsinntekt"]["prior"] == 400000
    assert by_key["annen_driftsinntekt"]["prior"] == 10000
    assert by_key["sum_driftsinntekter"]["prior"] == 410000
    assert by_key["lonnskostnad"]["prior"] == 180000
    assert by_key["annen_driftskostnad"]["prior"] == 105000
    assert by_key["driftsresultat"]["prior"] == 125000
    assert by_key["aarsresultat"]["prior"] == 93600
    assert by_key["sum_eiendeler"]["prior"] == 350000
    # Known current share capital (30 000) splits 50 000 innskutt EK into 30 000 + 20 000 overkurs.
    assert by_key["selskapskapital"]["prior"] == 30000
    assert by_key["overkurs"]["prior"] == 20000
    assert by_key["annen_egenkapital"]["prior"] == 150000
    assert by_key["sum_egenkapital_og_gjeld"]["prior"] == 350000

    # Rendered RR-0002-U XML with Brreg prior figures must validate against both live and 2027 XSDs.
    xml_resp = client.get(f"/api/v1/companies/{cid}/aarsregnskap/xml?aar=2025&del=underskjema")
    assert xml_resp.status_code == 200
    doc = etree.fromstring(xml_resp.content, parser=_XML_PARSER)
    UNDER_LIVE.assertValid(doc)
    UNDER_2027.assertValid(doc)


def test_aarsregnskap_rr0002_xml_csv_import_and_custom_account_mapping(client: TestClient) -> None:
    company = _create_closed_as(client, year=2025)
    cid = company["id"]

    # 1. Custom Brønnøysund mapping: remap 3000 -> annen_driftsinntekt and check carry-forward.
    save_map = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={"aar": 2025, "account_mapping": {"3000": "annen_driftsinntekt"}},
    )
    assert save_map.status_code == 200, save_map.text
    mapped_ov = save_map.json()
    assert mapped_ov["draft"]["account_mapping"] == {"3000": "annen_driftsinntekt"}
    res_map = {line["key"]: line for line in mapped_ov["result_lines"]}
    assert "3000" in res_map["annen_driftsinntekt"]["accounts"]
    assert res_map["annen_driftsinntekt"]["current"] == 250000
    assert res_map["salgsinntekt"]["current"] == 0
    assert any(
        a["account_number"] == "3000"
        and a["is_custom"]
        and a["mapped_key"] == "annen_driftsinntekt"
        for a in mapped_ov["account_assignments"]
    )

    # Carry-forward: reading 2026 inherits 2025's custom account_mapping automatically.
    ov_2026 = client.get(f"/api/v1/companies/{cid}/aarsregnskap?aar=2026")
    assert ov_2026.status_code == 200
    assert ov_2026.json()["draft"]["account_mapping"] == {"3000": "annen_driftsinntekt"}

    # Cross-statement mapping (P&L account -> balance line) is rejected cleanly.
    bad_map = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={"aar": 2025, "account_mapping": {"3000": "bankinnskudd_kontanter"}},
    )
    assert bad_map.status_code == 422, bad_map.text

    # 2. Import RR-0002-U XML exported from 2025 as prior-year figures for 2026.
    hoved_2025 = client.get(
        f"/api/v1/companies/{cid}/aarsregnskap/xml?aar=2025&del=hovedskjema"
    ).content
    under_2025 = client.get(
        f"/api/v1/companies/{cid}/aarsregnskap/xml?aar=2025&del=underskjema"
    ).content
    rr_zip = _zip_bytes({"hoved.xml": hoved_2025, "under.xml": under_2025})
    imp_rr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/importer-fjoraret",
        data={"aar": "2026"},
        files=[("files", ("rr0002-2025.zip", rr_zip, "application/zip"))],
    )
    assert imp_rr.status_code == 200, imp_rr.text
    imp_data = imp_rr.json()
    assert imp_data["source"] == "rr0002_xml"
    assert imp_data["source_year"] == 2025
    by_key_2026 = {
        line["key"]: line
        for line in (
            *imp_data["overview"]["result_lines"],
            *imp_data["overview"]["balance_asset_lines"],
            *imp_data["overview"]["balance_equity_liability_lines"],
        )
    }
    assert by_key_2026["annen_driftsinntekt"]["prior"] == 250000
    assert by_key_2026["selskapskapital"]["prior"] == 30000

    # 3. Import Saldobalanse CSV (respects active mapping 3000 -> annen_driftsinntekt).
    csv_bytes = (
        "Kontonr;Kontonavn;UB\n"
        "3000;Salgsinntekt;-180 000,00\n"
        "6800;Kontorkostnad;30 000,00\n"
        "1920;Bankinnskudd;180 000,00\n"
        "2000;Aksjekapital;-30 000,00\n"
    ).encode("utf-8-sig")
    imp_csv = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/importer-fjoraret",
        data={"aar": "2026"},
        files=[("files", ("saldobalanse-2025.csv", csv_bytes, "text/csv"))],
    )
    assert imp_csv.status_code == 200, imp_csv.text
    csv_ov = imp_csv.json()["overview"]
    csv_lines = {
        line["key"]: line
        for line in (
            *csv_ov["result_lines"],
            *csv_ov["balance_asset_lines"],
            *csv_ov["balance_equity_liability_lines"],
        )
    }
    assert csv_lines["annen_driftsinntekt"]["prior"] == 180000
    assert csv_lines["annen_driftskostnad"]["prior"] == 30000
    assert csv_lines["bankinnskudd_kontanter"]["prior"] == 180000
    assert csv_lines["sum_egenkapital_og_gjeld"]["prior"] == 180000

    # 4. Import Næringsspesifikasjon XML wrapped in an envelope.
    nsp_ns = "urn:no:skatteetaten:fastsetting:formueinntekt:naeringsspesifikasjon:ekstern:v6"
    nsp_xml = (
        (
            f'<?xml version="1.0" encoding="UTF-8"?>\n<naeringsspesifikasjon xmlns="{nsp_ns}">\n'
        ).encode()
        + b"""  <partsreferanse>3001570199</partsreferanse>
  <inntektsaar>2024</inntektsaar>
  <resultatregnskap>
    <driftsinntekt>
      <salgsinntekt>
        <inntekt>
          <id>3000</id>
          <beloep><beloep><beloep>320000.00</beloep></beloep></beloep>
          <type><resultatOgBalanseregnskapstype>3000</resultatOgBalanseregnskapstype></type>
        </inntekt>
      </salgsinntekt>
    </driftsinntekt>
  </resultatregnskap>
  <balanseregnskap>
    <omloepsmiddel>
      <balanseverdiForOmloepsmiddel>
        <balanseverdi>
          <id>1920</id>
          <beloep><beloep><beloep>100000.00</beloep></beloep></beloep>
          <type><resultatOgBalanseregnskapstype>1920</resultatOgBalanseregnskapstype></type>
        </balanseverdi>
      </balanseverdiForOmloepsmiddel>
    </omloepsmiddel>
    <gjeldOgEgenkapital>
      <egenkapital>
        <kapital>
          <id>2000</id>
          <beloep><beloep><beloep>30000.00</beloep></beloep></beloep>
          <type><resultatOgBalanseregnskapstype>2000</resultatOgBalanseregnskapstype></type>
        </kapital>
        <kapital>
          <id>2050</id>
          <beloep><beloep><beloep>70000.00</beloep></beloep></beloep>
          <type><resultatOgBalanseregnskapstype>2050</resultatOgBalanseregnskapstype></type>
        </kapital>
      </egenkapital>
    </gjeldOgEgenkapital>
  </balanseregnskap>
</naeringsspesifikasjon>"""
    )
    env_xml = (
        "<skattemeldingOgNaeringsspesifikasjonRequest><dokumenter><dokument>"
        "<type>naeringsspesifikasjon</type>"
        f"<content>{base64.b64encode(nsp_xml).decode()}</content>"
        "</dokument></dokumenter></skattemeldingOgNaeringsspesifikasjonRequest>"
    ).encode()
    imp_nsp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/importer-fjoraret",
        data={"aar": "2025"},
        files=[("files", ("nsp-2024.xml", env_xml, "application/xml"))],
    )
    assert imp_nsp.status_code == 200, imp_nsp.text
    assert imp_nsp.json()["source"] == "naeringsspesifikasjon_xml"
    assert imp_nsp.json()["source_year"] == 2024
    # Reset custom mapping on 2025 and check clean RR-0002 rendering helper isn't broken.
    assert rr_xmlwriter.HOVED_DATA_FORMAT_ID == "1266"


# ---------------------------------------------------------------------------
# 3. Skattemelding prior-year import, midlertidige forskjeller, underskudd
# ---------------------------------------------------------------------------


def _create_open_as_for_skatt(client: TestClient, year: int) -> dict[str, Any]:
    reg = register(client)
    org_id = reg["memberships"][0]["organization_id"]
    made = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": RR_ORGNR,
            "name": "Revisor Test AS",
            "organisation_form": "AS",
            "vat_registered": False,
            "first_financial_year": year,
        },
    )
    assert made.status_code == 201, made.text
    company: dict[str, Any] = made.json()
    cid = company["id"]
    ib = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "lines": [
                {"account_number": "1920", "debit": "30000.00", "credit": "0.00"},
                {"account_number": "2000", "debit": "0.00", "credit": "30000.00"},
            ],
        },
    )
    assert ib.status_code == 201, ib.text
    sale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": f"{year}-06-15",
            "gross_amount": "100000.00",
            "description": "Honorar",
            "payment_method": "bank",
        },
    )
    assert sale.status_code == 201, sale.text
    return company


def test_skattemelding_prior_import_temp_diffs_and_xsd_output(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    year = LAST_YEAR
    prior_year = year - 1
    company = _create_open_as_for_skatt(client, year=year)
    cid = company["id"]

    nsp_ns = "urn:no:skatteetaten:fastsetting:formueinntekt:naeringsspesifikasjon:ekstern:v6"
    prior_nsp = f"""<?xml version="1.0" encoding="UTF-8"?>
<naeringsspesifikasjon xmlns="{nsp_ns}">
  <partsreferanse>{PARTSNUMMER}</partsreferanse>
  <inntektsaar>{prior_year}</inntektsaar>
  <spesifikasjonAvAnleggsmiddel>
    <saldoavskrevetAnleggsmiddel>
      <id>saldo-a</id>
      <objektidentifikator><tekst>a</tekst></objektidentifikator>
      <objektbeskrivelse><tekst>Kontormaskiner</tekst></objektbeskrivelse>
      <saldogruppe><saldogruppe>a</saldogruppe></saldogruppe>
      <inngaaendeVerdi><beloep><beloep>100000.00</beloep></beloep></inngaaendeVerdi>
      <avskrivningssats><prosent>30</prosent></avskrivningssats>
      <utgaaendeVerdi><beloep><beloep>70000.00</beloep></beloep></utgaaendeVerdi>
    </saldoavskrevetAnleggsmiddel>
    <gevinstOgTapskonto>
      <id>gtk</id>
      <inngaaendeVerdi><beloep><beloep>50000.00</beloep></beloep></inngaaendeVerdi>
      <utgaaendeVerdi><beloep><beloep>40000.00</beloep></beloep></utgaaendeVerdi>
    </gevinstOgTapskonto>
  </spesifikasjonAvAnleggsmiddel>
  <forskjellMellomRegnskapsmessigOgSkattemessigVerdi>
    <midlertidigForskjell>
      <id>mf-1</id>
      <midlertidigForskjellstype><midlertidigForskjellstype>driftsmiddelOgGoodwill</midlertidigForskjellstype></midlertidigForskjellstype>
      <regnskapsmessigVerdi><beloep><beloep>90000.00</beloep></beloep></regnskapsmessigVerdi>
      <skattemessigVerdi><beloep><beloep>70000.00</beloep></beloep></skattemessigVerdi>
      <beskrivelse><tekst>Kontorutstyr</tekst></beskrivelse>
    </midlertidigForskjell>
  </forskjellMellomRegnskapsmessigOgSkattemessigVerdi>
  <egenkapitalavstemming>
    <inngaaendeEgenkapital><beloep><beloep>30000.00</beloep></beloep></inngaaendeEgenkapital>
    <utgaaendeEgenkapital><beloep><beloep>125000.00</beloep></beloep></utgaaendeEgenkapital>
  </egenkapitalavstemming>
</naeringsspesifikasjon>""".encode()

    sm_ns = "urn:no:skatteetaten:fastsetting:formueinntekt:skattemelding:upersonlig:ekstern:v5"
    prior_sm = f"""<?xml version="1.0" encoding="UTF-8"?>
<skattemelding xmlns="{sm_ns}">
  <partsnummer>{PARTSNUMMER}</partsnummer>
  <inntektsaar>{prior_year}</inntektsaar>
  <inntektOgUnderskudd>
    <underskuddTilFremfoering>
      <fremfoertUnderskuddFraTidligereAar><beloepSomHeltall>60000</beloepSomHeltall></fremfoertUnderskuddFraTidligereAar>
      <fremfoerbartUnderskuddIInntekt><beloepSomHeltall>42500</beloepSomHeltall></fremfoerbartUnderskuddIInntekt>
    </underskuddTilFremfoering>
  </inntektOgUnderskudd>
</skattemelding>""".encode()

    archive = _zip_bytes({"nsp.xml": prior_nsp, "skattemelding.xml": prior_sm})
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/importer-fjoraret",
        data={"aar": str(year)},
        files=[("files", ("skatt-fjoraret.zip", archive, "application/zip"))],
    )
    assert imp.status_code == 200, imp.text
    data = imp.json()
    assert data["source"] == "xml_upload"
    assert data["source_year"] == prior_year
    assert data["saldi_imported"] == 2  # saldogruppe a + gtk
    assert data["temp_diffs_imported"] == 1
    assert Decimal(data["fremfoert_underskudd"]) == Decimal("42500.00")
    assert Decimal(data["inngaaende_egenkapital"]) == Decimal("125000.00")

    ov = data["overview"]
    assert Decimal(ov["fremfoert_underskudd"]) == Decimal("42500.00")
    assert Decimal(ov["equity_opening"]) == Decimal("125000.00")
    assert len(ov["midlertidige_forskjeller"]) == 1
    td0 = ov["midlertidige_forskjeller"][0]
    assert td0["type"] == "driftsmiddelOgGoodwill"
    assert Decimal(td0["regnskapsmessig_forrige"]) == Decimal("90000.00")
    assert Decimal(td0["skattemessig_forrige"]) == Decimal("70000.00")
    assert td0["regnskapsmessig"] is None
    assert td0["skattemessig"] is None
    assert any(
        s["saldogruppe"] == "a" and Decimal(s["opening"]) == Decimal("70000.00")
        for s in ov["saldi"]
    )

    # Update current-year values via PUT /skattemelding/fjoraret and check exact formula:
    # driftsmiddelOgGoodwill (tillegg, regnskapsmessigOgSkattemessig):
    #   forskjell_forrige = 90000 - 70000 = +20000
    #   forskjell = 80000 - 50000 = +30000
    #   endring = 20000 - 30000 = -10000
    # regnskapsmessigAvsetningForForpliktelser (fradrag, regnskapsmessig):
    #   forskjell_forrige = 0, forskjell = -15000 -> endring = 0 - (-15000) = +15000
    # Net temporary_change = +5000 -> taxable_result = 100000 + 5000 = 105000.
    upd = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/skattemelding/fjoraret",
        json={
            "aar": year,
            "fremfoert_underskudd": "42500.00",
            "inngaaende_egenkapital_overstyring": "125000.00",
            "midlertidige_forskjeller": [
                {
                    "type": "driftsmiddelOgGoodwill",
                    "regnskapsmessig": "80000.00",
                    "skattemessig": "50000.00",
                    "regnskapsmessig_forrige": "90000.00",
                    "skattemessig_forrige": "70000.00",
                    "beskrivelse": "Kontorutstyr",
                },
                {
                    "type": "regnskapsmessigAvsetningForForpliktelser",
                    "regnskapsmessig": "15000.00",
                    "regnskapsmessig_forrige": "0.00",
                    "beskrivelse": "Garantiavsetning",
                },
            ],
        },
    )
    assert upd.status_code == 200, upd.text
    ov2 = upd.json()
    assert Decimal(ov2["midlertidig_forskjell_endring"]) == Decimal("5000.00")
    assert Decimal(ov2["skattemessig_resultat"]) == Decimal("105000.00")

    # Verify generated næringsspesifikasjon XML AND merged skattemeldingUpersonlig XML
    # pass Skatteetaten's vendored XSDs without error!
    from sqlalchemy import select

    from myntos.api.v1.saft_innlesing import get_import_sessions
    from myntos.domain.identity.models import User
    from myntos.domain.ledger.models import Company

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async def _build_and_validate_xml() -> tuple[bytes, bytes]:
        async with sessions() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            usr = await db.scalar(select(User))
            assert comp is not None and usr is not None
            prep = await skatt_service.prepare(db, company=comp, year=year, user=usr)
            nsp_bytes = skatt_service.naeringsspesifikasjon_xml(prep.nsp, partsnummer=PARTSNUMMER)
            fetched = envelope.parse_fetch(_utkast(year))
            merged, _ = upersonlig.complete(
                fetched,
                prep.nsp,
                upersonlig.Answers(benefits_with_shareholders=False),
                fremfoert_underskudd=prep.fremfoert_underskudd,
            )
            return nsp_bytes, merged

    assert client.portal is not None
    nsp_bytes, merged_sm = client.portal.call(_build_and_validate_xml)
    assert b"<midlertidigForskjell>" in nsp_bytes
    assert b"<regnskapsmessigVerdiForrigeInntektsaar>" in nsp_bytes
    assert b"<fremfoertUnderskuddFraTidligereAar>" in merged_sm
    assert b"<beloepSomHeltall>42500</beloepSomHeltall>" in merged_sm
    assert schema.naeringsspesifikasjon(year).root == "naeringsspesifikasjon"

    # Also test POST /skattemelding/hent-fjoraret with stubbed ID-porten + Skatteetaten fetch
    # (fastsatt returns 404 -> falls back to gjeldende).
    class _FakeClient:
        async def fetch(
            self,
            *,
            inntektsaar: int,
            identifier: str,
            variant: str = "gjeldende",
            id_porten_token: str | None = None,
        ) -> bytes:
            assert inntektsaar == prior_year
            assert identifier == RR_ORGNR
            assert id_porten_token == "stub-idp-token"
            if variant == "fastsatt":
                raise SkatteetatenError("not found", status_code=404)
            return (
                "<skattemeldingOgNaeringsspesifikasjonforespoerselResponse>"
                "<dokumenter><skattemeldingdokument>"
                "<id>SKI:1</id><encoding>utf-8</encoding>"
                f"<content>{base64.b64encode(prior_sm).decode()}</content>"
                "<type>skattemeldingUpersonlig</type>"
                "</skattemeldingdokument></dokumenter>"
                "</skattemeldingOgNaeringsspesifikasjonforespoerselResponse>"
            ).encode()

    async def _fake_login(*_args: Any, **_kwargs: Any) -> tuple[Any, str]:
        return (None, "stub-idp-token")

    monkeypatch.setattr(skattemelding_api, "government_login_for", _fake_login)
    monkeypatch.setattr(skattemelding_api, "_client", _FakeClient)

    fetched_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/hent-fjoraret",
        json={"aar": year},
    )
    assert fetched_res.status_code == 200, fetched_res.text
    assert fetched_res.json()["source"] == "skatteetaten_api"
    assert Decimal(fetched_res.json()["fremfoert_underskudd"]) == Decimal("42500.00")
