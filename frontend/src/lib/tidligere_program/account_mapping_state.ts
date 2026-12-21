/**
 * Pure state, grouping, slot-allocation, validation, and payload helpers for
 * pre-posting SAF-T account mapping on `/tidligere-program/`.
 *
 * Kept free of DOM references so every invariant can be unit-tested directly
 * under Vitest (`account_mapping.test.ts`). The server (`saft/mapping.py`)
 * remains the authoritative validator on `PUT .../kontokobling`.
 */

import type {
  LedgerAccount,
  SaftAccountMappingEntry,
  SaftAccountMappingUpdateItem,
  SaftMoveReview,
  SaftSourceAccount,
} from '../api';

export const BANK_SPLIT_BASES = new Set(['1920', '1950', '1960']);
export const PAYMENT_ACCOUNTS = new Set(['1900', '1920']);

/**
 * Accounts Myntos locks for internal bookkeeping mechanics (reskontro, VAT,
 * equity/closing) that can never be marked as bank accounts. Mirrors
 * `kontoplan.LOCKED_ACCOUNTS - PAYMENT_ACCOUNTS`.
 */
export const LOCKED_NON_BANK_ACCOUNTS = new Set([
  '1500',
  '2050',
  '2060',
  '2080',
  '2400',
  '2500',
  '2700',
  '2710',
  '2740',
  '8300',
  '8320',
  '8800',
  '8960',
  '8990',
]);

export interface MappingDraftEntry {
  target_number: string;
  description: string | null;
  is_bank_account: boolean | null;
}

export type MappingDraft = Record<string, MappingDraftEntry>;

export interface CollisionGroup {
  base: string;
  accounts: SaftSourceAccount[];
}

export interface EffectiveAccountState {
  targetNumber: string;
  targetDescription: string;
  targetExists: boolean;
  isBankAccount: boolean;
  isLocallyEdited: boolean;
  isRemapped: boolean;
}

export interface ImportedBankLink {
  number: string;
  description: string;
}

export type MappingValidationResult = { ok: true } | { ok: false; error: string };

/** True when a decimal string represents zero (no floating-point conversion). */
export function isZeroAmount(amount: string): boolean {
  return /^[-+]?0+(?:\.0+)?$/.test(amount.trim());
}

/** True for NS 4102 balance-sheet classes (1–2), false for P&L classes (3–8). */
export function isBalanceSheetNumber(number: string): boolean {
  return number.startsWith('1') || number.startsWith('2');
}

/** Mirrors `saft.mapping.is_bank_series_target`: 192x, 195x, and 1960–1989. */
export function isBankSeriesTarget(number: string | null): boolean {
  if (number === null || !/^\d{4}$/.test(number)) return false;
  return number.startsWith('192') || number.startsWith('195') || (number >= '1960' && number <= '1989');
}

/** Strip redundant leading source-account codes from a file's AccountDescription. */
export function cleanSourceDescription(
  sourceId: string,
  rawDescription: string,
  fallbackPrefix = 'Konto',
): string {
  const trimmed = rawDescription.trim();
  const id = sourceId.trim();
  if (trimmed !== '' && id !== '') {
    const escaped = id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const stripped = trimmed.replace(new RegExp(`^${escaped}[\\s:\\-\u2013]+`, 'i'), '').trim();
    if (stripped !== '') return stripped.slice(0, 255);
  }
  return (trimmed || `${fallbackPrefix} ${sourceId}`).slice(0, 255);
}

/**
 * Colliding bank sub-account groups (e.g. Fiken `1920:01` + `1920:02`).
 *
 * Returns an empty list for single-bank imports so the default review stays
 * completely uncluttered for the 90% single-bank case.
 */
export function bankCollisionGroups(accounts: SaftSourceAccount[]): CollisionGroup[] {
  const byGroup = new Map<string, SaftSourceAccount[]>();
  for (const acc of accounts) {
    if (acc.locked_reason !== null || acc.collision_group === null) continue;
    const list = byGroup.get(acc.collision_group) ?? [];
    list.push(acc);
    byGroup.set(acc.collision_group, list);
  }
  const groups: CollisionGroup[] = [];
  for (const [base, list] of [...byGroup.entries()].sort(([a], [b]) => a.localeCompare(b))) {
    if (list.length < 2) continue;
    const isBankGroup =
      BANK_SPLIT_BASES.has(base) ||
      list.some((acc) => acc.is_bank_account || acc.bank_account_number !== null);
    if (isBankGroup) groups.push({ base, accounts: list });
  }
  return groups;
}

/** Flat list of colliding bank sub-accounts shown in «Bankkontoer i filen». */
export function splitBankCandidates(accounts: SaftSourceAccount[]): SaftSourceAccount[] {
  return bankCollisionGroups(accounts).flatMap((group) => group.accounts);
}

/** Non-bank colliding sub-account groups (e.g. `2220:01` + `2220:02`), collapsed by default. */
export function otherCollisionGroups(accounts: SaftSourceAccount[]): CollisionGroup[] {
  const bankBases = new Set(bankCollisionGroups(accounts).map((group) => group.base));
  const byGroup = new Map<string, SaftSourceAccount[]>();
  for (const acc of accounts) {
    if (acc.locked_reason !== null || acc.collision_group === null) continue;
    if (bankBases.has(acc.collision_group)) continue;
    const list = byGroup.get(acc.collision_group) ?? [];
    list.push(acc);
    byGroup.set(acc.collision_group, list);
  }
  const groups: CollisionGroup[] = [];
  for (const [base, list] of [...byGroup.entries()].sort(([a], [b]) => a.localeCompare(b))) {
    if (list.length >= 2) groups.push({ base, accounts: list });
  }
  return groups;
}

/** Flat list of non-bank colliding sub-accounts shown in the collapsed disclosure. */
export function otherCollisionCandidates(accounts: SaftSourceAccount[]): SaftSourceAccount[] {
  return otherCollisionGroups(accounts).flatMap((group) => group.accounts);
}

function candidatePoolFor(base: string): string[] {
  if (base === '1920') {
    const pool: string[] = [];
    for (let n = 1921; n <= 1929; n++) pool.push(String(n));
    for (let n = 1960; n <= 1989; n++) pool.push(String(n));
    return pool;
  }
  if (base === '1950') {
    return Array.from({ length: 9 }, (_, i) => String(1951 + i));
  }
  if (base === '1960') {
    return Array.from({ length: 29 }, (_, i) => String(1961 + i));
  }
  const numeric = Number.parseInt(base, 10);
  if (!Number.isFinite(numeric) || numeric < 1000 || numeric > 8999) return [];
  const pool: string[] = [];
  const decadeStart = Math.floor(numeric / 10) * 10;
  for (let n = decadeStart + 1; n <= decadeStart + 9; n++) {
    const candidate = String(n);
    if (candidate !== base) pool.push(candidate);
  }
  const hundredStart = Math.floor(numeric / 100) * 100;
  for (let n = numeric + 1; n < hundredStart + 100; n++) {
    const candidate = String(n);
    if (!pool.includes(candidate) && candidate !== base) pool.push(candidate);
  }
  return pool;
}

/** Pick the next free 4-digit account number in the base account's safe series. */
export function nextFreeBankNumber(
  base: string,
  existingNumbers: Iterable<string>,
  draftTargets: Iterable<string> = [],
): string | null {
  const taken = new Set<string>();
  for (const num of existingNumbers) taken.add(num);
  for (const num of draftTargets) taken.add(num);
  taken.add(base);
  for (const candidate of candidatePoolFor(base)) {
    if (!taken.has(candidate) && !LOCKED_NON_BANK_ACCOUNTS.has(candidate)) {
      return candidate;
    }
  }
  return null;
}

function normalizeDescription(value: string | null | undefined): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim().slice(0, 255);
  return trimmed === '' ? null : trimmed;
}

/** Build the baseline draft matching the server's currently reviewed mapping. */
export function initialMappingDraft(
  accounts: SaftSourceAccount[],
  reviewMappings?: Record<string, SaftAccountMappingEntry>,
): MappingDraft {
  const draft: MappingDraft = {};
  if (reviewMappings !== undefined) {
    for (const [sourceId, entry] of Object.entries(reviewMappings)) {
      draft[sourceId] = {
        target_number: entry.target_number,
        description: normalizeDescription(entry.description),
        is_bank_account: entry.is_bank_account ?? null,
      };
    }
  }
  // Fallback when tests or partial payloads provide source_accounts without account_mappings.
  for (const acc of accounts) {
    if (acc.locked_reason !== null || Object.hasOwn(draft, acc.source_id)) continue;
    if (acc.default_target !== null && acc.target_number !== acc.default_target) {
      draft[acc.source_id] = {
        target_number: acc.target_number,
        description: acc.target_exists ? null : normalizeDescription(acc.target_description),
        is_bank_account: acc.is_bank_account ? true : null,
      };
    }
  }
  return draft;
}

function isEntryNoop(
  acc: SaftSourceAccount | undefined,
  entry: MappingDraftEntry,
  existingByNumber?: ReadonlyMap<string, LedgerAccount>,
): boolean {
  if (acc === undefined || acc.default_target === null) return false;
  if (entry.target_number !== acc.default_target) return false;
  const exists =
    existingByNumber !== undefined
      ? existingByNumber.has(entry.target_number)
      : acc.target_number === entry.target_number && acc.target_exists;
  return exists && entry.is_bank_account !== true && normalizeDescription(entry.description) === null;
}

function normalizedDraftMap(
  accounts: SaftSourceAccount[],
  draft: MappingDraft,
  existingByNumber?: ReadonlyMap<string, LedgerAccount>,
): Map<string, MappingDraftEntry> {
  const bySource = new Map(accounts.map((acc) => [acc.source_id, acc]));
  const result = new Map<string, MappingDraftEntry>();
  for (const sourceId of Object.keys(draft).sort()) {
    const raw = draft[sourceId];
    if (raw === undefined) continue;
    const acc = bySource.get(sourceId);
    if (acc !== undefined && (acc.locked_reason === 'reskontro' || acc.locked_reason === 'mva')) {
      continue;
    }
    const target = raw.target_number.trim();
    const exists =
      existingByNumber !== undefined
        ? existingByNumber.has(target)
        : acc !== undefined && acc.target_number === target && acc.target_exists;
    const normalized: MappingDraftEntry = {
      target_number: target,
      description: exists ? null : normalizeDescription(raw.description),
      is_bank_account: raw.is_bank_account ?? null,
    };
    if (isEntryNoop(acc, normalized, existingByNumber)) continue;
    result.set(sourceId, normalized);
  }
  return result;
}

/** True when `draft` differs from the server's reviewed mapping state. */
export function hasDraftChanges(
  accounts: SaftSourceAccount[],
  draft: MappingDraft,
  reviewMappings?: Record<string, SaftAccountMappingEntry>,
  existingByNumber?: ReadonlyMap<string, LedgerAccount>,
): boolean {
  const baseline = normalizedDraftMap(
    accounts,
    initialMappingDraft(accounts, reviewMappings),
    existingByNumber,
  );
  const current = normalizedDraftMap(accounts, draft, existingByNumber);
  if (baseline.size !== current.size) return true;
  for (const [sourceId, baseEntry] of baseline.entries()) {
    const curEntry = current.get(sourceId);
    if (curEntry === undefined) return true;
    if (
      curEntry.target_number !== baseEntry.target_number ||
      curEntry.description !== baseEntry.description ||
      curEntry.is_bank_account !== baseEntry.is_bank_account
    ) {
      return true;
    }
  }
  return false;
}

/**
 * Serialize the active draft into the exact `mappings` array sent to
 * `PUT .../kontokobling`.
 *
 * Returning `[]` when everything is back on 4-digit defaults intentionally tells
 * the backend to store `{}` (overriding automatic bank splits and merging onto
 * the base 4-digit accounts).
 */
export function buildMappingPayload(
  accounts: SaftSourceAccount[],
  draft: MappingDraft,
  existingByNumber?: ReadonlyMap<string, LedgerAccount>,
): SaftAccountMappingUpdateItem[] {
  const normalized = normalizedDraftMap(accounts, draft, existingByNumber);
  const payload: SaftAccountMappingUpdateItem[] = [];
  for (const [source_id, entry] of normalized.entries()) {
    payload.push({
      source_id,
      target_number: entry.target_number,
      description: entry.description,
      is_bank_account: entry.is_bank_account,
    });
  }
  return payload;
}

/** Effective target, description, existence, and edit status for one row. */
export function effectiveAccountState(
  acc: SaftSourceAccount,
  draft: MappingDraft,
  initial: MappingDraft,
  existingByNumber?: ReadonlyMap<string, LedgerAccount>,
): EffectiveAccountState {
  if (acc.locked_reason !== null) {
    return {
      targetNumber: acc.target_number,
      targetDescription: acc.target_description,
      targetExists: acc.target_exists,
      isBankAccount: acc.is_bank_account,
      isLocallyEdited: false,
      isRemapped: false,
    };
  }
  const entry = draft[acc.source_id];
  const initEntry = initial[acc.source_id];
  const targetNumber = entry?.target_number ?? acc.default_target ?? acc.target_number;

  const existing = existingByNumber?.get(targetNumber);
  const targetExists =
    existing !== undefined
      ? true
      : existingByNumber !== undefined
        ? false
        : targetNumber === acc.target_number
          ? acc.target_exists
          : PAYMENT_ACCOUNTS.has(targetNumber);

  let targetDescription: string;
  if (existing !== undefined) {
    targetDescription = existing.description;
  } else if (entry?.description) {
    targetDescription = entry.description;
  } else if (targetNumber === acc.target_number) {
    targetDescription = acc.target_description;
  } else {
    targetDescription = cleanSourceDescription(
      acc.source_id,
      acc.description,
      BANK_SPLIT_BASES.has(acc.default_target ?? '') ? 'Bankkonto' : 'Konto',
    );
  }

  const isBankAccount =
    PAYMENT_ACCOUNTS.has(targetNumber) ||
    (existing !== undefined && existing.is_bank_account) ||
    entry?.is_bank_account === true ||
    (entry === undefined && targetNumber === acc.target_number && acc.is_bank_account) ||
    (!targetExists &&
      entry?.is_bank_account !== false &&
      (isBankSeriesTarget(targetNumber) ||
        (BANK_SPLIT_BASES.has(acc.default_target ?? '') && isBalanceSheetNumber(targetNumber))));

  const sameAsInitial =
    (entry?.target_number ?? acc.default_target ?? acc.target_number) ===
      (initEntry?.target_number ?? acc.default_target ?? acc.target_number) &&
    normalizeDescription(entry?.description) === normalizeDescription(initEntry?.description) &&
    (entry?.is_bank_account ?? null) === (initEntry?.is_bank_account ?? null);

  return {
    targetNumber,
    targetDescription,
    targetExists,
    isBankAccount,
    isLocallyEdited: !sameAsInitial,
    isRemapped: acc.default_target !== null && targetNumber !== acc.default_target,
  };
}

/** True if any account in `group` currently maps away from `group.base`. */
export function isGroupSplit(group: CollisionGroup, draft: MappingDraft): boolean {
  return group.accounts.some((acc) => {
    const target = draft[acc.source_id]?.target_number ?? acc.default_target ?? acc.target_number;
    return target !== group.base;
  });
}

/** Merge every account in `groups` back onto its 4-digit default target. */
export function mergeGroupsInDraft(groups: CollisionGroup[], draft: MappingDraft): MappingDraft {
  const next: MappingDraft = { ...draft };
  for (const group of groups) {
    for (const acc of group.accounts) {
      delete next[acc.source_id];
    }
  }
  return next;
}

/**
 * Split every account in `groups` onto sequential free 4-digit accounts while
 * preserving untouched overrides outside those groups.
 */
export function splitGroupsInDraft(
  groups: CollisionGroup[],
  allAccounts: SaftSourceAccount[],
  draft: MappingDraft,
  existingNumbers: Iterable<string> = [],
): MappingDraft {
  const next: MappingDraft = { ...draft };
  const taken = new Set<string>(existingNumbers);
  for (const acc of allAccounts) {
    if (acc.target_exists) taken.add(acc.target_number);
  }
  for (const entry of Object.values(next)) {
    taken.add(entry.target_number);
  }

  for (const group of groups) {
    const isBankGroup =
      BANK_SPLIT_BASES.has(group.base) ||
      group.accounts.some((acc) => acc.is_bank_account || acc.bank_account_number !== null);
    const primary =
      group.accounts.find((acc) => acc.source_id === group.base) ?? group.accounts[0];
    if (primary === undefined) continue;

    if (isBankGroup && !PAYMENT_ACCOUNTS.has(group.base)) {
      next[primary.source_id] = {
        target_number: group.base,
        description: cleanSourceDescription(primary.source_id, primary.description, 'Bankkonto'),
        is_bank_account: true,
      };
    } else {
      delete next[primary.source_id];
    }
    taken.add(group.base);

    for (const acc of group.accounts) {
      if (acc.source_id === primary.source_id) continue;
      const currentTarget = next[acc.source_id]?.target_number;
      if (currentTarget !== undefined && currentTarget !== group.base) {
        taken.add(currentTarget);
        continue;
      }
      const slot = nextFreeBankNumber(group.base, taken);
      if (slot === null) continue;
      taken.add(slot);
      next[acc.source_id] = {
        target_number: slot,
        description: cleanSourceDescription(
          acc.source_id,
          acc.description,
          isBankGroup ? 'Bankkonto' : 'Konto',
        ),
        is_bank_account: isBankGroup ? true : null,
      };
    }
  }
  return next;
}

/** Client-side guardrail check mirroring backend `validate_account_mappings`. */
export function validateMappingChoice(options: {
  source: SaftSourceAccount;
  targetNumber: string;
  isBankAccount: boolean | null;
  existingByNumber?: ReadonlyMap<string, LedgerAccount>;
}): MappingValidationResult {
  const { source, isBankAccount, existingByNumber } = options;
  const target = options.targetNumber.trim();

  if (source.locked_reason === 'reskontro') {
    if (target !== source.default_target) {
      return { ok: false, error: 'Reskontrokontoer kan ikke flyttes til en annen konto.' };
    }
  }
  if (source.locked_reason === 'mva') {
    if (target !== source.target_number) {
      return { ok: false, error: 'Mva-kontoer kan ikke flyttes til en annen konto.' };
    }
  }
  if (source.locked_reason === 'landbruk_dimensjon') {
    return {
      ok: false,
      error: 'Landbrukskontoer med avdeling eller produkt er låst til sin hovedkonto.',
    };
  }
  if (!/^[1-8]\d{3}$/.test(target)) {
    return { ok: false, error: 'Kontonummeret må ha fire sifre mellom 1000 og 8999.' };
  }
  if (
    source.default_target !== null &&
    isBalanceSheetNumber(source.default_target) !== isBalanceSheetNumber(target)
  ) {
    return {
      ok: false,
      error: 'Balansekontoer (klasse 1–2) og resultatkontoer (klasse 3–8) kan ikke blandes.',
    };
  }
  const existing = existingByNumber?.get(target);
  if (existing !== undefined) {
    if (!existing.is_active) {
      return {
        ok: false,
        error:
          'Kontoen er deaktivert i kontoplanen. Aktiver den under Kontoplan eller velg et annet nummer.',
      };
    }
    if (isBankAccount === true && !existing.is_bank_account && LOCKED_NON_BANK_ACCOUNTS.has(target)) {
      return {
        ok: false,
        error: 'Denne kontoen er reservert i Myntos og kan ikke merkes som bankkonto.',
      };
    }
  } else if (isBankAccount === true) {
    if (!isBalanceSheetNumber(target)) {
      return { ok: false, error: 'Bare kontoer i klasse 1 eller 2 kan merkes som bankkonto.' };
    }
    if (LOCKED_NON_BANK_ACCOUNTS.has(target)) {
      return {
        ok: false,
        error: 'Denne kontoen er reservert i Myntos og kan ikke merkes som bankkonto.',
      };
    }
  }
  return { ok: true };
}

/** Distinct imported bank GL accounts sorted by number, for post-import links. */
export function importedBankAccounts(review: SaftMoveReview): ImportedBankLink[] {
  const sources = review.source_accounts ?? [];
  if (sources.length === 0) return [];
  const byNumber = new Map<string, string>();
  for (const acc of sources) {
    if (!acc.is_bank_account) continue;
    const label =
      acc.target_description.trim() ||
      cleanSourceDescription(acc.source_id, acc.description, 'Bankkonto');
    if (!byNumber.has(acc.target_number)) {
      byNumber.set(acc.target_number, label);
    }
  }
  return [...byNumber.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([number, description]) => ({ number, description }));
}
