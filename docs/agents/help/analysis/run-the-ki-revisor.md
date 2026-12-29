---
title: Run the KI-revisor review of a period
description: How a person starts «KI-revisor» on the «Analyse» page in Myntos, what each area covers, what «uten avvik», «ikke kontrollert» and «ikke aktuelle» mean, how bank figures are included, and what is left for people to do. Use when someone asks how to have their books checked for missing receipts, duplicates, VAT mistakes or missed deadlines, why an area was not checked, or whether KI-revisor counts as an audit (it does not).
pages: /analyse/
skill: myntos-analyse
---

# Run the KI-revisor review of a period

«KI-revisor» on «Analyse» (`https://myntos.no/analyse/`) goes through the
company's accounts area by area. It shows what was checked, what a person
should look at, and what it could not check. The checks are fixed rules that
Myntos runs on the books. Myntos's KI then explains the findings in plain
words and may add a few observations of its own, marked «KI-observasjon».

It changes nothing in the books, and it is not an auditor. This stands on the
card and on every report:

«KI-revisor er et dataprogram, ikke en statsautorisert revisor. Dette er en
gjennomgang til eget bruk, ikke revisjon eller bekreftelse etter revisorloven,
og den kan ta feil.»

A printed report also says «Rapporten kan ikke brukes der det kreves en
revisjonsberetning eller revisorbekreftelse.» If a bank, an investor or the
law asks for an audit, the company needs a state-authorised auditor.

## They might ask

- «Hvordan kjører jeg KI-revisor?»
- «Kan Myntos sjekke regnskapet for feil eller manglende kvitteringer?»
- «Er KI-revisor en godkjent revisjon?»
- «Hva betyr «ikke kontrollert»?»
- «Hvorfor er ikke banken med?»
- «Hvor lang tid tar det? Den står stille.»
- «Kan jeg sende rapporten til banken?»

## Before they start

- KI is on for the company ([Turn Myntos's KI on or off](https://myntos.no/llms/help/ai/turn-myntos-ki-on-or-off.md)).
- To start or cancel: a role that may write in the books («Eier»,
  «Administrator», «Regnskapsfører» or «Medlem»). «Leser» and «Revisor» can
  read finished reports.
- «Lite» is free and needs no plan. «Medium», «Smart» and «Ultra» need a KI
  plan ([Buy a KI plan](https://myntos.no/llms/help/ai/buy-a-ki-plan.md)).
  The fixed checks are the same at every level.
- For the bank to be included, Myntos needs figures from the bank. See «The
  bank» below.

## Steps

1. Open «Analyse» and go to «Dyp analyse og KI-revisor» right under the KI box.
   Find the card «KI-revisor».
2. Choose «Periode» (including «Hittil i år», «I fjor», «Siste 12 måneder», «All tid»,
   or earlier years). A whole year or «All tid» gives the most, since several
   checks are about the end of the year.
3. Choose «KI-nivå». It starts at «Lite», and when a paid level is chosen the
   line under it says what it uses of the KI plan.
4. Press «Start KI-revisor». The card shows how far it has come
   (see «While it works» below). «Du kan lukke siden. Rapporten blir
   liggende her.» «Avbryt» stops it.
5. When it says «Ferdig. Rapporten ligger under.», press «Gå til rapporten».
6. Read the summary, the count line underneath, and any «Ikke kontrollert»
   notice showing areas that could not be checked (with a link to add what was
   missing).
7. Work through «Punkter å se på». Use «Punkt for punkt» (with «Forrige» and
   «Neste punkt» or the numbered buttons) to take one finding at a time, or
   switch to «Liste» to see all matching points together, and filter by area
   when findings span several areas. Serious items are marked «Viktig». Each
   point shows what was found, «Slik fikser dere det:», direct links to open
   the voucher or relevant page in Myntos, and «Dette er riktig» to dismiss
   items that are right as they are
   ([Dismiss a finding](https://myntos.no/llms/help/analysis/dismiss-a-finding.md)).
8. Underneath the open points, unfold «Trolig greit (…)», «Dere har sagt at
   dette er riktig (…)» and «Områder som ble gått gjennom (…)» when needed, and
   read the checklist under «Neste steg for dere».

Earlier reviews are under «Ferdige rapporter». «Laget før … nye bilag» means
vouchers were booked after the review, and «Lag ny» makes a fresh one.

## While it works

The card shows a percent for the whole job, what is being done at that moment
(«Kontroll 13 av 51: Bank og kontanter»,
«Vurderer funn 13 av 48: Bank og kontanter»), «Del … av 4», and about how long is left
once that is known. Under the bar are the four parts, with a tick on each one
that is finished: «Lese nye bilag»,
«Gå gjennom kontrollene», «Vurdere funnene» and «Sjekke svaret mot regnskapet».

The first part takes the longest the first time, because every new voucher is
read. The next time it is quick.

**When the bar stands still**, the card says «Venter på …», «har ventet i …», and
why: «Lite er gratis og deles av alle, og er i bruk akkurat nå.» or how many
jobs are ahead in the queue. Nothing is wrong and nobody has to do anything:
«Vi fortsetter av oss selv, også om du lukker siden.» With a KI plan they can
press «Avbryt» and start again at another level. What has been read is kept.

## What each result means

| In the report | Means |
| --- | --- |
| «… områder med noe å se på» | At least one check found something to look at |
| «… områder uten avvik» | The checks ran and found nothing **in what they can see**. It does not mean the area is right |
| «… områder er ikke kontrollert» | Something was missing, so the checks could not run. The area says what, often with a link to the page where it can be added. It may still have mistakes |
| «… områder er ikke aktuelle» | It does not apply to the company, such as payroll without employees or VAT without registration |

An area also says what the books were compared with, for example «Bare
sammenlignet med regnskapet selv.»

## What the areas cover

| Area | What is looked at |
| --- | --- |
| Dokumentasjon | Vouchers without a receipt, documents that do not match what was booked, received invoices that are not booked |
| Salg og kundefordringer | What customers owe, overdue invoices, invoice numbers, sales in the right year |
| Kjøp og leverandørgjeld | Possible duplicates, what is owed to suppliers, costs that look private |
| Bank og kontanter | The books against the bank, and accounts that go below zero |
| Lønn | Payroll against the a-meldinger, tax withheld and employer's contributions that are not paid, and missing tax cards |
| Merverdiavgift | VAT booked against the VAT returns, entertainment and services from abroad, and sales past the registration limit |
| Eiendeler og avskrivninger | Purchases that may be equipment, and depreciation |
| Varelager | Whether the stock was counted at year-end, and its value |
| Eiere, egenkapital og utbytte | Money an owner owes the company, and dividends against what can be paid out |
| Skatt | Whether a finished year with a profit has its tax cost |
| Årsavslutning og periodisering | Earlier years that are not closed, and planned accruals that are not booked |
| Lån og forpliktelser | Loans in the books against the loans entered in Myntos |
| Fortsatt drift | Whether the equity is low or negative |
| Orden og frister | Missed deadlines, and vouchers booked too late |
| Utvikling og nøkkeltall | Large changes from the year before |

The checks grow over time, so read the report itself for exactly what was
found.

## The bank

Each bank account is compared with what Myntos already has from the bank:

- a direct bank connection, for companies that have activated it on a paid
  plan, or another bank integration the company has connected;
- otherwise a statement someone has uploaded under «Bank»
  (`https://myntos.no/bank/`). This is open to everybody. A file with a
  balance gives the best check.

With neither, those checks are left out and the area says so. It is not a
finding against the company.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «KI er av for dette selskapet. Søk, tall og kontroller virker som vanlig.» | KI is switched off | An owner or administrator presses «Slå på KI». The fixed checks under «Verdt en titt» work without KI |
| «Bare de som kan føre bilag, kan starte en ny gjennomgang.» | Their role is «Leser» or «Revisor» | Read the finished reports, or ask a colleague |
| «Vi har ingen banktall å sammenligne med. …» | No bank figures for the period | Upload a bank statement under «Bank» and run the review again |
| A line saying the review was made at another level than chosen | The plan ended, the quota ran out, or the larger model was busy | The checks are the same. Try again later for the higher level |
| A message that this is only available from «Medium» and up | «Lite» is on its reserve model just then, which cannot do long reports | Try again later, or choose «Medium» or higher with a KI plan |
| «KI-en svarte ikke akkurat nå. Prøv igjen om litt.» | The model did not answer | Start again in a moment |

## Good to know

- What KI-revisor cannot do stands under «Neste steg for dere»: count stock and
  cash, compare with papers from a lender (or any bank account without a bank
  balance in Myntos for the period), judge what things are worth, and look for
  what was never booked.
- Only the KI's explanation counts against the KI plan. Reading vouchers and
  documents first is always free at «Lite».
- Starting again when neither the books nor the dismissed findings have
  changed opens the review that is there, and uses no quota.
- The report can be printed from the browser. It is for the company's own use.

## Related

- [Dismiss a finding](https://myntos.no/llms/help/analysis/dismiss-a-finding.md)
- [Correct what KI read from a document](https://myntos.no/llms/help/analysis/correct-what-ki-read-from-a-document.md)
- [Run a deep analysis of a period](https://myntos.no/llms/help/analysis/run-a-deep-ki-analysis.md)
- [See every voucher in the books](https://myntos.no/llms/help/vouchers/see-every-voucher.md)
- An agent with a key can start, read and dismiss through the API:
  [myntos-analyse](https://myntos.no/llms/skills/myntos-analyse.md)
