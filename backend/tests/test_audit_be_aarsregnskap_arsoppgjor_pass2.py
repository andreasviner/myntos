"""Regression tests for pass-2 audit of be-aarsregnskap-arsoppgjor."""

from __future__ import annotations

import io
import zipfile
from datetime import date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from myntos.aarsregnskap import pdf as aarsregnskap_pdf
from myntos.aarsregnskap import prior_import, xmlwriter
from myntos.aarsregnskap._xmlwriter_notes import _fmt_decimal_2
from myntos.aarsregnskap.compute import (
    DraftInput,
    LedgerAccountBalance,
    ShareholderSummary,
    compute_aarsregnskap,
)
from myntos.api.v1 import arsoppgjor as arsoppgjor_api
from myntos.domain.arsoppgjor import saldobalanse, skattekort
from myntos.domain.arsoppgjor.errors import InvalidFarmTaxCardError
from myntos.domain.ledger.models import AccountType, Company
from tests.conftest import register, write
from tests.test_aarsregnskap_api import _create_closed_as


def _create_company(
    client: TestClient,
    *,
    name: str,
    orgnr: str = "910000004",
    form: str = "AS",
    first_year: int = 2025,
    vat_registered: bool = False,
    organization_id: int | None = None,
) -> dict[str, object]:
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
            "first_financial_year": first_year,
            "organisation_form": form,
            "vat_registered": vat_registered,
        },
    )
    assert created.status_code == 201, created.text
    result: dict[str, object] = created.json()
    return result


def test_opening_balance_normalizes_lossless_trailing_zero_decimals(
    client: TestClient,
) -> None:
    """Lossless trailing-zero decimals (e.g. 100.000 / 0.000) must review AND post cleanly."""
    company = _create_company(client, name="IB Trailing Zero AS")
    cid = company["id"]

    payload = {
        "lines": [
            {"account_number": "1920", "debit": "100.000", "credit": "0.000"},
            {"account_number": "2000", "debit": "0.000", "credit": "100.000"},
        ]
    }
    reviewed = write(
        client, "POST", f"/api/v1/companies/{cid}/inngaende-balanse/kontroll", json=payload
    )
    assert reviewed.status_code == 200, reviewed.text
    review_body = reviewed.json()
    assert review_body["postable"] is True
    assert review_body["total_debit"] == "100.00"
    assert review_body["total_credit"] == "100.00"
    assert review_body["lines"][0]["debit"] == "100.00"
    assert review_body["lines"][0]["credit"] == "0.00"

    posted = write(client, "POST", f"/api/v1/companies/{cid}/inngaende-balanse", json=payload)
    assert posted.status_code == 201, posted.text
    assert posted.json()["total"] == "100.00"

    # Control: genuinely sub-øre amounts are still refused cleanly.
    sub_ore = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/inngaende-balanse/kontroll",
        json={
            "lines": [
                {"account_number": "1920", "debit": "100.005", "credit": "0.00"},
                {"account_number": "2000", "debit": "0.00", "credit": "100.005"},
            ]
        },
    )
    assert sub_ore.status_code == 200, sub_ore.text
    assert sub_ore.json()["postable"] is False
    assert "ugyldig_belop" in {f["code"] for f in sub_ore.json()["findings"]}


def test_closing_normalizes_lossless_trailing_zero_tax_and_temp_diffs(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lossless trailing zeros on skattekostnad / midlertidige_forskjeller must not 500 on close."""
    company = _create_company(client, name="Avslutning Trailing Zero AS")
    cid = company["id"]

    # Book a 1 000,00 kr sale so both tax and disposition lines are created.
    sale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2025-06-15",
            "gross_amount": "1000.00",
            "description": "Konsulentbistand",
        },
    )
    assert sale.status_code == 201, sale.text

    monkeypatch.setattr(arsoppgjor_api, "_today", lambda: date(2026, 2, 1))
    preview = client.get(
        f"/api/v1/companies/{cid}/arsavslutning"
        "?aar=2025&skattekostnad=220.000&midlertidige_forskjeller=1000.000"
    )
    assert preview.status_code == 200, preview.text
    preview_body = preview.json()
    assert preview_body["closable"] is True
    assert preview_body["temporary_differences"] == "1000.00"
    assert preview_body["result"] == "560.00"

    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning",
        json={
            "aar": 2025,
            "skattekostnad": "220.000",
            "midlertidige_forskjeller": "1000.000",
            "bekreftet": True,
        },
    )
    assert closed.status_code == 201, closed.text
    closed_body = closed.json()
    assert closed_body["closed"] is True
    assert len(closed_body["vouchers"]) == 2

    # Also verify skattekostnad="0.000" on a fresh company with profit doesn't leak exponent -3.
    company2 = _create_company(
        client,
        name="Null Skatt Trailing Zero AS",
        orgnr="910000012",
        organization_id=int(str(company["organization_id"])),
    )
    cid2 = company2["id"]
    sale2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid2}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2025-07-01",
            "gross_amount": "500.00",
            "description": "Salg",
        },
    )
    assert sale2.status_code == 201, sale2.text
    closed2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid2}/arsavslutning",
        json={"aar": 2025, "skattekostnad": "0.000", "bekreftet": True},
    )
    assert closed2.status_code == 201, closed2.text
    assert closed2.json()["closed"] is True


def test_skattekort_rejects_inactive_overflow_basis_and_invalid_spouse_share() -> None:
    """Direct callers passing inactive huge balances or invalid spouse share must be rejected."""
    farm = Company(id=1, name="Bakken Gaard ENK", orgnr="910000004", organisation_form="ENK")

    # Inactive jordbrukskonto whose opening + transfer sums past 999_999_999_999.99.
    with pytest.raises(InvalidFarmTaxCardError):
        skattekort._validate_input(
            farm,
            2025,
            skattekort.FarmTaxCardInput(
                jordbrukskonto_aktiv=False,
                jordbruk_inngaaende_saldo=Decimal("600000000000.00"),
                jordbruk_overfoert_fra_drift=Decimal("600000000000.00"),
            ),
        )

    # Inactive toemmerkonto whose opening + transfer sums past 999_999_999_999.99.
    with pytest.raises(InvalidFarmTaxCardError):
        skattekort._validate_input(
            farm,
            2025,
            skattekort.FarmTaxCardInput(
                toemmerkonto_aktiv=False,
                toemmer_inngaaende_saldo=Decimal("-600000000000.00"),
                toemmer_overfoert_fra_skogbruk=Decimal("-600000000000.00"),
            ),
        )

    # Direct callers to compute_jordbruksfradrag with NaN or out-of-range spouse share.
    for bad_share in (Decimal("NaN"), Decimal("Infinity"), Decimal("-1"), Decimal("100.01")):
        with pytest.raises(InvalidFarmTaxCardError):
            skattekort.compute_jordbruksfradrag(
                year=2025,
                vilkaar_oppfylt=True,
                grunnlag_fra_regnskap=Decimal("200000.00"),
                grunnlag_overstyrt=None,
                ektefelle_andel_prosent=bad_share,
            )


def test_uttak_review_with_out_of_year_pre_2022_date_returns_finding(client: TestClient) -> None:
    """Out-of-year pre-2022 dato on a VAT-registered farm yields dato_utenfor_aaret, not 500."""
    company = _create_company(client, name="Solbakken Gaard ENK", form="ENK", vat_registered=True)
    cid = company["id"]
    enable = write(client, "PUT", f"/api/v1/companies/{cid}/landbruk", json={"enabled": True})
    assert enable.status_code == 200, enable.text

    payload = {
        "aar": 2025,
        "dato": "2019-06-01",
        "lines": [{"product": "ved", "quantity": "2"}],
    }
    reviewed = write(
        client, "POST", f"/api/v1/companies/{cid}/landbruk/uttak/kontroll", json=payload
    )
    assert reviewed.status_code == 200, reviewed.text
    body = reviewed.json()
    assert body["postable"] is False
    assert "dato_utenfor_aaret" in {f["code"] for f in body["findings"]}

    posted = write(client, "POST", f"/api/v1/companies/{cid}/landbruk/uttak", json=payload)
    assert posted.status_code == 422, posted.text
    assert posted.json()["code"] == "invalid_uttak"
    assert "dato_utenfor_aaret" in {f["code"] for f in posted.json()["findings"]}


def test_saldobalanse_and_prior_csv_handle_norwegian_spellings_parentheses_and_banners() -> None:
    """Both CSV parsers must handle å/a/aa closing headers, accounting parens, and banner rows."""
    aa_csv = (
        b"Konto;Kontonavn;Inngaaende saldo;Debet;Kredit;Utgaaende saldo\n"
        b"1920;Bank;100 000,00;50 000,00;20 000,00;130 000,00\n"
        b"2000;Aksjekapital;(100 000,00);0,00;0,00;(100 000,00)\n"
        b"2050;Annen egenkapital;0,00;0,00;30 000,00;30 000,00-\n"
    )
    rows = saldobalanse.parse(aa_csv)
    assert [(r.account_number, r.debit, r.credit) for r in rows] == [
        ("1920", Decimal("130000.00"), Decimal("0.00")),
        ("2000", Decimal("0.00"), Decimal("100000.00")),
        ("2050", Decimal("0.00"), Decimal("30000.00")),
    ]

    banner_and_parens_csv = (
        b"Nr;Saldobalanse 2024\n"
        b"Firma;Eksempel AS\n"
        b"Konto;Kontonavn;Inngaende saldo;Debet;Kredit;Utgaende saldo\n"
        b"1920;Bank;0,00;10 000,00;0,00;50 000,00\n"
        b"2000;Aksjekapital;0,00;0,00;0,00;(30 000,00)\n"
        b"2050;Annen egenkapital;0,00;0,00;0,00;20 000,00-\n"
        b"3000;Salgsinntekt;0,00;0,00;0,00;(80 000,00)\n"
        b"6500;Annen kostnad;0,00;0,00;0,00;60 000,00\n"
    )
    parsed = prior_import.parse_prior_year_uploads(
        [("saldobalanse.csv", banner_and_parens_csv)], for_year=2025
    )
    assert parsed.prior_year_overrides["bankinnskudd_kontanter"] == 50000
    assert parsed.prior_year_overrides["selskapskapital"] == 30000
    assert parsed.prior_year_overrides["annen_egenkapital"] == 20000
    assert parsed.prior_year_overrides["salgsinntekt"] == 80000
    assert parsed.prior_year_overrides["annen_driftskostnad"] == 60000


def test_prior_import_bom_xml_unbounded_year_and_oversized_zip_upload(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BOM-prefixed XML detection, bounded XML years, and oversized single ZIP rejection."""
    rr_xml = (
        b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?>'
        b'<melding xmlns="http://schema.brreg.no/regnsys/aarsregnskap_vanlig/underskjema"'
        b' dataFormatId="758" dataFormatVersion="51980">'
        b"<Skjemainnhold><regnskapsperiode>"
        b'<regnskapsaar orid="17102">99999999999</regnskapsaar>'
        b"</regnskapsperiode></Skjemainnhold>"
        b"<Rapport-RR0002U><aarsregnskap>"
        b'<regnskapstype orid="25942">S</regnskapstype>'
        b'<valuta orid="34984">NOK</valuta>'
        b'<valoer orid="28974">H</valoer>'
        b"</aarsregnskap></Rapport-RR0002U>"
        b"<Skjemainnhold-RR0002U><resultatregnskapDriftsresultat><inntekt>"
        b'<salgsinntekt><aarets orid="1340">42000</aarets></salgsinntekt>'
        b"</inntekt></resultatregnskapDriftsresultat></Skjemainnhold-RR0002U>"
        b"</melding>"
    )
    parsed = prior_import.parse_prior_year_uploads([("export.txt", rr_xml)], for_year=2025)
    assert parsed.source == "rr0002_xml"
    assert parsed.source_year is None
    assert parsed.prior_year_overrides["salgsinntekt"] == 42000

    # Oversized single ZIP upload must return size-limit 422 rather than BadZipFile.
    company = _create_closed_as(client, year=2025)
    cid = company["id"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("rr.xml", b"A" * 512)
    zip_bytes = buf.getvalue()
    monkeypatch.setattr(prior_import, "_MAX_UNPACKED_BYTES", 100)
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/importer-fjoraret",
        data={"aar": "2025"},
        files={"files": ("arkiv.zip", zip_bytes, "application/zip")},
    )
    assert res.status_code == 422, res.text
    assert "25 MB" in res.json()["detail"]


def test_aarsregnskap_xml_pdf_rounding_parity_negative_zero_and_note_clearing(
    client: TestClient,
) -> None:
    """_fmt_decimal_2 avoids -0, PDF/XML round loan rates identically, and blank notes clear."""
    assert _fmt_decimal_2(Decimal("-0.001")) == "0"
    assert _fmt_decimal_2(Decimal("0.00")) == "0"
    assert _fmt_decimal_2(Decimal("5.125")) == "5.13"

    company = Company(id=1, name="Avrunding Note AS", orgnr="999888777", organisation_form="AS")
    computed = compute_aarsregnskap(
        company=company,
        year=2025,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
        year_closed=True,
        current_movements=[
            LedgerAccountBalance("3000", "Salg", AccountType.INNTEKT, Decimal("-100000.00")),
            LedgerAccountBalance("8960", "Overført EK", AccountType.KOSTNAD, Decimal("100000.00")),
        ],
        current_cumulative=[
            LedgerAccountBalance("1920", "Bank", AccountType.EIENDEL, Decimal("130000.00")),
            LedgerAccountBalance(
                "2000", "Aksjekapital", AccountType.EGENKAPITAL, Decimal("-30000.00")
            ),
            LedgerAccountBalance(
                "2050", "Annen EK", AccountType.EGENKAPITAL, Decimal("-100000.00")
            ),
        ],
        prior_movements=None,
        prior_cumulative=None,
        draft=DraftInput(
            approval_date=date(2026, 4, 1),
            confirming_representative="Kari Nordmann",
            notes={
                "laan_til_styret": 10000,
                "laan_rentesats_styret": "5.125",
                "laan_rentesats_daglig_leder": "-0.001",
            },
        ),
        shareholders=[
            ShareholderSummary(name="Kari Nordmann", shares=1, ownership_percent=Decimal("33.335"))
        ],
        share_count=3,
        par_value=Decimal("10000.00"),
        today=date(2026, 4, 15),
    )
    assert "33,34 %" in computed.notes.aksjekapital_tekst
    xml_out = xmlwriter.render_underskjema(computed)
    assert ">5.13<" in xml_out
    assert ">-0<" not in xml_out

    pdf_out = aarsregnskap_pdf.render_aarsregnskap_pdf(company, computed)
    assert b"rentesats 5,13 %" in pdf_out
    assert b"rentesats 0,00 %" in pdf_out
    assert b"-0,00 %" not in pdf_out

    # Clearing numeric note fields via PUT /aarsregnskap resets them cleanly to null/default.
    api_company = _create_closed_as(client, year=2025)
    cid = api_company["id"]
    saved = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={"aar": 2025, "notes": {"laan_rentesats_styret": "4.50", "bundne_bankinnskudd": 5000}},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["notes"]["laan_rentesats_styret"] == "4.50"
    assert saved.json()["notes"]["bundne_bankinnskudd"] == 5000

    cleared = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={"aar": 2025, "notes": {"laan_rentesats_styret": "", "bundne_bankinnskudd": "   "}},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["notes"]["laan_rentesats_styret"] is None
    assert cleared.json()["notes"]["bundne_bankinnskudd"] == 0


@pytest.mark.asyncio
async def test_upsert_draft_normalizes_datetime_for_date_fields() -> None:
    """Direct callers passing datetime to upsert_draft date fields store a plain date."""
    from unittest.mock import AsyncMock, MagicMock

    from myntos.aarsregnskap import service as aarsregnskap_service
    from myntos.aarsregnskap.models import AarsregnskapDraft

    draft_row = AarsregnskapDraft(company_id=1, year=2025)
    db = MagicMock()
    db.scalar = AsyncMock(return_value=draft_row)
    db.flush = AsyncMock()
    company = Company(id=1, name="Dato AS", orgnr="999888777", organisation_form="AS")

    updated = await aarsregnskap_service.upsert_draft(
        db,
        company,
        2025,
        user_id=None,
        payload={"approval_date": datetime(2026, 5, 1, 12, 30)},
    )
    assert type(updated.approval_date) is date
    assert updated.approval_date == date(2026, 5, 1)
