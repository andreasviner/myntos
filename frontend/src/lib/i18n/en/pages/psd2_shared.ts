/**
 * Shared English translations for PSD2 / Open Banking UI shared across
 * `/bank/`, `/betalinger/`, `/likviditet/` (`bank_finance.ts`) and
 * `/organisasjon/` (`company_admin_core.ts`).
 */

import type { PatternRule, TranslationDict } from '../../types';
import { nbDateToEn, translateScaPrefix } from '../helpers';

const PSD2_KIND_EN: Readonly<Record<string, string>> = {
  'Utland / valuta': 'International / FX',
  Lønnsutbetaling: 'Payroll payment',
  Innenlandsbetaling: 'Domestic payment',
};

const PSD2_STATUS_EN: Readonly<Record<string, string>> = {
  'Klar for godkjenning': 'Ready for approval',
  'Venter på 2. godkjenner': 'Awaiting 2nd approver',
  'Godkjent (BankID)': 'Approved (BankID)',
  'Planlagt i bank': 'Scheduled in bank',
  'Under behandling i bank': 'Processing in bank',
  Betalt: 'Paid',
  'Delvis avvist': 'Partially rejected',
  Avvist: 'Rejected',
  Kansellert: 'Cancelled',
  'Krever handling': 'Action required',
  'Feilet ved opprettelse': 'Failed on creation',
};

export const PSD2_SHARED_EXACT: TranslationDict = {
  Pauset: 'Paused',
  Paus: 'Pause',
  'BIC/SWIFT (valgfritt)': 'BIC/SWIFT (optional)',
  Gyldighetstid: 'Validity period',
  'Start bankkobling': 'Start bank connection',
  'camt.053-kontoutskrifter': 'camt.053 bank statements',
  'og OCR/camt.054-filer manuelt.': 'and OCR/camt.054 files manually.',
  'Starter samtykke …': 'Starting consent …',
  'Fikk ikke startet bankkobling.': 'Could not start bank connection.',
  'Utløper snart': 'Expiring soon',
  Utløpt: 'Expired',
  Tilbakekalt: 'Revoked',
  'Oppdater saldo': 'Refresh balance',
  Bankgren: 'Bank branch',
  'Bruker-ID i banken': 'Bank user ID',
  Kontotype: 'Account type',
  'Bedriftskonto (BUSINESS)': 'Business account (BUSINESS)',
  'Ikke startet': 'Not started',
  'Manuell gjennomgang': 'Manual review',
  'Avvist / avbrutt': 'Rejected / cancelled',
  'Klar for godkjenning': 'Ready for approval',
  'Venter på 2. godkjenner': 'Awaiting 2nd approver',
  'Godkjent (BankID)': 'Approved (BankID)',
  'Planlagt i bank': 'Scheduled in bank',
  'Under behandling i bank': 'Processing in bank',
  'Under behandling': 'Processing',
  'Feilet ved opprettelse': 'Failed on creation',
  Innenlandsbetaling: 'Domestic payment',
  'Utland / valuta': 'International / FX',
  Lønnsutbetaling: 'Payroll payment',
  'Kansellert av bruker eller i nettbank': 'Cancelled by user or in online banking',
  'Valutakurs utløpt før godkjenning': 'FX quote expired before approval',
  'Delvis signert: venter på BankID-signering fra en 2. godkjenner (to-personers kontroll).':
    'Partially signed: awaiting BankID signing from a 2nd approver (dual control).',
  'Banken krever bekreftelse på SMS før betalingen fullføres.':
    'The bank requires SMS confirmation before the payment is completed.',
  'Ikke tilstrekkelig dekning på konto. Banken prøver igjen før eventuell avvisning.':
    'Insufficient funds in account. The bank will retry before declining.',
  'Kansellert av bruker eller i nettbank.': 'Cancelled by user or in online banking.',
  'Valutakurs utløpt før godkjenning.': 'Exchange rate expired before approval.',
  'Sverige (SE)': 'Sweden (SE)',
  'Opprett betaling i bank': 'Create payment in bank',
  'Internasjonal betalingstjeneste er stengt fredag kl. 23:00 til mandag kl. 08:00. SPOT-betalinger etter fredag kl. 16:00 utføres mandag. Ved valutaveksling inngås bindende valutakursavtale med tidsbegrenset kurs og kanselleringsgebyr ved avbrudd.':
    'International payments are closed from Friday 23:00 to Monday 08:00. SPOT payments after Friday 16:00 execute on Monday. Currency conversion enters a binding FX contract with a time-limited quote and cancellation fee on break.',
  'IBAN eller kontonummer': 'IBAN or account number',
  DE89370400440532013000: 'DE89370400440532013000',
  'BIC/SWIFT': 'BIC/SWIFT',
  COBADEFFXXX: 'COBADEFFXXX',
  'Kontonummer / IBAN': 'Account number / IBAN',
  'Jeg bekrefter at jeg inngår en bindende valutakursavtale og er kjent med at kansellering kan medføre kanselleringsgebyr.':
    'I confirm that I am entering a binding FX rate agreement and understand that cancellation may incur a cancellation fee.',
  'Automatisk synk': 'Auto-sync',
  'Automatisk synkronisering er satt på pause.': 'Automatic syncing is paused.',
  'Fikk ikke oppdatert innstillingen for automatisk synkronisering.':
    'Could not update the automatic syncing setting.',
  'Synkroniserer alle …': 'Syncing all …',
  'Ingen aktive tilkoblede bankkontoer var klare for synkronisering.':
    'No active connected bank accounts were ready to sync.',
  'Fikk ikke synkronisert alle bankkontoene.': 'Could not sync all bank accounts.',
  'Registrer i selskapet': 'Register in company',
  'Registrerer …': 'Registering …',
  'Fikk ikke registrert bankkontoen i selskapet.':
    'Could not register the bank account in the company.',
  'Last ned betalingsbevis (PDF)': 'Download payment proof (PDF)',
  'Laster ned PDF …': 'Downloading PDF …',
  'Betalingsbevis (PDF) lastet ned.': 'Payment proof (PDF) downloaded.',
  'Fikk ikke lastet ned betalingsbeviset (PDF).': 'Could not download the payment proof (PDF).',
  'Arkiver i dokumentarkiv': 'Archive in document archive',
  'Arkiverer …': 'Archiving …',
  'Fikk ikke arkivert betalingsbeviset i dokumentarkivet.':
    'Could not archive the payment proof in the document archive.',
  Gjenåpne: 'Reopen',
  'Bokfør betaling': 'Post payment',
  Hendelse: 'Event',
  'Administrer kontoer': 'Manage accounts',
  'Navn på kontoen': 'Account name',
  'Banksamtykket er tilbakekalt.': 'The bank consent has been revoked.',
  'Fikk ikke synkronisert transaksjoner fra banken.':
    'Could not sync transactions from the bank.',
  Tilkoblet: 'Connected',
  'Priser og gebyravtale for bankbetalinger': 'Pricing and fee agreement for bank payments',
  'Ikke godkjent': 'Not accepted',
  'Innenlands betaling': 'Domestic payment',
  'Innenlands lønn': 'Domestic payroll',
  'per gjennomført betaling': 'per completed payment',
  'Bare selskapets eier (faktureringstilgang) kan godta eller tilbakekalle gebyravtalen for bankbetalinger.':
    'Only a company owner (billing permission) can accept or revoke the bank payment fee agreement.',
};

export const PSD2_SHARED_PATTERNS: readonly PatternRule[] = [
  {
    pattern: /^(.+?) · (Signert|Venter på signering)$/,
    replace: (_m, name: string, st: string) =>
      `${name} · ${st === 'Signert' ? 'Signed' : 'Awaiting signature'}`,
  },
  {
    pattern: /^(.+?) Skann QR-koden under med bankappen\.$/,
    replace: (_m, prefix: string) =>
      `${translateScaPrefix(prefix)} Scan the QR code below with your bank app.`,
  },
  {
    pattern: /^(.+?) Åpner bankens godkjenningsside …$/,
    replace: (_m, prefix: string) =>
      `${translateScaPrefix(prefix)} Opening the bank approval page …`,
  },
  {
    pattern: /^Produkter: (.+?)( · .+)?$/,
    replace: (_m, prods: string, rest?: string) => {
      if (!rest) return `Products: ${prods}`;
      const trRest = rest
        .split(' · ')
        .map((part) => {
          if (part === 'Kurv ikke støttet') return 'Basket not supported';
          const maxB = /^Maks kurv: (\d+)$/.exec(part);
          if (maxB) return `Max basket: ${maxB[1]}`;
          const hist = /^Historikk: (\d+) mnd$/.exec(part);
          if (hist) return `History: ${hist[1]} mos`;
          return part;
        })
        .join(' · ');
      return `Products: ${prods}${trRest}`;
    },
  },
  {
    pattern:
      /^(?:(?:Bokført: |Disponibel: )[^·]+ · )*(?:Koblet til bankkonto [^·]+|Ikke registrert under Selskapet ennå)(?: · Sist synkronisert [^·]+)?$/,
    replace: (full: string) =>
      full
        .split(' · ')
        .map((part) => {
          if (part.startsWith('Bokført: ')) return `Booked: ${part.slice(9)}`;
          if (part.startsWith('Disponibel: ')) return `Available: ${part.slice(12)}`;
          if (part.startsWith('Koblet til bankkonto ')) {
            return `Linked to bank account ${part.slice(21)}`;
          }
          if (part === 'Ikke registrert under Selskapet ennå') {
            return 'Not registered under Company yet';
          }
          if (part.startsWith('Sist synkronisert ')) {
            return `Last synced ${nbDateToEn(part.slice(18))}`;
          }
          return part;
        })
        .join(' · '),
  },
  {
    pattern: /^(.+?) · (\d+) linjer · (.+?) \((.+?)\)$/,
    replace: (_m, ref: string, count: string, amt: string, dt: string) =>
      `${ref} · ${count} ${count === '1' ? 'line' : 'lines'} · ${amt} (${nbDateToEn(dt)})`,
  },
  {
    pattern: /^(.+?) \(([^)]+)\) · (.+?) · Forfall (.+?)( · .+)?$/,
    replace: (_m, name: string, acct: string, amt: string, due: string, rest?: string) =>
      `${name} (${acct}) · ${amt} · Due ${nbDateToEn(due)}${rest ?? ''}`,
  },
  {
    pattern: /^Bindende kurs utløper om (.+)$/,
    replace: 'Binding rate expires in $1',
  },
  {
    pattern: /^Velg betaling til (.+) for godkjenning$/,
    replace: 'Select payment to $1 for approval',
  },
  {
    pattern: /^(Utland \/ valuta|Lønnsutbetaling|Innenlandsbetaling) · (.+?) · (.+)$/,
    replace: (_m, kind: string, name: string, amt: string) =>
      `${Object.hasOwn(PSD2_KIND_EN, kind) ? PSD2_KIND_EN[kind] : kind} · ${name} · ${amt}`,
  },
  {
    pattern: /^Til (.+?) · Forfall (.+?)( · .+)?$/,
    replace: (_m, dest: string, due: string, rest?: string) => {
      const trRest = rest ? rest.replace(/ · Kurv (\S+)/g, ' · Basket $1') : '';
      return `To ${dest} · Due ${nbDateToEn(due)}${trRest}`;
    },
  },
  {
    pattern: /^(Termin \(FWD\)|SPOT) · (.+)$/,
    replace: (_m, kind: string, rest: string) => {
      const enKind = kind === 'Termin (FWD)' ? 'Forward (FWD)' : 'SPOT';
      const enRest = rest
        .replace(/\bKurs: /g, 'Rate: ')
        .replace(/\bBelastning: /g, 'Debit: ');
      return `${enKind} · ${enRest}`;
    },
  },
  {
    pattern: /^Samtykkestatus: (.+?)\.(?: Fant (\d+) konto\(er\)\.)?$/,
    replace: (_m, st: string, count?: string) =>
      `Consent status: ${st}.${count ? ` Found ${count} account(s).` : ''}`,
  },
  {
    pattern: /^Sanntidssaldo oppdatert: bokført (.+?), disponibel (.+)\.$/,
    replace: 'Real-time balance updated: booked $1, available $2.',
  },
  {
    pattern:
      /^Synkronisert \((.+?)–(.+?)\): (\d+) nye bevegelser lagt til i Bankavstemming, (\d+) fantes fra før(?:, (\d+) ikke bokført ennå)?\.$/,
    replace: (
      _m,
      fromD: string,
      toD: string,
      added: string,
      known: string,
      skipped?: string,
    ) =>
      `Synced (${fromD}–${toD}): ${added} new transactions added to Bank reconciliation, ${known} already existed${skipped ? `, ${skipped} not yet booked` : ''}.`,
  },
  {
    pattern:
      /^(\d+) betaling\(er\) opprettet og klare for BankID-godkjenning; (\d+) feilet \(se detaljer under\)\.$/,
    replace:
      '$1 payment(s) created and ready for BankID approval; $2 failed (see details below).',
  },
  {
    pattern: /^(\d+) betaling\(er\) opprettet i banken og klare for BankID-godkjenning under\.$/,
    replace: '$1 payment(s) created in the bank and ready for BankID approval below.',
  },
  {
    pattern: /^Status fra banken: (.+)\.$/,
    replace: (_m, st: string) =>
      `Status from bank: ${Object.hasOwn(PSD2_STATUS_EN, st) ? PSD2_STATUS_EN[st] : st}.`,
  },
  {
    pattern: /^Kansellering behandlet \((.+?)\)\. Status: (.+)\.$/,
    replace: (_m, reqSt: string, st: string) =>
      `Cancellation processed (${reqSt}). Status: ${Object.hasOwn(PSD2_STATUS_EN, st) ? PSD2_STATUS_EN[st] : st}.`,
  },
  {
    pattern: /^Samtykke opprettet\. Fortsett i nettbanken via (.+)\.$/,
    replace: 'Consent created. Continue in online banking via $1.',
  },
  {
    pattern:
      /^Synkroniserte (\d+) konto\(er\): (\d+) nye bevegelser \((\d+) fantes fra før\)(?:, (\d+) KID-treff mot åpne fakturaer)?(?:, (\d+) hoppet over)?(?:, (\d+) feilet)?\.$/,
    replace: (
      _m,
      synced: string,
      added: string,
      known: string,
      kid?: string,
      skipped?: string,
      failed?: string,
    ) =>
      `Synced ${synced} account(s): ${added} new transactions (${known} already existed)${kid ? `, ${kid} KID matches against open invoices` : ''}${skipped ? `, ${skipped} skipped` : ''}${failed ? `, ${failed} failed` : ''}.`,
  },
  {
    pattern: /^Bankkonto (.+?) ble registrert i selskapet \(hovedbokskonto (.+?)\)\.$/,
    replace: 'Bank account $1 was registered in the company (GL account $2).',
  },
  {
    pattern: /^Bankkonto (.+?) ble koblet til eksisterende konto i selskapet\.$/,
    replace: 'Bank account $1 was linked to an existing account in the company.',
  },
  {
    pattern: /^Betalingsbevis arkivert i dokumentarkivet \((.+?)\)\.$/,
    replace: 'Payment proof archived in the document archive ($1).',
  },
  {
    pattern: /^Påløpt ufakturert: (.+) av (.+) \(eks\. mva\)$/,
    replace: 'Accrued unbilled: $1 of $2 (excl. VAT)',
  },
  {
    pattern: /^(.+) igjen til fakturering$/,
    replace: '$1 remaining until invoicing',
  },
  {
    pattern:
      /^(\d+) innenlands betalinger · (\d+) lønnstransaksjoner · (\d+) utenlandsbetalinger · Tidligere fakturert: (.+) eks\. mva$/,
    replace:
      '$1 domestic payments · $2 salary transactions · $3 international payments · Previously invoiced: $4 excl. VAT',
  },
  {
    pattern: /^Gebyravtale godkjent (.+) \(versjon ([^)]+)\)(.*)\.$/,
    replace: (_m, dt: string, ver: string, rest: string) =>
      `Fee agreement accepted ${nbDateToEn(dt)} (version ${ver})${rest.replace('Faktura-e-post:', 'Billing email:')}.`,
  },
  {
    pattern:
      /^Pris: (.+) eks\. mva per gjennomført innenlands betaling \(fakturert månedlig ved (.+?)\)\.$/,
    replace: 'Price: $1 excl. VAT per completed domestic payment (invoiced monthly at $2).',
  },
  {
    pattern:
      /^Pris: (.+) per gjennomført utenlandsbetaling \(kun bankens eventuelle valutakurs\/gebyr gjelder\)\.$/,
    replace:
      'Price: $1 per completed international payment (only any bank FX rate/fees apply).',
  },
  {
    pattern:
      /^Pris: (.+) eks\. mva per gjennomført innenlands lønnstransaksjon og (.+) for utenlandsk lønn\.$/,
    replace:
      'Price: $1 excl. VAT per completed domestic salary transaction and $2 for international payroll.',
  },
  {
    pattern:
      /^Pris per gjennomført betaling i bunten: (.+) innenlands, (.+) utland \(eks\. mva, fakturert månedlig ved (.+?)\)\.$/,
    replace:
      'Price per completed payment in the batch: $1 domestic, $2 international (excl. VAT, invoiced monthly at $3).',
  },
];
