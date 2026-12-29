---
title: Manage loans, amortization schedules and AS dividends
description: How a person registers bank loans or flexible shareholder loans, expands debt, books repayments and interest (with selectable interest account 8150, 8159, or 8130), inspects amortization schedules, and records AS dividend provisions (8920/2800) and payouts (2800/1920) on the Lån og utbytte page in Myntos. Use when someone asks how to register a loan, track debt to an owner, expand a loan, book avdrag and renter, or book utbytte in Myntos.
pages: /laan/
skill: myntos-laan
---

# Manage loans, amortization schedules and AS dividends

The «Lån og utbytte» page (`https://myntos.no/laan/`) has two tabs: «Lån og nedbetaling» for both flexible loans (such as shareholder loans / debt to owners with no fixed schedule) and scheduled business loans with amortization schedules, and «Utbytte (AS)» for aksjeselskap dividend resolutions, provisions, and payouts. All posted vouchers are recorded without VAT in the dedicated `LAAN` journal and can only be undone with a documented reversal (bokføringsloven).

## They might ask

- «Hvordan registrerer jeg et banklån eller aksjonærlån i Myntos?»
- «Hvordan fører jeg selskapets gjeld til eier uten nedbetalingsplan?»
- «Hvordan utvider jeg et lån fra eier i Myntos?»
- «Hvordan bokfører jeg avdrag, renter og gebyr på lån (for eksempel mot konto 8159)?»
- «Hvordan legger jeg påløpte renter til lånet eller fører dem på 2960?»
- «Hvordan bokfører jeg avsatt utbytte (8920/2800) og utbetaling av utbytte i et AS?»
- «Kan jeg ta ut utbytte i et ENK i Myntos?»
- "How do I book a flexible shareholder loan, bank loan, or AS dividend in Myntos?"

## Before they start

- Open «Mer» in the top menu → «Lån og utbytte» (`https://myntos.no/laan/`).
- Creating loans, expanding debt, booking drawdowns, repayments, interest, or dividends require the role «Medlem», «Regnskapsfører», «Administrator» or «Eier». A «Leser» or «Revisor» can view loans, schedules, dividends, and linked vouchers.
- The financial year and month for any posting or reversal date must be open (not closed under «Årsavslutning» or locked under «Periodelås og hendelseslogg»).

## Steps

### Register a flexible loan (such as debt to owner) or a scheduled loan

1. Open «Lån og utbytte» and stay on the «Lån og nedbetaling» tab.
2. Under «Registrer nytt lån», fill in «Navn på lån», «Långiver», «Lånetype» («Banklån», «Aksjonærlån» or «Annet lån»), «Gjeldskonto» (standard accounts `2220`, `2240`, `2255`, `2290`, `2380`, and `2915` are created automatically if missing), and «Rentekonto» (defaults to `8150`, with `8159` «Annen rentekostnad» mapped to SAF-T `8150`, `8130` for group companies, or any active `81xx` cost account).
3. Choose «Nedbetalingstype»:
   - **«Fleksibelt lån (ingen nedbetalingsplan)»** (auto-selected when choosing «Aksjonærlån»): hides term length, first due date, and monthly fee, defaults «Nominell årsrente (%)» to `0,00`, and allows «Startbeløp / hovedstol (kr)» to be `0,00` (or an existing opening balance).
   - **«Annuitetslån (fast terminbeløp)»**, **«Serielån (fast avdrag)»**, or **«Avdragsfritt (kun renter til forfall)»**: fill in «Hovedstol (kr)», «Nominell årsrente (%)», «Løpetid (måneder)», «Termingebyr (kr per mnd)», «Startdato», and «Første forfallsdato».
4. Optionally select «Motpart (valgfritt)» or enter «Notat / lånenummer (valgfritt)», then click «Registrer lån». No voucher is created yet, so existing loans already in the opening balance can be tracked without duplicating debt.
5. For scheduled loans, click «Vis nedbetalingsplan» on the loan card to inspect every period's avdrag, renter, gebyr, sum termin and restgjeld. Click «Skjul nedbetalingsplan» to close it.
6. Click «Dokumenter» (or «Dokumenter (n)») on a loan card to view or attach the signed loan agreement (for example a shareholder loan agreement) directly in «Dokumentarkiv» (`/dokumentarkiv/`).
7. To fix dates, interest rate, interest account, term length, repayment type, name, or notes on a registered loan, click «Rediger», adjust the fields, and click «Lagre endringer». Changing loan details updates future bookings and schedules without altering already-posted vouchers (`Gjeldskonto` is locked while active events exist, and `Hovedstol (kr)` is locked while an initial drawdown is active).
8. Every loan card also has a «Slett lån» button (for users with write access):
   - If the loan has no active booked events (either nothing was booked or all events are already reversed), click «Slett lån» and confirm with «Bekreft sletting».
   - If the loan has active booked events, click «Slett lån», review the list of active vouchers that will be reversed, enter at least 10 characters under «Begrunnelse for reversering (minst 10 tegn)», and click «Reverser bilag og slett lån». Myntos posts mirror reversals in journal `LAAN` and removes the loan atomically; all original and reversal vouchers stay in `LAAN`, and attached documents remain in «Dokumentarkiv».

### Book drawdown, expand debt, repay principal, or book interest and fees

1. **Initial drawdown** (for a new loan with non-zero starting principal): click «Bokfør utbetaling», confirm «Utbetalingsdato» and «Bankkonto» (default `1920`), and click «Bekreft utbetaling» (Debit `1920` / Credit liability account). Skip this step if the starting balance is already in your opening balance.
2. **Expand the loan** («Utvid lån»): whenever the owner lends more money or the loan is topped up, click «Utvid lån», enter «Dato», «Beløp (kr)», «Bankkonto» (`1920`), and optional «Beskrivelse (valgfritt)», then click «Bekreft utvidelse». Myntos posts Debit `1920` / Credit liability account and increases «Utvidet gjeld» and «Gjenstående hovedstol» (reopening a «Nedbetalt» loan back to «Aktivt»).
3. **Repayments / instalments**:
   - On a **flexible loan**, click «Bokfør nedbetaling», fill in «Betalingsdato», «Avdrag» and «Betalingskonto» (`1920`), optionally expand «Legg til renter eller gebyr i samme betaling» to include interest or fees in the same voucher, and click «Bokfør nedbetaling».
   - On a **scheduled loan**, click «Bokfør neste termin». The form pre-fills «Betalingsdato», «Avdrag», «Renter (kr)», «Rentekonto», and «Gebyr (konto 7770)» from the schedule; adjust any value to match the bank statement or switch «Type» between «Ordinær termin» and «Ekstra avdrag», then click «Bokfør betaling».
4. **Standalone interest and fees**: click «Renter og gebyr», enter «Dato», choose «Hvordan føres det?» («Betalt fra bank», «Lagt til lånet (øker gjelden)», or «Påløpt, ikke betalt (konto 2960)»), enter «Renter (kr)», verify «Rentekonto» (pre-filled from the loan), and optionally «Gebyr (konto 7770)» (for bank or capitalized settlement), then click «Bokfør renter og gebyr».
5. To undo any booked event, find the row under «Bokførte hendelser», click «Reverser», enter at least 10 characters under «Begrunnelse for reversering (minst 10 tegn, bokføringsforskriften § 5-12)», and click «Bekreft reversering».

### Record and pay out AS dividends

1. Switch to the «Utbytte (AS)» tab (`https://myntos.no/laan/#utbytte`).
2. If the company is an ENK, the page explains that sole proprietorships do not use `8920`/`2800` and links to «Før privatuttak under Bokfør» (`/kontantstrom/`) and «Uttak av egne gårdsprodukter (landbruk)» (`/private-uttak/`).
3. For an AS, under «Nytt utbyttevedtak (AS)», fill in «Regnskapsår», «Vedtaksdato», «Type utbytte» («Ordinært utbytte», «Tilleggsutbytte» or «Ekstraordinært utbytte»), «Samlet utbyttebeløp (kr)» and optional «Notat / generalforsamlingsprotokoll (valgfritt)», then click «Registrer utbyttevedtak». An unposted draft can be removed with «Slett utkast».
4. On the dividend card under «Utbyttevedtak og utbetalinger», click «Bokfør avsetning (8920/2800)», verify «Bokføringsdato» (defaults to `31.12` of the fiscal year for ordinary dividend, or the resolution date for tilleggsutbytte/ekstraordinært), and click «Bekreft avsetning».
5. When paying out all or part of the dividend from the bank, click «Bokfør utbetaling (2800/1920)», confirm «Utbetalingsdato», «Beløp (kr)» (defaults to remaining unpaid balance) and «Betalingskonto» (`1920`), and click «Bekreft utbetaling». Partial payouts change the status to «Delvis utbetalt» until «Gjenstående ubetalt» reaches 0,00 kr («Utbetalt»).
6. To reverse a payout, click «Reverser utbetaling» on that row under «Utbetalingshistorikk», write a reason of at least 10 characters, and click «Bekreft reversering». Once all payouts are reversed (or before any payout), click «Reverser avsetning» to reverse the `8920`/`2800` provision.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Utbytte gjelder aksjeselskap (AS)» | The company is registered as an ENK | Use «Før privatuttak under Bokfør» against `2060 Privatkonto` |
| «Begrunnelsen må være minst 10 tegn.» | Bokføringsforskriften § 5-12 requires a documented reason for reversals | Write a short sentence explaining why the voucher is being reversed |
| Cannot reverse an expansion or capitalized interest event | Active principal repayments rely on that added balance | Reverse the repayment event(s) first, then reverse the expansion or capitalized interest |
| Period or year locked error when booking or reversing | The target month is locked or the financial year is closed | Unlock the month on «Periodelås og hendelseslogg» (`/perioder/`) or reopen the year on «Årsavslutning» (`/arsavslutning/`) if årsregnskapet is not adopted |
| Cannot reverse dividend provision | One or more payouts are still active | Reverse every payout under «Utbetalingshistorikk» first, then click «Reverser avsetning» |

## Good to know

- Loan and dividend vouchers live in the `LAAN` journal and cannot be reversed from «Bokfør»; always reverse them on «Lån og utbytte» so loan balances and dividend statuses stay accurate.
- Account `8159` («Annen rentekostnad») automatically maps to Skatteetaten's SAF-T post `8150` («Annen rentekostnad») rather than `8159` («Annen garantikostnad»), so interest on shareholder loans reports cleanly in Næringsspesifikasjon.
- For short-term shareholder loans expected to be repaid within 12 months, you can choose `2915` («Kortsiktig gjeld til eiere og styremedlemmer», mapped to SAF-T `2910`) instead of long-term `2255`.
- Booking an AS ordinary dividend provision on `8920` before running «Årsavslutning» is handled cleanly: the year-end closing keeps `8920` as an equity disposition and transfers only the remaining profit to `8960`/`2050`.
- Remember to also report AS dividends per shareholder in «Aksjeeierbok» (`/aksjonaer/`) before filing Aksjonærregisteroppgaven (RF-1086).

## Related

- [Book a loan drawdown, expansions, repayments, and interest](https://myntos.no/llms/help/opening-balance-and-year-end/book-a-loan-drawdown-and-instalment.md)
- [Keep agreements and other documents in the document archive](https://myntos.no/llms/help/overview/keep-documents-in-the-archive.md)
- [Close a financial year](https://myntos.no/llms/help/opening-balance-and-year-end/close-a-financial-year.md)
- [Lock and unlock a month (periodelås)](https://myntos.no/llms/help/opening-balance-and-year-end/lock-and-unlock-a-month.md)
- [Keep the shareholder register (aksjeeierbok)](https://myntos.no/llms/help/shareholders/keep-the-shareholder-register.md)
- [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md)
- An agent with a key can do this through the API: [myntos-laan](https://myntos.no/llms/skills/myntos-laan.md)
