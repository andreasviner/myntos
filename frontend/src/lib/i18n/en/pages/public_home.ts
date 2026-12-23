import type { TranslationBundle } from '../../types';

/**
 * English translations for the redesigned public homepage (`/`).
 *
 * Kept in its own focused sub-module and merged into `pages/public_home_bundle.ts`.
 * Uses plain, natural English with zero em dashes and "public source code"
 * (never "open source", per Elastic License 2.0 positioning).
 */
const exact: Record<string, string> = {
  'Myntos: gratis norsk regnskapsprogram (0 kr, for alltid)':
    'Myntos: free Norwegian accounting software (NOK 0, forever)',
  Introduksjon: 'Introduction',
  'Fungerer med Claude, ChatGPT og Gemini': 'Works with Claude, ChatGPT, and Gemini',
  'Norsk regnskap.': 'Norwegian accounting.',
  // The lead is split into spans so each job can light up on its own.
  'Myntos er et gratis regnskapsprogram for AS, ENK og konsern.':
    'Myntos is free accounting software for AS, ENK, and groups.',
  'Før bilag': 'Record vouchers',
  'send faktura med EHF': 'send invoices with EHF',
  // The comma is part of the phrase: « og » between the spans is the shared «and».
  'kjør lønn': 'run payroll,',
  'lever årsoppgjør': 'file year-end returns',
  'rett til Altinn, med innebygd KI i Norge og EØS.':
    'straight to Altinn, with built-in AI in Norway and the EEA.',
  'Vil du bare se deg rundt først?': 'Just want to look around first?',
  'Prøv med et testforetak →': 'Try with a test company →',

  'Alle funksjoner': 'All features',
  'Last opp kvitteringen eller fakturaen, så foreslår Myntos konto og mva. Du bekrefter før det bokføres.':
    'Upload a receipt or invoice and Myntos suggests the account and VAT. You confirm before it is booked.',
  'Send og motta e-faktura (EHF) over Peppol med KID, kontrollert etter norske fakturaregler.':
    'Send and receive e-invoices (EHF) over Peppol with KID, checked against Norwegian invoicing rules.',
  'Kjør lønn med elektronisk skattekort, lønnsslipper, feriepenger, timelister og a-melding.':
    'Run payroll with electronic tax cards, payslips, holiday pay, timesheets, and A-melding.',
  'Lever mva-melding, skattemelding for AS og ENK, RF-1086 og årsregnskap rett til Altinn.':
    'File VAT returns, tax returns for AS and ENK, RF-1086, and annual accounts straight to Altinn.',
  'Avstem gratis med bankfiler (camt.053 og OCR), eller koble banken direkte via PSD2.':
    'Reconcile for free with bank files (camt.053 and OCR), or connect your bank directly via PSD2.',
  'Flytt enkelt fra Fiken, Tripletex, PowerOffice Go eller Conta, og ta regnskapet ut igjen når du vil.':
    'Move easily from Fiken, Tripletex, PowerOffice Go, or Conta, and export your books whenever you want.',

  'Les mer om prisen': 'Read more about pricing',
  'Ingen prøveperiode og ingen grense på antall bilag. Alle innleveringer til Altinn koster 0 kr.':
    'No trial period and no voucher limits. Every statutory filing to Altinn costs NOK 0.',
  'Satser på kvantesikkerhet': 'Investing in post-quantum security',
  'Regnskap oppbevares i minst fem år. Overføring og lagring beskyttes med moderne, kvantemotstandsdyktig kryptering.':
    'Accounting records are kept for at least five years. Transfers and storage are protected with modern, quantum-resistant encryption.',
  'Database, bilag og KI ligger i Norge og EØS. Ingen annonser, ingen sporing og ingen salg av data.':
    'Database, receipts, and AI stay in Norway and the EEA. No ads, no tracking, and no selling of data.',
  'Dobbel bokføring og SAF-T fra første linje. Førte bilag endres aldri, og rettelser skjer med motpostering.':
    'Double-entry bookkeeping and SAF-T from line one. Posted vouchers are never altered, and corrections use reversing entries.',

  // --- #faktura-ehf ---
  'Eksempel på faktura og EHF-sending i Myntos': 'Example of an invoice and EHF dispatch in Myntos',
  'Klar til utsending': 'Ready to send',
  'Peppol EHF · 0 kr': 'Peppol EHF · NOK 0',
  'Org.nr 928 410 212 · Mottar EHF': 'Org. no. 928 410 212 · Accepts EHF',
  'Forfall om 14 dager': 'Due in 14 days',
  'Rådgivning og oppsett': 'Advisory and setup',
  '10 timer · 25 % mva': '10 hours · 25% VAT',
  'Merverdiavgift (25 %)': 'Value-added tax (25%)',
  'Sum å betale': 'Total due',
  'Kontrollert etter norske fakturaregler': 'Checked against Norwegian invoice rules',
  '✓ Sendt og bokført': '✓ Sent and booked',
  'Send faktura og EHF. Helt gratis.': 'Send invoices and EHF. Completely free.',
  'Velg kunden, så hentes organisasjonsnummer og EHF-mottak automatisk fra Enhetsregisteret. Du sender med KID over Peppol uten stykkpris, og fakturaen bokføres i regnskapet idet den sendes.':
    'Pick the customer, and their organisation number and EHF capability are fetched automatically from the Brønnøysund Register. You send with KID over Peppol with no per-invoice fee, and the invoice is booked the moment it is sent.',
  'Les mer om faktura og EHF': 'Learn more about invoices and EHF',

  // --- #innleveringer ---
  'Alle lovpålagte innleveringer. 0 kr.': 'All statutory filings. NOK 0.',
  'Der andre regnskapsprogrammer tar ekstra betalt for årsoppgjør, skattemelding og aksjonærregisteroppgave, er alt inkludert i Myntos. Du kontrollerer tallene og sender rett til Altinn med ID-porten.':
    'Where other accounting programs charge extra for year-end accounts, tax returns, and the shareholder register return, everything is included in Myntos. You verify the numbers and file straight to Altinn with ID-porten.',
  'Oversikt over lovpålagte innleveringer inkludert til 0 kr':
    'Overview of statutory filings included at NOK 0',
  'Innleveringer til Altinn': 'Filings to Altinn',
  'For AS, ENK og foreninger': 'For AS, ENK, and associations',
  'Alt inkludert · 0 kr': 'All included · NOK 0',
  'Skatteetaten · hver termin': 'Skatteetaten · every term',
  'Lønn, skattekort og arbeidsgiveravgift': 'Payroll, tax cards, and employer contributions',
  'Både aksjeselskap og enkeltpersonforetak': 'Both limited companies and sole proprietorships',
  'Aksjonærregisteroppgaven (RF\u20111086)': 'Shareholder register return (RF\u20111086)',
  'Skatteetaten · inkludert aksjeeierbok': 'Skatteetaten · shareholder register included',
  'Årsregnskap (RR\u20110002)': 'Annual accounts (RR\u20110002)',
  'Regnskapsregisteret · med noter for små foretak':
    'Register of Company Accounts · with small-enterprise notes',
  'Ingen tilleggspakker for årsoppgjør': 'No paid add-ons for year-end',
  'Sum: 0 kr': 'Total: NOK 0',

  // --- #lokal-ki ---
  'Eksempelsamtale med Myntos KI': 'Example conversation with Myntos AI',
  'Norge & EU · 0 kr': 'Norway & EU · NOK 0',
  Eksempel: 'Example',
  'Kjøpte ny Mac til 32 500 kr inkl. mva. Må den avskrives?':
    'Bought a new Mac for NOK 32,500 incl. VAT. Does it need to be depreciated?',
  'Grensen for direkte utgiftsføring er 30 000 kr eks. mva når du er mva-registrert. Denne koster':
    'The direct expensing threshold is NOK 30,000 excl. VAT when VAT-registered. This one costs',
  'eks. mva, så du kan kostnadsføre hele beløpet med en gang.':
    'excl. VAT, so you can expense the full amount immediately.',
  'Flott, kan du gjøre klar føringen?': 'Great, can you prepare the entry?',
  '6551 Datautstyr': '6551 Computer equipment',
  '26 000 kr + 6 500 kr mva (25 %)': 'NOK 26,000 + NOK 6,500 VAT (25%)',
  'Bekreft føring': 'Confirm booking',
  '✓ Bokført på 6551': '✓ Booked to 6551',
  'KI som kan norske regler.': 'AI built for Norwegian rules.',
  'Innebygd KI som kjører i Norge og EU, uten at tallene dine brukes til trening. Spør på vanlig norsk om bilag, mva eller fradrag, og godkjenn forslaget med ett klikk.':
    'Built-in AI running in Norway and the EU, without using your numbers for training. Ask in plain language about vouchers, VAT, or deductions, and approve the suggestion in one click.',
  'Slik beskyttes dataene dine': 'How your data is protected',

  // --- #offentlig-kildekode ---
  'Offentlig kildekode, formet av over 100 tilbakemeldinger.':
    'Public source code, shaped by over 100 pieces of user feedback.',
  'Kildekoden er offentlig på GitHub under Elastic License 2.0, og programmet forbedres løpende ut fra tilbakemeldinger fra norske bedrifter og regnskapsførere.':
    'The source code is publicly available on GitHub under Elastic License 2.0, and the software is improved continuously based on feedback from Norwegian businesses and accountants.',
  'Se koden på GitHub ↗': 'View code on GitHub ↗',

  // --- #ki-agenter ---
  'Velg KI-tjeneste for forhåndsvisning': 'Choose AI assistant for preview',
  'Brukte Myntos · ubetalte_fakturaer': 'Used Myntos · unpaid_invoices',
  'Her er de ubetalte fakturaene dine akkurat nå:': 'Here are your unpaid invoices right now:',
  'Forfaller om 6 dager': 'Due in 6 days',
  'Spør ChatGPT om regnskapet ditt …': 'Ask ChatGPT about your books …',
  'Koble Myntos til din egen KI-assistent med OAuth 2.1 og MCP. Spør om ubetalte fakturaer, mva og nøkkeltall direkte i samtalen.':
    'Connect Myntos to your own AI assistant with OAuth 2.1 and MCP. Ask about unpaid invoices, VAT, and key figures right in the chat.',
  'Fungerer med ChatGPT, Claude, Gemini, Cursor og andre MCP-verktøy':
    'Works with ChatGPT, Claude, Gemini, Cursor, and other MCP tools',
  'Låst til ett selskap per tilkobling, med tydelig godkjenning før utsending':
    'Pinned to one company per connection, with explicit approval before anything is sent',
  'Slått av som standard til du selv velger å koble den på':
    'Off by default until you choose to connect it yourself',
  'Se hvordan du kobler til med MCP': 'See how to connect with MCP',

  // --- #kronel ---
  'Myntos er laget av de samme utviklerne som står bak':
    'Myntos is built by the same developers behind',
  '. Velg det som passer deg best, og flytt hele regnskapet mellom dem når du vil.':
    '. Choose whichever fits you best, and move your entire set of books between them whenever you want.',
  'Innebygd KI i Norge og EU som leser bilag og foreslår føring':
    'Built-in AI in Norway and the EU that reads receipts and suggests entries',
  'Åpent REST-API og MCP for egne integrasjoner og agenter':
    'Open REST API and MCP for custom integrations and agents',
  'Importerer hele Myntos-regnskapet med alle PDF-er og bilder':
    'Imports your entire Myntos books including every PDF and receipt image',

  // --- #faq ---
  'Ja, og det skal det alltid være. Grunnfilosofien vår er enkel: ting som er lovpålagt for å drive bedrift i Norge, bør aldri koste penger.':
    'Yes, and it always will be. Our core philosophy is simple: things that are legally required to run a business in Norway should never cost money.',
  'Selv om vi kunne tatt en liten avgift, vil vi ha en tjeneste du kan bruke for selskaper i alle størrelser uten noen gang å legge inn betalingsinformasjon eller kortopplysninger. Du får fullt regnskap uten prøveperiode og uten bilagsgrense.':
    'Even though we could charge a small fee, we want a service you can use for companies of any size without ever entering payment details or card information. You get full accounting with no trial period and no voucher limits.',
  'Bare ting som har direkte kostnader for oss videreføres til brukeren.':
    'Only things that carry direct ongoing costs for us are passed on to the user.',
  'Les mer her': 'Read more here',
  'Hvordan tjener Myntos penger?': 'How does Myntos make money?',
  'Det gjør vi egentlig ikke. Målet vårt er å gå i null, ikke å maksimere profitt. Det er også derfor kildekoden er offentlig: skulle vi noen gang bli grådige, kan hvem som helst ta koden og drifte Myntos selv.':
    'We really do not. Our goal is to break even, not maximise profit. That is also why the source code is public: if we ever get greedy, anyone can take the code and host Myntos themselves.',
  'Vi har løpende utgifter til drift og strøm, og dekker kostnadene når brukere på oppgraderte KI-planer ikke bruker opp hele ukekvoten sin. Vi selger og deler aldri brukerdata.':
    'We have ongoing costs for infrastructure and power, and cover them when users on upgraded AI plans do not use their full weekly quota. We never sell or share user data.',
  'Hvordan kan dere garantere at dataene mine er trygge med KI?':
    'How can you guarantee my data stays safe with AI?',
  'Innebygd KI på «Lite» og bakgrunnslesing i Analyse kjører på egne servere i Norge, og større modeller kjører kun i EU. Ingenting forlater EØS, ingenting logges eller lagres på disk hos KI-leverandørene (på «Ultra» kun flyktig i arbeidsminne), og tallene dine brukes aldri til modelltrening.':
    'Built-in AI on "Lite" and background reading in Analysis run on our own servers in Norway, and larger models run strictly inside the EU. Nothing leaves the EEA, nothing is logged or stored on disk at AI providers (on "Ultra" only ephemerally in memory), and your figures are never used for model training.',
  'Du kan selv ettergå nøyaktig hva som sendes i den offentlige kildekoden, eller slå av all KI for hele selskapet i innstillingene.':
    'You can inspect exactly what is sent in the public source code, or turn off all AI for the entire company in settings.',
  'Ja. Last ned SAF-T-filen for hvert regnskapsår fra det gamle programmet og last filene opp i Myntos. Kontoer, kunder, leverandører, inngående balanse og bilag kommer med, også for tidligere år. Vedleggene bak bilagene følger ikke med i SAF-T-standarden, så ta vare på dem før du sier opp.':
    'Yes. Download the SAF-T file for each financial year from your old software and upload them to Myntos. Accounts, customers, suppliers, opening balances, and vouchers come across, including prior years. Source attachments behind vouchers are not part of the SAF-T standard, so keep copies before cancelling.',
  'Ja, for både AS og ENK. Myntos bygger skattemeldingen og næringsspesifikasjonen fra et avsluttet regnskapsår, Skatteetaten kontrollerer dem, og du sender dem gjennom Altinn etter å ha logget inn med ID-porten. For AS sendes også RF-1086 og årsregnskapet (RR-0002) direkte fra Myntos, helt uten gebyr.':
    'Yes, for both AS and ENK. Myntos builds the tax return and business specification from a closed financial year, Skatteetaten validates them, and you submit through Altinn after signing in with ID-porten. For AS, RF-1086 and annual accounts (RR-0002) are also filed straight from Myntos with zero fees.',
  'Kan jeg prøve Myntos uten å legge inn mitt eget selskap?':
    'Can I try Myntos without adding my own company?',
  'Ja. Etter at du har opprettet konto kan du starte med et eget testforetak med ferdige eksempeltall i stedet for å legge inn ditt eget selskap. Der kan du føre testbilag, lage testfakturaer og klikke deg gjennom rapporter helt fritt.':
    'Yes. After creating an account, you can start with a dedicated test company pre-filled with sample data instead of adding your own company. You can record test vouchers, create test invoices, and browse reports freely.',
  'Ingenting sendes til Altinn, EHF, bank eller e-post, og du sletter testforetaket selv med ett klikk når du er ferdig, uten fem års oppbevaringsplikt.':
    'Nothing is sent to Altinn, EHF, banks, or email, and you can delete the test company yourself in one click when you are done, with no five-year retention lock.',
  'Vis 7 spørsmål til': 'Show 7 more questions',
  'Vis færre spørsmål': 'Show fewer questions',
  'Hva koster penger i Myntos?': 'What costs money in Myntos?',
  'Bare ting som har direkte kostnader for oss. Alt under er kun for å gjøre hverdagen enda enklere, og du kan alltid gjøre nøyaktig det samme gratis, for eksempel ved å laste opp transaksjoner fra banken selv:':
    'Only things that carry direct ongoing costs for us. Everything below is purely for convenience, and you can always do the exact same thing for free, for example by uploading bank transactions manually:',
  'Automatisk bankintegrasjon:': 'Automatic bank integration:',
  'Koster oss 36 kr i måneden per selskap som bruker det, og er inkludert i alle betalte KI-planer fra 49 kr/mnd eks. mva.':
    'Costs us NOK 36 per month per company using it, and is included in all paid AI plans from NOK 49/mo excl. VAT.',
  'Sende betalinger direkte fra Myntos:': 'Sending payments directly from Myntos:',
  '2,50 kr per betaling og 5 kr per lønnsutbetaling.':
    'NOK 2.50 per payment and NOK 5 per salary payout.',
  'Slik laster du opp banktransaksjoner gratis': 'How to upload bank transactions for free',
  'Passer Myntos for både ENK og AS?': 'Does Myntos work for both ENK and AS?',
  'Ja, Myntos passer for både små og store bedrifter, fra enkeltpersonforetak (enkeltmannsforetak) til aksjeselskaper, foreninger og konsern. Du fører bilag, sender og mottar EHF, kjører lønn med skattekort og a-melding, fører timelister og leverer mva-melding og skattemelding gratis. For AS fører du også aksjeeierbok og leverer aksjonærregisteroppgave (RF-1086) og årsregnskap til Regnskapsregisteret.':
    'Yes, Myntos works for both small and large businesses, from sole proprietorships (ENK) to limited companies (AS), associations, and groups. You record vouchers, send and receive EHF, run payroll with tax cards and A-melding, track timesheets, and file VAT and tax returns for free. For AS, you also maintain a shareholder register and file RF-1086 and annual accounts to Regnskapsregisteret.',
  'Se alle funksjonene': 'See all features',
  'Ja. Du kan ha så mange selskaper du vil på samme konto, og bytte mellom dem fra hvilken som helst side. Hver kunde er et eget regnskap: inviterer du en kunde eller kollega inn, får de bare tilgang til det bestemte selskapet med valgt rolle, og ser ingenting av de andre.':
    'Yes. You can hold as many companies as you want on one account and switch between them from any page. Each client has its own set of books: if you invite a client or colleague, they only get access to that specific company with their chosen role and see nothing of the others.',
  'Alt lagres i EØS: databasen ligger i Frankfurt og bilagsarkivet i et dokumentlager under EU-jurisdiksjon. Vi selger aldri dataene dine, og du kan når som helst hente ut hele regnskapet som SAF-T.':
    'Everything is stored in the EEA: the database runs in Frankfurt and the receipt archive sits in EU-jurisdiction storage. We never sell your data, and you can export your entire set of books as SAF-T at any time.',
  'Bare når selskapet selv har KI slått på, for eksempel når du laster opp et bilag eller spør i KI-chat. All innebygd KI kjører i Norge og EU uten lagring hos leverandørene og uten modelltrening. Myntos regner ut beløpene selv, ingenting bokføres før du bekrefter det, og KI kan slås helt av for selskapet.':
    'Only when the company itself has AI enabled, for example when you upload a receipt or ask in AI chat. All built-in AI runs in Norway and the EU with no storage at providers and no model training. Myntos calculates amounts itself, nothing is booked until you confirm, and AI can be turned off completely for the company.',
  'Ja. Kildekoden er offentlig under Elastic License 2.0, så du kan lese hele programmet og kjøre Myntos på din egen server, men ikke tilby det som en driftet tjeneste til andre. Da har du selv ansvaret for drift, sikkerhetskopier og oppbevaring etter bokføringsloven.':
    'Yes. The source code is publicly available under Elastic License 2.0, so you can read the entire program and run Myntos on your own server, though not offer it as a hosted service to others. You are then responsible for operations, backups, and record retention under the Bookkeeping Act.',
  'Om offentlig kildekode': 'About the public source code',
  'Begge er 100 % gratis norske regnskapsprogrammer fra de samme utviklerne. Myntos har innebygd KI og åpent API for egne integrasjoner og agenter. Kronel er søsterprogrammet for deg som vil føre manuelt, helt uten KI. Du kan flytte regnskapet fritt mellom dem med en regnskapsdump (ZIP) inkludert alle PDF-er og bilder.':
    'Both are 100% free Norwegian accounting programs from the same developers. Myntos has built-in AI and an open API for custom integrations and agents. Kronel is our sister program for anyone who prefers manual bookkeeping, completely without AI. You can move freely between them with an accounting dump (ZIP) including every PDF and receipt image.',
  'Sammenlign Myntos og Kronel': 'Compare Myntos and Kronel',
  'Det tar et minutt å komme i gang. Du kan starte med et testforetak eller ditt eget selskap, og ta med deg hele regnskapet ut igjen når som helst.':
    'It takes a minute to get started. You can start with a test company or your own business, and export your entire set of books again at any time.',
};

const bundle: TranslationBundle = { exact };

export default bundle;
