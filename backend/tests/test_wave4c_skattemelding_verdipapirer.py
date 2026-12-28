"""Tests for Wave 4C Deliverable 3: Verdipapirer, Formue, Saldo c2/linear, PDF vedlegg & async jobs.

Covers:
- Owned securities CRUD and annual tax-wealth (formue) valuations CRUD + validation.
- AS fritaksmetoden permanent differences (100 % dividend reversal + 3 % taxable share +
  realized gain/loss) and real estate / shares formue values (distinct from book value)
  validated against vendored v6/v7 ``naeringsspesifikasjon`` and v5/v6
  ``skattemeldingUpersonlig`` XSDs.
- Saldo group ``c2`` (30 % varebiler nullutslipp), ``lineaertavskrevetAnleggsmiddel``, and
  ``ikkeAvskrivbartAnleggsmiddel`` in AS and ENK (``skjermingsgrunnlag``), validated against
  vendored v6 (2025) and v7 (2026) XSDs.
- Skattemelding PDF attachments (``GET/POST/DELETE .../{year}/vedlegg``, multipart + bilag copy,
  Altinn upload as ``skattemelding-vedlegg`` during ``submit_filing``).
- Skatteetaten >10 MB async validation job API (202 on > threshold -> polling
  ``GET .../{year}/validering-jobb/{job_id}`` until completed with ``SkattemeldingFiling``).
"""

from __future__ import annotations

import base64
import contextlib
import shutil
import subprocess
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from myntos.api.v1 import skattemelding as skattemelding_api
from myntos.core.config import get_settings
from myntos.domain.anlegg import saldo as saldo_mod
from myntos.domain.anlegg.rules import Saldogruppe
from myntos.domain.verdipapirer.service import FormueEntry, FritaksmetodenSummary
from myntos.integrations.altinn import instances as altinn_instances
from myntos.integrations.altinn.tokens import AltinnToken
from myntos.integrations.skatteetaten import client as skatt_client
from myntos.skattemelding import (
    envelope,
    naeringsspesifikasjon,
    personlig,
    schema,
    upersonlig,
    xmlwriter,
)
from tests.conftest import register, write

XSD_DIR = Path(__file__).resolve().parents[1] / "src" / "myntos" / "skattemelding" / "xsd"
ORGNR = "910000004"
CORP_ORGNR = "915933149"
PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
needs_xmllint = pytest.mark.skipif(shutil.which("xmllint") is None, reason="no xmllint")


def _validate_xsd(xml_bytes: bytes, xsd_name: str, tmp_path: Path) -> None:
    xml_path = tmp_path / f"{xsd_name}.xml"
    xml_path.write_bytes(xml_bytes)
    res = subprocess.run(  # noqa: S603
        ["xmllint", "--noout", "--schema", str(XSD_DIR / xsd_name), str(xml_path)],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"{xsd_name} validation failed:\n{res.stderr}\n{xml_bytes.decode()}"


@needs_xmllint
@pytest.mark.parametrize(
    ("year", "nsp_xsd", "up_xsd"),
    [
        (2025, "naeringsspesifikasjon_v6_ekstern.xsd", "skattemeldingUpersonlig_v5_ekstern.xsd"),
        (2026, "naeringsspesifikasjon_v7_ekstern.xsd", "skattemeldingUpersonlig_v6_ekstern.xsd"),
    ],
)
def test_c2_linear_non_depreciable_fritaksmetoden_and_formue_xsd_valid(
    year: int, nsp_xsd: str, up_xsd: str, tmp_path: Path
) -> None:
    """Every new asset class, fritaksmetoden permanent diff, and formue value passes XSD."""
    spec = saldo_mod.SaldoSpecification(
        company_id=1,
        year=year,
        start_year=year,
        rules_from_year=2024,
        rates_confirmed=True,
        posted=True,
        saldi=(
            saldo_mod.SaldoYear(
                key="c2",
                saldogruppe=Saldogruppe.C2,
                label="Saldogruppe c2: varebiler nullutslipp (30 %)",
                asset_id=None,
                rate_variant=None,
                rate=Decimal("0.30"),
                opening=Decimal("0.00"),
                additions=Decimal("400000.00"),
                grants=Decimal("0.00"),
                disposals=Decimal("0.00"),
                basis=Decimal("400000.00"),
                max_depreciation=Decimal("120000.00"),
                min_income=Decimal("0.00"),
                depreciation=Decimal("120000.00"),
                income=Decimal("0.00"),
                to_gain_loss_account=Decimal("0.00"),
                closing=Decimal("280000.00"),
                small_rest=False,
                accounts=(),
            ),
            saldo_mod.SaldoYear(
                key="lineaer:11",
                saldogruppe=Saldogruppe.LINEAER,
                label="Patent lisens 5 år",
                asset_id=11,
                rate_variant=None,
                rate=None,
                opening=Decimal("0.00"),
                additions=Decimal("100000.00"),
                grants=Decimal("0.00"),
                disposals=Decimal("0.00"),
                basis=Decimal("100000.00"),
                max_depreciation=Decimal("20000.00"),
                min_income=Decimal("0.00"),
                depreciation=Decimal("20000.00"),
                income=Decimal("0.00"),
                to_gain_loss_account=Decimal("0.00"),
                closing=Decimal("80000.00"),
                small_rest=False,
                accounts=(),
                acquired_on=date(year, 1, 1),
                cost=Decimal("100000.00"),
                useful_life_years=5,
            ),
            saldo_mod.SaldoYear(
                key="ikke_avskrivbar:12",
                saldogruppe=Saldogruppe.IKKE_AVSKRIVBAR,
                label="Tomt næringseiendom",
                asset_id=12,
                rate_variant=None,
                rate=None,
                opening=Decimal("0.00"),
                additions=Decimal("500000.00"),
                grants=Decimal("0.00"),
                disposals=Decimal("0.00"),
                basis=Decimal("500000.00"),
                max_depreciation=Decimal("0.00"),
                min_income=Decimal("0.00"),
                depreciation=Decimal("0.00"),
                income=Decimal("0.00"),
                to_gain_loss_account=Decimal("0.00"),
                closing=Decimal("500000.00"),
                small_rest=False,
                accounts=(),
                acquired_on=date(year, 2, 1),
                cost=Decimal("500000.00"),
            ),
        ),
        gain_loss_account=saldo_mod.GainLossYear(
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
        ),
    )
    fm = FritaksmetodenSummary(
        exempt_dividends=Decimal("100000.00"),
        taxable_three_percent=Decimal("3000.00"),
        exempt_realized_gain=Decimal("25000.00"),
        non_deductible_realized_loss=Decimal("0.00"),
        security_count=1,
    )
    accounts = (
        naeringsspesifikasjon.AccountFigures(
            "3000", "Salgsinntekt", "salgsinntekt", "3000", Decimal("0.00"), Decimal("-500000.00")
        ),
        naeringsspesifikasjon.AccountFigures(
            "8050", "Utbytte", "finansinntekt", "8050", Decimal("0.00"), Decimal("-100000.00")
        ),
        naeringsspesifikasjon.AccountFigures(
            "1150",
            "Tomt",
            "balanseverdiForAnleggsmiddel",
            "1150",
            Decimal("0.00"),
            Decimal("500000.00"),
        ),
        naeringsspesifikasjon.AccountFigures(
            "1350",
            "Aksjer",
            "balanseverdiForAnleggsmiddel",
            "1350",
            Decimal("0.00"),
            Decimal("200000.00"),
        ),
        naeringsspesifikasjon.AccountFigures(
            "1920",
            "Bank",
            "balanseverdiForOmloepsmiddel",
            "1920",
            Decimal("0.00"),
            Decimal("400000.00"),
        ),
        naeringsspesifikasjon.AccountFigures(
            "2000",
            "Aksjekapital",
            "egenkapital",
            "2000",
            Decimal("-500000.00"),
            Decimal("-500000.00"),
        ),
        naeringsspesifikasjon.AccountFigures(
            "2050", "Annen EK", "egenkapital", "2050", Decimal("0.00"), Decimal("-600000.00")
        ),
    )
    raw = naeringsspesifikasjon.Grunnlag(
        year=year,
        start=date(year, 1, 1),
        end=date(year, 12, 31),
        organisation_form="AS",
        year_closed=True,
        has_auditor=False,
        accounts=accounts,
        saldo=spec,
        fritaksmetoden=fm,
    )
    nsp = naeringsspesifikasjon.build(raw)
    assert not nsp.blocked, [f.message for f in nsp.findings]
    assert len(nsp.saldi) == 1 and nsp.saldi[0].saldogruppe == "c2"
    assert len(nsp.linear_assets) == 1
    assert len(nsp.non_depreciable_assets) == 1
    # Taxable result: 600 000 - 100 000 (dividend) + 3 000 (3%) - 25 000 (gain) = 478 000.
    assert nsp.taxable_result == Decimal("478000.00")

    nsp_xml = xmlwriter.write(
        schema.naeringsspesifikasjon(year),
        naeringsspesifikasjon.document(nsp, partsreferanse=3001570199),
    )
    _validate_xsd(nsp_xml, nsp_xsd, tmp_path)
    xml_text = nsp_xml.decode("utf-8")
    assert "<saldogruppe>c2</saldogruppe>" in xml_text
    assert "<lineaertavskrevetAnleggsmiddel>" in xml_text
    assert "<ikkeAvskrivbartAnleggsmiddel>" in xml_text
    assert "tilbakefoeringAvInntektsfoertUtbytte" in xml_text
    assert "skattepliktigDelAvUtbytterOgUtdelinger" in xml_text
    assert "regnskapsmessigGevinstVedRealisasjonAvFinansielleInstrumenter" in xml_text

    # Formue valuations distinct from book values (book: 500k + 200k; tax formue: 900k + 350k).
    valuations = (
        FormueEntry(
            asset_kind="eiendom",
            label="Tomt næringseiendom",
            book_value=Decimal("500000.00"),
            formue_value=Decimal("900000.00"),
            kommune_nr="0301",
            gnr_bnr="12/34",
        ),
        FormueEntry(
            asset_kind="verdipapir",
            label="Nordic Aksje AS",
            book_value=Decimal("200000.00"),
            formue_value=Decimal("350000.00"),
        ),
    )
    f_vals, f_findings = upersonlig.formue(nsp, valuations=valuations)
    # with_discount = 900 000 + 350 000 = 1 250 000 (uses tax formue, NEVER book value 700 000!).
    assert f_vals.with_discount == 1250000
    assert f_vals.without_discount == 400000
    codes_found = {f.code for f in f_findings}
    assert "formue_eiendom_fra_register" in codes_found
    assert "formue_aksjer_fra_register" in codes_found
    assert "formue_eiendom_utelatt" not in codes_found
    assert "formue_aksjer_utelatt" not in codes_found

    up_schema = schema.skattemelding_upersonlig(year)
    utkast = (
        f'<?xml version="1.0" encoding="utf-8"?>'
        f'<skattemelding xmlns="{up_schema.namespace}">'
        f"<partsnummer>3001570199</partsnummer>"
        f"<inntektsaar>{year}</inntektsaar>"
        f"</skattemelding>"
    ).encode()
    fetched = envelope.FetchedMelding(
        id="SKI:755:1",
        type="skattemeldingUpersonlig",
        content=utkast,
    )
    completed, _ = upersonlig.complete(
        fetched,
        nsp,
        upersonlig.Answers(benefits_with_shareholders=False),
        valuations=valuations,
    )
    _validate_xsd(completed, up_xsd, tmp_path)
    assert b"1250000" in completed


def test_enk_skjermingsgrunnlag_includes_c2_linear_and_non_depreciable() -> None:
    """ENK personinntekt includes c2, linear, and non-depreciable assets in skjermingsgrunnlag."""
    spec = saldo_mod.SaldoSpecification(
        company_id=1,
        year=2026,
        start_year=2026,
        rules_from_year=2024,
        rates_confirmed=True,
        posted=True,
        saldi=(
            saldo_mod.SaldoYear(
                key="c2",
                saldogruppe=Saldogruppe.C2,
                label="Saldogruppe c2: varebiler nullutslipp (30 %)",
                asset_id=None,
                rate_variant=None,
                rate=Decimal("0.30"),
                opening=Decimal("300000.00"),
                additions=Decimal("0.00"),
                grants=Decimal("0.00"),
                disposals=Decimal("0.00"),
                basis=Decimal("300000.00"),
                max_depreciation=Decimal("90000.00"),
                min_income=Decimal("0.00"),
                depreciation=Decimal("90000.00"),
                income=Decimal("0.00"),
                to_gain_loss_account=Decimal("0.00"),
                closing=Decimal("210000.00"),
                small_rest=False,
                accounts=(),
            ),
            saldo_mod.SaldoYear(
                key="lineaer:1",
                saldogruppe=Saldogruppe.LINEAER,
                label="Rettighet",
                asset_id=1,
                rate_variant=None,
                rate=None,
                opening=Decimal("100000.00"),
                additions=Decimal("0.00"),
                grants=Decimal("0.00"),
                disposals=Decimal("0.00"),
                basis=Decimal("100000.00"),
                max_depreciation=Decimal("20000.00"),
                min_income=Decimal("0.00"),
                depreciation=Decimal("20000.00"),
                income=Decimal("0.00"),
                to_gain_loss_account=Decimal("0.00"),
                closing=Decimal("80000.00"),
                small_rest=False,
                accounts=(),
                useful_life_years=5,
            ),
            saldo_mod.SaldoYear(
                key="ikke_avskrivbar:2",
                saldogruppe=Saldogruppe.IKKE_AVSKRIVBAR,
                label="Melkekvote",
                asset_id=2,
                rate_variant=None,
                rate=None,
                opening=Decimal("200000.00"),
                additions=Decimal("0.00"),
                grants=Decimal("0.00"),
                disposals=Decimal("0.00"),
                basis=Decimal("200000.00"),
                max_depreciation=Decimal("0.00"),
                min_income=Decimal("0.00"),
                depreciation=Decimal("0.00"),
                income=Decimal("0.00"),
                to_gain_loss_account=Decimal("0.00"),
                closing=Decimal("200000.00"),
                small_rest=False,
                accounts=(),
            ),
        ),
        gain_loss_account=saldo_mod.GainLossYear(
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
            Decimal("0.00"),
        ),
    )
    accounts = (
        naeringsspesifikasjon.AccountFigures(
            "3000", "Salg", "salgsinntekt", "3000", Decimal("0.00"), Decimal("-400000.00")
        ),
        naeringsspesifikasjon.AccountFigures(
            "1920",
            "Bank",
            "balanseverdiForOmloepsmiddel",
            "1920",
            Decimal("0.00"),
            Decimal("400000.00"),
        ),
        naeringsspesifikasjon.AccountFigures(
            "2050", "EK", "egenkapital", "2050", Decimal("0.00"), Decimal("-400000.00")
        ),
    )
    nsp = naeringsspesifikasjon.build(
        naeringsspesifikasjon.Grunnlag(
            year=2026,
            start=date(2026, 1, 1),
            end=date(2026, 12, 31),
            organisation_form="ENK",
            year_closed=True,
            has_auditor=False,
            accounts=accounts,
            saldo=spec,
        )
    )
    pi, _ = personlig.compute_personinntekt(nsp, accounts=accounts)
    types = {line.type for line in pi.skjermingsgrunnlag}
    assert {
        "saldogruppeC",
        "lineaertavskrevetAnleggsmiddel",
        "ikkeAvskrivbartAnleggsmiddel",
    } <= types


def test_verdipapirer_formue_and_skattemelding_vedlegg_crud_and_submission(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = register(client, "verdipapirer-crud@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Verdipapir AS",
            "first_financial_year": 2025,
            "organisation_form": "AS",
        },
    ).json()
    cid = company["id"]

    # Create, list, patch, and keep an owned security.
    sec = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer",
        json={
            "security_type": "aksje_norsk",
            "name": "Equinor ASA",
            "orgnr": CORP_ORGNR,
            "isin": "NO0010096985",
            "country_code": "NO",
            "quantity": "100",
            "acquisition_cost": "25000.00",
            "account_code": "1350",
            "fritaksmetoden_eligible": True,
            "acquired_on": "2024-05-01",
            "dividends_received": "10000.00",
        },
    )
    assert sec.status_code == 201, sec.text
    sec_id = sec.json()["id"]
    assert sec.json()["company_id"] == cid

    patched_sec = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/verdipapirer/{sec_id}",
        json={"realized_gain_loss": "5000.00", "disposed_on": "2025-11-01"},
    )
    assert patched_sec.status_code == 200, patched_sec.text
    assert patched_sec.json()["realized_gain_loss"] == "5000.00"

    listed_sec = client.get(f"/api/v1/companies/{cid}/verdipapirer")
    assert listed_sec.status_code == 200
    assert listed_sec.json()["total_acquisition_cost"] == "25000.00"
    assert listed_sec.json()["total_dividends_received"] == "10000.00"

    # Register a formue valuation distinct from book value.
    val = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/verdipapirer/formue",
        json={
            "tax_year": 2025,
            "asset_kind": "verdipapir",
            "security_id": sec_id,
            "label": "Equinor ASA formuesverdi 2025",
            "book_value": "25000.00",
            "formue_value": "34000.00",
        },
    )
    assert val.status_code == 201, val.text
    val_id = val.json()["id"]
    assert val.json()["company_id"] == cid

    # Upload 2 PDF attachments with duplicate filenames -> second is auto-deduplicated.
    att1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/2025/vedlegg",
        files={"file": ("notat.pdf", PDF_BYTES, "application/pdf")},
    )
    assert att1.status_code == 201, att1.text
    assert att1.json()["filename"] == "notat.pdf"

    att2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/2025/vedlegg",
        files={"file": ("notat.pdf", PDF_BYTES, "application/pdf")},
    )
    assert att2.status_code == 201, att2.text
    assert att2.json()["filename"] == "notat_2.pdf"

    # Non-PDF rejected with 422.
    bad_att = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/2025/vedlegg",
        files={"file": ("tekst.pdf", b"NOT A PDF", "application/pdf")},
    )
    assert bad_att.status_code == 422

    # Year overview includes fritaksmetoden summary, formue valuations, and queued attachments.
    overview = client.get(f"/api/v1/companies/{cid}/skattemelding", params={"aar": 2025})
    assert overview.status_code == 200, overview.text
    ov = overview.json()
    assert ov["fritaksmetoden"]["exempt_dividends"] == "10000.00"
    assert ov["fritaksmetoden"]["taxable_three_percent"] == "300.00"
    assert ov["fritaksmetoden"]["exempt_realized_gain"] == "5000.00"
    assert len(ov["formue_valuations"]) == 1
    assert ov["formue_valuations"][0]["formue_value"] == "34000.00"
    assert ov["formue"]["with_discount"] == 34000
    assert len(ov["attachments"]) == 2

    # Delete second attachment and formue valuation + security work cleanly.
    del_att = write(
        client, "DELETE", f"/api/v1/companies/{cid}/skattemelding/2025/vedlegg/{att2.json()['id']}"
    )
    assert del_att.status_code == 204
    del_val = write(client, "DELETE", f"/api/v1/companies/{cid}/verdipapirer/formue/{val_id}")
    assert del_val.status_code == 204
    del_sec = write(client, "DELETE", f"/api/v1/companies/{cid}/verdipapirer/{sec_id}")
    assert del_sec.status_code == 204


def test_async_validation_job_above_threshold_and_attachment_upload_on_submit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Payload > threshold triggers 202 async job -> poll -> filing -> submit uploads PDF."""
    session = register(client, "async-skatt@example.no")
    org_id = session["memberships"][0]["organization_id"]
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Stor Skattemelding AS",
            "first_financial_year": 2025,
            "organisation_form": "AS",
        },
    ).json()
    cid = company["id"]

    # Seed register snapshot (no auditor) + revenue + close 2025.
    from myntos.db.session import get_session
    from myntos.domain.ledger.models import CompanyRegisterSnapshot

    async def seed_snapshot() -> None:
        override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]
        sessions = override()
        db = await sessions.__anext__()
        db.add(
            CompanyRegisterSnapshot(
                company_id=cid,
                orgnr=ORGNR,
                unit={"organisasjonsnummer": ORGNR, "navn": "Stor Skattemelding AS"},
                roles=[],
            )
        )
        await db.flush()
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()

    assert client.portal is not None
    client.portal.call(seed_snapshot)

    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow",
            json={
                "type_code": "salg_utenfor_loven",
                "occurred_on": "2025-05-10",
                "gross_amount": "50000.00",
                "description": "Tjeneste",
            },
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/arsavslutning",
            json={"aar": 2025, "skattekostnad": "11000.00", "bekreftet": True},
        ).status_code
        == 201
    )

    # Queue a PDF vedlegg for 2025.
    att = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/2025/vedlegg",
        files={"file": ("beregning.pdf", PDF_BYTES, "application/pdf")},
    )
    assert att.status_code == 201, att.text

    up_ns = schema.skattemelding_upersonlig(2025).namespace
    utkast_xml = (
        f'<?xml version="1.0" encoding="utf-8"?>'
        f'<skattemelding xmlns="{up_ns}">'
        f"<partsnummer>3001570199</partsnummer>"
        f"<inntektsaar>2025</inntektsaar>"
        f"</skattemelding>"
    ).encode()
    resp_ns = (
        "no:skatteetaten:fastsetting:formueinntekt:skattemeldingognaeringsspesifikasjon:response:v2"
    )
    fetch_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<skattemeldingOgNaeringsspesifikasjonResponse xmlns="{resp_ns}">'
        "<dokumenter><skattemeldingdokument>"
        "<id>SKI:755:42</id>"
        "<type>skattemeldingUpersonlig</type>"
        f"<content>{base64.b64encode(utkast_xml).decode('ascii')}</content>"
        "</skattemeldingdokument></dokumenter>"
        "</skattemeldingOgNaeringsspesifikasjonResponse>"
    ).encode()
    val_ok_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<skattemeldingOgNaeringsspesifikasjonResponse xmlns="{resp_ns}">'
        "<resultatAvValidering>validertOK</resultatAvValidering>"
        "<skatteberegningsgrunnlag><skatt>11000</skatt></skatteberegningsgrunnlag>"
        "</skattemeldingOgNaeringsspesifikasjonResponse>"
    ).encode()

    poll_calls = 0
    uploaded_data_types: list[str] = []

    def skatt_handler(request: httpx.Request) -> httpx.Response:
        nonlocal poll_calls
        if request.method == "GET" and request.url.path == f"/api/skattemelding/v2/2025/{ORGNR}":
            return httpx.Response(
                200, content=fetch_xml, headers={"content-type": "application/xml"}
            )
        if request.method == "POST" and "/valider/asynkron/" in request.url.path:
            return httpx.Response(202, json={"jobbId": "async-job-999"})
        if request.method == "GET" and request.url.path.endswith("/valider/asynkron/async-job-999"):
            poll_calls += 1
            if poll_calls == 1:
                return httpx.Response(202, json={"status": "running"})
            return httpx.Response(
                200, content=val_ok_xml, headers={"content-type": "application/xml"}
            )
        return httpx.Response(404)

    def altinn_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/instances"):
            return httpx.Response(
                201,
                json={
                    "id": "50001337/11111111-2222-3333-4444-555555555555",
                    "instanceOwner": {"partyId": "50001337"},
                },
            )
        if request.method == "POST" and "/data" in request.url.path:
            dtype = request.url.params.get("dataType", "")
            uploaded_data_types.append(dtype)
            return httpx.Response(
                201, json={"id": f"el-{len(uploaded_data_types)}", "dataType": dtype}
            )
        if request.method == "PUT" and "/process/next" in request.url.path:
            return httpx.Response(200, json={"ended": "2026-04-01T12:00:00Z"})
        if request.method == "GET" and "/instances/50001337/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "id": "50001337/11111111-2222-3333-4444-555555555555",
                    "process": {"ended": "2026-04-01T12:00:00Z"},
                    "data": [],
                },
            )
        return httpx.Response(404)

    async def stub_gov_login(
        _db: Any, _user: Any, *, missing: str = "", purpose: Any = None
    ) -> tuple[None, str]:
        del missing, purpose
        return None, "stub-idporten-token"

    async def stub_exchange(_token: str) -> AltinnToken:
        return AltinnToken(
            value="stub-altinn-token",
            usable_until=datetime.now(UTC) + timedelta(minutes=10),
        )

    monkeypatch.setenv("SKATTEETATEN_API_BASE_URL", "https://api-test.sits.no")
    monkeypatch.setenv("SKATTEETATEN_IDPORTEN_API_BASE_URL", "https://idporten-api-test.sits.no")
    monkeypatch.setenv(
        "ALTINN_SKATTEMELDING_APP_URL",
        "https://skd.apps.tt02.altinn.no/skd/formueinntekt-skattemelding-v2",
    )
    # Lower threshold to 100 bytes so this real envelope takes the >10 MB async path.
    monkeypatch.setenv("SKATTEMELDING_ASYNC_THRESHOLD_BYTES", "100")
    get_settings.cache_clear()
    monkeypatch.setattr(skattemelding_api, "government_login_for", stub_gov_login)
    monkeypatch.setattr(skattemelding_api, "exchange_id_porten_token", stub_exchange)
    monkeypatch.setattr(
        skatt_client,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(skatt_handler)),
    )
    monkeypatch.setattr(
        altinn_instances,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(altinn_handler)),
    )

    class _DummyTokenProvider:
        def get_access_token(self, scopes: object) -> str:
            return "t"

    monkeypatch.setattr(skatt_client, "get_token_provider", _DummyTokenProvider)
    try:
        # Step 1: POST /kontroll -> HTTP 202 async job handle.
        started = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/skattemelding/kontroll",
            json={"aar": 2025, "ytelser_til_aksjonaerer": False},
        )
        assert started.status_code == 202, started.text
        job_body = started.json()
        assert job_body["company_id"] == cid
        assert job_body["job_id"] == "async-job-999"
        assert job_body["status"] == "pending"
        assert job_body["filing"] is None

        # Step 2: First poll -> still running.
        poll1 = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/skattemelding/2025/validering-jobb/async-job-999/oppdater",
        )
        assert poll1.status_code == 200, poll1.text
        assert poll1.json()["status"] == "running"
        assert poll1.json()["filing"] is None

        # Step 3: Second poll -> completed with validert SkattemeldingFiling.
        poll2 = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/skattemelding/2025/validering-jobb/async-job-999/oppdater",
        )
        assert poll2.status_code == 200, poll2.text
        p2 = poll2.json()
        assert p2["status"] == "completed"
        assert p2["filing"]["status"] == "validert"
        filing_id = p2["filing"]["id"]
        taxable = p2["filing"]["skattemessig_resultat"]

        # Step 4: Submit the validated filing -> uploads BOTH envelope and PDF vedlegg!
        submitted = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing_id}/send",
            json={"skattemessig_resultat": taxable, "bekreftet": True},
        )
        assert submitted.status_code == 200, submitted.text
        assert "skattemeldingOgNaeringsspesifikasjon" in uploaded_data_types
        assert "skattemelding-vedlegg" in uploaded_data_types
    finally:
        get_settings.cache_clear()
