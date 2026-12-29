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
- «Skal toll og frakt være med når innførselsmva regnes ut?»
- «Hvorfor spør Myntos hvor mye av frakt og toll som er toll?»
- «Hvem skal ha betalt for tollen, speditøren eller Tolletaten?»
- «Jeg bokførte en tolldeklarasjon feil. Hvordan retter jeg den?»
- «Hvorfor står det at toll og frakt er uten leverandør?»
- «Jeg har delt virksomhet og skal bare trekke fra 60 % av mva på husleien.»
- «Hvordan henter jeg ut mva-kompensasjon eller EU OSS / VOEC-rapport?»
- «Hvordan fører jeg fangstoppgjør fra Råfisklaget med 11,11 % mva og lott?»
- «Kan jeg registrere antall liter melk, kg fisk eller dekar på bilag?»

## Before they start

- Role «Medlem», «Regnskapsfører», «Administrator» or «Eier» to fetch from Altinn, import,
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

## What the VAT is calculated from

Import VAT is calculated from **the value of the goods plus duty and other
import charges** (merverdiavgiftsloven § 4-11). Both figures are in the customs
declaration:

- **Rubrikk 46**, statistical value: goes in «Tollverdi (NOK)». Freight and
  insurance to Norway are normally in this figure already.
- **Rubrikk 47**, duty, excise duties and research levy: goes in «Toll og andre
  avgifter (NOK)».

A value of 3 000 kr and charges of 1 700 kr give a basis of 4 700 kr and
1 175 kr in VAT at 25 %. Freight is never added on top, or it would be counted
twice.

For art and antiques, dental products, goods that come back after a repair and
damaged goods, the law has its own rules. The person works out the basis
themselves and enters it in «Eget mva-grunnlag (NOK)». If the basis is zero,
for example after a free repair, there is no import VAT to book.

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
   «Forhåndsvisning av deklarasjoner» without saving anything. The column
   «Mva-grunnlag» shows how the basis is made up. Left out automatically:
   exports (badge «Utførsel (hoppet over)»), duplicates («Duplikat»),
   corrections from Tolletaten («Omberegning (hoppet over)»), and goods in a
   customs warehouse («Hoppet over»).
5. Press «Hent og importer fra Altinn» to save new import declarations with
   status «Registrert». Nothing is posted to the general ledger automatically.
6. Go on with "Check the basis and book" below.

### 2. Upload Tolletaten XML, CSV, or ZIP or enter manually

1. On the same tab «Tolldeklarasjon (81–85)», to upload a file downloaded from
   Altinn or Tolletaten, open «Importer fra Tolletaten (XML, CSV eller ZIP)»,
   choose «Tolletaten XML-, CSV- eller ZIP-fil» and «Standard mva-kode», press
   «Forhåndsvis fil» to review codes and basis, and then press «Importer
   deklarasjoner». A declaration that is listed once per invoice in the file is
   read once and never added up.
2. To enter a single declaration manually, fill in «Registrer tolldeklarasjon»:
   «Deklarasjonsnummer», «Deklarasjonsdato», «Leverandør», «Valuta», «Tollverdi
   (NOK)», «Toll og andre avgifter (NOK)», and «Mva-kode» (`81`–`85`). The sum
   is shown as «Mva-grunnlag» under the fields. Then press «Registrer
   tolldeklarasjon».
3. Open «Avansert: frakt og eget mva-grunnlag» only when freight is to be booked
   as a cost together with the declaration («Frakt (NOK)»), or when the law
   gives another basis («Eget mva-grunnlag (NOK)»).

### 3. Check the basis and book

1. In «Registrerte tolldeklarasjoner», look at «Mva-grunnlag» and
   «Innførselsmva» on each row. Press «Endre grunnlag» to correct the duty, the
   basis or the VAT code, then «Lagre grunnlag». This works until the
   declaration is booked.
2. If a row shows «Mangler svar», the declaration has freight and duty as one
   amount, and Myntos does not guess. Answer the question under the row: «Alt er
   toll og avgifter», «Alt er frakt», «Verdien er allerede hele grunnlaget», or
   enter the amount and press «Lagre beløpet». Rubrikk 47 in the declaration has
   the answer.
3. Press «Bokfør innførselsmva». If the declaration has duty or freight, Myntos
   asks whether it is already posted from the invoice from the forwarder or
   Tolletaten. «Ja, bokfør bare mva» posts only the VAT. «Nei, før kostnaden
   også» also posts the amount as a cost. Answering no when the invoice is in the
   books counts the cost twice.
4. After «Nei, før kostnaden også», Myntos asks who is to be paid. The answer
   posts the declaration:
   - Usually it is the forwarder who sent the invoice. Choose it under
     «Leverandør» and press «Bokfør». If it is not in the list, press «Ny
     leverandør», fill in the name, press «Lagre leverandør», and then «Bokfør».
   - «Tolletaten» when duty is paid straight to the state. Myntos adds it as a
     supplier the first time.
   - «Vet ikke ennå» when nobody knows. The amount then waits on account 2990,
     Annen kortsiktig gjeld. When the person knows, they reverse the voucher and
     book again with the right supplier, as below.

### 4. Correct a booked declaration

A posted voucher never changes. It is reversed, and the declaration is booked
again:

1. In «Registrerte tolldeklarasjoner», press «Reverser» on the booked
   declaration, write the reason in «Hvorfor reverseres det?» (at least 10
   characters), and press «Reverser bilaget». Both vouchers stay in the books,
   and the row says «Reversert», or «Mangler svar» when Myntos must ask about the
   duty first.
2. Press «Endre grunnlag» if the duty, the basis or the VAT code was wrong. If
   the row says «Mangler svar», answer the question under it.
3. Press «Bokfør innførselsmva» and answer the questions again.

Some declarations have a note under them. It is there when something is certainly
wrong:

- **«… står uten leverandør»**: duty and freight were posted to account 2400
  without saying who is owed, which Myntos did until December 2026. The account
  and the supplier list then disagree, also in SAF-T. Press «Reverser» in the
  note and book again with the right supplier. The reason is filled in already.
- The note may also say that **the VAT was calculated from the value alone**.
  Myntos cannot know whether any of the amount was duty, so it asks before the
  declaration is booked again. If it was, code 82 and 84 give more VAT to pay.
  With 81 and 83 the VAT is deducted at once, so only the basis changes.
- If **the MVA-melding for the period is already sent**, a new one is needed only
  when the basis or the code changes. The new one replaces the one before. See
  [Correct a VAT return already sent](https://myntos.no/llms/help/vat/correct-a-vat-return-already-sent.md).
- If **the month is locked**, press «Åpne Periodelås» and unlock it first. If
  **the year is closed**, press «Åpne manuelt bilag» and move the amount this
  year: debit account 2400 without a supplier, credit account 2400 with the one
  who is owed.

### 5. Book proportional input VAT (mval § 8-2)

1. Select the tab «Forholdsmessig mva-fradrag».
2. Under «Forholdsmessig fradrag (mval. § 8-2)», fill in «Dato», «Bruttobeløp
   (NOK)», «Mva-sats» (25 %, 15 % or 12 %), «Fradragsprosent (%)»,
   «Kostnadskonto», «Motkonto», and «Tekst».
3. If «Motkonto» (or «Kostnadskonto») is `2400`, pick the supplier under
   «Leverandør» (or press «Ny leverandør» to add one). If nobody knows yet,
   press «Bruk konto 2990 inntil videre» so the amount waits on account 2990
   instead of crediting 2400 without a supplier.
4. Press «Forhåndsvis bilag» to inspect the exact split in «Kontroller før
   bokføring».
5. Press «Bokfør bilag» to post the single balanced voucher.

### 6. MVA compensation, EU OSS/VOEC and fixed asset scope grouping

1. Select the tab «Mva-kompensasjon, OSS/VOEC og driftsmidler».
2. In «Mva-kompensasjon», choose «Termin» and press «Oppdater» or «Last ned
   kompensasjons-XML».
3. In «EU OSS og VOEC (B2C-salg)», choose «Kvartal» and press «Oppdater» or
   «Last ned OSS/VOEC-CSV».
4. In «Driftsmidler per næring og kommune», enter «Driftsmiddel-ID»,
   «Næringskode», «Næringsnavn», «Kommunenummer (4 sifre)», and «Kommunenavn»,
   then press «Lagre tilknytning».

### 7. Book a fishing settlement (11.11 % MVA) and record quantities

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
| «Mangler svar» on a row | Freight and duty are one amount, so the VAT basis is unknown (`customs_basis_unclear`) | Answer the question under the row with the figure from rubrikk 47 |
| «Omberegning (hoppet over)» | Tolletaten corrected an earlier declaration. The row holds differences, not a new import | Correct the VAT in the period of the original declaration |
| «midlertidig innførsel: satt til kode 85» or «gjeninnførsel: satt til kode 85» | These are usually without VAT, so Myntos chose the zero code | Check it, and change it with «Endre grunnlag» if VAT is due |
| «selskapet var ikke mva-registrert på datoen» | VAT was paid to Tolletaten at the border | Nothing to book under codes 81–85 |
| «Velg hvem som skal ha betalt, eller trykk «Vet ikke ennå».» | «Bokfør» was pressed without a supplier | Choose one, or press «Vet ikke ennå» |
| «Skriv hvorfor bilaget reverseres» | The reason is shorter than 10 characters | Write a short reason, for example «Feil speditør på bilaget» |
| Period lock refusal (`period_locked`) | The posting month is locked under Periodelås | Unlock the month under Periodelås or verify the date |
| `not_vat_registered` | Company was not VAT-registered on that date | Check VAT registration dates under Innstillinger for selskapet |
| «Kommunenummer må bestå av nøyaktig 4 sifre» | Kommune number is not 4 digits | Use a 4-digit Norwegian kommunenummer (e.g. `0301`) |
| «sum trekk … overstiger brutto fangstoppgjør» | Deductions exceed gross catch value incl. VAT | Double-check catch value and deduction amounts |

## Related

- [Set up Altinn system user](https://myntos.no/llms/help/shareholders/set-up-altinn-system-user.md)
- [Record private use (uttak)](https://myntos.no/llms/help/vat/record-private-use-uttak.md)
- [Check VAT reconciliation and deviations](https://myntos.no/llms/help/vat/check-vat-reconciliation-and-deviations.md)
- API automation for agents: [myntos-utvidet](https://myntos.no/llms/skills/myntos-utvidet.md)
