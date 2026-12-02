---
title: Book a loan drawdown, instalments, and interest
description: How a person registers a bank loan or shareholder loan, inspects the amortization schedule, books the drawdown (1920/22xx), and books monthly principal, interest (8150), and fees (7770) on /laan/. Use when someone asks how to book avdrag, renter, termingebyr, or låneutbetaling in Myntos.
pages: /laan/
skill: myntos-laan
---

# Book a loan drawdown, instalments, and interest

On «Lån og utbytte» (`/laan/`), you can register bank loans, shareholder loans,
and other business loans, inspect the full amortization schedule, and book
drawdowns and instalments cleanly so principal (`22xx`/`2380`), interest
(`8150`), and term fees (`7770`) always land on the right accounts without VAT.

## They might ask

- «Hvordan bokfører jeg utbetaling av et nytt banklån?»
- «Hvordan fører jeg avdrag, renter og termingebyr på lån?»
- «Hvordan bokfører jeg et ekstra avdrag på lån i Myntos?»
- «Hvilke kontoer bruker Myntos for lån, renter og gebyr?»
- "How do I book a loan drawdown and loan instalments in Myntos?"

## Before they start

- Registering loans and booking or reversing drawdowns and instalments requires
  «Medlem», «Administrator», or «Eier».
- The posting date must be in an open calendar month and open financial year.
- If the loan already existed in your opening balance (`IB`), register the loan
  on `/laan/` and **skip** «Bokfør utbetaling» so you do not double-count the
  debt.

## Steps

### Register the loan and book drawdown (for a new loan)

1. Open `https://myntos.no/laan/` on the «Lån og nedbetaling» tab.
2. Under «Registrer nytt lån», enter «Navn på lån», «Långiver», «Lånetype»
   («Banklån», «Aksjonærlån», or «Annet lån»), «Gjeldskonto» (`2220`, `2240`,
   `2255`, `2290`, or `2380`), «Nedbetalingstype» («Annuitetslån (fast
   terminbeløp)», «Serielån (fast avdrag)», or «Avdragsfritt (kun renter til
   forfall)»), «Hovedstol (kr)», «Nominell årsrente (%)», «Løpetid (måneder)»,
   «Termingebyr (kr per mnd)», «Startdato», and «Første forfallsdato», then
   press «Registrer lån».
3. On the new loan card under «Registrerte lån», press «Vis nedbetalingsplan» to
   verify the monthly schedule.
4. For a newly disbursed loan, press «Bokfør utbetaling», confirm
   «Utbetalingsdato» and «Bankkonto» (`1920`), and press «Bekreft utbetaling»
   (Debit `1920` / Credit the loan liability account).

### Book each monthly instalment or extra principal payment

1. On the loan card under «Registrerte lån», press «Bokfør neste termin».
2. Myntos pre-fills «Betalingsdato», «Avdrag», «Renter (konto 8150)», and
   «Gebyr (konto 7770)» from the schedule. Adjust any figure to match the exact
   bank statement (for example after a floating rate change), or change «Type»
   to «Ekstra avdrag» when paying down extra principal.
3. Press «Bokfør betaling». Myntos books Debit liability account + Debit `8150` +
   Debit `7770` / Credit `1920` (no VAT) in journal `LAAN` and reduces
   «Gjenstående hovedstol».
4. To undo an entry booked in error, press «Reverser» on that row under
   «Bokførte hendelser», write a reason (at least 10 characters), and press
   «Bekreft reversering».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| The bank's monthly deduction differs by a few kroner from the schedule | Floating interest rates or day-count conventions vary slightly from bank to bank | Adjust «Avdrag», «Renter (konto 8150)», and «Gebyr (konto 7770)» in «Bokfør neste termin» to match the bank statement exactly before pressing «Bokfør betaling» |
| Cannot reverse a loan voucher from «Betaling» (`/kontantstrom/`) | Loan vouchers live in the dedicated `LAAN` journal so loan balances stay in sync | Always reverse loan entries from «Bokførte hendelser» on `/laan/` |

## Good to know

- Loan repayments are never subject to VAT; only the **interest** (`8150`) and
  **fee** (`7770`) are expenses on the income statement, while **principal**
  (`avdrag`) reduces the balance-sheet liability (`22xx`/`2380`).
- When «Gjenstående hovedstol» reaches 0,00 kr, the loan badge automatically
  updates to «Nedbetalt».

## Related

- [Manage loans, amortization schedules and AS dividends](https://myntos.no/llms/help/opening-balance-and-year-end/manage-loans-and-dividends.md)
- [Reconcile accounts and book tax settlement](https://myntos.no/llms/help/opening-balance-and-year-end/reconcile-accounts-and-tax-settlement.md)
- An agent with a key can register loans and book instalments through the API:
  [myntos-laan](https://myntos.no/llms/skills/myntos-laan.md)
