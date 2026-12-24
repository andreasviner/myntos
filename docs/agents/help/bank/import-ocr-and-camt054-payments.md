---
title: Import OCR Giro and camt.054 KID payments
description: How a person uploads a Nets OCR Giro or ISO 20022 camt.054 incoming KID payment file on the Betalinger page in Myntos, reviews automatic customer invoice matches, settles them in one click, and uses the Kontoavstemming and Bankkobling (PSD2) tabs. Use when someone asks how to import OCR or camt.054 files, auto-match KID payments, reconcile multiple bank accounts to GL accounts, or check PSD2 bank connection status.
pages: /betalinger/
skill: myntos-betalinger
---

# Import OCR Giro and camt.054 KID payments

When customers pay invoices with KID, Norwegian banks deliver daily payment
files in **Nets OCR Giro** fixed-width format or **ISO 20022 `camt.054`** XML.
Uploading that file under «Betalinger» archives it (deduplicated with SHA-256),
matches every KID against open customer invoices on account `1500`, and lets
you post all matched `innbetaling_faktura` vouchers in a single atomic click.

## They might ask

- «Hvordan importerer jeg OCR-fil fra Nets?»
- «Hvordan leser jeg inn en camt.054-fil med KID-innbetalinger?»
- «Kan Myntos bokføre flere kundeinnbetalinger med KID samtidig?»
- «Hvordan kobler jeg sparekonto til konto 1921 eller driftskreditt til 2390?»
- «Har Myntos automatisk PSD2-bankkobling med ZTL eller Aritma?»

## Before they start

- The role «Medlem», «Administrator» or «Eier» to import and settle OCR files
  (and «Administrator» or «Eier» to change a bank account's GL mapping or start
  a PSD2 bank consent).
- Customer invoices have been issued with KID numbers:
  [Use a KID on an invoice](https://myntos.no/llms/help/invoices/use-a-kid-on-an-invoice.md).
- An active OCR agreement with your bank:
  [Set up an OCR agreement (KID) with your bank](https://myntos.no/llms/help/bank/set-up-ocr-and-kid-with-your-bank.md)
  (also linked from «Slik setter du opp OCR/KID i banken» under «Importer OCR
  eller camt.054»).
- The Nets OCR Giro file (`.ocr`, `.txt`, `.dat`) or `camt.054` XML file
  downloaded from your online bank.

## Steps: Import and settle OCR or camt.054

1. Open «Betalinger» (`https://myntos.no/betalinger/`) and select the tab
   «OCR og camt.054».
2. In the box «Importer OCR eller camt.054», pick your file under
   «Betalingsfil fra banken (Nets OCR Giro eller ISO 20022 camt.054)» and press
   «Importer fil».
3. Myntos archives the file without posting anything yet. Under «Importerte
   KID-filer», inspect each row's date, KID, payer, amount, matched invoice and
   status badge:
   - «Treff»: matches an open customer invoice with sufficient remaining
     balance.
   - «Overbetaling»: payment is larger than the remaining balance on the
     invoice.
   - «Allerede betalt»: the invoice is already paid in full.
   - «Ukjent KID»: no open customer invoice in this company has that KID.
4. When the matches look right, press «Bokfør alle treff» on the file card.
   Myntos posts one permanent `innbetaling_faktura` voucher (debit `1920`,
   credit `1500`) per matched line in one atomic transaction and displays the
   posted voucher numbers next to each row.

## Steps: Compare bank accounts against GL and split a voucher

1. Select the tab «Kontoavstemming» on «Betalinger».
2. Under «Bankkonto mot hovedbok», review each registered bank account's
   currency, mapped general ledger account (`1920` by default), GL balance,
   latest `camt.053` bank balance, difference, unmatched line count and status
   («Avstemt», «Avvik» or «Mangler utskrift»). Change «Per dato» to check a
   specific cutoff date. When two or more bank accounts share the same general
   ledger account (for example two accounts mapped to `1920`), Myntos marks
   them «Samlet under 1920» and compares their combined bank balance against
   the shared general ledger balance in a summary box below the table while
   keeping each account's individual bank balance visible.
3. If you are «Administrator» or «Eier», choose another active balance-sheet
   account (for example `1921` sparekonto, `1925` valutakonto or `2390`
   driftskreditt) and currency in the «Kobling» column and press «Lagre
   kobling».
4. If a single posted bank voucher hit the bank statement as two or more
   separate lines that add up to the voucher amount to the exact øre, expand
   «Fordel ett bilag på flere banklinjer», pick the voucher and matching bank
   lines, and press «Avstem valgte linjer».

## Steps: Connect your bank with Open Banking (PSD2 / ZTL Payment)

1. Select the tab «Bankkobling (PSD2)» on «Betalinger».
2. Under «Automatisk bankkobling (Open Banking / PSD2)», verify that ZTL Payment
   is configured (and that the company has an active paid plan in production;
   sandbox testing is unlocked).
3. Under «Selskapsgodkjenning hos ZTL», an «Administrator» or «Eier» presses
   «Start selskapsgodkjenning» (or «Åpne ZTL-signering» to open a fresh
   onboarding link) and completes KYC/AML signing with BankID. If you need
   foreign-currency payments, press «Aktiver utenlandsbetalinger» once
   onboarding is approved.
4. Under «Banksamtykke (BankID)», choose «Leverandør» («ZTL Payment»), «Bank»
   (plus «Bankgren» where applicable, such as Danske Bank), optional «Bruker-ID i
   banken», «Kontotype», and «Gyldighetstid» (180 or 90 days), then press «Start
   bankkobling» and complete BankID authentication. Active consents appear under
   «Registrerte samtykker» with renewal reminders before expiry.
5. Under «Tilkoblede bankkontoer og transaksjonssynk», press «Hent kontoer fra
   bank» to discover accounts, «Oppdater saldo» for real-time booked and
   available balances, or «Synkroniser transaksjoner» to pull booked entries
   straight into «Bankavstemming» (also available directly on `/bank/` under
   «Hent direkte fra bank (PSD2)»).
6. Under «Direkte bankbetaling (PSD2)», «Administrator» or «Eier» can initiate
   single or basket domestic payments («Innenlands / kurv»), international FX
   payments («Utland / valuta», with live quote countdown and binding FX terms
   checkbox), Norwegian payroll («Lønn», before 11:00 for same-day execution),
   or send an approved «Send godkjent bunt», and then approve selected items
   with BankID («Godkjenn valgte i bank (BankID)») or cancel scheduled payments.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Denne filen er allerede importert tidligere (deduplisert med SHA-256).» | The exact same file bytes were uploaded before | Safe: no duplicate was created; review the existing card under «Importerte KID-filer» |
| No «Bokfør alle treff» button, showing «Ingen åpne treff» | Every row is already settled, unknown KID, already paid or an overpayment | Check «Ukjent KID» or «Overbetaling» rows manually under «Fakturaer» or «Bankavstemming» |
| Settlement fails with a locked-period message | One of the payment dates falls in a locked accounting month | Because settlement is atomic, nothing was posted; unlock the month first or settle only open periods |
| «Start bankkobling» reports provider not configured | PSD2 API credentials (such as ZTL or Aritma keys) are not yet added to the server environment | Continue using manual `camt.053` and OCR/`camt.054` file uploads until live bank credentials are configured |

## Good to know

- Importing the OCR/`camt.054` file is permanent (it is archived as primary
  documentation), while posting is a separate explicit click on «Bokfør alle
  treff».
- Foreign-currency `camt.053` statements (EUR, USD, GBP, SEK, DKK) imported on
  «Bankavstemming» are converted to NOK using Norges Bank's exchange rate while
  preserving original currency metadata.
- If an AI agent imports or settles OCR files, or starts a PSD2 consent, the
  request may wait for your approval under «Godkjenning»:
  [Approve what an AI asks](https://myntos.no/llms/help/ai/approve-what-an-ai-asks.md).

## Related

- [Set up an OCR agreement (KID) with your bank](https://myntos.no/llms/help/bank/set-up-ocr-and-kid-with-your-bank.md)
- [Export an ISO 20022 pain.001 payment file](https://myntos.no/llms/help/bank/export-pain001-payment-file.md)
- [Import a bank statement](https://myntos.no/llms/help/bank/import-a-bank-statement.md)
- [Understand the bank reconciliation](https://myntos.no/llms/help/bank/understand-the-bank-reconciliation.md)
- An agent with a key can automate OCR import and GL comparison via the API:
  [myntos-betalinger](https://myntos.no/llms/skills/myntos-betalinger.md)
