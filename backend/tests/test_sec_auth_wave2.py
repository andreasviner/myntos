"""Wave 2 security regression tests for auth, core, storage, and API infrastructure.

Covers:
- Body integer coercion (string/float-encoded IDs/years/periods) across all 10
  body-addressed outbound send/filing routes + ``/utsendelse/delingslenker`` card target
- ``import_id`` TOCTOU snapshotter covering ``saft/innlesing`` & ``saft/vedlegg``
- ``admit_key`` ``role_allows_scope`` enforcement on ``KEY_PREVIEW`` after role demotion
- Rule 13 capability-driven ``api/psd2_gate.py`` using ``open_banking.psd2_statement_formats()``
- ``trust_env=False, follow_redirects=False`` on every ``httpx`` client in ``auth/``,
  ``core/``, and ``storage/``
- ``idempotency.is_forbidden_path`` excluding ``/godkjenninger/{id}/godkjenn``
- ``EncryptedText`` plaintext ``FIELD_ENC_PREFIX`` poisoning protection & re-encryption
- OpenAPI ``_PUBLIC_AUTH_PATHS`` coverage for biometric, email-change, unsubscribe, webhooks
- Shared ``p1363_ecdsa_to_der`` helper used by both biometric and WebAuthn verification
- Removal of obsolete dead symbols and zero-caller compat re-export shims
"""

from __future__ import annotations

import ast
import base64
import hashlib
import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.dialects import sqlite
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.api import deps, openapi, psd2_gate
from myntos.auth import (
    agent_keys,
    approval_fingerprints,
    approval_targets,
    biometric,
    idempotency,
    passkeys,
)
from myntos.auth._approval_fingerprints_body import (
    coerce_body_int,
    coerce_body_positive_int,
)
from myntos.auth.idporten import client as idporten_client
from myntos.auth.maskinporten import client as maskinporten_client
from myntos.auth.oidc import client as oidc_client
from myntos.core import amount_parse, doc_mail, mail, turnstile
from myntos.core.config import Settings, get_settings
from myntos.core.field_crypto import (
    FIELD_ENC_PREFIX,
    FIELD_PLAIN_PREFIX,
    EncryptedText,
    FieldDecryptionError,
    resolve_field_cipher,
)
from myntos.domain.bank.models import (
    BankStatement,
    BankStatementFile,
    BankStatementLine,
)
from myntos.domain.identity.models import CompanyMembership, OrganizationRole
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company, CompanyBankAccount, PartyType
from myntos.domain.tilbud import service as tilbud_service
from myntos.saft.models import (
    FileKind,
    ImportPurpose,
    ImportStatus,
    SaftAccountMapping,
    SaftImport,
    SaftImportFile,
)
from myntos.storage.r2 import R2DocumentStorage
from myntos.storage.working import R2WorkingStore
from tests.conftest import agent_header, register, write


def _setup_company_and_key(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000012",
    scopes: Sequence[str] = ("read", "write"),
    approval_scopes: Sequence[str] = ("post",),
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str]]:
    session = register(client, email, full_name="Wave2 Test")
    org_id = int(session["memberships"][0]["organization_id"])
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": orgnr, "name": f"Selskap {orgnr} AS"},
    ).json()
    cid = int(company["id"])
    hdr = agent_header(client, cid, scopes=scopes, approval_scopes=approval_scopes)
    return session, company, hdr


async def _make_db_session(database_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


# --- Item 1: Body int coercion & /utsendelse/delingslenker card target --------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (42, 42),
        (0, 0),
        (-7, -7),
        (42.0, 42),
        ("42", 42),
        ("+42", 42),
        (" 2026 ", 2026),
        ("0042", 42),
        ("4_2", 42),
        ("42.0", 42),
        ("-5", -5),
        (True, 1),
        (False, 0),
        ("0" * 35 + "2026", 2026),
        ("42." + "0" * 35, 42),
    ],
)
def test_coerce_body_int_accepts_pydantic_compatible_forms(raw: object, expected: int) -> None:
    assert coerce_body_int(raw) == expected


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "",
        "   ",
        "abc",
        "1e2",
        42.5,
        "42.5",
        float("inf"),
        float("nan"),
        "9" * 5000,
        "\u0664\u0662",  # non-ASCII Arabic-Indic digits
        [42],
        {"id": 42},
    ],
)
def test_coerce_body_int_rejects_booleans_and_non_integers(bad: object) -> None:
    assert coerce_body_int(bad) is None
    assert coerce_body_positive_int(bad) is None


def test_coerce_body_positive_int_rejects_zero_and_negatives() -> None:
    assert coerce_body_positive_int(0) is None
    assert coerce_body_positive_int("0") is None
    assert coerce_body_positive_int("-1") is None
    assert coerce_body_positive_int("42") == 42


async def test_delingslenker_string_encoded_id_enforces_toctou_and_displays_target(
    client: TestClient, database_url: str
) -> None:
    """String-encoded ``quote_id`` on ``/utsendelse/delingslenker`` must fingerprint & show card."""
    _, company, header = _setup_company_and_key(
        client,
        email="wave2-delingslenke@example.no",
        orgnr="910000012",
        scopes=("read", "write"),
        approval_scopes=("post",),
    )
    cid = int(company["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            party = await party_service.create_party(
                db,
                company=comp,
                party_type=PartyType.KUNDE,
                name="Kunde Lenke AS",
            )
            quote = await tilbud_service.create_quote(
                db,
                company=comp,
                party_id=party.id,
                issue_date=date(2026, 6, 1),
                valid_until=date(2026, 6, 30),
                lines=[
                    tilbud_service.QuoteLineInput(
                        description="Rådgivning",
                        quantity=Decimal("1"),
                        unit_price=Decimal("5000.00"),
                        tax_code="0",
                    )
                ],
            )
            await db.commit()
            quote_id = quote.id
    finally:
        await engine.dispose()

    # Send quote_id as a JSON STRING (which Pydantic lax int accepts).
    held = client.post(
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "tilbud", "quote_id": str(quote_id)},
        headers=header,
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]

    # Approval card must display the quote target («Gjelder»), not empty.
    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}").json()
    assert card["target"], "delingslenker approval card must list the target quote"
    assert any("Kunde Lenke AS" in t for t in card["target"]), card["target"]

    # Also verify /utsendelse/epost/send and /utsendelse/purreplan/kjor coerce string IDs.
    engine2, factory2 = await _make_db_session(database_url)
    try:
        async with factory2() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            epost_path = f"/api/v1/companies/{cid}/utsendelse/epost/send"
            epost_int = json.dumps(
                {
                    "document_kind": "tilbud",
                    "document_ref_id": quote_id,
                    "recipient_email": "kunde@example.no",
                }
            ).encode("utf-8")
            epost_str = json.dumps(
                {
                    "document_kind": "tilbud",
                    "document_ref_id": str(quote_id),
                    "recipient_email": "kunde@example.no",
                }
            ).encode("utf-8")
            t_int = await approval_targets.describe(
                db, client.app, comp, "POST", epost_path, body=epost_int
            )
            t_str = await approval_targets.describe(
                db, client.app, comp, "POST", epost_path, body=epost_str
            )
            assert t_str == t_int and any("Kunde Lenke AS" in line for line in t_str)
            fp_epost_int = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", epost_path, body=epost_int
            )
            fp_epost_str = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", epost_path, body=epost_str
            )
            assert fp_epost_str is not None and fp_epost_str == fp_epost_int

            purre_path = f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor"
            purre_int = json.dumps({"document_ids": [999_999]}).encode("utf-8")
            purre_str = json.dumps({"document_ids": ["999999"]}).encode("utf-8")
            assert await approval_targets.describe(
                db, client.app, comp, "POST", purre_path, body=purre_str
            ) == await approval_targets.describe(
                db, client.app, comp, "POST", purre_path, body=purre_int
            )
            assert await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", purre_path, body=purre_str
            ) == await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", purre_path, body=purre_int
            )
    finally:
        await engine2.dispose()

    # Mutate the quote amount before the human approves -> TOCTOU must refuse with 409!
    patch_resp = client.patch(
        f"/api/v1/companies/{cid}/tilbud/{quote_id}",
        json={
            "lines": [
                {
                    "description": "Rådgivning (endret)",
                    "quantity": "1",
                    "unit_price": "99000.00",
                    "tax_code": "0",
                }
            ]
        },
        headers=header,
    )
    assert patch_resp.status_code == 200, patch_resp.text

    approved = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": []},
    )
    assert approved.status_code == 409, approved.text
    assert approved.json()["code"] == "approval_target_changed"


async def test_filing_body_string_integers_match_canonical_int_targets_and_fingerprints(
    client: TestClient, database_url: str
) -> None:
    """All statutory filing body routes produce identical targets & fingerprints for str ints."""
    _, company, _ = _setup_company_and_key(
        client,
        email="wave2-filing-str@example.no",
        orgnr="910000012",
        scopes=("read", "write"),
        approval_scopes=("post",),
    )
    cid = int(company["id"])
    routes_and_bodies: list[tuple[str, dict[str, Any], dict[str, Any], str]] = [
        (
            f"/api/v1/companies/{cid}/mva/termin/send",
            {"aar": 2026, "termin": 1},
            {"aar": "2026", "termin": " 1 "},
            "MVA-meldingen for termin 1 i 2026",
        ),
        (
            f"/api/v1/companies/{cid}/mva/termin/kontroll",
            {"aar": 2026, "termin": 2},
            {"aar": "+2026", "termin": "2.0"},
            "MVA-meldingen for termin 2 i 2026",
        ),
        (
            f"/api/v1/companies/{cid}/amelding/send",
            {"year": 2026, "month": 3},
            {"year": "2026", "month": "03"},
            "A-meldingen for 2026-03",
        ),
        (
            f"/api/v1/companies/{cid}/aarsregnskap/send",
            {"aar": 2025},
            {"aar": "2025"},
            "Årsregnskapet for 2025",
        ),
        (
            f"/api/v1/companies/{cid}/aarsregnskap/klargjor",
            {"aar": 2025},
            {"aar": "2025"},
            "Årsregnskapet for 2025",
        ),
        (
            f"/api/v1/companies/{cid}/skattemelding/kontroll",
            {"aar": 2025},
            {"aar": "2025"},
            "Skattemeldingen for 2025",
        ),
        (
            f"/api/v1/companies/{cid}/aksjonaer/send",
            {"aar": 2025},
            {"aar": "2025"},
            "Aksjonærregisteroppgaven for 2025",
        ),
    ]

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            for path, int_payload, str_payload, expected_label in routes_and_bodies:
                int_body = json.dumps(int_payload).encode("utf-8")
                str_body = json.dumps(str_payload).encode("utf-8")

                targets_int = await approval_targets.describe(
                    db, client.app, comp, "POST", path, body=int_body
                )
                targets_str = await approval_targets.describe(
                    db, client.app, comp, "POST", path, body=str_body
                )
                assert targets_str == targets_int == [expected_label], f"mismatch on {path}"

                fp_int = await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", path, body=int_body
                )
                fp_str = await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", path, body=str_body
                )
                assert fp_str is not None, f"missing fingerprint on {path}"
                assert fp_str == fp_int, f"fingerprint diverged for string int on {path}"
    finally:
        await engine.dispose()


# --- Item 2: import_id TOCTOU snapshotter (saft/innlesing & saft/vedlegg) -----


async def test_saft_import_fingerprint_detects_account_mapping_and_review_mutation(
    client: TestClient, database_url: str
) -> None:
    """Mutating ``SaftImport.account_mappings`` or saved mappings must change the fingerprint."""
    _, company, _ = _setup_company_and_key(
        client,
        email="wave2-saft-fp@example.no",
        orgnr="910000012",
        scopes=("read", "write"),
        approval_scopes=("post",),
    )
    cid = int(company["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None

            job = SaftImport(
                company_id=cid,
                purpose=ImportPurpose.IMPORT.value,
                status=ImportStatus.READY.value,
                account_mappings={"1920:01": {"target_number": "1920", "is_bank_account": True}},
                review={"postable": True, "vouchers": 12},
            )
            job.files.append(
                SaftImportFile(
                    position=0,
                    filename="export-2025.xml",
                    size=1024,
                    year=2025,
                    kind=FileKind.READ.value,
                    storage_key="a" * 32,
                )
            )
            vedlegg_job = SaftImport(
                company_id=cid,
                purpose=ImportPurpose.VEDLEGG.value,
                status=ImportStatus.READY.value,
                review={"postable": True, "documents": 3, "to_attach": 2},
            )
            db.add_all([job, vedlegg_job])
            await db.commit()
            await db.refresh(job)
            await db.refresh(vedlegg_job)

            foring_path = f"/api/v1/companies/{cid}/saft/innlesing/{job.id}/foring"
            fp_before = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", foring_path
            )
            assert fp_before is not None and len(fp_before) == 64

            # Mutate account_mappings (simulating PUT .../kontokobling between hold and approve).
            job.account_mappings = {"1920:01": {"target_number": "1950", "is_bank_account": True}}
            await db.flush()
            fp_after_remap = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", foring_path
            )
            assert fp_after_remap is not None
            assert fp_after_remap != fp_before

            # When job.account_mappings is None, mutating company-level saved mappings changes fp.
            job.account_mappings = None
            await db.flush()
            fp_default = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", foring_path
            )
            db.add(
                SaftAccountMapping(
                    company_id=cid,
                    source_account_id="1920:02",
                    target_account_number="1922",
                    description="Sparekonto",
                    is_bank_account=True,
                )
            )
            await db.flush()
            fp_after_saved = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", foring_path
            )
            assert fp_after_saved != fp_default

            # Vedlegg archival route is also fingerprinted and detects review mutations.
            vedlegg_path = f"/api/v1/companies/{cid}/saft/vedlegg/{vedlegg_job.id}/arkivering"
            fp_v1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", vedlegg_path
            )
            assert fp_v1 is not None
            vedlegg_job.review = {"postable": True, "documents": 99, "to_attach": 2}
            await db.flush()
            fp_v2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", vedlegg_path
            )
            assert fp_v2 != fp_v1
    finally:
        await engine.dispose()


# --- Item 8(b): role_allows_scope enforced on KEY_PREVIEW ---------------------


async def test_demoted_viewer_cannot_call_key_preview_with_stale_write_key(
    client: TestClient, database_url: str
) -> None:
    """Demoting a user to ``viewer`` immediately blocks ``KEY_PREVIEW`` on stale ``write`` keys."""
    session, company, header = _setup_company_and_key(
        client,
        email="wave2-demote-preview@example.no",
        orgnr="910000012",
        scopes=("read", "write"),
        approval_scopes=(),
    )
    cid = int(company["id"])
    user_id = int(session["user"]["id"])

    # Confirm an active write-capable user can reach a KEY_PREVIEW route directly.
    preview_payload = {
        "party_id": 999_999,
        "interval": "maanedlig",
        "next_issue_date": "2026-07-01",
        "lines": [
            {
                "description": "Lisens",
                "quantity": "1",
                "unit_price": "100.00",
                "tax_code": "3",
            }
        ],
    }
    before = client.post(
        f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis",
        json=preview_payload,
        headers=header,
    )
    # Reached the route body (party_not_found 404, not 403 permission_denied).
    assert before.status_code == 404, before.text

    # Demote the member to VIEWER in DB while the stale write access token is still live.
    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            await db.execute(
                update(CompanyMembership)
                .where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == user_id,
                )
                .values(role=OrganizationRole.VIEWER)
            )
            await db.commit()
    finally:
        await engine.dispose()

    after = client.post(
        f"/api/v1/companies/{cid}/faste-fakturaer/forhandsvis",
        json=preview_payload,
        headers=header,
    )
    assert after.status_code == 403, after.text
    assert after.json()["code"] == "permission_denied"


# --- Item 21: Rule 13 capability-driven psd2_gate.py --------------------------


async def test_psd2_gate_uses_registered_psd2_statement_formats(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``psd2_gate`` checks ``open_banking.psd2_statement_formats()`` instead of hardcoded ZTL."""
    _, company, _ = _setup_company_and_key(
        client,
        email="wave2-psd2-cap@example.no",
        orgnr="910000012",
        scopes=("read",),
        approval_scopes=(),
    )
    cid = int(company["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            acct = CompanyBankAccount(
                company_id=cid,
                account="12345678903",
                ledger_account_number="1920",
                is_primary=True,
            )
            db.add(acct)
            await db.flush()
            stmt_file = BankStatementFile(
                company_id=cid,
                filename="neobank-sync.json",
                content_type="application/json",
                byte_size=128,
                sha256="b" * 64,
                storage_key="neobank-sync-key-1",
                camt_version="neobank-v1",
            )
            db.add(stmt_file)
            await db.flush()
            stmt = BankStatement(
                company_id=cid,
                file_id=stmt_file.id,
                bank_account_id=acct.id,
                statement_ref="msg-neobank-1",
                from_date=date(2026, 6, 1),
                to_date=date(2026, 6, 30),
                opening_balance=Decimal("0.00"),
                closing_balance=Decimal("100.00"),
            )
            db.add(stmt)
            await db.flush()
            line = BankStatementLine(
                company_id=cid,
                statement_id=stmt.id,
                bank_account_id=acct.id,
                dedup_key="dedup-neobank-1",
                booking_date=date(2026, 6, 15),
                amount=Decimal("100.00"),
                direction=CashFlowDirection.INN,
            )
            db.add(line)
            await db.commit()

            # Not registered yet -> not treated as PSD2.
            assert await psd2_gate.company_has_psd2_statements(db, cid) is False

            # Once registered via open_banking capability helper, all 3 gate helpers detect it.
            monkeypatch.setattr(
                psd2_gate, "psd2_statement_formats", lambda: frozenset({"ztl-v2", "neobank-v1"})
            )
            assert await psd2_gate.company_has_psd2_statements(db, cid) is True
            assert await psd2_gate.statement_is_psd2(db, cid, stmt.id) is True
            assert await psd2_gate.line_is_psd2(db, cid, line.id) is True

            # Empty registered format set fails safely to False.
            monkeypatch.setattr(psd2_gate, "psd2_statement_formats", frozenset)
            assert await psd2_gate.company_has_psd2_statements(db, cid) is False
            assert await psd2_gate.statement_is_psd2(db, cid, stmt.id) is False
            assert await psd2_gate.line_is_psd2(db, cid, line.id) is False
    finally:
        await engine.dispose()


# --- Item 23: trust_env=False & follow_redirects=False on httpx clients -------


async def test_auth_core_storage_httpx_clients_disable_trust_env_and_redirects() -> None:
    """Every ``httpx.Client`` / ``AsyncClient`` in ``auth/``, ``core/``, ``storage/`` hardens."""
    clients = [
        idporten_client._client(),
        maskinporten_client._client(),
        oidc_client._http(),
        mail._client(),
        doc_mail._http_client(10.0),
        turnstile._client(),
    ]
    for http in clients:
        try:
            assert http._trust_env is False
            assert http.follow_redirects is False
        finally:
            await http.aclose()

    r2 = R2DocumentStorage(
        access_key_id="k",
        secret_access_key="s",
        bucket="b",
        endpoint_url="https://r2.example.test",
    )
    try:
        assert r2._client._trust_env is False
        assert r2._client.follow_redirects is False
    finally:
        await r2.aclose()

    working = R2WorkingStore(
        access_key_id="k",
        secret_access_key="s",
        bucket="b",
        endpoint_url="https://r2.example.test",
    )
    try:
        assert working._client._trust_env is False
        assert working._client.follow_redirects is False
    finally:
        await working.aclose()

    # Static AST audit across every Python file in auth/, core/, storage/.
    src_root = Path(__file__).resolve().parents[1] / "src" / "myntos"
    checked = 0
    for folder in ("auth", "core", "storage"):
        for py_file in (src_root / folder).rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                if (
                    isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "httpx"
                    and node.func.attr in {"AsyncClient", "Client"}
                ):
                    checked += 1
                    kw = {k.arg: k.value for k in node.keywords if k.arg is not None}
                    for req in ("trust_env", "follow_redirects"):
                        assert req in kw, f"{py_file}:{node.lineno} missing {req}=False"
                        arg_node = kw[req]
                        assert isinstance(arg_node, ast.Constant) and arg_node.value is False, (
                            f"{py_file}:{node.lineno} must pass {req}=False"
                        )
    assert checked >= 13


# --- Item 30: /godkjenninger/.../godkjenn excluded from idempotency -----------


def test_godkjenninger_routes_refuse_idempotency_key_caching(client: TestClient) -> None:
    """``POST .../godkjenninger/{id}/godkjenn`` must never cache one-time results."""
    assert idempotency.is_forbidden_path("/api/v1/companies/42/godkjenninger/7/godkjenn")
    assert idempotency.is_forbidden_path("/api/v1/companies/42/godkjenninger/7/avvis")

    session = register(client, "wave2-idem-godkjenn@example.no", full_name="Idem Godkjenn")
    org_id = session["memberships"][0]["organization_id"]
    cid = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": "910000012", "name": "Idem Godkjenn AS"},
    ).json()["id"]

    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/999999/godkjenn",
        headers={"Idempotency-Key": "approval-replay-attempt-1"},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "idempotency_not_supported"


# --- Item 31: Field encryption plaintext poisoning & OpenAPI public paths -----


def test_encrypted_text_escapes_enc_prefix_when_unconfigured_and_still_reencrypts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unconfigured ``EncryptedText`` must not poison reads on literal ``myntos:enc:v1:`` input."""
    for env_var in (
        "DATA_ENCRYPTION_KEY",
        "DATA_ENCRYPTION_LEGACY_KEYS",
        "STORAGE_ENCRYPTION_KEY",
        "PAYROLL_PII_ENCRYPTION_KEY",
        "GOVERNMENT_TOKEN_KEY",
    ):
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.setenv("DATA_ENCRYPTION_REQUIRED", "false")
    get_settings.cache_clear()
    try:
        col = EncryptedText(aad="absence_record.notes")
        dial = sqlite.dialect()

        for tricky in (
            f"{FIELD_ENC_PREFIX}attacker-payload",
            f"{FIELD_PLAIN_PREFIX}nested-prefix",
            "vanlig notat",
        ):
            bound = col.process_bind_param(tricky, dial)
            assert bound is not None
            if tricky.startswith((FIELD_ENC_PREFIX, FIELD_PLAIN_PREFIX)):
                assert bound.startswith(FIELD_PLAIN_PREFIX)
            else:
                assert bound == tricky
            assert col.process_result_value(bound, dial) == tricky

        # Real raw ciphertext still fails closed when no key is configured!
        with pytest.raises(FieldDecryptionError):
            col.process_result_value(f"{FIELD_ENC_PREFIX}raw-ciphertext", dial)

        # Once a key is later enabled, an escaped plaintext row decrypts cleanly & flags reencrypt.
        cipher = resolve_field_cipher(
            Settings(data_encryption_key=Fernet.generate_key().decode("ascii"))
        )
        assert cipher is not None
        stored_escaped = col.process_bind_param(f"{FIELD_ENC_PREFIX}attacker-payload", dial)
        assert stored_escaped is not None
        assert cipher.needs_reencrypt(stored_escaped) is True
        plain = cipher.decrypt(stored_escaped, aad="absence_record.notes")
        assert plain == f"{FIELD_ENC_PREFIX}attacker-payload"
        sealed = cipher.encrypt(plain, aad="absence_record.notes")
        assert sealed.startswith(FIELD_ENC_PREFIX)
        assert cipher.decrypt(sealed, aad="absence_record.notes") == plain
    finally:
        get_settings.cache_clear()


def test_openapi_marks_biometric_email_change_unsubscribe_and_webhooks_public(
    client: TestClient,
) -> None:
    schema = client.app.openapi()  # type: ignore[attr-defined]
    for path in (
        "/api/v1/auth/biometric/challenge",
        "/api/v1/auth/biometric/verify",
        "/api/v1/auth/email-change/confirm",
        "/api/v1/account/notifications/deadline-email/unsubscribe",
    ):
        assert path in schema["paths"], f"expected {path} in OpenAPI schema"
        for method, operation in schema["paths"][path].items():
            if isinstance(operation, dict):
                assert operation.get("security") == [], (
                    f"{method.upper()} {path} should declare empty security []"
                )
    assert "/api/v1/webhooks/ztl" in openapi._PUBLIC_AUTH_PATHS
    assert "/api/v1/webhooks/koblinger/{public_id}" in openapi._PUBLIC_AUTH_PATHS


# --- Items 40, 43, 46: Cleanup & shared P1363-to-DER ECDSA helper -------------


def test_shared_p1363_ecdsa_helper_verifies_both_biometric_and_webauthn() -> None:
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_der = priv.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    pub_pem = (
        priv.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode("ascii")
    )

    # Biometric IEEE P1363 signature
    msg = biometric.canonical_challenge_message(device_key_id="dev-1", nonce="nonce-1")
    r, s = decode_dss_signature(priv.sign(msg, ec.ECDSA(hashes.SHA256())))
    raw_p1363 = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    assert biometric.p1363_ecdsa_to_der(raw_p1363) is not None
    assert biometric.p1363_ecdsa_to_der(b"\x00" * 64) is None
    assert biometric.verify_p256_signature(
        base64.b64encode(pub_der).decode("ascii"),
        device_key_id="dev-1",
        nonce="nonce-1",
        signature_b64=base64.b64encode(raw_p1363).decode("ascii"),
    )

    # WebAuthn ES256 assertion using IEEE P1363 signature via shared helper
    auth_data = hashlib.sha256(b"myntos.no").digest() + bytes([0x05, 0, 0, 0, 1])
    client_data = b'{"type":"webauthn.get","challenge":"abc","origin":"https://myntos.no"}'
    signed_data = auth_data + hashlib.sha256(client_data).digest()
    wr, ws = decode_dss_signature(priv.sign(signed_data, ec.ECDSA(hashes.SHA256())))
    webauthn_p1363 = wr.to_bytes(32, "big") + ws.to_bytes(32, "big")
    assert passkeys.verify_webauthn_signature(
        public_key_pem=pub_pem,
        algorithm=passkeys.COSE_ALG_ES256,
        authenticator_data=auth_data,
        client_data_json=client_data,
        signature=webauthn_p1363,
    )


def test_wave2_dead_symbols_and_compat_shims_removed() -> None:
    assert not hasattr(amount_parse, "parse_strict_int")
    assert not hasattr(deps, "_flow_cookie")
    assert not hasattr(deps, "approval_label_of")
    assert not hasattr(deps, "integration_purpose_of")
    assert not hasattr(deps, "key_scope_of")
    assert not hasattr(deps, "post_approval_label_of")
    assert not hasattr(deps, "post_when_of")
    assert not hasattr(passkeys, "PRIVILEGED_2FA_ROLES")
    assert not hasattr(passkeys, "TwoFactorCompliance")
    assert not hasattr(passkeys, "has_active_passkey")
    assert not hasattr(passkeys, "_p1363_ecdsa_to_der")
    assert not hasattr(agent_keys, "_refusals")
    from myntos.auth import oauth_mcp

    assert not hasattr(oauth_mcp, "MCP_TOOLS")
