"""Pass 3 deep-audit regression tests for ``be-mva`` (MVA + Frister).

Verifies concrete fixes across:
- Fail-closed allowlist for Skatteetaten MVA validation verdicts
  (``melding.Valideringsresultat.blocks_submission``)
- Unsubmitted Altinn instances with only ``valideringsresultat`` never promoted
  to ``sendt`` or settled onto 2740 (``mva_feedback.persist_polled_feedback``)
- ``mva_helpers.resolve_locked_mva_target`` rejecting submissions whose second
  melding ``valid_from`` moved past the validated term
- ``settlement.post_settlement_for_filing`` recovering 2740 settlements for
  filed ordinary returns after the company later switched to ``omvendtAvgiftsplikt``
- ``mva_lookups._local_submission_status_fallback`` never flagging unregistered
  businesses or private individuals as ``forfalt`` (overdue)
- ``registration.activate_vat_registration`` defaulting ``primaernaering`` from
  ``treMaaneder`` to statutory ``aar`` and normalizing legacy categories
- ``altinn_import.import_mva_xml`` locking ``Company FOR UPDATE`` when writing
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.deps import get_document_storage
from myntos.api.v1 import mva_filing
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.domain.ledger.chart import OUTPUT_VAT_ACCOUNT
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.ledger.posting import ZERO
from myntos.domain.mva import (
    altinn_import,
    melding,
    naering,
    registration,
    settlement,
)
from myntos.domain.mva import service as mva_service
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.errors import FiledLinesWouldMoveError
from myntos.domain.mva.melding import MELDING_NAMESPACE
from myntos.domain.mva.models import FilingStatus, MvaFiling
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.integrations.altinn.instances import DataElement, Instance, InstanceRef
from myntos.integrations.skatteetaten import mva as mva_integration
from myntos.integrations.skatteetaten import mva_lookup
from myntos.storage.base import ObjectNotFoundError
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, write
from tests.test_sec_domain_mva_skatt_wave14 import (
    ORGNR,
    _add_filing,
    _make_company,
    _post_manual_tx,
)
from tests.test_sec_domain_mva_skatt_wave14 import db as db

# --- 1. Fail-closed MVA validation verdict ---------------------------------------


@pytest.mark.parametrize(
    ("status_text", "expected_blocks"),
    [
        ("ingen avvik", False),
        ("  INGEN AVVIK  ", False),
        ("ingen_avvik", False),
        ("avvikende skattemelding", False),
        ("AVVIKENDE_SKATTEMELDING", False),
        ("ugyldig skattemelding", True),
        ("mangelfull skattemelding", True),
        ("UGYLDIG_SKATTEMELDING", True),
        ("MANGELFULL_SKATTEMELDING", True),
        ("feil", True),
        ("avvist", True),
        ("VALIDERINGSFEIL", True),
        ("teknisk feil", True),
    ],
)
def test_parse_validation_blocks_unknown_or_error_verdicts_fail_closed(
    status_text: str,
    expected_blocks: bool,
) -> None:
    """Only documented submittable verdicts allow submission; unknown verdicts fail closed."""
    ns = "no:skatteetaten:fastsetting:avgift:mva:valideringsresultat:v1"
    xml = (
        f'<valideringsresultat xmlns="{ns}">'
        f"<avvikVedMeldingslevering>{status_text}</avvikVedMeldingslevering>"
        "</valideringsresultat>"
    ).encode()
    result = melding.parse_validation(xml)
    assert result.blocks_submission is expected_blocks
    if status_text.strip().lower() != "ingen avvik":
        assert result.has_findings is True
    else:
        assert result.has_findings is False


# --- 2. Unended Altinn instance with only valideringsresultat must not settle -----


def test_fetch_feedback_does_not_promote_unended_instance_with_only_valideringsresultat(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unended Altinn instance with only valideringsresultat stays feilet with no 2740 post."""
    session = register(client, "audit-mva-p3-fb@example.no")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Feedback Guard AS",
            "first_financial_year": 2025,
            "vat_registered": True,
            "vat_registered_from": "2025-01-01",
            "organisation_form": "AS",
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    # Book a 2025 T1 sale so settling onto 2740 would actually post a voucher if triggered.
    sale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2025-02-10",
            "gross_amount": "12500.00",
            "description": "Salg T1",
        },
    )
    assert sale.status_code == 201, sale.text

    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    storage = LocalDocumentStorage(tmp_path / "mva-fb-unended")
    saved_keys: list[str] = []
    orig_save = storage.save

    async def _recording_save(*args: Any, **kwargs: Any) -> str:
        key = await orig_save(*args, **kwargs)
        saved_keys.append(key)
        return key

    monkeypatch.setattr(storage, "save", _recording_save)

    import asyncio

    async def _seed_unsubmitted(status_value: str, guid_suffix: str) -> int:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            built = await mva_service.build_melding(
                db, company, Termin(PeriodType.TO_MAANEDER, 2025, 1)
            )
            filing = MvaFiling(
                company_id=cid,
                year=2025,
                period_type=PeriodType.TO_MAANEDER.value,
                period_index=1,
                category=Meldingskategori.ALMINNELIG.value,
                status=status_value,
                reference=f"ref-unended-{guid_suffix}",
                content_hash=mva_service.content_hash(built),
                fastsatt_merverdiavgift=built.fastsatt_merverdiavgift,
                lines=mva_service.lines_snapshot(built),
                melding_xml=melding.melding_xml(
                    built, reference=f"r-{guid_suffix}", system_version="0.1"
                ).decode(),
                validation_xml=(
                    "<valideringsresultat>"
                    "<avvikVedMeldingslevering>ingen avvik</avvikVedMeldingslevering>"
                    "</valideringsresultat>"
                ),
                validation_status="ingen avvik",
                altinn_instance_id=f"50012345/00000000-0000-0000-0000-00000000000{guid_suffix}",
                error="process/next avvist" if status_value == FilingStatus.FEILET.value else None,
            )
            db.add(filing)
            await db.commit()
            return filing.id

    feilet_id = asyncio.run(_seed_unsubmitted(FilingStatus.FEILET.value, "1"))
    validert_id = asyncio.run(_seed_unsubmitted(FilingStatus.VALIDERT.value, "2"))

    async def _fake_login(*_args: Any, **_kwargs: Any) -> tuple[None, str]:
        return None, "idp-token"

    class _FakeToken:
        value = "altinn-token"

    class _ValidationOnlyUnendedClient:
        async def feedback(
            self, ref: InstanceRef, *, altinn_token: str
        ) -> mva_integration.MvaFeedback:
            el = DataElement(
                id="el-val",
                data_type="valideringsresultat",
                content_type="application/xml",
                size=64,
                filename="valideringsresultat.xml",
            )
            return mva_integration.MvaFeedback(
                instance=Instance(
                    ref=ref,
                    data=(el,),
                    current_task="Task_1",
                    process_ended=False,
                    raw={},
                ),
                documents={
                    "valideringsresultat": (
                        b"<valideringsresultat>"
                        b"<avvikVedMeldingslevering>ugyldig skattemelding"
                        b"</avvikVedMeldingslevering>"
                        b"</valideringsresultat>"
                    )
                },
            )

    monkeypatch.setattr("myntos.api.v1.mva.government_login_for", _fake_login)
    monkeypatch.setattr(
        "myntos.api.v1.mva.exchange_id_porten_token",
        AsyncMock(return_value=_FakeToken()),
    )
    monkeypatch.setattr("myntos.api.v1.mva._client", _ValidationOnlyUnendedClient)

    prev_override = app.dependency_overrides.get(get_document_storage)
    app.dependency_overrides[get_document_storage] = lambda: storage
    try:
        res_feilet = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/innsendinger/{feilet_id}/tilbakemelding",
        )
        assert res_feilet.status_code == 200, res_feilet.text
        assert res_feilet.json()["status"] == FilingStatus.FEILET.value
        assert res_feilet.json()["settlement_voucher_id"] is None
        assert res_feilet.json()["documents"] == []

        res_validert = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/innsendinger/{validert_id}/tilbakemelding",
        )
        assert res_validert.status_code == 200, res_validert.text
        assert res_validert.json()["status"] == FilingStatus.FEILET.value
        assert res_validert.json()["settlement_voucher_id"] is None
        assert res_validert.json()["documents"] == []
    finally:
        if prev_override is not None:
            app.dependency_overrides[get_document_storage] = prev_override
        else:
            app.dependency_overrides.pop(get_document_storage, None)

    # Confirm every pre-uploaded blob was cleaned up and zero MVA settlement vouchers were posted.
    async def _verify_clean() -> None:
        for key in saved_keys:
            with pytest.raises(ObjectNotFoundError):
                await storage.load(key)
        async with sessions() as db:
            mva_txs = list(
                await db.scalars(
                    select(Transaction)
                    .join(Journal, Journal.id == Transaction.journal_id)
                    .where(Journal.company_id == cid, Journal.journal_id == "MVA")
                )
            )
            assert mva_txs == []

    assert len(saved_keys) == 2
    asyncio.run(_verify_clean())

    # Conversely, once Altinn reports kvittering + process_ended=True on the same
    # instance, tilbakemelding reconciles the interrupted filing and settles onto 2740.
    class _KvitteringClient:
        async def feedback(
            self, ref: InstanceRef, *, altinn_token: str
        ) -> mva_integration.MvaFeedback:
            el = DataElement(
                id="el-kvit",
                data_type="kvittering",
                content_type="application/pdf",
                size=16,
                filename="kvittering.pdf",
            )
            return mva_integration.MvaFeedback(
                instance=Instance(
                    ref=ref,
                    data=(el,),
                    current_task=None,
                    process_ended=True,
                    raw={},
                ),
                documents={"kvittering": b"%PDF-1.4\nkvitt\n"},
            )

    monkeypatch.setattr("myntos.api.v1.mva._client", _KvitteringClient)
    app.dependency_overrides[get_document_storage] = lambda: storage
    try:
        res_ok = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/innsendinger/{feilet_id}/tilbakemelding",
        )
        assert res_ok.status_code == 200, res_ok.text
        assert res_ok.json()["status"] == FilingStatus.SENDT.value
        assert res_ok.json()["settlement_voucher_id"] is not None
        assert [d["data_type"] for d in res_ok.json()["documents"]] == ["kvittering"]
    finally:
        if prev_override is not None:
            app.dependency_overrides[get_document_storage] = prev_override
        else:
            app.dependency_overrides.pop(get_document_storage, None)


# --- 3. Second melding valid_from moved past a validated term ---------------------


@pytest.mark.asyncio
async def test_submit_refuses_when_second_naering_valid_from_moved_past_validated_term(
    db: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Advancing second melding valid_from past a validated term blocks submission."""
    company, user = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2025, 1, 1),
        vat_category="primaernaering",
        vat_period_type="aar",
        first_year=2025,
    )
    await naering.set_second(
        db,
        company,
        period_type="toMaaneder",
        valid_from=date(2025, 1, 1),
        account_numbers=["3020"],
    )
    setup = await naering.load(db, company)
    assert setup.second is not None
    termin = setup.second.termin(2025, 1)
    built = await mva_service.build_melding(db, company, termin, setup.second, setup)
    filing = MvaFiling(
        company_id=company.id,
        year=termin.year,
        period_type=termin.period_type.value,
        period_index=termin.index,
        category=setup.second.category.value,
        status=FilingStatus.VALIDERT.value,
        reference=f"ref-vf-{uuid.uuid4().hex[:8]}",
        content_hash=mva_service.content_hash(built),
        fastsatt_merverdiavgift=built.fastsatt_merverdiavgift,
        lines=mva_service.lines_snapshot(built),
        melding_xml=melding.melding_xml(built, reference="r-vf", system_version="0.1").decode(),
        validation_xml=(
            "<valideringsresultat>"
            "<avvikVedMeldingslevering>ingen avvik</avvikVedMeldingslevering>"
            "</valideringsresultat>"
        ),
        validation_status="ingen avvik",
        altinn_instance_id=None,
    )
    db.add(filing)
    await db.commit()

    # Admin moves second melding valid_from past 1. termin 2025 (2025-02-28) before submission.
    await naering.set_second(
        db,
        company,
        period_type="toMaaneder",
        valid_from=date(2025, 5, 1),
        account_numbers=["3020"],
    )
    await db.commit()

    class _FakeToken:
        value = "altinn-tok"

    create_called = False

    class _GuardClient:
        async def create_instance(self, **_kw: Any) -> Any:
            nonlocal create_called
            create_called = True
            raise AssertionError("create_instance must not run for term before valid_from")

    monkeypatch.setattr(
        "myntos.api.v1.mva.exchange_id_porten_token",
        AsyncMock(return_value=_FakeToken()),
    )

    with pytest.raises(FiledLinesWouldMoveError, match=r"begynner 01\.05\.2025"):
        await mva_filing._submit_validated_filing(
            db,
            LocalDocumentStorage(tmp_path / "mva-valid-from"),
            company=company,
            user=user,
            filing=filing,
            current=built,
            termin=termin,
            chosen=setup.second,
            setup=setup,
            orgnr=ORGNR,
            client=_GuardClient(),  # type: ignore[arg-type]
            government_token="idp-tok",
        )
    assert create_called is False


# --- 4. Settlement recovery after switching to omvendtAvgiftsplikt ---------------


@pytest.mark.asyncio
async def test_post_settlement_for_filing_succeeds_after_switch_to_omvendt_avgiftsplikt(
    db: AsyncSession,
) -> None:
    """Recovering 2740 settlement for a filed alminnelig return works after switching to omvendt."""
    company, user = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2025, 1, 1),
        vat_category="alminnelig",
        vat_period_type="toMaaneder",
        first_year=2025,
    )
    await _post_manual_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2025, 2, 10),
        lines=[
            ("1920", Decimal("1250.00"), ZERO, None, None, None),
            ("3000", ZERO, Decimal("1000.00"), "3", ZERO, Decimal("250.00")),
            (OUTPUT_VAT_ACCOUNT, ZERO, Decimal("250.00"), None, None, None),
        ],
    )
    filing = await _add_filing(
        db,
        company,
        year=2025,
        period_type="toMaaneder",
        period_index=1,
        category=Meldingskategori.ALMINNELIG.value,
        status=FilingStatus.SENDT,
        fastsatt=Decimal("250.00"),
        settlement_transaction_pk=None,
    )

    # Company later deregisters and switches main category to omvendtAvgiftsplikt.
    company.vat_registered = False
    company.vat_registered_until = date(2025, 2, 28)
    mva_service.update_settings(company, category=Meldingskategori.OMVENDT_AVGIFTSPLIKT.value)
    await db.flush()

    settled_tx = await settlement.post_settlement_for_filing(
        db, company=company, filing=filing, created_by_user_id=user.id
    )
    assert settled_tx is not None
    assert filing.settlement_transaction_pk == settled_tx.id
    bal_2740 = await mva_service.settlement_account_balance(db, company)
    assert bal_2740 == Decimal("250.00")
    remaining = await settlement.vat_balances(
        db, company, Termin(PeriodType.TO_MAANEDER, 2025, 1), include_settlement=True
    )
    assert remaining.output == ZERO


# --- 5. Local innsendingsstatus fallback must not flag unregistered/private forfalt


def test_local_innsendingsstatus_fallback_never_marks_unregistered_or_private_terms_forfalt(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unregistered businesses and private individuals never show past terms as 'forfalt'."""
    monkeypatch.setattr(mva_lookup, "is_status_configured", lambda _s=None: False)

    session = register(client, "audit-mva-p3-status@example.no")
    org_id = session["memberships"][0]["organization_id"]

    unreg = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000012",
            "name": "Uregistrert AS",
            "first_financial_year": 2025,
            "vat_registered": False,
        },
    )
    assert unreg.status_code == 201, unreg.text
    unreg_id = unreg.json()["id"]

    priv = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": None,
            "name": "Privat Person",
            "address_line": "Privatveien 1",
            "postal_code": "0150",
            "city": "Oslo",
            "first_financial_year": 2025,
            "vat_registered": False,
        },
    )
    assert priv.status_code == 201, priv.text
    priv_id = priv.json()["id"]

    reg = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000020",
            "name": "Registrert AS",
            "first_financial_year": 2025,
            "vat_registered": True,
            "vat_registered_from": "2025-01-01",
        },
    )
    assert reg.status_code == 201, reg.text
    reg_id = reg.json()["id"]

    for cid in (unreg_id, priv_id):
        resp = client.get(f"/api/v1/companies/{cid}/mva/innsendingsstatus", params={"year": 2025})
        assert resp.status_code == 200, resp.text
        statuses = {term["status"] for term in resp.json()["terms"]}
        assert "forfalt" not in statuses

    reg_resp = client.get(
        f"/api/v1/companies/{reg_id}/mva/innsendingsstatus", params={"year": 2025}
    )
    assert reg_resp.status_code == 200, reg_resp.text
    assert any(term["status"] == "forfalt" for term in reg_resp.json()["terms"])


# --- 6. activate_vat_registration defaults & legacy category normalization --------


@pytest.mark.asyncio
async def test_activate_vat_registration_defaults_primaernaering_to_annual_and_normalizes_legacy(
    db: AsyncSession,
) -> None:
    """Switching from omvendtAvgiftsplikt to primaernaering defaults to statutory 'aar'."""
    farm, _ = await _make_company(
        db,
        vat_registered=False,
        vat_category=Meldingskategori.OMVENDT_AVGIFTSPLIKT.value,
        vat_period_type=PeriodType.TRE_MAANEDER.value,
    )
    await registration.activate_vat_registration(
        db,
        company=farm,
        vat_registered_from=date(2026, 3, 1),
        vat_category=Meldingskategori.PRIMAERNAERING.value,
        vat_period_type=None,
    )
    assert farm.vat_registered is True
    assert farm.vat_category == Meldingskategori.PRIMAERNAERING.value
    assert farm.vat_period_type == PeriodType.AAR.value

    # Legacy unsupported DB category normalizes safely to alminnelig instead of ValueError.
    legacy, _ = await _make_company(db, vat_registered=False)
    legacy.vat_category = "kompensasjon"
    await db.flush()
    await registration.activate_vat_registration(
        db,
        company=legacy,
        vat_registered_from=date(2026, 3, 1),
        vat_category=None,
        vat_period_type=None,
    )
    assert legacy.vat_registered is True
    assert legacy.vat_category == Meldingskategori.ALMINNELIG.value


# --- 7. import_mva_xml locks Company FOR UPDATE when writing ----------------------


@pytest.mark.asyncio
async def test_import_mva_xml_locks_company_only_on_write(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """import_mva_xml acquires Company FOR UPDATE before orgnr/proposal checks on dry_run=False."""
    company, user = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2025, 1, 1),
        first_year=2025,
    )
    xml_bytes = f"""<?xml version="1.0" encoding="UTF-8"?>
<mvaMeldingDto xmlns="{MELDING_NAMESPACE}">
  <skattegrunnlagOgBeregnetSkatt>
    <skattleggingsperiode>
      <periode><skattleggingsperiodeToMaaneder>januar-februar</skattleggingsperiodeToMaaneder></periode>
      <aar>2025</aar>
    </skattleggingsperiode>
    <fastsattMerverdiavgift>0</fastsattMerverdiavgift>
  </skattegrunnlagOgBeregnetSkatt>
  <skattepliktig><organisasjonsnummer>{ORGNR}</organisasjonsnummer></skattepliktig>
  <meldingskategori>alminnelig</meldingskategori>
</mvaMeldingDto>""".encode()

    lock_calls = 0
    orig_lock = naering.lock_company

    async def _spy_lock(session: AsyncSession, comp: Company) -> Company:
        nonlocal lock_calls
        lock_calls += 1
        return await orig_lock(session, comp)

    monkeypatch.setattr(naering, "lock_company", _spy_lock)

    preview = await altinn_import.import_mva_xml(
        db,
        company=company,
        raw_bytes=xml_bytes,
        dry_run=True,
        today=date(2025, 4, 15),
    )
    assert preview.marked is False
    assert lock_calls == 0

    recorded = await altinn_import.import_mva_xml(
        db,
        company=company,
        raw_bytes=xml_bytes,
        dry_run=False,
        user_id=user.id,
        today=date(2025, 4, 15),
    )
    assert recorded.marked is True
    assert recorded.filing_id is not None
    # Called once at import_mva_xml entry (before orgnr/proposals) and once inside elsewhere.record.
    assert lock_calls >= 2
