/**
 * Pure helpers for multi-client API key administration on `/klienter/#api-nokler`.
 *
 * Kept free of DOM access so eligibility checks, filtering, shared-name bulk
 * revocation groups, role/scope compatibility checks, and one-time JSON export
 * serialization can be verified directly in Vitest.
 */

import type {
  AgentScope,
  BatchIssuedClientKey,
  ClientAgentKeyItem,
  ClientApiKeysRow,
  ClientApiKeysSummary,
} from './api';
import { isLive } from './agentkeys';
import { t } from './i18n';

export type ClientKeyFilter = 'alle' | 'aktive' | 'utloper' | 'av';

export interface ClientKeyEligibility {
  selectable: boolean;
  needsEnableAccess: boolean;
  reasonNb: string | null;
  reasonEn: string | null;
}

export interface SharedKeyNameGroup {
  name: string;
  refs: Array<{ company_id: number; key_id: number }>;
  companyCount: number;
}

/** Determine whether a client row can be included in a batch key creation request. */
export function clientKeyEligibility(
  row: Pick<
    ClientApiKeysRow,
    'can_create_key' | 'agent_access_enabled' | 'can_manage_access' | 'role'
  >,
  isBankidAccount: boolean,
): ClientKeyEligibility {
  if (isBankidAccount) {
    return {
      selectable: false,
      needsEnableAccess: false,
      reasonNb: 'BankID-konto kan ikke opprette API-nøkler ennå',
      reasonEn: 'BankID accounts cannot create API keys yet',
    };
  }
  if (!row.can_create_key) {
    const isRevisor = row.role === 'revisor';
    return {
      selectable: false,
      needsEnableAccess: false,
      reasonNb: isRevisor
        ? 'Revisor-rollen kan ikke opprette API-nøkler'
        : 'Rollen din i selskapet kan ikke opprette API-nøkler',
      reasonEn: isRevisor
        ? 'Auditor role cannot create API keys'
        : 'Your role in this company cannot create API keys',
    };
  }
  if (!row.agent_access_enabled && !row.can_manage_access) {
    return {
      selectable: false,
      needsEnableAccess: false,
      reasonNb: 'Nøkler er slått av (må slås på av eier eller administrator)',
      reasonEn: 'Keys are turned off (an owner or administrator must enable them)',
    };
  }
  return {
    selectable: true,
    needsEnableAccess: !row.agent_access_enabled,
    reasonNb: null,
    reasonEn: null,
  };
}

/** Return only the live (active or waiting) keys on a client row. */
export function liveKeysFor(row: Pick<ClientApiKeysRow, 'keys'>): ClientAgentKeyItem[] {
  return row.keys.filter((key) => isLive(key));
}

/** Filter client API-key rows by status pill and free-text query (company, orgnr, key name). */
export function filterClientApiKeyRows(
  rows: readonly ClientApiKeysRow[],
  filter: ClientKeyFilter,
  search: string,
): ClientApiKeysRow[] {
  const needle = search.trim().toLowerCase();
  const digitsNeedle = needle.replace(/\s+/g, '');

  return rows.filter((row) => {
    const live = liveKeysFor(row);
    if (filter === 'aktive' && live.length === 0) return false;
    if (filter === 'utloper' && !live.some((k) => k.expiring_soon)) return false;
    if (filter === 'av' && row.agent_access_enabled) return false;

    if (needle === '') return true;
    if (row.name.toLowerCase().includes(needle)) return true;
    if (digitsNeedle !== '' && row.orgnr !== null && row.orgnr.includes(digitsNeedle)) return true;
    if (row.keys.some((key) => key.name.toLowerCase().includes(needle))) return true;
    return false;
  });
}

/**
 * Find selected clients whose role cannot grant the requested scopes.
 *
 * Never silently downgrade scopes on a subset of clients: surface the exact
 * incompatible companies so the user adjusts either the selection or the scope.
 */
export function incompatibleScopeClients(
  selectedRows: readonly ClientApiKeysRow[],
  scopes: readonly AgentScope[],
  approvalScopes: readonly AgentScope[],
): ClientApiKeysRow[] {
  const needsWrite =
    scopes.includes('write') ||
    scopes.includes('post') ||
    approvalScopes.includes('write') ||
    approvalScopes.includes('post');
  if (!needsWrite) return [];
  return selectedRows.filter((row) => !row.can_write_books);
}

/**
 * Group stoppable live keys that share the same name across 2+ companies,
 * so a bureau can stop a retired integration across all clients in one click.
 */
export function sharedStoppableKeyGroups(
  rows: readonly ClientApiKeysRow[],
): SharedKeyNameGroup[] {
  const byName = new Map<
    string,
    { refs: Array<{ company_id: number; key_id: number }>; companies: Set<number> }
  >();

  for (const row of rows) {
    for (const key of row.keys) {
      if (!key.can_stop) continue;
      const entry = byName.get(key.name) ?? { refs: [], companies: new Set<number>() };
      entry.refs.push({ company_id: row.company_id, key_id: key.id });
      entry.companies.add(row.company_id);
      byName.set(key.name, entry);
    }
  }

  const groups: SharedKeyNameGroup[] = [];
  for (const [name, entry] of byName.entries()) {
    if (entry.companies.size >= 2) {
      groups.push({
        name,
        refs: entry.refs,
        companyCount: entry.companies.size,
      });
    }
  }
  groups.sort((a, b) => b.refs.length - a.refs.length || a.name.localeCompare(b.name, 'nb'));
  return groups;
}

/**
 * Format newly minted one-time connection keys as a ready-to-import JSON bundle.
 *
 * Each entry stays pinned to its single ``company_id`` and is exchanged once
 * via ``POST /api/v1/agent/token`` with ``grant_type: "connection_key"``.
 */
export function formatConnectionKeysJson(
  issued: readonly BatchIssuedClientKey[],
  apiBaseUrl: string,
): string {
  const base = apiBaseUrl.replace(/\/+$/, '');
  const bundle = {
    token_endpoint: `${base}/api/v1/agent/token`,
    grant_type: 'connection_key',
    note: 'Single-use connection keys valid for 24 hours. Exchange each key once and delete this file afterwards.',
    keys: issued.map((item) => ({
      company_id: item.company_id,
      company_name: item.company_name,
      orgnr: item.orgnr,
      key_id: item.key.id,
      key_name: item.key.name,
      scopes: item.key.scopes,
      approval_scopes: item.key.approval_scopes,
      connection_key: item.connection_key,
      expires_at: item.key.expires_at,
    })),
  };
  return JSON.stringify(bundle, null, 2);
}

/** Format a compact bilingual headline summary for `/klienter/#api-nokler`. */
export function formatClientApiKeysSummary(s: ClientApiKeysSummary): string {
  const parts = [
    t(
      `${s.access_enabled_clients} av ${s.total_clients} med nøkler på`,
      `${s.access_enabled_clients} of ${s.total_clients} enabled`,
    ),
    t(`${s.active_keys_count} aktive`, `${s.active_keys_count} active`),
  ];
  if (s.waiting_keys_count > 0) {
    parts.push(t(`${s.waiting_keys_count} venter`, `${s.waiting_keys_count} waiting`));
  }
  if (s.expiring_soon_keys_count > 0) {
    parts.push(
      t(`${s.expiring_soon_keys_count} utløper snart`, `${s.expiring_soon_keys_count} expiring soon`),
    );
  }
  return parts.join(' · ');
}

/** Format the batch create button label for the selected company count. */
export function batchCreateKeysButtonLabel(count: number): string {
  if (count === 0) return t('Opprett nøkler for valgte', 'Create keys for selected');
  if (count === 1) return t('Opprett nøkkel for 1 valgt', 'Create key for 1 selected');
  return t(`Opprett nøkler for ${count} valgte`, `Create keys for ${count} selected`);
}

/** Format the confirmation status message after stopping one or more client keys. */
export function formatStoppedKeysMessage(stoppedCount: number): string {
  return stoppedCount === 1
    ? t('1 nøkkel ble stoppet.', '1 key was stopped.')
    : t(`${stoppedCount} nøkler ble stoppet.`, `${stoppedCount} keys were stopped.`);
}

/** Format a copyable curl command illustrating the one-time connection-key exchange. */
export function formatConnectionExchangeExample(apiBaseUrl: string): string {
  const base = apiBaseUrl.replace(/\/+$/, '');
  return (
    `# Bytt inn hver myntos_ck_-nøkkel en gang og lagre refresh_token per company_id\n` +
    `curl -s -X POST "${base}/api/v1/agent/token" \\\n` +
    `  -H "Content-Type: application/json" \\\n` +
    `  -d '{"grant_type":"connection_key","connection_key":"myntos_ck_..."}'`
  );
}
