/**
 * Shared Norwegian Bokmål -> English dictionary and date/currency helpers
 * for Myntos standalone portals (`ansatt.myntos.no`, `timelister.myntos.no`).
 *
 * Covers `PortalShell`, `FeedbackWidget`, `PortalLoginCard`,
 * `PortalInvitationCard`, `NoPortalAccess`, `api_core`, `login`, `invitation`,
 * `logout`, `session`, `tenant`, canonical role labels, and shared account/AI
 * UI strings so both portals stay 100% aligned with zero drift.
 */

import { lookupExact, type PatternRule, type TranslationBundle } from './i18n';

export { lookupExact, type PatternRule, type TranslationBundle };

export type TranslationDict = Readonly<Record<string, string>>;

export const EN_MONTHS_SHORT = [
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

export function formatEnDateParts(
  dayStr: string,
  monthStr: string,
  yearStr?: string,
  padDay = false,
): string | null {
  const day = Number(dayStr);
  const month = Number(monthStr);
  if (
    !Number.isInteger(day) ||
    !Number.isInteger(month) ||
    day < 1 ||
    day > 31 ||
    month < 1 ||
    month > 12
  ) {
    return null;
  }
  const mon = EN_MONTHS_SHORT[month - 1];
  const dayText = padDay ? dayStr : String(day);
  return yearStr ? `${dayText} ${mon} ${yearStr}` : `${dayText} ${mon}`;
}

export function convertNorwegianKrToEn(raw: string): string {
  const trimmed = raw.trim();
  const m = /^(-?)([\d\s\u00a0]+),(\d{2})\s*kr$/.exec(trimmed);
  if (!m) return raw;
  const [, sign = '', intRaw = '0', dec = '00'] = m;
  const digits = intRaw.replace(/[\s\u00a0]+/g, '');
  const grouped = digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return `${sign}NOK ${grouped}.${dec}`;
}

/** Shared Norwegian -> English dictionary for all common portal chrome & workflows. */
export const PORTAL_SHARED_EN_EXACT: TranslationDict = {
  // --- PortalShell chrome, navigation, banners, footer ---
  'Hopp til innhold': 'Skip to content',
  Ansatt: 'Employee',
  Hovedmeny: 'Main menu',
  'KI-assistent': 'AI assistant',
  Timelister: 'Timesheets',
  'Regnskap ↗': 'Accounting ↗',
  'Velg selskap': 'Select company',
  'Min konto og tilgang': 'My account & access',
  'Bytt tema': 'Switch theme',
  'Bytt til mørkt tema': 'Switch to dark theme',
  'Bytt til lyst tema': 'Switch to light theme',
  'Åpne meny': 'Open menu',
  'Logg ut': 'Sign out',
  'Du byttet selskap i en annen fane.': 'You switched companies in another tab.',
  'Last siden på nytt': 'Reload page',
  'Gi tilbakemelding': 'Send feedback',
  'Konto & tilgang': 'Account & access',
  Personvern: 'Privacy policy',
  Testforetak: 'Test company',
  'Prøv igjen': 'Try again',
  'Kunne ikke logge ut. Økten din kan fortsatt være aktiv på serveren. Prøv igjen.':
    'Could not sign out. Your session may still be active on the server. Please try again.',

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
  'Fylles ut automatisk fra siden du er på.': 'Filled in automatically from the current page.',
  'Send tilbakemelding': 'Send feedback',
  'Åpne tilbakemeldingssiden ↗': 'Open feedback page ↗',
  'Takk! Tilbakemeldingen er sendt.': 'Thank you! Your feedback has been sent.',
  'Ta vare på lenken under hvis du vil se svaret vårt eller trekke tilbakemeldingen tilbake. Vi vet ikke hvem du er, så vi kan ikke finne den igjen for deg.':
    'Save the link below if you want to check our reply or withdraw your feedback. We do not know who you are, so we cannot look it up for you.',
  'Vi har lagret e-postadressen din slik at vi kan svare deg direkte. Med lenken under kan du også følge status eller slette tilbakemeldingen når som helst.':
    'We saved your email address so we can reply directly. You can also use the link below to follow status or delete your feedback at any time.',
  'Kopier lenken': 'Copy link',
  'Send en til': 'Send another',
  'Skriv litt mer, minst 10 tegn, så vi forstår hva det gjelder.':
    'Please write a bit more, at least 10 characters, so we understand what this is about.',
  'Sender …': 'Sending …',
  'Vi fikk ikke sendt tilbakemeldingen. Prøv en gang til.':
    'Could not send feedback. Please try again.',
  'Lenken er kopiert.': 'Link copied.',

  // --- Canonical company roles & NoPortalAccess ---
  Eier: 'Owner',
  Administrator: 'Administrator',
  Regnskapsfører: 'Accountant',
  Medlem: 'Member',
  Leser: 'Viewer',
  Revisor: 'Auditor',
  'Salg og faktura': 'Sales & invoicing',
  'Tilbud og ordre': 'Quotes & orders',
  'Ansatt (kun timelister & ansattportal)': 'Employee (timesheets & employee portal only)',
  'Åpne Myntos ↗': 'Open Myntos ↗',

  // --- Shared UI nouns, actions & states ---
  Avspasering: 'Time off in lieu',
  Utkast: 'Draft',
  Godkjent: 'Approved',
  'Laster …': 'Loading …',
  Periode: 'Period',
  Dato: 'Date',
  Handling: 'Action',
  Navn: 'Name',
  Rolle: 'Role',
  Ingen: 'None',
  'Ingen selskaper knyttet til kontoen din ennå': 'No companies linked to your account yet',
  Fleksitidssaldo: 'Flexitime balance',
  Timer: 'Hours',
  'Lagrer …': 'Saving …',
  'Fra dato': 'From date',
  'Til dato': 'To date',
  'Sender inn …': 'Submitting …',
  Beskrivelse: 'Description',
  'Kunne ikke slette.': 'Could not delete.',
  'Bekreft sletting': 'Confirm delete',
  'Sletter …': 'Deleting …',
  'Velg en dato.': 'Choose a date.',
  kun: 'only',
  Avbryt: 'Cancel',
  'Trekk tilbake': 'Revoke',

  // --- Shared KI assistant chrome ---
  'KI er slått av for selskapet': 'AI is turned off for this company',
  'Mine samtaler': 'My conversations',
  '+ Ny': '+ New',
  'Selskapets ukekvote': 'Company weekly quota',
  'Ny samtale': 'New conversation',
  'Velg KI-nivå': 'Select AI level',
  Lite: 'Lite',
  Gratis: 'Free',
  'Oppsummer timene mine denne uken': 'Summarize my hours this week',
  'Ingen lagrede samtaler ennå.': 'No saved conversations yet.',
  'Slett samtale': 'Delete conversation',
  'Kunne ikke slette samtalen.': 'Could not delete conversation.',
  'Kunne ikke åpne samtalen.': 'Could not open conversation.',
  'Kunne ikke laste KI-assistenten.': 'Could not load AI assistant.',
  Registrert: 'Logged',
  'Bekreft og registrer timer': 'Confirm and log hours',
  'Registrerer …': 'Logging …',
  'Kunne ikke registrere timene.': 'Could not log the hours.',
  'Noe gikk galt under svaret.': 'Something went wrong while generating the reply.',
  'KI svarte ikke akkurat nå.': 'AI did not respond right now.',
  'Svaret ble avbrutt før det ble ferdig. Prøv igjen.':
    'The reply was interrupted before it finished. Please try again.',
  Tankeprosess: 'Thought process',
  'Ugyldig samtale-ID.': 'Invalid conversation ID.',

  // --- Shared Konto & agent keys ---
  'E-post': 'Email',
  'Aktivt selskap': 'Active company',
  'Passord, passnøkler og tofaktor-innstillinger administreres på':
    'Password, passkeys, and two-factor settings are managed at',
  Språk: 'Language',
  'Velg hvilket språk Myntos skal bruke i grensesnittet, e-poster, feilmeldinger og KI-chat. Valget lagres på kontoen din og følger deg på tvers av enheter og portaler.':
    'Choose which language Myntos uses for the interface, emails, error messages, and AI chat. Your choice is saved to your account and follows you across devices and portals.',
  'Språk i Myntos': 'Language in Myntos',
  'Språkinnstillingen er lagret.': 'Language preference saved.',
  'Mine KI-agent- og MCP-nøkler': 'My AI agent & MCP keys',
  'Navn (f.eks. Min Claude MCP)': 'Name (e.g. My Claude MCP)',
  'Navn på nøkkel': 'Key name',
  'Opprett nøkkel': 'Create key',
  'Lagre tilkoblingsnøkkelen nå (vises bare en gang):':
    'Save the connection key now (shown only once):',
  'Kopier nøkkel': 'Copy key',
  'Skjul nøkkel': 'Hide key',
  'Tilkoblingsnøkkelen er kopiert til utklippstavlen.': 'Connection key copied to clipboard.',
  'Kunne ikke kopiere automatisk. Merk nøkkelen og kopier den manuelt.':
    'Could not copy automatically. Select the key and copy it manually.',
  'Du har ingen aktive agentnøkler for dette selskapet.':
    'You have no active agent keys for this company.',
  Tilganger: 'Permissions',
  Opprettet: 'Created',
  'Agentnøkkelen ble trukket tilbake.': 'The agent key was revoked.',
  'Kunne ikke opprette nøkkel.': 'Could not create key.',
  'Kunne ikke trekke tilbake nøkkelen.': 'Could not revoke the key.',
  'Kunne ikke hente agentnøkler.': 'Could not load agent keys.',
  'Oppgi et navn på nøkkelen.': 'Enter a name for the key.',
  'Viktig om personvern for eksterne KI-modeller':
    'Important privacy notice for external AI models',
  'De fleste KI-selskaper lagrer og trener på data du deler med dem, noe som kan gjøre opplysningene til offentlig kunnskap.':
    'Most AI companies save and train on data you share with them, which can make that information public knowledge.',
  'Våre egne innebygde KI-modeller lagrer eller trener aldri på dataene dine, men vi kan ikke love det samme for eksterne modeller du inviterer selv. Bruk skjer på eget ansvar.':
    'Our own built-in AI models never save or train on your data, but we cannot promise the same for external models you invite yourself. Use at your own risk.',
  'Greit, avbryt': 'Okay, cancel',
  Fortsett: 'Continue',
  'Fortsett og ikke vis igjen': "Continue and don't show again",

  // --- Shared Login & OAuth / TOTP ---
  'E-postadresse': 'Email address',
  Passord: 'Password',
  'Glemt passordet?': 'Forgot password?',
  'Skriv inn engangskoden fra autentiseringsappen din, eller en av gjenopprettingskodene.':
    'Enter the one-time code from your authenticator app, or one of your recovery codes.',
  'Vi har sendt en 6-sifret engangskode til e-postadressen din. Koden er gyldig i 10 minutter (sjekk søppelpost hvis den ikke dukker opp).':
    'We have sent a 6-digit one-time code to your email address. The code is valid for 10 minutes (check your spam folder if it does not arrive).',
  'Engangskode fra e-post': 'One-time code from email',
  'Engangskode eller gjenopprettingskode': 'One-time code or recovery code',
  'Tilbake til innlogging': 'Back to sign in',
  'Logg inn': 'Sign in',
  Engangskode: 'One-time code',
  'Bekreft kode': 'Verify code',
  'Innlogging feilet.': 'Sign-in failed.',
  'Innloggingen feilet. Prøv en gang til.': 'Sign-in failed. Please try again.',
  'Ugyldig kode.': 'Invalid code.',
  'Bekrefter …': 'Verifying …',
  'Logger inn …': 'Signing in …',
  'Logger ut …': 'Signing out …',
  'Du er allerede logget inn som': 'You are already signed in as',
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

  // --- Shared Invitation & 404 ---
  'Sjekker invitasjonen …': 'Checking invitation …',
  'Denne lenken virker ikke lenger': 'This link is no longer valid',
  'Gå til innlogging': 'Go to sign in',
  Velkommen: 'Welcome',
  Selskap: 'Company',
  'Sendt til': 'Sent to',
  'Gyldig til': 'Valid until',
  'Godta invitasjonen': 'Accept invitation',
  'Godtar …': 'Accepting …',
  'Kunne ikke godta invitasjonen.': 'Could not accept the invitation.',
  'Logg ut og bytt konto': 'Sign out and switch account',
  'Opprett konto og godta': 'Create account and accept',
  'Fullt navn': 'Full name',
  'Velg passord': 'Choose a password',
  'Opprett konto og bli med': 'Create account and join',
  'Oppretter konto …': 'Creating account …',
  'Jeg har allerede en Myntos-konto. Logg inn': 'I already have a Myntos account. Sign in',
  'Kunne ikke opprette konto.': 'Could not create account.',
  'Invitasjonslenken mangler en kode. Be den som inviterte deg sende en ny lenke.':
    'The invitation link is missing a token. Ask the person who invited you to send a new link.',
  'Invitasjonen er utløpt, allerede brukt eller ugyldig.':
    'The invitation has expired, has already been used, or is invalid.',
  'Fant ikke siden': 'Page not found',
  '404: Fant ikke siden': '404: Page not found',

  // --- Shared API & tenant isolation ---
  'Fikk ikke kontakt med serveren.': 'Could not reach the server.',
  'Noe gikk galt hos oss. Prøv igjen om litt.':
    'Something went wrong on our end. Please try again in a moment.',
  'Uventet svar fra serveren. Prøv igjen om litt.':
    'Unexpected server response. Please try again.',
  'Uventet filtype fra serveren.': 'Unexpected file type from server.',
  'Ugyldig API-sti.': 'Invalid API path.',
  'Vi stoppet visningen: svaret fra serveren gjaldt et annet selskap.':
    'We stopped displaying this data: the server response belonged to a different company.',
  'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.':
    'We blocked a request for a different company than the one you are viewing. Please reload the page.',
};
