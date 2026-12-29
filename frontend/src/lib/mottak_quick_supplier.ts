/**
 * Inline supplier creation («Ny leverandør») shared by Mottatt (`/innkommende/`)
 * and Leverandørfaktura (`/leverandorfaktura/`).
 *
 * Lets users create and immediately select a new supplier without leaving the
 * current booking form, with optional Brønnøysundregistrene lookup (by 9-digit
 * orgnr or company name), Brreg standing warnings, inline duplicate detection,
 * and an auto-collapsed «Adresse og land (valgfritt)» section for foreign or
 * custom-address suppliers.
 */

import {
  ApiError,
  createParty,
  lookupUnit,
  searchUnits,
  type Party,
  type RegisteredUnit,
} from './api';
import { reportUnexpectedError } from './clienterrors';
import { normaliseCountryCode, populateCountrySelect } from './countries';
import { clearStatus, el, maybe, setStatus, show } from './dom';
import { isoDate, orgnummer } from './format';
import { t } from './i18n';

/** Strip spaces and separators from an orgnr input. */
export function normalizeOrgnrDigits(raw: string): string {
  return raw.replace(/\D+/g, '');
}

/**
 * Resolve a safe two-letter ISO 3166-1 alpha-2 country code from a Brreg unit.
 *
 * `POST /parties` strictly requires an ISO-2 code (for example `NO` or `SE`), so
 * never forward an unnormalised display name like `"Norge"` from a register hit.
 */
export function resolveQuickSupplierCountry(unit: RegisteredUnit | null | undefined): string {
  return normaliseCountryCode(unit?.country) ?? 'NO';
}

/** Find an already-registered supplier sharing the same 9-digit Norwegian orgnr. */
export function findDuplicateSupplierByOrgnr(
  suppliers: readonly Party[],
  rawOrgnr: string,
): Party | null {
  const digits = normalizeOrgnrDigits(rawOrgnr);
  if (digits.length !== 9) return null;
  return (
    suppliers.find((party) => party.orgnr !== null && normalizeOrgnrDigits(party.orgnr) === digits) ??
    null
  );
}

/** Format a compact one-line address summary from a Brønnøysundregistrene match. */
export function formatUnitAddressSummary(unit: RegisteredUnit): string {
  const parts = [
    unit.address_line?.trim() || '',
    [unit.postal_code?.trim() || '', unit.city?.trim() || ''].filter(Boolean).join(' '),
  ].filter(Boolean);
  return parts.join(', ');
}

/** Localized Brønnøysund standing warnings (deleted, bankrupt, liquidation). */
export function formatBrregStandingWarnings(unit: RegisteredUnit): string[] {
  const warnings: string[] = [];
  if (unit.deleted_on) {
    warnings.push(
      t(
        `Slettet i Enhetsregisteret ${isoDate(unit.deleted_on)}`,
        `Deleted in Brønnøysundregistrene ${isoDate(unit.deleted_on)}`,
      ),
    );
  }
  if (unit.bankrupt) warnings.push(t('Registrert konkurs', 'Registered bankrupt'));
  if (unit.under_liquidation) warnings.push(t('Under avvikling', 'Under liquidation'));
  if (unit.under_forced_liquidation) {
    warnings.push(t('Under tvangsavvikling', 'Under forced liquidation'));
  }
  return warnings;
}

/** True when Enhetsregisteret flags bankruptcy, liquidation, or deletion on this unit. */
export function hasBrregStandingWarning(unit: RegisteredUnit): boolean {
  return Boolean(
    unit.deleted_on || unit.bankrupt || unit.under_liquidation || unit.under_forced_liquidation,
  );
}

/** Format the quiet one-line confirmation note shown after a Brreg match. */
export function formatBrregUnitNote(unit: RegisteredUnit): string {
  const addr = formatUnitAddressSummary(unit);
  const standingWarnings = formatBrregStandingWarnings(unit);
  const vatStatus = unit.registered_in_vat_register
    ? t('MVA-registrert', 'VAT registered')
    : t('Ikke i MVA-registeret', 'Not VAT registered');
  const details = [...standingWarnings, addr, vatStatus].filter(Boolean).join(' · ');
  return t(
    `Hentet fra Enhetsregisteret: ${details}`,
    `Fetched from Brønnøysundregistrene: ${details}`,
  );
}

export interface MottakQuickSupplierHints {
  name?: string | null;
  orgnr?: string | null;
}

export interface MottakQuickSupplierController {
  isOpen: () => boolean;
  close: () => void;
  reset: () => void;
}

export interface QuickSupplierDomRefs {
  toggleBtn: HTMLButtonElement;
  panel: HTMLElement;
  nameInput: HTMLInputElement;
  orgnrInput: HTMLInputElement;
  lookupBtn: HTMLButtonElement;
  resultsList: HTMLUListElement;
  addressNote: HTMLElement;
  statusEl: HTMLParagraphElement;
  saveBtn: HTMLButtonElement;
  cancelBtn: HTMLButtonElement;
  moreDetails?: HTMLDetailsElement | null;
  countryBadge?: HTMLElement | null;
  countrySelect?: HTMLSelectElement | null;
  addressLineInput?: HTMLInputElement | null;
  postalCodeInput?: HTMLInputElement | null;
  cityInput?: HTMLInputElement | null;
}

/** Resolve all DOM refs emitted by `<QuickSupplierPanel idPrefix={prefix} />`. */
export function queryQuickSupplierRefs(prefix = ''): QuickSupplierDomRefs {
  return {
    toggleBtn: el<HTMLButtonElement>(`#${prefix}new-supplier-toggle`),
    panel: el(`#${prefix}new-supplier-panel`),
    nameInput: el<HTMLInputElement>(`#${prefix}quick-supplier-name`),
    orgnrInput: el<HTMLInputElement>(`#${prefix}quick-supplier-orgnr`),
    lookupBtn: el<HTMLButtonElement>(`#${prefix}quick-supplier-lookup`),
    resultsList: el<HTMLUListElement>(`#${prefix}quick-supplier-results`),
    addressNote: el(`#${prefix}quick-supplier-address`),
    statusEl: el<HTMLParagraphElement>(`#${prefix}quick-supplier-status`),
    saveBtn: el<HTMLButtonElement>(`#${prefix}quick-supplier-save`),
    cancelBtn: el<HTMLButtonElement>(`#${prefix}quick-supplier-cancel`),
    moreDetails: maybe<HTMLDetailsElement>(`#${prefix}quick-supplier-more`),
    countryBadge: maybe<HTMLElement>(`#${prefix}quick-supplier-country-badge`),
    countrySelect: maybe<HTMLSelectElement>(`#${prefix}quick-supplier-country`),
    addressLineInput: maybe<HTMLInputElement>(`#${prefix}quick-supplier-address-line`),
    postalCodeInput: maybe<HTMLInputElement>(`#${prefix}quick-supplier-postal-code`),
    cityInput: maybe<HTMLInputElement>(`#${prefix}quick-supplier-city`),
  };
}

/** Mount the collapsible inline supplier creation panel. */
export function mountMottakQuickSupplier(
  options: QuickSupplierDomRefs & {
    getCompanyId: () => number;
    getSuppliers: () => readonly Party[];
    getHints?: () => MottakQuickSupplierHints;
    onCreatedOrMatched: (party: Party, mode: 'created' | 'existing') => void;
  },
): MottakQuickSupplierController {
  const {
    toggleBtn,
    panel,
    nameInput,
    orgnrInput,
    lookupBtn,
    resultsList,
    addressNote,
    statusEl,
    saveBtn,
    cancelBtn,
    moreDetails = null,
    countryBadge = null,
    countrySelect = null,
    addressLineInput = null,
    postalCodeInput = null,
    cityInput = null,
    getCompanyId,
    getSuppliers,
    getHints = (): MottakQuickSupplierHints => ({}),
    onCreatedOrMatched,
  } = options;

  let matchedUnit: RegisteredUnit | null = null;
  let lastAutoLookedUpOrgnr = '';
  let lookupSeq = 0;
  let saving = false;

  // Allow pasting formatted VAT numbers like "NO 999 888 777 MVA" without
  // truncating away the last digits before `normalizeOrgnrDigits` runs.
  if (orgnrInput.maxLength > 0 && orgnrInput.maxLength < 24) {
    orgnrInput.maxLength = 24;
  }

  const syncCountryBadge = (): void => {
    if (!countrySelect || !countryBadge) return;
    const code = normaliseCountryCode(countrySelect.value) ?? 'NO';
    if (code !== 'NO') {
      countryBadge.textContent = code;
      show(countryBadge, true);
    } else {
      countryBadge.textContent = '';
      show(countryBadge, false);
    }
  };

  if (countrySelect) {
    populateCountrySelect(countrySelect, 'NO');
    syncCountryBadge();
    countrySelect.addEventListener('change', syncCountryBadge);
  }

  const isOpen = (): boolean => !panel.hidden;

  const syncDuplicateState = (): Party | null => {
    const existing = findDuplicateSupplierByOrgnr(getSuppliers(), orgnrInput.value);
    if (existing !== null) {
      saveBtn.textContent = t('Velg eksisterende', 'Select existing');
      setStatus(
        statusEl,
        t(
          `Finnes allerede som «${existing.name}». Trykk «Velg eksisterende» for å bruke den.`,
          `Already registered as "${existing.name}". Click "Select existing" to use it.`,
        ),
        'ok',
      );
      return existing;
    }
    saveBtn.textContent = t('Lagre leverandør', 'Save supplier');
    return null;
  };

  const clearBrregMatch = (): void => {
    matchedUnit = null;
    lastAutoLookedUpOrgnr = '';
    addressNote.textContent = '';
    delete addressNote.dataset.tone;
    show(addressNote, false);
  };

  const clearResults = (): void => {
    resultsList.replaceChildren();
    show(resultsList, false);
  };

  const applyBrregUnit = (unit: RegisteredUnit): void => {
    matchedUnit = unit;
    lastAutoLookedUpOrgnr = normalizeOrgnrDigits(unit.orgnr);
    nameInput.value = unit.name;
    orgnrInput.value = orgnummer(unit.orgnr);
    if (addressLineInput) addressLineInput.value = unit.address_line ?? '';
    if (postalCodeInput) postalCodeInput.value = unit.postal_code ?? '';
    if (cityInput) cityInput.value = unit.city ?? '';
    if (countrySelect) {
      populateCountrySelect(countrySelect, resolveQuickSupplierCountry(unit));
      syncCountryBadge();
    }
    addressNote.textContent = formatBrregUnitNote(unit);
    if (hasBrregStandingWarning(unit)) {
      addressNote.dataset.tone = 'warn';
    } else {
      delete addressNote.dataset.tone;
    }
    show(addressNote, true);
    clearResults();
    clearStatus(statusEl);
    syncDuplicateState();
  };

  const close = (): void => {
    show(panel, false);
    toggleBtn.setAttribute('aria-expanded', 'false');
    clearResults();
    clearStatus(statusEl);
  };

  const reset = (): void => {
    lookupSeq += 1;
    lastAutoLookedUpOrgnr = '';
    nameInput.value = '';
    orgnrInput.value = '';
    if (addressLineInput) addressLineInput.value = '';
    if (postalCodeInput) postalCodeInput.value = '';
    if (cityInput) cityInput.value = '';
    if (countrySelect) {
      populateCountrySelect(countrySelect, 'NO');
      syncCountryBadge();
    }
    if (moreDetails) moreDetails.open = false;
    saveBtn.textContent = t('Lagre leverandør', 'Save supplier');
    clearBrregMatch();
    close();
  };

  const open = (): void => {
    const hints = getHints();
    if (nameInput.value.trim() === '' && hints.name) {
      nameInput.value = hints.name.trim();
    }
    if (orgnrInput.value.trim() === '' && hints.orgnr) {
      const digits = normalizeOrgnrDigits(hints.orgnr);
      orgnrInput.value = digits.length === 9 ? orgnummer(digits) : hints.orgnr.trim();
    }
    clearStatus(statusEl);
    clearResults();
    show(panel, true);
    toggleBtn.setAttribute('aria-expanded', 'true');
    const existing = syncDuplicateState();
    const prefilledDigits = normalizeOrgnrDigits(orgnrInput.value);
    if (existing === null && prefilledDigits.length === 9 && prefilledDigits !== lastAutoLookedUpOrgnr) {
      lastAutoLookedUpOrgnr = prefilledDigits;
      void runLookup();
    }
    if (nameInput.value.trim() === '') {
      nameInput.focus();
    } else {
      orgnrInput.focus();
    }
  };

  const runLookup = async (): Promise<void> => {
    const orgDigits = normalizeOrgnrDigits(orgnrInput.value);
    const nameQuery = nameInput.value.trim();
    clearStatus(statusEl);
    clearResults();

    if (orgDigits.length !== 9 && nameQuery.length < 2) {
      setStatus(
        statusEl,
        t(
          'Skriv inn et 9-sifret organisasjonsnummer eller minst 2 tegn av leverandørnavnet for å søke i Brreg.',
          'Enter a 9-digit organisation number or at least 2 characters of the supplier name to search Brreg.',
        ),
      );
      return;
    }

    const seq = ++lookupSeq;
    lookupBtn.disabled = true;
    lookupBtn.textContent = t('Søker …', 'Searching …');

    try {
      if (orgDigits.length === 9) {
        const unit = await lookupUnit(orgDigits);
        if (seq !== lookupSeq) return;
        applyBrregUnit(unit);
        return;
      }
      const matches = await searchUnits(nameQuery, 5);
      if (seq !== lookupSeq) return;
      if (matches.length === 0) {
        setStatus(
          statusEl,
          t(
            'Fant ingen treff i Enhetsregisteret. Du kan likevel opprette leverandøren med navnet du skrev.',
            'No matches found in Brønnøysundregistrene. You can still create the supplier with the name you entered.',
          ),
        );
        return;
      }
      if (matches.length === 1) {
        applyBrregUnit(matches[0]);
        return;
      }
      for (const unit of matches) {
        const li = document.createElement('li');
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'quick-supplier-result-btn';
        const titleSpan = document.createElement('span');
        titleSpan.className = 'quick-supplier-result-name';
        titleSpan.textContent = unit.name;
        const metaParts = [orgnummer(unit.orgnr)];
        if (unit.city) metaParts.push(unit.city);
        const metaSpan = document.createElement('span');
        metaSpan.className = 'quick-supplier-result-meta';
        metaSpan.textContent = metaParts.join(' · ');
        btn.append(titleSpan, metaSpan);
        btn.addEventListener('click', () => {
          applyBrregUnit(unit);
        });
        li.append(btn);
        resultsList.append(li);
      }
      show(resultsList, true);
    } catch (error: unknown) {
      if (seq !== lookupSeq) return;
      if (!(error instanceof ApiError)) {
        reportUnexpectedError(error);
      }
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t(
              'Fikk ikke kontakt med Enhetsregisteret akkurat nå.',
              'Could not reach Brønnøysundregistrene right now.',
            ),
      );
    } finally {
      if (seq === lookupSeq) {
        lookupBtn.disabled = false;
        lookupBtn.textContent = t('Hent fra Brreg', 'Look up in Brreg');
      }
    }
  };

  const runSave = async (): Promise<void> => {
    if (saving) return;
    const name = nameInput.value.trim();
    const rawOrgnr = orgnrInput.value.trim();
    const orgnrDigits = normalizeOrgnrDigits(rawOrgnr);
    clearStatus(statusEl);

    const existing = findDuplicateSupplierByOrgnr(getSuppliers(), orgnrDigits);
    if (existing !== null) {
      reset();
      onCreatedOrMatched(existing, 'existing');
      return;
    }

    if (name === '') {
      setStatus(
        statusEl,
        t('Skriv inn navnet på leverandøren.', 'Enter the name of the supplier.'),
      );
      nameInput.focus();
      return;
    }

    if (rawOrgnr !== '' && orgnrDigits.length !== 9) {
      setStatus(
        statusEl,
        t(
          'Organisasjonsnummer må være 9 siffer (eller stå tomt).',
          'Organisation number must be 9 digits (or left blank).',
        ),
      );
      orgnrInput.focus();
      return;
    }

    saving = true;
    saveBtn.disabled = true;
    saveBtn.textContent = t('Lagrer …', 'Saving …');

    const useUnit =
      matchedUnit !== null &&
      (orgnrDigits === '' || normalizeOrgnrDigits(matchedUnit.orgnr) === orgnrDigits);

    const addressLine = addressLineInput
      ? addressLineInput.value.trim() || null
      : useUnit
        ? matchedUnit?.address_line ?? null
        : null;
    const postalCode = postalCodeInput
      ? postalCodeInput.value.trim() || null
      : useUnit
        ? matchedUnit?.postal_code ?? null
        : null;
    const city = cityInput
      ? cityInput.value.trim() || null
      : useUnit
        ? matchedUnit?.city ?? null
        : null;
    const country = countrySelect
      ? normaliseCountryCode(countrySelect.value) ?? 'NO'
      : useUnit
        ? resolveQuickSupplierCountry(matchedUnit)
        : 'NO';

    try {
      const created = await createParty(getCompanyId(), {
        party_type: 'leverandor',
        name,
        orgnr: orgnrDigits !== '' ? orgnrDigits : null,
        address_line: addressLine,
        postal_code: postalCode,
        city,
        country,
      });
      reset();
      onCreatedOrMatched(created, 'created');
    } catch (error: unknown) {
      if (!(error instanceof ApiError)) {
        reportUnexpectedError(error);
      }
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t('Vi fikk ikke opprettet leverandøren.', 'Could not create the supplier.'),
      );
    } finally {
      saving = false;
      saveBtn.disabled = false;
      saveBtn.textContent =
        findDuplicateSupplierByOrgnr(getSuppliers(), orgnrInput.value) !== null
          ? t('Velg eksisterende', 'Select existing')
          : t('Lagre leverandør', 'Save supplier');
    }
  };

  toggleBtn.addEventListener('click', () => {
    if (isOpen()) {
      close();
    } else {
      open();
    }
  });

  cancelBtn.addEventListener('click', () => {
    close();
  });

  lookupBtn.addEventListener('click', () => {
    void runLookup();
  });

  saveBtn.addEventListener('click', () => {
    void runSave();
  });

  orgnrInput.addEventListener('input', () => {
    const digits = normalizeOrgnrDigits(orgnrInput.value);
    if (matchedUnit !== null && digits !== normalizeOrgnrDigits(matchedUnit.orgnr)) {
      clearBrregMatch();
    }
    clearStatus(statusEl);
    const existing = syncDuplicateState();
    if (existing === null && digits.length === 9 && digits !== lastAutoLookedUpOrgnr) {
      lastAutoLookedUpOrgnr = digits;
      void runLookup();
    }
  });

  const handleFieldKeydown = (event: KeyboardEvent): void => {
    if (event.key === 'Enter') {
      // Never submit the outer booking form while creating a supplier inline.
      event.preventDefault();
      event.stopPropagation();
      void runSave();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      close();
      toggleBtn.focus();
    }
  };

  nameInput.addEventListener('keydown', handleFieldKeydown);
  orgnrInput.addEventListener('keydown', handleFieldKeydown);
  addressLineInput?.addEventListener('keydown', handleFieldKeydown);
  postalCodeInput?.addEventListener('keydown', handleFieldKeydown);
  cityInput?.addEventListener('keydown', handleFieldKeydown);
  panel.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      close();
      toggleBtn.focus();
    }
  });

  return { isOpen, close, reset };
}
