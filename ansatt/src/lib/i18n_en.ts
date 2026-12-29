/**
 * English translation dictionary and dynamic pattern rules for the Myntos
 * Employee Portal (ansatt.myntos.no).
 *
 * Re-exported by `./i18n` so callers and static i18n checks share one entry point.
 */

import {
  PORTAL_SHARED_EN_EXACT,
  convertNorwegianKrToEn,
  formatEnDateParts,
  lookupExact,
  type PatternRule,
  type TranslationBundle,
  type TranslationDict,
} from '../../../portal-shared/i18n_en';

export { lookupExact, type PatternRule, type TranslationBundle, type TranslationDict };

function convertNorwegianDateToEn(dd: string, mm: string, yyyy: string): string {
  return formatEnDateParts(dd, mm, yyyy, true) ?? `${dd}.${mm}.${yyyy}`;
}

/** Exact Norwegian -> English dictionary covering all 10 pages, layout, feedback widget, format & API. */
export const EN_EXACT: TranslationDict = {
  ...PORTAL_SHARED_EN_EXACT,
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
  Oversikt: 'Overview',
  'Min lønn': 'My pay',
  Vakter: 'Shifts',
  'Ferie & fravær': 'Vacation & absence',
  'Utlegg & reise': 'Expenses & travel',
  'Timelister ↗': 'Timesheets ↗',
  Regnskap: 'Accounting',
  'Myntos Ansattportal · kun dine egne opplysninger, helt adskilt fra regnskapet · © 2026–2027 Lindeman Technologies AS (org.nr. 938 193 045)':
    'Myntos Employee Portal · strictly your own data, completely separate from accounting · © 2026–2027 Lindeman Technologies AS (org. no. 938 193 045)',

  // --- Shared label maps (format.ts) ---
  'Ikke tilgang til ansattportalen i dette selskapet':
    'No access to the employee portal in this company',
  'Rollen din i dette selskapet gir ikke tilgang til egne ansattdata. Bytt selskap i topplinjen, eller åpne Myntos for å jobbe med rollen din der.':
    'Your role in this company does not include access to employee self-service data. Switch company in the top bar, or open Myntos to work with your role there.',
  Ferie: 'Vacation',
  Egenmelding: 'Self-certified sick leave',
  Sykmelding: 'Doctor-certified sick leave',
  'Omsorgsdager (sykt barn)': 'Care days (sick child)',
  'Ulønnet permisjon': 'Unpaid leave',
  Foreldrepermisjon: 'Parental leave',
  Velferdspermisjon: 'Compassionate leave',
  'Søkt (venter på svar)': 'Requested (pending approval)',
  Avslått: 'Rejected',
  'Utkast (venter på behandling)': 'Draft (pending review)',
  Bokført: 'Booked',
  Utbetalt: 'Paid',
  Reversert: 'Reversed',
  Publisert: 'Published',
  'Bytte ønsket': 'Swap requested',
  Avlyst: 'Cancelled',
  Fullført: 'Completed',
  Kansellert: 'Cancelled',
  'Venter på leder': 'Awaiting manager',

  // --- Shared states & common labels ---
  Laster: 'Loading',
  'Ikke koblet til ansattprofil ennå': 'Not linked to an employee profile yet',
  'Brukerkontoen din er ikke koblet til et selskap ennå. Be arbeidsgiver om en invitasjon.':
    'Your account is not linked to a company yet. Ask your employer for an invitation.',
  'Listen kunne ikke oppdateres automatisk. Last siden på nytt.':
    'The list could not refresh automatically. Reload the page.',
  'Mangler skattekort (50 % trekk)': 'No tax card (50% withholding)',
  Tildelt: 'Claimed',
  'Trukket tilbake': 'Cancelled',
  Slettet: 'Deleted',
  'Oppretter …': 'Creating …',
  Status: 'Status',
  Type: 'Type',

  // --- index.astro (Overview) ---
  'Be arbeidsgiveren din sende deg en invitasjon til Myntos Ansattportal.':
    'Ask your employer to send you an invitation to the Myntos Employee Portal.',
  'Hei!': 'Hi!',
  'Før timer i Timelister ↗': 'Log hours in Timesheets ↗',
  'Kontoen din er ikke koblet til en ansattprofil i lønn ennå. Du kan fortsatt føre timer i Timelister og levere utlegg; be lønnsansvarlig koble kontoen din hvis du skal se lønnsslipper, vakter og feriesaldo her.':
    'Your account is not linked to a payroll employee profile yet. You can still log hours in Timesheets and submit expenses; ask your payroll administrator to link your account to view payslips, shifts, and vacation balance here.',
  'Timer denne uken': 'Hours this week',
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
  'Ledige vakter du kan ta': 'Open shifts you can claim',
  'Mine vaktbytte-forespørsler': 'My shift swap requests',
  'Ingen publiserte vakter i denne perioden.': 'No published shifts in this period.',
  'Be om bytte': 'Request swap',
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
  'Kunne ikke laste vaktplanen.': 'Could not load the shift schedule.',

  // --- ferie.astro (Vacation & absence) ---
  'Be arbeidsgiver koble kontoen din til en ansattoppføring for å se feriesaldo og søke ferie.':
    'Ask your employer to link your account to an employee record to view your vacation balance and request time off.',
  'Tilgjengelige feriedager': 'Available vacation days',
  'Brukt i år': 'Used this year',
  'Planlagt / søkt': 'Planned / requested',
  Gjenstående: 'Remaining',
  'Søk ferie eller meld fravær': 'Request vacation or report absence',
  'Kommentar (valgfri)': 'Comment (optional)',
  'F.eks. Sommerferie': 'E.g. Summer vacation',
  'Send inn søknad': 'Submit request',
  'Mine fraværsregistreringer': 'My absence records',
  Virkedager: 'Workdays',
  Kommentar: 'Comment',
  'Ingen fravær registrert i år.': 'No absences recorded this year.',
  'Søknaden ble trukket tilbake.': 'The request was withdrawn.',
  'Kunne ikke trekke tilbake.': 'Could not withdraw request.',
  'Søknaden er sendt til leder for godkjenning.': 'Request submitted to your manager for approval.',
  'Kunne ikke sende inn søknaden.': 'Could not submit request.',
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
  'Kvittering vedlagt!': 'Receipt attached!',
  'Kunne ikke laste opp vedlegg.': 'Could not upload attachment.',
  'Leser kvittering med KI …': 'Scanning receipt with AI …',
  'Kunne ikke lese kvitteringen.': 'Could not scan the receipt.',
  'Oppgi gyldig beløp.': 'Enter a valid amount.',
  'Oppgi antall kilometer.': 'Enter number of kilometres.',
  'Velg en diettype.': 'Choose a per diem type.',
  'Utlegg/reiseregning sendt inn som utkast til godkjenning.':
    'Expense/travel claim submitted as draft for approval.',
  'Utlegg/reiseregning sendt inn som utkast. Kvitteringen kan legges ved i listen under så snart utlegget er bokført.':
    'Expense/travel claim submitted as draft. You can attach the receipt in the list below once the claim is booked.',
  'Utlegg/reiseregning lagret som utkast med kvittering vedlagt.':
    'Expense/travel claim saved as draft with receipt attached.',
  'Kunne ikke lagre utlegget.': 'Could not save the expense.',
  'Laster opp …': 'Uploading …',
  'Legger ved kvittering …': 'Attaching receipt …',
  'Kunne ikke legge ved kvitteringen.': 'Could not attach receipt.',
  'Fant ingen tekst på bildet, men kvitteringen legges ved når du sender inn.':
    'No text detected, but the receipt will still be attached on submit.',
  'Fant ingen tekst på bildet. Du kan legge ved kvitteringen når utlegget er bokført.':
    'No text detected on the image. You can attach the receipt once the claim is booked.',
  'Kvittering lest og klar som vedlegg:': 'Receipt scanned and queued to attach:',
  'Kvittering lest med KI (kan legges ved når utlegget er bokført):':
    'Receipt scanned with AI (can be attached once the claim is booked):',
  'Oppgi en tittel for utlegget.': 'Enter a title for the expense.',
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
  'dine egne timer, egne vakter, egen feriesaldo, egne utlegg og dine egne publiserte lønnsslipper. Den har ingen tilgang til regnskapet, bank, fakturaer eller kollegers lønn og timer.':
    "your own hours, shifts, vacation balance, expenses, and published payslips. It has no access to accounting, bank accounts, invoices, or colleagues' salaries and hours.",
  'En administrator eller eier må aktivere KI i selskapsinnstillingene.':
    'An administrator or owner must enable AI in the company settings.',
  'KI-assistent er ikke aktivert på denne installasjonen':
    'AI assistant is not enabled on this installation',
  'Denne selvhostede installasjonen kjører Myntos uten KI-tillegg. Alle andre sider i ansattportalen fungerer som vanlig.':
    'This self-hosted installation runs Myntos without the AI plugin. All other pages in the employee portal work as normal.',
  'KI-assistenten krever skrivetilgang': 'AI assistant requires write access',
  'Rollen din i dette selskapet har kun lesetilgang. En administrator eller eier må gi deg tilgang før du kan bruke KI-assistenten.':
    'Your role in this company is read-only. An administrator or owner must grant you access before you can use the AI assistant.',
  'Samtalen ble slettet, men listen kunne ikke oppdateres. Last siden på nytt.':
    'The conversation was deleted, but the list could not refresh. Reload the page.',
  'Spør om dine egne vakter, feriedager, lønnsslipper, utlegg eller timer.':
    'Ask about your own shifts, vacation days, payslips, expenses, or hours.',
  'Hvor mange feriedager har jeg igjen i år?': 'How many vacation days do I have left this year?',
  'Når er mine neste vakter?': 'When are my next shifts?',
  'Oppsummer min siste lønnsslipp': 'Summarize my latest payslip',
  'Skriv en melding …': 'Write a message …',
  Send: 'Send',
  'Åpne i Timelister ↗': 'Open in Timesheets ↗',

  // --- konto.astro (Account & access) ---
  'Nøkler du oppretter her er strengt avgrenset til dine egne ansattdata og timelister, aldri selskapets regnskap eller kollegers opplysninger.':
    "Keys you create here are strictly scoped to your own employee data and timesheets, never company accounting or colleagues' information.",
  'Kun lese (mine vakter, ferie, lønn)': 'Read only (my shifts, vacation, pay)',
  'Lese og registrere egne timer/utlegg': 'Read and log own hours/expenses',
  'Kunne ikke laste kontoinformasjon.': 'Could not load account information.',

  // --- logg-inn.astro (Sign in) ---
  'Logg inn på Ansattportal': 'Sign in to Employee Portal',
  'Bruk din vanlige Myntos-konto for å se dine egne lønnsslipper, vakter, ferie og utlegg.':
    'Use your regular Myntos account to view your payslips, shifts, vacation, and expenses.',
  'Fjern vedlegg': 'Remove attachment',
  'Fortsett til Ansattportal': 'Continue to Employee Portal',

  // --- invitasjon.astro (Invitation) ---
  'Invitasjon til Myntos Ansattportal': 'Invitation to Myntos Employee Portal',
  'Ansattportalen gir deg tilgang til dine egne lønnsslipper, vakter, ferie, utlegg og timelister, helt adskilt fra selskapets regnskap og kollegers opplysninger.':
    "The Employee Portal gives you access to your own payslips, shifts, vacation, expenses, and timesheets, completely separate from company accounting and colleagues' information.",
  'Invitasjonslenken mangler kode.': 'The invitation link is missing a token.',
  'Invitasjonen er ugyldig eller utløpt.': 'The invitation is invalid or has expired.',
  'Kunne ikke godta.': 'Could not accept invitation.',

  // --- 404.astro ---
  'Adressen finnes ikke på ansatt.myntos.no.': 'This address does not exist on ansatt.myntos.no.',
  'Tilbake til oversikten': 'Back to overview',

  // --- api.ts fallback messages ---
  'Uventet filtype fra serveren.': 'Unexpected file type from server.',

  // --- Shared layout, accessibility, dialogs & auth actions ---
  'Laster oversikten': 'Loading overview',
  'Laster lønnsdata': 'Loading payroll data',
  'Laster vaktplan': 'Loading shift schedule',
  'Laster utlegg': 'Loading expenses',
  'Laster ferie og fravær': 'Loading vacation and absence',
  Nøkkeltall: 'Key figures',
  Snarveier: 'Shortcuts',
  'Be om vaktbytte': 'Request shift swap',
  'Begrunnelse (valgfri)': 'Reason (optional)',
  'Send forespørsel': 'Send request',
  'Velg både fra-dato og til-dato.': 'Choose both a start date and an end date.',
  'Til-dato kan ikke være før fra-dato.': 'End date cannot be before start date.',
};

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
    replace: (_m, code) =>
      code && code.trim()
        ? `Table ${code.trim().replace(/(\d+),(\d+)\s*%/g, '$1.$2%').replace(/\s+%/g, '%')}`
        : 'Table',
  },
  {
    pattern: /^Prosentkort\s*(.+)$/,
    replace: (_m, val) => `Percentage card ${val.replace(/(\d+),(\d+)\s*%/g, '$1.$2%').replace(/\s+%/g, '%')}`,
  },
  {
    pattern: /^Frikort\s*\((.+?)\s+av\s+(.+?)\s+brukt\)$/,
    replace: (_m, used, limit) =>
      `Tax-free card (${convertNorwegianKrToEn(used)} of ${convertNorwegianKrToEn(limit)} used)`,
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
    pattern: /^Lest kvittering:\s+(.+)$/,
    replace: 'Scanned receipt: $1',
  },
  {
    pattern: /^(\d+)\s+linje(?:r|\(r\))?(?:\s*·\s*(\d+)\s+vedlegg)?$/,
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
    pattern: /^Velg passord \(minst (\d+) tegn\)$/,
    replace: 'Choose a password (at least $1 characters)',
  },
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
