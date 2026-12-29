"""Regression tests for pass-1 audit of be-aarsregnskap-arsoppgjor."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.aarsregnskap import prior_import
from myntos.aarsregnskap.compute import (
    DraftInput,
    LedgerAccountBalance,
    compute_aarsregnskap,
)
from myntos.aarsregnskap.compute.notes import exceeds_note_decimal_bounds
from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError
from myntos.api.v1 import arsoppgjor as arsoppgjor_api
from myntos.domain.arsoppgjor import saldobalanse, saldobalanse_pdf, skattekort
from myntos.domain.arsoppgjor.errors import InvalidFarmTaxCardError
from myntos.domain.ledger.models import Account, AccountType, Company, Transaction, TransactionLine
from myntos.integrations.aarsregnskap import (
    DATA_TYPE_RECEIPT_PDF,
    DATA_TYPE_SIGNATURE,
    AarsregnskapClient,
    AarsregnskapClientError,
)
from myntos.integrations.altinn.instances import (
    AltinnInstanceError,
    DataElement,
    Instance,
    InstanceRef,
)
from tests.conftest import register, write
from tests.test_aarsregnskap_api import (
    _create_closed_as,
    _enable_brreg_env,
    _stub_brreg_altinn,
)


def test_skattekort_rate_normalization_avoids_scientific_notation() -> None:
    """Whole-ten statutory rates (20, 50, 80, 100) must never serialize as 2E+1 / 8E+1 / 1E+2."""
    for raw_rate, expected in (
        (Decimal("80.0000"), "80"),
        (Decimal("100.0000"), "100"),
        (Decimal("85.5000"), "85.5"),
        (Decimal("0.0000"), "0"),
    ):
        jk = skattekort.compute_jordbrukskonto(
            year=2026,
            aktiv=True,
            inngaaende_saldo=Decimal("0.00"),
            overfoert_fra_drift=Decimal("100000.00"),
            valgt_sats=raw_rate,
        )
        assert str(jk.valgt_sats) == expected
        assert "E" not in str(jk.valgt_sats).upper()

    for raw_rate, expected in (
        (Decimal("20.0000"), "20"),
        (Decimal("50.0000"), "50"),
        (Decimal("100.0000"), "100"),
    ):
        tk = skattekort.compute_toemmerkonto(
            aktiv=True,
            inngaaende_saldo=Decimal("0.00"),
            overfoert_fra_skogbruk=Decimal("50000.00"),
            valgt_sats=raw_rate,
        )
        assert str(tk.valgt_sats) == expected
        assert "E" not in str(tk.valgt_sats).upper()

    with pytest.raises(InvalidFarmTaxCardError):
        skattekort.compute_jordbrukskonto(
            year=2026,
            aktiv=True,
            inngaaende_saldo=Decimal("0.00"),
            overfoert_fra_drift=Decimal("100000.00"),
            valgt_sats=Decimal("NaN"),
        )


def test_saldobalanse_prefers_explicit_closing_over_period_debit_credit() -> None:
    """Standard IB + Debet + Kredit + UB exports must read UB, not period Debet-Kredit."""
    content = (
        "Konto;Kontonavn;Inngående saldo;Debet;Kredit;Utgående saldo\n"
        "1920;Bankinnskudd;100 000,00;50 000,00;20 000,00;130 000,00\n"
        "2000;Aksjekapital;-100 000,00;0,00;0,00;-100 000,00\n"
        "2050;Annen egenkapital;0,00;0,00;30 000,00;-30 000,00\n"
    ).encode()
    rows = saldobalanse.parse(content)
    assert [(r.account_number, r.debit, r.credit) for r in rows] == [
        ("1920", Decimal("130000.00"), Decimal("0.00")),
        ("2000", Decimal("0.00"), Decimal("100000.00")),
        ("2050", Decimal("0.00"), Decimal("30000.00")),
    ]

    # Explicit closing debit/credit pairs still take top priority.
    closing_dc = (
        "Konto;Navn;Debet;Kredit;Utgående debet;Utgående kredit\n"
        "1920;Bank;10,00;5,00;130 000,00;\n"
        "2000;Aksjekapital;0,00;0,00;;130 000,00\n"
    ).encode()
    dc_rows = saldobalanse.parse(closing_dc)
    assert [(r.account_number, r.debit, r.credit) for r in dc_rows] == [
        ("1920", Decimal("130000.00"), Decimal("0.00")),
        ("2000", Decimal("0.00"), Decimal("130000.00")),
    ]

    # Double-negated strings must be refused rather than silently flipped positive.
    for bad in ("(-100)", "-100-", "(+100)", "(100)-"):
        with pytest.raises(ValueError, match="kan ikke lese"):
            saldobalanse.parse_amount(bad)


def test_subkrone_closed_disposition_rounding_is_absorbed_without_blocking() -> None:
    """Closed AS whose exact sub-krone disposition rounds to 0 kr must not trigger blocking diff."""
    company = Company(id=1, name="Avrunding AS", orgnr="999888777", organisation_form="AS")
    movements = [
        LedgerAccountBalance("3000", "Salgsinntekt", AccountType.INNTEKT, Decimal("-100.60")),
        LedgerAccountBalance("4000", "Varekostnad", AccountType.KOSTNAD, Decimal("50.10")),
        LedgerAccountBalance("6500", "Annen kostnad", AccountType.KOSTNAD, Decimal("50.10")),
        LedgerAccountBalance("8960", "Overført EK", AccountType.KOSTNAD, Decimal("0.40")),
    ]
    cumulative = [
        LedgerAccountBalance("1920", "Bank", AccountType.EIENDEL, Decimal("30000.40")),
        LedgerAccountBalance("2000", "Aksjekapital", AccountType.EGENKAPITAL, Decimal("-30000.00")),
        LedgerAccountBalance(
            "2050", "Annen egenkapital", AccountType.EGENKAPITAL, Decimal("-0.40")
        ),
    ]
    draft = DraftInput(
        approval_date=date(2026, 4, 1),
        confirming_representative="Kari Nordmann",
    )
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
        draft=draft,
        today=date(2026, 4, 15),
    )
    assert computed.aarsresultat == 1
    assert computed.current_values["sum_overfoeringer"] == 1
    codes = {f.code for f in computed.findings}
    assert "disponering_stemmer_ikke" not in codes
    assert not computed.blocked

    # Control: truly undisposed closed year (no 89xx postings at all) must still block.
    undisposed = compute_aarsregnskap(
        company=company,
        year=2025,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
        year_closed=True,
        current_movements=movements[:3],
        current_cumulative=[*cumulative[:2], *movements[:3]],
        prior_movements=None,
        prior_cumulative=None,
        draft=draft,
        today=date(2026, 4, 15),
    )
    assert "disponering_stemmer_ikke" in {f.code for f in undisposed.findings}
    assert undisposed.blocked


def test_note_bounds_and_prior_import_edge_cases() -> None:
    """Extreme Decimals, overflowing CSV sums, blank leading lines, and malformed Brreg JSON."""
    assert exceeds_note_decimal_bounds(Decimal("1e30")) is True
    assert exceeds_note_decimal_bounds(Decimal("1000000000")) is True
    assert exceeds_note_decimal_bounds(Decimal("999999999.00")) is False
    assert exceeds_note_decimal_bounds(Decimal("1e-30")) is False

    # CSV whose summed accounts exceed 15-digit Tallrestriksjon fails cleanly with domain error.
    overflow_csv = (
        b"Konto;Navn;UB\n"
        b"3000;Salg A;-999999999999999\n"
        b"3010;Salg B;-999999999999999\n"
        b"1920;Bank;999999999999999\n"
    )
    with pytest.raises(InvalidAarsregnskapDataError, match="15 siffer"):
        prior_import.parse_prior_year_uploads([("saldo.csv", overflow_csv)], for_year=2025)

    # Leading blank lines in headerless saldobalanse CSV still parse cleanly.
    blank_leading_csv = b"\n\n1920;Bank;50000\n2000;Aksjekapital;-30000\n2050;Annen EK;-20000\n"
    parsed_csv = prior_import.parse_prior_year_uploads(
        [("saldo.csv", blank_leading_csv)], for_year=2025
    )
    assert parsed_csv.prior_year_overrides["bankinnskudd_kontanter"] == 50000

    # RR-0002 XML with out-of-bounds antallAarsverk drops the invalid hint safely.
    rr_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <melding xmlns="http://schema.brreg.no/regnsys/aarsregnskap_vanlig/underskjema"
             dataFormatId="758" dataFormatVersion="51980">
      <Rapport-RR0002U><aarsregnskap>
        <regnskapstype orid="25942">S</regnskapstype>
        <valuta orid="34984">NOK</valuta>
        <valoer orid="28974">H</valoer>
      </aarsregnskap></Rapport-RR0002U>
      <Skjemainnhold-RR0002U>
        <resultatregnskapDriftsresultat>
          <inntekt><salgsinntekt><aarets orid="1340">50000</aarets></salgsinntekt></inntekt>
        </resultatregnskapDriftsresultat>
        <noter><noteAarsverkTjenestePensjon>
          <antallAarsverk orid="37467">999999999999999</antallAarsverk>
        </noteAarsverkTjenestePensjon></noter>
      </Skjemainnhold-RR0002U>
    </melding>"""
    parsed_rr = prior_import.parse_prior_year_uploads([("rr.xml", rr_xml)], for_year=2025)
    assert parsed_rr.prior_year_overrides["salgsinntekt"] == 50000
    assert "antall_aarsverk" not in parsed_rr.note_hints

    # Malformed non-dict nested fields in Brreg JSON do not raise AttributeError.
    weird_records: list[Any] = [
        "not-a-dict",
        {
            "regnskapstype": "SELSKAP",
            "regnskapsperiode": {"tilDato": "2024-12-31"},
            "resultatregnskapResultat": {
                "driftsresultat": {"driftsinntekter": {"salgsinntekter": 1000}}
            },
            "eiendeler": ["unexpected-list"],
            "egenkapitalGjeld": "unexpected-str",
            "revisjon": 42,
        },
    ]
    parsed_brreg = prior_import.parse_brreg_regnskap_json(weird_records, for_year=2025)
    assert parsed_brreg.prior_year_overrides["salgsinntekt"] == 1000


def test_draft_save_rejects_bool_overrides_overflow_dividend_and_excess_board_members(
    client: TestClient,
) -> None:
    company = _create_closed_as(client, year=2025)
    cid = company["id"]

    bool_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={"aar": 2025, "prior_year_overrides": {"salgsinntekt": True}},
    )
    assert bool_res.status_code == 422, bool_res.text

    div_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={"aar": 2025, "dividend_proposed": "9999999999999999"},
    )
    assert div_res.status_code == 422, div_res.text

    members_res = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={
            "aar": 2025,
            "board_members": [{"name": f"Medlem {i}", "role": "Styremedlem"} for i in range(21)],
        },
    )
    assert members_res.status_code == 422, members_res.text


def test_direct_sign_failure_still_archives_prepared_xml_and_pdf(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When signer_direkte fails on sign, prepared XMLs + PDF must already be archived."""
    company = _create_closed_as(client, year=2025)
    cid = company["id"]
    _enable_brreg_env(monkeypatch)
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={
            "aar": 2025,
            "approval_date": "2026-05-15",
            "confirming_representative": "Kari Nordmann",
        },
    )
    _stub_brreg_altinn(monkeypatch, fail_on_action="sign")
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/send",
        json={
            "aar": 2025,
            "aarsresultat": 156000,
            "sum_eiendeler": 230000,
            "bekreftet": True,
            "signer_direkte": True,
            "legg_ved_pdf": True,
        },
    )
    assert res.status_code == 502, res.text

    overview = client.get(f"/api/v1/companies/{cid}/aarsregnskap?aar=2025").json()
    assert len(overview["filings"]) == 1
    doc_types = {d["document_type"] for d in overview["filings"][0]["documents"]}
    assert {"hovedskjema", "underskjema", "vedlegg_pdf"}.issubset(doc_types)


@pytest.mark.asyncio
async def test_download_receipts_preserves_pdf_when_signature_download_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A transient failure fetching signature must not discard an already-fetched receipt PDF."""
    client = AarsregnskapClient("https://brg.apps.tt02.altinn.no/brg/aarsregnskap-vanlig-202406")
    ref = InstanceRef.parse("50012345/11111111-2222-3333-4444-555555555555")
    inst = Instance(
        ref=ref,
        current_task=None,
        process_ended=True,
        data=(
            DataElement(
                id="pdf-1",
                data_type=DATA_TYPE_RECEIPT_PDF,
                content_type="application/pdf",
                filename="kvittering.pdf",
                size=16,
            ),
            DataElement(
                id="sig-1",
                data_type=DATA_TYPE_SIGNATURE,
                content_type="application/json",
                filename="signatur.json",
                size=16,
            ),
        ),
        raw={},
    )

    async def _fake_get_instance(_ref: InstanceRef, *, token: str) -> Instance:
        assert token == "tok"
        return inst

    async def _fake_download_data(_ref: InstanceRef, *, token: str, element_id: str) -> bytes:
        assert token == "tok"
        if element_id == "pdf-1":
            return b"%PDF-1.4 receipt"
        raise AltinnInstanceError("Altinn 503", status_code=503, uncertain=True)

    monkeypatch.setattr(client._apps, "get_instance", _fake_get_instance)
    monkeypatch.setattr(client._apps, "download_data", _fake_download_data)

    status_res = await client.fetch_status(ref, token="tok")
    assert status_res.process_ended is True
    assert [a.document_type for a in status_res.artifacts] == ["kvittering_pdf"]
    assert status_res.artifacts[0].content == b"%PDF-1.4 receipt"

    # fetch_status must also forward status_code and uncertain on get_instance error.
    async def _fail_get(_ref: InstanceRef, *, token: str) -> Instance:
        raise AltinnInstanceError("Altinn timeout", status_code=504, uncertain=True)

    monkeypatch.setattr(client._apps, "get_instance", _fail_get)
    with pytest.raises(AarsregnskapClientError) as exc_info:
        await client.fetch_status(ref, token="tok")
    assert exc_info.value.status_code == 504
    assert exc_info.value.uncertain is True


def test_close_year_returns_non_null_closed_at_timestamp(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = register(client)
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": "910000004",
            "name": "Close Stamp AS",
            "first_financial_year": 2025,
            "organisation_form": "AS",
            "vat_registered": False,
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]
    monkeypatch.setattr(arsoppgjor_api, "_today", lambda: date(2026, 2, 1))
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning",
        json={"aar": 2025, "skattekostnad": "0.00", "bekreftet": True},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["closed"] is True
    assert body["closed_at"] is not None


def test_buskap_opening_rejects_invalid_valuation_and_uttak_post_withdraw_flow(
    client: TestClient,
) -> None:
    session = register(client)
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": "910000004",
            "name": "Dal Gaard ENK",
            "first_financial_year": 2025,
            "organisation_form": "ENK",
            "vat_registered": False,
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    # Non-landbruk company is rejected cleanly before locking.
    no_farm = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/landbruk/uttak",
        json={"aar": 2025, "lines": [{"product": "ved", "quantity": "1"}]},
    )
    assert no_farm.status_code == 409, no_farm.text
    assert no_farm.json()["code"] == "segment_not_enabled"

    # Enable landbruk add-on.
    enable = write(client, "PUT", f"/api/v1/companies/{cid}/landbruk", json={"enabled": True})
    assert enable.status_code == 200, enable.text

    # Opening buskap line with invalid valuation enum must be rejected as ukjent_verdsetting.
    bad_val = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/landbruk/telling/kontroll",
        json={
            "aar": 2025,
            "lines": [
                {
                    "side": "inngaende",
                    "category": "storfe_kyr_ib",
                    "quantity": "2",
                    "unit_value": "9000",
                    "valuation": "ugyldig",
                },
                {
                    "side": "utgaende",
                    "category": "storfe_kyr_tilfort",
                    "quantity": "2",
                },
            ],
        },
    )
    assert bad_val.status_code == 200, bad_val.text
    assert bad_val.json()["postable"] is False
    assert "ukjent_verdsetting" in {f["code"] for f in bad_val.json()["findings"]}

    # Posting and withdrawing private uttak succeeds under canonical Company -> FinancialYear lock.
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/landbruk/uttak",
        json={"aar": 2025, "lines": [{"product": "ved", "quantity": "2"}]},
    )
    assert posted.status_code == 201, posted.text
    withdrawn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/landbruk/uttak/reversering",
        json={"aar": 2025},
    )
    assert withdrawn.status_code == 201, withdrawn.text
    assert withdrawn.json()["withdrawn"] is True


def test_saldobalanse_pdf_handles_naive_archived_at_datetime() -> None:
    company = Company(id=1, name="Pdf Test AS", orgnr="999888777", organisation_form="AS")
    acc_bank = Account(
        id=1,
        company_id=1,
        account_number="1920",
        description="Bankinnskudd",
        account_type=AccountType.EIENDEL,
    )
    acc_cap = Account(
        id=2,
        company_id=1,
        account_number="2000",
        description="Aksjekapital",
        account_type=AccountType.EGENKAPITAL,
    )
    tx = Transaction(
        id=1,
        journal_id=1,
        transaction_id="IB-1",
        financial_year=2025,
        period=1,
        transaction_date=date(2025, 1, 1),
        gl_posting_date=date(2025, 1, 1),
        description="Inngående balanse 2025",
    )
    tx.lines = [
        TransactionLine(
            id=1,
            record_id="1",
            account=acc_bank,
            description="Bank",
            debit=Decimal("30000.00"),
            credit=Decimal("0.00"),
        ),
        TransactionLine(
            id=2,
            record_id="2",
            account=acc_cap,
            description="Aksjekapital",
            debit=Decimal("0.00"),
            credit=Decimal("30000.00"),
        ),
    ]
    pdf_bytes = saldobalanse_pdf.render_saldobalanse_pdf(
        company=company,
        transaction=tx,
        year=2025,
        source_kind="saldobalanse",
        source_filename="saldo.csv",
        source_sha256="a" * 64,
        archived_at=datetime(2026, 3, 15, 10, 0, 0),
    )
    assert pdf_bytes.startswith(b"%PDF-1.4")
