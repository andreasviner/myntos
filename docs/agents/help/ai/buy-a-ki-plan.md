---
title: Buy a KI plan for a company
description: How the owner of a company activates, switches or cancels a monthly KI plan («KI Start», «KI Pluss», «KI Pro» or «KI Ekspert») on «KI-planer» (/planer/), which plans unlock closed-weights «Ultra», how weekly percentage quotas work and reset every Monday, and how monthly section 5-1 invoices are sent via EHF and PDF e-mail. Use when someone asks what the KI plans cost, how to get «Ultra», how weekly quotas work, how invoicing works, or how to cancel a KI plan.
pages: /planer/
skill: myntos-ki
---

# Buy a KI plan for a company

Myntos's own KI has four levels: «Lite», which every company has at no cost
and with no limit, «Medium» and «Smart» (available on every KI plan), and
«Ultra» (Google Gemini on Vertex AI in the EU, available exclusively on
**KI Pro** and **KI Ekspert**). Each plan is a monthly subscription with a
**weekly quota** shown as remaining percentage (0 to 100 %) that resets every
Monday at 00:00 Norwegian time, billed monthly by invoice with no lock-in
period.

| Plan | A month, excl. VAT | With 25 % VAT | A year (1 month free), excl. VAT | Yearly with 25 % VAT | Weekly quota | Includes «Ultra» |
| --- | --- | --- | --- | --- | --- | --- |
| *(No plan / Free)* | 0 kr | 0 kr | 0 kr | 0 kr | «Lite» unlimited | No |
| «KI Start» | 49 kr | 61,25 kr | 539 kr | 673,75 kr | Standard ukekvote | No |
| «KI Pluss» | 149 kr | 186,25 kr | 1 639 kr | 2 048,75 kr | 5× ukekvote | No |
| «KI Pro» | 399 kr | 498,75 kr | 4 389 kr | 5 486,25 kr | 15× ukekvote | Yes |
| «KI Ekspert» | 1 999 kr | 2 498,75 kr | 21 989 kr | 27 486,25 kr | 80× ukekvote | Yes |

Yearly billing charges 11 monthly prices for 12 calendar months (1 month free),
saving 11 incoming KID bank fees (2.50 kr per payment) and reflecting average
AI quota usage over a full year rather than 100 % every single week.

The accounting program itself stays free with full functionality and
compatibility whether or not the company has a plan, and so do «Lite» and
Peppol EHF sending and receiving (100 % free, with no paid EHF tier or EHF
limit). KI plans upgrade the AI models with a focus on privacy and secure AI in
Norway and the EU/EEA and unlock live Open Banking / PSD2 bank integration, and
no core accounting features are locked behind a plan. The weekly quota reflects
ongoing running costs Myntos incurs for the company, mainly paid AI usage and
direct PSD2 bank integration. «Ultra» is included only on **KI Pro** and
**KI Ekspert** because closed-weights frontier models cost significantly more
per request to run than open models. Companies that want stronger models
without a Myntos KI plan can also self-host their own OpenAI-compatible models
at 0 kr (`/ki/selvhosting/` and `/utvikler/#ki-backend`).

## They might ask

- «Hva koster Myntos?»
- «Priser på Myntos?»
- «Er Myntos gratis?»
- «Hva koster KI-planene?»
- «Hvordan får jeg «Smart»?»
- «Hvordan fungerer ukekvoten?»
- «Hvordan faktureres KI-planen?»
- «Hvordan avslutter jeg KI-abonnementet?»
- «Hvor finner jeg fakturaene for KI-planen?»
- "What does Myntos cost?"
- "How much are the AI plans in Myntos?"

## Before they start

- The role «Eier» in the company. Only an owner can activate, switch, or cancel
  a plan; other roles can read the status, weekly usage, and invoices.
- KI switched on for the company under «Innstillinger for selskapet» →
  «Tilpasning» → «KI i Myntos» (`https://myntos.no/organisasjon/#ki`)
  ([Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)).

## Steps

1. Signed in with the right company chosen at the top right, click the company's
   name and choose **KI-planer** (`https://myntos.no/planer/`).
   The link under any KI level picker («Se KI-planene» or «Bytt plan») also goes
   straight there.
2. Check the company's current plan and weekly quota meter (%) above the four
   tier cards. Tiers that include «Ultra» (**KI Pro** and **KI Ekspert**) carry
   the blue **Inkluderer Ultra** badge. When a plan is already active, the other
   plan cards show the signed price difference (e.g. `+100 kr / md`,
   `+350 kr / md`, or `−100 kr / md`) and what is invoiced immediately.
3. Press **Velg KI Start**, **Velg KI Pluss**, **Velg KI Pro** or **Velg KI Ekspert** (or
   **Oppgrader til …** / **Bytt til …** / **Fortsett abonnementet**
   when a plan is already running).
4. A compact confirmation dialog opens showing company, plan, amount due now,
   monthly price, seller (`Lindeman Technologies AS, org.nr. 938 193 045 MVA`),
   14-day payment terms, and cancellation rules. Optionally adjust
   «Faktura-e-post (PDF)» inside the dialog.
5. Tick the checkbox confirming authority for the company and acceptance of
   `/vilkar/#ki-planer` and `/personvern/#ki-planer`, then press the
   confirmation button (**Bekreft bestilling …** / **Bekreft oppgradering …** /
   **Bekreft bytte …**).
6. The plan and its weekly quota activate immediately. Myntos issues a
   Norwegian section 5-1 invoice (14-day due date) from Lindeman Technologies
   AS, sends it via **EHF over Peppol** when the company can receive EHF and
   sends a PDF copy by e-mail. Every invoice also appears under **Fakturaer for
   KI-plan** with a **Last ned PDF** link.
7. To stop renewal, press **Avslutt abonnement**. Paid levels remain active
   until the end of the current billing period, and no further monthly invoice
   is issued.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No plan buttons, and «Bare eieren av … kan velge eller endre en KI-plan.» | Their role is not «Eier» | Ask an owner of the company to choose or change the plan |
| «KI er slått av for …. Slå på KI under Innstillinger for selskapet før du velger en plan.» | KI is switched off for the company | Turn KI on under `https://myntos.no/organisasjon/#ki` first |
| «KI-planer tilbys ikke i denne installasjonen av Myntos.» | This installation has no KI billing or paid models configured | «Lite» still works with no limit |

## Good to know

- Weekly quotas reset every Monday at 00:00 `Europe/Oslo`. Unused weekly quota
  does not roll over to the next week.
- «Smart» uses a larger model than «Medium» and therefore uses a larger share of
  the weekly percentage per answer.
- When the weekly quota reaches 0 %, «Lite» answers automatically until Monday
  (or until the owner upgrades to a larger plan).
- Upgrading mid-month applies the higher weekly quota immediately and issues a
  difference invoice for the price difference of the running month (shown as
  `+… kr` on the plan card and in the confirmation dialog). Downgrading
  mid-month costs 0 kr now, updates the weekly quota immediately, and applies
  the lower price from the next billing date without refunding the started
  period.
- The weekly quota mainly covers paid KI usage («Medium», «Smart», and «Ultra» on
  KI Pro and KI Ekspert) and direct PSD2 bank integration.
  «Lite», reading a picture with «Legg ved bilde», and background voucher
  tagging on «Analyse» never count against the quota. EHF over Peppol is 100 %
  free with no paid limit.
- Outgoing bank payments via direct PSD2 bank integration (which requires an
  active paid KI plan, not the free tier) cost `2,50 kr` per domestic payment,
  `5,00 kr` per domestic payroll payment, and `0 kr` for international payments
  (excl. VAT), invoiced monthly once accrued fees reach `100 kr` excl. VAT.
  Aborted or declined payments cost `0 kr`, and manual file-based bank
  reconciliation (`camt.053`, CSV, OCR/`camt.054`, `pain.001`) is `0 kr`.
- Full pricing overview is on «Priser» (`https://myntos.no/priser/`), terms are
  on «Vilkår» (`https://myntos.no/vilkar/#ki-planer`), and privacy details on
  «Personvern» (`https://myntos.no/personvern/#ki-planer`).
- An AI assistant connected with a key can inspect the plan, weekly usage, and
  download KI invoices, but can never activate, switch, or cancel a plan.

## Related

- [Ask Myntos KI anything about your books](https://myntos.no/llms/help/ai/ask-ki-about-your-books.md)
- [Choose the KI level, and add a picture to a KI box](https://myntos.no/llms/help/ai/choose-a-ki-level.md)
- [What Myntos's own KI does](https://myntos.no/llms/help/ai/what-myntos-ki-does.md)
- An agent with a key reads plans, weekly usage, and KI invoices through
  [myntos-ki](https://myntos.no/llms/skills/myntos-ki.md)
