/**
 * English translation bundle for `/` (public front page and signed-in dashboard).
 */

import type { PatternRule, TranslationBundle } from '../../types';
import { PUBLIC_SHARED_EXACT } from "./public_shared";
import { nbDateToEn } from '../helpers';
import { enDay, enKr, enLevels } from './public_helpers';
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
  '0 kr, for alltid.': 'NOK 0, forever.',
  'Se funksjonene': 'Explore features',
  'Lagret i EØS': 'Stored in the EEA',
  'Myntos-maskoten vinker velkommen': 'The Myntos mascot waving welcome',
  'Det Myntos gjør': 'What Myntos does',
  'Bilag og betalinger': 'Receipts and payments',
  'Faktura med EHF': 'Invoicing with EHF',
  'Hvorfor Myntos': 'Why Myntos',
  'Gratis, for alltid': 'Free, forever',
  'Dataene dine er dine': 'Your data is yours',
  'Bygget på norske regler': 'Built on Norwegian law',
  'Legg inn selskapet': 'Add your company',
  'Spørsmål og svar': 'Questions & answers',
  'Er Myntos virkelig gratis?': 'Is Myntos really free?',
  'Kan en regnskapsfører bruke Myntos for kundene sine?':
    'Can an accountant use Myntos for their clients?',
  'Kan jeg levere skattemelding og årsregnskap gratis i Myntos?':
    'Can I file tax returns and annual accounts for free in Myntos?',
  'Kan jeg flytte fra Fiken, Tripletex eller et annet program?':
    'Can I migrate from Fiken, Tripletex, or another program?',
  'Hvor lagres regnskapet?': 'Where are my books stored?',
  'Kan jeg drifte Myntos selv?': 'Can I self-host Myntos?',
  'Bruker Myntos KI på regnskapet mitt?': 'Does Myntos use AI on my books?',
  'Klar til å prøve?': 'Ready to try it?',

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
  'Henter oversikten …': 'Loading overview …',
  'Sett opp for et selskap med organisasjonsnummer (AS, ENK m.m.), eller som privatperson uten firma hvis du bare skal sende faktura. Kontoplan og regnskapsår settes opp automatisk.':
    'Set up for a company with an organisation number (AS, ENK, etc.), or as a private individual without a company if you only need to send invoices. The chart of accounts and financial year are set up automatically.',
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

  // --- HomeAiAgentsSection (ChatGPT, Claude, Gemini & MCP on /) ---
  Eksempelsamtale: 'Example conversation',
  'Hvilke fakturaer er ubetalte?': 'Which invoices are unpaid?',
  '2 ubetalte · 9 500 kr': '2 unpaid · NOK 9,500',
  'Faktura 10002': 'Invoice 10002',
  'Faktura 10003': 'Invoice 10003',
  'Regnskapet ditt. Rett i ChatGPT, Claude og Gemini.':
    'Your accounts. Right in ChatGPT, Claude, and Gemini.',
  'Åpne i ChatGPT ↗': 'Open in ChatGPT ↗',

  // --- Kronel sibling section & banners on /, /funksjoner/, /ki/about/ ---
  'Vil du heller ha regnskap helt uten KI?': 'Would you rather keep books completely without AI?',
  'Gratis regnskap med KI og åpent API': 'Free accounting with AI and an open API',
  'Du er her': 'You are here',
  'Full innlevering til Altinn, lønn, EHF og bankavstemming':
    'Full Altinn filing, payroll, EHF invoicing, and bank reconciliation',
  'Rolig, manuelt og 100 % uten KI': 'Calm, manual, and 100% without AI',
  'Også gratis': 'Also free',
  '100 % uten kunstig intelligens og uten åpent API':
    '100% without artificial intelligence and without an open API',
  'Gratis norsk regnskap med bilag, faktura, mva og årsoppgjør':
    'Free Norwegian accounting with vouchers, invoicing, VAT, and year-end',
  'Hva er forskjellen på Myntos og Kronel?': 'What is the difference between Myntos and Kronel?',

  // --- / & /gratis-regnskapsprogram/ shared labels ---
  '0 kr/år': 'NOK 0/yr',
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
    pattern: /^Alle frister, (\d+) over fristen →$/,
    replace: 'All deadlines, $1 overdue →',
  },
  {
    pattern: /^Fra (.+) til (.+)\.$/,
    replace: (_m, from, to) => `From ${enDay(nbDateToEn(from))} to ${enDay(nbDateToEn(to))}.`,
  },
  {
    pattern: /^Laveste saldo \((.+)\)$/,
    replace: (_m, day) => `Lowest balance (${enDay(nbDateToEn(day))})`,
  },
  {
    pattern: /^Ut: ([+−-]?(?:NOK[\s\u00a0]+|kr[\s\u00a0]+)?\d[\d\s\u00a0,.]*(?:[\s\u00a0]*kr)?)$/,
    replace: (_m, amount) => `Out: ${enKr(amount)}`,
  },
  // --- Shared KiInput dynamic patterns (dashboard) ---
  {
    pattern: /^Bruker (din egen Løynd-nøkkel|egen KI-backend) for (.+)\.$/,
    replace: (_m, src, levels) =>
      `Using ${src === 'din egen Løynd-nøkkel' ? 'your own Løynd key' : 'a custom AI backend'} for ${enLevels(levels)}.`,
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
      acct
        ? `${acct} · Last synced ${enDay(nbDateToEn(day))}`
        : `Last synced ${enDay(nbDateToEn(day))}`,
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
      `Synced ${accts} ${accts === '1' ? 'account' : 'accounts'}: ${lines} new ${lines === '1' ? 'line' : 'lines'}${kid ? `, ${kid} ${kid === '1' ? 'KID match' : 'KID matches'} against open invoices` : ''}.`,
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
