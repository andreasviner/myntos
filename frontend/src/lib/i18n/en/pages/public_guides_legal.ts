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
  'Programvaren integrerer mot tjenester som driftes av andre (Skatteetaten, Altinn, Digdir/Maskinporten, skyleverandører). Prosjektet har verken kontroll over eller ansvar for disse tjenestene, deres tilgjengelighet eller endringer i deres API-er og vilkår.':
    'The software integrates with services operated by third parties (Skatteetaten, Altinn, Digdir/Maskinporten, cloud providers). The project has neither control over nor responsibility for these services, their availability, or changes to their APIs and terms.',
  '6. Lisens': '6. License',
  'Kildekoden er offentlig og lisensiert under': 'The source code is publicly available and licensed under',
  ': du kan lese, kjøre, endre og drifte den selv, men ikke tilby Myntos til andre som en driftet tjeneste. Lisensen har sin egen ansvarsfraskrivelse og ansvarsbegrensning (avsnittet «No Liability»). Ved motstrid om selve koden går lisensteksten foran.':
    ': you may read, run, modify, and self-host it, but not offer Myntos to others as a hosted service. The license has its own disclaimer of warranty and limitation of liability (the "No Liability" section). In the event of conflict regarding the code itself, the license text prevails.',

  // ===========================================================================
  // /bankpriser/: Business bank pricing
  // ===========================================================================
  'Bankpriser for bedrift: nettbank og regnskapsintegrasjon | Myntos':
    'Business bank pricing: online banking and accounting integration | Myntos',
  Bankpriser: 'Bank pricing',
  'Hva koster det å drive bedriftskonto i Norge, og hva koster det å koble kontoen til et regnskapsprogram? Tallene under er hentet fra bankenes egne prislister, med kilde og dato på hver rad.':
    'What does it cost to run a business bank account in Norway, and what does it cost to connect it to an accounting program? The figures below are taken from each bank\'s own price list, with source and date on every row.',
  'Om prisdataene': 'About the pricing data',
  'Kontroller prisen hos banken før du bestemmer deg.': 'Verify the price with the bank before deciding.',
  'Prislister endres uten forvarsel, priser forhandles individuelt, og tall kan være feil lest. Myntos har ingen avtale med noen av bankene. Alle beløp er sist kontrollert 1. august 2026. Følg lenken i':
    'Price lists change without notice, prices are negotiated individually, and figures may be misread. Myntos has no agreement with any of the banks. All amounts were last verified on 1 August 2026. Follow the link in the',
  Prisside: 'Price list',
  '-kolonnen og etterprøv selv.': ' column and verify for yourself.',
  'Sortert etter månedspris med regnskapsintegrasjon. Månedsprisene gjelder':
    'Sorted by monthly price with accounting integration. Monthly prices apply to',
  'en bruker': 'one user',
  ', og kolonnen «Nettbank + API» er totalprisen for nettbank':
    ', and the "Online banking + API" column is the total price for online banking',
  'integrasjon, ikke et påslag. Priser er eks. mva. der banken oppgir det.':
    'integration, not an add-on fee. Prices are excl. VAT where stated by the bank.',
  'Nettbank only': 'Online banking only',
  'Nettbank + API': 'Online banking + API',
  Oppstart: 'Setup',
  'Skjulte gebyrer': 'Hidden fees',
  '/mnd': '/mo',
  'pakken Enkel, 0 kr for lag/foreninger': 'Enkel package; NOK 0 for clubs/associations',
  'pakken Standard, integrasjon inkludert': 'Standard package, integration included',
  engangs: 'one-time',
  'etablering av nettbank': 'online banking setup',
  Middels: 'Medium',
  'Hva ligger utenfor': 'What is excluded',
  'Lav pakkepris, men hver betaling koster 3 kr i Enkel og Standard. Halv transaksjonspris krever pakken Komplett til 249 kr/mnd. Manuelle tjenester ligger på 500–5 000 kr.':
    'Low package price, but each payment costs NOK 3 on Enkel and Standard. Halving the transaction fee requires the Komplett package at NOK 249/mo. Manual services cost NOK 500–5,000.',
  'Betaling (med/uten melding, KID, lønn): 3 kr, og 1,50 kr i Komplett':
    'Payment (with/without message, KID, payroll): NOK 3, or NOK 1.50 on Komplett',
  'Pakken Komplett: 249 kr/mnd': 'Komplett package: NOK 249/mo',
  'Betaling til utlandet: 50 kr': 'International payment: NOK 50',
  'Bedriftskort: 300 kr i årsgebyr + 2,50 kr per transaksjon':
    'Business card: NOK 300 annual fee + NOK 2.50 per transaction',
  'Kontobekreftelse: 500 kr. Manuelle tjenester: 500–5 000 kr':
    'Account confirmation: NOK 500. Manual services: NOK 500–5,000',
  'Støtter KID/OCR-innbetaling': 'Supports KID/OCR incoming payments',
  'selve abonnementet, første bruker, men se pakkeprisene under: 69 kr/mnd er det reelle gulvet i drift':
    'base subscription for first user, but see the package prices below: NOK 69/mo is the real operating floor',
  'integrert med økonomisystem': 'integrated with accounting system',
  'med BankID': 'with BankID',
  'Abonnementet er 0 kr, men det er ikke det samme som gratis bank: uten pakken Banktjenester til 69 kr/mnd betaler du stykkpris per betaling og årsavgift på bedriftskortet. Resten av kostnaden ligger også i stykkpris: per bruker, per varsling, per utenlandskonto og per fullmaktsavtale.':
    'The base subscription is NOK 0, which is not the same as free banking: without the Banktjenester package at NOK 69/mo you pay per payment and an annual fee on the business card. The rest of the cost is also itemised: per user, per notification, per foreign account, and per power-of-attorney agreement.',
  'Banktjenester (pakke for nye ENK og AS): 69 kr/mnd, dekker tre nettbankbrukere, 30 KID-utbetalinger og 30 lønnsutbetalinger per mnd, samt årsavgift på bedriftskort Visa Business':
    'Banktjenester (package for new ENK and AS): NOK 69/mo, covering three online banking users, 30 KID payments and 30 payroll disbursements per month, plus the annual fee on a Visa Business card',
  'Bank og regnskap i ett: 149 kr/mnd, altså 69 kr Banktjenester + 80 kr DNB Regnskap Mini (valgfritt), der Regnskap Mini inkluderer integrasjon med nettbank':
    'Bank and accounting in one: NOK 149/mo (NOK 69 Banktjenester + NOK 80 optional DNB Regnskap Mini, where Regnskap Mini includes online banking integration)',
  'Ekstra bruker: 40–45 kr/mnd': 'Additional user: NOK 40–45/mo',
  'Kodebrikke uten BankID: 200 kr per bruker': 'Security token without BankID: NOK 200 per user',
  'Kontoinformasjon fra utenlandsk bank: 50 kr/konto/mnd':
    'Account information from a foreign bank: NOK 50/account/mo',
  'Fullmaktsavtale: 100 kr per selskap/mnd': 'Power-of-attorney agreement: NOK 100 per company/mo',
  'Saldovarsling: 2 kr (SMS) / 4 kr (e-post)': 'Balance alerts: NOK 2 (SMS) / NOK 4 (email)',
  basis: 'basic tier',
  'med regnskapsintegrasjon': 'with accounting integration',
  'bestilling/endring av nettbank m/integrasjon': 'ordering/modifying online banking with integration',
  Lav: 'Low',
  'Blant de laveste publiserte månedsprisene for integrasjon (og lavest blant SpareBank 1-bankene), uten kompliserte pakkestrukturer. API-tilgang ligger inne i brukerprisen, og nystartede selskaper får nettbank gratis i 12 måneder, men oppstart koster 750 kr.':
    'Among the lowest published monthly prices for integration (and lowest among the SpareBank 1 banks), without complicated package tiers. API access is included in the user fee, and newly started companies get online banking free for 12 months, though setup costs NOK 750.',
  'Ekstra bruker: 40 kr/mnd (integrasjonsbruker/API-tilgang inkludert)':
    'Additional user: NOK 40/mo (integration user/API access included)',
  'Ekstra selskap i konsernnettbank: 90 kr/mnd': 'Additional company in group online banking: NOK 90/mo',
  'Avtale tilknyttet regnskapskontor: 130 kr/mnd': 'Agreement linked to accounting firm: NOK 130/mo',
  'Nystartet AS: nettbank gratis i 12 mnd': 'Newly started AS: online banking free for 12 months',
  '99 kr per selskap + 40 kr bruker + 25 kr konto': 'NOK 99 per company + NOK 40 user + NOK 25 account',
  '+ 100 kr Corporate Access Lite (inntil 3 konti)': '+ NOK 100 Corporate Access Lite (up to 3 accounts)',
  'etablering per bedrift': 'setup per business',
  Høy: 'High',
  'Ingen enkelt månedspris finnes. Prisen stables av abonnement per selskap, per bruker og per konto. Hver ny konto og hver ny ansatt øker den faste kostnaden. Corporate Access Account Reporting koster 2 500 kr å etablere.':
    'There is no single monthly price. Charges stack per company, per user, and per account. Every new account and every new employee increases the fixed cost. Corporate Access Account Reporting costs NOK 2,500 to set up.',
  'Abonnement per selskap: 99 kr/mnd': 'Subscription per company: NOK 99/mo',
  'Abonnement per bruker: 40 kr/mnd': 'Subscription per user: NOK 40/mo',
  'Abonnement per konto: 25 kr/mnd': 'Subscription per account: NOK 25/mo',
  'Corporate Access Lite (inntil 3 konti): 100 kr/mnd': 'Corporate Access Lite (up to 3 accounts): NOK 100/mo',
  'Corporate Access Account Reporting: 2 500 kr etablering + 75 kr/konto/mnd':
    'Corporate Access Account Reporting: NOK 2,500 setup + NOK 75/account/mo',
  'AS m.fl.; 25 kr for FLI / næringskode 94': 'AS etc.; NOK 25 for associations / NACE code 94',
  '75 kr nettbank + 200 kr direkte bankintegrasjon':
    'NOK 75 online banking + NOK 200 direct bank integration',
  'etablering av bankintegrasjon (nettbank 0 kr)': 'bank integration setup (online banking NOK 0)',
  'Kort og fullstendig publisert prisliste med to brukere inkludert og ingen etableringsgebyr på nettbank. Hovedkostnaden utenfor månedsprisen er engangsgebyret på integrasjonen.':
    'Short, complete published price list with two users included and no setup fee for online banking. The main cost outside the monthly fee is the one-time integration setup fee.',
  'Etablering nettbank: 0 kr (to brukere inkludert)': 'Online banking setup: NOK 0 (two users included)',
  'Ekstra bruker: 50 kr i opprettelse, 0 kr/mnd': 'Additional user: NOK 50 setup, NOK 0/mo',
  'Betaling med KID: 2 kr. Uten KID: 3 kr (4 kr via integrasjon)':
    'Payment with KID: NOK 2. Without KID: NOK 3 (NOK 4 via integration)',
  'OCR-giro: 500 kr etablering + 80 kr/mnd per avtale':
    'OCR-giro: NOK 500 setup + NOK 80/mo per agreement',
  'Mobilbank: 50 kr etablering, 0 kr/mnd': 'Mobile banking: NOK 50 setup, NOK 0/mo',
  'en bruker inkludert': 'one user included',
  'integrasjon mot økonomisystem': 'accounting system integration',
  'både nettbank og integrasjon': 'both online banking and integration',
  'Gratis nettbank og gratis etablering. Integrasjonsprisen er ett enkelt tall, og de eneste påslagene er ekstra brukere og transaksjonsgebyr.':
    'Free online banking and free setup. The integration fee is a single flat figure, and the only extras are additional users and transaction fees.',
  'Ekstra bruker: 50 kr/mnd': 'Additional user: NOK 50/mo',
  'Tilknytning annen nettbank: 90 kr per bedrift': 'Linking another online bank: NOK 90 per business',
  'Etablering av integrasjon: 0 kr': 'Integration setup: NOK 0',
  'Kontoholdsgebyr: 500 kr/år, men bare for konti uten transaksjoner foregående kalenderår og innskudd under 10 000 kr, altså ikke for en bedrift i drift':
    'Account maintenance fee: NOK 500/yr, but only for accounts with zero transactions in the prior calendar year and a balance under NOK 10,000, so not applicable to an active business',
  'uten filoverføring': 'without file transfer',
  'med filoverføring': 'with file transfer',
  'tilkobling av økonomisystem': 'connecting accounting system',
  'Integrasjon koster 2,5 × nettbankprisen, og krever oppsettet «med filoverføring». Tilleggsavtaler er gratis, men ekstra brukere og regnskapsbrukere prises hver for seg.':
    'Integration costs 2.5× the online banking price and requires the "with file transfer" setup. Additional agreements are free, but extra users and accounting users are priced separately.',
  'Ekstra bruker utover en administrator: 40 kr/mnd':
    'Additional user beyond one administrator: NOK 40/mo',
  'Tilknytning av tilleggsavtaler: 0 kr etablering': 'Linking additional agreements: NOK 0 setup',
  'SpareBank 1 Regnskap, ekstra bruker: 99 kr/mnd': 'SpareBank 1 Regnskap, additional user: NOK 99/mo',
  'Lag/foreninger: 0 kr for hovedavtale med filoverføring':
    'Clubs/associations: NOK 0 for main agreement with file transfer',
  'tidl. SpareBank 1 SR-Bank': 'formerly SpareBank 1 SR-Bank',
  'Basis; 0 kr for enkeltpersonforetak': 'Basis; NOK 0 for sole proprietorships (ENK)',
  Integrert: 'Integrert tier',
  'etablering Integrert (Basis 0 kr)': 'Integrert setup (Basis NOK 0)',
  'Tydelige trinn, men integrasjon koster tre ganger Basis, brukerprisen er 50 kr og transaksjonene prises fra 2 til 16 kr avhengig av tjeneste. Filmottak via SFTP koster 5 000 kr å etablere.':
    'Clear tiers, but integration costs three times Basis, additional users cost NOK 50, and transactions are priced from NOK 2 to NOK 16 depending on the service. SFTP file reception costs NOK 5,000 to set up.',
  'Klient-/datteravtale: 60 kr/mnd': 'Client/subsidiary agreement: NOK 60/mo',
  'SFTP-mottak: 5 000 kr etablering': 'SFTP reception: NOK 5,000 setup',
  'Transaksjoner: 2–16 kr avhengig av tjeneste': 'Transactions: NOK 2–16 depending on service',
  'SpareBank 1 Regnskap: 145 / 299 / 499 kr/mnd': 'SpareBank 1 Regnskap: NOK 145 / 299 / 499/mo',
  'en bruker; 100 kr for lag/foreninger og landbrukskunder':
    'one user; NOK 100 for clubs/associations and agricultural customers',
  'med filutveksling': 'with file exchange',
  'nettbank med filutveksling (uten: 0 kr)': 'online banking with file exchange (without: NOK 0)',
  'Høyeste nettbankpris blant de rene norske sparebankene, og filutveksling koster 1 500 kr å etablere pluss 5 kr per transaksjon. CREMUL-varianten koster 2 000 kr og 350 kr/mnd.':
    'Highest online banking price among standalone Norwegian savings banks, and file exchange costs NOK 1,500 to set up plus NOK 5 per transaction. The CREMUL option costs NOK 2,000 setup and NOK 350/mo.',
  'Ekstra bruker: 40 kr/mnd + 50 kr i opprettelse': 'Additional user: NOK 40/mo + NOK 50 setup',
  'Filinnsending/-uthenting: 5 kr per transaksjon': 'File submission/retrieval: NOK 5 per transaction',
  'CREMUL via Evry: 2 000 kr etablering + 350 kr/mnd': 'CREMUL via Evry: NOK 2,000 setup + NOK 350/mo',
  'Overgang fra uten til med filutveksling: 1 500 kr':
    'Upgrading from without to with file exchange: NOK 1,500',
  'Betaling med KID: 2,25 kr': 'Payment with KID: NOK 2.25',
  'Sparebanken Norge (Sør)': 'Sparebanken Norge (South)',
  'tidl. Sparebanken Sør, fusjonert med Sparebanken Vest 2025':
    'formerly Sparebanken Sør, merged with Sparebanken Vest in 2025',
  'basis kundeforhold; Nettbedrift i seg selv 0 kr':
    'basic customer relationship; Nettbedrift itself is NOK 0',
  '95 kr basis + 350 kr regnskapsintegrasjon/filtjenester':
    'NOK 95 base + NOK 350 accounting integration/file services',
  'SFTP-oppsett hos TietoEVRY: 10 000 kr': 'SFTP setup with TietoEVRY: NOK 10,000',
  'Nettbedrift er annonsert til 0 kr, men forutsetter «basis kundeforhold» til 95 kr/mnd, en obligatorisk kostnad som ikke framgår av nettbankprisen. Betaling med melding koster 5,50 kr.':
    'Nettbedrift is advertised at NOK 0, but requires a "basic customer relationship" at NOK 95/mo, a mandatory fee not shown in the online banking price. Payment with a message costs NOK 5.50.',
  'Basis kundeforhold (obligatorisk): 95 kr/mnd': 'Basic customer relationship (mandatory): NOK 95/mo',
  'Ekstra bruker: 50 kr': 'Additional user: NOK 50',
  'Underavtale: 100 kr/mnd uten integrasjon, 150 kr/mnd med':
    'Sub-agreement: NOK 100/mo without integration, NOK 150/mo with',
  'SFTP-kommunikasjon: 10 000 kr etablering': 'SFTP communication: NOK 10,000 setup',
  'Betaling med KID: 1,75 kr. Med melding: 5,50 kr. Lønn: 2 kr':
    'Payment with KID: NOK 1.75. With message: NOK 5.50. Payroll: NOK 2',
  'Nettbedrift, en bruker inkludert': 'Nettbedrift, one user included',
  'Nettbedrift + filtjenester, faktureres samlet': 'Nettbedrift + file services, billed together',
  'etablering av filtjenester (Nettbedrift 0 kr)': 'file services setup (Nettbedrift NOK 0)',
  'Filtjenester dobler månedsprisen til 500 kr. sFTP og filkommunikasjon har ingen publisert pris i det hele tatt, så du må kontakte Cash Management for tilbud.':
    'File services double the monthly fee to NOK 500. sFTP and file communication have no published price at all, so you have to contact Cash Management for a quote.',
  'Ekstra bruker: 40 kr/mnd': 'Additional user: NOK 40/mo',
  'Tilleggsavtale: 100 kr/mnd': 'Additional agreement: NOK 100/mo',
  'Kontoinformasjon fra utenlandsk bank: 150 kr/konto/mnd':
    'Account information from a foreign bank: NOK 150/account/mo',
  'sFTP og filkommunikasjon: pris på forespørsel': 'sFTP and file communication: price on request',
  'District: kontoopplysninger og onlinetjenester, per landmodul':
    'District: account information and online services, per country module',
  'District med filoverføring, per landmodul': 'District with file transfer, per country module',
  '1 000 kr District + 4 000 kr API-integrasjon': 'NOK 1,000 District + NOK 4,000 API integration',
  'Dyreste oppstart i oversikten: 4 000 kr bare i engangsgebyr for API-integrasjon, og 3 000 kr hvis filoverføring etableres i stedet. Abonnementet prises per landmodul, og rapportmoduler kommer i tillegg.':
    'Most expensive setup in the comparison: NOK 4,000 in one-time setup fee for API integration alone, or NOK 3,000 if file transfer is set up instead. The subscription is priced per country module, and reporting modules cost extra.',
  'API-integrasjon, engangsgebyr for etablering: 4 000 kr':
    'API integration, one-time setup fee: NOK 4,000',
  'Etablering District med filoverføring: 3 000 kr': 'District setup with file transfer: NOK 3,000',
  'Ekstra foretak: 1 000 kr etablering + 100 kr/mnd': 'Additional entity: NOK 1,000 setup + NOK 100/mo',
  'Statistikk og rapporter: 110 kr/mnd (bedrift) / 330 kr/mnd (konsern)':
    'Statistics and reports: NOK 110/mo (company) / NOK 330/mo (group)',
  'Cash Flow Forecast: 790 kr/mnd + 250 kr per ekstra bruker':
    'Cash Flow Forecast: NOK 790/mo + NOK 250 per additional user',
  'dansk e-pengeforetak, ikke norsk bank': 'Danish e-money institution, not a Norwegian bank',
  'Ikke norsk bank': 'Not a Norwegian bank',
  'Solo, for enkeltpersonforetak': 'Solo, for sole proprietorships (ENK)',
  'Ikke oppgitt': 'Not disclosed',
  'ingen bankintegrasjon, bare CSV-eksport': 'no bank integration, CSV export only',
  'Selve prisen er lav og flat, men det finnes ingen integrasjon å kjøpe. Den reelle kostnaden er manuelt arbeid: uten KID/OCR må hver innbetaling matches for hånd.':
    'The headline price is low and flat, but there is no integration available to buy. The real cost is manual work: without KID/OCR, every incoming payment must be matched by hand.',
  'Ingen KID/OCR-innbetaling og ingen OCR-avtale': 'No KID/OCR incoming payments and no OCR agreement',
  'Ingen bankintegrasjon mot regnskapssystem. Kontoutskrift eksporteres som CSV':
    'No bank integration with accounting systems. Statements are exported as CSV',
  'Inkluderer Visa-kort, 3 % innskuddsrente inntil 1 mill. kr':
    'Includes a Visa card and 3% deposit interest up to NOK 1 million',
  'Ingen KID/OCR, innbetalinger må matches manuelt':
    'No KID/OCR; incoming payments must be matched manually',
  'Sparebanken Norge (Vest)': 'Sparebanken Norge (West)',
  'tidl. Sparebanken Vest, fusjonert med Sparebanken Sør 2025':
    'formerly Sparebanken Vest, merged with Sparebanken Sør in 2025',
  'Nivået er antatt likt Sør-delen av samme bank, som har identisk kategoristruktur i prislisten. Ikke etterprøvd, så behandle det som ubekreftet.':
    'The level is assumed to match the South division of the same bank, which has an identical category structure in its price list. Not verified, so treat this as unconfirmed.',
  'Prislisten har egne kategorier for Nettbank bedrift og Basis kundeforhold, men beløpene lastes inn i nettleseren og finnes ikke i sidekilden.':
    'The price list has dedicated categories for Nettbank bedrift and Basis kundeforhold, but the amounts are loaded client-side in the browser and do not appear in the page source.',
  'Sør-delen av samme bank: 95 kr/mnd basis + 350 kr/mnd regnskapsintegrasjon.':
    'The South division of the same bank: NOK 95/mo base + NOK 350/mo accounting integration.',
  'Prislisten på spv.no rendres i nettleseren, og beløpene lot seg ikke lese ut av sidekilden. Ring 915 05555 (valg 3-1) eller åpne prislisten i nettleser for gjeldende priser.':
    'The price list on spv.no is rendered in the browser, so the figures could not be extracted from the page source. Call 915 05555 (option 3-1) or open the price list in a browser for current prices.',
  'KID og OCR': 'KID and OCR',
  'Hvorfor KID-kolonnen er avgjørende': 'Why the KID column matters',
  'KID knytter en innbetaling automatisk til riktig faktura. Uten KID og OCR-avtale må hver innbetaling matches manuelt.':
    'KID automatically matches an incoming payment to the right invoice. Without KID and an OCR agreement, every incoming payment must be reconciled manually.',
  'Utenlandske banker og e-pengeforetak mangler ofte norsk kontonummer, OCR-avtale og bankintegrasjon mot norske regnskapssystemer. Da flyttes kostnaden bare over i manuelt arbeid.':
    'Foreign banks and e-money institutions often lack a Norwegian account number, OCR agreement, and bank integration with Norwegian accounting systems. The cost simply shifts into manual labour.',
  'Uten KID/OCR her:': 'Without KID/OCR here:',
  Bankintegrasjon: 'Bank integration',
  '«API» betyr bankintegrasjon, ikke et åpent API':
    '"API" means bank integration, not an open API',
  'Ingen av bankene selger et åpent utvikler-API til denne prisen. Du betaler for at banken kobler kontoen til regnskapssystemer den allerede har godkjent (som Fiken, Tripletex, PowerOffice Go eller Visma).':
    'None of the banks sell an open developer API at this price. You are paying the bank to connect your account to accounting systems it has already approved (such as Fiken, Tripletex, PowerOffice Go, or Visma).',
  'I Myntos kan du enten avstemme gratis med kontoutskrift (camt.053) og betalingsfil (pain.001) uten å betale bankens API-pakke, eller aktivere direkte PSD2-bankkobling via ZTL Payment (inkludert i valgfrie betalte planer, støtter 90 norske banker). Flere banker krever likevel egen bedriftspakke i nettbanken før PSD2-samtykke kan aktiveres, så kontroller vilkårene hos banken din.':
    'In Myntos you can either reconcile for free with bank statements (camt.053) and payment files (pain.001) without paying for your bank’s API package, or activate live PSD2 bank integration via ZTL Payment (included on optional paid plans, supporting 90 Norwegian banks). Several banks still require a business online-banking package before PSD2 consent can be activated, so check your bank’s terms.',
  Vurderingsskala: 'Rating scale',
  'Hvordan «skjulte gebyrer» er vurdert': 'How "hidden fees" are rated',
  'Nivået viser hvor stor del av den reelle månedskostnaden som ligger':
    'The rating shows how much of the true monthly cost sits',
  utenfor: 'outside',
  'månedsprisen (ekstra brukere, kontoer, stykkpris per betaling og oppstartsgebyr). Begrunnelsen står under «Hva ligger utenfor» på hver rad.':
    'the monthly fee (additional users, accounts, per-payment charges, and setup fees). The rationale is listed under "What is excluded" on each row.',
  'Månedsprisen dekker nettbank og integrasjon. Ingen stykkpris på vanlige betalinger.':
    'The monthly fee covers online banking and integration. No per-item charge on regular payments.',
  'Ett eller to små påslag, typisk per ekstra bruker. Ingen etableringsgebyr av betydning.':
    'One or two small add-ons, typically per extra user. No significant setup fee.',
  'Flere påslag, stykkpris på ordinære betalinger, eller etableringsgebyr som må med.':
    'Multiple add-ons, per-item charges on standard payments, or a setup fee you have to factor in.',
  'Prisen stables av flere abonnementsledd, eller oppstarten koster tusenvis av kroner.':
    'The price stacks across multiple subscription layers, or setup costs thousands of kroner.',
  Hovedfunn: 'Key findings',
  'Hva tallene viser': 'What the numbers show',
  'Spennet på bankintegrasjon er': 'The range for bank integration is',
  '89–550 kr/mnd': 'NOK 89–550/mo',
  '(6,2× forskjell mellom billigste og dyreste).': '(a 6.2× difference between cheapest and most expensive).',
  '«0 kr» betyr sjelden gratis bank.': '"NOK 0" rarely means free banking.',
  'Hos DNB krever drift pakken Banktjenester (69 kr/mnd), og Sparebanken Norge krever basis kundeforhold (95 kr/mnd). SpareBank 1 SMN er den eneste med reelt 0-gulv uten obligatorisk pakke.':
    'At DNB, day-to-day operations require the Banktjenester package (NOK 69/mo), and Sparebanken Norge requires a basic customer relationship (NOK 95/mo). SpareBank 1 SMN is the only bank with a true NOK 0 floor without a mandatory bundle.',
  'Oppstart varierer mest:': 'Setup fees vary the most:',
  'fra 0 kr (DNB, SpareBank 1 SMN) til 5 000 kr hos Danske Bank (4 000 kr alene for API-oppsett).':
    'from NOK 0 (DNB, SpareBank 1 SMN) to NOK 5,000 at Danske Bank (NOK 4,000 for API setup alone).',
  'Storbankene er dyrest:': 'The major banks are the most expensive:',
  'Nordea og Danske Bank er de eneste med «Høy». Hos Nordea stables prisen per selskap, bruker og konto.':
    'Nordea and Danske Bank are the only ones rated "High". At Nordea, charges stack per company, per user, and per account.',
  'Navnebytter i 2025:': 'Name changes in 2025:',
  'Sparebanken Vest + Sør er nå': 'Sparebanken Vest + Sør is now',
  ', og SR-Bank er': ', and SR-Bank is',
  ', men prislistene er fortsatt separate.': ', though their price lists remain separate.',
  'Hvert tall er lest ut av bankens egen publiserte prisliste på datoen i rad-kilden, ikke fra tredjeparts sammenligningssider. Der banken oppgir flere pakker, er den billigste pakken som faktisk inneholder regnskapsintegrasjon brukt i «Nettbank + API». Der en pris ikke er publisert, står det':
    'Every figure is read directly from the bank\'s own published price list on the date shown in the row source, not from third-party comparison sites. Where a bank lists multiple packages, the cheapest package that actually includes accounting integration is used under "Online banking + API". Where a price is not published, it is marked',
  ', og den er ikke estimert. Datagrunnlaget ligger i':
    ', and is not estimated. The underlying dataset lives in',
  'og tar imot rettelser.': 'and accepts corrections.',
  'Mangler banken din, eller er en pris feil? Prisdata blir utdatert fort, så send inn en rettelse med lenke til prislisten, så blir raden oppdatert med ny dato.':
    'Is your bank missing, or is a price wrong? Pricing data goes stale quickly, so submit a correction with a link to the price list and the row will be updated with a new date.',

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
  'Fiken og Tripletex side ved side med Myntos: pris, funksjoner og hva Myntos ikke gjør ennå.':
    'Fiken and Tripletex side by side with Myntos: pricing, features, and what Myntos does not do yet.',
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
  'Menyveiene i guidene er kontrollert mot leverandørenes egne hjelpesider 13. august 2026. Menyer flyttes uten forvarsel, så hver guide har kildene sine nederst. De er alltid ferskere enn oss.':
    'Menu paths in these guides were verified against each vendor\'s own help pages on 13 August 2026. Menus move without notice, so every guide links its sources at the bottom. They are always more up to date than we are.',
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
  ', med pris og det Myntos ikke gjør ennå.': ', with pricing and what Myntos does not do yet.',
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
  'Ingen sporing i regnskapet': 'No tracking inside the books',
  'Full eksport': 'Full export',
  'Sist oppdatert 30. november 2026.': 'Last updated 30 November 2026.',
  'Sist oppdatert 2. desember 2026.': 'Last updated 2 December 2026.',
  'Sist oppdatert 6. desember 2026.': 'Last updated 6 December 2026.',
  Innholdsfortegnelse: 'Table of contents',
  '1. Behandlingsansvarlig': '1. Data controller',
  '2. Sporing og annonsemåling': '2. Tracking and ad measurement',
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
  'Ingen annonser i Myntos, og ingen sporing på innloggede regnskapssider. På offentlige sider bruker vi Google Consent Mode v2 (Advanced-modus): ingen annonsekapsler settes uten ditt samtykke.':
    'No ads in Myntos, and no tracking on signed-in accounting pages. On public pages we use Google Consent Mode v2 (Advanced mode): no advertising cookies are set without your consent.',
  'Regnskapstallene dine trener ingen modeller, verken våre eller andres.':
    'Your accounting figures never train any models, neither ours nor anyone else\'s.',
  'Vi bruker ingenting fra regnskapet til å gjøre Myntos bedre, med mindre selskapet selv velger å dele det. Standard er ingenting.':
    'We use nothing from your books to improve Myntos unless the company explicitly chooses to share it. The default is nothing.',
  'Uten samtykke bruker vi bare en nødvendig informasjonskapsel, som holder deg innlogget. Godtar du annonsemåling, setter Google førstepartskapsler for å måle annonseeffekt.':
    'Without consent, we use only one essential cookie, which keeps you signed in. If you accept ad measurement, Google sets first-party cookies to measure ad effectiveness.',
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
  'Inne i regnskapet er det ingen sporing.': 'There is no tracking inside the accounting workspace.',
  'Innloggede regnskapssider (bilag, faktura, lønn, mva, skattemelding, analyse, KI og innstillinger), portalene for ansatte og timelister, og den anonyme':
    'Signed-in accounting pages (vouchers, invoices, payroll, VAT, tax returns, analysis, AI, and settings), the employee and timesheet portals, and the anonymous',
  tilbakemeldingssiden: 'feedback page',
  'laster aldri analyseverktøy, annonseskript eller andre tredjepartsskript. Vi bygger ingen profil av deg fra det du gjør i programmet, og regnskapsdata brukes aldri til annonsering.':
    'never load analytics tools, advertising scripts, or other third-party scripts. We do not build any profile of you from what you do in the application, and accounting data is never used for advertising.',
  'Annonsemåling på offentlige sider:': 'Ad measurement on public pages:',
  'På de offentlige markedsføringssidene på myntos.no (for eksempel forsiden for utloggede, funksjoner, priser, sammenligninger og flytteguider) bruker vi Google-tagg (':
    'On the public marketing pages on myntos.no (for example the signed-out home page, features, pricing, comparisons, and migration guides), we use the Google tag (',
  ') i Google Consent Mode v2 (Advanced-modus). Formålet er utelukkende å måle om søkeannonser som leder til myntos.no fører til opprettet konto (':
    ') in Google Consent Mode v2 (Advanced mode). The sole purpose is to measure whether search ads leading to myntos.no result in account creation (',
  'Ingen annonsekapsler før du sier ja.': 'No advertising cookies before you say yes.',
  'Frem til du aktivt trykker «Godta» i samtykkebanneret, står alle samtykkekategorier på':
    'Until you actively click "Accept" in the consent banner, all consent categories remain set to',
  med: 'with',
  'slått på. Google setter da ingen informasjonskapsler og leser ikke lagrede annonseidentifikatorer på enheten din, men mottar kun anonyme, kapselløse signaler (blant annet sideadresse, tidspunkt, nettlesertype og IP-adresse ved oppslaget) for aggregert konverteringsmodellering. Trykker du «Avvis», forblir annonsekapsler avslått.':
    'enabled. Google sets no cookies and reads no stored ad identifiers on your device, receiving only anonymous, cookieless signals (including page URL, timestamp, browser type, and IP address on the request) for aggregate conversion modelling. If you click "Reject", advertising cookies remain disabled.',
  'Ingen person- eller regnskapsdata sendes.': 'No personal or accounting data is sent.',
  'Hendelsene inneholder bare opprettelsesmetode (': 'The events contain only the sign-up method (',
  ') ved ny konto, aldri navn, e-postadresse, organisasjonsnummer, selskapsnavn eller beløp. Automatisk innsamling av brukeropplysninger er slått av i Google-taggen, og skriptet lastes aldri på innloggede regnskapssider eller på lenker som inneholder invitasjons- eller innloggingstokener.':
    ') for a new account, never your name, email address, organisation number, company name, or amounts. Automatic collection of user-provided data is disabled in the Google tag, and the script is never loaded on signed-in accounting pages or on links containing invitation or sign-in tokens.',
  'Enkelt å trekke tilbake.': 'Easy to withdraw.',
  'Du kan endre eller trekke tilbake samtykket til annonsekapsler når som helst i avsnitt 5 under, eller via «Informasjonskapsler» i bunnteksten. Kjører du Myntos på egen infrastruktur, er annonsemåling avslått som standard.':
    'You can change or withdraw your consent to advertising cookies at any time in section 5 below, or via "Cookies" in the footer. If you run Myntos on your own infrastructure, ad measurement is turned off by default.',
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
  ', aldri skrevet til disk; automatiske misbruksfiltre hos Google kan i unntakstilfeller lagre en flagget forespørsel i EU i inntil 90 dager). Bilder leses alltid på Løynds egne servere i Norge, uansett nivå: de større modellene (inkludert «Ultra») får bare teksten. Ingenting forlater EØS.':
    ', never written to disk; automated abuse filters at Google may in exceptional cases retain a flagged request in the EU for up to 90 days). Images are always read on Løynd\'s own servers in Norway regardless of level: the larger models (including "Ultra") only ever receive the extracted text. Nothing leaves the EEA.',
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
  '. Da sender Myntos tekstspørsmålene for de konfigurerte nivåene direkte til adressen selskapet selv har lagt inn, i stedet for Myntos sine KI-planer. Bilder (OCR) leses fortsatt på Løynds egne servere i Norge. Nøkler og ekstra headere lagres kryptert hos Myntos, og selskapet er selv behandlingsansvarlig for endepunktet det kobler til (inkludert eventuell behandling utenfor EØS).':
    '. Myntos then sends text prompts for the configured levels directly to the URL entered by the company instead of using Myntos AI plans. Images (OCR) are still read on Løynd\'s own servers in Norway. Keys and extra headers are stored encrypted at Myntos, and the company itself acts as data controller for the endpoint it connects to (including any processing outside the EEA).',
  'Når du laster opp et bilag:': 'When you upload a voucher:',
  'selve filene': 'the files themselves',
  ', til Løynds tekstuthenting. Det er en forespørsel for hver fil, og du kan laste opp så mange et bilag trenger. PDF-er åpnes og teksten gis tilbake.':
    ', to Løynd\'s text extraction. One request is sent per file, and you can upload as many as a voucher requires. PDFs are opened and their text is returned.',
  'Bilder leses av modellen selv': 'Images are read by the model itself',
  ', som skriver av teksten den ser på bildet; det er den eneste måten et fotografert kvitteringsbilde kan bli til tekst, og bildet sendes ikke noe annet sted. Ingenting av det lagres hos Løynd.':
    ', which transcribes the text visible in the image; this is the only way a photographed receipt can become text, and the image is not sent anywhere else. None of it is stored at Løynd.',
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
  '(«Legg ved bilde»): bildet eller PDF-en, til Løynds egne servere i Norge, som skriver av teksten og gir den tilbake i boksen. Ingenting av det lagres, verken hos Løynd eller hos oss, og teksten går ingen andre steder før du selv trykker på knappen i boksen.':
    '("Attach image"): the image or PDF is sent to Løynd\'s own servers in Norway, which transcribe the text and return it to the box. None of it is stored, neither at Løynd nor with us, and the text goes nowhere else until you click the button in the box yourself.',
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
  'Laster du opp et bilde, er det modellen som leser det. Det er en avskrift og ikke en innskanning: den kan lese feil, og derfor står tallene i skjemaet til kontroll hos deg som alle andre forslag. Får vi ingen tekst ut av et bilde, sier vi hvilken fil det gjaldt og skjemaet fylles ut for hånd. En skannet PDF uten tekstlag kommer fortsatt tom tilbake, så last den heller opp som bilde.':
    'When you upload an image, the model reads it. It is a transcription rather than a scan: it can misread, which is why the values appear in the form for your review just like any other suggestion. If we cannot extract text from an image, we tell you which file it was and you fill in the form manually. A scanned PDF without a text layer still returns empty, so upload it as an image instead.',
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
  ', eller med en KI-agent gjennom API-et. Vi lagrer teksten, typen du valgte, siden du skrev inn, tidspunktet, om avsenderen sa at den var en person eller en KI-agent, og en e-postadresse bare hvis du selv velger å fylle den inn for å få svar direkte. Vi lagrer':
    ', or with an AI agent via the API. We store the text, the category you selected, the page you entered, the timestamp, whether the sender indicated they were a person or an AI agent, and an email address only if you explicitly enter one to receive a direct reply. We do',
  'ikke automatisk hvem som sendte den': 'not automatically store who sent it',
  ': ikke kontoen, selv om du er logget inn, ikke selskapet, ikke IP-adressen og ikke nettleseren. Forespørselen skrives heller ikke i serverens logg.':
    ': not your account even if you are signed in, not the company, not your IP address, and not your browser. The request is not written to the server\'s access log either.',
  'Uten e-postadresse kan vi ikke finne en tilbakemelding igjen for deg. Når du sender den, får du en lenke med en referanse, og med den kan du se svaret vårt og trekke tilbakemeldingen tilbake, som sletter den, inkludert eventuell e-postadresse du oppga. Referansen lagres bare som hash. Bare den som drifter Myntos leser teksten og eventuell e-postadresse, e-postadressen sendes ikke videre i varsler, og tilbakemeldinger vises aldri offentlig.':
    'Without an email address, we cannot look up a feedback submission for you. When you submit it, you receive a link with a reference that lets you view our reply and withdraw the feedback, which deletes it, including any email address you provided. The reference is stored only as a hash. Only the operator of Myntos reads the message and any email address, the email address is never forwarded in notifications, and feedback is never displayed publicly.',
  'Skriver du andre personopplysninger i teksten, for eksempel navnet ditt eller noe fra et regnskap, blir de lagret som en del av den. Det er derfor skjemaet ber deg la være.':
    'If you write other personal data in the text, such as your name or anything from a set of books, it will be stored as part of the message. That is why the form asks you not to.',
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
  'Før en faktura til en kunde med organisasjonsnummer utstedes, gjør Myntos et offentlig oppslag i Peppol-nettverket (SML/SMP) med bare kundens organisasjonsnummer for å se om kunden kan ta imot EHF. Når en faktura sendes, går EHF-filen til Ademico og derfra til tilgangspunktet kunden har valgt. Den inneholder det fakturaen inneholder: kundens navn, organisasjonsnummer og adresse, linjene og beløpene, og en referanse hvis du har skrevet inn en. Når mottak er slått på, henter Myntos innkommende leverandørfakturaer fra Ademico og lagrer den opprinnelige EHF-filen sammen med regnskapet i henhold til bokføringsloven § 13. Fakturaer sendes aldri på e-post.':
    'Before issuing an invoice to a customer with an organisation number, Myntos performs a public lookup in the Peppol network (SML/SMP) using only the customer\'s organisation number to check whether they can receive EHF. When an invoice is sent, the EHF file goes to Ademico and onward to the access point chosen by the customer. It contains the contents of the invoice: the customer\'s name, organisation number and address, line items and amounts, and any reference you entered. When receiving is enabled, Myntos fetches incoming supplier invoices from Ademico and stores the original EHF file alongside the books in accordance with the Norwegian Bookkeeping Act (bokføringsloven) § 13. Invoices are never sent by email.',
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
  'Måle effekt av annonser som leder til myntos.no på offentlige sider':
    'Measure the effectiveness of ads leading to myntos.no on public pages',
  'Anonyme, kapselløse signaler på offentlige sider og ved opprettelse av konto (uten informasjonskapsler og med ads_data_redaction) før samtykke; førsteparts annonsekapsler og annonseklikk-identifikator (f.eks. gclid) kun når du aktivt trykker «Godta». Aldri regnskapsdata, navn, e-post eller organisasjonsnummer':
    'Anonymous, cookieless signals on public pages and upon account creation (without cookies and with ads_data_redaction) before consent; first-party ad cookies and ad-click identifier (e.g. gclid) only when you actively click "Accept". Never accounting data, name, email, or organisation number',
  'Samtykke for informasjonskapsler og annonsemåling etter ekomloven § 3-15 og GDPR art. 6(1)(a); berettiget interesse i aggregert, kapselløs annonsemåling (GDPR art. 6(1)(f)). Kan endres eller trekkes tilbake når som helst':
    'Consent for cookies and ad measurement under ekomloven § 3-15 and GDPR Art. 6(1)(a); legitimate interest in aggregate, cookieless ad measurement (GDPR Art. 6(1)(f)). May be changed or withdrawn at any time',
  'Behandle regnskapsdataene du legger inn': 'Process the accounting data you enter',
  'Bilag, føringer, kunder og leverandører': 'Vouchers, entries, customers, and suppliers',
  'Vi er databehandler her, se avsnitt 3d': 'We act as data processor here; see section 3d',
  '5. Informasjonskapsler og samtykke': '5. Cookies and consent',
  'Nødvendig informasjonskapsel:': 'Essential cookie:',
  'Myntos bruker bare en nødvendig informasjonskapsel:': 'Myntos uses only one essential cookie:',
  ', som holder deg innlogget. Den er nødvendig for at tjenesten skal virke, settes bare når du logger inn, og er teknisk sikret (HttpOnly, Secure, SameSite). Den inneholder en tilfeldig verdi uten opplysninger om deg.':
    ', which keeps you signed in. It is strictly necessary for the service to function, is set only when you sign in, and is technically secured (HttpOnly, Secure, SameSite). It contains a random value with no personal information about you.',
  'Annonsemåling og valgfrie annonsekapsler:': 'Ad measurement and optional advertising cookies:',
  'På offentlige markedsføringssider laster Myntos Google-taggen (':
    'On public marketing pages, Myntos loads the Google tag (',
  ') i Google Consent Mode v2 (Advanced-modus) med alle samtykker satt til':
    ') in Google Consent Mode v2 (Advanced mode) with all consent categories set to',
  'som standard. Trykker du «Avvis», eller ikke svarer, settes ingen annonsekapsler, og Google mottar bare anonyme, kapselløse signaler med':
    'by default. If you click "Reject", or do not respond, no advertising cookies are set, and Google receives only anonymous, cookieless signals with',
  'slått på. Dersom du aktivt trykker «Godta», oppdateres samtykket til':
    'enabled. If you actively click "Accept", consent is updated to',
  ', og Google setter førstepartskapsler (blant annet': ', and Google sets first-party cookies (including',
  'og beslektede': 'and related',
  '-kapsler) for å koble et annonseklikk til om det ble opprettet konto. Trekker du tilbake samtykket, slettes disse kapslene uten å berøre':
    ' cookies) to link an ad click to whether an account was created. If you withdraw consent, these cookies are deleted without affecting',
  'Ditt valg for annonsemåling': 'Your ad measurement choice',
  'Du har ikke tatt stilling til annonsekapsler ennå. Ingen annonsekapsler settes før du eventuelt trykker «Godta»; inntil da sendes bare anonyme, kapselløse signaler på offentlige sider.':
    'You have not made a choice about advertising cookies yet. No advertising cookies are set until you click "Accept"; until then, only anonymous cookieless signals are sent on public pages.',
  'Du har godtatt informasjonskapsler for annonsemåling på offentlige sider og ved opprettelse av konto.':
    'You have accepted advertising cookies for ad measurement on public pages and upon account creation.',
  'Du har avvist annonsekapsler. Myntos setter ingen annonsekapsler, og på offentlige sider sendes bare anonyme, kapselløse signaler i Google Consent Mode v2 (Advanced-modus).':
    'You have rejected advertising cookies. Myntos sets no advertising cookies, and on public pages only anonymous cookieless signals are sent under Google Consent Mode v2 (Advanced mode).',
  'I tillegg lagrer nettleseren din noen små verdier lokalt (':
    'In addition, your browser stores a few small values locally (',
  '): valgt lys/mørk visning, ditt eventuelle valg for annonsemåling (':
    '): your chosen light/dark theme, any ad measurement preference (',
  '), et hint om at du er innlogget, navnet ditt og antall selskaper på kontoen, hvilket selskap du sist jobbet i, valgt KI-nivå (':
    '), a hint that you are signed in, your name and number of companies on the account, which company you last worked in, your selected AI level (',
  '), og valgt periode og sammenligningsvalg på «Analyse» per selskap (':
    '), and your selected period and comparison choice on "Analysis" per company (',
  '). Når du fullfører registrering med BankID på myntos.no, legges en kortvarig engangsmarkør (':
    '). When you complete registration with BankID on myntos.no, a short-lived one-time marker (',
  ') i': ') is placed in',
  'til mellomlandingssiden': 'until the hand-off page',
  'lastes, slik at Google-skriptet aldri lastes på en side som inneholder innloggingstoken eller regnskapsdata. Hintet, navnet og selskapsvalget er kopier av det som allerede sto på skjermen, og finnes bare for at riktig meny og riktig selskapsnavn skal vises før siden er ferdig lastet; de øvrige husker bare valgene dine i denne nettleseren. Verdiene i':
    'loads, ensuring the Google script is never loaded on a page containing a sign-in token or accounting data. The hint, name, and company selection are copies of what was already on screen and exist solely so the right menu and company name display before the page finishes loading; the remaining values simply remember your preferences in this browser. Values in',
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
  'KI-forslag, «Analyse», «KI-revisor» og KI-chat: bilag du laster opp (selve filene: PDF-er til tekstuthenting, bilder leses av modellen), offentlige opplysninger om selskapet fra Enhetsregisteret, en frivillig setning du selv skriver om bilaget, salgsbeskrivelsen du skriver i fakturaskjemaet, bilder du legger i en KI-boks, bilagsopplysninger fra perioden når noen åpner «Analyse» (dato, beløp, konto, beskrivelse, linjetekst og motpartsnavn, ikke selve bilagsfilene), et sammenstilt sammendrag av periodens tall, fordelinger, største motparter, faste kostnader og sammendrag av de største bilagene når noen starter «Dyp KI-analyse» eller «KI-revisor» (for «KI-revisor» også funn fra våre faste regnskapskontroller), og et sammendrag av regnskapet samt relevante bokførte bilag når noen stiller spørsmål i KI-chat. Kan slås helt av per selskap under Innstillinger. Se avsnitt 3d2, 3d4 og /ki/about/':
    'AI suggestions, "Analysis", "AI auditor", and AI chat: vouchers you upload (the files themselves: PDFs for text extraction, images read by the model), public company information from Enhetsregisteret, an optional sentence you write about the voucher, the sales description you write in the invoice form, images you attach in an AI box, voucher details for the period when someone opens "Analysis" (date, amount, account, description, line text, and counterparty name, not the files themselves), an aggregated summary of the period\'s figures, breakdowns, top counterparties, recurring expenses, and summaries of the largest vouchers when someone runs "Deep AI analysis" or "AI auditor" (plus deterministic check findings for "AI auditor"), and an accounting summary with relevant posted vouchers when asking questions in AI chat. Can be turned off completely per company under Settings. See sections 3d2, 3d4, and /ki/about/',
  'EØS, uten lagring. Nivået «Lite», alle bilder og bakgrunnslesing av bilag for «Analyse» på Løynds egne servere i Norge; «Medium» og «Smart» (også for «Dyp KI-analyse», «KI-revisor» og KI-chat når det velges) der når de er ledige, og ellers hos OVHcloud (AI Endpoints) i Frankrike, som er Løynds underdatabehandler':
    'EEA, with no storage. The "Lite" level, all images, and background voucher reading for "Analysis" run on Løynd\'s own servers in Norway; "Medium" and "Smart" (also for "Deep AI analysis", "AI auditor", and AI chat when chosen) run there when available and otherwise at OVHcloud (AI Endpoints) in France, Løynd\'s sub-processor',
  'Kun når en bruker i et selskap med «KI Pro» eller «KI Ekspert» aktivt velger nivået «Ultra» i KI-chat, bilagsforslag, fakturaforslag, «Dyp KI-analyse» eller «KI-revisor». Mottar bare uthentet tekst (aldri bilder eller rå PDF-er) og ingen data for «Lite», «Medium», «Smart» eller bakgrunnslesing på «Analyse»':
    'Only when a user in a company on "AI Pro" or "AI Expert" actively selects the "Ultra" level in AI chat, voucher suggestions, invoice suggestions, "Deep AI analysis", or "AI auditor". Receives extracted text only (never images or raw PDFs) and receives no data for "Lite", "Medium", "Smart", or background reading on "Analysis"',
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
  'Google Ireland Limited (Google Ads / Google-tagg)':
    'Google Ireland Limited (Google Ads / Google tag)',
  'Annonsemåling på offentlige sider og ved kontoopprettelse i Google Consent Mode v2 (Advanced-modus): uten samtykke sendes kun anonyme, kapselløse signaler uten informasjonskapsler; først etter «Godta» settes førsteparts annonsekapsler. Lastes aldri på innloggede regnskapssider eller /tilbakemelding/, og mottar aldri e-postadresse, navn, organisasjonsnummer eller regnskapsdata':
    'Ad measurement on public pages and upon account creation under Google Consent Mode v2 (Advanced mode): without consent, only anonymous cookieless signals are sent with no cookies; first-party advertising cookies are set only after clicking "Accept". Never loaded on signed-in accounting pages or /tilbakemelding/, and never receives email address, name, organisation number, or accounting data',
  'EØS (Irland), men Google kan overføre måledata til USA (Google LLC) etter EUs standardkontraktsvilkår og EU–US Data Privacy Framework. Gjelder aldri innloggede regnskapssider':
    'EEA (Ireland), though Google may transfer measurement data to the United States (Google LLC) under EU Standard Contractual Clauses and the EU–US Data Privacy Framework. Never applies to signed-in accounting pages',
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
  'Databasen ligger i en EØS-region, og bilagsarkivet ligger i en R2-bøtte opprettet med jurisdiksjon «eu», som teknisk holder objektene innenfor EØS. API-et, programmet som tar imot og behandler det du gjør i Myntos, kjører på vår egen server i Norge. Dette er valgt fordi norske bokføringsregler stiller krav til hvor regnskapsmateriale kan oppbevares, ikke som en preferanse. Regnskaps- og kontodata overføres ikke ut av EØS for egne formål. Det eneste unntaket for trafikk utenfor EØS er annonsemåling på offentlige sider via Google Consent Mode v2 (se avsnitt 2 og 6).':
    'The database is hosted in an EEA region, and the voucher archive lives in an R2 bucket created with "eu" jurisdiction, technically confining objects to the EEA. The API, the program that receives and processes what you do in Myntos, runs on our own server in Norway. This is chosen because Norwegian bookkeeping rules restrict where accounting material may be stored, not merely as a preference. Accounting and account data are never transferred outside the EEA for our own purposes. The sole exception for traffic outside the EEA is ad measurement on public pages via Google Consent Mode v2 (see sections 2 and 6).',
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
  'Myntos eller Tripletex?': 'Myntos or Tripletex?',
  'Sammenlign Myntos med Fiken og Tripletex | Myntos':
    'Compare Myntos with Fiken and Tripletex | Myntos',
  'Myntos ved siden av de andre': 'Myntos side by side with the rest',
  'Leter du etter et alternativ til regnskapsprogrammet du har? Her er Myntos sammenlignet med Fiken og Tripletex, med prisene fra deres egne sider og det Myntos ikke gjør ennå.':
    'Looking for an alternative to your current accounting software? Here is Myntos compared with Fiken and Tripletex, using prices from their own websites and clearly stating what Myntos does not do yet.',
  'Ett abonnement til 219 kr i måneden, med tillegg for bank, lønn og årsoppgjør.':
    'One subscription at NOK 219 per month, with add-ons for bank sync, payroll, and year-end closing.',
  'Pakker fra 199 til 649 kr i måneden, 500 bilag i året, og pris per transaksjon.':
    'Tiers from NOK 199 to 649 per month, 500 vouchers per year, plus per-transaction fees.',
  'Det som er likt i alle sammenligningene': 'What stays the same across every comparison',
  'Det Myntos ikke gjør ennå, står samlet nederst på':
    'Everything Myntos does not do yet is listed together at the bottom of',
  '. Prisene er kontrollert 22. oktober 2026.': '. Prices were verified on 22 October 2026.',
  'Ta med deg regnskapet': 'Bring your books with you',
  'Alle norske regnskapsprogrammer gir deg regnskapet som SAF-T. Guidene viser hvor knappen er i hvert av dem.':
    'Every Norwegian accounting program lets you export your books as SAF-T. Our guides show where the button is in each one.',

  // /sammenlign/fiken/
  'Myntos eller Fiken? Pris og funksjoner sammenlignet | Myntos':
    'Myntos or Fiken? Pricing and features compared | Myntos',
  'Fiken og Myntos er laget for de samme selskapene: små bedrifter som fører regnskapet selv. Her er forskjellene, med prisene fra Fikens egen prisside og det Myntos ikke gjør ennå, så du kan velge med åpne øyne.':
    'Fiken and Myntos are built for the same companies: small businesses that keep their own books. Here are the differences, with prices from Fiken\'s own pricing page and what Myntos does not do yet, so you can choose with open eyes.',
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
  'camt.053/pain.001 (0 kr) eller direkte PSD2 fra 49 kr/mnd (0 kr per betaling)':
    'camt.053/pain.001 (NOK 0) or live PSD2 from NOK 49/mo (NOK 0 per payment)',
  'Bankkobling, 69 kr/mnd': 'Bank connection, NOK 69/mo',
  'KID på fakturaen': 'KID on invoices',
  '69 kr/mnd': 'NOK 69/mo',
  'EHF (sende og motta)': 'EHF (send and receive)',
  'Inkludert, 0 kr': 'Included, NOK 0',
  Inkludert: 'Included',
  'Inkludert, 0 kr (uansett antall ansatte)': 'Included, NOK 0 (any number of employees)',
  '69 kr per bruker/mnd': 'NOK 69 per user/mo',
  'API og egne integrasjoner': 'API and custom integrations',
  '0 kr, også for KI-assistenter': 'NOK 0, including for AI assistants',
  '99 kr/mnd': 'NOK 99/mo',
  'Et aksjeselskap uten ansatte som leverer skattemeldingen fra Fiken, betaler 4 218 kr i året (219 kr × 12 + 1 590 kr), og 5 046 kr med bankkobling. Med en ansatt på lønn kommer 828 kr i året i tillegg. Alle Fikens priser er uten mva.':
    'A limited company (AS) with no employees filing its tax return from Fiken pays NOK 4,218 per year (NOK 219 × 12 + NOK 1,590), and NOK 5,046 with bank sync. With one employee on payroll, another NOK 828 per year is added. All Fiken prices are excl. VAT.',
  'I Myntos koster kjerneregnskapet 0 kr (med camt.053/pain.001, lønn, a-melding, timelister, prosjekter, reiseregninger, HR, skattemelding for AS og ENK, RF-1086 og årsregnskap RR-0002), eller 588 kr/år eks. mva (KI Start, 49 kr/mnd) hvis du ønsker direkte PSD2-bankkobling.':
    'In Myntos, core accounting costs NOK 0 (with camt.053/pain.001, payroll, A-melding, timesheets, projects, travel expenses, HR, tax returns for AS and ENK, RF-1086, and annual accounts RR-0002), or NOK 588/yr excl. VAT (AI Start, NOK 49/mo) if you want live PSD2 bank integration.',
  'Det Fiken har som Myntos ikke har ennå': 'What Fiken has that Myntos does not have yet',
  'Direkte bankavtale per bank uten 180-dagers PSD2-samtykke, samt utsendelse av B2C eFaktura':
    'Direct per-bank agreements without 180-day PSD2 consent renewal, plus B2C eFaktura delivery',
  'Egen mobilapp for bilag og timeføring (Myntos er en nettapp som virker i mobilnettleseren)':
    'Dedicated mobile app for receipts and time tracking (Myntos is a web app that works in mobile browsers)',
  'Lengre fartstid i markedet og større utvalg ferdige tredjepartsintegrasjoner':
    'Longer track record in the market and a wider selection of off-the-shelf third-party integrations',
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
  'du ønsker ferdige integrasjoner mot nettbutikk/kassasystem eller B2C eFaktura ut av boksen':
    'you want turnkey webshop/POS integrations or B2C eFaktura out of the box',
  'du foretrekker en egen mobilapp og et etablert økosystem av tredjepartsintegrasjoner':
    'you prefer a native mobile app and an established ecosystem of third-party integrations',
  'Alt Myntos gjør, og det som ikke er bygget ennå, står på':
    'Everything Myntos does, and what has not been built yet, is listed on',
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
  'Tripletex har pakker med lønn, prosjekt, lager og egne bransjeløsninger. Myntos er laget for den lille bedriften som fører regnskapet selv. Her er forskjellene, med prisene fra Tripletex sine egne sider og det Myntos ikke gjør ennå.':
    'Tripletex offers tiered packages with payroll, projects, inventory, and industry solutions. Myntos is built for small businesses keeping their own books. Here are the differences, with prices from Tripletex\'s own pages and what Myntos does not do yet.',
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
  'I Myntos koster det samme 0 kr, inkludert lønn med a-melding, timer, prosjekter, reiseregninger, lager, attestering, skattemelding for AS og ENK, aksjonærregisteroppgaven (RF-1086) og årsregnskapet (RR-0002) til Regnskapsregisteret.':
    'In Myntos, the same costs NOK 0, including payroll with a-melding, time tracking, projects, travel expenses, inventory, purchase approvals, tax returns for AS and ENK, the Shareholder Register Return (RF-1086), and annual accounts (RR-0002) to Regnskapsregisteret.',
  'Det Tripletex har som Myntos ikke har ennå': 'What Tripletex has that Myntos does not have yet',
  'Utsendelse av B2C eFaktura, AvtaleGiro og brevpost':
    'Delivery of B2C eFaktura, AvtaleGiro, and postal mail',
  'Egen mobilapp for timeføring, utlegg og godkjenning':
    'Dedicated mobile app for time tracking, expense claims, and approvals',
  'Spesialiserte bransjeløsninger (f.eks. elektro og VVS) og et stort økosystem av ferdige partnerintegrasjoner':
    'Specialised industry solutions (e.g. electrical and plumbing) and a large ecosystem of off-the-shelf partner integrations',
  'Ingen grense for antall bilag, ingen pris per transaksjon og ingen tillegg per ansatt på lønn':
    'No voucher cap, no per-transaction fees, and no per-employee payroll surcharge',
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
  ', og det som står der under «Det Myntos ikke gjør ennå», er ikke en del av det du får nå.':
    ', and what is listed there under "What Myntos does not do yet" is not part of what you receive today.',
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
  'Last den opp under «Flytt fra Kronel», så får du med bilag, PDF-er og bilder.':
    'Upload it under "Move from Kronel" to bring over vouchers, PDFs, and images.',
  'Hent dataene ut av Kronel': 'Export your data from Kronel',
  'Åpne Eksport og SAF-T i Kronel': 'Open Export and SAF-T in Kronel',
  'Logg inn i Kronel og gå til eksportsiden i sidemenyen. Øverst på siden ligger kortet for regnskapsdump.':
    'Sign in to Kronel and open the export page in the sidebar. The accounting dump card is at the top of the page.',
  'Eksport og SAF-T → Regnskapsdump (PDF, bilder og data)':
    'Export and SAF-T → Accounting dump (PDF, images, and data)',
  'Last ned full regnskapsdump (ZIP)': 'Download full accounting dump (ZIP)',
  'Trykk «Last ned full regnskapsdump (ZIP)» for å få med alle regnskapsår, kontoplan, kunder, leverandører, produkter, bilag, kvitteringsbilder, faktura-PDF-er og CSV-rapporter i en samlet ZIP-fil.':
    'Click "Download full accounting dump (ZIP)" to include every financial year, chart of accounts, customers, suppliers, products, vouchers, receipt images, invoice PDFs, and CSV reports in a single ZIP file.',
  'Last opp i Myntos under «Flytt fra Kronel»': 'Upload in Myntos under "Move from Kronel"',
  'Gå til «Hent regnskapet fra et annet program» i Myntos og bruk kortet «Flytt fra Kronel». Du ser en full oversikt over kontoer, parter, bilag og vedlegg før noe bokføres.':
    'Open "Import your books from another program" in Myntos and use the "Move from Kronel" card. You will see a full overview of accounts, parties, vouchers, and attachments before anything is posted.',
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
  'Last opp regnskapsdumpen (ZIP) fra Kronel under «Flytt fra Kronel». Myntos viser alt før noe føres, og kobler PDF-er og kvitteringsbilder rett på bilagene.':
    'Upload the accounting dump (ZIP) from Kronel under "Move from Kronel". Myntos previews everything before posting and binds PDFs and receipt images straight onto each voucher.',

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
  'Faktura, leverandør og bank:': 'Invoicing, suppliers, and bank:',
  'salgsfaktura (§ 5-1), KID, EHF-filer, leverandørreskontro, attestering,':
    'sales invoices (§ 5-1), KID, EHF files, accounts payable, purchase approvals,',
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
  patterns: [],
};

export default bundle;
