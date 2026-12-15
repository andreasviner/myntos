import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { CompanySetupStep } from './api';
import {
  dismissSetupStep,
  orderSetupSteps,
  readDismissedSetupSteps,
  restoreSetupStep,
  setupBadge,
  setupBadgeTitle,
  visiblePendingSetupSteps,
} from './setup';

function fakeStorage() {
  const items = new Map<string, string>();
  return {
    getItem: (key: string) => items.get(key) ?? null,
    setItem: (key: string, value: string) => void items.set(key, value),
    removeItem: (key: string) => void items.delete(key),
    clear: () => items.clear(),
    key: (index: number) => [...items.keys()][index] ?? null,
    get length() {
      return items.size;
    },
  };
}

function makeStep(
  code: string,
  completed: boolean,
  status: CompanySetupStep['status'] = completed ? 'ferdig' : 'mangler',
): CompanySetupStep {
  return {
    code,
    title: code,
    description: code,
    completed,
    status,
    status_note: null,
    href: status === 'krever_plan' ? '/planer/' : '/organisasjon/#selskap',
    action_label: status === 'krever_plan' ? 'Se planer' : 'Åpne',
    required_permission: 'organization:manage',
    can_complete: status !== 'krever_plan',
  };
}

describe('company setup checklist helpers', () => {
  beforeEach(() => {
    vi.stubGlobal('window', { localStorage: fakeStorage() });
  });

  it('tracks dismissed setup steps per company without leaking across companies', () => {
    dismissSetupStep(10, 'altinn_systembruker');
    expect([...readDismissedSetupSteps(10)]).toEqual(['altinn_systembruker']);
    expect([...readDismissedSetupSteps(11)]).toEqual([]);

    expect(
      visiblePendingSetupSteps({
        id: 10,
        setup_pending_steps: ['altinn_systembruker', 'bankintegrasjon'],
      }),
    ).toEqual(['bankintegrasjon']);

    expect(
      visiblePendingSetupSteps({
        id: 11,
        setup_pending_steps: ['altinn_systembruker', 'bankintegrasjon'],
      }),
    ).toEqual(['altinn_systembruker', 'bankintegrasjon']);

    restoreSetupStep(10, 'altinn_systembruker');
    expect([...readDismissedSetupSteps(10)]).toEqual([]);
  });

  it('formats count pill and highlights bank integration in tooltip when present', () => {
    expect(setupBadge(0)).toBe('');
    expect(setupBadge(-1)).toBe('');
    expect(setupBadge(3)).toBe('3');
    expect(setupBadge(120)).toBe('99+');

    expect(setupBadgeTitle([])).toBe('');
    expect(setupBadgeTitle(['bankkonto'])).toBe('1 oppsettpunkt gjenstår for selskapet');
    expect(setupBadgeTitle(['bankintegrasjon'])).toBe(
      '1 oppsettpunkt gjenstår: Bankintegrasjon er klar til oppsett',
    );
    expect(setupBadgeTitle(['bankkonto', 'bankintegrasjon'])).toBe(
      '2 oppsettpunkter gjenstår for selskapet (inkludert bankintegrasjon)',
    );
  });

  it('orders active incomplete steps first, skipped second, completed third, locked paid-tier last', () => {
    const steps = [
      makeStep('bankintegrasjon', false, 'krever_plan'),
      makeStep('bankkonto', true),
      makeStep('adresse', true),
      makeStep('altinn_systembruker', false),
      makeStep('firmalogo', false),
    ];
    const ordered = orderSetupSteps(steps, new Set(['altinn_systembruker']));
    expect(ordered.map((step) => step.code)).toEqual([
      'firmalogo',
      'altinn_systembruker',
      'bankkonto',
      'adresse',
      'bankintegrasjon',
    ]);
  });
});
