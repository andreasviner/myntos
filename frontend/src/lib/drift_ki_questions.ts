/**
 * Anonymous AI question log labels, triage tones, and summaries for `/drift/`.
 */
import type {
  KiQuestionSurface,
  KiQuestionTriageStatus,
  OperatorKiQuestionsView,
} from './api';

function formatCountLocal(value: number): string {
  return value.toLocaleString('nb-NO');
}

function breakdownLocal(
  counts: Record<string, number>,
  order: readonly string[],
  labels: Record<string, string>,
): string {
  const keys = [...order, ...Object.keys(counts).filter((k) => !order.includes(k)).sort()];
  const parts: string[] = [];
  for (const key of keys) {
    const count = counts[key] ?? 0;
    if (count > 0) parts.push(`${formatCountLocal(count)} ${labels[key] ?? key}`);
  }
  return parts.length > 0 ? parts.join(' · ') : 'Ingen';
}

export const KI_SURFACE_LABELS: Readonly<Record<KiQuestionSurface, string>> = {
  frontpage: 'Forside',
  chat: 'KI-chat',
  help: 'Hjelp',
  timelister: 'Timelister',
  ansatt: 'Ansatt',
  faktura: 'Faktura',
  bilag: 'Bilag',
};

export const KI_OUTCOME_LABELS: Readonly<Record<string, string>> = {
  inline_answer: 'Direktesvar',
  ki_chat: 'KI-chat',
  navigate: 'Navigering',
  faktura_fyll: 'Fakturafyll',
  fast_faktura_fyll: 'Fast faktura-fyll',
  tilbud_fyll: 'Tilbudsfyll',
  kontantstrom_fyll: 'Kontantstrøm',
  manuelt_bilag_fyll: 'Manuelt bilag',
  answered: 'Besvart',
  chart: 'Diagram',
  action_proposal: 'Handlingsforslag',
  draft: 'Fakturautkast',
  lines: 'Fakturalinjer',
  forklaring: 'Bilagsforklaring',
  followup: 'Oppfølging',
  error: 'Feil',
};

const KI_SURFACE_ORDER: readonly KiQuestionSurface[] = [
  'frontpage',
  'chat',
  'help',
  'faktura',
  'bilag',
  'timelister',
  'ansatt',
];

export function kiSurfaceLabel(surface: string): string {
  return (KI_SURFACE_LABELS as Record<string, string>)[surface] ?? surface;
}

export function kiOutcomeLabel(outcome: string | null): string | null {
  if (outcome === null || outcome === '') return null;
  return KI_OUTCOME_LABELS[outcome] ?? outcome;
}

export const KI_TRIAGE_OPEN_ORDER: readonly KiQuestionTriageStatus[] = [
  0, 1, 2, 3, 4, 5, 6, 7, 8,
];

export const KI_TRIAGE_HANDLED_ORDER: readonly KiQuestionTriageStatus[] = [
  22, 23, 24, 26, 27, 28,
];

export const KI_TRIAGE_STATUS_ORDER: readonly KiQuestionTriageStatus[] = [
  ...KI_TRIAGE_OPEN_ORDER,
  ...KI_TRIAGE_HANDLED_ORDER,
];

const KI_TRIAGE_VALID_SET: ReadonlySet<number> = new Set<number>(KI_TRIAGE_STATUS_ORDER);

export function isValidKiTriageStatus(value: number): value is KiQuestionTriageStatus {
  return Number.isInteger(value) && KI_TRIAGE_VALID_SET.has(value);
}

export const KI_TRIAGE_STATUS_LABELS: Readonly<Record<KiQuestionTriageStatus, string>> = {
  0: '0 · Ubehandlet',
  1: '1 · OK',
  2: '2 · Teknisk feil',
  3: '3 · Mangler funksjon',
  4: '4 · Kunnskapshull',
  5: '5 · Spam / test',
  6: '6 · UX-friksjon',
  7: '7 · Trenger vurdering',
  8: '8 · Modell for svak',
  22: '22 · Teknisk feil (behandlet)',
  23: '23 · Mangler funksjon (behandlet)',
  24: '24 · Kunnskapshull (behandlet)',
  26: '26 · UX-friksjon (behandlet)',
  27: '27 · Trenger vurdering (behandlet)',
  28: '28 · Modell for svak (behandlet)',
};

export type KiTriageTone = 'neutral' | 'ok' | 'danger' | 'warn' | 'accent';

export function kiTriageStatusLabel(status: number): string {
  return (KI_TRIAGE_STATUS_LABELS as Record<number, string>)[status] ?? `Status ${status}`;
}

export function kiTriageStatusTone(status: number): KiTriageTone {
  switch (status) {
    case 1:
    case 22:
    case 23:
    case 24:
    case 26:
    case 27:
    case 28:
      return 'ok';
    case 2:
      return 'danger';
    case 3:
    case 7:
    case 8:
      return 'warn';
    case 4:
    case 6:
      return 'accent';
    default:
      return 'neutral';
  }
}

export function kiPaginationSummary(
  totalMatching: number,
  offset: number,
  shownCount: number,
): string {
  if (totalMatching <= 0 || shownCount <= 0) return 'Ingen treff';
  const start = offset + 1;
  const end = Math.min(offset + shownCount, totalMatching);
  return `Viser ${formatCountLocal(start)}–${formatCountLocal(end)} av ${formatCountLocal(totalMatching)}`;
}

export function kiQuestionsSummary(
  view: Pick<OperatorKiQuestionsView, 'total_7d' | 'total_30d' | 'by_surface' | 'by_client'>,
): string {
  const parts = [
    `${formatCountLocal(view.total_7d)} siste 7 dager`,
    `${formatCountLocal(view.total_30d)} siste 30 dager`,
  ];
  const appCount = view.by_client?.app ?? 0;
  if (appCount > 0) parts.push(`${formatCountLocal(appCount)} fra mobilapp`);
  const bySurface = breakdownLocal(view.by_surface, KI_SURFACE_ORDER, KI_SURFACE_LABELS);
  if (bySurface !== 'Ingen') parts.push(bySurface);
  return parts.join(' · ');
}
