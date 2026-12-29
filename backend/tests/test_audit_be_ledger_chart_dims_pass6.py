"""Regression tests for pass-6 audit of be-ledger-chart-dims."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.core.error_messages_en import translate_error_detail
from myntos.domain.kontohjelp import context_for_route, normalize_route
from myntos.domain.ledger import dimensions, kontoplan, vatstatus
from myntos.domain.ledger.chart import (
    DIVIDEND_DISPOSITION_ACCOUNT,
    DIVIDEND_PAYABLE_ACCOUNT,
    IMPORT_JOURNAL_DESCRIPTION,
    IMPORT_JOURNAL_ID,
    IMPORT_JOURNAL_TYPE,
    LAAN_JOURNAL_DESCRIPTION,
    LAAN_JOURNAL_ID,
    LAAN_JOURNAL_TYPE,
)
from myntos.domain.ledger.models import Account, Company, Journal, Transaction, TransactionLine
from myntos.domain.mva.codes import Meldingskategori
from tests.conftest import write
from tests.test_cashflow_api import THIS_YEAR, signed_in_company
from tests.test_kontoplan import in_app
from tests.test_landbruk import farm_company


def test_dimension_result_excludes_dividend_and_imported_88xx_89xx_dispositions(
    client: TestClient,
) -> None:
    """88xx/89xx profit dispositions in LAAN or IMPORT never reduce dimension result totals."""
    company = signed_in_company(client)
    cid = int(company["id"])

    # Set up one department and post 10 000 kr net revenue + 2 000 kr net cost -> 8 000 kr profit.
    dim_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner",
        json={"code": "AVDELING", "description": "Avdeling"},
    )
    assert dim_resp.status_code == 201, dim_resp.text
    dim_id = int(dim_resp.json()[0]["id"])
    val_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/verdier",
        json={"value": "10", "description": "Drift"},
    )
    assert val_resp.status_code == 201, val_resp.text
    val_id = int(val_resp.json()[0]["values"][0]["id"])

    sale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": f"{THIS_YEAR}-03-10",
            "gross_amount": "12500.00",
            "description": "Salg",
            "payment_method": "bank",
            "dimension_value_ids": [val_id],
        },
    )
    assert sale.status_code == 201, sale.text
    cost = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "kontorrekvisita",
            "occurred_on": f"{THIS_YEAR}-03-15",
            "gross_amount": "2500.00",
            "description": "Kontor",
            "payment_method": "bank",
            "dimension_value_ids": [val_id],
        },
    )
    assert cost.status_code == 201, cost.text

    # 1. Post an AS dividend provision (Dr 8920 / Cr 2800) in journal LAAN, and
    # 2. Post an imported year-end disposition (Dr 8960 / Cr 2050) in journal IMPORT.
    # Neither is in AVS, yet both are NS 4102 equity dispositions (88xx/89xx) and must not
    # appear as costs or zero out the year's dimension result.
    async def _post_dispositions(session: AsyncSession) -> None:
        comp = await session.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        acc_8920 = await kontoplan.ensure_seeded_account(
            session, company=comp, number=DIVIDEND_DISPOSITION_ACCOUNT
        )
        acc_2800 = await kontoplan.ensure_seeded_account(
            session, company=comp, number=DIVIDEND_PAYABLE_ACCOUNT
        )
        acc_8960 = await session.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "8960")
        )
        acc_2050 = await session.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "2050")
        )
        assert acc_8960 is not None and acc_2050 is not None

        laan_journal = Journal(
            company_id=cid,
            journal_id=LAAN_JOURNAL_ID,
            description=LAAN_JOURNAL_DESCRIPTION,
            journal_type=LAAN_JOURNAL_TYPE,
        )
        import_journal = Journal(
            company_id=cid,
            journal_id=IMPORT_JOURNAL_ID,
            description=IMPORT_JOURNAL_DESCRIPTION,
            journal_type=IMPORT_JOURNAL_TYPE,
        )
        session.add_all([laan_journal, import_journal])
        await session.flush()

        tx_div = Transaction(
            journal_id=laan_journal.id,
            transaction_id="1",
            financial_year=THIS_YEAR,
            period=12,
            transaction_date=date(THIS_YEAR, 12, 31),
            gl_posting_date=date(THIS_YEAR, 12, 31),
            description="Avsatt utbytte",
            voucher_type="utbytte_avsetning",
            posted_at=utc_now(),
            lines=[
                TransactionLine(
                    record_id="1",
                    account_id=acc_8920.id,
                    description="Avsatt utbytte",
                    debit=Decimal("5000.00"),
                    credit=Decimal("0.00"),
                ),
                TransactionLine(
                    record_id="2",
                    account_id=acc_2800.id,
                    description="Avsatt utbytte",
                    debit=Decimal("0.00"),
                    credit=Decimal("5000.00"),
                ),
            ],
        )
        tx_imp = Transaction(
            journal_id=import_journal.id,
            transaction_id="1",
            financial_year=THIS_YEAR,
            period=12,
            transaction_date=date(THIS_YEAR, 12, 31),
            gl_posting_date=date(THIS_YEAR, 12, 31),
            description="Importert resultatdisponering",
            voucher_type="importert",
            posted_at=utc_now(),
            lines=[
                TransactionLine(
                    record_id="1",
                    account_id=acc_8960.id,
                    description="Overføring annen egenkapital",
                    debit=Decimal("3000.00"),
                    credit=Decimal("0.00"),
                ),
                TransactionLine(
                    record_id="2",
                    account_id=acc_2050.id,
                    description="Overføring annen egenkapital",
                    debit=Decimal("0.00"),
                    credit=Decimal("3000.00"),
                ),
            ],
        )
        session.add_all([tx_div, tx_imp])

    in_app(client, _post_dispositions)

    result_resp = client.get(
        f"/api/v1/companies/{cid}/dimensjoner/{dim_id}/resultat?aar={THIS_YEAR}"
    )
    assert result_resp.status_code == 200, result_resp.text
    body = result_resp.json()
    assert body["rows"][0]["total"] == {
        "income": "10000.00",
        "costs": "2000.00",
        "result": "8000.00",
    }
    assert body["unallocated"]["total"] == {
        "income": "0.00",
        "costs": "0.00",
        "result": "0.00",
    }
    assert body["total"]["total"] == {
        "income": "10000.00",
        "costs": "2000.00",
        "result": "8000.00",
    }


def test_add_suggested_truncates_oversized_unknown_codes_in_error_detail(
    client: TestClient,
) -> None:
    """Unknown NIBIO codes in add_suggested stay domain 422 with bounded error detail."""
    company = farm_company(client)
    cid = int(company["id"])
    enabled = write(client, "PUT", f"/api/v1/companies/{cid}/landbruk", json={"enabled": True})
    assert enabled.status_code == 200, enabled.text

    huge_code = "X" * 500
    resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/dimensjoner/forslag",
        json={"kind": "DRIFTSGR", "codes": [huge_code]},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "invalid_dimension"
    assert len(resp.json()["detail"]) < 120


def test_delete_dimension_and_value_reject_out_of_range_ids_cleanly(client: TestClient) -> None:
    """Out-of-range int32 IDs fail cleanly with 404 before locking."""
    company = signed_in_company(client)
    cid = int(company["id"])
    huge = dimensions._MAX_PG_INT32 + 99

    for url in (
        f"/api/v1/companies/{cid}/dimensjoner/{huge}",
        f"/api/v1/companies/{cid}/dimensjoner/0",
        f"/api/v1/companies/{cid}/dimensjonsverdier/{huge}",
        f"/api/v1/companies/{cid}/dimensjonsverdier/-1",
    ):
        resp = write(client, "DELETE", url)
        assert resp.status_code == 404, f"{url}: {resp.status_code} {resp.text}"
        assert resp.json()["code"] == "dimension_not_found"


def test_vatstatus_code_refusal_reason_for_omvendt_avgiftsplikt_and_inverted_window() -> None:
    """Code 6 refusal never suggests reclassifying to code 6 when no ordinary return exists."""
    omvendt = cast(
        Company,
        SimpleNamespace(
            orgnr="999888777",
            vat_registered=True,
            vat_registered_from=date(2026, 10, 15),
            vat_registered_until=None,
            vat_period_type="to_maaneder",
            vat_category=Meldingskategori.OMVENDT_AVGIFTSPLIKT.value,
        ),
    )
    day_in_first_termin = date(2026, 10, 1)
    assert vatstatus.is_pre_registration_in_first_termin(omvendt, day_in_first_termin) is False
    allowed = vatstatus.allowed_tax_codes_on(omvendt, day_in_first_termin)
    assert allowed is not None and "6" not in allowed
    reason = vatstatus.code_refusal_reason(omvendt, "6", day_in_first_termin)
    assert "alminnelig mva-melding" in reason
    assert "omposter til kode 6" not in reason
    # Ensure existing EN error translation covers the returned message cleanly.
    en_reason = translate_error_detail("tax_code_not_allowed", reason, language="en")
    assert en_reason != reason
    assert "ordinary VAT return" in en_reason

    inverted = cast(
        Company,
        SimpleNamespace(
            orgnr="999888777",
            vat_registered=False,
            vat_registered_from=date(2026, 10, 15),
            vat_registered_until=date(2026, 9, 30),
            vat_period_type="to_maaneder",
            vat_category=Meldingskategori.ALMINNELIG.value,
        ),
    )
    assert vatstatus.is_pre_registration_in_first_termin(inverted, day_in_first_termin) is False
    inv_reason = vatstatus.code_refusal_reason(inverted, "6", day_in_first_termin)
    assert "alminnelig mva-melding" in inv_reason
    assert "omposter til kode 6" not in inv_reason

    # Ordinary alminnelig company on an earlier termin still keeps its specific guidance.
    ordinary = cast(
        Company,
        SimpleNamespace(
            orgnr="999888777",
            vat_registered=True,
            vat_registered_from=date(2026, 10, 15),
            vat_registered_until=None,
            vat_period_type="to_maaneder",
            vat_category=Meldingskategori.ALMINNELIG.value,
        ),
    )
    earlier_day = date(2026, 8, 1)
    ord_reason = vatstatus.code_refusal_reason(ordinary, "6", earlier_day)
    assert "omposter til kode 6" in ord_reason


def test_kontohjelp_normalize_route_collapses_duplicate_slashes_and_case(
    client: TestClient,
) -> None:
    """Duplicate slashes and uppercase route inputs resolve to the matching page help bundle."""
    assert normalize_route("/faktura//") == "/faktura/"
    assert normalize_route("///faktura///") == "/faktura/"
    assert normalize_route("/Faktura/?tab=utkast#top") == "/faktura/"
    assert normalize_route("///") == "/"

    for raw_route in ("/faktura//", "///faktura", "/Faktura/", "/FAKTURA//under/"):
        bundle = context_for_route(raw_route)
        assert bundle.matched_route == "/faktura/", f"{raw_route!r} -> {bundle.matched_route!r}"

    resp = client.get("/api/v1/kontohjelp", params={"side": "/Faktura//"})
    assert resp.status_code == 200, resp.text
    rc: dict[str, Any] = resp.json()["route_context"]
    assert rc["route"] == "/faktura/"
    assert rc["matched_route"] == "/faktura/"
