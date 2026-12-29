---
title: Apply line discounts and document discounts on invoices and quotes
description: How a person applies percentage discounts per line (Rabatt %) or a whole-invoice discount (Fakturarabatt / Dokumentrabatt) in percent or fixed amount on /faktura/ and /tilbud/, and how VAT is calculated. Use when someone asks how to give a rabatt on an invoice or quote in Myntos.
pages: /faktura/ /tilbud/
skill: myntos-faktura
---

# Apply line discounts and document discounts on invoices and quotes

Myntos supports both **line-level percentage discounts** («Rabatt %» on each
line) and **whole-document discounts** («Fakturarabatt» on `/faktura/` and
«Dokumentrabatt» on `/tilbud/`), as either a percentage or a fixed amount ex.
VAT. VAT is always calculated automatically on the discounted net amount.

## They might ask

- «Hvordan legger jeg inn rabatt på en faktura eller et tilbud?»
- «Kan jeg gi rabatt på bare en linje, eller på hele fakturaen?»
- «Hvordan beregnes mva når jeg gir fakturarabatt?»
- «Kan jeg gi fast kronebeløp i rabatt på fakturaen?»
- "How do I add line or invoice discounts in Myntos?"

## Before they start

- Editing invoice drafts requires «Salg og faktura», «Medlem», «Regnskapsfører»,
  «Administrator», or «Eier» (editing quote drafts also allows «Tilbud og ordre»).
- Discounts can only be added or changed while the invoice is a draft (before
  pressing «Utsted fakturaen»).

## Steps

### Line discount (percentage per line)

1. Open `https://myntos.no/faktura/` (or `https://myntos.no/tilbud/`).
2. Under «Linjer», fill in «Beskrivelse», «Antall», «Pris eks. mva», and enter
   the discount percentage in «Rabatt %» (for example `10` for 10 % off that
   line).
3. Check the line's «Sum eks. mva» and the VAT summary below: the discount is
   deducted before VAT is computed.

### Whole-invoice or whole-quote discount

1. On `/faktura/`, expand **«Avansert»** on the «Ny faktura» tab and find
   «Fakturarabatt» (on `/tilbud/`, find «Dokumentrabatt» below the lines
   table).
2. Choose one of the three modes:
   - «Ingen»: no document-level discount.
   - «Prosent (%)»: enter a percentage in «Rabatt» to discount the entire
     document net total.
   - «Beløp eks. mva (kr)»: enter a fixed amount ex. VAT in «Rabatt» (in the
     selected invoice currency).
3. Review the «Fakturarabatt» row in the totals block and press «Se over
   fakturaen» (or «Lagre utkast» on `/tilbud/`) to verify the final net, VAT,
   and gross totals before issuing.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Need to give a discount after the invoice is already issued | Issued invoices are immutable under bokføringsforskriften | Issue a partial credit note via «Krediter» for the discount amount instead of editing the issued invoice |
| Invoice mixes multiple VAT rates (e.g. 25 % and 15 %) with a fixed «Fakturarabatt» | Fixed document discounts are allocated proportionally across the VAT bases so the VAT return stays exact | Inspect the VAT breakdown on «Se over fakturaen», or use per-line «Rabatt %» if the discount applies only to one VAT rate |

## Good to know

- You can combine line-level «Rabatt %» and a document-level «Fakturarabatt»:
  line discounts apply first, then the document discount applies to the
  remaining subtotal.
- When converting a «Tilbud» or «Ordrebekreftelse» to an invoice, both line
  discounts and «Dokumentrabatt» carry over automatically.

## Related

- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- [Create and send a quote](https://myntos.no/llms/help/invoices/create-and-send-a-quote.md)
- [Credit an invoice](https://myntos.no/llms/help/invoices/credit-an-invoice.md)
- An agent with a key can include line and document discounts through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
