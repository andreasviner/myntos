/**
 * English translations for the 2027 SEO/GEO public upgrades:
 * `/` savings strip, `/priser/` headings, `/gratis-regnskapsprogram/` (2027,
 * cost estimator, EHF 2027, methodology, Easypeasy & ReAI), `/regnskapsprogram/*`
 * (ENK enkeltmannsforetak, Forening, Landbruk, matrix), and `/sammenlign/*`
 * (Easypeasy & ReAI).
 */

import type { PatternRule, TranslationBundle } from '../../types';

const NB_MONTHS: Readonly<Record<string, string>> = {
  januar: 'January',
  februar: 'February',
  mars: 'March',
  april: 'April',
  mai: 'May',
  juni: 'June',
  juli: 'July',
  august: 'August',
  september: 'September',
  oktober: 'October',
  november: 'November',
  desember: 'December',
};

function translateNbLongDate(day: string, month: string, year: string): string {
  const enMonth = NB_MONTHS[month.toLowerCase()] ?? month;
  return `${day} ${enMonth} ${year}`;
}

const PATTERNS: readonly PatternRule[] = [
  {
    pattern:
      /^Prisene er hentet fra (.+) sine egne sider (\d{1,2})\.\s+([a-zæøå]+)\s+(\d{4})\. Priser endrer seg, så sjekk kildene før du bestemmer deg: de er alltid ferskere enn vi er\.$/,
    replace: (_m, vendor, d, mon, y) =>
      `Prices are taken from ${vendor}'s own pages on ${translateNbLongDate(d, mon, y)}. Prices change, so check the sources before deciding: they are always fresher than we are.`,
  },
  {
    pattern: /^\.\s*Prisene er kontrollert (\d{1,2})\.\s+([a-zæøå]+)\s+(\d{4})\.$/,
    replace: (_m, d, mon, y) => `. Prices were verified on ${translateNbLongDate(d, mon, y)}.`,
  },
  {
    pattern: /^Oppdatert (\d{1,2})\.\s+([a-zæøå]+)\s+(\d{4})$/,
    replace: (_m, d, mon, y) => `Updated ${translateNbLongDate(d, mon, y)}`,
  },
];

const EXACT: Record<string, string> = {
  // --- / & /gratis-regnskapsprogram/ shared labels ---
  '0 kr/år': 'NOK 0/yr',
  'Beste gratis regnskapsprogram (2027)': 'Best free accounting software (2027)',
  'Enkeltpersonforetak (ENK / enkeltmannsforetak)': 'Sole proprietorship (ENK)',
  'Forening og lag': 'Associations & clubs',
  'Landbruk og gårdsbruk': 'Farming & agriculture',

  // --- /priser/ ---
  'Priser: 0 kr for regnskap og årsoppgjør, valgfrie KI-planer | Myntos':
    'Pricing: NOK 0 for accounting and year-end, optional AI plans | Myntos',
  'Priser: 0 kr for regnskapet. Alltid.': 'Pricing: NOK 0 for the books. Always.',
  'tar betalt for abonnement, årsoppgjør og tillegg som bank og lønn. Se prisene side om side, eller les oversikten over':
    'charge for subscriptions, year-end filings, and add-ons like bank and payroll. Compare prices side by side, or read the overview of',
  'gratis regnskapsprogrammer i Norge': 'free accounting programs in Norway',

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
  'Gratis regnskapsprogram for landbruk og gårdsbruk': 'Free accounting software for farms and agriculture',
  'Valgfritt landbrukstillegg med NIBIO-kontoer, 25 % mva på råmelk og slakt, avregninger, buskap og årlig mva-melding for primærnæring til 0 kr.':
    'Optional farm add-on with NIBIO accounts, 25% VAT on raw milk and slaughter, settlements, livestock register, and annual primary-sector VAT return for NOK 0.',
  'Les om regnskap for landbruk →': 'Read about accounting for farming →',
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

  // --- /sammenlign/ (index + Easypeasy + ReAI + Tripletex fix) ---
  'Leter du etter et alternativ til regnskapsprogrammet du har? Her er Myntos sammenlignet med Fiken, Tripletex, Conta, PowerOffice Go, Visma eAccounting, Gratisregnskap.no, Easypeasy, Regnio og ReAI, med prisene fra leverandørenes egne sider og en åpen oversikt over styrker og begrensninger. Se også vår samlede':
    'Looking for an alternative to your current accounting software? Here is Myntos compared with Fiken, Tripletex, Conta, PowerOffice Go, Visma eAccounting, Gratisregnskap.no, Easypeasy, Regnio, and ReAI, with prices from each provider’s own site and an open overview of strengths and limitations. Also see our complete',
  'oversikt over beste gratis regnskapsprogram (2027)':
    'overview of the best free accounting software (2027)',
  '0 kr i grunnpakke med bankhenting og EHF, men årsoppgjør (1 290–1 590 kr/år) og Autopilot (249–399 kr/mnd) koster ekstra.':
    'NOK 0 core with bank feed and EHF, while year-end filings (NOK 1,290–1,590/yr) and Autopilot (NOK 249–399/mo) cost extra.',
  'Årspris etter antall bilag fra 500 kr/år (15 bilag) til 4 500 kr/år (500 bilag), pluss gratis PDF-fakturagenerator uten bokføring.':
    'Annual pricing by voucher volume from NOK 500/yr (15 vouchers) to NOK 4,500/yr (500 vouchers), plus a free PDF invoice generator without bookkeeping.',
  'camt.053/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd (2,50 kr/betaling innenlands, 0 kr utland)':
    'camt.053/pain.001 (NOK 0) or live PSD2 from NOK 49/mo (NOK 2.50/domestic payment, NOK 0 foreign)',

  // /sammenlign/easypeasy/
  'Myntos eller Easypeasy? Gratis regnskap sammenlignet | Myntos':
    'Myntos or Easypeasy? Free accounting compared | Myntos',
  'Både Myntos og Easypeasy tilbyr et gratis regnskapsprogram uten månedspris for ENK og små AS. Den største forskjellen er hva som koster penger når du skal levere årsoppgjør, kjøre lønn eller bruke KI i hverdagen.':
    'Both Myntos and Easypeasy offer free accounting software with no monthly fee for ENK and small AS companies. The main difference is what costs money when filing year-end returns, running payroll, or using AI day to day.',
  '0 kr/mnd (uten bilags- eller omsetningsgrense)': 'NOK 0/mo (no voucher or turnover cap)',
  '0 kr (skattemelding, RF-1086 og RR-0002)': 'NOK 0 (tax return, RF-1086, and RR-0002)',
  'Skattemelding og årsoppgjør for ENK': 'Tax return and year-end for ENK',
  '0 kr (næringsspesifikasjon)': 'NOK 0 (business tax specification)',
  '0 kr (inkludert i gratisversjonen)': 'NOK 0 (included on the free tier)',
  'Ikke lansert ennå (oppført som kommer snart)': 'Not launched yet (listed as coming soon)',
  'KI-forslag til bokføring': 'AI bookkeeping suggestions',
  'Ubegrenset KI «Lite» (0 kr); valgfrie planer fra 49 kr/mnd':
    'Unlimited "Lite" AI (NOK 0); optional plans from NOK 49/mo',
  'Begrenset kvote gratis (ca. 25/år); Autopilot 249 kr/mnd (ENK) eller 399 kr/mnd (AS)':
    'Limited free quota (approx. 25/yr); Autopilot NOK 249/mo (ENK) or NOK 399/mo (AS)',
  Bankkobling: 'Bank integration',
  'Automatisk bankhenting inkludert i gratisversjonen': 'Automatic bank feed included on the free tier',
  'Kildekode og API / MCP': 'Source code and API / MCP',
  'Offentlig kildekode (selvdrift mulig), REST-API og MCP (0 kr)':
    'Public source code (self-hostable), REST API, and MCP (NOK 0)',
  'Lukket kildekode; gratis MCP-integrasjon mot Claude og ChatGPT':
    'Closed source; free MCP integration for Claude and ChatGPT',
  'Et ENK som leverer årsoppgjør fra Easypeasy betaler 1 290 kr/år (4 278 kr/år med Autopilot). Et AS betaler 1 590 kr/år for årsoppgjør (6 378 kr/år med Autopilot). Alle priser er eks. mva.':
    'An ENK filing year-end from Easypeasy pays NOK 1,290/yr (NOK 4,278/yr with Autopilot). An AS pays NOK 1,590/yr for year-end (NOK 6,378/yr with Autopilot). All prices excl. VAT.',
  'I Myntos koster kjerneregnskapet, ubegrenset KI «Lite», lønn med a-melding og hele årsoppgjøret for både ENK og AS 0 kr/år (eller 588 kr/år eks. mva med KI Start for direkte PSD2-bankkobling og sterkere KI-modeller).':
    'In Myntos, core accounting, unlimited "Lite" AI, payroll with A-melding, and full year-end filings for both ENK and AS cost NOK 0/yr (or NOK 588/yr excl. VAT on AI Start for live PSD2 bank sync and larger AI models).',
  'Automatisk henting av banktransaksjoner inkludert til 0 kr i grunnpakken (i Myntos krever direkte PSD2-bankkobling en betalt plan fra 49 kr/mnd eks. mva, mens camt.053-fil er 0 kr)':
    'Automatic bank transaction feed included at NOK 0 on the base tier (in Myntos, live PSD2 bank sync requires an optional paid plan from NOK 49/mo excl. VAT, while camt.053 files are NOK 0)',
  'Svært minimalistisk, oppgavebasert grensesnitt laget spesielt for helt ferske gründere':
    'Very minimalist, task-oriented interface tailored for first-time founders',
  'Årsoppgjør og skattemelding for både ENK og AS (inkludert RF-1086 og årsregnskap RR-0002) er 0 kr for alltid, mot 1 290–1 590 kr/år hos Easypeasy':
    'Year-end and tax returns for both ENK and AS (including RF-1086 and RR-0002) are NOK 0 forever, versus NOK 1,290–1,590/yr at Easypeasy',
  'Komplett lønn med a-melding, feriepenger, skattekort, timelister og HR er ferdig bygget og 0 kr i dag':
    'Complete payroll with A-melding, holiday pay, tax cards, timesheets, and HR is live today at NOK 0',
  'Ubegrenset innebygd KI «Lite» i Norge/EØS til 0 kr, og valgfrie KI-planer fra 49 kr/mnd eks. mva (mot 249–399 kr/mnd for Autopilot)':
    'Unlimited built-in "Lite" AI in Norway/EEA at NOK 0, with optional AI plans from NOK 49/mo excl. VAT (versus NOK 249–399/mo for Autopilot)',
  'Offentlig kildekode under Elastic License 2.0 med mulighet for egen drift og fullt REST-API':
    'Public source code under Elastic License 2.0 with self-hosting support and a full REST API',
  'du vil ha 0 kr også på skattemelding, RF-1086 og årsregnskap for ENK eller AS':
    'you want NOK 0 on tax returns, RF-1086, and annual accounts for ENK or AS as well',
  'du har ansatte eller tar ut lønn til deg selv i eget AS og trenger a-melding til 0 kr':
    'you have employees or pay yourself salary in your own AS and need A-melding at NOK 0',
  'du vil ha ubegrenset KI-bilagstolkning til 0 kr, offentlig kildekode og flere selskaper på samme konto':
    'you want unlimited AI receipt reading at NOK 0, public source code, and multiple companies under one account',
  'du vil ha automatisk bankhenting til 0 kr i hverdagen og ikke har noe imot å betale 1 290–1 590 kr/år for årsoppgjøret':
    'you want an automatic bank feed at NOK 0 day to day and do not mind paying NOK 1,290–1,590/yr for year-end',
  'du ikke trenger lønnsmodul ennå og foretrekker Easypeasys oppgavebaserte grensesnitt':
    'you do not need payroll yet and prefer Easypeasy’s task-based interface',

  // /sammenlign/reai/
  'Myntos eller ReAI? Pris og funksjoner sammenlignet | Myntos':
    'Myntos or ReAI? Pricing and features compared | Myntos',
  'ReAI dukker ofte opp når man søker etter gratis eller rimelig regnskapsprogram i Norge, blant annet med en gratis fakturagenerator på nett og bilagsbaserte årspakker fra 500 kr/år. Her er forskjellene mot Myntos (0 kr uansett antall bilag).':
    'ReAI often appears in searches for free or low-cost Norwegian accounting software, offering a free online invoice generator and voucher-tiered annual plans from NOK 500/yr. Here is how it compares with Myntos (NOK 0 regardless of voucher count).',
  '0 kr, for alltid (ubegrenset antall bilag)': 'NOK 0, forever (unlimited vouchers)',
  '500 kr/år (inntil 15 bilag), 1 500 kr/år (100 bilag), 3 000 kr/år (300 bilag), 4 500 kr/år (500 bilag)':
    'NOK 500/yr (up to 15 vouchers), NOK 1,500/yr (100), NOK 3,000/yr (300), NOK 4,500/yr (500)',
  'Gratis faktura': 'Free invoicing',
  'Full fakturering med bokføring, KID og 0 kr EHF': 'Full invoicing with bookkeeping, KID, and NOK 0 EHF',
  'Gratis PDF-fakturagenerator på nett (uten konto, uten bokføring og uten EHF)':
    'Free browser PDF invoice generator (no account, no bookkeeping, no EHF)',
  'Inkludert i betalt årspakke': 'Included in paid annual tier',
  'Mva, skattemelding og årsoppgjør': 'VAT, tax return, and year-end',
  '0 kr direkte via Altinn (AS og ENK)': 'NOK 0 directly via Altinn (AS and ENK)',
  'Automatisk bankintegrasjon inkludert i betalt årspakke':
    'Automatic bank integration included in paid annual tier',
  'Kildekode og selvdrift': 'Source code and self-hosting',
  'Offentlig kildekode (ELv2) og åpent REST-API (0 kr)':
    'Public source code (ELv2) and open REST API (NOK 0)',
  'Et lite holdingselskap (inntil 15 bilag) betaler 500 kr/år hos ReAI. Et vanlig lite ENK eller AS med 100–300 bilag i året betaler 1 500–3 000 kr/år, og 4 500 kr/år ved opptil 500 bilag (eks. mva).':
    'A small holding company (up to 15 vouchers) pays NOK 500/yr on ReAI. A typical small ENK or AS with 100–300 vouchers pays NOK 1,500–3,000/yr, and NOK 4,500/yr up to 500 vouchers (excl. VAT).',
  'I Myntos koster regnskapet 0 kr i året uansett om du har 15, 300 eller 5 000 bilag, inkludert EHF, lønn, mva og årsoppgjør (eller 588 kr/år eks. mva med KI Start for direkte PSD2-bankkobling).':
    'In Myntos, accounting costs NOK 0 per year whether you have 15, 300, or 5,000 vouchers, including EHF, payroll, VAT, and year-end filings (or NOK 588/yr excl. VAT on AI Start for live PSD2 bank sync).',
  'Forutsigbar alt-i-ett-pakke basert på bilagsvolum, med bankintegrasjon inkludert i årsprisen fra laveste nivå':
    'Predictable all-in-one annual tier by voucher volume, with bank integration included from the lowest tier',
  'Gratis enkel PDF-fakturagenerator direkte i nettleseren uten innlogging for engangsfakturaer':
    'Free one-off PDF invoice generator straight in the browser with no sign-up',
  'Permanent 0 kr uten bilagsgrense eller trinnvise hopp når bedriften vokser forbi 15, 100 eller 300 bilag':
    'Permanent NOK 0 with no voucher cap or tier jumps as the business passes 15, 100, or 300 vouchers',
  'Full dobbel bokføring, Peppol EHF og Altinn-innleveringer gratis uten prøveperiode':
    'Full double-entry bookkeeping, Peppol EHF, and Altinn filings free with no trial period',
  'Offentlig kildekode (Elastic License 2.0), åpent REST-API og valgfri selvdrift':
    'Public source code (Elastic License 2.0), open REST API, and optional self-hosting',
  'du vil ha et helt gratis regnskapsprogram som ikke blir dyrere når bilagstallet øker':
    'you want genuinely free accounting software that does not get more expensive as voucher volume grows',
  'du trenger ekte EHF-fakturering, lønn og årsoppgjør til 0 kr (ikke bare en frittstående PDF-generator)':
    'you need real EHF invoicing, payroll, and year-end filings at NOK 0 (not just a standalone PDF generator)',
  'du verdsetter offentlig kildekode, lagring i EØS og åpent API':
    'you value public source code, EEA data storage, and an open API',
  'du foretrekker en betalt årspris basert på faste bilagstrinn der direkte bankkobling følger med i samme pakke':
    'you prefer a paid annual voucher tier with direct bank integration bundled into one package',
  'du bare trenger å lage en enkelt PDF-faktura raskt i nettleseren uten konto eller bokføring':
    'you only need to generate a single quick PDF invoice in the browser without an account or bookkeeping',
};

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
