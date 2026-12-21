/**
 * English translations for the 9 core public and dashboard pages:
 * `/`, `/funksjoner/`, `/priser/`, `/planer/`, `/ki/about/`,
 * `/ki/selvhosting/`, `/datadeling/`, `/tilbakemelding/`, and `/404.html`.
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

const PLAN_NAMES: Readonly<Record<string, string>> = {
  'KI Start': 'AI Start',
  'KI Pluss': 'AI Plus',
  'KI Pro': 'AI Pro',
  'KI Ekspert': 'AI Expert',
};

const QUOTA_LABELS: Readonly<Record<string, string>> = {
  'Standard ukekvote': 'Standard weekly quota',
  '5× ukekvote': '5× weekly quota',
  '15× ukekvote': '15× weekly quota',
  '80× ukekvote': '80× weekly quota',
};

function enPlan(name: string): string {
  return PLAN_NAMES[name] ?? name;
}

function enDay(day: string): string {
  return day.replace(
    /(\d{1,2})\.\s+(januar|februar|mars|april|mai|juni|juli|august|september|oktober|november|desember)/gi,
    (_m, d: string, mon: string) => `${d} ${NB_MONTHS[mon.toLowerCase()] ?? mon}`,
  );
}

function enKr(amount: string): string {
  const cleaned = amount
    .trim()
    .replace(/\s*kr$/i, '')
    .replace(/\s+/g, ',')
    .replace(/,(\d{2})$/, '.$1');
  return `NOK ${cleaned}`;
}

function enLevels(list: string): string {
  return list.replace(/\bog\b/g, 'and');
}

function enDeliveryLower(label: string): string {
  const map: Readonly<Record<string, string>> = {
    'sending feilet (PDF klar her)': 'delivery failed (PDF ready here)',
    'levert som EHF': 'delivered via EHF',
    'sendt som EHF': 'sent via EHF',
    'sendt på e-post': 'sent by email',
    'klar for nedlasting': 'ready to download',
  };
  return map[label] ?? label;
}

const EXACT: Record<string, string> = {
  // --- Shared prices & short tokens across public core pages ---
  '0 kr': 'NOK 0',
  '49 kr': 'NOK 49',
  '149 kr': 'NOK 149',
  '399 kr': 'NOK 399',
  '1 999 kr': 'NOK 1,999',
  'faktura@selskap.no': 'invoices@company.com',
  'Bekreft e-postadressen din.': 'Confirm your email address.',
  i: 'in',

  // --- /404.html ---
  'Fant ikke siden | Myntos': 'Page not found | Myntos',
  'Fant ikke siden': 'Page not found',
  'Adressen finnes ikke, eller den har flyttet. Har du skrevet den inn selv, er det verdt å se over den en gang til.':
    'This address does not exist, or it has moved. If you typed it yourself, it is worth double-checking.',
  'Til oversikten': 'Back to overview',
  'Kanskje du lette etter noe av dette:': 'Perhaps you were looking for one of these:',
  ': alt Myntos gjør i produksjon i dag': ': everything Myntos does in production today',
  'fra Fiken, Tripletex, PowerOffice Go eller Conta': 'from Fiken, Tripletex, PowerOffice Go, or Conta',
  ': 0 kr, for alltid': ': NOK 0, forever',

  // --- / (landing page & signed-in dashboard) ---
  'Offentlig forside.': 'Public front page.',
  'Du er fortsatt innlogget i Myntos.': 'You are still signed in to Myntos.',
  'Offentlige sider': 'Public pages',
  Sammenlign: 'Compare',
  'Tilbake til oversikten →': 'Back to overview →',
  'Myntos: moderne og gratis regnskapsprogram':
    'Myntos: modern and free Norwegian accounting software',
  'Hei, jeg er Myntos.': "Hi, I'm Myntos.",
  'Moderne regnskapsprogram': 'Modern accounting software',
  'for små og store bedrifter.': 'for small and large businesses.',
  'La meg ta regnskapet for AS, ENK, foreninger og konsern med innebygd KI i Norge og EØS: bokføring, EHF, lønn, mva og årsoppgjør til':
    'Let me handle the books for AS, ENK, associations, and groups with built-in AI in Norway and the EEA: bookkeeping, EHF, payroll, VAT, and annual filings at',
  '0 kr, for alltid.': 'NOK 0, forever.',
  'Oversikt over gratis regnskapsprogrammer →': 'Overview of free accounting software →',
  'Kom i gang gratis': 'Get started for free',
  'Se funksjonene': 'Explore features',
  Nøkkelpunkter: 'Key highlights',
  'For AS, ENK & konsern': 'For AS, ENK & groups',
  'Altinn & Skatteetaten': 'Altinn and Skatteetaten',
  'Lagret i EØS': 'Stored in the EEA',
  'Myntos-maskoten vinker velkommen': 'The Myntos mascot waving welcome',
  'Bygget for norske regler': 'Built for Norwegian rules',
  'Det Myntos gjør': 'What Myntos does',
  'Alle funksjoner →': 'All features →',
  'Bilag og betalinger': 'Receipts and payments',
  'Last opp kvitteringen eller fakturaen, så fyller Myntos ut beløp, mva og konto. Du bekrefter, og alt føres med dobbel bokføring.':
    'Upload a receipt or invoice and Myntos fills in the amount, VAT, and account. You confirm, and everything is posted using double-entry bookkeeping.',
  'Faktura med EHF': 'Invoicing with EHF',
  'Kontrollert mot bokføringsforskriften § 5-1, med KID samt sending og mottak av e-faktura (EHF) over Peppol.':
    'Checked against the Bookkeeping Regulation § 5-1, with KID reference plus sending and receiving e-invoices (EHF) over Peppol.',
  'Kjør lønn etter norske 2026-regler med elektronisk skattekort, lønnsslipper, feriepenger, timelister og a-melding.':
    'Run payroll under Norwegian 2026 rules with electronic tax cards, payslips, holiday pay, timesheets, and A-melding.',
  'Mva-melding, næringsspesifikasjon og skattemelding for AS og ENK, pluss RF-1086 og årsregnskap (RR-0002) rett til Altinn.':
    'VAT returns, business specification, and tax returns for AS and ENK, plus RF-1086 and annual accounts (RR-0002) straight to Altinn.',
  'Avstem gratis med camt.053, OCR og pain.001, eller koble banken direkte via PSD2 (ZTL Payment) for sanntidssaldo, automatisk synk og BankID-betalinger.':
    'Reconcile for free with camt.053, OCR, and pain.001, or connect your bank directly via PSD2 (ZTL Payment) for live balances, automatic sync, and BankID payments.',
  'SAF-T inn og ut': 'SAF-T in and out',
  'Hent hele regnskapet fra Fiken, Tripletex, PowerOffice Go eller Conta, og ta det ut igjen når du vil.':
    'Import your entire set of books from Fiken, Tripletex, PowerOffice Go, or Conta, and export everything again whenever you want.',
  Prinsipper: 'Principles',
  'Hvorfor Myntos': 'Why Myntos',
  'Gratis, for alltid': 'Free, forever',
  'Ingen betalte nivåer, ingen prøveperiode og ingen bilagsgrense. Innlevering til Skatteetaten koster 0 kr.':
    'No paid tiers, no trial period, and no voucher limits. Filing to Skatteetaten costs NOK 0.',
  'Hele programmet kan leses og ettergås. Vil du heller drifte det på egen server, står du fritt til det.':
    'The entire codebase can be read and verified. If you prefer to run it on your own server, you are free to do so.',
  'Dataene dine er dine': 'Your data is yours',
  'Database, bilagsarkiv og KI ligger i EØS. Ingen salg av data, ingen annonser i programmet og ingen sporing i regnskapet.':
    'Database, voucher archive, and AI all stay in the EEA. No selling data, no ads in the app, and no tracking inside your books.',
  'Bygget på norske regler': 'Built on Norwegian law',
  'Datamodellen følger SAF-T fra første linje. Førte bilag endres aldri, og rettelser skjer med motpostering.':
    'The data model follows SAF-T from the first line. Posted vouchers are never altered, and corrections use reversing entries.',
  'Oppstart på minutter': 'Up and running in minutes',
  'Slik kommer du i gang': 'How to get started',
  'med e-postadressen din eller Google-kontoen.': 'with your email address or Google account.',
  'Legg inn selskapet': 'Add your company',
  'med organisasjonsnummeret. Kontoplan, mva-koder og regnskapsår settes opp automatisk.':
    'using its organisation number. Chart of accounts, VAT codes, and financial year are set up automatically.',
  'Hent regnskapet eller start fra i dag': 'Import your books or start from today',
  'med SAF-T-filene fra det gamle programmet. Typen du velger på hver betaling bestemmer konto og mva-kode.':
    'with SAF-T files from your previous program. The type you pick for each payment determines the account and VAT code.',
  'Kommer du fra Fiken, Tripletex, PowerOffice Go eller Conta?':
    'Switching from Fiken, Tripletex, PowerOffice Go, or Conta?',
  'Se flytteguidene våre →': 'See our migration guides →',
  'Spørsmål og svar': 'Questions & answers',
  'Vanlige spørsmål': 'Frequently asked questions',
  'Er Myntos virkelig gratis?': 'Is Myntos really free?',
  'Ja, og det skal det alltid være. Regnskapsprogrammet koster 0 kr, uten betalte nivåer, uten prøveperiode og uten grense for antall bilag eller EHF, inkludert KI på nivået «Lite», direkte nettbutikk- og kassekoblinger (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og webhook), filbasert bankavstemming (camt.053, OCR og pain.001) og alle innleveringer (mva-melding, a-melding, skattemelding, RF-1086 og årsregnskap). Det du kan betale for, er valgfrie planer fra 49 kr/md eks. mva for større KI-modeller og direkte PSD2-bankkobling (utgående PSD2-betalinger koster 2,50 kr innenlands, 5,00 kr lønn og 0 kr utland eks. mva, fakturert månedlig ved 100 kr).':
    'Yes, and it always will be. The accounting software costs NOK 0, with no paid tiers, no trial period, and no voucher or EHF limit, including the "Lite" AI level, live webshop and POS connectors (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, and webhook), file-based bank reconciliation (camt.053, OCR, and pain.001), and all statutory filings (VAT return, A-melding, tax return, RF-1086, and annual accounts). What you can pay for is an optional plan from NOK 49/mo excl. VAT for larger AI models and live PSD2 bank integration (outgoing PSD2 payments cost NOK 2.50 domestic, NOK 5.00 domestic salary, and NOK 0 international excl. VAT, invoiced monthly at NOK 100).',
  'Les mer om prisen →': 'Read more about pricing →',
  'Passer Myntos for et aksjeselskap?': 'Is Myntos suitable for a limited company (AS)?',
  'Ja, Myntos passer for både små og store bedrifter, fra enkeltpersonforetak (enkeltmannsforetak) til aksjeselskaper, foreninger og konsern. Du fører bilag, sender og mottar faktura med EHF, kjører lønn med skattekort, lønnsslipper og a-melding, fører timelister og reiseregninger, avslutter året, og leverer mva-melding og skattemelding med næringsspesifikasjon for både AS og ENK gratis, rett fra regnskapet. For AS fører du også aksjeeierbok og leverer aksjonærregisteroppgave (RF-1086) og årsregnskap til Regnskapsregisteret (notemalene følger reglene for små foretak).':
    'Yes, Myntos works for both small and large businesses, from sole proprietorships (ENK) to limited companies (AS), associations, and groups. You record vouchers, send and receive EHF invoices, run payroll with electronic tax cards, payslips, and A-melding, track timesheets and travel expenses, close the year, and file VAT returns and tax returns with the business specification for both AS and ENK for free, straight from your books. For AS, you also maintain a shareholder register and submit the shareholder register return (RF-1086) and annual accounts to Regnskapsregisteret (built-in note templates follow the small-enterprise rules).',
  'Se alle funksjonene →': 'See all features →',
  'Kan en regnskapsfører bruke Myntos for kundene sine?':
    'Can an accountant use Myntos for their clients?',
  'Ja. Du kan ha så mange selskaper du vil på samme konto, og du bytter mellom dem fra hvilken som helst side. Hver kunde er et eget regnskap: inviterer du kunden eller en kollega inn, får de tilgang til det ene regnskapet, med en rolle, og ser ingenting av de andre. Har du rettigheter for selskapene i Altinn, kan du hente dem derfra i stedet for å skrive inn organisasjonsnumrene.':
    'Yes. You can hold as many companies as you want on one account and switch between them from any page. Each client has its own separate set of books: when you invite a client or colleague, they get role-based access to that company only and see nothing of the others. If you have access rights for those companies in Altinn, you can import them directly instead of entering organisation numbers.',
  'Om tilgang og roller →': 'About access and roles →',
  'Kan jeg levere skattemelding og årsregnskap gratis i Myntos?':
    'Can I file tax returns and annual accounts for free in Myntos?',
  'Ja, for både aksjeselskap (AS) og enkeltpersonforetak (ENK). Myntos bygger skattemeldingen og næringsspesifikasjonen fra et avsluttet regnskapsår, Skatteetaten kontrollerer dem, og du sender dem gjennom Altinn etter å ha logget inn med ID-porten. Innsendingen koster ingenting, som resten av programmet. For AS sendes også aksjonærregisteroppgaven (RF-1086) og årsregnskapet til Regnskapsregisteret (RR-0002) rett fra Myntos.':
    'Yes, for both limited companies (AS) and sole proprietorships (ENK). Myntos builds the tax return and business specification from a closed financial year, Skatteetaten validates them, and you submit through Altinn after signing in with ID-porten. Filing costs nothing, just like the rest of the software. For AS, the shareholder register return (RF-1086) and annual accounts to Regnskapsregisteret (RR-0002) are also filed straight from Myntos.',
  'Mer om skattemeldingen →': 'More about tax returns →',
  'Kan jeg flytte fra Fiken, Tripletex eller et annet program?':
    'Can I migrate from Fiken, Tripletex, or another program?',
  'Ja. Last ned SAF-T-filen for hvert regnskapsår fra det gamle programmet, og last filene opp i Myntos. Kontoene, kundene og leverandørene, inngående balanse og bilagene kommer med, også for tidligere år. Dokumentene bak bilagene og lønnsslippene er ikke med i SAF-T, så ta vare på dem før du sier opp.':
    'Yes. Download the SAF-T file for each financial year from your old software and upload them to Myntos. Accounts, customers and suppliers, opening balances, and vouchers all come across, including prior years. The source documents behind vouchers and payslips are not included in SAF-T, so keep copies before cancelling your old subscription.',
  'Slik flytter du regnskapet →': 'How to move your books →',
  'Hvor lagres regnskapet?': 'Where are my books stored?',
  'I EØS: databasen i Frankfurt og bilagsarkivet i et dokumentlager under EU-jurisdiksjon. Vi selger ikke dataene og deler dem ikke med noen, og du kan ta ut hele regnskapet som SAF-T når du vil.':
    'In the EEA: the database runs in Frankfurt and the voucher archive sits in EU-jurisdiction document storage. We never sell your data or share it with anyone, and you can export your entire set of books as SAF-T at any time.',
  'Personvernerklæringen →': 'Privacy policy →',
  'Kan jeg drifte Myntos selv?': 'Can I self-host Myntos?',
  'Ja. Kildekoden er offentlig under Elastic License 2.0, og du kan kjøre Myntos på din egen server, men ikke tilby det som tjeneste til andre. Da har du selv ansvaret for drift, sikkerhetskopier og oppdateringer, og for at regnskapet oppbevares så lenge loven krever.':
    'Yes. The source code is publicly available under Elastic License 2.0, and you can run Myntos on your own server, though not offer it as a hosted service to others. You are then responsible for operations, backups, updates, and retaining accounting records for as long as the law requires.',
  'Om kildekoden →': 'About the source code →',
  'Bruker Myntos KI på regnskapet mitt?': 'Does Myntos use AI on my books?',
  'Bare når selskapet har KI på, for eksempel når du laster opp et bilag, ber om forslag til fakturalinjer, åpner «Analyse» eller spør i KI-chat. All innebygd KI kjører innenfor Norge og EU/EØS, uten lagring hos KI-leverandørene og uten modelltrening. Beløpene på bilag leser Myntos selv, ingenting føres før du har bekreftet det, og KI kan slås helt av for hele selskapet.':
    'Only when the company has AI enabled, for example when you upload a receipt, ask for invoice line suggestions, open "Analysis", or ask a question in AI chat. All built-in AI runs within Norway and the EU/EEA, with no storage at AI providers and no model training. Myntos reads amounts on receipts itself, nothing is posted until you confirm, and AI can be switched off entirely for the company.',
  'Slik brukes KI i Myntos →': 'How AI is used in Myntos →',
  'Klar til å prøve?': 'Ready to try it?',
  'Det tar et minutt å komme i gang, og du kan ta med deg alt ut igjen når som helst.':
    'It takes a minute to get started, and you can export everything again at any time.',

  // Signed-in dashboard (/)
  'Hei,': 'Hi,',
  ubekreftet: 'unverified',
  'Registrer inntekt': 'Record income',
  'Vi sendte en lenke til': 'We sent a link to',
  '. Til den er bekreftet, får invitasjoner du sender ikke din adresse som svaradresse.':
    '. Until it is confirmed, invitations you send will not use your address as the reply-to address.',
  'Send lenken på nytt': 'Resend link',
  'E-postadressen din mangler.': 'Your email address is missing.',
  'Den ubekreftede adressen fra registreringen er frigjort. Legg inn din egen e-postadresse for å motta varsler og invitasjoner.':
    'The unconfirmed address from registration has been released. Enter your own email address to receive notifications and invitations.',
  'Legg inn e-postadresse': 'Add email address',
  'Sandkasse-selskap (demodata)': 'Sandbox company (demo data)',
  'Dette er et testregnskap som ikke sendes til Altinn eller Skatteetaten. Du kan nullstille eller slette det under':
    'This is a test set of books that is never submitted to Altinn or Skatteetaten. You can reset or delete it under',
  'Henter oversikten …': 'Loading overview …',
  'Vi setter opp kontoplan, mva-koder og regnskapsår automatisk. Har du rettigheter for selskaper i Altinn, henter vi dem derfra, så du slipper å skrive inn organisasjonsnummeret.':
    'We set up the chart of accounts, VAT codes, and financial year automatically. If you have company rights in Altinn, we fetch them from there so you do not have to type the organisation number.',
  'Sett opp for et selskap med organisasjonsnummer (AS, ENK m.m.), eller som privatperson uten firma hvis du bare skal sende faktura. Kontoplan og regnskapsår settes opp automatisk.':
    'Set up for a company with an organisation number (AS, ENK, etc.), or as a private individual without a company if you only need to send invoices. The chart of accounts and financial year are set up automatically.',
  'Legg til selskapet ditt': 'Add your company',
  'Fakturer som privatperson (uten org.nr.)': 'Invoice as a private individual (no org. no.)',
  'Du har ikke tilgang til å opprette selskaper på denne kontoen. Be en administrator om å gjøre det.':
    'You do not have permission to create companies on this account. Ask an administrator to do so.',
  'Kom i gang med regnskapet': 'Get started with your books',
  'Vis tom oversikt': 'Show empty overview',
  'Fullfør oppsett →': 'Complete setup →',
  'Myntos-maskoten vinker og er klar til å hjelpe': 'The Myntos mascot waving and ready to help',
  'Hva kan jeg hjelpe med?': 'How can I help?',
  'Skriv hva du vil gjøre eller spør om regnskapet':
    'Describe what you want to do or ask about your books',
  'Spør om frister, tall eller regler, send en faktura, eller før en utgift …':
    'Ask about deadlines, numbers, or rules, send an invoice, or record an expense …',
  Svar: 'Answer',
  Forslag: 'Suggestion',
  'Åpne i KI-chat →': 'Open in AI chat →',
  'Åpne Faktura og fyll ut →': 'Open Invoices and prefill →',
  'Åpne Tilbud og fyll ut →': 'Open Quotes and prefill →',
  'Åpne Bokfør og fyll ut →': 'Open Post and prefill →',
  'Åpne Manuelt bilag og fyll ut →': 'Open Manual voucher and prefill →',
  'Dette passer best i KI-chat, der jeg kan lage grafer, PDF-er eller gå dypere i tallene.':
    'This works best in AI chat, where I can create charts, PDFs, or go deeper into the numbers.',
  'Jeg kan åpne Faktura og fylle ut et fakturautkast ut fra det du skrev. Ingenting sendes før du ser over og godkjenner.':
    'I can open Invoices and prefill an invoice draft from what you wrote. Nothing is sent until you review and approve.',
  'Jeg kan åpne Bokfør med betalingen forhåndsutfylt for gjennomgang. Ingenting bokføres før du lagrer.':
    'I can open Post with the payment prefilled for review. Nothing is posted until you save.',
  'Jeg kan åpne Manuelt bilag med forslag til posteringer klart til gjennomgang. Ingenting bokføres før du godkjenner.':
    'I can open Manual voucher with suggested journal lines ready for review. Nothing is posted until you approve.',
  'Lukk svar': 'Close answer',
  Lukk: 'Close',
  'Kommer du fra et annet regnskapsprogram?': 'Switching from another accounting program?',
  'Last opp SAF-T-filene fra Tripletex, Fiken, PowerOffice eller et annet program. Myntos henter kontoene, kundene og leverandørene, inngående balanse og bilagene, også for tidligere år, og gjør jobben på serveren mens du gjør noe annet.':
    'Upload your SAF-T files from Tripletex, Fiken, PowerOffice, or another program. Myntos imports accounts, customers and suppliers, opening balances, and vouchers, including prior years, in the background on the server while you get on with other work.',
  'Gjør selskapet klart for e-faktura (EHF) i 2027':
    'Get your company ready for e-invoicing (EHF) in 2027',
  'Slå på mottak av e-faktura (EHF)': 'Turn on receiving e-invoices (EHF)',
  'Sending av e-faktura er på, men mottak er fortsatt av. Slå på mottak nå, så kommer leverandørfakturaer rett inn under Innboks.':
    'E-invoice sending is on, but receiving is still off. Turn on receiving now so supplier invoices arrive straight in Inbox.',
  'Fra 1. januar 2027 skal fakturaer til andre bedrifter sendes som e-faktura (EHF). Slå på både sending og mottak nå, så kommer leverandørfakturaer rett inn i Myntos.':
    'From 1 January 2027, invoices to other businesses must be sent as e-invoices (EHF). Turn on both sending and receiving now so supplier invoices arrive straight in Myntos.',
  'Eierskapet ble ikke bekreftet. Du kan prøve igjen når du vil aktivere e-faktura.':
    'Ownership was not verified. You can try again whenever you want to activate e-invoicing.',
  'Fikk ikke aktivert e-faktura. Prøv igjen.': 'Could not activate e-invoicing. Please try again.',
  'Fikk ikke aktivert e-faktura akkurat nå. Prøv igjen.':
    'Could not activate e-invoicing right now. Please try again.',
  'Se regnskapet år for år': 'View year-by-year reports',
  'Hent fra det gamle programmet': 'Import from your previous program',
  'Inn i år': 'In this year',
  'Ut i år': 'Out this year',
  'Resultat →': 'Profit & loss →',
  'Mva-meldingen →': 'VAT return →',
  'Likviditetsprognose (90 dager)': 'Cash flow forecast (90 days)',
  'Trenger handling': 'Needs attention',
  'Ingen ventende oppgaver': 'No pending tasks',
  'Bank og kasse': 'Bank and cash',
  'Bank i sanntid': 'Live bank',
  Synkroniser: 'Sync',
  'Bankavstemming →': 'Bank reconciliation →',
  'Banksamtykke utløper snart. Forny med BankID':
    'Bank consent is expiring soon. Renew with BankID',
  'Vi fikk ikke synkronisert bankkontoene akkurat nå.':
    'Could not sync the bank accounts right now.',
  'Se hele prognosen →': 'View full forecast →',
  'Neste frister': 'Upcoming deadlines',
  'Alle frister →': 'All deadlines →',
  'Siste bevegelser': 'Recent activity',
  'Ingen betalinger registrert i Myntos ennå.': 'No payments recorded in Myntos yet.',
  'Registrer den første betalingen': 'Record your first payment',
  ', eller se': ', or view',
  'alle bilag': 'all vouchers',
  ', også de som er hentet fra et annet program.':
    ', including those imported from another program.',
  'Se hele kontantstrømmen →': 'View full cash flow →',
  'Se alle bilag →': 'View all vouchers →',
  'Største poster i år': 'Largest items this year',
  Antall: 'Count',
  'Ingen tall å vise for i år.': 'No figures to show for this year.',
  'Flere sider som mva, lønn, bank og årsoppgjør finner du under':
    'More pages such as VAT, payroll, bank, and year-end can be found under',
  'i menyen, eller trykk': 'in the menu, or press',
  'for hurtighopp.': 'to jump quickly.',

  // Dynamic dashboard JS strings
  'Tenker …': 'Thinking …',
  'Skriv hva du vil ha hjelp med først.': 'Write what you need help with first.',
  'Vi fikk ikke tolket forespørselen. Prøv igjen.':
    'We could not interpret your request. Please try again.',
  'anslått å betale': 'estimated payable',
  'anslått til gode': 'estimated refund',
  føring: 'entry',
  føringer: 'entries',
  'Over fristen': 'Overdue',
  'i dag': 'today',
  'i morgen': 'tomorrow',
  'i går': 'yesterday',
  'Fristene kunne ikke hentes nå.': 'Deadlines could not be loaded right now.',
  'Nåværende banksaldo': 'Current bank balance',
  'Forventet sluttsaldo': 'Projected closing balance',
  'Forventet inn / ut': 'Expected in / out',
  'Myntos fører regnskapet': 'Myntos is posting your books',
  'Myntos leser SAF-T-filene': 'Myntos is reading the SAF-T files',
  'Arbeidet pågår.': 'Work in progress.',
  'Se innlesingen': 'View import',
  'SAF-T-filene er lest': 'SAF-T files read',
  'Se over hva som blir ført, og før det når du er klar.':
    'Review what will be posted, and post it when you are ready.',
  'Se over og før': 'Review and post',
  'SAF-T-filene kunne ikke leses': 'Could not read the SAF-T files',
  'Last dem opp på nytt.': 'Upload them again.',
  'Se hva som gikk galt': 'See what went wrong',
  'Vi fikk ikke hentet oversikten.': 'Could not load the overview.',
  'Motpostert. Går i null.': 'Reversed. Nets to zero.',
  'Sendt. Den forrige lenken virker ikke lenger.': 'Sent. The previous link is no longer valid.',
  'Vi fikk ikke sendt e-posten. Prøv igjen om litt.':
    'Could not send the email. Please try again shortly.',
  'Vi fikk ikke sendt e-posten.': 'Could not send the email.',

  // Dynamic KiInput strings (dashboard & shared AI box)
  'Ukekvoten i KI-planen er brukt opp.': 'Your AI plan weekly quota is used up.',
  'Krever KI Pro eller KI Ekspert.': 'Requires AI Pro or AI Expert.',
  'Om KI-nivåene': 'About AI levels',
  'Bytt plan': 'Switch plan',
  'Se KI-planene': 'See AI plans',
  'Velg en ny plan': 'Choose a new plan',
  'Medium, Smart og Ultra krever en KI-plan.': 'Medium, Smart, and Ultra require an AI plan.',
  'Vi fant ingen tekst i bildene. Skriv det inn selv.':
    'No text was found in the images. Enter it yourself.',
  'Vi fant ingen tekst i bildet. Skriv det inn selv.':
    'No text was found in the image. Enter it yourself.',
  'Teksten fra bildene er lagt inn, men ble for lang og er kuttet. Se over den før du sender.':
    'Text from the images was inserted, but was too long and was truncated. Review it before sending.',
  'Teksten fra bildet er lagt inn, men ble for lang og er kuttet. Se over den før du sender.':
    'Text from the image was inserted, but was too long and was truncated. Review it before sending.',
  'Teksten fra bildene er lagt inn. Se over den før du sender.':
    'Text from the images has been inserted. Review it before sending.',
  'Teksten fra bildet er lagt inn. Se over den før du sender.':
    'Text from the image has been inserted. Review it before sending.',
  'Vi fikk ikke lest bildet.': 'Could not read the image.',

  // --- /datadeling/ ---
  'Del data med Myntos: hva hvert nivå deler': 'Share data with Myntos: what each level shares',
  'Velg om selskapet vil dele anonymiserte eller detaljerte data for å gjøre Myntos bedre. Standard er alltid':
    'Choose whether the company wants to share anonymised or detailed data to make Myntos better. The default is always',
  ingenting: 'nothing',
  ', og Myntos samler ikke inn noe av dette ennå.':
    ', and Myntos does not collect any of this yet.',
  'Velg for selskapet ditt': 'Choose for your company',
  Personvernerklæring: 'Privacy policy',
  'Myntos bruker ingenting fra selskapet til å gjøre Myntos bedre. Dette er standard.':
    'Myntos uses nothing from the company to improve Myntos. This is the default.',
  'Nivå 0 · Standard': 'Level 0 · Default',
  'Dette deles ikke': 'Not shared',
  'Alt. Regnskapet brukes bare til å føre regnskapet ditt.':
    'Everything. Your books are used solely for your bookkeeping.',
  'Hvilke sider og funksjoner som brukes, og hva som går tregt eller feiler i nettleseren. Ingenting fra regnskapet.':
    'Which pages and features are used, and what runs slowly or fails in the browser. Nothing from your books.',
  'Nivå 1': 'Level 1',
  'Dette deles': 'Shared',
  'Hvilke sider og knapper som brukes, og hvor ofte.':
    'Which pages and buttons are used, and how often.',
  'Hvor lang tid det tar å laste en side og å lese et bilag.':
    'How long it takes to load a page and read a receipt.',
  'Hva som feiler i nettleseren din, og hvor i programmet.':
    'What fails in your browser, and where in the application.',
  'Alt som står i regnskapet: beløp, navn, tekst og dokumenter.':
    'Everything in your books: amounts, names, text, and documents.',
  'Hvem som gjorde hva. Det knyttes ikke til deg eller til selskapet.':
    'Who did what. Nothing is linked to you or to the company.',
  'Bruksstatistikk, og hvordan forslagene fra Myntos ble rettet, uten navn, beløp eller dokumenter.':
    'Usage statistics, plus how Myntos suggestions were corrected, without names, amounts, or documents.',
  'Nivå 2': 'Level 2',
  'Alt fra «Bruksstatistikk».': 'Everything from "Usage statistics".',
  'Hvilken kategori, konto og mva-kode Myntos foreslo for et bilag, og hva som ble valgt i stedet.':
    'Which category, account, and VAT code Myntos suggested for a voucher, and what was chosen instead.',
  'Hva slags bilag det var: kvittering, faktura, skjermbilde eller kontoutskrift.':
    'What kind of document it was: receipt, invoice, screenshot, or bank statement.',
  'Næringskoden til selskapet, som er offentlig, så vi ser hvilke bransjer forslagene treffer dårligst for.':
    'The company’s public industry code (NACE), so we can see which industries get the weakest suggestions.',
  'Navn, adresser, organisasjonsnumre og kontonumre.':
    'Names, addresses, organisation numbers, and bank account numbers.',
  'Beløp, beskrivelser og annen tekst som er skrevet inn.':
    'Amounts, descriptions, and any other entered text.',
  'Selve bilagene.': 'The documents themselves.',
  'Bilagene og alt som er ført om dem, slik de er. Dette er ikke anonymisert, og det kan inneholde personopplysninger om kunder, leverandører og ansatte.':
    'The vouchers and everything posted about them, as they are. This is not anonymised and may contain personal data about customers, suppliers, and employees.',
  'Nivå 3': 'Level 3',
  'Alt fra «Anonymiserte rettelser».': 'Everything from "Anonymised corrections".',
  'Bilagene selv: kvitteringer, fakturaer, skjermbilder og PDF-er.':
    'The source documents themselves: receipts, invoices, screenshots, and PDFs.',
  'Teksten Myntos leste av dem, og forslaget Myntos laget.':
    'The text Myntos extracted from them, and the suggestion Myntos generated.',
  'Beskrivelsen, posteringene, motparten og mva-koden slik bilaget ble ført.':
    'The description, ledger lines, counterparty, and VAT code as posted.',
  'Navn, adresser, beløp og kontonumre som står på bilagene, også om andre enn deg.':
    'Names, addresses, amounts, and account numbers shown on the documents, including about people other than you.',
  'Slik behandler vi det': 'How we handle it',
  'Det leses bare av dem som lager Myntos, og lagres i EØS.':
    'It is read only by the people building Myntos and stored in the EEA.',
  'Det brukes ikke til å trene noen KI-modell. Vi bruker det til å teste at Myntos leser bilag riktig.':
    'It is not used to train any AI model. We use it to verify that Myntos reads receipts accurately.',
  'Det slettes når selskapet velger et lavere nivå, og når selskapet slettes.':
    'It is deleted when the company chooses a lower level, and when the company is deleted.',
  'Felles regler': 'Shared rules',
  'Det samme for alle nivåer': 'The same for every level',
  'Per selskap:': 'Per company:',
  'Valget gjelder bare selskapet det er gjort for. Har du flere selskaper, velger du for hvert av dem.':
    'The choice applies only to the company it is set for. If you manage several companies, you choose for each one.',
  'Eier og administrator:': 'Owner and administrator:',
  'Bare eiere og administratorer kan endre valget. Alle i selskapet kan se hva som er valgt.':
    'Only owners and administrators can change the setting. Everyone in the company can see what is selected.',
  'Ingen tilbakevirkning:': 'No retroactive collection:',
  'Gjelder fra dagen det lagres. Det som allerede er ført, deles ikke i ettertid.':
    'Applies from the day it is saved. Anything already posted is not shared retroactively.',
  'Nedgrader når som helst:': 'Downgrade at any time:',
  'Gjelder med en gang. Bilag delt på «Alt, også bilag» slettes da; anonyme data kan ikke knyttes til selskapet.':
    'Takes effect immediately. Vouchers shared under "Everything, including vouchers" are deleted; anonymous data cannot be tied back to the company.',
  'Ingen videresalg:': 'No resale:',
  'Ingenting selges og ingenting deles med andre. Utvider vi bruken, spør vi på nytt først.':
    'Nothing is sold and nothing is shared with third parties. If we ever expand how data is used, we will ask again first.',
  'Tekniske serverfeil:': 'Technical server errors:',
  'Lagres for drift uansett valg (hva i koden som feilet, aldri selskap eller regnskapstall, se':
    'Logged for operations regardless of your choice (what failed in the code, never company or accounting figures, see the',
  'Anonyme KI-spørsmål:': 'Anonymous AI questions:',
  'Spørsmål i KI-boksene maskeres automatisk for navn, kontaktopplysninger og beløp, lagres uten kobling til selskap eller bruker for å forbedre tjenesten, og slettes etter 30 dager (se':
    'Questions typed into AI boxes are automatically scrubbed of names, contact details, and amounts, stored with no link to any company or user to improve the service, and deleted after 30 days (see the',

  // --- /funksjoner/ ---
  'Funksjoner: bilag, faktura, mva og skattemelding | Myntos':
    'Features: receipts, invoicing, VAT, and tax returns | Myntos',
  'Bygget rundt norske regler': 'Built around Norwegian rules',
  'Alt Myntos gjør i produksjon i dag, del for del. Hele regnskapsprogrammet koster 0 kr for alltid, uten prøveperiode og uten bilagsgrense.':
    'Everything Myntos does in production today, section by section. The entire accounting program costs NOK 0 forever, with no trial period and no voucher limit.',
  'Hopp til funksjonskategori': 'Jump to feature category',
  'Daglig og bank': 'Daily work & bank',
  'Faktura, mva, lønn og skatt': 'Invoicing, VAT, payroll & tax',
  'Årsoppgjør og SAF-T': 'Year-end & SAF-T',
  'Analyse, KI og API': 'Analysis, AI & API',
  'Bokføring, bilag, bankavstemming, flytting og samarbeid.':
    'Bookkeeping, receipts, bank reconciliation, migration, and collaboration.',
  Føring: 'Bookkeeping',
  'Registrer inn- og utbetalinger fra bruttobeløpet. Last opp PDF eller bilde, så leser Myntos beløp og mva og foreslår konto med innebygd KI i Norge og EU, uten modelltrening eller lagring.':
    'Record incoming and outgoing payments from the gross amount. Upload a PDF or image and Myntos reads amounts and VAT and suggests an account using built-in AI in Norway and the EU, with no model training or provider storage.',
  'Dobbel bokføring ut fra valgt type, med konto og mva-kode vist åpent':
    'Double-entry bookkeeping from the chosen type, with account and VAT code shown transparently',
  'Ingenting føres før du har sett over og bekreftet forslaget':
    'Nothing is posted until you have reviewed and confirmed the suggestion',
  'Append-only arkiv med SHA-256-sjekksum; rettelser skjer med motpostering':
    'Append-only archive with SHA-256 checksums; corrections use reversing entries',
  'Bankavstemming og direkte bankkobling (PSD2)': 'Bank reconciliation & direct bank connection (PSD2)',
  'Avstem gratis for alltid med kontoutskrift (camt.053), Nets OCR/camt.054 og betalingsfiler (pain.001), eller koble banken direkte via PSD2 (ZTL Payment, inkludert på betalte planer) for sanntidssaldo, automatisk synk og BankID-betalinger.':
    'Reconcile for NOK 0 forever with bank statements (camt.053), Nets OCR/camt.054, and payment files (pain.001), or connect your bank directly via PSD2 (ZTL Payment, included on paid plans) for live balances, automatic sync, and BankID payments.',
  'Direkte PSD2-kobling mot 90 norske banker med automatisk synk (2 ganger daglig) og sanntidssaldo':
    'Direct PSD2 connection to 90 Norwegian banks with automatic sync (twice daily) and live balances',
  'Betal leverandørfakturaer, lønn, forskuddstrekk, MVA og skattekrav rett med BankID og bokfør med ett klikk':
    'Pay supplier invoices, payroll, withholding tax, VAT, and tax claims directly with BankID and book in one click',
  'Manuell camt.053, OCR/camt.054 og pain.001/pain.002 er alltid 0 kr, med fullt duplikatvern mellom fil og PSD2':
    'Manual camt.053, OCR/camt.054, and pain.001/pain.002 are always NOK 0, with full duplicate protection across files and PSD2',
  'Se bankpriser for bedrift →': 'See business bank pricing →',
  Flytting: 'Migration',
  'Last opp SAF-T, komplett eksport fra Fiken eller Tripletex, SIE4 eller Excel/CSV. Myntos henter kontoer, parter, inngående balanse og bilag for så mange år du vil.':
    'Upload SAF-T, complete exports from Fiken or Tripletex, SIE4, or Excel/CSV. Myntos imports accounts, counterparties, opening balances, and vouchers for as many years as you need.',
  'Filene leses på serveren, så du kan lukke siden mens det pågår':
    'Files are processed on the server, so you can close the tab while it runs',
  'Du ser alt som blir ført før noe bokføres':
    'You review everything that will be imported before anything is posted',
  'Tripletex-bilagsutskrift (PDF) og bilagsarkiv (ZIP) kan kobles på etterpå':
    'Tripletex voucher printouts (PDF) and document archives (ZIP) can be linked afterwards',
  'Flytteguider for Fiken, Tripletex m.fl. →': 'Migration guides for Fiken, Tripletex & more →',
  'Flere brukere og roller': 'Multiple users and roles',
  'Tilgang gis per selskap. Kolleger og regnskapsførere inviteres inn med en rolle og ser bare selskapene de er invitert til.':
    'Access is granted per company. Colleagues and accountants are invited with a role and see only the companies they are invited to.',
  'Roller: eier, administrator, medlem og leser': 'Roles: owner, administrator, member, and viewer',
  'Innlogging med passord + tofaktor (TOTP), passnøkkel, Google, Microsoft eller BankID':
    'Sign in with password + two-factor (TOTP), passkey, Google, Microsoft, or BankID',
  'Regnskapsførere kan bytte mellom alle klienter fra toppen':
    'Accountants can switch between all clients from the top bar',
  'Salgsfaktura med EHF, mva-melding, lønn med a-melding og skattemelding.':
    'Sales invoices with EHF, VAT returns, payroll with A-melding, and tax returns.',
  Salg: 'Sales',
  'Faktura og e-faktura (EHF)': 'Invoicing and e-invoicing (EHF)',
  'Fakturaer kontrolleres mot bokføringsforskriften § 5-1 før nummer tildeles, med EHF 3.0 over Peppol, KID og PDF-arkiv i ett trykk. Motta leverandørfakturaer og e-postkvitteringer (PDF, bilde eller ren HTML-kvittering konvertert til PDF) på EHF eller egen @myntos.no-adresse under Innboks, med 30 dagers Søppelpost og duplikatvarsel.':
    'Invoices are validated against the Bookkeeping Regulation § 5-1 before numbering, with EHF 3.0 over Peppol, KID reference, and PDF archiving in one click. Receive supplier invoices and email receipts (PDF, image, or plain HTML receipts converted to PDF) via EHF or your dedicated @myntos.no address in Inbox, with 30-day Spam quarantine and duplicate warnings.',
  'Kjøper hentes fra Enhetsregisteret; KID og EHF 3.0 inkludert':
    'Buyer details fetched from Enhetsregisteret; KID and EHF 3.0 included',
  'Innbetalinger matches mot faktura manuelt eller fra bank på KID':
    'Incoming payments matched to invoices manually or from bank statements by KID',
  'Leverandørreskontro (konto 2400), kreditnota (§ 5-2-7) og purring':
    'Accounts payable (account 2400), credit notes (§ 5-2-7), and payment reminders',
  'EHF 3.0 dekker B2B e-faktura over Peppol (lovpålagt fra 1. januar 2027). Privat B2C eFaktura og AvtaleGiro er planlagt tidlig i 2027, og fysisk brevpost i løpet av 2027.':
    'EHF 3.0 covers B2B e-invoicing over Peppol (mandatory from 1 January 2027). Consumer B2C eFaktura and AvtaleGiro are planned for early 2027, and physical postal mail in 2027.',
  'Direkte PSD2-bankkobling krever et aktivt betalt abonnement fra 49 kr/md eks. mva (ikke prøveperiode). Utgående PSD2-betalinger koster 2,50 kr innenlands, 5,00 kr per innenlands lønnstransaksjon og 0 kr for utland (eks. mva), fakturert månedlig når samlet beløp når 100 kr.':
    'Live PSD2 bank integration requires an active paid subscription from NOK 49/mo excl. VAT (not a free trial). Outgoing PSD2 payments cost NOK 2.50 domestic, NOK 5.00 per domestic salary transaction, and NOK 0 international (excl. VAT), invoiced monthly once accrued fees reach NOK 100.',
  Avgift: 'VAT',
  'Merverdiavgift og mva-melding': 'Value-added tax and VAT return',
  'Mva-kodene følger SAF-T med datostyrte satser som håndterer satsendringer midt i året. Mva-meldingen bygges fra hovedboken, kontrolleres hos Skatteetaten og sendes gjennom Altinn.':
    'VAT codes follow SAF-T with date-controlled rates that handle mid-year rate changes. The VAT return is built from the general ledger, validated with Skatteetaten, and filed via Altinn.',
  'Satsen låses på linjen ved føring så historikk aldri endres':
    'Rates are locked on each line at posting so history never shifts',
  'Egen flyt for uttak, tap på krav, justering og tilbakeføring':
    'Dedicated workflow for withdrawals, bad debts, adjustments, and reversals',
  'Kan også lastes ned som XML; alle beløp i eksakte desimaler':
    'Can also be downloaded as XML; all amounts use exact decimals',
  'Lønn og HR': 'Payroll & HR',
  'Lønn, timer og HR': 'Payroll, time, and HR',
  'Kjør lønn etter norske 2026-regler (uten konto 1950) med elektronisk skattekort, AGA-soner, feriepenger, OTP, lønnsslipper og a-melding (A02/A03/A07) til Skatteetaten.':
    "Run payroll under Norwegian 2026 rules (without account 1950) with electronic tax cards, employer's NIC (AGA) zones, holiday pay, OTP, payslips, and A-melding (A02/A03/A07) to Skatteetaten.",
  'Timelister, live stempling, fleksitid og prosjektfakturering':
    'Timesheets, live time clock, flexitime, and project billing',
  'Reiseregninger, utlegg og ENK-kjørebok med norske 2026-satser':
    'Travel expenses, reimbursements, and ENK mileage log with Norwegian 2026 rates',
  'Ferie, fravær, personalmapper, HMS og egen ansattportal':
    'Leave, absence, personnel files, HSE, and a dedicated employee portal',
  'Skattemelding og næringsspesifikasjon': 'Tax return and business specification',
  'Bygger næringsspesifikasjon og skattemelding fra avsluttet regnskapsår for både AS og ENK, kontrollert av Skatteetaten og sendt gjennom Altinn med din egen ID-porten.':
    'Builds the business specification and tax return from a closed financial year for both AS and ENK, validated by Skatteetaten and filed through Altinn with your own ID-porten login.',
  'AS: upersonlig skattemelding og næringsspesifikasjon rett til Altinn':
    'AS: corporate tax return and business specification straight to Altinn',
  'ENK: næringsdel med personinntekt og skjermingsfradrag klar på skatteetaten.no':
    'ENK: business section with personal income and shielding deduction ready on skatteetaten.no',
  'Sendt melding og svar fra Skatteetaten arkiveres på året (0 kr)':
    'Submitted return and Skatteetaten receipt archived on the financial year (NOK 0)',
  'Inngående balanse, anleggsregister, RF-1086, årsregnskap og SAF-T.':
    'Opening balance, fixed asset register, RF-1086, annual accounts, and SAF-T.',
  Årsoppgjør: 'Year-end',
  'Inngående balanse, årsavslutning og anlegg': 'Opening balance, year-end closing, and assets',
  'Start midt i et selskaps liv med inngående balanse, før driftsmidler med saldoavskrivning i anleggsregisteret, og avslutt og lås året med skatt og disponering. Kan også brukes gratis som frittstående årsoppgjørsprogram via SAF-T.':
    'Start mid-lifecycle with an opening balance, track fixed assets with declining-balance depreciation in the asset register, and close and lock the year with tax and profit allocation. Can also be used free as a standalone year-end filing tool via SAF-T.',
  'Les mer om regnskap og årsoppgjør for AS':
    'Read more about accounting and year-end for AS',
  'Resultat, balanse, saldobalanse, hovedbok og reskontro i PDF og Excel/CSV':
    'Income statement, balance sheet, trial balance, general ledger, and sub-ledgers in PDF and Excel/CSV',
  'Avsluttet år åpnes bare igjen med lagret begrunnelse':
    'A closed financial year can only be reopened with a recorded reason',
  'Avskrivningssatser per år med utledet saldo rett fra bøkene':
    'Annual depreciation rates with balances derived directly from the ledger',
  Aksjeselskap: 'Limited company (AS)',
  'Aksjeeierbok og RF-1086': 'Shareholder register and RF-1086',
  'Før aksjeeierbok (aksjeloven § 4-5) med aksjeklasser, eiere og hendelser, og lever aksjonærregisteroppgaven (RF-1086) direkte over Altinn 3 systembruker.':
    'Maintain a shareholder register (Limited Liability Companies Act § 4-5) with share classes, owners, and events, and file the shareholder register return (RF-1086) directly via Altinn 3 system user.',
  'Mod-11-kontroll av fødselsnummer og org.nr., samt utenlandske eiere':
    'Mod-11 validation of national IDs and org. numbers, plus support for foreign shareholders',
  'Stiftelse, emisjon, kjøp/salg, utbytte, kildeskatt, splitt og spleis':
    'Incorporation, share issues, transfers, dividends, withholding tax, splits, and reverse splits',
  'Henter fjorårets prefill fra Skatteetaten og arkiverer sendt XML':
    "Fetches last year's prefill from Skatteetaten and archives the submitted XML",
  'Bygger årsregnskap med sammenligningstall og lovpålagte noter for små foretak (regnskapsloven § 7-35 flg.), klart til signering med ID-porten og levering til Regnskapsregisteret.':
    'Builds annual accounts with comparative figures and statutory notes for small enterprises (Accounting Act § 7-35 et seq.), ready to sign with ID-porten and submit to Regnskapsregisteret.',
  'Resultat, balanse og disponering (RR-0002 / RR-0002-U)':
    'Income statement, balance sheet, and profit allocation (RR-0002 / RR-0002-U)',
  'Automatisk utfylte noter fra aksjeeierbok og anleggsregister':
    'Notes populated automatically from the shareholder register and fixed asset register',
  'Utskriftsklare PDF-er for årsregnskap, styre- og generalforsamlingsprotokoll':
    'Print-ready PDFs for annual accounts, board minutes, and general meeting minutes',
  Lovkrav: 'Statutory compliance',
  'SAF-T-eksport og komplett backup': 'SAF-T export and full backup',
  'Datamodellen i Myntos følger SAF-T Financial fra første linje. Eksporter kontrollert SAF-T (v1.30 og v1.40) eller komplett dataeksport (ZIP) når du vil.':
    'Myntos’s data model follows SAF-T Financial from line one. Export validated SAF-T (v1.30 and v1.40) or a full data export (ZIP) whenever you want.',
  'Kontoplan kontrollert mot Skatteetatens næringsspesifikasjon':
    "Chart of accounts verified against Skatteetaten's business specification",
  'XSD-validering og kryssreferansesjekk før filen lages':
    'XSD validation and cross-reference checks before generating the file',
  'Ferdig melding om oppbevaring i EØS (§ 7-5) inkludert':
    'Ready-made notice of EEA storage (§ 7-5) included',
  'Tall over tid, KI-revisor, offentlig REST-API og kildekode.':
    'Figures over time, AI auditor, public REST API, and public source code.',
  'Analyse og KI': 'Analysis & AI',
  'Inntekter, kostnader og KI-revisor': 'Revenue, expenses, and AI auditor',
  'Følg inntekter, kostnader og resultat måned for måned mot fjoråret. Med KI på fordeles bilag etter hva utgiften gjaldt, og du kan kjøre «Dyp KI-analyse» eller «KI-revisor».':
    'Track revenue, expenses, and profit month by month against last year. With AI enabled, vouchers are grouped by what the expense was for, and you can run "Deep AI analysis" or "AI auditor".',
  'Alle tall og grafer kommer rett fra bøkene, og virker også med KI av':
    'All figures and charts come straight from the ledger, and work with AI off too',
  'KI-revisor kombinerer faste regnskapskontroller med prioritert gjennomgang':
    'AI auditor combines deterministic accounting checks with a prioritised review',
  'Ikke revisjon etter revisorloven; endrer aldri noe i regnskapet':
    'Not a statutory audit under the Auditors Act; never modifies your books',
  'Slik bruker Myntos KI i Analyse →': 'How Myntos uses AI in Analysis →',
  'Åpent API og din egen KI-assistent': 'Public API and your own AI assistant',
  'Hele Myntos er et offentlig REST-API til 0 kr. Koble på egne skript, nettbutikk eller din egen KI-assistent (ChatGPT, Claude eller lokal modell) med finkornet godkjenning.':
    'All of Myntos is a public REST API at NOK 0. Connect your own scripts, online store, or your own AI assistant (ChatGPT, Claude, or a local model) with fine-grained approvals.',
  'OpenAPI 3.1, interaktiv utforsker, Idempotency-Key og signerte webhooks':
    'OpenAPI 3.1, interactive explorer, Idempotency-Key, and signed webhooks',
  'Engangs tilkoblingsnøkkel og over 65 ferdige agent-skills i llms.txt':
    'One-time pairing key and over 65 ready-made agent skills in llms.txt',
  'Alt som skal til Skatteetaten venter alltid på deg under Godkjenning':
    'Everything destined for Skatteetaten always waits for you under Approvals',
  'Åpne API-dokumentasjon og utforsker →': 'Open API documentation & explorer →',
  Innsyn: 'Transparency',
  'Bokføringsloven og Skatteetatens formater er offentlige, og da bør koden som regner ut tallene dine også være til å ettergå. Du kan lese alt og kjøre Myntos på egen server.':
    'Norwegian bookkeeping law and Skatteetaten’s formats are public, so the code calculating your figures should be verifiable too. You can read everything and run Myntos on your own server.',
  'Hele koden for backend og frontend er offentlig tilgjengelig':
    'The entire backend and frontend source code is publicly available',
  'Lisensiert under Elastic License 2.0 (fri egen drift, ikke driftet tjeneste til andre)':
    'Licensed under Elastic License 2.0 (free self-hosting, not offered as a hosted service to others)',
  'Begrunnelsen for hvert regnskapsvalg står rett ved siden av koden':
    'The reasoning behind every accounting decision lives right alongside the code',
  'Se kildekoden på GitHub →': 'View the public source code on GitHub →',
  'Analyse, tilkoblinger, KI og API': 'Analysis, connections, AI, and API',
  'Tall over tid, nettbutikk- og kassasystemkoblinger, KI-revisor, API og kildekode.':
    'Numbers over time, webshop and POS connectors, AI auditor, API, and source code.',
  'Koble Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp eller egne kassasystemer via signert webhook direkte under Tilkoblinger (0 kr). Alle data oversettes til ett felles oppgjørsformat.':
    'Connect Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, or custom POS systems via signed webhook directly under Connections (NOK 0). All data is translated into one shared settlement format.',
  'Automatisk oppsamling av salg med flere mva-satser, refusjoner, gavekort og mva-frie gebyrer (7770)':
    'Automatic aggregation of sales with multiple VAT rates, refunds, gift cards, and VAT-exempt fees (7770)',
  'Gjennomsynskø under Oppgjør som standard, eller valgfri automatisk bokføring når alt stemmer':
    'Review queue under Settlements by default, or opt-in automatic posting when everything matches',
  'CSV-oppgjør og manuell Z-rapport finnes fortsatt side om side til 0 kr':
    'CSV settlement imports and manual Z-reports remain available side by side at NOK 0',
  '0 kr for alltid, uten betalingsopplysninger, og du kan ta dataene ut igjen når du vil.':
    'NOK 0 forever, no payment details required, and you can export your data whenever you want.',
  'Mangler noe du trenger, eller virker noe ikke som det står her?':
    'Missing something you need, or does something not work as described here?',
  'Si fra': 'Let us know',
  ', uten å logge inn. Vi lagrer ikke hvem du er.':
    ', without signing in. We do not store who you are.',

  // --- /ki/about/ ---
  'Om KI i Myntos: personvern i EU, nivåer og modeller':
    'About AI in Myntos: EU privacy, levels, and models',
  'Innebygd KI i Norge og EU, med personvern først':
    'Built-in AI in Norway and the EU, with privacy first',
  'All innebygd KI i Myntos kjører innenfor': 'All built-in AI in Myntos runs within',
  'Norge og EU/EØS': 'Norway and the EU/EEA',
  ', uten modelltrening og uten lagring hos leverandørene. «Lite» er med for alle; valgfrie KI-planer gir større åpne modeller og den lukkede toppmodellen «Ultra» i EU.':
    ', with no model training and no storage by providers. "Lite" is included for everyone; optional AI plans provide larger open-weights models and the closed-weights flagship model "Ultra" in the EU.',
  'Se KI-planer': 'See AI plans',
  'Åpne KI-chat': 'Open AI chat',
  Nøkkelgarantier: 'Key guarantees',
  'Alltid i Norge & EU': 'Always in Norway & EU',
  'Ingen modelltrening': 'No model training',
  'Ingen lagring hos KI': 'No storage at AI providers',
  'Du godkjenner alt': 'You approve everything',
  'Slik virker det': 'How it works',
  'Hvor KI hjelper': 'Where AI helps',
  'Fire nivåer': 'Four levels',
  'Hva som sendes': 'What is sent',
  'Personvern som standard': 'Privacy by default',
  'Fire løfter på alle nivåer': 'Four promises at every level',
  'Alltid innenfor EØS': 'Always inside the EEA',
  '«Lite» og bakgrunnslesing i Analyse kjører i Norge. Større modeller og «Ultra» kjører utelukkende i EU.':
    '"Lite" and background reading in Analysis run in Norway. Larger models and "Ultra" run exclusively in the EU.',
  'Ingen trening eller lagring': 'No training or storage',
  'Tallene dine trener aldri modeller og lagres ikke på disk hos leverandørene (på «Ultra» kun flyktig RAM).':
    'Your numbers never train models and are never written to disk by providers (volatile RAM only on "Ultra").',
  'Myntos regner, ikke modellen': 'Myntos does the math, not the model',
  'Beløp, mva-satser og grafer hentes fra bøkene av koden i Myntos. Modellen gjetter aldri et tall.':
    'Amounts, VAT rates, and charts are computed from your books by Myntos’s code. The model never guesses a number.',
  'Du bestemmer': 'You stay in control',
  'Ingenting bokføres uten ditt ja. Eier eller administrator kan slå av all KI og slette lagrede analyser når som helst.':
    'Nothing is posted without your approval. An owner or administrator can turn off all AI and delete saved analyses at any time.',
  Dataflyt: 'Data flow',
  'Slik flyter et bilag eller spørsmål': 'How a receipt or question flows',
  'Modellen får bare det som trengs for oppgaven innenfor Norge og EU: aldri hele databasen og aldri tilgang til nettsøk.':
    'The model receives only what is needed for the task inside Norway and the EU: never the full database and never web search access.',
  'Du laster opp eller spør': 'You upload or ask',
  'PDF, bilde av kvittering, kunde-e-post eller et spørsmål i KI-chat.':
    'A PDF, receipt photo, customer email, or a question in AI chat.',
  'Tekst og tall leses lokalt først': 'Text and amounts read locally first',
  'Myntos leser digitale PDF-er, beløp og datoer lokalt. Bilder renses for stedsdata (EXIF).':
    'Myntos reads digital PDFs, amounts, and dates locally. Images are stripped of location data (EXIF).',
  'Behandling på valgt nivå': 'Processed at your chosen level',
  'Kun nødvendig tekst eller bilde sendes til valgt modell i Norge/EU. Ingen websøk, trening eller disklagring.':
    'Only the required text or image is sent to your chosen model in Norway/EU. No web search, training, or disk storage.',
  'Forslag til godkjenning': 'Suggestion for your approval',
  'Du ser hele forslaget i skjemaet, retter om nødvendig og bekrefter før bokføring.':
    'You review the full suggestion in the form, adjust if needed, and confirm before posting.',
  'I hverdagen': 'In daily work',
  'Hvor KI hjelper deg i Myntos': 'Where AI helps you in Myntos',
  'KI-en sitter rett ved siden av skjemaene du allerede bruker. Er noe uklart på et bilag, spør vi heller enn å gjette.':
    'AI sits right beside the forms you already use. If something on a document is unclear, Myntos asks rather than guessing.',
  Bilagslesing: 'Receipt reading',
  'Last opp PDF eller bilde, så foreslås konto, beskrivelse og mva.':
    'Upload a PDF or photo and get suggested account, description, and VAT.',
  'Bokfør og bilag →': 'Post & receipts →',
  'KI-chat mot regnskapet': 'AI chat on your books',
  'Still spørsmål i vanlig norsk om tall, ubetalte fakturaer og frister.':
    'Ask plain-language questions about figures, unpaid invoices, and deadlines.',
  'Åpne KI-chat →': 'Open AI chat →',
  Fakturaforslag: 'Invoice suggestions',
  'Lim inn en kunde-e-post og få kunde, forfall og ferdige linjer.':
    'Paste a customer email and get the customer, due date, and ready-made line items.',
  'Faktura →': 'Invoices →',
  Kostnadsfordeling: 'Expense breakdown',
  'Grupperer bilag i Analyse etter hva utgiften gjaldt, på «Lite» i Norge.':
    'Groups vouchers in Analysis by what the expense was for, running on "Lite" in Norway.',
  'Se hva som sendes →': 'See what is sent →',
  'Finner trender, faste kostnader og avvik mot fjoråret med tall rett fra bøkene.':
    'Finds trends, recurring costs, and year-over-year changes using figures straight from the ledger.',
  'Om Dyp KI-analyse →': 'About Deep AI analysis →',
  'Kombinerer faste regnskapskontroller med prioritert gjennomgang av funn.':
    'Combines fixed accounting checks with a prioritised review of findings.',
  'Om KI-revisor →': 'About AI auditor →',
  'Fire KI-nivåer': 'Four AI levels',
  'Velg riktig modell til oppgaven': 'Choose the right model for the task',
  'Velg «KI-nivå» under hver KI-boks og i KI-chat. Full funksjonalitet i hele Myntos virker uten plan, og hvert nivå leser både tekst og bilder direkte i Norge/EU.':
    'Pick an "AI level" beneath every AI box and in AI chat. Full functionality across Myntos works without a plan, and every level reads both text and images natively inside Norway/EU.',
  '0 kr · Ubegrenset': 'NOK 0 · Unlimited',
  'Åpen modell · Norge (Løynd)': 'Open-weights model · Norway (Løynd)',
  'Kjører på norske servere uten kostnad og uten grense. Svarer automatisk når ingenting annet er valgt, og tar all bakgrunnslesing i Analyse.':
    'Runs on Norwegian servers at no cost and with no limit. Responds automatically when nothing else is selected, and handles all background reading in Analysis.',
  'Inkludert for alle selskaper': 'Included for all companies',
  'Alle KI-planer': 'All AI plans',
  'Større åpen modell · Norge & EU': 'Larger open-weights model · Norway & EU',
  'Større og raskere modell som fanger flere detaljer i lange e-poster, rotete bilag og vanlige regnskapsspørsmål.':
    'Larger, faster model that catches more details in long emails, messy receipts, and everyday bookkeeping questions.',
  'KI Start, Pluss, Pro eller Ekspert': 'AI Start, Plus, Pro, or Expert',
  'Resonnerende modell · Norge & EU': 'Reasoning model · Norway & EU',
  'Tenker gjennom regnskapsreglene før den svarer. Sterk på mva-tvil, «Dyp KI-analyse» og «KI-revisor».':
    'Thinks through accounting rules before answering. Strong on VAT edge cases, "Deep AI analysis", and "AI auditor".',
  'Lukket toppmodell': 'Closed-weights flagship',
  'Lukket toppmodell · EU (Vertex AI)': 'Closed-weights flagship · EU (Vertex AI)',
  'Google Gemini på Google Cloud Vertex AI i EU-multiregion, uten trening og uten disklagring. Inngår i KI Pro og KI Ekspert på grunn av høyere driftskostnad.':
    'Google Gemini on Google Cloud Vertex AI in the EU multi-region, with no training and no disk storage. Included in AI Pro and AI Expert due to higher operating costs.',
  'Eksklusivt i KI Pro og KI Ekspert': 'Exclusively in AI Pro and AI Expert',
  'Inkluderer Ultra': 'Includes Ultra',
  'Fra 49 kr/md eks. mva · uten bindingstid': 'From NOK 49/mo excl. VAT · no lock-in',
  'Vil du ha sterkere modeller eller kjøre dine egne?':
    'Want stronger models or to run your own?',
  'KI-planene gir større ukekvote, sterkere modeller og direkte PSD2-bankkobling (aldri låste regnskapsfunksjoner). Du kan også selvhoste egne åpne modeller til 0 kr.':
    'AI plans give you a larger weekly quota, stronger models, and live PSD2 bank integration (never locked accounting features). You can also self-host your own open-weights models for NOK 0.',
  'Se KI-planer →': 'See AI plans →',
  'Selvhost egen modell': 'Self-host your own model',
  'Innebygd KI, egen modell eller egen assistent':
    'Built-in AI, your own model, or your own assistant',
  Alternativ: 'Option',
  'Modelltype og sted': 'Model type & location',
  'Pris hos Myntos': 'Price at Myntos',
  'Passer best når': 'Best when',
  'Åpen modell på norske servere (Løynd)': 'Open-weights model on Norwegian servers (Løynd)',
  '0 kr, ubegrenset': 'NOK 0, unlimited',
  'Daglig bilagslesing, fakturaforslag, Analyse og KI-chat':
    'Daily receipt reading, invoice suggestions, Analysis, and AI chat',
  'Medium & Smart': 'Medium and Smart',
  'Større åpne modeller i Norge og EU (Løynd)':
    'Larger open-weights models in Norway and the EU (Løynd)',
  'KI-plan': 'AI plan',
  '(ukekvote i %)': '(weekly quota in %)',
  'Rotete bilag, dyp KI-analyse, KI-revisor og mva-tvil':
    'Messy receipts, Deep AI analysis, AI auditor, and VAT questions',
  'Google Gemini på Vertex AI i EU (kun RAM-buffer)':
    'Google Gemini on Vertex AI in the EU (RAM buffer only)',
  'KI Pro / KI Ekspert': 'AI Pro / AI Expert',
  'De mest krevende bilagene og komplekse spørsmål':
    'The most demanding documents and complex questions',
  'Din egen OpenAI-kompatible server (Ollama, vLLM)':
    'Your own OpenAI-compatible server (Ollama, vLLM)',
  '0 kr hos Myntos': 'NOK 0 at Myntos',
  'Egen maskinvare (': 'Your own hardware (',
  guide: 'setup guide',
  'Egen assistent': 'Your own assistant',
  'ChatGPT, Claude eller lokal modell via API-nøkkel':
    'ChatGPT, Claude, or a local model via API key',
  'Jobb rett fra din egen assistent med': 'Work directly from your own assistant with',
  'Åpenhet i detalj': 'Transparency in detail',
  'Nøyaktig hva som sendes for hvert verktøy': 'Exactly what is sent for each tool',
  'Åpne hvert område for teknisk oversikt over hvilke felter som sendes og hva som lagres i din egen database i EØS.':
    'Expand each section for a technical overview of which fields are sent and what is stored in your own EEA database.',
  'KI-chat: hva som følger med': 'AI chat: what is included',
  'Regnskapssammendrag, relevante bilag samt Innboks e-post og Søppelpost ved behov':
    'Accounting summary, relevant vouchers, and Inbox emails & Spam on demand',
  'Sendes til modellen:': 'Sent to the model:',
  'resultat og balanse per år, månedstall siste 12 måneder, største parter og faste kostnader, ubetalte fakturaer, mottatte e-poster og Søppelpost i Innboks, kommende frister og relevante bokførte bilag ved behov (bilder uten EXIF-stedsdata og skannede PDF-er leses direkte av valgt KI-nivå i Norge/EU).':
    'annual income statement and balance sheet, monthly totals for the past 12 months, largest counterparties and recurring expenses, unpaid invoices, received Inbox emails and Spam, upcoming deadlines, and relevant posted vouchers on demand (EXIF-stripped images and scanned PDFs are read natively by the chosen AI level in Norway/EU).',
  'Behandlingssted:': 'Processing location:',
  '«Lite», «Medium» og «Smart» hos Løynd i Norge/EU; «Ultra» hos Google Cloud Vertex AI i EU.':
    '"Lite", "Medium", and "Smart" at Løynd in Norway/EU; "Ultra" on Google Cloud Vertex AI in the EU.',
  'Lagring:': 'Storage:',
  'tidligere samtaler lagres per selskap i databasen vår i EØS og kan slettes enkeltvis eller sammen med selskapet.':
    'past conversations are stored per company in our EEA database and can be deleted individually or together with the company.',
  'Bilagslesing: hva som følger med dokumentet': 'Receipt reading: what accompanies the document',
  'Offentlige Brreg-opplysninger, retning, beskrivelse og oppfølgingssvar':
    'Public Brønnøysund registry details, direction, description, and follow-up answers',
  'Modellen trenger virksomhetskontekst for å foreslå riktig konto (et skjermkort er varekjøp for en PC-bygger, men ikke for en frisør):':
    'The model needs business context to suggest the right account (a graphics card is cost of goods for a PC builder, not for a hairdresser):',
  'Fra Enhetsregisteret:': 'From Enhetsregisteret:',
  'selskapsnavn, org.nr., formål, næringskode og mva-registrering.':
    'company name, org. number, business purpose, industry code, and VAT registration status.',
  'Fra skjemaet:': 'From the form:',
  'valgt retning (inn/ut) og beskrivelsen du eventuelt skriver. Beskrivelsen er samme felt som bokføres på bilaget.':
    'selected direction (in/out) and any description you enter. The description is the same field posted on the voucher.',
  'Oppfølgingssvar:': 'Follow-up answers:',
  'holdes i minnet i høyst ti minutter mens du svarer, og lagres ikke. Navn, datoer og valuta godtas bare når de står i selve dokumentet.':
    'kept in memory for at most ten minutes while you answer, and never stored. Names, dates, and currencies are accepted only when they appear in the document itself.',
  'Analyse, Dyp KI-analyse og KI-revisor': 'Analysis, Deep AI analysis, and AI auditor',
  'Bakgrunnslesing på «Lite» i Norge, sammendrag og sletting av lagrede analyser':
    'Background reading on "Lite" in Norway, summaries, and deleting saved analyses',
  'Bakgrunnslesing i Analyse:': 'Background reading in Analysis:',
  'når KI er på, leses bilagsmetadata i valgt periode (dato, beløp, konto, beskrivelse og motpartsnavn, aldri PDF/bilder) alltid på «Lite» i Norge. Korte sammendrag og merker lagres i EØS så bilag bare leses en gang.':
    'when AI is on, voucher metadata for the chosen period (date, amount, account, description, and counterparty name, never PDFs or images) is always processed on "Lite" in Norway. Short summaries and tags are cached in the EEA so each voucher is read only once.',
  'Dyp KI-analyse:': 'Deep AI analysis:',
  'startes manuelt av en med skrivetilgang og kjører på valgt KI-nivå med et sammenstilt tallsammendrag. Alle diagrammer fylles rett fra bøkene, og rapporten mellomlagres i EØS til tallene endres.':
    'started manually by someone with write access and runs at your chosen AI level using an aggregated summary of figures. All charts are populated straight from the ledger, and the report is cached in the EEA until figures change.',
  'KI-revisor:': 'AI auditor:',
  'kjører først faste regelkontroller, og sender funn og sammendrag på valgt nivå for å forklare og prioritere. Ikke revisjon etter revisorloven, og endrer aldri regnskapet. Funn merket «Dette er riktig» utelates senere.':
    'first runs deterministic rule checks, then sends findings and a summary at your chosen level to explain and prioritise them. Not a statutory audit under the Auditors Act, and never modifies your books. Findings marked "This is correct" are omitted in future runs.',
  'Slå av eller slett:': 'Turn off or delete:',
  'skru av KI under': 'turn off AI under',
  ', eller slett alle lagrede KI-analyser nederst på':
    ', or delete all saved AI analyses at the bottom of',
  'uten å røre regnskapet.': 'without touching your books.',
  'Egen KI-assistent via API-nøkkel (ChatGPT, Claude eller lokal modell)':
    'Your own AI assistant via API key (ChatGPT, Claude, or a local model)',
  'Assistenten henter selv, med godkjenning for alt som forlater Myntos':
    'Your assistant fetches data directly, with approval required for everything leaving Myntos',
  'Gir du din egen assistent en nøkkel under': 'If you give your own assistant a key under',
  'Innstillinger for selskapet → Tilgang → Inviter en KI':
    'Company settings → Access → Invite an AI',
  'Innstillinger for selskapet → KI i Myntos': 'Company settings → AI in Myntos',
  ', er det assistenten som henter regnskapet, og modellen du valgte avgjør hvor dataene havner. En lokal modell holder dem hos deg.':
    ', the assistant fetches the books itself, and the model you chose determines where the data goes. A local model keeps it with you.',
  'Du velger selv rettighetene per nøkkel. Sending til Skatteetaten, PSD2-bankdata og lesing av mottatte e-poster i Innboks venter på deg under':
    'You choose the permissions for each key. Submissions to Skatteetaten, PSD2 bank data, and reading received emails in Inbox wait for you under',
  '(for PSD2 og Innboks-e-post kan du godkjenne fremover), og ingen nøkkel kan flytte penger eller endre kontonummer.':
    '(for PSD2 and Inbox emails you can approve ongoing access), and no key can move money or change bank account numbers.',
  'Vanlige spørsmål om KI i Myntos': 'Frequently asked questions about AI in Myntos',
  'Trenes noen modeller på regnskapet mitt, eller forlater data EU?':
    'Are any models trained on my books, or does data leave the EU?',
  'Nei. Ingen innebygde KI-nivåer trener på dataene dine, og all behandling skjer i Norge og EU/EØS. På «Ultra» brukes Google Gemini på Vertex AI i EU-multiregion med flyktig RAM-buffer uten disklagring og uten websøk. Full oversikt står i':
    'No. No built-in AI levels train on your data, and all processing stays within Norway and the EU/EEA. "Ultra" runs Google Gemini on Vertex AI in the EU multi-region using a volatile RAM buffer with no disk storage and no web search. Full details are in the',
  'Hvorfor inngår «Ultra» bare i KI Pro og KI Ekspert?':
    'Why is "Ultra" included only in AI Pro and AI Expert?',
  '«Lite», «Medium» og «Smart» kjører åpne modeller, mens «Ultra» kjører en lukket toppmodell (Google Gemini på Vertex AI i EU) med høyere kostnad per svar. Derfor inngår «Ultra» kun i':
    '"Lite", "Medium", and "Smart" run open-weights models, whereas "Ultra" runs a closed-weights flagship model (Google Gemini on Vertex AI in the EU) with a higher cost per response. Therefore "Ultra" is included only in',
  'KI Pro': 'AI Pro',
  'KI Ekspert': 'AI Expert',
  'Trenger jeg en KI-plan for å få full funksjonalitet i Myntos?':
    'Do I need an AI plan to get full functionality in Myntos?',
  'Nei. Hele regnskapsprogrammet og alle KI-verktøy virker uten plan på nivået «Lite». Ukekvoten på en KI-plan dekker løpende driftskostnader for betalt KI og direkte bankintegrasjon (PSD2). Du kan også':
    'No. The entire accounting program and all AI tools work without a plan on the "Lite" level. The weekly quota on an AI plan covers ongoing operating costs for paid AI and direct bank integration (PSD2). You can also',
  'selvhoste egne modeller': 'self-host your own models',
  'gratis.': 'for free.',
  'Kan jeg slå av KI helt, eller slette lagrede KI-analyser?':
    'Can I turn AI off completely, or delete saved AI analyses?',
  'Ja. Slå av KI under': 'Yes. Turn off AI under',
  ', så forlater ingenting Myntos. Lagrede analyser kan slettes når som helst nederst på':
    ', and nothing leaves Myntos. Saved analyses can be deleted at any time at the bottom of',
  'uten å påvirke regnskapet.': 'without affecting your books.',
  'Hvordan faktureres en KI-plan, og er det bindingstid?':
    'How is an AI plan invoiced, and is there a lock-in period?',
  'Månedlig faktura fra Lindeman Technologies AS som EHF eller PDF, helt uten bindingstid. Bytt plan eller avslutt når du vil på':
    'Monthly invoice from Lindeman Technologies AS via EHF or PDF, with no lock-in period. Switch plans or cancel anytime on',
  'Månedlig eller årlig faktura fra Lindeman Technologies AS som EHF eller PDF, helt uten bindingstid (1 måned gratis ved årsbetaling). Bytt plan eller avslutt når du vil på':
    'Monthly or yearly invoice from Lindeman Technologies AS via EHF or PDF, with no lock-in period (1 month free on yearly billing). Switch plans or cancel anytime on',
  '. Er ukekvoten brukt opp, svarer «Lite» resten av uken.':
    '. If the weekly quota runs out, "Lite" answers for the rest of the week.',
  'Kan jeg bruke min egen KI-modell eller selvhostet server?':
    'Can I use my own AI model or self-hosted server?',
  'Ja. Under': 'Yes. Under',
  'kobler du til egen OpenAI-kompatibel server (Ollama, vLLM) eller egen Løynd-nøkkel til 0 kr. Se':
    'you can connect your own OpenAI-compatible server (Ollama, vLLM) or your own Løynd key for NOK 0. See the',
  selvhostingsguiden: 'self-hosting guide',
  'Er «KI-revisor» det samme som revisjon etter revisorloven?':
    'Is "AI auditor" the same as a statutory audit?',
  'Nei. «KI-revisor» kombinerer regelkontroller med en KI-gjennomgang for å hjelpe deg å prioritere kontroller. Den kan ta feil og endrer aldri noe i regnskapet.':
    'No. "AI auditor" combines rule checks with an AI review to help you prioritise checks. It can make mistakes and never changes anything in your books.',
  'Slå KI av eller på for selskapet': 'Turn AI on or off for the company',
  'Bryteren ligger under': 'The toggle is located under',
  'Administrer KI-plan': 'Manage AI plan',
  'for å bruke KI-chat, velge en KI-plan eller slå KI av eller på for selskapet ditt.':
    'to use AI chat, choose an AI plan, or turn AI on or off for your company.',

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

  // --- /planer/ ---
  'KI-planer: Start, Pluss, Pro og Ekspert | Myntos':
    'AI plans: Start, Plus, Pro, and Expert | Myntos',
  'Valgfrie KI-planer': 'Optional AI plans',
  'Velg riktig KI-plan for selskapet': 'Choose the right AI plan for your company',
  'Myntos er bygget med fokus på': 'Myntos is built with a focus on',
  'personvern og sikker KI': 'privacy and secure AI',
  'i Norge og EU/EØS. Planene gir sterkere KI-modeller og større ukekvote, mens hele regnskapsprogrammet og nivået «Lite» alltid koster':
    'in Norway and the EU/EEA. Plans give you stronger AI models and a larger weekly quota, while the entire accounting program and the "Lite" level always cost',
  '. Du kan også selvhoste egne modeller uten plan.':
    '. You can also self-host your own models without a plan.',
  'Avslutt abonnement': 'Cancel subscription',
  'KI Start': 'AI Start',
  '/ md eks. mva': '/ mo excl. VAT',
  '61,25 kr inkl. mva': 'NOK 61.25 incl. VAT',
  'Standard ukekvote': 'Standard weekly quota',
  'Nullstilles hver mandag': 'Resets every Monday',
  'For enkel og moderat bruk av sterkere KI.': 'For light and moderate use of stronger AI.',
  'Tilgang til «Medium» og «Smart» i Norge og EU':
    'Access to "Medium" and "Smart" in Norway and the EU',
  '«Lite» svarer automatisk videre hvis ukekvoten når 0 %':
    '"Lite" automatically takes over if the weekly quota reaches 0%',
  'Velg KI Start': 'Choose AI Start',
  'Logg inn for å velge': 'Sign in to choose',
  'KI Pluss': 'AI Plus',
  '186,25 kr inkl. mva': 'NOK 186.25 incl. VAT',
  '5× ukekvote': '5× weekly quota',
  'For jevn bruk av KI i den daglige driften.': 'For steady AI use in daily operations.',
  'Velg KI Pluss': 'Choose AI Plus',
  '498,75 kr inkl. mva': 'NOK 498.75 incl. VAT',
  '15× ukekvote': '15× weekly quota',
  'For selskaper som bruker KI aktivt og vil ha «Ultra».':
    'For companies using AI actively and wanting "Ultra".',
  'Tilgang til «Medium», «Smart» og lukket toppmodell «Ultra» i EU':
    'Access to "Medium", "Smart", and closed-weights flagship "Ultra" in the EU',
  'Velg KI Pro': 'Choose AI Pro',
  '2 498,75 kr inkl. mva': 'NOK 2,498.75 incl. VAT',
  '80× ukekvote': '80× weekly quota',
  'For større, KI-drevne selskaper med høyt volum.':
    'For larger, AI-driven companies with high volume.',
  'Velg KI Ekspert': 'Choose AI Expert',
  'Bekreft KI-plan': 'Confirm AI plan',
  Plan: 'AI plan',
  Nå: 'Now',
  Videre: 'Ongoing',
  'Faktura-e-post (PDF)': 'Invoice email (PDF)',
  'Jeg bekrefter fullmakt for': 'I confirm authority to act for',
  'og godtar': 'and accept the',
  'vilkårene for KI-planer': 'AI plan terms',
  'Bekreft bestilling': 'Confirm order',
  'Fakturaer for KI-plan': 'AI plan invoices',
  'Fakturanr.': 'Invoice no.',
  'Plan og periode': 'Plan & period',
  Levering: 'Delivery',
  'Personvern, sikker KI og felles vilkår': 'Privacy, secure AI, and shared terms',
  'Personvern og sikker KI': 'Privacy & secure AI',
  'Inkludert i alle planer: sikkert personvern, ingen modelltrening og ingen bindingstid':
    'Included in every plan: strong privacy, no model training, and no lock-in',
  'Alltid i Norge og EU/EØS.': 'Always in Norway and the EU/EEA.',
  '«Lite» kjører på norske servere, og alle større modeller (inkludert bildelesing på valgt nivå) kjører utelukkende innenfor Norge og EU/EØS.':
    '"Lite" runs on Norwegian servers, and all larger models (including image reading at the chosen level) run exclusively within Norway and the EU/EEA.',
  'Ingen modelltrening eller lagring.': 'No model training or storage.',
  'Regnskapstallene og bilagene dine brukes aldri til å trene modeller og lagres ikke på disk hos KI-leverandørene.':
    'Your accounting figures and vouchers are never used to train models and are never stored on disk by AI providers.',
  'Trygg KI under din kontroll.': 'Safe AI under your control.',
  'Myntos regner ut alle beløp selv, ingenting bokføres uten ditt ja, og KI kan slås helt av for selskapet når som helst.':
    'Myntos calculates all amounts itself, nothing is posted without your approval, and AI can be turned off completely for your company at any time.',
  'Ingen bindingstid.': 'No lock-in.',
  'Bytt plan eller avslutt abonnementet når du vil, med månedlig norsk faktura og uten lagrede kortopplysninger.':
    'Switch plans or cancel your subscription whenever you like, with a monthly Norwegian invoice and no stored card details.',
  'Slik fungerer KI-planene': 'How AI plans work',
  'Full funksjonalitet uten plan': 'Full functionality without a plan',
  'Hele regnskapsprogrammet virker uten plan': 'The entire accounting program works without a plan',
  'Direkte PSD2-bankkobling (ZTL Payment, 90 norske banker)':
    'Live PSD2 bank connection (ZTL Payment, 90 Norwegian banks)',
  'Slik beregnes ukekvoten': 'How the weekly quota is calculated',
  'Kvoten dekker løpende driftskostnader': 'The quota covers ongoing operating costs',
  'Ukekvoten reflekterer løpende kostnader for selskapet, først og fremst betalt KI-bruk (inkludert «Ultra» i EU på':
    'The weekly quota reflects ongoing costs for your company, primarily paid AI usage (including "Ultra" in the EU on',
  '), samt direkte bankintegrasjon (PSD2).':
    '), as well as direct bank integration (PSD2).',
  'Du kan selvhoste egne modeller': 'You can self-host your own models',
  'Vil du kjøre egne åpne modeller uten KI-plan? Koble til en selvhostet server (Ollama, vLLM m.fl.) under':
    'Want to run your own open-weights models without an AI plan? Connect a self-hosted server (Ollama, vLLM, etc.) under',
  'eller følg': 'or follow the',
  'guiden for selvhosting': 'self-hosting guide',
  'Månedlig norsk faktura, uten kort og uten bindingstid.':
    'Monthly Norwegian invoice, no card and no lock-in.',
  'KI-planer faktureres månedlig fra Lindeman Technologies AS etter bokføringsforskriften § 5-1, som e-faktura (EHF) når selskapet kan motta EHF og som PDF på e-post.':
    'AI plans are invoiced monthly by Lindeman Technologies AS in accordance with the Bookkeeping Regulation § 5-1, delivered as an e-invoice (EHF) when the company accepts EHF and as a PDF by email.',
  'Norsk faktura, månedlig eller årlig, uten lagrede kort.':
    'Norwegian invoice, monthly or yearly, with no stored cards.',
  'KI-planer og eventuelle påløpte PSD2-betalingsgebyrer (fra 100 kr eks. mva) faktureres fra Lindeman Technologies AS etter bokføringsforskriften § 5-1, som e-faktura (EHF) når selskapet kan motta EHF og som PDF på e-post.':
    'AI plans and any accrued PSD2 payment fees (from NOK 100 excl. VAT) are invoiced by Lindeman Technologies AS under the Bookkeeping Regulation § 5-1, delivered as an e-invoice (EHF) when the company accepts EHF and as a PDF by email.',
  '. Velg månedlig faktura uten bindingstid, eller betal årlig og få':
    '. Choose monthly invoicing with no lock-in, or pay yearly and get',
  '1 måned gratis': '1 month free',
  Faktureringsintervall: 'Billing interval',
  '1 mnd gratis': '1 month free',
  'Månedlig faktura uten bindingstid. Bytt til årsbetaling når du vil for 1 måned gratis.':
    'Monthly invoice with no lock-in. Switch to yearly billing anytime for 1 month free.',
  'Spar 49 kr i året (1 mnd gratis)': 'Save NOK 49 per year (1 month free)',
  'Spar 149 kr i året (1 mnd gratis)': 'Save NOK 149 per year (1 month free)',
  'Spar 399 kr i året (1 mnd gratis)': 'Save NOK 399 per year (1 month free)',
  'Spar 1 999 kr i året (1 mnd gratis)': 'Save NOK 1,999 per year (1 month free)',
  'Hvordan kan vi gi 1 måned gratis ved årsbetaling?':
    'How can we offer 1 month free on yearly billing?',
  'Det er to enkle grunner. For det første betaler vi banken':
    'There are two simple reasons. First, we pay our bank',
  '2,50 kr i gebyr': 'NOK 2.50 in fees',
  'for hver KID-innbetaling vi mottar. Når 12 måneder samles på samme årsfaktura i stedet for 12 enkeltfakturaer, sparer vi 11 KID-transaksjoner (27,50 kr) og mindre fakturaadministrasjon.':
    'for every incoming KID payment we receive. Grouping 12 months into a single yearly invoice instead of 12 individual invoices saves 11 KID transactions (NOK 27.50) and invoicing overhead.',
  'For det andre regner vi med at de fleste selskaper har både rolige og travle uker gjennom et år, slik at snittbruken over 12 måneder ikke ligger på 100 % av ukekvoten hver eneste uke. Begge besparelsene gir vi rett tilbake som en gratis måned.':
    'Second, we expect most companies to have both quiet and busy weeks over a year, so average usage across 12 months does not stay at 100% of the weekly quota every single week. We pass both savings straight back as one month free.',
  'Månedlig eller årlig uten kort.': 'Monthly or yearly with no card.',
  'Velg månedlig faktura uten bindingstid, eller betal årlig for 12 måneder til pris av 11 (1 måned gratis).':
    'Choose monthly invoicing with no lock-in, or pay yearly for 12 months at the price of 11 (1 month free).',
  'Store språkmodeller som kjører på dedikerte europeiske GPU-er og lukkede EU-endepunkter uten trening på kundedata, koster oss direkte per forespørsel og per tekstbit. De fire planene (49 kr, 149 kr, 399 kr og 1 999 kr eks. mva) dekker denne regnekraften med en fast ukekvote som nullstilles hver mandag. Velger du å betale årlig, får du 1 måned gratis (12 måneder til pris av 11), fordi samling i færre fakturaer sparer 11 bankgebyrer på 2,50 kr per KID-innbetaling og fordi snittbruken over et år normalt ligger under 100 % av ukekvoten hver eneste uke.':
    'Large language models running on dedicated European GPUs and closed EU endpoints with zero training on customer data cost us directly per request and per token. The four plans (NOK 49, NOK 149, NOK 399, and NOK 1,999 excl. VAT) cover this compute with a fixed weekly quota that resets every Monday. If you choose yearly billing, you get 1 month free (12 months for the price of 11), because grouping payments saves 11 bank KID fees of NOK 2.50 each and average usage over a year typically stays below 100% of the weekly quota every single week.',
  ', samt direkte PSD2-bankkobling via ZTL Payment (ikke inkludert i prøveperiode; utgående PSD2-betalinger koster 2,50 kr innenlands, 5,00 kr per innenlands lønnstransaksjon og 0 kr utland eks. mva, fakturert månedlig når samlet beløp når 100 kr), uten modelltrening eller bindingstid. Velg månedlig faktura eller betal årlig og få':
    ', plus live PSD2 bank connectivity via ZTL Payment (not included in free trials; outgoing PSD2 payments cost NOK 2.50 domestic, NOK 5.00 per domestic payroll transaction, and NOK 0 international excl. VAT, billed monthly once accrued fees reach NOK 100), with no model training and no lock-in. Choose monthly invoicing or pay yearly and get',
  'Prisen er den som står ved planen, med 25 % merverdiavgift, og faktureres enten månedlig eller årlig på forskudd (årsbetaling gir 12 måneder til pris av 11, altså 1 måned gratis) med 14 dagers forfall fra':
    'The price is the amount shown next to the plan, plus 25% VAT, invoiced either monthly or yearly in advance (yearly billing gives 12 months for the price of 11, i.e. 1 month free) with 14-day payment terms from',
  'Du kan bytte plan, bytte mellom månedlig og årlig fakturering eller si opp abonnementet når som helst uten bindingstid utover allerede påbegynt fakturaperiode. Oppgraderer du til en større plan midt i en måned eller et år, gjelder den høyere ukekvoten med en gang og mellomlegget (forholdsmessig for gjenstående dager i en årsperiode) faktureres umiddelbart. Bytter du fra månedlig til årlig fakturering, starter en ny 12-måneders periode med fradrag for ubrukt del av påbegynt måned. Bytter du til en rimeligere plan eller fra årlig til månedlig, gjelder endringen fra neste fakturaperiode uten ekstra kostnad nå. Ved oppsigelse beholder selskapet planen ut inneværende fakturaperiode, og det utstedes ingen ny faktura. Allerede påbegynt periode og mellomlegg ved oppgradering refunderes ikke.':
    'You can switch plans, change between monthly and yearly billing, or cancel your subscription at any time with no lock-in beyond the billing period already started. Upgrading mid-month or mid-year applies the higher weekly quota immediately and bills the difference (pro-rata for remaining days in a yearly period) right away. Switching from monthly to yearly starts a new 12-month period with a pro-rata credit for the unused portion of the running month. Switching to a lower plan or from yearly to monthly takes effect from the next billing period at no extra cost now. Upon cancellation, the company keeps the plan until the end of the current billing period and no further invoice is issued. Started periods and upgrade differences are non-refundable.',
  'Om KI, nivåer og personvern': 'About AI, levels & privacy',
  '0 kr for regnskapsprogrammet': 'NOK 0 for the accounting program',

  // Dynamic /planer/ JS strings (planer.astro & lib/kiplan.ts)
  'Kvote igjen denne uken i prosent': 'Remaining weekly quota in percent',
  'Kvote igjen denne måneden i prosent': 'Remaining monthly quota in percent',
  Avsluttes: 'Cancelling',
  'Eget faktureringsselskap: ingen faktura eller EHF sendes.':
    'Internal billing company: no invoice or EHF will be sent.',
  'Ingen bindingstid. Avsluttes når som helst uten fakturering.':
    'No lock-in. Cancel at any time with no billing.',
  'Månedlig forskuddsfaktura (EHF/PDF, 14 dagers forfall) fra Lindeman Technologies AS (org.nr. 938 193 045 MVA). Ingen bindingstid; oppsigelse gjelder fra neste periode, og påbegynt periode refunderes ikke.':
    'Monthly advance invoice (EHF/PDF, 14-day payment terms) from Lindeman Technologies AS (org. no. 938 193 045 MVA). No lock-in; cancellation takes effect from the next period, and started periods are non-refundable.',
  'Du må krysse av for at du bekrefter fullmakt og godtar vilkårene før du bestiller.':
    'You must tick the box confirming authority and accepting the terms before ordering.',
  'Bekrefter og aktiverer KI-plan …': 'Confirming and activating AI plan …',
  'Kunne ikke oppdatere planen. Prøv igjen.': 'Could not update the plan. Please try again.',
  'Sender deg til Mollie for å betale …': 'Redirecting you to Mollie to pay …',
  'Ugyldig betalingslenke fra betalingstjenesten.':
    'Invalid payment link from the payment provider.',
  'Kunne ikke avslutte abonnementet. Prøv igjen.':
    'Could not cancel the subscription. Please try again.',
  'Fikk ikke sjekket betalingen. Last siden på nytt om litt.':
    'Could not check the payment. Reload the page shortly.',
  'Mollie har ikke bekreftet betalingen ennå. Måneden kommer på plass av seg selv når de gjør det. Last siden på nytt om litt.':
    'Mollie has not confirmed the payment yet. The month will activate automatically once they do. Reload the page shortly.',
  'Venter på at Mollie bekrefter betalingen …': 'Waiting for Mollie to confirm the payment …',
  'Du avbrøt betalingen, og ingenting er trukket.':
    'You cancelled the payment, and nothing was charged.',
  'Betalingen ble ikke fullført i tide, og ingenting er trukket. Prøv igjen under.':
    'The payment was not completed in time, and nothing was charged. Try again below.',
  'Betalingen gikk ikke gjennom, og ingenting er trukket. Prøv igjen under.':
    'The payment did not go through, and nothing was charged. Try again below.',
  'Selskapet har ingen KI-plan nå. «Lite» er alltid med, uten grense.':
    'The company does not have an AI plan right now. "Lite" is always included, with no limit.',
  'KI-planer tilbys ikke i denne installasjonen av Myntos.':
    'AI plans are not offered on this installation of Myntos.',
  'Sending feilet (PDF klar her)': 'Delivery failed (PDF ready here)',
  'Levert som EHF': 'Delivered via EHF',
  'Sendt som EHF': 'Sent via EHF',
  'Sendt på e-post': 'Sent by email',
  'Klar for nedlasting': 'Ready to download',
  '0 kr (ingen faktura)': 'NOK 0 (no invoice)',
  '0 kr / md (ingen faktura)': 'NOK 0 / mo (no invoice)',
  '0 kr nå': 'NOK 0 now',
  '0 kr nå (allerede fakturert denne perioden)': 'NOK 0 now (already invoiced this period)',
  'Fortsett abonnementet': 'Resume subscription',

  // --- /priser/ ---
  'Priser: gratis regnskapsprogram, 0 kr for alltid | Myntos':
    'Pricing: free Norwegian bookkeeping software, NOK 0 forever | Myntos',
  '0 kr. Alltid.': 'NOK 0. Always.',
  'Regnskapsprogrammet er ikke en prøveperiode eller et startnivå du vokser ut av. Myntos finnes fordi regnskapet til et lite norsk selskap ikke burde ha en prisliste. Det eneste du kan betale for, er valgfrie planer for større KI-modeller og direkte PSD2-bankkobling, og de er et valg, ikke en forutsetning.':
    'The accounting program is not a trial or a starter tier you outgrow. Myntos exists because keeping the books for a small Norwegian company should not come with a price list. The only thing you can pay for is optional plans for larger AI models and live PSD2 bank integration, and they are a choice, not a requirement.',
  'kr / md': 'NOK / mo',
  'Ingen betalingsopplysninger. Ingen bindingstid. Ingenting å si opp.':
    'No payment details. No lock-in. Nothing to cancel.',
  'Og ingen som kjøper dataene dine på veien.': 'And nobody buying your data along the way.',
  'Myntos hos oss': 'Myntos hosted by us',
  'Hele regnskapsprogrammet, for alle, også KI-en.':
    'The entire accounting program, for everyone, including AI.',
  'Ubegrenset føring av inn- og utbetalinger': 'Unlimited incoming and outgoing payment entries',
  'KI som leser bilag og fyller ut faktura, på nivået «Lite»':
    'AI that reads receipts and drafts invoices, on the "Lite" level',
  'Bilagsarkiv med PDF-er og bilder': 'Voucher archive with PDFs and images',
  'Faktura med KID og 100 % gratis EHF over Peppol (sending og mottak)':
    'Invoices with KID and 100% free EHF over Peppol (sending and receiving)',
  'Lønn med a-melding, timelister, prosjekter, reiseregning og HR':
    'Payroll with A-melding, timesheets, projects, travel expenses, and HR',
  'Bankavstemming (camt.053, OCR og pain.001) og årsavslutning':
    'Bank reconciliation (camt.053, OCR, and pain.001) and year-end closing',
  'Direkte koblinger mot nettbutikk, betaling og kasse (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og webhook)':
    'Live connectors for webshops, payments, and POS (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, and webhook)',
  'Flere brukere med roller': 'Multiple users with roles',
  'Så mange selskaper du vil på samme konto': 'As many companies as you want on one account',
  'Database og dokumentlager i EØS.': 'Database and document storage in the EEA.',
  Selvdrift: 'Self-hosting',
  'Vil du heller kjøre det selv, koster det oss ingenting og deg ingenting.':
    'If you prefer to run it yourself, it costs us nothing and it costs you nothing.',
  'Hele kildekoden er offentlig': 'All source code is publicly available',
  'Din database, ditt dokumentlager': 'Your database, your document storage',
  'Ingen avtale med oss i det hele tatt': 'No agreement with us at all',
  'Les mer': 'Read more',
  'Krever at du drifter det selv.': 'Requires you to operate it yourself.',
  'Innlevering til staten': 'Statutory filings',
  'Innsending er hele poenget med et norsk regnskapsprogram, og den koster det samme som resten.':
    'Filing is the whole point of Norwegian accounting software, and it costs the same as the rest.',
  'Skattemelding med næringsspesifikasjon for AS og ENK':
    'Tax return with business specification for AS and ENK',
  'MVA-melding kontrollert hos Skatteetaten': 'VAT return validated with Skatteetaten',
  'A-melding (A02/A03/A07) for lønn og arbeidsgiveravgift':
    "A-melding (A02/A03/A07) for payroll and employer's NIC",
  'Aksjonærregisteroppgave (RF-1086) fra aksjeeierboken':
    'Shareholder register return (RF-1086) from the shareholder register',
  'Årsregnskap (RR-0002) til Regnskapsregisteret': 'Annual accounts (RR-0002) to Regnskapsregisteret',
  'SAF-T-eksport på Skatteetatens format': "SAF-T export in Skatteetaten's format",
  'Se hva som virker': 'See what works',
  'Du sender selv med ID-porten eller Altinn-systembruker, slik myndighetene krever.':
    'You file directly with ID-porten or an Altinn system user, as required by the authorities.',
  'Valgfritt tillegg': 'Optional add-on',
  'Valgfritt: større KI-modeller og direkte bankkobling':
    'Optional: larger AI models and live bank connection',
  'Hele regnskapsprogrammet, nivået «Lite» og filbasert bankavstemming (camt.053, OCR og pain.001) virker alltid til 0 kr uten plan, og du kan':
    'The entire accounting program, the "Lite" level, and file-based bank reconciliation (camt.053, OCR, and pain.001) always work for NOK 0 without a plan, and you can',
  'til 0 kr. En betalt plan gir større åpne modeller i Norge og EU («Medium» og «Smart»), lukket toppmodell «Ultra» i EU på':
    'for NOK 0. A paid plan provides larger open-weights models in Norway and the EU ("Medium" and "Smart"), the closed-weights flagship model "Ultra" in the EU on',
  '49 kr / md': 'NOK 49 / mo',
  '49 kr eks. mva, 61,25 kr med mva, i måneden.':
    'NOK 49 excl. VAT, NOK 61.25 incl. VAT, per month.',
  'Standard ukekvote på «Medium» og «Smart»': 'Standard weekly quota on "Medium" and "Smart"',
  'Kvoten nullstilles hver mandag, og «Lite» svarer ellers':
    'The quota resets every Monday, and "Lite" answers otherwise',
  'Se KI Start': 'See AI Start',
  '149 kr / md': 'NOK 149 / mo',
  '149 kr eks. mva, 186,25 kr med mva, i måneden.':
    'NOK 149 excl. VAT, NOK 186.25 incl. VAT, per month.',
  '5× ukekvote på «Medium» og «Smart»': '5× weekly quota on "Medium" and "Smart"',
  'Se KI Pluss': 'See AI Plus',
  '399 kr / md': 'NOK 399 / mo',
  '399 kr eks. mva, 498,75 kr med mva, i måneden.':
    'NOK 399 excl. VAT, NOK 498.75 incl. VAT, per month.',
  '15× ukekvote på «Medium», «Smart» og «Ultra»': '15× weekly quota on "Medium", "Smart", and "Ultra"',
  'Se KI Pro': 'See AI Pro',
  '1 999 kr / md': 'NOK 1,999 / mo',
  '1 999 kr eks. mva, 2 498,75 kr med mva, i måneden.':
    'NOK 1,999 excl. VAT, NOK 2,498.75 incl. VAT, per month.',
  '80× ukekvote på «Medium», «Smart» og «Ultra»': '80× weekly quota on "Medium", "Smart", and "Ultra"',
  'Se KI Ekspert': 'See AI Expert',
  Personvernløfte: 'Privacy promise',
  '0 kr, og du er ikke varen': 'NOK 0, and you are not the product',
  'Når noe er gratis, er spørsmålet med rette hva som betales med i stedet. Her er svaret: ingenting. Regnskapet ditt er ikke en inntektskilde for oss, og det er det aldri meningen at det skal bli.':
    'When something is free, it is fair to ask what pays for it instead. Here is the answer: nothing hidden. Your books are not a revenue stream for us, and they are never meant to become one.',
  'Vi selger aldri dataene dine.': 'We never sell your data.',
  'Ikke til noen, ikke i noen form, ikke til noen pris.':
    'Not to anyone, not in any form, not at any price.',
  'Ingen deling eller «bransjeinnsikt».': 'No sharing or "industry insights".',
  'Heller ikke anonymisert eller aggregert.': 'Not even anonymised or aggregated.',
  'Ingen annonser og ingen sporing.': 'No ads and no tracking.',
  'Myntos laster ingen analyseverktøy, annonseskript eller sporingsskript, verken på offentlige sider eller inne i regnskapet (se':
    'Myntos loads no analytics tools, ad scripts, or tracking scripts, neither on public pages nor inside your books (see the',
  'Ingen modelltrening.': 'No model training.',
  'Tallene dine trener ingen modeller, verken våre eller andres.':
    'Your figures never train any models, neither ours nor anyone else’s.',
  'E-posten din blir ikke videresolgt.': 'Your email address is never resold.',
  'Brukes bare til kontoen din.': 'Used solely for your account.',
  'Alt driftes i Norge og EU/EØS.': 'Everything runs in Norway and the EU/EEA.',
  'Databehandlere har ingen rett til egen bruk. Valgfrie':
    'Data processors have no right to use your data for their own purposes. Optional',
  'faktureres månedlig via EHF og PDF uten lagrede kortopplysninger.':
    'are invoiced monthly via EHF and PDF with no stored card details.',
  'Hva koster Myntos?': 'What does Myntos cost?',
  'Blir noe av det jeg bruker plutselig en betalt funksjon?':
    'Will something I use suddenly become a paid feature?',
  'Nei. Det som er gratis i dag, forblir gratis, også KI-en på nivået «Lite», EHF over Peppol, manuell bankavstemming (camt.053, OCR/camt.054 og pain.001) og alle lovpålagte innleveringer. Valgfrie betalte planer dekker løpende eksterne driftskostnader for større KI-modeller og direkte PSD2-bankkobling via ZTL Payment. Du kan også selvhoste Myntos og egne KI-modeller gratis.':
    'No. What is free today stays free, including the "Lite" AI level, EHF over Peppol, manual bank reconciliation (camt.053, OCR/camt.054, and pain.001), and all statutory filings. Optional paid plans cover ongoing external operating costs for larger AI models and live PSD2 bank integration via ZTL Payment. You can also self-host Myntos and your own AI models for free.',
  'Hva er en KI-plan?': 'What is an AI plan?',
  'Et valgfritt månedlig abonnement fra 49 kr/md eks. mva som gir sterkere KI-modeller med fokus på personvern og sikker KI («Medium» og «Smart» i Norge og EU, samt «Ultra» i EU på KI Pro og KI Ekspert) og direkte PSD2-bankkobling via ZTL Payment (90 norske banker, sanntidssaldo, automatisk synk og BankID-betalinger). Ukekvoten nullstilles hver mandag og gjenspeiler løpende eksterne kostnader for selskapet. Hele regnskapsprogrammet, EHF over Peppol, «Lite» og filbasert bankavstemming (camt.053 / OCR / pain.001) virker alltid til 0 kr uten bindingstid.':
    'An optional monthly subscription from NOK 49/mo excl. VAT that provides stronger AI models focused on privacy and secure AI ("Medium" and "Smart" in Norway and the EU, plus "Ultra" in the EU on AI Pro and AI Expert) and live PSD2 bank integration via ZTL Payment (90 Norwegian banks, live balances, automatic sync, and BankID payments). The weekly quota resets every Monday and reflects ongoing external costs for the company. The entire accounting program, EHF over Peppol, "Lite", and file-based bank reconciliation (camt.053 / OCR / pain.001) always work for NOK 0 with no lock-in.',
  'Hva med innlevering til Altinn og Skatteetaten?':
    'What about filing to Altinn and Skatteetaten?',
  'Også 0 kr. Innsending er hele poenget med et norsk regnskapsprogram, og et lovpålagt skjema er ikke noe å ta ekstra betalt for.':
    'Also NOK 0. Filing is the entire point of a Norwegian accounting program, and a statutory return is not something to charge extra for.',
  'Kan jeg kjøre Myntos selv?': 'Can I run Myntos myself?',
  'Ja. Kildekoden er offentlig, og du kan drifte den på egen infrastruktur uten å betale oss noe, og uten å ha noen avtale med oss i det hele tatt. Da står du selv for drift, sikkerhetskopier og oppdateringer. Lisensen, Elastic License 2.0, lar deg kjøre og endre koden, men ikke tilby Myntos som en tjeneste til andre.':
    'Yes. The source code is publicly available, and you can host it on your own infrastructure without paying us anything or having any agreement with us at all. You then handle operations, backups, and updates yourself. The licence, Elastic License 2.0, lets you run and modify the code, but not offer Myntos as a hosted service to others.',
  'Hvis det er gratis, er det jeg som er produktet?':
    'If it is free, am I the product?',
  'Nei. Vi selger ikke dataene dine, vi deler dem ikke med noen, og vi bruker dem ikke til annonser, videresalg, «bransjeinnsikt» eller modelltrening. Regnskapet ditt er ditt. De eneste andre som ser noe, er leverandørene som lagrer og behandler dataene på våre vegne i EØS, og de har ingen rett til å bruke dem til noe eget.':
    'No. We do not sell your data, we do not share it with anyone, and we do not use it for ads, resale, "industry insights", or model training. Your books belong to you. The only other parties touching anything are the providers storing and processing data on our behalf in the EEA, and they have no right to use it for their own purposes.',
  'Hva er haken?': 'What is the catch?',
  'Det banken tar': 'What the banks charge',
  'Regnskapet koster 0 kr, men bedriftskontoen gjør det sjelden. Hva bankene tar for nettbank, og for å koble kontoen til et regnskapsprogram, har vi samlet på en egen side, med kilde og dato på hvert tall.':
    'Accounting costs NOK 0, but a business bank account rarely does. What Norwegian banks charge for online banking and accounting integrations is collected on a separate page, with source and date on every figure.',
  'Se bankpriser for bedrift': 'See business bank pricing',
  'Det de andre tar': 'What the others charge',
  'Se sammenligningene': 'See the comparisons',

  // --- /tilbakemelding/ ---
  'Tilbakemelding: meld feil og ønsker | Myntos':
    'Feedback: report bugs and requests | Myntos',
  'Si fra om feil, forbedringer og ønsker': 'Report bugs, improvements, and requests',
  'Det meste som blir bedre i Myntos, blir det fordi noen sa fra. Du trenger ikke være logget inn, og vi lagrer ikke hvem du er med mindre du selv skriver inn e-post for å få svar.':
    'Most things that get better in Myntos improve because someone spoke up. You do not need to sign in, and we do not store who you are unless you choose to enter an email address for a reply.',
  'Din tilbakemelding': 'Your feedback',
  Kontakt: 'Contact',
  'Svar fra Myntos': 'Reply from Myntos',
  'Trekk tilbake': 'Withdraw',
  'Noe virker ikke som det skal': 'Something is not working properly',
  'Noe virker, men kunne vært bedre': 'Something works, but could be better',
  'Noe Myntos ikke gjør ennå': 'Something Myntos does not do yet',
  'Skriv hva du trykket på og hva du ventet skulle skje. Ikke skriv navn, beløp eller annet fra regnskapet. Minst 10 tegn.':
    'Describe what you clicked and what you expected to happen. Do not include names, amounts, or other data from your books. At least 10 characters.',
  'E-post hvis du vil ha svar direkte (valgfritt)':
    'Email if you want a direct reply (optional)',
  'La feltet stå tomt hvis du vil være helt anonym. Skriver du e-post her, er det bare den som drifter Myntos som ser den, og den publiseres aldri.':
    'Leave blank to stay completely anonymous. If you enter an email here, only the person operating Myntos sees it, and it is never published.',
  'Hvilken side gjaldt det? (valgfritt)': 'Which page was this about? (optional)',
  'Dette er lenken til den. Ta vare på den: med den kan du se svaret vårt, eller trekke tilbake det du skrev. Vi vet ikke hvem du er, så vi kan ikke finne den igjen for deg.':
    'This is the link to your submission. Keep it safe: it lets you view our reply or withdraw what you wrote. We do not know who you are, so we cannot look it up for you.',
  'Vi har lagret e-postadressen din slik at vi kan svare deg direkte. Du kan også ta vare på lenken under for å følge status eller trekke tilbakemeldingen (og e-postadressen) tilbake når som helst.':
    'We saved your email address so we can reply directly. You can also save the link below to follow status or withdraw your feedback (and email address) at any time.',
  'Hva vi lagrer': 'What we store',
  'Teksten, typen og siden du skrev inn': 'The text, type, and page you entered',
  'E-postadressen din, bare hvis du selv velger å skrive den inn':
    'Your email address, only if you choose to enter it',
  'Eventuelt skjermbilde du selv legger ved (renset for EXIF-metadata)':
    'Any optional screenshot you attach (stripped of EXIF metadata)',
  'Vedlagt skjermbilde': 'Attached screenshot',
  'Når den kom, og om den kom fra en person eller en KI-agent':
    'When it arrived, and whether it came from a person or an AI agent',
  'Hva vi ikke lagrer': 'What we do not store',
  'Kontoen din eller hvem du er, selv om du er logget inn':
    'Your account or identity, even if you are signed in',
  'Selskapet du jobber i': 'The company you are working in',
  'IP-adressen din eller nettleseren din': 'Your IP address or browser details',
  'Bare den som drifter Myntos leser tilbakemeldingene, og ingenting publiseres offentlig. Mer i':
    'Only the person operating Myntos reads feedback, and nothing is published publicly. More in the',
  'Bruker du en KI-assistent, kan den sende tilbakemelding selv, uten nøkkel og uten å logge inn. Den finner fremgangsmåten i':
    'If you use an AI assistant, it can send feedback itself without a key or signing in. Instructions are in',

  // Dynamic /tilbakemelding/ JS strings
  'Vi fikk ikke hentet tilbakemeldingen.': 'Could not load the feedback.',
  'Trukket tilbake. Den er slettet hos oss.': 'Withdrawn. It has been deleted from our records.',
  'Vi fikk ikke trukket den tilbake.': 'Could not withdraw the feedback.',
  'Ikke lest ennå': 'Not read yet',
  Lest: 'Read',
  Ferdig: 'Done',
  'Blir ikke gjort': 'Declined',

  // --- HomeAiAgentsSection (ChatGPT, Claude, Gemini & MCP on /) ---
  'Velg KI-assistent for eksempelvisning': 'Choose AI assistant for example preview',
  Eksempelsamtale: 'Example conversation',
  'Hvilke fakturaer er ubetalte?': 'Which invoices are unpaid?',
  'Her er de ubetalte fakturaene dine.': 'Here are your unpaid invoices.',
  '2 ubetalte · 9 500 kr': '2 unpaid · NOK 9,500',
  'Faktura 10002': 'Invoice 10002',
  'Faktura 10003': 'Invoice 10003',
  'Spør om regnskapet ditt': 'Ask about your accounts',
  'Regnskapet ditt. Rett i ChatGPT, Claude og Gemini.':
    'Your accounts. Right in ChatGPT, Claude, and Gemini.',
  'Koble Myntos med OAuth 2.1 og MCP for å spørre om ubetalte fakturaer, leverandørfakturaer, mva og nøkkeltall direkte i din egen KI-assistent.':
    'Connect Myntos with OAuth 2.1 and MCP to ask about unpaid invoices, supplier bills, VAT, and key figures directly in your own AI assistant.',
  'Fungerer med ChatGPT, Claude, Gemini, Cursor og andre MCP-agenter':
    'Works with ChatGPT, Claude, Gemini, Cursor, and other MCP agents',
  'Låst til ett selskap per tilkobling, med tydelig godkjenning før noe sendes ut':
    'Pinned to one company per connection, with explicit approval before anything leaves Myntos',
  'Slått av som standard; innebygd KI i Myntos kjører alltid 100 % i Norge og EU':
    'Off by default; Myntos’s built-in AI always runs 100% in Norway and the EU',
  'Åpne i ChatGPT ↗': 'Open in ChatGPT ↗',
  'Koble til Claude, Gemini og MCP →': 'Connect Claude, Gemini, and MCP →',
  'Inviter din KI →': 'Invite your AI →',
  'Se MCP-oppsett →': 'View MCP setup →',

  // --- Kronel sibling section & banners on /, /funksjoner/, /ki/about/ ---
  'Kommer du fra Kronel, Fiken, Tripletex, PowerOffice Go eller Conta?':
    'Moving from Kronel, Fiken, Tripletex, PowerOffice Go, or Conta?',
  'To søsken fra samme gjeng': 'Two siblings from the same team',
  'Vil du heller ha regnskap helt uten KI?': 'Would you rather keep books completely without AI?',
  'Myntos er laget av de samme menneskene som står bak':
    'Myntos is made by the same people behind',
  '. Velg den arbeidsmåten som passer best for deg, og flytt fritt mellom dem med regnskapsdump når du vil.':
    '. Choose the way of working that suits you best, and move freely between them with an accounting dump whenever you like.',
  'Gratis regnskap med KI og åpent API': 'Free accounting with AI and an open API',
  'Du er her': 'You are here',
  'Innebygd KI i Norge/EU som leser bilag og foreslår føring':
    'Built-in AI in Norway/EU that reads receipts and suggests entries',
  'Åpent REST-API og nøkler for egne integrasjoner og agenter':
    'Open REST API and keys for your own integrations and agents',
  'Full innlevering til Altinn, lønn, EHF og bankavstemming':
    'Full Altinn filing, payroll, EHF invoicing, and bank reconciliation',
  'Eksporter regnskapsdump og flytt rett til Kronel når som helst':
    'Export an accounting dump and move straight to Kronel at any time',
  'Rolig, manuelt og 100 % uten KI': 'Calm, manual, and 100% without AI',
  'Også gratis': 'Also free',
  '100 % uten kunstig intelligens og uten åpent API':
    '100% without artificial intelligence and without an open API',
  'Gratis norsk regnskap med bilag, faktura, mva og årsoppgjør':
    'Free Norwegian accounting with vouchers, invoicing, VAT, and year-end',
  'Laget for deg som vil føre manuelt i ro og mak uten mas':
    'Built for anyone who prefers calm manual bookkeeping without clutter',
  'Leser Myntos-dumpen rett inn med alle PDF-er og bilder':
    'Imports the Myntos dump directly with every PDF and receipt image',
  'Hva er forskjellen på Myntos og Kronel?': 'What is the difference between Myntos and Kronel?',
  'Begge er 100 % gratis norske regnskapsprogrammer fra de samme utviklerne. Myntos har innebygd KI som leser bilag og hjelper med regnskapet, pluss åpent API for egne integrasjoner og agenter. Kronel er søsterprogrammet for deg som vil ha et helt manuelt regnskapsprogram, 100 % uten KI. Du kan flytte regnskapet fritt mellom dem med en regnskapsdump (ZIP) inkludert alle bilagsbilder og PDF-er.':
    'Both are 100% free Norwegian accounting programs from the same developers. Myntos includes built-in AI that reads receipts and assists with bookkeeping, plus an open API for custom integrations and agents. Kronel is our sister program for anyone who wants completely manual bookkeeping, 100% without AI. You can move freely between them with an accounting dump (ZIP) containing every receipt image and PDF.',
  'Sammenlign Myntos og Kronel →': 'Compare Myntos and Kronel →',
  'Myntos bruker KI der det sparer deg tid, men det passer ikke for alle. Ønsker du et rolig og 100 % gratis regnskapsprogram som er helt manuelt og uten kunstig intelligens, kan du prøve søsterprogrammet vårt,':
    'Myntos uses AI where it saves you time, but that is not for everyone. If you want a calm, 100% free accounting program that is completely manual and free of artificial intelligence, try our sister program,',

  // --- /sikkerhet/ and /status/ dynamic strings ---
  'Kunne ikke nå api.myntos.no akkurat nå for å lese live-flagg.':
    'Could not reach api.myntos.no right now to read live flags.',
  'Ikke aktivert': 'Not enabled',
  'Automatiske målinger lagres hvert 5. minutt': 'Automatic checks are recorded every 5 minutes',
  'Myntos API svarer ikke akkurat nå': 'The Myntos API is not responding right now',
  'Oppdater nå': 'Refresh now',
  'Kjerne-API for bokføring, faktura, lønn og regnskap (Norge)':
    'Core API for bookkeeping, invoicing, payroll, and accounting (Norway)',
  'PostgreSQL i Frankfurt (EØS) med løpende sikkerhetskopi':
    'PostgreSQL in Frankfurt (EEA) with continuous backups',
  'Kryptert arkiv for bilag, vedlegg og arbeidskopier (EØS)':
    'Encrypted archive for receipts, attachments, and working copies (EEA)',
  'Innlogging og økter': 'Sign-in and sessions',
  'E-post, Google, Microsoft, BankID og totrinnsbekreftelse (TOTP)':
    'Email, Google, Microsoft, BankID, and two-factor authentication (TOTP)',
  'Sending og mottak av elektroniske fakturaer gjennom EØS-aksesspunkt':
    'Sending and receiving electronic invoices through an EEA access point',
  'ID-porten, Maskinporten, MVA-melding, a-melding, skattemelding og årsregnskap':
    'ID-porten, Maskinporten, VAT return, A-melding, tax return, and annual accounts',
  'Innebygd KI (EØS)': 'Built-in AI (EEA)',
  'Bilagslesing, fakturautkast og regnskapshjelp i Norge og EØS':
    'Receipt reading, invoice drafting, and accounting assistance in Norway and the EEA',
  'Nettside og portaler': 'Website and portals',
  'Ingen måling ennå': 'No checks yet',
  'Alle systemer fungerer normalt': 'All systems operational',
  'Redusert ytelse på deler av tjenesten': 'Degraded performance on parts of the service',
  'Pågående driftsavbrudd': 'Ongoing service outage',
  'Planlagt vedlikehold pågår': 'Scheduled maintenance in progress',
  'Måling pågår': 'Check in progress',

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

  // --- /betalte-tillegg/ (transparent pricing breakdown & free alternatives) ---
  'Hva vi tar betalt for, og hvorfor | Myntos': 'What we charge for, and why | Myntos',
  'Åpenhet om priser': 'Pricing transparency',
  'Alt vi tar betalt for, og hvorfor': 'Everything we charge for, and why',
  'Selve regnskapsprogrammet i Myntos koster': 'The core accounting software in Myntos costs',
  '. Det eneste vi tar betalt for, er tre tjenester der vi selv har direkte løpende kostnader til eksterne leverandører per selskap, per transaksjon eller per bruk. For hvert eneste punkt finnes det et gratis alternativ du kan bruke uten abonnement.':
    '. The only things we charge for are three services where we pay ongoing third-party costs per company, per transaction, or per request. Every single one has a free alternative you can use without a subscription.',
  'Bankintegrasjon (PSD2)': 'Bank integration (PSD2)',
  'Utgående bankbetalinger': 'Outgoing bank payments',
  'Større KI-modeller': 'Larger AI models',
  'Alltid 0 kr': 'Always NOK 0',
  'Direkte bankintegrasjon (PSD2)': 'Direct bank integration (PSD2)',
  'Fra 49 kr/md eks. mva': 'From NOK 49/mo excl. VAT',
  'Kobler selskapets bankkontoer direkte til Myntos (90 norske banker) for automatisk kontoutskrift, sanntidssaldo og direkte betalinger med BankID. Inngår i alle aktive betalte planer (fra KI Start), men er ikke inkludert på gratisplanen eller i gratis prøveperiode.':
    'Connects your company bank accounts directly to Myntos (90 Norwegian banks) for automatic bank statements, real-time balances, and direct BankID payments. Included in every active paid plan (from KI Start), not included on the free tier or in free trials.',
  'Hvorfor vi må ta betalt': 'Why we have to charge',
  'For å koble direkte mot norske banker bruker Myntos den regulerte bankleverandøren ZTL Payment. ZTL tar et':
    'To connect directly to Norwegian banks, Myntos uses the regulated Open Banking provider ZTL Payment. ZTL charges us a',
  'fast månedlig gebyr per tilkoblet selskap': 'fixed monthly fee per connected company',
  ', uansett om selskapet har fem eller fem tusen transaksjoner den måneden. Hvis mange selskaper kobler til på gratisplanen, blir det en fast løpende regning vi ikke kan dekke med 0 kr i inntekt.':
    ', whether that company has five or five thousand transactions that month. If many companies connect on the free tier, it creates a fixed recurring bill we cannot cover on NOK 0 revenue.',
  'Gratis alternativ (0 kr for alltid)': 'Free alternative (NOK 0 forever)',
  'Du kan alltid avstemme banken manuelt uten abonnement. Last ned kontoutskrift (':
    'You can always reconcile your bank manually without a subscription. Download your statement (',
  'eller OCR/': 'or OCR/',
  ') fra nettbanken din og last den opp i Myntos. Det er ingen grense på antall kontoer eller bilag, og selve bankavstemmingen fungerer helt likt.':
    ') from your online bank and upload it to Myntos. There is no limit on accounts or vouchers, and reconciliation works the exact same way.',
  'Gå til manuell bankavstemming': 'Go to manual bank reconciliation',
  'Utgående bankbetalinger via PSD2': 'Outgoing bank payments via PSD2',
  '2,50 kr / 5,00 kr eks. mva': 'NOK 2.50 / NOK 5.00 excl. VAT',
  'Lar deg sende leverandørbetalinger, mva, skatt og lønn direkte til banken fra Myntos, signert med BankID. Krever et aktivt betalt abonnement og at selskapets eier godtar gebyravtalen først.':
    'Lets you send supplier payments, VAT, tax, and payroll directly to your bank from Myntos, signed with BankID. Requires an active paid subscription and an accepted fee agreement from a company owner.',
  'Hver gjennomførte innenlands betaling som sendes gjennom PSD2-leverandøren har et stykkegebyr per transaksjon. Derfor koster det':
    'Every completed domestic payment sent through the PSD2 provider carries a per-transaction fee. That is why it costs',
  'per gjennomført innenlands betaling,': 'per completed domestic payment,',
  'per gjennomført innenlands lønnstransaksjon og': 'per completed domestic salary transaction, and',
  'for utenlandsbetaling (eks. mva). Gebyrene samles opp og faktureres månedlig først når samlet beløp når 100 kr eks. mva. Avbrutte eller avviste betalinger koster 0 kr.':
    'for international payments (excl. VAT). Accrued fees roll over and are invoiced monthly only once the total reaches NOK 100 excl. VAT. Cancelled or rejected payments cost NOK 0.',
  'Eksporter en betalingsfil (': 'Export a payment file (',
  ') gratis fra Myntos og last den opp i nettbanken din, eller legg inn betalingen rett i nettbanken og avstem med':
    ') for free from Myntos and upload it to your online bank, or enter the payment directly in your online bank and reconcile afterwards with',
  'eller OCR etterpå. Merk at banken din kan ha egne priser på bedriftskontoen.':
    'or OCR. Note that your bank may still charge its own business-account fees.',
  'Betalinger og pain.001': 'Payments and pain.001',
  'KI i Norge og EU': 'AI in Norway and the EU',
  'Større KI-modeller (KI Start, Pluss, Pro og Ekspert)':
    'Larger AI models (KI Start, Pluss, Pro, and Ekspert)',
  '49 kr til 1 999 kr/md eks. mva': 'NOK 49 to NOK 1,999/mo excl. VAT',
  'Valgfrie månedlige abonnementer uten bindingstid for større KI-modeller («Medium» og «Smart» i Norge og EU, samt toppmodellen «Ultra» i EU på KI Pro og KI Ekspert), helt uten modelltrening eller lagring av regnskapsinnhold.':
    'Optional monthly subscriptions with no lock-in for larger AI models ("Medium" and "Smart" in Norway and the EU, plus the frontier model "Ultra" in the EU on KI Pro and KI Ekspert), with zero model training and zero retention of accounting content.',
  'Store språkmodeller som kjører på dedikerte europeiske GPU-er og lukkede EU-endepunkter uten trening på kundedata, koster oss direkte per forespørsel og per tekstbit. De fire planene (49 kr, 149 kr, 399 kr og 1 999 kr eks. mva) dekker denne regnekraften med en fast ukekvote som nullstilles hver mandag.':
    'Large language models running on dedicated European GPUs and closed EU endpoints without training on customer data cost us directly per request and per token. The four plans (NOK 49, NOK 149, NOK 399, and NOK 1,999 excl. VAT) cover this compute with a weekly quota that resets every Monday.',
  'Gratis alternativer (0 kr for alltid)': 'Free alternatives (NOK 0 forever)',
  'KI «Lite» er alltid 0 kr': 'AI "Lite" is always NOK 0',
  'for alle selskaper og hjelper deg å lese bilag, kvitteringer og utkast til faktura.':
    'for every company, helping read receipts, vouchers, and invoice drafts.',
  'Selvhost egne modeller til 0 kr': 'Self-host your own models for NOK 0',
  'via Ollama, vLLM eller en annen OpenAI-kompatibel server du drifter selv.':
    'via Ollama, vLLM, or any other OpenAI-compatible server you run yourself.',
  'Bruk Myntos helt uten KI': 'Use Myntos completely without AI',
  ', eller prøv vårt manuelle søsterprogram': ', or try our strictly manual sister app',
  'Selvhost egne modeller': 'Self-host your own models',
  'Løftet vårt': 'Our promise',
  'Alt som alltid er 0 kr': 'Everything that is always NOK 0',
  'Ingenting som trengs for å føre lovlig norsk regnskap blir låst bak en betalingsmur. Vi selger heller aldri dataene dine, viser ingen annonser i regnskapet og trener ingen KI-modeller på tallene dine.':
    'Nothing required for compliant Norwegian accounting is ever locked behind a paywall. We never sell your data, never show ads inside your books, and never train AI models on your figures.',
  'Ubegrenset bokføring, bilag og bilagsarkiv': 'Unlimited bookkeeping, vouchers, and receipt archive',
  'Lønn, feriepenger, skattekort, timer, reise og a-melding':
    'Payroll, holiday pay, tax cards, timesheets, travel claims, and A-melding',
  'Mva-melding, skattemelding (AS og ENK), RF-1086 og årsregnskap':
    'VAT return, tax return (AS and ENK), RF-1086, and annual accounts',
  'Manuell bankavstemming (camt.053, OCR/camt.054 og pain.001)':
    'Manual bank reconciliation (camt.053, OCR/camt.054, and pain.001)',
  'Direkte nettbutikk-, betalings- og kassekoblinger (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp og webhook)':
    'Live webshop, payment, and POS connectors (Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, and webhook)',
  'Ubegrenset antall brukere, roller og selskaper': 'Unlimited users, roles, and companies',
  'KI på nivået «Lite» og 100 % gratis EHF over Peppol (sending og mottak)':
    'AI on the "Lite" tier and 100% free EHF over Peppol (sending and receiving)',
  'SAF-T inn og ut, REST API, webhooks og offentlig kildekode':
    'SAF-T in and out, REST API, webhooks, and public source code',
  'Tilbake til oppsett': 'Back to setup',
  'Se prissiden': 'View pricing page',
  'Se valgfrie planer': 'View optional plans',
  'Les hvorfor enkelte tillegg koster penger': 'Read why certain add-ons cost money',
  'Les hvorfor disse koster penger, og se gratis alternativer':
    'Read why these cost money, and see free alternatives',
  'Les om manuell bankavstemming': 'Read about manual bank reconciliation',
  'Logg inn for betalinger og pain.001': 'Sign in for payments and pain.001',
  'Opprett konto gratis': 'Create a free account',
  'Sett opp et selskap først for å velge KI-plan': 'Set up a company first to choose an AI plan',
  'KI-plan velges per selskap. Hele regnskapsprogrammet og KI-nivået «Lite» er alltid 0 kr.':
    'AI plans are chosen per company. The entire accounting program and the "Lite" AI tier are always NOK 0.',
  'KI-plan administreres av eier eller administrator':
    'AI plans are managed by an owner or administrator',
  'Kontoen din har kun tilgang til ansattportalene for dette selskapet, og kan ikke endre KI-plan.':
    'Your account only has access to the employee portals for this company and cannot change the AI plan.',
};

const PATTERNS: readonly PatternRule[] = [
  // --- Dashboard (/) dynamic patterns ---
  {
    pattern: /^(\d+) føring i (\d{4})$/,
    replace: '$1 entry in $2',
  },
  {
    pattern: /^(\d+) føringer i (\d{4})$/,
    replace: '$1 entries in $2',
  },
  {
    pattern: /^ikke kjent: regnskapet slutter (.+)$/,
    replace: (_m, day) => `unknown: books end ${enDay(day)}`,
  },
  {
    pattern: /^(anslått å betale|anslått til gode), herav (.+) levert og ikke ført betalt$/,
    replace: (_m, kind, amount) =>
      `${kind === 'anslått å betale' ? 'estimated payable' : 'estimated refund'}, of which ${enKr(amount)} filed and not recorded as paid`,
  },
  {
    pattern: /^Ingenting er ført i (\d{4}) ennå$/,
    replace: 'Nothing has been posted in $1 yet',
  },
  {
    pattern: /^Regnskapet er ført til (.+)$/,
    replace: (_m, day) => `Books are posted through ${enDay(day)}`,
  },
  {
    pattern:
      /^Regnskapet i Myntos går til (.+?), så tallene for (\d{4}) står på null\. Merverdiavgiften kan ikke regnes ut for i dag, fordi det som er levert og betalt siden ikke er ført\. Hent resten fra det gamle programmet, eller registrer betalingene og les inn kontoutskriften under Bankavstemming\.$/,
    replace: (_m, day, year) =>
      `Your books in Myntos run through ${enDay(day)}, so figures for ${year} are zero. Current VAT cannot be calculated because filings and payments since then have not been posted. Import the rest from your previous program, or record the payments and upload your bank statement under Bank reconciliation.`,
  },
  {
    pattern:
      /^Det er ikke ført noe etter (.+?), og fristen for mva-terminen da er passert\. Merverdiavgiften kan ikke regnes ut for i dag, fordi det som er levert og betalt siden ikke er ført\. Hent resten fra det gamle programmet, eller registrer betalingene og les inn kontoutskriften under Bankavstemming\.$/,
    replace: (_m, day) =>
      `Nothing has been posted after ${enDay(day)}, and the VAT deadline for that period has passed. Current VAT cannot be calculated because filings and payments since then have not been posted. Import the rest from your previous program, or record the payments and upload your bank statement under Bank reconciliation.`,
  },
  {
    pattern: /^om (\d+) dager$/,
    replace: 'in $1 days',
  },
  {
    pattern: /^(\d+) dager siden$/,
    replace: '$1 days ago',
  },
  {
    pattern: /^Alle frister, (\d+) over fristen →$/,
    replace: 'All deadlines, $1 overdue →',
  },
  {
    pattern: /^Fra (.+) til (.+)\.$/,
    replace: (_m, from, to) => `From ${enDay(from)} to ${enDay(to)}.`,
  },
  {
    pattern: /^Laveste saldo \((.+)\)$/,
    replace: (_m, day) => `Lowest balance (${enDay(day)})`,
  },
  {
    pattern: /^Ut: (.+)$/,
    replace: (_m, amount) => `Out: ${enKr(amount)}`,
  },
  // --- /status/ dynamic patterns ---
  {
    pattern: /^Løst (.+)$/,
    replace: 'Resolved $1',
  },
  {
    pattern: /^(\d+) av (\d+) dager med målinger$/,
    replace: '$1 of $2 days with checks',
  },
  {
    pattern: /^(\d+)\/(\d+) målinger ok$/,
    replace: '$1/$2 checks ok',
  },
  {
    pattern: /^Sjekket (.+?)\. Prøv igjen om et øyeblikk\.$/,
    replace: 'Checked $1. Please try again in a moment.',
  },
  {
    pattern: /^Siste eksterne måling: (.+) \(uavhengig Cloudflare-overvåking\)$/,
    replace: 'Last edge check: $1 (independent Cloudflare monitor)',
  },
  {
    pattern: /^Motpostert av bilag (.+)\. Går i null\.$/,
    replace: 'Reversed by voucher $1. Nets to zero.',
  },
  {
    pattern: /^Rettet\. (\d+) eldre bilag\.$/,
    replace: (_m, n) => `Corrected. ${n} older ${n === '1' ? 'voucher' : 'vouchers'}.`,
  },
  {
    pattern: /^(.+?) Det skjer på serveren; du kan gjøre noe annet imens\.$/,
    replace: (_m, step) =>
      `${step === 'Arbeidet pågår.' ? 'Work in progress.' : step} This runs on the server; you can do something else meanwhile.`,
  },

  // --- Shared KiInput dynamic patterns (dashboard) ---
  {
    pattern: /^Leser bilde (\d+) av (\d+) \((.+)\) …$/,
    replace: 'Reading image $1 of $2 ($3) …',
  },
  {
    pattern: /^Leser (.+) …$/,
    replace: 'Reading $1 …',
  },
  {
    pattern:
      /^Teksten fra bildene er lagt inn, men ett bilde hadde ingen lesbar tekst\. Se over før du sender\.$/,
    replace:
      'Text from the images has been inserted, but one image had no readable text. Review before sending.',
  },
  {
    pattern:
      /^Teksten fra bildene er lagt inn, men (\d+) bilder hadde ingen lesbar tekst\. Se over før du sender\.$/,
    replace:
      'Text from the images has been inserted, but $1 images had no readable text. Review before sending.',
  },
  {
    pattern: /^Bruker (din egen Løynd-nøkkel|egen KI-backend) for (.+)\.$/,
    replace: (_m, src, levels) =>
      `Using ${src === 'din egen Løynd-nøkkel' ? 'your own Løynd key' : 'a custom AI backend'} for ${enLevels(levels)}.`,
  },
  {
    pattern: /^Ukekvoten i (.+) er brukt opp \(0 % igjen\)\. Nullstilles mandag (.+)\.$/,
    replace: (_m, plan, day) =>
      `Weekly quota on ${enPlan(plan)} is used up (0% left). Resets Monday ${enDay(day)}.`,
  },
  {
    pattern: /^(.+): (\d+) % igjen denne uken\.$/,
    replace: (_m, plan, pct) => `${enPlan(plan)}: ${pct}% remaining this week.`,
  },
  {
    pattern: /^Kvoten i (.+) er brukt opp\. Neste måned starter (.+)\.$/,
    replace: (_m, plan, day) =>
      `Quota on ${enPlan(plan)} is used up. Next month starts ${enDay(day)}.`,
  },
  {
    pattern: /^Kvoten i (.+) er brukt opp til (.+)\.$/,
    replace: (_m, plan, day) => `Quota on ${enPlan(plan)} is used up until ${enDay(day)}.`,
  },
  {
    pattern: /^(.+): (\d+) % igjen, til (.+)\.$/,
    replace: (_m, plan, pct, day) => `${enPlan(plan)}: ${pct}% remaining, until ${enDay(day)}.`,
  },

  // --- /planer/ dynamic checkout, quota, subscription & invoice patterns ---
  {
    pattern: /^(Velg|Kjøp|Bekreft|Aktiver|Fortsett) ((?:KI|AI) (?:Start|Pluss|Plus|Pro|Ekspert|Expert))$/,
    replace: (_m, verb, plan) => {
      const enVerb: Readonly<Record<string, string>> = {
        Velg: 'Choose',
        Kjøp: 'Buy',
        Bekreft: 'Confirm',
        Aktiver: 'Activate',
        Fortsett: 'Resume',
      };
      return `${enVerb[verb] ?? verb} ${enPlan(plan)}`;
    },
  },
  {
    pattern: /^(Bytt til|Oppgrader til) (KI (?:Start|Pluss|Pro|Ekspert))$/,
    replace: (_m, verb, plan) =>
      `${verb === 'Oppgrader til' ? 'Upgrade to' : 'Switch to'} ${enPlan(plan)}`,
  },
  {
    pattern: /^Bekreft bestilling \((.+)\/md inkl\. mva\)$/,
    replace: (_m, price) => `Confirm order (${enKr(price)}/mo incl. VAT)`,
  },
  {
    pattern: /^Fortsett abonnement \((.+)\/md fra (.+)\)$/,
    replace: (_m, price, day) => `Resume subscription (${enKr(price)}/mo from ${enDay(day)})`,
  },
  {
    pattern: /^Bekreft oppgradering \(\+(.+) inkl\. mva nå\)$/,
    replace: (_m, price) => `Confirm upgrade (+${enKr(price)} incl. VAT now)`,
  },
  {
    pattern: /^Bekreft bytte til (KI (?:Start|Pluss|Pro|Ekspert)) \(0 kr nå\)$/,
    replace: (_m, plan) => `Confirm switch to ${enPlan(plan)} (NOK 0 now)`,
  },
  {
    pattern: /^([+−])(.+) \/ md$/,
    replace: (_m, sign, amount) => `${sign}${enKr(amount)} / mo`,
  },
  {
    pattern: /^([+−])(.+) \/ md \(ingen faktura\)$/,
    replace: (_m, sign, amount) => `${sign}${enKr(amount)} / mo (no invoice)`,
  },
  {
    pattern: /^\+(.+) eks\. mva \(\+(.+) med mva\) nå$/,
    replace: (_m, excl, incl) => `+${enKr(excl)} excl. VAT (+${enKr(incl)} incl. VAT) now`,
  },
  {
    pattern: /^0 kr ekstra nå, ny pris fra (.+)$/,
    replace: (_m, day) => `NOK 0 extra now, new price from ${enDay(day)}`,
  },
  {
    pattern: /^0 kr nå, ny pris fra (.+)$/,
    replace: (_m, day) => `NOK 0 now, new price from ${enDay(day)}`,
  },
  {
    pattern: /^0 kr nå, fortsetter etter (.+)$/,
    replace: (_m, day) => `NOK 0 now, continues after ${enDay(day)}`,
  },
  {
    pattern: /^(.+) \(org\.nr\. (\d{3} \d{3} \d{3})\)$/,
    replace: '$1 (org. no. $2)',
  },
  {
    pattern:
      /^(KI (?:Start|Pluss|Pro|Ekspert)): (Standard ukekvote|\d+× ukekvote)( \(inkluderer Ultra\))?$/,
    replace: (_m, plan, quota, ultra) =>
      `${enPlan(plan)}: ${QUOTA_LABELS[quota] ?? quota}${ultra ? ' (includes Ultra)' : ''}`,
  },
  {
    pattern: /^(\d[\d\s]*,\d{2}) kr$/,
    replace: (_m, amount) => enKr(amount),
  },
  {
    pattern: /^(.+) eks\. mva \((.+) inkl\. mva\)$/,
    replace: (_m, excl, incl) => `${enKr(excl)} excl. VAT (${enKr(incl)} incl. VAT)`,
  },
  {
    pattern: /^(.+) \/ md eks\. mva \((.+) inkl\. mva\)$/,
    replace: (_m, excl, incl) => `${enKr(excl)} / mo excl. VAT (${enKr(incl)} incl. VAT)`,
  },
  {
    pattern: /^(.+) \/ md eks\. mva fra (.+)$/,
    replace: (_m, excl, day) => `${enKr(excl)} / mo excl. VAT from ${enDay(day)}`,
  },
  {
    pattern: /^(.+) \/ md eks\. mva \((.+) inkl\. mva\) fra (.+)$/,
    replace: (_m, excl, incl, day) =>
      `${enKr(excl)} / mo excl. VAT (${enKr(incl)} incl. VAT) from ${enDay(day)}`,
  },
  {
    pattern: /^\+(.+) eks\. mva \(\+(.+) inkl\. mva\) i mellomlegg$/,
    replace: (_m, excl, incl) =>
      `+${enKr(excl)} excl. VAT (+${enKr(incl)} incl. VAT) prorated difference`,
  },
  {
    pattern: /^0 kr \(ingen faktura, prisforskjell ([+−])(.+)\/md\)$/,
    replace: (_m, sign, diff) => `NOK 0 (no invoice, price difference ${sign}${enKr(diff)}/mo)`,
  },
  {
    pattern:
      /^(KI (?:Start|Pluss|Pro|Ekspert)): ukekvoten er brukt opp \(0 % igjen\)\. «Lite» svarer til mandag (.+?)\.(?: (Avsluttes (.+?)\.|Neste fakturaperiode starter (.+?)\.))?( Betalt i testmodus: ingen penger er trukket\.)?$/,
    replace: (_m, plan, resetDay, _r, cancelDay, nextDay, test) => {
      const renewal = cancelDay
        ? ` Ends ${enDay(cancelDay)}.`
        : nextDay
          ? ` Next billing period starts ${enDay(nextDay)}.`
          : '';
      const testNote = test ? ' Paid in test mode: no money was charged.' : '';
      return `${enPlan(plan)}: weekly quota used up (0% remaining). "Lite" answers until Monday ${enDay(resetDay)}.${renewal}${testNote}`;
    },
  },
  {
    pattern:
      /^(KI (?:Start|Pluss|Pro|Ekspert)): (\d+) % igjen denne uken \(nullstilles mandag (.+?)\)\.(?: (Avsluttes (.+?)\.|Neste fakturaperiode starter (.+?)\.))?$/,
    replace: (_m, plan, pct, resetDay, _r, cancelDay, nextDay) => {
      const renewal = cancelDay
        ? ` Ends ${enDay(cancelDay)}.`
        : nextDay
          ? ` Next billing period starts ${enDay(nextDay)}.`
          : '';
      return `${enPlan(plan)}: ${pct}% remaining this week (resets Monday ${enDay(resetDay)}).${renewal}`;
    },
  },
  {
    pattern:
      /^(KI (?:Start|Pluss|Pro|Ekspert)): (\d+) % igjen denne uken \(nullstilles mandag (.+?)\), til (.+?)\.( Betalt i testmodus: ingen penger er trukket\.)?$/,
    replace: (_m, plan, pct, resetDay, until, test) =>
      `${enPlan(plan)}: ${pct}% remaining this week (resets Monday ${enDay(resetDay)}), until ${enDay(until)}.${test ? ' Paid in test mode: no money was charged.' : ''}`,
  },
  {
    pattern:
      /^(KI (?:Start|Pluss|Pro|Ekspert)): kvoten for måneden er brukt opp \(0 % igjen\)\. «Lite» svarer til måneden er over, (.+?)\.( Betalt i testmodus: ingen penger er trukket\.)?$/,
    replace: (_m, plan, until, test) =>
      `${enPlan(plan)}: monthly quota used up (0% remaining). "Lite" answers until the month ends on ${enDay(until)}.${test ? ' Paid in test mode: no money was charged.' : ''}`,
  },
  {
    pattern:
      /^(KI (?:Start|Pluss|Pro|Ekspert)): (\d+) % igjen, til (.+?)\.( Betalt i testmodus: ingen penger er trukket\.)?$/,
    replace: (_m, plan, pct, until, test) =>
      `${enPlan(plan)}: ${pct}% remaining, until ${enDay(until)}.${test ? ' Paid in test mode: no money was charged.' : ''}`,
  },
  {
    pattern: /^Selskapet bruker (din egen Løynd-nøkkel|egen KI-backend) for (.+) \(uten KI-plan i Myntos\)\.$/,
    replace: (_m, src, levels) =>
      `The company uses ${src === 'din egen Løynd-nøkkel' ? 'your own Løynd key' : 'a custom AI backend'} for ${enLevels(levels)} (without a Myntos AI plan).`,
  },
  {
    pattern: /^Neste måned er betalt: (.+), fra (.+)\.$/,
    replace: (_m, plan, day) => `Next month is paid: ${enPlan(plan)}, from ${enDay(day)}.`,
  },
  {
    pattern: /^(\d+) måneder til er betalt\. Den første starter (.+)\.$/,
    replace: (_m, count, day) => `${count} more months are paid. The first starts ${enDay(day)}.`,
  },
  {
    pattern: /^Bare eieren av (.+) kan velge eller endre en KI-plan\.$/,
    replace: 'Only the owner of $1 can choose or change an AI plan.',
  },
  {
    pattern: /^Bare eieren av (.+) kan endre KI-plan\.$/,
    replace: 'Only the owner of $1 can change the AI plan.',
  },
  {
    pattern:
      /^KI er slått av for (.+?)\. Slå på KI under Innstillinger for selskapet før du velger en plan\.(?: Perioden som allerede løper, varer til (.+?)\.)?$/,
    replace: (_m, company, end) =>
      `AI is turned off for ${company}. Enable AI under Company settings before choosing a plan.${end ? ` The current period runs until ${enDay(end)}.` : ''}`,
  },
  {
    pattern:
      /^(.+) er faktureringsselskapet i denne installasjonen\. Du kan velge, bytte og teste planer fritt, uten at det utstedes faktura eller sendes EHF\.$/,
    replace:
      '$1 is the billing company on this installation. You can choose, switch, and test plans freely without issuing invoices or sending EHF.',
  },
  {
    pattern:
      /^Abonnementet for (.+) er sagt opp og avsluttes (.+?)\. Velger du samme eller rimeligere plan nå, fortsetter abonnementet uten ny faktura før neste periode\.$/,
    replace: (_m, company, end) =>
      `The subscription for ${company} is cancelled and ends ${enDay(end)}. If you choose the same or a lower plan now, the subscription continues without a new invoice until the next period.`,
  },
  {
    pattern:
      /^Du kan bytte plan når som helst for (.+?)\. Oppgraderer du midt i en måned, faktureres mellomlegget med en gang og den høyere ukekvoten gjelder umiddelbart\. Bytter du til en rimeligere plan, koster det 0 kr nå og ny pris gjelder fra (.+?)\.$/,
    replace: (_m, company, end) =>
      `You can switch plans at any time for ${company}. If you upgrade mid-month, the difference is invoiced immediately and the higher weekly quota applies straight away. If you switch to a lower plan, it costs NOK 0 now and the new price applies from ${enDay(end)}.`,
  },
  {
    pattern:
      /^Velger du en plan for (.+?), åpnes en avtaleoversikt du bekrefter før noe aktiveres\. Første månedsfaktura sendes som EHF \(når selskapet mottar EHF\) og som PDF på e-post\.$/,
    replace:
      'When you choose a plan for $1, an order summary opens for you to confirm before anything is activated. The first monthly invoice is sent via EHF (when the company accepts EHF) and as a PDF by email.',
  },
  {
    pattern:
      /^En måned du kjøper nå, gjelder (.+) og starter (.+?), når den dere har betalt for er over\.$/,
    replace: (_m, company, end) =>
      `A month bought now applies to ${company} and starts ${enDay(end)}, when the already-paid period ends.`,
  },
  {
    pattern: /^En måned du kjøper nå, gjelder (.+) og starter når betalingen er gjennomført\.$/,
    replace: 'A month bought now applies to $1 and starts once payment is completed.',
  },
  {
    pattern: /^Abonnementet er sagt opp og avsluttes (.+?)\. Ingen ny faktura blir sendt\.$/,
    replace: (_m, day) => `Subscription cancelled; ends ${enDay(day)}. No further invoices will be sent.`,
  },
  {
    pattern: /^Kunne ikke oppdatere planen: (.+)$/,
    replace: 'Could not update the plan: $1',
  },
  {
    pattern: /^Kunne ikke avslutte abonnementet: (.+)$/,
    replace: 'Could not cancel the subscription: $1',
  },
  {
    pattern:
      /^(KI (?:Start|Pluss|Pro|Ekspert)) er aktiv for (.+?)\. Faktura nr\. (.+?) er opprettet \((.+?)\)\.$/,
    replace: (_m, plan, company, invNo, delivery) =>
      `${enPlan(plan)} is active for ${company}. Invoice no. ${invNo} has been created (${enDeliveryLower(delivery)}).`,
  },
  {
    pattern:
      /^(KI (?:Start|Pluss|Pro|Ekspert)) er aktiv for (.+?)\. Eget faktureringsselskap: ingen faktura eller EHF sendt\.$/,
    replace: (_m, plan, company) =>
      `${enPlan(plan)} is active for ${company}. Internal billing company: no invoice or EHF sent.`,
  },
  {
    pattern: /^(KI (?:Start|Pluss|Pro|Ekspert)) er aktiv for (.+?)\. Ny ukekvote gjelder med en gang\.$/,
    replace: (_m, plan, company) =>
      `${enPlan(plan)} is active for ${company}. Your new weekly quota applies immediately.`,
  },
  {
    pattern: /^(KI (?:Start|Pluss|Pro|Ekspert)) \((.+)\)$/,
    replace: (_m, plan, period) => `${enPlan(plan)} (${period})`,
  },
  {
    pattern:
      /^Fant ingen betaling for (.+) med den lenken\. Kjøpte du for et annet selskap, bytt til det i toppen av siden\.$/,
    replace:
      'No payment found for $1 with that link. If you purchased for another company, switch to it at the top of the page.',
  },
  {
    pattern:
      /^(KI (?:Start|Pluss|Pro|Ekspert)) er betalt, og gjelder (fra i dag|fra .+?) til (.+?)\.( Betalt i testmodus: ingen penger er trukket\.)?$/,
    replace: (_m, plan, fromPart, until, test) => {
      const fromEn =
        fromPart === 'fra i dag' ? 'from today' : `from ${enDay(fromPart.replace(/^fra /, ''))}`;
      return `${enPlan(plan)} is paid and applies ${fromEn} to ${enDay(until)}.${test ? ' Paid in test mode: no money was charged.' : ''}`;
    },
  },
  // Live PSD2 dashboard card patterns
  {
    pattern: /^Bokført: (.+?) · Disponibelt: (.+)$/,
    replace: 'Booked: $1 · Available: $2',
  },
  {
    pattern: /^Bokført: (.+)$/,
    replace: 'Booked: $1',
  },
  {
    pattern: /^Disponibelt: (.+)$/,
    replace: 'Available: $1',
  },
  {
    pattern: /^(?:(.+?) · )?Sist synkronisert (.+)$/,
    replace: (_m, acct, day) =>
      acct ? `${acct} · Last synced ${enDay(day)}` : `Last synced ${enDay(day)}`,
  },
  {
    pattern: /^(.+?) · Ikke synkronisert ennå$/,
    replace: '$1 · Not synced yet',
  },
  {
    pattern: /^(\d+) betaling(?:er)? venter på 2\. BankID-signatur \(fire øyne\)$/,
    replace: (_m, n) =>
      `${n} ${n === '1' ? 'payment awaits' : 'payments await'} 2nd BankID signature (four-eyes)`,
  },
  {
    pattern: /^(\d+) betaling(?:er)? venter på BankID-godkjenning$/,
    replace: (_m, n) =>
      `${n} ${n === '1' ? 'payment awaits' : 'payments await'} BankID approval`,
  },
  {
    pattern: /^(\d+) fullførte? bankbetaling(?:er)? klar til bokføring$/,
    replace: (_m, n) =>
      `${n} completed bank ${n === '1' ? 'payment' : 'payments'} ready to post`,
  },
  {
    pattern: /^(\d+) uavstemte? banklinje(?:r)?$/,
    replace: (_m, n) => `${n} unmatched bank ${n === '1' ? 'line' : 'lines'}`,
  },
  {
    pattern:
      /^Synkronisert (\d+) konto(?:er)?: (\d+) nye? linje(?:r)?(?:, (\d+) KID-treff mot åpne fakturaer)?\.$/,
    replace: (_m, accts, lines, kid) =>
      `Synced ${accts} ${accts === '1' ? 'account' : 'accounts'}: ${lines} new ${lines === '1' ? 'line' : 'lines'}${kid ? `, ${kid} KID matches against open invoices` : ''}.`,
  },
  {
    pattern: /^Fra bank\/kasse · ikke betalt ut ennå: (.+)$/,
    replace: (_m, list) => {
      const translated = list
        .replace(/skyldig lønn\/trekk/g, 'payroll/tax payable')
        .replace(/kredittkort/g, 'credit card');
      return `Bank/cash · not paid out yet: ${translated}`;
    },
  },
];

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
