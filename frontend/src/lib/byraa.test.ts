import { describe, expect, it } from 'vitest';
import type { EngagementLetter } from './api_byraa_dev';
import {
  AML_STATUS_META,
  base64UrlToBuffer,
  bufferToBase64Url,
  buildMcpClientConfigSnippet,
  buildOAuthCallbackUrl,
  byraaTabForHash,
  checklistProgressPercent,
  defaultPeriodForKind,
  describePasskeyAlgorithm,
  isValidOAuthRedirectUri,
  normalizeNokInput,
  parseOAuthQueryParams,
  parseRedirectUriLines,
  summarizeEngagementScopes,
} from './byraa';

describe('byraa helpers', () => {
  it('computes checklist completion percentage safely', () => {
    expect(checklistProgressPercent({ completed_count: 0, total_count: 0 })).toBe(0);
    expect(checklistProgressPercent({ completed_count: 3, total_count: 6 })).toBe(50);
    expect(checklistProgressPercent({ completed_count: 6, total_count: 6 })).toBe(100);
    expect(checklistProgressPercent({ completed_count: 9, total_count: 6 })).toBe(100);
    expect(checklistProgressPercent({ completed_count: -1, total_count: 6 })).toBe(0);
  });

  it('normalizes Norwegian NOK inputs and rejects malformed numbers', () => {
    expect(normalizeNokInput('')).toEqual({ ok: true, value: null });
    expect(normalizeNokInput('4 500,5')).toEqual({ ok: true, value: '4500.50' });
    expect(normalizeNokInput('1250')).toEqual({ ok: true, value: '1250.00' });
    expect(normalizeNokInput('-100').ok).toBe(false);
    expect(normalizeNokInput('12.345').ok).toBe(false);
  });

  it('summarizes engagement letter scopes and AML statuses', () => {
    const letter: EngagementLetter = {
      id: 1,
      company_id: 2,
      firm_name: 'Byrå AS',
      firm_orgnr: '999000010',
      accountant_name: 'Per',
      client_signer_name: 'Kari',
      scope_bookkeeping: true,
      scope_vat: true,
      scope_payroll: false,
      scope_year_end: true,
      scope_advisory: false,
      monthly_fee_nok: '4500.00',
      hourly_rate_nok: null,
      effective_from: '2026-01-01',
      status: 'signert',
      signed_at: '2026-01-01T10:00:00Z',
      notes: '',
      created_by_user_id: 1,
      created_at: '2026-01-01T09:00:00Z',
    };
    expect(summarizeEngagementScopes(letter)).toEqual(['Bokføring', 'Mva', 'Årsoppgjør']);
    expect(AML_STATUS_META.godkjent.tone).toBe('ok');
    expect(AML_STATUS_META.utlopt.tone).toBe('danger');
  });
  it('resolves byraa hash tabs and default checklist periods cleanly', () => {
    expect(byraaTabForHash('#aml')).toBe('aml');
    expect(byraaTabForHash('#kyc')).toBe('aml');
    expect(byraaTabForHash('#grfs')).toBe('oppdragsavtale');
    expect(byraaTabForHash('#kvalitetskontroll')).toBe('sjekklister');
    expect(byraaTabForHash('#sikkerhet-2fa')).toBe('kommentarer-2fa');
    expect(byraaTabForHash('#unknown')).toBeNull();

    const may = new Date(2026, 4, 15);
    expect(defaultPeriodForKind('mva', may)).toBe('2026-T3');
    expect(defaultPeriodForKind('arsoppgjor', may)).toBe('Årsoppgjør 2026');
    expect(defaultPeriodForKind('maaned', may)).toBe('2026-05');
  });
});

describe('WebAuthn base64url and algorithm helpers', () => {
  it('roundtrips bytes through base64url without padding', () => {
    const original = new Uint8Array([0, 255, 254, 128, 65, 66, 67]);
    const encoded = bufferToBase64Url(original);
    expect(encoded).not.toContain('=');
    expect(encoded).not.toContain('+');
    expect(encoded).not.toContain('/');
    const decoded = new Uint8Array(base64UrlToBuffer(encoded));
    expect(Array.from(decoded)).toEqual(Array.from(original));
  });

  it('formats COSE algorithm labels', () => {
    expect(describePasskeyAlgorithm(-7)).toBe('ES256 (P-256)');
    expect(describePasskeyAlgorithm(-257)).toBe('RS256 (RSA)');
    expect(describePasskeyAlgorithm(-8)).toBe('COSE -8');
  });
});

describe('OAuth 2.1 + PKCE and MCP helpers', () => {
  it('validates PKCE S256 query parameters and rejects plain', () => {
    const challenge = 'a'.repeat(43);
    const bad = parseOAuthQueryParams(
      `?client_id=myntos_oc_1&redirect_uri=http://localhost:8080/cb&code_challenge=${challenge}&code_challenge_method=plain`,
    );
    expect(bad.ok).toBe(false);

    const good = parseOAuthQueryParams(
      `?response_type=code&client_id=myntos_oc_1&redirect_uri=http://localhost:8080/cb&code_challenge=${challenge}&code_challenge_method=S256&scope=write&state=st42`,
    );
    expect(good.ok).toBe(true);
    if (good.ok) {
      expect(good.value.requestedScopes).toEqual(['read', 'write']);
      expect(good.value.state).toBe('st42');
    }

    const claude = parseOAuthQueryParams(
      `?response_type=code&client_id=myntos_oc_claude&redirect_uri=${encodeURIComponent('https://claude.ai/api/mcp/auth_callback')}&code_challenge=${challenge}&code_challenge_method=S256&scope=claudeai&resource=${encodeURIComponent('https://api.myntos.no/api/v1/mcp')}&state=st99`,
    );
    expect(claude.ok).toBe(true);
    if (claude.ok) {
      expect(claude.value.redirectUri).toBe('https://claude.ai/api/mcp/auth_callback');
      expect(claude.value.requestedScopes).toEqual(['read']);
      expect(claude.value.state).toBe('st99');
      expect(claude.value.resource).toBe('https://api.myntos.no/api/v1/mcp');
    }

    const badResponseType = parseOAuthQueryParams(
      `?response_type=token&client_id=myntos_oc_1&redirect_uri=http://localhost:8080/cb&code_challenge=${challenge}&code_challenge_method=S256`,
    );
    expect(badResponseType.ok).toBe(false);
  });

  it('builds safe OAuth callback URLs with RFC 9207 iss and parses redirect URI lists', () => {
    expect(
      buildOAuthCallbackUrl('http://localhost:8765/callback', { code: 'abc', state: 's1' }),
    ).toBe('http://localhost:8765/callback?code=abc&state=s1');

    // RFC 9207: success callback with state and URL-encoded iss
    expect(
      buildOAuthCallbackUrl('http://localhost:8765/callback', {
        code: 'abc',
        state: 's1',
        iss: 'https://api.myntos.no',
      }),
    ).toBe(
      'http://localhost:8765/callback?code=abc&state=s1&iss=https%3A%2F%2Fapi.myntos.no',
    );

    // RFC 9207: success callback without state, preserving existing redirect_uri query params
    const withExisting = buildOAuthCallbackUrl(
      'https://app.example/callback?flow=mcp&mode=pkce',
      { code: 'xyz', state: null, iss: 'https://api.myntos.no' },
    );
    const parsedSuccess = new URL(withExisting);
    expect(parsedSuccess.searchParams.get('flow')).toBe('mcp');
    expect(parsedSuccess.searchParams.get('mode')).toBe('pkce');
    expect(parsedSuccess.searchParams.get('code')).toBe('xyz');
    expect(parsedSuccess.searchParams.has('state')).toBe(false);
    expect(parsedSuccess.searchParams.get('iss')).toBe('https://api.myntos.no');
    expect(withExisting).toContain('iss=https%3A%2F%2Fapi.myntos.no');

    // RFC 9207: error (access_denied) callbacks include iss with and without state
    expect(
      buildOAuthCallbackUrl('http://localhost:8765/callback', {
        error: 'access_denied',
        state: 's2',
        iss: 'https://api.myntos.no',
      }),
    ).toBe(
      'http://localhost:8765/callback?error=access_denied&state=s2&iss=https%3A%2F%2Fapi.myntos.no',
    );
    expect(
      buildOAuthCallbackUrl('http://localhost:8765/callback?existing=1', {
        error: 'access_denied',
        state: null,
        iss: 'https://api.myntos.no',
      }),
    ).toBe(
      'http://localhost:8765/callback?existing=1&error=access_denied&iss=https%3A%2F%2Fapi.myntos.no',
    );

    expect(
      parseRedirectUriLines('https://app.example/cb\nhttp://localhost:8765/cb, https://app.example/cb'),
    ).toEqual(['https://app.example/cb', 'http://localhost:8765/cb']);

    const snippet = buildMcpClientConfigSnippet('https://api.myntos.no/api/v1/mcp');
    const parsedDefault = JSON.parse(snippet);
    expect(parsedDefault.mcpServers.myntos.url).toBe('https://api.myntos.no/api/v1/mcp');
    expect(parsedDefault.mcpServers.myntos.headers.Authorization).toBe(
      'Bearer myntos_at_DIN_TILGANGSNOKKEL',
    );

    const oauthSnippet = buildMcpClientConfigSnippet('https://api.myntos.no/api/v1/mcp', {
      authMode: 'oauth',
    });
    const parsedOAuth = JSON.parse(oauthSnippet);
    expect(parsedOAuth.mcpServers.myntos).toEqual({
      type: 'http',
      url: 'https://api.myntos.no/api/v1/mcp',
    });

    const prefilledSnippet = buildMcpClientConfigSnippet('https://api.myntos.no/api/v1/mcp', {
      authMode: 'bearer',
      accessToken: 'myntos_at_live_test_token',
    });
    const parsedPrefilled = JSON.parse(prefilledSnippet);
    expect(parsedPrefilled.mcpServers.myntos.headers.Authorization).toBe(
      'Bearer myntos_at_live_test_token',
    );
  });

  it('blocks javascript:, non-loopback http:, credentials, fragments, and backslashes in redirect_uri', () => {
    const challenge = 'a'.repeat(43);
    const badUris = [
      'javascript:alert(1)',
      'JAVASCRIPT:alert(document.domain)',
      'data:text/html,<script>alert(1)</script>',
      'http://evil.example/cb',
      'https://user:pass@app.example/cb',
      'https://app.example/cb#fragment',
      'https://app.example/cb#',
      'https://app.example\\evil/cb',
      'https://app.example/cb\r\nX-Injected: 1',
      'https://app.example/cb\r\n',
      '\thttps://app.example/cb',
      'https://app.example/cb\u0085',
      'http://localhost:0/callback',
      'https://app.example:0/callback',
    ];
    for (const uri of badUris) {
      expect(isValidOAuthRedirectUri(uri)).toBe(false);
      const parsed = parseOAuthQueryParams(
        `?client_id=myntos_oc_1&redirect_uri=${encodeURIComponent(uri)}&code_challenge=${challenge}&code_challenge_method=S256`,
      );
      expect(parsed.ok).toBe(false);
      expect(() => buildOAuthCallbackUrl(uri, { error: 'access_denied' })).toThrow();
    }

    const badChallenges = [
      'a'.repeat(42),
      'a'.repeat(129),
      `${'a'.repeat(42)}!`,
      `${'a'.repeat(40)} <x>`,
    ];
    for (const badChallenge of badChallenges) {
      const parsed = parseOAuthQueryParams(
        `?client_id=myntos_oc_1&redirect_uri=${encodeURIComponent('https://app.example/cb')}&code_challenge=${encodeURIComponent(badChallenge)}&code_challenge_method=S256`,
      );
      expect(parsed.ok).toBe(false);
    }

    const goodUris = [
      'https://app.example/callback',
      'http://localhost:8765/callback',
      'http://127.0.0.1:4321/cb',
      'http://[::1]:3000/cb',
    ];
    for (const uri of goodUris) {
      expect(isValidOAuthRedirectUri(uri)).toBe(true);
    }
  });
});
