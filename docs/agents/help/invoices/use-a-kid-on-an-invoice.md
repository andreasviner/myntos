---
title: Use a KID on an invoice
description: How the KID payment reference works on invoices in Myntos, set automatically at issue, typed by hand, or left off, on the Faktura page. Use when someone asks what a KID is, how to put their own KID on an invoice, or how to remove it.
pages: /faktura/ /organisasjon/
skill: myntos-faktura
---

# Use a KID on an invoice

A KID is the number the customer types into their bank together with the
amount. It comes back with the payment and tells the seller which invoice was
paid. In Norway, receiving payments with KID requires an active **OCR agreement
(OCR-avtale)** on the seller's bank account with the bank (Nets): without one,
the customer's bank rejects KID payments.

When your bank account has «Kontoen har OCR-avtale (KID) i banken» enabled under
«Innstillinger for selskapet» → «Tilpasning» → «KID og OCR på faktura» (`/organisasjon/#kid`, or on the bank account row under `/organisasjon/#selskap`), Myntos turns KID on by
default for new domestic Norwegian NOK invoices and generates one at issue (foreign-currency and cross-border invoices default KID off because IBAN/international payments cannot carry a Norwegian KID). On new bank accounts the
default is «Unik KID (uten mønster)» with a fixed 10-digit length and Modulus 10
(no leading zeros, e.g. «5200546959»), so each invoice gets a unique reference
that never reveals invoice numbers or volume. You can also choose «Dato +
fakturanummer», «År + fakturanummer», or «Kun fakturanummer» with fixed or
variable length and Modulus 10 or 11. If you are switching from another
invoicing program with an existing OCR agreement, use «Bytter du fra et annet
fakturaprogram? Sjekk gammel KID» inside «KID-innstillinger» to paste one or two
old KIDs and detect your bank agreement's length and modulus automatically. When
the bank account does not have an OCR agreement enabled, «Bruk KID på fakturaen»
starts unticked so customers can pay with a regular payment message instead.

## They might ask

- «Hva er KID på fakturaen?»
- «Hvorfor er KID skrudd av på fakturaene mine?»
- «Hvordan aktiverer jeg OCR-avtale (KID) på bankkontoen?»
- «Hvordan bruker jeg min egen KID?»
- «Kan jeg sende faktura uten KID?»
- "What is the KID number on a Norwegian invoice?"

## Before they start

- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or «Eier» to create invoices.
- The role «Administrator» or «Eier» to enable «Kontoen har OCR-avtale (KID) i
  banken» on a bank account under «Innstillinger for selskapet» → «Tilpasning»
  (`/organisasjon/#kid`).

## Steps

1. If the bank account has an active OCR agreement with your bank (or while you
   are setting it up), expand **«KID og OCR på faktura»** under «Faktura» →
   «Innstillinger» (`/faktura/#kid`) or «Innstillinger for selskapet» →
   «Tilpasning» (`/organisasjon/#kid`), or press **«KID-innstillinger»** right
   beside «Bruk KID på fakturaen» under «Faktura» → «Avansert» (or under
   «Betalinger» → «OCR og camt.054» or the signed-in editor on
   `https://myntos.no/kid-og-ocr/`). Tick «Kontoen har
   OCR-avtale (KID) i banken» once your bank confirms activation, match
   «KID-stil» («Dato + fakturanummer», «År + fakturanummer», «Kun
   fakturanummer» or «Unik KID (uten mønster)»), «KID-lengde» (variable or fixed
   length, e.g. 10, 12, or 15 digits), and «Modulus (kontrollsiffer)» (MOD10 or
   MOD11) to your bank's OCR agreement, and press «Lagre KID-innstillinger».
2. Open «Faktura» in the top menu (`https://myntos.no/faktura/`), expand
   **«Avansert»** on the «Ny faktura» tab, and find «Bruk KID på fakturaen»
   (with «KID-innstillinger» and «Slik setter du opp OCR/KID i banken» beside
   it, opening `https://myntos.no/kid-og-ocr/`).
3. **Automatic (default when OCR is enabled on the chosen account):** leave it
   ticked. The grey «KID» field shows the number it will probably get, and the
   line under it explains the digits. It is set for good when the invoice is
   issued.
4. **Their own KID:** press «Endre selv» and type the number. «Bruk automatisk
   KID» goes back to the automatic one.
5. **No KID (default when OCR is not enabled on the chosen account):** leave
   «Bruk KID på fakturaen» unticked.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «KID på faktura krever en aktiv OCR-avtale på mottakerkontoen i banken. …» in the review | «Bruk KID på fakturaen» is ticked while the chosen receiving bank account does not have «Kontoen har OCR-avtale (KID) i banken» enabled | Untick «Bruk KID på fakturaen» if the account has no OCR agreement, or enable «Kontoen har OCR-avtale (KID) i banken» under `/organisasjon/#selskap` if it does |
| «KID fungerer bare ved innenlandske NOK-betalinger til norsk kontonummer, og er ikke kompatibelt med IBAN eller utenlandsbetaling. …» in the review | «Bruk KID på fakturaen» is ticked on a foreign-currency or foreign-buyer invoice | Untick «Bruk KID på fakturaen» so the international customer pays via IBAN/BIC using the invoice number as reference |
| «kontrollsifferet i KID-en … går ikke opp, verken etter mod10 eller mod11. …» in the review | The typed KID's check digit is wrong | Check the number, or press «Bruk automatisk KID». It is a warning, not a stop, but the customer's bank will probably refuse it |
| The preview number changes | Another invoice was issued first, or the date rolled over to a new day | Nothing to do; the number is only fixed at issue |

## Good to know

- Norwegian banks validate the recipient account against Nets' OCR registry when
  a payer enters a KID. If the account does not have an OCR agreement, the bank
  rejects the payment. Only enable «Kontoen har OCR-avtale (KID) i banken» once
  your bank confirms the OCR agreement is active.
- You can configure «KID-stil» («Unik KID (uten mønster)» [default], «Dato +
  fakturanummer», «År + fakturanummer» or «Kun fakturanummer»), fixed or
  variable «KID-lengde» (8–25 for unique non-pattern KIDs [default 10], 4–25
  digits for invoice-only, 6–25 with a year prefix, or 10–25 with a full date
  prefix), and «Modulus (kontrollsiffer)» («Modulus 10 (standard)» or «Modulus
  11») per bank account via «KID-innstillinger» on `/faktura/`, `/betalinger/`,
  `/kid-og-ocr/`, or under «Innstillinger for selskapet» → «Tilpasning»
  (`/organisasjon/#kid`) so Myntos's automatic KIDs match your bank's OCR
  agreement (for example DNB's fixed `KID 1/2/3 lengde` settings). You can also
  still type a custom KID manually on any single invoice («Endre selv»).
- An invoice issued earlier may have a different KID length, such as «18» or
  «000000000018». It keeps it, and it still works.
- The KID is the same whichever customer the invoice is to: the invoice
  number already says who it is.
- A credit note never gets a KID: nothing is paid on it.
- When the customer pays with the KID and the bank statement is imported,
  the bank line names the invoice, and «Før som innbetaling på faktura …»
  registers the payment from it:
  [Handle an invoice payment in the bank](https://myntos.no/llms/help/bank/handle-an-invoice-payment-in-the-bank.md).

## Related

- [Set up an OCR agreement (KID) with your bank](https://myntos.no/llms/help/bank/set-up-ocr-and-kid-with-your-bank.md)
- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- [How invoice numbers work](https://myntos.no/llms/help/invoices/understand-invoice-numbers.md)
- An agent with a key can set the KID through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
