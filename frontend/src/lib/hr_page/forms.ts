/**
 * Form payload readers, validation, row-lock helper, and safe PDF download
 * helper for `/hr/`.
 *
 * Extracted from `src/pages/hr.astro` so Norwegian salary, hours, and
 * equipment value inputs are strictly validated via `number_parse.ts` and
 * sensitive contract PDF object URLs are revoked on both timeout and `pagehide`.
 */

import type {
  CreateHrCertificatePayload,
  CreateHrContractPayload,
  CreateHrEquipmentPayload,
  HrContractType,
  UpsertHrProfilePayload,
} from '../api_hr';
import { el, triggerBlobDownload } from '../dom';
import { sanitizeDownloadFilename } from '../faktura/downloads';
import { t } from '../i18n';
import { parseNorwegianAmount } from '../number_parse';

export type HrFormResult<T> = { ok: true; payload: T } | { ok: false; error: string };

/** Download a company-checked PDF blob with sanitized filename and `pagehide`-safe revocation. */
export function triggerPdfDownload(blob: Blob, filename: string): void {
  triggerBlobDownload(blob, sanitizeDownloadFilename(filename, 'arbeidsavtale.pdf'), 4000);
}

/** Disable or re-enable every action button inside a row wrapper during an in-flight write. */
export function setRowButtonsDisabled(container: ParentNode, disabled: boolean): void {
  for (const btn of container.querySelectorAll<HTMLButtonElement>('button')) {
    btn.disabled = disabled;
  }
}

function parseIntInRange(raw: string, fallback: number, min: number, max: number): number | null {
  const trimmed = raw.trim();
  if (trimmed === '') return fallback;
  if (!/^\d+$/.test(trimmed)) return null;
  const value = Number(trimmed);
  return Number.isInteger(value) && value >= min && value <= max ? value : null;
}

function parseOptionalNonNegativeMoney(
  raw: string,
  fieldNb: string,
  fieldEn: string,
): { ok: true; value: string | null } | { ok: false; error: string } {
  const trimmed = raw.trim();
  if (trimmed === '') return { ok: true, value: null };
  const parsed = parseNorwegianAmount(trimmed, {
    decimals: 2,
    emptyAsZero: false,
    allowThousandsDot: true,
    stripCurrency: true,
  });
  if (parsed === null || parsed.startsWith('-')) {
    return {
      ok: false,
      error: t(
        `Oppgi et gyldig beløp (0 eller høyere) i «${fieldNb}», eller la feltet stå tomt.`,
        `Enter a valid amount (0 or higher) in "${fieldEn}", or leave the field blank.`,
      ),
    };
  }
  return { ok: true, value: parsed };
}

export function readHrProfilePayload(): HrFormResult<UpsertHrProfilePayload> {
  const notice = parseIntInRange(el<HTMLInputElement>('#prof-notice').value, 3, 0, 24);
  if (notice === null) {
    return {
      ok: false,
      error: t(
        'Oppsigelsestid må være et heltall mellom 0 og 24 måneder.',
        'Notice period must be a whole number between 0 and 24 months.',
      ),
    };
  }
  return {
    ok: true,
    payload: {
      job_title: el<HTMLInputElement>('#prof-title').value.trim() || null,
      department_name: el<HTMLInputElement>('#prof-dept').value.trim() || null,
      manager_name: el<HTMLInputElement>('#prof-manager').value.trim() || null,
      next_of_kin_name: el<HTMLInputElement>('#prof-kin-name').value.trim() || null,
      next_of_kin_phone: el<HTMLInputElement>('#prof-kin-phone').value.trim() || null,
      next_of_kin_relation: el<HTMLInputElement>('#prof-kin-rel').value.trim() || null,
      probation_end_date: el<HTMLInputElement>('#prof-probation').value || null,
      notice_period_months: notice,
      notes: el<HTMLTextAreaElement>('#prof-notes').value.trim() || null,
    },
  };
}

export function readHrContractPayload(): HrFormResult<CreateHrContractPayload> {
  const empId = Number(el<HTMLSelectElement>('#ct-emp').value);
  const title = el<HTMLInputElement>('#ct-title').value.trim();
  const startDate = el<HTMLInputElement>('#ct-start').value;
  const workplace = el<HTMLInputElement>('#ct-workplace').value.trim();
  if (!Number.isInteger(empId) || empId <= 0 || !title || !startDate || !workplace) {
    return {
      ok: false,
      error: t(
        'Velg ansatt og fyll ut stillingstittel, tiltredelsesdato og arbeidssted.',
        'Select an employee and fill in job title, start date, and workplace.',
      ),
    };
  }

  const hoursTrim = el<HTMLInputElement>('#ct-hours').value.trim();
  const weeklyHours =
    hoursTrim === ''
      ? '37.50'
      : parseNorwegianAmount(hoursTrim, {
          decimals: 2,
          emptyAsZero: false,
          allowThousandsDot: false,
          stripCurrency: false,
        });
  if (weeklyHours === null || Number(weeklyHours) <= 0 || Number(weeklyHours) > 168) {
    return {
      ok: false,
      error: t(
        'Ukentlig arbeidstid må være et tall over 0 og høyst 168 timer.',
        'Weekly hours must be a number above 0 and at most 168 hours.',
      ),
    };
  }

  const monthly = parseOptionalNonNegativeMoney(
    el<HTMLInputElement>('#ct-monthly').value,
    'Månedslønn',
    'Monthly salary',
  );
  if (!monthly.ok) return monthly;

  const hourly = parseOptionalNonNegativeMoney(
    el<HTMLInputElement>('#ct-hourly').value,
    'Timelønn',
    'Hourly rate',
  );
  if (!hourly.ok) return hourly;

  const probation = parseIntInRange(el<HTMLInputElement>('#ct-probation').value, 0, 0, 6);
  if (probation === null) {
    return {
      ok: false,
      error: t(
        'Prøvetid må være et heltall mellom 0 og 6 måneder.',
        'Probation period must be a whole number between 0 and 6 months.',
      ),
    };
  }
  const notice = parseIntInRange(el<HTMLInputElement>('#ct-notice').value, 3, 0, 24);
  if (notice === null) {
    return {
      ok: false,
      error: t(
        'Oppsigelsestid må være et heltall mellom 0 og 24 måneder.',
        'Notice period must be a whole number between 0 and 24 months.',
      ),
    };
  }

  return {
    ok: true,
    payload: {
      employee_id: empId,
      contract_type: el<HTMLSelectElement>('#ct-type').value as HrContractType,
      title,
      start_date: startDate,
      end_date: el<HTMLInputElement>('#ct-end').value || null,
      workplace,
      weekly_hours: weeklyHours,
      monthly_salary: monthly.value,
      hourly_rate: hourly.value,
      probation_months: probation,
      notice_months: notice,
      tariff_agreement: el<HTMLInputElement>('#ct-tariff').value.trim() || null,
    },
  };
}

export function readHrCertificatePayload(): HrFormResult<CreateHrCertificatePayload> {
  const empId = Number(el<HTMLSelectElement>('#cert-emp').value);
  const name = el<HTMLInputElement>('#cert-name').value.trim();
  if (!Number.isInteger(empId) || empId <= 0 || !name) {
    return {
      ok: false,
      error: t(
        'Velg ansatt og oppgi navn på kurs eller sertifikat.',
        'Select an employee and enter the course or certificate name.',
      ),
    };
  }
  return {
    ok: true,
    payload: {
      employee_id: empId,
      name,
      issuer: el<HTMLInputElement>('#cert-issuer').value.trim() || null,
      issued_date: el<HTMLInputElement>('#cert-issued').value || null,
      expires_at: el<HTMLInputElement>('#cert-expires').value || null,
      certificate_number: el<HTMLInputElement>('#cert-number').value.trim() || null,
      notes: el<HTMLInputElement>('#cert-notes').value.trim() || null,
    },
  };
}

export function readHrEquipmentPayload(): HrFormResult<CreateHrEquipmentPayload> {
  const empId = Number(el<HTMLSelectElement>('#eq-emp').value);
  const itemName = el<HTMLInputElement>('#eq-name').value.trim();
  const handedOutOn = el<HTMLInputElement>('#eq-handed').value;
  if (!Number.isInteger(empId) || empId <= 0 || !itemName || !handedOutOn) {
    return {
      ok: false,
      error: t(
        'Velg ansatt og fyll ut utstyrsnavn og utlevert dato.',
        'Select an employee and enter the equipment name and handover date.',
      ),
    };
  }
  const valueNok = parseOptionalNonNegativeMoney(
    el<HTMLInputElement>('#eq-value').value,
    'Verdi',
    'Value',
  );
  if (!valueNok.ok) return valueNok;

  return {
    ok: true,
    payload: {
      employee_id: empId,
      item_name: itemName,
      serial_number: el<HTMLInputElement>('#eq-serial').value.trim() || null,
      handed_out_on: handedOutOn,
      value_nok: valueNok.value,
      notes: el<HTMLInputElement>('#eq-notes').value.trim() || null,
    },
  };
}
