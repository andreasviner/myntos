---
title: Check customer and supplier open items
description: How a person checks open balances, aging (aldersfordeling), and control-account reconciliation for customers (1500) and suppliers (2400) under «Kunde- og leverandørspesifikasjon» on the Regnskap page in Myntos, and downloads PDF or CSV. Use when someone asks who owes money, for kundereskontro, leverandørreskontro, åpne poster, or aldersfordelt saldoliste.
pages: /regnskap/
skill: myntos-regnskap
---

# Check customer and supplier open items

«Kunde- og leverandørspesifikasjon» (bokføringsloven § 5 første ledd nr. 3 og 4)
shows how much each customer owes the company (kundereskontro, account `1500`)
or how much the company owes each supplier (leverandørreskontro, account
`2400`) as of any date, split into five aging buckets and reconciled to the
general ledger control account to the øre.

## They might ask

- «Hvem skylder oss penger nå?»
- «Hvor finner jeg kundespesifikasjon eller aldersfordelt saldoliste?»
- «Hva skylder vi leverandørene per 31.12?»
- «Hvordan eksporterer jeg kundereskontro som PDF eller Excel?»
- "How do I view aged receivables or payables in Myntos?"

## Before they start

Any role with access to the books («Leser», «Revisor», «Medlem»,
«Regnskapsfører», «Administrator» or «Eier») can view and download this report.

## Steps

1. Open «Regnskap» (`https://myntos.no/regnskap/`) and select the
   «Kunde- og leverandørspesifikasjon» tab.
2. In «Type», choose «Kunder (1500)» for customers or «Leverandører (2400)» for
   suppliers.
3. Choose «Per dato» (the cutoff date for open balances and aging). Optionally
   adjust «Fra dato» to control which period «Debet» and «Kredit» movements
   cover (defaults to 1 January of that year). Tick «Vis parter med null i
   saldo» if you also want settled parties with zero balance.
4. Press «Vis». The top strip shows the sub-ledger total, the control account
   balance (`1500` or `2400`), «Ikke forfalt», and whether the sub-ledger is
   «Avstemt mot hovedbok».
5. Each party row shows «IB», «Debet», «Kredit», «Saldo», and aging columns:
   «Ikke forfalt», «1-30 d», «31-60 d», «61-90 d», and «Over 90 d». Click a
   party's name to expand its individual open items with due dates and days
   overdue.
6. Press «Last ned PDF» or «Last ned CSV» to export both the aged party summary
   and the open items list.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Det står … på konto 1500/2400 uten part» | One or more vouchers posted to `1500` or `2400` without selecting a customer or supplier (for example a manual voucher or an unsplit opening balance) | Inspect account `1500` or `2400` under «Hovedbok» or «Bilag» to see which voucher lacks a party, and correct it with a manual voucher or an updated opening balance |
| «Ingen parter med åpne poster eller bevegelser.» | No postings exist on `1500`/`2400` up to «Per dato» | Check that «Type» and «Per dato» match the period you want |

## Good to know

- For invoices issued in Myntos, aging uses the invoice's due date
  (forfallsdato) and subtracts linked payments and credit notes per invoice.
  For opening balances, imported entries, or manual vouchers without an invoice
  link, aging falls back to the voucher date.
- For every party, the five aging buckets always sum to «Saldo» to the exact
  øre.

## Related

- [Register a payment on an invoice](https://myntos.no/llms/help/invoices/register-a-payment-on-an-invoice.md)
- [See your customers and suppliers](https://myntos.no/llms/help/customers-and-suppliers/see-your-customers-and-suppliers.md)
- [Export the trial balance and general ledger](https://myntos.no/llms/help/reports/export-trial-balance-and-general-ledger.md)
- An agent with a key can fetch the same specification:
  [myntos-regnskap](https://myntos.no/llms/skills/myntos-regnskap.md)
