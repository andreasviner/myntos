"""Regression tests for tax, MVA, filings, and 2026/2027 statutory rate fixes.

Covers:
1. (#2) Changing MVA term length mid-year when terms are filed is refused (409),
   and switching for a new unfiled year preserves prior years' filed term lengths.
2. (#3a) 2027 H1 default interest rate (FOR-2026-12-17-2976: 12.50 % p.a.).
3. (#3b) 2026 farm valuation rules (FOR-2026-12-09-2755) across all categories & uttak.
4. (#44) Foreign travel per-diem rates for 2027 flagged provisional=True.
5. (#12) Crash/exception after Altinn/Skatteetaten acceptance never rolls back
   submitted status across MVA, RF-1086, Skattemelding, and Årsregnskap.
6. (#28) RF-1086 blocks unfinished income years (unless wound up) and blocks
   unchanged re-filing while allowing genuine corrections (endringsmelding).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.api.v1 import aksjonaer as aksjonaer_api
from myntos.api.v1 import mva as mva_api
from myntos.domain.arsoppgjor import takseringsregler
from myntos.domain.faktura.reminders import rates as reminder_rates
from myntos.domain.ledger.models import Company
from myntos.domain.mva import service as mva_service
from myntos.domain.reise import rates as reise_rates
from myntos.integrations.skatteetaten import aksjonaer as ske_aksjonaer
from tests.conftest import insert_mva_filing, register, write
from tests.test_aarsregnskap_api import (
    _approve_systembruker as _approve_brreg_sysuser,
)
from tests.test_aarsregnskap_api import (
    _create_closed_as,
    _enable_brreg_env,
    _stub_brreg_altinn,
)
from tests.test_aksjonaer_api import (
    _approve_systembruker as _approve_rf1086_sysuser,
)
from tests.test_aksjonaer_api import (
    _as_company,
    _configure_altinn_and_ske,
    _seed_register,
)
from tests.test_kontoplan import in_app
from tests.test_mva_api import LAST_YEAR, Skatteetaten, book, books, check, send
from tests.test_mva_api import skatteetaten as mva_skatteetaten  # noqa: F401
from tests.test_skattemelding_api import (
    Skatteetaten as SkattemeldingSkatteetaten,
)
from tests.test_skattemelding_api import (
    books as skatt_books,
)
from tests.test_skattemelding_api import (
    check as skatt_check,
)
from tests.test_skattemelding_api import (
    send as skatt_send,
)
from tests.test_skattemelding_api import (
    skatteetaten as skatt_skatteetaten,  # noqa: F401
)

CURRENT_YEAR = date.today().year
PRIOR_YEAR = CURRENT_YEAR - 1


def _vat_company(client: TestClient, *, email: str = "mva-fix@example.no") -> dict[str, Any]:
    session = register(client, email)
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": "910000004",
            "name": "Termin Test AS",
            "first_financial_year": PRIOR_YEAR,
            "organisation_form": "AS",
            "vat_registered": True,
        },
    )
    assert resp.status_code == 201, resp.text
    company: dict[str, Any] = resp.json()
    return company


# --- #2: VAT term length change preserves filed terms --------------------------------


def test_vat_term_change_refused_mid_year_when_filed_and_preserves_overview_and_frister(
    client: TestClient,
) -> None:
    company = _vat_company(client)
    cid = company["id"]
    book(
        client,
        cid,
        "salg_hoy_sats",
        "18750.00",
        on=date(CURRENT_YEAR, 1, 15),
    )
    insert_mva_filing(
        client,
        cid,
        year=CURRENT_YEAR,
        index=1,
        status="sendt",
        fastsatt="3750.00",
        altinn_instance_id="51000000/11111111-1111-1111-1111-111111111111",
    )

    patch_resp = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/mva/innstillinger",
        json={"period_type": "aar"},
    )
    assert patch_resp.status_code == 409, patch_resp.text
    assert patch_resp.json()["code"] == "filed_lines_would_move"

    overview = client.get(f"/api/v1/companies/{cid}/mva", params={"aar": CURRENT_YEAR})
    assert overview.status_code == 200, overview.text
    periods = overview.json()["periods"]
    assert len(periods) == 6
    assert periods[0]["termin"] == 1
    assert periods[0]["status"] == "sendt"
    assert periods[0]["filed_fastsatt"] == "3750.00"

    frister = client.get(f"/api/v1/companies/{cid}/frister")
    assert frister.status_code == 200, frister.text
    mva_frister = [f for f in frister.json()["frister"] if f["kind"] == "mva_melding"]
    assert not any(f"Hele {CURRENT_YEAR}" in f["label"] for f in mva_frister)
    term1 = [f for f in mva_frister if f["year"] == CURRENT_YEAR and f["termin"] == 1]
    if term1:
        assert term1[0]["done"] is True


def test_vat_term_change_allowed_in_new_unfiled_year_preserves_prior_filed_terms(
    client: TestClient,
    mva_skatteetaten: Skatteetaten,  # noqa: F811
) -> None:
    company = _vat_company(client, email="mva-nextyear@example.no")
    cid = company["id"]
    book(client, cid, "salg_hoy_sats", "12500.00", on=date(PRIOR_YEAR, 2, 10))
    checked = check(client, cid, year=PRIOR_YEAR, termin=1)
    assert checked.status_code == 200, checked.text
    sent = send(client, cid, checked.json())
    assert sent.status_code == 200, sent.text

    # No filings in CURRENT_YEAR -> switching period_type for CURRENT_YEAR is allowed.
    switched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/mva/innstillinger",
        json={"period_type": "aar"},
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["period_type"] == "aar"

    # PRIOR_YEAR still shows all 6 bimonthly terms with term 1 filed (never hidden!).
    prior_overview = client.get(f"/api/v1/companies/{cid}/mva", params={"aar": PRIOR_YEAR})
    assert prior_overview.status_code == 200, prior_overview.text
    prior_periods = prior_overview.json()["periods"]
    assert len(prior_periods) == 6
    assert prior_periods[0]["status"] == "mottatt"
    assert prior_periods[0]["filed_fastsatt"] == "2500.00"

    # Opening term 2 of PRIOR_YEAR still works on the preserved bimonthly schedule.
    term2 = client.get(
        f"/api/v1/companies/{cid}/mva/termin",
        params={"aar": PRIOR_YEAR, "termin": 2},
    )
    assert term2.status_code == 200, term2.text
    assert term2.json()["name"] == "mars-april"

    # Re-checking PRIOR_YEAR term 1 is refused (cannot double-report!).
    dup_check = check(client, cid, year=PRIOR_YEAR, termin=1)
    assert dup_check.status_code == 409, dup_check.text
    assert dup_check.json()["code"] == "nothing_new_to_file"

    # CURRENT_YEAR uses the new annual schedule.
    current_overview = client.get(f"/api/v1/companies/{cid}/mva", params={"aar": CURRENT_YEAR})
    assert current_overview.status_code == 200, current_overview.text
    current_periods = current_overview.json()["periods"]
    assert len(current_periods) == 1
    assert current_periods[0]["name"] == "aarlig"


# --- #3a: 2027 H1 statutory default interest rate (FOR-2026-12-17-2976) ----------------


def test_late_payment_interest_2027_h1_for_2026_12_17_2976() -> None:
    assert reminder_rates.statutory_interest_rate_on(date(2027, 1, 1)) == (
        Decimal("0.125000"),
        False,
    )
    assert reminder_rates.statutory_interest_rate_on(date(2027, 6, 30)) == (
        Decimal("0.125000"),
        False,
    )
    # H2 2027 is not published yet: falls back to 2027 H1 rate and flags fallback=True.
    assert reminder_rates.statutory_interest_rate_on(date(2027, 7, 1)) == (
        Decimal("0.125000"),
        True,
    )

    # Cross-year calculation: 10 days in Dec 2026 (12.25 %) + 10 days in Jan 2027 (12.50 %).
    # Exact = (10000 * 0.1225 * 10 + 10000 * 0.1250 * 10) / 365 = 24750 / 365 = 67.8082... -> 67.81
    amount, days, rate, fallback = reminder_rates.calculate_default_interest(
        Decimal("10000.00"),
        interest_from=date(2026, 12, 22),
        through=date(2027, 1, 10),
    )
    assert days == 20
    assert rate == Decimal("0.125000")
    assert fallback is False
    assert amount == Decimal("67.81")


# --- #3b: 2026 farm valuation rules (FOR-2026-12-09-2755) ----------------------------


def test_farm_valuation_rules_2026_for_2026_12_09_2755() -> None:
    rates_2025 = takseringsregler.for_year(2025)
    rates_2026 = takseringsregler.for_year(2026)
    assert rates_2025 is not None
    assert rates_2026 is not None
    assert takseringsregler.for_year(2027) is None
    assert rates_2026.source == "FOR-2026-12-09-2755 (takseringsreglene for inntektsåret 2026)"
    assert rates_2026.url == "https://lovdata.no/dokument/SF/forskrift/2026-12-09-2755"

    # Same category & product structure as 2025.
    assert [c.code for c in rates_2026.categories] == [c.code for c in rates_2025.categories]
    assert [p.code for p in rates_2026.products] == [p.code for p in rates_2025.products]

    expected_categories: dict[str, Decimal | None] = {
        "storfe_kyr_ib": None,
        "storfe_kyr_tilfort": Decimal("9600"),
        "storfe_kviger_over_12": Decimal("6700"),
        "storfe_kviger_under_12": Decimal("2900"),
        "storfe_okser_over_12": Decimal("6700"),
        "storfe_okser_under_12": Decimal("2900"),
        "gris_avl_ib": None,
        "gris_avl_tilfort": Decimal("3200"),
        "gris_slakteferdig": Decimal("2300"),
        "gris_slakt_4": Decimal("1800"),
        "gris_slakt_3": Decimal("1400"),
        "gris_smagris_2": Decimal("900"),
        "gris_smagris_under_2": Decimal("460"),
        "sau_ib": None,
        "sau_tilfort": Decimal("850"),
        "sau_under_12": Decimal("510"),
        "geit_ib": None,
        "geit_tilfort": Decimal("500"),
        "geit_under_9": Decimal("150"),
        "fjorfe_verpehoner": Decimal("4"),
        "fjorfe_kyllinger": Decimal("4"),
        "fjorfe_oppforing": None,
        "hest_fjording_1": Decimal("2200"),
        "hest_fjording_2": Decimal("5200"),
        "hest_fjording_3": Decimal("8200"),
        "hest_fjording_eldre": Decimal("10300"),
        "hest_dolahest_1": Decimal("2900"),
        "hest_dolahest_2": Decimal("7300"),
        "hest_dolahest_3": Decimal("11400"),
        "hest_dolahest_eldre": Decimal("14400"),
        "bifolk": Decimal("480"),
        "foringsdyr": None,
        "korn": Decimal("1.75"),
        "oljefro": Decimal("4.30"),
        "matpoteter": Decimal("2.15"),
        "fabrikkpoteter": Decimal("1.65"),
        "halm_ammoniakk": Decimal("1.30"),
        "grassurfor": Decimal("0.50"),
        "hoy": Decimal("1.55"),
        "andre_formidler": Decimal("1.65"),
        "innkjopt_kraftfor": None,
        "innkjopt_gjodsel": None,
        "innkjopt_savarer": None,
        "innkjopt_drivstoff": None,
        "innkjopt_annet": None,
    }
    actual_categories = {c.code: c.value for c in rates_2026.categories}
    assert actual_categories == expected_categories

    expected_products: dict[str, Decimal | None] = {
        "melk": Decimal("420"),
        "poteter": Decimal("120"),
        "ved": Decimal("750"),
        "flis": Decimal("270"),
        "hest_trav": Decimal("22600"),
        "hest_hobby": Decimal("15500"),
        "hest_ponni": Decimal("10100"),
        "kjott": None,
        "egg": None,
        "gront": None,
    }
    actual_products = {p.code: p.value for p in rates_2026.products}
    assert actual_products == expected_products
    ved = rates_2026.product("ved")
    assert ved is not None and "2 400 kr per favn" in ved.note


# --- #44: Foreign travel in 2027 flagged provisional ---------------------------------


def test_foreign_travel_2027_marked_provisional(client: TestClient) -> None:
    # Domestic 2027 rates are confirmed; foreign 2027 rates fall back to 2026 and are provisional.
    table_2026 = reise_rates.rates_for_year(2026)
    table_2027 = reise_rates.rates_for_year(2027)
    assert table_2026.provisional is False
    assert table_2026.foreign_provisional is False
    assert table_2027.provisional is False
    assert table_2027.foreign_provisional is True
    assert reise_rates.foreign_rates_provisional(2026) is False
    assert reise_rates.foreign_rates_provisional(2027) is True

    foreign_table_2026, entries_2026 = reise_rates.list_foreign_diett_rates(2026)
    foreign_table_2027, entries_2027 = reise_rates.list_foreign_diett_rates(2027)
    assert foreign_table_2026.provisional is False
    assert foreign_table_2027.provisional is True
    assert len(entries_2027) == len(entries_2026)

    company = _vat_company(client, email="reise-2027@example.no")
    cid = company["id"]
    domestic_2027 = client.get(f"/api/v1/companies/{cid}/reise/satser", params={"aar": 2027})
    assert domestic_2027.status_code == 200
    assert domestic_2027.json()["provisional"] is False

    utland_2026 = client.get(
        f"/api/v1/companies/{cid}/reise/utenlandsdietter", params={"aar": 2026}
    )
    assert utland_2026.status_code == 200
    assert utland_2026.json()["provisional"] is False

    utland_2027 = client.get(
        f"/api/v1/companies/{cid}/reise/utenlandsdietter", params={"aar": 2027}
    )
    assert utland_2027.status_code == 200
    assert utland_2027.json()["provisional"] is True


# --- #12: Crash after Altinn/Skatteetaten acceptance preserves submitted state -------


def test_mva_crash_after_altinn_submit_preserves_sendt_and_blocks_resubmit(
    client: TestClient,
    mva_skatteetaten: Skatteetaten,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = books(client)
    book(client, company["id"], "salg_hoy_sats", "12500.00")
    filing = check(client, company["id"]).json()

    async def crashing_settlement(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("simulated crash after Altinn accepted MVA submission")

    monkeypatch.setattr(mva_service, "post_settlement", crashing_settlement)

    crashed = send(client, company["id"], filing)
    assert crashed.status_code == 500

    # Even though the request crashed with 500 and get_session() rolled back,
    # status=sendt & altinn_instance_id were already durably committed!
    stored = client.get(f"/api/v1/companies/{company['id']}/mva/innsendinger/{filing['id']}")
    assert stored.status_code == 200, stored.text
    body = stored.json()
    assert body["status"] == "sendt"
    assert body["altinn_instance_id"] is not None
    assert body["submitted_at"] is not None
    assert mva_skatteetaten.process_calls == 2

    # Retrying submit or re-checking identical books is refused (no duplicate filing!).
    retry_send = send(client, company["id"], filing)
    assert retry_send.status_code == 409
    assert retry_send.json()["code"] == "filing_not_submittable"
    assert mva_skatteetaten.process_calls == 2

    retry_check = check(client, company["id"])
    assert retry_check.status_code == 409
    assert retry_check.json()["code"] == "nothing_new_to_file"


def test_skattemelding_crash_after_altinn_submit_preserves_sendt_and_blocks_resubmit(
    client: TestClient,
    database_url: str,
    skatt_skatteetaten: SkattemeldingSkatteetaten,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = skatt_books(client, database_url)
    checked = skatt_check(client, company["id"])
    assert checked.status_code == 200, checked.text
    filing = checked.json()

    # Simulate an unexpected exception right after Altinn accepts the submission
    # (when fetching/storing feedback).
    from myntos.api.v1.skattemelding import submission as skatt_submission

    async def crashing_store(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("simulated feedback storage crash")

    monkeypatch.setattr(skatt_submission, "_store_answer", crashing_store)
    res = skatt_send(client, company["id"], filing)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "sendt"
    assert body["altinn_instance_id"] is not None
    assert body["submitted_at"] is not None

    # Retrying submission is strictly refused (409).
    again = skatt_send(client, company["id"], filing)
    assert again.status_code == 409
    assert again.json()["code"] == "skattemelding_not_submittable"


def test_aarsregnskap_crash_during_archive_preserves_laast_and_signert(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _create_closed_as(client, year=2025)
    cid = company["id"]
    _enable_brreg_env(monkeypatch)
    _approve_brreg_sysuser(client, cid, monkeypatch)
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={
            "aar": 2025,
            "approval_date": "2026-05-15",
            "confirming_representative": "Kari Nordmann",
        },
    )
    trace = _stub_brreg_altinn(monkeypatch)

    async def crashing_archive(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("simulated R2 storage outage")

    monkeypatch.setattr(aarsregnskap_service, "archive_document", crashing_archive)

    prep = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/klargjor",
        json={
            "aar": 2025,
            "aarsresultat": 156000,
            "sum_eiendeler": 230000,
            "bekreftet": True,
            "laas": True,
        },
    )
    assert prep.status_code == 200, prep.text
    filing = prep.json()
    assert filing["status"] == "laast"
    assert filing["altinn_instance_id"] is not None

    signed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{filing['id']}/signer",
        json={"bekreftet": True},
    )
    assert signed.status_code == 200, signed.text
    sbody = signed.json()
    assert sbody["status"] == "signert"
    assert sbody["signed_at"] is not None
    assert sbody["altinn_instance_id"] == filing["altinn_instance_id"]
    assert len([a for a, _ in trace["actions"] if a == "sign"]) == 1

    # Retrying /signer is refused with 409 (no duplicate signature/submission!).
    resign = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{filing['id']}/signer",
        json={"bekreftet": True},
    )
    assert resign.status_code == 409
    assert resign.json()["code"] == "aarsregnskap_not_submittable"
    assert len([a for a, _ in trace["actions"] if a == "sign"]) == 1


def test_aksjonaer_crash_after_confirm_preserves_bekreftet_and_blocks_resubmit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_altinn_and_ske(monkeypatch)
    company = _as_company(client)
    cid = company["id"]
    sc_id, _, _ = _seed_register(client, cid, year=PRIOR_YEAR)
    _approve_rf1086_sysuser(client, cid, monkeypatch)

    hoved_uuid = str(uuid.uuid4())
    confirm_calls = 0

    def ske_handler(request: httpx.Request) -> httpx.Response:
        nonlocal confirm_calls
        if request.url.path.endswith(f"/{PRIOR_YEAR}/1086H"):
            return httpx.Response(200, json={"hovedskjemaId": hoved_uuid})
        if request.url.path.endswith(f"/{PRIOR_YEAR}/{hoved_uuid}/1086U"):
            return httpx.Response(200, content=b"")
        if request.url.path.endswith(f"/{PRIOR_YEAR}/{hoved_uuid}/bekreft"):
            confirm_calls += 1
            return httpx.Response(
                200,
                json={
                    "oppgavegiversLeveranseReferanse": "SKE-CRASH-REF",
                    "dialogId": str(uuid.uuid4()),
                    "forsendelseId": str(uuid.uuid4()),
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        ske_aksjonaer,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(ske_handler)),
    )

    from myntos.aksjonaer import service as aksjonaer_service

    async def crashing_store(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("simulated archive failure after bekreft")

    monkeypatch.setattr(aksjonaer_service, "store_filing_document", crashing_store)

    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": PRIOR_YEAR, "share_class_id": sc_id, "bekreftet": True},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "bekreftet"
    assert body["hovedskjema_id"] == hoved_uuid
    assert body["leveranse_referanse"] == "SKE-CRASH-REF"
    assert confirm_calls == 1

    # Re-sending identical RF-1086 is now refused (409).
    dup = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": PRIOR_YEAR, "share_class_id": sc_id, "bekreftet": True},
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == "aksjonaer_not_ready"
    assert confirm_calls == 1


# --- #28: RF-1086 unfinished year & unchanged re-filing guards -----------------------


def test_aksjonaer_refuses_unfinished_year_unless_wound_up(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_altinn_and_ske(monkeypatch)
    company = _as_company(client)
    cid = company["id"]
    sc_id, _, _ = _seed_register(client, cid, year=CURRENT_YEAR)
    _approve_rf1086_sysuser(client, cid, monkeypatch)

    calls: list[str] = []

    def ske_handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        hoved_uuid = "11111111-1111-1111-1111-111111111111"
        if request.url.path.endswith("/1086H"):
            return httpx.Response(200, json={"hovedskjemaId": hoved_uuid})
        if request.url.path.endswith("/1086U"):
            return httpx.Response(200, content=b"")
        if request.url.path.endswith("/bekreft"):
            return httpx.Response(
                200,
                json={
                    "oppgavegiversLeveranseReferanse": "SKE-WOUND-UP",
                    "dialogId": str(uuid.uuid4()),
                    "forsendelseId": str(uuid.uuid4()),
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        ske_aksjonaer,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(ske_handler)),
    )

    # Current unfinished year must be refused with 409 and zero outbound calls.
    curr = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": CURRENT_YEAR, "share_class_id": sc_id, "bekreftet": True},
    )
    assert curr.status_code == 409, curr.text
    assert curr.json()["code"] == "aksjonaer_not_ready"
    assert calls == []

    # Future year must also be refused.
    fut = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": CURRENT_YEAR + 1, "share_class_id": sc_id, "bekreftet": True},
    )
    assert fut.status_code == 409
    assert fut.json()["code"] == "aksjonaer_not_ready"
    assert calls == []

    # Wound-up (avviklet) company whose final day in CURRENT_YEAR is in the past IS allowed.
    monkeypatch.setattr(aksjonaer_api, "_today", lambda: date(CURRENT_YEAR, 6, 15))

    async def set_wound_up(session: AsyncSession) -> None:
        await session.execute(
            update(Company).where(Company.id == cid).values(wound_up_on=date(CURRENT_YEAR, 3, 31))
        )

    in_app(client, set_wound_up)

    allowed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": CURRENT_YEAR, "share_class_id": sc_id, "bekreftet": True},
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["status"] == "bekreftet"
    assert len(calls) == 4


def test_aksjonaer_refuses_unchanged_refiling_and_allows_correction(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_altinn_and_ske(monkeypatch)
    company = _as_company(client)
    cid = company["id"]
    sc_id, h1_id, h2_id = _seed_register(client, cid, year=PRIOR_YEAR)
    _approve_rf1086_sysuser(client, cid, monkeypatch)

    submissions = 0

    def ske_handler(request: httpx.Request) -> httpx.Response:
        nonlocal submissions
        hoved_uuid = "22222222-2222-2222-2222-222222222222"
        if request.url.path.endswith(f"/{PRIOR_YEAR}/1086H"):
            return httpx.Response(200, json={"hovedskjemaId": hoved_uuid})
        if request.url.path.endswith(f"/{PRIOR_YEAR}/{hoved_uuid}/1086U"):
            return httpx.Response(200, content=b"")
        if request.url.path.endswith(f"/{PRIOR_YEAR}/{hoved_uuid}/bekreft"):
            submissions += 1
            return httpx.Response(
                200,
                json={
                    "oppgavegiversLeveranseReferanse": f"SKE-REF-{submissions}",
                    "dialogId": str(uuid.uuid4()),
                    "forsendelseId": str(uuid.uuid4()),
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        ske_aksjonaer,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(ske_handler)),
    )

    first = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": PRIOR_YEAR, "share_class_id": sc_id, "bekreftet": True},
    )
    assert first.status_code == 200, first.text
    assert submissions == 1

    # Re-sending identical data is refused without touching Skatteetaten.
    unchanged = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": PRIOR_YEAR, "share_class_id": sc_id, "bekreftet": True},
    )
    assert unchanged.status_code == 409, unchanged.text
    assert unchanged.json()["code"] == "aksjonaer_not_ready"
    assert submissions == 1

    # After recording a genuine change (utbytte), sending a correction (endringsmelding) succeeds.
    div = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/hendelser",
        json={
            "share_class_id": sc_id,
            "event_type": "utbytte",
            "subtype": "ordinart",
            "event_date": f"{PRIOR_YEAR}-06-15",
            "total_amount": "10000.00",
            "lines": [
                {"shareholder_id": h1_id, "shares": 600, "amount": "6000.00"},
                {"shareholder_id": h2_id, "shares": 400, "amount": "4000.00"},
            ],
        },
    )
    assert div.status_code == 201, div.text

    correction = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": PRIOR_YEAR, "share_class_id": sc_id, "bekreftet": True},
    )
    assert correction.status_code == 200, correction.text
    assert correction.json()["leveranse_referanse"] == "SKE-REF-2"
    assert submissions == 2

    # Submitting again unchanged after the correction is refused again.
    still_unchanged = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": PRIOR_YEAR, "share_class_id": sc_id, "bekreftet": True},
    )
    assert still_unchanged.status_code == 409
    assert submissions == 2


# Ensure mva_api module stays cleanly imported for monkeypatch/surface checks.
assert hasattr(mva_api, "update_settings")
assert LAST_YEAR == PRIOR_YEAR
