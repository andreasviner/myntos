---
title: See income and costs, and ask what you spent
description: How a person uses the «Analyse» page in Myntos to ask the accounts in their own words («Hvor mye papir kjøpte vi fra Staples i fjor?»), choose a period, filter by supplier, customer, project, category, account or topic, see every line behind a figure, and compare with the year before. Use when someone asks how the business is going, how much they bought or sold of something, what a project or supplier has cost, what the money went to, why a figure may be too low, or why the figures differ from «Inn i år» on the overview.
pages: /analyse/
skill: myntos-analyse
---

# See income and costs, and ask what you spent

«Analyse» answers questions about what the company earned and spent. A person
types a question, or just looks at the period, and gets one sentence with the
answer, the figures for «Inntekter», «Kostnader» and «Resultat før skatt», a
chart, and the lines behind them. Every amount is read off the books and added
up by Myntos. No AI does the sums, and nothing is a sample.

The one thing not to get wrong: **these are accounting figures, not money in
the bank.** They leave out VAT that is deducted, and count an invoice on its
own date, not the day it was paid. So they will not match «Inn i år» on the
overview.

With the company's KI on, Myntos's KI also reads the documents on the vouchers
once and keeps every item line. That is why a question about «papir» can find
the paper on an invoice that also has chairs on it.

## They might ask

- «Hvor mye papir kjøpte vi fra Staples i fjor?»
- «Hva har vi brukt på Hytta-prosjektet?»
- «Hvordan går det i år? Tjener vi mer enn i fjor?»
- «Hva går pengene til?»
- «Hvordan ser jeg bilagene bak et tall på Analyse?»
- «Kan jeg lagre et søk, for eksempel alt som gjelder drivstoff?»
- «Hvorfor er inntektene på Analyse lavere enn «Inn i år» på forsiden?»
- "Where do I see income and costs per month in Myntos?"

## Before they start

Anyone with access to the company can use the page, whatever their role. It
shows the company chosen in the company menu at the top
([Switch company](https://myntos.no/llms/help/overview/switch-company.md)).
Saving a topic takes a role that may write in the books.

## Steps

### Ask

1. Press «Analyse» in the top menu (`https://myntos.no/analyse/`).
2. Type under «Lag grafer og spør KI om regnskapet» and press «Spør». With KI switched on and
   write access, the reply and any requested charts (such as «Vis meg en graf
   over lønn i år» or a comparison of income and costs) appear directly above
   the box, and you can continue the conversation to create more charts,
   answers, or drafts to approve. «Full KI-chat →» continues on «KI», and
   «Ny samtale» starts a fresh thread.
3. With KI off or read-only access, the same box searches the figures under
   «Nøkkeltall» directly without using a model.

### Choose the period under «Nøkkeltall»

Under «Nøkkeltall» (below «Dyp analyse og KI-revisor»), press «Hittil i år», «I fjor»,
«Siste 12 måneder», «All tid» or «Egne datoer». «Egne datoer» opens «Fra» and
«Til», and whole earlier years to press. Then press «Vis». Myntos remembers the
period for each company in that browser.

The overview shows three headline figures («Inntekter», «Kostnader» and
«Resultat før skatt» with operating margin), four standard charts (income per
month, costs per month, profit per month, and «Fordeling» for costs or income),
plus the interactive breakdown and lines below.

### Narrow it down

- «Legg til filter» opens a search for a customer or supplier, project,
  category, account, department, topic, a word, or only income or only costs.
- Each chip has a cross that takes it away, and «Ta bort alle» clears them.
- A row under «Hva gikk pengene til?» can be pressed to see only that. The
  switch «Kostnader» and «Inntekter» changes side, and the choices above the
  list split it another way, for example by supplier, category, account or
  project. «Vis tallene» shows the chart as a table.
- The address of the page holds the question and the filters, so it can be
  kept as a bookmark or sent to a colleague with access to the company.

### See the lines behind the numbers

Open «De … linjene bak tallene». Each line has its date, what it is, the
customer or supplier, the voucher and the amount, and says why it counts, for
example «Linje KI leste på dokumentet». The voucher number opens the voucher.
«Usikker lesing» marks a line KI is not sure of.

### Save a topic

1. Ask for a word, for example «drivstoff», and press «Lagre som tema».
2. Give it a «Navn», the «Ord å lete etter», and words that rule a line out
   under «Ikke ta med linjer med». Press «Lagre tema».
3. The topic is now under «Temaene deres». «Endre temaene» changes or deletes
   it. A topic is words, so new vouchers are in it by themselves.

### «Verdt en titt»

The list holds things in the period that a person should decide, such as a
missing receipt, a possible duplicate, or a document KI is not sure it read
right. Nothing changes until someone says so. Press «Dette er riktig» when the
books are right
([Dismiss a finding](https://myntos.no/llms/help/analysis/dismiss-a-finding.md)),
or settle a document with «Stemmer», «Rett opp» or «Les på nytt med sterkere
KI» ([Correct what KI read from a document](https://myntos.no/llms/help/analysis/correct-what-ki-read-from-a-document.md)).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Vi kjente ikke igjen noe å lete etter i spørsmålet, så her er alt i perioden.» | No word, supplier or project in the question was recognised | Ask with one plain word, or use «Legg til filter» |
| «Vi fant ikke …» | Nothing in the period matches everything asked for | Press «Let uten …», «Let i de siste 12 månedene» or «Se alt i perioden» |
| «KI leser … bilag nå, så tallet kan bli høyere.» | Documents are still being read | Wait. The page updates by itself |
| «… bilag er ikke lest ennå, så tallet kan bli høyere.» | Those documents are not read yet | Open the page again later. Someone who may write in the books has to open it for the reading to start |
| «… er ikke lest, siden KI er av. Tallet kan derfor være for lavt.» | With KI off, documents are not read, so items on them are not found | An owner or administrator can press «Slå på KI» ([Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)) |
| «… nevner … i teksten eller på dokumentet, men er ført på en annen eller uten navn. De er ikke regnet med.» | The voucher is booked on another customer or supplier, or on none | Look at those vouchers, or ask with the name as a word |
| «Noe i lenken finnes ikke i dette regnskapet, så det er tatt bort.» | The link was made in another company, or what it names is gone | Check which company is chosen at the top |
| «Ingen inntekter eller kostnader er ført ennå» | Nothing is booked yet | Press «Før det første bilaget» |
| «Ingen bilag i perioden» | The books have nothing in those dates | Choose another period |
| «Regnskapet i Myntos dekker ikke hele samme periode året før, så tallene sammenlignes ikke.» | The company was not in Myntos for all of the year before | Nothing is wrong. Bring the earlier year over from the previous program to compare |
| «Analyse krever KI-tillegget» | A self-hosted Myntos without the KI add-on | The accounts are on «Regnskapet år for år» |

## Good to know

- The search, the figures and the fixed checks work with KI off. What is lost
  is the items on documents and the split by category.
- «Resultat før skatt» leaves out the tax cost. For a whole year it is that
  year's result before tax on «Regnskapet år for år», exactly.
- A category says what was bought, as KI reads it from the supplier, the text
  and the document. It can differ from the account the voucher is booked on, and
  it cannot be changed by hand. A category that comes to less than half a krone
  is left out of the list, but counted in the total.
- What was bought and booked as equipment or stock is not a cost, and is not
  in the figures. Hours on a project are shown beside the figures, never in
  them.
- A figure that looks wrong is corrected in the voucher behind it, not here.
- The page has no button for exporting. A finished report or the page can be
  printed from the browser. The accounts themselves are exported elsewhere
  ([Export the trial balance and general ledger](https://myntos.no/llms/help/reports/export-trial-balance-and-general-ledger.md)).
- KI chat uses the same search and gives a link that opens the answer here
  ([Ask Myntos KI anything about your books](https://myntos.no/llms/help/ai/ask-ki-about-your-books.md)).

## Related

- [Correct what KI read from a document](https://myntos.no/llms/help/analysis/correct-what-ki-read-from-a-document.md)
- [Run a deep analysis of a period](https://myntos.no/llms/help/analysis/run-a-deep-ki-analysis.md)
- [Run the KI-revisor review of a period](https://myntos.no/llms/help/analysis/run-the-ki-revisor.md)
- [See the accounts for every year](https://myntos.no/llms/help/reports/see-the-accounts-for-every-year.md)
- [Read the overview](https://myntos.no/llms/help/overview/read-the-overview.md)
- An agent with a key can ask the same questions through the API:
  [myntos-analyse](https://myntos.no/llms/skills/myntos-analyse.md)
