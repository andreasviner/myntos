"""Regression tests for pass-3 audit of be-aarsregnskap-arsoppgjor."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from myntos.aarsregnskap import pdf as aarsregnskap_pdf
from myntos.aarsregnskap import prior_import
from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aarsregnskap._loaders import _register_year
from myntos.aarsregnskap.compute import (
    DraftInput,
    LedgerAccountBalance,
    _account_int,
    compute_aarsregnskap,
)
from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError
from myntos.aarsregnskap.models import AarsregnskapDraft
from myntos.api.v1 import aarsregnskap as aarsregnskap_api
from myntos.domain.arsoppgjor import saldobalanse
from myntos.domain.arsoppgjor._buskap_types import kind_of_account
from myntos.domain.ledger.models import AccountType, Company
from tests.conftest import register, write
from tests.test_aarsregnskap_api import _create_closed_as


def _create_farm_enk(
    client: TestClient,
    *,
    name: str = "Fjord Gaard ENK",
    organization_id: int | None = None,
    orgnr: str = "910000004",
) -> int:
    if organization_id is None:
        session = register(client)
        organization_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": organization_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2025,
            "organisation_form": "ENK",
            "vat_registered": False,
        },
    )
    assert created.status_code == 201, created.text
    cid = int(created.json()["id"])
    enabled = write(client, "PUT", f"/api/v1/companies/{cid}/landbruk", json={"enabled": True})
    assert enabled.status_code == 200, enabled.text
    return cid


def test_buskap_first_year_opening_booked_includes_ib_journal(client: TestClient) -> None:
    """In year 1, buskap opening_booked must read the IB journal rather than returning 0."""
    cid = _create_farm_enk(client)
    ib = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse",
        json={
            "lines": [
                {"account_number": "1450", "debit": "50000.00", "credit": "0.00"},
                {"account_number": "1400", "debit": "8000.00", "credit": "0.00"},
                {"account_number": "2050", "debit": "0.00", "credit": "58000.00"},
            ]
        },
    )
    assert ib.status_code == 201, ib.text

    # 1. Opening count matching the IB balance on 1450/1400 produces no false inngaende_avvik.
    matched = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/landbruk/telling/kontroll",
        json={
            "aar": 2025,
            "lines": [
                {
                    "side": "inngaende",
                    "category": "storfe_kyr_ib",
                    "quantity": "5",
                    "unit_value": "10000",
                },
                {
                    "side": "inngaende",
                    "category": "innkjopt_kraftfor",
                    "quantity": "1600",
                    "unit_value": "5",
                },
                {"side": "utgaende", "category": "storfe_kyr_ib", "quantity": "5"},
                {
                    "side": "utgaende",
                    "category": "innkjopt_kraftfor",
                    "quantity": "1600",
                    "unit_value": "5",
                },
            ],
        },
    )
    assert matched.status_code == 200, matched.text
    matched_body = matched.json()
    by_acc = {a["account_number"]: a for a in matched_body["accounts"]}
    assert Decimal(by_acc["1450"]["opening_booked"]) == Decimal("50000.00")
    assert Decimal(by_acc["1400"]["opening_booked"]) == Decimal("8000.00")
    assert "inngaende_avvik" not in {f["code"] for f in matched_body["findings"]}

    # 2. Omitting opening lines while 1450 carries an IB balance emits mangler_inngaende.
    missing_opening = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/landbruk/telling/kontroll",
        json={
            "aar": 2025,
            "lines": [
                {"side": "utgaende", "category": "storfe_kyr_tilfort", "quantity": "5"},
                {
                    "side": "utgaende",
                    "category": "innkjopt_kraftfor",
                    "quantity": "1600",
                    "unit_value": "5",
                },
            ],
        },
    )
    assert missing_opening.status_code == 200, missing_opening.text
    assert "mangler_inngaende" in {f["code"] for f in missing_opening.json()["findings"]}

    # 3. Genuine mismatch against the IB balance still emits inngaende_avvik naming 50000.00.
    mismatched = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/landbruk/telling/kontroll",
        json={
            "aar": 2025,
            "lines": [
                {
                    "side": "inngaende",
                    "category": "storfe_kyr_ib",
                    "quantity": "4",
                    "unit_value": "10000",
                },
                {"side": "utgaende", "category": "storfe_kyr_ib", "quantity": "4"},
                {
                    "side": "utgaende",
                    "category": "innkjopt_kraftfor",
                    "quantity": "1600",
                    "unit_value": "5",
                },
            ],
        },
    )
    assert mismatched.status_code == 200, mismatched.text
    avvik = [f for f in mismatched.json()["findings"] if f["code"] == "inngaende_avvik"]
    assert any("konto 1450" in f["message"] and "50000.00" in f["message"] for f in avvik)


def test_unicode_digits_do_not_crash_across_aarsregnskap_and_arsoppgjor(
    client: TestClient,
) -> None:
    """Non-ASCII/superscript digits (² / ١١٢٠) must never trigger unhandled 500 ValueErrors."""
    assert _account_int("192²") is None
    assert kind_of_account("145²") is None
    assert _register_year("202²-12-31") is None

    # 1. PUT /aarsregnskap with superscript digit in account_mapping -> 422, not 500.
    as_company = _create_closed_as(client, year=2025)
    as_cid = as_company["id"]
    bad_map = write(
        client,
        "PUT",
        f"/api/v1/companies/{as_cid}/aarsregnskap",
        json={"aar": 2025, "account_mapping": {"192²": "bankinnskudd_kontanter"}},
    )
    assert bad_map.status_code == 422, bad_map.text

    # 2. Opening balance review with superscript digit treats it as invalid NS 4102 number.
    ib_bad = write(
        client,
        "POST",
        f"/api/v1/companies/{as_cid}/inngaende-balanse/kontroll",
        json={"lines": [{"account_number": "192²", "debit": "100.00", "credit": "0.00"}]},
    )
    assert ib_bad.status_code == 200, ib_bad.text
    assert ib_bad.json()["postable"] is False
    ukjent = [f for f in ib_bad.json()["findings"] if f["code"] == "ukjent_konto"]
    assert ukjent and "ugyldig kontonummer" in ukjent[0]["message"]

    # 3. Buskap review with superscript digit account_number -> blocking finding, not 500.
    farm_cid = _create_farm_enk(
        client,
        name="Unicode Gaard ENK",
        organization_id=int(as_company["organization_id"]),
        orgnr="910000012",
    )
    bad_buskap = write(
        client,
        "POST",
        f"/api/v1/companies/{farm_cid}/landbruk/telling/kontroll",
        json={
            "aar": 2025,
            "lines": [
                {
                    "side": "utgaende",
                    "category": "storfe_kyr_tilfort",
                    "quantity": "1",
                    "account_number": "145²",
                }
            ],
        },
    )
    assert bad_buskap.status_code == 200, bad_buskap.text
    assert bad_buskap.json()["postable"] is False
    assert "konto_utenfor_omraade" in {f["code"] for f in bad_buskap.json()["findings"]}

    # 4. Skattekort rejects non-ASCII Arabic-Indic digits in kommunenummer.
    bad_kommune = write(
        client,
        "PUT",
        f"/api/v1/companies/{farm_cid}/landbruk/skattekort",
        json={"aar": 2025, "kommunenummer": "\u0661\u0661\u0662\u0660"},
    )
    assert bad_kommune.status_code == 422, bad_kommune.text

    # 5. RR-0002 / NSP / Brreg prior-year parsers tolerate superscript digits without crashing.
    rr_sup = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<melding xmlns="http://schema.brreg.no/regnsys/aarsregnskap_vanlig/underskjema"'
        b' dataFormatId="758" dataFormatVersion="51980">'
        b"<Skjemainnhold><regnskapsperiode>"
        b'<regnskapsaar orid="17102">202\xc2\xb2</regnskapsaar>'
        b"</regnskapsperiode></Skjemainnhold>"
        b"<Rapport-RR0002U><aarsregnskap>"
        b'<regnskapstype orid="25942">S</regnskapstype>'
        b'<valuta orid="34984">NOK</valuta>'
        b'<valoer orid="28974">H</valoer>'
        b"</aarsregnskap></Rapport-RR0002U>"
        b"<Skjemainnhold-RR0002U><resultatregnskapDriftsresultat><inntekt>"
        b'<salgsinntekt><aarets orid="134\xc2\xb2">100</aarets></salgsinntekt>'
        b'<salgsinntekt><aarets orid="1340">50000</aarets></salgsinntekt>'
        b"</inntekt></resultatregnskapDriftsresultat></Skjemainnhold-RR0002U>"
        b"</melding>"
    )
    parsed_rr = prior_import.parse_prior_year_uploads([("rr.xml", rr_sup)], for_year=2025)
    assert parsed_rr.source_year is None
    assert parsed_rr.prior_year_overrides["salgsinntekt"] == 50000

    nsp_sup = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b"<naeringsspesifikasjon>"
        b"<inntektsaar>202\xc2\xb2</inntektsaar>"
        b"<resultatregnskap><driftsinntekt><salgsinntekt><inntekt>"
        b"<type><resultatregnskapsforekomst>3000</resultatregnskapsforekomst></type>"
        b"<beloep><beloep><beloep>40000</beloep></beloep></beloep>"
        b"</inntekt></salgsinntekt></driftsinntekt></resultatregnskap>"
        b"</naeringsspesifikasjon>"
    )
    parsed_nsp = prior_import.parse_prior_year_uploads([("nsp.xml", nsp_sup)], for_year=2025)
    assert parsed_nsp.source_year is None
    assert parsed_nsp.prior_year_overrides["salgsinntekt"] == 40000

    with pytest.raises(InvalidAarsregnskapDataError):
        prior_import.parse_brreg_regnskap_json(
            [{"regnskapstype": "SELSKAP", "regnskapsperiode": {"tilDato": "202²-12-31"}}],
            for_year=2025,
        )

    # 6. Saldobalanse ignores non-ASCII Arabic-Indic account numbers.
    arabic_csv = (
        "Konto;Navn;Saldo\n"
        "\u0661\u0669\u0662\u0660;Bank;1000,00\n"
        "1920;Bank;2000,00\n"
        "2000;AK;-2000,00\n"
    ).encode()
    rows = saldobalanse.parse(arabic_csv)
    assert [r.account_number for r in rows] == ["1920", "2000"]


@pytest.mark.asyncio
async def test_upsert_draft_rejects_infinite_and_fractional_decimal_prior_overrides() -> None:
    """Direct callers passing non-finite or fractional Decimal overrides get domain error."""
    draft_row = AarsregnskapDraft(company_id=1, year=2025)
    db = MagicMock()
    db.scalar = AsyncMock(return_value=draft_row)
    db.flush = AsyncMock()
    company = Company(id=1, name="Override AS", orgnr="999888777", organisation_form="AS")

    for bad_val in (Decimal("Infinity"), Decimal("-Infinity"), Decimal("NaN"), Decimal("12.50")):
        with pytest.raises(InvalidAarsregnskapDataError, match="ugyldig heltall"):
            await aarsregnskap_service.upsert_draft(
                db,
                company,
                2025,
                user_id=None,
                payload={"prior_year_overrides": {"salgsinntekt": bad_val}},
            )


def test_brreg_prior_import_rejects_non_nok_currency(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Brreg API statements reported in EUR/USD must be refused rather than saved as NOK."""
    eur_record: list[dict[str, Any]] = [
        {
            "regnskapstype": "SELSKAP",
            "valuta": "EUR",
            "regnskapsperiode": {"fraDato": "2024-01-01", "tilDato": "2024-12-31"},
            "resultatregnskapResultat": {
                "driftsresultat": {"driftsinntekter": {"salgsinntekter": 100000}}
            },
        }
    ]
    with pytest.raises(InvalidAarsregnskapDataError, match="EUR"):
        prior_import.parse_brreg_regnskap_json(eur_record, for_year=2025)

    # Also verify HTTP 422 via POST /aarsregnskap/hent-brreg.
    company = _create_closed_as(client, year=2025)
    cid = company["id"]

    async def _fake_brreg(_orgnr: str) -> list[dict[str, Any]]:
        return eur_record

    monkeypatch.setattr(aarsregnskap_api, "_fetch_brreg_regnskap", _fake_brreg)
    res = write(
        client, "POST", f"/api/v1/companies/{cid}/aarsregnskap/hent-brreg", json={"aar": 2025}
    )
    assert res.status_code == 422, res.text
    assert res.json()["code"] == "invalid_aarsregnskap_data"
    assert "EUR" in res.json()["detail"]

    # Control: NOK succeeds cleanly.
    nok_record = [{**eur_record[0], "valuta": "NOK"}]
    parsed_nok = prior_import.parse_brreg_regnskap_json(nok_record, for_year=2025)
    assert parsed_nok.prior_year_overrides["salgsinntekt"] == 100000


def test_rr0002_prior_import_rejects_future_year_return() -> None:
    """Uploading a 2026 RR-0002 return for for_year=2025 must fail instead of copying 2025."""

    def _rr_for(doc_year: int) -> bytes:
        return (
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<melding xmlns="http://schema.brreg.no/regnsys/aarsregnskap_vanlig/underskjema"'
            f' dataFormatId="758" dataFormatVersion="51980">'
            f"<Skjemainnhold><regnskapsperiode>"
            f'<regnskapsaar orid="17102">{doc_year}</regnskapsaar>'
            f"</regnskapsperiode></Skjemainnhold>"
            f"<Rapport-RR0002U><aarsregnskap>"
            f'<regnskapstype orid="25942">S</regnskapstype>'
            f'<valuta orid="34984">NOK</valuta>'
            f'<valoer orid="28974">H</valoer>'
            f"</aarsregnskap></Rapport-RR0002U>"
            f"<Skjemainnhold-RR0002U><resultatregnskapDriftsresultat><inntekt>"
            f"<salgsinntekt>"
            f'<aarets orid="1340">999000</aarets>'
            f'<fjoraarets orid="7965">444000</fjoraarets>'
            f"</salgsinntekt>"
            f"</inntekt></resultatregnskapDriftsresultat></Skjemainnhold-RR0002U>"
            f"</melding>"
        ).encode()

    with pytest.raises(InvalidAarsregnskapDataError, match="2026"):
        prior_import.parse_prior_year_uploads([("2026.xml", _rr_for(2026))], for_year=2025)

    # Exact for_year (2025) reads fjoraarets (2024); prior year (2024) reads aarets (2024).
    same_year = prior_import.parse_prior_year_uploads([("2025.xml", _rr_for(2025))], for_year=2025)
    assert same_year.source_year == 2024
    assert same_year.prior_year_overrides["salgsinntekt"] == 444000

    prior_year = prior_import.parse_prior_year_uploads([("2024.xml", _rr_for(2024))], for_year=2025)
    assert prior_year.source_year == 2024
    assert prior_year.prior_year_overrides["salgsinntekt"] == 999000


def test_saldobalanse_skips_range_subtotals_and_prior_csv_keeps_first_ub_column() -> None:
    """Range/subtotal rows must never become account 1000; primary UB beats comparative UB."""
    saldo_with_subtotals = (
        "Konto;Kontonavn;Utgående saldo\n"
        "1000 - 1999 Sum eiendeler;;500 000,00\n"
        "1000 \u2013 1999 Eiendeler;;500 000,00\n"
        "1000;Sum anleggsmidler;100 000,00\n"
        "1920 - Bankinnskudd;;500 000,00\n"
        "2000;Aksjekapital;-30 000,00\n"
        "2050;Annen egenkapital;-470 000,00\n"
        "6500;Totalentreprise;0,00\n"
    ).encode()
    rows = saldobalanse.parse(saldo_with_subtotals)
    assert [(r.account_number, r.debit, r.credit) for r in rows] == [
        ("1920", Decimal("500000.00"), Decimal("0.00")),
        ("2000", Decimal("0.00"), Decimal("30000.00")),
        ("2050", Decimal("0.00"), Decimal("470000.00")),
    ]

    # Comparative prior-year CSV with UB 2024 followed by UB 2023 must keep UB 2024.
    comparative_csv = (
        b"Konto;Kontonavn;IB;UB 2024;UB 2023\n"
        b"1920;Bank;10000;80000;20000\n"
        b"2000;Aksjekapital;-30000;-30000;-30000\n"
        b"2050;Annen EK;20000;-50000;10000\n"
        b"3000;Salg;0;-120000;-50000\n"
    )
    parsed = prior_import.parse_prior_year_uploads([("comp.csv", comparative_csv)], for_year=2025)
    assert parsed.prior_year_overrides["bankinnskudd_kontanter"] == 80000
    assert parsed.prior_year_overrides["salgsinntekt"] == 120000

    # Comparative UB Debet/Kredit pairs followed by second-year UB Debet/Kredit pairs.
    comparative_dc = (
        b"Konto;Navn;UB Debet;UB Kredit;Utgaende debet;Utgaende kredit\n"
        b"1920;Bank;75000;0;15000;0\n"
        b"2000;AK;0;75000;0;15000\n"
    )
    parsed_dc = prior_import.parse_prior_year_uploads([("dc.csv", comparative_dc)], for_year=2025)
    assert parsed_dc.prior_year_overrides["bankinnskudd_kontanter"] == 75000
    assert parsed_dc.prior_year_overrides["selskapskapital"] == 75000


def test_negative_unsigned_aarsregnskap_notes_block_filing_and_stay_out_of_pdf() -> None:
    """Negative unsigned note amounts/rates must block RR-0002 filing and not print in PDF."""
    company = Company(id=1, name="Negativ Note AS", orgnr="999888777", organisation_form="AS")
    movements = [
        LedgerAccountBalance("3000", "Salg", AccountType.INNTEKT, Decimal("-100000.00")),
        LedgerAccountBalance("8960", "Overført EK", AccountType.KOSTNAD, Decimal("100000.00")),
    ]
    cumulative = [
        LedgerAccountBalance("1920", "Bank", AccountType.EIENDEL, Decimal("130000.00")),
        LedgerAccountBalance("2000", "Aksjekapital", AccountType.EGENKAPITAL, Decimal("-30000.00")),
        LedgerAccountBalance("2050", "Annen EK", AccountType.EGENKAPITAL, Decimal("-100000.00")),
    ]

    unsigned_fields: list[tuple[str, Any]] = [
        ("egne_aksjer_antall", -1),
        ("bundne_bankinnskudd", -5000),
        ("gjeld_over_fem_aar", -100),
        ("pantstillelser_gjeld", -200),
        ("pantsatte_eiendeler_verdi", -300),
        ("garantiforpliktelser", -400),
        ("laan_til_styret", -500),
        ("laan_til_daglig_leder", -600),
        ("sikkerhet_styret", -700),
        ("sikkerhet_daglig_leder", -800),
        ("laan_rentesats_styret", "-2.50"),
        ("laan_rentesats_daglig_leder", "-1.00"),
    ]
    for field_name, bad_val in unsigned_fields:
        computed = compute_aarsregnskap(
            company=company,
            year=2025,
            start_date=date(2025, 1, 1),
            end_date=date(2025, 12, 31),
            year_closed=True,
            current_movements=movements,
            current_cumulative=cumulative,
            prior_movements=None,
            prior_cumulative=None,
            draft=DraftInput(
                approval_date=date(2026, 4, 1),
                confirming_representative="Kari Nordmann",
                notes={field_name: bad_val},
            ),
            today=date(2026, 4, 15),
        )
        assert computed.blocked is True, f"{field_name} should block filing"
        assert "noteverdi_utenfor_grense" in {f.code for f in computed.findings}, field_name

    # Negative bundne_bankinnskudd must not print in the PDF preview either.
    neg_bundne = compute_aarsregnskap(
        company=company,
        year=2025,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
        year_closed=True,
        current_movements=movements,
        current_cumulative=cumulative,
        prior_movements=None,
        prior_cumulative=None,
        draft=DraftInput(
            approval_date=date(2026, 4, 1),
            confirming_representative="Kari Nordmann",
            notes={"bundne_bankinnskudd": -5000},
        ),
        today=date(2026, 4, 15),
    )
    pdf_bytes = aarsregnskap_pdf.render_aarsregnskap_pdf(company, neg_bundne)
    assert b"Bundne skattetrekksmidler" not in pdf_bytes
