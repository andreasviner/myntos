---
title: Set up an OCR agreement (KID) with your bank
description: How to order a Norwegian OCR (KID) agreement in DNB, SpareBank 1, Nordea, Handelsbanken, Danske Bank, BN Bank, Cultura Bank, Landkreditt Bank, Sparebanken Norge, or Folio, choose matching KID lengths and modulus, avoid bank fee pitfalls, and enable OCR on a bank account in Myntos. Use when someone asks how to start receiving KID payments, why KID payments fail with INVALID_OCR, or how to fill out their bank's OCR order form for Myntos.
pages: /kid-og-ocr/ /organisasjon/ /faktura/ /betalinger/
skill: myntos-betalinger
---

# Set up an OCR agreement (KID) with your bank

To receive customer invoice payments with a Norwegian KID reference, the
receiving bank account must have an active **OCR agreement (OCR-avtale)** with
the bank (registered in Mastercard Payment Services, formerly Nets). Without an
active OCR agreement, or when the KID length or modulus disagrees with the bank
contract, the buyer's bank rejects the payment (often with `INVALID_OCR`). That
is why Myntos leaves KID off by default until you explicitly enable «Kontoen har
OCR-avtale (KID) i banken» under «Innstillinger for selskapet» → «Tilpasning»
(`/organisasjon/#kid`). A full public guide is also available at
`https://myntos.no/kid-og-ocr/` (linked from «Slik setter du opp OCR/KID i
banken» on `/faktura/`, `/organisasjon/#kid`, and `/betalinger/`).

## They might ask

- «Hvordan får jeg KID på fakturaene mine i Myntos?»
- «Hvordan bestiller jeg OCR-avtale i DNB, SpareBank 1 eller Nordea?»
- «Kunden får feilmelding INVALID_OCR når de betaler med KID»
- «Hvilken KID-lengde og modulus skal jeg fylle inn i DNB for Myntos?»
- «Hva skal jeg velge som ERP / regnskapssystem når Myntos ikke står på listen?»
- «Koster det penger når noen betaler uten KID til en OCR-konto?»
- "How do I set up a Norwegian OCR/KID agreement with my bank for Myntos?"

## Before they start

- The role «Administrator» or «Eier» in Myntos to edit bank accounts under
  «Innstillinger for selskapet» (`/organisasjon/#selskap`):
  [Add a bank account](https://myntos.no/llms/help/company-and-access/add-a-bank-account.md).
- Administrator or signing authority (daglig leder / signaturrett) in the
  company's Norwegian online business bank (nettbank bedrift).
- Check whether the company actually needs KID: sending a handful of invoices a
  month works at 0 kr bank fee without OCR by having buyers put the invoice
  number in the regular payment message field.

## Costs and the «Innbetaling uten KID» fee catch

Typical Norwegian bank pricing for an OCR agreement (always verify the bank's
current price list; see `https://myntos.no/bankpriser/#kid`):

- **Setup fee:** typically around 300 to 500 kr (up to 600 kr at some large
  banks).
- **Monthly fee:** typically around 80 to 110 kr/month per account with OCR.
- **Per incoming KID payment:** typically around 2.00 to 2.50 kr per transaction.
- **Important fee catch («Innbetaling uten KID», ~2.50 kr):** On modern bank
  agreements such as DNB's *Innbetalingsavtale*, a fee of roughly 2.50 kr
  applies to *every* external incoming transfer to that account that does not
  carry a KID (refunds, non-KID transfers, VAT refunds, Vipps or Stripe
  payouts). Internal transfers between your own accounts in the same bank are
  normally 0 kr. If you receive many non-KID incoming transfers, opening a
  dedicated sub-account solely for customer KID invoices can save bank fees.

## Choosing KID format, length and modulus (bank vs. Myntos)

Norwegian banks and Nets almost always require **fixed KID lengths** (for
example DNB provides three slots: `KID 1 lengde`, `KID 2 lengde`, `KID 3
lengde`), not "variable length". Choose one of these clean setups so the bank
agreement and Myntos match:

1. **Fixed length (recommended; Myntos default is unique 10-digit KID):**
   - **Unique non-pattern KID (default in Myntos):** «Unik KID (uten mønster)»,
     fixed **10** digits by default (the most common length in Norwegian banks;
     any fixed length from 8 to 25 digits is supported), and **Modulus 10** (or
     **Modulus 11**), e.g. `5200546959`. Generates a unique opaque KID per
     invoice at issue without exposing invoice numbers, dates, or volume; banks
     only verify the registered length and check digit. Enter just `10` (or
     your chosen length) in `KID 1 lengde` and leave `KID 2` and `KID 3` blank.
   - **Date + invoice number:** «Dato + fakturanummer», fixed **12** (covers
     sequential invoices 1 to 999, e.g. `202612130429`) or **15** digits (covers
     up to 999 999 invoices, e.g. `202612130000423`), and **Modulus 10**. Enter
     just `12` or `15` in `KID 1 lengde` and leave `KID 2` and `KID 3` blank.
   - **Year + invoice number:** «År + fakturanummer», fixed **10** digits, and
     **Modulus 10** (e.g. `2026000055` for invoice 5, `2026000428` for invoice
     42 or `2026-0042`). Covers up to 99 999 invoices per year in a compact
     10-digit KID. Enter just `10` in `KID 1 lengde`.
   - **Invoice number only:** «Kun fakturanummer», fixed **10** digits, and
     **Modulus 10** (e.g. `0000000422`, or `0202600011` for yearly invoice
     number `2026-0001`). Enter just `10` in `KID 1 lengde`.
2. **Variable length («Dato + fakturanummer» + «Automatisk (variabel lengde)» +
   Modulus 10):**
   - For sequential invoice numbers 1 to 999, enter **`10`, `11`, and `12`** in
     the bank's three KID length slots (10 digits for 1 to 9, 11 for 10 to 99,
     12 for 100 to 999). Expand the bank agreement before invoice 1 000.
   - **Yearly invoice numbers (`2026-0001`, default for new companies):** The
     eight digits `20260001` combined with an 8-digit date prefix and check
     digit produce a **17-digit** KID (`20261213202600012`). Check the live
     preview under `/organisasjon/#kid` and «Forventet KID i dag» under
     «Faktura» → «Innstillinger» before submitting the bank order.

Always choose **Modulus 10** for a new agreement unless an existing bank
agreement requires Modulus 11 (Myntos supports both).

### Switching from another invoicing program with an existing OCR agreement

If your bank account already had an active OCR agreement from another program
(such as Fiken, Tripletex, Conta, PowerOffice, or Visma), you do not need a new
bank agreement on the same account, **but** the KID length and modulus in
Myntos must match the existing bank agreement, or your customers' banks will
reject payments. Open «KID-innstillinger» (on `/faktura/`, `/betalinger/`, or
`/kid-og-ocr/`) and expand **«Bytter du fra et annet fakturaprogram? Sjekk
gammel KID»**, paste one or two old KID numbers from previous invoices, and
press **«Bruk dette oppsettet»** (then «Lagre KID-innstillinger») to match the
exact digit length and modulus automatically.

## Four rules for every bank's OCR order form

1. **Set «Må alle betalinger ha KID?» / «Tvungen KID» to «Nei».** If forced KID
   is turned on, the bank rejects refunds, payouts, and any transfer without a
   KID.
2. **Choose «Annet ERP» / «Annet regnskapssystem» and type `Myntos`.** Myntos is
   not currently pre-listed as a Nets Datasentral (`KundeenhetID`) or bank SFTP
   partner in bank dropdowns.
3. **Choose file delivery via online bank («via nettbank»), not direct ERP
   delivery.** Direct delivery asks for a Nets Datasentral `KundeenhetID` or
   adds an expensive ERP/SFTP bank package. Myntos already picks up incoming
   KIDs automatically via live PSD2 bank sync (on paid plans) and imports manual
   `OCR` or `camt.054` files downloaded from nettbank for free (0 kr) under
   «Betalinger» → «OCR og camt.054».
4. **Skip unnecessary add-ons and save the confirmation PDF.** Skip AvtaleGiro,
   paid ERP file add-ons, and Vipps upsells if you only need KID invoicing, and
   download the signed order confirmation PDF immediately (DNB does not e-mail
   it).

## Bank-by-bank setup notes

- **DNB:** Sign in to Nettbank Bedrift → *Filoverføring → Fakturere med KID* (or
  *Tjenestebutikken*). Choose «Annet ERP» and type `Myntos`. Choose format
  `OCR`, Modulus `10`, and enter `10 / 11 / 12` (or a single fixed length such
  as `10`, `12`, or `15` in `KID 1 lengde`). Set «Må alle betalinger ha KID?» to
  `Nei`. Choose «Via DNB nettbank til mitt ERP/regnskapssystem» (not «Direkte
  til mitt ERP/regnskapssystem»). Skip AvtaleGiro and Vipps on Step 3, and
  download the order confirmation PDF right away.
- **SpareBank 1 (SMN, Østlandet, Sør-Norge, Nord-Norge, etc.):** Order through
  Nettbank Bedrift or your regional SpareBank 1 business site (*Bedrift → Daglig
  drift / Regnskap → Faktura med KID (OCR)*), or ask your business advisor.
  Specify `Myntos` («Annet regnskapssystem»), OCR or `camt.054` delivery via
  nettbank (without paid SFTP setup), Modulus `10`, fixed KID length(s), and
  that payments without KID must still be accepted.
- **Nordea (Nordea Business):** Order under *Konto og betalinger* /
  *Innbetalinger* → *OCR-avtale* in Nordea Business (or message Kundeservice
  Bedrift for the form). Specify `Myntos`, file delivery via nettbank (no
  Corporate Access Account Reporting needed), Modulus `10`, up to three KID
  lengths, and `Nei` on forced KID.
- **Handelsbanken:** Sign in to Nettbedrift as administrator → *Administrasjon →
  OCR Bestilling*. Specify `Myntos`, delivery via Nettbedrift (not paid sFTP),
  Modulus `10`, KID length, and `Nei` on forced KID. Usually active the next
  business day.
- **Danske Bank:** Sign in to District (*Marketplace* or *Innstillinger /
  Avtaler*) or message Danske Bank Bedrift in District to order a standard OCR
  agreement without a paid API/SFTP package. Specify `Myntos`, Modulus `10`,
  fixed KID length, and `Nei` on forced KID.
- **BN Bank, Cultura Bank, Landkreditt Bank, and Sparebanken Norge:** All four
  offer standard Nets OCR Giro (and some also offer ISO 20022 `camt.054` /
  *Innbetaling Total*). Order in nettbank bedrift or by submitting the signed
  OCR form to business support with `Myntos`, delivery via nettbank, Modulus
  `10`, fixed KID length, and non-KID payments allowed.
- **Folio:** Offers KID/OCR only on the **Standard** and **Avansert** tiers
  (0 kr setup, 2.25 kr per incoming KID payment), and its OCR activation is
  tightly coupled to direct accounting partners (such as Fiken and Tripletex).
  Check with Folio before upgrading whether standalone OCR can be activated on
  your account without a partner link; otherwise leave OCR off on the Folio
  account in Myntos and invoice without KID (using the invoice number in the
  payment message), or use another Norwegian business bank account for KID
  invoices.
- **Banks without Norwegian OCR/KID (e.g. Lunar Business, Wise, Revolut):**
  Foreign banks and e-money institutions do not participate in Norwegian Nets
  OCR Giro. Leave «Kontoen har OCR-avtale (KID) i banken» unticked in Myntos and
  send invoices without KID so customers pay with a normal payment message.

## Steps in Myntos (while ordering and after the bank confirms activation)

1. While signed in, you can inspect and pre-configure your company's KID style,
   fixed/variable length, and modulus directly in the live «Dine KID- og
   OCR-innstillinger» card at the top of `https://myntos.no/kid-og-ocr/` (or via
   «KID-innstillinger» on `/faktura/` and `/betalinger/`). Keep «Kontoen har
   OCR-avtale (KID) i banken» unticked until the bank confirms activation
   (typically 1 to 5 business days).
2. Once the bank confirms activation, open the live editor on
   `https://myntos.no/kid-og-ocr/`, press «KID-innstillinger» under «Faktura»
   («Avansert» or «Innstillinger») or «Betalinger» («OCR og camt.054»), or edit
   the bank account under «Innstillinger for selskapet» (`/organisasjon/#selskap`).
3. Tick «Kontoen har OCR-avtale (KID) i banken».
4. Set «KID-stil» («Unik KID (uten mønster)» [default], «Dato + fakturanummer»,
   «År + fakturanummer» or «Kun fakturanummer»), «KID-lengde» (default fixed 10
   digits, another fixed digit count, or «Automatisk (variabel lengde)» for
   pattern styles), and «Modulus (kontrollsiffer)» («Modulus 10 (standard)» or
   «Modulus 11») to match the bank agreement. Check the live preview and press
   «Lagre KID-innstillinger» (or «Lagre» on `/organisasjon/#selskap`).
5. Create a new invoice on «Faktura» (`/faktura/`): under «Avansert», «Bruk KID
   på fakturaen» is now ticked automatically. Optionally test with a 1 kr
   payment from another bank using a generated KID before sending to customers.
6. Reconcile incoming KID payments automatically via live PSD2 bank sync under
   «Bankavstemming» (`/bank/`), or upload downloaded `OCR` / `camt.054` files
   for free under «Betalinger» (`/betalinger/`) → «OCR og camt.054».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Customer's bank says `INVALID_OCR` or refuses KID | The bank account has no active OCR agreement yet, or the KID length/modulus does not match the agreement | Verify the bank confirmed activation and check that «KID-lengde» and «Modulus (kontrollsiffer)» under `/organisasjon/#selskap` match the bank's confirmation PDF |
| Bank form asks for Nets Datasentral `KundeenhetID` | Direct ERP file delivery was selected instead of nettbank delivery | Switch delivery to via nettbank (e.g. «Via DNB nettbank til mitt ERP/regnskapssystem») and choose «Annet ERP» → `Myntos` |
| Regular non-KID transfers or refunds bounce | «Må alle betalinger ha KID?» / «Tvungen KID» was set to «Ja» | Ask the bank to turn off forced KID on the OCR agreement |
| Myntos warns «KID på faktura krever en aktiv OCR-avtale på mottakerkontoen i banken» | «Bruk KID på fakturaen» is ticked on an account where «Kontoen har OCR-avtale (KID) i banken» is off | Either untick KID on the invoice, or enable OCR on the bank account under `/organisasjon/#selskap` once the bank agreement is active |

## Good to know

- Changing KID settings on a bank account under `/organisasjon/#selskap` affects
  only newly issued invoices; already-issued invoices keep their original KID.
- Myntos matches incoming KID payments by exact lookup of `payment_reference` on
  issued invoices, so invoices issued under an older KID format still reconcile
  cleanly.
- Public step-by-step web guide (Norwegian and English):
  `https://myntos.no/kid-og-ocr/`.

## Related

- [Use a KID on an invoice](https://myntos.no/llms/help/invoices/use-a-kid-on-an-invoice.md)
- [Add a bank account](https://myntos.no/llms/help/company-and-access/add-a-bank-account.md)
- [Import OCR Giro and camt.054 KID payments](https://myntos.no/llms/help/bank/import-ocr-and-camt054-payments.md)
- [Connect your bank with Open Banking (PSD2)](https://myntos.no/llms/help/bank/connect-your-bank-with-psd2.md)
- An agent with a key can import OCR files and check bank reconciliation via the
  API: [myntos-betalinger](https://myntos.no/llms/skills/myntos-betalinger.md)
