"""Loans, amortization schedules, and AS dividend provision & payout.

Manages business loans (bank loans, shareholder loans, and other debt) with
exact ``Decimal`` annuity, serial, and interest-only repayment schedules, and
AS dividend decisions (ordinært, tilleggsutbytte, ekstraordinært) with
provision (``8920``/``2800``), partial/full payout (``2800``/``1920``), and
immutable reversals in the dedicated ``LAAN`` journal.
"""
