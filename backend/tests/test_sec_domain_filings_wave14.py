"""Wave 14 behavioral and vendored-XSD regression tests for domain-filings.

Covers all 19 assigned findings across ``skattemelding``, ``aarsregnskap``,
and ``aksjonaer``:
- skattemelding: #5, #44, #45, #46, #47, #48, #54, #68, #137
- aarsregnskap:  #36, #37, #38, #39, #54, #134, #135, #136
- aksjonaer:     #40, #41, #42, #43
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from lxml import etree
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.aarsregnskap._loaders import _load_fixed_asset_summary, _load_shareholder_summary
from myntos.aarsregnskap.compute import (
    DraftInput,
    FixedAssetNoteSummary,
    LedgerAccountBalance,
    ShareholderSummary,
    compute_aarsregnskap,
)
from myntos.aarsregnskap.pdf import (
    render_aarsregnskap_pdf,
    render_generalforsamling_pdf,
    render_styreprotokoll_pdf,
)
from myntos.aarsregnskap.prior_import import parse_brreg_regnskap_json, parse_prior_year_uploads
from myntos.aarsregnskap.xmlwriter import render_hovedskjema, render_underskjema
from myntos.aksjonaer import compute as aks_compute
from myntos.aksjonaer import service as aks_service
from myntos.aksjonaer import xmlwriter as aks_xmlwriter
from myntos.aksjonaer.errors import DuplicateShareClassError, InvalidAksjonaerDataError
from myntos.aksjonaer.models import ShareOpeningHolding
from myntos.aksjonaer.service import EventLineInput
from myntos.aksjonaer.xmlwriter.prefill import parse_prefill_documents
from myntos.auth.digdir_check import sample_grunnlag
from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg import saldo as anlegg_saldo
from myntos.domain.anlegg.models import FixedAsset, FixedAssetDepreciation, FixedAssetOpening
from myntos.domain.anlegg.rules import Saldogruppe
from myntos.domain.anlegg.saldo import GainLossYear, SaldoSpecification
from myntos.domain.arsoppgjor import skattekort
from myntos.domain.arsoppgjor.findings import Severity
from myntos.domain.identity.models import Organization, User
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.verdipapirer.service import FormueEntry
from myntos.skattemelding import (
    codes,
    envelope,
    grunnlag_store,
    personlig,
    prior_import,
    scheduled,
    schema,
    service,
    upersonlig,
    xmlwriter,
)
from myntos.skattemelding.models import (
    SkattemeldingFiling,
    SkattemeldingStatus,
    SkattemeldingValidationJob,
)
from myntos.skattemelding.naeringsspesifikasjon import (
    AccountFigures,
    Regnskapsplikt,
    TemporaryDifferenceInput,
    build,
)

# --- Vendored XSD validators & tiny XML helpers -----------------------------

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


def _assert_skatt_xsd(filename: str, xml_bytes: bytes) -> None:
    _load_xsd(_SKATT_XSD_DIR / filename).assertValid(etree.fromstring(xml_bytes, _XML_PARSER))


def _assert_aars_xsds(hoved_xml: str, under_xml: str) -> None:
    h_doc = etree.fromstring(hoved_xml.encode("utf-8"), _XML_PARSER)
    u_doc = etree.fromstring(under_xml.encode("utf-8"), _XML_PARSER)
    _AARS_HOVED_LIVE.assertValid(h_doc)
    _AARS_HOVED_2027.assertValid(h_doc)
    _AARS_UNDER_LIVE.assertValid(u_doc)
    _AARS_UNDER_2027.assertValid(u_doc)


def _assert_aks_xsds(hoved_xml: str, unders: tuple[tuple[int, str, str], ...]) -> None:
    _AKS_HOVED_XSD.assertValid(etree.fromstring(hoved_xml.encode("utf-8"), _XML_PARSER))
    for _, _, u_xml in unders:
        _AKS_UNDER_XSD.assertValid(etree.fromstring(u_xml.encode("utf-8"), _XML_PARSER))


def _xml_text(xml_str: str, tag_local: str) -> str | None:
    root = ET.fromstring(xml_str)  # noqa: S314
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] == tag_local:
            return elem.text
    return None


async def _make_session_factory(
    tmp_path: Path,
) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'wave14.db'}")
    install_sqlite_savepoint_support(engine)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _seed_org_user_company(
    db: AsyncSession, *, form: str = "AS", orgnr: str = VALID_ORGNR, name: str = "Nordmann Test AS"
) -> tuple[User, Company]:
    user = User(email=f"user-{orgnr}@example.no", password_hash="x", full_name="Test Eier")
    org = Organization(name=name, slug=f"org-{orgnr}")
    db.add_all([user, org])
    await db.flush()
    company = Company(
        organization_id=org.id, name=name, orgnr=orgnr, organisation_form=form, email="a@b.no"
    )
    db.add(company)
    await db.flush()
    return user, company


# ============================================================================
# SKATTEMELDING (#5, #44, #45, #46, #47, #48, #54, #68, #137)
# ============================================================================


@pytest.mark.parametrize("year", [2025, 2026])
def test_finding_5_strip_derived_preserves_mixed_complex_types_and_validates_xsd(
    year: int,
) -> None:
    """#5 CRITICAL: _strip_derived keeps mixed parent elements + required derived children."""
    s = schema.skattemelding_personlig(year)
    ns = s.namespace

    draft_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?><skattemelding xmlns="{ns}">'
        f"<partsreferanse>3001570199</partsreferanse><inntektsaar>{year}</inntektsaar>"
        "<arbeidTrygdOgPensjon><pensjonsinntekt><id>pen-1</id>"
        "<beloepPrSkattleggingsperiode><beloep><beloepSomHeltall>250000</beloepSomHeltall>"
        "</beloep></beloepPrSkattleggingsperiode>"
        "<pensjonstype><pensjonstype>alderspensjonFraFolketrygden</pensjonstype></pensjonstype>"
        "</pensjonsinntekt></arbeidTrygdOgPensjon>"
        "<familieOgHelse><passOgStellAvBarn><foreldrefradrag><antallBarn>1</antallBarn>"
        "<andelAvForeldrefradrag>"
        "<opprinneligProsentandel><prosent>100</prosent></opprinneligProsentandel>"
        "<beloepsandel><fradragsberettigetBeloep><beloep><beloepSomHeltall>25000"
        "</beloepSomHeltall></beloep></fradragsberettigetBeloep></beloepsandel>"
        "</andelAvForeldrefradrag></foreldrefradrag></passOgStellAvBarn>"
        "<saerfradragForStoreSykdomskostnader>"
        "<rettTilAaKreveSaerfradrag><boolsk>true</boolsk></rettTilAaKreveSaerfradrag>"
        "<sumSykdomskostnad><beloep><beloepSomHeltall>18000</beloepSomHeltall></beloep>"
        "</sumSykdomskostnad>"
        "<grunnlagForSaerfradragForStoreSykdomskostnader><beloep><beloepSomHeltall>12000"
        "</beloepSomHeltall></beloep></grunnlagForSaerfradragForStoreSykdomskostnader>"
        "<saerfradrag><fradragsberettigetBeloep><beloep><beloepSomHeltall>12000"
        "</beloepSomHeltall></beloep></fradragsberettigetBeloep>"
        "<fradragsvurderingstype><fradragsvurderingstype>loennsomhetsvurdert"
        "</fradragsvurderingstype></fradragsvurderingstype></saerfradrag>"
        "</saerfradragForStoreSykdomskostnader></familieOgHelse>"
        "<gaveOgArv><fradragForGaverTilFrivilligeOrganisasjoner><id>gave-1</id>"
        "<beloep><fradragsberettigetBeloep><beloep><beloepSomHeltall>5000</beloepSomHeltall>"
        "</beloep></fradragsberettigetBeloep></beloep>"
        "</fradragForGaverTilFrivilligeOrganisasjoner></gaveOgArv></skattemelding>"
    ).encode()

    fetched = envelope.FetchedMelding(
        id=f"SKI:755:{year}",
        type="skattemeldingPersonligUtkast",
        content=draft_xml,
    )
    gr = replace(sample_grunnlag(year), organisation_form="ENK")
    nsp = build(gr)
    built_xml, _ = personlig.complete(fetched, nsp)
    parsed = ET.fromstring(built_xml)  # noqa: S314

    tags = {elem.tag.rsplit("}", 1)[-1] for elem in parsed.iter()}
    assert {
        "pensjonsinntekt",
        "beloepPrSkattleggingsperiode",
        "fradragForGaverTilFrivilligeOrganisasjoner",
        "saerfradragForStoreSykdomskostnader",
        "grunnlagForSaerfradragForStoreSykdomskostnader",
        "saerfradrag",
    } <= tags
    # Optional derived siblings/children AND pure-derived-required parents MUST be dropped.
    assert {
        "sumSykdomskostnad",
        "fradragsvurderingstype",
        "andelAvForeldrefradrag",
        "antallBarn",
    }.isdisjoint(tags)

    xsd_name = f"skattemelding_v{13 if year == 2025 else 14}_ekstern.xsd"
    _assert_skatt_xsd(xsd_name, built_xml)

    # Programmatically verify ALL mixed complexTypes (19+) preserve non-derived + required derived
    # children while stripping optional derived siblings.
    mixed_count = 0
    for type_name, children in s.types.items():
        req_derived = [c for c in children if c.derived and c.min_occurs >= 1]
        non_derived = [c for c in children if not c.derived]
        opt_derived = [c for c in children if c.derived and c.min_occurs == 0]
        if not (req_derived and non_derived):
            continue
        mixed_count += 1
        el = ET.Element(f"{{{ns}}}container")
        ET.SubElement(el, f"{{{ns}}}{non_derived[0].name}").text = "1"
        ET.SubElement(el, f"{{{ns}}}{req_derived[0].name}").text = "2"
        if opt_derived:
            ET.SubElement(el, f"{{{ns}}}{opt_derived[0].name}").text = "3"
        assert xmlwriter._strip_derived(s, el, type_name) is False
        remaining = {c.tag.rsplit("}", 1)[-1] for c in el}
        assert non_derived[0].name in remaining
        assert req_derived[0].name in remaining
        if opt_derived:
            assert opt_derived[0].name not in remaining
    assert mixed_count >= 19


def _gtk_spec(*, opening: Decimal, income: Decimal, posted: bool = False) -> SaldoSpecification:
    gtk = GainLossYear(
        opening, Decimal("0"), Decimal("0"), opening, income, Decimal("0"), opening - income
    )
    return SaldoSpecification(1, 2025, 2024, 2025, True, posted, (), gtk)


def test_finding_44_saldi_emits_gtk_when_saldi_empty_without_false_finding() -> None:
    """#44: Standalone GTK is serialized even when spec.saldi is empty."""
    spec = _gtk_spec(opening=Decimal("50000"), income=Decimal("10000"), posted=False)
    nsp = build(replace(sample_grunnlag(2025), saldo=spec))
    assert "avskrivning_ikke_fort" not in {f.code for f in nsp.findings}

    nsp_xml = service.naeringsspesifikasjon_xml(nsp, partsnummer=3001570199)
    tags = {el.tag.rsplit("}", 1)[-1] for el in ET.fromstring(nsp_xml).iter()}  # noqa: S314
    assert "gevinstOgTapskonto" in tags
    assert "inngaaendeVerdi" in tags
    _assert_skatt_xsd("naeringsspesifikasjon_v6_ekstern.xsd", nsp_xml)


def test_finding_45_enk_ingen_includes_gtk_net_in_result_and_taxable_result() -> None:
    """#45: ENK Regnskapsplikt.INGEN includes GTK income - deduction net of omitted 3890/7890."""
    spec = _gtk_spec(opening=Decimal("100000"), income=Decimal("20000"), posted=True)
    base_gr = replace(sample_grunnlag(2025), organisation_form="ENK")
    nsp_base = build(base_gr)
    assert nsp_base.regnskapsplikt is Regnskapsplikt.INGEN
    nsp_gtk = build(replace(base_gr, saldo=spec))
    assert nsp_gtk.result - nsp_base.result == Decimal("20000")
    assert nsp_gtk.taxable_result - nsp_base.taxable_result == Decimal("20000")

    acc_3890 = AccountFigures(
        "3890", "Inntektsføring GTK", None, "3890", Decimal("0"), Decimal("-20000")
    )
    nsp_booked = build(replace(base_gr, saldo=spec, accounts=(*base_gr.accounts, acc_3890)))
    assert nsp_booked.result == nsp_gtk.result
    assert nsp_booked.taxable_result == nsp_gtk.taxable_result


def test_finding_46_prior_import_gtk_tags_disposed_ei_and_loss_precedence() -> None:
    """#46: GTK prefers sumGevinst/sumTap, disposed e-i zeroes closing, loss precedence holds."""
    # Input-only request XML (derived utgaaendeVerdi omitted) exercises the fallback calculation.
    nsp_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<naeringsspesifikasjon>
  <spesifikasjonAvAnleggsmiddel>
    <saldoavskrevetAnleggsmiddel>
      <saldogruppe>e</saldogruppe>
      <anleggsmiddelnavn>Skip</anleggsmiddelnavn>
      <inngaaendeVerdi>500000</inngaaendeVerdi>
      <gevinstOverfoertTilGevinstOgTapskonto>120000</gevinstOverfoertTilGevinstOgTapskonto>
    </saldoavskrevetAnleggsmiddel>
    <gevinstOgTapskonto>
      <inngaaendeVerdi>20000</inngaaendeVerdi>
      <gevinstOverfoertTilGevinstOgTapskonto>10000</gevinstOverfoertTilGevinstOgTapskonto>
      <sumGevinstVedRealisasjonOgUttak>60000</sumGevinstVedRealisasjonOgUttak>
      <sumTapVedRealisasjonOgUttak>5000</sumTapVedRealisasjonOgUttak>
      <satsForInntektsfoeringOgInntektsfradrag>20</satsForInntektsfoeringOgInntektsfradrag>
    </gevinstOgTapskonto>
  </spesifikasjonAvAnleggsmiddel>
</naeringsspesifikasjon>"""
    tag_prior = "fremfoertUnderskuddFraTidligereAar"
    tag_close = "fremfoerbartUnderskuddIInntekt"
    doc1 = f"<skattemelding><{tag_prior}>10000</{tag_prior}></skattemelding>".encode()
    doc2 = f"<skattemelding><{tag_close}>25000</{tag_close}></skattemelding>".encode()
    doc3 = b"<skattemelding><samletUnderskudd>15000</samletUnderskudd></skattemelding>"

    imported = prior_import.parse_prior_year_documents(
        [("nsp.xml", nsp_xml), ("d1.xml", doc1), ("d2.xml", doc2), ("d3.xml", doc3)],
        for_year=2025,
    )
    e_saldi = [s for s in imported.saldi if s.saldogruppe == "e"]
    assert e_saldi == []  # Disposed e-i asset zeroed and not carried forward as 500 000.
    # Basis = 20 000 + 60 000 (sumGevinst, NOT 10 000) - 5 000 = 75 000 -> 80% = 60 000.
    assert imported.gevinst_og_tapskonto == Decimal("60000.00")
    assert imported.fremfoert_underskudd == Decimal("25000.00")

    imported2 = prior_import.parse_prior_year_documents(
        [("d1.xml", doc1), ("d3.xml", doc3)],
        for_year=2025,
    )
    assert imported2.fremfoert_underskudd == Decimal("15000.00")


def test_finding_47_wealth_exempt_assets_nondeductible_debt_shares_and_negative_liabilities() -> (
    None
):
    """#47: Exempt 1070/1080, non-deductible 2120/2800, 1312/1331 shares, negative liabilities."""
    z = Decimal("0")
    anl = "balanseverdiForAnleggsmiddel"
    extra = (
        AccountFigures("1070", "Utsatt skattefordel", anl, "1070", z, Decimal("40000")),
        AccountFigures("1080", "Goodwill", anl, "1080", z, Decimal("50000")),
        AccountFigures("1312", "Datterselskap", anl, "1312", z, Decimal("100000")),
        AccountFigures("1331", "Tilknyttet", anl, "1331", z, Decimal("60000")),
        AccountFigures("2120", "Utsatt skatt", "langsiktigGjeld", "2120", z, Decimal("-35000")),
        AccountFigures("2800", "Avsatt utbytte", "kortsiktigGjeld", "2800", z, Decimal("-70000")),
        AccountFigures("2740", "Oppgjørskonto mva", "kortsiktigGjeld", "2740", z, Decimal("12000")),
    )
    base_gr = sample_grunnlag(2025)
    f_as, findings_as = upersonlig.formue(
        build(replace(base_gr, accounts=(*base_gr.accounts, *extra)))
    )
    codes = {f.code for f in findings_as}
    assert "formue_unntatte_eiendeler_utelatt" in codes
    assert "formue_ikke_fradragsberettiget_gjeld_utelatt" in codes
    assert "formue_aksjer_utelatt" in codes

    base_as, _ = upersonlig.formue(build(base_gr))
    assert f_as.debt == base_as.debt
    assert f_as.without_discount == base_as.without_discount + 12000

    big_bank = AccountFigures(
        "1920", "Bank", "balanseverdiForOmloepsmiddel", "1920", z, Decimal("25000000")
    )
    enk_base = replace(base_gr, organisation_form="ENK", accounts=(*base_gr.accounts, big_bank))
    enk_neg = replace(
        enk_base,
        accounts=(
            *enk_base.accounts,
            AccountFigures(
                "2740", "Oppgjørskonto mva", "kortsiktigGjeld", "2740", z, Decimal("9000")
            ),
        ),
    )
    f_enk_base, _ = personlig.formue(build(enk_base))
    f_enk_neg, _ = personlig.formue(build(enk_neg))
    assert f_enk_neg.debt == f_enk_base.debt
    assert f_enk_neg.without_discount == f_enk_base.without_discount + 9000


@pytest.mark.asyncio
async def test_finding_48_and_68_scheduled_benefits_guard_and_poll_job_locking(
    tmp_path: Path,
) -> None:
    """#48 + #68: Never fabricate ytelser=False; poll_existing_job guards races & updated_at."""
    engine, sessions = await _make_session_factory(tmp_path)
    try:
        async with sessions() as db:
            user, company = await _seed_org_user_company(db, form="AS")
            base_j: dict[str, Any] = {
                "company_id": company.id,
                "year": 2025,
                "partsnummer": 3001570199,
                "request_xml": "<x/>",
                "has_auditor": False,
                "aarsresultat": Decimal("0"),
                "skattemessig_resultat": Decimal("0"),
                "findings": [],
            }
            base_f = base_j | {
                "status": SkattemeldingStatus.AVVIST.value,
                "beregnet_skatt": None,
                "validation_status": "validertMedFeil",
                "validation_xml": "<x/>",
            }
            auto_filing = SkattemeldingFiling(
                **base_f,
                melding_id="SKI:AUTO",
                content_hash="a" * 64,
                answers={"ytelser_til_aksjonaerer": False, "ytelser_besvart": False},
                created_by_user_id=None,
            )
            human_filing = SkattemeldingFiling(
                **base_f,
                melding_id="SKI:HUMAN",
                content_hash="d" * 64,
                answers={"ytelser_til_aksjonaerer": True},
                created_by_user_id=user.id,
            )
            db.add_all([auto_filing, human_filing])
            await db.flush()
            assert scheduled._stored_benefits_answer([auto_filing]) is None
            assert scheduled._stored_benefits_answer([auto_filing, human_filing]) is True

            running_job = SkattemeldingValidationJob(
                **base_j,
                job_id="job-run",
                status="running",
                melding_id="SKI:H",
                content_hash="b" * 64,
                answers={"ytelser_til_aksjonaerer": True},
                created_by_user_id=user.id,
                updated_at=utc_now().replace(year=2020),
            )
            done_job = SkattemeldingValidationJob(
                **base_j,
                job_id="job-done",
                status="completed",
                melding_id="SKI:D",
                content_hash="c" * 64,
                answers={"ytelser_til_aksjonaerer": False},
                created_by_user_id=None,
            )
            db.add_all([running_job, done_job])
            await db.commit()

            def _work(job_id: str) -> scheduled._PreparedWork:
                return scheduled._PreparedWork(
                    company_id=company.id,
                    orgnr=company.orgnr or VALID_ORGNR,
                    external_ref="ext-1",
                    prepared=cast(Any, SimpleNamespace()),
                    answers=upersonlig.Answers(benefits_with_shareholders=False),
                    valuations=(),
                    existing_hashes=frozenset(),
                    open_job_id=job_id,
                )

            mock_client = AsyncMock()
            mock_client.validate_async_status.return_value = SimpleNamespace(
                status="completed", result=SimpleNamespace(content=b"<ok/>"), error=None
            )
            out_done = await scheduled._poll_existing_job(
                sessions, mock_client, _work("job-done"), year=2025
            )
            assert out_done.status == "skipped_unchanged"

            fail_client = AsyncMock()
            fail_client.validate_async_status.return_value = SimpleNamespace(
                status="failed", result=None, error="upstream 500"
            )
            out_fail = await scheduled._poll_existing_job(
                sessions, fail_client, _work("job-run"), year=2025
            )
            assert out_fail.status == "failed"

        async with sessions() as db:
            refreshed = await db.get(SkattemeldingValidationJob, running_job.id)
            assert refreshed is not None
            assert refreshed.status == "failed"
            assert refreshed.updated_at is not None and refreshed.updated_at.year >= 2025
    finally:
        await engine.dispose()


def test_finding_54_thread_safe_xml_serialization_across_skattemelding_and_aarsregnskap() -> None:
    """#54: Concurrent XML writes never leak ns0 prefixes via global ET.register_namespace."""
    nsp = build(sample_grunnlag(2025))
    comp = _basic_aars_company("Samtidig AS")
    aars_computed = _make_aars(company=comp)

    def worker(idx: int) -> tuple[str, str]:
        if idx % 2 == 0:
            return "skatt", service.naeringsspesifikasjon_xml(nsp, partsnummer=3001570199).decode()
        return "aars", render_hovedskjema(comp, aars_computed)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(worker, range(40)))

    for kind, text in results:
        assert "ns0:" not in text, f"{kind} leaked ns0 prefix under concurrency"
        assert "xmlns=" in text


def _farm_card_state(*, driftsenhet: str, ektefelle_pct: Decimal) -> skattekort.FarmTaxCardState:
    z = Decimal("0")
    return skattekort.FarmTaxCardState(
        year=2025,
        allowed=True,
        refusal=None,
        saved=True,
        driftsenhet=driftsenhet,
        kommunenummer="0301",
        regnskapsresultat=Decimal("200000"),
        jordbrukskonto=skattekort.compute_jordbrukskonto(
            year=2025, aktiv=False, inngaaende_saldo=z, overfoert_fra_drift=z, valgt_sats=None
        ),
        toemmerkonto=skattekort.compute_toemmerkonto(
            aktiv=False, inngaaende_saldo=z, overfoert_fra_skogbruk=z, valgt_sats=None
        ),
        jordbruksfradrag=skattekort.compute_jordbruksfradrag(
            year=2025,
            vilkaar_oppfylt=True,
            grunnlag_fra_regnskap=Decimal("200000"),
            grunnlag_overstyrt=None,
            ektefelle_andel_prosent=ektefelle_pct,
        ),
        updated_at=None,
    )


@pytest.mark.asyncio
async def test_finding_137_enk_formue_alignment_farm_hash_and_prior_import_preservation(
    tmp_path: Path,
) -> None:
    """#137: ENK formue aligns with document_details; farm card in hash; openings/temp kept."""
    val = FormueEntry(
        asset_kind="eiendom",
        label="Lagerbygg",
        book_value=Decimal("800000"),
        formue_value=Decimal("1000000"),
        kommune_nr="0301",
    )
    gr_ingen = replace(sample_grunnlag(2025), organisation_form="ENK")
    nsp_ingen = build(gr_ingen)
    f_ingen_base, _ = personlig.formue(nsp_ingen, andel_innehaver=Decimal("100"))
    f_ingen, findings_ingen = personlig.formue(
        nsp_ingen, valuations=[val], andel_innehaver=Decimal("100")
    )
    # Standard 100%-owned ENK with ingenRegnskapsplikt omits samletGjeldOgFormuesobjekter.
    assert f_ingen == f_ingen_base
    assert any(f.code == "formue_enk_verdier_ikke_sendt" for f in findings_ingen)
    assert personlig.sends_municipality_formue(nsp_ingen) is False

    # Split ownership (< 100%) on ingenRegnskapsplikt OR fullRegnskapsplikt DOES send it.
    assert personlig.sends_municipality_formue(nsp_ingen, andel_innehaver=Decimal("50")) is True
    f_split, findings_split = personlig.formue(
        nsp_ingen, valuations=[val], andel_innehaver=Decimal("50")
    )
    assert f_split.with_discount == f_ingen_base.with_discount + 1000000
    assert any(f.code == "formue_eiendom_fra_register" for f in findings_split)

    big_bank = AccountFigures(
        "1920", "Bank", "balanseverdiForOmloepsmiddel", "1920", Decimal("0"), Decimal("25000000")
    )
    nsp_full = build(replace(gr_ingen, accounts=(*gr_ingen.accounts, big_bank)))
    assert nsp_full.regnskapsplikt is Regnskapsplikt.FULL
    f_full_base, _ = personlig.formue(nsp_full, andel_innehaver=Decimal("100"))
    f_full_100, _ = personlig.formue(nsp_full, valuations=[val], andel_innehaver=Decimal("100"))
    assert f_full_100.with_discount == f_full_base.with_discount + 1000000

    nsp_xml = service.naeringsspesifikasjon_xml(nsp_ingen, partsnummer=3001570199)
    h_none = service.content_hash(nsp_xml)
    h_a = service.content_hash(
        nsp_xml, farm_tax_card=_farm_card_state(driftsenhet="Nordgard", ektefelle_pct=Decimal("0"))
    )
    h_b = service.content_hash(
        nsp_xml, farm_tax_card=_farm_card_state(driftsenhet="Nordgard", ektefelle_pct=Decimal("50"))
    )
    assert h_a != h_none and h_a != h_b

    engine, sessions = await _make_session_factory(tmp_path)
    try:
        async with sessions() as db:
            user, company = await _seed_org_user_company(db, form="AS")
            db.add_all(
                [
                    FinancialYear(
                        company_id=company.id,
                        year=2025,
                        start_date=date(2025, 1, 1),
                        end_date=date(2025, 12, 31),
                    ),
                    Account(
                        company_id=company.id,
                        account_number="1250",
                        description="Inventar",
                        account_type=AccountType.EIENDEL,
                    ),
                    Account(
                        company_id=company.id,
                        account_number="1200",
                        description="Maskiner",
                        account_type=AccountType.EIENDEL,
                    ),
                ]
            )
            await db.flush()
            await anlegg_register.set_openings(
                db,
                company=company,
                year=2025,
                rows=[
                    anlegg_register.OpeningInput(
                        saldogruppe="a", amount=Decimal("20000"), account_number="1250"
                    )
                ],
                created_by_user_id=user.id,
            )
            valid_temp_code = next(iter(codes.by_code(2025, codes.TEMPORARY_DIFFERENCE)))
            await grunnlag_store.upsert_grunnlag(
                db,
                company=company,
                year=2025,
                user_id=user.id,
                midlertidige_forskjeller=[
                    TemporaryDifferenceInput(valid_temp_code, Decimal("10000"), Decimal("8000"))
                ],
            )
            imp = prior_import.ImportedSkattemeldingPrior(
                source="xml_upload",
                source_year=2024,
                saldi=(prior_import.ImportedSaldoOpening("d", "Maskiner", Decimal("75000")),),
                midlertidige_forskjeller=(
                    prior_import.ImportedTempDiff(
                        "heltUkjentKode", Decimal("1000"), Decimal("500")
                    ),
                ),
            )
            await grunnlag_store.apply_prior_year_import(
                db, company=company, year=2025, user_id=user.id, imported=imp
            )
            openings = await anlegg_register.list_openings(db, company=company)
            assert {o.saldogruppe: o.amount for o in openings} == {
                "a": Decimal("20000"),
                "d": Decimal("75000"),
            }
            saved = await grunnlag_store.get_grunnlag_row(db, company=company, year=2025)
            assert saved is not None and len(saved.midlertidige_forskjeller or []) == 1

            _, notes_2026, _ = await grunnlag_store.apply_prior_year_import(
                db, company=company, year=2026, user_id=user.id, imported=imp
            )
            assert any("ble ikke overskrevet" in n for n in notes_2026)
            assert {o.year for o in await anlegg_register.list_openings(db, company=company)} == {
                2025
            }
    finally:
        await engine.dispose()


# ============================================================================
# AARSREGNSKAP (#36, #37, #38, #39, #134, #135, #136)
# ============================================================================


def _basic_aars_company(name: str = "Nordmann Regnskap AS") -> Company:
    return Company(organization_id=1, orgnr=VALID_ORGNR, name=name, organisation_form="AS")


def _balanced_books() -> tuple[list[LedgerAccountBalance], list[LedgerAccountBalance]]:
    mov = [
        LedgerAccountBalance("3000", "Salg", AccountType.INNTEKT, Decimal("-200000")),
        LedgerAccountBalance("6300", "Husleie", AccountType.KOSTNAD, Decimal("100000")),
        LedgerAccountBalance("8960", "Overført EK", AccountType.KOSTNAD, Decimal("100000")),
    ]
    cum = [
        LedgerAccountBalance("1920", "Bank", AccountType.EIENDEL, Decimal("130000")),
        LedgerAccountBalance("2000", "AK", AccountType.EGENKAPITAL, Decimal("-30000")),
        LedgerAccountBalance("2050", "EK", AccountType.EGENKAPITAL, Decimal("-100000")),
    ]
    return mov, cum


def _make_aars(
    *,
    company: Company | None = None,
    movements: list[LedgerAccountBalance] | None = None,
    cumulative: list[LedgerAccountBalance] | None = None,
    draft: DraftInput | None = None,
    shareholders: list[ShareholderSummary] | None = None,
    share_count: int | None = None,
    par_value: Decimal | None = None,
    fixed_assets: FixedAssetNoteSummary | None = None,
) -> Any:
    comp = company or _basic_aars_company()
    default_mov, default_cum = _balanced_books()
    return compute_aarsregnskap(
        company=comp,
        year=2025,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
        year_closed=True,
        current_movements=movements if movements is not None else default_mov,
        current_cumulative=cumulative if cumulative is not None else default_cum,
        prior_movements=None,
        prior_cumulative=None,
        draft=draft
        or DraftInput(approval_date=date(2026, 4, 15), confirming_representative="Kari Nordmann"),
        shareholders=shareholders or [],
        share_count=share_count,
        par_value=par_value,
        fixed_assets=fixed_assets or FixedAssetNoteSummary(),
    )


def test_finding_36_aarsregnskap_note_length_cap_and_blocking_feil_xsd() -> None:
    """#36: Oversized NoteLangFritekst (>9999) & loan terms (>3000) block and cap cleanly."""
    comp = _basic_aars_company()
    huge, long_terms = "A" * 10500, "B" * 3500
    draft = DraftInput(
        approval_date=date(2026, 4, 15),
        confirming_representative="Kari Nordmann",
        notes={
            "regnskapsprinsipper": huge,
            "usikkerhet_fortsatt_drift": True,
            "usikkerhet_fortsatt_drift_tekst": huge,
            "lonnskostnad_fritekst": huge,
            "aksjekapital_tekst": huge,
            "anleggsmidler_fritekst": huge,
            "gjeld_fritekst": huge,
            "laan_til_styret": 10000,
            "laan_vilkaar_styret": long_terms,
            "laan_til_daglig_leder": 5000,
            "laan_vilkaar_daglig_leder": long_terms,
            "laan_fritekst": huge,
            "ytterligere_opplysninger": huge,
        },
    )
    computed = _make_aars(company=comp, draft=draft)
    too_long = [f for f in computed.findings if f.code == "notetekst_for_lang"]
    assert len(too_long) == 10
    assert all(f.severity is Severity.FEIL for f in too_long)
    _assert_aars_xsds(render_hovedskjema(comp, computed), render_underskjema(computed))


def test_finding_37_aarsregnskap_zero_sum_containers_emitted_and_xsd_valid() -> None:
    """#37: Containers with cancelling non-zero leaves (sum == 0) are still emitted."""
    comp = _basic_aars_company()
    movements = [
        LedgerAccountBalance("3000", "Salg", AccountType.INNTEKT, Decimal("-100000")),
        LedgerAccountBalance("6300", "Husleie", AccountType.KOSTNAD, Decimal("100000")),
        LedgerAccountBalance("8050", "Renteinntekt", AccountType.INNTEKT, Decimal("-5000")),
        LedgerAccountBalance("8150", "Rentekostnad", AccountType.KOSTNAD, Decimal("5000")),
        LedgerAccountBalance("8920", "Avsatt utbytte", AccountType.KOSTNAD, Decimal("25000")),
        LedgerAccountBalance("8960", "Overført fra EK", AccountType.INNTEKT, Decimal("-25000")),
    ]
    cumulative = [
        LedgerAccountBalance("1920", "Bank", AccountType.EIENDEL, Decimal("30000")),
        LedgerAccountBalance("2000", "AK", AccountType.EGENKAPITAL, Decimal("-30000")),
    ]
    computed = _make_aars(company=comp, movements=movements, cumulative=cumulative)
    hoved = render_hovedskjema(comp, computed)
    under = render_underskjema(computed)
    assert "<resultatregnskapFinansinntekt>" in under
    assert "<annenRenteinntekt>" in under
    assert "<annenRentekostnad>" in under
    assert "<overfoeringer>" in under
    assert "<utbytte>" in under
    _assert_aars_xsds(hoved, under)


def test_finding_38_aarsregnskap_csv_parser_columns_prefix_and_totals() -> None:
    """#38: Debit/credit beats bal_col, no 'subkonto' false UB match, rejects ranges/totals."""
    csv_data = (
        b"Konto;Subkonto;Navn;Debet;Kredit\n"
        b"3000;01;Salgsinntekt;0;250000\n"
        b"1920.01;01;Bankinnskudd;150000;0\n"
        b"1000-1999;;Sum eiendeler;999999;0\n"
        b"19200;;Fem siffer ugyldig;50000;0\n"
        b"3000;;Sum driftsinntekter;0;250000\n"
        b"Total;;Totalt balanse;150000;250000\n"
    )
    parsed = parse_prior_year_uploads([("saldo.csv", csv_data)], for_year=2025)
    assert parsed.prior_year_overrides["salgsinntekt"] == 250000
    assert parsed.prior_year_overrides["bankinnskudd_kontanter"] == 150000


@pytest.mark.asyncio
async def test_finding_39_aarsregnskap_note4_uses_roll_forward_and_negative_saldo(
    tmp_path: Path,
) -> None:
    """#39: Saldo-method Note 4 derives from anlegg_saldo.roll_forward incl. negativ_saldo."""
    engine, sessions = await _make_session_factory(tmp_path)
    try:
        async with sessions() as db:
            user, company = await _seed_org_user_company(db, form="AS")
            db.add_all(
                [
                    FinancialYear(
                        company_id=company.id,
                        year=2025,
                        start_date=date(2025, 1, 1),
                        end_date=date(2025, 12, 31),
                    ),
                    Journal(
                        company_id=company.id,
                        journal_id="ANL",
                        description="Anlegg",
                        journal_type="GL",
                    ),
                    Account(
                        company_id=company.id,
                        account_number="1200",
                        description="Maskiner",
                        account_type=AccountType.EIENDEL,
                    ),
                ]
            )
            await db.flush()
            journal = await db.scalar(select(Journal).where(Journal.company_id == company.id))
            acc = await db.scalar(select(Account).where(Account.company_id == company.id))
            assert journal is not None and acc is not None
            tx = Transaction(
                journal_id=journal.id,
                transaction_id="1",
                financial_year=2025,
                period=12,
                transaction_date=date(2025, 12, 31),
                gl_posting_date=date(2025, 12, 31),
                description="Inntektsføring negativ saldo",
                posted_at=utc_now(),
            )
            db.add_all(
                [
                    FixedAssetOpening(
                        company_id=company.id,
                        year=2025,
                        saldogruppe=Saldogruppe.D.value,
                        account_number="1200",
                        amount=Decimal("100000.00"),
                        created_by_user_id=user.id,
                    ),
                    FixedAsset(
                        company_id=company.id,
                        description="Gammel maskin",
                        account_number="1200",
                        saldogruppe=Saldogruppe.D.value,
                        acquired_on=date(2023, 1, 1),
                        cost=Decimal("100000.00"),
                        disposed_on=date(2025, 6, 1),
                        disposal_proceeds=Decimal("150000.00"),
                    ),
                    tx,
                ]
            )
            await db.flush()
            db.add_all(
                [
                    TransactionLine(
                        transaction_pk=tx.id,
                        record_id="1",
                        account_id=acc.id,
                        description="Negativ saldo",
                        debit=Decimal("10000.00"),
                        credit=Decimal("0.00"),
                    ),
                    FixedAssetDepreciation(
                        company_id=company.id,
                        year=2025,
                        saldo_key="d",
                        saldogruppe=Saldogruppe.D.value,
                        account_number="1200",
                        kind=anlegg_saldo.NEGATIVE_SALDO,
                        amount=Decimal("10000.00"),
                        transaction_pk=tx.id,
                    ),
                ]
            )
            await db.flush()

            note4 = await _load_fixed_asset_summary(db, company, 2025)
            assert (
                note4.tangible_opening_cost,
                note4.tangible_disposals,
                note4.tangible_year_depreciation,
                note4.tangible_carrying_value,
            ) == (100000, 150000, -10000, 0)
    finally:
        await engine.dispose()


def test_finding_134_content_hash_disposition_feil_and_non_negative_rounding() -> None:
    """#134: Complete hash coverage, blocking disposition feil, non-negative ±5 kr rounding."""
    comp = _basic_aars_company()
    base = _make_aars(company=comp)
    assert _make_aars(company=_basic_aars_company("Nytt Navn AS")).content_hash != base.content_hash
    d_sik = DraftInput(
        approval_date=date(2026, 4, 15),
        confirming_representative="Kari Nordmann",
        notes={"sikkerhet_styret": 50000},
    )
    d_ren = DraftInput(
        approval_date=date(2026, 4, 15),
        confirming_representative="Kari Nordmann",
        notes={"laan_rentesats_styret": "4.5"},
    )
    assert _make_aars(company=comp, draft=d_sik).content_hash != base.content_hash
    assert _make_aars(company=comp, draft=d_ren).content_hash != base.content_hash
    assert (
        _make_aars(
            company=comp, fixed_assets=FixedAssetNoteSummary(tangible_additions=10000)
        ).content_hash
        != base.content_hash
    )

    res_disp = _make_aars(
        company=comp,
        movements=[
            LedgerAccountBalance("3000", "Salg", AccountType.INNTEKT, Decimal("-100000")),
            LedgerAccountBalance("8960", "Overført EK", AccountType.KOSTNAD, Decimal("40000")),
        ],
    )
    assert any(
        f.code == "disponering_stemmer_ikke" and f.severity is Severity.FEIL
        for f in res_disp.findings
    )

    # Exact: assets=30002.20 (rounded 30001), eq+liab=30002.20 (rounded 30003) -> diff=-2 on EK=1.
    rounding_cum = [
        LedgerAccountBalance("1920", "Bank", AccountType.EIENDEL, Decimal("30001.40")),
        LedgerAccountBalance("1500", "Fordring", AccountType.EIENDEL, Decimal("0.40")),
        LedgerAccountBalance("1700", "Forskudd", AccountType.EIENDEL, Decimal("0.40")),
        LedgerAccountBalance("2000", "AK", AccountType.EGENKAPITAL, Decimal("-30000.00")),
        LedgerAccountBalance("2050", "Annen EK", AccountType.EGENKAPITAL, Decimal("-1.00")),
        LedgerAccountBalance("2400", "Lev", AccountType.GJELD, Decimal("-0.60")),
        LedgerAccountBalance("2900", "Annen gjeld", AccountType.GJELD, Decimal("-0.60")),
    ]
    res_round = _make_aars(company=comp, cumulative=rounding_cum)
    assert (
        res_round.current_values["sum_eiendeler"]
        == res_round.current_values["sum_egenkapital_og_gjeld"]
    )
    assert res_round.current_values["annen_egenkapital"] == 0
    assert res_round.current_values["udekket_tap"] == 1
    _assert_aars_xsds(render_hovedskjema(comp, res_round), render_underskjema(res_round))


@pytest.mark.asyncio
async def test_finding_135_note6_multiclass_note3_and_pdf_parity(tmp_path: Path) -> None:
    """#135: Note 6 no unbooked dividend, multi-class Note 3 %, PDF Decimal & Note 4/7 parity."""
    comp = _basic_aars_company()
    computed = _make_aars(
        company=comp,
        draft=DraftInput(
            approval_date=date(2026, 4, 15),
            confirming_representative="Kari Nordmann",
            dividend_proposed=Decimal("150000.40"),
            notes={
                "laan_til_styret": 25000,
                "laan_rentesats_styret": "5.25",
                "laan_vilkaar_styret": "Nedbetales innen 2027",
                "sikkerhet_styret": 10000,
                "pantsatte_eiendeler_verdi": 200000,
            },
        ),
        shareholders=[
            ShareholderSummary("Aksjonær A", 100, Decimal("75.00"), "A-aksjer"),
            ShareholderSummary("Aksjonær B", 100, Decimal("25.00"), "B-aksjer"),
        ],
        share_count=200,
        par_value=None,
        fixed_assets=FixedAssetNoteSummary(
            tangible_opening_cost=50000,
            tangible_disposals=50000,
            tangible_closing_cost=0,
            tangible_carrying_value=0,
        ),
    )
    assert computed.notes.egenkapital_utbytte == 0
    assert "Alle aksjer har like rettigheter" not in computed.notes.aksjekapital_tekst
    assert "(A-aksjer)" in computed.notes.aksjekapital_tekst
    assert "(B-aksjer)" in computed.notes.aksjekapital_tekst

    assert render_aarsregnskap_pdf(comp, computed).startswith(b"%PDF")
    assert render_styreprotokoll_pdf(comp, computed).startswith(b"%PDF")
    assert render_generalforsamling_pdf(comp, computed).startswith(b"%PDF")

    engine, sessions = await _make_session_factory(tmp_path)
    try:
        async with sessions() as db:
            _, db_comp = await _seed_org_user_company(db, form="AS")
            created_scs = []
            for code, cname, par, cap, hname, fnr in (
                ("02", "A-aksjer", Decimal("300"), Decimal("30000"), "Ola A", TENOR_FNR_1),
                ("03", "B-aksjer", Decimal("100"), Decimal("10000"), "Kari B", TENOR_FNR_2),
            ):
                sc_i = await aks_service.create_share_class(
                    db,
                    company=db_comp,
                    code=code,
                    name=cname,
                    opening_year=2024,
                    opening_shares=100,
                    opening_par_value=par,
                    opening_share_capital=cap,
                    opening_paid_in_capital=cap,
                )
                h_i = await aks_service.create_shareholder(
                    db, company=db_comp, kind="person", name=hname, national_id=fnr
                )
                await aks_service.set_opening_holding(
                    db, company=db_comp, share_class_id=sc_i.id, shareholder_id=h_i.id, shares=100
                )
                created_scs.append(sc_i)
            await db.flush()
            for sc_i in created_scs:
                db.expire(sc_i, ["opening_holdings"])
            summaries, total_sh, par_val = await _load_shareholder_summary(db, db_comp, 2025)
            assert total_sh == 200 and par_val is None
            assert {s.name: s.ownership_percent for s in summaries} == {
                "Ola A": Decimal("75.00"),
                "Kari B": Decimal("25.00"),
            }
    finally:
        await engine.dispose()


def test_finding_136_brreg_prior_import_residuals_and_zero_short_term_debt() -> None:
    """#136: Residual branches for equity/finance and long-term debt when short-term == 0."""
    payload: dict[str, Any] = {
        "regnskapsperiode": {"fraDato": "2024-01-01", "tilDato": "2024-12-31"},
        "resultatregnskapResultat": {
            "aarsresultat": 50000,
            "driftsresultat": {
                "driftsresultat": 48000,
                "driftsinntekter": {"sumDriftsinntekter": 100000},
            },
            "finansresultat": {"nettoFinans": 2000, "finansinntekt": {"sumFinansinntekter": 5000}},
        },
        "egenkapitalGjeld": {
            "sumEgenkapitalGjeld": 300000,
            "egenkapital": {
                "sumEgenkapital": 100000,
                "innskuttEgenkapital": {"sumInnskuttEgenkapital": 30000},
            },
            "gjeldOversikt": {"sumGjeld": 200000, "kortsiktigGjeld": {"sumKortsiktigGjeld": 0}},
        },
        "eiendeler": {"sumEiendeler": 300000},
    }
    ov = parse_brreg_regnskap_json([payload], for_year=2025).prior_year_overrides
    assert ov["annen_finanskostnad"] == 3000
    assert ov["annen_egenkapital"] == 70000
    assert ov["ovrig_langsiktig_gjeld"] == 200000
    assert ov.get("annen_kortsiktig_gjeld", 0) == 0


# ============================================================================
# AKSJONAER (#40, #41, #42, #43)
# ============================================================================


def _prefill_hoved_xml(
    year: int,
    *,
    prior: tuple[int, int, int, int, int],
    curr: tuple[int, int, int, int, int],
) -> str:
    pairs = (
        ("AksjerMvAntallFjoraret-datadef-29166", "AksjerMvAntall-datadef-29167"),
        ("AksjeMvPalydendeFjoraret-datadef-23944", "AksjeMvPalydende-datadef-23945"),
        (
            "AksjekapitalISINAksjetypeFjoraret-datadef-17663",
            "AksjekapitalISINAksjetype-datadef-17664",
        ),
        ("AksjekapitalInnbetaltFjoraret-datadef-8020", "AksjekapitalInnbetalt-datadef-5867"),
        (
            "AksjeOverkursISINAksjetypeFjoraret-datadef-17662",
            "AksjeOverkursISINAksjetype-datadef-17661",
        ),
    )
    body = "".join(
        f"<{tp}>{vp}</{tp}><{tc}>{vc}</{tc}>"
        for (tp, tc), vp, vc in zip(pairs, prior, curr, strict=True)
    )
    return (
        '<Skjema blankettnummer="RF-1086" skjemanummer="890">'
        f"<EnhetOrganisasjonsnummer-datadef-18>{VALID_ORGNR}</EnhetOrganisasjonsnummer-datadef-18>"
        f"<AksjeType-datadef-17659>01</AksjeType-datadef-17659><Inntektsar-datadef-692>{year}"
        f"</Inntektsar-datadef-692>{body}</Skjema>"
    )


def _prefill_under_xml(year: int, *, prior_sh: int, curr_sh: int) -> str:
    return (
        '<Skjema blankettnummer="RF-1086-U" skjemanummer="923">'
        f"<EnhetOrganisasjonsnummer-datadef-18>{VALID_ORGNR}</EnhetOrganisasjonsnummer-datadef-18>"
        f"<AksjeType-datadef-17659>01</AksjeType-datadef-17659><Inntektsar-datadef-692>{year}"
        "</Inntektsar-datadef-692>"
        f"<AksjonarFodselsnummer-datadef-1156>{TENOR_FNR_1}</AksjonarFodselsnummer-datadef-1156>"
        "<AksjonarNavn-datadef-1153>Ola En</AksjonarNavn-datadef-1153>"
        f"<AksjerAntallFjoraret-datadef-29168>{prior_sh}</AksjerAntallFjoraret-datadef-29168>"
        f"<AksjonarAksjerAntall-datadef-17741>{curr_sh}</AksjonarAksjerAntall-datadef-17741>"
        "</Skjema>"
    )


@pytest.mark.asyncio
async def test_finding_40_aksjonaer_import_prefill_clears_stale_holdings(tmp_path: Path) -> None:
    """#40: Re-importing prefill deletes stale ShareOpeningHolding rows for imported classes."""
    engine, sessions = await _make_session_factory(tmp_path)
    try:
        async with sessions() as db:
            _, company = await _seed_org_user_company(db, form="AS")
            sc = await aks_service.create_share_class(
                db,
                company=company,
                code="01",
                name="Ordinære aksjer",
                opening_year=2024,
                opening_shares=100,
                opening_par_value=Decimal("300"),
                opening_share_capital=Decimal("30000"),
                opening_paid_in_capital=Decimal("30000"),
            )
            h1 = await aks_service.create_shareholder(
                db, company=company, kind="person", name="Ola En", national_id=TENOR_FNR_1
            )
            h2 = await aks_service.create_shareholder(
                db, company=company, kind="person", name="Kari To", national_id=TENOR_FNR_2
            )
            for hid in (h1.id, h2.id):
                await aks_service.set_opening_holding(
                    db, company=company, share_class_id=sc.id, shareholder_id=hid, shares=50
                )
            await db.flush()
            vals = (100, 300, 30000, 30000, 0)
            parsed = parse_prefill_documents(
                [
                    ("01", _prefill_hoved_xml(2025, prior=vals, curr=vals)),
                    ("01", _prefill_under_xml(2025, prior_sh=100, curr_sh=100)),
                ],
                for_year=2025,
                expected_orgnr=VALID_ORGNR,
                strict=True,
            )
            await aks_service.import_prefill(db, company=company, parsed=parsed)
            remaining = list(
                await db.scalars(
                    select(ShareOpeningHolding).where(
                        ShareOpeningHolding.company_id == company.id,
                        ShareOpeningHolding.share_class_id == sc.id,
                    )
                )
            )
            assert [(r.shareholder_id, r.shares) for r in remaining] == [(h1.id, 100)]
    finally:
        await engine.dispose()


def test_finding_41_aksjonaer_prefill_honors_explicit_zero_primary_tags() -> None:
    """#41: Explicit '0' in primary tag never falls back to the opposite year's tag."""
    nz, zr = (100, 300, 30000, 30000, 5000), (0, 0, 0, 0, 0)
    for yr, prior, curr, p_sh, c_sh in ((2024, nz, zr, 100, 0), (2025, zr, nz, 0, 100)):
        parsed = parse_prefill_documents(
            [
                ("01", _prefill_hoved_xml(yr, prior=prior, curr=curr)),
                ("01", _prefill_under_xml(yr, prior_sh=p_sh, curr_sh=c_sh)),
            ],
            for_year=2025,
        )
        sc = parsed.share_classes[0]
        assert (
            sc.opening_shares,
            sc.opening_par_value,
            sc.opening_share_capital,
            sc.opening_paid_in_capital,
            sc.opening_paid_in_premium,
            parsed.shareholders[0].opening_shares,
        ) == (0, Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0"), 0)


def test_finding_42_midyear_before_state_and_par_delta_on_zero_shares_xsd() -> None:
    """#42: Post 11/12 use pre-event shares/par; Post 27/29 compute par delta when shares==0."""
    company: Any = SimpleNamespace(
        id=1,
        orgnr=VALID_ORGNR,
        name="Aksjonær Test AS",
        organisation_form="AS",
        address_line="Storgata 1",
        postal_code="0155",
        city="Oslo",
        email="post@example.no",
        phone=None,
    )
    holder: Any = SimpleNamespace(
        id=1,
        kind="person",
        name="Ola Nordmann",
        national_id=TENOR_FNR_1,
        orgnr=None,
        foreign_id=None,
        address="Storgata 1",
        postal_code="0155",
        city="Oslo",
        country_code="NO",
        email=None,
        is_own_shares=False,
    )
    ev_keys = (
        "subtype",
        "description",
        "total_shares",
        "par_value_after",
        "total_amount",
        "premium_amount",
        "amount_per_share",
        "details",
    )
    ln_keys = (
        "amount",
        "paid_in_premium",
        "withholding_tax",
        "withholding_tax_rate",
        "withholding_tax_country",
        "counterparty_national_id",
        "counterparty_orgnr",
    )

    def _ev(eid: int, etype: str, ev_date: date, **kw: Any) -> Any:
        d = dict.fromkeys(ev_keys) | {
            "id": eid,
            "event_type": etype,
            "event_date": ev_date,
            "lines": [],
        }
        return SimpleNamespace(**(d | kw))

    def _ln(hid: int, **kw: Any) -> Any:
        d = dict.fromkeys(ln_keys) | {"shareholder_id": hid, "role": "mottaker", "shares": 0}
        return SimpleNamespace(**(d | kw))

    sc_base: dict[str, Any] = {
        "code": "01",
        "name": "Ordinære aksjer",
        "isin": None,
        "opening_year": 2024,
        "opening_shares": 100,
        "opening_par_value": Decimal("300"),
        "opening_share_capital": Decimal("30000.00"),
        "opening_paid_in_capital": Decimal("30000.00"),
        "opening_paid_in_premium": Decimal("0.00"),
        "opening_holdings": [SimpleNamespace(shareholder_id=1, shares=100)],
    }
    sc_liq: Any = SimpleNamespace(
        id=1,
        **sc_base,
        events=[
            _ev(1, "splitt", date(2025, 3, 1), total_shares=100, lines=[_ln(1, shares=100)]),
            _ev(2, "likvidasjon", date(2025, 9, 1), subtype="L", lines=[_ln(1, shares=200)]),
        ],
    )
    cy_liq = aks_compute.compute_year(
        company=company, year=2025, share_classes=[sc_liq], shareholders=[holder]
    )
    assert cy_liq.classes[0].event_before_state[2] == (200, Decimal("150.000000"))
    built_liq = aks_xmlwriter.build_filing_xml(cy_liq.classes[0], company)
    assert (
        _xml_text(built_liq.hovedskjema_xml, "AksjerSlettedeLikvidasjonMvAntall-datadef-17688")
        == "200"
    )
    assert (
        _xml_text(built_liq.hovedskjema_xml, "AksjerSlettedeLikvidasjonMvPalydende-datadef-23951")
        == "150"
    )
    _assert_aks_xsds(built_liq.hovedskjema_xml, built_liq.underskjemaer)

    sc_par: Any = SimpleNamespace(
        id=2,
        **sc_base,
        events=[
            _ev(
                10,
                "kapitalforhoyelse_palydende",
                date(2025, 4, 1),
                subtype="6",
                total_amount=Decimal("20000.00"),
                lines=[_ln(1, shares=0, amount=Decimal("20000.00"))],
            ),
            _ev(
                11,
                "kapitalnedsettelse",
                date(2025, 6, 1),
                subtype="utbetaling",
                total_amount=Decimal("10000.00"),
                lines=[_ln(1, shares=0, amount=Decimal("10000.00"))],
            ),
        ],
    )
    cy_par = aks_compute.compute_year(
        company=company, year=2025, share_classes=[sc_par], shareholders=[holder]
    )
    assert not cy_par.blocked
    built_par = aks_xmlwriter.build_filing_xml(cy_par.classes[0], company)
    u_xml = built_par.underskjemaer[0][2]
    assert _xml_text(u_xml, "AksjeNyemisjonPalydendeForhoyelseAksjonar-datadef-23971") == "200"
    assert _xml_text(u_xml, "AksjePalydendeRedusert-datadef-23970") == "100"
    _assert_aks_xsds(built_par.hovedskjema_xml, built_par.underskjemaer)


@pytest.mark.asyncio
async def test_finding_43_aksjonaer_validation_ordering_own_shares_and_races(
    tmp_path: Path,
) -> None:
    """#43: Subtypes, >=0/finite & shares>=1, Post 13/15/17 sums, event_time, egne aksjer."""
    engine, sessions = await _make_session_factory(tmp_path)
    try:
        async with sessions() as db:
            _, company = await _seed_org_user_company(db, form="AS")
            sc = await aks_service.create_share_class(
                db,
                company=company,
                code="01",
                name="Ordinære aksjer",
                opening_year=2024,
                opening_shares=100,
                opening_par_value=Decimal("300"),
                opening_share_capital=Decimal("30000.00"),
                opening_paid_in_capital=Decimal("30000.00"),
                opening_paid_in_premium=Decimal("10000.00"),
            )
            h_ext = await aks_service.create_shareholder(
                db, company=company, kind="person", name="Ola Ekstern", national_id=TENOR_FNR_1
            )
            h_own = await aks_service.create_shareholder(
                db,
                company=company,
                kind="selskap",
                name="Egne AS",
                orgnr=VALID_ORGNR,
                is_own_shares=True,
            )
            await aks_service.set_opening_holding(
                db, company=company, share_class_id=sc.id, shareholder_id=h_ext.id, shares=80
            )
            await aks_service.set_opening_holding(
                db, company=company, share_class_id=sc.id, shareholder_id=h_own.id, shares=20
            )

            async def _mk_ev(etype: str, ev_date: date, **kw: Any) -> Any:
                return await aks_service.create_event(
                    db,
                    company=company,
                    share_class_id=sc.id,
                    event_type=etype,
                    event_date=ev_date,
                    **kw,
                )

            async def _compute_now() -> Any:
                await db.flush()
                db.expire(sc, ["opening_holdings", "events"])
                return aks_compute.compute_year(
                    company=company,
                    year=2025,
                    share_classes=await aks_service.list_share_classes(db, company),
                    shareholders=await aks_service.list_shareholders(db, company),
                )

            bad_cases: list[tuple[str, dict[str, Any]]] = [
                (
                    "stiftelse",
                    {
                        "subtype": "1",
                        "total_shares": 10,
                        "lines": [EventLineInput(h_ext.id, shares=10)],
                    },
                ),
                (
                    "splitt",
                    {
                        "subtype": "S",
                        "total_shares": 10,
                        "lines": [EventLineInput(h_ext.id, shares=10)],
                    },
                ),
                (
                    "utbytte",
                    {
                        "subtype": "Y",
                        "total_amount": Decimal("-100"),
                        "lines": [EventLineInput(h_ext.id, shares=80, amount=Decimal("100"))],
                    },
                ),
                (
                    "nyemisjon",
                    {
                        "subtype": "N",
                        "total_shares": 10,
                        "lines": [EventLineInput(h_ext.id, shares=0)],
                    },
                ),
            ]
            for etype, kw in bad_cases:
                with pytest.raises(InvalidAksjonaerDataError):
                    await _mk_ev(etype, date(2025, 2, 1), **kw)
            with pytest.raises(DuplicateShareClassError):
                await aks_service.create_share_class(db, company=company, code="01", name="Dup")

            # Post 8 dividend with egne aksjer (80 external, 20 own, 8000 kr -> 100 kr/share).
            await _mk_ev(
                "utbytte",
                date(2025, 5, 10),
                subtype="Y",
                total_amount=Decimal("8000.00"),
                lines=[EventLineInput(h_ext.id, shares=80, amount=Decimal("8000"))],
            )
            cy_div = await _compute_now()
            assert not cy_div.blocked
            built_div = aks_xmlwriter.build_filing_xml(cy_div.classes[0], company)
            assert (
                _xml_text(built_div.hovedskjema_xml, "AksjeUtbyttePerAksje-datadef-23946") == "100"
            )
            _assert_aks_xsds(built_div.hovedskjema_xml, built_div.underskjemaer)

            # Post 13/15/17 mismatched line sums emit blocking findings.
            ev_p15 = await _mk_ev(
                "kapitalforhoyelse_palydende",
                date(2025, 6, 1),
                subtype="6",
                total_amount=Decimal("10000"),
                lines=[EventLineInput(h_ext.id, shares=0, amount=Decimal("9000"))],
            )
            ev_p13 = await _mk_ev(
                "kapitalnedsettelse",
                date(2025, 6, 2),
                subtype="overkurs",
                total_amount=Decimal("5000"),
                lines=[EventLineInput(h_ext.id, shares=0, amount=Decimal("4000"))],
            )
            cy_bad = await _compute_now()
            bad_codes = {f.code for f in cy_bad.classes[0].findings}
            assert {"kapitalforhoyelse_sum_ulik", "kapitalnedsettelse_sum_ulik"} <= bad_codes
            await aks_service.delete_event(db, company=company, event_id=ev_p15.id)
            await aks_service.delete_event(db, company=company, event_id=ev_p13.id)

            # Same-day event_time controls replay order AND skips colliding 00:00:00.
            ev_late = await _mk_ev(
                "utbytte",
                date(2025, 7, 1),
                subtype="Y",
                total_amount=Decimal("1000"),
                details={"event_time": "14:00:00"},
                lines=[EventLineInput(h_ext.id, shares=80, amount=Decimal("1000"))],
            )
            ev_early = await _mk_ev(
                "nyemisjon",
                date(2025, 7, 1),
                subtype="N",
                total_shares=50,
                par_value_after=Decimal("300"),
                total_amount=Decimal("15000"),
                details={"event_time": "00:00:00"},
                lines=[EventLineInput(h_ext.id, shares=50, amount=Decimal("15000"))],
            )
            ev_auto = await _mk_ev(
                "splitt",
                date(2025, 7, 1),
                total_shares=150,
                lines=[EventLineInput(h_ext.id, shares=130), EventLineInput(h_own.id, shares=20)],
            )
            cls_ord = (await _compute_now()).classes[0]
            assert cls_ord.event_timestamps[ev_early.id] == "2025-07-01T00:00:00"
            assert cls_ord.event_timestamps[ev_auto.id] == "2025-07-01T00:01:00"
            assert cls_ord.event_timestamps[ev_late.id] == "2025-07-01T14:00:00"
            july_ids = [
                ev.id for ev, _, _ in cls_ord.year_events if ev.event_date == date(2025, 7, 1)
            ]
            assert july_ids == [ev_early.id, ev_auto.id, ev_late.id]
    finally:
        await engine.dispose()
