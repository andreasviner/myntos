"""Accruals (periodisering): spreading prepaid costs and deferred income over months.

A prepaid cost (forskuddsbetalt kostnad, such as annual insurance or rent paid
upfront) or deferred revenue (forskuddsfakturert inntekt, such as an annual
subscription invoiced upfront) is spread across monthly periods with balanced
double-entry vouchers in the dedicated ``PERIOD`` journal.

Per merverdiavgiftsloven, VAT stays in full in the original voucher's MVA term.
Accrual vouchers therefore carry no tax code and spread only the net amount.
"""
