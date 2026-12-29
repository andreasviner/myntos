import { describe, expect, it } from 'vitest';

import type { AttesteringRequest, AttesteringRule } from './api';
import {
  attesteringDocumentKindLabel,
  attesteringProgressLabel,
  attesteringRoleLabel,
  attesteringStatusLabel,
  attesteringStatusTone,
  canSubmitDocumentForApproval,
  latestRequestByDocument,
  parseApprovalRuleDraft,
  parseOptionalAmountInput,
  populateApprovalRuleSelects,
  selectRuleOptionPreservingValue,
  summarizeApprovalCounts,
  summarizeRuleConditions,
} from './attestering';

function sampleRequest(overrides: Partial<AttesteringRequest> = {}): AttesteringRequest {
  return {
    id: 1,
    company_id: 10,
    document_kind: 'leverandorfaktura',
    document_id: 42,
    matched_rule_id: 5,
    matched_rule_name: 'Store innkjøp',
    required_role: 'admin',
    approver_user_id: null,
    approver_name: null,
    block_payment_until_approved: true,
    amount: '25000.00',
    status: 'venter',
    required_approvals: 2,
    approvals_count: 0,
    requested_by_user_id: 7,
    requested_by_name: 'Kari Nordmann',
    requested_at: '2026-11-29T08:00:00Z',
    decided_at: null,
    note: null,
    target: {
      title: 'Leverandørfaktura 4201',
      document_number: '4201',
      counterparty_name: 'Kontorland AS',
      due_date: '2026-12-15',
      document_date: '2026-11-29',
      document_status: 'ubetalt',
      claim_type: null,
      is_credit_note: false,
      exists: true,
    },
    steps: [],
    can_approve: true,
    can_reject: true,
    can_withdraw: true,
    ...overrides,
  };
}

describe('attestering helpers', () => {
  it('maps statuses to Bokmål labels and visual tones', () => {
    expect(attesteringStatusLabel('venter')).toBe('Venter');
    expect(attesteringStatusLabel('delvis_godkjent')).toBe('Delvis godkjent');
    expect(attesteringStatusLabel('godkjent')).toBe('Godkjent');
    expect(attesteringStatusLabel('avvist')).toBe('Avvist');
    expect(attesteringStatusLabel('trukket')).toBe('Trukket');

    expect(attesteringStatusTone('venter')).toBe('warn');
    expect(attesteringStatusTone('delvis_godkjent')).toBe('warn');
    expect(attesteringStatusTone('godkjent')).toBe('ok');
    expect(attesteringStatusTone('avvist')).toBe('danger');
    expect(attesteringStatusTone('trukket')).toBe('muted');
  });

  it('maps document kinds, required roles, and approval step progress', () => {
    expect(attesteringDocumentKindLabel('alle')).toBe('Alle dokumenter');
    expect(attesteringDocumentKindLabel('leverandorfaktura')).toBe('Leverandørfaktura');
    expect(attesteringDocumentKindLabel('reise')).toBe('Reiseregning / utlegg');

    expect(attesteringRoleLabel('owner')).toBe('Eier');
    expect(attesteringRoleLabel('admin')).toBe('Administrator eller eier');
    expect(attesteringRoleLabel('accountant')).toBe('Regnskapsfører / medlem');
    expect(attesteringRoleLabel('member')).toBe('Medlem eller høyere');

    expect(attesteringProgressLabel({ approvals_count: 1, required_approvals: 2 })).toBe(
      '1 av 2 godkjenninger',
    );
    expect(attesteringProgressLabel({ approvals_count: 1, required_approvals: 1 })).toBe(
      '1 av 1 godkjenninger',
    );
  });

  it('summarizes rule matching conditions', () => {
    const rule: Pick<
      AttesteringRule,
      'document_kind' | 'min_amount' | 'max_amount' | 'party_name' | 'dimension_label'
    > = {
      document_kind: 'leverandorfaktura',
      min_amount: '10000.00',
      max_amount: '50000.00',
      party_name: 'Kontorland AS',
      dimension_label: 'Avdeling: Drift',
    };
    const parts = summarizeRuleConditions(rule);
    expect(parts[0]).toBe('Leverandørfaktura');
    expect(parts[1]).toContain('til');
    expect(parts[2]).toBe('Leverandør: Kontorland AS');
    expect(parts[3]).toBe('Avdeling: Drift');

    const minOnly = summarizeRuleConditions({
      document_kind: 'alle',
      min_amount: '5000.00',
      max_amount: null,
      party_name: null,
      dimension_label: null,
    });
    expect(minOnly[0]).toBe('Alle dokumenter');
    expect(minOnly[1]).toMatch(/^Fra /);

    const maxOnly = summarizeRuleConditions({
      document_kind: 'reise',
      min_amount: null,
      max_amount: '2000.00',
      party_name: null,
      dimension_label: null,
    });
    expect(maxOnly[0]).toBe('Reiseregning / utlegg');
    expect(maxOnly[1]).toMatch(/^Inntil /);
  });

  it('computes queue summary counts including actionable items', () => {
    const counts = summarizeApprovalCounts([
      sampleRequest({ status: 'venter', can_approve: true }),
      sampleRequest({ status: 'delvis_godkjent', can_approve: false }),
      sampleRequest({ status: 'delvis_godkjent', can_approve: true }),
      sampleRequest({ status: 'godkjent', can_approve: false }),
      sampleRequest({ status: 'avvist', can_approve: false }),
      sampleRequest({ status: 'trukket', can_approve: false }),
    ]);
    expect(counts).toEqual({
      venter: 1,
      delvis_godkjent: 2,
      godkjent: 1,
      avvist: 1,
      actionable: 2,
    });
  });

  it('indexes the most relevant request per document and checks resubmit eligibility', () => {
    const rejectedOld = sampleRequest({ id: 1, document_id: 42, status: 'avvist' });
    const pendingNew = sampleRequest({ id: 2, document_id: 42, status: 'venter' });
    const approvedDoc = sampleRequest({ id: 3, document_id: 99, status: 'godkjent' });
    const withdrawnOlder = sampleRequest({ id: 4, document_id: 99, status: 'trukket' });
    const travelReq = sampleRequest({ id: 5, document_kind: 'reise', document_id: 42 });

    const map = latestRequestByDocument(
      [rejectedOld, pendingNew, approvedDoc, withdrawnOlder, travelReq],
      'leverandorfaktura',
    );
    expect(map.get(42)?.id).toBe(2);
    expect(map.get(99)?.id).toBe(3);
    expect(map.size).toBe(2);

    expect(canSubmitDocumentForApproval(undefined)).toBe(true);
    expect(canSubmitDocumentForApproval(rejectedOld)).toBe(true);
    expect(canSubmitDocumentForApproval(withdrawnOlder)).toBe(true);
    expect(canSubmitDocumentForApproval(pendingNew)).toBe(false);
    expect(canSubmitDocumentForApproval(approvedDoc)).toBe(false);
  });

  it('parses optional Norwegian decimal amounts safely without floats', () => {
    expect(parseOptionalAmountInput('')).toEqual({ value: null, error: null });
    expect(parseOptionalAmountInput('   ')).toEqual({ value: null, error: null });
    expect(parseOptionalAmountInput('10 000,50')).toEqual({ value: '10000.50', error: null });
    expect(parseOptionalAmountInput('10.000')).toEqual({ value: '10000', error: null });
    expect(parseOptionalAmountInput('25000')).toEqual({ value: '25000', error: null });
    expect(parseOptionalAmountInput('-500').error).not.toBeNull();
    expect(parseOptionalAmountInput('10,123').error).not.toBeNull();
    expect(parseOptionalAmountInput('10.1234').error).not.toBeNull();
    expect(parseOptionalAmountInput('abc').error).not.toBeNull();
  });

  it('validates approval rule drafts strictly (rejects blank priority and min > max)', () => {
    const base = {
      name: 'Store innkjøp',
      priorityRaw: '100',
      active: true,
      documentKind: 'leverandorfaktura' as const,
      minAmountRaw: '10 000,00',
      maxAmountRaw: '50 000,00',
      partyIdRaw: '7',
      dimensionValueIdRaw: '12',
      requiredRole: 'admin' as const,
      approverUserIdRaw: '3',
      requireTwoApprovers: true,
      blockPaymentUntilApproved: true,
    };

    const ok = parseApprovalRuleDraft(base);
    expect(ok).toEqual({
      ok: true,
      payload: {
        name: 'Store innkjøp',
        priority: 100,
        active: true,
        document_kind: 'leverandorfaktura',
        min_amount: '10000.00',
        max_amount: '50000.00',
        party_id: 7,
        dimension_value_id: 12,
        required_role: 'admin',
        approver_user_id: 3,
        require_two_approvers: true,
        block_payment_until_approved: true,
      },
    });

    // Blank priority must NOT coerce via Number("") === 0 (highest priority hijack).
    expect(parseApprovalRuleDraft({ ...base, priorityRaw: '' }).ok).toBe(false);
    expect(parseApprovalRuleDraft({ ...base, priorityRaw: '   ' }).ok).toBe(false);
    expect(parseApprovalRuleDraft({ ...base, priorityRaw: '-1' }).ok).toBe(false);
    expect(parseApprovalRuleDraft({ ...base, priorityRaw: '1.5' }).ok).toBe(false);
    expect(parseApprovalRuleDraft({ ...base, priorityRaw: '1000001' }).ok).toBe(false);
    expect(parseApprovalRuleDraft({ ...base, priorityRaw: '0' }).ok).toBe(true);

    // Inverted amount range must fail in exact øre arithmetic.
    expect(
      parseApprovalRuleDraft({ ...base, minAmountRaw: '50 000,01', maxAmountRaw: '50 000,00' }).ok,
    ).toBe(false);
    expect(
      parseApprovalRuleDraft({ ...base, minAmountRaw: '50 000,00', maxAmountRaw: '50 000,00' }).ok,
    ).toBe(true);
    expect(parseApprovalRuleDraft({ ...base, name: '   ' }).ok).toBe(false);
  });

  it('preserves inactive/removed supplier, dimension, or approver options when editing a rule', () => {
    const origDoc = globalThis.document;
    const options: Array<{
      value: string;
      textContent: string;
      dataset: Record<string, string>;
      removed: boolean;
      remove: () => void;
    }> = [];
    const makeOption = (value: string, label = '') => {
      const opt = {
        value,
        textContent: label,
        dataset: {} as Record<string, string>,
        removed: false,
        remove() {
          this.removed = true;
          const idx = options.indexOf(this);
          if (idx >= 0) options.splice(idx, 1);
        },
      };
      return opt;
    };
    options.push(makeOption('', 'Alle'), makeOption('10', 'Aktiv verdi'));

    let selectedValue = '';
    const fakeSelect = {
      options,
      get value() {
        return selectedValue;
      },
      set value(v: string) {
        selectedValue = options.some((o) => o.value === v) ? v : '';
      },
      querySelectorAll(sel: string) {
        if (sel === 'option[data-preserved="1"]') {
          return options.filter((o) => o.dataset.preserved === '1');
        }
        return [];
      },
      append(...opts: Array<ReturnType<typeof makeOption>>) {
        options.push(...opts);
      },
      appendChild(opt: ReturnType<typeof makeOption>) {
        options.push(opt);
        return opt;
      },
    } as unknown as HTMLSelectElement;

    Object.defineProperty(globalThis, 'document', {
      value: {
        createElement: () => makeOption(''),
        documentElement: { lang: 'nb' },
      },
      configurable: true,
      writable: true,
    });

    try {
      // Inactive ID 99 is NOT in options; must append preserved option rather than clearing to "".
      selectRuleOptionPreservingValue(fakeSelect, 99, 'Avdeling: Avviklet');
      expect(fakeSelect.value).toBe('99');
      expect(options.find((o) => o.value === '99')?.dataset.preserved).toBe('1');
      expect(options.find((o) => o.value === '99')?.textContent).toContain('Avdeling: Avviklet');

      // Switching back to active ID 10 removes the stale preserved option.
      selectRuleOptionPreservingValue(fakeSelect, 10, 'Aktiv verdi');
      expect(fakeSelect.value).toBe('10');
      expect(options.some((o) => o.value === '99')).toBe(false);

      // Clearing to null selects "".
      selectRuleOptionPreservingValue(fakeSelect, null, null);
      expect(fakeSelect.value).toBe('');
    } finally {
      Object.defineProperty(globalThis, 'document', {
        value: origDoc,
        configurable: true,
        writable: true,
      });
    }
  });

  it('keeps preserved inactive rule options selected when populateApprovalRuleSelects repopulates on LANG_EVENT', () => {
    const origDoc = globalThis.document;
    const makeFakeSelect = () => {
      const opts: Array<{
        value: string;
        textContent: string;
        dataset: Record<string, string>;
        attrs: Map<string, string>;
        setAttribute: (k: string, v: string) => void;
        remove: () => void;
      }> = [];
      let current = '';
      return {
        get options() {
          return opts;
        },
        get value() {
          return current;
        },
        set value(v: string) {
          current = opts.some((o) => o.value === v) ? v : '';
        },
        replaceChildren(...next: typeof opts) {
          opts.splice(0, opts.length, ...next);
          if (!opts.some((o) => o.value === current)) current = '';
        },
        querySelectorAll(sel: string) {
          return sel === 'option[data-preserved="1"]'
            ? opts.filter((o) => o.dataset.preserved === '1')
            : [];
        },
        append(...next: typeof opts) {
          opts.push(...next);
        },
      };
    };

    Object.defineProperty(globalThis, 'document', {
      value: {
        createElement: () => {
          const item = {
            value: '',
            textContent: '',
            dataset: {} as Record<string, string>,
            attrs: new Map<string, string>(),
            setAttribute(k: string, v: string) {
              item.attrs.set(k, v);
            },
            remove() {
              // No-op in minimal fake; replaced via replaceChildren.
            },
          };
          return item;
        },
        documentElement: { lang: 'nb' },
      },
      configurable: true,
      writable: true,
    });

    try {
      const partySelect = makeFakeSelect() as unknown as HTMLSelectElement;
      const dimSelect = makeFakeSelect() as unknown as HTMLSelectElement;
      const approverSelect = makeFakeSelect() as unknown as HTMLSelectElement;

      const deps = {
        partySelect,
        dimSelect,
        approverSelect,
        suppliers: [{ id: 1, name: 'Aktiv AS' }] as never[],
        dimensions: [],
        members: [{ user_id: 2, full_name: 'Kari', email: 'k@example.no', permissions: ['ledger:write'] }] as never[],
      };

      populateApprovalRuleSelects(deps);
      selectRuleOptionPreservingValue(partySelect, 77, 'Avviklet Leverandør AS');
      selectRuleOptionPreservingValue(dimSelect, 88, 'Prosjekt: Gammelt');
      selectRuleOptionPreservingValue(approverSelect, 99, 'Tidligere Leder');

      // Re-populating (e.g. LANG_EVENT mid-edit) must NOT wipe preserved options to "".
      populateApprovalRuleSelects(deps);
      expect(partySelect.value).toBe('77');
      expect(dimSelect.value).toBe('88');
      expect(approverSelect.value).toBe('99');
    } finally {
      Object.defineProperty(globalThis, 'document', {
        value: origDoc,
        configurable: true,
        writable: true,
      });
    }
  });
});
