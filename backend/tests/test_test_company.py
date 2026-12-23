"""End-to-end tests for Fiken-style blank test companies (``Company.is_test``).

Covers:
- Creation (auto-generated example name, synthetic ``999xxxxxx`` orgnr,
  synthetic bank account, zero seeded entries, max-3 cap, real orgnr rejected,
  orgnr immutable on PATCH, empty setup steps, data sharing forced to ``none``).
- Invoicing & PDFs (B2B issuing without Peppol setup, ``TEST-`` document number,
  no KID, no EHF XML, PDF contains ``TESTFAKTURA``/``TESTKREDITNOTA``,
  ``Test (ikke fakturanr.)`` and watermark, EHF download blocked, email/share
  links and auto-send recurring templates blocked).
- Blocked external & government endpoints returning ``409 test_company_forbidden``
  (including English translations with ``Accept-Language: en``), while local
  Mottatt uploads/booking continue to work.
- Instant deletion even with posted vouchers/invoices/attachments (and storage
  blob removal) plus clean GDPR account erasure with no tombstone.
- Exclusion from operator stats real counts and inclusion in ``companies.test``.
- Alembic migration upgrade/downgrade round-trip on isolated SQLite.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from myntos.auth.operator import new_key
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.test_company import (
    MAX_TEST_COMPANIES_PER_USER,
    TEST_BANK_ACCOUNT,
    TEST_DOCUMENT_PREFIX,
)
from tests.conftest import PASSWORD, TEST_ORIGIN, register, write

THIS_YEAR = utc_now().year
DELIVERED = date(THIS_YEAR, 3, 14)
DUE = DELIVERED + timedelta(days=14)
CUSTOMER_ORGNR = "910000012"
REAL_ORGNR = "910000004"

# Minimal valid 1x1 PNG for attachment / mottatt upload checks.
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _create_test_company(
    client: TestClient, organization_id: int, **overrides: Any
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "organization_id": organization_id,
        "is_test": True,
        "first_financial_year": THIS_YEAR,
        "vat_registered": True,
        **overrides,
    }
    resp = write(client, "POST", "/api/v1/companies", json=payload)
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _create_real_company(
    client: TestClient, organization_id: int, *, orgnr: str = REAL_ORGNR, name: str = "Ekte AS"
) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": organization_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": THIS_YEAR,
            "vat_registered": True,
            "address_line": "Kirkegata 2",
            "postal_code": "0153",
            "city": "Oslo",
            "bank_account": "15062033158",
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


@pytest.fixture
def operator_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key, digest = new_key()
    monkeypatch.setenv("OPERATOR_KEY_SHA256", digest)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def test_create_test_company_defaults_cap_and_immutability(client: TestClient) -> None:
    session = register(client, "testco-create@example.no", full_name="Kari Test")
    org_id: int = session["memberships"][0]["organization_id"]

    # Auto-generated example name when name is omitted.
    first = _create_test_company(client, org_id)
    assert first["is_test"] is True
    assert first["name"]
    assert first["orgnr"] is not None
    assert first["orgnr"].startswith("999")
    assert validate_orgnr(first["orgnr"]) == first["orgnr"]
    assert first["bank_accounts"][0]["account"] == TEST_BANK_ACCOUNT
    assert first["organisation_form"] == "AS"
    assert first["in_foretaksregisteret"] is True
    assert first["vat_registered"] is True

    cid = first["id"]
    # Blank books: zero vouchers, zero parties, zero invoices, empty setup steps.
    assert client.get(f"/api/v1/companies/{cid}/bilag?aar={THIS_YEAR}").json()["vouchers"] == []
    assert client.get(f"/api/v1/companies/{cid}/parties").json() == []
    assert client.get(f"/api/v1/companies/{cid}/faktura").json() == []
    assert first["setup_pending_steps"] == []

    # GET /companies/{cid} exposes is_test=True.
    fetched = client.get(f"/api/v1/companies/{cid}").json()
    assert fetched["is_test"] is True

    # Data sharing is forced to none and cannot be turned on.
    assert fetched["data_sharing"] == "none"
    ds_put = write(client, "PUT", f"/api/v1/companies/{cid}/datadeling", json={"level": "usage"})
    assert ds_put.status_code == 409
    assert ds_put.json()["code"] == "test_company_forbidden"

    # Real orgnr rejected on creation.
    bad_org = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "is_test": True, "orgnr": REAL_ORGNR},
    )
    assert bad_org.status_code == 409
    assert bad_org.json()["code"] == "test_company_forbidden"

    # Changing orgnr on an existing test company is rejected.
    patch_org = write(client, "PATCH", f"/api/v1/companies/{cid}", json={"orgnr": REAL_ORGNR})
    assert patch_org.status_code == 409
    assert patch_org.json()["code"] == "test_company_forbidden"

    # Cap at MAX_TEST_COMPANIES_PER_USER (3), with custom ENK name allowed.
    second = _create_test_company(
        client, org_id, name="Mitt Øvingsforetak ENK", organisation_form="ENK"
    )
    assert second["name"] == "Mitt Øvingsforetak ENK"
    assert second["organisation_form"] == "ENK"
    assert second["orgnr"] != first["orgnr"]
    _create_test_company(client, org_id)

    fourth = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "is_test": True},
    )
    assert fourth.status_code == 409
    assert fourth.json()["code"] == "test_company_limit"
    assert str(MAX_TEST_COMPANIES_PER_USER) in fourth.json()["detail"]

    # Deleting one test company frees a slot immediately.
    deleted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/sletting",
        json={"company_name": first["name"], "password": PASSWORD},
    )
    assert deleted.status_code == 200
    assert deleted.json()["outcome"] == "deleted"

    replacement = _create_test_company(client, org_id)
    assert replacement["is_test"] is True


def test_test_company_invoicing_pdf_watermark_and_no_ehf(client: TestClient) -> None:
    session = register(client, "testco-faktura@example.no", full_name="Ola Faktura")
    org_id: int = session["memberships"][0]["organization_id"]
    company = _create_test_company(client, org_id)
    cid = company["id"]

    # B2B invoice draft & issue must work without Peppol setup.
    draft_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "buyer_name": "Kunde AS",
            "buyer_orgnr": CUSTOMER_ORGNR,
            "buyer_address_line": "Storgata 1",
            "buyer_postal_code": "0155",
            "buyer_city": "Oslo",
            "delivery_date": DELIVERED.isoformat(),
            "delivery_place": "Oslo",
            "due_date": DUE.isoformat(),
            "lines": [
                {
                    "description": "Testkonsulent",
                    "quantity": "2",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert draft_resp.status_code == 201, draft_resp.text
    doc_id: int = draft_resp.json()["id"]

    issued_resp = write(client, "POST", f"/api/v1/companies/{cid}/faktura/{doc_id}/utsted")
    assert issued_resp.status_code == 201, issued_resp.text
    issued = issued_resp.json()
    assert issued["document_number"].startswith(TEST_DOCUMENT_PREFIX)
    assert issued["payment_reference"] is None
    assert issued["has_ehf"] is False

    # PDF must show TESTFAKTURA, no statutory invoice number, and TEST watermark.
    pdf_resp = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}/pdf")
    assert pdf_resp.status_code == 200
    pdf_bytes = pdf_resp.content
    assert pdf_bytes.startswith(b"%PDF-1.4")
    assert b"TESTFAKTURA" in pdf_bytes
    assert b"Test \\(ikke fakturanr.\\)" in pdf_bytes
    assert b"TESTFORETAK" in pdf_bytes

    # EHF download, email send, and public share link are all forbidden.
    ehf_resp = client.get(f"/api/v1/companies/{cid}/faktura/{doc_id}/ehf")
    assert ehf_resp.status_code == 409
    assert ehf_resp.json()["code"] == "test_company_forbidden"

    mail_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/epost/send",
        json={
            "document_kind": "faktura",
            "document_ref_id": doc_id,
            "recipient_email": "kunde@example.no",
        },
    )
    assert mail_resp.status_code == 409
    assert mail_resp.json()["code"] == "test_company_forbidden"

    share_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "faktura", "sales_document_id": doc_id},
    )
    assert share_resp.status_code == 409
    assert share_resp.json()["code"] == "test_company_forbidden"

    # Credit note also gets TEST- prefix and TESTKREDITNOTA on PDF.
    cn_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{doc_id}/kreditnota",
        json={"note": "Testkreditering"},
    )
    assert cn_resp.status_code == 201, cn_resp.text
    cn = cn_resp.json()
    assert cn["document_number"].startswith(TEST_DOCUMENT_PREFIX)
    cn_pdf = client.get(f"/api/v1/companies/{cid}/faktura/{cn['id']}/pdf")
    assert cn_pdf.status_code == 200
    assert b"TESTKREDITNOTA" in cn_pdf.content


def test_test_company_blocks_external_integrations_and_allows_local_mottatt(
    client: TestClient,
) -> None:
    session = register(client, "testco-guards@example.no", full_name="Per Sikkerhet")
    org_id: int = session["memberships"][0]["organization_id"]
    company = _create_test_company(client, org_id)
    cid = company["id"]
    real = _create_real_company(client, org_id)

    # Blocked write/send endpoints -> 409 test_company_forbidden.
    blocked_calls: list[tuple[str, str, dict[str, Any] | None]] = [
        ("POST", f"/api/v1/companies/{cid}/bekreft", None),
        ("POST", f"/api/v1/companies/{cid}/hent", None),
        ("POST", f"/api/v1/companies/{cid}/peppol", None),
        ("POST", f"/api/v1/companies/{cid}/peppol/synkroniser", None),
        (
            "POST",
            f"/api/v1/companies/{cid}/webhooks",
            {"name": "Testhook", "url": "https://example.no/hook", "events": ["bilag.bokfort"]},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/invitations",
            {"email": "kollega@example.no", "role": "member"},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke",
            {
                "provider": "ztl",
                "redirect_uri": "https://myntos.no/bank/",
                "valid_days": 180,
            },
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/altinn/systembruker",
            {"resources": ["ske-mva-melding"]},
        ),
        ("POST", f"/api/v1/companies/{cid}/altinn/systembruker/oppdater", None),
        (
            "POST",
            f"/api/v1/companies/{cid}/mva/termin/kontroll",
            {"aar": THIS_YEAR, "termin": 1},
        ),
        ("POST", f"/api/v1/companies/{cid}/utvidet/toll/hent-fra-altinn", {"dry_run": True}),
    ]
    for method, path, body in blocked_calls:
        resp = write(client, method, path, json=body)
        assert resp.status_code == 409, f"{method} {path}: {resp.status_code} {resp.text}"
        assert resp.json()["code"] == "test_company_forbidden", f"{method} {path}: {resp.json()}"

    # English translation on Accept-Language: en.
    en_resp = client.post(
        f"/api/v1/companies/{cid}/peppol",
        headers={"Origin": TEST_ORIGIN, "Accept-Language": "en"},
    )
    assert en_resp.status_code == 409
    assert en_resp.json()["code"] == "test_company_forbidden"
    assert "test company" in en_resp.json()["detail"].lower()

    # Graceful read-only statuses report unavailable/disabled rather than 500/409.
    assert client.get(f"/api/v1/companies/{cid}/peppol").json()["available"] is False
    assert (
        client.get(f"/api/v1/companies/{cid}/utsendelse/epost/status").json()["configured"] is False
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/betalinger/bankkobling").json()["plan_allowed"]
        is False
    )
    toll_status = client.get(f"/api/v1/companies/{cid}/utvidet/toll/altinn-status").json()
    assert toll_status["available"] is False
    assert (
        client.get(f"/api/v1/companies/{cid}/fravaer/nav/status").json()["maskinporten_configured"]
        is False
    )

    mottak_settings = client.get(f"/api/v1/companies/{cid}/mottak/epost-innstillinger").json()
    assert mottak_settings["enabled"] is False
    assert mottak_settings["address"] == ""

    # Local Mottatt receipt upload still works on a test company!
    upload = client.post(
        f"/api/v1/companies/{cid}/mottak/last-opp",
        files=[("files", ("kvittering.png", TINY_PNG, "image/png"))],
        headers={"Origin": TEST_ORIGIN},
    )
    assert upload.status_code == 201, upload.text

    # Konsern forbids mixing test and real companies in the same group.
    grp = write(
        client,
        "POST",
        f"/api/v1/companies/{real['id']}/konsern/grupper",
        json={"name": "Konsern AS"},
    )
    assert grp.status_code == 201, grp.text
    gid = grp.json()["id"]
    mix = write(
        client,
        "POST",
        f"/api/v1/companies/{real['id']}/konsern/grupper/{gid}/medlemmer",
        json={"member_company_id": cid, "ownership_percent": "100", "role": "datter"},
    )
    assert mix.status_code == 409
    assert mix.json()["code"] == "test_company_forbidden"


def test_test_company_instant_delete_with_books_and_clean_erasure(
    client: TestClient, tmp_path: Path
) -> None:
    session = register(client, "testco-delete@example.no", full_name="Lise Slett")
    org_id: int = session["memberships"][0]["organization_id"]
    company = _create_test_company(client, org_id)
    cid = company["id"]

    # Post a real cash-flow voucher and attach a receipt file in storage.
    posted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": DELIVERED.isoformat(),
            "gross_amount": "500.00",
            "description": "Testkjøp penn og papir",
        },
    )
    assert posted.status_code == 201, posted.text

    att = client.post(
        f"/api/v1/companies/{cid}/mottak/last-opp",
        files=[("files", ("bilag.png", TINY_PNG, "image/png"))],
        headers={"Origin": TEST_ORIGIN},
    )
    assert att.status_code == 201, att.text

    # Verify files exist in local storage before deletion.
    storage_dir = tmp_path / "bilag"
    stored_before = [p for p in storage_dir.rglob("*") if p.is_file()]
    assert len(stored_before) >= 1

    # Closure plan MUST say outcome="deleted" and is_test=True despite posted books!
    plan = client.get(f"/api/v1/companies/{cid}/sletting").json()
    assert plan["outcome"] == "deleted"
    assert plan["is_test"] is True
    assert plan["retain_until"] is None
    assert THIS_YEAR in plan["years"]

    # Instant deletion removes company and stored blobs immediately.
    closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/sletting",
        json={"company_name": company["name"], "password": PASSWORD},
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["outcome"] == "deleted"
    assert client.get("/api/v1/companies/slettede").json() == []
    assert client.get(f"/api/v1/companies/{cid}").status_code == 404
    stored_after = [p for p in storage_dir.rglob("*") if p.is_file()]
    assert stored_after == []

    # Create another test company with posted books and verify account erasure leaves no tombstone.
    second = _create_test_company(client, org_id)
    cid2 = second["id"]
    posted2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid2}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": DELIVERED.isoformat(),
            "gross_amount": "250.00",
            "description": "Testkjøp før kontosletting",
        },
    )
    assert posted2.status_code == 201, posted2.text

    erasure_plan = client.get("/api/v1/account/erasure").json()
    assert erasure_plan["keeps_name"] is False
    assert len(erasure_plan["companies"]) == 1
    assert erasure_plan["companies"][0]["fate"] == "deleted"

    erased = write(
        client,
        "POST",
        "/api/v1/account/erasure",
        json={"password": PASSWORD, "confirmation": "testco-delete@example.no"},
    )
    assert erased.status_code == 204, erased.text


def test_operator_stats_exclude_test_companies(client: TestClient, operator_key: str) -> None:
    session = register(client, "testco-stats@example.no", full_name="Drift Bruker")
    org_id: int = session["memberships"][0]["organization_id"]

    real = _create_real_company(client, org_id)
    test_co = _create_test_company(client, org_id)

    # Post one voucher in each company.
    for cid in (real["id"], test_co["id"]):
        resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/cashflow",
            json={
                "type_code": "kontorrekvisita",
                "occurred_on": DELIVERED.isoformat(),
                "gross_amount": "100.00",
                "description": "Kjøp",
            },
        )
        assert resp.status_code == 201, resp.text

    stats = client.get(
        "/api/v1/drift/statistikk",
        headers={"Authorization": f"Bearer {operator_key}"},
    )
    assert stats.status_code == 200, stats.text
    body = stats.json()
    assert body["companies"]["active"] == 1
    assert body["companies"]["with_books"] == 1
    assert body["companies"]["test"] == 1
    assert body["activity"]["vouchers"] == 1


def test_alembic_migration_company_is_test_roundtrip(tmp_path: Path) -> None:
    """Upgrade a fresh SQLite DB to head, verify company.is_test, downgrade -1, re-upgrade."""
    backend_dir = Path(__file__).resolve().parents[1]
    db_file = tmp_path / "alembic-test.db"
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite+aiosqlite:///{db_file}",
    }
    env.pop("MYNTOS_DATABASE_URL", None)

    def _run_alembic(*args: str) -> None:
        proc = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "alembic", *args],
            cwd=backend_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"alembic {args} failed:\n{proc.stdout}\n{proc.stderr}"

    _run_alembic("upgrade", "b8f9a0b1c248")
    engine = sa.create_engine(f"sqlite:///{db_file}")
    try:
        cols = {c["name"] for c in sa.inspect(engine).get_columns("company")}
        assert "is_test" in cols
    finally:
        engine.dispose()

    _run_alembic("downgrade", "a7e8f9a0b147")
    engine = sa.create_engine(f"sqlite:///{db_file}")
    try:
        cols = {c["name"] for c in sa.inspect(engine).get_columns("company")}
        assert "is_test" not in cols
    finally:
        engine.dispose()

    _run_alembic("upgrade", "head")


def test_create_test_company_with_sample_data_as_vat_and_enk_non_vat(client: TestClient) -> None:
    session = register(client, "testco-seeded@example.no", full_name="Marte Eksempel")
    org_id: int = session["memberships"][0]["organization_id"]

    # Reject seed_sample_data=True on non-test companies.
    bad = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": REAL_ORGNR,
            "name": "Ekte AS",
            "seed_sample_data": True,
        },
    )
    assert bad.status_code == 422

    # 1. VAT-registered AS with sample data.
    seeded_as = _create_test_company(
        client,
        org_id,
        organisation_form="AS",
        vat_registered=True,
        seed_sample_data=True,
    )
    assert seeded_as["is_test"] is True
    assert seeded_as["agent_access_enabled"] is False
    cid_as = seeded_as["id"]

    parties = client.get(f"/api/v1/companies/{cid_as}/parties").json()
    assert len(parties) == 3
    vouchers = client.get(f"/api/v1/companies/{cid_as}/bilag?aar={THIS_YEAR}").json()["vouchers"]
    assert len(vouchers) == 5
    invoices = client.get(f"/api/v1/companies/{cid_as}/faktura").json()
    assert len(invoices) == 2
    assert all(inv["status"] == "utkast" for inv in invoices)
    assert all(inv["vat_total"] != "0.00" for inv in invoices)
    products = client.get(f"/api/v1/companies/{cid_as}/produkter").json()
    assert len(products) == 2

    # Seeded test company can still be deleted immediately with zero retention lock.
    deleted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid_as}/sletting",
        json={"company_name": seeded_as["name"], "password": PASSWORD},
    )
    assert deleted.status_code == 200
    assert deleted.json()["outcome"] == "deleted"

    # 2. Non-VAT ENK in a previous financial year with sample data.
    past_year = THIS_YEAR - 1
    seeded_enk = _create_test_company(
        client,
        org_id,
        organisation_form="ENK",
        vat_registered=False,
        first_financial_year=past_year,
        seed_sample_data=True,
    )
    cid_enk = seeded_enk["id"]
    enk_vouchers = client.get(f"/api/v1/companies/{cid_enk}/bilag?aar={past_year}").json()[
        "vouchers"
    ]
    assert len(enk_vouchers) == 5
    assert any("Privat innskudd" in v["description"] for v in enk_vouchers)
    enk_invoices = client.get(f"/api/v1/companies/{cid_enk}/faktura").json()
    assert len(enk_invoices) == 2
    assert all(inv["vat_total"] == "0.00" for inv in enk_invoices)
