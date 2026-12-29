/**
 * Share-class and shareholder form payload parsers for `/aksjonaer/`.
 *
 * Extracted from `src/pages/aksjonaer.astro` so Norwegian thousands-dot amounts
 * (e.g. "100.000", "1.500.000,50") are normalised via `number_parse.ts` and
 * unit-tested directly.
 */

import { el } from '../dom';
import { normalizeNorwegianDecimal } from '../number_parse';

export interface ShareClassFormPayload {
  name: string;
  isin: string | null;
  clear_isin: boolean;
  opening_year: number | null;
  clear_opening_year: boolean;
  opening_shares: number;
  opening_par_value: string;
  opening_share_capital: string;
  opening_paid_in_capital: string;
  opening_paid_in_premium: string;
}

function parseIntField(raw: string): number | null {
  const cleaned = raw.replace(/\s+/g, '');
  if (!/^-?\d+$/.test(cleaned)) return null;
  const parsed = Number(cleaned);
  return Number.isSafeInteger(parsed) ? parsed : null;
}

/** Read and normalise share-class opening fields from `#class-form`. */
export function readShareClassFormPayload(
  classForm: HTMLFormElement,
  editId: string,
): ShareClassFormPayload {
  const fd = new FormData(classForm);
  const openingYearRaw = String(fd.get('opening_year') ?? '').trim();
  const isinRaw = String(fd.get('isin') ?? '').trim();
  const normAmount = (
    field: string,
    fallback: string,
    decimals: number,
    allowThousandsDot = true,
  ): string => {
    const raw = String(fd.get(field) ?? '').trim();
    return raw ? normalizeNorwegianDecimal(raw, { decimals, allowThousandsDot }) : fallback;
  };
  const sharesRaw = String(fd.get('opening_shares') ?? '').trim();
  const parsedShares = sharesRaw ? parseIntField(sharesRaw) : 0;
  return {
    name: String(fd.get('name') ?? '').trim(),
    isin: isinRaw || null,
    clear_isin: Boolean(editId && !isinRaw),
    opening_year: openingYearRaw ? parseIntField(openingYearRaw) : null,
    clear_opening_year: Boolean(editId && !openingYearRaw),
    opening_shares: parsedShares ?? Number(sharesRaw),
    // Share par value frequently has 3+ decimals (e.g. "2.375" or "0.125" NOK per share),
    // so a single dot must stay a decimal mark in both Norwegian and English modes.
    opening_par_value: normAmount('opening_par_value', '0', 6, false),
    opening_share_capital: normAmount('opening_share_capital', '0.00', 2),
    opening_paid_in_capital: normAmount('opening_paid_in_capital', '0.00', 2),
    opening_paid_in_premium: normAmount('opening_paid_in_premium', '0.00', 2),
  };
}

/** Read shareholder creation/update payload from `#holder-form`. */
export function readShareholderFormPayload(holderForm: HTMLFormElement, editId: string) {
  const kind = el<HTMLSelectElement>('#holder-kind').value as 'person' | 'selskap' | 'utenlandsk';
  const openingHoldings: Record<number, number> = {};
  for (const inp of holderForm.querySelectorAll<HTMLInputElement>('input[data-opening-class]')) {
    const scId = parseIntField(inp.dataset.openingClass ?? '');
    const qty = parseIntField(inp.value || '0');
    if (scId !== null && qty !== null && qty >= 0) openingHoldings[scId] = qty;
  }

  const fnrRaw = el<HTMLInputElement>('#holder-fnr').value.trim();
  return {
    kind,
    name: el<HTMLInputElement>('#holder-name').value.trim(),
    national_id: kind === 'person' ? fnrRaw || (editId ? undefined : null) : null,
    orgnr: kind === 'selskap' ? el<HTMLInputElement>('#holder-orgnr').value.trim() || null : null,
    foreign_id:
      kind === 'utenlandsk'
        ? el<HTMLInputElement>('#holder-foreign-id').value.trim() || null
        : null,
    country_code: el<HTMLInputElement>('#holder-country').value.trim().toUpperCase() || 'NO',
    address: el<HTMLInputElement>('#holder-address').value.trim() || null,
    postal_code: el<HTMLInputElement>('#holder-postal').value.trim() || null,
    city: el<HTMLInputElement>('#holder-city').value.trim() || null,
    email: el<HTMLInputElement>('#holder-email').value.trim() || null,
    is_own_shares: el<HTMLInputElement>('#holder-own').checked,
    opening_holdings: openingHoldings,
  };
}
