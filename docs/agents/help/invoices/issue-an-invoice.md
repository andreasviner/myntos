---
title: Issue an invoice
description: How a person writes, checks and issues a sales invoice (faktura) on the Faktura page in Myntos, from the empty form to an invoice sent as EHF or downloaded as a PDF. Use when someone asks how to invoice or bill a customer, or how to send an invoice in Myntos.
pages: /faktura/
skill: myntos-faktura
---

# Issue an invoice

An invoice is written in one form, looked over in a review, and then issued
with one button. Until it is issued it is a draft: it has no number, is not in
the books, and can be changed or deleted. **Issuing is final.** The invoice
gets the next number in an unbroken series, is posted to the books, and can
afterwards only be corrected with a credit note (kreditnota). To a business
on Peppol, once the company is registered for e-invoicing, the same press
sends it as EHF, straight into the customer's accounting system; that is the
default because from 1 January 2027 the law requires it for sales to other
businesses. Anyone else gets the PDF, which the person downloads and sends.

## They might ask

- «Hvordan sender jeg en faktura i Myntos?»
- «Hvordan fakturerer jeg en kunde?»
- «Hvordan lager jeg en faktura?»
- «Kan jeg legge ved timeliste eller vedlegg på fakturaen (EHF)?»
- "How do I bill a customer in Myntos?"

## Before they start

- The role «Medlem», «Administrator» or «Eier». A «Leser» sees the invoices
  but not the form.
- For business customers: e-invoicing (EHF) set up once for the company. If it
  is not active yet, «Faktura» prompts you to set it up before the first
  business invoice: press «Aktiver sending og mottak av e-faktura» (or
  «Bekreft med ID-porten og aktiver e-faktura» if unconfirmed; untick receiving
  to choose «Aktiver kun sending av e-faktura»). Private customers are exempt
  and can be billed without EHF via «Skriv faktura uten e-faktura».
- **Private individuals without an orgnr («Privatperson (uten org.nr.)»)** can
  issue invoices, recurring invoices, mass invoices, reminders, and credit notes
  with KID, PDF download, and shareable invoice links without setting up EHF.
  VAT is strictly 0 % (`tax_code` `"0"`), and the invoice PDF omits `Org.nr.`
  and `MVA` while showing the seller's name and address.
- A kontonummer on the company. Without one, the page says so at the top and
  no invoice can be issued:
  [Add a bank account](https://myntos.no/llms/help/company-and-access/add-a-bank-account.md).
- A customer under «Kunder og leverandører» helps but is not required:
  [Choose who the invoice is to](https://myntos.no/llms/help/invoices/choose-who-the-invoice-is-to.md).

## Steps

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`). The form
   «Ny faktura» fills the width of the page, and the list «Fakturaer» is
   below it.
2. If the customer sent their invoice details by e-mail, paste it into «Lim
   inn fakturaopplysningene fra kunden, eller beskriv salget» at the top of the
   form and press «Fyll ut fakturaen»; KI fills in the buyer and the rest, and
   marks what it filled in «KI»:
   [Let KI fill in the invoice from the customer's e-mail](https://myntos.no/llms/help/invoices/fill-in-an-invoice-with-ki.md).
   Then check each step below as usual.
3. Under «Kjøper», pick the customer in «Kunde», or leave it at «Skriv inn
   kjøperen selv» and fill in «Organisasjonsnummer», «Navn», «Adresse»,
   «Postnummer» and «Poststed». Untick «Kjøperen er bokføringspliktig
   (næringsdrivende)» if the buyer is a private person.
4. Under «Levering og betaling», check «Fakturadato» (today is filled in; during
   the first 15 Norwegian business days of a month, «Bruk … (siste dag i
   forrige måned)» lets you pick the last day of the preceding month),
   «Leveringsdato» (today is filled in), «Forfallsdato» (14 days ahead is filled
   company's own town is filled in). Fill in «Deres referanse» if the customer
   gave one; public sector customers require it. Here you can also choose
   «Språk på faktura-PDF» («Norsk (bokmål)» or «Engelsk (English)») and add a
   document-wide «Fakturarabatt» (either «Prosent (%)» or «Beløp eks. mva (kr)»).
5. Under «Linjer», describe each thing sold, one row per line under the
   headings «Beskrivelse», «Antall», «Enhet», «Pris», «Mva» and «Rabatt %»:
   what it is («Hva er solgt?»), how many, the unit, the price **without
   VAT**, the VAT rate and any line discount (0 to 100 %). «Beløp» at the end
   of the row is the line's sum before VAT. On a phone each line is a box with
   the same labels over its fields. «Legg til linje» adds a blank line, the
   product dropdown next to it adds a saved item from «Produktregister», and
   «Fjern» removes a line. The sums «Fakturarabatt» (when used), «Sum eks.
   mva», «Merverdiavgift» and «Å betale» update as they type.
6. Optional: under «Vedlegg (valgfritt)», use «Legg til vedlegg» to attach
   supporting files such as timesheets, receipts, or specifications (PDF, PNG,
   JPEG, CSV, XLSX, or ODS; up to 10 MB per file, max 10 files, and 15 MB total
   for EHF). Files attached before issuing are embedded directly in the EHF file
   and sent over Peppol to the customer.
7. Press «Se over fakturaen». The draft is saved and the review opens. It
   shows what the customer will receive («Kjøper», «Levert», «Forfall», «Å
   betale», «Betales til», «KID», any «Vedlegg» included in the EHF, and the
   rest) and anything still missing.
   Beside it (below it on a narrow screen) the draft is shown as a PDF, exactly
   as it will look, marked as a draft, with no download needed. «Last ned
   utkastet som PDF» saves the same file. On a phone that cannot show a PDF
   inside the page, that link is the way to see it.
8. If it says «… ting må rettes først», press «Tilbake og endre», fix what is
   listed, and press «Se over fakturaen» again:
   [Fix an invoice that cannot be issued](https://myntos.no/llms/help/invoices/fix-an-invoice-that-cannot-be-issued.md).
9. When nothing blocks it, read it through and press the main button. This
   is the step that cannot be undone; there is no extra confirmation, because
   the review is the confirmation. The button says what it will do, and the
   text under it says where the invoice goes:
   - **«Utsted og send som EHF»**: the customer can receive EHF over Peppol.
     The text under it names the customer and the organisation number it is
     sent to. Pressing it issues the invoice and sends it at once; a sent
     invoice cannot be called back. To issue now and send later, press
     «Utsted uten å sende» beside it instead.
   - **«Utsted fakturaen»**: nothing is sent. The text under it says why when
     there is a reason: the customer cannot receive EHF over Peppol, or the
     company is not registered for e-invoicing yet. A private customer gets
     no extra text.

   The buttons stay grey for a moment after the review opens, while Myntos
   asks whether the customer can receive EHF.
10. The card «Faktura … er utstedt» shows the amount, due date, KID, any
   «Vedlegg på fakturaen» marked «Inkludert i EHF», and the issued invoice as a
   PDF beside them. If it was sent, the card says «Sender EHF-en over Peppol …»
   and then «EHF-en er sendt over Peppol. Vi venter på kvittering fra kundens
   system.» If not, press «Last ned PDF» and send the file, or «Send som EHF»
   when it was issued with «Utsted uten å sende»:
   [Send an invoice to the customer](https://myntos.no/llms/help/invoices/send-an-invoice-to-the-customer.md).
   The invoice is already in the books: issuing posted it, so there is
   nothing more to do to «legge den inn i regnskapet». «Se bilaget i
   regnskapet» opens «Bilag» on the voucher it made. «Skriv en ny faktura»
   starts the next one. Later, invoices with attachments show «Vedlegg (…)» on
   their row in the list so files can be downloaded at any time.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang» and no form | Their role is «Leser» | Ask an «Administrator» or «Eier» for a role that may write |
| «Selskapet har ikke noe kontonummer, så ingen faktura kan utstedes.» | The company has no bank account number | An «Administrator» or «Eier» adds one: [Add a bank account](https://myntos.no/llms/help/company-and-access/add-a-bank-account.md) |
| «Utsted fakturaen» or «Utsted og send som EHF» is greyed out and «… ting må rettes først» is shown | The review found something that must be fixed | [Fix an invoice that cannot be issued](https://myntos.no/llms/help/invoices/fix-an-invoice-that-cannot-be-issued.md) |
| «Sett opp e-faktura (EHF) før første faktura» instead of the empty form | The company has not activated EHF sending yet, and e-faktura is the default for business invoices | Press «Aktiver sending og mottak av e-faktura» (or «Bekreft med ID-porten og aktiver e-faktura» if unconfirmed; untick receiving for «Aktiver kun sending av e-faktura»), or ask an «Administrator» / «Eier»: [Register for e-invoicing](https://myntos.no/llms/help/company-and-access/register-for-e-invoicing.md). To bill a private person without EHF, click «Skriv faktura uten e-faktura» |
| After «Utsted og send som EHF», the card shows a message instead of «EHF-en er sendt over Peppol …» | The invoice was issued, but the send did not go; it is issued and in the books either way | Read the message: [Send an invoice to the customer](https://myntos.no/llms/help/invoices/send-an-invoice-to-the-customer.md) says what each one means |
| «Vi fikk ikke lagret.» or another message under the form | The draft could not be saved, often a line with a number that is not a number | Check «Antall», «Pris» and «Rabatt %» on every line, and try again |

## Good to know

- Bokføringsforskriften § 5-1 (Norwegian rules for what an invoice must say)
  requires the buyer's name with an address or organisation number, what was
  sold and how much, the delivery date and place, a due date and the VAT. The
  review checks all of it before the invoice is issued.
- The number is given at issue, not before, so a draft that is deleted leaves
  no gap: [How invoice numbers work](https://myntos.no/llms/help/invoices/understand-invoice-numbers.md).
- After issue the PDF is filed in the bilag archive and kept for five years,
  as the law requires.
- A wrong invoice is never edited: [Correct an issued invoice](https://myntos.no/llms/help/invoices/correct-an-issued-invoice.md).

## Related

- [Let KI fill in the invoice from the customer's e-mail](https://myntos.no/llms/help/invoices/fill-in-an-invoice-with-ki.md)
- [Let KI write the lines](https://myntos.no/llms/help/invoices/add-lines-with-ki.md)
- [Copy the lines from a previous invoice](https://myntos.no/llms/help/invoices/copy-lines-from-a-previous-invoice.md)
- [Manage products and services](https://myntos.no/llms/help/invoices/manage-products.md)
- [Set up recurring invoices](https://myntos.no/llms/help/invoices/set-up-recurring-invoices.md)
- [Add a company logo to invoices](https://myntos.no/llms/help/invoices/add-a-company-logo-to-invoices.md)
- [Choose the VAT rate on a line](https://myntos.no/llms/help/invoices/choose-the-vat-rate-on-a-line.md)
- [Use a KID on an invoice](https://myntos.no/llms/help/invoices/use-a-kid-on-an-invoice.md)
- An agent with a key can do this through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
