---
title: Spread a cost or income over months (periodisering)
description: How a person creates and previews an accrual schedule (periodiseringsplan) for a prepaid cost or deferred income on the Periodisering page in Myntos. Use when someone asks how to spread annual insurance, prepaid rent, or an annual subscription over monthly periods.
pages: /periodisering/
skill: myntos-periodisering
---

# Spread a cost or income over months (periodisering)

Use «Periodisering» when a cost (such as annual insurance or quarterly rent paid upfront) or an income (such as an annual subscription billed upfront) covers several months and should appear month by month in the income statement. Per merverdiavgiftsloven, VAT stays in full on the original voucher's MVA term, so you always enter the **net amount excluding VAT** here.

## They might ask

- «Hvordan periodiserer jeg en forsikring eller husleie over flere måneder i Myntos?»
- «Hvordan fordeler jeg forskuddsfakturert inntekt måned for måned?»
- «Hvilken konto bruker jeg til forskuddsbetalte kostnader?»
- "How do I create an accrual schedule in Myntos?"

## Before they start

- They need the role «Medlem», «Administrator» or «Eier». A «Leser» can view existing plans on «Periodisering» but cannot create or post them.
- Know the **net amount excluding VAT** («Nettobeløp (eks. mva)») from the original invoice or receipt.
- If they have not yet recorded the original payment or invoice, record it first under «Betaling», «Leverandørfakturaer» or «Faktura» so VAT is reported in the right MVA term.

## Steps

1. Open «Periodisering» (`https://myntos.no/periodisering/`): click the company name at the top right and select «Periodisering», or click «Periodisering» in the note at the bottom of «Oversikt» or at the top of «Årsavslutning».
2. Under «Ny periodiseringsplan», choose «Type»:
   - «Forskuddsbetalt kostnad» for a prepaid expense.
   - «Forskuddsfakturert inntekt» for deferred or unearned revenue.
3. Fill in «Beskrivelse» (for example «Årsforsikring 2026») and «Nettobeløp (eks. mva)».
4. Choose «Kostnadskonto» (for prepaid cost) or «Inntektskonto» (for deferred revenue), and «Balansekonto». Myntos suggests `1700 Forskuddsbetalte kostnader` for costs and `2970 Uopptjent inntekt` (or `2900 Forskudd fra kunder`) for revenue, and creates the default account automatically if it is not yet in the chart of accounts.
5. Set «Startmåned» and «Antall måneder (2 til 60)».
6. Leave «Før omklassifiseringsbilag (flytt beløpet fra resultatkontoen til balansekontoen først)» ticked when the original voucher was booked onto a cost or income account. Optionally set «Omklassifiseringsdato (valgfri)» (empty defaults to the linked source voucher's date or the 1st of the start month). Untick it only if the original voucher was already booked straight onto the balance account (1700, 2970 or 2900).
7. Optionally tick «Bokfør forfalte terminer med en gang (til og med i dag)» to post every month that is already due immediately, or open «Valgfrie koblinger og notat» to attach a «Motpart (kunde eller leverandør)», «Kildebilag-ID (valgfritt)», «Dimensjoner (avdeling, prosjekt, driftsgren)» or «Notat / begrunnelse».
8. Click «Forhåndsvis plan» to inspect the reclassification entry, any warnings, and the exact monthly dates and amounts under «Forhåndsvisning». Nothing is saved or posted yet.
9. When everything looks right, click «Opprett periodiseringsplan».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Du har lesetilgang til dette regnskapet. Det er medlemmer med skrivetilgang som oppretter og bokfører periodiseringer.» | Their role is «Leser» | Ask an «Administrator» or «Eier» to raise their role under «Innstillinger for selskapet» |
| «Regnskapsåret … er avsluttet» | The reclassification date falls in a closed financial year | Reopen the year under «Årsavslutning» if årsregnskapet is not adopted, or set an open reclassification date |
| «Oppgi et gyldig nettobeløp større enn null» | Amount is empty, zero, negative or has more than two decimal places | Enter the net amount ex VAT in kroner and øre (at least 0,01 kr per month) |

## Good to know

- Every monthly installment is dated the **1st of its covered month**, and any øre rounding remainder is placed on the final month so the sum equals the total net amount to the exact øre.
- Vouchers are posted in the dedicated `PERIOD` journal, visible under «Bilag» and included in «Regnskap», «Analyse» and SAF-T exports.
- Posted vouchers cannot be edited or deleted; see the article below for cancelling remaining months or reversing posted vouchers.

## Related

- [Post, cancel or reverse an accrual schedule](https://myntos.no/llms/help/opening-balance-and-year-end/post-cancel-or-reverse-an-accrual.md)
- [Post a manual voucher](https://myntos.no/llms/help/opening-balance-and-year-end/post-a-manual-voucher.md)
- An agent with a key can do this through the API: [myntos-periodisering](https://myntos.no/llms/skills/myntos-periodisering.md)
