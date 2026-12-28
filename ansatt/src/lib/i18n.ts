/**
 * Client-side language state, account sync, and lossless DOM translation runtime
 * for the Myntos Employee Portal (ansatt.myntos.no).
 *
 * Norwegian Bokmål (`nb`) is the default: when active, no DOM walk or
 * MutationObserver runs. Switching to English (`en`) translates static markup,
 * attributes (`placeholder`, `aria-label`, `title`, `alt`), `<title>`, and live
 * DOM mutations synchronously, and restores every original Norwegian node
 * losslessly on switch-back.
 */

import { reportUnexpectedError } from './clienterrors';
import {
  EN_BUNDLE,
  EN_EXACT,
  EN_PATTERNS,
  lookupExact,
  type PatternRule,
  type TranslationBundle,
  type TranslationDict,
} from './i18n_en';

export { EN_BUNDLE, EN_EXACT, EN_PATTERNS };
export type { PatternRule, TranslationBundle, TranslationDict };

export type AppLanguage = 'nb' | 'en';

export const LANG_STORAGE_KEY = 'myntos.lang';
export const LANG_EVENT = 'myntos:language';

const TRANSLATABLE_ATTRS = ['placeholder', 'aria-label', 'title', 'alt'] as const;

const SKIP_ATTR_TAGS = new Set([
  'SCRIPT',
  'STYLE',
  'NOSCRIPT',
  'CODE',
  'PRE',
  'KBD',
  'SAMP',
  'VAR',
]);

const SKIP_TEXT_TAGS = new Set([...SKIP_ATTR_TAGS, 'TEXTAREA']);

/** Element IDs whose text contents hold user/company/account data and must never be translated. */
const SKIP_TEXT_IDS = new Set([
  'chrome-user',
  'chrome-company-name',
  'chrome-company-select',
  'acc-name',
  'acc-email',
  'acc-company',
  'lonn-company',
  'vakt-company',
  'ferie-company',
  'utlegg-company',
  'inv-company',
  'inv-email',
  'ocr-output',
  'new-key-secret',
  'already-signed-in-user',
]);

let observer: MutationObserver | null = null;
let applying = false;
let originalDocTitle: string | null = null;

const originalTextNodes = new WeakMap<Text, string>();
const translatedTextNodes = new WeakMap<Text, string>();
const originalAttrs = new WeakMap<Element, Map<string, string>>();
const translatedAttrs = new WeakMap<Element, Map<string, string>>();

function safeStorage(): Storage | null {
  try {
    return typeof window !== 'undefined' && window.localStorage ? window.localStorage : null;
  } catch {
    return null;
  }
}

export function normalizeLanguage(value: string | null | undefined): AppLanguage {
  if (!value) return 'nb';
  const primary = value.trim().toLowerCase().replace('_', '-').split('-')[0];
  return primary === 'en' ? 'en' : 'nb';
}

/** Current active UI language (`'nb'` default in SSR, tests, and fresh browsers). */
export function currentLanguage(): AppLanguage {
  if (typeof document !== 'undefined') {
    const dataLang = document.documentElement?.dataset?.lang;
    if (dataLang === 'en' || dataLang === 'nb') return dataLang;
  }
  const stored = safeStorage()?.getItem(LANG_STORAGE_KEY);
  if (stored === 'en' || stored === 'nb') return stored;
  return 'nb';
}

export function isEnglish(): boolean {
  return currentLanguage() === 'en';
}

/** Choose inline copy based on the active UI language. */
export function t(nb: string, en: string): string {
  return isEnglish() ? en : nb;
}

/** Return the stored explicit browser choice, or null if the visitor never chose. */
export function storedLanguage(): AppLanguage | null {
  const stored = safeStorage()?.getItem(LANG_STORAGE_KEY);
  return stored === 'en' || stored === 'nb' ? stored : null;
}

/**
 * Attach `Accept-Language` matching the active UI language (`nb` or `en`).
 *
 * Sending `Accept-Language: nb` explicitly prevents a browser with an English
 * OS/UI locale (`en-US`) from overriding Norwegian UI API responses. Both `nb`
 * and `en` are CORS-safelisted values, so no extra preflight OPTIONS requests
 * are triggered.
 */
export function applyLanguageHeader(headers?: HeadersInit): HeadersInit {
  const lang = currentLanguage();
  if (headers === undefined) return { 'Accept-Language': lang };
  if (typeof Headers !== 'undefined' && headers instanceof Headers) {
    const next = new Headers(headers);
    if (!next.has('Accept-Language')) next.set('Accept-Language', lang);
    return next;
  }
  if (Array.isArray(headers)) {
    const has = headers.some(([k]) => k.toLowerCase() === 'accept-language');
    return has ? headers : [...headers, ['Accept-Language', lang]];
  }
  const has = Object.keys(headers).some((k) => k.toLowerCase() === 'accept-language');
  return has ? headers : { ...headers, 'Accept-Language': lang };
}

/** Add or strip `?lang=en` on a URL so cross-portal links preserve English. */
export function withLangParam(rawUrl: string, lang: AppLanguage = currentLanguage()): string {
  try {
    const url = new URL(rawUrl);
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return rawUrl;
    if (lang === 'en') url.searchParams.set('lang', 'en');
    else url.searchParams.delete('lang');
    return url.toString();
  } catch {
    return rawUrl;
  }
}

/** Collapse internal runs of whitespace (matches Astro's lossless `compressHTML: true`). */
export function normalizeTextKey(text: string): string {
  return text.replace(/\s+/g, ' ').trim();
}

/**
 * Translate a single Norwegian string using the English bundle (or a custom bundle).
 * Preserves leading and trailing whitespace so inline links and `<strong>` spacing stay exact.
 */
export function translateText(raw: string, bundle: TranslationBundle | null = EN_BUNDLE): string {
  if (!bundle || raw === '') return raw;
  const match = /^(\s*)([\s\S]*?)(\s*)$/.exec(raw);
  if (match === null) return raw;
  const [, lead = '', body = '', trail = ''] = match;
  if (body === '') return raw;

  const key = normalizeTextKey(body);
  const direct = lookupExact(bundle.exact, key);
  if (direct !== undefined) return `${lead}${direct}${trail}`;

  // Trailing punctuation / arrow fallback (e.g. "Kontonummer:" or "Laster …" or "Timelister ↗")
  const punctMatch = /^([\s\S]+?)([:!?…]|\s*…|\s*→|\s*↗)$/.exec(key);
  if (punctMatch !== null) {
    const [, stem = '', suffix = ''] = punctMatch;
    const stemHit = lookupExact(bundle.exact, stem.trim());
    if (stemHit !== undefined) return `${lead}${stemHit}${suffix}${trail}`;
  }

  // Leading arrow fallback (e.g. "← Tilbake")
  const arrowMatch = /^(←\s*)([\s\S]+)$/.exec(key);
  if (arrowMatch !== null) {
    const [, prefix = '', rest = ''] = arrowMatch;
    const restHit = lookupExact(bundle.exact, rest.trim());
    if (restHit !== undefined) return `${lead}${prefix}${restHit}${trail}`;
  }

  if (bundle.patterns) {
    for (const rule of bundle.patterns) {
      if (rule.pattern.test(key)) {
        const replaced =
          typeof rule.replace === 'function'
            ? key.replace(rule.pattern, rule.replace)
            : key.replace(rule.pattern, rule.replace);
        if (replaced !== key) return `${lead}${replaced}${trail}`;
      }
    }
  }

  return raw;
}

function isSkippedForText(el: Element | null): boolean {
  let cur: Element | null = el;
  while (cur !== null) {
    if (SKIP_TEXT_TAGS.has(cur.tagName)) return true;
    if (cur.id && SKIP_TEXT_IDS.has(cur.id)) return true;
    if (
      cur.hasAttribute('data-no-translate') ||
      cur.hasAttribute('data-session-company') ||
      cur.hasAttribute('data-session-name')
    ) {
      return true;
    }
    cur = cur.parentElement;
  }
  return false;
}

function isSkippedForAttrs(el: Element | null): boolean {
  let cur: Element | null = el;
  while (cur !== null) {
    if (SKIP_ATTR_TAGS.has(cur.tagName)) return true;
    if (
      cur.hasAttribute('data-no-translate') ||
      cur.hasAttribute('data-session-company') ||
      cur.hasAttribute('data-session-name')
    ) {
      return true;
    }
    if (cur !== el && cur.id && SKIP_TEXT_IDS.has(cur.id)) return true;
    cur = cur.parentElement;
  }
  return false;
}

function translateTextNode(node: Text, bundle: TranslationBundle): void {
  if (isSkippedForText(node.parentElement)) return;
  const current = node.nodeValue ?? '';
  if (current.trim() === '') return;

  if (translatedTextNodes.get(node) === current) return;

  const source = originalTextNodes.has(node) ? (originalTextNodes.get(node) as string) : current;
  if (!originalTextNodes.has(node)) {
    originalTextNodes.set(node, current);
  } else if (translatedTextNodes.get(node) !== current) {
    // A page script wrote a brand-new string into this text node.
    originalTextNodes.set(node, current);
  }

  const freshSource = originalTextNodes.get(node) ?? source;
  const next = translateText(freshSource, bundle);
  if (next !== current) {
    translatedTextNodes.set(node, next);
    node.nodeValue = next;
  }
}

function restoreTextNode(node: Text): void {
  const original = originalTextNodes.get(node);
  if (original !== undefined && node.nodeValue !== original) {
    node.nodeValue = original;
  }
  translatedTextNodes.delete(node);
}

function translateElementAttrs(el: Element, bundle: TranslationBundle): void {
  if (isSkippedForAttrs(el)) return;
  for (const attr of TRANSLATABLE_ATTRS) {
    const value = el.getAttribute(attr);
    if (value === null || value.trim() === '') continue;
    let tMap = translatedAttrs.get(el);
    if (tMap?.get(attr) === value) continue;

    let oMap = originalAttrs.get(el);
    if (!oMap) {
      oMap = new Map();
      originalAttrs.set(el, oMap);
    }
    if (!oMap.has(attr) || tMap?.get(attr) !== value) {
      oMap.set(attr, value);
    }
    const next = translateText(oMap.get(attr) ?? value, bundle);
    if (next !== value) {
      if (!tMap) {
        tMap = new Map();
        translatedAttrs.set(el, tMap);
      }
      tMap.set(attr, next);
      el.setAttribute(attr, next);
    }
  }
  if (
    typeof HTMLInputElement !== 'undefined' &&
    el instanceof HTMLInputElement &&
    (el.type === 'submit' || el.type === 'button') &&
    el.value.trim() !== ''
  ) {
    const attr = 'value';
    let tMap = translatedAttrs.get(el);
    if (tMap?.get(attr) !== el.value) {
      let oMap = originalAttrs.get(el);
      if (!oMap) {
        oMap = new Map();
        originalAttrs.set(el, oMap);
      }
      if (!oMap.has(attr) || tMap?.get(attr) !== el.value) {
        oMap.set(attr, el.value);
      }
      const next = translateText(oMap.get(attr) ?? el.value, bundle);
      if (next !== el.value) {
        if (!tMap) {
          tMap = new Map();
          translatedAttrs.set(el, tMap);
        }
        tMap.set(attr, next);
        el.value = next;
      }
    }
  }
}

function restoreElementAttrs(el: Element): void {
  const oMap = originalAttrs.get(el);
  if (!oMap) return;
  for (const [attr, value] of oMap.entries()) {
    if (attr === 'value' && typeof HTMLInputElement !== 'undefined' && el instanceof HTMLInputElement) {
      el.value = value;
    } else if (el.getAttribute(attr) !== value) {
      el.setAttribute(attr, value);
    }
  }
  translatedAttrs.delete(el);
}

/** Translate every text node and attribute inside `root` (works on Elements & DocumentFragments). */
function translateSubtree(root: Node, bundle: TranslationBundle | null = EN_BUNDLE): void {
  if (!bundle || typeof document === 'undefined') return;
  const prev = applying;
  applying = true;
  try {
    if (root.nodeType === Node.TEXT_NODE) {
      translateTextNode(root as Text, bundle);
      return;
    }
    if (root.nodeType === Node.ELEMENT_NODE) {
      const el = root as Element;
      translateElementAttrs(el, bundle);
    }
    const walker = document.createTreeWalker(
      root,
      NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT,
    );
    let current = walker.nextNode();
    while (current !== null) {
      if (current.nodeType === Node.TEXT_NODE) {
        translateTextNode(current as Text, bundle);
      } else if (current.nodeType === Node.ELEMENT_NODE) {
        const el = current as Element;
        translateElementAttrs(el, bundle);
        if (el.tagName === 'TEMPLATE' && 'content' in el) {
          translateSubtree((el as HTMLTemplateElement).content, bundle);
        }
      }
      current = walker.nextNode();
    }
  } finally {
    applying = prev;
  }
}

function restoreSubtree(root: Node): void {
  if (typeof document === 'undefined') return;
  const prev = applying;
  applying = true;
  try {
    if (root.nodeType === Node.ELEMENT_NODE) {
      restoreElementAttrs(root as Element);
    }
    const walker = document.createTreeWalker(
      root,
      NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT,
    );
    let current = walker.nextNode();
    while (current !== null) {
      if (current.nodeType === Node.TEXT_NODE) {
        restoreTextNode(current as Text);
      } else if (current.nodeType === Node.ELEMENT_NODE) {
        const el = current as Element;
        restoreElementAttrs(el);
        if (el.tagName === 'TEMPLATE' && 'content' in el) {
          restoreSubtree((el as HTMLTemplateElement).content);
        }
      }
      current = walker.nextNode();
    }
  } finally {
    applying = prev;
  }
}

function stopObserver(): void {
  if (observer !== null) {
    observer.disconnect();
    observer = null;
  }
}

function startObserver(bundle: TranslationBundle): void {
  stopObserver();
  if (typeof MutationObserver === 'undefined' || typeof document === 'undefined' || !document.body) {
    return;
  }
  observer = new MutationObserver((mutations) => {
    if (applying || !isEnglish()) return;
    applying = true;
    try {
      for (const m of mutations) {
        if (m.type === 'childList') {
          for (const added of m.addedNodes) {
            translateSubtree(added, bundle);
          }
        } else if (m.type === 'characterData' && m.target.nodeType === Node.TEXT_NODE) {
          translateTextNode(m.target as Text, bundle);
        } else if (m.type === 'attributes' && m.target.nodeType === Node.ELEMENT_NODE) {
          translateElementAttrs(m.target as Element, bundle);
        }
      }
    } finally {
      applying = false;
    }
  });
  observer.observe(document.body, {
    childList: true,
    subtree: true,
    characterData: true,
    attributes: true,
    attributeFilter: [...TRANSLATABLE_ATTRS],
  });
}

function updateDocumentTitle(lang: AppLanguage): void {
  if (typeof document === 'undefined') return;
  if (originalDocTitle === null) originalDocTitle = document.title;
  if (lang === 'en') {
    document.title = translateText(originalDocTitle, EN_BUNDLE);
  } else if (originalDocTitle !== null) {
    document.title = originalDocTitle;
  }
}

/** Sync cross-portal links (`?lang=en` in English) and OIDC provider start links (`?lang=nb|en`). */
export function syncCrossPortalLinks(lang: AppLanguage = currentLanguage()): void {
  if (typeof document === 'undefined') return;
  const currentOrigin = typeof window !== 'undefined' ? window.location?.origin ?? '' : '';
  const explicitIds = new Set(['link-timelister', 'link-regnskap', 'link-full-account', 'dash-tl-btn']);
  const candidates = document.querySelectorAll<HTMLAnchorElement>('a[href]');
  for (const link of candidates) {
    if (!link.href || link.hasAttribute('data-fb-link')) continue;
    try {
      const url = new URL(link.href);
      const isOAuthStart = /\/api\/v1\/auth\/[^/]+\/start$/.test(url.pathname);
      const isPortalHost = url.hostname === 'myntos.no' || url.hostname === 'timelister.myntos.no';
      const isExplicit = Boolean(link.id && explicitIds.has(link.id));
      if (!isOAuthStart && !isPortalHost && !isExplicit) continue;
      if (!isOAuthStart && currentOrigin && url.origin === currentOrigin) continue;
      if (isOAuthStart) {
        url.searchParams.set('lang', lang);
      } else if (lang === 'en') {
        url.searchParams.set('lang', 'en');
      } else {
        url.searchParams.delete('lang');
      }
      link.href = url.toString();
    } catch {
      // Ignore relative or malformed URLs
    }
  }
}

function updateLanguageSwitchers(lang: AppLanguage): void {
  if (typeof document === 'undefined') return;
  for (const btn of document.querySelectorAll<HTMLButtonElement>('[data-lang-toggle]')) {
    const labelEl = btn.querySelector<HTMLElement>('[data-lang-label]');
    const nextLabel = lang === 'en' ? 'NO' : 'EN';
    if (labelEl !== null) {
      labelEl.textContent = nextLabel;
    } else {
      btn.textContent = nextLabel;
    }
    const aria = lang === 'en' ? 'Bytt språk til norsk (bokmål)' : 'Switch language to English';
    btn.setAttribute('aria-label', aria);
    btn.title = aria;
    btn.dataset.currentLang = lang;
  }
  for (const select of document.querySelectorAll<HTMLSelectElement>('[data-lang-select]')) {
    if (select.value !== lang) select.value = lang;
  }
  syncCrossPortalLinks(lang);
}

function updateChromeLangAttributes(lang: AppLanguage): void {
  if (typeof document === 'undefined') return;
  document.documentElement.dataset.lang = lang;
  document.documentElement.lang = lang === 'en' ? 'en' : 'nb';
}

/** Apply `lang` to the document DOM synchronously. */
function applyDomLanguage(lang: AppLanguage): void {
  if (typeof document === 'undefined') return;
  updateChromeLangAttributes(lang);
  updateLanguageSwitchers(lang);

  if (lang === 'en') {
    if (document.body) translateSubtree(document.body, EN_BUNDLE);
    updateDocumentTitle('en');
    startObserver(EN_BUNDLE);
  } else {
    stopObserver();
    if (document.body) restoreSubtree(document.body);
    updateDocumentTitle('nb');
  }

  document.documentElement.dataset.i18nReady = 'true';
}

export interface SetLanguageOptions {
  /** Persist choice to `localStorage` (default: true). */
  persist?: boolean;
  /** Sync choice to `PATCH /api/v1/account/preferences` when signed in (default: true). */
  syncAccount?: boolean;
}

let accountLanguageSyncHandler: ((lang: AppLanguage) => Promise<unknown>) | null = null;

/**
 * Register the authenticated API callback used by `setLanguage` to persist the
 * user's preferred language on the account. Registered by `api.ts` at module
 * load so `i18n.ts` does not hold a circular dynamic import back to `api.ts`.
 */
export function registerAccountLanguageSync(
  handler: ((lang: AppLanguage) => Promise<unknown>) | null,
): void {
  accountLanguageSyncHandler = handler;
}

/** Switch the UI language immediately, optionally persisting to localStorage and the account. */
export async function setLanguage(
  lang: AppLanguage,
  options: SetLanguageOptions = {},
): Promise<void> {
  const { persist = true, syncAccount = true } = options;
  if (persist) {
    try {
      safeStorage()?.setItem(LANG_STORAGE_KEY, lang);
    } catch {
      // Ignore locked-down or full storage.
    }
  }
  applyDomLanguage(lang);

  if (typeof document !== 'undefined') {
    document.dispatchEvent(new CustomEvent<AppLanguage>(LANG_EVENT, { detail: lang }));
  }

  if (
    syncAccount &&
    accountLanguageSyncHandler !== null &&
    typeof document !== 'undefined' &&
    document.documentElement?.dataset?.auth === 'inn'
  ) {
    void accountLanguageSyncHandler(lang).catch((error: unknown) => reportUnexpectedError(error));
  }
}

/**
 * Sync preferred language from `/api/v1/auth/me` onto a fresh browser that has no
 * local override yet. Never overrides an explicit local toggle the visitor made.
 */
export function syncLanguageFromSession(preferredLanguage: string | null | undefined): void {
  if (!preferredLanguage) return;
  const accountLang = normalizeLanguage(preferredLanguage);
  const localChoice = storedLanguage();
  if (localChoice === null && accountLang !== currentLanguage()) {
    void setLanguage(accountLang, { persist: false, syncAccount: false });
  }
}

/**
 * Wire header toggle buttons and apply English immediately when active.
 * Called once on every page from `AnsattLayout.astro`.
 */
export function initI18n(): void {
  if (typeof document === 'undefined') return;

  // Respect `?lang=en` / `?lang=nb` when arriving from another portal or link.
  if (typeof window !== 'undefined' && window.location?.search) {
    const params = new URLSearchParams(window.location.search);
    const paramLang = params.get('lang');
    if (paramLang === 'en' || paramLang === 'nb') {
      try {
        safeStorage()?.setItem(LANG_STORAGE_KEY, paramLang);
      } catch {
        // Ignore locked-down or full storage.
      }
      document.documentElement.dataset.lang = paramLang;
    }
  }

  const lang = currentLanguage();
  updateChromeLangAttributes(lang);
  updateLanguageSwitchers(lang);

  for (const btn of document.querySelectorAll<HTMLButtonElement>('[data-lang-toggle]')) {
    btn.addEventListener('click', () => {
      const next: AppLanguage = currentLanguage() === 'en' ? 'nb' : 'en';
      void setLanguage(next);
    });
  }

  if (lang === 'en') {
    applyDomLanguage('en');
  } else {
    document.documentElement.dataset.i18nReady = 'true';
  }
}
