---
title: Pay bills, payroll, VAT and taxes via PSD2
description: How a person initiates and signs direct BankID bank payments via PSD2 from supplier invoices, posted payroll runs (including forskuddstrekk), filed MVA returns, Skatteetaten claims, or the Betalinger page, handles four-eyes approval and FX quotes, downloads or archives payment proofs, and books completed payments in one click. Use when someone asks how to pay bills, salaries, VAT, or taxes directly from Myntos.
pages: /organisasjon/ /betalinger/ /bank/ /innkommende/ /leverandorfaktura/ /lonn/ /mva/ /meldinger/
skill: myntos-betalinger
---

# Pay bills, payroll, VAT and taxes via PSD2

When your company has an active PSD2 bank connection through ZTL Payment, you
can initiate and sign domestic bills, cross-border FX payments, Norwegian
payroll (with forskuddstrekk), filed MVA returns, and Skatteetaten tax claims
directly from Myntos using BankID. Creating a payment and signing it with
BankID are always two explicit human steps, and once the bank executes the
payment, Myntos matches it automatically by `EndToEndId` for 1-click booking.

## They might ask

- «Hvordan betaler jeg en leverandørfaktura direkte fra Myntos?»
- «Kan jeg betale flere leverandørfakturaer samtidig med BankID?»
- «Hvordan utbetaler jeg lønn og forskuddstrekk direkte til banken?»
- «Hvordan betaler jeg MVA eller skattekrav med PSD2?»
- «Hvordan fungerer to-personers godkjenning (PartlySigned) og valutakurs på utenlandsbetaling?»
- «Hvordan bokfører jeg en fullført PSD2-betaling?»
- "How do I pay bills, payroll, or VAT directly from Myntos with BankID?"

## Before they start

- An active paid subscription (live PSD2 is not included on the free plan or
  during a free trial). Manual `camt.053`, OCR/`camt.054`, and `pain.001` files
  remain free on all plans.
- The role «Administrator» or «Eier» (`organization:manage`) in the company.
  Initiating, approving, refreshing FX quotes on, or cancelling live PSD2
  payments is strictly human-only and never available to API keys.
- Accepted PSD2 payment fee billing agreement: before initiating or approving
  outgoing live PSD2 payments, a company owner («Eier», `billing:manage`) must
  accept «Priser og gebyravtale for bankbetalinger» under «Avansert» inside
  «Bankintegrasjon» (`/organisasjon/#bankgebyr`). If a user presses a PSD2 pay
  button before the agreement is accepted, Myntos shows a popup explaining the
  configured per-transaction fees with a direct «Gå til gebyravtale» link to
  `/organisasjon/#bankgebyr`. Executed payments cost **2.50 kr** per domestic
  payment, **5.00 kr** per domestic salary transaction, and **0 kr** for
  international payments (excl. VAT, configured via `.env`), accruing across
  months and invoiced monthly only once accrued fees reach **100 kr excl. VAT**.
  Cancelled, rejected, or unexecuted payments cost 0 kr.
- Full PSD2 payment initiation (PIS) enabled on the company (not read-only AIS)
  and at least one active connected PSD2 bank account:
  [Connect your bank with Open Banking (PSD2)](https://myntos.no/llms/help/bank/connect-your-bank-with-psd2.md).
- For foreign-currency cross-border payments, international payments must be
  activated under «Bankintegrasjon» → «Avansert» → «Selskapsgodkjenning og
  avslutning» → «Aktiver utenlandsbetalinger».

## Steps

### 1. Pay directly from a workflow page

1. Open the page where the obligation lives:
   - **Incoming invoices (`/innkommende/`):** on an unhandled EHF or e-mail
     invoice booked as «Ubetalt leverandørfaktura (konto 2400)» (not a credit
     note), press «Godkjenn og betal nå» to confirm, book onto account 2400,
     and immediately open the BankID payment dialog. Already-booked incoming
     supplier invoices also offer «Betal i banken (PSD2)».
   - **Supplier invoices (`/leverandorfaktura/`):** press «Betal i banken (PSD2)»
     on one open invoice, or tick multiple open invoices and press «Betal valgte
     i banken (PSD2)» (use «Fjern valg» to clear the selection).
   - **Payroll (`/lonn/`):** on a posted payroll run, press «Utbetal lønn via
     bank (PSD2)». Leave «Inkluder forskuddstrekk til Skatteetaten (…)» checked
     to also send withholding tax to account `7694.05.24802` (due the next
     Norwegian business day), and optionally fill in «KID for forskuddstrekk
     (valgfritt)».
   - **VAT (`/mva/`):** on a filed MVA return with an amount payable, press
     «Betal MVA i banken (PSD2)».
   - **Skatteetaten claims (`/meldinger/`):** under Krav og betalinger, press
     «Betal krav i banken (PSD2)» on an open claim.
2. Confirm the pre-payment fee dialog:
   - If the company has not yet accepted the PSD2 fee agreement, a popup
     explains the transaction fees and links directly to «Gå til gebyravtale»
     (`/organisasjon/#bankgebyr`).
   - Once the fee agreement is accepted, a confirmation dialog («Bekreft
     betaling via Myntos») displays the payment amount plus the configured
     transaction fee with **«Ja»**, **«Avbryt»**, and an **«Ikke vis denne
     igjen»** checkbox (saved on your Myntos account so you do not have to see
     that reminder on every payment).
3. In the payment dialog:
   - Choose «Fra bankkonto» (shows live available balance and warns if the total
     exceeds available funds).
   - Fill in any missing recipient «Kontonummer / IBAN» (and optional «BIC /
     SWIFT (valgfritt)») if prompted.
   - Check «Forfallsdato» (or «Felles forfallsdato (valgfritt)» for multi-bill
     payments) and select «BankID-metode»: «BankID i nettleser» (Redirect) or
     «QR-kode i mobilbank» (QR).
4. Press «Opprett betaling i banken».
5. Review the created instructions (including any timing notice or FX quote
   countdown), tick the binding FX agreement box if paying in foreign currency,
   and press «Godkjenn med BankID».
   - When a payroll run includes forskuddstrekk or international employees, ZTL
     requires separate BankID signatures: press «Godkjenn lønn med BankID» and
     «Godkjenn forskuddstrekk / utland med BankID» separately.
6. Complete BankID in the bank window or scan the QR code. After redirect-based
   BankID approval, the bank sends you straight back to the same workflow page
   (for example `/innkommende/?ehf=…`, `/leverandorfaktura/`, `/lonn/`,
   `/mva/`, or `/meldinger/`) with a live confirmation dialog showing bank
   status, 1-click «Bokfør betaling» when already completed, «Oppdater status»,
   or «Prøv BankID på nytt» if BankID was cancelled. Follow «Se under
   Bankintegrasjon» anytime to manage all bank payments.

### 2. Create or manage payments on `/organisasjon/#bankintegrasjon`

1. Open «Innstillinger for selskapet» → «Tilkoblinger» → «Bankintegrasjon»
   (`https://myntos.no/organisasjon/#bankintegrasjon`), expand «Avansert:
   samtykker, kontoer, gebyravtale og direkte betalinger», and scroll to
   «Direkte bankbetaling».
2. Pick «Betal fra tilkoblet bankkonto» and choose a mode:
   - **«Innenlands / kurv»:** enter recipient, account, amount, due date, and
     KID or message; press «Legg til i kurv» for multi-payment baskets or
     «Opprett betaling i bank».
   - **«Utland / valuta»:** enter IBAN, BIC/SWIFT, currency, address, and due
     date (SPOT or forward FWD), then press «Hent kurs og opprett
     utenlandsbetaling».
   - **«Lønnsutbetaling»:** add employees with «Legg til ansatt» and press
     «Opprett lønnsutbetaling».
   - **«Send godkjent bunt»:** pick an approved `pain.001` batch and press «Send
     betalingsbunt til bank».
3. Under «Opprettede bankbetalinger»:
   - Tick payments and press «Godkjenn valgte i bank (BankID)», or press
     «Godkjenn i bank (BankID)» on a single payment.
   - **Four-eyes second signature (`PartlySigned`):** when your bank requires two
     approvers, the second signatory opens «Innstillinger for selskapet» →
     «Tilkoblinger» → «Bankintegrasjon» → «Avansert» and presses «2. godkjenning
     i bank (BankID)».
   - **Cross-border FX quote countdown:** watch the live timer («Bindende kurs
     utløper om …»). If the quote expires before signing, press «Oppdater
     valutakurs» to fetch a fresh binding rate, tick «Jeg bekrefter at jeg
     inngår en bindende valutakursavtale og er kjent med at kansellering kan
     medføre kanselleringsgebyr.», and sign again.
   - **Payment proof PDFs:** on cross-border payments, press «Last ned
     betalingsbevis (PDF)» to download the progress/receipt PDF or «Arkiver i
     dokumentarkiv» to save it directly into «Dokumentarkiv» (`/dokumentarkiv/`).
   - Press «Oppdater status» to poll the bank immediately, or «Avbryt betaling»
     to cancel an unexecuted payment (cancelling a `FWD` FX contract asks for
     cancellation-fee confirmation and may require BankID).

### 3. Book a completed payment in one click

1. Once the payment reaches status `Completed`:
   - On «Innstillinger for selskapet» → «Tilkoblinger» → «Bankintegrasjon» →
     «Avansert» under «Opprettede bankbetalinger», press «Bokfør betaling».
   - Or on «Bankavstemming» (`/bank/`), find the synced bank movement tagged
     «Betalt via PSD2» and press «Bokfør PSD2-betaling».
2. Myntos posts the balanced settlement voucher (settling the linked supplier
   invoice, payroll, or MVA obligation, including realized FX agio `8060` or
   disagio `8160` from ZTL's settled NOK amount on foreign-currency bills) and
   links the bank line automatically.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Godkjenn og betal nå» or «Betal i banken (PSD2)» button on `/innkommende/`, `/leverandorfaktura/`, `/lonn/`, `/mva/`, or `/meldinger/` | Missing «Administrator»/«Eier» role, read-only AIS bank connection (PIS not upgraded yet), or no active PSD2 bank account | Upgrade to full payments and connect an account under «Innstillinger for selskapet» → «Tilkoblinger» → «Bankintegrasjon» (`/organisasjon/#bankintegrasjon`), or ask an «Administrator»/«Eier» |
| «Advarsel: beløpet overstiger disponibel saldo på konto.» | Live available balance is lower than the payment total | Pick another source account, adjust the due date, or transfer funds before approving |
| «Valutakurs utløpt – oppdater valutakurs før godkjenning» | The ZTL binding FX quote expired before BankID finished | Press «Oppdater valutakurs» and approve within the countdown window |
| International payment rejected on a weekend | ZTL international FX market is closed Friday 23:00 to Monday 08:00 (Oslo time) | Initiate the cross-border payment during weekday opening hours (SPOT after Friday 16:00 executes Monday) |
| «Bekreft den bindende valutakursavtalen før du godkjenner med BankID.» | The mandatory FX terms checkbox was not ticked | Tick the FX confirmation checkbox and press «Godkjenn med BankID» again |
| Status stays `PartlySigned` | Your bank requires a second corporate signatory (four-eyes) | Have the second authorised signer press «2. godkjenning i bank (BankID)» |
| «Betaling via Myntos krever gebyravtale» popup or `403 open_banking_fee_agreement_required` | The company owner has not accepted the PSD2 per-payment fee agreement yet | Follow «Gå til gebyravtale» (`/organisasjon/#bankgebyr`) so a company owner («Eier») can accept «Priser og gebyravtale for bankbetalinger» |
| «Mottakerkontoen til … mangler OCR-avtale for KID (…). Betalingen er i stedet klargjort med betalingsmelding …» or «Mottakerkontoen godtok ikke KID. Du kan sende betalingen med vanlig betalingsmelding i stedet:» (`422 open_banking_ocr_not_supported`) | The supplier's bank account does not hold an active Nets OCR agreement for KID, or the bank rejected the KID reference | When the bank confirms no OCR agreement exists, Myntos automatically prepares the payment with the invoice number as a plain message before BankID approval. If the bank returns a generic KID error, check «Betalingsmelding (…)» in the payment dialog and press «Opprett med betalingsmelding i stedet» |
| «Automatisk bankkobling (PSD2) krever et aktivt betalt abonnement…» (`403 open_banking_plan_required`) | Live PSD2 requires an active paid subscription (free plan and free trials are excluded) | Activate a paid plan under `/planer/`, or use free `pain.001` / `camt.053` files |

## Good to know

- **Norwegian payroll timing (Oslo time):** same-day payroll must be created
  before 11:00 (credited around 15:30). Payroll created before 23:59 with
  tomorrow's due date is normally credited around 09:30–10:00.
- **No silent ledger posting:** initiating or signing a bank payment never posts
  a voucher automatically before execution; booking happens explicitly when you
  press «Bokfør betaling» or «Bokfør PSD2-betaling» (or match the line under
  «Bankavstemming»).
- **Strict human-only boundary:** AI assistants and API keys can check payment
  status and propose booking a completed payment, but can **never** initiate,
  approve, refresh FX quotes on, or cancel a bank payment.

## Related

- [Connect your bank with Open Banking (PSD2)](https://myntos.no/llms/help/bank/connect-your-bank-with-psd2.md)
- [Import a bank statement](https://myntos.no/llms/help/bank/import-a-bank-statement.md)
- [Export an ISO 20022 pain.001 payment file](https://myntos.no/llms/help/bank/export-pain001-payment-file.md)
- [Pay a supplier invoice](https://myntos.no/llms/help/invoices/pay-a-supplier-invoice.md)
- [Run monthly payroll and download payslips](https://myntos.no/llms/help/payroll/run-monthly-payroll.md)
- An agent with a key can inspect status and book completed payments through
  the API: [myntos-betalinger](https://myntos.no/llms/skills/myntos-betalinger.md)
