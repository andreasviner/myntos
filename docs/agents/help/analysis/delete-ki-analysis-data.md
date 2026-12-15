---
title: Delete stored KI analysis data
description: How an owner or administrator deletes all stored KI analysis data for a company using «Slett KI-analysene» under «Lagrede KI-analyser» at the bottom of the «Analyse» page in Myntos, without touching the books. Use when someone asks how to erase saved KI summaries, tags, deep analysis reports, KI-revisor reports or dismissed findings, or how to remove stored KI data after switching KI off.
pages: /analyse/
skill: myntos-analyse
---

# Delete stored KI analysis data

When KI is switched on, Myntos stores short voucher summaries, tags, finished
«Dyp KI-analyse» and «KI-revisor» reports, dismissed findings and run history
for that company in Myntos's database in the EEA so vouchers do not have to be
read again. Switching KI off stops all new reading and hides the KI features,
but leaves what was already stored intact until an owner or administrator
deletes it.

At the bottom of **«Analyse»** (`https://myntos.no/analyse/`), the
**«Lagrede KI-analyser»** card lets an owner or administrator permanently delete
all stored KI analysis data for the company. **Nothing in the ledger or bilag
archive is changed or deleted.**

## They might ask

- «Hvordan sletter jeg KI-analysene til selskapet?»
- «Hva skjer med lagrede KI-data når jeg slår av KI?»
- «Kan jeg slette lagrede KI-revisor-rapporter og merker uten å slette regnskapet?»
- «Hvor finner jeg knappen «Slett KI-analysene»?»

## Before they start

- Role: **«Eier»** or **«Administrator»** (requires company management access).
  A person with «Medlem» or «Leser» does not see the «Lagrede KI-analyser» card.
- If they do not want Myntos to re-read vouchers the next time someone opens
  «Analyse», switch KI off first under «Innstillinger for selskapet» → «Tilpasning» → «KI i Myntos»
  (`https://myntos.no/organisasjon/#ki`):
  [Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md).

## Steps

1. Open **«Analyse»** in the top menu (`https://myntos.no/analyse/`).
2. Scroll to the bottom card **«Lagrede KI-analyser»**.
3. Press **«Slett KI-analysene»**. A confirmation box appears explaining that
   deletion cannot be undone and that the books are not changed.
4. Press **«Bekreft sletting»** to delete (or **«Avbryt»** to keep everything).
5. Myntos stops any active KI analysis runs for the company and deletes every
   stored voucher summary, tag, deep analysis report, KI-revisor report,
   dismissed finding and analysis run for this company.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| The «Lagrede KI-analyser» card is not on the page | Their role is «Medlem» or «Leser» | Ask an «Eier» or «Administrator» of the company to delete the KI analyses |
| «Det var ingen lagrede KI-analyser å slette.» | There were no stored KI analysis rows for this company | Nothing more to do |
| Bilag are read again after deleting | KI is still switched on for the company | Switch KI off under «Innstillinger for selskapet» → «Tilpasning» → «KI i Myntos» (`https://myntos.no/organisasjon/#ki`) before or after deleting |

## Good to know

- Deleting KI analyses only affects the selected company. Other companies in the
  same organisation are untouched.
- No posted vouchers, invoices, attachments or statutory filings are affected.
- An AI agent with an API key cannot delete KI analysis data; only an owner or
  administrator can do this in the web app.

## Related

- [Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)
- [See how the business is going, month by month](https://myntos.no/llms/help/analysis/see-income-and-costs.md)
- [Run a deep KI analysis of a period](https://myntos.no/llms/help/analysis/run-a-deep-ki-analysis.md)
- [Run the KI-revisor review of a period](https://myntos.no/llms/help/analysis/run-the-ki-revisor.md)
