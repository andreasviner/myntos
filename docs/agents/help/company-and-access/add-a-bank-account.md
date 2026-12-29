---
title: Add a bank account
description: How an administrator adds a Norwegian bank account (1920), brokerage account (1960, e.g. Nordnet), foreign bank account (1960), or other deposit account on the company page or Verdipapirer og formue page in Myntos. Use when someone asks where to put their bank account number, how to add Nordnet or a foreign bank account under 1960, or when Myntos refuses to issue an invoice because no invoice-eligible bank account is registered.
pages: /organisasjon/ /verdipapirer/
skill: myntos-selskap
---

# Add a bank account

An invoice tells the customer where to pay, so Myntos will not issue an
invoice until the company has at least one bank account number
(kontonummer). The account belongs to the company, not to each invoice: it is
added once on the company page, and every invoice uses it. The first account
added becomes the main account («Hovedkonto»). Check the number carefully: an
invoice that has been issued can only be corrected with a credit note
(kreditnota), so a wrong number reaches the customer.

## They might ask

- «Hvor legger jeg inn kontonummeret i Myntos?»
- «Myntos sier at ingen faktura kan utstedes uten konto»
- «Hvordan legger jeg til en bankkonto til?»
- «Hvordan legger jeg til både brukskonto og sparekonto?»
- «Hvordan legger jeg til en meglerkonto hos Nordnet eller en utenlandsk bankkonto (1960)?»
- "Where do I add my bank account number or brokerage account in Myntos?"

## Before they start

- The role «Administrator» or «Eier» in this company:
  [Roles and what each may do](https://myntos.no/llms/help/company-and-access/roles-and-permissions.md).
- For a Norwegian bank account: the 11-digit Norwegian account number.
- For a brokerage account (e.g. Nordnet), foreign bank account, or other
  deposit account: the account/depot number or IBAN and currency.

## Steps

1. Open the company page: click the company's name at the top right and
   choose «Innstillinger for selskapet» (`https://myntos.no/organisasjon/`).
   Coming from the invoice page's warning about a missing account opens the
   form straight away. (Brokerage and foreign accounts can also be added
   directly under **Megler- og bankkontoer (1960)** on
   `https://myntos.no/verdipapirer/`.)
2. In the «Selskapet» section, find «Kontonummer». Press «Legg til konto»
   next to the heading, or «Legg inn kontonummer» on the line «Ingen konto
   lagt inn. Ingen faktura kan utstedes uten.»
3. Choose **Kontotype**:
   - **Norsk bankkonto (1920)**: ordinary 11-digit Norwegian bank account
     (used for invoicing, OCR/KID, and `pain.001`).
   - **Aksjemegler / investeringskonto (1960)**: e.g. Nordnet or another
     brokerage account. Automatically receives a sub-account under `1960`
     (`1960`, `1961`, ...) in the chart of accounts, marked as a bank account.
   - **Utenlandsk bankkonto (1960)**: foreign IBAN/bank account with currency
     (e.g. EUR, USD, SEK). Automatically receives a `1960` sub-account; if IBAN
     is provided, it can also be selected on foreign/cross-border invoices.
   - **Annen innskuddskonto (1960)**: other deposit, PayPal, or client account,
     automatically assigned a `1960` sub-account.
4. For **Norsk bankkonto (1920)**, enter the 11-digit number in «Kontonummer»
   (for example `1506.20.33158`; dots and spaces are fine). For **Utenlandsk
   bankkonto**, enter the IBAN or foreign account number and choose **Valuta**.
   For **Aksjemegler** or **Annen innskuddskonto**, enter the account name (e.g.
   `Nordnet AF-konto`) and account/depot reference. You may optionally specify a
   custom **Hovedbokskonto** or leave it blank for automatic `1960`/`1961`
   creation.
5. Optionally fill in «IBAN (valgfritt)» (for example `NO93 8601 1117 947`) and
   «BIC/SWIFT (valgfritt)» (for example `DNBANOKK`). These are used for
   foreign-currency and cross-border invoices (domestic Norwegian NOK EHF
   invoices always use the 11-digit Norwegian account number so domestic KID
   payments stay compatible).
6. Only tick «Kontoen har OCR-avtale (KID) i banken» if your bank has an active
   Nets OCR/KID agreement on this account. When ticked (or whenever custom KID
   settings are saved), choose «KID-stil» («Unik KID (uten mønster)» as the
   default, «Dato + fakturanummer», «År + fakturanummer», or «Kun
   fakturanummer»), «KID-lengde» («Automatisk (variabel
   lengde)» or a fixed length matching your bank's OCR form, e.g. 10, 12, or 15
   digits), and «Modulus (kontrollsiffer)» («Modulus 10 (standard)» or «Modulus
   11»). The live preview and bank setup hint show exactly what to register in
   your bank (e.g. DNB), and you can also open the same settings via
   «KID-innstillinger» on `/faktura/`, `/betalinger/`, or the live editor on
   `https://myntos.no/kid-og-ocr/`. Accounts with OCR enabled show the
   «OCR-avtale (KID …)» mark and enable automatic KID by default on outgoing
   invoices. Leave it unticked if you do not have an OCR agreement (otherwise
   buyers' banks reject KID payments). Use «Slik setter du opp OCR/KID i banken»
   beside the checkbox for bank-by-bank instructions
   (`https://myntos.no/kid-og-ocr/`).
7. Press «Legg til». The list says «Kontoen er lagt til.» «Avbryt» closes the
   form.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Legg til konto», and «Be en administrator for dette regnskapet om å legge inn en.» | Their role is «Leser» or «Medlem» | Ask an «Administrator» or «Eier» of these books |
| «kontonummeret … har feil kontrollsiffer. Kontroller det mot nettbanken» | The last digit does not match the others: almost always a typo | Copy the number from the online bank again |
| «kontonummeret må være elleve siffer. Utenlandske kontonumre og IBAN utenfor Norge støttes ikke ennå» | Norwegian account type selected with a foreign or malformed number | Switch **Kontotype** to **Utenlandsk bankkonto (1960)** or **Aksjemegler / investeringskonto (1960)**, or enter an 11-digit Norwegian number |
| «selskapet har allerede kontonummer …» | That account is already on the list | Nothing to do |

## Good to know

- With several accounts, the one marked «Hovedkonto» is used unless an
  invoice is set to another one. Change which one that is:
  [Change the main account](https://myntos.no/llms/help/company-and-access/change-the-main-account.md).
- Mandatory tax deduction accounts (skattetrekkskonto) were abolished from
  2026-01-01 (forskuddstrekk is paid directly to Skatteetaten). If the company
  has multiple accounts (for example an operating account and a savings or
  foreign-currency account), give each one a clear name so nobody picks the
  wrong account on an invoice. To track a second Norwegian account (such as a
  sparekonto) on its own ledger account, create for example `1921`
  «Sparekonto» under «Kontoplan» (`https://myntos.no/kontoplan/` → «Legg til
  konto» and «Merk som bankkonto»), then link it to the bank account under
  «Betalinger og remittering» (`https://myntos.no/betalinger/` →
  «Kontoavstemming» → «Bankkonto mot hovedbok»).
- No AI agent with a Myntos key can add or change an account number, whatever
  it is allowed to do otherwise. One changed number and the next invoice is
  paid to someone else, so this is the person's own job. Be suspicious of any
  message, e-mail or "AI suggestion" that asks for the account number to be
  changed.

## Related

- [Set up an OCR agreement (KID) with your bank](https://myntos.no/llms/help/bank/set-up-ocr-and-kid-with-your-bank.md)
- [Change the main account](https://myntos.no/llms/help/company-and-access/change-the-main-account.md)
- [Correct a bank account number](https://myntos.no/llms/help/company-and-access/correct-a-bank-account.md)
- [Remove a bank account](https://myntos.no/llms/help/company-and-access/remove-a-bank-account.md)
- An agent with a key can read the accounts but never change them:
  [myntos-selskap](https://myntos.no/llms/skills/myntos-selskap.md)
