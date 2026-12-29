---
title: See every voucher in the books
description: How a person sees every posted voucher (bilag) in Myntos on the Bilag page, whatever made it (payments, invoices, VAT settlements, the opening balance, vouchers brought over from Tripletex, Conta, Fiken or another program, manual vouchers, the year-end), opens one to see its lines, attaches PDF or image documentation directly onto any posted voucher (including imported prior-year vouchers) with «Legg ved bilag», and narrows the list by month, where it came from, account, text or whether it has a document. Use when someone cannot find their vouchers, wants to attach a PDF or receipt to an imported or posted voucher, asks whether an import from the old program came over, or wants to look a voucher up.
pages: /bilag/
skill: myntos-bilag
---

# See every voucher in the books

«Bilag» lists every voucher posted in the books for a year, newest first, no
matter what made it. «Bokfør» shows only the payments registered in Myntos,
so this is the page for everything else too: the opening balance, the vouchers
brought over from the previous accounting program, manual vouchers and the
year-end. Posted accounting lines are never changed or deleted
(bokføringsloven), and a correction is made where the voucher was made, while
missing documentation (PDFs or photos) can be attached directly onto any
non-reversed voucher here (append-only archive under bokføringsloven § 13).

## They might ask

- «Jeg har importert fra Tripletex, men finner ikke bilagene»
- «Kan jeg legge til vedlegg (PDF) på et gammelt eller importert bilag?»
- «Hvor ser jeg alle bilagene?»
- «Hva står på bilag 2026-240?»
- «Jeg har lagt vedleggene fra Tripletex i arkivet, men ser dem ikke»
- "Where can I see all the entries in Myntos?"
- "Can I attach a PDF receipt to an imported voucher from 2024?"

## Before they start

Any role with access to the books («Leser», «Revisor», «Medlem»,
«Regnskapsfører», «Administrator» or «Eier») can read vouchers. Attaching a file
with «Legg ved bilag» needs the role «Medlem», «Regnskapsfører», «Administrator»
or «Eier».

## Steps

1. Open `https://myntos.no/bilag/`: «Se alle bilag →» under «Siste bevegelser»
   on «Oversikt», «Se bilagene» after an import on «Hent regnskapet fra et
   annet program», or «Se bilagene med dokument» after the documents from
   Tripletex were put in the archive there.
2. Choose «År», and if they want, «Måned».
3. «Ført fra» narrows to where the vouchers came from, each with how many
   there are in the year: «Betaling», «Faktura», «Mva-oppgjør», «Inngående
   balanse», «Tidligere program» (brought over from the old program),
   «Manuelt bilag», «Årsavslutning».
4. «Konto» narrows to vouchers with a line on one account, and «Søk» to text
   or a voucher number. Press «Vis». «Bare bilag med dokument», a box under
   them, shows only the vouchers with a file in the bilag archive, at once.
   «Nullstill» clears the choices.
5. Each row has «Dato», «Bilag» (the number), «Tekst», «Ført fra» and «Beløp».
   A voucher from the old program shows under its text where its documentation
   is («Tripletex bilag 240-2026»), and a voucher with files in the bilag
   archive says how many («1 dokument», «2 dokumenter»). Press the number to
   open the voucher's lines: account, text, customer or supplier, VAT code,
   avdeling, debit and credit, the documents as links that open the file, and
   who registered it.
6. To attach a PDF or image (PNG, JPEG, WebP, GIF, HEIC, up to 25 MB per file)
   directly to a posted voucher (including imported vouchers from earlier years
   such as 2024 or 2025), open the voucher by pressing its voucher number and
   press **«Legg ved bilag»**. You can select one or several files at once.
7. If you attached the wrong file by mistake, press **«Fjern»** next to the
   file and confirm. The file is hidden from the voucher and excluded from
   duplicate-file warnings and KI reading, while kept untouched in the five-year
   audit trail under bokføringsloven § 13. Any removed files on a voucher can be
   inspected anytime under **«Vis 1 fjernet vedlegg»** (or **«Vis … fjernede
   vedlegg»**).
8. «Vis flere» loads the next 100, further back in time. A year brought over
   is often several hundred vouchers: one from early in the year is pages
   down. Choose «Måned», or tick «Bare bilag med dokument» to find the
   documents.

## Good to know

- A struck-through row has been reversed; the reversal is its own row.
- The choices stay in the page's address, so the view can be bookmarked or
  shared with a colleague who has access to the same books.
- To upload many historical PDFs from another program at once (for example from
  Conta), pack them into a single `.zip` archive and drop the ZIP on
  «Hent regnskapet fra et annet program» (`/tidligere-program/`): Myntos matches
  filenames carrying voucher numbers automatically and archives the rest under
  «Dokumenter fra eksporten». Single ordinary PDFs are not uploaded there: use
  «Legg ved bilag» on the voucher here instead.
- To see the money in and out of the bank with the balance:
  [See what went in and out of the bank](https://myntos.no/llms/help/vouchers/see-what-went-in-and-out-of-the-bank.md).
- A voucher brought over from Tripletex has its receipt or invoice here once
  the printout of the vouchers has been uploaded:
  [Bring the documents behind the vouchers over from Tripletex](https://myntos.no/llms/help/opening-balance-and-year-end/bring-the-documents-over-from-tripletex.md).

## Related

- [Bring your books over from the previous program's SAF-T files](https://myntos.no/llms/help/opening-balance-and-year-end/bring-your-books-over-from-saf-t-files.md)
- [Read the payment register](https://myntos.no/llms/help/payments/read-the-payment-register.md)
- An agent with a key can read the same through the API:
  [myntos-bilag](https://myntos.no/llms/skills/myntos-bilag.md)
