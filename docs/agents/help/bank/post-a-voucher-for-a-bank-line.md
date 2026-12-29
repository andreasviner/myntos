---
title: Post a voucher for a bank line
description: How a person enters a payment straight from a bank line that nothing in the books explains, with Før som nytt bilag on the Bankavstemming page in Myntos, taking the amount and date from the bank. Use when someone asks how to book a bank fee, interest or another transaction they see in the bank but have not entered.
pages: /bank/
skill: myntos-bank
---

# Post a voucher for a bank line

Some movements on the account were never entered: a bank fee, interest, a
payment someone forgot. From the bank line, Myntos can enter (post) the
voucher directly, with the amount, date and direction the bank states, and
link the two at once. **Posting is final.** Norwegian bookkeeping law makes a
posted voucher permanent; a mistake is corrected afterwards with a reversal,
never by editing or deleting it. Check the category and text before pressing
the button: there is no confirmation step.

## They might ask

- «Hvordan fører jeg et bankgebyr fra kontoutskriften?»
- «Hvordan fører jeg en innbetaling mot kundefordring (konto 1500) fra inngående balanse?»
- «Det står en betaling i banken som ikke er ført, hvordan fører jeg den?»
- «Hva gjør «Før som nytt bilag»?»
- "How do I book a bank transaction that isn't in my books yet?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- Be sure the payment is not already entered with another amount or date. If
  it is, correct that entry instead, or the payment is booked twice.
- If the line says «KID-en hører til faktura …», stop: it is a customer
  paying an invoice, and must not be entered as a new sale:
  [Handle an invoice payment in the bank](https://myntos.no/llms/help/bank/handle-an-invoice-payment-in-the-bank.md).

## Steps

1. Open «Oversikt» in the top menu, then the link «Bankavstemming»
   (`https://myntos.no/bank/`).
2. Under «Bevegelser på kontoen», with «Vis» on «Ikke avstemt», find the line.
   - If Myntos already matched an unhandled EHF or receipt waiting in «Innboks»
     («Trolig mottatt EHF …» or «Trolig bilag i Innboks …»), you can inspect it
     with «Åpne PDF» / «Åpne vedlegg», optionally click «Les med KI» (when KI
     is enabled), check «Kategori», «Mva-kode», and «Beskrivelse», and press
     **«Bokfør og avstem»** right on the card to book the voucher, archive the
     receipt, and reconcile the line in one step.
3. Otherwise press «Før som nytt bilag» under the line. A compact form opens.
4. Optional receipt or Innboks link:
   - Drop or pick 1-10 receipt files under «Slipp kvittering eller PDF her
     (valgfritt, maks 10 filer)» / «Velg kvittering». When KI is enabled for the
     company, Myntos automatically reads the dropped file with KI to pre-fill
     category, VAT code, party, and description (never posting automatically),
     or you can press «Les med KI» manually.
   - Or choose an unhandled item from «Eller koble til bilag i Innboks» to link
     and archive an existing EHF or uploaded/e-mailed receipt from «Innboks».
5. At «Hva var dette?», choose what the payment was, for example «Bank- og
   kortgebyr». Only categories going the same way as the money are offered.
   The hint under the field explains the chosen category.
   - When the company has open unlinked/opening-balance (`IB`) customer
     receivables (`1500`) or supplier payables (`2400`) matching the line,
     Myntos automatically surfaces a 1-click «Åpen kundefordring (konto 1500)»
     / «Åpen leverandørgjeld (konto 2400)» suggestion directly on the bank line
     with **«Før innbetaling (1500)»** / **«Før betaling (2400)»** so you can
     settle it without searching.
   - Or settle manually: choose **«Kundefordring (innbetaling, konto 1500)»**
     on an incoming line (or **«Leverandørgjeld (betaling, konto 2400)»** on an
     outgoing line) and select the customer or supplier; VAT locks to code `0`
     and Myntos shows how the payment updates their open balance.
   - Prefer picking an NS 4102 account number directly (such as `8079` Andre
     finansinntekter, `1500`, or `2400`)? Click **«Velg konto direkte»**
     beside the field to switch to a searchable NS 4102 account picker (your
     preference is remembered on your account and shared with Innboks; click
     **«Bruk kategori»** to switch back anytime). Standard NS 4102 accounts not
     yet in your company's chart are activated automatically when booked.
6. Check «Mva-kode», optional «Motpart (valgfritt)», and «Beskrivelse» (filled
   in from the bank text, receipt, or KI suggestion; edit it so it clearly says
   what the payment was).
7. Read «Beløp, dato og retning kommer fra banken: …». Those cannot be
   changed here.
8. Press «Før og avstem». The voucher is posted, any attached receipt or
   selected Innboks document is archived in the bilag archive, and the line says
   «Ført fra denne linjen som bilag …».
9. If you posted without attaching a receipt and get one later, attach it to
   the new voucher under «Bokfør» in the top menu: find the voucher number in
   the list and choose «Legg ved bilag».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Før som nytt bilag» | Their role is «Leser», or the line is already reconciled | Ask a «Medlem» or more; check «Vis» |
| «String should have at least 1 character» | «Beskrivelse» is empty | Write what the payment was |
| «konto … er deaktivert. Aktiver den i kontoplanen, eller velg en annen konto» | The category's account has been switched off in the chart of accounts | Choose another category, or ask a «Regnskapsfører», «Administrator» or «Eier» to reactivate the account: [Deactivate or reactivate an account](https://myntos.no/llms/help/chart-of-accounts/deactivate-an-account.md) |
| «selskapet var ikke mva-registrert …» | The category assumes VAT the company could not deduct on that date | Choose a category without VAT, or enter it under «Bokfør» with mva-kode 0 |
| «regnskapsåret … er avsluttet» | The bank's date is in a closed year | Nothing can be posted into a closed year |
| «selskapets første regnskapsår i Myntos er …» | The date is before the books in Myntos start | It belongs to the opening balance, not to Myntos's books |
| «banklinjen er allerede avstemt» | Someone reconciled the line meanwhile | Reload the page |

## Good to know

- The form defaults to the category's usual VAT code and account, and lets you
  pick another «Mva-kode», an optional «Motpart (valgfritt)», active
  dimensions, and 1-10 receipt files (or link an unhandled item from
  «Innboks») directly before pressing «Før og avstem». To book to a custom
  account you added to the chart of accounts (or any standard NS 4102 account),
  press «Velg konto direkte» right inside the form and search by account number
  or name.
- A posted voucher cannot be edited or deleted. If it was wrong:
  [Undo a voucher posted from a bank line](https://myntos.no/llms/help/bank/undo-a-voucher-posted-from-a-bank-line.md).
- If an AI with a key posts for the person, the voucher may wait for their
  approval under «Godkjenning» first:
  [Approve what an AI asks](https://myntos.no/llms/help/ai/approve-what-an-ai-asks.md).

## Related

- [Match a bank line to a voucher](https://myntos.no/llms/help/bank/match-a-bank-line-to-a-voucher.md)
- [Understand the bank reconciliation](https://myntos.no/llms/help/bank/understand-the-bank-reconciliation.md)
- An agent with a key can do this through the API:
  [myntos-bank](https://myntos.no/llms/skills/myntos-bank.md)
