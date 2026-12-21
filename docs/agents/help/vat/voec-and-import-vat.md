---
title: Understand VOEC tax and import VAT for Norwegian businesses
description: Explains Norway's VOEC (VAT On E-Commerce) 25% consumer VAT on Alibaba, AliExpress, Amazon, and foreign webshops, why Norwegian businesses cannot deduct VOEC VAT, how to register your org. number to avoid VOEC, and how VAT-registered companies book import VAT (code 81) from Altinn customs declarations on /voec-og-importmva/ and /toll-og-mva/.
pages: /voec-og-importmva/ /toll-og-mva/ /innkommende/ /kontantstrom/
skill: myntos-utvidet
---

# Understand VOEC tax and import VAT for Norwegian businesses

Myntos publishes a dedicated public guide at
**VOEC og import-mva** (`https://myntos.no/voec-og-importmva/`), linked directly
from the AI analysis panel on **Innboks** (`/innkommende/`) and **Kontantstrøm**
(`/kontantstrom/`) whenever a receipt contains VOEC VAT (25 % «Sales tax») or
foreign-currency imports.

## They might ask

- «Hva er VOEC-mva, og hvorfor får jeg ikke mva-fradrag for 25 % Sales tax fra Alibaba eller AliExpress?»
- «Hvorfor ble en ordre på over 3 000 kr belastet med VOEC-mva?»
- «Hvordan unngår bedriften min VOEC-mva ved kjøp fra utlandet?»
- «Hvordan fører et mva-registrert selskap innførselsmva (kode 81) fra tolldeklarasjonen?»
- «Kan vi få tilbakebetalt VOEC-mva som allerede er betalt?»
- "Why can't I deduct the 25% Sales tax on my Alibaba receipt in Norway?"

## Key rules covered on `/voec-og-importmva/`

1. **VOEC is strictly for private consumers (B2C):**
   - Foreign marketplaces such as Alibaba (`VOEC ID: 2034638`), AliExpress,
     Amazon, and eBay collect 25 % Norwegian VAT at checkout on goods priced
     under **3 000 kr per individual item** (not per total order).
   - Businesses (*næringsdrivende*) are excluded from VOEC and are legally
     prohibited from deducting VOEC VAT as input VAT (`mva-fradrag`) on the
     MVA-melding.
   - Book VOEC-charged purchases with **`mva-kode 0`** so the full NOK amount
     debited from the bank is expensed for income-tax purposes. Only the
     marketplace/seller can refund wrongly charged VOEC VAT directly.
2. **How VAT-registered companies should buy physical goods from abroad:**
   - Register the company name and Norwegian `organisasjonsnummer` (with `MVA`)
     in the marketplace's Tax Information / VAT exemption settings so checkout
     charges **0 % VAT**.
   - Ensure the company name and `org.nr.` appear as consignee on the shipment
     so the carrier (DHL, Posten, UPS, FedEx) clears customs on the company's
     organisation number rather than a personal name.
   - Fetch the monthly Altinn customs declaration (*tolldeklarasjon*) under
     **Toll og mva** (`/toll-og-mva/`) and report **mva-kode 81** (25 %
     calculated and deducted simultaneously = **0 kr net VAT cost**).
3. **Valid supporting documents and exact NOK amounts:**
   - Payment-alert e-mails without product details (for example showing
     `Item subtotal USD 0.00`) do not satisfy *bokføringsforskriften* § 5-1-1
     nr. 3. Download the actual Commercial Invoice or Tax Invoice PDF before
     booking.
   - When the company has synced bank transactions (PSD2 or imported bank
     statements), Myntos AI automatically looks up the actual charged NOK
     amount (including card fees and FX spread) instead of relying solely on
     Norges Bank's mid-rate.

## Related

- [Book customs declarations (codes 81–85), proportional VAT, MVA-kompensasjon and OSS/VOEC](https://myntos.no/llms/help/vat/book-customs-declarations-and-proportional-vat.md)
- [What a receipt or invoice (bilag) must legally show](https://myntos.no/llms/help/payments/what-a-legal-receipt-must-show.md)
- [Receive invoices by e-mail](https://myntos.no/llms/help/invoices/receive-invoices-by-email.md)
