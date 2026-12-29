"""Security regression tests for FastAPI v1 routes audited in December 2026."""

from __future__ import annotations

import hashlib
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from myntos.aarsregnskap.models import AarsregnskapFilingDocument
from myntos.api.deps import get_document_storage
from myntos.api.v1 import notifications as notifications_api
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import rate_limit
from myntos.core import doc_mail
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.bank.payment_models import BankConnectedAccount
from myntos.domain.identity.models import IdempotencyRecord
from myntos.domain.ledger.models import Journal, Transaction
from myntos.integrations import brreg
from myntos.saft.models import ImportPurpose, ImportStatus, SaftImport
from myntos.skattemelding.models import SkattemeldingFiling
from tests.conftest import (
    PASSWORD,
    agent_header,
    insert_aarsregnskap_filing,
    insert_bank_connected_account,
    insert_bank_consent,
    insert_skattemelding_filing,
    join_company,
    register,
    verify_latest_email,
    write,
)
from tests.test_cashflow_api import create_company
from tests.test_faktura_api import CUSTOMER_ORGNR
from tests.test_integration_keys import bearer as ik_bearer
from tests.test_integration_keys import make_key as make_integration_key
from tests.test_integration_keys import server as ik_server
from tests.test_lonn import TENOR_FNR_1

ORG_A = "910000012"
SUPPLIER_ORGNR = "812345672"
TIMELISTER_ORIGIN = "https://timelister.myntos.no"


@pytest.fixture(autouse=True)
def _reset_test_push_limiter() -> Any:
    notifications_api.reset_test_notification_rate_limit()
    yield
    notifications_api.reset_test_notification_rate_limit()


def _login(client: TestClient, email: str) -> None:
    write(client, "POST", "/api/v1/auth/logout")
    resp = write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": email, "password": PASSWORD},
    )
    assert resp.status_code == 200, resp.text


def _setup_as(client: TestClient, *, email: str = "sec-api@example.no") -> tuple[int, int]:
    session = register(client, email=email, full_name="Sikkerhet Eier")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORG_A, name="Sikkerhet AS")
    return org_id, int(company["id"])


def test_mass_purring_requires_verified_email_non_test_eea_config_and_rate_limit(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Auto-purring email sends enforce non-test, EEA config, verified email, and rate limit."""
    session = register(client, email="purring-sec@example.no", full_name="Purring Eier")
    org_id = int(session["memberships"][0]["organization_id"])

    # 1. Test company cannot enable auto_email_via_eea or run send_emails=True.
    test_co = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "name": "Testforetak AS", "is_test": True},
    )
    assert test_co.status_code == 201, test_co.text
    test_cid = int(test_co.json()["id"])

    put_test = write(
        client,
        "PUT",
        f"/api/v1/companies/{test_cid}/utsendelse/purreplan",
        json={"enabled": True, "auto_email_via_eea": True},
    )
    assert put_test.status_code == 409, put_test.text
    assert put_test.json()["code"] == "test_company_forbidden"

    run_test = write(
        client,
        "POST",
        f"/api/v1/companies/{test_cid}/utsendelse/purreplan/kjor",
        json={"send_emails": True},
    )
    assert run_test.status_code == 409, run_test.text
    assert run_test.json()["code"] == "test_company_forbidden"

    # 2. Real company: EEA mail unconfigured -> 503 upfront before any reminder is created.
    company = create_company(client, org_id, orgnr=ORG_A, name="Purring AS")
    cid = int(company["id"])
    monkeypatch.delenv("EEA_DOC_MAIL_SMTP_HOST", raising=False)
    monkeypatch.delenv("EEA_DOC_MAIL_RESEND_API_KEY", raising=False)
    monkeypatch.delenv("EEA_DOC_MAIL_SCALEWAY_SECRET_KEY", raising=False)

    unconf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
        json={"send_emails": True},
    )
    assert unconf.status_code == 503, unconf.text
    assert unconf.json()["code"] == "document_mail_not_configured"

    # 3. With EEA mail configured, unverified user is blocked on both PUT and POST kjor.
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_HOST", "smtp.eea-test.eu")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_PORT", "587")
    monkeypatch.setenv("EEA_DOC_MAIL_SMTP_FROM", "faktura@myntos-eea.no")
    monkeypatch.setattr(doc_mail, "_deliver_smtp", lambda _msg, _cfg: None)

    put_unverified = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={"enabled": True, "auto_email_via_eea": True},
    )
    assert put_unverified.status_code == 403, put_unverified.text
    assert put_unverified.json()["code"] == "email_verification_required"

    run_unverified = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
        json={"send_emails": True},
    )
    assert run_unverified.status_code == 403, run_unverified.text
    assert run_unverified.json()["code"] == "email_verification_required"

    # 4. Once verified, enabling auto_email_via_eea succeeds and rate limit enforces 429.
    verify_latest_email(client, email="purring-sec@example.no")
    put_ok = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={"enabled": True, "auto_email_via_eea": True},
    )
    assert put_ok.status_code == 200, put_ok.text

    monkeypatch.setattr(rate_limit, "_DOC_MAIL_MAX_PER_USER", 1)
    first = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
        json={"send_emails": True},
    )
    assert first.status_code == 201, first.text
    second = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
        json={"send_emails": True},
    )
    assert second.status_code == 429, second.text
    assert second.json()["code"] == "document_email_rate_limited"


def test_companies_register_refresh_respects_can_see_psd2(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /companies/{id}/hent redacts PSD2 bank names for agent keys without PSD2 access."""
    _, cid = _setup_as(client, email="hent-psd2@example.no")
    added_bank = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bankkontoer",
        json={"account": "15062033158", "label": "Driftskonto", "is_primary": True},
    )
    assert added_bank.status_code == 201, added_bank.text
    bank_account_id = int(added_bank.json()["bank_accounts"][0]["id"])
    consent_id = insert_bank_consent(client, cid, status="aktiv")
    connected_id = insert_bank_connected_account(client, cid, consent_id=consent_id)
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    async def _link_account() -> None:
        async with sessions() as db:
            await db.execute(
                update(BankConnectedAccount)
                .where(BankConnectedAccount.id == connected_id)
                .values(company_bank_account_id=bank_account_id)
            )
            await db.commit()

    client.portal.call(_link_account)

    fake_unit = brreg.RegisteredUnit(
        orgnr=ORG_A,
        name="Sikkerhet AS",
        organisation_form="AS",
        organisation_form_description="Aksjeselskap",
        address_line="Storgata 1",
        postal_code="0155",
        city="Oslo",
        registered_in_vat_register=True,
        registered_in_foretaksregisteret=True,
        bankrupt=False,
        under_liquidation=False,
    )

    async def _fake_lookup(_orgnr: str) -> brreg.RegisteredUnit:
        return fake_unit

    async def _fake_roles(_orgnr: str, *, parent_orgnr: str | None = None) -> list[brreg.Role]:
        return []

    monkeypatch.setattr(brreg, "lookup_unit", _fake_lookup)
    monkeypatch.setattr(brreg, "fetch_roles", _fake_roles)

    # Human session sees the connected PSD2 bank name.
    human_resp = write(client, "POST", f"/api/v1/companies/{cid}/hent")
    assert human_resp.status_code == 200, human_resp.text
    assert human_resp.json()["company"]["bank_accounts"][0]["bank_name"] == "Driftskonto"

    # Agent key without psd2_read_allowed must NOT see the PSD2 bank name on POST /hent.
    hdr = agent_header(client, cid, scopes=("read", "write"))
    key_resp = write(client, "POST", f"/api/v1/companies/{cid}/hent", headers=hdr)
    assert key_resp.status_code == 200, key_resp.text
    assert key_resp.json()["company"]["bank_accounts"][0]["bank_name"] is None
    assert key_resp.json()["roles"] == []


def test_periodisering_cancel_requires_post_scope_and_records_creator(
    client: TestClient,
) -> None:
    """POST /periodisering/{id}/avbryt posts a clearing voucher so it requires post scope."""
    _, cid = _setup_as(client, email="period-sec@example.no")
    year = date.today().year
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering",
        json={
            "kind": "forskuddsbetalt_kostnad",
            "description": "Forsikring hele året",
            "total_amount": "12000.00",
            "result_account_number": "7500",
            "balance_account_number": "1700",
            "start_month": f"{year}-01",
            "months": 12,
            "for_omklassifisering": True,
            "reclassification_date": f"{year}-01-01",
            "bokfor_forfalte": False,
        },
    )
    assert created.status_code == 201, created.text
    sched_id = int(created.json()["id"])

    # A write-only agent key cannot cancel & post the clearing voucher.
    hdr_write = agent_header(client, cid, scopes=("read", "write"))
    denied = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/avbryt",
        headers=hdr_write,
        json={"reason": "Oppsagt"},
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "missing_scope"

    # A human session cancels it and stamps created_by_user_id on the clearing voucher.
    ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodisering/{sched_id}/avbryt",
        json={"reason": "Oppsagt avtale"},
    )
    assert ok.status_code == 200, ok.text

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    async def _check_creator() -> int | None:
        async with sessions() as db:
            tx = await db.scalar(
                select(Transaction)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == cid,
                    Transaction.description.like("Avbrutt periodisering%"),
                )
                .order_by(Transaction.id.desc())
                .limit(1)
            )
            return tx.created_by_user_id if tx is not None else None

    assert client.portal.call(_check_creator) is not None


def test_parties_faktura_integration_customer_only_and_paused_auto_send_blocks_agent_edit(
    client: TestClient,
) -> None:
    """Faktura integration keys cannot list/create suppliers; paused auto_send still locks party."""
    _, cid = _setup_as(client, email="parties-sec@example.no")
    verify_latest_email(client)
    customer = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Fast Kunde AS",
            "orgnr": CUSTOMER_ORGNR,
            "address_line": "Kundegata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "email": "faktura@fastkunde.no",
        },
    ).json()
    supplier = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "leverandor",
            "name": "Hemmelig Leverandør AS",
            "orgnr": SUPPLIER_ORGNR,
        },
    ).json()
    assert supplier["party_type"] == "leverandor"

    # 1. Faktura integration key only sees customers and cannot read/create suppliers.
    made = make_integration_key(client, cid)
    with ik_server(client) as srv:
        listed = srv.get(f"/api/v1/companies/{cid}/parties", headers=ik_bearer(made))
        assert listed.status_code == 200, listed.text
        assert all(p["party_type"] == "kunde" for p in listed.json())

        sup_list = srv.get(
            f"/api/v1/companies/{cid}/parties?party_type=leverandor",
            headers=ik_bearer(made),
        )
        assert sup_list.status_code == 403, sup_list.text

        sup_create = srv.post(
            f"/api/v1/companies/{cid}/parties",
            headers=ik_bearer(made),
            json={"party_type": "leverandor", "name": "Ulovlig Lev AS"},
        )
        assert sup_create.status_code == 403, sup_create.text

    # 2. Agent key pausing an auto_send recurring template cannot then edit the customer.
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}",
            json={
                "email": "post@sikkerhet.no",
                "address_line": "Storgata 1",
                "postal_code": "0155",
                "city": "Oslo",
            },
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bankkontoer",
            json={"account": "15062033158", "label": "Driftskonto", "is_primary": True},
        ).status_code
        == 201
    )
    setup = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faste-fakturaer/oppsett",
        json={"completed": True},
    )
    assert setup.status_code == 200, setup.text

    tpl = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faste-fakturaer",
        json={
            "party_id": customer["id"],
            "title": "Månedlig drift",
            "interval": "maanedlig",
            "next_issue_date": (date.today() + timedelta(days=5)).isoformat(),
            "automation_mode": "auto_send",
            "delivery_channel": "epost",
            "recipient_email": "faktura@fastkunde.no",
            "lines": [
                {
                    "description": "Drift",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "3",
                }
            ],
        },
    )
    assert tpl.status_code == 201, tpl.text
    tpl_id = int(tpl.json()["id"])

    hdr_write = agent_header(client, cid, scopes=("read", "write"))
    pause = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/faste-fakturaer/{tpl_id}",
        headers=hdr_write,
        json={"active": False},
    )
    assert pause.status_code == 200, pause.text
    assert pause.json()["active"] is False

    tamper = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/parties/{customer['id']}",
        headers=hdr_write,
        json={
            "name": "Fast Kunde AS",
            "orgnr": CUSTOMER_ORGNR,
            "address_line": "Kundegata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "email": "attacker@evil.example",
        },
    )
    assert tamper.status_code == 422, tamper.text
    assert tamper.json()["code"] == "invalid_recurring_invoice"


def test_autopost_rules_always_require_human_approval_for_agent_keys(client: TestClient) -> None:
    """POST/PATCH/DELETE /autopost/regler always queue 202 approval_pending for agent keys."""
    _, cid = _setup_as(client, email="autopost-sec@example.no")
    rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/autopost/regler",
        json={
            "supplier_orgnr": SUPPLIER_ORGNR,
            "account_number": "6800",
            "tax_code": "1",
        },
    )
    assert rule.status_code == 201, rule.text
    rule_id = int(rule.json()["id"])

    hdr_write = agent_header(client, cid, scopes=("read", "write"))
    for method, path, body in (
        (
            "POST",
            f"/api/v1/companies/{cid}/autopost/regler",
            {"supplier_orgnr": SUPPLIER_ORGNR, "account_number": "6800", "tax_code": "1"},
        ),
        (
            "PATCH",
            f"/api/v1/companies/{cid}/autopost/regler/{rule_id}",
            {"account_number": "6900"},
        ),
        ("DELETE", f"/api/v1/companies/{cid}/autopost/regler/{rule_id}", None),
    ):
        resp = write(client, method, path, headers=hdr_write, json=body)
        assert resp.status_code == 202, f"{method} {path}: {resp.status_code} {resp.text}"
        assert resp.json()["code"] == "approval_pending"


def test_attestering_owner_rule_restricted_to_owner(client: TestClient) -> None:
    """Admins cannot create, downgrade, or delete owner-only attestering rules."""
    _, cid = _setup_as(client, email="att-owner@example.no")
    owner_rule = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={
            "name": "Større fakturaer - eier",
            "document_kind": "alle",
            "min_amount": "50000.00",
            "required_role": "owner",
        },
    )
    assert owner_rule.status_code == 201, owner_rule.text
    rule_id = int(owner_rule.json()["id"])

    join_company(client, cid, email="att-admin@example.no", role="admin")

    # Admin cannot create a new owner rule.
    create_denied = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/attestering/regler",
        json={"name": "Admin forsøk", "document_kind": "alle", "required_role": "owner"},
    )
    assert create_denied.status_code == 403, create_denied.text

    # Admin cannot downgrade an existing owner rule to admin.
    patch_denied = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/attestering/regler/{rule_id}",
        json={"required_role": "admin"},
    )
    assert patch_denied.status_code == 403, patch_denied.text

    # Admin cannot delete an existing owner rule.
    del_denied = write(client, "DELETE", f"/api/v1/companies/{cid}/attestering/regler/{rule_id}")
    assert del_denied.status_code == 403, del_denied.text

    # Owner can still delete their own owner rule.
    _login(client, "att-owner@example.no")
    del_ok = write(client, "DELETE", f"/api/v1/companies/{cid}/attestering/regler/{rule_id}")
    assert del_ok.status_code == 204, del_ok.text


def test_portal_origin_redacts_employees_and_projects_and_gates_project_members(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SEC-31: timelister.myntos.no gets minimal projections; project members need LEDGER_CLOSE."""
    monkeypatch.setenv("TIMELISTER_BASE_URL", TIMELISTER_ORIGIN)
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()

    _, cid = _setup_as(client, email="portal-owner@example.no")

    # Create an employee with PII/bank/salary and a project with hourly rate & budget.
    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={
            "full_name": "Kari Ansatt",
            "fnr": TENOR_FNR_1,
            "email": "kari@example.no",
            "bank_account": "15062033158",
            "address_line": "Privatveien 9",
            "postal_code": "0155",
            "city": "Oslo",
        },
    )
    assert emp.status_code == 201, emp.text
    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "P-SEC",
            "name": "Hemmelig Prosjekt",
            "default_hourly_rate": "1850.00",
            "fixed_price_amount": "250000.00",
            "budget_amount_nok": "180000.00",
        },
    )
    assert proj.status_code == 201, proj.text
    proj_id = int(proj.json()["id"])

    # Portal origin gets strictly redacted projections for owner.
    portal_headers = {"Origin": TIMELISTER_ORIGIN}
    emp_portal = client.get(f"/api/v1/companies/{cid}/lonn/ansatte", headers=portal_headers)
    assert emp_portal.status_code == 200, emp_portal.text
    row_emp = emp_portal.json()[0]
    assert row_emp["full_name"] == "Kari Ansatt"
    assert row_emp["bank_account"] is None
    assert row_emp["fnr_masked"] == ""
    assert row_emp["address_line"] is None
    assert row_emp["employments"] == []
    assert row_emp["tax_cards"] == []

    proj_portal = client.get(f"/api/v1/companies/{cid}/timer/prosjekter", headers=portal_headers)
    assert proj_portal.status_code == 200, proj_portal.text
    row_proj = proj_portal.json()[0]
    assert row_proj["code"] == "P-SEC"
    assert Decimal(row_proj["default_hourly_rate"]) == Decimal("0.00")
    assert row_proj["fixed_price_amount"] is None
    assert row_proj["budget_amount_nok"] is None
    assert row_proj["party_name"] is None

    # Regular member cannot read/write project member ACLs or portal-origin manager lookups.
    join_company(client, cid, email="portal-member@example.no", role="member")
    assert (
        client.get(f"/api/v1/companies/{cid}/lonn/ansatte", headers=portal_headers).status_code
        == 403
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/timer/prosjekter", headers=portal_headers).status_code
        == 403
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/timer/prosjekter/{proj_id}/medlemmer").status_code
        == 403
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/timer/prosjekter/{proj_id}/medlemmer",
            json={"restrict_members": True, "user_ids": []},
        ).status_code
        == 403
    )


def test_bank_pdf_import_requires_post_scope_and_rejects_huge_decimal(
    client: TestClient,
) -> None:
    """POST /bank/pdf requires post scope and rejects huge Decimal exponents with 422."""
    _, cid = _setup_as(client, email="pdf-bank-sec@example.no")
    hdr_write = agent_header(client, cid, scopes=("read", "write"))
    minimal_pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"

    denied = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/pdf",
        headers=hdr_write,
        files={"file": ("utskrift.pdf", minimal_pdf, "application/pdf")},
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "missing_scope"

    huge = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/pdf",
        files={"file": ("utskrift.pdf", minimal_pdf, "application/pdf")},
        data={
            "transactions_json": (
                '[{"booking_date":"2026-01-10","direction":"inn","amount":"1e50"}]'
            )
        },
    )
    assert huge.status_code == 422, huge.text
    assert huge.json()["code"] == "invalid_bank_statement"


def test_aarsregnskap_signatur_json_human_only_and_notes_hardened(
    client: TestClient,
) -> None:
    """signatur_json is human-only + LEDGER_WRITE; notes allowlists keys and parses bools."""
    _, cid = _setup_as(client, email="aars-sec@example.no")
    filing_id = insert_aarsregnskap_filing(client, cid, year=date.today().year)
    storage = client.app.dependency_overrides[get_document_storage]()  # type: ignore[attr-defined]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    async def _attach_signature() -> None:
        sig_bytes = b'{"personNumber":"01019049945","signed":true}'
        key = await storage.save(
            content=sig_bytes,
            filename="signatur.json",
            content_type="application/json",
        )
        async with sessions() as db:
            db.add(
                AarsregnskapFilingDocument(
                    filing_id=filing_id,
                    document_type="signatur_json",
                    external_document_id=str(uuid.uuid4()),
                    filename="signatur.json",
                    content_type="application/json",
                    byte_size=len(sig_bytes),
                    sha256=hashlib.sha256(sig_bytes).hexdigest(),
                    storage_key=key,
                )
            )
            await db.commit()

    client.portal.call(_attach_signature)

    # Agent key blocked on signatur_json.
    hdr_read = agent_header(client, cid, scopes=("read",))
    key_dl = client.get(
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{filing_id}/dokument?type=signatur_json",
        headers=hdr_read,
    )
    assert key_dl.status_code == 403, key_dl.text
    assert key_dl.json()["code"] == "not_for_agent_keys"

    # Unknown type never echoes raw input.
    bad_type = client.get(
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{filing_id}/dokument?type=evil_probe",
    )
    assert bad_type.status_code == 422, bad_type.text
    assert "evil_probe" not in bad_type.text

    # Owner can download signatur_json; viewer cannot.
    owner_dl = client.get(
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{filing_id}/dokument?type=signatur_json",
    )
    assert owner_dl.status_code == 200, owner_dl.text

    join_company(client, cid, email="aars-viewer@example.no", role="viewer")
    viewer_dl = client.get(
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{filing_id}/dokument?type=signatur_json",
    )
    assert viewer_dl.status_code == 403, viewer_dl.text

    # Notes validation: unknown keys rejected, string "false" coerced to False.
    _login(client, "aars-sec@example.no")
    year = date.today().year
    bad_note = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={"aar": year, "notes": {"ukjent_felt": "junk"}},
    )
    assert bad_note.status_code == 422, bad_note.text

    bool_note = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={"aar": year, "notes": {"har_otp_plikt": "false", "usikkerhet_fortsatt_drift": "0"}},
    )
    assert bool_note.status_code == 200, bool_note.text
    assert bool_note.json()["notes"]["har_otp_plikt"] is False
    assert bool_note.json()["notes"]["usikkerhet_fortsatt_drift"] is False


def test_skattemelding_historical_enk_xml_guard_survives_org_form_change(
    client: TestClient,
) -> None:
    """Historical ENK skattemelding XML stays gated even if company.organisation_form becomes AS."""
    _, cid = _setup_as(client, email="enk-hist@example.no")
    filing_id = insert_skattemelding_filing(client, cid, year=2025)
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    async def _mark_historical_enk() -> None:
        async with sessions() as db:
            await db.execute(
                update(SkattemeldingFiling)
                .where(SkattemeldingFiling.id == filing_id)
                .values(
                    answers={"naeringstype": "enk"},
                    request_xml="<skattemeldingPersonlig/>",
                )
            )
            await db.commit()

    client.portal.call(_mark_historical_enk)

    hdr_read = agent_header(client, cid, scopes=("read",))
    key_resp = client.get(
        f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing_id}/dokument?type=forespoersel",
        headers=hdr_read,
    )
    assert key_resp.status_code == 403, key_resp.text
    assert key_resp.json()["code"] == "not_for_agent_keys"

    join_company(client, cid, email="enk-viewer@example.no", role="viewer")
    viewer_resp = client.get(
        f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing_id}/dokument?type=forespoersel",
    )
    assert viewer_resp.status_code == 403, viewer_resp.text


def test_saft_kontokobling_requires_write_approval_and_vedlegg_quota_enforced(
    client: TestClient,
) -> None:
    """PUT /saft/innlesing/{id}/kontokobling is key_write; vedlegg enforces 10-job cap."""
    _, cid = _setup_as(client, email="saft-sec@example.no")
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    async def _seed_jobs() -> int:
        async with sessions() as db:
            imp = SaftImport(
                company_id=cid,
                purpose=ImportPurpose.IMPORT.value,
                status=ImportStatus.READY.value,
                review={"source_accounts": []},
            )
            db.add(imp)
            for _ in range(10):
                db.add(
                    SaftImport(
                        company_id=cid,
                        purpose=ImportPurpose.VEDLEGG.value,
                        status=ImportStatus.READY.value,
                    )
                )
            await db.commit()
            return int(imp.id)

    import_id = client.portal.call(_seed_jobs)

    # Ask-first write key must queue PUT /kontokobling for approval (no KEY_PREVIEW bypass).
    hdr_ask = agent_header(client, cid, scopes=("read",), approval_scopes=("write",))
    queued = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/saft/innlesing/{import_id}/kontokobling",
        headers=hdr_ask,
        json={"mappings": []},
    )
    assert queued.status_code == 202, queued.text
    assert queued.json()["code"] == "approval_pending"

    # 11th vedlegg upload is refused with 422 before storing files.
    minimal_pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    capped = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/saft/vedlegg",
        files=[("files", ("bilag.pdf", minimal_pdf, "application/pdf"))],
    )
    assert capped.status_code == 422, capped.text
    assert capped.json()["code"] == "invalid_printout"


def test_mva_justering_year_bounds_import_detect_viewer_kontoplan_and_test_push_limit(
    client: TestClient,
) -> None:
    """Year bounds prevent 500s, viewer blocked on detect, half grouping 422, push 429."""
    _, cid = _setup_as(client, email="misc-sec@example.no")

    # 1. MVA justering year bounds -> 422 (never 500).
    assert client.get(f"/api/v1/companies/{cid}/mva/spesifikasjoner?aar=99999").status_code == 422
    assert client.get(f"/api/v1/companies/{cid}/mva/omposteringer?aar=0").status_code == 422

    # 2. Kontoplan half-specified grouping -> 422 invalid_grouping.
    half = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/kontoplan",
        json={
            "number": "6895",
            "description": "Testkonto",
            "account_type": "kostnad",
            "grouping_category": "driftskostnad",
        },
    )
    assert half.status_code == 422, half.text
    assert half.json()["code"] == "invalid_grouping"

    # 3. Test push notification rate-limited after 10 requests in 60s.
    for _ in range(10):
        ok = write(client, "POST", "/api/v1/account/notifications/test", json={})
        assert ok.status_code == 200, ok.text
    limited = write(client, "POST", "/api/v1/account/notifications/test", json={})
    assert limited.status_code == 429, limited.text

    # 4. Viewer cannot upload to 2 GB /import/gjenkjenn route.
    join_company(client, cid, email="detect-viewer@example.no", role="viewer")
    denied = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/import/gjenkjenn",
        files=[("files", ("test.txt", b"hello", "text/plain"))],
    )
    assert denied.status_code == 403, denied.text


def test_revoking_agent_psd2_or_mottak_access_purges_idempotency_cache(
    client: TestClient,
) -> None:
    """Disabling psd2_read_allowed or mottak_mail_read_allowed purges that key's cache."""
    _, cid = _setup_as(client, email="idem-revoke@example.no")
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-access",
            json={"enabled": True},
        ).status_code
        == 200
    )
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "TestAgent", "scopes": ["read", "write"], "approval_scopes": []},
    )
    assert created.status_code == 201, created.text
    key_id = int(created.json()["key"]["id"])

    # Enable both flags first.
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
            json={"allowed": True},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-keys/{key_id}/mottak-epost",
            json={"allowed": True},
        ).status_code
        == 200
    )

    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    assert client.portal is not None

    async def _seed_and_count(actor_key: str) -> int:
        async with sessions() as db:
            db.add(
                IdempotencyRecord(
                    actor_key=actor_key,
                    idempotency_key=str(uuid.uuid4()),
                    method="POST",
                    path=f"/api/v1/companies/{cid}/parties",
                    request_hash="a" * 64,
                    company_scope=cid,
                    status_code=200,
                    content_type="application/json",
                    response_body=b"{}",
                    expires_at=utc_now() + timedelta(hours=1),
                )
            )
            await db.commit()
            rows = list(
                await db.scalars(
                    select(IdempotencyRecord).where(IdempotencyRecord.actor_key == actor_key)
                )
            )
            return len(rows)

    async def _count(actor_key: str) -> int:
        async with sessions() as db:
            rows = list(
                await db.scalars(
                    select(IdempotencyRecord).where(IdempotencyRecord.actor_key == actor_key)
                )
            )
            return len(rows)

    actor = f"key:{key_id}"
    assert client.portal.call(_seed_and_count, actor) == 1
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
            json={"allowed": False},
        ).status_code
        == 200
    )
    assert client.portal.call(_count, actor) == 0

    assert client.portal.call(_seed_and_count, actor) == 1
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-keys/{key_id}/mottak-epost",
            json={"allowed": False},
        ).status_code
        == 200
    )
    assert client.portal.call(_count, actor) == 0
