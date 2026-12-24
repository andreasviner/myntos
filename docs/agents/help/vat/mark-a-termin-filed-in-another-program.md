---
title: Mark a VAT period as filed from another program
description: How a person records on the Mva-melding page in Myntos that a VAT period (termin) was already filed from the program they used before (Tripletex, Fiken, Conta …), so Myntos stops calling it overdue and does not send a second melding that would replace it; how to compare the amounts, and how to undo it. Use when someone moved to Myntos during the year, runs two programs side by side, or sees old terms marked «Ikke sendt» or «Over fristen».
pages: /mva/ /tidligere-program/
skill: myntos-mva
---

# Mark a VAT period as filed from another program

A company that moved to Myntos during the year, or runs Myntos beside its old
program for a while, has terms the old program already filed. Myntos computes
those terms from the imported vouchers and, until told, shows them as not sent
and overdue. **Do not send them again from Myntos**: a second melding for a
term replaces the first at Skatteetaten. Mark them instead.

## They might ask

- «Myntos sier at 1. termin ikke er sendt, men vi sendte den fra Tripletex»
- «Hvorfor står gamle terminer som over fristen?»
- «Hvorfor viser fjoråret Avvik mot Myntos eller Historisk avvik når året er avsluttet?»
- «Hvorfor står bare noen av fjorårets mva-terminer som Betalt?»
- «Hvordan lukker jeg alle mva-terminer for et tidligere år på en gang?»
- «Hvordan sammenligner jeg mva-tallene i Myntos med det gamle programmet?»
- "Myntos says my VAT return is overdue but I filed it from Fiken"
- "Why do last year's VAT periods show Historical difference or missing Paid badges?"

## Before they start

- The role «Medlem» or more (the same as for sending a melding).
- The term has ended and nothing has been sent for it from Myntos.

## Steps

1. Open `https://myntos.no/mva/` and press «Se meldingen» on the term. (If the
   year has open ended periods, a banner at the top of the page also lets you
   mark all ended periods in one click with «Merk alle avsluttede terminer» /
   «Merk alle terminer i … som sendt fra annet program», or jump straight to
   «Hent fra Altinn eller XML» and «Sjekk betalinger hos Skatteetaten».)
2. If the old program's own VAT settlement came across with the SAF-T import,
   the page says so above the form: «Det forrige programmet førte et
   mva-oppgjør for terminen …», with the amounts, and whether they agree with
   Myntos. The form is then already filled in.
3. Open «Sendt fra et annet program?».
4. Under «Sendt dato», the day the old program filed it.
5. Under «Beløp (valgfritt)», what it filed: positive owed, negative a refund.
   With an amount, Myntos compares its own figure with it.
6. If the period's vouchers are in Myntos and no imported SAF-T settlement
   exists, leave «Bokfør også mva-oppgjøret i regnskapet» ticked so Myntos
   closes the period's VAT accounts (`2700`/`2710`) onto `2740` in the same
   step. Untick it if you only want to mark the filing status without posting a
   settlement voucher.
7. Press «Merk som sendt fra et annet program».

The term then reads «Sendt fra et annet program», is no longer «Over fristen»,
and cannot be checked or sent from Myntos. The term's card says whether
Myntos comes to the same figure; less than a krone apart counts as the same,
because some programs round to whole kroner. A difference marked «Avvik mot
Myntos» means the two programs' books disagree on that term: look for
vouchers that are missing or booked differently. When an amount or settlement
voucher is recorded, Myntos also tracks whether the payment on `2740` has been
booked and offers «Før betalingen» (or «Før tilbakebetalingen») directly on the
term card.

## Close off a whole previous year in one click

If you imported a prior year or started fresh in a newer year and have several
open ended periods in an earlier year:

1. Open `https://myntos.no/mva/` and switch to the earlier year using the year
   selector at the top right.
2. In the banner above the table, press «Merk alle terminer i … som sendt fra
   annet program» (or «Merk … avsluttede terminer som sendt fra annet program»).
3. Confirm the dialog. Myntos marks every open ended period in that year as
   «Sendt fra et annet program», links any imported SAF-T settlement vouchers
   automatically, sends nothing to Skatteetaten, and posts no ledger vouchers.
   Every marked period can still be undone individually with «Angre».

## Closed years, «Historisk avvik», and «Betalt» badges

When a financial year is closed in Myntos, `https://myntos.no/mva/` shows a
notice at the top confirming that the year is closed and displays the live
balance on `2740 Oppgjørskonto mva`. Below the table, «Om merker for tidligere
år og annet program» explains what the badges mean:

- **No impact on your accounts:** Filing, payment, and discrepancy badges on
  periods marked «Sendt fra et annet program» are informational only and never
  alter posted vouchers, closed balances, or the current year.
- **Why «Historisk avvik» (or «Avvik mot Myntos») appears:** It compares what
  the previous program filed against imported vouchers carrying a VAT code for
  that period. It is not caused by missing payments; common causes in imported
  years are manual year-end adjustments posted directly to `2700`/`2710`
  without a VAT code, or late vouchers dated after the original filing. On a
  closed year this badge is softened to «Historisk avvik».
- **Why only some periods show «Betalt»:** Myntos matches «Betalt»
  automatically only when a single payment voucher on account `2740` after the
  period end matches the filed amount to the exact øre. If the previous program
  split a payment, combined periods, rounded differently, or used another
  account, «Betalt» does not appear even when VAT is paid. On a closed year (or
  when `2740` is already `0,00 kr`), Myntos hides «Før betalingen» on
  «Sendt fra et annet program» periods to prevent duplicate payment postings.

## Several at once, right after the import

When the books have just been brought over from the old program's SAF-T files,
the finished import on «Hent regnskapet fra et annet program»
(`https://myntos.no/tidligere-program/`) asks the same question for every term
of the imported years at once, under «Mva-meldingene det gamle programmet
leverte». Tick the terms the old program filed and press «Merk som levert fra
det gamle programmet». The terms where the files carry the old program's own
settlement are ticked already, with its amount recorded; the day recorded is
the term's deadline. Only «Medlem» and up see the list.

## Sync from Altinn or import an Altinn XML return

On `https://myntos.no/mva/`, VAT-registered companies with role «Medlem» or
higher also have the card «Hent tidligere mva-meldinger fra Altinn» below the
term list, with two ways to reconcile and mark submitted periods:

### Synkroniser fra Altinn og Skatteetaten

1. Select the year at the top of `https://myntos.no/mva/`.
2. Under «Synkroniser fra Altinn og Skatteetaten», press «Sjekk leverte
   terminer i Altinn».
3. Myntos checks Skatteetaten's submission status, filed returns (when enabled),
   and Altinn Dialogporten receipts (when the company has an approved Altinn
   system user) and shows a table comparing «Altinn-status», «Beløp i Altinn»,
   and «Beløp i Myntos».
4. If past submitted periods are still open in Myntos, keep «Bokfør også
   mva-oppgjøret i regnskapet for nye terminer (lukker mva-kontoene)» ticked if
   you want Myntos to close `2700`/`2710` onto `2740` for periods without an
   imported SAF-T settlement, then press «Merk … terminer som levert fra annet
   program» to mark them all in one click. Already-closed periods are left
   untouched.

### Last opp mva-melding (XML) fra Altinn

Works even without Maskinporten or an Altinn system user:

1. Under «Last opp mva-melding (XML) fra Altinn», choose the downloaded
   `mvaMeldingDto` file in «Mva-melding (XML)» (and optionally enter «Sendt
   dato (valgfritt)»).
2. Keep «Bokfør også mva-oppgjøret i regnskapet (lukker mva-kontoene for
   terminen)» ticked if the period's vouchers are in Myntos and not yet settled.
3. Press «Forhåndsvis XML mot regnskapet». Myntos verifies that the XML's
   organisation number matches the company and shows a line-by-line comparison
   per VAT code («Mva-kode», «Grunnlag i XML», «Mva i XML», «Mva i Myntos»,
   «Avvik»).
4. Press «Merk termin som sendt fra annet program» to record the period with
   the exact amount from the XML file.

## Zero-kroner periods with no vouchers

VAT-registered companies must still submit a 0 kr VAT return even for quiet
periods with no vouchers. To avoid cluttering the main table with overdue
warnings after migrating to Myntos, past unfiled 0 kr periods with no vouchers
are grouped into a calm summary banner above the table on `https://myntos.no/mva/`
(for example «4 MVA-terminer uten bilag er ikke merket som sendt», and a matching
summary banner on `https://myntos.no/frister/`):

- Press **«Merk alle som sendt fra annet program»** if those 0 kr periods were
  already filed outside Myntos. Myntos confirms in a dialog and marks all of
  them as filed from another program with 0,00 kr without sending anything to
  Skatteetaten or posting vouchers.
- Open **«Vis terminer uten bilag»** and click **«Se meldingen»** on any period
  that still needs a 0 kr return submitted from Myntos.

## Undo

Press «Angre» on the term's card and confirm in the dialog. If Myntos booked a
VAT settlement voucher when the term was marked (shown with its voucher number),
the dialog tells you it is booked on account `2740` and lets you tick
**«Reverser også oppgjørsbilaget nå»** to post a linked mirror reversal voucher
in the same step (on an open financial year), or leave it unticked to keep the
settlement voucher booked. The term can then be checked and sent from Myntos
again. Do this if the mark was a mistake, or to send a corrected melding for
that term from Myntos once the move is finished; the corrected melding replaces
the old program's at Skatteetaten. The history under «Meldinger for terminen»
keeps both the mark and the undo.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «… kan bare være sendt mellom … og i dag» | The date is before the term ended or in the future | Use the day it was actually filed |
| «… er sendt fra Myntos, så den kan ikke merkes …» | Myntos filed this term itself | Nothing to mark |
| No «Sendt fra et annet program?» | The term is not over, is already sent, or the role is «Leser» | Wait, or ask someone with access |

## Good to know

- Marking sends nothing to Skatteetaten. It is only Myntos's record.
- Mark only what was really filed: a marked term is not reported as overdue,
  so a wrong mark hides a deadline.
- A request from an AI to send that term is closed when it is marked.

## Related

- [Bring your books over from SAF-T files](https://myntos.no/llms/help/opening-balance-and-year-end/bring-your-books-over-from-saf-t-files.md)
- [Compare Myntos with the previous program](https://myntos.no/llms/help/opening-balance-and-year-end/compare-myntos-with-the-previous-program.md)
- [Correct a VAT return already sent](https://myntos.no/llms/help/vat/correct-a-vat-return-already-sent.md)
- An agent with a key can read the proposals and mark terms through the API:
  [myntos-mva](https://myntos.no/llms/skills/myntos-mva.md)
