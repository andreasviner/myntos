---
title: Set up bank rules and confirm posting suggestions
description: How to create per-company bank rules («Bankregler») or add the built-in starter rules on the Bankavstemming page in Myntos, review «Regelforslag» on unmatched bank lines, and post them one by one or in a confirmed batch. Use when someone asks how to automatically suggest categories for recurring bank fees, interest or subscriptions during bank reconciliation.
pages: /bank/
skill: myntos-bank
---

# Set up bank rules and confirm posting suggestions

Bank rules («Bankregler») recognise recurring movements on an imported bank
statement, such as monthly account fees, card fees, or bank interest, and show
a ready-made posting proposal («Regelforslag») right on the unmatched bank
line. Rules only suggest; nothing is ever booked automatically when you import
a statement. You review each suggestion and press «Bokfør forslag» (or confirm
all suggested lines together with «Bokfør alle forslag»).

## They might ask

- «Hvordan setter jeg opp bankregler for gebyr og renter?»
- «Kan Myntos foreslå kategori automatisk på banklinjene?»
- «Hva gjør «Legg til standardregler» under Bankregler?»
- "How do I set up bank rules to book recurring fees on the bank page?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier» to add, edit or apply rules.
  A «Leser» can see existing rules and proposals but cannot change or book
  them.
- A bank statement imported on «Bankavstemming» (`https://myntos.no/bank/`).

## Steps

### Start quickly with the built-in rules

1. Open «Bankavstemming» (`https://myntos.no/bank/`) and open the collapsible
   «Bankregler» section below the movements list.
2. Press «Legg til standardregler». Myntos adds starter rules for «Bankgebyr»,
   «Kontohold», «Renteinntekt» and «Rentekostnad» (skipping any that already
   exist).
3. Unmatched bank lines whose text matches one of the active rules now display
   a «Regelforslag» box.

### Create your own bank rule

1. Open the «Bankregler» section and press «Ny bankregel».
2. Fill in «Navn» and «Prioritet» (the lowest number runs first when more than
   one rule could match).
3. Choose «Retning» («Ut fra konto», «Inn på konto» or «Inn og ut») and
   «Kategori».
4. Enter at least «Tekst inneholder» or «Motpart inneholder» (matched as plain
   text without distinguishing upper and lower case). Optionally narrow the
   rule with «Minstebeløp (kr, valgfritt)» and «Maksbeløp (kr, valgfritt)».
5. Optionally set «Mva-kode (valgfritt)», «Motpart (valgfritt)», any active
   company dimension, and «Beskrivelsesmal (valgfritt)» (supports `{motpart}`,
   `{melding}`, `{tekst}`, `{dato}` and `{belop}`). If you leave «Mva-kode
   (valgfritt)» on «Ingen mva – kode 0 (standard uten kvittering)», the rule
   always suggests and posts with VAT code `0` (no VAT deduction), because a
   bank line by itself is not a VAT voucher.
6. Press «Lagre bankregel».

### Confirm and post suggestions

1. Under «Bevegelser på kontoen», review the «Regelforslag» on an unmatched
   line and press «Bokfør forslag», then confirm in the dialog.
2. When several unmatched lines have rule proposals, a summary bar appears at
   the top of the list. Press «Bokfør alle forslag» to review the list and
   confirm posting all of them atomically in one step.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| A line has no «Regelforslag» even though a rule matches its text | An existing voucher suggestion, an open customer invoice KID match, an open supplier invoice match, an open subledger match, an Innboks receipt, or an internal transfer between your own bank accounts already takes precedence | Confirm, settle, or reconcile the real match instead so nothing is double-booked |
| «det finnes allerede en bankregel (…) med de samme treffkriteriene» | Another bank rule on this company already uses the exact same direction, text, counterparty, and amount criteria | Edit or reuse the existing rule instead of saving a duplicate |
| «en bankregel for leverandørgjeld (2400) må ha en valgt leverandør» (or `1500` customer) | Rules targeting subledger control accounts `1500` or `2400` require a fixed customer or supplier | Choose the customer or supplier under «Motpart (valgfritt)» |
| «Fyll inn minst tekstfilter eller motpart, så regelen ikke treffer alle linjer.» | Neither «Tekst inneholder» nor «Motpart inneholder» was filled in | Add a text or counterparty keyword that identifies the payment |
| «Kategorien går motsatt vei av retningen på regelen.» | The chosen category is an income type on an outgoing rule, or vice versa | Match «Retning» and «Kategori» |
| «Måneden er låst» when pressing «Bokfør forslag» | The bank line's booking date falls in a locked accounting period | Unlock the period under «Periodelås og hendelseslogg» first if you need to post there |

## Good to know

- Pausing («Paus») or deleting («Slett») a bank rule never touches vouchers
  that were already posted from it.
- To undo a voucher booked from a rule, reverse it and remove the match:
  [Undo a voucher posted from a bank line](https://myntos.no/llms/help/bank/undo-a-voucher-posted-from-a-bank-line.md).

## Related

- [Post a voucher for a bank line](https://myntos.no/llms/help/bank/post-a-voucher-for-a-bank-line.md)
- [Understand the bank reconciliation](https://myntos.no/llms/help/bank/understand-the-bank-reconciliation.md)
- An agent with a key does the same through the API:
  [myntos-bank](https://myntos.no/llms/skills/myntos-bank.md)
