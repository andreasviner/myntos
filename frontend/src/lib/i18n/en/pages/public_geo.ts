/**
 * English translation bundle for the GEO/SEO public pages:
 * /gratis-regnskapsprogram/, /regnskapsprogram/*, /ordbok/*, and the expanded
 * /sammenlign/* comparisons (Conta, PowerOffice Go, Visma eAccounting, Gratisregnskap.no).
 */

import type { PatternRule, TranslationBundle } from '../../types';
import { GLOSSARY_SHARED_EXACT, GLOSSARY_TERM_TITLES_EN } from './glossary_shared';

const EXACT: Record<string, string> = {
  ...GLOSSARY_SHARED_EXACT,

  // ===========================================================================
  // /gratis-regnskapsprogram/ — Overview of free accounting programs in Norway
  // ===========================================================================
  'Gratis regnskapsprogram i Norge (2026): oversikt | Myntos':
    'Free accounting software in Norway (2026): overview | Myntos',
  'Oppdatert 3. desember 2026': 'Updated 3 December 2026',
  'Gratis regnskapsprogrammer i Norge (2026)': 'Free accounting programs in Norway (2026)',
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
  '(0 kr i grunnpakke for mindre foretak, men uten lønn og ENK-skattemelding). I tillegg er':
    '(NOK 0 base plan for smaller businesses, but without payroll and ENK tax returns). In addition,',
  'gratis i betaperioden, mens': 'is free during its beta period, while',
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
  '0 kr for alltid for hele regnskapsprogrammet. Valgfrie KI-planer fra 49 kr/mnd eks. mva for større KI-modeller (grunnivået «Lite» er 0 kr).':
    'NOK 0 forever for the full accounting program. Optional AI plans from NOK 49/mo excl. VAT for larger AI models (base tier "Lite" is NOK 0).',
  'Dobbel bokføring, bilagsarkiv, faktura og EHF (inntil 100/mnd gratis), lønn med a-melding, timelister, reiseregning, mva-melding, skattemelding (AS og ENK), RF-1086, årsregnskap (RR-0002), SAF-T og offentlig kildekode.':
    'Double-entry bookkeeping, receipt archive, invoicing and EHF (up to 100/mo free), payroll with A-melding, timesheets, travel expenses, VAT return, tax return (AS and ENK), RF-1086, annual accounts (RR-0002), SAF-T, and public source code.',
  'Ingen direkte bankkobling ennå: bankavstemming skjer via opplastet camt.053-fil og betalinger via pain.001-fil. Ingen B2C eFaktura eller brevpost ennå.':
    'No direct bank connection yet: bank reconciliation uses uploaded camt.053 files and payments use pain.001 files. No B2C eFaktura or postal mail yet.',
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
  'Gratis i betaperiode': 'Free during beta',
  'Gratis kjerneregnskap i betaperioden uten kredittkort. Enkelte utvidede KI-funksjoner bruker kreditter.':
    'Free core accounting during the beta period without a credit card. Some extended AI features use credits.',
  'Norsk kontoplan (NS 4102), KI-støttet bilagsføring, faktura, bankavstemming, mva-rapportering og SAF-T for AS og ENK, samt egen helsemodul.':
    'Norwegian chart of accounts (NS 4102), AI-assisted bookkeeping, invoicing, bank reconciliation, VAT reporting, and SAF-T for AS and ENK, plus a clinic module.',
  'Gratisvilkårene gjelder betaperioden; langsiktig prismodell etter beta er ikke låst til 0 kr. Lukket kildekode.':
    'Free terms apply during the beta period; long-term post-beta pricing is not locked at NOK 0. Closed source.',
  'AS og ENK som vil teste et nyere KI-program i beta og er åpne for at prismodellen kan endre seg senere.':
    'AS and ENK businesses willing to test a newer AI program in beta and open to pricing changing later.',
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
  'Bedrifter som prioriterer direkte bankkobling, ferdige nettbutikkintegrasjoner eller bransjemoduler over 0 kr i pris.':
    'Businesses prioritising direct bank feeds, turnkey webshop connectors, or industry modules over NOK 0 pricing.',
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
  'Gratis regnskapsprogram for ENK': 'Free accounting software for ENK',
  'Enkeltpersonforetak får dobbel bokføring, bilag, faktura med EHF, kjørebok, mva-melding og næringsspesifikasjon rett til Skatteetaten for 0 kr.':
    'Sole proprietorships (ENK) get double-entry bookkeeping, receipts, EHF invoicing, mileage log, VAT returns, and business specification straight to Skatteetaten for NOK 0.',
  'Les om regnskap for ENK →': 'Read about accounting for ENK →',
  'Gratis regnskapsprogram for holdingselskap': 'Free accounting software for holding companies',
  'Et holdingselskap med få bilag i året burde ikke betale 4 000–6 000 kr i programvare. Myntos støtter fritaksmetoden, verdipapirer, RF-1086 og RR-0002 til 0 kr.':
    'A holding company with a handful of vouchers a year should not pay NOK 4,000–6,000 for software. Myntos supports the participation exemption, securities, RF-1086, and RR-0002 for NOK 0.',
  'Les om regnskap for holding →': 'Read about accounting for holding companies →',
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
  'Hvilke gratis regnskapsprogrammer finnes i Norge i 2026?':
    'What free accounting programs exist in Norway in 2026?',
  'De viktigste alternativene i Norge i 2026 er Myntos (permanent 0 kr for AS og ENK med bokføring, faktura/EHF, lønn, mva, skattemelding, RF-1086, årsregnskap og offentlig kildekode), søsterprogrammet Kronel (permanent 0 kr, 100 % manuelt uten KI), Gratisregnskap.no (0 kr i grunnpakke for mindre foretak, uten lønn og ENK-skattemelding) og Regnio (gratis i betaperioden). I tillegg finnes rene gratis fakturaprogrammer som Debet Faktura og INV24, samt manuell føring i Excel eller LibreOffice for små foretak med under 600 bilag i året.':
    'The main options in Norway in 2026 are Myntos (permanently NOK 0 for AS and ENK with bookkeeping, EHF invoicing, payroll, VAT, tax returns, RF-1086, annual accounts, and public source code), its sister program Kronel (permanently NOK 0, 100% manual without AI), Gratisregnskap.no (NOK 0 base plan for smaller businesses, without payroll and ENK tax returns), and Regnio (free during beta). There are also free invoice-only tools such as Debet Faktura and INV24, plus manual spreadsheets in Excel or LibreOffice for small businesses with under 600 vouchers a year.',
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
  'Vanlige tilleggskostnader i markedet er årsoppgjør og skattemelding (ofte 990–1 590 kr/år hos betalte leverandører), stykkpris på EHF, B2C eFaktura eller brevpost, lønnsmodul per ansatt, samt betalte KI-kreditter eller abonnement etter en betaperiode. I Myntos er hele regnskapsprogrammet, lønn, inntil 100 Peppol EHF per måned og alle offentlige innleveringer 0 kr for alltid; det eneste valgfrie tillegget er betalte KI-planer (fra 49 kr/mnd eks. mva) for større KI-modeller og høyere EHF-kvote.':
    'Common extra charges in the market are year-end and tax returns (often NOK 990–1,590/yr with paid vendors), per-item fees on EHF, B2C eFaktura or postal mail, per-employee payroll fees, and paid AI credits or subscriptions after a beta period. In Myntos the full accounting program, payroll, up to 100 Peppol EHF per month, and all statutory filings are NOK 0 forever; the only optional add-on is a paid AI plan (from NOK 49/mo excl. VAT) for larger AI models and higher EHF limits.',
  'Hvordan kan Myntos være 0 kr for alltid uten å selge data?':
    'How can Myntos be NOK 0 forever without selling data?',
  'Myntos selger ikke data, viser ingen annonser inne i regnskapet og trener ikke KI-modeller på bøkene dine. Løpende driftskostnader for valgfrie store KI-modeller og høye integrasjonsvolumer dekkes av bedrifter som frivillig velger en KI-plan (fra 49 kr/mnd eks. mva). Kildekoden er offentlig under Elastic License 2.0, slik at du også kan ettergå programmet eller drifte det selv uten avtale med oss.':
    'Myntos does not sell data, shows no ads inside the accounting app, and never trains AI models on your books. Running costs for optional large AI models and high integration volumes are covered by companies that voluntarily choose an AI plan (from NOK 49/mo excl. VAT). The source code is public under Elastic License 2.0, so you can also inspect or self-host it with no agreement with us.',
  'Hva mangler Myntos sammenlignet med betalte programmer som Fiken og Tripletex?':
    'What does Myntos lack compared with paid programs like Fiken and Tripletex?',
  'Den viktigste forskjellen i dag er direkte bankkobling (PSD2): i Myntos laster du opp kontoutskrift som camt.053-fil og eksporterer betalingsfiler som pain.001 i stedet for automatisk banksynkronisering. Fiken og Tripletex har også lengre fartstid og et større utvalg ferdige tredjepartsintegrasjoner mot nettbutikker og kassasystemer.':
    'The main difference today is a direct bank connection (PSD2): in Myntos you upload bank statements as camt.053 files and export payment batches as pain.001 instead of automatic bank syncing. Fiken and Tripletex also have a longer track record and more turnkey integrations with webshops and POS systems.',
  'Priser, lovkrav og funksjonsoversikter er kontrollert mot kildene under per 3. desember 2026. Leverandørenes priser endrer seg over tid, så sjekk alltid deres egne prissider før du velger.':
    'Prices, legal requirements, and feature lists were verified against the sources below as of 3 December 2026. Vendor prices change over time, so always check their own pricing pages before choosing.',
  'Lovdata: Bokføringsforskriften § 7-1 (regneark ved under 600 bilag)':
    'Lovdata: Bookkeeping Regulations § 7-1 (spreadsheets under 600 vouchers)',
  'Skatteetaten: Aksjonærregisteroppgaven (RF-1086) leveres via sluttbrukersystem':
    'Skatteetaten: Shareholder register return (RF-1086) filed via accounting system',
  'Skatteetaten: Skattemelding for næringsdrivende og selskaper':
    'Skatteetaten: Tax return for businesses and companies',
  'Gratisregnskap.no: funksjoner og priser': 'Gratisregnskap.no: features and pricing',
  'Regnio: regnskapsprogram og betavilkår': 'Regnio: accounting program and beta terms',
  'Tripletex: priser og transaksjonspriser': 'Tripletex: pricing and transaction fees',
  'Conta: priser': 'Conta: pricing',
  'Visma eAccounting: priser': 'Visma eAccounting: pricing',
  'Prøv Myntos gratis, uten kort og uten tidsfrist':
    'Try Myntos free, with no card and no time limit',
  'Opprett konto på et minutt, hent eventuelle tidligere år via SAF-T, og eksporter alt ut igjen når som helst.':
    'Create an account in a minute, import any earlier years via SAF-T, and export everything back out whenever you want.',

  // ===========================================================================
  // /regnskapsprogram/* — Legal-form landing pages (AS, ENK, Holding)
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
  'Aksjeselskap (AS) · 0 kr for alltid': 'Limited company (AS) · NOK 0 forever',
  'Gratis regnskapsprogram for aksjeselskap (AS)':
    'Free accounting software for limited companies (AS)',
  'Et lite aksjeselskap har mange lovpålagte innleveringer i løpet av året, og hos tradisjonelle leverandører koster abonnement, lønn og årsoppgjør raskt 4 000 til 6 000 kr i året. I Myntos er hele årshjulet for AS inkludert til 0 kr for alltid.':
    'A small Norwegian AS has many statutory filings each year, and with traditional vendors subscription, payroll, and year-end quickly cost NOK 4,000–6,000 a year. In Myntos the entire AS annual cycle is included for NOK 0 forever.',
  'Sammenlign gratis alternativer': 'Compare free alternatives',
  'Dette får du til 0 kr for Aksjeselskap (AS)': 'What you get for NOK 0 for a Limited company (AS)',
  'Dobbel bokføring etter NS 4102 med bilagsarkiv og innebygd KI i Norge og EU («Lite» er 0 kr)':
    'Double-entry bookkeeping under NS 4102 with receipt archive and built-in AI in Norway and the EU ("Lite" is NOK 0)',
  'Faktura med KID og EHF 3.0 over Peppol (inntil 100 sendte/mottatte EHF i måneden gratis)':
    'Invoicing with KID and EHF 3.0 over Peppol (up to 100 sent/received EHF per month free)',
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
  'Låneregister, utbytteføring, anleggsregister med saldoavskrivning, budsjett, timelister og SAF-T-eksport':
    'Loan register, dividend accounting, fixed-asset register with declining-balance depreciation, budgets, timesheets, and SAF-T export',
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
  'Det Myntos ikke har ennå, er direkte bankkobling (PSD2): kontoutskrifter lastes opp som camt.053-fil og utbetalinger eksporteres som pain.001-fil. Trenger du automatisk banksynkronisering eller bransjespesifikke partnerintegrasjoner, er Fiken eller Tripletex fortsatt et naturlig alternativ.':
    'What Myntos does not have yet is a direct bank connection (PSD2): bank statements are uploaded as camt.053 files and payments exported as pain.001 files. If you need automatic bank syncing or industry-specific partner connectors, Fiken or Tripletex remain natural options.',
  'Se hele listen over hva som ikke er bygget ennå →': 'See the full list of what is not built yet →',
  'Vanlige spørsmål om regnskap for Aksjeselskap (AS)':
    'Frequently asked questions about AS accounting',
  'Er det lov å føre regnskapet for et AS i et gratis program?':
    'Is it legal to keep books for an AS in a free program?',
  'Ja. Aksjeselskaper må følge bokføringsloven og regnskapsloven og levere skattemelding, RF-1086 og årsregnskap via et sluttbrukersystem, men loven stiller ingen krav om at programvaren må koste penger. Myntos er bygget rundt NS 4102, SAF-T og Skatteetatens API-er.':
    'Yes. Limited companies must follow the Bookkeeping Act and Accounting Act and file tax returns, RF-1086, and annual accounts via an accounting system, but the law does not require the software to cost money. Myntos is built around NS 4102, SAF-T, and Skatteetaten’s APIs.',
  'Koster årsoppgjøret for AS noe ekstra i Myntos?':
    'Does AS year-end filing cost extra in Myntos?',
  'Nei. Både skattemelding med næringsspesifikasjon, aksjonærregisteroppgave (RF-1086) og årsregnskap (RR-0002) til Regnskapsregisteret koster 0 kr i Myntos.':
    'No. The tax return with business specification, shareholder register return (RF-1086), and annual accounts (RR-0002) to Regnskapsregisteret all cost NOK 0 in Myntos.',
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
  'Enkeltpersonforetak (ENK) · 0 kr for alltid': 'Sole proprietorship (ENK) · NOK 0 forever',
  'Gratis regnskapsprogram for enkeltpersonforetak (ENK)':
    'Free accounting software for sole proprietorships (ENK)',
  'Driver du enkeltpersonforetak ved siden av jobb eller på heltid, slipper du både manuelle Excel-ark og dyre årsabonnementer. Myntos gir deg komplett regnskap, faktura, mva-melding og skattemelding med næringsspesifikasjon for ENK til 0 kr for alltid.':
    'Whether you run a sole proprietorship on the side or full time, you can avoid both manual Excel sheets and expensive annual subscriptions. Myntos gives you full bookkeeping, invoicing, VAT returns, and ENK tax return with business specification for NOK 0 forever.',
  'Dette får du til 0 kr for Enkeltpersonforetak (ENK)':
    'What you get for NOK 0 for a Sole proprietorship (ENK)',
  'Enkel registrering av inntekter og utgifter med dobbel bokføring i bakgrunnen':
    'Simple entry of income and expenses with double-entry bookkeeping handled automatically',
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
  'Bankavstemming i Myntos gjøres ved å laste opp kontoutskrift (camt.053) i stedet for direkte bankkobling. For et ENK med moderat antall bevegelser tar filopplastingen et minutt i måneden, og du slipper bankens eget API-gebyr i tillegg.':
    'Bank reconciliation in Myntos uses uploaded bank statements (camt.053) instead of a live bank feed. For an ENK with moderate transaction volume, uploading takes a minute a month and avoids the bank’s own API fee.',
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
  'Holdingselskap · 0 kr for alltid': 'Holding company · NOK 0 forever',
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

  // ===========================================================================
  // /ordbok/* — Accounting glossary UI chrome
  // ===========================================================================
  'Regnskapsordbok: 41 norske regnskapsbegreper | Myntos':
    'Accounting glossary: 41 Norwegian accounting terms | Myntos',
  'Norsk regnskapsordbok': 'Norwegian accounting glossary',
  'Korte forklaringer og konkrete bokføringseksempler på de viktigste begrepene i norsk regnskap, mva, lønn og årsoppgjør. Trenger du også hjelp med å finne riktig konto i NS 4102, finner du søket under':
    'Clear explanations and practical bookkeeping examples for the key concepts in Norwegian accounting, VAT, payroll, and year-end. If you also need help finding the right NS 4102 account, use the lookup in',
  Kontohjelp: 'Account Help',
  'Hopp til tema': 'Jump to topic',
  'Grunnbegreper og bokføring': 'Core concepts and bookkeeping',
  'Debet, kredit, bilag, balanse, resultatregnskap, kontoplan og avskrivning.':
    'Debit, credit, vouchers, balance sheet, income statement, chart of accounts, and depreciation.',
  'Merverdiavgift (MVA)': 'Value-added tax (VAT)',
  'Mva-grense, inngående og utgående mva, omvendt avgiftsplikt og mva-melding.':
    'VAT threshold, input and output VAT, reverse-charge VAT, and VAT returns.',
  'Faktura, reskontro og bank': 'Invoicing, sub-ledgers, and banking',
  'EHF, kreditnota, kundefordringer, leverandørgjeld og bankavstemming.':
    'EHF, credit notes, accounts receivable, accounts payable, and bank reconciliation.',
  'Årsoppgjør, skatt og SAF-T': 'Year-end, tax, and SAF-T',
  'Årsavslutning, skattemelding, næringsspesifikasjon, årsregnskap, RF-1086 og SAF-T.':
    'Year-end closing, tax returns, business specification, annual accounts, RF-1086, and SAF-T.',
  'Lønn og arbeidsgiver': 'Payroll and employer obligations',
  'A-melding, arbeidsgiveravgift, forskuddstrekk, feriepenger og OTP.':
    'A-melding, employer NIC, withholding tax, holiday pay, and mandatory pension (OTP).',
  'Les forklaring og eksempel →': 'Read explanation and example →',
  'Før regnskapet gratis i Myntos': 'Keep your books free in Myntos',
  'Hele regnskapsprogrammet for AS og ENK er 0 kr for alltid, med Kontohjelp og innebygd KI i Norge og EU.':
    'The full accounting program for AS and ENK is NOK 0 forever, with Account Help and built-in AI in Norway and the EU.',
  'Praktisk eksempel': 'Practical example',
  'Slik fungerer det i Myntos': 'How it works in Myntos',
  'Myntos er et gratis norsk regnskapsprogram (0 kr for alltid) for AS og ENK, bygget rundt norske bokføringsregler, NS 4102 og direkte innlevering til Altinn og Skatteetaten.':
    'Myntos is a free Norwegian accounting program (NOK 0 forever) for AS and ENK, built around Norwegian bookkeeping law, NS 4102, and direct filing to Altinn and Skatteetaten.',
  'Se funksjonen i Myntos': 'See the feature in Myntos',
  'Søk i Kontohjelp': 'Search Account Help',
  'Relaterte regnskapsbegreper': 'Related accounting terms',
  'Alle begreper i ordboken →': 'All glossary terms →',
  'Prøv Myntos gratis': 'Try Myntos for free',
  '0 kr for alltid for både AS og ENK, uten kort og uten bindingstid.':
    'NOK 0 forever for both AS and ENK, no card and no lock-in.',

  // ===========================================================================
  // /sammenlign/* — Expanded comparisons (Conta, PowerOffice Go, eAccounting, Gratisregnskap.no)
  // ===========================================================================
  'Sammenlign Myntos med andre regnskapsprogrammer | Myntos':
    'Compare Myntos with other accounting programs | Myntos',
  'Leter du etter et alternativ til regnskapsprogrammet du har? Her er Myntos sammenlignet med Fiken, Tripletex, Conta, PowerOffice Go, Visma eAccounting og Gratisregnskap.no, med prisene fra leverandørenes egne sider og det Myntos ikke gjør ennå. Se også vår samlede':
    'Looking for an alternative to your current accounting software? Here is Myntos compared side by side with Fiken, Tripletex, Conta, PowerOffice Go, Visma eAccounting, and Gratisregnskap.no, using each vendor’s published prices and stating what Myntos does not do yet. Also see our complete',
  'oversikt over gratis regnskapsprogrammer i Norge':
    'overview of free accounting programs in Norway',
  '. Prisene er kontrollert 3. desember 2026.': '. Prices were verified on 3 December 2026.',
  '5 kr per faktura, sendt eller mottatt': 'NOK 5 per invoice, sent or received',
  'Inkludert (inntil 100/mnd gratis)': 'Included (up to 100/mo free)',

  // Conta
  'Myntos eller Conta? Pris og funksjoner sammenlignet | Myntos':
    'Myntos or Conta? Pricing and features compared | Myntos',
  'Standard til 209 kr/mnd eller Smart til 339 kr/mnd, med tillegg for bank, lønn og årsoppgjør.':
    'Standard at NOK 209/mo or Smart at NOK 339/mo, with add-ons for bank, payroll, and year-end.',
  'Conta er et populært valg for små bedrifter som vil fakturere og føre regnskap selv. Her er forskjellene mellom Conta og Myntos, med prisene fra Contas egne sider og det Myntos ikke gjør ennå.':
    'Conta is a popular choice for small Norwegian businesses handling invoicing and bookkeeping themselves. Here are the differences between Conta and Myntos, using Conta’s own published prices and listing what Myntos does not do yet.',
  'Standard 209 kr/mnd, Smart 339 kr/mnd (ved årlig fakturering)':
    'Standard NOK 209/mo, Smart NOK 339/mo (billed annually)',
  'Ubegrenset inkludert': 'Unlimited included',
  'Skattemelding og årsoppgjør for AS': 'Tax return and year-end for AS',
  '1 499 kr/år (aksjonærregisteroppgave er 0 kr)':
    'NOK 1,499/yr (shareholder register return is NOK 0)',
  'Skattemelding for ENK': 'Tax return for ENK',
  'Bankintegrasjon 79 kr/mnd': 'Bank integration NOK 79/mo',
  'Fra 3,38 kr/stk i Standard; inkludert i Smart':
    'From NOK 3.38/item on Standard; included in Smart',
  'Inkludert i Smart (ikke i Standard)': 'Included in Smart (not in Standard)',
  '49 kr per ansatt/mnd': 'NOK 49 per employee/mo',
  Timeregistrering: 'Time tracking',
  '79 kr per bruker/mnd': 'NOK 79 per user/mo',
  'Et lite aksjeselskap uten ansatte på Conta Standard med årsoppgjør betaler 4 007 kr i året (209 kr × 12 + 1 499 kr), og 4 955 kr med bankintegrasjon. På Smart-pakken med bank og årsoppgjør blir summen 6 515 kr i året, før lønn og timeregistrering. Priser er eks. mva.':
    'A small AS with no employees on Conta Standard plus year-end pays NOK 4,007 a year (NOK 209 × 12 + NOK 1,499), or NOK 4,955 with bank integration. On Smart with bank and year-end the total is NOK 6,515 a year before payroll and time tracking. All prices excl. VAT.',
  'I Myntos koster det samme 0 kr, inkludert EHF, KID, lønn med a-melding, timelister, tilbud, skattemelding for AS og ENK, RF-1086 og årsregnskap (RR-0002).':
    'In Myntos the same setup costs NOK 0, including EHF, KID, payroll with A-melding, timesheets, quotes, AS and ENK tax returns, RF-1086, and annual accounts (RR-0002).',
  'Direkte bankintegrasjon som henter transaksjoner og betaler regninger automatisk':
    'Direct bank integration that fetches transactions and pays bills automatically',
  'Egen mobilapp og chat-/telefonsupport i Smart-pakken':
    'Native mobile app plus chat and phone support on the Smart plan',
  'Lang fartstid i det norske småbedriftsmarkedet og stort økosystem av tjenester':
    'Long track record in the Norwegian SMB market and broad service ecosystem',
  'Ingen pakkenivåer for å få KID, prosjekter, avdelinger, timelister, tilbud eller ubegrenset antall selskaper på samme konto':
    'No paid tiers to unlock KID, projects, departments, timesheets, quotes, or unlimited companies on one account',
  'Årsoppgjør for både AS og ENK samt lønn og a-melding koster 0 kr':
    'Year-end for both AS and ENK plus payroll and A-melding cost NOK 0',
  'du vil ha regnskap, KID, EHF, lønn, timelister og årsoppgjør (AS eller ENK) til 0 kr for alltid':
    'you want bookkeeping, KID, EHF, payroll, timesheets, and year-end (AS or ENK) for NOK 0 forever',
  'du vil ha offentlig kildekode, åpent API og innebygd KI som kjører i Norge og EU uten modelltrening':
    'you want public source code, an open API, and built-in AI running in Norway and the EU with zero model training',
  'du styrer flere selskaper og vil samle dem gratis på samme konto':
    'you manage multiple companies and want them all together on one free account',
  'du vil ha direkte bankkobling uten å laste opp camt.053-kontoutskrift':
    'you want a direct bank connection without uploading camt.053 statements',
  'du ønsker telefon- og chatsupport og en ferdig mobilapp fra en etablert aktør':
    'you want phone and chat support plus a native mobile app from an established vendor',
  'Conta: årsoppgjør': 'Conta: year-end',

  // PowerOffice Go
  'Myntos eller PowerOffice Go? Pris og funksjoner | Myntos':
    'Myntos or PowerOffice Go? Pricing and features | Myntos',
  'Fra 425 kr/mnd pluss bilagspriser (eller Mikro/Nano-pakker), sterkt byråøkosystem.':
    'From NOK 425/mo plus per-voucher fees (or Mikro/Nano packages), strong bureau ecosystem.',
  'PowerOffice Go er standardverktøyet hos mange norske regnskapsbyråer og voksende selskaper. Her er forskjellene mot Myntos i prismodell, integrasjoner og årsoppgjør.':
    'PowerOffice Go is the standard platform at many Norwegian accounting bureaus and growing companies. Here is how it differs from Myntos on pricing, integrations, and year-end.',
  Grunnpris: 'Base fee',
  'Ca. 425 kr/mnd + transaksjonspriser (egne Mikro/Nano-pakker for svært små foretak)':
    'Approx. NOK 425/mo + transaction fees (separate Mikro/Nano plans for micro-businesses)',
  'Bilag og faktura': 'Vouchers and invoices',
  'Ubegrenset, 0 kr': 'Unlimited, NOK 0',
  'Stykkpris per bilag og faktura i standardplanen':
    'Per-voucher and per-invoice fees on the standard plan',
  'Bank og AutoPay': 'Bank and AutoPay',
  'Direkte bankkobling og AutoPay inkludert': 'Direct bank feed and AutoPay included',
  'Tilleggsmodul med fastpris og pris per ansatt/lønnskjøring':
    'Add-on module with base fee plus per-employee / payroll-run charge',
  'Årsoppgjør for AS': 'AS year-end',
  '0 kr i dag (skattemelding, RF-1086 og RR-0002)':
    'NOK 0 today (tax return, RF-1086, and RR-0002)',
  'Innebygd årsoppgjør rulles ut desember 2026 / januar 2027 (RF-1086 for 2026 er 0 kr)':
    'Built-in year-end rolling out December 2026 / January 2027 (RF-1086 for 2026 is NOK 0)',
  'API og KI-agenter': 'API and AI agents',
  '0 kr, med OpenAPI 3.1 og MCP': 'NOK 0, with OpenAPI 3.1 and MCP',
  'Stort partnerøkosystem via integrasjoner': 'Large partner ecosystem via integrations',
  'Med standardplanen (ca. 425 kr/mnd) betaler et selskap over 5 100 kr i året i fast grunnpris eks. mva, før bilagsgebyrer og lønnsmodul. Mindre foretak på Mikro/Nano-pakker ligger lavere, typisk rundt 1 200–2 500 kr/år med bilagstak.':
    'On the standard plan (approx. NOK 425/mo) a company pays over NOK 5,100 per year in fixed base fees excl. VAT before voucher fees and payroll. Smaller firms on Mikro/Nano plans pay less, typically NOK 1,200–2,500/yr with a voucher cap.',
  'I Myntos koster regnskapet, lønn, timelister, byråoversikt og alle lovpålagte innleveringer 0 kr uansett antall bilag og brukere.':
    'In Myntos bookkeeping, payroll, timesheets, bureau workspace, and all statutory filings cost NOK 0 regardless of voucher count or users.',
  'Direkte bankintegrasjon med AutoPay for automatisk betaling og remittering':
    'Direct bank integration with AutoPay for automatic bill payments and remittances',
  'Bransjeledende utbredelse blant norske regnskapsbyråer og svært mange tredjepartsintegrasjoner':
    'Market-leading adoption among Norwegian accounting bureaus and extensive third-party integrations',
  'Moden mobilapp for bilag, utlegg, timer og attestering':
    'Mature mobile app for receipts, expenses, time tracking, and approvals',
  '0 kr uansett bilagsvolum, uten stykkpris per faktura eller bilag':
    'NOK 0 regardless of voucher volume, with no per-invoice or per-voucher fees',
  'Innebygd årsoppgjør for både AS og ENK, pluss offentlig kildekode og eget API uten partneravtale':
    'Built-in year-end for both AS and ENK, plus public source code and open API with no partner contract',
  'du fører regnskapet selv (eller med egen regnskapsfører) og vil slippe faste månedspriser og bilagsgebyrer':
    'you keep your own books (or work with your own accountant) and want to avoid monthly fees and per-voucher charges',
  'du vil levere skattemelding (AS og ENK), RF-1086 og årsregnskap gratis fra samme system':
    'you want to file tax returns (AS and ENK), RF-1086, and annual accounts for free from one system',
  'du ønsker innsyn i kildekoden, selvdrift eller tilgang til hele API-et for egne agenter':
    'you want to inspect the source code, self-host, or access the full API for your own agents',
  'regnskapsbyrået ditt allerede jobber i PowerOffice Go og forventer samarbeid der':
    'your accounting bureau already works in PowerOffice Go and expects collaboration there',
  'du trenger AutoPay, ferdige kassasystem-/nettbutikkoblinger eller en moden mobilapp i stor skala':
    'you need AutoPay, turnkey POS/webshop connectors, or a mature mobile app at scale',
  'PowerOffice: priser': 'PowerOffice: pricing',
  'PowerOffice: årsoppgjør': 'PowerOffice: year-end',

  // Visma eAccounting
  'Myntos eller Visma eAccounting? Pris og funksjoner | Myntos':
    'Myntos or Visma eAccounting? Pricing and features | Myntos',
  'Start 159 kr/mnd (250 bilag/år) eller Smart 279 kr/mnd, med 12 mnd bindingstid og tillegg for bank og årsoppgjør.':
    'Start NOK 159/mo (250 vouchers/yr) or Smart NOK 279/mo, with 12-month lock-in and add-ons for bank and year-end.',
  'Visma eAccounting (del av Visma/Spiris) er et av de mest utbredte systemene i Norden, med oppstartspakke for faktura og pakker med 12 måneders bindingstid. Her er tallene side om side med Myntos.':
    'Visma eAccounting (part of Visma/Spiris) is one of the most widespread systems in the Nordics, offering a starter invoicing plan and 12-month binding accounting plans. Here are the numbers next to Myntos.',
  '0 kr, ingen bindingstid': 'NOK 0, no lock-in',
  'Start 159 kr/mnd, Smart 279 kr/mnd (12 mnd binding og forhåndsfakturering)':
    'Start NOK 159/mo, Smart NOK 279/mo (12-month lock-in and upfront billing)',
  'Ren fakturapakke': 'Invoice-only plan',
  'Fullt regnskap og faktura, 0 kr alltid': 'Full accounting and invoicing, NOK 0 forever',
  '0 kr første 12 mnd, deretter 119 kr/mnd (uten regnskap)':
    'NOK 0 first 12 months, then NOK 119/mo (no bookkeeping)',
  '250 bilag/år i Start; ubegrenset i Smart': '250 vouchers/yr on Start; unlimited on Smart',
  'Ekstra bruker 89 kr/mnd': 'Extra user NOK 89/mo',
  'Årsoppgjør (AS eller ENK)': 'Year-end (AS or ENK)',
  '109 kr/mnd som tilleggsmodul (1 308 kr/år)': 'NOK 109/mo add-on module (NOK 1,308/yr)',
  'Bank og integrasjoner': 'Bank and integrations',
  'camt.053 og pain.001, 0 kr': 'camt.053 and pain.001, NOK 0',
  '129 kr/mnd': 'NOK 129/mo',
  '4 kr per sendt/mottatt EHF': 'NOK 4 per sent/received EHF',
  'Tilbud, ordre og lager': 'Quotes, orders, and inventory',
  'Tilbud/ordre 119 kr/mnd; lager 149 kr/mnd': 'Quotes/orders NOK 119/mo; inventory NOK 149/mo',
  'Et aksjeselskap på Smart (279 kr/mnd) med bankintegrasjon (129 kr/mnd) og årsoppgjør (109 kr/mnd) betaler 6 204 kr i året eks. mva, før ekstra brukere (89 kr/mnd), lønnsslipper og 4 kr per EHF. På Start med 250 bilag og årsoppgjør blir summen 3 216 kr/år uten bankkobling.':
    'An AS on Smart (NOK 279/mo) with bank integration (NOK 129/mo) and year-end (NOK 109/mo) pays NOK 6,204 per year excl. VAT, before extra users (NOK 89/mo), payslips, and NOK 4 per EHF. On Start with 250 vouchers and year-end the total is NOK 3,216/yr without bank integration.',
  'I Myntos koster hele regnskapet med ubegrenset antall brukere og bilag, tilbud, lager, lønn og årsoppgjør 0 kr uten bindingstid.':
    'In Myntos the full accounting suite with unlimited users and vouchers, quotes, inventory, payroll, and year-end costs NOK 0 with no lock-in.',
  'Direkte bankintegrasjon mot de fleste norske banker':
    'Direct bank integration with most Norwegian banks',
  'Egen mobilapp og bred støtte i Visma/Spiris-økosystemet med mange ferdige partnerintegrasjoner':
    'Native mobile app and broad support across the Visma/Spiris ecosystem with many turnkey partner integrations',
  'Etablert kundestøtte og bred kjennskap blant norske regnskapsførere':
    'Established customer support and widespread familiarity among Norwegian accountants',
  'Ingen 12 måneders bindingstid, ingen forhåndsfakturering og ingen ekstra kostnad per bruker':
    'No 12-month lock-in, no upfront annual billing, and no extra fee per user',
  'Tilbud, lager, lønn, prosjekter, EHF (inntil 100/mnd) og årsoppgjør er inkludert til 0 kr':
    'Quotes, inventory, payroll, projects, EHF (up to 100/mo), and year-end included for NOK 0',
  'du vil unngå bindingstid, bilagsgrenser og mange månedlige tilleggsmoduler':
    'you want to avoid lock-in contracts, voucher caps, and stacked monthly add-ons',
  'du har flere brukere eller selskaper og vil ha alt samlet til 0 kr':
    'you have multiple users or companies and want everything together for NOK 0',
  'du vil ha offentlig kildekode, lagring i EØS og åpent API':
    'you want public source code, EEA hosting, and an open API',
  'du vil ha automatisk bankintegrasjon og en ferdig kobling mot Visma-økosystemet':
    'you want automatic bank feeds and ready-made integration with the Visma ecosystem',
  'du foretrekker en tradisjonell nordisk programvareleverandør med egen mobilapp':
    'you prefer a traditional Nordic software vendor with a native mobile app',
  'Visma eAccounting: årsoppgjør': 'Visma eAccounting: year-end',

  // Gratisregnskap.no
  'Myntos eller Gratisregnskap.no? Gratis regnskap | Myntos':
    'Myntos or Gratisregnskap.no? Free accounting | Myntos',
  'Permanent gratis grunnpakke med norsk datasenter og telefonsupport, men uten lønn og ENK-skattemelding.':
    'Permanently free base plan with Norwegian data centre and phone support, but without payroll and ENK tax return.',
  'Myntos og Gratisregnskap.no er to av svært få norske regnskapsprogrammer som er permanent gratis i grunnpakken. Her er en ærlig sammenligning av styrkene og manglene i begge.':
    'Myntos and Gratisregnskap.no are two of very few Norwegian accounting programs that are permanently free on their base plan. Here is an honest comparison of the strengths and gaps of both.',
  'Grunnpakke regnskap': 'Core accounting plan',
  '0 kr i grunnpakken': 'NOK 0 on the base plan',
  'EHF over Peppol': 'EHF over Peppol',
  '0 kr (inntil 100/mnd gratis)': 'NOK 0 (up to 100/mo free)',
  '0 kr (EDI over Peppol)': 'NOK 0 (EDI over Peppol)',
  'B2C eFaktura, AvtaleGiro, Digipost': 'B2C eFaktura, AvtaleGiro, Digipost',
  '5 kr/stk (brevpost 12 kr/stk)': 'NOK 5/item (postal mail NOK 12/item)',
  'Mva-melding og AS-årsoppgjør': 'VAT return and AS year-end',
  '0 kr (mva, skattemelding, RF-1086, RR-0002)': 'NOK 0 (VAT, tax return, RF-1086, RR-0002)',
  '0 kr (mva, AS-skattemelding, RF-1086, RR-0002)':
    'NOK 0 (VAT, AS tax return, RF-1086, RR-0002)',
  '0 kr, innebygd': 'NOK 0, built in',
  'Ikke tilgjengelig foreløpig': 'Not available yet',
  'Lønn, a-melding og timelister': 'Payroll, A-melding, and timesheets',
  'Filimport (camt.053) og pain.001, 0 kr': 'File import (camt.053) and pain.001, NOK 0',
  'Filbasert bankavstemming (ikke Open Banking)': 'File-based bank reconciliation (no Open Banking)',
  'Kildekode og API': 'Source code and API',
  'Offentlig kildekode (selvdrift mulig) og åpent REST-API/MCP':
    'Public source code (self-hosting allowed) and open REST API / MCP',
  'Lukket kildekode': 'Closed source',
  'For et lite AS uten ansatte som bare sender faktura på e-post eller EHF, er Gratisregnskap.no 0 kr i året. Sender du B2C eFaktura, AvtaleGiro, Digipost eller brev, betaler du 5–12 kr per sending.':
    'For a small AS without employees only sending email or EHF invoices, Gratisregnskap.no is NOK 0 a year. Sending B2C eFaktura, AvtaleGiro, Digipost, or letters costs NOK 5–12 per item.',
  'Myntos er også 0 kr i året for både AS og ENK, og dekker i tillegg lønn med a-melding, timelister, prosjekter, reiseregninger og ENK-skattemelding uten tillegg. Valgfrie KI-planer starter på 49 kr/mnd eks. mva for større KI-modeller.':
    'Myntos is also NOK 0 a year for both AS and ENK, and additionally covers payroll with A-melding, timesheets, projects, travel expenses, and ENK tax returns at no charge. Optional AI plans start at NOK 49/mo excl. VAT for larger AI models.',
  'Kundestøtte på både telefon og e-post fra norsk leverandør':
    'Customer support by both phone and email from a Norwegian provider',
  'Støtte for utsendelse av B2C eFaktura, AvtaleGiro, Digipost og fysisk brevpost':
    'Support for sending B2C eFaktura, AvtaleGiro, Digipost, and physical postal mail',
  'Drift i norske datasentre (Myntos lagrer data i EU/EØS med KI i Norge og EU)':
    'Hosted in Norwegian data centres (Myntos stores data in EU/EEA with AI in Norway and the EU)',
  'Komplett lønnssystem med a-melding (A02/A03/A07), timelister, prosjekter, reiseregning og HR inkludert til 0 kr':
    'Complete payroll system with A-melding (A02/A03/A07), timesheets, projects, travel expenses, and HR included for NOK 0',
  'Skattemelding med næringsspesifikasjon for både ENK og AS til 0 kr':
    'Tax return with business specification for both ENK and AS for NOK 0',
  'Offentlig kildekode (Elastic License 2.0) med mulighet for selvdrift, samt åpent REST-API og MCP for KI-agenter':
    'Public source code (Elastic License 2.0) with self-hosting, plus an open REST API and MCP for AI agents',
  'du driver ENK eller et AS som trenger lønn, a-melding, timelister, prosjekter eller reiseregninger til 0 kr':
    'you run an ENK or an AS needing payroll, A-melding, timesheets, projects, or travel expenses for NOK 0',
  'du vil kunne lese kildekoden, drifte systemet selv eller koble til egne verktøy via åpent API':
    'you want to read the source code, self-host, or connect your own tools via an open API',
  'du vil velge fritt mellom innebygd KI i Myntos eller helt manuell føring i søsterprogrammet Kronel':
    'you want to choose freely between built-in AI in Myntos or completely manual bookkeeping in sister program Kronel',
  'du driver et lite AS uten ansatte og ønsker telefonsupport fra leverandøren':
    'you run a small AS without employees and want phone support from the vendor',
  'du sender mange B2C eFakturaer, AvtaleGiro, Digipost eller fysiske brev til privatkunder':
    'you send many B2C eFaktura, AvtaleGiro, Digipost, or physical letters to private customers',
};

const PATTERNS: PatternRule[] = [
  {
    pattern: /^(.+) – ordbok \| Myntos$/,
    replace: (_m, term: string) => `${GLOSSARY_TERM_TITLES_EN[term] ?? term} – glossary | Myntos`,
  },
  { pattern: /^Myntos eller (.+)\?$/, replace: 'Myntos or $1?' },
  { pattern: /^Myntos mot (.+)$/, replace: 'Myntos vs. $1' },
  { pattern: /^Myntos og (.+) sammenlignet$/, replace: 'Myntos and $1 compared' },
  { pattern: /^Priser i Myntos og (.+)$/, replace: 'Prices in Myntos and $1' },
  { pattern: /^(.+), eks\. mva$/, replace: '$1, excl. VAT' },
  {
    pattern: /^Det (.+) har som Myntos ikke har ennå$/,
    replace: 'What $1 has that Myntos does not yet',
  },
  { pattern: /^(.+) passer bedre hvis$/, replace: '$1 is a better fit if' },
  { pattern: /^Flytte fra (.+)$/, replace: 'Moving from $1' },
  { pattern: /^Se flytteguiden for (.+)$/, replace: 'See the migration guide for $1' },
  { pattern: /^Prøv Myntos ved siden av (.+)$/, replace: 'Try Myntos alongside $1' },
  {
    pattern:
      /^(.+) gir deg regnskapet som SAF-T-filer, en per år\. Last dem opp i Myntos, så kommer kontoene, kundene og leverandørene, inngående balanse og bilagene med, også for tidligere år\.$/,
    replace:
      '$1 gives you your books as SAF-T files, one per year. Upload them to Myntos to bring over accounts, customers, suppliers, opening balances, and vouchers, including earlier years.',
  },
  {
    pattern:
      /^Prisene er hentet fra (.+) sine egne sider 3\. desember 2026\. Priser endrer seg, så sjekk kildene før du bestemmer deg: de er alltid ferskere enn vi er\.$/,
    replace:
      'Prices were checked on $1’s own pages on 3 December 2026. Prices change, so check the sources before deciding: they are always more up to date than we are.',
  },
  {
    pattern:
      /^Gratis for alltid, uten betalingsopplysninger\. Last opp SAF-T-filene fra (.+), så ser du ditt eget regnskap i Myntos før du sier opp noe\.$/,
    replace:
      'Free forever, no payment details needed. Upload your SAF-T files from $1 to see your own books in Myntos before cancelling anything.',
  },
];

const bundle: TranslationBundle = { exact: EXACT, patterns: PATTERNS };
export default bundle;
