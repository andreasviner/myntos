"""Pass-2 deep-audit regression tests for byraa, klienter, konsern, budsjett, and klima."""

from __future__ import annotations

import contextlib
import io
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import event, select

from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.core.clock import utc_now
from myntos.db.session import get_session
from myntos.domain.byraa.oppdragsavtale_pdf import (
    EngagementLetterPdfData,
    render_oppdragsavtale_pdf,
)
from myntos.domain.identity.errors import (
    BankidAccountError,
    ReauthenticationRequiredError,
    TwoFactorRequiredError,
)
from myntos.domain.identity.models import (
    AgentKeyScope,
    CompanyMembership,
    IdentityProvider,
    User,
    UserIdentity,
    UserSession,
)
from myntos.domain.klienter import keys_service
from myntos.domain.klienter import service as klienter_service
from myntos.domain.konsern import avanser_skatt
from myntos.domain.konsern import service as konsern_service
from myntos.domain.konsern.errors import InvalidKonsernDataError
from myntos.domain.ledger.models import Company
from tests.conftest import register, write

ORG_A = "910000004"
ORG_B = "910000012"
HUGE_ID = 9_999_999_999_999


def _run_db(client: TestClient, fn: Callable[[Any], Awaitable[None]]) -> None:
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def _go() -> None:
        sessions = override()
        session = await sessions.__anext__()
        await fn(session)
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()

    portal = client.portal
    assert portal is not None
    portal.call(_go)


def _new_company(client: TestClient, org_id: int, *, orgnr: str, name: str) -> int:
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "organisation_form": "AS",
            "vat_registered": True,
            "first_financial_year": 2026,
        },
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


# --- 1. Klienter & klienter_nokler (Cross-part handoff + TOCTOU + bounds) ------------


def test_klienter_batch_issue_and_stop_lock_user_before_company_and_verify_session(
    client: TestClient,
) -> None:
    session = register(client, email="p2-klient@firma.no", full_name="Byrå Eier")
    org_id = session["memberships"][0]["organization_id"]
    cid_a = _new_company(client, org_id, orgnr=ORG_A, name="Alfa AS")
    cid_b = _new_company(client, org_id, orgnr=ORG_B, name="Beta AS")
    assert cid_a < cid_b

    captured: list[str] = []

    def _on_sql(_conn: Any, _cur: Any, stmt: str, _p: Any, _ctx: Any, _em: Any) -> None:
        captured.append(" ".join(stmt.split()))

    async def _attach(db: Any) -> None:
        event.listen(db.get_bind(), "before_cursor_execute", _on_sql)

    async def _detach(db: Any) -> None:
        event.remove(db.get_bind(), "before_cursor_execute", _on_sql)

    _run_db(client, _attach)
    try:
        created = write(
            client,
            "POST",
            "/api/v1/klienter/api-nokler/opprett",
            json={
                "company_ids": [cid_b, cid_a],
                "name": "Kanonisk lås",
                "scopes": ["read"],
                "enable_agent_access": True,
            },
        )
        assert created.status_code == 201, created.text
        # Verify canonical User -> Company lock ordering in batch_issue_client_keys.
        # On SQLite, FOR UPDATE is stripped, so inspect the query order directly:
        # app_user lookup runs BEFORE company/company_membership ORDER BY company.id ASC.
        user_idx = next(
            (i for i, q in enumerate(captured) if "FROM app_user WHERE app_user.id" in q),
            -1,
        )
        company_idx = next(
            (i for i, q in enumerate(captured) if "ORDER BY company.id ASC" in q),
            -1,
        )
        assert user_idx != -1 and company_idx != -1
        assert user_idx < company_idx

        issued = created.json()["issued"]
        key_b_id = issued[0]["key"]["id"]
        key_a_id = issued[1]["key"]["id"]

        # Verify canonical User -> Company -> AgentKey order on batch_stop_client_keys.
        captured.clear()
        stopped = write(
            client,
            "POST",
            "/api/v1/klienter/api-nokler/stopp",
            json={
                "keys": [
                    {"company_id": cid_b, "key_id": key_b_id},
                    {"company_id": cid_a, "key_id": key_a_id},
                ]
            },
        )
        assert stopped.status_code == 200, stopped.text
        u_idx = next(
            (i for i, q in enumerate(captured) if "FROM app_user WHERE app_user.id" in q),
            -1,
        )
        c_idx = next(
            (i for i, q in enumerate(captured) if "ORDER BY company.id ASC" in q),
            -1,
        )
        k_idx = next(
            (i for i, q in enumerate(captured) if "ORDER BY agent_key.id ASC" in q),
            -1,
        )
        assert u_idx != -1 and c_idx != -1 and k_idx != -1
        assert u_idx < c_idx < k_idx
    finally:
        _run_db(client, _detach)


def test_klienter_batch_keys_reject_revoked_session_bankid_switch_nul_and_huge_ids(
    client: TestClient,
) -> None:
    session = register(client, email="p2-toctou@firma.no", full_name="TOCTOU Eier")
    org_id = session["memberships"][0]["organization_id"]
    cid = _new_company(client, org_id, orgnr=ORG_A, name="TOCTOU AS")

    # API input guards: NUL byte in name -> 422; huge company_id -> 404 (not 500);
    # huge ref in stopp -> 422.
    bad_nul = write(
        client,
        "POST",
        "/api/v1/klienter/api-nokler/opprett",
        json={"company_ids": [cid], "name": "Nøkkel\x00bad", "scopes": ["read"]},
    )
    assert bad_nul.status_code == 422

    bad_cid = write(
        client,
        "POST",
        "/api/v1/klienter/api-nokler/opprett",
        json={"company_ids": [HUGE_ID], "name": "Ok navn", "scopes": ["read"]},
    )
    assert bad_cid.status_code == 404

    bad_stop = write(
        client,
        "POST",
        "/api/v1/klienter/api-nokler/stopp",
        json={"keys": [{"company_id": HUGE_ID, "key_id": 1}]},
    )
    assert bad_stop.status_code == 422

    # Service-level TOCTOU tests: revoked session & concurrent BankID switch.
    async def _test_toctou(db: Any) -> None:
        user = await db.scalar(select(User).where(User.email == "p2-toctou@firma.no"))
        assert user is not None
        live_sess = await db.scalar(select(UserSession).where(UserSession.user_id == user.id))
        assert live_sess is not None

        # Simulate concurrent session revocation before batch_issue_client_keys / batch_stop.
        live_sess.revoked_at = utc_now() - timedelta(seconds=1)
        await db.flush()

        with pytest.raises(ReauthenticationRequiredError):
            await keys_service.batch_issue_client_keys(
                db,
                user=user,
                session=live_sess,
                company_ids=[cid],
                name="Stale session",
                scopes=frozenset({AgentKeyScope.READ}),
                approval_scopes=frozenset(),
                enable_agent_access=True,
            )

        with pytest.raises(ReauthenticationRequiredError):
            await keys_service.batch_stop_client_keys(
                db,
                user=user,
                session=live_sess,
                key_refs=[(cid, 1)],
            )

        # Restore session liveness, then simulate BankID switch under lock.
        live_sess.revoked_at = None
        db.add(
            UserIdentity(
                user_id=user.id,
                provider=IdentityProvider.BANKID,
                subject="bankid-sub-123",
                email_at_provider=None,
            )
        )
        await db.flush()

        with pytest.raises(BankidAccountError):
            await keys_service.batch_issue_client_keys(
                db,
                user=user,
                session=live_sess,
                company_ids=[cid],
                name="BankID race",
                scopes=frozenset({AgentKeyScope.READ}),
                approval_scopes=frozenset(),
                enable_agent_access=True,
            )

        # Confirm agent_access_enabled was NOT flipped to True.
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        assert comp.agent_access_enabled is False

        # Inactive user fails closed in klienter overview 2FA filter.
        membership = await db.scalar(
            select(CompanyMembership).where(
                CompanyMembership.company_id == cid,
                CompanyMembership.user_id == user.id,
            )
        )
        assert membership is not None
        user.is_active = False
        await db.flush()
        filtered = await klienter_service._filter_2fa_compliant_pairs(
            db,
            user_id=user.id,
            pairs=[(comp, membership)],
            session=live_sess,
        )
        assert filtered == []
        await db.rollback()

    _run_db(client, _test_toctou)


# --- 2. Konsern (int32, NUL, post-lock 2FA, avanser_skatt overflow) ------------------


def test_konsern_int32_nul_post_lock_2fa_and_schedule_overflow(client: TestClient) -> None:
    session = register(client, email="p2-konsern@firma.no", full_name="Konsern Eier")
    org_id = session["memberships"][0]["organization_id"]
    mor_id = _new_company(client, org_id, orgnr=ORG_A, name="Mor P2 AS")
    datter_id = _new_company(client, org_id, orgnr=ORG_B, name="Datter P2 AS")

    # Out-of-int32 IDs return clean 404, never 500.
    assert (
        write(client, "DELETE", f"/api/v1/companies/{mor_id}/konsern/grupper/{HUGE_ID}").status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/companies/{mor_id}/konsern/grupper/{HUGE_ID}/elimineringer"
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/companies/{mor_id}/konsern/grupper/{HUGE_ID}/konsolidering?aar=2026"
        ).status_code
        == 404
    )

    # NUL byte in group name/description -> 422.
    bad_grp = write(
        client,
        "POST",
        f"/api/v1/companies/{mor_id}/konsern/grupper",
        json={"name": "Konsern\x00A"},
    )
    assert bad_grp.status_code == 422
    assert bad_grp.json()["code"] == "invalid_konsern_data"

    grp = write(
        client,
        "POST",
        f"/api/v1/companies/{mor_id}/konsern/grupper",
        json={"name": "Konsern P2"},
    )
    assert grp.status_code == 201
    gid = grp.json()["id"]

    # Out-of-int32 member_company_id, member_id, elimination_id -> 404.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{mor_id}/konsern/grupper/{gid}/medlemmer",
            json={"member_company_id": HUGE_ID, "ownership_percent": "100.00", "role": "datter"},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{mor_id}/konsern/grupper/{gid}/medlemmer/{HUGE_ID}",
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{mor_id}/konsern/grupper/{gid}/elimineringer/{HUGE_ID}",
        ).status_code
        == 404
    )

    # NUL byte in elimination description -> 422.
    bad_elim = write(
        client,
        "POST",
        f"/api/v1/companies/{mor_id}/konsern/grupper/{gid}/elimineringer",
        json={
            "financial_year": 2026,
            "account_number": "3000",
            "description": "Elim\x00test",
            "debit": "100.00",
            "credit": "0.00",
        },
    )
    assert bad_elim.status_code == 422
    assert bad_elim.json()["code"] == "invalid_konsern_data"

    # Deltakerfastsetting: huge shielding_rate_percent must raise InvalidKonsernDataError (422),
    # NOT crash with decimal.InvalidOperation (500)!
    overflow_res = write(
        client,
        "POST",
        f"/api/v1/companies/{mor_id}/konsern/skatteberegning/deltakerfastsetting/beregn?aar=2026",
        json={
            "payload": {
                "company_taxable_result_nok": "100000",
                "shielding_rate_percent": "1000000000000000",
                "partners": [
                    {
                        "name": "Partner A",
                        "ownership_percent": "100",
                        "shielding_basis_nok": "1000000000000000",
                    }
                ],
            }
        },
    )
    assert overflow_res.status_code == 422, overflow_res.text
    assert overflow_res.json()["code"] == "invalid_konsern_data"

    # Rate > 100 % rejected; zero with tiny exponent "0E-20" accepted; NUL in name rejected.
    with pytest.raises(InvalidKonsernDataError):
        avanser_skatt.calculate_deltakerfastsetting(
            {
                "company_taxable_result_nok": "1000",
                "shielding_rate_percent": "150",
                "partners": [{"name": "A", "ownership_percent": "100"}],
            }
        )
    with pytest.raises(InvalidKonsernDataError):
        avanser_skatt.calculate_deltakerfastsetting(
            {
                "company_taxable_result_nok": "1000",
                "partners": [{"name": "A\x00B", "ownership_percent": "100"}],
            }
        )
    ok_zero = avanser_skatt.calculate_skattefunn(
        {"project_name": "Null-eksponent", "external_rd_costs": "0E-20"}
    )
    assert ok_zero["result"]["external_rd_costs_nok"] == "0.00"

    # Post-lock fresh 2FA enforcement in add_group_member.
    async def _test_add_member_2fa(db: Any) -> None:
        user = await db.scalar(select(User).where(User.email == "p2-konsern@firma.no"))
        mor = await db.scalar(select(Company).where(Company.id == mor_id))
        sess = await db.scalar(select(UserSession).where(UserSession.user_id == user.id))
        assert user is not None and mor is not None and sess is not None
        db.add(
            CompanySecurityPolicy(
                company_id=datter_id,
                require_2fa_all=True,
                require_2fa_accountants=True,
                updated_at=utc_now(),
            )
        )
        await db.flush()
        with pytest.raises(TwoFactorRequiredError):
            await konsern_service.add_group_member(
                db,
                company=mor,
                user_id=user.id,
                agent_key=None,
                group_id=gid,
                member_company_id=datter_id,
                ownership_percent=Decimal("100.00"),
                role="datter",
                session=sess,
            )
        await db.rollback()

    _run_db(client, _test_add_member_2fa)


# --- 3. Byrå (int32, NUL bytes, PDF notes sanitization) ------------------------------


def test_byraa_int32_nul_guards_and_pdf_notes_sanitization(client: TestClient) -> None:
    session = register(client, email="p2-byraa@firma.no", full_name="Byrå P2")
    org_id = session["memberships"][0]["organization_id"]
    cid = _new_company(client, org_id, orgnr=ORG_A, name="Byrå P2 AS")

    # Out-of-int32 IDs return clean 404 or empty list, never 500.
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/byraa/aml/{HUGE_ID}",
            json={"risk_level": "lav"},
        ).status_code
        == 404
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/byraa/aml/{HUGE_ID}").status_code == 404
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/byraa/oppdragsavtaler/{HUGE_ID}/pdf").status_code
        == 404
    )
    assert (
        write(
            client, "DELETE", f"/api/v1/companies/{cid}/byraa/oppdragsavtaler/{HUGE_ID}"
        ).status_code
        == 404
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/byraa/sjekklister/{HUGE_ID}").status_code
        == 404
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/byraa/bilagskommentarer",
            json={"transaction_pk": HUGE_ID, "body": "Hei"},
        ).status_code
        == 404
    )
    assert (
        write(
            client,
            "DELETE",
            f"/api/v1/companies/{cid}/byraa/bilagskommentarer/{HUGE_ID}",
        ).status_code
        == 404
    )
    empty_comments = client.get(
        f"/api/v1/companies/{cid}/byraa/bilagskommentarer?transaction_pk={HUGE_ID}"
    )
    assert empty_comments.status_code == 200
    assert empty_comments.json() == []

    # NUL bytes rejected cleanly with 422 across all byraa inputs.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/byraa/aml",
            json={"risk_level": "lav", "assessment_notes": "Notat\x00bad"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/byraa/oppdragsavtaler",
            json={
                "firm_name": "Byrå\x00AS",
                "firm_orgnr": ORG_A,
                "accountant_name": "Kari",
                "effective_from": "2026-01-01",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/byraa/sjekklister",
            json={"period_label": "2026-T1", "checklist_kind": "mva", "items": ["Punkt\x001"]},
        ).status_code
        == 422
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/byraa/sjekklister?period_label=2026%00T1").status_code
        == 422
    )

    # Engagement letter PDF sanitizes control bytes inside multi-paragraph notes.
    pdf_bytes = render_oppdragsavtale_pdf(
        EngagementLetterPdfData(
            letter_id=1,
            firm_name="Trygt Byrå AS",
            firm_orgnr=ORG_A,
            accountant_name="Kari",
            client_name="Klient AS",
            client_orgnr=ORG_B,
            client_address="Oslo",
            client_signer_name="Ola",
            scope_bookkeeping=True,
            scope_vat=True,
            scope_payroll=False,
            scope_year_end=True,
            scope_advisory=False,
            monthly_fee_nok=Decimal("3000.00"),
            hourly_rate_nok=None,
            effective_from=date(2026, 1, 1),
            status="utkast",
            signed_at=None,
            notes="Første\x00avsnitt\nAndre\x0bavsnitt",
            generated_on=date(2026, 4, 1),
        )
    )
    assert pdf_bytes.startswith(b"%PDF-1.4")
    txt = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_bytes)).pages)
    assert "Første avsnitt" in txt
    assert "Andre avsnitt" in txt


# --- 4. Budsjett & Klima (NUL bytes, int32, year 2000 boundary) ----------------------


def test_budsjett_and_klima_nul_int32_and_year_2000_boundary(client: TestClient) -> None:
    session = register(client, email="p2-budklima@firma.no", full_name="Budsjett Klima")
    org_id = session["memberships"][0]["organization_id"]
    cid = _new_company(client, org_id, orgnr=ORG_A, name="Budsjett Klima AS")

    # Budsjett: NUL in name/notes -> 422; huge dimension_value_id -> 404.
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/budsjett/2026",
            json={"name": "Budsjett\x002026", "lines": []},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/budsjett/2026",
            json={"notes": "Notat\x00test", "lines": []},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/budsjett/2026",
            json={"dimension_value_id": HUGE_ID, "lines": []},
        ).status_code
        == 404
    )

    # Klima: NUL in category/description -> 422; huge override_id -> 404; year 2000 report -> 200.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/klima/aktiviteter",
            json={
                "financial_year": 2026,
                "scope": "scope_2",
                "category": "strom\x00bad",
                "description": "Kontor",
                "activity_amount": "100.000",
                "activity_unit": "kWh",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/klima/aktiviteter",
            json={
                "financial_year": 2026,
                "scope": "scope_2",
                "category": "strom",
                "description": "Kontor\x00bad",
                "activity_amount": "100.000",
                "activity_unit": "kWh",
            },
        ).status_code
        == 422
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/klima/aktiviteter/{HUGE_ID}").status_code
        == 404
    )
    yr2000 = client.get(f"/api/v1/companies/{cid}/klima/rapport?aar=2000")
    assert yr2000.status_code == 200, yr2000.text
    assert yr2000.json()["prior_year"] == 1999
    assert yr2000.json()["prior_year_total_kg"] == "0.00"
