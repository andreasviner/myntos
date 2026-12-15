---
title: Book customs declarations, proportional VAT and fishing settlements
description: How a person fetches monthly Tolletaten TVINN customs declaration summaries directly from Altinn, registers or imports XML/CSV/ZIP customs declarations (codes 81–85), splits proportional input VAT (mval § 8-2), exports MVA compensation XML and EU OSS/VOEC CSV, tags fixed assets by næring and kommune, and books fishing settlements (11.11% VAT code 32) and farming quantities on the page «Toll, forholdsmessig mva og fiskeri».
pages: /toll-og-mva/
skill: myntos-utvidet
---

# Book customs declarations, proportional VAT and fishing settlements

The page «Toll, forholdsmessig mva og fiskeri» (`https://myntos.no/toll-og-mva/`)
gathers four specialized VAT and primary-industry workflows that feed directly
into the ledger and the MVA-melding:

- **Tolldeklarasjon (81–85)**: pull monthly Tolletaten TVINN declaration
  summaries directly from Altinn, upload XML/CSV/ZIP files, or register import
  customs declarations manually, then book reverse-charge import VAT
  (merverdiavgiftsloven § 11-1).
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

- «Hvordan henter jeg deklarasjonsoversikten fra Tolletaten direkte fra Altinn?»
- «Hvordan fører jeg innførselsmva og tolldeklarasjon med kode 81?»
- «Jeg har delt virksomhet og skal bare trekke fra 60 % av mva på husleien.»
- «Hvordan henter jeg ut mva-kompensasjon eller EU OSS / VOEC-rapport?»
- «Hvordan fører jeg fangstoppgjør fra Råfisklaget med 11,11 % mva og lott?»
- «Kan jeg registrere antall liter melk, kg fisk eller dekar på bilag?»

## Before they start

- Role «Medlem», «Administrator» or «Eier» to fetch from Altinn, import,
  register, or book entries. A «Leser» can inspect Altinn readiness, tables,
  previews, and exports.
- To fetch monthly TVINN declaration summaries directly from Altinn, the company
  needs a 9-digit organisation number and an approved Altinn 3 systembruker
  covering Tolletaten's resource `deklarasjonsoversikt-altinn3` (configured on
  `/organisasjon/#altinn`; see
  [Set up Altinn system user](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md)).
  Without an Altinn connection, manual XML/CSV/ZIP upload and manual entry still
  work.
- The company must be VAT-registered on the booking date when posting codes
  81–85, deductible proportional VAT, or fishing VAT code 32.
- The month of the posting date must be open (not locked under Periodelås and
  in an open financial year).

## Steps

### 1. Fetch Tolletaten Deklarasjonsoversikt directly from Altinn

1. Open `https://myntos.no/toll-og-mva/` and select the tab «Tolldeklarasjon (81–85)».
2. Look at the card «Hent deklarasjonsoversikt fra Altinn (Tolletaten)»:
   - If the badge shows «Mangler tilkobling», press «Sett opp Altinn-tilkobling»
     to go to `/organisasjon/#altinn` and approve an Altinn 3 systembruker with
     access to `deklarasjonsoversikt-altinn3`.
   - If the badge shows «Mangler org.nr.», press «Gå til Innstillinger for
     selskapet» to add the company's 9-digit organisation number under
     `/organisasjon/#selskap`.
3. When the badge shows «Klar», choose «År» and «Standard mva-kode» (`81`–`85`,
   default `81`). To narrow to specific dates (up to 366 days per pull), open
   «Avansert» and fill in «Fra dato» and «Til dato».
4. Press «Forhåndsvis fra Altinn» first to inspect matched messages under
   «Kontrollerte meldinger fra Altinn» and the parsed import lines under
   «Forhåndsvisning av deklarasjoner» without saving anything. Export
   declarations (`utførsel`, badge «Utførsel (hoppet over)») and duplicates
   (badge «Duplikat») are skipped automatically.
5. Press «Hent og importer fra Altinn» to save new import declarations with
   status «Registrert». Nothing is posted to the general ledger automatically.
6. In «Registrerte tolldeklarasjoner», review each row and press «Bokfør
   innførselsmva» to post the balanced `BILAG` voucher using `2711`/`2700` (for
   deductible codes 81 and 83) so the MVA-melding picks up the import accurately.

### 2. Upload Tolletaten XML, CSV, or ZIP or enter manually

1. On the same tab «Tolldeklarasjon (81–85)», to upload a file downloaded from
   Altinn or Tolletaten, open «Importer fra Tolletaten (XML, CSV eller ZIP)»,
   choose «Tolletaten XML-, CSV- eller ZIP-fil» and «Standard mva-kode», press
   «Forhåndsvis fil» to review (export declarations are skipped automatically),
   and then press «Importer deklarasjoner».
2. To enter a single declaration manually, fill in «Registrer tolldeklarasjon»:
   «Deklarasjonsnummer», «Deklarasjonsdato», «Leverandør», «Valuta», «Tollverdi
   (NOK)», «Frakt og toll (NOK)», and «Mva-kode» (`81`–`85`), then press
   «Registrer tolldeklarasjon».
3. In «Registrerte tolldeklarasjoner», press «Bokfør innførselsmva» on any row
   with status «Registrert» to post it into the ledger.

### 3. Book proportional input VAT (mval § 8-2)

1. Select the tab «Forholdsmessig mva-fradrag».
2. Under «Forholdsmessig fradrag (mval. § 8-2)», fill in «Dato», «Bruttobeløp
   (NOK)», «Mva-sats» (25 %, 15 % or 12 %), «Fradragsprosent (%)»,
   «Kostnadskonto», «Motkonto», and «Tekst».
3. Press «Forhåndsvis bilag» to inspect the exact split in «Kontroller før
   bokføring».
4. Press «Bokfør bilag» to post the single balanced voucher.

### 4. MVA compensation, EU OSS/VOEC and fixed asset scope grouping

1. Select the tab «Mva-kompensasjon, OSS/VOEC og driftsmidler».
2. In «Mva-kompensasjon», choose «Termin» and press «Oppdater» or «Last ned
   kompensasjons-XML».
3. In «EU OSS og VOEC (B2C-salg)», choose «Kvartal» and press «Oppdater» or
   «Last ned OSS/VOEC-CSV».
4. In «Driftsmidler per næring og kommune», enter «Driftsmiddel-ID»,
   «Næringskode», «Næringsnavn», «Kommunenummer (4 sifre)», and «Kommunenavn»,
   then press «Lagre tilknytning».

### 5. Book a fishing settlement (11.11 % MVA) and record quantities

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
| «Mangler tilkobling» / «Sett opp Altinn-tilkobling» | The company lacks an approved Altinn 3 systembruker or its systembruker does not include `deklarasjonsoversikt-altinn3` | Click «Sett opp Altinn-tilkobling» (`/organisasjon/#altinn`) to create or update the systembruker, or upload XML/CSV/ZIP manually |
| «Meldingen inneholder bare PDF-vedlegg uten maskinlesbar XML- eller CSV-fil.» | Tolletaten sent only a PDF in that Altinn message | Click «Åpne i Altinn ↗» or «Åpne innboks i Altinn ↗» to inspect the message, or register the declaration manually under «Registrer tolldeklarasjon» |
| «Utførsel (hoppet over)» | The row is an export declaration (`utførsel`), which does not trigger import VAT | No action needed; only import declarations are registered for codes 81–85 |
| Period lock refusal (`period_locked`) | The posting month is locked under Periodelås | Unlock the month under Periodelås or verify the date |
| `not_vat_registered` | Company was not VAT-registered on that date | Check VAT registration dates under Innstillinger for selskapet |
| «Kommunenummer må bestå av nøyaktig 4 sifre» | Kommune number is not 4 digits | Use a 4-digit Norwegian kommunenummer (e.g. `0301`) |
| «sum trekk … overstiger brutto fangstoppgjør» | Deductions exceed gross catch value incl. VAT | Double-check catch value and deduction amounts |

## Related

- [Set up Altinn system user](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md)
- [Record private use (uttak)](https://myntos.no/llms/help/vat/record-private-use-uttak.md)
- [Check VAT reconciliation and deviations](https://myntos.no/llms/help/vat/check-vat-reconciliation-and-deviations.md)
- API automation for agents: [myntos-utvidet](https://myntos.no/llms/skills/myntos-utvidet.md)
