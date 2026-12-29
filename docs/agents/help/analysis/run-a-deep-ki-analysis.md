---
title: Run a deep analysis of a period
description: How a person starts «Dyp analyse» under «Dyp analyse og KI-revisor» on the «Analyse» page in Myntos, chooses «Periode» (including «All tid») and «KI-nivå», follows or cancels the run, and opens or renews reports under «Ferdige rapporter». Use when someone asks for a written KI report on their income and costs, how it counts against the weekly KI quota, why an old report says «Laget før … nye bilag», or why the start button is missing.
pages: /analyse/
skill: myntos-analyse
---

# Run a deep analysis of a period

«Dyp analyse» on «Analyse» (`https://myntos.no/analyse/`) has Myntos's KI look
for patterns, recurring costs and changes in a period, and write a report with
what may be worth following up. Myntos works out every figure first. The KI
explains them, every number it writes is checked against the figures before
the report is shown, and the charts are drawn straight from the books.
Nothing is posted or changed.

For a single question or custom chart, the box «Lag grafer og spør KI om
regnskapet» at the top of the page answers directly above the input
([See income and costs, and ask what you spent](https://myntos.no/llms/help/analysis/see-income-and-costs.md)).

## They might ask

- «Hvordan kjører jeg en dyp analyse?»
- «Teller dyp analyse mot ukekvoten i KI-planen?»
- «Kan jeg lukke siden mens analysen kjører?»
- «Hvor lang tid tar det? Den står stille.»
- «Hvor finner jeg rapportene fra før?»
- «Det står «Laget før 3 nye bilag» på rapporten. Hva betyr det?»

## Before they start

- KI is on for the company ([Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)).
- To start or cancel: a role that may write in the books («Eier»,
  «Administrator», «Regnskapsfører» or «Medlem»). «Leser» and «Revisor» can
  read finished reports.
- «Lite» is free and needs no plan. «Medium», «Smart» and «Ultra» need a KI
  plan ([Buy a KI plan](https://myntos.no/llms/help/ai/buy-a-ki-plan.md)).

## Steps

1. Open «Analyse» and go to «Dyp analyse og KI-revisor» right under the KI box.
   Find the card «Dyp analyse».
2. Choose «Periode» (including «Hittil i år», «I fjor», «Siste 12 måneder», «All tid»,
   or earlier years). It starts at the period «Nøkkeltall» shows.
3. Choose «KI-nivå». It starts at «Lite». When a paid level is chosen, the line
   under it says what it uses of the KI plan.
4. Press «Start dyp analyse». The card shows how far it has come
   (see «While it works» below). «Du kan lukke siden. Rapporten blir
   liggende her.» «Avbryt» stops it. «KI-revisor» can run at the same time.
5. When it says «Ferdig. Rapporten ligger under.», press «Gå til rapporten».
   The report opens with a summary, followed by «Gå gjennom punkt for punkt»
   (with «Forrige» and «Neste punkt» to step through each section and its
   chart), and «Full oversikt» with all parts and «Verdt å se nærmere på» at
   the end. «Lukk» closes it.
6. Earlier reports are under «Ferdige rapporter». Press a row to open one.
   «Laget før … nye bilag» means that vouchers in that period were booked
   after the report was made. «Lag ny» makes a fresh one for the same period.

## While it works

The card shows a percent for the whole job, what is being done at that moment
(«Leser bilag 13 av 48», «Skriver avsnitt 2»), «Del … av 4», and about how long is left
once that is known. Under the bar are the four parts, with a tick on each one
that is finished: «Lese nye bilag»,
«Regne ut tallene», «Skrive analysen» and «Sjekke tallene i teksten».

The first part takes the longest the first time, because every new voucher is
read. The next time it is quick.

**When the bar stands still**, the card says «Venter på …», «har ventet i …», and
why: «Lite er gratis og deles av alle, og er i bruk akkurat nå.» or how many
jobs are ahead in the queue. Nothing is wrong and nobody has to do anything:
«Vi fortsetter av oss selv, også om du lukker siden.» With a KI plan they can
press «Avbryt» and start again at another level. What has been read is kept.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «KI er av for dette selskapet. Søk, tall og kontroller virker som vanlig.» | KI is switched off, and the reports are hidden while it is | An owner or administrator presses «Slå på KI» |
| «Bare de som kan føre bilag, kan starte en ny gjennomgang.» | Their role is «Leser» or «Revisor» | Read the finished reports, or ask a colleague |
| «Medium», «Smart» or «Ultra» cannot be chosen | No KI plan that covers it, or this week's quota is spent | Use «Lite», or press «Se KI-planene» |
| A line saying the report was made at another level than chosen, with «Se KI-planene» | The plan ended, the quota ran out, or the larger model was busy | The report is still complete. Try again later for the higher level |
| A message that this is only available from «Medium» and up | «Lite» is on its reserve model just then, which cannot do long reports | Try again later, or choose «Medium» or higher with a KI plan |
| «KI-en svarte ikke akkurat nå. Prøv igjen om litt.» | The model did not answer | Start again in a moment. What has been read is reused |
| «KI ble slått av underveis, så arbeidet stoppet.» | Someone switched KI off | Switch it on again and start over |

## Good to know

- Only the report itself counts against the KI plan. Vouchers that are not
  read yet are read first, always at «Lite» and at no cost.
- Starting again for a period where nothing has changed opens the report that
  is there, at the same level or a lower one, and uses no quota.
- The KI gets a summary of the period: figures, splits, the largest customers
  and suppliers, recurring costs, projects, the company's topics and the
  largest vouchers in a few words. It never gets the PDF or image files for
  the report. See «Slik bruker Myntos KI» (`https://myntos.no/ki/about/#analyse`).
- Reports are stored in Myntos's database in the EEA for the company's own
  use, and are deleted with the company or with «Slett KI-analysene».

## Related

- [Run the KI-revisor review of a period](https://myntos.no/llms/help/analysis/run-the-ki-revisor.md)
- [See income and costs, and ask what you spent](https://myntos.no/llms/help/analysis/see-income-and-costs.md)
- [Delete stored KI analysis data](https://myntos.no/llms/help/analysis/delete-ki-analysis-data.md)
- [Choose the KI level, and add a picture to a KI box](https://myntos.no/llms/help/ai/choose-a-ki-level.md)
- An agent with a key can start and read deep analyses through the API:
  [myntos-analyse](https://myntos.no/llms/skills/myntos-analyse.md)
