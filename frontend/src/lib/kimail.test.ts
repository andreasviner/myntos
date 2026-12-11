import { describe, expect, it } from 'vitest';

import type { KiMailbox } from './api';
import {
  cleanMailboxCallbackUrl,
  hasMailboxCallbackParams,
  mailboxStatusBadge,
  mailboxTechnicalSummary,
  providerLabel,
  readMailboxCallbackBanner,
} from './kimail';

function makeMailbox(overrides: Partial<KiMailbox> = {}): KiMailbox {
  return {
    id: 1,
    company_id: 10,
    provider: 'imap',
    label: 'Faktura-innboks',
    email_address: 'faktura@eksempel.no',
    enabled: true,
    imap_host: 'imap.domeneshop.no',
    imap_port: 993,
    imap_username: 'eksempel1',
    imap_use_ssl: true,
    imap_folder: 'INBOX',
    credential_hint: 'ab••••xy',
    microsoft_tenant_id: null,
    token_expires_at: null,
    privacy_acknowledged_at: '2026-12-06T10:00:00Z',
    last_checked_at: null,
    last_error: null,
    created_at: '2026-12-06T10:00:00Z',
    updated_at: '2026-12-06T10:00:00Z',
    ...overrides,
  };
}

describe('kimail helpers', () => {
  it('renders readable provider labels and status badges', () => {
    expect(providerLabel('microsoft')).toBe('Microsoft 365 / Outlook');
    expect(providerLabel('imap')).toBe('IMAP');

    expect(mailboxStatusBadge(makeMailbox())).toEqual({ text: 'Aktiv', tone: 'ok' });
    expect(mailboxStatusBadge(makeMailbox({ enabled: false }))).toEqual({
      text: 'Pauset',
      tone: 'off',
    });
    expect(mailboxStatusBadge(makeMailbox({ last_error: 'Auth failed' }))).toEqual({
      text: 'Feil',
      tone: 'warn',
    });
  });

  it('summarizes IMAP and Microsoft technical metadata without leaking raw secrets', () => {
    const imapText = mailboxTechnicalSummary(makeMailbox());
    expect(imapText).toContain('imap.domeneshop.no:993');
    expect(imapText).toContain('SSL/TLS');
    expect(imapText).toContain('INBOX');
    expect(imapText).toContain('ab••••xy');

    const msText = mailboxTechnicalSummary(
      makeMailbox({
        provider: 'microsoft',
        imap_host: null,
        imap_port: null,
        imap_folder: null,
        credential_hint: null,
      }),
    );
    expect(msText).toContain('Mail.Read');
  });

  it('reads callback query markers and strips them cleanly while preserving #ki', () => {
    expect(hasMailboxCallbackParams('?epost_koblet=microsoft')).toBe(true);
    expect(hasMailboxCallbackParams('?foo=bar')).toBe(false);

    expect(readMailboxCallbackBanner('?epost_koblet=microsoft')?.tone).toBe('ok');
    expect(readMailboxCallbackBanner('?epost_feil=avbrutt')).toEqual({
      text: 'Microsoft-tilkoblingen ble avbrutt før den ble fullført.',
      tone: 'error',
    });
    expect(readMailboxCallbackBanner('?epost_feil=ukjent_kode')?.tone).toBe('error');
    expect(readMailboxCallbackBanner('')).toBeNull();

    expect(
      cleanMailboxCallbackUrl('https://myntos.no/organisasjon/?epost_koblet=microsoft#ki'),
    ).toBe('/organisasjon/#ki');
    expect(
      cleanMailboxCallbackUrl('https://myntos.no/organisasjon/?keep=1&epost_feil=utlopt#ki'),
    ).toBe('/organisasjon/?keep=1#ki');
  });
});
