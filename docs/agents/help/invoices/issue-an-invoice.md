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
businesses. Anyone else can receive the invoice via EEA e-mail directly from
Myntos, a shareable customer link, or a downloaded PDF.

## They might ask

- «Hvordan sender jeg en faktura i Myntos?»
- «Hvordan fakturerer jeg en kunde?»
- «Hvordan lager jeg en faktura?»
- «Kan jeg legge ved timeliste eller vedlegg på fakturaen (EHF)?»
- "How do I bill a customer in Myntos?"

## Before they start

- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or
  «Eier». A «Leser» or «Revisor» sees the invoices but not the form.
- For business customers: e-invoicing (EHF) set up once for the company. You can
  draft and preview invoices immediately on «Faktura» without setting up EHF
  first. If EHF is not yet active when you review a business invoice («Se over
  fakturaen»), Myntos prompts you to activate it right there before issuing:
  press «Aktiver sending og mottak av e-faktura» (or «Bekreft med ID-porten og
  aktiver e-faktura» if unconfirmed; untick receiving to choose «Aktiver kun
  sending av e-faktura»). Private customers are exempt and can be issued
  directly as PDF without EHF.
- **Private individuals without an orgnr («Privatperson (uten org.nr.)»)** can
  issue invoices, recurring invoices, mass invoices, reminders, and credit notes
  with KID, PDF download, and shareable invoice links without setting up EHF.
  VAT is strictly 0 % (`tax_code` `"0"`), and the invoice PDF omits `Org.nr.`
  and `MVA` while showing the seller's name and address. A fødselsnummer
  (personnummer) is not required on the invoice and Myntos never prints one.
  A business customer billed for work may ask for it separately, to report
  the payment in its a-melding; the person gives it to them directly, not on
  the invoice.
- A kontonummer on the company. Without one, the page says so at the top and
  no invoice can be issued:
  [Add a bank account](https://myntos.no/llms/help/company-and-access/add-a-bank-account.md).
- A customer under «Kunder og leverandører» helps but is not required:
  [Choose who the invoice is to](https://myntos.no/llms/help/invoices/choose-who-the-invoice-is-to.md).

## Steps

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`). The first tab
   «Ny faktura» is open by default; the existing list lives under the
   «Fakturaer» tab beside it.
2. Start with **«Fyll ut med KI»** (open by default at the top when KI is
   enabled, with the form fields hidden underneath until KI finishes or you
   choose manual entry):
   - Paste the customer's e-mail or describe the sale, then press **«Fyll ut
     fakturaen»** (or Ctrl+Enter / Cmd+Enter). When KI fills in both the buyer
     and at least one line cleanly, Myntos saves the draft and opens the compact
     **«Se over fakturaen»** confirmation card directly (with **«Rediger»**,
     **«Forhåndsvis»** and **«Utsted og send som EHF»** / **«Utsted
     fakturaen»**); otherwise the full invoice form opens underneath with the
     filled fields marked «KI»:
     [Let KI fill in the invoice from the customer's e-mail](https://myntos.no/llms/help/invoices/fill-in-an-invoice-with-ki.md).
   - Or click **«Fyll inn detaljer manuelt»** underneath to show the empty
     invoice form immediately and fill it in by hand (when KI is switched off
     for the company, the form is shown directly).
3. Under **«Kjøper»**, search for a saved customer or any Norwegian business
   in Enhetsregisteret by name or 9-digit organisation number, or press
   **«Skriv selv»** to enter the buyer manually. Once selected, the buyer
   appears as a compact address pill showing company name, organisation number,
   address, postal code and country, with a green checkmark when complete, a
   **«Lagre som kunde»** checkbox for new buyers, and **«Endre»** / **«Bytt»**
   buttons. Directly below the buyer pill sits **«Deres referanse /
   kontaktperson (valgfritt)»** (required for public sector customers or
   customers marked as requiring a reference); if the saved customer has
   registered **«Kontaktpersoner»** under CRM, clickable chips appear right
   underneath to insert a contact person in one click.
4. Check the date row for **«Fakturadato»** (today is filled in; during the
   first 15 Norwegian business days of a month, «Bruk … (siste dag i forrige
   måned)» lets you pick the last day of the preceding month),
   **«Leveringsdato»**, and **«Forfallsdato»** (14 days ahead by default).
5. Optional disclosures below the date row:
   - Expand **«Fritekst på fakturaen»** to add a message, work log, or
     multi-line specification.
   - Expand **«Internt notat»** to save an internal note for your own use,
     analysis, and KI-revisor (never shown on the customer's PDF or EHF).
   - Expand **«Avansert»** for **«Leveringssted»** (prefilled with the
     company's town), **«Bestillingsnummer (PO)»**, **«Språk på faktura-PDF»**
     («Norsk (bokmål)» or «Engelsk (English)»), **«Valuta»**,
     **«Fakturarabatt»**, **«Kjøperen er bokføringspliktig (næringsdrivende)»**,
     **«Omvendt avgiftsplikt (kjøper beregner mva)»**, **«Bruk KID på
     fakturaen»**, **«Utseende på faktura-PDF»** («Standard», «Moderne»,
     «Klassisk», «Minimalistisk», or «Kontrast», with «Lagre som standard» to
     set the company default), and **«Firmalogo på PDF»** (collapsed by default,
     to upload, replace, or remove the logo and pick its header layout).
     Non-default choices also show as chips on the collapsed «Avansert» bar.
6. Under «Linjer», describe each thing sold, one row per line under the
   headings «Beskrivelse», «Antall», «Enhet», «Pris», «Mva» and «Rabatt %»:
   what it is («Hva er solgt?»), how many, the unit, the price **without
   VAT**, the VAT rate and any line discount (0 to 100 %). «Beløp» at the end
   of the row is the line's sum before VAT. On a phone each line is a box with
   the same labels over its fields. «Legg til linje» adds a blank line, the
   product dropdown next to it adds a saved item from «Produktregister», and
   «Fjern» removes a line. The sums «Fakturarabatt» (when used), «Sum eks.
   mva», «Merverdiavgift» and «Å betale» update as they type.
7. Optional: under «Vedlegg (valgfritt)», use «Legg til vedlegg» to attach
   supporting files such as timesheets, receipts, or specifications (PDF, PNG,
   JPEG, CSV, XLSX, or ODS; up to 10 MB per file, max 10 files, and 15 MB total
   for EHF). Files attached before issuing are embedded directly in the EHF file
   and sent over Peppol to the customer.
8. Press «Se over fakturaen». The draft is saved and opens in a compact
   confirmation card that keeps the buyer, due date, lines, VAT, delivery
   method («Sendes med»), account/KID summary, and any compliance findings in
   view even on a phone.
   - Press **«Forhåndsvis»** to open the live draft PDF in a preview window
     (with **«Last ned PDF»** and **«Rediger»** in the top bar), or use
     **«Last ned PDF-utkast»** below the card.
   - Expand **«Alle detaljer»** inside the card to inspect the full legal
     summary («Kjøper», «Levert», «Forfall», «Betales til», «KID», «Utseende på
     PDF», any «Vedlegg» included in the EHF, and delivery notes). Any blocking
     findings or EHF activation prompts are always shown directly in the card
     above the buttons.
9. If it says «… ting må rettes først», press «Rediger», fix what is
   listed, and press «Se over fakturaen» again:
   [Fix an invoice that cannot be issued](https://myntos.no/llms/help/invoices/fix-an-invoice-that-cannot-be-issued.md).
10. When nothing blocks it, read it through and press the main button. This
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
11. The card «Faktura … er utstedt» shows the amount, due date, KID, any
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
| «Du har lesetilgang» and no form | Their role cannot write invoices («Leser» or «Revisor») | Ask an «Administrator» or «Eier» for a role that may write invoices (such as «Salg og faktura» or «Medlem») |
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
