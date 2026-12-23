/**
 * Form payload readers and PDF download helper for `/hr/`.
 *
 * Extracted from `src/pages/hr.astro` so Norwegian salary and equipment value
 * inputs (e.g. "650.000", "45.000,50") are normalised via `number_parse.ts`.
 */

import type { HrContractType } from '../api_hr';
import { el } from '../dom';
import { normalizeNorwegianDecimal } from '../number_parse';

export function triggerPdfDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function readHrProfilePayload() {
  return {
    job_title: el<HTMLInputElement>('#prof-title').value.trim() || null,
    department_name: el<HTMLInputElement>('#prof-dept').value.trim() || null,
    manager_name: el<HTMLInputElement>('#prof-manager').value.trim() || null,
    next_of_kin_name: el<HTMLInputElement>('#prof-kin-name').value.trim() || null,
    next_of_kin_phone: el<HTMLInputElement>('#prof-kin-phone').value.trim() || null,
    next_of_kin_relation: el<HTMLInputElement>('#prof-kin-rel').value.trim() || null,
    probation_end_date: el<HTMLInputElement>('#prof-probation').value || null,
    notice_period_months: Number(el<HTMLInputElement>('#prof-notice').value || '3'),
    notes: el<HTMLTextAreaElement>('#prof-notes').value.trim() || null,
  };
}

export function readHrContractPayload() {
  const monthly = normalizeNorwegianDecimal(el<HTMLInputElement>('#ct-monthly').value, {
    decimals: 2,
  });
  const hourly = normalizeNorwegianDecimal(el<HTMLInputElement>('#ct-hourly').value, {
    decimals: 2,
  });
  const weeklyHours = normalizeNorwegianDecimal(el<HTMLInputElement>('#ct-hours').value, {
    decimals: 2,
  });
  return {
    employee_id: Number(el<HTMLSelectElement>('#ct-emp').value),
    contract_type: el<HTMLSelectElement>('#ct-type').value as HrContractType,
    title: el<HTMLInputElement>('#ct-title').value.trim(),
    start_date: el<HTMLInputElement>('#ct-start').value,
    end_date: el<HTMLInputElement>('#ct-end').value || null,
    workplace: el<HTMLInputElement>('#ct-workplace').value.trim(),
    weekly_hours: weeklyHours || '37.50',
    monthly_salary: monthly || null,
    hourly_rate: hourly || null,
    probation_months: Number(el<HTMLInputElement>('#ct-probation').value || '0'),
    notice_months: Number(el<HTMLInputElement>('#ct-notice').value || '3'),
    tariff_agreement: el<HTMLInputElement>('#ct-tariff').value.trim() || null,
  };
}

export function readHrCertificatePayload() {
  return {
    employee_id: Number(el<HTMLSelectElement>('#cert-emp').value),
    name: el<HTMLInputElement>('#cert-name').value.trim(),
    issuer: el<HTMLInputElement>('#cert-issuer').value.trim() || null,
    issued_date: el<HTMLInputElement>('#cert-issued').value || null,
    expires_at: el<HTMLInputElement>('#cert-expires').value || null,
    certificate_number: el<HTMLInputElement>('#cert-number').value.trim() || null,
    notes: el<HTMLInputElement>('#cert-notes').value.trim() || null,
  };
}

export function readHrEquipmentPayload() {
  const valueRaw = normalizeNorwegianDecimal(el<HTMLInputElement>('#eq-value').value, {
    decimals: 2,
  });
  return {
    employee_id: Number(el<HTMLSelectElement>('#eq-emp').value),
    item_name: el<HTMLInputElement>('#eq-name').value.trim(),
    serial_number: el<HTMLInputElement>('#eq-serial').value.trim() || null,
    handed_out_on: el<HTMLInputElement>('#eq-handed').value,
    value_nok: valueRaw || null,
    notes: el<HTMLInputElement>('#eq-notes').value.trim() || null,
  };
}
