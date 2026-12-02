---
title: Book customs declarations, proportional VAT and fishing settlements
description: How a person registers and books Tolletaten customs declarations (codes 81–85), splits proportional input VAT (mval § 8-2), exports MVA compensation XML and EU OSS/VOEC CSV, tags fixed assets by næring and kommune, and books fishing settlements (11.11% VAT code 32) and farming quantities on the page «Toll, forholdsmessig mva og fiskeri».
pages: /toll-og-mva/
skill: myntos-utvidet
---

# Book customs declarations, proportional VAT and fishing settlements

The page «Toll, forholdsmessig mva og fiskeri» (`https://myntos.no/toll-og-mva/`)
gathers four specialized VAT and primary-industry workflows that feed directly
into the ledger and the MVA-melding:

- **Tolldeklarasjon (81–85)**: register or import Tolletaten import customs
  declarations and book reverse-charge import VAT (merverdiavgiftsloven § 11-1).
- **Forholdsmessig mva-fradrag**: split shared costs for mixed VAT-liable and
  VAT-exempt businesses (mval § 8-2) into deductible net + VAT and non-deductible
  cost in a single balanced voucher.
- **Mva-kompensasjon, OSS/VOEC og driftsmidler**: compute compensation-eligible
  input VAT and download XML, aggregate consumer sales for Norwegian VOEC and
  EU OSS as CSV, and group fixed assets per næring and 4-digit kommunenummer.
- **Fiskerioppgjør (11,11 %) og mengder**: book catch settlements from
  råfisklag / sildelaget with 11.11 % output VAT (code 32), levies and crew
  lott deductions, and record physical quantities (liter, kg, stk, dyr, m3,
  dekar, timer) per driftsgren.

## They might ask

- «Hvordan fører jeg innførselsmva og tolldeklarasjon med kode 81?»
- «Jeg har delt virksomhet og skal bare trekke fra 60 % av mva på husleien.»
- «Hvordan henter jeg ut mva-kompensasjon eller EU OSS / VOEC-rapport?»
- «Hvordan fører jeg fangstoppgjør fra Råfisklaget med 11,11 % mva og lott?»
- «Kan jeg registrere antall liter melk, kg fisk eller dekar på bilag?»

## Before they start

- Role «Medlem», «Administrator» or «Eier» to register or book entries. A
  «Leser» can inspect tables, previews, and exports.
- The company must be VAT-registered on the booking date when posting codes
  81–85, deductible proportional VAT, or fishing VAT code 32.
- The month of the posting date must be open (not locked under Periodelås and
  in an open financial year).

## Steps

### 1. Book a customs declaration (codes 81–85)

1. Open `https://myntos.no/toll-og-mva/` and select the tab «Tolldeklarasjon (81–85)».
2. To enter manually, fill in «Registrer tolldeklarasjon»: «Deklarasjonsnummer»,
   «Deklarasjonsdato», «Leverandør», «Valuta», «Tollverdi (NOK)», «Frakt og toll
   (NOK)», and «Mva-kode» (`81`–`85`), then press «Registrer tolldeklarasjon».
3. To import from Tolletaten, open «Importer fra Tolletaten (XML eller CSV)»,
   choose «Tolletaten XML- eller CSV-fil» and «Standard mva-kode», press
   «Forhåndsvis fil» to review, and then «Importer deklarasjoner».
4. In «Registrerte tolldeklarasjoner», press «Bokfør innførselsmva» on any row
   with status «Registrert». Myntos posts a balanced `BILAG` voucher using
   `2711`/`2700` (for deductible codes 81 and 83) so the MVA-melding picks up
   the import accurately.

### 2. Book proportional input VAT (mval § 8-2)

1. Select the tab «Forholdsmessig mva-fradrag».
2. Under «Forholdsmessig fradrag (mval. § 8-2)», fill in «Dato», «Bruttobeløp
   (NOK)», «Mva-sats» (25 %, 15 % or 12 %), «Fradragsprosent (%)»,
   «Kostnadskonto», «Motkonto», and «Tekst».
3. Press «Forhåndsvis bilag» to inspect the exact split in «Kontroller før
   bokføring».
4. Press «Bokfør bilag» to post the single balanced voucher.

### 3. MVA compensation, EU OSS/VOEC and fixed asset scope grouping

1. Select the tab «Mva-kompensasjon, OSS/VOEC og driftsmidler».
2. In «Mva-kompensasjon», choose «Termin» and press «Oppdater» or «Last ned
   kompensasjons-XML».
3. In «EU OSS og VOEC (B2C-salg)», choose «Kvartal» and press «Oppdater» or
   «Last ned OSS/VOEC-CSV».
4. In «Driftsmidler per næring og kommune», enter «Driftsmiddel-ID»,
   «Næringskode», «Næringsnavn», «Kommunenummer (4 sifre)», and «Kommunenavn»,
   then press «Lagre tilknytning».

### 4. Book a fishing settlement (11.11 % MVA) and record quantities

1. Select the tab «Fiskerioppgjør (11,11 %) og mengder».
2. In «Fiskerioppgjør (råfisklag og sildelaget)», enter «Oppgjørsdato»,
   «Salgslag / kjøper», «Sluttseddelnummer», «Fangstverdi eks. mva (NOK)»,
   «Mva-kode» (`32` for 11.11 %), «Inntektskonto», «Bankkonto», and optionally
   «Fangstmengde i kg (valgfritt)» and «Art / beskrivelse».
3. Add deductions using «Legg til trekk» (Lagavgift, Produktavgift,
   Mannskapslott, Annet trekk).
4. Press «Forhåndsvis oppgjør», verify the lines in «Kontroller fiskerioppgjør
   før bokføring», and press «Bokfør fiskerioppgjør».
5. Under «Driftsgren-mengder», attach additional quantities («Bilags-ID»,
   «Mengde», «Enhet», «Vare / beskrivelse», «Dimensjonsverdi-ID (valgfritt)»)
   and press «Registrer mengde».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Period lock refusal (`period_locked`) | The posting month is locked under Periodelås | Unlock the month under Periodelås or verify the date |
| `not_vat_registered` | Company was not VAT-registered on that date | Check VAT registration dates under Innstillinger for selskapet |
| «Kommunenummer må bestå av nøyaktig 4 sifre» | Kommune number is not 4 digits | Use a 4-digit Norwegian kommunenummer (e.g. `0301`) |
| «sum trekk … overstiger brutto fangstoppgjør» | Deductions exceed gross catch value incl. VAT | Double-check catch value and deduction amounts |

## Related

- [Record private use (uttak)](https://myntos.no/llms/help/vat/record-private-use-uttak.md)
- [Check VAT reconciliation and deviations](https://myntos.no/llms/help/vat/check-vat-reconciliation-and-deviations.md)
- API automation for agents: [myntos-utvidet](https://myntos.no/llms/skills/myntos-utvidet.md)
