"""ENK farm tax cards (jordbrukskonto, tømmerkonto, jordbruksfradrag) and XSD validation.

Tests:
1. Statutory calculations and bounds for 2025 (85 % jordbrukskonto; 95 800 + 38 %,
   cap 200 850 jordbruksfradrag) and 2026 (80 % jordbrukskonto; 99 600 + 38 %,
   cap 208 900 jordbruksfradrag), plus tømmerkonto (§ 14-81) 20 % / 30 000 kr rules
   and exact spouse split arithmetic.
2. API endpoints (GET/PUT /companies/{id}/landbruk/skattekort), add-on & ENK guards,
   carry-forward opening balance suggestions, role permissions, and agent keys.
3. Strict lxml XMLSchema validation of ENK næringsspesifikasjon AND personal
   skattemelding against BOTH 2025 (v6/v13) and 2026 (v7/v14) vendored XSDs,
   including end-to-end ``POST .../skattemelding/kontroll``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from myntos.domain.arsoppgjor import skattekort
from myntos.skattemelding import envelope, naeringsspesifikasjon, personlig, schema, service
from tests.conftest import agent_header, join_company, register, write
from tests.test_arsoppgjor_api import _line, _post_opening
from tests.test_cashflow_api import record
from tests.test_skattemelding_api import (
    LAST_YEAR,
    PARTSNUMMER,
    Skatteetaten,
    _envelope_documents,
    _register_snapshot,
    skatteetaten,  # noqa: F401 - pytest fixture
)

_PARSER = etree.XMLParser(resolve_entities=False, no_network=True)
_XSD_DIR = Path(schema.__file__).parent / "xsd"


def _farm(
    client: TestClient,
    *,
    year: int = 2025,
    form: str = "ENK",
    landbruk: bool = True,
    email: str = "gard@example.no",
    orgnr: str = "910000004",
) -> dict[str, Any]:
    session = register(client, email)
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": "Fjordgard ENK",
            "first_financial_year": year,
            "organisation_form": form,
            "vat_registered": True,
        },
    )
    assert response.status_code == 201, response.text
    company: dict[str, Any] = response.json()
    if landbruk:
        switched = write(
            client,
            "PUT",
            f"/api/v1/companies/{company['id']}/landbruk",
            json={"enabled": True},
        )
        assert switched.status_code == 200, switched.text
    return company


# --- 1. Pure statutory calculations -------------------------------------------------


def test_jordbrukskonto_rates_differ_between_2025_and_2026() -> None:
    jk25 = skattekort.compute_jordbrukskonto(
        year=2025,
        aktiv=True,
        inngaaende_saldo=Decimal("0.00"),
        overfoert_fra_drift=Decimal("400000.00"),
        valgt_sats=None,
    )
    assert jk25.lovfestet_sats == Decimal("85")
    assert (jk25.min_sats, jk25.max_sats, jk25.valgt_sats) == (
        Decimal("85"),
        Decimal("100"),
        Decimal("85"),
    )
    assert jk25.inntektsfoering == Decimal("340000.00")
    assert jk25.fradragsfoering == Decimal("0.00")
    assert jk25.utgaaende_saldo == Decimal("60000.00")
    assert jk25.skattemessig_effekt == Decimal("-60000.00")

    jk26 = skattekort.compute_jordbrukskonto(
        year=2026,
        aktiv=True,
        inngaaende_saldo=Decimal("60000.00"),
        overfoert_fra_drift=Decimal("140000.00"),
        valgt_sats=None,
    )
    assert jk26.lovfestet_sats == Decimal("80")
    assert (jk26.min_sats, jk26.max_sats, jk26.valgt_sats) == (
        Decimal("80"),
        Decimal("100"),
        Decimal("80"),
    )
    assert jk26.grunnlag == Decimal("200000.00")
    assert jk26.inntektsfoering == Decimal("160000.00")
    assert jk26.utgaaende_saldo == Decimal("40000.00")
    assert jk26.skattemessig_effekt == Decimal("20000.00")

    # Deficit on jordbrukskonto in 2026: may deduct at most 80 %.
    jk_loss = skattekort.compute_jordbrukskonto(
        year=2026,
        aktiv=True,
        inngaaende_saldo=Decimal("0.00"),
        overfoert_fra_drift=Decimal("-100000.00"),
        valgt_sats=Decimal("50"),
    )
    assert (jk_loss.min_sats, jk_loss.max_sats) == (Decimal("0"), Decimal("80"))
    assert jk_loss.fradragsfoering == Decimal("50000.00")
    assert jk_loss.utgaaende_saldo == Decimal("-50000.00")
    assert jk_loss.skattemessig_effekt == Decimal("50000.00")


def test_toemmerkonto_statutory_bounds_and_small_balance_threshold() -> None:
    tk_large = skattekort.compute_toemmerkonto(
        aktiv=True,
        inngaaende_saldo=Decimal("50000.00"),
        overfoert_fra_skogbruk=Decimal("150000.00"),
        valgt_sats=None,
    )
    assert (tk_large.min_sats, tk_large.max_sats, tk_large.valgt_sats) == (
        Decimal("20"),
        Decimal("100"),
        Decimal("20"),
    )
    assert tk_large.inntektsfoering == Decimal("40000.00")
    assert tk_large.utgaaende_saldo == Decimal("160000.00")
    assert tk_large.skattemessig_effekt == Decimal("-110000.00")

    tk_small_pos = skattekort.compute_toemmerkonto(
        aktiv=True,
        inngaaende_saldo=Decimal("0.00"),
        overfoert_fra_skogbruk=Decimal("25000.00"),
        valgt_sats=None,
    )
    assert (tk_small_pos.min_sats, tk_small_pos.max_sats, tk_small_pos.valgt_sats) == (
        Decimal("100"),
        Decimal("100"),
        Decimal("100"),
    )
    assert tk_small_pos.inntektsfoering == Decimal("25000.00")
    assert tk_small_pos.utgaaende_saldo == Decimal("0.00")

    tk_neg_large = skattekort.compute_toemmerkonto(
        aktiv=True,
        inngaaende_saldo=Decimal("0.00"),
        overfoert_fra_skogbruk=Decimal("-100000.00"),
        valgt_sats=None,
    )
    assert (tk_neg_large.min_sats, tk_neg_large.max_sats, tk_neg_large.valgt_sats) == (
        Decimal("0"),
        Decimal("20"),
        Decimal("20"),
    )
    assert tk_neg_large.fradragsfoering == Decimal("20000.00")
    assert tk_neg_large.utgaaende_saldo == Decimal("-80000.00")


def test_jordbruksfradrag_2025_2026_and_spouse_split() -> None:
    # 2025: 95 800 + 38 % of (200 000 - 95 800) = 95 800 + 39 596 = 135 396
    jf25 = skattekort.compute_jordbruksfradrag(
        year=2025,
        vilkaar_oppfylt=True,
        grunnlag_fra_regnskap=Decimal("200000.00"),
        grunnlag_overstyrt=None,
        ektefelle_andel_prosent=Decimal("33.33"),
    )
    assert jf25.totalt_fradrag == Decimal("135396.00")
    assert jf25.ektefelle_fradrag + jf25.innehaver_fradrag == jf25.totalt_fradrag
    assert jf25.ektefelle_andel_prosent == Decimal("33.33")
    assert jf25.innehaver_andel_prosent == Decimal("66.67")

    # 2025 cap: 200 850 kr
    jf25_cap = skattekort.compute_jordbruksfradrag(
        year=2025,
        vilkaar_oppfylt=True,
        grunnlag_fra_regnskap=Decimal("800000.00"),
        grunnlag_overstyrt=None,
        ektefelle_andel_prosent=Decimal("0"),
    )
    assert jf25_cap.totalt_fradrag == Decimal("200850.00")

    # 2026: 99 600 + 38 % of excess, cap 208 900 kr
    jf26_low = skattekort.compute_jordbruksfradrag(
        year=2026,
        vilkaar_oppfylt=True,
        grunnlag_fra_regnskap=Decimal("70000.00"),
        grunnlag_overstyrt=None,
        ektefelle_andel_prosent=Decimal("0"),
    )
    assert jf26_low.totalt_fradrag == Decimal("70000.00")

    jf26_cap = skattekort.compute_jordbruksfradrag(
        year=2026,
        vilkaar_oppfylt=True,
        grunnlag_fra_regnskap=Decimal("900000.00"),
        grunnlag_overstyrt=None,
        ektefelle_andel_prosent=Decimal("50"),
    )
    assert jf26_cap.totalt_fradrag == Decimal("208900.00")
    assert jf26_cap.innehaver_fradrag == Decimal("104450.00")
    assert jf26_cap.ektefelle_fradrag == Decimal("104450.00")

    # Disabled criteria or negative basis gives 0
    jf_off = skattekort.compute_jordbruksfradrag(
        year=2026,
        vilkaar_oppfylt=False,
        grunnlag_fra_regnskap=Decimal("500000.00"),
        grunnlag_overstyrt=None,
        ektefelle_andel_prosent=Decimal("0"),
    )
    assert jf_off.totalt_fradrag == Decimal("0.00")


# --- 2. HTTP API, statutory validation, carry-forward, and permissions --------------


def test_farm_tax_card_api_guards_bounds_and_carry_forward(client: TestClient) -> None:
    non_farm = _farm(client, landbruk=False, email="nonfarm@example.no", orgnr="910000004")
    r = client.get(f"/api/v1/companies/{non_farm['id']}/landbruk/skattekort?aar=2025")
    assert r.status_code == 409
    assert r.json()["code"] == "segment_not_enabled"

    farm_as = _farm(client, form="AS", landbruk=True, email="farmas@example.no", orgnr="910000012")
    r_as = client.get(f"/api/v1/companies/{farm_as['id']}/landbruk/skattekort?aar=2025")
    assert r_as.status_code == 200
    assert r_as.json()["allowed"] is False
    assert "ENK" in r_as.json()["refusal"]
    put_as = write(
        client,
        "PUT",
        f"/api/v1/companies/{farm_as['id']}/landbruk/skattekort",
        json={"aar": 2025, "jordbrukskonto_aktiv": True},
    )
    assert put_as.status_code == 422
    assert put_as.json()["code"] == "invalid_farm_tax_card"

    farm = _farm(client, year=2025, form="ENK", email="enkfarm@example.no", orgnr="915933149")
    cid = farm["id"]

    # Reject rate below 85 % in 2025 for positive jordbrukskonto
    bad_2025 = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/landbruk/skattekort",
        json={
            "aar": 2025,
            "kommunenummer": "1120",
            "jordbrukskonto_aktiv": True,
            "jordbruk_overfoert_fra_drift": "300000.00",
            "jordbruk_sats": "80",
        },
    )
    assert bad_2025.status_code == 422
    assert bad_2025.json()["code"] == "invalid_farm_tax_card"
    assert "85" in bad_2025.json()["detail"]

    # Reject small positive tømmerkonto below 30 000 with rate < 100 %
    bad_tk = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/landbruk/skattekort",
        json={
            "aar": 2025,
            "toemmerkonto_aktiv": True,
            "toemmer_overfoert_fra_skogbruk": "20000.00",
            "toemmer_sats": "20",
        },
    )
    assert bad_tk.status_code == 422
    assert "30 000" in bad_tk.json()["detail"]

    # Reject jordbrukskonto before 2025
    bad_year = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/landbruk/skattekort",
        json={"aar": 2024, "jordbrukskonto_aktiv": True},
    )
    assert bad_year.status_code == 422

    # Save valid 2025 card with both jordbrukskonto (85 %) and tømmerkonto (20 %) + spouse split
    saved_2025 = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/landbruk/skattekort",
        json={
            "aar": 2025,
            "driftsenhet": "Nordgård ENK",
            "kommunenummer": "1119",
            "jordbrukskonto_aktiv": True,
            "jordbruk_inngaaende_saldo": "0.00",
            "jordbruk_overfoert_fra_drift": "400000.00",
            "jordbruk_sats": "85",
            "toemmerkonto_aktiv": True,
            "toemmer_inngaaende_saldo": "0.00",
            "toemmer_overfoert_fra_skogbruk": "100000.00",
            "toemmer_sats": "20",
            "jordbruksfradrag_vilkaar_oppfylt": True,
            "jordbruksfradrag_grunnlag_overstyrt": "350000.00",
            "ektefelle_andel_prosent": "40.00",
        },
    )
    assert saved_2025.status_code == 200, saved_2025.text
    body = saved_2025.json()
    assert body["saved"] is True
    assert body["driftsenhet"] == "Nordgård ENK"
    assert body["jordbrukskonto"]["utgaaende_saldo"] == "60000.00"
    assert body["toemmerkonto"]["utgaaende_saldo"] == "80000.00"
    assert body["jordbruksfradrag"]["totalt_fradrag"] == "192396.00"
    assert body["jordbruksfradrag"]["ektefelle_andel_prosent"] == "40.00"
    assert body["jordbruksfradrag"]["innehaver_andel_prosent"] == "60.00"

    # 2026 carries forward 2025 closing balances as suggested opening balances, and permits 80 %!
    state_2026 = client.get(f"/api/v1/companies/{cid}/landbruk/skattekort?aar=2026")
    assert state_2026.status_code == 200
    s26 = state_2026.json()
    assert s26["saved"] is False
    assert s26["jordbrukskonto"]["inngaaende_saldo"] == "60000.00"
    assert s26["jordbrukskonto"]["lovfestet_sats"] == "80"
    assert s26["toemmerkonto"]["inngaaende_saldo"] == "80000.00"
    assert s26["jordbruksfradrag"]["satser"]["maksimalt_fradrag"] == "208900.00"

    saved_2026 = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/landbruk/skattekort",
        json={
            "aar": 2026,
            "driftsenhet": "Nordgård ENK",
            "kommunenummer": "1119",
            "jordbrukskonto_aktiv": True,
            "jordbruk_inngaaende_saldo": "60000.00",
            "jordbruk_overfoert_fra_drift": "140000.00",
            "jordbruk_sats": "80",
        },
    )
    assert saved_2026.status_code == 200, saved_2026.text
    assert saved_2026.json()["jordbrukskonto"]["utgaaende_saldo"] == "40000.00"

    # Agent key with read can GET; write key can PUT
    read_hdr = agent_header(client, cid, scopes=("read",))
    assert (
        client.get(
            f"/api/v1/companies/{cid}/landbruk/skattekort?aar=2026", headers=read_hdr
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"/api/v1/companies/{cid}/landbruk/skattekort",
            json={"aar": 2026, "jordbrukskonto_aktiv": False},
            headers=read_hdr,
        ).status_code
        == 403
    )

    # Viewer cannot PUT
    join_company(client, cid, email="leser@example.no", role="viewer")
    assert client.get(f"/api/v1/companies/{cid}/landbruk/skattekort?aar=2025").status_code == 200
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/landbruk/skattekort",
            json={"aar": 2025, "jordbrukskonto_aktiv": False},
        ).status_code
        == 403
    )


# --- 3. Strict 2025 (v6/v13) and 2026 (v7/v14) Skatteetaten XSD validation ----------


@pytest.mark.parametrize("year", [2025, 2026])
def test_enk_farm_xml_validates_strictly_against_official_2025_and_2026_xsds(year: int) -> None:
    """Validate both næringsspesifikasjon and personal skattemelding with all 3 farm cards."""
    jk_rate = Decimal("85") if year == 2025 else Decimal("80")
    jk_summary = skattekort.compute_jordbrukskonto(
        year=year,
        aktiv=True,
        inngaaende_saldo=Decimal("50000.00"),
        overfoert_fra_drift=Decimal("250000.00"),
        valgt_sats=jk_rate,
    )
    tk_summary = skattekort.compute_toemmerkonto(
        aktiv=True,
        inngaaende_saldo=Decimal("20000.00"),
        overfoert_fra_skogbruk=Decimal("80000.00"),
        valgt_sats=Decimal("20"),
    )
    grunnlag = naeringsspesifikasjon.Grunnlag(
        year=year,
        start=date(year, 1, 1),
        end=date(year, 12, 31),
        organisation_form="ENK",
        year_closed=True,
        has_auditor=False,
        accounts=(
            naeringsspesifikasjon.AccountFigures(
                number="3071",
                name="Salgsinntekt melk",
                category="salgsinntekt",
                code="3000",
                opening=Decimal("0.00"),
                closing=Decimal("-450000.00"),
            ),
            naeringsspesifikasjon.AccountFigures(
                number="4000",
                name="Kraftfôr",
                category="varekostnad",
                code="4005",
                opening=Decimal("0.00"),
                closing=Decimal("100000.00"),
            ),
            naeringsspesifikasjon.AccountFigures(
                number="1450",
                name="Buskap",
                category="balanseverdiForOmloepsmiddel",
                code="1400",
                opening=Decimal("100000.00"),
                closing=Decimal("120000.00"),
            ),
            naeringsspesifikasjon.AccountFigures(
                number="1920",
                name="Bankinnskudd",
                category="balanseverdiForOmloepsmiddel",
                code="1920",
                opening=Decimal("50000.00"),
                closing=Decimal("380000.00"),
            ),
            naeringsspesifikasjon.AccountFigures(
                number="2050",
                name="Annen egenkapital",
                category="egenkapital",
                code="2050",
                opening=Decimal("-150000.00"),
                closing=Decimal("-500000.00"),
            ),
        ),
        farm_count_totals=(("buskap", Decimal("120000.00")),),
        jordbrukskonto=naeringsspesifikasjon.JordbrukskontoSpec(
            driftsenhet="Fjordgard",
            kommunenummer="1119",
            opening=jk_summary.inngaaende_saldo,
            transferred=jk_summary.overfoert_fra_drift,
            rate_percent=jk_summary.valgt_sats,
            basis=jk_summary.grunnlag,
            income=jk_summary.inntektsfoering,
            deduction=jk_summary.fradragsfoering,
            closing=jk_summary.utgaaende_saldo,
        ),
        toemmerkonto=naeringsspesifikasjon.ToemmerkontoSpec(
            driftsenhet="Fjordgard",
            opening=tk_summary.inngaaende_saldo,
            transferred=tk_summary.overfoert_fra_skogbruk,
            rate_percent=tk_summary.valgt_sats,
            basis=tk_summary.grunnlag,
            income=tk_summary.inntektsfoering,
            deduction=tk_summary.fradragsfoering,
            closing=tk_summary.utgaaende_saldo,
        ),
    )
    nsp = naeringsspesifikasjon.build(grunnlag)
    assert not nsp.blocked, nsp.findings
    assert nsp.result == Decimal("350000.00")
    assert nsp.temporary_change == jk_summary.skattemessig_effekt + tk_summary.skattemessig_effekt
    assert nsp.taxable_result == nsp.result + nsp.temporary_change

    answers = personlig.EnkAnswers(
        naeringstype="jordbrukGartneriPelsdyrnaeringMv",
        kommunenummer="1119",
        naeringsbeskrivelse="Melkeproduksjon og skogbruk",
        andel_innehaver=Decimal("60"),
    )
    formue_vals, _ = personlig.formue(nsp)
    pi, _ = personlig.compute_personinntekt(nsp, accounts=grunnlag.accounts, answers=answers)
    details = personlig.document_details(
        nsp, answers=answers, personinntekt=pi, formue_values=formue_vals
    )
    nsp_xml = service.naeringsspesifikasjon_xml(nsp, partsnummer=PARTSNUMMER, enk_details=details)
    nsp_schema = etree.XMLSchema(etree.parse(str(_XSD_DIR / schema.NAERINGSSPESIFIKASJON[year])))
    nsp_doc = etree.fromstring(nsp_xml, _PARSER)
    nsp_schema.assertValid(nsp_doc)
    assert (
        nsp_doc.find(".//{*}jordbruk/{*}jordbrukskonto/{*}driftsenhet/{*}tekst").text == "Fjordgard"
    )
    assert (
        nsp_doc.find(
            ".//{*}skogbruk/{*}skogOgToemmerkonto/{*}satsForInntektsfoeringOgInntektsfradrag/{*}prosent"
        ).text
        == "20"
    )
    assert nsp_doc.find(".//{*}spesifikasjonAvSkattemessigVarelager/{*}buskap") is not None

    # Validate personal skattemelding both with empty <naering> and with pre-existing <naering>
    p_ns = schema.skattemelding_personlig(year).namespace
    p_schema = etree.XMLSchema(etree.parse(str(_XSD_DIR / schema.SKATTEMELDING_PERSONLIG[year])))
    jf_in = personlig.JordbruksfradragXmlInput(vilkaar_oppfylt=True, kommunenummer="1119")

    for existing_naering in (
        "",
        "<naering><oppgavegiver><id>oppg-1</id>"
        "<oppgavegiversNavn><organisasjonsnavn>Tine SA</organisasjonsnavn></oppgavegiversNavn>"
        "</oppgavegiver></naering>",
    ):
        raw_personal = (
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<skattemelding xmlns="{p_ns}">'
            f"<partsreferanse>{PARTSNUMMER}</partsreferanse><inntektsaar>{year}</inntektsaar>"
            f"{existing_naering}</skattemelding>"
        ).encode()
        completed, _ = personlig.complete(
            envelope.FetchedMelding(
                id="SKI:1", type="skattemeldingPersonligUtkast", content=raw_personal
            ),
            nsp,
            jordbruksfradrag=jf_in,
        )
        p_doc = etree.fromstring(completed, _PARSER)
        p_schema.assertValid(p_doc)
        assert (
            p_doc.findtext(
                ".//{*}naering/{*}jordbruksfradrag/{*}vilkaarForJordbruksfradragErOppfylt/{*}boolsk"
            )
            == "true"
        )


def test_end_to_end_enk_farm_skattemelding_validation_includes_tax_cards(
    client: TestClient,
    database_url: str,
    skatteetaten: Skatteetaten,  # noqa: F811 - pytest fixture
) -> None:
    """Closed ENK farm year checks with Skatteetaten and emits valid farm XML cards."""
    company = _farm(client, year=LAST_YEAR, form="ENK", email="pilot@example.no")
    cid = company["id"]
    _register_snapshot(
        database_url,
        cid,
        auditor=None,
        unit={
            "orgnr": company["orgnr"],
            "municipality_number": "1119",
            "industry_code": "01.410",
            "industry_description": "Melkeproduksjon på storfe",
        },
    )
    _post_opening(
        client,
        cid,
        [_line("1920", debit="100000.00"), _line("2050", credit="100000.00")],
    )
    record(
        client,
        cid,
        type_code="landbruk_melk",
        gross_amount="500000.00",
        occurred_on=f"{LAST_YEAR}-06-15",
        description="Melkeoppgjør juni",
    )
    record(
        client,
        cid,
        type_code="landbruk_kraftfor",
        gross_amount="125000.00",
        occurred_on=f"{LAST_YEAR}-07-10",
        description="Kraftfôr",
    )
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning",
        json={"aar": LAST_YEAR, "bekreftet": True},
    )
    assert closed.status_code == 201, closed.text

    # Configure jordbrukskonto, tømmerkonto, and 50 % spouse split
    saved = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/landbruk/skattekort",
        json={
            "aar": LAST_YEAR,
            "driftsenhet": "Fjordgard ENK",
            "kommunenummer": "1119",
            "jordbrukskonto_aktiv": True,
            "jordbruk_inngaaende_saldo": "0.00",
            "jordbruk_overfoert_fra_drift": "300000.00",
            "toemmerkonto_aktiv": True,
            "toemmer_inngaaende_saldo": "0.00",
            "toemmer_overfoert_fra_skogbruk": "50000.00",
            "toemmer_sats": "20",
            "jordbruksfradrag_vilkaar_oppfylt": True,
            "ektefelle_andel_prosent": "50.00",
        },
    )
    assert saved.status_code == 200, saved.text

    ov = client.get(f"/api/v1/companies/{cid}/skattemelding?aar={LAST_YEAR}")
    assert ov.status_code == 200, ov.text
    ov_body = ov.json()
    assert ov_body["er_enk"] is True
    assert ov_body["blocked"] is False, ov_body["findings"]
    assert ov_body["andel_innehaver_forslag"] == "50.00"
    assert ov_body["landbruk_skattekort"]["jordbrukskonto_aktiv"] is True
    assert ov_body["landbruk_skattekort"]["toemmerkonto_aktiv"] is True

    checked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/kontroll",
        json={"aar": LAST_YEAR},
    )
    assert checked.status_code == 200, checked.text
    assert len(skatteetaten.validated) == 1
    docs = _envelope_documents(skatteetaten.validated[0])
    nsp_doc = etree.fromstring(docs["naeringsspesifikasjon"], _PARSER)
    etree.XMLSchema(
        etree.parse(str(_XSD_DIR / schema.NAERINGSSPESIFIKASJON[LAST_YEAR]))
    ).assertValid(nsp_doc)
    assert nsp_doc.find(".//{*}jordbruk/{*}jordbrukskonto") is not None
    assert nsp_doc.find(".//{*}skogbruk/{*}skogOgToemmerkonto") is not None
    assert (
        nsp_doc.findtext(".//{*}andelAvFordeltSkattemessigResultatTilordnetInnehaver/{*}prosent")
        == "50.00"
    )

    p_doc = etree.fromstring(docs["skattemeldingPersonlig"], _PARSER)
    etree.XMLSchema(
        etree.parse(str(_XSD_DIR / schema.SKATTEMELDING_PERSONLIG[LAST_YEAR]))
    ).assertValid(p_doc)
    assert p_doc.find(".//{*}naering/{*}jordbruksfradrag") is not None
    # Prefilled personal bank account stays untouched
    assert p_doc.findtext(".//{*}bankLaanOgForsikring//{*}bankensNavn/{*}tekst") == "SpareBank 1"
