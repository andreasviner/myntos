"""Wave 4 security and clean-code regression tests for FastAPI v1 routes (December 2026)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import (
    approvals_render,
    bank_payments_helpers,
    companies_register,
    lonn_helpers,
    mva_helpers,
)
from myntos.api.v1._open_banking_sca import sca_response
from myntos.api.v1.aksjonaer import prefill_docs as aksjonaer_prefill
from myntos.api.v1.ansattportal.helpers import _claim_response
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.api.v1.skattemelding import submission as skattemelding_submission
from myntos.core.clock import oslo_today, utc_now
from myntos.domain.identity.models import User
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.domain.reise.models import ClaimStatus, ClaimType
from myntos.integrations import open_banking
from tests.conftest import agent_header, register, write
from tests.test_cashflow_api import create_company

ORG_A = "910000012"
BANK_ACCT = "15062033158"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    sessions: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return sessions


def _verify_all_users(client: TestClient) -> None:
    async def _go() -> None:
        async with _sessions(client)() as db:
            await db.execute(update(User).values(email_verified_at=utc_now()))
            await db.commit()

    asyncio.run(_go())


def _setup_as(client: TestClient, *, email: str) -> tuple[int, int]:
    session = register(client, email=email, full_name="Wave4 Sikkerhet")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORG_A, name="Wave4 Sikkerhet AS")
    return org_id, int(company["id"])


def test_lonn_helpers_rejects_non_ascii_unicode_digits(client: TestClient) -> None:
    """Item 1: non-ASCII Unicode digits (e.g. Arabic-Indic) are rejected with 422."""
    with pytest.raises(InvalidPayrollDataError):
        lonn_helpers._parse_int_in_range(
            "\u0662\u0660\u0662\u0665", min_value=2020, max_value=2100, error_message="bad"
        )
    with pytest.raises(InvalidPayrollDataError):
        lonn_helpers._parse_int_in_range("\u0663", min_value=1, max_value=12, error_message="bad")
    with pytest.raises(InvalidPayrollDataError):
        lonn_helpers._parse_employment_decimal("\u0661\u0660\u0660", error_message="bad")
    with pytest.raises(InvalidPayrollDataError):
        lonn_helpers._parse_employment_date(
            "\u0662\u0660\u0662\u0665-\u0660\u0661-\u0660\u0661", error_message="bad"
        )

    _, cid = _setup_as(client, email="unicode-amelding@example.no")
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/amelding/send",
        json={"year": "\u0662\u0660\u0662\u0665", "month": "\u0663"},
    )
    assert res.status_code == 422, res.text


def test_purreplan_kjor_enforces_email_guards_and_blocks_agent_party_edit(
    client: TestClient,
) -> None:
    """Item 5: purreplan/kjor enforces email guards when plan.auto_email_via_eea is True,
    and pending purreplan/kjor approvals block agent PATCH /parties on any customer."""
    _, cid = _setup_as(client, email="purreplan-guard@example.no")
    _verify_all_users(client)

    # Enable plan.auto_email_via_eea=True (allowed for verified human on real company).
    put_plan = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={
            "enabled": True,
            "reminder_days_after_due": 7,
            "purring_days_after_due": 15,
            "inkassovarsel_days_after_due": 30,
            "include_default_interest": True,
            "auto_email_via_eea": True,
        },
    )
    assert put_plan.status_code == 200, put_plan.text

    # Calling purreplan/kjor with send_emails=False (or empty body) MUST still trigger the
    # pre-send EEA transport check (503 document_mail_not_configured in test env).
    run_false = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
        json={"send_emails": False},
    )
    assert run_false.status_code == 503, run_false.text
    assert run_false.json()["code"] == "document_mail_not_configured"

    run_empty = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
    )
    assert run_empty.status_code == 503, run_empty.text
    assert run_empty.json()["code"] == "document_mail_not_configured"

    # Create a customer with ZERO recurring invoice templates.
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "name": "Kunde Purring AS",
            "orgnr": "910000020",
            "email": "original@example.no",
        },
    )
    assert party.status_code == 201, party.text
    party_id = int(party.json()["id"])

    # Disable unattended auto_email_via_eea so the pending-approval guard is exercised directly.
    put_off = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/utsendelse/purreplan",
        json={
            "enabled": True,
            "reminder_days_after_due": 7,
            "purring_days_after_due": 15,
            "inkassovarsel_days_after_due": 30,
            "include_default_interest": True,
            "auto_email_via_eea": False,
        },
    )
    assert put_off.status_code == 200, put_off.text

    # Agent key holds POST .../utsendelse/purreplan/kjor -> 202 approval_pending.
    post_headers = agent_header(client, cid, scopes=["read", "write", "post"])
    held = client.post(
        f"/api/v1/companies/{cid}/utsendelse/purreplan/kjor",
        json={"send_emails": False},
        headers=post_headers,
    )
    assert held.status_code == 202, held.text
    assert held.json()["code"] == "approval_pending"

    # While that purreplan/kjor approval is pending, a write-scoped agent MUST NOT edit
    # any customer's email (prevents recipient hijack before human approval).
    write_headers = agent_header(client, cid, scopes=["read", "write"])
    hijack = client.patch(
        f"/api/v1/companies/{cid}/parties/{party_id}",
        json={"name": "Kunde Purring AS", "email": "attacker@example.no"},
        headers=write_headers,
    )
    assert hijack.status_code == 422, hijack.text
    assert hijack.json()["code"] == "invalid_recurring_invoice"


def test_approvals_render_body_of_handles_recursion_error() -> None:
    """Item 11: approvals_render.body_of catches RecursionError without raising 500."""
    deep = b"[" * 10_000 + b"]" * 10_000
    fake_approval: Any = SimpleNamespace(body=deep, content_type="application/json")
    rendered = approvals_render.body_of(fake_approval)
    assert isinstance(rendered, dict)
    assert "_raw_body" in rendered
    assert rendered["_raw_body"].startswith("[[[[")


def test_wave4_sql_bounded_pagination_across_all_nine_list_endpoints(client: TestClient) -> None:
    """Item 13: all 9 Wave 4 list endpoints enforce bounded limit/offset (max 500) in SQL."""
    _, cid = _setup_as(client, email="wave4-paginate@example.no")
    today = oslo_today()

    # 1. Dokumentarkiv (3 documents)
    for i in range(3):
        up = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/dokumentarkiv",
            files={"file": (f"doc_{i}.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")},
            data={"title": f"Dokument {i}"},
        )
        assert up.status_code == 201, up.text
    assert len(client.get(f"/api/v1/companies/{cid}/dokumentarkiv?limit=2&offset=1").json()) == 2
    assert client.get(f"/api/v1/companies/{cid}/dokumentarkiv?limit=501").status_code == 422

    # 2. Utsendelse delingslenker (bounded params + 501 refusal)
    r_links = client.get(f"/api/v1/companies/{cid}/utsendelse/delingslenker?limit=10&offset=0")
    assert r_links.status_code == 200 and r_links.json() == []
    assert (
        client.get(f"/api/v1/companies/{cid}/utsendelse/delingslenker?limit=501").status_code == 422
    )

    # 3-5. CRM contacts, deals, activities
    party = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={"party_type": "kunde", "name": "CRM Kunde AS", "orgnr": "910000020"},
    )
    assert party.status_code == 201, party.text
    party_id = int(party.json()["id"])

    for i in range(3):
        c = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/crm/kontakter",
            json={"party_id": party_id, "full_name": f"Kontakt {i}"},
        )
        assert c.status_code == 201, c.text
        d = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/crm/muligheter",
            json={"party_id": party_id, "title": f"Avtale {i}", "value_nok": "1000.00"},
        )
        assert d.status_code == 201, d.text
        a = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/crm/aktiviteter",
            json={"party_id": party_id, "activity_kind": "notat", "subject": f"Mote {i}"},
        )
        assert a.status_code == 201, a.text

    for path in ("crm/kontakter", "crm/muligheter", "crm/aktiviteter"):
        page = client.get(f"/api/v1/companies/{cid}/{path}?limit=2&offset=1")
        assert page.status_code == 200 and len(page.json()) == 2
        assert client.get(f"/api/v1/companies/{cid}/{path}?limit=501").status_code == 422

    # 6. Timer timelister perioder
    r_per = client.get(f"/api/v1/companies/{cid}/timer/timelister/perioder?limit=10&offset=0")
    assert r_per.status_code == 200 and r_per.json() == []
    assert (
        client.get(f"/api/v1/companies/{cid}/timer/timelister/perioder?limit=501").status_code
        == 422
    )

    # 7-8. Forening medlemmer & gaver
    for i in range(3):
        m = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/forening/medlemmer",
            json={"full_name": f"Medlem {i}", "annual_dues_nok": "500.00"},
        )
        assert m.status_code == 201, m.text
        g = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/forening/gaver",
            json={
                "donor_name": f"Giver {i}",
                "gift_date": today.isoformat(),
                "amount_nok": "600.00",
            },
        )
        assert g.status_code == 201, g.text

    for path in ("forening/medlemmer", "forening/gaver"):
        page = client.get(f"/api/v1/companies/{cid}/{path}?limit=2&offset=1")
        assert page.status_code == 200 and len(page.json()) == 2
        assert client.get(f"/api/v1/companies/{cid}/{path}?limit=501").status_code == 422

    # 9. Avtaler kontrakter
    for i in range(3):
        k = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/avtaler/kontrakter",
            json={
                "title": f"Kontrakt {i}",
                "counterparty_name": "Leverandor AS",
                "start_date": today.isoformat(),
                "end_date": (today + timedelta(days=180 + i)).isoformat(),
            },
        )
        assert k.status_code == 201, k.text

    r_con = client.get(f"/api/v1/companies/{cid}/avtaler/kontrakter?limit=2&offset=1")
    assert r_con.status_code == 200 and len(r_con.json()) == 2
    assert client.get(f"/api/v1/companies/{cid}/avtaler/kontrakter?limit=501").status_code == 422


def test_ansattportal_claim_response_gates_action_flags_on_can_write() -> None:
    """Item 19(b): viewer (can_write=False) gets can_delete=False & can_attach_receipt=False."""
    now = utc_now()
    draft_view: Any = SimpleNamespace(
        id=1,
        company_id=1,
        claim_number=1,
        claim_type=ClaimType.UTLEGG,
        status=ClaimStatus.UTKAST,
        title="Togbillett",
        purpose=None,
        departure_at=None,
        return_at=None,
        destination=None,
        total_amount=Decimal("250.00"),
        tax_free_amount=Decimal("250.00"),
        taxable_amount=Decimal("0.00"),
        transaction_id=42,
        created_at=now,
        items=(),
        attachments=(),
    )
    viewer_resp = _claim_response(draft_view, can_write=False)
    assert viewer_resp.can_delete is False
    assert viewer_resp.can_attach_receipt is False

    writer_resp = _claim_response(draft_view, can_write=True)
    assert writer_resp.can_delete is True
    assert writer_resp.can_attach_receipt is True


def test_next_number_response_exposes_configured_prefix(client: TestClient) -> None:
    """Item 20: GET .../faktura/neste-nummer exposes the configured invoice prefix."""
    _, cid = _setup_as(client, email="next-prefix@example.no")
    put_series = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/faktura/nummerserie",
        json={
            "number_format": "sequential",
            "prefix": "B2B1",
            "sequence_digits": 1,
            "next_number": 42,
        },
    )
    assert put_series.status_code == 200, put_series.text

    res = client.get(f"/api/v1/companies/{cid}/faktura/neste-nummer")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["prefix"] == "B2B1"
    assert body["document_number"] == "B2B142"


def test_bank_payments_helpers_is_provider_agnostic() -> None:
    """Item 22: bank_payments_helpers has zero direct ztl/open_banking_ztl imports."""
    assert not hasattr(bank_payments_helpers, "ztl")
    assert not hasattr(bank_payments_helpers, "ztl_api")

    @dataclass
    class _CustomSca:
        sca_type: str = "Redirect"
        url: str | None = "https://bank.example/sca"
        qr_image: str | None = None
        qr_code: str | None = None
        qr_type: str | None = None

    challenge = _CustomSca()
    assert isinstance(challenge, open_banking.OpenBankingScaChallenge)
    resp = sca_response(challenge)
    assert resp is not None
    assert resp.sca_type == "Redirect"
    assert resp.url == "https://bank.example/sca"


def test_consolidated_role_and_filer_name_helpers() -> None:
    """Item 28: aksjonaer and skattemelding reuse companies_register & mva_helpers."""
    assert vars(aksjonaer_prefill)["_role_to_response"] is companies_register.role_to_response
    assert vars(skattemelding_submission)["_filer_name"] is mva_helpers.filer_name
