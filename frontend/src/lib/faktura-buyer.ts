/**
 * Pure formatting, completeness and search helpers for the compact buyer pill
 * and collapsible «Avansert» summary on `/faktura/`.
 */

import type { Party, PdfStyle, RegisteredUnit } from './api';
import { countryDisplayName } from './countries';
import { orgnummer } from './format';
import { t } from './i18n';
import { normalizePdfStyle, pdfStyleLabel } from './pdfstyle';

const digitsOf = (text: string): string => text.replace(/\D+/g, '');

export interface BuyerSnapshot {
  partyId: number | null;
  name: string;
  orgnr: string;
  addressLine: string;
  postalCode: string;
  city: string;
  country: string;
  isBusiness: boolean;
  deletedOn?: string | null;
  bankrupt?: boolean;
  underLiquidation?: boolean;
}

export interface BuyerCompleteness {
  hasAnyData: boolean;
  complete: boolean;
  tone: 'ok' | 'warn' | 'empty';
  issueLabel: string | null;
}

/**
 * Evaluate whether the current buyer satisfies § 5-1-2 enough to display the
 * green completion check on the compact buyer pill.
 *
 * The backend remains authoritative at review/issue time; this check only
 * drives the visual completion cue so the seller immediately sees whether
 * name + (orgnr or address) are in place.
 */
export function evaluateBuyerCompleteness(buyer: BuyerSnapshot): BuyerCompleteness {
  const name = buyer.name.trim();
  const orgnrDigits = digitsOf(buyer.orgnr);
  const addressLine = buyer.addressLine.trim();
  const postalCode = buyer.postalCode.trim();
  const city = buyer.city.trim();

  const hasAnyData =
    buyer.partyId !== null ||
    name !== '' ||
    orgnrDigits !== '' ||
    addressLine !== '' ||
    postalCode !== '' ||
    city !== '';

  if (!hasAnyData) {
    return { hasAnyData: false, complete: false, tone: 'empty', issueLabel: null };
  }

  if (buyer.deletedOn) {
    return {
      hasAnyData: true,
      complete: false,
      tone: 'warn',
      issueLabel: t('Slettet i Enhetsregisteret', 'Deleted in Enhetsregisteret'),
    };
  }

  if (buyer.bankrupt) {
    return {
      hasAnyData: true,
      complete: false,
      tone: 'warn',
      issueLabel: t('Under konkurs', 'In bankruptcy'),
    };
  }

  if (orgnrDigits !== '' && orgnrDigits.length !== 9) {
    return {
      hasAnyData: true,
      complete: false,
      tone: 'warn',
      issueLabel: t('Org.nr. må ha 9 siffer', 'Org. no. must be 9 digits'),
    };
  }

  if (name === '') {
    return {
      hasAnyData: true,
      complete: false,
      tone: 'warn',
      issueLabel: t('Mangler kjøpernavn', 'Missing buyer name'),
    };
  }

  const hasValidOrgnr = orgnrDigits.length === 9;
  const hasAddress = addressLine !== '' && (postalCode !== '' || city !== '');
  if (!hasValidOrgnr && !hasAddress) {
    return {
      hasAnyData: true,
      complete: false,
      tone: 'warn',
      issueLabel: t('Mangler org.nr. eller adresse', 'Missing org. no. or address'),
    };
  }

  return { hasAnyData: true, complete: true, tone: 'ok', issueLabel: null };
}

/**
 * Format the single-line postal address shown on the Posten-style buyer pill:
 * street address, postal code + city, and country name.
 */
export function formatBuyerAddressLine(
  buyer: Pick<BuyerSnapshot, 'addressLine' | 'postalCode' | 'city' | 'country'>,
): string {
  const street = buyer.addressLine.trim();
  const place = [buyer.postalCode.trim(), buyer.city.trim()].filter(Boolean).join(' ');
  const countryCode = (buyer.country || 'NO').trim().toUpperCase();
  const country = countryDisplayName(countryCode);
  return [street, place, country].filter(Boolean).join(', ');
}

/**
 * Format an orgnr cleanly as `999 999 999` when 9 digits, or the raw trimmed
 * text while partially entered.
 */
export function formatBuyerOrgnr(raw: string): string {
  const digits = digitsOf(raw);
  if (digits.length === 9) return orgnummer(digits);
  return raw.trim();
}

/**
 * Filter saved customers for the buyer combobox, ranking prefix matches ahead
 * of substring matches.
 */
export function filterSavedParties(
  parties: readonly Party[],
  query: string,
  limit = 6,
): Party[] {
  const needle = query.trim().toLowerCase();
  const needleDigits = digitsOf(query);
  if (needle === '') {
    return parties.slice(0, limit);
  }

  const prefix: Party[] = [];
  const contains: Party[] = [];
  for (const party of parties) {
    const nameLower = party.name.toLowerCase();
    const orgDigits = digitsOf(party.orgnr ?? '');
    const cityLower = (party.city ?? '').toLowerCase();
    const addrLower = (party.address_line ?? '').toLowerCase();

    if (
      nameLower.startsWith(needle) ||
      (needleDigits.length >= 2 && orgDigits.startsWith(needleDigits))
    ) {
      prefix.push(party);
    } else if (
      nameLower.includes(needle) ||
      cityLower.includes(needle) ||
      addrLower.includes(needle) ||
      (needleDigits.length >= 2 && orgDigits.includes(needleDigits))
    ) {
      contains.push(party);
    }
  }
  return [...prefix, ...contains].slice(0, limit);
}

/**
 * Remove Enhetsregisteret search results whose orgnr already exists in the
 * company's saved customer list so the dropdown never shows duplicate rows.
 */
export function dedupeRegisterHits(
  units: readonly RegisteredUnit[],
  savedParties: readonly Party[],
): RegisteredUnit[] {
  const savedOrgnrs = new Set(
    savedParties.map((p) => digitsOf(p.orgnr ?? '')).filter((d) => d.length === 9),
  );
  return units.filter((unit) => !savedOrgnrs.has(digitsOf(unit.orgnr)));
}

export interface AdvancedSummaryInput {
  deliveryPlace: string;
  currencyCode: string;
  language: string;
  discountMode: string;
  discountValue: string;
  kidEnabled: boolean;
  kidManual: boolean;
  isBusiness: boolean;
  reverseCharge: boolean;
  orderReference: string;
  pdfStyle?: PdfStyle | string;
}

export interface AdvancedSummary {
  /** Compact muted text summarizing the standard defaults currently in effect. */
  defaultsText: string;
  /** Highlighted chips for every non-default or explicitly customized option. */
  activeChips: string[];
}

/**
 * Summarize the collapsed «Avansert» section so the user sees every active
 * setting at a glance without expanding the drawer.
 */
export function summarizeAdvancedSettings(input: AdvancedSummaryInput): AdvancedSummary {
  const activeChips: string[] = [];

  if (!input.isBusiness) {
    activeChips.push(t('Privatperson', 'Private individual'));
  }
  if (input.reverseCharge) {
    activeChips.push(t('Omvendt avgiftsplikt', 'Reverse charge'));
  }
  if (input.currencyCode && input.currencyCode !== 'NOK') {
    activeChips.push(input.currencyCode);
  }
  if (input.language === 'en') {
    activeChips.push(t('Engelsk PDF', 'English PDF'));
  }
  const discountVal = input.discountValue.trim();
  const hasPositiveDiscount =
    discountVal !== '' && !discountVal.startsWith('-') && /[1-9]/.test(discountVal);
  if (input.discountMode === 'percent' && hasPositiveDiscount) {
    activeChips.push(t(`Rabatt ${discountVal} %`, `Discount ${discountVal}%`));
  } else if (input.discountMode === 'amount' && hasPositiveDiscount) {
    const ccy = (input.currencyCode || 'NOK').trim().toUpperCase();
    const unitNb = ccy === 'NOK' ? 'kr' : ccy;
    const unitEn = ccy === 'NOK' ? 'NOK' : ccy;
    activeChips.push(t(`Rabatt ${discountVal} ${unitNb}`, `Discount ${discountVal} ${unitEn}`));
  }
  if (!input.kidEnabled) {
    activeChips.push(t('Uten KID', 'No KID'));
  } else if (input.kidManual) {
    activeChips.push(t('Egen KID', 'Custom KID'));
  }
  if (input.orderReference.trim() !== '') {
    activeChips.push(`PO ${input.orderReference.trim()}`);
  }
  const style = normalizePdfStyle(input.pdfStyle);
  if (style !== 'standard') {
    activeChips.push(pdfStyleLabel(style));
  }

  const defaults: string[] = [];
  if (input.deliveryPlace.trim() !== '') {
    defaults.push(input.deliveryPlace.trim());
  }
  if (!input.currencyCode || input.currencyCode === 'NOK') {
    defaults.push('NOK');
  }
  if (input.language !== 'en') {
    defaults.push(t('Norsk', 'Norwegian'));
  }
  if (input.kidEnabled && !input.kidManual) {
    defaults.push('KID');
  }

  return {
    defaultsText: defaults.join(' · '),
    activeChips,
  };
}
