---
title: Delete stored KI analysis data
description: How an owner or administrator deletes everything Myntos's KI has stored about a company with «Slett KI-analysene» under «Lagrede KI-analyser» at the bottom of the «Analyse» page in Myntos, without touching the books. Use when someone asks how to erase what KI has read from documents, labels, «Dyp analyse» and «KI-revisor» reports or dismissed findings, or how to remove stored KI data after switching KI off.
pages: /analyse/
skill: myntos-analyse
---

# Delete stored KI analysis data

With KI on, Myntos stores what KI has read so nothing has to be read twice:
the text and item lines from documents, a short summary and labels for each
voucher, finished reports, and what people have marked as right. It is kept in
Myntos's database in the EEA. Switching KI off stops new reading but deletes
nothing.

«Slett KI-analysene» at the bottom of «Analyse» (`https://myntos.no/analyse/`)
deletes all of it for the company. **The books and the vouchers with their
documents are not touched.**

## They might ask

- «Hvordan sletter jeg KI-analysene til selskapet?»
- «Hva skjer med lagrede KI-data når jeg slår av KI?»
- «Hva lagrer KI om kvitteringene våre?»
- «Hvor finner jeg knappen «Slett KI-analysene»?»

## Before they start

- Role: «Eier» or «Administrator». Others do not see the card.
- If the vouchers should not be read again, switch KI off first
  ([Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)).
  The button works with KI off too.
- It cannot be undone. Corrections people have made to what KI read are
  deleted as well.

## Steps

1. Open «Analyse» and scroll to «Lagrede KI-analyser» at the bottom.
2. Press «Slett KI-analysene».
3. The page asks «Sikker? Det kan ikke angres, men regnskapet er uendret.»
   Press «Ja, slett alt», or «Avbryt» to keep everything.
4. «Alle lagrede KI-analyser er slettet. Regnskapet er uendret.» means it is
   done. An analysis that was running is stopped.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Lagrede KI-analyser» on the page | Their role is not «Eier» or «Administrator» (for example «Medlem», «Regnskapsfører», «Leser» or «Revisor») | Ask an owner or administrator |
| «Det var ingen lagrede KI-analyser å slette.» | Nothing was stored | Nothing more to do |
| Vouchers are read again afterwards | KI is still on for the company | Switch KI off under «Innstillinger for selskapet» → «Tilpasning» → «KI i Myntos» (`https://myntos.no/organisasjon/#ki`), then delete again |

## Good to know

- Topics under «Temaene deres» are kept. They are the company's own words, and
  are deleted one by one under «Endre temaene».
- Findings marked «Dette er riktig» can come back, since that is deleted too.
- KI chats are not part of this. They are deleted one by one on the «KI» page.
- Only the chosen company is affected.
- An AI agent with a key cannot do this. Only a person on the website can.

## Related

- [Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)
- [What Myntos's own KI does](https://myntos.no/llms/help/ai/what-myntos-ki-does.md)
- [See income and costs, and ask what you spent](https://myntos.no/llms/help/analysis/see-income-and-costs.md)
