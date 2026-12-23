import type { TranslationBundle, TranslationDict } from '../../types';
import { PUBLIC_SHARED_EXACT } from "./public_shared";
import { PUBLIC_SUBPROCESSORS_EXACT } from "./public_subprocessors";

/**
 * English translations for /databehandleravtale/ (GDPR Art. 28 Data Processing
 * Agreement), plus shared sub-processor entries and cross-link sentences added
 * to /personvern/ and /vilkar/.
 */
const EXACT: TranslationDict = {
  ...PUBLIC_SHARED_EXACT,
  ...PUBLIC_SUBPROCESSORS_EXACT,
  // --- Shared sub-processor additions (used by /personvern/ and /databehandleravtale/) ---
  'Gigahost AS': 'Gigahost AS',
  'Drift av applikasjonsserveren (API) som behandler forespørsler i Myntos':
    'Hosting of the application server (API) that processes requests in Myntos',
  'Norge (Sandefjord, norsk-eid datasenter)':
    'Norway (Sandefjord, Norwegian-owned data centre)',
  'Neon (PostgreSQL)': 'Neon (PostgreSQL)',
  'EØS (Frankfurt, Tyskland, eu-central-1)': 'EEA (Frankfurt, Germany, eu-central-1)',
  'Scaleway SAS (Transactional Email)': 'Scaleway SAS (Transactional Email)',
  'Utgående dokument-e-post når et selskap selv velger å sende fakturaer, faste fakturaer, tilbud, purringer eller kreditnotaer på e-post til kunder (mottakeradresse, emne, meldingstekst og vedlagt PDF). Brukes bare når selskapet velger e-postutsending':
    'Outbound document email when a company chooses to email invoices, recurring invoices, quotes, payment reminders, or credit notes to customers (recipient address, subject, message body, and attached PDF). Used only when the company chooses email delivery',
  'EØS (Paris, Frankrike, fr-par)': 'EEA (Paris, France, fr-par)',
  'KI-forslag, «Analyse», «KI-revisor» og KI-chat på «Lite», «Medium» og «Smart»: bilag som lastes opp (digitale PDF-er leses lokalt hos Myntos, bilder uten EXIF-stedsdata og skannede PDF-er leses direkte av valgt modell), offentlige opplysninger fra Enhetsregisteret, frivillige bilags- og fakturabeskrivelser, bilder i KI-boks eller KI-chat, bilagsopplysninger for «Analyse» (uten bilagsfilene), sammenstilte periodesammendrag og kontrollfunn for «Dyp KI-analyse» og «KI-revisor», samt regnskapssammendrag og relevante bokførte bilag ved spørsmål i KI-chat. Kan slås helt av per selskap under Innstillinger. Se punkt 6 og /ki/about/':
    'AI proposals, "Analysis", "AI auditor", and AI chat on "Lite", "Medium", and "Smart": uploaded receipts and invoices (digital PDFs are extracted locally in Myntos, while EXIF-stripped images and scanned PDFs are read directly by the chosen model), public company information from Enhetsregisteret, voluntary voucher and invoice descriptions, images in AI boxes or AI chat, voucher metadata for "Analysis" (without the attachment files), compiled period summaries and deterministic check findings for "Deep AI analysis" and "AI auditor", and accounting summaries plus relevant posted vouchers when asking questions in AI chat. Can be turned completely off per company under Settings. See section 6 and /ki/about/',

  // --- Updates in /personvern/ and /vilkar/ ---
  'Sist oppdatert 10. desember 2026.': 'Last updated 10 December 2026.',
  'Sist oppdatert 18. desember 2026.': 'Last updated 18 December 2026.',
  'Sist oppdatert 21. desember 2026.': 'Last updated 21 December 2026.',
  '3f4. Tredjepartskoblinger mot nettbutikk, betaling og kasse':
    '3f4. Third-party webshop, payment, and POS connections',
  'Kun aggregerte regnskapstall (ingen sluttkundedata); krypterte nøkler':
    'Aggregated accounting totals only (zero shopper PII); encrypted keys',
  'En eier eller administrator kan valgfritt koble selskapet til egne nettbutikker, betalingsformidlere eller kassasystemer (for eksempel Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp eller et eget kassasystem via signert webhook) under':
    'An owner or administrator may optionally connect the company to external webshops, payment gateways, or POS systems (such as Shopify, WooCommerce, Stripe, Vipps MobilePay, Klarna, Zettle, SumUp, or a custom POS via signed webhook) under',
  'Innstillinger for selskapet → Tilkoblinger': 'Company settings → Connections',
  '. Disse tjenestene velges og avtales direkte av selskapet, og er':
    '. These services are chosen and contracted directly by the company, and are',
  'underdatabehandlere av Lindeman Technologies AS. Selskapet er selv behandlingsansvarlig for avtalen med leverandøren det kobler til, inkludert eventuell behandling utenfor EØS hos leverandøren.':
    'sub-processors of Lindeman Technologies AS. The company is independently the data controller for its agreement with the connected provider, including any processing outside the EEA at that provider.',
  'Myntos bruker kun lesetilgang der leverandøren støtter det, og lagrer utelukkende':
    'Myntos uses read-only access where supported by the provider, and stores exclusively',
  'aggregerte regnskapstall': 'aggregated accounting totals',
  '(dagssalg og oppgjør fordelt på mva-satser, refusjoner, gebyrer, netto utbetaling og referanse) i databasen vår i EØS. Myntos lagrer':
    '(daily sales and settlements split by VAT rate, refunds, fees, net payout, and reference) in our EEA database. Myntos stores',
  'navn, e-postadresser, telefonnumre, adresser eller kortnumre til sluttkundene i nettbutikken eller kassen.':
    'no names, email addresses, phone numbers, addresses, or card numbers of end-customers from the webshop or POS.',
  'API-nøkler, OAuth-tokens og signeringshemmeligheter for webhooks krypteres på applikasjonsnivå med AES-256-GCM (med kolonnebundet AAD) og slettes umiddelbart når tilkoblingen fjernes eller når selskapet slettes. Synkroniserte oppgjør havner i':
    'API keys, OAuth tokens, and webhook signing secrets are encrypted at the application layer with AES-256-GCM (using column-bound AAD) and deleted immediately when the connection is removed or the company is deleted. Synced settlements land in',
  'for gjennomsyn som standard. Selv om automatisk bokføring slås på for entydige oppgjør i NOK, ligger bokførings- og dokumentasjonsansvaret (inkludert oppbevaring av Z-rapporter fra godkjent kassasystem etter kassasystemlova og bokføringsloven § 13) alltid hos selskapet.':
    'for review by default. Even when automatic booking is enabled for unambiguous NOK settlements, bookkeeping and documentation responsibility (including retaining Z-reports from a cash register compliant with the Cash Register Systems Act and Bookkeeping Act § 13) always remains with the company.',
  'Tredjepartsnøkler, OAuth-tokens og webhook-hemmeligheter for tilkoblede nettbutikker, betalingsformidlere og kassasystemer krypteres på applikasjonsnivå med AES-256-GCM og slettes umiddelbart ved frakobling eller sletting av selskapet.':
    'Third-party API keys, OAuth tokens, and webhook secrets for connected webshops, payment gateways, and POS systems are encrypted at the application layer with AES-256-GCM and deleted immediately on disconnect or company deletion.',
  '3f5. Mobilappen: kjørebok med GPS, biometri og deling':
    '3f5. Mobile app: GPS mileage logbook, biometrics, and file sharing',
  'Posisjon kun under aktiv kjøretur; rå GPS-spor lagres aldri på server':
    'Location only during active trips; raw GPS tracks are never stored on servers',
  'Når du bruker den valgfrie funksjonen': 'When you use the optional feature',
  'GPS-kjøretur': 'GPS trip',
  'i Myntos-appen på iOS eller Android, henter appen presis posisjon utelukkende mens en kjøretur er aktivt startet av deg (inkludert når skjermen er låst under turen, vist via låseskjermstatus og systemets posisjonsindikator). Appen ber aldri om bakgrunnstilgang til posisjon utenom aktive kjøreturer.':
    'in the Myntos app on iOS or Android, the app accesses precise location exclusively while you have actively started a drive (including while your screen is locked during the trip, shown via the lock-screen status and system location indicator). The app never requests background location access outside active drives.',
  'Rå GPS-koordinater og kjøreruter lagres aldri på Myntos sine servere og slettes fra enheten når turen stoppes. Kun start- og sluttkoordinatene slås opp direkte fra telefonen mot':
    'Raw GPS coordinates and routes are never stored on Myntos servers and are removed from the device when the trip ends. Only the start and end coordinates are looked up directly from the phone against',
  'Kartverkets åpne norske adresse-API': 'Kartverket\'s public Norwegian address API',
  '(ws.geonorge.no, Norge) for å foreslå norsk gateadresse. Bare det sammendraget du selv bekrefter og lagrer (dato, fra- og til-adresse, antall kilometer, formål og eventuelt registreringsnummer) lagres i selskapets regnskap etter bokføringsloven § 13.':
    '(ws.geonorge.no, Norway) to suggest a Norwegian street address. Only the summary that you review and save (date, start and end address, distance in kilometres, business purpose, and optional vehicle registration) is stored in the company\'s books under section 13 of the Norwegian Bookkeeping Act.',
  '(, Norge) for å foreslå norsk gateadresse. Bare det sammendraget du selv bekrefter og lagrer (dato, fra- og til-adresse, antall kilometer, formål og eventuelt registreringsnummer) lagres i selskapets regnskap etter bokføringsloven § 13.':
    '(, Norway) to suggest a Norwegian street address. Only the summary that you review and save (date, start and end address, distance in kilometres, business purpose, and optional vehicle registration) is stored in the company\'s books under section 13 of the Norwegian Bookkeeping Act.',
  'ws.geonorge.no': 'ws.geonorge.no',
  ', Norge) for å foreslå norsk gateadresse. Bare det sammendraget du selv bekrefter og lagrer (dato, fra- og til-adresse, antall kilometer, formål og eventuelt registreringsnummer) lagres i selskapets regnskap etter bokføringsloven § 13.':
    ', Norway) to suggest a Norwegian street address. Only the summary that you review and save (date, start and end address, distance in kilometres, business purpose, and optional vehicle registration) is stored in the company\'s books under section 13 of the Norwegian Bookkeeping Act.',
  'Biometrisk innlogging (Face ID, Touch ID eller Android-biometri) lagrer en privat nøkkel lokalt i enhetens sikre nøkkelring (Keychain eller Keystore); kun den offentlige nøkkelen registreres hos Myntos. Kamera, bildebibliotek, posisjon og deling av bilagsfiler fra andre apper brukes utelukkende til regnskapsfunksjonene du selv starter, aldri til annonsering eller sporing.':
    'Biometric sign-in (Face ID, Touch ID, or Android Biometrics) stores a private key locally inside the device\'s secure Keychain or Keystore; only the public key is registered with Myntos. Camera, photo library, location, and receipt file sharing from other apps are used solely for the accounting features you initiate, never for advertising or tracking.',
  'Vilkårene for vår rolle som databehandler står i':
    'The terms governing our role as data processor are set out in the',
  'databehandleravtalen (GDPR art. 28)': 'data processing agreement (GDPR Art. 28)',
  databehandleravtalen: 'the data processing agreement',
  'og': 'and',

  // --- /databehandleravtale/ page title, header & facts card ---
  'Databehandleravtale (GDPR art. 28) | Myntos': 'Data processing agreement (GDPR Art. 28) | Myntos',
  'Standard norsk databehandleravtale etter personvernforordningen (GDPR) artikkel 28 mellom kundens virksomhet som behandlingsansvarlig og Lindeman Technologies AS som databehandler for Myntos på myntos.no.':
    'Standard Norwegian data processing agreement under Article 28 of the GDPR between the customer\'s company as data controller and Lindeman Technologies AS as data processor for Myntos at myntos.no.',
  'GDPR art. 28': 'GDPR Art. 28',
  'Lagring i Norge og EØS': 'Storage in Norway and the EEA',
  'Null modelltrening': 'Zero model training',
  'Full SAF-T- og ZIP-eksport': 'Full SAF-T and ZIP export',
  'Skriv ut / lagre som PDF': 'Print / save as PDF',
  Avtalefakta: 'Agreement summary',
  Databehandler: 'Data processor',
  'Lindeman Technologies AS': 'Lindeman Technologies AS',
  'Org.nr.': 'Org. no.',
  Behandlingsansvarlig: 'Data controller',
  'Kundens virksomhet i Myntos': 'Customer\'s company in Myntos',
  'Rettslig grunnlag': 'Legal basis',
  'GDPR artikkel 28': 'GDPR Article 28',
  Versjonsdato: 'Version date',
  '10. desember 2026 (2026-12-10)': '10 December 2026 (2026-12-10)',
  '18. desember 2026 (2026-12-18)': '18 December 2026 (2026-12-18)',
  '21. desember 2026 (2026-12-21)': '21 December 2026 (2026-12-21)',
  Kontakt: 'Contact',

  // --- Table of contents ---
  '1. Parter, virkeområde og varighet': '1. Parties, scope, and duration',
  '2. Formål, registrerte og opplysninger': '2. Purpose, data subjects, and personal data',
  '3. Databehandlers plikter': '3. Obligations of the data processor',
  '4. Sikkerhetstiltak (GDPR art. 32)': '4. Security measures (GDPR Art. 32)',
  '5. Underdatabehandlere og EØS': '5. Sub-processors and EEA storage',
  '6. KI-behandling og null modelltrening': '6. AI processing and zero model training',
  '7. Varsling ved sikkerhetsbrudd': '7. Personal data breach notification',
  '8. Innsyn, revisjon og kontroll': '8. Audit, inspection, and oversight',
  '9. Opphør, utlevering og sletting': '9. Termination, export, and erasure',
  '10. Ansvar, lovvalg og verneting': '10. Liability, governing law, and venue',
  'Arkiv- og signaturfelt': 'Archive and signature block',

  // --- Summary card ---
  'Kundens virksomhet er behandlingsansvarlig for alt som legges inn i regnskapet; Lindeman Technologies AS (org.nr. 938 193 045) er databehandler.':
    'The customer\'s company is the data controller for everything entered into the books; Lindeman Technologies AS (org. no. 938 193 045) is the data processor.',
  'Avtalen gjelder automatisk ved opprettelse og bruk av et selskap i Myntos på myntos.no, og kan skrives ut eller lagres som PDF til eget arkiv.':
    'This agreement takes effect automatically when creating and using a company in Myntos at myntos.no, and can be printed or saved as a PDF for your internal compliance archive.',
  'All regnskapsdata, database og bilagsarkiv lagres utelukkende i Norge og EØS.':
    'All accounting data, the database, and the voucher archive are stored exclusively in Norway and the EEA.',
  'Innebygd KI kjører kun i Norge og EU, trener aldri modeller, og kan slås helt av per selskap.':
    'Built-in AI runs strictly in Norway and the EU, never trains models, and can be turned completely off per company.',
  'Selskapet kan når som helst eksportere hele regnskapet som SAF-T og komplett ZIP-arkiv med alle bilag og SHA-256-sjekksummer.':
    'The company can export its entire books at any time as SAF-T and a complete ZIP archive containing all vouchers and SHA-256 checksums.',
  'Kildekoden er offentlig tilgjengelig, slik at sikkerhetstiltak og sletterutiner kan ettergås direkte.':
    'The source code is publicly available, allowing security measures and erasure routines to be inspected directly.',

  // --- Section 1 ---
  'Denne databehandleravtalen regulerer behandlingen av personopplysninger som':
    'This data processing agreement governs the processing of personal data carried out by',
  '(org.nr. 938 193 045, Trondheim, Norge, «Databehandler») utfører på vegne av virksomheten som oppretter og bruker et regnskap i Myntos på myntos.no («Behandlingsansvarlig»).':
    '(org. no. 938 193 045, Trondheim, Norway, "Data Processor") on behalf of the company or organisation that creates and maintains books in Myntos at myntos.no ("Data Controller").',
  'Avtalen inngås og trer i kraft som en integrert del av':
    'This agreement is entered into and takes effect as an integral part of',
  'når Behandlingsansvarlig oppretter et selskap eller tar i bruk Myntos som driftet tjeneste på myntos.no. Den gjelder så lenge Databehandler lagrer eller på annen måte behandler personopplysninger på vegne av Behandlingsansvarlig, herunder gjennom eventuell lovpålagt oppbevaringsperiode etter bokføringsloven § 13 frem til endelig sletting (se punkt 9).':
    'when the Data Controller sets up a company or begins using Myntos as a hosted service at myntos.no. It remains in force for as long as the Data Processor stores or otherwise processes personal data on behalf of the Data Controller, including throughout any statutory retention period under section 13 of the Norwegian Bookkeeping Act until final erasure (see section 9).',
  'Avtalen gjelder kun for Myntos som driftet tjeneste hos Lindeman Technologies AS. Dersom Behandlingsansvarlig kjører Myntos på egen infrastruktur under Elastic License 2.0, har Lindeman Technologies AS ingen tilgang til dataene, og denne avtalen kommer ikke til anvendelse.':
    'This agreement applies solely to Myntos as a hosted service operated by Lindeman Technologies AS. If the Data Controller runs Myntos on its own infrastructure under the Elastic License 2.0, Lindeman Technologies AS has no access to the data and this agreement does not apply.',
  'For opplysninger som knytter seg direkte til den enkelte brukerkontoen, sikkerhet på plattformen og fakturering av valgfrie KI-planer, er Lindeman Technologies AS selv behandlingsansvarlig; se':
    'For personal data tied directly to individual user accounts, platform security, and billing of optional AI plans, Lindeman Technologies AS acts as an independent data controller; see the',
  '. Ved motstrid mellom bruksvilkårene og denne databehandleravtalen om behandling av personopplysninger går denne databehandleravtalen foran.':
    '. In the event of conflict between the terms of use and this data processing agreement regarding the processing of personal data, this data processing agreement prevails.',
  'Gjeldende versjon er datert': 'The current version is dated',
  '10. desember 2026': '10 December 2026',
  '18. desember 2026': '18 December 2026',
  '21. desember 2026': '21 December 2026',
  '). Vesentlige endringer varsles registrerte brukere på e-post før de trer i kraft, og tidligere versjoner kan ettergås i den offentlige kildekoden.':
    '). Material changes are notified to registered users by email before taking effect, and previous versions can be reviewed in the public source code.',

  // --- Section 2 ---
  '2. Formål, kategorier av registrerte og personopplysninger':
    '2. Purpose, categories of data subjects, and personal data',
  'Formålet med behandlingen er å levere, drifte, sikre og vedlikeholde regnskapsprogrammet Myntos i samsvar med Behandlingsansvarliges bruk av tjenesten. Dette omfatter dobbel bokføring, bilagsarkiv, utstedelse og mottak av faktura og EHF, leverandørreskontro, lønn og a-melding, timelister, reiseregning og utlegg, mva-melding, skattemelding med næringsspesifikasjon, aksjeeierbok (RF-1086), årsregnskap (RR-0002), bankavstemming, analyse, valgfri innebygd KI-bistand samt lovpålagt eksport (SAF-T og komplett arkiv).':
    'The purpose of the processing is to deliver, operate, secure, and maintain the Myntos accounting software in accordance with the Data Controller\'s use of the service. This covers double-entry bookkeeping, voucher archiving, issuing and receiving invoices and EHF, accounts payable, payroll and A-melding, timesheets, travel and expense claims, VAT returns, tax returns with business specifications, shareholder registers (RF-1086), annual accounts (RR-0002), bank reconciliation, analysis, optional built-in AI assistance, and statutory exports (SAF-T and complete archives).',
  'Behandlingens art omfatter innsamling, registrering, organisering, strukturering, lagring, visning, eksport, oversendelse etter brukerens direkte instruks (for eksempel utsendelse av EHF over Peppol eller innlevering via ID-porten og Altinn) og sletting.':
    'The nature of the processing includes collection, recording, organisation, structuring, storage, display, export, transmission upon direct user instruction (such as sending EHF over Peppol or filing via ID-porten and Altinn), and erasure.',
  'Kategorier av registrerte': 'Categories of data subjects',
  'Typer personopplysninger': 'Types of personal data',
  'Brukere, regnskapsførere og revisorer': 'Users, accountants, and auditors',
  'Navn, e-postadresse, rolle og tilganger i selskapet, bokførings- og godkjenningsspor (hvem som førte, attesterte eller sendte inn), samt innloggings- og sikkerhetsdata.':
    'Name, email address, company role and permissions, bookkeeping and approval audit trails (who posted, approved, or filed), and login and security records.',
  'Ansatte, styremedlemmer og lønnsmottakere': 'Employees, board members, and payroll recipients',
  'Navn, fødselsnummer eller D-nummer (kryptert ved lagring og maskert i grensesnitt), adresse, bankkontonummer, ansettelsesforhold, skattekort, lønn, feriepenger, pensjon (OTP), timelister, fravær og reiseregninger/utlegg.':
    'Name, Norwegian national identity number or D-number (encrypted at rest and masked in the interface), address, bank account number, employment details, tax card, salary, holiday pay, occupational pension (OTP), timesheets, absence records, and travel/expense claims.',
  'Kunder, leverandører og kontaktpersoner': 'Customers, suppliers, and contact persons',
  'Navn, organisasjonsnummer, adresse, kontaktinformasjon, kontonummer, fakturahistorikk, betalinger, purringer og utsendte eller mottatte EHF-dokumenter.':
    'Name, organisation number, address, contact details, bank account number, invoice history, payments, payment reminders, and sent or received EHF documents.',
  'Aksjeeiere i aksjeselskaper': 'Shareholders in limited liability companies (AS)',
  'Navn, fødselsnummer eller organisasjonsnummer (benyttet ved aksjeeierbok etter aksjeloven § 4-5 og RF-1086 etter skatteforvaltningsloven § 7-7), eierandeler, utbytte og kapitalhendelser.':
    'Name, national identity number or organisation number (used for the shareholder register under section 4-5 of the Norwegian Limited Liability Companies Act and RF-1086 under section 7-7 of the Tax Administration Act), shareholdings, dividends, and capital events.',
  'Personer nevnt i bilagsarkiv og kontoutskrifter':
    'Individuals named in vouchers and bank statements',
  'Navn, betalingsreferanser og andre opplysninger som fremgår av opplastede PDF-er, kvitteringsbilder, EHF-filer, e-postbilag og importerte kontoutskrifter.':
    'Names, payment references, and other details appearing in uploaded PDFs, receipt images, EHF files, emailed vouchers, and imported bank statements.',
  'Særlige kategorier personopplysninger (GDPR art. 9):':
    'Special categories of personal data (GDPR Art. 9):',
  'Myntos er et regnskaps- og lønnsprogram og ikke ment for behandling av helse- eller andre sensitive personopplysninger utover det som følger av norsk lønns-, skatte- og arbeidsrett (for eksempel registrering av sykefraværsperioder og inntektsmelding til NAV ved bruk av lønns- og fraværsmodulen). Behandlingsansvarlig er ansvarlig for å ha lovlig grunnlag etter GDPR art. 6 og eventuelt art. 9, og for ikke å laste opp sensitive opplysninger i fritekst eller bilag som ikke hører hjemme i regnskapet.':
    'Myntos is an accounting and payroll program and is not intended for processing health or other sensitive personal data beyond what follows from Norwegian payroll, tax, and employment law (such as recording sick-leave periods and NAV income reports when using the payroll and absence modules). The Data Controller is responsible for ensuring a lawful basis under GDPR Art. 6 and where applicable Art. 9, and for not uploading sensitive details in free text or attachments that do not belong in the books.',

  // --- Section 3 ---
  'Kun etter dokumentert instruks (GDPR art. 28 nr. 3 bokstav a):':
    'Only on documented instructions (GDPR Art. 28(3)(a)):',
  'Databehandler skal kun behandle personopplysninger etter dokumentert instruks fra Behandlingsansvarlig, slik denne fremgår av databehandleravtalen, bruksvilkårene og de handlinger og innstillinger autoriserte brukere utfører i Myntos, med mindre behandlingen kreves av norsk lov eller EØS-rett. Databehandler skal umiddelbart underrette Behandlingsansvarlig dersom en instruks etter Databehandlers vurdering er i strid med personvernregelverket.':
    'The Data Processor shall process personal data solely on documented instructions from the Data Controller, as set out in this data processing agreement, the terms of use, and the actions and settings performed by authorised users in Myntos, unless processing is required by Norwegian or EEA law. The Data Processor shall immediately inform the Data Controller if, in its opinion, an instruction infringes data protection law.',
  'Ingen egen bruk av regnskapsdata:': 'No independent use of accounting data:',
  'Databehandler bruker ikke Behandlingsansvarliges personopplysninger til egne formål, ikke til annonsering, profilering, videresalg, bransjestatistikk eller trening av KI-modeller. Eventuell frivillig deling for å forbedre Myntos (':
    'The Data Processor never uses the Data Controller\'s personal data for its own purposes, never for advertising, profiling, resale, industry statistics, or AI model training. Any voluntary sharing to improve Myntos (',
  datadeling: 'data sharing',
  ') står alltid på «Ingenting» som standard og krever aktivt samtykke fra eier eller administrator per selskap.':
    ') always defaults to "Nothing" and requires an explicit opt-in from an owner or administrator per company.',
  'Taushetsplikt (GDPR art. 28 nr. 3 bokstav b):': 'Confidentiality (GDPR Art. 28(3)(b)):',
  'Databehandler sikrer at personer som er autorisert til å behandle personopplysningene eller drifte systemene, er underlagt taushetsplikt. Databehandler åpner eller leser ikke selskapets regnskap, med unntak av når Behandlingsansvarlig ber om bistand i en konkret sak, eller når det er strengt nødvendig for å rette en teknisk feil eller stanse misbruk.':
    'The Data Processor ensures that persons authorised to process personal data or operate the systems are bound by confidentiality. The Data Processor does not open or read the company\'s books except when the Data Controller requests assistance with a specific matter, or when strictly necessary to fix a technical fault or stop abuse.',
  'Bistand ved registrertes rettigheter (GDPR art. 28 nr. 3 bokstav e):':
    'Assistance with data subject rights (GDPR Art. 28(3)(e)):',
  'Databehandler skal, hensyntatt behandlingens art og ved egnede tekniske og organisatoriske tiltak, bistå Behandlingsansvarlig med å besvare forespørsler fra registrerte om innsyn, retting, sletting, begrensning og dataportabilitet. Behandlingsansvarlig kan selv hente ut, rette og eksportere data i Myntos, og kan kontakte':
    'Taking into account the nature of the processing, the Data Processor shall assist the Data Controller by appropriate technical and organisational measures in fulfilling requests from data subjects regarding access, rectification, erasure, restriction, and portability. The Data Controller can retrieve, correct, and export data directly in Myntos, and may contact',
  'ved behov for ytterligere bistand.': 'whenever additional assistance is needed.',
  'Bistand ved sikkerhet, avvik og vurdering av personvernkonsekvenser (GDPR art. 28 nr. 3 bokstav f):':
    'Assistance with security, breaches, and DPIAs (GDPR Art. 28(3)(f)):',
  'Databehandler skal bistå Behandlingsansvarlig med å overholde pliktene etter GDPR artikkel 32 til 36, herunder informasjonssikkerhet, avviksmelding, personvernkonsekvensvurdering (DPIA) og eventuelle forhåndsdrøftelser med Datatilsynet, basert på opplysningene som er tilgjengelige for Databehandler.':
    'The Data Processor shall assist the Data Controller in ensuring compliance with obligations under GDPR Articles 32 to 36, including information security, breach notifications, data protection impact assessments (DPIAs), and prior consultations with the Norwegian Data Protection Authority (Datatilsynet), taking into account the information available to the Data Processor.',
  'Behandlingsansvarliges ansvar:': 'Responsibilities of the Data Controller:',
  'Behandlingsansvarlig er ansvarlig for eget behandlingsgrunnlag, for å informere sine ansatte, kunder, leverandører og aksjeeiere om behandlingen, for å tildele riktige brukerroller og tilganger i selskapet, samt for å oppfylle bokførings- og oppbevaringsplikten etter norsk lov.':
    'The Data Controller is responsible for its own lawful basis for processing, informing its employees, customers, suppliers, and shareholders about the processing, assigning appropriate user roles and access within the company, and complying with Norwegian bookkeeping and retention obligations.',

  // --- Section 4 ---
  '4. Tekniske og organisatoriske sikkerhetstiltak (GDPR art. 32)':
    '4. Technical and organisational security measures (GDPR Art. 32)',
  'Databehandler iverksetter og vedlikeholder egnede tekniske og organisatoriske tiltak for å oppnå et sikkerhetsnivå som står i forhold til risikoen ved behandling av regnskaps- og lønnsdata:':
    'The Data Processor implements and maintains appropriate technical and organisational measures to ensure a level of security appropriate to the risk of processing accounting and payroll data:',
  'Kryptering i transitt og ved lagring:': 'Encryption in transit and at rest:',
  'All trafikk mellom nettleser, API, database og dokumentlager krypteres med HTTPS/TLS. Databasen og dokumentlageret krypteres ved lagring hos infrastrukturleverandørene. Særlig beskyttelsesverdige verdier, blant annet ansattes fødselsnummer, tofaktorhemmeligheter (TOTP), signeringshemmeligheter for webhooks, tilkoblede e-postpålogginger og tilgangsnøkler for tredjepartstilkoblinger (nettbutikk, betaling og kasse), krypteres i tillegg på applikasjonsnivå med Fernet- og AES-256-GCM-kryptering. Passord lagres kun som Argon2id-hash, og økt-, invitasjons- og API-nøkler lagres utelukkende som SHA-256-hash.':
    'All traffic between browser, API, database, and document storage is encrypted using HTTPS/TLS. The database and document archive are encrypted at rest by the infrastructure providers. Particularly sensitive fields, including employee national identity numbers, TOTP two-factor secrets, webhook signing secrets, connected mailbox credentials, and third-party connector keys (webshop, payment, and POS), are additionally encrypted at the application layer with Fernet and AES-256-GCM encryption. Passwords are stored exclusively as Argon2id hashes, and session, invitation, and API keys solely as SHA-256 hashes.',
  'Per-selskap-isolasjon:': 'Per-company isolation:',
  'Tilgang gis per bruker per selskap. Alle oppslag i API, database og dokumentlager avgrenses eksplisitt mot aktivt selskap, slik at data fra ulike virksomheter ikke kan blandes eller leses på tvers.':
    'Access is granted per user per company. Every lookup in the API, database, and document storage is explicitly scoped to the active company so data from different companies cannot be mixed or read across boundaries.',
  'Rollebasert tilgang og sterk innlogging:': 'Role-based access and strong authentication:',
  'Tilganger styres gjennom faste roller («Eier», «Administrator», «Medlem», «Leser» samt avgrensede ansatt- og timelisteroller uten innsyn i regnskapet). Kontoer støtter tofaktorautentisering (TOTP med engangskoder), passnøkler (WebAuthn), BankID-innlogging (uten fødselsnummer) og umiddelbar avslutning av aktive økter.':
    'Permissions are enforced through fixed roles ("Owner", "Administrator", "Member", "Viewer", plus isolated employee and timesheet roles with zero access to the accounting books). Accounts support two-factor authentication (TOTP with single-use recovery codes), WebAuthn passkeys, BankID sign-in (without requesting national identity numbers), and immediate revocation of active sessions.',
  'Uforanderlig bilagsarkiv og integritet:': 'Immutable voucher archive and integrity:',
  'Bokførte bilag kan ikke endres eller slettes, men korrigeres gjennom koblede reverseringer i samsvar med bokføringsloven. Bilagsarkivet er append-only, og hver opplastet fil får beregnet og lagret kryptografisk SHA-256-sjekksum slik at integriteten kan kontrolleres.':
    'Posted vouchers cannot be altered or deleted and are corrected exclusively through linked reversals in accordance with the Norwegian Bookkeeping Act. The voucher archive is append-only, and every uploaded file has a cryptographic SHA-256 checksum calculated and stored so integrity can be verified.',
  'Minimal logging uten regnskapsdata:': 'Minimal logging without accounting data:',
  'Tekniske feillogger lagrer kun hvor i koden en feil oppsto, rute uten identifiserende parametere og tidspunkt, aldri navn, fødselsnummer, regnskapstall eller bilagsinnhold. Myntos laster ingen tredjeparts sporings- eller annonseskript.':
    'Technical error logs record only where in the code a failure occurred, the route without identifying parameters, and the timestamp, never names, national identity numbers, accounting figures, or voucher contents. Myntos loads zero third-party tracking or advertising scripts.',
  'Kontroll på API-nøkler og myndighetsinnsending:': 'API key controls and authority filings:',
  'Nøkler for KI-agenter og integrasjoner er avslått som standard, gjelder bare ett selskap, kan aldri endre bankkontonummer, administrere tilganger eller godkjenne egne forespørsler, og innsending til Skatteetaten eller Brønnøysundregistrene skjer alltid med brukerens egen ID-porten eller selskapets godkjente Altinn-systembruker.':
    'Keys for AI agents and integrations are disabled by default, scoped to a single company, can never alter bank account numbers, manage access, or approve their own requests, and submissions to Skatteetaten or the Brønnøysund Register Centre always require the user\'s own ID-porten login or the company\'s approved Altinn system user.',
  'Sikkerhetskopiering og driftskontroll:': 'Backups and operational security:',
  'Databasen har løpende sikkerhetskopiering (point-in-time recovery) i EU, og applikasjonsserveren i Norge driftes med begrenset administrasjonstilgang, brannmur og løpende sikkerhetsoppdateringer.':
    'The database has continuous point-in-time recovery backups in the EU, and the application server in Norway is operated with restricted administrative access, a firewall, and continuous security updates.',

  // --- Section 5 ---
  '5. Underdatabehandlere og lagring i EØS': '5. Sub-processors and storage in the EEA',
  'Behandlingsansvarlig gir med denne avtalen generell skriftlig forhåndsgodkjenning (GDPR art. 28 nr. 2) til at Databehandler benytter underdatabehandlerne som fremgår av tabellen under. Databehandler inngår skriftlige databehandleravtaler med hver underdatabehandler som pålegger minst tilsvarende personvernforpliktelser som i denne avtalen (GDPR art. 28 nr. 4), og forblir fullt ansvarlig overfor Behandlingsansvarlig for underdatabehandlernes oppfyllelse av sine plikter.':
    'By this agreement, the Data Controller grants general written authorisation (GDPR Art. 28(2)) for the Data Processor to engage the sub-processors listed in the table below. The Data Processor enters into written data processing agreements with each sub-processor imposing data protection obligations at least equivalent to those in this agreement (GDPR Art. 28(4)), and remains fully liable to the Data Controller for the performance of each sub-processor\'s obligations.',
  'Varsling ved endringer:': 'Notice of changes:',
  'Databehandler varsler registrerte brukere på e-post minst':
    'The Data Processor notifies registered users by email at least',
  '30 dager': '30 days',
  'før en ny underdatabehandler tas i bruk eller en eksisterende skiftes ut for behandling av regnskapsdata, og oppdaterer både denne avtalen og':
    'before engaging a new sub-processor or replacing an existing one for accounting data, and updates both this agreement and',
  '. Behandlingsansvarlig kan motsette seg endringen ved saklig grunn ved henvendelse til':
    '. The Data Controller may object on reasonable grounds by contacting',
  '. Dersom partene ikke kommer til enighet, kan Behandlingsansvarlig eksportere alle sine data og avslutte bruken av tjenesten uten oppsigelsestid eller kostnad.':
    '. If the parties cannot reach a resolution, the Data Controller may export all of its data and terminate use of the service with no notice period or fee.',
  Underdatabehandler: 'Sub-processor',
  'Formål og behandling': 'Purpose and processing',
  'Forholdet til andre parter som ikke er underdatabehandlere etter denne avtalen:':
    'Relationship to other parties that are not sub-processors under this agreement:',
  'Skatteetaten, Altinn og Digitaliseringsdirektoratet (ID-porten) er selvstendig behandlingsansvarlige i Norge for lovpålagte meldinger som sendes inn av virksomheten. Innlogging med Google eller Microsoft velges eventuelt av den enkelte bruker, og Mollie B.V. benyttes kun dersom en eier betaler en KI-plan med kort (uten tilgang til regnskapet, som selvstendig behandlingsansvarlig for kortopplysninger). Dersom Behandlingsansvarlig selv aktiverer API-nøkler for egne KI-agenter, kobler til egen KI-backend (':
    'Skatteetaten, Altinn, and Digdir (ID-porten) act as independent data controllers in Norway for statutory filings submitted by the company. Sign-in with Google or Microsoft is optionally chosen by each user, and Mollie B.V. is used only if an owner pays for an AI plan by card (with zero access to the books, acting as independent controller for payment card details). If the Data Controller enables API keys for its own AI agents, connects a custom AI backend (',
  '), kobler til en ekstern e-postboks, kobler til nettbutikk-, betalings- eller kassasystemer (':
    '), connects an external email mailbox, connects webshop, payment, or POS systems (',
  ') eller oppretter utgående webhooks (': ') or configures outbound webhooks (',
  '), er Behandlingsansvarlig selv ansvarlig for valgt leverandør eller mottaker og eventuelle overføringer utenfor EØS.':
    '), the Data Controller is independently responsible for the chosen provider or recipient and any transfers outside the EEA.',
  'Lagring i EØS og bokføringsforskriften § 7-5:':
    'EEA storage and the Bookkeeping Regulation § 7-5:',
  'Alt lagret regnskapsmateriale ligger utelukkende i Norge og EØS (applikasjonsserver i Sandefjord, PostgreSQL-database hos Neon i Frankfurt og bilagsarkiv i Cloudflare R2 med jurisdiksjon «eu»). Etter bokføringsforskriften § 7-5 er oppbevaring av elektronisk regnskapsmateriale i et annet EØS-land tillatt uten søknad om dispensasjon når virksomheten sender skriftlig melding til skattekontoret og holder materialet lesbart og utskrivbart fra terminal i Norge. Myntos lager et ferdig utfylt meldingsbrev etter § 7-5 (PDF og tekst) under':
    'All stored accounting material resides exclusively in Norway and the EEA (application server in Sandefjord, PostgreSQL database at Neon in Frankfurt, and voucher archive in Cloudflare R2 with jurisdiction "eu"). Under section 7-5 of the Norwegian Bookkeeping Regulation (bokføringsforskriften), keeping electronic accounting material in another EEA state is permitted without applying for dispensation once the company sends written notification to Skatteetaten and keeps records readable and printable from a terminal in Norway. Myntos generates a pre-filled § 7-5 notification letter (PDF and plain text) under',
  'SAF-T og eksport': 'SAF-T and export',

  // --- Section 6 ---
  'Innebygde KI-funksjoner i Myntos (bilagslesing, fakturalinjer, «Analyse», «Dyp KI-analyse», «KI-revisor» og KI-chat) behandler data utelukkende i Norge og EU/EØS:':
    'Built-in AI features in Myntos (receipt reading, invoice lines, "Analysis", "Deep AI analysis", "AI auditor", and AI chat) process data strictly inside Norway and the EU/EEA:',
  'Norge og EU/EØS uten lagring:': 'Norway and EU/EEA with no retention:',
  'Digitale PDF-er leses lokalt i Myntos uten KI-kall. Nivået «Lite» og bakgrunnslesing av bilag for «Analyse» kjører på Løynds egne servere i Norge uten lagring. Nivåene «Medium» og «Smart» (på valgfri KI-plan) kjører på Løynds servere i Norge når de er ledige, og ellers hos Løynds underdatabehandler OVHcloud (AI Endpoints) i Frankrike uten lagring. Toppnivået «Ultra» (kun ved aktivt valg på KI Pro eller KI Ekspert) kjører på Google Cloud Vertex AI i EU (multiregion':
    'Digital PDFs are read locally in Myntos with zero AI calls. The "Lite" level and background voucher reading for "Analysis" run on Løynd\'s own servers in Norway with no retention. The "Medium" and "Smart" levels (on optional AI plans) run on Løynd\'s servers in Norway when available and otherwise at Løynd\'s sub-processor OVHcloud (AI Endpoints) in France with no retention. The flagship "Ultra" level (only when actively chosen on AI Pro or AI Expert) runs on Google Cloud Vertex AI in the EU (multi-region',
  ') med kortvarig minnebuffer i RAM (': ') with short-lived in-memory RAM caching (',
  ', aldri lagret på disk; automatiske sikkerhetsfiltre hos Google kan i unntakstilfeller lagre en flagget forespørsel i EU i inntil 90 dager for misbrukskontroll). Bilder (uten EXIF-stedsdata) og skannede PDF-er leses direkte av det KI-nivået brukeren velger.':
    ', never written to disk; automated safety filters at Google may in exceptional cases retain a flagged request in the EU for up to 90 days for abuse review). Images (without EXIF location data) and scanned PDFs are read natively by the AI level chosen by the user.',
  'Null modelltrening:': 'Zero model training:',
  'Verken Databehandler, Løynd, OVHcloud eller Google Cloud (Vertex AI) bruker regnskapsdata, bilag, spørsmål eller analyser til å trene eller videreutvikle KI-modeller.':
    'Neither the Data Processor, Løynd, OVHcloud, nor Google Cloud (Vertex AI) uses accounting data, vouchers, prompts, or analyses to train or fine-tune AI models.',
  'Valgfritt og kan slås av per selskap:': 'Optional and can be turned off per company:',
  'En eier eller administrator kan når som helst slå innebygd KI helt av under':
    'An owner or administrator can turn built-in AI completely off at any time under',
  '. Når bryteren er av, sendes ingen dokumenter, tekster eller regnskapstall til noen KI-leverandør. Lagrede KI-analyser kan også slettes når som helst på':
    '. When switched off, no documents, texts, or accounting figures are sent to any AI provider. Stored AI analyses can also be deleted at any time on',
  'uten at bokførte bilag berøres.': 'without affecting posted vouchers.',
  'Menneskelig kontroll:': 'Human oversight:',
  'Innebygd KI foreslår føringer, fakturalinjer og kontroller, men bokfører ingenting uten brukerens bekreftelse, med mindre eier eller administrator selv har slått på regelstyrt autopostering med egne beløps- og tillitsgrenser. Se full oversikt over hvilke felter som sendes på':
    'Built-in AI proposes entries, invoice lines, and checks, but posts nothing without user confirmation unless an owner or administrator has explicitly enabled rule-based autoposting with their own amount and confidence ceilings. See the full overview of fields sent on',

  // --- Section 7 ---
  '7. Varsling ved brudd på personopplysningssikkerheten':
    '7. Notification of personal data breaches',
  'Dersom Databehandler blir kjent med et brudd på personopplysningssikkerheten (GDPR art. 33) som omfatter personopplysninger behandlet på vegne av Behandlingsansvarlig, skal Databehandler varsle Behandlingsansvarlig på e-post':
    'If the Data Processor becomes aware of a personal data breach (GDPR Art. 33) affecting personal data processed on behalf of the Data Controller, the Data Processor shall notify the Data Controller by email',
  'uten ugrunnet opphold': 'without undue delay',
  ', og normalt innen 24 til 48 timer, slik at Behandlingsansvarlig kan vurdere og overholde 72-timersfristen for melding til Datatilsynet.':
    ', and normally within 24 to 48 hours, enabling the Data Controller to assess and meet the 72-hour deadline for notifying Datatilsynet.',
  'Varselet skal, så langt opplysningene foreligger og ellers med fortløpende oppdateringer, beskrive:':
    'The notification shall, to the extent available and with ongoing updates as further information emerges, describe:',
  'arten av sikkerhetsbruddet, inkludert kategorier og omtrentlig omfang av berørte registrerte og opplysninger,':
    'the nature of the personal data breach, including the categories and approximate scope of affected data subjects and records,',
  'sannsynlige konsekvenser av bruddet,': 'the likely consequences of the breach,',
  'tiltak som er iverksatt eller foreslås iverksatt for å håndtere bruddet og begrense skadevirkninger, og':
    'the measures taken or proposed to address the breach and mitigate its adverse effects, and',
  'kontaktpunkt hos Databehandler (': 'the contact point at the Data Processor (',
  ') for ytterligere informasjon.': ') for further information.',
  'Databehandler dokumenterer alle brudd på personopplysningssikkerheten, faktiske forhold, virkninger og iverksatte utbedringstiltak, og bistår Behandlingsansvarlig ved behov i kontakten med Datatilsynet og berørte registrerte.':
    'The Data Processor documents all personal data breaches, including facts, effects, and remedial actions taken, and assists the Data Controller where needed in communicating with Datatilsynet and affected data subjects.',

  // --- Section 8 ---
  'Databehandler gjør tilgjengelig all informasjon som er nødvendig for å påvise at pliktene etter GDPR artikkel 28 og denne avtalen overholdes (GDPR art. 28 nr. 3 bokstav h).':
    'The Data Processor makes available all information necessary to demonstrate compliance with the obligations laid down in GDPR Article 28 and this agreement (GDPR Art. 28(3)(h)).',
  'Offentlig kildekode:': 'Public source code:',
  'Kildekoden til Myntos er offentlig tilgjengelig (offentlig kildekode under Elastic License 2.0), slik at Behandlingsansvarlig og revisor kan ettergå tilgangskontroller, datamodell, kryptering og sletterutiner direkte i koden.':
    'Myntos\'s source code is publicly available (public source code under the Elastic License 2.0), allowing the Data Controller and its auditor to inspect access controls, data models, encryption, and erasure routines directly in the code.',
  'Dokumentasjon og revisjon:': 'Documentation and audits:',
  'Behandlingsansvarlig, eller en uavhengig revisor utpekt av Behandlingsansvarlig som er bundet av taushetsplikt og ikke er konkurrent av Databehandler, har rett til å gjennomføre rimelige revisjoner etter skriftlig forhåndsvarsel på minst 30 dager. Revisjon gjennomføres fortrinnsvis ved skriftlig dokumentasjonsgjennomgang og spørsmål til':
    'The Data Controller, or an independent auditor mandated by the Data Controller who is bound by confidentiality and is not a competitor of the Data Processor, has the right to conduct reasonable audits with at least 30 days\' prior written notice. Audits are primarily conducted via written documentation review and inquiries sent to',
  'Avgrensning og kostnader:': 'Scope and costs:',
  'Revisjon skal ikke forstyrre normal drift eller gi innsyn i andre kunders data eller forretningshemmeligheter. Behandlingsansvarlig bærer egne kostnader ved revisjon samt rimelig medgått tid hos Databehandler utover ordinær skriftlig dokumentasjon, med mindre revisjonen avdekker vesentlige brudd på denne avtalen fra Databehandlers side.':
    'Audits must not disrupt normal operations or grant access to other customers\' data or trade secrets. The Data Controller bears its own audit costs and reasonable time spent by the Data Processor beyond ordinary written documentation, unless the audit reveals material breaches of this agreement by the Data Processor.',

  // --- Section 9 ---
  'Utlevering og eksport:': 'Return and export:',
  'Behandlingsansvarlig har ingen bindingstid og kan når som helst laste ned hele regnskapet selv under':
    'The Data Controller has no lock-in period and can download its entire set of books at any time under',
  'SAF-T Financial (XML, v1.30 / v1.40)': 'SAF-T Financial (XML, v1.30 / v1.40)',
  'for hvert regnskapsår med bokførte bilag, og':
    'for every financial year with posted vouchers, and',
  'Komplett eksport (ZIP-arkiv)': 'Complete export (ZIP archive)',
  'som samler alle SAF-T-filer, Excel-arbeidsbøker per år, hele bilagsarkivet (PDF-er og bilder), utstedte fakturaer (PDF og EHF XML) og purringer, kontoutskrifter, arkiverte lønnsslipper, arkiverte innleveringer og kvitteringer, mottatte EHF- og e-postbilag, dokumenter fra tidligere program, samt en manifestfil med SHA-256-sjekksummer for samtlige filer.':
    'combining all SAF-T files, annual Excel workbooks, the complete voucher archive (PDFs and images), issued invoices (PDF and EHF XML) and reminders, bank statements, archived payslips, archived statutory filings and receipts, incoming EHF and emailed vouchers, imported documents from previous software, and a manifest file with SHA-256 checksums for every file.',
  'Sletting av selskap og lovpålagt oppbevaringstid (bokføringsloven § 13):':
    'Company deletion and statutory retention (Bookkeeping Act § 13):',
  'Selskap uten bokføringer:': 'Company without posted entries:',
  'Slettes umiddelbart og permanent med alle tilhørende data når eieren velger å slette selskapet.':
    'Deleted immediately and permanently together with all associated data when the owner chooses to delete the company.',
  'Selskap med bokførte bilag eller regnskapsmateriale:':
    'Company with posted vouchers or accounting records:',
  'Ved sletting låses selskapet umiddelbart: tilganger for øvrige brukere fjernes, ventende invitasjoner, API-nøkler, webhooks, kalenderlenker, tilkoblede e-postbokser, tredjepartstilkoblinger (med tilhørende nøkler) og eventuell datadeling stoppes med en gang. Regnskapsmaterialet oppbevares deretter låst frem til':
    'Upon deletion, the company is locked immediately: access for other users is removed, and pending invitations, API keys, webhooks, calendar feeds, connected mailboxes, third-party connections (including their stored keys), and any data sharing are terminated at once. The accounting material is then retained in a locked state until',
  '31. desember fem år etter siste regnskapsår med føringer':
    '31 December five years after the last financial year with posted entries',
  ', i samsvar med oppbevaringsplikten i bokføringsloven § 13. I oppbevaringstiden kan en eier gjenåpne arkivet fra':
    ', in accordance with the retention requirement under section 13 of the Norwegian Bookkeeping Act. During the retention period, an owner may reopen the archive from',
  'ved behov for dokumentasjon (for eksempel bokettersyn). Dagen etter utløpet av oppbevaringstiden slettes alle lagrede filer i dokumentlageret og alle tilhørende databaserader automatisk og for godt.':
    'if documentation is needed (for example during a tax audit). The day after the retention period expires, all stored files in the document archive and all associated database rows are automatically and permanently deleted.',
  'Tidlig sletting på skriftlig instruks (GDPR art. 28 nr. 3 bokstav g):':
    'Early deletion upon written instruction (GDPR Art. 28(3)(g)):',
  'Dersom Behandlingsansvarlig har lastet ned og sikkert arkivert alt pliktig regnskapsmateriale selv og skriftlig instruerer Databehandler om å slette et stengt selskap før femårsfristen løper ut, kan eieren kontakte':
    'If the Data Controller has downloaded and securely archived all statutory accounting material itself and instructs the Data Processor in writing to erase a closed company before the five-year period expires, the owner may contact',
  'for verifisert tidlig sletting på Behandlingsansvarliges eget ansvar.':
    'for verified early erasure on the Data Controller\'s own responsibility.',
  'Sletting av brukerkonto:': 'User account deletion:',
  'Når en bruker sletter sin personlige konto under':
    'When a user deletes their personal account under',
  ', slettes e-postadresse, passordhash, eksterne innlogginger, ID-porten-kobling, fødselsnummer og økter umiddelbart. Dersom brukeren har registrert bokførte bilag eller innsendinger i et selskap, beholdes kun brukerens ID og navn som bokføringsspor så lenge selskapets lovpålagte oppbevaringstid løper (GDPR art. 17 nr. 3 bokstav b jf. bokføringsloven § 13), og slettes automatisk når det siste selskapet som viser til brukeren slettes.':
    ', their email address, password hash, external logins, ID-porten link, national identity number, and sessions are deleted immediately. If the user has recorded posted vouchers or filings in a company, only the user\'s ID and name are retained as the bookkeeping audit trail while the company\'s statutory retention period runs (GDPR Art. 17(3)(b) cf. Bookkeeping Act § 13), and are deleted automatically when the last company referencing the user is purged.',
  'Sikkerhetskopier:': 'Backups:',
  'Slettede data som midlertidig inngår i automatiske point-in-time-sikkerhetskopier hos databaseleverandøren, skrives over automatisk når backup-vinduet løper ut og tas ikke i bruk igjen.':
    'Deleted data temporarily held in automated point-in-time recovery backups at the database provider is overwritten automatically when the backup window expires and is never restored into active use.',

  // --- Section 10 ---
  'Partenes ansvar for overtredelsesgebyr og erstatning til registrerte følger reglene i GDPR artikkel 82 og 83. For øvrig gjelder ansvarsreguleringen i':
    'Each party\'s liability for administrative fines and compensation to data subjects follows GDPR Articles 82 and 83. In all other respects, the liability terms in',
  '. Ingenting i denne avtalen begrenser ansvar ved forsett eller grov uaktsomhet, eller ufravikelige bestemmelser i personvernregelverket.':
    '. Nothing in this agreement limits liability for wilful misconduct or gross negligence, or mandatory provisions of data protection law.',
  'Denne databehandleravtalen er underlagt': 'This data processing agreement is governed by',
  '. Eventuelle tvister søkes først løst i minnelighet ved henvendelse til':
    '. Any disputes shall first be sought resolved amicably by contacting',
  '. Dersom uenighet ikke løses i minnelighet, er verneting Oslo tingrett, med mindre ufravikelig lovgivning fastsetter et annet verneting.':
    '. If a dispute cannot be resolved amicably, the agreed venue is Oslo District Court (Oslo tingrett), unless mandatory law specifies another venue.',

  // --- Signature / Archive block ---
  'Arkiv- og signaturfelt (valgfritt)': 'Archive and signature block (optional)',
  'Denne databehandleravtalen gjelder automatisk ved bruk av Myntos og krever ikke manuell signering. Virksomheter som ønsker en signert kopi i eget internkontroll- eller revisorarkiv, kan skrive ut eller lagre siden som PDF og fylle ut feltene under.':
    'This data processing agreement applies automatically when using Myntos and does not require manual signing. Companies that want a signed copy for their internal compliance or auditor archive can print or save this page as a PDF and complete the fields below.',
  'For Behandlingsansvarlig (Kunde)': 'For the Data Controller (Customer)',
  'Virksomhetens navn': 'Company name',
  Organisasjonsnummer: 'Organisation number',
  'Sted og dato': 'Place and date',
  'Signatur og navn med blokkbokstaver': 'Signature and printed name',
  'For Databehandler': 'For the Data Processor',
  Virksomhet: 'Company',
  'Adresse og kontakt': 'Address and contact',
  'Trondheim, Norge ·': 'Trondheim, Norway ·',
  'Avtaleversjon og gyldighet': 'Agreement version and validity',
  'Standardavtale versjon 2026-12-21 (digitalt gjeldende uten fysisk signatur)':
    'Standard agreement version 2026-12-21 (valid electronically without physical signature)',
  'Kilde: https://myntos.no/databehandleravtale/ · Versjon 2026-12-21 · Lindeman Technologies AS (org.nr. 938 193 045)':
    'Source: https://myntos.no/databehandleravtale/ · Version 2026-12-21 · Lindeman Technologies AS (org. no. 938 193 045)',
  '. Spørsmål om databehandleravtalen sendes til':
    '. Questions about the data processing agreement may be sent to',
};

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: [],
};

export default bundle;
