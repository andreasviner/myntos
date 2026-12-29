---
title: Wind up an AS, run standalone year-end or migrate data
description: How a person tracks an aksjeselskap liquidation with the 6-week aksjeloven § 16-4 creditor notice countdown and protocol PDFs, checks standalone SAF-T year-end readiness, or bulk-imports products, parties, invoice start numbers and generic bilag ZIP archives on the page «Avvikling, selvstendig årsoppgjør og migrering».
pages: /avvikling/
skill: myntos-utvidet
---

# Wind up an AS, run standalone year-end or migrate data

The page «Avvikling, selvstendig årsoppgjør og migrering»
(`https://myntos.no/avvikling/`) collects three company-lifecycle workflows:

- **Avvikling av AS**: guided 8-step checklist under aksjeloven kapittel 16,
  with automatic 6-week (42-day) creditor notice countdown (§ 16-4), live status
  checks against Myntos filings, and downloadable board and general meeting
  dissolution protocol PDFs.
- **Selvstendig årsoppgjør (SAF-T)**: end-to-end checklist for running annual
  closing, skattemelding, årsregnskap (RR-0002), and RF-1086 from an imported
  SAF-T file.
- **Migrering og bytte**: bulk CSV imports for products and customers/suppliers,
  forward-only invoice series continuation, and a generic bilag ZIP matcher.

## They might ask

- «Vi skal avvikle aksjeselskapet vårt. Hva må vi gjøre steg for steg?»
- «Hvor lenge er kreditorvarselet ved oppløsning av AS, og har dere mal for generalforsamlingsprotokoll?»
- «Kan jeg bruke Myntos bare til årsoppgjøret med SAF-T fra et annet program?»
- «Hvordan importerer jeg produkter og kunder fra CSV, og fortsetter fakturanummeret mitt?»
- «Hvordan laster jeg opp en ZIP med bilag fra Fiken, Conta eller PowerOffice?»

## Before they start

- Role «Medlem», «Regnskapsfører», «Administrator» or «Eier» to update the liquidation case or run
  migrations. A «Leser» can inspect the checklists and download protocol PDFs.
- To actually end the books on the company's last day (for forhåndsfastsetting),
  also follow [End the books when the company is dissolved](https://myntos.no/llms/help/opening-balance-and-year-end/end-the-books-when-the-company-is-dissolved.md)
  on `/arsavslutning/` (requires «Regnskapsfører», «Administrator» or «Eier»).

## Steps

### 1. Track an AS liquidation and download protocol PDFs

1. Open `https://myntos.no/avvikling/` on the tab «Avvikling av AS».
2. Review the banner «Kreditorvarsel (aksjeloven § 16-4 · 6 uker)» and the list
   «Steg for steg ved oppløsning (aksjeloven kap. 16)». Steps already completed
   in Myntos (such as closed year, sent skattemelding, or confirmed RF-1086) are
   marked «Fullført (automatisk)».
3. In «Oppdater avviklingssak», fill in «Dato for oppløsningsvedtak» and «Dato
   for oppløsningsmelding til Brønnøysund» (Myntos automatically calculates the
   42-day creditor deadline), tick completed milestones under «Milepæler», add
   optional «Dato for slettemelding til Brønnøysund» and «Notater», and press
   «Lagre avviklingssak».
4. In «Protokoller for oppløsning (PDF)», fill in «Møtested», «Møteleder /
   styreleder», and «Medundertegner», then press «Last ned styrevedtak (PDF)» or
   «Last ned generalforsamlingsprotokoll (PDF)».

### 2. Check standalone SAF-T year-end readiness

1. Select the tab «Selvstendig årsoppgjør (SAF-T)».
2. Choose «Regnskapsår» and press «Oppdater status».
3. Follow each remaining item in «Status for selvstendig årsoppgjør» via its
   «Gå til steg» button (SAF-T import -> Inngående balanse -> Årsavslutning ->
   Skattemelding -> Årsregnskap -> RF-1086). For ENK, årsregnskap and RF-1086
   are automatically marked «Gjelder ikke».

### 3. Migrate products, parties, invoice start number, and bilag ZIP

1. Select the tab «Migrering og bytte».
2. **Products CSV**: in «Importer produkter fra CSV», pick «Produktfil (CSV)»,
   press «Forhåndsvis produkt-CSV» first, then «Importer produkter».
3. **Customers and suppliers CSV**: in «Importer kunder og leverandører fra
   CSV», select «Standard partstype», pick «Kunde-/leverandørfil (CSV)», press
   «Forhåndsvis parter-CSV», then «Importer parter».
4. **Invoice number series**: in «Startnummer for fakturaserien», choose
   «Nummerformat» («Årstall og løpenummer» or «Fortløpende nummer»), enter
   «Neste fakturanummer» (or «Neste løpenummer i …»), and press «Oppdater
   startnummer». The same setting is also under «Faktura» → «Innstillinger».
5. **Bilag ZIP**: in «Importer og match bilagsvedlegg (ZIP)», optionally enter
   «Tidligere program (valgfritt)», pick «Bilagsarkiv (ZIP)», press «Forhåndsvis
   bilags-ZIP», and then «Importer bilags-ZIP». Matched PDFs/images attach to
   their posted vouchers; unmatched files are kept safely in the append-only
   document archive.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «slettemelding til Brønnøysund kan ikke sendes før kreditorfristen …» | Deletion date is earlier than 6 weeks after Foretaksregisteret notice | Wait until the 42-day creditor notice period has expired |
| «kan ikke sette startnummer til …: fakturaserien kan ikke gå bakover» | Requested start number is lower than the current series or an issued invoice | Choose a number higher than the highest issued invoice |
| Row error «organisasjonsnummeret har feil kontrollsiffer» in CSV | Invalid 9-digit Norwegian orgnr on that row | Correct the orgnr in the CSV; valid rows still import cleanly |

## Related

- [End the books when the company is dissolved](https://myntos.no/llms/help/opening-balance-and-year-end/end-the-books-when-the-company-is-dissolved.md)
- [Bring your books over from SAF-T files](https://myntos.no/llms/help/opening-balance-and-year-end/bring-your-books-over-from-saf-t-files.md)
- API automation for agents: [myntos-utvidet](https://myntos.no/llms/skills/myntos-utvidet.md)
