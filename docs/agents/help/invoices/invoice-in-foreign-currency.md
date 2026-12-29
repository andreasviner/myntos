---
title: Invoice in a foreign currency
description: How a person creates, issues and settles a sales invoice in EUR, USD, GBP, SEK, DKK or other foreign currencies on the Faktura page in Myntos, including Norges Bank exchange rates, the mandatory Norwegian § 5-1-1 nr. 6 NOK VAT restatement, IBAN/BIC, and agio/disagio settlement on 8060/8160. Use when someone asks how to bill a foreign customer in EUR or USD, how VAT is shown in NOK, or how currency gains and losses are booked on payment.
pages: /faktura/
skill: myntos-faktura
---

# Invoice in a foreign currency

Norwegian law allows billing in foreign currencies (EUR, USD, GBP, SEK, DKK, CHF
and other ISO 4217 currencies), as long as the VAT is also stated in Norwegian
kroner on the sales document (bokføringsforskriften § 5-1-1 nr. 6). Myntos
fetches Norges Bank's published midkurs automatically, restates VAT and ledger
postings in NOK at the locked issue-date rate, prints the «Mva i NOK» block on
the PDF, and emits both `DocumentCurrencyCode` and `TaxCurrencyCode=NOK` with
two `TaxTotal` blocks in the EHF XML.

## They might ask

- «Hvordan fakturerer jeg i euro eller dollar?»
- «Henter Myntos valutakurs fra Norges Bank automatisk?»
- «Hvordan vises mva i NOK på en valutafaktura?»
- «Hvordan føres valutagevinst (agio) og valutatap (disagio) når kunden betaler?»
- "How do I send an invoice in EUR or USD in Myntos?"

## Before they start

- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- The company has a bank account registered. For international bank transfers,
  an administrator should also store the account's **IBAN** and **BIC/SWIFT**
  so they appear on the PDF and inside the EHF XML.
- Know whether the sale carries Norwegian VAT (for example 25 %, code `3`) or
  is VAT-free export of goods or services abroad («Utførsel til utlandet»,
  code `52`, 0 %).

## Steps: create and issue a foreign-currency invoice

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`).
2. Fill in the buyer, delivery date, delivery place and due date as usual.
3. Under «Levering og betaling», change «Valuta» from «NOK (norske kroner)» to
   the desired currency, such as «EUR (euro)» or «USD (amerikanske dollar)».
4. Two extra fields appear: «Valutakurs» and «Kursdato».
   - Press «Hent kurs fra Norges Bank» to fetch the published midkurs for the
     delivery date (automatically looking back over weekends and Norwegian
     holidays) and preview «Mva i NOK (§ 5-1-1 nr. 6)» and «Totalt i NOK»
     live under the lines.
   - Or leave «Valutakurs» empty: Myntos fetches Norges Bank's midkurs for the
     issue date automatically when the invoice is issued.
   - If the invoice uses an agreed contract rate, type it directly into
     «Valutakurs».
5. Optionally set «Språk på faktura-PDF» to «Engelsk (English)» for foreign
   customers. Mandatory Norwegian legal markings and the § 5-1-1 nr. 6 NOK VAT
   restatement remain included.
6. Enter the lines under «Linjer» with unit prices in the chosen foreign
   currency (ex VAT).
7. Press «Se over fakturaen». The summary shows the foreign totals, locked
   exchange rate, «Mva i NOK (§ 5-1-1 nr. 6)», «Totalt i NOK», and IBAN/BIC if
   configured on the chosen bank account.
8. Press «Utsted fakturaen» (or «Utsted og send som EHF» when the buyer is on
   Peppol). The exchange rate is locked permanently on the issued invoice and
   posted to the ledger in NOK with the foreign currency and rate stored on the
   1500 and 3xxx lines for SAF-T export.

## Steps: register payment with agio (8060) or disagio (8160)

When the customer pays later, the actual NOK credited to the Norwegian bank
account almost always differs slightly from the issue-date NOK value on 1500.

1. Switch to the «Fakturaer» tab and press «Registrer innbetaling» on the
   foreign-currency invoice.
2. Fill in:
   - «Dato»: the day the bank credited the account.
   - «Betalt i NOK»: the exact NOK amount shown on the bank statement.
   - «Avregnet beløp i <valuta>»: prefilled with the full remaining foreign
     balance. Reduce it for a partial foreign payment; leave it as-is for full
     settlement.
3. The form previews the automatic currency difference:
   - If «Betalt i NOK» is higher than the carrying NOK on 1500, Myntos credits
     the gain (agio) to **8060 Valutagevinst** (VAT-free).
   - If «Betalt i NOK» is lower than the carrying NOK on 1500, Myntos debits
     the loss (disagio) to **8160 Valutatap** (VAT-free).
4. Press «Registrer innbetalingen». On final settlement, Myntos relieves the
   exact remaining NOK on 1500 so the receivable zeroes cleanly to the last øre.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «merverdiavgiften på en faktura i … skal angis i norske kroner, men valutakurs mangler» | Norges Bank could not be reached or had no rate for that date | Press «Hent kurs fra Norges Bank» again or type the rate manually in «Valutakurs» |
| Warning about missing IBAN (`seller_iban`) | The chosen bank account has no IBAN stored yet | Issuing is still allowed, or add IBAN and BIC/SWIFT to the bank account first so international customers can pay cleanly |
| «valutaen … støttes ikke» | The currency code is not a recognised ISO 4217 currency | Choose one of the supported ISO 4217 currencies in «Valuta» |

## Related

- [Register a payment on an invoice](https://myntos.no/llms/help/invoices/register-a-payment-on-an-invoice.md)
- [Refund a credit note](https://myntos.no/llms/help/invoices/refund-a-credit-note.md)
- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- An agent with a key can look up Norges Bank rates and issue or settle
  foreign-currency invoices through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
