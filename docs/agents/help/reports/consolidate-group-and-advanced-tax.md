---
title: Consolidate a corporate group and calculate advanced tax
description: How to configure a corporate group (konsern), add member companies and intercompany eliminations, export consolidated PDF/CSV statements, create a Mellombalanse (aksjeloven § 8-2a), generate RF-1321 XML, and compute SkatteFUNN, konsernbidrag, rentebegrensning, and DA/ANS deltakerfastsetting on /konsern/ in Myntos.
pages: /konsern/
skill: myntos-konsern
---

# Consolidate a corporate group and calculate advanced tax

The «Konsern og avansert skatt» page (`https://myntos.no/konsern/`) combines
multi-company group consolidation with Norwegian corporate and partnership tax
calculators.

## They might ask

- «Hvordan konsoliderer jeg konsernregnskap i Myntos?»
- «Hvor lager jeg mellombalanse for tilleggsutbytte?»
- «Hvordan beregner jeg SkatteFUNN, konsernbidrag eller rentebegrensning?»
- «Kan jeg eksportere RF-1321 XML til Altinn?»
- «Hvordan fordeler vi resultat og uttak i et DA eller ANS?»

## Before they start

- Anyone with read access can view groups, run consolidation for member
  companies they have access to, download PDF/CSV/XML, and preview tax
  calculations.
- Creating groups, adding members or eliminations, and saving tax schedules
  require the role «Medlem» or higher (`ledger:write`).
- Running «Kjør konsolidering» requires read access (`ledger:read`) on every
  company in the group.

## Steps

1. Open «Konsern og avansert skatt» (`https://myntos.no/konsern/`) and choose
   «Regnskapsår» in the top right.
2. Under the «Konsernregnskap» tab:
   - Press «Nytt konsern», enter «Navn på konsernet», and press «Opprett konsern».
   - Under «Legg til selskap i konsernet», pick a subsidiary, choose «Rolle»
     («Datterselskap» or «Morselskap»), enter «Eierandel (%)», and press «Legg
     til selskap».
   - Under «Legg til elimineringslinje», enter «Kontonummer (NS 4102)»,
     «Beskrivelse», and either «Debet (NOK)» or «Kredit (NOK)», then press
     «Legg til eliminering».
   - Press «Kjør konsolidering» to see «Konsernets resultatregnskap»,
     «Konsernets balanse», and majority/minority splits, or press «Last ned PDF»
     / «Last ned CSV».
3. Use «SkatteFUNN», «Konsernbidrag», and «Rentebegrensning» tabs to enter
   annual figures and press «Beregn og lagre SkatteFUNN», «Beregn og lagre
   konsernbidrag», or «Beregn og lagre rentebegrensning».
4. Under «Mellombalanse», pick «Balansedato» and press «Vis mellombalanse» or
   «Last ned mellombalanse PDF» for an A4 PDF compliant with aksjeloven § 8-2a.
5. Under «RF-1321», press «Oppdater oversikt» to review payments to suppliers
   and «Last ned RF-1321 XML» for Altinn upload.
6. Under «DA/ANS deltakerfastsetting», add partners with «Legg til deltaker»
   (ownership percentages must sum to 100,00 %) and press «Beregn og lagre
   fordeling».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Refusal when running «Kjør konsolidering» | The signed-in user lacks access to one of the member companies | Ask an owner of the subsidiary to invite the user with at least «Leser» access |
| Warning that eliminations do not balance | Sum of elimination debits does not equal sum of credits | Add a matching counter-line so total debit equals total credit |

## Related

- [See the accounts for every year](https://myntos.no/llms/help/reports/see-the-accounts-for-every-year.md)
- API skill: [myntos-konsern](https://myntos.no/llms/skills/myntos-konsern.md)
