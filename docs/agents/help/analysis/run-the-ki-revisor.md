---
title: Run the KI-revisor review of a period
description: How a person starts «KI-revisor» under «Gå dypere» on the «Analyse» page in Myntos, reads findings grouped by «Viktig», «Se på», «Trolig i orden» and «Avvist», clicks linked voucher numbers to open them on «Bilag», and knows what «KI-revisor» is and is not (not a statutory audit under revisorloven). Use when someone asks how to check their books for missing receipts, duplicate entries, VAT mistakes or accounting issues with AI in Myntos.
pages: /analyse/
skill: myntos-analyse
---

# Run the KI-revisor review of a period

Under the standard figures and charts on «Analyse» (`https://myntos.no/analyse/`),
the **«Gå dypere»** card offers **«KI-revisor»**: an AI review of the chosen
period that combines ten deterministic accounting checks with a review by
Myntos's built-in KI (Løynd in Norway/France, or Google Cloud Vertex AI in the
EU for «Ultra» on KI Pro/Ekspert; or an opt-in custom backend under
`/utvikler/`). It links every finding to the exact vouchers involved
and lets a person mark false positives as «Dette er riktig».

**Fixed disclaimer shown on the card and on every report:**
«Dette er en KI-gjennomgang av regnskapet, ikke revisjon etter revisorloven. Den kan ta feil, og den endrer ingenting i regnskapet.»

## They might ask

- «Hvordan kjører jeg KI-revisor?»
- «Kan Myntos sjekke regnskapet for feil eller manglende kvitteringer?»
- «Er KI-revisor en godkjent revisjon?»
- «Hvor ser jeg hvilke bilag et funn gjelder?»
- «Endrer KI-revisor noe i regnskapet mitt?»

## Before they start

- The company has KI switched on ([Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)).
- The company has at least one posted income or cost voucher in the chosen
  period.
- To start or cancel a run: a role that may write in the books («Eier»,
  «Administrator» or «Medlem»). A person with «Leser» cannot start a new
  review, but can open and read finished reports under «Tidligere analyser».
- For «Medium», «Smart», or «Ultra»: an active KI plan with weekly quota left
  («Ultra» requires KI Pro or KI Ekspert)
  ([Buy a KI plan](https://myntos.no/llms/help/ai/buy-a-ki-plan.md)).
  «Lite» works for every company with KI on, with no plan needed.

## Steps

1. Open «Analyse» in the top menu (`https://myntos.no/analyse/`) and pick the
   period at the top («I år», «Siste 12 måneder», «I fjor» or an older year
   under «Eldre år»).
2. Scroll to the **«Gå dypere»** card.
3. Under «KI-nivå», choose «Lite», «Medium» or «Smart».
4. Press **«KI-revisor»**.
   - If the books and dismissed findings have not changed since a KI-revisor
     review of the same period at that level (or a higher level), the stored
     report opens immediately without asking the model again and without using
     any quota.
   - Otherwise a progress bar appears, stepping through «Leser bilagene» (only
     for unread vouchers, always at «Lite» so it counts against no quota),
     «Regner ut tallene», «Spør KI-en (… )» and «Sjekker svaret».
   - The line underneath says **«Du kan lukke siden. Gjennomgangen blir
     liggende her.»** They can leave the page and return later; the finished
     report stays under «Tidligere analyser».
   - Press **«Avbryt»** to stop a run that is still going.
5. When the run finishes, the report opens in place under **«Tidligere
   analyser»** with the label **«KI-revisor»**:
   - The heading, stamp (such as «Laget 29. nov. med Smart») and period dates.
   - The fixed disclaimer explaining that this is an AI review, not a statutory
     audit under revisorloven, and changes nothing in the books.
   - A short summary followed by findings grouped by severity:
     - **«Viktig»** (open): items likely to affect legal compliance, VAT or the
       accounts.
     - **«Se på»** (open): items worth checking (for example a missing receipt,
       a cost above the capitalisation threshold, representation with deducted
       VAT, overdue receivables over 90 days or a negative bank balance).
     - **«Trolig i orden (…)»** (collapsed): minor observations or items the
       model judged likely fine.
     - **«Avvist (…)»** (collapsed): findings someone in the company has
       previously marked as «Dette er riktig».
   - Each finding shows an explanation, a suggested action («Forslag:»), and
     clickable voucher numbers under **«Bilag:»**. Clicking a voucher number
     opens **«Bilag»** (`/bilag/`) filtered directly to that voucher and year.
   - To dismiss a finding that is actually correct, press **«Dette er riktig»**
     ([Dismiss a finding from KI-revisor](https://myntos.no/llms/help/analysis/dismiss-a-finding.md)).
   - Press **«Lukk»** to close the report.

## What the deterministic checks look for

Before the model writes a word, Myntos runs ten fixed checks directly on the
books:

1. **Missing documentation**: cash or manual income/cost vouchers without an
   attached document and without an explanation (bokføringsloven § 10).
2. **Possible duplicate entries**: same supplier/customer (registered party or
   KI counterparty) and identical gross amount within seven days, neither
   reversed.
3. **Cost that may be a fixed asset**: net cost on asset-candidate accounts
   (6500-6599, 6600-6699, 6800-6899, 7000-7099, 7790-7799) at or above the
   tax capitalisation limit (30 000 kr ex. VAT from 2024; 15 000 kr earlier,
   skatteloven § 14-40) or flagged as a possible fixed asset, not linked in
   «Anlegg».
4. **Representation with VAT deduction or wrong account**: vouchers flagged as
   representation with deducted input VAT (merverdiavgiftsloven § 8-3 (1) e) or
   not posted to 7350-7369.
5. **Foreign service without reverse-charge VAT**: vouchers flagged as foreign
   services without VAT codes 86-89 (merverdiavgiftsloven §§ 3-30 and 11-3,
   including the 2 000 kr per quarter rule for non-VAT-registered companies).
6. **Category and account mismatch**: what KI read the voucher to be does not
   match the NS 4102 account range it was posted to.
7. **Possible private expense**: a cost line flagged as possibly private.
8. **Customer receivables overdue more than 90 days**: open customer invoices
   still unpaid more than 90 days past their due date as of the end of the
   period.
9. **Negative bank balance**: end-of-day balance below zero on asset bank
   accounts (1920, 1900 and other asset bank accounts; credit lines on
   liability accounts such as 2390 driftskreditt are excluded).
10. **Large cost increase**: a cost category or cost account up more than
    100 % and more than 10 000 kr compared with a fully covered prior period.

The model cannot lower a deterministic finding below its minimum severity, and
any extra observation the model adds on its own must cite at least one real
voucher from the period (capped at five).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «KI er slått av for dette selskapet.» inside «Gå dypere» | KI is switched off for this company | An administrator or owner can switch it on under «Innstillinger for selskapet» → «Tilpasning» → «KI i Myntos» (`https://myntos.no/organisasjon/#ki`) |
| No «Gå dypere» card, only «Tidligere analyser» | Their role is «Leser», which can read reports but not start new runs | Read the existing reports, or ask a colleague with write access to start one |
| «Laget før N nye bilag» on an open report | New income or cost vouchers in that period were booked after the review ran | Press **«Lag ny»** on the bar to run a fresh KI-revisor review for that period |
| «Løynd svarte ikke akkurat nå. Prøv igjen om litt.» | Løynd did not answer | Wait a moment and press «KI-revisor» again; vouchers already read are reused |
| «KI ble slått av underveis, så gjennomgangen ble stoppet.» | Someone switched KI off while the review was running | Switch KI back on if wanted, then start again |

## Good to know

- KI-revisor never posts, reverses or edits anything in the books. To fix a
  real mistake, click the voucher number to open it on «Bilag» and correct or
  reverse it where it belongs.
- Reading unread vouchers first always runs at «Lite» in Norway and counts
  against no KI plan. Only the review step itself counts against the weekly
  quota at «Medium», «Smart», or «Ultra».
- Findings dismissed with «Dette er riktig» are excluded from later KI-revisor
  prompts so the company does not see or pay for the same dismissed item again.

## Related

- [Dismiss a finding from KI-revisor](https://myntos.no/llms/help/analysis/dismiss-a-finding.md)
- [Run a deep KI analysis of a period](https://myntos.no/llms/help/analysis/run-a-deep-ki-analysis.md)
- [See how the business is going, month by month](https://myntos.no/llms/help/analysis/see-income-and-costs.md)
- [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md)
- An agent with a key can start, read and dismiss KI-revisor findings through
  the API: [myntos-analyse](https://myntos.no/llms/skills/myntos-analyse.md)
