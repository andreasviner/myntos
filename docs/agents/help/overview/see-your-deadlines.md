---
title: See your deadlines
description: Where a person in Myntos sees the company's deadlines with Skatteetaten and Brønnøysundregistrene for the coming year («Frister»), turns on optional e-mail deadline reminders («Fristpåminnelser på e-post») on /frister/ or /konto/, and checks which deadlines are met or «Over fristen». Use when someone asks what is due, when the next deadline is, how to get e-mail reminders before tax or VAT deadlines, whether they have missed one, or why a deadline shows no status.
pages: /frister/ /
skill: myntos-frister
---

# See your deadlines

«Frister» lists the company's deadlines with Skatteetaten and
Brønnøysundregistrene for the coming year: the VAT return for each period,
the skattemelding, the årsregnskap, the aksjonærregisteroppgave and the
forskuddsskatt terms. Myntos works the dates out from the law and the
company's settings, and says beside each one what it knows: sent from Myntos,
sent from another program, received by Regnskapsregisteret, not sent, or
nothing at all where it cannot know.

## They might ask

- «Hvilke frister har vi det neste året?»
- «Når er neste mva-frist?»
- «Har vi glemt å sende noe?»
- «Hvorfor står det ingen status på forskuddsskatten?»
- «Kan jeg få e-postpåminnelse før mva-frist, skattemelding eller forskuddsskatt?»
- "Where do I see my tax deadlines and enable deadline email reminders in Myntos?"

## Before they start

Any role with access to the books («Leser», «Revisor», «Medlem»,
«Regnskapsfører», «Administrator» or «Eier») sees its deadlines.
Which deadlines appear depends on the company's organisation form and whether
it is registered for VAT, both on the company page.

## Steps

1. On «Oversikt», the card «Neste frister» shows the next three: anything
   «Over fristen» first, then what is still to do, soonest first. Each has its
   date, what it is, and how far off it is («om 34 dager»). Deadlines that can
   be delivered from Myntos show an arrow and are clickable, taking you directly
   to the matching filing page and period or year (for example `/mva/#2026-6`,
   `/aksjonaer/#2026`, `/skattemelding/#2026`, `/aarsregnskap/#2026`, or
   `/amelding/`).
2. Click «Alle frister →» under the card, open «Mer» in the top menu →
   «Frister», or go directly to `https://myntos.no/frister/`. When more
   than three are over the deadline, the link says so: «Alle frister, 5 over
   fristen →».
3. The table has a row per deadline, soonest first:
   - «Frist»: the date, how far off it is, and either «Flyttet fra … (<dag/helligdag>)»
     when a Skatteetaten deadline shifted off a weekend/public holiday, or
     «Opprinnelig …» if Skatteetaten moved or extended the deadline.
   - «Hva»: what is due, such as «Mva-melding for 6. termin 2026
     (november-desember)», «Skattemeldingen for 2026» or «Forskuddsskatt for
     2026, 1. termin». Under some, a line in grey says what Myntos cannot do
     or know about it.
   - «Kilde» (shown when Altinn systembruker is active for Frister): «Beregnet»
     (computed from Norwegian law) or «Skatteetaten» (official date fetched
     from Skatteetaten).
   - «Status»: «Over fristen», «Ikke sendt ennå», «Sendt fra Myntos», «Sendt
     fra et annet program», «Mottatt i Regnskapsregisteret» or «Levert
     (Skatteetaten)». Empty means Myntos cannot know, not that it is missed.
   - A link where the work is done in Myntos: «Til mva-meldingen →», «Til
     aksjonærregisteroppgaven →», «Til årsregnskapet →» or «Til
     skattemeldingen →». Rows already met have none.
4. When the company has an approved Altinn systembruker covering Frister, click
   «Hent frister fra Skatteetaten» at the top right to fetch the company's
   official deadlines directly from Skatteetaten (including any granted
   extensions). Skatteetaten's date overrides the calculated date and marks the
   row «Skatteetaten». If Skatteetaten only gives some of its deadlines, a line
   on the page says which part is missing, and those dates are the calculated
   ones. Without a systembruker, follow «Altinn-tilkobling» at the bottom to set
   one up.
5. Click «Meldinger og krav →» at the top right (or «Meldinger og krav» at the
   bottom) to view Altinn messages and open claims with Skatteetaten.
6. Met deadlines from the past are left out; a missed one stays at the top
   for a year. VAT periods from before the company was registered in
   Merverdiavgiftsregisteret (using «Registrert fra» or the registration date
   from Enhetsregisteret) are left out, and past unfiled 0 kr periods with no
   reportable VAT lines (as well as older unfiled past-deadline VAT periods
   before a later delivered VAT return, filed from Myntos or marked «Sendt fra
   et annet program») are not shown as red «Over fristen» rows in the table.
   Instead, when there are unmarked past 0 kr periods inside your books, a calm
   summary banner above the table (for example «4 MVA-terminer uten bilag er
   ikke merket som sendt» with **«Se terminene →»**) links to `/mva/` so you
   can either mark them as filed from another program or submit a 0 kr return.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Over fristen» on a VAT return they sent from another program | The period is inside the books in Myntos and nothing was filed from Myntos | Record it on the VAT return page, and the row goes: [Mark a VAT period as filed from another program](https://myntos.no/llms/help/vat/mark-a-termin-filed-in-another-program.md) |
| «Over fristen» on an A-melding they sent from another program | A posted payroll run exists for that month in Myntos, and nothing was filed from Myntos or confirmed via A07 yet | Open «A-melding» (`/amelding/`) and click «Hent A07 fra Skatteetaten» to confirm past months automatically, or click «Marker som sendt fra annet program» to clear it manually: [Submit A-melding, check A03 payment info, and reconcile A07](https://myntos.no/llms/help/payroll/submit-a-melding-and-reconcile.md) |
| No status on a VAT return, with «Perioden er fra før regnskapet i Myntos begynner» | The period is from before the books in Myntos, so the old program may have sent it | Nothing, if it was sent. To have it shown as met, mark it the same way |
| No status on a row marked «Skatteetaten», with «Står på Skatteetatens liste over frister som er gått ut» | Skatteetaten lists the deadline, but does not tell Myntos whether it was met | Nothing, if it was delivered. If unsure, check on skatteetaten.no |
| No status on the forskuddsskatt | Myntos does not see payments to Skatteetaten, and the amount is Skatteetaten's | Check the amount and the KID in Skatteetaten's letter or on skatteetaten.no. If the company has no forskuddsskatt, there is nothing to pay |
| «Over fristen» on «Årsregnskapet for …» | Enhetsregisteret had not received the year's accounts when Myntos last asked, after the deadline. The date it asked is under the table | Send the accounts to Regnskapsregisteret. The row goes once the register lists them |
| «Myntos viser foreløpig bare mva-fristene for organisasjonsformen …» | Myntos lists the yearly deadlines only for AS, ASA and ENK so far | The skattemelding and other yearly deadlines for that form are not here; check them with Skatteetaten |
| «Selskapet er ikke registrert i Merverdiavgiftsregisteret, så det har ingen mva-frister.» | The company page says the company is not registered for VAT | If it is registered, an «Administrator» or «Eier» corrects it on the company page |
| «Regnskapet slutter …» | The company is being wound up | The last skattemelding has no fixed date and is not in the list; it is sent under «Skattemelding» |
| «Fristene kunne ikke hentes nå.» on the overview | The list did not load | Reload the page |

## Good to know

- Skatteetaten deadlines that fall on a Saturday, Sunday, or official Norwegian
  public holiday (fixed holidays and Easter-based movable holidays) are
  automatically moved to the next Norwegian business day (skatteforvaltningsloven
  § 5-5 / domstolloven § 149), and Myntos shows the original date and reason
  (e.g. «Flyttet fra 31. jan. 2027 (søndag)») on both the overview card and
  `/frister/`. Annual accounts (`Årsregnskapet`) to Brønnøysundregistrene stay
  fixed on 31 July even on weekends because late fees start on 1 August.
- You can turn on **«Fristpåminnelser på e-post»** on either «Frister»
  (`https://myntos.no/frister/`) or «Din konto» (`https://myntos.no/konto/`).
  Reminders are opt-in, sent from Myntos's EEA mail transport
  (`post.myntos.no`) without sensitive ledger figures, only fire for
  **unfulfilled** upcoming deadlines (including MVA, A-melding, Skattemelding,
  Årsregnskap, Aksjonærregisteroppgave, and `Forskuddsskatt`), and carry a
  1-click unsubscribe link in every e-mail.
- You can subscribe to your company's deadlines in Apple Calendar, Google
  Calendar, or Outlook from the «Abonner i kalender (.ics)» card below the
  table.
- For companies with employees or payroll in Myntos, monthly a-melding
  deadlines (the 5th of the following month) and the annual
  sammenstillingsoppgave deadline (1 February) appear automatically in the list.
  Company-specific extensions from Skatteetaten appear once you press «Hent
  frister fra Skatteetaten» with an approved Altinn systembruker.
- The year in a row is the year the duty is about: «Skattemeldingen for
  2026» is due 31 May 2027.
- An ENK's skattemelding and forskuddsskatt belong to the owner personally.
  Myntos files the ENK's skattemelding and næringsspesifikasjon on the owner's
  ID-porten login (with hand-off to finish personal items on skatteetaten.no);
  forskuddsskatt is paid by the owner from their bank with Skatteetaten's KID.

## Related

- [Read messages and receipts from Altinn](https://myntos.no/llms/help/overview/read-altinn-messages.md)
- [Check claims and payments with Skatteetaten](https://myntos.no/llms/help/overview/check-skatteetaten-claims-and-payments.md)
- [Subscribe to deadlines in your calendar (.ics)](https://myntos.no/llms/help/overview/subscribe-to-deadlines-calendar.md)
- [Read the overview](https://myntos.no/llms/help/overview/read-the-overview.md)
- [Find the VAT deadline](https://myntos.no/llms/help/vat/find-the-vat-deadline.md)
- [Send the VAT return](https://myntos.no/llms/help/vat/send-the-vat-return.md)
- An agent with a key can read the same list through the API:
  [myntos-frister](https://myntos.no/llms/skills/myntos-frister.md)
