"""Wave 4 security, concurrency/deadlock, KID, media worker, pagination, and Rule 13 tests."""

from __future__ import annotations

import asyncio
import inspect
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core import media_subprocess
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.anlegg.models import FixedAsset
from myntos.domain.avtaler import service as avtaler_service
from myntos.domain.avtaler.models import CompanyContract
from myntos.domain.bank import ocr as bank_ocr
from myntos.domain.bilag import derived as bilag_derived
from myntos.domain.bilag import text as bilag_text
from myntos.domain.crm import service as crm_service
from myntos.domain.crm.models import CrmActivity, CrmDeal, PartyContact
from myntos.domain.dokumentarkiv import service as doc_archive_service
from myntos.domain.dokumentarkiv.models import CompanyDocument
from myntos.domain.faktura import _logo_worker as logo_worker
from myntos.domain.faktura import kid as faktura_kid
from myntos.domain.faktura import logo as faktura_logo
from myntos.domain.faktura import merged_pdf as faktura_merged_pdf
from myntos.domain.faktura import portal as faktura_portal
from myntos.domain.faktura.errors import InvalidLogoError
from myntos.domain.faktura.models import (
    DocumentType,
    InvoiceStatus,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.portal_models import DocumentShareLink
from myntos.domain.faktura.recurring import runner as recurring_runner
from myntos.domain.faktura.service import validation as faktura_validation
from myntos.domain.feedback import _screenshot_worker as screenshot_worker
from myntos.domain.forening import service as forening_service
from myntos.domain.forening.models import AssociationMember, DonorGift
from myntos.domain.hr import service as hr_service
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.errors import AlreadyReversedError
from myntos.domain.ledger.models import Company, PartyType
from myntos.domain.ledger.service import recording as ledger_recording
from myntos.domain.mottak import spam as mottak_spam
from myntos.domain.mva import naering as mva_naering
from myntos.domain.mva import tilbakegaaende as mva_tilbakegaaende
from myntos.domain.timer.timelister import periods as timelister_periods
from myntos.integrations import _http_safety, brreg, open_banking, ztl
from myntos.integrations.altinn import authorized_parties, instances, tokens
from myntos.integrations.skatteetaten import client as ske_client
from myntos.integrations.skatteetaten import mva as ske_mva
from tests.conftest import register, write
from tests.test_kontoplan import in_app


def _setup_company(client: TestClient, *, email: str, orgnr: str) -> tuple[int, int]:
    reg = register(client, email, full_name="Wave Fire")
    user_id = int(reg["user"]["id"] if isinstance(reg.get("user"), dict) else reg["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    co = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "name": "Wave Fire Test AS",
            "orgnr": orgnr,
            "organisation_form": "AS",
            "vat_registered": True,
            "first_financial_year": 2026,
        },
    )
    assert co.status_code == 201, co.text
    return user_id, int(co.json()["id"])


def _is_mod11(value: str) -> bool:
    return faktura_kid.is_valid(value) and faktura_kid.mod11_check_digit(value[:-1]) == value[-1]


def _is_mod10(value: str) -> bool:
    return faktura_kid.is_valid(value) and faktura_kid.mod10_check_digit(value[:-1]) == value[-1]


# --- Item 8: MOD11 fixed-length KID collision fix, DB uniqueness, & OCR ambiguity -----


def test_mod11_fixed_length_fallback_avoids_known_collisions() -> None:
    """Remainder-1 fixed-length MOD11 fallback avoids colliding with +10000/+10/+1000 numbers."""
    cfg_year = faktura_kid.KidConfig(kid_format="aar_faktura", kid_length=10, modulus="mod11")
    k_a = faktura_kid.for_document_number(
        "2026-0001", issue_date=date(2026, 3, 15), config=cfg_year
    )
    k_b = faktura_kid.for_document_number(
        "2026-10001", issue_date=date(2026, 3, 15), config=cfg_year
    )
    assert len(k_a) == 10 and len(k_b) == 10
    assert k_a != k_b
    assert _is_mod11(k_a) and _is_mod11(k_b)

    cfg_date = faktura_kid.KidConfig(kid_format="dato_faktura", kid_length=11, modulus="mod11")
    # 11-digit dato_faktura has a 2-digit tail: leading-0 fallback now shifts into 9x
    # instead of 1x, so 1..89 stay collision-free (specifically 8 vs 18).
    seen_date = {
        faktura_kid.for_document_number(
            f"2026-{i:04d}", issue_date=date(2026, 3, 15), config=cfg_date
        )
        for i in range(1, 90)
    }
    assert len(seen_date) == 89
    assert all(len(k) == 11 and _is_mod11(k) for k in seen_date)

    cfg_inv = faktura_kid.KidConfig(kid_format="faktura", kid_length=5, modulus="mod11")
    k6 = faktura_kid.for_document_number("6", issue_date=date(2026, 3, 15), config=cfg_inv)
    k1006 = faktura_kid.for_document_number("1006", issue_date=date(2026, 3, 15), config=cfg_inv)
    assert k6 != k1006
    assert _is_mod11(k6) and _is_mod11(k1006)

    rnd = faktura_kid.generate_random_kid(length=6, modulus="mod11")
    assert len(rnd) == 6
    assert _is_mod11(rnd)


def test_generate_unique_kid_falls_back_on_structured_db_collision(client: TestClient) -> None:
    """Even on structured formats, an existing KID collision triggers a unique fallback."""
    _uid, cid = _setup_company(client, email="w4-kid-uniq@example.no", orgnr="910000012")

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        party = await party_service.create_party(
            db, company=company, party_type=PartyType.KUNDE, name="Kunde AS"
        )
        cfg = faktura_kid.KidConfig(kid_format="faktura", kid_length=5, modulus="mod10")
        first = await faktura_validation._generate_unique_kid(
            db,
            company=company,
            document_number="2026-0001",
            issue_date=date(2026, 3, 15),
            config=cfg,
        )
        assert len(first) == 5 and _is_mod10(first)

        db.add(
            SalesDocument(
                company_id=company.id,
                party_id=party.id,
                document_type=DocumentType.FAKTURA,
                status=InvoiceStatus.UTSTEDT,
                document_number="2026-0001",
                issue_date=date(2026, 3, 15),
                due_date=date(2026, 3, 29),
                currency_code="NOK",
                payment_reference=first,
                buyer_name="Kunde AS",
                seller_name=company.name,
                issued_at=datetime(2026, 3, 15, 10, 0, tzinfo=UTC),
            )
        )
        await db.flush()

        # Calling with a colliding document_number must not return the duplicate KID.
        second = await faktura_validation._generate_unique_kid(
            db,
            company=company,
            document_number="2026-0001",
            issue_date=date(2026, 3, 15),
            config=cfg,
        )
        assert second != first
        assert len(second) == 5
        assert _is_mod10(second)

    in_app(client, _run)


def test_ocr_evaluate_items_refuses_ambiguous_shared_kid(client: TestClient) -> None:
    """When two open invoices share a KID, OCR refuses to auto-match either invoice."""
    _uid, cid = _setup_company(client, email="w4-ocr-ambig@example.no", orgnr="910000020")

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        party = await party_service.create_party(
            db, company=company, party_type=PartyType.KUNDE, name="Duplikat Kunde AS"
        )
        shared_kid = faktura_kid.for_document_number(
            "2026-0007", issue_date=date(2026, 4, 1), config=faktura_kid.KidConfig()
        )
        for num in ("2026-0007", "2026-0008"):
            doc = SalesDocument(
                company_id=company.id,
                party_id=party.id,
                document_type=DocumentType.FAKTURA,
                status=InvoiceStatus.UTSTEDT,
                document_number=num,
                issue_date=date(2026, 4, 1),
                due_date=date(2026, 4, 15),
                currency_code="NOK",
                payment_reference=shared_kid,
                buyer_name="Duplikat Kunde AS",
                seller_name=company.name,
                issued_at=datetime(2026, 4, 1, 10, 0, tzinfo=UTC),
            )
            doc.lines = [
                SalesDocumentLine(
                    line_no=1,
                    description="Tjeneste",
                    quantity=Decimal("1"),
                    unit_code="EA",
                    unit_price=Decimal("1000.00"),
                    tax_code="3",
                    tax_rate=Decimal("0.250000"),
                    income_account_number="3000",
                    net_amount=Decimal("1000.00"),
                    vat_amount=Decimal("250.00"),
                )
            ]
            db.add(doc)
        await db.flush()

        items, matched_count, _settled_count = await bank_ocr._evaluate_items(
            db,
            company=company,
            raw_items=[
                {
                    "index": 1,
                    "payment_date": "2026-04-10",
                    "amount": "1250.00",
                    "currency": "NOK",
                    "direction": "inn",
                    "kid": shared_kid,
                }
            ],
        )
        assert len(items) == 1
        assert matched_count == 0
        assert items[0].document_id is None
        assert items[0].match_status == "ukjent_kid"

    in_app(client, _run)


# --- Items 6, 7, 9, 10, 14, 16, 24-note: Concurrency & deterministic lock ordering ----


def test_concurrency_and_lock_ordering_guards_present() -> None:
    """Verify canonical lock ordering and FOR UPDATE/FOR SHARE guards across Wave 4 modules."""
    # Item 6: recurring runner locks due templates in ascending ID order.
    runner_src = inspect.getsource(recurring_runner.generate_due_drafts)
    assert "order_by(RecurringInvoice.id.asc())" in runner_src

    # Item 7: OCR settlement pre-locks SalesDocument rows in ascending ID order.
    ocr_src = inspect.getsource(bank_ocr.settle_ocr_import)
    assert "order_by(SalesDocument.id.asc())" in ocr_src
    assert ".with_for_update()" in ocr_src

    # Item 9: FixedAsset mutations lock the asset FOR UPDATE and touched FinancialYears FOR SHARE.
    asset_sig = inspect.signature(anlegg_register.get_asset)
    assert asset_sig.parameters["for_update"].default is False
    for fn in (
        anlegg_register.update_asset,
        anlegg_register.delete_asset,
        anlegg_register.dispose,
        anlegg_register.undo_disposal,
    ):
        src = inspect.getsource(fn)
        assert "for_update=True" in src
        assert "lock_years=" in src
    closed_src = inspect.getsource(anlegg_register._closed_years)
    assert "FinancialYear.id.asc()" in closed_src
    assert "with_for_update(read=True)" in closed_src

    # Item 10: Retroactive VAT claim serializes per company with Company FOR UPDATE.
    lock_company_src = inspect.getsource(mva_naering.lock_company)
    assert "select(Company)" in lock_company_src
    assert ".with_for_update()" in lock_company_src
    assert "populate_existing=True" in lock_company_src
    retro_src = inspect.getsource(mva_tilbakegaaende.record_retroactive_claim)
    lock_pos = retro_src.index("naering_module.lock_company(")
    claim_pos = retro_src.index("_active_claimed_source_ids")
    assert lock_pos < claim_pos

    # Item 14: HR contract update & delete lock the contract FOR UPDATE.
    hr_sig = inspect.signature(hr_service.get_contract)
    assert hr_sig.parameters["for_update"].default is False
    assert "for_update=True" in inspect.getsource(hr_service.update_contract)
    assert "for_update=True" in inspect.getsource(hr_service.delete_contract)

    # Item 16: Spam rescue orders candidates by IncomingMailDocument.id.asc().
    spam_src = inspect.getsource(mottak_spam.rescue_spam_documents_matching_rule)
    assert "order_by(IncomingMailDocument.id.asc())" in spam_src

    # Item 24 (note): reverse_cash_flow locks Journal FOR UPDATE and re-checks reversal.
    rev_src = inspect.getsource(ledger_recording.reverse_cash_flow)
    journal_lock_pos = rev_src.index("select(Journal.id)")
    recheck_pos = rev_src.index("reverses_transaction_pk == original.id", journal_lock_pos)
    assert journal_lock_pos < recheck_pos
    assert AlreadyReversedError.__name__ in rev_src[recheck_pos:]


def test_anlegg_get_asset_for_update_and_closed_years_lock_runtime(client: TestClient) -> None:
    """Runtime smoke test for Item 9 locking helpers on FixedAsset and FinancialYear."""
    _uid, cid = _setup_company(client, email="w4-anlegg@example.no", orgnr="910000039")

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        asset = FixedAsset(
            company_id=company.id,
            description="Testmaskin",
            saldogruppe="d",
            account_number="1200",
            acquired_on=date(2026, 2, 1),
            cost=Decimal("50000.00"),
            grant=Decimal("0.00"),
            grant_reduces_cost=True,
        )
        db.add(asset)
        await db.flush()

        loaded = await anlegg_register.get_asset(
            db, company=company, asset_id=asset.id, for_update=True
        )
        assert loaded.id == asset.id
        closed = await anlegg_register._closed_years(db, company, lock_years={2026})
        assert 2026 not in closed

    in_app(client, _run)


# --- Item 13: SQL LIMIT / OFFSET pushdown across all 6 domain list helpers ------------


def test_sql_limit_offset_pushdown_across_domain_services(client: TestClient) -> None:
    """All 6 Wave 4 domain list helpers apply SQL LIMIT/OFFSET slicing cleanly."""
    _uid, cid = _setup_company(client, email="w4-pagination@example.no", orgnr="910000047")

    async def _run(db: AsyncSession) -> None:
        company = await db.get(Company, cid)
        assert company is not None
        party = await party_service.create_party(
            db, company=company, party_type=PartyType.KUNDE, name="Sidekunde AS"
        )
        now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)

        # 1. Dokumentarkiv
        for i in range(3):
            db.add(
                CompanyDocument(
                    company_id=company.id,
                    title=f"Dok {i}",
                    filename=f"dok-{i}.pdf",
                    content_type="application/pdf",
                    byte_size=128,
                    sha256=f"{i}" * 64,
                    storage_key=f"archive/{cid}/dok-{i}.pdf",
                )
            )
        # 2. Faktura share links
        doc = SalesDocument(
            company_id=company.id,
            party_id=party.id,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTSTEDT,
            document_number="2026-0100",
            issue_date=date(2026, 6, 1),
            due_date=date(2026, 6, 15),
            currency_code="NOK",
            buyer_name="Sidekunde AS",
            seller_name=company.name,
            issued_at=now,
        )
        db.add(doc)
        await db.flush()
        for i in range(3):
            db.add(
                DocumentShareLink(
                    company_id=company.id,
                    document_kind="faktura",
                    sales_document_id=doc.id,
                    token_hash=f"{i:064d}",
                    expires_at=now,
                )
            )
        # 3. CRM contacts, deals, activities
        for i in range(3):
            db.add(PartyContact(company_id=company.id, party_id=party.id, full_name=f"Person {i}"))
            db.add(CrmDeal(company_id=company.id, party_id=party.id, title=f"Avtale {i}"))
            db.add(
                CrmActivity(
                    company_id=company.id,
                    party_id=party.id,
                    activity_kind="notat",
                    subject=f"Akt {i}",
                )
            )
        # 4. Forening members & gifts
        for i in range(3):
            db.add(
                AssociationMember(
                    company_id=company.id,
                    full_name=f"Medlem {i}",
                    member_number=f"M{i}",
                    joined_on=date(2026, 1, 1 + i),
                )
            )
            db.add(
                DonorGift(
                    company_id=company.id,
                    donor_name=f"Giver {i}",
                    gift_date=date(2026, 6, 1 + i),
                    amount_nok=Decimal("500.00"),
                )
            )
        # 5. Avtaler contracts
        for i in range(3):
            db.add(
                CompanyContract(
                    company_id=company.id,
                    title=f"Kontrakt {i}",
                    counterparty_name="Leverandør AS",
                    start_date=date(2026, 1, 1 + i),
                )
            )
        await db.flush()

        sql_log: list[str] = []

        def _capture(_conn: Any, _cursor: Any, stmt: str, *_args: Any) -> None:
            sql_log.append(stmt)

        sync_engine = db.bind.sync_engine if hasattr(db.bind, "sync_engine") else db.bind
        event.listen(sync_engine, "before_cursor_execute", _capture)
        try:
            assert (
                len(
                    await doc_archive_service.list_documents(db, company=company, limit=1, offset=1)
                )
                == 1
            )
            assert (
                len(await faktura_portal.list_share_links(db, company=company, limit=1, offset=1))
                == 1
            )
            assert len(await crm_service.list_contacts(db, company=company, limit=1, offset=1)) == 1
            assert len(await crm_service.list_deals(db, company=company, limit=1, offset=1)) == 1
            assert (
                len(await crm_service.list_activities(db, company=company, limit=1, offset=1)) == 1
            )
            assert (
                len(await forening_service.list_members(db, company=company, limit=1, offset=1))
                == 1
            )
            assert (
                len(await forening_service.list_gifts(db, company=company, limit=1, offset=1)) == 1
            )
            assert (
                len(await avtaler_service.list_contracts(db, company=company, limit=1, offset=1))
                == 1
            )
            assert (
                await timelister_periods.list_timesheet_periods(
                    db, company=company, limit=1, offset=0
                )
                == []
            )
        finally:
            event.remove(sync_engine, "before_cursor_execute", _capture)

        limit_queries = [q for q in sql_log if "LIMIT" in q.upper()]
        assert len(limit_queries) >= 9

    in_app(client, _run)


# --- Item 15: Media workers enforce RLIMIT_CPU and communicate_bounded ----------------


def test_media_workers_pass_explicit_cpu_seconds() -> None:
    """Every media worker forwards cpu_seconds=int(_CHILD_TIMEOUT_SECONDS) to setrlimit."""
    for mod in (
        bilag_derived,
        bilag_text,
        faktura_merged_pdf,
        logo_worker,
        screenshot_worker,
    ):
        src = inspect.getsource(mod._main)
        assert "cpu_seconds=int(_CHILD_TIMEOUT_SECONDS)" in src, f"Missing cpu_seconds in {mod}"


def test_media_callers_translate_output_limit_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """bilag.derived, bilag.text, and faktura.logo use communicate_bounded and handle overflow."""

    class _FakeProc:
        returncode = 0
        stdin = None
        stdout = None
        stderr = None

        def kill(self) -> None:
            pass

        async def wait(self) -> int:
            return 0

    async def _fake_exec(*_args: Any, **_kwargs: Any) -> _FakeProc:
        return _FakeProc()

    async def _overflow(*_args: Any, **_kwargs: Any) -> tuple[bytes, bytes]:
        raise media_subprocess.SubprocessOutputLimitError("too much stdout")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)
    monkeypatch.setattr(media_subprocess, "communicate_bounded", _overflow)

    with pytest.raises(bilag_derived.DerivationError, match="for stort"):
        asyncio.run(bilag_derived._isolated("thumbnail", b"\x89PNG\r\n\x1a\n"))

    extracted = asyncio.run(bilag_text.extract_text_isolated(b"%PDF-1.4\n"))
    assert extracted.unreadable is True
    assert extracted.text == ""

    with pytest.raises(InvalidLogoError):
        asyncio.run(faktura_logo._normalize_in_child(b"\x89PNG\r\n\x1a\n"))


# --- Item 22 & Item 28: OpenBankingScaChallenge Protocol & shared _client factory -----


def test_open_banking_sca_challenge_protocol_and_hardened_http_clients() -> None:
    """ZtlScaChallenge satisfies OpenBankingScaChallenge; shared HTTP clients stay hardened."""
    challenge = ztl.ZtlScaChallenge(
        sca_type="REDIRECT",
        url="https://auth.example.no/sca",
        qr_image=None,
        qr_code=None,
        qr_type=None,
    )
    assert isinstance(challenge, open_banking.OpenBankingScaChallenge)

    import httpx

    factory = _http_safety.make_http_client(httpx.Timeout(5.0))
    direct_client = factory()
    try:
        assert direct_client.follow_redirects is False
        assert direct_client._trust_env is False
    finally:
        asyncio.run(direct_client.aclose())

    for mod in (authorized_parties, instances, tokens, ske_client, ske_mva):
        client = mod._client()
        try:
            assert client.follow_redirects is False
            assert client._trust_env is False
        finally:
            asyncio.run(client.aclose())
    assert callable(brreg._client)
