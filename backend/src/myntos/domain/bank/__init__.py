"""Bank statements: camt.053 import, bank rules, multi-match, and reconciliation.

:mod:`.camt` reads the file, :mod:`.models` keeps statements, lines and rules,
:mod:`.matching` ranks candidate vouchers and bills, :mod:`.rules` evaluates
company posting rules, :mod:`.multi_match` settles multiple invoices from one
bank line, and :mod:`.service` ties import, reconciliation and composite splits
to the database. See docs/integrations/bank.md for the format decisions.
"""
