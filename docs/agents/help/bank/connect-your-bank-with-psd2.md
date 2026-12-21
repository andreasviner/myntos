---
title: Connect your bank with Open Banking (PSD2)
description: How a person completes ZTL company onboarding, creates a 90 or 180-day BankID bank consent, toggles automatic sync, registers connected accounts in one click, syncs transactions, views live balances across Myntos, or cancels the ZTL subscription. Use when someone asks how to connect their Norwegian bank directly to Myntos.
pages: / /betalinger/ /bank/ /faktura/ /likviditet/ /avstemming/ /klienter/ /organisasjon/
skill: myntos-betalinger
---

# Connect your bank with Open Banking (PSD2)

Myntos integrates directly with 90 Norwegian banks (plus Nordic banks) through
ZTL Payment V2 using PSD2 Open Banking. Once connected, Myntos fetches live
booked and available balances and syncs booked transactions automatically into
«Bankavstemming» (both scheduled twice daily in the background and automatically
when you open «Bankavstemming» if an account has not synced recently) without
uploading `camt.053` or `CSV` files, and enables direct BankID payments. In
production, live PSD2 bank integration requires an active paid plan (starting at
49 kr/month excl. VAT) because each onboarded company incurs a recurring
aggregator fee, while manual `camt.053` and `CSV` import, OCR/`camt.054`, and
`pain.001` remain `0 kr` forever.

## They might ask

- «Hvordan kobler jeg banken til Myntos?»
- «Har Myntos automatisk bankkobling (PSD2)?»
- «Hvordan slår jeg på automatisk synkronisering av banktransaksjoner?»
- «Hvor ser jeg sanntidssaldo fra banken i Myntos?»
- «Hvordan avslutter jeg ZTL-bankkoblingen?»
- "How do I connect my Norwegian bank to Myntos via PSD2?"

## Before they start

- The role «Administrator» or «Eier» (`organization:manage`) in the company is
  required to run ZTL company onboarding, create or revoke BankID consents,
  register bank accounts, and cancel the ZTL subscription. A «Medlem» can sync
  transactions and view live balances once a consent is active.
- An active paid plan in production ([Buy a KI plan for a company](https://myntos.no/llms/help/ai/buy-a-ki-plan.md)).
  In sandbox or self-hosted deployments with your own ZTL credentials, no plan
  gate applies.
- BankID for signing the ZTL customer agreement and authorizing bank access.

## Steps

### 1. Activate bank integration (once per company)

1. Open «Mer» → «Bankintegrasjon» (or open the company menu at the top right,
   choose «Innstillinger for selskapet», select the tab «Tilkoblinger», and
   scroll to «Bankintegrasjon» directly below «Altinn-tilkobling
   (systembruker)», `https://myntos.no/organisasjon/#bankintegrasjon`).
   After starting a paid plan, you can also click «Sett opp bankintegrasjon →»
   on `/planer/` or open «Oppsett» (`/organisasjon/#oppsett`) and press «Sett
   opp bankintegrasjon». On the free plan, «Koble til bank» is grayed out
   beside «Se betalte planer →».
2. Verify the company name in the page heading.
3. In the «Bankintegrasjon» card, press **«Koble til bank»** to activate
   automatic bank feeds and real-time balances immediately inside Myntos
   (without external KYC onboarding), and go straight to step 2 (BankID at your
   bank).
   *(If full company approval at ZTL was already started earlier for this
   organisation number, the card shows «Start oppsett hos ZTL ↗» or «Åpne
   signering hos ZTL ↗» directly so you can finish it.)*
4. **Optional Step 2 (direct payments from Myntos):** Once read-only bank feeds
   are active, click **«Start oppsett hos ZTL ↗»** in the «Vil du også betale
   fra Myntos?» strip to complete one-time KYC and BankID signing at our
   payment partner ZTL. Existing bank consents and connected accounts are kept
   automatically. Return to Myntos and press «Oppdater status» until direct
   payments are enabled. If you also need foreign-currency international
   payments, expand «Avansert: samtykker, kontoer, gebyravtale og direkte
   betalinger» and press «Aktiver utenlandsbetalinger».

### 2. Create a BankID bank consent (90 or 180 days)

1. Once read-only or full bank integration is active, press «Koble til bank»
   (or «Nytt banksamtykke» under «Avansert») to open «Koble til bank med
   BankID»:
   - «Bankland»: choose «Norge (NO)» (or another supported country).
   - «Bank»: choose the company's bank. If the bank has multiple portals (such
     as Danske Bank), choose «Bankgren».
   - «Bruker-ID i banken» (label adapts to the chosen bank, with a clickable
     «Hvor finner jeg denne?» guide beside it): for **DNB Bedrift** (`DNBANOKK`),
     enter your 7-character corporate user ID (2 letters + 5 digits, e.g.
     `TB12345` or `TX12345`, shown under your name in DNB Nettbank Bedrift, not
     your national ID number); for **Danske Bank District**, enter your
     6-character District user ID; for most other Norwegian banks (SpareBank 1,
     Eika, Handelsbanken, BN Bank, Nordea Business, local savings banks), enter
     your 11-digit national ID number (*fødselsnummer*) without spaces.
   - «Kontotype»: choose «Bedriftskonto (BUSINESS)» or «Privatkonto for ENK
     (PRIVATE)».
   - «Knytt til registrert bankkonto (valgfritt)»: leave as «Alle registrerte
     kontoer» or pick one account.
   - «Gyldighetstid»: «180 dager (anbefalt PSD2 RTS)» or «90 dager».
2. Press «Start bankkobling». Complete BankID in the opened bank window or scan
   the QR code shown on screen. As soon as you return to Myntos with an active
   consent and a linked company bank account, Myntos automatically fetches your
   initial balances and booked transactions right away and marks any NOK
   invoices paid with matching KID and exact amount as «Betalt».
3. If your consent is still pending or you used a QR code, expand «Avansert:
   samtykker, kontoer, gebyravtale og direkte betalinger» and under
   «Banksamtykker (BankID)» press «Oppdater status» (or «Fullfør BankID i
   banken» if signing was interrupted).
4. Leave «Automatisk synk» enabled on the consent if you want Myntos to fetch
   new booked transactions automatically in the background (twice daily at
   `00:15` and `12:15` Oslo time, staying within PSD2 RTS Art. 36(5) limits).
   Opening «Bankavstemming» (`/bank/`) also automatically fetches fresh
   statements from the bank whenever a connected account has not been synced in
   the last 15 minutes.
   Toggle it off to pause background sync while keeping manual sync available.

### 3. Register accounts and sync transactions

1. In «Bankintegrasjon», expand «Avansert: samtykker, kontoer, gebyravtale og
   direkte betalinger» and scroll to «Tilkoblede bankkontoer og
   transaksjonssynk». Press «Hent kontoer fra bank» if your accounts have not
   appeared yet.
2. For any discovered account that is not yet registered in Myntos, press
   «Registrer i selskapet» to create the `CompanyBankAccount`, link it, and run
   its first sync in one click (requires «Administrator» or «Eier»).
3. To pull fresh transactions manually at any time, press «Synkroniser alle
   kontoer» (under «Bankintegrasjon» or «Bankavstemming»), press «Synkroniser»
   in the «Bank i sanntid» card on «Oversikt» (`/`), or press «Synkroniser
   bank» on the «Fakturaer» tab of «Faktura» (`/faktura/`). You can also use
   «Oppdater saldo» and «Synkroniser til bankavstemming» on an individual
   account, with optional date bounds in «Synkroniser fra dato (valgfritt)» and
   «Synkroniser til dato (valgfritt)».

### 4. View live balances across Myntos

- **Faktura (`/faktura/`):** on the «Fakturaer» tab, press «Synkroniser bank»
  beside «Utstedte fakturaer og utkast» to fetch new bank movements and
  immediately mark matching KID and exact-amount invoices as «Betalt».
- **Oversikt (`/`):** «Bank i sanntid» sits beside «Trenger handling» and
  shows live account balances (with «Disponibelt» shown separately whenever it
  differs from the booked balance), comparison against booked bank accounts,
  estimated cash after owed VAT, and a «Synkroniser» button. Pending BankID
  approvals, expiring consents, completed payments ready to book, and
  unmatched bank lines are surfaced in the adjacent «Trenger handling» queue.
- **Likviditetsprognose (`/likviditet/`):** «Sanntidssaldo i banken (PSD2)»
  shows booked vs. available balance, ledger difference, and pending PSD2
  payments. Tick «Start fra sanntidssaldo i banken (PSD2)» to base the cash
  flow forecast on live bank balance instead of general-ledger balance.
- **Avstemming (`/avstemming/`):** the bank area displays «Bankkobling (PSD2)»
  sync status and live balance comparison beside ledger account `1920`.
- **Klienter (`/klienter/`):** accountants see each client's PSD2 consent
  health and last sync date directly in the portfolio overview.
- **Selskapet (`/organisasjon/`):** each linked bank account shows a
  «Bankkobling (PSD2)» badge (with expiry warnings), live «Bokført» and
  «Disponibelt» amounts, and an «Administrer bankintegrasjon» shortcut to
  `/organisasjon/#bankintegrasjon`.

### 5. Revoke consent or cancel bank integration

- To stop access to one bank while keeping the company agreement, expand
  «Avansert: samtykker, kontoer, gebyravtale og direkte betalinger» under
  «Bankintegrasjon» (`/organisasjon/#bankintegrasjon`) and press «Tilbakekall»
  on that consent under «Banksamtykker (BankID)».
- To stop bank integration completely (ending recurring aggregator costs and
  revoking all local consents), expand «Avansert: samtykker, kontoer,
  gebyravtale og direkte betalinger», scroll to «Selskapsgodkjenning og
  avslutning», press «Avslutt bankintegrasjon», and confirm with «Bekreft
  avslutning». Closing a company on `/slett-selskap/` also cancels the
  subscription automatically on a best-effort basis.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Grayed-out «Koble til bank» / «Start oppsett hos ZTL ↗» buttons with «Krever betalt plan» or `403` plan required | Production live PSD2 requires an active paid plan | Upgrade under «KI-planer» (`/planer/`), or continue using free `camt.053` and `pain.001` files |
| «Selskapsformen … støttes ikke for automatisk bankintegrasjon i Norge.» | The bank integration does not support this organisation form in Norway | Use manual `camt.053` import on «Bankavstemming» and `pain.001` export on «Betalinger» |
| «Ingen tilkoblede kontoer funnet ennå.» | The BankID consent is still pending or expired | Press «Fullfør BankID i banken» or «Oppdater status» on the consent, then «Hent kontoer fra bank» |
| «BankID-steget ble avbrutt eller avvist.» | The BankID session was cancelled before finishing | Retry from «Banksamtykker (BankID)» or press «Koble til bank» / «Åpne signering hos ZTL ↗» again; Myntos requests a fresh signing link |
| «Synkroniser til bankavstemming» asks to register the account | The discovered account is not linked to a company bank account yet | Press «Registrer i selskapet» on that account card first |

## Good to know

- PSD2 sync and manual `camt.053` uploads share the exact same deduplication
  keys, so mixing both never creates duplicate bank lines.
- During PSD2 sync, an unmatched NOK bank line that uniquely matches an open
  NOK customer or supplier invoice on both KID and exact remaining amount is
  automatically settled as «Betalt» (provided there is no competing unmatched
  bank voucher, no prior reversed payment on that invoice, and the period is
  open). Partial payments, overpayments, and payments without KID remain
  unmatched under «Bankavstemming» for manual review.
- Bank consents expire after 90 or 180 days by PSD2 regulation. Myntos alerts
  you ahead of expiry on `/`, `/organisasjon/#bankintegrasjon`, `/organisasjon/`,
  and `/klienter/` (and via the `bank.samtykke_utloper` webhook).
- AI agents with an API key can read status and sync booked transactions (with
  approval if configured), but **cannot** run ZTL onboarding, revoke consents,
  register accounts, or cancel the ZTL subscription.

## Related

- [Pay bills, payroll, VAT and taxes via PSD2](https://myntos.no/llms/help/bank/pay-bills-payroll-and-vat-via-psd2.md)
- [Import a bank statement](https://myntos.no/llms/help/bank/import-a-bank-statement.md)
- [Add a bank account](https://myntos.no/llms/help/company-and-access/add-a-bank-account.md)
- [See your cash flow forecast](https://myntos.no/llms/help/reports/cash-flow-forecast.md)
- An agent with a key can inspect status and trigger AIS sync through the API:
  [myntos-betalinger](https://myntos.no/llms/skills/myntos-betalinger.md)
