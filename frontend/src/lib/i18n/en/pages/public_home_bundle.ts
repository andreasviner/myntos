/**
 * English translation bundle for `/` (public front page and signed-in dashboard).
 */

import type { PatternRule, TranslationBundle } from '../../types';
import { PUBLIC_SHARED_EXACT } from "./public_shared";
import { enDay, enKr, enLevels, enPlan } from './public_helpers';
import homeRedesign from './public_home';
import homeShowcase from './public_home_showcase';

const EXACT: Record<string, string> = {
  ...PUBLIC_SHARED_EXACT,
  ...homeRedesign.exact,
  ...homeShowcase.exact,
  // --- Shared prices & short tokens across public core pages ---
  '0 kr': 'NOK 0',
  '49 kr': 'NOK 49',
  '149 kr': 'NOK 149',
  '399 kr': 'NOK 399',
  '1 999 kr': 'NOK 1,999',
  'faktura@selskap.no': 'invoices@company.com',
  'Bekreft e-postadressen din.': 'Confirm your email address.',
  i: 'in',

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
  'Myntos-maskoten er klar til å hjelpe': 'The Myntos mascot, ready to help',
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
  'Hjelp oss å gjøre Myntos enda bedre': 'Help us make Myntos even better',
  'Myntos er en ny, uavhengig norsk tjeneste som utvikles tett med brukerne. Har du forslag eller ser noe som kan bli bedre, hører vi gjerne fra deg. Vil du dele erfaringen din med andre bedrifter som vurderer Myntos, betyr en kort vurdering på Trustpilot mye.':
    'Myntos is a new, independent Norwegian service built closely with its users. If you have suggestions or notice anything that could work better, we would love to hear from you. If you would like to share your experience with other businesses considering Myntos, a short review on Trustpilot helps a lot.',
  'Myntos utvikles tett med brukerne. Har du forslag eller ser noe som kan bli bedre, hører vi gjerne fra deg.':
    'Myntos is built closely with its users. If you have suggestions or notice anything that could work better, we would love to hear from you.',
  'Vurder på Trustpilot ↗': 'Rate on Trustpilot ↗',
  'Skjul meldingen': 'Hide this message',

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

  // --- / & /gratis-regnskapsprogram/ shared labels ---
  '0 kr/år': 'NOK 0/yr',
  'Beste gratis regnskapsprogram (2027)': 'Best free accounting software (2027)',
  'Enkeltpersonforetak (ENK / enkeltmannsforetak)': 'Sole proprietorship (ENK)',
  'Forening og lag': 'Associations & clubs',
  'Landbruk og gårdsbruk': 'Farming & agriculture',

};

const PATTERNS: readonly PatternRule[] = [
  {
    pattern: /^(.+?) Det skjer på serveren; du kan gjøre noe annet imens\.$/,
    replace: (_m, step) => `${step === "Arbeidet pågår." ? "Work in progress." : step} This runs on the server; you can do something else meanwhile.`,
  },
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
