/**
 * English translation dictionary and dynamic pattern rules for Myntos Timelister
 * (`timelister.myntos.no`).
 *
 * Re-exported by `./i18n` so callers and static i18n checks share one entry point.
 */

import {
  PORTAL_SHARED_EN_EXACT,
  formatEnDateParts,
  lookupExact,
  type PatternRule,
  type TranslationBundle,
} from '../../../portal-shared/i18n_en';

export { lookupExact, type PatternRule, type TranslationBundle };

export const EN_EXACT: Record<string, string> = {
  ...PORTAL_SHARED_EN_EXACT,
  // --- PortalLayout chrome, navigation, banners, footer ---
  'Min uke': 'My week',
  'Godkjenning & team': 'Approvals & team',
  'Ansattportal ↗': 'Employee portal ↗',
  'Myntos Timelister · helt adskilt fra selskapets regnskap · © 2026–2027 Lindeman Technologies AS (org.nr. 938 193 045)':
    'Myntos Timesheets · completely separate from company accounting · © 2026–2027 Lindeman Technologies AS (org. no. 938 193 045)',

  // --- Page titles (prefix before "| Myntos Timelister") ---
  Invitasjon: 'Invitation',

  // --- 404 page ---
  'Adressen finnes ikke på timelister.myntos.no.': 'This address does not exist on timelister.myntos.no.',
  'Tilbake til Min uke': 'Back to My week',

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

  'Ikke sendt': 'Not submitted',
  'Til godkjenning': 'Pending approval',
  Avvist: 'Rejected',
  'Overført til lønn': 'Transferred to payroll',

  'Ikke tilgang til Timelister i dette selskapet':
    'No access to Timesheets in this company',
  'Rollen din i dette selskapet gir ikke tilgang til egne timelister. Bytt selskap i topplinjen, eller åpne Myntos for å jobbe med rollen din der.':
    'Your role in this company does not include access to personal timesheets. Switch company in the top bar, or open Myntos to work with your role there.',

  // --- Shared UI words ---
  Prosjekt: 'Project',
  Aktivitet: 'Activity',
  Sum: 'Total',
  Slett: 'Delete',
  Låst: 'Locked',
  Vis: 'Show',
  'Legg til': 'Add',
  Arbeid: 'Work',
  og: 'and',
  standard: 'default',
  '7,5': '7.5',
  '7,5 eller 1:20': '7.5 or 1:20',
  '0 t 00 min': '0 h 00 min',
  eller: 'or',

  // --- index.astro (Min uke) ---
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
  'Ukesskjema (Man–Søn)': 'Weekly timesheet (Mon–Sun)',
  '+ Legg til rad': '+ Add row',
  'Det finnes ingen aktive prosjekter du kan føre timer på ennå. Be lederen din om å opprette et prosjekt eller gi deg tilgang.':
    'There are no active projects you can log hours on yet. Ask your manager to create a project or grant you access.',
  'Tips: Skriv timer direkte i en celle (f.eks.': 'Tip: Type hours directly into a cell (e.g.',
  ') og trykk Enter eller Tab for å lagre. Sett': ') and press Enter or Tab to save. Enter',
  'for å fjerne registreringen. Markerte dager (★) er norske helligdager.':
    'to remove the entry. Marked days (★) are Norwegian public holidays.',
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
  'Mine innsendte perioder': 'My submitted periods',
  'Velg prosjekt og trykk Start for å stemple inn.': 'Select a project and press Start to clock in.',
  'Prosjekt / aktivitet': 'Project / activity',
  'Ikke fakturerbar': 'Non-billable',
  '· Ikke fakturerbar': '· Non-billable',
  'Låst (godkjent eller fakturert)': 'Locked (approved or invoiced)',
  'Flere registreringer denne dagen. Rediger i listen under':
    'Multiple entries on this day. Edit in the list below',
  'Kunne ikke lagre timer.': 'Could not save hours.',
  'Sum per dag': 'Daily total',
  'Ingen timer registrert i denne uken ennå.': 'No hours logged this week yet.',
  'Timeregistreringen ble slettet.': 'The time entry was deleted.',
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
  'En administrator eller eier må aktivere KI i selskapsinnstillingene før KI-assistenten kan brukes.':
    'An administrator or owner must enable AI in the company settings before the AI assistant can be used.',
  'Spør om dine egne timer, fleksitid eller be meg foreslå en timeregistrering.':
    'Ask about your own hours, flexitime, or ask me to suggest a time entry.',
  'Hvor mye fleksitid har jeg nå?': 'How much flexitime do I have right now?',
  'Hvilke prosjekter kan jeg føre timer på?': 'Which projects can I log hours on?',
  'Registrer 7,5 timer i dag som normaltid': 'Log 7.5 hours today as regular hours',
  'Skriv en melding … (f.eks. «Før 4 timer utvikling på prosjekt X i dag»)':
    'Write a message … (e.g. "Log 4 hours of development on project X today")',
  'Melding til KI-assistenten': 'Message to AI assistant',
  'Åpne i ukeoversikten': 'Open in weekly overview',

  // --- godkjenning.astro (Godkjenning & team) ---
  'Kun for regnskapsfører, administrator og eier': 'Accountants, administrators, and owners only',
  'Godkjenning av timelister og prosjektoppsett krever rollen regnskapsfører, administrator eller eier i selskapet (invitasjoner krever administrator eller eier).':
    'Approving timesheets and managing projects require the accountant, administrator, or owner role in the company (invitations require administrator or owner).',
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
  'Inviter til timelister (uten regnskapsinnsyn)': 'Invite to timesheets (no accounting access)',
  'Personer invitert med rollen': 'People invited with the role',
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

  // --- konto.astro (Konto & tilgang) ---
  'Selskapet har skrudd på API-tilgang for KI-agenter. Nøkler du oppretter her er strengt bundet til din rolle og kan':
    'The company has enabled API access for AI agents. Keys you create here are strictly bound to your role and can',
  'lese eller registrere dine egne timer og ansattdata, aldri selskapets regnskap eller kollegers data.':
    'read or log your own hours and employee data, never company accounting or colleagues’ data.',
  'Kun lese (mine prosjekter & uke)': 'Read only (my projects & week)',
  'Lese og registrere egne timer': 'Read and log own hours',
  'Kunne ikke laste kontosiden.': 'Could not load account page.',

  // --- logg-inn.astro ---
  'Logg inn på Timelister': 'Sign in to Timesheets',
  'Bruk din vanlige Myntos-konto. Som ansatt ser du kun dine egne timer og tildelte prosjekter.':
    'Use your regular Myntos account. As an employee, you only see your own hours and assigned projects.',
  'Godkjenning & uke': 'Approvals & week',
  Invitasjoner: 'Invitations',
  'Prosjekter & maler': 'Projects & presets',
  'Avvis timeliste': 'Reject timesheet',
  'Bekreft overføring til lønn': 'Confirm transfer to payroll',
  'Send inn timeliste': 'Submit timesheet',
  'Fortsett til Timelister': 'Continue to Timesheets',

  // --- invitasjon.astro ---
  'Invitasjon til Myntos Timelister': 'Invitation to Myntos Timesheets',
  'Som ansatt i Timelister får du føre egne timer og bruke timeliste-KI på dine egne data, uten innsyn i selskapets regnskap, fakturaer eller kollegers lønn.':
    'As an employee in Timesheets, you can log your own hours and use the timesheet AI on your own data, with no access to company accounting, invoices, or colleagues’ payroll.',

  // --- Shared layout, accessibility, timer controls & dialogs ---
  'Laster timelister': 'Loading timesheets',
  'Laster godkjenning': 'Loading approvals',
  Lederområder: 'Manager sections',
  Invitasjonslenke: 'Invitation link',
  'Navn på aktivitetsmal': 'Activity preset name',
  'Prosjekt for aktivitetsmal': 'Project for activity preset',
  'Begrunnelse til den ansatte (minst 3 tegn)': 'Reason for the employee (at least 3 characters)',
  'Aktivitet for stempling': 'Activity for timer',
  '▶ Start': '▶ Start',
  '⏸ Pause': '⏸ Pause',
  'Prosjekt for ny rad': 'Project for new row',
  'Aktivitet for ny rad': 'Activity for new row',
  'Timetype for ny rad': 'Hour type for new row',
  'Åpne for klokkeslett, pause og beskrivelse': 'Open for start/end times, break, and description',
  'Send inn til godkjenning': 'Submit for approval',
  Person: 'Person',
  'Pause må være et helt tall mellom 0 og 480 minutter.':
    'Break must be a whole number between 0 and 480 minutes.',
  'Pausen må være kortere enn arbeidstiden.':
    'Break must be shorter than the work duration.',
  'Velg både fra- og til-dato.': 'Choose both start and end dates.',
  'Fra-dato kan ikke være etter til-dato.': 'Start date cannot be after end date.',
  'Oppgi navn på aktiviteten.': 'Enter an activity name.',
};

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
    pattern: /^Kopierte (\d+) registrering(?:er)? fra forrige uke\.$/,
    replace: (_m, count) =>
      `Copied ${count} ${count === '1' ? 'entry' : 'entries'} from the previous week.`,
  },
  // Bulk approve banner
  {
    pattern: /^Godkjente (\d+) timeliste(?:r)?\.$/,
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
  {
    pattern: /^Velg passord \(minst (\d+) tegn\)$/,
    replace: 'Choose password (at least $1 characters)',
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
