"""Test-only Nets OCR Giro fixture builder moved out of production bank parsers."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from myntos.domain.ledger.bankkonto import validate_bank_account
from myntos.domain.ledger.posting import ORE


def build_nets_ocr_file(
    *,
    account_number: str,
    payments: Sequence[tuple[str, Decimal, date, str | None]],
    agreement_id: str = "000123456",
    transmission_no: str = "0000001",
    oppdrag_no: str = "0000001",
) -> bytes:
    """Build a spec-compliant 80-character Nets OCR Giro file for testing."""
    acct = validate_bank_account(account_number)
    lines: list[str] = []
    lines.append(f"NY000010{'00008080'}{transmission_no[:7].zfill(7)}{'00000001'}".ljust(80, "0"))
    lines.append(
        f"NY090020{agreement_id[:9].zfill(9)}{oppdrag_no[:7].zfill(7)}{acct}".ljust(80, "0")
    )
    total_ore = 0
    record_count = 2
    dates: list[date] = []
    for idx, (kid_val, amount, pay_date, payer_acct) in enumerate(payments, start=1):
        tx_no = str(idx).zfill(7)
        ore = int(amount.quantize(ORE) * 100)
        total_ore += ore
        dates.append(pay_date)
        ddmmyy = pay_date.strftime("%d%m%y")
        post1 = (
            f"NY091030{tx_no}{ddmmyy}01011000010{str(ore).zfill(17)}{kid_val.rjust(25)}{' ' * 6}"
        )
        debit_str = (payer_acct or "").ljust(11, "0")[:11]
        post2 = (
            f"NY091031{tx_no}{str(idx).zfill(10)}{agreement_id[:9].zfill(9)}"
            f"{'0' * 7}{ddmmyy}{debit_str}{'0' * 22}"
        )
        lines.extend((post1, post2))
        record_count += 2

    first_d = min(dates).strftime("%d%m%y") if dates else "010126"
    last_d = max(dates).strftime("%d%m%y") if dates else "010126"
    tx_cnt_str = str(len(payments)).zfill(8)
    rec_cnt_str = str(record_count).zfill(8)
    sum_str = str(total_ore).zfill(17)
    end_oppdrag = f"NY090088{tx_cnt_str}{rec_cnt_str}{sum_str}{last_d}{first_d}{last_d}"
    lines.append(end_oppdrag.ljust(80, "0"))
    end_trans = f"NY000089{tx_cnt_str}{str(len(lines) + 1).zfill(8)}{sum_str}{last_d}"
    lines.append(end_trans.ljust(80, "0"))
    return ("\n".join(lines) + "\n").encode("utf-8")
