/**
 * Form payload readers, validators, and safe CSV download helper for `/timer/`.
 *
 * Extracted from `src/pages/timer.astro` so time entry, project, and rebill
 * expense form validation lives in a modular, testable helper and CSV blob
 * URLs are always revoked on both timer and `pagehide`.
 */

import { normaliseAmount } from '../amount';
import type { CreateRebillExpensePayload, CreateTimeEntryPayload } from '../api';
import type {
  ExtendedCreateTimeProjectPayload,
  ExtendedUpdateTimeProjectPayload,
  ProjectBillingType,
} from '../api_timelister';
import { triggerBlobDownload } from '../dom';
import { sanitizeDownloadFilename } from '../faktura/downloads';
import { t } from '../i18n';
import { parseNorwegianAmount } from '../number_parse';
import { parseDurationInput } from '../timer';

export type TimerFormResult<T> = { ok: true; payload: T } | { ok: false; error: string };

/** Download a company-checked CSV blob with sanitized filename and `pagehide`-safe revocation. */
export function triggerCsvDownload(blob: Blob, filename: string): void {
  triggerBlobDownload(blob, sanitizeDownloadFilename(filename, 'prosjektlonnsomhet.csv'), 4000);
}

export function parseTimeEntryFormData(
  data: FormData,
  billable: boolean,
): TimerFormResult<CreateTimeEntryPayload> {
  const projectId = Number(data.get('project_id'));
  if (!Number.isInteger(projectId) || projectId <= 0) {
    return { ok: false, error: t('Velg et aktivt prosjekt først.', 'Select an active project first.') };
  }
  const workedOn = String(data.get('worked_on') ?? '').trim();
  if (!workedOn) {
    return { ok: false, error: t('Velg dato for timeregistreringen.', 'Select a date for the time entry.') };
  }
  const activity = String(data.get('activity') ?? '').trim();
  if (!activity) {
    return { ok: false, error: t('Skriv inn en aktivitet.', 'Enter an activity.') };
  }
  const rawHours = String(data.get('hours') ?? '').trim();
  const parsedDuration = parseDurationInput(rawHours);
  if (!parsedDuration.ok) {
    const msg =
      parsedDuration.reason === 'minutes_range'
        ? t(
            'Minutter i varighet (TT:MM) må være mellom 00 og 59.',
            'Minutes in duration (HH:MM) must be between 00 and 59.',
          )
        : parsedDuration.reason === 'range'
          ? t(
              'Varigheten må være større enn 0 og høyst 24 timer (24:00).',
              'Duration must be greater than 0 and at most 24 hours (24:00).',
            )
          : parsedDuration.reason === 'too_many_decimals'
            ? t(
                'Desimaltimer kan ha høyst to desimaler (f.eks. 7,5 eller 1:20).',
                'Decimal hours can have at most two decimal places (e.g. 7.5 or 1:20).',
              )
            : t(
                'Skriv timer som desimaltall eller TT:MM (f.eks. 7,5 eller 1:20).',
                'Enter hours as a decimal or HH:MM (e.g. 7.5 or 1:20).',
              );
    return { ok: false, error: msg };
  }
  const rawRate = String(data.get('hourly_rate') ?? '').trim();
  let parsedRate: string | null = null;
  if (rawRate !== '') {
    parsedRate = normaliseAmount(rawRate);
    if (parsedRate === null || parsedRate.startsWith('-')) {
      return {
        ok: false,
        error: t(
          'Skriv en gyldig timesats eller la feltet stå tomt.',
          'Enter a valid hourly rate or leave the field blank.',
        ),
      };
    }
  }
  const description = String(data.get('description') ?? '').trim();
  const durationPayload =
    parsedDuration.kind === 'hhmm'
      ? { duration_minutes: parsedDuration.durationMinutes }
      : { hours: parsedDuration.hours };
  return {
    ok: true,
    payload: {
      project_id: projectId,
      worked_on: workedOn,
      ...durationPayload,
      hourly_rate: parsedRate,
      billable,
      activity,
      description,
    },
  };
}

export function parseProjectFormData(
  data: FormData,
  opts: { active: boolean; isEdit: boolean; defaultTaxCode: string },
): TimerFormResult<ExtendedCreateTimeProjectPayload | ExtendedUpdateTimeProjectPayload> {
  const name = String(data.get('name') ?? '').trim();
  if (!name) {
    return { ok: false, error: t('Skriv inn et prosjektnavn.', 'Enter a project name.') };
  }
  const code = String(data.get('code') ?? '').trim();
  const rawRate = String(data.get('default_hourly_rate') ?? '0').trim() || '0';
  const parsedRate = normaliseAmount(rawRate);
  if (parsedRate === null || parsedRate.startsWith('-')) {
    return {
      ok: false,
      error: t(
        'Skriv en gyldig standard timesats (for eksempel 1250,00).',
        'Enter a valid default hourly rate (for example 1250.00).',
      ),
    };
  }
  const rawBudget = String(data.get('budget_hours') ?? '').trim();
  let parsedBudget: string | null = null;
  if (rawBudget !== '') {
    parsedBudget = normaliseAmount(rawBudget);
    if (parsedBudget === null || parsedBudget.startsWith('-') || Number(parsedBudget) <= 0) {
      return {
        ok: false,
        error: t(
          'Timebudsjett må være et tall større enn 0, eller tomt.',
          'Hour budget must be a number greater than 0, or blank.',
        ),
      };
    }
  }
  const rawBudgetNok = String(data.get('budget_amount_nok') ?? '').trim();
  let parsedBudgetNok: string | null = null;
  if (rawBudgetNok !== '') {
    parsedBudgetNok = normaliseAmount(rawBudgetNok);
    if (parsedBudgetNok === null || parsedBudgetNok.startsWith('-') || Number(parsedBudgetNok) <= 0) {
      return {
        ok: false,
        error: t(
          'Kostnadsbudsjett (kr) må være et tall større enn 0, eller tomt.',
          'Cost budget (NOK) must be a number greater than 0, or blank.',
        ),
      };
    }
  }
  const billingType = String(data.get('billing_type') ?? 'timepris') as ProjectBillingType;
  const rawFixedPrice = String(data.get('fixed_price_amount') ?? '').trim();
  let parsedFixedPrice: string | null = null;
  if (billingType === 'fastpris' && rawFixedPrice !== '') {
    parsedFixedPrice = normaliseAmount(rawFixedPrice);
    if (parsedFixedPrice === null || parsedFixedPrice.startsWith('-')) {
      return {
        ok: false,
        error: t(
          'Fastpris eks. mva må være 0 eller høyere.',
          'Fixed price excl. VAT must be 0 or higher.',
        ),
      };
    }
  }
  const rawProgress = String(data.get('progress_percent') ?? '0').trim() || '0';
  const parsedProgress = parseNorwegianAmount(rawProgress, {
    decimals: 2,
    emptyAsZero: false,
    allowThousandsDot: false,
    stripCurrency: false,
  });
  if (
    parsedProgress === null ||
    parsedProgress.startsWith('-') ||
    Number(parsedProgress) > 100
  ) {
    return {
      ok: false,
      error: t('Fremdrift (%) må være mellom 0 og 100.', 'Progress (%) must be between 0 and 100.'),
    };
  }
  const parentRaw = String(data.get('parent_project_id') ?? '').trim();
  const parentProjectId = parentRaw ? Number(parentRaw) : null;
  const partyRaw = String(data.get('party_id') ?? '').trim();
  const partyId = partyRaw ? Number(partyRaw) : null;
  const dimRaw = String(data.get('dimension_value_id') ?? '').trim();
  const dimensionValueId = dimRaw ? Number(dimRaw) : null;
  const taxCode = String(data.get('default_tax_code') ?? opts.defaultTaxCode).trim() || opts.defaultTaxCode;

  if (!opts.isEdit) {
    return {
      ok: true,
      payload: {
        code: code || null,
        name,
        party_id: partyId,
        dimension_value_id: dimensionValueId,
        default_hourly_rate: parsedRate,
        default_tax_code: taxCode,
        budget_hours: parsedBudget,
        billing_type: billingType,
        fixed_price_amount: parsedFixedPrice,
        budget_amount_nok: parsedBudgetNok,
        parent_project_id: parentProjectId,
        progress_percent: parsedProgress,
      },
    };
  }
  return {
    ok: true,
    payload: {
      code: code || undefined,
      name,
      party_id: partyId,
      dimension_value_id: dimensionValueId,
      default_hourly_rate: parsedRate,
      default_tax_code: taxCode,
      budget_hours: parsedBudget,
      billing_type: billingType,
      fixed_price_amount: parsedFixedPrice,
      budget_amount_nok: parsedBudgetNok,
      parent_project_id: parentProjectId,
      progress_percent: parsedProgress,
      active: opts.active,
    },
  };
}

export function parseRebillExpenseFormData(
  data: FormData,
  defaultTaxCode: string,
): TimerFormResult<CreateRebillExpensePayload> {
  const projectId = Number(data.get('project_id'));
  if (!Number.isInteger(projectId) || projectId <= 0) {
    return { ok: false, error: t('Velg et aktivt prosjekt først.', 'Select an active project first.') };
  }
  const description = String(data.get('description') ?? '').trim();
  if (!description) {
    return { ok: false, error: t('Skriv en beskrivelse for utlegget.', 'Enter a description for the outlay.') };
  }
  const rawCost = String(data.get('cost_amount') ?? '').trim();
  const parsedCost = normaliseAmount(rawCost);
  if (parsedCost === null || parsedCost.startsWith('-') || Number(parsedCost) <= 0) {
    return {
      ok: false,
      error: t(
        'Skriv en gyldig kostpris eks. mva (større enn 0).',
        'Enter a valid cost price excl. VAT (greater than 0).',
      ),
    };
  }
  const rawMarkup = String(data.get('markup_percent') ?? '0').trim() || '0';
  const parsedMarkup = parseNorwegianAmount(rawMarkup, {
    decimals: 2,
    emptyAsZero: false,
    allowThousandsDot: false,
    stripCurrency: false,
  });
  if (parsedMarkup === null || parsedMarkup.startsWith('-')) {
    return {
      ok: false,
      error: t('Påslag må være 0 eller høyere.', 'Markup must be 0 or higher.'),
    };
  }
  const taxCode = String(data.get('tax_code') ?? defaultTaxCode).trim() || defaultTaxCode;
  const txRaw = String(data.get('transaction_pk') ?? '').trim();
  let transactionPk: number | null = null;
  if (txRaw !== '') {
    if (!/^\d+$/.test(txRaw) || Number(txRaw) <= 0) {
      return {
        ok: false,
        error: t(
          'Bilags-ID må være et positivt heltall, eller tomt.',
          'Voucher ID must be a positive whole number, or blank.',
        ),
      };
    }
    transactionPk = Number(txRaw);
  }
  return {
    ok: true,
    payload: {
      project_id: projectId,
      transaction_pk: transactionPk,
      description,
      cost_amount: parsedCost,
      markup_percent: parsedMarkup,
      tax_code: taxCode,
    },
  };
}
