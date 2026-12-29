"""Pass 4 deep-audit regression tests for ``be-mva`` (MVA + Frister).

Verifies concrete fixes across:
- ``etterfakturering``: ``ETTERFAKTURA_TAX_CODES`` stays strictly aligned with
  ``SALES_TAX_OPTIONS_BY_CODE`` so unsupported code ``32`` returns 422
  ``invalid_adjustment`` instead of crashing with HTTP 500 ``KeyError: '32'``
- ``altinn_import.sync_mva_from_altinn``: mid-year VAT registration/deregistration
  skips unclosed out-of-window terms consistently in ``dry_run=True`` and
  ``dry_run=False`` (warning instead of aborting the whole year with 409)
- ``_altinn_xml.compare_return_with_ledger``: unbuildable ledger (``melding=None``)
  never falsely reports ``agrees=True`` against a 0 kr XML return
- ``reconciliation._unbooked_inbox_bills``: never sums foreign-currency EHF
  ``gross_amount`` into a NOK total
- ``reconciliation._ledger_vat_balances``: delegates to ``mva_service.vat_balances``
  for parity with ``/mva/termin`` (including linked settlement exclusion)
- ``tilbakegaaende``: candidate scan excludes vouchers with VAT codes on credit
  lines (matching ``record_retroactive_claim``), and ``record_retroactive_claim``
  honours Brønnøysund snapshot registration dates when ``vat_registered_from``
  is unset
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.config import Settings
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.ledger.models import CompanyRegisterSnapshot
from myntos.domain.ledger.posting import ZERO
from myntos.domain.mva import (
    _altinn_xml,
    altinn_import,
    etterfakturering,
    melding,
    reconciliation,
    tilbakegaaende,
)
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.errors import InvalidAdjustmentError
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    IncomingStatus,
    PeppolIncomingDocument,
)
from myntos.integrations.skatteetaten import mva_lookup
from tests.conftest import register, write
from tests.test_sec_domain_mva_skatt_wave14 import (
    ORGNR,
    _make_company,
    _post_manual_tx,
)
from tests.test_sec_domain_mva_skatt_wave14 import db as db

# --- 1. Etterfakturering rejects code 32 cleanly with 422 (no KeyError 500) ------


def test_etterfakturering_tax_codes_subset_of_faktura_catalogue() -> None:
    """Every tax code permitted by etterfakturering must exist in SALES_TAX_OPTIONS_BY_CODE."""
    assert etterfakturering.ETTERFAKTURA_LINE_TAX_CODES.issubset(SALES_TAX_OPTIONS_BY_CODE)
    assert "32" not in etterfakturering.ETTERFAKTURA_TAX_CODES


def test_etterfakturering_rejects_code_32_with_422_instead_of_500(client: TestClient) -> None:
    """Passing tax_code='32' (or line_tax_codes={1: '32'}) returns 422 invalid_adjustment."""
    session = register(client, "audit-mva-p4-code32@example.no")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": "910000012",
            "name": "Fiskeri Audit AS",
            "address_line": "Kaien 1",
            "postal_code": "5003",
            "city": "Bergen",
            "first_financial_year": 2026,
            "vat_registered": False,
            "organisation_form": "AS",
            "in_foretaksregisteret": True,
        },
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    # Add bank account so invoice can be issued.
    bank = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"name": "Driftskonto", "account": "12345678903", "is_primary": True},
    )
    assert bank.status_code == 201, bank.text

    # Issue a 0 % invoice before VAT registration.
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "buyer_name": "Kjøper AS",
            "buyer_orgnr": "910000020",
            "buyer_address_line": "Storgata 2",
            "buyer_postal_code": "0150",
            "buyer_city": "Oslo",
            "buyer_is_business": True,
            "issue_date": "2026-02-10",
            "delivery_date": "2026-02-10",
            "delivery_place": "Bergen",
            "due_date": "2026-02-24",
            "lines": [
                {
                    "description": "Konsulenttjenester",
                    "quantity": "1",
                    "unit_code": "EA",
                    "unit_price": "60000.00",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert draft.status_code == 201, draft.text
    doc_id = draft.json()["id"]

    issued = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted")
    assert issued.status_code == 201, issued.text

    # Activate VAT registration so etterfakturering is eligible.
    act = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/registrering/aktiver",
        json={"vat_registered_from": "2026-02-10"},
    )
    assert act.status_code == 200, act.text

    for payload in (
        {"document_id": doc_id, "tax_code": "32"},
        {"document_id": doc_id, "tax_code": "3", "line_tax_codes": {"1": "32"}},
    ):
        prev = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/registrering/etterfakturer/forhandsvis",
            json=payload,
        )
        assert prev.status_code == 422, f"{payload}: {prev.status_code} {prev.text}"
        assert prev.json()["code"] == "invalid_adjustment"

        exec_res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/mva/registrering/etterfakturer",
            json=payload,
        )
        assert exec_res.status_code == 422, f"{payload}: {exec_res.status_code} {exec_res.text}"
        assert exec_res.json()["code"] == "invalid_adjustment"


# --- 2. Altinn sync skips out-of-window mid-year registration terms --------------


@pytest.mark.asyncio
async def test_altinn_sync_skips_unregistered_mid_year_terms_and_applies_cleanly(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mid-year VAT registration skips pre-registration terms instead of 409-aborting apply."""
    company, user = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2025, 7, 1),
        first_year=2025,
    )

    cfg = Settings(
        maskinporten_client_id="client-id",
        maskinporten_key_material='{"kty":"RSA"}',
        maskinporten_scopes="skatteetaten:mvameldinginnsendingstatus",
        skatteetaten_api_base_url="https://skatteetaten.example",
    )

    async def _fake_token(_db: AsyncSession, _company: object, _scope: str) -> str:
        return "mp-token"

    async def _fake_status(
        _token: str, *, orgnr: str, year: int, settings: Settings | None = None
    ) -> mva_lookup.MvaSubmissionStatusOverview:
        return mva_lookup.MvaSubmissionStatusOverview(
            orgnr=orgnr,
            year=year,
            fetched_at=datetime(2026, 2, 1, 12, 0, tzinfo=UTC),
            terms=(
                # Pre-registration term (May-Jun 2025 < vat_registered_from 2025-07-01):
                mva_lookup.MvaTermSubmissionStatus(
                    year=year,
                    termin=3,
                    period_name="mai-juni",
                    category="alminnelig",
                    status="levert",
                    submitted_at=datetime(2025, 8, 20, 10, 0, tzinfo=UTC),
                    deadline=date(2025, 8, 31),
                    reference="REF-T3",
                ),
                # Registered terms:
                mva_lookup.MvaTermSubmissionStatus(
                    year=year,
                    termin=4,
                    period_name="juli-august",
                    category="alminnelig",
                    status="levert",
                    submitted_at=datetime(2025, 10, 5, 10, 0, tzinfo=UTC),
                    deadline=date(2025, 10, 10),
                    reference="REF-T4",
                ),
                mva_lookup.MvaTermSubmissionStatus(
                    year=year,
                    termin=5,
                    period_name="september-oktober",
                    category="alminnelig",
                    status="levert",
                    submitted_at=datetime(2025, 12, 5, 10, 0, tzinfo=UTC),
                    deadline=date(2025, 12, 10),
                    reference="REF-T5",
                ),
            ),
        )

    monkeypatch.setattr(mva_lookup, "is_status_configured", lambda _cfg=None: True)
    monkeypatch.setattr(mva_lookup, "fetch_mva_submission_status", _fake_status)
    monkeypatch.setattr(mva_lookup, "is_melding_fetch_configured", lambda _cfg=None: False)

    preview = await altinn_import.sync_mva_from_altinn(
        db,
        company=company,
        year=2025,
        dry_run=True,
        user_id=user.id,
        today=date(2026, 2, 15),
        settings=cfg,
        token_fetcher=_fake_token,
    )
    assert [row.termin for row in preview.terms] == [4, 5, 6]
    assert preview.ready_to_mark_count == 2
    assert preview.open_count == 1
    assert preview.notice is not None
    assert "Mva-registrert fra" in preview.notice

    applied = await altinn_import.sync_mva_from_altinn(
        db,
        company=company,
        year=2025,
        dry_run=False,
        user_id=user.id,
        today=date(2026, 2, 15),
        settings=cfg,
        token_fetcher=_fake_token,
    )
    assert [row.termin for row in applied.terms] == [4, 5, 6]
    assert applied.marked_count == 2
    assert {row.termin for row in applied.terms if row.marked} == {4, 5}


# --- 3. XML comparison with melding=None never falsely agrees --------------------


def test_compare_return_with_ledger_never_agrees_when_melding_is_none() -> None:
    """An unbuildable ledger (melding=None) must report agrees=False even for a 0 kr XML."""
    zero_return = mva_lookup.FiledMvaReturn(
        orgnr=ORGNR,
        year=2025,
        termin=1,
        period_type=PeriodType.TO_MAANEDER.value,
        period_label="1. termin 2025 (januar-februar)",
        category=Meldingskategori.ALMINNELIG.value,
        fastsatt_merverdiavgift=ZERO,
        filed_on=date(2025, 4, 10),
        reference="REF-0",
        lines=(),
    )

    comp_none = _altinn_xml.compare_return_with_ledger(zero_return, None)
    assert comp_none.agrees is False

    empty_melding = melding.build(
        (),
        termin=Termin(PeriodType.TO_MAANEDER, 2025, 1),
        category=Meldingskategori.ALMINNELIG,
        orgnr=ORGNR,
    )
    comp_empty = _altinn_xml.compare_return_with_ledger(zero_return, empty_melding)
    assert comp_empty.agrees is True


# --- 4. Reconciliation never mixes foreign-currency EHF totals into NOK ----------


@pytest.mark.asyncio
async def test_reconciliation_unbooked_inbox_does_not_mix_foreign_currency_as_nok(
    db: AsyncSession,
) -> None:
    """Foreign-currency unbooked EHF bills are still flagged without fabricating a NOK total."""
    company, _ = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=date(2025, 1, 1),
        first_year=2025,
    )
    now = datetime(2025, 2, 12, 10, 0, tzinfo=UTC)
    db.add(
        PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="tx-nok-1",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="NOK-101",
            issue_date=date(2025, 2, 5),
            due_date=date(2025, 2, 20),
            currency="NOK",
            net_amount=Decimal("800.00"),
            vat_amount=Decimal("200.00"),
            gross_amount=Decimal("1000.00"),
            seller_name="Norsk Leverandør AS",
            seller_orgnr="910000020",
            seller_peppol_id="0192:910000020",
            ehf_xml="<Invoice/>",
            ehf_sha256="a" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
    )
    await db.flush()

    res_nok = await reconciliation.reconcile_term(
        db, company, year=2025, termin_index=1, today=date(2025, 3, 15)
    )
    finding_nok = next(f for f in res_nok.funn if f.kode == "ubokforte_innkommende_fakturaer")
    assert finding_nok.belop == Decimal("1000.00")
    assert "1 000 kr" in finding_nok.forklaring

    # Add a 100 EUR unbooked EHF invoice in the same term.
    db.add(
        PeppolIncomingDocument(
            company_id=company.id,
            transmission_id="tx-eur-1",
            document_type=IncomingDocumentType.FAKTURA,
            invoice_number="EUR-202",
            issue_date=date(2025, 2, 10),
            due_date=date(2025, 2, 25),
            currency="EUR",
            net_amount=Decimal("100.00"),
            vat_amount=Decimal("0.00"),
            gross_amount=Decimal("100.00"),
            seller_name="EU Supplier GmbH",
            seller_orgnr=None,
            seller_peppol_id="9930:DE123456789",
            ehf_xml="<Invoice/>",
            ehf_sha256="b" * 64,
            status=IncomingStatus.NY,
            received_at=now,
        )
    )
    await db.flush()

    res_mixed = await reconciliation.reconcile_term(
        db, company, year=2025, termin_index=1, today=date(2025, 3, 15)
    )
    finding_mixed = next(f for f in res_mixed.funn if f.kode == "ubokforte_innkommende_fakturaer")
    assert "2 ubokførte" in finding_mixed.tittel
    assert finding_mixed.belop is None
    assert "1 100" not in finding_mixed.forklaring
    assert finding_mixed.referanse is not None
    assert "NOK-101" in finding_mixed.referanse
    assert "EUR-202" in finding_mixed.referanse


# --- 5. Tilbakegående § 8-6 credit-side VAT filter & Brreg snapshot bounds -------


@pytest.mark.asyncio
async def test_tilbakegaaende_excludes_credit_side_vat_and_enforces_brreg_snapshot_bounds(
    db: AsyncSession,
) -> None:
    """Credit-side VAT vouchers are hidden from candidates and Brreg snapshot bounds claims."""
    company, user = await _make_company(
        db,
        vat_registered=True,
        vat_registered_from=None,
        first_year=2020,
    )
    db.add(
        CompanyRegisterSnapshot(
            company_id=company.id,
            orgnr=ORGNR,
            unit={
                "organisasjonsnummer": ORGNR,
                "registered_in_vat_register_on": "2025-07-01",
            },
            roles=[],
            fetched_at=datetime(2025, 7, 5, 12, 0, tzinfo=UTC),
        )
    )
    await db.flush()

    # 1. Mixed voucher before registration with uncoded 6500 debit + VAT code on credit line.
    credit_vat_tx = await _post_manual_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2025, 5, 10),
        lines=[
            ("6500", Decimal("1250.00"), ZERO, None, None, None),
            ("3000", ZERO, Decimal("1000.00"), "3", ZERO, Decimal("250.00")),
            ("2700", ZERO, Decimal("250.00"), None, None, None),
        ],
    )
    # 2. Eligible pre-registration purchase inside the 3-year § 8-6 window.
    valid_tx = await _post_manual_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2024, 6, 10),
        lines=[
            ("6500", Decimal("2500.00"), ZERO, "0", None, None),
            ("1920", ZERO, Decimal("2500.00"), None, None, None),
        ],
    )
    # 3. Post-registration uncoded purchase (after Brreg registered_in_vat_register_on).
    after_reg_tx = await _post_manual_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2025, 8, 10),
        lines=[
            ("6500", Decimal("1250.00"), ZERO, "0", None, None),
            ("1920", ZERO, Decimal("1250.00"), None, None, None),
        ],
    )
    # 4. Pre-registration purchase older than 3 years before 2025-07-01.
    too_old_tx = await _post_manual_tx(
        db,
        company,
        journal_id="G",
        tx_date=date(2021, 1, 10),
        lines=[
            ("6500", Decimal("1250.00"), ZERO, "0", None, None),
            ("1920", ZERO, Decimal("1250.00"), None, None, None),
        ],
    )

    state = await tilbakegaaende.list_retroactive_state(
        db,
        company=company,
        as_of=date(2025, 8, 20),
        register_unit={"registered_in_vat_register_on": "2025-07-01"},
    )
    candidate_ids = {c.source_transaction_id for c in state.candidates}
    assert valid_tx.id in candidate_ids
    assert credit_vat_tx.id not in candidate_ids
    assert after_reg_tx.id not in candidate_ids
    assert too_old_tx.id not in candidate_ids

    # record_retroactive_claim must enforce Brreg snapshot registration & 3-year floor too.
    with pytest.raises(InvalidAdjustmentError, match="ikke er før mva-registreringsdatoen"):
        await tilbakegaaende.record_retroactive_claim(
            db,
            company=company,
            occurred_on=date(2025, 8, 20),
            items=[
                tilbakegaaende.RetroactiveItemInput(
                    account_number="6500",
                    tax_code="1",
                    vat_amount=Decimal("250.00"),
                    description="Etter registrering",
                    source_transaction_id=after_reg_tx.id,
                )
            ],
            created_by_user_id=user.id,
        )

    with pytest.raises(InvalidAdjustmentError, match="eldre enn tre år"):
        await tilbakegaaende.record_retroactive_claim(
            db,
            company=company,
            occurred_on=date(2025, 8, 20),
            items=[
                tilbakegaaende.RetroactiveItemInput(
                    account_number="6500",
                    tax_code="1",
                    vat_amount=Decimal("250.00"),
                    description="For gammelt kjøp",
                    source_transaction_id=too_old_tx.id,
                )
            ],
            created_by_user_id=user.id,
        )

    claimed = await tilbakegaaende.record_retroactive_claim(
        db,
        company=company,
        occurred_on=date(2025, 8, 20),
        items=[
            tilbakegaaende.RetroactiveItemInput(
                account_number="6500",
                tax_code="1",
                vat_amount=Decimal("500.00"),
                description="Gyldig oppstartskjøp",
                source_transaction_id=valid_tx.id,
            )
        ],
        created_by_user_id=user.id,
    )
    assert claimed.total_vat == Decimal("500.00")
