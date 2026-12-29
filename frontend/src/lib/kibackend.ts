/**
 * Pure helpers for the per-company custom AI backend form on `/utvikler/`.
 *
 * Kept out of the `.astro` page so URL preview, preset defaults, JSON parsing
 * and status labels can all be unit-tested with Vitest.
 */

import type { KiCustomBackend, KiCustomBackendProvider, KiLevel } from './api';
import { KI_LEVEL_NAMES } from './kiinput';

export const LOYND_PRESET = {
  provider: 'loynd' as const,
  base_url: 'https://api.loynd.no',
  medium_model: 'medium',
  smart_model: 'high',
};

const VERSION_SUFFIX = /\/v\d+(?:[a-z0-9_-]*)?$/i;

/**
 * Preview the exact OpenAI `/chat/completions` URL Myntos will call for a
 * user-typed base URL, matching `backend.resolve_chat_completions_url`.
 */
export function previewChatUrl(raw: string): string | null {
  const trimmed = raw.trim().replace(/\/+$/, '');
  if (trimmed === '') return null;
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return null;
  }
  if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return null;
  if (parsed.hostname === '') return null;
  if (parsed.username !== '' || parsed.password !== '') return null;
  if (parsed.search !== '' || parsed.hash !== '') return null;
  const path = parsed.pathname.replace(/\/+$/, '');
  const lower = path.toLowerCase();
  if (lower.endsWith('/chat/completions')) return trimmed;
  if (lower.endsWith('/openai') || VERSION_SUFFIX.test(path)) {
    return `${trimmed}/chat/completions`;
  }
  return `${trimmed}/v1/chat/completions`;
}

export type ParseResult<T> = { ok: true; value: T } | { ok: false; error: string };

/** Parse an optional JSON object field (empty string -> `{}`). */
export function parseJsonObject(raw: string, label: string): ParseResult<Record<string, unknown>> {
  const trimmed = raw.trim();
  if (trimmed === '') return { ok: true, value: {} };
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return { ok: false, error: `${label} er ikke gyldig JSON. Sjekk anførselstegn og komma.` };
  }
  if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return { ok: false, error: `${label} må være et JSON-objekt som starter med { og slutter med }.` };
  }
  return { ok: true, value: parsed as Record<string, unknown> };
}

const HEADER_CONTROL_RE = /[\r\n\u0000-\u001f\u007f]/;
const UNSAFE_HEADER_KEYS = new Set(['__proto__', 'constructor', 'prototype']);

function validateHeaderEntries(raw: Record<string, unknown>, fromQuickJson = false): ParseResult<Record<string, string>> {
  const headers: Record<string, string> = {};
  for (const [key, value] of Object.entries(raw)) {
    const trimmedKey = key.trim();
    if (trimmedKey === '' || UNSAFE_HEADER_KEYS.has(trimmedKey) || HEADER_CONTROL_RE.test(trimmedKey) || /\s/.test(trimmedKey)) {
      return { ok: false, error: `Ugyldig headernavn «${key}».` };
    }
    if (typeof value !== 'string') {
      return {
        ok: false,
        error: fromQuickJson
          ? `Headerverdien for «${key}» i JSON må være tekst.`
          : `Verdien for headeren «${key}» må være tekst (i anførselstegn).`,
      };
    }
    if (HEADER_CONTROL_RE.test(value)) {
      return { ok: false, error: `Headerverdien for «${key}» kan ikke inneholde linjeskift.` };
    }
    headers[trimmedKey] = value;
  }
  return { ok: true, value: headers };
}

/** Parse an optional JSON object of string HTTP headers (empty string -> `null`, meaning unchanged). */
export function parseExtraHeadersJson(raw: string): ParseResult<Record<string, string> | null> {
  const trimmed = raw.trim();
  if (trimmed === '') return { ok: true, value: null };
  const base = parseJsonObject(trimmed, 'Ekstra HTTP-headere');
  if (!base.ok) return base;
  return validateHeaderEntries(base.value, false);
}

export interface QuickSetupConfig {
  provider?: KiCustomBackendProvider;
  base_url?: string;
  api_key?: string;
  medium_model?: string;
  medium_base_url?: string;
  medium_api_key?: string;
  smart_model?: string;
  smart_base_url?: string;
  smart_api_key?: string;
  free_model?: string;
  free_base_url?: string;
  free_api_key?: string;
  extra_body?: Record<string, unknown>;
  extra_headers?: Record<string, string>;
  timeout_seconds?: number;
}

function asNonEmptyString(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined;
  const trimmed = value.trim();
  return trimmed === '' ? undefined : trimmed;
}

function asRecord(value: unknown): Record<string, unknown> | undefined {
  if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
    return value as Record<string, unknown>;
  }
  return undefined;
}

/**
 * Parse a user-pasted JSON quick-setup snippet (for example from Løynd on-prem
 * or `/ki/selvhosting/`) into structured form fields. Accepts both flat fields
 * (`medium_model`, `smart_model`) and nested tier objects (`medium: { model, url, api_key }`).
 */
export function parseQuickSetupJson(raw: string): ParseResult<QuickSetupConfig> {
  const obj = parseJsonObject(raw, 'Hurtigoppsett-JSON');
  if (!obj.ok) return obj;
  const root = obj.value;
  const out: QuickSetupConfig = {};

  const provider = asNonEmptyString(root.provider)?.toLowerCase();
  if (provider === 'loynd' || provider === 'custom') {
    out.provider = provider;
  }

  const baseUrl = asNonEmptyString(root.base_url ?? root.url);
  if (baseUrl !== undefined) out.base_url = baseUrl;

  const apiKey = asNonEmptyString(root.api_key ?? root.key);
  if (apiKey !== undefined) out.api_key = apiKey;

  const mediumNested = asRecord(root.medium);
  const mediumModel = asNonEmptyString(root.medium_model ?? mediumNested?.model);
  if (mediumModel !== undefined) out.medium_model = mediumModel;
  const mediumUrl = asNonEmptyString(
    root.medium_base_url ?? mediumNested?.base_url ?? mediumNested?.url,
  );
  if (mediumUrl !== undefined) out.medium_base_url = mediumUrl;
  const mediumKey = asNonEmptyString(
    root.medium_api_key ?? mediumNested?.api_key ?? mediumNested?.key,
  );
  if (mediumKey !== undefined) out.medium_api_key = mediumKey;

  const smartNested = asRecord(root.smart ?? root.thinking);
  const smartModel = asNonEmptyString(root.smart_model ?? root.thinking_model ?? smartNested?.model);
  if (smartModel !== undefined) out.smart_model = smartModel;
  const smartUrl = asNonEmptyString(
    root.smart_base_url ?? smartNested?.base_url ?? smartNested?.url,
  );
  if (smartUrl !== undefined) out.smart_base_url = smartUrl;
  const smartKey = asNonEmptyString(
    root.smart_api_key ?? smartNested?.api_key ?? smartNested?.key,
  );
  if (smartKey !== undefined) out.smart_api_key = smartKey;

  const freeNested = asRecord(root.free);
  const freeModel = asNonEmptyString(root.free_model ?? freeNested?.model);
  if (freeModel !== undefined) out.free_model = freeModel;
  const freeUrl = asNonEmptyString(root.free_base_url ?? freeNested?.base_url ?? freeNested?.url);
  if (freeUrl !== undefined) out.free_base_url = freeUrl;
  const freeKey = asNonEmptyString(root.free_api_key ?? freeNested?.api_key ?? freeNested?.key);
  if (freeKey !== undefined) out.free_api_key = freeKey;

  const extraBody = asRecord(root.extra_body);
  if (extraBody !== undefined) out.extra_body = extraBody;

  const extraHeadersRaw = asRecord(root.extra_headers);
  if (extraHeadersRaw !== undefined) {
    const validated = validateHeaderEntries(extraHeadersRaw, true);
    if (!validated.ok) return validated;
    out.extra_headers = validated.value;
  }

  if (typeof root.timeout_seconds === 'number' && Number.isInteger(root.timeout_seconds)) {
    out.timeout_seconds = root.timeout_seconds;
  }

  if (Object.keys(out).length === 0) {
    return {
      ok: false,
      error:
        'Fant ingen kjente felter i JSON-en. Bruk for eksempel base_url, medium_model og smart_model.',
    };
  }
  return { ok: true, value: out };
}

/** Build a clean shareable JSON template of current form values (never includes secrets). */
export function buildShareableJson(input: {
  provider: KiCustomBackendProvider;
  base_url: string;
  medium_model: string;
  medium_base_url: string;
  smart_model: string;
  smart_base_url: string;
  free_model: string;
  free_base_url: string;
  extra_body: Record<string, unknown>;
  timeout_seconds: number | null;
}): string {
  const doc: Record<string, unknown> = {
    provider: input.provider,
  };
  if (input.base_url.trim() !== '') doc.base_url = input.base_url.trim();
  if (input.medium_model.trim() !== '') doc.medium_model = input.medium_model.trim();
  if (input.medium_base_url.trim() !== '') doc.medium_base_url = input.medium_base_url.trim();
  if (input.smart_model.trim() !== '') doc.smart_model = input.smart_model.trim();
  if (input.smart_base_url.trim() !== '') doc.smart_base_url = input.smart_base_url.trim();
  if (input.free_model.trim() !== '') doc.free_model = input.free_model.trim();
  if (input.free_base_url.trim() !== '') doc.free_base_url = input.free_base_url.trim();
  if (Object.keys(input.extra_body).length > 0) doc.extra_body = input.extra_body;
  if (input.timeout_seconds !== null) doc.timeout_seconds = input.timeout_seconds;
  return JSON.stringify(doc, null, 2);
}

/** Norwegian list of level names: «Medium og Smart», «Lite, Medium og Smart». */
export function formatLevelList(levels: readonly KiLevel[]): string {
  const ordered: KiLevel[] = (['free', 'medium', 'thinking', 'ultra'] as const).filter((level) =>
    levels.includes(level),
  );
  const names = ordered.map((level) => KI_LEVEL_NAMES[level]);
  if (names.length === 0) return '';
  if (names.length === 1) return names[0] ?? '';
  if (names.length === 2) return `${names[0]} og ${names[1]}`;
  return `${names.slice(0, -1).join(', ')} og ${names[names.length - 1]}`;
}

export function backendBadge(config: KiCustomBackend | null): {
  label: string;
  tone: 'off' | 'on';
} {
  if (config === null || !config.enabled) {
    return { label: 'Av (bruker innebygd Løynd)', tone: 'off' };
  }
  return {
    label: config.provider === 'loynd' ? 'Aktiv · Egen Løynd-nøkkel' : 'Aktiv · Egen KI-backend',
    tone: 'on',
  };
}
