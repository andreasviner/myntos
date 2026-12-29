/**
 * English translations for authentication, registration, invitation, account
 * security (2FA / passkeys / BankID / sessions / erasure), and OAuth consent pages:
 * `/logg-inn/`, `/registrer/`, `/glemt-passord/`, `/nytt-passord/`, `/bekreft-epost/`,
 * `/frigjor-epost/`, `/bytt-til-epost/`, `/fullfor-registrering/`, `/invitasjon/`,
 * `/konto/`, `/oauth-godkjenn/`.
 */

import type { PatternRule, TranslationBundle } from '../../types';
import { nbDateToEn } from '../helpers';

const ROLE_ACTION_EN: Readonly<Record<string, string>> = {
  'føre egne timer og bruke ansattportalen': 'log your own hours and use the employee portal',
  'lage fakturaer og tilbud': 'create invoices and quotes',
  'lage tilbud og ordrebekreftelser': 'create quotes and order confirmations',
  'se og gjennomgå regnskapet': 'view and review the books',
  'se regnskapet': 'view the books',
  'administrere og føre regnskapet': 'manage and keep the books',
  'føre regnskapet': 'keep the books',
};

function ownLookup(dict: Readonly<Record<string, string>>, key: string): string | undefined {
  return Object.hasOwn(dict, key) ? dict[key] : undefined;
}

const PATTERNS: readonly PatternRule[] = [
  // Provider buttons on /registrer/ ("Registrer med Google", etc.)
  {
    pattern: /^Registrer med (.+)$/,
    replace: 'Sign up with $1',
  },
  // Re-authentication links on /konto/
  {
    pattern: /^Logg inn på nytt med (.+)$/,
    replace: 'Sign in again with $1',
  },
  // Password length hint & validation messages
  {
    pattern: /^Minst (\d+) tegn\. Lengde teller mer enn krøllete tegn\.$/,
    replace: 'At least $1 characters. Length matters more than complex characters.',
  },
  {
    pattern: /^Minst (\d+) tegn$/,
    replace: 'At least $1 characters',
  },
  {
    pattern: /^Passordet må (?:ha|være) minst (\d+) tegn\.?$/,
    replace: 'Password must be at least $1 characters long.',
  },
  // BankID signup greeting on /fullfor-registrering/
  {
    pattern: /^(.+) bekreftet at du er (.+)\. Hvilken e-postadresse skal kontoen ha\?$/,
    replace: '$1 confirmed you are $2. Which email address should this account use?',
  },
  // Invitations on /invitasjon/
  {
    pattern:
      /^Du er invitert til å (føre egne timer og bruke ansattportalen|lage fakturaer og tilbud|lage tilbud og ordrebekreftelser|se og gjennomgå regnskapet|se regnskapet|administrere og føre regnskapet|føre regnskapet) for (.+)$/,
    replace: (_m, action, company) =>
      `You are invited to ${ownLookup(ROLE_ACTION_EN, action) ?? action} for ${company}`,
  },
  {
    pattern:
      /^(.+) har invitert deg til å (føre egne timer og bruke ansattportalen|lage fakturaer og tilbud|lage tilbud og ordrebekreftelser|se og gjennomgå regnskapet|se regnskapet|administrere og føre regnskapet|føre regnskapet) for (.+)$/,
    replace: (_m, who, action, company) =>
      `${who} invited you to ${ownLookup(ROLE_ACTION_EN, action) ?? action} for ${company}`,
  },
  {
    pattern:
      /^Du er logget inn som (.+)\. Invitasjonen gjelder (.+), så logg ut og inn igjen med den adressen\.$/,
    replace:
      'You are signed in as $1. This invitation is for $2, so sign out and sign back in with that address.',
  },
  {
    pattern: /^Du har nå tilgang til (.+)\.$/,
    replace: 'You now have access to $1.',
  },
  // Account identity rows on /konto/ (most specific first)
  {
    pattern: /^Koblet til (.+?), sist brukt (.+?)\. Den eneste måten inn på kontoen\.$/,
    replace: (_m, linked, used) =>
      `Connected ${nbDateToEn(linked)}, last used ${nbDateToEn(used)}. The only way to sign in to this account.`,
  },
  {
    pattern: /^Koblet til (.+?), ikke brukt ennå\. Den eneste måten inn på kontoen\.$/,
    replace: (_m, linked) =>
      `Connected ${nbDateToEn(linked)}, not used yet. The only way to sign in to this account.`,
  },
  {
    pattern: /^Koblet til (.+?), sist brukt (.+?)\. Den eneste måten inn, så den kan ikke fjernes\.$/,
    replace: (_m, linked, used) =>
      `Connected ${nbDateToEn(linked)}, last used ${nbDateToEn(used)}. The only sign-in method, so it cannot be removed.`,
  },
  {
    pattern: /^Koblet til (.+?), ikke brukt ennå\. Den eneste måten inn, så den kan ikke fjernes\.$/,
    replace: (_m, linked) =>
      `Connected ${nbDateToEn(linked)}, not used yet. The only sign-in method, so it cannot be removed.`,
  },
  {
    pattern: /^Koblet til (.+?), sist brukt (.+)$/,
    replace: (_m, linked, used) =>
      `Connected ${nbDateToEn(linked)}, last used ${nbDateToEn(used)}`,
  },
  {
    pattern: /^Koblet til (.+?), ikke brukt ennå$/,
    replace: (_m, linked) => `Connected ${nbDateToEn(linked)}, not used yet`,
  },
  {
    pattern: /^Innlogging med (.+) er fjernet\.$/,
    replace: 'Sign-in with $1 has been removed.',
  },
  {
    pattern:
      /^Lenken er sendt til (.+)\. Den virker i en halvtime\. Til du har valgt passord med den, logger du inn med BankID som før\.$/,
    replace:
      'The link has been sent to $1. It is valid for 30 minutes. Until you set a password using the link, continue signing in with BankID as before.',
  },
  {
    pattern: /^E-postadressen er lagret\. Vi har sendt en bekreftelseslenke til (.+)\.$/,
    replace: 'Email address saved. We have sent a confirmation link to $1.',
  },
  // TOTP summary on /konto/
  {
    pattern:
      /^Tofaktorautentisering er slått på(?: \(siden (.+?)\))?\. Du har (\d+) ubrukte? gjenopprettingskoder? igjen\.$/,
    replace: (_m, since, count) =>
      `Two-factor authentication is enabled${since ? ` (since ${nbDateToEn(since)})` : ''}. You have ${count} unused recovery ${count === '1' ? 'code' : 'codes'} remaining.`,
  },
  // Active sessions on /konto/
  {
    pattern: /^Logget inn (.+?), sist brukt (.+)$/,
    replace: (_m, created, lastSeen) =>
      `Signed in ${nbDateToEn(created)}, last used ${nbDateToEn(lastSeen)}`,
  },
  {
    pattern: /^Logget inn (.+?) · Sist aktiv (.+)$/,
    replace: (_m, created, lastActive) =>
      `Signed in ${nbDateToEn(created)} · Last active ${nbDateToEn(lastActive)}`,
  },
  {
    pattern: /^(Chrome|Safari|Firefox|Edge|Opera|Brave|Vivaldi|Mobilnettleser|Nettleser) på (.+)$/,
    replace: (_m, browser, os) => {
      const enBrowser =
        browser === 'Mobilnettleser'
          ? 'Mobile browser'
          : browser === 'Nettleser'
            ? 'Browser'
            : browser;
      return `${enBrowser} on ${os}`;
    },
  },
  // Biometric mobile devices on /konto/
  {
    pattern: /^Aktivert (.+?), sist brukt (.+)$/,
    replace: (_m, created, used) =>
      `Enabled ${nbDateToEn(created)}, last used ${nbDateToEn(used)}`,
  },
  {
    pattern: /^Aktivert (.+?), ikke brukt ennå$/,
    replace: (_m, created) => `Enabled ${nbDateToEn(created)}, not used yet`,
  },
  {
    pattern: /^«(.+)» er fjernet\.$/,
    replace: '"$1" has been removed.',
  },
  // Passkeys on /konto/ (with last used before without)
  {
    pattern: /^(.+?) · Lagt til (.+?) · Sist brukt (.+)$/,
    replace: (_m, alg, created, used) =>
      `${alg} · Added ${nbDateToEn(created)} · Last used ${nbDateToEn(used)}`,
  },
  {
    pattern: /^(.+?) · Lagt til (.+)$/,
    replace: (_m, alg, created) => `${alg} · Added ${nbDateToEn(created)}`,
  },
  {
    pattern: /^Passnøkkelen «(.+)» er fjernet\.$/,
    replace: 'Passkey "$1" has been removed.',
  },
  {
    pattern: /^Passnøkkelen «(.+)» er registrert og klar til bruk\.$/,
    replace: 'Passkey "$1" has been registered and is ready to use.',
  },
  // Deleted / closed companies on /konto/
  {
    pattern: /^Org\.nr\. (.+?)\. Slettet (.+?), oppbevares til (.+)\.$/,
    replace: (_m, orgnr, closedAt, retainUntil) =>
      `Org. no. ${orgnr}. Deleted ${nbDateToEn(closedAt)}, retained until ${nbDateToEn(retainUntil)}.`,
  },
  {
    pattern: /^Privatperson \(uten org\.nr\.\)\. Slettet (.+?), oppbevares til (.+)\.$/,
    replace: (_m, closedAt, retainUntil) =>
      `Private individual (no org. no.). Deleted ${nbDateToEn(closedAt)}, retained until ${nbDateToEn(retainUntil)}.`,
  },
  {
    pattern: /^Slettes for godt (.+)$/,
    replace: (_m, when) => `Permanently deleted ${nbDateToEn(when)}`,
  },
  // OAuth company selector option for private individuals (with or without API disabled)
  {
    pattern: /^(.+) \(Privatperson\)( – API avslått)?$/,
    replace: (_m, name, disabled) =>
      `${name} (Private individual)${disabled ? ' – API disabled' : ''}`,
  },
  // OAuth company selector option with API disabled
  {
    pattern: /^(.+) – API avslått$/,
    replace: '$1 – API disabled',
  },
  {
    pattern: /^Vi fikk ikke startet kobling til (.+)\.$/,
    replace: 'Could not start linking to $1.',
  },
  {
    pattern: /^Du logger inn med (.+)\.$/,
    replace: (_m, methods) => {
      const translated = methods
        .replace(/\be-post og passord\b/g, 'email and password')
        .replace(/\b eller \b/g, ' or ')
        .replace(/\b og \b/g, ' and ');
      return `You sign in with ${translated}.`;
    },
  },
  {
    pattern: /^Bekreft identiteten din for å koble (.+) til Myntos-kontoen\.$/,
    replace: 'Verify your identity to link $1 to your Myntos account.',
  },
];

const bundle: TranslationBundle = {
  exact: {
    // --- /bekreft-epost/ ---
    'Ugyldig OAuth-klient eller uregistrert tilbakekoblingsadresse.':
      'Invalid OAuth client or unregistered callback URL.',
    'Du logger inn med BankID.': 'You sign in with BankID.',
    'Kontoen har ingen innlogging.': 'This account has no sign-in method.',
    'Bekreft e-post | Myntos': 'Confirm email | Myntos',
    'Bekrefter adressen …': 'Confirming address …',
    'Adressen er bekreftet': 'Address confirmed',
    'Takk. Nå vet vi at e-post til deg kommer fram.':
      'Thank you. We now know that emails to you get through.',
    'Til Myntos': 'Go to Myntos',
    'Denne lenken virker ikke lenger': 'This link no longer works',
    'Den kan være brukt allerede, for gammel, eller erstattet av en nyere. Er du logget inn, kan du be om en ny fra forsiden.':
      'It may have already been used, expired, or been replaced by a newer one. If you are signed in, you can request a new link from the home page.',
    'Vi fikk ikke bekreftet adressen. Prøv å laste siden på nytt.':
      'We could not confirm the address. Try reloading the page.',

    // --- /frigjor-epost/ ---
    'Frigjør e-postadresse | Myntos': 'Release email address | Myntos',
    'Frigjør e-postadressen': 'Release email address',
    'Frigjør e-postadressen …': 'Releasing email address …',
    'E-postadressen er frigjort': 'Email address released',
    'Noen oppga e-postadressen din da de registrerte seg med BankID, uten å bekrefte den.':
      'Someone entered your email address when registering with BankID, without confirming it.',
    'Når du trykker på knappen under, løsnes e-postadressen din fra den ubekreftede kontoen, slik at du kan opprette din egen konto i Myntos.':
      'When you press the button below, your email address is detached from the unconfirmed account so you can create your own Myntos account.',
    'Dette gir ingen tilgang til den andre kontoen og sletter ingen data der. Var det ikke du som ba om denne lenken, kan du lukke siden uten å gjøre noe.':
      'This grants no access to the other account and does not delete any of its data. If you did not request this link, you can close this page without doing anything.',
    'E-postadressen din er løsnet fra den ubekreftede kontoen. Nå kan du opprette din egen konto i Myntos.':
      'Your email address has been detached from the unconfirmed account. You can now create your own Myntos account.',
    'Denne lenken virker ikke lenger. Den kan være brukt allerede, for gammel, eller så er e-postadressen allerede bekreftet.':
      'This link no longer works. It may have already been used, expired, or the email address may already be confirmed.',
    'Be om ny lenke': 'Request a new link',
    'Vi fikk ikke frigjort e-postadressen. Prøv en gang til.':
      'We could not release the email address. Please try again.',

    // --- /bytt-til-epost/ ---
    'Bytt til e-post | Myntos': 'Switch to email | Myntos',
    'Bytt til innlogging med e-post': 'Switch to email sign-in',
    'Når du har valgt passord, slutter innlogging med BankID å virke for kontoen, og alle som er logget inn på den, blir logget ut.':
      'Once you choose a password, BankID sign-in will stop working for this account, and everyone signed in to it will be signed out.',
    'Nytt passord': 'New password',
    'Lengde teller mer enn krøllete tegn.': 'Length matters more than complex characters.',
    'Velg passord og bytt': 'Set password and switch',
    'Byttet er gjort. Kontoen logger inn med e-postadressen din og passordet du nettopp valgte, og ikke lenger med BankID.':
      'Switch complete. This account now signs in with your email address and the password you just chose, and no longer with BankID.',
    'Denne lenken virker ikke lenger. Den kan være brukt, for gammel, eller erstattet av en nyere. Kontoen logger fortsatt inn med BankID, og du kan be om en ny lenke under «Din konto».':
      'This link no longer works. It may have been used, expired, or been replaced by a newer one. Your account still signs in with BankID, and you can request a new link under "Your account".',
    'Til Din konto': 'Go to Your account',
    'Lenken virker ikke lenger': 'Link no longer works',
    'Byttet til innlogging med e-post': 'Switched to email sign-in',
    'Vi fikk ikke lagret passordet. Prøv en gang til.':
      'We could not save the password. Please try again.',

    // --- /fullfor-registrering/ ---
    'Fullfør registreringen | Myntos': 'Complete registration | Myntos',
    'Fullfør registreringen': 'Complete registration',
    'Henter registreringen …': 'Loading registration …',
    'Vi sender en lenke hit for å bekrefte at adressen er din. BankID gir oss ingen adresse.':
      'We will send a link here to confirm the address is yours. BankID does not provide an email address.',
    'Kontoen logger bare inn med BankID, ikke med passord, Google eller Microsoft. Vil du heller bruke e-post og passord senere, kan du bytte under «Din konto».':
      'This account signs in only with BankID, not with a password, Google, or Microsoft. If you prefer email and password later, you can switch under "Your account".',
    'Er det din konto?': 'Is this your account?',
    'som vanlig, og bytt til BankID under «Din konto». Da blir BankID den eneste måten du logger inn på den. Eller skriv inn en annen adresse.':
      'as usual, and switch to BankID under "Your account". BankID will then become the only way to sign in to it. Or enter a different address.',
    'Denne registreringen er utløpt eller allerede fullført. Start på nytt med BankID.':
      'This registration has expired or has already been completed. Start over with BankID.',
    'Til registreringen': 'Back to registration',
    'Ved å opprette en konto godtar du': 'By creating an account, you agree to the',
    'Registreringen kan ikke fullføres herfra.': 'Registration cannot be completed from here.',
    'Skriv inn e-postadressen kontoen skal ha.': 'Enter the email address for this account.',
    'Vi fikk ikke hentet registreringen. Last siden på nytt.':
      'We could not load the registration. Please reload the page.',
    'Vi fikk ikke opprettet kontoen. Prøv en gang til.':
      'We could not create the account. Please try again.',

    // --- /glemt-passord/ ---
    'Glemt passord | Myntos': 'Forgot password | Myntos',
    'Glemt passordet?': 'Forgot your password?',
    'Skriv e-postadressen du logger inn med, så sender vi en lenke.':
      'Enter the email address you sign in with, and we will send you a reset link.',
    'Send lenke': 'Send link',
    'Logger du inn med BankID, har kontoen ikke passord. Da får du en e-post om det i stedet, og logger inn med BankID som før.':
      'If you sign in with BankID, your account does not have a password. You will receive an email confirming this instead, and you can continue signing in with BankID as before.',
    Har: 'If',
    'en konto hos Myntos, er e-posten på vei. Lenken i den virker i en halvtime.':
      'has a Myntos account, the email is on its way. The link inside is valid for 30 minutes.',
    'Ser du ingenting etter noen minutter, sjekk søppelpost, og at adressen er den du registrerte deg med.':
      'If nothing arrives after a few minutes, check your spam folder and make sure you entered the address you registered with.',
    'Tilbake til innlogging': 'Back to sign in',
    'Sjekk innboksen din': 'Check your inbox',
    'Skriv e-postadressen du logger inn med.': 'Enter the email address you sign in with.',
    'Fullfør sikkerhetskontrollen før du sender forespørselen.':
      'Complete the security check before submitting your request.',
    'Denne installasjonen av Myntos sender ikke e-post, så passordet kan ikke tilbakestilles herfra. Kontakt den som drifter den.':
      'This Myntos installation does not send email, so passwords cannot be reset here. Contact your administrator.',
    'Vi fikk ikke sendt forespørselen. Prøv en gang til.':
      'We could not send the request. Please try again.',

    // --- /invitasjon/ ---
    'Invitasjon | Myntos': 'Invitation | Myntos',
    'Henter invitasjonen …': 'Loading invitation …',
    Invitasjon: 'Invitation',
    'Velkommen til Myntos': 'Welcome to Myntos',
    'Rollen din': 'Your role',
    'Sendt til': 'Sent to',
    'Gjelder til': 'Valid until',
    'Jeg har konto': 'I already have an account',
    'Bruk e-postadressen invitasjonen ble sendt til. Vi tar deg tilbake hit automatisk.':
      'Use the email address this invitation was sent to. We will bring you right back here automatically.',
    'Hva er Myntos?': 'What is Myntos?',
    'Et norsk regnskapsprogram: bilag, fakturaer, kontantstrøm og mva, med reglene og ordene som gjelder her. Vi henter det vi kan fra Enhetsregisteret og Altinn i stedet for å be deg skrive det inn.':
      'A Norwegian accounting platform: vouchers, invoices, cash flow, and VAT, built for Norwegian rules and terminology. We pull what we can from Enhetsregisteret and Altinn instead of asking you to type it in.',
    'Du får bare dette ene regnskapet.': 'You only get access to this one company.',
    'Har den som inviterte deg flere selskaper, ser du ingenting av dem, og invitasjonen gjelder bare adressen den ble sendt til.':
      'If the person who invited you has other companies, you will not see any of them, and the invitation only works for the address it was sent to.',
    'Du får bare det rollen din gir.': 'You only get what your role permits.',
    'En leser eller revisor kan ikke endre noe, og du kan når som helst gå ut igjen.':
      'A viewer or auditor cannot change anything, and you can leave at any time.',
    'Du kan lese kildekoden.': 'You can read the source code.',
    'Se hva programmet gjør med tallene dine, og':
      'See what the program does with your numbers, and the',
    'sier hva vi lagrer.': 'explains what we store.',
    'Lenken er ufullstendig': 'Incomplete link',
    'Lenken mangler invitasjonskoden. Be den som inviterte deg om å sende invitasjonen på nytt.':
      'The link is missing the invitation code. Ask the person who invited you to send the invitation again.',
    'Invitasjonen er brukt opp, trukket tilbake eller utløpt. Be den som inviterte deg om å sende en ny.':
      'This invitation has already been used, revoked, or expired. Ask the person who invited you to send a new one.',
    'Invitasjonen kunne ikke brukes. Be avsenderen sende en ny.':
      'The invitation could not be used. Ask the sender to send a new one.',
    'Vi fikk ikke kontakt med Myntos akkurat nå. Prøv igjen om litt.':
      'We could not reach Myntos right now. Please try again in a moment.',
    'Myntos er et norsk regnskapsprogram. Slik får du tilgang til dette regnskapet.':
      'Myntos is a Norwegian accounting platform. Here is how to get access to these books.',
    'Slik får du tilgang til fakturaer, tilbud, kunder og produkter.':
      'Here is how to get access to invoices, quotes, customers, and products.',
    'Slik får du tilgang til tilbud, ordrebekreftelser, kunder og produkter.':
      'Here is how to get access to quotes, order confirmations, customers, and products.',
    'Gir deg tilgang til Timelister og Ansattportalen …':
      'Granting you access to Timesheets and the Employee Portal …',
    'Gir deg tilgang til salg og faktura …': 'Granting you access to sales & invoicing …',
    'Gir deg tilgang til tilbud og ordrebekreftelser …':
      'Granting you access to quotes and order confirmations …',
    'Gir deg tilgang til regnskapet …': 'Granting you access to the books …',
    'Sender deg til oversikten …': 'Taking you to the overview …',
    'Sender deg til faktura …': 'Taking you to invoices …',
    'Sender deg til tilbud og ordrebekreftelser …': 'Taking you to quotes and order confirmations …',
    'Sender deg til timelister.myntos.no …': 'Taking you to timelister.myntos.no …',
    'Til oversikten': 'Go to overview',
    'Bytt konto': 'Switch account',
    'administrere og føre regnskapet': 'manage and keep the books',
    'føre egne timer og bruke ansattportalen': 'log your own hours and use the employee portal',
    'lage fakturaer og tilbud': 'create invoices and quotes',
    'lage tilbud og ordrebekreftelser': 'create quotes and order confirmations',
    'føre regnskapet': 'keep the books',
    'se og gjennomgå regnskapet': 'view and review the books',
    'se regnskapet': 'view the books',
    'så logg ut og inn igjen med den adressen.': 'so sign out and sign back in with that address.',
    'Ansatt: du kan føre egne timer på timelister.myntos.no og bruke ansatt.myntos.no, uten innsyn i selskapets regnskap eller kollegers lønn':
      'Employee: you can log your own hours on timelister.myntos.no and use ansatt.myntos.no, without access to company accounts or colleagues’ payroll',
    'Tilbud og ordre: du kan lage og sende tilbud og ordrebekreftelser, administrere kunder og se produktregisteret, uten innsyn i regnskap eller faktura':
      'Quotes & orders: you can create and send quotes and order confirmations, manage customers, and view the product catalogue, without access to accounting or invoicing',
    'Salg og faktura: du kan lage og sende fakturaer, kreditnotaer, purringer, faste fakturaer, tilbud og ordrebekreftelser, samt administrere kunder og produkter, uten innsyn i regnskapet':
      'Sales & invoicing: you can create and send invoices, credit notes, reminders, recurring invoices, quotes, and order confirmations, and manage customers and products, without access to the rest of the books',
    'Regnskapsfører: full regnskapstilgang inkludert kontoplan og årsavslutning, uten å styre selskapsinnstillinger eller medlemmer':
      'External accountant: full bookkeeping access including the chart of accounts and year-end closing, without managing company settings or members',
    'Revisor: du kan gjennomgå regnskapet (inkl. lønn og sykefravær), eksportere SAF-T og lese hendelsesloggen, men ikke endre noe':
      'Auditor: you can review the books (incl. payroll and sick leave), export SAF-T, and read the event log, without making changes',
    'Leser: du ser regnskapet, inkludert lønn og sykefravær, men kan ikke endre noe':
      'Viewer: you can view the books, including payroll and sick leave, without making changes',
    'Medlem: du kan føre bilag og lage fakturaer':
      'Member: you can record vouchers and create invoices',
    'Administrator: du kan også styre selskaper og medlemmer':
      'Administrator: you can also manage companies and members',
    'Eier: du kan alt, også abonnementet': 'Owner: full access, including the subscription',

    // --- /konto/ ---
    'Din konto | Myntos': 'Your account | Myntos',
    'Ingen bekreftet e-postadresse': 'No confirmed email address',
    'Ingen bekreftet e-postadresse.': 'No confirmed email address.',
    'Adressen som ble oppgitt ved registrering er frigjort fordi den ikke var bekreftet. Legg inn din egen e-postadresse under for å motta varsler og invitasjoner.':
      'The address entered at registration has been released because it was not confirmed. Enter your own email address below to receive notifications and invitations.',
    'E-postadressen': 'The email address',
    'er ikke bekreftet ennå. Skrev du feil adresse ved registrering, kan du endre den under.':
      'is not confirmed yet. If you typed the wrong address at registration, you can change it below.',
    'er ikke bekreftet ennå.': 'is not confirmed yet.',
    'Send bekreftelse på nytt': 'Resend confirmation',
    'Vi sender en bekreftelseslenke til adressen du lagrer.':
      'We will send a confirmation link to the address you save.',
    'Lagre e-postadresse': 'Save email address',
    'Legg inn en gyldig e-postadresse under «E-postadresse» over før du kan bytte til innlogging med e-post.':
      'Enter a valid email address under "Email address" above before you can switch to email sign-in.',
    'Ny bekreftelseslenke er sendt. Den forrige lenken virker ikke lenger.':
      'A new confirmation link has been sent. The previous link no longer works.',
    'Vi fikk ikke sendt e-posten.': 'We could not send the email.',
    'Skriv inn en e-postadresse.': 'Enter an email address.',
    'E-postadressen er lagret.': 'Email address saved.',
    'Vi fikk ikke lagret e-postadressen.': 'We could not save the email address.',
    'Seksjoner for din konto': 'Account sections',
    'Sikkerhet og innlogging': 'Security & sign-in',
    'Enheter og økter': 'Devices & sessions',
    'Konto og sletting': 'Account & deletion',
    'Slik logger du inn': 'How you sign in',
    'En innlogging du kobler til her, gjelder kontoen du er logget inn på nå, og bare den.':
      'Any sign-in method you connect here applies only to the account you are currently signed in to.',
    'Når du kobler til BankID, kan du bare logge inn med BankID.':
      'When you connect BankID, you can only sign in with BankID.',
    'Passordet ditt og innlogging med Google eller Microsoft slutter å virke.':
      'Your password and Google or Microsoft sign-in will stop working.',
    'Du blir også logget ut på alle andre enheter. Vil du tilbake senere, kan du bytte til e-post og passord her.':
      'You will also be signed out on all other devices. If you want to switch back later, you can switch to email and password here.',
    'For å vise at det er du som bytter, og ikke bare nettleseren din.':
      'To verify it is really you making the change, not just your browser.',
    'Jeg forstår at jeg bare kan logge inn med BankID etterpå.':
      'I understand that I will only be able to sign in with BankID afterwards.',
    'Fortsett til BankID': 'Continue to BankID',
    'Denne installasjonen sender ikke e-post, så kontoen kan ikke bytte fra BankID herfra.':
      'This installation does not send email, so this account cannot switch away from BankID here.',
    'Når du bytter til e-post, slutter innlogging med BankID å virke for denne kontoen.':
      'When you switch to email, BankID sign-in will stop working for this account.',
    'Vi sender en lenke til': 'We will send a link to',
    '. Byttet skjer først når du har valgt passord med lenken, og da blir alle som er logget inn på kontoen, logget ut. Til da logger du inn med BankID som før.':
      '. The switch only takes effect once you set a password using the link, at which point everyone signed in to the account will be signed out. Until then, sign in with BankID as before.',
    'Jeg forstår at BankID slutter å virke for kontoen når jeg har valgt passord.':
      'I understand that BankID will stop working for this account once I set a password.',
    'Send lenken': 'Send link',
    'Språkinnstillingen er lagret.': 'Language preference saved.',
    'Bokføring i Innboks': 'Booking in Inbox',
    'Som standard velger du fra en forenklet kategoriliste når du bokfører under Innboks. Slår du på dette, velger du i stedet kontonummer direkte fra kontoplanen. Valget følger kontoen din på tvers av selskaper og kan også byttes rett i skjemaet under Innboks.':
      'By default, you choose from a simplified category list when booking under Inbox. Turning this on lets you pick an account number directly from the chart of accounts instead. The preference follows your account across companies and can also be switched inline under Inbox.',
    'Velg kontonummer direkte når jeg bokfører i Innboks':
      'Pick account numbers directly when booking in Inbox',
    'Tofaktorautentisering (2FA)': 'Two-factor authentication (2FA)',
    'Henter tofaktorstatus …': 'Loading two-factor status …',
    'Kontoen logger inn med BankID, som allerede krever tofaktorinnlogging. Tofaktorautentisering med engangskode gjelder bare kontoer med passord.':
      'This account signs in with BankID, which already requires two-factor authentication. Authenticator-app 2FA applies only to password accounts.',
    'Tofaktorautentisering i Myntos gjelder kontoer med passord. Når du logger inn med Google eller Microsoft, bruker du tofaktorautentisering hos dem.':
      'Two-factor authentication in Myntos applies to password accounts. When you sign in with Google or Microsoft, you use their two-factor authentication.',
    'Tofaktorautentisering er ikke slått på i denne installasjonen.':
      'Two-factor authentication is not enabled on this installation.',
    'Beskytt innlogging med e-post og passord med en sekssifret engangskode fra en autentiseringsapp (for eksempel Google Authenticator, 1Password, Bitwarden eller Apple Passord).':
      'Protect email and password sign-in with a 6-digit one-time code from an authenticator app (such as Google Authenticator, 1Password, Bitwarden, or Apple Passwords).',
    'Sett opp tofaktorautentisering': 'Set up two-factor authentication',
    'For å vise at det er du som slår på tofaktorautentisering.':
      'To verify it is really you enabling two-factor authentication.',
    'Skann QR-koden med autentiseringsappen din, eller legg inn nøkkelen manuelt. Skriv deretter inn den sekssifrede koden appen viser.':
      'Scan the QR code with your authenticator app, or enter the key manually. Then enter the 6-digit code shown in the app.',
    'Manuell nøkkel (Base32)': 'Manual key (Base32)',
    'Kopier nøkkel': 'Copy key',
    'Engangskode fra appen': 'One-time code from app',
    'Bekreft kobling': 'Confirm connection',
    'Engangskode (2FA)': 'One-time code (2FA)',
    '6 siffer': '6 digits',
    'Engangskode fra appen eller gjenopprettingskode':
      'One-time code from app or recovery code',
    '6 siffer eller gjenopprettingskode': '6 digits or recovery code',
    'Bekreft passordet ditt': 'Confirm your password',
    'Bekreft og slå på': 'Confirm and enable',
    'Lagre disse åtte gjenopprettingskodene nå.': 'Save these eight recovery codes now.',
    'De vises bare denne gangen. Hver kode kan brukes en gang hvis du mister tilgangen til autentiseringsappen.':
      'They are only shown once. Each code can be used once if you lose access to your authenticator app.',
    'Kopier kodene': 'Copy codes',
    'Last ned som tekstfil': 'Download as text file',
    'Jeg har lagret kodene': 'I have saved the codes',
    'Ved tilbakestilling av passord forblir tofaktorautentisering på, slik at en kompromittert e-postadresse ikke kan slå av beskyttelsen.':
      'Resetting your password keeps two-factor authentication enabled, so a compromised email account cannot disable this protection.',
    'Lag nye gjenopprettingskoder': 'Generate new recovery codes',
    'Slå av tofaktorautentisering': 'Disable two-factor authentication',
    'De gamle gjenopprettingskodene slutter å virke': 'Your old recovery codes will stop working',
    'så snart du lager nye.': 'as soon as you generate new ones.',
    'Lag nye koder': 'Generate new codes',
    'Når du slår av tofaktorautentisering, slettes hemmeligheten og alle gjenopprettingskoder.':
      'When you disable two-factor authentication, the secret key and all recovery codes are deleted.',
    'Jeg forstår at kontoen bare vil være beskyttet med passord etterpå.':
      'I understand that this account will only be protected by a password afterwards.',
    'Slå av 2FA': 'Disable 2FA',
    'Passnøkler (WebAuthn / Face ID / Touch ID)': 'Passkeys (WebAuthn / Face ID / Touch ID)',
    'Logg inn raskt og fiskesikkert med Face ID, Touch ID, Windows Hello, passordbehandler eller fysisk sikkerhetsnøkkel. En registrert passnøkkel teller også som godkjent tofaktorautentisering for selskaper med 2FA-krav.':
      'Sign in quickly with phishing-resistant protection using Face ID, Touch ID, Windows Hello, a password manager, or a physical security key. A registered passkey also counts as approved two-factor authentication for companies with a 2FA requirement.',
    'Henter passnøkler …': 'Loading passkeys …',
    'Kontoen logger inn med BankID og kan ikke legge til passnøkler.':
      'This account signs in with BankID and cannot add passkeys.',
    'Nettleseren din støtter ikke WebAuthn-passnøkler (PublicKeyCredential).':
      'Your browser does not support WebAuthn passkeys (PublicKeyCredential).',
    'Navn på passnøkkel': 'Passkey name',
    'F.eks. MacBook Pro Touch ID eller iPhone Face ID':
      'E.g. MacBook Pro Touch ID or iPhone Face ID',
    'Registrer ny passnøkkel': 'Register new passkey',
    'Ingen passnøkler er registrert på kontoen ennå.':
      'No passkeys are registered on this account yet.',
    'Innloggingene dine': 'Your active sessions',
    'Her er du logget inn nå. Kjenner du ikke igjen en av dem, logg den ut og bytt passord.':
      'Where you are currently signed in. If you do not recognise a session, sign it out and change your password.',
    'Her er du logget inn nå. Kjenner du ikke igjen en av dem, logg den ut.':
      'Where you are currently signed in. If you do not recognise a session, sign it out.',
    'Henter innlogginger …': 'Loading sessions …',
    'Logg ut alle andre enheter': 'Sign out all other devices',
    'Mobilenheter med biometri': 'Mobile devices with biometrics',
    'Telefoner og nettbrett du har aktivert Face ID eller biometrisk innlogging på i Myntos-appen. Mister du en enhet, fjern den her med en gang.':
      'Phones and tablets where you enabled Face ID or biometric sign-in in the Myntos app. If you lose a device, remove it here immediately.',
    'Henter mobilenheter …': 'Loading mobile devices …',
    'Ingen mobilenheter er koblet til ennå. Slå på Face ID eller biometri inne i Myntos-appen på iOS eller Android.':
      'No mobile devices are connected yet. Enable Face ID or biometrics inside the Myntos app on iOS or Android.',
    'Fjern alle mobilenheter': 'Remove all mobile devices',
    'Slettede selskaper': 'Deleted companies',
    'Regnskapet til et slettet selskap oppbevares låst så lenge bokføringsloven krever, og slettes for godt dagen etter datoen som står ved det. Til da kan du åpne det igjen, for eksempel for å hente et bilag eller laste ned SAF-T på nytt.':
      'The accounts of a deleted company are kept locked for as long as the Norwegian Bookkeeping Act requires, and permanently deleted the day after the listed date. Until then, you can reopen it, for example to retrieve a voucher or download SAF-T again.',
    'Slett kontoen': 'Delete account',
    'Dette slettes': 'What gets deleted',
    'E-postadressen og passordet ditt': 'Your email address and password',
    'Tofaktorautentisering og gjenopprettingskoder': 'Two-factor authentication and recovery codes',
    'Registrerte passnøkler (WebAuthn)': 'Registered passkeys (WebAuthn)',
    'Mobilenheter registrert med Face ID eller biometri':
      'Mobile devices registered with Face ID or biometrics',
    'Innlogging med Google, Microsoft eller BankID': 'Sign-in with Google, Microsoft, or BankID',
    'Koblingen til ID-porten, med fødselsnummeret':
      'Your ID-porten link, including your national ID number',
    'Alle innloggingene dine, med IP-adresse og nettleser':
      'All your sessions, including IP address and browser',
    'Tilgangen din til alle regnskap, og invitasjoner sendt til deg':
      'Your access to all company accounts, and invitations sent to you',
    'Dette blir hos selskapet': 'What stays with the company',
    'Bilag, føringer, fakturaer og mva-meldinger du har registrert':
      'Vouchers, journal entries, invoices, and VAT returns you have recorded',
    'Navnet ditt på føringene du har gjort, slik at regnskapet fortsatt viser hvem som registrerte dem':
      'Your name on entries you recorded, so the books still show who recorded them',
    'Regnskapet er selskapets, ikke ditt. Bokføringsloven krever at det oppbevares i fem år, og at det går an å se hvem som har registrert hver føring. Derfor blir navnet ditt stående på det du har ført, men ingenting annet om deg: ingen adresse, ingen innlogging og ingen tilgang.':
      'The books belong to the company, not to you. The Bookkeeping Act requires that they be retained for five years and show who recorded each entry. Your name therefore remains on the entries you recorded, with nothing else about you: no email address, no sign-in, and no access.',
    'Sjekker tilknyttede regnskap …': 'Checking linked companies …',
    'Kontoen kan ikke slettes ennå.': 'This account cannot be deleted yet.',
    'Du er eneste eier av regnskap som noen fortsatt trenger. Gjør en annen til eier først, under «Medlemmer» på selskapets side. Har ingen andre tilgang, inviter den som skal ta over regnskapet som eier, eller slett selskapet hvis det ikke skal føres videre.':
      'You are the sole owner of books that someone still needs. Make someone else an owner first under "Members" on the company page. If nobody else has access, invite the person taking over as an owner, or delete the company if it will no longer be maintained.',
    'Slett kontoen …': 'Delete account …',
    'For å vise at det er du som sletter, og ikke bare nettleseren din.':
      'To verify it is really you deleting the account, not just your browser.',
    'Skriv inn koden fra autentiseringsappen eller en ubrukt gjenopprettingskode.':
      'Enter the code from your authenticator app or an unused recovery code.',
    'Jeg forstår at kontoen ikke kan gjenopprettes.':
      'I understand that this account cannot be recovered.',
    'Slett kontoen for godt': 'Permanently delete account',
    'Kontoen er slettet': 'Account deleted',
    'Du er logget ut overalt, og vi har ikke lenger noen måte å nå deg på. Regnskapene du var med i, er der fortsatt for dem som eier dem.':
      'You have been signed out everywhere, and we no longer have any way to contact you. The companies you belonged to remain available to their owners.',

    // Dynamic strings on /konto/
    Satt: 'Set',
    'Ikke satt': 'Not set',
    'ikke brukt ennå': 'not used yet',
    ', ikke brukt ennå': ', not used yet',
    'Vi fikk ikke fjernet innloggingen.': 'We could not remove the sign-in method.',
    'Vi fikk ikke hentet innloggingsmåtene dine.': 'We could not load your sign-in methods.',
    'Vi fikk ikke startet byttet til BankID.': 'We could not start the switch to BankID.',
    'Vi fikk ikke sendt e-posten. Prøv igjen om litt.':
      'We could not send the email. Please try again shortly.',
    'Vi fikk ikke sendt lenken.': 'We could not send the link.',
    'Du logger nå inn med BankID, og bare med BankID. Passordet og innlogging med Google eller Microsoft er fjernet, og du er logget ut på alle andre enheter.':
      'You now sign in with BankID, and only with BankID. Your password and Google or Microsoft sign-in have been removed, and you have been signed out on all other devices.',
    'Vi fikk ikke hentet status for tofaktorautentisering.':
      'We could not load two-factor authentication status.',
    'Vi fikk ikke startet oppsettet.': 'We could not start the setup.',
    'Nøkkelen er kopiert til utklippstavlen.': 'Key copied to clipboard.',
    'Kunne ikke kopiere automatisk. Merk og kopier nøkkelen manuelt.':
      'Could not copy automatically. Select and copy the key manually.',
    'Tofaktorautentisering er slått på. Husk å lagre gjenopprettingskodene under.':
      'Two-factor authentication is enabled. Remember to save the recovery codes below.',
    'Vi fikk ikke bekreftet engangskoden.': 'We could not verify the one-time code.',
    'Gjenopprettingskodene er kopiert til utklippstavlen.': 'Recovery codes copied to clipboard.',
    'Kunne ikke kopiere automatisk. Merk eller last ned kodene.':
      'Could not copy automatically. Select or download the codes.',
    'Nye gjenopprettingskoder er laget. De gamle virker ikke lenger.':
      'New recovery codes generated. The old codes no longer work.',
    'Vi fikk ikke laget nye gjenopprettingskoder.': 'We could not generate new recovery codes.',
    'Tofaktorautentisering er slått av.': 'Two-factor authentication has been disabled.',
    'Vi fikk ikke slått av tofaktorautentisering.':
      'We could not disable two-factor authentication.',
    'Ukjent nettleser': 'Unknown browser',
    'Denne enheten': 'This device',
    'Vi fikk ikke logget ut enheten.': 'We could not sign out the device.',
    'Vi fikk ikke hentet innloggingene.': 'We could not load your active sessions.',
    'Alle andre enheter er logget ut.': 'All other devices have been signed out.',
    'Vi fikk ikke logget ut de andre enhetene.': 'We could not sign out the other devices.',
    'Android · Biometri': 'Android · Biometrics',
    'Vi fikk ikke fjernet mobilenheten.': 'We could not remove the mobile device.',
    'Vi fikk ikke hentet mobilenhetene.': 'We could not load your mobile devices.',
    'Alle mobilenheter med biometri er fjernet.':
      'All mobile devices with biometrics have been removed.',
    'Vi fikk ikke fjernet mobilenhetene.': 'We could not remove the mobile devices.',
    'Vi fikk ikke fjernet passnøkkelen.': 'We could not remove the passkey.',
    'Vi fikk ikke hentet passnøklene dine.': 'We could not load your passkeys.',
    'Min passnøkkel': 'My passkey',
    'Venter på enheten …': 'Waiting for device …',
    'Registreringen ble avbrutt.': 'Registration was cancelled.',
    'Registrering av passnøkkel ble avbrutt eller feilet.':
      'Passkey registration was cancelled or failed.',
    'Tilgangen din fjernes. Regnskapet blir hos de andre eierne.':
      'Your access will be removed. The books will remain with the other owners.',
    'Ingenting er ført, og ingen andre er med. Slettes sammen med kontoen.':
      'Nothing has been recorded, and no one else is a member. Will be deleted along with your account.',
    'Slettet og låst til oppbevaringstiden er ute. Etter at kontoen er slettet, kan ingen åpne det igjen.':
      'Deleted and locked until the retention period ends. Once your account is deleted, no one can reopen it.',
    'Du er eneste eier, og andre har tilgang. Gjør en av dem til eier først.':
      'You are the sole owner, and others have access. Make one of them an owner first.',
    'Du er eneste eier, og regnskapet skal oppbevares i fem år. Inviter den som skal ta over som eier, eller slett selskapet.':
      'You are the sole owner, and the books must be retained for five years. Invite the person taking over as an owner, or delete the company.',
    'Gå til medlemmene': 'Go to members',
    'Slett selskapet …': 'Delete company …',
    'Vi fikk ikke åpnet selskapet.': 'We could not open the company.',
    'Åpne igjen': 'Reopen',
    'Åpner …': 'Reopening …',
    'Vi fikk ikke åpnet selskapet igjen.': 'We could not reopen the company.',
    'Vi fikk ikke hentet de slettede selskapene.': 'We could not load deleted companies.',
    'Kontoen din har ikke passord. Logg inn på nytt for å vise at det er du, og slett kontoen innen ti minutter etterpå.':
      'Your account does not have a password. Sign in again to verify your identity, then delete your account within ten minutes.',
    'Du logget inn nylig, så det holder som bekreftelse.':
      'You signed in recently, so that is enough to confirm.',
    'Vi fikk ikke hentet hva som skjer med regnskapene dine.':
      'We could not check what will happen to your companies.',
    'Vi fikk ikke slettet kontoen.': 'We could not delete the account.',

    // --- /logg-inn/ ---
    'Fortsett der du slapp.': 'Pick up where you left off.',
    'Opprett en konto med BankID': 'Create an account with BankID',
    'Har du aldri opprettet en konto med BankID? Da kan du få frigjort en ubekreftet e-postadresse via':
      'Never created an account with BankID? You can release an unconfirmed email address via',
    'Glemt passord': 'Forgot password',
    ', eller logg inn under og bytt til BankID fra':
      ', or sign in below and switch to BankID from',
    'eller med e-post': 'or with email',
    'Skriv inn engangskoden fra autentiseringsappen din, eller en av gjenopprettingskodene.':
      'Enter the one-time code from your authenticator app, or one of your recovery codes.',
    'Engangskode eller gjenopprettingskode': 'One-time code or recovery code',
    'Bekreft kode': 'Verify code',
    'Har du ikke konto?': "Don't have an account?",
    'Opprett en gratis': 'Create one for free',
    'Fyll inn både e-postadresse og passord.': 'Enter both your email address and password.',
    'Skriv inn engangskoden eller en gjenopprettingskode.':
      'Enter the one-time code or a recovery code.',
    'Vi fikk ikke bekreftet koden. Prøv igjen.': 'We could not verify the code. Please try again.',
    'Du er allerede logget inn som': 'You are already signed in as',

    // --- /nytt-passord/ ---
    'Nytt passord | Myntos': 'New password | Myntos',
    'Velg nytt passord': 'Choose a new password',
    'Etterpå blir alle som er logget inn på kontoen logget ut.':
      'Everyone signed in to this account will be signed out afterwards.',
    'Lagre passordet': 'Save password',
    'Passordet er byttet. Logg inn med det nye.':
      'Your password has been changed. Sign in with your new password.',
    'Denne lenken virker ikke lenger. Den kan være brukt, for gammel, eller erstattet av en nyere.':
      'This link no longer works. It may have been used, expired, or been replaced by a newer one.',
    'Be om en ny lenke': 'Request a new link',
    'Passordet er byttet': 'Password changed',

    // --- /oauth-godkjenn/ ---
    'Godkjenn OAuth-tilgang | Myntos': 'Approve OAuth access | Myntos',
    'OAuth 2.1 + PKCE': 'OAuth 2.1 with PKCE',
    'Godkjenn OAuth-tilgang': 'Approve OAuth access',
    'Forbereder godkjenning …': 'Preparing approval …',
    'Tilbake til Utviklerinnstillinger': 'Back to Developer settings',
    'Klient-ID:': 'Client ID:',
    'Tilbakekoblingsadresse:': 'Redirect URI:',
    'Velg hvilket selskap tilgangen skal gjelde for':
      'Select which company this access applies to',
    'Tilgangen låses strengt til dette ene selskapet og følger dine rettigheter og Myntos sine regler for API-nøkler.':
      'Access is strictly scoped to this single company and follows your permissions and Myntos API key rules.',
    'API- og KI-tilgang er slått av for dette selskapet.':
      'API and AI access is turned off for this company.',
    'En eier eller administrator må slå på tilgangen under':
      'An owner or administrator must enable access under',
    'før OAuth-koden kan utstedes.': 'before an OAuth code can be issued.',
    'Som eier eller administrator kan du slå på tilgangen direkte her før du godkjenner klienten (valg og personvernansvar for eksterne KI-modeller som ChatGPT, Claude og Gemini ligger hos selskapet).':
      'As an owner or administrator, you can enable access directly here before approving the client (choice and privacy responsibility for external AI models such as ChatGPT, Claude, and Gemini rest with the company).',
    'Jeg har forstått at ekstern KI selv bestemmer hvor data sendes, og vil slå på KI-tilgang.':
      'I understand that external AI decides where data is sent, and want to enable AI access.',
    'Slå på KI-tilgang for selskapet': 'Enable AI access for this company',
    'Slår på …': 'Enabling …',
    'KI-tilgang er slått på. Du kan nå godkjenne klienten.':
      'AI access is enabled. You can now approve the client.',
    'Kunne ikke slå på KI-tilgang.': 'Could not enable AI access.',
    'Tilganger som gis': 'Permissions granted',
    'Lese (read)': 'Read (read)',
    '– lese regnskap, bilag, fakturaer, rapporter og frister':
      '– read accounts, vouchers, invoices, reports, and deadlines',
    'Forberede (write)': 'Prepare (write)',
    '– opprette fakturautkast, kunder og forslag':
      '– create draft invoices, customers, and proposals',
    'Krev min godkjenning på /godkjenning/ før «write» utføres':
      'Require my approval at /godkjenning/ before "write" actions run',
    'Bokføre (post)': 'Post (post)',
    '– bokføre bilag og utstede fakturaer (kan ikke angres)':
      '– post vouchers and issue invoices (cannot be undone)',
    'Krev min godkjenning på /godkjenning/ før «post» utføres (anbefalt)':
      'Require my approval at /godkjenning/ before "post" actions run (recommended)',
    'Klienten kan aldri endre bankkontonummer, styre brukertilgang eller sende noe til Skatteetaten uten din godkjenning. Du kan når som helst stoppe tilgangen under':
      'The client can never change bank account numbers, manage user access, or submit anything to Skatteetaten without your approval. You can revoke access at any time under',
    'Godkjenn og send tilbake': 'Approve and redirect',
    'Godkjenner …': 'Approving …',
    'Du har ingen selskaper ennå. Opprett et selskap først før du kobler til en OAuth-klient.':
      'You do not have any companies yet. Create a company first before connecting an OAuth client.',
    'Kunne ikke laste godkjenningssiden.': 'Could not load the approval page.',
    'Kunne ikke utstede OAuth-kode.': 'Could not issue OAuth code.',
    '– API avslått': '– API disabled',
    'Forespørselen mangler client_id.': 'The request is missing client_id.',
    'Myntos støtter bare response_type=code (OAuth 2.1).':
      'Myntos only supports response_type=code (OAuth 2.1).',
    'Forespørselen mangler redirect_uri.': 'The request is missing redirect_uri.',
    'Myntos krever OAuth 2.1 med PKCE S256 (code_challenge_method=S256).':
      'Myntos requires OAuth 2.1 with PKCE S256 (code_challenge_method=S256).',
    'Ugyldig eller for kort PKCE code_challenge.': 'Invalid or too short PKCE code_challenge.',

    // --- /registrer/ ---
    'Gratis for alltid. Start med et testforetak eller ditt eget selskap.':
      'Free forever. Start with a test company or your own business.',
    'Inkludert i Myntos': 'Included with Myntos',
    '0 kr for alltid, ingen kort kreves': '0 kr forever, no card required',
    'Regnskapsdata lagres i EØS': 'Accounting data stored in the EEA',
    'Eller med e-post': 'Or with email',
    'Med e-post': 'With email',
    'Har du konto allerede?': 'Already have an account?',
    'Invitasjonen gjelder denne adressen.': 'This invitation is for this address.',
    'En konto du oppretter med BankID, logger bare inn med BankID. Du kan bytte til e-post og passord senere, under «Din konto».':
      'An account created with BankID signs in only with BankID. You can switch to email and password later under "Your account".',
    'Vi fikk ikke opprettet kontoen.': 'We could not create the account.',
    'Fyll inn navn, e-postadresse og passord.': 'Enter your name, email address, and password.',
    'Fullfør sikkerhetskontrollen før du oppretter konto.':
      'Complete the security check before creating an account.',
    'Vil du legge til et nytt selskap på den samme kontoen, gjør du det uten å opprette en ny bruker.':
      'If you want to add a new company to the same account, do so without creating a new user.',

    // --- /konto/ dynamic re-authentication prompts ---
    'Skriv inn passordet ditt for å fortsette.': 'Enter your password to continue.',
    'Skriv inn engangskoden din for å fortsette.': 'Enter your one-time code to continue.',

    // --- /konto/ profile name & email change + /bekreft-epostbytte/ ---
    'Bekreft ny e-postadresse | Myntos': 'Confirm new email address | Myntos',
    'Bekrefter ny e-postadresse …': 'Confirming new email address …',
    'E-postadressen er endret': 'Email address updated',
    'Kontoen din bruker nå': 'Your account now uses',
    '. Av sikkerhetshensyn er alle aktive innlogginger avsluttet, slik at du kan logge inn på nytt med den nye adressen.':
      '. For security, all active sessions have been signed out so you can sign in again with your new address.',
    'E-postadressen er allerede i bruk': 'Email address already in use',
    'En annen konto tok i bruk denne e-postadressen før lenken ble bekreftet. Din gamle e-postadresse er uendret.':
      'Another account claimed this email address before the link was confirmed. Your previous email address is unchanged.',
    'Den kan være brukt allerede, utløpt etter 24 timer, eller erstattet av en nyere forespørsel. Start et nytt e-postbytte under «Din konto» hvis du fortsatt vil endre adressen.':
      'It may have already been used, expired after 24 hours, or been replaced by a newer request. Start a new email change under "Your account" if you still want to update your address.',
    'Endre navn': 'Change name',
    'Navnet ditt vises i medlemslister og som signatur på bilag du fører. Endringen påvirker bare kontoen din og endrer aldri selskapsnavn.':
      'Your name is shown in member lists and as the author on vouchers you post. This change only affects your account and never renames any company.',
    'Vi sender en bekreftelseslenke til den nye adressen og et sikkerhetsvarsel til din nåværende adresse':
      'We will send a confirmation link to the new address and a security notice to your current address',
    '. E-postadressen endres først når du klikker på lenken, og da logges alle økter ut slik at du logger inn på nytt med den nye adressen.':
      '. Your email address only changes once you click the link, at which point all sessions are signed out so you can sign in with the new address.',
    'Skrev du feil adresse ved registrering, kan du endre den her. Vi sender en bekreftelseslenke til den nye adressen. E-postadressen endres først når du klikker på lenken, og da logges alle økter ut slik at du logger inn på nytt med den nye adressen.':
      'If you entered the wrong address when signing up, you can change it here. We will send a confirmation link to the new address. Your email address only changes once you click the link, at which point all sessions are signed out so you can sign in with the new address.',
    'Ny e-postadresse': 'New email address',
    'Nåværende passord': 'Current password',
    'Skriv inn passordet ditt for å bekrefte at det er du som endrer e-postadressen.':
      'Enter your password to confirm that you are changing the email address.',
    'For kontoer uten passord (for eksempel Google, Microsoft eller Apple) kreves en fersk innlogging fra de siste 10 minuttene.':
      'For accounts without a password (such as Google, Microsoft, or Apple), a recent sign-in within the last 10 minutes is required.',
  },
  patterns: PATTERNS,
};

export default bundle;
