/**
 * English translation bundle for migration, bank-pricing, and self-hosting guides:
 * `/bankpriser/`, `/kom-i-gang/*`, `/selvhosting/`, and `/ki/selvhosting/`.
 */

import type { TranslationBundle } from '../../types';
import { PUBLIC_SHARED_EXACT } from "./public_shared";
import { KR_AMOUNT_PATTERN , COMPARE_LINK_PATTERNS } from './public_helpers';

const EXACT: Record<string, string> = {
  ...PUBLIC_SHARED_EXACT,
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

  // --- /ki/selvhosting/ ---
  'Selvhosting av egen KI-modell med Myntos': 'Self-hosting your own AI model with Myntos',
  'Selvhosting av KI': 'Self-hosting AI',
  'Kjør din egen KI-modell med Myntos': 'Run your own AI model with Myntos',
  'Koble «Medium» og «Smart» til egen maskinvare eller egen Løynd-nøkkel til 0 kr hos Myntos. Myntos snakker med enhver OpenAI-kompatibel HTTPS-adresse.':
    'Connect "Medium" and "Smart" to your own hardware or your own Løynd key for NOK 0 at Myntos. Myntos talks to any OpenAI-compatible HTTPS endpoint.',
  'Åpne Utviklerinnstillinger': 'Open Developer settings',
  'Logg inn og koble til': 'Sign in and connect',
  'Løynd on-prem (ferdig selvhosting) ↗': 'Løynd On-Prem (turnkey self-hosting) ↗',
  'Raskeste vei': 'Fastest path',
  'Løynd on-prem eller egen Løynd-nøkkel': 'Løynd On-Prem or your own Løynd key',
  'Vil du ha privat KI på dedikerte maskiner i Norge uten å drifte GPU-drivere og TLS selv?':
    'Want private AI on dedicated servers in Norway without managing GPU drivers and TLS yourself?',
  'Løynd on-prem': 'Løynd On-Prem',
  'er laget av samme team som Myntos og fungerer rett ut av boksen.':
    'is built by the same team as Myntos and works right out of the box.',
  'Les om Løynd on-prem ↗': 'Read about Løynd On-Prem ↗',
  'Om innebygd KI i Myntos': 'About built-in AI in Myntos',
  'Har du allerede en nøkkel fra': 'Already have a key from',
  'i selskapsmenyen.': 'in the company menu.',
  'Velg hurtigvalget': 'Select the preset',
  'fylles ut selv).': 'are filled in automatically).',
  'Lim inn': 'Paste',
  ', trykk': ', click',
  'og lagre.': 'and save.',
  'Krav og maskinvare': 'Requirements & hardware',
  'Hva trenger du for å kjøre selv?': 'What do you need to run it yourself?',
  'Myntos kaller vanlig': 'Myntos calls standard',
  'over offentlig': 'over public',
  'med Bearer-nøkkel. Har modellen vision-støtte leser den bilder direkte; tekstmodeller faller automatisk tilbake til innebygd Løynd-OCR i Norge.':
    'with a Bearer token. If your model supports vision it reads images directly; text-only models automatically fall back to built-in Løynd OCR in Norway.',
  'Nivå i Myntos': 'Level in Myntos',
  'Brukes til': 'Used for',
  'Anbefalte modeller': 'Recommended models',
  'Typisk GPU-minne (VRAM)': 'Typical GPU memory (VRAM)',
  'Bilagsforslag, fakturalinjer, rask KI-chat': 'Voucher suggestions, invoice lines, fast AI chat',
  'Qwen 2.5 14B, Mistral Small 24B, Gemma 3 12B/27B':
    'Qwen 2.5 14B, Mistral Small 24B, or Gemma 3 12B/27B',
  '12–24 GB VRAM (RTX 3090 / 4090 / Mac Studio)': '12–24 GB VRAM (RTX 3090, 4090, or Mac Studio)',
  'Vanskelige bilag, «Dyp KI-analyse», «KI-revisor»':
    'Complex receipts, "Deep AI analysis", "AI auditor"',
  'Qwen 3 32B (tenkende), DeepSeek-R1 Distill 32B, GPT-OSS':
    'Qwen 3 32B (reasoning), DeepSeek-R1 Distill 32B, GPT-OSS',
  '24–48+ GB VRAM (eller leid EU-GPU)': '24–48+ GB VRAM (or a rented EU GPU)',
  'En modell holder:': 'One model is enough:',
  'Bruk samme modellnavn i Medium og Smart, eller la Smart stå tom.':
    'Use the same model name for Medium and Smart, or leave Smart blank.',
  'Kontekstvindu:': 'Context window:',
  'Sett minst': 'Set at least',
  'tokens (gjerne': 'tokens (preferably',
  ') for lange bilag og dype analyser.': ') for long documents and deep analyses.',
  'Alltid HTTPS og API-nøkkel:': 'Always HTTPS and an API key:',
  Ukryptert: 'Unencrypted',
  'og lokale adresser som': 'and local addresses such as',
  'blokkeres av sikkerhetshensyn.': 'are blocked for security reasons.',
  'Oppsett steg for steg': 'Step-by-step setup',
  'Velg hvordan du vil kjøre modellen': 'Choose how to run the model',
  'Velg selvhostingsmetode': 'Choose self-hosting method',
  'Ollama + Caddy': 'Ollama & Caddy',
  'vLLM i Docker': 'vLLM in Docker',
  'Bak brannmur / Tunnel': 'Behind firewall / Tunnel',
  'Hurtigoppsett (JSON)': 'Quick setup (JSON)',
  'Enklest å komme i gang:': 'Easiest way to start:',
  'Ollama snakker OpenAI-formatet rett ut av boksen, og Caddy legger på automatisk HTTPS og Bearer-nøkkel på 5 linjer.':
    'Ollama speaks the OpenAI format out of the box, and Caddy adds automatic HTTPS and Bearer-key auth in 5 lines.',
  '1. Installer Ollama og last ned modeller': '1. Install Ollama and download models',
  '2. Legg HTTPS og API-nøkkel foran med Caddy': '2. Put HTTPS and an API key in front with Caddy',
  'Pek domenet ditt på serveren, legg dette i': 'Point your domain to the server, add this to',
  'og hold Ollama bundet til': 'and keep Ollama bound to',
  '(lag sterk nøkkel med': '(generate a strong key with',
  '3. Koble til i Myntos': '3. Connect in Myntos',
  ', velg': ', select',
  'og legg inn': 'and enter',
  ', nøkkelen din,': ', your key,',
  '. Trykk': '. Click',
  'Høy ytelse for flere brukere:': 'High throughput for multiple users:',
  'vLLM er samme motor som Løynd bruker. Med': 'vLLM is the same engine Løynd uses. With',
  'gjenbrukes bilagsteksten i minnet ved oppfølgingsspørsmål.':
    ', document text is reused in memory for follow-up questions.',
  'Legg Caddy, Nginx eller Traefik med HTTPS foran':
    'Place Caddy, Nginx, or Traefik with HTTPS in front of',
  ', og bruk': ', and use',
  'som modellnavn. Med to containere krysser du av for':
    'as the model name. With two containers, tick',
  '«Bruk egne adresser eller nøkler for Medium og Smart»':
    '"Use separate URLs or keys for Medium and Smart"',
  'for egen URL per modell.': 'to configure a separate URL per model.',
  'GPU på kontoret uten fast IP eller åpne porter:':
    'Office GPU without a static IP or open ports:',
  Bruk: 'Use',
  'Cloudflare Tunnel': 'Cloudflare Tunnels',
  'Tailscale Funnel': "Tailscale's Funnel",
  'for offentlig': 'for a public',
  '-adresse uten endringer i ruteren.': 'address without changing your router.',
  'Beskytt alltid tunnelen med Bearer API-nøkkel i Caddy/vLLM eller':
    'Always protect the tunnel with a Bearer API key in Caddy/vLLM or',
  'Cloudflare Access Service Token': 'a Cloudflare Access service token',
  'Med Cloudflare Access legger du': 'With Cloudflare Access, add',
  'som JSON under': 'as JSON under',
  'Avanserte innstillinger → Ekstra HTTP-headere': 'Advanced settings → Extra HTTP headers',
  '(lagres kryptert).': '(stored encrypted).',
  'Du kan også peke Myntos på en annen OpenAI-kompatibel leverandør (Mistral, Scaleway, OpenRouter m.fl.). Selskapet har da selv ansvar for databehandleravtale og eventuelle overføringer utenfor EØS.':
    'You can also point Myntos to another OpenAI-compatible provider (Mistral, Scaleway, OpenRouter, etc.). Your company is then responsible for the data processing agreement and any transfers outside the EEA.',
  Under: 'From',
  'Avanserte innstillinger → Hurtigoppsett med JSON': 'Advanced settings → Quick setup with JSON',
  'kan du lime inn hele oppsettet i ett steg:': ', you can paste the whole setup in one step:',
  'Kopier eksempel-JSON': 'Copy example JSON',
  'Gå til Utviklerinnstillinger': 'Go to Developer settings',
  'Personvern og feilsøking': 'Privacy & troubleshooting',
  'Bilder, data og vanlige feilmeldinger': 'Images, data, and common error messages',
  'Bilder og kvitteringer:': 'Images and receipts:',
  'Digitale PDF-er leses lokalt i Myntos. Bilder sendes først til din egen modell hvis den støtter vision; tekstmodeller faller automatisk tilbake til innebygd Løynd-OCR i Norge (med mindre «Lite» også er overstyrt).':
    'Digital PDFs are read locally in Myntos. Images are sent to your own model first if it supports vision; text-only models automatically fall back to built-in Løynd OCR in Norway (unless "Lite" is also overridden).',
  'Hva som sendes:': 'What is sent:',
  'Bilagstekst, offentlig Brreg-info, spørsmål i KI-chat og sammendrag ved analyse. Beløp leses alltid av Myntos selv, og du godkjenner alt før bokføring.':
    'Document text, public Brønnøysund registry info, AI chat questions, and analysis summaries. Amounts are always read by Myntos itself, and you approve everything before posting.',
  '«Lite»-nivået:': 'The "Lite" level:',
  'Kjører på innebygd Løynd i Norge som standard. Fyll ut':
    'Runs on built-in Løynd in Norway by default. Fill in',
  'under Avanserte innstillinger om absolutt alt skal til din egen server.':
    'under Advanced settings if you want absolutely everything sent to your own server.',
  'Vanlige feilmeldinger ved «Test tilkobling»': 'Common error messages from "Test connection"',
  Feilmelding: 'Error message',
  'Vanlig årsak og løsning': 'Common cause and fix',
  'HTTP 401 / 403': 'HTTP 401 / 403 (Unauthorised)',
  'API-nøkkelen stemmer ikke eller mangler tilgang til modellen.':
    'The API key is invalid or lacks access to the model.',
  'HTTP 404': 'HTTP 404 (Not Found)',
  'Feil modellnavn (sjekk med': 'Wrong model name (check with',
  ') eller feil sti i URL-en.': ') or wrong path in the URL.',
  'HTTP 400': 'HTTP 400 (Bad Request)',
  'Enkelte tenkende modeller godtar ikke': 'Some reasoning models do not accept',
  '. Legg inn': '. Add',
  'i Ekstra JSON under Avanserte innstillinger.': 'to Extra JSON under Advanced settings.',
  'Blokkert (privat/lokal adresse)': 'Blocked (private/local address)',
  'Adressen peker på': 'The address points to',
  'eller LAN-IP. Legg HTTPS med offentlig domene eller Cloudflare Tunnel foran.':
    'or a LAN IP. Put HTTPS with a public domain or Cloudflare Tunnel in front.',
  'Fikk ikke svar innen tidsfristen': 'Timed out waiting for a response',
  'Kald lasting til GPU ved første kall. Prøv testen en gang til, eller øk tidsgrensen under Avanserte innstillinger.':
    'Cold-loading the model onto the GPU on the first call. Run the test again, or increase the timeout under Advanced settings.',
  'Eksempel-JSON er kopiert.': 'Example JSON copied.',
  'Marker teksten i boksen over for å kopiere den.': 'Select the text in the box above to copy it.',

  // --- PSD2 pay-per-payment pricing & paid-tier requirements (/bankpriser/, /planer/, /priser/) ---
  'I Myntos kan du enten avstemme gratis med kontoutskrift (camt.053) og betalingsfil (pain.001) uten å betale bankens API-pakke, eller aktivere direkte PSD2-bankkobling via ZTL Payment (krever aktivt betalt abonnement, ikke prøveperiode; støtter 90 norske banker). Gjennomførte utgående PSD2-betalinger koster 2,50 kr innenlands, 5,00 kr per innenlands lønnstransaksjon og 0 kr for utland (eks. mva, fakturert månedlig når samlet beløp når 100 kr). Flere banker krever likevel egen bedriftspakke i nettbanken før PSD2-samtykke kan aktiveres, så kontroller vilkårene hos banken din.':
    'In Myntos you can either reconcile for free using bank statements (camt.053) and payment files (pain.001) without paying the bank\'s API package, or enable direct PSD2 bank integration via ZTL Payment (requires an active paid subscription, not a free trial; supports 90 Norwegian banks). Executed outgoing PSD2 payments cost NOK 2.50 domestic, NOK 5.00 per domestic salary transaction, and NOK 0 international (excl. VAT, invoiced monthly once accrued fees reach NOK 100). Several banks still require a business online-banking package before PSD2 consent can be activated, so check your bank\'s terms.',
  'Direkte PSD2-bankkobling (90 norske banker; utgående betaling 2,50 kr, lønn 5,00 kr, utland 0 kr eks. mva)':
    'Direct PSD2 bank connection (90 Norwegian banks; outgoing payment NOK 2.50, payroll NOK 5.00, international NOK 0 excl. VAT)',
  'Fakturaer for KI-plan og bankbetalinger': 'Invoices for AI plan and bank payments',
  'Hele kjerneregnskapet, alle offentlige innleveringer, sending og mottak av EHF over Peppol, filbasert bankavstemming (camt.053, OCR og pain.001), KI-chat, bilagslesing, Analyse, KI-revisor og fullt API virker til 0 kr på nivået «Lite» i Norge. Direkte PSD2-bankkobling krever et aktivt betalt abonnement (ikke gratisplan eller prøveperiode). Utgående PSD2-betalinger koster 2,50 kr innenlands, 5,00 kr per innenlands lønnstransaksjon og 0 kr for utland (eks. mva), og faktureres månedlig først når samlet påløpt beløp når 100 kr.':
    'Core accounting, all government filings, sending and receiving EHF over Peppol, file-based bank reconciliation (camt.053, OCR, and pain.001), AI chat, receipt reading, Analysis, AI auditor, and full API work for NOK 0 on the "Lite" tier in Norway. Direct PSD2 bank integration requires an active paid subscription (not the free plan or a free trial). Outgoing PSD2 payments cost NOK 2.50 domestic, NOK 5.00 per domestic salary transaction, and NOK 0 international (excl. VAT), invoiced monthly only once accrued fees reach NOK 100.',
  'KI-planer og eventuelle påløpte PSD2-betalingsgebyrer (fra 100 kr eks. mva) faktureres månedlig fra Lindeman Technologies AS etter bokføringsforskriften § 5-1, som e-faktura (EHF) når selskapet kan motta EHF og som PDF på e-post.':
    'AI plans and any accrued PSD2 payment fees (from NOK 100 excl. VAT) are invoiced monthly by Lindeman Technologies AS under Norwegian Bookkeeping Regulation § 5-1, delivered as EHF e-invoice where supported and as PDF by email.',
  'til 0 kr. Et aktivt betalt abonnement gir større åpne modeller i Norge og EU («Medium» og «Smart»), lukket toppmodell «Ultra» i EU på':
    'for NOK 0. An active paid subscription unlocks larger open models in Norway and the EU ("Medium" and "Smart"), closed frontier model "Ultra" in the EU on',
  ', samt direkte PSD2-bankkobling via ZTL Payment (ikke inkludert i prøveperiode; utgående PSD2-betalinger koster 2,50 kr innenlands, 5,00 kr per innenlands lønnstransaksjon og 0 kr utland eks. mva, fakturert månedlig når samlet beløp når 100 kr), uten modelltrening eller bindingstid.':
    ', as well as direct PSD2 bank integration via ZTL Payment (not included in free trials; outgoing PSD2 payments cost NOK 2.50 domestic, NOK 5.00 per domestic salary transaction, and NOK 0 international excl. VAT, invoiced monthly once accrued fees reach NOK 100), with no model training and no lock-in.',
  'Regnskapsprogrammet koster 0 kr, for alltid. Ikke som kampanje, ikke som prøveperiode og ikke opp til et visst antall bilag eller EHF. Filbasert bankavstemming (camt.053, OCR/camt.054 og pain.001), sending og mottak av EHF over Peppol og KI på nivået «Lite» er også 0 kr for alltid. Det du kan betale for, er en valgfri betalt plan fra 49 kr i måneden eks. mva for større KI-modeller og direkte PSD2-bankkobling (som krever et aktivt betalt abonnement, med 2,50 kr per innenlands betaling, 5,00 kr per innenlands lønnstransaksjon og 0 kr for utenlandsbetaling eks. mva, fakturert månedlig når påløpt beløp når 100 kr).':
    'The accounting software costs NOK 0, forever. Not a promotion, not a trial, and not capped at a number of vouchers or EHF invoices. File-based bank reconciliation (camt.053, OCR/camt.054, and pain.001), sending and receiving EHF over Peppol, and AI on the "Lite" tier are also NOK 0 forever. What you can choose to pay for is an optional paid plan starting at NOK 49/month excl. VAT for larger AI models and direct PSD2 bank integration (which requires an active paid subscription, with NOK 2.50 per domestic payment, NOK 5.00 per domestic salary transaction, and NOK 0 for international payments excl. VAT, invoiced monthly once accrued fees reach NOK 100).',
  'Kommer det en pris på regnskapet senere?': 'Will accounting start costing money later?',
  'Nei. Føring, faktura, lønn og a-melding, mva-melding, skattemelding, RF-1086, årsregnskap og resten av regnskapsprogrammet er gratis, og det skal det alltid være. Et regnskapsprogram som blir dyrt når du først har flyttet inn, er nettopp det Myntos er laget som et svar på. Du kan dessuten alltid ta med deg hele regnskapet ut samme dag: SAF-T-eksport og PDF-arkiv er lovkrav, ikke en funksjon vi kan låse.':
    'No. Bookkeeping, invoicing, payroll and A-melding, VAT returns, tax returns, RF-1086, annual accounts, and the rest of the accounting program are free and will stay free. Accounting software that gets expensive once you are locked in is precisely what Myntos was built in response to. Besides, you can always take your entire set of books out the same day: SAF-T export and PDF archives are legal requirements, not features we could lock away.',
  'Hva koster utgående bankbetalinger via PSD2?': 'What do outgoing PSD2 bank payments cost?',
  'Direkte PSD2-bankkobling krever et aktivt betalt abonnement (ikke gratisplan eller prøveperiode). Selve kontokoblingen og automatisk transaksjonssynk inngår i abonnementet. For gjennomførte utgående bankbetalinger via PSD2 betaler du 2,50 kr per innenlands betaling, 5,00 kr per innenlands lønnstransaksjon og 0 kr for utenlandsbetaling (eks. mva), etter at selskapets eier har godtatt gebyravtalen. Påløpte gebyrer samles opp og faktureres månedlig først når totalen når 100 kr eks. mva. Avbrutte eller avviste betalinger koster 0 kr.':
    'Direct PSD2 bank integration requires an active paid subscription (not the free plan or a free trial). Connecting accounts and automatic transaction sync are included in the subscription. For completed outgoing PSD2 bank payments you pay NOK 2.50 per domestic payment, NOK 5.00 per domestic salary transaction, and NOK 0 for international payments (excl. VAT), once a company owner has accepted the fee agreement. Accrued fees roll over and are invoiced monthly only once the total reaches NOK 100 excl. VAT. Cancelled or rejected payments cost NOK 0.',
  'Det finnes ingen hake i prisen. Kjerneregnskapet, faktura med 0 kr B2B EHF, direkte nettbutikk- og kassasystemkoblinger, lønn, alle innleveringer og filbasert bankavstemming (camt.053, OCR og pain.001) er 0 kr for alltid, mens direkte PSD2-bankkobling krever et aktivt betalt abonnement (ikke prøveperiode) og koster 2,50 kr per innenlands betaling, 5,00 kr per innenlands lønnstransaksjon og 0 kr for utland (eks. mva, fakturert månedlig ved 100 kr). Privat B2C eFaktura og AvtaleGiro er planlagt tidlig i 2027, og fysisk brevpost i løpet av 2027.':
    'There is no pricing catch. Core accounting, invoicing with NOK 0 B2B EHF, direct webshop and POS connectors, payroll, all statutory filings, and file-based bank reconciliation (camt.053, OCR, and pain.001) are NOK 0 forever, while direct PSD2 bank integration requires an active paid subscription (not a free trial) and costs NOK 2.50 per domestic payment, NOK 5.00 per domestic salary transaction, and NOK 0 international (excl. VAT, invoiced monthly at NOK 100). Consumer B2C eFaktura and AvtaleGiro are planned for early 2027, and physical postal mail in 2027.',
  'Betalt abonnement gir tilgang til automatisk bankintegrasjon (PSD2).':
    'Your paid subscription includes live bank integration (PSD2).',

};

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: [
    ...COMPARE_LINK_PATTERNS,KR_AMOUNT_PATTERN],
};

export default bundle;
