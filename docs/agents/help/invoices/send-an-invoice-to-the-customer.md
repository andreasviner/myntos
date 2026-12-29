---
title: Send an invoice to the customer
description: How an invoice issued in Myntos reaches the customer: as EHF over Peppol by «Utsted og send som EHF» (or «Send som EHF» afterwards), via EEA email with PDF attachment and optional customer share link, automatically on recurring invoice templates, or as a downloaded PDF. Use when someone asks how to send an invoice or e-faktura from Myntos, whether Myntos e-mails invoices, or whether the customer got it.
pages: /faktura/
skill: myntos-faktura
---

# Send an invoice to the customer

An invoice to a business goes as an **EHF e-invoice over Peppol**, the network
Norwegian businesses receive e-invoices on, and in Myntos that is the default:
once the company is registered for e-invoicing, the review's main button for
a customer on Peppol is «Utsted og send som EHF», which issues the invoice and
sends it in one press. It goes to the customer's organisation number, straight
into their accounting system. An invoice issued without sending can be sent
later with «Send som EHF».

For private customers, or businesses that cannot receive EHF, you can either
download the PDF and send it yourself, share a secure customer link
(`/vis-dokument/` with read receipt), or send the invoice by **EEA email**
(sent via Scaleway SAS in Paris with the PDF attached, your uploaded company
logo embedded inline, and the company's own email as Reply-To; configure the
email theme and logo header under «Faktura» → «Innstillinger» → «Utseende på
e-post» or `/organisasjon/#epost-utseende`). Recurring invoice templates under
«Faste fakturaer» can also issue and deliver automatically via EHF, EEA email,
or both. An invoice that has been issued or sent cannot be called back.

## They might ask

- «Hvordan sender jeg fakturaen til kunden fra Myntos?»
- «Hvordan sender jeg e-faktura / EHF?»
- «Kan jeg sende vedlegg (timeliste, kvittering) med EHF-faktura?»
- «Har kunden fått fakturaen?»
- «Sender Myntos fakturaen på e-post?»
- "How do I send an invoice to my customer from Myntos?"

## Before they start

- An issued invoice: [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md).
- For EHF: the company set up for e-invoicing, once, by an
  «Administrator» or «Eier». New companies default to activating sending and
  receiving during setup (`/nytt-selskap/`). Before the first business invoice
  on «Faktura», an unactivated company sees «Sett opp e-faktura (EHF) før
  første faktura» right on the page. Pressing «Aktiver sending og mottak av
  e-faktura» (or «Bekreft med ID-porten og aktiver e-faktura» if unconfirmed)
  activates both sending and receiving by default, with a checkbox to opt out
  of receiving («Aktiver kun sending av e-faktura»). It can also be managed
  under «Innstillinger for selskapet» → «E-faktura»:
  [Register for e-invoicing](https://myntos.no/llms/help/company-and-access/register-for-e-invoicing.md).
- For EHF: the customer's organisation number on the invoice. A customer
  without one gets the PDF.
- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or
  «Eier». A «Leser» or «Revisor» sees how each invoice stands but has no
  send button.

## Steps

**As EHF, to a business, when issuing:**

1. Write the invoice and press «Se over fakturaen»:
   [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md).
2. On the review, the main button says «Utsted og send som EHF», and the text
   under it says «Når den er utstedt, sendes den som EHF over Peppol til …
   (…)», naming the customer and their organisation number. Check it is the
   right customer.
3. Press «Utsted og send som EHF». There is no extra question: the review is
   the confirmation.
4. The card «Faktura … er utstedt» says «Sender EHF-en over Peppol …», then
   «EHF-en er sendt over Peppol. Vi venter på kvittering fra kundens
   system.», and the invoice's status in the list becomes «Utstedt · Sendt
   som EHF».
5. When the customer's side has received it, the status says «Utstedt ·
   Levert som EHF». The page asks again each time it is opened, so to check,
   open «Faktura» again later.

**As EHF, an invoice issued earlier:** one issued with «Utsted uten å sende»,
or one whose send failed.

1. Press «Send som EHF» on the card right after issuing, or on the invoice's
   row under the «Fakturaer» tab («Send EHF på nytt» if a send failed).
2. A window asks «Sende faktura … som EHF til … (…)?», naming the customer
   and their organisation number, and says it cannot be called back. Check
   it is the right customer and press «OK».
3. The status moves as in steps 4 and 5 above.

A credit note («Kreditnota») for an invoice that went as EHF is sent as EHF
by itself when «Krediter» is confirmed:
[Credit an invoice](https://myntos.no/llms/help/invoices/credit-an-invoice.md).

**As a PDF, to anyone else:**

1. Download it: «PDF» on the invoice's row, or «Last ned PDF» right after
   issuing.
2. Send it to the customer by e-mail or post.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Sett opp e-faktura (EHF) før første faktura» on «Faktura», or the review stops with «selskapet må være satt opp for e-faktura (EHF) før du kan utstede faktura til en bedrift …» | E-invoicing is the default in Myntos and required before issuing business invoices | Press «Aktiver sending og mottak av e-faktura» (or «Bekreft med ID-porten og aktiver e-faktura» if unconfirmed; untick receiving for «Aktiver kun sending av e-faktura»), or ask an «Administrator» / «Eier»: [Register for e-invoicing](https://myntos.no/llms/help/company-and-access/register-for-e-invoicing.md). For a private customer, click «Skriv faktura uten e-faktura» |
| The review says «Utsted fakturaen», with «… kan ikke ta imot EHF over Peppol, så fakturaen sendes ikke herfra.» | The customer is not on Peppol for this kind of document | Issue it and send the PDF |
| Neither «Utsted og send som EHF» nor «Send som EHF» anywhere, and «Om e-faktura» at the bottom says «Denne installasjonen av Myntos har ikke et tilgangspunkt for Peppol» | This Myntos cannot send EHF | Send the PDF |
| No «Send som EHF» on one invoice | It is a draft, the customer has no organisation number, it has already been sent, or the invoice is already paid, credited, or written off | Issue it first; send the PDF to a customer without an organisation number; already-sent or settled invoices are not sent again over Peppol (the frozen file stays available via «Last ned EHF» in the detail card) |
| «kunden kan ikke motta EHF over Peppol, så ingenting ble sendt. Send PDF-en til kunden selv» | The customer is not on Peppol | Nothing went. Send the PDF |
| «EHF kom ikke fram» on the row, and «Send EHF på nytt» | The customer's side did not take it; the page quotes what the access point said | Read the reason; press «Send EHF på nytt», or send the PDF |
| «Sendingen fikk et usikkert svar fra tilgangspunktet … Spør kunden om fakturaen har kommet frem før du sender på nytt.» | Timeout, dropped connection after upload, or temporary 502/503/504 from the access point | **Do not send again yet.** Background sync keeps this warning intact until resolved. Ask the customer whether the invoice arrived, then settle the transmission as delivered or failed (marking it failed unlocks sending again) |
| «fakturaen er allerede sendt som EHF …» | Someone already sent it, perhaps from another tab | Nothing to do; the list shows how it stands |
| «fikk ikke kontakt med tilgangspunktet for e-faktura. Prøv igjen om litt» | The service that carries it could not be reached | Nothing went. Try again later |
| «tilgangspunktet avviste fakturaen: …» | The access point found something wrong in the file | The invoice cannot be changed. Send the PDF, and tell Myntos through «Meld feil eller ønsker» at the bottom of the page |

## Good to know

- From 1 January 2027, sales to other bokføringspliktige (businesses obliged
  to keep accounts) must be invoiced electronically, as EHF over Peppol.
  Private customers are not covered; a PDF is fine for them.
- What goes is the EHF file made when the invoice was issued, unchanged, the
  same file «Last ned EHF» in the invoice detail card downloads. Any supporting attachments (PDF, PNG,
  JPEG, CSV, XLSX, or ODS, up to 10 MB per file and 15 MB total) added under
  «Vedlegg (valgfritt)» before issuing are embedded inside that EHF file and
  delivered together with the invoice over Peppol. Attachments added after
  issuing are available only through customer links (`/vis-dokument/`) and
  e-mail, not inside the frozen EHF.
- An EHF invoice is addressed by the buyer's organisation number, which is
  why the review asks for it on invoices to businesses. To know whether the
  customer can receive it, Myntos asks the access point when the review
  opens, sending the customer's organisation number and nothing else.
- Issuing and sending are two steps under one button. If the send fails, the
  invoice is still issued and in the books, and the card says what went
  wrong.
- Activating e-invoicing in setup or on «Faktura» enables both sending and
  receiving by default (unless the organisation number already receives EHF in
  another accounting program or the user unticks receiving). Receiving can be
  switched on or off at any time under «Innstillinger for selskapet» →
  «E-faktura»:
  [Receive and book an e-invoice](https://myntos.no/llms/help/invoices/receive-and-book-an-e-invoice.md).

## Related

- [Register for e-invoicing](https://myntos.no/llms/help/company-and-access/register-for-e-invoicing.md)
- [Download an invoice](https://myntos.no/llms/help/invoices/download-an-invoice.md)
- [Credit an invoice](https://myntos.no/llms/help/invoices/credit-an-invoice.md)
- An agent with a key can ask to send an invoice, and the person approves each
  send under «Godkjenning»: [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
