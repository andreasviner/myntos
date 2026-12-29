---
title: Ask Myntos KI anything about your books
description: How a person opens KI in the top menu («Jeg har lest hele regnskapet ditt. Spør meg om hva som helst.»), asks questions about income, costs, unpaid invoices, vouchers and deadlines, switches between saved conversations, picks a KI level («Lite», «Medium», «Smart» or «Ultra»), and deletes old chats. Use when someone asks how to chat with their books or use KI chat in Myntos.
pages: /ki/
skill: myntos-ki
---

# Ask Myntos KI anything about your books

The **KI** tab in the top menu (`https://myntos.no/ki/`) opens a chat window
titled «Jeg har lest hele regnskapet ditt. Spør meg om hva som helst.». Every
question is answered directly from the company's live books (income statement,
balance sheet, unpaid invoices, incoming unbooked EHF and Innboks e-mail
invoices, «Søppelpost» quarantine items, deadlines, and relevant posted
vouchers or attachments looked up on demand for the question), and the
chat can also show interactive charts (columns, lines, donuts, horizontal bars,
and tables) drawn directly from the books using the same chart backend as
«Analyse», as well as generate A4 PDF documents (custom summaries, tables,
checklists, or official accounting reports) that can either be previewed
directly inside the chat window or downloaded via «Last ned PDF».

## They might ask

- «Kan jeg chatte med regnskapet mitt i Myntos?»
- «Kan KI-chatten lese e-postfakturaer og kvitteringer i Innboks og Søppelpost?»
- «Kan KI-chatten lage grafer og diagrammer av regnskapet mitt?»
- «Kan KI-chatten lage og forhåndsvise en PDF jeg kan laste ned?»
- «Kan KI-chatten finne ut hvor mye vi har kjøpt av noe?»
- «Hvor er KI-chat i Myntos?»
- «Lagres samtalene mine i KI-chat?»
- «Hvilke data sendes når jeg spør KI-en?»
- "How do I ask AI questions about my accounting in Myntos?"

## Before they start

- Signed in with the right company chosen at the top right.
- The role «Medlem», «Regnskapsfører», «Administrator» or «Eier» to send questions («Leser» can
  read saved conversations).
- KI switched on for the company under «Innstillinger for selskapet» →
  «Tilpasning» → «KI i Myntos» (`https://myntos.no/organisasjon/#ki`).

## Steps

1. Ask directly in the «Hva kan jeg hjelpe med?» box at the top of «Oversikt»
   (`https://myntos.no/`): direct questions (such as upcoming deadlines,
   statutory rules, or unpaid invoices) stream right below the box with the
   animated mascot loader («Leser regnskapet …» only when reading your books,
   «Tenker …» otherwise, with a clickable dropdown to inspect the thought
   process), links to the relevant page, and a «Fortsett i KI-chat →» button
   that moves the existing question and answer straight into a saved KI chat
   thread without re-asking, while requests for graphs or deeper analysis show
   an «Åpne i KI-chat →» button so you choose whether to open KI chat (the
   front page never moves you away without a button click), or click **KI** in
   the top menu (`https://myntos.no/ki/`).
2. Click one of the suggested questions or type your own question in the box
   («Spør om kostnader, fakturaer, bilag, mva eller frister …»).
3. Under the box, choose the level at «KI-nivå»: «Lite» (always unlimited),
   «Medium», «Smart», or «Ultra» (requires a KI plan with weekly quota left).
4. Press **Send** (or Enter; Shift+Enter adds a new line). While working, the
   mascot indicator shows «Leser regnskapet …» only when actually reading your
   books and «Tenker …» while thinking; click the dropdown to view the live
   thought process as it streams, and the answer streams directly in the
   conversation.
5. Use **+ Ny samtale** in the left sidebar to start a fresh thread, click any
   saved thread to continue it, or press **×** beside a thread to delete it.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «KI er slått av for dette selskapet» | KI is switched off for this company | An owner or administrator clicks «Slå på KI i innstillinger» (`https://myntos.no/organisasjon/#ki`) and ticks «Bruk KI i Myntos for …» |
| «Medium», «Smart» or «Ultra» is greyed out | The company has no active KI plan covering that level («Ultra» requires KI Pro or KI Ekspert), or this week's quota is spent | Ask with «Lite» (unlimited), wait until Monday 00:00 when the weekly quota resets, or have the owner choose/upgrade a plan at `https://myntos.no/planer/` |
| «KI svarte ikke akkurat nå. Prøv igjen om litt.» | Løynd did not answer | Try sending the question again in a moment |

## Good to know

- Nothing in KI chat posts or sends anything on its own: when you ask KI to
  create a sales invoice, it prepares the draft directly in the chat with
  Enhetsregisteret buyer lookup (asking «Mente du …» when needed), live
  Peppol/EHF checks, «Forhåndsvis», multi-turn editing of the same draft in
  follow-up replies, «Rediger» to open `/faktura/`, and a confirmation dialog
  before «Utsted og send som EHF» / «Utsted fakturaen» (which transitions into
  a sent confirmation once confirmed). Other actions (quotes, vouchers,
  reversals, or date edits) show an interactive approval card and only execute
  after you click **Godkjenn og utfør** (or the matching confirm button).
- **«How much» questions** («Hvor mye papir kjøpte vi fra Staples i fjor?»)
  are answered with the same exact search as «Analyse». Myntos finds the lines
  and adds them up, and the KI passes the answer on. It says what may be
  missing, for example vouchers that are not read yet, and gives a link that
  opens the same answer on «Analyse» with every line
  ([See income and costs, and ask what you spent](https://myntos.no/llms/help/analysis/see-income-and-costs.md)).
- Receipts and invoices on vouchers that KI has read before are not read
  again. The chat uses the text and item lines that are stored, also what a
  person has corrected.
- Charts shown in KI chat use the same deterministic dataset backend and «Vis
  tallene» data table as «Analyse» (`https://myntos.no/analyse/`): the AI only
  chooses which dataset, view and period to show, while Myntos computes every
  figure straight from the ledger.
- The chat has no live figures from Skatteetaten, such as the tax account or
  claims. Those are on Myntos's own pages for tax and deadlines.
- Generated PDFs in KI chat support both inline preview («Forhåndsvis i
  chatten», where the browser supports inline PDF viewing) and direct download
  («Last ned PDF» and «Åpne i ny fane»). Official statutory reports
  (Resultatregnskap og balanse, Saldobalanse, Hovedbok, Reskontro, and
  MVA-spesifikasjon) are computed directly from the books.
- Saved threads belong strictly to one company, stay in Myntos's database in
  the EEA, and are deleted if you delete the thread or when the company is
  deleted.
- **Direct reading of Innboks e-post & Søppelpost:** When you are signed in on
  the website, Myntos's built-in KI can directly check counts and read received
  e-mail invoices, receipts, «Søppelpost» items, and their extracted PDF text
  without asking for separate approval first. (Connected external AI assistants
  using an API key can always see counts via `mottak/antall`, but must wait on
  «Godkjenning» before reading actual e-mail contents unless you press
  «Godkjenn og tillat fremover».)
- Built-in KI runs strictly inside Norway and the EU/EEA (Løynd in Norway and
  OVHcloud in France for «Lite», «Medium» and «Smart»; Google Cloud Vertex AI
  in the EU with ephemeral RAM-only caching and no disk retention for «Ultra»
  on KI Pro/Ekspert), with zero model training, unless an owner/admin
  explicitly configures a custom AI backend under `/utvikler/`. When you ask
  about a voucher attachment KI has not read yet, or an Innboks receipt, Myntos
  reads PDF text locally and processes any images exclusively on Løynd's
  servers in Norway.

- **Connect your own AI assistant:** The bottom-left sidebar also includes
  **Inviter en KI** (`https://myntos.no/organisasjon/?focus=ki-invite#tilgang`),
  which opens «Tilgang» with the «Inviter en KI» button highlighted in green so
  you can create an API key for ChatGPT, Claude, or a local model.

## Related

- [Invite an AI to work in the books](https://myntos.no/llms/help/ai/invite-an-ai.md)
- [What Myntos's own KI does](https://myntos.no/llms/help/ai/what-myntos-ki-does.md)
- [Choose the KI level, and add a picture to a KI box](https://myntos.no/llms/help/ai/choose-a-ki-level.md)
- [Buy a KI plan for a company](https://myntos.no/llms/help/ai/buy-a-ki-plan.md)
- [Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)
