"""Regression tests for Dec 23 filings, FX revaluation & statutory rate items:
#5 FX revaluation (supplier/customer + 1 Jan reversal), #9a/#9c yearly rates,
#15 filing crash safety (all 8 post-commit rollback paths), #16 Skattemelding
staleness & duplicate guard, #17 late-posted MVA settlement, #22d årsregnskap
fixed-assets note, and Section 7 filings (årsregnskap receipt retry, RF-1086).
Operational accounting tests (#18, #22a, #22c, loans, accruals, klienter N+1)
live in ``tests/test_accounting_ops_regressions.py``.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.aarsregnskap import service as aarsregnskap_service
from myntos.aksjonaer import service as aksjonaer_service
from myntos.aksjonaer.models import AksjonaerFiling, AksjonaerFilingStatus
from myntos.api.v1 import aarsregnskap as aarsregnskap_api
from myntos.api.v1 import mva as mva_api
from myntos.api.v1.skattemelding import submission as skatt_submission
from myntos.core.clock import utc_now
from myntos.domain.anlegg.models import (
    FixedAsset,
    FixedAssetAccountingEvent,
    FixedAssetOpening,
)
from myntos.domain.kontohjelp.catalogue import SCENARIOS
from myntos.domain.ledger.chart import (
    OUTPUT_VAT_ACCOUNT,
    SETTLEMENT_VOUCHER_TYPE,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.models import Account, Company, Journal, Transaction, TransactionLine
from myntos.domain.leverandor import revaluation as reval_module
from myntos.domain.mva import settlement as mva_settlement
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.integrations.altinn.instances import AltinnInstanceError, InstanceRef
from myntos.integrations.skatteetaten import aksjonaer as ske_aksjonaer
from myntos.skattemelding import codes as skatt_codes
from tests.conftest import register, write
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
    _as_company as _rf1086_as_company,
)
from tests.test_aksjonaer_api import (
    _configure_altinn_and_ske,
    _seed_register,
)
from tests.test_kontoplan import in_app
from tests.test_leverandor_fx import (
    _create_party,
    _stub_norges_bank,
)
from tests.test_leverandor_fx import (
    _setup_company as _fx_company,
)
from tests.test_mva_api import (
    LAST_YEAR,
    Skatteetaten,
    book,
    books,
    check,
    send,
)
from tests.test_mva_api import (
    skatteetaten as mva_skatteetaten,  # noqa: F401
)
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

PRIOR_YEAR = date.today().year - 1


def _trial_balance_map(
    client: TestClient, cid: int, *, start: date, end: date
) -> dict[str, dict[str, Any]]:
    res = client.get(
        f"/api/v1/companies/{cid}/regnskap/saldobalanse",
        params={"fra": start.isoformat(), "til": end.isoformat()},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["totals"]["balanced"] is True
    return {row["account_number"]: row for row in body["rows"]}


def _valid_orgnr(seq: int) -> str:
    """Return the ``seq``-th deterministic valid Mod-11 Norwegian 9-digit orgnr (unique per seq)."""
    weights = (3, 2, 7, 6, 5, 4, 3, 2)
    found = 0
    n = 910_000_10
    while True:
        digits = f"{n:08d}"
        rem = sum(int(d) * w for d, w in zip(digits, weights, strict=True)) % 11
        check_digit = 0 if rem == 0 else 11 - rem
        if check_digit != 10:
            if found == seq:
                return f"{digits}{check_digit}"
            found += 1
        n += 1


# --- #5: Year-end FX revaluation (no double-counting & 1 Jan reversal) -------------


def test_revaluation_supplier_no_double_count_and_jan1_reversal(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EUR 1,000 bill @ 11 -> revalued 2025-12-31 @ 12 -> reversed 2026-01-01 -> paid @ 12.

    2025 keeps 1,000 kr FX loss; 2026 has 0 net FX effect and 0.00 left on 2400;
    re-running revaluation never stacks a second full delta.
    """
    _stub_norges_bank(monkeypatch, {"EUR": (date(2025, 12, 31), Decimal("12.00"))})
    company = _fx_company(client, email="fx-sup5@example.no", year=2025)
    cid = company["id"]
    supplier = _create_party(client, cid, party_type="leverandor", name="Nordic GmbH")

    # Book EUR 1,000.00 supplier bill @ 11.00 = 11,000.00 NOK on 2025-12-01.
    bill_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer",
        json={
            "party_id": supplier["id"],
            "invoice_number": "EUR-2025-001",
            "invoice_date": "2025-12-01",
            "due_date": "2026-01-15",
            "currency": "EUR",
            "exchange_rate": "11.000000",
            "type_code": "datakostnad",
            "gross_amount": "1000.00",
            "tax_code": "0",
        },
    )
    assert bill_res.status_code == 201, bill_res.text
    bill = bill_res.json()

    # Revalue on 2025-12-31 @ 12.00 -> unrealized FX loss 1,000.00 NOK.
    reval_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        json={"as_of_date": "2025-12-31", "rates": {"EUR": "12.00"}},
    )
    assert reval_res.status_code == 201, reval_res.text
    reval = reval_res.json()
    assert reval["total_unrealized_loss"] == "1000.00"
    assert reval["total_unrealized_gain"] == "0.00"
    reval_voucher_id = reval["voucher_id"]

    # Re-previewing on 2025-12-31 @ 12.00 sees carrying_nok == 12,000 -> 0 delta (no doubling!).
    prev_same = client.get(
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        params={"as_of_date": "2025-12-31", "rates": "EUR:12.00"},
    )
    assert prev_same.status_code == 200, prev_same.text
    same_body = prev_same.json()
    assert same_body["items"][0]["carrying_nok"] == "12000.00"
    assert same_body["items"][0]["fx_difference"] == "0.00"
    assert same_body["lines"] == []

    # Re-previewing on 2026-01-02 @ 12.50 without reversing 2025 only proposes incremental 500
    # (NOT 1,500!) AND warns about the unreversed prior-year revaluation.
    _stub_norges_bank(monkeypatch, {"EUR": (date(2026, 1, 2), Decimal("12.50"))})
    prev_next = client.get(
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        params={"as_of_date": "2026-01-02"},
    )
    assert prev_next.status_code == 200, prev_next.text
    next_body = prev_next.json()
    assert next_body["items"][0]["carrying_nok"] == "12000.00"
    assert next_body["items"][0]["fx_difference"] == "-500.00"
    assert next_body["total_unrealized_loss"] == "500.00"
    assert any("1. januar" in w for w in next_body["warnings"])

    # Close 2025; reversing via reverse_fx_revaluation still succeeds because it defaults
    # to 2026-01-01 rather than the locked 2025-12-31 date!
    close_2025 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/arsavslutning",
        json={"aar": 2025, "skattekostnad": "0.00", "bekreftet": True},
    )
    assert close_2025.status_code == 201, close_2025.text

    rev_info: dict[str, Any] = {}

    async def _reverse_on_jan1(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        rev = await reval_module.reverse_fx_revaluation(db, company=co, voucher_id=reval_voucher_id)
        rev_info["date"] = rev.gl_posting_date
        rev_info["year"] = rev.financial_year

    in_app(client, _reverse_on_jan1)
    assert rev_info == {"date": date(2026, 1, 1), "year": 2026}

    # Pay EUR 1,000.00 on 2026-01-15 @ 12.00 (= 12,000.00 NOK).
    pay_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfakturaer/{bill['id']}/betalinger",
        json={
            "paid_on": "2026-01-15",
            "amount": "1000.00",
            "payment_method": "bank",
            "payment_exchange_rate": "12.00",
        },
    )
    assert pay_res.status_code == 201, pay_res.text

    # In 2026: 1,000 reversal credit on 8160 cancels 1,000 realized payment debit on 8160 -> 0 net!
    # And 2400 has 0.00 closing balance!
    tb_2026 = _trial_balance_map(client, cid, start=date(2026, 1, 1), end=date(2026, 12, 31))
    assert Decimal(tb_2026.get("2400", {}).get("closing_balance", "0.00")) == Decimal("0.00")
    loss_2026 = Decimal(tb_2026.get("8160", {}).get("period_debit", "0.00")) - Decimal(
        tb_2026.get("8160", {}).get("period_credit", "0.00")
    )
    gain_2026 = Decimal(tb_2026.get("8060", {}).get("period_credit", "0.00")) - Decimal(
        tb_2026.get("8060", {}).get("period_debit", "0.00")
    )
    assert loss_2026 - gain_2026 == Decimal("0.00")

    residuals: list[Any] = []

    async def _check_residuals(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        residuals.extend(
            await reval_module.unreversed_revaluation_residuals(
                db, company=co, as_of_date=date(2026, 12, 31)
            )
        )

    in_app(client, _check_residuals)
    assert residuals == []


def test_revaluation_customer_no_double_count_and_unreversed_residual_detection(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Customer 1500 FX revaluation never double-counts and flags unreversed residuals."""
    _stub_norges_bank(monkeypatch, {"EUR": (date(2025, 12, 31), Decimal("12.00"))})
    company = _fx_company(client, email="fx-cust5@example.no", orgnr="910000012", year=2025)
    cid = company["id"]
    customer = _create_party(client, cid, party_type="kunde", name="Berlin Buyer GmbH")

    draft = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura",
        json={
            "party_id": customer["id"],
            "delivery_date": "2025-12-01",
            "delivery_place": "Berlin",
            "due_date": "2026-01-15",
            "currency_code": "EUR",
            "exchange_rate": "11.000000",
            "exchange_rate_date": "2025-12-01",
            "lines": [
                {
                    "description": "Consulting export",
                    "quantity": "1",
                    "unit_price": "1000.00",
                    "tax_code": "52",
                }
            ],
        },
    )
    assert draft.status_code == 201, draft.text
    issued = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{draft.json()['id']}/utsted",
        json={"issue_date": "2025-12-01"},
    )
    assert issued.status_code == 201, issued.text
    inv_id = issued.json()["id"]

    # Revalue on 2025-12-31 @ 12.00 -> unrealized FX gain 1,000.00 on 1500 / 8060.
    reval = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        json={"as_of_date": "2025-12-31", "rates": {"EUR": "12.00"}},
    )
    assert reval.status_code == 201, reval.text
    assert reval.json()["total_unrealized_gain"] == "1000.00"
    reval_voucher_id = reval.json()["voucher_id"]

    # Re-preview on 2026-01-05 @ 12.00 without reversing -> carrying is 12,000, delta 0.00.
    prev = client.get(
        f"/api/v1/companies/{cid}/leverandorfaktura/valutavurdering",
        params={"as_of_date": "2026-01-05", "rates": "EUR:12.00"},
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["items"][0]["carrying_nok"] == "12000.00"
    assert prev.json()["items"][0]["fx_difference"] == "0.00"

    # Pay invoice in 2026 WITHOUT reversing the 2025 revaluation -> residual 1,000 on 1500!
    paid = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/faktura/{inv_id}/innbetalinger",
        json={
            "paid_on": "2026-01-15",
            "paid_nok": "12000.00",
            "settled_foreign_amount": "1000.00",
            "payment_method": "bank",
        },
    )
    assert paid.status_code == 201, paid.text

    residuals_before: list[reval_module.FxRevaluationResidual] = []
    residuals_after: list[reval_module.FxRevaluationResidual] = []

    async def _detect_and_clear(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        residuals_before.extend(
            await reval_module.unreversed_revaluation_residuals(
                db, company=co, as_of_date=date(2026, 12, 31)
            )
        )
        await reval_module.reverse_fx_revaluation(db, company=co, voucher_id=reval_voucher_id)
        residuals_after.extend(
            await reval_module.unreversed_revaluation_residuals(
                db, company=co, as_of_date=date(2026, 12, 31)
            )
        )

    in_app(client, _detect_and_clear)
    assert len(residuals_before) == 1
    assert residuals_before[0].account_number == "1500"
    assert residuals_before[0].residual_nok == Decimal("1000.00")
    assert residuals_after == []


# --- #9a & #9c: Provisional 2026 skjermingsrente & 2027 client meals limit ---------


def test_skjermingsrente_provisional_2026_and_kontohjelp_2027_bevertning(
    client: TestClient,
) -> None:
    """2026 shielding rate is flagged provisional in ENK skattemelding; bevertning lists 608 kr."""
    rate_2025, prov_2025 = skatt_codes.skjermingsrente_info(2025)
    rate_2026, prov_2026 = skatt_codes.skjermingsrente_info(2026)
    assert rate_2025 > Decimal("0")
    assert prov_2025 is False
    assert rate_2026 > Decimal("0")
    assert prov_2026 is True

    session = register(client, "enk-skjerming@example.no")
    org_id = session["memberships"][0]["organization_id"]
    co_res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": _valid_orgnr(1),
            "name": "Ola Konsulent ENK",
            "first_financial_year": 2026,
            "organisation_form": "ENK",
            "vat_registered": False,
        },
    )
    assert co_res.status_code == 201, co_res.text
    cid = co_res.json()["id"]

    # Book simple revenue so ENK personinntekt is computed.
    sale = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/cashflow",
        json={
            "type_code": "salg_hoy_sats",
            "occurred_on": "2026-06-10",
            "gross_amount": "200000.00",
            "description": "Honorar",
            "payment_method": "bank",
        },
    )
    assert sale.status_code == 201, sale.text

    skatt_res = client.get(f"/api/v1/companies/{cid}/skattemelding", params={"aar": 2026})
    assert skatt_res.status_code == 200, skatt_res.text
    body = skatt_res.json()
    assert body["personinntekt"]["skjermingsrente_foreloepig"] is True
    finding = next((f for f in body["findings"] if f["code"] == "skjermingsrente_foreloepig"), None)
    assert finding is not None
    assert finding["severity"] == "merknad"
    assert "foreløpig" in finding["message"].lower()
    assert "\u2014" not in finding["message"]

    # #9c: Kontohjelp representasjon-kundemiddag mentions both 592 kr (2026) and 608 kr (2027).
    meal = next(s for s in SCENARIOS if s.id == "representasjon-kundemiddag")
    assert "608" in meal.keywords
    assert "592 kr" in meal.summary
    assert "608 kr" in meal.summary
    assert "2027" in meal.summary
    assert "\u2014" not in meal.summary


# --- #15: Post-commit rollback crash safety (all 8 places) -------------------------


def test_mva_locked_year_settlement_failure_partial_success_and_recovery(
    client: TestClient,
    mva_skatteetaten: Skatteetaten,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Places 1 & 2 (mva_filing.py:326, :342): locked-period settlement failure & feedback
    rollback never raise MissingGreenlet; unlocking lets /tilbakemelding post 2740 settlement.
    """
    company = books(client)
    cid = company["id"]
    book(client, cid, "salg_hoy_sats", "12500.00")
    filing = check(client, cid).json()

    # Lock Feb (term 1 closing date) right after validation so settlement fails with LedgerError.
    lock_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas",
        json={"aar": LAST_YEAR, "maaned": 2},
    )
    assert lock_res.status_code == 200, lock_res.text

    # Also force client.feedback to raise so BOTH rollback blocks (lines 326 & 342) execute!
    real_client = mva_api._client()
    orig_feedback = real_client.feedback

    async def failing_feedback(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("transient feedback outage")

    monkeypatch.setattr(real_client, "feedback", failing_feedback)
    monkeypatch.setattr(mva_api, "_client", lambda: real_client)

    sent = send(client, cid, filing)
    assert sent.status_code == 200, sent.text
    sent_body = sent.json()
    assert sent_body["status"] == "sendt"
    assert sent_body["altinn_instance_id"] is not None
    assert sent_body["settlement_voucher_id"] is None
    assert sent_body["error"] is not None
    assert "Altinn" in sent_body["error"]
    assert "2740" in sent_body["error"]
    assert "\u2014" not in sent_body["error"]

    # Unlock February and restore real feedback -> /tilbakemelding posts the missing 2740
    # settlement, clears error, and fetches the receipt cleanly!
    unlock_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/periodelas/laas-opp",
        json={"aar": LAST_YEAR, "maaned": 2, "begrunnelse": "Låser opp for å bokføre MVA-oppgjør."},
    )
    assert unlock_res.status_code == 200, unlock_res.text
    monkeypatch.setattr(real_client, "feedback", orig_feedback)

    fb = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/mva/innsendinger/{filing['id']}/tilbakemelding",
    )
    assert fb.status_code == 200, fb.text
    fb_body = fb.json()
    assert fb_body["status"] == "mottatt"
    assert fb_body["settlement_voucher_id"] is not None
    assert fb_body["error"] is None


def test_skattemelding_post_commit_feedback_rollback_no_crash(
    client: TestClient,
    database_url: str,
    skatt_skatteetaten: SkattemeldingSkatteetaten,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Place 3 (skattemelding/submission.py:318): rollback after commit never crashes."""
    company = skatt_books(client, database_url)
    checked = skatt_check(client, company["id"])
    assert checked.status_code == 200, checked.text

    async def crashing_store(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("simulated storage error after commit")

    monkeypatch.setattr(skatt_submission, "_store_answer", crashing_store)
    res = skatt_send(client, company["id"], checked.json())
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "sendt"
    assert res.json()["altinn_instance_id"] is not None


def test_aarsregnskap_systembruker_sign_and_status_rollback_paths_no_crash(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Places 4, 6, 7 (prepare_submit.py:263, signing_archive.py:187/:285)."""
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
    _stub_brreg_altinn(monkeypatch)

    async def crashing_archive(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("simulated archive outage")

    monkeypatch.setattr(aarsregnskap_service, "archive_document", crashing_archive)

    # Place 4: systembruker /klargjor rollback after commit.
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
    filing_id = prep.json()["id"]
    assert prep.json()["status"] == "laast"

    # Place 6: /signer rollback after commit.
    signed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{filing_id}/signer",
        json={"bekreftet": True},
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["status"] == "signert"

    # Place 7: /status rollback after commit.
    polled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{filing_id}/status",
    )
    assert polled.status_code == 200, polled.text
    assert polled.json()["status"] == "signert"


def test_aarsregnskap_idporten_send_rollback_path_no_crash(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Place 5 (prepare_submit.py:531): ID-porten /send rollback after commit never crashes."""
    company = _create_closed_as(client, year=2025)
    cid = company["id"]
    _enable_brreg_env(monkeypatch)
    write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/aarsregnskap",
        json={
            "aar": 2025,
            "approval_date": "2026-05-15",
            "confirming_representative": "Ola Nordmann",
        },
    )
    _stub_brreg_altinn(monkeypatch)

    async def crashing_archive(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("simulated archive outage")

    monkeypatch.setattr(aarsregnskap_service, "archive_document", crashing_archive)
    direct = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/send",
        json={
            "aar": 2025,
            "aarsresultat": 156000,
            "sum_eiendeler": 230000,
            "bekreftet": True,
            "signer_direkte": True,
        },
    )
    assert direct.status_code == 200, direct.text
    assert direct.json()["status"] == "signert"


def test_aksjonaer_post_commit_archive_rollback_no_crash(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Place 8 (aksjonaer/filing.py:320): archive failure after bekreft never crashes."""
    _configure_altinn_and_ske(monkeypatch)
    company = _rf1086_as_company(client)
    cid = company["id"]
    sc_id, _, _ = _seed_register(client, cid, year=PRIOR_YEAR)
    _approve_rf1086_sysuser(client, cid, monkeypatch)

    hoved_uuid = str(uuid.uuid4())

    def ske_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(f"/{PRIOR_YEAR}/1086H"):
            return httpx.Response(200, json={"hovedskjemaId": hoved_uuid})
        if request.url.path.endswith(f"/{PRIOR_YEAR}/{hoved_uuid}/1086U"):
            return httpx.Response(200, content=b"")
        if request.url.path.endswith(f"/{PRIOR_YEAR}/{hoved_uuid}/bekreft"):
            return httpx.Response(
                200,
                json={
                    "oppgavegiversLeveranseReferanse": "SKE-PLACE8-REF",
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

    async def crashing_store(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("archive failure after bekreft")

    monkeypatch.setattr(aksjonaer_service, "store_filing_document", crashing_store)
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": PRIOR_YEAR, "share_class_id": sc_id, "bekreftet": True},
    )
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "bekreftet"
    assert res.json()["leveranse_referanse"] == "SKE-PLACE8-REF"


# --- #16: Skattemelding carried-forward loss staleness & duplicate return guard ----


def test_skattemelding_fremfoert_underskudd_staleness_and_duplicate_guard(
    client: TestClient,
    database_url: str,
    skatt_skatteetaten: SkattemeldingSkatteetaten,  # noqa: F811
) -> None:
    """Editing fremfoert_underskudd invalidates validation; duplicate requires erstatning=True."""
    company = skatt_books(client, database_url)
    cid = company["id"]
    year = PRIOR_YEAR

    # 1. Set fremfoert_underskudd = 5000 and validate.
    put1 = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/skattemelding/fjoraret",
        json={"aar": year, "fremfoert_underskudd": "5000.00"},
    )
    assert put1.status_code == 200, put1.text
    v1 = skatt_check(client, cid)
    assert v1.status_code == 200, v1.text
    filing1 = v1.json()
    ov_before = client.get(f"/api/v1/companies/{cid}/skattemelding", params={"aar": year}).json()
    assert (
        next(f for f in ov_before["filings"] if f["id"] == filing1["id"])["matches_books"] is True
    )

    # 2. Correct fremfoert_underskudd from 5000 -> 1000: old validation becomes stale!
    put2 = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/skattemelding/fjoraret",
        json={"aar": year, "fremfoert_underskudd": "1000.00"},
    )
    assert put2.status_code == 200, put2.text

    overview = client.get(f"/api/v1/companies/{cid}/skattemelding", params={"aar": year}).json()
    matched = next(f for f in overview["filings"] if f["id"] == filing1["id"])
    assert matched["matches_books"] is False

    # Sending the stale filing MUST be refused with 409 skattemelding_changed!
    stale_send = skatt_send(client, cid, filing1)
    assert stale_send.status_code == 409, stale_send.text
    assert stale_send.json()["code"] == "skattemelding_changed"

    # 3. Re-validate with updated 1000 loss and submit -> succeeds.
    v2 = skatt_check(client, cid)
    assert v2.status_code == 200, v2.text
    sent1 = skatt_send(client, cid, v2.json())
    assert sent1.status_code == 200, sent1.text
    assert sent1.json()["status"] in {"sendt", "mottatt"}

    # 4. Change fremfoert_underskudd to 2000 and validate a second return for the same year.
    assert (
        write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/skattemelding/fjoraret",
            json={"aar": year, "fremfoert_underskudd": "2000.00"},
        ).status_code
        == 200
    )
    v3 = skatt_check(client, cid)
    assert v3.status_code == 200, v3.text
    filing3 = v3.json()

    # Submitting a second return WITHOUT erstatning=True is blocked (409).
    dup = skatt_send(client, cid, filing3)
    assert dup.status_code == 409, dup.text
    assert dup.json()["code"] == "skattemelding_not_submittable"

    # Submitting WITH erstatning=True is allowed as a deliberate replacement return.
    replaced = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/skattemelding/innsendinger/{filing3['id']}/send",
        json={
            "bekreftet": True,
            "erstatning": True,
            "skattemessig_resultat": filing3["skattemessig_resultat"],
        },
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["status"] in {"sendt", "mottatt"}


# --- #17: Late-posted VAT settlement does not reverse next term --------------------


def test_late_posted_mva_settlement_does_not_reverse_next_term(client: TestClient) -> None:
    """A Jan-Feb MVA settlement dated 10 April (inside Mar-Apr) never flips Mar-Apr's balance."""
    company = books(client)
    cid = company["id"]

    # Term 1 (Jan-Feb): 250 kr output VAT. Term 2 (Mar-Apr): 100 kr output VAT.
    book(client, cid, "salg_hoy_sats", "1250.00", on=date(LAST_YEAR, 1, 20))
    book(client, cid, "salg_hoy_sats", "500.00", on=date(LAST_YEAR, 3, 20))

    # Post a late-dated unlinked Jan-Feb MVA settlement voucher on 10 April (inside Mar-Apr!).
    async def _post_late_settlement(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        journal = await db.scalar(
            select(Journal).where(Journal.company_id == cid, Journal.journal_id == "IMPORT")
        )
        if journal is None:
            journal = Journal(
                company_id=cid, journal_id="IMPORT", description="Import", journal_type="GL"
            )
            db.add(journal)
            await db.flush()
        acc_2700 = await db.scalar(
            select(Account).where(
                Account.company_id == cid, Account.account_number == OUTPUT_VAT_ACCOUNT
            )
        )
        acc_2740 = await db.scalar(
            select(Account).where(
                Account.company_id == cid, Account.account_number == VAT_SETTLEMENT_ACCOUNT
            )
        )
        assert acc_2700 is not None and acc_2740 is not None
        tx = Transaction(
            journal_id=journal.id,
            transaction_id=f"{LAST_YEAR}-LATE-MVA",
            financial_year=LAST_YEAR,
            period=4,
            transaction_date=date(LAST_YEAR, 4, 10),
            gl_posting_date=date(LAST_YEAR, 4, 10),
            description="MVA-oppgjør 1. termin (postert på forfallsdato)",
            voucher_type=SETTLEMENT_VOUCHER_TYPE,
            posted_at=utc_now(),
        )
        tx.lines = [
            TransactionLine(
                record_id="1",
                account_id=acc_2700.id,
                description="MVA-oppgjør 2700",
                debit=Decimal("250.00"),
                credit=Decimal("0"),
            ),
            TransactionLine(
                record_id="2",
                account_id=acc_2740.id,
                description="MVA-oppgjør 2740",
                debit=Decimal("0"),
                credit=Decimal("250.00"),
            ),
        ]
        db.add(tx)
        await db.flush()

    in_app(client, _post_late_settlement)

    results: dict[str, Any] = {}

    async def _check_term2(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        term2 = Termin(PeriodType.TO_MAANEDER, LAST_YEAR, 2)
        bal = await mva_settlement.to_settle(db, co, term2)
        results["to_settle_output"] = bal.output
        results["to_settle_input"] = bal.input
        results["unsettled_before"] = await mva_settlement.unsettled_terms(db, co, LAST_YEAR)
        voucher = await mva_settlement.post_settlement(
            db, company=co, termin=term2, created_by_user_id=None
        )
        assert voucher is not None
        results["settled_2700_debit"] = sum(
            (ln.debit for ln in voucher.lines if ln.account.account_number == OUTPUT_VAT_ACCOUNT),
            Decimal("0"),
        )
        results["settled_2700_credit"] = sum(
            (ln.credit for ln in voucher.lines if ln.account.account_number == OUTPUT_VAT_ACCOUNT),
            Decimal("0"),
        )
        results["unsettled_after"] = await mva_settlement.unsettled_terms(db, co, LAST_YEAR)

    in_app(client, _check_term2)
    # Without fix, 100 - 250 = -150 would have reversed debit/credit sides on 2700!
    assert results["to_settle_output"] == Decimal("100.00")
    assert results["to_settle_input"] == Decimal("0.00")
    assert results["settled_2700_debit"] == Decimal("100.00")
    assert results["settled_2700_credit"] == Decimal("0.00")
    assert any("mars" in lbl.lower() for lbl in results["unsettled_before"])
    assert not any("mars" in lbl.lower() for lbl in results["unsettled_after"])


# --- #22d: Årsregnskap fixed-assets note does not double-count older assets --------


def test_aarsregnskap_fixed_assets_note_does_not_double_count_older_assets(
    client: TestClient,
) -> None:
    """Pre-start_year collective-group asset + FixedAssetOpening must not be added twice."""
    company = _create_closed_as(client, year=2025)
    cid = company["id"]

    async def _seed_assets(db: AsyncSession) -> None:
        any_tx = await db.scalar(
            select(Transaction)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Journal.company_id == cid)
            .limit(1)
        )
        assert any_tx is not None
        # Collective saldo group d opening balance = 50,000 kr.
        db.add(
            FixedAssetOpening(
                company_id=cid,
                year=2025,
                saldogruppe="d",
                account_number="1200",
                amount=Decimal("50000.00"),
            )
        )
        # Pre-2025 historical asset in group d (opening_value=None because it's inside opening).
        db.add(
            FixedAsset(
                company_id=cid,
                description="Eldre produksjonsmaskin (2022)",
                saldogruppe="d",
                acquired_on=date(2022, 5, 1),
                cost=Decimal("400000.00"),
                opening_value=None,
                account_number="1200",
                useful_life_months=60,
            )
        )
        # New 2025 asset (cost 100k) with 20k linear depreciation + 10k write-down -> 70k.
        new_asset = FixedAsset(
            company_id=cid,
            description="Ny varebil 2025",
            saldogruppe="d",
            acquired_on=date(2025, 1, 15),
            cost=Decimal("100000.00"),
            opening_value=None,
            account_number="1230",
            useful_life_months=60,
        )
        db.add(new_asset)
        await db.flush()
        db.add_all(
            [
                FixedAssetAccountingEvent(
                    company_id=cid,
                    asset_id=new_asset.id,
                    event_type="linear_monthly",
                    event_date=date(2025, 12, 31),
                    period_year=2025,
                    period_month=12,
                    amount=Decimal("20000.00"),
                    expense_account_number="6010",
                    asset_account_number="1230",
                    transaction_pk=any_tx.id,
                ),
                FixedAssetAccountingEvent(
                    company_id=cid,
                    asset_id=new_asset.id,
                    event_type="nedskrivning",
                    event_date=date(2025, 12, 31),
                    period_year=2025,
                    period_month=12,
                    amount=Decimal("10000.00"),
                    expense_account_number="6050",
                    asset_account_number="1230",
                    transaction_pk=any_tx.id,
                ),
            ]
        )
        await db.flush()

    in_app(client, _seed_assets)

    summary_holder: dict[str, Any] = {}

    async def _compute_summary(db: AsyncSession) -> None:
        co = await db.get(Company, cid)
        assert co is not None
        summary = await aarsregnskap_service._load_fixed_asset_summary(db, co, 2025)
        summary_holder["summary"] = summary

    in_app(client, _compute_summary)
    summary = summary_holder["summary"]
    assert summary is not None
    # Opening is 50,000 (NOT 50,000 + 400,000 = 450,000!).
    assert summary.tangible_opening_cost == 50000
    assert summary.tangible_additions == 100000
    assert summary.tangible_year_depreciation == 30000
    assert summary.tangible_accumulated_depreciation == 30000
    assert summary.tangible_carrying_value == 120000


# --- Section 7: Årsregnskap receipt fetch failure preserves SIGNERT ----------------


def test_aarsregnskap_receipt_fetch_failure_after_sign_preserves_signert_for_retry(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When signing succeeds but receipt download fails, filing stays signert (never feilet)."""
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
    _stub_brreg_altinn(monkeypatch)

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
    filing_id = prep.json()["id"]

    # Intercept get_instance on the client so process_next(action="sign") succeeds
    # while fetching the post-sign instance/receipt fails with AltinnInstanceError.
    orig_client_for = aarsregnskap_api._client_for
    fail_get_instance = {"fail": True}

    def _wrapped_client_for(app_url: str) -> Any:
        c = orig_client_for(app_url)
        orig_get = c._apps.get_instance

        async def _flaky_get(ref: InstanceRef, *, token: str) -> Any:
            if fail_get_instance["fail"]:
                raise AltinnInstanceError("Altinn 503 while generating receipt PDF")
            return await orig_get(ref, token=token)

        c._apps.get_instance = _flaky_get  # type: ignore[method-assign]
        return c

    monkeypatch.setattr(aarsregnskap_api, "_client_for", _wrapped_client_for)

    signed = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{filing_id}/signer",
        json={"bekreftet": True},
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["status"] == "signert"
    assert signed.json()["signed_at"] is not None

    # Cannot re-sign an already-signed filing!
    resign = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{filing_id}/signer",
        json={"bekreftet": True},
    )
    assert resign.status_code == 409
    assert resign.json()["code"] == "aarsregnskap_not_submittable"

    # Once Altinn recovers, polling /status retrieves the receipt and transitions to mottatt.
    fail_get_instance["fail"] = False
    polled = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aarsregnskap/innsendinger/{filing_id}/status",
    )
    assert polled.status_code == 200, polled.text
    assert polled.json()["status"] == "mottatt"
    assert polled.json()["receipt_received_at"] is not None


# --- Section 7: RF-1086 interrupted SENDT recovery ---------------------------------


def test_aksjonaer_interrupted_sendt_recovers_with_flag_or_stale_timeout(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unconfirmed SENDT RF-1086 attempt never leaves the share class permanently blocked."""
    _configure_altinn_and_ske(monkeypatch)
    company = _rf1086_as_company(client)
    cid = company["id"]
    sc_id, _, _ = _seed_register(client, cid, year=PRIOR_YEAR)
    _approve_rf1086_sysuser(client, cid, monkeypatch)

    confirm_count = 0

    def ske_handler(request: httpx.Request) -> httpx.Response:
        nonlocal confirm_count
        hoved_uuid = "33333333-3333-3333-3333-333333333333"
        if request.url.path.endswith(f"/{PRIOR_YEAR}/1086H"):
            return httpx.Response(200, json={"hovedskjemaId": hoved_uuid})
        if request.url.path.endswith(f"/{PRIOR_YEAR}/{hoved_uuid}/1086U"):
            return httpx.Response(200, content=b"")
        if request.url.path.endswith(f"/{PRIOR_YEAR}/{hoved_uuid}/bekreft"):
            confirm_count += 1
            return httpx.Response(
                200,
                json={
                    "oppgavegiversLeveranseReferanse": f"SKE-RECOVER-{confirm_count}",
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

    # 1. Fresh interrupted SENDT row (1 min old, no leveranse_referanse).
    fresh_id_box: list[int] = []

    async def _insert_stuck(db: AsyncSession, *, age_minutes: int) -> None:
        row = AksjonaerFiling(
            company_id=cid,
            share_class_id=sc_id,
            share_class_code="ORD",
            year=PRIOR_YEAR,
            status=AksjonaerFilingStatus.SENDT.value,
            hovedskjema_xml="<xml/>",
            underskjema_count=1,
            content_hash="a" * 64,
            idempotency_key=str(uuid.uuid4()),
            findings=[],
            submitted_at=utc_now() - timedelta(minutes=age_minutes),
        )
        db.add(row)
        await db.flush()
        fresh_id_box.append(row.id)

    in_app(client, lambda db: _insert_stuck(db, age_minutes=1))

    # Default retry blocks while fresh.
    blocked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": PRIOR_YEAR, "share_class_id": sc_id, "bekreftet": True},
    )
    assert blocked.status_code == 409, blocked.text
    assert confirm_count == 0

    # Explicit prov_paa_nytt=True recovers the stuck row to feilet and succeeds!
    recovered = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={
            "aar": PRIOR_YEAR,
            "share_class_id": sc_id,
            "bekreftet": True,
            "prov_paa_nytt": True,
        },
    )
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["status"] == "bekreftet"
    assert confirm_count == 1

    # Verify the stuck row transitioned to feilet.
    old_row = client.get(f"/api/v1/companies/{cid}/aksjonaer/innsendinger/{fresh_id_box[0]}")
    assert old_row.status_code == 200
    assert old_row.json()["status"] == "feilet"

    # 2. Stale interrupted SENDT row (>10 min old) auto-recovers even WITHOUT prov_paa_nytt.
    # First clear prior confirmed row so unchanged-content guard doesn't trigger.
    async def _prep_stale(db: AsyncSession) -> None:
        await db.execute(
            update(AksjonaerFiling)
            .where(AksjonaerFiling.company_id == cid)
            .values(status=AksjonaerFilingStatus.FEILET.value)
        )
        await _insert_stuck(db, age_minutes=15)

    in_app(client, _prep_stale)

    auto_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/aksjonaer/send",
        json={"aar": PRIOR_YEAR, "share_class_id": sc_id, "bekreftet": True},
    )
    assert auto_ok.status_code == 200, auto_ok.text
    assert auto_ok.json()["status"] == "bekreftet"
    assert confirm_count == 2
