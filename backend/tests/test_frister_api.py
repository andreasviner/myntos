"""The deadline list over HTTP: which deadlines a company has, and which Myntos knows are met.

The day is fixed at 6 November 2026 (``frister_api._today``), so every date
below can be read off a calendar. What these hold on to:

- the right deadlines for the form: an AS's five a year, an ENK owner's four
  forskuddsskatt terms in the year itself, and nothing but MVA for a form the
  list does not know yet;
- «missed» only when Myntos knows: an MVA term inside the books with nothing
  filed, an årsregnskap Brønnøysund had not received when asked after the
  deadline. A term from before the books, or a skattemelding Myntos did not
  send, is not known and is not shown as late.
"""

from __future__ import annotations

import contextlib
from datetime import UTC, date, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from myntos.api.v1 import frister as frister_api
from myntos.db.session import get_session
from myntos.domain.frister import calendar_feed
from myntos.domain.frister import rules as frister_rules
from myntos.domain.frister import service as frister_service
from myntos.domain.ledger.models import Company, CompanyRegisterSnapshot
from myntos.domain.mva.models import MvaFiling
from myntos.integrations.skatteetaten.frister import SkatteetatenFrist
from tests.conftest import (
    PASSWORD,
    agent_header,
    insert_aarsregnskap_filing,
    insert_aksjonaer_filing,
    insert_mva_filing,
    insert_skattemelding_filing,
    join_company,
    register,
    write,
)

TODAY = date(2026, 11, 6)
ORGNR = "910000004"


@pytest.fixture(autouse=True)
def fixed_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(frister_api, "_today", lambda: TODAY)


def books(
    client: TestClient,
    *,
    form: str | None = "AS",
    vat_registered: bool = True,
    first_year: int = 2026,
) -> dict[str, Any]:
    session = register(client)
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": ORGNR,
            "name": "Fjordferje AS",
            "first_financial_year": first_year,
            "vat_registered": vat_registered,
            "organisation_form": form,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _in_app_session(client: TestClient, work: Any) -> None:
    """Run ``work(session)`` in the app's own session and loop, and commit.

    The reasoning of ``insert_mva_filing`` in conftest: the engine's
    connections belong to the app's loop.
    """
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def run() -> None:
        sessions = override()
        session = await sessions.__anext__()
        await work(session)
        await session.flush()
        with contextlib.suppress(StopAsyncIteration):
            await sessions.__anext__()

    portal = client.portal
    assert portal is not None
    portal.call(run)


def set_company(client: TestClient, company_id: int, **values: Any) -> None:
    async def work(session: Any) -> None:
        await session.execute(update(Company).where(Company.id == company_id).values(**values))

    _in_app_session(client, work)


def register_answer(
    client: TestClient, company_id: int, *, fetched_at: datetime, **unit: Any
) -> None:
    async def work(session: Any) -> None:
        session.add(
            CompanyRegisterSnapshot(
                company_id=company_id, orgnr=ORGNR, fetched_at=fetched_at, unit=unit, roles=[]
            )
        )

    _in_app_session(client, work)


def frister(client: TestClient, company_id: int) -> dict[str, Any]:
    response = client.get(f"/api/v1/companies/{company_id}/frister")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def by_label(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["label"]: row for row in body["frister"]}


def book_entry(
    client: TestClient,
    company_id: int,
    occurred_on: str,
    *,
    type_code: str = "salg_hoy_sats",
    gross_amount: str = "1250.00",
    tax_code: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "type_code": type_code,
        "occurred_on": occurred_on,
        "gross_amount": gross_amount,
        "description": f"Bilag {occurred_on}",
        "payment_method": "bank",
    }
    if tax_code is not None:
        payload["tax_code"] = tax_code
    response = write(client, "POST", f"/api/v1/companies/{company_id}/cashflow", json=payload)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def test_an_aksjeselskap_sees_its_year_soonest_first(client: TestClient) -> None:
    company = books(client)
    # The September-October term is over and filed; its deadline is ahead.
    insert_mva_filing(client, company["id"], year=2026, index=5, status="mottatt")
    body = frister(client, company["id"])

    assert body["today"] == "2026-11-06"
    assert body["until"] == "2027-11-06"
    assert body["covers_yearly"] is True
    deadlines = [row["deadline"] for row in body["frister"]]
    assert deadlines == sorted(deadlines)

    rows = by_label(body)
    filed = rows["Mva-melding for 5. termin 2026 (september-oktober)"]
    assert filed["deadline"] == "2026-12-10"
    assert (filed["done"], filed["done_by"], filed["is_overdue"]) == (True, "myntos", False)
    assert filed["termin"] == 5 and filed["year"] == 2026

    # The yearly duties for 2026, all in 2027, and none of 2025's: those dates
    # have passed and Myntos cannot know whether they were met.
    # 2027-01-31 is a Sunday (moves to Monday 2027-02-01 under skatteforvaltningsloven § 5-5),
    # while Årsregnskapet stays fixed on Saturday 2027-07-31 (late fee starts 1 August).
    yearly = {
        row["kind"]: row["deadline"]
        for row in body["frister"]
        if row["kind"] != "mva_melding" and row["year"] == 2026
    }
    assert yearly == {
        "aksjonaerregisteroppgave": "2027-02-01",
        "forskuddsskatt": "2027-04-15",
        "skattemelding": "2027-05-31",
        "arsregnskap": "2027-07-31",
    }
    assert rows["Forskuddsskatt for 2026, 1. termin"]["deadline"] == "2027-02-15"
    assert rows["Forskuddsskatt for 2026, 1. termin"]["opprinnelig_frist"] is None
    assert rows["Forskuddsskatt for 2026, 1. termin"]["flyttet_grunn"] is None
    yearly_rows = [row for row in body["frister"] if row["kind"] != "mva_melding"]
    assert not [row for row in yearly_rows if row["year"] < 2026]

    skattemelding = rows["Skattemeldingen for 2026"]
    assert skattemelding["files_from_myntos"] is True
    assert skattemelding["done"] is None
    arsregnskap = rows["Årsregnskapet for 2026"]
    assert arsregnskap["recipient"] == "bronnoysund"
    assert arsregnskap["opprinnelig_frist"] is None
    assert arsregnskap["flyttet_grunn"] is None
    assert "1. august" in (arsregnskap["note"] or "")
    aksjonaer = rows["Aksjonærregisteroppgaven for 2026"]
    assert aksjonaer["files_from_myntos"] is True
    assert aksjonaer["done"] is None
    assert aksjonaer["opprinnelig_frist"] == "2027-01-31"
    assert aksjonaer["flyttet_grunn"] == "søndag"


def test_a_term_in_the_books_with_nothing_filed_is_overdue(client: TestClient) -> None:
    company = books(client)
    insert_mva_filing(client, company["id"], year=2026, index=1, status="annet_program")
    book_entry(client, company["id"], "2026-03-20")
    book_entry(client, company["id"], "2026-07-20")
    # Checked is not filed: even at 0 kr, a validated return waits to be sent.
    insert_mva_filing(client, company["id"], year=2026, index=3, status="validert")
    rows = by_label(frister(client, company["id"]))

    # Filed from another program, by the person's word: met, so off the list.
    assert "Mva-melding for 1. termin 2026 (januar-februar)" not in rows
    second = rows["Mva-melding for 2. termin 2026 (mars-april)"]
    assert (second["done"], second["is_overdue"]) == (False, True)
    assert rows["Mva-melding for 3. termin 2026 (mai-juni)"]["is_overdue"] is True
    # 10 October 2026 was a Saturday.
    mva4_2026 = rows["Mva-melding for 4. termin 2026 (juli-august)"]
    assert mva4_2026["deadline"] == "2026-10-12"
    assert mva4_2026["opprinnelig_frist"] == "2026-10-10"
    assert mva4_2026["flyttet_grunn"] == "lørdag"
    # The next year's terms, up to the window's end; the fifth is due after it.
    mva4_2027 = rows["Mva-melding for 4. termin 2027 (juli-august)"]
    assert mva4_2027["deadline"] == "2027-10-11"
    assert mva4_2027["opprinnelig_frist"] == "2027-10-10"
    assert mva4_2027["flyttet_grunn"] == "søndag"
    assert "Mva-melding for 5. termin 2027 (september-oktober)" not in rows


def test_empty_zero_kr_overdue_mva_terms_are_omitted_while_upcoming_and_active_stay(
    client: TestClient,
) -> None:
    """Past unfiled 0 kr terms with no reportable VAT lines must not flood «Frister»."""
    company = books(client)
    cid = company["id"]
    # 1. termin: completely empty (0 kr) -> omitted when overdue.
    # 2. termin: posted VAT sale reversed in the same term -> nets to 0 kr / 0 lines -> omitted.
    sale = book_entry(client, cid, "2026-03-10")
    rev = write(client, "POST", f"/api/v1/companies/{cid}/cashflow/{sale['id']}/reversal")
    assert rev.status_code in (200, 201), rev.text
    # 3. termin: real taxable sale -> overdue.
    book_entry(client, cid, "2026-05-15")
    # 4. termin: VAT-exempt export sale (code 52: 0 kr payable, reportable basis line) -> overdue.
    book_entry(client, cid, "2026-07-15", type_code="salg_eksport", tax_code="52")

    body = frister(client, cid)
    rows = by_label(body)
    assert "Mva-melding for 1. termin 2026 (januar-februar)" not in rows
    assert "Mva-melding for 2. termin 2026 (mars-april)" not in rows
    assert rows["Mva-melding for 3. termin 2026 (mai-juni)"]["is_overdue"] is True
    assert rows["Mva-melding for 4. termin 2026 (juli-august)"]["is_overdue"] is True
    # Upcoming 0 kr terms stay on the list so the company sees future deadlines.
    assert rows["Mva-melding for 5. termin 2026 (september-oktober)"]["is_overdue"] is False
    assert rows["Mva-melding for 5. termin 2026 (september-oktober)"]["done"] is False
    assert rows["Mva-melding for 6. termin 2026 (november-desember)"]["is_overdue"] is False

    # Unmarked empty 0 kr past-deadline terms inside the books are still surfaced
    # calmly in ``unmarked_zero_mva_terms`` so required 0 kr returns are not forgotten.
    zero_terms = body["unmarked_zero_mva_terms"]
    assert [(item["year"], item["termin"]) for item in zero_terms] == [(2026, 1), (2026, 2)]
    assert zero_terms[0]["label"] == "1. termin 2026 (januar-februar)"
    assert zero_terms[0]["deadline"] == "2026-04-10"
    assert zero_terms[0]["naering"] is None

    # Marking T1 as filed elsewhere removes it from ``unmarked_zero_mva_terms``,
    # while T2 remains until marked or superseded by a later delivered term.
    mark = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/termin/annet-program",
        json={"aar": 2026, "termin": 1, "filed_on": "2026-04-10", "amount": "0.00"},
    )
    assert mark.status_code == 200, mark.text
    after_mark = frister(client, cid)
    assert [(item["year"], item["termin"]) for item in after_mark["unmarked_zero_mva_terms"]] == [
        (2026, 2)
    ]

    # Once a later term (T3) is delivered, older unmarked empty terms before it are
    # superseded so historical pre-migration years never spam the summary banner.
    insert_mva_filing(client, cid, year=2026, index=3, status="mottatt")
    after_t3 = frister(client, cid)
    assert after_t3["unmarked_zero_mva_terms"] == []


def test_a_term_from_before_the_books_is_not_called_missed(client: TestClient) -> None:
    # Books from 2027: the old program had 2026.
    company = books(client, first_year=2027)
    rows = by_label(frister(client, company["id"]))
    assert "Mva-melding for 1. termin 2026 (januar-februar)" not in rows
    upcoming = rows["Mva-melding for 5. termin 2026 (september-oktober)"]
    assert upcoming["done"] is None
    assert upcoming["is_overdue"] is False
    assert "fra før regnskapet" in upcoming["note"]


def test_only_terms_after_vat_registration(client: TestClient) -> None:
    company = books(client)
    set_company(client, company["id"], vat_registered_from=date(2026, 7, 15))
    book_entry(client, company["id"], "2026-08-10")
    labels = by_label(frister(client, company["id"]))
    assert not [label for label in labels if "2026 (mai-juni)" in label]
    # The term registration starts in is the first melding.
    assert "Mva-melding for 4. termin 2026 (juli-august)" in labels


def test_brreg_snapshot_registration_date_omits_pre_registration_mva_terms(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even before ``vat_registered_from`` is set on Company, the stored Brreg snapshot
    prevents pre-registration terms from appearing (both upcoming and past)."""
    company = books(client)
    cid = company["id"]
    register_answer(
        client,
        cid,
        fetched_at=datetime(2026, 10, 20, 8, tzinfo=UTC),
        established_on="2026-08-24",
        registered_on="2026-09-01",
        registered_in_vat_register_on="2026-10-13",
    )

    # Even before 4. termin's deadline (2026-10-12), 4. termin is omitted because
    # registration began in 5. termin (2026-10-13).
    monkeypatch.setattr(frister_api, "_today", lambda: date(2026, 9, 15))
    rows_sep = by_label(frister(client, cid))
    assert "Mva-melding for 4. termin 2026 (juli-august)" not in rows_sep
    assert "Mva-melding for 5. termin 2026 (september-oktober)" in rows_sep

    # Late November (like DIALGA AS): zero overdue MVA terms before retroactive VAT.
    monkeypatch.setattr(frister_api, "_today", lambda: date(2026, 11, 29))
    rows_nov = by_label(frister(client, cid))
    assert not [r for r in rows_nov.values() if r["kind"] == "mva_melding" and r["is_overdue"]]
    assert "Mva-melding for 5. termin 2026 (september-oktober)" in rows_nov
    assert "Mva-melding for 6. termin 2026 (november-desember)" in rows_nov

    # If the company had retroactive VAT booked in 4. termin while vat_registered_from
    # is still unset (and no later term is delivered yet), 4. termin is not hidden.
    book_entry(client, cid, "2026-08-25")
    rows_retro = by_label(frister(client, cid))
    assert rows_retro["Mva-melding for 4. termin 2026 (juli-august)"]["is_overdue"] is True

    # Once 5. termin is delivered, 5. termin is met and the older unfiled past-deadline
    # 4. termin is superseded and omitted from frister.
    insert_mva_filing(client, cid, year=2026, index=5, status="mottatt")
    rows_after = by_label(frister(client, cid))
    assert "Mva-melding for 4. termin 2026 (juli-august)" not in rows_after
    assert rows_after["Mva-melding for 5. termin 2026 (september-oktober)"]["done"] is True
    assert "Mva-melding for 6. termin 2026 (november-desember)" in rows_after


def test_later_delivered_mva_omits_older_unfiled_past_deadline_terms(client: TestClient) -> None:
    """Once a later MVA term is delivered, older unfiled past-deadline terms are ignored
    in frister (even with booked VAT or a stale validation attempt), while newer overdue
    terms and /mva/ full history stay intact."""
    company = books(client)
    cid = company["id"]
    book_entry(client, cid, "2026-01-20")
    book_entry(client, cid, "2026-03-20")
    book_entry(client, cid, "2026-07-20")
    # Unsubmitted validation/failure attempts do NOT count as delivered.
    insert_mva_filing(client, cid, year=2026, index=2, status="validert")
    insert_mva_filing(client, cid, year=2026, index=4, status="feilet")

    before = by_label(frister(client, cid))
    assert before["Mva-melding for 1. termin 2026 (januar-februar)"]["is_overdue"] is True
    assert before["Mva-melding for 2. termin 2026 (mars-april)"]["is_overdue"] is True
    assert before["Mva-melding for 4. termin 2026 (juli-august)"]["is_overdue"] is True

    # Deliver 3. termin -> older past-deadline terms (1. and 2.) are omitted from frister,
    # while 4. termin (later than 3.) stays overdue and 5. termin stays upcoming.
    insert_mva_filing(client, cid, year=2026, index=3, status="mottatt")
    after = by_label(frister(client, cid))
    assert "Mva-melding for 1. termin 2026 (januar-februar)" not in after
    assert "Mva-melding for 2. termin 2026 (mars-april)" not in after
    assert "Mva-melding for 3. termin 2026 (mai-juni)" not in after
    assert after["Mva-melding for 4. termin 2026 (juli-august)"]["is_overdue"] is True
    assert after["Mva-melding for 5. termin 2026 (september-oktober)"]["done"] is False
    assert after["Mva-melding for 5. termin 2026 (september-oktober)"]["is_overdue"] is False

    # /mva/ keeps full history so the user can still inspect, mark, or file old terms there.
    mva_resp = client.get(f"/api/v1/companies/{cid}/mva", params={"aar": 2026})
    assert mva_resp.status_code == 200, mva_resp.text
    mva_by_termin = {p["termin"]: p for p in mva_resp.json()["periods"]}
    assert mva_by_termin[1]["is_overdue"] is True
    assert mva_by_termin[2]["is_overdue"] is True
    assert mva_by_termin[3]["is_overdue"] is False
    assert mva_by_termin[4]["is_overdue"] is True


def test_annet_program_omits_older_unfiled_mva_terms_and_opphevet_restores_them(
    client: TestClient,
) -> None:
    """``annet_program`` counts as delivered for omitting older unfiled terms; taking it
    back (``opphevet``) restores the older term as overdue."""
    company = books(client)
    cid = company["id"]
    book_entry(client, cid, "2026-01-20")
    book_entry(client, cid, "2026-05-20")

    filing_id = insert_mva_filing(client, cid, year=2026, index=2, status="annet_program")
    rows = by_label(frister(client, cid))
    assert "Mva-melding for 1. termin 2026 (januar-februar)" not in rows
    assert "Mva-melding for 2. termin 2026 (mars-april)" not in rows
    assert rows["Mva-melding for 3. termin 2026 (mai-juni)"]["is_overdue"] is True

    async def withdraw(session: Any) -> None:
        await session.execute(
            update(MvaFiling).where(MvaFiling.id == filing_id).values(status="opphevet")
        )

    _in_app_session(client, withdraw)
    restored = by_label(frister(client, cid))
    assert restored["Mva-melding for 1. termin 2026 (januar-februar)"]["is_overdue"] is True
    assert restored["Mva-melding for 3. termin 2026 (mai-juni)"]["is_overdue"] is True


def test_later_delivered_mva_spans_years_and_keeps_split_naeringer_independent(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A delivered return in a later year suppresses last year's past-deadline terms,
    and two meldinger on a split-næring company never suppress each other."""
    # Cross-year check: 1. termin 2027 delivered suppresses unfiled 6. termin 2026.
    monkeypatch.setattr(frister_api, "_today", lambda: date(2027, 5, 1))
    company = books(client, first_year=2026)
    cid = company["id"]
    book_entry(client, cid, "2026-11-15")
    assert (
        by_label(frister(client, cid))["Mva-melding for 6. termin 2026 (november-desember)"][
            "is_overdue"
        ]
        is True
    )
    insert_mva_filing(client, cid, year=2027, index=1, status="sendt")
    assert "Mva-melding for 6. termin 2026 (november-desember)" not in by_label(
        frister(client, cid)
    )

    # Split-næring check: primærnæring (yearly) + alminnelig (bimonthly).
    monkeypatch.setattr(frister_api, "_today", lambda: TODAY)
    write(client, "POST", "/api/v1/auth/logout")
    session = register(client, "bonde@example.no")
    farm_resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session["memberships"][0]["organization_id"],
            "orgnr": "910000012",
            "name": "Fjordgård AS",
            "first_financial_year": 2025,
            "vat_registered": True,
            "organisation_form": "AS",
        },
    )
    assert farm_resp.status_code == 201, farm_resp.text
    farm_id = farm_resp.json()["id"]
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{farm_id}/mva/innstillinger",
            json={"category": "primaernaering", "period_type": "aar"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{farm_id}/kontoplan",
            params={"aar": 2025},
            json={"number": "3550", "description": "Salg brøyting"},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{farm_id}/mva/andre-melding",
            json={
                "period_type": "toMaaneder",
                "valid_from": "2026-01-01",
                "accounts": ["3550"],
            },
        ).status_code
        == 200
    )
    # 2025 farm sale -> Hele 2025 primærnæring overdue (due 2026-04-10).
    book_entry(client, farm_id, "2025-06-10")
    # 1. termin 2026 snow-ploughing sale on 3550 -> 1. termin 2026 alminnelig overdue.
    alm_sale = write(
        client,
        "POST",
        f"/api/v1/companies/{farm_id}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2026-01-20",
            "gross_amount": "1250.00",
            "description": "Brøyting",
            "payment_method": "bank",
            "account_number": "3550",
        },
    )
    assert alm_sale.status_code == 201, alm_sale.text

    farm_before = by_label(frister(client, farm_id))
    assert (
        farm_before["Mva-melding for Hele 2025, primærnæring (jord, skog, fiske)"]["is_overdue"]
        is True
    )
    assert (
        farm_before["Mva-melding for 1. termin 2026 (januar-februar), alminnelig næring"][
            "is_overdue"
        ]
        is True
    )

    # Deliver alminnelig 3. termin 2026 -> omits older alminnelig 1. termin 2026,
    # while primærnæring Hele 2025 stays overdue.
    insert_mva_filing(client, farm_id, year=2026, index=3, status="mottatt")
    farm_after = by_label(frister(client, farm_id))
    assert "Mva-melding for 1. termin 2026 (januar-februar), alminnelig næring" not in farm_after
    assert (
        farm_after["Mva-melding for Hele 2025, primærnæring (jord, skog, fiske)"]["is_overdue"]
        is True
    )


def test_merge_skatteetaten_frister_omits_older_unfiled_mva_when_later_delivered() -> None:
    """When Skatteetaten's Frister API reports a later MVA term as delivered, older
    unfiled past-deadline MVA terms are omitted while upcoming terms remain."""
    today = date(2026, 11, 6)
    computed = [
        frister_service.Frist(
            kind=frister_rules.Kind.MVA_MELDING,
            deadline=date(2026, 4, 10),
            label="Mva-melding for 1. termin 2026 (januar-februar)",
            year=2026,
            recipient=frister_rules.Recipient.SKATTEETATEN,
            files_from_myntos=True,
            done=False,
            termin=1,
        ),
        frister_service.Frist(
            kind=frister_rules.Kind.MVA_MELDING,
            deadline=date(2026, 6, 10),
            label="Mva-melding for 2. termin 2026 (mars-april)",
            year=2026,
            recipient=frister_rules.Recipient.SKATTEETATEN,
            files_from_myntos=True,
            done=False,
            termin=2,
        ),
        frister_service.Frist(
            kind=frister_rules.Kind.MVA_MELDING,
            deadline=date(2026, 12, 10),
            label="Mva-melding for 5. termin 2026 (september-oktober)",
            year=2026,
            recipient=frister_rules.Recipient.SKATTEETATEN,
            files_from_myntos=True,
            done=False,
            termin=5,
        ),
        frister_service.Frist(
            kind=frister_rules.Kind.MVA_MELDING,
            deadline=date(2027, 2, 10),
            label="Mva-melding for 6. termin 2026 (november-desember)",
            year=2026,
            recipient=frister_rules.Recipient.SKATTEETATEN,
            files_from_myntos=True,
            done=False,
            termin=6,
        ),
    ]
    remote = [
        SkatteetatenFrist(
            fristtype="mva",
            fristdato=date(2026, 12, 10),
            aar=2026,
            termin=5,
            status="levert",
        )
    ]
    merged = frister_service.merge_skatteetaten_frister(computed, remote, today)
    by_termin = {f.termin: f for f in merged if f.kind is frister_rules.Kind.MVA_MELDING}
    assert 1 not in by_termin
    assert 2 not in by_termin
    assert by_termin[5].done is True
    assert by_termin[5].done_by == frister_service.DoneBy.SKATTEETATEN
    assert by_termin[6].done is False


def test_deregistered_company_keeps_closing_term_only(client: TestClient) -> None:
    """A mid-term deregistration still owes its closing term, and nothing after it."""
    company = books(client)
    cid = company["id"]
    book_entry(client, cid, "2026-05-10")
    set_company(client, cid, vat_registered=False, vat_registered_until=date(2026, 5, 15))

    rows = by_label(frister(client, cid))
    mva_terms = {(r["year"], r["termin"]) for r in rows.values() if r["kind"] == "mva_melding"}
    assert mva_terms == {(2026, 3)}
    assert rows["Mva-melding for 3. termin 2026 (mai-juni)"]["is_overdue"] is True


def test_not_vat_registered_has_no_mva_terms(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    body = frister(client, company["id"])
    assert body["vat_registered"] is False
    assert {row["kind"] for row in body["frister"]} == {
        "aksjonaerregisteroppgave",
        "forskuddsskatt",
        "skattemelding",
        "arsregnskap",
    }


def test_a_skattemelding_sent_from_myntos_is_met(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    insert_skattemelding_filing(client, company["id"], year=2026, status="mottatt")
    rows = by_label(frister(client, company["id"]))
    row = rows["Skattemeldingen for 2026"]
    assert (row["done"], row["done_by"]) == (True, "myntos")


def test_a_checked_skattemelding_is_not_met(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    insert_skattemelding_filing(client, company["id"], year=2026, status="validert")
    assert by_label(frister(client, company["id"]))["Skattemeldingen for 2026"]["done"] is None


def test_an_aksjonaerregisteroppgave_sent_from_myntos_is_met(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    insert_aksjonaer_filing(client, company["id"], year=2026, status="bekreftet")
    row = by_label(frister(client, company["id"]))["Aksjonærregisteroppgaven for 2026"]
    assert (row["done"], row["done_by"]) == (True, "myntos")


def test_a_failed_aksjonaerregisteroppgave_is_not_met(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    insert_aksjonaer_filing(client, company["id"], year=2026, status="feilet")
    assert (
        by_label(frister(client, company["id"]))["Aksjonærregisteroppgaven for 2026"]["done"]
        is None
    )


def test_annual_accounts_sent_from_myntos_is_met(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    insert_aarsregnskap_filing(client, company["id"], year=2026, status="mottatt")
    row = by_label(frister(client, company["id"]))["Årsregnskapet for 2026"]
    assert row["files_from_myntos"] is True
    assert (row["done"], row["done_by"]) == (True, "myntos")


def test_locked_annual_accounts_not_signed_yet_is_not_met(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    insert_aarsregnskap_filing(client, company["id"], year=2026, status="laast")
    row = by_label(frister(client, company["id"]))["Årsregnskapet for 2026"]
    assert row["files_from_myntos"] is True
    assert row["done"] is None


def test_annual_accounts_brreg_has_not_received_after_the_deadline(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    register_answer(
        client,
        company["id"],
        fetched_at=datetime(2026, 9, 1, 8, tzinfo=UTC),
        last_submitted_annual_accounts="2024",
    )
    body = frister(client, company["id"])
    assert body["register_checked_at"].startswith("2026-09-01")
    row = by_label(body)["Årsregnskapet for 2025"]
    assert (row["done"], row["is_overdue"]) == (False, True)
    assert row["deadline"] == "2026-07-31"


def test_annual_accounts_received_are_met(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    register_answer(
        client,
        company["id"],
        fetched_at=datetime(2026, 9, 1, 8, tzinfo=UTC),
        last_submitted_annual_accounts="2025",
    )
    assert "Årsregnskapet for 2025" not in by_label(frister(client, company["id"]))


def test_asked_before_the_deadline_is_not_an_answer(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    register_answer(
        client,
        company["id"],
        fetched_at=datetime(2026, 7, 1, 8, tzinfo=UTC),
        last_submitted_annual_accounts="2024",
    )
    assert "Årsregnskapet for 2025" not in by_label(frister(client, company["id"]))


def test_no_duties_for_a_year_before_the_company_existed(client: TestClient) -> None:
    company = books(client, vat_registered=False)
    register_answer(
        client,
        company["id"],
        fetched_at=datetime(2026, 9, 1, 8, tzinfo=UTC),
        established_on="2026-03-01",
        last_submitted_annual_accounts="2019",
    )
    assert not [row for row in frister(client, company["id"])["frister"] if row["year"] < 2026]


def test_an_enk_owner_pays_forskuddsskatt_in_the_year(client: TestClient) -> None:
    company = books(client, form="ENK", vat_registered=False)
    body = frister(client, company["id"])
    assert body["covers_yearly"] is True
    assert [(row["kind"], row["deadline"]) for row in body["frister"]] == [
        ("forskuddsskatt", "2026-12-15"),
        ("forskuddsskatt", "2027-03-15"),
        ("skattemelding", "2027-05-31"),
        ("forskuddsskatt", "2027-06-15"),
        ("forskuddsskatt", "2027-09-15"),
    ]
    skattemelding = by_label(body)["Skattemeldingen for 2026"]
    assert skattemelding["files_from_myntos"] is True
    assert "skatteetaten.no" in skattemelding["note"]

    insert_skattemelding_filing(client, company["id"], year=2026, status="mottatt")
    filed = by_label(frister(client, company["id"]))["Skattemeldingen for 2026"]
    assert (filed["done"], filed["done_by"]) == (True, "myntos")


def test_a_form_the_list_does_not_know_gets_its_mva_terms_only(client: TestClient) -> None:
    company = books(client, form="NUF")
    body = frister(client, company["id"])
    assert body["covers_yearly"] is False
    assert {row["kind"] for row in body["frister"]} == {"mva_melding"}


def test_a_wound_up_company_has_no_dates_after_its_last_day(client: TestClient) -> None:
    company = books(client)
    book_entry(client, company["id"], "2026-01-15")
    book_entry(client, company["id"], "2026-03-15")
    book_entry(client, company["id"], "2026-05-15")
    set_company(client, company["id"], wound_up_on=date(2026, 6, 1))
    body = frister(client, company["id"])
    assert body["wound_up_on"] == "2026-06-01"
    # The May-June term holds the last day and is still owed; nothing after it.
    assert {(row["year"], row["termin"]) for row in body["frister"]} == {
        (2026, 1),
        (2026, 2),
        (2026, 3),
    }


def test_every_role_reads_it_and_nobody_else_does(client: TestClient) -> None:
    company = books(client)
    join_company(client, company["id"], email="regnskap@example.no", role="member")
    assert client.get(f"/api/v1/companies/{company['id']}/frister").status_code == 200

    write(client, "POST", "/api/v1/auth/logout")
    register(client, "fremmed@example.no")
    assert client.get(f"/api/v1/companies/{company['id']}/frister").status_code == 404


# --- Revocable iCal (.ics) deadline subscription feed -------------------------------


def _extract_feed_path(feed_url: str) -> str:
    idx = feed_url.index("/api/v1/")
    return feed_url[idx:]


def test_ical_feed_lifecycle_rfc5545_and_no_accounting_amounts(client: TestClient) -> None:
    company = books(client)
    cid = company["id"]

    # Record a voucher with a distinctive amount; it must NEVER appear in the .ics feed.
    cf = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2026-10-15",
            "gross_amount": "987654.32",
            "description": "Stort honorar",
            "payment_method": "bank",
        },
    )
    assert cf.status_code == 201

    # Initially inactive.
    status0 = client.get(f"/api/v1/companies/{cid}/frister/kalender")
    assert status0.status_code == 200
    assert status0.json() == {
        "company_id": cid,
        "active": False,
        "created_at": None,
        "rotated_at": None,
    }

    # Activate: returns one-time feed_url.
    created = write(client, "POST", f"/api/v1/companies/{cid}/frister/kalender")
    assert created.status_code == 200, created.text
    created_body = created.json()
    assert created_body["active"] is True
    assert created_body["created_at"] is not None
    assert created_body["rotated_at"] is None
    feed_url_1 = created_body["feed_url"]
    assert "/api/v1/frister/kalender/myntos_cal_" in feed_url_1
    assert feed_url_1.endswith(".ics")

    # Subsequent GET status never returns the raw token or feed_url.
    status1 = client.get(f"/api/v1/companies/{cid}/frister/kalender")
    assert status1.status_code == 200
    assert status1.json()["active"] is True
    assert "feed_url" not in status1.json()
    assert "myntos_cal_" not in status1.text

    # Fetch public .ics feed WITHOUT authentication (simulate external calendar client).
    write(client, "POST", "/api/v1/auth/logout")
    ics_resp = client.get(_extract_feed_path(feed_url_1))
    assert ics_resp.status_code == 200, ics_resp.text
    assert ics_resp.headers["content-type"] == "text/calendar; charset=utf-8"
    assert "no-store" in ics_resp.headers["cache-control"]

    text = ics_resp.text
    assert "\r\n" in text
    assert text.startswith("BEGIN:VCALENDAR\r\n")
    assert text.endswith("END:VCALENDAR\r\n")
    # RFC 5545 line length limit: every physical line <= 75 UTF-8 octets.
    for raw_line in text.split("\r\n"):
        assert len(raw_line.encode("utf-8")) <= 75, f"Line exceeds 75 octets: {raw_line!r}"

    # Unfold lines to verify content cleanly.
    unfolded = text.replace("\r\n ", "")
    assert "BEGIN:VEVENT" in unfolded
    assert "DTSTART;VALUE=DATE:20261210" in unfolded
    assert "DTEND;VALUE=DATE:20261211" in unfolded
    assert "DTSTART;VALUE=DATE:20270201" in unfolded
    assert "Ordinær frist: 31.01.2027 (søndag" in unfolded
    assert "Fjordferje AS" in unfolded
    assert "TRIGGER:-P7D" in unfolded
    assert "TRIGGER:-P1D" in unfolded
    assert "BEGIN:VALARM" in unfolded
    # Zero accounting amounts or voucher descriptions leaked!
    assert "987654" not in unfolded
    assert "987 654" not in unfolded
    assert "Stort honorar" not in unfolded

    # Sign back in and rotate token -> old URL immediately 404, new URL 200.
    write(
        client,
        "POST",
        "/api/v1/auth/login",
        json={"email": "kari@example.no", "password": PASSWORD},
    )
    rotated = write(client, "POST", f"/api/v1/companies/{cid}/frister/kalender")
    assert rotated.status_code == 200
    assert rotated.json()["rotated_at"] is not None
    feed_url_2 = rotated.json()["feed_url"]
    assert feed_url_2 != feed_url_1

    assert client.get(_extract_feed_path(feed_url_1)).status_code == 404
    assert client.get(_extract_feed_path(feed_url_2)).status_code == 200

    # Revoke feed -> 204 and URL immediately returns 404.
    revoked = write(client, "DELETE", f"/api/v1/companies/{cid}/frister/kalender")
    assert revoked.status_code == 204
    assert client.get(_extract_feed_path(feed_url_2)).status_code == 404
    assert client.get(f"/api/v1/companies/{cid}/frister/kalender").json()["active"] is False

    # Random/unknown token returns 404.
    assert client.get("/api/v1/frister/kalender/myntos_cal_nonexistent.ics").status_code == 404
    assert client.get("/api/v1/frister/kalender/bad_prefix.ics").status_code == 404


def test_ical_feed_rbac_agent_keys_and_closed_company(client: TestClient) -> None:
    company = books(client)
    cid = company["id"]

    # Create a feed as owner.
    created = write(client, "POST", f"/api/v1/companies/{cid}/frister/kalender")
    assert created.status_code == 200
    feed_path = _extract_feed_path(created.json()["feed_url"])

    # Agent key can read status (KEY_READ) but cannot create/rotate/revoke (not_for_agent_keys).
    hdr = agent_header(client, cid, scopes=("read", "write", "post"))
    assert client.get(f"/api/v1/companies/{cid}/frister/kalender", headers=hdr).status_code == 200
    post_key = write(client, "POST", f"/api/v1/companies/{cid}/frister/kalender", headers=hdr)
    assert post_key.status_code == 403
    assert post_key.json()["code"] == "not_for_agent_keys"
    del_key = write(client, "DELETE", f"/api/v1/companies/{cid}/frister/kalender", headers=hdr)
    assert del_key.status_code == 403
    assert del_key.json()["code"] == "not_for_agent_keys"

    # Member can read status, gets 403 on create/revoke.
    join_company(client, cid, email="medlem@example.no", role="member")
    assert client.get(f"/api/v1/companies/{cid}/frister/kalender").status_code == 200
    assert write(client, "POST", f"/api/v1/companies/{cid}/frister/kalender").status_code == 403
    assert write(client, "DELETE", f"/api/v1/companies/{cid}/frister/kalender").status_code == 403

    # Closing the company invalidates the public .ics feed.
    set_company(client, cid, closed_at=datetime(2026, 11, 6, 12, tzinfo=UTC))
    assert client.get(feed_path).status_code == 404


def test_fold_ics_line_respects_utf8_character_boundaries() -> None:
    # Norwegian multi-byte characters (æ, ø, å = 2 bytes each in UTF-8).
    long_line = "SUMMARY:" + ("Årsregnskap og påskeøvelse med æøå, " * 5)
    folded = calendar_feed.fold_ics_line(long_line)
    parts = folded.split("\r\n")
    assert len(parts) > 1
    for index, part in enumerate(parts):
        assert len(part.encode("utf-8")) <= 75
        if index > 0:
            assert part.startswith(" ")
    assert folded.replace("\r\n ", "") == long_line

    escaped = calendar_feed.escape_ics_text("Linje 1, med; tegn\\og\nLinje 2")
    assert escaped == r"Linje 1\, med\; tegn\\og\nLinje 2"


def test_payroll_and_amelding_deadlines_appear_only_for_employers(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Zero-employee companies never see A-melding; employers see A-melding + Sammenstilling."""
    from decimal import Decimal

    from cryptography.fernet import Fernet

    from myntos.amelding.models import AmeldingSubmission
    from myntos.api.v1.saft_innlesing import get_import_sessions
    from myntos.core.clock import utc_now
    from myntos.core.config import get_settings

    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    monkeypatch.setattr(frister_api, "_today", lambda: date(2026, 3, 10))

    company = books(client, form="AS", vat_registered=False, first_year=2026)
    company_id = int(company["id"])

    # Before adding an employee: zero A-melding or Sammenstillingsoppgave deadlines.
    before = client.get(f"/api/v1/companies/{company_id}/frister")
    assert before.status_code == 200, before.text
    kinds_before = {row["kind"] for row in before.json()["frister"]}
    assert "a_melding" not in kinds_before
    assert "sammenstillingsoppgave" not in kinds_before

    # Register an active employee and employment starting January 2026.
    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/ansatte",
        json={"full_name": "Kari Ansatt", "fnr": "26829398612"},
    )
    assert emp.status_code == 201, emp.text
    af = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/ansatte/{emp.json()['id']}/arbeidsforhold",
        json={"start_date": "2026-01-01", "monthly_salary": "50000.00"},
    )
    assert af.status_code == 201, af.text

    # Insert an accepted A-melding for 2026-02 so February shows done=True.
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    async def insert_accepted() -> None:
        async with sessions() as db:
            db.add(
                AmeldingSubmission(
                    company_id=company_id,
                    year=2026,
                    month=2,
                    period="2026-02",
                    status="godkjent",
                    idempotency_key="frister-test-key",
                    is_replacement=False,
                    opplysningspliktig_orgnr="910000012",
                    virksomhet_orgnr="910000047",
                    total_gross=Decimal("50000.00"),
                    total_forskuddstrekk=Decimal("15000.00"),
                    total_aga=Decimal("7050.00"),
                    total_aga_basis=Decimal("50000.00"),
                    employee_count=1,
                    created_at=utc_now(),
                )
            )
            await db.commit()

    portal.call(insert_accepted)

    after = client.get(f"/api/v1/companies/{company_id}/frister")
    assert after.status_code == 200, after.text
    rows = after.json()["frister"]

    # March 2026 A-melding due 5 April 2026 (Easter Sunday) -> shifted to Tue 7 April.
    march = next(
        r for r in rows if r["kind"] == "a_melding" and r["year"] == 2026 and r["termin"] == 3
    )
    assert march["deadline"] == "2026-04-07"
    assert march["opprinnelig_frist"] == "2026-04-05"
    assert march["flyttet_grunn"] == "Første påskedag"
    assert march["done"] is False
    assert march["files_from_myntos"] is True

    # February 2026 A-melding was due 5 March 2026 (< today), and since it is accepted (godkjent)
    # it is NOT overdue (done=True, so hidden behind today because only missed ones stay behind).
    assert not any(
        r["kind"] == "a_melding" and r["year"] == 2026 and r["termin"] == 2 and r["is_overdue"]
        for r in rows
    )

    # Annual Sammenstillingsoppgave for 2026 is due 1 Feb 2027 (Monday).
    summary = next(r for r in rows if r["kind"] == "sammenstillingsoppgave" and r["year"] == 2026)
    assert summary["deadline"] == "2027-02-01"
    assert summary["recipient"] == "ansatte"
    assert summary["files_from_myntos"] is True
    get_settings.cache_clear()


def test_amelding_deadlines_honor_a07_and_annet_program_and_do_not_nag_pre_myntos_months(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Migrated employers must not get false overdue A-melding rows for pre-Myntos/A07 months."""
    from decimal import Decimal

    from cryptography.fernet import Fernet

    from myntos.amelding import service as amelding_service
    from myntos.amelding.models import AmeldingReconciliation
    from myntos.api.v1.saft_innlesing import get_import_sessions
    from myntos.core.clock import utc_now
    from myntos.core.config import get_settings

    monkeypatch.setenv("PAYROLL_PII_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()
    monkeypatch.setattr(frister_api, "_today", lambda: date(2026, 4, 10))
    monkeypatch.setattr(amelding_service, "oslo_today", lambda: date(2026, 4, 10))

    company = books(client, form="AS", vat_registered=False, first_year=2025)
    company_id = int(company["id"])

    # Historical employment starting Nov 2025 (e.g. bootstrapped from A07), with NO posted
    # Myntos payroll runs yet -> zero false overdue A-melding rows for Nov 2025..Mar 2026!
    emp = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/lonn/ansatte",
        json={"full_name": "Kari Migrert", "fnr": "26829398612"},
    )
    assert emp.status_code == 201, emp.text
    emp_id = int(emp.json()["id"])
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{company_id}/lonn/ansatte/{emp_id}/skattekort",
            json={"skattekort_type": "prosentkort", "year": 2026, "prosent": "30.00"},
        ).status_code
        == 200
    )
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{company_id}/lonn/ansatte/{emp_id}/arbeidsforhold",
            json={"start_date": "2025-11-01", "monthly_salary": "50000.00"},
        ).status_code
        == 201
    )

    initial_rows = client.get(f"/api/v1/companies/{company_id}/frister").json()["frister"]
    overdue_initial = [
        (r["year"], r["termin"])
        for r in initial_rows
        if r["kind"] == "a_melding" and r["is_overdue"]
    ]
    assert overdue_initial == []

    # Open 2026 and post Myntos payroll runs for Jan, Feb, and Mar 2026 -> all 3 are overdue.
    for mo in (1, 2, 3):
        run = write(
            client,
            "POST",
            f"/api/v1/companies/{company_id}/lonn/kjoringer",
            json={"year": 2026, "month": mo, "payday": f"2026-{mo:02d}-25"},
        )
        assert run.status_code == 201, run.text
        assert (
            write(
                client,
                "POST",
                f"/api/v1/companies/{company_id}/lonn/kjoringer/{run.json()['id']}/bokfor",
            ).status_code
            == 200
        )

    with_runs = client.get(f"/api/v1/companies/{company_id}/frister").json()["frister"]
    assert [
        (r["year"], r["termin"]) for r in with_runs if r["kind"] == "a_melding" and r["is_overdue"]
    ] == [(2026, 1), (2026, 2), (2026, 3)]

    # An existing stored A07 reconciliation snapshot confirming 2026-01 clears January immediately.
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    portal = client.portal
    assert portal is not None

    async def insert_a07_rec() -> None:
        async with sessions() as db:
            db.add(
                AmeldingReconciliation(
                    company_id=company_id,
                    year=2026,
                    month_from=1,
                    month_to=1,
                    a07_reference="a07-existing-1",
                    a07_gross=Decimal("50000.00"),
                    a07_forskuddstrekk=Decimal("15000.00"),
                    a07_aga=Decimal("7191.00"),
                    a07_aga_basis=Decimal("51000.00"),
                    ledger_5000=Decimal("50000.00"),
                    ledger_2600=Decimal("15000.00"),
                    ledger_2770=Decimal("7191.00"),
                    diff_gross=Decimal("0.00"),
                    diff_forskuddstrekk=Decimal("0.00"),
                    diff_aga=Decimal("0.00"),
                    is_balanced=True,
                    details={"maaneder": [{"periode": "2026-01"}]},
                    created_at=utc_now(),
                )
            )
            await db.commit()

    portal.call(insert_a07_rec)

    after_a07 = client.get(f"/api/v1/companies/{company_id}/frister").json()["frister"]
    assert [
        (r["year"], r["termin"]) for r in after_a07 if r["kind"] == "a_melding" and r["is_overdue"]
    ] == [(2026, 2), (2026, 3)]

    # Marking 2026-02 as filed from another program clears February, leaving only March overdue.
    mark_feb = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/amelding/annet-program",
        json={"year": 2026, "month": 2, "filed_on": "2026-03-05"},
    )
    assert mark_feb.status_code == 201, mark_feb.text
    feb_id = int(mark_feb.json()["id"])

    after_feb = client.get(f"/api/v1/companies/{company_id}/frister").json()["frister"]
    assert [
        (r["year"], r["termin"]) for r in after_feb if r["kind"] == "a_melding" and r["is_overdue"]
    ] == [(2026, 3)]

    # Withdrawing February (confirming it was marked by mistake) makes it overdue again.
    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{company_id}/amelding/innsendinger/{feb_id}/angre",
            json={"confirm_not_filed_at_skatteetaten": True},
        ).status_code
        == 200
    )
    after_undo = client.get(f"/api/v1/companies/{company_id}/frister").json()["frister"]
    assert [
        (r["year"], r["termin"]) for r in after_undo if r["kind"] == "a_melding" and r["is_overdue"]
    ] == [(2026, 2), (2026, 3)]

    # Marking 2026-03 as filed clears March, while unfiled February stays visible as overdue!
    mark_mar = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/amelding/annet-program",
        json={"year": 2026, "month": 3, "filed_on": "2026-04-07"},
    )
    assert mark_mar.status_code == 201, mark_mar.text
    after_mar = client.get(f"/api/v1/companies/{company_id}/frister").json()["frister"]
    assert [
        (r["year"], r["termin"]) for r in after_mar if r["kind"] == "a_melding" and r["is_overdue"]
    ] == [(2026, 2)]

    # Filing February as well finally clears all overdue A-melding rows.
    mark_feb2 = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/amelding/annet-program",
        json={"year": 2026, "month": 2, "filed_on": "2026-03-05"},
    )
    assert mark_feb2.status_code == 201, mark_feb2.text
    after_all = client.get(f"/api/v1/companies/{company_id}/frister").json()["frister"]
    assert [
        (r["year"], r["termin"]) for r in after_all if r["kind"] == "a_melding" and r["is_overdue"]
    ] == []
    get_settings.cache_clear()


def test_mva_deadlines_preserve_historical_filed_period_type_after_frequency_change(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Switching MVA terminlengde in 2026 must preserve 2025's filed period_type on /frister."""
    monkeypatch.setattr(frister_api, "_today", lambda: date(2026, 4, 15))
    company = books(client, form="AS", vat_registered=True, first_year=2025)
    cid = int(company["id"])

    # Book VAT sales in 2025 under bimonthly schedule; file terms 1..5, leave 6. termin unfiled.
    book_entry(client, cid, "2025-02-10")
    book_entry(client, cid, "2025-11-15")
    for idx in range(1, 6):
        insert_mva_filing(
            client, cid, year=2025, index=idx, period_type="toMaaneder", status="mottatt"
        )

    # Switch 2026 to annual reporting (aar).
    switched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/mva/innstillinger",
        json={"category": "alminnelig", "period_type": "aar"},
    )
    assert switched.status_code == 200, switched.text

    rows = by_label(frister(client, cid))
    # 2025 must NOT sprout a phantom annual «Hele 2025» deadline; 6. termin 2025 remains overdue.
    assert "Mva-melding for Hele 2025" not in rows
    term6_2025 = rows["Mva-melding for 6. termin 2025 (november-desember)"]
    assert term6_2025["is_overdue"] is True
    assert term6_2025["termin"] == 6
    assert term6_2025["year"] == 2025
    # 2026 (no closed filings yet) uses the new annual schedule.
    yr_2026 = rows["Mva-melding for Hele 2026"]
    assert yr_2026["deadline"] == "2027-03-10"
    assert yr_2026["done"] is False
    assert yr_2026["is_overdue"] is False

    # Once 6. termin 2025 is filed under toMaaneder, 2025 has zero overdue MVA deadlines.
    insert_mva_filing(client, cid, year=2025, index=6, period_type="toMaaneder", status="mottatt")
    after_all_filed = by_label(frister(client, cid))
    assert "Mva-melding for Hele 2025" not in after_all_filed
    assert "Mva-melding for 6. termin 2025 (november-desember)" not in after_all_filed
    assert "Mva-melding for Hele 2026" in after_all_filed

    # Reverse direction: 2025 filed as annual (aar), then switched to toMaaneder for 2026.
    write(client, "POST", "/api/v1/auth/logout")
    session2 = register(client, "aar-til-to@example.no")
    co2_resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": session2["memberships"][0]["organization_id"],
            "orgnr": "910000012",
            "name": "Byttefrekvens AS",
            "first_financial_year": 2025,
            "vat_registered": True,
            "organisation_form": "AS",
        },
    )
    assert co2_resp.status_code == 201, co2_resp.text
    cid2 = int(co2_resp.json()["id"])
    book_entry(client, cid2, "2025-11-20")
    insert_mva_filing(client, cid2, year=2025, index=1, period_type="aar", status="mottatt")
    # Default period_type is already toMaaneder; 2025 must stay closed under aar (no overdue 2025).
    rows2 = by_label(frister(client, cid2))
    assert not [
        r
        for r in rows2.values()
        if r["kind"] == "mva_melding" and r["year"] == 2025 and r["is_overdue"]
    ]
    assert "Mva-melding for 2. termin 2026 (mars-april)" in rows2
