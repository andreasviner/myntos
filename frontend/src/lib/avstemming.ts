/**
 * Pure presentation helpers for the reconciliation center, guided tax bookings,
 * and Brønnøysundregistrene counterparty compliance warnings.
 *
 * All money arithmetic happens on the backend with exact `Decimal` values;
 * helpers here only format labels, derive UI badge tones, validate date inputs,
 * and build read-only previews of the two-line forskuddsskatt voucher.
 */

import type {
  CounterpartyRegisterStatus,
  PlannedTaxLine,
  ReconciliationCheckStatus,
  ReconciliationSummary,
  RegisterCheckItem,
  RegisterWarningSeverity,
  SettlementDirection,
} from './api';
import { normaliseAmount } from './amount';
import { kroner } from './format';
import { t } from './i18n';

export type BadgeTone = 'ok' | 'warn' | 'error' | 'muted';

export interface StatusPresentation {
  label: string;
  tone: BadgeTone;
}

export function reconciliationStatusBadge(status: ReconciliationCheckStatus): StatusPresentation {
  switch (status) {
    case 'avstemt':
      return { label: 'Avstemt', tone: 'ok' };
    case 'avvik':
      return { label: 'Avvik', tone: 'error' };
    case 'mangler_grunnlag':
      return { label: 'Mangler grunnlag', tone: 'warn' };
    case 'ikke_relevant':
      return { label: 'Ikke relevant', tone: 'muted' };
  }
}

export function warningSeverityTone(severity: RegisterWarningSeverity): BadgeTone {
  switch (severity) {
    case 'kritisk':
      return 'error';
    case 'hoy':
      return 'warn';
    case 'info':
      return 'muted';
  }
}

export function registerStatusBadge(result: RegisterCheckItem): StatusPresentation {
  if (result.warnings.length > 0) {
    const hasCritical = result.warnings.some((item) => item.severity === 'kritisk');
    if (result.warnings.some((item) => item.code === 'konkurs')) {
      return { label: 'Konkurs', tone: 'error' };
    }
    if (result.warnings.some((item) => item.code === 'slettet')) {
      return { label: 'Slettet', tone: 'error' };
    }
    if (result.warnings.some((item) => item.code === 'under_tvangsavvikling')) {
      return { label: 'Tvangsavvikling', tone: 'warn' };
    }
    if (result.warnings.some((item) => item.code === 'under_avvikling')) {
      return { label: 'Under avvikling', tone: 'warn' };
    }
    if (result.warnings.some((item) => item.code === 'ikke_mva_registrert')) {
      return { label: 'Ikke mva-reg.', tone: 'warn' };
    }
    return {
      label: hasCritical ? 'Kritisk varsel' : 'Varsel',
      tone: hasCritical ? 'error' : 'warn',
    };
  }

  return statusOnlyBadge(result.register_status);
}

function statusOnlyBadge(status: CounterpartyRegisterStatus): StatusPresentation {
  switch (status) {
    case 'ok':
      return { label: 'OK i Brreg', tone: 'ok' };
    case 'advarsel':
      return { label: 'Varsel', tone: 'warn' };
    case 'slettet':
      return { label: 'Slettet', tone: 'error' };
    case 'ikke_funnet':
      return { label: 'Ikke funnet', tone: 'warn' };
    case 'mangler_orgnr':
      return { label: 'Uten orgnr', tone: 'muted' };
    case 'utilgjengelig':
      return { label: 'Brreg utilgjengelig', tone: 'muted' };
  }
}

export function settlementDirectionLabel(direction: SettlementDirection): string {
  switch (direction) {
    case 'restskatt':
      return 'Restskatt å betale';
    case 'tilgode':
      return 'Skatt til gode';
    case 'oppgjort':
      return 'Går i null (oppgjort)';
  }
}

/**
 * Summarise the 6 reconciliation checks into a single Bokmål status line.
 */
export function describeReconciliationSummary(summary: ReconciliationSummary): string {
  if (summary.avvik_antall > 0) {
    return summary.avvik_antall === 1
      ? t(
          '1 område har avvik som bør følges opp før periodelås eller årsavslutning.',
          '1 area has discrepancies to review before period lock or year-end closing.',
        )
      : t(
          `${summary.avvik_antall} områder har avvik som bør følges opp før periodelås eller årsavslutning.`,
          `${summary.avvik_antall} areas have discrepancies to review before period lock or year-end closing.`,
        );
  }
  if (summary.mangler_grunnlag_antall > 0) {
    return summary.mangler_grunnlag_antall === 1
      ? t(
          'Ingen avvik funnet, men 1 område mangler eksternt grunnlag.',
          'No discrepancies found, but 1 area is missing external documentation.',
        )
      : t(
          `Ingen avvik funnet, men ${summary.mangler_grunnlag_antall} områder mangler eksternt grunnlag.`,
          `No discrepancies found, but ${summary.mangler_grunnlag_antall} areas are missing external documentation.`,
        );
  }
  return t(
    'Alle relevante områder er avstemt per valgt dato.',
    'All relevant areas are reconciled as of the selected date.',
  );
}

/**
 * Compute the default cutoff date for a given reconciliation year:
 * today for the current year, 31 December for any past or future year.
 */
export function defaultAsOfForYear(year: number, todayIsoDate: string): string {
  const currentYear = Number(todayIsoDate.slice(0, 4));
  if (year === currentYear) return todayIsoDate;
  return `${year}-12-31`;
}

/**
 * Parse an optional decimal input string; returns null when empty, `undefined`
 * when invalid, and the normalised decimal string otherwise.
 */
export function parseOptionalAmount(raw: string): string | null | undefined {
  const trimmed = raw.trim();
  if (trimmed === '') return null;
  const parsed = normaliseAmount(trimmed, 2);
  return parsed === null ? undefined : parsed;
}

/**
 * Format an optional monetary string from the reconciliation report.
 */
export function formatOptionalKroner(amount: string | null): string {
  if (amount === null) return '-';
  return kroner(amount);
}

/**
 * Build a read-only preview of the 2-line forskuddsskatt voucher so users can
 * inspect the debit/credit accounts before posting (including the ENK rule).
 */
export function buildForskuddsskattPreviewLines(params: {
  organisationForm: string | null;
  incomeYear: number;
  term: number | null;
  amount: string;
}): { isEnk: boolean; explanation: string; lines: PlannedTaxLine[] } {
  const isEnk = (params.organisationForm ?? '').trim().toUpperCase() === 'ENK';
  const termText = params.term !== null ? `, termin ${params.term}` : '';
  const description = `Forskuddsskatt ${params.incomeYear}${termText}`;

  if (isEnk) {
    return {
      isEnk: true,
      explanation:
        'For enkeltpersonforetak (ENK) er personlig forskuddsskatt en privat kostnad og aldri en fradragsberettiget driftskostnad. Betaling fra bedriftskonto føres derfor som privatuttak (Debet 2060 / Kredit 1920).',
      lines: [
        {
          account_number: '2060',
          account_description: 'Privatuttak',
          description,
          debit: params.amount,
          credit: '0.00',
        },
        {
          account_number: '1920',
          account_description: 'Bankinnskudd',
          description,
          debit: '0.00',
          credit: params.amount,
        },
      ],
    };
  }

  return {
    isEnk: false,
    explanation:
      'For aksjeselskap føres betalt forskuddsskatt mot balansekonto 2540 Forskuddsskatt (Debet 2540 / Kredit 1920) frem til skatteoppgjøret gjøres opp.',
    lines: [
      {
        account_number: '2540',
        account_description: 'Forskuddsskatt',
        description,
        debit: params.amount,
        credit: '0.00',
      },
      {
        account_number: '1920',
        account_description: 'Bankinnskudd',
        description,
        debit: '0.00',
        credit: params.amount,
      },
    ],
  };
}
