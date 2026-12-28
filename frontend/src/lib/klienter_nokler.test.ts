import { describe, expect, it } from 'vitest';
import type { BatchIssuedClientKey, ClientAgentKeyItem, ClientApiKeysRow } from './api';
import {
  clientKeyEligibility,
  filterClientApiKeyRows,
  formatConnectionKeysJson,
  incompatibleScopeClients,
  sharedStoppableKeyGroups,
} from './klienter_nokler';

function makeKey(overrides: Partial<ClientAgentKeyItem> = {}): ClientAgentKeyItem {
  return {
    id: 1,
    company_id: 10,
    name: 'Byrå-API',
    scopes: ['read'],
    approval_scopes: ['write'],
    state: 'active',
    is_oauth: false,
    person_name: 'Sheraz',
    is_own: true,
    can_stop: true,
    created_at: '2026-12-01T10:00:00Z',
    expires_at: '2027-12-01T10:00:00Z',
    expiring_soon: false,
    last_used_at: '2026-12-20T10:00:00Z',
    last_used_client: 'python-httpx',
    revoked_at: null,
    revoked_reason: null,
    ...overrides,
  };
}

function makeRow(overrides: Partial<ClientApiKeysRow> = {}): ClientApiKeysRow {
  return {
    company_id: 10,
    name: 'Alfa AS',
    orgnr: '910000004',
    organisation_form: 'AS',
    role: 'admin',
    is_test: false,
    agent_access_enabled: true,
    can_manage_access: true,
    can_create_key: true,
    can_write_books: true,
    pending_approvals_count: 0,
    keys: [],
    ...overrides,
  };
}

describe('clientKeyEligibility', () => {
  it('allows selectable companies and flags when access must be enabled first', () => {
    const enabled = clientKeyEligibility(makeRow({ agent_access_enabled: true }), false);
    expect(enabled.selectable).toBe(true);
    expect(enabled.needsEnableAccess).toBe(false);

    const needsOn = clientKeyEligibility(
      makeRow({ agent_access_enabled: false, can_manage_access: true }),
      false,
    );
    expect(needsOn.selectable).toBe(true);
    expect(needsOn.needsEnableAccess).toBe(true);
  });

  it('blocks BankID accounts, revisor role, and non-admin when access is off', () => {
    expect(clientKeyEligibility(makeRow(), true).selectable).toBe(false);
    expect(clientKeyEligibility(makeRow({ can_create_key: false, role: 'revisor' }), false).selectable).toBe(
      false,
    );
    expect(
      clientKeyEligibility(
        makeRow({ agent_access_enabled: false, can_manage_access: false }),
        false,
      ).selectable,
    ).toBe(false);
  });
});

describe('filterClientApiKeyRows', () => {
  const rows = [
    makeRow({
      company_id: 1,
      name: 'Alfa AS',
      orgnr: '910000004',
      keys: [makeKey({ id: 1, company_id: 1, name: 'Riktig synk', expiring_soon: true })],
    }),
    makeRow({
      company_id: 2,
      name: 'Beta AS',
      orgnr: '910000012',
      agent_access_enabled: false,
      keys: [],
    }),
  ];

  it('filters by status pills and matches company name, orgnr, and key name', () => {
    expect(filterClientApiKeyRows(rows, 'aktive', '').map((r) => r.company_id)).toEqual([1]);
    expect(filterClientApiKeyRows(rows, 'utloper', '').map((r) => r.company_id)).toEqual([1]);
    expect(filterClientApiKeyRows(rows, 'av', '').map((r) => r.company_id)).toEqual([2]);
    expect(filterClientApiKeyRows(rows, 'alle', 'riktig').map((r) => r.company_id)).toEqual([1]);
    expect(filterClientApiKeyRows(rows, 'alle', '910 000 012').map((r) => r.company_id)).toEqual([
      2,
    ]);
  });
});

describe('incompatibleScopeClients', () => {
  it('flags viewer clients when write or post is requested, never silently downgrades', () => {
    const adminRow = makeRow({ company_id: 1, can_write_books: true });
    const viewerRow = makeRow({ company_id: 2, role: 'viewer', can_write_books: false });

    expect(incompatibleScopeClients([adminRow, viewerRow], ['read'], [])).toEqual([]);
    expect(incompatibleScopeClients([adminRow, viewerRow], ['read'], ['write'])).toEqual([
      viewerRow,
    ]);
    expect(incompatibleScopeClients([adminRow, viewerRow], ['read', 'write'], [])).toEqual([
      viewerRow,
    ]);
  });
});

describe('sharedStoppableKeyGroups', () => {
  it('groups stoppable live keys sharing a name across two or more companies', () => {
    const rows = [
      makeRow({
        company_id: 1,
        keys: [
          makeKey({ id: 11, company_id: 1, name: 'Byrå-API', can_stop: true }),
          makeKey({ id: 12, company_id: 1, name: 'Enkel', can_stop: true }),
        ],
      }),
      makeRow({
        company_id: 2,
        keys: [
          makeKey({ id: 21, company_id: 2, name: 'Byrå-API', can_stop: true }),
          makeKey({ id: 22, company_id: 2, name: 'Stoppet', can_stop: false, state: 'stopped' }),
        ],
      }),
    ];
    expect(sharedStoppableKeyGroups(rows)).toEqual([
      {
        name: 'Byrå-API',
        refs: [
          { company_id: 1, key_id: 11 },
          { company_id: 2, key_id: 21 },
        ],
        companyCount: 2,
      },
    ]);
  });
});

describe('formatConnectionKeysJson', () => {
  it('serializes a valid JSON bundle with token endpoint and per-company connection keys', () => {
    const issued: BatchIssuedClientKey[] = [
      {
        company_id: 10,
        company_name: 'Alfa AS',
        orgnr: '910000004',
        key: makeKey({ id: 55, company_id: 10, name: 'Byrå-API', state: 'waiting' }),
        connection_key: 'myntos_ck_DIN_TESTNOKKEL',
      },
    ];
    const parsed = JSON.parse(formatConnectionKeysJson(issued, 'https://api.myntos.no/')) as {
      token_endpoint: string;
      grant_type: string;
      keys: Array<{ company_id: number; connection_key: string }>;
    };
    expect(parsed.token_endpoint).toBe('https://api.myntos.no/api/v1/agent/token');
    expect(parsed.grant_type).toBe('connection_key');
    expect(parsed.keys).toHaveLength(1);
    expect(parsed.keys[0]?.company_id).toBe(10);
    expect(parsed.keys[0]?.connection_key).toBe('myntos_ck_DIN_TESTNOKKEL');
  });
});
