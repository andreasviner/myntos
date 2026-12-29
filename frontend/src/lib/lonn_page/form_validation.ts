/**
 * Pure client-side validation helpers for `/lonn/` and `/amelding/` forms so
 * blank inputs, Norwegian decimals, out-of-range years, and invalid dates show
 * immediate inline feedback instead of hitting backend 422s.
 */

import { normaliseAmount, parseDecimalToOreBigInt } from '../amount';
import type { CreateNavRefundPayload, ManualSkattekortPayload, NavRefundKind } from '../api';
import { t } from '../i18n';

const VALID_SKATTEKORT_TYPES = new Set([
  'tabellkort',
  'prosentkort',
  'frikort',
  'kildeskatt',
  'mangler',
]);

const ISO_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

export function isIsoDateString(raw: string): boolean {
  const m = ISO_DATE_RE.exec(raw.trim());
  if (!m) return false;
  const year = Number(m[1]);
  const month = Number(m[2]);
  const day = Number(m[3]);
  if (month < 1 || month > 12 || day < 1 || day > 31) return false;
  const dt = new Date(Date.UTC(year, month - 1, day));
  return (
    dt.getUTCFullYear() === year && dt.getUTCMonth() === month - 1 && dt.getUTCDate() === day
  );
}

export function parseIntInRange(raw: string, min: number, max: number): number | null {
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const value = Number(trimmed);
  if (!Number.isInteger(value) || value < min || value > max) return null;
  return value;
}

export function parseYearInput(raw: string): number | null {
  return parseIntInRange(raw, 2020, 2100);
}

export function parseMonthInput(raw: string): number | null {
  return parseIntInRange(raw, 1, 12);
}

export function validateEmployeeCoreFields(input: {
  fullName: string;
  fnr?: string;
  isCreate: boolean;
}): { ok: true; fullName: string; fnr: string } | { ok: false; error: string } {
  const fullName = input.fullName.trim();
  if (!fullName) {
    return {
      ok: false,
      error: t('Oppgi fullt navn på den ansatte.', "Enter the employee's full name."),
    };
  }
  const fnrRaw = (input.fnr ?? '').trim();
  if (input.isCreate) {
    const digits = fnrRaw.replace(/\s+/g, '');
    if (!/^\d{11}$/.test(digits)) {
      return {
        ok: false,
        error: t(
          'Oppgi et gyldig 11-sifret fødselsnummer eller D-nummer.',
          'Enter a valid 11-digit Norwegian national ID or D-number.',
        ),
      };
    }
    return { ok: true, fullName, fnr: digits };
  }
  return { ok: true, fullName, fnr: fnrRaw };
}

export function validateManualSkattekortDraft(input: {
  skattekortType: string;
  year: string;
  tabellnummer: string;
  prosent: string;
  frikortBelop: string;
  frikortBrukt: string;
}): { ok: true; payload: ManualSkattekortPayload } | { ok: false; error: string } {
  const year = parseYearInput(input.year);
  if (year === null) {
    return {
      ok: false,
      error: t(
        'Oppgi et gyldig inntektsår mellom 2020 og 2100.',
        'Enter a valid income year between 2020 and 2100.',
      ),
    };
  }

  const type = input.skattekortType;
  if (!VALID_SKATTEKORT_TYPES.has(type)) {
    return {
      ok: false,
      error: t('Velg en gyldig skattekorttype.', 'Select a valid tax card type.'),
    };
  }
  let tabellnummer: string | null = null;
  let prosent: string | null = null;
  let frikortBelop: string | null = null;
  let frikortBrukt: string | null = null;

  if (type === 'tabellkort') {
    const cleanTab = input.tabellnummer.trim();
    if (!cleanTab) {
      return {
        ok: false,
        error: t(
          'Oppgi et gyldig tabellnummer (for eksempel 8000).',
          'Enter a valid tax table number (for example 8000).',
        ),
      };
    }
    tabellnummer = cleanTab;
    const pctTrim = input.prosent.trim();
    if (pctTrim) {
      const norm = normaliseAmount(pctTrim, 2);
      const hundredths = norm === null ? null : parseDecimalToOreBigInt(norm);
      if (
        norm === null ||
        norm.startsWith('-') ||
        hundredths === null ||
        hundredths < 0n ||
        hundredths > 10000n
      ) {
        return {
          ok: false,
          error: t(
            'Prosentsats for biinntekt må være mellom 0 og 100.',
            'Secondary income tax percentage must be between 0 and 100.',
          ),
        };
      }
      prosent = norm;
    }
  } else if (type === 'prosentkort' || type === 'kildeskatt') {
    const norm = normaliseAmount(input.prosent.trim(), 2);
    const hundredths = norm === null ? null : parseDecimalToOreBigInt(norm);
    if (
      norm === null ||
      norm.startsWith('-') ||
      hundredths === null ||
      hundredths < 0n ||
      hundredths > 10000n
    ) {
      return {
        ok: false,
        error: t(
          'Oppgi en gyldig skatteprosent mellom 0 og 100.',
          'Enter a valid tax percentage between 0 and 100.',
        ),
      };
    }
    prosent = norm;
  } else if (type === 'frikort') {
    const normLimit = normaliseAmount(input.frikortBelop.trim(), 2);
    const limitOre = normLimit === null ? null : parseDecimalToOreBigInt(normLimit);
    if (normLimit === null || normLimit.startsWith('-') || limitOre === null || limitOre < 0n) {
      return {
        ok: false,
        error: t(
          'Oppgi et gyldig frikortbeløp i kroner (0 eller høyere).',
          'Enter a valid tax exemption limit in NOK (0 or higher).',
        ),
      };
    }
    frikortBelop = normLimit;
    const bruktTrim = input.frikortBrukt.trim();
    if (bruktTrim) {
      const normUsed = normaliseAmount(bruktTrim, 2);
      const usedOre = normUsed === null ? null : parseDecimalToOreBigInt(normUsed);
      if (normUsed === null || normUsed.startsWith('-') || usedOre === null || usedOre < 0n) {
        return {
          ok: false,
          error: t(
            'Brukt frikortbeløp må være 0 eller høyere.',
            'Used tax exemption amount must be 0 or higher.',
          ),
        };
      }
      frikortBrukt = normUsed;
    }
  }

  return {
    ok: true,
    payload: {
      skattekort_type: type,
      year,
      tabellnummer,
      prosent,
      frikort_belop: frikortBelop,
      frikort_brukt: frikortBrukt,
    },
  };
}

export function validateNavRefundDraft(input: {
  employeeId: string;
  kind: NavRefundKind;
  periodFrom: string;
  periodTo: string;
  bookedDate: string;
  refundAmount: string;
  feriepengerRefundAmount: string;
  reference: string;
  note: string;
}): { ok: true; payload: CreateNavRefundPayload } | { ok: false; error: string } {
  const employeeId = Number(input.employeeId);
  if (!Number.isInteger(employeeId) || employeeId <= 0) {
    return {
      ok: false,
      error: t('Velg en ansatt før du lagrer NAV-refusjonen.', 'Select an employee first.'),
    };
  }
  const periodFrom = input.periodFrom.trim();
  const periodTo = input.periodTo.trim();
  if (!isIsoDateString(periodFrom) || !isIsoDateString(periodTo)) {
    return {
      ok: false,
      error: t(
        'Oppgi gyldige datoer for refusjonsperioden (ÅÅÅÅ-MM-DD).',
        'Enter valid dates for the refund period (YYYY-MM-DD).',
      ),
    };
  }
  if (periodTo < periodFrom) {
    return {
      ok: false,
      error: t(
        'Til-dato kan ikke være før fra-dato.',
        'End date cannot be before start date.',
      ),
    };
  }
  const bookedRaw = input.bookedDate.trim();
  if (bookedRaw && !isIsoDateString(bookedRaw)) {
    return {
      ok: false,
      error: t(
        'Oppgi en gyldig bokføringsdato (ÅÅÅÅ-MM-DD).',
        'Enter a valid posting date (YYYY-MM-DD).',
      ),
    };
  }
  const refundNorm = normaliseAmount(input.refundAmount.trim(), 2);
  const refundOre = refundNorm === null ? null : parseDecimalToOreBigInt(refundNorm);
  if (refundNorm === null || refundNorm.startsWith('-') || refundOre === null || refundOre <= 0n) {
    return {
      ok: false,
      error: t(
        'Oppgi et gyldig refusjonsbeløp større enn 0 kr.',
        'Enter a valid refund amount greater than 0 NOK.',
      ),
    };
  }
  const fpTrim = input.feriepengerRefundAmount.trim();
  let fpNorm = '0.00';
  if (fpTrim) {
    const parsed = normaliseAmount(fpTrim, 2);
    const fpOre = parsed === null ? null : parseDecimalToOreBigInt(parsed);
    if (parsed === null || parsed.startsWith('-') || fpOre === null || fpOre < 0n) {
      return {
        ok: false,
        error: t(
          'Feriepengerefusjon må være 0 eller høyere.',
          'Holiday pay refund must be 0 or higher.',
        ),
      };
    }
    fpNorm = parsed;
  }

  return {
    ok: true,
    payload: {
      employee_id: employeeId,
      kind: input.kind,
      period_from: periodFrom,
      period_to: periodTo,
      booked_date: bookedRaw || null,
      refund_amount: refundNorm,
      feriepenger_refund_amount: fpNorm,
      reference: input.reference.trim() || null,
      note: input.note.trim() || null,
    },
  };
}

export function formatSkattekortFetchStatus(res: {
  year: number;
  updated_count: number;
  employees: ReadonlyArray<{ skattekort_type: string }>;
}): { text: string; tone: 'ok' | 'err' } {
  const totalActive = res.employees.length;
  const missingCount = res.employees.filter((e) => e.skattekort_type === 'mangler').length;

  if (res.updated_count === 0) {
    return {
      text: t(
        `Ingen skattekort ble oppdatert for ${res.year}. Kontroller fødselsnumre eller prøv igjen om litt.`,
        `No tax cards were updated for ${res.year}. Check national IDs or try again shortly.`,
      ),
      tone: 'err',
    };
  }

  const empLabelNb = res.updated_count === 1 ? '1 ansatt' : `${res.updated_count} ansatte`;
  const empLabelEn = res.updated_count === 1 ? '1 employee' : `${res.updated_count} employees`;

  if (missingCount > 0) {
    const missNb = missingCount === 1 ? '1 ansatt mangler' : `${missingCount} ansatte mangler`;
    const missEn =
      missingCount === 1 ? '1 employee has no tax card' : `${missingCount} employees have no tax card`;
    return {
      text: t(
        `Hentet skattekort for ${empLabelNb} for ${res.year} fra Skatteetaten (${missNb} skattekort og trekkes 50 %).`,
        `Fetched tax cards for ${empLabelEn} for ${res.year} from Skatteetaten (${missEn} and will be taxed at 50%).`,
      ),
      tone: 'err',
    };
  }

  if (res.updated_count < totalActive) {
    return {
      text: t(
        `Hentet skattekort for ${res.updated_count} av ${totalActive} aktive ansatte for ${res.year}. Kontroller øvrige ansatte.`,
        `Fetched tax cards for ${res.updated_count} of ${totalActive} active employees for ${res.year}. Check the remaining employees.`,
      ),
      tone: 'err',
    };
  }

  return {
    text: t(
      `Hentet skattekort for ${empLabelNb} for ${res.year} fra Skatteetaten.`,
      `Fetched tax cards for ${empLabelEn} for ${res.year} from Skatteetaten.`,
    ),
    tone: 'ok',
  };
}
