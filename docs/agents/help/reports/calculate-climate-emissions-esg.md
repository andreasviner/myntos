---
title: Calculate climate emissions and export VSME report
description: How to view Scope 1, 2, and 3 CO2e emissions derived from NS 4102 ledger costs, record physical activity overrides (kWh, diesel/petrol litres, km), check YoY change and CO2e intensity per MNOK revenue, and download EFRAG VSME PDF and Excel CSV on /klimaregnskap/ in Myntos.
pages: /klimaregnskap/
skill: myntos-klima
---

# Calculate climate emissions and export VSME report

The «Klimaregnskap og ESG (VSME)» page (`https://myntos.no/klimaregnskap/`)
calculates a company's greenhouse gas footprint in Scope 1, 2, and 3 directly
from booked NS 4102 operating expenses combined with physical activity
measurements, and exports an EFRAG VSME Basic Module PDF summary.

## They might ask

- «Hvordan lager jeg klimaregnskap for bedriften i Myntos?»
- «Hvor legger jeg inn strømforbruk i kWh eller liter diesel?»
- «Kan jeg laste ned en VSME bærekraftsrapport som PDF eller CSV?»

## Before they start

- Any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier») can view the Scope 1/2/3
  breakdown and download the VSME PDF and Excel CSV.
- Adding or deleting physical activity entries requires «Medlem» or higher
  (`ledger:write`).

## Steps

1. Open «Klimaregnskap og ESG» (`https://myntos.no/klimaregnskap/`) and choose
   «Regnskapsår» in the top right.
2. Read the top tiles for «Scope 1 (direkte)», «Scope 2 (energi)»,
   «Scope 3 (verdikjede)», «Totalt utslipp» (with year-on-year comparison), and
   «Utslippsintensitet» (`kg CO2e per MNOK omsetning`).
3. To add measured physical consumption under «Aktivitetsbaserte målinger (kWh,
   drivstoff, km)»:
   - Press «Registrer aktivitet».
   - Pick «Enhet / aktivitetstype» (`Strøm (kWh)`, `Diesel (liter)`,
     `Bensin (liter)`, `Bil (km)`, `Fly (km)`, or `Direkte (kg CO2e)`), enter
     «Beskrivelse» and «Mengde», and press «Lagre aktivitet».
   - Leave «Direkte kg CO2e» blank to calculate automatically with Norwegian
     standard factors (NVE/Miljødirektoratet/DEFRA).
4. Inspect «Regnskapsbasert utslipp per NS 4102-konto» to see how booked
   operating expenses contribute to Scope 1, 2, and 3.
5. Press «Last ned VSME PDF» for an A4 EFRAG VSME B1/B3 report or «Last ned
   CSV» for Norwegian Excel.

## Good to know

- Payroll (`5000`-`5999`) and depreciation (`6000`-`6099`) are excluded from
  spend-based emissions.
- Adding climate activity overrides never posts vouchers to the general ledger.

## Related

- [See the accounts for every year](https://myntos.no/llms/help/reports/see-the-accounts-for-every-year.md)
- API skill: [myntos-klima](https://myntos.no/llms/skills/myntos-klima.md)
