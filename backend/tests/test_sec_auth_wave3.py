"""Wave 3 security regression tests for auth, core, and API infrastructure.

Covers:
- Pydantic ``TypeAdapter(int)`` / ``TypeAdapter(bool)`` body coercion parity
  (33+ char zero-padded ints, JSON booleans, ``revisor`` string/int booleans)
- ``OrganizationRole.FAKTURA`` allowed on ``POST .../forsendelse/oppdater``
- TOCTOU snapshotters & «Gjelder» card targets for all 7 mutable ``key_post``
  routes (``bokfor-regel``, ``bokfor-forslag``, ``godkjenn-flere``,
  ``koblinger/hendelser/bokfor-alle``, ``anlegg/avskrivning``,
  ``anlegg/regnskapsmessig/for``, ``mottak/koble-bilag``) and
  ``SkattemeldingValidationJob`` (``job_id``)
- Deeply nested JSON ``RecursionError`` safety across all 5 owned ``json.loads`` sites
- Dynamic ``AgentKeyScope.POST`` escalation & replay for direct bank connectors
  on ``POST .../koblinger/{connection_id}/synkroniser``
- Dead alias / private re-export cleanup and Rule 13 EN error translations
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.requests import Request

from myntos.api import deps, deps_key_admission, errors
from myntos.api.key_scopes import key_write
from myntos.auth import (
    approval_fingerprints,
    approval_targets,
    approvals,
    idempotency,
    oauth_mcp,
    passkeys,
)
from myntos.auth._approval_fingerprints_body import (
    coerce_body_bool,
    coerce_body_int,
    coerce_body_positive_int,
)
from myntos.auth.oidc.apple import parse_apple_form_user
from myntos.core.clock import utc_now
from myntos.core.error_messages_en import localize_text
from myntos.domain.anlegg import register as anlegg_register
from myntos.domain.bank import rules as bank_rules
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.koblinger.adapters import list_adapters
from myntos.domain.koblinger.adapters.bank import BankConnectorAdapter
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company, CompanyBankAccount, PartyType
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.tilbud import service as tilbud_service
from myntos.domain.timer.models import Project, TimeEntry, TimesheetPeriod
from myntos.skattemelding.models import SkattemeldingValidationJob
from tests.conftest import agent_header, register, write


def _setup_company_and_key(
    client: TestClient,
    *,
    email: str,
    scopes: Sequence[str] = ("read", "write"),
    approval_scopes: Sequence[str] = ("post",),
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str]]:
    session = register(client, email, full_name="Wave3 Test")
    org_id = int(session["memberships"][0]["organization_id"])
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": "910000012", "name": "Wave3 Test AS"},
    ).json()
    cid = int(company["id"])
    hdr = agent_header(client, cid, scopes=scopes, approval_scopes=approval_scopes)
    return session, company, hdr


async def _make_db_session(database_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


# --- Item 1: Pydantic TypeAdapter(int) & TypeAdapter(bool) parity -------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0" * 35 + "2026", 2026),
        ("0" * 32 + "1", 1),
        ("42." + "0" * 35, 42),
        (True, 1),
        (False, 0),
    ],
)
def test_coerce_body_int_matches_pydantic_long_zero_padded_and_bool(
    raw: object, expected: int
) -> None:
    assert coerce_body_int(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (True, True),
        (False, False),
        ("true", True),
        ("false", False),
        ("1", True),
        ("0", False),
        (1, True),
        (0, False),
        ("yes", True),
        ("on", True),
        ("off", False),
        ("no", False),
    ],
)
def test_coerce_body_bool_matches_pydantic_lax_bool(raw: object, expected: bool) -> None:
    assert coerce_body_bool(raw) is expected


async def test_long_zero_padded_id_and_string_bool_do_not_bypass_toctou(
    client: TestClient, database_url: str
) -> None:
    """33+ char zero-padded IDs and string ``revisor`` booleans keep TOCTOU & card intact."""
    _, company, header = _setup_company_and_key(client, email="wave3-padded-id@example.no")
    cid = int(company["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            party = await party_service.create_party(
                db, company=comp, party_type=PartyType.KUNDE, name="Padded Kunde AS"
            )
            quote = await tilbud_service.create_quote(
                db,
                company=comp,
                party_id=party.id,
                issue_date=date(2026, 6, 1),
                valid_until=date(2026, 6, 30),
                lines=[
                    tilbud_service.QuoteLineInput(
                        description="Tjeneste",
                        quantity=Decimal("1"),
                        unit_price=Decimal("2000.00"),
                        tax_code="0",
                    )
                ],
            )
            await db.commit()
            quote_id = quote.id

            # Skattemelding kontroll with 35-char padded year and string "true" revisor.
            skatt_path = f"/api/v1/companies/{cid}/skattemelding/kontroll"
            fp_canon = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "POST",
                skatt_path,
                body=json.dumps({"aar": 2025, "revisor": True}).encode("utf-8"),
            )
            fp_padded = await approval_fingerprints.compute_target_fingerprint(
                db,
                client.app,
                comp,
                "POST",
                skatt_path,
                body=json.dumps({"aar": "0" * 35 + "2025", "revisor": "true"}).encode("utf-8"),
            )
            assert fp_padded is not None and fp_padded == fp_canon
    finally:
        await engine.dispose()

    padded_id = "0" * 35 + str(quote_id)
    held = client.post(
        f"/api/v1/companies/{cid}/utsendelse/delingslenker",
        json={"document_kind": "tilbud", "quote_id": padded_id},
        headers=header,
    )
    assert held.status_code == 202, held.text
    approval_id = held.json()["approval_id"]
    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{approval_id}").json()
    assert card["target"] and any("Padded Kunde AS" in t for t in card["target"])

    # Mutate quote before approval -> TOCTOU must catch it even with 35-char padded ID!
    client.patch(
        f"/api/v1/companies/{cid}/tilbud/{quote_id}",
        json={
            "lines": [
                {
                    "description": "Endret",
                    "quantity": "1",
                    "unit_price": "90000.00",
                    "tax_code": "0",
                }
            ]
        },
        headers=header,
    )
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/godkjenninger/{approval_id}/godkjenn",
        json={"files": []},
    )
    assert res.status_code == 409, res.text
    assert res.json()["code"] == "approval_target_changed"


# --- Item 2: FAKTURA role allowed on POST .../forsendelse/oppdater ------------


def test_faktura_wall_allows_forsendelse_oppdater() -> None:
    assert deps_key_admission._is_allowed_faktura_path("POST", "/faktura/42/forsendelse/oppdater")


# --- Item 4 & #112 Item 1: Operational key_post TOCTOU + Gjelder targets ------


async def test_bank_rule_and_batch_proposals_fingerprint_detects_rule_mutation(
    client: TestClient, database_url: str
) -> None:
    """``bokfor-regel`` (explicit & empty body) and ``bokfor-forslag`` detect rule changes."""
    _, company, _ = _setup_company_and_key(client, email="wave3-bank-rule-fp@example.no")
    cid = int(company["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            acct = CompanyBankAccount(
                company_id=cid,
                account="12345678903",
                ledger_account_number="1920",
                is_primary=True,
            )
            db.add(acct)
            await db.flush()
            sfile = BankStatementFile(
                company_id=cid,
                filename="stmt.xml",
                content_type="application/xml",
                byte_size=100,
                sha256="c" * 64,
                storage_key="bank-rule-fp-1",
                camt_version="camt.053.001.02",
            )
            db.add(sfile)
            await db.flush()
            stmt = BankStatement(
                company_id=cid,
                file_id=sfile.id,
                bank_account_id=acct.id,
                statement_ref="s1",
                from_date=date(2026, 6, 1),
                to_date=date(2026, 6, 30),
                opening_balance=Decimal("0.00"),
                closing_balance=Decimal("-50.00"),
            )
            db.add(stmt)
            await db.flush()
            line = BankStatementLine(
                company_id=cid,
                statement_id=stmt.id,
                bank_account_id=acct.id,
                dedup_key="dedup-rule-1",
                booking_date=date(2026, 6, 15),
                amount=Decimal("50.00"),
                direction=CashFlowDirection.UT,
                remittance="Månedlig bankgebyr",
            )
            db.add(line)
            await db.flush()
            rule = await bank_rules.create_rule(
                db,
                company=comp,
                name="Bankgebyr",
                priority=100,
                direction=bank_rules.RuleDirection.UT,
                match_text="gebyr",
                match_counterparty=None,
                min_amount=None,
                max_amount=None,
                type_code="bankgebyr",
                tax_code=None,
                party_pk=None,
                dimension_value_ids=[],
                description_template="Bankgebyr",
                active=True,
            )
            await db.commit()

            # 1. Single bokfor-regel with EMPTY body (auto-selects highest-priority matching rule).
            single_path = f"/api/v1/companies/{cid}/bank/linjer/{line.id}/bokfor-regel"
            fp_auto_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", single_path, body=b""
            )
            assert fp_auto_1 is not None
            targets_auto = await approval_targets.describe(
                db, client.app, comp, "POST", single_path, body=b""
            )
            assert any("Bankgebyr" in t for t in targets_auto), targets_auto

            # Inserting a higher-priority matching rule changes the fingerprint!
            await bank_rules.create_rule(
                db,
                company=comp,
                name="Høyere prioritet gebyr",
                priority=10,
                direction=bank_rules.RuleDirection.UT,
                match_text="bankgebyr",
                match_counterparty=None,
                min_amount=None,
                max_amount=None,
                type_code="kontorrekvisita",
                tax_code=None,
                party_pk=None,
                dimension_value_ids=[],
                description_template="Kontor",
                active=True,
            )
            await db.flush()
            fp_auto_2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", single_path, body=b""
            )
            assert fp_auto_2 is not None and fp_auto_2 != fp_auto_1

            # 2. Batch bokfor-forslag snapshots line + rule and shows «Gjelder» targets.
            batch_path = f"/api/v1/companies/{cid}/bank/regler/bokfor-forslag"
            batch_body = json.dumps({"items": [{"line_id": line.id, "rule_id": rule.id}]}).encode(
                "utf-8"
            )
            fp_batch_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", batch_path, body=batch_body
            )
            assert fp_batch_1 is not None
            targets_batch = await approval_targets.describe(
                db, client.app, comp, "POST", batch_path, body=batch_body
            )
            assert any("Bankgebyr" in t for t in targets_batch), targets_batch

            # Mutating rule.type_code changes batch fingerprint!
            rule.type_code = "kontorrekvisita"
            await db.flush()
            fp_batch_2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", batch_path, body=batch_body
            )
            assert fp_batch_2 != fp_batch_1
    finally:
        await engine.dispose()


async def test_batch_timesheet_koblinger_anlegg_mottak_and_validation_job_fingerprints(
    client: TestClient, database_url: str
) -> None:
    """Verify TOCTOU fingerprints and «Gjelder» cards on remaining Wave 3 batch/job routes."""
    session, company, _ = _setup_company_and_key(client, email="wave3-ops-fp@example.no")
    cid = int(company["id"])
    user_id = int(session["user"]["id"])

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None

            # 1. Timesheet batch godkjenn-flere
            proj = Project(company_id=cid, code="P1", name="Prosjekt A")
            db.add(proj)
            await db.flush()
            period = TimesheetPeriod(
                company_id=cid,
                user_id=user_id,
                period_start=date(2026, 6, 1),
                period_end=date(2026, 6, 7),
                status="innsendt",
            )
            db.add(period)
            await db.flush()
            entry = TimeEntry(
                company_id=cid,
                project_id=proj.id,
                user_id=user_id,
                timesheet_period_id=period.id,
                worked_on=date(2026, 6, 2),
                hours=Decimal("7.50"),
                duration_seconds=7 * 3600 + 1800,
                hourly_rate=Decimal("1000.00"),
                activity="Utvikling",
                description="Utvikling",
            )
            db.add(entry)
            await db.flush()
            ts_path = f"/api/v1/companies/{cid}/timer/timelister/perioder/godkjenn-flere"
            ts_body = json.dumps({"period_ids": [period.id]}).encode("utf-8")
            fp_ts_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", ts_path, body=ts_body
            )
            assert fp_ts_1 is not None
            ts_targets = await approval_targets.describe(
                db, client.app, comp, "POST", ts_path, body=ts_body
            )
            assert ts_targets
            # Inflating hours in the submitted period changes the fingerprint!
            entry.hours = Decimal("15.00")
            entry.duration_seconds = 15 * 3600
            await db.flush()
            fp_ts_2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", ts_path, body=ts_body
            )
            assert fp_ts_2 != fp_ts_1

            # 2. Koblinger bokfor-alle (empty body!)
            conn = CommerceConnection(
                company_id=cid,
                public_id="pub-wave3-conn",
                provider="shopify",
                display_name="Nettbutikk AS",
            )
            db.add(conn)
            await db.flush()
            ev1 = CommerceEvent(
                company_id=cid,
                connection_id=conn.id,
                provider="shopify",
                external_event_id="ev-1",
                event_kind="settlement",
                event_date=date(2026, 6, 10),
                gross_sales=Decimal("1000.00"),
                net_amount=Decimal("980.00"),
                status="pending",
                needs_review=False,
            )
            db.add(ev1)
            await db.flush()
            kb_path = f"/api/v1/companies/{cid}/koblinger/hendelser/bokfor-alle"
            fp_kb_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", kb_path, body=b""
            )
            assert fp_kb_1 is not None
            kb_targets = await approval_targets.describe(
                db, client.app, comp, "POST", kb_path, body=b""
            )
            assert any("1 synkronisert oppgjør" in t for t in kb_targets), kb_targets
            db.add(
                CommerceEvent(
                    company_id=cid,
                    connection_id=conn.id,
                    provider="shopify",
                    external_event_id="ev-2",
                    event_kind="settlement",
                    event_date=date(2026, 6, 11),
                    gross_sales=Decimal("5000.00"),
                    net_amount=Decimal("4900.00"),
                    status="pending",
                    needs_review=False,
                )
            )
            await db.flush()
            fp_kb_2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", kb_path, body=b""
            )
            assert fp_kb_2 != fp_kb_1

            # 3. Anlegg tax + monthly depreciation
            asset = await anlegg_register.create_asset(
                db,
                company=comp,
                data=anlegg_register.AssetInput(
                    description="Arbeidsstasjon",
                    saldogruppe="a",
                    account_number="1250",
                    acquired_on=date(2026, 1, 15),
                    cost=Decimal("36000.00"),
                    accounting_depreciation_method="linear_monthly",
                    useful_life_months=36,
                ),
            )
            await db.flush()
            tax_dep_path = f"/api/v1/companies/{cid}/anlegg/avskrivning"
            tax_dep_body = json.dumps({"aar": 2026, "korriger": False}).encode("utf-8")
            fp_tax_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", tax_dep_path, body=tax_dep_body
            )
            assert fp_tax_1 is not None
            tax_targets = await approval_targets.describe(
                db, client.app, comp, "POST", tax_dep_path, body=tax_dep_body
            )
            assert tax_targets == ["Skattemessige avskrivninger for 2026"]

            mon_dep_path = f"/api/v1/companies/{cid}/anlegg/regnskapsmessig/for"
            mon_dep_body = json.dumps({"year": 2026, "month": 6, "asset_ids": [asset.id]}).encode(
                "utf-8"
            )
            fp_mon_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", mon_dep_path, body=mon_dep_body
            )
            assert fp_mon_1 is not None
            mon_targets = await approval_targets.describe(
                db, client.app, comp, "POST", mon_dep_path, body=mon_dep_body
            )
            assert mon_targets == [
                "Månedlig regnskapsmessig avskrivning for 2026-06 (1 driftsmiddel)"
            ]

            # Mutating the asset changes both tax and monthly depreciation fingerprints!
            asset.cost = Decimal("72000.00")
            await db.flush()
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", tax_dep_path, body=tax_dep_body
                )
                != fp_tax_1
            )
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", mon_dep_path, body=mon_dep_body
                )
                != fp_mon_1
            )

            # 4. Mottak koble-bilag
            mail_doc = IncomingMailDocument(
                company_id=cid,
                message_id="<wave3-msg-1@example.no>",
                attachment_index=0,
                sender_email="faktura@leverandor.no",
                envelope_from="faktura@leverandor.no",
                recipient_address="test@myntos.no",
                filename="kvittering.pdf",
                content_type="application/pdf",
                byte_size=512,
                sha256="d" * 64,
                storage_key="mottak-wave3-1",
                status=MailDocumentStatus.NY,
                received_at=utc_now(),
            )
            db.add(mail_doc)
            await db.flush()
            mottak_path = f"/api/v1/companies/{cid}/mottak/koble-bilag"
            mottak_body = json.dumps({"voucher_id": 99999, "mail_ids": [mail_doc.id]}).encode(
                "utf-8"
            )
            fp_mot_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", mottak_path, body=mottak_body
            )
            assert fp_mot_1 is not None
            mot_targets = await approval_targets.describe(
                db, client.app, comp, "POST", mottak_path, body=mottak_body
            )
            assert any("kvittering.pdf" in t for t in mot_targets), mot_targets
            mail_doc.status = MailDocumentStatus.AVVIST
            await db.flush()
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", mottak_path, body=mottak_body
                )
                != fp_mot_1
            )

            # 5. SkattemeldingValidationJob (non-numeric job_id via real route path)
            val_job = SkattemeldingValidationJob(
                company_id=cid,
                year=2025,
                job_id="ske-job-uuid-42",
                status="pending",
                melding_id="m-1",
                partsnummer=123456,
                request_xml="<xml/>",
                content_hash="e" * 64,
                answers={},
                has_auditor=False,
                forhaandsfastsetting=False,
                aarsresultat=Decimal("100000.00"),
                skattemessig_resultat=Decimal("100000.00"),
                findings=[],
            )
            db.add(val_job)
            await db.flush()
            job_path = (
                f"/api/v1/companies/{cid}/skattemelding/2025/"
                "validering-jobb/ske-job-uuid-42/oppdater"
            )
            job_targets = await approval_targets.describe(db, client.app, comp, "POST", job_path)
            assert any(
                "2025" in t and "ske-job-uuid-42" in t and "pågår" in t for t in job_targets
            ), job_targets
            fp_job_1 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", job_path
            )
            assert fp_job_1 is not None
            val_job.status = "completed"
            await db.flush()
            fp_job_2 = await approval_fingerprints.compute_target_fingerprint(
                db, client.app, comp, "POST", job_path
            )
            assert fp_job_2 != fp_job_1

            # 6. Open Banking entry details refresh non-numeric transaction_id target
            ob_path = (
                f"/api/v1/companies/{cid}/betalinger/bankkobling/kontoer/1/"
                "transaksjoner/tx-99/detaljer/oppdater"
            )
            ob_targets = await approval_targets.describe(db, client.app, comp, "POST", ob_path)
            assert any("Banktransaksjonen (tx-99)" in t for t in ob_targets), ob_targets
    finally:
        await engine.dispose()


# --- Item 11: Deeply nested JSON RecursionError resilience --------------------


async def test_owned_json_loads_sites_survive_deeply_nested_payloads(
    client: TestClient, database_url: str
) -> None:
    """``"[" * 4000 + "]" * 4000`` must never raise unhandled ``RecursionError``."""
    nested = "[" * 4000 + "]" * 4000
    nested_bytes = nested.encode("utf-8")

    # 1. auth/oidc/apple.py: parse_apple_form_user
    assert parse_apple_form_user(nested) is None

    # 2. auth/passkeys.py: _parse_client_data
    import base64

    b64_nested = base64.urlsafe_b64encode(nested_bytes).decode("ascii").rstrip("=")
    with pytest.raises(passkeys.InvalidPasskeyPayloadError):
        passkeys._parse_client_data(
            b64_nested,
            expected_type="webauthn.get",
            allowed_origins=frozenset({"https://myntos.no"}),
        )

    # 3. api/deps_key_admission.py: resolve_effective_key_scope
    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": nested_bytes, "more_body": False}

    req = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/companies/1/mva/test",
            "query_string": b"",
            "headers": [(b"content-type", b"application/json")],
        },
        receive=receive,
    )

    class _FakeRoute:
        openapi_extra = key_write(
            "test", post_when_body="book_settlement", post_label="bokføre oppgjør"
        )

    scope, label = await deps_key_admission.resolve_effective_key_scope(req, _FakeRoute())
    assert scope is not None and scope.value == "write" and label is None

    # 4 & 5. _approval_fingerprints_body & _approval_targets_body
    _, company, _ = _setup_company_and_key(client, email="wave3-recursion@example.no")
    cid = int(company["id"])
    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            path = f"/api/v1/companies/{cid}/utsendelse/delingslenker"
            assert (
                await approval_fingerprints.compute_target_fingerprint(
                    db, client.app, comp, "POST", path, body=nested_bytes
                )
                is None
            )
            assert (
                await approval_targets.describe(
                    db, client.app, comp, "POST", path, body=nested_bytes
                )
                == []
            )
    finally:
        await engine.dispose()


# --- Item 13: Dynamic POST escalation on BankConnectorAdapter sync ------------


async def test_bank_connector_sync_escalates_to_post_for_ask_first_keys(
    client: TestClient, database_url: str
) -> None:
    """Ask-first ``post`` key holds 202 ``approval_pending`` (scope ``post``); write-only 403s."""
    bank_adapters = [a for a in list_adapters() if isinstance(a, BankConnectorAdapter)]
    assert bank_adapters, "expected at least one registered BankConnectorAdapter"
    bank_provider = bank_adapters[0].manifest.slug

    _, company, ask_post_hdr = _setup_company_and_key(
        client,
        email="wave3-bank-conn-sync@example.no",
        scopes=("read", "write"),
        approval_scopes=("post",),
    )
    cid = int(company["id"])
    write_only_hdr = agent_header(client, cid, scopes=("read", "write"), approval_scopes=())

    engine, factory = await _make_db_session(database_url)
    try:
        async with factory() as db:
            conn = CommerceConnection(
                company_id=cid,
                public_id="pub-wave3-bank-conn",
                provider=bank_provider,
                display_name="Direkte Bankkobling",
            )
            db.add(conn)
            await db.commit()
            conn_id = conn.id
    finally:
        await engine.dispose()

    # 1. Write-only key (no post scope at all) -> refused 403 missing_scope before handler runs.
    denied = client.post(
        f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser",
        headers=write_only_hdr,
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "missing_scope"

    # 2. Ask-first POST key -> held with 202 approval_pending (scope == "post")!
    held = client.post(
        f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser",
        headers=ask_post_hdr,
    )
    assert held.status_code == 202, held.text
    card = client.get(f"/api/v1/companies/{cid}/godkjenninger/{held.json()['approval_id']}").json()
    assert card["scope"] == "post"
    assert "banktransaksjoner" in card["label"]

    # 3. has_key_post_scope honors Replay(scope="post") cleanly.
    fake_req = Request(
        {
            "type": "http",
            "method": "POST",
            "path": f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser",
            "query_string": b"",
            "headers": [],
            approvals.REPLAY_SCOPE: approvals.Replay(
                approval_id=1,
                key_id=1,
                company_id=cid,
                method="POST",
                path=f"/api/v1/companies/{cid}/koblinger/{conn_id}/synkroniser",
                scope="post",
            ),
        }
    )

    class _FakeKeyAccess:
        class _Key:
            scope_set: frozenset[Any] = frozenset()

        key = _Key()

    fake_caller = deps.Caller(session=None, key=_FakeKeyAccess())  # type: ignore[arg-type]
    assert deps.has_key_post_scope(fake_caller, fake_req) is True
    deps.require_key_post_scope(fake_caller, fake_req)


# --- Items 24, 25, 26 & #114: Cleanup & EN translations -----------------------


def test_wave3_dead_exports_removed_and_en_translations_work() -> None:
    assert not hasattr(idempotency, "_is_forbidden_path")
    assert not hasattr(errors, "_EXTERNAL_AGENT_AUTH_PATHS")
    assert not hasattr(errors, "_UNEXPECTED_ON_READ_ERRORS")
    assert not hasattr(errors, "_CAMEL_BOUNDARY")
    assert hasattr(errors, "_STATUS_BY_ERROR")
    assert hasattr(errors, "_safe_log_path")

    assert not hasattr(oauth_mcp, "_mcp_tool_err")
    assert not hasattr(oauth_mcp, "_tools_for_role")
    assert not hasattr(oauth_mcp, "_PKCE_CHALLENGE_RE")
    assert hasattr(oauth_mcp, "_call_mcp_tool")
    assert hasattr(oauth_mcp, "_clear_sandbox_transactional_data")

    assert (
        localize_text("Fant ikke banktransaksjonen i lagrede kontoutskrifter.", language="en")
        == "Could not find the bank transaction in stored bank statements."
    )
    assert (
        localize_text(
            "en avsluttet arbeidsavtale kan ikke settes tilbake til signert", language="en"
        )
        == "A terminated employment contract cannot be reverted to signed."
    )
    hint_nb = (
        "Nordea er ikke integrert i Myntos ennå. Bruk en aktivert PSD2-leverandør for "
        "direkte bankkobling, eller importer camt.053-kontoutskrifter og OCR/camt.054-filer "
        "manuelt."
    )
    hint_en = localize_text(hint_nb, language="en")
    assert hint_en.startswith("Nordea is not integrated into Myntos yet.")
    assert "enabled PSD2 provider" in hint_en
    assert coerce_body_positive_int("0" * 35 + "7") == 7
