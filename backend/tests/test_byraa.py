"""Tests for the Accounting Bureau Workspace (byråfunksjonalitet, #82).

Covers AML/KYC risk assessments, GRFS engagement letters + pure-Python A4 PDF
generation, quality-control checklists with Norwegian starter templates,
voucher review comments, agent key scopes, and strict cross-company 404 isolation.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from myntos.core.clock import oslo_today, utc_now
from myntos.domain.byraa import models as byraa_models  # noqa: F401 - register tables
from tests.conftest import (
    TEST_ORIGIN,
    agent_header,
    invite_to_company,
    register,
    write,
)


def setup_company(
    client: TestClient, *, orgnr: str = "999000010", name: str = "Test Klient AS"
) -> int:
    me = client.get("/api/v1/auth/me").json()
    org_id = int(me["memberships"][0]["organization_id"])
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2026,
            "vat_registered": True,
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


@pytest.fixture
def byraa_client(client: TestClient) -> TestClient:
    """Return the standard test client (byraa router is wired in router.py)."""
    return client


def _second_company(client: TestClient, *, email: str, orgnr: str, name: str) -> tuple[int, str]:
    """Register a second user + company and return ``(company_id, session_cookie)``."""
    second = TestClient(client.app, base_url=TEST_ORIGIN)
    sess = register(second, email=email, full_name="Annen Bruker")
    org_id = int(sess["memberships"][0]["organization_id"])
    res = second.post(
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2026,
            "vat_registered": True,
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert res.status_code == 201, res.text
    cookie = second.cookies.get("myntos_session") or ""
    return int(res.json()["id"]), cookie


def _post_sample_voucher(client: TestClient, company_id: int) -> int:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2026-03-10",
            "gross_amount": "12500.00",
            "description": "Konsulenttjenester mars",
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


def test_aml_kyc_lifecycle_and_status_computation(byraa_client: TestClient) -> None:
    register(byraa_client)
    company_id = setup_company(byraa_client)

    # Empty initially -> status "mangler"
    r0 = byraa_client.get(f"/api/v1/companies/{company_id}/byraa/aml")
    assert r0.status_code == 200, r0.text
    assert r0.json()["status"] == "mangler"
    assert r0.json()["latest"] is None

    # PEP flag without screening rejected
    bad_pep = write(
        byraa_client,
        "POST",
        f"/api/v1/companies/{company_id}/byraa/aml",
        json={
            "risk_level": "middels",
            "pep_screened": False,
            "pep_flagged": True,
        },
    )
    assert bad_pep.status_code == 422
    assert bad_pep.json()["code"] == "invalid_byraa_data"

    # Incomplete assessment -> status "ufullstendig"
    r1 = write(
        byraa_client,
        "POST",
        f"/api/v1/companies/{company_id}/byraa/aml",
        json={
            "risk_level": "lav",
            "identity_verified": True,
            "beneficial_owners_verified": False,
            "pep_screened": True,
            "pep_flagged": False,
            "sanctions_screened": True,
            "purpose_of_relationship": "Løpende regnskap og årsoppgjør",
        },
    )
    assert r1.status_code == 201, r1.text
    check_id = r1.json()["id"]
    status1 = byraa_client.get(f"/api/v1/companies/{company_id}/byraa/aml").json()
    assert status1["status"] == "ufullstendig"
    assert status1["is_complete"] is False

    # Complete low-risk check -> "godkjent"
    r2 = write(
        byraa_client,
        "PATCH",
        f"/api/v1/companies/{company_id}/byraa/aml/{check_id}",
        json={
            "beneficial_owners_verified": True,
            "beneficial_owners_summary": "Kari Nordmann eier 100 % direkte",
            "next_review_due": (oslo_today() + timedelta(days=365)).isoformat(),
        },
    )
    assert r2.status_code == 200, r2.text
    status2 = byraa_client.get(f"/api/v1/companies/{company_id}/byraa/aml").json()
    assert status2["status"] == "godkjent"
    assert status2["is_complete"] is True
    assert status2["is_overdue"] is False

    # High risk or PEP flagged -> "forhoyet"
    r3 = write(
        byraa_client,
        "PATCH",
        f"/api/v1/companies/{company_id}/byraa/aml/{check_id}",
        json={"risk_level": "hoy", "pep_flagged": True},
    )
    assert r3.status_code == 200
    assert (
        byraa_client.get(f"/api/v1/companies/{company_id}/byraa/aml").json()["status"] == "forhoyet"
    )

    # Overdue next_review_due -> "utlopt"
    r4 = write(
        byraa_client,
        "PATCH",
        f"/api/v1/companies/{company_id}/byraa/aml/{check_id}",
        json={"next_review_due": (oslo_today() - timedelta(days=1)).isoformat()},
    )
    assert r4.status_code == 200
    status4 = byraa_client.get(f"/api/v1/companies/{company_id}/byraa/aml").json()
    assert status4["status"] == "utlopt"
    assert status4["is_overdue"] is True

    # Completed assessment is protected by hvitvaskingsloven § 30 (5-year retention)
    d_blocked = write(
        byraa_client, "DELETE", f"/api/v1/companies/{company_id}/byraa/aml/{check_id}"
    )
    assert d_blocked.status_code == 422, d_blocked.text
    assert d_blocked.json()["code"] == "invalid_byraa_data"
    assert "hvitvaskingsloven" in d_blocked.json()["detail"]

    # An incomplete draft remains deletable by owners/admins
    draft = write(
        byraa_client,
        "POST",
        f"/api/v1/companies/{company_id}/byraa/aml",
        json={"risk_level": "lav", "identity_verified": True, "sanctions_screened": False},
    )
    assert draft.status_code == 201, draft.text
    draft_id = draft.json()["id"]
    d_draft = write(byraa_client, "DELETE", f"/api/v1/companies/{company_id}/byraa/aml/{draft_id}")
    assert d_draft.status_code == 204
    remaining_ids = [
        row["id"]
        for row in byraa_client.get(f"/api/v1/companies/{company_id}/byraa/aml").json()["checks"]
    ]
    assert check_id in remaining_ids
    assert draft_id not in remaining_ids


def test_engagement_letter_crud_and_grfs_pdf(byraa_client: TestClient) -> None:
    register(byraa_client)
    company_id = setup_company(byraa_client)

    # Invalid firm orgnr rejected
    bad_org = write(
        byraa_client,
        "POST",
        f"/api/v1/companies/{company_id}/byraa/oppdragsavtaler",
        json={
            "firm_name": "Nordisk Regnskap AS",
            "firm_orgnr": "123456789",
            "accountant_name": "Per Regnskapsfører",
            "effective_from": "2026-01-01",
        },
    )
    assert bad_org.status_code == 422

    # Valid Mod-11 orgnr + Decimal fees
    created = write(
        byraa_client,
        "POST",
        f"/api/v1/companies/{company_id}/byraa/oppdragsavtaler",
        json={
            "firm_name": "Nordisk Regnskap AS",
            "firm_orgnr": "999000010",
            "accountant_name": "Per Statsautorisert",
            "client_signer_name": "Kari Nordmann",
            "scope_bookkeeping": True,
            "scope_vat": True,
            "scope_payroll": True,
            "scope_year_end": True,
            "scope_advisory": False,
            "monthly_fee_nok": "4500.00",
            "hourly_rate_nok": "1350.00",
            "effective_from": "2026-01-01",
            "status": "utkast",
            "notes": "Bilag leveres løpende i Myntos innen den 10. hver måned.",
        },
    )
    assert created.status_code == 201, created.text
    letter = created.json()
    letter_id = letter["id"]
    assert letter["monthly_fee_nok"] == "4500.00"
    assert letter["signed_at"] is None

    # Mark as signed -> stamps signed_at
    patched = write(
        byraa_client,
        "PATCH",
        f"/api/v1/companies/{company_id}/byraa/oppdragsavtaler/{letter_id}",
        json={"status": "signert"},
    )
    assert patched.status_code == 200
    assert patched.json()["status"] == "signert"
    assert patched.json()["signed_at"] is not None

    # Download A4 GRFS PDF
    pdf_resp = byraa_client.get(
        f"/api/v1/companies/{company_id}/byraa/oppdragsavtaler/{letter_id}/pdf"
    )
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.content.startswith(b"%PDF-1.4")
    assert b"OPPDRAGSAVTALE" in pdf_resp.content
    assert b"Nordisk Regnskap AS" in pdf_resp.content

    # List & Delete
    listed = byraa_client.get(f"/api/v1/companies/{company_id}/byraa/oppdragsavtaler")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    deleted = write(
        byraa_client, "DELETE", f"/api/v1/companies/{company_id}/byraa/oppdragsavtaler/{letter_id}"
    )
    assert deleted.status_code == 204


def test_checklists_starter_templates_and_auto_status(byraa_client: TestClient) -> None:
    register(byraa_client)
    company_id = setup_company(byraa_client)

    initial = byraa_client.get(f"/api/v1/companies/{company_id}/byraa/sjekklister")
    assert initial.status_code == 200
    template_kinds = {t["kind"] for t in initial.json()["templates"]}
    assert template_kinds == {"mva", "lonn", "maaned", "arsoppgjor"}

    # Create from starter template ("mva")
    created = write(
        byraa_client,
        "POST",
        f"/api/v1/companies/{company_id}/byraa/sjekklister",
        json={
            "period_label": "2026-T1",
            "checklist_kind": "mva",
            "use_template": True,
            "due_date": "2026-04-10",
        },
    )
    assert created.status_code == 201, created.text
    chk = created.json()
    chk_id = chk["id"]
    assert chk["status"] == "apen"
    assert chk["total_count"] == 6
    assert chk["completed_count"] == 0

    # Add custom step
    added = write(
        byraa_client,
        "POST",
        f"/api/v1/companies/{company_id}/byraa/sjekklister/{chk_id}/punkter",
        json={"title": "Ekstra stikkprøve av bilag over 20 000 kr", "note": "GRFS stikkprøve"},
    )
    assert added.status_code == 201
    assert added.json()["total_count"] == 7

    # Complete every item -> parent auto-transitions to "ferdig"
    items = added.json()["items"]
    last_resp: dict[str, Any] = added.json()
    for item in items:
        r = write(
            byraa_client,
            "PATCH",
            f"/api/v1/companies/{company_id}/byraa/sjekklister/{chk_id}/punkter/{item['id']}",
            json={"completed": True},
        )
        assert r.status_code == 200
        last_resp = r.json()
    assert last_resp["completed_count"] == 7
    assert last_resp["status"] == "ferdig"

    # Uncheck first item -> reverts to "apen"
    uncheck = write(
        byraa_client,
        "PATCH",
        f"/api/v1/companies/{company_id}/byraa/sjekklister/{chk_id}/punkter/{items[0]['id']}",
        json={"completed": False},
    )
    assert uncheck.status_code == 200
    assert uncheck.json()["status"] == "apen"

    # Delete custom item and checklist
    del_item = write(
        byraa_client,
        "DELETE",
        f"/api/v1/companies/{company_id}/byraa/sjekklister/{chk_id}/punkter/{items[-1]['id']}",
    )
    assert del_item.status_code == 200
    assert del_item.json()["total_count"] == 6

    del_chk = write(
        byraa_client, "DELETE", f"/api/v1/companies/{company_id}/byraa/sjekklister/{chk_id}"
    )
    assert del_chk.status_code == 204


def test_voucher_comments_and_cross_company_isolation(byraa_client: TestClient) -> None:
    register(byraa_client)
    company_a = setup_company(byraa_client)
    tx_a = _post_sample_voucher(byraa_client, company_a)

    # Create comment on company A voucher
    c_res = write(
        byraa_client,
        "POST",
        f"/api/v1/companies/{company_a}/byraa/bilagskommentarer",
        json={"transaction_pk": tx_a, "body": "Mangler spesifisert kvittering for mva-fradrag."},
    )
    assert c_res.status_code == 201, c_res.text
    comment = c_res.json()
    comment_id = comment["id"]
    assert comment["resolved"] is False
    assert comment["author_name"] == "Kari Nordmann"

    # Filter unresolved
    unresolved = byraa_client.get(
        f"/api/v1/companies/{company_a}/byraa/bilagskommentarer?unresolved_only=true"
    )
    assert unresolved.status_code == 200
    assert len(unresolved.json()) == 1

    # Resolve comment
    resolved = write(
        byraa_client,
        "PATCH",
        f"/api/v1/companies/{company_a}/byraa/bilagskommentarer/{comment_id}",
        json={"resolved": True},
    )
    assert resolved.status_code == 200
    assert resolved.json()["resolved"] is True
    assert resolved.json()["resolved_at"] is not None

    unresolved_after = byraa_client.get(
        f"/api/v1/companies/{company_a}/byraa/bilagskommentarer?unresolved_only=true"
    )
    assert unresolved_after.json() == []

    # Create AML, engagement letter, checklist in company A to test cross-company 404 isolation
    aml_a = write(
        byraa_client,
        "POST",
        f"/api/v1/companies/{company_a}/byraa/aml",
        json={"risk_level": "lav", "identity_verified": True},
    ).json()["id"]
    letter_a = write(
        byraa_client,
        "POST",
        f"/api/v1/companies/{company_a}/byraa/oppdragsavtaler",
        json={
            "firm_name": "Byrå A AS",
            "firm_orgnr": "999000010",
            "accountant_name": "Per",
            "effective_from": "2026-01-01",
        },
    ).json()["id"]
    chk_a = write(
        byraa_client,
        "POST",
        f"/api/v1/companies/{company_a}/byraa/sjekklister",
        json={"period_label": "2026-03", "checklist_kind": "maaned"},
    ).json()["id"]

    # Company B owned by a completely different user
    company_b, cookie_b = _second_company(
        byraa_client, email="ola@other.no", orgnr="999000061", name="Annet Selskap AS"
    )
    client_b = TestClient(byraa_client.app, base_url=TEST_ORIGIN)
    client_b.cookies.set("myntos_session", cookie_b)

    # Company B cannot access company A's routes or sub-resource IDs under company B's path (404!)
    assert client_b.get(f"/api/v1/companies/{company_a}/byraa/aml").status_code == 404
    assert (
        write(
            client_b,
            "PATCH",
            f"/api/v1/companies/{company_b}/byraa/aml/{aml_a}",
            json={"risk_level": "hoy"},
        ).status_code
        == 404
    )
    assert (
        client_b.get(
            f"/api/v1/companies/{company_b}/byraa/oppdragsavtaler/{letter_a}/pdf"
        ).status_code
        == 404
    )
    assert (
        write(
            client_b, "DELETE", f"/api/v1/companies/{company_b}/byraa/sjekklister/{chk_a}"
        ).status_code
        == 404
    )
    assert (
        write(
            client_b,
            "POST",
            f"/api/v1/companies/{company_b}/byraa/bilagskommentarer",
            json={"transaction_pk": tx_a, "body": "Forsøk på tvers av selskap"},
        ).status_code
        == 404
    )
    assert (
        write(
            client_b,
            "PATCH",
            f"/api/v1/companies/{company_b}/byraa/bilagskommentarer/{comment_id}",
            json={"resolved": False},
        ).status_code
        == 404
    )


def test_byraa_agent_key_scopes(byraa_client: TestClient) -> None:
    register(byraa_client)
    company_id = setup_company(byraa_client)
    read_headers = agent_header(byraa_client, company_id, scopes=("read",))
    write_headers = agent_header(byraa_client, company_id, scopes=("read", "write"))

    # Read key can GET AML & checklists, but cannot POST
    assert (
        byraa_client.get(
            f"/api/v1/companies/{company_id}/byraa/aml",
            headers=read_headers,
        ).status_code
        == 200
    )
    assert (
        byraa_client.post(
            f"/api/v1/companies/{company_id}/byraa/sjekklister",
            json={"period_label": "2026-05", "checklist_kind": "maaned"},
            headers=read_headers,
        ).status_code
        == 403
    )

    # Write key can create checklist
    created = byraa_client.post(
        f"/api/v1/companies/{company_id}/byraa/sjekklister",
        json={"period_label": "2026-05", "checklist_kind": "maaned"},
        headers=write_headers,
    )
    assert created.status_code == 201, created.text


def test_lonn_checklist_reflects_2026_direct_forskuddstrekk_payment(
    byraa_client: TestClient,
) -> None:
    """Finding 7: GRFS payroll checklist no longer references abolished 1950 skattetrekkskonto."""
    register(byraa_client, email="lonn-chk@example.no")
    company_id = setup_company(byraa_client)
    res = write(
        byraa_client,
        "POST",
        f"/api/v1/companies/{company_id}/byraa/sjekklister",
        json={"period_label": "2026-06", "checklist_kind": "lonn"},
    )
    assert res.status_code == 201, res.text
    labels = [item["title"] for item in res.json()["items"]]
    assert not any("1950" in label or "Skattetrekkskonto" in label for label in labels)
    assert any("7694 05 24802" in label and "direkte betaling" in label for label in labels)


def test_aml_permissions_restrict_to_owners_admins_and_enforce_5yr_retention(
    byraa_client: TestClient,
    database_url: str,
) -> None:
    """AML routes require organization:manage; completed checks cannot be deleted for 5 years."""
    register(byraa_client, email="aml-owner@example.no")
    company_id = setup_company(byraa_client)

    completed = write(
        byraa_client,
        "POST",
        f"/api/v1/companies/{company_id}/byraa/aml",
        json={
            "risk_level": "hoy",
            "identity_verified": True,
            "beneficial_owners_verified": True,
            "pep_screened": True,
            "pep_flagged": True,
            "sanctions_screened": True,
            "purpose_of_relationship": "Bokføring",
            "assessment_notes": "Intern PEP-merknad kun for byråledelse",
        },
    )
    assert completed.status_code == 201, completed.text
    check_id = int(completed.json()["id"])

    def _as_role(email: str, role: str) -> TestClient:
        from myntos.api.deps import get_mailer

        token = invite_to_company(byraa_client, company_id, email=email, role=role)
        member_client = TestClient(byraa_client.app, base_url=TEST_ORIGIN)
        register(member_client, email=email, full_name=f"Bruker {role}")
        # Privileged roles (revisor/admin) require verified email before accepting.
        outbox = byraa_client.app.dependency_overrides[get_mailer]()  # type: ignore[attr-defined]
        marker = "/bekreft-epost/#token="
        for mail in reversed(outbox.sent):
            if email in mail.to and marker in mail.text:
                vtok = mail.text.split(marker, maxsplit=1)[1].split()[0]
                vresp = write(
                    member_client, "POST", "/api/v1/auth/email/verify", json={"token": vtok}
                )
                assert vresp.status_code in (204, 400), vresp.text
                break
        acc = write(member_client, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
        assert acc.status_code == 200, acc.text
        return member_client

    # Member, viewer, and revisor client users must all receive 403 on every AML endpoint.
    for role, email in (
        ("member", "aml-member@example.no"),
        ("viewer", "aml-viewer@example.no"),
        ("revisor", "aml-revisor@example.no"),
    ):
        other = _as_role(email, role)

        assert other.get(f"/api/v1/companies/{company_id}/byraa/aml").status_code == 403
        assert (
            write(
                other,
                "POST",
                f"/api/v1/companies/{company_id}/byraa/aml",
                json={"risk_level": "lav"},
            ).status_code
            == 403
        )
        assert (
            write(
                other,
                "PATCH",
                f"/api/v1/companies/{company_id}/byraa/aml/{check_id}",
                json={"risk_level": "lav"},
            ).status_code
            == 403
        )
        assert (
            write(
                other, "DELETE", f"/api/v1/companies/{company_id}/byraa/aml/{check_id}"
            ).status_code
            == 403
        )

    # An admin (who holds organization:manage) can read and create AML assessments,
    # and is still blocked from deleting the completed check under 5-year retention.
    admin = _as_role("aml-admin@example.no", "admin")
    assert admin.get(f"/api/v1/companies/{company_id}/byraa/aml").status_code == 200
    blocked_del = write(admin, "DELETE", f"/api/v1/companies/{company_id}/byraa/aml/{check_id}")
    assert blocked_del.status_code == 422
    assert blocked_del.json()["code"] == "invalid_byraa_data"

    # Once reviewed_at is older than 5 years, deletion succeeds under hvitvaskingsloven § 30.
    engine = sa.create_engine(database_url.replace("sqlite+aiosqlite", "sqlite"))
    try:
        six_years_ago = utc_now() - timedelta(days=365 * 5 + 10)
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE byraa_aml_check SET reviewed_at = :ts WHERE id = :id"),
                {"ts": six_years_ago, "id": check_id},
            )
    finally:
        engine.dispose()

    expired_del = write(admin, "DELETE", f"/api/v1/companies/{company_id}/byraa/aml/{check_id}")
    assert expired_del.status_code == 204, expired_del.text
    assert admin.get(f"/api/v1/companies/{company_id}/byraa/aml").json()["status"] == "mangler"
