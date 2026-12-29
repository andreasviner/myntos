---
title: Claim foreign per diem (utenlandsdiett), FX outlays, and AutoPASS tolls
description: How a person records 2026 Norwegian Statens utenlandsdietter for international business travel, converts foreign-currency employee receipt outlays (EUR, USD, GBP, SEK, DKK, etc.) into NOK via Norges Bank midkurs, and imports AutoPASS/Fremtind/Flyt toll CSV files onto a draft travel claim on the Reise og kjørebok page in Myntos. Use when someone asks about utenlandsdiett, valutautlegg, Norges Bank kurs på reiseregning, or AutoPASS CSV bompenger.
pages: /reise/
skill: myntos-reise
---

# Claim foreign per diem (utenlandsdiett), FX outlays, and AutoPASS tolls

The «Reise og kjørebok» page supports international business trips alongside domestic travel claims: choose from 60+ 2026 **Statens utenlandsdietter** destinations (plus fallback «Utland - standardsats (øvrige land)»), record foreign-currency receipts converted automatically via Norges Bank's official midkurs, and import Norwegian AutoPASS / Fremtind / Flyt toll and ferry CSV exports directly onto a draft claim.

## They might ask

- «Hvordan fører jeg utenlandsdiett for tjenestereise til London, Stockholm eller New York?»
- «Hvordan registrerer jeg et utlegg i EUR, USD eller GBP på reiseregningen?»
- «Henter Myntos valutakurs fra Norges Bank automatisk for reiseutlegg?»
- «Kan jeg importere bompenger fra AutoPASS, Fremtind eller Flyt som CSV på reiseregningen?»
- "How do I claim foreign per diem (utenlandsdiett), foreign currency outlays, or AutoPASS tolls in Myntos?"

## Before they start

- Creating or editing travel claims needs the role «Medlem», «Regnskapsfører», «Administrator», or «Eier».
- **ENK note:** sole proprietors (`ENK`) cannot claim flat-rate domestic or foreign `diett` (skatteloven § 6-1); record documented foreign hotel and meal receipts as «Utlegg» instead.
- AutoPASS CSV import appends VAT-free toll/ferry lines onto an existing **draft** (`utkast`) «Reiseregning» or «Utleggsrapport» (not onto an ENK «Kjørebok»).

## Steps

### Claim foreign per diem (utenlandsdiett)

1. Open «Reise og kjørebok» (`https://myntos.no/reise/`) on the «Reiseregning og utlegg» tab.
2. Start a new «Reiseregning (kjøring, diett, utlegg)» (or edit an existing draft) and add or select a line with «Linjetype» set to **Diett**.
3. Under «Reisemål / utenlandsdiett», switch from «Innland (Norge)» to the destination city or country (for example `Storbritannia – London`, `Sverige – Stockholm`, `USA – New York`, or `Utland - standardsats (øvrige land)`).
4. Pick «Diettype» (overnight hotel uses the full destination daily rate tax-free; day trips apply statutory tax-free limits and split any Statens excess as taxable), enter «Antall døgn/dager», and tick any covered meals («Frokost dekket (-20 %)», «Lunsj dekket (-30 %)», «Middag dekket (-50 %)»).

### Record a foreign-currency receipt outlay (utlegg i valuta)

1. Add a line with «Linjetype» set to **Utlegg**.
2. Change «Valuta» from `NOK` to the receipt's currency (`EUR`, `USD`, `GBP`, `SEK`, `DKK`, `CHF`, `CAD`, `JPY`, `PLN`, or `AUD`).
3. Enter the receipt amount in «Beløp (EUR)» (or the selected currency).
4. Leave «Valutakurs (valgfri)» empty to convert automatically using Norges Bank's official midkurs for the receipt's «Dato», or type the exact exchange rate from the card statement (or enter a specific NOK amount in «NOK (valgfri overstyring)»).
5. Note that «Mva-kode» locks to `0` (foreign VAT cannot be deducted on a Norwegian mva-melding). Press «Lagre utkast» to save and calculate the exact NOK figures.

### Import AutoPASS / bompenger CSV onto a draft claim

1. Save the «Reiseregning» or «Utleggsrapport» as a draft («Lagre utkast») first.
2. Find the draft in the list below and press «Importer AutoPASS CSV».
3. Pick the CSV export downloaded from AutoPASS, Fremtind Service, or Flyt. Myntos parses every positive toll-road or ferry crossing and appends it as a VAT-free «Utlegg» line on account `7140` (`tax_code: "0"`), updating the claim total immediately.
4. Review the added lines, then approve («Godkjenn»), book («Bokfør»), and download the PDF as usual.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Cannot select Norwegian VAT on a foreign-currency outlay | Foreign VAT is not deductible in the Norwegian mva-melding | Leave «Mva-kode» on `0` (gross foreign amount is expensed in NOK) |
| Exchange rate could not be fetched from Norges Bank | Currency or date had no published Norges Bank rate or lookup failed | Type the exchange rate from the card/bank statement in «Valutakurs (valgfri)» |
| «Importer AutoPASS CSV» button is not shown | The claim is already approved/booked, or it is an ENK «Kjørebok» | Use «Importer AutoPASS CSV» on an `utkast` «Reiseregning» or «Utleggsrapport» |

## Good to know

- Both foreign per diem destinations and foreign-currency conversion details (original currency, amount, and exchange rate) appear clearly on the downloaded claim PDF («Last ned PDF»).
- Standard Norwegian road tolls and ferries are VAT-free (`tax_code: "0"`), so imported AutoPASS rows never claim erroneous input VAT.
- For **2027**, foreign per diem destinations provisionally fall back to the 2026 Statens utenlandsdietter table until the updated PM-2026-10 foreign country table is loaded; the «Reise og kjørebok» page shows a visible provisional notice banner whenever 2027+ foreign rates are selected.

## Related

- [Record travel claims and expenses](https://myntos.no/llms/help/travel/record-travel-and-expenses.md)
- [Claim per diem (diett) and meal deductions on business travel](https://myntos.no/llms/help/travel/claim-per-diem-diett-on-business-travel.md)
- [Record an employee expense outlay (utlegg)](https://myntos.no/llms/help/travel/record-an-employee-expense-outlay-utlegg.md)
- An agent with a key can manage foreign per diem, FX outlays, and AutoPASS imports through the API: [myntos-reise](https://myntos.no/llms/skills/myntos-reise.md)
