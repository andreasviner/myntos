"""Regression tests for be-fravaer-nav-hr audit pass 2."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.fravaer import nav_sync
from myntos.domain.fravaer import service as fravaer_service
from myntos.domain.fravaer._nav_sync_helpers import _extract_uuid_from_error
from myntos.domain.fravaer.errors import (
    AbsenceNotFoundError,
    InvalidAbsenceDataError,
    NavInntektsmeldingStateError,
)
from myntos.domain.fravaer.models import (
    InntektsmeldingDraft,
    InntektsmeldingStatus,
    NavForespoersel,
    NavSykmelding,
)
from myntos.domain.hr import service as hr_service
from myntos.domain.hr.errors import InvalidHrDataError
from myntos.domain.identity.access import Permission
from myntos.domain.identity.errors import AgentKeyStoppedError, PermissionDeniedError
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    CompanyMembership,
    OrganizationRole,
    UserSession,
)
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.integrations.nav import errors as nav_errors
from myntos.integrations.nav import foreldrepenger as nav_fp
from myntos.integrations.nav import sif as nav_sif
from myntos.integrations.nav import sykepenger as nav_syk
from myntos.integrations.nav.errors import NavDuplicateError, NavValidationError
from tests.conftest import insert_system_user, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_fravaer import FNR_YOUNG, _setup_employee
from tests.test_lonn import TENOR_FNR_1

HUGE_INT32 = 2_147_483_648
ORGNR = "910000012"
SAMPLE_UUID = "11111111-2222-4333-8444-555555555555"
SEND_UUID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


def _session_factory(client: TestClient) -> Callable[[], AsyncSession]:
    return client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined,no-any-return]


def _run_with_session[T](client: TestClient, fn: Callable[[AsyncSession], Awaitable[T]]) -> T:
    factory = _session_factory(client)

    async def _runner() -> T:
        async with factory() as session:
            result = await fn(session)
            await session.commit()
            return result

    assert client.portal is not None
    return client.portal.call(_runner)


@pytest.fixture(autouse=True)
def _pii_key_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


# --- 1. PostgreSQL INT32 (1..2_147_483_647) bounds across all owned modules ---


def test_int32_bounds_across_fravaer_nav_hr_and_vaktplan(client: TestClient) -> None:
    """Out-of-range INT4 IDs & offsets return 404/200/422 instead of PostgreSQL DataError 500."""
    # NAV loepenr INT32 bounds in extract_int.
    assert nav_errors.extract_int(HUGE_INT32) is None
    assert nav_errors.extract_int(-1) is None
    assert nav_errors.extract_int(2_147_483_647) == 2_147_483_647
    assert nav_errors.extract_int("2147483648") is None

    sess = register(client, "int32-pass2@example.no")
    org_id = int(sess["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORGNR, name="Int32 Audit AS")
    cid = int(company["id"])

    # Pending cross-part handoff: direct delete_absence guard on INT32 bounds.
    async def _check_direct_fravaer_bounds(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        for bad_id in (0, -5, HUGE_INT32):
            with pytest.raises(AbsenceNotFoundError):
                await fravaer_service.delete_absence(db, company=co, absence_id=bad_id)
        with pytest.raises(InvalidAbsenceDataError):
            await fravaer_service.list_absences(db, co, year=99999)
        with pytest.raises(InvalidAbsenceDataError):
            await fravaer_service.list_absences(db, co, offset=-1)
        assert await fravaer_service.list_absences(db, co, offset=HUGE_INT32) == []

    _run_with_session(client, _check_direct_fravaer_bounds)

    # Fravær + NAV HTTP routes.
    for bad in (0, HUGE_INT32):
        assert (
            client.get(f"/api/v1/companies/{cid}/fravaer/registreringer/{bad}").status_code == 404
        )
        assert (
            write(
                client,
                "PATCH",
                f"/api/v1/companies/{cid}/fravaer/registreringer/{bad}",
                json={"notes": "x"},
            ).status_code
            == 404
        )
        assert (
            write(
                client, "DELETE", f"/api/v1/companies/{cid}/fravaer/registreringer/{bad}"
            ).status_code
            == 404
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/fravaer/registreringer/{bad}/godkjenn",
            ).status_code
            == 404
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/fravaer/registreringer/{bad}/avvis",
                json={"reason": "Nei"},
            ).status_code
            == 404
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/fravaer/registreringer/{bad}/nav-refusjon",
                json={},
            ).status_code
            == 404
        )
        assert (
            client.get(f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{bad}").status_code == 404
        )
        assert (
            write(
                client,
                "PATCH",
                f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{bad}",
                json={"contact_name": "Ola"},
            ).status_code
            == 404
        )
        assert (
            client.get(f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{bad}/xml").status_code
            == 404
        )
        assert (
            client.get(f"/api/v1/companies/{cid}/fravaer/inntektsmelding/{bad}/pdf").status_code
            == 404
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/fravaer/nav/sykmeldinger/{bad}/importer",
            ).status_code
            == 404
        )
        assert (
            client.get(f"/api/v1/companies/{cid}/fravaer/nav/sykmeldinger/{bad}/pdf").status_code
            == 404
        )
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{cid}/fravaer/nav/forespoersler/{bad}/utkast",
            ).status_code
            == 404
        )

    r_list = client.get(f"/api/v1/companies/{cid}/fravaer/registreringer?employee_id={HUGE_INT32}")
    assert r_list.status_code == 200
    assert r_list.json()["items"] == []
    assert (
        client.get(
            f"/api/v1/companies/{cid}/fravaer/registreringer?offset={HUGE_INT32}"
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/fravaer/inntektsmelding?employee_id={HUGE_INT32}"
        ).json()["items"]
        == []
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/fravaer/nav/forespoersler?employee_id={HUGE_INT32}"
        ).json()["items"]
        == []
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/fravaer/nav/sykmeldinger?employee_id={HUGE_INT32}"
        ).json()["items"]
        == []
    )

    # HR HTTP routes.
    assert client.get(f"/api/v1/companies/{cid}/hr/profiler/{HUGE_INT32}").status_code == 404
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/hr/profiler/{HUGE_INT32}",
            json={"job_title": "Leder"},
        ).status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/hr/kontrakter?employee_id={HUGE_INT32}").json() == []
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/hr/kontrakter/{HUGE_INT32}",
            json={"title": "Sjef"},
        ).status_code
        == 404
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/hr/kontrakter/{HUGE_INT32}").status_code
        == 404
    )
    assert client.get(f"/api/v1/companies/{cid}/hr/kontrakter/{HUGE_INT32}/pdf").status_code == 404
    assert (
        client.get(f"/api/v1/companies/{cid}/hr/sjekkliste?employee_id={HUGE_INT32}").json() == []
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/hr/sjekkliste/{HUGE_INT32}",
            json={"completed": True},
        ).status_code
        == 404
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/hr/sjekkliste/{HUGE_INT32}").status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/hr/sertifikater?employee_id={HUGE_INT32}").json() == []
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/hr/sertifikater/{HUGE_INT32}",
            json={"name": "HMS"},
        ).status_code
        == 404
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/hr/sertifikater/{HUGE_INT32}").status_code
        == 404
    )
    assert client.get(f"/api/v1/companies/{cid}/hr/utstyr?employee_id={HUGE_INT32}").json() == []
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/hr/utstyr/{HUGE_INT32}",
            json={"item_name": "PC"},
        ).status_code
        == 404
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/hr/utstyr/{HUGE_INT32}").status_code
        == 404
    )

    # Vaktplan HTTP routes.
    r_uke = client.get(
        f"/api/v1/companies/{cid}/vaktplan/uke?employee_id={HUGE_INT32}&dimension_value_id={HUGE_INT32}"
    )
    assert r_uke.status_code == 200
    assert r_uke.json()["shifts"] == []
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}/vaktplan/vakter/{HUGE_INT32}",
            json={"role_label": "Kveld"},
        ).status_code
        == 404
    )
    assert (
        write(client, "DELETE", f"/api/v1/companies/{cid}/vaktplan/vakter/{HUGE_INT32}").status_code
        == 404
    )
    r_pub = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/vaktplan/publiser",
        json={"shift_ids": [HUGE_INT32]},
    )
    assert r_pub.status_code == 200
    assert r_pub.json()["published_count"] == 0
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/vaktplan/bytter/{HUGE_INT32}/behandle",
            json={"approve": False},
        ).status_code
        == 404
    )
    assert (
        write(
            client, "DELETE", f"/api/v1/companies/{cid}/vaktplan/allokeringer/{HUGE_INT32}"
        ).status_code
        == 404
    )


# --- 2. NUL-byte (\x00) guards across plaintext String columns & NAV wire parsers ---


def test_nul_byte_guards_across_fravaer_hr_vaktplan_and_nav_clients(client: TestClient) -> None:
    """NUL bytes in user text return 422 (never PG 500); NAV parsers strip upstream NUL bytes."""
    assert nav_errors.clean_str("AKTIV\x00\x07") == "AKTIV"
    assert nav_errors.scrub_nav_message("Feil\x00melding") == "Feilmelding"
    assert nav_errors.safe_nav_error_code("ERR\x00_1") == "ERR_1"

    sess = register(client, "nul-pass2@example.no")
    org_id = int(sess["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORGNR, name="NUL Audit AS")
    cid = int(company["id"])
    emp_id = _setup_employee(
        client, cid, full_name="Nils Nul", fnr=FNR_YOUNG, monthly_salary="50000.00"
    )
    proj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={"code": "NUL-1", "name": "Nul Prosjekt"},
    ).json()
    proj_id = int(proj["id"])

    # Fravær NUL checks.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/fravaer/registreringer",
            json={
                "employee_id": emp_id,
                "kind": "ferie",
                "start_date": f"{THIS_YEAR}-04-01",
                "end_date": f"{THIS_YEAR}-04-02",
                "notes": "bad\x00note",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
            json={
                "employee_id": emp_id,
                "ytelse": "sykepenger",
                "first_absence_day": f"{THIS_YEAR}-04-01",
                "contact_name": "Ola\x00Leder",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
            json={
                "employee_id": emp_id,
                "ytelse": "sykepenger",
                "first_absence_day": f"{THIS_YEAR}-04-01",
                "contact_phone": "4000\x00000",
            },
        ).status_code
        == 422
    )
    r_foresp_nul = client.get(
        f"/api/v1/companies/{cid}/fravaer/nav/forespoersler", params={"status": "AKTIV\x00"}
    )
    assert r_foresp_nul.status_code == 200
    assert r_foresp_nul.json()["items"] == []

    # HR NUL checks across all 5 tables.
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/hr/profiler/{emp_id}",
            json={"job_title": "Sjef\x00"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/hr/kontrakter",
            json={
                "employee_id": emp_id,
                "contract_type": "fast",
                "title": "Utvikler\x00",
                "start_date": f"{THIS_YEAR}-01-01",
                "workplace": "Oslo",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/hr/sjekkliste",
            json={"employee_id": emp_id, "phase": "onboarding", "title": "Punkt\x00"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/hr/sertifikater",
            json={"employee_id": emp_id, "name": "HMS\x00"},
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/hr/utstyr",
            json={
                "employee_id": emp_id,
                "item_name": "PC\x00",
                "handed_out_on": f"{THIS_YEAR}-01-01",
            },
        ).status_code
        == 422
    )

    # Vaktplan NUL checks across shifts, swaps, and allocations.
    monday = date(THIS_YEAR, 3, 2)
    monday = monday - timedelta(days=monday.weekday())
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/vaktplan/vakter",
            json={
                "employee_id": emp_id,
                "shift_date": monday.isoformat(),
                "start_time": "08:00",
                "end_time": "16:00",
                "role_label": "Dag\x00",
            },
        ).status_code
        == 422
    )
    ok_shift = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/vaktplan/vakter",
        json={
            "employee_id": emp_id,
            "shift_date": monday.isoformat(),
            "start_time": "08:00",
            "end_time": "16:00",
            "role_label": "Dag",
            "status": "publisert",
        },
    )
    assert ok_shift.status_code == 201
    shift_id = int(ok_shift.json()["id"])
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/vaktplan/bytter",
            json={
                "shift_id": shift_id,
                "from_employee_id": emp_id,
                "reason": "Syk\x00barn",
            },
        ).status_code
        == 422
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/vaktplan/allokeringer",
            json={
                "employee_id": emp_id,
                "project_id": proj_id,
                "week_start": monday.isoformat(),
                "allocated_hours": "8.00",
                "notes": "bad\x00note",
            },
        ).status_code
        == 422
    )


# --- 3. NAV SSRF base_url guard, Bearer token header-injection guard, 409 structured ID ---


def test_nav_base_url_ssrf_token_header_injection_and_409_structured_id() -> None:
    """NAV clients reject unsafe/internal base URLs and CRLF tokens, and extract 409 UUIDs."""
    for unsafe_url in (
        "http://169.254.169.254",
        "https://169.254.169.254",
        "https://127.0.0.1:8443",
        "https://localhost",
        "https://10.0.0.1",
        "https://user:pass@sykepenger-api.nav.no",
        "https://sykepenger-api.nav.no?redirect=evil",
        "http://sykepenger-api.nav.no",
    ):
        cfg = Settings(
            nav_sykepenger_api_base_url=unsafe_url,
            nav_foreldrepenger_api_base_url=unsafe_url,
            nav_sif_api_base_url=unsafe_url,
        )
        with pytest.raises(NavValidationError):
            nav_syk.base_url(cfg)
        with pytest.raises(NavValidationError):
            nav_fp.base_url(cfg)
        with pytest.raises(NavValidationError):
            nav_sif.base_url(cfg)

    for bad_token in ("", "tok\r\nX-Evil: 1", "tok\nnext", "tok\x00null", "tok with space"):
        with pytest.raises(NavValidationError):
            nav_errors.auth_headers(bad_token, correlation_id=SAMPLE_UUID)

    dup_resp = httpx.Response(
        409,
        json={"innsendingId": SEND_UUID, "feilkode": "DUPLIKAT", "feilmelding": "Allerede sendt"},
    )
    with pytest.raises(NavDuplicateError) as exc_info:
        nav_errors.raise_for_nav_error(
            dup_resp, api_name="sykepenger", operation="submit", correlation_id=SAMPLE_UUID
        )
    assert exc_info.value.innsending_id == SEND_UUID
    assert _extract_uuid_from_error(exc_info.value, exclude={SAMPLE_UUID}) == SEND_UUID


# --- 4. Post-I/O live user/session/key/membership/closed-company/orgnr re-checks ---


def test_nav_post_io_revoked_session_demoted_member_revoked_key_and_closed_company(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Post-I/O auth/company re-checks stop revoked callers & closed/changed companies."""
    cfg = Settings(maskinporten_client_id="mp-test", maskinporten_jwk='{"kty":"RSA","kid":"k1"}')

    class _StubToken:
        async def get_access_token(self, *_args: Any, **_kwargs: Any) -> str:
            return "valid-mp-token"

    monkeypatch.setattr(nav_sync, "get_token_provider", _StubToken)

    sess = register(client, "nav-postio@example.no")
    org_id = int(sess["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORGNR, name="PostIO AS")
    cid = int(company["id"])
    insert_system_user(client, cid, external_ref="ext-postio")
    emp_id = _setup_employee(
        client, cid, full_name="Kari PostIO", fnr=FNR_YOUNG, monthly_salary="55000.00"
    )
    draft_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/inntektsmelding",
        json={
            "employee_id": emp_id,
            "ytelse": "sykepenger",
            "first_absence_day": f"{THIS_YEAR}-04-01",
            "nav_forespoersel_id": SAMPLE_UUID,
            "contact_phone": "40000000",
        },
    )
    assert draft_resp.status_code == 201
    draft_id = int(draft_resp.json()["id"])

    async def _run_post_io_scenarios(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        membership = await db.scalar(
            select(CompanyMembership).where(CompanyMembership.company_id == cid)
        )
        assert membership is not None
        user_session = await db.scalar(
            select(UserSession).where(UserSession.user_id == membership.user_id)
        )
        assert user_session is not None
        caller = nav_sync.NavPostIoCaller(
            membership_id=membership.id,
            user_id=membership.user_id,
            session_id=user_session.id,
            agent_key_id=None,
            required_permission=Permission.LEDGER_WRITE,
        )

        # (a) Revoked human session during sync_nav_sykmeldinger -> 401 and 0 rows persisted.
        async def _revoke_session_during_syk(
            *_args: Any, **_kwargs: Any
        ) -> tuple[nav_syk.SykepengerSykmelding, ...]:
            await db.execute(
                update(UserSession)
                .where(UserSession.id == user_session.id)
                .values(revoked_at=utc_now())
            )
            await db.commit()
            return (
                nav_syk.SykepengerSykmelding(
                    sykmelding_id=SAMPLE_UUID,
                    loepenr=1,
                    orgnr=ORGNR,
                    fnr=FNR_YOUNG,
                    employee_name="Kari PostIO",
                    status="SENDT",
                    start_date=date(THIS_YEAR, 4, 1),
                    end_date=date(THIS_YEAR, 4, 5),
                    degree_percent=Decimal("100.00"),
                    periods=(),
                    egenmeldinger=(),
                    followup_note=None,
                    sent_at=None,
                ),
            )

        monkeypatch.setattr(nav_syk, "fetch_sykmeldinger", _revoke_session_during_syk)
        with pytest.raises(HTTPException) as exc_401:
            await nav_sync.sync_nav_sykmeldinger(db, co, settings=cfg, caller_access=caller)
        assert exc_401.value.status_code == 401
        assert (
            await db.scalar(
                select(func.count(NavSykmelding.id)).where(NavSykmelding.company_id == cid)
            )
            == 0
        )

        # Restore session and seed one NavSykmelding to test PDF post-I/O check.
        await db.execute(
            update(UserSession).where(UserSession.id == user_session.id).values(revoked_at=None)
        )
        syk_row = NavSykmelding(
            company_id=cid,
            employee_id=emp_id,
            nav_sykmelding_id=SAMPLE_UUID,
            underenhet_orgnr=ORGNR,
            status="SENDT",
            start_date=date(THIS_YEAR, 4, 1),
            end_date=date(THIS_YEAR, 4, 5),
            degree_percent=Decimal("100.00"),
        )
        db.add(syk_row)
        await db.commit()

        async def _revoke_session_during_pdf(*_args: Any, **_kwargs: Any) -> bytes:
            await db.execute(
                update(UserSession)
                .where(UserSession.id == user_session.id)
                .values(revoked_at=utc_now())
            )
            await db.commit()
            return b"%PDF-1.7\nsecret-fnr\n%%EOF"

        monkeypatch.setattr(nav_syk, "fetch_sykmelding_pdf", _revoke_session_during_pdf)
        with pytest.raises(HTTPException) as pdf_401:
            await nav_sync.fetch_nav_sykmelding_pdf(
                db, co, syk_row.id, settings=cfg, caller_access=caller
            )
        assert pdf_401.value.status_code == 401
        await db.execute(
            update(UserSession).where(UserSession.id == user_session.id).values(revoked_at=None)
        )
        await db.commit()

        # (b) Demoted membership during Maskinporten token fetch blocks submit BEFORE NAV POST.
        nav_post_calls = 0

        async def _demote_on_token(*_args: Any, **_kwargs: Any) -> tuple[str, str]:
            await db.execute(
                update(CompanyMembership)
                .where(CompanyMembership.id == membership.id)
                .values(role=OrganizationRole.VIEWER)
            )
            await db.commit()
            return "valid-mp-token", ORGNR

        async def _should_not_post(*_args: Any, **_kwargs: Any) -> Any:
            nonlocal nav_post_calls
            nav_post_calls += 1
            raise AssertionError("NAV submit must not run after membership demotion")

        monkeypatch.setattr(nav_sync, "_acquire_nav_token", _demote_on_token)
        monkeypatch.setattr(nav_syk, "submit_inntektsmelding", _should_not_post)
        with pytest.raises(PermissionDeniedError):
            await nav_sync.submit_inntektsmelding_to_nav(
                db, co, draft_id, settings=cfg, caller_access=caller
            )
        assert nav_post_calls == 0
        unchanged = await fravaer_service.get_inntektsmelding_draft(
            db, co, draft_id, populate_existing=True
        )
        assert unchanged.status == InntektsmeldingStatus.UTKAST.value
        assert unchanged.nav_status is None

        # Restore owner role and normal token seam.
        await db.execute(
            update(CompanyMembership)
            .where(CompanyMembership.id == membership.id)
            .values(role=OrganizationRole.OWNER)
        )
        await db.commit()

        async def _ok_token(*_args: Any, **_kwargs: Any) -> tuple[str, str]:
            return "valid-mp-token", ORGNR

        monkeypatch.setattr(nav_sync, "_acquire_nav_token", _ok_token)

        # (c) Revoked AgentKey during status poll -> AgentKeyStoppedError, no draft mutation.
        await db.execute(update(Company).where(Company.id == cid).values(agent_access_enabled=True))
        now = utc_now()
        key_row = AgentKey(
            company_id=cid,
            user_id=membership.user_id,
            name="Test key",
            scopes=AgentKeyScope.POST.value,
            connection_key_hash="a" * 64,
            connection_key_expires_at=now + timedelta(hours=24),
            expires_at=now + timedelta(days=30),
        )
        db.add(key_row)
        await db.execute(
            update(InntektsmeldingDraft)
            .where(InntektsmeldingDraft.id == draft_id)
            .values(
                status=InntektsmeldingStatus.SENDT_NAV.value,
                nav_innsending_id=SEND_UUID,
                nav_status="MOTTATT",
            )
        )
        await db.commit()
        key_caller = nav_sync.NavPostIoCaller(
            membership_id=membership.id,
            user_id=membership.user_id,
            session_id=None,
            agent_key_id=key_row.id,
            required_permission=Permission.LEDGER_WRITE,
        )

        async def _revoke_key_during_poll(
            *_args: Any, **_kwargs: Any
        ) -> nav_syk.SykepengerInntektsmeldingStatus:
            await db.execute(
                update(AgentKey).where(AgentKey.id == key_row.id).values(revoked_at=utc_now())
            )
            await db.commit()
            return nav_syk.SykepengerInntektsmeldingStatus(
                innsending_id=SEND_UUID, status="GODKJENT"
            )

        monkeypatch.setattr(nav_syk, "get_inntektsmelding", _revoke_key_during_poll)
        with pytest.raises(AgentKeyStoppedError):
            await nav_sync.refresh_nav_inntektsmelding_status(
                db, co, draft_id, settings=cfg, caller_access=key_caller
            )
        still_mottatt = await fravaer_service.get_inntektsmelding_draft(
            db, co, draft_id, populate_existing=True
        )
        assert still_mottatt.nav_status == "MOTTATT"

        # (d) Changed company.orgnr during sync_nav_forespoersler -> 409 & 0 rows inserted.
        async def _change_orgnr_during_fetch(
            *_args: Any, **_kwargs: Any
        ) -> tuple[nav_syk.SykepengerForespoersel, ...]:
            await db.execute(update(Company).where(Company.id == cid).values(orgnr="999888777"))
            await db.commit()
            return (
                nav_syk.SykepengerForespoersel(
                    nav_referanse_id=SAMPLE_UUID,
                    loepenr=1,
                    orgnr=ORGNR,
                    fnr=FNR_YOUNG,
                    status="AKTIV",
                    forespoersel_type="KOMPLETT",
                    first_absence_day=date(THIS_YEAR, 4, 1),
                    inntektsdato=date(THIS_YEAR, 4, 1),
                    periods=(),
                    egenmeldinger=(),
                    nav_inntektsmelding_id=None,
                    created_at=None,
                ),
            )

        monkeypatch.setattr(nav_syk, "fetch_forespoersler", _change_orgnr_during_fetch)
        with pytest.raises(NavInntektsmeldingStateError, match="organisasjonsnummer"):
            await nav_sync.sync_nav_forespoersler(
                db, co, api_families=["sykepenger"], settings=cfg, caller_access=caller
            )
        assert (
            await db.scalar(
                select(func.count(NavForespoersel.id)).where(NavForespoersel.company_id == cid)
            )
            == 0
        )

        # (e) Closed company during fetch_nav_ainntekt_for_draft -> 404 CompanyNotFoundError.
        await db.execute(update(Company).where(Company.id == cid).values(orgnr=ORGNR))
        await db.commit()

        async def _close_company_during_ainntekt(
            *_args: Any, **_kwargs: Any
        ) -> nav_errors.NavAinntektResponse:
            await db.execute(update(Company).where(Company.id == cid).values(closed_at=utc_now()))
            await db.commit()
            return nav_errors.NavAinntektResponse(
                inntekt_per_maaned={f"{THIS_YEAR}-01": Decimal("55000.00")},
                gjennomsnitt_av_maaneder=Decimal("55000.00"),
            )

        monkeypatch.setattr(nav_syk, "fetch_inntekt", _close_company_during_ainntekt)
        with pytest.raises(CompanyNotFoundError):
            await nav_sync.fetch_nav_ainntekt_for_draft(
                db, co, draft_id, settings=cfg, caller_access=caller
            )

    _run_with_session(client, _run_post_io_scenarios)


# --- 5. Domain edge cases: parental cancel nav_period_days, HR midlertidig termination ---


def test_fravaer_parental_cancel_clears_nav_days_and_hr_midlertidig_early_termination(
    client: TestClient,
) -> None:
    """Cancelling foreldrepermisjon zeroes nav_period_days; signed midlertidig can end early."""
    sess = register(client, "edge-pass2@example.no")
    org_id = int(sess["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr=ORGNR, name="Edge Audit AS")
    cid = int(company["id"])
    emp_id = _setup_employee(
        client, cid, full_name="Line Edge", fnr=TENOR_FNR_1, monthly_salary="50000.00"
    )

    # Parental leave create -> cancel resets nav_period_days to 0.
    parental = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/fravaer/registreringer",
        json={
            "employee_id": emp_id,
            "kind": "foreldrepermisjon",
            "start_date": f"{THIS_YEAR}-05-01",
            "end_date": f"{THIS_YEAR}-05-20",
        },
    )
    assert parental.status_code == 201
    assert parental.json()["nav_period_days"] == 20
    pid = int(parental.json()["id"])

    cancelled = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/fravaer/registreringer/{pid}",
        json={"status": "kansellert"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["nav_period_days"] == 0

    # Signed 12-month midlertidig contract with 6m probation can be terminated early.
    con = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/hr/kontrakter",
        json={
            "employee_id": emp_id,
            "contract_type": "midlertidig",
            "title": "Prosjektleder",
            "start_date": f"{THIS_YEAR}-01-01",
            "end_date": f"{THIS_YEAR}-12-31",
            "workplace": "Oslo",
            "weekly_hours": "37.50",
            "probation_months": 6,
            "status": "signert",
        },
    )
    assert con.status_code == 201, con.text
    con_id = int(con.json()["id"])

    terminated = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/hr/kontrakter/{con_id}",
        json={"status": "avsluttet", "end_date": f"{THIS_YEAR}-02-01"},
    )
    assert terminated.status_code == 200, terminated.text
    assert terminated.json()["status"] == "avsluttet"
    assert terminated.json()["end_date"] == f"{THIS_YEAR}-02-01"

    # Extreme today date on get_hr_overview raises InvalidHrDataError (not OverflowError).
    async def _check_hr_overview_date(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        with pytest.raises(InvalidHrDataError):
            await hr_service.get_hr_overview(db, co, today=date(9999, 12, 1))

    _run_with_session(client, _check_hr_overview_date)
