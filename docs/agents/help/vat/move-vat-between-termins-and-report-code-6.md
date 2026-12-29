---
title: Move VAT between termins and report pre-registration turnover on code 6
description: How a person reports pre-registration turnover (below 50 000 kr) under MVA-kode 6 without double-counting sales revenue, and how to move retroactively invoiced VAT (etterfakturert mva) between termins on «Uttak og justering» (/mva-justeringer/). Use when someone asks how to include pre-registration invoices booked on 3100 in their first MVA-melding, or how to correct which termin etterfakturert mva is reported in.
pages: /mva-justeringer/ /mva/
skill: myntos-mva-justering
---

# Move VAT between termins and report pre-registration turnover on code 6

When a company registers in Merverdiavgiftsregisteret mid-termin (after passing
the 50 000 kr threshold), two practical questions often come up on the first
MVA-melding:

1. **Turnover before the registration date:** Invoices dated before
   «Mva-registrert fra» but inside the first registered termin can be booked
   directly with **MVA-kode 6** («Omsetning utenfor merverdiavgiftsloven»,
   0 %). If those invoices were already booked on account `3100` without a VAT
   code, **«Rapporter omsetning på mva-kode 6»** reports the turnover under
   code 6 without double-counting sales revenue.
2. **Retroactively invoiced VAT (`etterfakturert mva`):** Under mval § 15-9,
   supplemental VAT invoices are normally reported in the termin the
   etterfaktura is issued. If the VAT must instead be reported in a different
   termin, **«Flytt mva mellom terminer»** posts a paired transfer moving both
   the basis (`grunnlag`) and VAT (`merverdiavgift`) cleanly between termins.

## They might ask

- «Hvordan rapporterer jeg omsetningen før mva-registrering på kode 6 uten å dobbeltføre salgsinntektene?»
- «Jeg bokførte tidligere fakturaer på konto 3100 uten mva-kode. Hvordan får jeg dem med på første mva-melding?»
- «Kan jeg korrigere hvilken termin etterfakturert mva rapporteres i?»
- «Hvordan flytter jeg mva fra en termin til en annen i Myntos?»
- "How do I report pre-registration sales under VAT code 6 or move VAT between termins in Myntos?"

## Before they start

- The role «Medlem», «Regnskapsfører», «Administrator», or «Eier».
- The company is VAT-registered, with «Mva-registrert fra» set on `/mva/`
  (see [Set VAT registration start and end dates](https://myntos.no/llms/help/vat/set-vat-registration-start-and-end-dates.md)).
- The affected financial years are open and the affected months are not locked
  under «Periodelås».

## Steps: report already-booked turnover on MVA-kode 6

1. Open `https://myntos.no/mva-justeringer/` (from «Mva» → «Uttak og justering»).
2. Scroll to the card **«Rapporter omsetning på mva-kode 6»**.
3. Fill in:
   - **«Dato (i første mva-termin)»**: a date inside the first registered termin
     (may be before «Mva-registrert fra» as long as it falls inside that first
     termin).
   - **«Beløp uten mva»**: the total pre-registration turnover to report on
     code 6.
   - **«Salgskonto»**: leave blank for `3100` (or enter the active income
     account the sales were booked on).
   - **«Tekst»**: a short description, such as «Omsetning før mva-registrering
     (mva-kode 6)».
4. Press **«Rapporter på mva-kode 6»**.
5. Myntos posts `Debet 3100` (without VAT code) and `Kredit 3100` (with MVA
   code 6). Net revenue on `3100` changes by `0,00 kr`, and the first
   MVA-melding now includes the turnover under code 6.
6. The voucher appears in **«Omposteringer til mva-kode 6»** with a
   **«Reverser»** button if it needs to be undone.

## Steps: move VAT between termins

1. Open `https://myntos.no/mva-justeringer/`.
2. Scroll to the card **«Flytt mva mellom terminer»**.
3. Fill in:
   - **«Fra dato (terminen mva flyttes ut av)»**: a date in the termin where
     the VAT currently sits.
   - **«Til dato (terminen mva flyttes inn i)»**: a date in the termin where
     the VAT should be reported instead.
   - **«Mva-kode»**: the VAT code to move (for example `3` for 25 % sales).
   - **«Grunnlag eks. mva»**: the net basis excluding VAT. Myntos previews
     «Beregnet mva som flyttes» right under the field.
   - **«Grunnlagskonto»**: optional (defaults to the standard sales or expense
     account for the chosen VAT code).
   - **«Begrunnelse / tekst»**: why the VAT is being moved.
4. Press **«Flytt mva mellom terminer»**.
5. Myntos posts two linked vouchers in journal `MVAJ` (one in each termin).
   Sales or cost accounts net to `0,00 kr` in both termins, and clearing
   account `2990` (Annen kortsiktig gjeld) bridges the VAT timing difference
   so both termins reconcile with `0,00 kr` difference on `/mva/`.
6. The pair appears in **«Terminflyttinger»**. Pressing **«Reverser»** reverses
   both vouchers atomically in their respective termins.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Fra-dato og til-dato ligger i samme mva-termin» | Both dates fall in the same termin | Choose dates in two distinct termins |
| «Selskapet var ikke mva-registrert …» | One of the dates is outside a registered termin | Check «Mva-registrert fra» on `/mva/` and verify the date |
| «Mva-koden har ulik sats på fra-dato og til-dato» | The VAT rate changed between the two dates | Verify the dates and VAT code with your accountant |
| «Perioden … er låst» or «Regnskapsåret … er avsluttet» | A month is locked or the year is closed | Unlock under «Periodelås» or reopen under «Årsavslutning» first |

## Good to know

- New invoices or manual vouchers dated before «Mva-registrert fra» but inside
  the first registered termin can use MVA-kode 6 directly without needing a
  separate reclassification.
- When moving VAT between termins (or filing a first return with
  etterfakturering), add a brief note in the **«Merknad til Skatteetaten»**
  field on `/mva/` before checking and submitting the return.
- If either affected termin was already sent to Skatteetaten, `/mva/` marks it
  «Endret etter innsending» so a corrected return can be sent.

## Related

- [Set VAT registration start and end dates (mva-registrert fra / til og med)](https://myntos.no/llms/help/vat/set-vat-registration-start-and-end-dates.md)
- [Reverse a VAT adjustment](https://myntos.no/llms/help/vat/reverse-a-vat-adjustment.md)
- [Correct a VAT return already sent](https://myntos.no/llms/help/vat/correct-a-vat-return-already-sent.md)
- An agent with a key can record and reverse both through the API:
  [myntos-mva-justering](https://myntos.no/llms/skills/myntos-mva-justering.md)
