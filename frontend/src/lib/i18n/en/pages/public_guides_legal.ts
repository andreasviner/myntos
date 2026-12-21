/**
 * English translation bundle for public guides, bank pricing, comparisons, and legal pages:
 * /ansvar/, /bankpriser/, /kom-i-gang/*, /personvern/, /sammenlign/*, /vilkar/.
 */

import type { TranslationBundle } from '../../types';

const EXACT: Record<string, string> = {
  // ===========================================================================
  // /ansvar/: Disclaimer & terms of use
  // ===========================================================================
  Ansvar: 'Liability',
  'Ansvarsfraskrivelse og bruksvilkår': 'Disclaimer and terms of use',
  'Kort og rett frem om garanti, rådgivning og hva som er ditt ansvar når du fører regnskap med Myntos.':
    'Plain and straightforward on warranty, advice, and what your responsibilities are when keeping accounts with Myntos.',
  'All bruk av Myntos skjer på eget ansvar og egen risiko.':
    'All use of Myntos is at your own responsibility and your own risk.',
  'Ved å bruke Myntos, altså programvaren, nettstedet eller andre deler av prosjektet, aksepterer du disse vilkårene. Aksepterer du dem ikke, skal du ikke bruke programvaren.':
    'By using Myntos, meaning the software, the website, or any other part of the project, you accept these terms. If you do not accept them, you must not use the software.',
  '1. Ingen garanti: leveres «som den er»': '1. No warranty: provided "as is"',
  'Myntos leveres': 'Myntos is provided',
  '«som den er»': '"as is"',
  'og «som tilgjengelig», uten noen form for garanti, verken uttrykt eller underforstått. Programvaren er under aktiv utvikling og':
    'and "as available", without warranty of any kind, whether express or implied. The software is under active development and',
  'kan inneholde feil': 'may contain errors',
  ', også i regnskapslogikk, MVA-beregninger, SAF-T-eksport og innleveringer til myndighetene.':
    ', including in accounting logic, VAT calculations, SAF-T exports, and filings to the authorities.',
  '2. Ikke rådgivning': '2. Not professional advice',
  'Ingenting programmet produserer, verken beregninger, rapporter, valideringsresultater eller genererte meldinger, utgjør':
    'Nothing produced by the software, whether calculations, reports, validation results, or generated filings, constitutes',
  'regnskaps-, skatte- eller juridisk rådgivning': 'accounting, tax, or legal advice',
  '. Prosjektet og bidragsyterne er ikke din regnskapsfører, revisor eller rådgiver, og det oppstår ikke noe oppdragsforhold ved bruk av programvaren. Søk kvalifisert profesjonell hjelp for din konkrete situasjon.':
    '. The project and its contributors are not your accountant, auditor, or advisor, and no engagement relationship is created by using the software. Seek qualified professional help for your specific situation.',
  '3. Ditt ansvar': '3. Your responsibility',
  'Du er alene ansvarlig for at': 'You are solely responsible for ensuring that',
  'alt du bokfører og alt du sender inn': 'everything you record and submit',
  'til Skatteetaten, Altinn eller andre myndigheter er riktig og fullstendig.':
    'to Skatteetaten, Altinn, or other authorities is accurate and complete.',
  'Du må': 'You must',
  'kontrollere hver innlevering før den sendes': 'review every filing before it is submitted',
  '. Programvaren forbereder meldinger, men innsendingen og innholdet er juridisk sett ditt.':
    '. The software prepares filings, but legally the submission and its contents are yours.',
  'Du er ansvarlig for egne': 'You are responsible for your own',
  'frister, bokførings-, oppbevarings- og rapporteringsplikter':
    'deadlines and bookkeeping, retention, and reporting obligations',
  'etter norsk lov.': 'under Norwegian law.',
  'Du er ansvarlig for': 'You are responsible for',
  sikkerhetskopier: 'backups',
  'av egne data og for å sikre egne påloggingsopplysninger og Maskinporten-nøkler.':
    'of your own data and for securing your own login credentials and Maskinporten keys.',
  '4. Ansvarsbegrensning': '4. Limitation of liability',
  'Så langt gjeldende rett tillater det, er Myntos-prosjektet, dets utviklere, bidragsytere og rettighetshavere':
    'To the fullest extent permitted by applicable law, the Myntos project, its developers, contributors, and rightsholders are',
  'ikke ansvarlige for noe krav, tap eller annen forpliktelse':
    'not liable for any claim, loss, or other obligation',
  'som oppstår i forbindelse med programvaren eller bruken av den, herunder direkte og indirekte tap, tap av data, tapt fortjeneste, uriktige eller forsinkede innleveringer, endringsvedtak,':
    'arising out of or in connection with the software or its use, including direct and indirect losses, loss of data, lost profits, inaccurate or late filings, reassessment decisions,',
  'tilleggsskatt, tvangsmulkt': 'additional tax (tilleggsskatt), enforcement fines (tvangsmulkt)',
  ', gebyrer, renter eller andre sanksjoner fra myndighetene.':
    ', fees, interest, or other sanctions imposed by the authorities.',
  '5. Tredjepartstjenester': '5. Third-party services',
  'Programvaren integrerer mot tjenester som driftes av andre (Skatteetaten, Altinn, Digdir/Maskinporten, skyleverandører samt valgte nettbutikk-, betalings- og kassasystemer). Prosjektet har verken kontroll over eller ansvar for disse tjenestene, deres tilgjengelighet, mva-oppsett, kassasystemgodkjenning eller endringer i deres API-er og vilkår.':
    'The software integrates with services operated by third parties (Skatteetaten, Altinn, Digdir/Maskinporten, cloud providers, and merchant-selected webshop, payment, and POS systems). The project has neither control over nor responsibility for these services, their availability, VAT setup, cash-register certification, or changes to their APIs and terms.',
  '6. Lisens': '6. License',
  'Kildekoden er offentlig og lisensiert under': 'The source code is publicly available and licensed under',
  ': du kan lese, kjøre, endre og drifte den selv, men ikke tilby Myntos til andre som en driftet tjeneste. Lisensen har sin egen ansvarsfraskrivelse og ansvarsbegrensning (avsnittet «No Liability»). Ved motstrid om selve koden går lisensteksten foran.':
    ': you may read, run, modify, and self-host it, but not offer Myntos to others as a hosted service. The license has its own disclaimer of warranty and limitation of liability (the "No Liability" section). In the event of conflict regarding the code itself, the license text prevails.',

  // ===========================================================================
  // /bankpriser/: Business bank pricing
  // ===========================================================================
  'Pris på bedriftskonto: bankpriser, integrasjon og KID/OCR | Myntos':
    'Business bank account prices: online banking, integration and KID/OCR | Myntos',
  Bankpriser: 'Bank pricing',
  'Hva koster det å drive bedriftskonto i Norge, koble kontoen til et regnskapsprogram og ta imot betalinger med KID og OCR? Tallene under er lest direkte fra bankenes egne prislister, med kilde og kontrolldato på hver rad.':
    'What does it cost to run a business bank account in Norway, connect it to an accounting program, and receive payments with KID and OCR? The figures below are read directly from each bank\'s own price list, with source and verification date on every row.',
  'Om prisdataene': 'About the pricing data',
  'Kontroller prisen hos banken før du bestemmer deg.': 'Verify the price with the bank before deciding.',
  'Prislister endres uten forvarsel, vilkår forhandles individuelt, og satser kan være misforstått. Myntos har ingen avtale med noen av bankene. Alle tall er sist kontrollert 20. desember 2026. Følg lenken under hvert banknavn eller i detaljvinduet for å etterprøve selv.':
    'Price lists change without notice, terms are negotiated individually, and figures may be misread. Myntos has no agreement with any of the banks. All amounts were last verified on 20 December 2026. Follow the link below each bank name or inside the details dialog to verify for yourself.',
  'Sist kontrollert 20. desember 2026': 'Last verified 20 December 2026',
  'Månedsprisene gjelder': 'Monthly prices apply to',
  'en bruker': 'one user',
  '. «Nettbank + API» viser bankens totalpris med regnskapsintegrasjon, men Myntos støtter ikke bankenes egne API-pakker og du trenger dem ikke: klikk':
    '. "Online banking + API" shows the bank\'s total price with accounting integration, but Myntos does not support banks\' own API packages and you do not need them: click',
  'Ikke nødvendig': 'Not needed',
  'Ikke nødvendig i Myntos': 'Not needed in Myntos',
  'på en pris for å se hvorfor. «KID og OCR» viser månedspris, pris per KID-innbetaling og etablering. Åpne':
    'on any price to see why. "KID and OCR" shows the monthly fee, per-KID payment fee, and setup fee. Open',
  'på en rad for alle gebyrer utenfor månedsprisen. Priser er eks. mva. der banken oppgir det.':
    'on any row for all fees outside the monthly price. Prices are excl. VAT where stated by the bank.',
  'Filtrer banker': 'Filter banks',
  'Alle banker': 'All banks',
  'Med KID/OCR': 'With KID/OCR',
  '0 kr oppstart': 'NOK 0 setup',
  'Viser 14 av 14 banker': 'Showing 14 of 14 banks',
  'Sorter etter': 'Sort by',
  'Sorter banker etter': 'Sort banks by',
  'Kun nettbank': 'Online banking only',
  'Nettbank + API': 'Online banking + API',
  Oppstart: 'Setup',
  'KID og OCR': 'KID and OCR',
  'Skjulte gebyrer': 'Hidden fees',
  Banknavn: 'Bank name',
  '/mnd': '/mo',
  engangs: 'one-time',
  '/KID': '/KID',
  'oppst.': 'setup',
  'per KID': 'per KID',
  etablering: 'setup',
  'Ikke oppgitt': 'Not disclosed',
  'Ikke norsk bank': 'Not a Norwegian bank',
  'Ikke støttet': 'Not supported',
  Lav: 'Low',
  Middels: 'Medium',
  Høy: 'High',
  'Gebyrer og OCR-detaljer for banken': 'Fees and OCR details for the bank',
  'KID og OCR-avtale': 'KID and OCR agreement',
  'Med KID': 'With KID',
  'Uten KID (eGiro/Total)': 'Without KID (eGiro/Total)',
  'Filforsendelse (MPS)': 'File transfer (MPS)',
  'Hva ligger utenfor månedsprisen': 'What is outside the monthly fee',
  'Åpne hovedprisliste': 'Open main price list',
  'Åpne prisliste for innbetalinger og OCR': 'Open incoming payments and OCR price list',
  'Forrige bank': 'Previous bank',
  'Neste bank': 'Next bank',
  'Hvorfor bankens API-pakke ikke er nødvendig': 'Why the bank\'s API package is not needed',
  'Myntos støtter ikke bankenes egne månedlige API-pakker i dag.':
    'Myntos does not support banks\' own monthly API packages today.',
  'Hva du egentlig betaler 89–550 kr/mnd for hos banken:':
    'What you actually pay NOK 89–550/mo for at the bank:',
  'I praksis gir bankens månedlige «API-integrasjon» bare en permanent kobling som står på hele tiden, i stedet for at du fornyer et vanlig PSD2-samtykke med BankID hver':
    'In practice, a bank\'s monthly "API integration" just gives you a permanent connection that stays on continuously, instead of renewing a standard PSD2 consent with BankID every',
  '180. dag': '180 days',
  '(to ganger i året).': '(twice a year).',
  'Slik fungerer bankkobling i Myntos i stedet': 'How bank connections work in Myntos instead',
  'Direkte PSD2-bankkobling (90 norske banker):': 'Direct PSD2 bank connection (90 Norwegian banks):',
  'Koble kontoen gjennom ZTL Payment (inngår i valgfrie betalte planer, ikke prøveperiode). Du får automatisk kontoutskrift, sanntidssaldo og BankID-betalinger (2,50 kr innenlands, 5,00 kr lønn, 0 kr utland eks. mva), og bekrefter bare samtykket på nytt hver 180. dag. Enkelte banker krever likevel en ordinær bedriftsnettbank før PSD2-samtykke kan aktiveres.':
    'Connect your account through ZTL Payment (included in optional paid plans, not free trials). You get automatic statements, live balances, and BankID payments (NOK 2.50 domestic, NOK 5.00 payroll, NOK 0 international excl. VAT), and simply reconfirm consent every 180 days. Some banks still require a regular business online banking agreement before PSD2 consent can be enabled.',
  'Filbasert bankavstemming (0 kr for alltid):': 'File-based bank reconciliation (NOK 0 forever):',
  'Last ned kontoutskrift (': 'Download bank statements (',
  ') og last opp betalingsfil (': ') and upload payment files (',
  ') i nettbanken din helt gratis, uten verken bankens API-pakke eller betalt plan i Myntos.':
    ') in your online bank completely free, without either a bank API package or a paid Myntos plan.',
  'Hvorfor prisene likevel står i tabellen': 'Why these prices are still in the table',
  'Mange sammenligner totalkostnaden på tvers av regnskapsprogrammer eller kommer fra et system som krever bankens egen ERP-pakke (som Fiken, Tripletex, PowerOffice Go eller Visma). Tallene viser hva du sparer hver måned ved å slippe bankens API-påslag.':
    'Many businesses compare total costs across accounting programs or are switching from a system that requires the bank\'s own ERP package (such as Fiken, Tripletex, PowerOffice Go, or Visma). The figures show what you save each month by skipping the bank\'s API add-on.',
  'Les mer om PSD2 i Myntos': 'Read more about PSD2 in Myntos',

  // BN Bank
  'Enkel (0 kr lag/forening)': 'Enkel (NOK 0 clubs)',
  'pakken Enkel; 0 kr for lag og foreninger': 'Enkel package; NOK 0 for clubs and associations',
  'Standard, inkl. integrasjon': 'Standard, incl. integration',
  'pakken Standard, integrasjon og ubegrenset antall brukere inkludert':
    'Standard package, integration and unlimited users included',
  'etablering av nettbank': 'online banking setup',
  'etablering av nettbank bedrift': 'business online banking setup',
  'OCR-avtale og Innbetaling Total har samme grunnsats: 500 kr etablering, 85 kr/mnd og 2,00 kr per transaksjon':
    'OCR agreement and Innbetaling Total share the same base rates: NOK 500 setup, NOK 85/mo, and NOK 2.00 per transaction',
  'Returfil: 5 kr per fil': 'Return file: NOK 5 per file',
  'Endring av avtale: 200 kr. KID-bytte: 1 500 kr': 'Agreement change: NOK 200. KID change: NOK 1,500',
  'Liste 701 A+B: 75 kr + porto': 'List 701 A+B: NOK 75 + postage',
  'Lav pakkepris med ubegrenset antall brukere, men hver vanlig betaling koster 3 kr i Enkel og Standard. Halv transaksjonspris krever pakken Komplett til 249 kr/mnd. Manuelle tjenester ligger på 500–5 000 kr.':
    'Low package price with unlimited users, but every standard payment costs NOK 3 on Enkel and Standard. Halving the transaction fee requires the Komplett package at NOK 249/mo. Manual services cost NOK 500–5,000.',
  'Betaling (med/uten melding, KID, lønn): 3 kr i Enkel/Standard, 1,50 kr i Komplett':
    'Payment (with/without message, KID, payroll): NOK 3 on Enkel/Standard, NOK 1.50 on Komplett',
  'Pakken Komplett: 249 kr/mnd': 'Komplett package: NOK 249/mo',
  'Betaling til utlandet: 50 kr': 'International payment: NOK 50',
  'Bedriftskort: 300 kr i årsgebyr + 2,50 kr per transaksjon':
    'Business card: NOK 300 annual fee + NOK 2.50 per transaction',
  'Kontobekreftelse: 500 kr. Manuelle tjenester: 500–5 000 kr':
    'Account confirmation: NOK 500. Manual services: NOK 500–5,000',

  // DNB
  '69 kr/mnd med Banktjenester': 'NOK 69/mo with Banktjenester',
  'selve abonnementet for første bruker er 0 kr, men uten pakken Banktjenester (69 kr/mnd) betaler du stykkpris per betaling og årsavgift på kort':
    'the base subscription for the first user is NOK 0, but without the Banktjenester package (NOK 69/mo) you pay per payment plus an annual card fee',
  'integrert med økonomisystem': 'integrated with accounting system',
  'bedriftsnettbank integrert med økonomisystem, første bruker':
    'business online banking integrated with accounting system, first user',
  'med BankID': 'with BankID',
  '0 kr med norsk personlig BankID (kodebrikke uten BankID: 200 kr)':
    'NOK 0 with Norwegian personal BankID (security token without BankID: NOK 200)',
  'uten KID: 2,50 kr på DIP': 'without KID: NOK 2.50 on DIP',
  'Faktura med KID og DNB Innbetalingsavtale (DIP) har begge 300 kr etablering, 90 kr/mnd og 2,25 kr per innbetaling med KID':
    'Faktura med KID and DNB Innbetalingsavtale (DIP) both charge NOK 300 setup, NOK 90/mo, and NOK 2.25 per incoming KID payment',
  'Pass på gebyrfellen på Innbetalingsavtale/DIP: innbetalinger uten KID koster 2,50 kr per stykk':
    'Watch out for the Innbetalingsavtale/DIP fee catch: incoming payments without KID cost NOK 2.50 each',
  'Tillegg for OCR-fil levert i bedriftsnettbanken: 0 kr':
    'Add-on for OCR file delivered in business online banking: NOK 0',
  'Endring av avtale: 30 kr. Bestilling av OCR-transaksjonsliste: 100 kr':
    'Agreement change: NOK 30. Ordering an OCR transaction list: NOK 100',
  'Abonnementet er 0 kr, men det er ikke det samme som gratis bank: uten pakken Banktjenester til 69 kr/mnd betaler du stykkpris per betaling og årsavgift på bedriftskortet. På Innbetalingsavtale (DIP) koster også innbetalinger uten KID 2,50 kr per stykk.':
    'The base subscription is NOK 0, which is not the same as free banking: without the Banktjenester package at NOK 69/mo you pay per payment and an annual fee on the business card. On Innbetalingsavtale (DIP), incoming payments without KID also cost NOK 2.50 each.',
  'Banktjenester (pakke for nye ENK og AS): 69 kr/mnd, dekker tre brukere, 30 utbetalinger og 30 lønnsutbetalinger per mnd, samt årsavgift på Visa Business':
    'Banktjenester (package for new ENK and AS): NOK 69/mo, covering three users, 30 payments and 30 payroll disbursements per month, plus the annual Visa Business card fee',
  'Bank og regnskap i ett: 149 kr/mnd (69 kr Banktjenester + 80 kr DNB Regnskap Mini, valgfritt)':
    'Bank and accounting in one: NOK 149/mo (NOK 69 Banktjenester + NOK 80 optional DNB Regnskap Mini)',
  'Ekstra bruker utover første bruker: 45 kr/mnd': 'Additional user beyond the first user: NOK 45/mo',
  'Kodebrikke uten BankID: 200 kr per bruker': 'Security token without BankID: NOK 200 per user',
  'Kontoinformasjon fra utenlandsk bank: 50 kr/konto/mnd':
    'Account information from a foreign bank: NOK 50/account/mo',
  'Fullmaktsavtale eller ekstra juridisk enhet: 100 kr per selskap/mnd':
    'Power-of-attorney agreement or additional legal entity: NOK 100 per company/mo',
  'Elektronisk utbetaling: 1,75 kr med KID, 3 kr med strukturert melding, 6 kr med vanlig melding':
    'Electronic payment: NOK 1.75 with KID, NOK 3 with structured message, NOK 6 with plain message',

  // Folio
  'norsk kontonummer via Sparebanken Norge': 'Norwegian account number via Sparebanken Norge',
  'Standard (Mini 89 kr ENK/holding)': 'Standard (Mini NOK 89 ENK/holding)',
  'Standard for alle ENK og AS (159 kr/mnd); Mini koster 89 kr/mnd for ENK og holdingselskaper, men støtter ikke KID/OCR':
    'Standard for all ENK and AS (NOK 159/mo); Mini costs NOK 89/mo for ENK and holding companies, but does not support KID/OCR',
  'direkteintegrasjon inkludert': 'direct integration included',
  'Standard (159 kr/mnd) inkluderer direkteintegrasjon mot Fiken og Tripletex; Avansert (359 kr/mnd) kreves for filintegrasjoner':
    'Standard (NOK 159/mo) includes direct integration with Fiken and Tripletex; Avansert (NOK 359/mo) is required for file integrations',
  'åpne konto og integrasjon': 'account opening and integration',
  '0 kr for å åpne konto, bestille kort og slå på regnskapsintegrasjon':
    'NOK 0 to open an account, order a card, and enable accounting integration',
  'krever Standard/Avansert': 'requires Standard/Avansert',
  '0 kr i etablering og 0 kr ekstra i månedspris for KID/OCR-avtale':
    'NOK 0 setup and NOK 0 extra monthly fee for a KID/OCR agreement',
  '2,25 kr per mottatt innbetaling med KID': 'NOK 2.25 per received payment with KID',
  'Kun tilgjengelig i pakkene Standard (159 kr/mnd) og Avansert (359 kr/mnd), ikke i Mini (89 kr/mnd)':
    'Only available on the Standard (NOK 159/mo) and Avansert (NOK 359/mo) tiers, not on Mini (NOK 89/mo)',
  'Støtter kun utvalgte faktura- og regnskapssystemer som Folio har integrasjon mot':
    'Supports only selected invoicing and accounting systems that Folio integrates with',
  'Tydelig fast månedspris uten oppstartsgebyr eller fast OCR-avgift, og inntil 1 000 gebyrfrie utbetalinger i året. Ekstrakostnader gjelder kollegakort ved bruk (89 kr/mnd), KID-innbetalinger (2,25 kr/stk) og oppgradering til Avansert (359 kr/mnd) for filintegrasjoner.':
    'Clear flat monthly price with no setup fee or fixed OCR fee, and up to 1,000 fee-free outgoing payments per year. Extras apply for colleague cards when used (NOK 89/mo), KID incoming payments (NOK 2.25 each), and upgrading to Avansert (NOK 359/mo) for file integrations.',
  'Mini-pakke for kun ENK og holdingselskaper: 89 kr/mnd (uten KID/OCR og uten kollegakort)':
    'Mini tier for ENK and holding companies only: NOK 89/mo (without KID/OCR or colleague cards)',
  'Avansert-pakke: 359 kr/mnd, kreves for filintegrasjoner (f.eks. RGB, 2 kr per utbetaling)':
    'Avansert tier: NOK 359/mo, required for file integrations (e.g. RGB, NOK 2 per payment)',
  'Ett Visa Business-kort inkludert; ekstra kollegakort koster 89 kr/mnd kun i måneder kortet brukes':
    'One Visa Business card included; additional colleague cards cost NOK 89/mo only in months the card is used',
  'Inntil 1 000 gebyrfrie utbetalinger fra nettbanken per år, deretter 2 kr per overføring':
    'Up to 1,000 fee-free outgoing payments from online banking per year, then NOK 2 per transfer',
  'Utland: 5,50 kr i EUR/SEK, 75 kr i øvrige valutaer, 2 % valutapåslag på kort':
    'International: NOK 5.50 in EUR/SEK, NOK 75 in other currencies, 2% FX markup on cards',

  // SpareBank 1 Nord-Norge
  'basis (nytt AS gratis 12 mnd)': 'basic (new AS free 12 mo)',
  'basis månedsavgift; nystartet AS får gratis nettbank i 12 måneder':
    'basic monthly fee; newly founded AS gets free online banking for 12 months',
  'med regnskapsintegrasjon': 'with accounting integration',
  'månedsavgift med regnskapsintegrasjon': 'monthly fee with accounting integration',
  'bestilling/endring m/integrasjon': 'setup/change with integration',
  'bestilling/endring av nettbank med regnskapsintegrasjon':
    'ordering/modifying online banking with accounting integration',
  'Faktura med KID (OCR): 500 kr etablering, 95 kr/mnd og 2,25 kr per girotransaksjon':
    'Invoice with KID (OCR): NOK 500 setup, NOK 95/mo, and NOK 2.25 per giro transaction',
  'Cremul og Innbetaling Total: 95 kr/mnd, 2,25 kr med KID og 2,50 kr uten KID':
    'Cremul and Innbetaling Total: NOK 95/mo, NOK 2.25 with KID, and NOK 2.50 without KID',
  'Filforsendelse til/fra MPS: 5 kr per fil': 'File transfer to/from MPS: NOK 5 per file',
  'Endring av avtale: 150 kr. Giro-liste: 100 kr. Bytte av KID: 1 600 kr':
    'Agreement change: NOK 150. Giro list: NOK 100. KID change: NOK 1,600',
  'Blant de laveste publiserte månedsprisene for integrasjon (og lavest blant SpareBank 1-bankene), uten kompliserte pakkestrukturer. Nystartede AS får nettbank gratis i 12 måneder, men etablering med integrasjon koster 750 kr.':
    'Among the lowest published monthly prices for integration (and lowest among the SpareBank 1 banks), without complicated package tiers. Newly started AS companies get online banking free for 12 months, though setup with integration costs NOK 750.',
  'Ekstra bruker utover 1 stk: 40 kr/mnd': 'Additional user beyond 1: NOK 40/mo',
  'Ekstra selskap i konsernnettbank: 90 kr/mnd': 'Additional company in group online banking: NOK 90/mo',
  'Avtale tilknyttet regnskapskontor: 130 kr/mnd': 'Agreement linked to accounting firm: NOK 130/mo',
  'Lag og foreninger: 15 kr/mnd (ekstra bruker 0 kr)':
    'Clubs and associations: NOK 15/mo (additional user NOK 0)',
  'Utbetaling: 1,50 kr med KID, 5,50 kr med melding, 1,75 kr lønn. SFTP direkteavtale: 5 000 kr etablering':
    'Outgoing payment: NOK 1.50 with KID, NOK 5.50 with message, NOK 1.75 payroll. Direct SFTP agreement: NOK 5,000 setup',

  // Nordea
  '99 selskap + 40 bruker + 25 konto': 'NOK 99 company + 40 user + 25 acct',
  'Corporate Netbank: 99 kr per selskap + 40 kr per bruker + 25 kr per konto (Nordea Basis pakke: 159 kr/mnd)':
    'Corporate Netbank: NOK 99 per company + NOK 40 per user + NOK 25 per account (Nordea Basis package: NOK 159/mo)',
  '+ 100 kr Corporate Access Lite': '+ NOK 100 Corporate Access Lite',
  'Corporate Netbank + 100 kr Corporate Access Lite (inntil 3 konti); Nordea Business filtjenester: 300 kr/mnd + 1 200 kr etablering':
    'Corporate Netbank + NOK 100 Corporate Access Lite (up to 3 accounts); Nordea Business file services: NOK 300/mo + NOK 1,200 setup',
  'etablering per bedrift': 'setup per business',
  'etablering av Corporate Netbank per bedrift (Nordea Business filtjenester: 1 200 kr)':
    'Corporate Netbank setup per business (Nordea Business file services: NOK 1,200)',
  'OCR: 600 kr etablering per bedrift, 90 kr/mnd i abonnement og 2,50 kr per KID (returinformasjon)':
    'OCR: NOK 600 setup per business, NOK 90/mo subscription, and NOK 2.50 per KID (return data)',
  'CREMUL: 600 kr etablering, 80 kr/mnd, 2,50 kr med KID og 2,75 kr uten KID':
    'CREMUL: NOK 600 setup, NOK 80/mo, NOK 2.50 with KID, and NOK 2.75 without KID',
  'Transaksjonsliste 701 A+B: 100 kr + porto per stk': 'Transaction list 701 A+B: NOK 100 + postage each',
  'Manuelt registrert KID: 100 kr per stk': 'Manually registered KID: NOK 100 each',
  'Ingen enkelt månedspris finnes i Corporate Netbank: prisen stables av abonnement per selskap, per bruker og per konto. Hver ny konto og ansatt øker den faste kostnaden, og Corporate Access Account Reporting koster 2 500 kr å etablere.':
    'There is no single monthly price in Corporate Netbank: charges stack per company, per user, and per account. Every new account and employee increases the fixed cost, and Corporate Access Account Reporting costs NOK 2,500 to set up.',
  'Corporate Netbank: 99 kr/selskap + 40 kr/bruker + 25 kr/konto per mnd':
    'Corporate Netbank: NOK 99/company + NOK 40/user + NOK 25/account per month',
  'Nordea Business: 99 kr/selskap + 40 kr/bruker (inntil 3 konti inkl., deretter 15 kr/konto); filtjenester +300 kr/mnd og 1 200 kr etablering':
    'Nordea Business: NOK 99/company + NOK 40/user (up to 3 accounts incl., then NOK 15/account); file services +NOK 300/mo and NOK 1,200 setup',
  'Nordea Basis (liten bedrift): 159 kr/mnd inkl. Nordea Business, 1 bruker, 3 konti og Bankkort Bedrift':
    'Nordea Basis (small business): NOK 159/mo incl. Nordea Business, 1 user, 3 accounts, and Bankkort Bedrift',
  'Corporate Access Lite (inntil 3 konti): 100 kr/mnd': 'Corporate Access Lite (up to 3 accounts): NOK 100/mo',
  'Corporate Access Account Reporting: 2 500 kr etablering + 75 kr/konto/mnd':
    'Corporate Access Account Reporting: NOK 2,500 setup + NOK 75/account/mo',

  // Cultura Bank
  'AS m.fl. (25 kr forening)': 'AS etc. (NOK 25 clubs)',
  '75 kr for AS, ANS/DA og stiftelser; 25 kr for FLI eller næringskode som starter med 94':
    'NOK 75 for AS, ANS/DA, and foundations; NOK 25 for associations (FLI) or NACE codes starting with 94',
  '75 kr + 200 kr bankintegrasjon': 'NOK 75 + NOK 200 integration',
  '75 kr nettbank + 200 kr direkte bankintegrasjon':
    'NOK 75 online banking + NOK 200 direct bank integration',
  'bankintegrasjon (nettbank 0 kr)': 'integration (banking NOK 0)',
  'etablering av direkte bankintegrasjon (etablering av nettbank er 0 kr)':
    'direct bank integration setup (online banking setup is NOK 0)',
  'laveste pris per KID': 'lowest fee per KID',
  'OCR-giro, Egiro og Innbetaling total: 500 kr etablering og 80 kr/mnd per avtale':
    'OCR-giro, Egiro, and Innbetaling total: NOK 500 setup and NOK 80/mo per agreement',
  'Transaksjonspris med KID: 1,00 kr (lavest i oversikten)':
    'Transaction fee with KID: NOK 1.00 (lowest in this comparison)',
  'Transaksjonspris uten KID / med melding: 2,00 kr':
    'Transaction fee without KID / with message: NOK 2.00',
  'Filforsendelse til/fra MPS: 2 kr per fil. Endring av avtale: 150 kr. OCR-giro liste: 80 kr':
    'File transfer to/from MPS: NOK 2 per file. Agreement change: NOK 150. OCR-giro list: NOK 80',
  'Kort og oversiktlig prisliste med to brukere inkludert, ingen etableringsgebyr på nettbank og laveste OCR-pris per KID-innbetaling (1,00 kr). Hovedkostnaden utenfor månedsprisen er engangsgebyret på 1 500 kr for direkte bankintegrasjon.':
    'Short, clear price list with two users included, no online banking setup fee, and the lowest OCR fee per incoming KID payment (NOK 1.00). The main cost outside the monthly fee is the NOK 1,500 one-time setup fee for direct bank integration.',
  'Etablering nettbank: 0 kr (to brukere inkludert)': 'Online banking setup: NOK 0 (two users included)',
  'Ekstra bruker: 50 kr i opprettelse, 0 kr/mnd': 'Additional user: NOK 50 setup, NOK 0/mo',
  'Utbetaling med KID: 2 kr. Uten KID: 3 kr (4 kr via direkte bankintegrasjon). Lønn: 2 kr':
    'Outgoing payment with KID: NOK 2. Without KID: NOK 3 (NOK 4 via direct bank integration). Payroll: NOK 2',
  'Mobilbank: 50 kr etablering, 0 kr/mnd': 'Mobile banking: NOK 50 setup, NOK 0/mo',
  'SEPA-betaling til utlandet: 2 kr (øvrige utenlandsbetalinger: 60 kr)':
    'SEPA international payment: NOK 2 (other international payments: NOK 60)',

  // SpareBank 1 SMN
  'en bruker inkludert': 'one user included',
  'nettbank bedrift uten integrasjon, en bruker inkludert':
    'business online banking without integration, one user included',
  'integrasjon mot økonomisystem': 'accounting system integration',
  'integrasjon mot bedriftens økonomisystem': 'integration with the company\'s accounting system',
  'nettbank og integrasjon': 'online banking and integration',
  '0 kr for både etablering av nettbank og integrasjon mot økonomisystem':
    'NOK 0 for both online banking setup and accounting system integration',
  'Ny OCR-avtale: 500 kr etablering, 95 kr/mnd per avtale og 2,00 kr per OCR-transaksjon (også feil KID og underspesifikasjon)':
    'New OCR agreement: NOK 500 setup, NOK 95/mo per agreement, and NOK 2.00 per OCR transaction (including invalid KID and sub-specifications)',
  'Innhenting av returdata / filforsendelse til eller fra Nets: 5 kr':
    'Retrieval of return data / file transfer to or from Nets: NOK 5',
  'Manuelt registrert KID: 5,40 kr. Endring på OCR-avtale: 500 kr':
    'Manually registered KID: NOK 5.40. Change to OCR agreement: NOK 500',
  'OCR giro liste 701 A+B sammendrag: 70 kr + porto':
    'OCR giro list 701 A+B summary: NOK 70 + postage',
  'Gratis nettbank, gratis bankavstemmingsfil og 0 kr i etablering for både nettbank og integrasjon. Integrasjonsprisen er ett enkelt tall, og påslagene er primært ekstra brukere og ordinære transaksjonsgebyrer.':
    'Free online banking, free reconciliation files, and NOK 0 setup for both online banking and integration. The integration price is a single flat figure, and add-ons are mainly extra users and ordinary transaction fees.',
  'Ekstra bruker i nettbank bedrift: 50 kr/mnd': 'Additional user in business online banking: NOK 50/mo',
  'Tilknytning annen nettbank: 90 kr/mnd per bedrift (0 kr etablering)':
    'Linking another online bank: NOK 90/mo per business (NOK 0 setup)',
  'Bankavstemmingsfil: 0 kr. Betaling med KID: 1,50 kr. Lønn: 1,75 kr. Med melding: 4,50 kr':
    'Bank reconciliation file: NOK 0. Payment with KID: NOK 1.50. Payroll: NOK 1.75. With message: NOK 4.50',
  'Lag og foreninger: 0 kr Basis, 170 kr/mnd Integrert (ekstra bruker 0 kr)':
    'Clubs and associations: NOK 0 Basis, NOK 170/mo Integrert (additional user NOK 0)',
  'Kontoholdsgebyr 500 kr/år gjelder kun inaktive konti uten transaksjoner siste år og saldo under 10 000 kr':
    'Account maintenance fee of NOK 500/yr applies only to inactive accounts with zero transactions in the prior year and a balance under NOK 10,000',

  // SpareBank 1 Østlandet
  'uten filoverføring': 'without file transfer',
  'nettbank bedrift uten filoverføring (0 kr for lag og foreninger)':
    'business online banking without file transfer (NOK 0 for clubs and associations)',
  'med filoverføring': 'with file transfer',
  'hovedavtale med filoverføring mot økonomisystem (0 kr for lag og foreninger)':
    'main agreement with file transfer to accounting system (NOK 0 for clubs and associations)',
  'tilkobling av økonomisystem': 'connecting accounting system',
  'etableringspris for tilkobling av økonomisystem': 'setup fee for connecting accounting system',
  'OCR: 500 kr registrering/endring, 95 kr/mnd per konto og 2,00 kr per OCR-transaksjon':
    'OCR: NOK 500 registration/change, NOK 95/mo per account, and NOK 2.00 per OCR transaction',
  'eGiro Innbetaling pluss: 500 kr etablering, 95 kr/mnd, 2,00 kr med KID og 3,00 kr uten KID':
    'eGiro Innbetaling pluss: NOK 500 setup, NOK 95/mo, NOK 2.00 with KID, and NOK 3.00 without KID',
  'Filforsendelse til og fra Nets: 5 kr per fil': 'File transfer to and from Nets: NOK 5 per file',
  'Integrasjon koster 2,5× nettbankprisen og krever oppsettet «med filoverføring» samt 500 kr i tilkoblingsgebyr. Tilleggsavtaler (85 kr/mnd) og ekstra brukere (40 kr/mnd) prises hver for seg.':
    'Integration costs 2.5× the online banking price and requires the "with file transfer" setup plus a NOK 500 connection fee. Additional agreements (NOK 85/mo) and extra users (NOK 40/mo) are billed separately.',
  'Ekstra bruker utover en administrator: 40 kr/mnd':
    'Additional user beyond one administrator: NOK 40/mo',
  'Tilleggsavtale: 85 kr/mnd (0 kr etablering)': 'Additional agreement: NOK 85/mo (NOK 0 setup)',
  'Utbetaling: 1,75 kr med KID, 3 kr med strukturert melding, 5,50 kr med melding, 2 kr lønn':
    'Outgoing payment: NOK 1.75 with KID, NOK 3 with structured message, NOK 5.50 with message, NOK 2 payroll',
  'Lag og foreninger: 0 kr for nettbank og hovedavtale med filoverføring':
    'Clubs and associations: NOK 0 for online banking and main agreement with file transfer',
  'Oppsett av ny økonomisystemleverandør med SFTP: 5 000 kr':
    'Setup of a new accounting system provider with SFTP: NOK 5,000',

  // SpareBank 1 Sør-Norge
  'tidl. SpareBank 1 SR-Bank': 'formerly SpareBank 1 SR-Bank',
  'Basis (0 kr for ENK)': 'Basis (NOK 0 for ENK)',
  'Basis månedsavgift; 0 kr for enkeltpersonforetak': 'Basis monthly fee; NOK 0 for sole proprietorships (ENK)',
  Integrert: 'Integrert tier',
  'Nettbank Bedrift Integrert': 'Nettbank Bedrift Integrert',
  'Integrert (Basis 0 kr)': 'Integrert (Basis NOK 0)',
  'etablering av Integrert (Basis koster 0 kr i etablering)': 'Integrert setup (Basis setup is NOK 0)',
  'Innbetalingstjenester (OCR, Cremul og Innbetaling Total): 500 kr etablering/endring og 95 kr/mnd per tjeneste':
    'Incoming payment services (OCR, Cremul, and Innbetaling Total): NOK 500 setup/change and NOK 95/mo per service',
  'Innbetaling med KID: 2,25 kr. Innbetaling uten KID: 2,50 kr':
    'Incoming payment with KID: NOK 2.25. Incoming payment without KID: NOK 2.50',
  'Filforsendelse per fil: 5 kr. OCR kvitteringsliste: 100 kr':
    'File transfer per file: NOK 5. OCR receipt list: NOK 100',
  'Bytte av KID-referanse eller test mot MPS: 2 000 kr':
    'Changing KID reference or testing against MPS: NOK 2,000',
  'Tydelige trinn, men Integrert koster over tre ganger Basis, hver ekstra bruker koster 50 kr/mnd, bankavstemming koster 2,50 kr per fil og SFTP-mottak koster 5 000 kr å etablere.':
    'Clear tiers, but Integrert costs over three times Basis, each additional user costs NOK 50/mo, bank reconciliation costs NOK 2.50 per file, and SFTP reception costs NOK 5,000 to set up.',
  'Ekstra bruker: 50 kr/mnd': 'Additional user: NOK 50/mo',
  'Klient-/datteravtale knyttet til regnskapskontor: 60 kr/mnd':
    'Client/subsidiary agreement linked to accounting firm: NOK 60/mo',
  'Bankavstemming per fil: 2,50 kr. SFTP-mottak: 5 000 kr etablering':
    'Bank reconciliation per file: NOK 2.50. SFTP reception: NOK 5,000 setup',
  'Utbetaling: 1,75 kr med KID, 1,95 kr lønn, 5,50 kr med melding/strukturert info':
    'Outgoing payment: NOK 1.75 with KID, NOK 1.95 payroll, NOK 5.50 with message/structured info',

  // Landkreditt Bank
  '100 kr landbruk/forening': 'NOK 100 farm/clubs',
  'en bruker inkludert; 100 kr for lag/foreninger og landbrukskunder':
    'one user included; NOK 100 for clubs/associations and agricultural customers',
  'med filutveksling': 'with file exchange',
  'nettbank med filutveksling (200 kr for lag/foreninger og landbrukskunder)':
    'online banking with file exchange (NOK 200 for clubs/associations and agricultural customers)',
  'med filutveksling (uten: 0 kr)': 'file exchange (without: NOK 0)',
  'etablering eller overgang til nettbank med filutveksling (uten filutveksling: 0 kr)':
    'setup or upgrade to online banking with file exchange (without file exchange: NOK 0)',
  '150 kr via ERP; test 1 000–1 600 kr': 'NOK 150 via ERP; test NOK 1,000–1,600',
  'OCR-avtale (via Nets): 90 kr/mnd og 2,25 kr per transaksjon med KID':
    'OCR agreement (via Nets): NOK 90/mo and NOK 2.25 per transaction with KID',
  'Registrering/endring av avtale: 500 kr (150 kr når avtalen registreres av ERP-leverandør)':
    'Agreement registration/change: NOK 500 (NOK 150 when registered by an ERP provider)',
  'Testgebyr ved etablering: 1 000 kr (test uten giro) eller 1 600 kr ved etablering/endring':
    'Testing fee on setup: NOK 1,000 (test without giro) or NOK 1,600 on setup/change',
  'Innbetaling Total / Egiro: 90 kr/mnd, 2,25 kr med KID og 2,50 kr uten KID/med melding':
    'Innbetaling Total / Egiro: NOK 90/mo, NOK 2.25 with KID, and NOK 2.50 without KID/with message',
  'Filforsendelse fra MPS: 5 kr. Transaksjonsliste per konto: 100 kr':
    'File transfer from MPS: NOK 5. Transaction list per account: NOK 100',
  'Høyeste nettbankpris blant de rene sparebankene, og filutveksling koster 1 500 kr å etablere pluss 5 kr per fil. CREMUL via Evry koster 2 000 kr i etablering og 350 kr/mnd, og OCR-testing kan gi betydelige engangsgebyrer.':
    'Highest online banking price among standalone savings banks, and file exchange costs NOK 1,500 to set up plus NOK 5 per file. CREMUL via Evry costs NOK 2,000 setup and NOK 350/mo, and OCR testing can add substantial one-time fees.',
  'Ekstra bruker: 40 kr/mnd + 50 kr i innmeldingsavgift':
    'Additional user: NOK 40/mo + NOK 50 registration fee',
  'Fil inn og ut av Nettbank Bedrift (OCR, Egiro, remittering m.m.): 5 kr per fil':
    'File in and out of Nettbank Bedrift (OCR, Egiro, remittance, etc.): NOK 5 per file',
  'CREMUL via Evry: 2 000 kr etablering + 350 kr/mnd': 'CREMUL via Evry: NOK 2,000 setup + NOK 350/mo',
  'Overgang fra uten til med filutveksling: 1 500 kr':
    'Upgrading from without to with file exchange: NOK 1,500',
  'Utbetaling med KID: 2,25 kr': 'Outgoing payment with KID: NOK 2.25',

  // Sparebanken Norge
  'tidl. Sparebanken Vest og Sparebanken Sør': 'formerly Sparebanken Vest and Sparebanken Sør',
  'basis kundeforhold (nettbank 0 kr)': 'base fee (online banking NOK 0)',
  'basis kundeforhold 95 kr/mnd; selve standard nettbank bedrift med en bruker er 0 kr':
    'basic customer relationship NOK 95/mo; standard business online banking with one user is NOK 0',
  'inkl. basis kundeforhold': 'incl. base relationship fee',
  'tillegg for regnskapsintegrasjon/filtjenester 350 kr/mnd (inkluderer eventuell pris for basis kundeforhold)':
    'add-on for accounting integration/file services NOK 350/mo (includes any basic customer relationship fee)',
  'SFTP ISO20022: 10 000 kr': 'SFTP ISO20022: NOK 10,000',
  '0 kr for standard nettbank/integrasjon; egen SFTP-tilgang for ISO20022-filer koster 10 000 kr':
    'NOK 0 for standard online banking/integration; dedicated SFTP access for ISO20022 files costs NOK 10,000',
  'OCR: 550 kr etablering, 95 kr/mnd og 2,25 kr per innbetaling med KID':
    'OCR: NOK 550 setup, NOK 95/mo, and NOK 2.25 per incoming KID payment',
  'eGiro innbetaling og Innbetaling total: 550 kr etablering, 95 kr/mnd, 2,25 kr med KID og 2,50 kr uten KID':
    'eGiro incoming and Innbetaling total: NOK 550 setup, NOK 95/mo, NOK 2.25 with KID, and NOK 2.50 without KID',
  'Filforsendelse til og fra MPS: 5 kr per konto og fil':
    'File transfer to and from MPS: NOK 5 per account and file',
  'Endring av avtale: 300 kr. Transaksjonslister fra MPS eller banken: 100 kr per liste':
    'Agreement change: NOK 300. Transaction lists from MPS or the bank: NOK 100 per list',
  'Standard nettbank står til 0 kr, men forutsetter obligatorisk «basis kundeforhold» til 95 kr/mnd. Utbetaling med melding koster 5,50 kr, og både datteravtaler, ekstra brukere og OCR-filforsendelser kommer i tillegg.':
    'Standard online banking is listed at NOK 0, but requires a mandatory "basic customer relationship" at NOK 95/mo. Outgoing payment with a message costs NOK 5.50, and subsidiary agreements, extra users, and OCR file transfers cost extra.',
  'Basis kundeforhold (obligatorisk for vanlige bedrifter): 95 kr/mnd (inkludert i 350 kr-prisen for regnskapsintegrasjon)':
    'Basic customer relationship (mandatory for regular businesses): NOK 95/mo (included in the NOK 350 accounting integration price)',
  'Ekstra bruker i standard nettbank: 50 kr/mnd': 'Additional user in standard online banking: NOK 50/mo',
  'Datteravtale: 100 kr/mnd uten integrasjon, 150 kr/mnd med regnskapsintegrasjon':
    'Subsidiary agreement: NOK 100/mo without integration, NOK 150/mo with accounting integration',
  'Utbetaling: 1,75 kr med KID, 2 kr lønn, 5,50 kr med melding eller strukturert info':
    'Outgoing payment: NOK 1.75 with KID, NOK 2 payroll, NOK 5.50 with message or structured info',
  'Egen SFTP-tilgang for ISO20022-betalingsfiler: 10 000 kr etablering. Bedriftskort: 300 kr/år + 2,50 kr per varekjøp':
    'Dedicated SFTP access for ISO20022 payment files: NOK 10,000 setup. Business card: NOK 300/yr + NOK 2.50 per purchase',

  // Handelsbanken
  'Nettbedrift, en bruker inkl.': 'Nettbedrift, one user incl.',
  'Nettbedrift (inkl. Insight), en bruker inkludert': 'Nettbedrift (incl. Insight), one user included',
  'Nettbedrift + filtjenester': 'Nettbedrift + file services',
  'Nettbedrift (250 kr) + filtjenester (250 kr), faktureres samlet':
    'Nettbedrift (NOK 250) + file services (NOK 250), billed together',
  'filtjenester (Nettbedrift 0 kr)': 'file services (Nettbedrift NOK 0)',
  'etableringspris for filtjenester (Nettbedrift uten filtjenester: 0 kr)':
    'file services setup fee (Nettbedrift without file services: NOK 0)',
  '120 kr/mnd og 850 kr fra 2027': 'NOK 120/mo and NOK 850 from 2027',
  'OCR Giro: 800 kr etablering (850 kr fra 1. jan. 2027), 110 kr/mnd (120 kr fra 2027) og 2,25 kr per innbetaling med KID':
    'OCR Giro: NOK 800 setup (NOK 850 from 1 Jan 2027), NOK 110/mo (NOK 120 from 2027), and NOK 2.25 per incoming KID payment',
  'Egiro / Innbetaling total: 800 kr etablering (850 kr fra 2027), 120 kr/mnd (130 kr fra 2027), 2,25 kr med KID og 2,75 kr uten KID':
    'Egiro / Innbetaling total: NOK 800 setup (NOK 850 from 2027), NOK 120/mo (NOK 130 from 2027), NOK 2.25 with KID, and NOK 2.75 without KID',
  'Filforsendelser per oppdrag: 6 kr. Endring eller sletting av avtale: 550 kr (600 kr fra 2027)':
    'File transfers per batch: NOK 6. Agreement change or cancellation: NOK 550 (NOK 600 from 2027)',
  'Manuelt registrert KID og transaksjonsliste A+B: 120 kr (130 kr fra 2027)':
    'Manually registered KID and transaction list A+B: NOK 120 (NOK 130 from 2027)',
  'Test av ny avtale/endring: 2 200 kr per påbegynt time (2 300 kr fra 2027)':
    'Testing a new agreement/change: NOK 2,200 per commenced hour (NOK 2,300 from 2027)',
  'Filtjenester dobler månedsprisen til 500 kr og koster 1 500 kr i etablering. OCR-prisene er også blant de høyeste, med varslet prisøkning fra 1. januar 2027 og høye gebyrer for endring og testing.':
    'File services double the monthly fee to NOK 500 and cost NOK 1,500 to set up. OCR prices are also among the highest, with an announced price increase from 1 January 2027 and high fees for changes and testing.',
  'Ekstra bruker utover 1: 40 kr/mnd': 'Additional user beyond 1: NOK 40/mo',
  'Tilleggsavtale: 100 kr/mnd': 'Additional agreement: NOK 100/mo',
  'Kontoinformasjon fra utenlandsk bank: 150 kr/konto/mnd':
    'Account information from a foreign bank: NOK 150/account/mo',
  'Host-to-host filkommunikasjon (SFTP): 5 000 kr/år (endres til 400 kr/mnd fra 1. jan. 2027)':
    'Host-to-host file communication (SFTP): NOK 5,000/yr (changing to NOK 400/mo from 1 Jan 2027)',

  // Danske Bank
  'District, per landmodul': 'District, per country module',
  'District: kontoopplysninger og onlinetjenester, per landmodul':
    'District: account information and online services, per country module',
  'District med filoverføring': 'District with file transfer',
  'District med filoverføring, per landmodul': 'District with file transfer, per country module',
  '1 000 District + 4 000 API': 'NOK 1,000 District + 4,000 API',
  '1 000 kr District + 4 000 kr API-integrasjon (eller 3 000 kr totalt for District med filoverføring)':
    'NOK 1,000 District + NOK 4,000 API integration (or NOK 3,000 total for District with file transfer)',
  'dyrest på OCR i oversikten': 'highest OCR fees in comparison',
  'OCR (prisliste 29. sep. 2026): 1 645 kr etablering/endring, 130 kr/mnd og 2,75 kr per KID (returinformasjon)':
    'OCR (price list 29 Sep 2026): NOK 1,645 setup/change, NOK 130/mo, and NOK 2.75 per KID (return data)',
  'eGiro (Cremul) / Innbetaling total: 1 645 kr etablering, 130 kr/mnd (hvis OCR ikke brukes), 2,75 kr med KID og 3,00 kr uten KID':
    'eGiro (Cremul) / Innbetaling total: NOK 1,645 setup, NOK 130/mo (if OCR is not used), NOK 2.75 with KID, and NOK 3.00 without KID',
  'Filforsendelse: 6 kr per oppdrag. Sletting av avtale: 440 kr':
    'File transfer: NOK 6 per batch. Agreement cancellation: NOK 440',
  'Test OCR: 1 860 kr. Transaksjonsliste: 130 kr per liste. Manuelt registrert KID: 105 kr':
    'OCR test: NOK 1,860. Transaction list: NOK 130 per list. Manually registered KID: NOK 105',
  'Dyreste oppstart og dyreste OCR-avtale i oversikten: 4 000 kr i engangsgebyr for API-integrasjon, 1 645 kr bare for å etablere OCR og 2,75 kr per KID-innbetaling. District prises per landmodul, og rapportmoduler kommer i tillegg.':
    'Highest setup fee and highest OCR agreement cost in this comparison: NOK 4,000 one-time fee for API integration, NOK 1,645 just to set up OCR, and NOK 2.75 per incoming KID payment. District is billed per country module, and reporting modules cost extra.',
  'API-integrasjon, engangsgebyr for etablering: 4 000 kr (eks. mva)':
    'API integration, one-time setup fee: NOK 4,000 (excl. VAT)',
  'Etablering District med filoverføring: 3 000 kr': 'District setup with file transfer: NOK 3,000',
  'Ekstra foretak på samme avtale: 1 000 kr etablering + 100 kr/mnd':
    'Additional entity on the same agreement: NOK 1,000 setup + NOK 100/mo',
  'Statistikk og rapporter: 110 kr/mnd (bedrift) / 330 kr/mnd (konsern)':
    'Statistics and reports: NOK 110/mo (company) / NOK 330/mo (group)',
  'Cash Flow Forecast: 790 kr/mnd (inkl. 2 brukere) + 250 kr per ekstra bruker (eks. mva)':
    'Cash Flow Forecast: NOK 790/mo (incl. 2 users) + NOK 250 per extra user (excl. VAT)',

  // Lunar Business
  'dansk e-pengeforetak, ikke norsk bank': 'Danish e-money institution, not a Norwegian bank',
  'Solo, for enkeltpersonforetak': 'Solo, for sole proprietorships (ENK)',
  'Solo-pakke for enkeltpersonforetak (ENK)': 'Solo plan for sole proprietorships (ENK)',
  'ingen integrasjon, kun CSV': 'no integration, CSV only',
  'ingen bankintegrasjon mot norske regnskapssystemer, bare manuell CSV-eksport':
    'no bank integration with Norwegian accounting systems, manual CSV export only',
  'gratis registrering': 'free registration',
  '0 kr i registrering og etablering': 'NOK 0 registration and setup',
  'ingen norsk OCR-avtale': 'no Norwegian OCR agreement',
  'Ingen norsk OCR-avtale': 'No Norwegian OCR agreement',
  'Lunar er en dansk utfordrerbank og er ikke tilkoblet norsk Nets/MPS OCR-avtale':
    'Lunar is a Danish challenger bank and is not connected to the Norwegian Nets/MPS OCR scheme',
  'Du kan ikke sende ut fakturaer med norsk KID som avstemmes automatisk i banken':
    'You cannot issue invoices with Norwegian KID that reconcile automatically in the bank',
  'Kunder må betale med fakturanummer i meldingsfeltet, og hver innbetaling må avstemmes manuelt':
    'Customers must pay using the invoice number in the message field, and each payment must be reconciled manually',
  'Selve prisen er lav og flat uten oppstartsgebyr, men det finnes verken regnskapsintegrasjon eller OCR/KID-avtale å kjøpe. Den reelle kostnaden er manuelt arbeid med avstemming og CSV-eksport.':
    'The headline price is low and flat with no setup fee, but neither accounting integration nor an OCR/KID agreement is available. The real cost is manual reconciliation and CSV export.',
  'Ingen KID/OCR-innbetaling og ingen norsk OCR-avtale':
    'No KID/OCR incoming payments and no Norwegian OCR agreement',
  'Ingen bankintegrasjon mot norske regnskapssystemer; kontoutskrift eksporteres som CSV':
    'No bank integration with Norwegian accounting systems; statements are exported as CSV',
  'Inkluderer Visa-kort og 3 % innskuddsrente inntil 1 mill. kr':
    'Includes a Visa card and 3% deposit interest up to NOK 1 million',

  // Findings, guides, rating scale & methodology
  'Hva tallene viser': 'What the numbers show',
  'Bankenes API-pakker spenner 89–550 kr/mnd': 'Bank API packages range from NOK 89 to 550/mo',
  '(6,2× forskjell), men støttes ikke og trengs ikke i Myntos: du betaler i praksis bare for å slippe å fornye PSD2-samtykket med BankID hver 180. dag.':
    '(a 6.2× difference), but are not supported or needed in Myntos: in practice you are only paying to avoid renewing PSD2 consent with BankID every 180 days.',
  'KID og OCR varierer mer enn mange tror:': 'KID and OCR vary more than most expect:',
  'Månedsavgift fra 0 kr (Folio Standard+) og 80 kr (Cultura Bank) til 130 kr (Danske Bank). Pris per KID-innbetaling går fra 1,00 kr til 2,75 kr.':
    'Monthly fees run from NOK 0 (Folio Standard+) and NOK 80 (Cultura Bank) up to NOK 130 (Danske Bank). Per-KID payment fees range from NOK 1.00 to NOK 2.75.',
  'Etablering av OCR koster 0–1 645 kr:': 'OCR setup costs NOK 0–1,645:',
  'Folio tar 0 kr og DNB 300 kr, mens de fleste sparebankene ligger på 500–550 kr og Danske Bank tar 1 645 kr.':
    'Folio charges NOK 0 and DNB NOK 300, while most savings banks charge NOK 500–550 and Danske Bank charges NOK 1,645.',
  'Pass på gebyret for innbetalinger uten KID:': 'Watch out for the fee on incoming payments without KID:',
  'På avtaler med totalinnbetaling (som DNB Innbetalingsavtale, eGiro og Cremul) tar bankene ofte 2,00–3,00 kr også for vanlige overføringer, refusjoner og Vipps- eller Stripe-utbetalinger.':
    'On full incoming-payment agreements (such as DNB Innbetalingsavtale, eGiro, and Cremul), banks often charge NOK 2.00–3.00 even on regular transfers, refunds, and Vipps or Stripe payouts.',
  '«0 kr» betyr sjelden gratis bank:': '"NOK 0" rarely means free banking:',
  'Hos DNB krever vanlig drift pakken Banktjenester (69 kr/mnd), og Sparebanken Norge krever basis kundeforhold (95 kr/mnd). SpareBank 1 SMN har reelt 0-gulv uten obligatorisk pakke.':
    'At DNB, day-to-day operations require the Banktjenester package (NOK 69/mo), and Sparebanken Norge requires a basic customer relationship (NOK 95/mo). SpareBank 1 SMN has a true NOK 0 floor without a mandatory bundle.',
  'Oppdaterte sammenslåinger og prislister:': 'Updated mergers and price lists:',
  'Sparebanken Vest og Sparebanken Sør har nå samlet prislisten under':
    'Sparebanken Vest and Sparebanken Sør have now unified their price list under',
  ', og Handelsbanken har varslet nye OCR-priser fra 1. januar 2027.':
    ', and Handelsbanken has announced new OCR prices taking effect on 1 January 2027.',
  'Hvorfor KID og OCR er avgjørende': 'Why KID and OCR matter',
  'KID knytter en innbetaling automatisk til riktig faktura. For å bruke KID må bedriften ha en aktiv OCR-avtale i banken (driftet av Mastercard Payment Services). Kostnaden består nesten alltid av tre deler: et engangsgebyr for etablering, en fast månedsavgift per avtale og stykkpris per innkommende betaling.':
    'KID automatically matches an incoming payment to the right invoice. To use KID, your company needs an active OCR agreement with its bank (operated by Mastercard Payment Services). The cost almost always has three parts: a one-time setup fee, a fixed monthly fee per agreement, and a per-payment transaction fee.',
  'Sender du bare noen få fakturaer i måneden, trenger du ikke OCR-avtale i det hele tatt: kunden betaler vanlig til kontonummeret med fakturanummeret i meldingsfeltet. Utenlandske e-pengeforetak mangler ofte både norsk OCR-avtale og bankintegrasjon, slik at du heller ikke får muligheten når volumet vokser.':
    'If you only send a handful of invoices a month, you do not need an OCR agreement at all: the customer pays to your account number with the invoice number in the message field. Foreign e-money providers often lack both Norwegian OCR agreements and bank integration, so you will not have that option when volume grows.',
  'Uten KID/OCR her:': 'Without KID/OCR here:',
  'Hvorfor Myntos ikke bruker bankenes API-pakker':
    'Why Myntos does not use bank API packages',
  'Ingen av bankene selger et åpent utvikler-API til denne prisen, og Myntos støtter ikke bankenes egne månedlige API-pakker i dag. Det du egentlig får for 89–550 kr/mnd hos banken er i hovedsak en permanent kobling mot utvalgte regnskapssystemer (som Fiken, Tripletex, PowerOffice Go eller Visma), i stedet for å fornye et vanlig PSD2-samtykke med BankID hver 180. dag.':
    'None of the banks sell an open developer API at this price, and Myntos does not support banks\' own monthly API packages today. What you actually get for NOK 89–550/mo from the bank is essentially a permanent connection to selected accounting systems (such as Fiken, Tripletex, PowerOffice Go, or Visma), instead of renewing a standard PSD2 consent with BankID every 180 days.',
  'I Myntos kan du alltid avstemme gratis med kontoutskrift (camt.053), OCR-fil og betalingsfil (pain.001) uten å betale bankens API-pakke. Vil du ha automatisk kontosynk og direkte utbetalinger, kan du aktivere PSD2-bankkobling via ZTL Payment (krever aktivt betalt abonnement, ikke prøveperiode; støtter 90 norske banker) og bare fornye samtykket med BankID to ganger i året.':
    'In Myntos you can always reconcile for free with bank statements (camt.053), OCR files, and payment files (pain.001) without paying for your bank\'s API package. If you want automatic account sync and direct payouts, you can enable PSD2 bank integration via ZTL Payment (requires an active paid subscription, not a free trial; supports 90 Norwegian banks) and simply renew consent with BankID twice a year.',
  'Gjennomførte utgående PSD2-betalinger koster 2,50 kr innenlands, 5,00 kr per innenlands lønnstransaksjon og 0 kr for utland (eks. mva, fakturert månedlig når samlet beløp når 100 kr). Flere banker krever likevel en ordinær bedriftspakke i nettbanken før PSD2-samtykke kan aktiveres, så kontroller vilkårene hos banken din.':
    'Completed outgoing PSD2 payments cost NOK 2.50 domestically, NOK 5.00 per domestic salary transaction, and NOK 0 internationally (excl. VAT, invoiced monthly once total unbilled fees reach NOK 100). Several banks still require a regular business online-banking package before PSD2 consent can be activated, so check your bank\'s terms.',
  'Hvordan «skjulte gebyrer» er vurdert': 'How "hidden fees" are rated',
  'Nivået viser hvor stor del av den reelle kostnaden som ligger':
    'The rating shows how much of the true cost sits',
  utenfor: 'outside',
  'månedsprisen (ekstra brukere, kontoer, stykkpris per betaling, OCR-tillegg og etableringsgebyr). Klikk':
    'the monthly fee (additional users, accounts, per-payment charges, OCR add-ons, and setup fees). Click',
  'på en bank for full begrunnelse.': 'on any bank for the full rationale.',
  'Månedsprisen dekker nettbank og integrasjon. Ingen stykkpris på vanlige betalinger.':
    'The monthly fee covers online banking and integration. No per-item charge on regular payments.',
  'Ett eller to tydelige påslag, typisk per ekstra bruker eller OCR-transaksjon. Lite eller ingen etableringsgebyr.':
    'One or two clear add-ons, typically per extra user or OCR transaction. Little or no setup fee.',
  'Flere påslag, stykkpris på ordinære betalinger, eller etableringsgebyr som må regnes inn.':
    'Multiple add-ons, per-item charges on standard payments, or a setup fee you need to factor in.',
  'Prisen stables av flere abonnementsledd, eller oppstart og OCR-etablering koster tusenvis av kroner.':
    'The price stacks across multiple subscription layers, or setup and OCR establishment cost thousands of kroner.',
  'Metode og rettelser': 'Methodology and corrections',
  'Hvert tall er lest direkte fra bankens egen publiserte prisliste på kontrolldatoen, ikke fra tredjeparts sammenligningssider. Der banken har flere pakker, brukes den rimeligste pakken med regnskapsintegrasjon i «Nettbank + API». Priser som ikke er publisert, merkes':
    'Every figure is read directly from the bank\'s own published price list on the verification date, not from third-party comparison sites. Where a bank offers multiple packages, the cheapest package that includes accounting integration is used under "Online banking + API". Unpublished prices are marked',
  'og estimeres aldri. Datagrunnlaget ligger åpent i':
    'and are never estimated. The underlying dataset is publicly available in',
  'Mangler banken din, eller har en pris endret seg?':
    'Is your bank missing, or has a price changed?',
  'Send inn en rettelse med lenke til prislisten':
    'Submit a correction with a link to the price list',
  ', så blir raden oppdatert med ny dato.': ', and the row will be updated with a new date.',

  // ===========================================================================
  // /kom-i-gang/ & /kom-i-gang/*: Migration guides
  // ===========================================================================
  Brødsmuler: 'Breadcrumb',
  'Støttede eksportformater': 'Supported export formats',
  'Slipp eksportfilene under «Hent regnskapet fra et annet program». Myntos gjenkjenner formatet automatisk og henter kontoer, parter, inngående balanse og bilag for hvert år. Tripletex-utskrifter (PDF) og bilagsarkiv (ZIP) kobles rett på bilagene etterpå.':
    'Drop your export files under "Import your books from another program". Myntos detects the format automatically and imports accounts, counterparties, opening balances, and vouchers for each year. Tripletex printouts (PDF) and voucher archives (ZIP) attach straight to the vouchers afterwards.',
  'Filformater som støttes': 'Supported file formats',
  'Fiken & Visma komplett ZIP': 'Fiken & Visma complete ZIP',
  'Tripletex Årsregnskap (ZIP / CSV)': 'Tripletex annual accounts (ZIP / CSV)',
  'Tripletex bilagsutskrift (PDF)': 'Tripletex voucher printout (PDF)',
  'Slik starter du i Myntos': 'How to get started in Myntos',
  'Opprett konto og selskap': 'Create an account and company',
  'Registrer deg, og legg inn selskapet med organisasjonsnummer. Kontoplan med næringsspesifikasjon, mva-koder og regnskapsår settes opp automatisk.':
    'Sign up and add your company using its organisation number. The chart of accounts with business specification mapping, VAT codes, and financial years are set up automatically.',
  'Last opp SAF-T-filene under «Hent regnskapet fra et annet program»':
    'Upload your SAF-T files under "Import your books from another program"',
  'En fil per regnskapsår, så langt tilbake du vil ha regnskapet i Myntos, pluss inneværende år. Filene leses på serveren (du kan lukke siden), og du ser nøyaktig hva som blir ført før noe bokføres.':
    'One file per financial year, as far back as you want your books in Myntos, plus the current year. Files are processed on the server (you can close the page), and you see exactly what will be posted before anything is recorded.',
  'Se over og før': 'Review and post',
  'Alt føres i en samlet operasjon når du sier ja, med bilagsnumrene fra det gamle programmet. Tidligere ferdige år avslutter du under Årsavslutning.':
    'Everything is posted in one atomic operation when you confirm, preserving voucher numbers from your previous program. Close prior completed years under Year-end closing.',
  'Legg inn nye kunder og leverandører når de kommer':
    'Add new customers and suppliers as you go',
  'De som står i SAF-T-filene, kom med derfra. Nye legger du inn når du handler med dem. Hver part får en balansekonto, slik SAF-T krever.':
    'Those listed in the SAF-T files were imported automatically. Add new ones as you do business with them. Each counterparty receives a subledger account as required by SAF-T.',
  'Før fra og med datoen du flyttet': 'Keep books from the date you switched',
  'Registrer inn- og utbetalinger med type og PDF. Dokumentasjonen for bilagene som ble hentet, ligger i bilagsarkivet til det gamle programmet: ta vare på det sammen med SAF-T-filene. Kommer du fra Tripletex, kan du også legge den inn i Myntos fra utskriften av bilagene.':
    'Record incoming and outgoing payments with type and PDF. Supporting documents for imported vouchers live in your previous program\'s voucher archive: keep that archive alongside the SAF-T files. If you are coming from Tripletex, you can also attach them in Myntos from the voucher printout.',
  'Flytt regnskapet til Myntos: kom i gang': 'Move your books to Myntos: get started',
  'Ta med deg regnskapet fra der du er nå': 'Bring your books from where you are now',
  'Alle norske regnskapsprogrammer må kunne gi deg dataene dine i SAF-T-format. Guidene under viser hvor knappen ligger i hvert program, hva du bør laste ned i tillegg, og hvordan du begynner i Myntos uten å føre det samme året to ganger.':
    'All Norwegian accounting programs must be able to export your data in SAF-T format. The guides below show where the button is in each program, what else you should download, and how to start in Myntos without bookkeeping the same year twice.',
  'Velg programmet du kommer fra': 'Choose the program you are switching from',
  'Komplett eksport, bilagsarkiv og SAF-T per regnskapsår.':
    'Complete export, voucher archive, and SAF-T per financial year.',
  'Les guiden': 'Read the guide',
  'SAF-T, Årsregnskap CSV-eksport (ZIP), bilagsutskrift (PDF) og lister.':
    'SAF-T, annual accounts CSV export (ZIP), voucher printout (PDF), and lists.',
  'Eksportkø med versjonsvalg: v1.30 eller v1.40.':
    'Export queue with version selection: v1.30 or v1.40.',
  'SAF-T ligger under rapportene, ved siden av Skatteetaten.':
    'SAF-T is under reports, next to the Skatteetaten section.',
  'DNB Regnskap, SpareBank 1, Visma, Luca og resten.':
    'DNB Regnskap, SpareBank 1, Visma, Luca, and the rest.',
  'Fiken, Tripletex, Conta, PowerOffice Go m.fl. side ved side med Myntos: priser, funksjoner og forskjeller.':
    'Fiken, Tripletex, Conta, PowerOffice Go, and more side by side with Myntos: pricing, features, and differences.',
  'Se sammenligningen': 'See the comparison',
  'Før du flytter': 'Before you switch',
  'Rekkefølgen betyr mer enn tempoet. Det som gjør en flytting vond, er nesten alltid at ett av punktene under ble gjort etter det neste.':
    'Order matters more than speed. What makes a switch painful is almost always doing one of the steps below after the next one.',
  'Flytt ved et periodeskille': 'Switch at a period boundary',
  'Et årsskifte er best. Midt i et år henter Myntos årets bilag fra SAF-T-filen, og da er skillet mellom to mva-terminer det enkleste: terminene før sender det gamle programmet, resten sender du fra Myntos.':
    'Year-end is best. Mid-year, Myntos imports the year\'s vouchers from the SAF-T file, making the boundary between two VAT periods the cleanest cut: submit earlier periods from your old program and the rest from Myntos.',
  'Fullfør lønnsåret i det gamle programmet': 'Finish the payroll year in your old program',
  'Har du kjørt lønn i år, kjør den ferdig og send a-meldingene derfra. A-meldingen er kumulativ gjennom året, og et halvt lønnsår i hvert system er ekte arbeid å rydde opp i.':
    'If you have run payroll this year, finish the payroll year and submit the a-melding returns from there. A-melding reporting is cumulative across the year, and splitting a payroll year across two systems creates real cleanup work.',
  'Avslutt perioden før du eksporterer': 'Close the period before exporting',
  'En SAF-T-fil er et øyeblikksbilde. Fører du noe i perioden etter eksporten, må filen lages på nytt, ellers har du to versjoner av samme år.':
    'A SAF-T file is a snapshot. If you post anything in the period after exporting, you must re-export the file, or you will end up with two versions of the same year.',
  'Last ned alt før du sier opp': 'Download everything before cancelling',
  'Oppbevaringsplikten er som hovedregel fem år etter regnskapsårets slutt, og den følger deg, ikke abonnementet ditt. Når abonnementet er sagt opp, er ikke lenger nedlastingsknappen ditt problem å nå, men ditt problem å ha mistet.':
    'The statutory retention period is normally five years after the end of the financial year, and that obligation stays with you, not your subscription. Once the subscription is cancelled, losing access to the download button is your problem.',
  'Lagre kopien et sted du finner den igjen': 'Store the copy somewhere you will find it again',
  'Filene fra det gamle programmet er dokumentasjonen din helt til de fem årene er ute. En mappe i skyen med to-faktor er nok; nedlastingsmappen på en laptop er det ikke.':
    'The files from your previous program are your statutory documentation until those five years have passed. A cloud folder protected with two-factor authentication is enough; a laptop\'s Downloads folder is not.',
  'Ingen av stegene krever at du fører historikken på nytt. Den ligger i filene du nettopp lastet ned.':
    'None of the steps require you to re-enter your history. It is all in the files you just downloaded.',
  'Klar til å begynne?': 'Ready to begin?',
  'Opprett kontoen først, så har du et sted å legge tallene når eksporten er ferdig.':
    'Create your account first so you have somewhere to put your numbers once the export finishes.',
  'Har du eksporten?': 'Already have your export?',
  'Last opp SAF-T-filene, en per år, så henter Myntos regnskapet, også tidligere år.':
    'Upload your SAF-T files, one per year, and Myntos will import your books, including prior years.',

  // /kom-i-gang/annet-program/
  'Flytte fra et annet program til Myntos': 'Switch from another program to Myntos',
  'et annet program': 'another program',
  'Alle norske regnskapssystemer må kunne levere SAF-T Regnskap. Det er et krav fra Skatteetaten, ikke en funksjon leverandøren velger. Så selv om menyen ser annerledes ut enn i guidene over, finnes filen.':
    'All Norwegian accounting systems must be able to export SAF-T Financial. It is a requirement from Skatteetaten, not an optional feature chosen by the vendor. So even if the menu looks different from the guides above, the export exists.',
  'Har du SAF-T-filene fra et annet program?': 'Do you have the SAF-T files from another program?',
  'Last dem opp, så henter Myntos regnskapet, også tidligere år.':
    'Upload them and Myntos will import your books, including prior years.',
  'Hent dataene ut av et annet program': 'Export your data from another program',
  'Let etter ordet SAF-T': 'Look for the word SAF-T',
  'Den ligger nesten alltid ett av tre steder: under innstillinger («Eksport»), under rapporter («Til Skatteetaten»), eller på kontoplanen. Søkefeltet i hjelpesenteret til leverandøren er raskere enn å lete i menyen.':
    'It is almost always in one of three places: under settings ("Export"), under reports ("To Skatteetaten"), or on the chart of accounts. Searching the vendor\'s help centre is faster than hunting through menus.',
  'Velg riktig versjon hvis du blir spurt': 'Pick the right version if asked',
  'v1.30 gjelder for perioder til og med 2026. v1.40 er obligatorisk for perioder fra 1. januar 2027. Blir du ikke spurt, velger programmet for deg.':
    'v1.30 applies to periods up to and including 2026. v1.40 is mandatory for periods starting 1 January 2027. If you are not asked, the program selects it for you.',
  'Last ned bilagsarkivet i tillegg': 'Download the voucher archive as well',
  'SAF-T inneholder posteringene, ikke nødvendigvis kvitteringene. Se etter en egen eksport av bilag, vedlegg eller dokumenter.':
    'SAF-T contains the ledger entries, not necessarily the receipts. Look for a separate export for vouchers, attachments, or documents.',
  'Får du den ikke ut, be om den skriftlig': 'If you cannot export it, request it in writing',
  'Regnskapsdataene er dine. Finner du ingen eksport i programmet, be leverandøren eller regnskapsføreren om SAF-T-filen på e-post, så har du både filen og dokumentasjon på at du ba om den.':
    'Your accounting data belongs to you. If you cannot find an export in the program, request the SAF-T file from the vendor or your accountant by email, so you get both the file and written proof that you asked for it.',
  'Verdt å vite': 'Good to know',
  'Kommer du fra DNB Regnskap eller SpareBank 1 Regnskap, er begge bygget på Unimicro og har samme SAF-T-eksportmeny under Importsentral.':
    'If you are coming from DNB Regnskap or SpareBank 1 Regnskap, both are built on Unimicro and share the same SAF-T export menu under Importsentral.',
  'Kommer du fra Visma eAccounting (Spiris), Fortnox eller Bokio, kan du laste opp både komplett firmaeksport (ZIP), SAF-T og nordisk SIE4 (.se/.si).':
    'If you are coming from Visma eAccounting (Spiris), Fortnox, or Bokio, you can upload a complete company export (ZIP), SAF-T, or Nordic SIE4 (.se/.si).',
  'Kommer du fra et eldre norsk system (Mamut, Visma Business/Global, Duett), Xero, QuickBooks eller et regneark, leser Myntos også GBAT10, hovedbok og saldobalanse i CSV/Excel samt bilagsarkiv som ZIP.':
    'If you are coming from an older Norwegian system (Mamut, Visma Business/Global, Duett), Xero, QuickBooks, or a spreadsheet, Myntos also reads GBAT10, general ledger and trial balance in CSV/Excel, and voucher archives as ZIP.',
  'Ta vare på dette': 'Keep these files',
  'SAF-T Regnskap for hvert regnskapsår': 'SAF-T Financial for every financial year',
  'Bilag, vedlegg og utgående fakturaer som PDF': 'Vouchers, attachments, and outgoing invoices as PDF',
  'Kunde- og leverandørliste, gjerne som CSV': 'Customer and supplier list, ideally as CSV',
  'Lønnsslipper og innsendte a-meldinger, hvis du har kjørt lønn':
    'Payslips and submitted a-melding returns, if you have run payroll',
  'Oppbevaringsplikten er som hovedregel fem år etter regnskapsårets slutt, og den følger deg, ikke abonnementet du nettopp sa opp.':
    'The statutory retention obligation is normally five years after the end of the financial year, and it stays with you, not the subscription you just cancelled.',
  Kilder: 'Sources',
  'Menyveiene over er hentet fra et annet program sine egne hjelpesider, kontrollert 13. august 2026. Stemmer ikke veien lenger, er kilden nærmere sannheten enn vi er.':
    'The menu paths above were taken from the respective vendor help pages, verified on 13 August 2026. If a path has changed, the source is closer to the truth than we are.',
  'Skatteetaten: SAF-T Regnskap (dokumentasjon på GitHub)':
    'Skatteetaten: SAF-T Financial (documentation on GitHub)',
  'DNB Regnskap: SAF-T-eksport': 'DNB Regnskap: SAF-T export',
  'Kommer du fra et annet sted?': 'Coming from somewhere else?',
  'Opprett kontoen mens eksporten pakkes': 'Create your account while the export is packaging',
  'Gratis, uten betalingsopplysninger. Selskapet settes opp med kontoplan og mva-koder med en gang du legger inn organisasjonsnummeret.':
    'Free, no payment details required. Your company is set up with a chart of accounts and VAT codes as soon as you enter the organisation number.',
  'Last opp SAF-T-filene, en per år. Myntos leser dem på serveren, viser hva som blir ført, og fører alt på en gang når du sier ja. Du kan lukke siden mens filene leses.':
    'Upload your SAF-T files, one per year. Myntos parses them on the server, shows what will be posted, and posts everything at once when you confirm. You can close the page while the files are being read.',

  // /kom-i-gang/conta/
  'Flytte fra Conta til Myntos': 'Switch from Conta to Myntos',
  'I Conta ligger SAF-T-eksporten der den logisk hører hjemme: under rapportene, i seksjonen for det som skal til Skatteetaten. Eksporten er en ZIP, og den låser ikke perioden. Det må du gjøre selv.':
    'In Conta, the SAF-T export sits right where you would expect: under reports, in the section for Skatteetaten filings. The export is a ZIP file, and it does not lock the period. You need to do that yourself.',
  'Har du SAF-T-filene fra Conta?': 'Do you have the SAF-T files from Conta?',
  'Hent dataene ut av Conta': 'Export your data from Conta',
  'Gå til regnskapsrapportene': 'Go to accounting reports',
  'Eksporten ligger sammen med det andre som sendes til Skatteetaten.':
    'The export sits alongside the other reports sent to Skatteetaten.',
  'Regnskapsrapporter → Til Skatteetaten → Eksporter regnskapsdata (SAF-T)':
    'Accounting reports (Regnskapsrapporter) → To Skatteetaten (Til Skatteetaten) → Export accounting data (Eksporter regnskapsdata, SAF-T)',
  'Velg perioden du vil ha ut': 'Select the period to export',
  'Ta hele regnskapsår framfor måneder. Et halvt år er sjelden det Skatteetaten spør etter, og det er tyngre å sette sammen igjen senere.':
    'Export full financial years rather than individual months. Half a year is rarely what Skatteetaten asks for, and it is harder to stitch back together later.',
  'Last ned ZIP-en og la perioden stå i fred': 'Download the ZIP and leave the period untouched',
  'Fører du noe i den eksporterte perioden etterpå, stemmer ikke filen lenger med regnskapet. Avslutt perioden først, eksporter etterpå.':
    'If you post anything in the exported period afterwards, the file no longer matches the books. Close the period first, then export.',
  'Last ned bilag og vedlegg': 'Download vouchers and attachments',
  'Bilagene du har lastet opp i Conta må lastes ned separat. Oppbevaringsplikten gjelder dokumentasjonen, ikke bare tallene.':
    'Vouchers you uploaded to Conta must be downloaded separately. The statutory retention obligation covers the underlying documentation, not just the numbers.',
  'Myntos støtter både SAF-T v1.30 og v1.40 (ZIP eller XML).':
    'Myntos supports both SAF-T v1.30 and v1.40 (ZIP or XML).',
  'Bruker du Safari, pakkes ZIP-en ut automatisk ved nedlasting. Skru av «Åpne sikre filer etter nedlasting» under Innstillinger → Generelt, ellers mister du filen slik den ble levert.':
    'If you use Safari, it automatically unpacks ZIP archives on download. Turn off "Open \'safe\' files after downloading" under Settings → General, or you will lose the original archive as delivered.',
  'Har du startet lønnsåret i Conta, fullfør og send a-meldingen derfra før du flytter.':
    'If you have started the payroll year in Conta, finish it and submit the a-melding from there before switching.',
  'SAF-T-eksport (ZIP) per regnskapsår': 'SAF-T export (ZIP) per financial year',
  'Opplastede bilag og vedlegg': 'Uploaded vouchers and attachments',
  'Fakturaer du har sendt fra Conta, som PDF': 'Invoices you sent from Conta, as PDF',
  'Menyveiene over er hentet fra Conta sine egne hjelpesider, kontrollert 13. august 2026. Stemmer ikke veien lenger, er kilden nærmere sannheten enn vi er.':
    'The menu paths above were taken from Conta\'s own help pages, verified on 13 August 2026. If a path has changed, the source is closer to the truth than we are.',
  'Conta: Eksportere data fra regnskapet (SAF-T)': 'Conta: Export accounting data (SAF-T)',
  'Hent regnskapet fra Conta': 'Import your books from Conta',

  // /kom-i-gang/fiken/
  'Flytte fra Fiken til Myntos': 'Switch from Fiken to Myntos',
  'Fiken samler alt på samme side, og gir deg både SAF-T-filen og en komplett kopi av bilagsarkivet. Ta begge deler: SAF-T er tallene, arkivet er dokumentasjonen bak dem.':
    'Fiken puts everything on a single page, giving you both the SAF-T file and a complete copy of the voucher archive. Take both: SAF-T is the numbers, and the archive is the documentation behind them.',
  'Har du SAF-T-filene fra Fiken?': 'Do you have the SAF-T files from Fiken?',
  'Hent dataene ut av Fiken': 'Export your data from Fiken',
  'Åpne eksportsiden': 'Open the export page',
  'Alle eksportene i Fiken ligger samlet under Foretak. Du trenger ikke å avslutte noe for å laste ned, og eksporten kan kjøres så mange ganger du vil.':
    'All exports in Fiken live under Company (Foretak). You do not need to close anything to download, and the export can be run as many times as you like.',
  'Foretak → Eksport av regnskap': 'Company (Foretak) → Export accounting (Eksport av regnskap)',
  'Last ned SAF-T-eksporten': 'Download the SAF-T export',
  'Fiken lager SAF-T per regnskapsår. Last ned filen for hvert år du har ført i Fiken, ikke bare det siste. Det er hele historikken Skatteetaten kan be om, ikke inneværende år.':
    'Fiken generates SAF-T per financial year. Download the file for every year you have kept books in Fiken, not just the latest one. Skatteetaten can request the entire history, not just the current year.',
  'Last ned komplett eksport': 'Download the complete export',
  'Den komplette eksporten er en ZIP med SAF-T-filen og Excel-oversikter for hvert regnskapsår, og alle opplastede dokumenter, fakturaer, ordrer, tilbud og kreditnotaer. Myntos leser den slik den er: last den opp under «Hent regnskapet fra et annet program», så tar Myntos ut SAF-T-filene, og når du fører, tar Myntos vare på dokumentene med mappen de lå i. De legges ikke på hvert sitt bilag, men du finner dem under «Dokumenter fra eksporten» på samme side.':
    'The complete export is a ZIP containing the SAF-T file and Excel summaries for each financial year, plus all uploaded documents, invoices, orders, quotes, and credit notes. Myntos reads it as-is: upload it under "Import your books from another program" and Myntos extracts the SAF-T files; when you post, Myntos preserves the documents with their folder structure. They are not attached to individual vouchers, but you will find them under "Documents from the export" on the same page.',
  'Har du kjørt lønn, ta lønnsslippene også': 'If you ran payroll, export the payslips too',
  'Lønnsslipper eksporteres for seg. De følger ikke med i SAF-T Regnskap, og de er ikke enkle å rekonstruere i etterkant.':
    'Payslips are exported separately. They are not included in SAF-T Financial and are difficult to reconstruct afterwards.',
  'Starter du i et nytt program 1. januar, er det SAF-T-filen til og med 31. desember året før som er inngangen. Fiken stiller samme krav motsatt vei: filen må være datert dagen før oppstart hos dem.':
    'If you start in a new program on 1 January, the SAF-T file through 31 December of the previous year is your opening point. Fiken imposes the same requirement in reverse: the file must be dated the day before starting with them.',
  'Har du kjørt lønn i år, fullfør lønnsåret og send a-meldingene fra Fiken før du flytter. Lønn er det eneste som virkelig er vondt å bytte midt i.':
    'If you have run payroll this year, finish the payroll year and submit the a-melding returns from Fiken before switching. Payroll is the one thing that truly hurts to switch mid-year.',
  'Last ned alt før du sier opp abonnementet. Tilgangen til eksportsiden følger abonnementet, ikke oppbevaringsplikten din.':
    'Download everything before cancelling your subscription. Access to the export page ends with your subscription, not with your statutory retention obligation.',
  'SAF-T-fil for hvert regnskapsår du har ført i Fiken':
    'SAF-T file for every financial year you kept books in Fiken',
  'Komplett eksport (ZIP) med bilag, fakturaer og Excel-oversikter':
    'Complete export (ZIP) with vouchers, invoices, and Excel summaries',
  'Lønnsslipper, hvis du har kjørt lønn': 'Payslips, if you have run payroll',
  'Menyveiene over er hentet fra Fiken sine egne hjelpesider, kontrollert 13. august 2026. Stemmer ikke veien lenger, er kilden nærmere sannheten enn vi er.':
    'The menu paths above were taken from Fiken\'s own help pages, verified on 13 August 2026. If a path has changed, the source is closer to the truth than we are.',
  'Fiken: Eksport av regnskap fra Fiken': 'Fiken: Export accounting data from Fiken',
  'Fiken: Inngående balanse med SAF-T-fil': 'Fiken: Opening balance with a SAF-T file',
  'Usikker på om Myntos passer? Se': 'Unsure if Myntos is right for you? See',
  'Myntos og Fiken sammenlignet': 'Myntos and Fiken compared',
  ', med priser, funksjoner og forskjeller.': ', with pricing, features, and differences.',
  'Hent regnskapet fra Fiken': 'Import your books from Fiken',

  // /kom-i-gang/poweroffice-go/
  'Flytte fra PowerOffice Go til Myntos': 'Switch from PowerOffice Go to Myntos',
  'PowerOffice Go kjører eksporten som en jobb du bestiller og henter når den er ferdig. Til gjengjeld får du velge SAF-T-versjon selv, noe de færreste programmene lar deg gjøre.':
    'PowerOffice Go runs the export as a background job that you request and download once finished. In return, you get to choose the SAF-T version yourself, something very few programs let you do.',
  'Har du SAF-T-filene fra PowerOffice Go?': 'Do you have the SAF-T files from PowerOffice Go?',
  'Hent dataene ut av PowerOffice Go': 'Export your data from PowerOffice Go',
  'Åpne eksportlisten': 'Open the export list',
  'Eksport ligger under kategorien Regnskap i innstillingene.':
    'Export is located under the Accounting (Regnskap) category in settings.',
  'Innstillinger → Regnskap → Eksport':
    'Settings (Innstillinger) → Accounting (Regnskap) → Export (Eksport)',
  'Bestill en ny eksport': 'Request a new export',
  'Velg Ny eksport, sett eksporttype til SAF-T Regnskap, fyll inn beskrivelsen (den er påkrevd) og oppgi perioden. Velg v1.30 for perioder til og med 2026; v1.40 er den som gjelder fra 1. januar 2027.':
    'Select New export (Ny eksport), set export type to SAF-T Financial (SAF-T Regnskap), enter a description (required), and specify the period. Choose v1.30 for periods up to and including 2026; v1.40 applies from 1 January 2027.',
  'Hent filen når jobben er fullført': 'Download the file when the job finishes',
  'Eksporten kjøres i bakgrunnen. Du laster ned ZIP-en fra lenken i meldingsboksen, eller fra statusen Fullført i eksportlisten.':
    'The export runs in the background. Download the ZIP from the link in the notification box, or from the Completed (Fullført) status in the export list.',
  'Eksporter bilags-PDF-ene': 'Export the voucher PDFs',
  'Bilagsdokumentene hentes som egen eksport. Det er dem du trenger ved et bokettersyn. Selve SAF-T-filen er tallene, ikke kvitteringene.':
    'Voucher documents are fetched as a separate export. Those are what you need in a tax audit. The SAF-T file itself contains the figures, not the receipts.',
  'Eksporten krever at det er satt en kontaktperson i firmainnstillingene på klienten. Mangler den, feiler jobben uten at det er åpenbart hvorfor.':
    'The export requires a contact person to be set in the client\'s company settings. If missing, the job fails without an obvious error.',
  'Er du klient hos en regnskapsfører, er det de som har tilgangen til eksporten. Dataene er dine, så be om filene skriftlig, så har du det dokumentert.':
    'If you are a client of an accounting firm, they hold access to the export. The data is yours, so request the files in writing to keep it documented.',
  'SAF-T Regnskap (ZIP) for hver periode du har ført':
    'SAF-T Financial (ZIP) for every period you have recorded',
  'Eksport av bilags-PDF-er': 'Export of voucher PDFs',
  'Lønnsslipper og lønnsrapporter, hvis lønn er kjørt i Go':
    'Payslips and payroll reports, if payroll was run in Go',
  'Menyveiene over er hentet fra PowerOffice Go sine egne hjelpesider, kontrollert 13. august 2026. Stemmer ikke veien lenger, er kilden nærmere sannheten enn vi er.':
    'The menu paths above were taken from PowerOffice Go\'s own help pages, verified on 13 August 2026. If a path has changed, the source is closer to the truth than we are.',
  'PowerOffice: Eksport av regnskap og lønn i PowerOffice Go':
    'PowerOffice: Export of accounting and payroll in PowerOffice Go',
  'PowerOffice: Eksport av SAF-T Regnskap (utvidet informasjon)':
    'PowerOffice: Export of SAF-T Financial (extended information)',
  'Hent regnskapet fra PowerOffice Go': 'Import your books from PowerOffice Go',

  // /kom-i-gang/tripletex/
  'Flytte fra Tripletex til Myntos': 'Switch from Tripletex to Myntos',
  'Tripletex legger SAF-T-eksporten under kontoplanen framfor under innstillinger, noe som er lett å lete forbi. Har du i stedet lastet ned årsregnskapsmappen som ZIP med CSV-filer (Kontospesifikasjon, Bilagsoversikt og Saldobalanse), leser Myntos den også automatisk. Kvitteringene og fakturaene bak bilagene skriver Tripletex ut som PDF fra bilagsoversikten, og den utskriften leser Myntos.':
    'Tripletex places the SAF-T export under the chart of accounts rather than settings, making it easy to overlook. If instead you downloaded the annual accounts folder as a ZIP of CSV files (Kontospesifikasjon, Bilagsoversikt, and Saldobalanse), Myntos reads that automatically too. Tripletex prints the receipts and invoices behind vouchers as a PDF from the voucher overview, and Myntos reads that printout as well.',
  'Har du SAF-T-filene fra Tripletex?': 'Do you have the SAF-T files from Tripletex?',
  'Hent dataene ut av Tripletex': 'Export your data from Tripletex',
  'Finn regnskapseksporten': 'Find the accounting export',
  'Eksporten ligger på kontoplanen, ikke i innstillingene. Er du innlogget som regnskapsfører, må du stå i riktig klient først.':
    'The export is on the chart of accounts, not in settings. If you are signed in as an accountant, switch to the right client first.',
  'Regnskap → Kontoplan → Regnskapseksport (SAF-T)':
    'Accounting (Regnskap) → Chart of accounts (Kontoplan) → Accounting export (Regnskapseksport, SAF-T)',
  'Velg periode og last ned': 'Choose period and download',
  'Oppgi fra- og til-dato for perioden du vil ha ut, og velg Last ned regnskap. Uten avkrysning for dokumentmottak havner filen rett i nedlastingsmappen din.':
    'Enter the from and to dates for the period you want, and select Download accounting (Last ned regnskap). Leaving document inbox unchecked sends the file straight to your Downloads folder.',
  'Vent på ZIP-en': 'Wait for the ZIP',
  'Et år med mange bilag tar tid å pakke. Lukker du fanen for tidlig, må du starte eksporten på nytt, for det er ingen kø som fortsetter i bakgrunnen.':
    'A year with many vouchers takes time to package. If you close the tab too early, you have to restart the export, as there is no background queue.',
  'Skriv ut bilagene med vedlegg': 'Print vouchers with attachments',
  'Velg perioden i bilagsoversikten, huk av i kolonnen «Dato» så alle bilagene er valgt, og velg «Skriv ut valgte bilag». Last ned det som vises, som PDF. Hvert bilag kommer med Tripletex-siden først og vedleggene etter. Er det mye, ta en måned om gangen, som Tripletex selv anbefaler.':
    'Select the period in the voucher overview, tick the "Date" column header so all vouchers are selected, and choose "Print selected vouchers" (Skriv ut valgte bilag). Download the result as PDF. Each voucher includes the Tripletex cover page first followed by its attachments. If there is a large volume, do one month at a time as Tripletex recommends.',
  'Bilag → Bilagsoversikt → Skriv ut valgte bilag':
    'Vouchers (Bilag) → Voucher overview (Bilagsoversikt) → Print selected vouchers (Skriv ut valgte bilag)',
  'Ta med listene': 'Bring your lists',
  'Kunde-, leverandør- og produktlistene eksporteres for seg som CSV eller Excel, og kan slippes rett inn under «Hent regnskapet fra et annet program».':
    'Customer, supplier, and product lists are exported separately as CSV or Excel and can be dropped straight into "Import your books from another program".',
  'Eksporten speiler regnskapet i det øyeblikket du kjører den. Fører du noe etterpå, stemmer ikke filen lenger, og du må kjøre den på nytt.':
    'The export reflects the books at the exact moment you run it. If you post anything afterwards, the file no longer matches and must be exported again.',
  'Har du timer, prosjekt eller lønn i Tripletex, ligger det utenfor SAF-T Regnskap. Eksporter det du trenger fra de modulene separat.':
    'If you have time tracking, projects, or payroll in Tripletex, those sit outside SAF-T Financial. Export what you need from those modules separately.',
  'Last opp utskriften av bilagene under «Hent regnskapet fra et annet program», med Tripletex valgt som programmet du kommer fra, etter at SAF-T-filene er hentet. Myntos legger hvert bilags sider på bilaget med samme nummer i bilagsarkivet.':
    'Upload the voucher printout under "Import your books from another program", with Tripletex selected as your previous program, after importing the SAF-T files. Myntos attaches each voucher\'s pages to the matching voucher number in the voucher archive.',
  'Tripletex tilbyr lesetilgang i fem år etter at du har sagt opp, hvis du vil ha originalene tilgjengelige der også.':
    'Tripletex offers read-only access for five years after cancellation if you also want the originals available there.',
  'SAF-T-eksport (ZIP) for hvert regnskapsår i Tripletex':
    'SAF-T export (ZIP) for every financial year in Tripletex',
  'Utskriften av bilagene med vedlegg, som PDF, for hvert år':
    'Voucher printout with attachments, as PDF, for each year',
  'Kunde- og leverandørliste som CSV': 'Customer and supplier list as CSV',
  'Egne rapporter du er vant til å se på, som PDF. De finnes ikke i SAF-T':
    'Custom reports you rely on, as PDF. They are not included in SAF-T',
  'Menyveiene over er hentet fra Tripletex sine egne hjelpesider, kontrollert 13. august 2026. Stemmer ikke veien lenger, er kilden nærmere sannheten enn vi er.':
    'The menu paths above were taken from Tripletex\'s own help pages, verified on 13 August 2026. If a path has changed, the source is closer to the truth than we are.',
  'Tripletex: Slik eksporterer du regnskapet ditt i SAF-T-format':
    'Tripletex: How to export your books in SAF-T format',
  'Tripletex: Hvordan laster jeg ned regnskapsdataene mine?':
    'Tripletex: How do I download my accounting data?',
  'Tripletex: Hvordan eksporterer jeg kundelisten?': 'Tripletex: How do I export my customer list?',
  'Myntos og Tripletex sammenlignet': 'Myntos and Tripletex compared',
  'Hent regnskapet fra Tripletex': 'Import your books from Tripletex',

  // ===========================================================================
  // /personvern/: Privacy policy
  // ===========================================================================
  'Personvernerklæring | Myntos': 'Privacy policy | Myntos',
  'Myntos er et regnskapsprogram. Tallene dine er ikke en inntektskilde for oss. Her står nøyaktig hva vi lagrer, hvorfor, hvor lenge og hvem som har tilgang.':
    'Myntos is an accounting program. Your numbers are not a revenue stream for us. Here is exactly what we store, why, for how long, and who has access.',
  Hovedpunkter: 'Highlights',
  'Ingen sporing': 'No tracking',
  'Full eksport': 'Full export',
  'Sist oppdatert 30. november 2026.': 'Last updated 30 November 2026.',
  'Sist oppdatert 2. desember 2026.': 'Last updated 2 December 2026.',
  'Sist oppdatert 6. desember 2026.': 'Last updated 6 December 2026.',
  'Sist oppdatert 21. desember 2026.': 'Last updated 21 December 2026.',
  Innholdsfortegnelse: 'Table of contents',
  '1. Behandlingsansvarlig': '1. Data controller',
  '2. Ingen sporing': '2. No tracking',
  '3. Hva vi lagrer om deg': '3. What we store about you',
  '4. Behandlingsgrunnlag': '4. Legal basis for processing',
  '5. Informasjonskapsler': '5. Cookies',
  '6. Hvem har tilgang': '6. Who has access',
  '7. Hvor dataene lagres': '7. Where data is stored',
  '8. Hvor lenge vi lagrer': '8. How long we retain data',
  '9. Sikkerhet': '9. Security',
  '10. Dine rettigheter': '10. Your rights',
  '11. Barn': '11. Children',
  '12. Endringer': '12. Changes',
  'Kort oppsummert': 'In short',
  'Vi selger, leier ut eller deler aldri dataene dine, heller ikke anonymisert eller aggregert.':
    'We never sell, rent, or share your data, not even in anonymised or aggregated form.',
  'Ingen annonser, ingen sporing og ingen analyseverktøy i Myntos.':
    'No ads, no tracking, and no analytics tools in Myntos.',
  'Regnskapstallene dine trener ingen modeller, verken våre eller andres.':
    'Your accounting figures never train any models, neither ours nor anyone else\'s.',
  'Vi bruker ingenting fra regnskapet til å gjøre Myntos bedre, med mindre selskapet selv velger å dele det. Standard er ingenting.':
    'We use nothing from your books to improve Myntos unless the company explicitly chooses to share it. The default is nothing.',
  'Vi bruker bare en nødvendig informasjonskapsel, som holder deg innlogget.':
    'We use only one essential cookie, which keeps you signed in.',
  'Data lagres i EØS.': 'Data is stored in the EEA.',
  'Gir dere en egen KI-assistent en nøkkel, henter den regnskapet selv, og modellen dere valgte avgjør hvor det havner. Myntos sender det ikke noe sted.':
    'If you give your own AI assistant an API key, it fetches the books itself, and the model you chose determines where that data goes. Myntos does not send it anywhere.',
  'Du kan hente ut alt du har lagt inn, og du kan få kontoen slettet.':
    'You can export everything you have entered, and you can have your account deleted.',
  'Behandlingsansvarlig for personopplysningene som beskrives her, er':
    'The data controller for the personal data described here is',
  ', som driver Myntos på myntos.no. Spørsmål om personvern, innsyn eller sletting sendes til':
    ', which operates Myntos at myntos.no. Questions about privacy, access, or erasure may be sent to',
  'Kjører du Myntos på egen infrastruktur, gjelder ikke denne erklæringen. Da er det du som er behandlingsansvarlig, og vi har ingen tilgang til noe av det du lagrer.':
    'If you run Myntos on your own infrastructure, this policy does not apply. In that case you are the data controller, and we have no access to anything you store.',
  'Verken de offentlige nettsidene på myntos.no, de innloggede regnskapssidene (bilag, faktura, lønn, mva, skattemelding, analyse, KI og innstillinger), portalene for ansatte og timelister eller den anonyme':
    'Neither the public pages on myntos.no, the signed-in accounting pages (vouchers, invoices, payroll, VAT, tax returns, analysis, AI, and settings), the employee and timesheet portals, nor the anonymous',
  tilbakemeldingssiden: 'feedback page',
  'laster analyseverktøy, annonsenettverk, sosiale delingsknapper eller andre sporingsskript. Vi bygger ingen profil av deg fra det du gjør i programmet, og vi bruker aldri data fra Myntos til annonsering eller markedsføring.':
    'load analytics tools, advertising networks, social share buttons, or other tracking scripts. We do not build any profile of you from what you do in the application, and we never use data from Myntos for advertising or marketing.',
  'Vis alle underpunkter': 'Expand all subsections',
  'Fold sammen underpunkter': 'Collapse all subsections',
  'Hvert område under er foldet sammen så det er lett å finne akkurat det du lurer på. Alt innhold er søkbart og åpnes automatisk ved direkte lenke.':
    'Each area below is collapsed so it is easy to find exactly what you are looking for. All content is searchable and expands automatically via direct links.',
  '3a. Kontoopplysninger': '3a. Account details',
  'Navn, e-postadresse og Argon2id-passordhash': 'Name, email address, and Argon2id password hash',
  'Når du oppretter en konto, lagrer vi navnet og e-postadressen du oppgir, tidspunktet kontoen ble opprettet, om e-postadressen er bekreftet, og tidspunktet for siste innlogging. Har du passord, lagrer vi':
    'When you create an account, we store the name and email address you provide, when the account was created, whether the email address is verified, and the time of your last sign-in. If you have a password, we',
  aldri: 'never',
  'passordet, bare en Argon2id-hash av det, som ikke kan regnes tilbake. Vi teller også mislykkede innloggingsforsøk, slik at en konto kan låses midlertidig etter gjentatt gjetting.':
    'store the password itself, only an Argon2id hash of it, which cannot be reversed. We also count failed sign-in attempts so an account can be temporarily locked after repeated guessing.',
  '3b. Innlogging med Google eller Microsoft': '3b. Sign-in with Google or Microsoft',
  'Kun bruker-ID, e-post og navn via OpenID Connect (Google Limited Use)':
    'Only user ID, email, and name via OpenID Connect (Google Limited Use)',
  'Velger du å logge inn med en av disse, gjør vi det gjennom OpenID Connect og mottar bare det som er nødvendig for å vite hvem du er: leverandørens':
    'If you choose to sign in with one of these providers, we authenticate through OpenID Connect and receive only what is needed to identify you: the provider\'s',
  'stabile brukeridentifikator': 'stable user identifier',
  '(«sub»), e-postadressen din, om leverandøren har bekreftet den, og navnet ditt. Det er alt.':
    '("sub"), your email address, whether the provider has verified it, and your name. That is all.',
  'Vi ber': 'We do',
  ikke: 'not',
  'om tilgang til e-posten, kalenderen, kontaktene, filene eller noe annet innhold hos leverandøren, og vi kan ikke lese noe av det.':
    'request access to your email, calendar, contacts, files, or any other content with the provider, and we cannot read any of it.',
  'Opplysningene brukes bare til å identifisere kontoen din i Myntos, aldri til annonser, profilering, videresalg eller modelltrening.':
    'This information is used solely to identify your account in Myntos, never for ads, profiling, resale, or model training.',
  'Vi lagrer ikke leverandørens tilgangstokener etter at innloggingen er ferdig. Selve innloggingsflyten lagrer en kortlevd, engangsbrukt teknisk tilstand (state, nonce, PKCE) som utløper i løpet av minutter.':
    'We do not store the provider\'s access tokens after sign-in completes. The sign-in flow itself stores a short-lived, single-use technical state (state, nonce, PKCE) that expires within minutes.',
  'Du kan fjerne koblingen og fortsette med passord, eller motsatt. Kontoen, medlemskapene og regnskapet er de samme.':
    'You can unlink the provider and continue with a password, or vice versa. Your account, memberships, and books remain the same.',
  'Vi kobler en ny leverandørinnlogging til en konto som finnes fra før, bare når leverandøren bekrefter at e-postadressen er verifisert, eller når du selv kobler den til fra':
    'We link a new provider sign-in to an existing account only when the provider confirms that the email address is verified, or when you explicitly link it yourself from',
  'mens du er logget inn. Ellers ville en uverifisert adresse vært en vei inn i andres konto. En konto som logger inn med BankID, får aldri Google eller Microsoft koblet til seg (se b2).':
    'while signed in. Otherwise, an unverified address could become a way into someone else\'s account. An account that signs in with BankID can never have Google or Microsoft linked to it (see 3b2).',
  'Bruken av opplysninger fra Google følger': 'Use of information received from Google adheres to the',
  ', inkludert kravene om begrenset bruk (Limited Use).':
    ', including the Limited Use requirements.',
  '3b2. Innlogging med BankID (via Idura)': '3b2. Sign-in with BankID (via Idura)',
  'Pseudonym bruker-ID og navn, aldri fødselsnummer':
    'Pseudonymous user ID and name, never national identity number',
  'Du kan også logge inn med': 'You can also sign in with',
  '. Det går gjennom': '. This goes through',
  ', som er en del av Stø, selskapet som driver BankID, og som behandler innloggingen på våre vegne. Dette er ikke ID-porten, og en BankID-innlogging her gir oss ingen rett til å levere noe til Skatteetaten.':
    ', part of Stø, the company that operates BankID, which processes the sign-in on our behalf. This is not ID-porten, and signing in with BankID here gives us no authority to submit anything to Skatteetaten.',
  'Vi får en': 'We receive a',
  'fast brukeridentifikator': 'persistent user identifier',
  'fra Idura, et pseudonym for deg som ikke er fødselsnummeret, og navnet ditt. Identifikatoren er det eneste vi lagrer om innloggingen. Navnet bruker vi bare når du oppretter en konto med BankID: da blir det navnet på kontoen.':
    'from Idura, a pseudonym for you that is not your national identity number, along with your name. The identifier is the only thing we store about the sign-in. We use your name only when you create an account with BankID, where it becomes the name on the account.',
  'om fødselsnummeret ditt. Vi trenger det ikke for å kjenne deg igjen, og et fødselsnummer skal bare behandles når det er saklig behov for det. Skulle det likevel komme med fra Idura, kaster vi det uten å lagre det.':
    'request your national identity number (fødselsnummer). We do not need it to recognise you, and a national identity number may only be processed when there is an objective need for it. If it were ever included by Idura, we discard it without storing it.',
  'BankID gir ingen e-postadresse. Oppretter du en konto med BankID, skriver du inn adressen selv, og vi sender en lenke som bekrefter at den er din.':
    'BankID does not provide an email address. When you create an account with BankID, you enter your address yourself, and we send a link to verify that it belongs to you.',
  'En BankID kobles til en konto du allerede har bare når du selv gjør det fra':
    'A BankID is linked to an existing account only when you do so yourself from',
  'mens du er logget inn, aldri fordi noen har skrevet inn adressen din.':
    'while signed in, never merely because someone entered your email address.',
  'En konto som logger inn med BankID, logger bare inn med BankID. Det krever BankIDs vilkår. Kobler du BankID til en konto du har, sletter vi passordet (hashen av det) og koblingen til Google eller Microsoft. Bytter du senere til e-post og passord, sletter vi BankID-koblingen og identifikatoren fra Idura når du har valgt passord med lenken vi sender deg.':
    'An account that signs in with BankID signs in exclusively with BankID, as required by BankID\'s terms. If you link BankID to an existing account, we delete the password (its hash) and any Google or Microsoft link. If you later switch to email and password, we delete the BankID link and the Idura identifier once you set a password using the link we send you.',
  '3c. Innloggingsøkter og sikkerhet': '3c. Sign-in sessions and security',
  'IP-adresse, nettleserstreng, tidspunkter og hashet øktnøkkel':
    'IP address, user-agent string, timestamps, and hashed session token',
  'Hver innlogging lager en økt i databasen. Vi lagrer':
    'Each sign-in creates a session in the database. We store',
  'IP-adressen': 'the IP address',
  nettleserstrengen: 'the browser user-agent string',
  'økten ble opprettet fra, samt tidspunkt for opprettelse, sist aktivitet, utløp og eventuell utlogging. Formålet er at du skal kunne kjenne igjen dine egne innlogginger, og at vi skal kunne etterforske et innbrudd. Selve øktnøkkelen lagres bare som hash, så en lekket database inneholder ingen brukbare innloggingsbevis.':
    'from which the session was created, together with creation time, last activity, expiry, and any sign-out time. The purpose is so you can recognise your own sign-ins and we can investigate any unauthorised access. The session token itself is stored only as a hash, so a leaked database contains no usable login credentials.',
  '3d. Regnskapsdataene du legger inn': '3d. Accounting data you enter',
  'Du er behandlingsansvarlig; Myntos er databehandler':
    'You are the data controller; Myntos is the data processor',
  'Bilag, PDF-er, føringer og opplysninger om kunder og leverandører, også navn, organisasjonsnummer og kontaktopplysninger til andre personer, er':
    'Vouchers, PDFs, journal entries, and details about customers and suppliers, including names, organisation numbers, and contact details of other individuals, are',
  ditt: 'your',
  'innhold. Her er du behandlingsansvarlig, og vi er':
    'content. For this data, you are the data controller and we are the',
  databehandler: 'data processor',
  ': vi lagrer og behandler dataene på din instruksjon for å levere tjenesten, og vi bruker dem ikke til noe eget formål, med mindre selskapet har valgt å dele dem med oss (':
    ': we store and process the data on your instructions to deliver the service, and we do not use it for any purpose of our own unless the company has chosen to share it with us (',
  'avsnitt 3d3': 'section 3d3',
  '). Ellers leser vi dem ikke, med ett unntak: hvis du ber om hjelp med en konkret sak, eller det er strengt nødvendig for å rette en feil eller stanse misbruk.':
    '). Otherwise we do not read it, with one exception: if you ask for help with a specific issue, or if it is strictly necessary to fix a bug or stop abuse.',
  '3d2. KI-forslag, Analyse og KI-revisor': '3d2. AI suggestions, Analysis, and AI auditor',
  'Løynd i Norge/EU, Vertex AI i EU for «Ultra», egen backend og av-bryter':
    'Løynd in Norway/EU, Vertex AI in the EU for "Ultra", custom backend, and off switch',
  'Det du gjør i en KI-boks, når du laster opp et bilag eller når du starter «Dyp KI-analyse» eller «KI-revisor», sender tekst eller bilder til':
    'Actions you take in an AI input box, when you upload a voucher, or when you start "Deep AI analysis" or "AI auditor", send text or images to',
  'når du ber om det. Når noen i selskapet åpner «Analyse» med KI på, leser Myntos i tillegg bilagene i perioden i bakgrunnen gjennom Løynd (se punktene om «Analyse» under). Ingenting bokføres uten at du bekrefter det.':
    'when you request it. When someone in the company opens "Analysis" with AI enabled, Myntos also reads the vouchers for that period in the background through Løynd (see the items on "Analysis" below). Nothing is posted without your confirmation.',
  'Hvor modellen kjører, avhenger av KI-nivået': 'Where the model runs depends on the AI level',
  'du velger under boksen. «Lite» kjører på Løynds egne servere i Norge. «Medium» og «Smart», som krever en':
    'you choose below the input box. "Lite" runs on Løynd\'s own servers in Norway. "Medium" and "Smart", which require an',
  ', er større modeller som Løynd kjører på egne servere i Norge når de er ledige, og ellers hos OVHcloud (AI Endpoints) i Frankrike, som er Løynds underdatabehandler, uten lagring og uten trening. «Ultra», som kun er tilgjengelig i':
    ', are larger models that Løynd runs on its own servers in Norway when available, and otherwise at OVHcloud (AI Endpoints) in France, Løynd\'s sub-processor, with no storage and no training. "Ultra", which is only available on',
  ', kjører Google Gemini på Google Cloud Vertex AI i EU (multiregion':
    ', runs Google Gemini on Google Cloud Vertex AI in the EU (multi-region',
  '), uten modelltrening, uten nettsøk og med kun kortvarig minnebuffer i RAM (':
    '), without model training, without web search, and with only short-lived in-memory caching in RAM (',
  ', aldri skrevet til disk; automatiske misbruksfiltre hos Google kan i unntakstilfeller lagre en flagget forespørsel i EU i inntil 90 dager). Digitale PDF-er leses lokalt i Myntos uten KI-kall. Bilder (med EXIF-stedsdata fjernet først) og skannede PDF-er leses direkte av KI-nivået du velger. Ingenting forlater EØS.':
    ', never written to disk; automated abuse filters at Google may in exceptional cases retain a flagged request in the EU for up to 90 days). Digital PDFs are read locally in Myntos with zero AI calls. Images (with EXIF location data stripped first) and scanned PDFs are read natively by the AI level you choose. Nothing leaves the EEA.',
  'Egen KI-backend (valgfritt):': 'Custom AI backend (optional):',
  'Tilkoblet selskapse-post for KI (valgfritt):': 'Connected company email for AI (optional):',
  'Tilkoblet selskapse-post for KI (Microsoft 365 / Outlook og IMAP)':
    'Connected company email for AI (Microsoft 365 / Outlook and IMAP)',
  'Kun lesetilgang, direktesøk uten lagring av innboksen i databasen':
    'Read-only live search without syncing your inbox to the database',
  'Valgfritt og styrt av eier eller administrator:':
    'Optional and controlled by owner or administrator:',
  'Kun lesetilgang og ingen synkronisering:': 'Read-only access and zero inbox syncing:',
  'Kortvarig tekstutdrag til valgt KI-modell:': 'Short-lived text excerpts to your chosen AI model:',
  'Krypterte påloggingsdata og rask frakobling:': 'Encrypted credentials and instant disconnect:',
  'En eier eller administrator kan velge å koble selskapet til en egen OpenAI-kompatibel KI-server (eller en egen Løynd-nøkkel) under':
    'An owner or administrator may choose to connect the company to a custom OpenAI-compatible AI server (or their own Løynd key) under',
  '. Da sender Myntos forespørslene (inkludert bilder hvis modellen støtter vision) for de konfigurerte nivåene direkte til adressen selskapet selv har lagt inn, i stedet for Myntos sine KI-planer. Hvis den egne modellen bare støtter tekst, faller bildelesing automatisk tilbake til innebygd Løynd i Norge (med mindre «Lite» også er overstyrt). Nøkler og ekstra headere lagres kryptert hos Myntos, og selskapet er selv behandlingsansvarlig for endepunktet det kobler til (inkludert eventuell behandling utenfor EØS).':
    '. Myntos then sends requests (including images if the model supports vision) for the configured levels directly to the URL entered by the company instead of using Myntos AI plans. If the custom model is text-only, image reading automatically falls back to built-in Løynd in Norway (unless "Lite" is also overridden). Keys and extra headers are stored encrypted at Myntos, and the company itself acts as data controller for the endpoint it connects to (including any processing outside the EEA).',
  'Når du laster opp et bilag:': 'When you upload a voucher:',
  'digitale PDF-er leses lokalt i Myntos først.': 'digital PDFs are read locally in Myntos first.',
  'Bilder (uten EXIF-stedsdata) og skannede PDF-er leses direkte av valgt KI-modell':
    'Images (stripped of EXIF location data) and scanned PDFs are read directly by the chosen AI model',
  'på nivået du har valgt («Lite» i Norge, «Medium»/«Smart» i Norge/EU eller «Ultra» i EU). Ingenting lagres på disk hos KI-leverandørene.':
    'at the level you chose ("Lite" in Norway, "Medium"/"Smart" in Norway/EU, or "Ultra" in the EU). Nothing is written to disk by the AI providers.',
  'Deretter to spørsmål om teksten': 'Then two prompts about the text',
  ', om de første 2000 tegnene av hvert dokument og høyst 28 000 tegn i alt, sammen med filenes navn og titler: hvilken kategori i kontantstrømregisteret passer, og hva står det på bilaget der vår egen lesning kom tom tilbake? Kategorien svarer modellen med ett tall fra en fast liste. Det andre svaret er fem linjer: dato, valuta, selger, en kort setning om hva som ble kjøpt, og eventuelt ett spørsmål tilbake til deg om noe dokumentene ikke svarer på. Datoen og selgernavnet må være avskrevet ordrett fra selve dokumentet, ellers kastes de, og datoen leses uansett av oss. Beløp kommer aldri fra modellen.':
    ', covering the first 2,000 characters of each document and at most 28,000 characters in total, along with file names and titles: which category in the cash-flow register fits, and what appears on the document where our own parser returned empty? For the category, the model responds with a single number from a fixed list. The second reply has five lines: date, currency, seller, a short sentence describing what was purchased, and optionally one follow-up question for you about something the documents do not answer. The date and seller name must be copied verbatim from the document itself or they are discarded, and we parse the date ourselves regardless. Amounts never come from the model.',
  'Med spørsmålene følger noen opplysninger om selskapet:':
    'Included with the prompts is limited company information:',
  'navn og organisasjonsnummer, vedtektsfestet formål og registrert aktivitet slik de står i Enhetsregisteret, næringskoden, og om selskapet er registrert i Merverdiavgiftsregisteret, samt om du har valgt penger inn eller penger ut i skjemaet. Opplysningene om selskapet er offentlige og allerede hentet fra Brønnøysundregistrene. De følger med fordi modellen trenger å skille ditt eget selskap fra motparten, og fordi det samme bilaget hører til ulike kontoer i ulike virksomheter.':
    'name and organisation number, articles-of-association purpose and registered activity as listed in Enhetsregisteret, NACE industry code, whether the company is registered in the VAT Register, and whether you chose money in or money out in the form. This company information is public and already fetched from Brønnøysundregistrene. It is included so the model can tell your company apart from the counterparty, and because the same voucher maps to different accounts in different businesses.',
  'Og beskrivelsen, hvis du skriver eller retter den':
    'And the description, if you write or edit it',
  ', inntil 255 tegn. Modellen foreslår en, og skriver du noe annet, får modellen setningen din, slik at resten av skjemaet kan fylles ut fra det du vet. Merk forskjellen fra alt annet på denne listen: beskrivelsen er teksten på bilaget i hovedboken, så den':
    ', up to 255 characters. The model suggests one, and if you write something else, the model receives your sentence so the rest of the form can be filled in based on what you know. Note the difference from everything else on this list: the description becomes the voucher text in the general ledger, so it is',
  'lagres og bokføres': 'stored and posted',
  '. Den kan likevel ikke fylle ut et felt på egen hånd: navn, datoer og valuta godtar vi bare når de står i selve dokumentet, og det du skriver er ikke dokumentet. Skriv ikke personopplysninger der du ikke trenger det.':
    '. Even so, it cannot fill in a field on its own: we accept names, dates, and currencies only when they appear in the document itself, and what you type is not the document. Do not include personal data where it is not needed.',
  'Og svarene dine': 'And your answers',
  ', når vi spør om noe bilaget ikke svarer på: spørsmålet og svaret, enten du trykket på et svar eller skrev det. Svaret sendes som en oppfølging av de to spørsmålene over, som sendes på nytt ordrett sammen med modellens svar på dem, slik at modellen ser hva den spurte om og bilaget ikke må leses en gang til. Svarene lagres ikke. For at det skal gå, holder Myntos teksten fra bilaget og det modellen ble spurt om i minnet på serveren mens du svarer, i høyst ti minutter etter at du sist svarte, aldri på disk og aldri for andre enn deg.':
    ', when we ask about something the voucher does not answer: the question and your answer, whether you clicked an option or typed it. Your answer is sent as a follow-up to the two prompts above, which are resent verbatim alongside the model\'s replies so the model sees what it asked and the voucher does not have to be read again. Answers are not stored. To make this work, Myntos holds the voucher text and the prompts in server memory while you answer, for at most ten minutes after your last reply, never on disk and never accessible to anyone else.',
  'Når du legger et bilde i en KI-boks': 'When you attach an image in an AI box',
  '(«Legg ved bilde»): digitale PDF-er leses lokalt i Myntos, mens bilder (uten EXIF-stedsdata) og skannede PDF-er leses av valgt KI-nivå, som gir teksten tilbake i boksen. Ingenting av det lagres hos KI-leverandøren eller hos oss, og teksten går ingen andre steder før du selv trykker på knappen i boksen.':
    '("Attach image"): digital PDFs are read locally in Myntos, while EXIF-stripped images and scanned PDFs are read by the chosen AI level, which returns the text to the box. None of it is stored by the AI provider or by us, and the text goes nowhere else until you click the button in the box yourself.',
  'Når du ber om fakturalinjer:': 'When you request invoice lines:',
  'beskrivelsen du selv skrev i boksen, inntil 800 tegn. Modellen stiller den opp som linjer. Verken kjøperens navn, organisasjonsnummer eller adresse følger med, og modellen regner ikke ut noe: summene beregnes hos oss.':
    'the description you typed in the box, up to 800 characters. The model structures it into line items. Neither the buyer\'s name, organisation number, nor address is included, and the model performs no calculations: totals are calculated by us.',
  'Når noen i selskapet åpner «Analyse»:': 'When someone in the company opens "Analysis":',
  'bilagene i perioden (og sammenligningsperioden året før) som ikke er lest fra før, sendes i bakgrunnen for å finne ut hva hver inntekt og kostnad gjaldt. Det som sendes, er dato, beløp, konto, beskrivelse, linjetekst, eventuell tekst fra «Beskriv bilaget», motpartens navn der bilaget har en, og de samme offentlige opplysningene om selskapet fra Enhetsregisteret. Selve PDF-ene og bildene sendes ikke. Motpartsnavn og bilagstekster kan inneholde personopplysninger, for eksempel navnet på en privatperson eller et enkeltpersonforetak. Lesingen kjører alltid på nivået «Lite» på Løynds egne servere i Norge, uten lagring og uten trening hos Løynd. For å slippe å spørre om det samme bilaget på nytt, lagrer Myntos et kort sammendrag og merker per bilag i vår egen database i EØS. Dette brukes bare til selskapets egen analyse, er ikke datadeling, og slettes sammen med selskapet (se avsnitt 8).':
    'vouchers in the period (and the comparison period from the previous year) that have not yet been read are sent in the background to determine what each item of revenue and expense relates to. What is sent is date, amount, account, description, line text, any text from "Describe the voucher", the counterparty\'s name where present, and the same public company information from Enhetsregisteret. The PDFs and images themselves are not sent. Counterparty names and voucher texts may contain personal data, such as the name of a private individual or sole proprietorship. This reading always runs on the "Lite" level on Løynd\'s own servers in Norway, with no storage and no training at Løynd. To avoid querying the same voucher repeatedly, Myntos stores a short summary and tags per voucher in our own database in the EEA. This is used solely for the company\'s own analysis, is not data sharing, and is deleted with the company (see section 8).',
  'Når noen starter «Dyp KI-analyse» på «Analyse»:':
    'When someone starts "Deep AI analysis" on "Analysis":',
  'først leses eventuelle uleste bilag i perioden (og sammenligningsperioden) på «Lite» slik punktet over beskriver. Deretter sendes et sammenstilt sammendrag for perioden: offentlige opplysninger om selskapet fra Enhetsregisteret, nøkkeltall, månedsrekker, fordelinger per kontogruppe og hva bilagene gjelder, de ti største motpartene på hver side, faste kostnader, og sammendrag av de femten største bilagene (aldri selve PDF-ene eller bildene). Motpartsnavn og bilagssammendrag kan inneholde personopplysninger. Selve analysen kjører på KI-nivået som er valgt («Lite» i Norge, «Medium» eller «Smart» via Løynd og eventuelt OVHcloud i Frankrike, eller «Ultra» via Google Cloud Vertex AI i EU på KI Pro / KI Ekspert), uten modelltrening. Den ferdige rapporten lagres i vår egen database i EØS så samme uendrede periode og nivå ikke må spørres på nytt. Rapporten brukes bare i selskapet, er ikke datadeling, og slettes sammen med selskapet (se avsnitt 8).':
    'first, any unread vouchers in the period (and comparison period) are read on "Lite" as described above. Then an aggregated summary for the period is sent: public company information from Enhetsregisteret, key figures, monthly series, breakdowns by account group and voucher topic, the ten largest counterparties on each side, recurring expenses, and summaries of the fifteen largest vouchers (never the PDFs or images themselves). Counterparty names and voucher summaries may contain personal data. The analysis itself runs on the selected AI level ("Lite" in Norway, "Medium" or "Smart" via Løynd and optionally OVHcloud in France, or "Ultra" via Google Cloud Vertex AI in the EU on AI Pro / AI Expert), without model training. The finished report is stored in our own database in the EEA so the same unchanged period and level do not need to be re-run. The report is used solely within the company, is not data sharing, and is deleted with the company (see section 8).',
  'Når noen starter «KI-revisor» på «Analyse»:': 'When someone starts "AI auditor" on "Analysis":',
  'eventuelle uleste bilag i perioden leses først på «Lite» slik punktet over beskriver. Deretter kjører Myntos faste regnskapskontroller og sender det sammenstilte sammendraget for perioden sammen med kontrollfunnene (aldri PDF-ene eller bildene) på valgt KI-nivå, uten modelltrening. Funn som noen i selskapet markerer som «Dette er riktig» (med eventuell valgfri merknad), lagres i vår egen database i EØS så de holdes utenfor senere kjøringer. Rapporten og avvisningene brukes bare i selskapet, er ikke datadeling, og slettes sammen med selskapet (se avsnitt 8).':
    'any unread vouchers in the period are first read on "Lite" as described above. Myntos then runs deterministic accounting checks and sends the aggregated period summary along with the check findings (never the PDFs or images) at the selected AI level, without model training. Findings marked by someone in the company as "This is correct" (with an optional note) are stored in our own database in the EEA so they are excluded from future runs. The report and dismissals are used solely within the company, are not data sharing, and are deleted with the company (see section 8).',
  'Felles begrensninger og kontroll:': 'Common safeguards and controls:',
  'Ingen andre data følger med: ikke resten av hovedboken, ikke hele partsregisteret, ikke kontoen din.':
    'No other data is included: not the rest of the general ledger, not the full counterparty register, not your user account.',
  'Løynd lagrer ikke det som sendes inn; på «Ultra» brukes kun kortvarig minnebuffer i RAM (EPHEMERAL, aldri lagret på disk) hos Google Cloud Vertex AI i EU. Bilagene dine trener ingen modell, og ingenting av det blir til et søk på nettet.':
    'Løynd does not store anything submitted; on "Ultra", only short-lived in-memory caching in RAM (EPHEMERAL, never written to disk) is used at Google Cloud Vertex AI in the EU. Your vouchers never train any model, and none of it turns into a web search.',
  'Laster du opp et bilde eller en skannet PDF, er det valgt KI-modell som leser den. Det er en modellavlesning og ikke en fast tekstfil: modellen kan lese feil, og derfor står tallene i skjemaet til kontroll hos deg som alle andre forslag. Får vi ikke lest et vedlegg, sier vi hvilken fil det gjaldt og skjemaet fylles ut for hånd.':
    'When you upload an image or a scanned PDF, the chosen AI model reads it. It is a model reading rather than a fixed text file: the model can misread, which is why the values appear in the form for your review just like any other suggestion. If we cannot read an attachment, we tell you which file it was and you fill in the form manually.',
  'Er bilaget i utenlandsk valuta, slår vi opp dagskursen hos Norges Bank for å foreslå beløpet i kroner. Det eneste som sendes dit, er valutakoden og datoen: ingenting om deg, selskapet eller bilaget.':
    'If the voucher is in a foreign currency, we look up the daily exchange rate from Norges Bank to suggest the amount in NOK. The only data sent there is the currency code and the date: nothing about you, the company, or the voucher.',
  'Du kan slå det helt av.': 'You can turn it off completely.',
  'Bryteren står per selskap under': 'The toggle is per company under',
  '. Er den av, forlater ingen dokumenter eller bilagsopplysninger programmet, heller ikke til KI-chat, tekstuthenting, «Analyse», «KI-revisor» eller setningen du skrev. Lesing av bilag, «Dyp KI-analyse» og «KI-revisor» stopper, «Dyp KI-analyse», «KI-revisor» og KI-chat kan ikke brukes, og det som eventuelt ble lest tidligere brukes ikke så lenge KI er av. Skjemaene fylles da ut av vår egen lesing av PDF-en, og bilder kan ikke leses. De lagres som bilag som før.':
    '. When switched off, no documents or voucher data leave the application, not for AI chat, text extraction, "Analysis", "AI auditor", or any description you typed. Voucher reading, "Deep AI analysis", and "AI auditor" stop, "Deep AI analysis", "AI auditor", and AI chat cannot be used, and anything read previously is not used while AI is off. Forms are then prefilled using our own local PDF parser, and images cannot be read (they are still saved as voucher attachments as before).',
  'Kjører du Myntos selv uten API-nøkkel, skjer dette ikke i det hele tatt. Hele funksjonen er beskrevet på':
    'If you self-host Myntos without an API key, none of this happens at all. The full feature is described on',
  'siden om KI': 'the AI overview page',
  '3d3. Deling for å gjøre Myntos bedre': '3d3. Sharing to improve Myntos',
  'Valgfritt per selskap (standard er ingenting); se /datadeling/':
    'Optional per company (default is nothing); see /datadeling/',
  'Under Innstillinger kan en eier eller administrator i selskapet velge å dele data med oss, så vi kan gjøre Myntos bedre. Standard er':
    'Under Settings, a company owner or administrator can choose to share data with us to help improve Myntos. The default is',
  ', og så lenge valget står der, gjelder avsnitt 3d fullt ut. Hva hvert nivå deler, står på':
    ', and as long as it stays there, section 3d applies in full. What each level shares is explained on',
  'siden om datadeling': 'the data sharing page',
  '. Myntos samler ikke inn noe av dette ennå.': '. Myntos does not collect any of this yet.',
  '«Bruksstatistikk» og «Anonymiserte rettelser» lagres uten noe som peker tilbake til deg eller selskapet: ingen konto, ikke selskapet og ikke organisasjonsnummeret. Derfor kan det heller ikke slettes for selskapet i ettertid. Feil på serveren er ikke en del av dette: de lagres for alle, uansett valg, og uten noe fra regnskapet (avsnitt 8).':
    '"Usage statistics" and "Anonymised corrections" are stored with nothing pointing back to you or your company: no user account, no company, and no organisation number. For that reason, they cannot be deleted for a specific company afterwards. Server errors are not part of this: they are logged for everyone regardless of setting, and without any accounting data (section 8).',
  '«Bruksstatistikk» og «Anonymiserte rettelser» lagres uten noe som peker tilbake til deg eller selskapet: ingen konto, ikke selskapet og ikke organisasjonsnummeret. Derfor kan det heller ikke slettes for selskapet i ettertid. Tekniske feil på serveren og i nettleseren er ikke en del av dette: de lagres for alle, uansett valg, og uten noe fra regnskapet (avsnitt 8).':
    '"Usage statistics" and "Anonymised corrections" are stored with nothing pointing back to you or your company: no user account, no company, and no organisation number. For that reason, they cannot be deleted for a specific company afterwards. Technical errors on the server and in the browser are not part of this: they are logged for everyone regardless of setting, and without any accounting data (section 8).',
  '«Bruksstatistikk» og «Anonymiserte rettelser» lagres uten noe som peker tilbake til deg eller selskapet: ingen konto, ikke selskapet og ikke organisasjonsnummeret. Derfor kan det heller ikke slettes for selskapet i ettertid. Tekniske feil på serveren og i nettleseren, samt anonyme og maskerte KI-spørsmål (uten kobling til selskap eller bruker, lagret i 30 dager), er ikke en del av dette: de lagres uansett valg, og uten regnskapstall eller identifiserende opplysninger (avsnitt 3d4 og 8).':
    '"Usage statistics" and "Anonymised corrections" are stored with nothing pointing back to you or your company: no user account, no company, and no organisation number. For that reason, they cannot be deleted for a specific company afterwards. Technical errors on the server and in the browser, as well as anonymous redacted AI questions (with no link to any company or user, retained for 30 days), are not part of this: they are logged regardless of setting, without accounting figures or identifying details (sections 3d4 and 8).',
  '«Alt, også bilag» er ikke anonymisert.': '"Everything, including vouchers" is not anonymised.',
  'Da bruker vi bilagene, teksten vi leste av dem og føringen slik den ble gjort, også navn og andre opplysninger om kunder, leverandører og ansatte, til å teste at Myntos leser bilag riktig. For den bruken er vi behandlingsansvarlige. Det leses bare av dem som lager Myntos, lagres i EØS, brukes ikke til å trene noen modell og deles ikke med noen. Det gjelder fra den dagen valget lagres, og det slettes når selskapet velger et lavere nivå eller slettes fra Myntos. Vi lagrer hvem som gjorde valget, og når.':
    'At that level we use the vouchers, the text extracted from them, and the resulting entries, including names and other details about customers, suppliers, and employees, to test that Myntos parses vouchers accurately. For that use, we are the data controller. It is read only by the people building Myntos, stored in the EEA, never used to train any model, and never shared with anyone else. It applies from the date the setting is saved, and is deleted when the company chooses a lower level or is deleted from Myntos. We record who made the choice and when.',
  '3d4. KI-chat, KI-planer og fakturering': '3d4. AI chat, AI plans, and billing',
  'Lagrede samtaler per selskap, månedlig EHF/PDF-faktura og kvote':
    'Saved conversations per company, monthly EHF/PDF invoicing, and quota',
  'Når du bruker KI-chat på': 'When you use AI chat on',
  ', sender Myntos et sammendrag av selskapets tall (resultatregnskap, balanse, utestående fakturaer, frister og relevante bokførte bilag for spørsmålet) til valgt KI-nivå i Norge/EU (Løynd for «Lite», «Medium» og «Smart»; Google Cloud Vertex AI i EU for «Ultra» på KI Pro og KI Ekspert), uten modelltrening og uten lagring på disk. Samtaletrådene lagres per selskap i databasen vår i EØS slik at du kan lese dem igjen senere, og slettes når du sletter samtalen eller når selskapet slettes.':
    ', Myntos sends a summary of the company\'s figures (income statement, balance sheet, unpaid invoices, deadlines, and relevant posted vouchers for the question) to the selected AI level in Norway/EU (Løynd for "Lite", "Medium", and "Smart"; Google Cloud Vertex AI in the EU for "Ultra" on AI Pro and AI Expert), without model training and without disk storage. Conversation threads are stored per company in our database in the EEA so you can read them again later, and are deleted when you delete the conversation or when the company is deleted.',
  'For å forstå hva brukere faktisk lurer på og gjøre KI-en og funksjonene i Myntos bedre, lagrer vi spørsmål som stilles i KI-flatene (forsiden, KI-chat, hjelpevinduet, faktura, bilag, timelister og ansattportalen) i en egen, anonym logg. Før et spørsmål lagres, maskerer vi automatisk selskapsnavn, brukernavn, motpartsnavn, e-postadresser, organisasjonsnumre, fødselsnumre, kontonumre/IBAN, telefonnumre, eksterne nettadresser og pengebeløp. Tabellen har ingen kolonne for selskap, bruker, IP-adresse eller tråd-ID, leses kun av den som drifter Myntos, trener ingen modeller og slettes automatisk etter 30 dager.':
    'To understand what users actually ask and improve Myntos\'s AI and features, we store questions typed into our AI surfaces (the front page, AI chat, the help drawer, invoicing, vouchers, timesheets, and the employee portal) in a separate, anonymous log. Before a question is stored, we automatically redact company names, user names, counterparty names, email addresses, organisation numbers, national identity numbers, bank account numbers/IBANs, phone numbers, external URLs, and monetary amounts. The table has no column for company, user, IP address, or thread ID, is read only by the Myntos operator, never trains any model, and is deleted automatically after 30 days.',
  'Velger en eier en KI-plan på': 'When an owner selects an AI plan on',
  ', aktiveres et månedlig abonnement som faktureres fra Lindeman Technologies AS. Fakturaen utstedes etter bokføringsforskriften § 5-1 og sendes som EHF over Peppol (via Ademico) når selskapet kan motta EHF, samt som PDF til den oppgitte faktura-e-postadressen (og kan lastes ned i Myntos). Dette er Lindeman Technologies AS sin egen salgsfaktura, ikke regnskapsdata fra selskapets bøker. Dersom en installasjon tilbyr engangskjøp med kort via Mollie, får Mollie bare beløpet, planens navn og en tilfeldig referanse, og kortopplysningene behandles direkte av Mollie som egen behandlingsansvarlig.':
    ', a monthly subscription is activated and invoiced by Lindeman Technologies AS. The invoice is issued in accordance with the Norwegian Bookkeeping Regulation (bokføringsforskriften) § 5-1 and sent as EHF over Peppol (via Ademico) when the company can receive EHF, as well as by PDF to the billing email address provided (and available for download in Myntos). This is Lindeman Technologies AS\'s own sales invoice, not accounting data from the company\'s books. If an installation offers one-off card purchases via Mollie, Mollie receives only the amount, plan name, and a random reference, and card details are processed directly by Mollie as an independent data controller.',
  'Hos oss lagres hvilket selskap og hvilken plan abonnementet gjelder, prisen, start- og sluttdato for perioden, hvem som aktiverte eller sa opp, fakturahistorikk og samlet ukentlig forbruk på betalte nivåer.':
    'We store which company and plan the subscription applies to, the price, start and end dates for the period, who activated or cancelled it, invoice history, and aggregate weekly usage on paid levels.',
  '3e. Invitasjoner og e-postlenker': '3e. Invitations and email links',
  'Hashede engangslenker for invitasjon, bekreftelse og nytt passord':
    'Hashed one-time links for invitations, email verification, and password resets',
  'Inviterer du en kollega, lagrer vi e-postadressen invitasjonen er sendt til, rollen den gir, hvem som sendte den og når den ble tatt i bruk. Invitasjonslenken lagres bare som hash og utløper etter sju dager.':
    'When you invite a colleague, we store the email address the invitation was sent to, the role it grants, who sent it, and when it was accepted. The invitation link is stored only as a hash and expires after seven days.',
  'Vi sender selve invitasjonen som e-post til adressen du oppgir. Meldingen inneholder navnet ditt, navnet på selskapet, rollen og lenken. Har du bekreftet e-postadressen din, er svaradressen din, slik at den som lurer på om invitasjonen er ekte kan svare deg. E-posten går gjennom e-posttjeneren denne installasjonen er satt opp med; kjører du Myntos selv uten en slik tjener, sendes ingenting, og du får lenken til å sende selv.':
    'We send the invitation itself by email to the address you enter. The message contains your name, the company name, the role, and the link. If you have verified your email address, your address is set as the reply-to address so anyone unsure whether the invitation is genuine can reply to you. Emails go through the mail server configured for this installation; if you self-host Myntos without one, nothing is sent and you receive the link to share yourself.',
  'Når du oppretter en konto med passord, sender vi en lenke som bekrefter at e-postadressen er din, og ber du om nytt passord, sender vi en lenke som setter det. Begge lenkene lagres bare som hash, virker bare en gang, og går ut av seg selv: bekreftelsen etter to døgn, passordlenken etter en halvtime. Logger kontoen inn med BankID, får du i stedet en e-post om det, uten lenke, og ber du om å bytte fra BankID til e-post, sender vi en lenke som setter passordet. Den lagres og går ut som passordlenken. E-postene har ingen sporingspiksler og ingen lenker som går via oss eller andre.':
    'When you create an account with a password, we send a link to confirm that the email address is yours, and when you request a password reset, we send a link to set a new password. Both links are stored only as hashes, work only once, and expire automatically: confirmation after 48 hours, password reset after 30 minutes. If the account signs in with BankID, you instead receive an informational email without a link, and if you request to switch from BankID to email, we send a link to set your password (stored and expiring like a password reset link). Our emails contain no tracking pixels and no click-tracking redirects.',
  '3e2. Nøkler for KI-agenter og API': '3e2. Keys for AI agents and API',
  'Din egen assistent henter data selv; nøkler lagres kun som hash':
    'Your own assistant fetches data itself; keys are stored only as hashes',
  'Et selskap kan slå på nøkler under Innstillinger for selskapet → Tilgang. Da kan hver person med tilgang til regnskapet lage en nøkkel som lar en KI-assistent, for eksempel ChatGPT, Claude eller en modell dere kjører selv, eller et program dere har laget, lese og føre i regnskapet med den personens tilgang. Det er av til en eier eller administrator har slått det på.':
    'A company can enable keys under Company settings → Access. Once enabled, anyone with access to the books can create a key that lets an AI assistant, such as ChatGPT, Claude, or a model you host yourself, or software you built read and post entries using that person\'s permissions. This is off until an owner or administrator turns it on.',
  'Her er det': 'Here it is',
  'dere som henter, ikke vi som sender': 'you fetching the data, not us sending it',
  '. Myntos sender ingenting til leverandøren av modellen; assistenten henter det den ber om, og modellen dere har valgt avgjør hvor opplysningene havner. En modell dere kjører selv holder dem hos dere. Bruker dere en leverandør som OpenAI eller Anthropic, kan opplysningene havne utenfor EØS. Regnskapet kan inneholde personopplysninger om kunder, leverandører og ansatte, og for det assistenten henter, er selskapet behandlingsansvarlig på samme måte som når dere eksporterer regnskapet selv. Myntos sjekker ikke hvilken modell som brukes. Dette er ikke en del av KI-forslagene i avsnitt 3d2, som bare går til Løynd.':
    '. Myntos sends nothing to the model provider; your assistant fetches what it asks for, and the model you chose determines where the information goes. A self-hosted model keeps it with you. If you use a provider such as OpenAI or Anthropic, the data may leave the EEA. The books may contain personal data about customers, suppliers, and employees, and for anything your assistant retrieves, the company is the data controller in the same way as when you export the books yourself. Myntos does not inspect which model is used. This is separate from the AI suggestions in section 3d2, which only go to Løynd.',
  'Om hver nøkkel lagrer vi navnet den fikk, hvem som laget den, hva den kan, når den ble laget, tatt i bruk, sist brukt og stoppet, og navnet på programmet som brukte den, slik det oppgir seg selv. Selve nøklene lagres bare som hash. Bilag ført med en nøkkel får nøkkelens navn ved siden av navnet ditt, fordi det er en del av regnskapets opplysning om hvem som registrerte føringen. Du får en e-post når du lager en nøkkel, når en agent tar den i bruk, og hvis vi stopper den fordi den ser ut til å være misbrukt.':
    'For each key we store the name it was given, who created it, its permissions, when it was created, activated, last used, and revoked, and the self-reported name of the client application that used it. The keys themselves are stored only as hashes. Vouchers posted via a key record the key\'s name alongside your name, as part of the audit trail of who recorded each entry. You receive an email when you create a key, when an agent first uses it, and if we revoke it because it appears compromised.',
  '3e3. Tilbakemeldinger': '3e3. Feedback',
  'Anonyme som standard; ingen konto, IP eller nettleser lagres':
    'Anonymous by default; no account, IP, or browser stored',
  'Alle kan sende oss en feil, en forbedring eller et ønske fra tilbakemeldingsknappen på nettstedet og portalene, på':
    'Anyone can report a bug, suggest an improvement, or submit a request via the feedback button on the site and portals, on',
  ', eller med en KI-agent gjennom API-et. Vi lagrer teksten, typen du valgte, siden du skrev inn, tidspunktet, om avsenderen sa at den var en person eller en KI-agent, og eventuelt e-postadresse og ett frivillig skjermbilde bare hvis du selv legger det ved. Vi lagrer':
    ', or with an AI agent via the API. We store the text, the category you selected, the page you entered, the timestamp, whether the sender indicated they were a person or an AI agent, and optionally an email address and one voluntary screenshot only if you choose to include them. We do',
  'ikke automatisk hvem som sendte den': 'not automatically store who sent it',
  ': ikke kontoen, selv om du er logget inn, ikke selskapet, ikke IP-adressen og ikke nettleseren. Forespørselen skrives heller ikke i serverens logg.':
    ': not your account even if you are signed in, not the company, not your IP address, and not your browser. The request is not written to the server\'s access log either.',
  'Skjermbilder rekomprimeres slik at EXIF- og GPS-metadata fjernes, lagres kryptert i EØS og sendes aldri videre på e-post. Uten e-postadresse kan vi ikke finne en tilbakemelding igjen for deg. Lenken du får har en referanse (lagret bare som hash) som lar deg se svaret vårt og trekke tilbakemeldingen tilbake, som sletter den sammen med eventuell e-postadresse og skjermbilde. Bare den som drifter Myntos leser innholdet, e-postadressen sendes ikke i varsler, og tilbakemeldinger vises aldri offentlig.':
    'Screenshots are re-encoded so EXIF and GPS metadata are stripped, stored encrypted in the EEA, and never forwarded by email. Without an email address, we cannot look up a feedback submission for you. The link you receive contains a reference (stored only as a hash) that lets you view our reply and withdraw the feedback, deleting it along with any email address and screenshot. Only the operator of Myntos reads the contents, the email address is never sent in notifications, and feedback is never displayed publicly.',
  'Skriver du andre personopplysninger i teksten, eller tar med regnskapsdata i et skjermbilde uten å sladde, lagres det som en del av tilbakemeldingen. Derfor ber skjemaet deg la være og lar deg sladde rett i bildet før du sender.':
    'If you include other personal data in the text, or include accounting data in a screenshot without redacting it, it will be stored as part of the feedback. That is why the form asks you not to and lets you redact directly on the image before sending.',
  '3f. Innlevering til Skatteetaten (ID-porten & Altinn)':
    '3f. Filing to Skatteetaten (ID-porten & Altinn)',
  'Innsending på din egen ID-porten; sendt melding og svar arkiveres':
    'Submitted with your own ID-porten login; sent filing and response are archived',
  'Innlevering skjer med din egen pålogging via': 'Filing takes place using your own login via',
  ', og innholdet i meldingen går til Skatteetaten og Altinn, som selv er behandlingsansvarlige for det de mottar. Vi ber aldri om, og lagrer aldri, passordet ditt til ID-porten eller BankID.':
    ', and the contents of the filing go to Skatteetaten and Altinn, which are independent data controllers for what they receive. We never ask for, and never store, your ID-porten or BankID password.',
  'Med selskapets regnskap lagrer vi det som ble kontrollert og sendt (mva-meldingen eller skattemeldingen med næringsspesifikasjonen), Skatteetatens svar, og hvem som sendte, med navnet ID-porten oppga. Fødselsnummeret ditt lagrer vi ikke med innsendingen; Skatteetatens kvittering navngir deg uansett. Dette er selskapets dokumentasjon av at innleveringen skjedde, og blir stående med regnskapet også om kontoen din slettes. Hva som kan sendes herfra i dag, står på':
    'Alongside the company\'s books we store what was validated and submitted (the VAT return or tax return with business specification), Skatteetaten\'s response, and who submitted it using the name reported by ID-porten. We do not store your national identity number with the submission; Skatteetaten\'s receipt names you anyway. This serves as the company\'s proof of filing and stays with the books even if your user account is deleted. What can be submitted today is listed on',
  funksjonssiden: 'the features page',
  '3f2. E-faktura over Peppol (via Ademico)': '3f2. E-invoicing over Peppol (via Ademico)',
  'Sending og valgfritt mottak av EHF i EØS': 'Sending and optional receiving of EHF in the EEA',
  'Når et selskap registreres for e-faktura, sender vi selskapets navn, organisasjonsnummer og forretningsadresse til tilgangspunktet':
    'When a company registers for e-invoicing, we send the company\'s name, organisation number, and business address to the access point',
  ', som frakter fakturaene over Peppol-nettverket. Vi sender ingen e-postadresse eller telefonnummer. Ved oppsett av nytt selskap og aktivering av e-faktura er både sending og mottak av leverandørfakturaer valgt som standard (dersom organisasjonsnummeret ikke allerede mottar e-faktura i et annet regnskapsprogram), og da publiseres selskapets organisasjonsnummer i Peppol-nettverket (ELMA/SMP). En administrator kan velge bort mottak ved oppsett eller slå det av og på når som helst under':
    ', which transports invoices over the Peppol network. We send no email address or phone number. When setting up a new company and activating e-invoicing, both sending and receiving supplier invoices are enabled by default (provided the organisation number does not already receive e-invoices in another accounting program), at which point the company\'s organisation number is published in the Peppol network (ELMA/SMP). An administrator can opt out of receiving during setup or toggle it on and off at any time under',
  'Innstillinger for selskapet → E-faktura': 'Company settings → E-invoicing',
  'Før en faktura til en kunde med organisasjonsnummer utstedes, gjør Myntos et offentlig oppslag i Peppol-nettverket (SML/SMP) med bare kundens organisasjonsnummer for å se om kunden kan ta imot EHF. Når en faktura sendes, går EHF-filen til Ademico og derfra til tilgangspunktet kunden har valgt. Den inneholder det fakturaen inneholder: kundens navn, organisasjonsnummer og adresse, linjene og beløpene, og en referanse hvis du har skrevet inn en. Når mottak er slått på, henter Myntos innkommende leverandørfakturaer fra Ademico og lagrer den opprinnelige EHF-filen sammen med regnskapet i henhold til bokføringsloven § 13. Dersom et selskap selv velger å sende fakturaer, faste fakturaer, tilbud, purringer eller kreditnotaer på e-post til kunden, sendes e-posten med vedlagt PDF via vår EØS-postleverandør':
    'Before issuing an invoice to a customer with an organisation number, Myntos performs a public lookup in the Peppol network (SML/SMP) using only the customer\'s organisation number to check whether they can receive EHF. When an invoice is sent, the EHF file goes to Ademico and onward to the access point chosen by the customer. It contains the contents of the invoice: the customer\'s name, organisation number and address, line items and amounts, and any reference you entered. When receiving is enabled, Myntos fetches incoming supplier invoices from Ademico and stores the original EHF file alongside the books in accordance with the Norwegian Bookkeeping Act (bokføringsloven) § 13. If a company chooses to email invoices, recurring invoices, quotes, payment reminders, or credit notes to the customer, the email and attached PDF are delivered through our EEA email provider',
  'Scaleway SAS': 'Scaleway SAS',
  '(Paris, Frankrike) med selskapets egen e-postadresse som svaradresse.':
    '(Paris, France) with the company\'s own email address as Reply-To.',
  '3f3. Mottak av fakturaer og bilag på e-post (@myntos.no)':
    '3f3. Receiving invoices and vouchers by email (@myntos.no)',
  'Valgfri e-postinnboks lagret i EØS; kan slås av per selskap':
    'Optional email inbox stored in the EEA; can be turned off per company',
  'Hvert selskap får sin egen adresse på': 'Each company gets its own address at',
  '(for eksempel': '(for example',
  ') som kan brukes til å sende PDF-fakturaer og kvitteringsbilder rett inn under':
    ') which can be used to forward PDF invoices and receipt photos directly into',
  '. Vi lagrer avsenderadresse (From, teknisk SMTP-avsender og eventuell Reply-To), emnefelt, et utdrag av ren tekst (aldri HTML), resultatet av SPF-/DKIM-/DMARC-kontroll og selve vedleggene i EØS-lageret vårt (R2 med jurisdiksjon «eu» og PostgreSQL i EØS).':
    '. We store the sender address (From, technical SMTP envelope sender, and any Reply-To), subject line, a plain-text excerpt (never HTML), SPF/DKIM/DMARC verification results, and the attachments themselves in our EEA storage (R2 with "eu" jurisdiction and PostgreSQL in the EEA).',
  'Vanlig e-post over internett (SMTP) og Cloudflare Email Routing gir ikke garanti for at selve e-posttransporten skjer utelukkende i EØS. Hvis selskapet krever ren EØS-transport hele veien for leverandørfakturaer, bør du bruke':
    'Standard internet email (SMTP) and Cloudflare Email Routing do not guarantee that email transit itself occurs exclusively within the EEA. If your company requires strictly EEA-only transit end to end for supplier invoices, you should use',
  'e-faktura (EHF over Peppol)': 'e-invoicing (EHF over Peppol)',
  'eller laste opp bilag direkte i Myntos. En administrator kan når som helst slå av e-postmottak eller begrense innboksen til kun godkjente avsendere under':
    'or upload vouchers directly in Myntos. An administrator can disable email intake or restrict the inbox to approved senders at any time under',
  Opplysninger: 'Data',
  'Opprette og drive kontoen din, og gi deg tilgang til regnskapet':
    'Create and operate your account, and give you access to the books',
  'Navn, e-postadresse, passordhash, medlemskap i organisasjon':
    'Name, email address, password hash, organisation membership',
  'Avtale, GDPR art. 6(1)(b)': 'Contract, GDPR Art. 6(1)(b)',
  'Innlogging med Google eller Microsoft, når du velger det':
    'Sign-in with Google or Microsoft, when you choose it',
  'Brukeridentifikator hos leverandøren, e-postadresse, navn':
    'Provider user identifier, email address, name',
  'Innlogging med BankID, når du velger det': 'Sign-in with BankID, when you choose it',
  'Brukeridentifikator hos Idura (et pseudonym), og navnet ditt når kontoen opprettes med BankID. Ikke fødselsnummer':
    'User identifier at Idura (a pseudonym), and your name when creating an account with BankID. Never national identity number',
  'Holde tjenesten sikker: gjenkjenne dine egne økter, stoppe passordgjetting, etterforske misbruk':
    'Keep the service secure: recognise your own sessions, stop password guessing, investigate abuse',
  'IP-adresse, nettleserstreng, tidspunkt for innlogging og utlogging':
    'IP address, browser user-agent string, sign-in and sign-out timestamps',
  'Berettiget interesse, GDPR art. 6(1)(f)': 'Legitimate interest, GDPR Art. 6(1)(f)',
  'Sende deg nødvendige meldinger om kontoen (invitasjon, verifisering, varsel om sikkerhetshendelse)':
    'Send you essential account messages (invitation, verification, security alerts)',
  'Nøkler for KI-agenter og API, når selskapet har slått dem på':
    'Keys for AI agents and API, when enabled by the company',
  'Nøkkelens navn, hvem som laget den, når og med hvilket program den sist ble brukt':
    'Key name, who created it, when and with which client application it was last used',
  'Lese tilbakemeldinger om feil, forbedringer og ønsker, og svare på dem':
    'Read feedback on bugs, improvements, and feature requests, and reply to them',
  'Teksten, typen, siden, om den kom fra en person eller en KI-agent, og eventuell e-postadresse bare hvis du selv velger å oppgi den for svar. Ellers ikke hvem som sendte den':
    'The message, category, page, whether it came from a person or an AI agent, and an email address only if you choose to provide one for a reply. Otherwise nothing identifying who sent it',
  'Berettiget interesse i å rette feil og gjøre programmet bedre, GDPR art. 6(1)(f)':
    'Legitimate interest in fixing bugs and improving the software, GDPR Art. 6(1)(f)',
  'Forstå hva brukere spør KI-en om, så vi kan forbedre svar og funksjoner':
    'Understand what users ask the AI so we can improve answers and features',
  'Spørsmålet du skrev i en KI-boks etter automatisk maskering av navn (selskap, bruker, kunder/leverandører), e-post, orgnr, fødselsnummer, kontonummer, telefonnummer, eksterne lenker og beløp, samt hvilken KI-flate og hvilket utfall som ble brukt. Ingen kobling til bruker, selskap eller IP-adresse':
    'The question you typed into an AI box after automatic redaction of names (company, user, customers/suppliers), emails, organisation numbers, national ID numbers, bank account numbers, phone numbers, external URLs, and amounts, together with the AI surface and outcome. No link to any user, company, or IP address',
  'Berettiget interesse i å forbedre tjenesten og KI-funksjonene, GDPR art. 6(1)(f). Slettes automatisk etter 30 dager (se avsnitt 3d4 og 8)':
    'Legitimate interest in improving the service and AI features, GDPR Art. 6(1)(f). Deleted automatically after 30 days (see sections 3d4 and 8)',
  'Gjøre Myntos bedre med det selskapet har valgt å dele':
    'Improve Myntos using what the company has chosen to share',
  'På det øverste nivået bilag og føringer, også opplysninger om andre personer, og hvem som valgte nivået. De andre nivåene er anonyme':
    'At the highest level, vouchers and entries, including data about other individuals, and who selected the level. The other levels are anonymous',
  'Berettiget interesse i et program som leser bilag riktig, på selskapets eget valg, GDPR art. 6(1)(f). Se avsnitt 3d3':
    'Legitimate interest in software that parses vouchers accurately, based on the company\'s own opt-in, GDPR Art. 6(1)(f). See section 3d3',
  'Selge og levere en KI-plan': 'Sell and deliver an AI plan',
  'Hvilket selskap og hvilken plan, prisen, abonnementets start- og sluttdato, faktura-e-post og fakturahistorikk, eventuell Mollie-referanse ved engangskjøp, ukentlig forbruk på betalte nivåer, og hvem som aktiverte eller sa opp':
    'Which company and plan, price, subscription start and end dates, billing email and invoice history, any Mollie reference for one-off purchases, weekly usage on paid levels, and who activated or cancelled it',
  'Avtalen om KI-planen, GDPR art. 6(1)(b). Se avsnitt 3d4':
    'AI plan agreement, GDPR Art. 6(1)(b). See section 3d4',
  'Behandle regnskapsdataene du legger inn': 'Process the accounting data you enter',
  'Bilag, føringer, kunder og leverandører': 'Vouchers, entries, customers, and suppliers',
  'Vi er databehandler her, se avsnitt 3d': 'We act as data processor here; see section 3d',
  'Myntos bruker': 'Myntos uses',
  'bare en': 'only one',
  'nødvendig informasjonskapsel:': 'essential cookie:',
  ', som holder deg innlogget. Den er nødvendig for at tjenesten skal virke, settes bare når du logger inn, og er teknisk sikret (HttpOnly, Secure, SameSite). Den inneholder en tilfeldig verdi uten opplysninger om deg. Ingen informasjonskapsler brukes til markedsføring, annonsering eller måling. Derfor er det heller ingen samtykkebanner å klikke bort her.':
    ', which keeps you signed in. It is strictly necessary for the service to function, is set only when you sign in, and is technically secured (HttpOnly, Secure, SameSite). It contains a random value with no personal information about you. No cookies are used for marketing, advertising, or measurement, so there is no cookie consent banner to dismiss here.',
  'I tillegg lagrer nettleseren din noen små verdier lokalt (':
    'In addition, your browser stores a few small values locally (',
  '): valgt lys/mørk visning, et hint om at du er innlogget, navnet ditt og antall selskaper på kontoen, hvilket selskap du sist jobbet i, valgt KI-nivå (':
    '): your chosen light/dark theme, a hint that you are signed in, your name and number of companies on the account, which company you last worked in, your selected AI level (',
  '), og valgt periode og sammenligningsvalg på «Analyse» per selskap (':
    '), and your selected period and comparison choice on "Analysis" per company (',
  '). Hintet, navnet og selskapsvalget er kopier av det som allerede sto på skjermen, og finnes bare for at riktig meny og riktig selskapsnavn skal vises før siden er ferdig lastet; de øvrige husker bare valgene dine i denne nettleseren. Verdiene i':
    '). The hint, name, and company selection are copies of what was already on screen and exist solely so the right menu and company name display before the page finishes loading; the remaining values simply remember your preferences in this browser. Values in',
  'sendes aldri til oss, og du kan tømme dem ved å slette nettleserdata.':
    'are never sent to us, and you can clear them by clearing your browser data.',
  Vi: 'We',
  'selger ikke': 'do not sell',
  'personopplysninger, og vi deler dem ikke med andre for deres formål. De eneste som behandler data på våre vegne, er leverandørene vi trenger for å drive tjenesten. De har databehandleravtale med oss og ingen rett til å bruke dataene til noe eget.':
    'personal data, and we do not share it with others for their own purposes. The only parties processing data on our behalf are the suppliers required to run the service. They are bound by data processing agreements with us and have no right to use the data for any purpose of their own.',
  'Levering av nettstedet myntos.no, og dokumentlageret (R2) der bilagene ligger':
    'Delivery of the myntos.no website and the document store (R2) holding voucher attachments',
  'Dokumentlageret i EØS, i en R2-bøtte opprettet med jurisdiksjon «eu». Nettstedet leveres fra Cloudflares globale nett':
    'Document storage in the EEA, in an R2 bucket created with "eu" jurisdiction. The website is served from Cloudflare\'s global network',
  'Cloudflare Email Sending og Email Routing': 'Cloudflare Email Sending and Email Routing',
  'Utgående e-post (invitasjoner, verifisering, passordlenker; aldri regnskapsdata) og innkommende e-post til selskapets egen @myntos.no-adresse for bilagsmottak (videresendes direkte til Myntos i Norge og lagres i EØS)':
    'Outgoing email (invitations, verification, password reset links; never accounting data) and incoming email to each company\'s @myntos.no voucher intake address (forwarded directly to Myntos in Norway and stored in the EEA)',
  'Cloudflares globale nett i transit; ikke bundet til EØS. Lagrede vedlegg og metadata ligger utelukkende i EØS (Norge/EU)':
    'Cloudflare\'s global network in transit; not restricted to the EEA. Stored attachments and metadata reside exclusively in the EEA (Norway/EU)',
  'KI-forslag, «Analyse», «KI-revisor» og KI-chat på nivåene «Lite», «Medium» og «Smart»: bilag du laster opp (digitale PDF-er leses lokalt hos Myntos, mens bilder uten EXIF-stedsdata og skannede PDF-er leses direkte av valgt modell), offentlige opplysninger om selskapet fra Enhetsregisteret, en frivillig setning du selv skriver om bilaget, salgsbeskrivelsen du skriver i fakturaskjemaet, bilder du legger i en KI-boks eller KI-chat, bilagsopplysninger fra perioden når noen åpner «Analyse» (dato, beløp, konto, beskrivelse, linjetekst og motpartsnavn, ikke selve bilagsfilene), et sammenstilt sammendrag av periodens tall, fordelinger, største motparter, faste kostnader og sammendrag av de største bilagene når noen starter «Dyp KI-analyse» eller «KI-revisor» (for «KI-revisor» også funn fra våre faste regnskapskontroller), og et sammendrag av regnskapet samt relevante bokførte bilag når noen stiller spørsmål i KI-chat. Kan slås helt av per selskap under Innstillinger. Se avsnitt 3d2, 3d4 og /ki/about/':
    'AI suggestions, "Analysis", "AI auditor", and AI chat on "Lite", "Medium", and "Smart": uploaded vouchers (digital PDFs are extracted locally in Myntos, while EXIF-stripped images and scanned PDFs are read directly by the chosen model), public company information from Enhetsregisteret, an optional sentence you write about the voucher, the sales description you write in the invoice form, images you attach in an AI box or AI chat, voucher details for the period when someone opens "Analysis" (date, amount, account, description, line text, and counterparty name, not the files themselves), an aggregated summary of the period\'s figures, breakdowns, top counterparties, recurring expenses, and summaries of the largest vouchers when someone runs "Deep AI analysis" or "AI auditor" (plus deterministic check findings for "AI auditor"), and an accounting summary with relevant posted vouchers when asking questions in AI chat. Can be turned off completely per company under Settings. See sections 3d2, 3d4, and /ki/about/',
  'EØS, uten lagring. Nivået «Lite» og bakgrunnslesing av bilag for «Analyse» kjører på Løynds egne servere i Norge; «Medium» og «Smart» (inkludert bilder og skannede PDF-er når disse nivåene velges) kjører der når de er ledige, og ellers hos OVHcloud (AI Endpoints) i Frankrike, som er Løynds underdatabehandler':
    'EEA, with no storage. The "Lite" level and background voucher reading for "Analysis" run on Løynd\'s own servers in Norway; "Medium" and "Smart" (including images and scanned PDFs when those levels are chosen) run there when available and otherwise at OVHcloud (AI Endpoints) in France, Løynd\'s sub-processor',
  'Kun når en bruker i et selskap med «KI Pro» eller «KI Ekspert» aktivt velger nivået «Ultra» i KI-chat, bilagsforslag, fakturaforslag, «Dyp KI-analyse» eller «KI-revisor». Mottar tekst, bilder (uten EXIF-stedsdata) og skannede PDF-er ved aktivt «Ultra»-valg (digitale PDF-er leses lokalt hos Myntos), og ingen data for «Lite», «Medium», «Smart» eller bakgrunnslesing på «Analyse»':
    'Only when a user in a company on "AI Pro" or "AI Expert" actively selects the "Ultra" level in AI chat, voucher suggestions, invoice suggestions, "Deep AI analysis", or "AI auditor". Receives text, EXIF-stripped images, and scanned PDFs when "Ultra" is chosen (digital PDFs are extracted locally in Myntos), and receives no data for "Lite", "Medium", "Smart", or background reading on "Analysis"',
  'EU (Vertex AI EU-multiregion `eu`), uten modelltrening og med kun kortvarig minnebuffer i RAM (`EPHEMERAL`, aldri lagret på disk). Google lagrer ikke forespørslene dine til vanlig, men automatiske sikkerhetsfiltre kan i unntakstilfeller lagre en flagget forespørsel i EU i inntil 90 dager for misbrukskontroll':
    'EU (Vertex AI EU multi-region `eu`), without model training and with only short-lived in-memory caching in RAM (`EPHEMERAL`, never stored on disk). Google does not ordinarily retain your requests, though automated safety filters may in exceptional cases retain a flagged request in the EU for up to 90 days for abuse review',
  'Tar imot betalingen for en KI-plan, bare når en eier kjøper en. Får beløpet, planens navn og en tilfeldig referanse fra oss, ikke selskapets navn eller noe fra regnskapet. Kort- eller kontoopplysningene gir du til Mollie selv, og for dem er Mollie selv behandlingsansvarlig':
    'Processes payment for an AI plan, only when an owner purchases one. Receives the amount, plan name, and a random reference from us, never the company name or anything from the books. You provide card or bank details directly to Mollie, for which Mollie is an independent data controller',
  'EØS. Selskapet er i Nederland': 'EEA. The company is based in the Netherlands',
  'Databaseleverandør i EØS': 'Database provider in the EEA',
  'PostgreSQL-databasen med konto- og regnskapsdata':
    'PostgreSQL database holding account and accounting data',
  'EØS-region': 'EEA region',
  'Kun hvis du velger å logge inn med dem': 'Only if you choose to sign in with them',
  'Se leverandørens egen personvernerklæring': 'See the provider\'s own privacy policy',
  'Idura (Idura ApS, del av Stø AS, som driver BankID)':
    'Idura (Idura ApS, part of Stø AS, which operates BankID)',
  'Innlogging med BankID, kun hvis du velger det. Ser at du logger inn hos Myntos med BankID, og gir oss en fast brukeridentifikator og navnet ditt. Vi ber ikke om fødselsnummeret ditt':
    'Sign-in with BankID, only if you choose it. Sees that you sign in to Myntos with BankID, and provides us with a persistent user identifier and your name. We do not request your national identity number',
  'EU. Selskapet er i Danmark, og lover i sin databehandleravtale å ikke overføre personopplysninger ut av EU':
    'EU. The company is based in Denmark and commits in its data processing agreement not to transfer personal data outside the EU',
  'Tilgangspunkt for e-faktura over Peppol, bare for selskaper som registrerer seg for det. Får selskapets navn, organisasjonsnummer og forretningsadresse, hver faktura som sendes, og leverandørfakturaer som sendes til selskapet dersom mottak er slått på':
    'Access point for e-invoicing over Peppol, only for companies that register for it. Receives the company\'s name, organisation number, and business address, each invoice sent, and supplier invoices addressed to the company if receiving is enabled',
  'EØS. Selskapet er i Belgia og driver tilgangspunktet i EØS':
    'EEA. The company is based in Belgium and operates the access point in the EEA',
  'Skatteetaten, Altinn, Digitaliseringsdirektoratet':
    'Skatteetaten, Altinn, Norwegian Digitalisation Agency (Digdir)',
  'Mottakere av innleveringer du selv sender inn': 'Recipients of filings you submit yourself',
  'Norge, og de er selvstendig behandlingsansvarlige for det du sender':
    'Norway, and they are independent data controllers for what you submit',
  'Utover dette utleverer vi opplysninger bare når vi er rettslig forpliktet til det, for eksempel ved pålegg fra domstol eller politi.':
    'Beyond this, we disclose information only when legally required to do so, such as under a court order or police demand.',
  'Databasen ligger i en EØS-region, og bilagsarkivet ligger i en R2-bøtte opprettet med jurisdiksjon «eu», som teknisk holder objektene innenfor EØS. API-et, programmet som tar imot og behandler det du gjør i Myntos, kjører på vår egen server i Norge. Dette er valgt fordi norske bokføringsregler stiller krav til hvor regnskapsmateriale kan oppbevares, ikke som en preferanse. Regnskaps- og kontodata overføres ikke ut av EØS for egne formål.':
    'The database is hosted in an EEA region, and the voucher archive lives in an R2 bucket created with "eu" jurisdiction, technically confining objects to the EEA. The API, the program that receives and processes what you do in Myntos, runs on our own server in Norway. This is chosen because Norwegian bookkeeping rules restrict where accounting material may be stored, not merely as a preference. Accounting and account data are never transferred outside the EEA for our own purposes.',
  'En faktura du sender som EHF, går gjennom tilgangspunktet vårt i EØS til kundens tilgangspunkt. Det har kunden valgt selv, slik kunden også velger hvor e-posten sin ligger.':
    'An invoice you send as EHF passes through our EEA access point to your customer\'s access point. Your customer chose that access point themselves, just as they choose where their email is hosted.',
  'Kontoopplysninger:': 'Account details:',
  'så lenge du har en konto. Du kan slette den selv under':
    'for as long as you have an account. You can delete it yourself under',
  '. Da fjernes e-postadressen, passordet, innlogging med Google, Microsoft og BankID, koblingen til ID-porten med fødselsnummeret, alle økter og all tilgang. Har du ført noe i et regnskap, blir navnet ditt stående på det du førte, og ingenting annet om deg: regnskapet er selskapets, og bokføringsloven krever at det går an å se hvem som registrerte hver føring så lenge regnskapet oppbevares. Er du eneste eier av et regnskap som andre bruker eller som har innhold, må du gi det videre til en ny eier, eller slette selskapet, først.':
    '. Doing so removes your email address, password, Google, Microsoft, and BankID sign-in links, your ID-porten link and national identity number, all sessions, and all access. If you have posted entries in a set of books, your name remains attached to what you posted, and nothing else about you: the books belong to the company, and the Norwegian Bookkeeping Act requires that it remain possible to see who recorded each entry for as long as the books are retained. If you are the sole owner of a company used by others or containing entries, you must transfer ownership to a new owner, or delete the company, first.',
  'API-nøkler:': 'API keys:',
  'slutter å virke når de stoppes, etter et år, eller etter 30 dager uten bruk. Sletter du kontoen, stoppes nøklene dine og programnavnet fjernes. Har nøkkelen ført noe, blir navnet den fikk stående på det den førte, som navnet ditt.':
    'stop working when revoked, after one year, or after 30 days of inactivity. If you delete your account, your keys are revoked and the client application name is removed. If a key has posted entries, the name given to the key remains on those entries, just like your name.',
  'Tilbakemeldinger:': 'Feedback:',
  'til du trekker dem tilbake, eller til ett år etter at vi har markert dem som ferdige eller som noe vi ikke gjør. Det vi fortsatt arbeider med, beholdes til vi er ferdige. Spam slettes når vi ser den.':
    'until you withdraw them, or until one year after we mark them as completed or declined. Items we are still working on are kept until finished. Spam is deleted when seen.',
  'Feil på serveren:': 'Server errors:',
  'når noe går galt hos oss, lagrer vi hva i koden som feilet, hvor ofte og når. Ikke hvem det gjaldt, selskapet, IP-adressen eller hva som sto i forespørselen. Slettes 90 dager etter at feilen sist skjedde.':
    'when something goes wrong on our end, we record which part of the code failed, how often, and when, never who it affected, the company, the IP address, or the request payload. Deleted 90 days after the error last occurred.',
  'Tekniske feil (server og nettleser):': 'Technical errors (server and browser):',
  'når noe går galt i koden vår på serveren eller i nettleseren, lagrer vi hva i koden som feilet, hvilken rute eller side det skjedde på (uten id-er eller parametere), hvor ofte og når. Nettleserfeil sendes uten informasjonskapsler og uten å skrives til tilgangsloggen. Vi lagrer aldri hvem det gjaldt, selskapet, IP-adressen, feilmeldingstekst eller hva som sto i forespørselen. Slettes 90 dager etter at feilen sist skjedde.':
    'when something goes wrong in our code on the server or in the browser, we record which part of the code failed, which route or page it occurred on (without IDs or query parameters), how often, and when. Browser errors are sent without cookies and are excluded from the access log. We never store who was affected, the company, the IP address, error message text, or request content. Deleted 90 days after the error last occurred.',
  'Anonyme KI-spørsmål:': 'Anonymous AI questions:',
  'spørsmål stilt i Myntos sine KI-bokser lagres kun i maskert og anonym form (uten bruker, selskap, IP-adresse, navn, kontaktopplysninger eller beløp) for å forbedre tjenesten, og slettes automatisk etter 30 dager.':
    'questions asked in Myntos\'s AI boxes are stored only in redacted, anonymous form (without user, company, IP address, names, contact details, or amounts) to improve the service, and are deleted automatically after 30 days.',
  'Øktopplysninger (IP og nettleser):': 'Session details (IP and browser):',
  'beholdes en periode etter utlogging fordi «når og hvorfra ble jeg logget ut» er et spørsmål som stilles etter en hendelse. De slettes med kontoen.':
    'retained for a period after sign-out because "when and from where was I signed out" is a question asked after an incident. They are deleted with your account.',
  'Regnskapsdata:': 'Accounting data:',
  'så lenge selskapet bruker Myntos. Når en eier sletter selskapet, slettes regnskapet med en gang hvis ingenting er ført i det. Er noe ført, låses det i stedet: ingen kan arbeide i det, og det oppbevares til 31. desember fem år etter det siste regnskapsåret med føringer, fordi bokføringsloven § 13 krever at selskapet har regnskapet så lenge. Dagen etter slettes det for godt, bilagene også. Til da kan en eier åpne det igjen. Last ned SAF-T-filene før du sletter selskapet; de er selskapets egen kopi.':
    'for as long as the company uses Myntos. When an owner deletes a company, the books are deleted immediately if nothing has been posted. If anything has been posted, the books are locked instead: nobody can work in them, and they are retained until 31 December five years after the last financial year with entries, because the Norwegian Bookkeeping Act (bokføringsloven) § 13 requires the company to retain its books that long. The next day everything is permanently deleted, including vouchers. Until then, an owner can reopen it. Download your SAF-T files before deleting the company; they are the company\'s own copy.',
  'så lenge selskapet finnes i Myntos, og de slettes med det. Sletter du kontoen, står kjøpet igjen på selskapet. Hvem som kjøpte det, blir stående bare hvis navnet ditt uansett blir stående på noe du har ført.':
    'for as long as the company exists in Myntos, and deleted along with it. If you delete your account, the purchase record remains on the company; who made the purchase remains attached only if your name is already retained on entries you posted.',
  'KI-analysene (sammendrag og merker per bilag, rapporter fra «Dyp KI-analyse» og «KI-revisor», og avviste funn):':
    'AI analyses (per-voucher summaries and tags, "Deep AI analysis" and "AI auditor" reports, and dismissed findings):',
  'lagres i databasen vår i EØS så lenge selskapet finnes i Myntos, og slettes sammen med selskapet og bilagene når selskapet slettes for godt. Når KI er slått av for selskapet, leses ingen nye bilag, «Dyp KI-analyse» og «KI-revisor» kan ikke startes, og ingenting av det som er lagret brukes på «Analyse».':
    'stored in our database in the EEA for as long as the company exists in Myntos, and deleted together with the company and vouchers when the company is permanently deleted. When AI is turned off for the company, no new vouchers are read, "Deep AI analysis" and "AI auditor" cannot be started, and nothing stored is used on "Analysis".',
  'Tekniske innloggingsforsøk og utløpte invitasjoner:':
    'Technical sign-in attempts and expired invitations:',
  'kortlevde, og ryddes bort som vedlikehold.': 'short-lived, and cleaned up as routine maintenance.',
  'Passord lagres som Argon2id-hash, aldri i lesbar form.':
    'Passwords are stored as Argon2id hashes, never in plaintext.',
  'Økt-, invitasjons- og API-nøkler lagres bare som SHA-256-hash.':
    'Session, invitation, and API tokens are stored only as SHA-256 hashes.',
  'En API-nøkkel virker bare en gang før den byttes til kortlivede nøkler som fornyes, og en gammel nøkkel som dukker opp igjen stopper hele nøkkelen. Alt en nøkkel vil sende ut av Myntos, som en melding til Skatteetaten, venter på at personen godkjenner det, hver gang. Ingen nøkkel kan flytte penger, endre kontonummer eller endre hvem som har tilgang.':
    'An API key works only once before being exchanged for short-lived rotating tokens, and reuse of an old token revokes the entire key. Anything a key attempts to send outside Myntos, such as a filing to Skatteetaten, waits for the user\'s explicit approval every time. No key can move money, change a bank account number, or modify access permissions.',
  'All trafikk går over HTTPS, og øktkapselen sendes bare over HTTPS.':
    'All traffic runs over HTTPS, and the session cookie is transmitted exclusively over HTTPS.',
  'En økt kan trekkes tilbake umiddelbart. Både «logg meg ut overalt» og stenging av en kompromittert konto virker med en gang, fordi databasen er den som avgjør om en økt er gyldig.':
    'Any session can be revoked immediately. Both "sign out everywhere" and locking a compromised account take effect right away, because the database is authoritative for whether a session is valid.',
  'En økt utløper etter 7 dager, og etter 24 timer uten aktivitet.':
    'A session expires after 7 days, and after 24 hours of inactivity.',
  'Tilgang til produksjonsdata er begrenset til det som er nødvendig for drift.':
    'Access to production data is restricted to what is strictly necessary for operations.',
  'Blir personopplysninger utsatt for et brudd som medfører risiko for deg, varsler vi Datatilsynet innen 72 timer og deg direkte der loven krever det.':
    'If personal data suffers a breach posing a risk to you, we notify the Norwegian Data Protection Authority (Datatilsynet) within 72 hours and notify you directly where required by law.',
  'Etter personvernforordningen har du rett til å:': 'Under the GDPR, you have the right to:',
  få: 'request',
  innsyn: 'access',
  'i hvilke opplysninger vi har om deg,': 'to the personal data we hold about you,',
  rettet: 'rectification',
  'opplysninger som er feil,': 'of inaccurate personal data,',
  'få opplysninger': 'have personal data',
  slettet: 'erased',
  'få opplysningene': 'have your data',
  utlevert: 'provided',
  'i et maskinlesbart format. Regnskapsdata kan du dessuten eksportere selv, når du vil,':
    'in a machine-readable format (data portability). You can also export accounting data yourself whenever you wish,',
  'kreve at behandlingen': 'request that processing be',
  begrenses: 'restricted',
  ', og': ', and',
  protestere: 'object',
  'mot behandling vi bygger på berettiget interesse.':
    'to processing we base on legitimate interest.',
  'Send forespørselen til': 'Send your request to',
  '. Vi svarer innen 30 dager. Er du uenig i hvordan vi håndterer det, kan du klage til':
    '. We respond within 30 days. If you disagree with how we handle it, you can lodge a complaint with',
  Datatilsynet: 'the Norwegian Data Protection Authority (Datatilsynet)',
  'Myntos er et verktøy for næringsvirksomhet og er ikke rettet mot barn. Vi samler ikke bevisst inn opplysninger om personer under 16 år.':
    'Myntos is a business tool and is not directed at children. We do not knowingly collect personal data about anyone under 16 years of age.',
  'Endrer vi denne erklæringen, oppdaterer vi datoen øverst. Ved endringer av betydning varsler vi registrerte brukere på e-post før de trer i kraft. Tidligere versjoner kan spores i':
    'If we update this policy, we update the date at the top. For material changes, we notify registered users by email before they take effect. Earlier versions can be tracked in',
  kildekoden: 'the source code',
  ', som er offentlig, også for denne siden.': ', which is publicly available, including for this page.',
  'Se også': 'See also',
  ansvarsfraskrivelsen: 'the disclaimer',
  '. Programmet leveres uten garanti.': '. The software is provided without warranty.',

  // ===========================================================================
  // /sammenlign/, /sammenlign/fiken/, /sammenlign/tripletex/: Comparisons
  // ===========================================================================
  Sammenlign: 'Compare',
  'Myntos eller Fiken?': 'Myntos or Fiken?',
  'Regnskapet er gratis for alltid, også lønn med a-melding, timer, prosjekter, reiseregning, skattemelding (AS og ENK), aksjonærregisteroppgave, årsregnskap og alt som kommer senere':
    'The accounting program is free forever, including payroll with a-melding, time tracking, projects, expense claims, tax returns (AS and ENK), Shareholder Register Return, annual accounts, and everything added later',
  'Offentlig kildekode: du kan lese hvordan tallene blir til, og drifte Myntos selv':
    'Public source code: you can read how every number is calculated, and self-host Myntos',
  'KI-en som leser bilagene, er med uten tillegg, kjører i EØS, lagrer ingenting og kan slås av for hele selskapet':
    'The AI that reads your vouchers is included at no extra cost, runs in the EEA, stores nothing, and can be switched off for the entire company',
  'Hele API-et uten tillegg i prisen, også for ChatGPT, Claude eller en modell du kjører selv':
    'The full API at no extra cost, including for ChatGPT, Claude, or a model you self-host',
  'Direkte nettbutikk-, betalings- og kassasystemkoblinger (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og signert webhook) er inkludert til 0 kr':
    'Live webshop, payment, and POS connectors (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, and signed webhook) are included at NOK 0',
  'Myntos eller Tripletex?': 'Myntos or Tripletex?',
  'Sammenlign Myntos med Fiken og Tripletex | Myntos':
    'Compare Myntos with Fiken and Tripletex | Myntos',
  'Myntos ved siden av de andre': 'Myntos side by side with the rest',
  'Ett abonnement til 219 kr i måneden, med tillegg for bank, lønn og årsoppgjør.':
    'One subscription at NOK 219 per month, with add-ons for bank sync, payroll, and year-end closing.',
  'Pakker fra 199 til 649 kr i måneden, 500 bilag i året, og pris per transaksjon.':
    'Tiers from NOK 199 to 649 per month, 500 vouchers per year, plus per-transaction fees.',
  'Det som er likt i alle sammenligningene': 'What stays the same across every comparison',
  'Full oversikt over hva Myntos dekker i dag, står på':
    'A full overview of what Myntos covers today is on',
  '. Prisene er kontrollert 22. oktober 2026.': '. Prices were verified on 22 October 2026.',
  'Ta med deg regnskapet': 'Bring your books with you',
  'Alle norske regnskapsprogrammer gir deg regnskapet som SAF-T. Guidene viser hvor knappen er i hvert av dem.':
    'Every Norwegian accounting program lets you export your books as SAF-T. Our guides show where the button is in each one.',

  // /sammenlign/fiken/
  'Myntos eller Fiken? Pris og funksjoner sammenlignet | Myntos':
    'Myntos or Fiken? Pricing and features compared | Myntos',
  'Fiken og Myntos er laget for de samme selskapene: små bedrifter som fører regnskapet selv. Her er forskjellene, med prisene fra Fikens egen prisside og en åpen oversikt over begrensninger, så du kan velge med åpne øyne.':
    "Fiken and Myntos are built for the same companies: small businesses that keep their own books. Here are the differences, with prices from Fiken's own pricing page and an open overview of limitations, so you can choose with open eyes.",
  'Hva det koster': 'What it costs',
  'Priser i Myntos og Fiken': 'Pricing in Myntos and Fiken',
  'Fiken, eks. mva': 'Fiken, excl. VAT',
  Abonnement: 'Subscription',
  '0 kr, for alltid': 'NOK 0, forever',
  '219 kr/mnd, ingen bindingstid': 'NOK 219/mo, no lock-in',
  Prøveperiode: 'Trial period',
  'Trengs ikke': 'Not needed',
  '30 dager gratis': '30 days free',
  Brukere: 'Users',
  'Så mange du vil, 0 kr': 'Unlimited, NOK 0',
  'Skattemelding og årsoppgjør for aksjeselskap': 'Tax return and year-end for limited companies (AS)',
  '0 kr, med årsregnskap og aksjonærregisteroppgave':
    'NOK 0, including annual accounts and Shareholder Register Return',
  '1 590 kr/år, med årsregnskap og aksjonærregisteroppgave':
    'NOK 1,590/yr, including annual accounts and Shareholder Register Return',
  'Skattemelding for enkeltpersonforetak': 'Tax return for sole proprietorships (ENK)',
  '1 290 kr/år': 'NOK 1,290/yr',
  'camt.053/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd':
    'camt.053/pain.001 (NOK 0) or live PSD2 from NOK 49/mo',
  'camt.053/OCR/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd (utgående betaling 2,50 kr, lønn 5,00 kr, utland 0 kr)':
    'camt.053/OCR/pain.001 (NOK 0) or live PSD2 from NOK 49/mo (outgoing payment NOK 2.50, payroll NOK 5.00, international NOK 0)',
  'Bankkobling, 69 kr/mnd': 'Bank connection, NOK 69/mo',
  'KID på fakturaen': 'KID on invoices',
  '69 kr/mnd': 'NOK 69/mo',
  'EHF (sende og motta)': 'EHF (send and receive)',
  'Inkludert, 0 kr': 'Included, NOK 0',
  Inkludert: 'Included',
  'Inkludert, 0 kr (uansett antall ansatte)': 'Included, NOK 0 (any number of employees)',
  '69 kr per bruker/mnd': 'NOK 69 per user/mo',
  'API og egne integrasjoner': 'API and custom integrations',
  '0 kr: REST-API, KI-assistenter og nettbutikk-/kassekoblinger (Shopify, WooCommerce, Stripe, Vipps, Klarna, Zettle, SumUp)':
    'NOK 0: REST API, AI assistants, and webshop/POS connectors (Shopify, WooCommerce, Stripe, Vipps, Klarna, Zettle, SumUp)',
  '99 kr/mnd': 'NOK 99/mo',
  'Et aksjeselskap uten ansatte som leverer skattemeldingen fra Fiken, betaler 4 218 kr i året (219 kr × 12 + 1 590 kr), og 5 046 kr med bankkobling. Med en ansatt på lønn kommer 828 kr i året i tillegg. Alle Fikens priser er uten mva.':
    'A limited company (AS) with no employees filing its tax return from Fiken pays NOK 4,218 per year (NOK 219 × 12 + NOK 1,590), and NOK 5,046 with bank sync. With one employee on payroll, another NOK 828 per year is added. All Fiken prices are excl. VAT.',
  'I Myntos koster kjerneregnskapet 0 kr (med camt.053/OCR/pain.001, nettbutikk- og kassekoblinger, lønn, a-melding, timelister, prosjekter, reiseregninger, HR, skattemelding for AS og ENK, RF-1086 og årsregnskap RR-0002), eller 588 kr/år eks. mva (KI Start, 49 kr/mnd) hvis du ønsker direkte PSD2-bankkobling.':
    'In Myntos, core accounting costs NOK 0 (with camt.053/OCR/pain.001, webshop and POS connectors, payroll, A-melding, timesheets, projects, travel expenses, HR, tax returns for AS and ENK, RF-1086, and annual accounts RR-0002), or NOK 588/yr excl. VAT (AI Start, NOK 49/mo) if you want live PSD2 bank integration.',
  'Direkte bankavtale per bank uten 180-dagers PSD2-samtykke, samt B2C eFaktura og AvtaleGiro (begge planlagt tidlig i 2027 i Myntos)':
    'Direct per-bank agreements without 180-day PSD2 consent renewal, plus B2C eFaktura and AvtaleGiro (both planned for early 2027 in Myntos)',
  'Egen mobilapp i appbutikkene for bilag og timeføring (Myntos er en nettapp som virker i mobilnettleseren)':
    'Dedicated mobile app in the app stores for receipts and time tracking (Myntos is a web app that works in mobile browsers)',
  'Lengre fartstid i markedet og et bredere utvalg bransjespesifikke tredjepartsintegrasjoner':
    'Longer track record in the market and a wider selection of industry-specific third-party integrations',
  'Det som er annerledes i Myntos': 'What is different in Myntos',
  'Lønn med a-melding, timelister, prosjekter, reiseregninger, HR og KID på faktura er inkludert til 0 kr, uten månedspris per ansatt eller tilleggspakker':
    'Payroll with a-melding, timesheets, projects, travel expenses, HR, and KID on invoices are included at NOK 0, with no monthly per-employee fee or add-on packages',
  'Hva passer for deg?': 'Which one fits you?',
  'Myntos passer hvis': 'Myntos is a good fit if',
  'du driver aksjeselskap eller enkeltpersonforetak og vil ha regnskap, lønn med a-melding, timer, prosjekter og reiseregning til 0 kr':
    'you run a limited company (AS) or sole proprietorship (ENK) and want accounting, payroll with a-melding, time tracking, projects, and travel expenses at NOK 0',
  'du vil levere skattemelding (AS eller ENK), aksjonærregisteroppgave og årsregnskap uten å betale for det':
    'you want to file tax returns (AS or ENK), Shareholder Register Return, and annual accounts without paying extra for it',
  'du vil kunne lese koden som fører regnskapet ditt, eller drifte det selv':
    'you want to be able to inspect the code that keeps your books, or self-host it',
  'du vil bruke hele API-et eller din egen KI-assistent i regnskapet uten et tillegg i prisen':
    'you want to use the full API or your own AI assistant with your books at no extra charge',
  'Fiken passer bedre hvis': 'Fiken is a better fit if',
  'du ønsker B2C eFaktura, AvtaleGiro eller et bredere utvalg norske bransjeintegrasjoner ut av boksen':
    'you want B2C eFaktura, AvtaleGiro, or a wider range of Norwegian industry integrations out of the box',
  'du foretrekker en egen mobilapp og et etablert økosystem av tredjepartsintegrasjoner':
    'you prefer a native mobile app and an established ecosystem of third-party integrations',
  'Hele oversikten over hva Myntos gjør i dag, står på':
    'The full overview of what Myntos does today is on',
  'Fiken gir deg regnskapet som SAF-T-filer, en per år. Last dem opp i Myntos, så kommer kontoene, kundene og leverandørene, inngående balanse og bilagene med, også for tidligere år.':
    'Fiken exports your books as SAF-T files, one per year. Upload them to Myntos and your accounts, customers and suppliers, opening balances, and vouchers come along too, including prior years.',
  'Se flytteguiden for Fiken': 'See the migration guide for Fiken',
  ', med menyveiene og det du bør laste ned før du sier opp.':
    ', with the menu paths and what you should download before cancelling.',
  'Prisene er hentet fra Fiken sine egne sider 22. oktober 2026. Priser endrer seg, så sjekk kildene før du bestemmer deg: de er alltid ferskere enn vi er.':
    'Prices were taken from Fiken\'s own pages on 22 October 2026. Prices change, so check the sources before deciding: they are always more up to date than we are.',
  'Fiken: priser': 'Fiken: pricing',
  'Skatteetaten: aksjonærregisteroppgaven sendes fra et sluttbrukersystem fra juni 2026':
    'Skatteetaten: Shareholder Register Return submitted from end-user systems starting June 2026',
  'Revisorforeningen: e-faktura mellom bedrifter fra 1. januar 2027':
    'Revisorforeningen: B2B e-invoicing requirement from 1 January 2027',
  'Andre sammenligninger': 'Other comparisons',
  'Prøv Myntos ved siden av Fiken': 'Try Myntos alongside Fiken',
  'Gratis for alltid, uten betalingsopplysninger. Last opp SAF-T-filene fra Fiken, så ser du ditt eget regnskap i Myntos før du sier opp noe.':
    'Free forever, no payment details required. Upload your SAF-T files from Fiken to see your own books in Myntos before cancelling anything.',

  // /sammenlign/tripletex/
  'Myntos eller Tripletex? Pris og funksjoner sammenlignet | Myntos':
    'Myntos or Tripletex? Pricing and features compared | Myntos',
  'Tripletex har pakker med lønn, prosjekt, lager og egne bransjeløsninger. Myntos er laget for bedrifter som vil ha fullt regnskap til 0 kr. Her er forskjellene, med prisene fra Tripletex sine egne sider og en åpen oversikt over begrensninger.':
    "Tripletex offers tiered packages with payroll, projects, inventory, and industry solutions. Myntos is built for businesses that want full accounting for NOK 0. Here are the differences, with prices from Tripletex's own pages and an open overview of limitations.",
  'Priser i Myntos og Tripletex': 'Pricing in Myntos and Tripletex',
  'Tripletex, eks. mva': 'Tripletex, excl. VAT',
  'Basis fra 199 kr/mnd, Smart fra 299, Pro fra 479, Komplett fra 649':
    'Basis from NOK 199/mo, Smart from 299, Pro from 479, Komplett from 649',
  'Så mange du vil': 'Unlimited',
  '500 i året inkludert, deretter fra 210 kr/mnd': '500 per year included, then from NOK 210/mo',
  'Årsoppgjøret, 990 kr/år, med årsregnskap og aksjonærregisteroppgave':
    'Year-end module, NOK 990/yr, with annual accounts and Shareholder Register Return',
  'Med i årsoppgjøret, 990 kr/år': 'Included in year-end module, NOK 990/yr',
  'Bankintegrasjon 49 kr/mnd, og 4 kr per betaling fra programmet':
    'Bank integration NOK 49/mo, plus NOK 4 per payment made from the program',
  'Innbetaling med KID': 'Incoming payments with KID',
  'KID på fakturaen, 0 kr': 'KID on invoices, NOK 0',
  '4 kr per innbetaling': 'NOK 4 per incoming payment',
  '4 kr per EHF, sendt eller mottatt': 'NOK 4 per EHF, sent or received',
  'En bruker med i Pro og Komplett, ellers 65 kr per bruker/mnd':
    'One user included in Pro and Komplett, otherwise NOK 65 per user/mo',
  '129 kr/mnd, med i Pro og Komplett': 'NOK 129/mo, included in Pro and Komplett',
  'Et aksjeselskap uten ansatte på Basis, med årsoppgjøret, betaler 3 378 kr i året (199 kr × 12 + 990 kr), og 3 966 kr med bankintegrasjon, før transaksjonspriser, lønn (65 kr per bruker/mnd) og bilag utover 500. Alle Tripletex sine priser er uten mva.':
    'A limited company (AS) with no employees on Basis, with the year-end module, pays NOK 3,378 per year (NOK 199 × 12 + NOK 990), and NOK 3,966 with bank integration, before transaction fees, payroll (NOK 65 per user/mo), and vouchers beyond 500. All Tripletex prices are excl. VAT.',
  'I Myntos koster kjerneregnskapet 0 kr (inkludert lønn med a-melding, timer, prosjekter, reiseregninger, lager, attestering, nettbutikk- og kassekoblinger, skattemelding for AS og ENK, RF-1086 og årsregnskap RR-0002), eller 588 kr/år eks. mva (KI Start, 49 kr/mnd) hvis du ønsker direkte PSD2-bankkobling (utgående betalinger 2,50 kr innenlands, 5,00 kr lønn, 0 kr utland).':
    'In Myntos, core accounting costs NOK 0 (including payroll with A-melding, time tracking, projects, travel expenses, inventory, purchase approvals, webshop and POS connectors, tax returns for AS and ENK, RF-1086, and annual accounts RR-0002), or NOK 588/yr excl. VAT (AI Start, NOK 49/mo) if you want live PSD2 bank integration (outgoing payments NOK 2.50 domestic, NOK 5.00 domestic salary, NOK 0 international).',
  'Utsendelse av B2C eFaktura og AvtaleGiro (begge planlagt tidlig i 2027 i Myntos) samt fysisk brevpost (planlagt i løpet av 2027)':
    'Delivery of B2C eFaktura and AvtaleGiro (both planned for early 2027 in Myntos) as well as physical postal mail (planned in 2027)',
  'Egen mobilapp i appbutikkene for timeføring, utlegg og godkjenning':
    'Dedicated mobile app in the app stores for time tracking, expense claims, and approvals',
  'Spesialiserte bransjeløsninger (f.eks. elektro og VVS) og et stort økosystem av ferdige partnerintegrasjoner':
    'Specialised industry solutions (e.g. electrical and plumbing) and a large ecosystem of off-the-shelf partner integrations',
  'Ingen grense for antall bilag, 0 kr på EHF og KID-innbetalinger og ingen tillegg per ansatt på lønn (kun 2,50 kr/5,00 kr ved valgfrie direkte PSD2-betalinger)':
    'No voucher cap, NOK 0 on EHF and KID incoming payments, and no per-employee payroll surcharge (only NOK 2.50/NOK 5.00 on optional direct PSD2 payments)',
  'Lønn med a-melding, timelister, prosjekter, reiseregninger, lager og attestering er med i samme 0 kr-løsning':
    'Payroll with a-melding, timesheets, projects, travel expenses, inventory, and purchase approvals are included in the same NOK 0 solution',
  'du vil ha regnskap, lønn med a-melding, timer, prosjekter, reiseregning, lager og attestering samlet til 0 kr':
    'you want accounting, payroll with a-melding, time tracking, projects, travel expenses, inventory, and purchase approvals together at NOK 0',
  'du vil levere skattemelding (AS eller ENK), aksjonærregisteroppgave og årsregnskap uten å betale for årsoppgjøret':
    'you want to file tax returns (AS or ENK), Shareholder Register Return, and annual accounts without paying for a year-end module',
  'du vil slippe å følge med på bilagsgrenser, pakkenivåer og transaksjonspriser':
    'you want to avoid tracking voucher limits, package tiers, and per-transaction fees',
  'Tripletex passer bedre hvis': 'Tripletex is a better fit if',
  'du trenger bransjespesifikke moduler for eksempelvis elektro eller VVS':
    'you need industry-specific modules such as electrical or plumbing',
  'du er avhengig av ferdige partnerintegrasjoner, B2C eFaktura eller en egen mobilapp fra Tripletex':
    "you rely on off-the-shelf partner integrations, B2C eFaktura, or Tripletex's native mobile app",
  'Tripletex gir deg regnskapet som SAF-T-filer, en per år. Last dem opp i Myntos, så kommer kontoene, kundene og leverandørene, inngående balanse og bilagene med, også for tidligere år.':
    'Tripletex exports your books as SAF-T files, one per year. Upload them to Myntos and your accounts, customers and suppliers, opening balances, and vouchers come along too, including prior years.',
  'Se flytteguiden for Tripletex': 'See the migration guide for Tripletex',
  'Prisene er hentet fra Tripletex sine egne sider 22. oktober 2026. Priser endrer seg, så sjekk kildene før du bestemmer deg: de er alltid ferskere enn vi er.':
    'Prices were taken from Tripletex\'s own pages on 22 October 2026. Prices change, so check the sources before deciding: they are always more up to date than we are.',
  'Tripletex: priser': 'Tripletex: pricing',
  'Tripletex: transaksjonspriser': 'Tripletex: transaction fees',
  'Tripletex: årsoppgjør': 'Tripletex: year-end closing',
  'Prøv Myntos ved siden av Tripletex': 'Try Myntos alongside Tripletex',
  'Gratis for alltid, uten betalingsopplysninger. Last opp SAF-T-filene fra Tripletex, så ser du ditt eget regnskap i Myntos før du sier opp noe.':
    'Free forever, no payment details required. Upload your SAF-T files from Tripletex to see your own books in Myntos before cancelling anything.',

  // ===========================================================================
  // /vilkar/: Terms of use
  // ===========================================================================
  'Dette er avtalen mellom deg og oss om bruk av Myntos slik vi drifter det på myntos.no. Den er skrevet for å kunne leses, ikke for å være lang.':
    'This is the agreement between you and us governing your use of Myntos as hosted by us at myntos.no. It is written to be read, not to be long.',
  '1. Avtalen': '1. The agreement',
  '2. Kontoen din': '2. Your account',
  '3. Hva tjenesten er': '3. What the service is',
  '4. Pris': '4. Pricing',
  '5. Dine data': '5. Your data',
  '6. Slik skal tjenesten ikke brukes': '6. Acceptable use',
  '7. Innlevering til myndighetene': '7. Filings to the authorities',
  '8. Endringer i tjenesten': '8. Changes to the service',
  '9. Oppsigelse': '9. Termination',
  '10. Ansvar': '10. Liability',
  '11. Rettigheter til programvaren': '11. Software rights',
  '12. Endringer i vilkårene': '12. Changes to these terms',
  '13. Lovvalg og tvister': '13. Governing law and disputes',
  '14. Kontakt': '14. Contact',
  Merk: 'Note',
  'Myntos leveres uten garanti og kan, som all programvare, inneholde feil, også i regnskapslogikk. Les':
    'Myntos is provided without warranty and, like all software, may contain errors, including in accounting logic. Read',
  'før du flytter et helt regnskap hit.': 'before moving an entire set of books here.',
  'Tjenesten leveres av': 'The service is provided by',
  '(«vi», «oss»). Ved å opprette en konto eller bruke tjenesten inngår du denne avtalen. Aksepterer du ikke vilkårene, skal du ikke bruke tjenesten.':
    '("we", "us"). By creating an account or using the service, you enter into this agreement. If you do not accept these terms, you must not use the service.',
  'Oppretter du kontoen på vegne av et selskap eller en organisasjon, bekrefter du at du har myndighet til å binde den, og «du» i disse vilkårene betyr da også virksomheten.':
    'If you create the account on behalf of a company or organisation, you confirm that you have authority to bind it, and "you" in these terms also refers to that organisation.',
  'Vilkårene gjelder Myntos': 'These terms apply to Myntos',
  'som tjeneste hos oss': 'as a hosted service provided by us',
  '. Kjører du programvaren på egen infrastruktur, er det':
    '. If you run the software on your own infrastructure, it is',
  lisensen: 'the license',
  'som regulerer bruken av koden, og vi har ingen driftsavtale med deg.':
    'that governs use of the code, and we have no hosting agreement with you.',
  'Du må være myndig og kunne inngå avtale på egen eller virksomhetens hånd.':
    'You must be of legal age and have capacity to enter into an agreement on your own behalf or on behalf of your organisation.',
  'Opplysningene du registrerer, skal være riktige og holdes oppdatert.':
    'The details you register must be accurate and kept up to date.',
  'Du er ansvarlig for å sikre påloggingsopplysningene dine, og for alt som skjer på kontoen. Mistenker du misbruk, skal du bytte passord og si fra til oss.':
    'You are responsible for safeguarding your login credentials and for everything that happens on your account. If you suspect unauthorised use, you must change your password and notify us.',
  'Inviterer du andre inn i organisasjonen din, er du ansvarlig for hvilke roller de får og for hva de gjør med tilgangen.':
    'If you invite others into your organisation, you are responsible for the roles they are assigned and for what they do with that access.',
  'Kontoer er personlige. Ikke del samme pålogging mellom flere personer. Inviter dem i stedet; det koster ingenting.':
    'Accounts are personal. Do not share a single login among multiple people. Invite them instead; it costs nothing.',
  'Myntos er et regnskapsprogram for norske forhold: føring med dobbel bokføring, bilagsarkiv, faktura, lønn med a-melding, merverdiavgift, SAF-T-eksport og innlevering via Altinn. Hva tjenesten omfatter, står på':
    'Myntos is an accounting program built for Norwegian requirements: double-entry bookkeeping, voucher archive, invoicing, payroll with A-melding, VAT, SAF-T export, and filing via Altinn. What the service covers is listed on',
  '. Funksjoner som er merket som planlagt eller ikke støttet, er ikke en del av tjenesten før de er lansert.':
    '. Features marked as planned or not supported are not part of the service until they are launched.',
  'Vi lover ingen oppetid, responstid eller support. Det finnes ingen SLA, og tjenesten kan være utilgjengelig uten forvarsel.':
    'We do not promise any uptime, response time, or support. There is no SLA, and the service may be unavailable without prior notice.',
  'Regnskapsprogrammet koster': 'The accounting program costs',
  ', og det skal alltid være gratis. Vi tar ikke betalt for føring, bilagsarkiv, faktura, merverdiavgift, innlevering eller noe annet i regnskapsprogrammet, heller ikke for det som kommer senere, og KI-en på nivået «Lite» er med for alle. Se':
    ', and it will always remain free. We do not charge for bookkeeping, the voucher archive, invoicing, VAT, filings, or anything else in the accounting program, nor for future accounting features, and AI on the "Lite" level is included for everyone. See',
  prissiden: 'the pricing page',
  'for hva vi mener med det. Du kan dessuten alltid ta hele regnskapet med deg ut samme dag, fordi eksport er et lovkrav og ikke en funksjon vi kan låse.':
    'for what we mean by that. You can also take your entire set of books out on the same day at any time, because export is a statutory requirement, not a feature we can lock behind a paywall.',
  'Det eneste som koster penger, er en': 'The only paid offering is an',
  ': de større KI-nivåene «Medium» og «Smart», samt toppnivået «Ultra» i KI Pro og KI Ekspert, for et selskap. Planen er et valg, og ingenting i regnskapsprogrammet krever den. For en KI-plan gjelder dette:':
    ': the larger AI levels "Medium" and "Smart", as well as the flagship "Ultra" level on AI Pro and AI Expert, for a company. A plan is optional, and nothing in the accounting program requires one. The following terms apply to an AI plan:',
  'Ukentlig kvote:': 'Weekly quota:',
  'En KI-plan er et månedlig abonnement for ett selskap med en fast ukentlig kvote for «Medium» og «Smart» (og i KI Pro og KI Ekspert også «Ultra»), vist i prosent på':
    'An AI plan is a monthly subscription for one company with a fixed weekly quota for "Medium" and "Smart" (and on AI Pro and AI Expert also "Ultra"), shown as a percentage on',
  '. Ukekvoten gjenspeiler løpende kostnader Myntos har for selskapet, først og fremst bruk av betalte KI-modeller og direkte bankintegrasjon (PSD2). Ukekvoten nullstilles hver mandag kl. 00:00 norsk tid.':
    '. The weekly quota reflects ongoing variable costs Myntos incurs for the company, primarily paid AI model usage and direct bank integration (PSD2). The weekly quota resets every Monday at 00:00 Norwegian time.',
  'Pris og fakturering:': 'Price and billing:',
  'Prisen er den som står ved planen, med 25 % merverdiavgift, og faktureres månedlig på forskudd med 14 dagers forfall fra':
    'The price is the amount shown alongside the plan, plus 25% VAT, billed monthly in advance with 14-day payment terms by',
  'Lindeman Technologies AS (org.nr. 938 193 045)':
    'Lindeman Technologies AS (org. no. 938 193 045)',
  '. Fakturaen utstedes etter bokføringsforskriften § 5-1, sendes som e-faktura (EHF) når selskapet kan motta EHF, og som PDF på e-post (samt tilgjengelig i Myntos). Endrer vi prisene, varsles det før neste fakturaperiode.':
    '. Invoices are issued pursuant to the Norwegian Bookkeeping Regulation (bokføringsforskriften) § 5-1, sent as an e-invoice (EHF) when the company can receive EHF, and as PDF by email (as well as available in Myntos). Any price changes are announced before the next billing period.',
  'Endring og oppsigelse:': 'Changes and cancellation:',
  'Du kan bytte plan eller si opp abonnementet når som helst uten bindingstid. Oppgraderer du til en større plan midt i en måned, gjelder den høyere ukekvoten med en gang og mellomlegget for inneværende periode faktureres umiddelbart. Bytter du til en rimeligere plan, gjelder den nye prisen fra neste fakturaperiode uten ekstra kostnad nå. Ved oppsigelse beholder selskapet planen ut inneværende fakturaperiode, og det utstedes ingen ny faktura. Allerede påbegynt periode og mellomlegg ved oppgradering refunderes ikke.':
    'You can switch plans or cancel your subscription at any time with no lock-in. If you upgrade to a larger plan mid-month, the higher weekly quota applies immediately and the prorated difference for the current period is invoiced immediately. If you downgrade to a cheaper plan, the new price takes effect from the next billing period at no extra cost now. Upon cancellation, the company keeps the plan until the end of the current billing period and no further invoice is issued. Periods already started and upgrade differentials are non-refundable.',
  'EHF over Peppol (100 % gratis):': 'EHF over Peppol (100% free):',
  'Sending og mottak av EHF over Peppol koster 0 kr og har ingen betalt grense eller krav om KI-plan. For å hindre automatisert misbruk starter nye selskaper med en teknisk sikkerhetssperre som fjernes kostnadsfritt ved å sende en e-post til':
    'Sending and receiving EHF over Peppol costs NOK 0 and has no paid limit or AI plan requirement. To prevent automated abuse, new companies start with a technical anti-abuse safeguard that is removed free of charge by emailing',
  '. Innkommende leverandørfakturaer blir aldri avvist, og du kan alltid laste ned PDF- og EHF-filene uten grense.':
    '. Incoming supplier invoices are never rejected, and you can always download PDF and EHF files without limit.',
  'Når kvoten er brukt opp:': 'When the quota is exhausted:',
  'Svarer «Lite» resten av uken uten ekstra kostnad. Ubrukt kvote fra en uke overføres ikke til neste uke.':
    '"Lite" responds for the rest of the week at no extra charge. Unused weekly quota does not roll over to the next week.',
  'Hvem som kan bestille:': 'Who may subscribe:',
  'Bare eieren av selskapet kan inngå, endre eller si opp en KI-plan. Ved bestilling bekrefter eieren fullmakt til å binde selskapet og godtar vilkårene før abonnementet aktiveres.':
    'Only the owner of the company may subscribe to, change, or cancel an AI plan. When ordering, the owner confirms authority to bind the company and accepts the terms before the subscription activates.',
  'Alt du legger inn, enten det er bilag, føringer, kunder eller leverandører, er ditt. Vi tar ikke eierskap til noe av det, og vi bruker det ikke til egne formål: ikke annonser, ikke videresalg, ikke «bransjeinnsikt», ikke modelltrening. For personopplysninger i regnskapsdataene er du behandlingsansvarlig og vi databehandler; se':
    'Everything you enter, whether vouchers, journal entries, customers, or suppliers, is yours. We claim no ownership over any of it, and we do not use it for our own purposes: no ads, no resale, no "industry insights", no model training. For personal data within accounting records, you are the data controller and we are the data processor; see the',
  'Du kan eksportere dataene dine når du vil. Du er selv ansvarlig for':
    'You can export your data whenever you wish. You are yourself responsible for',
  'og for å oppfylle din egen bokførings- og oppbevaringsplikt etter norsk lov.':
    'and for fulfilling your own bookkeeping and retention obligations under Norwegian law.',
  'Du gir oss den tilgangen som er teknisk nødvendig for å lagre, vise og behandle innholdet ditt for å levere tjenesten, ikke mer. Vi ser ikke gjennom regnskapet ditt, med unntak av når du ber om hjelp med en konkret sak, eller når det er strengt nødvendig for å rette en feil eller stanse misbruk.':
    'You grant us only the access technically necessary to store, display, and process your content to deliver the service, and nothing more. We do not inspect your books except when you ask for help with a specific issue, or when strictly necessary to fix a bug or stop abuse.',
  'Du skal ikke:': 'You must not:',
  'bruke tjenesten til noe ulovlig, eller til å skjule eller forberede noe ulovlig,':
    'use the service for anything unlawful, or to conceal or prepare anything unlawful,',
  'forsøke å få tilgang til andres data, omgå tilgangskontroller, eller lete etter sårbarheter på andres kontoer,':
    'attempt to access other people\'s data, bypass access controls, or probe for vulnerabilities on other accounts,',
  'belaste tjenesten på en måte som går ut over andre, for eksempel automatisert masseinnsending, skraping eller lasttesting uten avtale,':
    'burden the service in a way that degrades it for others, such as automated bulk submissions, scraping, or load testing without prior agreement,',
  'laste opp skadelig programvare eller innhold du ikke har rett til å behandle,':
    'upload malicious software or content you have no right to process,',
  'gi deg ut for å være en annen, eller sende inn opplysninger til myndighetene på andres vegne uten fullmakt.':
    'impersonate someone else, or submit filings to the authorities on another\'s behalf without authorisation.',
  'Finner du en sikkerhetssvakhet, vil vi gjerne høre om den:':
    'If you discover a security vulnerability, we want to hear about it:',
  '. Rapporter i god tro, uten å hente ut andres data, er velkomne.':
    '. Good-faith reports, made without exfiltrating other users\' data, are welcome.',
  'Programvaren forbereder meldinger, men': 'The software prepares filings, but',
  'innsendingen og innholdet er ditt': 'the submission and its contents are yours',
  '. Innlevering krever din egen pålogging med ID-porten eller selskapets godkjente Altinn-systembruker, og du må kontrollere hver innlevering før den sendes. Du er alene ansvarlig for frister, for at det du sender er riktig og fullstendig, og for eventuelle konsekvenser av at det ikke er det.':
    '. Filing requires your own ID-porten login or the company’s approved Altinn system user, and you must review every filing before submitting it. You are solely responsible for deadlines, for ensuring what you submit is accurate and complete, and for any consequences if it is not.',
  'Vi utvikler Myntos fortløpende og kan endre, legge til eller fjerne funksjoner. Fjerner vi noe du er avhengig av, forsøker vi å varsle registrerte brukere i rimelig tid på forhånd. Eksportmulighetene er det siste vi ville fjerne. De er det som gjør at du kan gå.':
    'We develop Myntos continuously and may change, add, or remove features. If we remove something you depend on, we will try to notify registered users reasonably in advance. Export capabilities are the last thing we would ever remove. They are what make it possible for you to leave.',
  'Du kan slutte når som helst: last ned SAF-T-filene, slett selskapet, og slett kontoen. Det er ingen bindingstid og ingenting å si opp skriftlig. Et selskap med noe ført i oppbevares låst til oppbevaringstiden etter bokføringsloven er ute, og slettes for godt etterpå (se':
    'You can leave at any time: download your SAF-T files, delete the company, and delete your account. There is no lock-in period and nothing to cancel in writing. A company with posted entries is retained in a locked state until the statutory retention period under the Norwegian Bookkeeping Act expires, and permanently deleted afterwards (see the',
  'Vi kan stenge eller begrense en konto ved brudd på avsnitt 6, ved mistanke om misbruk, eller dersom vi må for å oppfylle en rettslig plikt. Vi varsler på e-post når vi kan, og gir deg normalt anledning til å hente ut dataene dine først, med mindre umiddelbar stenging er nødvendig for å beskytte andre.':
    'We may suspend or restrict an account for breaches of section 6, suspected abuse, or where required to comply with a legal obligation. We will notify you by email when possible and normally give you an opportunity to export your data first, unless immediate suspension is necessary to protect others.',
  'Skulle vi legge ned tjenesten, varsler vi i rimelig tid og i alle tilfeller så tidlig at du kan eksportere alt du har.':
    'Should we discontinue the service, we will provide reasonable advance notice, in every case early enough for you to export everything you have.',
  'Ansvarsfraskrivelsen og ansvarsbegrensningen': 'The disclaimer and limitation of liability',
  'er en del av disse vilkårene. Kort sagt: tjenesten leveres «som den er», uten garanti; ingenting programmet produserer er regnskaps-, skatte- eller juridisk rådgivning; og så langt loven tillater det er vi ikke ansvarlige for tap, uriktige eller forsinkede innleveringer, tilleggsskatt, tvangsmulkt, gebyrer eller andre sanksjoner. Les hele teksten. Den er kort.':
    'are part of these terms. In short: the service is provided "as is", without warranty; nothing the software produces constitutes accounting, tax, or legal advice; and to the fullest extent permitted by law we are not liable for losses, inaccurate or late filings, additional tax, enforcement fines, fees, or other sanctions. Read the full text. It is short.',
  'Er du forbruker etter norsk rett, gjelder begrensningene bare så langt forbrukerlovgivningen tillater. Ingenting her begrenser ansvar for forsett eller grov uaktsomhet.':
    'If you are a consumer under Norwegian law, these limitations apply only to the extent permitted by mandatory consumer protection legislation. Nothing here limits liability for wilful misconduct or gross negligence.',
  'Kildekoden til Myntos er offentlig og lisensiert under':
    'The source code for Myntos is publicly available and licensed under',
  '. Den lar deg lese, kjøre, endre og drifte Myntos på egen infrastruktur, uten å betale oss og uten avtale med oss, men':
    '. It lets you read, run, modify, and self-host Myntos on your own infrastructure without paying us and without an agreement with us, but',
  'ikke tilby Myntos til andre som en driftet tjeneste':
    'not offer Myntos to others as a hosted service',
  '. Det er en lisens for innsyn og egen bruk, ikke en åpen lisens. Navn, logo og merke tilhører oss, og lisensen gir ingen rett til dem. Ved motstrid mellom disse vilkårene og lisensteksten om selve koden, går lisensen foran.':
    '. It is a source-available license for inspection and self-use, not a permissive OSI license. The name, logo, and brand belong to us, and the license grants no rights to them. In the event of conflict between these terms and the license text regarding the code itself, the license prevails.',
  'Vi kan endre vilkårene. Datoen øverst viser når de sist ble endret, og ved endringer av betydning varsler vi registrerte brukere på e-post før de trer i kraft. Fortsatt bruk etter at en endring har trådt i kraft, regnes som aksept. Er du uenig, kan du eksportere dataene dine og slutte.':
    'We may update these terms. The date at the top shows when they were last revised, and for material changes we notify registered users by email before they take effect. Continued use after a change takes effect constitutes acceptance. If you disagree, you may export your data and stop using the service.',
  'Avtalen er underlagt': 'This agreement is governed by',
  'norsk rett': 'Norwegian law',
  '. Vi prøver å løse uenighet ved en e-post først; lykkes ikke det, er verneting Oslo tingrett, med mindre ufravikelig lovgivning gir deg rett til et annet.':
    '. We try to resolve disagreements by email first; if that does not succeed, the agreed venue is Oslo District Court (Oslo tingrett), unless mandatory law entitles you to another venue.',
  '. Det er også adressen for innsyn, sletting og alt annet som står i':
    '. That is also the address for access requests, erasure, and everything else set out in the',

  // /kom-i-gang/ & /kom-i-gang/kronel/: Moving from Kronel
  'Regnskapsdump (Kronel / Myntos ZIP)': 'Accounting dump (Kronel / Myntos ZIP)',
  'SAF-T (XML / ZIP)': 'SAF-T (XML / ZIP)',
  'SIE4 (.se / .si)': 'SIE4 (.se / .si)',
  'CSV / Excel (.xlsx)': 'CSV / Excel (.xlsx)',
  'Komplett regnskapsdump (ZIP) med bilag, PDF-er, bilder og fakturaer.':
    'Complete accounting dump (ZIP) with vouchers, PDFs, images, and invoices.',
  'Flytte fra Kronel til Myntos': 'Move from Kronel to Myntos',
  'Kronel og Myntos bruker samme åpne regnskapsdump-format. Du trenger ikke SAF-T for å flytte mellom dem: last ned regnskapsdumpen som en ZIP-fil i Kronel, så henter Myntos inn både regnskapstallene, produktene og alle bilagsvedlegg rett på hvert bilag.':
    'Kronel and Myntos share the same open accounting dump format. You do not need SAF-T to move between them: download the accounting dump as a ZIP file in Kronel, and Myntos imports the figures, products, and every voucher attachment directly onto each voucher.',
  'Har du regnskapsdumpen fra Kronel?': 'Do you have your accounting dump from Kronel?',
  'Slipp ZIP-filen rett i opplastingsfeltet, så gjenkjenner Myntos den automatisk og får med bilag, PDF-er og bilder.':
    'Drop the ZIP file straight into the upload box so Myntos detects it automatically and brings over vouchers, PDFs, and images.',
  'Hent dataene ut av Kronel': 'Export your data from Kronel',
  'Åpne Eksport og SAF-T i Kronel': 'Open Export and SAF-T in Kronel',
  'Logg inn i Kronel og gå til eksportsiden i sidemenyen. Øverst på siden ligger kortet for regnskapsdump.':
    'Sign in to Kronel and open the export page in the sidebar. The accounting dump card is at the top of the page.',
  'Eksport og SAF-T → Regnskapsdump (PDF, bilder og data)':
    'Export and SAF-T → Accounting dump (PDF, images, and data)',
  'Last ned full regnskapsdump (ZIP)': 'Download full accounting dump (ZIP)',
  'Trykk «Last ned full regnskapsdump (ZIP)» for å få med alle regnskapsår, kontoplan, kunder, leverandører, produkter, bilag, kvitteringsbilder, faktura-PDF-er og CSV-rapporter i en samlet ZIP-fil.':
    'Click "Download full accounting dump (ZIP)" to include every financial year, chart of accounts, customers, suppliers, products, vouchers, receipt images, invoice PDFs, and CSV reports in a single ZIP file.',
  'Last opp regnskapsdumpen i Myntos': 'Upload the accounting dump in Myntos',
  'Gå til «Hent regnskapet fra et annet program» i Myntos og slipp ZIP-filen rett i opplastingsfeltet. Myntos gjenkjenner Kronel-dumpen automatisk og viser en full oversikt over kontoer, parter, bilag og vedlegg før noe bokføres.':
    'Open "Import your books from another program" in Myntos and drop the ZIP file straight into the upload box. Myntos detects the Kronel dump automatically and shows a full overview of accounts, parties, vouchers, and attachments before anything is posted.',
  'Bilagsbilder og PDF-er fra Kronel kobles automatisk rett på riktig bilag i Myntos, uten at du trenger å laste dem opp på nytt.':
    'Receipt images and PDFs from Kronel are automatically linked directly onto the matching voucher in Myntos, without re-uploading them.',
  'Vil du flytte tilbake til Kronel senere, kan du når som helst ta ut en regnskapsdump fra Myntos under SAF-T og laste den rett inn i Kronel under «Flytt fra Myntos».':
    'If you want to move back to Kronel later, you can export an accounting dump from Myntos under SAF-T at any time and import it directly into Kronel under "Move from Myntos".',
  'Fødselsnumre på ansatte eksporteres aldri i klartekst i regnskapsdumpen (kun maskert). Har du ansatte og skal kjøre lønn videre, kontroller ansattopplysningene etter flytting.':
    'Employee national ID numbers are never exported in plaintext in the accounting dump (masked only). If you have employees and will continue running payroll, review employee details after moving.',
  'Full regnskapsdump (kronel-dump-….zip) med alle år, PDF-er og bilder':
    'Full accounting dump (kronel-dump-….zip) with all years, PDFs, and images',
  'Eventuelle SAF-T-filer hvis revisor eller Skatteetaten har bedt om det separat':
    'Any SAF-T files if an auditor or Skatteetaten has requested them separately',
  'Menyveiene over er hentet fra Kronel sine egne hjelpesider, kontrollert 13. august 2026. Stemmer ikke veien lenger, er kilden nærmere sannheten enn vi er.':
    'The menu paths above were verified against Kronel on 13 August 2026. If a path has changed, Kronel itself is closer to the truth than we are.',
  'Kronel.no (søsterprogrammet vårt uten KI)': 'Kronel.no (our AI-free sister program)',
  'Hent regnskapet fra Kronel': 'Import your books from Kronel',
  'Slipp regnskapsdumpen (ZIP) fra Kronel rett i opplastingsfeltet. Myntos gjenkjenner den automatisk, viser alt før noe føres, og kobler PDF-er og kvitteringsbilder rett på bilagene.':
    'Drop the accounting dump (ZIP) from Kronel straight into the upload box. Myntos detects it automatically, previews everything before posting, and binds PDFs and receipt images straight onto each voucher.',

  // ===========================================================================
  // /selvhosting/ & /ki/selvhosting/: Self-hosting Myntos tutorial
  // ===========================================================================
  'Selvhoste hele Myntos?': 'Self-host all of Myntos?',
  'Selvhosting av Myntos: steg-for-steg-guide': 'Self-hosting Myntos: step-by-step guide',
  'Selvhosting av Myntos: steg-for-steg-guide | Myntos':
    'Self-hosting Myntos: step-by-step guide | Myntos',
  'Selvhost Myntos på din egen server': 'Self-host Myntos on your own server',
  'Kjør hele regnskapskjernen, dokumentarkivet, REST-API-et og Remote MCP lokalt eller på egen Linux-server med Docker Compose. Ingen skykonto, ingen e-postserver og ingen betalte tillegg kreves for å komme i gang.':
    'Run the full accounting core, document archive, REST API, and Remote MCP locally or on your own Linux server with Docker Compose. No cloud account, no mail server, and no paid add-ons are required to get started.',
  'Hopp til steg-for-steg': 'Jump to step-by-step',
  'Se kildekoden på GitHub ↗': 'View source code on GitHub ↗',
  'Selvhoste KI-modell i stedet?': 'Self-host an AI model instead?',
  'Hva som følger med, og hva som ikke gjør det': 'What is included, and what is not',
  'Myntos er publisert med offentlig kildekode under':
    'Myntos is published with public source code under the',
  'Elastic License 2.0 ↗': 'Elastic License 2.0 ↗',
  '(source-available). Du kan kjøre, endre og selvhoste programmet gratis for ditt eget eller bedriftens regnskap, men ikke tilby det til andre som en skytjeneste.':
    '(source-available). You may run, modify, and self-host the software free of charge for your own or your company’s books, but you may not offer it to others as a hosted service.',
  'Inkludert i selvhostet kjerne': 'Included in the self-hosted core',
  'Full norsk bokføring:': 'Full Norwegian bookkeeping:',
  'dobbel bokføring (NS 4102), uforanderlig bilagsarkiv, periodelås, periodisering, anleggsregister og årsavslutning.':
    'double-entry bookkeeping (NS 4102), immutable voucher archive, period locks, accruals, fixed-asset register, and year-end closing.',
  'Faktura, tilkoblinger og bank:': 'Invoicing, connectors, and bank:',
  'salgsfaktura (§ 5-1), KID, EHF-filer, leverandørreskontro, attestering, nettbutikk- og kassekoblinger (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og webhook),':
    'sales invoices (§ 5-1), KID, EHF files, accounts payable, purchase approvals, webshop and POS connectors (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, and webhook),',
  'Lønn, mva og innsending:': 'Payroll, VAT, and filings:',
  'lønnskjøring, a-melding, mva-melding, AS- og ENK-skattemelding, RF-1086, årsregnskap (RR-0002) og SAF-T Financial.':
    'payroll runs, A-melding, VAT returns, AS and ENK tax returns, RF-1086, annual accounts (RR-0002), and SAF-T Financial.',
  'API, Remote MCP og drift:': 'API, Remote MCP, and operations:',
  'fullt REST-API (': 'complete REST API (',
  '), OAuth 2.1 + MCP-server (': '), OAuth 2.1 + MCP server (',
  '), webhooks og': '), webhooks, and',
  'for egne serverfeil og nøkkeltall.': 'for your own server errors and metrics.',
  'Kun på skytjenesten myntos.no': 'Hosted myntos.no only',
  'Innebygd KI-tillegg (privat):': 'Built-in AI add-on (private):',
  'innebygd KI-chat, automatisk bilagslesing og OCR, «Analyse» og «KI-revisor», og fakturautkast med KI.':
    'built-in AI chat, automatic receipt reading and OCR, "Analysis" and "AI auditor", and AI invoice drafting.',
  'Nettappen tilpasser seg automatisk:': 'The web app adapts automatically:',
  'når kjernen kjører uten KI-tillegg svarer': 'when the core runs without the AI add-on,',
  'uten': 'responds without',
  ', og alle innebygde KI-knapper og faner skjules stille uten feilmeldinger.':
    ', and all built-in AI buttons and tabs stay quietly hidden with no errors.',
  'Vil du ha KI mot egen server?': 'Want AI against your own server?',
  'Koble Claude, ChatGPT eller en lokal MCP-agent rett på din egen instans via':
    'Connect Claude, ChatGPT, or a local MCP agent directly to your own instance via',
  'Remote MCP og API': 'Remote MCP and API',
  'under.': 'below.',
  'Vil du bare selvhoste selve KI-modellen?': 'Only want to self-host the AI model itself?',
  'Bruk i stedet': 'Use the',
  'guiden for egen KI-modell': 'custom AI model guide',
  'mot kontoen din på myntos.no.': 'with your myntos.no account instead.',
  'Steg-for-steg: velg oppsett': 'Step-by-step: choose your setup',
  'Docker Compose er den raskeste veien. Caddy står foran både den statiske nettappen og FastAPI-serveren på samme adresse, så innloggingskapsler og CORS fungerer rett ut av boksen.':
    'Docker Compose is the fastest path. Caddy sits in front of both the static web app and the FastAPI server on the same origin, so login cookies and CORS work out of the box.',
  'Velg installasjonsmetode': 'Choose installation method',
  'Docker Compose (anbefalt)': 'Docker Compose (recommended)',
  'Eget domene med HTTPS': 'Custom domain with HTTPS',
  'Uten Docker (Ubuntu + Caddy)': 'Without Docker (Ubuntu + Caddy)',
  'Krav:': 'Requirements:',
  'Docker, Docker Compose v2, Git og enten': 'Docker, Docker Compose v2, Git, and either',
  '. Anbefalt minst 2 GB RAM og 10 GB disk.': '. Recommended at least 2 GB RAM and 10 GB disk.',
  'Hent kildekoden': 'Clone the repository',
  'Klon repositoriet til serveren eller maskinen du vil kjøre Myntos på.':
    'Clone the repository onto the server or computer where you want to run Myntos.',
  'Generer konfigurasjon og krypteringsnøkler': 'Generate configuration and encryption keys',
  'Skriptet lager en minimal': 'The script creates a minimal',
  'med eget databasepassord og tre Fernet-nøkler (brukt til 2FA, kryptering av fødselsnummer i lønn og webhooks). Det overskriver aldri en eksisterende':
    'with a random database password and three Fernet keys (used for 2FA, encrypting national ID numbers in payroll, and webhooks). It never overwrites an existing',
  'Bygg og start tjenestene': 'Build and start the services',
  'Dette starter PostgreSQL 17, FastAPI-backend (som kjører':
    'This starts PostgreSQL 17, the FastAPI backend (which runs',
  'automatisk ved oppstart) og Caddy med den statiske nettappen. Første bygg tar omtrent 1–2 minutter.':
    'automatically on startup), and Caddy serving the static web app. The first build takes about 1–2 minutes.',
  'Kontroller helsen og åpne Myntos': 'Check health and open Myntos',
  'i nettleseren, opprett din første bruker og sett opp selskapet. E-postserver trengs ikke for å registrere seg eller invitere kolleger (du får en lenke du kan kopiere).':
    'in your browser, create your first account, and set up your company. No mail server is needed to sign up or invite colleagues (you get a link you can copy).',
  Verifisering: 'Verification',
  I: 'In',
  'krever Myntos HTTPS for innloggingskapsler og nekter å starte med standard passord eller åpen CORS (':
    ', Myntos requires HTTPS for login cookies and refuses to start with default passwords or open CORS (',
  "). Caddy ordner TLS-sertifikat fra Let's Encrypt automatisk.":
    "). Caddy provisions TLS certificates from Let's Encrypt automatically.",
  'Pek DNS til serveren': 'Point DNS to your server',
  'Opprett en': 'Create an',
  '-post (og gjerne': ' record (and ideally',
  ') for for eksempel': ') for example',
  'mot IP-adressen til serveren din i Norge eller EØS.':
    'pointing to the IP address of your server in Norway or the EEA.',
  'Kjør oppsettsskriptet med HTTPS-adressen': 'Run the setup script with your HTTPS URL',
  'Når du sender inn en': 'When you pass an',
  '-adresse, setter skriptet automatisk': ' URL, the script automatically sets',
  ', riktig': ', the matching',
  'og port': 'and port',
  'Åpne port 443 for Caddy (eller bruk eksisterende proxy)':
    'Open port 443 for Caddy (or use an existing reverse proxy)',
  'Kjører Myntos direkte på serveren, fjerner du kommentartegnet foran':
    'If Myntos owns ports 80/443 on the server, uncomment',
  under: 'under',
  i: 'in',
  'og starter stakken med': 'and start the stack with',
  'Har du allerede Caddy, Nginx eller Traefik på port 80/443? La':
    'Already running Caddy, Nginx, or Traefik on ports 80/443? Leave',
  'stå i': 'in',
  ', behold': ', keep',
  ', og send trafikken til': ', and proxy traffic to',
  'Eksisterende Caddy på vertsmaskinen': 'Existing host Caddyfile',
  'Ubuntu eller Debian med Python 3.12+,': 'Ubuntu or Debian with Python 3.12+,',
  ', Node 22+,': ', Node 22+,',
  ', PostgreSQL 16+ og Caddy.': ', PostgreSQL 16+, and Caddy.',
  'PostgreSQL 16+ og Caddy.': 'PostgreSQL 16+, and Caddy.',
  'uv ↗': 'uv ↗',
  'pnpm ↗': 'pnpm ↗',
  Terminal: 'Terminal',
  'docker-compose.yml': 'docker-compose.yml',
  'Backend (Python + uv)': 'Backend (Python + uv)',
  'Frontend (Astro + pnpm)': 'Frontend (Astro + pnpm)',
  Caddyfile: 'Caddyfile',
  'i repositoriet.': 'in the repository.',
  'Start backend og kjør databasemigreringer': 'Start the backend and run database migrations',
  'Kjør bak': 'Run under',
  'i produksjon (se også': 'in production (see also',
  'i repositoriet).': 'in the repository).',
  'Bygg nettappen som rene statiske filer': 'Build the web app as plain static files',
  'Nettappen trenger ingen Node-prosess eller Cloudflare Workers i drift. Bygg med tom':
    'The web app needs no Node process or Cloudflare Workers in production. Build with an empty',
  'slik at alle kall går til': 'so all API requests go to',
  'på samme domene.': 'on the same origin.',
  'Server filene og proxy bare /api/v1/* med Caddy':
    'Serve the files and proxy only /api/v1/* with Caddy',
  'Legg merke til at': 'Note that',
  'er den statiske utviklersiden, mens alle API-endepunkter ligger under':
    'is the static developer portal page, while all API endpoints live under',
  '. Derfor sendes bare': '. That is why only',
  'videre til uvicorn.': 'is proxied to uvicorn.',
  'Bruk din egen KI via Remote MCP og REST-API': 'Use your own AI via Remote MCP and REST API',
  'Selv om det innebygde KI-tillegget ikke følger med i den offentlige kjernen, har selvhostet Myntos full støtte for eksterne KI-agenter rett ut av boksen.':
    'Even though the built-in AI add-on is not part of the public core, self-hosted Myntos has full out-of-the-box support for external AI agents.',
  'Slå på API- og agenttilgang under': 'Turn on API and agent access under',
  'Innstillinger for selskapet → Tilgang': 'Company settings → Access',
  'Lag en engangsnøkkel (': 'Create a one-time key (',
  ') eller sett opp OAuth 2.1 + PKCE under': ') or configure OAuth 2.1 + PKCE under',
  'Pek Claude, ChatGPT, Cursor eller en lokal MCP-klient mot':
    'Point Claude, ChatGPT, Cursor, or a local MCP client to',
  'på din egen server.': 'on your own server.',
  'Alle bokføringer og innsendinger du krever godkjenning for havner i':
    'Every posting and filing that requires approval waits in',
  'før noe lagres endelig.': 'before anything is finalized.',
  'Se API-dokumentasjon og utforsker': 'View API docs & explorer',
  'Les llms.txt for agenter': 'Read llms.txt for agents',
  'MCP-klientoppsett': 'MCP client config',
  'Ferdig adresse og OAuth-oppsett for din egen installasjon vises alltid live på':
    'The exact URL and OAuth setup for your installation are always shown live on',
  'Valgfrie integrasjoner i .env': 'Optional integrations in .env',
  'Alt under er valgfritt og ligger stille til du fyller inn variablene i':
    'Everything below is optional and stays inactive until you fill in the variables in',
  '. Full liste med kommentarer står i': '. The full commented list is in',
  Funksjon: 'Feature',
  'Hva du får': 'What you get',
  'Nøkler i .env': 'Keys in .env',
  'Driftskonsoll (/drift/)': 'Operator console (/drift/)',
  'Oversikt over serverfeil, nettleserfeil, tilbakemeldinger og nøkkeltall uten persondata':
    'Overview of server errors, browser errors, feedback, and zero-PII metrics',
  'Utgående e-post (SMTP)': 'Outbound email (SMTP)',
  'Bekreftelse av e-post, glemt passord og invitasjoner sendt på e-post':
    'Email verification, password resets, and invitations delivered by email',
  'Objektlagring (S3 / R2)': 'Object storage (S3 / R2)',
  'Bilagsarkiv utenfor lokal disk (støtter Cloudflare R2 EU og MinIO/S3)':
    'Off-disk voucher archive (supports Cloudflare R2 EU and MinIO/S3)',
  'Altinn og Skatteetaten': 'Altinn and Skatteetaten',
  'Direkte levering av mva-melding, skattemelding, a-melding, RF-1086 og årsregnskap':
    'Direct filing of VAT returns, tax returns, A-melding, RF-1086, and annual accounts',
  'EHF over Peppol': 'EHF over Peppol',
  'Automatisk sending og mottak via Ademico (EHF-XML kan alltid lastes ned uten)':
    'Automatic sending and receiving via Ademico (EHF XML can always be downloaded without it)',
  'Direkte bankkobling (PSD2)': 'Live bank integration (PSD2)',
  'Automatisk kontosynk, sanntidssaldo og BankID-betalinger via ZTL Payment (manuell camt.053/OCR/pain.001 virker alltid uten)':
    'Automatic account sync, live balances, and BankID payments via ZTL Payment (manual camt.053/OCR/pain.001 always works without it)',
  'Ekstern innlogging': 'External sign-in',
  'Logg inn med Google, Microsoft, Apple eller BankID via Idura':
    'Sign in with Google, Microsoft, Apple, or BankID via Idura',
  'Slik slår du på /drift/ på egen server': 'How to enable /drift/ on your own server',
  'Kjør kommandoen under, legg': 'Run the command below, add',
  'inn i': 'to',
  ', start backend på nytt og logg inn på': ', restart the backend, and sign in at',
  'med nøkkelen som skrives ut:': 'with the printed key:',
  'Lag driftsnøkkel': 'Generate operator key',
  'Sikkerhetskopi, oppbevaring og oppdatering': 'Backups, retention, and upgrades',
  'Husk bokføringsloven § 13:': 'Remember the Norwegian Bookkeeping Act § 13:',
  'Regnskapsdata og primærdokumentasjon (bilag) skal oppbevares trygt i minst':
    'Accounting data and primary documentation (vouchers) must be stored safely for at least',
  '5 år': '5 years',
  '(10 år for enkelte bilag) innenfor Norge eller EØS. Når du selvhoster, har du selv ansvaret for sikkerhetskopier, tilgangskontroll og oppbevaring.':
    '(10 years for certain documents) inside Norway or the EEA. When you self-host, you are responsible for backups, access control, and retention.',
  'Ta alltid kopi av alle tre delene sammen': 'Always back up all three parts together',
  'PostgreSQL inneholder bokføringen,': 'PostgreSQL holds the ledger,',
  'inneholder alle opplastede PDF-er og kvitteringsbilder, og':
    'holds every uploaded PDF and receipt image, and',
  'inneholder Fernet-nøklene som dekrypterer 2FA-hemmeligheter og fødselsnummer i lønnsmodulen. Mister du':
    'holds the Fernet keys that decrypt 2FA secrets and national ID numbers in payroll. If you lose',
  ', kan ikke krypterte felter leses tilbake.': ', encrypted fields cannot be read back.',
  Sikkerhetskopi: 'Backup',
  'Oppdatere til ny versjon': 'Upgrading to a new version',
  'Ta alltid en fersk databasekopi før oppgradering. Backend-containeren kjører nye Alembic-migreringer automatisk når den starter opp.':
    'Always take a fresh database backup before upgrading. The backend container runs new Alembic migrations automatically on startup.',
  Oppdatering: 'Upgrade',
  'Trenger du full detaljreferanse eller vil bidra med feilrapporter? Les':
    'Need the full reference or want to report an issue? Read',
  'docs/self-hosting.md på GitHub ↗': 'docs/self-hosting.md on GitHub ↗',
  'meld fra her': 'report it here',
  'Vil du slippe å drifte server og sikkerhetskopier selv?':
    'Rather not run servers and backups yourself?',
  'Myntos på myntos.no er gratis for alltid (0 kr/mnd) med ferdig Altinn-, EHF- og KI-oppsett i Norge og EU/EØS, og du kan når som helst eksportere hele regnskapet som SAF-T eller portabel ZIP.':
    'Myntos on myntos.no is free forever (NOK 0/mo) with ready-to-use Altinn, EHF, and AI hosting in Norway and the EU/EEA, and you can export your entire books as SAF-T or portable ZIP at any time.',
  'Opprett gratis konto': 'Create a free account',
  'Gå til oversikten': 'Go to overview',
  'Se alle funksjoner': 'See all features',

  // /ki/about/ & /personvern/: read-only shared company mailbox for KI
  'kan en eier eller administrator koble til en delt selskapse-postboks (for eksempel':
    'an owner or administrator can connect a shared company mailbox (for example',
  ') via Microsoft 365 / Outlook (OAuth 2.0 med kun':
    ') via Microsoft 365 / Outlook (OAuth 2.0 with read-only',
  ') eller kryptert IMAP (SSL/TLS port 993 eller STARTTLS port 143).':
    ') or encrypted IMAP (SSL/TLS port 993 or STARTTLS port 143).',
  'Myntos laster aldri ned eller lagrer hele innboksen i databasen. Når du stiller et spørsmål i KI-chat eller på forsiden, søker Myntos direkte i postboksen med skrivebeskyttede kall (':
    'Myntos never downloads or stores the entire inbox in the database. When you ask a question in AI chat or on the overview, Myntos searches the mailbox directly with read-only calls (',
  '/ IMAP': '/ IMAP',
  '), slik at meldinger aldri merkes som lest, flyttes eller slettes.':
    '), so messages are never marked as read, moved, or deleted.',
  'bare de få matchende e-postene (avsender, emne, dato, vedleggsnavn og avkortet tekstutdrag) sendes til selskapets valgte KI-modell (Løynd / Vertex AI i EØS som standard) for å svare på spørsmålet, og e-postinnhold skrives aldri til driftsloggen.':
    'only the few matching emails (sender, subject, date, attachment names, and truncated text excerpts) are sent to the company\'s chosen AI model (Løynd / Vertex AI in the EEA by default) to answer the question, and email content is never written to operational logs.',
  'OAuth-tokens og IMAP-passord lagres kryptert (Fernet) og slettes umiddelbart når postboksen kobles fra eller selskapet lukkes.':
    'OAuth tokens and IMAP passwords are stored encrypted (Fernet) and deleted immediately when the mailbox is disconnected or the company is closed.',
  'En eier eller administrator kan under': 'An owner or administrator can, under',
  'koble til en delt selskapse-postboks via Microsoft 365 / Outlook (':
    'connect a shared company mailbox via Microsoft 365 / Outlook (',
  ') eller kryptert IMAP (port 993 eller STARTTLS på port 143). Myntos synkroniserer eller lagrer ikke e-postmeldinger eller vedlegg i databasen: ved spørsmål i KI-chat søker Myntos direkte i postboksen med ren lesetilgang og sender kun avkortede tekstutdrag fra matchende e-poster til selskapets valgte KI-modell (Løynd / Vertex AI i EØS som standard). Påloggingsdata (OAuth-tokens eller IMAP-passord) lagres Fernet-kryptert hos Myntos og slettes umiddelbart ved frakobling eller sletting av selskapet. E-postleverandøren du selv bruker (for eksempel Microsoft, Google eller domeneforhandler) behandler e-posten din etter sin egen avtale og lagringsregion.':
    ') or encrypted IMAP (port 993 or STARTTLS on port 143). Myntos does not sync or store email messages or attachments in its database: when you ask a question in AI chat, Myntos searches the mailbox directly with read-only access and sends only truncated text excerpts from matching emails to the company\'s chosen AI model (Løynd / Vertex AI in the EEA by default). Credentials (OAuth tokens or IMAP passwords) are stored Fernet-encrypted in Myntos and deleted immediately when disconnected or when the company is deleted. The email provider you use (for example Microsoft, Google, or your domain registrar) processes your email under its own agreement and storage region.',
  'Sist oppdatert 14. desember 2026.': 'Last updated 14 December 2026.',
  'Det som kan koste penger i Myntos, er en valgfri': 'What can cost money in Myntos is an optional',
  '(større KI-nivåer og tilgang til direkte PSD2-bankkobling) samt stykkpris på gjennomførte utgående bankbetalinger via PSD2. Begge deler er helt valgfritt, og ingenting i regnskapsprogrammet krever dem. For betalte planer og PSD2-betalinger gjelder dette:':
    '(larger AI tiers and access to direct PSD2 bank integration) plus per-transaction pricing for completed outgoing PSD2 bank payments. Both are completely optional, and nothing in the accounting software requires them. The following applies to paid plans and PSD2 payments:',
  'Direkte bankkobling og bankbetalinger (PSD2):':
    'Direct bank integration and bank payments (PSD2):',
  'Direkte PSD2-bankkobling via ZTL Payment krever et aktivt betalt abonnement og er ikke inkludert i gratisplanen eller i en gratis prøveperiode. Kontokobling, sanntidssaldo og automatisk kontoutskriftssynk inngår i det betalte abonnementet. Før selskapet kan opprette eller godkjenne utgående betalinger via PSD2, må selskapets eier eksplisitt godta gebyravtalen for bankbetalinger. Gjennomførte utgående PSD2-betalinger koster':
    'Direct PSD2 bank integration via ZTL Payment requires an active paid subscription and is not included on the free plan or during a free trial. Account connection, real-time balances, and automatic statement sync are included in the paid subscription. Before the company can initiate or approve outgoing PSD2 payments, a company owner must explicitly accept the bank payment fee agreement. Completed outgoing PSD2 payments cost',
  'per innenlands betaling,': 'per domestic payment,',
  'per innenlands lønnstransaksjon og': 'per domestic salary transaction, and',
  'for utenlandsbetaling (alle priser eks. mva; 25 % mva legges til på faktura). Påløpte gebyrer overføres fra måned til måned og faktureres månedlig med § 5-1-faktura (EHF/PDF) først når samlet ufakturert beløp ved månedsslutt når minst':
    'for international payments (all prices excl. VAT; 25% VAT is added on the invoice). Accrued fees roll over from month to month and are invoiced monthly via a § 5-1 invoice (EHF/PDF) only once total unbilled fees at month end reach at least',
  '100,00 kr eks. mva': 'NOK 100.00 excl. VAT',
  '. Avbrutte, avviste eller ufullførte betalinger koster 0 kr. Filbasert bankavstemming (camt.053, OCR/camt.054 og pain.001) er alltid gratis.':
    '. Cancelled, rejected, or unexecuted payments cost NOK 0. File-based bank reconciliation (camt.053, OCR/camt.054, and pain.001) is always free.',
};

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: [
    {
      pattern: /^(\d+(?:[\s\u00a0]\d{3})*(?:,\d+)?)\s*kr$/,
      replace: (_match: string, amount: string) => {
        const [whole = '', dec] = amount.trim().split(',');
        const enWhole = whole.replace(/[\s\u00a0]+/g, ',');
        return dec !== undefined ? `NOK ${enWhole}.${dec}` : `NOK ${enWhole}`;
      },
    },
  ],
};

export default bundle;
