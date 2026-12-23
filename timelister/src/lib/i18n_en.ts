/**
 * English translation dictionary and dynamic pattern rules for Myntos Timelister
 * (`timelister.myntos.no`).
 *
 * Re-exported by `./i18n` so callers and static i18n checks share one entry point.
 */

export interface PatternRule {
  pattern: RegExp;
  replace: string | ((substring: string, ...args: string[]) => string);
}

export interface TranslationBundle {
  exact: Record<string, string>;
  patterns?: readonly PatternRule[];
}

const EN_MONTHS_SHORT = [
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

function formatEnDateParts(dayStr: string, monthStr: string, yearStr?: string): string | null {
  const day = Number(dayStr);
  const month = Number(monthStr);
  if (!Number.isInteger(day) || !Number.isInteger(month) || day < 1 || day > 31 || month < 1 || month > 12) {
    return null;
  }
  const mon = EN_MONTHS_SHORT[month - 1];
  return yearStr ? `${day} ${mon} ${yearStr}` : `${day} ${mon}`;
}

export const EN_EXACT: Record<string, string> = {
  // --- PortalLayout chrome, navigation, banners, footer ---
  'Hopp til innhold': 'Skip to content',
  Timelister: 'Timesheets',
  Hovedmeny: 'Main menu',
  'Min uke': 'My week',
  'KI-assistent': 'AI assistant',
  'Godkjenning & team': 'Approvals & team',
  'Ansattportal ↗': 'Employee portal ↗',
  'Regnskap ↗': 'Accounting ↗',
  'Velg selskap': 'Select company',
  'Min konto og tilgang': 'My account & access',
  'Bytt lyst/mørkt tema': 'Toggle light/dark theme',
  'Bytt tema': 'Toggle theme',
  'Logg ut': 'Sign out',
  'Du byttet selskap i en annen fane.': 'You switched companies in another tab.',
  'Last siden på nytt': 'Reload page',
  'Myntos Timelister · helt adskilt fra selskapets regnskap · © 2026 Lindeman Technologies AS (org.nr. 938 193 045)':
    'Myntos Timesheets · completely separate from company accounting · © 2026 Lindeman Technologies AS (org. no. 938 193 045)',
  'Myntos Timelister · helt adskilt fra selskapets regnskap · © 2026–2027 Lindeman Technologies AS (org.nr. 938 193 045)':
    'Myntos Timesheets · completely separate from company accounting · © 2026–2027 Lindeman Technologies AS (org. no. 938 193 045)',
  'Gi tilbakemelding': 'Send feedback',
  'Konto & tilgang': 'Account & access',
  Personvern: 'Privacy policy',

  // --- Page titles (prefix before "| Myntos Timelister") ---
  'Fant ikke siden': 'Page not found',
  'Logg inn': 'Sign in',
  Invitasjon: 'Invitation',

  // --- 404 page ---
  '404: Fant ikke siden': '404: Page not found',
  'Adressen finnes ikke på timelister.myntos.no.': 'This address does not exist on timelister.myntos.no.',
  'Tilbake til Min uke': 'Back to My week',

  // --- FeedbackWidget ---
  Tilbakemelding: 'Feedback',
  'Hva kan vi gjøre bedre?': 'What can we improve?',
  'Lukk tilbakemelding': 'Close feedback',
  Lukk: 'Close',
  'Hva gjelder det?': 'What is this about?',
  Feil: 'Bug',
  'Noe virker ikke': 'Something is broken',
  Forbedring: 'Improvement',
  'Kunne vært bedre': 'Could be better',
  Ønske: 'Request',
  'Noe du savner': 'Something you miss',
  'Hva skjedde, eller hva ønsker du deg?': 'What happened, or what would you like?',
  'Fortell kort hva du opplevde, savner eller ville hatt annerledes …':
    'Briefly describe what you experienced, miss, or would like changed …',
  'Ikke skriv fødselsnummer, lønnstall eller personopplysninger. Minst 10 tegn.':
    'Do not include national ID numbers, salary figures, or personal data. At least 10 characters.',
  'E-post for svar (valgfritt)': 'Email for reply (optional)',
  'navn@eksempel.no': 'name@example.com',
  'La stå tomt for å sende helt anonymt.': 'Leave blank to submit completely anonymously.',
  'Side (valgfritt)': 'Page (optional)',
  'Fylles ut automatisk fra siden du er på.': 'Automatically filled from the current page.',
  'Send tilbakemelding': 'Send feedback',
  'Åpne tilbakemeldingssiden ↗': 'Open feedback page ↗',
  'Takk! Tilbakemeldingen er sendt.': 'Thank you! Your feedback has been sent.',
  'Ta vare på lenken under hvis du vil se svaret vårt eller trekke tilbakemeldingen tilbake. Vi vet ikke hvem du er, så vi kan ikke finne den igjen for deg.':
    'Save the link below if you want to check our reply or withdraw your feedback. We do not know who you are, so we cannot retrieve it for you.',
  'Vi har lagret e-postadressen din slik at vi kan svare deg direkte. Med lenken under kan du også følge status eller slette tilbakemeldingen når som helst.':
    'We saved your email address so we can reply directly. You can also use the link below to follow status or delete your feedback at any time.',
  'Kopier lenken': 'Copy link',
  'Send en til': 'Send another',
  'Skriv litt mer, minst 10 tegn, så vi forstår hva det gjelder.':
    'Please write a bit more, at least 10 characters, so we understand what this is about.',
  'Sender …': 'Sending …',
  'Vi fikk ikke sendt tilbakemeldingen. Prøv en gang til.':
    'We could not send your feedback. Please try again.',
  'Lenken er kopiert.': 'Link copied.',

  // --- Shared format.ts labels (weekdays, entry kinds, period statuses, roles) ---
  Man: 'Mon',
  Tir: 'Tue',
  Ons: 'Wed',
  Tor: 'Thu',
  Fre: 'Fri',
  Lør: 'Sat',
  Søn: 'Sun',

  Normaltid: 'Regular hours',
  'Overtid 50 %': 'Overtime 50%',
  'Overtid 100 %': 'Overtime 100%',
  'Kveld / helg': 'Evening / weekend',
  Avspasering: 'Time off in lieu',

  'Ikke sendt': 'Not submitted',
  Utkast: 'Draft',
  'Til godkjenning': 'Pending approval',
  Godkjent: 'Approved',
  Avvist: 'Rejected',
  'Overført til lønn': 'Transferred to payroll',

  Eier: 'Owner',
  Medlem: 'Member',
  Leser: 'Viewer',
  'Ansatt (kun timelister & ansattportal)': 'Employee (timesheets & employee portal only)',

  // --- Shared UI words ---
  'Laster …': 'Loading …',
  Navn: 'Name',
  'E-post': 'Email',
  'E-postadresse': 'Email address',
  Passord: 'Password',
  Selskap: 'Company',
  Rolle: 'Role',
  Ingen: 'None',
  Dato: 'Date',
  Prosjekt: 'Project',
  Aktivitet: 'Activity',
  Timer: 'Hours',
  Beskrivelse: 'Description',
  Periode: 'Period',
  Sum: 'Total',
  Slett: 'Delete',
  Låst: 'Locked',
  Vis: 'Show',
  'Legg til': 'Add',
  'Trekk tilbake': 'Revoke',
  Arbeid: 'Work',
  og: 'and',
  kun: 'only',
  standard: 'default',
  '7,5': '7.5',
  '7,5 eller 1:20': '7.5 or 1:20',
  '0 t 00 min': '0 h 00 min',
  eller: 'or',

  // --- index.astro (Min uke) ---
  'Ingen selskaper knyttet til kontoen din ennå': 'No companies linked to your account yet',
  'Be lederen din om å sende deg en invitasjon til Myntos Timelister for å registrere timer.':
    'Ask your manager to send you an invitation to Myntos Timesheets to start logging hours.',
  'Live stempling': 'Live timer',
  'Ingen aktiv stempling': 'No active timer',
  'Prosjekt for stempling': 'Project for timer',
  'Aktivitet (f.eks. Utvikling)': 'Activity (e.g. Development)',
  Timetype: 'Hour type',
  'Ekstra pause i minutter ved stopp': 'Extra break in minutes on stop',
  'Pause min': 'Break min',
  '▶ Gjenoppta': '▶ Resume',
  '⏹ Stopp og lagre': '⏹ Stop & save',
  '← Forrige uke': '← Previous week',
  'I dag': 'Today',
  'Neste uke →': 'Next week →',
  'Laster uke …': 'Loading week …',
  'Kopier forrige uke': 'Copy previous week',
  'Send inn uke til godkjenning': 'Submit week for approval',
  'Sendt til godkjenning': 'Submitted for approval',
  'Godkjent og låst': 'Approved & locked',
  'Ukens nøkkeltall': 'Weekly summary',
  'Ført denne uken': 'Logged this week',
  'Normal arbeidstid': 'Standard hours',
  'Overtid / kveld-helg': 'Overtime / evening-weekend',
  Fleksitidssaldo: 'Flexitime balance',
  'Ukesskjema (Man–Søn)': 'Weekly timesheet (Mon–Sun)',
  '+ Legg til rad': '+ Add row',
  'Det finnes ingen aktive prosjekter du kan føre timer på ennå. Be lederen din om å opprette et prosjekt eller gi deg tilgang.':
    'There are no active projects you can log hours on yet. Ask your manager to create a project or grant you access.',
  'Tips: Skriv timer direkte i en celle (f.eks.': 'Tip: Type hours directly into a cell (e.g.',
  ') og trykk Enter eller Tab for å lagre. Sett': ') and press Enter or Tab to save. Enter',
  'for å fjerne registreringen. Markerte dager (★) er norske helligdager.':
    'to remove the entry. Marked days (★) are Norwegian public holidays.',
  'for å fjerne registreringen. Røde dager er norske helligdager.':
    'to remove the entry. Highlighted days are Norwegian public holidays.',
  'Detaljregistrering (desimal eller fra–til)': 'Detailed entry (decimal or from–to)',
  'Detaljregistrering (timer, TT:MM eller fra–til)': 'Detailed entry (hours, HH:MM or from–to)',
  'F.eks. Utvikling': 'E.g. Development',
  'Timer (eller bruk fra–til)': 'Hours (or use from–to)',
  'Fra (kl.)': 'From (time)',
  'Til (kl.)': 'To (time)',
  'Pause (min)': 'Break (min)',
  'Beskrivelse (valgfri)': 'Description (optional)',
  'Hva jobbet du med?': 'What did you work on?',
  'Fakturerbar tid': 'Billable time',
  'Lagre timeregistrering': 'Save time entry',
  'Registreringer denne uken': 'Entries this week',
  'Egen oppsummering & CSV': 'Personal summary & CSV',
  'Last ned CSV': 'Download CSV',
  'Fra dato': 'From date',
  'Til dato': 'To date',
  'Mine innsendte perioder': 'My submitted periods',
  'Velg prosjekt og trykk Start for å stemple inn.': 'Select a project and press Start to clock in.',
  'Prosjekt / aktivitet': 'Project / activity',
  'Ikke fakturerbar': 'Non-billable',
  '· Ikke fakturerbar': '· Non-billable',
  'Låst (godkjent eller fakturert)': 'Locked (approved or invoiced)',
  'Flere registreringer denne dagen. Rediger i listen under':
    'Multiple entries on this day. Edit in the list below',
  'Ugyldig timetall. Skriv et tall mellom 0 og 24 (f.eks. 7,5).':
    'Invalid hours. Enter a number between 0 and 24 (e.g. 7.5).',
  'Kunne ikke lagre timer.': 'Could not save hours.',
  'Sum per dag': 'Daily total',
  'Ingen timer registrert i denne uken ennå.': 'No hours logged this week yet.',
  'Timeregistreringen ble slettet.': 'The time entry was deleted.',
  'Kunne ikke slette.': 'Could not delete.',
  'Du har ikke sendt inn noen timelister ennå.': 'You have not submitted any timesheets yet.',
  'Ingen registrerte timer i valgt tidsrom.': 'No logged hours in the selected period.',
  Fakturerbar: 'Billable',
  'Slutt må være etter start': 'End time must be after start time',
  'Velg et prosjekt først.': 'Select a project first.',
  'Stempling startet.': 'Timer started.',
  'Kunne ikke starte stempling.': 'Could not start timer.',
  'Kunne ikke pause.': 'Could not pause timer.',
  'Kunne ikke gjenoppta.': 'Could not resume timer.',
  'Kunne ikke stoppe stempling.': 'Could not stop timer.',
  'Kunne ikke kopiere forrige uke.': 'Could not copy the previous week.',
  'Kunne ikke sende inn uken.': 'Could not submit the week.',
  'Oppgi gyldig antall timer (0,01–24,00).': 'Enter a valid number of hours (0.01–24.00).',
  'Oppgi enten antall timer eller både fra- og til-klokkeslett.':
    'Enter either a number of hours or both start and end times.',
  'Timeregistrering lagret.': 'Time entry saved.',
  'Kunne ikke lagre registreringen.': 'Could not save the entry.',
  'Kunne ikke eksportere CSV.': 'Could not export CSV.',
  'Kunne ikke laste timelister.': 'Could not load timesheets.',

  // --- ki.astro (KI-assistent) ---
  'Privat timeliste-KI (null regnskapsinnsyn):': 'Private timesheet AI (zero accounting access):',
  'Assistenten bruker selskapets felles KI-kvote og modeller, men ser':
    'The assistant uses the company’s shared AI quota and models, but sees',
  utelukkende: 'exclusively',
  'dine egne timer, tildelte prosjekter (uten timesatser eller budsjett) og egne data. Den har ingen tilgang til regnskap, fakturaer, bank eller kollegers lønn og timer.':
    'your own hours, assigned projects (without hourly rates or budgets), and your own data. It has no access to accounting, invoices, banking, or colleagues’ payroll and hours.',
  'KI er slått av for selskapet': 'AI is turned off for this company',
  'En administrator eller eier må aktivere KI i selskapsinnstillingene før KI-assistenten kan brukes.':
    'An administrator or owner must enable AI in the company settings before the AI assistant can be used.',
  'Mine samtaler': 'My conversations',
  '+ Ny': '+ New',
  'Selskapets ukekvote': 'Company weekly quota',
  'Ny samtale': 'New conversation',
  'Velg KI-nivå': 'Select AI level',
  'Spør om dine egne timer, fleksitid eller be meg foreslå en timeregistrering.':
    'Ask about your own hours, flexitime, or ask me to suggest a time entry.',
  'Oppsummer timene mine denne uken': 'Summarize my hours this week',
  'Hvor mye fleksitid har jeg nå?': 'How much flexitime do I have right now?',
  'Hvilke prosjekter kan jeg føre timer på?': 'Which projects can I log hours on?',
  'Registrer 7,5 timer i dag som normaltid': 'Log 7.5 hours today as regular hours',
  'Skriv en melding … (f.eks. «Før 4 timer utvikling på prosjekt X i dag»)':
    'Write a message … (e.g. "Log 4 hours of development on project X today")',
  Lite: 'Lite',
  Gratis: 'Free',
  Tenkende: 'Thinking',
  'Ingen lagrede samtaler ennå.': 'No saved conversations yet.',
  'Slett samtale': 'Delete conversation',
  Registrert: 'Logged',
  'Åpne i ukeoversikten': 'Open in weekly overview',
  'Bekreft og registrer timer': 'Confirm and log hours',
  'Registrerer …': 'Logging …',
  'Kunne ikke registrere timene.': 'Could not log the hours.',
  'Tenker …': 'Thinking …',
  'Noe gikk galt under svaret.': 'Something went wrong while generating the reply.',

  // --- godkjenning.astro (Godkjenning & team) ---
  'Kun for administrator og eier': 'Administrators and owners only',
  'Godkjenning av timelister, invitasjoner og prosjekttilgang krever administrator- eller eierrolle i selskapet.':
    'Approving timesheets, sending invitations, and managing project access require an administrator or owner role in the company.',
  'Teamets ukeoversikt': 'Team weekly overview',
  '← Forrige': '← Previous',
  'Neste →': 'Next →',
  'Fakturering & lønnsomhet i Myntos ↗': 'Invoicing & profitability in Myntos ↗',
  'Totalt ført i teamet': 'Total logged in team',
  'Ikke sendt inn': 'Not submitted',
  Ført: 'Logged',
  Overtid: 'Overtime',
  Godkjenningskø: 'Approval queue',
  'Godkjenn valgte': 'Approve selected',
  'Velg alle innsendte': 'Select all submitted',
  Handling: 'Action',
  'Inviter til timelister (uten regnskapsinnsyn)': 'Invite to timesheets (no accounting access)',
  'Personer invitert med rollen': 'People invited with the role',
  Ansatt: 'Employee',
  'får kun tilgang til': 'only get access to',
  ', med null innsyn i regnskap, bank, fakturaer, timesatser, kolleger eller regnskaps-KI. For andre roller med regnskapstilgang, inviter fra':
    ', with zero access to accounting, banking, invoices, hourly rates, colleagues, or accounting AI. For other roles with accounting access, invite from',
  'kari@bedrift.no': 'name@company.com',
  'Fullt navn (valgfri)': 'Full name (optional)',
  'Kari Nordmann': 'Jane Doe',
  'Startportal i invitasjonslenken': 'Landing portal in invitation link',
  'timelister.myntos.no (Timelister)': 'timelister.myntos.no (Timesheets)',
  'ansatt.myntos.no (Ansattportal)': 'ansatt.myntos.no (Employee portal)',
  'Administrer i Myntos ↗': 'Manage in Myntos ↗',
  'Knytt til ansatt i lønn (valgfri)': 'Link to payroll employee (optional)',
  'Ingen (innleid / kun timelister)': 'None (contractor / timesheets only)',
  'Send invitasjon': 'Send invitation',
  'Invitasjon opprettet!': 'Invitation created!',
  'Del denne lenken direkte hvis mottaker ikke bruker e-post:':
    'Share this link directly if the recipient does not use email:',
  'Kopier lenke': 'Copy link',
  'Ventende invitasjoner': 'Pending invitations',
  Prosjekttilgang: 'Project access',
  'Som standard kan alle medlemmer føre på alle aktive prosjekter. Begrens et prosjekt for å velge nøyaktig hvem som ser det i Timelister.':
    'By default, all members can log hours on all active projects. Restrict a project to choose exactly who sees it in Timesheets.',
  'Velg prosjekt': 'Select project',
  'Begrens dette prosjektet til utvalgte personer': 'Restrict this project to selected people',
  'Lagre prosjekttilgang': 'Save project access',
  'Aktivitetsmaler (hurtigvalg)': 'Activity presets (quick picks)',
  'Vises som klikkbare brikker i timelisten og stoppeklokken.':
    'Shown as clickable chips in the timesheet and live timer.',
  'F.eks. Utvikling, Kundemøte': 'E.g. Development, Client meeting',
  'Alle prosjekter': 'All projects',
  'Ansatt (lønn)': 'Employee (payroll)',
  'Ingen innsendte timelister ennå.': 'No submitted timesheets yet.',
  Ekstern: 'External',
  Godkjenn: 'Approve',
  Avvis: 'Reject',
  'Overfør til lønn': 'Transfer to payroll',
  'Timelisten ble godkjent.': 'The timesheet was approved.',
  'Oppgi årsak til avvisning (minst 3 tegn):': 'Enter reason for rejection (at least 3 characters):',
  'Timelisten ble avvist.': 'The timesheet was rejected.',
  'Kunne ikke overføre til lønn.': 'Could not transfer to payroll.',
  'Ingen ventende invitasjoner.': 'No pending invitations.',
  Utløper: 'Expires',
  'Ny lenke': 'New link',
  'Ny invitasjonslenke generert.': 'New invitation link generated.',
  'Invitasjonen ble trukket tilbake.': 'The invitation was revoked.',
  'Ingen aktivitetsmaler opprettet ennå.': 'No activity presets created yet.',
  'Kunne ikke massegodkjenne.': 'Could not bulk-approve.',
  'Kunne ikke sende invitasjon.': 'Could not send invitation.',
  'Invitasjonslenke kopiert til utklippstavlen.': 'Invitation link copied to clipboard.',
  'Prosjekttilgang oppdatert.': 'Project access updated.',
  'Kunne ikke lagre tilgang.': 'Could not save access.',
  'Kunne ikke lagre aktivitet.': 'Could not save activity.',
  'F.eks. Mangler prosjekt på tirsdag, vennligst rett og send inn på nytt.':
    'E.g. Missing project on Tuesday, please correct and resubmit.',
  'Kunne ikke godkjenne timelisten.': 'Could not approve timesheet.',
  'Kunne ikke generere ny lenke.': 'Could not generate new link.',
  Bekreft: 'Confirm',
  'Kunne ikke trekke tilbake invitasjonen.': 'Could not revoke invitation.',
  'Kunne ikke hente prosjekttilgang.': 'Could not load project access.',
  'Kunne ikke slette aktiviteten.': 'Could not delete activity.',
  'Kunne ikke avvise timelisten.': 'Could not reject timesheet.',
  'Kunne ikke laste uken.': 'Could not load week.',
  'Kunne ikke kopiere automatisk. Merk lenken og kopier den manuelt.':
    'Could not copy automatically. Select the link and copy it manually.',
  'Kunne ikke laste godkjenningssiden.': 'Could not load approval workspace.',
  'Bekreft sletting': 'Confirm delete',
  'Sletter …': 'Deleting …',
  'Lagrer …': 'Saving …',
  'Sender inn …': 'Submitting …',
  'Kunne ikke slette samtalen.': 'Could not delete conversation.',
  'Kunne ikke åpne samtalen.': 'Could not open conversation.',
  'Kunne ikke laste KI-assistenten.': 'Could not load AI assistant.',

  // --- konto.astro (Konto & tilgang) ---
  'Aktivt selskap': 'Active company',
  'Passord, passnøkler og tofaktor-innstillinger administreres på':
    'Password, passkeys, and two-factor settings are managed at',
  Språk: 'Language',
  'Velg hvilket språk Myntos skal bruke i grensesnittet, e-poster, feilmeldinger og KI-chat. Valget lagres på kontoen din og følger deg på tvers av enheter og portaler.':
    'Choose which language Myntos uses for the interface, emails, error messages, and AI chat. Your choice is saved to your account and follows you across devices and portals.',
  'Språk i Myntos': 'Language in Myntos',
  'Språkinnstillingen er lagret.': 'Language preference saved.',
  'Mine KI-agent- og MCP-nøkler': 'My AI agent & MCP keys',
  'Selskapet har skrudd på API-tilgang for KI-agenter. Nøkler du oppretter her er strengt bundet til din rolle og kan':
    'The company has enabled API access for AI agents. Keys you create here are strictly bound to your role and can',
  'lese eller registrere dine egne timer og ansattdata, aldri selskapets regnskap eller kollegers data.':
    'read or log your own hours and employee data, never company accounting or colleagues’ data.',
  'Navn (f.eks. Min Claude MCP)': 'Name (e.g. My Claude MCP)',
  'Kun lese (mine prosjekter & uke)': 'Read only (my projects & week)',
  'Lese og registrere egne timer': 'Read and log own hours',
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
  'Kunne ikke laste kontosiden.': 'Could not load account page.',
  'Viktig om personvern for eksterne KI-modeller':
    'Important privacy notice for external AI models',
  'De fleste KI-selskaper lagrer og trener på data du deler med dem, noe som kan gjøre opplysningene til offentlig kunnskap.':
    'Most AI companies save and train on data you share with them, which can make that information public knowledge.',
  'Våre egne innebygde KI-modeller lagrer eller trener aldri på dataene dine, men vi kan ikke love det samme for eksterne modeller du inviterer selv. Bruk skjer på eget ansvar.':
    'Our own built-in AI models never save or train on your data, but we cannot promise the same for external models you invite yourself. Use at your own risk.',
  'Greit, avbryt': 'Okay, cancel',
  Fortsett: 'Continue',
  'Fortsett og ikke vis igjen': "Continue and don't show again",

  // --- logg-inn.astro ---
  'Logg inn på Timelister': 'Sign in to Timesheets',
  'Bruk din vanlige Myntos-konto. Som ansatt ser du kun dine egne timer og tildelte prosjekter.':
    'Use your regular Myntos account. As an employee, you only see your own hours and assigned projects.',
  'Skriv inn 6-sifret kode fra autentiseringsappen din.':
    'Enter the 6-digit code from your authenticator app.',
  'Skriv inn engangskoden fra autentiseringsappen din, eller en av gjenopprettingskodene.':
    'Enter the one-time code from your authenticator app, or one of your recovery codes.',
  'Engangskode eller gjenopprettingskode': 'One-time code or recovery code',
  'Glemt passordet?': 'Forgot password?',
  'Tilbake til innlogging': 'Back to sign in',
  'Godkjenning & uke': 'Approvals & week',
  Invitasjoner: 'Invitations',
  'Prosjekter & maler': 'Projects & presets',
  'Avvis timeliste': 'Reject timesheet',
  'Bekreft overføring til lønn': 'Confirm transfer to payroll',
  'Send inn timeliste': 'Submit timesheet',
  Engangskode: 'One-time code',
  'Bekreft kode': 'Verify code',
  'Innlogging feilet.': 'Sign-in failed.',
  'Innloggingen feilet. Prøv en gang til.': 'Sign-in failed. Please try again.',
  'Ugyldig kode.': 'Invalid code.',
  'Bekrefter …': 'Verifying …',
  'Logger inn …': 'Signing in …',
  'Logger ut …': 'Signing out …',
  'Du er allerede logget inn som': 'You are already signed in as',
  'Fortsett til Timelister': 'Continue to Timesheets',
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

  // --- invitasjon.astro ---
  'Sjekker invitasjonen …': 'Checking invitation …',
  'Denne lenken virker ikke lenger': 'This link is no longer valid',
  'Gå til innlogging': 'Go to sign in',
  'Invitasjon til Myntos Timelister': 'Invitation to Myntos Timesheets',
  Velkommen: 'Welcome',
  'Sendt til': 'Sent to',
  'Gyldig til': 'Valid until',
  'Som ansatt i Timelister får du føre egne timer og bruke timeliste-KI på dine egne data, uten innsyn i selskapets regnskap, fakturaer eller kollegers lønn.':
    'As an employee in Timesheets, you can log your own hours and use the timesheet AI on your own data, with no access to company accounting, invoices, or colleagues’ payroll.',
  'Godta invitasjonen': 'Accept invitation',
  'Opprett konto og godta': 'Create account and accept',
  'Fullt navn': 'Full name',
  'Velg passord (minst 12 tegn)': 'Choose password (at least 12 characters)',
  'Opprett konto og bli med': 'Create account and join',
  'Jeg har allerede en Myntos-konto. Logg inn': 'I already have a Myntos account. Sign in',
  'Invitasjonslenken mangler en kode. Be den som inviterte deg sende en ny lenke.':
    'The invitation link is missing a token. Ask the person who invited you to send a new link.',
  'Invitasjonen er utløpt, allerede brukt eller ugyldig.':
    'The invitation has expired, has already been used, or is invalid.',
  'Kunne ikke godta invitasjonen.': 'Could not accept the invitation.',
  'Kunne ikke opprette konto.': 'Could not create account.',

  // --- api.ts fallback messages ---
  'Noe gikk galt hos oss. Prøv igjen om litt.':
    'Something went wrong on our end. Please try again in a moment.',
  'Vi stoppet visningen: svaret fra serveren gjaldt et annet selskap.':
    'We stopped rendering: the server response belonged to a different company.',
  'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.':
    'We stopped a request for a different company than the one you are viewing. Reload the page.',
  'Fikk ikke kontakt med serveren.': 'Could not reach the server.',
  'KI svarte ikke akkurat nå.': 'AI did not respond right now.',

  // --- Shared layout, accessibility, timer controls & dialogs ---
  'Bytt til mørkt tema': 'Switch to dark theme',
  'Bytt til lyst tema': 'Switch to light theme',
  'Åpne meny': 'Open menu',
  'Laster timelister': 'Loading timesheets',
  'Laster godkjenning': 'Loading approvals',
  Lederområder: 'Manager sections',
  Invitasjonslenke: 'Invitation link',
  'Navn på aktivitetsmal': 'Activity preset name',
  'Prosjekt for aktivitetsmal': 'Project for activity preset',
  'Begrunnelse til den ansatte (minst 3 tegn)': 'Reason for the employee (at least 3 characters)',
  Avbryt: 'Cancel',
  'Aktivitet for stempling': 'Activity for timer',
  '▶ Start': '▶ Start',
  '⏸ Pause': '⏸ Pause',
  'Prosjekt for ny rad': 'Project for new row',
  'Aktivitet for ny rad': 'Activity for new row',
  'Timetype for ny rad': 'Hour type for new row',
  'Åpne for klokkeslett, pause og beskrivelse': 'Open for start/end times, break, and description',
  'Send inn til godkjenning': 'Submit for approval',
  'Logg ut og bytt konto': 'Sign out and switch account',
  'Navn på nøkkel': 'Key name',
  Person: 'Person',
  'Velg en dato.': 'Choose a date.',
  'Pause må være et helt tall mellom 0 og 480 minutter.':
    'Break must be a whole number between 0 and 480 minutes.',
  'Oppgi navn på aktiviteten.': 'Enter an activity name.',
  'Oppgi et navn på nøkkelen.': 'Enter a name for the key.',
};

export function lookupExact(dict: Readonly<Record<string, string>>, key: string): string | undefined {
  return Object.hasOwn(dict, key) ? dict[key] : undefined;
}

export const EN_PATTERNS: readonly PatternRule[] = [
  // Page title suffix: "<Page> | Myntos Timelister"
  {
    pattern: /^(.+?)\s*\|\s*Myntos Timelister$/,
    replace: (_m, title) => {
      const hit = lookupExact(EN_EXACT, title.trim()) ?? title.trim();
      return `${hit} | Myntos Timesheets`;
    },
  },
  // Submitted week banner
  {
    pattern: /^Uke (\d+) er sendt inn til godkjenning\.$/,
    replace: 'Week $1 has been submitted for approval.',
  },
  // Week heading with Norwegian date range: "Uke 12 · 16.03–22.03.2026"
  {
    pattern: /^Uke (\d+) · (\d{2})\.(\d{2})–(\d{2})\.(\d{2})\.(\d{4})$/,
    replace: (m, week, d1, m1, d2, m2, y2) => {
      const start = formatEnDateParts(d1, m1);
      const end = formatEnDateParts(d2, m2, y2);
      return start && end ? `Week ${week} · ${start}–${end}` : m;
    },
  },
  // Week heading generic: "Uke 12 · ..."
  {
    pattern: /^Uke (\d+) · (.+)$/,
    replace: 'Week $1 · $2',
  },
  // Team week heading with Norwegian date range: "Uke 12 (16.03–22.03.2026)"
  {
    pattern: /^Uke (\d+) \((\d{2})\.(\d{2})–(\d{2})\.(\d{2})\.(\d{4})\)$/,
    replace: (m, week, d1, m1, d2, m2, y2) => {
      const start = formatEnDateParts(d1, m1);
      const end = formatEnDateParts(d2, m2, y2);
      return start && end ? `Week ${week} (${start}–${end})` : m;
    },
  },
  // Team week heading generic: "Uke 12 (...)"
  {
    pattern: /^Uke (\d+) \((.+)\)$/,
    replace: 'Week $1 ($2)',
  },
  {
    pattern: /^Uke (\d+)$/,
    replace: 'Week $1',
  },
  // Summary totals & entry counts
  {
    pattern: /^Totalt (\d+)[,.](\d{2}) [th]$/,
    replace: 'Total $1.$2 h',
  },
  {
    pattern: /^\((\d+) føring(?:er)? · (\d+)[,.](\d{2}) [th] fakturerbar\)$/,
    replace: (_m, count, whole, frac) =>
      `(${count} ${count === '1' ? 'entry' : 'entries'} · ${whole}.${frac} h billable)`,
  },
  // Calculated range preview
  {
    pattern: /^Beregnet: (\d+)[,.](\d{2}) [th]$/,
    replace: 'Calculated: $1.$2 h',
  },
  // Live timer saved banner
  {
    pattern: /^Stempling lagret: (\d+)[,.](\d{2}) [th] på (.+)\.$/,
    replace: 'Timer saved: $1.$2 h on $3.',
  },
  // Standalone exact durations: "1 t 20 min", "4 t 00 min"
  {
    pattern: /^(-?\d+) t (\d{2}) min$/,
    replace: '$1 h $2 min',
  },
  // Standalone hours with Norwegian unit: "7,50 t", "+1,25 t", "7.50 t"
  {
    pattern: /^([+-]?\d+)[,.](\d{2}) t$/,
    replace: '$1.$2 h',
  },
  // Rejection banner
  {
    pattern: /^Timelisten ble avvist: (.+)\. Rett opp timene og send inn på nytt\.$/,
    replace: 'The timesheet was rejected: $1. Correct the hours and submit again.',
  },
  // Copied previous week banner
  {
    pattern: /^Kopierte (\d+) registreringer fra forrige uke\.$/,
    replace: (_m, count) =>
      `Copied ${count} ${count === '1' ? 'entry' : 'entries'} from the previous week.`,
  },
  // Bulk approve banner
  {
    pattern: /^Godkjente (\d+) timelister\.$/,
    replace: (_m, count) =>
      `Approved ${count} ${count === '1' ? 'timesheet' : 'timesheets'}.`,
  },
  // Payroll transfer banner
  {
    pattern: /^Overført til lønnskjøring (.+)\.$/,
    replace: 'Transferred to payroll run $1.',
  },
  // Invitation created banner
  {
    pattern: /^Invitasjon opprettet for (.+)\.$/,
    replace: 'Invitation created for $1.',
  },
  // Invitation page dynamic copy
  {
    pattern: /^Bli med i (.+)$/,
    replace: 'Join $1',
  },
  {
    pattern: /^(.+) har invitert deg til (.+)\.$/,
    replace: '$1 has invited you to $2.',
  },
  {
    pattern: /^Du er invitert til (.+)\.$/,
    replace: 'You have been invited to $1.',
  },
  {
    pattern: /^Du er innlogget som (.+)\. Klikk under for å godta invitasjonen\.$/,
    replace: 'You are signed in as $1. Click below to accept the invitation.',
  },
  // OAuth buttons
  {
    pattern: /^Fortsett med (.+)$/,
    replace: 'Continue with $1',
  },
  // Live clock paused meta
  {
    pattern: /^(.+) \(på pause\)$/,
    replace: '$1 (paused)',
  },
  // Grid row meta: "<activity> · <entry kind>[ · Ikke fakturerbar]"
  {
    pattern:
      /^(.+?) · (Normaltid|Overtid 50 %|Overtid 100 %|Kveld \/ helg|Avspasering)( · Ikke fakturerbar)?$/,
    replace: (_m, act, kind, nonBillable) =>
      `${act} · ${lookupExact(EN_EXACT, kind) ?? kind}${nonBillable ? ' · Non-billable' : ''}`,
  },
  // AI level tooltips & quota percentage
  {
    pattern: /^(.+) er ikke tilgjengelig på nåværende plan$/,
    replace: (_m, name) => `${lookupExact(EN_EXACT, name) ?? name} is not available on the current plan`,
  },
  {
    pattern: /^Bruk (.+)$/,
    replace: (_m, name) => `Use ${lookupExact(EN_EXACT, name) ?? name}`,
  },
  {
    pattern: /^(\d+)\s+%$/,
    replace: '$1%',
  },
  // API request failure fallback
  {
    pattern: /^Forespørselen feilet \((\d+)\)\.$/,
    replace: 'The request failed ($1).',
  },
  // Norwegian date range: "16.03.2026 – 22.03.2026"
  {
    pattern: /^(\d{2})\.(\d{2})\.(\d{4})\s*–\s*(\d{2})\.(\d{2})\.(\d{4})$/,
    replace: (m, d1, m1, y1, d2, m2, y2) => {
      const a = formatEnDateParts(d1, m1, y1);
      const b = formatEnDateParts(d2, m2, y2);
      return a && b ? `${a} – ${b}` : m;
    },
  },
  // Norwegian full date: "16.03.2026"
  {
    pattern: /^(\d{2})\.(\d{2})\.(\d{4})$/,
    replace: (m, d, mo, y) => formatEnDateParts(d, mo, y) ?? m,
  },
  // Parenthesized role labels in project access list: "(Eier)" -> "(Owner)"
  {
    pattern: /^\((.+)\)$/,
    replace: (m, inner) => {
      const hit = lookupExact(EN_EXACT, inner);
      return hit !== undefined ? `(${hit})` : m;
    },
  },
];

export const EN_BUNDLE: TranslationBundle = {
  exact: EN_EXACT,
  patterns: EN_PATTERNS,
};
