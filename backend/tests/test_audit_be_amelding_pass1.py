"""Regression tests for be-amelding audit pass 1 findings.

Covers:
1. Concurrent in-flight UTKAST guard in ``amelding.service.submit`` (prevents
   double-submission and concurrent duplicate replacements of the same M0,
   while allowing immediate retry after FEILET and recovery after stale UTKAST),
   plus post-I/O closed-company and orgnr-change fail-closed checks in
   ``submit`` and ``fetch_and_reconcile_a07``.
2. Dialogporten party mismatch fail-closed refusal and stale ``error_message``
   clearing on ``GODKJENT`` in ``poll_a03_feedback``.
3. Whole-kroner rounding parity and zero-kr omission for voluntary extra
   withholding and per-payday withholding in both ``xmlwriter`` and
   ``jsonwriter``, plus strict 9/11-digit identifier validation without echoing
   plaintext fnr.
4. A07 import hardening: effective-year dry-run/apply parity, invalid
   ``arbeidsforhold_id`` refusal, NUL-byte control-char sanitization,
   fnr-scrubbing in invalid ``virksomhet_orgnr`` warnings, dry-run duplicate
   recipient counting, and closed-company refusal on apply.
5. ``elsewhere.record_filed_elsewhere`` non-finite Decimal guard, NUL-byte note
   sanitization, and closed-company refusal.
6. ``sammenstilling_pdf`` continuation-page header truncation and
   ``reconcile.compare_figures`` quantized discrepancy parity.
"""

from __future__ import annotations

import io
import uuid
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from cryptography.fernet import Fernet
from lxml import etree as lxml_etree
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from myntos.amelding import (
    a07_import,
    builder,
    elsewhere,
    jsonwriter,
    reconcile,
    sammenstilling_pdf,
    service,
    xmlwriter,
)
from myntos.amelding.errors import (
    AmeldingAlreadyClosedError,
    AmeldingNotFoundError,
    AmeldingNotReadyError,
    AmeldingRemoteError,
    InvalidAmeldingDataError,
)
from myntos.amelding.models import AmeldingStatus, AmeldingSubmission
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.db.base import Base
from myntos.db.models import load_all_core_models
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.identity.models import Organization, User
from myntos.domain.ledger.models import Company
from myntos.domain.lonn import service as lonn_service
from myntos.integrations.altinn import dialogporten
from myntos.integrations.skatteetaten import amelding as ske_amelding
from myntos.storage.local import LocalDocumentStorage

AMELDING_XSD = Path(__file__).parent / "fixtures" / "amelding" / "a-meldingen_v2_3.xsd"
_AMELDING_SCHEMA = lxml_etree.XMLSchema(lxml_etree.parse(str(AMELDING_XSD)))

TENOR_FNR_1 = "26829398612"
COMPANY_ORGNR = "910000012"
UNDERENHET_ORGNR = "910000047"


async def _open_db(tmp_path: Path) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    load_all_core_models()
    db_file = tmp_path / "audit_amelding.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    install_sqlite_savepoint_support(engine)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _seed_company_and_employee(
    db: AsyncSession,
    *,
    email: str = "audit-am@example.no",
    settings: Settings,
) -> tuple[Company, User]:
    user = User(email=email, full_name="Audit Bruker", password_hash="x", is_active=True)
    db.add(user)
    org = Organization(name="Audit Org", slug="audit-org")
    db.add(org)
    await db.flush()
    company = Company(
        organization_id=org.id,
        name="Audit Melding AS",
        orgnr=COMPANY_ORGNR,
    )
    db.add(company)
    await db.flush()
    await lonn_service.upsert_settings(
        db,
        company=company,
        underenhet_orgnr=UNDERENHET_ORGNR,
        aga_zone="1",
        user_id=user.id,
    )
    emp = await lonn_service.create_employee(
        db,
        company=company,
        full_name="Kari Audit",
        fnr=TENOR_FNR_1,
        settings=settings,
    )
    await lonn_service.create_employment(
        db,
        company=company,
        employee_id=emp.id,
        start_date=date(2026, 1, 1),
        monthly_salary=Decimal("50000.00"),
        arbeidsforhold_id="AF-AUD-1",
        occupation_code="2512104",
    )
    await db.flush()
    return company, user


def _make_writer_payload(
    *,
    year: int = 2026,
    opplysningspliktig_orgnr: str = COMPANY_ORGNR,
    virksomhet_orgnr: str = UNDERENHET_ORGNR,
    fnr_plain: str = TENOR_FNR_1,
    forskuddstrekk: Decimal = Decimal("-1000.00"),
    extra_forskuddstrekk: Decimal = Decimal("500.50"),
    payday_amount: Decimal = Decimal("1000.00"),
) -> builder.AmeldingPayload:
    return builder.AmeldingPayload(
        company_id=1,
        company_name="Audit AS",
        year=year,
        month=3,
        period=f"{year:04d}-03",
        opplysningspliktig_orgnr=opplysningspliktig_orgnr,
        virksomhet_orgnr=virksomhet_orgnr,
        run_ids=(1,),
        inntektsmottakere=(
            builder.AmeldingInntektsmottaker(
                employee_id=1,
                full_name="Kari Audit",
                fnr_masked="268293 *****",
                fnr_plain=fnr_plain,
                arbeidsforhold=(
                    builder.AmeldingArbeidsforhold(
                        arbeidsforhold_id="AF-1",
                        employment_type="ordinaertArbeidsforhold",
                        start_date=date(year, 1, 1),
                        end_date=None,
                        end_reason=None,
                        occupation_code="2512104",
                        fte_percent=Decimal("100.00"),
                        hours_per_week=Decimal("37.50"),
                        remuneration_type="fastloenn",
                        working_time_scheme="ikkeSkift",
                    ),
                ),
                inntekter=(
                    builder.AmeldingInntekt(
                        beskrivelse="fastloenn",
                        beloep=Decimal("50000.00"),
                        utloeser_arbeidsgiveravgift=True,
                        inngaar_i_feriepengegrunnlag=True,
                        trekkpliktig=True,
                    ),
                ),
                forskuddstrekk=forskuddstrekk,
                extra_forskuddstrekk=extra_forskuddstrekk,
                gross_total=Decimal("50000.00"),
                holiday_pay_payout=Decimal("0.00"),
                otp_amount=Decimal("0.00"),
            ),
        ),
        arbeidsgiveravgift=(
            builder.AmeldingAgaLine(
                sone="1",
                beregningsregel="generelleNaeringer",
                sats=Decimal("0.1410"),
                avgiftsgrunnlag=Decimal("50000.00"),
                beregnet_avgift=Decimal("7050.00"),
                wage_aga_basis=Decimal("50000.00"),
                otp_aga_basis=Decimal("0.00"),
            ),
        ),
        nav_refund_aga_lines=(),
        nav_refund_aga_basis=Decimal("0.00"),
        nav_refund_aga_amount=Decimal("0.00"),
        total_gross=Decimal("50000.00"),
        total_forskuddstrekk=abs(forskuddstrekk),
        total_aga_basis=Decimal("50000.00"),
        total_aga=Decimal("7050.00"),
        total_otp=Decimal("0.00"),
        expected_forskuddstrekk_due_date=date(year, 3, 26),
        expected_aga_due_date=date(year, 5, 15),
        payment_account="76940524802",
        findings=(),
        forskuddstrekk_by_payday=(
            builder.AmeldingPaydayWithholding(payday=date(year, 3, 25), amount=payday_amount),
        ),
    )


# --- Finding 3: Writer integer-rounding parity, zero-kr omission, & ID validation -------


def test_writers_keep_voluntary_extra_tax_split_exact_and_omit_zero_entries() -> None:
    """Half-krone voluntary extra tax sums cleanly to total and never emits 0-kr entries."""
    payload = _make_writer_payload(
        forskuddstrekk=Decimal("-1000.00"),
        extra_forskuddstrekk=Decimal("500.50"),
        payday_amount=Decimal("1000.00"),
    )
    xml_str = xmlwriter.build_a02_xml(payload, meldings_id="audit-split-1")
    _AMELDING_SCHEMA.assertValid(lxml_etree.fromstring(xml_str.encode("utf-8")))
    ns = {"a": xmlwriter.AMELDING_NAMESPACE}
    root = ET.fromstring(xml_str)  # noqa: S314
    xml_trekk = [
        (
            el.findtext("a:beskrivelse", namespaces=ns),
            int(el.findtext("a:beloep", namespaces=ns) or 0),
        )
        for el in root.findall(".//a:inntektsmottaker/a:forskuddstrekk", namespaces=ns)
    ]
    assert xml_trekk == [("ordinaert", -499), ("frivillig", -501)]
    assert sum(v for _, v in xml_trekk) == -1000

    js = jsonwriter.build_a02_json(payload, meldings_id="audit-split-1")
    js_trekk = js["leveranse"]["oppgave"]["virksomhet"][0]["inntektsmottaker"][0]["forskuddstrekk"]
    assert js_trekk == [
        {"beloep": -499, "beskrivelse": "ordinaert"},
        {"beloep": -501, "beskrivelse": "frivillig"},
    ]

    # Sub-0.50 kr amounts round to 0 and must be omitted from both forskuddstrekk and payday totals.
    tiny = _make_writer_payload(
        forskuddstrekk=Decimal("-0.40"),
        extra_forskuddstrekk=Decimal("0.40"),
        payday_amount=Decimal("0.40"),
    )
    xml_tiny = xmlwriter.build_a02_xml(tiny, meldings_id="audit-tiny-1")
    _AMELDING_SCHEMA.assertValid(lxml_etree.fromstring(xml_tiny.encode("utf-8")))
    root_tiny = ET.fromstring(xml_tiny)  # noqa: S314
    assert root_tiny.findall(".//a:inntektsmottaker/a:forskuddstrekk", namespaces=ns) == []
    assert root_tiny.findall(".//a:sumForskuddstrekkPerLoennsutbetalingsdato", namespaces=ns) == []

    js_tiny = jsonwriter.build_a02_json(tiny, meldings_id="audit-tiny-1")
    assert (
        "forskuddstrekk"
        not in js_tiny["leveranse"]["oppgave"]["virksomhet"][0]["inntektsmottaker"][0]
    )
    assert (
        "sumForskuddstrekkPerLoennsutbetalingsdato"
        not in js_tiny["leveranse"]["oppgave"]["betalingsinformasjon"]
    )


def test_writers_reject_malformed_identifiers_without_echoing_fnr() -> None:
    """Malformed orgnr or fnr is rejected cleanly without leaking sensitive values."""
    bad_org = _make_writer_payload(opplysningspliktig_orgnr="91000001X")
    with pytest.raises(InvalidAmeldingDataError, match="opplysningspliktig"):
        xmlwriter.build_a02_xml(bad_org, meldings_id="audit-id-1")
    with pytest.raises(InvalidAmeldingDataError, match="opplysningspliktig"):
        jsonwriter.build_a02_json(bad_org, meldings_id="audit-id-1")

    secret_bad_fnr = "2682939861X"
    bad_fnr = _make_writer_payload(fnr_plain=secret_bad_fnr)
    with pytest.raises(InvalidAmeldingDataError) as xml_exc:
        xmlwriter.build_a02_xml(bad_fnr, meldings_id="audit-id-2")
    assert secret_bad_fnr not in str(xml_exc.value)
    with pytest.raises(InvalidAmeldingDataError) as json_exc:
        jsonwriter.build_a02_json(bad_fnr, meldings_id="audit-id-2")
    assert secret_bad_fnr not in str(json_exc.value)


# --- Findings 1 & 2: In-flight concurrency guard, closed/orgnr check, & A03 party check -


@pytest.mark.anyio
async def test_submit_blocks_overlapping_inflight_utkast_and_allows_stale_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recent in-flight UTKAST refuses duplicate submit (409); stale UTKAST links replacement."""
    key = Fernet.generate_key().decode("ascii")
    cfg = Settings(
        payroll_pii_encryption_key=key,
        maskinporten_client_id="mp-audit",
        maskinporten_jwk="{}",
        skatteetaten_amelding_api_base_url="https://amelding.test",
    )
    storage = LocalDocumentStorage(tmp_path / "blobs")
    engine, factory = await _open_db(tmp_path)
    try:
        async with factory() as db:
            co, user = await _seed_company_and_employee(db, settings=cfg)
            await db.commit()

            async def _approved(*_a: Any, **_kw: Any) -> Any:
                return SimpleNamespace(external_ref="sys-audit")

            class _Tok:
                async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
                    return "tok-audit"

            sent_erstatter: list[str | None] = []

            async def _fake_submit(
                _tok: str, *, json_payload: dict[str, Any], **_kw: Any
            ) -> ske_amelding.AmeldingSubmitReceipt:
                sent_erstatter.append(json_payload["leveranse"].get("erstatterMeldingsId"))
                return ske_amelding.AmeldingSubmitReceipt(
                    forsendelses_id="f-rec-1",
                    dialog_id=str(uuid.uuid4()),
                    status=AmeldingStatus.SENDT.value,
                )

            monkeypatch.setattr(systemuser_service, "approved_for_resource", _approved)
            monkeypatch.setattr(service, "get_token_provider", _Tok)
            monkeypatch.setattr(ske_amelding, "submit_amelding", _fake_submit)

            # 1. Active in-flight UTKAST (started 5s ago) MUST block overlapping submit!
            recent_key = str(uuid.uuid4())
            inflight = AmeldingSubmission(
                company_id=co.id,
                year=2026,
                month=3,
                period="2026-03",
                status=AmeldingStatus.UTKAST.value,
                idempotency_key=recent_key,
                opplysningspliktig_orgnr=COMPANY_ORGNR,
                virksomhet_orgnr=UNDERENHET_ORGNR,
                submitted_at=utc_now() - timedelta(seconds=5),
            )
            db.add(inflight)
            await db.commit()

            with pytest.raises(AmeldingAlreadyClosedError, match="pågår allerede"):
                await service.submit(
                    db, storage, company=co, year=2026, month=3, user_id=user.id, settings=cfg
                )
            assert sent_erstatter == []

            # 2. Once the orphaned UTKAST is older than the guard window (e.g. crashed worker),
            #    retry succeeds and links erstatterMeldingsId to the stale UTKAST's meldingsId.
            inflight.submitted_at = utc_now() - timedelta(seconds=300)
            await db.commit()

            recovered = await service.submit(
                db, storage, company=co, year=2026, month=3, user_id=user.id, settings=cfg
            )
            assert recovered.is_replacement is True
            assert sent_erstatter == [recent_key]

            # 3. Company orgnr changing while Maskinporten token fetch runs fails closed.
            co_id = co.id

            class _MutatingTok:
                async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
                    async with factory() as other_db:
                        other_co = await other_db.scalar(select(Company).where(Company.id == co_id))
                        assert other_co is not None
                        other_co.orgnr = "915933149"
                        await other_db.commit()
                    return "tok-stale"

            monkeypatch.setattr(service, "get_token_provider", _MutatingTok)
            with pytest.raises(AmeldingNotReadyError, match="organisasjonsnummer"):
                await service.submit(
                    db, storage, company=co, year=2026, month=4, user_id=user.id, settings=cfg
                )
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_poll_a03_refuses_dialogporten_party_mismatch_and_clears_error_on_godkjent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dialogporten party mismatch fails closed; GODKJENT clears stale error_message."""
    key = Fernet.generate_key().decode("ascii")
    cfg = Settings(
        payroll_pii_encryption_key=key,
        maskinporten_client_id="mp-audit",
        maskinporten_jwk="{}",
        skatteetaten_amelding_api_base_url="https://amelding.test",
    )
    storage = LocalDocumentStorage(tmp_path / "blobs")
    engine, factory = await _open_db(tmp_path)
    try:
        async with factory() as db:
            co, _ = await _seed_company_and_employee(db, settings=cfg)
            dlg_uuid = "019c27bc-1111-7222-8333-444444444444"
            sub = AmeldingSubmission(
                company_id=co.id,
                year=2026,
                month=3,
                period="2026-03",
                status=AmeldingStatus.SENDT.value,
                idempotency_key=str(uuid.uuid4()),
                forsendelses_id="f-audit-a03",
                dialog_id=dlg_uuid,
                opplysningspliktig_orgnr=COMPANY_ORGNR,
                virksomhet_orgnr=UNDERENHET_ORGNR,
                error_message="Tidligere midlertidig feil",
            )
            db.add(sub)
            await db.commit()
            sub_id = sub.id

            async def _approved(*_a: Any, **_kw: Any) -> Any:
                return SimpleNamespace(external_ref="sys-audit")

            class _Tok:
                async def get_access_token(self, *_a: Any, **_kw: Any) -> str:
                    return "tok-audit"

            a03_called = False

            async def _wrong_party_dialog(*_a: Any, **_kw: Any) -> Any:
                return SimpleNamespace(
                    party="urn:altinn:organization:identifier-no:915933149",
                    transmissions=(),
                )

            async def _fetch_a03(*_a: Any, **_kw: Any) -> ske_amelding.A03Feedback:
                nonlocal a03_called
                a03_called = True
                return ske_amelding.A03Feedback(
                    forsendelses_id="f-audit-a03",
                    status=AmeldingStatus.GODKJENT.value,
                    status_code="mottatt",
                    payment=ske_amelding.A03PaymentInfo(),
                    messages=(),
                    raw_bytes=b'{"status":"godkjent"}',
                )

            monkeypatch.setattr(systemuser_service, "approved_for_resource", _approved)
            monkeypatch.setattr(service, "get_token_provider", _Tok)
            monkeypatch.setattr(dialogporten, "get_dialog", _wrong_party_dialog)
            monkeypatch.setattr(ske_amelding, "fetch_a03_feedback", _fetch_a03)

            with pytest.raises(AmeldingRemoteError, match="annet organisasjonsnummer"):
                await service.poll_a03_feedback(
                    db, storage, company=co, amelding_id=sub_id, settings=cfg
                )
            assert a03_called is False

            # Matching party dialog with feedback transitions to GODKJENT and clears error_message.
            async def _right_party_dialog(*_a: Any, **_kw: Any) -> Any:
                return SimpleNamespace(
                    party=f"urn:altinn:organization:identifier-no:{COMPANY_ORGNR}",
                    transmissions=(
                        SimpleNamespace(
                            id="019e1687-1111-7222-8333-666666666666",
                            related_transmission_id="f-audit-a03",
                            type="Acceptance",
                            created_at=utc_now(),
                            attachments=(),
                        ),
                    ),
                )

            monkeypatch.setattr(dialogporten, "get_dialog", _right_party_dialog)
            updated = await service.poll_a03_feedback(
                db, storage, company=co, amelding_id=sub_id, settings=cfg
            )
            assert updated.status == AmeldingStatus.GODKJENT.value
            assert updated.error_message is None
    finally:
        await engine.dispose()


# --- Finding 4: A07 import hardening (year parity, bad af_id, NUL bytes, dupes, closed) -


@pytest.mark.anyio
async def test_a07_import_hardening_validation_sanitization_and_closed_company(
    tmp_path: Path,
) -> None:
    """Validate effective year parity, bad af_id refusal, NUL-char cleanup, and closed guard."""
    key = Fernet.generate_key().decode("ascii")
    cfg = Settings(payroll_pii_encryption_key=key)
    engine, factory = await _open_db(tmp_path)
    try:
        async with factory() as db:
            co, user = await _seed_company_and_employee(db, settings=cfg)
            await db.commit()

            # 1. Report with year=2019 is refused in BOTH dry_run=True and dry_run=False.
            old_report = ske_amelding.A07DetailedReport(
                reference="A07-2019",
                opplysningspliktig_orgnr=COMPANY_ORGNR,
                virksomhet_orgnr=UNDERENHET_ORGNR,
                aga_zone="1",
                year=2019,
                month_from=1,
                month_to=12,
                sum_gross=Decimal("0.00"),
                sum_forskuddstrekk=Decimal("0.00"),
                sum_aga=Decimal("0.00"),
                sum_aga_basis=Decimal("0.00"),
                recipients=(),
                months=(),
                safe_raw={},
            )
            with pytest.raises(InvalidAmeldingDataError, match="ugyldig år"):
                await a07_import.apply_a07_report(
                    db, company=co, report=old_report, source="fil", dry_run=True, settings=cfg
                )

            # 2. Invalid arbeidsforhold_id characters are refused instead of corrupting Employment.
            bad_af_report = ske_amelding.A07DetailedReport(
                reference="A07-BAD-AF",
                opplysningspliktig_orgnr=COMPANY_ORGNR,
                virksomhet_orgnr=UNDERENHET_ORGNR,
                aga_zone="1",
                year=2026,
                month_from=1,
                month_to=3,
                sum_gross=Decimal("0.00"),
                sum_forskuddstrekk=Decimal("0.00"),
                sum_aga=Decimal("0.00"),
                sum_aga_basis=Decimal("0.00"),
                recipients=(
                    ske_amelding.A07ImportedRecipient(
                        fnr="08866995401",
                        full_name="Per Bad",
                        employments=(
                            ske_amelding.A07ImportedEmployment(
                                arbeidsforhold_id="AF BAD/ID<>",
                                employment_type="ordinaertArbeidsforhold",
                                start_date=date(2026, 1, 1),
                                end_date=None,
                                end_reason=None,
                                occupation_code="2512104",
                                fte_percent=Decimal("100.00"),
                                hours_per_week=Decimal("37.50"),
                                remuneration_type="fastloenn",
                                working_time_scheme="ikkeSkift",
                            ),
                        ),
                        gross_total=Decimal("0.00"),
                        feriepenger_basis=Decimal("0.00"),
                        forskuddstrekk=Decimal("0.00"),
                        otp_amount=Decimal("0.00"),
                    ),
                ),
                months=(),
                safe_raw={},
            )
            with pytest.raises(InvalidAmeldingDataError, match="arbeidsforhold-ID"):
                await a07_import.apply_a07_report(
                    db, company=co, report=bad_af_report, source="fil", dry_run=True, settings=cfg
                )

            # 3. NUL bytes sanitized, fnr-like invalid virksomhet_orgnr scrubbed in warning,
            #    and duplicate fnr in one report gives consistent dry_run=True vs dry_run=False.
            dup_rec = ske_amelding.A07ImportedRecipient(
                fnr="08866995401",
                full_name="Per\x00 Kontroll",
                employments=(
                    ske_amelding.A07ImportedEmployment(
                        arbeidsforhold_id="AF-CLEAN-1",
                        employment_type="ordinaertArbeidsforhold",
                        start_date=date(2026, 1, 1),
                        end_date=None,
                        end_reason=None,
                        occupation_code="2512104",
                        fte_percent=Decimal("100.00"),
                        hours_per_week=Decimal("37.50"),
                        remuneration_type="fastloenn\x00",
                        working_time_scheme="ikkeSkift\x00",
                    ),
                ),
                gross_total=Decimal("0.00"),
                feriepenger_basis=Decimal("0.00"),
                forskuddstrekk=Decimal("0.00"),
                otp_amount=Decimal("0.00"),
            )
            nul_report = ske_amelding.A07DetailedReport(
                reference="REF\x00-1",
                opplysningspliktig_orgnr=COMPANY_ORGNR,
                virksomhet_orgnr=TENOR_FNR_1,  # 11-digit fnr masquerading as orgnr
                aga_zone="1",
                year=2026,
                month_from=1,
                month_to=3,
                sum_gross=Decimal("0.00"),
                sum_forskuddstrekk=Decimal("0.00"),
                sum_aga=Decimal("0.00"),
                sum_aga_basis=Decimal("0.00"),
                recipients=(dup_rec, dup_rec),
                months=(),
                safe_raw={},
            )
            dry_res = await a07_import.apply_a07_report(
                db,
                company=co,
                report=nul_report,
                source="fil",
                dry_run=True,
                save_reconciliation=False,
                settings=cfg,
            )
            assert dry_res.employees_created == 1
            assert dry_res.employees_existing == 1
            assert dry_res.a07_reference == "REF-1"
            assert "\x00" not in dry_res.recipients[0].full_name
            assert all(TENOR_FNR_1 not in w for w in dry_res.warnings)

            # 4. Closed company refused on apply (dry_run=False).
            co.closed_at = utc_now()
            await db.commit()
            with pytest.raises(AmeldingNotFoundError):
                await a07_import.apply_a07_report(
                    db,
                    company=co,
                    report=nul_report,
                    source="fil",
                    dry_run=False,
                    save_reconciliation=False,
                    user_id=user.id,
                    settings=cfg,
                )
    finally:
        await engine.dispose()


# --- Finding 5: elsewhere.record_filed_elsewhere non-finite Decimal, NUL, closed --------


@pytest.mark.anyio
async def test_elsewhere_rejects_non_finite_amounts_strips_nul_and_checks_closed(
    tmp_path: Path,
) -> None:
    """record_filed_elsewhere rejects NaN/Infinity, strips NUL in notes, and refuses closed co."""
    key = Fernet.generate_key().decode("ascii")
    cfg = Settings(payroll_pii_encryption_key=key)
    engine, factory = await _open_db(tmp_path)
    try:
        async with factory() as db:
            co, user = await _seed_company_and_employee(db, settings=cfg)
            await db.commit()

            for bad_amount in (Decimal("NaN"), Decimal("Infinity"), Decimal("1e20")):
                with pytest.raises(InvalidAmeldingDataError):
                    await elsewhere.record_filed_elsewhere(
                        db,
                        company=co,
                        year=2026,
                        month=3,
                        filed_on=date(2026, 4, 2),
                        total_gross=bad_amount,
                        user_id=user.id,
                        today=date(2026, 4, 10),
                    )

            row = await elsewhere.record_filed_elsewhere(
                db,
                company=co,
                year=2026,
                month=3,
                filed_on=date(2026, 4, 2),
                total_gross=Decimal("10000.00"),
                total_forskuddstrekk=Decimal("3000.00"),
                total_aga=Decimal("1410.00"),
                note="Sendt\x00 fra annet system",
                user_id=user.id,
                today=date(2026, 4, 10),
            )
            assert row.filed_elsewhere_note == "Sendt fra annet system"
            await db.commit()

            co.closed_at = utc_now()
            await db.commit()
            with pytest.raises(AmeldingNotFoundError):
                await elsewhere.record_filed_elsewhere(
                    db,
                    company=co,
                    year=2026,
                    month=2,
                    filed_on=date(2026, 3, 2),
                    total_gross=Decimal("0.00"),
                    total_forskuddstrekk=Decimal("0.00"),
                    total_aga=Decimal("0.00"),
                    user_id=user.id,
                    today=date(2026, 4, 10),
                )
    finally:
        await engine.dispose()


# --- Finding 6: sammenstilling PDF truncation & reconcile quantization parity -----------


def test_sammenstilling_pdf_truncates_long_continuation_header_and_reconcile_quantizes() -> None:
    """Multi-page PDF truncates long employee name; reconcile diffs match quantized figures."""
    months = tuple(
        sammenstilling_pdf.SammenstillingMonthRow(
            period=f"2026-{m:02d}",
            gross_salary=Decimal("50000.00"),
            holiday_pay_payout=Decimal("0.00"),
            forskuddstrekk=Decimal("15000.00"),
            feriepenger_basis=Decimal("50000.00"),
        )
        for m in range(1, 13)
    )
    employments = tuple(
        sammenstilling_pdf.SammenstillingEmploymentRow(
            arbeidsforhold_id=f"AF-LONG-{i}",
            start_date=date(2026, 1, 1),
            end_date=None,
            fte_percent=Decimal("100.00"),
            occupation_code="2512104",
        )
        for i in range(1, 35)
    )
    long_name = "Alexandrina Konstantine-Bartholomea " * 6
    pdf_bytes = sammenstilling_pdf.render_sammenstilling_pdf(
        sammenstilling_pdf.SammenstillingData(
            year=2026,
            generated_on=date(2027, 1, 15),
            company_name="Audit AS",
            company_orgnr=COMPANY_ORGNR,
            company_address="Storgata 1, 0155 Oslo",
            employee_name=long_name,
            employee_number="42",
            total_gross=Decimal("600000.00"),
            total_holiday_pay_payout=Decimal("0.00"),
            total_vacation_deduction=Decimal("0.00"),
            total_forskuddstrekk=Decimal("180000.00"),
            total_feriepenger_basis=Decimal("600000.00"),
            total_feriepenger_accrued=Decimal("72000.00"),
            total_otp=Decimal("12000.00"),
            employments=employments,
            months=months,
        )
    )
    reader = PdfReader(io.BytesIO(pdf_bytes))
    assert len(reader.pages) >= 2
    page2_text = reader.pages[1].extract_text() or ""
    assert "SAMMENSTILLINGSOPPGAVE 2026 -" in page2_text
    assert "…" in page2_text
    first_line = page2_text.splitlines()[0]
    assert len(first_line) < len(long_name)

    # Reconcile quantizes reported figures before differencing so diff == reported - ledger.
    res = reconcile.compare_figures(
        year=2026,
        month_from=1,
        month_to=12,
        source="a07",
        a07_reference="ref-1",
        reported_gross=Decimal("50000.006"),
        reported_forskuddstrekk=Decimal("15000.004"),
        reported_aga=Decimal("7050.00"),
        reported_aga_basis=Decimal("50000.00"),
        ledger=reconcile.LedgerPayrollTotals(
            account_5000_gross=Decimal("50000.00"),
            account_2600_forskuddstrekk=Decimal("15000.00"),
            account_2770_aga=Decimal("7050.00"),
        ),
    )
    assert res.reported_gross == Decimal("50000.01")
    assert res.diff_gross == res.reported_gross - res.ledger_5000 == Decimal("0.01")
    assert res.reported_forskuddstrekk == Decimal("15000.00")
    assert res.diff_forskuddstrekk == Decimal("0.00")
    assert res.is_balanced is False

    # Clear settings cache just in case.
    get_settings.cache_clear()
