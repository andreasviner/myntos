"""Wave 16 behavioral, concurrency, and vendored-XSD regression tests for domain-filings.

Covers all 22 assigned findings across ``aarsregnskap``, ``aksjonaer``, and
``skattemelding``:
- aarsregnskap:  #37, #117, #118, #119, #120, #121, #122, #182, #183, #184, #207
- aksjonaer:     #38, #39, #40, #123, #124, #185, #206
- skattemelding: #45, #127, #128, #186
"""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from lxml import etree
from sqlalchemy import event as sa_event
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.aarsregnskap import service as aars_service
from myntos.aarsregnskap._loaders import _load_fixed_asset_summary
from myntos.aarsregnskap.compute import (
    DraftInput,
    LedgerAccountBalance,
    ShareholderSummary,
    compute_aarsregnskap,
)
from myntos.aarsregnskap.compute.engine import _max_rounding_residual
from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError
from myntos.aarsregnskap.prior_import import parse_brreg_regnskap_json, parse_prior_year_uploads
from myntos.aarsregnskap.prior_import.csv_parser import _parse_saldobalanse_csv
from myntos.aarsregnskap.prior_import.types import (
    ImportedAarsregnskapPrior,
    _balances_to_overrides,
)
from myntos.aarsregnskap.xmlwriter import render_hovedskjema, render_underskjema
from myntos.aksjonaer import compute as aks_compute
from myntos.aksjonaer import service as aks_service
from myntos.aksjonaer import xmlwriter as aks_xmlwriter
from myntos.aksjonaer._bounds import (
    MAX_DB_BIGINT,
    exceeds_rf1086_decimal_2,
    exceeds_rf1086_decimal_6,
    exceeds_rf1086_int,
)
from myntos.aksjonaer.errors import InvalidAksjonaerDataError
from myntos.aksjonaer.models import ShareClass, Shareholder, ShareOpeningHolding
from myntos.aksjonaer.xmlwriter.prefill import (
    ParsedPrefill,
    PrefillShareClass,
    PrefillShareholder,
    parse_prefill_documents,
)
from myntos.auth.digdir_check import sample_grunnlag
from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.anlegg.models import FixedAsset, FixedAssetOpening
from myntos.domain.anlegg.rules import Saldogruppe
from myntos.domain.anlegg.saldo import GainLossYear, SaldoSpecification, SaldoYear
from myntos.domain.arsoppgjor.findings import Severity
from myntos.domain.identity.models import Organization, User
from myntos.domain.ledger.models import Account, AccountType, Company, FinancialYear
from myntos.skattemelding import (
    grunnlag_store,
    prior_import,
    schema,
    upersonlig,
    xmlwriter,
)
from myntos.skattemelding.envelope import FetchedMelding
from myntos.skattemelding.errors import InvalidSkattemeldingImportError
from myntos.skattemelding.naeringsspesifikasjon import (
    AccountFigures,
    JordbrukskontoSpec,
    TemporaryDifferenceInput,
    ToemmerkontoSpec,
    build,
)
from myntos.skattemelding.naeringsspesifikasjon.document import document as nsp_document
from myntos.skattemelding.prior_import import ImportedSkattemeldingPrior, ImportedTempDiff

# --- Vendored XSD validators & compact helpers ------------------------------

_XML_PARSER = etree.XMLParser(resolve_entities=False, no_network=True)
_SKATT_XSD_DIR = Path(schema.__file__).parent / "xsd"
_AARS_XSD_DIR = Path(__file__).parent / "fixtures" / "aarsregnskap"
_AKS_XSD_DIR = Path(__file__).parent / "fixtures" / "aksjonaer"


def _load_xsd(path: Path) -> etree.XMLSchema:
    return etree.XMLSchema(etree.parse(str(path), _XML_PARSER))


_AARS_HOVED_LIVE = _load_xsd(_AARS_XSD_DIR / "RR-0002_1266-51820.xsd")
_AARS_HOVED_2027 = _load_xsd(_AARS_XSD_DIR / "RR-0002_1266-51820_januar_2027.xsd")
_AARS_UNDER_LIVE = _load_xsd(_AARS_XSD_DIR / "RR-0002-U_758-51980.xsd")
_AARS_UNDER_2027 = _load_xsd(_AARS_XSD_DIR / "RR-0002-U_758-51980_januar_2027.xsd")
_AKS_HOVED_XSD = _load_xsd(_AKS_XSD_DIR / "aksjonaerregisteroppgaveHovedskjema.xsd")
_AKS_UNDER_XSD = _load_xsd(_AKS_XSD_DIR / "aksjonaerregisteroppgaveUnderskjema.xsd")

TENOR_FNR_1 = "26829398612"
TENOR_FNR_2 = "08866995401"
VALID_ORGNR = "915933149"
OTHER_ORGNR = "987654325"


def _assert_skatt_xsd(filename: str, xml_bytes: bytes) -> None:
    _load_xsd(_SKATT_XSD_DIR / filename).assertValid(etree.fromstring(xml_bytes, _XML_PARSER))


def _assert_aars_xsds(hoved_xml: str, under_xml: str) -> None:
    h_doc = etree.fromstring(hoved_xml.encode("utf-8"), _XML_PARSER)
    u_doc = etree.fromstring(under_xml.encode("utf-8"), _XML_PARSER)
    for xsd, doc in (
        (_AARS_HOVED_LIVE, h_doc),
        (_AARS_HOVED_2027, h_doc),
        (_AARS_UNDER_LIVE, u_doc),
        (_AARS_UNDER_2027, u_doc),
    ):
        xsd.assertValid(doc)


def _assert_aks_xsds(hoved_xml: str, unders: tuple[tuple[int, str, str], ...]) -> None:
    _AKS_HOVED_XSD.assertValid(etree.fromstring(hoved_xml.encode("utf-8"), _XML_PARSER))
    for _, _, u_xml in unders:
        _AKS_UNDER_XSD.assertValid(etree.fromstring(u_xml.encode("utf-8"), _XML_PARSER))


@asynccontextmanager
async def _open_db(tmp_path: Path) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'wave16.db'}")
    install_sqlite_savepoint_support(engine)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as db:
            yield db
    finally:
        await engine.dispose()


async def _seed_org_user_company(
    db: AsyncSession,
    *,
    form: str = "AS",
    orgnr: str = VALID_ORGNR,
    name: str = "Nordlys Test AS",
    landbruk: bool = False,
) -> tuple[User, Company]:
    user = User(
        email=f"w16-{orgnr}-{form.lower()}@example.no", password_hash="x", full_name="Test Eier"
    )
    org = Organization(name=name, slug=f"org-w16-{orgnr}-{form}")
    db.add_all([user, org])
    await db.flush()
    company = Company(
        organization_id=org.id,
        orgnr=orgnr,
        name=name,
        organisation_form=form,
        landbruk=landbruk,
    )
    db.add(company)
    await db.flush()
    return user, company


async def _seed_year(
    db: AsyncSession,
    company: Company,
    year: int,
    *,
    closed: bool = False,
) -> FinancialYear:
    fy = FinancialYear(
        company_id=company.id,
        year=year,
        start_date=date(year, 1, 1),
        end_date=date(year, 12, 31),
        closed_at=utc_now() if closed else None,
    )
    db.add(fy)
    await db.flush()
    return fy


def _aars_co(*, form: str = "AS", name: str = "Nordlys Teknologi AS") -> Company:
    return Company(organization_id=1, orgnr=VALID_ORGNR, name=name, organisation_form=form)


def _minimal_aars_balances() -> tuple[list[LedgerAccountBalance], list[LedgerAccountBalance]]:
    mov = [
        LedgerAccountBalance("3000", "Salg", AccountType.INNTEKT, Decimal("-500000.00")),
        LedgerAccountBalance("5000", "Lønn", AccountType.KOSTNAD, Decimal("200000.00")),
        LedgerAccountBalance("6300", "Husleie", AccountType.KOSTNAD, Decimal("100000.00")),
        LedgerAccountBalance("8300", "Skatt", AccountType.KOSTNAD, Decimal("44000.00")),
        LedgerAccountBalance("8960", "Overført EK", AccountType.KOSTNAD, Decimal("156000.00")),
    ]
    cum = [
        LedgerAccountBalance("1920", "Bank", AccountType.EIENDEL, Decimal("250000.00")),
        LedgerAccountBalance("2000", "AK", AccountType.EGENKAPITAL, Decimal("-30000.00")),
        LedgerAccountBalance("2050", "Annen EK", AccountType.EGENKAPITAL, Decimal("-176000.00")),
        LedgerAccountBalance("2500", "Skatt", AccountType.GJELD, Decimal("-44000.00")),
    ]
    return mov, cum


def _comp_aars(
    co: Company,
    mov: list[LedgerAccountBalance],
    cum: list[LedgerAccountBalance],
    *,
    draft: DraftInput | None = None,
    prior_mov: list[LedgerAccountBalance] | None = None,
    prior_cum: list[LedgerAccountBalance] | None = None,
    shareholders: list[ShareholderSummary] | None = None,
    share_count: int | None = None,
    par_value: Decimal | None = None,
    year_closed: bool = True,
) -> Any:
    return compute_aarsregnskap(
        company=co,
        year=2025,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
        current_movements=mov,
        current_cumulative=cum,
        prior_movements=prior_mov,
        prior_cumulative=prior_cum,
        draft=draft or DraftInput(),
        shareholders=shareholders,
        share_count=share_count,
        par_value=par_value,
        year_closed=year_closed,
    )


def _ns(defaults: dict[str, Any], kw: dict[str, Any], *nones: str) -> Any:
    return SimpleNamespace(**(dict.fromkeys(nones) | defaults | kw))


def _aks_co(**kw: Any) -> Company:
    base = {
        "id": 1,
        "orgnr": VALID_ORGNR,
        "name": "Nordlys Teknologi AS",
        "organisation_form": "AS",
        "address_line": "Storgata 12",
        "postal_code": "0155",
        "city": "Oslo",
        "email": "post@nordlys.example",
        "phone": "+47 900 12 345",
    }
    return cast(Company, _ns(base, kw))


def _aks_holder(hid: int, **kw: Any) -> Shareholder:
    base = {
        "id": hid,
        "kind": "person",
        "name": f"Aksjonær {hid}",
        "national_id": TENOR_FNR_1 if hid == 1 else TENOR_FNR_2,
        "address": "Storgata 1",
        "postal_code": "0155",
        "city": "Oslo",
        "country_code": "NO",
        "is_own_shares": False,
    }
    return cast(Shareholder, _ns(base, kw, "orgnr", "foreign_id", "email"))


def _aks_sc(**kw: Any) -> ShareClass:
    base = {
        "id": 1,
        "code": "01",
        "name": "Ordinære aksjer",
        "opening_year": 2025,
        "opening_shares": 100,
        "opening_par_value": Decimal("300"),
        "opening_share_capital": Decimal("30000.00"),
        "opening_paid_in_capital": Decimal("30000.00"),
        "opening_paid_in_premium": Decimal("0.00"),
        "opening_holdings": [SimpleNamespace(shareholder_id=1, shares=100)],
        "events": [],
    }
    return cast(ShareClass, _ns(base, kw, "isin"))


def _aks_line(sid: int, **kw: Any) -> Any:
    nones = (
        "amount",
        "paid_in_premium",
        "withholding_tax",
        "withholding_tax_rate",
        "withholding_tax_country",
        "counterparty_national_id",
        "counterparty_orgnr",
    )
    return _ns({"shareholder_id": sid, "role": "mottaker", "shares": 0}, kw, *nones)


def _aks_ev(eid: int, etype: str, **kw: Any) -> Any:
    nones = (
        "subtype",
        "total_shares",
        "par_value_after",
        "total_amount",
        "premium_amount",
        "amount_per_share",
        "details_json",
    )
    return _ns(
        {"id": eid, "event_type": etype, "event_date": date(2025, 6, 1), "lines": []},
        kw,
        *nones,
    )


# --- AARSREGNSKAP (#37, #117-#122, #182-#184, #207) -------------------------


@pytest.mark.asyncio
async def test_aars_37_max_tallrestriksjon_prior_note2_and_valoer_m(tmp_path: Path) -> None:
    """#37: Enforce MAX_TALLRESTRIKSJON on valoer=M, prior import, prior_values, and Note 2."""
    huge_rr0002 = (
        b'<melding dataFormatId="758"><regnskapstype>S</regnskapstype>'
        b"<valuta>NOK</valuta><valoer>M</valoer>"
        b'<salgsinntekter><aarets orid="1340">1000000000</aarets></salgsinntekter></melding>'
    )
    with pytest.raises(InvalidAarsregnskapDataError, match="tallområde"):
        parse_prior_year_uploads(
            [("huge.xml", huge_rr0002)], for_year=2025, expected_orgnr=VALID_ORGNR
        )

    async with _open_db(tmp_path) as db:
        user, co = await _seed_org_user_company(db, form="AS")
        await _seed_year(db, co, 2025)
        await db.commit()
        with pytest.raises(InvalidAarsregnskapDataError, match="15 siffer"):
            await aars_service.apply_prior_year_import(
                db,
                co,
                2025,
                user_id=user.id,
                imported=ImportedAarsregnskapPrior(
                    source="manual",
                    source_year=2024,
                    prior_year_overrides={"salgsinntekt": 1_000_000_000_000_000},
                ),
            )

    co = _aars_co()
    mov, cum = _minimal_aars_balances()
    c_prior_bad = _comp_aars(
        co,
        mov,
        cum,
        draft=DraftInput(
            approval_date=date(2026, 5, 1),
            confirming_representative="Kari Nordmann",
            prior_year_overrides={"salgsinntekt": 1_000_000_000_000_000},
        ),
    )
    assert any(
        f.code == "noteverdi_utenfor_grense" and f.severity == Severity.FEIL
        for f in c_prior_bad.findings
    )

    mov_note2_bad = [
        LedgerAccountBalance("3000", "Salg", AccountType.INNTEKT, Decimal("-1000000000000000")),
        LedgerAccountBalance("5000", "Lønn", AccountType.KOSTNAD, Decimal("1000000000000000")),
    ]
    c_note2_bad = _comp_aars(
        co,
        mov_note2_bad,
        cum,
        draft=DraftInput(
            approval_date=date(2026, 5, 1),
            confirming_representative="Kari Nordmann",
        ),
    )
    assert any(
        f.code == "noteverdi_utenfor_grense" and "Note 2 (lønnskostnader)" in f.message
        for f in c_note2_bad.findings
    )


@pytest.mark.asyncio
async def test_aars_117_linear_monthly_before_rolled_start_year_kept(tmp_path: Path) -> None:
    """#117: Older linear_monthly assets outside rolled_start_year are not subtracted."""
    async with _open_db(tmp_path) as db:
        user, co = await _seed_org_user_company(db, form="AS")
        await _seed_year(db, co, 2025)
        db.add(
            Account(
                company_id=co.id,
                account_number="1200",
                description="Maskiner",
                account_type=AccountType.EIENDEL,
            )
        )
        db.add_all(
            [
                FixedAssetOpening(
                    company_id=co.id,
                    year=2025,
                    saldogruppe=Saldogruppe.D.value,
                    account_number="1200",
                    amount=Decimal("200000.00"),
                    created_by_user_id=user.id,
                ),
                FixedAsset(
                    company_id=co.id,
                    description="Gammel lineær maskin",
                    saldogruppe=Saldogruppe.D.value,
                    account_number="1200",
                    acquired_on=date(2022, 1, 1),
                    cost=Decimal("100000.00"),
                    opening_value=Decimal("60000.00"),
                    opening_year=2024,
                    accounting_depreciation_method="linear_monthly",
                    useful_life_months=60,
                ),
                FixedAsset(
                    company_id=co.id,
                    description="Gammel ikke-brought maskin",
                    saldogruppe=Saldogruppe.D.value,
                    account_number="1200",
                    acquired_on=date(2023, 6, 1),
                    cost=Decimal("50000.00"),
                    accounting_depreciation_method="linear_monthly",
                    useful_life_months=60,
                ),
            ]
        )
        await db.commit()

        summary = await _load_fixed_asset_summary(db, co, 2025)
        # Collective opening saldo is 200k; neither pre-2025 linear asset entered
        # saldo.roll_forward, so only the linear assets' own opening values add on top.
        assert summary.tangible_opening_cost == 200000 + 60000 + 50000


def test_aars_118_note2_payroll_uses_resolved_mapping_key() -> None:
    """#118: Note 2 payroll breakdown follows key=='lonnskostnad', not account range 5000-5999."""
    co = _aars_co()
    mov = [
        LedgerAccountBalance("3000", "Salg", AccountType.INNTEKT, Decimal("-500000.00")),
        LedgerAccountBalance("5000", "Egentlig drift", AccountType.KOSTNAD, Decimal("80000.00")),
        LedgerAccountBalance("6900", "Custom lønn", AccountType.KOSTNAD, Decimal("120000.00")),
        LedgerAccountBalance("8960", "Overført EK", AccountType.KOSTNAD, Decimal("300000.00")),
    ]
    cum = [
        LedgerAccountBalance("1920", "Bank", AccountType.EIENDEL, Decimal("300000.00")),
        LedgerAccountBalance("2000", "AK", AccountType.EGENKAPITAL, Decimal("-30000.00")),
        LedgerAccountBalance("2050", "Annen EK", AccountType.EGENKAPITAL, Decimal("-270000.00")),
    ]
    draft = DraftInput(
        account_mapping={
            "5000": "annen_driftskostnad",
            "6900": "lonnskostnad",
        }
    )
    comp = _comp_aars(co, mov, cum, draft=draft)
    assert comp.current_values["lonnskostnad"] == 120000
    assert comp.notes.sum_lonnskostnad_aarets == 120000
    assert comp.notes.andre_ytelser_aarets == 120000
    assert comp.notes.lonn_aarets == 0


def test_aars_119_dynamic_rounding_residual_many_half_krone_leaves() -> None:
    """#119: >10 leaf lines rounding by .50 stay balanced when exact_diff < 0.05."""
    keys = tuple(f"k{i}" for i in range(14))
    exact = dict.fromkeys(keys, Decimal("10.50"))
    assert _max_rounding_residual(exact, keys) == 8

    # 14 income leaves at 10.50 each (= 147.00 exact, 154 rounded) vs 147.00 bank.
    co = _aars_co()
    mov = [
        LedgerAccountBalance(str(3000 + i), f"S{i}", AccountType.INNTEKT, Decimal("-10.50"))
        for i in range(14)
    ] + [LedgerAccountBalance("8960", "Overført EK", AccountType.KOSTNAD, Decimal("147.00"))]
    cum = [
        LedgerAccountBalance(str(1500 + i), f"F{i}", AccountType.EIENDEL, Decimal("10.50"))
        for i in range(14)
    ] + [
        LedgerAccountBalance("2000", "AK", AccountType.EGENKAPITAL, Decimal("-147.00")),
    ]
    ov = _balances_to_overrides(movements=mov, cumulative=cum, account_mapping=None)
    assert ov["salgsinntekt"] == 147
    assert ov["kundefordringer"] == 147

    comp = _comp_aars(
        co,
        mov,
        [
            LedgerAccountBalance("1920", "Bank", AccountType.EIENDEL, Decimal("147.00")),
            LedgerAccountBalance("2000", "AK", AccountType.EGENKAPITAL, Decimal("-147.00")),
        ],
    )
    assert "balanse_stemmer_ikke" not in {f.code for f in comp.findings}


def test_aars_120_csv_parser_prefers_explicit_ub_debit_credit() -> None:
    """#120: Explicit UB Debet/Kredit beats generic movement Saldo column."""
    raw = (
        b"Konto;Kontonavn;Endring saldo;UB Debet;UB Kredit\n"
        b"1920;Bank;100;5000;0\n"
        b"2000;Aksjekapital;-100;0;5000\n"
    )
    parsed = _parse_saldobalanse_csv(raw, for_year=2025, account_mapping=None)
    assert parsed.prior_year_overrides["bankinnskudd_kontanter"] == 5000
    assert parsed.prior_year_overrides["selskapskapital"] == 5000


def test_aars_121_orgnr_checked_on_nsp_envelope_and_multi_rr0002() -> None:
    """#121: Reject mismatched NSP envelope TIN and conflicting multi-file RR-0002 orgnrs."""
    nsp_ok = (
        b'<?xml version="1.0" encoding="UTF-8"?><naeringsspesifikasjon>'
        b"<inntektsaar>2024</inntektsaar></naeringsspesifikasjon>"
    )
    b64_nsp = base64.b64encode(nsp_ok).decode("ascii")
    wrong_env = (
        f'<?xml version="1.0" encoding="UTF-8"?><skattemeldingOgNaeringsspesifikasjonRequest>'
        f"<innsendingsinformasjon><tin>{OTHER_ORGNR}</tin></innsendingsinformasjon>"
        f"<dokumenter><dokument><type>naeringsspesifikasjon</type>"
        f"<content>{b64_nsp}</content></dokument></dokumenter>"
        f"</skattemeldingOgNaeringsspesifikasjonRequest>"
    ).encode()
    with pytest.raises(InvalidAarsregnskapDataError, match=OTHER_ORGNR):
        parse_prior_year_uploads(
            [("env.xml", wrong_env)], for_year=2025, expected_orgnr=VALID_ORGNR
        )

    rr1 = (
        f'<melding dataFormatId="1266"><organisasjonsnummer orid="18">{VALID_ORGNR}'
        f"</organisasjonsnummer></melding>"
    ).encode()
    rr2 = (
        f'<melding dataFormatId="1266"><organisasjonsnummer orid="18">{OTHER_ORGNR}'
        f"</organisasjonsnummer></melding>"
    ).encode()
    with pytest.raises(InvalidAarsregnskapDataError, match="ulike organisasjonsnumre"):
        parse_prior_year_uploads([("a.xml", rr1), ("b.xml", rr2)], for_year=2025)


def test_aars_122_brreg_derives_missing_asset_totals_from_sum_eiendeler() -> None:
    """#122: Derive missing anlegg/omlop totals when Brreg omits sub-objects."""
    both_missing = {
        "aar": 2024,
        "regnskapsperiode": {"tilDato": "2024-12-31"},
        "eiendeler": {"sumEiendeler": 400000},
        "egenkapitalGjeld": {
            "egenkapital": {"sumEgenkapital": 300000},
            "gjeldOversikt": {"sumGjeld": 100000},
        },
    }
    res1 = parse_brreg_regnskap_json([both_missing], for_year=2025)
    assert res1.prior_year_overrides["andre_kortsiktige_fordringer"] == 400000

    omlop_missing = {
        "aar": 2024,
        "regnskapsperiode": {"tilDato": "2024-12-31"},
        "eiendeler": {"anleggsmidler": {"sumAnleggsmidler": 150000}, "sumEiendeler": 400000},
        "egenkapitalGjeld": {"egenkapital": {"sumEgenkapital": 400000}},
    }
    res2 = parse_brreg_regnskap_json([omlop_missing], for_year=2025)
    assert res2.prior_year_overrides["driftslosore_inventar"] == 150000
    assert res2.prior_year_overrides["andre_kortsiktige_fordringer"] == 250000


def test_aars_182_183_184_sub_ore_par_note2_net_zero_and_illegal_xml_chars() -> None:
    """#182, #183, #184: Sub-øre par_value, Note 2 sum=0 emitted, illegal XML chars stripped."""
    co = _aars_co()
    mov_zero_lonn = [
        LedgerAccountBalance("3000", "Salg", AccountType.INNTEKT, Decimal("-500000.00")),
        LedgerAccountBalance("5000", "Lønn", AccountType.KOSTNAD, Decimal("10000.00")),
        LedgerAccountBalance("5990", "Refusjon", AccountType.KOSTNAD, Decimal("-10000.00")),
        LedgerAccountBalance("6300", "Husleie", AccountType.KOSTNAD, Decimal("100000.00")),
        LedgerAccountBalance("8960", "Overført EK", AccountType.KOSTNAD, Decimal("400000.00")),
    ]
    cum = [
        LedgerAccountBalance("1920", "Bank", AccountType.EIENDEL, Decimal("430000.00")),
        LedgerAccountBalance("2000", "AK", AccountType.EGENKAPITAL, Decimal("-30000.00")),
        LedgerAccountBalance("2050", "Annen EK", AccountType.EGENKAPITAL, Decimal("-400000.00")),
    ]
    draft = DraftInput(
        approval_date=date(2026, 5, 1),
        confirming_representative="  \x00\x07  ",
        notes={
            "usikkerhet_fortsatt_drift": True,
            "usikkerhet_fortsatt_drift_tekst": " \x08\x0b ",
            "regnskapsprinsipper": "God \x00regnskapsskikk.",
        },
    )
    holders = [
        ShareholderSummary(
            name="Eier",
            share_class="Ordinære",
            shares=6_000_000,
            ownership_percent=Decimal("100.00"),
        )
    ]
    comp = _comp_aars(
        co,
        mov_zero_lonn,
        cum,
        draft=draft,
        shareholders=holders,
        share_count=6_000_000,
        par_value=Decimal("0.005"),
    )
    # #182: sub-øre par value is preserved as 0,005 (not 0,00).
    assert "kr 0,005" in comp.notes.aksjekapital_tekst
    # #184: control-only representative & going-concern text caught as empty.
    codes = {f.code for f in comp.findings}
    assert "mangler_bekreftende_representant" in codes
    assert "mangler_fortsatt_drift_beskrivelse" in codes
    assert "\x00" not in comp.notes.regnskapsprinsipper

    # #183: Note 2 non-zero components netting to 0 still emit noteSumLoennAarets=0 & pass XSD.
    hoved = render_hovedskjema(co, comp)
    under = render_underskjema(comp)
    _assert_aars_xsds(hoved, under)
    assert "noteSumLoennAarets" in under and ">0<" in under


@pytest.mark.asyncio
async def test_aars_207_archive_document_preuploaded_storage_key(tmp_path: Path) -> None:
    """#207: archive_document accepts pre-uploaded storage_key with storage=None and dedupes."""
    async with _open_db(tmp_path) as db:
        _, co = await _seed_org_user_company(db, form="AS")
        filing = await aars_service.create_filing(
            db,
            company=co,
            year=2025,
            status="innsendt",
            auth_method="systembruker",
            altinn_instance_id="inst-207",
            hovedskjema_data_id=None,
            underskjema_data_id=None,
            altinn_portal_url=None,
            content_hash="abc123",
            aarsresultat=Decimal("0"),
            sum_eiendeler=Decimal("0"),
            sum_egenkapital=Decimal("0"),
            fastsettelsedato=None,
            bekreftende_representant=None,
            hovedskjema_xml="<melding/>",
            underskjema_xml="<melding/>",
            validation_issues=[],
            findings=[],
            created_by_user_id=None,
        )
        content = b"<melding/>"
        doc1 = await aars_service.archive_document(
            db,
            company=co,
            filing=filing,
            document_type="hovedskjema",
            filename="hoved.xml",
            content_type="application/xml",
            content=content,
            storage_key="companies/1/aars/preuploaded.xml",
        )
        doc2 = await aars_service.archive_document(
            db,
            None,
            company=co,
            filing=filing,
            document_type="hovedskjema",
            filename="hoved.xml",
            content_type="application/xml",
            content=content,
            storage_key="companies/1/aars/duplicate.xml",
        )
        assert doc1.id == doc2.id
        assert doc1.storage_key == "companies/1/aars/preuploaded.xml"


# --- AKSJONAER (#38, #39, #40, #123, #124, #185, #206) ----------------------


@pytest.mark.asyncio
async def test_aks_38_db_and_rf1086_xsd_digit_bounds(tmp_path: Path) -> None:
    """#38: Enforce DB bounds on writes/imports and blocking FEIL on RF-1086 XSD limits."""
    assert not exceeds_rf1086_int(999_999_999_999_999)
    assert exceeds_rf1086_int(1_000_000_000_000_000)
    assert not exceeds_rf1086_decimal_2(Decimal("9999999999999.99"))
    assert exceeds_rf1086_decimal_2(Decimal("10000000000000.01"))  # 16 total digits
    assert exceeds_rf1086_decimal_2(Decimal("1000000000000000.00"))  # 16 integer digits
    assert not exceeds_rf1086_decimal_6(Decimal("999999999.123456"))
    assert exceeds_rf1086_decimal_6(Decimal("100000000000.0"))  # 12 int digits > 11

    async with _open_db(tmp_path) as db:
        _, co = await _seed_org_user_company(db, form="AS")
        await db.commit()
        with pytest.raises(InvalidAksjonaerDataError, match="1 000 000 000 000"):
            await aks_service.create_share_class(
                db,
                company=co,
                code="01",
                name="For høy pålydende",
                opening_par_value=Decimal("1000000000000"),
            )
        with pytest.raises(InvalidAksjonaerDataError, match="tallgrense"):
            await aks_service.create_share_class(
                db,
                company=co,
                code="01",
                name="For mange aksjer",
                opening_shares=MAX_DB_BIGINT + 1,
            )

    co_mem = _aks_co()
    holder = _aks_holder(1)
    # 10**15 shares passes DB bigint (< 9.2e18) but violates RF-1086 totalDigits=15.
    sc_big = _aks_sc(
        opening_shares=1_000_000_000_000_000,
        opening_holdings=[SimpleNamespace(shareholder_id=1, shares=1_000_000_000_000_000)],
    )
    cy_big = aks_compute.compute_year(
        company=co_mem, year=2025, share_classes=[sc_big], shareholders=[holder]
    )
    assert any(
        f.code == "verdi_overstiger_xsd_grense" and f.severity == Severity.FEIL
        for f in cy_big.classes[0].findings
    )

    # Valid boundary (15 digits integer, 11 int digits par value) passes XSD.
    sc_ok = _aks_sc(
        opening_shares=1,
        opening_par_value=Decimal("99999999999"),
        opening_share_capital=Decimal("99999999999.00"),
        opening_paid_in_capital=Decimal("99999999999.00"),
        opening_holdings=[SimpleNamespace(shareholder_id=1, shares=1)],
    )
    cy_ok = aks_compute.compute_year(
        company=co_mem, year=2025, share_classes=[sc_ok], shareholders=[holder]
    )
    built = aks_xmlwriter.build_filing_xml(cy_ok.classes[0], co_mem)
    _assert_aks_xsds(built.hovedskjema_xml, built.underskjemaer)


@pytest.mark.asyncio
async def test_aks_39_sorted_opening_holdings_and_locking(tmp_path: Path) -> None:
    """#39: Shareholder mutations iterate opening_holdings in sorted share_class_id order."""
    async with _open_db(tmp_path) as db:
        _, co = await _seed_org_user_company(db, form="AS")
        sc_a = await aks_service.create_share_class(
            db, company=co, code="01", name="A-aksjer", opening_year=2025, opening_shares=100
        )
        sc_b = await aks_service.create_share_class(
            db, company=co, code="02", name="B-aksjer", opening_year=2025, opening_shares=100
        )
        await db.commit()

        # Pass unsorted dict keys (sc_b before sc_a) and verify sorted insert order.
        executed: list[tuple[str, Any]] = []

        def _capture(_conn: Any, _cursor: Any, stmt: str, params: Any, *_a: Any) -> None:
            if f"INSERT INTO {ShareOpeningHolding.__tablename__}" in stmt:
                executed.append((stmt, params))

        bind: Any = db.get_bind()
        sync_engine = bind.sync_engine if hasattr(bind, "sync_engine") else bind
        sa_event.listen(sync_engine, "before_cursor_execute", _capture)
        try:
            sh = await aks_service.create_shareholder(
                db,
                company=co,
                kind="person",
                name="Ada Lovelace",
                national_id=TENOR_FNR_1,
                opening_holdings={sc_b.id: 10, sc_a.id: 20},
            )
            await db.commit()
        finally:
            sa_event.remove(sync_engine, "before_cursor_execute", _capture)

        assert len(executed) == 2
        insert_pairs: list[tuple[int, int]] = []
        for stmt, p in executed:
            if isinstance(p, dict):
                insert_pairs.append((int(p["share_class_id"]), int(p["shares"])))
            else:
                cols = [c.strip() for c in stmt.split("(", 1)[1].split(")", 1)[0].split(",")]
                sc_idx = cols.index("share_class_id")
                sh_idx = cols.index("shares")
                insert_pairs.append((int(p[sc_idx]), int(p[sh_idx])))
        assert insert_pairs == [(sc_a.id, 20), (sc_b.id, 10)]
        rows = (
            (
                await db.execute(
                    select(ShareOpeningHolding)
                    .where(ShareOpeningHolding.shareholder_id == sh.id)
                    .order_by(ShareOpeningHolding.share_class_id)
                )
            )
            .scalars()
            .all()
        )
        assert [(r.share_class_id, r.shares) for r in rows] == [(sc_a.id, 20), (sc_b.id, 10)]

        await aks_service.update_share_class(db, company=co, share_class_id=sc_a.id, name="A2")
        await aks_service.update_shareholder(
            db,
            company=co,
            shareholder_id=sh.id,
            opening_holdings={sc_b.id: 5, sc_a.id: 15},
        )
        await db.commit()
        rows2 = (
            (
                await db.execute(
                    select(ShareOpeningHolding)
                    .where(ShareOpeningHolding.shareholder_id == sh.id)
                    .order_by(ShareOpeningHolding.share_class_id)
                )
            )
            .scalars()
            .all()
        )
        assert [(r.share_class_id, r.shares) for r in rows2] == [(sc_a.id, 15), (sc_b.id, 5)]


def test_aks_40_mid_year_negative_holding_blocked() -> None:
    """#40: Sale before purchase with non-negative 01.01 and 31.12 emits blocking FEIL."""
    co = _aks_co()
    holders = [_aks_holder(1), _aks_holder(2)]
    sc = _aks_sc(
        opening_holdings=[SimpleNamespace(shareholder_id=1, shares=100)],
        events=[
            _aks_ev(
                1,
                "overdragelse",
                event_date=date(2025, 2, 1),
                lines=[
                    _aks_line(2, role="avgiver", shares=30),
                    _aks_line(1, role="mottaker", shares=30),
                ],
            ),
            _aks_ev(
                2,
                "overdragelse",
                event_date=date(2025, 8, 1),
                lines=[
                    _aks_line(1, role="avgiver", shares=30),
                    _aks_line(2, role="mottaker", shares=30),
                ],
            ),
        ],
    )
    cy = aks_compute.compute_year(company=co, year=2025, share_classes=[sc], shareholders=holders)
    assert any(
        f.code == "negativ_beholdning_underveis" and f.severity == Severity.FEIL
        for f in cy.classes[0].findings
    )


def test_aks_123_replay_bounds_overkurs_and_tilbakebetaling() -> None:
    """#123: Block KAPITALNEDSETTELSE(overkurs) > premium and TILBAKEBETALING > paid_in."""
    co = _aks_co()
    holders = [_aks_holder(1)]
    sc_ovk = _aks_sc(
        opening_paid_in_premium=Decimal("5000.00"),
        events=[
            _aks_ev(
                1,
                "kapitalnedsettelse",
                subtype="overkurs",
                total_amount=Decimal("6000.00"),
                lines=[_aks_line(1, amount=Decimal("6000.00"))],
            )
        ],
    )
    cy1 = aks_compute.compute_year(
        company=co, year=2025, share_classes=[sc_ovk], shareholders=holders
    )
    assert any(
        f.code == "kapitalnedsettelse_overstiger_overkurs" and f.severity == Severity.FEIL
        for f in cy1.classes[0].findings
    )

    sc_tb = _aks_sc(
        opening_paid_in_capital=Decimal("10000.00"),
        events=[
            _aks_ev(
                2,
                "tilbakebetaling_kapital",
                total_amount=Decimal("12000.00"),
                lines=[_aks_line(1, amount=Decimal("12000.00"))],
            )
        ],
    )
    cy2 = aks_compute.compute_year(
        company=co, year=2025, share_classes=[sc_tb], shareholders=holders
    )
    assert any(
        f.code == "tilbakebetaling_overstiger_innbetalt_kapital" and f.severity == Severity.FEIL
        for f in cy2.classes[0].findings
    )


@pytest.mark.asyncio
async def test_aks_124_duplicate_rf1086_u_entries_rejected_or_aggregated(tmp_path: Path) -> None:
    """#124: Duplicate RF-1086-U entries rejected under strict=True, summed otherwise."""

    def _under(shares: int) -> bytes:
        return (
            f'<?xml version="1.0" encoding="UTF-8"?><Skjema blankettnummer="RF-1086-U">'
            f"<SelskapOgAksjeklasse-grp-3989>"
            f"<AksjeklasseKode-datadef-23539>01</AksjeklasseKode-datadef-23539>"
            f"<AksjonarFodselsnummer-datadef-1152>{TENOR_FNR_1}</AksjonarFodselsnummer-datadef-1152>"
            f"<AksjonarNavn-datadef-1153>Ada Lovelace</AksjonarNavn-datadef-1153>"
            f"<AksjerAntallFjoraret-datadef-29168>{shares}</AksjerAntallFjoraret-datadef-29168>"
            f"</SelskapOgAksjeklasse-grp-3989></Skjema>"
        ).encode()

    with pytest.raises(InvalidAksjonaerDataError, match="flere underskjemaer"):
        parse_prefill_documents(
            [("u1.xml", _under(40)), ("u2.xml", _under(60))],
            for_year=2025,
            expected_orgnr=None,
            strict=True,
        )

    parsed_lenient = parse_prefill_documents(
        [("u1.xml", _under(40)), ("u2.xml", _under(60))],
        for_year=2025,
        expected_orgnr=None,
        strict=False,
    )
    assert len(parsed_lenient.shareholders) == 1
    assert parsed_lenient.shareholders[0].opening_shares == 100

    async with _open_db(tmp_path) as db:
        _, co = await _seed_org_user_company(db, form="AS")
        await db.commit()
        dup = ParsedPrefill(
            share_classes=(
                PrefillShareClass(
                    "01",
                    "A",
                    None,
                    2025,
                    100,
                    Decimal("10"),
                    Decimal("1000"),
                    Decimal("1000"),
                    Decimal("0"),
                ),
            ),
            shareholders=(
                PrefillShareholder(
                    "01", "person", "Ada", TENOR_FNR_1, None, None, None, None, None, "NO", 35
                ),
                PrefillShareholder(
                    "01", "person", "Ada", TENOR_FNR_1, None, None, None, None, None, "NO", 65
                ),
            ),
        )
        cls_cnt, sh_cnt = await aks_service.import_prefill(db, company=co, parsed=dup)
        await db.commit()
        assert (cls_cnt, sh_cnt) == (1, 1)
        holding = (await db.execute(select(ShareOpeningHolding))).scalar_one()
        assert holding.shares == 100


def test_aks_185_and_206_withholding_conflict_and_subtype_strip() -> None:
    """#185: Conflicting withholding tax blocked; #206: whitespace-padded subtypes pass XSD."""
    co = _aks_co()
    foreign = _aks_holder(
        1,
        kind="utenlandsk",
        national_id=None,
        foreign_id="UTL123456789",
        country_code="SE",
    )
    sc_conflict = _aks_sc(
        events=[
            _aks_ev(
                1,
                "utbytte",
                subtype=" y ",
                event_date=date(2025, 3, 1),
                total_amount=Decimal("1000"),
                amount_per_share=Decimal("10"),
                lines=[
                    _aks_line(
                        1,
                        shares=100,
                        amount=Decimal("1000"),
                        withholding_tax=Decimal("150"),
                        withholding_tax_rate=Decimal("15"),
                        withholding_tax_country="SE",
                    )
                ],
            ),
            _aks_ev(
                2,
                "utbytte",
                subtype=" y ",
                event_date=date(2025, 9, 1),
                total_amount=Decimal("1000"),
                amount_per_share=Decimal("10"),
                lines=[
                    _aks_line(
                        1,
                        shares=100,
                        amount=Decimal("1000"),
                        withholding_tax=Decimal("250"),
                        withholding_tax_rate=Decimal("25"),
                        withholding_tax_country="DK",
                    )
                ],
            ),
        ]
    )
    cy_conf = aks_compute.compute_year(
        company=co, year=2025, share_classes=[sc_conflict], shareholders=[foreign]
    )
    assert any(
        f.code == "kildeskatt_ulike_satser" and f.severity == Severity.FEIL
        for f in cy_conf.classes[0].findings
    )
    with pytest.raises(InvalidAksjonaerDataError, match="ulike kildeskattesatser"):
        aks_xmlwriter.build_filing_xml(cy_conf.classes[0], co)

    # Consistent withholding tax (with whitespace-padded subtype " y ") + one dividend without.
    sc_ok = _aks_sc(
        events=[
            _aks_ev(
                1,
                "utbytte",
                subtype=" y ",
                event_date=date(2025, 3, 1),
                total_amount=Decimal("1000"),
                amount_per_share=Decimal("10"),
                lines=[
                    _aks_line(
                        1,
                        shares=100,
                        amount=Decimal("1000"),
                        withholding_tax=Decimal("150"),
                        withholding_tax_rate=Decimal("15"),
                        withholding_tax_country=" se ",
                    )
                ],
            ),
            _aks_ev(
                2,
                "utbytte",
                subtype=" y ",
                event_date=date(2025, 9, 1),
                total_amount=Decimal("1000"),
                amount_per_share=Decimal("10"),
                lines=[
                    _aks_line(
                        1,
                        shares=100,
                        amount=Decimal("1000"),
                        withholding_tax=Decimal("150"),
                        withholding_tax_rate=Decimal("15"),
                        withholding_tax_country="SE",
                    )
                ],
            ),
            _aks_ev(
                3,
                "kapitalnedsettelse",
                subtype=" utbetaling ",
                event_date=date(2025, 10, 1),
                total_amount=Decimal("5000"),
                amount_per_share=Decimal("50"),
                par_value_after=Decimal("250"),
                lines=[_aks_line(1, shares=100, amount=Decimal("5000"))],
            ),
        ]
    )
    cy_ok = aks_compute.compute_year(
        company=co, year=2025, share_classes=[sc_ok], shareholders=[foreign]
    )
    assert not any(f.severity == Severity.FEIL for f in cy_ok.classes[0].findings), cy_ok.classes[
        0
    ].findings
    built = aks_xmlwriter.build_filing_xml(cy_ok.classes[0], co)
    _assert_aks_xsds(built.hovedskjema_xml, built.underskjemaer)


# --- SKATTEMELDING (#45, #127, #128, #186) ----------------------------------


def test_skatt_45_posted_saldo_outdated_blocked_and_valid_xsd() -> None:
    """#45: Posted saldo violating basis/rate bounds emits blocking avskrivning_utdatert FEIL."""
    base = sample_grunnlag(2025)
    bad_saldo = SaldoYear(
        key="d",
        saldogruppe=Saldogruppe.D,
        label="Saldogruppe d",
        asset_id=None,
        rate_variant=None,
        accounts=(),
        opening=Decimal("100000"),
        additions=Decimal("0"),
        disposals=Decimal("80000"),
        grants=Decimal("0"),
        basis=Decimal("20000"),
        rate=Decimal("20"),
        max_depreciation=Decimal("4000"),
        min_income=Decimal("0"),
        depreciation=Decimal("25000"),  # exceeds basis (125% > 100% XSD maxInclusive!)
        income=Decimal("0"),
        to_gain_loss_account=Decimal("0"),
        closing=Decimal("0"),
        small_rest=False,
    )
    empty_gtk = GainLossYear(
        opening=Decimal("0"),
        gains=Decimal("0"),
        losses=Decimal("0"),
        basis=Decimal("0"),
        income=Decimal("0"),
        deduction=Decimal("0"),
        closing=Decimal("0"),
    )
    nsp_bad = build(
        replace(
            base,
            saldo=SaldoSpecification(
                company_id=1,
                year=2025,
                start_year=2025,
                rules_from_year=2025,
                rates_confirmed=True,
                posted=True,
                saldi=(bad_saldo,),
                gain_loss_account=empty_gtk,
            ),
        )
    )
    assert any(
        f.code == "avskrivning_utdatert" and f.severity == Severity.FEIL for f in nsp_bad.findings
    )

    good_saldo = replace(bad_saldo, depreciation=Decimal("4000"), closing=Decimal("16000"))
    nsp_good = build(
        replace(
            base,
            saldo=SaldoSpecification(
                company_id=1,
                year=2025,
                start_year=2025,
                rules_from_year=2025,
                rates_confirmed=True,
                posted=True,
                saldi=(good_saldo,),
                gain_loss_account=empty_gtk,
            ),
        )
    )
    assert not any(f.code == "avskrivning_utdatert" for f in nsp_good.findings)
    _assert_skatt_xsd(
        "naeringsspesifikasjon_v6_ekstern.xsd",
        xmlwriter.write(
            schema.naeringsspesifikasjon(2025),
            nsp_document(nsp_good, partsreferanse=int(VALID_ORGNR)),
        ),
    )


@pytest.mark.parametrize(
    ("year", "xsd_name", "ns"),
    [
        (
            2025,
            "skattemeldingUpersonlig_v5_ekstern.xsd",
            "urn:no:skatteetaten:fastsetting:formueinntekt:skattemelding:upersonlig:ekstern:v5",
        ),
        (
            2026,
            "skattemeldingUpersonlig_v6_ekstern.xsd",
            "urn:no:skatteetaten:fastsetting:formueinntekt:skattemelding:upersonlig:ekstern:v6",
        ),
    ],
)
def test_skatt_127_upersonlig_inserts_nested_loss_carryforward(
    year: int, xsd_name: str, ns: str
) -> None:
    """#127: Insert loss carryforward inside existing <inntektOgUnderskudd> in XSD order."""
    nsp = build(replace(sample_grunnlag(year), year=year))
    answers = upersonlig.Answers(benefits_with_shareholders=False, wound_up=False)

    # Case A: <inntektOgUnderskudd> exists without <underskuddTilFremfoering>.
    utkast_a = (
        f'<?xml version="1.0" encoding="UTF-8"?><skattemelding xmlns="{ns}">'
        f"<partsnummer>915933149</partsnummer><inntektsaar>{year}</inntektsaar>"
        "<inntektOgUnderskudd><samletUnderskudd><beloep><beloepSomHeltall>1000"
        "</beloepSomHeltall></beloep></samletUnderskudd></inntektOgUnderskudd></skattemelding>"
    ).encode()
    out_a, findings_a = upersonlig.complete(
        FetchedMelding(id="m-a", type="skattemeldingUpersonligUtkast", content=utkast_a),
        nsp,
        answers,
        schema_year=year,
        fremfoert_underskudd=Decimal("55000.00"),
    )
    _assert_skatt_xsd(xsd_name, out_a)
    assert b"<underskuddTilFremfoering>" in out_a
    assert b"<fremfoertUnderskuddFraTidligereAar>" in out_a
    assert b"55000" in out_a
    assert not any(f.code == "inntektOgUnderskudd_fra_skatteetaten" for f in findings_a)

    # Case B: <underskuddTilFremfoering> exists without <fremfoertUnderskuddFraTidligereAar>.
    utkast_b = (
        f'<?xml version="1.0" encoding="UTF-8"?><skattemelding xmlns="{ns}">'
        f"<partsnummer>915933149</partsnummer><inntektsaar>{year}</inntektsaar>"
        "<inntektOgUnderskudd><underskuddTilFremfoering>"
        "<aaretsAnvendelseAvFremfoertUnderskuddFraTidligereAar><beloep>"
        "<beloepSomHeltall>0</beloepSomHeltall></beloep>"
        "</aaretsAnvendelseAvFremfoertUnderskuddFraTidligereAar>"
        "</underskuddTilFremfoering></inntektOgUnderskudd></skattemelding>"
    ).encode()
    out_b, findings_b = upersonlig.complete(
        FetchedMelding(id="m-b", type="skattemeldingUpersonligUtkast", content=utkast_b),
        nsp,
        answers,
        schema_year=year,
        fremfoert_underskudd=Decimal("77000.00"),
    )
    _assert_skatt_xsd(xsd_name, out_b)
    assert b"<fremfoertUnderskuddFraTidligereAar>" in out_b
    assert b"77000" in out_b
    assert not any(f.code == "inntektOgUnderskudd_fra_skatteetaten" for f in findings_b)


@pytest.mark.asyncio
async def test_skatt_128_temp_diff_allows_petroleum_and_farm_dedupe(tmp_path: Path) -> None:
    """#128: Enforce petroleum_only/allows() and deduplicate jordbruk/tømmerkonto diffs."""
    sample_enk = sample_grunnlag(2025)
    base_enk = replace(
        sample_enk,
        organisation_form="ENK",
        accounts=(
            *sample_enk.accounts,
            AccountFigures(
                "1920",
                "Bank",
                "balanseverdiForOmloepsmiddel",
                "1920",
                Decimal("0"),
                Decimal("25000000"),
            ),
        ),
        jordbrukskonto=JordbrukskontoSpec(
            driftsenhet="Gård 1",
            kommunenummer="0301",
            opening=Decimal("10000"),
            transferred=Decimal("20000"),
            rate_percent=Decimal("85"),
            basis=Decimal("30000"),
            income=Decimal("25500"),
            deduction=Decimal("0"),
            closing=Decimal("4500"),
        ),
        toemmerkonto=ToemmerkontoSpec(
            driftsenhet="Skog 1",
            opening=Decimal("50000"),
            transferred=Decimal("0"),
            rate_percent=Decimal("20"),
            basis=Decimal("50000"),
            income=Decimal("10000"),
            deduction=Decimal("0"),
            closing=Decimal("40000"),
        ),
        temporary_differences=(
            TemporaryDifferenceInput("fjerningseiendel", Decimal("100"), Decimal("0")),
            TemporaryDifferenceInput("positivSaldoJordbrukskonto", Decimal("4500"), Decimal("0")),
            TemporaryDifferenceInput("positivSaldoToemmerkonto", Decimal("40000"), Decimal("0")),
        ),
    )
    nsp_enk = build(base_enk)
    assert any(
        f.code == "midlertidig_forskjell_ikke_tillatt" and f.severity == Severity.FEIL
        for f in nsp_enk.findings
    )
    dedupes = [
        f for f in nsp_enk.findings if f.code == "midlertidig_forskjell_dekket_av_landbrukskonto"
    ]
    assert len(dedupes) == 2

    async with _open_db(tmp_path) as db:
        user, co_as = await _seed_org_user_company(db, form="AS")
        await _seed_year(db, co_as, 2025, closed=True)
        await db.commit()
        with pytest.raises(InvalidSkattemeldingImportError, match="petroleumsvirksomhet"):
            await grunnlag_store.upsert_grunnlag(
                db,
                company=co_as,
                year=2025,
                user_id=user.id,
                midlertidige_forskjeller=(
                    TemporaryDifferenceInput("fjerningseiendel", Decimal("100"), Decimal("0")),
                ),
            )
        with pytest.raises(InvalidSkattemeldingImportError, match="selskapsformen"):
            await grunnlag_store.upsert_grunnlag(
                db,
                company=co_as,
                year=2025,
                user_id=user.id,
                midlertidige_forskjeller=(
                    TemporaryDifferenceInput(
                        "positivSaldoJordbrukskonto", Decimal("1000"), Decimal("0")
                    ),
                ),
            )
        _, notes, _ = await grunnlag_store.apply_prior_year_import(
            db,
            company=co_as,
            year=2025,
            user_id=user.id,
            imported=ImportedSkattemeldingPrior(
                source="xml_upload",
                source_year=2024,
                midlertidige_forskjeller=(
                    ImportedTempDiff("fjerningseiendel", None, None, Decimal("100"), Decimal("0")),
                    ImportedTempDiff(
                        "positivSaldoJordbrukskonto", None, None, Decimal("1000"), Decimal("0")
                    ),
                ),
            ),
        )
        assert any("hoppet over" in n for n in notes)


def test_skatt_186_input_only_farm_closing_and_mainland_loss_isolation() -> None:
    """#186: Compute closing farm balances on input-only XML; ignore Svalbard/sokkel losses."""
    nsp_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<naeringsspesifikasjon>
  <inntektsaar>2025</inntektsaar>
  <jordbruk>
    <jordbrukskonto>
      <inngaaendeVerdiPaaJordbrukskonto>100000</inngaaendeVerdiPaaJordbrukskonto>
      <andelAvDriftsresultatSomOverfoeresTilJordbrukskonto>0</andelAvDriftsresultatSomOverfoeresTilJordbrukskonto>
    </jordbrukskonto>
  </jordbruk>
  <skogbruk>
    <skogOgToemmerkonto>
      <inngaaendeVerdiPaaToemmerkonto>20000</inngaaendeVerdiPaaToemmerkonto>
    </skogOgToemmerkonto>
  </skogbruk>
</naeringsspesifikasjon>"""
    skatt_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<skattemeldingUpersonlig>
  <inntektsaar>2025</inntektsaar>
  <inntektOgUnderskudd>
    <underskuddTilFremfoering>
      <fremfoerbartUnderskuddIInntekt>42000</fremfoerbartUnderskuddIInntekt>
    </underskuddTilFremfoering>
    <underskuddTilFremfoeringForVirksomhetPaaLandOmfattetAvPetroleumsskatteloven>
      <fremfoerbartUnderskuddIInntekt>999999</fremfoerbartUnderskuddIInntekt>
    </underskuddTilFremfoeringForVirksomhetPaaLandOmfattetAvPetroleumsskatteloven>
  </inntektOgUnderskudd>
  <inntektOgUnderskuddSvalbard>
    <underskuddTilFremfoering>
      <fremfoerbartUnderskuddIInntekt>888888</fremfoerbartUnderskuddIInntekt>
    </underskuddTilFremfoering>
  </inntektOgUnderskuddSvalbard>
  <inntektOgUnderskuddForVirksomhetPaaSokkel>
    <underskuddTilFremfoeringFraVirksomhetPaaSokkel>
      <fremfoerbartUnderskuddIInntekt>777777</fremfoerbartUnderskuddIInntekt>
    </underskuddTilFremfoeringFraVirksomhetPaaSokkel>
  </inntektOgUnderskuddForVirksomhetPaaSokkel>
</skattemeldingUpersonlig>"""
    imported = prior_import.parse_prior_year_documents(
        [("nsp.xml", nsp_xml), ("skatt.xml", skatt_xml)], for_year=2026
    )
    # 2025 jordbrukskonto default rate is 85% -> 100 000 - 85 000 = 15 000.
    assert imported.jordbrukskonto_inngaaende == Decimal("15000.00")
    # tømmerkonto basis 20 000 < 30 000 threshold -> 100% taken to income -> closing 0.
    assert imported.toemmerkonto_inngaaende == Decimal("0.00")
    # Only mainland loss (42 000) is kept; Svalbard/sokkel/petroleum-land are ignored.
    assert imported.fremfoert_underskudd == Decimal("42000.00")
