---
title: Correct a posted voucher across journals
description: Why posted vouchers cannot be deleted in Myntos under bokføringsloven, and which page to use to reverse and replace a voucher depending on its journal (Betaling, Faktura, Leverandørfaktura, Manuelt bilag, Lønn, or Reise). Use when someone asks how to edit or delete a posted bilag.
pages: /bilag/ /kontantstrom/ /manuelt-bilag/
skill: myntos-bilag
---

# Correct a posted voucher across journals

Under Norwegian bookkeeping law (bokføringsloven § 9 and bokføringsforskriften § 5-12), a posted voucher is permanent accounting history and can never be edited in place or deleted. In Myntos, you always correct a posted voucher by reversing it (**motpostering**) and posting a replacement, and the exact button lives on the page that created the voucher.

## They might ask

- «Hvordan sletter eller endrer jeg et bokført bilag?»
- «Jeg førte på feil konto eller feil dato, hvordan retter jeg det?»
- «Hvor reverserer jeg et bilag jeg fant under Bilag?»
- "How do I edit or delete a posted voucher in Myntos?"

## Before they start

- They need the role «Medlem», «Administrator» or «Eier».
- Make sure the month of the voucher is not locked under «Periodelås og hendelseslogg» (`/perioder/`) and the financial year is still open.

## Steps

1. Open «Mer» → «Bilag» (`https://myntos.no/bilag/`) and expand the voucher row (or check its journal prefix):
   - **`KONTANT` / `KB` (Betaling):** Click «Rediger betaling →» inside the expanded voucher drawer on «Bilag» to open the entry directly in edit mode on «Betaling» (`/kontantstrom/`), or open «Betaling» and click «Rediger» (reverses and replaces in one step), «Endre mva-kode på flere» (bulk VAT code updates), or «Reverser» (reverses without replacement). You can also ask Myntos KI (`/ki/`) to propose a reversal and confirm with «Bekreft og reverser».
   - **`SALG` / `F` (Faktura):** Open «Faktura» (`/faktura/`) and issue a credit note (**kreditnota**): issued sales documents can only be corrected with a credit note (bokføringsforskriften § 5-2-7).
   - **`KJOP` / `LF` (Leverandørfaktura):** Open «Leverandørfakturaer» (`/leverandorfaktura/`) and reverse the supplier invoice.
   - **`MANUELT` / `M` (Manuelt bilag):** Click «Åpne under Manuelt bilag →» in the expanded drawer (or open `/manuelt-bilag/`), find the voucher, and click «Rett» or «Reverser» (or ask Myntos KI on `/ki/` to propose a reversal).
   - **`LONN` (Lønn):** Open «Lønn» (`/lonn/`) and click «Reverser lønnskjøring» with a written reason.
   - **`REISE` (Reise og kjørebok):** Open «Reise og kjørebok» (`/reise/`) and click «Reverser» with a written reason.
2. If you only need to reclassify an amount between two accounts without reversing the original receipt (for example moving a cost from `6800` to `6553`), you can also post a balanced reclassification entry under «Manuelt bilag» (`/manuelt-bilag/`).

## Good to know

- When you reverse a voucher on «Betaling» or «Manuelt bilag», Myntos keeps the original receipt PDF archived and links the original, reversal, and replacement vouchers together so auditors can follow the trail cleanly.

## Related

- [Correct a payment](https://myntos.no/llms/help/payments/correct-a-payment.md)
- [Credit an invoice](https://myntos.no/llms/help/invoices/credit-an-invoice.md)
- [Correct a manual voucher](https://myntos.no/llms/help/opening-balance-and-year-end/correct-a-manual-voucher.md)
