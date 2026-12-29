---
title: Let KI write the lines
description: How a person describes a sale in their own words on the Faktura page in Myntos and gets the invoice lines proposed by KI, at the KI level they choose, and why the box may be missing. Use when someone asks whether Myntos can fill in invoice lines for them, or where the KI box on the invoice is.
pages: /faktura/
skill: myntos-faktura
---

# Let KI write the lines

At the top of the «Ny faktura» form there is a **«Fyll ut med KI»** box (open
by default and collapsible) where the person writes what they sold in plain
words (or pastes a customer e-mail or note), and Myntos's own KI sets up the
invoice lines: description, quantity, unit, price and VAT rate (as well as
buyer, dates and reference if mentioned). It only fills in the form. Nothing is
saved or issued until the person has checked the lines and issued the invoice
themselves, as with lines they typed.

## They might ask

- «Kan Myntos fylle ut fakturalinjene for meg?»
- «Hvor er KI-feltet på fakturaen?»
- «Hvordan bruker jeg KI til å lage faktura?»
- "Can Myntos write the invoice lines from a description?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier».
- KI switched on for the company. It is on unless someone unticked «Bruk KI i
  Myntos for …» under «Innstillinger for selskapet» → «Tilpasning» → «KI i
  Myntos» (`https://myntos.no/organisasjon/#ki`).

## Steps

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`).
2. In **«Fyll ut med KI»** at the top of «Ny faktura» (open by default), write
   what was sold, how much and at what price, for example «10 timer rådgivning
   i mars til 1 500 kroner timen, og to kursmapper à 450». A screenshot or photo
   of a note about the sale can be pasted straight into the box (Ctrl+V /
   Cmd+V), or added with «Legg ved bilde» under the box: its text is added to
   the box to check first.
3. Optional: under the box, at «KI-nivå», choose «Medium», «Smart» or «Ultra»
   if the company has a KI plan covering that level and the sale is long or
   muddled. «Lite» is chosen otherwise
   ([Choose the KI level](https://myntos.no/llms/help/ai/choose-a-ki-level.md)).
4. Press **«Fyll ut fakturaen»** (or Ctrl+Enter / Cmd+Enter). The page says
   «Fyller ut fakturaen …». When KI finishes, the full invoice form and
   «Linjer» appear underneath.
5. The lines appear tinted and marked «KI» under the line number («Foreslått
   av KI» on a phone, and when hovered), and a message says how many were
   added. If the form already had lines, the new ones are added below them.
6. Check every line: «Hva er solgt?», «Antall», the unit, «Pris» and the VAT
   rate. Change or «Fjern» what is wrong. Then carry on:
   [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No box at all | KI is switched off for the company, Myntos has no model available, or their role is «Leser» | Write the lines by hand, or have KI switched on again under «Innstillinger for selskapet» → «Tilpasning» → «KI i Myntos» (`https://myntos.no/organisasjon/#ki`) |
| «Vi fikk ikke svar fra Løynd nå. Skriv linjene selv, eller prøv igjen.» | The model did not answer | Try again in a moment, or type the lines |
| «Vi fikk ikke laget fakturalinjer av beskrivelsen. …» | The description could not be turned into lines | Say what was sold, how much and the price, or type the lines |
| «Beskrivelsen nevner priser inkludert mva. …» | Lines are priced without VAT | Check every «Pris»: it must be the price before VAT |
| «Mva-satsen på minst en linje er satt til … fordi forslaget ikke var tydelig.» | The VAT rate was a guess | Choose the right rate on each line |
| «… svaret kommer fra «Lite». …» | «Medium», «Smart» or «Ultra» was chosen, but the company's plan does not cover it, has ended, or its weekly quota is spent, or the larger model did not answer. «Lite» wrote the lines | Check the lines as usual. See [Choose the KI level](https://myntos.no/llms/help/ai/choose-a-ki-level.md) |

## Good to know

- The description goes to Myntos's built-in KI inside the EEA (Løynd in
  Norway/France for «Lite», «Medium» and «Smart», or Google Cloud Vertex AI in
  the EU for «Ultra» on KI Pro/Ekspert), or to the company's opt-in custom
  backend under `/utvikler/`. What it sees is explained on the KI about page
  (`https://myntos.no/ki/about/`).
- A sentence that also names the buyer or the delivery date can go in the box
  at the top instead, which fills in those as well:
  [Let KI fill in the invoice from the customer's e-mail](https://myntos.no/llms/help/invoices/fill-in-an-invoice-with-ki.md).
- Prices on invoice lines are always without VAT. The VAT is added at the
  bottom.
- A company outside the VAT register only gets lines with «Ikke
  mva-registrert».
- The person issuing the invoice is responsible for what it says, whoever
  wrote the lines.

## Related

- [Let KI fill in the invoice from the customer's e-mail](https://myntos.no/llms/help/invoices/fill-in-an-invoice-with-ki.md)
- [Choose the VAT rate on a line](https://myntos.no/llms/help/invoices/choose-the-vat-rate-on-a-line.md)
- [Copy the lines from a previous invoice](https://myntos.no/llms/help/invoices/copy-lines-from-a-previous-invoice.md)
- An agent with a key can ask for the same proposal through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
