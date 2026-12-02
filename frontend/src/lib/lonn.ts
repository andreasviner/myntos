/**
 * Pure formatting and display helpers for payroll (`/lonn/`).
 *
 * Kept out of the Astro page so unit tests can lock Norwegian legal rules,
 * 2026 forskuddstrekk reform copy, AGA zone descriptions, and status badges.
 */

export const SKATTEETATEN_PAYMENT_ACCOUNT_DISPLAY = '7694 05 24802';

export const BANK_KID_WARNING =
  'Viktig ved betaling til Skatteetaten (7694 05 24802): Merk aldri bankoverføringen med ' +
  '«Lønn» eller «SALARY» i nettbanken, ellers kan banken fjerne KID-nummeret slik at betalingen ' +
  'ikke blir registrert riktig hos Skatteetaten.';

export const FORSKUDDSTREKK_2026_INFO =
  'Fra 1. januar 2026 er obligatorisk skattetrekkskonto (konto 1950) avviklet. Forskuddstrekk ' +
  'skal betales direkte til Skatteetaten (konto 7694 05 24802) senest første virkedag etter ' +
  'lønnsutbetalingen.';

export const AGA_ZONE_OPTIONS: ReadonlyArray<{ code: string; label: string }> = [
  { code: '1', label: 'Sone 1 (14,1 %)' },
  { code: '1a', label: 'Sone 1a (10,6 % inntil 850 000 kr fribeløp, deretter 14,1 %)' },
  { code: '2', label: 'Sone 2 (10,6 %)' },
  { code: '3', label: 'Sone 3 (6,4 %)' },
  { code: '4', label: 'Sone 4 (5,1 %)' },
  { code: '4a', label: 'Sone 4a (7,9 %, primærnæring 5,1 %)' },
  { code: '5', label: 'Sone 5 (0,0 %, Nord-Troms og Finnmark)' },
];

export const FERIEPENGER_RATE_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: '0.1020', label: '10,2 % (4 uker + 1 dag, lovens minimum)' },
  { value: '0.1200', label: '12,0 % (5 uker ferie, standard i AS)' },
  { value: '0.1250', label: '12,5 % (over 60 år med 4 uker + 1 dag)' },
  { value: '0.1430', label: '14,3 % (over 60 år med 5 uker ferie)' },
];

export const MONTH_NAMES: ReadonlyArray<string> = [
  'Januar',
  'Februar',
  'Mars',
  'April',
  'Mai',
  'Juni',
  'Juli',
  'August',
  'September',
  'Oktober',
  'November',
  'Desember',
];

export function formatAgaZone(zone: string): string {
  const found = AGA_ZONE_OPTIONS.find((item) => item.code === zone);
  return found ? found.label : `Sone ${zone}`;
}

export function formatPercent(rate: string | number): string {
  const numeric = typeof rate === 'number' ? rate : Number(rate);
  if (!Number.isFinite(numeric)) return '0,0 %';
  return `${(numeric * 100).toFixed(1).replace('.', ',')} %`;
}

export function formatAccountNumber(raw: string | null | undefined): string {
  if (!raw) return 'Ikke registrert';
  const digits = raw.replace(/\D/g, '');
  if (digits.length !== 11) return raw;
  return `${digits.slice(0, 4)} ${digits.slice(4, 6)} ${digits.slice(6)}`;
}

export function formatSkattekort(card: {
  skattekort_type: string;
  skattekort_tabell: string | null;
  skattekort_prosent: string | null;
  skattekort_frikort_belop: string | null;
  skattekort_year: number | null;
}): string {
  const yr = card.skattekort_year ? ` (${card.skattekort_year})` : '';
  switch (card.skattekort_type) {
    case 'tabellkort': {
      const pct = card.skattekort_prosent ? ` / ${card.skattekort_prosent} %` : '';
      return `Tabell ${card.skattekort_tabell ?? '8000'}${pct}${yr}`;
    }
    case 'prosentkort':
      return `Prosentkort ${card.skattekort_prosent ?? '0'} %${yr}`;
    case 'frikort':
      return `Frikort (${card.skattekort_frikort_belop ?? '0'} kr)${yr}`;
    case 'kildeskatt':
      return `Kildeskatt ${card.skattekort_prosent ?? '25'} %${yr}`;
    case 'mangler':
    default:
      return 'Mangler skattekort (50 % trekk)';
  }
}

export type RunStatusTone = 'neutral' | 'positive' | 'warning';

export function payrollRunStatusMeta(status: string): { label: string; tone: RunStatusTone } {
  switch (status) {
    case 'bokfort':
      return { label: 'Bokført', tone: 'positive' };
    case 'reversert':
      return { label: 'Reversert', tone: 'warning' };
    case 'utkast':
    default:
      return { label: 'Utkast', tone: 'neutral' };
  }
}

export function monthLabel(month: number): string {
  return MONTH_NAMES[month - 1] ?? String(month);
}

export function formatPeriodLabel(year: number, month: number): string {
  return `${monthLabel(month)} ${year}`;
}

export const VARIABLE_LINE_KIND_OPTIONS: ReadonlyArray<{
  code:
    | 'timelonn'
    | 'overtid'
    | 'bonus'
    | 'provisjon'
    | 'tillegg'
    | 'trekk'
    | 'styrehonorar'
    | 'frilanser'
    | 'kaar';
  label: string;
  usesHoursRate: boolean;
  defaultFeriepenger: boolean;
}> = [
  { code: 'timelonn', label: 'Timelønn', usesHoursRate: true, defaultFeriepenger: true },
  { code: 'overtid', label: 'Overtid', usesHoursRate: true, defaultFeriepenger: true },
  { code: 'bonus', label: 'Bonus / gratiale', usesHoursRate: false, defaultFeriepenger: true },
  { code: 'provisjon', label: 'Provisjon', usesHoursRate: false, defaultFeriepenger: true },
  { code: 'tillegg', label: 'Tillegg (f.eks. ulempetillegg)', usesHoursRate: false, defaultFeriepenger: true },
  { code: 'styrehonorar', label: 'Styrehonorar (konto 5330, uten feriepenger)', usesHoursRate: false, defaultFeriepenger: false },
  { code: 'frilanser', label: 'Frilanser / oppdragstaker (konto 5300, uten feriepenger)', usesHoursRate: false, defaultFeriepenger: false },
  { code: 'kaar', label: 'Kår / føderåd (uten AGA og feriepenger)', usesHoursRate: false, defaultFeriepenger: false },
  { code: 'trekk', label: 'Trekk i lønn', usesHoursRate: false, defaultFeriepenger: true },
];

export function variableLineKindLabel(kind: string): string {
  const found = VARIABLE_LINE_KIND_OPTIONS.find((item) => item.code === kind);
  return found ? found.label : kind;
}

export const NAV_REFUND_KIND_OPTIONS: ReadonlyArray<{
  code: 'sykepenger' | 'foreldrepenger' | 'pleiepenger';
  label: string;
  account: string;
}> = [
  { code: 'sykepenger', label: 'Sykepenger', account: '5800' },
  { code: 'foreldrepenger', label: 'Foreldrepenger', account: '5820' },
  { code: 'pleiepenger', label: 'Pleiepenger', account: '5820' },
];

export function navRefundKindLabel(kind: string): string {
  const found = NAV_REFUND_KIND_OPTIONS.find((item) => item.code === kind);
  return found ? found.label : kind;
}

export function navRefundStatusMeta(status: string): { label: string; tone: RunStatusTone } {
  switch (status) {
    case 'utbetalt':
      return { label: 'Utbetalt fra NAV', tone: 'positive' };
    case 'bokfort':
      return { label: 'Bokført krav (1579)', tone: 'neutral' };
    case 'reversert':
      return { label: 'Reversert', tone: 'warning' };
    default:
      return { label: status, tone: 'neutral' };
  }
}
