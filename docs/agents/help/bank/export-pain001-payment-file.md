---
title: Export an ISO 20022 pain.001 payment file
description: How a person creates an ISO 20022 pain.001.001.03 payment batch (remittering) on the Betalinger page in Myntos from open supplier invoices, posted payroll runs (including Skatteetaten forskuddstrekk) or manual tax/MVA lines, completes two-person approval, downloads pain.001.xml for the nettbank, and uploads pain.002 status reports. Use when someone asks how to export payment files, pay multiple supplier bills or payroll in one bank upload, or read pain.002 feedback.
pages: /betalinger/
skill: myntos-betalinger
---

# Export an ISO 20022 pain.001 payment file

Instead of typing each supplier invoice, employee salary or tax transfer by
hand in the online bank, Myntos builds a standard Norwegian ISO 20022
`pain.001.001.03` XML file (remittering). Every Norwegian 11-digit account
number is checked with mod-11 and every KID with MOD10/MOD11 before the file is
created. Outgoing batches always require human approval (with optional
two-person four-eyes control) before the XML file can be downloaded and
uploaded to the nettbank.

## They might ask

- «Hvordan lager jeg en pain.001-fil til nettbanken?»
- «Kan jeg sende flere leverandørfakturaer til betaling samtidig (remittering)?»
- «Hvordan eksporterer jeg lønn og forskuddstrekk til banken?»
- «Hvordan laster jeg opp pain.002-kvitteringen fra banken?»
- "How do I export a pain.001 payment file in Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator», or «Eier» can draft a
  payment batch from supplier invoices or posted payroll runs. Approving a
  batch, adding manual payment lines, overriding creditor account/BIC/country,
  or disabling two-person approval requires «Administrator» or «Eier»
  (`organization:manage`). A «Leser» can view existing batches but cannot
  create or approve them.
- At least one company bank account is registered under «Selskapet» →
  «Kontonummer»:
  [Add a bank account](https://myntos.no/llms/help/company-and-access/add-a-bank-account.md).
- Supplier invoices to pay are registered under «Leverandørfakturaer» with the
  supplier's bank account number, and any payroll run to pay has been posted.
- If «Krev to-personers godkjenning» is left checked (recommended), a second
  colleague with «Administrator» or «Eier» (`organization:manage`) must approve
  the batch.

## Steps

1. Open «Betalinger» (`https://myntos.no/betalinger/`) and verify the company
   name in the page heading. Stay on the first tab «Remittering (pain.001)».
2. In the box «Opprett betalingsbunt»:
   - Choose «Betales fra bankkonto», «Utførelsesdato (forfall i bank)», and an
     optional «Notat (valgfritt)».
   - Under «Leverandørfakturaer (konto 2400)», tick the unpaid supplier
     invoices to include. Ticking an invoice reveals optional fields for
     «Kontonummer eller IBAN (valgfritt)», «BIC/SWIFT (valgfritt)» and
     «Mottakerland» when you need to enter international payment details or
     override the registered account (requires «Administrator» or «Eier»).
   - Under «Lønnskjøring (nettolønn og forskuddstrekk)», optionally select a
     posted payroll run. Leave «Ta med forskuddstrekk til Skatteetaten
     (7694.05.24802)» ticked to include the tax withholding transfer, and enter
     «KID til Skatteetaten (valgfritt)» if you have the KID from A-melding.
   - Under «Manuell betaling (skatt, MVA eller annet)» (requires
     «Administrator» or «Eier»), optionally add manual MVA, tax, domestic or
     international transfers by filling in «Type», «Mottakers navn»,
     «Kontonummer eller IBAN», «BIC/SWIFT (valgfritt)», «Valuta»,
     «Mottakerland», «Beløp», and either «KID (valgfritt)» or «Melding (hvis
     uten KID)», then pressing «Legg til manuell linje».
3. Keep «Krev to-personers godkjenning» checked for four-eyes control, or
   uncheck it if you are the only user in the company (unchecking requires
   «Administrator» or «Eier», `organization:manage`).
4. Press «Opprett betalingsbunt». The batch appears under «Betalingsbunter»
   with status «Utkast».
5. Approve the batch by pressing «Godkjenn bunt» (requires «Administrator» or
   «Eier»; when two-person approval is on, another colleague with
   «Administrator» or «Eier» logs in and presses «Godkjenn bunt»). The status
   changes to «Godkjent».
6. Press «Last ned pain.001.xml» and upload the downloaded XML file in your
   online bank's remittering / ISO 20022 upload view. The status updates to
   «Eksportert».
7. When the bank returns a `pain.002` status file (`CstmrPmtStsRpt`), press
   «Last opp pain.002-status» on the same batch card and choose the XML file.
   Myntos updates both the batch status («Sendt til bank», «Betalt», «Delvis
   betalt» or «Avvist») and each payment line under «Vis … betalingslinjer».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Selskapet har ingen registrert bankkonto ennå.» | No company bank account is registered yet | Follow «Legg til kontonummer under Selskapet» and return to «Betalinger» |
| «Kontonummeret har ugyldig mod-11 kontrollsiffer.» | The 11-digit Norwegian recipient account failed mod-11 check | Check the digits on the invoice or supplier card and fix the typo |
| «KID-nummeret har feil kontrollsiffer (MOD10/MOD11).» | The KID failed Norwegian checksum validation | Re-read the KID from the invoice or A-melding |
| No «Godkjenn bunt» button, with message «To-personers godkjenning krever at en annen kollega godkjenner bunten.» | You created the batch and two-person approval is active | Ask another colleague with «Administrator» or «Eier» role (`organization:manage`) to approve it |
| «Last ned pain.001.xml» is not shown | The batch is still «Utkast» or was «Avvist» | Complete approval first, or create a corrected batch if the bank rejected it |
| «Fikk ikke lest pain.002-filen.» | The uploaded XML is not a `pain.002` report or belongs to another batch reference | Confirm you selected the bank's `pain.002` file matching this batch's reference |

## Good to know

- Exporting `pain.001.xml` does not post the payment in the ledger yet. Once the
  bank executes the transfers and sends the `camt.053` statement, reconcile and
  settle the outgoing lines on «Bankavstemming» (or mark the supplier invoices
  paid under «Leverandørfakturaer»).
- An AI agent with an API key can draft a payment batch and upload `pain.002`
  feedback, but **can never approve an outgoing payment batch**: «Godkjenn
  bunt» is strictly human-only.

## Related

- [Import OCR Giro and camt.054 KID payments](https://myntos.no/llms/help/bank/import-ocr-and-camt054-payments.md)
- [Pay a supplier invoice](https://myntos.no/llms/help/invoices/pay-a-supplier-invoice.md)
- [Import a bank statement](https://myntos.no/llms/help/bank/import-a-bank-statement.md)
- An agent with a key can draft batches and read status through the API:
  [myntos-betalinger](https://myntos.no/llms/skills/myntos-betalinger.md)
