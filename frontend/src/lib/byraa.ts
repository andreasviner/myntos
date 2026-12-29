/**
 * Pure frontend helpers for Accounting Bureau Workspace (byrå), WebAuthn
 * Passkeys, OAuth 2.1 + PKCE consent, Remote MCP configuration, and Sandboxes.
 */

import type {
  AmlRiskLevel,
  AmlStatusCode,
  ChecklistKind,
  ClientChecklist,
  EngagementLetter,
  EngagementStatus,
} from './api_byraa_dev';

// --- Byrå labels & formatters -------------------------------------------------

export const AML_STATUS_META: Record<
  AmlStatusCode,
  { label: string; tone: 'ok' | 'warn' | 'danger' | 'neutral' }
> = {
  mangler: { label: 'Ikke gjennomført', tone: 'neutral' },
  ufullstendig: { label: 'Ufullstendig', tone: 'warn' },
  utlopt: { label: 'Utløpt – krever ny kontroll', tone: 'danger' },
  forhoyet: { label: 'Forhøyet risiko / PEP', tone: 'warn' },
  godkjent: { label: 'Godkjent og oppdatert', tone: 'ok' },
};

export const AML_RISK_LABELS: Record<AmlRiskLevel, string> = {
  lav: 'Lav risiko',
  middels: 'Middels risiko',
  hoy: 'Høy risiko',
};

export const ENGAGEMENT_STATUS_LABELS: Record<EngagementStatus, string> = {
  utkast: 'Utkast',
  sendt: 'Sendt til signering',
  signert: 'Signert',
  avsluttet: 'Avsluttet',
};

export const CHECKLIST_KIND_LABELS: Record<ChecklistKind, string> = {
  mva: 'Mva-termin',
  lonn: 'Lønn og a-melding',
  maaned: 'Månedsavslutning',
  arsoppgjor: 'Årsoppgjør',
  egendefinert: 'Egendefinert',
};

export function summarizeEngagementScopes(letter: EngagementLetter): string[] {
  const scopes: string[] = [];
  if (letter.scope_bookkeeping) scopes.push('Bokføring');
  if (letter.scope_vat) scopes.push('Mva');
  if (letter.scope_payroll) scopes.push('Lønn');
  if (letter.scope_year_end) scopes.push('Årsoppgjør');
  if (letter.scope_advisory) scopes.push('Rådgivning');
  return scopes;
}

export type ByraaTab = 'aml' | 'oppdragsavtale' | 'sjekklister' | 'kommentarer-2fa';

/** Resolve a URL hash fragment on `/byraa/` to its owning tab. */
export function byraaTabForHash(rawHash: string): ByraaTab | null {
  const key = rawHash.replace(/^#/, '').toLowerCase();
  switch (key) {
    case 'aml':
    case 'kyc':
      return 'aml';
    case 'oppdragsavtale':
    case 'grfs':
      return 'oppdragsavtale';
    case 'sjekklister':
    case 'kvalitetskontroll':
      return 'sjekklister';
    case 'kommentarer-2fa':
    case 'bilagskommentarer':
    case 'sikkerhet-2fa':
    case '2fa':
      return 'kommentarer-2fa';
    default:
      return null;
  }
}

/** Suggest a default Norwegian accounting period label for a checklist kind. */
export function defaultPeriodForKind(kind: ChecklistKind, now: Date = new Date()): string {
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const termin = Math.ceil((now.getMonth() + 1) / 2);
  if (kind === 'mva') return `${y}-T${termin}`;
  if (kind === 'arsoppgjor') return `Årsoppgjør ${y}`;
  return `${y}-${m}`;
}

export function checklistProgressPercent(checklist: Pick<ClientChecklist, 'completed_count' | 'total_count'>): number {
  if (checklist.total_count <= 0) return 0;
  return Math.min(100, Math.max(0, Math.round((checklist.completed_count / checklist.total_count) * 100)));
}

/** Parse Norwegian decimal fee input ("4 500,00" or "4500.00") into API string or null. */
export function normalizeNokInput(raw: string): { ok: true; value: string | null } | { ok: false; error: string } {
  const cleaned = raw.trim().replace(/\s+/g, '').replace(',', '.');
  if (cleaned === '') return { ok: true, value: null };
  if (!/^\d+(?:\.\d{1,2})?$/.test(cleaned)) {
    return { ok: false, error: 'Oppgi beløp i kroner med opptil to desimaler (for eksempel 4500,00).' };
  }
  const [whole, frac = ''] = cleaned.split('.');
  return { ok: true, value: `${whole}.${frac.padEnd(2, '0')}` };
}

// --- WebAuthn base64url <-> Uint8Array helpers --------------------------------

export function bufferToBase64Url(buffer: ArrayBuffer | Uint8Array): string {
  const bytes = buffer instanceof Uint8Array ? buffer : new Uint8Array(buffer);
  let binary = '';
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]!);
  }
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

export function base64UrlToBuffer(value: string): ArrayBuffer {
  const normalized = value.trim().replace(/-/g, '+').replace(/_/g, '/');
  const pad = (4 - (normalized.length % 4)) % 4;
  const binary = atob(normalized + '='.repeat(pad));
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    out[i] = binary.charCodeAt(i);
  }
  return out.buffer;
}

export function describePasskeyAlgorithm(alg: number): string {
  if (alg === -7) return 'ES256 (P-256)';
  if (alg === -257) return 'RS256 (RSA)';
  return `COSE ${alg}`;
}

// --- OAuth 2.1 + PKCE query & redirect helpers --------------------------------

const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]']);

/**
 * Validate an OAuth 2.1 redirect_uri before rendering consent or navigating.
 *
 * Accepts only `https://` URIs and RFC 8252 loopback `http://` URIs
 * (`localhost`, `127.0.0.1`, `[::1]`), with no fragment, no embedded userinfo,
 * no backslashes, and no ASCII control characters. Blocks `javascript:`,
 * `data:`, and other scriptable schemes as well as non-loopback `http://`.
 */
export function isValidOAuthRedirectUri(raw: string): boolean {
  // Strip only plain ASCII spaces (matching backend `validate_redirect_uri`) so
  // leading/trailing CR, LF, TAB, or Unicode line breaks are rejected rather
  // than silently trimmed away.
  const value = raw.replace(/^ +| +$/g, '');
  if (!value || value.length > 512) return false;
  // Reject bare trailing `#` too: WHATWG `new URL('https://a.test/cb#').hash` is `""`.
  if (value.includes('#') || value.includes('\\') || /[\x00-\x20\x7f-\x9f\s]/.test(value)) {
    return false;
  }
  let parsed: URL;
  try {
    parsed = new URL(value);
  } catch {
    return false;
  }
  if (parsed.username !== '' || parsed.password !== '') return false;
  if (parsed.hash !== '') return false;
  if (!parsed.hostname) return false;
  if (parsed.port === '0') return false;
  if (parsed.protocol === 'https:') return true;
  if (parsed.protocol === 'http:' && LOOPBACK_HOSTS.has(parsed.hostname.toLowerCase())) {
    return true;
  }
  return false;
}

export interface ParsedOAuthQuery {
  clientId: string;
  redirectUri: string;
  codeChallenge: string;
  codeChallengeMethod: 'S256';
  requestedScopes: string[];
  state: string | null;
  resource: string | null;
}

export function parseOAuthQueryParams(
  search: string,
): { ok: true; value: ParsedOAuthQuery } | { ok: false; error: string } {
  const params = new URLSearchParams(search);
  const responseType = (params.get('response_type') ?? '').trim();
  const clientId = (params.get('client_id') ?? '').trim();
  const redirectUri = (params.get('redirect_uri') ?? '').replace(/^ +| +$/g, '');
  const codeChallenge = (params.get('code_challenge') ?? '').trim();
  const method = (params.get('code_challenge_method') ?? '').trim();
  const state = params.get('state');
  const rawResource = params.get('resource')?.trim() ?? '';
  const resource = rawResource !== '' ? rawResource : null;
  const rawScope = (params.get('scope') ?? 'read').trim();

  if (responseType !== '' && responseType !== 'code') {
    return { ok: false, error: 'Myntos støtter bare response_type=code (OAuth 2.1).' };
  }
  if (!clientId) {
    return { ok: false, error: 'Forespørselen mangler client_id.' };
  }
  if (!redirectUri) {
    return { ok: false, error: 'Forespørselen mangler redirect_uri.' };
  }
  if (!isValidOAuthRedirectUri(redirectUri)) {
    return {
      ok: false,
      error:
        'Ugyldig redirect_uri. Bare https:// eller lokal loopback-adresse (localhost/127.0.0.1) uten fragment er tillatt.',
    };
  }
  if (method !== 'S256') {
    return {
      ok: false,
      error: 'Myntos krever OAuth 2.1 med PKCE S256 (code_challenge_method=S256).',
    };
  }
  if (!/^[A-Za-z0-9_-]{43,128}$/.test(codeChallenge)) {
    return { ok: false, error: 'Ugyldig eller for kort PKCE code_challenge.' };
  }

  const known = new Set(['read', 'write', 'post']);
  const scopes = rawScope
    .split(/\s+/)
    .map((s) => s.toLowerCase())
    .filter((s) => known.has(s));
  if (!scopes.includes('read')) scopes.unshift('read');

  return {
    ok: true,
    value: {
      clientId,
      redirectUri,
      codeChallenge,
      codeChallengeMethod: 'S256',
      requestedScopes: Array.from(new Set(scopes)),
      state,
      resource,
    },
  };
}

export function buildOAuthCallbackUrl(
  redirectUri: string,
  params: { code?: string; error?: string; state?: string | null; iss?: string | null },
): string {
  if (!isValidOAuthRedirectUri(redirectUri)) {
    throw new Error('Ugyldig OAuth redirect_uri.');
  }
  const url = new URL(redirectUri);
  if (params.code) url.searchParams.set('code', params.code);
  if (params.error) url.searchParams.set('error', params.error);
  if (params.state) url.searchParams.set('state', params.state);
  if (params.iss) url.searchParams.set('iss', params.iss);
  return url.toString();
}

export function parseRedirectUriLines(raw: string): string[] {
  return Array.from(
    new Set(
      raw
        .split(/[\n,]+/)
        .map((line) => line.trim())
        .filter((line) => line.length > 0),
    ),
  );
}

export interface McpSnippetOptions {
  /**
   * `'oauth'` omits the `headers` block (for MCP clients with automatic OAuth 2.1 + PKCE).
   * `'bearer'` (default) includes `headers.Authorization` with either a live token or placeholder.
   */
  authMode?: 'oauth' | 'bearer';
  /** Live `myntos_at_…` token to prefill into the Bearer header when `authMode !== 'oauth'`. */
  accessToken?: string | null;
}

export function buildMcpClientConfigSnippet(
  mcpEndpointUrl: string,
  options: McpSnippetOptions = {},
): string {
  const authMode = options.authMode ?? 'bearer';
  if (authMode === 'oauth') {
    return JSON.stringify(
      {
        mcpServers: {
          myntos: {
            type: 'http',
            url: mcpEndpointUrl,
          },
        },
      },
      null,
      2,
    );
  }
  const token = options.accessToken?.trim() || 'myntos_at_DIN_TILGANGSNOKKEL';
  return JSON.stringify(
    {
      mcpServers: {
        myntos: {
          type: 'http',
          url: mcpEndpointUrl,
          headers: {
            Authorization: `Bearer ${token}`,
          },
        },
      },
    },
    null,
    2,
  );
}
