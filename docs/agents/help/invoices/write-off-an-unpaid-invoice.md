---
title: Write off an unpaid invoice (tap på fordring)
description: How to write off an uncollectible open sales invoice on account 7830 (Tap på fordringer) directly from the Faktura page, automatically reclaiming output VAT (tap på krav, mval. § 4-7) without double-counting in Mva-justeringer, and how to reverse the write-off if the customer pays later.
pages: /faktura/
skill: myntos-purring
---

# Write off an unpaid invoice (tap på fordring)

When a customer will never pay an issued invoice (for example after bankruptcy, failed debt
collection, or a clearly uncollectible claim), you write off the remaining open receivable
as **tap på fordring** on account `7830`.

Doing this directly from «Faktura» closes the open receivable on `1500 Kundefordringer`
(linked to the invoice and customer), changes the invoice status to **«Tapsført»**, and
when the company is VAT-registered also reclaims the output VAT on `2710 Inngående mva`
marked as `tapPåKrav` (merverdiavgiftsloven § 4-7) so it flows straight into the
MVA-melding.

## They might ask

- «Kunden gikk konkurs, hvordan tapsfører jeg fakturaen?»
- «Hvordan bokfører jeg tap på fordring på en ubetalt faktura?»
- «Må jeg føre tap på krav under Mva-justeringer etter at jeg tapsførte fakturaen?»
- «Kunden betalte likevel etter at jeg tapsførte fakturaen, hva gjør jeg?»
- "How do I write off a bad debt on an invoice in Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- The invoice is issued and has an open balance («Ubetalt», «Delvis betalt», «Forfalt», or
  «Delvis betalt, forfalt»).
- To reclaim VAT under merverdiavgiftsloven § 4-7, the loss must be considered final
  («endelig konstatert tapt»).

## Steps

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`) and switch to
   the «Fakturaer» tab.
2. In the list «Utstedte fakturaer og utkast», click the unpaid invoice to open
   its detail card, then press **«Tapsfør fordring»**.
3. A card titled «Tapsfør fordring for faktura …» opens below the compact list,
   showing the original amount and the remaining open balance to be written off.
4. Fill in:
   - **«Tapsføringsdato»**: defaults to today (cannot be before the invoice date or in the
     future).
   - **«Krev tilbake mva (tap på krav, mval. § 4-7)»**: ticked by default when the company
     is VAT-registered. Untick only if the loss is not eligible for VAT reclamation.
   - **«Begrunnelse (valgfritt)»**: recommended; saved as the voucher's explanation under
     bokføringsforskriften § 5-12 (for example «Kunden er slått konkurs»).
5. Press **«Tapsfør fordring»**. Myntos posts the voucher, shows the voucher number, net
   loss on `7830`, and any VAT reclaimed on `2710`, and updates the invoice status to
   **«Tapsført»**.
6. Press **«Se bilaget i regnskapet»** to inspect the voucher, or **«Lukk»** to close the
   card.

## Do not book the same invoice again under Mva-justeringer

When **«Krev tilbake mva (tap på krav, mval. § 4-7)»** is ticked, Myntos already tags the
`7830` line(s) with `tapPåKrav` (codes `1`, `11`, `12`, `13` proportionally across the
invoice's VAT rates; reminder fees and default interest carry 0 % VAT). The MVA-melding
picks this up automatically. **Do not also enter the same invoice on «Mva-justeringer»**,
or the VAT deduction will be counted twice. Use «Mva-justeringer» only for receivables
that were not invoiced through Myntos (for example claims imported in an opening balance).

## If the customer pays anyway later

A write-off is a posted voucher and cannot be deleted. If the customer later pays:

1. Open «Bilag» (`/bilag/`) or «Bokfør» and find the «Tap på fordring» voucher.
2. Reverse the voucher (`Reverser`). Reversing it automatically reopens the invoice on
   «Faktura» and cancels the `tapPåKrav` VAT deduction.
3. Register the customer's payment on the invoice as usual:
   [Register a payment on an invoice](https://myntos.no/llms/help/invoices/register-a-payment-on-an-invoice.md).

## Related

- [Send a payment reminder or inkassovarsel](https://myntos.no/llms/help/invoices/send-a-payment-reminder.md)
- [Claim back VAT on a customer who never paid](https://myntos.no/llms/help/vat/claim-back-vat-on-a-customer-who-never-paid.md)
- An agent with a key can write off an unpaid invoice through the API:
  [myntos-purring](https://myntos.no/llms/skills/myntos-purring.md)
