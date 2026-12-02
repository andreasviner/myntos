"""The operator's page, ``/drift/``, and the key that opens it (docs/operator.md).

What these hold: the routes do not exist until a deployment sets a key; only
that key opens them, never a person's session or an agent's key; the digest in
``.env`` is not the key; the operator reads every item and every failure; and a
leaked key can change a status and nothing else.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap.models import AarsregnskapFiling, AarsregnskapFilingStatus
from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingStatus
from myntos.auth.operator import new_key
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.analyse.models import KiReport, KiRun, RunKind, RunStatus
from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.identity.models import User
from myntos.domain.ki.models import (
    KiPeriod,
    KiPeriodStatus,
    KiSubscription,
    KiSubscriptionStatus,
)
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.mva.models import FilingStatus as MvaFilingStatus
from myntos.domain.mva.models import MvaFiling
from myntos.domain.peppol.models import (
    IncomingDocumentType,
    PeppolIncomingDocument,
    PeppolRegistration,
    PeppolTransmission,
    TransmissionStatus,
)
from myntos.skattemelding.models import SkattemeldingFiling, SkattemeldingStatus
from tests.conftest import (
    TEST_ORIGIN,
    agent_header,
    register,
    write,
)
from tests.test_server_errors import NAME, _in_database, _store_pending

FEEDBACK = "/api/v1/drift/tilbakemeldinger"
ERRORS = "/api/v1/drift/feil"
STATS = "/api/v1/drift/statistikk"
KI_QUESTIONS = "/api/v1/drift/ki-sporsmal"


@pytest.fixture
def operator_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Turn the page on for one test, as ``OPERATOR_KEY_SHA256`` in ``.env`` does."""
    key, digest = new_key()
    monkeypatch.setenv("OPERATOR_KEY_SHA256", digest)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _as(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def _send_feedback(client: TestClient, text: str) -> str:
    sent = write(client, "POST", "/api/v1/tilbakemeldinger", json={"kind": "bug", "text": text})
    assert sent.status_code == 201, sent.text
    reference: str = sent.json()["reference"]
    return reference


# --- Off until set, and only the key opens it ---------------------------------------


def test_the_page_does_not_exist_until_a_key_is_set(client: TestClient) -> None:
    for url in (FEEDBACK, ERRORS, STATS, KI_QUESTIONS):
        refused = client.get(url, headers=_as("myntos_op_anything"))

        assert refused.status_code == 404, url
        assert refused.json()["code"] == "operator_page_off"


def test_no_key_a_wrong_key_or_the_digest_is_refused(client: TestClient, operator_key: str) -> None:
    digest = get_settings().operator_key_digest
    assert digest is not None
    for headers in ({}, _as("myntos_op_" + "A" * 43), _as(digest), _as(operator_key + "x")):
        refused = client.get(FEEDBACK, headers=headers)

        assert refused.status_code == 401, headers
        assert refused.json()["code"] == "not_the_operator"


def test_a_signed_in_person_is_not_the_operator(client: TestClient, operator_key: str) -> None:
    register(client)

    assert client.get(FEEDBACK).status_code == 401
    assert client.get(ERRORS).status_code == 401
    assert client.get(STATS).status_code == 401
    assert client.get(KI_QUESTIONS).status_code == 401


def test_an_agent_key_is_not_the_operator(client: TestClient, operator_key: str) -> None:
    session = register(client)
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": "910000004",
            "name": "Klient En AS",
            "first_financial_year": 2026,
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert company.status_code == 201, company.text

    refused = client.get(FEEDBACK, headers=agent_header(client, company.json()["id"]))

    assert refused.status_code == 401


def test_the_setting_takes_a_digest_and_reads_the_key_itself_as_off() -> None:
    key, digest = new_key()

    assert Settings(operator_key_sha256=f" {digest.upper()} ").operator_key_digest == digest
    assert Settings(operator_key_sha256="").operator_key_sha256 is None
    # Not a refusal at startup: a typo in an optional setting must not keep
    # the books from opening on the next restart.
    assert Settings(operator_key_sha256=key).operator_key_digest is None


def test_the_key_pasted_where_the_digest_goes_says_so(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    key, _ = new_key()
    monkeypatch.setenv("OPERATOR_KEY_SHA256", key)
    get_settings.cache_clear()

    refused = client.get(FEEDBACK, headers=_as(key))

    get_settings.cache_clear()
    assert refused.status_code == 404
    assert refused.json()["code"] == "operator_page_off"
    assert "ikke en sjekksum" in refused.json()["detail"]


def test_a_leaked_key_can_change_a_status_and_nothing_else(client: TestClient) -> None:
    """Replying, publishing and deleting stay in the shell (docs/operator.md)."""
    paths = client.get("/api/v1/openapi.json").json()["paths"]
    operations = {
        (method.upper(), path)
        for path, item in paths.items()
        if path.startswith("/api/v1/drift")
        for method in item
    }

    assert operations == {
        ("GET", FEEDBACK),
        ("PUT", FEEDBACK + "/{number}/status"),
        ("GET", ERRORS),
        ("PUT", ERRORS + "/{number}/status"),
        ("GET", STATS),
        ("GET", KI_QUESTIONS),
    }


# --- Feedback --------------------------------------------------------------------------


def test_the_operator_reads_every_item_newest_first(client: TestClient, operator_key: str) -> None:
    _send_feedback(client, "Den første tilbakemeldingen, om bilag.")
    sent_with_contact = write(
        client,
        "POST",
        "/api/v1/tilbakemeldinger",
        json={
            "kind": "improvement",
            "text": "Den andre tilbakemeldingen, om faktura.",
            "contact_email": "ola@example.no",
        },
    )
    assert sent_with_contact.status_code == 201, sent_with_contact.text

    items = client.get(FEEDBACK, headers=_as(operator_key))

    assert items.status_code == 200, items.text
    assert [item["text"] for item in items.json()] == [
        "Den andre tilbakemeldingen, om faktura.",
        "Den første tilbakemeldingen, om bilag.",
    ]
    assert [item["contact_email"] for item in items.json()] == ["ola@example.no", None]
    assert {item["status"] for item in items.json()} == {"new"}


def test_a_status_the_operator_sets_reaches_the_sender(
    client: TestClient, operator_key: str
) -> None:
    reference = _send_feedback(client, "Lagre-knappen gjør ingenting på mobil.")
    [item] = client.get(FEEDBACK, headers=_as(operator_key)).json()

    changed = client.put(
        f"{FEEDBACK}/{item['number']}/status", json={"status": "planned"}, headers=_as(operator_key)
    )

    assert changed.status_code == 200, changed.text
    assert changed.json()["status"] == "planned"
    assert client.get(f"/api/v1/tilbakemeldinger/{reference}").json()["status"] == "planned"
    assert client.get(FEEDBACK, params={"status": "new"}, headers=_as(operator_key)).json() == []


def test_an_unknown_feedback_number_is_a_404(client: TestClient, operator_key: str) -> None:
    missing = client.put(
        f"{FEEDBACK}/999/status", json={"status": "read"}, headers=_as(operator_key)
    )

    assert missing.status_code == 404
    assert missing.json()["code"] == "feedback_not_found"


# --- Failures --------------------------------------------------------------------------


def _fail_once(client: TestClient) -> None:
    app: FastAPI = client.app  # type: ignore[assignment]

    @app.get("/api/v1/companies/{company_id}/_test_boom")
    async def boom(company_id: int) -> None:
        raise RuntimeError(f"{NAME} ({company_id})")

    response = client.get("/api/v1/companies/4711/_test_boom", headers={"Origin": TEST_ORIGIN})
    assert response.status_code == 500


def test_the_operator_sees_a_failure_and_resolves_it(
    client: TestClient, database_url: str, operator_key: str
) -> None:
    _fail_once(client)
    _store_pending(database_url)

    [failure] = client.get(ERRORS, headers=_as(operator_key)).json()

    assert failure["status"] == "open"
    assert failure["exception"] == "RuntimeError"
    assert failure["route"] == "GET /api/v1/companies/{company_id}/_test_boom"
    assert failure["count"] == 1
    assert failure["frames"][-1]["function"] == "boom"
    assert NAME not in str(failure)
    assert "4711" not in str(failure)

    resolved = client.put(
        f"{ERRORS}/{failure['number']}/status",
        json={"status": "resolved"},
        headers=_as(operator_key),
    )

    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["resolved_at"] is not None
    assert client.get(ERRORS, headers=_as(operator_key)).json() == []
    every: list[dict[str, Any]] = client.get(
        ERRORS, params={"status": "all"}, headers=_as(operator_key)
    ).json()
    assert [entry["status"] for entry in every] == ["resolved"]


def test_an_unknown_failure_number_is_a_404(client: TestClient, operator_key: str) -> None:
    missing = client.put(
        f"{ERRORS}/999/status", json={"status": "resolved"}, headers=_as(operator_key)
    )

    assert missing.status_code == 404
    assert missing.json()["code"] == "server_error_not_found"


# --- Deployment statistics -------------------------------------------------------------


def _make_company(client: TestClient, org_id: int, orgnr: str, name: str) -> int:
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2026,
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert created.status_code == 201, created.text
    company_id: int = created.json()["id"]
    return company_id


def test_operator_stats_on_empty_deployment(client: TestClient, operator_key: str) -> None:
    response = client.get(STATS, headers=_as(operator_key))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["companies"] == {
        "active": 0,
        "verified": 0,
        "with_books": 0,
        "closed": 0,
        "users": 0,
    }
    assert body["companies_over_time"] == []
    assert body["tiers"] == [
        {"code": "free", "name": "Gratis", "companies": 0, "canceling": 0},
        {"code": "start", "name": "KI Start", "companies": 0, "canceling": 0},
        {"code": "pluss", "name": "KI Pluss", "companies": 0, "canceling": 0},
        {"code": "pro", "name": "KI Pro", "companies": 0, "canceling": 0},
        {"code": "ekspert", "name": "KI Ekspert", "companies": 0, "canceling": 0},
    ]
    assert body["invoices"] == {
        "issued": 0,
        "credit_notes": 0,
        "drafts": 0,
        "issued_last_30_days": 0,
    }
    assert body["ehf"] == {
        "sent": 0,
        "delivered": 0,
        "pending": 0,
        "failed": 0,
        "sent_last_30_days": 0,
        "received": 0,
        "companies_sending": 0,
        "companies_receiving": 0,
    }
    assert body["activity"] == {
        "vouchers": 0,
        "bilag": 0,
        "mva_filings": 0,
        "skattemelding_filings": 0,
        "aksjonaer_filings": 0,
        "aarsregnskap_filings": 0,
    }
    empty_window = {
        "total": 0,
        "by_kind": {"merking": 0, "dyp": 0, "revisor": 0, "rydding": 0},
        "by_status": {"done": 0, "failed": 0, "cancelled": 0, "running": 0, "queued": 0},
        "tokens_total": 0,
        "tokens_charged": 0,
    }
    assert body["ki_analyse"] == {
        "last_24h": empty_window,
        "last_7d": empty_window,
        "last_30d": empty_window,
        "tokens_total": 0,
        "tokens_charged": 0,
        "failures_by_code": {},
        "dropped_paragraphs": 0,
        "dyp_reports": 0,
        "revisor_reports": 0,
    }


def test_operator_stats_counts_companies_tiers_invoices_ehf_and_activity(
    client: TestClient, database_url: str, operator_key: str
) -> None:
    session = register(client, "drift-test@example.no", full_name="Drift Tester")
    org_id: int = session["memberships"][0]["organization_id"]

    alfa = _make_company(client, org_id, "910000004", "Alfa Drift AS")
    beta = _make_company(client, org_id, "910000012", "Beta Drift AS")
    gamma = _make_company(client, org_id, "915933149", "Gamma Drift AS")
    delta = _make_company(client, org_id, "910000020", "Delta Drift AS")
    closed_co = _make_company(client, org_id, "910000047", "Lukket Drift AS")

    now = utc_now()
    old = now - timedelta(days=45)

    async def seed(db: AsyncSession) -> None:
        # Confirm Alfa, close Lukket Drift AS, and add one deleted tombstone user.
        alfa_row = await db.scalar(select(Company).where(Company.id == alfa))
        closed_row = await db.scalar(select(Company).where(Company.id == closed_co))
        assert alfa_row is not None and closed_row is not None
        alfa_row.verified_at = now
        closed_row.verified_at = now
        closed_row.closed_at = now
        closed_row.retain_until = date(2031, 12, 31)

        db.add(
            User(
                email="tombstone@example.no",
                full_name="Slettet Bruker",
                is_active=False,
                deleted_at=now,
            )
        )

        # Subscriptions and legacy periods:
        # - Alfa: active KI Start subscription
        # - Beta: canceling KI Pro subscription + overlapping legacy KI Pluss period
        #   (subscription must win so Beta is counted once, under KI Pro)
        # - Gamma: no subscription, running legacy KI Pluss period
        # - Delta: expired KI Start subscription -> falls back to Gratis
        # - Lukket Drift AS: closed -> ignored by active tier counts
        db.add_all(
            [
                KiSubscription(
                    company_id=alfa,
                    plan="start",
                    status=KiSubscriptionStatus.ACTIVE.value,
                    weekly_value_nok=Decimal("9.00"),
                    price_excl_vat=Decimal("49.00"),
                    vat_amount=Decimal("12.25"),
                    price_incl_vat=Decimal("61.25"),
                    started_at=now - timedelta(days=5),
                    current_period_start=now - timedelta(days=5),
                    current_period_end=now + timedelta(days=25),
                    cancel_at_period_end=False,
                ),
                KiSubscription(
                    company_id=beta,
                    plan="pro",
                    status=KiSubscriptionStatus.CANCELING.value,
                    weekly_value_nok=Decimal("75.00"),
                    price_excl_vat=Decimal("399.00"),
                    vat_amount=Decimal("99.75"),
                    price_incl_vat=Decimal("498.75"),
                    started_at=now - timedelta(days=10),
                    current_period_start=now - timedelta(days=10),
                    current_period_end=now + timedelta(days=20),
                    cancel_at_period_end=True,
                    canceled_at=now - timedelta(days=1),
                ),
                KiPeriod(
                    company_id=beta,
                    plan="pluss",
                    status=KiPeriodStatus.PAID.value,
                    reference="ref-beta-legacy",
                    mollie_mode="live",
                    amount=Decimal("186.25"),
                    vat_amount=Decimal("37.25"),
                    value_allowance_nok=Decimal("112.00"),
                    starts_at=now - timedelta(days=3),
                    ends_at=now + timedelta(days=27),
                    paid_at=now - timedelta(days=3),
                ),
                KiPeriod(
                    company_id=gamma,
                    plan="pluss",
                    status=KiPeriodStatus.PAID.value,
                    reference="ref-gamma-legacy",
                    mollie_mode="live",
                    amount=Decimal("186.25"),
                    vat_amount=Decimal("37.25"),
                    value_allowance_nok=Decimal("112.00"),
                    starts_at=now - timedelta(days=2),
                    ends_at=now + timedelta(days=28),
                    paid_at=now - timedelta(days=2),
                ),
                KiSubscription(
                    company_id=delta,
                    plan="start",
                    status=KiSubscriptionStatus.ACTIVE.value,
                    weekly_value_nok=Decimal("9.00"),
                    price_excl_vat=Decimal("49.00"),
                    vat_amount=Decimal("12.25"),
                    price_incl_vat=Decimal("61.25"),
                    started_at=now - timedelta(days=40),
                    current_period_start=now - timedelta(days=40),
                    current_period_end=now - timedelta(days=10),
                    cancel_at_period_end=False,
                ),
                KiSubscription(
                    company_id=closed_co,
                    plan="pro",
                    status=KiSubscriptionStatus.ACTIVE.value,
                    weekly_value_nok=Decimal("75.00"),
                    price_excl_vat=Decimal("399.00"),
                    vat_amount=Decimal("99.75"),
                    price_incl_vat=Decimal("498.75"),
                    started_at=now - timedelta(days=5),
                    current_period_start=now - timedelta(days=5),
                    current_period_end=now + timedelta(days=25),
                    cancel_at_period_end=False,
                ),
            ]
        )

        # Posted vouchers for Alfa and Beta (so with_books == 2), plus one unposted draft.
        alfa_journal = Journal(
            company_id=alfa, journal_id="SALG", description="Salg", journal_type="salg"
        )
        beta_journal = Journal(
            company_id=beta, journal_id="SALG", description="Salg", journal_type="salg"
        )
        db.add_all([alfa_journal, beta_journal])
        await db.flush()
        db.add_all(
            [
                Transaction(
                    journal_id=alfa_journal.id,
                    transaction_id="1",
                    financial_year=2026,
                    period=11,
                    transaction_date=date(2026, 11, 1),
                    gl_posting_date=date(2026, 11, 1),
                    description="Salg",
                    posted_at=now,
                ),
                Transaction(
                    journal_id=beta_journal.id,
                    transaction_id="1",
                    financial_year=2026,
                    period=10,
                    transaction_date=date(2026, 10, 1),
                    gl_posting_date=date(2026, 10, 1),
                    description="Eldre salg",
                    posted_at=old,
                ),
                Transaction(
                    journal_id=beta_journal.id,
                    transaction_id="2",
                    financial_year=2026,
                    period=11,
                    transaction_date=date(2026, 11, 2),
                    gl_posting_date=date(2026, 11, 2),
                    description="Utkast",
                    posted_at=None,
                ),
            ]
        )

        # Sales documents: 2 issued invoices (1 recent, 1 older), 1 credit note, 1 draft.
        recent_inv = SalesDocument(
            company_id=alfa,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTSTEDT,
            document_number="1",
            buyer_name="Kunde En AS",
            seller_name="Alfa Drift AS",
            seller_orgnr="910000004",
            issued_at=now - timedelta(days=2),
        )
        old_inv = SalesDocument(
            company_id=beta,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTSTEDT,
            document_number="1",
            buyer_name="Kunde To AS",
            seller_name="Beta Drift AS",
            seller_orgnr="910000012",
            issued_at=old,
        )
        credit_note = SalesDocument(
            company_id=alfa,
            document_type=DocumentType.KREDITNOTA,
            status=InvoiceStatus.UTSTEDT,
            document_number="2",
            buyer_name="Kunde En AS",
            seller_name="Alfa Drift AS",
            seller_orgnr="910000004",
            issued_at=now - timedelta(days=1),
        )
        draft_inv = SalesDocument(
            company_id=alfa,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTKAST,
            document_number=None,
            buyer_name="Kunde Tre AS",
            seller_name="Alfa Drift AS",
            seller_orgnr="910000004",
            issued_at=None,
        )
        db.add_all([recent_inv, old_inv, credit_note, draft_inv])
        await db.flush()

        # Peppol registrations (Alfa sends + receives; closed company ignored).
        db.add_all(
            [
                PeppolRegistration(
                    company_id=alfa,
                    remote_company_id="1001",
                    orgnr="910000004",
                    verified_at=now,
                    receiving_enabled=True,
                    receiving_enabled_at=now,
                ),
                PeppolRegistration(
                    company_id=closed_co,
                    remote_company_id="1002",
                    orgnr="910000047",
                    verified_at=now,
                    receiving_enabled=True,
                    receiving_enabled_at=now,
                ),
            ]
        )

        # Outbound EHF: 2 delivered (1 recent, 1 old), 1 pending (recent), 1 failed.
        db.add_all(
            [
                PeppolTransmission(
                    company_id=alfa,
                    document_pk=recent_inv.id,
                    remote_document_id="tx-failed-1",
                    recipient="0192:999888777",
                    status=TransmissionStatus.FAILED,
                    sent_at=now - timedelta(days=2),
                ),
                PeppolTransmission(
                    company_id=alfa,
                    document_pk=recent_inv.id,
                    remote_document_id="tx-delivered-1",
                    recipient="0192:999888777",
                    status=TransmissionStatus.DELIVERED,
                    sent_at=now - timedelta(days=2),
                ),
                PeppolTransmission(
                    company_id=alfa,
                    document_pk=credit_note.id,
                    remote_document_id="tx-pending-1",
                    recipient="0192:999888777",
                    status=TransmissionStatus.PENDING,
                    sent_at=now - timedelta(days=1),
                ),
                PeppolTransmission(
                    company_id=beta,
                    document_pk=old_inv.id,
                    remote_document_id="tx-delivered-old",
                    recipient="0192:999888777",
                    status=TransmissionStatus.DELIVERED,
                    sent_at=old,
                ),
            ]
        )

        # Incoming EHF: 1 received document.
        db.add(
            PeppolIncomingDocument(
                company_id=alfa,
                transmission_id="in-1",
                document_type=IncomingDocumentType.FAKTURA,
                invoice_number="SUP-1",
                net_amount=Decimal("100.00"),
                vat_amount=Decimal("25.00"),
                gross_amount=Decimal("125.00"),
                seller_name="Leverandør AS",
                seller_peppol_id="0192:999888777",
                ehf_xml="<Invoice/>",
                ehf_sha256="a" * 64,
                received_at=now,
            )
        )

        # Filings: one filed and one unfiled of each type, so only filed rows count.
        db.add_all(
            [
                MvaFiling(
                    company_id=alfa,
                    year=2026,
                    period_type="toMaaneder",
                    period_index=1,
                    category="alminnelig",
                    status=MvaFilingStatus.MOTTATT.value,
                    reference="mva-1",
                    melding_xml="<mva/>",
                    content_hash="1" * 64,
                    fastsatt_merverdiavgift=Decimal("0.00"),
                    lines=[],
                    validation_status="gyldig",
                    validation_xml="<ok/>",
                ),
                MvaFiling(
                    company_id=alfa,
                    year=2026,
                    period_type="toMaaneder",
                    period_index=2,
                    category="alminnelig",
                    status=MvaFilingStatus.VALIDERT.value,
                    reference="mva-2",
                    melding_xml="<mva/>",
                    content_hash="2" * 64,
                    fastsatt_merverdiavgift=Decimal("0.00"),
                    lines=[],
                    validation_status="gyldig",
                    validation_xml="<ok/>",
                ),
                SkattemeldingFiling(
                    company_id=alfa,
                    year=2025,
                    status=SkattemeldingStatus.SENDT.value,
                    melding_id="SKI:1",
                    partsnummer=1234567890,
                    request_xml="<skatt/>",
                    content_hash="3" * 64,
                    answers={},
                    has_auditor=False,
                    aarsresultat=Decimal("0.00"),
                    skattemessig_resultat=Decimal("0.00"),
                    findings=[],
                    validation_status="gyldig",
                    validation_xml="<ok/>",
                ),
                SkattemeldingFiling(
                    company_id=beta,
                    year=2025,
                    status=SkattemeldingStatus.VALIDERT.value,
                    melding_id="SKI:2",
                    partsnummer=1234567891,
                    request_xml="<skatt/>",
                    content_hash="4" * 64,
                    answers={},
                    has_auditor=False,
                    aarsresultat=Decimal("0.00"),
                    skattemessig_resultat=Decimal("0.00"),
                    findings=[],
                    validation_status="gyldig",
                    validation_xml="<ok/>",
                ),
                AksjonaerFiling(
                    company_id=alfa,
                    share_class_code="01",
                    year=2025,
                    status=AksjonaerFilingStatus.BEKREFTET.value,
                    hovedskjema_xml="<rf1086/>",
                    content_hash="5" * 64,
                    idempotency_key="idem-1",
                    hovedskjema_id="rf-1",
                    findings=[],
                ),
                AksjonaerFiling(
                    company_id=beta,
                    share_class_code="01",
                    year=2025,
                    status=AksjonaerFilingStatus.SENDT.value,
                    hovedskjema_xml="<rf1086/>",
                    content_hash="6" * 64,
                    idempotency_key="idem-2",
                    hovedskjema_id="rf-2",
                    findings=[],
                ),
                AarsregnskapFiling(
                    company_id=alfa,
                    year=2025,
                    status=AarsregnskapFilingStatus.SIGNERT.value,
                    auth_method="id_porten",
                    content_hash="7" * 64,
                    aarsresultat=Decimal("0.00"),
                    sum_eiendeler=Decimal("0.00"),
                    sum_egenkapital=Decimal("0.00"),
                    hovedskjema_xml="<rr0002/>",
                    underskjema_xml="<noter/>",
                ),
                AarsregnskapFiling(
                    company_id=beta,
                    year=2025,
                    status=AarsregnskapFilingStatus.KLARGJORT.value,
                    auth_method="id_porten",
                    content_hash="8" * 64,
                    aarsresultat=Decimal("0.00"),
                    sum_eiendeler=Decimal("0.00"),
                    sum_egenkapital=Decimal("0.00"),
                    hovedskjema_xml="<rr0002/>",
                    underskjema_xml="<noter/>",
                ),
            ]
        )

        # KI analysis runs spanning 24h, 7d, 30d and >30d, plus dyp & revisor reports.
        r_24h_dyp = KiRun(
            company_id=alfa,
            kind=RunKind.DYP.value,
            status=RunStatus.DONE.value,
            requested_level="thinking",
            tokens_total=1200,
            tokens_charged=900,
            notices=[],
            created_at=now - timedelta(hours=3),
            finished_at=now - timedelta(hours=3),
        )
        r_24h_fail = KiRun(
            company_id=beta,
            kind=RunKind.MERKING.value,
            status=RunStatus.FAILED.value,
            requested_level="free",
            tokens_total=100,
            tokens_charged=0,
            error_code="ki_unavailable",
            notices=[],
            created_at=now - timedelta(hours=12),
            finished_at=now - timedelta(hours=12),
        )
        r_7d_rev = KiRun(
            company_id=alfa,
            kind=RunKind.REVISOR.value,
            status=RunStatus.DONE.value,
            requested_level="medium",
            tokens_total=800,
            tokens_charged=500,
            notices=[],
            created_at=now - timedelta(days=3),
            finished_at=now - timedelta(days=3),
        )
        r_30d_rydd = KiRun(
            company_id=gamma,
            kind=RunKind.RYDDING.value,
            status=RunStatus.CANCELLED.value,
            requested_level="free",
            tokens_total=50,
            tokens_charged=0,
            error_code="ki_turned_off",
            notices=[],
            created_at=now - timedelta(days=15),
            finished_at=now - timedelta(days=15),
        )
        r_old_running = KiRun(
            company_id=delta,
            kind=RunKind.DYP.value,
            status=RunStatus.DONE.value,
            requested_level="free",
            tokens_total=400,
            tokens_charged=0,
            notices=[],
            created_at=old,
            finished_at=old,
        )
        db.add_all([r_24h_dyp, r_24h_fail, r_7d_rev, r_30d_rydd, r_old_running])
        await db.flush()
        db.add_all(
            [
                KiReport(
                    company_id=alfa,
                    run_id=r_24h_dyp.id,
                    kind=RunKind.DYP.value,
                    period_from=date(2026, 1, 1),
                    period_to=date(2026, 11, 1),
                    input_hash="a" * 64,
                    prompt_version=1,
                    schema_version=1,
                    requested_level="thinking",
                    level="thinking",
                    model="fake-thinking",
                    body={
                        "overskrift": "HEMMELIG_PROSA_ALFA",
                        "sammendrag": "Skal aldri lekke til /drift/",
                        "avsnitt": [],
                        "forslag": [],
                        "dropped_paragraphs": 2,
                    },
                ),
                KiReport(
                    company_id=delta,
                    run_id=r_old_running.id,
                    kind=RunKind.DYP.value,
                    period_from=date(2026, 1, 1),
                    period_to=date(2026, 9, 1),
                    input_hash="b" * 64,
                    prompt_version=1,
                    schema_version=1,
                    requested_level="free",
                    level="free",
                    model="fake-free",
                    body={
                        "overskrift": "HEMMELIG_PROSA_DELTA",
                        "sammendrag": "",
                        "avsnitt": [],
                        "forslag": [],
                        "dropped_paragraphs": 3,
                    },
                ),
                KiReport(
                    company_id=alfa,
                    run_id=r_7d_rev.id,
                    kind=RunKind.REVISOR.value,
                    period_from=date(2026, 1, 1),
                    period_to=date(2026, 11, 1),
                    input_hash="c" * 64,
                    prompt_version=1,
                    schema_version=1,
                    requested_level="medium",
                    level="medium",
                    model="fake-medium",
                    body={"overskrift": "HEMMELIG_REVISOR", "sammendrag": "", "funn": []},
                ),
            ]
        )

    _in_database(database_url, seed)

    response = client.get(STATS, headers=_as(operator_key))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["companies"] == {
        "active": 4,
        "verified": 1,
        "with_books": 2,
        "closed": 1,
        "users": 1,
    }
    assert len(body["companies_over_time"]) >= 1
    assert body["companies_over_time"][-1]["active"] == 4
    assert body["companies_over_time"][-1]["verified"] == 1
    assert sum(p["created"] for p in body["companies_over_time"]) == 5
    assert sum(p["closed"] for p in body["companies_over_time"]) == 1
    assert body["tiers"] == [
        {"code": "free", "name": "Gratis", "companies": 1, "canceling": 0},
        {"code": "start", "name": "KI Start", "companies": 1, "canceling": 0},
        {"code": "pluss", "name": "KI Pluss", "companies": 1, "canceling": 0},
        {"code": "pro", "name": "KI Pro", "companies": 1, "canceling": 1},
        {"code": "ekspert", "name": "KI Ekspert", "companies": 0, "canceling": 0},
    ]
    assert sum(t["companies"] for t in body["tiers"]) == body["companies"]["active"]
    assert body["invoices"] == {
        "issued": 2,
        "credit_notes": 1,
        "drafts": 1,
        "issued_last_30_days": 1,
    }
    assert body["ehf"] == {
        "sent": 3,
        "delivered": 2,
        "pending": 1,
        "failed": 1,
        "sent_last_30_days": 2,
        "received": 1,
        "companies_sending": 1,
        "companies_receiving": 1,
    }
    assert body["activity"] == {
        "vouchers": 2,
        "bilag": 0,
        "mva_filings": 1,
        "skattemelding_filings": 1,
        "aksjonaer_filings": 1,
        "aarsregnskap_filings": 1,
    }
    assert body["ki_analyse"] == {
        "last_24h": {
            "total": 2,
            "by_kind": {"merking": 1, "dyp": 1, "revisor": 0, "rydding": 0},
            "by_status": {"done": 1, "failed": 1, "cancelled": 0, "running": 0, "queued": 0},
            "tokens_total": 1300,
            "tokens_charged": 900,
        },
        "last_7d": {
            "total": 3,
            "by_kind": {"merking": 1, "dyp": 1, "revisor": 1, "rydding": 0},
            "by_status": {"done": 2, "failed": 1, "cancelled": 0, "running": 0, "queued": 0},
            "tokens_total": 2100,
            "tokens_charged": 1400,
        },
        "last_30d": {
            "total": 4,
            "by_kind": {"merking": 1, "dyp": 1, "revisor": 1, "rydding": 1},
            "by_status": {"done": 2, "failed": 1, "cancelled": 1, "running": 0, "queued": 0},
            "tokens_total": 2150,
            "tokens_charged": 1400,
        },
        "tokens_total": 2550,
        "tokens_charged": 1400,
        "failures_by_code": {"ki_turned_off": 1, "ki_unavailable": 1},
        "dropped_paragraphs": 5,
        "dyp_reports": 2,
        "revisor_reports": 1,
    }
    # Deployment counts only: no company name, orgnr, email, or report prose may appear.
    for secret in (
        "Alfa Drift AS",
        "Beta Drift AS",
        "910000004",
        "drift-test@example.no",
        "HEMMELIG_PROSA_ALFA",
        "HEMMELIG_PROSA_DELTA",
        "HEMMELIG_REVISOR",
    ):
        assert secret not in response.text


def test_operator_stats_companies_over_time_tracks_growth_verification_and_closure(
    client: TestClient, database_url: str, operator_key: str
) -> None:
    """Daily company series tracks active, verified, created and closed by Europe/Oslo day."""
    from myntos.domain.operator import stats as operator_stats

    session = register(client, "growth-test@example.no", full_name="Growth Tester")
    org_id: int = session["memberships"][0]["organization_id"]

    co_a = _make_company(client, org_id, "910000004", "Dag En AS")
    co_b = _make_company(client, org_id, "910000012", "Midnatt Oslo AS")
    co_c = _make_company(client, org_id, "915933149", "Stengt Etter Bekreftelse AS")
    co_d = _make_company(client, org_id, "910000020", "Samme Dag Stengt AS")

    async def seed(db: AsyncSession) -> None:
        rows = {
            c.id: c
            for c in (
                await db.scalars(select(Company).where(Company.id.in_([co_a, co_b, co_c, co_d])))
            )
        }
        # Co A: created Nov 26, verified Nov 28, stays open.
        rows[co_a].created_at = datetime(2026, 11, 26, 10, 0, tzinfo=UTC)
        rows[co_a].verified_at = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)

        # Co B: created Nov 26 23:30 UTC == Nov 27 00:30 CET (Europe/Oslo), unverified, stays open.
        rows[co_b].created_at = datetime(2026, 11, 26, 23, 30, tzinfo=UTC)

        # Co C: created Nov 27, verified Nov 27, closed Nov 29 (drops from both active & verified).
        rows[co_c].created_at = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
        rows[co_c].verified_at = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
        rows[co_c].closed_at = datetime(2026, 11, 29, 11, 0, tzinfo=UTC)
        rows[co_c].retain_until = date(2031, 12, 31)

        # Co D: created, verified and closed on Nov 28 (net 0 active & 0 verified at end of day).
        rows[co_d].created_at = datetime(2026, 11, 28, 8, 0, tzinfo=UTC)
        rows[co_d].verified_at = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)
        rows[co_d].closed_at = datetime(2026, 11, 28, 16, 0, tzinfo=UTC)
        rows[co_d].retain_until = date(2031, 12, 31)

    _in_database(database_url, seed)

    fixed_now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    collected: list[operator_stats.CompanyHistoryPoint] = []

    async def read_stats(db: AsyncSession) -> None:
        summary = await operator_stats.collect_stats(db, now=fixed_now)
        collected.extend(summary.companies_over_time)
        assert summary.companies.active == 2
        assert summary.companies.verified == 1
        assert summary.companies.closed == 2

    _in_database(database_url, read_stats)

    assert [(p.day.isoformat(), p.active, p.verified, p.created, p.closed) for p in collected] == [
        ("2026-11-26", 1, 0, 1, 0),
        ("2026-11-27", 3, 1, 2, 0),
        ("2026-11-28", 3, 2, 1, 1),
        ("2026-11-29", 2, 1, 0, 1),
        ("2026-11-30", 2, 1, 0, 0),
    ]

    # Also verify the HTTP route returns the series without leaking company names.
    response = client.get(STATS, headers=_as(operator_key))
    assert response.status_code == 200, response.text
    payload = response.json()
    series = payload["companies_over_time"]
    assert series[0]["date"] == "2026-11-26"
    assert series[-1]["active"] == payload["companies"]["active"] == 2
    assert series[-1]["verified"] == payload["companies"]["verified"] == 1
    for secret in ("Dag En AS", "Midnatt Oslo AS", "Stengt Etter Bekreftelse AS"):
        assert secret not in response.text
