import { describe, expect, it } from 'vitest';

import type { LedgerAccount, SaftAccountMappingEntry, SaftMoveReview, SaftSourceAccount } from '../api';
import {
  bankCollisionGroups,
  buildMappingPayload,
  cleanSourceDescription,
  effectiveAccountState,
  hasDraftChanges,
  importedBankAccounts,
  initialMappingDraft,
  isZeroAmount,
  mergeGroupsInDraft,
  nextFreeBankNumber,
  otherCollisionCandidates,
  splitBankCandidates,
  splitGroupsInDraft,
  validateMappingChoice,
} from './account_mapping';

function makeSource(overrides: Partial<SaftSourceAccount> & { source_id: string }): SaftSourceAccount {
  const defaultTarget = overrides.default_target === undefined ? overrides.source_id.slice(0, 4) : overrides.default_target;
  return {
    description: `Konto ${overrides.source_id}`,
    opening_balance: '0.00',
    closing_balance: '1000.00',
    line_count: 2,
    default_target: defaultTarget,
    target_number: overrides.target_number ?? defaultTarget ?? '1920',
    target_description: overrides.target_description ?? overrides.description ?? 'Konto',
    target_exists: true,
    is_bank_account: false,
    bank_account_number: null,
    collision_group: null,
    auto_split: false,
    locked_reason: null,
    ...overrides,
  };
}

function makeLedgerAccount(
  number: string,
  description: string,
  extra: Partial<LedgerAccount> = {},
): LedgerAccount {
  return {
    id: Number(number),
    number,
    description,
    account_type: number.startsWith('1') ? 'eiendel' : number.startsWith('2') ? 'gjeld' : 'kostnad',
    is_active: true,
    is_locked: number === '1920' || number === '1500',
    has_postings: false,
    created_date: null,
    grouping_category: null,
    grouping_code: null,
    grouping_chosen_at: null,
    is_bank_account: number === '1920' || number === '1900',
    ...extra,
  };
}

describe('bank and non-bank collision detection', () => {
  it('returns empty bank candidates for single-bank imports (90% zero-clutter case)', () => {
    const accounts: SaftSourceAccount[] = [
      makeSource({
        source_id: '1920:10001',
        description: 'Nordea Driftskonto',
        default_target: '1920',
        target_number: '1920',
        is_bank_account: true,
        collision_group: null,
      }),
      makeSource({
        source_id: '6800',
        description: 'Kontorrekvisita',
        default_target: '6800',
        target_number: '6800',
      }),
    ];
    expect(splitBankCandidates(accounts)).toEqual([]);
    expect(otherCollisionCandidates(accounts)).toEqual([]);
  });

  it('detects colliding multi-bank accounts and separates non-bank collisions', () => {
    const accounts: SaftSourceAccount[] = [
      makeSource({
        source_id: '1920:01',
        description: 'Nordea Driftskonto',
        default_target: '1920',
        target_number: '1920',
        is_bank_account: true,
        collision_group: '1920',
      }),
      makeSource({
        source_id: '1920:02',
        description: 'DNB Sparekonto',
        default_target: '1920',
        target_number: '1921',
        target_exists: false,
        is_bank_account: true,
        collision_group: '1920',
        auto_split: true,
      }),
      makeSource({
        source_id: '2220:01',
        description: 'Billån',
        default_target: '2220',
        target_number: '2220',
        collision_group: '2220',
      }),
      makeSource({
        source_id: '2220:02',
        description: 'Lån fra aksjonær',
        default_target: '2220',
        target_number: '2220',
        collision_group: '2220',
      }),
      makeSource({
        source_id: '1500:10001',
        description: 'Kunde A',
        default_target: '1500',
        target_number: '1500',
        collision_group: '1500',
        locked_reason: 'reskontro',
      }),
      makeSource({
        source_id: '1500:10002',
        description: 'Kunde B',
        default_target: '1500',
        target_number: '1500',
        collision_group: '1500',
        locked_reason: 'reskontro',
      }),
    ];

    expect(splitBankCandidates(accounts).map((a) => a.source_id)).toEqual(['1920:01', '1920:02']);
    expect(otherCollisionCandidates(accounts).map((a) => a.source_id)).toEqual(['2220:01', '2220:02']);
  });
});

describe('1-click merge, split, and payload preservation', () => {
  const threeBanks: SaftSourceAccount[] = [
    makeSource({
      source_id: '1920:01',
      description: '1920:01 Nordea Driftskonto',
      default_target: '1920',
      target_number: '1920',
      target_description: 'Bankinnskudd',
      target_exists: true,
      is_bank_account: true,
      collision_group: '1920',
    }),
    makeSource({
      source_id: '1920:02',
      description: '1920:02 DNB Sparekonto',
      default_target: '1920',
      target_number: '1921',
      target_description: 'DNB Sparekonto',
      target_exists: false,
      is_bank_account: true,
      collision_group: '1920',
      auto_split: true,
    }),
    makeSource({
      source_id: '1920:03',
      description: '1920:03 Bufferkonto',
      default_target: '1920',
      target_number: '1922',
      target_description: 'Bufferkonto',
      target_exists: false,
      is_bank_account: true,
      collision_group: '1920',
      auto_split: true,
    }),
  ];

  const autoMappings: Record<string, SaftAccountMappingEntry> = {
    '1920:02': {
      target_number: '1921',
      description: 'DNB Sparekonto',
      is_bank_account: true,
      auto_split: true,
    },
    '1920:03': {
      target_number: '1922',
      description: 'Bufferkonto',
      is_bank_account: true,
      auto_split: true,
    },
  };

  it('merges all bank accounts onto 1920 with an empty payload and dirty state', () => {
    const initial = initialMappingDraft(threeBanks, autoMappings);
    expect(hasDraftChanges(threeBanks, initial, autoMappings)).toBe(false);

    const groups = bankCollisionGroups(threeBanks);
    const merged = mergeGroupsInDraft(groups, initial);

    expect(hasDraftChanges(threeBanks, merged, autoMappings)).toBe(true);
    expect(buildMappingPayload(threeBanks, merged)).toEqual([]);
  });

  it('preserves untouched auto-split siblings when editing a single row', () => {
    const initial = initialMappingDraft(threeBanks, autoMappings);
    const edited = {
      ...initial,
      '1920:02': {
        target_number: '1925',
        description: 'DNB Høyrente',
        is_bank_account: true,
      },
    };

    expect(hasDraftChanges(threeBanks, edited, autoMappings)).toBe(true);
    expect(buildMappingPayload(threeBanks, edited)).toEqual([
      {
        source_id: '1920:02',
        target_number: '1925',
        description: 'DNB Høyrente',
        is_bank_account: true,
      },
      {
        source_id: '1920:03',
        target_number: '1922',
        description: 'Bufferkonto',
        is_bank_account: true,
      },
    ]);
  });

  it('splits merged bank accounts onto free sequential numbers skipping existing/taken slots', () => {
    const mergedSources = threeBanks.map((acc) => ({
      ...acc,
      target_number: '1920',
      target_exists: true,
      auto_split: false,
    }));
    const groups = bankCollisionGroups(mergedSources);
    const split = splitGroupsInDraft(groups, mergedSources, {}, ['1920', '1921', '1923']);

    expect(buildMappingPayload(mergedSources, split)).toEqual([
      {
        source_id: '1920:02',
        target_number: '1922',
        description: 'DNB Sparekonto',
        is_bank_account: true,
      },
      {
        source_id: '1920:03',
        target_number: '1924',
        description: 'Bufferkonto',
        is_bank_account: true,
      },
    ]);
  });

  it('spills 1920 bank allocation to 1960..1989 when 1921..1929 are occupied', () => {
    const occupied = Array.from({ length: 10 }, (_, i) => String(1920 + i));
    expect(nextFreeBankNumber('1920', occupied, ['1960'])).toBe('1961');
    expect(nextFreeBankNumber('1950', ['1950', '1951'], ['1952'])).toBe('1953');
  });

  it('tracks effective row state and local edit badges accurately', () => {
    const initial = initialMappingDraft(threeBanks, autoMappings);
    const edited = {
      ...initial,
      '1920:02': {
        target_number: '1925',
        description: 'DNB Sparekonto',
        is_bank_account: true,
      },
    };
    const untouched = effectiveAccountState(threeBanks[2]!, edited, initial);
    expect(untouched.targetNumber).toBe('1922');
    expect(untouched.isLocallyEdited).toBe(false);
    expect(untouched.isBankAccount).toBe(true);

    const modified = effectiveAccountState(threeBanks[1]!, edited, initial);
    expect(modified.targetNumber).toBe('1925');
    expect(modified.isLocallyEdited).toBe(true);
    expect(modified.targetExists).toBe(false);
  });
});

describe('validateMappingChoice', () => {
  const chart = new Map<string, LedgerAccount>([
    ['1920', makeLedgerAccount('1920', 'Bankinnskudd', { is_bank_account: true })],
    ['1921', makeLedgerAccount('1921', 'Gammel sparekonto', { is_active: false })],
    ['1922', makeLedgerAccount('1922', 'Sparekonto', { is_bank_account: true })],
    ['2050', makeLedgerAccount('2050', 'Annen egenkapital', { is_locked: true })],
    ['6810', makeLedgerAccount('6810', 'Data og programvare')],
  ]);

  const bankSource = makeSource({
    source_id: '1920:02',
    default_target: '1920',
    target_number: '1921',
    is_bank_account: true,
  });
  const costSource = makeSource({
    source_id: '6800',
    default_target: '6800',
    target_number: '6800',
  });

  it('rejects malformed or out-of-range account numbers', () => {
    expect(validateMappingChoice({ source: bankSource, targetNumber: '192', isBankAccount: true }).ok).toBe(false);
    expect(validateMappingChoice({ source: bankSource, targetNumber: '9000', isBankAccount: true }).ok).toBe(false);
    expect(validateMappingChoice({ source: bankSource, targetNumber: 'abcd', isBankAccount: true }).ok).toBe(false);
  });

  it('rejects cross-statement remapping between balance sheet (1-2) and P&L (3-8)', () => {
    const res1 = validateMappingChoice({ source: bankSource, targetNumber: '6810', isBankAccount: false });
    expect(res1.ok).toBe(false);
    const res2 = validateMappingChoice({ source: costSource, targetNumber: '1922', isBankAccount: false });
    expect(res2.ok).toBe(false);
  });

  it('rejects deactivated accounts, reserved non-bank targets, and locked sources', () => {
    const deactivated = validateMappingChoice({
      source: bankSource,
      targetNumber: '1921',
      isBankAccount: true,
      existingByNumber: chart,
    });
    expect(deactivated.ok).toBe(false);

    const reserved = validateMappingChoice({
      source: bankSource,
      targetNumber: '2050',
      isBankAccount: true,
      existingByNumber: chart,
    });
    expect(reserved.ok).toBe(false);

    const reskontro = makeSource({
      source_id: '1500:10001',
      default_target: '1500',
      target_number: '1500',
      locked_reason: 'reskontro',
    });
    expect(
      validateMappingChoice({ source: reskontro, targetNumber: '1510', isBankAccount: false }).ok,
    ).toBe(false);

    const vat = makeSource({
      source_id: '2700',
      default_target: '2700',
      target_number: '2700',
      locked_reason: 'mva',
    });
    expect(
      validateMappingChoice({ source: vat, targetNumber: '2701', isBankAccount: false }).ok,
    ).toBe(false);
  });

  it('accepts valid new/existing bank accounts and P&L remaps', () => {
    expect(
      validateMappingChoice({
        source: bankSource,
        targetNumber: '1922',
        isBankAccount: true,
        existingByNumber: chart,
      }),
    ).toEqual({ ok: true });
    expect(
      validateMappingChoice({
        source: bankSource,
        targetNumber: '2390',
        isBankAccount: true,
        existingByNumber: chart,
      }),
    ).toEqual({ ok: true });
    expect(
      validateMappingChoice({
        source: costSource,
        targetNumber: '6810',
        isBankAccount: null,
        existingByNumber: chart,
      }),
    ).toEqual({ ok: true });
  });
});

describe('formatting and post-import bank link helpers', () => {
  it('detects zero decimal strings without floats and cleans source descriptions', () => {
    expect(isZeroAmount('0')).toBe(true);
    expect(isZeroAmount('0.00')).toBe(true);
    expect(isZeroAmount('-0.00')).toBe(true);
    expect(isZeroAmount('0.01')).toBe(false);
    expect(cleanSourceDescription('1920:02', '1920:02 - DNB Sparekonto')).toBe('DNB Sparekonto');
    expect(cleanSourceDescription('1920:02', '', 'Bankkonto')).toBe('Bankkonto 1920:02');
  });

  it('collects distinct sorted imported bank accounts for post-import links', () => {
    const baseReview: SaftMoveReview = {
      kind: 'import',
      postable: true,
      vouchers: 10,
      first_year_before: 2025,
      first_year_after: 2025,
      years_opened: [],
      years: [],
      opening: null,
      accounts_to_add: [],
      parties_to_add: [],
      dimensions_to_add: [],
      findings: [],
      archives: [],
    };
    expect(importedBankAccounts(baseReview)).toEqual([]);

    const multiBank: SaftMoveReview = {
      ...baseReview,
      source_accounts: [
        makeSource({
          source_id: '1920:02',
          target_number: '1921',
          target_description: 'DNB Sparekonto',
          is_bank_account: true,
        }),
        makeSource({
          source_id: '1920:01',
          target_number: '1920',
          target_description: 'Nordea Driftskonto',
          is_bank_account: true,
        }),
        makeSource({
          source_id: '6800',
          target_number: '6800',
          target_description: 'Kontorrekvisita',
          is_bank_account: false,
        }),
      ],
    };
    expect(importedBankAccounts(multiBank)).toEqual([
      { number: '1920', description: 'Nordea Driftskonto' },
      { number: '1921', description: 'DNB Sparekonto' },
    ]);
  });
});
