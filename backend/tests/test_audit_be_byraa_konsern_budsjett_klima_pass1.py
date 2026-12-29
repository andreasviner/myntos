"""Pass-1 deep-audit regression tests for byraa, klienter, konsern, budsjett, and klima."""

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
from myntos.core.config import get_settings
from myntos.db.session import get_session
from myntos.domain.byraa.oppdragsavtale_pdf import (
    EngagementLetterPdfData,
    render_oppdragsavtale_pdf,
)
from myntos.domain.identity.models import (
    AgentApproval,
    AgentApprovalKind,
    AgentApprovalStatus,
    AgentKey,
    AgentKeyScope,
)
from myntos.domain.klima import export as klima_export
from myntos.domain.klima.service import ClimateReport
from myntos.domain.konsern import avanser_skatt
from myntos.domain.konsern.errors import InvalidKonsernDataError
from myntos.domain.ledger.models import Company
from tests.conftest import register, write

ORG_A = "910000004"
ORG_B = "910000012"
ORG_C = "910000020"
ORG_D = "910000039"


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


# --- 1. Klienter & klienter_nokler ----------------------------------------------------


def test_klienter_blocks_separated_portal_origins(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = register(client, email="portal-klient@firma.no", full_name="Portal Bruker")
    org_id = session["memberships"][0]["organization_id"]
    _new_company(client, org_id, orgnr=ORG_A, name="Portal Klient AS")

    monkeypatch.setenv("ANSATT_BASE_URL", "https://ansatt.myntos.no")
    get_settings.cache_clear()
    try:
        resp = client.get(
            "/api/v1/klienter",
            headers={"Origin": "https://ansatt.myntos.no"},
        )
        assert resp.status_code == 403
        assert resp.json()["code"] == "permission_denied"
    finally:
        monkeypatch.delenv("ANSATT_BASE_URL", raising=False)
        get_settings.cache_clear()


def test_klienter_batch_keys_deterministic_lock_order_and_expired_key_approvals(
    client: TestClient,
) -> None:
    session = register(client, email="lock-klient@firma.no", full_name="Byrå Leder")
    org_id = session["memberships"][0]["organization_id"]
    cid_a = _new_company(client, org_id, orgnr=ORG_A, name="Alfa Klient AS")
    cid_b = _new_company(client, org_id, orgnr=ORG_B, name="Beta Klient AS")
    assert cid_a < cid_b

    # Capture SQL to verify deterministic ascending ORDER BY locks even when
    # the caller passes company_ids in descending order [cid_b, cid_a].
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
                "name": "Ordnet nøkkel",
                "scopes": ["read"],
                "enable_agent_access": True,
            },
        )
        assert created.status_code == 201, created.text
        issued = created.json()["issued"]
        # Caller order preserved in response while DB locks used ascending company.id.
        assert [row["company_id"] for row in issued] == [cid_b, cid_a]
        assert any("ORDER BY company.id ASC" in q for q in captured)

        key_b_id = issued[0]["key"]["id"]
        key_a_id = issued[1]["key"]["id"]

        # Seed a pending approval on key_a, then expire key_a's 1-year deadline:
        # pending_approvals_count must exclude approvals whose key is expired.
        async def _seed_expired_approval(db: Any) -> None:
            key_a = await db.scalar(select(AgentKey).where(AgentKey.id == key_a_id))
            assert key_a is not None
            key_a.created_at = utc_now() - timedelta(days=370)
            key_a.expires_at = utc_now() - timedelta(days=1)
            db.add(
                AgentApproval(
                    company_id=cid_a,
                    key_id=key_a_id,
                    kind=AgentApprovalKind.REQUEST,
                    status=AgentApprovalStatus.PENDING,
                    method="POST",
                    path=f"/api/v1/companies/{cid_a}/cashflow",
                    scope=AgentKeyScope.WRITE.value,
                    label="føre et bilag",
                    expires_at=utc_now() + timedelta(days=7),
                )
            )
            await db.commit()

        _run_db(client, _seed_expired_approval)

        overview = client.get("/api/v1/klienter/api-nokler").json()
        by_cid = {row["company_id"]: row for row in overview["clients"]}
        assert by_cid[cid_a]["pending_approvals_count"] == 0

        # Batch stop in reverse key order still locks AgentKey in ascending id order.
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
        assert stopped.json()["stopped_count"] == 2
        assert any("ORDER BY agent_key.id ASC" in q for q in captured)
    finally:
        _run_db(client, _detach)


# --- 2. Byrå --------------------------------------------------------------------------


def test_byraa_fee_overflow_signed_at_reset_and_pdf_sanitization(client: TestClient) -> None:
    session = register(client, email="byraa-audit@firma.no", full_name="Byrå Revisor")
    org_id = session["memberships"][0]["organization_id"]
    cid = _new_company(client, org_id, orgnr=ORG_A, name="Byrå Klient AS")

    # Overflowing / huge scientific-notation Decimal fee -> clean 422, never 500.
    for bad_fee in ("1E+30", "1000000000.00"):
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/byraa/oppdragsavtaler",
            json={
                "firm_name": "Trygt Regnskap AS",
                "firm_orgnr": ORG_A,
                "accountant_name": "Kari",
                "effective_from": "2026-01-01",
                "monthly_fee_nok": bad_fee,
            },
        )
        assert res.status_code == 422, (bad_fee, res.text)
        assert res.json()["code"] == "invalid_byraa_data"

    # Creating as signed stamps signed_at; moving back to "sendt" must clear signed_at.
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/byraa/oppdragsavtaler",
        json={
            "firm_name": "Trygt Regnskap AS",
            "firm_orgnr": ORG_A,
            "accountant_name": "Kari",
            "effective_from": "2026-01-01",
            "status": "signert",
        },
    )
    assert created.status_code == 201, created.text
    letter_id = created.json()["id"]
    assert created.json()["signed_at"] is not None

    reverted = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/byraa/oppdragsavtaler/{letter_id}",
        json={"status": "sendt"},
    )
    assert reverted.status_code == 200, reverted.text
    assert reverted.json()["status"] == "sendt"
    assert reverted.json()["signed_at"] is None

    # PDF sanitizer handles embedded newlines & control characters cleanly.
    pdf_bytes = render_oppdragsavtale_pdf(
        EngagementLetterPdfData(
            letter_id=letter_id,
            firm_name="Byrå\r\nNavn\x00 AS",
            firm_orgnr=ORG_A,
            accountant_name="Kari\tRegnskapsfører",
            client_name="Klient\nAS",
            client_orgnr=ORG_B,
            client_address="Gate 1\r\n0155 Oslo",
            client_signer_name="Signatar\x0b Navn",
            scope_bookkeeping=True,
            scope_vat=True,
            scope_payroll=False,
            scope_year_end=True,
            scope_advisory=False,
            monthly_fee_nok=Decimal("4500.00"),
            hourly_rate_nok=None,
            effective_from=date(2026, 1, 1),
            status="sendt",
            signed_at=None,
            notes="Merknad",
            generated_on=date(2026, 3, 1),
        )
    )
    assert pdf_bytes.startswith(b"%PDF-1.4")
    txt = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_bytes)).pages)
    assert "Registrert som signert" not in txt
    assert "Sendt til signering" in txt


# --- 3. Konsern -----------------------------------------------------------------------


def test_konsern_list_groups_redacts_2fa_locked_subsidiary(client: TestClient) -> None:
    session = register(client, email="konsern-2fa@firma.no", full_name="Konsern Eier")
    org_id = session["memberships"][0]["organization_id"]
    mor_id = _new_company(client, org_id, orgnr=ORG_A, name="Mor Uten 2FA AS")
    datter_id = _new_company(client, org_id, orgnr=ORG_B, name="Hemmelig 2FA Datter AS")

    grp = write(
        client,
        "POST",
        f"/api/v1/companies/{mor_id}/konsern/grupper",
        json={"name": "2FA Konsern"},
    )
    assert grp.status_code == 201
    gid = grp.json()["id"]

    add = write(
        client,
        "POST",
        f"/api/v1/companies/{mor_id}/konsern/grupper/{gid}/medlemmer",
        json={"member_company_id": datter_id, "ownership_percent": "100.00", "role": "datter"},
    )
    assert add.status_code == 201

    # Enforce mandatory 2FA on subsidiary ONLY (parent remains non-2FA).
    async def _lock_datter_2fa(db: Any) -> None:
        db.add(
            CompanySecurityPolicy(
                company_id=datter_id,
                require_2fa_all=True,
                require_2fa_accountants=True,
                updated_at=utc_now(),
            )
        )
        await db.commit()

    _run_db(client, _lock_datter_2fa)

    # Password-only session on parent MUST NOT receive subsidiary's name or orgnr!
    listed = client.get(f"/api/v1/companies/{mor_id}/konsern/grupper")
    assert listed.status_code == 200, listed.text
    members = {m["member_company_id"]: m for m in listed.json()[0]["members"]}
    assert members[mor_id]["member_company_name"] == "Mor Uten 2FA AS"
    assert members[datter_id]["member_company_name"] == "Uautorisert selskap"
    assert members[datter_id]["member_orgnr"] is None

    # Consolidation also refuses with 403 two_factor_required.
    cons = client.get(f"/api/v1/companies/{mor_id}/konsern/grupper/{gid}/konsolidering?aar=2026")
    assert cons.status_code == 403
    assert cons.json()["code"] == "two_factor_required"


def test_konsern_rejects_cycles_duplicate_parent_and_allows_valid_dag(client: TestClient) -> None:
    session = register(client, email="konsern-dag@firma.no", full_name="DAG Eier")
    org_id = session["memberships"][0]["organization_id"]
    a_id = _new_company(client, org_id, orgnr=ORG_A, name="Selskap A AS")
    b_id = _new_company(client, org_id, orgnr=ORG_B, name="Selskap B AS")
    c_id = _new_company(client, org_id, orgnr=ORG_C, name="Selskap C AS")
    d_id = _new_company(client, org_id, orgnr=ORG_D, name="Selskap D AS")

    def _mk_group(cid: int, name: str) -> int:
        r = write(client, "POST", f"/api/v1/companies/{cid}/konsern/grupper", json={"name": name})
        assert r.status_code == 201, r.text
        return int(r.json()["id"])

    ga = _mk_group(a_id, "Konsern A")
    gb = _mk_group(b_id, "Konsern B")
    gc = _mk_group(c_id, "Konsern C")

    # Reject mor with ownership != 100 % and reject second mor.
    bad_mor_pct = write(
        client,
        "POST",
        f"/api/v1/companies/{a_id}/konsern/grupper/{ga}/medlemmer",
        json={"member_company_id": b_id, "ownership_percent": "80.00", "role": "mor"},
    )
    assert bad_mor_pct.status_code == 422

    bad_second_mor = write(
        client,
        "POST",
        f"/api/v1/companies/{a_id}/konsern/grupper/{ga}/medlemmer",
        json={"member_company_id": b_id, "ownership_percent": "100.00", "role": "mor"},
    )
    assert bad_second_mor.status_code == 422

    # Valid edges: A -> B, B -> C.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{a_id}/konsern/grupper/{ga}/medlemmer",
            json={"member_company_id": b_id, "ownership_percent": "100.00", "role": "datter"},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{b_id}/konsern/grupper/{gb}/medlemmer",
            json={"member_company_id": c_id, "ownership_percent": "100.00", "role": "datter"},
        ).status_code
        == 201
    )

    # Direct 2-cycle B -> A MUST be rejected (422).
    cyc2 = write(
        client,
        "POST",
        f"/api/v1/companies/{b_id}/konsern/grupper/{gb}/medlemmer",
        json={"member_company_id": a_id, "ownership_percent": "100.00", "role": "datter"},
    )
    assert cyc2.status_code == 422
    assert cyc2.json()["code"] == "invalid_konsern_data"

    # Transitive 3-cycle C -> A MUST be rejected (422).
    cyc3 = write(
        client,
        "POST",
        f"/api/v1/companies/{c_id}/konsern/grupper/{gc}/medlemmer",
        json={"member_company_id": a_id, "ownership_percent": "100.00", "role": "datter"},
    )
    assert cyc3.status_code == 422
    assert cyc3.json()["code"] == "invalid_konsern_data"

    # Valid diamond DAG (A -> C, B -> D, C -> D) MUST succeed!
    for parent_cid, gid, child_cid in ((a_id, ga, c_id), (b_id, gb, d_id), (c_id, gc, d_id)):
        ok = write(
            client,
            "POST",
            f"/api/v1/companies/{parent_cid}/konsern/grupper/{gid}/medlemmer",
            json={"member_company_id": child_cid, "ownership_percent": "50.00", "role": "datter"},
        )
        assert ok.status_code == 201, ok.text


def test_konsern_elimination_overflow_and_schedule_bounds(client: TestClient) -> None:
    session = register(client, email="konsern-bnd@firma.no", full_name="Bounds Eier")
    org_id = session["memberships"][0]["organization_id"]
    cid = _new_company(client, org_id, orgnr=ORG_A, name="Bounds AS")
    grp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/konsern/grupper",
        json={"name": "X" * 160},
    )
    assert grp.status_code == 201
    gid = grp.json()["id"]

    # Elimination Infinity / 1E+30 -> clean 422, never 500.
    for bad_amt in ("Infinity", "1E+30", "1000000000000.00"):
        res = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/konsern/grupper/{gid}/elimineringer",
            json={
                "financial_year": 2026,
                "account_number": "3000",
                "description": "Overflow test",
                "debit": bad_amt,
                "credit": "0.00",
            },
        )
        assert res.status_code == 422, (bad_amt, res.text)

    # Long 160-char group name renders cleanly in consolidated PDF.
    pdf_resp = client.get(
        f"/api/v1/companies/{cid}/konsern/grupper/{gid}/konsolidering/pdf?aar=2026"
    )
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF-1.4")

    # Advanced tax schedule bounds: reject bool/0/huge employee_count & >500 rows.
    for bad_hc in (0, -3, True, 10**20):
        with pytest.raises(InvalidKonsernDataError):
            avanser_skatt.calculate_skattefunn({"internal_hours": "100", "employee_count": bad_hc})
    with pytest.raises(InvalidKonsernDataError):
        avanser_skatt.calculate_skattefunn(
            {"personnel": [{"employee_name": "A", "hours": "10"}] * 501}
        )
    with pytest.raises(InvalidKonsernDataError):
        avanser_skatt.calculate_deltakerfastsetting(
            {
                "company_taxable_result_nok": "100",
                "partners": [{"name": "P", "ownership_percent": "0.10"}] * 501,
            }
        )


# --- 4. Budsjett ----------------------------------------------------------------------


def test_budsjett_decimal_overflow_scenario_control_chars_and_exports(client: TestClient) -> None:
    session = register(client, email="bud-audit@firma.no", full_name="Budsjett Eier")
    org_id = session["memberships"][0]["organization_id"]
    cid = _new_company(client, org_id, orgnr=ORG_A, name="Budsjett Trygg AS")

    # Huge scientific-notation Decimal -> 422 invalid_budget, never 500 InvalidOperation.
    for bad_amt in ("1E+30", "1000000000000.00"):
        res = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/budsjett/2026",
            json={"lines": [{"account_number": "3000", "arsbelop": bad_amt}]},
        )
        assert res.status_code == 422, (bad_amt, res.text)
        assert res.json()["code"] == "invalid_budget"

    # Scenario with embedded newline/control chars -> 422 invalid_budget.
    bad_scen = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/budsjett/2026",
        json={
            "scenario": "Base\r\n=CMD('evil')",
            "lines": [{"account_number": "3000", "arsbelop": "12000.00"}],
        },
    )
    assert bad_scen.status_code == 422, bad_scen.text
    assert bad_scen.json()["code"] == "invalid_budget"

    # Balance budget PDF footnote accurately reflects IB & 1000-2999, and CSV guards period_label.
    dim_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVD", "description": "=HYPERLINK"},
    )
    assert dim_resp.status_code == 201, dim_resp.text
    dim_id = next(d["id"] for d in dim_resp.json() if d["code"] == "AVD")
    val_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "01", "description": "Avdeling\n=SUM(1,1)"},
    )
    assert val_resp.status_code == 201, val_resp.text
    val_id = next(d["values"][0]["id"] for d in val_resp.json() if d["id"] == dim_id)

    saved_bal = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/budsjett/2026",
        json={
            "budget_kind": "balanse",
            "dimension_value_id": val_id,
            "name": "B" * 120,
            "lines": [{"account_number": "1920", "arsbelop": "100000.00"}],
        },
    )
    assert saved_bal.status_code == 200, saved_bal.text

    csv_resp = client.get(
        f"/api/v1/companies/{cid}/budsjett/2026/csv?budget_kind=balanse&dimension_value_id={val_id}"
    )
    assert csv_resp.status_code == 200
    csv_lines = csv_resp.content.decode("utf-8-sig").split("\r\n")
    periode_line = next(line for line in csv_lines if line.startswith("Periode;"))
    # Embedded newline stripped from Periode row so it never splits into a raw formula row.
    assert "\n" not in periode_line
    assert "Avdeling =SUM(1,1)" in periode_line

    pdf_resp = client.get(
        f"/api/v1/companies/{cid}/budsjett/2026/pdf?budget_kind=balanse&dimension_value_id={val_id}"
    )
    assert pdf_resp.status_code == 200
    pdf_txt = "\n".join(
        p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_resp.content)).pages
    )
    assert "1000-2999" in pdf_txt
    assert "inkl. IB" in pdf_txt


# --- 5. Klima -------------------------------------------------------------------------


def test_klima_overflow_guards_and_pdf_rounding_parity(client: TestClient) -> None:
    session = register(client, email="klima-audit@firma.no", full_name="Klima Eier")
    org_id = session["memberships"][0]["organization_id"]
    cid = _new_company(client, org_id, orgnr=ORG_A, name="Klima Trygg AS")

    # Infinity, huge exponent, and Numeric(14,3) / Numeric(14,2) overflow -> 422, never 500.
    for payload in (
        {
            "financial_year": 2026,
            "scope": "scope_2",
            "category": "strom",
            "description": "Inf test",
            "activity_amount": "Infinity",
            "activity_unit": "kWh",
        },
        {
            "financial_year": 2026,
            "scope": "scope_2",
            "category": "strom",
            "description": "Huge exp",
            "activity_amount": "1E+30",
            "activity_unit": "kWh",
        },
        {
            "financial_year": 2026,
            "scope": "scope_1",
            "category": "diesel",
            "description": "Numeric(14,3) overflow",
            "activity_amount": "100000000000.000",
            "activity_unit": "liter_diesel",
        },
        {
            "financial_year": 2026,
            "scope": "scope_3",
            "category": "direkte",
            "description": "CO2e overflow",
            "activity_amount": "1.000",
            "activity_unit": "kg_co2e",
            "co2e_kg": "1000000000000.00",
        },
    ):
        res = write(client, "POST", f"/api/v1/companies/{cid}/klima/aktiviteter", json=payload)
        assert res.status_code == 422, (payload["description"], res.text)

    # Rounding parity: 0.50 kg -> 0.0005 tonnes -> ROUND_HALF_UP = 0.001 tonnes in BOTH
    # JSON report and VSME PDF (previously banker's rounding in PDF gave 0,000 tonn).
    comp = Company(id=cid, name="Klima Trygg AS", orgnr=ORG_A, vat_registered=True)
    report = ClimateReport(
        company_id=cid,
        financial_year=2026,
        scope_1_kg=Decimal("0.50"),
        scope_2_kg=Decimal("0.00"),
        scope_3_kg=Decimal("0.00"),
        spend_based_kg=Decimal("0.00"),
        activity_based_kg=Decimal("0.50"),
        total_co2e_kg=Decimal("0.50"),
        total_co2e_tonnes=Decimal("0.001"),
        prior_year=2025,
        prior_year_total_kg=Decimal("0.00"),
        yoy_change_kg=Decimal("0.50"),
        yoy_change_percent=None,
        revenue_nok=Decimal("0.00"),
        intensity_kg_per_mnok=None,
        spend_lines=(),
        overrides=(),
        categories=(),
    )
    pdf_bytes = klima_export.render_vsme_pdf(comp, report, generated_on=date(2026, 3, 1))
    pdf_txt = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_bytes)).pages)
    assert "0,001 tonn" in pdf_txt
