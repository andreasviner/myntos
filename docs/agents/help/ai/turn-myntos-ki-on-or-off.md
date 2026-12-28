---
title: Turn Myntos's KI on or off
description: How an owner or administrator switches Myntos's built-in KI (KI chat, reading receipts, filling in invoices and «Analyse») off or on for one company under Innstillinger for selskapet (/organisasjon/#ki), and what changes when it is off. Use when someone wants no documents or books sent to any AI, or asks how to turn KI off in Myntos.
pages: /organisasjon/
---

# Turn Myntos's KI on or off

## They might ask

- «Hvordan slår jeg av KI i Myntos?»
- «Jeg vil ikke at kvitteringene skal leses av KI.»
- «Hvor finner jeg bryteren for å slå av KI?»
- «Hvordan får jeg kostnadene fordelt etter hva de gjelder på Analyse?»

## Steps

1. Signed in with the right company chosen at the top right, open company
   settings via the gear icon («Innstillinger») or the company menu →
   **Innstillinger for selskapet** → **Tilpasning** (`https://myntos.no/organisasjon/#ki`).
2. Scroll to **KI i Myntos**.
3. Untick **Bruk KI i Myntos for <selskapsnavn>** to turn KI off. The box is
   ticked while KI is on; unticking it turns all built-in KI off for this
   company.
4. Tick the box again to turn KI back on.

## What changes when it is off

- No documents, chat prompts, or accounting data are sent to Løynd, Google
  Cloud Vertex AI, or any custom KI backend, at any level.
- **KI** chat (`/ki/`) shows that KI is switched off and cannot send messages.
- PDFs uploaded as receipts are still read by Myntos's own local text reader,
  so forms still fill in where the PDF contains text.
- Photos cannot be read at all, but are still stored in the bilag archive as
  before.
- «KI-nivå» and «Legg ved bilde» disappear from the KI boxes.
- Myntos stops reading vouchers and documents for «Analyse», and any running
  analysis stops. «Dyp analyse» and «KI-revisor» cannot be started, and what
  KI has read before is not used. The search, the figures and the fixed checks
  under «Verdt en titt» still work. Nothing stored is deleted
  ([Delete stored KI analysis data](https://myntos.no/llms/help/analysis/delete-ki-analysis-data.md)).
- A running KI subscription does not renew after its current period while KI is
  switched off, and a new plan cannot be activated while KI is off
  ([Buy a KI plan](https://myntos.no/llms/help/ai/buy-a-ki-plan.md)).

## Good to know

- Only an «Eier» or «Administrator» can change this setting.
- It applies to one company only: the one shown at the top right.
- It does not affect external AI assistants connected with a key. Those are
  managed under «Innstillinger for selskapet» → «Tilgang» (you can jump straight
  there via «Inviter en KI →» inside «KI i Myntos», which opens
  `https://myntos.no/organisasjon/?focus=ki-invite#tilgang` with «Inviter en KI»
  highlighted in green):
  https://myntos.no/llms/help/ai/turn-off-keys-for-the-company.md.
- No key can change this switch; only a person can.
- Directly above the switch, a small banner also links to **Kronel.no** (our
  100 % free, manual sister accounting program built completely without AI),
  together with a shortcut to «Ta ut regnskapsdump» (`/saft/#regnskapsdump`)
  for anyone who prefers to move to an AI-free program instead.

## Related

- [What Myntos's own KI does](https://myntos.no/llms/help/ai/what-myntos-ki-does.md)
- [Ask Myntos KI anything about your books](https://myntos.no/llms/help/ai/ask-ki-about-your-books.md)
