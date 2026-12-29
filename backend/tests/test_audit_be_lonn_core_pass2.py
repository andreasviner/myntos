"""Regression tests for be-lonn-core audit pass 2."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from datetime import date
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, UserSession
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.domain.lonn import aga, nav_refund
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.errors import (
    DuplicateEmployeeError,
    DuplicatePayCodeError,
    EmployeeBenefitNotFoundError,
    EmployeeDeductionNotFoundError,
    EmployeeNotFoundError,
    EmploymentNotFoundError,
    InvalidPayrollDataError,
    NavRefundNotFoundError,
    PayCodeNotFoundError,
    PayrollRunNotFoundError,
    PayslipNotFoundError,
)
from myntos.domain.lonn.models import Employee
from myntos.domain.lonn.service.employees import resolve_employee_id
from myntos.domain.lonn.skattetrekk import SkattekortType
from myntos.domain.reise.errors import TravelClaimNotFoundError
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import skattekort as ske_skattekort
from myntos.storage.base import ObjectNotFoundError
from tests.conftest import insert_system_user, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_lonn import TENOR_FNR_1, TENOR_FNR_2, _StubTokenProvider

INT32_OVERFLOW = 2_147_483_648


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
def _payroll_pii_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


def _seed_company_and_employee(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000020",
    fnr: str = TENOR_FNR_1,
    full_name: str = "Ola Nordmann",
) -> tuple[int, int]:
    session = register(client, email=email)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=orgnr, name="Pass2 Lønn AS")
    cid = int(company["id"])
    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": full_name, "fnr": fnr},
    )
    assert emp.status_code == 201, emp.text
    emp_id = int(emp.json()["id"])
    af = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={"start_date": f"{THIS_YEAR}-01-01", "monthly_salary": "50000.00"},
    )
    assert af.status_code == 201, af.text
    return cid, emp_id


def test_int32_pk_bounds_guards_across_domain_and_api(client: TestClient) -> None:
    """Out-of-range INT4 IDs return clean 404/422/empty instead of PostgreSQL DataError 500."""
    cid, emp_id = _seed_company_and_employee(client, email="int32-lonn@example.no")

    # Domain service guards (including pending handoff targets get_employee,
    # resolve_employee_id, and get_payroll_run).
    async def _verify_domain_guards(session: AsyncSession) -> None:
        company = await session.get(Company, cid)
        assert company is not None

        for bad_id in (0, -1, INT32_OVERFLOW, True):
            with pytest.raises(EmployeeNotFoundError):
                await lonn_service.get_employee(session, company, bad_id)
            with pytest.raises(EmployeeNotFoundError):
                await resolve_employee_id(session, company, bad_id)
            with pytest.raises(EmploymentNotFoundError):
                await lonn_service.get_employment(session, company, bad_id)
            with pytest.raises(EmployeeNotFoundError):
                await lonn_service.link_employee_user(
                    session, company=company, employee_id=bad_id, user_id=None
                )
            with pytest.raises(InvalidPayrollDataError):
                await lonn_service.link_employee_user(
                    session, company=company, employee_id=emp_id, user_id=bad_id
                )
            with pytest.raises(EmployeeNotFoundError):
                await lonn_service.set_manual_skattekort(
                    session,
                    company=company,
                    employee_id=bad_id,
                    skattekort_type="tabellkort",
                    year=THIS_YEAR,
                    tabellnummer="8000",
                )
            with pytest.raises(EmployeeBenefitNotFoundError):
                await lonn_service.get_employee_benefit(session, company, bad_id)
            with pytest.raises(EmployeeDeductionNotFoundError):
                await lonn_service.get_employee_deduction(session, company, bad_id)
            with pytest.raises(PayCodeNotFoundError):
                await lonn_service.get_pay_code(session, company, bad_id)
            with pytest.raises(PayrollRunNotFoundError):
                await lonn_service.get_payroll_run(session, company, bad_id)
            with pytest.raises(PayrollRunNotFoundError):
                await lonn_service.update_payroll_run_draft(
                    session, company=company, payroll_run_id=bad_id
                )
            with pytest.raises(PayrollRunNotFoundError):
                await lonn_service.delete_payroll_run_draft(
                    session, company=company, payroll_run_id=bad_id
                )
            with pytest.raises(PayrollRunNotFoundError):
                await lonn_service.post_payroll_run(
                    session,
                    storage=None,  # type: ignore[arg-type]
                    company=company,
                    payroll_run_id=bad_id,
                    user_id=None,
                )
            with pytest.raises(PayrollRunNotFoundError):
                await lonn_service.reverse_payroll_run(
                    session,
                    company=company,
                    payroll_run_id=bad_id,
                    reason="Korreksjon av feil kjøring",
                    user_id=None,
                )
            with pytest.raises(PayrollRunNotFoundError):
                await lonn_service.preview_payroll_run(
                    session,
                    company=company,
                    year=THIS_YEAR,
                    month=3,
                    draft_run_id=bad_id,
                )
            with pytest.raises(TravelClaimNotFoundError):
                await lonn_service.create_payroll_run_draft(
                    session,
                    company=company,
                    user_id=None,
                    year=THIS_YEAR,
                    month=3,
                    travel_claim_ids=[bad_id],
                )
            with pytest.raises(EmployeeNotFoundError):
                await lonn_service.preview_feriepenger_adjustment(
                    session, company=company, year=THIS_YEAR, employee_ids=[bad_id]
                )
            with pytest.raises(PayrollRunNotFoundError):
                await lonn_service.reverse_feriepenger_adjustment(
                    session,
                    company=company,
                    transaction_pk=bad_id,
                    reason="Korreksjon av feil justering",
                    user_id=None,
                )
            with pytest.raises(NavRefundNotFoundError):
                await nav_refund.get_nav_refund(session, company, bad_id)
            with pytest.raises(EmployeeNotFoundError):
                await nav_refund.create_nav_refund(
                    session,
                    company=company,
                    employee_id=bad_id,
                    kind="sykepenger",
                    period_from=date(THIS_YEAR, 3, 1),
                    period_to=date(THIS_YEAR, 3, 10),
                    refund_amount=Decimal("5000.00"),
                )
            with pytest.raises(NavRefundNotFoundError):
                await nav_refund.mark_nav_refund_paid(
                    session,
                    company=company,
                    claim_id=bad_id,
                    paid_date=date(THIS_YEAR, 3, 20),
                )
            with pytest.raises(NavRefundNotFoundError):
                await nav_refund.reverse_nav_refund(
                    session,
                    company=company,
                    claim_id=bad_id,
                    reason="Korreksjon av feil refusjon",
                )
            assert (
                await lonn_service.list_employee_benefits(session, company, employee_id=bad_id)
                == []
            )
            assert (
                await lonn_service.list_employee_deductions(session, company, employee_id=bad_id)
                == []
            )

        assert await lonn_service.list_payroll_runs(session, company, year=INT32_OVERFLOW) == []
        claims, summary = await nav_refund.list_nav_refunds(session, company, year=INT32_OVERFLOW)
        assert claims == []
        assert summary.outstanding_receivable == Decimal("0.00")

        # Out-of-range pay_code_id on variable line returns PayCodeNotFoundError (404).
        with pytest.raises(PayCodeNotFoundError):
            await lonn_service.preview_payroll_run(
                session,
                company=company,
                year=THIS_YEAR,
                month=3,
                variable_lines=[
                    lonn_service.VariableLineInput(
                        employee_id=emp_id,
                        kind="bonus",
                        description="Test",
                        amount=Decimal("1000.00"),
                        pay_code_id=INT32_OVERFLOW,
                    )
                ],
            )

    _run_with_session(client, _verify_domain_guards)

    # HTTP API surface checks with INT32_OVERFLOW return 404/422/[] cleanly.
    assert client.get(f"/api/v1/companies/{cid}/lonn/ansatte/{INT32_OVERFLOW}").status_code == 404
    assert client.get(f"/api/v1/companies/{cid}/lonn/kjoringer/{INT32_OVERFLOW}").status_code == 404
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/bruker",
            json={"user_id": INT32_OVERFLOW},
        ).status_code
        == 422
    )
    assert (
        client.get(
            f"/api/v1/companies/{cid}/lonn/naturalytelser?employee_id={INT32_OVERFLOW}"
        ).json()
        == []
    )
    assert (
        client.get(f"/api/v1/companies/{cid}/lonn/trekk?employee_id={INT32_OVERFLOW}").json() == []
    )


def test_nul_bytes_rejected_across_payroll_endpoints(client: TestClient) -> None:
    """PostgreSQL-illegal NUL bytes in text fields return 422 invalid_payroll_data."""
    cid, emp_id = _seed_company_and_employee(client, email="nul-lonn@example.no")

    cases = [
        (
            "PUT",
            f"/api/v1/companies/{cid}/lonn/innstillinger",
            {"otp_provider_name": "KLP\x00Pensjon"},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte",
            {"full_name": "Kari\x00Nordmann", "fnr": TENOR_FNR_2},
        ),
        (
            "PATCH",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}",
            {"city": "Oslo\x00"},
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
            {
                "start_date": f"{THIS_YEAR}-02-01",
                "monthly_salary": "40000",
                "end_reason": "oppsigelse\x00",
                "is_primary": False,
            },
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/lonn/naturalytelser",
            {
                "employee_id": emp_id,
                "benefit_kind": "ekom",
                "description": "Mobil\x00abonnement",
                "start_date": f"{THIS_YEAR}-01-01",
            },
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/lonn/trekk",
            {
                "employee_id": emp_id,
                "deduction_kind": "utleggstrekk",
                "creditor_name": "Kemner\x00en",
                "monthly_amount": "1000",
                "start_date": f"{THIS_YEAR}-01-01",
            },
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/lonn/lonnsarter",
            {
                "code": "BONUS1",
                "name": "Bonus\x00test",
                "category": "tillegg",
                "gl_account": "5000",
            },
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/lonn/kjoringer/forhandsvis",
            {
                "year": THIS_YEAR,
                "month": 3,
                "variable_lines": [
                    {
                        "employee_id": emp_id,
                        "kind": "bonus",
                        "description": "Ekstra\x00bonus",
                        "amount": "1000",
                    }
                ],
            },
        ),
        (
            "POST",
            f"/api/v1/companies/{cid}/lonn/nav-refusjon",
            {
                "employee_id": emp_id,
                "kind": "sykepenger",
                "period_from": f"{THIS_YEAR}-03-01",
                "period_to": f"{THIS_YEAR}-03-10",
                "refund_amount": "5000",
                "note": "NAV\x00notat",
            },
        ),
    ]
    for method, url, body in cases:
        resp = write(client, method, url, json=body)
        assert resp.status_code == 422, f"{method} {url}: {resp.status_code} {resp.text}"
        assert resp.json()["code"] == "invalid_payroll_data"

    # Reversal reasons with NUL bytes return 422 on payroll runs and NAV refunds.
    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 1, "payday": f"{THIS_YEAR}-01-23"},
    )
    assert draft.status_code == 201, draft.text
    run_id = int(draft.json()["id"])
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor").status_code
        == 200
    )
    r_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/reverser",
        json={"reason": "Feil\x00kjøring registrert"},
    )
    assert r_rev.status_code == 422, r_rev.text
    assert r_rev.json()["code"] == "invalid_payroll_data"

    r_fp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/feriepenger-justering",
        json={"year": THIS_YEAR, "target_rate": "0.1020", "note": "Justering\x00notat"},
    )
    assert r_fp.status_code == 422, r_fp.text
    assert r_fp.json()["code"] == "invalid_payroll_data"


def test_skattekort_fetch_reverifies_company_session_and_role_after_io(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Post-I/O skattekort fetch refuses if company closed, session revoked, or role demoted."""
    cid, emp_id = _seed_company_and_employee(client, email="skattekort-postio@example.no")
    insert_system_user(client, cid, resources=(systemregister.SKATTEKORT_RESOURCE,))
    monkeypatch.setattr(lonn_service, "is_skattekort_available", lambda _s=None: True)
    monkeypatch.setattr(lonn_service, "get_token_provider", _StubTokenProvider)
    factory = _session_factory(client)

    # 1. Upstream extreme-exponent Decimal("0e+1000000") and NUL bytes in tabell/identifikator
    #    must be sanitized safely rather than raising InvalidOperation or PG DataError.
    async def _extreme_upstream(
        *_args: object, **_kwargs: object
    ) -> list[ske_skattekort.FetchedTaxCard]:
        return [
            ske_skattekort.FetchedTaxCard(
                fnr=TENOR_FNR_1,
                skattekort_type=SkattekortType.TABELLKORT,
                tabellnummer="8000\x00",
                prosent=Decimal("0e+1000000"),
                frikort_belop=Decimal("0e+1000000"),
                identifikator="ID\x00123",
                year=THIS_YEAR,
                deliverable=True,
            )
        ]

    monkeypatch.setattr(ske_skattekort, "fetch_skattekort_for_employees", _extreme_upstream)
    r_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/skattekort/hent",
        json={"year": THIS_YEAR},
    )
    assert r_ok.status_code == 200, r_ok.text
    emp_data = r_ok.json()["employees"][0]
    assert emp_data["skattekort_tabell"] == "8000"
    assert emp_data["skattekort_prosent"] is None
    assert emp_data["skattekort_frikort_belop"] is None

    # 2. Company orgnr changes while HTTP I/O is in flight -> 502, no DB update.
    async def _mutate_orgnr(
        *_args: object, **_kwargs: object
    ) -> list[ske_skattekort.FetchedTaxCard]:
        async with factory() as other:
            await other.execute(update(Company).where(Company.id == cid).values(orgnr="910000099"))
            await other.commit()
        return [
            ske_skattekort.FetchedTaxCard(
                fnr=TENOR_FNR_1,
                skattekort_type=SkattekortType.PROSENTKORT,
                prosent=Decimal("42.00"),
                year=THIS_YEAR,
                deliverable=True,
            )
        ]

    monkeypatch.setattr(ske_skattekort, "fetch_skattekort_for_employees", _mutate_orgnr)
    r_org = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/skattekort/hent",
        json={"year": THIS_YEAR},
    )
    assert r_org.status_code == 502, r_org.text

    # Restore orgnr; verify employee card stayed at 8000 (not 42%).
    async def _restore_orgnr(session: AsyncSession) -> str:
        await session.execute(update(Company).where(Company.id == cid).values(orgnr="910000020"))
        emp = await session.get(Employee, emp_id)
        assert emp is not None
        return emp.skattekort_type

    assert _run_with_session(client, _restore_orgnr) == "tabellkort"

    # 3. Caller demoted to viewer mid-I/O -> 403, no DB update.
    async def _demote_mid_io(
        *_args: object, **_kwargs: object
    ) -> list[ske_skattekort.FetchedTaxCard]:
        async with factory() as other:
            await other.execute(
                update(CompanyMembership)
                .where(CompanyMembership.company_id == cid)
                .values(role=OrganizationRole.VIEWER)
            )
            await other.commit()
        return [
            ske_skattekort.FetchedTaxCard(
                fnr=TENOR_FNR_1,
                skattekort_type=SkattekortType.PROSENTKORT,
                prosent=Decimal("39.00"),
                year=THIS_YEAR,
                deliverable=True,
            )
        ]

    monkeypatch.setattr(ske_skattekort, "fetch_skattekort_for_employees", _demote_mid_io)
    r_demoted = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/skattekort/hent",
        json={"year": THIS_YEAR},
    )
    assert r_demoted.status_code == 403, r_demoted.text

    # Restore OWNER role for next check.
    async def _restore_owner(session: AsyncSession) -> str:
        await session.execute(
            update(CompanyMembership)
            .where(CompanyMembership.company_id == cid)
            .values(role=OrganizationRole.OWNER)
        )
        emp = await session.get(Employee, emp_id)
        assert emp is not None
        return emp.skattekort_type

    assert _run_with_session(client, _restore_owner) == "tabellkort"

    # 4. Company closed mid-I/O -> 404, no DB update.
    async def _close_mid_io(
        *_args: object, **_kwargs: object
    ) -> list[ske_skattekort.FetchedTaxCard]:
        async with factory() as other:
            await other.execute(
                update(Company).where(Company.id == cid).values(closed_at=utc_now())
            )
            await other.commit()
        return [
            ske_skattekort.FetchedTaxCard(
                fnr=TENOR_FNR_1,
                skattekort_type=SkattekortType.PROSENTKORT,
                prosent=Decimal("38.00"),
                year=THIS_YEAR,
                deliverable=True,
            )
        ]

    monkeypatch.setattr(ske_skattekort, "fetch_skattekort_for_employees", _close_mid_io)
    r_closed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/skattekort/hent",
        json={"year": THIS_YEAR},
    )
    assert r_closed.status_code == 404, r_closed.text

    # Reopen company and test session revocation mid-I/O -> 401.
    async def _reopen_company(session: AsyncSession) -> str:
        await session.execute(update(Company).where(Company.id == cid).values(closed_at=None))
        emp = await session.get(Employee, emp_id)
        assert emp is not None
        return emp.skattekort_type

    assert _run_with_session(client, _reopen_company) == "tabellkort"

    async def _revoke_session_mid_io(
        *_args: object, **_kwargs: object
    ) -> list[ske_skattekort.FetchedTaxCard]:
        async with factory() as other:
            await other.execute(update(UserSession).values(revoked_at=utc_now()))
            await other.commit()
        return [
            ske_skattekort.FetchedTaxCard(
                fnr=TENOR_FNR_1,
                skattekort_type=SkattekortType.PROSENTKORT,
                prosent=Decimal("37.00"),
                year=THIS_YEAR,
                deliverable=True,
            )
        ]

    monkeypatch.setattr(ske_skattekort, "fetch_skattekort_for_employees", _revoke_session_mid_io)
    r_revoked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/skattekort/hent",
        json={"year": THIS_YEAR},
    )
    assert r_revoked.status_code == 401, r_revoked.text


def test_payslip_fallback_refuses_if_company_closed_during_storage_io(
    client: TestClient,
) -> None:
    """If archived blob is missing and company closed during storage I/O, raise 404."""
    cid, _emp_id = _seed_company_and_employee(client, email="payslip-closed@example.no")
    r_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 2, "payday": f"{THIS_YEAR}-02-25"},
    )
    assert r_draft.status_code == 201, r_draft.text
    run_id = int(r_draft.json()["id"])
    r_post = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert r_post.status_code == 200, r_post.text
    line_id = int(r_post.json()["lines"][0]["id"])
    factory = _session_factory(client)

    class _ClosingMissingBlobStorage:
        async def load(self, _key: str) -> bytes:
            async with factory() as other:
                await other.execute(
                    update(Company).where(Company.id == cid).values(closed_at=utc_now())
                )
                await other.commit()
            raise ObjectNotFoundError("gone")

    async def _attempt_fetch(session: AsyncSession) -> None:
        company = await session.get(Company, cid)
        assert company is not None
        with pytest.raises(CompanyNotFoundError):
            await lonn_service.get_payslip_pdf(
                session,
                _ClosingMissingBlobStorage(),  # type: ignore[arg-type]
                company=company,
                payroll_run_id=run_id,
                payroll_line_id=line_id,
            )

    _run_with_session(client, _attempt_fetch)

    # Out-of-int32 line_id returns PayslipNotFoundError cleanly.
    async def _reopen_and_check_bad_line(session: AsyncSession) -> None:
        await session.execute(update(Company).where(Company.id == cid).values(closed_at=None))
        company = await session.get(Company, cid)
        assert company is not None
        with pytest.raises(PayslipNotFoundError):
            await lonn_service.get_payslip_pdf(
                session,
                _ClosingMissingBlobStorage(),  # type: ignore[arg-type]
                company=company,
                payroll_run_id=run_id,
                payroll_line_id=INT32_OVERFLOW,
            )

    _run_with_session(client, _reopen_and_check_bad_line)


def test_aga_date_and_bool_guards_and_savepoint_safe_duplicates(client: TestClient) -> None:
    """AGA date/bool guards reject extreme values, and duplicate inserts keep session usable."""
    with pytest.raises(InvalidPayrollDataError):
        aga.forskuddstrekk_due_date(date(9999, 12, 31))
    with pytest.raises(InvalidPayrollDataError):
        aga.bimonthly_aga_due_date(True, 1)
    with pytest.raises(InvalidPayrollDataError):
        aga.bimonthly_aga_due_date(2026, True)

    cid, _emp_id = _seed_company_and_employee(client, email="savepoint-lonn@example.no")

    async def _check_savepoints(session: AsyncSession) -> int:
        company = await session.get(Company, cid)
        assert company is not None
        with pytest.raises(DuplicateEmployeeError):
            await lonn_service.create_employee(
                session, company=company, full_name="Duplikat", fnr=TENOR_FNR_1
            )
        await lonn_service.create_pay_code(
            session,
            company=company,
            code="SP1",
            name="Savepoint test",
            category="tillegg",
            gl_account="5000",
        )
        with pytest.raises(DuplicatePayCodeError):
            await lonn_service.create_pay_code(
                session,
                company=company,
                code="SP1",
                name="Savepoint dup",
                category="tillegg",
                gl_account="5000",
            )
        # Session remains clean and queryable after caught IntegrityError.
        return len(list(await session.scalars(select(Employee).where(Employee.company_id == cid))))

    assert _run_with_session(client, _check_savepoints) == 1
