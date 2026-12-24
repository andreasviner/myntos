"""Tests for conditional ``post`` scope enforcement on MVA settlement routes (Item 13)
and settlement-aware withdrawal of «Sendt fra et annet program» marks (Item 14).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from myntos.core.clock import utc_now
from myntos.db.session import get_session
from myntos.domain.ledger.models import FinancialYear
from myntos.domain.mva import melding as melding_module
from tests.conftest import agent_header, register, write

LAST_YEAR = utc_now().year - 1
ORGNR = "910000004"


def _create_company(
    client: TestClient,
    *,
    email: str = "mva-scope@example.no",
    orgnr: str = ORGNR,
    first_year: int = LAST_YEAR,
) -> dict[str, Any]:
    session = register(client, email=email)
    org_id = session["memberships"][0]["organization_id"]
    response = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": "Fjordhandel AS",
            "first_financial_year": first_year,
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _book(
    client: TestClient,
    company_id: int,
    type_code: str,
    gross: str,
    *,
    on: date,
    description: str = "Salg",
) -> dict[str, Any]:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/cashflow",
        json={
            "type_code": type_code,
            "occurred_on": on.isoformat(),
            "gross_amount": gross,
            "description": description,
        },
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


def _sample_melding_xml(
    *,
    orgnr: str = ORGNR,
    year: int = LAST_YEAR,
    period_value: str = "januar-februar",
    fastsatt: str = "2500",
) -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<mvaMeldingDto xmlns="{melding_module.MELDING_NAMESPACE}">'
        "<innsending><regnskapssystemsreferanse>REF-SCOPE-1</regnskapssystemsreferanse></innsending>"
        "<skattegrunnlagOgBeregnetSkatt>"
        f"<skattleggingsperiode><periode><skattleggingsperiodeToMaaneder>{period_value}"
        "</skattleggingsperiodeToMaaneder></periode>"
        f"<aar>{year}</aar></skattleggingsperiode>"
        f"<fastsattMerverdiavgift>{fastsatt}</fastsattMerverdiavgift>"
        "<mvaSpesifikasjonslinje><mvaKode>3</mvaKode><grunnlag>10000</grunnlag>"
        "<sats>25</sats><merverdiavgift>2500</merverdiavgift></mvaSpesifikasjonslinje>"
        "</skattegrunnlagOgBeregnetSkatt>"
        f"<skattepliktig><organisasjonsnummer>{orgnr}</organisasjonsnummer></skattepliktig>"
        "<meldingskategori>alminnelig</meldingskategori>"
        "</mvaMeldingDto>"
    )
    return xml.encode("utf-8")


def _lock_financial_year(client: TestClient, company_id: int, year: int) -> None:
    """Mark ``year`` closed on the test database session."""
    override = client.app.dependency_overrides[get_session]  # type: ignore[attr-defined]

    async def lock() -> None:
        sessions = override()
        session = await sessions.__anext__()
        fy = await session.scalar(
            select(FinancialYear).where(
                FinancialYear.company_id == company_id,
                FinancialYear.year == year,
            )
        )
        assert fy is not None
        fy.closed_at = utc_now()
        await session.commit()
        await sessions.aclose()

    portal = client.portal
    assert portal is not None
    portal.call(lock)


def _vat_settled(client: TestClient, company_id: int) -> Decimal:
    summary = client.get(f"/api/v1/companies/{company_id}/cashflow/summary").json()
    return Decimal(summary["vat_settled"])


def _approve(client: TestClient, company_id: int, approval_id: int) -> dict[str, Any]:
    base = f"/api/v1/companies/{company_id}/godkjenninger/{approval_id}"
    detail = client.get(base)
    assert detail.status_code == 200, detail.text
    files = [item["id"] for item in detail.json()["files"]]
    approved = write(client, "POST", f"{base}/godkjenn", json={"files": files})
    assert approved.status_code == 200, approved.text
    body: dict[str, Any] = approved.json()
    return body


# --- Item 13: Agent key conditional post scope & approval gate -------------------


def test_write_only_agent_key_cannot_book_settlement_on_elsewhere_or_xml_import(
    client: TestClient,
) -> None:
    """A key with only ``read`` + ``write`` may mark periods as filed elsewhere
    when ``book_settlement=False``, but is refused with 403 ``missing_scope``
    whenever ``book_settlement=True`` (and posts zero settlement vouchers).
    """
    company = _create_company(client, email="mva-write-only@example.no")
    cid = company["id"]
    _book(client, cid, "salg_hoy_sats", "12500.00", on=date(LAST_YEAR, 1, 15))
    _book(client, cid, "salg_hoy_sats", "12500.00", on=date(LAST_YEAR, 3, 15))
    _book(client, cid, "salg_hoy_sats", "12500.00", on=date(LAST_YEAR, 5, 15))

    write_only = agent_header(client, cid, scopes=("read", "write"))

    # 1. termin/annet-program with book_settlement=True -> 403 missing_scope, nothing posted.
    refused_term = client.post(
        f"/api/v1/companies/{cid}/mva/termin/annet-program",
        headers=write_only,
        json={
            "aar": LAST_YEAR,
            "termin": 1,
            "filed_on": f"{LAST_YEAR}-04-10",
            "amount": "2500.00",
            "book_settlement": True,
        },
    )
    assert refused_term.status_code == 403, refused_term.text
    assert refused_term.json()["code"] == "missing_scope"

    # 2. aar/annet-program with book_settlement=True -> 403 missing_scope.
    refused_year = client.post(
        f"/api/v1/companies/{cid}/mva/aar/annet-program",
        headers=write_only,
        json={"aar": LAST_YEAR, "book_settlement": True},
    )
    assert refused_year.status_code == 403, refused_year.text
    assert refused_year.json()["code"] == "missing_scope"

    # 3. importer-xml with book_settlement=true -> 403 missing_scope.
    t2_xml = _sample_melding_xml(period_value="mars-april")
    refused_xml = client.post(
        f"/api/v1/companies/{cid}/mva/importer-xml",
        headers=write_only,
        params={"dry_run": "false", "book_settlement": "true"},
        files={"file": ("t2.xml", t2_xml, "application/xml")},
    )
    assert refused_xml.status_code == 403, refused_xml.text
    assert refused_xml.json()["code"] == "missing_scope"

    # Verify zero settlement vouchers were booked on 2740.
    summary = client.get(f"/api/v1/companies/{cid}/cashflow/summary").json()
    assert Decimal(summary["vat_settled"]) == Decimal("0.00")

    # 4. Same write-only key succeeds when book_settlement=False on all three routes!
    ok_term = client.post(
        f"/api/v1/companies/{cid}/mva/termin/annet-program",
        headers=write_only,
        json={
            "aar": LAST_YEAR,
            "termin": 1,
            "filed_on": f"{LAST_YEAR}-04-10",
            "amount": "2500.00",
            "book_settlement": False,
        },
    )
    assert ok_term.status_code == 200, ok_term.text
    assert ok_term.json()["settlement_voucher_id"] is None

    ok_xml = client.post(
        f"/api/v1/companies/{cid}/mva/importer-xml",
        headers=write_only,
        params={"dry_run": "false", "book_settlement": "false"},
        files={"file": ("t2.xml", t2_xml, "application/xml")},
    )
    assert ok_xml.status_code == 200, ok_xml.text
    assert ok_xml.json()["marked"] is True

    ok_year = client.post(
        f"/api/v1/companies/{cid}/mva/aar/annet-program",
        headers=write_only,
        json={"aar": LAST_YEAR, "book_settlement": False},
    )
    assert ok_year.status_code == 200, ok_year.text
    assert ok_year.json()["marked_count"] >= 1

    # Still zero settlement vouchers booked on 2740.
    summary_after = client.get(f"/api/v1/companies/{cid}/cashflow/summary").json()
    assert Decimal(summary_after["vat_settled"]) == Decimal("0.00")


def test_ask_post_agent_key_holds_settlement_for_approval_and_replays_cleanly(
    client: TestClient,
) -> None:
    """An agent key with ``scopes=(read, write)`` and ``approval_scopes=(post,)``:
    - executes ``book_settlement=False`` directly;
    - holds ``book_settlement=True`` (on term, year, and XML import) and
      ``reverse_settlement=True`` (on withdraw) on ``/godkjenning/`` with 202
      ``approval_pending``;
    - replays cleanly once the human approves, booking the settlement or reversal.
    """
    company = _create_company(client, email="mva-ask-post@example.no")
    cid = company["id"]
    _book(client, cid, "salg_hoy_sats", "12500.00", on=date(LAST_YEAR, 1, 15))
    _book(client, cid, "salg_hoy_sats", "12500.00", on=date(LAST_YEAR, 3, 15))
    _book(client, cid, "salg_hoy_sats", "12500.00", on=date(LAST_YEAR, 5, 15))

    ask_post = agent_header(client, cid, scopes=("read", "write"), approval_scopes=("post",))
    direct_post = agent_header(client, cid, scopes=("read", "write", "post"))

    # 1. termin/annet-program with book_settlement=True -> 202 approval_pending (not posted yet).
    held_term = client.post(
        f"/api/v1/companies/{cid}/mva/termin/annet-program",
        headers=ask_post,
        json={
            "aar": LAST_YEAR,
            "termin": 1,
            "filed_on": f"{LAST_YEAR}-04-10",
            "amount": "2500.00",
            "book_settlement": True,
        },
    )
    assert held_term.status_code == 202, held_term.text
    assert held_term.json()["code"] == "approval_pending"
    assert _vat_settled(client, cid) == Decimal("0.00")

    # Approve -> replays with effective scope "post" and books the settlement voucher!
    done_term = _approve(client, cid, held_term.json()["approval_id"])
    assert done_term["status"] == "done", done_term
    t1_filing = done_term["result"]
    assert t1_filing["settlement_voucher_id"] is not None
    assert t1_filing["settlement_voucher_no"] is not None
    assert _vat_settled(client, cid) == Decimal("2500.00")

    # 2. importer-xml with book_settlement=true -> 202 approval_pending, then replays with file!
    t2_xml = _sample_melding_xml(period_value="mars-april")
    held_xml = client.post(
        f"/api/v1/companies/{cid}/mva/importer-xml",
        headers=ask_post,
        params={"dry_run": "false", "book_settlement": "true"},
        files={"file": ("t2.xml", t2_xml, "application/xml")},
    )
    assert held_xml.status_code == 202, held_xml.text
    assert held_xml.json()["code"] == "approval_pending"
    done_xml = _approve(client, cid, held_xml.json()["approval_id"])
    assert done_xml["status"] == "done", done_xml
    assert done_xml["result"]["marked"] is True
    assert _vat_settled(client, cid) == Decimal("5000.00")

    # 3. aar/annet-program with book_settlement=True -> 202 approval_pending, then replays!
    held_year = client.post(
        f"/api/v1/companies/{cid}/mva/aar/annet-program",
        headers=ask_post,
        json={"aar": LAST_YEAR, "book_settlement": True},
    )
    assert held_year.status_code == 202, held_year.text
    assert held_year.json()["code"] == "approval_pending"
    done_year = _approve(client, cid, held_year.json()["approval_id"])
    assert done_year["status"] == "done", done_year
    assert _vat_settled(client, cid) == Decimal("7500.00")

    # 4. angre with reverse_settlement=True:
    #    - write-only key is refused 403 missing_scope;
    #    - ask_post key waits with 202 approval_pending and reverses once approved;
    #    - direct_post key reverses directly with 200.
    write_only = agent_header(client, cid, scopes=("read", "write"))
    refused_rev = client.post(
        f"/api/v1/companies/{cid}/mva/innsendinger/{t1_filing['id']}/angre",
        headers=write_only,
        json={"reverse_settlement": True},
    )
    assert refused_rev.status_code == 403, refused_rev.text
    assert refused_rev.json()["code"] == "missing_scope"

    held_rev = client.post(
        f"/api/v1/companies/{cid}/mva/innsendinger/{t1_filing['id']}/angre",
        headers=ask_post,
        json={"reverse_settlement": True},
    )
    assert held_rev.status_code == 202, held_rev.text
    assert held_rev.json()["code"] == "approval_pending"
    done_rev = _approve(client, cid, held_rev.json()["approval_id"])
    assert done_rev["status"] == "done", done_rev
    rev_result = done_rev["result"]
    assert rev_result["status"] == "opphevet"
    assert rev_result["had_settlement_voucher"] is True
    assert rev_result["settlement_reversed"] is True
    assert rev_result["reversal_voucher_id"] is not None
    assert rev_result["reversal_voucher_no"] is not None
    assert _vat_settled(client, cid) == Decimal("5000.00")

    # Direct post key can mark + book_settlement=True and withdraw + reverse_settlement=True in 200.
    direct_mark = client.post(
        f"/api/v1/companies/{cid}/mva/termin/annet-program",
        headers=direct_post,
        json={
            "aar": LAST_YEAR,
            "termin": 1,
            "filed_on": f"{LAST_YEAR}-04-10",
            "amount": "2500.00",
            "book_settlement": True,
        },
    )
    assert direct_mark.status_code == 200, direct_mark.text
    assert direct_mark.json()["settlement_voucher_id"] is not None
    assert _vat_settled(client, cid) == Decimal("7500.00")

    direct_undo = client.post(
        f"/api/v1/companies/{cid}/mva/innsendinger/{direct_mark.json()['id']}/angre",
        headers=direct_post,
        json={"reverse_settlement": True},
    )
    assert direct_undo.status_code == 200, direct_undo.text
    assert direct_undo.json()["settlement_reversed"] is True
    assert _vat_settled(client, cid) == Decimal("5000.00")


# --- Item 14: Settlement-aware withdrawal & optional reversal --------------------


def test_withdraw_elsewhere_reports_settlement_and_optionally_reverses_it(
    client: TestClient,
) -> None:
    """Undoing «Sendt fra et annet program» reports whether a settlement voucher
    exists, optionally reverses it cleanly so 2740 and re-settlement stay
    accurate, and respects closed financial years.
    """
    company = _create_company(client, email="mva-withdraw-settle@example.no")
    cid = company["id"]
    _book(client, cid, "salg_hoy_sats", "25000.00", on=date(LAST_YEAR, 1, 20))
    _book(client, cid, "salg_hoy_sats", "12500.00", on=date(LAST_YEAR, 3, 20))

    # 1. Mark T1 with book_settlement=True -> settlement voucher booked on 2740 (5 000 kr).
    m1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/termin/annet-program",
        json={
            "aar": LAST_YEAR,
            "termin": 1,
            "filed_on": f"{LAST_YEAR}-04-08",
            "amount": "5000.00",
            "book_settlement": True,
        },
    )
    assert m1.status_code == 200, m1.text
    f1 = m1.json()
    assert f1["settlement_voucher_id"] is not None
    assert f1["settlement_voucher_no"] is not None
    assert f1["settlement_reversed"] is False

    # Undo WITHOUT reverse_settlement (default empty body): keeps voucher on 2740 and reports it!
    u1 = write(client, "POST", f"/api/v1/companies/{cid}/mva/innsendinger/{f1['id']}/angre")
    assert u1.status_code == 200, u1.text
    u1_body = u1.json()
    assert u1_body["status"] == "opphevet"
    assert u1_body["had_settlement_voucher"] is True
    assert u1_body["settlement_voucher_no"] == f1["settlement_voucher_no"]
    assert u1_body["settlement_reversed"] is False
    assert u1_body["reversal_voucher_id"] is None
    assert _vat_settled(client, cid) == Decimal("5000.00")

    # 2. Mark T2 with book_settlement=True -> 2 500 kr settled (total 7 500 kr on 2740).
    m2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/termin/annet-program",
        json={
            "aar": LAST_YEAR,
            "termin": 2,
            "filed_on": f"{LAST_YEAR}-06-08",
            "amount": "2500.00",
            "book_settlement": True,
        },
    )
    assert m2.status_code == 200, m2.text
    f2 = m2.json()
    assert _vat_settled(client, cid) == Decimal("7500.00")

    # Undo T2 WITH reverse_settlement=True -> mirror reversal posted, 2740 drops back to 5 000 kr!
    u2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/innsendinger/{f2['id']}/angre",
        json={"reverse_settlement": True},
    )
    assert u2.status_code == 200, u2.text
    u2_body = u2.json()
    assert u2_body["status"] == "opphevet"
    assert u2_body["had_settlement_voucher"] is True
    assert u2_body["settlement_voucher_no"] == f2["settlement_voucher_no"]
    assert u2_body["settlement_reversed"] is True
    assert u2_body["reversal_voucher_id"] is not None
    assert u2_body["reversal_voucher_no"] is not None
    assert _vat_settled(client, cid) == Decimal("5000.00")

    # Re-marking T2 with book_settlement=True settles the FULL 2 500 kr cleanly again
    # (confirming that the reversed settlement no longer counts as already settled).
    m2_again = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/termin/annet-program",
        json={
            "aar": LAST_YEAR,
            "termin": 2,
            "filed_on": f"{LAST_YEAR}-06-08",
            "amount": "2500.00",
            "book_settlement": True,
        },
    )
    assert m2_again.status_code == 200, m2_again.text
    assert m2_again.json()["settlement_voucher_id"] is not None
    assert m2_again.json()["settlement_voucher_id"] != f2["settlement_voucher_id"]
    assert _vat_settled(client, cid) == Decimal("7500.00")

    # 3. Mark T3 WITHOUT settlement -> withdraw reports had_settlement_voucher=False.
    m3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/termin/annet-program",
        json={
            "aar": LAST_YEAR,
            "termin": 3,
            "filed_on": f"{LAST_YEAR}-08-31",
            "amount": "0.00",
            "book_settlement": False,
        },
    )
    assert m3.status_code == 200, m3.text
    u3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/innsendinger/{m3.json()['id']}/angre",
        json={"reverse_settlement": True},
    )
    assert u3.status_code == 200, u3.text
    assert u3.json()["had_settlement_voucher"] is False
    assert u3.json()["settlement_reversed"] is False
    assert u3.json()["reversal_voucher_id"] is None

    # 4. Closing the year blocks reverse_settlement=True with 409 closed_financial_year,
    #    while reverse_settlement=False still withdraws the mark.
    _lock_financial_year(client, cid, LAST_YEAR)

    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/innsendinger/{m2_again.json()['id']}/angre",
        json={"reverse_settlement": True},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "closed_financial_year"

    allowed_no_rev = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/innsendinger/{m2_again.json()['id']}/angre",
        json={"reverse_settlement": False},
    )
    assert allowed_no_rev.status_code == 200, allowed_no_rev.text
    assert allowed_no_rev.json()["had_settlement_voucher"] is True
    assert allowed_no_rev.json()["settlement_reversed"] is False
