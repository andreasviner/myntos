---
title: Understand the bank reconciliation
description: What the Bankavstemming page in Myntos shows - the movements on the account, which are reconciled (avstemt) and which are not, the suggested vouchers marked Trolig and Mulig, and the imported statements. Use when someone asks whether their books agree with the bank, what is missing, or what a line on the bank page means.
pages: /bank/
skill: myntos-bank
---

# Understand the bank reconciliation

Bank reconciliation (bankavstemming) means checking every movement on the
bank account against the books. On the page «Bankavstemming» each movement
from an imported statement is either reconciled («avstemt»), meaning a voucher
(bilag) in the books explains it, or not («ikke avstemt»). A movement that is
not reconciled is usually a payment nobody has entered yet, or one entered
with another amount. Reconciling only links the bank's line to the voucher;
it never changes what has been entered.

## They might ask

- «Stemmer regnskapet med banken?»
- «Hva mangler i regnskapet?»
- «Hva betyr «Trolig» og «Mulig» på banksiden?»
- "How do I see which payments are missing from my books?"

## Before they start

- At least one imported statement:
  [Import a bank statement](https://myntos.no/llms/help/bank/import-a-bank-statement.md).
- Any role can look. Only «Medlem», «Regnskapsfører», «Administrator» and «Eier» see the
  buttons that change anything.

## Steps

1. Open «Oversikt» in the top menu, and under the year's figures follow the
   link «Bankavstemming» (`https://myntos.no/bank/`).
2. Under «Bevegelser på kontoen», «Vis» chooses what is listed: «Ikke
   avstemt» (the default: what still needs attention), «Avstemt» or «Alle».
   When unmatched lines exist, a quick-filter bar («Alle», «Klar til 1-klikk»,
   «Overføringer», «Gebyr og renter», «Trenger bilag») and batch action strip
   let you clear routine items first, and each row shows a compact bank-account
   badge when the company has more than one bank account. The 10 newest
   movements are shown first; press «Vis flere» (or «Vis alle») at the bottom
   of the list to expand more, or use the search and date filters.
3. Each line shows the date the bank booked it, who paid or was paid (or the
   payment text directly when the bank stamps the company's own name as
   counterparty, or «Uten tekst fra banken»), any message and KID, and the
   amount, with + for money in and − for money out.
4. Under a line that is not reconciled, Myntos lists matching items when any
   are found:
   - Existing posted vouchers: «Trolig: bilag 2026-0004, …» (likely) or
     «Mulig: …» (possible), with reasons such as «Samme beløp og retning»,
     «Samme dato», «Navnet i banken stemmer med bilaget», «Teksten i banken går
     igjen i bilaget», and «KID-en står i beskrivelsen».
   - Open customer or supplier invoices matching KID, amount, or supplier name.
   - Unhandled incoming EHF invoices or receipts waiting in «Innboks»: «Trolig
     mottatt EHF …» / «Trolig bilag i Innboks …», with «Åpne PDF» / «Åpne
     vedlegg» and «Bokfør og avstem» (which opens the inline category/VAT form
     with optional «Les med KI» and posts the voucher, archives the receipt,
     and reconciles the line at once). When more than one Innboks match exists,
     extra candidates fold under «Vis … flere forslag fra Innboks».
   - Internal transfers between two of the company's own bank accounts:
     «Intern overføring» with «Avstem overføring» (and «Avstem alle (…)» in the
     top action strip). When the two accounts map to different GL accounts
     (e.g. `1920` and `1921`), Myntos posts one balanced transfer voucher and
     reconciles both lines; when both share the same GL account, both lines are
     paired directly with zero ledger clutter.
   - Routine bank/card fees and bank interest: «Bankgebyr» / «Renteinntekt» /
     «Rentekostnad» with «Bokfør» per line or «Bokfør alle (…)» in the top
     strip, which automatically groups same-day fees on the same account into
     one combined voucher (no separate receipt required).
   - Same-account card refund hints («Mulig refusjon av kjøp …» / «Mulig
     refundert …») when an exact opposite-amount merchant refund appears within
     45 days.
   - Optional KI triage (when KI is enabled): press «Foreslå … med KI» in the
     top strip to get «KI-forslag» cards for remaining unexplained lines with
     «Krever kvittering» / «Uten vedlegg» badges and «Bruk forslag» to prefill
     the booking form.
   - When no suggestion strip appears under a line, nothing in the books or
     Innboks fits automatically yet. Press «Før som nytt bilag» to book it
     directly (optionally dropping a receipt or picking an open document from
     «Innboks»), or open «Flere valg» for multi-invoice allocation, composite
     splitting, manual voucher linking, or «Bankdetaljer».
   What to do next:
   [Match a bank line to a voucher](https://myntos.no/llms/help/bank/match-a-bank-line-to-a-voucher.md)
   or
   [Post a voucher for a bank line](https://myntos.no/llms/help/bank/post-a-voucher-for-a-bank-line.md).
5. A reconciled line shows the badge «Avstemt mot bilag 2026-0004» (someone
   confirmed an existing voucher), «Ført fra denne linjen som bilag 2026-0004»
   (the voucher was entered from the bank line), «Ført samlet i bilag 2026-0004
   (3 linjer)» (grouped fees or split voucher), or «Intern overføring» (paired
   transfer between two of the company's own accounts).
6. Open the collapsible «Importerte kontoutskrifter» section at the bottom to
   list each imported statement: «Konto», «Periode», the bank's opening and
   closing balance («Inngående», «Utgående»), «Nye linjer» («12 av 15» when 3
   were already imported), and «Fil», the original file.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Ingen bevegelser å vise. Importer en kontoutskrift først.» | Nothing imported yet, or nothing under this filter | Import a statement, or choose «Alle» under «Vis» |
| «Alt som er importert, er avstemt.» | Every imported movement is explained | Nothing to do until the next statement |
| «Bilaget er reversert, så bevegelsen er ikke forklart lenger.» | The voucher it was matched to has been reversed since | Remove the match and match or enter the right one: [Remove a bank match](https://myntos.no/llms/help/bank/remove-a-bank-match.md) |
| «KID-en hører til faktura … til ….» | A customer paid an invoice the company issued. The note goes on to say whether the invoice is paid; «Før som innbetaling på faktura …» posts the payment | [Handle an invoice payment in the bank](https://myntos.no/llms/help/bank/handle-an-invoice-payment-in-the-bank.md) |
| No buttons on the lines, no import box | Their role is «Leser» | Ask a «Medlem» or more to do it |

## Good to know

- A suggestion always has exactly the same amount and direction, was paid
  through the bank account, and is dated from 14 days before to 7 days after
  the bank's date. «Trolig» is still a guess: two equal payments close
  together look the same, so the person decides.
- One bank line can be matched to a single suggested voucher («Bekreft»), to
  one or several existing posted vouchers even when dates differ («Koble til
  eksisterende bilag»), to several open customer or supplier invoices in one
  settlement («Fordel på flere fakturaer»), or split directly into a composite
  voucher («Del opp i sammensatt bilag»). One voucher can also be split across
  multiple bank lines under «Betalinger og remittering» (`/betalinger/`).
- Closing balances on each bank account can be compared directly against that
  account's mapped general-ledger account (such as `1920`, `1921`, or `2390`)
  under «Betalinger og remittering» (`/betalinger/`).

## Related

- [Import a bank statement](https://myntos.no/llms/help/bank/import-a-bank-statement.md)
- [Match a bank line to a voucher](https://myntos.no/llms/help/bank/match-a-bank-line-to-a-voucher.md)
- [Post a voucher for a bank line](https://myntos.no/llms/help/bank/post-a-voucher-for-a-bank-line.md)
- An agent with a key can read and reconcile through the API:
  [myntos-bank](https://myntos.no/llms/skills/myntos-bank.md)
