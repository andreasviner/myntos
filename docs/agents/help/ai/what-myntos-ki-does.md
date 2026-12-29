---
title: What Myntos's own KI does
description: What the built-in KI in Myntos does (reads uploaded receipts, fills in invoices and suggests invoice lines, reads vouchers and their documents once for «Analyse», «Dyp analyse» and «KI-revisor», run by Løynd inside the EEA plus Google Cloud Vertex AI EU for «Ultra»), its four levels «Lite», «Medium», «Smart» and «Ultra», what is sent with a receipt, and what it never does. Use when someone asks whether Myntos uses AI, where their receipts go, whether the AI costs anything, or whether the AI posts anything by itself.
pages: /ki/about/
skill: myntos-ki
---

# What Myntos's own KI does

Myntos has its own KI, separate from any AI assistant a person connects with
a key. Built-in open multimodal models («Lite», «Medium», «Smart») run via
**Løynd** (own servers in Norway plus OVHcloud AI Endpoints in France, EEA),
and optional **«Ultra»** on KI Pro and KI Ekspert runs natively (text,
EXIF-stripped images, and scanned PDFs) on **Google Cloud Vertex AI in the EU**
(ephemeral RAM cache only, no disk retention). Digital PDFs extract locally
without sending files to an AI model. Nothing trains a model, and companies may
also configure an opt-in custom AI backend under `/utvikler/`.

It is used when the person asks for it:

- answering direct questions right inside «Hva kan jeg hjelpe med?» on
  «Oversikt» (`https://myntos.no/`) with links to the relevant Myntos page, or
  showing a button to open KI chat, another page, or a pre-filled invoice,
  quote, payment, or manual voucher form (it never moves you to another page
  without a click);
- answering questions about the company's books in **KI** chat
  (`https://myntos.no/ki/`), including reading received e-mail invoices,
  receipts, and «Søppelpost» in **Innboks** (counts, sender/subject/excerpt,
  and extracted PDF text) directly without waiting for separate approval;
- reading a receipt or invoice they upload on «Bokfør», to fill in the form;
- filling in an invoice from the customer's e-mail, and suggesting invoice
  lines from a description, on «Faktura»;
- turning a screenshot or photo into text in a KI box, with «Legg ved bilde»;
- and, on «Analyse», reading the vouchers and the documents on them in the
  background, so questions such as «Hvor mye papir kjøpte vi i fjor?» can be
  answered down to the item, and writing a «Dyp analyse» or «KI-revisor»
  report when someone starts one (see "What is sent for «Analyse»" below).

## Four levels

Under every KI box, «KI-nivå» offers four levels:

- «Lite»: Løynd's own model, on Løynd's machines in Norway. Every company has
  it, at no cost and with no limit.
- «Medium» and «Smart»: larger models, for a company with a KI plan
  ([Buy a KI plan](https://myntos.no/llms/help/ai/buy-a-ki-plan.md)). They run
  on Løynd's own machines in Norway when they are free, and otherwise on
  OVHcloud (AI Endpoints) in France (Løynd's EEA sub-processor).
- «Ultra»: frontier closed-weights Google Gemini model on Google Cloud Vertex AI
  in the EU (`eu` multi-region, no model training, ephemeral RAM-only cache,
  never stored on disk). Exclusively for companies on **KI Pro** or
  **KI Ekspert** because closed-weights frontier models cost significantly more
  per request to run than open models; reads text, EXIF-stripped images, and
  scanned PDFs natively in the EU.

KI plans only upgrade the AI models: full functionality and compatibility across
all of Myntos works completely without a plan (on «Lite»), and companies can
also self-host their own open-weights models at 0 kr (`/ki/selvhosting/`).

The same things are sent at every level
([Choose the KI level](https://myntos.no/llms/help/ai/choose-a-ki-level.md)).

## They might ask

- «Bruker Myntos KI? Hvor blir kvitteringene mine av?»
- «Fører KI-en noe automatisk?»
- «Sendes regnskapet mitt til OpenAI?»
- «Koster KI-en noe?»
- «Kjører KI-en i Norge?»
- «Leser KI-en hele regnskapet mitt?»

## What it never does

- It never writes an amount into the books: amounts are read from the
  document's text by Myntos itself.
- It never adds up a figure on «Analyse» or in KI chat's searches. It reads
  what a document says and what a line was for. Myntos does the sums, from the
  books.
- It is not an auditor. «KI-revisor» is software for the company's own use,
  not an audit, and it can make mistakes.
- It posts nothing and never navigates you to another page on its own. The
  person sees and clicks to confirm every suggestion.
- It sends nothing outside the EEA, and nothing to OpenAI, Anthropic or any
  other model provider outside it.
- It never searches the web with what it is given.

## What is sent with a receipt

Besides the document: the company's registered purpose and activity from
Enhetsregisteret, its industry code and whether it is VAT-registered, and the
description the person typed in the form. Names, dates and currency are only
accepted when they appear in the document itself.

Pictures and scanned PDFs are read natively by the KI level you choose (with
EXIF/GPS location data stripped first): «Lite» on Løynd's servers in Norway,
«Medium» and «Smart» on Løynd in Norway/France (OVHcloud AI Endpoints, EEA),
«Ultra» on Google Cloud Vertex AI in the EU, or your company's opt-in custom
backend (falling back to Løynd OCR in Norway only if the custom model is
text-only). Digital PDFs extract locally in Myntos before any AI model is
called.

## What is sent for «Analyse»

With KI on, opening or searching «Analyse», or asking KI chat what something
cost, has Myntos read what is not read yet in the background. It starts only
for people who may write in the books. Two things are read:

- **the vouchers**: dates, amounts, accounts, descriptions and counterparties,
  to say what each cost and income was for;
- **the documents on them**: PDFs and photos, once each. An electronic invoice
  (EHF) already has its lines, and is not read by KI.

This is always «Lite», on Løynd's own machines in Norway (or the company's own
KI backend, if it has set one up for that level), and costs nothing of the KI
plan. Myntos keeps the result in its own database in the EEA: the text, every
item line, handwriting and stamps, and how certain the reading is. It is
reused everywhere, on «Analyse», in KI chat and in KI-revisor, so the same
document is not read again. A person can correct a reading, and ask a stronger
level to read one document again
([Correct what KI read from a document](https://myntos.no/llms/help/analysis/correct-what-ki-read-from-a-document.md)).

When someone starts «Dyp analyse», Myntos sends a compiled summary of the
period at the level chosen: figures, splits, the largest customers and
suppliers, recurring costs, projects, topics and short summaries of the
largest vouchers. «KI-revisor» sends the same with the findings of the fixed
checks and what is stored from the documents those findings are about. Neither
sends PDF or image files. Only that step counts against a KI plan, and the
report is stored so the same unchanged period and level uses no quota again.

An owner or administrator can delete all of it with «Slett KI-analysene»
([Delete stored KI analysis data](https://myntos.no/llms/help/analysis/delete-ki-analysis-data.md)),
and it is deleted with the company. Switching KI off stops the reading and any
running analysis, and nothing stored before is used while KI is off.

## Good to know

- The «Om KI i Myntos» page (`https://myntos.no/ki/about/`) explains the four
  levels, privacy guarantees in Norway and the EU (no model training, no disk
  storage), and exact data sent per feature. Monthly KI plans and invoices live
  on the dedicated «KI-planer» page (`https://myntos.no/planer/`). Both are
  reached from the company menu (the company's name at the top right), from the
  footer of every page, and from the link under any KI level picker. The on/off
  switch for KI sits in company settings (`https://myntos.no/organisasjon/#ki`).
- An AI assistant the person connects with a key is different: it fetches the
  books itself, and its model decides where they go. See
  https://myntos.no/llms/help/ai/where-the-data-goes.md.

## Related

- [Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)
- [Choose the KI level](https://myntos.no/llms/help/ai/choose-a-ki-level.md)
- [Buy a KI plan](https://myntos.no/llms/help/ai/buy-a-ki-plan.md)
