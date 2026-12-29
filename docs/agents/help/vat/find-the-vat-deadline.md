---
title: Find the VAT deadline
description: Where a person sees when the VAT return (mva-melding) for each period is due in Myntos, and how the deadlines work for two-monthly, monthly, quarterly (omvendt avgiftsplikt) and yearly filers. Use when someone asks when the mva-melding must be sent or paid, or what the mva deadline (frist) is.
pages: /mva/
skill: myntos-mva
---

# Find the VAT deadline

Every termin has one deadline, for sending the MVA-melding and for paying
what it comes to. Myntos shows it beside each termin, worked out from the
termin length the company has.

## They might ask

- «Når er fristen for mva-meldingen?»
- «Når må mvaen være betalt?»
- «Hva er fristen for 3. termin?»
- "When is the VAT return due in Norway?"

## Before they start

Any role with access to the books («Leser», «Revisor», «Medlem»,
«Regnskapsfører», «Administrator» or «Eier») can read the page. The termin
length on the page («Terminlengde») must match what Skatteetaten has given the
company, or the deadlines will be for the wrong periods:
[Change the VAT period or category](https://myntos.no/llms/help/vat/change-the-vat-period-or-category.md).

## Steps

1. Open `https://myntos.no/mva/` (from «Oversikt», the card
   «Merverdiavgift», «Mva-meldingen →»).
2. The column «Frist» in the table is each termin's deadline.
3. «Se meldingen» on a termin shows it again in the card: «Frist for melding
   og betaling …».

## Good to know

- Two months («Annenhver måned (vanlig)»): one month and ten days after the
  termin ends, so 1. termin (January–February) is due 10 April. The
  exception is 3. termin (May–June), due 31 August.
- One month («Månedlig»): also one month and ten days after; January is due
  10 March.
- Quarterly («Kvartalsvis (omvendt avgiftsplikt)»): one month and ten days
  after the quarter ends (10 May, 10 August, 10 November and 10 February).
- A year («Årlig»): 10 March the year after, or 10 April for «Primærnæring
  (jord, skog, fiske)».
- A deadline on a Saturday, Sunday, or official Norwegian public holiday (fixed
  and Easter-based movable holidays) moves automatically to the next Norwegian
  business day (skatteforvaltningsloven § 5-5 / domstolloven § 149).
- The melding can be sent from the day after the termin ends.
- A termin with nothing in it is still due, with zero.
- Every deadline of the coming year, VAT and the yearly ones together, is
  on «Frister», from «Oversikt» → «Neste frister» → «Alle frister →»:
  [See your deadlines](https://myntos.no/llms/help/overview/see-your-deadlines.md).

## Related

- [See what is owed for a VAT period](https://myntos.no/llms/help/vat/see-what-is-owed-for-a-termin.md)
- [Send the MVA-melding](https://myntos.no/llms/help/vat/send-the-vat-return.md)
- An agent with a key can read the deadlines through the API:
  [myntos-mva](https://myntos.no/llms/skills/myntos-mva.md)
