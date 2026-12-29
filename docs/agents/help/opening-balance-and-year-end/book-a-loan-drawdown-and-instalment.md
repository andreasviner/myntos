---
title: Book a loan drawdown, expansions, repayments, and interest
description: How a person registers a bank loan or flexible shareholder loan, expands debt, books drawdowns (1920/22xx or 2915), books repayments and scheduled instalments, and posts bank-paid, capitalized, or accrued interest (8150, 8159, 8130) on /laan/. Use when someone asks how to book avdrag, renter, termingebyr, låneutbetaling, utvide gjeld, or gjeld til eier in Myntos.
pages: /laan/
skill: myntos-laan
---

# Book a loan drawdown, expansions, repayments, and interest

On «Lån og utbytte» (`/laan/`), you can register both flexible loans (such as shareholder loans / debt to owners with no fixed schedule) and scheduled bank loans, expand existing debt, and book repayments, interest (`8150`, `8159`, `8130`, or custom `81xx`), and fees (`7770`) cleanly without VAT in the dedicated `LAAN` journal.

## They might ask

- «Hvordan bokfører jeg utbetaling av et nytt banklån eller aksjonærlån?»
- «Hvordan utvider jeg selskapets gjeld til eier i Myntos?»
- «Hvordan fører jeg avdrag, renter og termingebyr på lån?»
- «Kan jeg føre renter på konto 8159 i stedet for 8150?»
- «Hvordan legger jeg påløpte renter til lånet i stedet for å betale dem fra bank?»
- "How do I book loan drawdowns, expansions, repayments, and interest in Myntos?"

## Before they start

- Registering loans and booking or reversing drawdowns, expansions, repayments, and interest requires «Medlem», «Regnskapsfører», «Administrator», or «Eier».
- The posting date must be in an open calendar month and open financial year.
- If the loan already existed in your opening balance (`IB`), register the loan on `/laan/` with that starting principal and **skip** «Bokfør utbetaling» so you do not double-count the debt. You can still use «Utvid lån», «Bokfør nedbetaling» / «Bokfør neste termin», and «Renter og gebyr» on it afterwards.

## Steps

### Register the loan and book initial drawdown (optional)

1. Open `https://myntos.no/laan/` on the «Lån og nedbetaling» tab.
2. Under «Registrer nytt lån», enter «Navn på lån», «Långiver», «Lånetype» («Banklån», «Aksjonærlån», or «Annet lån»), «Gjeldskonto» (`2220`, `2240`, `2255`, `2290`, `2380`, or `2915`), «Rentekonto» (`8150`, `8159`, `8130`, or another active `81xx` account), and «Nedbetalingstype»:
   - Pick **«Fleksibelt lån (ingen nedbetalingsplan)»** for sporadic owner loans or facilities without monthly instalments (auto-selected for «Aksjonærlån»). Set «Startbeløp / hovedstol (kr)» to the initial balance (or `0,00` if every transfer will be posted with «Utvid lån»), leave «Nominell årsrente (%)» at `0,00` if interest-free, and set «Startdato».
   - Pick **«Annuitetslån (fast terminbeløp)»**, **«Serielån (fast avdrag)»**, or **«Avdragsfritt (kun renter til forfall)»** for scheduled loans, and fill in «Hovedstol (kr)», «Nominell årsrente (%)», «Løpetid (måneder)», «Termingebyr (kr per mnd)», «Startdato», and «Første forfallsdato».
3. Press «Registrer lån».
4. For a newly disbursed loan with a starting principal above `0,00`, press «Bokfør utbetaling», confirm «Utbetalingsdato» and «Bankkonto» (`1920`), and press «Bekreft utbetaling» (Debit `1920` / Credit liability account).

### Expand an existing loan («Utvid lån»)

1. On the loan card under «Registrerte lån», press «Utvid lån».
2. Fill in «Dato», «Beløp (kr)», «Bankkonto» (`1920`), and optional «Beskrivelse (valgfritt)».
3. Press «Bekreft utvidelse». Myntos posts Debit `1920` / Credit the liability account in `LAAN` and increases «Utvidet gjeld» and «Gjenstående hovedstol».

### Book repayments or monthly instalments

1. On a **flexible loan**, press «Bokfør nedbetaling», fill in «Betalingsdato», «Avdrag» and «Betalingskonto» (`1920`), optionally open «Legg til renter eller gebyr i samme betaling» to include interest (`Rentekonto`) or fees (`7770`), and press «Bokfør nedbetaling».
2. On a **scheduled loan**, press «Bokfør neste termin». Myntos pre-fills «Betalingsdato», «Avdrag», «Renter (kr)», «Rentekonto», and «Gebyr (konto 7770)» from the schedule. Adjust any figure to match the bank statement, switch «Type» to «Ekstra avdrag» for an extra principal payment, and press «Bokfør betaling».

### Book standalone interest or fees («Renter og gebyr»)

1. On the loan card, press «Renter og gebyr».
2. Choose «Dato» and «Hvordan føres det?»:
   - **«Betalt fra bank»**: debits «Rentekonto» and/or `7770`, credits «Betalingskonto» (`1920`).
   - **«Lagt til lånet (øker gjelden)»**: debits «Rentekonto» and/or `7770`, credits the loan's liability account and increases «Gjenstående hovedstol» with no bank movement.
   - **«Påløpt, ikke betalt (konto 2960)»**: debits «Rentekonto» and credits `2960 Påløpte renter` (mapped to SAF-T `2950 Skyldige gjeldsrenter`; fees cannot be combined with accrued interest).
3. Enter «Renter (kr)», verify «Rentekonto», and press «Bokfør renter og gebyr».

### Undo or edit

1. To undo a single entry booked in error, press «Reverser» on that row under «Bokførte hendelser», write a reason (at least 10 characters), and press «Bekreft reversering».
2. To update contract details (including changing «Rentekonto» or switching between flexible and scheduled terms), press «Rediger» on the loan card and click «Lagre endringer». To remove a loan completely, press «Slett lån» (loans with active vouchers reverse all active vouchers in `LAAN` atomically after you enter a written reversal reason and click «Reverser bilag og slett lån»).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| The bank's monthly deduction differs by a few kroner from the schedule | Floating interest rates or day-count conventions vary slightly from bank to bank | Adjust «Avdrag», «Renter (kr)», and «Gebyr (konto 7770)» in «Bokfør neste termin» to match the bank statement before pressing «Bokfør betaling» |
| Cannot reverse an expansion or capitalized interest event | Repayments already rely on that expanded principal | Reverse the later repayment(s) first, then reverse the expansion or capitalized interest |
| Cannot reverse a loan voucher from «Bokfør» (`/kontantstrom/`) | Loan vouchers live in the dedicated `LAAN` journal so loan balances stay in sync | Always reverse loan entries from «Bokførte hendelser» on `/laan/` |

## Good to know

- Loan drawdowns, expansions, repayments, interest, and bank fees are outside VAT. Only **interest** (`8150`, `8159`, `8130`, or custom `81xx`) and **fees** (`7770`) hit the income statement, while **principal** changes the balance-sheet liability (`22xx`, `2380`, or `2915`).
- Choosing `8159` («Annen rentekostnad») automatically maps to Skatteetaten's SAF-T post `8150` («Annen rentekostnad»), never `8159` («Annen garantikostnad»).
- When «Gjenstående hovedstol» reaches 0,00 kr after repayments, the loan badge updates to «Nedbetalt»; expanding the loan later with «Utvid lån» automatically returns it to «Aktivt».

## Related

- [Manage loans, amortization schedules and AS dividends](https://myntos.no/llms/help/opening-balance-and-year-end/manage-loans-and-dividends.md)
- [Reconcile accounts and book tax settlement](https://myntos.no/llms/help/opening-balance-and-year-end/reconcile-accounts-and-tax-settlement.md)
- An agent with a key can manage flexible and scheduled loans through the API: [myntos-laan](https://myntos.no/llms/skills/myntos-laan.md)
