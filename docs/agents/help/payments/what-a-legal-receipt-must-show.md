---
title: What a receipt or invoice (bilag) must legally show
description: Checklist of what Norwegian bookkeeping law (bokføringsloven § 10, bokføringsforskriften §§ 5-1-1, 5-5-1, 5-5-2, 7-2, and merverdiavgiftsloven § 15-10) legally requires on a purchase receipt, supplier invoice, or e-mail receipt, including sender/seller, receiver/buyer (and the 1 000 kr rule), date, document number, description, total sum, VAT breakdown, VOEC, and customs declarations. Use when someone asks what a receipt or bilag must contain, whether an e-mail receipt or card slip is legally valid, or what is needed to deduct VAT.
pages: /kontantstrom/ /innkommende/ /leverandorfaktura/ /bilag/
skill: myntos-innkommende-efaktura
---

# What a receipt or invoice (bilag) must legally show

Every expense or purchase booked in Myntos must be backed by valid
documentation (**bilag** / *kjøpsdokumentasjon*, bokføringsloven § 10 and
bokføringsforskriften § 5-5-1). Whether the document arrives as an EHF
e-invoice, a PDF, a photo of a paper receipt, or an HTML e-mail receipt
converted to PDF in **Innboks**, Norwegian law looks at the **contents** of the
document, not just the file format: **seller (sender)**, **buyer (receiver)**,
**date and document number**, **what was bought**, **delivery time/place**,
**total sum and currency**, and **VAT specification**.

## They might ask

- «Hva må stå på en kvittering eller faktura for at den skal være et gyldig bilag?»
- «Hvilke lovpålagte opplysninger må et bilag vise (avsender, selger, mottaker, kjøper, dato, sum, mva)?»
- «Må firmanavnet vårt stå på kvitteringen? Hva er 1 000-kronersgrensen?»
- «Er en e-postkvittering uten PDF eller en bankterminalkvittering nok som bilag?»
- «Hva kreves for å få fradrag for norsk mva på et kjøp?»
- «Kan vi trekke fra 25 % Sales tax (VOEC) fra Alibaba eller utenlandske nettbutikker?»
- "What is legally required on a receipt or invoice in Norway?"

## Mandatory fields on a purchase receipt or invoice (§ 5-5-1 / § 5-1-1)

Check that the document clearly shows all of the following before booking it:

| Field | What must be shown | Common pitfall |
| --- | --- | --- |
| **Seller (avsender / selger)** | Legal company name and 9-digit Norwegian `organisasjonsnummer`, followed by **`MVA`** if VAT-registered in Norway (`§ 5-1-1 nr. 2`, `§ 5-1-2`). Foreign suppliers must show legal company name and address. | Only a contact person's name, or a marketplace footer disclaiming responsibility as seller. Download the actual Commercial Invoice / tax invoice PDF instead. |
| **Buyer (mottaker / kjøper)** | Your company's legal name and address, or organisation number (`§ 5-1-1 nr. 2`). | Addressed only to a private individual on purchases over **1 000 kr inkl. mva** (see the 1 000 kr rule below). |
| **Date and document number** | Issue date (`fakturadato` / `dokumentasjonsdato`) and invoice or receipt number (`dokumentnummer`, `§ 5-1-1 nr. 1`). | Order confirmation without an invoice/receipt number or date. |
| **What was bought** | Clear description of the goods or services, quantity, and unit price or scope (`ytelsens art og omfang`, `§ 5-1-1 nr. 3`). | A payment alert saying only `"Item subtotal USD 0.00"` or a bank card slip that shows only the amount paid. |
| **Time and place of delivery** | Delivery date or service period and delivery place, when different from the issue date or buyer address (`§ 5-1-1 nr. 4`). | Missing service period on multi-month subscriptions or missing delivery date on goods. |
| **Total sum and payment terms** | Total amount payable (`sum` / `vederlag`), currency, and due date (`forfallsdato`) for invoiced credit purchases (`§ 5-1-1 nr. 5`). | Showing only a partial deposit without the total or currency. |
| **VAT specification (mva)** | Taxable, 0 %-rated, and exempt amounts specified and summed per VAT rate (`§ 5-1-1 nr. 6`, `§ 5-1-5`). If a Norwegian VAT invoice is issued in foreign currency, the VAT amount must also be stated in **NOK**. | Missing VAT split or missing `MVA` behind the seller's org. nr., which blocks Norwegian input VAT deduction (`mval. § 15-10`). |

## Buyer name: the 1 000 kr rule (kontantkjøp)

- **Cash or card purchases up to 1 000 kr inkl. mva (`§ 5-5-1` / `§ 5-3-2a`):**
  A normal cash-register receipt without your company's name is valid, **unless**
  the goods are bought for resale or as direct input goods in the business.
- **Purchases over 1 000 kr inkl. mva, or any invoiced credit purchase:**
  Your company's name and address (or `organisasjonsnummer`) should appear as
  buyer on the invoice or receipt. If a receipt over 1 000 kr only shows an
  employee's personal name, ask the supplier for an invoice addressed to the
  company (or download the B2B invoice from their portal).

## Special cases (e-mail receipts, foreign purchases, VOEC, and imports)

- **E-mail receipts without a PDF attachment (`§ 7-2`):** Converting an HTML or
  plain-text e-mail receipt into an immutable A4 PDF (as Myntos does in
  **Innboks** while archiving the raw `.eml` and full 64-character SHA-256) is
  legally valid for format and 5-year storage (`§ 7-2`, `bfl. § 13`), **as long
  as the e-mail itself contains the required fields above**. If the e-mail only
  confirms a payment without seller entity, buyer (> 1 000 kr), item details, or
  VAT breakdown, download the actual invoice PDF from the supplier's portal and
  attach it.
- **Norwegian VAT deduction (`merverdiavgiftsloven § 15-10`):** To claim input
  VAT (`mva-kode 1`, `11`, `13`, etc.), the document must be a valid sales
  document showing the seller's `org.nr. + MVA`, specified VAT rate/amount, and
  buyer over 1 000 kr. Without that, book the full gross amount with
  `mva-kode 0` (or get a proper invoice first).
- **Foreign digital services (SaaS, software, cloud):** A foreign receipt
  showing seller, date, what was bought, and total sum + currency is enough for
  booking the cost. VAT-registered companies report reverse-charge VAT
  (`mva-kode 86`). See
  [Book foreign software subscriptions and reverse-charge VAT](https://myntos.no/llms/help/payments/book-foreign-software-and-reverse-charge-vat.md).
- **Foreign marketplace 25 % «Sales tax» (VOEC):** Platforms such as Alibaba or
  AliExpress sometimes charge 25 % Norwegian VOEC VAT at checkout. VOEC is
  consumer (B2C) VAT and **cannot be deducted** (`mval. § 15-10`). Book the full
  gross amount with `mva-kode 0`, and register your company's `org.nr.` with the
  platform for B2B tax exemption on future orders. See the dedicated guide on
  `/voec-og-importmva/` ([Understand VOEC tax and import VAT for Norwegian businesses](https://myntos.no/llms/help/vat/voec-and-import-vat.md)).
- **Importing physical goods from abroad (`§ 5-5-2`):** The foreign supplier
  invoice or e-mail alone is **not** sufficient to deduct or report import VAT
  (`mva-kode 81`). You must also attach the **tolldeklarasjon /
  innførselsdeklarasjon** from Tolletaten (Altinn) or the courier's customs
  specification (for example from DHL, Posten, or Bring).
- **Card-terminal slips and bank statements:** A bank line or card slip proves
  that a payment left the account, not what was purchased or what VAT applied.
  Always attach the itemised receipt or invoice alongside it (you can attach
  multiple files to one payment in Myntos).

## Retention (oppbevaringsplikt)

- Under **bokføringsloven § 13**, all primary vouchers (`primærdokumentasjon`,
  including attached PDFs, receipt photos, EHF XML, and archived `.eml` files)
  must be kept intact and readable for **5 years** after the end of the
  financial year (and **10 years** for real-estate VAT adjustment
  documentation). Posted vouchers in Myntos are immutable and never deleted.

## Related

- [Receive invoices by e-mail](https://myntos.no/llms/help/invoices/receive-invoices-by-email.md)
- [Record a payment from a receipt](https://myntos.no/llms/help/payments/record-a-payment-from-a-receipt.md)
- [Record a payment without a receipt](https://myntos.no/llms/help/payments/record-a-payment-without-a-receipt.md)
- [Register a supplier invoice](https://myntos.no/llms/help/invoices/register-a-supplier-invoice.md)
- [Book foreign software subscriptions and reverse-charge VAT](https://myntos.no/llms/help/payments/book-foreign-software-and-reverse-charge-vat.md)
