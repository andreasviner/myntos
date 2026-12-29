---
title: Split a bank line into a composite entry
description: How to book a single bank statement line directly into a multi-line composite entry («Sammensatt bilag») using «Del opp i sammensatt bilag» on the Bankavstemming page in Myntos, for farm settlements (Tine, Fatland, Felleskjøpet) or payment-service payouts less fees (Vipps, Stripe). Use when one bank transfer combines sales and deductions or spans multiple categories.
pages: /bank/
skill: myntos-bank
---

# Split a bank line into a composite entry

Some bank movements are the net of several lines on one settlement: a dairy or
slaughterhouse settlement from Tine, Fatland or Felleskjøpet (milk or meat sold
minus levies, cooperative share and feed set off against the payout), or a
Vipps or Stripe payout where the fee was deducted before the money reached your
account. «Del opp i sammensatt bilag» on «Bankavstemming» lets you enter each
line with its own category, VAT code and dimensions, verifies that the net
matches the bank line to the exact øre, posts the composite voucher on the
bank's booking date, and reconciles the line in one atomic step.

## They might ask

- «Hvordan fører jeg et Tine-oppgjør eller Fatland-oppgjør direkte fra banklinjen?»
- «Vipps trakk gebyr før utbetalingen, hvordan deler jeg opp banklinjen?»
- «Kan jeg lage et sammensatt bilag rett fra Bankavstemming?»
- "How do I split a bank line into multiple categories and VAT codes?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- An unmatched bank line under «Bevegelser på kontoen» on «Bankavstemming»
  (`https://myntos.no/bank/`).
- For farm settlement categories (milk, meat, grain, levies, cooperative shares
  and feed), make sure «Landbruk» is switched on under «Kontoplan».

## Steps

1. Open «Bankavstemming» (`https://myntos.no/bank/`) and find the unmatched
   bank line.
2. Open «Flere valg» on the line and press «Del opp i sammensatt bilag».
3. Check «Beskrivelse» (pre-filled from the bank line) and optionally pick
   «Motpart for hele bilaget (valgfritt)».
4. For each trade in the settlement, pick «Kategori» (grouped into incoming and
   outgoing categories, including farm categories when «Landbruk» is active),
   enter «Brutto beløp (kr)», and adjust «Mva-kode (valgfritt)», any active
   dimension or «Linjetekst (valgfritt)».
5. Press «Legg til linje» to add more rows (or «Fjern linje» to remove extra
   rows; a composite entry requires at least two lines).
6. Check the summary bar: «Netto av linjene» must equal «Banklinje», so
   «Differanse» reads `0,00 kr (går opp)`.
7. Press «Bokfør sammensatt bilag». The voucher is posted on the bank line's
   booking date and the line immediately moves to reconciled.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Bokfør sammensatt bilag» stays disabled | Fewer than two valid lines are filled in, or «Netto av linjene» does not match «Banklinje» to the exact øre | Check each line's amount and whether deductions use an outgoing category (`Ut fra konto`) while sales use an incoming category (`Inn på konto`) |
| Farm categories like «Melk» or «Trekk: omsetningsavgift» do not appear in «Kategori» | The «Landbruk» add-on is not enabled for this company | Turn on «Landbruk» on «Kontoplan» (`https://myntos.no/kontoplan/`), then reload «Bankavstemming» |
| «Måneden er låst» | The bank line's booking date falls in a locked accounting period | Unlock the period under «Periodelås og hendelseslogg» before posting |

## Good to know

- Remember to attach the settlement document (avregning from Tine, Fatland,
  Vipps or Stripe) to the new voucher under «Kontantstrøm» or «Bilag» so the
  primary documentation sits with the entry.
- To undo a composite voucher posted from a bank line, reverse it and remove
  the match:
  [Undo a voucher posted from a bank line](https://myntos.no/llms/help/bank/undo-a-voucher-posted-from-a-bank-line.md).

## Related

- [Post a voucher for a bank line](https://myntos.no/llms/help/bank/post-a-voucher-for-a-bank-line.md)
- [Set up bank rules and confirm posting suggestions](https://myntos.no/llms/help/bank/set-up-bank-rules.md)
- An agent with a key does the same through the API:
  [myntos-bank](https://myntos.no/llms/skills/myntos-bank.md)
