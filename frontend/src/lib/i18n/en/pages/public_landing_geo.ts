/**
 * English translation bundle for `/gratis-regnskapsprogram/` and `/regnskapsprogram/*`.
 */

import type { TranslationBundle } from '../../types';
import { PUBLIC_SHARED_EXACT } from "./public_shared";
import { GEO_DATE_PATTERNS, KR_AMOUNT_PATTERN , COMPARE_LINK_PATTERNS } from './public_helpers';

const EXACT: Record<string, string> = {
  ...PUBLIC_SHARED_EXACT,
  // ===========================================================================
  // /gratis-regnskapsprogram/: Overview of free accounting programs in Norway
  // ===========================================================================
  'Beste gratis regnskapsprogram i Norge (2026) | Myntos':
    'Best free accounting software in Norway (2026) | Myntos',
  'Oppdatert 14. desember 2026': 'Updated 14 December 2026',
  'Beste gratis regnskapsprogram i Norge (2026)': 'Best free accounting software in Norway (2026)',
  'De fleste norske regnskapsprogrammer tilbyr bare en kort prøveperiode før abonnementet løper. Likevel finnes det noen få alternativer som faktisk er gratis å bruke over tid. Her er en ærlig oversikt over forskjellene, hva som er inkludert, og hva som mangler, også i Myntos.':
    'Most Norwegian accounting programs only offer a short free trial before a subscription starts. Still, a handful of alternatives are genuinely free over time. Here is an honest overview of the differences, what is included, and what is missing, including in Myntos.',
  'Leter du etter et': 'If you are looking for a',
  'helt gratis norsk regnskapsprogram uten tidsbegrensning':
    'completely free Norwegian accounting program with no time limit',
  ', står valget i 2026 først og fremst mellom':
    ', the main choices in 2026 are',
  '(0 kr for alltid for AS og ENK, inkludert lønn, mva, skattemelding, RF-1086, årsregnskap og offentlig kildekode), søsterprogrammet':
    '(NOK 0 forever for AS and ENK, including payroll, VAT, tax returns, RF-1086, annual accounts, and public source code), its sister program',
  '(0 kr, 100 % manuelt uten KI) og': '(NOK 0, 100% manual without AI) and',
  '(0 kr i grunnpakke for mindre foretak, men uten lønn og ENK-skattemelding). I tillegg har':
    '(NOK 0 base plan for smaller businesses, but without payroll and ENK tax returns). In addition,',
  'gratis manuell kjerne for inntil 2 selskaper med stykkpris (2–10 kr) på KI-bilag, faktura på e-post og SAF-T-eksport, mens':
    'offers a free manual core for up to 2 companies with per-use fees (NOK 2–10) for AI receipts, email invoicing, and SAF-T export, while',
  'Excel / LibreOffice': 'Excel / LibreOffice',
  'er lovlig for enkle ENK med under 600 bilag i året.':
    'is legal for simple ENK businesses with fewer than 600 vouchers a year.',
  'Alle alternativene side om side': 'All alternatives side by side',
  'Tabellen skiller mellom fullverdige regnskapsprogrammer som leverer til Altinn og Skatteetaten, betaversjoner, rene fakturaprogrammer, betalte programmer med prøveperiode og regneark.':
    'The table separates full accounting programs that file to Altinn and Skatteetaten from beta versions, invoice-only tools, paid software with trials, and spreadsheets.',
  'Oversikt over gratis regnskapsprogrammer i Norge i 2026':
    'Overview of free accounting programs in Norway in 2026',
  Program: 'Program',
  Prismodell: 'Pricing model',
  'Hva som er inkludert': 'What is included',
  Begrensninger: 'Limitations',
  'Passer best for': 'Best suited for',
  'Permanent gratis regnskapsprogram': 'Permanently free accounting program',
  'Se prisene i Myntos →': 'See Myntos pricing →',
  '0 kr for alltid for hele kjerneregnskapet (inkludert Peppol EHF, camt.053/OCR/pain.001 og KI «Lite»). Valgfrie planer fra 49 kr/mnd eks. mva gir større KI-modeller og direkte PSD2-bankkobling.':
    'NOK 0 forever for the full core accounting program (including Peppol EHF, camt.053/OCR/pain.001, and "Lite" AI). Optional plans from NOK 49/mo excl. VAT add larger AI models and live PSD2 bank integration.',
  'Dobbel bokføring, bilagsarkiv, faktura og EHF over Peppol (0 kr), lønn med a-melding, timelister, reiseregning, mva-melding, skattemelding (AS og ENK), RF-1086, årsregnskap (RR-0002), direkte PSD2-bankkobling (betalte planer), SAF-T og offentlig kildekode.':
    'Double-entry bookkeeping, receipt archive, invoicing and EHF over Peppol (NOK 0), payroll with A-melding, timesheets, travel expenses, VAT return, tax return (AS and ENK), RF-1086, annual accounts (RR-0002), live PSD2 bank integration (paid plans), SAF-T, and public source code.',
  'Direkte PSD2-bankkobling (ZTL Payment) krever en valgfri betalt plan fra 49 kr/mnd eks. mva (filbasert camt.053/OCR/pain.001 er alltid 0 kr). Privat B2C eFaktura og AvtaleGiro er planlagt tidlig i 2027, og fysisk brevpost i løpet av 2027.':
    'Live PSD2 bank integration (ZTL Payment) requires an optional paid plan from NOK 49/mo excl. VAT (file-based camt.053/OCR/pain.001 is always NOK 0). Consumer B2C eFaktura and AvtaleGiro are planned for early 2027, and physical postal mail in 2027.',
  'AS, ENK, holdingselskaper og regnskapsførere som vil ha fullt regnskap, lønn og årsoppgjør til 0 kr, med innebygd KI i EØS og åpent API.':
    'AS, ENK, holding companies, and accountants wanting full bookkeeping, payroll, and year-end filings for NOK 0, with built-in EEA AI and an open API.',
  'Permanent gratis (uten KI)': 'Permanently free (no AI)',
  'Flytte mellom Kronel og Myntos →': 'Switch between Kronel and Myntos →',
  '0 kr for alltid, uten abonnement, KI-tillegg eller åpent API (søsterprogrammet til Myntos fra samme utviklere).':
    'NOK 0 forever, with no subscription, AI add-ons, or open API (Myntos’s sister program from the same developers).',
  'Manuelt norsk regnskapsprogram for AS og ENK med bilag, faktura, mva-melding, skattemelding, årsoppgjør og fri flytting til/fra Myntos med regnskapsdump (ZIP).':
    'Manual Norwegian accounting program for AS and ENK with receipts, invoicing, VAT return, tax return, annual accounts, and free portability to/from Myntos via accounting dump (ZIP).',
  '100 % manuelt uten KI-bilagstolkning, uten åpent API og uten direkte bankkobling.':
    '100% manual with no AI receipt reading, no open API, and no direct bank connection.',
  'Deg som vil føre regnskapet selv til 0 kr i et rolig, tradisjonelt program helt uten kunstig intelligens.':
    'Anyone who wants to keep their own books for NOK 0 in a calm, traditional program completely without AI.',
  'Permanent gratis grunnpakke': 'Permanently free base plan',
  'Sammenlign Myntos og Gratisregnskap.no →': 'Compare Myntos and Gratisregnskap.no →',
  '0 kr i grunnpakke. Stykkpris på B2C eFaktura, AvtaleGiro og Digipost (5 kr/stk) og brevpost (12 kr/stk).':
    'NOK 0 base plan. Per-item fees for B2C eFaktura, AvtaleGiro, and Digipost (NOK 5/item) and postal mail (NOK 12/item).',
  'Skybasert bokføring, mva-melding, skattemelding for AS, årsregnskap (RR-0002), aksjonærregisteroppgave (RF-1086), Peppol EHF, kundestøtte på telefon og e-post, norsk datasenter.':
    'Cloud bookkeeping, VAT return, AS tax return, annual accounts (RR-0002), shareholder register return (RF-1086), Peppol EHF, phone and email support, Norwegian data centre.',
  'Mangler foreløpig lønn, timeføring, nettbutikkintegrasjoner, skattemelding for ENK og åpen bankkobling (ISO 20022). Lukket kildekode.':
    'Currently lacks payroll, time tracking, webshop integrations, ENK tax return, and Open Banking (ISO 20022). Closed source.',
  'Mindre AS uten ansatte som ønsker 0 kr i månedspris sammen med B2C eFaktura/brevpost og telefonsupport.':
    'Small AS companies without employees wanting NOK 0 monthly pricing along with B2C eFaktura/postal mail and phone support.',
  'Gratis kjerne + betaling per bruk': 'Free core + pay-per-use',
  'Sammenlign Myntos og Regnio →': 'Compare Myntos and Regnio →',
  '0 kr/mnd for manuelt kjerneregnskap (inntil 2 selskaper) pluss 30 kr i startkreditt. Betal per bruk for KI-bilag (2,50 kr/bilag), KI-bankavstemming (5 kr), faktura på e-post (2 kr), SAF-T-eksport (10 kr/fil) og selskap nr. 3+ (10 kr engangs).':
    'NOK 0/mo for manual core accounting (up to 2 companies) plus NOK 30 starter credit. Pay per use for AI receipts (NOK 2.50/voucher), AI bank reconciliation (NOK 5), email invoices (NOK 2), SAF-T export (NOK 10/file), and company #3+ (NOK 10 one-time).',
  'Norsk kontoplan (NS 4102), manuell bokføring, PDF-faktura, bankavstemming, mva-oppstilling, lønn og årsoppgjør for AS og ENK, pluss egen klinikkmodul (Regnio Helse).':
    'Norwegian chart of accounts (NS 4102), manual bookkeeping, PDF invoicing, bank reconciliation, VAT summary, payroll, and year-end for AS and ENK, plus a clinic module (Regnio Helse).',
  'KI-bilagstolkning, e-postutsendelse av faktura, SAF-T-eksport og flere enn 2 selskaper koster kreditter per bruk. Lukket kildekode.':
    'AI receipt reading, emailing invoices, SAF-T export, and more than 2 companies cost per-use credits. Closed source.',
  'Klinikker og helseaktører som ønsker Regnio Helse (timebestilling og Helfo), eller små foretak som fører alt manuelt uten KI og uten SAF-T-eksport.':
    'Clinics and healthcare providers wanting Regnio Helse (booking and Helfo), or small businesses doing everything manually without AI and without SAF-T exports.',
  'Debet Faktura / INV24': 'Debet Faktura / INV24',
  'Gratis fakturaprogram': 'Free invoicing tool',
  'Gratis grunnversjon for enkel fakturering; betalte oppgraderinger for flere funksjoner.':
    'Free basic tier for simple invoicing; paid upgrades for additional features.',
  'Opprette og sende enkle PDF-fakturaer, kundeoversikt og grunnleggende fakturahistorikk.':
    'Create and send simple PDF invoices, customer lists, and basic invoice history.',
  'Ikke fullverdige regnskapsprogrammer: dekker ikke dobbel bokføring, mva-melding, a-melding, SAF-T eller skattemelding til Altinn.':
    'Not full accounting programs: do not cover double-entry bookkeeping, VAT returns, A-melding, SAF-T, or tax returns to Altinn.',
  'Svært små virksomheter som bare trenger å sende noen få fakturaer og fører resten av regnskapet et annet sted.':
    'Very small businesses that only need to send a few invoices and keep the rest of their books elsewhere.',
  'Fiken, Tripletex, Conta og Visma eAccounting':
    'Fiken, Tripletex, Conta, and Visma eAccounting',
  'Betalte programmer med prøveperiode': 'Paid programs with free trial',
  'Sammenlign prisene side om side →': 'Compare prices side by side →',
  'Typisk 14–30 dagers gratis prøveperiode (Visma eAccounting har gratis ren fakturapakke første 12 mnd). Deretter ca. 159–279 kr/mnd eks. mva pluss tillegg for bank, lønn og årsoppgjør (990–1 590 kr/år).':
    'Typically 14–30 day free trial (Visma eAccounting offers an invoice-only plan free for the first 12 months). Thereafter approx. NOK 159–279/mo excl. VAT plus add-ons for bank, payroll, and year-end (NOK 990–1,590/yr).',
  'Komplett regnskap med direkte bankintegrasjon, egne mobilapper, etablert partnerøkosystem og betalt årsoppgjør for AS og ENK.':
    'Full accounting with direct bank integration, native mobile apps, an established partner ecosystem, and paid year-end filings for AS and ENK.',
  'Ikke gratis etter prøveperioden. Totalkostnaden for et lite AS med bank og årsoppgjør havner typisk på 4 000–6 500 kr i året eks. mva.':
    'Not free after the trial. Total cost for a small AS with bank integration and year-end typically runs NOK 4,000–6,500 per year excl. VAT.',
  'Bedrifter som prioriterer B2C eFaktura, egen mobilapp i appbutikkene eller bransjespesifikke partnerintegrasjoner over 0 kr i pris.':
    'Businesses prioritising B2C eFaktura, a dedicated mobile app in the app stores, or industry-specific partner integrations over NOK 0 pricing.',
  'Excel eller LibreOffice Calc': 'Excel or LibreOffice Calc',
  'Regneark (manuelt)': 'Spreadsheet (manual)',
  '0 kr (LibreOffice) eller inkludert i eksisterende Microsoft 365-lisens.':
    'NOK 0 (LibreOffice) or included with an existing Microsoft 365 licence.',
  'Lovlig bokføring i Norge for foretak med færre enn 600 bilag i året (bokføringsforskriften § 7-1), så lenge bokføringsreglene følges.':
    'Legal bookkeeping in Norway for enterprises with fewer than 600 vouchers a year (Bookkeeping Regulations § 7-1), provided bookkeeping rules are followed.',
  'Ingen automatisk dobbel bokføring, ingen EHF, ingen SAF-T-eksport og ingen direkte innlevering til Altinn. AS kan ikke levere skattemelding eller RF-1086 uten et sluttbrukersystem.':
    'No automatic double-entry bookkeeping, no EHF, no SAF-T export, and no direct Altinn filing. AS companies cannot file tax returns or RF-1086 without an accounting system.',
  'Enkle enkeltpersonforetak (ENK) med svært få bilag i året som kan regnskapsreglene godt selv.':
    'Simple sole proprietorships (ENK) with very few annual vouchers whose owners know Norwegian accounting rules well.',
  'Velg riktig etter selskapsform': 'Choose by company type',
  'Gratis regnskapsprogram for AS': 'Free accounting software for AS',
  'Aksjeselskaper må levere skattemelding, RF-1086 og årsregnskap (RR-0002) fra et sluttbrukersystem. Alt er 0 kr i Myntos, inkludert lønn og a-melding.':
    'Limited companies (AS) must submit tax returns, RF-1086, and annual accounts (RR-0002) through an accounting system. Everything is NOK 0 in Myntos, including payroll and A-melding.',
  'Les om regnskap for AS →': 'Read about accounting for AS →',
  'Regnskap og årsoppgjør for AS →': 'Accounting and year-end for AS →',
  'Gratis regnskapsprogram for ENK': 'Free accounting software for ENK',
  'Enkeltpersonforetak får dobbel bokføring, bilag, faktura med EHF, kjørebok, mva-melding og næringsspesifikasjon rett til Skatteetaten for 0 kr.':
    'Sole proprietorships (ENK) get double-entry bookkeeping, receipts, EHF invoicing, mileage log, VAT returns, and business specification straight to Skatteetaten for NOK 0.',
  'Les om regnskap for ENK →': 'Read about accounting for ENK →',
  'Regnskap for ENK og enkeltmannsforetak →': 'Accounting for sole proprietorships (ENK) →',
  'Gratis regnskapsprogram for holdingselskap': 'Free accounting software for holding companies',
  'Et holdingselskap med få bilag i året burde ikke betale 4 000–6 000 kr i programvare. Myntos støtter fritaksmetoden, verdipapirer, RF-1086 og RR-0002 til 0 kr.':
    'A holding company with a handful of vouchers a year should not pay NOK 4,000–6,000 for software. Myntos supports the participation exemption, securities, RF-1086, and RR-0002 for NOK 0.',
  'Les om regnskap for holding →': 'Read about accounting for holding companies →',
  'Regnskap for holding- og investeringsselskap →': 'Accounting for holding & investment companies →',
  'Fem ting du bør sjekke før du velger': 'Five things to check before choosing',
  'Permanent gratis, betaperiode eller prøveperiode?':
    'Permanently free, beta period, or free trial?',
  'Mange søketreff på «gratis regnskapsprogram» viser egentlig 14 eller 30 dagers prøveperiode, eller gratis bruk i en betafase før betalte abonnementer innføres. Sjekk om 0 kr gjelder uten tidsgrense og uten bilagsgrense.':
    'Many search results for "free accounting software" are actually 14- or 30-day trials, or free only during a beta phase before paid plans launch. Check whether NOK 0 applies with no time limit and no voucher cap.',
  'Er mva-melding, skattemelding og årsoppgjør inkludert?':
    'Are VAT return, tax return, and year-end included?',
  'For aksjeselskaper (AS) er det lovpålagt å levere skattemelding, aksjonærregisteroppgave (RF-1086) og årsregnskap (RR-0002) via et sluttbrukersystem. Flere programmer som er rimelige i måneden tar 990 til 1 590 kr ekstra for selve årsoppgjøret.':
    'Norwegian limited companies (AS) are legally required to file tax returns, RF-1086, and annual accounts (RR-0002) via an accounting system. Several low-monthly-fee tools charge NOK 990–1,590 extra for year-end filing.',
  'Støtter programmet selskapsformen din (AS vs. ENK)?':
    'Does the program support your company type (AS vs. ENK)?',
  'Kravene til et AS er langt strengere enn til et ENK: du må ha aksjeeierbok, RF-1086, årsregnskap med noter og ofte lønn med a-melding. Kontroller at gratisløsningen dekker hele årssyklusen for akkurat din selskapsform.':
    'Requirements for an AS are much stricter than for an ENK: you need a shareholder register, RF-1086, annual accounts with notes, and often payroll with A-melding. Verify that the free option covers your full annual cycle.',
  'Skjulte stykkpriser på EHF, KID, lønn og bank':
    'Hidden per-item fees on EHF, KID, payroll, and bank',
  'Fra 1. januar 2027 strammes kravene til elektronisk fakturering (EHF) mellom bedrifter inn, og de fleste trenger KID på fakturaen eller lønn etter hvert. Sjekk stykkprisen på EHF, og om du trenger automatisk bankkobling eller klarer deg med kontoutskrift som camt.053-fil.':
    'From 1 January 2027 rules for B2B e-invoicing (EHF) tighten, and most businesses eventually need KID or payroll. Check per-invoice EHF fees and whether you need automatic bank feeds or are fine uploading camt.053 statements.',
  'Kan du ta med deg alt ut igjen med SAF-T?': 'Can you take all your data out with SAF-T?',
  'Et seriøst norsk regnskapsprogram skal gi deg gyldig SAF-T-eksport (v1.30/v1.40) og hele bilagsarkivet når du vil, uten å kreve betaling for å eksportere egne data. Da er det trygt å prøve, fordi du aldri er låst inne.':
    'A serious Norwegian accounting program must provide valid SAF-T export (v1.30/v1.40) and your full receipt archive whenever you want, without charging to export your own data. That makes trying safe because you are never locked in.',
  'Dypere sammenligninger': 'Detailed comparisons',
  'Vil du se regnestykket for ditt selskap opp mot et konkret regnskapsprogram?':
    'Want to see the annual cost for your company compared against a specific accounting program?',
  'Vanlige spørsmål om gratis regnskapsprogrammer':
    'Frequently asked questions about free accounting software',
  'Hvilket gratis regnskapsprogram er best i Norge i 2026?':
    'Which free accounting program is best in Norway in 2026?',
  'Det beste gratis regnskapsprogrammet avhenger av hva selskapet trenger. For de fleste AS, ENK og holdingselskaper gir Myntos mest inkludert til 0 kr for alltid: ubegrenset antall selskaper, bilag og brukere, lønn og a-melding, 100 % gratis Peppol EHF (sending og mottak), gratis KI «Lite» i Norge/EØS, gratis SAF-T-eksport, offentlig kildekode og direkte innlevering til Altinn (mva, skattemelding for AS og ENK, RF-1086 og årsregnskap). Vil du føre 100 % manuelt uten KI, er søsterprogrammet Kronel også 0 kr for alltid. Trenger et lite AS uten ansatte telefonsupport eller B2C eFaktura/brevpost, er Gratisregnskap.no et godt alternativ, mens klinikker med Helfo-behov kan vurdere Regnio (0 kr i manuell kjerne, 2–10 kr per bruk for KI, e-postfaktura og SAF-T).':
    'The best free accounting program depends on what your company needs. For most AS, ENK, and holding companies, Myntos includes the most for NOK 0 forever: unlimited companies, vouchers, and users, payroll and A-melding, 100% free Peppol EHF (sending and receiving), free "Lite" AI in Norway/EEA, free SAF-T export, public source code, and direct Altinn filings (VAT, AS and ENK tax returns, RF-1086, and annual accounts). If you want 100% manual bookkeeping without AI, sister program Kronel is also NOK 0 forever. Small AS companies without employees needing phone support or B2C eFaktura/postal mail can look at Gratisregnskap.no, while clinics with Helfo needs may consider Regnio (NOK 0 manual core, NOK 2–10 per use for AI, email invoices, and SAF-T).',
  'Hvilke gratis regnskapsprogrammer finnes i Norge i 2026?':
    'What free accounting programs exist in Norway in 2026?',
  'De viktigste alternativene i Norge i 2026 er Myntos (permanent 0 kr for AS og ENK med bokføring, faktura/EHF, lønn, mva, skattemelding, RF-1086, årsregnskap, gratis KI «Lite», gratis SAF-T og offentlig kildekode), søsterprogrammet Kronel (permanent 0 kr, 100 % manuelt uten KI), Gratisregnskap.no (0 kr i grunnpakke for mindre foretak, uten lønn og ENK-skattemelding) og Regnio (0 kr i manuell kjerne for inntil 2 selskaper, med 2–10 kr per bruk for KI-bilag, e-postfaktura og SAF-T). I tillegg finnes rene gratis fakturaprogrammer som Debet Faktura og INV24, samt manuell føring i Excel eller LibreOffice for små foretak med under 600 bilag i året.':
    'The main options in Norway in 2026 are Myntos (permanently NOK 0 for AS and ENK with bookkeeping, EHF invoicing, payroll, VAT, tax returns, RF-1086, annual accounts, free "Lite" AI, free SAF-T, and public source code), its sister program Kronel (permanently NOK 0, 100% manual without AI), Gratisregnskap.no (NOK 0 base plan for smaller businesses, without payroll and ENK tax returns), and Regnio (NOK 0 manual core for up to 2 companies, with NOK 2–10 per use for AI receipts, email invoices, and SAF-T). There are also free invoice-only tools such as Debet Faktura and INV24, plus manual spreadsheets in Excel or LibreOffice for small businesses with under 600 vouchers a year.',
  'Er det lov å bruke et gratis regnskapsprogram eller Excel i Norge?':
    'Is it legal to use a free accounting program or Excel in Norway?',
  'Ja. Norsk bokføringslov stiller krav til hva som bokføres, dokumentasjon (bilag i fem år), sporbarhet og rapportering, ikke til at programvaren må koste penger. For små foretak med færre enn 600 bilag i året er regneark (Excel/LibreOffice) fortsatt lovlig etter bokføringsforskriften § 7-1, men aksjeselskaper må likevel bruke et godkjent sluttbrukersystem for å levere skattemelding og aksjonærregisteroppgave (RF-1086) til Skatteetaten.':
    'Yes. The Norwegian Bookkeeping Act regulates what must be recorded, documentation (five-year retention), traceability, and reporting, not whether the software costs money. For enterprises with fewer than 600 vouchers per year, spreadsheets (Excel/LibreOffice) remain legal under Bookkeeping Regulations § 7-1, though AS companies still need an accounting system to submit tax returns and RF-1086 to Skatteetaten.',
  'Hva er forskjellen på et gratis regnskapsprogram og et gratis fakturaprogram?':
    'What is the difference between a free accounting program and a free invoicing tool?',
  'Et gratis fakturaprogram (som Debet Faktura eller INV24) lar deg lage og sende fakturaer, men gjør ikke selve regnskapet. Et fullverdig norsk regnskapsprogram som Myntos håndterer dobbel bokføring etter NS 4102, bilagsarkiv, inngående og utgående mva, bankavstemming, resultat, balanse, SAF-T-eksport og direkte innlevering til Altinn og Skatteetaten.':
    'A free invoicing tool (like Debet Faktura or INV24) lets you create and send invoices, but does not do bookkeeping. A full Norwegian accounting program like Myntos handles double-entry bookkeeping under NS 4102, a receipt archive, input and output VAT, bank reconciliation, income statement, balance sheet, SAF-T export, and direct filing to Altinn and Skatteetaten.',
  'Kan et aksjeselskap (AS) bruke et gratis regnskapsprogram?':
    'Can a limited company (AS) use a free accounting program?',
  'Ja, så lenge programmet støtter alle de lovpålagte innleveringene for AS. I Myntos er hele årshjulet for et AS inkludert til 0 kr: løpende bokføring, faktura med EHF og KID, lønn og a-melding (A02/A03/A07), mva-melding, aksjeeierbok med aksjonærregisteroppgave (RF-1086), skattemelding med næringsspesifikasjon og årsregnskap (RR-0002) til Regnskapsregisteret.':
    'Yes, as long as the program supports all statutory filings for an AS. In Myntos the entire annual cycle for an AS is included for NOK 0: ongoing bookkeeping, invoicing with EHF and KID, payroll and A-melding (A02/A03/A07), VAT return, shareholder register with RF-1086, tax return with business specification, and annual accounts (RR-0002) to Regnskapsregisteret.',
  'Hva pleier å koste ekstra i «gratis» regnskapsprogrammer?':
    'What usually costs extra in "free" accounting programs?',
  'Vanlige tilleggskostnader i markedet er årsoppgjør og skattemelding (ofte 990–1 590 kr/år hos betalte leverandører), stykkpris på EHF, B2C eFaktura eller brevpost, lønnsmodul per ansatt, samt betalte KI-kreditter eller abonnement etter en betaperiode. I Myntos er hele kjerneregnskapet, lønn, filbasert bankavstemming (camt.053/OCR/pain.001), sending og mottak av EHF over Peppol og alle offentlige innleveringer 0 kr for alltid; valgfrie planer (fra 49 kr/mnd eks. mva) gir større KI-modeller og direkte PSD2-bankkobling.':
    'Common extra charges in the market are year-end and tax returns (often NOK 990–1,590/yr with paid vendors), per-item fees on EHF, B2C eFaktura or postal mail, per-employee payroll fees, and paid AI credits or subscriptions after a beta period. In Myntos the full core accounting program, payroll, file-based bank reconciliation (camt.053/OCR/pain.001), sending and receiving EHF over Peppol, and all statutory filings are NOK 0 forever; optional plans (from NOK 49/mo excl. VAT) add larger AI models and live PSD2 bank integration.',
  'Hvordan kan Myntos være 0 kr for alltid uten å selge data?':
    'How can Myntos be NOK 0 forever without selling data?',
  'Myntos selger ikke data, viser ingen annonser inne i regnskapet og trener ikke KI-modeller på bøkene dine. Løpende driftskostnader for valgfrie store KI-modeller og høye integrasjonsvolumer dekkes av bedrifter som frivillig velger en KI-plan (fra 49 kr/mnd eks. mva). Kildekoden er offentlig under Elastic License 2.0, slik at du også kan ettergå programmet eller drifte det selv uten avtale med oss.':
    'Myntos does not sell data, shows no ads inside the accounting app, and never trains AI models on your books. Running costs for optional large AI models and high integration volumes are covered by companies that voluntarily choose an AI plan (from NOK 49/mo excl. VAT). The source code is public under Elastic License 2.0, so you can also inspect or self-host it with no agreement with us.',
  'Hva mangler Myntos sammenlignet med betalte programmer som Fiken og Tripletex?':
    'What does Myntos lack compared with paid programs like Fiken and Tripletex?',
  'Myntos dekker i dag både filbasert bankavstemming (camt.053/pain.001 til 0 kr), direkte PSD2-bankkobling mot 90 norske banker på betalte planer (fra 49 kr/mnd eks. mva) og direkte nettbutikk-, betalings- og kassasystemkoblinger (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og signert webhook) til 0 kr. Det Fiken og Tripletex har som Myntos ikke har i dag, er privat B2C eFaktura og AvtaleGiro (begge planlagt tidlig i 2027), fysisk brevpost (planlagt i løpet av 2027), egen mobilapp i appbutikkene og et bredere utvalg bransjespesifikke partnerintegrasjoner.':
    'Myntos covers file-based bank reconciliation (camt.053/pain.001 at NOK 0), live PSD2 bank integration across 90 Norwegian banks on paid plans (from NOK 49/mo excl. VAT), and direct webshop, payment, and POS connectors (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, and signed webhooks) at NOK 0. What Fiken and Tripletex offer that Myntos does not today is consumer B2C eFaktura and AvtaleGiro (both planned early 2027), physical postal mail (planned in 2027), a public app-store mobile app, and a wider range of industry-specific partner integrations.',
  'Priser, lovkrav og funksjonsoversikter er kontrollert mot kildene under per 14. desember 2026. Leverandørenes priser endrer seg over tid, så sjekk alltid deres egne prissider før du velger.':
    'Prices, legal requirements, and feature lists were verified against the sources below as of 14 December 2026. Vendor prices change over time, so always check their own pricing pages before choosing.',
  'Lovdata: Bokføringsforskriften § 7-1 (regneark ved under 600 bilag)':
    'Lovdata: Bookkeeping Regulations § 7-1 (spreadsheets under 600 vouchers)',
  'Skatteetaten: Aksjonærregisteroppgaven (RF-1086) leveres via sluttbrukersystem':
    'Skatteetaten: Shareholder register return (RF-1086) filed via accounting system',
  'Skatteetaten: Skattemelding for næringsdrivende og selskaper':
    'Skatteetaten: Tax return for businesses and companies',
  'Gratisregnskap.no: funksjoner og priser': 'Gratisregnskap.no: features and pricing',
  'Regnio: priser og forbruksbaserte kreditter': 'Regnio: pricing and pay-per-use credits',
  'Tripletex: priser og transaksjonspriser': 'Tripletex: pricing and transaction fees',
  'Conta: priser': 'Conta: pricing',
  'Visma eAccounting: priser': 'Visma eAccounting: pricing',
  'Prøv Myntos gratis, uten kort og uten tidsfrist':
    'Try Myntos free, with no card and no time limit',
  'Opprett konto på et minutt, hent eventuelle tidligere år via SAF-T, og eksporter alt ut igjen når som helst.':
    'Create an account in a minute, import any earlier years via SAF-T, and export everything back out whenever you want.',

  // ===========================================================================
  // /regnskapsprogram/*: Legal-form landing pages (AS, ENK, Holding)
  // ===========================================================================
  Regnskapsprogram: 'Accounting software',
  'Aksjeselskap (AS)': 'Limited company (AS)',
  'Enkeltpersonforetak (ENK)': 'Sole proprietorship (ENK)',
  Holdingselskap: 'Holding company',
  'Gratis regnskapsprogram for AS, ENK og holding | Myntos':
    'Free accounting software for AS, ENK & holding | Myntos',
  '0 kr for alltid': 'NOK 0 forever',
  'Gratis regnskapsprogram for norske selskaper':
    'Free accounting software for Norwegian companies',
  'Kravene til regnskap, skattemelding og årsoppgjør varierer mellom aksjeselskap, enkeltpersonforetak og holdingselskap. Velg selskapsformen din under for å se hvilke lovpålagte oppgaver Myntos dekker til 0 kr.':
    'Bookkeeping, tax return, and annual account obligations differ across limited companies, sole proprietorships, and holding companies. Choose your company type below to see what statutory obligations Myntos covers for NOK 0.',
  'Løpende regnskap, faktura med EHF, lønn og a-melding, mva, skattemelding, RF-1086 og årsregnskap (RR-0002) til 0 kr.':
    'Ongoing bookkeeping, EHF invoicing, payroll and A-melding, VAT, tax return, RF-1086, and annual accounts (RR-0002) for NOK 0.',
  'Les mer om Aksjeselskap (AS) →': 'Read more about Limited company (AS) →',
  'Bilag med KI-tolkning, faktura med EHF og KID, ENK-kjørebok, mva-melding og næringsspesifikasjon til 0 kr.':
    'Receipts with AI reading, invoicing with EHF and KID, ENK mileage log, VAT return, and business specification for NOK 0.',
  'Les mer om Enkeltpersonforetak (ENK) →': 'Read more about Sole proprietorship (ENK) →',
  'Perfekt for holdingselskaper med få bilag: verdipapirer under fritaksmetoden, utbytte, RF-1086, skattemelding og RR-0002 til 0 kr.':
    'Ideal for holding companies with few vouchers: securities under the participation exemption, dividends, RF-1086, tax return, and RR-0002 for NOK 0.',
  'Les mer om Holdingselskap →': 'Read more about Holding company →',
  'Flere ressurser før du velger': 'More resources before you choose',
  'Oversikt: gratis regnskapsprogrammer i Norge': 'Overview: free accounting programs in Norway',
  'Sammenlign Myntos med andre programmer': 'Compare Myntos with other programs',
  'Alle funksjoner i Myntos': 'All features in Myntos',
  'Flytteguider fra andre programmer': 'Migration guides from other programs',
  'Gratis regnskapsprogram for aksjeselskap (AS) | Myntos':
    'Free accounting software for limited companies (AS) | Myntos',
  'Regnskapsprogram og årsoppgjør for AS (0 kr) | Myntos':
    'Accounting and year-end software for AS (NOK 0) | Myntos',
  'Aksjeselskap (AS) · 0 kr for alltid': 'Limited company (AS) · NOK 0 forever',
  'Gratis regnskapsprogram for aksjeselskap (AS)':
    'Free accounting software for limited companies (AS)',
  'Regnskapsprogram og årsoppgjør for aksjeselskap (AS)':
    'Accounting and year-end software for limited companies (AS)',
  'Et lite aksjeselskap har mange lovpålagte innleveringer i løpet av året, og hos tradisjonelle leverandører koster abonnement, lønn og årsoppgjørsprogram raskt 4 000 til 6 000 kr i året. I Myntos er hele årshjulet for AS inkludert til 0 kr for alltid.':
    'A small Norwegian AS has many statutory filings each year, and with traditional vendors subscription, payroll, and year-end software quickly cost NOK 4,000–6,000 a year. In Myntos the entire AS annual cycle is included for NOK 0 forever.',
  'Sammenlign gratis alternativer': 'Compare free alternatives',
  'Dette får du til 0 kr for Aksjeselskap (AS)': 'What you get for NOK 0 for a Limited company (AS)',
  'Dobbel bokføring etter NS 4102 med bilagsarkiv og innebygd KI i Norge og EU («Lite» er 0 kr)':
    'Double-entry bookkeeping under NS 4102 with receipt archive and built-in AI in Norway and the EU ("Lite" is NOK 0)',
  'Faktura med KID og 100 % gratis EHF 3.0 over Peppol (sending og mottak)':
    'Invoicing with KID and 100% free EHF 3.0 over Peppol (sending and receiving)',
  'Lønn etter 2026-regler med skattekort, AGA-soner, feriepenger, OTP, lønnsslipper og a-melding (A02/A03/A07)':
    'Payroll under 2026 rules with tax cards, AGA zones, holiday pay, OTP, payslips, and A-melding (A02/A03/A07)',
  'Mva-melding kontrollert hos Skatteetaten og levert rett gjennom Altinn':
    'VAT return validated with Skatteetaten and submitted straight through Altinn',
  'Aksjeeierbok (aksjeloven § 4-5) og innlevering av aksjonærregisteroppgave (RF-1086) over Altinn 3':
    'Shareholder register (Companies Act § 4-5) and RF-1086 filing over Altinn 3',
  'Skattemelding og næringsspesifikasjon for AS levert via Altinn med ID-porten':
    'Tax return and business specification for AS submitted via Altinn with ID-porten',
  'Årsregnskap (RR-0002) med noter for små foretak, styre- og generalforsamlingsprotokoll levert til Regnskapsregisteret':
    'Annual accounts (RR-0002) with small-company notes and board/GM minutes filed to Regnskapsregisteret',
  'Låneregister, utbytteføring, anleggsregister med saldoavskrivning, direkte nettbutikk- og kassekoblinger (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og webhook), budsjett, timelister og SAF-T-eksport':
    'Loan register, dividend accounting, fixed-asset register with declining-balance depreciation, live webshop and POS connectors (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, and webhook), budgets, timesheets, and SAF-T export',
  'Lovpålagte oppgaver og frister': 'Statutory filings and deadlines',
  'Lovpålagte oppgaver for Aksjeselskap (AS) i Myntos':
    'Statutory filings for Limited company (AS) in Myntos',
  'Ordinær frist': 'Standard deadline',
  'Slik løser Myntos det': 'How Myntos handles it',
  '31. januar': '31 January',
  'Bygges fra aksjeeierboken og sendes via Altinn 3 systembruker (0 kr)':
    'Built from the shareholder register and filed via Altinn 3 system user (NOK 0)',
  'A-melding (ved lønn til ansatte/eier)': 'A-melding (when paying salaries)',
  '5. hver måned': '5th of every month',
  'Lønnskjøring, A02-innsending, A03-KID og A07-avstemming (0 kr)':
    'Payroll runs, A02 filing, A03 KID, and A07 reconciliation (NOK 0)',
  'Mva-melding (for mva-registrerte AS)': 'VAT return (for VAT-registered AS)',
  'Hver 2. måned (10. i påfølgende måned)': 'Bi-monthly (10th of following month)',
  'Kontrolleres hos Skatteetaten og sendes med ID-porten (0 kr)':
    'Validated with Skatteetaten and submitted via ID-porten (NOK 0)',
  'Skattemelding med næringsspesifikasjon': 'Tax return with business specification',
  '31. mai': '31 May',
  'Bygges fra avsluttet regnskapsår, valideres og sendes via Altinn (0 kr)':
    'Built from a closed financial year, validated, and filed via Altinn (NOK 0)',
  'Årsregnskap (RR-0002) til Brønnøysund': 'Annual accounts (RR-0002) to Brønnøysund',
  '31. juli': '31 July',
  'Resultat, balanse, noter og protokoller sendes over Altinn 3 (0 kr)':
    'Income statement, balance sheet, notes, and minutes filed over Altinn 3 (NOK 0)',
  'Hva du sparer i året': 'What you save per year',
  'Et vanlig lite AS uten ansatte betaler rundt 3 400–5 000 kr i året i abonnement og årsoppgjør hos etablerte leverandører, og mer med lønn og bankkobling. I Myntos er det 0 kr for alltid, også med flere brukere og regnskapsfører.':
    'A typical small AS without employees pays around NOK 3,400–5,000 a year in subscriptions and year-end fees with established vendors, and more with payroll and bank feeds. In Myntos it is NOK 0 forever, including multiple users and an accountant.',
  'Se prissammenligninger mot andre programmer →': 'See price comparisons against other programs →',
  'Verdt å vite før du bytter': 'Worth knowing before switching',
  'Filbasert bankavstemming (camt.053, OCR og pain.001) er alltid 0 kr i Myntos, mens direkte PSD2-bankkobling via ZTL Payment (90 norske banker, automatisk synk og BankID-betalinger: 2,50 kr innenlands, 5,00 kr lønn, 0 kr utland eks. mva) inngår i valgfrie betalte planer fra 49 kr/mnd eks. mva. Privat B2C eFaktura og AvtaleGiro er planlagt tidlig i 2027 (fysisk brevpost i løpet av 2027); trenger du dette i dag eller bransjespesifikke partnerintegrasjoner, er Fiken eller Tripletex fortsatt et naturlig alternativ.':
    'File-based bank reconciliation (camt.053, OCR, and pain.001) is always NOK 0 in Myntos, while live PSD2 bank integration via ZTL Payment (90 Norwegian banks, automatic sync, and BankID payments: NOK 2.50 domestic, NOK 5.00 domestic salary, NOK 0 international excl. VAT) is included on optional paid plans from NOK 49/mo excl. VAT. Consumer B2C eFaktura and AvtaleGiro are planned for early 2027 (physical postal mail in 2027); if you need these today or industry-specific partner connectors, Fiken or Tripletex remain natural options.',
  'Se hele funksjonsoversikten →': 'See the full feature overview →',
  'Vanlige spørsmål om regnskap for Aksjeselskap (AS)':
    'Frequently asked questions about AS accounting',
  'Er det lov å føre regnskapet for et AS i et gratis program?':
    'Is it legal to keep books for an AS in a free program?',
  'Ja. Aksjeselskaper må følge bokføringsloven og regnskapsloven og levere skattemelding, RF-1086 og årsregnskap via et sluttbrukersystem, men loven stiller ingen krav om at programvaren må koste penger. Myntos er bygget rundt NS 4102, SAF-T og Skatteetatens API-er.':
    'Yes. Limited companies must follow the Bookkeeping Act and Accounting Act and file tax returns, RF-1086, and annual accounts via an accounting system, but the law does not require the software to cost money. Myntos is built around NS 4102, SAF-T, and Skatteetaten’s APIs.',
  'Koster årsoppgjøret for AS noe ekstra i Myntos?':
    'Does AS year-end filing cost extra in Myntos?',
  'Nei. Både skattemelding med næringsspesifikasjon, aksjonærregisteroppgave (RF-1086) og årsregnskap (RR-0002) til Regnskapsregisteret koster 0 kr i Myntos. Du kan også bruke Myntos gratis som rent årsoppgjørsprogram ved å importere SAF-T fra ditt nåværende system.':
    'No. The tax return with business specification, shareholder register return (RF-1086), and annual accounts (RR-0002) to Regnskapsregisteret all cost NOK 0 in Myntos. You can also use Myntos free as a standalone year-end filing tool by importing SAF-T from your current system.',
  'Kan jeg kjøre lønn til meg selv i eget AS gratis?':
    'Can I run payroll for myself in my own AS for free?',
  'Ja. Lønnsmodulen i Myntos har ingen månedspris per ansatt og dekker 2026-regler (direkte innbetaling av forskuddstrekk uten konto 1950), skattekort, arbeidsgiveravgift, feriepenger, OTP, lønnsslipper og a-melding til 0 kr.':
    'Yes. Myntos’s payroll module has no monthly per-employee fee and covers 2026 rules (direct payment of withholding tax without account 1950), tax cards, employer NIC, holiday pay, OTP, payslips, and A-melding for NOK 0.',
  'Kan regnskapsføreren min jobbe sammen med meg i Myntos?':
    'Can my accountant work with me in Myntos?',
  'Ja. Du kan invitere regnskapsfører eller revisor inn på selskapet med egen rolle uten ekstra kostnad, og en regnskapsfører kan ha så mange klienter som ønskelig på samme konto.':
    'Yes. You can invite an accountant or auditor to your company with a dedicated role at no cost, and an accountant can manage as many clients as they like on one account.',
  'Andre selskapsformer': 'Other company types',
  'Regnskapsprogram for Aksjeselskap (AS)': 'Accounting software for Limited company (AS)',
  'Regnskapsprogram for Enkeltpersonforetak (ENK)':
    'Accounting software for Sole proprietorship (ENK)',
  'Regnskapsprogram for Holdingselskap': 'Accounting software for Holding company',
  'Alle gratis regnskapsprogrammer i Norge': 'All free accounting programs in Norway',
  'Ta med deg historikken via SAF-T': 'Bring your history over via SAF-T',
  'Bruker du allerede Fiken, Tripletex, Conta eller PowerOffice Go? Last opp SAF-T-filene og se ditt eget regnskap i Myntos før du sier opp.':
    'Already using Fiken, Tripletex, Conta, or PowerOffice Go? Upload your SAF-T files and inspect your own books in Myntos before cancelling.',
  'Se flytteguidene': 'See migration guides',

  // ENK page
  'Gratis regnskapsprogram for enkeltpersonforetak (ENK) | Myntos':
    'Free accounting software for sole proprietorships (ENK) | Myntos',
  'Regnskapsprogram for ENK og enkeltmannsforetak (0 kr) | Myntos':
    'Accounting software for sole proprietorships (ENK, NOK 0) | Myntos',
  'Enkeltpersonforetak (ENK) · 0 kr for alltid': 'Sole proprietorship (ENK) · NOK 0 forever',
  'Gratis regnskapsprogram for enkeltpersonforetak (ENK)':
    'Free accounting software for sole proprietorships (ENK)',
  'Regnskapsprogram for enkeltpersonforetak (ENK)':
    'Accounting software for sole proprietorships (ENK)',
  'Driver du enkeltpersonforetak ved siden av jobb eller på heltid, slipper du både manuelle Excel-ark og dyre årsabonnementer. Myntos gir deg komplett regnskap, faktura, mva-melding og skattemelding med næringsspesifikasjon for ENK til 0 kr for alltid.':
    'Whether you run a sole proprietorship on the side or full time, you can avoid both manual Excel sheets and expensive annual subscriptions. Myntos gives you full bookkeeping, invoicing, VAT returns, and ENK tax return with business specification for NOK 0 forever.',
  'Dette får du til 0 kr for Enkeltpersonforetak (ENK)':
    'What you get for NOK 0 for a Sole proprietorship (ENK)',
  'Enkel registrering av inntekter og utgifter på ferdig NS 4102-kontoplan for ENK med dobbel bokføring i bakgrunnen':
    'Simple entry of income and expenses on a ready-made NS 4102 chart of accounts for ENK with double-entry bookkeeping handled automatically',
  'Last opp kvittering eller PDF, så leser innebygd KI i Norge/EU beløp, mva og forslag til konto (0 kr på «Lite»)':
    'Upload a receipt or PDF and built-in Norway/EU AI reads amount, VAT, and suggests the account (NOK 0 on "Lite")',
  'Faktura etter bokføringsforskriften § 5-1 med KID, logo og EHF over Peppol':
    'Invoices checked against Bookkeeping Regulations § 5-1 with KID, logo, and EHF over Peppol',
  'ENK-kjørebok (inntil 6 000 km etter 2026-satser), privatuttak, privat innskudd og hjemmekontor':
    'ENK mileage log (up to 6,000 km at 2026 rates), owner withdrawals, private deposits, and home office',
  'Automatisk mva-beregning og direkte innsending av mva-melding via Altinn når du passerer 50 000 kr':
    'Automatic VAT calculation and direct VAT return submission via Altinn once you pass NOK 50,000',
  'Næringsspesifikasjon for ENK med beregnet personinntekt og overføring rett til skatteetaten.no (0 kr)':
    'Business specification for ENK with calculated personal income and transfer straight to skatteetaten.no (NOK 0)',
  'Landbrukstillegg for gårdsbruk (ENK) med NIBIO-kontoer, jordbruksfradrag og tømmerkonto':
    'Farming add-on for agricultural ENKs with NIBIO accounts, farm deductions, and timber accounts',
  'Full SAF-T-eksport og komplett dokumentarkiv så du eier alle tallene selv':
    'Full SAF-T export and complete receipt archive so you own all your figures yourself',
  'Lovpålagte oppgaver for Enkeltpersonforetak (ENK) i Myntos':
    'Statutory obligations for Sole proprietorship (ENK) in Myntos',
  'Løpende bokføring og bilagsoppbevaring': 'Ongoing bookkeeping and voucher retention',
  'Ajourført minst hver 4. måned (eller hver mva-termin)':
    'Updated at least every 4 months (or each VAT period)',
  'Bilagsarkiv i EØS med sjekksum og dobbel bokføring (0 kr)':
    'EEA voucher archive with checksums and double-entry bookkeeping (NOK 0)',
  'Mva-melding (hvis mva-registrert)': 'VAT return (if VAT-registered)',
  'Annenhver måned (eller årstermin ved under 1 mill. kr)':
    'Bi-monthly (or annual if turnover is under NOK 1M)',
  'Valideres hos Skatteetaten og leveres via ID-porten (0 kr)':
    'Validated with Skatteetaten and filed via ID-porten (NOK 0)',
  'Bygges fra regnskapet med personinntekt og overføres til skatteetaten.no (0 kr)':
    'Built from the books with personal income and handed off to skatteetaten.no (NOK 0)',
  'Forskuddsskatt for ENK': 'Advance tax (forskuddsskatt) for ENK',
  '15. mars, 15. juni, 15. september, 15. desember':
    '15 March, 15 June, 15 September, 15 December',
  'Frister vises i kalenderen og kan hentes fra Skatteetaten (0 kr)':
    'Deadlines appear in the calendar and can be fetched from Skatteetaten (NOK 0)',
  'Mange ENK-drivere betaler 3 500–4 800 kr i året for regnskapsprogram og næringsspesifikasjon, selv med bare noen titalls bilag. Med Myntos er både regnskapet, fakturering og skattemeldingen 0 kr, uten bilagsgrense og uten prøveperiode.':
    'Many ENK owners pay NOK 3,500–4,800 per year for accounting software and the business specification, even with only a few dozen vouchers. With Myntos, bookkeeping, invoicing, and the tax return are all NOK 0 with no voucher cap and no trial.',
  'Filbasert bankavstemming (camt.053, OCR og pain.001) er 0 kr for alltid, og for et ENK med moderat antall bevegelser tar filopplastingen et minutt i måneden uten bankens API-gebyr. Ønsker du automatisk banksynkronisering og direkte BankID-betaling, kan du aktivere PSD2-bankkobling (ZTL Payment) med en valgfri betalt plan fra 49 kr/mnd eks. mva (utgående betalinger 2,50 kr innenlands, 5,00 kr lønn, 0 kr utland eks. mva).':
    'File-based bank reconciliation (camt.053, OCR, and pain.001) is NOK 0 forever, and for an ENK with moderate transaction volume uploading takes a minute a month without the bank’s API fee. If you want automatic bank syncing and direct BankID payments, you can enable live PSD2 bank integration (ZTL Payment) on an optional paid plan from NOK 49/mo excl. VAT (outgoing payments NOK 2.50 domestic, NOK 5.00 domestic salary, NOK 0 international excl. VAT).',
  'Vanlige spørsmål om regnskap for Enkeltpersonforetak (ENK)':
    'Frequently asked questions about ENK accounting',
  'Trenger et lite ENK regnskapsprogram, eller holder Excel?':
    'Does a small ENK need accounting software, or is Excel enough?',
  'Har du færre enn 600 bilag i året, er Excel eller LibreOffice lovlig etter bokføringsforskriften § 7-1. Likevel velger mange et gratis regnskapsprogram som Myntos fordi du får riktig mva-beregning, gyldige fakturaer med EHF, ferdig næringsspesifikasjon til Skatteetaten og slipper manuelle formelfeil.':
    'With fewer than 600 vouchers a year, Excel or LibreOffice is legal under Bookkeeping Regulations § 7-1. Still, many choose a free program like Myntos for accurate VAT calculation, compliant EHF invoices, a ready-made business specification for Skatteetaten, and no spreadsheet formula mistakes.',
  'Hvordan fungerer skattemelding for ENK i Myntos?':
    'How does the ENK tax return work in Myntos?',
  'Når regnskapsåret er avsluttet, bygger Myntos næringsspesifikasjonen med beregnet personinntekt og sender næringsdelen inn mot Skatteetaten via din ID-porten. De personlige postene dine på skattemeldingen forblir urørt, og du fullfører og sender selve skattemeldingen på skatteetaten.no, helt gratis.':
    'Once the financial year is closed, Myntos builds the business specification with calculated personal income and submits the business section to Skatteetaten via your ID-porten. Your personal items stay untouched, and you review and finish submission on skatteetaten.no, completely free.',
  'Kan jeg bruke Myntos før jeg er mva-registrert?':
    'Can I use Myntos before I am VAT-registered?',
  'Ja. Når du legger inn organisasjonsnummeret ditt, henter Myntos mva-status fra Enhetsregisteret og setter opp regnskapet uten mva. Når du senere passerer 50 000 kr og blir mva-registrert, slår du på mva fra registreringsdatoen under Innstillinger for selskapet.':
    'Yes. When you enter your organisation number, Myntos reads your VAT status from Enhetsregisteret and sets up your books without VAT. Once you pass NOK 50,000 and register for VAT, you enable VAT from the registration date under Company settings.',
  'Hva om jeg senere gjør om ENK-et til AS?':
    'What if I later convert my ENK into an AS?',
  'Du kan opprette det nye AS-et på samme Myntos-konto, bytte mellom ENK og AS fra toppmenyen, og beholde hele arkivet for ENK-et tilgjengelig gratis i fem år slik loven krever.':
    'You can add the new AS on the same Myntos account, switch between your ENK and AS from the top menu, and keep the entire ENK archive accessible for free for the statutory five years.',

  // Holding page
  'Gratis regnskapsprogram for holdingselskap | Myntos':
    'Free accounting software for holding companies | Myntos',
  'Regnskapsprogram for holding- og investeringsselskap (0 kr) | Myntos':
    'Accounting software for holding & investment companies (NOK 0) | Myntos',
  'Regnskapsprogram for holding- og investeringsselskap':
    'Accounting software for holding & investment companies',
  'Holdingselskap · 0 kr for alltid': 'Holding company · NOK 0 forever',
  'Et holding- eller investeringsselskap har ofte bare en håndfull bilag i året (aksjekjøp, utbytte, bankgebyr og årsoppgjør), men krever like fullt RF-1086, skattemelding og årsregnskap hvert år. I Myntos fører du hele selskapet og leverer alle lovpålagte oppgaver til 0 kr.':
    'A holding or investment company often has only a handful of vouchers a year (share purchases, dividends, bank fees, and year-end), yet still requires RF-1086, a tax return, and annual accounts every year. In Myntos you keep the entire company’s books and submit all statutory filings for NOK 0.',
  'Et holdingselskap har ofte bare en håndfull bilag i året (aksjekjøp, utbytte, bankgebyr og årsoppgjør), men krever like fullt RF-1086, skattemelding og årsregnskap hvert år. I Myntos fører du hele holdingselskapet og leverer alle lovpålagte oppgaver til 0 kr.':
    'A holding company often has only a handful of vouchers a year (share purchases, dividends, bank fees, and year-end), yet still requires RF-1086, a tax return, and annual accounts every year. In Myntos you keep the entire holding company’s books and submit all statutory filings for NOK 0.',
  'Dette får du til 0 kr for Holdingselskap': 'What you get for NOK 0 for a Holding company',
  'Flere selskaper på samme konto: styr både driftsselskap og holdingselskap fra samme innlogging uten ekstra pris':
    'Multiple companies on one account: manage both operating and holding companies from one login at no extra cost',
  'Verdipapirmodul for eide aksjer, fond og obligasjoner med fritaksmetoden (skatteloven § 2-38) og formuesverdier':
    'Securities module for owned shares, funds, and bonds under the participation exemption (Tax Act § 2-38) and wealth valuations',
  'Aksjeeierbok og innlevering av aksjonærregisteroppgaven (RF-1086) via Altinn 3 (0 kr)':
    'Shareholder register and RF-1086 submission via Altinn 3 (NOK 0)',
  'Utbytteavsetning (8920/2800), utbetaling, konsernbidrag og låneregister med nedbetalingsplan':
    'Dividend provisions (8920/2800), payouts, group contributions, and loan register with amortisation schedules',
  'Skattemelding med næringsspesifikasjon for AS levert direkte via Altinn (0 kr)':
    'AS tax return with business specification filed directly via Altinn (NOK 0)',
  'Årsregnskap (RR-0002) med noter for små foretak, sammenligningstall og protokoller til Regnskapsregisteret (0 kr)':
    'Annual accounts (RR-0002) with small-company notes, prior-year comparatives, and minutes to Regnskapsregisteret (NOK 0)',
  'Konsernmodul for deg som også vil konsolidere flere selskaper i samme gruppe':
    'Group consolidation module if you also want to consolidate multiple companies in one group',
  'SAF-T-import fra Fiken, Tripletex, Conta eller PowerOffice Go så historikken blir med over':
    'SAF-T import from Fiken, Tripletex, Conta, or PowerOffice Go to bring your history over',
  'Lovpålagte oppgaver for Holdingselskap i Myntos':
    'Statutory filings for Holding company in Myntos',
  'Sendes direkte fra aksjeeierboken via Altinn 3 systembruker (0 kr)':
    'Filed directly from the shareholder register via Altinn 3 system user (NOK 0)',
  'Inkluderer aksjer, fritaksmetoden og formuesverdier, levert via Altinn (0 kr)':
    'Includes shares, participation exemption, and wealth values, filed via Altinn (NOK 0)',
  'Bygges fra lukket år med noter og protokoller, levert via Altinn 3 (0 kr)':
    'Built from a closed year with notes and minutes, filed via Altinn 3 (NOK 0)',
  'For et rent holdingselskap med 10–30 bilag i året utgjør tradisjonelle regnskapsprogrammer ofte den største driftskostnaden i hele selskapet (3 000–5 000 kr i året). I Myntos koster både holdingselskapet og eventuelle datterselskaper 0 kr.':
    'For a pure holding company with 10–30 vouchers per year, traditional accounting software is often the single biggest operating expense (NOK 3,000–5,000/yr). In Myntos both the holding company and any subsidiaries cost NOK 0.',
  'Har holdingselskapet svært kompliserte skatteforhold, grensekryssende struktur eller revisjonsplikt, bør du fortsatt rådføre deg med regnskapsfører eller revisor. Du kan invitere dem rett inn i Myntos med egen revisorrolle uten ekstra lisenskostnad.':
    'If your holding company has complex tax matters, cross-border structures, or an audit obligation, you should still consult an accountant or auditor. You can invite them straight into Myntos with a dedicated auditor role at no extra licence cost.',
  'Vanlige spørsmål om regnskap for Holdingselskap':
    'Frequently asked questions about holding company accounting',
  'Støtter Myntos fritaksmetoden og aksjer i holdingselskap?':
    'Does Myntos support the participation exemption and shares in a holding company?',
  'Ja. Under Verdipapirer og formue registrerer du eide aksjer, fond og obligasjoner med kostpris, fritaksmetoden (skatteloven § 2-38), 3 %-regelen for utbytte der den gjelder, og årlige formuesverdier som kobles rett inn i skattemeldingen.':
    'Yes. Under Securities and wealth you record owned shares, funds, and bonds with cost basis, the participation exemption (Tax Act § 2-38), the 3% dividend rule where applicable, and annual wealth values wired straight into the tax return.',
  'Kan jeg ha både holdingselskapet og driftsselskapet på samme konto?':
    'Can I keep both my holding company and operating company on the same account?',
  'Ja. Du kan opprette så mange selskaper du vil på samme Myntos-konto og bytte mellom dem fra toppmenyen, helt gratis. Hvert selskap har helt atskilte bøker og egne tilganger.':
    'Yes. You can add as many companies as you want on one Myntos account and switch between them from the top menu, completely free. Each company has completely isolated books and its own access controls.',
  'Hvordan flytter jeg et eksisterende holdingselskap over til Myntos?':
    'How do I move an existing holding company to Myntos?',
  'Last ned SAF-T-filene for hvert år fra ditt nåværende program (for eksempel Fiken, Tripletex eller Conta) og last dem opp under Hent regnskapet fra et annet program. Kontoer, inngående balanse og bilag blir med over på minutter.':
    'Download the SAF-T files for each year from your current program (e.g. Fiken, Tripletex, or Conta) and upload them under Import from previous program. Accounts, opening balance, and vouchers come over in minutes.',

  // --- / & /gratis-regnskapsprogram/ shared labels ---
  '0 kr/år': 'NOK 0/yr',
  'Beste gratis regnskapsprogram (2027)': 'Best free accounting software (2027)',
  'Enkeltpersonforetak (ENK / enkeltmannsforetak)': 'Sole proprietorship (ENK)',
  'Forening og lag': 'Associations & clubs',
  'Landbruk og gårdsbruk': 'Farming & agriculture',

  // --- /gratis-regnskapsprogram/ (2027 + estimator + EHF 2027 + methodology) ---
  'Beste gratis regnskapsprogram i Norge (2027) | Myntos':
    'Best free accounting software in Norway (2027) | Myntos',
  'Beste gratis regnskapsprogram i Norge (2027)': 'Best free accounting software in Norway (2027)',
  'De fleste norske regnskapsprogrammer tilbyr bare en kort prøveperiode eller tar betalt for selve årsoppgjøret. Likevel finnes det noen få alternativer som faktisk er gratis å bruke over tid. Her er en ærlig 2027-oversikt for AS, enkeltpersonforetak (enkeltmannsforetak) og foreninger, inkludert hva som mangler i Myntos.':
    'Most Norwegian accounting programs only offer a short trial or charge for year-end filings. Still, a handful of alternatives are genuinely free over time. Here is an honest 2027 overview for AS, sole proprietorships (ENK), and associations, including what Myntos does not yet cover.',
  ', står valget i 2027 først og fremst mellom': ', the main choices in 2027 are',
  '(0 kr for alltid for AS, ENK, holding og forening, inkludert 0 kr Peppol EHF, lønn, mva, skattemelding, RF-1086, årsregnskap og offentlig kildekode), søsterprogrammet':
    '(NOK 0 forever for AS, ENK, holding companies, and associations, including NOK 0 Peppol EHF, payroll, VAT, tax returns, RF-1086, annual accounts, and public source code), its sister program',
  '(0 kr i grunnpakke for mindre foretak, men uten lønn og ENK-skattemelding). I tillegg tilbyr':
    '(NOK 0 base plan for smaller businesses, but without payroll and ENK tax returns). In addition,',
  Easypeasy: 'Easypeasy',
  '0 kr i grunnprogram med bankhenting men betalt årsoppgjør (1 290–1 590 kr/år),':
    'offers a NOK 0 core program with bank feed but paid year-end filings (NOK 1,290–1,590/yr),',
  'gratis manuell kjerne (inntil 2 selskaper) med stykkpris på KI, e-postfaktura og SAF-T, og':
    'offers a free manual core (up to 2 companies) with per-use fees for AI, emailed invoices, and SAF-T, and',
  ReAI: 'ReAI',
  'en gratis PDF-generator pluss betalte bilagspakker fra 500 kr/år.':
    'offers a free PDF invoice generator plus paid annual voucher tiers from NOK 500/yr.',
  'Oversikt over alternativene': 'Overview of the alternatives',
  '0 kr for alltid · AS, ENK, holding, forening, EHF og lønn':
    'NOK 0 forever · AS, ENK, holding, associations, EHF, and payroll',
  '0 kr for alltid · 100 % manuelt uten KI': 'NOK 0 forever · 100% manual without AI',
  '0 kr grunnpakke · uten lønn og ENK-skattemelding':
    'NOK 0 base plan · no payroll or ENK tax return',
  '0 kr kjerne + bank · årsoppgjør 1 290–1 590 kr/år':
    'NOK 0 core + bank · year-end NOK 1,290–1,590/yr',
  '0 kr manuell kjerne · stykkpris på KI, e-post og SAF-T':
    'NOK 0 manual core · per-use fees for AI, email, and SAF-T',
  'Gratis PDF-generator · regnskap fra 500 kr/år':
    'Free PDF generator · accounting from NOK 500/yr',
  'Tabellen skiller mellom permanent gratis regnskapsprogrammer som leverer til Altinn og Skatteetaten, freemium med betalt årsoppgjør, forbruks- og bilagsbaserte løsninger, rene fakturaprogrammer, betalte programmer med prøveperiode og regneark.':
    'The table distinguishes permanently free accounting programs that file to Altinn and Skatteetaten from freemium tools with paid year-end filings, pay-per-use and voucher-tier plans, invoice-only tools, paid trials, and spreadsheets.',
  'Oversikt over gratis regnskapsprogrammer i Norge i 2027':
    'Overview of free accounting programs in Norway in 2027',
  '0 kr for alltid for hele kjerneregnskapet (inkludert 0 kr Peppol EHF, camt.053/OCR/pain.001, nettbutikk- og kassekoblinger, lønn, årsoppgjør og KI «Lite»). Valgfrie planer fra 49 kr/mnd eks. mva gir større KI-modeller og direkte PSD2-bankkobling (utgående betalinger 2,50 kr innenlands, 5,00 kr lønn, 0 kr utland eks. mva).':
    'NOK 0 forever for the full core accounting program (including NOK 0 Peppol EHF, camt.053/OCR/pain.001, webshop and POS connectors, payroll, year-end filings, and "Lite" AI). Optional plans from NOK 49/mo excl. VAT add larger AI models and live PSD2 bank integration (outgoing payments NOK 2.50 domestic, NOK 5.00 domestic salary, NOK 0 international excl. VAT).',
  'Dobbel bokføring, bilagsarkiv, faktura og EHF over Peppol (0 kr), direkte nettbutikk-, betalings- og kassekoblinger (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og webhook til 0 kr), lønn med a-melding, timelister, reiseregning, forening og landbruk, mva-melding, skattemelding (AS og ENK), RF-1086, årsregnskap (RR-0002), direkte PSD2-bankkobling (betalte planer), SAF-T og offentlig kildekode.':
    'Double-entry bookkeeping, receipt archive, invoicing and EHF over Peppol (NOK 0), live webshop, payment, and POS connectors (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, and webhook at NOK 0), payroll with A-melding, timesheets, travel expenses, associations and farming, VAT return, tax return (AS and ENK), RF-1086, annual accounts (RR-0002), live PSD2 bank integration (paid plans), SAF-T, and public source code.',
  'AS, ENK (enkeltmannsforetak), holdingselskaper, foreninger, gårdsbruk og regnskapsførere som vil ha fullt regnskap, lønn og årsoppgjør til 0 kr, med innebygd KI i EØS og åpent API.':
    'AS, sole proprietorships (ENK), holding companies, associations, farms, and accountants wanting full bookkeeping, payroll, and year-end filings for NOK 0, with built-in EEA AI and an open API.',
  'Skybasert bokføring, innebygd AI-agent, mva-melding, skattemelding for AS, årsregnskap (RR-0002), aksjonærregisteroppgave (RF-1086), Peppol EHF, kundestøtte på telefon og e-post, norsk datasenter.':
    'Cloud bookkeeping, built-in AI agent, VAT return, AS tax return, annual accounts (RR-0002), shareholder register return (RF-1086), Peppol EHF, phone and email support, Norwegian data centre.',
  'Gratis kjerne + betalt årsoppgjør og KI': 'Free core + paid year-end and AI',
  'Sammenlign Myntos og Easypeasy →': 'Compare Myntos and Easypeasy →',
  '0 kr/mnd for grunnprogrammet (inkl. bankhenting, EHF og mva-melding). Betalte tillegg for årsoppgjør (1 290 kr/år for ENK, 1 590 kr/år for AS) og Autopilot KI-føring (249 kr/mnd for ENK, 399 kr/mnd for AS) eks. mva.':
    'NOK 0/mo for the core program (incl. bank feed, EHF, and VAT return). Paid add-ons for year-end filings (NOK 1,290/yr for ENK, NOK 1,590/yr for AS) and Autopilot AI bookkeeping (NOK 249/mo for ENK, NOK 399/mo for AS) excl. VAT.',
  'Løpende bokføring, automatisk bankintegrasjon, faktura med EHF, kvitteringsskanning, mva-melding, kjørebok, timeføring, prosjekter, SAF-T-import og gratis MCP-kobling mot Claude og ChatGPT.':
    'Day-to-day bookkeeping, automatic bank feed, EHF invoicing, receipt scanning, VAT return, mileage log, time tracking, projects, SAF-T import, and free MCP integration with Claude and ChatGPT.',
  'Årsoppgjør og skattemelding koster 1 290–1 590 kr/år, lønn er ikke lansert ennå (kommer snart), gratis KI er begrenset til en liten årskvote, og kildekoden er lukket.':
    'Year-end and tax returns cost NOK 1,290–1,590/yr, payroll is not launched yet (coming soon), free AI is capped at a small annual quota, and the code is closed source.',
  'Små ENK og AS uten ansatte som vil ha automatisk bankhenting til 0 kr i hverdagen og aksepterer betalt årsoppgjør.':
    'Small ENK and AS companies without employees that want an automatic bank feed at NOK 0 day to day and accept paying for year-end filings.',
  'Betalt etter bilagsmengde + gratis fakturagenerator': 'Paid by voucher tier + free invoice generator',
  'Sammenlign Myntos og ReAI →': 'Compare Myntos and ReAI →',
  'Gratis PDF-fakturagenerator i nettleseren (uten bokføring eller EHF). Fullt regnskap koster fra 500 kr/år (inntil 15 bilag), 1 500 kr/år (100 bilag), 3 000 kr/år (300 bilag) til 4 500 kr/år (500 bilag) eks. mva.':
    'Free browser PDF invoice generator (no bookkeeping or EHF). Full accounting costs from NOK 500/yr (up to 15 vouchers), NOK 1,500/yr (100), NOK 3,000/yr (300) to NOK 4,500/yr (500 vouchers) excl. VAT.',
  'I de betalte årspakkene inngår bokføring, bankintegrasjon, faktura med EHF, lønn med a-melding, mva-melding, prosjektregnskap og årsoppgjør uten egne modultillegg.':
    'Paid annual tiers include bookkeeping, bank integration, EHF invoicing, payroll with A-melding, VAT return, project accounting, and year-end filings without extra module add-ons.',
  'Selve regnskapsprogrammet er ikke permanent gratis etter prøveperioden, og årskostnaden øker trinnvis når bedriften passerer 15, 100, 300 eller 500 bilag. Lukket kildekode.':
    'The accounting software itself is not permanently free after the trial, and annual cost steps up past 15, 100, 300, or 500 vouchers. Closed source.',
  'Foretak med svært lavt bilagsvolum som vil betale en fast årspakke med bankintegrasjon inkludert, eller enkeltpersoner som bare skal lage en rask PDF-faktura.':
    'Businesses with very low voucher volume wanting a flat annual tier with bank integration included, or individuals who only need a quick one-off PDF invoice.',
  'Ikke fullverdige regnskapsprogrammer: dekker ikke dobbel bokføring, mva-melding, a-melding, SAF-T eller skattemelding til Altinn, og dekker ikke kravet om EHF ved B2B-salg fra 2027 i gratisversjonen.':
    'Not full accounting programs: do not cover double-entry bookkeeping, VAT returns, A-melding, SAF-T, or Altinn tax returns, and do not satisfy the 2027 B2B EHF mandate on the free tier.',
  'Svært små virksomheter som bare trenger å sende noen få fakturaer til privatpersoner og fører resten av regnskapet et annet sted.':
    'Very small businesses that only need to send a few invoices to private individuals and keep their books elsewhere.',
  'Ingen automatisk dobbel bokføring, ingen EHF (oppfyller ikke 2027-kravet for B2B-salg), ingen SAF-T-eksport og ingen direkte innlevering til Altinn. AS kan ikke levere skattemelding eller RF-1086 uten et sluttbrukersystem.':
    'No automatic double-entry bookkeeping, no EHF (does not meet the 2027 B2B mandate), no SAF-T export, and no direct Altinn filing. AS companies cannot file tax returns or RF-1086 without an accounting system.',
  'Enkle enkeltpersonforetak (enkeltmannsforetak) med svært få bilag i året og kun salg til privatpersoner.':
    'Simple sole proprietorships (ENK) with very few vouchers per year and sales only to private individuals.',

  // Cost estimator
  'Regn ut hva regnskapsprogrammet koster i året': 'Calculate what your accounting software costs per year',
  'Velg selskapsform, ansatte og bankkobling for å se estimert årskostnad eks. mva inkludert lovpålagt årsoppgjør. Tallene bygger på leverandørenes egne prissider.':
    'Pick company type, payroll, and bank sync to see estimated annual costs excl. VAT including statutory year-end filings. Figures come from each provider’s own pricing page.',
  'Tilpass regnestykket': 'Customise the calculation',
  'ENK (enkeltmannsforetak)': 'Sole proprietorship (ENK)',
  'Ingen lønn': 'No payroll',
  'Lønn til eier eller ansatt': 'Payroll for owner or staff',
  'Filbasert (camt.053)': 'File-based (camt.053)',
  'Direkte bankkobling': 'Live bank feed',
  'Estimert årskostnad eks. mva for norske regnskapsprogrammer':
    'Estimated annual cost excl. VAT for Norwegian accounting programs',
  'Estimert årskostnad': 'Estimated annual cost',
  'Hva som er med og eventuelle forbehold': 'What is included and caveats',
  'Hele kjerneregnskapet, KI «Lite», Peppol EHF, lønn, filbasert bankavstemming og årsoppgjør til 0 kr.':
    'Full core accounting, "Lite" AI, Peppol EHF, payroll, file-based bank reconciliation, and year-end at NOK 0.',
  '0 kr for alltid, 100 % manuelt uten KI, med mva, skattemelding og årsoppgjør.':
    'NOK 0 forever, 100% manual without AI, including VAT, tax return, and annual accounts.',
  '0 kr/år*': 'NOK 0/yr*',
  '0 kr i grunnpakke for AS uten ansatte (5–12 kr/stk for B2C eFaktura/brevpost).':
    'NOK 0 base plan for AS without employees (NOK 5–12/item for B2C eFaktura/postal mail).',
  '1 590 kr/år': 'NOK 1,590/yr',
  '0 kr grunnprogram inkl. bankhenting og EHF, men årsoppgjør koster 1 590 kr/år (Autopilot KI kommer i tillegg).':
    'NOK 0 core incl. bank feed and EHF, while year-end costs NOK 1,590/yr (Autopilot AI extra).',
  '0–940 kr/år': 'NOK 0–940/yr',
  '0 kr helt manuelt, eller ca. 940 kr/år ved 300 KI-bilag, 12 KI-bankkjøringer, 60 e-postfakturaer og 1 SAF-T.':
    'NOK 0 fully manual, or approx. NOK 940/yr at 300 AI receipts, 12 AI bank runs, 60 emailed invoices, and 1 SAF-T.',
  '3 000 kr/år': 'NOK 3,000/yr',
  'Årspakke inntil 300 bilag/år (4 500 kr/år for inntil 500 bilag), inkl. lønn, bank og årsoppgjør.':
    'Annual tier up to 300 vouchers/yr (NOK 4,500/yr up to 500), incl. payroll, bank, and year-end.',
  'Tripletex (Basis)': 'Tripletex (Basis)',
  'fra 3 378 kr/år': 'from NOK 3,378/yr',
  'Basis (199 kr/mnd) + årsoppgjør (990 kr/år), før transaksjonspriser (EHF 5 kr, betaling 4 kr).':
    'Basis (NOK 199/mo) + year-end (NOK 990/yr), before transaction fees (EHF NOK 5, payment NOK 4).',
  '4 218 kr/år': 'NOK 4,218/yr',
  'Basis (219 kr/mnd) + årsoppgjør (1 590 kr/år).': 'Base (NOK 219/mo) + year-end (NOK 1,590/yr).',
  'Alle priser er oppgitt eks. mva og inkluderer lovpålagt skattemelding/årsoppgjør der leverandøren tilbyr det. *Gratisregnskap.no har 0 kr i grunnpakke, men mangler enkelte moduler avhengig av valgene over.':
    'All prices are excl. VAT and include statutory tax return/year-end filings where offered. *Gratisregnskap.no has a NOK 0 base plan, but lacks certain modules depending on the options selected above.',

  // EHF 2027 + cards + checklist + FAQ + methodology
  'Viktig i 2027: krav om e-faktura (EHF) mellom bedrifter':
    'Important in 2027: mandatory B2B e-invoicing (EHF)',
  'må bokføringspliktige virksomheter som selger til andre bedrifter kunne sende strukturert elektronisk faktura (EHF / Peppol BIS 3.0) til mottakere i ELMA. Vanlig PDF på e-post oppfyller ikke B2B-kravet. Det betyr at regneark og enkle PDF-fakturageneratorer ikke lenger strekker til dersom du har bedriftskunder. I Myntos er både sending og mottak av Peppol EHF 100 % gratis uten stykkpris og uten EHF-grense.':
    'bookkeeping-obligated businesses selling to other businesses must be able to send structured e-invoices (EHF / Peppol BIS 3.0) to recipients registered in ELMA. Plain PDF by email does not satisfy the B2B requirement. Spreadsheets and basic PDF generators are therefore no longer enough for business customers. In Myntos, both sending and receiving Peppol EHF are 100% free with no per-invoice fee and no EHF cap.',
  'Gratis regnskapsprogram for ENK (enkeltmannsforetak)': 'Free accounting software for ENK (sole proprietorship)',
  'Enkeltpersonforetak (enkeltmannsforetak) får dobbel bokføring, bilag, 0 kr EHF-faktura, kjørebok, mva-melding og næringsspesifikasjon rett til Skatteetaten for 0 kr.':
    'Sole proprietorships (ENK) get double-entry bookkeeping, receipts, NOK 0 EHF invoicing, mileage log, VAT returns, and business specification straight to Skatteetaten for NOK 0.',
  'Gratis regnskapsprogram for forening og lag': 'Free accounting software for associations and clubs',
  'Medlemsregister, samlefakturering av kontingent (mva-kode 0), gaveinnberetning (§ 6-50), momskompensasjon og årsmøteregnskap til 0 kr.':
    'Member register, batch membership-dues invoicing (VAT code 0), gift reporting (§ 6-50), VAT compensation, and annual-meeting accounts for NOK 0.',
  'Les om regnskap for forening →': 'Read about accounting for associations →',
  'Regnskap for forening og idrettslag →': 'Accounting for associations & sports clubs →',
  'Gratis regnskapsprogram for landbruk og gårdsbruk': 'Free accounting software for farms and agriculture',
  'Valgfritt landbrukstillegg med NIBIO-kontoer, 25 % mva på råmelk og slakt, avregninger, buskap og årlig mva-melding for primærnæring til 0 kr.':
    'Optional farm add-on with NIBIO accounts, 25% VAT on raw milk and slaughter, settlements, livestock register, and annual primary-sector VAT return for NOK 0.',
  'Les om regnskap for landbruk →': 'Read about accounting for farming →',
  'Regnskap for landbruk og gårdsbruk →': 'Accounting for farming & agriculture →',
  'Permanent gratis, freemium eller prøveperiode?': 'Permanently free, freemium, or free trial?',
  'Mange søketreff på «gratis regnskapsprogram» viser egentlig 14 eller 30 dagers prøveperiode, eller gratis løpende føring der selve årsoppgjøret koster 1 290–1 590 kr/år. Sjekk om 0 kr gjelder både i hverdagen og når skattemeldingen skal leveres.':
    'Many search results for "free accounting software" are actually 14- or 30-day trials, or free day-to-day bookkeeping where year-end filing costs NOK 1,290–1,590/yr. Check whether NOK 0 applies both day to day and when filing tax returns.',
  'For aksjeselskaper (AS) er det lovpålagt å levere skattemelding, aksjonærregisteroppgave (RF-1086) og årsregnskap (RR-0002) via et sluttbrukersystem. Flere programmer som er gratis eller rimelige i måneden tar 990 til 1 590 kr ekstra for årsoppgjøret.':
    'Norwegian limited companies (AS) must file tax returns, RF-1086, and annual accounts (RR-0002) through an accounting system. Several free or low-monthly-fee tools charge NOK 990–1,590 extra for year-end filing.',
  'Støtter programmet selskapsformen din (AS, ENK, forening)?':
    'Does the program support your entity type (AS, ENK, association)?',
  'Kravene til et AS er langt strengere enn til et enkeltmannsforetak (ENK): du må ha aksjeeierbok, RF-1086, årsregnskap med noter og ofte lønn med a-melding. Kontroller at gratisløsningen dekker hele årssyklusen for akkurat din selskapsform.':
    'Requirements for an AS are much stricter than for a sole proprietorship (ENK): you need a shareholder register, RF-1086, annual accounts with notes, and often payroll with A-melding. Verify that the free option covers your full annual cycle.',
  'Gratis EHF (Peppol) for det nye 2027-kravet': 'Free EHF (Peppol) for the new 2027 mandate',
  'Fra 1. januar 2027 må bokføringspliktige bedrifter kunne sende strukturert e-faktura (EHF / Peppol BIS 3.0) til andre bedrifter som tar imot EHF. PDF på e-post holder ikke lenger for B2B. Sjekk at EHF-sending og -mottak ikke har skjult stykkpris.':
    'From 1 January 2027, bookkeeping-obligated businesses must be able to send structured e-invoices (EHF / Peppol BIS 3.0) to businesses accepting EHF. PDF by email is no longer enough for B2B. Check that sending and receiving EHF have no hidden per-invoice fees.',
  'Vanlige spørsmål om gratis regnskapsprogram':
    'Frequently asked questions about free accounting software',
  'Hvilket gratis regnskapsprogram er best i Norge i 2027?':
    'Which free accounting program is best in Norway in 2027?',
  'Det beste gratis regnskapsprogrammet i 2027 avhenger av hva selskapet trenger. For de fleste AS, ENK (enkeltmannsforetak), holdingselskaper og foreninger gir Myntos mest inkludert til 0 kr for alltid: ubegrenset antall selskaper, bilag og brukere, lønn og a-melding, 100 % gratis Peppol EHF (klar for 2027-kravet), gratis KI «Lite» i Norge/EØS, gratis SAF-T-eksport, offentlig kildekode og direkte innlevering til Altinn (mva, skattemelding for AS og ENK, RF-1086 og årsregnskap). Vil du føre 100 % manuelt uten KI, er søsterprogrammet Kronel også 0 kr for alltid. Trenger et lite AS uten ansatte telefonsupport eller B2C eFaktura/brevpost, er Gratisregnskap.no et godt alternativ, mens Easypeasy inkluderer bankhenting til 0 kr men tar 1 290–1 590 kr/år for årsoppgjør og mangler lønn ennå.':
    'The best free accounting program in 2027 depends on what your business needs. For most AS, sole proprietorships (ENK), holding companies, and associations, Myntos includes the most at NOK 0 forever: unlimited companies, vouchers, and users, payroll and A-melding, 100% free Peppol EHF (ready for the 2027 mandate), free "Lite" AI in Norway/EEA, free SAF-T export, public source code, and direct Altinn filings (VAT, AS and ENK tax returns, RF-1086, and annual accounts). If you prefer 100% manual bookkeeping without AI, sister program Kronel is also NOK 0 forever. Small AS companies without staff needing phone support or B2C eFaktura/postal mail can look at Gratisregnskap.no, while Easypeasy includes bank feeds at NOK 0 but charges NOK 1,290–1,590/yr for year-end and lacks payroll.',
  'Hvilke gratis regnskapsprogrammer finnes i Norge i 2027?':
    'Which free accounting programs exist in Norway in 2027?',
  'De viktigste alternativene i Norge i 2027 er Myntos (permanent 0 kr for AS, ENK, holding og forening med bokføring, 0 kr Peppol EHF, lønn, mva, skattemelding, RF-1086, årsregnskap, gratis KI «Lite», gratis SAF-T og offentlig kildekode), søsterprogrammet Kronel (permanent 0 kr, 100 % manuelt uten KI), Gratisregnskap.no (0 kr i grunnpakke for mindre foretak, uten lønn og ENK-skattemelding), Easypeasy (0 kr grunnprogram med bankhenting, betalt årsoppgjør 1 290–1 590 kr/år og Autopilot KI) og Regnio (0 kr i manuell kjerne for inntil 2 selskaper, 2–10 kr per bruk for KI, e-postfaktura og SAF-T). I tillegg har ReAI en gratis PDF-fakturagenerator og betalte bilagspakker fra 500 kr/år, og Excel/LibreOffice er lovlig for enkle ENK med under 600 bilag.':
    'The main options in Norway in 2027 are Myntos (permanent NOK 0 for AS, ENK, holding, and associations with bookkeeping, NOK 0 Peppol EHF, payroll, VAT, tax returns, RF-1086, annual accounts, free "Lite" AI, free SAF-T, and public source code), sister program Kronel (permanent NOK 0, 100% manual without AI), Gratisregnskap.no (NOK 0 base plan for smaller businesses, without payroll and ENK tax returns), Easypeasy (NOK 0 core with bank feed, paid year-end NOK 1,290–1,590/yr and Autopilot AI), and Regnio (NOK 0 manual core for up to 2 companies, NOK 2–10 per use for AI, email invoices, and SAF-T). In addition, ReAI offers a free PDF generator and paid voucher tiers from NOK 500/yr, while Excel/LibreOffice remains legal for simple ENK businesses with under 600 vouchers.',
  'Hva betyr kravet om e-faktura (EHF) fra 1. januar 2027 for gratis programmer?':
    'What does the 1 January 2027 e-invoicing (EHF) mandate mean for free programs?',
  'Fra 1. januar 2027 skal bokføringspliktige bedrifter som selger til andre bedrifter registrert i ELMA sende strukturert elektronisk faktura (EHF / Peppol BIS Billing 3.0). Vanlig PDF på e-post oppfyller ikke kravet for B2B-salg, noe som betyr at Excel og rene PDF-fakturaverktøy ikke lenger strekker til for bedriftskunder. I Myntos er både sending og mottak av Peppol EHF 100 % gratis uten stykkpris og uten EHF-grense.':
    'From 1 January 2027, bookkeeping-obligated businesses selling to other businesses registered in ELMA must send structured e-invoices (EHF / Peppol BIS Billing 3.0). Plain PDF by email does not satisfy B2B rules, so Excel and PDF-only generators are no longer enough for business customers. In Myntos, both sending and receiving Peppol EHF are 100% free with no per-invoice fee and no EHF limit.',
  'Ja. Norsk bokføringslov stiller krav til hva som bokføres, dokumentasjon (bilag i fem år), sporbarhet og rapportering, ikke til at programvaren må koste penger. For små enkeltmannsforetak (ENK) med færre enn 600 bilag i året er regneark (Excel/LibreOffice) fortsatt lovlig etter bokføringsforskriften § 7-1, men det støtter verken EHF for B2B-salg eller direkte innlevering til Altinn. Aksjeselskaper må uansett bruke et sluttbrukersystem for skattemelding, RF-1086 og årsregnskap.':
    'Yes. Norwegian bookkeeping law governs what must be recorded, retention (five years), traceability, and reporting, not whether software costs money. For small sole proprietorships (ENK) with fewer than 600 vouchers a year, spreadsheets (Excel/LibreOffice) remain legal under Bookkeeping Regulations § 7-1, though they support neither B2B EHF nor direct Altinn filing. Limited companies (AS) must use an accounting system to file tax returns, RF-1086, and annual accounts.',
  'Et gratis fakturaprogram (som Debet Faktura, INV24 eller ReAIs nettgenerator) lar deg lage og sende enkle PDF-fakturaer, men gjør ikke selve regnskapet. Et fullverdig norsk regnskapsprogram som Myntos håndterer dobbel bokføring etter NS 4102, bilagsarkiv, inngående og utgående mva, Peppol EHF, bankavstemming, resultat, balanse, SAF-T-eksport og direkte innlevering til Altinn og Skatteetaten.':
    'A free invoicing tool (such as Debet Faktura, INV24, or ReAI’s web generator) lets you create simple PDF invoices, but does not keep the books. A full Norwegian accounting program like Myntos handles NS 4102 double-entry bookkeeping, receipt archiving, input and output VAT, Peppol EHF, bank reconciliation, profit and loss, balance sheet, SAF-T export, and direct Altinn and Skatteetaten filings.',
  'Kan et aksjeselskap (AS) eller enkeltmannsforetak (ENK) bruke et gratis regnskapsprogram?':
    'Can a limited company (AS) or sole proprietorship (ENK) use free accounting software?',
  'Ja, så lenge programmet støtter alle de lovpålagte innleveringene for selskapsformen din. I Myntos er hele årshjulet inkludert til 0 kr for både AS og ENK (enkeltpersonforetak / enkeltmannsforetak): løpende bokføring, faktura med 0 kr EHF og KID, lønn og a-melding (A02/A03/A07), mva-melding, kjørebok, næringsspesifikasjon og skattemelding, pluss aksjeeierbok, RF-1086 og årsregnskap (RR-0002) for AS.':
    'Yes, provided the program supports every statutory filing required for your company form. In Myntos, the entire annual cycle is included at NOK 0 for both AS and ENK: bookkeeping, invoicing with NOK 0 EHF and KID, payroll and A-melding (A02/A03/A07), VAT return, mileage log, business specification and tax return, plus shareholder register, RF-1086, and annual accounts (RR-0002) for AS.',
  'Vanlige tilleggskostnader i markedet er årsoppgjør og skattemelding (990–1 590 kr/år hos blant annet Fiken, Tripletex og Easypeasy), stykkpris på EHF, B2C eFaktura, e-postfaktura eller SAF-T-eksport, lønnsmodul per ansatt, samt dyre KI-abonnementer. I Myntos er hele kjerneregnskapet, lønn, direkte nettbutikk- og kassekoblinger, filbasert bankavstemming (camt.053/OCR/pain.001), sending og mottak av EHF over Peppol, SAF-T-eksport og alle offentlige innleveringer 0 kr for alltid; valgfrie planer (fra 49 kr/mnd eks. mva) gir større KI-modeller og direkte PSD2-bankkobling (utgående PSD2-betalinger koster 2,50 kr innenlands, 5,00 kr lønn og 0 kr utland eks. mva, fakturert månedlig ved 100 kr).':
    'Common extra costs in the market include year-end and tax returns (NOK 990–1,590/yr at Fiken, Tripletex, Easypeasy, and others), per-item fees on EHF, B2C eFaktura, email invoices, or SAF-T export, per-employee payroll fees, and expensive AI subscriptions. In Myntos, core bookkeeping, payroll, live webshop and POS connectors, file-based bank reconciliation (camt.053/OCR/pain.001), sending and receiving Peppol EHF, SAF-T export, and all public filings are NOK 0 forever; optional plans (from NOK 49/mo excl. VAT) add larger AI models and live PSD2 bank sync (outgoing PSD2 payments cost NOK 2.50 domestic, NOK 5.00 domestic salary, and NOK 0 international excl. VAT, invoiced monthly at NOK 100).',
  'Myntos selger ikke data, viser ingen annonser inne i regnskapet og trener ikke KI-modeller på bøkene dine. Løpende driftskostnader for valgfrie store KI-modeller og direkte PSD2-bankkobling dekkes av bedrifter som frivillig velger en KI-plan (fra 49 kr/mnd eks. mva). Kildekoden er offentlig under Elastic License 2.0, slik at du også kan ettergå programmet eller drifte det selv uten avtale med oss.':
    'Myntos never sells data, shows no ads inside the books, and never trains AI models on your accounting data. Ongoing costs for optional larger AI models and live PSD2 bank integration are funded by businesses that voluntarily choose an AI plan (from NOK 49/mo excl. VAT). The source code is public under Elastic License 2.0, so you can audit the code or self-host it with no agreement with us.',
  'Om oversikten og redaksjonell åpenhet': 'About this overview and editorial transparency',
  'Denne siden er skrevet og vedlikeholdt av': 'This page is written and maintained by',
  '(org.nr. 938 193 045 MVA, Trondheim), som utvikler både':
    '(org. no. 938 193 045 MVA, Trondheim), which develops both',
  'og søsterprogrammet': 'and its sister program',
  '. Fordi vi selv er leverandør i tabellen, stiller vi ekstra strenge krav til etterprøvbarhet: alle priser er kontrollert mot konkurrentenes egne offentlige prissider per 17. desember 2026, og funksjoner Myntos mangler (som B2C eFaktura, AvtaleGiro, brevpost og egen mobilapp) står oppført like tydelig som fordelene.':
    '. Because we are a provider in this table ourselves, we hold every claim to strict verifiability: all prices were checked against each provider’s public pricing pages on 17 December 2026, and capabilities Myntos lacks (such as B2C eFaktura, AvtaleGiro, postal mail, and a native mobile app) are stated as plainly as the advantages.',
  'Ser du en utdatert pris eller noe som bør rettes? Send en kort e-post til':
    'Spotted an outdated price or something to correct? Send a brief email to',
  ', så oppdaterer vi tabellen.': ', and we will update the table.',
  'Priser, lovkrav og funksjonsoversikter er kontrollert mot kildene under per 17. desember 2026. Leverandørenes priser endrer seg over tid, så sjekk alltid deres egne prissider før du velger.':
    'Prices, statutory rules, and feature coverage were verified against the sources below on 17 December 2026. Provider prices change over time, so always check their own pricing pages before deciding.',
  'Revisorforeningen: E-faktura (EHF) mellom bedrifter fra 1. januar 2027':
    'Revisorforeningen: B2B e-invoicing (EHF) from 1 January 2027',
  'Easypeasy: funksjoner og priser': 'Easypeasy: features and pricing',
  'ReAI: priser og bilagspakker': 'ReAI: pricing and voucher tiers',
  'ReAI: gratis fakturagenerator og funksjoner': 'ReAI: free invoice generator and features',

  // --- /regnskapsprogram/* (index, ENK, Forening, Landbruk) ---
  'Regnskapsprogram etter selskapsform: AS, ENK og holding | Myntos':
    'Accounting software by company type: AS, ENK, and holding | Myntos',
  'Velg regnskapsprogram etter selskapsform': 'Choose accounting software by company type',
  'Kravene til bokføring, e-faktura (EHF), skattemelding og årsoppgjør varierer mellom aksjeselskap, enkeltpersonforetak (enkeltmannsforetak), holdingselskap, foreninger og gårdsbruk. Velg selskapsformen din under for å se hvilke oppgaver Myntos dekker til 0 kr.':
    'Requirements for bookkeeping, e-invoicing (EHF), tax returns, and year-end filings vary across limited companies (AS), sole proprietorships (ENK), holding companies, associations, and farms. Pick your entity type below to see what Myntos covers at NOK 0.',
  'Bilag med KI-tolkning, faktura med EHF og KID, ENK-kjørebok, mva-melding og næringsspesifikasjon for enkeltmannsforetak til 0 kr.':
    'AI receipt reading, EHF and KID invoicing, ENK mileage log, VAT return, and business tax specification for sole proprietorships at NOK 0.',
  'Medlemsregister, samlefakturering av kontingent (mva-kode 0), gaveregister (§ 6-50), momskompensasjon og årsmøteregnskap til 0 kr.':
    'Member register, batch dues invoicing (VAT code 0), gift register (§ 6-50), VAT compensation, and annual-meeting accounts at NOK 0.',
  'Les mer om Forening og lag →': 'Read more about associations & clubs →',
  'Valgfritt landbrukstillegg på vanlig kontoplan: NIBIO-kontoer, 25 % mva på råmelk/slakt/korn, avregninger, buskap og årlig mva-melding til 0 kr.':
    'Optional farming add-on on standard chart of accounts: NIBIO accounts, 25% VAT on raw milk/slaughter/grain, settlements, livestock, and annual VAT return at NOK 0.',
  'Les mer om Landbruk og gårdsbruk →': 'Read more about farming & agriculture →',
  'Kort oversikt over lovkrav per selskapsform': 'Quick overview of legal requirements by company type',
  'Lovkrav, innleveringer og pris i Myntos per norsk selskapsform':
    'Legal requirements, filings, and Myntos pricing by Norwegian company type',
  Plikter: 'Obligations',
  'Typiske oppgaver': 'Typical filings & tasks',
  'Full bokførings- og regnskapsplikt': 'Full bookkeeping and statutory accounts obligation',
  'Mva-melding, a-melding, RF-1086, skattemelding og årsregnskap (RR-0002)':
    'VAT return, A-melding, RF-1086, tax return, and annual accounts (RR-0002)',
  'Bokføringsplikt (regneark lovlig under 600 bilag)':
    'Bookkeeping obligation (spreadsheets legal under 600 vouchers)',
  'Mva-melding (over 50 000 kr) og næringsspesifikasjon til Skatteetaten':
    'VAT return (above NOK 50,000) and business tax specification to Skatteetaten',
  'Regnskapsplikt som AS, ofte få bilag i året': 'Full AS accounts obligation, often few annual vouchers',
  'RF-1086, skattemelding med fritaksmetoden og årsregnskap (RR-0002)':
    'RF-1086, tax return with participation exemption, and annual accounts (RR-0002)',
  'Bokføringsplikt ved næring eller over terskler':
    'Bookkeeping obligation for business activity or above thresholds',
  'Medlemskontingent, gaveinnberetning, momskompensasjon og årsmøteregnskap':
    'Membership dues, gift reporting, VAT compensation, and annual-meeting accounts',
  'Bokføringsplikt med NIBIO-kontoer og landbruks-mva':
    'Bookkeeping with NIBIO accounts and agricultural VAT rates',
  'Årlig mva-melding for primærnæring, avregninger, buskap, jordbrukskonto/tømmerkonto og SAF-T':
    'Annual primary-sector VAT return, dairy/slaughter settlements, livestock, farm/timber equalisation accounts, and SAF-T',
  'Regnskapsprogram for Forening og lag': 'Accounting software for associations & clubs',
  'Regnskapsprogram for Landbruk og gårdsbruk': 'Accounting software for farming & agriculture',
  'Gratis regnskapsprogram for ENK (enkeltmannsforetak) | Myntos':
    'Free accounting software for ENK (sole proprietorship) | Myntos',
  'Driver du enkeltpersonforetak (ofte kalt enkeltmannsforetak eller ENK) ved siden av jobb eller på heltid, slipper du både manuelle Excel-ark og dyre årsabonnementer. Myntos gir deg komplett regnskap, faktura med EHF, mva-melding og skattemelding med næringsspesifikasjon for ENK til 0 kr for alltid.':
    'Whether you run a sole proprietorship (ENK) alongside a job or full-time, you can skip manual spreadsheets and costly subscriptions. Myntos gives you full bookkeeping, EHF invoicing, VAT returns, and ENK business tax specifications for NOK 0 forever.',
  'Er enkeltmannsforetak og enkeltpersonforetak det samme?':
    'Are "enkeltmannsforetak" and "enkeltpersonforetak" the same thing?',
  'Ja. Enkeltpersonforetak (ENK) er den offisielle betegnelsen i Enhetsregisteret og bokføringsloven, mens enkeltmannsforetak er det vanlige dagligordet for samme selskapsform. Myntos dekker hele regnskapet, EHF-fakturering, kjørebok, mva-melding og næringsspesifikasjon for enkeltmannsforetak til 0 kr for alltid.':
    'Yes. Enkeltpersonforetak (ENK) is the official legal name in Norway’s Central Coordinating Register and Bookkeeping Act, while enkeltmannsforetak is the common everyday term for the exact same sole proprietorship form. Myntos covers full bookkeeping, EHF invoicing, mileage log, VAT returns, and business tax specification for ENK at NOK 0 forever.',

  // Forening
  'Gratis regnskapsprogram for forening og lag | Myntos':
    'Free accounting software for associations and clubs | Myntos',
  'Regnskapsprogram for forening og idrettslag (0 kr) | Myntos':
    'Accounting software for associations & sports clubs (NOK 0) | Myntos',
  'Regnskapsprogram for forening og idrettslag':
    'Accounting software for associations & sports clubs',
  'Forening og lag · 0 kr for alltid': 'Associations & clubs · NOK 0 forever',
  'Frivillige lag, idrettslag, velforeninger og organisasjoner bør bruke medlemskontingenten på aktivitet, ikke dyre programvarelisenser. Myntos gir hele foreningen regnskap, medlemsregister, kontingentfakturering, gaveinnberetning og beregning av momskompensasjon til 0 kr for alltid.':
    'Voluntary clubs, sports clubs, neighbourhood associations, and non-profits should spend membership dues on activities, not expensive software licences. Myntos gives your organisation bookkeeping, member register, dues invoicing, gift reporting, and VAT compensation calculations for NOK 0 forever.',
  'Dette får du til 0 kr for Forening og lag': 'What you get for NOK 0 for associations & clubs',
  'Medlemsregister med medlemsnummer, kategorier og samlefakturering av årskontingent med mva-kode 0 (unntatt mva)':
    'Member register with member numbers, tiers, and batch invoicing of annual dues with VAT code 0 (VAT exempt)',
  'Gaveregister med automatisk beregning av gaveinnberetning etter skatteloven § 6-50 (CSV og XML-eksport, med maskerte fødselsnumre)':
    'Gift register with automatic gift-deduction reporting under Tax Act § 6-50 (CSV and XML export, with masked national IDs)',
  'Kalkulator for momskompensasjon etter forenklet modell rett fra foreningens bokførte kostnader':
    'Simplified-model VAT compensation calculator fed directly from the association’s booked expenses',
  'Faktura med KID og 100 % gratis EHF over Peppol til sponsorer, kommuner og bedrifter':
    'Invoices with KID and 100% free Peppol EHF to sponsors, municipalities, and companies',
  'Flere brukere uten tillegg: gi kasserer, styreleder og valgt revisor hver sin rolle':
    'Multiple users at no extra fee: give the treasurer, chair, and elected auditor their own roles',
  'Enkel lønn, styrehonorar og a-melding dersom foreningen har lønnede oppdrag eller ansatte':
    'Simple payroll, board fees, and A-melding if the association pays wages or stipends',
  'Resultatregnskap, balanse, bilagsarkiv og budsjett klart til årsmøtet':
    'Profit and loss, balance sheet, receipt archive, and budget ready for the annual general meeting',
  'Full SAF-T-eksport og ZIP-arkiv så neste kasserer tar over uten innlåsing':
    'Full SAF-T export and ZIP archive so the next treasurer can take over with zero lock-in',
  'Lovpålagte oppgaver for Forening og lag i Myntos':
    'Annual tasks for associations & clubs in Myntos',
  'Løpende bokføring og bilagsarkiv': 'Ongoing bookkeeping and receipt archive',
  'Ajourført gjennom året (oppbevares i 5 år)': 'Updated throughout the year (retained for 5 years)',
  'Dobbel bokføring med bilagsarkiv i EØS og lesetilgang for valgt revisor (0 kr)':
    'Double-entry bookkeeping with EEA receipt archive and read-only access for the elected auditor (NOK 0)',
  'Gaveinnberetning til Skatteetaten (for godkjente organisasjoner)':
    'Gift reporting to Skatteetaten (approved organisations)',
  '20. januar': '20 January',
  'Gaveregister med 500 kr minstegrense, 25 000 kr tak og ferdig CSV/XML-eksport (0 kr)':
    'Gift register with NOK 500 minimum, NOK 25,000 cap, and ready CSV/XML export (NOK 0)',
  'Årsmøteregnskap (resultat og balanse)': 'Annual general meeting accounts (P&L and balance sheet)',
  'Før ordinært årsmøte (typisk vår)': 'Before the annual general meeting (typically spring)',
  'Ferdig resultatregnskap, balanse, hovedbok og budsjettsammenligning i PDF/CSV (0 kr)':
    'Ready profit and loss, balance sheet, general ledger, and budget variance in PDF/CSV (NOK 0)',
  'Søknad om momskompensasjon (Lotteri- og stiftelsestilsynet)':
    'VAT compensation application (Norwegian Gaming and Foundation Authority)',
  '1. september': '1 September',
  'Innebygd beregning etter forenklet modell basert på regnskapets driftskostnader (0 kr)':
    'Built-in simplified-model calculation based on booked operating expenses (NOK 0)',
  'Mange små lag og foreninger betaler 2 000–4 500 kr i året for regnskaps- og fakturaprogram, i tillegg til betaling per ekstra styremedlem. I Myntos er alt 0 kr for alltid, også med hele styret og valgt revisor inne samtidig.':
    'Many small clubs and associations pay NOK 2,000–4,500 a year for accounting and invoicing software, plus extra user seats for board members. In Myntos everything is NOK 0 forever, even with the entire board and auditor signed in.',
  'Privat B2C eFaktura og AvtaleGiro er planlagt tidlig i 2027 (fysisk brevpost i løpet av 2027); allerede i dag støtter Myntos faktura på e-post med KID, 0 kr EHF til bedrifter og kommuner, og direkte Vipps MobilePay-kobling til 0 kr.':
    'Consumer B2C eFaktura and AvtaleGiro are planned for early 2027 (physical postal mail in 2027); today Myntos already supports email invoices with KID, NOK 0 EHF to companies and municipalities, and direct Vipps MobilePay integration at NOK 0.',
  'Vanlige spørsmål om regnskap for Forening og lag':
    'Frequently asked questions about accounting for associations & clubs',
  'Er Myntos gratis for idrettslag, velforeninger og frivillige organisasjoner?':
    'Is Myntos free for sports clubs, neighbourhood associations, and non-profits?',
  'Ja. Foreningsmodulen med medlemsregister, samlefakturering av kontingent, gaveregister, momskompensasjon og hele regnskapsprogrammet er 0 kr for alltid, uansett antall medlemmer og styrebrukere.':
    'Yes. The association module with member register, batch dues invoicing, gift register, VAT compensation, and the full accounting system are NOK 0 forever, regardless of member or board user count.',
  'Kan både kasserer, styreleder og valgt revisor logge inn samtidig?':
    'Can the treasurer, board chair, and elected auditor all sign in?',
  'Ja. Du inviterer styremedlemmer og revisor med hver sin rolle (for eksempel eier, medlem eller leser) uten ekstra kostnad. Når en ny kasserer tar over etter årsmøtet, overføres tilgangen uten å miste historikken.':
    'Yes. Invite board members and the auditor with individual roles (owner, member, or viewer) at no cost. When a new treasurer takes over after the AGM, access transfers without losing history.',
  'Når må en forening registrere seg for merverdiavgift?':
    'When must an association register for VAT?',
  'Veldedige og allmennyttige organisasjoner har en forhøyet mva-grense på 140 000 kr i avgiftspliktig omsetning over tolv måneder (mot 50 000 kr for vanlige bedrifter). Rene medlemskontingenter er unntatt mva og føres med mva-kode 0.':
    'Charitable and non-profit organisations have a higher VAT threshold of NOK 140,000 in taxable turnover over twelve months (versus NOK 50,000 for regular businesses). Pure membership dues are exempt from VAT and posted with VAT code 0.',

  // Landbruk
  'Gratis regnskapsprogram for landbruk og gårdsbruk | Myntos':
    'Free accounting software for farming and agriculture | Myntos',
  'Regnskapsprogram for landbruk og gårdsbruk (0 kr) | Myntos':
    'Accounting software for farming and agriculture (NOK 0) | Myntos',
  'Regnskapsprogram for landbruk og gårdsbruk':
    'Accounting software for farming and agriculture',
  'Landbruk og gårdsbruk · 0 kr for alltid': 'Farming & agriculture · NOK 0 forever',
  'Tradisjonelle landbruksprogrammer koster ofte mange tusen kroner i året, og vanlige systemer blander lett mva-satser på meieri- og slakteavregninger. Myntos har et valgfritt landbrukstillegg med NIBIO-kontoer, riktige 25 %-satser og årlig primærnærings-mva til 0 kr.':
    'Traditional farm accounting programs often cost thousands of kroner per year, while generic tools mix up VAT rates on dairy and slaughterhouse settlements. Myntos includes an optional farming add-on with NIBIO accounts, accurate 25% rates, and annual primary-sector VAT returns for NOK 0.',
  'Dette får du til 0 kr for Landbruk og gårdsbruk':
    'What you get for NOK 0 for farming & agriculture',
  'Valgfritt landbrukstillegg som aktiveres automatisk på næringskode 01 (jordbruk) og 02 (skogbruk), uten å låse kontoplanen':
    'Optional farming add-on enabled automatically for NACE codes 01 (agriculture) and 02 (forestry) without locking your chart of accounts',
  'NIBIO-kontoer (Landbrukets kodesystem) på NS 4102-format for melk, slakt, livdyr, korn, skogsvirke (3094) og skogfond (7761/3910)':
    'NIBIO farm accounts on NS 4102 four-digit format for milk, slaughter, livestock, grain, timber (3094), and forestry fund (7761/3910)',
  'Riktige landbruks-mva-satser: 25 % på råmelk til meieri, slakt, livdyr, korn og distriktstilskudd (unngår feil 15 %-føring)':
    'Correct farm VAT rates: 25% on raw milk to dairies, slaughter, livestock, grain, and regional subsidies (preventing incorrect 15% food-VAT entries)',
  'Bilagsleser som gjenkjenner avregningsoppgaver fra meieri og slakteri (for eksempel Tine og Fatland) som salg på nettobeløp':
    'Document reader that recognises dairy and slaughterhouse settlements (such as Tine and Fatland) as sales on net payout',
  'Årlig mva-melding for primærnæring og to mva-meldinger med forholdsmessig fradrag kontrollert hos Skatteetaten og levert rett gjennom Altinn (0 kr)':
    'Annual primary-sector VAT return and dual VAT returns with proportional input VAT deduction validated by Skatteetaten and filed directly via Altinn (NOK 0)',
  'Buskapsoversikt (/buskap/), private uttak (/private-uttak/), jordbrukskonto, tømmerkonto og jordbruksfradrag med ektefellefordeling i ENK-næringsspesifikasjonen':
    'Livestock register (/buskap/), private withdrawals (/private-uttak/), farm income equalisation (jordbrukskonto), timber account (tømmerkonto), and agricultural allowance with spouse split in the ENK business specification',
  'SAF-T-import som også leser kontoer og historikk fra Tripletex landbruk, Fiken og Duett':
    'SAF-T import that also reads accounts and history from Tripletex Landbruk, Fiken, and Duett',
  'Inviter landbruksregnskapsfører rett inn i bøkene med egen rolle til 0 kr':
    'Invite an agricultural accountant straight into the books with their own role at NOK 0',
  'Lovpålagte oppgaver for Landbruk og gårdsbruk i Myntos':
    'Statutory tasks for farming & agriculture in Myntos',
  'Årlig mva-melding for primærnæring': 'Annual primary-sector VAT return',
  '10. april (påfølgende år)': '10 April (following year)',
  'Bygges fra hovedboken, kontrolleres hos Skatteetaten og leveres via Altinn (0 kr)':
    'Built from the general ledger, validated with Skatteetaten, and filed via Altinn (NOK 0)',
  'Buskapstelling ved årsslutt': 'Year-end livestock count',
  'Egen oversikt for dyrehold og beholdning under Buskap i regnskapet (0 kr)':
    'Dedicated livestock overview under Buskap in the accounting workspace (NOK 0)',
  'Skattemelding med næringsspesifikasjon (ENK/AS)': 'Tax return with business specification (ENK/AS)',
  'Næringsspesifikasjon med buskap, jordbrukskonto, tømmerkonto og jordbruksfradrag, pluss SAF-T-eksport til regnskapsfører (0 kr)':
    'Business specification with livestock, farm equalisation account, timber account, and agricultural allowance, plus SAF-T export for your accountant (NOK 0)',
  'Gårdsbruk og småbruk betaler ofte 4 000–8 000 kr i året for landbruksprogram og regnskapsmodul. Med Myntos er løpende bokføring, NIBIO-kontoer, avregninger, årlig mva-melding og regnskapsførertilgang 0 kr for alltid.':
    'Farms often pay NOK 4,000–8,000 a year for agricultural software and accounting modules. With Myntos, ongoing bookkeeping, NIBIO accounts, settlements, annual VAT returns, and accountant access are NOK 0 forever.',
  'Direkte integrasjon mot Landbrukets Dataflyt (avregninger, tilskudd og rapporter til bank/NIBIO), automatisk splitt på flere driftsenheter i samme ENK samt automatisk skysynk til OneDrive/SharePoint er ikke bygget. Mange bønder bruker Myntos til løpende føring, mva-melding, buskap og landbruksskjemaer, og inviterer landbruksregnskapsfører inn for avsluttende kontroll.':
    'Direct Landbrukets Dataflyt integration (settlements, subsidies, and bank/NIBIO reports), automatic splitting across multiple farm operating units within one ENK, and automatic cloud sync to OneDrive/SharePoint are not built. Many farmers use Myntos for day-to-day bookkeeping, VAT returns, livestock, and agricultural schedules, and invite an agricultural accountant in for final review.',
  'Vanlige spørsmål om regnskap for Landbruk og gårdsbruk':
    'Frequently asked questions about farming & agriculture accounting',
  'Hvorfor har Myntos egne landbrukskategorier for melk og slakt?':
    'Why does Myntos have dedicated farming categories for milk and slaughter?',
  'Råmelk levert til meieri, slaktedyr og korn skal føres med 25 % mva etter Merverdiavgiftshåndboken, ikke 15 % matmoms. Landbrukstillegget i Myntos bruker NIBIOs kontonumre og riktig 25 %-sats automatisk, og gjenkjenner avregninger som salgsinntekt.':
    'Raw milk delivered to a dairy, slaughter animals, and grain carry 25% VAT under Norwegian VAT rules, not the 15% retail food rate. The farming add-on in Myntos uses NIBIO account numbers and the right 25% rate automatically, recognising settlements as sales revenue.',
  'Må jeg bytte hele kontoplanen hvis jeg driver gård ved siden av annen næring?':
    'Do I have to replace my whole chart of accounts if I farm alongside another business?',
  'Nei. Landbruk i Myntos er et valgfritt tillegg som legger til NIBIOs bladkontoer ved siden av standard NS 4102, og NIBIOs avdelinger (10 Finans, 20 Jordbruk, 30 Skogbruk) føres som avdeling på bilagene.':
    'No. Farming in Myntos is an optional add-on that appends NIBIO leaf accounts beside standard NS 4102, while NIBIO departments (10 Finance, 20 Agriculture, 30 Forestry) are tracked as voucher departments.',
  'Kan jeg flytte gårdsregnskapet fra Tripletex eller Duett via SAF-T?':
    'Can I migrate my farm books from Tripletex or Duett via SAF-T?',
  'Ja. Myntos leser SAF-T-filer fra Tripletex landbruk (inkludert NIBIO-avdeling og driftskreditt på konto 2390) og andre norske programmer, slik at du kan prøve med dine egne tall før du bestemmer deg.':
    'Yes. Myntos reads SAF-T files from Tripletex Landbruk (including NIBIO department codes and farm credit facility on account 2390) and other Norwegian programs so you can test with your own books first.',

};

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: [
    ...COMPARE_LINK_PATTERNS,...GEO_DATE_PATTERNS, KR_AMOUNT_PATTERN],
};

export default bundle;
