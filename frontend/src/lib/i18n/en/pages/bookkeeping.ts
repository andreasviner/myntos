/**
 * English translation bundle for bookkeeping routes:
 * /kontantstrom/, /bilag/, /dokumentarkiv/, /manuelt-bilag/, /regnskap/, /kontoplan/,
 * /avdelinger/, /perioder/, /periodisering/, /anlegg/, /avstemming/,
 * /inngaende-balanse/, /tidligere-program/.
 */

import type { PatternRule, TranslationBundle } from '../../types';
import {
  ACCOUNT_DESCRIPTIONS_EN,
  CASH_FLOW_LABELS_EN,
  DOMAIN_STATUS_AND_LABELS_EN,
  JOURNAL_DESCRIPTIONS_EN,
  SPECIAL_VOUCHER_LABELS_EN,
} from '../ledger_catalog';

const NB_MONTH_TO_EN: Record<string, string> = {
  januar: 'January',
  februar: 'February',
  mars: 'March',
  april: 'April',
  mai: 'May',
  juni: 'June',
  juli: 'July',
  august: 'August',
  september: 'September',
  oktober: 'October',
  november: 'November',
  desember: 'December',
};

function translateMonth(raw: string): string {
  return NB_MONTH_TO_EN[raw.toLowerCase()] ?? raw;
}

const CASH_FLOW_LOOKUP_LOWER: Readonly<Record<string, string>> = Object.fromEntries(
  Object.entries(CASH_FLOW_LABELS_EN).map(([nb, en]) => [nb.toLowerCase(), en]),
);

function lowercaseUnlessAcronym(text: string): string {
  if (text.length === 0) return text;
  if (
    /^(?:VAT|SAF-T|SIE4|GBAT10|EHF|A-melding|Z-report|Kronel|Myntos|Tripletex|NOK|NAV|OTP|RMP|ZIP|CSV|PDF|XML|Excel)\b/.test(
      text,
    )
  ) {
    return text;
  }
  return text[0]!.toLowerCase() + text.slice(1);
}

function translateCashFlowLabel(raw: string): string {
  const trimmed = raw.trim();
  if (Object.hasOwn(CASH_FLOW_LABELS_EN, trimmed)) return CASH_FLOW_LABELS_EN[trimmed]!;
  if (Object.hasOwn(SPECIAL_VOUCHER_LABELS_EN, trimmed)) return SPECIAL_VOUCHER_LABELS_EN[trimmed]!;
  const rev = /^(Refusjon|Kreditnota): (.+)$/.exec(trimmed);
  if (rev !== null) {
    const base = CASH_FLOW_LOOKUP_LOWER[rev[2]!.trim().toLowerCase()];
    if (base !== undefined) {
      return `${rev[1] === 'Refusjon' ? 'Refund' : 'Credit note'}: ${lowercaseUnlessAcronym(base)}`;
    }
  }
  return raw;
}

const EXPORT_TYPE_LOWER_EN: Readonly<Record<string, string>> = Object.fromEntries([
  ['saf-t financial (xml)', 'SAF-T Financial (XML)'],
  ['saf-t financial (zip)', 'SAF-T Financial (ZIP)'],
  ...Object.entries(DOMAIN_STATUS_AND_LABELS_EN).map(([nb, en]) => [
    nb.toLowerCase(),
    lowercaseUnlessAcronym(en),
  ]),
]);

const JOURNAL_SHORT_LABELS_EN: Readonly<Record<string, string>> = {
  Betaling: 'Payments',
  Faktura: 'Invoices',
  'Mva-oppgjør': 'VAT settlement',
  'Inngående balanse': 'Opening balance',
  'Tidligere program': 'Previous program',
  'Manuelt bilag': 'Manual voucher',
  Periodisering: 'Accruals',
  Årsavslutning: 'Year-end closing',
  ...JOURNAL_DESCRIPTIONS_EN,
};

const DIMENSION_NAME_EN: Readonly<Record<string, string>> = {
  Avdeling: 'Department',
  Prosjekt: 'Project',
  Driftsgren: 'Branch',
};

function translateVoucherRef(raw: string): string {
  if (raw === 'et bilag i et annet år') return 'a voucher in another year';
  const m = /^bilag (.+)$/.exec(raw);
  return m !== null ? `voucher ${m[1]}` : raw;
}

function translateSpan(raw: string): string {
  const m = /^fra (.+) til (.+)$/.exec(raw.trim());
  return m !== null ? `from ${m[1]} to ${m[2]}` : raw;
}

const DETECT_SUMMARY_EXACT_EN: Readonly<Record<string, string>> = {
  'Kontoutskrift fra bank (ISO 20022 camt.053). Importeres under Bank.':
    'Bank statement (ISO 20022 camt.053). Import under Bank.',
  'EHF-faktura eller kreditnota. Importeres under Innkommende fakturaer.':
    'EHF invoice or credit note. Import under Incoming invoices.',
  'Mva-melding (XML) fra Altinn / Skatteetaten. Importeres under Mva-melding.':
    'VAT return (XML) from Altinn / Skatteetaten. Import under VAT return.',
  'Avstemmingsrapport for a-melding (A07). Importeres under A-melding.':
    'A-melding reconciliation report (A07). Import under A-melding.',
  'PDF-filen er større enn 200 MB. Skriv ut en kortere periode om gangen.':
    'The PDF file is larger than 200 MB. Print a shorter period at a time.',
  'PDF-filen kunne ikke leses. Kontroller at den ikke er passordbeskyttet eller skadet.':
    'The PDF file could not be read. Check that it is not password-protected or corrupted.',
  'Dette er en vanlig PDF, ikke en samlet bilagsutskrift fra Tripletex. Enkeltvedlegg kan legges rett på hvert bilag under Bilag (eller Innkommende for nye fakturaer). Har du mange PDF-er fra det gamle programmet, kan du samle dem i en ZIP-fil og slippe ZIP-en her.':
    'This is a regular PDF, not a combined voucher printout from Tripletex. Individual attachments can be added directly on each voucher under Vouchers (or Inbox for new invoices). If you have many PDFs from your previous program, place them in a ZIP archive and drop the ZIP here.',
  'Excel-filen er større enn 50 MB. Eksporter ett år om gangen eller bruk SAF-T.':
    'The Excel file is larger than 50 MB. Export one year at a time or use SAF-T.',
  'Regnearket har ingen regnskapsdata som Myntos gjenkjenner.':
    'The spreadsheet contains no accounting data that Myntos recognises.',
  'Regnearket inneholder verken hovedbok, saldobalanse, fakturaer, utgifter, kunder/leverandører eller produkter som Myntos gjenkjenner.':
    'The spreadsheet does not contain a general ledger, trial balance, invoices, expenses, customers/suppliers, or products that Myntos recognises.',
  'ZIP-filen er skadet og kan ikke åpnes. Last den ned på nytt.':
    'The ZIP file is corrupted and cannot be opened. Download it again.',
  'ZIP-arkivet inneholder verken SAF-T, hovedbok eller gjenkjennelige bilagsvedlegg.':
    'The ZIP archive contains neither SAF-T, a general ledger, nor recognisable voucher attachments.',
  'Filen er tom.': 'The file is empty.',
  'Filen ble ikke gjenkjent som SAF-T, Tripletex CSV, SIE4, GBAT10, hovedbok, saldobalanse, faktura-/utgiftsliste, kontakt-/produktliste eller bilagsarkiv.':
    'The file was not recognised as SAF-T, Tripletex CSV, SIE4, GBAT10, general ledger, trial balance, invoice/expense list, contact/product list, or voucher archive.',
};

function translateDetectSummary(raw: string): string | null {
  if (Object.hasOwn(DETECT_SUMMARY_EXACT_EN, raw)) return DETECT_SUMMARY_EXACT_EN[raw]!;
  const xlErr = /^Excel-filen kunne ikke leses: (.+)\.$/.exec(raw);
  if (xlErr !== null) return `The Excel file could not be read: ${xlErr[1]}.`;
  const xmlRoot =
    /^XML-fil med rotelement «(.+)» \(ikke SAF-T, camt\.053, EHF, mva-melding eller A07\)\.$/.exec(
      raw,
    );
  if (xmlRoot !== null) {
    return `XML file with root element "${xmlRoot[1]}" (not SAF-T, camt.053, EHF, VAT return, or A07).`;
  }
  return null;
}

function translateKeptSummaryText(raw: string): string {
  return raw
    .replace(/La ([\d\s\u00a0]+) vedlegg rett på bilagene\./g, (_m, n: string) =>
      `Attached ${n} ${n.trim() === '1' ? 'file' : 'files'} straight onto vouchers.`,
    )
    .replace(/([\d\s\u00a0]+) bilagsvedlegg var lagt på fra før\./g, (_m, n: string) =>
      `${n} voucher ${n.trim() === '1' ? 'attachment was' : 'attachments were'} already attached.`,
    )
    .replace(/La til ([\d\s\u00a0]+) produkt(?:er)?\./g, (_m, n: string) =>
      `Added ${n} ${n.trim() === '1' ? 'product' : 'products'}.`,
    )
    .replace(/Tok vare på ([\d\s\u00a0]+) dokument(?:er)? fra eksporten\./g, (_m, n: string) =>
      `Archived ${n} ${n.trim() === '1' ? 'document' : 'documents'} from the export.`,
    )
    .replace(/([\d\s\u00a0]+) dokument(?:er)? var tatt vare på fra før\./g, (_m, n: string) =>
      `${n} ${n.trim() === '1' ? 'document was' : 'documents were'} already archived.`,
    )
    .replace(/([\d\s\u00a0]+) fil(?:er)? i eksporten ble ikke tatt vare på\./g, (_m, n: string) =>
      `${n} ${n.trim() === '1' ? 'file' : 'files'} in the export ${n.trim() === '1' ? 'was' : 'were'} not archived.`,
    );
}

function translateAddedList(raw: string): string {
  return raw
    .split(', ')
    .map((item) =>
      item
        .replace(/^([\d\s\u00a0]+) konto(?:er)?$/, (_m, n: string) =>
          `${n} ${n.trim() === '1' ? 'account' : 'accounts'}`,
        )
        .replace(
          /^([\d\s\u00a0]+) (?:kunde eller leverandør|kunder og leverandører)$/,
          (_m, n: string) =>
            `${n} ${n.trim() === '1' ? 'customer or supplier' : 'customers and suppliers'}`,
        )
        .replace(
          /^([\d\s\u00a0]+) (?:avdeling eller produkt|avdelinger og produkter)$/,
          (_m, n: string) =>
            `${n} ${n.trim() === '1' ? 'department or product' : 'departments and products'}`,
        )
        .replace(/^([\d\s\u00a0]+) produkt(?:er)?$/, (_m, n: string) =>
          `${n} ${n.trim() === '1' ? 'product' : 'products'}`,
        ),
    )
    .join(', ');
}

const PATTERNS: readonly PatternRule[] = [
  // --- Shared dynamic patterns across bookkeeping pages ---
  {
    pattern: /^Org\.nr\. (.+)$/,
    replace: 'Org. no. $1',
  },
  {
    pattern: /^([\d\s\u00a0]+) bilag$/,
    replace: (_m, n) => `${n} ${n.trim() === '1' ? 'voucher' : 'vouchers'}`,
  },
  {
    pattern: /^([\d\s\u00a0]+) bilag\.$/,
    replace: (_m, n) => `${n} ${n.trim() === '1' ? 'voucher' : 'vouchers'}.`,
  },
  {
    pattern: /^([\d\s\u00a0]+) linjer?$/,
    replace: (_m, n) => `${n} ${n.trim() === '1' ? 'line' : 'lines'}`,
  },
  {
    pattern: /^([\d\s\u00a0]+) dokument(?:er)?$/,
    replace: (_m, n) => `${n} ${n.trim() === '1' ? 'document' : 'documents'}`,
  },
  {
    pattern: /^(.+) via «(.+)»$/,
    replace: (_m, who, via) => `${who === 'Ukjent' ? 'Unknown' : who} via "${via}"`,
  },
  {
    pattern: /^via «(.+)»$/,
    replace: 'via "$1"',
  },
  {
    pattern: /^Måned (\d+)$/,
    replace: 'Month $1',
  },
  {
    pattern:
      /^(Januar|Februar|Mars|April|Mai|Juni|Juli|August|September|Oktober|November|Desember) (\d{4}) \((\d+) mnd\)$/i,
    replace: (_m, mon, year, n) => `${translateMonth(mon)} ${year} (${n} mo)`,
  },
  {
    pattern: /^(\d{4}-\d{2}) \((\d+) mnd\)$/,
    replace: '$1 ($2 mo)',
  },
  {
    pattern:
      /^(Januar|Februar|Mars|April|Mai|Juni|Juli|August|September|Oktober|November|Desember) (\d{4})$/i,
    replace: (_m, mon, year) => `${translateMonth(mon)} ${year}`,
  },

  // --- /kontantstrom/ ---
  {
    pattern: /^(\d+) føringer mangler$/,
    replace: '$1 entries missing receipts',
  },
  {
    pattern: /^(\d+) føring(?:er)? i (\d{4})$/,
    replace: (_m, n, year) => `${n} ${n === '1' ? 'entry' : 'entries'} in ${year}`,
  },
  {
    pattern: /^Bilag (.+) er rettet · Nytt bilag (.+)$/,
    replace: 'Voucher $1 corrected · New voucher $2',
  },
  {
    pattern: /^Inntekt registrert · Bilag (.+)$/,
    replace: 'Income recorded · Voucher $1',
  },
  {
    pattern: /^Betaling registrert · Bilag (.+)$/,
    replace: 'Payment recorded · Voucher $1',
  },
  {
    pattern: /^Utgift registrert · Bilag (.+)$/,
    replace: 'Expense recorded · Voucher $1',
  },
  {
    pattern: /^((?:[−-]?NOK\s[\d,.\s]+|.+ kr)) (inn|ut)((?: · .*)?)$/,
    replace: (_m, amount, dir, rest) => {
      const enRest = rest
        ? rest
            .split(' · ')
            .map((seg: string, idx: number) => {
              if (idx === 0) return seg;
              if (seg === '1 bilagsfil lagret') return '1 supporting file saved';
              const filesMatch = /^(\d+) bilagsfiler lagret$/.exec(seg);
              if (filesMatch !== null) return `${filesMatch[1]} supporting files saved`;
              return translateCashFlowLabel(seg);
            })
            .join(' · ')
        : '';
      return `${amount} ${dir === 'inn' ? 'in' : 'out'}${enRest}`;
    },
  },
  {
    pattern: /^(\d+) bilagsfiler lagret$/,
    replace: '$1 supporting files saved',
  },
  {
    pattern: /^Bilagsfiler \((\d+)\)$/,
    replace: 'Supporting files ($1)',
  },
  {
    pattern: /^Åpne bilag (.+)$/,
    replace: 'Open voucher $1',
  },
  // --- /kontantstrom/ bulk Excel import ---
  {
    pattern: /^Alle \((\d+)\)$/,
    replace: 'All ($1)',
  },
  {
    pattern: /^Klare \((\d+)\)$/,
    replace: 'Ready ($1)',
  },
  {
    pattern: /^Feil \((\d+)\)$/,
    replace: 'Errors ($1)',
  },
  {
    pattern: /^Bokfør (\d+) betaling(?:er)?$/,
    replace: (_m, n) => `Post ${n} ${n === '1' ? 'payment' : 'payments'}`,
  },
  {
    pattern:
      /^Forhåndsvisning klar: (\d+) av (\d+) rader kan bokføres \((\d+) feil\)\. Klikk «Rett» eller «Tilpass» på hver rad\.$/,
    replace: (_m, valid, total, errs) =>
      `Preview ready: ${valid} of ${total} rows can be posted (${errs} ${errs === '1' ? 'error' : 'errors'}). Click "Correct" or "Adjust" on any row.`,
  },
  {
    pattern:
      /^Forhåndsvisning klar: (\d+) av (\d+) rader kan bokføres\. Klikk «Tilpass» hvis du vil justere en rad før bokføring\.$/,
    replace:
      'Preview ready: $1 of $2 rows can be posted. Click "Adjust" if you want to edit any row before posting.',
  },
  {
    pattern: /^Forhåndsvisning klar: (\d+) av (\d+) rader kan bokføres \((\d+) feil\)\.$/,
    replace: (_m, valid, total, errs) =>
      `Preview ready: ${valid} of ${total} rows can be posted (${errs} ${errs === '1' ? 'error' : 'errors'}).`,
  },
  {
    pattern: /^Forhåndsvisning klar: (\d+) av (\d+) rader kan bokføres\.$/,
    replace: 'Preview ready: $1 of $2 rows can be posted.',
  },
  {
    pattern:
      /^Ingen rader kan bokføres ennå \((\d+) feil\)\. Klikk «Rett» på en rad for å tilpasse den direkte her, eller last opp en ny fil\.$/,
    replace: (_m, errs) =>
      `No rows can be posted yet (${errs} ${errs === '1' ? 'error' : 'errors'}). Click "Correct" on a row to adjust it right here, or upload another file.`,
  },
  {
    pattern:
      /^Ingen valgte rader kan bokføres \((\d+) feil\)\. Klikk «Rett» på en rad for å justere den\.$/,
    replace: (_m, errs) =>
      `No selected rows can be posted (${errs} ${errs === '1' ? 'error' : 'errors'}). Click "Correct" on a row to adjust it.`,
  },
  {
    pattern: /^Oppdatert: (\d+) av (\d+) valgte rader kan bokføres \((\d+) feil\)\.$/,
    replace: (_m, ready, total, errs) =>
      `Updated: ${ready} of ${total} selected rows can be posted (${errs} ${errs === '1' ? 'error' : 'errors'}).`,
  },
  {
    pattern: /^Oppdatert: (\d+) av (\d+) valgte rader er klare for bokføring\.$/,
    replace: 'Updated: $1 of $2 selected rows are ready to post.',
  },
  {
    pattern: /^Ingen rader kan bokføres \((\d+) feil\)\. Rett feilene i filen og last opp på nytt\.$/,
    replace: (_m, errs) =>
      `No rows can be posted (${errs} ${errs === '1' ? 'error' : 'errors'}). Fix the errors in the file and upload again.`,
  },
  {
    pattern: /^Bokførte (\d+) betaling(?:er)? i registeret\.$/,
    replace: (_m, n) => `Posted ${n} ${n === '1' ? 'payment' : 'payments'} to the register.`,
  },
  {
    pattern: /^Bokførte (\d+) betaling(?:er)? i registeret \((\d+) rader ble hoppet over pga\. feil\)\.$/,
    replace: (_m, n, errs) =>
      `Posted ${n} ${n === '1' ? 'payment' : 'payments'} to the register (${errs} ${errs === '1' ? 'row was' : 'rows were'} skipped due to errors).`,
  },
  {
    pattern: /^(\d+) av (\d+) rader klare$/,
    replace: '$1 of $2 rows ready',
  },
  {
    pattern: /^(\d+) rader har feil$/,
    replace: (_m, n) => `${n} ${n === '1' ? 'row has' : 'rows have'} errors`,
  },
  {
    pattern:
      /^(\d+) rad(?:er)? ligner allerede bokførte betalinger på samme dato og beløp\. Fjern avkrysningen på duplikater eller kontroller før du bokfører\.$/,
    replace: (_m, n) =>
      `${n} ${n === '1' ? 'row matches an' : 'rows match'} already-posted payment${n === '1' ? '' : 's'} with the same date and amount. Uncheck duplicates or review before posting.`,
  },
  {
    pattern: /^(\d+) rad(?:er)? ligner allerede bokførte betalinger på samme dato og beløp\. Kontroller før du bokfører for å unngå dobbeltføring\.$/,
    replace: (_m, n) =>
      `${n} ${n === '1' ? 'row matches an' : 'rows match'} already-posted payment${n === '1' ? '' : 's'} with the same date and amount. Review before posting to avoid duplicates.`,
  },
  {
    pattern:
      /^(\d+) rad(?:er)? har mva-beløp som overstiger vanlig sats for totalbeløpet \(for eksempel ved avgiftsfritt fradrag, strømstøtte eller tidligere overbetaling\)\. Kontroller mot fakturaen før du bokfører\.$/,
    replace: (_m, n) =>
      `${n} ${n === '1' ? 'row has a' : 'rows have'} VAT amount higher than the standard rate for the total (for example due to a VAT-free deduction, electricity subsidy, or prior overpayment). Verify against the invoice before posting.`,
  },
  {
    pattern:
      /^(\d+) rad(?:er)? har omvendt avgiftsplikt med fradragsrett \((.+)\)\. Utgående og inngående mva føres samtidig og går i null \(0 kr ekstra å betale\), men rapporteres på mva-meldingen\. For allerede leverte terminer uten denne koden kan du bruke mva-kode 0\.$/,
    replace: (_m, n, amount) =>
      `${n} ${n === '1' ? 'row uses' : 'rows use'} reverse-charge VAT with deduction (${amount}). Output and input VAT cancel out to 0 NOK payable while reporting on the VAT return. For historical periods already filed without this code, you can use VAT code 0.`,
  },
  {
    pattern: /^Høy mva: (.+) mva og (.+) avgiftsfritt fradrag\. Sjekk mot fakturaen\.$/,
    replace: 'High VAT: $1 VAT and $2 VAT-free deduction. Verify against the invoice.',
  },
  {
    pattern: /^Øresavrunding: (.+) mva og (.+) uten mva\.$/,
    replace: 'Invoice rounding: $1 VAT and $2 VAT-free.',
  },
  {
    pattern: /^Delvis mva: (.+) mva og (.+) uten mva\.$/,
    replace: 'Partial VAT: $1 VAT and $2 VAT-free.',
  },
  {
    pattern: /^Ta med rad (\d+)$/,
    replace: 'Include row $1',
  },
  {
    pattern: /^(\d+) betaling(?:er)? krever bilag etter bokføringsloven\. Du kan legge ved kvitteringer på hvert bilag i registeret etterpå\.$/,
    replace: (_m, n) =>
      `${n} ${n === '1' ? 'payment requires' : 'payments require'} supporting documentation under Norwegian bookkeeping law. You can attach receipts to each voucher in the register afterwards.`,
  },
  {
    pattern: /^Valgt fil: (.+)$/,
    replace: 'Selected file: $1',
  },
  {
    pattern: /^bokført som bilag (.+)$/,
    replace: 'posted as voucher $1',
  },
  {
    pattern: /^Vis de (\d+) filene$/,
    replace: 'Show all $1 files',
  },
  {
    pattern: /^Rediger bilag (.+)$/,
    replace: 'Edit voucher $1',
  },
  {
    pattern: /^Velg bilag (.+) for mva-endring$/,
    replace: 'Select voucher $1 for VAT change',
  },
  {
    pattern: /^(\d+) valgt$/,
    replace: '$1 selected',
  },
  {
    pattern: /^Endrer mva-kode … (\d+) av (\d+)$/,
    replace: 'Updating VAT code … $1 of $2',
  },
  {
    pattern: /^Endret mva-kode til (.+) på (\d+) betaling(?:er)?\.$/,
    replace: (_m, code, n) =>
      `Updated VAT code to ${code} on ${n} ${n === '1' ? 'payment' : 'payments'}.`,
  },
  {
    pattern: /^Alle de valgte betalingene hadde allerede mva-kode (.+)\.$/,
    replace: 'All selected payments already had VAT code $1.',
  },
  {
    pattern: /^Oppdaterte (\d+) av (\d+) betalinger\. (.+)$/,
    replace: 'Updated $1 of $2 payments. $3',
  },
  {
    pattern: /^(.+): klarte ikke å endre mva-kode\.$/,
    replace: '$1: could not update VAT code.',
  },
  {
    pattern: /^Viser (\d+) betaling(?:er)? \(flere finnes\)$/,
    replace: (_m, n) =>
      `Showing ${n} ${n === '1' ? 'payment' : 'payments'} (more available)`,
  },
  {
    pattern: /^Viser (\d+) betaling(?:er)?$/,
    replace: (_m, n) => `Showing ${n} ${n === '1' ? 'payment' : 'payments'}`,
  },
  {
    pattern: /^Bilag (.+) er motpostert\.$/,
    replace: 'Voucher $1 has been reversed.',
  },
  {
    pattern: /^Sammensatt bilag, (\d+) linjer$/,
    replace: 'Split entry, $1 lines',
  },
  {
    pattern: /^Beløp, linje (\d+)$/,
    replace: 'Amount, line $1',
  },
  {
    pattern: /^Type, linje (\d+)$/,
    replace: 'Type, line $1',
  },
  {
    pattern: /^Mva-kode, linje (\d+)$/,
    replace: 'VAT code, line $1',
  },
  {
    pattern: /^Konto, linje (\d+)$/,
    replace: 'Account, line $1',
  },
  {
    pattern: /^Velg hva linje (\d+) gjaldt\.$/,
    replace: 'Select what line $1 was for.',
  },
  {
    pattern: /^Skriv beløpet på linje (\d+), større enn null\.$/,
    replace: 'Enter an amount greater than zero on line $1.',
  },
  {
    pattern:
      /^Vi kan ikke lese beløpet på linje (.+)\. Skriv det med komma eller punktum foran ørene, som 1 250,50\.$/,
    replace:
      'Cannot read the amount on line $1. Use a comma or dot before the decimals, such as 1,250.50.',
  },
  {
    pattern:
      /^Til sammen (.+) (inn på|ut fra) kontoen\. Sjekk at det stemmer med det banken viser\.$/,
    replace: (_m, amount, dir) =>
      `Total ${amount} ${dir === 'inn på' ? 'into' : 'out of'} the account. Check that this matches your bank statement.`,
  },
  {
    pattern: /^Leser (\d+) dokumenter … bilder tar litt tid\.$/,
    replace: 'Reading $1 documents … images take a moment.',
  },
  {
    pattern: /^Leser tekst fra (\d+) bilder …$/,
    replace: 'Reading text from $1 images …',
  },
  {
    pattern: /^Leser tekst fra (\d+) dokumenter …$/,
    replace: 'Reading text from $1 documents …',
  },
  {
    pattern: /^Analyserer bilde (\d+)\/(\d+) …$/,
    replace: 'Analyzing image $1/$2 …',
  },
  {
    pattern: /^Ferdig med (\d+)\/(\d+) bilder …$/,
    replace: 'Analyzed $1/$2 images …',
  },
  {
    pattern: /^Analyserer (\d+) bilder samtidig og fyller ut feltene …$/,
    replace: 'Analyzing $1 images together and filling in fields …',
  },
  {
    pattern: /^Dra PDF-en hit, eller velg fil\. Maks (.+)\.$/,
    replace: 'Drop the PDF here, or choose a file. Max $1.',
  },
  {
    pattern: /^Betaling av mva for (.+)$/,
    replace: 'VAT payment for $1',
  },
  {
    pattern: /^Tilbakebetaling av mva for (.+)$/,
    replace: 'VAT refund for $1',
  },
  {
    pattern: /^Betalingen for (.+) er allerede ført, som bilag (.+)\.$/,
    replace: 'The payment for $1 has already been recorded as voucher $2.',
  },
  {
    pattern: /^Denne meldingen for (.+) har ingen betaling å føre\.$/,
    replace: 'This return for $1 has no payment to record.',
  },
  {
    pattern:
      /^Betalingen på bilag (.+) skjedde ikke, og skal ut av regnskapet\?\s+Den opprinnelige føringen blir stående og en motsatt føring legges ved siden av, slik bokføringsloven krever\. Skal betalingen bli stående, men med andre opplysninger, bruk «Rediger» i stedet\.$/,
    replace:
      'Did the payment on voucher $1 not happen and should be removed from the books? The original entry remains in the ledger and an offsetting reversal is posted alongside it, as required by the Norwegian Bookkeeping Act. If the payment did take place with different details, use "Edit" instead.',
  },
  {
    pattern:
      /^Du redigerer bilag (.+)\. Når du lagrer, blir den opprinnelige føringen motpostert og den rettede lagt inn, slik bokføringsloven krever\. Regnskapet viser da alle tre\.$/,
    replace:
      'You are editing voucher $1. When you save, the original entry is reversed and the corrected one is posted, as required by the Norwegian Bookkeeping Act. The ledger will show all three.',
  },
  {
    pattern:
      /^Selskapet var mva-registrert på denne datoen \(til og med (.+)\), så mva-koder er tilgjengelige\.$/,
    replace:
      'The company was VAT-registered on this date (through $1), so VAT codes are available.',
  },
  {
    pattern:
      /^Vi fikk ikke lagt (.+) inn som motpart, så betalingen er ikke ført\. Velg «ingen valgt» og før den, eller prøv igjen\.$/,
    replace:
      'Could not add $1 as a counterparty, so the payment was not recorded. Select "none selected" and record it, or try again.',
  },
  {
    pattern:
      /^Føringen er lagret, men disse dokumentene ble ikke lastet opp: (.+)\. Legg dem ved på nytt fra registeret under\.$/,
    replace:
      'The entry has been saved, but these documents failed to upload: $1. Attach them again from the register below.',
  },
  {
    pattern: /^Vi fikk ikke lest bilaget: (.+) Fyll ut skjemaet selv\.$/,
    replace: 'Could not read the receipt: $1 Fill in the form manually.',
  },
  {
    pattern: /^Vi fikk ikke oppdatert forslaget: (.+)$/,
    replace: 'Could not update the suggestion: $1',
  },
  {
    pattern: /^En føring mangler bilag\. Legg ved PDF-en i registeret under\.$/,
    replace: '1 entry is missing a receipt. Attach the PDF in the register below.',
  },
  {
    pattern: /^(\d+) føringer mangler bilag\. Legg ved PDF-en i registeret under\.$/,
    replace: '$1 entries are missing receipts. Attach the PDF in the register below.',
  },
  {
    pattern: /^En føring mangler bilag\.$/,
    replace: '1 entry is missing a receipt.',
  },
  {
    pattern: /^(\d+) føringer mangler bilag\.$/,
    replace: '$1 entries are missing receipts.',
  },
  {
    pattern: /^(.+), linje (\d+)$/,
    replace: (_m, label, n) => `${DIMENSION_NAME_EN[label] ?? label}, line ${n}`,
  },
  {
    pattern: /^(.+) \(deaktivert\)$/,
    replace: '$1 (disabled)',
  },
  // Derived cash-flow helper notes (refunds & credit notes from backend/src/myntos/domain/ledger/cashflow/)
  {
    pattern:
      /^Penger tilbake på noe som ble ført som «(.+)»\. Beløpet føres mot samme konto \((\d+)\), så kostnaden går ned\.( Fradraget for inngående mva reverseres i samme føring\.)?$/,
    replace: (_m, label, acc, vat) =>
      `Money returned on something recorded as "${CASH_FLOW_LABELS_EN[label] ?? label}". The amount is posted to the same account (${acc}), reducing the expense.${vat ? ' The input VAT deduction is reversed in the same entry.' : ''}`,
  },
  {
    pattern:
      /^Penger tilbake til en kunde på noe som ble ført som «(.+)»\. Beløpet føres mot samme konto \((\d+)\), så inntekten går ned\.( Den utgående mvaen på salget reverseres i samme føring\.)?$/,
    replace: (_m, label, acc, vat) =>
      `Money returned to a customer on something recorded as "${CASH_FLOW_LABELS_EN[label] ?? label}". The amount is posted to the same account (${acc}), reducing revenue.${vat ? ' The output VAT on the sale is reversed in the same entry.' : ''}`,
  },

  // --- /bilag/ ---
  {
    pattern: /^Dokumenter i bilag (.+)$/,
    replace: 'Documents in voucher $1',
  },
  {
    pattern: /^Vis linjene i bilag (.+)$/,
    replace: 'Show lines in voucher $1',
  },
  {
    pattern: /^Konto (\d+)(.*): ([\d\s\u00a0]+) bilag\. Saldo før perioden (.+), etter (.+)\.$/,
    replace: (_m, acc, desc, n, before, after) => {
      const trimmedDesc = desc.trim();
      const enDesc = trimmedDesc
        ? ` ${ACCOUNT_DESCRIPTIONS_EN[trimmedDesc] ?? trimmedDesc}`
        : '';
      return `Account ${acc}${enDesc}: ${n} ${n.trim() === '1' ? 'voucher' : 'vouchers'}. Balance before period ${before}, after ${after}.`;
    },
  },
  {
    pattern: /^Konto (\d+)(.*): (.+)\. Saldo før perioden (.+), etter (.+)\.$/,
    replace: (_m, acc, desc, count, before, after) => {
      const trimmedDesc = desc.trim();
      const enDesc = trimmedDesc
        ? ` ${ACCOUNT_DESCRIPTIONS_EN[trimmedDesc] ?? trimmedDesc}`
        : '';
      return `Account ${acc}${enDesc}: ${count}. Balance before period ${before}, after ${after}.`;
    },
  },
  {
    pattern: /^([\d\s\u00a0]+) bilag, viser ([\d\s\u00a0]+)\.$/,
    replace: (_m, total, shown) =>
      `${total} ${total.trim() === '1' ? 'voucher' : 'vouchers'}, showing ${shown}.`,
  },

  // --- /manuelt-bilag/ ---
  {
    pattern: /^Førte manuelle bilag i (\d{4})$/,
    replace: 'Posted manual journal entries in $1',
  },
  {
    pattern: /^Ingen manuelle bilag i (\d{4})\.$/,
    replace: 'No manual journal entries in $1.',
  },
  {
    pattern:
      /^Regnskapsåret (\d{4}) er avsluttet og tar ikke imot nye bilag\. Det gjenåpnes under Årsavslutning\.$/,
    replace:
      'Financial year $1 is closed and does not accept new vouchers. Reopen it under Year-end closing.',
  },
  {
    pattern: /^Rett bilag (.+)$/,
    replace: 'Correct voucher $1',
  },
  {
    pattern: /^Beløpet på linje (\d+) kan ikke leses\.$/,
    replace: 'The amount on line $1 cannot be read.',
  },
  {
    pattern: /^(.+) \(mva, lagt til av Myntos\)$/,
    replace: '$1 (VAT, added by Myntos)',
  },
  {
    pattern:
      /^Dette erstatter bilag (.+)\. Det gamle reverseres i sin egen periode, og dette føres datert (.+)\. Alle tre blir stående i regnskapet\.$/,
    replace:
      'This replaces voucher $1. The old voucher is reversed in its own period, and this one is posted dated $2. All three remain in the ledger.',
  },
  {
    pattern:
      /^Dette føres som ett bilag datert (.+) i journalen for manuelle bilag\. Det kan ikke endres etterpå, bare rettes eller reverseres\.$/,
    replace:
      'This will be posted as a single voucher dated $1 in the manual journal. It cannot be edited afterwards, only corrected or reversed.',
  },
  {
    pattern: /^Lastes opp når bilaget er ført: (.+)\.$/,
    replace: 'Will be uploaded once the voucher is posted: $1.',
  },
  {
    pattern: /^Bilaget er ført som (.+)\.$/,
    replace: 'The voucher has been posted as $1.',
  },
  {
    pattern: /^Bilag (.+) er reversert med bilag (.+)\.$/,
    replace: 'Voucher $1 has been reversed with voucher $2.',
  },
  {
    pattern:
      /^Bilag (.+) er rettet\. Reverseringen og det nye bilaget (.+) står i listen\.$/,
    replace:
      'Voucher $1 has been corrected. The reversal and the new voucher $2 appear in the list.',
  },
  {
    pattern: /^Lagt ved bilag (.+)\.$/,
    replace: 'Attached to voucher $1.',
  },
  {
    pattern: /^Disse ble ikke lagret: (.+)\.$/,
    replace: 'These were not saved: $1.',
  },
  {
    pattern:
      /^(.+) Disse dokumentene ble ikke lagret: (.+)\. Legg dem ved på nytt fra listen under\.$/,
    replace:
      '$1 These documents were not saved: $2. Attach them again from the list below.',
  },
  {
    pattern: /^Retter (.+?)\. (Rettet med|Reversert med) (.+)\.$/,
    replace: (_m, first, verb, second) =>
      `Corrects ${translateVoucherRef(first)}. ${verb === 'Rettet med' ? 'Corrected by' : 'Reversed by'} ${translateVoucherRef(second)}.`,
  },
  {
    pattern: /^Retter (.+)\.$/,
    replace: (_m, ref) => `Corrects ${translateVoucherRef(ref)}.`,
  },
  {
    pattern: /^Rettet med (.+)\.$/,
    replace: (_m, ref) => `Corrected by ${translateVoucherRef(ref)}.`,
  },
  {
    pattern: /^Reverserer (.+)\.$/,
    replace: (_m, ref) => `Reverses ${translateVoucherRef(ref)}.`,
  },
  {
    pattern: /^Reversert med (.+)\.$/,
    replace: (_m, ref) => `Reversed by ${translateVoucherRef(ref)}.`,
  },

  // --- /regnskap/ ---
  {
    pattern: /^Resultatregnskap \((.+)\)$/,
    replace: 'Income statement ($1)',
  },
  {
    pattern: /^Balanse per (.+)$/,
    replace: 'Balance sheet as of $1',
  },
  {
    pattern: /^Balanseposter bokført til og med (.+) \((\d+) bilag i valgt periode\)\.$/,
    replace: (_m, date, n) =>
      `Balance sheet items posted through ${date} (${n} ${n === '1' ? 'voucher' : 'vouchers'} in selected period).`,
  },
  {
    pattern: /^Per (.+)$/,
    replace: 'As of $1',
  },
  {
    pattern: /^(.+) \((\d+) dager over forfall \((.+)\)\)$/,
    replace: (_m, head, d, date) =>
      `${head} (${d} ${d === '1' ? 'day' : 'days'} overdue (${date}))`,
  },
  {
    pattern: /^(.+) \(Forfall (.+)\)$/,
    replace: '$1 (Due $2)',
  },
  {
    pattern: /^(\d+) dager over forfall \((.+)\)$/,
    replace: (_m, d, date) => `${d} ${d === '1' ? 'day' : 'days'} overdue (${date})`,
  },
  {
    pattern: /^Forfall (.+)$/,
    replace: 'Due $1',
  },
  {
    pattern: /^Hovedbok konto (.+)$/,
    replace: 'General ledger account $1',
  },
  {
    pattern: /^Vis alle (\d+) årene$/,
    replace: 'Show all $1 years',
  },
  {
    pattern: /^Vis de siste (\d+) årene$/,
    replace: 'Show the last $1 years',
  },
  {
    pattern: /^Ufordelt: (.+)$/,
    replace: 'Unallocated: $1',
  },
  {
    pattern: /^ført til (.+)$/,
    replace: 'posted through $1',
  },
  {
    pattern: /^(.+) - Org\.nr\. (.+)$/,
    replace: '$1 - Org. no. $2',
  },
  {
    pattern:
      /^Sum per part \((.+)\) stemmer på øret med saldoen på konto (.+) per (.+)\.$/,
    replace:
      'Total across parties ($1) matches the balance on account $2 to the øre as of $3.',
  },
  {
    pattern:
      /^Det står (.+) på konto (.+) uten part, slik at sum parter \((.+)\) \+ ufordelt \((.+)\) = saldo hovedbok \((.+)\)\.$/,
    replace:
      'There is $1 on account $2 without a party assigned, so total parties ($3) + unallocated ($4) = general ledger balance ($5).',
  },

  // --- /kontoplan/ ---
  {
    pattern: /^Slette konto (\d+) (.+)\?$/,
    replace: 'Delete account $1 $2?',
  },
  {
    pattern:
      /^Foreslått ut fra nummeret: (.+)\. Et forslag, ikke en avgjørelse: velg en annen post hvis den passer bedre\.$/,
    replace:
      'Suggested from the account number: $1. This is a suggestion, not final: choose another line if it fits better.',
  },
  {
    pattern:
      /^Skatteetaten har ikke publisert postene for (\d{4}) ennå\. Valgene under er fra listen for (\d{4}), og SAF-T-kontrollen sier fra om at året ikke er kontrollert mot sin egen\.$/,
    replace:
      'Skatteetaten has not yet published the business specification lines for $1. The options below are from the $2 list, and the SAF-T check will note that the year has not been verified against its own list.',
  },
  {
    pattern:
      /^Slått på, fordi selskapet er registrert med næringskode (.+), som er jord- eller skogbruk\.$/,
    replace:
      'Enabled because the company is registered with NACE industry code $1, which is agriculture or forestry.',
  },
  {
    pattern: /^Landbruk er slått (på|av)\. (.+)$/,
    replace: (_m, state, tail) => {
      const enTail = tail
        .replace(
          /(\d+) kontoer er lagt til i kontoplanen\./g,
          (_am: string, n: string) =>
            `${n} ${n === '1' ? 'account has' : 'accounts have'} been added to the chart of accounts.`,
        )
        .replace(
          /(Konto|Kontoene) (.+?) fantes fra før med et annet navn og er ikke endret\. Landbrukstypene som bruker (det nummeret|de numrene), fører dit\./g,
          (_km: string, noun: string, nums: string, ref: string) =>
            `${noun === 'Konto' ? 'Account' : 'Accounts'} ${nums} already existed with a different name and ${noun === 'Konto' ? 'was' : 'were'} not changed. Agriculture payment types using ${ref === 'det nummeret' ? 'that number' : 'those numbers'} will post there.`,
        )
        .replace(
          /Kontoene står der fortsatt; deaktiver dem i listen hvis de er i veien\./g,
          'The accounts remain in place; disable them in the list if they are in the way.',
        );
      return `Agriculture has been ${state === 'på' ? 'enabled' : 'disabled'}. ${enTail}`;
    },
  },
  {
    pattern: /^(\d+) kontoer er lagt til i kontoplanen\.$/,
    replace: (_m, n) =>
      `${n} ${n === '1' ? 'account has' : 'accounts have'} been added to the chart of accounts.`,
  },
  {
    pattern:
      /^(Konto|Kontoene) (.+) fantes fra før med et annet navn og er ikke endret\. Landbrukstypene som bruker (det nummeret|de numrene), fører dit\.$/,
    replace: (_m, noun, nums, ref) =>
      `${noun === 'Konto' ? 'Account' : 'Accounts'} ${nums} already existed with a different name and ${noun === 'Konto' ? 'was' : 'were'} not changed. Agriculture payment types using ${ref === 'det nummeret' ? 'that number' : 'those numbers'} will post there.`,
  },

  // --- /avdelinger/ ---
  {
    pattern: /^Resultat per (.+)$/,
    replace: 'Profit & loss by $1',
  },
  {
    pattern: /^Slette «(.+)» med alle verdiene\?$/,
    replace: 'Delete "$1" and all its values?',
  },
  {
    pattern: /^Slette (.+)\?$/,
    replace: 'Delete $1?',
  },
  {
    pattern: /^(.+) \(lagt til\)$/,
    replace: '$1 (added)',
  },
  {
    pattern:
      /^(\d+) linjer fra et annet program var bare delvis fordelt\. Resten står under «(.+)»\.$/,
    replace: (_m, n, desc) =>
      `${n} ${n === '1' ? 'line' : 'lines'} imported from another program ${n === '1' ? 'was' : 'were'} only partially allocated. The remainder appears under "${desc}".`,
  },

  // --- /perioder/ ---
  {
    pattern: /^Viser (\d+)-(\d+) av (\d+) hendelser$/,
    replace: 'Showing $1–$2 of $3 events',
  },
  {
    pattern: /^Låst (.+) av (.+)$/,
    replace: 'Locked $1 by $2',
  },
  {
    pattern: /^Sist låst opp (.+) av (.+)$/,
    replace: 'Last unlocked $1 by $2',
  },
  {
    pattern: /^Begrunnelse: (.+)$/,
    replace: 'Reason: $1',
  },
  {
    pattern: /^Siste begrunnelse: (.+)$/,
    replace: 'Latest reason: $1',
  },
  {
    pattern: /^Notat: (.+)$/,
    replace: 'Note: $1',
  },
  {
    pattern: /^Perioden (.+) ble låst\.$/,
    replace: 'Period $1 was locked.',
  },
  {
    pattern: /^Perioden (.+) ble låst opp og begrunnelsen er lagret\.$/,
    replace: 'Period $1 was unlocked and the reason has been saved.',
  },
  {
    pattern: /^Alle månedene til og med (.+) er allerede låst\.$/,
    replace: (_m, mon) => `All months through ${translateMonth(mon)} are already locked.`,
  },
  {
    pattern: /^Låste (\d+) måned\(er\) til og med (.+) (\d{4})\.$/,
    replace: (_m, n, mon, year) =>
      `Locked ${n} ${n === '1' ? 'month' : 'months'} through ${translateMonth(mon)} ${year}.`,
  },

  // --- /periodisering/ ---
  {
    pattern: /^Bokfør forfalte \((\d+)\)$/,
    replace: 'Post due ($1)',
  },
  {
    pattern: /^Vis terminer \((\d+)\)$/,
    replace: 'Show instalments ($1)',
  },
  {
    pattern: /^Årsak til avbrudd: (.+)$/,
    replace: 'Cancellation reason: $1',
  },
  {
    pattern:
      /^Periodiseringsplanen «(.+)» er opprettet og (\d+) forfalte terminer ble bokført\.$/,
    replace: (_m, name, n) =>
      `Accrual schedule "${name}" has been created and ${n} due ${n === '1' ? 'instalment was' : 'instalments were'} posted.`,
  },
  {
    pattern: /^Periodiseringsplanen «(.+)» er opprettet\.$/,
    replace: 'Accrual schedule "$1" has been created.',
  },
  {
    pattern: /^Termin (\d+) ble bokført som bilag (.+)\.$/,
    replace: 'Instalment $1 was posted as voucher $2.',
  },
  {
    pattern: /^Bokførte (\d+) bilag \((.+)\)\.$/,
    replace: (_m, n, nos) => `Posted ${n} ${n === '1' ? 'voucher' : 'vouchers'} (${nos}).`,
  },
  {
    pattern: /^Tilbakeførte (\d+) bilag \((.+)\)\.$/,
    replace: (_m, n, nos) => `Reversed ${n} ${n === '1' ? 'voucher' : 'vouchers'} (${nos}).`,
  },
  {
    pattern:
      /^Gjenværende terminer for «(.+)» ble avbrutt\. Bokførte bilag er urørt\.$/,
    replace:
      'Remaining instalments for "$1" were cancelled. Posted vouchers remain unchanged.',
  },
  {
    pattern: /^Begrunnelse for å tilbakeføre termin (\d+) \((.+)\), minst 10 tegn$/,
    replace: 'Reason for reversing instalment $1 ($2), at least 10 characters',
  },
  {
    pattern: /^(\d+) av (\d+) \((.+)\)$/,
    replace: '$1 of $2 ($3)',
  },
  {
    pattern: /^Omklassifisering (.+): Debet (\d+) (.+) \/ Kredit (\d+) (.+)$/,
    replace: 'Reclassification $1: Debit $2 $3 / Credit $4 $5',
  },

  // --- /anlegg/ ---
  {
    pattern: /^Saldogruppe ([a-z])$/i,
    replace: 'Depreciation group $1',
  },
  {
    pattern: /^Lineær månedlig \((\d+) mnd\)$/,
    replace: 'Straight-line monthly ($1 mo)',
  },
  {
    pattern: /^Avskrivninger (\d{4}), ført med bilag (.+)$/,
    replace: 'Depreciation $1, posted as voucher $2',
  },
  {
    pattern: /^Avskrivninger (\d{4})$/,
    replace: 'Depreciation $1',
  },
  {
    pattern: /^Før avskrivningene for (\d{4})$/,
    replace: 'Post depreciation for $1',
  },
  {
    pattern: /^Avskrivningene for (\d{4}) er ført med bilag (.+)\.$/,
    replace: 'Depreciation for $1 has been posted as voucher $2.',
  },
  {
    pattern: /^Avskrivningene for (\d{4}) er reversert med bilag (.+)\.$/,
    replace: 'Depreciation for $1 has been reversed with voucher $2.',
  },
  {
    pattern: /^Avskrivningen er reversert med bilag (.+)\.$/,
    replace: 'Depreciation has been reversed with voucher $1.',
  },
  {
    pattern: /^Nedskrivningen er reversert med bilag (.+)\.$/,
    replace: 'The write-down has been reversed with voucher $1.',
  },
  {
    pattern: /^Månedlig regnskapsmessig avskrivning \((.+) (\d{4})\)$/,
    replace: (_m, mon, year) =>
      `Monthly accounting depreciation (${translateMonth(mon)} ${year})`,
  },
  {
    pattern:
      /^Månedlig avskrivning for (.+) (\d{4}) er ført med bilag (.+) \((.+)\)\.$/,
    replace: (_m, mon, year, no, total) =>
      `Monthly depreciation for ${translateMonth(mon)} ${year} has been posted as voucher ${no} (${total}).`,
  },
  {
    pattern: /^Månedlig avskrivning var allerede ført med bilag (.+)\.$/,
    replace: 'Monthly depreciation was already posted as voucher $1.',
  },
  {
    pattern: /^Regnskapsmessige og skattemessige forskjeller (\d{4})$/,
    replace: 'Accounting and tax differences $1',
  },
  {
    pattern: /^Ført \(bilag (.+)\)$/,
    replace: 'Posted (voucher $1)',
  },
  {
    pattern:
      /^Klar til føring per (.+?): (.+?) \((\d+) driftsmidler\)\.(?: Allerede ført for måneden: (.+)\.)?$/,
    replace: (_m, date, total, n, already) =>
      `Ready to post as of ${date}: ${total} (${n} ${n === '1' ? 'asset' : 'assets'}).${already ? ` Already posted for this month: ${already}.` : ''}`,
  },
  {
    pattern: /^Allerede ført for måneden: (.+)\.$/,
    replace: 'Already posted for this month: $1.',
  },
  {
    pattern: /^«(.+)» er slettet fra registeret\.$/,
    replace: '"$1" has been deleted from the register.',
  },
  {
    pattern: /^Endre «(.+)»$/,
    replace: 'Edit "$1"',
  },
  {
    pattern: /^Avgang for «(.+)»$/,
    replace: 'Disposal of "$1"',
  },
  {
    pattern: /^Avgangen for «(.+)» er registrert\.$/,
    replace: 'Disposal of "$1" has been recorded.',
  },
  {
    pattern: /^Avgangen for «(.+)» er fjernet\.$/,
    replace: 'Disposal of "$1" has been undone.',
  },
  {
    pattern: /^Nedskrivning for «(.+)»$/,
    replace: 'Write-down of "$1"',
  },
  {
    pattern: /^Nedskrivning på (.+) for «(.+)» er ført med bilag (.+)\.$/,
    replace: 'Write-down of $1 for "$2" has been posted as voucher $3.',
  },
  {
    pattern: /^Oppgi begrunnelse for å reversere nedskrivningen \(bilag (.+)\):$/,
    replace: 'Enter a reason for reversing the write-down (voucher $1):',
  },
  {
    pattern:
      /^Reversere avskrivningene for (\d{4})\? Bilaget blir stående, med en reversering ved siden av\.$/,
    replace:
      'Reverse depreciation for $1? The voucher remains in the ledger alongside a reversal entry.',
  },
  {
    pattern: /^Reversere månedlig avskrivning \(bilag (.+)\)\? Oppgi gjerne årsak:$/,
    replace: 'Reverse monthly depreciation (voucher $1)? Optionally enter a reason:',
  },
  {
    pattern:
      /^Slette «(.+)» fra anleggsregisteret\? Bruk «Registrer avgang» hvis det er solgt eller kassert\.$/,
    replace:
      'Delete "$1" from the fixed asset register? Use "Record disposal" if it was sold or scrapped.',
  },
  {
    pattern:
      /^Driftsmidlet ble levert før (\d{4}), det første året registeret dekker\. Oppgi saldoverdien ved inngangen til (\d{4})\.$/,
    replace:
      'The asset was delivered before $1, the first year covered by the register. Enter the tax written-down value at the start of $2.',
  },
  {
    pattern:
      /^Gevinst- og tapskontoen: grunnlag (.+), inntektsført (.+), fradragsført (.+), utgående (.+)\. Den føres bare i skattemeldingen\.$/,
    replace:
      'Gain and loss account: basis $1, recognised as income $2, deducted $3, closing balance $4. Reported in the tax return only.',
  },
  {
    pattern:
      /^(Skattepliktig forskjell \(grunnlag for utsatt skatt\)|Fradragsberettiget forskjell \(grunnlag for utsatt skattefordel\)|Ingen midlertidig forskjell): (.+?)\. Beregnet utsatt skatt \(22 %\): (.+?)\.( Skattemessig saldo bygger på årets forslag \(ikke ført ennå\)\.)?$/,
    replace: (_m, kind, diff, tax, unposted) => {
      const label =
        kind.startsWith('Skattepliktig')
          ? 'Taxable temporary difference (deferred tax liability basis)'
          : kind.startsWith('Fradragsberettiget')
            ? 'Deductible temporary difference (deferred tax asset basis)'
            : 'No temporary difference';
      return `${label}: ${diff}. Estimated deferred tax (22%): ${tax}.${unposted ? " Tax declining-balance is based on this year's proposal (not yet posted)." : ''}`;
    },
  },
  {
    pattern: /^Bilag ([^,]+), ([^:]+): (.+)$/,
    replace: (_m, no, date, rest) => {
      const enRest = rest
        .replace(/ \(reversert med bilag ([^)]*)\)$/, (_rm: string, revNo: string) =>
          revNo.trim() ? ` (reversed with voucher ${revNo.trim()})` : ' (reversed)',
        )
        .replace(/ \[reversert med bilag ([^\]]*)\]$/, (_rm: string, revNo: string) =>
          revNo.trim() ? ` [reversed with voucher ${revNo.trim()}]` : ' [reversed]',
        )
        .replace(/ \(reversert\)$/, ' (reversed)');
      return `Voucher ${no}, ${date}: ${enRest}`;
    },
  },

  // --- /avstemming/ ---
  {
    pattern:
      /^Bankkobling \(PSD2\): (\d+) tilkoblede? konto(?:er)? · Sist synkronisert (.+)$/,
    replace: (_m, n, dt) =>
      `Bank connection (PSD2): ${n} connected ${n === '1' ? 'account' : 'accounts'} · Last synced ${dt}`,
  },
  {
    pattern:
      /^Bankkobling \(PSD2\): (\d+) tilkoblede? konto(?:er)? · Ikke synkronisert ennå$/,
    replace: (_m, n) =>
      `Bank connection (PSD2): ${n} connected ${n === '1' ? 'account' : 'accounts'} · Not synced yet`,
  },
  {
    pattern:
      /^Sanntidssaldo i banken \(PSD2: (.+?)\) avviker fra hovedbok 1920 \((.+?)\) med (.+?) per i dag\.$/,
    replace:
      'Live bank balance (PSD2: $1) differs from general ledger 1920 ($2) by $3 as of today.',
  },
  {
    pattern:
      /^(\d+) banksamtykker? \(PSD2\) utløper snart eller har utløpt\. Forny samtykket med BankID under Betalinger for å beholde automatisk synkronisering\.$/,
    replace: (_m, n) =>
      `${n} bank ${n === '1' ? 'consent' : 'consents'} (PSD2) will expire soon or has expired. Renew the consent with BankID under Payments to keep automatic sync active.`,
  },
  {
    pattern: /^Forskuddsskatt (\d{4}), termin (\d+)$/,
    replace: 'Advance tax $1, instalment $2',
  },
  {
    pattern: /^Forskuddsskatt (\d{4})$/,
    replace: 'Advance tax $1',
  },
  {
    pattern: /^Kontoer: (.+)$/,
    replace: 'Accounts: $1',
  },
  {
    pattern: /^Saldo 2500: (.+)$/,
    replace: 'Balance 2500: $1',
  },
  {
    pattern: /^Saldo 2540: (.+)$/,
    replace: 'Balance 2540: $1',
  },
  {
    pattern: /^Forskuddsskatt er bokført som bilag (.+) i (.+)\.$/,
    replace: 'Advance tax has been posted as voucher $1 in $2.',
  },
  {
    pattern: /^Skatteoppgjør for (\d{4}) er bokført som bilag (.+) i (.+)\.$/,
    replace: 'Tax settlement for $1 has been posted as voucher $2 in $3.',
  },
  {
    pattern: /^(\d+) områder? har avvik som bør følges opp før periodelås eller årsavslutning\.$/,
    replace: (_m, n) =>
      `${n} ${n === '1' ? 'area has a discrepancy' : 'areas have discrepancies'} that should be reviewed before period lock or year-end closing.`,
  },
  {
    pattern: /^Ingen avvik funnet, men (\d+) områder? mangler eksternt grunnlag\.$/,
    replace: (_m, n) =>
      `No discrepancies found, but ${n} ${n === '1' ? 'area is' : 'areas are'} missing external supporting data.`,
  },

  // --- /inngaende-balanse/ ---
  {
    pattern: /^bilag ([^,]+), (.+)$/,
    replace: 'voucher $1, $2',
  },
  {
    pattern: /^bilag (.+)$/,
    replace: 'voucher $1',
  },
  {
    pattern: /^(\d+) (.+) \(fra (.+)\)$/,
    replace: '$1 $2 (from $3)',
  },
  {
    pattern: /^(.+) \((kunde|leverandør)(?:, org\.nr\. (.+))?\)$/,
    replace: (_m, head, kind, org) =>
      `${head} (${kind === 'kunde' ? 'customer' : 'supplier'}${org ? `, org. no. ${org}` : ''})`,
  },
  {
    pattern: /^Inngående balanse er ført som bilag (.+), og saldobalansen er arkivert som bilag \((.+)\)\.$/,
    replace:
      'Opening balance has been posted as voucher $1, and the trial balance is archived as voucher ($2).',
  },
  {
    pattern: /^Inngående balanse er ført som bilag (.+)\.$/,
    replace: 'Opening balance has been posted as voucher $1.',
  },
  {
    pattern: /^Inngående balanse er reversert med bilag (.+)\.$/,
    replace: 'Opening balance has been reversed with voucher $1.',
  },
  {
    pattern:
      /^Dette føres som ett bilag per 1\. januar (\d{4}) i journalen for inngående balanse\.$/,
    replace:
      'This will be posted as a single voucher as of 1 January $1 in the opening balance journal.',
  },
  {
    pattern:
      /^Dette erstatter den førte balansen\. Den gamle reverseres, og denne føres per 1\. januar (\d{4})\.$/,
    replace:
      'This replaces the posted opening balance. The old one is reversed, and this one is posted as of 1 January $1.',
  },
  {
    pattern:
      /^Filen har saldoer på (\d+) kontoer som ikke er i kontoplanen, og åpne poster på (\d+) kunder og leverandører som ikke er registrert\. De legges til med navnet, nummeret og grupperingen fra filen\.$/,
    replace:
      'The file contains balances on $1 accounts not in your chart of accounts, and open items for $2 unregistered customers and suppliers. They will be added with the name, number, and grouping from the file.',
  },
  {
    pattern:
      /^La til (\d+) kontoer og (\d+) kunder og leverandører, og leste filen på nytt\. Se over linjene og kontroller\.$/,
    replace:
      'Added $1 accounts and $2 customers and suppliers, and re-read the file. Review the lines and validate.',
  },
  {
    pattern: /^Legger til konto (\d+) … (\d+) av (\d+)$/,
    replace: 'Adding account $1 … $2 of $3',
  },
  {
    pattern: /^Legger til (.+) … (\d+) av (\d+)$/,
    replace: 'Adding $1 … $2 of $3',
  },
  {
    pattern: /^(\d+) av (\d+) ble lagt til før dette\.$/,
    replace: '$1 of $2 were added before this.',
  },
  {
    pattern:
      /^Leste (\d+) linjer fra SAF-T-filen(?: fra (.+))? \((inngående|utgående) saldoer for (\d{4})\)\. Saldobalansen arkiveres automatisk som PDF-bilag ved føring\.$/,
    replace: (_m, n, sw, which, year) =>
      `Read ${n} lines from the SAF-T file${sw ? ` from ${sw}` : ''} (${which === 'inngående' ? 'opening' : 'closing'} balances for ${year}). The trial balance is automatically archived as a PDF attachment upon posting.`,
  },
  {
    pattern:
      /^Leste (\d+) kontoer fra filen\. Saldobalansen arkiveres automatisk som PDF-bilag ved føring\.$/,
    replace:
      'Read $1 accounts from the file. The trial balance is automatically archived as a PDF attachment upon posting.',
  },

  // --- /tidligere-program/ ---
  {
    pattern: /^Slå alle sammen på (\d{4})$/,
    replace: 'Merge all onto $1',
  },
  {
    pattern: /^Andre underkontoer som slås sammen \((\d+)\)$/,
    replace: 'Other sub-accounts being merged ($1)',
  },
  {
    pattern: /^Alle kontoer i filen \((\d+)\)$/,
    replace: 'All accounts in the file ($1)',
  },
  {
    pattern: /^Endre kontokobling for (.+)$/,
    replace: 'Change account mapping for $1',
  },
  {
    pattern: /^([\d\s\u00a0]+) ubrukte standardkontoer i filen vises ikke\.$/,
    replace: '$1 unused standard accounts in the file are hidden.',
  },
  {
    pattern: /^Før ([\d\s\u00a0]+) bilag$/,
    replace: 'Post $1 vouchers',
  },
  {
    pattern: /^Ta vare på ([\d\s\u00a0]+) dokument(?:er)?$/,
    replace: (_m, n) => `Keep ${n} ${n.trim() === '1' ? 'document' : 'documents'}`,
  },
  {
    pattern: /^Laster opp … (\d+) %$/,
    replace: 'Uploading … $1%',
  },
  {
    pattern:
      /^Laster opp … (.+) av (.+)\. Hold siden åpen til (filene|utskriftene) er oppe\.$/,
    replace: (_m, sent, total, kind) =>
      `Uploading … ${sent} of ${total}. Keep this page open until the ${kind === 'filene' ? 'files' : 'printouts'} finish uploading.`,
  },
  {
    pattern: /^Merker (\d+) av (\d+) …$/,
    replace: 'Marking $1 of $2 …',
  },
  {
    pattern: /^Feil org\.nr\. \((.+)\)$/,
    replace: 'Wrong org. no. ($1)',
  },
  {
    pattern: /^Avslutt (\d{4})$/,
    replace: 'Close $1',
  },
  {
    pattern: /^Søk i (.+)$/,
    replace: 'Search in $1',
  },
  {
    pattern: /^Bilag (.+)$/,
    replace: 'Voucher $1',
  },
  {
    pattern: /^(\d+) funn å rette før føring: (.+)$/,
    replace: (_m, n, msg) =>
      `${n} ${n === '1' ? 'issue' : 'issues'} to fix before posting: ${msg}`,
  },
  {
    pattern: /^(\d+) merknad(?:er)? å lese$/,
    replace: (_m, n) => `${n} ${n === '1' ? 'note' : 'notes'} to review`,
  },
  {
    pattern: /^(\d+) hentet før$/,
    replace: '$1 previously imported',
  },
  {
    pattern: /^Viser ([\d\s\u00a0]+) av ([\d\s\u00a0]+)\.$/,
    replace: 'Showing $1 of $2.',
  },
  {
    pattern:
      /^Leste (\d+) kontoer \(debet (.+?), kredit (.+?)\)\. (\d+) funn å rette før føring: (.+)$/,
    replace: (_m, n, debit, credit, errs, msg) =>
      `Read ${n} ${n === '1' ? 'account' : 'accounts'} (debit ${debit}, credit ${credit}). ${errs} ${errs === '1' ? 'issue' : 'issues'} to fix before posting: ${msg}`,
  },
  {
    pattern:
      /^Leste (\d+) kontoer \(debet (.+?), kredit (.+?)\)\. Balanserer\. Åpne Inngående balanse for å kontrollere og føre\.$/,
    replace: (_m, n, debit, credit) =>
      `Read ${n} ${n === '1' ? 'account' : 'accounts'} (debit ${debit}, credit ${credit}). Balances. Open Opening balance to review and post.`,
  },
  {
    pattern: /^Leste (\d+) kontoer \(debet (.+), kredit (.+)\)\.$/,
    replace: 'Read $1 accounts (debit $2, credit $3).',
  },
  {
    pattern:
      /^Forhåndsvisning \((\d+) filer\): (\d+) matcher eksisterende bilag, (\d+) lagres i dokumentarkivet, (\d+) hoppes over\.$/,
    replace:
      'Preview ($1 files): $2 match existing vouchers, $3 will be saved to the document archive, $4 skipped.',
  },
  {
    pattern:
      /^Ferdig \((\d+) filer\): (\d+) lagt på bilag, (\d+) arkivert i dokumentarkivet, (\d+) hoppet over\.$/,
    replace:
      'Done ($1 files): $2 attached to vouchers, $3 archived in the document archive, $4 skipped.',
  },
  {
    pattern:
      /^Forhåndsvisning \((\d+) rader\): (\d+) klare, (\d+) duplikater, (\d+) feil\.$/,
    replace: 'Preview ($1 rows): $2 ready, $3 duplicates, $4 errors.',
  },
  {
    pattern:
      /^Ferdig \((\d+) rader\): (\d+) opprettet, (\d+) duplikater, (\d+) feil\.$/,
    replace: 'Done ($1 rows): $2 created, $3 duplicates, $4 errors.',
  },
  {
    pattern:
      /^Forhåndsvisning \((\d+) fakturaer\): (\d+) klare, (\d+) feil\. Samlet beløp (.+)\.$/,
    replace: 'Preview ($1 invoices): $2 ready, $3 errors. Total amount $4.',
  },
  {
    pattern:
      /^Ferdig \((\d+) fakturaer\): (\d+) importert \((\d+) utstedt\), (\d+) feil\.$/,
    replace: 'Done ($1 invoices): $2 imported ($3 issued), $4 errors.',
  },
  {
    pattern:
      /^Forhåndsvisning \((\d+) rader\): (\d+) klare, (\d+) feil\. Samlet beløp (.+)\.$/,
    replace: 'Preview ($1 rows): $2 ready, $3 errors. Total amount $4.',
  },
  {
    pattern:
      /^Ferdig \((\d+) rader\): (\d+) bokført betalt, (\d+) ubetalt på 2400, (\d+) feil\.$/,
    replace: 'Done ($1 rows): $2 booked paid, $3 unpaid on 2400, $4 errors.',
  },
  {
    pattern: /^Valgt fil: (.+) \((.+)\)$/,
    replace: 'Selected file: $1 ($2)',
  },
  {
    pattern: /^Fakturaer: (\d+) \((\d+) klare, (\d+) feil\)$/,
    replace: 'Invoices: $1 ($2 ready, $3 errors)',
  },
  {
    pattern: /^Rader: (\d+) \((\d+) klare, (\d+) feil\)$/,
    replace: 'Rows: $1 ($2 ready, $3 errors)',
  },
  {
    pattern: /^Netto: (.+)$/,
    replace: 'Net: $1',
  },
  {
    pattern: /^MVA: (.+)$/,
    replace: 'VAT: $1',
  },
  {
    pattern: /^Totalt: (.+)$/,
    replace: 'Total: $1',
  },
  {
    pattern: /^Brutto: (.+)$/,
    replace: 'Gross: $1',
  },
  {
    pattern: /^Utsted og bokfør (\d+) faktura(?:er)?$/,
    replace: (_m, n) => `Issue and post ${n} ${n === '1' ? 'invoice' : 'invoices'}`,
  },
  {
    pattern: /^Importer (\d+) fakturautkast$/,
    replace: (_m, n) => `Import ${n} invoice ${n === '1' ? 'draft' : 'drafts'}`,
  },
  {
    pattern: /^Importer (\d+) utgift(?:er)?$/,
    replace: (_m, n) => `Import ${n} ${n === '1' ? 'expense' : 'expenses'}`,
  },
  {
    pattern:
      /^Forhåndsvisning klar: (\d+) av (\d+) fakturaer kan importeres \((\d+) feil\)\.$/,
    replace: 'Preview ready: $1 of $2 invoices can be imported ($3 errors).',
  },
  {
    pattern:
      /^Ingen fakturaer kunne importeres \((\d+) feil\)\. Rett feilene i filen og prøv igjen\.$/,
    replace: 'No invoices could be imported ($1 errors). Fix the errors in the file and try again.',
  },
  {
    pattern:
      /^Importert (\d+) utstedte fakturaer \((\d+) innbetalinger registrert, (\d+) feil\)\.$/,
    replace: 'Imported $1 issued invoices ($2 payments recorded, $3 errors).',
  },
  {
    pattern: /^Opprettet (\d+) fakturautkast \((\d+) feil\)\.$/,
    replace: 'Created $1 invoice drafts ($2 errors).',
  },
  {
    pattern:
      /^Forhåndsvisning klar: (\d+) av (\d+) rader kan importeres \((\d+) feil\)\.$/,
    replace: 'Preview ready: $1 of $2 rows can be imported ($3 errors).',
  },
  {
    pattern:
      /^Ingen utgifter kunne importeres \((\d+) feil\)\. Rett feilene i filen og prøv igjen\.$/,
    replace: 'No expenses could be imported ($1 errors). Fix the errors in the file and try again.',
  },
  {
    pattern:
      /^Importert (\d+) betalte utgifter og (\d+) ubetalte leverandørfakturaer \((\d+) feil\)\.$/,
    replace: 'Imported $1 paid expenses and $2 unpaid supplier invoices ($3 errors).',
  },
  {
    pattern:
      /^Inngående balanse per 1\. januar (\d{4}) er ført fra før og blir stående\.$/,
    replace: 'Opening balance as of 1 January $1 is already posted and will remain unchanged.',
  },
  {
    pattern:
      /^Inngående balanse føres per 1\. januar (\d{4}) fra filen for (\d{4}), (\d+) linjer\. Den som er ført for (\d{4}) \(bilag (.+)\), reverseres\.$/,
    replace:
      'Opening balance will be posted as of 1 January $1 from the $2 file, $3 lines. The existing one for $4 (voucher $5) will be reversed.',
  },
  {
    pattern:
      /^Inngående balanse føres per 1\. januar (\d{4}) fra filen for (\d{4}), (\d+) linjer\.$/,
    replace: 'Opening balance will be posted as of 1 January $1 from the $2 file, $3 lines.',
  },
  {
    pattern:
      /^Filen for (\d{4}) har ingen saldoer per 1\. januar, så regnskapet starter på null\. Inngående balanse for (\d{4}) \(bilag (.+)\) reverseres\.$/,
    replace:
      'The file for $1 has no balances as of 1 January, so the books start at zero. The opening balance for $2 (voucher $3) will be reversed.',
  },
  {
    pattern:
      /^Filen for (\d{4}) har ingen saldoer per 1\. januar, så regnskapet starter på null\.$/,
    replace: 'The file for $1 has no balances as of 1 January, so the books start at zero.',
  },
  {
    pattern:
      /^Alt stemmer (.+?): (\d+) kontoer, (\d+) kunder og leverandører og mva for (\d+) terminer er likt i begge programmene\.$/,
    replace: (_m, span, acc, parties, terms) =>
      `Everything matches ${translateSpan(span)}: ${acc} accounts, ${parties} customers and suppliers, and VAT across ${terms} periods match in both programs.`,
  },
  {
    pattern:
      /^De to programmene skiller lag (.+?): (\d+) kontoer, (\d+) kunder og leverandører og (\d+) mva-linjer er ulike\.$/,
    replace: (_m, span, acc, parties, vat) =>
      `The two programs differ ${translateSpan(span)}: ${acc} accounts, ${parties} customers and suppliers, and ${vat} VAT lines differ.`,
  },
  {
    pattern: /^fra (.+) til (.+)$/,
    replace: 'from $1 to $2',
  },
  {
    pattern: /^(kunde|leverandør), (.+)$/,
    replace: (_m, kind, org) => `${kind === 'kunde' ? 'customer' : 'supplier'}, ${org}`,
  },
  {
    pattern:
      /^(.+?) (til gode|å betale) etter Myntos · (ikke noe mva-oppgjør i filene|mva-oppgjør i filene, bilag ([^,]+)(?:, som sier (.+))?)$/,
    replace: (_m, amount, dir, right, vno, says) => {
      const enDir = dir === 'til gode' ? 'refundable' : 'payable';
      const enRight =
        right === 'ikke noe mva-oppgjør i filene'
          ? 'no VAT settlement in the files'
          : `VAT settlement in the files, voucher ${vno}${says ? `, showing ${says}` : ''}`;
      return `${amount} ${enDir} per Myntos · ${enRight}`;
    },
  },
  {
    pattern:
      /^(.+) er ferdig i det gamle programmet, men åpent i Myntos\. Avslutt årene under Årsavslutning, eldste først\.$/,
    replace:
      '$1 is closed in the old program but open in Myntos. Close those years under Year-end closing, oldest first.',
  },
  {
    pattern:
      /^(\d+) terminer? er merket som sendt fra et annet program\. Du ser dem under Mva-melding, der merkingen også kan angres\.$/,
    replace: (_m, n) =>
      `${n} ${n === '1' ? 'period has' : 'periods have'} been marked as submitted from another program. You can view them under VAT return, where this can also be undone.`,
  },
  {
    pattern: /^«([^»]+)» ble gjenkjent som (.+) \(se under\)\.$/,
    replace: (_m, name, label) =>
      `"${name}" was recognised as ${EXPORT_TYPE_LOWER_EN[label.toLowerCase()] ?? label} (see below).`,
  },
  {
    pattern:
      /^«(.+)» ble gjenkjent som bilagsutskrift fra Tripletex og lagt i «Vedlegg fra Tripletex» under\.$/,
    replace:
      '"$1" was recognised as a Tripletex voucher printout and placed under "Attachments from Tripletex" below.',
  },
  {
    pattern:
      /^«(.+?)» er en PDF\. Myntos leser samlet bilagsutskrift \(PDF\) fra (.+?)\. Har du bilagsvedlegg fra (.+?) som ZIP-arkiv, kan du slippe ZIP-en rett i feltet over\.$/,
    replace:
      '"$1" is a PDF. Myntos reads combined voucher printouts (PDF) from $2. If you have voucher attachments from $3 as a ZIP archive, you can drop the ZIP straight into the field above.',
  },
  {
    pattern:
      /^«(.+)» er en regnskapsfil, ikke en utskrift av bilag\. Den er lagt til regnskapsfilene over\.$/,
    replace:
      '"$1" is an accounting file, not a voucher printout. It has been added to the accounting files above.',
  },
  {
    pattern:
      /^«(.+)» er en utskrift av bilag, ikke en regnskapsfil\. Den er lagt i «Vedlegg fra (.+)» under\.$/,
    replace:
      '"$1" is a voucher printout, not an accounting file. It has been placed under "Attachments from $2" below.',
  },
  {
    pattern: /^«(.+)» er en kontoutskrift fra banken \(camt\.053\)\. Importer den under Bank\.$/,
    replace: '"$1" is a bank statement (camt.053). Import it under Bank.',
  },
  {
    pattern: /^«(.+)» er en EHF-faktura\. Importer den under Innkommende\.$/,
    replace: '"$1" is an EHF invoice. Import it under Inbox.',
  },
  {
    pattern: /^«(.+)» er en XML-fil, men ikke en SAF-T-fil\.$/,
    replace: '"$1" is an XML file, but not a SAF-T file.',
  },
  {
    pattern: /^«(.+)» er ikke en PDF\. Last opp utskriften av bilagene som PDF\.$/,
    replace: '"$1" is not a PDF. Upload the voucher printout as a PDF.',
  },
  {
    pattern:
      /^«(.+)» ble ikke gjenkjent som SAF-T, Tripletex CSV, SIE4, GBAT10, Excel\/CSV eller PDF-utskrift\.$/,
    replace:
      '"$1" was not recognised as SAF-T, Tripletex CSV, SIE4, GBAT10, Excel/CSV, or a PDF printout.',
  },
  {
    pattern: /^«([^»]+)»: (.+)$/,
    replace: (full, name, summary) => {
      const en = translateDetectSummary(summary);
      return en !== null ? `"${name}": ${en}` : full;
    },
  },
  {
    pattern:
      /^Filene er fra (.+), så (.+) er valgt som programmet du kommer fra\.$/,
    replace: 'The files are from $1, so $2 has been selected as your previous program.',
  },
  {
    pattern:
      /^Fra (.+?) kan du laste opp regnskapsdumpen \((.+?)\) slik den er, helt uten SAF-T\. Myntos leser kontoplan, parter, produkter og bilag, legger bilagsbilder og PDF-er rett på hvert bilag, og tar vare på fakturaer og resten av arkivet\.$/,
    replace:
      'From $1 you can upload the accounting dump ($2) as it is, completely without SAF-T. Myntos reads the chart of accounts, parties, products, and vouchers, attaches receipt images and PDFs directly to each voucher, and archives invoices and the rest of the files.',
  },
  {
    pattern:
      /^Fra (.+?) kan du laste opp den komplette eksporten \((.+?)\) slik den er\. Myntos tar ut SAF-T-filen for hvert år, og når du fører, tar Myntos vare på kvitteringene, fakturaene og resten av filene i den, med mappen de lå i\.$/,
    replace: (_m, prog, expName) => {
      const enExp =
        expName === 'Eksport av firma og regnskapsdata (.zip)'
          ? 'Export of company and accounting data (.zip)'
          : expName;
      return `From ${prog} you can upload the complete export (${enExp}) as it is. Myntos extracts the SAF-T file for each year, and when you post, Myntos archives the receipts, invoices, and remaining files with their original folders.`;
    },
  },
  {
    pattern:
      /^Myntos leser både SAF-T og Tripletex Årsregnskap \(ZIP\/CSV\)\. Kvitteringene og fakturaene bak bilagene henter du fra utskriften av bilagene i (.+?), i kortet «Vedlegg fra (.+?)» under, eller som bilags-ZIP\.$/,
    replace:
      'Myntos reads both SAF-T and Tripletex Annual Accounts (ZIP/CSV). Bring over the receipts and invoices behind vouchers from the voucher printout in $1, in the "Attachments from $2" card below, or as a voucher ZIP.',
  },
  {
    pattern:
      /^Regnskapsdumpen fra (.+?) inneholder både bilag, kontoplan, parter, produkter og alle PDF-er og bilder\. Myntos kobler bilagsvedleggene rett på hvert bilag automatisk og tar vare på resten av arkivet\.$/,
    replace:
      'The accounting dump from $1 contains vouchers, chart of accounts, parties, products, and all PDFs and images. Myntos automatically binds voucher attachments directly to each voucher and archives the rest.',
  },
  {
    pattern:
      /^Kvitteringene og fakturaene bak bilagene er med i den komplette eksporten fra (.+?)\. Laster du opp den, tar Myntos vare på dem med mappen de lå i\. Du kan også slippe et separat bilagsarkiv \(ZIP\) rett på siden\.$/,
    replace:
      'The receipts and invoices behind vouchers are included in the complete export from $1. If you upload it, Myntos archives them with their original folders. You can also drop a separate voucher archive (ZIP) directly onto the page.',
  },
  {
    pattern:
      /^Støttede eksporter for (.+?): (.+?) Har du et bilagsarkiv \(ZIP med PDF\/bilder\), kan du slippe det rett i opplastingsfeltet\.$/,
    replace: (_m, prog, summary) => {
      const enProg = prog === 'det gamle programmet' ? 'your previous program' : prog;
      const enSummary = Object.hasOwn(EXACT, summary) ? EXACT[summary]! : summary;
      return `Supported exports for ${enProg}: ${enSummary} If you have a voucher archive (ZIP with PDFs/images), you can drop it straight into the upload area.`;
    },
  },
  {
    pattern: /^Slik tar du filene ut av (.+)$/,
    replace: 'How to export files from $1',
  },
  {
    pattern: /^Slik finner du eksportfilene i (.+)$/,
    replace: (_m, prog) =>
      `How to find the export files in ${prog === 'det gamle programmet' ? 'your previous program' : prog}`,
  },
  {
    pattern: /^«([^»]+)» \(([^)]+)\) har (.+)\.$/,
    replace: (full, name, size, bits) => {
      if (
        !bits.includes('bilagsvedlegg') &&
        !bits.includes('dokument') &&
        !bits.includes('produkt')
      ) {
        return full;
      }
      const enBits = bits
        .split(' og ')
        .map((bit: string) =>
          bit
            .replace(
              /^([\d\s\u00a0]+) bilagsvedlegg som legges rett på bilagene$/,
              (_bm: string, n: string) =>
                `${n} voucher ${n.trim() === '1' ? 'attachment' : 'attachments'} bound directly onto vouchers`,
            )
            .replace(
              /^([\d\s\u00a0]+) (?:annet dokument|andre dokumenter) til dokumentarkivet$/,
              (_bm: string, n: string) =>
                `${n} other ${n.trim() === '1' ? 'document' : 'documents'} for the document archive`,
            )
            .replace(/^([\d\s\u00a0]+) produkt(?:er)?$/, (_bm: string, n: string) =>
              `${n} ${n.trim() === '1' ? 'product' : 'products'}`,
            ),
        )
        .join(' and ');
      return `"${name}" (${size}) contains ${enBits}.`;
    },
  },
  {
    pattern:
      /^«(.+)» har ([\d\s\u00a0]+) dokument(?:er)? \((.+)\) som tas vare på i Myntos\.$/,
    replace: (_m, name, n, size) =>
      `"${name}" contains ${n} ${n.trim() === '1' ? 'document' : 'documents'} (${size}) that will be archived in Myntos.`,
  },
  {
    pattern: /^Ført ([\d\s\u00a0]+) bilag for ([^.]+)\.(.*)$/,
    replace: (_m, n, span, tail) => {
      let enTail = tail
        .replace(
          / Inngående balanse er ført per 1\. januar (\d{4})\./g,
          ' Opening balance has been posted as of 1 January $1.',
        )
        .replace(
          / La til ([^.]+)\./g,
          (_am: string, list: string) => ` Added ${translateAddedList(list)}.`,
        );
      enTail = translateKeptSummaryText(enTail);
      return `Posted ${n} ${n.trim() === '1' ? 'voucher' : 'vouchers'} for ${span}.${enTail}`;
    },
  },
  {
    pattern: /^Inngående balanse er ført per 1\. januar (\d{4})\.$/,
    replace: 'Opening balance has been posted as of 1 January $1.',
  },
  {
    pattern:
      /^Filene(?: fra (.+?))? gir ([\d\s\u00a0]+) (?:nytt|nye) bilag for ([^.]+)\.(.*)$/,
    replace: (_m, sw, n, span, tail) => {
      const enTail = tail
        .replace(
          / Regnskapet i Myntos starter da i (\d{4}), ikke i (\d{4})\./,
          ' Your books in Myntos will then start in $1 instead of $2.',
        )
        .replace(
          / ([\d\s\u00a0]+) bilag er hentet før og hoppes over\./,
          (_am: string, already: string) =>
            ` ${already} ${already.trim() === '1' ? 'voucher was' : 'vouchers were'} previously imported and will be skipped.`,
        );
      const count = n.trim();
      return `The files${sw ? ` from ${sw}` : ''} provide ${count} new ${count === '1' ? 'voucher' : 'vouchers'} for ${span}.${enTail}`;
    },
  },
  {
    pattern:
      /^(?:La [\d\s\u00a0]+ vedlegg rett på bilagene\.|[\d\s\u00a0]+ bilagsvedlegg var lagt på fra før\.|La til [\d\s\u00a0]+ produkt(?:er)?\.|Tok vare på [\d\s\u00a0]+ dokument(?:er)? fra eksporten\.|[\d\s\u00a0]+ dokument(?:er)? var tatt vare på fra før\.|[\d\s\u00a0]+ fil(?:er)? i eksporten ble ikke tatt vare på\.)(?: .*)?$/,
    replace: (full) => translateKeptSummaryText(full),
  },
  {
    pattern: /^La til ([^.]+)\.$/,
    replace: (full, list) => {
      const en = translateAddedList(list);
      return en !== list ? `Added ${en}.` : full;
    },
  },
  // --- /tidligere-program/ Tripletex printout review (lib/vedlegg.ts) ---
  {
    pattern: /^Legg ([\d\s\u00a0]+) dokument(?:er)? i bilagsarkivet$/,
    replace: (_m, n) =>
      `Add ${n} ${n.trim() === '1' ? 'document' : 'documents'} to the voucher archive`,
  },
  {
    pattern: /^Utskriften har ([\d\s\u00a0]+) bilag fra ([^.]+)\.(.*)$/,
    replace: (_m, n, sw, tail) => {
      const enTail = tail
        .replace(
          / ([\d\s\u00a0]+) av dem har vedlegg(?:, som legges på ([\d\s\u00a0]+) bilag i Myntos)?\./g,
          (_am: string, attach: string, docs?: string) =>
            ` ${attach} of them have attachments${docs ? `, which will be attached to ${docs} ${docs.trim() === '1' ? 'voucher' : 'vouchers'} in Myntos` : ''}.`,
        )
        .replace(
          / ([\d\s\u00a0]+) har bare ([^-]+)-siden med posteringene og får ingenting\./g,
          ' $1 only have the $2 cover page with postings and will receive nothing.',
        )
        .replace(
          / ([\d\s\u00a0]+) har fått dokumentet før\./g,
          ' $1 already have the document attached.',
        )
        .replace(
          / ([\d\s\u00a0]+) finnes ikke blant bilagene som er hentet\./g,
          ' $1 were not found among the imported vouchers.',
        );
      return `The printout contains ${n} ${n.trim() === '1' ? 'voucher' : 'vouchers'} from ${sw}.${enTail}`;
    },
  },
  {
    pattern:
      /^Lagt ([\d\s\u00a0]+) dokument(?:er)? i bilagsarkivet, fra ([\d\s\u00a0]+) bilag i (.+)\.$/,
    replace: (_m, docs, vouchers, sw) =>
      `Added ${docs} ${docs.trim() === '1' ? 'document' : 'documents'} to the voucher archive, from ${vouchers} ${vouchers.trim() === '1' ? 'voucher' : 'vouchers'} in ${sw}.`,
  },
  {
    pattern: /^Laster opp … (.+) av (.+)\. Hold siden åpen til filen er oppe\.$/,
    replace: 'Uploading … $1 of $2. Keep this page open until the file finishes uploading.',
  },
  // Journal filter options on /bilag/: "<JournalLabel> (<count>)"
  {
    pattern: /^(.+?) \((\d+)\)$/,
    replace: (full, head, n) => {
      const en = JOURNAL_SHORT_LABELS_EN[head.trim()];
      return en !== undefined ? `${en} (${n})` : full;
    },
  },
  // --- /anlegg/, /avstemming/, /inngaende-balanse/, /periodisering/, /regnskap/ dynamic patterns ---
  {
    pattern: /^«(.+)» er lagret i anleggsregisteret\.$/,
    replace: '"$1" has been saved to the fixed asset register.',
  },
  {
    pattern:
      /^Bankkobling \(PSD2\): (\d+) (?:tilkoblet konto|tilkoblede kontoer) · Ikke synkronisert ennå$/,
    replace: (_m, n: string) =>
      `Bank connection (PSD2): ${n} connected ${n === '1' ? 'account' : 'accounts'} · Not synced yet`,
  },
  {
    pattern:
      /^Bankkobling \(PSD2\): (\d+) (?:tilkoblet konto|tilkoblede kontoer) · Sist synkronisert (.+)$/,
    replace: (_m, n: string, dt: string) =>
      `Bank connection (PSD2): ${n} connected ${n === '1' ? 'account' : 'accounts'} · Last synced ${dt}`,
  },
  {
    pattern:
      /^Inngående balanse er ført som bilag (.+), og saldobalansen er arkivert som bilag \($/,
    replace:
      'Opening balance has been posted as voucher $1, and the trial balance is archived as an attachment (',
  },
  {
    pattern: /^(.+?) (\d+) av (\d+) ble lagt til før dette\.$/,
    replace: (_m, prefix: string, done: string, total: string) => {
      const enPrefix =
        prefix === 'Vi fikk ikke lagt til alt.' ? 'Could not add everything.' : prefix;
      return `${enPrefix} ${done} of ${total} were added before this.`;
    },
  },
  {
    pattern: /^(\d{4}) (.+) \(opprettes automatisk\)$/,
    replace: (_m, code: string, desc: string) =>
      `${code} ${ACCOUNT_DESCRIPTIONS_EN[desc] ?? desc} (created automatically)`,
  },
  {
    pattern: /^IB: (.+)$/,
    replace: 'OB: $1',
  },
  {
    pattern: /^UB: (.+)$/,
    replace: 'CB: $1',
  },
];

const EXACT: Record<string, string> = {
  // =========================================================================
  // /anlegg/: Fixed assets & depreciation
  // =========================================================================
  'Registrer varige driftsmidler (30 000 kr eller mer) og bokfør både regnskapsmessige og skattemessige avskrivninger.':
    'Register long-term fixed assets (NOK 30,000 or more) and post both accounting and tax depreciation.',
  'Hva hører hjemme i anleggsregisteret?': 'What belongs in the fixed asset register?',
  'Innkjøp som skal brukes i minst tre år og koster 30 000 kr eller mer, kostnadsføres ikke med en gang, men aktiveres i balansen og avskrives over levetiden og på sin saldogruppe.':
    'Purchases intended for use for at least three years and costing NOK 30,000 or more are not expensed immediately, but capitalised on the balance sheet and depreciated over their useful life and in their tax depreciation group.',
  'Henter anleggsregisteret …': 'Loading fixed asset register …',
  Driftsmidler: 'Fixed assets',
  'Registrer driftsmiddel': 'Register fixed asset',
  'Ingen driftsmidler er registrert ennå.': 'No fixed assets registered yet.',
  Driftsmiddel: 'Fixed asset',
  Regnskapsmetode: 'Accounting method',
  Avgang: 'Disposal',
  'Nytt driftsmiddel': 'New fixed asset',
  'Forhøyet sats': 'Increased rate',
  'Bare for bygg og anlegg (saldogruppe h).': 'Only for buildings and structures (depreciation group h).',
  Bygning: 'Building',
  'Tekniske installasjoner avskrives samlet for hver bygning.':
    'Technical installations are depreciated together for each building.',
  'Balansekontoen driftsmidlet står på, mellom 1000 og 1299.':
    'The balance sheet account holding the asset, between 1000 and 1299.',
  'Datoen du fikk det, ikke da det ble bestilt eller betalt.':
    'The date you received it, not when it was ordered or paid.',
  'Uten mva du får fradrag for.': 'Excluding deductible VAT.',
  'Offentlig tilskudd': 'Public grant',
  'Investeringstilskudd fra Innovasjon Norge, Enova, kommunen.':
    'Investment grants from Innovation Norway, Enova, or the municipality.',
  'Tilskuddet er skattefritt og trekkes ikke fra kostprisen (Innovasjon Norges tilskudd til faste anlegg i landbruket, eller distriktsrettet investeringsstøtte, i området for distriktsrettet investeringsstøtte).':
    'The grant is tax-exempt and is not deducted from cost price (Innovation Norway grants for fixed agricultural installations, or regional investment support in eligible areas).',
  'Levetid i år': 'Useful life in years',
  'Skattemessig verdi ved registerets start': 'Tax value at register start',
  'Regnskapsmessig avskrivningsmetode': 'Accounting depreciation method',
  'Skattemessig saldo (standard)': 'Tax declining-balance (default)',
  'Lineær månedlig avskrivning': 'Straight-line monthly depreciation',
  'Velg lineær månedlig avskrivning når driftsmidlet skal avskrives jevnt over levetiden i regnskapet (regnskapsloven § 5-3) uavhengig av skattemessig saldogruppe.':
    'Choose straight-line monthly depreciation when the asset should be depreciated evenly over its useful life in the financial accounts (Norwegian Accounting Act § 5-3), independent of its tax depreciation group.',
  'Levetid i måneder': 'Useful life in months',
  'For eksempel 36 måneder (3 år) eller 60 måneder (5 år).':
    'For example 36 months (3 years) or 60 months (5 years).',
  'Utrangeringsverdi (restverdi)': 'Salvage value (residual value)',
  'Forventet verdi ved slutten av levetiden. Standard er 0,00 kr.':
    'Expected value at the end of its useful life. Default is NOK 0.00.',
  'Startdato for regnskapsmessig avskrivning (valgfritt)':
    'Start date for accounting depreciation (optional)',
  'La feltet stå tomt for å starte fra leveringsdatoen.':
    'Leave blank to start from the delivery date.',
  'Solgt, tatt ut privat eller kassert. Pengene fører du der de kom inn, som «Salg av driftsmiddel»; her sier du fra til saldoen. Ved uttak er beløpet markedsverdien, og ved kassering 0.':
    'Sold, withdrawn privately, or scrapped. Record any proceeds where they arrived as "Sale of fixed asset"; here you update the depreciation pool. For private withdrawal use market value, and for scrapping enter 0.',
  Salgssum: 'Sale proceeds',
  'Registrer avgang': 'Record disposal',
  Nedskrivning: 'Write-down',
  'Ved varig verdifall føres nedskrivning debet konto 6050 og kredit anleggskontoen i journal AVSKR (regnskapsloven § 5-3). Skattemessig saldo endres ikke, og forskjellen vises automatisk under midlertidige forskjeller.':
    'For permanent impairment, a write-down is posted debit account 6050 and credit the fixed asset account in journal AVSKR (Norwegian Accounting Act § 5-3). The tax declining-balance pool is unchanged, and the difference appears automatically under temporary differences.',
  'Dato for nedskrivning': 'Write-down date',
  Nedskrivningsbeløp: 'Write-down amount',
  'Må være større enn 0 og kan ikke overstige bokført verdi.':
    'Must be greater than 0 and cannot exceed the book value.',
  'Årsak til verdifallet (påkrevd)': 'Reason for impairment (required)',
  'Beskriv grunnlaget for nedskrivningen': 'Describe the basis for the write-down',
  'Før nedskrivning': 'Post write-down',
  'Kom selskapet fra et annet program, tar du med saldoene for saldogruppe a til d og j og gevinst- og tapskontoen. Tallene står i kolonnen «utgående saldo» i saldospesifikasjonen i fjorårets skattemelding. Driftsmidler i gruppe e til i får sin verdi hver for seg.':
    'If the company moved from another program, bring over the opening balances for depreciation groups a to d and j and the gain and loss account. The figures appear in the "closing balance" column of the depreciation schedule in last year\'s tax return. Assets in groups e to i each carry their own balance.',
  'Gjelder fra år': 'Effective from year',
  'Lagre inngående saldo': 'Save opening balance',
  'Myntos foreslår det høyeste loven tillater. Du kan avskrive mindre, også ingenting; da blir saldoen neste år større. Skriv beløpet i kolonnen «Årets avskrivning» og trykk «Kontroller».':
    'Myntos suggests the maximum allowed by law. You may depreciate less, or nothing at all; next year\'s opening balance will then be higher. Enter the amount in the "This year\'s depreciation" column and click "Validate".',
  'Årets avskrivning': "This year's depreciation",
  'Registeret har ingen saldo for året.': 'The register has no balance for this year.',
  'Dette blir ført per 31. desember': 'This will be posted as of 31 December',
  'Reverser avskrivningene': 'Reverse depreciation',
  'Du kan se registeret, men det er medlemmer med skrivetilgang som fører avskrivningene.':
    'You can view the register, but members with write access must post depreciation.',
  'Månedlig regnskapsmessig avskrivning': 'Monthly accounting depreciation',
  'Forhåndsvis og før månedlig lineær avskrivning for driftsmidler med metoden «Lineær månedlig avskrivning». Hver måned føres som ett samlet bilag per siste dag i måneden.':
    'Preview and post monthly straight-line depreciation for assets using "Straight-line monthly depreciation". Each month is posted as a single combined voucher dated the last day of the month.',
  'Ingen driftsmidler har lineær månedlig avskrivning i denne måneden.':
    'No fixed assets have straight-line monthly depreciation in this month.',
  'Kostnad / Anlegg': 'Expense / Asset',
  'Gjenst. mnd': 'Rem. mo',
  'Verdi før': 'Value before',
  'Verdi etter': 'Value after',
  'Før månedlig avskrivning': 'Post monthly depreciation',
  'Regnskapsmessige og skattemessige forskjeller': 'Accounting and tax differences',
  'Sammenligning mellom bokført regnskapsmessig verdi og skattemessig saldoverdi per 31.12. Positiv forskjell gir grunnlag for utsatt skatt; negativ forskjell gir grunnlag for utsatt skattefordel.':
    'Comparison between accounting book value and tax declining-balance value as of 31 Dec. A positive difference gives rise to a deferred tax liability; a negative difference gives rise to a deferred tax asset.',
  'Ingen driftsmidler å sammenligne for dette året.': 'No fixed assets to compare for this year.',
  Gruppe: 'Group',
  'Regnskapsm. verdi': 'Book value',
  'Skattem. verdi': 'Tax value',
  'Midlertidig forskjell': 'Temporary difference',
  'Regnsk. avskr.': 'Acct. depr.',
  'Skattem. avskr.': 'Tax depr.',
  'Førte nedskrivninger i året': 'Posted write-downs this year',

  // /anlegg/ dynamic JS strings
  'Du må oppgi en skriftlig begrunnelse for å reversere nedskrivningen.':
    'You must provide a written reason to reverse the write-down.',
  'Et av beløpene kan ikke leses.': 'One of the amounts cannot be read.',
  'Fører avskrivningene …': 'Posting depreciation …',
  'Ingen bestemt bygning': 'No specific building',
  'Inngående saldo er lagret.': 'Opening balance saved.',
  'Klar til føring': 'Ready to post',
  'Lineær mnd.': 'Linear mo.',
  'Lineær månedlig': 'Straight-line monthly',
  'Skattemessig saldo': 'Tax declining-balance',
  'Skattemessig saldo bygger på årets forslag (ikke ført ennå).':
    "Tax declining-balance is based on this year's proposal (not yet posted).",
  'Vi fikk ikke ført avskrivningene.': 'Could not post depreciation.',
  'Vi fikk ikke ført den månedlige avskrivningen.': 'Could not post monthly depreciation.',
  'Vi fikk ikke ført nedskrivningen.': 'Could not post the write-down.',
  'Vi fikk ikke hentet forhåndsvisning av månedlig avskrivning.':
    'Could not load monthly depreciation preview.',
  'Vi fikk ikke lagret inngående saldo.': 'Could not save the opening balance.',
  'Vi fikk ikke reversert den månedlige avskrivningen.':
    'Could not reverse monthly depreciation.',
  ført: 'posted',
  'Angre avgang': 'Undo disposal',
  'Gevinst- og tapskonto': 'Gain and loss account',
  'Kontroller feltene for nedskrivningen.': 'Check the write-down fields.',
  'Kostprisen kan ikke leses.': 'The cost price cannot be read.',
  'Oppgi datoen driftsmidlet gikk ut.': 'Enter the disposal date.',
  'Regnskapsmessige og skattemessige verdier stemmer overens.':
    'Accounting and tax values match.',
  'Rett avskrivningene': 'Correct depreciation',
  'Reverser nedskrivning': 'Reverse write-down',
  'Salgssummen kan ikke leses.': 'The sale proceeds cannot be read.',
  'Tilskuddet kan ikke leses.': 'The grant amount cannot be read.',
  'Utrangeringsverdien kan ikke leses.': 'The salvage value cannot be read.',
  'Vanlig sats': 'Standard rate',
  'Verdien ved registerets start kan ikke leses.': 'The opening value cannot be read.',
  'Vi fikk ikke angret avgangen.': 'Could not undo the disposal.',
  'Vi fikk ikke hentet anleggsregisteret.': 'Could not load the fixed asset register.',
  'Vi fikk ikke hentet avskrivningene.': 'Could not load depreciation.',
  'Vi fikk ikke hentet midlertidige forskjeller.': 'Could not load temporary differences.',
  'Vi fikk ikke kontrollert avskrivningene.': 'Could not validate depreciation.',
  'Vi fikk ikke lagret driftsmidlet.': 'Could not save the fixed asset.',
  'Vi fikk ikke registrert avgangen.': 'Could not record the disposal.',
  'Vi fikk ikke reversert avskrivningene.': 'Could not reverse depreciation.',
  'Vi fikk ikke reversert nedskrivningen.': 'Could not reverse the write-down.',
  'Vi fikk ikke slettet driftsmidlet.': 'Could not delete the fixed asset.',
  'Oppgi dato for nedskrivningen.': 'Enter a date for the write-down.',
  'Oppgi et gyldig nedskrivningsbeløp større enn null.':
    'Enter a valid write-down amount greater than zero.',
  'Oppgi en skriftlig årsak til verdifallet (regnskapsloven § 5-3).':
    'Enter a written reason for the impairment (Norwegian Accounting Act § 5-3).',
  'Ingen midlertidig forskjell': 'No temporary difference',
  'Skattepliktig forskjell (grunnlag for utsatt skatt)':
    'Taxable temporary difference (deferred tax liability basis)',
  'Fradragsberettiget forskjell (grunnlag for utsatt skattefordel)':
    'Deductible temporary difference (deferred tax asset basis)',
  Nedskriv: 'Write down',

  // =========================================================================
  // /avdelinger/: Departments, projects & branches
  // =========================================================================
  'Opprett avdelinger, prosjekter eller driftsgrener for å se resultat og nøkkeltall per del av virksomheten.':
    'Create departments, projects, or branches to track profit and loss and key figures for each part of the business.',
  'Henter avdelinger og prosjekter …': 'Loading departments and projects …',
  'Resultat per måned': 'Profit & loss by month',
  'Inntekter og kostnader uten mva. Inngående balanse og årsavslutningen er holdt utenfor; alt annet som er ført i året er med, også bilag hentet fra et annet program og tilbakeføringer.':
    'Revenue and expenses excl. VAT. Opening balances and year-end closing are excluded; everything else posted during the year is included, including imported vouchers and reversals.',
  'Ingen avdelinger, prosjekter eller driftsgrener ennå':
    'No departments, projects, or branches yet',
  'Driftsgrener fra NIBIO': 'Farm enterprises from NIBIO',
  'Kodene fra Landbrukets kodesystem, som gårdsregnskap og landbruksrådgivere bruker. Kryss av for det gården driver med. Navnene kan endres etterpå.':
    'Codes from the Norwegian Agricultural Coding System used in farm accounting and by agricultural advisers. Tick what the farm operates. Names can be changed afterwards.',
  'Legg til valgte': 'Add selected',
  'Sett opp': 'Set up',
  'Koden står i SAF-T-filen og kan ikke endres. En verdi det er ført på kan ikke slettes, bare deaktiveres: da tilbys den ikke i nye føringer, men står på bilagene som har den.':
    'The code is exported in the SAF-T file and cannot be changed. A value with posted entries cannot be deleted, only disabled: it will no longer be offered on new entries, but remains on existing vouchers.',
  'Ny dimensjon': 'New dimension',
  'Hva vil du sortere etter?': 'What do you want to track by?',
  KUNDETYPE: 'CUSTTYPE',
  'Inntil ni bokstaver eller tall.': 'Up to nine letters or digits.',
  'Legg til dimensjon': 'Add dimension',
  'Bare en administrator eller eier kan sette opp avdelinger, prosjekter og driftsgrener.':
    'Only an administrator or owner can set up departments, projects, and branches.',

  // /avdelinger/ dynamic JS strings
  'Deaktivert. Den tilbys ikke i nye føringer.':
    'Disabled. It will not be offered in new entries.',
  'Deaktivert. Ingen av verdiene tilbys i nye føringer.':
    'Disabled. None of its values will be offered in new entries.',
  'Sett opp en avdeling eller et prosjekt under, og legg til verdiene. Så kan du velge dem når du fører.':
    'Set up a department or project below and add its values. You can then select them when posting.',
  'Velg driftsgrenene gården har fra NIBIOs liste under, eller sett opp avdelinger og prosjekter selv.':
    'Select your farm enterprises from the NIBIO list below, or set up departments and projects yourself.',
  'Slettet.': 'Deleted.',
  '(lagt til)': '(added)',
  'Ble ikke lagret.': 'Could not be saved.',
  'Ble ikke lagt til.': 'Could not be added.',
  'En administrator eller eier kan sette dem opp.': 'An administrator or owner can set them up.',
  'Endre navn': 'Rename',
  'Ikke brukt': 'Unused',
  'Kryss av for minst en.': 'Select at least one.',
  'Lagt til.': 'Added.',
  'Lagt til. Legg til verdiene under den.': 'Added. Add its values underneath.',
  'Noe annet': 'Something else',
  'Vi fikk ikke hentet avdelingene.': 'Could not load departments.',
  'Vi fikk ikke hentet resultatet.': 'Could not load profit and loss.',
  Driftsgrener: 'Branches',
  Brukt: 'Used',
  Deaktivert: 'Disabled',

  // =========================================================================
  // /avstemming/: Reconciliation & tax settlement
  // =========================================================================
  'Avstemming og skatteoppgjør | Myntos': 'Reconciliation and tax settlement | Myntos',
  'Årsoppgjør og kontroll': 'Year-end & controls',
  Kontrollområder: 'Control areas',
  'Forskuddsskatt og skatteoppgjør': 'Advance tax and tax settlement',
  'Avstem hovedboken mot bank, reskontro, mva, a-melding og skatt, og last ned avstemmingspakke for revisor.':
    'Reconcile the general ledger against bank, sub-ledgers, VAT, A-melding, and tax, and download an auditor reconciliation package.',
  'Kjører avstemming …': 'Running reconciliation …',
  'Utvalg for avstemming': 'Reconciliation scope',
  'Avstemmingsdato (til og med)': 'Reconciliation date (through)',
  'Hent åpne krav fra Skatteetaten (krever systembruker)':
    'Fetch open claims from Skatteetaten (requires system user)',
  'Oppdater avstemming': 'Refresh reconciliation',
  'Last ned avstemmingspakke (ZIP)': 'Download reconciliation package (ZIP)',
  'ZIP-pakken inneholder PDF-sammendrag, 5 CSV-filer tilpasset norsk Excel (oversikt, bankavvik, åpne kunder, åpne leverandører, skatt og mva) og':
    'The ZIP package contains a PDF summary, 5 CSV files formatted for Norwegian Excel (overview, bank discrepancies, open customers, open suppliers, tax and VAT), and',
  'med SHA-256-sjekksummer.': 'with SHA-256 checksums.',
  'Avstemmingsstatus (': 'Reconciliation status (',
  'Oppsummering av avstemming': 'Reconciliation summary',
  Avvik: 'Discrepancy',
  'Mangler grunnlag': 'Missing basis',
  'Ikke relevant': 'Not applicable',
  'Før betaling av forskuddsskatt eller sluttavregning fra Skatteetaten som uforanderlige, mva-frie bilag i journalen':
    'Post advance tax payments or final tax settlements from Skatteetaten as immutable, VAT-free vouchers in the journal',
  'Konto 2500 (Avsatt / betalbar skatt)': 'Account 2500 (Accrued / payable tax)',
  'Konto 2540 (Betalt forskuddsskatt)': 'Account 2540 (Advance tax paid)',
  'Netto skyldig skatt (2500 minus 2540)': 'Net tax payable (2500 minus 2540)',
  'Du har lesetilgang her. Du kan forhåndsvise både forskuddsskatt og skatteoppgjør, men må ha skrivetilgang til regnskapet for å bokføre bilag.':
    'You have read-only access here. You can preview both advance tax and tax settlements, but need write access to the ledger to post vouchers.',
  'Bokfør forskuddsskatt': 'Post advance tax',
  'Termin (valgfritt)': 'Instalment (optional)',
  'Ingen termin angitt': 'No instalment specified',
  '1. termin': '1st instalment',
  '2. termin': '2nd instalment',
  '3. termin': '3rd instalment',
  '4. termin': '4th instalment',
  'F.eks. Forskuddsskatt 2026, 1. termin': 'E.g. Advance tax 2026, 1st instalment',
  'Forhåndsvisning av bilag': 'Voucher preview',
  'Bokfør skatteoppgjør': 'Post tax settlement',
  'Avstemmer fastsatt skatt fra skatteoppgjøret mot tidligere avsatt skatt (2500) og betalt forskuddsskatt (2540). Eventuell korreksjon føres på 8300, og renter på 8050 eller 8150.':
    'Reconciles assessed tax from the tax settlement against previously accrued tax (2500) and paid advance tax (2540). Any adjustment is posted to 8300, and interest to 8050 or 8150.',
  'Fastsatt skatt (kr)': 'Assessed tax (NOK)',
  'Renter (kr, valgfritt)': 'Interest (NOK, optional)',
  'Positivt beløp = skattefri rentegodtgjørelse (8050, sktl. § 5-15). Negativt beløp = ikke fradragsberettiget rentetillegg (8150, sktl. § 6-15).':
    'Positive amount = tax-free interest credit (8050, Tax Act § 5-15). Negative amount = non-deductible interest surcharge (8150, Tax Act § 6-15).',
  'Betalt forskuddsskatt, 2540 (valgfritt)': 'Advance tax paid, 2540 (optional)',
  'Hentes fra konto 2540': 'Fetched from account 2540',
  'La feltet stå tomt for å bruke dagens saldo på konto 2540.':
    'Leave blank to use the current balance on account 2540.',
  'Tidligere avsatt skatt, 2500 (valgfritt)': 'Previously accrued tax, 2500 (optional)',
  'Hentes fra konto 2500': 'Fetched from account 2500',
  'La feltet stå tomt for å bruke dagens saldo på konto 2500.':
    'Leave blank to use the current balance on account 2500.',
  'Oppgjørsretning (valgfri kontroll)': 'Settlement direction (optional check)',
  'Beregn automatisk': 'Calculate automatically',
  'Restskatt å betale': 'Additional tax payable',
  'Skatt til gode': 'Tax refund due',
  'Går i null (oppgjort)': 'Balances to zero (settled)',
  'F.eks. Skatteoppgjør 2025': 'E.g. Tax settlement 2025',
  'Før betaling eller utbetaling direkte mot konto 1920 Bank i samme bilag':
    'Post payment or refund directly against account 1920 Bank in the same voucher',
  'Forhåndsvis skatteoppgjør': 'Preview tax settlement',

  // /avstemming/ dynamic JS strings
  'Aksjeselskap (AS): betaling av forskuddsskatt føres som Debet 2540 Forskuddsskatt / Kredit 1920 Bank og avregnes når skatteoppgjøret kommer.':
    'Limited company (AS): advance tax payment is posted as Debit 2540 Advance tax / Credit 1920 Bank and settled when the tax assessment arrives.',
  'Enkeltpersonforetak (ENK): personlig forskuddsskatt er en privat kostnad, aldri en driftskostnad. Betaling fra bedriftskonto føres som Debet 2060 Privatuttak / Kredit 1920 Bank.':
    'Sole proprietorship (ENK): personal advance tax is a private cost, never a business expense. Payment from the business account is posted as Debit 2060 Private drawings / Credit 1920 Bank.',
  'For enkeltpersonforetak (ENK) er personlig forskuddsskatt en privat kostnad og aldri en fradragsberettiget driftskostnad. Betaling fra bedriftskonto føres derfor som privatuttak (Debet 2060 / Kredit 1920).':
    'For sole proprietorships (ENK), personal advance tax is a private cost and never a deductible business expense. Payment from the business account is therefore posted as private drawings (Debit 2060 / Credit 1920).',
  'For aksjeselskap føres betalt forskuddsskatt mot balansekonto 2540 Forskuddsskatt (Debet 2540 / Kredit 1920) frem til skatteoppgjøret gjøres opp.':
    'For limited companies (AS), paid advance tax is posted to balance sheet account 2540 Advance tax (Debit 2540 / Credit 1920) until the final tax assessment is settled.',
  'Betalt forskuddsskatt må være et gyldig beløp på 0 eller mer.':
    'Advance tax paid must be a valid amount of 0 or more.',
  'Fastsatt skatt må være 0 eller høyere.': 'Assessed tax must be 0 or higher.',
  'Forhåndsvisning klar. Kontroller linjene før du bokfører.':
    'Preview ready. Review the lines before posting.',
  'Oppgi et gyldig inntektsår.': 'Enter a valid income year.',
  'Oppgi et gyldig regnskapsår mellom 2000 og 2100.':
    'Enter a valid financial year between 2000 and 2100.',
  'Oppgi et positivt beløp for forskuddsskatten.':
    'Enter a positive amount for advance tax.',
  'Oppgi oppgjørsdato.': 'Enter a settlement date.',
  'Oppgi betalingsdato.': 'Enter a payment date.',
  'Renter må oppgis som et gyldig kronebeløp (positivt eller negativt).':
    'Interest must be entered as a valid NOK amount (positive or negative).',
  'Tidligere avsatt skatt må være et gyldig beløp på 0 eller mer.':
    'Previously accrued tax must be a valid amount of 0 or more.',
  'Vi fikk ikke beregnet skatteoppgjøret.': 'Could not calculate the tax settlement.',
  'Vi fikk ikke bokført forskuddsskatten.': 'Could not post the advance tax.',
  'Vi fikk ikke bokført skatteoppgjøret.': 'Could not post the tax settlement.',
  'Vi fikk ikke forhåndsvist forskuddsskatten.': 'Could not preview the advance tax.',
  'Vi fikk ikke åpnet avstemmingssiden.': 'Could not open the reconciliation page.',
  'Vi fikk ikke hentet avstemmingen.': 'Could not load the reconciliation.',
  'Alle relevante områder er avstemt per valgt dato.':
    'All relevant areas are reconciled as of the selected date.',
  'Sanntidssaldo i bank (PSD2)': 'Live bank balance (PSD2)',
  'Disponibel saldo (PSD2)': 'Available balance (PSD2)',
  'Sist synkronisert (PSD2)': 'Last synced (PSD2)',
  'Ikke hentet ennå': 'Not fetched yet',
  'Aldri synkronisert': 'Never synced',
  'Banksamtykke utløper snart eller har utløpt. Forny med BankID →':
    'Bank consent is expiring soon or has expired. Renew with BankID →',
  'Fastsatt skatt': 'Assessed tax',
  'Ingen kontoer': 'No accounts',
  'Korreksjon (8300)': 'Adjustment (8300)',
  'Netto restskatt / til gode': 'Net tax payable / refundable',
  'Renter (8050/8150)': 'Interest (8050/8150)',
  Konkurs: 'Bankrupt',
  Slettet: 'Deleted',
  Tvangsavvikling: 'Compulsory liquidation',
  'Under avvikling': 'Under liquidation',
  'Ikke mva-reg.': 'Not VAT-reg.',
  'Kritisk varsel': 'Critical alert',
  Varsel: 'Warning',
  'OK i Brreg': 'OK in Brreg',
  'Ikke funnet': 'Not found',
  'Uten orgnr': 'No org. no.',
  'Brreg utilgjengelig': 'Brreg unavailable',

  // =========================================================================
  // /bilag/: Vouchers / general journal
  // =========================================================================
  'Alt som er ført i regnskapet, med bilagslinjer og kontobevegelser. Velg en konto for å se saldo og historikk.':
    'Everything posted in the books, with voucher lines and account movements. Select an account to view its balance and history.',
  'Henter bilag …': 'Loading vouchers …',
  Januar: 'January',
  Februar: 'February',
  Mars: 'March',
  April: 'April',
  Juni: 'June',
  Juli: 'July',
  August: 'August',
  September: 'September',
  Oktober: 'October',
  November: 'November',
  Desember: 'December',
  'Ført fra': 'Posted from',
  'For eksempel 1920': 'For example 1920',
  'Tekst eller bilagsnummer': 'Text or voucher number',
  'Bare bilag med dokument': 'Only vouchers with documents',
  'Skjul reverserte': 'Hide reversed',
  'Inn og ut av banken (1920)': 'In and out of the bank (1920)',
  'Ingen bilag i utvalget.': 'No vouchers match this filter.',

  // /bilag/ dynamic JS strings
  'Du har ikke tilgang til å lese regnskapet.': 'You do not have permission to view the ledger.',
  'Tidligere program': 'Previous program',
  '1 dokument': '1 document',
  'Vi fikk ikke hentet bilagene.': 'Could not load vouchers.',
  'Vi fikk ikke hentet selskapet.': 'Could not load the company.',
  Bilagslinjer: 'Voucher lines',
  Posteringer: 'Postings',
  Journal: 'Journal',
  'Rediger betaling →': 'Edit payment →',
  'Åpne under Manuelt bilag →': 'Open under Manual voucher →',
  'Åpne under Leverandørfakturaer →': 'Open under Supplier invoices →',
  'Åpne under Faktura →': 'Open under Invoices →',
  'Åpne under Lønn →': 'Open under Payroll →',
  'Åpne under Reise og kjørebok →': 'Open under Travel & mileage →',
  'Åpne under Periodisering →': 'Open under Accruals →',
  'Åpne under Anlegg →': 'Open under Fixed assets →',
  'Åpne under Lån og utbytte →': 'Open under Loans & dividends →',
  'Åpne under Firmakort →': 'Open under Company cards →',
  'Åpne under Lager →': 'Open under Inventory →',
  'Åpne under MVA-justeringer →': 'Open under VAT adjustments →',

  // =========================================================================
  // /inngaende-balanse/: Opening balance
  // =========================================================================
  'Før inngående saldoer ved årsskiftet fra SAF-T eller saldobalanse, så bank, reskontro og egenkapital stemmer fra dag en.':
    'Post opening balances at the turn of the year from SAF-T or a trial balance, so bank, sub-ledgers, and equity match from day one.',
  'Henter inngående balanse …': 'Loading opening balance …',
  'Flytter du fra et annet regnskapsprogram?': 'Moving from another accounting program?',
  'Last opp eksportfilene (SAF-T, Tripletex Årsregnskap, SIE4, Excel/CSV m.m.) under «Hent regnskapet fra et annet program» i stedet. Myntos fører inngående balanse fra det første året, og bilagene for hvert år, samlet på en gang.':
    'Upload your export files (SAF-T, Tripletex Annual Accounts, SIE4, Excel/CSV, etc.) under "Import your books from another program" instead. Myntos posts the opening balance for the first year and all vouchers for each year together in one go.',
  'Ført inngående balanse': 'Posted opening balance',
  'Kunde/leverandør': 'Customer/supplier',
  'Rett inngående balanse': 'Correct opening balance',
  'En ført balanse endres ikke. Retting reverserer den og fører den nye i samme operasjon, så begge står i regnskapet med lenke mellom seg.':
    'A posted opening balance is never overwritten. Correcting reverses it and posts the new one in the same operation, so both remain in the ledger linked to each other.',
  'Saldoer per 1. januar': 'Balances as of 1 January',
  'Last inn SAF-T-fil eller saldobalanse': 'Load SAF-T file or trial balance',
  'SAF-T-filen (XML eller ZIP) for året du starter i Myntos, eller for hele året før, eller saldobalansen etter årsoppgjøret (CSV eller Excel .xlsx). Myntos leser kontoene, saldoene og kundene og leverandørene med åpne poster, og fyller inn skjemaet under. Ingenting føres før du har kontrollert det.':
    'The SAF-T file (XML or ZIP) for the year you start in Myntos, or for the entire previous year, or the post-closing trial balance (CSV or Excel .xlsx). Myntos reads the accounts, balances, and customers and suppliers with open items and fills in the form below. Nothing is posted until you review it.',
  'Dette mangler i Myntos før balansen kan føres':
    'Missing in Myntos before the opening balance can be posted',
  'Legg til kontoer og parter': 'Add accounts and parties',
  'Manglende balansekontoer i kontoplanen': 'Missing balance-sheet accounts in chart of accounts',
  'Kontoene under finnes ikke i kontoplanen ennå. Du kan legge dem til her med foreslått gruppering, eller åpne Kontoplan i ny fane uten å miste linjene du har fylt inn.':
    'The accounts below are not in your chart of accounts yet. You can add them here with suggested groupings, or open Chart of accounts in a new tab without losing the lines you entered.',
  'Legg til manglende balansekontoer': 'Add missing balance-sheet accounts',
  'Åpne Kontoplan i ny fane': 'Open Chart of accounts in new tab',
  'Bare en administrator eller eier kan legge til kontoer i kontoplanen.':
    'Only an administrator or owner can add accounts to the chart of accounts.',
  'Eiendeler (1000–1999, f.eks. bank 1920) føres i debet, mens egenkapital (f.eks. 2000/2050) og gjeld (2000–2999) føres i kredit, slik at sum debet og sum kredit blir like.':
    'Assets (1000–1999, e.g. bank 1920) go on debit, while equity (e.g. 2000/2050) and liabilities (2000–2999) go on credit, so total debit equals total credit.',
  'Kunder og leverandører med åpne poster føres som en linje per faktura på 1500 og 2400, med parten valgt. Mva som ikke var gjort opp ved årsskiftet føres på 2740.':
    'Customers and suppliers with open items are entered as one line per invoice on 1500 and 2400, with the party selected. Unsettled VAT at year-end is posted to 2740.',
  'Før inngående balanse': 'Post opening balance',

  // /inngaende-balanse/ dynamic JS strings
  'Rettet balanse': 'Corrected balance',
  'Rettet inngående balanse per 1. januar': 'Corrected opening balance as of 1 January',
  'Reversere den førte inngående balansen? Den blir stående i regnskapet med en reversering.':
    'Reverse the posted opening balance? It will remain in the ledger alongside a reversal.',
  'Vi fikk ikke ført balansen.': 'Could not post the opening balance.',
  'Vi fikk ikke kontrollert balansen.': 'Could not validate the opening balance.',
  'Vi fikk ikke lagt til alt.': 'Could not add everything.',
  'Vi fikk ikke lest filen.': 'Could not read the file.',
  'Vi fikk ikke reversert balansen.': 'Could not reverse the opening balance.',
  '(mangler konto)': '(missing account)',
  '(ukjent konto)': '(unknown account)',
  inngående: 'opening',
  utgående: 'closing',
  leverandør: 'supplier',
  kunde: 'customer',

  // =========================================================================
  // /kontantstrom/: Cash flow & payments register
  // =========================================================================
  'Henter registeret …': 'Loading register …',
  'Tips:': 'Tip:',
  'Du kan også sende fakturaer og kvitteringer til':
    'You can also email invoices and receipts to',
  ', så dukker de opp under': ', and they will appear under',
  'Registrer en betaling': 'Record a payment',
  'Registrer en utgift': 'Record an expense',
  'Registrer en inntekt': 'Record income',
  'Velg utgift eller inntekt': 'Choose expense or income',
  Utgift: 'Expense',
  'Bekreft retning': 'Confirm direction',
  'Dette ser ut som en utgift (penger ut), ikke en inntekt. Hva vil du registrere det som?':
    'This looks like an expense (money out), not income. How would you like to record it?',
  'Dette ser ut som en inntekt (penger inn), ikke en utgift. Hva vil du registrere det som?':
    'This looks like income (money in), not an expense. How would you like to record it?',
  'KI er usikker på om dette er en inntekt eller en utgift. Hva vil du registrere det som?':
    'AI is unsure whether this is income or an expense. How would you like to record it?',
  'Inntekt (penger inn)': 'Income (money in)',
  'Utgift (penger ut)': 'Expense (money out)',
  'Vis i registeret': 'View in register',
  'Spurt av KI': 'Asked by AI',
  'Skriv et annet svar': 'Write a different answer',
  'Velg fil, eller lim inn bilde i feltet': 'Choose a file, or paste an image into the field',
  'Legg ved bilag': 'Attach receipt',
  'Last opp faktura, kvittering eller skjermbilder':
    'Upload invoice, receipt, or screenshots',
  'Dra filene hit, velg dem, eller lim inn bilder i boksen under. PDF og bilder, så mange som bilaget trenger.':
    'Drop files here, choose them, or paste images in the box below. PDFs and images, as many as the voucher needs.',
  'Ta bilde av kvitteringen': 'Take a photo of the receipt',
  'Legg til flere filer': 'Add more files',
  'Fjern alle': 'Remove all',
  'Allerede lastet opp': 'Already uploaded',
  'Fjern filen': 'Remove file',
  'Denne filen er kanskje allerede lastet opp': 'This file may already have been uploaded',
  'Disse filene er kanskje allerede lastet opp': 'These files may already have been uploaded',
  'Du kan fortsatt føre betalingen hvis samme bilag gjelder en ny betaling.':
    'You can still record the payment if the same document applies to a new payment.',
  'Leser bilaget …': 'Reading receipt …',
  'Leser tekst fra bildet …': 'Reading text from image …',
  'Leser tekst fra PDF …': 'Reading PDF text …',
  'Tolker beskrivelsen …': 'Interpreting description …',
  'Tolker beskrivelsen og velger kategori …': 'Interpreting description and choosing category …',
  'Sjekker om dette er utgift eller inntekt …': 'Checking whether this is an expense or income …',
  'Analyserer bildet og fyller ut feltene …': 'Analyzing image and filling in fields …',
  'Velger kategori og fyller ut feltene …': 'Choosing category and filling in fields …',
  'Skriver beskrivelse og fullfører forslaget …': 'Writing description and finishing proposal …',
  'Ser på førstesiden av PDF-en for manglende felter …':
    'Inspecting page 1 of the PDF for missing fields …',
  Oppdater: 'Update',
  'Mangler bilag': 'Missing receipt or invoice',
  'Legg ved kvittering eller faktura før du bokfører, så regnskapet har lovpålagt dokumentasjon.':
    'Attach a receipt or invoice before posting so the books have legally required documentation.',
  'Bokfør uten bilag likevel': 'Post without document anyway',
  'Etter bokføringsloven krever kjøp, utgifter og salg dokumentasjon (kvittering eller faktura). Legg ved bilaget før du bokfører.':
    'Under the Norwegian Bookkeeping Act, purchases, expenses, and sales require documentation (a receipt or invoice). Attach the document before posting.',
  'Ingen bilag? Fyll inn manuelt': 'No receipt? Enter manually',
  'Penger inn': 'Money in',
  'Penger ut': 'Money out',
  'Hva gjaldt det?': 'What was it for?',
  'For et oppgjør med trekk, en utbetaling minus gebyr eller en kvittering med to mva-satser.':
    'For a settlement with deductions, a payout minus fees, or a receipt with two VAT rates.',
  'En linje per post på bilaget, med beløpet inkludert mva slik det står. Penger inn legges til, penger ut trekkes fra.':
    'One line per item on the receipt, with amounts incl. VAT as shown. Money in is added; money out is subtracted.',
  'Tilbake til en linje': 'Back to single line',
  'Skriv et navn, eller velg fra lista': 'Type a name, or choose from the list',
  'Vis motpartene dine': 'Show your counterparties',
  'Føringen går fint uten.': 'You can post without one.',
  'Se motpartene dine': 'View your counterparties',
  'Foreslått ut fra typen. Endre hvis fakturaen sier noe annet.':
    'Suggested from the type. Change if the invoice specifies otherwise.',
  'Typen fører hit. Kontoene du har lagt til i':
    'This type posts here. Accounts you have added in',
  'kan velges i stedet.': 'can be selected instead.',
  Kontant: 'Cash',
  'Rollen din i denne organisasjonen lar deg se registeret, men ikke føre i det.':
    'Your role in this organisation lets you view the register, but not record entries in it.',
  'Henter tall …': 'Loading figures …',
  'Kasse og bank': 'Cash and bank',
  'Skyldig lønn / trekk': 'Payroll / tax payable',
  'Termin / periode': 'VAT period / date range',
  'Alle perioder': 'All periods',
  '1. termin (jan–feb)': 'Period 1 (Jan–Feb)',
  '2. termin (mar–apr)': 'Period 2 (Mar–Apr)',
  '3. termin (mai–jun)': 'Period 3 (May–Jun)',
  '4. termin (jul–aug)': 'Period 4 (Jul–Aug)',
  '5. termin (sep–okt)': 'Period 5 (Sep–Oct)',
  '6. termin (nov–des)': 'Period 6 (Nov–Dec)',
  'Egendefinert dato': 'Custom dates',
  'Alle motparter': 'All counterparties',
  'Ingen betalinger matcher filteret.': 'No payments match this filter.',
  'Kan jeg endre eller slette en betaling?': 'Can I edit or delete a payment?',
  'Ja, du kan endre betalinger så lenge regnskapsåret er åpent.':
    'Yes, you can edit payments while the financial year is open.',
  'Trykk': 'Click',
  'på linjen i registeret (eller bruk': 'on the row in the register (or use',
  'for å oppdatere flere samtidig, for eksempel til kode 86). Når årsavslutningen er fullført, låses året.':
    'to update several at once, for example to code 86). Once year-end closing is complete, the year is locked.',
  'Fordi bokføringsloven krever full sporbarhet, gjør':
    'Because the Norwegian Bookkeeping Act requires a full audit trail,',
  'to ting automatisk når du lagrer: motposterer den opprinnelige føringen og bokfører den rettede. Registeret viser dem som en samlet linje, og trekanten foran datoen viser historikken.':
    'automatically does two things when you save: it reverses the original entry and posts the corrected one. The register displays them as a single row, and the triangle next to the date shows the history.',
  'Hvorfor kan ingenting slettes?': 'Why can nothing be deleted?',
  'En betaling bokføres med en gang og kan ikke endres eller slettes, slik bokføringsloven krever.':
    'A payment is posted immediately and cannot be altered or deleted, as required by the Norwegian Bookkeeping Act.',
  'gjør derfor to ting når du lagrer: motposterer den opprinnelige føringen og legger inn den rettede. Alle tre bilagene blir stående i regnskapet, men registeret viser dem som en linje: den som gjelder nå. Trekanten foran datoen henter fram de to eldre.':
    'therefore does two things when you save: it reverses the original entry and posts the corrected one. All three vouchers remain in the ledger, but the register shows them as a single row: the current one. The triangle next to the date reveals the two earlier ones.',
  'er for betalinger som ikke skulle vært ført i det hele tatt.':
    'is for payments that should not have been recorded at all.',
  'Førte betalinger': 'Recorded payments',
  'Endre mva-kode på flere': 'Change VAT code on multiple',
  'Kryss av betalingene du vil endre i tabellen under, velg ny mva-kode og trykk bruk. Hver valgt betaling motposteres og bokføres på nytt med riktig mva-kode.':
    'Tick the payments you want to update in the table below, choose the new VAT code, and click apply. Each selected payment is reversed and reposted with the new VAT code.',
  'Ny mva-kode': 'New VAT code',
  'Endre mva-kode på valgte': 'Update VAT code on selected',
  'Kode 86 (omvendt avgiftsplikt): brukes på fjernleverbare tjenester fra utlandet uten mva på fakturaen (for eksempel programvare, skytjenester og annonsering). Utgående og inngående 25 % mva går i null (0 kr ekstra å betale), men rapporteres på mva-meldingen slik loven krever.':
    'Code 86 (reverse charge): used for remote services purchased abroad with no VAT on the invoice (for example software, cloud services, and advertising). Output and input 25% VAT cancel out (NOK 0 extra to pay), but are reported on the VAT return as required by law.',
  'Kode 87 (omvendt avgiftsplikt uten fradrag): brukes ved kjøp av tjenester fra utlandet uten fradragsrett. 25 % mva legges til kostnaden og betales til Skatteetaten.':
    'Code 87 (reverse charge, non-deductible): used for services purchased abroad without VAT deduction rights. 25% VAT is added to the cost and paid to Skatteetaten.',
  'En innbetaling på faktura kan ikke redigeres her. Bruk «Reverser» på linjen og registrer den riktige betalingen på fakturaen.':
    'An invoice payment cannot be edited here. Use "Reverse" on the row and record the correct payment on the invoice.',
  Bilagsfil: 'Supporting file',
  'Ingen føringer ennå. Registrer den første betalingen i skjemaet.':
    'No entries yet. Record your first payment in the form.',

  // /kontantstrom/ dynamic JS strings
  '(anslått til gode)': '(estimated refund)',
  '(anslått å betale)': '(estimated payable)',
  'Beløpet i kroner, for eksempel 1 250,00': 'Amount in NOK, for example 1,250.00',
  'Registrer inntekt': 'Record income',
  'Lagrer endringene …': 'Saving changes …',
  'Fører inntekten …': 'Recording income …',
  'Fører utgiften …': 'Recording expense …',
  'Fører betalingen …': 'Recording payment …',
  '1 bilagsfil lagret': '1 supporting file saved',
  'En føring mangler': '1 entry missing receipt',
  'Et oppdelt bilag trenger minst to linjer.': 'A split entry needs at least two lines.',
  'Foreslått av KI': 'Suggested by AI',
  'Din tekst': 'Your text',
  'Ditt svar': 'Your answer',
  'Fra bilaget': 'From the receipt',
  'Fra mva-meldingen': 'From the VAT return',
  'Fylt ut fra beskrivelsen din. Kontroller feltene og legg gjerne ved bilag før du fører.':
    'Filled in from your description. Check the fields and attach a receipt before recording.',
  'Fylt ut fra mva-meldingen, med kvitteringen fra Skatteetaten som bilag.':
    'Filled in from the VAT return, with the receipt from Skatteetaten attached.',
  'Fylt ut fra mva-meldingen, med kvitteringen fra Skatteetaten som bilag. Sett datoen til dagen pengene kom inn på kontoen.':
    'Filled in from the VAT return, with the receipt from Skatteetaten attached. Set the date to the day the money arrived in your account.',
  'Fylt ut fra mva-meldingen, med kvitteringen fra Skatteetaten som bilag. Sett datoen til dagen pengene gikk fra kontoen.':
    'Filled in from the VAT return, with the receipt from Skatteetaten attached. Set the date to the day the money left your account.',
  'Fylt ut fra mva-meldingen. Kvitteringen er ikke hentet, så legg ved kvitteringen fra banken. Sett datoen til dagen pengene kom inn på kontoen.':
    'Filled in from the VAT return. The receipt was not fetched, so attach your bank receipt. Set the date to the day the money arrived in your account.',
  'Fylt ut fra mva-meldingen. Kvitteringen er ikke hentet, så legg ved kvitteringen fra banken. Sett datoen til dagen pengene gikk fra kontoen.':
    'Filled in from the VAT return. The receipt was not fetched, so attach your bank receipt. Set the date to the day the money left your account.',
  'Fylt ut fra mva-meldingen. Kvitteringen er ikke hentet, så legg ved':
    'Filled in from the VAT return. The receipt was not fetched, so attach',
  'kvitteringen fra banken.': 'the receipt from your bank.',
  'Føringen er lagret, men registeret under ble ikke oppdatert. Last siden på nytt.':
    'The entry was saved, but the register below did not refresh. Reload the page.',
  'Ført av': 'Recorded by',
  'Hva gjaldt linjen?': 'What was this line for?',
  'Ingen registrerte motparter ennå. Skriv navnet, så lagres det når du fører.':
    'No counterparties registered yet. Type a name and it will be saved when you record.',
  'Ingen registrerte motparter passer. Navnet lagres som ny motpart når du fører.':
    'No registered counterparties match. The name will be saved as a new counterparty when you record.',
  'KI er ikke brukt på dette bilaget, så feltene er fylt ut av vår egen lesing av PDF-en. Er KI slått av for selskapet, kan du slå det på igjen under KI.':
    'AI was not used on this receipt, so the fields were populated by our built-in PDF reader. If AI is turned off for the company, you can re-enable it under AI.',
  'KI er ikke brukt på dette bilaget, så feltene er fylt ut av vår egen lesing av':
    'AI was not used on this receipt, so the fields were populated by our built-in reader of',
  'PDF-en. Er KI slått av for selskapet, kan du slå det på igjen under KI.':
    'the PDF. If AI is turned off for the company, you can re-enable it under AI.',
  'Kreditnota til en kunde': 'Credit note to a customer',
  'Laster opp dokumentet …': 'Uploading document …',
  'Legg dem ved på nytt fra registeret under.': 'Attach them again from the register below.',
  'Linjene går i null. Et bilag må flytte penger inn eller ut.':
    'The lines net to zero. A payment entry must move money in or out.',
  'Motposteringen feilet.': 'Reversal failed.',
  'Ny motpart. Navnet lagres når du fører.': 'New counterparty. The name is saved when you record.',
  'Oppdaterer forslaget med beskrivelsen din …': 'Updating suggestion with your description …',
  'Oppdaterer forslaget med svarene dine …': 'Updating suggestion with your answers …',
  'Penger tilbake på et kjøp': 'Refund on a purchase',
  'Regnet om': 'Converted',
  'Som sist': 'Same as last time',
  'Regnskapet viser da alle tre.': 'The ledger will then show all three.',
  'Sammensatt bilag': 'Split entry',
  'Selskapet var ikke mva-registrert på denne datoen, så hele beløpet føres uten mva (kode 0).':
    'The company was not VAT-registered on this date, so the full amount is posted without VAT (code 0).',
  'Sender svarene dine til den nye lesingen …': 'Sending your answers for a fresh reading …',
  'Sett datoen til dagen pengene gikk fra kontoen.':
    'Set the date to the day the money left the account.',
  'Sett datoen til dagen pengene kom inn på kontoen.':
    'Set the date to the day the money arrived in the account.',
  'Skjul info': 'Hide info',
  'Vis info': 'Show info',
  'Skriv beløpet i kroner, for eksempel 1 250,00.':
    'Enter the amount in NOK, for example 1,250.00.',
  'Skriv det med komma eller punktum foran ørene, som 1 250,50.':
    'Use a comma or dot before the decimals, such as 1,250.50.',
  'Skriv svaret ditt': 'Write your answer',
  'Skriver …': 'Typing …',
  Varekjøp: 'Purchase of goods',
  'Velg penger inn eller ut først': 'Choose money in or money out first',
  'Velg type': 'Select type',
  'Velg «ingen valgt» og før den, eller prøv igjen.':
    'Select "none selected" and record it, or try again.',
  'Vi fikk ikke ført betalingen.': 'Could not record the payment.',
  'Vi fikk ikke hentet mva-meldingen.': 'Could not load the VAT return.',
  'Vi fikk ikke hentet registeret.': 'Could not load the register.',
  'Vi fikk ikke lagret dokumentet.': 'Could not save the document.',
  'Vi fikk ikke lagret endringen. Den opprinnelige føringen står som før.':
    'Could not save the change. The original entry remains unchanged.',
  'Vi fikk ikke lest bilaget. Fyll ut skjemaet selv.':
    'Could not read the receipt. Fill in the form manually.',
  'Vi fikk ikke oppdatert forslaget. Sjekk feltene selv.':
    'Could not update the suggestion. Check the fields manually.',
  'Den opprinnelige føringen blir stående og en motsatt føring legges ved siden av,':
    'The original entry remains and an offsetting entry is posted alongside it,',
  'slik bokføringsloven krever. Skal betalingen bli stående, men med andre opplysninger,':
    'as required by the Norwegian Bookkeeping Act. If the payment should remain with different details,',
  'bruk «Rediger» i stedet.': 'use "Edit" instead.',
  'føringen motpostert og den rettede lagt inn, slik bokføringsloven krever.':
    'the original entry is reversed and the corrected one posted, as required by the Norwegian Bookkeeping Act.',
  føring: 'entry',
  føringer: 'entries',
  'ikke lest': 'not read',
  'inn på': 'into',
  'ut fra': 'out of',
  'kontoen. Sjekk at det stemmer med det banken viser.':
    'the account. Check that this matches your bank statement.',

  // =========================================================================
  // /kontoplan/: Chart of accounts (NS 4102)
  // =========================================================================
  'Administrer kontoer (NS 4102), kobling til næringsspesifikasjonen (SAF-T) og bankkontomerking.':
    'Manage accounts (NS 4102), mapping to the tax business specification (SAF-T), and bank account flags.',
  'Slik fungerer kontoplanen': 'How the chart of accounts works',
  'Hver konto havner i en post i næringsspesifikasjonen for det valgte året, og den samme posten brukes i SAF-T-filen. Kontonummeret kan ikke endres, og en konto det er ført på kan bare deaktiveres slik at historiske år forblir intakte.':
    'Each account maps to a line in the tax business specification for the selected year, and the same mapping is used in the SAF-T file. Account numbers cannot be changed, and an account with postings can only be disabled so historical years remain intact.',
  'Står selskapets penger på en annen konto enn 1920 (for eksempel driftskreditt på 2390 fra et annet program), merker du den som bankkonto så oversikten tar den med. Vil du også følge resultatet per avdeling, prosjekt eller driftsgren, setter du det opp under':
    'If the company holds funds in an account other than 1920 (for example, an overdraft facility on 2390 from another program), mark it as a bank account so the overview includes it. If you also want to track profit and loss by department, project, or branch, set that up under',
  'Henter kontoplanen …': 'Loading chart of accounts …',
  'Fire siffer, NS 4102.': 'Four digits, NS 4102.',
  'Post i næringsspesifikasjonen': 'Business specification line',
  'Foreslås ut fra kontonummeret når du har skrevet fire siffer.':
    'Suggested from the account number once you enter four digits.',
  'Regnskapsåret er avsluttet. Næringsspesifikasjonen for det er levert med disse postene, så de endres ikke her. En post som var feil, rettes ved å åpne året igjen først.':
    'This financial year is closed. Its business specification was filed with these mappings, so they cannot be changed here. To correct a line, reopen the year first.',
  'Med landbruk får selskapet kontoene fra landbrukets standard kontoplan (NIBIO), egne typer i registeret for melkeoppgjør, slakteoppgjør, produksjonstilskudd, kraftfôr og trekk, med riktig mva, og KI-en vet at et oppgjør fra Tine eller Nortura er et salg. Selskaper uten landbruk ser ingenting av dette.':
    'With agriculture enabled, the company gets accounts from the standard agricultural chart of accounts (NIBIO), dedicated payment types for milk settlements, slaughter settlements, production grants, concentrate feed, and deductions with the right VAT, and AI recognises settlements from Tine or Nortura as sales. Companies without agriculture see none of this.',
  '(telling av dyr, fôr og korn) og': '(counting animals, feed, and grain) and',
  '(melk, poteter, kjøtt og ved til husholdningen).':
    '(milk, potatoes, meat, and firewood for the household).',

  // /kontoplan/ dynamic JS strings
  'Aktiv, bankkonto': 'Active, bank account',
  'Av. Selskapet er ikke registrert med næringskode for jordbruk (01) eller skogbruk (02).':
    'Off. The company is not registered with an NACE industry code for agriculture (01) or forestry (02).',
  'Deaktivert. Kontoen tilbys ikke i nye føringer.':
    'Disabled. The account is not offered in new entries.',
  'Et forslag, ikke en avgjørelse: velg en annen post hvis den passer bedre.':
    'A suggestion, not final: choose another line if it fits better.',
  'Ingen post for året': 'No line for this year',
  'Ingen post (NA)': 'No line (NA)',
  'Kontoene står der fortsatt; deaktiver dem i listen hvis de er i veien.':
    'The accounts remain in place; disable them in the list if they are in the way.',
  'Landbruk er slått av.': 'Agriculture has been disabled.',
  'Landbruk er slått på.': 'Agriculture has been enabled.',
  'Slått av.': 'Turned off.',
  'Slått på.': 'Turned on.',
  'Valgt for hånd': 'Manually selected',
  'Vi fikk ikke hentet om landbruk er slått på.':
    'Could not check whether agriculture is enabled.',
  'Vi fikk ikke endret landbruk.': 'Could not update agriculture setting.',
  'Vi fikk ikke hentet kontoplanen.': 'Could not load the chart of accounts.',
  'Brukes av Myntos': 'Used by Myntos',
  'Endre post': 'Change mapping',
  'Ikke bankkonto': 'Not a bank account',
  'Ikke lenger bankkonto. Oversikten regner ikke kontoen med i banken.':
    'No longer a bank account. The overview will exclude this account from bank balances.',
  'Kontoen ble ikke lagt til.': 'Could not add the account.',
  'Kontoen er lagt til.': 'Account added.',
  'Kontoen må ha et navn.': 'The account must have a name.',
  'Kontonummeret må være fire siffer, som i NS 4102.':
    'The account number must be four digits, as in NS 4102.',
  'Legg til landbrukskontoene': 'Add agriculture accounts',
  'Merk som bankkonto': 'Mark as bank account',
  'Merket som bankkonto. Oversikten regner kontoen med i banken.':
    'Marked as a bank account. The overview will include this account in bank balances.',
  Kontoene: 'The accounts',
  'fantes fra før med et annet navn og er ikke endret. Landbrukstypene som bruker':
    'already existed with a different name and were not changed. The agriculture types using',
  'de numrene': 'those numbers',
  'det nummeret': 'that number',

  // =========================================================================
  // /manuelt-bilag/: Manual journal entries
  // =========================================================================
  'Før frie debet- og kreditposteringer uten banklinje, for eksempel ved årsslutt og omposteringer. Vanlige betalinger føres i':
    'Post free-form debit and credit entries without a bank line, for example at year-end or for reclassifications. Regular payments are recorded under',
  'Når bruker jeg manuelt bilag?': 'When should I use a manual journal entry?',
  'Bruk manuelt bilag for endring i varelager og buskap, kostnader som hører til et annet år, avskrivninger og flytting av en saldo fra en konto til en annen.':
    'Use manual journal entries for changes in inventory and livestock, expenses belonging to another year, depreciation, and transferring a balance from one account to another.',
  'Henter manuelle bilag …': 'Loading manual journal entries …',
  'Nytt manuelt bilag': 'New manual journal entry',
  'Årsoppgjørsføringer dateres 31. desember.': 'Year-end entries are dated 31 December.',
  Bilagstekst: 'Voucher description',
  'Endring varelager': 'Change in inventory',
  'Hvorfor bilaget føres, og for et anslag hvordan beløpet er regnet ut. Den lagres sammen med bilaget og kan ikke endres etterpå.':
    'Why the voucher is being posted, and for estimates how the amount was calculated. Saved with the voucher and cannot be changed afterwards.',
  'Med mva-kode er beløpet inkludert mva, og Myntos lager mva-linjen på 2700 eller 2710 selv. Kunder og leverandører velges på linjer på 1500 og 2400.':
    'When a VAT code is selected, the amount is incl. VAT and Myntos creates the VAT line on 2700 or 2710 automatically. Customers and suppliers are chosen on lines for 1500 and 2400.',
  'Valgfritt: telleliste, avskrivningsplan, kontoutskrift eller utregningen bak beløpet. Lastes opp når bilaget er ført.':
    'Optional: stocktake list, depreciation schedule, statement, or supporting calculation. Uploaded once the voucher is posted.',
  'Avbryt rettingen': 'Cancel correction',
  'Før bilaget': 'Post voucher',
  'Førte manuelle bilag': 'Posted manual journal entries',

  // /manuelt-bilag/ dynamic JS strings
  'Bilaget blir stående, og et speilvendt bilag føres i samme periode. Er bare beløpet eller kontoen feil, bruk «Rett» i stedet.':
    'The voucher remains in the ledger, and a mirrored reversal voucher is posted in the same period. If only the amount or account is wrong, use "Correct" instead.',
  'Du kan se de manuelle bilagene, men rollen din kan ikke føre dem.':
    'You can view manual journal entries, but your role cannot post them.',
  'Fylt ut fra beskrivelsen din. Kontroller linjene og trykk «Kontroller» før du fører.':
    'Filled in from your description. Review the lines and click "Validate" before posting.',
  'Før rettingen': 'Post correction',
  'Fører bilaget …': 'Posting voucher …',
  'Fører rettingen …': 'Posting correction …',
  'Vi fikk ikke ført bilaget.': 'Could not post the voucher.',
  'Vi fikk ikke kontrollert bilaget.': 'Could not validate the voucher.',
  'Vi fikk ikke lastet opp dokumentene.': 'Could not upload the documents.',
  'Vi fikk ikke reversert bilaget.': 'Could not reverse the voucher.',
  'Begrunnelse for reverseringen': 'Reason for reversal',
  'Legg ved dokumenter': 'Attach documents',
  'Reverser bilaget': 'Reverse voucher',
  'Velg en dato.': 'Choose a date.',
  'et bilag i et annet år': 'a voucher in another year',
  Rett: 'Correct',
  Reversering: 'Reversal',

  // =========================================================================
  // /perioder/: Period lock & audit event log
  // =========================================================================
  'Kontroll og sporing': 'Control & audit trail',
  Hendelseslogg: 'Event log',
  'Lås avsluttede måneder mot utilsiktede føringer, og gjennomgå eller eksporter selskapets hendelseslogg.':
    'Lock completed months against accidental postings, and review or export the company event log.',
  'Henter periodelås og hendelseslogg …': 'Loading period lock and event log …',
  'Periodelås per måned': 'Period lock by month',
  'En låst måned stanser nye bilag og reverseringer med dato i måneden. Opplåsing krever alltid en skriftlig begrunnelse som lagres i loggen.':
    'A locked month blocks new vouchers and reversals dated within that month. Unlocking always requires a written reason stored in the audit log.',
  'Dette regnskapsåret er avsluttet under': 'This financial year is closed under',
  '. Ingen måneder kan endres mens året er avsluttet.':
    '. No months can be changed while the year is closed.',
  'Du har lesetilgang her. Bare eier eller administrator kan låse eller låse opp måneder.':
    'You have read-only access here. Only an owner or administrator can lock or unlock months.',
  'Lås til og med måned': 'Lock through month',
  'Praktisk etter levert mva-termin eller ferdig bankavstemming. Allerede låste måneder forblir urørt.':
    'Handy after filing a VAT period or completing bank reconciliation. Already locked months remain untouched.',
  'Til og med måned': 'Through month',
  'Januar (01)': 'January (01)',
  'Februar (02)': 'February (02)',
  'Mars (03)': 'March (03)',
  'April (04)': 'April (04)',
  'Mai (05)': 'May (05)',
  'Juni (06)': 'June (06)',
  'Juli (07)': 'July (07)',
  'August (08)': 'August (08)',
  'September (09)': 'September (09)',
  'Oktober (10)': 'October (10)',
  'November (11)': 'November (11)',
  'Desember (12)': 'December (12)',
  'F.eks. Låst etter 1. mva-termin': 'E.g. Locked after VAT period 1',
  'Lås til og med valgt måned': 'Lock through selected month',
  'Låse- og opplåsingshistorikk (': 'Lock and unlock history (',
  'Utført av': 'Performed by',
  'Begrunnelse / notat': 'Reason / note',
  'Ingen låsinger eller opplåsinger registrert for dette regnskapsåret ennå.':
    'No locks or unlocks recorded for this financial year yet.',
  'Samlet revisjonsspor for selskapet: førte bilag og reverseringer, periodelås, årsavslutning, innsendinger og tilgang.':
    'Complete audit trail for the company: posted vouchers and reversals, period locks, year-end closing, submissions, and access changes.',
  Innsending: 'Submission',
  'Handling og detaljer': 'Action and details',
  'Ingen hendelser matcher filteret.': 'No events match your filter.',

  // /perioder/ dynamic JS strings
  '0 hendelser': '0 events',
  'Begrunnelse for opplåsing (påkrevd)': 'Reason for unlocking (required)',
  'Bekreft opplåsing': 'Confirm unlock',
  'Hvorfor må denne måneden åpnes igjen?': 'Why does this month need to be reopened?',
  'Kunne ikke låse opp perioden.': 'Could not unlock the period.',
  'Kunne ikke låse perioden.': 'Could not lock the period.',
  'Kunne ikke låse periodene.': 'Could not lock the periods.',
  'Lås måned': 'Lock month',
  'Lås opp': 'Unlock',
  'Låst opp': 'Unlocked',
  'Skriv en begrunnelse før du låser opp perioden.':
    'Enter a reason before unlocking the period.',
  'Vi fikk ikke hentet hendelsesloggen.': 'Could not load the event log.',
  'Vi fikk ikke hentet periodelås og hendelseslogg.':
    'Could not load period lock and event log.',
  'Vi fikk ikke hentet valgt regnskapsår.': 'Could not load the selected financial year.',

  // =========================================================================
  // /periodisering/: Accruals & deferrals
  // =========================================================================
  'Fordel forskuddsbetalte kostnader og inntekter jevnt over månedene de gjelder for, som balanserte bilag i':
    'Spread prepaid expenses and deferred revenue evenly across the months they apply to, as balanced vouchers in',
  'Merverdiavgift (mva):': 'Value-added tax (VAT):',
  'Etter merverdiavgiftsloven blir hele mva-beløpet stående i terminen til det opprinnelige kjøps- eller salgsbilaget. Oppgi alltid':
    'Under the Norwegian VAT Act, the entire VAT amount remains in the period of the original purchase or sales voucher. Always enter',
  'nettobeløpet uten mva': 'the net amount excl. VAT',
  'når du oppretter en periodiseringsplan.': 'when creating an accrual schedule.',
  'Henter periodiseringer …': 'Loading accruals …',
  'Ny periodiseringsplan': 'New accrual schedule',
  'Du har lesetilgang til dette regnskapet. Det er medlemmer med skrivetilgang som oppretter og bokfører periodiseringer.':
    'You have read-only access to these books. Members with write access can create and post accruals.',
  'Forskuddsbetalt kostnad': 'Prepaid expense',
  'Forskuddsfakturert inntekt': 'Deferred revenue',
  'For eksempel Årsforsikring 2026 eller Husleie Q1':
    'For example Annual insurance 2026 or Rent Q1',
  'Nettobeløp (eks. mva)': 'Net amount (excl. VAT)',
  'Eventuell avrundingsdifferanse på øre legges på siste termin.':
    'Any rounding difference in øre is placed on the final instalment.',
  Balansekonto: 'Balance sheet account',
  'Standardkonto opprettes automatisk hvis den mangler i kontoplanen.':
    'The default account is created automatically if missing from your chart of accounts.',
  Startmåned: 'Start month',
  'Antall måneder (2 til 60)': 'Number of months (2 to 60)',
  'Omklassifiseringsdato (valgfri)': 'Reclassification date (optional)',
  'Tomt felt bruker datoen på kildebilaget, eller den 1. i startmåneden.':
    'Leave blank to use the source voucher date, or the 1st of the start month.',
  'Før omklassifiseringsbilag (flytt beløpet fra resultatkontoen til balansekontoen først)':
    'Post reclassification voucher (move the amount from the P&L account to the balance sheet account first)',
  'Bokfør forfalte terminer med en gang (til og med i dag)':
    'Post due instalments immediately (up to and including today)',
  'Valgfrie koblinger og notat': 'Optional links and note',
  'Motpart (kunde eller leverandør)': 'Counterparty (customer or supplier)',
  'Kildebilag-ID (valgfritt)': 'Source voucher ID (optional)',
  'Intern bilags-ID': 'Internal voucher ID',
  'Kobler planen til opprinnelig kjøps- eller salgsbilag.':
    'Links the schedule to the original purchase or sales voucher.',
  'Dimensjoner (avdeling, prosjekt, driftsgren)':
    'Dimensions (department, project, branch)',
  'Notat / begrunnelse': 'Note / justification',
  'Forhåndsvis plan': 'Preview schedule',
  'Opprett periodiseringsplan': 'Create accrual schedule',
  Bokføringsdato: 'Posting date',
  Periodiseringsplaner: 'Accrual schedules',
  Fullførte: 'Completed',
  Avbrutte: 'Cancelled',
  Reverserte: 'Reversed',
  'Ingen periodiseringsplaner funnet.': 'No accrual schedules found.',

  // /periodisering/ dynamic JS strings
  'Antall måneder må være mellom 2 og 60.': 'Number of months must be between 2 and 60.',
  'Avbryt gjenværende': 'Cancel remaining',
  'Begrunnelse for tilbakeføring (minst 10 tegn, bokføringsforskriften § 5-12)':
    'Reason for reversal (at least 10 characters, Norwegian Bookkeeping Regulation § 5-12)',
  'Begrunnelsen må være minst 10 tegn.': 'The reason must be at least 10 characters.',
  'Bekreft avbrytelse': 'Confirm cancellation',
  'Bekreft tilbakeføring': 'Confirm reversal',
  Gjenstår: 'Remaining',
  'Kildebilag-ID må være et positivt heltall.': 'Source voucher ID must be a positive integer.',
  'Kunne ikke avbryte planen.': 'Could not cancel the schedule.',
  'Kunne ikke bokføre forfalte terminer.': 'Could not post due instalments.',
  'Kunne ikke bokføre terminen.': 'Could not post the instalment.',
  'Kunne ikke forhåndsvise planen.': 'Could not preview the schedule.',
  'Kunne ikke hente periodiseringsplaner.': 'Could not load accrual schedules.',
  'Kunne ikke opprette periodiseringsplanen.': 'Could not create the accrual schedule.',
  'Kunne ikke tilbakeføre bilagene.': 'Could not reverse the vouchers.',
  'Oppgi et gyldig nettobeløp større enn null (for eksempel 12 000,00).':
    'Enter a valid net amount greater than zero (for example 12,000.00).',
  'Opprett et selskap før du bruker periodisering.':
    'Create a company before using accruals.',
  'Skriv en beskrivelse for periodiseringen.': 'Enter a description for the accrual schedule.',
  'Skriv hvorfor bilagene tilbakeføres': 'Describe why the vouchers are being reversed',
  Tilbakefør: 'Reverse',
  'Tilbakefør termin': 'Reverse instalment',
  'Totalt nettobeløp': 'Total net amount',
  'Velg en resultatkonto.': 'Select an income statement account.',
  'Velg startmåned (ÅÅÅÅ-MM).': 'Choose a start month (YYYY-MM).',
  'Årsak til at gjenværende terminer avbrytes (valgfri)':
    'Reason for cancelling remaining instalments (optional)',
  'For eksempel Oppsagt avtale': 'For example Terminated contract',
  'Resultatkonto / balansekonto': 'P&L account / balance sheet account',
  Inntektskonto: 'Revenue account',
  Omklassifiseringsbilag: 'Reclassification voucher',

  // =========================================================================
  // /regnskap/: Financial reports & statutory specifications
  // =========================================================================
  'Regnskap | Myntos': 'Accounting & reports | Myntos',
  'Regnskap og lovpålagte rapporter': 'Accounting & statutory reports',
  'Resultatregnskap og balanse, saldobalanse, hovedbok, kunde- og leverandørspesifikasjon og mva-spesifikasjon (bokføringsloven § 5). Hver rapport kan lastes ned som PDF eller CSV for Excel.':
    'Income statement and balance sheet, trial balance, general ledger, customer and supplier sub-ledger, and VAT specification (Norwegian Bookkeeping Act § 5). Every report can be downloaded as PDF or CSV for Excel.',
  'Henter regnskapet …': 'Loading financial reports …',
  Regnskapsrapporter: 'Accounting reports',
  'Resultat og balanse': 'Income statement & balance sheet',
  'Kunde- og leverandørspesifikasjon': 'Customer & supplier ledger',
  'MVA-spesifikasjon': 'VAT specification',
  'Visningsmåte for resultat og balanse': 'Display mode for income statement and balance sheet',
  'År for år': 'Year by year',
  'Valgt periode': 'Selected period',
  'Trykk på en linje for å se kontoene bak, og på et beløp for å se bilagene.':
    'Click any line to inspect the underlying accounts, and any amount to view the vouchers.',
  'Slik den står ved utgangen av hvert år, eller i dag for året som pågår.':
    'As it stands at the end of each year, or today for the current year.',
  'Tallene er lest av det som er ført, uten mva, og er ikke et innsendt årsregnskap eller en skattemelding. Før et år er avsluttet har det ingen skattekostnad, med mindre det gamle programmet førte en, og resultatet står som «Udisponert resultat» under egenkapitalen. Årene avsluttes under':
    'These figures are read directly from posted entries, excl. VAT, and are not a submitted annual report or tax return. Before a year is closed it has no tax expense unless imported from a previous program, and net profit/loss appears as "Unallocated profit/loss" under equity. Years are closed under',
  ', og for et aksjeselskap leveres årsregnskapet til Regnskapsregisteret under':
    ', and for a limited company (AS) the annual accounts are filed with Regnskapsregisteret under',
  '. Hvert bilag ser du under': '. Individual vouchers can be viewed under',
  'Ingenting er ført ennå': 'Nothing posted yet',
  'Når det er ført bilag, står resultatet og balansen for hvert år her. Kommer du fra et annet program, kan du':
    'Once vouchers have been posted, the income statement and balance sheet for each year will appear here. If you are moving from another program, you can',
  'hente regnskapet derfra': 'import your books from there',
  ', også for tidligere år.': ', including previous years.',
  'Vis kontoer uten bevegelse': 'Show accounts with no activity',
  'Ingen saldoer eller bevegelser i valgt periode.':
    'No balances or movements in the selected period.',
  'Alle, eller f.eks. 1920': 'All, or e.g. 1920',
  'Ingen kontobevegelser i valgt periode.': 'No account movements in the selected period.',
  'Kunder (1500)': 'Customers (1500)',
  'Leverandører (2400)': 'Suppliers (2400)',
  'Vis parter med null i saldo': 'Show parties with zero balance',
  'Ikke forfalt': 'Not due',
  '1-30 d': '1–30 days',
  '31-60 d': '31–60 days',
  '61-90 d': '61–90 days',
  'Over 90 d': 'Over 90 days',
  'Ingen parter med åpne poster eller bevegelser.':
    'No parties with open items or movements.',
  'Sammendrag per SAF-T mva-kode': 'Summary by SAF-T VAT code',
  'Ingen mva-kodede posteringer i valgt periode.':
    'No VAT-coded postings in the selected period.',
  'Underliggende bilagslinjer': 'Underlying voucher lines',
  'Sortert etter posteringsdato. Tallene er bokført mva i øre; selve mva-meldingen under':
    'Sorted by posting date. Figures show posted VAT in øre; the VAT return under',
  'runder hver kode til hele kroner ved innsending.':
    'rounds each code to whole kroner upon submission.',
  Postert: 'Posted',
  'Utg. mva': 'Out. VAT',
  'Inng. mva': 'In. VAT',

  // /regnskap/ dynamic JS strings
  'Du har ikke tilgang til å lese regnskapet for dette selskapet.':
    'You do not have permission to view the ledger for this company.',
  'Avstemt mot hovedbok': 'Reconciled with general ledger',
  'Avvik funnet': 'Discrepancy found',
  'Debet og kredit stemmer': 'Debits and credits balance',
  'Netto mva til gode': 'Net VAT refundable',
  'Netto mva å betale': 'Net VAT payable',
  'Sum debet': 'Total debit',
  'Sum kredit': 'Total credit',
  'Sum periode debet': 'Period debit total',
  'Sum periode kredit': 'Period credit total',
  'Sum inngående mva (fradrag)': 'Total input VAT (deductible)',
  'Sum ubetalt leverandører': 'Total unpaid suppliers',
  'Sum utestående kunder': 'Total outstanding customers',
  'Sum utgående mva': 'Total output VAT',
  'Tidligere regnskapsår er ikke avsluttet under Årsavslutning. Udisponert resultat fra tidligere år vises på egen linje nederst slik at IB og UB balanserer.':
    'Prior financial years have not been closed under Year-end closing. Unallocated profit/loss from prior years is shown on a separate line at the bottom so opening and closing balances reconcile.',
  'Tidligere regnskapsår er ikke avsluttet under Årsavslutning.':
    'Prior financial years have not been closed under Year-end closing.',
  'Udisponert resultat fra tidligere år vises på egen linje nederst slik at IB og UB balanserer.':
    'Unallocated profit/loss from prior years is shown on a separate line at the bottom so opening and closing balances reconcile.',
  'Utgående saldo og periodesum': 'Closing balance and period total',
  'Vi fikk ikke hentet hovedboken.': 'Could not load the general ledger.',
  'Vi fikk ikke hentet kunde- og leverandørspesifikasjonen.':
    'Could not load the customer and supplier ledger.',
  'Vi fikk ikke hentet mva-spesifikasjonen.': 'Could not load the VAT specification.',
  'Vi fikk ikke hentet perioderapporten.': 'Could not load the period report.',
  'Vi fikk ikke hentet regnskapet.': 'Could not load the financial reports.',
  'Vi fikk ikke hentet saldobalansen.': 'Could not load the trial balance.',
  Eiendel: 'Asset',
  'Inngående mva (fradrag)': 'Input VAT (deductible)',
  'Ikke rapporterbar': 'Not reportable',
  'ingen bilag': 'no vouchers',
  avsluttet: 'closed',
  'ikke avsluttet': 'not closed',
  Balansekontroll: 'Balance check',

  // =========================================================================
  // /tidligere-program/: Import from another accounting program
  // =========================================================================
  'Hent regnskapet fra et annet program | Myntos':
    'Import your books from another program | Myntos',
  'Slipp eksportfilene fra ditt forrige regnskapsprogram her: SAF-T, Kronel- eller Myntos-dump, Tripletex Årsregnskap (ZIP/CSV), SIE4, GBAT10, Excel/CSV eller bilagsarkiv. Myntos gjenkjenner formatet automatisk og viser alt før noe føres.':
    'Drop export files from your previous accounting program here: SAF-T, Kronel or Myntos dump, Tripletex Annual Accounts (ZIP/CSV), SIE4, GBAT10, Excel/CSV, or a voucher archive. Myntos detects the format automatically and shows everything before anything is posted.',
  'Programmet du kommer fra': 'Program you are moving from',
  'Velg program': 'Select program',
  '24SevenOffice / Finago': '24SevenOffice / Finago',
  'Agro Økonomi / Matrix / Centiga': 'Agro Økonomi / Matrix / Centiga',
  'DNB Regnskap': 'DNB Regnskap',
  Duett: 'Duett',
  'Fortnox / Bokio (SIE4)': 'Fortnox / Bokio (SIE4)',
  'Luca Regnskap': 'Luca Regnskap',
  QuickBooks: 'QuickBooks',
  'SpareBank 1 Regnskap': 'SpareBank 1 Regnskap',
  Systima: 'Systima',
  'Uni Economy (Unimicro)': 'Uni Economy (Unimicro)',
  'Visma Business / Global / .net / Mamut': 'Visma Business / Global / .net / Mamut',
  'Visma eAccounting (Spiris)': 'Visma eAccounting (Spiris)',
  Xero: 'Xero',
  Xledger: 'Xledger',
  'Et annet program': 'Another program',
  'Hvor langt innlesingen har kommet': 'Import progress',
  'Se over': 'Review',
  Ført: 'Posted',
  'Henter innlesing …': 'Loading import …',
  'Last opp regnskapsfilene': 'Upload accounting files',
  'Slipp eksportfiler fra det gamle programmet her':
    'Drop export files from your previous program here',
  'Dra filene hit, eller trykk for å velge. SAF-T v1.30/v1.40 (XML/ZIP), Kronel- eller Myntos-dump (ZIP), Tripletex Årsregnskap (ZIP/CSV), SIE4 (.se/.si), GBAT10, hovedbok/saldobalanse/lister (CSV/Excel), bilagsarkiv (ZIP) eller Tripletex bilagsutskrift (PDF).':
    'Drag files here, or click to select. SAF-T v1.30/v1.40 (XML/ZIP), Kronel or Myntos dump (ZIP), Tripletex Annual Accounts (ZIP/CSV), SIE4 (.se/.si), GBAT10, general ledger/trial balance/lists (CSV/Excel), voucher archive (ZIP), or Tripletex voucher printout (PDF).',
  'Gjenkjenner filformat og program …': 'Detecting file format and program …',
  'Flere valg': 'More options',
  Eksportformat: 'Export format',
  'Automatisk gjenkjenning (anbefalt)': 'Automatic detection (recommended)',
  'SAF-T Financial (XML / ZIP)': 'SAF-T Financial (XML / ZIP)',
  'Tripletex Årsregnskap (CSV / ZIP)': 'Tripletex Annual Accounts (CSV / ZIP)',
  'Nordisk SIE4 (.se / .si)': 'Nordic SIE4 (.se / .si)',
  'Norsk GBAT10': 'Norwegian GBAT10',
  'Hovedbok / bilagsjournal (Excel .xlsx)': 'General ledger / voucher journal (Excel .xlsx)',
  'Myntos oppdager formatet automatisk. Overstyr bare dersom du vil tvinge et bestemt format.':
    'Myntos detects the format automatically. Only override if you want to force a specific format.',
  'Fra og med år (valgfritt)': 'From year (optional)',
  'F.eks. 2022': 'E.g. 2022',
  'Tomt for alle år i filene. Hopper over tidligere år, for eksempel i komplett eksport fra Fiken, og henter inngående balanse fra dette året.':
    'Leave blank for all years in the files. Skips earlier years, for example in a complete export from Fiken, and takes the opening balance from this year.',
  'Til og med (valgfritt)': 'Through date (optional)',
  'Tomt for alt i filene. Har du allerede ført bilag i Myntos i år, velg dagen før det første av dem.':
    'Leave blank to import everything in the files. If you have already posted vouchers in Myntos this year, choose the day before the first one.',
  'Last opp og les filene': 'Upload and read files',
  'Støttede programmer og eksportformater (18 regnskapsprogrammer)':
    'Supported programs and export formats (18 accounting programs)',
  'SAF-T (XML/ZIP), SIE4, hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).':
    'SAF-T (XML/ZIP), SIE4, general ledger/trial balance (CSV/Excel), and voucher archive (ZIP).',
  'SAF-T (XML/ZIP), GBAT10, hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).':
    'SAF-T (XML/ZIP), GBAT10, general ledger/trial balance (CSV/Excel), and voucher archive (ZIP).',
  'SAF-T v1.30/v1.40 (ZIP/XML), hovedbok/saldobalanse (CSV/Excel), kontakt-/produktlister og bilagsarkiv (ZIP).':
    'SAF-T v1.30/v1.40 (ZIP/XML), general ledger/trial balance (CSV/Excel), contact/product lists, and voucher archive (ZIP).',
  'SAF-T (ZIP/XML fra Importsentral), hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).':
    'SAF-T (ZIP/XML from Import Centre), general ledger/trial balance (CSV/Excel), and voucher archive (ZIP).',
  'SAF-T (ZIP/XML), GBAT10, hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).':
    'SAF-T (ZIP/XML), GBAT10, general ledger/trial balance (CSV/Excel), and voucher archive (ZIP).',
  'Komplett eksport (ZIP med SAF-T og vedlegg), SAF-T per år, Excel-eksport og bilags-ZIP.':
    'Complete export (ZIP with SAF-T and attachments), annual SAF-T, Excel export, and voucher ZIP.',
  'Nordisk SIE4 (.se/.si), hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).':
    'Nordic SIE4 (.se/.si), general ledger/trial balance (CSV/Excel), and voucher archive (ZIP).',
  'SAF-T (ZIP/XML), Excel-eksport (hovedbok/saldobalanse), lister og bilagsarkiv (ZIP).':
    'SAF-T (ZIP/XML), Excel export (general ledger/trial balance), lists, and voucher archive (ZIP).',
  'SAF-T (ZIP/XML), hovedbok/saldobalanse (Excel/CSV), kontakt-/produktlister og bilags-ZIP.':
    'SAF-T (ZIP/XML), general ledger/trial balance (Excel/CSV), contact/product lists, and voucher ZIP.',
  'General Ledger og Trial Balance (CSV/Excel), kunde-/leverandør- og produktlister.':
    'General Ledger and Trial Balance (CSV/Excel), customer/supplier and product lists.',
  'SAF-T (ZIP/XML), Årsregnskap CSV-eksport (ZIP eller løse CSV-er), bilagsutskrift (PDF), GBAT10 og lister.':
    'SAF-T (ZIP/XML), Annual Accounts CSV export (ZIP or individual CSVs), voucher printout (PDF), GBAT10, and lists.',
  'SAF-T (ZIP/XML fra Importsentral), hovedbok/saldobalanse (Excel/CSV) og bilagsarkiv (ZIP).':
    'SAF-T (ZIP/XML from Import Centre), general ledger/trial balance (Excel/CSV), and voucher archive (ZIP).',
  'SAF-T (XML/ZIP), GBAT10, SIE4, hovedbok/saldobalanse (CSV/Excel) og bilagsarkiv (ZIP).':
    'SAF-T (XML/ZIP), GBAT10, SIE4, general ledger/trial balance (CSV/Excel), and voucher archive (ZIP).',
  'Komplett firmaeksport (ZIP med SAF-T og vedlegg), SAF-T per år, SIE4 (.se) og Excel/CSV.':
    'Complete company export (ZIP with SAF-T and attachments), annual SAF-T, SIE4 (.se), and Excel/CSV.',
  'Account Transactions og Trial Balance (CSV/Excel), kontakter (Contacts) og produkter (Items).':
    'Account Transactions and Trial Balance (CSV/Excel), Contacts, and Items.',
  'SAF-T (XML/ZIP), hovedbok/saldobalanse (Excel/CSV), lister og bilagsarkiv (ZIP).':
    'SAF-T (XML/ZIP), general ledger/trial balance (Excel/CSV), lists, and voucher archive (ZIP).',
  'Ingenting føres før du har sett over det. Filene ligger hos Myntos bare til regnskapet er ført eller innlesingen er forkastet, og høyst i 14 dager. Ta vare på dem selv: sammen med det gamle programmets bilagsarkiv er de dokumentasjonen for årene før Myntos.':
    'Nothing is posted until you have reviewed it. Files are stored in Myntos only until the books are posted or the import is discarded, and for at most 14 days. Keep your own copy: together with the old program\'s voucher archive, they form your statutory documentation for the years before Myntos.',
  'Gjenkjente tilleggsfiler': 'Recognised supplementary files',
  'Disse filene ble automatisk gjenkjent som bilagsarkiv, saldobalanse eller registre. Forhåndsvis først og importer det du ønsker.':
    'These files were automatically recognised as a voucher archive, trial balance, or registers. Preview first and import what you want.',
  'Disse filene ble automatisk gjenkjent som bilagsarkiv, saldobalanse, fakturaer, utgifter eller registre. Forhåndsvis først og importer det du ønsker.':
    'These files were automatically recognised as a voucher archive, trial balance, invoices, expenses, or registers. Preview first and import what you want.',
  'Dokumenter fra eksporten': 'Documents from the export',
  'Kvitteringene, fakturaene og de andre filene i eksporten fra det gamle programmet, med mappen de lå i. De ligger ikke på bilagene, fordi eksporten ikke sier hvilket bilag hvert dokument hører til, men de er tatt vare på i Myntos sammen med regnskapet.':
    'Receipts, invoices, and other files from the old program\'s export, keeping their original folder structure. They are not attached to individual vouchers because the export does not specify which voucher each file belongs to, but they are archived in Myntos alongside your books.',
  'Søk i mapper og filnavn': 'Search folders and filenames',
  'Vedlegg fra Tripletex': 'Attachments from Tripletex',
  'SAF-T-filene har ikke kvitteringene og fakturaene bak bilagene. Tripletex skriver dem ut samlet: under Bilag → Bilagsoversikt velger du perioden, huker av i kolonnen «Dato», velger «Skriv ut valgte bilag» og laster ned PDF-en. Myntos deler den opp og legger hvert bilags sider på bilaget med samme nummer, når bilagene er hentet over.':
    'SAF-T files do not include the receipts and invoices behind vouchers. Tripletex exports them together: under Vouchers → Voucher overview, select the period, tick the "Date" column, choose "Print selected vouchers", and download the PDF. Myntos splits it and attaches each voucher\'s pages to the matching voucher number once the books have been imported.',
  'Utskrift av bilag med vedlegg': 'Voucher printout with attachments',
  'Dra PDF-ene hit, eller trykk for å velge. Gjerne en for hver måned.':
    'Drag PDFs here, or click to select. Ideally one for each month.',
  'Last opp og les utskriftene': 'Upload and read printouts',
  'Sammenlign med det gamle programmet': 'Compare with the previous program',
  'Fører du i begge programmene en periode, tar du ut en ny eksportfil (SAF-T, Tripletex CSV, SIE4 eller hovedbok) for året fra det gamle og laster den opp her. Myntos sammenligner det som er ført fra 1. januar per konto, per kunde og leverandør, og mva per termin.':
    'If you run both programs in parallel for a period, export a fresh file (SAF-T, Tripletex CSV, SIE4, or general ledger) for the year from the old program and upload it here. Myntos compares everything posted from 1 January by account, by customer and supplier, and VAT by period.',
  'Ny eksportfil fra det gamle programmet (SAF-T, Tripletex CSV, SIE4 eller hovedbok)':
    'New export file from the previous program (SAF-T, Tripletex CSV, SIE4, or general ledger)',
  'Tomt for til og med det siste bilaget i filen.':
    'Leave blank to compare through the last voucher in the file.',
  'Last opp og sammenlign': 'Upload and compare',
  'Tidligere innlesinger': 'Previous imports',

  // /tidligere-program/ dynamic JS strings (both full concatenated sentences and sub-segments)
  'Alt føres samlet, og bilagene kan ikke endres etterpå. Rettelser gjøres i det gamle programmet.':
    'Everything is posted together, and vouchers cannot be modified afterwards. Make corrections in the old program.',
  'Alt føres samlet, og bilagene kan ikke endres etterpå. Rettelser gjøres i det gamle':
    'Everything is posted together, and vouchers cannot be modified afterwards. Make corrections in the old',
  'Arbeidet skjer hos Myntos, ikke i nettleseren. Du kan lukke siden eller gjøre noe annet imens: når du kommer tilbake, står resultatet her.':
    'Processing happens on Myntos servers, not in your browser. You can close the page or do something else in the meantime: the result will be here when you return.',
  'Arbeidet skjer hos Myntos, ikke i nettleseren. Du kan lukke siden imens: når du kommer tilbake, står resultatet her.':
    'Processing happens on Myntos servers, not in your browser. You can close the page in the meantime: the result will be here when you return.',
  'Arbeidet skjer hos Myntos, ikke i nettleseren. Du kan lukke siden eller gjøre noe annet':
    'Processing happens on Myntos servers, not in your browser. You can close the page or do something else',
  'Arbeidet skjer hos Myntos, ikke i nettleseren. Du kan lukke siden imens: når du kommer':
    'Processing happens on Myntos servers, not in your browser. You can close the page in the meantime: when you come',
  'imens: når du kommer tilbake, står resultatet her.':
    'in the meantime: the result will be here when you return.',
  'tilbake, står resultatet her.': 'back, the result will be here.',
  'Balanserer. Åpne Inngående balanse for å kontrollere og føre.':
    'Balances. Open Opening balance to review and post.',
  'Bare en administrator eller eier kan legge til kontoer i kontoplanen og avdelinger, og dermed føre dette.':
    'Only an administrator or owner can add accounts to the chart of accounts and departments, and thereby post this import.',
  'Bilagene er hentet fra før, så bare dokumentene tas vare på. Det som tas vare på, kan ikke slettes: bokføringsloven krever at dokumentasjonen oppbevares i fem år etter regnskapsåret.':
    'The vouchers have already been imported, so only the documents will be archived. Archived documents cannot be deleted: the Norwegian Bookkeeping Act requires documentation to be retained for five years after the financial year.',
  'Bilagene er hentet fra før, så bare dokumentene tas vare på. Det som tas vare på, kan':
    'The vouchers have already been imported, so only the documents will be archived. What is archived cannot',
  'Bilagene står i journalen «Bilag fra tidligere regnskapsprogram». De vises under Bilag, ikke under Bokfør, og teller i saldoene, mva-meldingen og årsoppgjøret.':
    'The vouchers are stored in the "Vouchers from previous accounting program" journal. They appear under Vouchers, not under Post, and are included in balances, VAT returns, and year-end closing.',
  'Bilagene står i journalen «Bilag fra tidligere regnskapsprogram». De vises under Bilag,':
    'The vouchers are stored in the "Vouchers from previous accounting program" journal. They appear under Vouchers,',
  'ikke under Bokfør, og teller i saldoene, mva-meldingen og årsoppgjøret.':
    'not under Post, and are included in balances, VAT returns, and year-end closing.',
  'Dette blir ført': 'What will be posted',
  'Dette legges i bilagsarkivet': 'What will be added to the voucher archive',
  'Dokumentene fra eksporten': 'Documents from the export',
  'Dokumentene i eksporten': 'Documents in the export',
  'Dokumentene legges ikke på bilagene, fordi eksporten ikke sier hvilket bilag hvert av dem hører til. De tas vare på med mappen de lå i, og du finner dem under «Dokumenter fra eksporten» på denne siden.':
    'The documents are not attached to individual vouchers because the export does not say which voucher each belongs to. They are archived with their original folders under "Documents from the export" on this page.',
  'Dokumentene legges ikke på bilagene, fordi eksporten ikke sier hvilket bilag hvert av dem':
    'The documents are not attached to individual vouchers because the export does not specify which voucher each',
  'hører til. De tas vare på med mappen de lå i, og du finner dem under «Dokumenter fra':
    'belongs to. They are archived with their original folders under "Documents from',
  'eksporten» på denne siden.': 'the export" on this page.',
  'Du finner dem under Bilag, der «Bare bilag med dokument» viser dem alene: trykk på et bilagsnummer for å se linjene og dokumentet. Har du flere måneder, laster du opp neste utskrift over.':
    'You can find them under Vouchers, where "Only vouchers with documents" filters to them: click a voucher number to view its lines and document. If you have more months, upload the next printout above.',
  'Du finner dem under Bilag, der «Bare bilag med dokument» viser dem alene: trykk på et':
    'You can find them under Vouchers, where "Only vouchers with documents" filters to them: click a',
  'bilagsnummer for å se linjene og dokumentet. Har du flere måneder, laster du opp neste':
    'voucher number to view its lines and document. If you have more months, upload the next',
  'utskrift over.': 'printout above.',
  'Filene er slettet etter 14 dager. Forkast og last dem opp på nytt.':
    'The files were deleted after 14 days. Discard and upload them again.',
  'Utskriftene er slettet etter 14 dager. Forkast og last dem opp på nytt.':
    'The printouts were deleted after 14 days. Discard and upload them again.',
  'Filen kunne ikke leses.': 'The file could not be read.',
  'Filene kunne ikke leses': 'Could not read the files',
  'Utskriftene kunne ikke leses': 'Could not read the printouts',
  'Forhåndsvis linjer': 'Preview lines',
  'Forhåndsviser …': 'Previewing …',
  'Grunnlag i Myntos': 'Basis in Myntos',
  'Grunnlag i filen': 'Basis in file',
  'Handlingen feilet.': 'Action failed.',
  'Hva som ble sammenlignet': 'What was compared',
  'Hvert bilag blir en PDF med Tripletex-siden først og vedleggene etter, slik Tripletex skrev dem ut. Det som legges i bilagsarkivet, kan ikke tas ut igjen: bokføringsloven krever at dokumentasjonen oppbevares i fem år etter regnskapsåret.':
    'Each voucher becomes a PDF with the Tripletex cover page first followed by its attachments, as Tripletex printed them. Files placed in the voucher archive cannot be removed: the Norwegian Bookkeeping Act requires retention for five years after the financial year.',
  'Hvert bilag blir en PDF med Tripletex-siden først og vedleggene etter, slik Tripletex':
    'Each voucher becomes a PDF with the Tripletex cover page first followed by its attachments, as Tripletex',
  'skrev dem ut. Det som legges i bilagsarkivet, kan ikke tas ut igjen: bokføringsloven':
    'printed them. Files placed in the voucher archive cannot be removed: the Norwegian Bookkeeping Act',
  'krever at dokumentasjonen oppbevares i fem år etter regnskapsåret.':
    'requires documentation to be retained for five years after the financial year.',
  'I Myntos': 'In Myntos',
  'I filen': 'In file',
  'Ikke alle dokumentene ble tatt vare på.': 'Not all documents could be archived.',
  'Ikke ferdig': 'Not finished',
  'Importer kontakter': 'Import contacts',
  'Importer og koble vedlegg': 'Import and attach documents',
  'Importer produkter': 'Import products',
  'Importerer …': 'Importing …',
  'Ingen dokumenter passer søket.': 'No documents match your search.',
  'Ingenting er ført. Rett det meldingen sier, og last opp på nytt over.':
    'Nothing was posted. Fix what the message indicates and upload again above.',
  'Ingenting nytt å føre': 'Nothing new to post',
  'Inn og ut av banken': 'In and out of the bank',
  'Kryss av minst en termin.': 'Select at least one VAT period.',
  'Kryss av terminene som ble levert fra det gamle programmet. Da står de ikke som forsinket, og Myntos sender ikke en ny melding for dem: en ny melding for en termin erstatter den forrige hos Skatteetaten. Terminene der filene har det gamle programmets mva-oppgjør er krysset av.':
    'Tick the VAT periods already submitted from the old program. They will not show as overdue and Myntos will not submit a duplicate return: a new return for a period replaces the previous one at Skatteetaten. Periods containing a VAT settlement in the imported files are pre-ticked.',
  'Kryss av terminene som ble levert fra det gamle programmet. Da står de ikke som':
    'Tick the VAT periods already submitted from the old program. They will not show as',
  'Laster opp …': 'Uploading …',
  'Lastet opp. Myntos leser filene nå.': 'Uploaded. Myntos is reading the files now.',
  'Lastet opp. Myntos leser utskriftene nå.': 'Uploaded. Myntos is reading the printouts now.',
  'Legges til i Myntos': 'Will be added to Myntos',
  'Merk som levert fra det gamle programmet': 'Mark as submitted from previous program',
  'Mva i Myntos': 'VAT in Myntos',
  'Mva i filen': 'VAT in file',
  'Mva per termin': 'VAT by period',
  'Mva-meldingene det gamle programmet leverte': 'VAT returns submitted from the old program',
  'Myntos fører regnskapet': 'Myntos is posting the books',
  'Myntos legger dokumentene i bilagsarkivet':
    'Myntos is adding documents to the voucher archive',
  'Myntos leser filene': 'Myntos is reading the files',
  'Myntos leser utskriftene': 'Myntos is reading the printouts',
  'Myntos tar vare på dokumentene': 'Myntos is archiving the documents',
  Måneder: 'Months',
  'Nytt år i Myntos': 'New year in Myntos',
  'Regnskapet er hentet': 'Books imported',
  'Regnskapet har ingen inngående balanse ennå. Den føres fra filen for det første året du laster opp.':
    'The books have no opening balance yet. It will be posted from the file for the first year you upload.',
  'Sammenligner …': 'Comparing …',
  'Se bilagene': 'View vouchers',
  'Se bilagene med dokument': 'View vouchers with documents',
  'Standard partstype': 'Default party type',
  'Standard: Kunder': 'Default: Customers',
  'Standard: Leverandører': 'Default: Suppliers',
  'Søk i listen': 'Search list',
  'Ta vare på resten av dokumentene': 'Archive remaining documents',
  'Ukjent feil.': 'Unknown error.',
  'Vedleggene er lagt i bilagsarkivet': 'Attachments added to voucher archive',
  'Velg en ny eksportfil fra det gamle programmet.':
    'Choose a new export file from your previous program.',
  'Velg regnskapsfilene fra det gamle programmet først.':
    'Choose the accounting files from your previous program first.',
  'Velg utskriften fra Tripletex først.': 'Choose the printout from Tripletex first.',
  'Venter …': 'Waiting …',
  'Vi fikk ikke forkastet innlesingen.': 'Could not discard the import.',
  'Vi fikk ikke forkastet utskriftene.': 'Could not discard the printouts.',
  'Vi fikk ikke lagt vedleggene i bilagsarkivet.':
    'Could not add attachments to the voucher archive.',
  'Vi fikk ikke lastet opp filene.': 'Could not upload the files.',
  'Vi fikk ikke lastet opp utskriftene.': 'Could not upload the printouts.',
  'Vi fikk ikke merket terminene.': 'Could not mark the periods.',
  'Vi fikk ikke sammenlignet.': 'Could not run the comparison.',
  'Vi fikk ikke startet føringen.': 'Could not start posting.',
  'Åpne Inngående balanse': 'Open Opening balance',
  'Øverst i eksporten': 'Root of export',
  'å betale': 'payable',
  'til gode': 'refundable',
  '(ikke i Myntos)': '(not in Myntos)',
  Forkast: 'Discard',
  Forskjell: 'Difference',
  Regnskap: 'Accounting',
  'Tripletex-vedlegg': 'Tripletex attachments',
  Bilagsarkiv: 'Voucher archive',
  'Kunder / leverandører': 'Customers / suppliers',
  'Bank (camt.053)': 'Bank (camt.053)',
  'EHF-faktura': 'EHF invoice',
  'Ikke gjenkjent': 'Unrecognised',
  'låst med passord': 'password-protected',
  'større enn 100 MB': 'larger than 100 MB',
  'over det Myntos tar fra en eksport': 'above the limit Myntos archives from a single export',
  'kunne ikke pakkes ut': 'could not be extracted',
  'bilag får vedleggene sine': 'vouchers will receive their attachments',
  'bilag har dokumentet fra før': 'vouchers already have the document',
  'bilag har ingen vedlegg': 'vouchers have no attachments',
  'bilag finnes ikke i Myntos': 'vouchers do not exist in Myntos',
  'bilag er for store': 'vouchers are too large',
  'dokumenter tas vare på': 'documents will be archived',
  'fil tas ikke vare på': 'file will not be archived',
  'filer tas ikke vare på': 'files will not be archived',
  'kontoer legges til i kontoplanen': 'accounts will be added to the chart of accounts',
  'kunder og leverandører legges til': 'customers and suppliers will be added',
  'avdelinger og produkter legges til': 'departments and products will be added',
  'ikke noe mva-oppgjør i filene': 'no VAT settlement in files',
  'termin er merket': 'period is marked',
  'terminer er merket': 'periods are marked',
  'annet program. Du ser dem under Mva-melding, der merkingen også kan angres.':
    'another program. You can view them under VAT return, where this can also be undone.',
  'dermed føre dette.': 'thereby post this.',
  'ikke slettes: bokføringsloven krever at dokumentasjonen oppbevares i fem år etter':
    'be deleted: the Norwegian Bookkeeping Act requires retention for five years after',
  'programmets mva-oppgjør er krysset av.': 'program\'s VAT settlement are ticked.',
  'regnskapsåret.': 'the financial year.',
  'årene under Årsavslutning, eldste først.': 'the years under Year-end closing, oldest first.',

  // /tidligere-program/: Portable regnskapsdump (Kronel & Myntos)
  'Myntos (regnskapsdump)': 'Myntos (accounting dump)',
  'Kronel regnskapsdump (ZIP)': 'Kronel accounting dump (ZIP)',
  'Myntos regnskapsdump (ZIP)': 'Myntos accounting dump (ZIP)',
  'Støttede programmer og eksportformater (20 regnskapsprogrammer)':
    'Supported programs and export formats (20 accounting programs)',
  'Regnskapsdump (ZIP med PDF-er, bilder, fakturaer og regnskapsdata) eller SAF-T (ZIP/XML).':
    'Accounting dump (ZIP with PDFs, images, invoices, and ledger data) or SAF-T (ZIP/XML).',
  'Myntos regnskapsdump (ZIP med PDF-er, bilder, fakturaer, produkter og regnskapsdata).':
    'Myntos accounting dump (ZIP with PDFs, images, invoices, products, and ledger data).',
  'bilagsvedlegg legges rett på bilagene': 'voucher attachments will be bound directly onto vouchers',
  'produkter i dumpen': 'products in the dump',
  'PDF-er og kvitteringsbilder': 'PDFs and receipt images',
  'Kobles automatisk til hvert bilag': 'Automatically attached to each voucher',
  Produktregister: 'Product register',
  'Nye produkter legges til automatisk': 'New products are added automatically',
  'Bilagsvedleggene (PDF og bilder) kobles automatisk rett på hvert bilag i bilagsarkivet. Øvrige dokumenter som fakturaer, rapporter og vedlegg tas vare på under «Dokumenter fra eksporten» på denne siden.':
    'Voucher attachments (PDFs and images) are automatically bound directly onto each voucher in the voucher archive. Other documents such as invoices, reports, and files are preserved under "Documents from the export" on this page.',

  // /tidligere-program/: Plain-language spreadsheet import (sales invoices & expenses)
  'Importer salgsfakturaer eller utgifter fra Excel / CSV':
    'Import sales invoices or expenses from Excel / CSV',
  'Har du ført fakturaer eller utgifter i Excel, Google Regneark eller et annet system? Last opp filen uten debet og kredit, forhåndsvis beløp og mva, og importer rett inn i Myntos.':
    'Have you tracked invoices or expenses in Excel, Google Sheets, or another system? Upload the file without debits or credits, preview amounts and VAT, and import directly into Myntos.',
  'Velg hva du vil importere': 'Choose what to import',
  Salgsfakturaer: 'Sales invoices',
  'Utgifter / leverandørfakturaer': 'Expenses / supplier bills',
  'Last ned mal for salgsfakturaer (.csv)': 'Download sales invoice template (.csv)',
  'Last ned mal for utgifter (.csv)': 'Download expense template (.csv)',
  'Velg Excel- eller CSV-fil (.xlsx, .csv)': 'Choose Excel or CSV file (.xlsx, .csv)',
  'Støtter kolonner som Fakturanr, Kunde, Orgnr, Fakturadato, Forfallsdato, Beskrivelse, Antall, Enhetspris eller Beløp inkl. mva, MVA og Betalt_dato. Rader med samme fakturanr samles på samme faktura.':
    'Supports columns such as Invoice no, Customer, Org no, Invoice date, Due date, Description, Quantity, Unit price or Amount incl. VAT, VAT, and Paid date. Rows with the same invoice number are grouped onto one invoice.',
  'Støtter kolonner som Dato, Forfallsdato, Fakturanr, Leverandør, Kategori (eller kontonr), Beskrivelse, Beløp, MVA og Status (betalt/ubetalt).':
    'Supports columns such as Date, Due date, Invoice no, Supplier, Category (or account no), Description, Amount, VAT, and Status (paid/unpaid).',
  'Hvordan skal fakturaene importeres?': 'How should the invoices be imported?',
  'Opprett som utkast (anbefalt)': 'Create as drafts (recommended)',
  'Utsted og bokfør direkte': 'Issue and post directly',
  'Opprett nye kunder automatisk i kontaktregisteret':
    'Automatically create new customers in the contact register',
  'Registrer innbetaling for rader med betalingsdato':
    'Record payment for rows with a payment date',
  'Standard status når Status-kolonnen er tom': 'Default status when the Status column is blank',
  'Allerede betalt (bank)': 'Already paid (bank)',
  'Ubetalt leverandørfaktura (2400)': 'Unpaid supplier bill (2400)',
  'Standard kategori hvis kolonnen mangler': 'Default category if column is missing',
  'Annen driftskostnad (7790)': 'Other operating expense (7790)',
  'Programvare og IT-tjenester (6810)': 'Software and IT services (6810)',
  'Kontorrekvisita (6800)': 'Office supplies (6800)',
  'Husleie (6300)': 'Rent (6300)',
  'Telefon og internett (6900)': 'Phone and internet (6900)',
  'Reisekostnad (7140)': 'Travel expense (7140)',
  'Markedsføring (7320)': 'Marketing (7320)',
  'Regnskap, revisor og konsulent (6700)': 'Accounting, audit, and consulting (6700)',
  'Varekjøp (4000)': 'Cost of goods (4000)',
  'Inventar og utstyr (6500)': 'Equipment and fixtures (6500)',
  'Opprett nye leverandører automatisk i kontaktregisteret':
    'Automatically create new suppliers in the contact register',
  Utgifter: 'Expenses',
  'Importer salgsfakturaer': 'Import sales invoices',
  'Importer utgifter': 'Import expenses',
  'Åpne i tabellvisning': 'Open in table view',
  'Åpne Faktura': 'Open Invoices',
  'Åpne Betalinger': 'Open Payments',
  'Åpne Leverandørfakturaer': 'Open Supplier Bills',
  'Velg en Excel- eller CSV-fil først.': 'Choose an Excel or CSV file first.',
  'Kunne ikke lese regnearket.': 'Could not read the spreadsheet.',
  'Kunne ikke laste ned malen.': 'Could not download the template.',
  'Ny kunde': 'New customer',
  'Utstedt og betalt': 'Issued and paid',
  'Utkast opprettet': 'Draft created',
  Klar: 'Ready',
  'Ubetalt (2400)': 'Unpaid (2400)',
  Bokført: 'Booked',
  'Registrert (2400)': 'Registered (2400)',
  Ref: 'Ref',
  Rad: 'Row',
  'MVA-kode': 'VAT code',
  Feil: 'Error',
  'Mva-melding (XML) fra Altinn / Skatteetaten. Importeres under Mva-melding.':
    'VAT return (XML) from Altinn / Skatteetaten. Import under VAT return.',
  'Avstemmingsrapport for a-melding (A07). Importeres under A-melding.':
    'A-melding reconciliation report (A07). Import under A-melding.',
  'A-melding (A07)': 'A-melding (A07)',

  // --- /kontantstrom/ placeholder & bulk Excel import ---
  'Hva gjaldt betalingen?': 'What was the payment for?',
  'Hva gjaldt utgiften?': 'What was the expense for?',
  'Hva gjaldt inntekten?': 'What was the income for?',
  'Importer fra Excel': 'Import from Excel',
  'Importer mange fra Excel': 'Bulk import from Excel',
  'Importer betalinger fra Excel': 'Import payments from Excel',
  'Last ned Excel-malen, fyll inn både inn- og utbetalinger (bank, kredittkort eller kontant), og last den opp under. Etter opplasting kan du forhåndsvise og tilpasse hver enkelt rad før du bokfører. Ikke endre kolonneoverskriftene i rad 3, ellers kan importen feile.':
    'Download the Excel template, fill in both incoming and outgoing payments (bank, credit card, or cash), and upload it below. After uploading, you can preview and adjust each row before posting. Do not adjust the column headers in row 3, otherwise the import will fail.',
  'Last ned Excel-malen, fyll inn både inn- og utbetalinger, og last den opp under. Ikke endre kolonneoverskriftene i rad 3, ellers kan importen feile.':
    'Download the Excel template, fill in both incoming and outgoing payments, and upload it below. Do not adjust the column headers in row 3, otherwise the import will fail.',
  'Last ned importmal (.xlsx)': 'Download Import Template (.xlsx)',
  'Laster ned mal …': 'Downloading template …',
  'Kunne ikke laste ned importmalen.': 'Could not download the import template.',
  'Velg eller dra Excel- eller CSV-fil hit': 'Choose or drag an Excel or CSV file here',
  'Støtter .xlsx og .csv (maks 5 MB, inntil 500 rader per opplasting).':
    'Supports .xlsx and .csv (max 5 MB, up to 500 rows per upload).',
  'Opprett nye motparter automatisk i kontaktregisteret':
    'Automatically create new counterparties in the contact register',
  'Støttede kolonner og tips': 'Supported columns and tips',
  'Malen inneholder kolonnene Dato, Retning (Inn/Ut), Kategori, Beskrivelse, Beløp inkl. mva, MVA-kode, MVA-beløp (valgfritt), Motpart og Betalt via (Bankkonto, Kredittkort eller Kontant), samt egne faner med selskapets aktive kategorier og mva-koder. La MVA-beløp stå tomt for automatisk beregning, eller oppgi faktisk mva fra fakturaen (ved delvis mva, øresavrunding eller avgiftsfrie fradrag), så deler Myntos bilaget automatisk. Kjøp betalt med Kredittkort føres mot konto 2385, og selve kortregningen gjøres opp med kategorien «Betaling av kredittkort» fra Bankkonto. Slett eksempelradene før du laster opp.':
    'The template includes the columns Date, Direction (In/Out), Category, Description, Amount incl. VAT, VAT code, VAT amount (optional), Counterparty, and Payment method (Bank, Credit card, or Cash), plus reference sheets with your company’s active categories and VAT codes. Leave VAT amount blank for automatic calculation, or enter the exact VAT from the invoice (for mixed VAT, invoice rounding, or VAT-free deductions) and Myntos splits the voucher automatically. Purchases paid by Credit card are posted to account 2385, and paying the card bill uses the category "Credit card bill payment" from Bank. Delete or overwrite the example rows before uploading.',
  'Malen inneholder kolonnene Dato, Retning (Inn/Ut), Kategori, Beskrivelse, Beløp inkl. mva, MVA-kode, MVA-beløp (valgfritt), Motpart og Betalt via (Bankkonto, Kredittkort eller Kontant), samt egne faner med selskapets aktive kategorier og mva-koder. La MVA-beløp stå tomt for automatisk beregning, eller oppgi faktisk mva ved delvis mva (for eksempel på mobilregninger), så deler Myntos bilaget automatisk. Kjøp betalt med Kredittkort føres mot konto 2385, og selve kortregningen gjøres opp med kategorien «Betaling av kredittkort» fra Bankkonto. Slett eksempelradene før du laster opp.':
    'The template includes the columns Date, Direction (In/Out), Category, Description, Amount incl. VAT, VAT code, VAT amount (optional), Counterparty, and Payment method (Bank, Credit card, or Cash), plus reference sheets with your company’s active categories and VAT codes. Leave VAT amount blank for automatic calculation, or enter the exact VAT on a mixed-VAT bill (such as a mobile phone bill) and Myntos splits the voucher automatically. Purchases paid by Credit card are posted to account 2385, and paying the card bill uses the category "Credit card bill payment" from Bank. Delete or overwrite the example rows before uploading.',
  'Malen inneholder kolonnene Dato, Retning (Inn/Ut), Kategori, Beskrivelse, Beløp inkl. mva, MVA-kode, Motpart og Betalt via (Bankkonto/Kontant), samt egne faner med selskapets aktive kategorier og mva-koder. Slett eksempelradene før du laster opp.':
    'The template includes the columns Date, Direction (In/Out), Category, Description, Amount incl. VAT, VAT code, Counterparty, and Payment method (Bank/Cash), plus reference sheets with your company’s active categories and VAT codes. Delete or overwrite the example rows before uploading.',
  'Kontrollerer filen …': 'Checking file …',
  'Kontrollerer endringene …': 'Checking changes …',
  'Kunne ikke kontrollere endringene.': 'Could not validate the changes.',
  'Kunne ikke bokføre betalingene.': 'Could not post the payments.',
  'Bokfører betalingene …': 'Posting payments …',
  'Velg ny fil': 'Choose another file',
  'Importer en fil til': 'Import another file',
  'Filtrer rader': 'Filter rows',
  'Velg eller fjern alle rader': 'Select or deselect all rows',
  'Velg kategori': 'Choose category',
  'MVA-beløp (valgfritt)': 'VAT amount (optional)',
  'Beregnes automatisk': 'Calculated automatically',
  'La feltet stå tomt for automatisk mva, eller oppgi faktisk mva fra fakturaen (ved delvis mva, øresavrunding eller avgiftsfritt fradrag).':
    'Leave blank for automatic VAT, or enter the exact VAT from the invoice (for mixed VAT, invoice rounding, or a VAT-free deduction).',
  'La feltet stå tomt for full mva, eller oppgi faktisk mva (f.eks. på mobilregning).':
    'Leave blank for full VAT, or enter the exact VAT (e.g. on a mobile phone bill).',
  'Annet mva-beløp på fakturaen?': 'Different VAT amount on this bill?',
  'Internt notat (valgfritt)': 'Internal note (optional)',
  'Ekstra kontekst til regnskapet, analyse og KI-revisor (for eksempel deltakere, formål eller biltype).':
    'Extra context for your books, analysis, and AI reviewer (for example attendees, purpose, or vehicle type).',
  'Lagres kun internt på bilaget og hjelper analyse og KI-revisor senere.':
    'Saved internally on the voucher only, to help analysis and AI reviewer later.',
  'Delvis mva på fakturaen?': 'Partial VAT on this bill?',
  'Faktisk mva-beløp (valgfritt)': 'Exact VAT amount (optional)',
  'La feltet stå tomt for automatisk mva. Oppgi mva-beløpet fra fakturaen ved delvis mva (for eksempel mobilregninger), øresavrunding eller avgiftsfrie fradrag, så deler Myntos bilaget automatisk i mva-pliktig og avgiftsfri del.':
    'Leave blank for automatic VAT. Enter the exact VAT printed on the invoice for mixed-VAT bills (such as mobile phone bills), invoice rounding, or VAT-free deductions, and Myntos automatically splits the voucher into taxable and VAT-free lines.',
  'La feltet stå tomt for full mva. Oppgi mva-beløpet fra fakturaen (for eksempel på mobilregninger) hvis bare deler av beløpet har mva, så deler Myntos bilaget automatisk i mva-pliktig og avgiftsfri del.':
    'Leave blank for full VAT. Enter the exact VAT printed on the invoice (for example on mobile phone bills) when only part of the bill carries VAT, and Myntos automatically splits the voucher into taxable and VAT-free lines.',
  'Delvis mva': 'Partial VAT',
  Avrunding: 'Rounding',
  'Høy mva': 'High VAT',
  'Sjekk mva': 'Check VAT',
  'Omvendt mva (0 kr netto)': 'Reverse-charge VAT (net 0)',
  'Omvendt (0 netto)': 'Reverse charge (net 0)',
  'Omvendt (uten fradrag)': 'Reverse charge (no deduction)',
  'delvis mva, splittes automatisk i to linjer':
    'partial VAT, automatically split into two lines',
  'øresavrunding, justeres automatisk uten mva':
    'invoice rounding, automatically adjusted VAT-free',
  'høy mva: overstiger vanlig sats for beløpet, avgiftsfritt fradrag føres på egen linje. Sjekk mot fakturaen':
    'high VAT: exceeds the standard rate for the total; a VAT-free deduction is posted on a separate line. Verify against the invoice',
  'Hoppes over': 'Skipped',
  Tilpass: 'Adjust',
  'Kontroller endringer': 'Check changes',
  'Forrige rad': 'Previous row',
  'Neste rad': 'Next row',
  Kredittkort: 'Credit card',
  'Kredittkort (2385)': 'Credit card (2385)',
  Kredittkortgjeld: 'Credit card balance',
  'Betal kredittkortregning': 'Pay credit card bill',
  'Betaling av kredittkortregning': 'Credit card bill payment',
  Klare: 'Ready',
  'Bokfør betalinger': 'Post payments',
  'Ny motpart': 'New counterparty',
  'Mulig duplikat': 'Possible duplicate',
  'klar for bokføring': 'ready to post',
  'mulig duplikat av allerede bokført betaling': 'possible duplicate of an already-posted payment',
  'Ingen rader i dette filteret.': 'No rows match this filter.',
  'Bokførte betalinger kan ikke slettes (bokføringsloven), bare reverseres eller rettes i registeret under.':
    'Posted payments cannot be deleted (bokføringsloven), only reversed or corrected in the register below.',
  'Polisenummer, avtaleperiode eller beregningsgrunnlag':
    'Policy number, contract period, or calculation basis',
  'Motpart (valgfritt)': 'Counterparty (optional)',

  // --- Additional bookkeeping dynamic strings & lib helpers ---
  'Aktivert.': 'Enabled.',
  Privatuttak: 'Private drawings',
  '(reversert:': '(reversed:',
  'Regnskapsmessige og skattemessige verdier stemmer overens. Skattemessig saldo bygger på årets forslag (ikke ført ennå).':
    "Accounting and tax values match. Tax declining-balance is based on this year's proposal (not yet posted).",
  'KI er ikke brukt på denne føringen. Er KI slått av for selskapet, kan du slå det på igjen under KI, eller fylle ut feltene selv.':
    'AI was not used on this entry. If AI is turned off for the company, you can re-enable it under AI, or fill in the fields manually.',
  'Ingenting å legge i bilagsarkivet': 'Nothing to add to the voucher archive',
  'Eksport av firma og regnskapsdata (.zip)': 'Export of company and accounting data (.zip)',
  'SAF-T (XML/ZIP), SIE4 (.se/.si), GBAT10, hovedbok/saldobalanse (CSV/Excel), lister og bilags-ZIP.':
    'SAF-T (XML/ZIP), SIE4 (.se/.si), GBAT10, general ledger/trial balance (CSV/Excel), lists, and voucher ZIP.',
  'det gamle programmet': 'your previous program',

  // --- /kontantstrom/ Cash-flow category helper notes (backend/src/myntos/domain/ledger/cashflow/) ---
  'Vanlig avgiftspliktig salg av varer og tjenester.':
    'Standard taxable sales of goods and services.',
  'Næringsmidler, og vann og avløp fra 1. juli 2025.':
    'Foodstuffs, and water and sewage services from 1 July 2025.',
  'Persontransport, overnatting, kino, museer og idrettsarrangement.':
    'Passenger transport, accommodation, cinemas, museums, and sporting events.',
  'Omsetning utenfor merverdiavgiftsloven, for eksempel helsetjenester og undervisning. Er du ikke mva-registrert, er det denne du skal bruke.':
    'Turnover outside the Norwegian VAT Act, such as healthcare services and education. If you are not VAT-registered, use this category.',
  'Avgiftsfri utførsel av varer og tjenester. Skal rapporteres i mva-meldingen.':
    'Zero-rated export of goods and services. Must be reported in the VAT return.',
  'Salg av utstyr du har aktivert. Beløpet føres mot samme balansekonto (1250), så saldoen du avskriver går ned. Er salgssummen større enn det som står igjen på driftsmidlet, er differansen en gevinst som skal inntektsføres ved årsoppgjøret.':
    'Sale of capitalised equipment. The amount is posted to the same balance sheet account (1250), reducing the depreciable balance. If the sale price exceeds the remaining book value, the difference is a gain recognised at year-end.',
  'Tilskudd, refusjoner og annet som ikke er ordinært salg. Sjekk mva-koden selv.':
    'Grants, refunds, and other items that are not ordinary sales. Verify the VAT code yourself.',
  'Finansielle tjenester er unntatt merverdiavgift.':
    'Financial services are exempt from VAT.',
  'Differansen når betalingen i kroner ble mindre enn fakturaen i utenlandsk valuta tilsa, fordi kursen endret seg. Dette er en finansinntekt og ikke et salg, så det skal ikke inn i mva-meldingen.':
    'The difference when the NOK payment was lower than the foreign-currency invoice due to exchange rate changes. This is financial income rather than a sale and does not go into the VAT return.',
  'Utbetaling fra Skatteetaten når inngående mva var større enn utgående. Dette er ikke inntekt: meldingen er alt ført, og dette gjør bare opp den.':
    'Payout from Skatteetaten when input VAT exceeded output VAT. This is not income: the return is already posted, and this settles the balance.',
  'Lånte penger inn på konto. Dette er ikke inntekt og skattlegges ikke: beløpet står som gjeld til det er nedbetalt. Avdragene føres som «Avdrag på lån».':
    'Borrowed funds received into your account. This is not income and is not taxed: the amount remains a liability until repaid. Repayments are recorded as "Loan principal repayment".',
  'Egne penger inn i virksomheten. Dette er ikke inntekt og skattlegges ikke.':
    'Your own funds contributed to the business. This is not income and is not taxed.',
  'Varer for videresalg eller innsatsvarer i produksjonen.':
    'Goods for resale or raw materials used in production.',
  'Merverdiavgift du betalte da varene kom inn i landet, på regningen fra speditøren eller Tolletaten. Hele beløpet er avgift og føres til fradrag. Selve varene betalte du til selgeren, og de føres for seg. Er det mat og drikke, velg kode 15.':
    'VAT paid when goods entered Norway, billed by the freight forwarder or Norwegian Customs. The entire amount is VAT and is deducted in full. The goods themselves were paid to the seller and are recorded separately. For food and drink, select code 15.',
  'Kjøpte tjenester fra andre næringsdrivende.':
    'Services purchased from other businesses.',
  'Utbetalt lønn. Husk at forskuddstrekk og arbeidsgiveravgift føres og innrapporteres for seg (a-melding).':
    'Salaries paid out. Remember that withholding tax and employer NIC (AGA) are posted and reported separately (A-melding).',
  'Kostnadsført lønn direkte ved utbetaling (når lønn ikke kjøres i Lønn-modulen). Har du kjørt lønn i Myntos, bruk «Utbetalt skyldig nettolønn» så gjelden på 2930 gjøres opp uten å kostnadsføre lønnen på nytt.':
    'Salary expensed directly on payout (when payroll is not run in the Payroll module). If you ran payroll in Myntos, use "Net salary liability payment" to settle account 2930 without expensing salary again.',
  'Utbetaling av nettolønn fra bankkonto etter en bokført lønnskjøring. Lønnskostnaden er allerede ført i lønnskjøringen, så dette gjør bare opp gjelden på 2930.':
    'Bank payout of net salary after a posted payroll run. The salary expense was already booked in the payroll run, so this only settles the liability on account 2930.',
  'Innbetalt arbeidsgiveravgift.': "Employer's NIC (AGA) paid.",
  'Kostnadsført arbeidsgiveravgift direkte ved betaling (når lønn ikke kjøres i Lønn-modulen). Har du kjørt lønn i Myntos, bruk «Innbetalt skyldig arbeidsgiveravgift» så gjelden på 2770 gjøres opp.':
    "Employer's NIC (AGA) expensed directly on payment (when payroll is not run in the Payroll module). If you ran payroll in Myntos, use \"Employer's NIC (AGA) liability payment\" to settle the balance on account 2770.",
  'Innbetaling av arbeidsgiveravgift til Skatteetaten når avgiften allerede er beregnet i en lønnskjøring eller hentet inn fra tidligere regnskap. Gjør opp gjelden på 2770 uten å kostnadsføre den på nytt.':
    "Payment of employer's NIC (AGA) to Skatteetaten when it was already accrued in a payroll run or brought in from previous books. Settles the liability on account 2770 without expensing it again.",
  'Standardvalget forutsetter at utleier er frivillig registrert for mva. Står det ingen mva på fakturaen, velg «ingen mva».':
    'The default assumes the landlord is voluntarily registered for VAT. If no VAT appears on the invoice, choose "no VAT".',
  'Utleie av fast eiendom er som hovedregel unntatt fra mva (mval. § 3-11), så standardvalget er uten mva. Står det 25 % mva på fakturaen fra en frivillig registrert utleier, velg kode 1 (25 % fradrag).':
    'Property rental is generally VAT-exempt (VAT Act § 3-11), so the default is no VAT. If the invoice shows 25% VAT from a voluntarily registered landlord, choose code 1 (25% deduction).',
  'Strøm til næringslokaler.': 'Electricity for business premises.',
  'Kjøp under beløpsgrensen, eller med kortere levetid enn tre år. Større og varige anskaffelser skal aktiveres og avskrives i stedet.':
    'Purchases below the capitalisation threshold, or with a useful life under three years. Larger, longer-lived assets must be capitalised and depreciated instead.',
  'Kjøp fra 30 000 kroner som skal vare i tre år eller mer: maskiner, utstyr, inventar. Føres ikke som kostnad nå, men aktiveres og avskrives (skatteloven § 14-40). Registrer driftsmidlet under Anlegg; avskrivningen føres derfra.':
    'Purchases of NOK 30,000 or more expected to last three years or longer: machinery, equipment, fixtures. Not expensed now, but capitalised and depreciated (Norwegian Tax Act § 14-40). Register the asset under Fixed assets; depreciation is posted from there.',
  'Rekvisita og forbruksmateriell til kontoret.': 'Office supplies and consumables.',
  'Abonnementer og programvare. Utenlandske leverandører fakturerer ofte uten norsk mva, og da gjelder omvendt avgiftsplikt.':
    'Subscriptions and software. Foreign suppliers often invoice without Norwegian VAT, in which case reverse charge applies.',
  'Husk at privat bruk skal fordelsbeskattes.':
    'Remember that private use is subject to benefit-in-kind taxation.',
  'Standardvalget er uten fradrag, fordi personbil ikke gir fradragsrett. For varebil klasse 2 og lastebil kan du velge inngående mva.':
    'The default has no VAT deduction because passenger cars are not deductible. For class 2 vans and lorries, you can select input VAT.',
  'Satsene varierer: persontransport og overnatting har 12 %, servering 25 %, utenlandsreiser ingen norsk mva. Velg koden selv.':
    'Rates vary: passenger transport and accommodation carry 12%, dining 25%, foreign travel no Norwegian VAT. Select the code yourself.',
  'Annonsering, nettsider og profilering.': 'Advertising, websites, and branding.',
  'Forsikringstjenester er unntatt merverdiavgift.': 'Insurance services are exempt from VAT.',
  'Rentedelen av et avdrag. Selve avdraget er nedbetaling av gjeld, ikke kostnad.':
    'The interest portion of an instalment. The principal itself is debt repayment, not an expense.',
  'Differansen når betalingen i kroner ble større enn fakturaen i utenlandsk valuta tilsa, fordi kursen endret seg. Dette er en finanskostnad og ikke et kjøp: det gir ingen fradragsrett for mva og skal ikke inn i mva-meldingen.':
    'The difference when the NOK payment exceeded the foreign-currency invoice due to exchange rate changes. This is a financial expense rather than a purchase: it carries no VAT deduction and does not go into the VAT return.',
  'Nedbetaling av selve lånet. Dette er ikke en kostnad og gir ikke fradrag: gjelden går ned og resultatet er uberørt. Rentedelen av terminbeløpet føres for seg som «Renter og lånekostnad».':
    'Repayment of loan principal. This is not an expense and is not deductible: debt decreases while profit is unaffected. Record the interest portion separately as "Interest and financing costs".',
  'Betaling av kredittkortregningen fra bankkonto. Kjøpene og eventuell mva er allerede ført da de ble betalt med kredittkort, så dette gjør bare opp kredittkortgjelden på konto 2385 uten mva.':
    'Payment of your credit card bill from the bank account. The individual purchases and any VAT were already booked when paid by credit card, so this simply settles the credit card liability on account 2385 without VAT.',
  'Innbetaling av en mva-melding til Skatteetaten. Beløpet er avgift som alt er ført på 2700 og 2710, ikke en ny kostnad, og skal ikke med i en ny melding.':
    'Payment of a VAT return to Skatteetaten. The amount is VAT already posted to 2700 and 2710, not a new expense, and must not be included in another return.',
  'Skattetrekket du holdt tilbake fra lønnen og nå betaler videre. Kostnaden ble ført med lønnen, så dette gjør bare opp gjelden. Arbeidsgiveravgiften har sin egen type.':
    "The tax withheld from salaries that you are now remitting. The cost was posted with payroll, so this only settles the liability. Employer's NIC (AGA) has its own category.",
  'Innbetaling av forskuddsskatt for aksjeselskap. Dette er ikke en driftskostnad og har ikke mva: beløpet føres i balansen på konto 2540 og avregnes mot fastsatt skatt når skatteoppgjøret kommer. For enkeltpersonforetak er skatt privat og føres som «Uttak til eier» (2060).':
    'Advance corporate tax payment for a limited company (AS). This is not an operating expense and carries no VAT: the amount is booked to balance sheet account 2540 and offset against assessed tax when the tax assessment arrives. For sole proprietorships (ENK), tax is personal and recorded as "Owner withdrawal" (2060).',
  'Innbetaling av fastsatt betalbar skatt eller restskatt for aksjeselskap. Skattekostnaden er allerede avsatt i årsavslutningen, så dette gjør opp skattegjelden på konto 2500 uten mva.':
    'Payment of assessed income tax payable or residual tax for a limited company (AS). The tax expense was already accrued at year-end closing, so this settles the tax liability on account 2500 without VAT.',
  'Bruk denne bare når ingen av de andre passer. Den sier lite til Skatteetaten.':
    'Use this only when none of the other categories fit. It tells Skatteetaten very little.',
  'Penger tatt ut av virksomheten til privat bruk. Dette er ikke en kostnad og gir ikke fradrag.':
    'Money withdrawn from the business for private use. This is not an expense and is not tax-deductible.',
  'Melk levert til meieriet. Den er ikke næringsmiddel før meieriet har behandlet den, så salget har 25 % mva. Oppgjøret fra Tine er salgsdokumentet ditt, skrevet ut av kjøperen. Før trekkene i oppgjøret som egne linjer. Etterbetaling fra Tine føres også her, i året årsmøtet vedtar den.':
    'Milk delivered to the dairy. Raw milk is not a foodstuff until processed by the dairy, so sales carry 25% VAT. The settlement from Tine is your buyer-issued sales document. Enter deductions on the settlement as separate lines. Patronage bonuses from Tine are also recorded here in the year approved by the annual meeting.',
  'Tilskuddet meieriet betaler sammen med melkeprisen. Det regnes som en del av prisen og har 25 % mva, slik NIBIOs kodesystem fører det.':
    'Subsidy paid by the dairy together with the milk price. It is treated as part of the price and carries 25% VAT, in line with the NIBIO coding system.',
  'Dyr levert til slakteriet. Slaktedyr er ikke næringsmiddel, så salget har 25 % mva. Oppgjøret fra Nortura eller et annet slakteri er salgsdokumentet ditt. Distriktstilskuddet på oppgjøret har sin egen type, og trekkene føres som egne linjer.':
    'Animals delivered to the slaughterhouse. Slaughter livestock are not foodstuffs, so sales carry 25% VAT. The settlement from Nortura or another abattoir is your sales document. District subsidies on the settlement have their own category, and deductions are entered as separate lines.',
  'Tilskuddet slakteriet betaler sammen med prisen. Det regnes som en del av prisen og har 25 % mva, slik NIBIOs kodesystem fører det.':
    'Subsidy paid by the slaughterhouse alongside the price. It is treated as part of the price and carries 25% VAT, in line with the NIBIO coding system.',
  'Levende dyr er ikke næringsmiddel, så salget har 25 % mva.':
    'Live animals are not foodstuffs, so the sale carries 25% VAT.',
  'Korn bonden selger er ikke næringsmiddel ennå, verken fôrkorn eller matkorn, så salget har 25 % mva. Oppgjøret fra mølla eller Felleskjøpet er salgsdokumentet ditt.':
    'Grain sold by the farmer is not yet a foodstuff, whether feed grain or milling grain, so sales carry 25% VAT. The settlement from the mill or Felleskjøpet is your sales document.',
  'Fôr er ikke mat for mennesker, så salget har 25 % mva.':
    'Animal feed is not food for humans, so the sale carries 25% VAT.',
  'Poteter solgt som mat har 15 % mva. Settepoteter og fôrpoteter har 25 %: velg kode 3 da.':
    'Potatoes sold as food carry 15% VAT. Seed potatoes and feed potatoes carry 25%: select code 3 in that case.',
  'Grønnsaker, frukt og bær solgt som mat har 15 % mva. Frukt og bær har egne kontoer (3021 og 3025) hvis du vil skille dem.':
    'Vegetables, fruit, and berries sold as food carry 15% VAT. Fruit and berries have separate accounts (3021 and 3025) if you want to distinguish them.',
  'Egg solgt som mat har 15 % mva. Rugeegg har 25 %: velg kode 3 da.':
    'Eggs sold as food carry 15% VAT. Hatching eggs carry 25%: select code 3 in that case.',
  'Ull og skinn er ikke mat, så salget har 25 % mva.':
    'Wool and hides are not food, so the sale carries 25% VAT.',
  '25 % mva. Brukes maskinen minst 60 % i din egen drift, hører inntekten med i mva-meldingen for primærnæring og i grunnlaget for jordbruksfradraget. Den holdes likevel utenfor jordbrukskontoen.':
    '25% VAT. If the machinery is used at least 60% in your own farming operation, the income belongs in the primary-industry VAT return and the agricultural allowance basis. It is still excluded from the farming equalisation account (jordbrukskonto).',
  'Tømmer, massevirke, ved og flis har 25 % mva. Det kjøperen trekker til skogfondet, føres som en egen linje («Trekk til skogfond»), så salget står med hele beløpet.':
    'Timber, pulpwood, firewood, and woodchips carry 25% VAT. The amount withheld by the buyer for the forestry fund is entered as a separate line ("Deduction to forestry fund") so the sale shows the full gross amount.',
  'Arealtilskudd fra Landbruksdirektoratet. Tilskudd er ikke salg og har ingen mva, og de er inntekt i året de blir utbetalt: tilskuddet for 2025 som kommer i februar 2026, er inntekt i 2026. Arealtilskudd for grovfôr kan flyttes til konto 3430.':
    'Acreage subsidy from the Norwegian Agriculture Agency. Subsidies are not sales, carry no VAT, and are recognised as income in the year paid: a 2025 subsidy arriving in February 2026 is income in 2026. Roughage acreage subsidies may be moved to account 3430.',
  'Tilskudd har ingen mva og er inntekt i året de blir utbetalt.':
    'Subsidies carry no VAT and are recognised as income in the year paid out.',
  'Driftstilskudd for melk eller ammeku. Ingen mva, inntekt i utbetalingsåret.':
    'Operating grant for dairy or suckler cows. No VAT; recognised as income in the year paid.',
  'Tilskudd til avløsning ved ferie og fritid. Ingen mva, inntekt i utbetalingsåret. Avløsning ved sykdom har sin egen konto (3442).':
    'Subsidy for holiday and leisure farm relief. No VAT; recognised as income in the year paid. Sickness relief has its own account (3442).',
  'Regionalt miljøtilskudd og tilskudd til økologisk drift. Ingen mva.':
    'Regional environmental subsidy and organic farming subsidy. No VAT.',
  'Andre offentlige tilskudd til driften. Investeringstilskudd fra Innovasjon Norge hører ikke hjemme her: det registreres på driftsmidlet under Anlegg, der det som regel trekkes fra kostprisen (skatteloven § 14-42). Noen tilskudd i distriktene er skattefrie og trekkes ikke fra (§ 5-31 a).':
    'Other public operating grants. Investment grants from Innovation Norway do not belong here: record them on the asset under Fixed assets, where they are normally deducted from cost price (Norwegian Tax Act § 14-42). Certain regional grants are tax-exempt and not deducted (§ 5-31 a).',
  'Utleie av jord, beite og forpaktning er unntatt mva (merverdiavgiftsloven § 3-11). Er du frivillig registrert for utleien, velg kode 3.':
    'Leasing of farmland, pasture, and tenancy is exempt from VAT (Norwegian VAT Act § 3-11). If you are voluntarily registered for the lease, select code 3.',
  'Jakt- og fiskerett er ikke unntatt som jordleie er: utleien har 25 % mva (merverdiavgiftsloven § 3-11 annet ledd h).':
    'Hunting and fishing rights are not exempt like farmland leases: rentals carry 25% VAT (Norwegian VAT Act § 3-11(2)(h)).',
  'Utleie av melkekvote er en avgiftspliktig tjeneste med 25 % mva.':
    'Leasing out milk quota is a taxable service carrying 25% VAT.',
  'Erstatning er ikke betaling for noe du har solgt, så den har ingen mva.':
    'Compensation is not payment for something you sold, so it carries no VAT.',
  'Andelen din i Tine, Nortura eller Felleskjøpet betalt tilbake. Dette er ikke inntekt: pengene var dine fra før og sto som en eiendel.':
    'Your cooperative share in Tine, Nortura, or Felleskjøpet paid back. This is not income: the money was already yours and held as an asset.',
  'Penger utbetalt fra skogfondskontoen er inntekt. Er de brukt til skogkultur, skogsvei eller et annet godkjent formål, er bare 15 % skattepliktig; den fordelingen gjøres i skattemeldingen.':
    'Funds disbursed from the forestry fund account are income. If spent on silviculture, forest roads, or another approved purpose, only 15% is taxable; that split is calculated in the tax return.',
  'Avgiften trekkes fra salget på samme konto som varen: 3071 for melk, 3041 for slakt, 3001 for korn. Meieriet og slakteriet beregner mva av prisen etter trekket, så linja har 25 % og gir tilbake utgående mva. Beløpet er inkludert mva. Viser oppgjøret mva av prisen før trekket, sett mva til 0 på linja.':
    'The levy is deducted from sales on the same account as the product: 3071 for milk, 3041 for slaughter, 3001 for grain. Dairies and abattoirs calculate VAT on the price after the deduction, so this line carries 25% and reduces output VAT. The amount includes VAT. If the settlement calculates VAT before the deduction, set VAT to 0 on this line.',
  'Andelskapital Tine, Nortura eller Felleskjøpet holder tilbake. Det er ikke en kostnad: pengene står som din andel i samvirket, og du får dem tilbake når du slutter å levere.':
    'Share capital retained by Tine, Nortura, or Felleskjøpet. This is not an expense: the funds remain your cooperative share and are returned when you stop delivering.',
  'Det tømmerkjøperen setter inn på skogfondskontoen din. Avsetningen er en fradragsberettiget kostnad i året du solgte, og har ikke mva.':
    'The amount the timber buyer deposits into your forestry fund account. The allocation is a deductible expense in the year of sale and carries no VAT.',
  'Bunnfradraget Landbruksdirektoratet trekker fra produksjonstilskuddet, og avkorting eller tilbakebetaling av tilskudd. Føres mot tilskuddene, ikke som en kostnad.':
    'The threshold deduction withheld by the Norwegian Agriculture Agency from production subsidies, as well as subsidy reductions or clawbacks. Posted against subsidies rather than as an expense.',
  'Fôr er ikke mat for mennesker, så det har 25 % mva. Er kraftfôret trukket i et oppgjør, føres det som en egen linje der, ikke trukket fra salget.':
    'Animal feed is not food for humans, so it carries 25% VAT. If concentrate feed is deducted on a settlement, enter it as a separate line rather than netting it against sales.',
  'Fôr har 25 % mva.': 'Animal feed carries 25% VAT.',
  'Handelsgjødsel og kalk har 25 % mva. Kalk har sin egen konto (4457).':
    'Commercial fertiliser and lime carry 25% VAT. Lime has its own account (4457).',
  'Såkorn, frø og settepoteter er ikke mat, så de har 25 % mva.':
    'Seed grain, seeds, and seed potatoes are not food, so they carry 25% VAT.',
  '25 % mva.': '25% VAT.',
  'Plast, nett, garn, strø og annet som brukes opp i drifta. 25 % mva.':
    'Wrap, netting, twine, bedding, and other farm consumables. 25% VAT.',
  'Veterinærtjenester for dyr har 25 % mva. Medisin har sin egen type.':
    'Veterinary services for animals carry 25% VAT. Medicine has its own category.',
  'Kukontrollen og andre avlsavgifter. Trekkes de i melkeoppgjøret, føres de som en egen linje der.':
    'Milk recording and other breeding fees. If deducted on the milk settlement, enter them as a separate line there.',
  'Maskinarbeid du kjøper av en annen bonde eller entreprenør. 25 % mva.':
    'Machinery work hired from another farmer or contractor. 25% VAT.',
  'Faktura fra avløserlaget eller landbruksvikaren. Står det ingen mva på fakturaen, velg «ingen mva». Ansetter du avløseren selv, er det lønn og a-melding.':
    'Invoice from the farm relief ring or agricultural replacement service. If no VAT appears on the invoice, choose "no VAT". If you employ the relief worker directly, use payroll and A-melding.',
  'Levende dyr har 25 % mva.': 'Live animals carry 25% VAT.',
  'Leie av jord, beite og forpaktning er unntatt mva, så det er ingen mva å trekke fra. Står det mva på fakturaen, er utleier frivillig registrert: velg kode 1.':
    'Leasing farmland, pasture, and farm tenancies is exempt from VAT, so there is no VAT to deduct. If VAT is shown on the invoice, the landlord is voluntarily registered: select code 1.',
  'Leie av melkekvote har 25 % mva.': 'Leasing milk quota carries 25% VAT.',

  // --- /dokumentarkiv/ ---
  'Dokumentarkiv | Myntos': 'Document archive | Myntos',
  'Låneavtaler, kontrakter, leieavtaler og andre papirer som hører til regnskapet, samlet på ett sted og arkivert under kunden, lånet eller avtalen de gjelder.':
    'Loan agreements, contracts, leases, and other papers belonging to the books, kept in one place and filed under the customer, loan, or contract they relate to.',
  Avtaler: 'Contracts',
  'Låneavtaler, kontrakter, leieavtaler og andre papirer som hører til regnskapet, samlet på ett sted. Arkiver et dokument under en kunde, et lån eller en avtale, så finner du det igjen der også.':
    'Loan agreements, contracts, leases, and other papers belonging to the books, kept in one place. File a document under a customer, a loan, or a contract to find it there as well.',
  'Henter dokumentarkivet …': 'Loading document archive …',
  'Last opp dokument': 'Upload document',
  'Kvitteringer og fakturaer for en betaling hører hjemme på bilaget under Bokfør. Der oppbevares de i fem år og kan ikke slettes.':
    'Receipts and invoices for a payment belong on the voucher under Post. There they are kept for five years and cannot be deleted.',
  'Velg filer, eller dra dem hit': 'Choose files, or drop them here',
  'PDF, bilde, Word, Excel eller OpenDocument, inntil 25 MB per fil':
    'PDF, image, Word, Excel, or OpenDocument, up to 25 MB per file',
  'Står den tom, brukes filnavnet.': 'If left blank, the filename is used.',
  Lån: 'Loan',
  'Søk i dokumentene': 'Search documents',
  'Søk i tittel, filnavn, kunde, lån eller avtale':
    'Search title, filename, customer, loan, or contract',
  'Arkivert under': 'Filed under',
  'Lagt inn': 'Uploaded',
  Format: 'Format',
  'Ingen dokumenter ennå. Last opp en låneavtale, en kontrakt eller andre papirer du vil ha samlet med regnskapet.':
    'No documents yet. Upload a loan agreement, a contract, or other papers you want to keep alongside your books.',

  // --- /inngaende-balanse/ & /kontantstrom/ mid-year & payroll shortcuts ---
  'Bytter du midt i året? Inngående balanse gjelder kun balansekontoer per 1. januar (ikke inntekter og kostnader i 3000–8999). Importer regnskapet hittil i år under':
    'Switching mid-year? Opening balance only covers balance sheet accounts as of 1 January (not income and expense accounts 3000–8999). Import your year-to-date books under',
  'Før lønnsutbetaling': 'Record salary payout',
  'Forskuddstrekk / AGA': 'Withholding tax / AGA',

  // --- /tidligere-program/ dynamic script banners & action links ---
  'Har du hatt lønn i det gamle programmet?':
    'Did you run payroll in your previous program?',
  'For å unngå falske varsler på Frister og dobbeltrapportering kan du hente A07 fra Skatteetaten, laste opp a-melding PDF eller merke leverte måneder under A-melding.':
    'To avoid false alerts on Deadlines and duplicate reporting, you can fetch A07 from Skatteetaten, upload an a-melding PDF, or mark filed months under A-melding.',
  'Gå til A-melding og avstemming →': 'Go to A-melding and reconciliation →',
  'Åpne Bankavstemming →': 'Open Bank reconciliation →',
  'Åpne Innboks →': 'Open Inbox →',
  'Åpne Mva-melding →': 'Open VAT return →',
  'Åpne A-melding →': 'Open A-melding →',

  // --- /tidligere-program/ pre-posting account mapping & multi-bank split ---
  'Bankkontoer i filen': 'Bank accounts in the file',
  'Filen har flere bankkontoer under samme hovedkonto. Myntos skiller dem til egne bankkontoer så saldo og bilag holdes adskilt.':
    'The file contains multiple bank accounts under the same main account. Myntos separates them into dedicated bank accounts so balances and vouchers stay separate.',
  'Bankkontoene føres samlet på samme bankkonto. Du kan skille dem ut som egne bankkontoer under.':
    'The bank accounts are posted together on the same bank account. You can split them into separate bank accounts below.',
  'Slå bankkontoer sammen': 'Merge bank accounts',
  'Skill ut som egne kontoer': 'Split into separate accounts',
  'Slå sammen til standard': 'Merge to defaults',
  Filkonto: 'File account',
  '→ Myntos': '→ Myntos',
  Eksisterende: 'Existing',
  'Ny konto': 'New account',
  'Ny bankkonto': 'New bank account',
  Endret: 'Changed',
  'Låst · Reskontro': 'Locked · Subledger',
  'Låst · Mva': 'Locked · VAT',
  'Låst · Landbruk': 'Locked · Agriculture',
  '(IB)': '(OB)',
  'Disse underkontoene slås som standard sammen på samme firesifrede konto. Du kan skille dem ut til egne kontoer om du ønsker.':
    'These sub-accounts merge onto the same four-digit account by default. You can split them into separate accounts if you wish.',
  'Søk på kontonummer eller navn': 'Search by account number or name',
  'Filtrer kontoer': 'Filter accounts',
  'Ingen kontoer passer søket.': 'No accounts match your search.',
  '1 ubrukt standardkonto i filen vises ikke.': '1 unused standard account in the file is hidden.',
  'Du har ulagrede endringer i kontokoblingen.': 'You have unsaved changes to the account mapping.',
  'Oppdater gjennomgang': 'Update review',
  'Avbryt endringer': 'Discard changes',
  'Vi fikk ikke oppdatert kontokoblingen.': 'Could not update the account mapping.',
  'Målkonto (4 sifre)': 'Target account (4 digits)',
  'Eksisterende konto:': 'Existing account:',
  Bruk: 'Apply',
  Tilbakestill: 'Reset',
  'Lagre endringer i kontokoblingen før du fører regnskapet.':
    'Save your account mapping changes before posting the books.',
  'Flere bankkontoer i regnskapet?': 'Multiple bank accounts in your books?',
  'Vil du hente kontoutskrifter eller bruke automatisk bankkobling på de nye bankkontoene, legger du inn kontonumrene under Selskapet og kobler dem til riktig regnskapskonto før du åpner Bank.':
    'If you want to import bank statements or use automatic bank feeds for the new bank accounts, add the account numbers under Company and link them to the right ledger account before opening Bank.',
  'Legg til bankkontoer under Selskapet →': 'Add bank accounts under Company →',
  'Åpne Bank →': 'Open Bank →',
  'Reskontrokontoer kan ikke flyttes til en annen konto.':
    'Subledger accounts cannot be moved to another account.',
  'Mva-kontoer kan ikke flyttes til en annen konto.':
    'VAT accounts cannot be moved to another account.',
  'Landbrukskontoer med avdeling eller produkt er låst til sin hovedkonto.':
    'Farm accounts with department or product dimensions are locked to their main account.',
  'Kontonummeret må ha fire sifre mellom 1000 og 8999.':
    'The account number must be four digits between 1000 and 8999.',
  'Balansekontoer (klasse 1–2) og resultatkontoer (klasse 3–8) kan ikke blandes.':
    'Balance sheet accounts (class 1–2) and profit & loss accounts (class 3–8) cannot be mixed.',
  'Kontoen er deaktivert i kontoplanen. Aktiver den under Kontoplan eller velg et annet nummer.':
    'This account is deactivated in the chart of accounts. Reactivate it under Chart of accounts or choose another number.',
  'Denne kontoen er reservert i Myntos og kan ikke merkes som bankkonto.':
    'This account is reserved in Myntos and cannot be marked as a bank account.',
  'Bare kontoer i klasse 1 eller 2 kan merkes som bankkonto.':
    'Only accounts in class 1 or 2 can be marked as a bank account.',
  'Last inn SAF-T-fil eller saldobalanse (CSV, Excel eller PDF)':
    'Upload SAF-T file or trial balance (CSV, Excel, or PDF)',
  'Forhåndsvis fra PDF': 'Preview from PDF',
  'Les balansekontoer direkte fra saldobalanse eller årsregnskap i PDF-format.':
    'Read balance-sheet accounts directly from a trial balance or annual report PDF.',
  'SAF-T-filen (XML eller ZIP) for året du starter i Myntos, eller for hele året før, eller saldobalansen etter årsoppgjøret (CSV, Excel .xlsx eller PDF). Myntos leser kontoene, saldoene og kundene og leverandørene med åpne poster, og fyller inn skjemaet under. Ingenting føres før du har kontrollert det.':
    'The SAF-T file (XML or ZIP) for the year you start in Myntos, or for the full prior year, or the trial balance after year-end close (CSV, Excel .xlsx, or PDF). Myntos reads the accounts, balances, and customers/suppliers with open items and fills in the form below. Nothing is posted until you review it.',
  'Linjene ble tolket med KI-støtte fordi tabelloppsettet i PDF-en ikke lot seg lese helt ut deterministisk. Kontroller alle kontonumre og beløp i tabellen under før du kontrollerer og fører balansen.':
    'The lines were extracted with AI assistance because the PDF table layout could not be read deterministically. Review every account number and amount in the table below before validating and posting.',
};

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
