---
title: Notify Skatteetaten about EEA storage (§ 7-5)
description: How a person downloads a pre-filled notification letter to Skatteetaten under bokføringsforskriften § 7-5 about storing electronic accounting material in the EEA on the SAF-T page in Myntos. Use when someone asks about § 7-5, storing accounting records abroad or in the EEA, or sending written notification to skattekontoret.
pages: /saft/
skill: myntos-saft
---

# Notify Skatteetaten about EEA storage (§ 7-5)

Since 27 January 2025, bokføringsforskriften § 7-5 lets Norwegian companies
keep electronic accounting material in another EEA country without applying for
dispensation, as long as the company notifies skattekontoret in writing and
keeps the records readable and printable from a terminal in Norway. Because
that duty rests on each company, Myntos prepares a pre-filled bokmål letter
for the active company with placeholders only for date and signature.

## They might ask

- «Må jeg melde fra til Skatteetaten om at regnskapet lagres i EØS?»
- «Hvordan lager jeg melding etter bokføringsforskriften § 7-5 i Myntos?»
- «Hvor finner jeg § 7-5-brevet i Myntos?»
- "How do I notify Skatteetaten about storing accounting records in the EEA?"

## Before they start

- Any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier»).
- Check that the company's name, organisation number, and address are up to
  date on `/organisasjon/` so the letter prints them correctly.

## Steps

1. Open «Mer» in the top menu → «SAF-T» (`https://myntos.no/saft/`).
2. Scroll to the «Melding til Skatteetaten (§ 7-5)» card.
3. Press «Last ned brev (PDF)» for a printable A4 letter, or «Last ned som tekst (.txt)»
   if they want plain text to paste into a message to Skatteetaten.
4. Fill in place, date, and signature, and send the notification to
   Skatteetaten (for example via «Skriv til oss» on skatteetaten.no or Altinn).

## Good to know

- Myntos does not send the letter to Skatteetaten for the company; the company
  signs and submits it itself.
- The letter states where Myntos stores electronic accounting material inside
  the EEA (PostgreSQL in EU/EEA, Cloudflare R2 with `jurisdiction=eu`, and API
  hosted in Norway) and explains how authorities get readable and printable
  access in Norway through SAF-T and the complete ZIP export.

## Related

- [Download a complete export (ZIP)](https://myntos.no/llms/help/saf-t/download-complete-export.md)
- [Export a SAF-T file](https://myntos.no/llms/help/saf-t/export-a-saf-t-file.md)
- An agent with a key can download the letter through the API:
  [myntos-saft](https://myntos.no/llms/skills/myntos-saft.md)
