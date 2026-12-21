"""End-to-end tests for bank triage: transfers, smart bank fees, FX/card matching & refunds."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from myntos.domain.bank import matching
from myntos.domain.bank.smart_suggestions import detect_smart_suggestion
from myntos.domain.ledger.cashflow import CashFlowDirection
from tests.conftest import register, write

ACCOUNT_A = "15062033158"
ACCOUNT_B = "98765432103"
YEAR = 2026


def _valid_norwegian_bban(base10: str) -> str:
    weights = (5, 4, 3, 2, 7, 6, 5, 4, 3, 2)
    total = sum(int(d) * w for d, w in zip(base10, weights, strict=True))
    rem = total % 11
    check = 0 if rem == 0 else 11 - rem
    assert check != 10
    return f"{base10}{check}"


ACCOUNT_2 = _valid_norwegian_bban("1506203316")


def _create_company(
    client: TestClient,
    *,
    name: str = "Dialga AS",
    orgnr: str = "910000004",
    bank_account: str = ACCOUNT_A,
    session: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    sess = session or register(client)
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": sess["memberships"][0]["organization_id"],
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": YEAR,
            "vat_registered": True,
            "bank_account": bank_account,
        },
    )
    assert res.status_code == 201, res.text
    return sess, res.json()


def _add_second_bank_account(
    client: TestClient,
    company_id: int,
    *,
    account: str = ACCOUNT_2,
    label: str = "Sparekonto",
    ledger_account_number: str | None = "1921",
) -> int:
    payload: dict[str, Any] = {
        "account": account,
        "label": label,
    }
    if ledger_account_number is not None:
        payload["ledger_account_number"] = ledger_account_number
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bankkontoer",
        json=payload,
    )
    assert res.status_code == 201, res.text
    accounts = res.json()["bank_accounts"]
    match = next(acc for acc in accounts if acc["account"] == account)
    return int(match["id"])


def _import_csv(
    client: TestClient,
    company_id: int,
    bank_account_id: int,
    rows: list[tuple[str, str, str, str]],
    *,
    filename: str = "utskrift.csv",
) -> None:
    """Import ``(dd.mm.yyyy, description, counterparty, signed_amount)`` rows via CSV."""
    lines = ["Dato;Beskrivelse;Motpart;Beløp"]
    for dt, desc, cp, amt in rows:
        lines.append(f"{dt};{desc};{cp};{amt}")
    csv_bytes = ("\n".join(lines) + "\n").encode("utf-8")
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/bank/kontoutskrifter/csv",
        data={"bank_account_id": str(bank_account_id)},
        files={"file": (filename, csv_bytes, "text/csv")},
    )
    assert res.status_code == 201, res.text


def _get_lines(
    client: TestClient,
    company_id: int,
    *,
    status: str = "uavstemt",
    bank_account_id: int | None = None,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"status": status}
    if bank_account_id is not None:
        params["bank_account_id"] = bank_account_id
    res = client.get(f"/api/v1/companies/{company_id}/bank/linjer", params=params)
    assert res.status_code == 200, res.text
    return list(res.json())


# --- Pure unit tests: smart fee/interest detection & card/FX matching ----------------


def test_detects_sparebank1_card_fees_and_rejects_non_bank_fees() -> None:
    s1 = detect_smart_suggestion(
        matching.LineFacts(
            booking_date=date(2026, 10, 31),
            amount=Decimal("8.00"),
            direction=CashFlowDirection.UT,
            counterparty_name="SpareBank 1 SMN",
            remittance="VAREKJØP M/VISA 2 TRANS(ER) TYPE 714",
            kid=None,
            additional_info=None,
        )
    )
    assert s1 is not None
    assert s1.kind == "bankgebyr"
    assert s1.type_code == "bankgebyr"
    assert s1.tax_code == "0"
    assert s1.no_receipt_required is True

    s2 = detect_smart_suggestion(
        matching.LineFacts(
            booking_date=date(2026, 10, 31),
            amount=Decimal("4.00"),
            direction=CashFlowDirection.UT,
            counterparty_name="SpareBank 1 SMN",
            remittance="VAREKJØP 1 TRANS(ER) TYPE 709",
            kid=None,
            additional_info=None,
        )
    )
    assert s2 is not None
    assert s2.kind == "bankgebyr"

    # Regular card purchase must NEVER trigger bank fee detection.
    normal_purchase = detect_smart_suggestion(
        matching.LineFacts(
            booking_date=date(2026, 10, 30),
            amount=Decimal("3987.99"),
            direction=CashFlowDirection.UT,
            counterparty_name="Dialga AS",
            remittance="*8144 29.10 NOK 3987.99 ALIEXPRESSCOM Kurs: 1.0000",
            kid=None,
            additional_info=None,
        )
    )
    assert normal_purchase is None

    # Non-bank fees (purregebyr / bompenger) must NEVER trigger bankgebyr.
    non_bank = detect_smart_suggestion(
        matching.LineFacts(
            booking_date=date(2026, 10, 30),
            amount=Decimal("70.00"),
            direction=CashFlowDirection.UT,
            counterparty_name="Fjellinjen AS",
            remittance="Bompenger og purregebyr",
            kid=None,
            additional_info=None,
        )
    )
    assert non_bank is None

    # Bank interest income & expense
    interest_in = detect_smart_suggestion(
        matching.LineFacts(
            booking_date=date(2026, 12, 31),
            amount=Decimal("42.50"),
            direction=CashFlowDirection.INN,
            counterparty_name="SpareBank 1 SMN",
            remittance="Kreditrenter 2026",
            kid=None,
            additional_info=None,
        )
    )
    assert interest_in is not None
    assert interest_in.kind == "renteinntekt"
    assert interest_in.type_code == "renteinntekt"


def test_matching_handles_concatenated_card_merchant_and_foreign_currency_mail() -> None:
    from datetime import UTC, datetime

    # 1. ALIEXPRESSCOM (concatenated) vs AliExpress email receipt
    ali_line = matching.LineFacts(
        booking_date=date(2026, 10, 30),
        amount=Decimal("3987.99"),
        direction=CashFlowDirection.UT,
        counterparty_name=None,
        remittance="*8144 29.10 NOK 3987.99 ALIEXPRESSCOM Kurs: 1.0000",
        kid=None,
        additional_info=None,
    )
    ali_mail = matching.IncomingMailCandidate(
        mail_id=11,
        source_kind="epost",
        filename="order-aliexpress.pdf",
        content_type="application/pdf",
        subject="Order confirmed - AliExpress",
        sender_name="AliExpress",
        sender_email="orders@aliexpress.com",
        sender_trust="godkjent",
        security_warnings=(),
        received_at=datetime(2026, 10, 29, 12, 0, tzinfo=UTC),
        hint_gross_amount=Decimal("3987.99"),
        hint_date=date(2026, 10, 29),
        hint_vendor="AliExpress",
        hint_invoice_number=None,
        hint_kid=None,
        hint_is_credit_note=False,
    )
    ali_sugg = matching.score_incoming_mail(ali_line, ali_mail)
    assert ali_sugg is not None
    assert ali_sugg.strong is True

    # 2. Foreign-currency card charge (EUR 158.78 -> 1700.20 NOK) vs mail with
    #    Norges Bank estimated NOK (1668.40) and foreign_amount EUR 158.78!
    bambu_line = matching.LineFacts(
        booking_date=date(2026, 10, 28),
        amount=Decimal("1700.20"),
        direction=CashFlowDirection.UT,
        counterparty_name=None,
        remittance="*8144 27.10 EUR 158.78 Bambu Lab Store Kurs: 10.7079",
        kid=None,
        additional_info=None,
    )
    bambu_mail = matching.IncomingMailCandidate(
        mail_id=12,
        source_kind="epost",
        filename="bambu-invoice.pdf",
        content_type="application/pdf",
        subject="Your Bambu Lab Store order",
        sender_name="Bambu Lab Store",
        sender_email="store@bambulab.com",
        sender_trust="godkjent",
        security_warnings=(),
        received_at=datetime(2026, 10, 27, 10, 0, tzinfo=UTC),
        hint_gross_amount=Decimal("1668.40"),  # Norges Bank mid-rate estimate != 1700.20
        hint_date=date(2026, 10, 27),
        hint_vendor="Bambu Lab Store",
        hint_invoice_number=None,
        hint_kid=None,
        hint_is_credit_note=False,
        hint_currency="EUR",
        hint_foreign_amount=Decimal("158.78"),
    )
    bambu_sugg = matching.score_incoming_mail(bambu_line, bambu_mail)
    assert bambu_sugg is not None
    assert bambu_sugg.strong is True
    assert any("EUR 158.78" in r for r in bambu_sugg.reasons)


# --- End-to-end API tests: internal transfers (different GL + same GL + batch) -------


def test_internal_transfer_different_gl_posts_single_voucher_and_unlinks_cleanly(
    client: TestClient,
) -> None:
    _, company = _create_company(client)
    cid = company["id"]
    ba_primary = int(company["bank_accounts"][0]["id"])
    ba_savings = _add_second_bank_account(
        client, cid, label="Sparekonto", ledger_account_number="1921"
    )

    _import_csv(
        client,
        cid,
        ba_primary,
        [("11.11.2026", "Overføring", "Dialga AS", "-30000,00")],
        filename="driftskonto.csv",
    )
    _import_csv(
        client,
        cid,
        ba_savings,
        [("11.11.2026", "Overføring", "Dialga AS", "30000,00")],
        filename="sparekonto.csv",
    )

    lines = _get_lines(client, cid, status="uavstemt")
    assert len(lines) == 2
    out_line = next(ln for ln in lines if ln["direction"] == "ut")
    in_line = next(ln for ln in lines if ln["direction"] == "inn")

    # Both lines carry internal_transfer_suggestion pointing at each other.
    out_sugg = out_line["internal_transfer_suggestion"]
    in_sugg = in_line["internal_transfer_suggestion"]
    assert out_sugg is not None and in_sugg is not None
    assert out_sugg["from_line_id"] == out_line["id"]
    assert out_sugg["to_line_id"] == in_line["id"]
    assert out_sugg["same_ledger_account"] is False
    assert out_sugg["from_ledger_account"] == "1920"
    assert out_sugg["to_ledger_account"] == "1921"
    assert in_sugg["paired_line_id"] == out_line["id"]

    # Even when filtered to a single account, the suggestion still finds its cross-account twin.
    filtered = _get_lines(client, cid, status="uavstemt", bank_account_id=ba_primary)
    assert len(filtered) == 1
    assert filtered[0]["internal_transfer_suggestion"]["to_line_id"] == in_line["id"]

    # Reconcile internal transfer -> posts ONE balanced Dr 1921 / Cr 1920 voucher.
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/overforinger",
        json={"from_line_id": out_line["id"], "to_line_id": in_line["id"]},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["same_ledger_account"] is False
    assert body["voucher_id"] is not None
    assert body["voucher_no"] is not None
    assert body["from_line"]["match_kind"] == "overforing"
    assert body["to_line"]["match_kind"] == "overforing"

    assert _get_lines(client, cid, status="uavstemt") == []
    matched = _get_lines(client, cid, status="avstemt")
    assert len(matched) == 2
    assert all(ln["voucher_id"] == body["voucher_id"] for ln in matched)
    assert all(ln["transfer_pair"] is not None for ln in matched)

    # Removing reconciliation on one side unlinks BOTH lines atomically.
    undo = write(
        client,
        "DELETE",
        f"/api/v1/companies/{cid}/bank/linjer/{out_line['id']}/avstemming",
    )
    assert undo.status_code == 200, undo.text
    assert len(_get_lines(client, cid, status="uavstemt")) == 2


def test_internal_transfer_same_gl_and_batch_reconcile_without_clutter_vouchers(
    client: TestClient,
) -> None:
    _, company = _create_company(client)
    cid = company["id"]
    ba_primary = int(company["bank_accounts"][0]["id"])
    # Second account also mapped to default 1920 (ledger_account_number=None)
    ba_second = _add_second_bank_account(client, cid, label="Kortkonto", ledger_account_number=None)

    _import_csv(
        client,
        cid,
        ba_primary,
        [
            ("27.10.2026", "Overføring", "Dialga AS", "-1000,00"),
            ("27.10.2026", "Overføring", "Dialga AS", "-2000,00"),
        ],
        filename="a.csv",
    )
    _import_csv(
        client,
        cid,
        ba_second,
        [
            ("27.10.2026", "Overføring", "Dialga AS", "1000,00"),
            ("27.10.2026", "Overføring", "Dialga AS", "2000,00"),
        ],
        filename="b.csv",
    )

    lines = _get_lines(client, cid, status="uavstemt")
    assert len(lines) == 4
    pairs: dict[tuple[int, int], dict[str, int]] = {}
    for ln in lines:
        sugg = ln["internal_transfer_suggestion"]
        assert sugg is not None
        assert sugg["same_ledger_account"] is True
        pairs[(sugg["from_line_id"], sugg["to_line_id"])] = {
            "from_line_id": sugg["from_line_id"],
            "to_line_id": sugg["to_line_id"],
        }
    assert len(pairs) == 2

    batch = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/overforinger/masse",
        json={"pairs": list(pairs.values())},
    )
    assert batch.status_code == 201, batch.text
    body = batch.json()
    assert body["reconciled_pairs"] == 2
    assert body["vouchers_created"] == 0
    assert _get_lines(client, cid, status="uavstemt") == []
    matched = _get_lines(client, cid, status="avstemt")
    assert len(matched) == 4
    assert all(ln["match_kind"] == "overforing" and ln["voucher_id"] is None for ln in matched)


# --- End-to-end API tests: grouped same-day smart bank fees + refund hints -----------


def test_smart_bank_fees_group_same_day_into_single_voucher_and_unmatch_together(
    client: TestClient,
) -> None:
    _, company = _create_company(client)
    cid = company["id"]
    ba_primary = int(company["bank_accounts"][0]["id"])

    _import_csv(
        client,
        cid,
        ba_primary,
        [
            ("31.10.2026", "VAREKJØP M/VISA 2 TRANS(ER) TYPE 714", "SpareBank 1 SMN", "-8,00"),
            ("31.10.2026", "VAREKJØP 1 TRANS(ER) TYPE 709", "SpareBank 1 SMN", "-4,00"),
            ("31.10.2026", "VAREKJØP M/VISA 3 TRANS(ER) TYPE 714", "SpareBank 1 SMN", "-12,00"),
            ("22.10.2026", "*2822 21.10 NOK 360.01 ALIEXPRESSCOM Kurs: 1.0000", "", "-360,01"),
            ("02.11.2026", "*2822 01.11 NOK 360.01 ALIEXPRESSCOM Kurs: 1.0000", "", "360,01"),
        ],
        filename="fees_and_refund.csv",
    )

    lines = _get_lines(client, cid, status="uavstemt")
    fee_lines = [ln for ln in lines if ln["smart_suggestion"] is not None]
    assert len(fee_lines) == 3
    assert all(ln["smart_suggestion"]["kind"] == "bankgebyr" for ln in fee_lines)

    # Same-account refund pairing is surfaced on both AliExpress 360.01 lines.
    ali_out = next(ln for ln in lines if ln["amount"] == "360.01" and ln["direction"] == "ut")
    ali_in = next(ln for ln in lines if ln["amount"] == "360.01" and ln["direction"] == "inn")
    assert ali_in["refund_hint"]["role"] == "refusjon"
    assert ali_in["refund_hint"]["paired_line_id"] == ali_out["id"]
    assert ali_out["refund_hint"]["role"] == "opprinnelig_kjop"
    assert ali_out["refund_hint"]["paired_line_id"] == ali_in["id"]

    # Book all 3 Oct 31 fees with group_same_day=True -> ONE -24.00 kr voucher!
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/smartforslag/bokfor",
        json={"line_ids": [ln["id"] for ln in fee_lines], "group_same_day": True},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["vouchers_created"] == 1
    assert body["lines_reconciled"] == 3
    voucher_ids = {ln["voucher_id"] for ln in body["lines"]}
    assert len(voucher_ids) == 1
    assert all(ln["match_kind"] == "splittet_bilag" for ln in body["lines"])
    assert all(ln["split_line_count"] == 3 for ln in body["lines"])

    # Verify ledger voucher posted exactly 24.00 kr on 7770 / 1920.
    vouchers = client.get(f"/api/v1/companies/{cid}/cashflow").json()
    assert len(vouchers) == 1
    assert vouchers[0]["gross_amount"] == "24.00"
    assert vouchers[0]["type_code"] == "bankgebyr"

    # Unmatching one grouped fee line unlinks all 3 atomically.
    undo = write(
        client,
        "DELETE",
        f"/api/v1/companies/{cid}/bank/linjer/{fee_lines[0]['id']}/avstemming",
    )
    assert undo.status_code == 200, undo.text
    reopened = _get_lines(client, cid, status="uavstemt")
    assert len(reopened) == 5


def test_smart_booking_refuses_regular_purchase_and_enforces_company_isolation(
    client: TestClient,
) -> None:
    sess, company_a = _create_company(client, name="Selskap A AS", orgnr="910000004")
    _, company_b = _create_company(
        client, name="Selskap B AS", orgnr="910000012", bank_account=ACCOUNT_2, session=sess
    )
    ba_a = int(company_a["bank_accounts"][0]["id"])
    ba_b = int(company_b["bank_accounts"][0]["id"])

    _import_csv(
        client,
        company_a["id"],
        ba_a,
        [("30.10.2026", "*8144 29.10 NOK 3987.99 ALIEXPRESSCOM Kurs: 1.0000", "", "-3987,99")],
        filename="a.csv",
    )
    _import_csv(
        client,
        company_b["id"],
        ba_b,
        [("31.10.2026", "VAREKJØP M/VISA 2 TRANS(ER) TYPE 714", "SpareBank 1 SMN", "-8,00")],
        filename="b.csv",
    )

    line_a = _get_lines(client, company_a["id"])[0]
    line_b = _get_lines(client, company_b["id"])[0]

    # Regular purchase cannot be pushed through smartforslag/bokfor.
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a['id']}/bank/smartforslag/bokfor",
        json={"line_ids": [line_a["id"]]},
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == "bank_match_mismatch"

    # Sibling company's bank line ID answers 404 (not 403/422).
    foreign_smart = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a['id']}/bank/smartforslag/bokfor",
        json={"line_ids": [line_b["id"]]},
    )
    assert foreign_smart.status_code == 404

    foreign_transfer = write(
        client,
        "POST",
        f"/api/v1/companies/{company_a['id']}/bank/overforinger",
        json={"from_line_id": line_a["id"], "to_line_id": line_b["id"]},
    )
    assert foreign_transfer.status_code == 404


def test_bank_rule_on_secondary_bank_account_posts_to_mapped_gl_account(
    client: TestClient,
) -> None:
    _, company = _create_company(client)
    cid = company["id"]
    ba_second = _add_second_bank_account(
        client, cid, label="Sparekonto", ledger_account_number="1921"
    )
    _import_csv(
        client,
        cid,
        ba_second,
        [("31.10.2026", "Månedlig kontohold", "SpareBank 1", "-45,00")],
        filename="sec.csv",
    )
    starter = write(client, "POST", f"/api/v1/companies/{cid}/bank/regler/standard")
    assert starter.status_code == 201

    lines = _get_lines(client, cid, status="uavstemt")
    assert len(lines) == 1
    # User bank rule wins over built-in smart suggestion.
    assert lines[0]["rule_suggestion"] is not None
    assert lines[0]["smart_suggestion"] is None

    applied = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/bank/linjer/{lines[0]['id']}/bokfor-regel",
        json={},
    )
    assert applied.status_code == 201, applied.text
    voucher_id = applied.json()["voucher_id"]
    detail = client.get(f"/api/v1/companies/{cid}/bilag/{voucher_id}").json()
    accounts = {ln["account_number"] for ln in detail["lines"]}
    assert "1921" in accounts
    assert "1920" not in accounts
    assert "7770" in accounts
