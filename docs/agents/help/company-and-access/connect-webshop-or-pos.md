---
title: Connect a webshop, payment provider, POS system, or bank
description: How an owner or administrator connects Stripe, Shopify, WooCommerce, Vipps MobilePay, Klarna, Zettle (PayPal), SumUp, Folio (bank API v2), or a custom POS/webshop via signed JSON webhook under Innstillinger for selskapet → Tilkoblinger (/organisasjon/#tilkoblinger) in Myntos, configures default VAT and clearing accounts, and optionally enables auto-posting. Use when someone asks how to connect a webshop, payment gateway, POS system, or Folio bank sync to Myntos.
pages: /organisasjon/
skill: myntos-koblinger
---

# Connect a webshop, payment provider, POS system, or bank

Under «Innstillinger for selskapet» -> «Tilkoblinger» (`https://myntos.no/organisasjon/#tilkoblinger`), an «Administrator» or «Eier» can connect external webshops, payment gateways, POS systems, and direct **Folio** bank API v2 sync at **0 kr** on all plans.

- **Webshops, payment providers, POS, and webhooks** (**Stripe**, **Shopify**, **WooCommerce**, **Vipps MobilePay**, **Klarna**, **Zettle (PayPal)**, **SumUp**, and **Eget kassasystem / nettbutikk (Webhook)** for PCKasse, Front Systems, Favrit, Zapier, and other custom systems): translated into one balanced Norwegian voucher format with multi-VAT splitting and VAT-free transaction fees (`7770`, tax code `0`), staged under «Oppgjør og Z-rapport» -> «Synkroniserte oppgjør» (`/oppgjor/?fane=synkronisert`).
- **Bank (Folio API v2):** **Folio** connects with an API key created at `https://app.folio.no/til/api-tilgang` at **0 kr** (no PSD2 agreement required) and syncs booked bank transactions, KID references, and balances **directly into «Bankavstemming» (`/bank/`)** rather than into `/oppgjor/`.

## They might ask

- «Hvordan kobler jeg Shopify, WooCommerce eller Stripe til Myntos?»
- «Kan jeg koble Vipps MobilePay, Klarna, Zettle eller SumUp direkte til regnskapet?»
- «Kan jeg koble Folio direkte til Myntos med API-nøkkel?»
- «Hvordan setter jeg opp webhook fra mitt eget kassasystem til Myntos?»
- «Hvor finner jeg tredjepartstilkoblinger i Myntos?»
- "How do I connect my webshop, payment provider, POS, or Folio bank account to Myntos?"

## Before they start

- They need the role «Administrator» or «Eier» in the company ([Roles and what each may do](https://myntos.no/llms/help/company-and-access/roles-and-permissions.md)). Members and viewers see «Bare eiere og administratorer kan koble til eller endre tredjepartstilkoblinger for selskapet.».
- Have the provider's read-only API key / credentials ready (or use «Koble til med OAuth →» when shown for providers with OAuth enabled).
- Decide whether net payouts should be posted to `1580 Oppgjørskonto (anbefalt ved bankavstemming)` (recommended when reconciling bank statements so bank payouts match against `1580` without double-counting) or directly to `1920 Bankinnskudd direkte`.

## Steps

1. Click the company name at the top right and open «Innstillinger for selskapet» (`https://myntos.no/organisasjon/`), then open the «Tilkoblinger» tab (`https://myntos.no/organisasjon/#tilkoblinger`).
2. Scroll past «Grunnleggende tilkoblinger» (Altinn, E-faktura, Bankintegrasjon (PSD2), Tilkoblet e-post for KI) to «Nettbutikk, betaling og kassasystem» -> «Tilgjengelige tilkoblinger».
3. Filter by category («Alle», «Nettbutikk», «Betaling», «Kassasystem», «Bank», «Webhook») or type the provider name into «Filtrer leverandører …».
4. Press «Koble til» next to the provider you want (for example «Shopify», «WooCommerce», «Stripe», «Vipps MobilePay», «Klarna», «Zettle (PayPal)», «SumUp», «Folio» under «Bank», or «Eget kassasystem / nettbutikk (Webhook)»).
5. Expand «Slik finner du nøklene og setter opp tilkoblingen» if you need instructions for where to create read-only credentials in that provider (for **Folio**, create an API key at `https://app.folio.no/til/api-tilgang` and make sure your 11-digit Folio bank account number is registered under «Selskapet» -> «Kontonummer»).
6. Enter «Navn på tilkoblingen» and the required provider fields (or press «Koble til med OAuth →» if OAuth is available for that provider).
7. Under «Bokføringsinnstillinger», check:
   - «Standard mva-kode når leverandøren ikke sender mva-fordeling» (for providers that send per-order VAT rates, Myntos uses the actual rate automatically).
   - «Motkonto for oppgjør» (`1580 Oppgjørskonto (anbefalt ved bankavstemming)` or `1920 Bankinnskudd direkte`).
   - «Automatisk henting» (`Hver 6. time (anbefalt)`, `Hver time`, `Daglig`, or `Kun manuelt / webhook`).
   - Optionally tick «Bokfør automatisk når alt stemmer (kjent mva, NOK, balanse og åpen periode). Oppgjør med usikker mva eller avvik stopper alltid i Oppgjør for godkjenning.» if you want clean settlements posted without manual review.
8. Leave «Test tilkoblingen mot leverandøren ved lagring» ticked and press «Lagre tilkobling».
9. If the provider uses webhooks (including «Eget kassasystem / nettbutikk (Webhook)»), Myntos displays the «Webhook-URL» and one-time «Signeringshemmelighet». Copy both immediately using «Kopier URL» and «Kopier hemmelighet», then press «Ferdig».

## Managing an existing connection

Under «Aktive tilkoblinger», each connected service has quick buttons:

- «Synkroniser nå» (for pollable API connections): fetches recent settlements or daily sales immediately.
- «Innstillinger»: opens the dialog to edit booking defaults, rotate the webhook secret («Roter hemmelighet»), run «Test tilkobling», «Pause» / «Aktiver» syncing, or «Fjern» the connection. Removing a connection deletes stored encrypted credentials immediately and leaves all already posted vouchers untouched.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Bare eiere og administratorer kan koble til eller endre tredjepartstilkoblinger for selskapet.» | Their role is «Medlem», «Leser», or «Revisor» | Ask an «Administrator» or «Eier» to add or change connections |
| Connection test fails on save | API key lacks required read permissions, store URL is wrong, or URL points to a private/local address | Expand «Slik finner du nøklene og setter opp tilkoblingen», verify permissions and public HTTPS URL, and try again |
| Lost webhook signing secret | The secret is only shown once for security | Open «Innstillinger» on the connection and press «Roter hemmelighet» to generate a new secret |

## Good to know

- **Free on all plans (0 kr):** All webshop, payment, POS, webhook, and Folio API v2 connectors are included at 0 kr with no transaction surcharge. Folio syncs booked bank lines directly into «Bankavstemming» (`/bank/`), while webshop, payment, and POS settlements appear under «Oppgjør og Z-rapport» -> «Synkroniserte oppgjør» (`/oppgjor/?fane=synkronisert`).
- **Encrypted credentials & human-only setup:** Stored API keys, OAuth tokens, and webhook secrets are encrypted at rest with AES-256-GCM (fail-closed) and deleted immediately if you disconnect or close the company. AI agent keys can never create, edit, delete, or read connection secrets.
- **No shopper PII stored:** Myntos imports only aggregated accounting totals, VAT buckets, fees, and settlement references, never end-customer names, emails, addresses, phone numbers, or card numbers. Connected third-party providers operate under your own agreement with that provider.
- **Not a certified cash register & primary documentation:** These connectors import sales and settlements into the accounting ledger; Myntos is not a Skatteetaten-certified physical cash register under kassasystemlova, and the company remains responsible for retaining primary documentation (such as certified Z-reports and payout reports) for five years under bokføringsloven § 13.

## Related

- [Review and book synced webshop and POS settlements](https://myntos.no/llms/help/payments/book-synced-settlements.md)
- [Import a bank statement](https://myntos.no/llms/help/bank/import-a-bank-statement.md)
- [Connect your bank with Open Banking (PSD2)](https://myntos.no/llms/help/bank/connect-your-bank-with-psd2.md)
- [Import a payment-service settlement (Vipps, Stripe, Klarna, Zettle, SumUp, Shopify)](https://myntos.no/llms/help/payments/import-payment-settlement.md)
- An agent with a key can sync and review events through the API (never credentials): [myntos-koblinger](https://myntos.no/llms/skills/myntos-koblinger.md)
