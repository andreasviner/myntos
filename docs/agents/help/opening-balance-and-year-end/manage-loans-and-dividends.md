---
title: Manage loans, amortization schedules and AS dividends
description: How a person registers bank loans or shareholder loans, inspects amortization schedules, books drawdowns and instalments, and records AS dividend provisions (8920/2800) and payouts (2800/1920) on the Lån og utbytte page in Myntos. Use when someone asks how to register a loan, book avdrag and renter, or book utbytte in Myntos.
pages: /laan/
skill: myntos-laan
---

# Manage loans, amortization schedules and AS dividends

The «Lån og utbytte» page (`https://myntos.no/laan/`) has two tabs: «Lån og nedbetaling» for business loans and amortization schedules, and «Utbytte (AS)» for aksjeselskap dividend resolutions, provisions, and payouts. All posted vouchers are recorded without VAT in the dedicated `LAAN` journal and can only be undone with a documented reversal (bokføringsloven).

## They might ask

- «Hvordan registrerer jeg et banklån eller aksjonærlån i Myntos?»
- «Hvordan bokfører jeg avdrag, renter og termingebyr på lån?»
- «Hvordan ser jeg nedbetalingsplanen for lånet vårt?»
- «Hvordan bokfører jeg avsatt utbytte (8920/2800) og utbetaling av utbytte i et AS?»
- «Kan jeg ta ut utbytte i et ENK i Myntos?»
- "How do I book a loan or AS dividend in Myntos?"

## Before they start

- Open «Lån og utbytte» from the company menu (`https://myntos.no/laan/`).
- Creating loans, booking drawdowns or instalments, and booking or reversing dividends require the role «Medlem», «Administrator» or «Eier». A «Leser» or «Revisor» can view loans, schedules, dividends, and linked vouchers.
- The financial year and month for any posting or reversal date must be open (not closed under «Årsavslutning» or locked under «Perioder og logg»).

## Steps

### Register a loan and inspect its amortization schedule

1. Open «Lån og utbytte» and stay on the «Lån og nedbetaling» tab.
2. Under «Registrer nytt lån», fill in «Navn på lån», «Långiver», «Lånetype» («Banklån», «Aksjonærlån» or «Annet lån»), «Gjeldskonto» (standard accounts `2220`, `2240`, `2255`, `2290` and `2380` are created automatically if missing), «Nedbetalingstype» («Annuitetslån (fast terminbeløp)», «Serielån (fast avdrag)» or «Avdragsfritt (kun renter til forfall)»), «Hovedstol (kr)», «Nominell årsrente (%)», «Løpetid (måneder)», «Termingebyr (kr per mnd)», «Startdato» and «Første forfallsdato». Optionally select «Motpart (valgfritt)» or enter «Notat / lånenummer (valgfritt)».
3. Click «Registrer lån». No voucher is created yet, so existing loans already in the opening balance can be added without duplicating debt.
4. On the loan card under «Registrerte lån», click «Vis nedbetalingsplan» to view every period's avdrag, renter, gebyr, sum termin and restgjeld. Click «Skjul nedbetalingsplan» to close it.
5. If a loan was registered by mistake and has zero booked events, click «Slett lån» to remove it.

### Book a loan drawdown and instalments

1. For a newly disbursed loan, click «Bokfør utbetaling» on the loan card, check «Utbetalingsdato» and «Bankkonto» (default `1920`), and click «Bekreft utbetaling». Myntos posts Debit `1920` / Credit the loan liability account.
2. When a payment falls due (or to book an extra principal payment), click «Bokfør neste termin». The form pre-fills «Betalingsdato», «Avdrag», «Renter (konto 8150)» and «Gebyr (konto 7770)» from the schedule, and lets you adjust the figures to match the bank statement or switch «Type» between «Ordinær termin» and «Ekstra avdrag».
3. Click «Bokfør betaling». Myntos books Debit liability account + Debit `8150` + Debit `7770` / Credit `1920` and updates «Gjenstående hovedstol». When remaining principal reaches 0,00 kr, the loan badge changes to «Nedbetalt».
4. To undo a booked drawdown or instalment, find the row under «Bokførte hendelser», click «Reverser», enter at least 10 characters under «Begrunnelse for reversering (minst 10 tegn, bokføringsforskriften § 5-12)», and click «Bekreft reversering».

### Record and pay out AS dividends

1. Switch to the «Utbytte (AS)» tab (`https://myntos.no/laan/#utbytte`).
2. If the company is an ENK, the page explains that sole proprietorships do not use `8920`/`2800` and links to «Gå til Private uttak» (`/private-uttak/`) and «Før privatuttak under Betaling» (`/kontantstrom/`).
3. For an AS, under «Nytt utbyttevedtak (AS)», fill in «Regnskapsår», «Vedtaksdato», «Type utbytte» («Ordinært utbytte», «Tilleggsutbytte» or «Ekstraordinært utbytte»), «Samlet utbyttebeløp (kr)» and optional «Notat / generalforsamlingsprotokoll (valgfritt)», then click «Registrer utbyttevedtak». An unposted draft can be removed with «Slett utkast».
4. On the dividend card under «Utbyttevedtak og utbetalinger», click «Bokfør avsetning (8920/2800)», verify «Bokføringsdato» (defaults to `31.12` of the fiscal year for ordinary dividend, or the resolution date for tilleggsutbytte/ekstraordinært), and click «Bekreft avsetning».
5. When paying out all or part of the dividend from the bank, click «Bokfør utbetaling (2800/1920)», confirm «Utbetalingsdato», «Beløp (kr)» (defaults to remaining unpaid balance) and «Betalingskonto» (`1920`), and click «Bekreft utbetaling». Partial payouts change the status to «Delvis utbetalt» until «Gjenstående ubetalt» reaches 0,00 kr («Utbetalt»).
6. To reverse a payout, click «Reverser utbetaling» on that row under «Utbetalingshistorikk», write a reason of at least 10 characters, and click «Bekreft reversering». Once all payouts are reversed (or before any payout), click «Reverser avsetning» to reverse the `8920`/`2800` provision.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Utbytte gjelder aksjeselskap (AS)» | The company is registered as an ENK | Use «Gå til Private uttak» or record private withdrawals against `2060 Privatkonto` under «Betaling» |
| «Begrunnelsen må være minst 10 tegn.» | Bokføringsforskriften § 5-12 requires a documented reason for reversals | Write a short sentence explaining why the voucher is being reversed |
| Period or year locked error when booking or reversing | The target month is locked or the financial year is closed | Unlock the month on «Perioder og logg» (`/perioder/`) or reopen the year on «Årsavslutning» (`/arsavslutning/`) if årsregnskapet is not adopted |
| Cannot reverse dividend provision | One or more payouts are still active | Reverse every payout under «Utbetalingshistorikk» first, then click «Reverser avsetning» |

## Good to know

- Loan and dividend vouchers live in the `LAAN` journal and cannot be reversed from «Betaling»; always reverse them on «Lån og utbytte» so loan balances and dividend statuses stay accurate.
- Booking an AS ordinary dividend provision on `8920` before running «Årsavslutning» is handled cleanly: the year-end closing keeps `8920` as an equity disposition and transfers only the remaining profit to `8960`/`2050`.
- Remember to also report AS dividends per shareholder in «Aksjeeierbok» (`/aksjonaer/`) before filing Aksjonærregisteroppgaven (RF-1086).

## Related

- [Close a financial year](https://myntos.no/llms/help/opening-balance-and-year-end/close-a-financial-year.md)
- [Lock and unlock a month (periodelås)](https://myntos.no/llms/help/opening-balance-and-year-end/lock-and-unlock-a-month.md)
- [Keep the shareholder register (aksjeeierbok)](https://myntos.no/llms/help/shareholders/keep-the-shareholder-register.md)
- [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md)
- An agent with a key can do this through the API: [myntos-laan](https://myntos.no/llms/skills/myntos-laan.md)
