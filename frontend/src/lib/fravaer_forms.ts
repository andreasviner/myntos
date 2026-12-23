/**
 * DOM form-reading and validation helpers extracted from `fravaer.astro`.
 *
 * Ensures invalid non-empty decimal strings (like `"abc"` or `"12 500 eur"`)
 * produce an immediate validation error instead of silently falling back to
 * default percentages or zero amounts.
 */

import type {
  AbsenceKind,
  CreateAbsencePayload,
  CreateInntektsmeldingPayload,
  InntektsmeldingYtelse,
} from './api_fravaer';
import { el } from './dom';
import { parseAbsenceNumericFields, parseInntektsmeldingNumericFields } from './fravaer';
import { t } from './i18n';

export function readAbsenceFormFromDom():
  | { ok: true; payload: CreateAbsencePayload }
  | { ok: false; error: string } {
  const empRaw = el<HTMLSelectElement>('#abs-emp').value;
  const startDate = el<HTMLInputElement>('#abs-start').value;
  const endDate = el<HTMLInputElement>('#abs-end').value;
  if (!empRaw || !startDate || !endDate) {
    return {
      ok: false,
      error: t(
        'Velg ansatt og fyll ut fra- og til-dato.',
        'Select an employee and fill in from and to dates.',
      ),
    };
  }
  const nums = parseAbsenceNumericFields({
    degreeRaw: el<HTMLInputElement>('#abs-degree').value,
    workdaysRaw: el<HTMLInputElement>('#abs-workdays').value,
  });
  if (!nums.ok) return nums;
  return {
    ok: true,
    payload: {
      employee_id: Number(empRaw),
      kind: el<HTMLSelectElement>('#abs-kind').value as AbsenceKind,
      start_date: startDate,
      end_date: endDate,
      status: el<HTMLSelectElement>('#abs-status').value as 'utkast' | 'sokt',
      degree_percent: nums.degree_percent,
      workdays: nums.workdays,
      notes: el<HTMLInputElement>('#abs-notes').value.trim() || null,
    },
  };
}

export function readInntektsmeldingFormFromDom():
  | { ok: true; payload: CreateInntektsmeldingPayload }
  | { ok: false; error: string } {
  const empRaw = el<HTMLSelectElement>('#im-emp').value;
  const firstDay = el<HTMLInputElement>('#im-first-day').value;
  const absLinkRaw = el<HTMLSelectElement>('#im-absence').value;
  if (!empRaw || (!firstDay && !absLinkRaw)) {
    return {
      ok: false,
      error: t(
        'Velg ansatt og oppgi første fraværsdag eller knytt til et fravær.',
        'Select an employee and enter the first absence day or link to an absence.',
      ),
    };
  }
  const nums = parseInntektsmeldingNumericFields({
    overrideIncomeRaw: el<HTMLInputElement>('#im-override-income').value,
    refundAmtRaw: el<HTMLInputElement>('#im-refund-amt').value,
    natDroppedRaw: el<HTMLInputElement>('#im-nat-dropped').value,
  });
  if (!nums.ok) return nums;
  return {
    ok: true,
    payload: {
      employee_id: Number(empRaw),
      absence_record_id: absLinkRaw ? Number(absLinkRaw) : null,
      ytelse: el<HTMLSelectElement>('#im-ytelse').value as InntektsmeldingYtelse,
      first_absence_day: firstDay || null,
      employer_period_start: el<HTMLInputElement>('#im-agp-start').value || null,
      employer_period_end: el<HTMLInputElement>('#im-agp-end').value || null,
      overridden_monthly_income: nums.overridden_monthly_income,
      employer_requests_refund: el<HTMLInputElement>('#im-requests-refund').checked,
      refund_amount_monthly: nums.refund_amount_monthly,
      naturalytelser_dropped_monthly: nums.naturalytelser_dropped_monthly,
      contact_name: el<HTMLInputElement>('#im-contact-name').value.trim() || null,
      contact_phone: el<HTMLInputElement>('#im-contact-phone').value.trim() || null,
      nav_forespoersel_id: el<HTMLInputElement>('#im-nav-forespoersel-id').value.trim() || null,
    },
  };
}
