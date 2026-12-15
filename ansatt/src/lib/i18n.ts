/**
 * Client-side language state, account sync, and lossless DOM translation runtime
 * for the Myntos Employee Portal (ansatt.myntos.no).
 *
 * Norwegian Bokmål (`nb`) is the default: when active, no DOM walk or
 * MutationObserver runs. Switching to English (`en`) translates static markup,
 * attributes (`placeholder`, `aria-label`, `title`, `alt`), `<title>`, and live
 * DOM mutations synchronously, and restores every original Norwegian node
 * losslessly on switch-back.
 */

import { reportUnexpectedError } from './clienterrors';

export type AppLanguage = 'nb' | 'en';

export type TranslationDict = Readonly<Record<string, string>>;

export interface PatternRule {
  readonly pattern: RegExp;
  readonly replace: string | ((substring: string, ...args: string[]) => string);
}

export interface TranslationBundle {
  readonly exact: TranslationDict;
  readonly patterns?: readonly PatternRule[];
}

export const LANG_STORAGE_KEY = 'myntos.lang';
export const LANG_EVENT = 'myntos:language';

const TRANSLATABLE_ATTRS = ['placeholder', 'aria-label', 'title', 'alt'] as const;

const SKIP_ATTR_TAGS = new Set([
  'SCRIPT',
  'STYLE',
  'NOSCRIPT',
  'CODE',
  'PRE',
  'KBD',
  'SAMP',
  'VAR',
]);

const SKIP_TEXT_TAGS = new Set([...SKIP_ATTR_TAGS, 'TEXTAREA']);

/** Element IDs whose text contents hold user/company/account data and must never be translated. */
const SKIP_TEXT_IDS = new Set([
  'chrome-user',
  'chrome-company-name',
  'chrome-company-select',
  'acc-name',
  'acc-email',
  'acc-company',
  'inv-company',
  'inv-email',
  'ocr-output',
  'new-key-secret',
  'already-signed-in-user',
]);

const MONTHS_EN = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
] as const;

function convertNorwegianDateToEn(dd: string, mm: string, yyyy: string): string {
  const monthIdx = Number(mm) - 1;
  const mon = MONTHS_EN[monthIdx];
  if (!mon) return `${dd}.${mm}.${yyyy}`;
  return `${dd} ${mon} ${yyyy}`;
}

function convertNorwegianKrToEn(raw: string): string {
  const trimmed = raw.trim();
  const m = /^(-?)([\d\s\u00a0]+),(\d{2})\s*kr$/.exec(trimmed);
  if (!m) return raw;
  const [, sign = '', intRaw = '0', dec = '00'] = m;
  const digits = intRaw.replace(/[\s\u00a0]+/g, '');
  const grouped = digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return `${sign}NOK ${grouped}.${dec}`;
}

/** Exact Norwegian -> English dictionary covering all 10 pages, layout, feedback widget, format & API. */
export const EN_EXACT: TranslationDict = {
  // --- Page titles ---
  'Oversikt | Myntos Ansattportal': 'Overview | Myntos Employee Portal',
  'Min lønn | Myntos Ansattportal': 'My pay | Myntos Employee Portal',
  'Vakter | Myntos Ansattportal': 'Shifts | Myntos Employee Portal',
  'Ferie & fravær | Myntos Ansattportal': 'Vacation & absence | Myntos Employee Portal',
  'Utlegg & reise | Myntos Ansattportal': 'Expenses & travel | Myntos Employee Portal',
  'KI-assistent | Myntos Ansattportal': 'AI assistant | Myntos Employee Portal',
  'Konto & tilgang | Myntos Ansattportal': 'Account & access | Myntos Employee Portal',
  'Logg inn | Myntos Ansattportal': 'Sign in | Myntos Employee Portal',
  'Invitasjon | Myntos Ansattportal': 'Invitation | Myntos Employee Portal',
  'Fant ikke siden | Myntos Ansattportal': 'Page not found | Myntos Employee Portal',

  // --- Layout chrome, navigation, footer ---
  'Hopp til innhold': 'Skip to content',
  Ansatt: 'Employee',
  Hovedmeny: 'Main navigation',
  Oversikt: 'Overview',
  'Min lønn': 'My pay',
  Vakter: 'Shifts',
  'Ferie & fravær': 'Vacation & absence',
  'Utlegg & reise': 'Expenses & travel',
  'KI-assistent': 'AI assistant',
  Timelister: 'Timesheets',
  'Timelister ↗': 'Timesheets ↗',
  Regnskap: 'Accounting',
  'Regnskap ↗': 'Accounting ↗',
  'Velg selskap': 'Select company',
  'Min konto og tilgang': 'My account and access',
  'Bytt lyst/mørkt tema': 'Toggle light/dark theme',
  'Bytt tema': 'Switch theme',
  'Logg ut': 'Sign out',
  'Du byttet selskap i en annen fane.': 'You switched company in another tab.',
  'Last siden på nytt': 'Reload page',
  'Myntos Ansattportal · kun dine egne opplysninger, helt adskilt fra regnskapet · © 2026 Lindeman Technologies':
    'Myntos Employee Portal · strictly your own data, completely separate from accounting · © 2026 Lindeman Technologies',
  'Gi tilbakemelding': 'Send feedback',
  'Konto & tilgang': 'Account & access',
  Personvern: 'Privacy',

  // --- FeedbackWidget ---
  Tilbakemelding: 'Feedback',
  'Hva kan vi gjøre bedre?': 'How can we improve?',
  'Lukk tilbakemelding': 'Close feedback',
  Lukk: 'Close',
  'Hva gjelder det?': 'What is this about?',
  Feil: 'Bug',
  'Noe virker ikke': 'Something is broken',
  Forbedring: 'Improvement',
  'Kunne vært bedre': 'Could be better',
  Ønske: 'Feature request',
  'Noe du savner': 'Something missing',
  'Hva skjedde, eller hva ønsker du deg?': 'What happened, or what would you like?',
  'Fortell kort hva du opplevde, savner eller ville hatt annerledes …':
    'Briefly describe what happened, what is missing, or what you would change …',
  'Ikke skriv fødselsnummer, lønnstall eller personopplysninger. Minst 10 tegn.':
    'Do not include national ID numbers, salary figures, or personal data. At least 10 characters.',
  'E-post for svar (valgfritt)': 'Email for reply (optional)',
  'navn@eksempel.no': 'name@example.com',
  'La stå tomt for å sende helt anonymt.': 'Leave blank to submit completely anonymously.',
  'Side (valgfritt)': 'Page (optional)',
  'Fylles ut automatisk fra siden du er på.': 'Filled in automatically from the page you are on.',
  'Send tilbakemelding': 'Send feedback',
  'Åpne tilbakemeldingssiden ↗': 'Open the feedback page ↗',
  'Takk! Tilbakemeldingen er sendt.': 'Thank you! Your feedback has been sent.',
  'Ta vare på lenken under hvis du vil se svaret vårt eller trekke tilbakemeldingen tilbake. Vi vet ikke hvem du er, så vi kan ikke finne den igjen for deg.':
    'Save the link below if you want to see our reply or withdraw your feedback. We do not know who you are, so we cannot look it up for you.',
  'Vi har lagret e-postadressen din slik at vi kan svare deg direkte. Med lenken under kan du også følge status eller slette tilbakemeldingen når som helst.':
    'We have saved your email address so we can reply to you directly. With the link below you can also follow the status or delete your feedback at any time.',
  'Kopier lenken': 'Copy link',
  'Send en til': 'Send another',
  'Skriv litt mer, minst 10 tegn, så vi forstår hva det gjelder.':
    'Please write a bit more, at least 10 characters, so we understand what this is about.',
  'Sender …': 'Sending …',
  'Vi fikk ikke sendt tilbakemeldingen. Prøv en gang til.':
    'Could not send feedback. Please try again.',
  'Lenken er kopiert.': 'Link copied.',

  // --- Shared label maps (format.ts) ---
  Eier: 'Owner',
  Administrator: 'Administrator',
  Medlem: 'Member',
  Leser: 'Viewer',
  'Ansatt (kun timelister & ansattportal)': 'Employee (timesheets & employee portal only)',
  Ferie: 'Vacation',
  Egenmelding: 'Self-certified sick leave',
  Sykmelding: 'Doctor-certified sick leave',
  Avspasering: 'Time off in lieu',
  'Omsorgsdager (sykt barn)': 'Care days (sick child)',
  'Ulønnet permisjon': 'Unpaid leave',
  Foreldrepermisjon: 'Parental leave',
  Velferdspermisjon: 'Compassionate leave',
  Utkast: 'Draft',
  'Søkt (venter på svar)': 'Requested (pending approval)',
  Godkjent: 'Approved',
  Avslått: 'Rejected',
  'Utkast (venter på behandling)': 'Draft (pending review)',
  Bokført: 'Booked',
  Utbetalt: 'Paid',
  Publisert: 'Published',
  'Bytte ønsket': 'Swap requested',
  Fullført: 'Completed',
  Kansellert: 'Cancelled',
  'Venter på leder': 'Awaiting manager',

  // --- Shared states & common labels ---
  'Laster …': 'Loading …',
  Laster: 'Loading',
  'Ikke koblet til ansattprofil ennå': 'Not linked to an employee profile yet',
  Periode: 'Period',
  Dato: 'Date',
  Status: 'Status',
  Handling: 'Action',
  Type: 'Type',
  Navn: 'Name',
  Rolle: 'Role',
  Ingen: 'None',

  // --- index.astro (Overview) ---
  'Ingen selskaper knyttet til kontoen din ennå': 'No companies linked to your account yet',
  'Be arbeidsgiveren din sende deg en invitasjon til Myntos Ansattportal.':
    'Ask your employer to send you an invitation to the Myntos Employee Portal.',
  'Hei!': 'Hi!',
  'Før timer i Timelister ↗': 'Log hours in Timesheets ↗',
  'Kontoen din er ikke koblet til en ansattprofil i lønn ennå. Du kan fortsatt føre timer i Timelister og levere utlegg; be lønnsansvarlig koble kontoen din hvis du skal se lønnsslipper, vakter og feriesaldo her.':
    'Your account is not linked to a payroll employee profile yet. You can still log hours in Timesheets and submit expenses; ask your payroll administrator to link your account to view payslips, shifts, and vacation balance here.',
  'Timer denne uken': 'Hours this week',
  Fleksitidssaldo: 'Flexitime balance',
  'Gjenstående feriedager': 'Remaining vacation days',
  'Ledige vakter / utlegg': 'Open shifts / expenses',
  'Kommende vakter': 'Upcoming shifts',
  'Åpne vaktplan': 'Open shift schedule',
  'Siste lønnsslipp': 'Latest payslip',
  'Se alle lønnsslipper': 'View all payslips',
  'Lønnsslipper, skattekort og sammenstillingsoppgave':
    'Payslips, tax card, and annual income summary',
  'Vakter & bytter': 'Shifts & swaps',
  'Egne vakter, ta ledige vakter og be om vaktbytte':
    'Your shifts, claim open shifts, and request shift swaps',
  'Feriesaldo, feriesøknad og egenmelding':
    'Vacation balance, leave requests, and self-certified sick leave',
  'Send utlegg/reiseregning og les kvittering med KI':
    'Submit expense/travel claims and scan receipts with AI',
  'Privat ansatt-KI': 'Private employee AI',
  'Spør om dine egne data · null regnskapsinnsyn':
    'Ask about your own data · zero accounting access',
  'Ingen publiserte vakter de neste fire ukene.': 'No published shifts in the next four weeks.',
  'Ingen publiserte lønnsslipper ennå.': 'No published payslips yet.',
  Utbetalingsdato: 'Payday',
  Bruttolønn: 'Gross pay',
  'Utbetalt netto': 'Net pay',
  'Kunne ikke laste oversikten.': 'Could not load overview.',

  // --- lonn.astro (My pay) ---
  'Be lønnsansvarlig koble brukerkontoen din til din ansattoppføring i Myntos Lønn, så vil dine egne lønnsslipper, skattekort og sammenstillingsoppgaver dukke opp her.':
    'Ask your payroll administrator to link your user account to your employee record in Myntos Payroll so your payslips, tax card, and annual income summaries appear here.',
  'Min ansattprofil & skattekort': 'My employee profile & tax card',
  'Årlig sammenstillingsoppgave (PDF)': 'Annual income summary (PDF)',
  'PDF-ene inneholder aldri ditt fødselsnummer (GDPR) og er klare for kontroll mot skattemeldingen.':
    'PDFs never include your national ID number (GDPR) and are ready to check against your tax return.',
  'Mine lønnsslipper': 'My payslips',
  Brutto: 'Gross',
  Forskuddstrekk: 'Withholding tax',
  'Netto utbetalt': 'Net pay',
  'Fødselsnummer (maskert)': 'National ID (masked)',
  Kontonummer: 'Bank account',
  'Ikke registrert': 'Not registered',
  'Ingen bokførte år ennå': 'No posted years yet',
  'Ingen bokførte lønnsslipper ennå.': 'No posted payslips yet.',
  'Halv skatt': 'Half tax',
  Feriepenger: 'Holiday pay',
  'Last ned PDF': 'Download PDF',
  'Kunne ikke hente lønnsdata.': 'Could not load payroll data.',

  // --- vakter.astro (Shifts) ---
  'Be arbeidsgiver koble kontoen din til en ansattoppføring for å se vaktplan og ledige vakter.':
    'Ask your employer to link your account to an employee record to view the shift schedule and open shifts.',
  'Mine publiserte vakter (neste 4 uker)': 'My published shifts (next 4 weeks)',
  Tidspunkt: 'Time',
  'Rolle / avdeling': 'Role / department',
  Timer: 'Hours',
  'Ledige vakter du kan ta': 'Open shifts you can claim',
  'Mine vaktbytte-forespørsler': 'My shift swap requests',
  'Ingen publiserte vakter i denne perioden.': 'No published shifts in this period.',
  'Be om bytte': 'Request swap',
  'Begrunnelse for ønsket vaktbytte (valgfri):': 'Reason for requested shift swap (optional):',
  'Forespørsel om vaktbytte er sendt til leder.': 'Shift swap request sent to your manager.',
  'Kunne ikke be om bytte.': 'Could not request shift swap.',
  'Ingen ledige vakter akkurat nå.': 'No open shifts right now.',
  'Ta vakt': 'Claim shift',
  'Vakten er nå tildelt deg!': 'The shift has been assigned to you!',
  'Kunne ikke ta vakten.': 'Could not claim shift.',
  'Ingen vaktbytte-forespørsler.': 'No shift swap requests.',
  Vakt: 'Shift',
  Årsak: 'Reason',
  'F.eks. Tannlegetime eller bytter gjerne med fredag':
    'E.g. Dentist appointment or happy to swap with Friday',
  'Lagrer …': 'Saving …',
  'Kunne ikke laste vaktplanen.': 'Could not load the shift schedule.',

  // --- ferie.astro (Vacation & absence) ---
  'Be arbeidsgiver koble kontoen din til en ansattoppføring for å se feriesaldo og søke ferie.':
    'Ask your employer to link your account to an employee record to view your vacation balance and request time off.',
  'Tilgjengelige feriedager': 'Available vacation days',
  'Brukt i år': 'Used this year',
  'Planlagt / søkt': 'Planned / requested',
  Gjenstående: 'Remaining',
  'Søk ferie eller meld fravær': 'Request vacation or report absence',
  'Fra dato': 'From date',
  'Til dato': 'To date',
  'Kommentar (valgfri)': 'Comment (optional)',
  'F.eks. Sommerferie': 'E.g. Summer vacation',
  'Send inn søknad': 'Submit request',
  'Mine fraværsregistreringer': 'My absence records',
  Virkedager: 'Workdays',
  Kommentar: 'Comment',
  'Ingen fravær registrert i år.': 'No absences recorded this year.',
  'Trekk tilbake': 'Withdraw',
  'Søknaden ble trukket tilbake.': 'The request was withdrawn.',
  'Kunne ikke trekke tilbake.': 'Could not withdraw request.',
  'Søknaden er sendt til leder for godkjenning.': 'Request submitted to your manager for approval.',
  'Kunne ikke sende inn søknaden.': 'Could not submit request.',
  'Sender inn …': 'Submitting …',
  'Kunne ikke laste ferie og fravær.': 'Could not load vacation and absence.',

  // --- utlegg.astro (Expenses & travel) ---
  'Nytt utlegg eller reiseregning': 'New expense or travel claim',
  'Henter satser …': 'Loading rates …',
  'Les kvittering med KI (bilde/PDF)': 'Scan receipt with AI (image/PDF)',
  'Utlegg (kvittering)': 'Expense (receipt)',
  'Reiseregning (bil / diett / reise)': 'Travel claim (mileage / per diem / travel)',
  Tittel: 'Title',
  'F.eks. Kundemøte Bergen': 'E.g. Client meeting Bergen',
  Linjetype: 'Line type',
  'Kontant/kort-utlegg (NOK)': 'Cash/card expense (NOK)',
  'Bilgodtgjørelse (km)': 'Mileage allowance (km)',
  'Diett (Statens / trekkfri sats)': 'Per diem (government / tax-free rate)',
  'Beløp (kr)': 'Amount (NOK)',
  '450,00': '450.00',
  'Kilometer (km)': 'Kilometres (km)',
  Diettype: 'Per diem type',
  Beskrivelse: 'Description',
  'F.eks. Togbillett / parkering': 'E.g. Train ticket / parking',
  'Send inn som utkast': 'Submit as draft',
  'Mine utlegg og reiseregninger': 'My expenses and travel claims',
  Totalt: 'Total',
  'Du har ikke sendt inn noen utlegg eller reiseregninger ennå.':
    'You have not submitted any expenses or travel claims yet.',
  Reiseregning: 'Travel claim',
  Utlegg: 'Expense',
  'Slett utkast': 'Delete draft',
  'Legg ved kvittering': 'Attach receipt',
  'Utkastet ble slettet.': 'The draft was deleted.',
  'Kunne ikke slette.': 'Could not delete.',
  'Kvittering vedlagt!': 'Receipt attached!',
  'Kunne ikke laste opp vedlegg.': 'Could not upload attachment.',
  'Leser kvittering med KI …': 'Scanning receipt with AI …',
  'Fant ingen tekst på bildet.': 'No text found in the image.',
  'Kvittering lest:': 'Receipt scanned:',
  'Kunne ikke lese kvitteringen.': 'Could not scan the receipt.',
  'Oppgi gyldig beløp.': 'Enter a valid amount.',
  'Oppgi antall kilometer.': 'Enter number of kilometres.',
  'Utlegg/reiseregning sendt inn som utkast til godkjenning.':
    'Expense/travel claim submitted as draft for approval.',
  'Utlegg/reiseregning lagret som utkast med kvittering vedlagt.':
    'Expense/travel claim saved as draft with receipt attached.',
  'Kunne ikke lagre utlegget.': 'Could not save the expense.',
  'Bekreft sletting': 'Confirm delete',
  'Sletter …': 'Deleting …',
  'Laster opp …': 'Uploading …',
  'Legger ved kvittering …': 'Attaching receipt …',
  'Kunne ikke legge ved kvitteringen.': 'Could not attach receipt.',
  'Fant ingen tekst på bildet, men kvitteringen legges ved når du sender inn.':
    'No text detected, but the receipt will still be attached on submit.',
  'Kvittering lest og klar som vedlegg:': 'Receipt scanned and queued to attach:',
  'Oppgi en tittel for utlegget.': 'Enter a title for the expense.',
  'Velg en dato.': 'Choose a date.',
  'Oppgi en kort beskrivelse.': 'Enter a brief description.',
  'Kunne ikke laste utlegg og satser.': 'Could not load expenses and rates.',
  'Laster ned …': 'Downloading …',
  'Kunne ikke laste ned PDF.': 'Could not download PDF.',

  // Backend per diem (diett) rate labels
  'Dagsreise 6 til 12 timer': 'Day trip 6 to 12 hours',
  'Dagsreise over 12 timer': 'Day trip over 12 hours',
  'Overnatting på hotell (uten måltider)': 'Overnight stay at hotel (without meals)',
  'Overnatting på hybel uten kokemulighet, pensjonat eller brakke':
    'Overnight stay without cooking facilities, guesthouse, or barracks',
  'Overnatting på hybel med kokemulighet eller privat':
    'Overnight stay with cooking facilities or private accommodation',
  Langtransportsjåfør: 'Long-haul driver',

  // --- ki.astro (Employee AI assistant) ---
  'Privat ansatt-KI (null regnskapsinnsyn)': 'Private employee AI (zero accounting access)',
  'Privat ansatt-KI (null regnskapsinnsyn):': 'Private employee AI (zero accounting access):',
  'Assistenten deler selskapets KI-kvote og modeller, men ser':
    "The assistant shares the company's AI quota and models, but sees",
  kun: 'only',
  'dine egne timer, egne vakter, egen feriesaldo, egne utlegg og dine egne publiserte lønnsslipper. Den har ingen tilgang til regnskapet, bank, fakturaer eller kollegers lønn og timer.':
    "your own hours, shifts, vacation balance, expenses, and published payslips. It has no access to accounting, bank accounts, invoices, or colleagues' salaries and hours.",
  'KI er slått av for selskapet': 'AI is turned off for this company',
  'En administrator eller eier må aktivere KI i selskapsinnstillingene.':
    'An administrator or owner must enable AI in the company settings.',
  'Mine samtaler': 'My conversations',
  '+ Ny': '+ New',
  'Selskapets ukekvote': 'Company weekly quota',
  'Ny samtale': 'New conversation',
  'Velg KI-nivå': 'Choose AI level',
  Lite: 'Lite',
  Gratis: 'Free',
  Tenkende: 'Thinking',
  'KI-assistent er ikke aktivert på denne installasjonen':
    'AI assistant is not enabled on this installation',
  'Denne selvhostede installasjonen kjører Myntos uten KI-tillegg. Alle andre sider i ansattportalen fungerer som vanlig.':
    'This self-hosted installation runs Myntos without the AI plugin. All other pages in the employee portal work as normal.',
  'Kunne ikke slette samtalen.': 'Could not delete the conversation.',
  'Kunne ikke åpne samtalen.': 'Could not open the conversation.',
  'Kunne ikke laste KI-assistenten.': 'Could not load the AI assistant.',
  'Spør om dine egne vakter, feriedager, lønnsslipper, utlegg eller timer.':
    'Ask about your own shifts, vacation days, payslips, expenses, or hours.',
  'Hvor mange feriedager har jeg igjen i år?': 'How many vacation days do I have left this year?',
  'Når er mine neste vakter?': 'When are my next shifts?',
  'Oppsummer min siste lønnsslipp': 'Summarize my latest payslip',
  'Oppsummer timene mine denne uken': 'Summarize my hours this week',
  'Skriv en melding …': 'Write a message …',
  Send: 'Send',
  'Ingen lagrede samtaler ennå.': 'No saved conversations yet.',
  'Slett samtale': 'Delete conversation',
  Registrert: 'Recorded',
  'Åpne i Timelister ↗': 'Open in Timesheets ↗',
  'Bekreft og registrer timer': 'Confirm and log hours',
  'Registrerer …': 'Logging …',
  'Kunne ikke registrere timene.': 'Could not log hours.',
  'Tenker …': 'Thinking …',
  'Noe gikk galt under svaret.': 'Something went wrong while generating the reply.',

  // --- konto.astro (Account & access) ---
  'E-post': 'Email',
  'Aktivt selskap': 'Active company',
  'Passord, passnøkler og tofaktor-innstillinger administreres på':
    'Password, passkeys, and two-factor authentication settings are managed at',
  Språk: 'Language',
  'Velg hvilket språk Myntos skal bruke i grensesnittet, e-poster, feilmeldinger og KI-chat. Valget lagres på kontoen din og følger deg på tvers av enheter og portaler.':
    'Choose which language Myntos uses for the interface, emails, error messages, and AI chat. Your choice is saved to your account and follows you across devices and portals.',
  'Språk i Myntos': 'Language in Myntos',
  'Språkinnstillingen er lagret.': 'Language preference saved.',
  'Mine KI-agent- og MCP-nøkler': 'My AI agent and MCP keys',
  'Nøkler du oppretter her er strengt avgrenset til dine egne ansattdata og timelister, aldri selskapets regnskap eller kollegers opplysninger.':
    "Keys you create here are strictly scoped to your own employee data and timesheets, never company accounting or colleagues' information.",
  'Navn (f.eks. Min Claude MCP)': 'Name (e.g. My Claude MCP)',
  'Kun lese (mine vakter, ferie, lønn)': 'Read only (my shifts, vacation, pay)',
  'Lese og registrere egne timer/utlegg': 'Read and log own hours/expenses',
  'Opprett nøkkel': 'Create key',
  'Lagre tilkoblingsnøkkelen nå (vises bare en gang):':
    'Save the connection key now (shown only once):',
  'Du har ingen aktive agentnøkler for dette selskapet.':
    'You have no active agent keys for this company.',
  Tilganger: 'Permissions',
  Opprettet: 'Created',
  'Agentnøkkelen ble trukket tilbake.': 'The agent key was revoked.',
  'Kunne ikke opprette nøkkel.': 'Could not create key.',
  'Kunne ikke trekke tilbake nøkkelen.': 'Could not revoke the key.',
  'Kunne ikke hente agentnøkler.': 'Could not load agent keys.',
  'Kunne ikke laste kontoinformasjon.': 'Could not load account information.',
  'Viktig om personvern for eksterne KI-modeller':
    'Important privacy notice for external AI models',
  'De fleste KI-selskaper lagrer og trener på data du deler med dem, noe som kan gjøre opplysningene til offentlig kunnskap.':
    'Most AI companies save and train on data you share with them, which can make that information public knowledge.',
  'Våre egne innebygde KI-modeller lagrer eller trener aldri på dataene dine, men vi kan ikke love det samme for eksterne modeller du inviterer selv. Bruk skjer på eget ansvar.':
    'Our own built-in AI models never save or train on your data, but we cannot promise the same for external models you invite yourself. Use at your own risk.',
  'Greit, avbryt': 'Okay, cancel',
  Fortsett: 'Continue',
  'Fortsett og ikke vis igjen': "Continue and don't show again",

  // --- logg-inn.astro (Sign in) ---
  'Logg inn på Ansattportal': 'Sign in to Employee Portal',
  'Bruk din vanlige Myntos-konto for å se dine egne lønnsslipper, vakter, ferie og utlegg.':
    'Use your regular Myntos account to view your payslips, shifts, vacation, and expenses.',
  'E-postadresse': 'Email address',
  Passord: 'Password',
  'Glemt passordet?': 'Forgot password?',
  'Skriv inn engangskoden fra autentiseringsappen din, eller en av gjenopprettingskodene.':
    'Enter the one-time code from your authenticator app, or one of your recovery codes.',
  'Engangskode eller gjenopprettingskode': 'One-time code or recovery code',
  'Tilbake til innlogging': 'Back to sign in',
  'Fjern vedlegg': 'Remove attachment',
  'Logg inn': 'Sign in',
  'Skriv inn 6-sifret kode fra autentiseringsappen din.':
    'Enter the 6-digit code from your authenticator app.',
  Engangskode: 'One-time code',
  'Bekreft kode': 'Verify code',
  'Innlogging feilet.': 'Sign in failed.',
  'Innloggingen feilet. Prøv en gang til.': 'Sign-in failed. Please try again.',
  'Ugyldig kode.': 'Invalid code.',
  'Bekrefter …': 'Verifying …',
  'Logger inn …': 'Signing in …',
  'Logger ut …': 'Signing out …',
  'Du er allerede logget inn som': 'You are already signed in as',
  'Fortsett til Ansattportal': 'Continue to Employee Portal',
  'Fyll ut både e-postadresse og passord.': 'Enter both email address and password.',
  'Skriv inn engangskoden.': 'Enter the one-time code.',
  'Vi fikk ikke hentet innloggingsmetodene. Passord virker fortsatt.':
    'Could not load external sign-in methods. Password sign-in still works.',
  'Innloggingen ble avbrutt.': 'Sign-in was cancelled.',
  'Innloggingen kunne ikke starte. Prøv igjen senere.':
    'Sign-in could not be started. Please try again later.',
  'Innloggingen tok for lang tid. Prøv en gang til.': 'Sign-in took too long. Please try again.',
  'Innloggingen ble startet i en annen nettleser. Prøv igjen herfra.':
    'Sign-in was started in another browser. Please try again from here.',
  'Vi fikk ikke bekreftet kontoen din hos leverandøren. Prøv en gang til.':
    'We could not verify your account with the provider. Please try again.',
  'Leverandøren har ikke bekreftet e-postadressen din. Logg inn med e-post og passord i stedet.':
    'The provider has not verified your email address. Sign in with email and password instead.',
  'Kontoen er deaktivert.': 'This account is disabled.',
  'Ingen Myntos-konto er koblet til denne BankID-en ennå. Logg inn på vanlig måte eller åpne invitasjonslenken på nytt.':
    'No Myntos account is linked to this BankID yet. Sign in normally or reopen the invitation link.',
  'Kontoen logger inn med BankID, og bare med BankID.':
    'This account signs in with BankID, and only with BankID.',
  'Kontoen logger inn med BankID. Velg BankID i stedet.':
    'This account signs in with BankID. Choose BankID instead.',
  'Innloggingen hos leverandøren ble avbrutt eller feilet. Prøv igjen.':
    'Sign-in with the provider was cancelled or failed. Please try again.',

  // --- invitasjon.astro (Invitation) ---
  'Sjekker invitasjonen …': 'Checking invitation …',
  'Denne lenken virker ikke lenger': 'This link is no longer valid',
  'Gå til innlogging': 'Go to sign in',
  'Invitasjon til Myntos Ansattportal': 'Invitation to Myntos Employee Portal',
  Velkommen: 'Welcome',
  Selskap: 'Company',
  'Sendt til': 'Sent to',
  'Gyldig til': 'Valid until',
  'Ansattportalen gir deg tilgang til dine egne lønnsslipper, vakter, ferie, utlegg og timelister, helt adskilt fra selskapets regnskap og kollegers opplysninger.':
    "The Employee Portal gives you access to your own payslips, shifts, vacation, expenses, and timesheets, completely separate from company accounting and colleagues' information.",
  'Godta invitasjonen': 'Accept invitation',
  'Opprett konto og godta': 'Create account and accept',
  'Fullt navn': 'Full name',
  'Velg passord (minst 12 tegn)': 'Choose a password (at least 12 characters)',
  'Opprett konto og bli med': 'Create account and join',
  'Jeg har allerede en Myntos-konto. Logg inn': 'I already have a Myntos account. Sign in',
  'Invitasjonslenken mangler kode.': 'The invitation link is missing a token.',
  'Invitasjonen er ugyldig eller utløpt.': 'The invitation is invalid or has expired.',
  'Kunne ikke godta.': 'Could not accept invitation.',
  'Kunne ikke opprette konto.': 'Could not create account.',

  // --- 404.astro ---
  'Fant ikke siden': 'Page not found',
  '404: Fant ikke siden': '404: Page not found',
  'Adressen finnes ikke på ansatt.myntos.no.': 'This address does not exist on ansatt.myntos.no.',
  'Tilbake til oversikten': 'Back to overview',

  // --- api.ts fallback messages ---
  'Noe gikk galt hos oss. Prøv igjen om litt.':
    'Something went wrong on our end. Please try again shortly.',
  'Vi stoppet visningen: svaret fra serveren gjaldt et annet selskap.':
    'We stopped displaying this data: the server response belonged to a different company.',
  'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.':
    'We blocked a request for a different company than the one you are viewing. Please reload the page.',
  'Fikk ikke kontakt med serveren.': 'Could not reach the server.',
  'KI svarte ikke akkurat nå.': 'AI did not respond right now.',

  // --- Shared layout, accessibility, dialogs & auth actions ---
  'Bytt til mørkt tema': 'Switch to dark theme',
  'Bytt til lyst tema': 'Switch to light theme',
  'Åpne meny': 'Open menu',
  'Laster oversikten': 'Loading overview',
  'Laster lønnsdata': 'Loading payroll data',
  'Laster vaktplan': 'Loading shift schedule',
  'Laster utlegg': 'Loading expenses',
  'Laster ferie og fravær': 'Loading vacation and absence',
  Nøkkeltall: 'Key figures',
  Snarveier: 'Shortcuts',
  'Logg ut og bytt konto': 'Sign out and switch account',
  'Navn på nøkkel': 'Key name',
  'Be om vaktbytte': 'Request shift swap',
  'Begrunnelse (valgfri)': 'Reason (optional)',
  Avbryt: 'Cancel',
  'Send forespørsel': 'Send request',
  'Velg både fra-dato og til-dato.': 'Choose both a start date and an end date.',
  'Til-dato kan ikke være før fra-dato.': 'End date cannot be before start date.',
  'Oppgi et navn på nøkkelen.': 'Enter a name for the key.',
};

function lookupExact(dict: Readonly<Record<string, string>>, key: string): string | undefined {
  return Object.hasOwn(dict, key) ? dict[key] : undefined;
}

/** Pattern rules for dynamic strings, template literals, and live-toggled formatted values. */
export const EN_PATTERNS: readonly PatternRule[] = [
  // Page <title> fallback
  {
    pattern: /^(.+?)\s*\|\s*Myntos Ansattportal$/,
    replace: (_m, page) => `${lookupExact(EN_EXACT, page.trim()) ?? page.trim()} | Myntos Employee Portal`,
  },
  // index.astro dynamic strings
  {
    pattern: /^Hei,\s+(.+)!$/,
    replace: 'Hi, $1!',
  },
  {
    pattern: /^(.+?)\s+·\s+din personlige ansattportal$/,
    replace: '$1 · your personal employee portal',
  },
  {
    pattern: /^(-?\d+)[.,](\d+)\s+t$/,
    replace: '$1.$2 h',
  },
  {
    pattern: /^(.+?)\s+\((-?\d+)[.,](\d+)\s+t\)$/,
    replace: '$1 ($2.$3 h)',
  },
  {
    pattern: /^(-?\d+(?:[.,]\d+)?)\s+dager$/,
    replace: (_m, num) => {
      const normalized = num.replace(',', '.');
      return normalized === '1' ? '1 day' : `${normalized} days`;
    },
  },
  {
    pattern: /^(\d+)\s+vakter\s*\/\s*(\d+)\s+utlegg$/,
    replace: (_m, shifts, claims) =>
      `${shifts} ${shifts === '1' ? 'shift' : 'shifts'} / ${claims} ${claims === '1' ? 'expense' : 'expenses'}`,
  },
  {
    pattern: /^Ingen egne kommende vakter, men det ligger (\d+) ledige vakter du kan ta\.$/,
    replace: (_m, count) =>
      count === '1'
        ? 'No upcoming shifts of your own, but there is 1 open shift you can claim.'
        : `No upcoming shifts of your own, but there are ${count} open shifts you can claim.`,
  },
  // lonn.astro dynamic strings
  {
    pattern: /^Skattekort\s*\((.+)\)$/,
    replace: 'Tax card ($1)',
  },
  {
    pattern: /^Tabell(?:\s+(.*))?$/,
    replace: (_m, code) => (code && code.trim() ? `Table ${code.trim()}` : 'Table'),
  },
  {
    pattern: /^Prosentkort\s*(.+)$/,
    replace: 'Percentage card $1',
  },
  {
    pattern: /^Frikort\s*\((.+?)\s+brukt\)$/,
    replace: (_m, amt) => `Tax-free card (${convertNorwegianKrToEn(amt)} used)`,
  },
  {
    pattern: /^Kildeskatt\s+([\d.,]+)\s*%$/,
    replace: (_m, pct) => `PAYE ${pct.replace(',', '.')}%`,
  },
  {
    pattern: /^Last ned (\d{4}) \(PDF\)$/,
    replace: 'Download $1 (PDF)',
  },
  {
    pattern: /^inkl\.\s+ekstra\s+(.+)$/,
    replace: (_m, amt) => `incl. extra ${convertNorwegianKrToEn(amt)}`,
  },
  {
    pattern: /^Ekstra trekk:\s+(.+)$/,
    replace: (_m, detail) =>
      `Extra withholding: ${detail
        .replace(/(-?[\d\s\u00a0]+,\d{2}\s*kr)/g, (v: string) => convertNorwegianKrToEn(v))
        .replace(/\/mnd/g, '/mo')
        .replace(/(\d+),(\d+)\s*%/g, '$1.$2%')
        .replace(/(\d+)\s*%/g, '$1%')}`,
  },
  // ferie.astro dynamic strings
  {
    pattern: /^Avslått:\s+(.+)$/,
    replace: 'Rejected: $1',
  },
  // utlegg.astro dynamic strings
  {
    pattern: /^(\d+)\s+linje\(r\)(?:\s*·\s*(\d+)\s+vedlegg)?$/,
    replace: (_m, lines, att) => {
      const lineText = lines === '1' ? '1 line' : `${lines} lines`;
      if (!att) return lineText;
      const attText = att === '1' ? '1 attachment' : `${att} attachments`;
      return `${lineText} · ${attText}`;
    },
  },
  {
    pattern: /^·\s*(\d+)\s+vedlegg$/,
    replace: (_m, att) => `· ${att === '1' ? '1 attachment' : `${att} attachments`}`,
  },
  {
    pattern:
      /^Utkastet ble lagret, men vedlegget feilet:\s+(.+)\.\s+Du kan legge ved kvitteringen i listen under\.$/,
    replace: 'Draft saved, but attaching receipt failed: $1. You can attach it in the list below.',
  },
  {
    pattern: /^(\d+)\s+%$/,
    replace: '$1%',
  },
  {
    pattern: /^Km-sats\s+(\d{4}):\s+(\d+)[.,](\d+)\s+kr\/km$/,
    replace: 'Mileage rate $1: NOK $2.$3/km',
  },
  {
    pattern: /^(.+?)\s+\((\d+(?:[.,]\d+)?)\s+kr\)$/,
    replace: (_m, label, amt) => {
      const enLabel = lookupExact(EN_EXACT, label.trim()) ?? label.trim();
      return `${enLabel} (NOK ${amt.replace(',', '.')})`;
    },
  },
  // logg-inn.astro & invitasjon.astro dynamic strings
  {
    pattern: /^Fortsett med (.+)$/,
    replace: 'Continue with $1',
  },
  {
    pattern: /^Bli med i (.+)$/,
    replace: 'Join $1',
  },
  {
    pattern: /^(.+?) har invitert deg til (.+)\.$/,
    replace: '$1 has invited you to $2.',
  },
  {
    pattern: /^Du er invitert til (.+)\.$/,
    replace: 'You have been invited to $1.',
  },
  {
    pattern:
      /^Du er innlogget som (.+), men invitasjonen er sendt til (.+)\. Logg ut for å godta med riktig konto\.$/,
    replace:
      'You are signed in as $1, but this invitation was sent to $2. Sign out to accept with the invited account.',
  },
  {
    pattern: /^Du er innlogget som (.+)\.$/,
    replace: 'You are signed in as $1.',
  },
  // api.ts fallback status message
  {
    pattern: /^Forespørselen feilet \((\d+)\)\.$/,
    replace: 'Request failed ($1).',
  },
  // Live-toggle formatting rules for Norwegian currency and dates rendered before toggling
  {
    pattern: /^-?[\d\s\u00a0]+,\d{2}\s+kr$/,
    replace: (match) => convertNorwegianKrToEn(match),
  },
  {
    pattern: /^(\d{2})\.(\d{2})\.(\d{4})\s*–\s*(\d{2})\.(\d{2})\.(\d{4})$/,
    replace: (_m, d1, m1, y1, d2, m2, y2) =>
      `${convertNorwegianDateToEn(d1, m1, y1)} – ${convertNorwegianDateToEn(d2, m2, y2)}`,
  },
  {
    pattern: /^(\d{2})\.(\d{2})\.(\d{4})\s+(\d{2}:\d{2}–\d{2}:\d{2})$/,
    replace: (_m, dd, mm, yyyy, span) => `${convertNorwegianDateToEn(dd, mm, yyyy)} ${span}`,
  },
  {
    pattern: /^(\d{2})\.(\d{2})\.(\d{4})$/,
    replace: (_m, dd, mm, yyyy) => convertNorwegianDateToEn(dd, mm, yyyy),
  },
];

export const EN_BUNDLE: TranslationBundle = {
  exact: EN_EXACT,
  patterns: EN_PATTERNS,
};

let observer: MutationObserver | null = null;
let applying = false;
let originalDocTitle: string | null = null;

const originalTextNodes = new WeakMap<Text, string>();
const translatedTextNodes = new WeakMap<Text, string>();
const originalAttrs = new WeakMap<Element, Map<string, string>>();
const translatedAttrs = new WeakMap<Element, Map<string, string>>();

function safeStorage(): Storage | null {
  try {
    return typeof window !== 'undefined' && window.localStorage ? window.localStorage : null;
  } catch {
    return null;
  }
}

export function normalizeLanguage(value: string | null | undefined): AppLanguage {
  if (!value) return 'nb';
  const primary = value.trim().toLowerCase().replace('_', '-').split('-')[0];
  return primary === 'en' ? 'en' : 'nb';
}

/** Current active UI language (`'nb'` default in SSR, tests, and fresh browsers). */
export function currentLanguage(): AppLanguage {
  if (typeof document !== 'undefined') {
    const dataLang = document.documentElement?.dataset?.lang;
    if (dataLang === 'en' || dataLang === 'nb') return dataLang;
  }
  const stored = safeStorage()?.getItem(LANG_STORAGE_KEY);
  if (stored === 'en' || stored === 'nb') return stored;
  return 'nb';
}

export function isEnglish(): boolean {
  return currentLanguage() === 'en';
}

/** BCP-47 locale for `Intl.NumberFormat` / `Intl.DateTimeFormat`. */
export function currentLocale(): 'nb-NO' | 'en-GB' {
  return isEnglish() ? 'en-GB' : 'nb-NO';
}

/** Choose inline copy based on the active UI language. */
export function t(nb: string, en: string): string {
  return isEnglish() ? en : nb;
}

/** Return the stored explicit browser choice, or null if the visitor never chose. */
export function storedLanguage(): AppLanguage | null {
  const stored = safeStorage()?.getItem(LANG_STORAGE_KEY);
  return stored === 'en' || stored === 'nb' ? stored : null;
}

/**
 * Attach `Accept-Language` matching the active UI language (`nb` or `en`).
 *
 * Sending `Accept-Language: nb` explicitly prevents a browser with an English
 * OS/UI locale (`en-US`) from overriding Norwegian UI API responses. Both `nb`
 * and `en` are CORS-safelisted values, so no extra preflight OPTIONS requests
 * are triggered.
 */
export function applyLanguageHeader(headers?: HeadersInit): HeadersInit {
  const lang = currentLanguage();
  if (headers === undefined) return { 'Accept-Language': lang };
  if (typeof Headers !== 'undefined' && headers instanceof Headers) {
    const next = new Headers(headers);
    if (!next.has('Accept-Language')) next.set('Accept-Language', lang);
    return next;
  }
  if (Array.isArray(headers)) {
    const has = headers.some(([k]) => k.toLowerCase() === 'accept-language');
    return has ? headers : [...headers, ['Accept-Language', lang]];
  }
  const has = Object.keys(headers).some((k) => k.toLowerCase() === 'accept-language');
  return has ? headers : { ...headers, 'Accept-Language': lang };
}

/** Add or strip `?lang=en` on a URL so cross-portal links preserve English. */
export function withLangParam(rawUrl: string, lang: AppLanguage = currentLanguage()): string {
  try {
    const url = new URL(rawUrl);
    if (lang === 'en') url.searchParams.set('lang', 'en');
    else url.searchParams.delete('lang');
    return url.toString();
  } catch {
    return rawUrl;
  }
}

/** Collapse internal runs of whitespace (matches Astro's lossless `compressHTML: true`). */
export function normalizeTextKey(text: string): string {
  return text.replace(/\s+/g, ' ').trim();
}

/**
 * Translate a single Norwegian string using the English bundle (or a custom bundle).
 * Preserves leading and trailing whitespace so inline links and `<strong>` spacing stay exact.
 */
export function translateText(raw: string, bundle: TranslationBundle | null = EN_BUNDLE): string {
  if (!bundle || raw === '') return raw;
  const match = /^(\s*)([\s\S]*?)(\s*)$/.exec(raw);
  if (match === null) return raw;
  const [, lead = '', body = '', trail = ''] = match;
  if (body === '') return raw;

  const key = normalizeTextKey(body);
  const direct = lookupExact(bundle.exact, key);
  if (direct !== undefined) return `${lead}${direct}${trail}`;

  // Trailing punctuation / arrow fallback (e.g. "Kontonummer:" or "Laster …" or "Timelister ↗")
  const punctMatch = /^([\s\S]+?)([:!?…]|\s*…|\s*→|\s*↗)$/.exec(key);
  if (punctMatch !== null) {
    const [, stem = '', suffix = ''] = punctMatch;
    const stemHit = lookupExact(bundle.exact, stem.trim());
    if (stemHit !== undefined) return `${lead}${stemHit}${suffix}${trail}`;
  }

  // Leading arrow fallback (e.g. "← Tilbake")
  const arrowMatch = /^(←\s*)([\s\S]+)$/.exec(key);
  if (arrowMatch !== null) {
    const [, prefix = '', rest = ''] = arrowMatch;
    const restHit = lookupExact(bundle.exact, rest.trim());
    if (restHit !== undefined) return `${lead}${prefix}${restHit}${trail}`;
  }

  if (bundle.patterns) {
    for (const rule of bundle.patterns) {
      if (rule.pattern.test(key)) {
        const replaced =
          typeof rule.replace === 'function'
            ? key.replace(rule.pattern, rule.replace)
            : key.replace(rule.pattern, rule.replace);
        if (replaced !== key) return `${lead}${replaced}${trail}`;
      }
    }
  }

  return raw;
}

function isSkippedForText(el: Element | null): boolean {
  let cur: Element | null = el;
  while (cur !== null) {
    if (SKIP_TEXT_TAGS.has(cur.tagName)) return true;
    if (cur.id && SKIP_TEXT_IDS.has(cur.id)) return true;
    if (
      cur.hasAttribute('data-no-translate') ||
      cur.hasAttribute('data-session-company') ||
      cur.hasAttribute('data-session-name')
    ) {
      return true;
    }
    cur = cur.parentElement;
  }
  return false;
}

function isSkippedForAttrs(el: Element | null): boolean {
  let cur: Element | null = el;
  while (cur !== null) {
    if (SKIP_ATTR_TAGS.has(cur.tagName)) return true;
    if (
      cur.hasAttribute('data-no-translate') ||
      cur.hasAttribute('data-session-company') ||
      cur.hasAttribute('data-session-name')
    ) {
      return true;
    }
    if (cur !== el && cur.id && SKIP_TEXT_IDS.has(cur.id)) return true;
    cur = cur.parentElement;
  }
  return false;
}

function translateTextNode(node: Text, bundle: TranslationBundle): void {
  if (isSkippedForText(node.parentElement)) return;
  const current = node.nodeValue ?? '';
  if (current.trim() === '') return;

  if (translatedTextNodes.get(node) === current) return;

  const source = originalTextNodes.has(node) ? (originalTextNodes.get(node) as string) : current;
  if (!originalTextNodes.has(node)) {
    originalTextNodes.set(node, current);
  } else if (translatedTextNodes.get(node) !== current) {
    // A page script wrote a brand-new string into this text node.
    originalTextNodes.set(node, current);
  }

  const freshSource = originalTextNodes.get(node) ?? source;
  const next = translateText(freshSource, bundle);
  if (next !== current) {
    translatedTextNodes.set(node, next);
    node.nodeValue = next;
  }
}

function restoreTextNode(node: Text): void {
  const original = originalTextNodes.get(node);
  if (original !== undefined && node.nodeValue !== original) {
    node.nodeValue = original;
  }
  translatedTextNodes.delete(node);
}

function translateElementAttrs(el: Element, bundle: TranslationBundle): void {
  if (isSkippedForAttrs(el)) return;
  for (const attr of TRANSLATABLE_ATTRS) {
    const value = el.getAttribute(attr);
    if (value === null || value.trim() === '') continue;
    let tMap = translatedAttrs.get(el);
    if (tMap?.get(attr) === value) continue;

    let oMap = originalAttrs.get(el);
    if (!oMap) {
      oMap = new Map();
      originalAttrs.set(el, oMap);
    }
    if (!oMap.has(attr) || tMap?.get(attr) !== value) {
      oMap.set(attr, value);
    }
    const next = translateText(oMap.get(attr) ?? value, bundle);
    if (next !== value) {
      if (!tMap) {
        tMap = new Map();
        translatedAttrs.set(el, tMap);
      }
      tMap.set(attr, next);
      el.setAttribute(attr, next);
    }
  }
  if (
    typeof HTMLInputElement !== 'undefined' &&
    el instanceof HTMLInputElement &&
    (el.type === 'submit' || el.type === 'button') &&
    el.value.trim() !== ''
  ) {
    const attr = 'value';
    let tMap = translatedAttrs.get(el);
    if (tMap?.get(attr) !== el.value) {
      let oMap = originalAttrs.get(el);
      if (!oMap) {
        oMap = new Map();
        originalAttrs.set(el, oMap);
      }
      if (!oMap.has(attr) || tMap?.get(attr) !== el.value) {
        oMap.set(attr, el.value);
      }
      const next = translateText(oMap.get(attr) ?? el.value, bundle);
      if (next !== el.value) {
        if (!tMap) {
          tMap = new Map();
          translatedAttrs.set(el, tMap);
        }
        tMap.set(attr, next);
        el.value = next;
      }
    }
  }
}

function restoreElementAttrs(el: Element): void {
  const oMap = originalAttrs.get(el);
  if (!oMap) return;
  for (const [attr, value] of oMap.entries()) {
    if (attr === 'value' && typeof HTMLInputElement !== 'undefined' && el instanceof HTMLInputElement) {
      el.value = value;
    } else if (el.getAttribute(attr) !== value) {
      el.setAttribute(attr, value);
    }
  }
  translatedAttrs.delete(el);
}

/** Translate every text node and attribute inside `root` (works on Elements & DocumentFragments). */
export function translateSubtree(root: Node, bundle: TranslationBundle | null = EN_BUNDLE): void {
  if (!bundle || typeof document === 'undefined') return;
  const prev = applying;
  applying = true;
  try {
    if (root.nodeType === Node.TEXT_NODE) {
      translateTextNode(root as Text, bundle);
      return;
    }
    if (root.nodeType === Node.ELEMENT_NODE) {
      const el = root as Element;
      translateElementAttrs(el, bundle);
    }
    const walker = document.createTreeWalker(
      root,
      NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT,
    );
    let current = walker.nextNode();
    while (current !== null) {
      if (current.nodeType === Node.TEXT_NODE) {
        translateTextNode(current as Text, bundle);
      } else if (current.nodeType === Node.ELEMENT_NODE) {
        const el = current as Element;
        translateElementAttrs(el, bundle);
        if (el.tagName === 'TEMPLATE' && 'content' in el) {
          translateSubtree((el as HTMLTemplateElement).content, bundle);
        }
      }
      current = walker.nextNode();
    }
  } finally {
    applying = prev;
  }
}

function restoreSubtree(root: Node): void {
  if (typeof document === 'undefined') return;
  const prev = applying;
  applying = true;
  try {
    if (root.nodeType === Node.ELEMENT_NODE) {
      restoreElementAttrs(root as Element);
    }
    const walker = document.createTreeWalker(
      root,
      NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT,
    );
    let current = walker.nextNode();
    while (current !== null) {
      if (current.nodeType === Node.TEXT_NODE) {
        restoreTextNode(current as Text);
      } else if (current.nodeType === Node.ELEMENT_NODE) {
        const el = current as Element;
        restoreElementAttrs(el);
        if (el.tagName === 'TEMPLATE' && 'content' in el) {
          restoreSubtree((el as HTMLTemplateElement).content);
        }
      }
      current = walker.nextNode();
    }
  } finally {
    applying = prev;
  }
}

function stopObserver(): void {
  if (observer !== null) {
    observer.disconnect();
    observer = null;
  }
}

function startObserver(bundle: TranslationBundle): void {
  stopObserver();
  if (typeof MutationObserver === 'undefined' || typeof document === 'undefined' || !document.body) {
    return;
  }
  observer = new MutationObserver((mutations) => {
    if (applying || !isEnglish()) return;
    applying = true;
    try {
      for (const m of mutations) {
        if (m.type === 'childList') {
          for (const added of m.addedNodes) {
            translateSubtree(added, bundle);
          }
        } else if (m.type === 'characterData' && m.target.nodeType === Node.TEXT_NODE) {
          translateTextNode(m.target as Text, bundle);
        } else if (m.type === 'attributes' && m.target.nodeType === Node.ELEMENT_NODE) {
          translateElementAttrs(m.target as Element, bundle);
        }
      }
    } finally {
      applying = false;
    }
  });
  observer.observe(document.body, {
    childList: true,
    subtree: true,
    characterData: true,
    attributes: true,
    attributeFilter: [...TRANSLATABLE_ATTRS],
  });
}

function updateDocumentTitle(lang: AppLanguage): void {
  if (typeof document === 'undefined') return;
  if (originalDocTitle === null) originalDocTitle = document.title;
  if (lang === 'en') {
    document.title = translateText(originalDocTitle, EN_BUNDLE);
  } else if (originalDocTitle !== null) {
    document.title = originalDocTitle;
  }
}

/** Sync cross-portal links (`?lang=en` in English) and OIDC provider start links (`?lang=nb|en`). */
export function syncCrossPortalLinks(lang: AppLanguage = currentLanguage()): void {
  if (typeof document === 'undefined') return;
  const currentOrigin = typeof window !== 'undefined' ? window.location?.origin ?? '' : '';
  const candidates = document.querySelectorAll<HTMLAnchorElement>(
    '#link-timelister, #link-regnskap, #link-full-account, #dash-tl-btn, ' +
      'a[href*="timelister.myntos.no"], a[href*="myntos.no"], a[href*="/api/v1/auth/"][href*="/start"]',
  );
  for (const link of candidates) {
    if (!link.href || link.hasAttribute('data-fb-link')) continue;
    try {
      const url = new URL(link.href);
      // Skip same-origin internal portal navigation links unless explicitly an OAuth start link
      const isOAuthStart = /\/api\/v1\/auth\/[^/]+\/start$/.test(url.pathname);
      if (!isOAuthStart && currentOrigin && url.origin === currentOrigin) continue;
      if (isOAuthStart) {
        url.searchParams.set('lang', lang);
      } else if (lang === 'en') {
        url.searchParams.set('lang', 'en');
      } else {
        url.searchParams.delete('lang');
      }
      link.href = url.toString();
    } catch {
      // Ignore relative or malformed URLs
    }
  }
}

function updateLanguageSwitchers(lang: AppLanguage): void {
  if (typeof document === 'undefined') return;
  for (const btn of document.querySelectorAll<HTMLButtonElement>('[data-lang-toggle]')) {
    const labelEl = btn.querySelector<HTMLElement>('[data-lang-label]');
    const nextLabel = lang === 'en' ? 'NO' : 'EN';
    if (labelEl !== null) {
      labelEl.textContent = nextLabel;
    } else {
      btn.textContent = nextLabel;
    }
    const aria = lang === 'en' ? 'Bytt språk til norsk (bokmål)' : 'Switch language to English';
    btn.setAttribute('aria-label', aria);
    btn.title = aria;
    btn.dataset.currentLang = lang;
  }
  for (const select of document.querySelectorAll<HTMLSelectElement>('[data-lang-select]')) {
    if (select.value !== lang) select.value = lang;
  }
  syncCrossPortalLinks(lang);
}

function updateChromeLangAttributes(lang: AppLanguage): void {
  if (typeof document === 'undefined') return;
  document.documentElement.dataset.lang = lang;
  document.documentElement.lang = lang === 'en' ? 'en' : 'nb';
}

/** Apply `lang` to the document DOM synchronously. */
export function applyDomLanguage(lang: AppLanguage): void {
  if (typeof document === 'undefined') return;
  updateChromeLangAttributes(lang);
  updateLanguageSwitchers(lang);

  if (lang === 'en') {
    if (document.body) translateSubtree(document.body, EN_BUNDLE);
    updateDocumentTitle('en');
    startObserver(EN_BUNDLE);
  } else {
    stopObserver();
    if (document.body) restoreSubtree(document.body);
    updateDocumentTitle('nb');
  }

  document.documentElement.dataset.i18nReady = 'true';
}

export interface SetLanguageOptions {
  /** Persist choice to `localStorage` (default: true). */
  persist?: boolean;
  /** Sync choice to `PATCH /api/v1/account/preferences` when signed in (default: true). */
  syncAccount?: boolean;
}

let accountLanguageSyncHandler: ((lang: AppLanguage) => Promise<unknown>) | null = null;

/**
 * Register the authenticated API callback used by `setLanguage` to persist the
 * user's preferred language on the account. Registered by `api.ts` at module
 * load so `i18n.ts` does not hold a circular dynamic import back to `api.ts`.
 */
export function registerAccountLanguageSync(
  handler: ((lang: AppLanguage) => Promise<unknown>) | null,
): void {
  accountLanguageSyncHandler = handler;
}

/** Switch the UI language immediately, optionally persisting to localStorage and the account. */
export async function setLanguage(
  lang: AppLanguage,
  options: SetLanguageOptions = {},
): Promise<void> {
  const { persist = true, syncAccount = true } = options;
  if (persist) {
    try {
      safeStorage()?.setItem(LANG_STORAGE_KEY, lang);
    } catch {
      // Ignore locked-down or full storage.
    }
  }
  applyDomLanguage(lang);

  if (typeof document !== 'undefined') {
    document.dispatchEvent(new CustomEvent<AppLanguage>(LANG_EVENT, { detail: lang }));
  }

  if (
    syncAccount &&
    accountLanguageSyncHandler !== null &&
    typeof document !== 'undefined' &&
    document.documentElement?.dataset?.auth === 'inn'
  ) {
    void accountLanguageSyncHandler(lang).catch((error: unknown) => reportUnexpectedError(error));
  }
}

/**
 * Sync preferred language from `/api/v1/auth/me` onto a fresh browser that has no
 * local override yet. Never overrides an explicit local toggle the visitor made.
 */
export function syncLanguageFromSession(preferredLanguage: string | null | undefined): void {
  if (!preferredLanguage) return;
  const accountLang = normalizeLanguage(preferredLanguage);
  const localChoice = storedLanguage();
  if (localChoice === null && accountLang !== currentLanguage()) {
    void setLanguage(accountLang, { persist: false, syncAccount: false });
  }
}

/**
 * Wire header toggle buttons and apply English immediately when active.
 * Called once on every page from `AnsattLayout.astro`.
 */
export function initI18n(): void {
  if (typeof document === 'undefined') return;

  // Respect `?lang=en` / `?lang=nb` when arriving from another portal or link.
  if (typeof window !== 'undefined' && window.location?.search) {
    const params = new URLSearchParams(window.location.search);
    const paramLang = params.get('lang');
    if (paramLang === 'en' || paramLang === 'nb') {
      try {
        safeStorage()?.setItem(LANG_STORAGE_KEY, paramLang);
      } catch {
        // Ignore locked-down or full storage.
      }
      document.documentElement.dataset.lang = paramLang;
    }
  }

  const lang = currentLanguage();
  updateChromeLangAttributes(lang);
  updateLanguageSwitchers(lang);

  for (const btn of document.querySelectorAll<HTMLButtonElement>('[data-lang-toggle]')) {
    btn.addEventListener('click', () => {
      const next: AppLanguage = currentLanguage() === 'en' ? 'nb' : 'en';
      void setLanguage(next);
    });
  }

  if (lang === 'en') {
    applyDomLanguage('en');
  } else {
    document.documentElement.dataset.i18nReady = 'true';
  }
}
