import { describe, expect, it } from 'vitest';

import type { KiCustomBackend } from './api';
import {
  backendBadge,
  buildShareableJson,
  formatLevelList,
  parseExtraHeadersJson,
  parseJsonObject,
  parseQuickSetupJson,
  previewChatUrl,
} from './kibackend';

describe('previewChatUrl', () => {
  it('appends /v1/chat/completions to a bare origin', () => {
    expect(previewChatUrl('https://api.loynd.no')).toBe('https://api.loynd.no/v1/chat/completions');
    expect(previewChatUrl('https://ki.mittselskap.no/')).toBe(
      'https://ki.mittselskap.no/v1/chat/completions',
    );
  });

  it('appends /chat/completions when the URL already ends with a version or /openai', () => {
    expect(previewChatUrl('https://api.loynd.no/v1')).toBe(
      'https://api.loynd.no/v1/chat/completions',
    );
    expect(previewChatUrl('https://openrouter.ai/api/v1')).toBe(
      'https://openrouter.ai/api/v1/chat/completions',
    );
    expect(previewChatUrl('https://generativelanguage.googleapis.com/v1beta/openai')).toBe(
      'https://generativelanguage.googleapis.com/v1beta/openai/chat/completions',
    );
  });

  it('leaves a full /chat/completions URL untouched', () => {
    expect(previewChatUrl('https://ki.eksempel.no/v1/chat/completions')).toBe(
      'https://ki.eksempel.no/v1/chat/completions',
    );
  });

  it('returns null for empty, invalid, credential-bearing, or query-bearing URLs', () => {
    expect(previewChatUrl('')).toBeNull();
    expect(previewChatUrl('not-a-url')).toBeNull();
    expect(previewChatUrl('https://ki.eksempel.no/?a=1')).toBeNull();
    expect(previewChatUrl('https://user:secret@ki.eksempel.no')).toBeNull();
    expect(previewChatUrl('https://token@ki.eksempel.no/v1')).toBeNull();
  });
});

describe('JSON parsing helpers', () => {
  it('parses empty input to empty object and rejects arrays/invalid JSON', () => {
    expect(parseJsonObject('', 'Test')).toEqual({ ok: true, value: {} });
    expect(parseJsonObject('{"temperature": null}', 'Test')).toEqual({
      ok: true,
      value: { temperature: null },
    });
    expect(parseJsonObject('[1, 2]', 'Test').ok).toBe(false);
    expect(parseJsonObject('{broken', 'Test').ok).toBe(false);
  });

  it('parses string headers and rejects non-string, empty, prototype, or CRLF-bearing headers', () => {
    expect(parseExtraHeadersJson('')).toEqual({ ok: true, value: null });
    expect(parseExtraHeadersJson('{"CF-Access-Client-Id": "abc"}')).toEqual({
      ok: true,
      value: { 'CF-Access-Client-Id': 'abc' },
    });
    expect(parseExtraHeadersJson('{"X-Num": 42}').ok).toBe(false);
    expect(parseExtraHeadersJson('{"": "val"}').ok).toBe(false);
    expect(parseExtraHeadersJson('{"Bad Header": "val"}').ok).toBe(false);
    expect(parseExtraHeadersJson('{"X-Test": "line1\\r\\nX-Injected: 1"}').ok).toBe(false);
    expect(parseExtraHeadersJson('{"__proto__": "x"}').ok).toBe(false);
    expect(
      parseQuickSetupJson(JSON.stringify({ extra_headers: { 'X-Bad': 'a\nb' } })).ok,
    ).toBe(false);
  });

  it('parses both flat and nested quick-setup JSON snippets', () => {
    const flat = parseQuickSetupJson(
      JSON.stringify({
        provider: 'loynd',
        base_url: 'https://api.loynd.no',
        api_key: 'loynd_sk_123',
        medium_model: 'medium',
        smart_model: 'high',
        timeout_seconds: 120,
      }),
    );
    expect(flat).toEqual({
      ok: true,
      value: {
        provider: 'loynd',
        base_url: 'https://api.loynd.no',
        api_key: 'loynd_sk_123',
        medium_model: 'medium',
        smart_model: 'high',
        timeout_seconds: 120,
      },
    });

    const nested = parseQuickSetupJson(
      JSON.stringify({
        url: 'https://ki.mittselskap.no',
        medium: { model: 'qwen2.5:14b' },
        smart: { model: 'qwen3:32b', url: 'https://gpu2.mittselskap.no', key: 'sk-2' },
        extra_body: { temperature: 0.1 },
      }),
    );
    expect(nested).toEqual({
      ok: true,
      value: {
        base_url: 'https://ki.mittselskap.no',
        medium_model: 'qwen2.5:14b',
        smart_model: 'qwen3:32b',
        smart_base_url: 'https://gpu2.mittselskap.no',
        smart_api_key: 'sk-2',
        extra_body: { temperature: 0.1 },
      },
    });

    // Pasted JSON can never silently pre-check EEA privacy consent or auto-enable.
    const withConsentFlags = parseQuickSetupJson(
      JSON.stringify({
        base_url: 'https://ki.mittselskap.no',
        enabled: true,
        privacy_acknowledged: true,
      }),
    );
    expect(withConsentFlags).toEqual({
      ok: true,
      value: { base_url: 'https://ki.mittselskap.no' },
    });
  });

  it('exports shareable JSON without any secrets', () => {
    const text = buildShareableJson({
      provider: 'custom',
      base_url: 'https://ki.mittselskap.no',
      medium_model: 'qwen2.5:14b',
      medium_base_url: '',
      smart_model: 'qwen3:32b',
      smart_base_url: '',
      free_model: '',
      free_base_url: '',
      extra_body: { temperature: 0.1 },
      timeout_seconds: null,
    });
    const parsed = JSON.parse(text) as Record<string, unknown>;
    expect(parsed).toEqual({
      provider: 'custom',
      base_url: 'https://ki.mittselskap.no',
      medium_model: 'qwen2.5:14b',
      smart_model: 'qwen3:32b',
      extra_body: { temperature: 0.1 },
    });
    expect(text).not.toContain('api_key');
  });
});

describe('Norwegian status labels', () => {
  it('formats configured level lists cleanly in order', () => {
    expect(formatLevelList(['thinking', 'medium'])).toBe('Medium og Smart');
    expect(formatLevelList(['thinking', 'free', 'medium'])).toBe('Lite, Medium og Smart');
    expect(formatLevelList(['medium'])).toBe('Medium');
    expect(formatLevelList([])).toBe('');
  });

  it('returns clear badges for off, Løynd, and custom backends', () => {
    expect(backendBadge(null)).toEqual({ label: 'Av (bruker innebygd Løynd)', tone: 'off' });
    const base = { enabled: true, provider: 'loynd' } as KiCustomBackend;
    expect(backendBadge(base)).toEqual({ label: 'Aktiv · Egen Løynd-nøkkel', tone: 'on' });
    expect(backendBadge({ ...base, provider: 'custom' })).toEqual({
      label: 'Aktiv · Egen KI-backend',
      tone: 'on',
    });
  });
});
