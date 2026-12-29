---
title: Receive and book an e-invoice (EHF)
description: How to view, download, book, dismiss or reopen incoming supplier e-invoices (innkommende e-faktura / EHF) received over Peppol on the Innboks page in Myntos. Use when someone asks where received EHF invoices show up, why an e-invoice has not arrived yet, or how to book a received e-invoice.
pages: /innkommende/
skill: myntos-innkommende-efaktura
---

# Receive and book an e-invoice (EHF)

When Peppol receiving is switched on for a company (enabled by default during
company setup, or turned on directly on «Innboks», the overview page, «Faktura»,
or «Innstillinger for selskapet» → «E-faktura»), supplier invoices and
credit notes sent as EHF over Peppol arrive automatically in Myntos under
«Innboks» (alongside any invoices emailed to the company's `@myntos.no`
address). A new e-invoice normally appears automatically within
seconds of the access point receiving it, and Myntos also checks by itself
every 30 minutes as a backup. Booking an incoming EHF posts a voucher in the
books and archives a readable PDF in the bilag archive, while keeping the
original received EHF XML unchanged under bokføringsloven § 13.

## They might ask

- «Hvor finner jeg mottatte e-fakturaer i Myntos?»
- «Hvordan bokfører jeg en innkommende EHF-faktura?»
- «Hvorfor har ikke leverandørfakturaen kommet inn ennå?»
- «Kan jeg avvise en e-faktura som jeg allerede har ført?»
- «Kan jeg velge kontonummer direkte i stedet for kategori når jeg bokfører EHF?»
- "How do I receive and book supplier EHF invoices in Myntos?"

## Before they start

- Peppol receiving turned on for the company under «Innstillinger for
  selskapet» → «E-faktura» → «Slå på mottak av e-faktura»:
  [Register for e-invoicing](https://myntos.no/llms/help/company-and-access/register-for-e-invoicing.md).
- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier» to book, dismiss or reopen an
  invoice. A «Leser» can view and download PDF and XML.

## Steps

1. Open «Innboks» in the top menu (`https://myntos.no/innkommende/`). When one
   or more unhandled («Nye») EHF or e-mail invoices are waiting, a red count
   badge appears beside «Innboks» until they are booked or dismissed.
2. Use the source toggle (**Alle**, **Kun e-faktura (EHF)**, **E-post og
   opplastet**) and status buttons (**Nye**, **Bokført**, **Avvist**,
   **Alle**, **Søppelpost**) to choose which invoices are listed. (**Søppelpost**
   holds attachment-less e-mails from unknown or unverified senders for 30 days
   before automatic deletion; EHF e-invoices never go to **Søppelpost**.)
3. Click a row in the list (or **Behandle ubehandlede**) to open the invoice
   across the full page width below the top menu: invoice details, amounts,
   dates, KID, bank account number, invoice lines, and links to «Last ned PDF»
   and «Last ned EHF (XML)» sit on the left, with booking and **Avvis** on the
   right, and **Tilbake** and **Neste ubehandlede** in the top right.
4. For unhandled NOK invoices, Myntos opens a compact confirmation card first
   (and places it at the top on phones) showing the supplier, due date, amount,
   «Konto», «MVA», clickable «Bilag», and «Bokføring». Press **«Bekreft og
   bokfør»** directly if everything matches, **«Avvis»** to dismiss, or
   **«Rediger»** to open the full «Bokfør som bilag» form (and **«Tilbake til
   kompakt visning»** to switch back). Under «Bokfør som bilag», check and fill
   in:
   - «Hvordan skal den bokføres?»: choose «Ubetalt leverandørfaktura (konto
     2400)» (default for EHF, so the bill appears under «Leverandørfakturaer»
     with its due date and KID pre-filled) or «Allerede betalt (bank eller
     kontant)» if the bill was already paid
   - «Hva gjaldt fakturaen?» (the cost/purchase category, or a refund category
     for a credit note). Prefer picking an exact NS 4102 account from the chart
     of accounts? Press **Velg konto direkte** beside the label to search by
     account number or name (**Kontonummer**), or **Bruk kategori** to return to
     the simplified list. This preference is saved to your account and can also
     be changed under **Din konto** (`/konto/`) → **Bokføring i Innboks**.
   - «Fakturadato» (or «Betalingsdato» if already paid) and «Beløp i NOK (inkl.
     mva)» (pre-filled for NOK invoices; for foreign currency invoices, type
     the NOK amount)
   - When booking onto account 2400: check «Forfallsdato» and «KID /
     betalingsreferanse» (both pre-filled from the EHF)
   - «Mva-kode» (pre-selected from the EHF's VAT rate) and, if already paid,
     «Betalt via» («Bank (1920)» or «Kontant (1900)»)
   - «Beskrivelse» (and when booking as already paid, whether to tick «Knytt
     til leverandør automatisk (opprett hvis den ikke finnes)»; when booking
     onto 2400 the supplier is linked or created automatically)
5. Press «Bokfør som ubetalt leverandørfaktura» (or «Bokfør bilag» if already
   paid). The voucher is posted (irreversible; correct mistakes by reversing)
   and the PDF is filed in the bilag archive automatically. When booked onto
   account 2400, click «Se under Leverandørfakturaer» to track its due date and
   record payment later.
6. **Optional direct bank payment (when PSD2 PIS is enabled):** for a regular
   invoice booked onto account 2400 (not a credit note), owners and
   administrators with an active full PSD2 bank connection also see
   **«Godkjenn og betal nå»**.
   - If the company has not yet accepted the PSD2 payment fee agreement, a popup
     explains the transaction fees and links directly to the fee agreement under
     «Innstillinger for selskapet» → «Tilkoblinger» → «Bankintegrasjon»
     (`/organisasjon/#bankgebyr`) without booking the invoice yet.
   - Once the fee agreement is accepted, a confirmation dialog displays the
     invoice amount plus the configured transaction fee (with **«Ja»**,
     **«Avbryt»**, and an **«Ikke vis denne igjen»** checkbox). Confirming books
     the EHF as an unpaid supplier invoice on account 2400 and immediately opens
     the PSD2 BankID payment dialog. Already-booked supplier invoices also show
     **«Betal i banken (PSD2)»**.

To clear an invoice that was already booked from a PDF or sent in error, press
«Avvis». Nothing is deleted; switch to «Avvist» and press «Åpne på nytt» if you
ever need to book it later.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Slå på mottak av e-faktura (EHF)» card at the top of «Innboks», or «E-fakturainnstillinger · Av» | Receiving is still off | Press «Slå på mottak av e-faktura» / «Aktiver sending og mottak av e-faktura» (or «Bekreft med ID-porten og slå på mottak» if unconfirmed) right on «Innboks», or ask an «Administrator» / «Eier» ([Register for e-invoicing](https://myntos.no/llms/help/company-and-access/register-for-e-invoicing.md)) |
| «Fakturaen er i EUR. Skriv inn beløpet i norske kroner (NOK) …» | Foreign currency invoice | Enter the NOK amount actually paid from the bank in «Beløp i NOK (inkl. mva)» |
| No «Bokfør som bilag» form | Their role is «Leser», or the invoice is already «Bokført» / «Avvist» | Ask someone with write access, or press «Åpne på nytt» if it was dismissed |
| «Mottak av e-faktura er ikke satt opp i denne installasjonen av Myntos.» | The installation has no e-invoice access point configured | Upload the supplier's PDF under «Bokfør» instead |
| «Fakturanummeret er allerede registrert» dialog | An active supplier invoice with the same supplier and invoice number already exists on account 2400 | Check the existing voucher first so the bill is not posted twice; press «Avbryt» (or «Avvis» on the inbox item) if it is a duplicate, or «Bokfør likevel» only if it is genuinely a separate invoice with a reused number |

## Good to know

- E-invoices arrive automatically as soon as the access point receives them,
  with an automatic backup check every 30 minutes. If a supplier invoice has not
  appeared yet, verify that receiving is turned on under «Innstillinger for
  selskapet» → «E-faktura» and check again shortly.
- Pressing «Bokfør som ubetalt leverandørfaktura» posts a voucher in the books;
  it does **not** pay the supplier. Use «Godkjenn og betal nå» (or «Betal i
  banken (PSD2)» after booking) when PSD2 PIS is enabled, or pay the bill in
  your online bank using the KID and kontonummer shown on the invoice.
- If the supplier embedded a PDF inside the EHF file, «Last ned PDF» and the
  archived bilag use that PDF; otherwise Myntos renders a clean A4 summary from
  the frozen EHF XML.
- Received EHF files are never deleted so they remain available for five years
  under bokføringsloven § 13.

## Related

- [Receive invoices by e-mail](https://myntos.no/llms/help/invoices/receive-invoices-by-email.md)
- [Register for e-invoicing](https://myntos.no/llms/help/company-and-access/register-for-e-invoicing.md)
- [Pay bills, payroll, VAT and taxes via PSD2](https://myntos.no/llms/help/bank/pay-bills-payroll-and-vat-via-psd2.md)
- [Record a payment from a receipt](https://myntos.no/llms/help/payments/record-a-payment-from-a-receipt.md)
- An agent with a key can sync, inspect and book incoming EHFs through the API:
  [myntos-innkommende-efaktura](https://myntos.no/llms/skills/myntos-innkommende-efaktura.md)
