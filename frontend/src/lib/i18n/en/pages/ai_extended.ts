/**
 * English translation bundle for AI, analytics, ERP, and specialist modules:
 * `/analyse/`, `/ki/`, `/crm/`, `/lager/`, `/avtaler/`, `/forening/`,
 * `/klimaregnskap/`, `/konsern/`, and `/avvikling/`.
 */

import type { PatternRule, TranslationBundle } from '../../types';

const NB_MONTHS: Record<string, string> = {
  'jan.': 'Jan',
  'feb.': 'Feb',
  'mar.': 'Mar',
  'apr.': 'Apr',
  mai: 'May',
  'jun.': 'Jun',
  'jul.': 'Jul',
  'aug.': 'Aug',
  'sep.': 'Sep',
  'okt.': 'Oct',
  'nov.': 'Nov',
  'des.': 'Dec',
  januar: 'January',
  februar: 'February',
  mars: 'March',
  april: 'April',
  juni: 'June',
  juli: 'July',
  august: 'August',
  september: 'September',
  oktober: 'October',
  november: 'November',
  desember: 'December',
};

const NB_REPORT_KIND: Record<string, string> = {
  'Dyp KI-analyse': 'Deep AI analysis',
  'KI-revisor': 'AI auditor',
};

const NB_LEVEL_LABEL: Record<string, string> = {
  Lite: 'Lite',
  Medium: 'Medium',
  Smart: 'Smart',
  Ultra: 'Ultra',
};

const NB_CHECKLIST_STATUS: Record<string, string> = {
  Åpen: 'Open',
  'Godkjent og signert': 'Approved & signed',
  'Avvik lukket': 'Non-conformity closed',
};

const NB_CHECKLIST_KIND: Record<string, string> = {
  'HMS / vernerunde': 'HSE / safety walk',
  Kvalitetskontroll: 'Quality control',
  Sjekkliste: 'Checklist',
  Avviksbehandling: 'Non-conformity handling',
};

function translateNbDatePhrase(raw: string): string {
  const m = /^(\d{1,2})\.\s+([a-zæøå]+\.?)$/i.exec(raw.trim());
  if (m !== null) {
    const mon = NB_MONTHS[m[2]!.toLowerCase()] ?? m[2]!;
    return `${m[1]} ${mon}`;
  }
  const ym = /^([a-zæøå]+)\s+(\d{4})$/i.exec(raw.trim());
  if (ym !== null) {
    const mon = NB_MONTHS[ym[1]!.toLowerCase()] ?? ym[1]!;
    return `${mon} ${ym[2]}`;
  }
  return raw;
}

const PATTERNS: readonly PatternRule[] = [
  // --- Shared across specialist pages ---
  {
    pattern: /^Org\.nr\. (.+)$/,
    replace: 'Org. no. $1',
  },
  {
    pattern: /^Neste løpenummer i (\d{4})$/,
    replace: 'Next sequence number in $1',
  },
  {
    pattern: /^Neste fakturanummer blir (.+) \(minste tillatte er (\d+)\)\.$/,
    replace: 'Next invoice number will be $1 (minimum allowed is $2).',
  },
  {
    pattern: /^Fakturaserien er oppdatert\. Neste dokument får nummer (.+)\.$/,
    replace: 'Invoice series updated. The next document will receive number $1.',
  },
  {
    pattern: /^Fakturaserien for (\d{4}) kan ikke gå bakover\. Minste tillatte nummer er (\d+) \((.+)\)\.$/,
    replace: 'The invoice series for $1 cannot move backwards. Minimum allowed number is $2 ($3).',
  },
  {
    pattern: /^Fakturaserien kan ikke gå bakover\. Minste tillatte nummer er (\d+)\.$/,
    replace: 'The invoice series cannot move backwards. Minimum allowed number is $1.',
  },

  // --- /analyse/ dynamic period, comparison, progress & auditor strings ---
  {
    pattern:
      /^Fra (.+?) til (.+?)\. Regnskapet i Myntos dekker ikke hele samme periode året før, så tallene sammenlignes ikke\.$/,
    replace:
      'From $1 to $2. The books in Myntos do not cover the entire same period last year, so figures are not compared.',
  },
  {
    pattern: /^Fra (.+?) til (.+?), sammenlignet med (.+?) til (.+?)\.$/,
    replace: 'From $1 to $2, compared with $3 to $4.',
  },
  {
    pattern: /^Fra (.+?) til (.+?)\.$/,
    replace: 'From $1 to $2.',
  },
  {
    pattern: /^Fra (.+?) til (.+?)$/,
    replace: 'From $1 to $2',
  },
  {
    pattern: /^(\d{2}\.\d{2}\.\d{4}|\d{1,2}\.?\s+[A-Za-zæøåÆØÅ]{3,9}\.?\s+\d{4}) til (\d{2}\.\d{2}\.\d{4}|\d{1,2}\.?\s+[A-Za-zæøåÆØÅ]{3,9}\.?\s+\d{4})$/,
    replace: '$1 to $2',
  },
  {
    pattern: /^Periode: (.+)$/,
    replace: 'Period: $1',
  },
  {
    pattern:
      /^Status: (.+?) \| OK: (\d+), Avvik: (\d+), Venter: (\d+)(?: \| Signert av (.+))?$/,
    replace: (_m, st, ok, dev, wait, signer) =>
      `Status: ${NB_CHECKLIST_STATUS[st] ?? st} | OK: ${ok}, Deviations: ${dev}, Pending: ${wait}${signer ? ` | Signed by ${signer}` : ''}`,
  },
  {
    pattern:
      /^KI leser bilagene for å fordele dem etter hva de gjelder\. Siden oppdaterer seg selv\.$/,
    replace:
      'AI is reading your vouchers to group them by purpose. The page updates automatically.',
  },
  {
    pattern: /^KI ble slått av underveis, så (.+?) ble stoppet\.$/,
    replace: 'AI was turned off mid-run, so $1 was stopped.',
  },
  {
    pattern: /^(.+?) kunne ikke fullføres\. Prøv igjen om litt\.$/,
    replace: '$1 could not be completed. Please try again shortly.',
  },
  {
    pattern:
      /^Regnskapet i Myntos begynner i (.+?), så månedene før står tomme\. Det siste bilaget er datert (.+?), så månedene etter står tomme til noe er ført\.$/,
    replace: (_m, startMonth, lastDate) =>
      `The books in Myntos begin in ${translateNbDatePhrase(startMonth)}, so earlier months are empty. The latest voucher is dated ${lastDate}, so later months stay empty until something is posted.`,
  },
  {
    pattern: /^Regnskapet i Myntos begynner i (.+?), så månedene før står tomme\.$/,
    replace: (_m, startMonth) =>
      `The books in Myntos begin in ${translateNbDatePhrase(startMonth)}, so earlier months are empty.`,
  },
  {
    pattern:
      /^Det siste bilaget er datert (.+?), så månedene etter står tomme til noe er ført\.$/,
    replace:
      'The latest voucher is dated $1, so later months stay empty until something is posted.',
  },
  {
    pattern: /^Regnskapet har ingen bilag fra disse datoene\. Det siste bilaget er datert (.+?)\.$/,
    replace: 'The accounts have no vouchers from these dates. The latest voucher is dated $1.',
  },
  {
    pattern:
      /^KI leser bilagene for å fordele dem etter hva de gjelder \((.+?) av (.+?)\)\. Siden oppdaterer seg selv\.$/,
    replace:
      'AI is reading your vouchers to group them by purpose ($1 of $2). The page updates automatically.',
  },
  {
    pattern: /^(Dyp KI-analyse|KI-revisor): Leser bilagene \((.+?) av (.+?)\)$/,
    replace: (_m, kind, done, total) =>
      `${NB_REPORT_KIND[kind] ?? kind}: Reading vouchers (${done} of ${total})`,
  },
  {
    pattern: /^(Dyp KI-analyse|KI-revisor): (.+)$/,
    replace: (_m, kind, step) => {
      const enKind = NB_REPORT_KIND[kind] ?? kind;
      const enStep =
        step === 'Venter på tur'
          ? 'Queued'
          : step === 'Leser bilagene'
            ? 'Reading vouchers'
            : step;
      return `${enKind}: ${enStep}`;
    },
  },
  {
    pattern: /^(Dyp KI-analyse|KI-revisor) · Laget (.+?) med (.+?) · (.+?) til (.+?)$/,
    replace: (_m, kind, datePart, level, fromDate, toDate) =>
      `${NB_REPORT_KIND[kind] ?? kind} · Created ${translateNbDatePhrase(datePart)} with ${NB_LEVEL_LABEL[level] ?? level} · ${fromDate} to ${toDate}`,
  },
  {
    pattern: /^Laget (.+?) med (.+)$/,
    replace: (_m, datePart, level) =>
      `Created ${translateNbDatePhrase(datePart)} with ${NB_LEVEL_LABEL[level] ?? level}`,
  },
  {
    pattern: /^Laget før (.+?) nye bilag(\.?)$/,
    replace: 'Created before $1 new vouchers$2',
  },
  {
    pattern: /^Viktig \((\d+)\)$/,
    replace: 'Important ($1)',
  },
  {
    pattern: /^Se på \((\d+)\)$/,
    replace: 'Review ($1)',
  },
  {
    pattern: /^Trolig i orden \((\d+)\)$/,
    replace: 'Likely fine ($1)',
  },
  {
    pattern: /^Avvist \((\d+)\)$/,
    replace: 'Dismissed ($1)',
  },
  {
    pattern: /^Merknad: (.+)$/,
    replace: 'Note: $1',
  },
  {
    pattern: /^([+−-]\d[\d\s\u00a0]*?)\s*%\s+fra samme tid i fjor$/,
    replace: '$1% vs same time last year',
  },
  {
    pattern: /^([+−-]\d[\d\s\u00a0]*?)\s*%\s+fra samme tid året før$/,
    replace: '$1% vs same time the prior year',
  },
  {
    pattern: /^([+−-]\d[\d\s\u00a0]*?)\s*%\s+fra (\d{4})$/,
    replace: '$1% vs $2',
  },
  {
    pattern: /^([+−-](?:NOK\s+)?\d[\d\s\u00a0,.]*?)(?:\s*kr)?\s+fra samme tid i fjor$/,
    replace: (_m, amt) => `${amt.includes('NOK') ? amt : `NOK ${amt}`} vs same time last year`,
  },
  {
    pattern: /^([+−-](?:NOK\s+)?\d[\d\s\u00a0,.]*?)(?:\s*kr)?\s+fra samme tid året før$/,
    replace: (_m, amt) => `${amt.includes('NOK') ? amt : `NOK ${amt}`} vs same time the prior year`,
  },
  {
    pattern: /^([+−-](?:NOK\s+)?\d[\d\s\u00a0,.]*?)(?:\s*kr)?\s+fra (\d{4})$/,
    replace: (_m, amt, yr) => `${amt.includes('NOK') ? amt : `NOK ${amt}`} vs ${yr}`,
  },
  {
    pattern: /^Omtrent som i (\d{4})$/,
    replace: 'About the same as in $1',
  },

  // --- /ki/ chat dynamic labels & action cards ---
  {
    pattern:
      /^Svarene bygger direkte på resultatregnskapet, balansen, fakturaene, fristene og bilagene til (.+?)\.$/,
    replace:
      'Answers are based directly on the income statement, balance sheet, invoices, deadlines, and vouchers of $1.',
  },
  {
    pattern:
      /^KI er slått av for (.+?)\. Ingen regnskapstall eller spørsmål sendes til Løynd mens bryteren er av\.$/,
    replace:
      'AI is turned off for $1. No accounting figures or questions are sent to Løynd while the switch is off.',
  },
  {
    pattern: /^Slett samtalen (.+)$/,
    replace: 'Delete conversation $1',
  },
  {
    pattern: /^Periode: (.+?) til (.+?)$/,
    replace: 'Period: $1 to $2',
  },
  {
    pattern: /^Forfall om (\d+) dager$/,
    replace: 'Due in $1 days',
  },
  {
    pattern: /^Gyldig i (\d+) dager$/,
    replace: 'Valid for $1 days',
  },
  {
    pattern: /^Konto (\d+)$/,
    replace: 'Account $1',
  },
  {
    pattern: /^(.+?) × (.+?) · mva-kode (.+)$/,
    replace: '$1 × $2 · VAT code $3',
  },
  {
    pattern: /^(Innbetaling|Utbetaling) \((.+?)\)$/,
    replace: (_m, dir, code) => `${dir === 'Innbetaling' ? 'Incoming payment' : 'Outgoing payment'} (${code})`,
  },

  // --- /crm/ dynamic counts, win rate & actions ---
  {
    pattern: /^(\d+) åpne muligheter$/,
    replace: (_m, n) => `${n} open ${n === '1' ? 'opportunity' : 'opportunities'}`,
  },
  {
    pattern: /^(\d+) kommende oppgaver$/,
    replace: (_m, n) => `${n} upcoming ${n === '1' ? 'task' : 'tasks'}`,
  },
  {
    pattern: /^Vinnrate: (.+?) % \((\d+) vunnet \/ (\d+) tapt\)$/,
    replace: (_m, pct, won, lost) => `Win rate: ${pct.replace(',', '.')}% (${won} won / ${lost} lost)`,
  },
  {
    pattern: /^Vis vunnet og tapt \((\d+)\)$/,
    replace: 'Show won and lost ($1)',
  },
  {
    pattern: /^Vektet: (.+)$/,
    replace: 'Weighted: $1',
  },
  {
    pattern: /^Avklaring: (.+?) · Tilbud (.+)$/,
    replace: 'Close: $1 · Quote $2',
  },
  {
    pattern: /^Avklaring: (.+)$/,
    replace: 'Close: $1',
  },
  {
    pattern: /^Tilbud (.+)$/,
    replace: 'Quote $1',
  },
  {
    pattern: /^Flytt fase for (.+)$/,
    replace: 'Change stage for $1',
  },
  {
    pattern: /^Marker «(.+)» som fullført$/,
    replace: 'Mark "$1" as completed',
  },
  {
    pattern: /^Salgsmuligheten «(.+)» er opprettet\.$/,
    replace: 'Sales opportunity "$1" created.',
  },
  {
    pattern: /^(.+) er lagt til som kontaktperson\.$/,
    replace: '$1 has been added as a contact.',
  },

  // --- /lager/ dynamic inventory, PO & stocktake messages ---
  {
    pattern: /^Registrer varemottak for IO-(\S+) \((.+)\)$/,
    replace: 'Record goods receipt for PO-$1 ($2)',
  },
  {
    pattern: /^Gjenstår: (.+?) av (.+?)$/,
    replace: 'Remaining: $1 of $2',
  },
  {
    pattern: /^Lagerstedet (.+?) \((.+?)\) er opprettet\.$/,
    replace: 'Warehouse $1 ($2) created.',
  },
  {
    pattern: /^Innkjøpsordre IO-(\S+) er opprettet\.$/,
    replace: 'Purchase order PO-$1 created.',
  },
  {
    pattern: /^Varemottak registrert på IO-(\S+) \((\d+) lagerbevegelser\)\.$/,
    replace: 'Goods receipt recorded for PO-$1 ($2 stock movements).',
  },
  {
    pattern:
      /^Bokført verdi: (.+?) \| Talt verdi: (.+?) \| Avvik: (.+?)\. Bokført i regnskapet som bilag (.+?) #(.+?)\.$/,
    replace:
      'Book value: $1 | Counted value: $2 | Variance: $3. Posted to the ledger as voucher $4 #$5.',
  },
  {
    pattern:
      /^Bokført verdi: (.+?) \| Talt verdi: (.+?) \| Avvik: (.+?)\. Ingen regnskapsføring opprettet\.$/,
    replace: 'Book value: $1 | Counted value: $2 | Variance: $3. No accounting entry created.',
  },

  // --- /avtaler/ dynamic contract alerts, KPI rent adjustment & checklist status ---
  {
    pattern: /^(\d+) avtale\(r\) har oppsigelsesfrist innen 90 dager:$/,
    replace: (_m, n) =>
      `${n} ${n === '1' ? 'contract has a notice deadline' : 'contracts have notice deadlines'} within 90 days:`,
  },
  {
    pattern: /^Fra (.+?) \(løpende\)$/,
    replace: 'From $1 (ongoing)',
  },
  {
    pattern: /^KPI-justering: (.+)$/,
    replace: 'CPI indexation: $1',
  },
  {
    pattern: /^Beregnet ny husleie: (.+?) \(endring (.+?) \/ (.+?) %\)\.$/,
    replace: 'Calculated new rent: $1 (change $2 / $3%).',
  },
  {
    pattern: /^Husleien er justert til (.+?) \((.+?) %\)\.$/,
    replace: 'Rent has been adjusted to $1 ($2%).',
  },
  {
    pattern: /^Opprettet (\d+) husleiefaktura-utkast \((.+?) eks\. mva\.\)\. Se dem under Faktura\.$/,
    replace: 'Created $1 draft rent invoices ($2 excl. VAT). View them under Invoices.',
  },
  {
    pattern: /^Passert for (\d+) dager siden$/,
    replace: 'Passed $1 days ago',
  },
  {
    pattern: /^Status: (.+?) \| OK: (\d+), Avvik: (\d+), Venter: (\d+)( \| Signert av (.+))?$/,
    replace: (_m, st, ok, dev, pend, _signedPart, signer) => {
      const enStatus = NB_CHECKLIST_STATUS[st] ?? st;
      const base = `Status: ${enStatus} | OK: ${ok}, Non-conformities: ${dev}, Pending: ${pend}`;
      return signer ? `${base} | Signed by ${signer}` : base;
    },
  },
  {
    pattern: /^(.+?) \((HMS \/ vernerunde|Kvalitetskontroll|Sjekkliste|Avviksbehandling)\)$/,
    replace: (_m, title, kind) => `${title} (${NB_CHECKLIST_KIND[kind] ?? kind})`,
  },

  // --- /forening/ dynamic dues & VAT compensation summaries ---
  {
    pattern: /^Beregnet momskompensasjon: (.+)$/,
    replace: 'Estimated VAT compensation: $1',
  },
  {
    pattern: /^Bokførte driftskostnader \(ekskl\. avskrivninger\): (.+)$/,
    replace: 'Posted operating expenses (excl. depreciation): $1',
  },
  {
    pattern: /^Søknadsgrunnlag etter fradrag: (.+)$/,
    replace: 'Eligible basis after deductions: $1',
  },
  {
    pattern: /^Oppfyller minstegrense \(100 000 kr\): (Ja|Nei)$/,
    replace: (_m, yn) => `Meets minimum threshold (NOK 100,000): ${yn === 'Ja' ? 'Yes' : 'No'}`,
  },
  {
    pattern: /^Trinn 1 \(8 % inntil 7 MNOK\): (.+)$/,
    replace: 'Tier 1 (8% up to NOK 7M): $1',
  },
  {
    pattern: /^Trinn 2 \(6 % over 7 MNOK\): (.+)$/,
    replace: 'Tier 2 (6% above NOK 7M): $1',
  },
  {
    pattern: /^Opprettet (\d+) utkast til kontingentfakturaer \((.+?)\)\. Se dem under Faktura\.$/,
    replace: 'Created $1 draft dues invoices ($2). View them under Invoices.',
  },

  // --- /klimaregnskap/ dynamic CO2e & YoY labels ---
  {
    pattern: /^Endring mot (\d{4}): (.+)$/,
    replace: 'Change vs $1: $2',
  },
  {
    pattern: /^Fjoråret \((\d{4})\): (.+)$/,
    replace: 'Prior year ($1): $2',
  },
  {
    pattern: /^(-?[\d\s\u00a0]+),(\d{2}) kg CO2e$/,
    replace: (_m, intPart, dec) => `${intPart.replace(/[\s\u00a0]+/g, ',')}.${dec} kg CO2e`,
  },
  {
    pattern: /^(-?[\d\s\u00a0]+),(\d{3}) t CO2e$/,
    replace: (_m, intPart, dec) => `${intPart.replace(/[\s\u00a0]+/g, ',')}.${dec} t CO2e`,
  },
  {
    pattern: /^(.+?) l bensin$/,
    replace: '$1 L petrol',
  },
  {
    pattern: /^(.+?) l diesel$/,
    replace: '$1 L diesel',
  },

  // --- /konsern/ dynamic SkatteFUNN, group contribution, interest cap & DA/ANS results ---
  {
    pattern: /^Beregnet SkatteFUNN-fradrag: (.+)$/,
    replace: 'Calculated SkatteFUNN tax credit: $1',
  },
  {
    pattern: /^Godkjente interne FoU-kostnader: (.+)$/,
    replace: 'Approved internal R&D costs: $1',
  },
  {
    pattern: /^Innkjøpt FoU: (.+)$/,
    replace: 'External R&D costs: $1',
  },
  {
    pattern: /^Andre direkte kostnader: (.+)$/,
    replace: 'Other direct costs: $1',
  },
  {
    pattern: /^Avkortet fradragsgrunnlag \(maks 25 MNOK\): (.+)$/,
    replace: 'Capped deduction basis (max NOK 25M): $1',
  },
  {
    pattern: /^Skatteeffekt \(22 %\): (.+?) \| Netto egenkapitaleffekt: (.+)$/,
    replace: 'Tax effect (22%): $1 | Net equity impact: $2',
  },
  {
    pattern: /^Avskåret rentefradrag: (.+?) \| Fradragsberettiget: (.+)$/,
    replace: 'Disallowed interest deduction: $1 | Deductible: $2',
  },
  {
    pattern: /^Terskelbeløp: (.+)$/,
    replace: 'Threshold amount: $1',
  },
  {
    pattern: /^25 % av skattemessig EBITDA: (.+)$/,
    replace: '25% of tax EBITDA: $1',
  },
  {
    pattern: /^Egenkapitalunntak oppfylt: (Ja|Nei)$/,
    replace: (_m, yn) => `Equity escape rule met: ${yn === 'Ja' ? 'Yes' : 'No'}`,
  },
  {
    pattern: /^Fremføringsrett ved avskjæring: (\d+) år$/,
    replace: 'Carry-forward period for disallowed interest: $1 years',
  },
  {
    pattern: /^Samlet estimert deltaker-skatt: (.+)$/,
    replace: 'Total estimated partner tax: $1',
  },
  {
    pattern: /^Eierandelene må summere til 100,00 % \(er (.+?)\)\.$/,
    replace: 'Ownership shares must total 100.00% (currently $1).',
  },

  // --- /avvikling/ dynamic liquidation countdown, SAF-T progress & CSV/ZIP migration ---
  {
    pattern: /^(\d+) av (\d+) steg fullført$/,
    replace: '$1 of $2 steps completed',
  },
  {
    pattern: /^(\d+) av (\d+) gjeldende steg fullført \((\d+) %\) · (\d+) bokførte bilag for (\d{4})\.$/,
    replace: '$1 of $2 applicable steps completed ($3%) · $4 posted vouchers for $5.',
  },
  {
    pattern: /^Beregnet kreditorfrist \(6 uker \/ 42 dager\): (.+)$/,
    replace: 'Calculated creditor deadline (6 weeks / 42 days): $1',
  },
  {
    pattern: /^(\d+) (dag|dager) igjen av kreditorvarselet$/,
    replace: (_m, n) => `${n} ${n === '1' ? 'day' : 'days'} left in creditor notice period`,
  },
  {
    pattern:
      /^Fristen utløp (.+?)\. Utdeling til aksjonærene og endelig slettemelding kan gjennomføres når skatt og gjeld er gjort opp\.$/,
    replace:
      'The deadline expired on $1. Distribution to shareholders and final striking-off notice can be completed once taxes and liabilities are settled.',
  },
  {
    pattern:
      /^Lovpålagt 6-ukersfrist \(aksjeloven § 16-4\) utløper (.+?)\. Slettemelding kan ikke sendes før denne datoen\.$/,
    replace:
      'Statutory 6-week deadline (Companies Act § 16-4) expires on $1. The striking-off notice cannot be filed before this date.',
  },
  {
    pattern: /^Forhåndsvisning: (\d+) gyldige, (\d+) duplikater, (\d+) feil\.$/,
    replace: 'Preview: $1 valid, $2 duplicates, $3 errors.',
  },
  {
    pattern: /^Opprettet (\d+) produkter \((\d+) duplikater, (\d+) feil\)\.$/,
    replace: 'Created $1 products ($2 duplicates, $3 errors).',
  },
  {
    pattern: /^Opprettet (\d+) parter \((\d+) duplikater, (\d+) feil\)\.$/,
    replace: 'Created $1 parties ($2 duplicates, $3 errors).',
  },
  {
    pattern: /^Fakturaserien er oppdatert fra (\d+) til (\d+)\.$/,
    replace: 'Invoice number sequence updated from $1 to $2.',
  },
  {
    pattern:
      /^Forhåndsvisning: (\d+) matcher bilag, (\d+) til bilagsarkiv, (\d+) hoppet over\.$/,
    replace: 'Preview: $1 matched to vouchers, $2 to voucher archive, $3 skipped.',
  },
  {
    pattern:
      /^Ferdig: (\d+) vedlagt bilag, (\d+) lagret i bilagsarkiv, (\d+) hoppet over\.$/,
    replace: 'Done: $1 attached to vouchers, $2 stored in voucher archive, $3 skipped.',
  },
  {
    pattern: /^Rad (\d+): (.+)$/,
    replace: 'Row $1: $2',
  },
  // --- /lager/ stocktake result summary ---
  {
    pattern:
      /^Bokført verdi: (.+?) \| Talt verdi: (.+?) \| Avvik: (.+?)\.(?: (Bokført i regnskapet som bilag (\S+) #(\S+)\.|Ingen regnskapsføring opprettet\.))?$/,
    replace: (_m, book: string, counted: string, variance: string, note?: string, jid?: string, vno?: string) => {
      const enNote =
        note === 'Ingen regnskapsføring opprettet.'
          ? ' No accounting entry created.'
          : jid !== undefined
            ? ` Posted to the ledger as voucher ${jid} #${vno ?? ''}.`
            : '';
      return `Book value: ${book} | Counted value: ${counted} | Variance: ${variance}.${enNote}`;
    },
  },
];

const EXACT: Record<string, string> = {
  // --- Context-specific overrides for these pages ---
  Oppgave: 'Task',
  Post: 'Line item',
  'Mva.': 'VAT',

  // --- /analyse/ ---
  'Henter analysen …': 'Loading analysis …',
  'I år': 'This year',
  'Siste 12 måneder': 'Last 12 months',
  'I fjor': 'Last year',
  'Eldre år': 'Earlier years',
  'Sammenlign med året før': 'Compare with the previous year',
  'Slik bruker Myntos KI': 'How Myntos uses AI',
  'Tallene er fra regnskapet, ikke fra banken, så de kan avvike fra «Inn i år» på':
    'These figures come from the accounting ledger, not your bank account, so they may differ from "In this year" on the',
  oversikten: 'overview',
  'Ingen bilag i perioden': 'No vouchers in this period',
  'Gå dypere': 'Go deeper',
  'Bruk KI til å se nærmere på tallene eller gå gjennom bilagene i valgt periode.':
    'Use AI to look closer at the numbers or review the vouchers in the selected period.',
  'KI er slått av for dette selskapet.': 'AI is turned off for this company.',
  'Slå på KI': 'Turn on AI',
  'Ser etter mønstre, faste kostnader, endringer og hva det kan være verdt å følge opp.':
    'Looks for patterns, recurring expenses, changes, and items worth following up.',
  'Går gjennom bilag og tall for manglende dokumentasjon, mulige dobbeltføringer, mva-feil og andre funn å se på.':
    'Reviews vouchers and figures for missing documentation, possible duplicate entries, VAT errors, and other findings to inspect.',
  'Gjenbruker det som allerede er lest. Samme uendrede periode og nivå koster ingenting på nytt.':
    'Reuses what has already been read. Running the same unchanged period and level again costs nothing extra.',
  'Dette er en KI-gjennomgang av regnskapet, ikke revisjon etter revisorloven. Den kan ta feil, og den endrer ingenting i regnskapet.':
    'This is an AI review of your books, not a statutory audit under the Norwegian Auditors Act. It can make mistakes, and it never changes anything in your accounts.',
  'Du kan lukke siden. Analysen blir liggende her.':
    'You can close this page. The analysis will stay here.',
  'Tidligere analyser': 'Previous analyses',
  'Ingen inntekter eller kostnader er ført ennå.': 'No revenue or expenses have been posted yet.',
  'Når det er ført bilag, ser du her hva selskapet tjener og bruker, måned for måned. Det første bilaget fører du under':
    'Once vouchers have been posted, you will see what the company earns and spends here, month by month. You can post your first voucher under',
  'Lagrede KI-analyser': 'Saved AI analyses',
  'Sletter alle lagrede bilagsoppsummeringer, merker, dype analyser, KI-revisor-rapporter, avviste funn og kjøringer for selskapet. Pågående analyser stoppes først. Regnskapet og bilagene røres ikke.':
    'Deletes all saved voucher summaries, tags, deep analyses, AI auditor reports, dismissed findings, and runs for this company. Any running analyses are stopped first. Your accounts and vouchers are not affected.',
  'Slett KI-analysene': 'Delete AI analyses',
  'Er du sikker på at du vil slette alle lagrede KI-analyser for dette selskapet? Dette kan ikke angres, men selve regnskapet endres ikke.':
    'Are you sure you want to delete all saved AI analyses for this company? This cannot be undone, but your actual accounts will not be changed.',
  // Dynamic /analyse/ strings
  'Alle lagrede KI-analyser er slettet. Regnskapet er uendret. Så lenge KI er på, leses bilagene på nytt neste gang du åpner Analyse.':
    'All saved AI analyses have been deleted. Your accounts are unchanged. While AI is turned on, vouchers will be read again the next time you open Analysis.',
  'Alle lagrede KI-analyser er slettet. Regnskapet er uendret.':
    'All saved AI analyses have been deleted. Your accounts are unchanged.',
  'Det var ingen lagrede KI-analyser å slette.': 'There were no saved AI analyses to delete.',
  'Vi fikk ikke slettet KI-analysene.': 'We could not delete the AI analyses.',
  'Du har ikke tilgang til å lese regnskapet.': 'You do not have access to view the accounts.',
  'Forslag å se nærmere på': 'Suggestions to look into',
  'Henter rapport …': 'Loading report …',
  'Ingen funn å følge opp i denne perioden.': 'No findings to follow up in this period.',
  'Bilag:': 'Vouchers:',
  'Med KI på fordeler Myntos kostnadene etter hva de gjelder, ikke bare etter konto.':
    'With AI enabled, Myntos groups expenses by what they are for, not just by account.',
  'Vi fikk ikke avvist funnet. Prøv igjen.': 'We could not dismiss the finding. Please try again.',
  'Vi fikk ikke angret avvisningen.': 'We could not undo the dismissal.',
  'Vi fikk ikke startet KI-revisor. Prøv igjen.': 'We could not start AI auditor. Please try again.',
  'Vi fikk ikke startet analysen. Prøv igjen.': 'We could not start the analysis. Please try again.',
  'Vi fikk ikke hentet analysen.': 'We could not load the analysis.',
  'Vi fikk ikke hentet rapporten.': 'We could not load the report.',
  'Vi fikk ikke avbrutt gjennomgangen.': 'We could not cancel the review.',
  'Vi fikk ikke avbrutt analysen.': 'We could not cancel the analysis.',
  'Se KI-planene': 'View AI plans',
  'Du kan lukke siden. Gjennomgangen blir liggende her.':
    'You can close this page. The review will stay here.',
  'Gjennomgangen ble avbrutt.': 'The review was cancelled.',
  'Analysen ble avbrutt.': 'The analysis was cancelled.',
  'KI ble slått av underveis, så gjennomgangen ble stoppet.':
    'AI was turned off mid-run, so the review was stopped.',
  'KI ble slått av underveis, så analysen ble stoppet.':
    'AI was turned off mid-run, so the analysis was stopped.',
  'Løynd svarte ikke akkurat nå. Prøv igjen om litt.':
    'Løynd did not respond right now. Please try again shortly.',
  'Gjennomgangen kunne ikke fullføres. Prøv igjen om litt.':
    'The review could not be completed. Please try again shortly.',
  'Analysen kunne ikke fullføres. Prøv igjen om litt.':
    'The analysis could not be completed. Please try again shortly.',
  'KI-observasjon': 'AI observation',
  'Forslag:': 'Suggestion:',
  'Dette er riktig': 'This is correct',
  'Valgfri merknad (for eksempel: kvittering i perm)':
    'Optional note (for example: receipt filed in binder)',
  'Valgfri merknad': 'Optional note',
  Angre: 'Undo',
  'Lag ny': 'Run new',
  'Venter på tur': 'Queued',
  'Leser bilagene': 'Reading vouchers',
  'Fordelt etter hva bilagene gjelder, lest av KI.':
    'Grouped by what the vouchers are for, as read by AI.',
  'KI leser bilagene for å fordele dem etter hva de gjelder. Siden oppdaterer seg selv.':
    'AI is reading your vouchers to group them by purpose. The page updates automatically.',
  'Laget før 1 nytt bilag': 'Created before 1 new voucher',
  'Laget før 1 nytt bilag.': 'Created before 1 new voucher.',
  'Omtrent som samme tid i fjor': 'About the same as this time last year',
  'Omtrent som samme tid året før': 'About the same as the same time the prior year',

  // --- /ki/ ---
  'KI-chat': 'AI chat',
  'Åpner KI-chat …': 'Opening AI chat …',
  'Tidligere samtaler': 'Previous conversations',
  '+ Ny samtale': '+ New conversation',
  'Ingen lagrede samtaler ennå.': 'No saved conversations yet.',
  'Samtale med regnskapet': 'Chat with your accounts',
  Samtaler: 'Conversations',
  'KI er slått av for dette selskapet': 'AI is turned off for this company',
  'Når KI er slått av, sendes ingen regnskapstall eller spørsmål til noen KI-modell.':
    'When AI is turned off, no accounting figures or questions are sent to any AI model.',
  'Slå på KI i innstillinger': 'Turn on AI in settings',
  'Les om KI i Myntos': 'Read about AI in Myntos',
  'Jeg har lest hele regnskapet ditt. Spør meg om hva som helst.':
    'I have read your entire accounting ledger. Ask me anything.',
  'Svarene bygger direkte på resultatregnskapet, balansen, fakturaene, fristene og bilagene i selskapet ditt.':
    "Answers are based directly on your company's income statement, balance sheet, invoices, deadlines, and vouchers.",
  'Kan du vise en graf over inntekter og kostnader per måned i år?':
    'Can you show a chart of revenue and expenses by month this year?',
  'Hva er de største kostnadene våre så langt i år?':
    'What are our largest expenses so far this year?',
  'Hvilke fakturaer er ubetalte eller forfalt nå?':
    'Which invoices are unpaid or overdue right now?',
  'Når er neste mva- eller skattefrist, og hva gjenstår?':
    'When is the next VAT or tax deadline, and what remains to be done?',
  'Still et spørsmål om regnskapet': 'Ask a question about your accounts',
  'Spør om kostnader, fakturaer, bilag, mva eller frister …':
    'Ask about expenses, invoices, vouchers, VAT, or deadlines …',
  // Dynamic /ki/ strings
  'Fikk ikke hentet selskapene. Last siden på nytt.':
    'Could not load companies. Please reload the page.',
  'Fikk ikke utført forslaget akkurat nå. Prøv igjen.':
    'Could not execute the proposal right now. Please try again.',
  'Fikk ikke åpnet samtalen.': 'Could not open the conversation.',
  'Fikk ikke slettet samtalen.': 'Could not delete the conversation.',
  'Fikk ikke startet ny samtale.': 'Could not start a new conversation.',
  'KI svarte ikke akkurat nå. Prøv igjen.': 'AI did not respond right now. Please try again.',
  'Opprett eller velg et selskap før du bruker KI-chat.':
    'Create or select a company before using AI chat.',
  'Svarer …': 'Replying …',
  'Slett samtale': 'Delete conversation',
  'Leser regnskapet …': 'Reading the accounts …',
  'Forslag – krever bekreftelse': 'Proposal – requires confirmation',
  Fakturautkast: 'Invoice draft',
  Tilbudsutkast: 'Quote draft',
  'Kontantstrøm-bilag': 'Cash flow voucher',
  'Reversering av bilag': 'Voucher reversal',
  'Bekreft og opprett utkast': 'Confirm and create draft',
  'Bekreft og bokfør': 'Confirm and post',
  'Bekreft og reverser': 'Confirm and reverse',
  'Godkjenn og utfør': 'Approve and execute',
  'Godkjent og utført': 'Approved and executed',
  'Reverserer …': 'Reversing …',
  'Utfører …': 'Executing …',
  'Åpne fakturautkast': 'Open invoice draft',
  'Åpne tilbudsutkast': 'Open quote draft',
  'Åpne manuelt bilag': 'Open manual journal entry',
  'Åpne bilag i kontantstrøm': 'Open voucher in cash flow',
  'Åpne reverseringsbilag': 'Open reversal voucher',
  'Åpne side': 'Open page',
  'Åpne opprettet dokument': 'Open created document',
  Originalbilag: 'Original voucher',
  Linje: 'Line',

  // --- /crm/ ---
  'Samle kontaktpersoner per kunde og leverandør, følg salgsmuligheter fra første kontakt til signert avtale med vektet prognose i kroner, og hold oversikt over kommende oppfølginger.':
    'Organise contacts by customer and supplier, track sales opportunities from first contact to signed deal with weighted NOK forecasts, and stay on top of upcoming follow-ups.',
  'Henter salgspipeline, kontakter og aktiviteter …':
    'Loading sales pipeline, contacts, and activities …',
  'Nøkkeltall for salgspipeline': 'Sales pipeline metrics',
  'Åpen pipeline': 'Open pipeline',
  '0 muligheter': '0 opportunities',
  'Vektet prognose': 'Weighted forecast',
  'Justert for sannsynlighet': 'Adjusted for probability',
  'Vunnet salg': 'Won sales',
  'Vinnrate: -': 'Win rate: -',
  'Forfalte oppfølginger': 'Overdue follow-ups',
  '0 kommende oppgaver': '0 upcoming tasks',
  'Rollen din lar deg se salgspipeline, kontaktpersoner og aktiviteter, men ikke opprette eller endre dem.':
    'Your role allows you to view the sales pipeline, contacts, and activities, but not create or edit them.',
  Salgspipeline: 'Sales pipeline',
  'Flytt salgsmuligheter mellom fasene fra «Ny» til «Vunnet» eller «Tapt». Kommersiell oversikt som ikke bokføres i regnskapet.':
    'Move sales opportunities through stages from "New" to "Won" or "Lost". Commercial overview not posted to the accounting ledger.',
  'Vis vunnet og tapt': 'Show won and lost',
  '+ Ny mulighet': '+ New opportunity',
  'Ny salgsmulighet': 'New sales opportunity',
  'F.eks. Årsavtale rådgivning': 'E.g. Annual advisory contract',
  'Kunde eller leverandør': 'Customer or supplier',
  Kontaktperson: 'Contact person',
  Kontaktet: 'Contacted',
  'Tilbud sendt': 'Quote sent',
  Forhandling: 'Negotiation',
  Vunnet: 'Won',
  Tapt: 'Lost',
  'Verdi (kr)': 'Value (NOK)',
  'Sannsynlighet (%)': 'Probability (%)',
  'Forventet avklaring': 'Expected close date',
  'Knytt til tilbud (valgfritt)': 'Link to quote (optional)',
  'Kort bakgrunn eller neste steg': 'Brief background or next step',
  'Lagre salgsmulighet': 'Save opportunity',
  Kontaktpersoner: 'Contacts',
  'Filtrer kontakter på part': 'Filter contacts by party',
  'Søk på navn, e-post eller telefon …': 'Search by name, email, or phone …',
  'Søk i kontaktpersoner': 'Search contacts',
  '+ Ny kontakt': '+ New contact',
  'Ny kontaktperson': 'New contact',
  'Stilling / rolle': 'Title / role',
  Hovedkontakt: 'Primary contact',
  'Lagre kontaktperson': 'Save contact',
  Bedrift: 'Company',
  Stilling: 'Title',
  'Ingen kontaktpersoner registrert ennå.': 'No contacts registered yet.',
  'Aktiviteter og oppfølginger': 'Activities & follow-ups',
  'Vis kun åpne med frist': 'Show open with due date only',
  '+ Ny aktivitet': '+ New activity',
  'Ny aktivitet eller oppgave': 'New activity or task',
  Samtale: 'Call',
  Møte: 'Meeting',
  'Følg opp tilbud T-1': 'Follow up quote T-1',
  Salgsmulighet: 'Opportunity',
  'Notater fra samtalen eller hva som må følges opp':
    'Notes from the call or what needs follow-up',
  'Lagre aktivitet': 'Save activity',
  'Kunde / mulighet': 'Customer / opportunity',
  'Ingen aktiviteter registrert ennå.': 'No activities registered yet.',
  // Dynamic /crm/ strings
  'Ingen i denne fasen': 'None in this stage',
  'Ingen valgt': 'None selected',
  'Alle parter': 'All parties',
  'Velg kunde / leverandør …': 'Select customer / supplier …',
  'Kunne ikke hente CRM-data.': 'Could not load CRM data.',
  'Kunne ikke lagre aktivitet.': 'Could not save activity.',
  'Kunne ikke lagre kontaktperson.': 'Could not save contact.',
  'Kunne ikke lagre salgsmulighet.': 'Could not save sales opportunity.',
  'Kunne ikke oppdatere aktivitet.': 'Could not update activity.',
  'Kunne ikke oppdatere fase.': 'Could not update stage.',
  'Kunne ikke slette.': 'Could not delete.',
  'Aktiviteten er lagret.': 'Activity saved.',
  'Vektet: 0,00 kr': 'Weighted: NOK 0.00',

  // --- /lager/ ---
  'Hold løpende oversikt over varebeholdning og lagerverdi (konto 1460) med vektet gjennomsnitt eller FIFO, send innkjøpsordrer til leverandører, registrer varemottak og bokfør varetelling mot 4300 og 1460.':
    'Maintain a continuous overview of stock levels and inventory valuation (account 1460) using weighted average cost or FIFO, send purchase orders to suppliers, record goods receipts, and post stocktakes against accounts 4300 and 1460.',
  'Henter lagerbeholdning og innkjøpsordrer …': 'Loading inventory and purchase orders …',
  'Nøkkeltall for lager': 'Inventory metrics',
  'Lagerverdi (1460)': 'Inventory value (1460)',
  Lagersteder: 'Warehouses',
  'Lagerførte varer': 'Tracked items',
  'Lav beholdning': 'Low stock',
  'Rollen din lar deg se lagerbeholdning, innkjøpsordrer og laste ned PDF-er, men ikke registrere bevegelser eller varetelling.':
    'Your role allows you to view stock levels, purchase orders, and download PDFs, but not record movements or stocktakes.',
  'Lagerbeholdning og verdsettelse': 'Stock levels & valuation',
  'Beholdning beregnes fortløpende fra lagerbevegelser. Produkter opprettes i':
    'Stock levels are calculated continuously from inventory movements. Create products in',
  'Filtrer på lagersted': 'Filter by warehouse',
  'Vis kun lav beholdning': 'Show low stock only',
  'Last ned plukkliste (PDF)': 'Download pick list (PDF)',
  Lager: 'Warehouse',
  'Lokasjon / strekkode': 'Location / barcode',
  Beholdning: 'On hand',
  Bestillingspunkt: 'Reorder point',
  Enhetskost: 'Unit cost',
  Lagerverdi: 'Stock value',
  'Ingen lagerførte varer ennå. Opprett et lagersted og registrer første varemottak eller lagerbevegelse nedenfor.':
    'No tracked inventory items yet. Create a warehouse and record your first goods receipt or stock movement below.',
  'Lagerinnstillinger per produkt': 'Stock settings per product',
  Verdsettelsesmetode: 'Valuation method',
  'Vektet gjennomsnitt': 'Weighted average',
  'FIFO (først inn, først ut)': 'FIFO (first in, first out)',
  Hylleplass: 'Bin location',
  'F.eks. A-02-1': 'E.g. A-02-1',
  'Strekkode (EAN / GTIN)': 'Barcode (EAN / GTIN)',
  'Følg lagerbeholdning for produktet': 'Track inventory for this product',
  'Registrer bevegelse eller overføring': 'Record movement or transfer',
  'Varemottak (+)': 'Goods receipt (+)',
  'Uttak (-)': 'Stock issue (-)',
  'Salg (-)': 'Sale (-)',
  'Justering (+/-)': 'Adjustment (+/-)',
  'Overføring mellom lager': 'Warehouse transfer',
  Lagersted: 'Warehouse',
  'Til lagersted': 'Destination warehouse',
  'Enhetskost (kr)': 'Unit cost (NOK)',
  'Referanse / batch': 'Reference / batch',
  'Følgeseddel eller årsak': 'Delivery note or reason',
  'Registrer bevegelse': 'Record movement',
  'Nytt lagersted': 'New warehouse',
  HOVED: 'MAIN',
  'Hovedlager Oslo': 'Main Warehouse Oslo',
  'Industriveien 10, 0665 Oslo': 'Industriveien 10, 0665 Oslo, Norway',
  Standardlager: 'Default warehouse',
  'Opprett lagersted': 'Create warehouse',
  'Ingen lagersteder registrert ennå.': 'No warehouses registered yet.',
  'Innkjøpsordrer og varemottak': 'Purchase orders & goods receipts',
  'Lag innkjøpsordrer til leverandører, last ned PDF og registrer mottak rett inn på lageret.':
    'Create purchase orders for suppliers, download PDFs, and receive goods straight into stock.',
  'Ny innkjøpsordre': 'New purchase order',
  Mottakslager: 'Receiving warehouse',
  Ordredato: 'Order date',
  'Forventet levering (valgfritt)': 'Expected delivery (optional)',
  Leveringsinstruks: 'Delivery instructions',
  'Opprett innkjøpsordre': 'Create purchase order',
  'Registrer varemottak': 'Record goods receipt',
  Mottaksdato: 'Receipt date',
  'Referanse (følgeseddel)': 'Reference (delivery note)',
  'Batchnummer (valgfritt)': 'Batch number (optional)',
  'Bekreft varemottak': 'Confirm goods receipt',
  Forventet: 'Expected',
  'Ingen innkjøpsordrer opprettet ennå.': 'No purchase orders created yet.',
  'Varetelling og bokføring (1460 / 4300)': 'Stocktake & ledger posting (1460 / 4300)',
  'Registrer fysisk talt beholdning mot bokført lager. Avvik lagres som varetellingsbevegelser og kan bokføres direkte som balansert bilag mellom 1460 Varelager og 4300 Varekostnad i journalen LAGER.':
    'Record physically counted stock against book inventory. Variances are saved as stocktake movements and can be posted directly as a balanced journal entry between 1460 Inventory and 4300 Cost of goods sold in the LAGER journal.',
  Telledato: 'Count date',
  'Varetelling 31.12': 'Stocktake 31 Dec',
  'Fyll inn fra lagerbeholdning': 'Pre-fill from current stock',
  'Legg til produktlinje': 'Add product line',
  'Bokfør beholdningsendring i regnskapet (konto 1460 / 4300)':
    'Post inventory change to the ledger (account 1460 / 4300)',
  'Fullfør varetelling': 'Complete stocktake',
  'Resultat av varetelling': 'Stocktake results',
  Talt: 'Counted',
  'Avvik antall': 'Qty variance',
  'Avvik verdi (kr)': 'Value variance (NOK)',
  // Dynamic /lager/ strings
  'Alle lagersteder': 'All warehouses',
  'Velg leverandør …': 'Select supplier …',
  'Valgfritt produkt …': 'Optional product …',
  Varebeskrivelse: 'Item description',
  'Talt antall': 'Counted qty',
  'Tomt på lager': 'Out of stock',
  'På lager': 'In stock',
  'Delvis mottatt': 'Partially received',
  Kansellert: 'Cancelled',
  Kanseller: 'Cancel',
  'Plukkliste PDF': 'Pick list PDF',
  'Sett standard': 'Set default',
  'Marker sendt': 'Mark as sent',
  'Mottar nå': 'Receiving now',
  Varemottak: 'Goods receipt',
  Salg: 'Sale',
  Justering: 'Adjustment',
  Varetelling: 'Stocktake',
  Overføring: 'Transfer',
  'Ingen regnskapsføring opprettet.': 'No accounting entry created.',
  'Lagerinnstillinger er lagret.': 'Inventory settings saved.',
  'Lagerbevegelse er registrert.': 'Stock movement recorded.',
  'Overføring mellom lagersteder er registrert.': 'Transfer between warehouses recorded.',
  'Varetellingen er fullført.': 'Stocktake completed.',
  'Opprett minst ett lagersted før du laster ned plukkliste.':
    'Create at least one warehouse before downloading a pick list.',
  'Kunne ikke fullføre varetelling.': 'Could not complete stocktake.',
  'Kunne ikke hente lagerdata.': 'Could not load inventory data.',
  'Kunne ikke kansellere.': 'Could not cancel.',
  'Kunne ikke lagre innstillinger.': 'Could not save settings.',
  'Kunne ikke laste ned PDF.': 'Could not download PDF.',
  'Kunne ikke laste ned plukkliste.': 'Could not download pick list.',
  'Kunne ikke oppdatere status.': 'Could not update status.',
  'Kunne ikke oppdatere.': 'Could not update.',
  'Kunne ikke opprette innkjøpsordre.': 'Could not create purchase order.',
  'Kunne ikke opprette lagersted.': 'Could not create warehouse.',
  'Kunne ikke overføre varer.': 'Could not transfer items.',
  'Kunne ikke registrere bevegelse.': 'Could not record movement.',
  'Kunne ikke registrere varemottak.': 'Could not record goods receipt.',

  // --- /avtaler/ ---
  'Avtaler, utleie og kontrollskjemaer | Myntos': 'Contracts, leases & checklists | Myntos',
  'Avtaler, utleie og kontrollskjemaer': 'Contracts, leases & checklists',
  'Samle bedriftens avtaler med varsler før oppsigelsesfrist, administrer utleieforhold med KPI-justering og månedlig husleiefakturering, og gjennomfør HMS- og kontrollskjemaer med signering.':
    'Keep all company contracts in one place with notice-deadline alerts, manage property leases with CPI rent indexation and monthly rent invoicing, and complete HSE and control checklists with sign-off.',
  'Henter avtaler, utleie og kontrollskjemaer …': 'Loading contracts, leases, and checklists …',
  Avtalearkiv: 'Contract archive',
  'Utleieregister (husleie)': 'Lease register (rent)',
  'HMS og kontrollskjemaer': 'HSE & checklists',
  'Hold oversikt over leverandøravtaler, lisenser, forsikringer og leieavtaler. Myntos varsler når oppsigelsesfristen nærmer seg.':
    'Track supplier agreements, licences, insurance policies, and leases. Myntos alerts you as notice deadlines approach.',
  'Ny avtale': 'New contract',
  'Registrer ny avtale': 'Register new contract',
  Avtaletittel: 'Contract title',
  'F.eks. Kontorleie eller ERP-lisens': 'E.g. Office lease or ERP licence',
  'Sluttdato / fornyelsesdato (valgfritt)': 'End date / renewal date (optional)',
  'Oppsigelsesfrist (dager)': 'Notice period (days)',
  'Årlig avtaleverdi (NOK, valgfritt)': 'Annual contract value (NOK, optional)',
  'F.eks. 120 000': 'E.g. 120,000',
  'Fornyes automatisk dersom avtalen ikke sies opp før fristen':
    'Automatically renews unless terminated before the notice deadline',
  'Lagre avtale': 'Save contract',
  Avtale: 'Contract',
  'Årlig verdi': 'Annual value',
  'Ingen avtaler registrert ennå.': 'No contracts registered yet.',
  Utleieregister: 'Lease register',
  'Registrer utleieobjekter, følg depositum og KPI-basis, kjør KPI-justering (husleieloven § 4-2) og generer månedlige utkast til husleiefakturaer med ett klikk.':
    'Register rental properties, track deposits and CPI base indices, run CPI rent indexation (Tenancy Act § 4-2), and generate monthly draft rent invoices in one click.',
  'Nytt leieforhold': 'New lease',
  'Opprett husleiefakturaer': 'Create rent invoices',
  Faktureringsår: 'Billing year',
  Faktureringsmåned: 'Billing month',
  'Registrer nytt leieforhold': 'Register new lease',
  'Eiendom / adresse': 'Property / address',
  'F.eks. Storgata 10': 'E.g. Storgata 10',
  'Lokale / enhet': 'Premises / unit',
  'F.eks. 3. etasje kontor': 'E.g. 3rd floor office',
  'Leietaker (kunde)': 'Tenant (customer)',
  'Månedlig husleie eks. mva. (NOK)': 'Monthly rent excl. VAT (NOK)',
  'Felleskostnader per måned (NOK)': 'Monthly common costs (NOK)',
  'Depositum (NOK)': 'Security deposit (NOK)',
  'Depositumskonto (11 siffer, valgfritt)': 'Deposit account (11 digits, optional)',
  'KPI-basisindeks (SSB)': 'CPI base index (Statistics Norway)',
  'Frivillig registrert utleie av næringseiendom (25 % mva., mval. § 2-3)':
    'Voluntarily VAT-registered commercial property lease (25% VAT, VAT Act § 2-3)',
  'Lagre leieforhold': 'Save lease',
  'KPI-justering av husleie': 'CPI rent indexation',
  'Ny KPI-indeks (SSB)': 'New CPI index (Statistics Norway)',
  'F.eks. 136,50': 'E.g. 136.50',
  'Andel av KPI-endring (%)': 'Share of CPI change (%)',
  'Beregn ny leie': 'Calculate new rent',
  'Bruk ny husleie': 'Apply new rent',
  'Eiendom og enhet': 'Property & unit',
  Leietaker: 'Tenant',
  'Husleie / mnd': 'Rent / month',
  Felleskostnad: 'Common costs',
  'KPI-basis': 'CPI base',
  'Ingen leieforhold registrert ennå. Leietakere legges til som kunder under':
    'No leases registered yet. Add tenants as customers under',
  'Dokumenter vernerunder, kvalitetskontroller og avvik etter internkontrollforskriften § 5. Start fra norsk HMS-mal eller lag eget skjema.':
    'Document safety inspections, quality checks, and non-conformities under the Internal Control Regulations § 5. Start from a Norwegian HSE template or create your own checklist.',
  'Opprett HMS-vernerunde (mal)': 'Create HSE safety walk (template)',
  'Nytt kontrollskjema': 'New checklist',
  'Opprett eget kontrollskjema': 'Create custom checklist',
  'F.eks. Sluttkontroll leveranse': 'E.g. Final delivery inspection',
  Skjematype: 'Checklist type',
  'Kontrollpunkter (ett punkt per linje)': 'Checkpoints (one per line)',
  'Skriv hvert kontrollpunkt på egen linje …': 'Write each checkpoint on a separate line …',
  'Opprett skjema': 'Create checklist',
  'Ingen kontrollskjemaer opprettet ennå.': 'No checklists created yet.',
  // Dynamic /avtaler/ strings
  Husleie: 'Property lease',
  Forsikring: 'Insurance',
  'Lisens / IT': 'Licence / IT',
  'Finans / lån': 'Finance / loan',
  Annet: 'Other',
  'Utløper snart': 'Expiring soon',
  Oppsagt: 'Terminated',
  Utløpt: 'Expired',
  'Oppsigelsesfrist passert': 'Notice deadline passed',
  'Haster (≤ 30 dager)': 'Urgent (≤ 30 days)',
  'Kommer snart': 'Coming up',
  'HMS / vernerunde': 'HSE / safety walk',
  Kvalitetskontroll: 'Quality control',
  Sjekkliste: 'Checklist',
  Avviksbehandling: 'Non-conformity handling',
  'Godkjent og signert': 'Approved & signed',
  'Avvik lukket': 'Non-conformity closed',
  Avvik: 'Non-conformity',
  'Ikke relevant': 'Not applicable',
  Januar: 'January',
  Februar: 'February',
  Mars: 'March',
  Juni: 'June',
  Juli: 'July',
  Oktober: 'October',
  Desember: 'December',
  'Marker oppsagt': 'Mark terminated',
  '25 % (frivillig reg.)': '25% (voluntarily reg.)',
  Unntatt: 'Exempt',
  'KPI-juster': 'CPI adjust',
  'Navn på den som signerer': 'Name of signer',
  'Skriv inn navn på den som signerer.': 'Enter the name of the signer.',
  'Signer kontrollskjema': 'Sign checklist',
  'Kontrollskjemaet er signert.': 'Checklist signed.',
  'Avtalen er lagret.': 'Contract saved.',
  'Leieforholdet er opprettet.': 'Lease created.',
  'Standard HMS-vernerunde er opprettet.': 'Standard HSE safety walk created.',
  'Kontrollskjemaet er opprettet.': 'Checklist created.',
  'Frist i dag': 'Deadline today',
  'Passert for 1 dag siden': 'Passed 1 day ago',
  'Klarte ikke å beregne KPI-justering.': 'Could not calculate CPI adjustment.',
  'Klarte ikke å bruke KPI-justering.': 'Could not apply CPI adjustment.',
  'Klarte ikke å lagre avtalen.': 'Could not save the contract.',
  'Klarte ikke å lagre leieforholdet.': 'Could not save the lease.',
  'Klarte ikke å laste avtalesiden.': 'Could not load the contracts page.',
  'Klarte ikke å opprette HMS-mal.': 'Could not create the HSE template.',
  'Klarte ikke å opprette husleiefakturaer.': 'Could not create rent invoices.',
  'Klarte ikke å opprette kontrollskjemaet.': 'Could not create the checklist.',
  'Klarte ikke å signere skjemaet.': 'Could not sign the checklist.',

  // --- /forening/ ---
  'Lag og forening | Myntos': 'Associations & nonprofits | Myntos',
  'Lag og forening': 'Associations & nonprofits',
  Regnskap: 'Accounting',
  'Hold oversikt over medlemmer, opprett utkast til kontingentfakturaer uten mva. med ett klikk, registrer gaver med automatisk gaveinnberetning (500 kr minstegrense / 25 000 kr maks fradrag) og beregn momskompensasjon etter forenklet modell.':
    'Manage members, create VAT-exempt membership dues draft invoices in one click, record donations with automatic tax reporting (NOK 500 threshold / NOK 25,000 max deduction), and calculate VAT compensation under the simplified model.',
  'Henter foreningsregisteret …': 'Loading association register …',
  'Nøkkeltall for foreningen': 'Association metrics',
  'Aktive medlemmer': 'Active members',
  'Årlig kontingentgrunnlag': 'Annual dues basis',
  'Innberetningspliktige gaver': 'Reportable donations',
  'Beregnet momskompensasjon': 'Estimated VAT compensation',
  'Medlemsregister og kontingent': 'Member register & dues',
  'Registrer medlemmer og årskontingent. Samlefakturering oppretter kundekort ved behov og lager fakturautkast med mva-kode 0 (unntatt merverdiavgift).':
    'Register members and annual dues. Batch invoicing creates customer records as needed and generates draft invoices with VAT code 0 (VAT exempt).',
  'Nytt medlem': 'New member',
  'Opprett kontingentfakturaer': 'Create dues invoices',
  'Registrer nytt medlem': 'Register new member',
  'Medlemsnummer (valgfritt)': 'Member number (optional)',
  'Lages automatisk (M-0001)': 'Auto-generated (M-0001)',
  Medlemskategori: 'Membership tier',
  'Årskontingent (NOK)': 'Annual dues (NOK)',
  'Innmeldt dato': 'Join date',
  'Lagre medlem': 'Save member',
  Årskontingent: 'Annual dues',
  'Ingen medlemmer registrert ennå.': 'No members registered yet.',
  'Gaveregister og gaveinnberetning (skatteloven § 6-50)':
    'Donation register & tax reporting (Tax Act § 6-50)',
  'Minstegrense 500 kr og maksimalt skattefradrag 25 000 kr per giver for 2026. 11-sifrede fødselsnumre maskeres automatisk før lagring.':
    'Minimum threshold NOK 500 and maximum tax deduction NOK 25,000 per donor for 2026. 11-digit national ID numbers are masked automatically before saving.',
  'Registrer gave': 'Record donation',
  'Registrer mottatt gave': 'Record received donation',
  'Givers navn': 'Donor name',
  'Org.nr. eller fødselsnummer (maskeres automatisk)':
    'Org. no. or national ID (masked automatically)',
  '9 siffer org.nr. eller maskert ID': '9-digit org. no. or masked ID',
  Gavedato: 'Donation date',
  'Fradragsberettiget gave (skal med i gaveinnberetning)':
    'Tax-deductible donation (include in donor tax report)',
  'Lagre gave': 'Save donation',
  'Årlig oppsummering per giver (gaveinnberetning)': 'Annual summary per donor (tax reporting)',
  Giver: 'Donor',
  'ID / org.nr.': 'ID / org. no.',
  Gaver: 'Donations',
  'Totalt gitt': 'Total donated',
  Kvalifiserer: 'Qualifies',
  'Fradrag (maks 25 000 kr)': 'Deduction (max NOK 25,000)',
  'Registrerte enkeltgaver i valgt år': 'Individual donations recorded in selected year',
  Fradragsberettiget: 'Tax-deductible',
  'Ingen gaver registrert i valgt år.': 'No donations recorded in the selected year.',
  'Momskompensasjon – forenklet modell': 'VAT compensation – simplified model',
  'Beregner søknadsgrunnlag fra bokførte driftskostnader (ekskl. avskrivninger). Minstegrense 100 000 kr; sats 8 % opp til 7 000 000 kr og 6 % over 7 000 000 kr.':
    'Calculates the application basis from posted operating expenses (excl. depreciation). Minimum threshold NOK 100,000; rate 8% up to NOK 7,000,000 and 6% above NOK 7,000,000.',
  'Fradragsposter (f.eks. tilskudd/ikke-frivillig del, NOK)':
    'Deductions (e.g. grants / non-voluntary share, NOK)',
  'Overstyr driftskostnader (valgfritt – tomt bruker regnskapet)':
    'Override operating expenses (optional – blank uses ledger)',
  'Hentes automatisk fra regnskapet': 'Fetched automatically from the ledger',
  'Beregn momskompensasjon': 'Calculate VAT compensation',
  // Dynamic /forening/ strings
  'Mangler ID': 'Missing ID',
  Ordinær: 'Standard',
  'Ja (≥ 500 kr)': 'Yes (≥ NOK 500)',
  'Nei (< 500 kr)': 'No (< NOK 500)',
  'Medlemmet er registrert.': 'Member registered.',
  'Gaven er registrert.': 'Donation recorded.',
  'Klarte ikke å beregne momskompensasjon.': 'Could not calculate VAT compensation.',
  'Klarte ikke å lagre gaven.': 'Could not save the donation.',
  'Klarte ikke å lagre medlem.': 'Could not save member.',
  'Klarte ikke å laste foreningssiden.': 'Could not load the associations page.',
  'Klarte ikke å laste ned CSV.': 'Could not download CSV.',
  'Klarte ikke å laste ned XML.': 'Could not download XML.',
  'Klarte ikke å opprette kontingentfakturaer.': 'Could not create dues invoices.',

  // --- /klimaregnskap/ ---
  'Klimaregnskap og ESG | Myntos': 'Climate accounting & ESG | Myntos',
  'Klimaregnskap og ESG (VSME)': 'Climate accounting & ESG (VSME)',
  'Last ned VSME PDF': 'Download VSME PDF',
  'Få oversikt over virksomhetens klimagassutslipp i Scope 1, 2 og 3 etter GHG-protokollen og EFRAG VSME. Regnskapsbaserte utslippsfaktorer per NS 4102-konto kombineres med egne aktivitetsmålinger (kWh, drivstoff og reiser).':
    'Track your business greenhouse gas emissions across Scope 1, 2, and 3 in line with the GHG Protocol and EFRAG VSME. Spend-based emission factors per NS 4102 account are combined with your own activity measurements (kWh, fuel, and travel).',
  'Beregner klimaregnskapet …': 'Calculating climate accounts …',
  'Nøkkeltall for klimagassutslipp': 'Greenhouse gas emission metrics',
  'Scope 1 (direkte)': 'Scope 1 (direct)',
  '0,00 kg CO2e': '0.00 kg CO2e',
  'Scope 2 (energi)': 'Scope 2 (energy)',
  'Scope 3 (verdikjede)': 'Scope 3 (value chain)',
  'Totalt utslipp': 'Total emissions',
  '0,000 t CO2e': '0.000 t CO2e',
  Utslippsintensitet: 'Emissions intensity',
  'kg CO2e per MNOK omsetning': 'kg CO2e per MNOK revenue',
  'Aktivitetsbaserte målinger (kWh, drivstoff, km)':
    'Activity-based measurements (kWh, fuel, km)',
  'Legg inn faktiske måledata fra strømregning, drivstofforbruk eller tjenestereiser. CO2e beregnes automatisk med norske standardfaktorer dersom du lar CO2e-feltet stå tomt.':
    'Enter actual metered data from electricity bills, fuel usage, or business travel. CO2e is calculated automatically using Norwegian standard factors if you leave the CO2e field blank.',
  'Registrer aktivitet': 'Record activity',
  'Ny aktivitetsregistrering': 'New activity entry',
  'Enhet / aktivitetstype': 'Unit / activity type',
  Scope: 'GHG scope',
  'F.eks. Strømforbruk hovedkontor': 'E.g. Head office electricity use',
  'Direkte kg CO2e (valgfritt – beregnes automatisk)':
    'Direct kg CO2e (optional – calculated automatically)',
  'La stå tomt for standardfaktor': 'Leave blank for standard factor',
  'Utslipp (kg CO2e)': 'Emissions (kg CO2e)',
  'Ingen aktivitetsbaserte målinger lagt inn for valgt år ennå.':
    'No activity-based measurements entered for the selected year yet.',
  'Regnskapsbasert utslipp per NS 4102-konto': 'Spend-based emissions per NS 4102 account',
  'Beregnet automatisk fra bokførte kostnader i valgt regnskapsår (ekskl. mva., lønn og avskrivninger).':
    'Calculated automatically from posted expenses in the selected financial year (excl. VAT, payroll, and depreciation).',
  'Kostnad NOK': 'Expense (NOK)',
  'Faktor (kg / 1 000 kr)': 'Factor (kg / NOK 1,000)',
  'Ingen bokførte kostnader med utslippsfaktor funnet for valgt år.':
    'No posted expenses with an emission factor found for the selected year.',
  // Dynamic /klimaregnskap/ strings
  Strøm: 'Electricity',
  Fjernvarme: 'District heating',
  Drivstoff: 'Fuel',
  'Drivstoff (diesel)': 'Fuel (diesel)',
  'Drivstoff (bensin)': 'Fuel (petrol)',
  'Kjøring / bil': 'Driving / car',
  Flyreiser: 'Air travel',
  'Tog / kollektiv': 'Train / public transit',
  Hotell: 'Hotel',
  'Direkte måling': 'Direct measurement',
  'Strøm (kWh)': 'Electricity (kWh)',
  'Diesel (liter)': 'Diesel (litres)',
  'Bensin (liter)': 'Petrol (litres)',
  'Bil (km)': 'Car (km)',
  'Fly (km)': 'Flight (km)',
  'Direkte (kg CO2e)': 'Direct (kg CO2e)',
  'Oppgi en gyldig mengde (maks 3 desimaler).': 'Enter a valid quantity (up to 3 decimal places).',
  'Aktivitetsdata er lagret.': 'Activity data saved.',
  'Klarte ikke å lagre aktivitetsdata.': 'Could not save activity data.',
  'Klarte ikke å laste klimaregnskapet.': 'Could not load climate accounts.',
  'Klarte ikke å laste ned VSME PDF.': 'Could not download VSME PDF.',

  // --- /konsern/ ---
  'Konsolider resultatregnskap og balanse på tvers av mor- og datterselskap med elimineringer, lag mellombalanse (aksjeloven § 8-2a) som PDF, generer RF-1321 XML og beregn SkatteFUNN, konsernbidrag, rentebegrensning og DA/ANS deltakerfastsetting.':
    'Consolidate income statements and balance sheets across parent and subsidiary companies with eliminations, generate interim balance sheets (Companies Act § 8-2a) as PDF, export RF-1321 XML, and calculate SkatteFUNN R&D tax credits, group contributions, interest deduction limitations, and DA/ANS partnership tax allocations.',
  'Henter konsern og skatteoppsett …': 'Loading group consolidation & tax setup …',
  Konsernregnskap: 'Group consolidation',
  SkatteFUNN: 'SkatteFUNN (R&D)',
  Konsernbidrag: 'Group contribution',
  Rentebegrensning: 'Interest limitation',
  Mellombalanse: 'Interim balance sheet',
  'DA/ANS deltakerfastsetting': 'DA/ANS partnership tax',
  Konsernstruktur: 'Group structure',
  'Velg et konsern eller opprett et nytt. Konsolidering krever at du har lesetilgang til alle selskaper i konsernet.':
    'Select a group or create a new one. Consolidation requires read access to all companies in the group.',
  'Nytt konsern': 'New group',
  'Opprett nytt konsern': 'Create new group',
  'Navn på konsernet': 'Group name',
  'F.eks. Fjord Holding Konsern': 'E.g. Fjord Holding Group',
  'Opprett konsern': 'Create group',
  'Ingen konsern er opprettet for dette selskapet ennå.':
    'No group has been created for this company yet.',
  'Valgt konsern': 'Selected group',
  'Kjør konsolidering': 'Run consolidation',
  'Slett konsern': 'Delete group',
  'Selskaper i konsernet': 'Companies in the group',
  'Legg til selskap i konsernet': 'Add company to group',
  'Alle selskapene du har tilgang til er allerede med i dette konsernet.':
    'All companies you have access to are already part of this group.',
  'Selskap du har tilgang til': 'Company you have access to',
  Datterselskap: 'Subsidiary',
  Morselskap: 'Parent company',
  'Eierandel (%)': 'Ownership share (%)',
  'Konsernelimineringer for valgt år': 'Group eliminations for selected year',
  'Legg til elimineringslinje': 'Add elimination line',
  'Kontonummer (NS 4102)': 'Account number (NS 4102)',
  'F.eks. 3000 eller 1550': 'E.g. 3000 or 1550',
  'F.eks. Internt salg mellom mor og datter':
    'E.g. Intercompany sale between parent and subsidiary',
  'Debet (NOK)': 'Debit (NOK)',
  'Kredit (NOK)': 'Credit (NOK)',
  'Legg til eliminering': 'Add elimination',
  'Konsernets årsresultat': 'Consolidated net profit',
  'Majoritetens andel resultat': 'Controlling interest share',
  'Minoritetsinteresser resultat': 'Non-controlling interest share',
  'Konsernets egenkapital': 'Consolidated equity',
  'Elimineringslinjene balanserer ikke (sum debet er ulik sum kredit). Legg inn motpost så konsernbalansen stemmer.':
    'Elimination entries do not balance (total debits do not equal total credits). Add an offsetting entry so the consolidated balance sheet balances.',
  'Konsernets resultatregnskap': 'Consolidated income statement',
  'Sum selskaper': 'Sum of companies',
  Elimineringer: 'Eliminations',
  Konsern: 'Consolidated',
  'Konsernets balanse': 'Consolidated balance sheet',
  'SkatteFUNN-beregning (skatteloven § 16-40)': 'SkatteFUNN R&D tax credit (Tax Act § 16-40)',
  '19 % skattefradrag på godkjente FoU-kostnader inntil 25 000 000 kr per år. Intern timesats begrenses til 700 kr/time og 1 850 timer per ansatt.':
    '19% tax credit on approved R&D expenses up to NOK 25,000,000 per year. Internal hourly rate is capped at NOK 700/hour and 1,850 hours per employee.',
  'Prosjektnummer (Forskningsrådet)': 'Project number (Research Council)',
  'F.eks. 345678': 'E.g. 345678',
  'Interne FoU-timer totalt': 'Total internal R&D hours',
  'Antall ansatte på prosjektet': 'Number of employees on project',
  'Intern timesats (maks 700 kr)': 'Internal hourly rate (max NOK 700)',
  'Innkjøpt FoU (NOK)': 'External R&D costs (NOK)',
  'Andre direkte prosjektkostnader (NOK)': 'Other direct project costs (NOK)',
  'Annen offentlig støtte (NOK)': 'Other public grants (NOK)',
  'Beregn og lagre SkatteFUNN': 'Calculate & save SkatteFUNN',
  'Konsernbidrag (skatteloven §§ 10-2 til 10-4)': 'Group contribution (Tax Act §§ 10-2 to 10-4)',
  'Beregner skatteeffekt (22 %) ved konsernbidrag med og uten skatteeffekt, samt balansert bilagsforslag etter NS 4102.':
    'Calculates tax impact (22%) for group contributions with and without tax effect, along with a balanced NS 4102 journal entry proposal.',
  'Avgitt konsernbidrag (giver)': 'Group contribution given (contributor)',
  'Mottatt konsernbidrag (mottaker)': 'Group contribution received (recipient)',
  'Motpart (konsernselskap)': 'Counterparty (group company)',
  'F.eks. Datter Drift AS': 'E.g. Subsidiary Operations AS',
  'Beløp konsernbidrag (NOK)': 'Group contribution amount (NOK)',
  'Givers skattepliktige inntekt før bidrag (valgfritt)':
    "Contributor's taxable income before contribution (optional)",
  'La stå tomt for full dekning': 'Leave blank for full coverage',
  'Med skatteeffekt (22 %)': 'With tax effect (22%)',
  'Over 90 % eier- og stemmeandel ved årsslutt (§ 10-4)':
    'Over 90% ownership and voting share at year-end (§ 10-4)',
  'Beregn og lagre konsernbidrag': 'Calculate & save group contribution',
  'Rentebegrensning (skatteloven § 6-41)': 'Interest deduction limitation (Tax Act § 6-41)',
  'Kontrollerer 25 %-grensen mot skattemessig EBITDA, terskelbeløp (25 MNOK i konsern / 5 MNOK utenfor konsern) og balansebasert egenkapitalunntak.':
    'Checks the 25% cap against tax EBITDA, threshold amounts (NOK 25M in group / NOK 5M standalone), and the balance-sheet equity escape rule.',
  'Netto rentekostnader (NOK)': 'Net interest expense (NOK)',
  'Herav renter til nærstående (NOK)': 'Of which related-party interest (NOK)',
  'Skattemessig EBITDA (NOK)': 'Tax EBITDA (NOK)',
  'Egenkapitalandel selskap % (valgfritt unntak)': 'Company equity ratio % (optional escape rule)',
  'F.eks. 38,5': 'E.g. 38.5',
  'Egenkapitalandel konsern % (valgfritt unntak)': 'Group equity ratio % (optional escape rule)',
  'F.eks. 40,0': 'E.g. 40.0',
  'Selskapet inngår i konsern (terskel 25 MNOK)': 'Company is part of a group (NOK 25M threshold)',
  'Beregn og lagre rentebegrensning': 'Calculate & save interest limitation',
  'Mellombalanse (aksjeloven § 8-2a)': 'Interim balance sheet (Companies Act § 8-2a)',
  'Resultatregnskap hittil i år og balanse per valgt dato med veiledende beregning av fri egenkapital og signaturlinjer for styret.':
    'Year-to-date income statement and balance sheet as of the chosen date, with indicative distributable equity calculation and board signature lines.',
  'Vis mellombalanse': 'Show interim balance sheet',
  'Last ned mellombalanse PDF': 'Download interim balance sheet PDF',
  'Resultat hittil i år': 'Net profit YTD',
  'Estimert fri egenkapital': 'Estimated distributable equity',
  Balansepost: 'Balance sheet item',
  'Beløp NOK': 'Amount (NOK)',
  'RF-1321 – Betalinger til selvstendig næringsdrivende':
    'RF-1321 – Payments to self-employed contractors',
  'Oppsummerer bokførte honorarer og tjenestekjøp (eks. mva.) per leverandør for valgt år og eksporterer RF-1321 XML klar for Altinn (skatteforvaltningsloven § 7-10).':
    'Summarises posted fees and service purchases (excl. VAT) by supplier for the selected year and exports Altinn-ready RF-1321 XML (Tax Administration Act § 7-10).',
  'Oppdater oversikt': 'Refresh overview',
  'Last ned RF-1321 XML': 'Download RF-1321 XML',
  'Utbetalt eks. mva.': 'Paid excl. VAT',
  'Ingen kostnadsbilag koblet mot leverandørparter i valgt år.':
    'No expense vouchers linked to suppliers in the selected year.',
  'DA / ANS deltakerfastsetting (RF-1215-hjelper)':
    'DA / ANS partnership tax allocation (RF-1215 helper)',
  'Fordeler skattepliktig resultat, netto formue og uttak mellom deltakerne etter eierandel (må summere til 100 %), med skjerming og oppjusteringsfaktor 1,72 (2026).':
    'Allocates taxable profit, net wealth, and withdrawals among partners by ownership share (must sum to 100%), including shielding deduction and upward adjustment factor 1.72 (2026).',
  'Selskapets skattepliktige resultat (NOK)': 'Partnership taxable profit (NOK)',
  'Selskapets netto formue (NOK)': 'Partnership net wealth (NOK)',
  'Skjermingsrente (%)': 'Shielding interest rate (%)',
  Deltakere: 'Partners',
  'Legg til deltaker': 'Add partner',
  'Beregn og lagre fordeling': 'Calculate & save allocation',
  // Dynamic /konsern/ strings
  'Ingen elimineringer registrert for dette året.': 'No eliminations recorded for this year.',
  'Selskapet er lagt til i konsernet.': 'Company added to the group.',
  'Elimineringslinje lagt til.': 'Elimination line added.',
  'SkatteFUNN-beregningen er lagret.': 'SkatteFUNN calculation saved.',
  'Konsernbidrag er lagret.': 'Group contribution saved.',
  'Rentebegrensning er lagret.': 'Interest limitation saved.',
  'Deltakerfastsetting er lagret.': 'Partnership tax allocation saved.',
  'Beregning oppdatert.': 'Calculation updated.',
  'Fordeling beregnet.': 'Allocation calculated.',
  Deltaker: 'Partner',
  Resultatandel: 'Profit share',
  Formuesandel: 'Wealth share',
  Uttak: 'Withdrawals',
  'Estimert skatt': 'Estimated tax',
  'Eierandel %': 'Ownership %',
  'Uttak (NOK)': 'Withdrawals (NOK)',
  Skjermingsgrunnlag: 'Shielding basis',
  'Klarte ikke å beregne SkatteFUNN.': 'Could not calculate SkatteFUNN.',
  'Klarte ikke å beregne deltakerfastsetting.': 'Could not calculate partnership tax allocation.',
  'Klarte ikke å beregne konsernbidrag.': 'Could not calculate group contribution.',
  'Klarte ikke å beregne rentebegrensning.': 'Could not calculate interest limitation.',
  'Klarte ikke å fjerne selskapet.': 'Could not remove the company.',
  'Klarte ikke å hente RF-1321-oversikt.': 'Could not load RF-1321 overview.',
  'Klarte ikke å hente mellombalansen.': 'Could not load the interim balance sheet.',
  'Klarte ikke å kjøre konsolidering.': 'Could not run consolidation.',
  'Klarte ikke å lagre eliminering.': 'Could not save elimination.',
  'Klarte ikke å laste konsern- og skattesiden.': 'Could not load the consolidation and tax page.',
  'Klarte ikke å laste ned PDF.': 'Could not download PDF.',
  'Klarte ikke å laste ned RF-1321 XML.': 'Could not download RF-1321 XML.',
  'Klarte ikke å laste ned mellombalanse PDF.': 'Could not download interim balance sheet PDF.',
  'Klarte ikke å legge til selskapet.': 'Could not add the company.',
  'Klarte ikke å opprette konsern.': 'Could not create group.',
  'Klarte ikke å slette elimineringen.': 'Could not delete the elimination.',
  'Klarte ikke å slette konsernet.': 'Could not delete the group.',

  // --- /avvikling/ ---
  'Avvikling, selvstendig årsoppgjør og migrering | Myntos':
    'Liquidation, standalone year-end & migration | Myntos',
  'Avvikling og bytte av program': 'Liquidation & switching software',
  'Følg lovpålagte steg ved oppløsning av aksjeselskap, gjennomfør selvstendig årsoppgjør fra SAF-T, eller ta med produkter, kunder, leverandører, fakturaserie og bilagsvedlegg fra et annet regnskapsprogram.':
    'Follow the statutory steps to dissolve a Norwegian limited company (AS), complete a standalone year-end closing from SAF-T, or migrate products, customers, suppliers, invoice numbering, and voucher attachments from another accounting program.',
  'Henter avvikling og migreringsverktøy …': 'Loading liquidation and migration tools …',
  'Avvikling, selvstendig årsoppgjør og migrering':
    'Liquidation, standalone year-end & migration',
  'Avvikling av AS': 'AS liquidation',
  'Selvstendig årsoppgjør (SAF-T)': 'Standalone year-end (SAF-T)',
  'Migrering og bytte': 'Migration & switching',
  'Kreditorvarsel (aksjeloven § 16-4 · 6 uker)':
    'Creditor notice (Companies Act § 16-4 · 6 weeks)',
  'Kreditorvarsel ikke startet': 'Creditor notice not started',
  'Steg for steg ved oppløsning (aksjeloven kap. 16)':
    'Step-by-step dissolution (Companies Act Ch. 16)',
  'Myntos sjekker automatisk om siste år er avsluttet, om forhåndsfastsetting er sendt, og om RF-1086 og mva-melding er registrert.':
    'Myntos automatically checks whether the final year is closed, whether advance tax assessment has been filed, and whether RF-1086 and the final VAT return are recorded.',
  'Oppdater avviklingssak': 'Update liquidation case',
  'Dato for oppløsningsvedtak': 'Date of dissolution resolution',
  'Dato for oppløsningsmelding til Brønnøysund':
    'Date dissolution notice filed with Brønnøysund',
  Milepæler: 'Milestones',
  'Styrevedtak om oppløsning signert': 'Board resolution on dissolution signed',
  'Generalforsamlingsvedtak (§ 16-1) signert': 'General meeting resolution (§ 16-1) signed',
  'Siste mva-melding levert og utmelding av MVA-registeret':
    'Final VAT return submitted and deregistered from VAT Register',
  'Årsavslutning og utdeling til aksjonærer gjennomført':
    'Year-end closing and distribution to shareholders completed',
  'Forhåndsfastsetting av skattemelding sendt': 'Advance tax assessment return submitted',
  'Aksjonærregisteroppgave (RF-1086) ved likvidasjon levert':
    'Shareholder register return (RF-1086) upon liquidation submitted',
  '5-års arkiv (SAF-T og bilag) eksportert og lagret':
    '5-year archive (SAF-T and vouchers) exported and stored',
  'Dato for slettemelding til Brønnøysund': 'Date striking-off notice filed with Brønnøysund',
  Notater: 'Notes',
  'Lagre avviklingssak': 'Save liquidation case',
  'Protokoller for oppløsning (PDF)': 'Dissolution minutes & resolutions (PDF)',
  'Last ned ferdig utfylte A4-maler med selskapsnavn, org.nr., datoer og aksjonærliste for signering.':
    'Download pre-filled A4 templates with company name, org. no., dates, and shareholder list ready for signing.',
  Møtested: 'Meeting location',
  'Møteleder / styreleder': 'Chair of meeting / Board chair',
  'Navn på styreleder': 'Name of board chair',
  Medundertegner: 'Co-signer',
  'Navn på medundertegner': 'Name of co-signer',
  'Last ned styrevedtak (PDF)': 'Download board resolution (PDF)',
  'Last ned generalforsamlingsprotokoll (PDF)': 'Download general meeting minutes (PDF)',
  'Status for selvstendig årsoppgjør': 'Standalone year-end status',
  'Bruk Myntos gratis som rent årsoppgjørsprogram: importer SAF-T fra ditt nåværende system, avslutt året og lever skattemelding, årsregnskap og RF-1086.':
    'Use Myntos for free as a standalone year-end tool: import SAF-T from your current system, close the year, and file your tax return, annual accounts, and RF-1086.',
  'Oppdater status': 'Refresh status',
  'Importer produkter fra CSV': 'Import products from CSV',
  'Støtter UTF-8 og Windows-1252 med semikolon eller komma (varenr, navn, enhet, pris, kostpris, mva, salgskonto).':
    'Supports UTF-8 and Windows-1252 with semicolon or comma delimiters (sku, name, unit, price, cost price, VAT, revenue account).',
  'Produktfil (CSV)': 'Product file (CSV)',
  'Forhåndsvis produkt-CSV': 'Preview product CSV',
  'Importer produkter': 'Import products',
  'Importer kunder og leverandører fra CSV': 'Import customers & suppliers from CSV',
  'Validerer organisasjonsnummer (modulus 11) og støtter blandede filer med kolonnen «type» (kunde/leverandor) samt landkode.':
    'Validates organisation numbers (modulus 11) and supports mixed files with a "type" column (kunde/leverandor) and country code.',
  'Standard partstype': 'Default party type',
  'Kunde-/leverandørfil (CSV)': 'Customer/supplier file (CSV)',
  'Forhåndsvis parter-CSV': 'Preview parties CSV',
  'Importer parter': 'Import parties',
  'Startnummer for fakturaserien': 'Starting invoice number',
  'Fortsett nummerserien fra ditt gamle program uten hull (bokføringsforskriften § 5-1-3). Serien kan bare flyttes fremover. Du finner den samme innstillingen under':
    'Continue the invoice number sequence from your previous program without gaps (Bookkeeping Regulations § 5-1-3). The sequence can only move forward. You can also find the same setting under',
  'Faktura → Innstillinger': 'Invoices → Settings',
  Nummerformat: 'Number format',
  'Årstall og løpenummer (f.eks. 2026-0001)': 'Year and sequence number (e.g. 2026-0001)',
  'Fortløpende nummer (f.eks. 1051)': 'Continuous sequence (e.g. 1051)',
  'Fakturanummeret er for høyt.': 'The invoice number is too high.',
  'Fortsett nummerserien fra ditt gamle program uten hull (bokføringsforskriften § 5-1-3). Serien kan bare flyttes fremover.':
    'Continue the invoice number sequence from your previous program without gaps (Bookkeeping Regulations § 5-1-3). The sequence can only move forward.',
  'Neste fakturanummer': 'Next invoice number',
  'F.eks. 1051': 'E.g. 1051',
  'Oppdater startnummer': 'Update starting number',
  'Importer og match bilagsvedlegg (ZIP)': 'Import & match voucher attachments (ZIP)',
  'Last opp ZIP med PDF-er og bilder fra Fiken, PowerOffice, Conta eller eAccounting. Matchende filer legges direkte på bilaget; resten lagres trygt i bilagsarkivet.':
    'Upload a ZIP archive of PDFs and images from Fiken, PowerOffice, Conta, or eAccounting. Matching files are attached directly to their vouchers; the rest are stored safely in the voucher archive.',
  'Tidligere program (valgfritt)': 'Previous program (optional)',
  'F.eks. Fiken': 'E.g. Fiken',
  'Bilagsarkiv (ZIP)': 'Voucher archive (ZIP)',
  'Forhåndsvis bilags-ZIP': 'Preview voucher ZIP',
  'Importer bilags-ZIP': 'Import voucher ZIP',
  // Dynamic /avvikling/ strings
  'Beregnes automatisk til 42 dager etter innsendt oppløsningsmelding.':
    'Calculated automatically as 42 days after filing the dissolution notice.',
  'Registrer datoen oppløsningsmeldingen ble sendt til Foretaksregisteret for å beregne 6-ukersfristen (42 dager) automatisk.':
    'Enter the date the dissolution notice was submitted to the Register of Business Enterprises to automatically calculate the 6-week (42-day) deadline.',
  'Kreditorfristen er utløpt': 'Creditor notice period has expired',
  'Du har ingen selskap å vise ennå.': 'You have no companies to show yet.',
  'Fullført (automatisk)': 'Completed (automatic)',
  Gjenstår: 'Remaining',
  'Gjelder ikke': 'Not applicable',
  'Gå til steg': 'Go to step',
  'Avviklingssaken ble oppdatert.': 'Liquidation case updated.',
  'Kunne ikke generere protokoll-PDF.': 'Could not generate minutes PDF.',
  'Kunne ikke hente status for selvstendig årsoppgjør.':
    'Could not load standalone year-end status.',
  'Kunne ikke importere parter-CSV.': 'Could not import parties CSV.',
  'Kunne ikke importere produkt-CSV.': 'Could not import product CSV.',
  'Kunne ikke lagre avviklingssaken.': 'Could not save the liquidation case.',
  'Kunne ikke laste siden.': 'Could not load the page.',
  'Kunne ikke lese bilags-ZIP.': 'Could not read the voucher ZIP.',
  'Kunne ikke oppdatere startnummeret.': 'Could not update the starting number.',
  'Oppgi et heltall på minst 1.': 'Enter a whole number of at least 1.',
  'Velg dato for oppløsningsvedtaket.': 'Select the date of the dissolution resolution.',
  'Velg en CSV-fil med kunder eller leverandører først.':
    'Select a CSV file with customers or suppliers first.',
  'Velg en ZIP-fil først.': 'Select a ZIP file first.',
  'Velg en produkt-CSV først.': 'Select a product CSV file first.',

  // Standalone self-hosted empty states (/ki/ and /analyse/)
  'Innebygd KI er ikke installert her': 'Built-in AI is not installed here',
  'Denne selvhostede installasjonen kjører kjernen i Myntos uten det valgfrie KI-tillegget. Du kan fortsatt koble din egen KI-agent (for eksempel Claude, ChatGPT eller en lokal MCP-klient) rett mot regnskapet via API og Remote MCP.':
    'This self-hosted installation runs the Myntos core without the optional AI add-on. You can still connect your own AI agent (such as Claude, ChatGPT, or a local MCP client) directly to the books via the API and Remote MCP.',
  'API og MCP-oppsett': 'API & MCP setup',
  'Guide til selvhosting': 'Self-hosting guide',
  'Analyse krever KI-tillegget': 'Analysis requires the AI add-on',
  'Denne selvhostede installasjonen kjører Myntos uten det valgfrie KI-tillegget. Alle regnskapsrapporter, budsjetter, likviditetsprognoser og avstemminger fungerer som vanlig.':
    'This self-hosted installation runs Myntos without the optional AI add-on. All statutory accounting reports, budgets, cash flow forecasts, and reconciliations work as normal.',
  'Åpne regnskapsrapporter': 'Open financial reports',
  Likviditet: 'Cash flow',
};

const bundle: TranslationBundle = {
  exact: EXACT,
  patterns: PATTERNS,
};

export default bundle;
