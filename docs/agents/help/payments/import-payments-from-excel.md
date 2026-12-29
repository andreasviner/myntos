---
title: Import payments from Excel
description: How a person downloads the Excel (.xlsx) import template and bulk-imports incoming and outgoing payments on the Inn og ut page in Myntos. Use when someone has many payments or receipts to record at once (for example annual bookkeeping) and wants to fill in a spreadsheet instead of entering them one by one.
pages: /kontantstrom/
skill: myntos-kontantstrom
---

# Import payments from Excel

When a company has dozens or hundreds of payments to record at once (such as
periodic or bi-monthly bookkeeping), «Inn og ut» lets you download a ready-made
Excel template (`.xlsx`), fill in money in and money out across bank, credit
card (`2385`), and cash in one sheet, optionally enter an exact VAT amount for
mixed-VAT bills (such as mobile phone bills), preview and adjust every row
directly in the browser, and post the selected rows in one step. Like every
payment in Myntos, posted rows become immutable vouchers immediately and cannot
be deleted under bokføringsloven (only reversed or corrected in the register).

## They might ask

- «Hvor finner jeg inn-ut-mal (importmal) for Myntos?»
- «Hvordan masseimporterer jeg betalinger fra Excel?»
- «Kan jeg laste ned en Excel-mal for Inn og ut i Myntos?»
- «Jeg har 100 betalinger jeg vil føre samlet, må jeg ta en og en?»
- «Hvordan fører jeg en mobilregning med delvis mva i Excel-importen?»
- «Hvordan fører jeg kjøp betalt med kredittkort og betaling av kredittkortregningen?»
- "How do I bulk upload payments from Excel and adjust rows before posting in Myntos?"

## Before they start

- They need the role «Medlem», «Regnskapsfører», «Administrator» or «Eier». A «Leser» cannot
  import or post payments.
- Check that the right company is selected in the top bar: the downloaded
  template is tailored to that company's active categories and VAT registration
  status.

## Steps

1. Open «Inn og ut» (`/kontantstrom/`, «Bokfør» in the top menu).
2. Click «Importer fra Excel» in the top-right corner of the page (or click
   «Importer mange fra Excel» under «Beskrivelse»). The «Importer betalinger
   fra Excel» panel opens at the top of the page.
3. Click «Last ned importmal (.xlsx)» to download the Excel template
   (`myntos-inn-og-ut-mal.xlsx` in Norwegian Bokmål or
   `myntos-in-and-out-template.xlsx` in English; the headers and dropdown lists
   match the active UI language).
4. Open the `.xlsx` file in Excel, Numbers, or Google Sheets:
   - Keep the column headers in row 3 intact: do not rename, reorder, or delete
     columns, otherwise the import will fail.
   - Replace or delete the two example rows (rows 4 and 5) and fill in your own
     payments using the columns Dato, Retning (Inn/Ut), Kategori, Beskrivelse,
     Beløp inkl. mva, MVA-kode, MVA-beløp (optional), Motpart, and Betalt via
     (Bankkonto, Kredittkort, or Kontant).
   - Leave `MVA-beløp` blank to calculate VAT automatically from the VAT code.
     If the invoice prints a different VAT amount (for example a mixed-VAT
     mobile phone bill, a whole-krone rounded invoice with `øresavrunding`, or
     a bill with a VAT-free deduction such as *strømstøtte* or a prior
     overpayment), enter the total amount paid in `Beløp inkl. mva`, the VAT
     code in `MVA-kode`, and the exact VAT printed on the invoice in
     `MVA-beløp`. Myntos automatically splits that voucher into a taxable line
     (`MVA-beløp / rate`) and a VAT-free addition or deduction line (code `0`)
     so the books, MVA-melding, and SAF-T remain exact. Rows whose VAT exceeds
     the standard rate by more than `1,00 kr` of rounding are marked with
     «Høy mva» / «Sjekk mva» so you can verify them against the invoice before
     posting.
   - For bills paid with a credit card, choose «Kredittkort» under `Betalt via`
     (credits `2385 Kredittkortgjeld` instead of `1920 Bankinnskudd`, while
     booking the expense and VAT in the purchase period).
   - Use the dropdown lists or check the companion sheets («Kategorier» and
     «MVA-koder») for this company's valid categories and VAT codes.
5. Save the file and drag it onto «Velg eller dra Excel- eller CSV-fil hit» (or
   click to choose the file). Supports `.xlsx` and `.csv`, up to 5 MB and 500
   rows per upload.
6. Optional: keep «Opprett nye motparter automatisk i kontaktregisteret» ticked
   to create new counterparties automatically, or untick it to post without
   creating new party records.
7. Review and adjust rows in the preview table:
   - Check the summary totals («Inn», «Ut», «Netto», «Mva», «Omvendt mva (0 kr netto)»
     when deductible reverse-charge rows such as code `86` are present, and
     «Kredittkort» when credit-card rows are present), any «Mulig duplikat» or
     «Sjekk mva» warnings, and any «Feil» rows (use «Alle», «Klare», and «Feil»
     to filter). Deductible reverse-charge rows (`81`, `83`, `86`, `88`, `91`)
     are marked «Omvendt (0 netto)» and excluded from the regular «Mva» total
     because output and input VAT cancel out to `0 kr` payable while still
     reporting on the MVA-melding.
   - Untick the checkbox on any row you want to skip (for example a duplicate or
     example row).
   - Click «Tilpass» (or «Rett» on an error row) on any item to edit its date,
     direction, category, description, gross amount, VAT code, optional exact
     VAT amount («MVA-beløp (valgfritt)»), counterparty, or payment method
     («Bankkonto», «Kredittkort», «Kontant») directly in the preview. Use
     «Kontroller endringer», «Forrige rad», «Neste rad», and «Ferdig» to step
     through and re-validate rows before posting.
8. Click «Bokfør … betalinger» to post all selected valid rows to the register.
   Each row receives a bilagsnummer and appears immediately in the register
   below.
9. When you later pay the credit card bill from your bank account, check
   «Kredittkortgjeld» in the «Oversikt» sidebar on `/kontantstrom/` and click
   «Betal kredittkortregning» (or enter a row with category «Betaling av
   kredittkort», VAT code `0`, and «Betalt via» = «Bankkonto»). This posts
   Debit `2385` / Credit `1920` without VAT so the credit card liability returns
   to `0,00 kr`.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Fant ikke kolonneoverskriftene …» | Row 3 headers were renamed, deleted, or the wrong file was uploaded | Download a fresh template with «Last ned importmal (.xlsx)» and keep row 3 headers unchanged |
| «Filen har … rader, som er over grensen på 500 rader …» | More than 500 data rows in one file | Split the spreadsheet into batches of at most 500 rows and import one batch at a time |
| «ugyldig kategori …» on a row | Category does not match an active category in these books | Pick one from the dropdown or the «Kategorier» sheet (or enter a 4-digit NS 4102 account number) |
| «selskapet er ikke mva-registrert på denne datoen …» | A VAT-only sales category or deductible VAT code was used for a non-VAT-registered date | Choose «Salg uten mva» and VAT code `0` (or leave MVA-kode blank) |
| «perioden … er låst» or «regnskapsåret … er avsluttet» | The row's date falls in a locked month or closed year | Fix the date, or unlock the period under «Perioder» / reopen the year under «Årsavslutning» |

## Good to know

- Bokføringsloven § 10 requires supporting documentation (`bilag`) for
  purchases and sales. After posting, open any voucher in the register below
  and attach its receipt or invoice with «Legg ved bilag»:
  [Attach a receipt to a payment already registered](https://myntos.no/llms/help/payments/attach-a-document-to-a-payment.md).
- Valid rows post inside individual savepoints: if a few rows have errors, the
  valid rows can still be posted, or you can fix the errors in Excel and click
  «Velg ny fil» before posting.
- Posted payments cannot be deleted. Fix any mistake afterwards with «Rediger»
  or «Reverser» in the register.
- If you are importing formal customer invoices (with invoice numbers and
  multiple lines) or migrating from another accounting program, use
  «Hent fra annet program» (`/tidligere-program/`).

## Related

- [Record a payment without a receipt](https://myntos.no/llms/help/payments/record-a-payment-without-a-receipt.md)
- [Attach a receipt to a payment already registered](https://myntos.no/llms/help/payments/attach-a-document-to-a-payment.md)
- [Choose what a payment was for](https://myntos.no/llms/help/payments/choose-what-a-payment-was-for.md)
- An agent with a key can do this through the API:
  [myntos-kontantstrom](https://myntos.no/llms/skills/myntos-kontantstrom.md)
