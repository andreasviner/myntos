---
title: Register a supplier invoice
description: How a person registers an unpaid supplier invoice (leverandørfaktura) or supplier credit note (leverandørkreditnota) onto account 2400 Leverandørgjeld on the Leverandørfakturaer page in Myntos, including multi-line categories and bilag upload. Use when someone asks how to book an unpaid bill from a supplier, track due dates, or enter a supplier credit note.
pages: /leverandorfaktura/
skill: myntos-leverandorfaktura
---

# Register a supplier invoice

When a supplier sends an invoice that has not been paid yet, registering it
under «Leverandørfakturaer» books the cost and input VAT onto the invoice date
and credits account 2400 (Leverandørgjeld). The bank account is left untouched
until the payment actually leaves. The same page handles supplier credit notes
(leverandørkreditnotaer), which reduce the cost and debit account 2400.

## They might ask

- «Hvordan bokfører jeg en ubetalt leverandørfaktura i Myntos?»
- «Hvordan fører jeg en regning mot konto 2400 med forfallsdato?»
- «Hvordan registrerer jeg en kreditnota fra en leverandør?»
- "How do I enter an unpaid supplier bill in Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier» (a «Leser» or
  «Revisor» can view invoices and attachments but does not see the registration
  form).
- The supplier registered under «Leverandører» (they can also create one
  inline with «Ny leverandør» directly in the form).
- If the bill arrived as an EHF or to the company's `@myntos.no` address, it
  is faster to book it straight from «Innboks» (`https://myntos.no/innkommende/`)
  as an unpaid supplier invoice: see
  [Receive and book an e-invoice](https://myntos.no/llms/help/invoices/receive-and-book-an-e-invoice.md).

## Steps

1. Open «Leverandørfakturaer» (`https://myntos.no/leverandorfaktura/`), linked
   from the bottom note on «Oversikt», from «Innboks», and from
   «Bankavstemming».
2. Under «Registrer leverandørfaktura», tick «Dette er en leverandørkreditnota»
   if the document is a credit note from the supplier.
3. Choose the supplier in «Leverandør». If they are not listed yet, press «Ny
   leverandør», fill in «Leverandørnavn» (and optionally
   «Organisasjonsnummer (valgfritt)»), and press «Lagre leverandør».
4. Fill in «Fakturanummer», «Fakturadato» and «Forfallsdato». Optionally fill
   in «KID / betalingsreferanse (valgfritt)», «Leverandørens kontonummer
   (valgfritt)» and «Beskrivelse (valgfritt)».
5. Under «Kostnadslinjer», choose «Kostnadskategori», check «Mva-kode», enter
   the gross NOK amount in «Beløp (inkl. mva)», and add an optional
   «Linjetekst». If the company has active dimensions (such as «Prosjekt» or
   «Avdeling» under «Avdelinger»), optional dimension dropdowns appear on each
   cost line so the expense posts directly to that project or department. Press
   «Legg til linje» if the invoice spans several cost categories, VAT rates, or
   projects.
6. Optionally choose one or more PDF or image files under «Vedlegg / bilag
   (valgfritt, PDF eller bilde)».
7. Check the numbers and press «Registrer leverandørfaktura» (or «Registrer
   kreditnota»). Posting is final: mistakes are corrected by reversing the
   unpaid invoice.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «forfallsdato kan ikke være før fakturadato» | «Forfallsdato» is earlier than «Fakturadato» | Check both dates on the invoice |
| «Du har lesetilgang» | Their role is «Leser» or «Revisor» | Ask a «Medlem», «Regnskapsfører», «Administrator» or «Eier» |
| Invalid bank account message | «Leverandørens kontonummer» failed the Norwegian mod-11 check | Check the eleven digits on the invoice, or leave the field blank |
| «selskapet var ikke mva-registrert …» | A VAT-deductible code was picked for an invoice dated before VAT registration | Choose VAT code «0» so the full gross amount is booked as cost |
| «Fakturanummeret er allerede registrert» dialog | An active supplier invoice or credit note with the same number already exists for this supplier | Check the listed voucher so the bill is not recorded twice; press «Avbryt» if it is a duplicate, or «Bokfør likevel» only if the supplier genuinely reused the invoice number on a separate bill |

## Good to know

- The headline cards «Ubetalt leverandørgjeld», «Forfalt til betaling», and
  «Åpne forskuddsbetalinger (1480 / 1570)» update immediately, and filter tabs
  «Ubetalte», «Forfalte», «Betalte» and «Alle» let them focus on bills that
  still need payment.
- Under «Forskuddsbetalinger» on the same page, they can record an advance
  payment to a supplier on account `1480` or `1570` («Registrer
  forskuddsbetaling»), apply open balances to unpaid invoices from the same
  supplier («Avregn mot faktura»), and reverse applications or prepayments with
  a written reason.
- Additional PDFs or photos can be attached later with «Legg ved bilag» on the
  invoice card.
- Myntos books the invoice in the ledger; to transfer the money, you can pay
  directly with BankID Open Banking («Betal i banken (PSD2)» on paid plans),
  export an ISO 20022 `pain.001` payment file under «Betalinger» (`/betalinger/`,
  free on all plans), or pay in your online bank.

## Related

- [Record a supplier credit note](https://myntos.no/llms/help/invoices/record-a-supplier-credit-note.md)
- [What a receipt or invoice (bilag) must legally show](https://myntos.no/llms/help/payments/what-a-legal-receipt-must-show.md)
- [Pay a supplier invoice](https://myntos.no/llms/help/invoices/pay-a-supplier-invoice.md)
- [Reverse a supplier invoice](https://myntos.no/llms/help/invoices/reverse-a-supplier-invoice.md)
- [Pay a supplier invoice from a bank line](https://myntos.no/llms/help/bank/pay-a-supplier-invoice-in-the-bank.md)
- An agent with a key can do this through the API:
  [myntos-leverandorfaktura](https://myntos.no/llms/skills/myntos-leverandorfaktura.md)
