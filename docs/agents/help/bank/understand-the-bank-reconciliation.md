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
- Any role can look. Only «Medlem», «Administrator» and «Eier» see the
  buttons that change anything.

## Steps

1. Open «Oversikt» in the top menu, and under the year's figures follow the
   link «Bankavstemming» (`https://myntos.no/bank/`).
2. Under «Bevegelser på kontoen», «Vis» chooses what is listed: «Ikke
   avstemt» (the default: what still needs attention), «Avstemt» or «Alle».
   The newest movements come first.
3. Each line shows who paid or was paid (or the bank's text, or «Uten tekst
   fra banken»), the date the bank booked it, the payment message and any KID
   (a Norwegian payment reference), and the amount, with + for money in and
   − for money out.
4. Under a line that is not reconciled, Myntos lists matching items:
   - Existing posted vouchers: «Trolig: bilag 2026-0004, …» (likely) or
     «Mulig: …» (possible), with reasons such as «Samme beløp og retning»,
     «Samme dato», «Navnet i banken stemmer med bilaget», «Teksten i banken går
     igjen i bilaget», and «KID-en står i beskrivelsen».
   - Open customer or supplier invoices matching KID, amount, or supplier name.
   - Unhandled incoming EHF invoices or receipts waiting in «Mottatt»: «Trolig
     mottatt EHF …» / «Trolig bilag i Mottatt …», with «Åpne PDF» / «Åpne
     vedlegg», optional «Les med KI», and one-step «Bokfør og avstem» that
     posts the voucher, archives the receipt, and reconciles the line at once.
   - «Ingen ført betaling har samme beløp i nærheten av datoen.» means nothing
     in the books or Mottatt fits yet. You can still press «Før som nytt bilag»,
     drop a receipt or pick an open document from «Mottatt», and press «Før og
     avstem».
   What to do next:
   [Match a bank line to a voucher](https://myntos.no/llms/help/bank/match-a-bank-line-to-a-voucher.md)
   or
   [Post a voucher for a bank line](https://myntos.no/llms/help/bank/post-a-voucher-for-a-bank-line.md).
5. A reconciled line says «Avstemt mot bilag 2026-0004» (someone confirmed an
   existing voucher) or «Ført fra denne linjen som bilag 2026-0004» (the
   voucher was entered from the bank line).
6. «Importerte kontoutskrifter» at the bottom lists each imported statement:
   «Konto», «Periode», the bank's opening and closing balance («Inngående»,
   «Utgående»), «Nye linjer» («12 av 15» when 3 were already imported), and
   «Fil», the original file.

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
