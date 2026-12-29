import { describe, expect, it } from 'vitest';

import { canMutateBudgetScope, isBudgetScopeLoaded, makeLoadedBudgetScope } from './budsjett_state';

describe('budsjett_state loaded-scope guard', () => {
  it('refuses saving before any scope has loaded or after a failed load clears loadedScope', () => {
    expect(
      isBudgetScopeLoaded(null, 2027, {
        scenario: 'Hovedbudsjett',
        budget_kind: 'resultat',
        dimension_value_id: null,
      }),
    ).toBe(false);
  });

  it('refuses saving when year, scenario, kind, or dimension differs from the loaded scope', () => {
    const loaded2026 = makeLoadedBudgetScope(2026, {
      scenario: 'Hovedbudsjett',
      budget_kind: 'resultat',
      dimension_value_id: null,
    });

    expect(
      isBudgetScopeLoaded(loaded2026, 2026, {
        scenario: 'Hovedbudsjett',
        budget_kind: 'resultat',
        dimension_value_id: null,
      }),
    ).toBe(true);

    // Switching year to 2027 while 2026 is loaded (e.g. fetch failed) MUST block save.
    expect(
      isBudgetScopeLoaded(loaded2026, 2027, {
        scenario: 'Hovedbudsjett',
        budget_kind: 'resultat',
        dimension_value_id: null,
      }),
    ).toBe(false);

    // Switching scenario, budget kind, or dimension MUST also block save.
    expect(
      isBudgetScopeLoaded(loaded2026, 2026, {
        scenario: 'Optimistisk',
        budget_kind: 'resultat',
        dimension_value_id: null,
      }),
    ).toBe(false);
    expect(
      isBudgetScopeLoaded(loaded2026, 2026, {
        scenario: 'Hovedbudsjett',
        budget_kind: 'balanse',
        dimension_value_id: null,
      }),
    ).toBe(false);
    expect(
      isBudgetScopeLoaded(loaded2026, 2026, {
        scenario: 'Hovedbudsjett',
        budget_kind: 'resultat',
        dimension_value_id: 42,
      }),
    ).toBe(false);
  });

  it('blocks concurrent mutations and read-only users via canMutateBudgetScope', () => {
    const scope = {
      scenario: 'Hovedbudsjett',
      budget_kind: 'resultat' as const,
      dimension_value_id: null,
    };
    const loaded2026 = makeLoadedBudgetScope(2026, scope);

    expect(
      canMutateBudgetScope({
        loaded: loaded2026,
        selectedYear: 2026,
        selectedScope: scope,
        mayWrite: true,
        mutationInFlight: false,
      }),
    ).toBe(true);
    expect(
      canMutateBudgetScope({
        loaded: loaded2026,
        selectedYear: 2026,
        selectedScope: scope,
        mayWrite: true,
        mutationInFlight: true,
      }),
    ).toBe(false);
    expect(
      canMutateBudgetScope({
        loaded: loaded2026,
        selectedYear: 2026,
        selectedScope: scope,
        mayWrite: false,
        mutationInFlight: false,
      }),
    ).toBe(false);
  });
});
