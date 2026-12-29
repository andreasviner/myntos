"""Regression tests for be-lonn-core audit pass 1."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterator
from datetime import date
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import get_settings
from myntos.domain.fravaer.models import AbsenceKind, AbsenceRecord, AbsenceStatus
from myntos.domain.ledger.models import Company
from myntos.domain.lonn import aga, benefits, feriepenger, nav_refund, payslip_pdf, pii, skattetrekk
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.domain.lonn.models import Employee
from myntos.domain.lonn.skattetrekk import SkattekortType, TaxCardInput
from myntos.domain.reise.models import ClaimStatus, TravelClaim
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten import skattekort as ske_skattekort
from myntos.storage.base import ObjectNotFoundError
from tests.conftest import insert_system_user, register, write
from tests.test_cashflow_api import THIS_YEAR, create_company
from tests.test_lonn import TENOR_FNR_1, TENOR_FNR_2, _StubTokenProvider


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
    orgnr: str = "910000012",
    fnr: str = TENOR_FNR_1,
    full_name: str = "Ola Nordmann",
) -> tuple[int, int]:
    session = register(client, email=email)
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, orgnr=orgnr, name="Audit Lønn AS")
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


def test_sub_cent_positive_decimals_and_extreme_exponents_return_422_not_500(
    client: TestClient,
) -> None:
    """Sub-cent positive inputs (0.001) and extreme-exponent zeros return 422 instead of 500."""
    cid, emp_id = _seed_company_and_employee(client, email="subcent-lonn@example.no")

    # 1. Employee standing extra_tax_min_percent = 0.001 (quantizes to 0.00 -> DB CHECK > 0).
    r_emp = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}",
        json={"extra_tax_min_percent": "0.001"},
    )
    assert r_emp.status_code == 422, r_emp.text
    assert r_emp.json()["code"] == "invalid_payroll_data"

    # 2. Employment hours_per_week = 0.001 (quantizes to 0.00 -> DB CHECK > 0).
    r_af = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
        json={
            "start_date": f"{THIS_YEAR}-02-01",
            "monthly_salary": "40000",
            "hours_per_week": "0.001",
            "is_primary": False,
        },
    )
    assert r_af.status_code == 422, r_af.text
    assert r_af.json()["code"] == "invalid_payroll_data"

    # 3. Benefit car_list_price = 0.001 (quantizes to 0.00 -> DB CHECK > 0).
    r_ben = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/naturalytelser",
        json={
            "employee_id": emp_id,
            "benefit_kind": "firmabil",
            "description": "Firmabil",
            "car_list_price": "0.001",
            "car_fuel_type": "elbil",
            "start_date": f"{THIS_YEAR}-01-01",
        },
    )
    assert r_ben.status_code == 422, r_ben.text
    assert r_ben.json()["code"] == "invalid_payroll_data"

    # 4. Deductions: monthly_amount, percent_of_gross, total_debt_amount = 0.001 -> 422.
    for payload in (
        {
            "employee_id": emp_id,
            "deduction_kind": "utleggstrekk",
            "creditor_name": "Namsfogden",
            "monthly_amount": "0.001",
            "start_date": f"{THIS_YEAR}-01-01",
        },
        {
            "employee_id": emp_id,
            "deduction_kind": "utleggstrekk",
            "creditor_name": "Namsfogden",
            "percent_of_gross": "0.001",
            "start_date": f"{THIS_YEAR}-01-01",
        },
        {
            "employee_id": emp_id,
            "deduction_kind": "utleggstrekk",
            "creditor_name": "Namsfogden",
            "monthly_amount": "1000",
            "total_debt_amount": "0.001",
            "start_date": f"{THIS_YEAR}-01-01",
        },
    ):
        r_ded = write(client, "POST", f"/api/v1/companies/{cid}/lonn/trekk", json=payload)
        assert r_ded.status_code == 422, r_ded.text
        assert r_ded.json()["code"] == "invalid_payroll_data"

    # 5. Extreme-exponent zero/tiny scientific notation in JSON API returns 422.
    for bad_val in ("0e+1000000000", "1e-100", "1e+30", "NaN", "Infinity"):
        r_exp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/lonn/ansatte/{emp_id}/arbeidsforhold",
            json={
                "start_date": f"{THIS_YEAR}-02-01",
                "monthly_salary": bad_val,
                "is_primary": False,
            },
        )
        assert r_exp.status_code == 422, f"{bad_val}: {r_exp.text}"
        assert r_exp.json()["code"] == "invalid_payroll_data"


def test_pure_payroll_engines_reject_non_finite_and_huge_exponent_decimals() -> None:
    """Pure AGA, feriepenger, skattetrekk, and benefits reject NaN/Inf/1e30/0e+100 cleanly."""
    bad_values = (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity"), Decimal("1e30"))

    for bad in bad_values:
        with pytest.raises(InvalidPayrollDataError):
            aga.compute_aga(bad, zone="1", year=2026)
        with pytest.raises(InvalidPayrollDataError):
            aga.compute_aga(Decimal("10000.00"), zone="1a", year=2026, ytd_zone_1a_basis=bad)
        with pytest.raises(InvalidPayrollDataError):
            feriepenger.validate_feriepenger_rate(bad)
        with pytest.raises(InvalidPayrollDataError):
            feriepenger.compute_feriepenger_accrual(bad, rate=Decimal("0.1200"), year=2026)
        with pytest.raises(InvalidPayrollDataError):
            skattetrekk.round_whole_kr(bad)
        with pytest.raises(InvalidPayrollDataError):
            skattetrekk.compute_tabelltrekk(bad, tabellnummer="8000", year=2026)
        with pytest.raises(InvalidPayrollDataError):
            skattetrekk.compute_withholding(
                regular_gross=bad,
                card=TaxCardInput(skattekort_type=SkattekortType.TABELLKORT, tabellnummer="8000"),
                year=2026,
            )
        with pytest.raises(InvalidPayrollDataError):
            skattetrekk.apply_voluntary_extra_withholding(
                base_tax=Decimal("1000.00"),
                taxable_base=Decimal("5000.00"),
                target_total_tax=bad,
            )
        with pytest.raises(InvalidPayrollDataError):
            benefits.compute_ekom_monthly_value(bad, year=2026)
        with pytest.raises(InvalidPayrollDataError):
            benefits.compute_firmabil_annual_value(bad, year=2026)
        with pytest.raises(InvalidPayrollDataError):
            benefits.compute_deduction_amount(
                gross_salary=Decimal("50000.00"),
                monthly_amount=bad,
                percent_of_gross=None,
                total_debt_amount=None,
                deducted_so_far=Decimal("0.00"),
            )

    with pytest.raises(InvalidPayrollDataError):
        aga.bimonthly_aga_due_date(9999, 11)
    with pytest.raises(InvalidPayrollDataError):
        skattetrekk.parse_tabellnummer("٨٠٠٠")


def test_pii_birth_date_rejects_non_ascii_digits_and_reencrypt_detects_hmac_drift() -> None:
    """birth_date_from_fnr rejects non-ASCII Unicode digits and needs_fnr_reencrypt checks HMAC."""
    assert pii.birth_date_from_fnr("١٥٠٥٨٥١٢٣٤٥") is None
    assert pii.birth_date_from_fnr(TENOR_FNR_1) is not None

    blob = pii.seal_fnr(TENOR_FNR_1)
    good_hmac = pii.fnr_hmac(1, TENOR_FNR_1)
    assert pii.needs_fnr_reencrypt(blob, company_id=1, stored_hmac=good_hmac) is False
    assert pii.needs_fnr_reencrypt(blob, company_id=1, stored_hmac="0" * 64) is True


def test_payslip_pdf_sanitizes_control_chars_and_truncates_continuation_overflow() -> None:
    """Control chars, PDF parens/backslashes, and 255-char names produce valid, bounded PDFs."""
    long_name = "Ola (Test\\Admin)\n\r\t\x00 " + ("Nordmann " * 28)
    long_emp_no = "EMP-" + ("9" * 28)
    var_lines = tuple(
        payslip_pdf.PayslipVariableLine(
            kind="timelonn",
            description=f"Linje {i} (med\\tegn)\n\x00 " + ("ekstra tekst " * 8),
            hours=Decimal("999999.99"),
            rate=Decimal("9999.99"),
            amount=Decimal("1000.00"),
        )
        for i in range(45)
    )
    pdf_bytes = payslip_pdf.render_payslip_pdf(
        payslip_pdf.PayslipData(
            company_name="Bedrift (Norge\\AS)\r\n\x00 " + ("X" * 120),
            company_orgnr="910000012",
            company_address="Storgata 1\n\x00, 0155 Oslo " + ("Y" * 120),
            employee_name=long_name,
            employee_number=long_emp_no,
            employee_bank_account="12345678903",
            fte_percent=Decimal("100.00"),
            period="2026-03",
            payday=date(2026, 3, 25),
            voucher_number="2026-0001\n\x00",
            is_june_settlement=False,
            halv_skatt=False,
            skattekort_type="tabellkort",
            skattekort_tabell="8000",
            skattekort_prosent=Decimal("34.00"),
            base_salary=Decimal("50000.00"),
            bonus=Decimal("0.00"),
            other_taxable=Decimal("0.00"),
            vacation_deduction=Decimal("0.00"),
            holiday_pay_payout=Decimal("0.00"),
            gross_salary=Decimal("95000.00"),
            forskuddstrekk=Decimal("30000.00"),
            net_pay=Decimal("65000.00"),
            feriepenger_basis=Decimal("95000.00"),
            feriepenger_rate=Decimal("0.1200"),
            feriepenger_accrued=Decimal("11400.00"),
            otp_amount=Decimal("1900.00"),
            ytd_gross=Decimal("285000.00"),
            ytd_forskuddstrekk=Decimal("90000.00"),
            ytd_feriepenger_basis=Decimal("285000.00"),
            ytd_feriepenger_accrued=Decimal("34200.00"),
            variable_lines=var_lines,
        )
    )
    assert pdf_bytes.startswith(b"%PDF-1.4")
    assert b"%%EOF" in pdf_bytes
    # Multi-page output triggered, and continuation header was truncated (never full 255-char name).
    assert b"Side 2 av" in pdf_bytes
    assert b"\x00" not in pdf_bytes
    assert long_name.encode("latin-1", errors="ignore") not in pdf_bytes
    # No unescaped raw parens inside emitted PDF literal strings.
    assert b"\\(Test\\\\Admin\\)" in pdf_bytes
    # No coordinate emitted outside A4 horizontal bounds [0, 595].
    for match in re.finditer(rb"1 0 0 1 ([-\d.]+) ([-\d.]+) Tm", pdf_bytes):
        x_coord = float(match.group(1))
        assert 0.0 <= x_coord <= 595.0, f"Out-of-bounds x coordinate: {x_coord}"


def test_post_payroll_run_rejects_travel_claim_split_drift_and_unapproved_status(
    client: TestClient,
) -> None:
    """Editing a linked TravelClaim's taxable/tax-free split or status blocks posting with 409."""
    cid, emp_id = _seed_company_and_employee(client, email="travel-drift@example.no")

    # Create & approve an AS travel claim with 1 000 kr tax-free and 0 kr taxable.
    r_claim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/reise",
        json={
            "claim_type": "utlegg",
            "employee_id": emp_id,
            "claimant_name": "Ola Nordmann",
            "title": "Togbillett Oslo-Bergen",
            "date_from": f"{THIS_YEAR}-03-02",
            "date_to": f"{THIS_YEAR}-03-02",
            "items": [
                {
                    "item_kind": "utlegg",
                    "description": "Vy billett",
                    "occurred_on": f"{THIS_YEAR}-03-02",
                    "gross_amount": "1000.00",
                    "account_number": "7140",
                    "tax_code": "0",
                }
            ],
        },
    )
    assert r_claim.status_code == 201, r_claim.text
    claim_id = int(r_claim.json()["id"])
    r_app = write(client, "POST", f"/api/v1/companies/{cid}/reise/{claim_id}/godkjenn")
    assert r_app.status_code == 200, r_app.text

    # Create a payroll draft linking the travel claim.
    r_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={
            "year": THIS_YEAR,
            "month": 3,
            "payday": f"{THIS_YEAR}-03-25",
            "travel_claim_ids": [claim_id],
        },
    )
    assert r_draft.status_code == 201, r_draft.text
    run_id = int(r_draft.json()["id"])

    # Mutate the claim's tax_free/taxable split while keeping total_amount == 1000.00 unchanged.
    async def _mutate_split(session: AsyncSession) -> None:
        await session.execute(
            update(TravelClaim)
            .where(TravelClaim.id == claim_id)
            .values(tax_free_amount=Decimal("500.00"), taxable_amount=Decimal("500.00"))
        )

    _run_with_session(client, _mutate_split)
    r_post_split = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert r_post_split.status_code == 409, r_post_split.text
    assert r_post_split.json()["code"] == "payroll_run_conflict"

    # Restore split, but revert claim status to utkast -> posting must also refuse with 409.
    async def _revert_status(session: AsyncSession) -> None:
        await session.execute(
            update(TravelClaim)
            .where(TravelClaim.id == claim_id)
            .values(
                tax_free_amount=Decimal("1000.00"),
                taxable_amount=Decimal("0.00"),
                status=ClaimStatus.UTKAST.value,
            )
        )

    _run_with_session(client, _revert_status)
    r_post_status = write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor")
    assert r_post_status.status_code == 409, r_post_status.text
    assert r_post_status.json()["code"] == "payroll_run_conflict"


def test_reverse_payroll_run_does_not_reactivate_manually_stopped_deduction(
    client: TestClient,
) -> None:
    """Reversing a run leaves manually stopped garnishments inactive, while reopening paid ones."""
    cid, emp_id = _seed_company_and_employee(client, email="ded-reverse@example.no")

    # Debt ceiling 10 000 kr, monthly deduction 2 000 kr -> still open after 1 run (2 000 < 10 000).
    r_ded = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/trekk",
        json={
            "employee_id": emp_id,
            "deduction_kind": "utleggstrekk",
            "creditor_name": "Kemneren",
            "monthly_amount": "2000.00",
            "total_debt_amount": "10000.00",
            "start_date": f"{THIS_YEAR}-01-01",
        },
    )
    assert r_ded.status_code == 201, r_ded.text
    ded_id = int(r_ded.json()["id"])

    r_draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer",
        json={"year": THIS_YEAR, "month": 1, "payday": f"{THIS_YEAR}-01-23"},
    )
    assert r_draft.status_code == 201, r_draft.text
    run_id = int(r_draft.json()["id"])
    assert (
        write(client, "POST", f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/bokfor").status_code
        == 200
    )

    # Employer manually deactivates the garnishment before the debt reached 10 000 kr.
    r_stop = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/lonn/trekk/{ded_id}",
        json={"active": False},
    )
    assert r_stop.status_code == 200, r_stop.text
    assert r_stop.json()["active"] is False

    # Reversing the payroll run restores deducted_so_far to 0.00 but keeps active=False!
    r_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/kjoringer/{run_id}/reverser",
        json={"reason": "Korreksjon av feilaktig lønnskjøring"},
    )
    assert r_rev.status_code == 200, r_rev.text

    deds = client.get(f"/api/v1/companies/{cid}/lonn/trekk").json()
    match = next(d for d in deds if d["id"] == ded_id)
    assert Decimal(match["deducted_so_far"]) == Decimal("0.00")
    assert match["active"] is False


def test_payslip_fallback_regenerates_cleanly_when_archived_blob_is_missing(
    client: TestClient,
) -> None:
    """get_payslip_pdf reloads cleanly and regenerates PDF if R2 returns ObjectNotFoundError."""
    cid, _emp_id = _seed_company_and_employee(client, email="payslip-regen@example.no")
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

    class _MissingBlobStorage:
        async def load(self, _key: str) -> bytes:
            raise ObjectNotFoundError("gone")

    async def _fetch_fallback(session: AsyncSession) -> tuple[bytes, str]:
        company = await session.get(Company, cid)
        assert company is not None
        return await lonn_service.get_payslip_pdf(
            session,
            _MissingBlobStorage(),  # type: ignore[arg-type]
            company=company,
            payroll_run_id=run_id,
            payroll_line_id=line_id,
        )

    pdf_bytes, filename = _run_with_session(client, _fetch_fallback)
    assert pdf_bytes.startswith(b"%PDF-1.4")
    assert filename.startswith(f"lonnsslipp-{THIS_YEAR}-02-")


def test_skattekort_fetch_reloads_unmatched_and_handles_out_of_bounds_upstream_values(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Post-I/O skattekort fetch reloads unmatched employees and guards extreme upstream fields."""
    cid, emp1_id = _seed_company_and_employee(
        client, email="skattekort-partial@example.no", fnr=TENOR_FNR_1, full_name="Ola Nordmann"
    )
    r_emp2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/ansatte",
        json={"full_name": "Kari Nordmann", "fnr": TENOR_FNR_2},
    )
    assert r_emp2.status_code == 201, r_emp2.text
    emp2_id = int(r_emp2.json()["id"])
    insert_system_user(client, cid, resources=(systemregister.SKATTEKORT_RESOURCE,))

    monkeypatch.setattr(lonn_service, "is_skattekort_available", lambda _s=None: True)
    monkeypatch.setattr(lonn_service, "get_token_provider", _StubTokenProvider)
    factory = _session_factory(client)

    async def _fake_fetch(*_args: object, **_kwargs: object) -> list[ske_skattekort.FetchedTaxCard]:
        # Simulate emp2 being renamed concurrently during the external HTTP wait.
        async with factory() as other_session:
            await other_session.execute(
                update(Employee).where(Employee.id == emp2_id).values(full_name="Kari Oppdatert")
            )
            await other_session.commit()
        return [
            ske_skattekort.FetchedTaxCard(
                fnr=TENOR_FNR_1,
                skattekort_type=SkattekortType.FRIKORT,
                frikort_belop=Decimal("1e30"),  # Out-of-bounds upstream value must not 500!
                year=99999,  # Invalid upstream year falls back to requested year!
                deliverable=True,
            ),
            ske_skattekort.FetchedTaxCard(
                fnr=TENOR_FNR_2,
                skattekort_type=SkattekortType.MANGLER,
                resultat="ugyldigFoedselsEllerDnummer",
                deliverable=False,
            ),
        ]

    monkeypatch.setattr(ske_skattekort, "fetch_skattekort_for_employees", _fake_fetch)

    r_fetch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/skattekort/hent",
        json={"year": THIS_YEAR},
    )
    assert r_fetch.status_code == 200, r_fetch.text
    data = r_fetch.json()
    assert data["updated_count"] == 1
    by_id = {e["id"]: e for e in data["employees"]}
    assert by_id[emp1_id]["skattekort_year"] == THIS_YEAR
    assert by_id[emp1_id]["skattekort_frikort_belop"] is None
    # Unmatched emp2 was reloaded post-I/O and reflects live DB state.
    assert by_id[emp2_id]["full_name"] == "Kari Oppdatert"


def test_nav_refund_guards_non_finite_decimals_and_unlinks_absence_on_reversal(
    client: TestClient,
) -> None:
    """NAV refund validates finite/bounded decimals and unlinks AbsenceRecord cleanly on reverse."""
    cid, emp_id = _seed_company_and_employee(client, email="nav-audit@example.no")

    async def _check_bad_nav_decimals(session: AsyncSession) -> None:
        company = await session.get(Company, cid)
        assert company is not None
        for kwargs in (
            {"aga_rate": Decimal("1e30")},
            {"aga_rate": Decimal("NaN")},
            {"feriepenger_refund_amount": Decimal("NaN")},
            {"aga_refund_amount": Decimal("1e30")},
        ):
            with pytest.raises(InvalidPayrollDataError):
                await nav_refund.create_nav_refund(
                    session,
                    company=company,
                    employee_id=emp_id,
                    kind="sykepenger",
                    period_from=date(THIS_YEAR, 3, 1),
                    period_to=date(THIS_YEAR, 3, 10),
                    refund_amount=Decimal("10000.00"),
                    **kwargs,  # type: ignore[arg-type]
                )

    _run_with_session(client, _check_bad_nav_decimals)

    # Book a valid NAV refund claim, link an approved AbsenceRecord to it, then reverse.
    r_claim = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/nav-refusjon",
        json={
            "employee_id": emp_id,
            "kind": "sykepenger",
            "period_from": f"{THIS_YEAR}-03-17",
            "period_to": f"{THIS_YEAR}-03-31",
            "refund_amount": "15000.00",
        },
    )
    assert r_claim.status_code == 201, r_claim.text
    claim_id = int(r_claim.json()["id"])

    async def _link_absence(session: AsyncSession) -> int:
        rec = AbsenceRecord(
            company_id=cid,
            employee_id=emp_id,
            kind=AbsenceKind.SYKEMELDING.value,
            start_date=date(THIS_YEAR, 3, 1),
            end_date=date(THIS_YEAR, 3, 31),
            workdays=Decimal("22.00"),
            degree_percent=Decimal("100.00"),
            employer_period_days=16,
            nav_period_days=15,
            status=AbsenceStatus.GODKJENT.value,
            nav_refund_claim_id=claim_id,
        )
        session.add(rec)
        await session.flush()
        return rec.id

    absence_id = _run_with_session(client, _link_absence)

    r_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/lonn/nav-refusjon/{claim_id}/reverser",
        json={"reason": "Feil periode registrert i NAV-krav"},
    )
    assert r_rev.status_code == 200, r_rev.text
    assert r_rev.json()["status"] == "reversert"

    async def _get_absence_claim_id(session: AsyncSession) -> int | None:
        rec = await session.get(AbsenceRecord, absence_id)
        assert rec is not None
        return rec.nav_refund_claim_id

    assert _run_with_session(client, _get_absence_claim_id) is None
