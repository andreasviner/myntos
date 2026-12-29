"""Wave 15 behavioral and vendored-XSD regression tests for domain-filings.

Covers all 18 assigned findings across ``skattemelding``, ``aarsregnskap``,
and ``aksjonaer``:
- skattemelding: #7, #8, #9, #10, #50, #69, #70, #71, #103
- aarsregnskap:  #11, #12, #72, #73, #74
- aksjonaer:     #13, #14, #74, #104, #111
"""

from __future__ import annotations

import base64
import io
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
from pypdf import PdfReader
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from myntos.aarsregnskap import service as aars_service
from myntos.aarsregnskap._loaders import _load_fixed_asset_summary
from myntos.aarsregnskap.compute import (
    DraftInput,
    FixedAssetNoteSummary,
    LedgerAccountBalance,
    compute_aarsregnskap,
)
from myntos.aarsregnskap.errors import InvalidAarsregnskapDataError
from myntos.aarsregnskap.pdf import render_aarsregnskap_pdf
from myntos.aarsregnskap.prior_import import parse_prior_year_uploads
from myntos.aarsregnskap.prior_import.csv_parser import _parse_saldobalanse_csv
from myntos.aarsregnskap.prior_import.types import _balances_to_overrides
from myntos.aarsregnskap.xmlwriter import render_hovedskjema, render_underskjema
from myntos.aksjonaer import compute as aks_compute
from myntos.aksjonaer import service as aks_service
from myntos.aksjonaer import xmlwriter as aks_xmlwriter
from myntos.aksjonaer.errors import (
    InvalidAksjonaerDataError,
    ShareClassInUseError,
    ShareholderInUseError,
    ShareholderNotFoundError,
)
from myntos.aksjonaer.models import ShareClass, Shareholder, ShareOpeningHolding
from myntos.aksjonaer.service import EventLineInput
from myntos.aksjonaer.xmlwriter.prefill import (
    ParsedPrefill,
    PrefillShareClass,
    PrefillShareholder,
    parse_prefill_documents,
)
from myntos.auth.digdir_check import sample_grunnlag
from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.db.session import install_sqlite_savepoint_support, release_db_before_io
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg import saldo as anlegg_saldo
from myntos.domain.anlegg.models import FixedAsset, FixedAssetDepreciation, FixedAssetOpening
from myntos.domain.anlegg.rules import Saldogruppe
from myntos.domain.anlegg.saldo import GainLossYear, SaldoSpecification, SaldoYear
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
)
from myntos.domain.verdipapirer.models import FormueValuation
from myntos.domain.verdipapirer.service import FormueEntry
from myntos.skattemelding import (
    codes,
    envelope,
    filings_store,
    grunnlag_store,
    personlig,
    prior_import,
    schema,
    service,
    upersonlig,
    xmlwriter,
)
from myntos.skattemelding.errors import InvalidSkattemeldingImportError
from myntos.skattemelding.models import (
    SkattemeldingAttachment,
    SkattemeldingFiling,
    SkattemeldingGrunnlag,
    SkattemeldingStatus,
)
from myntos.skattemelding.naeringsspesifikasjon import (
    AccountFigures,
    Grunnlag,
    JordbrukskontoSpec,
    Regnskapsplikt,
    ToemmerkontoSpec,
    build,
)
from myntos.skattemelding.naeringsspesifikasjon.document import document as nsp_document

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


def _assert_skatt_xsd(filename: str, xml_bytes: bytes) -> None:
    _load_xsd(_SKATT_XSD_DIR / filename).assertValid(etree.fromstring(xml_bytes, _XML_PARSER))


def _assert_aars_xsds(hoved_xml: str, under_xml: str) -> None:
    h_doc = etree.fromstring(hoved_xml.encode(), _XML_PARSER)
    u_doc = etree.fromstring(under_xml.encode(), _XML_PARSER)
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
    engine, factory = await _make_session_factory(tmp_path)
    try:
        async with factory() as db:
            yield db
    finally:
        await engine.dispose()


def _pdf_text(pdf_bytes: bytes) -> str:
    return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_bytes)).pages)


async def _make_session_factory(
    tmp_path: Path,
) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'wave15.db'}")
    install_sqlite_savepoint_support(engine)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _seed_org_user_company(
    db: AsyncSession,
    *,
    form: str = "AS",
    orgnr: str = VALID_ORGNR,
    name: str = "Nordmann Test AS",
    landbruk_enabled: bool = False,
) -> tuple[User, Company]:
    user = User(email=f"w15-{orgnr}@example.no", password_hash="x", full_name="Test Eier")
    org = Organization(name=name, slug=f"org-{orgnr}")
    db.add_all([user, org])
    await db.flush()
    company = Company(
        organization_id=org.id,
        orgnr=orgnr,
        name=name,
        organisation_form=form,
        landbruk=landbruk_enabled,
    )
    db.add(company)
    await db.flush()
    return user, company


async def _seed_year_and_accounts(
    db: AsyncSession,
    company: Company,
    year: int,
    accounts: list[tuple[str, str, AccountType]],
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
    for num, acc_name, acc_type in accounts:
        db.add(
            Account(
                company_id=company.id,
                account_number=num,
                description=acc_name,
                account_type=acc_type,
            )
        )
    await db.flush()
    return fy


def _with_accounts(base: Grunnlag, *extra: AccountFigures) -> Grunnlag:
    return replace(base, accounts=base.accounts + extra)


def _aars_company(*, form: str = "AS", name: str = "Nordmann Teknologi AS") -> Company:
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


# --- SKATTEMELDING (#7, #8, #9, #10, #50, #69, #70, #71, #103) --------------


@pytest.mark.parametrize(
    ("year", "xsd_name", "ns"),
    [
        (
            2025,
            "skattemelding_v13_ekstern.xsd",
            "urn:no:skatteetaten:fastsetting:formueinntekt:skattemelding:ekstern:v13",
        ),
        (
            2026,
            "skattemelding_v14_ekstern.xsd",
            "urn:no:skatteetaten:fastsetting:formueinntekt:skattemelding:ekstern:v14",
        ),
    ],
)
def test_skatt_7_strip_derived_preserves_optional_enk_deduction_containers(
    year: int, xsd_name: str, ns: str
) -> None:
    """#7: _strip_derived keeps optional ENK deduction containers with non-derived children."""
    draft_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?><skattemelding xmlns="{ns}">'
        f"<partsreferanse>1234567890</partsreferanse><inntektsaar>{year}</inntektsaar>"
        "<bankLaanOgForsikring><konto><id>k-1</id>"
        "<bankensNavn><tekst>DNB</tekst></bankensNavn>"
        "<kontonummer><tekst>12345678901</tekst></kontonummer>"
        "<paaloepteRenter>"
        "<fradragsberettigetBeloep><beloep><beloepSomHeltall>12500</beloepSomHeltall></beloep>"
        "</fradragsberettigetBeloep>"
        "<fradragsvurderingstype><fradragsvurderingstype>godkjent</fradragsvurderingstype>"
        "</fradragsvurderingstype></paaloepteRenter></konto></bankLaanOgForsikring>"
        "<familieOgHelse><passOgStellAvBarn><foreldrefradrag>"
        "<andelAvForeldrefradrag><opprinneligProsentandel><prosent>50</prosent>"
        "</opprinneligProsentandel></andelAvForeldrefradrag>"
        "</foreldrefradrag></passOgStellAvBarn></familieOgHelse>"
        "<andreForhold><fremfoertUnderskuddFraTidligereAar><id>u-1</id><beloep>"
        "<fradragsberettigetBeloep><beloep><beloepSomHeltall>42000</beloepSomHeltall></beloep>"
        "</fradragsberettigetBeloep>"
        "<fradragsvurderingstype><fradragsvurderingstype>godkjent</fradragsvurderingstype>"
        "</fradragsvurderingstype></beloep>"
        "</fremfoertUnderskuddFraTidligereAar></andreForhold></skattemelding>"
    ).encode()

    out, _ = xmlwriter.merge(schema.skattemelding_personlig(year), draft_xml, {})
    _assert_skatt_xsd(xsd_name, out)
    assert b"<paaloepteRenter>" in out and b"<beloepSomHeltall>12500</beloepSomHeltall>" in out
    assert b"<fremfoertUnderskuddFraTidligereAar>" in out
    assert b"<beloepSomHeltall>42000</beloepSomHeltall>" in out
    assert b"fradragsvurderingstype" not in out and b"andelAvForeldrefradrag" not in out


def test_skatt_8_prior_import_orgnr_ignores_third_party_descendants() -> None:
    """#8: Only taxpayer tin / informasjonTilSkattelister orgnr is checked, never bank orgnr."""
    skatt_bank = (
        b'<?xml version="1.0" encoding="UTF-8"?><skattemelding><inntektsaar>2024</inntektsaar>'
        b"<bankLaanOgForsikring><konto><bank><organisasjonsnummer>888888888</organisasjonsnummer>"
        b"</bank></konto></bankLaanOgForsikring></skattemelding>"
    )
    nsp_ok = (
        b'<?xml version="1.0" encoding="UTF-8"?><naeringsspesifikasjon>'
        b"<inntektsaar>2024</inntektsaar><spesifikasjonAvAnleggsmiddel>"
        b"<saldoavskrevetAnleggsmiddel><saldogruppe>d</saldogruppe>"
        b"<utgaaendeVerdi>50000</utgaaendeVerdi></saldoavskrevetAnleggsmiddel>"
        b"</spesifikasjonAvAnleggsmiddel></naeringsspesifikasjon>"
    )
    parsed = prior_import.parse_prior_year_documents(
        [("skatt.xml", skatt_bank), ("nsp.xml", nsp_ok)], for_year=2025, expected_orgnr=VALID_ORGNR
    )
    assert len(parsed.saldi) == 1 and parsed.saldi[0].opening_value == Decimal("50000")

    b64_nsp = base64.b64encode(nsp_ok).decode("ascii")
    wrong_tin = (
        f'<?xml version="1.0" encoding="UTF-8"?><skattemeldingOgNaeringsspesifikasjonRequest>'
        f"<innsendingsinformasjon><tin>888888888</tin></innsendingsinformasjon>"
        f"<dokumenter><dokument><content>{b64_nsp}</content></dokument></dokumenter>"
        f"</skattemeldingOgNaeringsspesifikasjonRequest>"
    ).encode()
    with pytest.raises(InvalidSkattemeldingImportError, match="888888888"):
        prior_import.parse_prior_year_documents(
            [("tin.xml", wrong_tin)], for_year=2025, expected_orgnr=VALID_ORGNR
        )

    wrong_beregnet = (
        b'<?xml version="1.0" encoding="UTF-8"?><beregnetSkattUpersonlig>'
        b"<inntektsaar>2024</inntektsaar><informasjonTilSkattelister>"
        b"<organisasjonsnummer>888888888</organisasjonsnummer>"
        b"</informasjonTilSkattelister></beregnetSkattUpersonlig>"
    )
    with pytest.raises(InvalidSkattemeldingImportError, match="888888888"):
        prior_import.parse_prior_year_documents(
            [("beregnet.xml", wrong_beregnet), ("nsp.xml", nsp_ok)],
            for_year=2025,
            expected_orgnr=VALID_ORGNR,
        )


@pytest.mark.asyncio
async def test_skatt_9_prepare_and_get_filing_bypass_stale_identity_map(tmp_path: Path) -> None:
    """#9: Stale identity-map rows in Session A refresh from DB after release_db_before_io."""
    engine, factory = await _make_session_factory(tmp_path)
    try:
        async with factory() as db:
            user, co = await _seed_org_user_company(db, form="AS")
            fy = await _seed_year_and_accounts(
                db, co, 2025, [("1920", "Bank", AccountType.EIENDEL)], closed=False
            )
            db.add_all(
                [
                    SkattemeldingGrunnlag(
                        company_id=co.id,
                        year=2025,
                        fremfoert_underskudd=Decimal("10000"),
                        updated_by_user_id=user.id,
                    ),
                    FormueValuation(
                        company_id=co.id,
                        tax_year=2025,
                        asset_kind="eiendom",
                        label="Kontor",
                        book_value=Decimal("1000000"),
                        formue_value=Decimal("1000000"),
                    ),
                ]
            )
            filing = SkattemeldingFiling(
                company_id=co.id,
                year=2025,
                status=SkattemeldingStatus.VALIDERT.value,
                melding_id="m-1",
                partsnummer="1234567890",
                request_xml="<x/>",
                content_hash="h1",
                answers={},
                has_auditor=False,
                aarsresultat=Decimal("0"),
                skattemessig_resultat=Decimal("0"),
                findings=[],
                validation_status="ok",
                validation_xml="<v/>",
                created_by_user_id=user.id,
            )
            att = SkattemeldingAttachment(
                company_id=co.id,
                year=2025,
                filename="vedlegg-for.pdf",
                content_type="application/pdf",
                byte_size=10,
                sha256="a" * 64,
                storage_key="k1",
                created_by_user_id=user.id,
            )
            db.add_all([filing, att])
            await db.commit()
            cid, uid, fid, aid = co.id, user.id, filing.id, att.id

        async with factory() as sess_a:
            co_a = (
                await sess_a.execute(
                    select(Company)
                    .options(selectinload(Company.bank_accounts))
                    .where(Company.id == cid)
                )
            ).scalar_one()
            u_a = (await sess_a.execute(select(User).where(User.id == uid))).scalar_one()

            p1 = await service.prepare(sess_a, company=co_a, year=2025, user=u_a)
            f1 = await service.get_filing(sess_a, company=co_a, filing_id=fid, lock=False)
            a1 = await filings_store.get_attachment(
                sess_a, company=co_a, year=2025, attachment_id=aid
            )
            assert p1.fremfoert_underskudd == Decimal("10000")
            assert p1.raw is not None and p1.raw.year_closed is False
            assert f1.status == SkattemeldingStatus.VALIDERT.value
            assert a1.filename == "vedlegg-for.pdf"

            await release_db_before_io(sess_a)

            async with factory() as sess_b:
                for stmt in (
                    update(SkattemeldingGrunnlag)
                    .where(SkattemeldingGrunnlag.company_id == cid)
                    .values(fremfoert_underskudd=Decimal("99000")),
                    update(FinancialYear)
                    .where(FinancialYear.id == fy.id)
                    .values(closed_at=utc_now()),
                    update(FormueValuation)
                    .where(FormueValuation.company_id == cid)
                    .values(formue_value=Decimal("2500000")),
                    update(SkattemeldingFiling)
                    .where(SkattemeldingFiling.id == fid)
                    .values(status=SkattemeldingStatus.SENDT.value),
                    update(SkattemeldingAttachment)
                    .where(SkattemeldingAttachment.id == aid)
                    .values(filename="vedlegg-etter.pdf"),
                ):
                    await sess_b.execute(stmt)
                await sess_b.commit()

            p2 = await service.prepare(sess_a, company=co_a, year=2025, user=u_a)
            f2 = await service.get_filing(sess_a, company=co_a, filing_id=fid, lock=False)
            a2 = await filings_store.get_attachment(
                sess_a, company=co_a, year=2025, attachment_id=aid
            )
            alist = await filings_store.list_attachments(sess_a, company=co_a, year=2025)

            assert p2.fremfoert_underskudd == Decimal("99000")
            assert p2.raw is not None and p2.raw.year_closed is True
            assert p2.formue_valuations[0].formue_value == Decimal("2500000")
            assert f2.status == SkattemeldingStatus.SENDT.value
            assert a2.filename == "vedlegg-etter.pdf" and alist[0].filename == "vedlegg-etter.pdf"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_skatt_10_enk_formue_and_document_details_recompute_for_andel(tmp_path: Path) -> None:
    """#10: ENK formue, document_details, and findings all match answers.andel_innehaver."""
    enk_g = replace(
        _with_accounts(
            sample_grunnlag(2025),
            AccountFigures(
                "1100",
                "Bygg",
                "balanseverdiForAnleggsmiddel",
                "1105",
                Decimal("0"),
                Decimal("2000000"),
            ),
        ),
        organisation_form="ENK",
    )
    nsp = build(enk_g)
    vals = (
        FormueEntry(
            asset_kind="eiendom",
            label="Driftsbygning",
            book_value=Decimal("2000000"),
            formue_value=Decimal("2000000"),
            kommune_nr="0301",
            gnr_bnr="1/2",
        ),
    )
    default_formue, default_findings = personlig.formue(nsp, valuations=vals)
    assert default_formue.with_discount == 0

    answers_50 = personlig.EnkAnswers(
        naeringstype="annenNaering", kommunenummer="0301", andel_innehaver=Decimal("50")
    )
    pi, _ = personlig.compute_personinntekt(nsp, accounts=enk_g.accounts, answers=answers_50)
    details = personlig.document_details(
        nsp, answers=answers_50, personinntekt=pi, formue_values=default_formue
    )
    assert details.formue_with_discount == Decimal("1000000.00")
    reconciled = personlig.reconcile_formue_findings(
        default_findings, nsp, valuations=vals, andel_innehaver=Decimal("50")
    )
    assert any(
        f.code == "formue_eiendom_fra_register" and "2000000" in f.message for f in reconciled
    )

    ns = "urn:no:skatteetaten:fastsetting:formueinntekt:skattemelding:ekstern:v13"
    draft = envelope.FetchedMelding(
        id="m-1",
        type="skattemeldingPersonlig",
        content=(
            f'<?xml version="1.0" encoding="UTF-8"?><skattemelding xmlns="{ns}">'
            "<partsreferanse>1234567890</partsreferanse><inntektsaar>2025</inntektsaar>"
            "</skattemelding>"
        ).encode(),
    )
    completed, _ = personlig.complete(draft, nsp)
    _assert_skatt_xsd("skattemelding_v13_ekstern.xsd", completed)

    async with _open_db(tmp_path) as db:
        user, co = await _seed_org_user_company(db, form="ENK", name="Ola ENK")
        await _seed_year_and_accounts(db, co, 2025, [("1920", "Bank", AccountType.EIENDEL)])
        db.add(
            FormueValuation(
                company_id=co.id,
                tax_year=2025,
                asset_kind="eiendom",
                label="Bygg",
                book_value=Decimal("2000000"),
                formue_value=Decimal("2000000"),
            )
        )
        await db.commit()
        await db.refresh(co, ["bank_accounts"])
        prep = await service.prepare(db, company=co, year=2025, user=user, enk_answers=answers_50)
        assert prep.formue.with_discount == 2000000


@pytest.mark.asyncio
async def test_skatt_50_apply_prior_year_import_preserves_per_building_j(tmp_path: Path) -> None:
    """#50: Importing unlinked group j preserves existing per-building group j openings."""
    async with _open_db(tmp_path) as db:
        user, co = await _seed_org_user_company(db, form="AS")
        await _seed_year_and_accounts(
            db,
            co,
            2025,
            [("1100", "Bygg", AccountType.EIENDEL), ("1200", "Maskin", AccountType.EIENDEL)],
        )
        bldg = FixedAsset(
            company_id=co.id,
            description="Kontorbygg 1",
            saldogruppe=Saldogruppe.H.value,
            account_number="1100",
            acquired_on=date(2023, 1, 1),
            cost=Decimal("5000000"),
            opening_value=Decimal("5000000"),
            opening_year=2025,
        )
        db.add(bldg)
        await db.flush()
        await anlegg_register.set_openings(
            db,
            company=co,
            year=2025,
            rows=[
                anlegg_register.OpeningInput(
                    Saldogruppe.J.value, Decimal("50000"), "1100", bldg.id
                ),
                anlegg_register.OpeningInput(Saldogruppe.J.value, Decimal("10000"), "1100", None),
            ],
            created_by_user_id=user.id,
        )
        await db.commit()

        imported = prior_import.ImportedSkattemeldingPrior(
            source="xml_upload",
            source_year=2024,
            saldi=(
                prior_import.ImportedSaldoOpening("j", "Teknisk", Decimal("25000")),
                prior_import.ImportedSaldoOpening("d", "Maskin", Decimal("80000")),
            ),
        )
        _, _, saldi_count = await grunnlag_store.apply_prior_year_import(
            db, company=co, year=2025, user_id=user.id, imported=imported
        )
        await db.commit()
        assert saldi_count == 2

        by_key = {
            (o.saldogruppe, o.building_id): o.amount
            for o in await anlegg_register.list_openings(db, company=co)
        }
        assert by_key[(Saldogruppe.J.value, bldg.id)] == Decimal("50000")
        assert by_key[(Saldogruppe.J.value, None)] == Decimal("25000")
        assert by_key[(Saldogruppe.D.value, None)] == Decimal("80000")


@pytest.mark.asyncio
async def test_skatt_69_dedup_nsp_roots_individual_saldi_and_farm_openings(tmp_path: Path) -> None:
    """#69: Deduplicate duplicate nsp roots, keep e-i saldi separate, persist/report farm saldi."""
    req_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?><naeringsspesifikasjon>'
        b"<inntektsaar>2025</inntektsaar><partsreferanse>p-1</partsreferanse>"
        b"<spesifikasjonAvAnleggsmiddel><saldoavskrevetAnleggsmiddel>"
        b"<saldogruppe>d</saldogruppe><inngaaendeVerdi>100000</inngaaendeVerdi>"
        b"</saldoavskrevetAnleggsmiddel></spesifikasjonAvAnleggsmiddel></naeringsspesifikasjon>"
    )
    resp_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?><naeringsspesifikasjon>'
        b"<inntektsaar>2025</inntektsaar><partsreferanse>p-1</partsreferanse>"
        b"<spesifikasjonAvAnleggsmiddel>"
        b"<saldoavskrevetAnleggsmiddel><saldogruppe>d</saldogruppe>"
        b"<utgaaendeVerdi>80000</utgaaendeVerdi></saldoavskrevetAnleggsmiddel>"
        b"<saldoavskrevetAnleggsmiddel><saldogruppe>h</saldogruppe><objektnavn>Bygg A</objektnavn>"
        b"<utgaaendeVerdi>1200000</utgaaendeVerdi></saldoavskrevetAnleggsmiddel>"
        b"<saldoavskrevetAnleggsmiddel><saldogruppe>h</saldogruppe><objektnavn>Bygg B</objektnavn>"
        b"<utgaaendeVerdi>900000</utgaaendeVerdi></saldoavskrevetAnleggsmiddel>"
        b"</spesifikasjonAvAnleggsmiddel>"
        b"<skogbruk><skogOgToemmerkonto>"
        b"<utgaaendeVerdiPaaToemmerkonto>60000</utgaaendeVerdiPaaToemmerkonto>"
        b"</skogOgToemmerkonto></skogbruk>"
        b"<jordbruk><jordbrukskonto>"
        b"<utgaaendeVerdiPaaJordbrukskonto>45000</utgaaendeVerdiPaaJordbrukskonto>"
        b"</jordbrukskonto></jordbruk></naeringsspesifikasjon>"
    )
    parsed = prior_import.parse_prior_year_documents(
        [("req.xml", req_xml), ("resp.xml", resp_xml)], for_year=2026, expected_orgnr=VALID_ORGNR
    )
    d_saldi = [s for s in parsed.saldi if s.saldogruppe == "d"]
    h_saldi = [s for s in parsed.saldi if s.saldogruppe == "h"]
    assert len(d_saldi) == 1 and d_saldi[0].opening_value == Decimal("80000")
    assert len(h_saldi) == 2
    assert {s.opening_value for s in h_saldi} == {Decimal("1200000"), Decimal("900000")}
    assert parsed.toemmerkonto_inngaaende == Decimal("60000")
    assert parsed.jordbrukskonto_inngaaende == Decimal("45000")

    async with _open_db(tmp_path) as db:
        u1, enk_farm = await _seed_org_user_company(
            db, form="ENK", orgnr="910000012", name="Gård ENK", landbruk_enabled=True
        )
        await _seed_year_and_accounts(db, enk_farm, 2026, [("1200", "Maskin", AccountType.EIENDEL)])
        _, notes_2026, _ = await grunnlag_store.apply_prior_year_import(
            db, company=enk_farm, year=2026, user_id=u1.id, imported=parsed
        )
        await db.commit()
        card = await skattekort.get_state(db, company=enk_farm, year=2026)
        assert card.toemmerkonto.inngaaende_saldo == Decimal("60000")
        assert card.jordbrukskonto.inngaaende_saldo == Decimal("45000")
        assert any("landbrukets skattekort" in n for n in notes_2026)

        u2, as_co = await _seed_org_user_company(
            db, form="AS", orgnr="910000020", name="Ikke Gård AS", landbruk_enabled=False
        )
        await _seed_year_and_accounts(db, as_co, 2026, [("1200", "Maskin", AccountType.EIENDEL)])
        _, notes_as, _ = await grunnlag_store.apply_prior_year_import(
            db, company=as_co, year=2026, user_id=u2.id, imported=parsed
        )
        assert any("manuelt under Landbruk" in n for n in notes_as)


def test_skatt_70_gtk_equity_book_result_6000_3895_and_auto_derived_posts() -> None:
    """#70: Equity uses book_result; INGEN aligns 6000/3895; 1295 & farm posts are auto-derived."""
    z, d = Decimal("0"), Decimal

    def _sy(
        key: str,
        grp: Saldogruppe,
        lbl: str,
        aid: int | None,
        rate: Decimal | None,
        op: int,
        dep: int,
        cl: int,
        acq: date | None = None,
        cost: int | None = None,
        life: int | None = None,
    ) -> SaldoYear:
        return SaldoYear(
            key,
            grp,
            lbl,
            aid,
            None,
            rate,
            d(op),
            z,
            z,
            z,
            d(op),
            d(dep),
            z,
            d(dep),
            z,
            z,
            d(cl),
            False,
            (),
            acq,
            None,
            d(cost) if cost else None,
            life,
        )

    saldo_spec = SaldoSpecification(
        company_id=1,
        year=2025,
        start_year=2025,
        rules_from_year=None,
        rates_confirmed=True,
        posted=True,
        saldi=(
            _sy("d", Saldogruppe.D, "Maskiner", None, d("20"), 100000, 20000, 80000),
            _sy(
                "lin-1",
                Saldogruppe.LINEAER,
                "Patent",
                1,
                None,
                50000,
                10000,
                40000,
                date(2024, 1, 1),
                60000,
                6,
            ),
        ),
        gain_loss_account=GainLossYear(d(50000), z, z, d(50000), d(10000), z, d(40000)),
        unposted_years=(),
    )
    enk_g = Grunnlag(
        year=2025,
        start=date(2025, 1, 1),
        end=date(2025, 12, 31),
        organisation_form="ENK",
        year_closed=True,
        has_auditor=False,
        accounts=(
            AccountFigures("3000", "Salg", "salgsinntekt", "3000", z, d(-200000)),
            AccountFigures("3910", "Tømmer", "annenDriftsinntekt", "3910", z, d(-3000)),
            AccountFigures("6000", "Avskrivning", "annenDriftskostnad", "6000", z, d(40000)),
            AccountFigures(
                "1295", "Lin", "balanseverdiForAnleggsmiddel", "1295", d(50000), d(40000)
            ),
            AccountFigures(
                "1920", "Bank", "balanseverdiForOmloepsmiddel", "1920", d(50000), d(223000)
            ),
            AccountFigures("2050", "EK", "egenkapital", "2050", d(-100000), d(-263000)),
        ),
        saldo=saldo_spec,
        toemmerkonto=ToemmerkontoSpec(
            "Skog 1", d(50000), z, d(20), d(50000), d(10000), z, d(40000)
        ),
        jordbrukskonto=JordbrukskontoSpec(
            "Gård 1", "0301", d(30000), z, d(20), d(30000), d(6000), z, d(24000)
        ),
        schema_year=2026,
    )
    nsp = build(enk_g)
    assert nsp.regnskapsplikt == Regnskapsplikt.INGEN
    assert not any(c.type == "annenNegativEndringIEgenkapital" for c in nsp.equity_changes)
    # book_result=163k; +10k (GTK) +(40k-30k) (6000) -3k (omitted 3910) = 180k
    assert nsp.result == Decimal("180000") and nsp.taxable_result == Decimal("196000")

    xml_bytes = xmlwriter.write(
        schema.naeringsspesifikasjon(2026), nsp_document(nsp, partsreferanse=1234567890)
    )
    _assert_skatt_xsd("naeringsspesifikasjon_v7_ekstern.xsd", xml_bytes)
    assert b"<type>1295</type>" not in xml_bytes and b"<type>3910</type>" not in xml_bytes


def test_skatt_71_credit_2500_excluded_debit_2500_asset_and_1895_shares() -> None:
    """#71: Credit 2500 excluded from debt, debit 2500 stays asset, 1895 excluded as SHARES."""
    nsp_c = build(
        _with_accounts(
            sample_grunnlag(2025),
            AccountFigures(
                "1895",
                "Aksjer",
                "balanseverdiForOmloepsmiddel",
                "1895",
                Decimal("0"),
                Decimal("50000"),
            ),
            AccountFigures(
                "2400", "Lev", "kortsiktigGjeld", "2400", Decimal("0"), Decimal("-30000")
            ),
        )
    )
    vc, fc = upersonlig.formue(nsp_c)
    assert vc.debt == 30000 and vc.without_discount == 511000
    assert {"formue_ikke_fradragsberettiget_gjeld_utelatt", "formue_aksjer_utelatt"} <= {
        f.code for f in fc
    }

    base_no_2500 = replace(
        sample_grunnlag(2025),
        accounts=tuple(a for a in sample_grunnlag(2025).accounts if a.code != "2500"),
    )
    nsp_d = build(
        _with_accounts(
            base_no_2500,
            AccountFigures(
                "2500", "Tilgode", "kortsiktigGjeld", "2500", Decimal("0"), Decimal("15000")
            ),
        )
    )
    vd, fd = upersonlig.formue(nsp_d)
    assert vd.without_discount == 511000 + 15000 and vd.debt == 0
    assert "formue_ikke_fradragsberettiget_gjeld_utelatt" not in {f.code for f in fd}


def test_skatt_103_verifisert_i_lov_not_provisional() -> None:
    """#103: verifisertIForskriftEllerVedtak and verifisertILov are non-provisional."""
    empty: frozenset[str] = frozenset()
    assert not codes.Code(
        "x", "a", "a", None, empty, empty, verification_status="verifisertIForskriftEllerVedtak"
    ).is_provisional
    assert not codes.Code(
        "x", "b", "b", None, empty, empty, verification_status="verifisertILov"
    ).is_provisional
    assert codes.Code(
        "x", "c", "c", None, empty, empty, verification_status="foreloepig"
    ).is_provisional
    lov = [
        c for c in codes.codes(2025, codes.TAX_RATES) if c.verification_status == "verifisertILov"
    ]
    assert lov and all(not c.is_provisional for c in lov)


# --- AARSREGNSKAP (#11, #12, #72, #73, #74) ---------------------------------


@pytest.mark.asyncio
async def test_aars_11_fixed_asset_loader_disposal_future_opening_and_goodwill_reset(
    tmp_path: Path,
) -> None:
    """#11: Collective linear disposal subtraction, opening_year<=year guard, goodwill B reset."""
    async with _open_db(tmp_path) as db:
        user, co = await _seed_org_user_company(db, form="AS")
        accts = [("1080", "Goodwill", AccountType.EIENDEL), ("1200", "Maskin", AccountType.EIENDEL)]
        await _seed_year_and_accounts(db, co, 2023, accts, closed=True)
        await _seed_year_and_accounts(db, co, 2024, [], closed=True)
        await _seed_year_and_accounts(db, co, 2025, [], closed=False)
        await _seed_year_and_accounts(db, co, 2026, [], closed=False)
        jrn = Journal(company_id=co.id, journal_id="ANL", description="Anlegg", journal_type="GL")
        db.add(jrn)
        await db.flush()
        tx = Transaction(
            journal_id=jrn.id,
            transaction_id="1",
            financial_year=2023,
            period=12,
            transaction_date=date(2023, 12, 31),
            gl_posting_date=date(2023, 12, 31),
            description="Avskrivning goodwill",
            posted_at=utc_now(),
        )
        db.add(tx)
        await db.flush()
        db.add_all(
            [
                FixedAsset(
                    company_id=co.id,
                    description="CNC-fres",
                    saldogruppe=Saldogruppe.D.value,
                    account_number="1200",
                    acquired_on=date(2024, 1, 1),
                    cost=Decimal("100000"),
                    accounting_depreciation_method="linear_monthly",
                    useful_life_months=60,
                    disposed_on=date(2025, 6, 30),
                    disposal_proceeds=Decimal("40000"),
                ),
                FixedAsset(
                    company_id=co.id,
                    description="Fremtidig",
                    saldogruppe=Saldogruppe.D.value,
                    account_number="1200",
                    acquired_on=date(2025, 12, 1),
                    cost=Decimal("50000"),
                    opening_value=Decimal("50000"),
                    opening_year=2026,
                    accounting_depreciation_method="linear_monthly",
                    useful_life_months=60,
                ),
                FixedAsset(
                    company_id=co.id,
                    description="Gammel GW",
                    saldogruppe=Saldogruppe.B.value,
                    account_number="1080",
                    acquired_on=date(2023, 1, 1),
                    cost=Decimal("50000"),
                    opening_value=Decimal("50000"),
                    opening_year=2024,
                    disposed_on=date(2024, 6, 1),
                    disposal_proceeds=Decimal("80000"),
                ),
                FixedAsset(
                    company_id=co.id,
                    description="Ny GW",
                    saldogruppe=Saldogruppe.B.value,
                    account_number="1080",
                    acquired_on=date(2025, 2, 1),
                    cost=Decimal("100000"),
                ),
                FixedAssetOpening(
                    company_id=co.id,
                    year=2024,
                    saldogruppe=Saldogruppe.D.value,
                    account_number="1200",
                    amount=Decimal("100000"),
                    created_by_user_id=user.id,
                ),
                FixedAssetDepreciation(
                    company_id=co.id,
                    year=2023,
                    saldo_key="b",
                    saldogruppe=Saldogruppe.B.value,
                    account_number="1080",
                    kind=anlegg_saldo.DEPRECIATION,
                    amount=Decimal("10000"),
                    transaction_pk=tx.id,
                ),
            ]
        )
        await db.commit()

        s25 = await _load_fixed_asset_summary(db, co, 2025)
        assert (s25.intangible_opening_cost, s25.intangible_additions) == (0, 100000)
        assert s25.intangible_accumulated_depreciation == 0
        assert (s25.tangible_opening_cost, s25.tangible_disposals) == (200000, 100000)
        s26 = await _load_fixed_asset_summary(db, co, 2026)
        assert s26.tangible_opening_cost == 150000


def _comp_aars(
    co: Company,
    mov: list[LedgerAccountBalance],
    cum: list[LedgerAccountBalance],
    *,
    draft: DraftInput | None = None,
    prior_mov: list[LedgerAccountBalance] | None = None,
    prior_cum: list[LedgerAccountBalance] | None = None,
    fixed_assets: FixedAssetNoteSummary | None = None,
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
        fixed_assets=fixed_assets,
        year_closed=year_closed,
    )


def test_aars_12_pdf_aarsverk_never_scientific_notation() -> None:
    """#12: antall_aarsverk of 10, 20, 100 renders as plain decimals, never 1E+1."""
    co = _aars_company()
    mov, cum = _minimal_aars_balances()
    for val, expected in [("10", "10"), ("20", "20"), ("100", "100"), ("1.50", "1,5")]:
        draft = DraftInput(
            approval_date=date(2026, 5, 1),
            confirming_representative="Kari Nordmann",
            notes={"antall_aarsverk": val},
        )
        comp = _comp_aars(co, mov, cum, draft=draft)
        txt = _pdf_text(render_aarsregnskap_pdf(co, comp))
        assert "E+" not in txt and f"{expected} årsverk" in txt


def test_aars_72_rr0002_prefer_s_over_k_reject_non_nok_and_scale_valoer() -> None:
    """#72: RR-0002 import prefers S over K, rejects non-NOK/unknown valoer, scales T and M."""

    def _rr(typ: str, cur: str, val: str, amt: str) -> bytes:
        return (
            f'<melding dataFormatId="758"><regnskapstype>{typ}</regnskapstype>'
            f"<valuta>{cur}</valuta><valoer>{val}</valoer>"
            f'<salgsinntekter><aarets orid="1340">{amt}</aarets></salgsinntekter></melding>'
        ).encode()

    res = parse_prior_year_uploads(
        [("k.xml", _rr("K", "NOK", "H", "9999999")), ("s.xml", _rr("S", "NOK", "T", "1250"))],
        for_year=2025,
        expected_orgnr=None,
    )
    assert res.prior_year_overrides["salgsinntekt"] == 1_250_000

    res_m = parse_prior_year_uploads(
        [("m.xml", _rr("S", "NOK", "M", "2.5"))], for_year=2025, expected_orgnr=None
    )
    assert res_m.prior_year_overrides["salgsinntekt"] == 2_500_000

    with pytest.raises(InvalidAarsregnskapDataError, match="NOK"):
        parse_prior_year_uploads(
            [("eur.xml", _rr("S", "EUR", "H", "1"))], for_year=2025, expected_orgnr=None
        )
    with pytest.raises(InvalidAarsregnskapDataError, match="valør"):
        parse_prior_year_uploads(
            [("bad.xml", _rr("S", "NOK", "X", "1"))], for_year=2025, expected_orgnr=None
        )


def test_aars_73_payroll_prior_override_disposition_guard_and_csv_closing() -> None:
    """#73: Drop stale payroll_prior on overrides, guard disposition absorption, CSV sluttsaldo."""
    co = _aars_company()
    mov, cum = _minimal_aars_balances()

    mov_no_disp = [m for m in mov if m.account_number != "8960"]
    c_closed = _comp_aars(co, mov_no_disp, cum, year_closed=True)
    assert "disponering_stemmer_ikke" in {f.code for f in c_closed.findings}
    assert c_closed.current_values["disp_annen_egenkapital"] == 0

    c_open = _comp_aars(co, mov_no_disp, cum, year_closed=False)
    assert c_open.current_values["disp_annen_egenkapital"] == 156000

    mov_bad = [
        m if m.account_number != "8960" else replace(m, net=Decimal("155999.00")) for m in mov
    ]
    c_mismatch = _comp_aars(co, mov_bad, cum, year_closed=True)
    assert "disponering_stemmer_ikke" in {f.code for f in c_mismatch.findings}

    c_ovr = _comp_aars(
        co,
        mov,
        cum,
        prior_mov=mov,
        prior_cum=cum,
        draft=DraftInput(prior_year_overrides={"salgsinntekt": 400000, "lonnskostnad": 150000}),
    )
    assert c_ovr.notes.lonn_fjoraarets is None and c_ovr.notes.sum_lonnskostnad_fjoraarets == 150000

    ov = _balances_to_overrides(
        movements=[],
        cumulative=[
            LedgerAccountBalance("1920", "Bank", AccountType.EIENDEL, Decimal("100.40")),
            LedgerAccountBalance("1500", "Kunde", AccountType.EIENDEL, Decimal("100.40")),
            LedgerAccountBalance("2000", "AK", AccountType.EGENKAPITAL, Decimal("-200.80")),
        ],
        account_mapping=None,
    )
    assert ov.get("annen_egenkapital", 0) == 0 and ov["udekket_tap"] == 1
    assert (
        ov["bankinnskudd_kontanter"] + ov["kundefordringer"]
        == ov["selskapskapital"] - ov["udekket_tap"]
    )

    res_nb = _parse_saldobalanse_csv(
        b"Konto;Navn;IB debet;IB kredit;Sluttsaldo debet;Sluttsaldo kredit\n"
        b"1920;Bank;1000;0;5000;0\n2000;AK;0;1000;0;5000\n",
        for_year=2025,
        account_mapping=None,
    )
    assert res_nb.prior_year_overrides["bankinnskudd_kontanter"] == 5000
    assert res_nb.prior_year_overrides["selskapskapital"] == 5000

    res_en = _parse_saldobalanse_csv(
        b"Account;Name;Opening debit;Opening credit;Closing debit;Closing credit\n"
        b"1920;Bank;1000;0;7000;0\n2000;SC;0;1000;0;7000\n",
        for_year=2025,
        account_mapping=None,
    )
    assert res_en.prior_year_overrides["bankinnskudd_kontanter"] == 7000
    assert res_en.prior_year_overrides["selskapskapital"] == 7000


@pytest.mark.asyncio
async def test_aars_74_xsd_bounds_whitespace_cleaning_and_xml_pdf_note_parity(
    tmp_path: Path,
) -> None:
    """#74 (aarsregnskap): Jan 2027 XSD numeric bounds, whitespace cleaning, XML/PDF parity."""
    co = _aars_company()
    mov, cum = _minimal_aars_balances()

    bad = DraftInput(
        approval_date=date(2026, 5, 1),
        confirming_representative="Kari Nordmann",
        notes={"antall_aarsverk": "10000000.01", "laan_til_styret": 1_000_000_000_000_000},
    )
    c_bad = _comp_aars(co, mov, cum, draft=bad)
    bf = [f for f in c_bad.findings if f.code == "noteverdi_utenfor_grense"]
    assert len(bf) == 2 and all(f.severity == Severity.FEIL for f in bf)

    async with _open_db(tmp_path) as db:
        user, db_co = await _seed_org_user_company(db, form="AS")
        await _seed_year_and_accounts(db, db_co, 2025, [])
        await db.commit()
        with pytest.raises(InvalidAarsregnskapDataError, match="9 siffer"):
            await aars_service.upsert_draft(
                db,
                db_co,
                2025,
                user_id=user.id,
                payload={"notes": {"antall_aarsverk": "10000000.01"}},
            )
        with pytest.raises(InvalidAarsregnskapDataError, match="15 siffer"):
            await aars_service.upsert_draft(
                db,
                db_co,
                2025,
                user_id=user.id,
                payload={"notes": {"laan_til_styret": 1_000_000_000_000_000}},
            )

    parity = DraftInput(
        approval_date=date(2026, 5, 1),
        confirming_representative="   \x00  ",
        notes={
            "antall_aarsverk": "2",
            "egne_aksjer_antall": 50,
            "laan_til_styret": 0,
            "laan_rentesats_styret": "4.5",
            "laan_vilkaar_styret": "Innfrielse i 2025",
            "laan_vilkaar_daglig_leder": "   \x07  ",
        },
    )
    fa = FixedAssetNoteSummary(
        tangible_opening_cost=50000,
        tangible_closing_cost=50000,
        tangible_accumulated_depreciation=50000,
        tangible_carrying_value=0,
    )
    c_ok = _comp_aars(co, mov, cum, draft=parity, fixed_assets=fa)
    hoved = render_hovedskjema(co, c_ok)
    under = render_underskjema(c_ok)
    _assert_aars_xsds(hoved, under)
    assert co.name in hoved and "Innfrielse i 2025" in under
    pdf_txt = _pdf_text(render_aarsregnskap_pdf(co, c_ok)).lower()
    assert "egne aksjer" in pdf_txt and "samlede av- og nedskrivninger" in pdf_txt


# --- AKSJONAER (#13, #14, #74, #104, #111) ----------------------------------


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
        {"id": eid, "event_type": etype, "event_date": date(2025, 6, 1), "lines": []}, kw, *nones
    )


def test_aks_13_event_validation_and_replay_bounds() -> None:
    """#13: SPLITT/SPLEIS/FONDSEMISJON/LIKVIDASJON rules, replay bounds, premium check."""
    co, holders = _aks_co(), [_aks_holder(1)]
    cases = [
        (
            _aks_ev(1, "splitt", total_shares=100, lines=[_aks_line(1, shares=80)]),
            "splitt_aksjer_ulik",
        ),
        (
            _aks_ev(2, "spleis", total_shares=50, lines=[_aks_line(1, role="avgiver", shares=40)]),
            "spleis_aksjer_ulik",
        ),
        (
            _aks_ev(
                3,
                "fondsemisjon",
                subtype="nye_aksjer",
                total_shares=50,
                total_amount=Decimal("15000"),
                lines=[_aks_line(1, shares=30)],
            ),
            "fondsemisjon_aksjer_ulik",
        ),
        (
            _aks_ev(
                4, "fondsemisjon", subtype="okning_palydende", total_amount=Decimal("0"), lines=[]
            ),
            "fondsemisjon_belop_null",
        ),
        (
            _aks_ev(
                5,
                "likvidasjon",
                subtype="L",
                total_shares=50,
                lines=[_aks_line(1, role="avgiver", shares=50)],
            ),
            "likvidasjon_sletter_ikke_alle",
        ),
        (
            _aks_ev(
                6, "spleis", total_shares=150, lines=[_aks_line(1, role="avgiver", shares=150)]
            ),
            "slettede_aksjer_overstiger_beholdning",
        ),
        (
            _aks_ev(
                7,
                "kapitalnedsettelse",
                subtype="utbetaling",
                total_amount=Decimal("50000"),
                lines=[_aks_line(1, amount=Decimal("50000"))],
            ),
            "kapitalnedsettelse_overstiger_aksjekapital",
        ),
        (
            _aks_ev(
                8,
                "kapitalforhoyelse_palydende",
                total_amount=Decimal("10000"),
                premium_amount=None,
                lines=[_aks_line(1, amount=Decimal("10000"), paid_in_premium=Decimal("5000"))],
            ),
            "kapitalforhoyelse_overkurs_sum_ulik",
        ),
    ]
    for ev, expected in cases:
        cy = aks_compute.compute_year(
            company=co, year=2025, share_classes=[_aks_sc(events=[ev])], shareholders=holders
        )
        found = {f.code for f in cy.classes[0].findings if f.severity == Severity.FEIL}
        assert expected in found, f"Missing {expected} in {found}"


@pytest.mark.asyncio
async def test_aks_14_locking_prefill_idempotency_and_delete_guards(tmp_path: Path) -> None:
    """#14: import_prefill re-import idempotency and delete/create_event locking guards."""
    async with _open_db(tmp_path) as db:
        _, co = await _seed_org_user_company(db, form="AS")
        await db.commit()
        sc_p = PrefillShareClass(
            "01",
            "Ordinære",
            None,
            2025,
            100,
            Decimal("300"),
            Decimal("30000"),
            Decimal("30000"),
            Decimal("0"),
        )
        sh_p = PrefillShareholder(
            "01",
            "person",
            "Ada Lovelace",
            TENOR_FNR_1,
            None,
            None,
            "Storgata 1",
            "0155",
            "Oslo",
            "NO",
            100,
        )
        parsed = ParsedPrefill(share_classes=(sc_p,), shareholders=(sh_p,))
        assert await aks_service.import_prefill(db, company=co, parsed=parsed) == (1, 1)
        await db.commit()
        assert await aks_service.import_prefill(db, company=co, parsed=parsed) == (1, 1)
        await db.commit()
        assert len((await db.execute(select(ShareClass))).scalars().all()) == 1
        assert len((await db.execute(select(Shareholder))).scalars().all()) == 1
        assert len((await db.execute(select(ShareOpeningHolding))).scalars().all()) == 1

        sc = (await db.execute(select(ShareClass))).scalar_one()
        sh = (await db.execute(select(Shareholder))).scalar_one()

        ev_kw: dict[str, Any] = {
            "company": co,
            "share_class_id": sc.id,
            "event_type": "utbytte",
            "subtype": "Y",
            "event_date": date(2025, 5, 1),
            "total_amount": Decimal("1000"),
        }
        with pytest.raises(ShareholderNotFoundError):
            await aks_service.create_event(
                db, **ev_kw, lines=[EventLineInput(999999, "mottaker", 100, Decimal("1000"))]
            )
        await aks_service.create_event(
            db,
            **ev_kw,
            amount_per_share=Decimal("10"),
            lines=[EventLineInput(sh.id, "mottaker", 100, Decimal("1000"))],
        )
        await db.commit()
        with pytest.raises(ShareClassInUseError):
            await aks_service.delete_share_class(db, company=co, share_class_id=sc.id)
        with pytest.raises(ShareholderInUseError):
            await aks_service.delete_shareholder(db, company=co, shareholder_id=sh.id)


@pytest.mark.asyncio
async def test_aks_74_rf1086_min_length_whitespace_and_prefill_negative_rejection(
    tmp_path: Path,
) -> None:
    """#74 (aksjonaer): Reject negative prefill openings, omit whitespace optional XML fields."""
    neg_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?><Skjema blankettnummer="RF-1086">'
        b"<Selskap-grp-3987><EnhetOrganisasjonsnummer-datadef-18>915 933 149"
        b"</EnhetOrganisasjonsnummer-datadef-18><EnhetNavn-datadef-1>Nordlys AS"
        b"</EnhetNavn-datadef-1></Selskap-grp-3987><Aksjeklasse-grp-3988>"
        b"<AksjeklasseKode-datadef-23539>01</AksjeklasseKode-datadef-23539>"
        b"<AksjerMvAntallFjoraret-datadef-29166>-50</AksjerMvAntallFjoraret-datadef-29166>"
        b"</Aksjeklasse-grp-3988></Skjema>"
    )
    with pytest.raises(InvalidAksjonaerDataError, match="negativt"):
        parse_prefill_documents([("neg.xml", neg_xml)], for_year=2025, expected_orgnr=VALID_ORGNR)

    async with _open_db(tmp_path) as db:
        _, co = await _seed_org_user_company(db, form="AS")
        await db.commit()
        bad = ParsedPrefill(
            share_classes=(
                PrefillShareClass(
                    "01",
                    "A",
                    None,
                    2025,
                    -1,
                    Decimal("10"),
                    Decimal("100"),
                    Decimal("100"),
                    Decimal("0"),
                ),
            ),
            shareholders=(),
        )
        with pytest.raises(InvalidAksjonaerDataError, match="negative"):
            await aks_service.import_prefill(db, company=co, parsed=bad)

    co = _aks_co(address_line="  \x07 ", postal_code="   ", city="  ", email=" ", phone=" ")
    holder = _aks_holder(1, address="   ", postal_code=" \t ", city="  \x0b ")
    cy = aks_compute.compute_year(
        company=co, year=2025, share_classes=[_aks_sc(isin="   ")], shareholders=[holder]
    )
    built = aks_xmlwriter.build_filing_xml(cy.classes[0], co)
    _assert_aks_xsds(built.hovedskjema_xml, built.underskjemaer)


def test_aks_104_subtype_normalization_and_own_shares_dividend_block() -> None:
    """#104: Subtypes normalized case-insensitively; UTBYTTE on own shares emits blocking FEIL."""
    co = _aks_co()
    own = _aks_holder(
        2,
        kind="selskap",
        name="Nordlys AS (egne)",
        national_id=None,
        orgnr=VALID_ORGNR,
        is_own_shares=True,
    )
    holders = [_aks_holder(1), own]

    sc_pad = _aks_sc(
        events=[
            _aks_ev(
                1,
                "fondsemisjon",
                subtype=" Nye_Aksjer ",
                event_date=date(2025, 3, 1),
                total_shares=50,
                total_amount=Decimal("15000"),
                par_value_after=Decimal("300"),
                lines=[_aks_line(1, shares=50, amount=Decimal("15000"))],
            ),
            _aks_ev(
                2,
                "utbytte",
                subtype=" y ",
                event_date=date(2025, 6, 1),
                total_amount=Decimal("15000"),
                amount_per_share=Decimal("100"),
                lines=[_aks_line(1, shares=150, amount=Decimal("15000"))],
            ),
        ]
    )
    cy = aks_compute.compute_year(
        company=co, year=2025, share_classes=[sc_pad], shareholders=holders
    )
    cls_res = cy.classes[0]
    assert not any(f.severity == Severity.FEIL for f in cls_res.findings), cls_res.findings
    assert cls_res.closing.shares == 150 and cls_res.closing.share_capital == Decimal("45000")
    built = aks_xmlwriter.build_filing_xml(cls_res, co)
    _assert_aks_xsds(built.hovedskjema_xml, built.underskjemaer)

    sc_own = _aks_sc(
        opening_holdings=[
            SimpleNamespace(shareholder_id=1, shares=80),
            SimpleNamespace(shareholder_id=2, shares=20),
        ],
        events=[
            _aks_ev(
                3,
                "utbytte",
                subtype="Y",
                total_amount=Decimal("10000"),
                amount_per_share=Decimal("100"),
                lines=[
                    _aks_line(1, shares=80, amount=Decimal("8000")),
                    _aks_line(2, shares=20, amount=Decimal("2000")),
                ],
            )
        ],
    )
    cy_own = aks_compute.compute_year(
        company=co, year=2025, share_classes=[sc_own], shareholders=holders
    )
    assert any(
        f.code == "utbytte_egne_aksjer" and f.severity == Severity.FEIL
        for f in cy_own.classes[0].findings
    )


def test_aks_111_dead_assign_event_timestamps_removed() -> None:
    """#111: Dead _assign_event_timestamps helper is deleted."""
    assert not hasattr(aks_compute, "_assign_event_timestamps")
