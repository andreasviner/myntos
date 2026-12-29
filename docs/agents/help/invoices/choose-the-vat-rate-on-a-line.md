---
title: Choose the VAT rate on a line
description: How a person picks the VAT (mva) rate for each invoice line on the Faktura page in Myntos, what each choice means, why prices are entered without VAT, and what reverse charge (omvendt avgiftsplikt) does. Use when someone asks which VAT rate to use on an invoice, or why their invoice shows no VAT.
pages: /faktura/
skill: myntos-faktura
---

# Choose the VAT rate on a line

Every invoice line has its own VAT rate, chosen from a list next to the price.
The rate decides how much VAT is added and which income account the sale is
posted to, which in turn decides where it lands in the tax return. The price
on the line is always **without VAT**; Myntos adds the VAT and shows it at the
bottom.

## They might ask

- «Hvilken mva-sats skal jeg bruke på fakturaen?»
- «Hvorfor står det ingen mva på fakturaen min?»
- «Skal prisen være med eller uten mva?»
- «Hva er omvendt avgiftsplikt?»
- "Which VAT rate do I use on a Norwegian invoice?"

## Before they start

- The role «Salg og faktura», «Medlem», «Regnskapsfører», «Administrator» or «Eier».

## Steps

1. Open «Faktura» in the top menu (`https://myntos.no/faktura/`).
2. On each line under «Linjer», type «Pris» as the price per unit before VAT.
3. Choose the VAT rate in the list on the same line. Hovering over a choice
   shows a short explanation:
   - «25 % (alminnelig sats)»: ordinary goods and services.
   - «15 % (næringsmidler)»: food and drink.
   - «12 % (persontransport, overnatting)»: passenger transport, hotels,
     cinema, museums and sports events.
   - «0 % (avgiftsfritt salg)»: sales zero-rated under chapter 6 of the VAT act,
     such as books and newspapers (account `3100`; counts toward the 50 000 kr
     registration threshold).
   - «Unntatt merverdiavgift»: outside the VAT act (chapter 3), such as health
     care, education, culture and financial services (account `3200`; does not
     count toward the 50 000 kr threshold).
   - «Utførsel til utlandet»: export (account `3120`; counts toward the
     50 000 kr threshold).
   - «Ikke mva-registrert»: for a business that is not VAT registered (account
     `3100`; counts toward the 50 000 kr threshold). Businesses with mixed
     activity also see «Unntatt mva (utenfor mva-loven)» to post exempt chapter
     3 lines to account `3200` without counting toward 50 000 kr.
4. Check «Merverdiavgift» and «Å betale» under the lines.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Only 0 % options («Ikke mva-registrert» and «Unntatt mva (utenfor mva-loven)») in the list, and a note that the company is not registered in Merverdiavgiftsregisteret | The company is not VAT registered, so it may not charge VAT | Keep «Ikke mva-registrert» for ordinary sales or pick «Unntatt mva (utenfor mva-loven)» for exempt chapter 3 sales. If registered, update the company page: [Set the VAT registration](https://myntos.no/llms/help/company-and-access/set-vat-registration.md) |
| «selskapet er ikke registrert i Merverdiavgiftsregisteret og kan ikke oppgi merverdiavgift på salgsdokumentet» | A line has a VAT rate, but the company is not registered | Use «Ikke mva-registrert» (or «Unntatt mva (utenfor mva-loven)» for exempt chapter 3 sales) |

## Good to know

- «Omvendt avgiftsplikt (kjøper beregner mva)» under «Levering og betaling»
  takes the VAT off every line and prints «Omvendt avgiftsplikt –
  Merverdiavgift ikke beregnet» on the invoice. Use it only when the rules say
  the buyer accounts for the VAT; the review warns if lines with a VAT rate
  are affected.
- The rate that applies is the one in force on the delivery date.
- VAT charged when it should not have been is still owed to the state.
  If unsure which rate applies, ask an accountant or Skatteetaten before
  issuing; an issued invoice can only be corrected with a credit note.

## Related

- [Issue an invoice](https://myntos.no/llms/help/invoices/issue-an-invoice.md)
- An agent with a key can set VAT rates on lines through the API:
  [myntos-faktura](https://myntos.no/llms/skills/myntos-faktura.md)
