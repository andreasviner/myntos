---
title: Correct what KI read from a document
description: How a person confirms or corrects what Myntos's KI read from a receipt or invoice, under «Verdt en titt» on «Analyse» in Myntos, with «Stemmer», «Rett opp» and «Les på nytt med sterkere KI». Use when someone sees «Usikker lesing», when «Lesingen av … er ikke sikker» is on the list, when an answer counts the wrong item or amount, or when they ask whether correcting a reading changes the books.
pages: /analyse/
skill: myntos-analyse
---

# Correct what KI read from a document

With the company's KI on, Myntos reads each receipt and invoice on the
vouchers once and keeps the text and the item lines, so «Analyse» and KI chat
can answer what was bought. Fixed checks then compare the reading with the
voucher. When the items do not add up, or a photo is hard to read, the
document is listed under «Verdt en titt» for a person to settle. What a person
has confirmed is never overwritten by KI.

**This changes only what the analysis searches in, never the voucher or the
books.**

## They might ask

- «Hva betyr «Usikker lesing»?»
- «KI har lest feil på kvitteringen. Hvordan retter jeg det?»
- «Hva gjør knappen «Stemmer»?»
- «Endres bilaget når jeg retter det KI leste?»
- «Koster det noe å lese på nytt med sterkere KI?»

## Before they start

- KI is on for the company. With KI off, no documents are listed.
- A role that may write in the books. With «Leser» or «Revisor» the list is
  shown without buttons.
- «Medium», «Smart» and «Ultra» need a KI plan
  ([Buy a KI plan](https://myntos.no/llms/help/ai/buy-a-ki-plan.md)).
  Confirming and correcting cost nothing.

## Steps

1. Open «Analyse» (`https://myntos.no/analyse/`) and choose the period the
   voucher is in.
2. Find the document under «Verdt en titt». Its heading is «Lesingen av … er
   ikke sikker», and the text says what does not add up. «Vis alle …» shows
   the whole list.
3. Choose one:
   - **«Stemmer»** when the reading is right as it is.
   - **«Rett opp»** to correct it. The document is shown beside what KI read,
     with «Hva», «Antall», «Enhet» and «Beløp» for each line. «Fjern» and
     «Legg til linje» change the lines, and «Sum av linjene» helps to check
     them. Press «Lagre».
   - **«Les på nytt med sterkere KI»** to have a stronger level try. Myntos
     says what it costs before a paid level starts, and waits for «Les med
     Medium», «Les med Smart» or «Les med Ultra».
4. The line then says how it went, for example «Rettet og lagret. Det brukes i
   alle svar fra nå av.»

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| No «Les på nytt med sterkere KI» | KI is off, or a stronger level has already tried | Look at the document and press «Rett opp» or «Stemmer» |
| «Gratisnivået har alt lest dette. En sterkere KI krever en KI-plan.» | The next level needs a plan | Correct it by hand, or see the plans at `https://myntos.no/planer/` |
| «Den sterkeste KI-en har alt lest dette. Se på dokumentet og rett det opp.» | No stronger level is left | Press «Rett opp» |
| «Lest på nytt, men KI er fortsatt usikker.» | The document is hard to read, or does not match what was booked | Compare it with the voucher and press «Rett opp» |
| «Hver linje trenger en tekst og et beløp.» | A line is incomplete | Fill it in or press «Fjern» |
| The document is right, but the voucher is wrong | The mistake is in the books | Correct the voucher ([Correct a voucher](https://myntos.no/llms/help/vouchers/correct-a-posted-voucher.md)) |

## Good to know

- An uncertain reading is still counted in the answers, and the page says how
  much of the sum is uncertain.
- «Slett KI-analysene» deletes the readings, also what people have corrected
  ([Delete stored KI analysis data](https://myntos.no/llms/help/analysis/delete-ki-analysis-data.md)).

## Related

- [See income and costs, and ask what you spent](https://myntos.no/llms/help/analysis/see-income-and-costs.md)
- [Dismiss a finding](https://myntos.no/llms/help/analysis/dismiss-a-finding.md)
- [What Myntos's own KI does](https://myntos.no/llms/help/ai/what-myntos-ki-does.md)
